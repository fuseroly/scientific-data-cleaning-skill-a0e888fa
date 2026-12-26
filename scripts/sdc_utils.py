#!/usr/bin/env python3
"""Utility layer for the scientific-data-cleaning Skill.

Standard-library only. Provides robust decoding, simple YAML/JSON/CSV/XLSX
readers, Unicode/text normalization, Decimal number parsing, unit conversion,
hashing and deterministic JSON/CSV writers.
"""
from __future__ import annotations

import ast
import csv
import hashlib
import html
import io
import json
import math
import os
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

VERSION = "1.0.0"
TEXT_EXTS = {".csv", ".tsv", ".txt", ".md", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".html", ".htm", ".ini", ".dat"}
TABLE_EXTS = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".json", ".jsonl"}
MISSING_COMMON = {
    "", "-", "--", "---", "—", "–", "－", "−", "na", "n/a", "n.a.", "nan", "null", "none",
    "missing", "not available", "not available.", "not reported", "nr", "n.r.", "?", "？",
    "缺", "缺失", "缺失值", "未报告", "未提供", "无数据", "无", "空", "空白", "#n/a", "#value!",
    "not applicable", "not measured", "unmeasured", "unknown", "未知",
    "blank", "empty", "n.m", "n.m.", "not determined", "not determined.", "待测", "未测定", "未填写", "未记录",
}
NOT_DETECTED_COMMON = {
    "nd", "n.d.", "not detected", "未检出", "未检测", "未测", "未测到", "<lod", "<loq",
    "<dl", "bdl", "below detection limit", "below detection", "below lod", "below loq",
    "below limit of detection", "limit of detection", "lod", "loq", "dl", "trace", "tr",
    "nd.", "non-detect", "non detect", "not detected (<lod)", "< mdl", "mdl",
    "blq", "bql", "below quantification limit", "below limit of quantitation", "not found", "未检出限",
}
SENTINEL_COMMON = {"-999", "-9999", "-99999", "-999.0", "-9999.0", "-999.00", "-9999.00", "9999", "99999"}
TRUE_WORDS = {"true", "yes", "y", "1", "是", "真"}
FALSE_WORDS = {"false", "no", "n", "0", "否", "假"}

# ---------------------------------------------------------------------------
# generic text / hashing / json helpers
# ---------------------------------------------------------------------------

def normalize_text(value: Any) -> str:
    """NFKC-normalize and clean invisible characters without changing meaning."""
    if value is None:
        return ""
    s = str(value)
    s = s.replace("\ufeff", "").replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
    if "&" in s and ";" in s:
        s = html.unescape(s)
    s = s.replace("\xa0", " ").replace("\u202f", " ").replace("\u2007", " ")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = unicodedata.normalize("NFKC", s)
    return s


def clean_cell_text(value: Any) -> str:
    s = normalize_text(value)
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def norm_key(value: Any) -> str:
    """Aggressive key used only for matching headers/aliases, never for values."""
    s = clean_cell_text(value).casefold()
    s = s.replace("µ", "u").replace("μ", "u")
    s = re.sub(r"[\s\-_/\\.,;:()\[\]{}<>\"'`~!?@#$%^&*+=|]+", "", s)
    return s


def slugify(value: Any, fallback: str = "item") -> str:
    s = clean_cell_text(value)
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._-")
    return s[:80] or fallback


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj) if obj.is_finite() else str(obj)
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, set):
        return sorted(obj)
    if hasattr(obj, "isoformat"):
        try:
            return obj.isoformat()
        except Exception:
            pass
    return str(obj)


def write_json(path: str | Path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=json_default)
        f.write("\n")


def write_text(path: str | Path, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_csv(path: str | Path, rows: list[dict[str, Any]] | list[list[Any]], header: list[str] | None = None) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if rows and isinstance(rows[0], dict):
            cols = header or list(rows[0].keys())
            w.writerow(cols)
            for r in rows:
                w.writerow([csv_cell(r.get(c)) for c in cols])
        else:
            if header:
                w.writerow(header)
            for r in rows:
                w.writerow([csv_cell(x) for x in r])


def csv_cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return decimal_str(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return ""
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return format(v, ".12g")
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, default=json_default)
    return str(v)


# ---------------------------------------------------------------------------
# decoding with encoding detection and mojibake repair
# ---------------------------------------------------------------------------

def _text_score(text: str) -> float:
    if not text:
        return 0.0
    n = len(text)
    score = 0.0
    score -= text.count("\ufffd") * 25.0
    ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\r\t")
    score -= ctrl * 20.0
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\n\r\t")
    score += 15.0 * printable / max(n, 1)
    moji = sum(text.count(x) for x in ("Ã", "Â", "â€", "ï¿½", "\x85", "\x91", "\x92", "\x93", "\x94", "Âµ"))
    score -= moji * 4.0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    if cjk:
        score += min(8.0, cjk / max(n, 1) * 20.0)
    low = text.lower()
    for kw in ("sample", "value", "unit", "site", "metric", "mean", "sd", "note", "id", "数据", "单位", "样本", "字段"):
        if kw in low:
            score += 0.5
    return score


def repair_mojibake(text: str) -> tuple[str, bool]:
    """Repair common UTF-8-read-as-cp1252/latin-1 mojibake."""
    best = text
    best_score = _text_score(text)
    cur = text
    for _ in range(2):
        changed = False
        for enc in ("cp1252", "latin-1"):
            try:
                cand = cur.encode(enc).decode("utf-8")
            except Exception:
                continue
            sc = _text_score(cand)
            if sc > best_score + 2.0:
                best, best_score = cand, sc
                cur = cand
                changed = True
                break
        if not changed:
            break
    return best, best != text


def decode_bytes(data: bytes) -> dict[str, Any]:
    """Decode bytes to text, returning method, confidence and repair notes."""
    notes: list[str] = []
    if not data:
        return {"text": "", "encoding": "empty", "repaired_mojibake": False, "notes": ["empty file"]}
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            t = data.decode("utf-8-sig")
            return {"text": t, "encoding": "utf-8-sig", "repaired_mojibake": False, "notes": notes}
        except UnicodeDecodeError:
            pass
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        for enc in ("utf-16", "utf-16-le" if data.startswith(b"\xff\xfe") else "utf-16-be"):
            try:
                t = data.decode(enc)
                return {"text": t, "encoding": enc, "repaired_mojibake": False, "notes": notes}
            except UnicodeDecodeError:
                pass
    # UTF-16 without BOM: many NUL bytes in ASCII-ish content
    if len(data) >= 8:
        sample = data[: min(len(data), 4096)]
        null_ratio = sample.count(0) / len(sample)
        if null_ratio > 0.18:
            even_nulls = sum(1 for i in range(0, len(sample) - 1, 2) if sample[i] == 0)
            odd_nulls = sum(1 for i in range(1, len(sample), 2) if sample[i] == 0)
            enc = "utf-16-be" if even_nulls > odd_nulls else "utf-16-le"
            try:
                t = data.decode(enc)
                if _text_score(t) > -5:
                    notes.append(f"utf-16 without BOM inferred as {enc}")
                    return {"text": t, "encoding": enc, "repaired_mojibake": False, "notes": notes}
            except UnicodeDecodeError:
                pass
    candidates: list[tuple[str, str]] = []
    for enc in ("utf-8",):
        try:
            candidates.append((enc, data.decode(enc)))
        except UnicodeDecodeError:
            pass
    # For non-UTF-8 bytes, compare GB18030 and cp1252/latin-1; GB18030 only if it yields
    # meaningful CJK and competes well against cp1252.
    if not candidates:
        for enc in ("gb18030", "big5", "cp1252", "latin-1"):
            try:
                t = data.decode(enc)
                candidates.append((enc, t))
            except (UnicodeDecodeError, LookupError):
                continue
    if not candidates:
        t = data.decode("utf-8", errors="replace")
        notes.append("decoded with replacement characters; encoding uncertain")
        return {"text": t, "encoding": "utf-8-replace", "repaired_mojibake": False, "notes": notes}
    # rank by score, penalise encodings that are too permissive when a better one exists
    def rank(item: tuple[str, str]) -> tuple[float, float]:
        enc, t = item
        sc = _text_score(t)
        if enc == "gb18030":
            cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
            if cjk < max(2, len(t) * 0.02):
                sc -= 6.0
        if enc == "big5":
            sc -= 1.0
        return (sc, 1.0 if enc == "utf-8" else 0.0)
    enc, text = max(candidates, key=rank)
    repaired = False
    # Always attempt lossless UTF-8 mojibake repair when text has non-ASCII or control characters;
    # the repair only changes text when the decoded guess scores clearly better.
    if any(ord(ch) > 127 or (ord(ch) < 32 and ch not in "\n\r\t") for ch in text):
        text2, repaired = repair_mojibake(text)
        if repaired:
            notes.append(f"UTF-8 mojibake repaired after decoding as {enc}")
            text = text2
            if enc in ("cp1252", "latin-1"):
                enc = f"{enc}+utf8-repaired"
    return {"text": text, "encoding": enc, "repaired_mojibake": repaired, "notes": notes}


# ---------------------------------------------------------------------------
# simple YAML subset parser (fallback; JSON is preferred)
# ---------------------------------------------------------------------------

def _strip_yaml_comment(line: str) -> str:
    in_s = None
    esc = False
    out = []
    for ch in line:
        if in_s == '"':
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_s = None
            continue
        if in_s == "'":
            out.append(ch)
            if ch == "'":
                in_s = None
            continue
        if ch in ('"', "'"):
            in_s = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out).rstrip()


def _yaml_scalar(s: str) -> Any:
    s = s.strip()
    if s == "":
        return ""
    if (len(s) >= 2 and s[0] == '"' and s[-1] == '"'):
        try:
            return json.loads(s)
        except Exception:
            return s[1:-1]
    if (len(s) >= 2 and s[0] == "'" and s[-1] == "'"):
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        try:
            return json.loads(s)
        except Exception:
            parts, cur, quote, depth = [], [], None, 0
            for ch in inner:
                if quote:
                    cur.append(ch)
                    if ch == quote:
                        quote = None
                elif ch in ('"', "'"):
                    quote = ch; cur.append(ch)
                elif ch in "[{(":
                    depth += 1; cur.append(ch)
                elif ch in "]})":
                    depth -= 1; cur.append(ch)
                elif ch == "," and depth == 0:
                    parts.append("".join(cur).strip()); cur = []
                else:
                    cur.append(ch)
            if cur:
                parts.append("".join(cur).strip())
            return [_yaml_scalar(p) for p in parts]
    if s.startswith("{") and s.endswith("}"):
        try:
            return json.loads(s)
        except Exception:
            inner = s[1:-1].strip()
            d = {}
            for part in _split_commas(inner):
                if ":" in part:
                    k, v = part.split(":", 1)
                    d[str(_yaml_scalar(k.strip()))] = _yaml_scalar(v.strip())
            return d
    low = s.lower()
    if low in ("null", "~"):
        return None
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if re.fullmatch(r"[+-]?\d+", s) and not re.fullmatch(r"[+-]?0\d+", s):
        try:
            return int(s)
        except ValueError:
            pass
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+|\d+e[+-]?\d+|\d+\.\d+e[+-]?\d+)", s, re.I):
        try:
            return float(s)
        except ValueError:
            pass
    return s


def _split_commas(inner: str) -> list[str]:
    parts, cur, quote, depth = [], [], None, 0
    for ch in inner:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch; cur.append(ch)
        elif ch in "[{(":
            depth += 1; cur.append(ch)
        elif ch in "]})":
            depth -= 1; cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur).strip()); cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur).strip())
    return parts


def parse_simple_yaml(text: str) -> Any:
    """A conservative YAML subset parser: mappings, sequences, scalars, flow values."""
    t = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not t.strip():
        return {}
    stripped = t.strip()
    if stripped[0] in "[{":
        try:
            return json.loads(stripped)
        except Exception:
            pass
    raw_lines = []
    for lineno, line in enumerate(t.split("\n"), 1):
        line2 = _strip_yaml_comment(line)
        if not line2.strip():
            continue
        if line2.strip() in ("---", "..."):
            continue
        indent = len(line2) - len(line2.lstrip(" "))
        raw_lines.append({"indent": indent, "text": line2.strip(), "lineno": lineno, "raw": line2})
    if not raw_lines:
        return {}

    def parse_scalar_or_block(rest: str, idx: int, indent: int):
        rest = rest.strip()
        if rest in ("|", ">"):
            block = []
            j = idx
            base_indent = None
            while j < len(raw_lines) and raw_lines[j]["indent"] > indent:
                ln = raw_lines[j]
                if base_indent is None:
                    base_indent = ln["indent"]
                block.append(" " * max(0, ln["indent"] - base_indent) + ln["text"])
                j += 1
            joiner = "\n" if rest == "|" else " "
            return (joiner.join(block).strip(), j)
        return (_yaml_scalar(rest), idx)

    def parse_block(idx: int, indent: int):
        if idx >= len(raw_lines):
            return None, idx
        is_list = raw_lines[idx]["text"].startswith("- ") or raw_lines[idx]["text"] == "-"
        if is_list:
            arr = []
            while idx < len(raw_lines) and raw_lines[idx]["indent"] == indent and (
                raw_lines[idx]["text"].startswith("- ") or raw_lines[idx]["text"] == "-"
            ):
                item = raw_lines[idx]["text"]
                rest = item[1:].strip() if len(item) > 1 else ""
                # find the matching nested block boundary
                next_idx = idx + 1
                if rest == "":
                    if next_idx < len(raw_lines) and raw_lines[next_idx]["indent"] > indent:
                        val, next_idx = parse_block(next_idx, raw_lines[next_idx]["indent"])
                    else:
                        val = None
                    arr.append(val)
                    idx = next_idx
                    continue
                # "- key: value" starts a mapping item
                m = re.match(r"^(\"[^\"]+\"|'[^']+'|[^:]+?)\s*:\s*(.*)$", rest)
                if m:
                    d = {}
                    k = _yaml_scalar(m.group(1).strip())
                    vrest = m.group(2).strip()
                    if vrest:
                        val, next_idx = parse_scalar_or_block(vrest, idx + 1, indent)
                        d[str(k)] = val
                    elif next_idx < len(raw_lines) and raw_lines[next_idx]["indent"] > indent:
                        val, next_idx = parse_block(next_idx, raw_lines[next_idx]["indent"])
                        d[str(k)] = val
                    else:
                        d[str(k)] = None
                    # continued mapping lines at indent > item indent
                    if next_idx < len(raw_lines) and raw_lines[next_idx]["indent"] > indent:
                        child_indent = raw_lines[next_idx]["indent"]
                        if not (raw_lines[next_idx]["text"].startswith("- ") or raw_lines[next_idx]["text"] == "-"):
                            extra, next_idx = parse_block(next_idx, child_indent)
                            if isinstance(extra, dict):
                                d.update(extra)
                    arr.append(d)
                    idx = next_idx
                    continue
                val, next_idx = parse_scalar_or_block(rest, idx + 1, indent)
                arr.append(val)
                idx = next_idx
            return arr, idx
        # mapping
        d: dict[str, Any] = {}
        while idx < len(raw_lines) and raw_lines[idx]["indent"] == indent:
            line = raw_lines[idx]["text"]
            if line.startswith("- "):
                break
            m = re.match(r"^(\"[^\"]+\"|'[^']+'|[^:]+?)\s*:\s*(.*)$", line)
            if not m:
                # bare scalar line; return as scalar if first item
                if not d:
                    return _yaml_scalar(line), idx + 1
                idx += 1
                continue
            key = _yaml_scalar(m.group(1).strip())
            rest = m.group(2).strip()
            next_idx = idx + 1
            if rest == "":
                if next_idx < len(raw_lines) and raw_lines[next_idx]["indent"] > indent:
                    val, next_idx = parse_block(next_idx, raw_lines[next_idx]["indent"])
                else:
                    val = None
            else:
                val, next_idx = parse_scalar_or_block(rest, next_idx, indent)
            d[str(key)] = val
            idx = next_idx
        return d, idx

    result, _ = parse_block(0, raw_lines[0]["indent"])
    return result


def load_structured_text(text: str) -> Any:
    s = text.lstrip("\ufeff").strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except Exception:
        pass
    try:
        return parse_simple_yaml(text)
    except Exception:
        return {"_unparsed": text}


# ---------------------------------------------------------------------------
# delimited text and XLSX readers
# ---------------------------------------------------------------------------

def _sniff_delimiter(text: str, preferred: str | None = None) -> tuple[str, dict[str, Any]]:
    sample_lines = [ln for ln in text.split("\n") if ln.strip()][:60]
    sample = "\n".join(sample_lines)
    candidates = [preferred] if preferred else [",", "\t", ";", "|"]
    best = None
    details = {}
    for d in candidates:
        if d is None:
            continue
        try:
            rows = list(csv.reader(io.StringIO(sample), delimiter=d))
        except Exception:
            continue
        counts = [len(r) for r in rows if any(c.strip() for c in r)]
        if not counts:
            continue
        counts_no_one = [c for c in counts if c > 1]
        if not counts_no_one:
            score = 0.1
            modal = 1
        else:
            modal = max(set(counts), key=counts.count)
            consistency = sum(1 for c in counts if c == modal) / len(counts)
            score = modal * consistency * (len(counts_no_one) / max(1, len(counts)))
        details[d] = {"score": round(score, 3), "counts": counts[:8], "modal": modal}
        if best is None or score > best[0]:
            best = (score, d)
    if best and best[0] >= 0.8:
        return best[1], {"method": "delimiter", "scores": details, "delimiter": best[1]}
    # fixed-width / piped fallback: split on two or more spaces
    if any(re.search(r"\S {2,}\S", ln) for ln in sample_lines):
        return "\u0000FIXED", {"method": "fixed_width", "scores": details, "delimiter": "fixed_width"}
    # comma default
    return ",", {"method": "default_comma", "scores": details, "delimiter": ","}


def parse_delimited(text: str, preferred_delimiter: str | None = None) -> dict[str, Any]:
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    delim, meta = _sniff_delimiter(text, preferred_delimiter)
    rows: list[list[str]] = []
    if delim == "\u0000FIXED":
        for ln in text.split("\n"):
            if not ln.strip():
                rows.append([])
            elif re.match(r"^\s*#", ln):
                rows.append([ln])
            else:
                rows.append([p.strip() for p in re.split(r"\s{2,}", ln.strip())])
    else:
        try:
            reader = csv.reader(io.StringIO(text), delimiter=delim, quotechar='"', doublequote=True)
            rows = [[c for c in row] for row in reader]
        except Exception as e:
            meta["csv_error"] = str(e)
            rows = [[c.strip() for c in ln.split(delim)] for ln in text.split("\n")]
    # strip trailing empty rows but keep interior empties for auditing
    while rows and not any((c or "").strip() for c in rows[-1]):
        rows.pop()
    return {"rows": rows, "delimiter": meta.get("delimiter"), "parse_meta": meta}


# minimal XLSX reader -------------------------------------------------------
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PKG_RNS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _col_to_index(cell_ref: str) -> int:
    m = re.match(r"^([A-Za-z]+)", cell_ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1).upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_xlsx_sheets(data: bytes) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall(f"{_NS}si"):
                texts = [t.text or "" for t in si.iter(f"{_NS}t")]
                shared.append("".join(texts))
        rel_map: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rel_root = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            for rel in rel_root.findall(f"{_PKG_RNS}Relationship"):
                rel_map[rel.attrib.get("Id", "")] = rel.attrib.get("Target", "")
        sheets: list[tuple[str, str]] = []
        if "xl/workbook.xml" in names:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            for sh in wb.findall(f".//{_NS}sheet"):
                name = sh.attrib.get("name", "sheet")
                rid = sh.attrib.get(f"{_RNS}id", "")
                target = rel_map.get(rid, "")
                if target:
                    target = target.lstrip("/")
                    if not target.startswith("xl/"):
                        target = "xl/" + target
                if target in names:
                    sheets.append((name, target))
        if not sheets:
            for n in sorted(x for x in names if x.startswith("xl/worksheets/") and x.endswith(".xml")):
                sheets.append((Path(n).stem, n))
        for name, target in sheets:
            root = ET.fromstring(z.read(target))
            rows: list[list[str]] = []
            for row_el in root.findall(f".//{_NS}sheetData/{_NS}row"):
                vals: dict[int, str] = {}
                for c in row_el.findall(f"{_NS}c"):
                    ref = c.attrib.get("r", "")
                    idx = _col_to_index(ref)
                    ctype = c.attrib.get("t", "")
                    v = c.find(f"{_NS}v")
                    is_el = c.find(f"{_NS}is")
                    raw = ""
                    if ctype == "s" and v is not None and v.text is not None:
                        try:
                            raw = shared[int(v.text)]
                        except Exception:
                            raw = v.text
                    elif ctype == "inlineStr" and is_el is not None:
                        raw = "".join(t.text or "" for t in is_el.iter(f"{_NS}t"))
                    elif ctype == "b" and v is not None:
                        raw = "TRUE" if v.text == "1" else "FALSE"
                    elif v is not None and v.text is not None:
                        raw = v.text
                    vals[idx] = raw
                if vals:
                    width = max(vals) + 1
                    rows.append([vals.get(i, "") for i in range(width)])
                else:
                    rows.append([])
            while rows and not any(str(c).strip() for c in rows[-1]):
                rows.pop()
            out.append({"name": name, "rows": rows, "path": target})
    return out


# ---------------------------------------------------------------------------
# Decimal number parsing
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(
    r"^\s*([+\-]?(?:(?:\d+(?:[.,\s]\d+)*)(?:[eE][+\-]?\d+)?|[.,]\d+(?:[eE][+\-]?\d+)?))\s*(.*)$"
)


def _normalize_number_token(tok: str, decimal_comma: bool | None = None) -> tuple[str, list[str]]:
    notes: list[str] = []
    s = tok.strip().replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("_", "").replace(" ", "")
    if "," in s and "." in s:
        # the right-most separator is the decimal separator
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
            notes.append("both_separators_decimal_comma")
        else:
            s = s.replace(",", "")
            notes.append("both_separators_decimal_dot")
    elif "," in s:
        parts = s.split(",")
        if decimal_comma is True:
            if len(parts) == 2:
                s = "".join(parts[0].split(".")) + "." + parts[1]
                notes.append("decimal_comma")
            else:
                notes.append("ambiguous_comma_multi")
                s = "".join(parts)
        elif decimal_comma is False:
            s = "".join(parts)
            notes.append("thousands_comma")
        else:
            if len(parts) == 2 and len(parts[1]) != 3:
                s = parts[0] + "." + parts[1]
                notes.append("decimal_comma_inferred")
            elif len(parts) == 2 and len(parts[0]) <= 3 and len(parts[1]) == 3:
                s = parts[0] + parts[1]
                notes.append("thousands_comma_inferred_ambiguous")
            else:
                s = "".join(parts)
                notes.append("thousands_comma_inferred")
    return s, notes


def parse_number(raw: Any, decimal_comma: bool | None = None) -> dict[str, Any]:
    """Parse a numeric cell, extracting status, unit-like suffix and notes.

    Returns dict with keys: value (Decimal|None), status, unit_in_cell, notes, prefix.
    status: number | below_limit | above_limit | invalid | empty.
    """
    s = clean_cell_text(raw)
    if s == "":
        return {"value": None, "status": "empty", "unit_in_cell": "", "notes": [], "prefix": ""}
    s = s.replace("−", "-").replace("–", "-").replace("—", "-")
    prefix = ""
    mpre = re.match(r"^\s*(<=|>=|≤|≥|<|>)\s*(.*)$", s)
    if mpre:
        op, s = mpre.group(1), mpre.group(2).strip()
        prefix = op.replace("≤", "<=").replace("≥", ">=")
    # scientific notation written with multiplication sign: 1.2 x 10^3 / 1.2×103
    notes_extra: list[str] = []
    sci = re.match(r"^\s*([+\-]?(?:\d+(?:[.,]\d+)?|[.,]\d+))\s*[×xX*]\s*10\s*(?:\^)?\s*([+\-]?\d+)\s*(.*)$", s)
    power10 = None
    if not sci:
        power10 = re.match(r"^\s*10\s*\^\s*([+\-]?\d+)\s*(.*)$", s)
    if sci:
        mant, exp, rest = sci.group(1), sci.group(2), sci.group(3).strip()
        s = mant + "e" + exp + ((" " + rest) if rest else "")
        notes_extra.append("scientific_notation_normalized")
    elif power10:
        exp, rest = power10.group(1), power10.group(2).strip()
        s = "1e" + exp + ((" " + rest) if rest else "")
        notes_extra.append("scientific_notation_normalized")
    # percent sign and ± uncertainty suffix
    m = _NUM_RE.match(s)
    if not m:
        return {"value": None, "status": "invalid", "unit_in_cell": "", "notes": notes_extra + ["not_a_number"], "prefix": prefix}
    tok, suffix = m.group(1), m.group(2).strip()
    suffix = suffix.strip()
    # stop suffix at obvious qualitative note separators
    unit_in_cell = suffix
    if unit_in_cell.startswith(("±", "+/-", "+-")):
        unit_in_cell = ""
        notes_extra.append("uncertainty_suffix_ignored")
    # reject date-like strings such as 2024-01-02 (suffix begins with -digits)
    if re.match(r"^-\d", suffix) and "/" not in suffix:
        return {"value": None, "status": "invalid", "unit_in_cell": "", "notes": ["date_or_range_like"], "prefix": prefix}
    norm_tok, notes = _normalize_number_token(tok, decimal_comma)
    try:
        val = Decimal(norm_tok)
    except (InvalidOperation, ValueError):
        return {"value": None, "status": "invalid", "unit_in_cell": unit_in_cell, "notes": notes_extra + notes + ["decimal_parse_failed"], "prefix": prefix}
    if not val.is_finite():
        return {"value": None, "status": "invalid", "unit_in_cell": unit_in_cell, "notes": notes_extra + notes + ["non_finite"], "prefix": prefix}
    status = "number"
    if prefix in ("<", "<="):
        status = "below_limit"
    elif prefix in (">", ">="):
        status = "above_limit"
    return {"value": val, "status": status, "unit_in_cell": unit_in_cell, "notes": notes_extra + notes, "prefix": prefix}


def decimal_str(d: Decimal | None) -> str:
    if d is None:
        return ""
    if not d.is_finite():
        return str(d)
    if d == d.to_integral_value():
        try:
            i = int(d)
            if abs(i) < 10**30:
                return str(i)
        except Exception:
            pass
    try:
        s = format(d.normalize(), "f")
        # avoid absurdly long expansions; fall back to scientific for extreme magnitudes
        if len(s) > 80:
            s = str(d.normalize())
        if s in ("-0", "-0.0"):
            s = "0"
        return s
    except Exception:
        return str(d)


# ---------------------------------------------------------------------------
# unit parsing and conversion
# ---------------------------------------------------------------------------

# atomic units: alias -> (dimension tuple, factor to SI-base, canonical)
# dimensions: mass, volume, amount, time, length, energy, temperature, pressure, angle, fraction
def _u(mass=0, volume=0, amount=0, time=0, length=0, energy=0, temp=0, pressure=0, angle=0, fraction=0):
    return (mass, volume, amount, time, length, energy, temp, pressure, angle, fraction)

_MASS = {"kg": Decimal("1"), "g": Decimal("1e-3"), "mg": Decimal("1e-6"), "ug": Decimal("1e-9"),
         "mcg": Decimal("1e-9"), "ng": Decimal("1e-12"), "pg": Decimal("1e-15")}
_VOL = {"l": Decimal("1"), "liter": Decimal("1"), "litre": Decimal("1"), "dl": Decimal("0.1"),
        "ml": Decimal("1e-3"), "ul": Decimal("1e-6"), "nl": Decimal("1e-9"), "cl": Decimal("0.01"),
        "m3": Decimal("1000"), "cm3": Decimal("1e-3"), "mm3": Decimal("1e-6"), "dm3": Decimal("1")}
_AMOUNT = {"mol": Decimal("1"), "mmol": Decimal("1e-3"), "umol": Decimal("1e-6"), "nmol": Decimal("1e-9"),
           "pmol": Decimal("1e-12"), "kmol": Decimal("1000")}
_TIME = {"s": Decimal("1"), "sec": Decimal("1"), "second": Decimal("1"), "min": Decimal("60"),
         "h": Decimal("3600"), "hr": Decimal("3600"), "hour": Decimal("3600"), "d": Decimal("86400"),
         "day": Decimal("86400")}
_LEN = {"m": Decimal("1"), "cm": Decimal("1e-2"), "mm": Decimal("1e-3"), "um": Decimal("1e-6"),
        "nm": Decimal("1e-9"), "pm": Decimal("1e-12"), "km": Decimal("1000"), "inch": Decimal("0.0254"),
        "in": Decimal("0.0254")}
_ENERGY = {"j": Decimal("1e-3"), "kj": Decimal("1"), "kcal": Decimal("4.184"), "cal": Decimal("0.004184"),
           "ev": Decimal("96.48533212"), "ha": Decimal("2625.4996394799"), "hartree": Decimal("2625.4996394799"),
           "cm-1": Decimal("0.0119626566"), "k": Decimal("0.008314462618")}

# case-preserving aliases that must not be lowercased blindly
_CASE_UNITS = {
    "M": (_u(amount=1, volume=-1), Decimal("1")),
    "mM": (_u(amount=1, volume=-1), Decimal("1e-3")),
    "uM": (_u(amount=1, volume=-1), Decimal("1e-6")),
    "µM": (_u(amount=1, volume=-1), Decimal("1e-6")),
    "μM": (_u(amount=1, volume=-1), Decimal("1e-6")),
    "nM": (_u(amount=1, volume=-1), Decimal("1e-9")),
    "pM": (_u(amount=1, volume=-1), Decimal("1e-12")),
    "K": (_u(temp=1), Decimal("1")),
    "C": (_u(temp=1), Decimal("1")),
    "F": (_u(temp=1), Decimal("1")),
    "eV": (_u(energy=1), Decimal("96.48533212")),
    "Ha": (_u(energy=1), Decimal("2625.4996394799")),
}


def canonicalize_unit(unit: str | None) -> str:
    if unit is None:
        return ""
    s = normalize_text(unit).strip()
    if not s:
        return ""
    s = s.replace("µ", "u").replace("μ", "u")
    s = s.replace("−", "-").replace("–", "-").replace("—", "-")
    s = s.replace("·", "*").replace("•", "*")
    s = s.replace(" ", "")
    s = s.replace("L-1", "/L").replace("l-1", "/L").replace("L^-1", "/L").replace("l^-1", "/L")
    s = s.replace("L−1", "/L").replace("l−1", "/L")
    s = re.sub(r"^([0-9.]+)\s*[x×]\s*10\^?([+-]?\d+)", r"\1e\2", s)
    # common exponent forms such as L-1 inside a product: append explicit reciprocal split
    s = re.sub(r"(?<=[A-Za-z])(-1)$", "/1", s) if re.search(r"[A-Za-z]-1$", s) and "/" not in s else s
    s = s.replace("per", "/")
    s = s.replace("／", "/")
    return s


def _atomic_unit_info(tok: str) -> tuple[tuple, Decimal, str] | None:
    # exact-case aliases first
    if tok in _CASE_UNITS:
        dim, fac = _CASE_UNITS[tok]
        return dim, fac, tok
    low = tok.lower()
    if low in ("°c", "degc", "celsius", "c"):
        return _u(temp=1), Decimal("1"), "C"
    if low in ("°f", "degf", "fahrenheit", "f"):
        return _u(temp=1), Decimal("1"), "F"
    if low in ("kelvin",):
        return _u(temp=1), Decimal("1"), "K"
    if low == "k":
        # lower-case k in a compound usually means Kelvin temperature
        return _u(temp=1), Decimal("1"), "K"
    if low in ("ha", "hartree"):
        return _u(energy=1), Decimal("2625.4996394799"), "Ha"
    if low in ("ev",):
        return _u(energy=1), Decimal("96.48533212"), "eV"
    if low in ("cm-1", "cm^-1", "cm⁻¹"):
        return _u(energy=1), Decimal("0.0119626566"), "cm-1"
    if low in ("kcal/mol", "kcalmol", "kcal/mole", "kcalmol-1"):
        return _u(energy=1), Decimal("4.184"), "kcal/mol"
    if low in ("kj/mol", "kjmol", "kjmol-1"):
        return _u(energy=1), Decimal("1"), "kJ/mol"
    if low in ("j/mol", "jmol", "jmol-1"):
        return _u(energy=1), Decimal("1e-3"), "J/mol"
    if low in _MASS:
        return _u(mass=1), _MASS[low], low
    if low in _VOL:
        return _u(volume=1), _VOL[low], "L" if low in ("l", "liter", "litre") else low
    if low in _AMOUNT:
        return _u(amount=1), _AMOUNT[low], "mol" if low == "mol" else low
    if low in _TIME:
        return _u(time=1), _TIME[low], low
    if low in _LEN:
        return _u(length=1), _LEN[low], low
    if low in _ENERGY:
        return _u(energy=1), _ENERGY[low], low
    if low in ("pa",):
        return _u(pressure=1), Decimal("1"), "Pa"
    if low in ("kpa",):
        return _u(pressure=1), Decimal("1000"), "kPa"
    if low in ("mpa",):
        return _u(pressure=1), Decimal("1e6"), "MPa"
    if low in ("bar",):
        return _u(pressure=1), Decimal("1e5"), "bar"
    if low in ("atm",):
        return _u(pressure=1), Decimal("101325"), "atm"
    if low in ("mmhg", "torr"):
        return _u(pressure=1), Decimal("133.3223684"), "mmHg"
    if low in ("deg", "degree", "degrees", "°", "rad"):
        return _u(angle=1), Decimal("1"), "deg"
    if low in ("rad",):
        return _u(angle=1), Decimal("1"), "rad"
    if low in ("%", "percent", "percentage", "pct"):
        return _u(fraction=1), Decimal("0.01"), "%"
    if low in ("ppm", "mg/l?ppm"):
        return _u(mass=1, volume=-1), Decimal("1e-6"), "ppm"
    if low in ("ppb",):
        return _u(mass=1, volume=-1), Decimal("1e-9"), "ppb"
    if low in ("ppt",):
        return _u(mass=1, volume=-1), Decimal("1e-12"), "ppt"
    return None


def _expand_unit_token(token: str) -> list[tuple[tuple, Decimal, str, str]] | None:
    """Expand a possibly concatenated unit token (e.g. mgL) into atomic units."""
    info = _atomic_unit_info(token)
    if info:
        return [(info[0], info[1], info[2], token)]
    if len(token) < 2:
        return None
    # try every split; prefer splits that consume the token with fewest pieces
    for cut in range(len(token) - 1, 0, -1):
        left = token[:cut]
        il = _atomic_unit_info(left)
        if il is None:
            continue
        rest = _expand_unit_token(token[cut:])
        if rest:
            return [(il[0], il[1], il[2], left)] + rest
    return None


def _split_unit_product(expr: str) -> list[tuple[tuple, Decimal, str, str, int]] | None:
    """Return [(dim, factor, canonical, original_token, exponent), ...]."""
    expr = re.sub(r"\s+", " ", expr.strip())
    if not expr:
        return []
    out = []
    for chunk in expr.split(" "):
        if not chunk:
            continue
        # direct whole-token match first (handles cm-1, cm3, m3, mg, mL, M, ...)
        direct = _atomic_unit_info(chunk)
        if direct is not None:
            out.append((direct[0], direct[1], direct[2], chunk, 1))
            continue
        # attached reciprocal: mgL-1 -> mg * L^-1; ugmL-1 -> ug * mL^-1
        mvol = re.match(r"^(.+?)(mL|uL|dL|L|ml|ul|dl|l|cm3|m3|dm3)(?:\^)?-1$", chunk)
        if mvol:
            prefix_info = _atomic_unit_info(mvol.group(1))
            right = _atomic_unit_info(mvol.group(2))
            # only treat as attached reciprocal when prefix is a mass/amount unit;
            # otherwise "mL-1" itself is mL^-1, not m * L^-1
            if prefix_info is not None and right is not None and (prefix_info[0][0] or prefix_info[0][2]):
                left = _expand_unit_token(mvol.group(1))
                if left:
                    for dim, fac, canon, _tok in left:
                        out.append((dim, fac, canon, _tok, 1))
                    out.append((right[0], right[1], right[2], mvol.group(2), -1))
                    continue
        exp = 1
        base = chunk
        m = re.match(r"^(.*?)(?:\^)?([+-]\d+)$", chunk)
        if m and m.group(1):
            base = m.group(1)
            exp = int(m.group(2))
        # also support trailing "^1" / "^2" without sign
        m2 = re.match(r"^(.*?)(?:\^)([+-]?\d+)$", chunk)
        if m2 and m2.group(1):
            base = m2.group(1)
            exp = int(m2.group(2))
        expanded = _expand_unit_token(base)
        if not expanded:
            return None
        for dim, fac, canon, _tok in expanded:
            out.append((dim, fac, canon, _tok, exp))
    return out


def unit_info(unit: str | None) -> dict[str, Any] | None:
    """Parse a unit expression into dimension tuple, conversion factor and canonical name."""
    if unit is None:
        return None
    s = normalize_text(unit).strip()
    if not s:
        return None
    if s.lower() in ("unitless", "dimensionless", "none", "-", "1"):
        return {"dim": _u(), "factor": Decimal("1"), "canonical": "", "ok": True, "notes": []}
    s = s.replace("µ", "u").replace("μ", "u").replace("°", "deg")
    s = s.replace("−", "-").replace("–", "-").replace("—", "-").replace("·", "*").replace("•", "*")
    s = re.sub(r"\bper\b", "/", s, flags=re.I)
    compact = re.sub(r"\s+", "", s).lower()
    # composite molar-energy units: factors are already expressed per mol
    for key, (a, b) in {
        "kcal/mol": ("kcal", "mol"), "kcalmol": ("kcal", "mol"), "kcalmol-1": ("kcal", "mol"),
        "kcalmol^-1": ("kcal", "mol"), "kj/mol": ("kj", "mol"), "kjmol": ("kj", "mol"),
        "kjmol-1": ("kj", "mol"), "kjmol^-1": ("kj", "mol"), "j/mol": ("j", "mol"),
        "jmol": ("j", "mol"), "jmol-1": ("j", "mol"), "jmol^-1": ("j", "mol"),
    }.items():
        if compact == key:
            ia, ib = _atomic_unit_info(a), _atomic_unit_info(b)
            if ia and ib:
                dim = tuple(x + y for x, y in zip(ia[0], ib[0]))
                # both energy atomic factors are kJ/mol, mol denominator cancels its amount dim
                dim = tuple(0 if i == 2 and dim[i] == 1 else dim[i] for i in range(10))
                fac = ia[1] * ib[1]
                return {"dim": dim, "factor": fac, "canonical": unit.strip(), "ok": True, "notes": []}
    # split ratio; first slash separates numerator/denominator; further slashes multiply denominators
    parts = s.split("/")
    numerator = parts[0]
    denominator = " ".join(parts[1:]) if len(parts) > 1 else ""
    try:
        num_tokens = _split_unit_product(numerator)
        den_tokens = _split_unit_product(denominator) if denominator else []
        if num_tokens is None or den_tokens is None:
            return None
        tokens = [(d, f, c, t, e) for (d, f, c, t, e) in num_tokens] + [
            (d, f, c, t, -e) for (d, f, c, t, e) in den_tokens
        ]
        if not tokens:
            return None
        dim = [0] * 10
        fac = Decimal("1")
        canonical_parts = []
        notes = []
        for d, f, c, t, e in tokens:
            for k in range(10):
                dim[k] += d[k] * e
            fac *= f ** Decimal(e)
            if t.lower() in ("ppm", "ppb", "ppt") and e > 0:
                notes.append(f"{t.lower()}_assumes_density_1kg_per_L")
                canonical_parts.append(t)
            else:
                canonical_parts.append(t if e == 1 else f"{t}^{e}")
        canon = "/".join(canonical_parts)
        # mass/mass ratios (mg/kg, g/kg, ug/g) are dimensionless fractions; map to fraction dimension
        if all(x == 0 for x in dim) and any(d == _u(mass=1) for d, _f, _c, _t, _e in tokens):
            dim[9] = 1
            notes.append("mass_fraction_dimension")
        return {"dim": tuple(dim), "factor": fac, "canonical": canon, "ok": True, "notes": notes}
    except Exception:
        return None


def _temp_to_kelvin(val: Decimal, unit: str) -> Decimal | None:
    u = unit.strip().lower().replace("°", "")
    if u in ("c", "degc", "celsius"):
        return val + Decimal("273.15")
    if u in ("k", "kelvin"):
        return val
    if u in ("f", "degf", "fahrenheit"):
        return (val - Decimal("32")) * Decimal("5") / Decimal("9") + Decimal("273.15")
    return None


def convert_value(value: Decimal, from_unit: str | None, to_unit: str | None, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert Decimal value between units. Never rounds. Returns value/factor/status/notes."""
    spec = spec or {}
    fu_raw = clean_cell_text(from_unit)
    tu_raw = clean_cell_text(to_unit)
    if not tu_raw:
        return {"value": value, "factor": Decimal("1"), "status": "same", "from_unit": fu_raw, "to_unit": tu_raw,
                "notes": [], "assumption": None}
    if not fu_raw:
        # no unit on cell: use field's declared source unit only if it matches target; otherwise leave
        src_hint = clean_cell_text(spec.get("source_unit") or spec.get("unit") or spec.get("input_unit") or "")
        if src_hint:
            fu_raw = src_hint
        else:
            return {"value": value, "factor": Decimal("1"), "status": "unit_missing", "from_unit": "", "to_unit": tu_raw,
                    "notes": ["source_unit_missing_no_assumption"], "assumption": None}
    # temperature affine handling
    fu_low = canonicalize_unit(fu_raw).lower().replace("°", "")
    tu_low = canonicalize_unit(tu_raw).lower().replace("°", "")
    if fu_low in ("c", "degc", "k", "degk", "f", "degf") and tu_low in ("c", "degc", "k", "degk", "f", "degf"):
        if fu_low == tu_low or (fu_low == "degc" and tu_low == "c") or (fu_low == "c" and tu_low == "degc"):
            return {"value": value, "factor": Decimal("1"), "status": "same", "from_unit": fu_raw, "to_unit": tu_raw,
                    "notes": [], "assumption": None}
        k = _temp_to_kelvin(value, fu_low)
        if k is None:
            return {"value": value, "factor": Decimal("1"), "status": "unconverted", "from_unit": fu_raw, "to_unit": tu_raw,
                    "notes": ["temperature_parse_failed"], "assumption": None}
        if tu_low in ("c", "degc"):
            out = k - Decimal("273.15")
        elif tu_low in ("f", "degf"):
            out = (k - Decimal("273.15")) * Decimal("9") / Decimal("5") + Decimal("32")
        else:
            out = k
        return {"value": out, "factor": None, "status": "converted", "from_unit": fu_raw, "to_unit": tu_raw,
                "notes": ["affine_temperature_conversion"], "assumption": None}
    # identical-looking units are unchanged even when the unit is outside the built-in library
    _fu_norm = canonicalize_unit(fu_raw).lower().replace("°", "deg")
    _tu_norm = canonicalize_unit(tu_raw).lower().replace("°", "deg")
    if _fu_norm and _fu_norm == _tu_norm:
        return {"value": value, "factor": Decimal("1"), "status": "same", "from_unit": fu_raw, "to_unit": tu_raw,
                "notes": [], "assumption": None}
    fi = unit_info(fu_raw)
    ti = unit_info(tu_raw)
    if fi is None or ti is None:
        return {"value": value, "factor": Decimal("1"), "status": "unconverted", "from_unit": fu_raw, "to_unit": tu_raw,
                "notes": ["unknown_unit"], "assumption": None}
    notes = list(fi.get("notes", [])) + list(ti.get("notes", []))
    assumption = "ppm_or_ppb_assumes_density_1kg_per_L" if any("density" in n for n in notes) else None
    if fi["dim"] == ti["dim"]:
        factor = fi["factor"] / ti["factor"]
        if factor == 1:
            return {"value": value, "factor": Decimal("1"), "status": "same", "from_unit": fu_raw, "to_unit": tu_raw,
                    "notes": notes, "assumption": assumption}
        return {"value": value * factor, "factor": factor, "status": "converted", "from_unit": fu_raw, "to_unit": tu_raw,
                "notes": notes, "assumption": assumption}
    # fraction (%) <-> mass/volume concentration (mg/L, ppm) assuming aqueous density 1 kg/L
    dim_frac = _u(fraction=1)
    dim_mv = _u(mass=1, volume=-1)
    if (fi["dim"] == dim_frac and ti["dim"] == dim_mv) or (fi["dim"] == dim_mv and ti["dim"] == dim_frac):
        factor = fi["factor"] / ti["factor"]
        return {"value": value * factor, "factor": factor, "status": "converted", "from_unit": fu_raw, "to_unit": tu_raw,
                "notes": notes + ["fraction_mass_volume_assumes_density_1kg_per_L"],
                "assumption": "density=1 kg/L (mass/volume fraction conversion)"}
    # mass/volume <-> amount/volume via molar mass (g/mol)
    mm = spec.get("molar_mass") or spec.get("molecular_weight") or spec.get("mw")
    try:
        mm_dec = Decimal(str(mm)) if mm not in (None, "") else None
    except Exception:
        mm_dec = None
    if mm_dec is not None:
        dim_mass_vol = _u(mass=1, volume=-1)
        dim_amt_vol = _u(amount=1, volume=-1)
        if fi["dim"] == dim_mass_vol and ti["dim"] == dim_amt_vol:
            # kg/L -> mol/L: divide by kg/mol = g/mol / 1000
            factor = fi["factor"] / (mm_dec / Decimal("1000")) / ti["factor"]
            return {"value": value * factor, "factor": factor, "status": "converted", "from_unit": fu_raw, "to_unit": tu_raw,
                    "notes": notes + ["converted_via_molar_mass"], "assumption": f"molar_mass={mm_dec} g/mol"}
        if fi["dim"] == dim_amt_vol and ti["dim"] == dim_mass_vol:
            factor = fi["factor"] * (mm_dec / Decimal("1000")) / ti["factor"]
            return {"value": value * factor, "factor": factor, "status": "converted", "from_unit": fu_raw, "to_unit": tu_raw,
                    "notes": notes + ["converted_via_molar_mass"], "assumption": f"molar_mass={mm_dec} g/mol"}
    return {"value": value, "factor": Decimal("1"), "status": "unconverted", "from_unit": fu_raw, "to_unit": tu_raw,
            "notes": notes + ["incompatible_units"], "assumption": assumption}


def parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    s = clean_cell_text(value).lower()
    if s in TRUE_WORDS:
        return True
    if s in FALSE_WORDS:
        return False
    return None


def parse_range_value(v: Any) -> tuple[Decimal | None, Decimal | None]:
    """Parse a range specification like [0, 100], '0-100', '>=0', '<100'."""
    if v is None or v == "":
        return None, None
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        try:
            lo = Decimal(str(v[0])) if v[0] not in (None, "") else None
            hi = Decimal(str(v[1])) if v[1] not in (None, "") else None
            return lo, hi
        except Exception:
            return None, None
    if isinstance(v, dict):
        lo = v.get("min", v.get("lower", v.get("low")))
        hi = v.get("max", v.get("upper", v.get("high")))
        return parse_range_value([lo, hi])
    s = clean_cell_text(v)
    if not s:
        return None, None
    # interval notation
    m = re.match(r"^[\[\(]\s*([+-]?[0-9.eE]+)\s*,\s*([+-]?[0-9.eE]+)\s*[\]\)]$", s)
    if m:
        return Decimal(m.group(1)), Decimal(m.group(2))
    m = re.match(r"^([+-]?[0-9.]+)\s*(?:to|~|–|-)\s*([+-]?[0-9.]+)$", s, re.I)
    if m:
        return Decimal(m.group(1)), Decimal(m.group(2))
    m = re.match(r"^(>=|≥|>)\s*([+-]?[0-9.]+)$", s)
    if m:
        return Decimal(m.group(2)), None
    m = re.match(r"^(<=|≤|<)\s*([+-]?[0-9.]+)$", s)
    if m:
        return None, Decimal(m.group(2))
    return None, None
