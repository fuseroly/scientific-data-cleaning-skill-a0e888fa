#!/usr/bin/env python3
"""Input discovery and configuration normalization for scientific data cleaning.

This module discovers case files under an input directory, reads case.json/task.md,
and normalizes heterogeneous data dictionaries, per-metric QC/unit rules, cleaning
workorders and output contracts into one internal representation.
"""
from __future__ import annotations

import json
import os
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sdc_utils import (
    clean_cell_text,
    decode_bytes,
    load_structured_text,
    norm_key,
    normalize_text,
    parse_bool,
    parse_delimited,
    parse_range_value,
    sha256_bytes,
    slugify,
    unit_info,
)

CASE_NAMES = {"case.json", "case.yaml", "case.yml"}
INSTRUCTION_HINTS = ("task.md", "instruction", "readme", "说明", "任务")
WORKORDER_HINTS = ("workorder", "work_order", "cleaning_order", "cleaning_order", "order", "工单", "清洗要求", "清洗单", "作业单", "order.")
DICTIONARY_HINTS = ("dictionary", "data_dictionary", "codebook", "schema", "variable", "字段", "数据字典", "变量", "变量说明", "列说明")
RULE_HINTS = ("metric_rule", "metric_rules", "qc_rule", "qc_rules", "quality_rule", "quality_rules", "unit_rule", "unit_rules", "unit_conversion", "threshold", "rule", "qc", "spec", "规则", "质控", "阈值", "单位")
DATA_EXTS = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".json", ".jsonl"}
STRUCT_EXTS = {".json", ".yaml", ".yml"}
TEXT_EXTS = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".html"}

DICTIONARY_CONTAINER_KEYS = (
    "fields", "columns", "variables", "data_dictionary", "dictionary", "codebook", "schema",
    "field_definitions", "variable_definitions", "column_definitions", "字段", "字段定义", "列定义", "变量定义",
)
RULE_CONTAINER_KEYS = (
    "rules", "metric_rules", "qc_rules", "quality_rules", "metric_qc", "qc", "unit_rules", "unit_conversions",
    "thresholds", "criteria", "metrics", "指标规则", "质控规则", "规则", "单位规则", "阈值",
)
WORKORDER_CONTAINER_KEYS = (
    "workorder", "work_order", "cleaning_workorder", "cleaning_order", "cleaning_instructions",
    "instructions", "cleaning_plan", "cleaning_steps", "工单", "清洗工单", "清洗要求", "任务说明",
)
CONTRACT_KEYS = (
    "output_contract", "outputContract", "output_contracts", "contract", "outputs_contract",
    "expected_outputs", "required_outputs", "deliverables", "output_spec", "output_requirements",
    "result_contract", "expected_result", "输出契约", "输出要求",
)
DATA_CONTAINER_KEYS = (
    "data", "rows", "records", "tables", "table", "data_tables", "datasets", "dataset", "observations", "measurements",
)

NAME_KEYS = (
    "name", "field", "column", "column_name", "canonical_name", "canonical", "variable", "metric", "analyte",
    "key", "id", "field_name", "variable_name", "measure_name", "metric_name",
    "字段", "名称", "列名", "指标", "变量名", "标准名", "字段名", "列名称", "指标名", "指标名称",
)
ALIAS_KEYS = (
    "aliases", "alias", "synonyms", "synonym", "raw_names", "raw_name", "source_columns", "source_column",
    "raw_columns", "raw_headers", "labels", "label", "title", "alt_names", "别名", "原列名", "同义词", "原始列名",
    "源列名", "原始字段", "原始表头", "原字段名", "列别名",
)
TYPE_KEYS = ("type", "dtype", "data_type", "value_type", "类型", "数据类型")
UNIT_TARGET_KEYS = (
    "target_unit", "canonical_unit", "standard_unit", "si_unit", "unit_target", "output_unit", "report_unit",
    "标准单位", "目标单位", "统一单位", "输出单位",
)
UNIT_SOURCE_KEYS = ("source_unit", "input_unit", "raw_unit", "reported_unit", "original_unit", "units_raw", "原始单位", "输入单位")
UNIT_GENERIC_KEYS = ("unit", "units", "unit_label", "单位")
MISSING_KEYS = (
    "missing_codes", "missing_code", "missing_tokens", "null_tokens", "na_values", "na_values", "missing_values", "missing",
    "null_values", "missing_markers", "缺失标记", "缺失编码", "空值标记", "缺失码", "缺失值编码", "缺失标识",
)
INVALID_KEYS = (
    "invalid_codes", "sentinel_values", "sentinels", "invalid_values", "invalid_markers", "error_codes",
    "异常编码", "无效编码", "哨兵值", "无效值", "异常值编码",
)
RANGE_MIN_KEYS = (
    "min", "minimum", "min_value", "lower_bound", "lower", "q_min", "qc_min", "soft_min",
    "下限", "最小值", "质控下限",
)
RANGE_MAX_KEYS = (
    "max", "maximum", "max_value", "upper_bound", "upper", "q_max", "qc_max", "soft_max",
    "上限", "最大值", "质控上限",
)
HARD_MIN_KEYS = ("hard_min", "physical_min", "valid_min", "min_allowed", "物理下限", "有效下限")
HARD_MAX_KEYS = ("hard_max", "physical_max", "valid_max", "max_allowed", "物理上限", "有效上限")
RANGE_KEYS = ("valid_range", "physical_range", "allowed_range", "range", "bounds", "qc_range", "范围", "有效范围")
ALLOWED_KEYS = ("allowed_values", "categories", "category_values", "enum", "levels", "permitted_values", "取值", "允许值")
LOD_KEYS = ("lod", "detection_limit", "limit_of_detection", "mdl", "dl", "检出限", "检出下限", "最低检出限")
LOQ_KEYS = ("loq", "quantitation_limit", "limit_of_quantitation", "定量限", "定量下限")
PRIMARY_KEYS = ("primary_key", "is_primary_key", "primary", "unique_key", "is_key", "主键", "唯一键")
REQUIRED_KEYS = ("required", "mandatory", "non_null", "not_null", "必填", "必需")
DECIMALS_KEYS = ("decimals", "decimal_places", "precision", "significant_figures", "sigfigs", "round", "小数位", "精度", "有效位")
MOLAR_MASS_KEYS = ("molar_mass", "molecular_weight", "mw", "molecular_mass", "摩尔质量")


# ---------------------------------------------------------------------------
# file discovery
# ---------------------------------------------------------------------------

def _classify_file(name: str, rel: str) -> str:
    low = name.lower()
    rel_low = rel.lower().replace("\\", "/")
    if low in CASE_NAMES:
        return "case"
    if "resources.yaml" in rel_low or "resources.yml" in rel_low:
        return "resources_manifest"
    if low in ("task.md", "instruction.md") or (low.startswith("task") and low.endswith(".md")) or any(h in low for h in INSTRUCTION_HINTS[:-1]):
        return "task"
    if any(h in low for h in WORKORDER_HINTS):
        return "workorder"
    if any(h in low for h in DICTIONARY_HINTS):
        return "dictionary"
    if any(h in low for h in RULE_HINTS):
        return "rules"
    ext = os.path.splitext(low)[1]
    if ext in (".xlsx", ".xlsm"):
        return "data"
    if ext in (".csv", ".tsv"):
        return "data"
    if ext in STRUCT_EXTS:
        return "structured"
    if ext in TEXT_EXTS:
        return "text"
    return "other"


def discover_input_files(input_dir: str | Path) -> dict[str, Any]:
    root = Path(input_dir)
    files: list[dict[str, Any]] = []
    errors: list[str] = []
    if not root.exists():
        return {"files": [], "errors": [f"input directory does not exist: {root}"], "root": str(root)}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in ("__pycache__", "node_modules"))
        for name in sorted(filenames):
            p = Path(dirpath) / name
            rel = str(p.relative_to(root)).replace("\\", "/")
            try:
                size = p.stat().st_size
                data = p.read_bytes() if size <= 100 * 1024 * 1024 else b""
                digest = sha256_bytes(data) if data else ""
            except Exception as e:
                size, digest = -1, ""
                errors.append(f"cannot read {rel}: {e}")
            files.append({
                "path": str(p), "rel": rel, "name": name, "ext": p.suffix.lower(), "size": size,
                "sha256": digest, "role": _classify_file(name, rel),
            })
    # role refinements: a case/other text file that is actually a table
    for f in files:
        if f["role"] in ("other", "text") and f["ext"] in (".csv", ".tsv"):
            f["role"] = "data"
        if f["role"] == "structured":
            f["role"] = "structured"
    return {"files": files, "errors": errors, "root": str(root)}


# ---------------------------------------------------------------------------
# reading helpers
# ---------------------------------------------------------------------------

def read_text_path(path: str | Path) -> dict[str, Any]:
    data = Path(path).read_bytes()
    d = decode_bytes(data)
    return {"text": d["text"], "encoding": d["encoding"], "notes": d["notes"], "bytes": len(data), "sha256": sha256_bytes(data)}


def _structured_from_text(text: str) -> Any:
    s = text.lstrip("\ufeff").strip()
    if not s:
        return {}
    try:
        return json.loads(s)
    except Exception:
        return load_structured_text(text)


def _rows_from_delimited_text(text: str, ext: str) -> list[dict[str, Any]]:
    pref = "\t" if ext == ".tsv" else None
    parsed = parse_delimited(text, pref)
    rows = [r for r in parsed["rows"] if any(str(c).strip() for c in r)]
    if not rows:
        return []
    header = [clean_cell_text(c) or f"column_{i+1}" for i, c in enumerate(rows[0])]
    # disambiguate duplicate headers
    seen: dict[str, int] = {}
    hdr = []
    for h in header:
        if h in seen:
            seen[h] += 1
            hdr.append(f"{h}__{seen[h]}")
        else:
            seen[h] = 0
            hdr.append(h)
    out = []
    for idx, r in enumerate(rows[1:], 2):
        d = {"__source_row__": idx}
        for i, h in enumerate(hdr):
            d[h] = clean_cell_text(r[i]) if i < len(r) else ""
        out.append(d)
    return out


def _load_role_file(f: dict[str, Any]) -> dict[str, Any]:
    info = read_text_path(f["path"])
    ext = f["ext"]
    role = f["role"]
    obj = None
    rows = None
    if ext in (".csv", ".tsv"):
        rows = _rows_from_delimited_text(info["text"], ext)
        obj = rows
    elif ext in (".json", ".jsonl"):
        if ext == ".jsonl":
            obj = []
            for ln in info["text"].splitlines():
                if ln.strip():
                    try:
                        obj.append(json.loads(ln))
                    except Exception:
                        pass
        else:
            obj = _structured_from_text(info["text"])
        if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
            rows = obj
    elif ext in (".yaml", ".yml"):
        obj = load_structured_text(info["text"])
    elif ext in (".md", ".txt"):
        # markdown table fallback for dictionary/rules files
        lines = [ln for ln in info["text"].splitlines() if ln.strip()]
        if any("|" in ln for ln in lines):
            tbl = []
            for ln in lines:
                if "|" in ln and not re.match(r"^\s*\|?[\s:\-|]+\|?\s*$", ln):
                    cells = [c.strip() for c in ln.strip().strip("|").split("|")]
                    tbl.append(cells)
            if len(tbl) >= 2:
                hdr = [c or f"column_{i+1}" for i, c in enumerate(tbl[0])]
                obj = []
                for r in tbl[1:]:
                    d = {}
                    for i, h in enumerate(hdr):
                        d[h] = r[i] if i < len(r) else ""
                    obj.append(d)
                rows = obj
    return {"file": f, "info": info, "obj": obj, "rows": rows}


def _find_keys_recursive(obj: Any, keys: tuple[str, ...], exclude_keys: tuple[str, ...] = (), max_depth: int = 6) -> list[Any]:
    """Find values under keys anywhere in nested dict/list, avoiding excluded branches."""
    found: list[Any] = []
    keys_norm = {norm_key(k) for k in keys}
    excl_norm = {norm_key(k) for k in exclude_keys}

    def walk(x: Any, depth: int):
        if depth > max_depth:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                nk = norm_key(k)
                if nk in excl_norm:
                    continue
                if nk in keys_norm:
                    found.append((k, v))
                if isinstance(v, (dict, list)):
                    walk(v, depth + 1)
        elif isinstance(x, list):
            for v in x:
                if isinstance(v, (dict, list)):
                    walk(v, depth + 1)

    walk(obj, 0)
    return found


# ---------------------------------------------------------------------------
# case configuration loading
# ---------------------------------------------------------------------------

def markdown_tables(text: str) -> list[list[dict[str, Any]]]:
    """Extract markdown pipe tables as lists of row dicts."""
    tables: list[list[dict[str, Any]]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if "|" not in lines[i] or not lines[i].strip():
            i += 1
            continue
        block = []
        while i < len(lines) and lines[i].strip() and "|" in lines[i]:
            ln = lines[i].strip()
            if not re.match(r"^\|?[\s:\-|]+\|?$", ln):
                block.append([c.strip() for c in ln.strip("|").split("|")])
            i += 1
        if len(block) >= 2:
            hdr = [c or f"column_{j+1}" for j, c in enumerate(block[0])]
            rows = []
            for r in block[1:]:
                rows.append({hdr[j]: (r[j] if j < len(r) else "") for j in range(len(hdr))})
            tables.append(rows)
        else:
            i += 1
    return tables


def _classify_embedded_markdown_tables(text: str, origin_prefix: str, embedded_dict: list[Any], embedded_rules: list[Any]) -> None:
    for ti, rows in enumerate(markdown_tables(text)):
        if not rows:
            continue
        hdr_norm = {norm_key(k) for k in rows[0].keys()}
        name_norm = {norm_key(x) for x in NAME_KEYS}
        has_name = bool(hdr_norm & name_norm)
        if not has_name:
            continue
        action_keys = ("action", "out_of_range_action", "invalid_action", "missing_action", "on_out_of_range", "qc_action", "处理方式", "异常处理", "动作")
        hard_keys = HARD_MIN_KEYS + HARD_MAX_KEYS
        desc_keys = DESCRIPTION_KEYS if "DESCRIPTION_KEYS" in globals() else ("description", "desc", "description_text", "描述", "说明")
        dict_cols = {norm_key(x) for x in TYPE_KEYS + UNIT_GENERIC_KEYS + UNIT_TARGET_KEYS + ALIAS_KEYS + MISSING_KEYS + INVALID_KEYS + RANGE_KEYS + ALLOWED_KEYS + LOD_KEYS + PRIMARY_KEYS + tuple(desc_keys)}
        score_rule = len(hdr_norm & {norm_key(x) for x in RANGE_KEYS + hard_keys + LOD_KEYS + LOQ_KEYS + action_keys + UNIT_TARGET_KEYS})
        score_dict = len(hdr_norm & {norm_key(x) for x in TYPE_KEYS + ALIAS_KEYS + UNIT_GENERIC_KEYS + MISSING_KEYS + ALLOWED_KEYS + PRIMARY_KEYS + tuple(desc_keys)})
        if score_rule > 0 and score_rule >= score_dict:
            embedded_rules.append({"origin": f"{origin_prefix}:table{ti+1}", "obj": rows})
        elif score_dict > 0 or hdr_norm & {norm_key("field"), norm_key("variable"), norm_key("指标"), norm_key("字段")}:
            embedded_dict.append({"origin": f"{origin_prefix}:table{ti+1}", "obj": rows})


def load_case_configuration(input_dir: str | Path) -> dict[str, Any]:
    inv = discover_input_files(input_dir)
    files = inv["files"]
    errors = list(inv["errors"])
    notes: list[str] = []

    def by_role(role: str) -> list[dict[str, Any]]:
        return [f for f in files if f["role"] == role]

    case_obj: Any = {}
    case_file = None
    case_files = by_role("case")
    if case_files:
        # shallowest case file
        case_file = sorted(case_files, key=lambda f: (f["rel"].count("/"), f["rel"]))[0]
        try:
            info = read_text_path(case_file["path"])
            case_obj = _structured_from_text(info["text"])
            if not isinstance(case_obj, dict):
                notes.append(f"case file root is {type(case_obj).__name__}; wrapped as {{'value': ...}}")
                case_obj = {"value": case_obj}
        except Exception as e:
            errors.append(f"failed to parse case file {case_file['rel']}: {e}")
            case_obj = {}
    else:
        notes.append("no case.json found; configuration inferred from available files")
        case_obj = {}

    task_texts = []
    for f in by_role("task"):
        try:
            info = read_text_path(f["path"])
            task_texts.append({"file": f, "info": info})
        except Exception as e:
            errors.append(f"failed to read task file {f['rel']}: {e}")
    task_text = "\n\n".join(x["info"]["text"] for x in task_texts)

    # Load dictionary/rules/workorder files
    dict_loaded = []
    for f in by_role("dictionary"):
        try:
            dict_loaded.append(_load_role_file(f))
        except Exception as e:
            errors.append(f"failed to parse dictionary {f['rel']}: {e}")
    rule_loaded = []
    for f in by_role("rules"):
        try:
            rule_loaded.append(_load_role_file(f))
        except Exception as e:
            errors.append(f"failed to parse rules {f['rel']}: {e}")
    work_loaded = []
    for f in by_role("workorder"):
        try:
            work_loaded.append(_load_role_file(f))
        except Exception as e:
            errors.append(f"failed to parse workorder {f['rel']}: {e}")
    # structured files whose content strongly resembles dict/rules/workorder
    for f in by_role("structured"):
        try:
            lf = _load_role_file(f)
            obj = lf["obj"]
            if isinstance(obj, dict):
                if any(norm_key(k) in {norm_key(x) for x in CONTRACT_KEYS} for k in obj):
                    # leave in case object; contract extraction searches all structured
                    pass
                if any(norm_key(k) in {norm_key(x) for x in DICTIONARY_CONTAINER_KEYS} for k in obj):
                    dict_loaded.append(lf)
                elif any(norm_key(k) in {norm_key(x) for x in RULE_CONTAINER_KEYS} for k in obj):
                    rule_loaded.append(lf)
                elif any(norm_key(k) in {norm_key(x) for x in WORKORDER_CONTAINER_KEYS} for k in obj):
                    work_loaded.append(lf)
                elif f["ext"] in (".yaml", ".yml"):
                    # generic yaml metadata: could be config; keep as notes/reference
                    pass
        except Exception as e:
            notes.append(f"could not classify structured file {f['rel']}: {e}")

    # Gather embedded config from case_obj
    embedded_dict = []
    embedded_rules = []
    embedded_work = []
    embedded_contract = []
    embedded_data = []
    contract_exclude = ("output_contract", "output_contracts", "outputs_contract", "expected_outputs", "required_outputs", "deliverables", "output_spec")
    for k, v in _find_keys_recursive(case_obj, DICTIONARY_CONTAINER_KEYS + ("data_dictionary", "dictionary", "codebook"), exclude_keys=contract_exclude + ("required_fields", "result_fields")):
        embedded_dict.append({"origin": f"case.json:{k}", "obj": v})
    for k, v in _find_keys_recursive(case_obj, RULE_CONTAINER_KEYS + ("metric_rules", "qc_rules", "rules", "qc"), exclude_keys=contract_exclude):
        embedded_rules.append({"origin": f"case.json:{k}", "obj": v})
    for k, v in _find_keys_recursive(case_obj, WORKORDER_CONTAINER_KEYS, exclude_keys=contract_exclude):
        embedded_work.append({"origin": f"case.json:{k}", "obj": v})
    for k, v in _find_keys_recursive(case_obj, CONTRACT_KEYS):
        embedded_contract.append({"origin": f"case.json:{k}", "obj": v})
    for k, v in _find_keys_recursive(case_obj, DATA_CONTAINER_KEYS, exclude_keys=("output_contract", "output_contracts", "outputs", "contract", "result_contract")):
        if isinstance(v, (list, dict)) and v:
            if isinstance(v, list) or any(norm_key(kk) in {norm_key(x) for x in ("columns", "fields", "schema", "rows", "records", "data", "headers")} for kk in v.keys()):
                embedded_data.append({"origin": f"case.json:{k}", "obj": v})

    # Markdown tables embedded in task text or in string-valued dictionary/rules fields
    try:
        if task_text:
            _classify_embedded_markdown_tables(task_text, "task.md", embedded_dict, embedded_rules)
        for ent in list(embedded_dict):
            if isinstance(ent.get("obj"), str) and "|" in ent["obj"]:
                before = len(embedded_dict)
                tmp_d, tmp_r = [], []
                _classify_embedded_markdown_tables(ent["obj"], ent.get("origin", "case.json"), tmp_d, tmp_r)
                embedded_dict.extend(tmp_d)
                embedded_rules.extend(tmp_r)
        for ent in list(embedded_rules):
            if isinstance(ent.get("obj"), str) and "|" in ent["obj"]:
                tmp_d, tmp_r = [], []
                _classify_embedded_markdown_tables(ent["obj"], ent.get("origin", "case.json"), tmp_d, tmp_r)
                embedded_rules.extend(tmp_r)
    except Exception as e:
        notes.append(f"markdown table config extraction failed: {e}")

    case_id = None
    for key in ("case_id", "caseId", "caseID", "id", "task_id", "taskId", "name", "slug"):
        if isinstance(case_obj.get(key), (str, int)):
            case_id = str(case_obj[key])
            break
    if not case_id:
        # search nested metadata/case dict
        for k, v in _find_keys_recursive(case_obj, ("case_id", "caseId", "case_name", "name")):
            if isinstance(v, (str, int)):
                case_id = str(v)
                break
    if not case_id:
        case_id = Path(input_dir).name or "unknown"
    title = None
    for key in ("title", "title_zh", "name", "task_name"):
        if isinstance(case_obj.get(key), str):
            title = case_obj[key]
            break

    # Load data file inventory separately
    data_files = [f for f in files if f["role"] == "data"]
    # Also check case_obj explicit file references
    explicit_data_files = []
    for k, v in _find_keys_recursive(case_obj, ("data_files", "files", "inputs", "input_files", "source_files", "data_paths")):
        if isinstance(v, list):
            for item in v:
                if isinstance(item, str) and os.path.splitext(item)[1].lower() in DATA_EXTS:
                    explicit_data_files.append(item)
                elif isinstance(item, dict):
                    p = item.get("path") or item.get("file") or item.get("name")
                    if isinstance(p, str) and os.path.splitext(p)[1].lower() in DATA_EXTS:
                        explicit_data_files.append(p)

    return {
        "input_dir": str(input_dir),
        "inventory": inv,
        "files": files,
        "case_file": case_file,
        "case_obj": case_obj,
        "case_id": case_id,
        "title": title,
        "task_text": task_text,
        "task_files": task_texts,
        "dictionary_raw": dict_loaded,
        "rules_raw": rule_loaded,
        "workorder_raw": work_loaded,
        "embedded_dict": embedded_dict,
        "embedded_rules": embedded_rules,
        "embedded_work": embedded_work,
        "embedded_contract": embedded_contract,
        "embedded_data": embedded_data,
        "data_files": data_files,
        "explicit_data_files": explicit_data_files,
        "errors": errors,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# dictionary normalization
# ---------------------------------------------------------------------------

def _first_present(d: dict[str, Any], keys: tuple[str, ...]) -> tuple[str | None, Any]:
    norm_map = {norm_key(k): k for k in d}
    for k in keys:
        nk = norm_key(k)
        if nk in norm_map:
            orig = norm_map[nk]
            return orig, d.get(orig)
    return None, None


def _split_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        out = []
        for v in value:
            if isinstance(v, (str, int, float)):
                out.append(str(v))
            elif isinstance(v, dict):
                out.append(json.dumps(v, ensure_ascii=False))
        return out
    if isinstance(value, tuple):
        return [str(x) for x in value]
    s = clean_cell_text(value)
    if not s:
        return []
    if s.startswith("[") and s.endswith("]"):
        try:
            arr = json.loads(s)
            if isinstance(arr, list):
                return [str(x) for x in arr]
        except Exception:
            pass
    # split on | ; newline; keep commas if no other separator and values look numeric? For codes, commas common
    if "|" in s:
        parts = s.split("|")
    elif ";" in s:
        parts = s.split(";")
    elif "\n" in s:
        parts = s.split("\n")
    else:
        parts = [s]
    return [clean_cell_text(p) for p in parts if clean_cell_text(p)]


def _split_codes(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            out.extend(_split_codes(v))
        return out
    s = clean_cell_text(value)
    if not s:
        return []
    if s.startswith("[") and s.endswith("]"):
        try:
            arr = json.loads(s)
            if isinstance(arr, list):
                return [clean_cell_text(x) for x in arr]
        except Exception:
            pass
    parts = re.split(r"[|;\n,，、]", s)
    return [clean_cell_text(p) for p in parts if clean_cell_text(p)]


def _parse_decimal_value(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, (int, float)):
        try:
            return Decimal(str(v))
        except Exception:
            return None
    s = clean_cell_text(v).replace("−", "-").replace("–", "-")
    s = s.replace(",", "")
    m = re.search(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", s)
    if not m:
        return None
    try:
        return Decimal(m.group(0))
    except InvalidOperation:
        return None


def _looks_like_field_spec(v: Any) -> bool:
    return isinstance(v, dict) and any(norm_key(k) in {norm_key(x) for x in NAME_KEYS + TYPE_KEYS + UNIT_GENERIC_KEYS + RANGE_KEYS + MISSING_KEYS + ALLOWED_KEYS + LOD_KEYS} for k in v)


def _is_single_field_spec(obj: dict[str, Any]) -> bool:
    """True only when a dict describes one field (name key has scalar value), not a field->spec mapping."""
    for k, v in obj.items():
        if norm_key(k) in {norm_key(x) for x in NAME_KEYS} and isinstance(v, (str, int, float)) and clean_cell_text(v):
            # a mapping with a field literally named "name"/"metric"/"key" has dict/scalar spec as value,
            # so scalar name value is the safe discriminator; require at least one spec-ish key or name key
            if norm_key(k) in {norm_key(x) for x in ("name", "field", "column", "column_name", "canonical_name", "variable", "metric", "字段", "名称", "列名", "指标", "变量名", "标准名")}:
                return True
            if any(norm_key(kk) in {norm_key(x) for x in TYPE_KEYS + UNIT_GENERIC_KEYS + UNIT_TARGET_KEYS + UNIT_SOURCE_KEYS + RANGE_KEYS + MISSING_KEYS + ALLOWED_KEYS + LOD_KEYS + PRIMARY_KEYS} for kk in obj):
                return True
    return False


def _normalize_one_field(spec: Any, default_name: str | None = None) -> dict[str, Any] | None:
    if isinstance(spec, str):
        # "field: description" style -> name default, description spec
        return {
            "name": default_name or spec[:40], "aliases": [], "type": "auto", "unit": None,
            "source_unit": None, "target_unit": None, "missing_codes": [], "invalid_codes": [],
            "hard_min": None, "hard_max": None, "min": None, "max": None, "allowed_values": None,
            "lod": None, "loq": None, "primary_key": False, "required": False, "decimals": None,
            "molar_mass": None, "description": spec, "raw": spec, "rules": [],
        }
    if not isinstance(spec, dict):
        return None
    _nd, raw_name = _first_present(spec, NAME_KEYS)
    if isinstance(raw_name, (dict, list, tuple)):
        raw_name = None
    name = clean_cell_text(raw_name) if raw_name not in (None, "") else default_name
    if not name:
        return None
    name = sanitize_column_name(name)
    aliases = []
    _ak, av = _first_present(spec, ALIAS_KEYS)
    if av is not None:
        if isinstance(av, str):
            # split aliases on | ; and also comma if multiple likely columns
            if "|" in av or ";" in av:
                aliases.extend(p.strip() for p in re.split(r"[|;]", av) if p.strip())
            else:
                aliases.extend(p.strip() for p in av.split(",") if p.strip())
        else:
            aliases.extend(_split_list(av))
    if raw_name is not None and str(raw_name).strip() != name:
        aliases.append(clean_cell_text(raw_name))
    aliases = [a for a in dict.fromkeys(aliases) if a and a != name]

    _tk, tv = _first_present(spec, TYPE_KEYS)
    typ = _canon_type(tv)
    _uk, uv = _first_present(spec, UNIT_SOURCE_KEYS)
    source_unit = clean_cell_text(uv) if isinstance(uv, (str, int, float)) and clean_cell_text(uv) else None
    _utk, utv = _first_present(spec, UNIT_TARGET_KEYS)
    target_unit = clean_cell_text(utv) if isinstance(utv, (str, int, float)) and clean_cell_text(utv) else None
    _ugk, ugv = _first_present(spec, UNIT_GENERIC_KEYS)
    allowed_units = []
    if isinstance(ugv, list):
        allowed_units = [clean_cell_text(x) for x in ugv if clean_cell_text(x)]
        if not target_unit and allowed_units:
            target_unit = allowed_units[0]
        if not source_unit and len(allowed_units) == 1:
            source_unit = allowed_units[0]
    elif isinstance(ugv, str) and clean_cell_text(ugv):
        # unit string may list alternatives "mg/L or ug/mL"
        parts = [p.strip() for p in re.split(r"\s+or\s+|/or/|\|", ugv) if p.strip()] if re.search(r"\bor\b|\|", ugv) else [clean_cell_text(ugv)]
        allowed_units = parts
        if not target_unit:
            target_unit = parts[0]
        if not source_unit:
            source_unit = parts[0]
    unit = target_unit or source_unit

    missing_codes = []
    _mk, mv = _first_present(spec, MISSING_KEYS)
    if mv is not None:
        missing_codes = _split_codes(mv)
    invalid_codes = []
    _ik, iv = _first_present(spec, INVALID_KEYS)
    if iv is not None:
        invalid_codes = _split_codes(iv)
    # ranges
    hard_min = _parse_decimal_value(_first_present(spec, HARD_MIN_KEYS)[1]) if _first_present(spec, HARD_MIN_KEYS)[1] is not None else None
    hard_max = _parse_decimal_value(_first_present(spec, HARD_MAX_KEYS)[1]) if _first_present(spec, HARD_MAX_KEYS)[1] is not None else None
    minv = _parse_decimal_value(_first_present(spec, RANGE_MIN_KEYS)[1]) if _first_present(spec, RANGE_MIN_KEYS)[1] is not None else None
    maxv = _parse_decimal_value(_first_present(spec, RANGE_MAX_KEYS)[1]) if _first_present(spec, RANGE_MAX_KEYS)[1] is not None else None
    _rk, rv = _first_present(spec, RANGE_KEYS)
    if rv is not None:
        lo, hi = parse_range_value(rv)
        if lo is not None and hard_min is None and minv is None:
            minv = lo
        if hi is not None and hard_max is None and maxv is None:
            maxv = hi
    allowed_values = None
    _alk, alv = _first_present(spec, ALLOWED_KEYS)
    if alv is not None:
        if isinstance(alv, dict):
            allowed_values = {clean_cell_text(k): clean_cell_text(v) for k, v in alv.items()}
        else:
            vals = _split_list(alv) if not isinstance(alv, list) else [clean_cell_text(x) for x in alv]
            if len(vals) == 1 and "," in vals[0]:
                vals = [v.strip() for v in vals[0].split(",") if v.strip()]
            allowed_values = vals
    lod = _parse_decimal_value(_first_present(spec, LOD_KEYS)[1])
    loq = _parse_decimal_value(_first_present(spec, LOQ_KEYS)[1])
    pk = parse_bool(_first_present(spec, PRIMARY_KEYS)[1])
    if pk is None:
        # string values such as 'primary' / 'yes'
        val = _first_present(spec, PRIMARY_KEYS)[1]
        if isinstance(val, str) and val.strip().lower() in ("primary", "primary_key", "unique", "主键"):
            pk = True
    required = parse_bool(_first_present(spec, REQUIRED_KEYS)[1])
    decimals = None
    dv = _first_present(spec, DECIMALS_KEYS)[1]
    if dv not in (None, ""):
        try:
            decimals = int(Decimal(str(dv)))
        except Exception:
            decimals = None
    molar_mass = _parse_decimal_value(_first_present(spec, MOLAR_MASS_KEYS)[1])
    desc = ""
    for dk in ("description", "definition", "meaning", "notes", "note", "comment", "说明", "含义", "备注"):
        val = spec.get(dk)
        if val is not None:
            desc = clean_cell_text(val)
            break
    if typ == "auto" and (unit or minv is not None or maxv is not None or lod is not None or loq is not None):
        typ = "numeric"
    if typ == "auto" and allowed_values is not None:
        typ = "categorical"
    explicit_conv = None
    for ck in ("explicit_conversion", "conversion", "conversion_factor", "multiply_by", "factor", "offset", "add", "unit_factor", "formula"):
        val = spec.get(ck)
        if val not in (None, ""):
            if explicit_conv is None:
                explicit_conv = {}
            explicit_conv[ck] = val
    return {
        "name": name, "aliases": aliases, "type": typ, "unit": unit, "source_unit": source_unit or unit,
        "target_unit": target_unit or unit, "allowed_units": allowed_units, "missing_codes": missing_codes,
        "invalid_codes": invalid_codes, "hard_min": hard_min, "hard_max": hard_max, "min": minv, "max": maxv,
        "allowed_values": allowed_values, "lod": lod, "loq": loq, "primary_key": bool(pk), "required": bool(required),
        "decimals": decimals, "molar_mass": molar_mass, "explicit_conversion": explicit_conv,
        "description": desc, "raw": spec, "rules": [],
    }


def sanitize_column_name(name: Any) -> str:
    s = clean_cell_text(name)
    s = normalize_text(s).replace("\n", " ")
    s = re.sub(r"\s+", "_", s)
    s = s.strip("_")
    # keep Unicode letters/numbers, underscore, hyphen, dot; replace others
    s = re.sub(r"[^\w.\-]+", "_", s, flags=re.UNICODE)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "column"


def _canon_type(v: Any) -> str:
    if v is None:
        return "auto"
    s = clean_cell_text(v).lower()
    if any(x in s for x in ("int", "integer", "整数")) or s in ("count", "year"):
        return "integer"
    if any(x in s for x in ("float", "double", "numeric", "number", "decimal", "real", "连续", "数值", "数字")):
        return "numeric"
    if any(x in s for x in ("bool", "布尔")):
        return "boolean"
    if any(x in s for x in ("date", "datetime", "time", "日期", "时间")) and "timepoint" not in s:
        return "date"
    if any(x in s for x in ("cat", "string", "text", "char", "enum", "分类", "文本", "字符")):
        return "text"
    return "auto"


def collect_field_specs(obj: Any, origin: str = "") -> list[dict[str, Any]]:
    """Extract field definition dicts from JSON/YAML/list/CSV-loaded structures."""
    out: list[dict[str, Any]] = []
    if obj is None:
        return out
    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                # rows from CSV may contain name in any of NAME_KEYS
                if any(norm_key(k) in {norm_key(x) for x in NAME_KEYS} for k in item):
                    f = _normalize_one_field(item)
                    if f:
                        f["_origin"] = origin
                        out.append(f)
                else:
                    # nested container
                    out.extend(collect_field_specs(item, origin))
        return out
    if isinstance(obj, dict):
        # explicit container keys
        found_container = False
        for k, v in obj.items():
            nk = norm_key(k)
            if nk in {norm_key(x) for x in DICTIONARY_CONTAINER_KEYS} and isinstance(v, (list, dict)):
                found_container = True
                out.extend(collect_field_specs(v, origin or str(k)))
        if found_container:
            return out
        # a single field spec (name key has scalar value), not a field-name -> spec mapping
        if _is_single_field_spec(obj):
            f = _normalize_one_field(obj)
            if f:
                f["_origin"] = origin
                out.append(f)
            return out
        # mapping of field name -> spec dict/string
        for k, v in obj.items():
            if isinstance(v, dict) and _looks_like_field_spec(v):
                spec = dict(v)
                if not any(norm_key(x) in {norm_key(y) for y in NAME_KEYS} for x in spec):
                    spec["name"] = k
                f = _normalize_one_field(spec, default_name=k)
                if f:
                    f["_origin"] = origin or str(k)
                    out.append(f)
            elif isinstance(v, str):
                # only treat as field description if key looks like a column name (not metadata)
                if norm_key(k) not in {norm_key(x) for x in ("title", "description", "source", "url", "citation", "notes", "version", "case_id", "name")}:
                    f = _normalize_one_field(v, default_name=k)
                    if f:
                        f["_origin"] = origin or str(k)
                        out.append(f)
        return out
    return out


def merge_dictionary(entries: list[dict[str, Any]], loaded: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    order_index: dict[str, int] = {}
    origin_notes = []
    all_items = list(entries) + list(loaded)
    for ent in all_items:
        origin = ent.get("origin") or (ent.get("file") or {}).get("rel", "")
        if "obj" in ent:
            specs = collect_field_specs(ent["obj"], origin)
        elif isinstance(ent.get("rows"), list):
            specs = collect_field_specs(ent["rows"], origin)
        else:
            specs = []
        origin_notes.append({"origin": origin, "count": len(specs)})
        for f in specs:
            key = norm_key(f["name"])
            if key in order_index:
                existing = fields[order_index[key]]
                # merge aliases and fill gaps
                existing["aliases"] = list(dict.fromkeys(existing.get("aliases", []) + f.get("aliases", []) + [f["name"]]))
                for k in ("unit", "source_unit", "target_unit", "min", "max", "hard_min", "hard_max", "lod", "loq", "allowed_values", "molar_mass", "decimals"):
                    if existing.get(k) in (None, "") and f.get(k) not in (None, ""):
                        existing[k] = f[k]
                existing["missing_codes"] = list(dict.fromkeys(existing.get("missing_codes", []) + f.get("missing_codes", [])))
                existing["invalid_codes"] = list(dict.fromkeys(existing.get("invalid_codes", []) + f.get("invalid_codes", [])))
                existing["primary_key"] = existing.get("primary_key") or f.get("primary_key")
                existing["required"] = existing.get("required") or f.get("required")
            else:
                order_index[key] = len(fields)
                fields.append(f)
    return fields


# ---------------------------------------------------------------------------
# rules normalization
# ---------------------------------------------------------------------------

def _rule_items(obj: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if obj is None:
        return out
    if isinstance(obj, list):
        for it in obj:
            if isinstance(it, dict):
                # if dict maps metric -> spec, expand
                if any(norm_key(k) in {norm_key(x) for x in NAME_KEYS} for k in it):
                    out.append(it)
                else:
                    nested = False
                    for k, v in it.items():
                        if norm_key(k) in {norm_key(x) for x in RULE_CONTAINER_KEYS} and isinstance(v, (list, dict)):
                            out.extend(_rule_items(v))
                            nested = True
                    if not nested and it:
                        # could be a single-key map
                        for k, v in it.items():
                            if isinstance(v, dict):
                                d = dict(v)
                                d.setdefault("metric", k)
                                out.append(d)
        return out
    if isinstance(obj, dict):
        found_container = False
        for k, v in obj.items():
            if norm_key(k) in {norm_key(x) for x in RULE_CONTAINER_KEYS} and isinstance(v, (list, dict)):
                found_container = True
                out.extend(_rule_items(v))
        if found_container:
            return out
        # single rule or mapping metric->spec
        if any(norm_key(k) in {norm_key(x) for x in NAME_KEYS} and isinstance(v, (str, int, float)) and clean_cell_text(v) for k, v in obj.items()):
            out.append(obj)
            return out
        for k, v in obj.items():
            if isinstance(v, dict):
                d = dict(v)
                if not any(norm_key(x) in {norm_key(y) for y in NAME_KEYS} for x in d):
                    d["metric"] = k
                out.append(d)
            elif isinstance(v, (int, float, str)) and norm_key(k) in {"unit", "unit_target"}:
                # not a rule item; ignore
                pass
    return out


def merge_rules(fields: list[dict[str, Any]], rule_entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply per-metric rules to fields. Returns updated fields and unmatched rules."""
    items: list[dict[str, Any]] = []
    for ent in rule_entries:
        origin = ent.get("origin") or ent.get("file", {}).get("rel", "rules")
        if "obj" in ent:
            raw_items = _rule_items(ent["obj"])
            if ent["obj"] is not None and isinstance(ent["obj"], list):
                # CSV style rules with rows
                raw_items = _rule_items(ent["obj"])
        elif isinstance(ent.get("obj"), (dict, list)):
            raw_items = _rule_items(ent["obj"])
        elif isinstance(ent.get("rows"), list):
            raw_items = _rule_items(ent["rows"])
        else:
            raw_items = []
        for it in raw_items:
            d = dict(it)
            d["_origin"] = origin
            items.append(d)
    unmatched = []
    alias_map: dict[str, dict[str, Any]] = {}
    for f in fields:
        for a in [f["name"]] + f.get("aliases", []):
            alias_map[norm_key(a)] = f
    for rule in items:
        _nk, nv = _first_present(rule, NAME_KEYS)
        metric_name = clean_cell_text(nv) if nv not in (None, "") else ""
        target = alias_map.get(norm_key(metric_name))
        if target is None and metric_name:
            # fuzzy match against fields
            best = None
            for a, f in alias_map.items():
                if a and (a in norm_key(metric_name) or norm_key(metric_name) in a):
                    best = f
                    break
            target = best
        if target is None:
            if metric_name:
                unmatched.append({"metric": metric_name, "rule": rule, "origin": rule.get("_origin")})
            continue
        apply_rule_to_field(target, rule)
    return fields, unmatched


def apply_rule_to_field(field: dict[str, Any], rule: dict[str, Any]) -> None:
    """Merge a normalized rule dict into a field spec."""
    # unit / source / target
    _u1, uv = _first_present(rule, UNIT_SOURCE_KEYS)
    if uv not in (None, "") and isinstance(uv, (str, int, float)):
        field["source_unit"] = clean_cell_text(uv)
    _ut, utv = _first_present(rule, UNIT_TARGET_KEYS)
    if utv not in (None, "") and isinstance(utv, (str, int, float)):
        field["target_unit"] = clean_cell_text(utv)
        field["unit"] = field["target_unit"]
    _ug, ugv = _first_present(rule, UNIT_GENERIC_KEYS)
    if ugv not in (None, "") and isinstance(ugv, (str, int, float)):
        # if rule has explicit source/target use those; a generic unit in a rule is treated as target
        if _ut is None and _u1 is None:
            field["target_unit"] = clean_cell_text(ugv)
            field["unit"] = field["target_unit"]
    # ranges
    for keys, attr in ((HARD_MIN_KEYS, "hard_min"), (HARD_MAX_KEYS, "hard_max")):
        val = _first_present(rule, keys)[1]
        if val is not None:
            d = _parse_decimal_value(val)
            if d is not None:
                field[attr] = d
    lo = _parse_decimal_value(_first_present(rule, RANGE_MIN_KEYS)[1])
    hi = _parse_decimal_value(_first_present(rule, RANGE_MAX_KEYS)[1])
    if lo is not None:
        field["min"] = lo
    if hi is not None:
        field["max"] = hi
    _rk, rv = _first_present(rule, RANGE_KEYS)
    if rv is not None:
        rlo, rhi = parse_range_value(rv)
        if rlo is not None:
            field["min"] = rlo
        if rhi is not None:
            field["max"] = rhi
    # missing / invalid codes
    _mk, mv = _first_present(rule, MISSING_KEYS)
    if mv is not None:
        field["missing_codes"] = list(dict.fromkeys(field.get("missing_codes", []) + _split_codes(mv)))
    _ik, iv = _first_present(rule, INVALID_KEYS)
    if iv is not None:
        field["invalid_codes"] = list(dict.fromkeys(field.get("invalid_codes", []) + _split_codes(iv)))
    # allowed values
    _ak, av = _first_present(rule, ALLOWED_KEYS)
    if av is not None:
        if isinstance(av, dict):
            field["allowed_values"] = {clean_cell_text(k): clean_cell_text(v) for k, v in av.items()}
        else:
            vals = _split_list(av) if not isinstance(av, list) else [clean_cell_text(x) for x in av]
            if len(vals) == 1 and "," in vals[0]:
                vals = [v.strip() for v in vals[0].split(",") if v.strip()]
            field["allowed_values"] = vals
    for keys, attr in ((LOD_KEYS, "lod"), (LOQ_KEYS, "loq")):
        val = _first_present(rule, keys)[1]
        if val is not None:
            d = _parse_decimal_value(val)
            if d is not None:
                field[attr] = d
    # type / decimals / required / molar mass
    _tk, tv = _first_present(rule, TYPE_KEYS)
    if tv is not None:
        t = _canon_type(tv)
        if t != "auto":
            field["type"] = t
    _dk, dv = _first_present(rule, DECIMALS_KEYS)
    if dv not in (None, ""):
        try:
            field["decimals"] = int(Decimal(str(dv)))
        except Exception:
            pass
    rq = parse_bool(_first_present(rule, REQUIRED_KEYS)[1])
    if rq is not None:
        field["required"] = rq
    pk = parse_bool(_first_present(rule, PRIMARY_KEYS)[1])
    if pk is not None:
        field["primary_key"] = pk
    mmv = _first_present(rule, MOLAR_MASS_KEYS)[1]
    if mmv not in (None, ""):
        d = _parse_decimal_value(mmv)
        if d is not None:
            field["molar_mass"] = d
    for ck in ("explicit_conversion", "conversion", "conversion_factor", "multiply_by", "factor", "offset", "add", "unit_factor", "formula"):
        if ck in rule and rule[ck] not in (None, ""):
            field.setdefault("explicit_conversion", {})[ck] = rule[ck]
    # action / expression metadata
    for key in ("action", "out_of_range_action", "invalid_action", "missing_action", "on_out_of_range",
                "qc_action", "expression", "condition", "qc_rule", "rule", "severity", "rule_id", "id",
                "description", "note", "notes"):
        if key in rule and rule[key] not in (None, ""):
            field.setdefault("rule_meta", {})[key] = rule[key]
    field.setdefault("rules", []).append({
        "origin": rule.get("_origin", ""),
        "metric": _first_present(rule, NAME_KEYS)[1],
        "rule": {k: v for k, v in rule.items() if not str(k).startswith("_") and k not in ("raw",)},
    })


# ---------------------------------------------------------------------------
# workorder / directives
# ---------------------------------------------------------------------------

def _flatten_directives(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            nk = norm_key(k)
            if nk in {norm_key(x) for x in ("primary_key", "primary_keys", "key", "keys", "id_columns", "unique_key", "unique_keys", "主键", "唯一键", "主键字段")}:
                out["primary_key"] = v
            elif nk in {norm_key(x) for x in ("duplicate_policy", "duplicates", "deduplicate", "duplicate", "dedup", "重复", "去重")}:
                out["duplicate_policy"] = v
            elif nk in {norm_key(x) for x in ("keep", "keep_policy", "duplicate_keep", "keep_rule", "保留策略", "保留")}:
                out["keep_policy"] = v
            elif nk in {norm_key(x) for x in ("missing_policy", "missing_action", "missing_handling", "缺失处理", "缺失策略")}:
                out["missing_policy"] = v
            elif nk in {norm_key(x) for x in ("outlier_policy", "outlier_action", "outlier_handling", "qc_action", "异常处理", "异常值策略")}:
                out["outlier_policy"] = v
            elif nk in {norm_key(x) for x in ("target_units", "unit_targets", "target_unit", "units", "canonical_units", "目标单位", "单位转换")}:
                out["target_units"] = v
            elif nk in {norm_key(x) for x in ("output_files", "outputs", "files", "deliverables", "required_outputs", "输出文件", "交付文件")}:
                out["output_files"] = v
            elif nk in {norm_key(x) for x in ("output_contract", "contract", "output_contracts")}:
                out["output_contract"] = v
            elif nk in {norm_key(x) for x in ("impute", "imputation", "fill_missing", "填补")}:
                out["impute"] = v
            if isinstance(v, dict):
                sub = _flatten_directives(v)
                for sk, sv in sub.items():
                    out.setdefault(sk, sv)
    elif isinstance(obj, list):
        for it in obj:
            if isinstance(it, dict):
                sub = _flatten_directives(it)
                for sk, sv in sub.items():
                    out.setdefault(sk, sv)
    return out


def extract_directives(config: dict[str, Any]) -> dict[str, Any]:
    directives: dict[str, Any] = {}
    work_objs = []
    for ent in config.get("embedded_work", []):
        work_objs.append((ent.get("origin", "case.json"), ent.get("obj")))
    for lf in config.get("workorder_raw", []):
        origin = lf["file"]["rel"]
        if lf.get("obj") is not None:
            work_objs.append((origin, lf["obj"]))
        work_text = lf.get("info", {}).get("text", "")
        if work_text:
            work_objs.append((origin + "#text", work_text))
    # top-level / shallow nested directive keys in case.json (e.g. primary_key, target_units, duplicate_policy)
    case_obj = config.get("case_obj") or {}
    dir_keys = ("primary_key", "primary_keys", "key", "keys", "id_columns", "unique_key", "unique_keys",
                "duplicate_key", "dedupe_key", "duplicate_policy", "keep_policy", "outlier_policy", "outlier_action",
                "missing_policy", "invalid_policy", "target_units", "unit_map", "unit_rules", "decimal_comma")
    if isinstance(case_obj, dict):
        for dk in dir_keys:
            if dk in case_obj:
                val = case_obj.get(dk)
                if val not in (None, "", [], {}):
                    directives.setdefault(dk, val)
        for subk in ("cleaning", "cleaning_config", "config", "metadata", "meta", "settings"):
            sub = case_obj.get(subk)
            if isinstance(sub, dict):
                for dk in dir_keys:
                    if dk in sub and sub[dk] not in (None, "", [], {}):
                        directives.setdefault(dk, sub[dk])
    # normalize duplicate_policy dict forms
    dp0 = directives.get("duplicate_policy")
    if isinstance(dp0, dict):
        if not any(k in directives for k in ("primary_key", "primary_keys", "key", "keys", "unique_key")):
            for pk in ("key", "keys", "primary_key", "primary_keys", "on", "fields", "columns", "unique_key"):
                if dp0.get(pk) not in (None, "", [], {}):
                    directives["primary_key"] = dp0[pk]
                    break
        if "keep_policy" not in directives:
            for kk in ("keep", "keep_policy", "policy", "rule", "winner"):
                if dp0.get(kk):
                    directives["keep_policy"] = dp0[kk]
                    break
    texts = [config.get("task_text", "")]
    for origin, obj in work_objs:
        if isinstance(obj, str):
            texts.append(obj)
        else:
            d = _flatten_directives(obj)
            for k, v in d.items():
                directives.setdefault(k, v)
            # also keep full object
            directives.setdefault("workorder_objects", []).append({"origin": origin, "obj": obj})
    # parse markdown/text directives cautiously
    joined = "\n".join(t for t in texts if t)
    directives["_text"] = joined
    # keep first mention of known global policies
    if "missing_policy" not in directives:
        if re.search(r"(do not|don't|never|no)\s+impute|不得填补|不填补|禁止填补|不做插补|不进行插补|保留缺失", joined, re.I):
            directives["missing_policy"] = "no_imputation; leave_missing_blank_and_flag"
        if re.search(r"\bimpute\b|插补|填补", joined, re.I) and not re.search(r"(do not|don't|never|no)\s+impute|不得填补|不填补|禁止填补", joined, re.I):
            directives.setdefault("notes_conflict", []).append("text mentions imputation; task note says do not impute missing/invalid source values; script will not impute")
    if "outlier_policy" not in directives:
        if re.search(r"flag\s+only|仅标记|只标记|保留并标记|保留并.*?标记|标记.*?保留", joined, re.I):
            directives["outlier_policy"] = "flag_only"
        elif re.search(r"(?:do not|don't|never|without)\s+(?:remove|exclude|delete|drop)|不删除|不剔除|不要删除|不要剔除|keep\s+(?:them|values?|rows?)\b.*(?:flag|mark)|(?:flag|mark)\b[^.\n]{0,60}(?:but|and)\s+(?:do not|don't|not)\s+(?:remove|exclude|delete|drop)", joined, re.I):
            directives["outlier_policy"] = "flag_only"
        elif re.search(r"(exclude|drop|remove|剔除|排除)\s+(?:the\s+)?(out[- ]of[- ]range|outlier|异常)", joined, re.I):
            directives["outlier_policy"] = "exclude_out_of_range"
        elif re.search(r"(set|change|mark)\s+(?:out[- ]of[- ]range|outlier|invalid)?\s*(?:values?|cells?)?\s*(?:to|as)\s+(?:blank|missing|null|NA)|置空|设为缺失", joined, re.I):
            directives["outlier_policy"] = "set_blank"
    if "keep_policy" not in directives:
        m = re.search(r"keep\s+(the\s+)?(first|last|most\s+complete|most_complete|most\s+recent|most_recent)|保留\s*(第一条|最后一条|最完整|最新)", joined, re.I)
        if m:
            val = m.group(2).lower()
            if "first" in val or "第一" in val:
                directives["keep_policy"] = "first"
            elif "last" in val or "最后" in val:
                directives["keep_policy"] = "last"
            elif "complete" in val or "完整" in val:
                directives["keep_policy"] = "most_complete"
            elif "recent" in val or "最新" in val:
                directives["keep_policy"] = "most_recent"
    # ----- structured natural-language workorder parsing (best effort; explicit JSON wins) -----
    def _clean_token(x: str) -> str:
        return clean_cell_text(x).strip("`'\" ").strip()

    def _parse_code_list(text: str) -> list[str]:
        seg = re.split(r"[。\n]", text)[0]
        toks = re.split(r"[,;|，；、]", seg)
        out = []
        for t in toks:
            t = _clean_token(t)
            t = re.sub(r"^(?:and|or|以及|和|或)\s+", "", t, flags=re.I)
            if not t or len(t) > 40:
                continue
            if len(t.split()) > 5:
                continue
            out.append(t)
        return out

    # global missing / invalid code lists
    if "missing_codes" not in directives:
        m = re.search(r"(?:missing\s+codes?|missing\s+tokens?|null\s+tokens?|na\s+values?|缺失(?:编码|标记|值)?)\s*(?:are|is|include|includes|[:：=])\s*([^\n。.]{1,160})", joined, re.I)
        if m:
            toks = _parse_code_list(m.group(1))
            if toks and len(toks) <= 30:
                directives["missing_codes"] = toks
    if "invalid_codes" not in directives:
        m = re.search(r"(?:invalid\s+codes?|sentinel(?:\s+values?|\s+codes?)?|无效(?:编码|值)?|哨兵值)\s*(?:are|is|include|includes|[:：=])\s*([^\n。.]{1,160})", joined, re.I)
        if m:
            toks = _parse_code_list(m.group(1))
            if toks and len(toks) <= 30:
                directives["invalid_codes"] = toks

    # target-unit mentions in text
    unit_pat = r"([%a-zA-Zµμ°][A-Za-z0-9µμ°%./^*\-]{0,24})"
    field_pat = r"([A-Za-z0-9_\-+\u4e00-\u9fff ]{1,40})"
    text_units: dict[str, str] = {}
    for line in joined.split("\n"):
        line = clean_cell_text(line)
        if not line:
            continue
        pats = [
            r"(?:convert|report|express|normalize|standardize|rescale)\s+(?:the\s+)?(?:values?\s+of\s+|all\s+)?([A-Za-z0-9_\-+]{1,30})\s+(?:to|into|in|as)\s+(?:the\s+)?(?:unit\s+)?" + unit_pat,
            r"(?:and|,|;)\s+([A-Za-z0-9_\-+]{1,30})\s+(?:to|into|in|as)\s+(?:the\s+)?(?:unit\s+)?" + unit_pat,
            r"(?:target|canonical|standard|output)\s+unit\s+(?:for\s+)?([A-Za-z0-9_\-+]{1,30})\s*(?:is|:|=)\s*" + unit_pat,
            r"(?:unit|units)\s+for\s+([A-Za-z0-9_\-+]{1,30})\s*(?:is|:|=)\s*" + unit_pat,
            r"([A-Za-z0-9_\-+]{1,30})\s+(?:should be|must be|is reported|reported in|expressed in)\s+" + unit_pat,
            r"(?:将|把)?\s*([A-Za-z0-9_\-+\u4e00-\u9fff]{1,30})\s*(?:换算|转换|统一|报告|表示)(?:为|到|至|成)\s*" + unit_pat,
            r"([A-Za-z0-9_\-+\u4e00-\u9fff]{1,30})\s*(?:的)?(?:目标|标准|统一)单位(?:为|是|[:：])?\s*" + unit_pat,
        ]
        for pat in pats:
            for mm in re.finditer(pat, line, re.I):
                fld, unit = _clean_token(mm.group(1)), _clean_token(mm.group(2)).strip(".,;:，。；：")
                fld = re.sub(r"^(?:all|the|each|every|values?|data|column|field|指标|字段|所有|各)\s*", "", fld, flags=re.I).strip()
                fld = fld.strip("and|,; ")
                if fld and unit and (unit_info(unit) is not None or unit in ("%", "permille", "ppm", "ppb")):
                    text_units.setdefault(fld, unit)
    if text_units:
        existing_units = directives.get("target_units") if isinstance(directives.get("target_units"), dict) else {}
        merged_units = dict(existing_units)
        for k, v in text_units.items():
            merged_units.setdefault(k, v)
        directives["target_units"] = merged_units

    # primary key mentions in text
    if not any(k in directives for k in ("primary_key", "primary_keys", "key", "keys", "id_columns", "unique_key")):
        pk_patterns = [
            r"(?:primary|unique|duplicate|dedup(?:e)?|composite)\s+keys?(?:\s+(?:fields?|columns?))?\s*(?:is|are|[:=])\s*([^\n.;。；]{1,120})",
            r"dedup(?:licate)?\s+(?:on|by|using)\s+([^\n.;。；]{1,120})",
            r"(?:主键|唯一键|去重键|去重字段|重复判定键)\s*(?:为|是|[:：])?\s*([^\n。；]{1,120})",
            r"按\s*([^\n。；]{1,120}?)\s*(?:进行)?去重",
            r"key\s+(?:is|are|[:=])\s*([^\n.;。；]{1,120})",
        ]
        for pat in pk_patterns:
            mm = re.search(pat, joined, re.I)
            if mm:
                raw = mm.group(1)
                raw = re.split(r"(?:\.\s|。|\bwhere\b|\bused\b|\bfor\b)", raw)[0]
                toks = [clean_cell_text(x).strip("`'\" ") for x in re.split(r"[+,;|，、/]|\band\b|\b和\b|\b与\b", raw, flags=re.I) if clean_cell_text(x)]
                if toks and len(toks) <= 8 and all(len(t) <= 60 for t in toks):
                    directives["primary_key"] = toks
                    break

    # output file mentions in backticks and plain filenames
    mentioned = re.findall(r"`([^`\n]+\.(?:csv|tsv|json|md|txt))`", joined, re.I)
    plain = re.findall(r"(?<![\w/])([A-Za-z0-9_\-]+\.(?:csv|tsv|json|md|txt))\b", joined, re.I)
    directives["mentioned_output_files"] = list(dict.fromkeys([_clean_token(x) for x in mentioned + plain]))
    return directives


def apply_target_units(fields: list[dict[str, Any]], directives: dict[str, Any]) -> None:
    # global missing/invalid tokens declared by the workorder apply to every field
    gm = directives.get("missing_codes")
    gi = directives.get("invalid_codes")
    if isinstance(gm, str):
        gm = [x.strip() for x in re.split(r"[|,;]", gm) if x.strip()]
    if isinstance(gi, str):
        gi = [x.strip() for x in re.split(r"[|,;]", gi) if x.strip()]
    if isinstance(gm, list):
        for f in fields:
            f["missing_codes"] = list(dict.fromkeys(list(f.get("missing_codes", [])) + [str(x) for x in gm]))
    if isinstance(gi, list):
        for f in fields:
            f["invalid_codes"] = list(dict.fromkeys(list(f.get("invalid_codes", [])) + [str(x) for x in gi]))
    target_units = directives.get("target_units")
    if not isinstance(target_units, dict):
        return
    alias = {}
    for f in fields:
        for a in [f["name"]] + f.get("aliases", []):
            alias[norm_key(a)] = f
    for k, v in target_units.items():
        if not isinstance(v, (str, int, float)):
            continue
        f = alias.get(norm_key(k))
        if f is None:
            # tolerate metric names containing unit or whitespace
            for a, ff in alias.items():
                if a and (a in norm_key(k) or norm_key(k) in a):
                    f = ff
                    break
        if f is not None:
            f["target_unit"] = clean_cell_text(v)
            f["unit"] = f["target_unit"]


def determine_key_fields(fields: list[dict[str, Any]], columns: list[str] | None, directives: dict[str, Any]) -> list[str]:
    col_map = {norm_key(c): c for c in (columns or [f["name"] for f in fields])}
    alias = {}
    for f in fields:
        for a in [f["name"], f.get("raw_name", "")] + f.get("aliases", []):
            if a:
                alias[norm_key(a)] = f["name"]
    explicit = None
    for key in ("primary_key", "primary_keys", "key", "keys", "id_columns", "unique_key", "unique_keys"):
        if key in directives and directives[key] not in (None, "", [], {}):
            explicit = directives[key]
            break
    def resolve_one(v: Any) -> str | None:
        if not isinstance(v, str):
            return None
        if v in col_map.values():
            return v
        nk = norm_key(v)
        if nk in col_map:
            return col_map[nk]
        if nk in alias:
            return alias[nk]
        return None
    if explicit:
        if isinstance(explicit, list):
            vals = [str(v) for v in explicit]
        else:
            s_exp = clean_cell_text(explicit)
            vals = [x.strip() for x in re.split(r"[+,;|，、/]|\band\b|\b和\b|\b与\b", s_exp, flags=re.I) if x.strip()]
            if len(vals) == 1 and not resolve_one(vals[0]):
                vals = s_exp.split()
        resolved = []
        for v in vals:
            col = resolve_one(v)
            if col is None and isinstance(v, str) and " " in v:
                parts = v.split()
                if parts and all(resolve_one(p) for p in parts):
                    for p in parts:
                        c = resolve_one(p)
                        if c and c not in resolved:
                            resolved.append(c)
                    continue
            if col and col not in resolved:
                resolved.append(col)
        if resolved:
            return resolved
    dict_pk = [f["name"] for f in fields if f.get("primary_key")]
    if dict_pk:
        return dict_pk
    # Auto-infer a conservative key
    cols = [c for c in (columns or [f["name"] for f in fields])]
    id_candidates = [c for c in cols if re.search(r"(^id$|_id$|^sample(?:_|$)|specimen|record|subject|patient|sample$|编号|样本|受试者)", c, re.I)]
    context_candidates = [c for c in cols if re.search(r"(batch|visit|date|time|replicate|rep|site|position|group|批次|日期|时间|访视|重复|站点|位置|组)", c, re.I)]
    if id_candidates:
        # Prefer composite id + context to avoid collapsing distinct batches/visits.
        chosen = list(dict.fromkeys(id_candidates[:2] + [c for c in context_candidates if c not in id_candidates[:2]][:3]))
        return chosen
    return []


# ---------------------------------------------------------------------------
# output contract extraction
# ---------------------------------------------------------------------------

def _scan_json_objects_with_key(text: str, key_names: tuple[str, ...]) -> list[Any]:
    res = []
    dec = json.JSONDecoder()
    keys_norm = {norm_key(k) for k in key_names}
    pos = 0
    while True:
        idx = text.find("{", pos)
        if idx < 0:
            break
        try:
            obj, end = dec.raw_decode(text[idx:])
        except Exception:
            pos = idx + 1
            continue
        if isinstance(obj, dict):
            for k, v in obj.items():
                if norm_key(k) in keys_norm:
                    res.append(v)
        pos = idx + max(1, end)
    return res


def _register_contract_value(v: Any, context: str, parsed: dict[str, Any]) -> None:
    if isinstance(v, str):
        s = clean_cell_text(v)
        if re.search(r"\.(csv|tsv|json|md|txt)$", s, re.I):
            add_contract_file(s, parsed)
        else:
            return
    elif isinstance(v, list):
        for item in v:
            _register_contract_value(item, context, parsed)
    elif isinstance(v, dict):
        # mapping of filename -> columns/fields/spec
        filename_keys = [k for k in v.keys() if isinstance(k, str) and re.search(r"\.(csv|tsv|json|md|txt)$", k, re.I)]
        if filename_keys:
            for fk in filename_keys:
                spec = add_contract_file(fk, parsed)
                fv = v[fk]
                if isinstance(fv, (list, str)):
                    spec["required_columns"] = _as_name_list(fv)
                elif isinstance(fv, dict):
                    cols = []
                    for ck in ("columns", "required_columns", "fields", "required_fields", "keys", "required_keys", "result_fields"):
                        if ck in fv:
                            cols = _as_name_list(fv[ck])
                            if ck in ("fields", "required_fields", "result_fields"):
                                spec["required_fields"] = cols
                            break
                    if cols:
                        # required_fields on JSON outputs describe object keys, not CSV columns
                        if fk.lower().endswith((".json", ".jsonl")):
                            spec["required_fields"] = cols
                        else:
                            spec["required_columns"] = cols
            return
        # file spec?
        path = None
        for k in ("path", "file", "filename", "file_name", "name", "output", "artifact"):
            if isinstance(v.get(k), str) and re.search(r"\.(csv|tsv|json|md|txt)$", v[k], re.I):
                path = v[k]
                break
        if path:
            spec = add_contract_file(path, parsed)
            for ck in ("columns", "required_columns", "fields", "required_fields", "keys", "required_keys", "schema"):
                if ck in v:
                    norm_cols = _as_name_list(v[ck])
                    spec["required_columns"] = norm_cols
                    if ck in ("fields", "required_fields"):
                        spec["required_fields"] = norm_cols
        else:
            for k, vv in v.items():
                nk = norm_key(k)
                if nk in {norm_key(x) for x in ("required_files", "files", "output_files", "deliverables", "required_outputs", "artifacts")}:
                    _register_contract_value(vv, context, parsed)
                elif nk in {norm_key(x) for x in ("required_columns", "columns", "fields", "required_fields", "required_keys", "keys", "result_fields", "required_result_fields")}:
                    if isinstance(vv, list) or isinstance(vv, str):
                        names = _as_name_list(vv)
                        if context and context.lower().endswith((".csv", ".tsv", ".json", ".md", ".txt")):
                            add_contract_file(context, parsed)["required_columns"].extend(names)
                        else:
                            parsed["required_fields"].extend(names)
                elif isinstance(vv, (dict, list)):
                    _register_contract_value(vv, k if re.search(r"\.(csv|tsv|json|md|txt)$", k, re.I) else context, parsed)


def _as_name_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        s = clean_cell_text(v)
        if "," in s:
            return [x.strip() for x in s.split(",") if x.strip()]
        return [s] if s else []
    if isinstance(v, list):
        out = []
        for x in v:
            if isinstance(x, str):
                out.append(clean_cell_text(x))
            elif isinstance(x, dict):
                nm = x.get("name") or x.get("field") or x.get("column") or x.get("key")
                if nm:
                    out.append(clean_cell_text(nm))
        return [x for x in out if x]
    return []


def add_contract_file(path: str, parsed: dict[str, Any]) -> dict[str, Any]:
    rel = clean_cell_text(path).replace("\\", "/")
    rel = rel.lstrip("./")
    if rel not in parsed["files"]:
        parsed["files"][rel] = {
            "path": rel, "basename": os.path.basename(rel), "ext": os.path.splitext(rel)[1].lower(),
            "required_columns": [], "required_fields": [], "declared": True,
        }
    return parsed["files"][rel]


def parse_output_contract(config: dict[str, Any]) -> dict[str, Any]:
    contract_objs = []
    for ent in config.get("embedded_contract", []):
        contract_objs.append(ent.get("obj"))
    case_obj = config.get("case_obj", {})
    if isinstance(case_obj, dict):
        for key in CONTRACT_KEYS:
            if key in case_obj:
                contract_objs.append(case_obj[key])
    # task.md fenced JSON
    task_text = config.get("task_text", "")
    contract_objs.extend(_scan_json_objects_with_key(task_text, CONTRACT_KEYS))
    for m in re.finditer(r"```(?:json|yaml|yml)?\s*(.*?)```", task_text, re.S | re.I):
        block = m.group(1)
        try:
            obj = _structured_from_text(block)
            if isinstance(obj, dict) and any(norm_key(k) in {norm_key(x) for x in CONTRACT_KEYS} for k in obj):
                for k, v in obj.items():
                    if norm_key(k) in {norm_key(x) for x in CONTRACT_KEYS}:
                        contract_objs.append(v)
        except Exception:
            pass
    parsed = {"raw": contract_objs, "files": {}, "required_fields": [], "required_columns": [], "mentioned_files": [], "notes": []}
    for obj in contract_objs:
        if isinstance(obj, dict):
            _register_contract_value(obj, "", parsed)
        elif isinstance(obj, list):
            _register_contract_value(obj, "", parsed)
        elif isinstance(obj, str):
            _register_contract_value(obj, "", parsed)
    # also register output file mentions in task text; skip names that match input files
    input_names = set()
    for f in config.get("files", []) or []:
        rel = str(f.get("rel", "")).replace("\\", "/")
        input_names.add(rel.lower())
        input_names.add(os.path.basename(rel).lower())
        if f.get("path"):
            input_names.add(Path(f["path"]).name.lower())
    mentioned = re.findall(r"`([^`\n]+\.(?:csv|tsv|json|md|txt))`", task_text, re.I)
    plain = re.findall(r"(?<![\w/])([A-Za-z0-9_\-]+\.(?:csv|tsv|json|md|txt))\b", task_text, re.I)
    output_words = re.compile(r"(clean|report|result|summary|issue|quality|qa|rule|dictionary|metadata|log|output)", re.I)
    for m in mentioned + plain:
        mm = m.replace("\\", "/").lstrip("./")
        base = os.path.basename(mm).lower()
        parsed["mentioned_files"].append(mm)
        if mm.lower() in input_names or base in input_names:
            continue
        if output_words.search(base) and mm not in parsed["files"]:
            add_contract_file(mm, parsed)
            parsed["files"][mm]["declared"] = False
    parsed["mentioned_files"] = list(dict.fromkeys(parsed["mentioned_files"]))
    parsed["required_fields"] = list(dict.fromkeys(parsed["required_fields"]))
    parsed["required_columns"] = list(dict.fromkeys(parsed["required_columns"]))
    # extract likely required result field names from prose instructions
    known_fields = {
        "case_id", "status", "summary", "output_contract", "artifacts", "data_quality", "cleaning_rules",
        "issues", "uncertainty", "sources", "change_log", "self_check", "provenance", "cleaned_data",
        "quality_report", "rule_log", "cleaning_log", "cleaned_table", "issues_summary", "warnings",
        "methodology", "limitations", "verification", "metrics",
    }
    prose_parts = [task_text] + [x for x in (o if isinstance(o, str) else "" for o in contract_objs) if x]
    for txt in prose_parts:
        for m in re.finditer(r"(?:result\.json|result.json|result|结果)[^.\n。]{0,100}?(?:must\s+(?:include|contain|have)|include|contains|includes|包含|包括|字段|fields?|keys?)\s*[:：]?\s*([^\n。]{2,300})", txt, re.I):
            seg = m.group(1)
            toks = re.findall(r"`?([A-Za-z_][A-Za-z0-9_]*)`?", seg)
            for tok in toks:
                if tok.lower() in known_fields or tok.lower().startswith(("cleaned_", "quality_", "rule_", "self_", "output_")):
                    parsed["required_fields"].append(tok)
    parsed["required_fields"] = list(dict.fromkeys(parsed["required_fields"]))
    return parsed


def build_configuration(input_dir: str | Path) -> dict[str, Any]:
    cfg = load_case_configuration(input_dir)
    fields = merge_dictionary(cfg.get("embedded_dict", []), cfg.get("dictionary_raw", []))
    fields, unmatched_rules = merge_rules(fields, cfg.get("embedded_rules", []) + cfg.get("rules_raw", []))
    directives = extract_directives(cfg)
    apply_target_units(fields, directives)
    contract = parse_output_contract(cfg)
    cfg.update({
        "fields": fields,
        "unmatched_rules": unmatched_rules,
        "directives": directives,
        "contract": contract,
    })
    return cfg
