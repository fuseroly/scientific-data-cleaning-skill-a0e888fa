#!/usr/bin/env python3
"""Table parsing, value cleaning, duplicate handling and audit statistics."""
from __future__ import annotations

import csv
import json
import math
import os
import re
from collections import Counter, OrderedDict, defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from sdc_utils import (
    FALSE_WORDS,
    MISSING_COMMON,
    NOT_DETECTED_COMMON,
    SENTINEL_COMMON,
    TRUE_WORDS,
    canonicalize_unit,
    clean_cell_text,
    convert_value,
    csv_cell,
    decimal_str,
    decode_bytes,
    normalize_text,
    norm_key,
    parse_bool,
    parse_delimited,
    parse_number,
    read_xlsx_sheets,
    repair_mojibake,
    slugify,
    unit_info,
)
from sdc_config import (
    _first_present,
    _normalize_one_field,
    _split_list,
    sanitize_column_name,
)

METRIC_COL_HINTS = ("metric", "metric_name", "variable", "analyte", "parameter", "indicator", "item", "measure_type", "measurement_type", "指标", "变量", "项目", "检测项目", "参数")
VALUE_COL_HINTS = ("value", "measurement", "result", "mean", "mean_value", "concentration", "amount", "level", "reading", "数值", "结果", "浓度", "测定值", "值")
UNIT_COL_HINTS = ("unit", "units", "unit_name", "measurement_unit", "单位", "计量单位")
KEYISH_NAME_RE = re.compile(r"(^id$|_id$|^sample(?:_|$)|specimen|record|subject|patient|sample$|编号|样本|受试者)", re.I)
CONTEXT_NAME_RE = re.compile(r"(batch|visit|date|time|replicate|rep|site|position|group|batch_id|批次|日期|时间|访视|重复|站点|位置|组)", re.I)


def _empty_spec(name: str, unit: str | None = None) -> dict[str, Any]:
    return {
        "name": name, "aliases": [], "type": "auto", "unit": unit, "source_unit": unit,
        "target_unit": unit, "allowed_units": [], "missing_codes": [], "invalid_codes": [],
        "hard_min": None, "hard_max": None, "min": None, "max": None, "allowed_values": None,
        "lod": None, "loq": None, "primary_key": False, "required": False, "decimals": None,
        "molar_mass": None, "description": "", "raw": {}, "rules": [],
    }


def make_alias_index(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    idx: dict[str, dict[str, Any]] = {}
    for f in fields:
        for a in [f.get("name", ""), f.get("raw_name", "")] + f.get("aliases", []):
            if not a:
                continue
            k = norm_key(a)
            if k and k not in idx:
                idx[k] = f
            # also normalized without trailing unit-like parentheses
            base = re.sub(r"[\(\[].*?[\)\]]\s*$", "", clean_cell_text(a))
            kb = norm_key(base)
            if kb and kb not in idx:
                idx[kb] = f
    return idx


def extract_header_unit(header: str) -> tuple[str, str | None]:
    h = clean_cell_text(header)
    # bracket unit: "value (mg/L)", "value [ug/mL]"
    m = re.match(r"^(.*?)[\(\[]([^\)\]]+)[\)\]]\s*$", h)
    if m:
        base, inner = clean_cell_text(m.group(1)), clean_cell_text(m.group(2))
        if inner and (unit_info(inner) is not None or re.search(r"(mg|ug|µg|μg|ng|kg|g|mol|M|mM|uM|%|°|kcal|kJ|eV|Pa|kPa|mL|uL|dL|L|cm|mm|nm|min|h|s)\b", inner, re.I)):
            return base or h, inner
    # trailing unit after "/" or "|" e.g. "concentration | mg/L"
    if "|" in h:
        parts = [p.strip() for p in h.split("|")]
        if len(parts) >= 2 and unit_info(parts[-1]) is not None:
            return " | ".join(parts[:-1]), parts[-1]
    return h, None


def find_header_row(rows: list[list[str]], alias_index: dict[str, dict[str, Any]]) -> int:
    best = None
    best_score = -1e9
    for i, row in enumerate(rows[:40]):
        cells = [clean_cell_text(c) for c in row]
        nonempty = [c for c in cells if c]
        if not nonempty:
            continue
        numeric = 0
        for c in nonempty:
            pn = parse_number(c)
            if pn["status"] in ("number", "below_limit", "above_limit"):
                numeric += 1
        strings = len(nonempty) - numeric
        alias_hits = 0
        for c in nonempty:
            base, _unit = extract_header_unit(c)
            if norm_key(c) in alias_index or norm_key(base) in alias_index:
                alias_hits += 1
        kw_hits = 0
        low = " ".join(nonempty).lower()
        for kw in ("id", "sample", "unit", "value", "mean", "sd", "n", "site", "position", "metric", "concentration", "group", "batch", "date", "name", "编号", "样本", "单位", "数值", "均值", "标准差", "位置", "组别", "批次", "浓度"):
            if kw in low:
                kw_hits += 1
        distinct = len(set(norm_key(c) for c in nonempty if c))
        score = alias_hits * 6.0 + kw_hits * 1.2 + strings * 0.5 + distinct * 0.2 - numeric * 3.0 - i * 0.03
        if len(nonempty) == 1 and len(rows) > 1:
            score -= 1.5
        if score > best_score and (alias_hits > 0 or kw_hits > 0 or (strings >= 2 and numeric == 0)):
            best_score, best = score, i
    return best if best is not None else 0


def _row_looks_like_units(row: list[str]) -> bool:
    cells = [clean_cell_text(c) for c in row if clean_cell_text(c)]
    if len(cells) < 2:
        return False
    unit_like = 0
    for c in cells:
        if c in ("—", "-", "na", "n/a", "unit", "units", "单位"):
            unit_like += 0.5
        elif unit_info(c) is not None:
            unit_like += 1
        elif re.fullmatch(r"[%°a-zA-Zµμ/\-*^0-9·. ]{1,20}", c) and re.search(r"(mg|ug|µg|μg|ng|g|kg|mol|M|mL|uL|L|Pa|kPa|kcal|kJ|eV|cm|mm|nm|%|°)", c):
            unit_like += 1
    return unit_like >= max(1.5, len(cells) * 0.5)


def _row_looks_like_subheader(row: list[str], alias_index: dict[str, dict[str, Any]]) -> bool:
    cells = [clean_cell_text(c) for c in row if clean_cell_text(c)]
    if len(cells) < 2:
        return False
    numeric = sum(1 for c in cells if parse_number(c)["status"] in ("number", "below_limit", "above_limit"))
    if numeric > len(cells) * 0.2:
        return False
    alias_hits = sum(1 for c in cells if norm_key(c) in alias_index or norm_key(extract_header_unit(c)[0]) in alias_index)
    return alias_hits >= 1 or all(len(c) <= 40 for c in cells)


def _split_rows_by_repeated_header(rows: list[list[str]], header_idx: int) -> list[list[list[str]]]:
    header_sig = [norm_key(c) for c in rows[header_idx]]
    segments: list[list[list[str]]] = []
    cur: list[list[str]] = []
    for r in rows[header_idx + 1:]:
        sig = [norm_key(c) for c in r]
        nonempty = [c for c in sig if c]
        same = len(nonempty) >= 2 and sum(1 for a, b in zip(sig, header_sig) if a and a == b) >= max(2, len(nonempty) * 0.6)
        if same and len(cur) >= 1:
            segments.append(cur)
            cur = []
            continue
        cur.append(r)
    if cur:
        segments.append(cur)
    return segments or [rows[header_idx + 1:]]


def build_table_from_rows(
    rows: list[list[str]],
    source: str,
    fields: list[dict[str, Any]],
    table_id: str,
    meta: dict[str, Any] | None = None,
    sheet: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build table objects from raw row matrix. Returns (tables, new_synthetic_fields)."""
    meta = meta or {}
    alias_index = make_alias_index(fields)
    # keep non-empty rows with original positional row numbers
    indexed = [(i + 1, [str(c) if c is not None else "" for c in r]) for i, r in enumerate(rows) if any(clean_cell_text(c) for c in r)]
    if not indexed:
        return [], []
    raw_rows = [r for _, r in indexed]
    row_nums = [n for n, _ in indexed]
    header_local = find_header_row(raw_rows, alias_index)
    header = raw_rows[header_local]
    header_row_num = row_nums[header_local]
    preamble = []
    for j in range(header_local):
        txt = " | ".join(clean_cell_text(c) for c in raw_rows[j] if clean_cell_text(c))
        if txt and not re.match(r"^\s*#", txt):
            preamble.append(txt)

    # units row and subheader detection
    data_start = header_local + 1
    col_units: list[str | None] = [None] * len(header)
    if data_start < len(raw_rows) and _row_looks_like_units(raw_rows[data_start]):
        urow = raw_rows[data_start]
        for i in range(len(header)):
            if i < len(urow):
                u = clean_cell_text(urow[i])
                if u and u not in ("—", "-", "na", "n/a"):
                    col_units[i] = u
        data_start += 1
    elif data_start < len(raw_rows) and _row_looks_like_subheader(raw_rows[data_start], alias_index):
        sub = raw_rows[data_start]
        # only combine when top header has repeated/empty cells or sub matches aliases better
        top_norm = [norm_key(c) for c in header if clean_cell_text(c)]
        top_hits = sum(1 for c in header if norm_key(extract_header_unit(clean_cell_text(c))[0]) in alias_index)
        sub_hits = sum(1 for c in sub if norm_key(extract_header_unit(clean_cell_text(c))[0]) in alias_index)
        repeated_or_empty = len(set(top_norm)) < len(top_norm) or any(not clean_cell_text(c) for c in header)
        if repeated_or_empty or sub_hits > top_hits:
            # forward fill top header group labels
            filled_top = []
            last = ""
            for c in header:
                cc = clean_cell_text(c)
                if cc:
                    last = cc
                filled_top.append(last)
            combined = []
            for i in range(max(len(header), len(sub))):
                a = filled_top[i] if i < len(filled_top) else ""
                b = clean_cell_text(sub[i]) if i < len(sub) else ""
                if a and b and norm_key(a) != norm_key(b):
                    combined.append(f"{a} / {b}")
                else:
                    combined.append(b or a)
            header = combined
            data_start += 1
        else:
            # treat as data row
            pass

    # width = max header/data columns
    data_end_rows = raw_rows[data_start:]
    # remove footer/note rows
    note_rows = []
    clean_data_rows = []
    for j, r in enumerate(data_end_rows):
        nonempty = [clean_cell_text(c) for c in r if clean_cell_text(c)]
        if not nonempty:
            continue
        first = nonempty[0]
        if (len(nonempty) <= 1 and re.match(r"^(note|notes|source|abbrev|abbreviations|total|sum|mean|average|sd|数据来源|注|说明|合计|总计)\b", first, re.I)) or (
            re.match(r"^(note|source|abbrev|数据来源|注[:：]|说明[:：])", first, re.I) and len(nonempty) <= 2
        ):
            note_rows.append(" | ".join(nonempty))
            continue
        if re.match(r"^\s*#", first):
            note_rows.append(first)
            continue
        # ragged rows are kept, padded; footer with many empty cells not dropped
        clean_data_rows.append(r)

    # Header names and units
    ncols = max([len(header)] + [len(r) for r in clean_data_rows[:20]] if clean_data_rows else [len(header)])
    header_cells = [clean_cell_text(header[i]) if i < len(header) else "" for i in range(ncols)]
    header_units = [col_units[i] if i < len(col_units) else None for i in range(ncols)]
    # split units embedded in header
    header_stripped = []
    for i, h in enumerate(header_cells):
        base, u = extract_header_unit(h)
        header_stripped.append(base)
        if header_units[i] is None and u:
            header_units[i] = u
    # ensure unique raw headers
    raw_names = []
    seen_raw = Counter()
    for i, h in enumerate(header_stripped):
        name = h or f"column_{i+1}"
        seen_raw[name] += 1
        if seen_raw[name] > 1:
            name = f"{name}__{seen_raw[name]}"
        raw_names.append(name)

    # map raw headers to canonical fields
    used_names: Counter = Counter()
    mapped_cols: list[str] = []
    column_map: list[dict[str, Any]] = []
    synthetic_fields: list[dict[str, Any]] = []
    for i, raw in enumerate(raw_names):
        target = None
        nk = norm_key(raw)
        if nk in alias_index:
            target = alias_index[nk]["name"]
        else:
            best = None
            best_ratio = 0.0
            for a, f in alias_index.items():
                if not a:
                    continue
                r = SequenceMatcher(None, nk, a).ratio()
                if r > best_ratio:
                    best_ratio, best = r, f
            if best is not None and best_ratio >= 0.90:
                target = best["name"]
        if target:
            if used_names[target]:
                # duplicate column mapped to same field -> keep unique suffix, smaller alias
                used_names[target] += 1
                col = f"{target}__{used_names[target]}"
                sp = dict(next(f for f in fields if f["name"] == target))
                sp["name"] = col
                sp["aliases"] = []
                synthetic_fields.append(sp)
            else:
                used_names[target] += 1
                col = target
            matched = True
            source_field = target
        else:
            col = sanitize_column_name(raw)
            base = col
            n = 1
            while col in mapped_cols or col in {f["name"] for f in fields} or col in {f["name"] for f in synthetic_fields}:
                n += 1
                col = f"{base}__{n}"
            sp = _empty_spec(col, header_units[i])
            sp["aliases"] = [raw]
            sp["_origin"] = "unmapped_header"
            synthetic_fields.append(sp)
            matched = False
            source_field = None
        mapped_cols.append(col)
        column_map.append({
            "index": i, "raw_header": header_cells[i] if i < len(header_cells) else raw,
            "canonical": col, "matched_dictionary": matched, "dictionary_field": source_field,
            "header_unit": header_units[i],
        })

    # Build tables (split if repeated header rows inside data)
    segments = _split_rows_by_repeated_header([[header] + [r] for r in clean_data_rows], 0) if len(clean_data_rows) > 2 else [clean_data_rows]
    # _split_rows_by_repeated_header returns rows after header for each segment; fix first segment input
    if len(segments) == 1 and segments[0] == clean_data_rows:
        pass
    elif len(segments) > 1:
        pass
    else:
        segments = [clean_data_rows]

    # The helper above receives [header]+data and returns segments excluding header; ensure each segment starts with header
    tables = []
    global_row_offset = data_start
    for seg_idx, seg in enumerate(segments):
        seg_tables_rows = []
        sid = f"{table_id}" + (f"_part{seg_idx+1}" if len(segments) > 1 else "")
        for r in seg:
            # If segment starts with a repeated header row (because initial split lost header)
            if len(seg) > 0 and seg is not clean_data_rows and seg_idx > 0:
                pass
            padded = [str(r[i]) if i < len(r) else "" for i in range(ncols)]
            extra = [clean_cell_text(x) for x in r[ncols:] if clean_cell_text(x)] if len(r) > ncols else []
            rowdict = OrderedDict()
            for i, col in enumerate(mapped_cols):
                rowdict[col] = padded[i]
            rowdict["__raw_row__"] = padded
            if extra:
                rowdict["__extra_cells__"] = " | ".join(extra)
            seg_tables_rows.append(rowdict)
        tables.append({
            "table_id": sid,
            "source": source,
            "sheet": sheet,
            "encoding": meta.get("encoding"),
            "delimiter": meta.get("delimiter"),
            "parse_meta": meta.get("parse_meta", {}),
            "header_row_index": header_row_num,
            "columns_raw": header_cells[:ncols],
            "columns": mapped_cols,
            "column_map": column_map,
            "column_units": {mapped_cols[i]: header_units[i] for i in range(len(mapped_cols)) if header_units[i]},
            "rows": seg_tables_rows,
            "preamble": preamble,
            "notes": note_rows,
            "row_issues": [],
            "unmapped_columns": [m["canonical"] for m in column_map if not m["matched_dictionary"]],
        })
    return tables, synthetic_fields


def _structured_to_tables(obj: Any, source: str, table_id: str, meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert common JSON/YAML data shapes into raw row matrices and parse with dictionary later."""
    results: list[tuple[list[list[str]], str]] = []

    def add_shape(x: Any, tag: str):
        if isinstance(x, list):
            if not x:
                return
            if all(isinstance(it, dict) for it in x):
                cols = []
                for it in x:
                    for k in it.keys():
                        if k not in cols:
                            cols.append(str(k))
                rows = [[str(it.get(c, "")) if it.get(c) is not None else "" for c in cols] for it in x]
                results.append(([cols] + rows, tag))
            elif all(isinstance(it, (list, tuple)) for it in x):
                rows = [[str(v) if v is not None else "" for v in it] for it in x]
                results.append((rows, tag))
        elif isinstance(x, dict):
            # explicit column/row table shape: {"columns": [...], "rows": [[...], ...]}
            col_key = next((k for k in x.keys() if norm_key(k) in {norm_key(y) for y in ("columns", "fields", "schema", "headers", "column_names", "header")}), None)
            row_key = next((k for k in x.keys() if norm_key(k) in {norm_key(y) for y in ("rows", "data", "records", "values", "observations", "items")}), None)
            if col_key is not None and row_key is not None and isinstance(x.get(col_key), list) and isinstance(x.get(row_key), list) and x.get(row_key):
                hdr_raw = x[col_key]
                hdr = []
                for j, h in enumerate(hdr_raw):
                    if isinstance(h, dict):
                        hdr.append(str(h.get("name") or h.get("field") or h.get("column") or f"column_{j+1}"))
                    else:
                        hdr.append(str(h))
                rows = []
                for r in x[row_key]:
                    if isinstance(r, (list, tuple)):
                        rows.append([str(v) if v is not None else "" for v in r])
                    elif isinstance(r, dict):
                        rows.append([str(r.get(h, "")) if r.get(h) is not None else "" for h in hdr])
                if rows:
                    results.append(([hdr] + rows, tag))
                    return
            # dict of columns
            vals = list(x.values())
            if vals and all(isinstance(v, list) for v in vals):
                cols = [str(k) for k in x.keys()]
                n = max(len(v) for v in vals)
                rows = []
                for i in range(n):
                    rows.append([str(x[c][i]) if i < len(x[c]) and x[c][i] is not None else "" for c in cols])
                results.append(([cols] + rows, tag))
            elif vals and all(isinstance(v, dict) for v in vals):
                # records keyed by id -> fields
                cols = []
                for v in vals:
                    for k in v.keys():
                        if k not in cols:
                            cols.append(str(k))
                # include key as id column
                id_col = "record_id"
                rows = []
                for k, v in x.items():
                    rows.append([str(k)] + [str(v.get(c, "")) if v.get(c) is not None else "" for c in cols])
                results.append(([[id_col] + cols] + rows, tag))
            else:
                for k, v in x.items():
                    nk = norm_key(k)
                    if nk in {norm_key(x) for x in ("data", "rows", "records", "tables", "table", "data_tables", "observations", "measurements", "values", "items")}:
                        add_shape(v, f"{tag}.{k}")
        # other scalar shapes ignored

    add_shape(obj, source)
    out = []
    for idx, (rows, tag) in enumerate(results):
        # store raw matrix in pseudo-table; main will call build after dictionary available
        out.append({"raw_rows": rows, "source": tag, "table_id": f"{table_id}_json{idx+1}" if idx else table_id, "meta": meta})
    return out


def load_raw_tables(config: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load all data files and embedded data into raw table matrices."""
    raw_tables: list[dict[str, Any]] = []
    load_notes: list[dict[str, Any]] = []
    for f in config.get("data_files", []):
        rel = f["rel"]
        try:
            data = Path(f["path"]).read_bytes()
            ext = f["ext"]
            if ext in (".xlsx", ".xlsm"):
                sheets = read_xlsx_sheets(data)
                for si, sh in enumerate(sheets):
                    raw_tables.append({
                        "raw_rows": sh["rows"], "source": f"{rel}#sheet={sh['name']}",
                        "table_id": f"T{len(raw_tables)+1}", "sheet": sh["name"],
                        "meta": {"encoding": "xlsx", "delimiter": None, "parse_meta": {"sheet": sh["name"]}},
                    })
            else:
                dec = decode_bytes(data)
                if ext in (".json", ".jsonl"):
                    if ext == ".jsonl":
                        obj = []
                        for ln in dec["text"].splitlines():
                            if ln.strip():
                                try:
                                    obj.append(json.loads(ln))
                                except Exception:
                                    pass
                    else:
                        try:
                            obj = json.loads(dec["text"])
                        except Exception:
                            from sdc_utils import load_structured_text
                            obj = load_structured_text(dec["text"])
                    # if it is metadata (not tabular) skip
                    if isinstance(obj, dict) and not any(norm_key(k) in {norm_key(x) for x in ("data", "rows", "records", "tables", "table", "observations", "measurements", "values", "items")} for k in obj):
                        load_notes.append({"file": rel, "note": "JSON file does not look like tabular data; skipped as data source", "keys": list(obj.keys())[:20] if isinstance(obj, dict) else None})
                        continue
                    raws = _structured_to_tables(obj, rel, f"T{len(raw_tables)+1}", {"encoding": dec["encoding"], "delimiter": None})
                    raw_tables.extend(raws)
                else:
                    parsed = parse_delimited(dec["text"], "\t" if ext == ".tsv" else None)
                    raw_tables.append({
                        "raw_rows": parsed["rows"], "source": rel, "table_id": f"T{len(raw_tables)+1}",
                        "sheet": None, "meta": {
                            "encoding": dec["encoding"], "delimiter": parsed.get("delimiter"),
                            "parse_meta": parsed.get("parse_meta", {}), "decode_notes": dec.get("notes", []),
                        },
                    })
        except Exception as e:
            load_notes.append({"file": rel, "error": f"could not load as table: {type(e).__name__}: {e}"})
    # embedded data in case.json
    for ent in config.get("embedded_data", []):
        raws = _structured_to_tables(ent["obj"], ent.get("origin", "case.json"), f"T{len(raw_tables)+1}", {"encoding": "case.json", "delimiter": None})
        if raws:
            raw_tables.extend(raws)
        else:
            load_notes.append({"source": ent.get("origin"), "note": "embedded data could not be converted to a table"})
    return raw_tables, load_notes


def build_tables_from_raw(raw_tables: list[dict[str, Any]], fields: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert raw matrices to table objects using dictionary mapping; returns (tables, fields, notes)."""
    tables: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    all_fields = list(fields)
    for raw in raw_tables:
        if not raw.get("raw_rows"):
            notes.append({"source": raw.get("source"), "note": "empty raw matrix"})
            continue
        t, syn = build_table_from_rows(
            raw["raw_rows"], raw["source"], all_fields, raw["table_id"], raw.get("meta", {}), raw.get("sheet")
        )
        # add synthetic fields to global field list so downstream specs exist
        existing = {norm_key(f["name"]) for f in all_fields}
        for sf in syn:
            k = norm_key(sf["name"])
            if k not in existing:
                all_fields.append(sf)
                existing.add(k)
        tables.extend(t)
        if not t:
            notes.append({"source": raw.get("source"), "note": "no rows parsed after header/footer detection"})
    return tables, all_fields, notes


# ---------------------------------------------------------------------------
# long-format detection / effective field spec
# ---------------------------------------------------------------------------

def build_field_lookup(fields: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    lookup = {}
    for f in fields:
        for a in [f.get("name", ""), f.get("raw_name", "")] + f.get("aliases", []):
            if not a:
                continue
            k = norm_key(a)
            lookup[k] = f
    return lookup


def detect_long_mode(table: dict[str, Any], fields_lookup: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    cols = table["columns"]
    metric_col = None
    for c in cols:
        nk = norm_key(c)
        canon = norm_key(re.sub(r"__\d+$", "", c))
        if canon in {norm_key(x) for x in METRIC_COL_HINTS} or nk in {norm_key(x) for x in METRIC_COL_HINTS}:
            metric_col = c
            break
    if metric_col is None:
        # field spec role hints
        for c in cols:
            f = fields_lookup.get(norm_key(c))
            if f and re.search(r"(metric|variable|analyte|parameter|indicator|指标|变量)", c, re.I) and f.get("type") in ("text", "categorical", "auto"):
                # require values look like repeated metric names
                metric_col = c
                break
    if metric_col is None:
        return None
    value_col = None
    for c in cols:
        if c == metric_col:
            continue
        nk = norm_key(c)
        if nk in {norm_key(x) for x in VALUE_COL_HINTS}:
            value_col = c
            break
    if value_col is None:
        # choose first numeric-looking non-key column
        for c in cols:
            if c == metric_col:
                continue
            f = fields_lookup.get(norm_key(c))
            if f and f.get("type") in ("numeric", "integer"):
                value_col = c
                break
    if value_col is None:
        return None
    # require at least some repeated metric names and numeric-ish values
    metric_vals = [clean_cell_text(r.get(metric_col, "")) for r in table["rows"][:200]]
    uniq = {v for v in metric_vals if v}
    if len(uniq) < 2 and len(table["rows"]) > 3:
        return None
    numeric_like = sum(1 for r in table["rows"][:200] if parse_number(r.get(value_col, ""))["value"] is not None)
    if numeric_like == 0:
        return None
    unit_col = None
    for c in cols:
        if c == metric_col or c == value_col:
            continue
        nk = norm_key(c)
        if nk in {norm_key(x) for x in UNIT_COL_HINTS} or nk.endswith("unit"):
            unit_col = c
            break
    return {"metric_col": metric_col, "value_col": value_col, "unit_col": unit_col}


def overlay_spec(base: dict[str, Any], metric_spec: dict[str, Any] | None, row_unit: str | None = None, header_unit: str | None = None) -> dict[str, Any]:
    eff = dict(base)
    if metric_spec:
        for k in ("type", "target_unit", "unit", "source_unit", "min", "max", "hard_min", "hard_max",
                  "missing_codes", "invalid_codes", "allowed_values", "lod", "loq", "decimals",
                  "molar_mass", "explicit_conversion", "required", "rule_meta", "rules"):
            v = metric_spec.get(k)
            if v not in (None, "", [], {}):
                if k in ("missing_codes", "invalid_codes") and eff.get(k):
                    eff[k] = list(dict.fromkeys(list(eff.get(k) or []) + list(v)))
                elif k == "explicit_conversion" and isinstance(v, dict) and isinstance(eff.get(k), dict):
                    merged_conv = dict(eff[k])
                    merged_conv.update(v)
                    eff[k] = merged_conv
                else:
                    eff[k] = v
        # type auto from metric spec shouldn't erase base numeric if metric has none
    # source unit precedence: cell unit handled in clean_cell; here row unit > header unit > metric source > base source
    if row_unit and clean_cell_text(row_unit):
        eff["source_unit"] = clean_cell_text(row_unit)
    elif header_unit and clean_cell_text(header_unit):
        eff["source_unit"] = clean_cell_text(header_unit)
    elif metric_spec and metric_spec.get("source_unit"):
        eff["source_unit"] = metric_spec["source_unit"]
    # target priority: metric target/unit, then base target
    if metric_spec:
        mt = metric_spec.get("target_unit") or metric_spec.get("unit")
        if mt:
            eff["target_unit"] = mt
            eff["unit"] = mt
    return eff


# ---------------------------------------------------------------------------
# value cleaning
# ---------------------------------------------------------------------------

def _num_set(vals: list[str]) -> set[Decimal]:
    out = set()
    for v in vals:
        try:
            out.add(Decimal(clean_cell_text(v).replace("−", "-").replace(",", "")))
        except Exception:
            pass
    return out


def _normalize_token(v: any) -> str:
    s = clean_cell_text(v)
    s = s.replace("−", "-").replace("–", "-").replace("—", "-")
    return s


def _token_variants(v: any) -> set[str]:
    s = _normalize_token(v)
    low = s.casefold()
    out = {low}
    low2 = low.rstrip(".")
    out.add(low2)
    nk = norm_key(s)
    if nk:
        out.add(nk)
    return out


def _token_matches(raw: Any, codes: list[Any] | tuple[Any, ...] | set[Any]) -> bool:
    """Match a cell token against missing/invalid codes without punctuation-only false hits.

    Numeric codes (e.g. -999, 9999, 0) are compared numerically and never via punctuation
    stripping, so 999 does not match -999.
    """
    s = _normalize_token(raw)
    low = s.casefold().strip()
    low_nodot = low.rstrip(".")
    nk = norm_key(s)
    raw_pn = parse_number(s)
    raw_numeric = raw_pn["value"] if raw_pn["status"] in ("number", "below_limit", "above_limit") else None
    for c in codes or []:
        cs = _normalize_token(c).casefold().strip()
        if not cs and not low:
            return True
        if low == cs or low_nodot == cs.rstrip("."):
            return True
        cp = parse_number(_normalize_token(c))
        if cp["value"] is not None and cp["status"] in ("number", "below_limit", "above_limit"):
            if raw_numeric is not None and raw_numeric == cp["value"]:
                return True
            continue
        cnk = norm_key(c)
        if nk and cnk and nk == cnk:
            return True
    return False


def infer_column_types(table: dict[str, Any], fields: list[dict[str, Any]], long_mode: dict[str, Any] | None) -> None:
    """Resolve 'auto' field types for this table based on name and values."""
    spec_by_name = {f["name"]: f for f in fields}
    skip_cols = set()
    if long_mode:
        skip_cols.add(long_mode["metric_col"])
        skip_cols.add(long_mode["value_col"])
        if long_mode.get("unit_col"):
            skip_cols.add(long_mode["unit_col"])
    for col in table["columns"]:
        if col in skip_cols:
            continue
        f = spec_by_name.get(col)
        if not f or f.get("type") not in ("auto",):
            continue
        if KEYISH_NAME_RE.search(col) or CONTEXT_NAME_RE.search(col) or re.search(r"(name|label|code|id|group|site|position|batch|metric|unit|date|time|note|description|类别|名称|编号|组|单位|日期)", col, re.I):
            f["type"] = "text"
            continue
        vals = [r.get(col, "") for r in table["rows"] if clean_cell_text(r.get(col, ""))]
        if not vals:
            continue
        numeric = sum(1 for v in vals[:300] if parse_number(v)["value"] is not None and parse_number(v)["status"] in ("number", "below_limit", "above_limit"))
        ratio = numeric / len(vals[:300])
        if ratio >= 0.55:
            f["type"] = "numeric"
        elif f.get("allowed_values"):
            f["type"] = "categorical"
        else:
            f["type"] = "text"
    if long_mode:
        # ensure metric column text, value column numeric unless spec says otherwise
        for f in fields:
            if f["name"] == long_mode["metric_col"] and f.get("type") == "auto":
                f["type"] = "text"
            if f["name"] == long_mode["value_col"] and f.get("type") == "auto":
                f["type"] = "numeric"


def _extract_leading_unit(suffix: str) -> str:
    s = clean_cell_text(suffix)
    if not s:
        return ""
    # parenthesized unit only
    m = re.match(r"^\(([^)]+)\)\s*$", s)
    if m and unit_info(m.group(1)) is not None:
        return clean_cell_text(m.group(1))
    # take prefix before explanatory punctuation
    cand = re.split(r"\s*[\(\[,;]\s*", s)[0].strip()
    if cand and unit_info(cand) is not None:
        return cand
    # try whole suffix if short and unit-like
    if len(s) <= 24 and unit_info(s) is not None:
        return s
    # try first token/expression up to space before words like dry
    for k in range(len(s), 0, -1):
        part = s[:k].strip()
        if unit_info(part) is not None:
            return part
    return s if len(s) <= 24 else cand


def parse_date_text(raw: str) -> tuple[str | None, str | None]:
    s = clean_cell_text(raw)
    if not s:
        return None, None
    # ISO-ish YYYY-MM-DD or YYYY/MM/DD with optional time
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$", s)
    if m:
        y, mo, d, hh, mm, ss = m.groups()
        if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
            out = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
            if hh is not None:
                out += f"T{int(hh):02d}:{int(mm):02d}:{int(ss or 0):02d}"
            return out, None
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:[ T](\d{1,2}):(\d{2}))?$", s)
    if m:
        a, b, y, hh, mm = m.groups()
        a, b = int(a), int(b)
        ambiguous = None
        if a > 12 and b <= 12:
            mo, d = b, a
        elif b > 12 and a <= 12:
            mo, d = a, b
        elif a <= 12 and b <= 12:
            mo, d = a, b
            ambiguous = "MM/DD/YYYY assumed; DD/MM/YYYY also possible"
        else:
            return None, "invalid_date_components"
        out = f"{int(y):04d}-{mo:02d}-{d:02d}"
        if hh is not None:
            out += f"T{int(hh):02d}:{int(mm):02d}:00"
        return out, ambiguous
    return None, "unrecognized_date_format"


def _safe_linear_formula(formula: str, x: Decimal) -> Decimal | None:
    """Evaluate a simple arithmetic formula in x/value without arbitrary code execution."""
    import ast
    expr = clean_cell_text(formula)
    if not expr:
        return None
    # allow forms like "= x * 100", "value*100 + 32", strip unit words around
    expr = expr.lstrip("=").strip()
    if len(expr) > 120:
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except Exception:
        return None
    allowed_nodes = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load,
                     ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd)

    def ev(node: Any) -> Decimal:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name) and node.id in ("x", "value", "v"):
            return x
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -ev(node.operand)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd):
            return ev(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
        raise ValueError("unsupported formula node")

    try:
        if any(not isinstance(n, allowed_nodes) for n in ast.walk(tree)):
            return None
        return ev(tree)
    except Exception:
        return None


def _explicit_conversion(val: Decimal, source_unit: str, target_unit: str, spec: dict[str, Any]) -> dict[str, Any] | None:
    """Apply a rule/dictionary supplied linear conversion factor, offset, mapping or formula."""
    ec = spec.get("explicit_conversion")
    if not ec:
        return None
    if not isinstance(ec, dict):
        ec = {"conversion_factor": ec}
    # unwrap nested conversion/explicit_conversion containers
    for _ in range(2):
        if isinstance(ec, dict) and len(ec) == 1:
            k0 = list(ec.keys())[0]
            if k0 in ("conversion", "explicit_conversion") and isinstance(ec[k0], (dict, int, float, str)):
                ec = ec[k0] if isinstance(ec[k0], dict) else {"conversion_factor": ec[k0]}
                continue
        break
    if not isinstance(ec, dict):
        return None

    def norm_u(u: Any) -> str:
        ui = unit_info(str(u))
        return (ui["dimension"], ui["factor"]) if ui else (None, None)

    factor: Decimal | None = None
    offset = Decimal(0)
    formula = None
    notes: list[str] = []

    def dec(v: Any) -> Decimal | None:
        if v is None or v == "":
            return None
        try:
            return Decimal(str(v).strip())
        except Exception:
            return None

    # look for keyed per-unit mappings
    mapping = None
    for mk in ("units", "unit_map", "unit_conversion", "mapping"):
        if isinstance(ec.get(mk), dict):
            mapping = ec[mk]
            break
    # direct per-unit keys in ec
    if mapping is None and ec and all(isinstance(vv, (dict, int, float, str)) for vv in ec.values()):
        unit_like_keys = [k for k in ec.keys() if unit_info(str(k)) is not None]
        if len(unit_like_keys) >= 1 and len(unit_like_keys) == len([k for k in ec if k not in ("factor", "offset", "add", "conversion_factor", "multiply_by", "formula")]):
            mapping = {k: ec[k] for k in unit_like_keys}
    if mapping:
        chosen = None
        for k, v in mapping.items():
            ui_k, ui_s = norm_u(k), norm_u(source_unit)
            if k == source_unit or (ui_k[1] is not None and ui_s[1] is not None and ui_k == ui_s):
                chosen = v
                break
        if chosen is None:
            return None
        if isinstance(chosen, dict):
            sub = _explicit_conversion(val, source_unit, target_unit, {"explicit_conversion": chosen})
            return sub
        factor = dec(chosen)
    if factor is None:
        for fk in ("conversion_factor", "multiply_by", "factor", "unit_factor"):
            if fk in ec:
                factor = dec(ec[fk])
                if factor is not None:
                    break
        conv_val = ec.get("conversion")
        if factor is None and isinstance(conv_val, (int, float, str)):
            factor = dec(conv_val)
    if factor is None:
        for ak in ("offset", "add"):
            if ak in ec:
                d = dec(ec[ak])
                if d is not None:
                    offset = d
                    break
        if "formula" in ec and isinstance(ec["formula"], str) and ec["formula"].strip():
            formula = ec["formula"]
            res = _safe_linear_formula(formula, val)
            if res is not None:
                return {"value": res, "factor": None, "offset": None, "formula": formula, "notes": ["formula:" + formula]}
        return None
    for ak in ("offset", "add"):
        if ak in ec:
            d = dec(ec[ak])
            if d is not None:
                offset = d
                break
    out = val * factor + offset
    return {"value": out, "factor": factor, "offset": offset if offset != 0 else None, "formula": None, "notes": notes}


def clean_cell(raw_value: Any, spec: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    context = context or {}
    raw_str = "" if raw_value is None else str(raw_value)
    s = clean_cell_text(raw_str)
    result: dict[str, Any] = {
        "raw": raw_str, "cleaned": None, "display": "", "status": "valid", "flags": [], "notes": [],
        "unit_raw": "", "unit_target": spec.get("target_unit") or spec.get("unit") or "",
        "unit_converted": None, "conversion_factor": None, "value_original": None,
        "value_numeric": None, "threshold": None, "action": "none", "rule_source": "",
    }
    issues: list[dict[str, Any]] = []

    def add_flag(flag: str):
        if flag not in result["flags"]:
            result["flags"].append(flag)

    def add_issue(issue_type: str, action: str, detail: str = ""):
        issues.append({"issue_type": issue_type, "action": action, "detail": detail})

    # cell-level mojibake repair (in case file decoding was ambiguous or mixed)
    if any(ord(ch) > 127 or (ord(ch) < 32 and ch not in "\n\r\t") for ch in s):
        rep, changed = repair_mojibake(s)
        if changed:
            result["notes"].append("cell_mojibake_repaired")
            add_issue("encoding_mojibake", "repaired_text", "UTF-8 mojibake repaired at cell level")
            s = clean_cell_text(rep)
            raw_str = s

    field_missing_codes = list(spec.get("missing_codes", []) or [])
    field_invalid_codes = list(spec.get("invalid_codes", []) or [])
    typ = spec.get("type", "auto")
    name = spec.get("name", "")
    id_like = bool(KEYISH_NAME_RE.search(name) or re.search(r"(^|_)(id|code|name|label|group|batch|site|position|date|time)($|_)|编号|名称|类别|组别|批次|日期|时间", name, re.I))
    freetext = bool(re.search(r"(^|_)(note|notes|comment|comments|description|remark|remarks|memo|备注|说明|注)($|_)", name, re.I))

    # 0) free-text note/comment fields: preserve text, do not treat words such as "missing" or "below LOD" as data codes
    if freetext and typ in ("text", "auto", "categorical"):
        result["cleaned"] = s
        result["display"] = s
        return {"result": result, "issues": issues}

    # 1) empty / missing tokens
    if s == "":
        result.update({"status": "missing", "action": "left_blank", "cleaned": None, "display": ""})
        add_flag("missing")
        add_issue("missing_empty", "left_blank_not_imputed", "empty cell")
        return {"result": result, "issues": issues}
    if _token_matches(s, field_missing_codes) or _token_matches(s, MISSING_COMMON):
        code = next((c for c in field_missing_codes if _token_matches(s, [c])), s)
        matched_field_code = _token_matches(s, field_missing_codes)
        result.update({"status": "missing", "action": "left_blank", "cleaned": None, "display": ""})
        add_flag("missing")
        detail = f"missing token {s!r}"
        if matched_field_code:
            detail += f" matched field code {code!r}"
        add_issue("missing_token", "left_blank_not_imputed", detail)
        return {"result": result, "issues": issues}
    if _token_matches(s, field_invalid_codes):
        result.update({"status": "invalid_sentinel", "action": "left_blank", "cleaned": None, "display": ""})
        add_flag("invalid")
        add_issue("invalid_code", "left_blank_not_imputed", f"field invalid code {s!r}")
        return {"result": result, "issues": issues}

    # 2) not detected / censored text
    if _token_matches(s, NOT_DETECTED_COMMON) or re.match(r"^\s*(<|<=|≤)\s*(lod|loq|dl|mdl)?\s*$", s, re.I):
        thr = spec.get("lod")
        result.update({"status": "below_lod", "action": "left_blank", "cleaned": None, "display": "", "threshold": decimal_str(thr) if thr is not None else None})
        add_flag("below_lod")
        add_issue("not_detected", "left_blank_not_imputed", f"non-detect/censored token {s!r}" + (f"; threshold={decimal_str(thr)}" if thr is not None else "; no numeric threshold"))
        return {"result": result, "issues": issues}

    # 3) numeric parsing for numeric/integer/auto non-ID fields
    pn = parse_number(s, context.get("decimal_comma"))
    is_numeric_type = typ in ("numeric", "integer", "float", "double", "number")
    if typ == "auto" and not id_like:
        # auto: treat as numeric only if parse result is a plain number/bound and there is no text suffix except unit
        if pn["status"] in ("number", "below_limit", "above_limit") and (not pn["unit_in_cell"] or unit_info(_extract_leading_unit(pn["unit_in_cell"])) is not None):
            is_numeric_type = True
    if is_numeric_type:
        if pn["status"] in ("empty",):
            result.update({"status": "missing", "action": "left_blank"})
            add_flag("missing")
            add_issue("missing_empty", "left_blank_not_imputed")
            return {"result": result, "issues": issues}
        if pn["status"] == "invalid":
            result.update({"status": "invalid", "action": "left_blank", "cleaned": None, "display": ""})
            add_flag("invalid")
            add_issue("invalid_numeric", "left_blank_not_imputed", f"could not parse numeric value {s!r} ({','.join(pn.get('notes', []))})")
            return {"result": result, "issues": issues}
        val: Decimal = pn["value"]
        result["value_original"] = decimal_str(val)
        # numeric sentinel codes
        sentinel_vals = set(_num_set(spec.get("invalid_codes", []))) | set(_num_set(spec.get("missing_codes", [])))
        # common sentinels are treated as missing unless field explicitly lists numeric range containing them
        global_sentinels = _num_set(list(SENTINEL_COMMON))
        if val in sentinel_vals:
            result.update({"status": "invalid_sentinel", "action": "left_blank", "cleaned": None, "display": ""})
            add_flag("invalid")
            add_issue("sentinel_value", "left_blank_not_imputed", f"numeric sentinel {decimal_str(val)} matched field code")
            return {"result": result, "issues": issues}
        if val in global_sentinels:
            result.update({"status": "missing_sentinel", "action": "left_blank", "cleaned": None, "display": ""})
            add_flag("missing")
            add_issue("sentinel_value", "left_blank_not_imputed", f"common sentinel value {decimal_str(val)} treated as missing, not numeric")
            return {"result": result, "issues": issues}
        # censored numeric
        if pn["status"] == "below_limit":
            thr = spec.get("lod")
            thr_out = val if val is not None else thr
            result.update({"status": "below_lod", "action": "left_blank", "cleaned": None, "display": "", "threshold": decimal_str(thr_out) if thr_out is not None else None})
            add_flag("below_lod")
            add_issue("below_detection_limit", "left_blank_not_imputed", f"censored as <{decimal_str(val)}; not substituted with 0 or LOD/2")
            return {"result": result, "issues": issues}
        if pn["status"] == "above_limit":
            result.update({"status": "above_limit", "action": "left_blank", "cleaned": None, "display": "", "threshold": decimal_str(val)})
            add_flag("above_limit")
            add_issue("above_limit", "left_blank_not_imputed", f"censored as >{decimal_str(val)}; not substituted")
            return {"result": result, "issues": issues}
        # source unit
        suffix_raw = clean_cell_text(pn.get("unit_in_cell", ""))
        cell_unit = _extract_leading_unit(suffix_raw)
        # footnote markers attached to numbers (95a, 95*, 95†) are not units
        if suffix_raw and unit_info(cell_unit) is None and re.match(
            r"^\s*(?:[*†‡§¶#]+|\d{1,2}|[A-Za-z])(?:\s*[,;]\s*(?:[*†‡§¶#]+|\d{1,2}|[A-Za-z]))*\s*$", suffix_raw
        ):
            add_flag("footnote_marker")
            add_issue("footnote_marker_ignored", "kept_value_stripped_marker", f"footnote marker {suffix_raw!r} stripped from numeric value")
            result["notes"].append("footnote_marker_ignored")
            cell_unit = ""
        source_unit = cell_unit or clean_cell_text(spec.get("source_unit") or spec.get("unit") or "")
        target_unit = clean_cell_text(spec.get("target_unit") or spec.get("unit") or "")
        result["unit_raw"] = source_unit
        result["unit_target"] = target_unit
        if pn.get("notes"):
            result["notes"].extend(pn["notes"])
            if any("ambiguous" in n for n in pn["notes"]):
                add_issue("ambiguous_decimal_separator", "parsed_with_note", f"{s!r}: {', '.join(pn['notes'])}")
            if any("uncertainty_suffix_ignored" in n for n in pn["notes"]):
                add_flag("uncertainty_metadata")
                add_issue("reported_uncertainty_ignored", "kept_numeric_flagged", "reported ± uncertainty present; central value retained, uncertainty not represented in numeric column")
            if any("scientific_notation_normalized" in n for n in pn["notes"]):
                add_flag("scientific_notation")
                result["notes"].append("scientific_notation_normalized")
        # convert unit
        converted_val = val
        if target_unit:
            cv = None
            if source_unit != target_unit or not source_unit:
                exp_cv = _explicit_conversion(val, source_unit, target_unit, spec)
                if exp_cv is not None:
                    cv = {"status": "converted", "value": exp_cv["value"], "factor": exp_cv.get("factor"), "offset": exp_cv.get("offset"), "formula": exp_cv.get("formula")}
                    if exp_cv.get("notes"):
                        result["notes"].extend(exp_cv["notes"])
                    if not source_unit:
                        result["notes"].append("explicit_conversion_without_source_unit")
                        add_flag("unit_assumption")
            if cv is None:
                cv = convert_value(val, source_unit or None, target_unit, spec)
            if cv["status"] in ("converted", "same"):
                converted_val = cv["value"]
                result["unit_converted"] = target_unit
                if cv.get("factor") is not None:
                    result["conversion_factor"] = str(cv["factor"])
                if cv["status"] == "converted":
                    add_flag("unit_converted")
                    result["notes"].append("unit_converted")
                    detail = f"{decimal_str(val)} {source_unit or '(unitless)'} -> {decimal_str(converted_val)} {target_unit}"
                    if cv.get("formula"):
                        detail += f"; formula={cv.get('formula')}"
                    else:
                        detail += f"; factor={cv.get('factor')}"
                        if cv.get("offset") is not None:
                            detail += f", offset={cv.get('offset')}"
                    add_issue("unit_conversion", "converted", detail)
                if cv.get("assumption"):
                    result["notes"].append("assumption:" + str(cv["assumption"]))
                    add_issue("unit_conversion_assumption", "flagged", str(cv["assumption"]))
                if cv.get("notes"):
                    result["notes"].extend(cv["notes"])
            elif cv["status"] == "unit_missing":
                add_flag("source_unit_missing")
                add_issue("source_unit_missing", "kept_numeric_flagged", f"no source unit for target {target_unit}; value kept un-converted and flagged")
                result["unit_converted"] = None
            else:
                add_flag("unit_unconverted")
                add_issue("unit_unconverted", "kept_numeric_flagged", f"cannot convert {source_unit!r} -> {target_unit!r}: {','.join(cv.get('notes', []))}; value kept in source unit")
                result["unit_converted"] = None
        else:
            # no target unit; still note unit provenance
            result["unit_converted"] = source_unit or ""
        # explicit rounding only if requested
        if spec.get("decimals") is not None:
            try:
                quant = Decimal(1).scaleb(-int(spec["decimals"]))
                rounded = converted_val.quantize(quant, rounding=ROUND_HALF_UP)
                if rounded != converted_val:
                    add_issue("rounded", "rounded_by_rule", f"rounded to {spec['decimals']} decimals per rule")
                converted_val = rounded
            except Exception:
                pass
        result["value_numeric"] = converted_val
        # LOD/LOQ flags (do not blank unless explicitly required)
        lod = spec.get("lod")
        loq = spec.get("loq")
        if lod is not None and converted_val < lod and source_unit == target_unit or (lod is not None and converted_val < lod):
            add_flag("below_lod_value")
            add_issue("value_below_lod", "kept_flagged", f"{decimal_str(converted_val)} < LOD {decimal_str(lod)}; retained with flag")
        if loq is not None and converted_val < loq:
            add_flag("below_loq_value")
            add_issue("value_below_loq", "kept_flagged", f"{decimal_str(converted_val)} < LOQ {decimal_str(loq)}; retained with flag")
        # range checks
        hard_min, hard_max = spec.get("hard_min"), spec.get("hard_max")
        minv, maxv = spec.get("min"), spec.get("max")
        out_hard = (hard_min is not None and converted_val < hard_min) or (hard_max is not None and converted_val > hard_max)
        out_soft = (minv is not None and converted_val < minv) or (maxv is not None and converted_val > maxv)
        if out_hard or out_soft:
            bounds = []
            if minv is not None: bounds.append(f"min={decimal_str(minv)}")
            if maxv is not None: bounds.append(f"max={decimal_str(maxv)}")
            if hard_min is not None: bounds.append(f"hard_min={decimal_str(hard_min)}")
            if hard_max is not None: bounds.append(f"hard_max={decimal_str(hard_max)}")
            policy = _resolve_outlier_action(spec, context, hard=out_hard)
            if out_hard:
                add_flag("out_of_range_hard")
                issue_type = "out_of_range_hard"
            else:
                add_flag("out_of_range_qc")
                issue_type = "out_of_range_qc"
            add_issue(issue_type, policy, f"value {decimal_str(converted_val)} outside bounds ({', '.join(bounds)})")
            if policy == "exclude_row":
                result["status"] = "out_of_range_excluded"
                result["action"] = policy
                result["cleaned"] = converted_val
                result["display"] = decimal_str(converted_val)
                return {"result": result, "issues": issues}
            if policy == "set_blank":
                result.update({"status": "out_of_range", "action": "set_blank", "cleaned": None, "display": ""})
                return {"result": result, "issues": issues}
            # keep_flag
            result["status"] = "out_of_range_flagged"
        # allowed values numeric
        if spec.get("allowed_values") is not None:
            allowed = spec["allowed_values"]
            if isinstance(allowed, dict):
                allowed_vals = list(allowed.keys())
            else:
                allowed_vals = list(allowed)
            ok = False
            for av in allowed_vals:
                try:
                    if Decimal(str(av)) == converted_val:
                        ok = True
                        break
                except Exception:
                    pass
            if not ok:
                add_flag("category_not_allowed")
                add_issue("value_not_allowed", "kept_flagged", f"{decimal_str(converted_val)} not in allowed values {allowed_vals}")
        # format output
        if spec.get("type") == "integer" and converted_val == converted_val.to_integral_value():
            display = str(int(converted_val))
        else:
            display = decimal_str(converted_val)
        result["cleaned"] = converted_val
        result["display"] = display
        if result["status"] == "valid" and result["flags"]:
            result["status"] = "valid_flagged"
        return {"result": result, "issues": issues}

    # 4) text / categorical / date / boolean handling
    text = s
    if typ == "date":
        iso, amb = parse_date_text(text)
        if iso:
            result["cleaned"] = iso
            result["display"] = iso
            if amb:
                result["notes"].append(amb)
                add_issue("date_ambiguity", "parsed_with_note", amb)
            return {"result": result, "issues": issues}
        else:
            result.update({"status": "invalid_date", "action": "kept_text_flagged", "cleaned": text, "display": text})
            add_flag("invalid_date")
            add_issue("invalid_date", "kept_text_flagged", f"date format not recognized: {s!r}")
            return {"result": result, "issues": issues}
    if typ == "boolean":
        b = parse_bool(text)
        if b is not None:
            result["cleaned"] = b
            result["display"] = "true" if b else "false"
            return {"result": result, "issues": issues}
        add_flag("invalid_boolean")
        result.update({"status": "invalid_boolean", "action": "kept_text_flagged", "cleaned": text, "display": text})
        add_issue("invalid_boolean", "kept_text_flagged", f"not a boolean token: {s!r}")
        return {"result": result, "issues": issues}
    # categorical allowed values mapping
    if spec.get("allowed_values") is not None:
        allowed = spec["allowed_values"]
        mapping = {}
        if isinstance(allowed, dict):
            for k, v in allowed.items():
                mapping[clean_cell_text(k).casefold()] = clean_cell_text(v)
                mapping[norm_key(k)] = clean_cell_text(v)
        else:
            for v in allowed:
                mapping[clean_cell_text(v).casefold()] = clean_cell_text(v)
                mapping[norm_key(v)] = clean_cell_text(v)
        key = text.casefold()
        nk = norm_key(text)
        hit = mapping.get(key, mapping.get(nk))
        if hit is not None:
            result["cleaned"] = hit
            result["display"] = hit
            return {"result": result, "issues": issues}
        result["cleaned"] = text
        result["display"] = text
        add_flag("category_not_allowed")
        result["status"] = "invalid_category"
        add_issue("category_not_allowed", "kept_text_flagged", f"{text!r} not in allowed values")
        return {"result": result, "issues": issues}
    # plain text: trim/collapse (already clean_cell_text); preserve case
    result["cleaned"] = text
    result["display"] = text
    return {"result": result, "issues": issues}


def _resolve_outlier_action(spec: dict[str, Any], context: dict[str, Any], hard: bool = False) -> str:
    # field-level explicit action wins
    candidates = []
    rm = spec.get("rule_meta") or {}
    for src in (rm, spec.get("raw") if isinstance(spec.get("raw"), dict) else {}):
        for key in ("out_of_range_action", "invalid_action", "qc_action", "action", "on_out_of_range", "outlier_action"):
            if isinstance(src, dict) and src.get(key) not in (None, ""):
                candidates.append(src.get(key))
    policy_text = " ".join(str(x) for x in candidates).lower()
    global_policy = clean_cell_text(context.get("outlier_policy", "")).lower()
    if not policy_text:
        policy_text = global_policy
    if policy_text:
        # negative wording must be checked before the positive action word it contains
        if re.search(r"(?:do not|don't|never|without|not)\s+(?:remove|exclude|delete|drop)|不删除|不剔除|不要删除|不要剔除|flag\s*only|flag_only|only\s+flag|仅标记|只标记|保留", policy_text):
            return "keep_flag"
        if re.search(r"exclude|drop|remove|剔除|删除|排除", policy_text):
            return "exclude_row"
        if re.search(r"set[_ ]?blank|nullify|null|blank|missing|置空|设为缺失", policy_text):
            return "set_blank"
        if re.search(r"keep|retain|flag|保留|标记", policy_text):
            return "keep_flag"
    return "set_blank" if hard else "keep_flag"


# ---------------------------------------------------------------------------
# table cleaning orchestration
# ---------------------------------------------------------------------------

def clean_table(
    table: dict[str, Any],
    fields: list[dict[str, Any]],
    directives: dict[str, Any],
    global_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fields_by_name = {f["name"]: f for f in fields}
    lookup = build_field_lookup(fields)
    long_mode = detect_long_mode(table, lookup)
    infer_column_types(table, fields, long_mode)
    # refresh lookup after type inference
    fields_by_name = {f["name"]: f for f in fields}
    for col in table["columns"]:
        if col not in fields_by_name:
            sp = _empty_spec(col, table.get("column_units", {}).get(col))
            fields.append(sp)
            fields_by_name[col] = sp
    # add synthetic/merged fields from global fields list if missing
    global_context = global_context or {}
    base_context = {
        "decimal_comma": global_context.get("decimal_comma"),
        "outlier_policy": directives.get("outlier_policy", ""),
    }
    processed_rows = []
    issues = []
    metric_unknown = Counter()
    row_counter = 0
    for row_idx, raw_row in enumerate(table["rows"]):
        row_counter += 1
        source_row = raw_row.get("__source_row__")
        if source_row is None:
            # table builder didn't preserve physical row; estimate from header + index
            source_row = (table.get("header_row_index") or 1) + row_idx + 1
        row_id = f"{table['table_id']}_r{row_counter:05d}"
        row_unit = None
        metric_spec = None
        if long_mode:
            metric_val = clean_cell_text(raw_row.get(long_mode["metric_col"], ""))
            metric_spec = lookup.get(norm_key(metric_val))
            if metric_spec is None:
                metric_unknown[metric_val] += 1
            if long_mode.get("unit_col"):
                row_unit = raw_row.get(long_mode["unit_col"], "")
        cleaned = OrderedDict()
        raw_values = OrderedDict()
        cells = OrderedDict()
        row_flags: list[str] = []
        row_statuses: list[str] = []
        for col in table["columns"]:
            raw_val = raw_row.get(col, "")
            raw_values[col] = raw_val
            base_spec = fields_by_name.get(col) or _empty_spec(col)
            header_unit = table.get("column_units", {}).get(col)
            if long_mode and col == long_mode["value_col"]:
                spec = overlay_spec(base_spec, metric_spec, row_unit=row_unit, header_unit=header_unit)
            else:
                spec = dict(base_spec)
                # apply this table's header unit as source unit if field doesn't explicitly have source unit from dict/rules
                if header_unit:
                    spec["source_unit"] = header_unit
                    if not spec.get("target_unit"):
                        spec["target_unit"] = header_unit
            # attach rule_meta from latest matching rule if not already merged
            if spec.get("rules") and not spec.get("rule_meta"):
                merged_meta = {}
                for rr in spec["rules"]:
                    r = rr.get("rule") or {}
                    for k in ("action", "out_of_range_action", "invalid_action", "missing_action", "qc_action", "condition", "expression", "qc_rule"):
                        if k in r and r[k] not in (None, ""):
                            merged_meta[k] = r[k]
                spec["rule_meta"] = merged_meta
            out = clean_cell(raw_val, spec, base_context)
            cr, cissues = out["result"], out["issues"]
            # special handling for long-format metric/unit columns: keep as text (no numeric parse)
            if long_mode and col in (long_mode["metric_col"], long_mode.get("unit_col")):
                # override if accidentally parsed as numeric
                cr2 = clean_cell(raw_val, {**spec, "type": "text"}, base_context)
                cr, cissues = cr2["result"], cr2["issues"]
            cells[col] = {
                "raw": cr["raw"], "status": cr["status"], "flags": cr["flags"], "notes": cr["notes"],
                "cleaned": cr["display"], "unit_raw": cr["unit_raw"], "unit_target": cr["unit_target"],
                "unit_converted": cr["unit_converted"], "conversion_factor": cr["conversion_factor"],
                "value_original": cr["value_original"], "threshold": cr["threshold"],
                "action": cr["action"], "rule_source": cr.get("rule_source", ""),
            }
            cleaned[col] = cr["display"]
            for fl in cr["flags"]:
                if fl not in row_flags:
                    row_flags.append(fl)
            if cr["status"] not in ("valid", "valid_flagged", "valid"):
                row_statuses.append(cr["status"])
            # issues get row/column context
            for iss in cissues:
                issues.append({
                    "row_id": row_id, "source_file": table.get("source"), "source_row": source_row,
                    "column": col, "raw_value": cr["raw"], "issue_type": iss["issue_type"],
                    "action": iss["action"], "detail": iss["detail"],
                    "rule_source": spec.get("rule_source", ""), "metric": clean_cell_text(raw_row.get(long_mode["metric_col"], "")) if long_mode else "",
                })
        # Long-format unit column should reflect the canonical target unit actually used for the value.
        if long_mode and long_mode.get("unit_col") and long_mode["unit_col"] in cells:
            vcell = cells.get(long_mode["value_col"], {})
            tgt_unit = clean_cell_text(vcell.get("unit_target", ""))
            if tgt_unit and vcell.get("status") not in ("missing", "missing_sentinel", "below_lod", "invalid", "invalid_sentinel"):
                ucol = long_mode["unit_col"]
                old_unit_display = cleaned.get(ucol, "")
                cleaned[ucol] = tgt_unit
                cells[ucol] = dict(cells[ucol])
                cells[ucol]["status"] = "valid"
                cells[ucol]["flags"] = []
                cells[ucol]["cleaned"] = tgt_unit
                cells[ucol]["notes"] = list(dict.fromkeys(list(cells[ucol].get("notes", [])) + ["unit_column_set_to_target_unit"]))
                if old_unit_display and clean_cell_text(old_unit_display) != tgt_unit:
                    issues.append({
                        "row_id": row_id, "source_file": table.get("source"), "source_row": source_row,
                        "column": ucol, "raw_value": raw_row.get(ucol, ""), "issue_type": "unit_column_updated",
                        "action": "updated_to_target_unit", "detail": f"source unit {old_unit_display!r} -> canonical target unit {tgt_unit!r}",
                        "rule_source": "", "metric": clean_cell_text(raw_row.get(long_mode["metric_col"], "")) if long_mode else "",
                    })
        # ragged row placeholder
        if raw_row.get("__extra_cells__"):
            issues.append({
                "row_id": row_id, "source_file": table.get("source"), "source_row": source_row,
                "column": "__extra_cells__", "raw_value": raw_row.get("__extra_cells__"), "issue_type": "extra_cells",
                "action": "preserved_in_audit_only", "detail": "row had more cells than header", "rule_source": "", "metric": "",
            })
            row_flags.append("extra_cells")
        row_status = "valid"
        if any(st not in ("valid", "valid_flagged") for st in row_statuses):
            row_status = "invalid_or_missing"
        if row_flags:
            row_status = "valid_flagged" if row_status == "valid" else row_status
        processed_rows.append({
            "row_id": row_id, "table_id": table["table_id"], "source_file": table.get("source"),
            "source_row": source_row, "cleaned": cleaned, "raw": raw_values, "cells": cells,
            "row_flags": row_flags, "row_status": row_status, "_order": len(processed_rows),
        })
    return {
        "table": table, "rows": processed_rows, "issues": issues, "long_mode": long_mode,
        "unmatched_metrics": [{"metric": k, "count": v} for k, v in metric_unknown.items()],
        "columns": table["columns"], "column_units": table.get("column_units", {}),
    }


# ---------------------------------------------------------------------------
# duplicate handling
# ---------------------------------------------------------------------------

def _dedupe_norm_cell(v: Any) -> str:
    s = clean_cell_text(v)
    if s == "":
        return "__MISSING__"
    s = s.casefold()
    s = re.sub(r"\s+", " ", s)
    # normalize numeric representations
    pn = parse_number(s)
    if pn["status"] in ("number", "below_limit", "above_limit") and pn["value"] is not None:
        return decimal_str(pn["value"])
    return s


def _dedupe_key_norm(v: Any, spec: dict[str, Any] | None = None) -> str:
    s = clean_cell_text(v)
    if s == "":
        return "__MISSING__"
    t = (spec or {}).get("type", "auto")
    if t in ("numeric", "integer"):
        pn = parse_number(s)
        if pn["value"] is not None and pn["status"] in ("number", "below_limit", "above_limit"):
            return decimal_str(pn["value"])
    # IDs/categories: case, whitespace, separator and punctuation variants (S-01 vs s 01 vs S_01)
    nk = norm_key(s)
    if nk:
        return nk
    return re.sub(r"\s+", " ", s.casefold()).strip()


def dedupe_rows(rows: list[dict[str, Any]], key_fields: list[str], fields: list[dict[str, Any]], directives: dict[str, Any], group_prefix: str = "DUP") -> dict[str, Any]:
    policy = clean_cell_text(directives.get("keep_policy", "") or "").lower()
    if not policy:
        dp = directives.get("duplicate_policy")
        if isinstance(dp, dict):
            for k in ("keep", "keep_policy", "policy", "rule"):
                if dp.get(k):
                    policy = clean_cell_text(dp[k]).lower()
        elif isinstance(dp, str):
            if re.search(r"first|last|complete|valid|recent|第一条|最后|完整|最新", dp, re.I):
                policy = dp.lower()
    if not policy:
        policy = "most_complete"
    key_fields = [k for k in key_fields if k in (rows[0]["cleaned"].keys() if rows else [])]
    spec_by_name = {f["name"]: f for f in fields}
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    no_key_groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    skipped_missing_key = 0
    for r in rows:
        if key_fields:
            key_vals = tuple(_dedupe_key_norm(r["cleaned"].get(k, ""), spec_by_name.get(k)) for k in key_fields)
            if all(v == "__MISSING__" for v in key_vals):
                skipped_missing_key += 1
                sig = tuple(_dedupe_norm_cell(v) for v in r["cleaned"].values())
                no_key_groups[sig].append(r)
            else:
                groups[key_vals].append(r)
        else:
            sig = tuple(_dedupe_norm_cell(v) for v in r["cleaned"].values())
            no_key_groups[sig].append(r)

    duplicate_groups = []
    removed_rows = []
    kept_rows: list[dict[str, Any]] = []
    kept_ids = set()
    dropped_ids = set()
    context_cols = [c for c in (rows[0]["cleaned"].keys() if rows else []) if c not in key_fields and CONTEXT_NAME_RE.search(c)]

    def group_score(r: dict[str, Any]) -> tuple:
        valid_count = sum(1 for c in r["cells"].values() if c["status"] in ("valid", "valid_flagged"))
        nonmissing = sum(1 for c in r["cells"].values() if c["cleaned"] not in (None, ""))
        flags = len(r.get("row_flags", []))
        return (valid_count, nonmissing, -flags, -int(r.get("_order", 0)))

    def choose_winner(items: list[dict[str, Any]]) -> tuple[dict[str, Any], str]:
        if "first" in policy or "第一" in policy:
            return min(items, key=lambda x: x.get("_order", 0)), "first_source_record"
        if "last" in policy or "最后" in policy:
            return max(items, key=lambda x: x.get("_order", 0)), "last_source_record"
        if "recent" in policy or "最新" in policy:
            # try date columns
            for c in context_cols:
                if "date" in c.lower() or "日期" in c:
                    return max(items, key=lambda x: (clean_cell_text(x["cleaned"].get(c, "")), -x.get("_order", 0))), "most_recent_date"
            return max(items, key=lambda x: x.get("_order", 0)), "last_source_record"
        if "complete" in policy or "valid" in policy or "完整" in policy:
            return max(items, key=group_score), "most_complete_most_valid_then_first"
        return max(items, key=group_score), "most_complete_most_valid_then_first"

    gid = 0
    for key_vals, items in groups.items():
        if len(items) == 1:
            continue
        gid += 1
        key_dict = dict(zip(key_fields, [clean_cell_text(x["cleaned"].get(k, "")) for k, x in zip(key_fields, [items[0]] * len(key_fields))])) if False else {
            k: clean_cell_text(items[0]["cleaned"].get(k, "")) for k in key_fields
        }
        # different context (batch/visit/date/site/etc.) may indicate distinct observations
        context_differs = False
        context_fields_differ = []
        for c in context_cols:
            vals = {_dedupe_norm_cell(it["cleaned"].get(c, "")) for it in items}
            if len(vals) > 1 and "__MISSING__" not in vals:
                context_differs = True
                context_fields_differ.append(c)
        exact_raw = len({tuple(it["raw"].get(c, "") for c in it["raw"].keys()) for it in items}) == 1
        conflict_cols = []
        for c in items[0]["cleaned"].keys():
            vals = {_dedupe_norm_cell(it["cleaned"].get(c, "")) for it in items}
            if len(vals) > 1:
                conflict_cols.append(c)
        # if auto-inferred key is only a sample id and context differs, do not merge
        auto_key = not any(f.get("primary_key") for f in fields if f["name"] in key_fields) and not any(
            k in ("primary_key", "primary_keys", "key", "keys", "id_columns", "unique_key") for k in directives
        )
        if auto_key and context_differs:
            duplicate_groups.append({
                "group_id": f"{group_prefix}{gid:04d}", "key_fields": key_fields, "key": key_dict,
                "status": "not_merged_context_differs", "context_fields_differ": context_fields_differ,
                "row_ids": [it["row_id"] for it in items], "kept_row_id": None,
                "reason": "same auto-inferred sample id but different batch/date/visit/site context; retained as distinct records",
                "conflicting_columns": conflict_cols, "exact_raw": exact_raw,
            })
            for it in items:
                it.setdefault("duplicate_group", f"{group_prefix}{gid:04d}")
            continue
        winner, reason = choose_winner(items)
        removed = [it for it in items if it is not winner]
        kept_ids.add(winner["row_id"])
        for it in removed:
            dropped_ids.add(it["row_id"])
            it["row_status"] = "duplicate_removed"
            it["row_flags"] = list(dict.fromkeys(it.get("row_flags", []) + ["duplicate_removed"]))
            removed_rows.append({
                "row_id": it["row_id"], "source_file": it.get("source_file"), "source_row": it.get("source_row"),
                "duplicate_group": f"{group_prefix}{gid:04d}", "kept_row_id": winner["row_id"],
                "key": json.dumps(key_dict, ensure_ascii=False), "reason": "duplicate record removed; kept " + reason,
                "raw_row": json.dumps(it["raw"], ensure_ascii=False), "cleaned_row": json.dumps(it["cleaned"], ensure_ascii=False),
            })
        winner["row_flags"] = list(dict.fromkeys(winner.get("row_flags", []) + ["duplicate_group_kept"]))
        winner["row_status"] = winner["row_status"] if winner["row_status"] not in ("valid",) else "valid_flagged"
        duplicate_groups.append({
            "group_id": f"{group_prefix}{gid:04d}", "key_fields": key_fields, "key": key_dict,
            "status": "merged", "row_ids": [it["row_id"] for it in items],
            "kept_row_id": winner["row_id"], "reason": reason,
            "conflicting_columns": conflict_cols, "exact_raw": exact_raw,
        })

    # full-row duplicates for rows without key
    for sig, items in no_key_groups.items():
        if len(items) == 1:
            continue
        gid += 1
        winner, reason = choose_winner(items)
        removed = [it for it in items if it is not winner]
        for it in removed:
            dropped_ids.add(it["row_id"])
            it["row_status"] = "duplicate_removed"
            it["row_flags"] = list(dict.fromkeys(it.get("row_flags", []) + ["duplicate_removed"]))
            removed_rows.append({
                "row_id": it["row_id"], "source_file": it.get("source_file"), "source_row": it.get("source_row"),
                "duplicate_group": f"{group_prefix}{gid:04d}", "kept_row_id": winner["row_id"], "key": "__full_row__",
                "reason": "exact duplicate row removed; kept " + reason,
                "raw_row": json.dumps(it["raw"], ensure_ascii=False), "cleaned_row": json.dumps(it["cleaned"], ensure_ascii=False),
            })
        winner["row_flags"] = list(dict.fromkeys(winner.get("row_flags", []) + ["duplicate_group_kept"]))
        duplicate_groups.append({
            "group_id": f"{group_prefix}{gid:04d}", "key_fields": "FULL_ROW", "key": {},
            "status": "merged", "row_ids": [it["row_id"] for it in items],
            "kept_row_id": winner["row_id"], "reason": reason,
            "conflicting_columns": [], "exact_raw": True,
        })

    for r in rows:
        if r["row_id"] in dropped_ids:
            continue
        kept_rows.append(r)
    # also exclude rows explicitly marked exclude_row
    final_rows = []
    excluded_rows = []
    for r in kept_rows:
        if any(c["action"] == "exclude_row" for c in r["cells"].values()):
            r["row_status"] = "excluded_out_of_range"
            r["row_flags"] = list(dict.fromkeys(r.get("row_flags", []) + ["excluded_out_of_range"]))
            excluded_rows.append(r)
        else:
            final_rows.append(r)
    return {
        "rows": final_rows, "removed_rows": removed_rows, "excluded_rows": excluded_rows,
        "duplicate_groups": duplicate_groups, "key_fields": key_fields, "policy": policy,
        "skipped_missing_key": skipped_missing_key,
    }


# ---------------------------------------------------------------------------
# quality report statistics
# ---------------------------------------------------------------------------

def _safe_float(d: Any) -> float | None:
    try:
        if d is None or d == "":
            return None
        return float(d)
    except Exception:
        return None


def build_quality_stats(
    rows_all: list[dict[str, Any]],
    rows_final: list[dict[str, Any]],
    removed: list[dict[str, Any]],
    excluded: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    columns: list[str],
    fields: list[dict[str, Any]],
    tables: list[dict[str, Any]],
    duplicate_groups: list[dict[str, Any]],
) -> dict[str, Any]:
    field_by_name = {f["name"]: f for f in fields}
    field_stats = OrderedDict()
    for col in columns:
        spec = field_by_name.get(col, {})
        all_cells = [r["cells"].get(col) for r in rows_all if col in r["cells"]]
        final_cells = [r["cells"].get(col) for r in rows_final if col in r["cells"]]
        total = len(all_cells)
        status_counts = Counter((c or {}).get("status", "missing") for c in all_cells)
        flag_counts = Counter()
        for c in all_cells:
            for fl in (c or {}).get("flags", []):
                flag_counts[fl] += 1
        action_counts = Counter((c or {}).get("action", "none") for c in all_cells)
        final_valid_numeric = []
        for c in final_cells:
            if c and c.get("status") in ("valid", "valid_flagged", "out_of_range_flagged") and c.get("cleaned") not in (None, ""):
                v = clean_cell_text(c.get("cleaned"))
                try:
                    final_valid_numeric.append(Decimal(v))
                except Exception:
                    pass
        numeric_stats = None
        if final_valid_numeric:
            vals_sorted = sorted(final_valid_numeric)
            n = len(vals_sorted)
            def pct(p: float) -> str:
                idx = min(n - 1, max(0, int(round((n - 1) * p))))
                return decimal_str(vals_sorted[idx])
            numeric_stats = {
                "n_valid": n, "min": decimal_str(vals_sorted[0]), "max": decimal_str(vals_sorted[-1]),
                "median": pct(0.5), "q1": pct(0.25), "q3": pct(0.75),
                "note": "descriptive statistics of retained numeric values only; not used for imputation or population inference",
            }
        missing_count = total - sum(1 for c in all_cells if c and c.get("status") in ("valid", "valid_flagged", "out_of_range_flagged"))
        # include flagged out-of-range as non-missing? For report, define present = any non-missing cleaned numeric/text
        present_all = sum(1 for c in all_cells if c and c.get("cleaned") not in (None, ""))
        present_final = sum(1 for c in final_cells if c and c.get("cleaned") not in (None, ""))
        field_stats[col] = {
            "field": col, "type": spec.get("type", "auto"), "declared_unit": spec.get("unit") or "",
            "target_unit": spec.get("target_unit") or spec.get("unit") or "",
            "raw_cell_count": total,
            "final_cell_count": len(final_cells),
            "present_count_final": present_final,
            "missing_or_blank_count_final": len(final_cells) - present_final,
            "missing_or_blank_rate_final": round((len(final_cells) - present_final) / max(1, len(final_cells)), 6),
            "status_counts": dict(status_counts),
            "flag_counts": dict(flag_counts),
            "action_counts": dict(action_counts),
            "numeric_summary": numeric_stats,
            "description": spec.get("description", ""),
        }

    total_raw = len(rows_all)
    total_final = len(rows_final)
    status_overall = Counter(r.get("row_status", "valid") for r in rows_all)
    flag_overall = Counter()
    for r in rows_all:
        for fl in r.get("row_flags", []):
            flag_overall[fl] += 1
    type_counts = Counter(i.get("issue_type") for i in issues)
    action_counts = Counter(i.get("action") for i in issues)
    summary = {
        "raw_rows": total_raw, "rows_after_cleaning": total_final,
        "rows_removed_as_duplicates": len(removed), "rows_excluded_by_rule": len(excluded),
        "duplicate_groups": len(duplicate_groups),
        "duplicate_groups_merged": sum(1 for g in duplicate_groups if g.get("status") == "merged"),
        "duplicate_groups_not_merged_context_differs": sum(1 for g in duplicate_groups if g.get("status") != "merged"),
        "issues_total": len(issues),
        "issue_type_counts": dict(type_counts), "issue_action_counts": dict(action_counts),
        "row_status_counts": dict(status_overall), "row_flag_counts": dict(flag_overall),
        "table_count": len(tables),
        "source_files": sorted({t.get("source") for t in tables if t.get("source")}),
        "columns": columns,
        "field_count": len(columns),
        "missing_cell_count_raw": sum(1 for r in rows_all for c in r["cells"].values() if c.get("status") in ("missing", "missing_sentinel", "below_lod", "not_detected")),
        "missing_cell_count_final": sum(1 for r in rows_final for c in r["cells"].values() if c.get("status") in ("missing", "missing_sentinel", "below_lod", "not_detected")),
        "out_of_range_cells": sum(1 for r in rows_all for c in r["cells"].values() if "out_of_range_hard" in c.get("flags", []) or "out_of_range_qc" in c.get("flags", [])),
        "converted_cells": sum(1 for r in rows_all for c in r["cells"].values() if "unit_converted" in c.get("flags", [])),
    }
    return {"summary": summary, "fields": field_stats}
