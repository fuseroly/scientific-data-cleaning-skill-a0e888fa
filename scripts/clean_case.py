#!/usr/bin/env python3
"""Scientific Data Cleaning Skill runner.

Usage:
    python clean_case.py --input /input --output /app/output --work /app/work

Reads case.json, task.md, data dictionaries, per-metric unit/QC rules, cleaning
workorders and tabular data, then writes auditable cleaned artifacts and
result.json under the output directory. Standard-library only.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import shutil
import sys
import time
import traceback
from collections import Counter, OrderedDict
from decimal import Decimal
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from sdc_utils import (  # noqa: E402
    VERSION,
    clean_cell_text,
    csv_cell,
    decimal_str,
    json_default,
    norm_key,
    normalize_text,
    read_xlsx_sheets,
    sha256_bytes,
    sha256_file,
    slugify,
    write_csv,
    write_json,
    write_text,
)
from sdc_config import (  # noqa: E402
    build_configuration,
    determine_key_fields,
    parse_output_contract,
)
from sdc_pipeline import (  # noqa: E402
    build_quality_stats,
    build_tables_from_raw,
    clean_table,
    dedupe_rows,
    detect_long_mode,
    build_field_lookup,
    load_raw_tables,
)

DEFAULT_OUTPUT_FILES = {
    "cleaned_data.csv": "cleaned table (one row per retained record)",
    "cleaned_data_with_flags.csv": "cleaned table with row/column audit flags",
    "quality_report.json": "machine-readable field-level quality report",
    "quality_report.md": "human-readable quality report",
    "issue_log.csv": "per-cell and per-row issue log",
    "duplicate_groups.csv": "detected duplicate groups and keep/merge decisions",
    "removed_rows.csv": "rows removed as duplicates",
    "data_dictionary_resolved.json": "normalized field dictionary actually used",
    "rules_applied.json": "rules, directives and their provenance",
    "raw_snapshot.csv": "decoded raw cells before cleaning, with row provenance",
    "column_mapping.csv": "raw header to canonical column mapping",
    "provenance.json": "input hashes, versions, runtime and artifact hashes",
    "cleaning_log.txt": "plain-text step-by-step cleaning log",
    "self_check.json": "internal consistency checks between outputs",
}


def _safe_output_path(output_dir: Path, rel: str) -> Path:
    rel = clean_cell_text(rel).replace("\\", "/").lstrip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"unsafe output path: {rel}")
    target = output_dir.joinpath(*parts)
    try:
        target.resolve().relative_to(output_dir.resolve())
    except Exception:
        raise ValueError(f"output path escapes output directory: {rel}")
    return target


def _write_cleaned_csv(path: Path, rows: list[dict[str, Any]], columns: list[str], extra_cols: bool = False) -> None:
    header = list(columns)
    if extra_cols:
        header += ["__row_id__", "__source_file__", "__source_row__", "__table_id__", "__row_status__", "__flags__", "__cell_flags__"]
    out_rows = []
    for r in rows:
        d = {c: r["cleaned"].get(c, "") for c in columns}
        if extra_cols:
            d["__row_id__"] = r.get("row_id", "")
            d["__source_file__"] = r.get("source_file", "")
            d["__source_row__"] = r.get("source_row", "")
            d["__table_id__"] = r.get("table_id", "")
            d["__row_status__"] = r.get("row_status", "")
            d["__flags__"] = "|".join(r.get("row_flags", []))
            cf = []
            for c in columns:
                cell = r["cells"].get(c)
                if cell and (cell.get("flags") or cell.get("status") not in ("valid", "valid_flagged")):
                    bits = [cell.get("status", "")] + list(cell.get("flags", []))
                    cf.append(f"{c}:{'+'.join(bits)}")
            d["__cell_flags__"] = "; ".join(cf)
        out_rows.append(d)
    write_csv(path, out_rows, header)


def _issue_rows(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cols = ["row_id", "source_file", "source_row", "column", "metric", "raw_value", "issue_type", "action", "detail", "rule_source"]
    return [{c: i.get(c, "") for c in cols} for i in issues]


def _write_quality_report_md(path: Path, case_id: str, stats: dict[str, Any], duplicate_groups: list[dict[str, Any]], issues: list[dict[str, Any]], uncertainties: list[dict[str, Any]]) -> None:
    s = stats["summary"]
    lines = []
    lines.append(f"# Data Quality Report — {case_id}")
    lines.append("")
    lines.append("This report is generated from the same in-memory and written outputs as `cleaned_data.csv` and `issue_log.csv`. It does not impute missing/invalid source values and does not infer population statistics.")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(f"- Raw rows: **{s['raw_rows']}**")
    lines.append(f"- Rows after cleaning (retained): **{s['rows_after_cleaning']}**")
    lines.append(f"- Rows removed as duplicates: **{s['rows_removed_as_duplicates']}**")
    lines.append(f"- Rows excluded by explicit out-of-range rule: **{s['rows_excluded_by_rule']}**")
    lines.append(f"- Duplicate groups: **{s['duplicate_groups']}** (merged: {s['duplicate_groups_merged']}, not merged because context differs: {s['duplicate_groups_not_merged_context_differs']})")
    lines.append(f"- Issue records: **{s['issues_total']}**")
    lines.append(f"- Missing/censored cells (raw): **{s['missing_cell_count_raw']}**")
    lines.append(f"- Missing/censored cells (retained): **{s['missing_cell_count_final']}**")
    lines.append(f"- Out-of-range cells: **{s['out_of_range_cells']}**")
    lines.append(f"- Unit-converted cells: **{s['converted_cells']}**")
    lines.append(f"- Columns: {', '.join(s['columns'])}")
    lines.append("")
    lines.append("## Field-level quality")
    lines.append("")
    lines.append("| field | type | declared_unit | target_unit | raw_cells | final_cells | missing_final | missing_rate_final | n_valid_numeric | min | median | max |")
    lines.append("|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for col, fs in stats["fields"].items():
        ns = fs.get("numeric_summary") or {}
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {:.4f} | {} | {} | {} | {} |".format(
            col, fs.get("type", ""), fs.get("declared_unit", ""), fs.get("target_unit", ""),
            fs.get("raw_cell_count", 0), fs.get("final_cell_count", 0),
            fs.get("missing_or_blank_count_final", 0), fs.get("missing_or_blank_rate_final", 0.0),
            ns.get("n_valid", 0), ns.get("min", ""), ns.get("median", ""), ns.get("max", ""),
        ))
    lines.append("")
    lines.append("## Issue counts")
    lines.append("")
    if s.get("issue_type_counts"):
        lines.append("| issue_type | count |")
        lines.append("|---|---:|")
        for k, v in sorted(s["issue_type_counts"].items()):
            lines.append(f"| {k} | {v} |")
    else:
        lines.append("No issues recorded.")
    lines.append("")
    lines.append("## Duplicate groups")
    lines.append("")
    if duplicate_groups:
        for g in duplicate_groups:
            lines.append(f"- **{g['group_id']}** — status={g['status']}; kept={g.get('kept_row_id')}; rows={', '.join(g.get('row_ids', []))}; reason={g.get('reason', '')}; conflicting_columns={', '.join(g.get('conflicting_columns', []))}")
    else:
        lines.append("No duplicate groups detected.")
    lines.append("")
    lines.append("## Uncertainties and manual confirmation")
    lines.append("")
    if uncertainties:
        for u in uncertainties:
            lines.append(f"- {u.get('type', 'uncertainty')}: {u.get('detail', '')}")
    else:
        lines.append("None recorded beyond the explicit flags in `issue_log.csv`.")
    lines.append("")
    lines.append("## Processing rule")
    lines.append("")
    lines.append("- Missing, sentinel/sentinel-like, non-detect, and invalid source values are left blank in `cleaned_data.csv` and flagged in `issue_log.csv`; no mean/median/LOD substitution or other imputation is applied.")
    lines.append("- Unit conversions use exact Decimal arithmetic and record source/target unit and factor in the issue log; ambiguous conversions are flagged and not silently applied.")
    lines.append("- Out-of-range values follow field/workorder rules; without an explicit rule, hard/physical-bound violations are blanked and flagged, while soft QC-range violations are retained and flagged.")
    lines.append("- Duplicate decisions and context conflicts are listed above; rows with equal auto-inferred sample IDs but different batch/date/visit context are retained as distinct records.")
    write_text(path, "\n".join(lines) + "\n")


def build_metric_stats(raw_rows: list[dict[str, Any]], final_rows: list[dict[str, Any]], cleaned_tables: list[dict[str, Any]], fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-metric summary for long-format tables (helps audit metric-level rules and missingness)."""
    table_long = {ct["table"]["table_id"]: ct.get("long_mode") for ct in cleaned_tables if ct.get("long_mode")}
    if not table_long:
        return []
    fields_by_name = {f["name"]: f for f in fields}
    stats: dict[str, dict[str, Any]] = {}

    def ensure(m: str) -> dict[str, Any]:
        if m not in stats:
            stats[m] = {
                "metric": m, "raw_rows": 0, "final_rows": 0,
                "missing_raw": 0, "missing_final": 0, "out_of_range_raw": 0,
                "converted_cells": 0, "status_counts_raw": {}, "flag_counts_raw": {}, "flag_counts_final": {},
                "values_final": [], "target_unit": None, "field_rule_source": "",
            }
        return stats[m]

    for r in raw_rows:
        lm = table_long.get(r.get("table_id"))
        if not lm:
            continue
        m = clean_cell_text(r.get("cleaned", {}).get(lm.get("metric_col", ""), ""))
        if not m:
            continue
        d = ensure(m)
        d["raw_rows"] += 1
        cell = r.get("cells", {}).get(lm.get("value_col", ""))
        if cell:
            st = cell.get("status", "")
            d["status_counts_raw"][st] = d["status_counts_raw"].get(st, 0) + 1
            if st in ("missing", "missing_sentinel", "below_lod", "invalid", "invalid_sentinel") or cell.get("cleaned") in (None, ""):
                d["missing_raw"] += 1
            for fl in cell.get("flags", []):
                d["flag_counts_raw"][fl] = d["flag_counts_raw"].get(fl, 0) + 1
                if fl in ("out_of_range_qc", "out_of_range_hard"):
                    d["out_of_range_raw"] += 1
                if fl == "unit_converted":
                    d["converted_cells"] += 1
    for r in final_rows:
        lm = table_long.get(r.get("table_id"))
        if not lm:
            continue
        m = clean_cell_text(r.get("cleaned", {}).get(lm.get("metric_col", ""), ""))
        if not m:
            continue
        d = ensure(m)
        d["final_rows"] += 1
        cell = r.get("cells", {}).get(lm.get("value_col", ""))
        if cell:
            if cell.get("cleaned") in (None, ""):
                d["missing_final"] += 1
            for fl in cell.get("flags", []):
                d["flag_counts_final"][fl] = d["flag_counts_final"].get(fl, 0) + 1
            v = cell.get("cleaned")
            if v not in (None, ""):
                try:
                    d["values_final"].append(Decimal(str(v)))
                except Exception:
                    pass
    out = []
    for m, d in stats.items():
        fspec = fields_by_name.get(m)
        if fspec is None:
            nk = norm_key(m)
            fspec = next((f for f in fields if nk and (norm_key(f["name"]) == nk or any(norm_key(a) == nk for a in f.get("aliases", []) or []))), None)
        if fspec is not None:
            d["target_unit"] = fspec.get("target_unit") or fspec.get("unit")
            d["field_rule_source"] = fspec.get("_origin", "")
            d["qc_bounds"] = {k: fspec.get(k) for k in ("min", "max", "hard_min", "hard_max", "lod", "loq") if fspec.get(k) is not None}
            if fspec.get("missing_codes"):
                d["missing_codes"] = fspec.get("missing_codes")
        vals = sorted(d["values_final"])
        numeric = None
        if vals:
            n = len(vals)
            def med(a):
                return a[n // 2] if n % 2 else (a[n // 2 - 1] + a[n // 2]) / Decimal(2)
            numeric = {"n": n, "min": decimal_str(vals[0]), "median": decimal_str(med(vals)), "max": decimal_str(vals[-1])}
        d.pop("values_final", None)
        d["numeric_summary"] = numeric
        out.append(d)
    return out


def _load_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _collect_contract_aliases(contract_raws: list[Any]) -> tuple[list[str], dict[str, Any]]:
    """Extract required top-level result field names and any declarative file mappings."""
    fields: list[str] = []
    file_map: dict[str, Any] = {}

    def walk(obj: Any, parent_key: str = ""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                nk = k.strip() if isinstance(k, str) else str(k)
                if nk.lower().endswith((".csv", ".tsv", ".json", ".md", ".txt")):
                    file_map[nk] = v
                    continue
                if nk.lower() in ("required_fields", "required_keys", "result_fields", "required_result_fields", "fields", "columns", "required_columns", "required_files", "files", "outputs"):
                    if nk.lower() in ("result_fields", "required_result_fields") and isinstance(v, list):
                        for item in v:
                            if isinstance(item, str):
                                fields.append(item)
                    continue
                if nk.lower() == "required" and isinstance(v, list):
                    for item in v:
                        if isinstance(item, str):
                            fields.append(item)
                    continue
                if nk.lower() in ("notes", "note", "description", "instructions", "schema_version", "version", "task", "title"):
                    continue
                if nk.lower() in ("case_id", "status", "summary", "artifacts", "quality_report", "cleaned_data", "cleaned_table", "data_dictionary", "rules_applied", "issues", "uncertainty", "sources", "change_log", "self_check", "provenance", "output_contract"):
                    # keep as required top-level field if value is scalar/list/string
                    fields.append(nk)
                elif parent_key in ("properties",) or nk in ("properties",):
                    pass
                else:
                    fields.append(nk)
                walk(v, nk)
        elif isinstance(obj, list):
            for it in obj:
                walk(it, parent_key)
    for c in contract_raws:
        walk(c)
    # remove meta keys
    drop = {"type", "required", "description", "title", "properties", "items", "additionalProperties", "schema", "version", "path", "file", "filename", "format", "columns", "required_columns", "required_fields", "keys", "required_keys"}
    fields = [f for f in dict.fromkeys(fields) if f and f.lower() not in drop]
    return fields, file_map


def _artifact_value_for(name: str, artifacts_map: dict[str, str], result: dict[str, Any]) -> Any:
    low = name.lower()
    if low in result:
        return result[low]
    _summary = result.get("summary") or {}
    if low in ("raw_rows", "n_raw_rows", "input_rows", "input_row_count", "rows_raw"):
        return _summary.get("raw_rows")
    if low in ("cleaned_rows", "final_rows", "retained_rows", "rows_cleaned", "cleaned_row_count", "rows_after_cleaning", "n_cleaned_rows"):
        return _summary.get("rows_after_cleaning")
    if low in ("removed_duplicates", "duplicate_rows_removed", "duplicates_removed", "duplicate_count", "duplicate_rows", "n_duplicates_removed"):
        return _summary.get("rows_removed_as_duplicates")
    if low in ("duplicate_groups_count", "n_duplicate_groups", "duplicate_groups_total"):
        return _summary.get("duplicate_groups")
    if low in ("issues_total", "issue_count", "n_issues"):
        return _summary.get("issues_total")
    if low in ("out_of_range_cells", "out_of_range_count", "n_out_of_range"):
        return _summary.get("out_of_range_cells")
    if low in ("converted_cells", "converted_count", "n_converted"):
        return _summary.get("converted_cells")
    if low in ("missing_cells_final", "missing_count", "missing_cell_count_final", "blank_count"):
        return _summary.get("missing_cell_count_final")
    if low in ("cleaned_records", "cleaned_rows_data", "records", "cleaned_data_records", "cleaned_data_rows"):
        return result.get(low)
    if low in ("case_id", "task_id", "taskid", "challenge_case_id"):
        return result.get("case_id")
    if low == "status":
        return result.get("status")
    if low in ("files", "output_files", "outputs", "deliverables", "artifacts_list"):
        return result.get("artifacts")
    if low == "summary":
        return result.get("summary")
    if low == "quality_report" or ("quality" in low and "report" in low) or low in ("report", "qa_report", "qc_report"):
        return artifacts_map.get("quality_report.json") or artifacts_map.get("quality_report.md")
    if ("qc" in low or "quality" in low) and ("table" in low or "data" in low or "flag" in low):
        return artifacts_map.get("cleaned_data_with_flags.csv") or artifacts_map.get("cleaned_data.csv")
    if "table" in low and "artifact" not in low and "contract" not in low:
        return artifacts_map.get("cleaned_data.csv")
    if "cleaned" in low or low in ("data", "table", "clean_data", "cleaned_table"):
        return artifacts_map.get("cleaned_data.csv")
    if "cleaning_log" in low or "run_log" in low:
        return artifacts_map.get("cleaning_log.txt")
    if "rule" in low:
        return artifacts_map.get("rules_applied.json")
    if "issue" in low or ("log" in low and "clean" not in low):
        return artifacts_map.get("issue_log.csv")
    if "dict" in low or "schema" in low or "mapping" in low:
        return artifacts_map.get("data_dictionary_resolved.json")
    if "provenance" in low or "source" in low:
        return artifacts_map.get("provenance.json")
    if "self" in low and "check" in low:
        return artifacts_map.get("self_check.json")
    if low in ("result_file", "result_path", "result_json", "output_result_file"):
        return "result.json"
    if "artifact" in low:
        return result.get("artifacts")
    if "uncertain" in low:
        return result.get("uncertainty")
    if "change" in low:
        return result.get("change_log")
    if "limit" in low:
        return result.get("uncertainty")
    if "self" in low and ("check" in low or "verif" in low):
        return result.get("self_check")
    if "report" in low:
        return artifacts_map.get("quality_report.json") or artifacts_map.get("quality_report.md")
    if "check" in low or "verification" in low:
        return result.get("self_check")
    if low in ("stats", "metrics", "quality_summary", "data_quality_summary", "counts"):
        return result.get("summary")
    if "row" in low and ("raw" in low or "input" in low):
        return (result.get("summary") or {}).get("raw_rows")
    if ("cleaned" in low or "final" in low or "retained" in low) and "row" in low and "count" in low:
        return (result.get("summary") or {}).get("rows_after_cleaning")
    if ("clean" in low or "final" in low) and low.endswith("rows"):
        return (result.get("summary") or {}).get("rows_after_cleaning")
    if "duplicate" in low and ("count" in low or "removed" in low or "total" in low):
        return (result.get("summary") or {}).get("rows_removed_as_duplicates")
    if ("missing" in low or "blank" in low) and ("count" in low or "total" in low):
        return ((result.get("summary") or {}).get("issue_type_counts") or {}).get("missing_token", 0) + ((result.get("summary") or {}).get("issue_type_counts") or {}).get("missing_empty", 0)
    if ("out" in low and "range" in low):
        return (result.get("summary") or {}).get("out_of_range_cells")
    if "convert" in low and ("count" in low or "total" in low):
        return (result.get("summary") or {}).get("converted_cells")
    if "issue" in low and ("summary" in low or "count" in low):
        return (result.get("summary") or {}).get("issue_type_counts")
    return None


def _write_contract_aliases(output_dir: Path, contract_files: dict[str, Any], artifacts_map: dict[str, str], canonical_paths: dict[str, Path]) -> dict[str, Any]:
    compliance = {"declared_files": {}, "requested_columns": {}, "notes": []}
    # map canonical artifacts by basename / role
    def choose_source(rel: str) -> Path | None:
        base = os.path.basename(rel).lower()
        if base in canonical_paths:
            return canonical_paths[base]
        if "flag" in base and base.endswith((".csv", ".tsv")):
            return canonical_paths.get("cleaned_data_with_flags.csv")
        if "clean" in base and base.endswith((".csv", ".tsv")):
            return canonical_paths.get("cleaned_data.csv")
        if "quality" in base or "report" in base or base in ("qa.json", "qa.md"):
            return canonical_paths.get("quality_report.json" if base.endswith(".json") else "quality_report.md")
        if "rule" in base:
            return canonical_paths.get("rules_applied.json")
        if "issue" in base or "log" in base:
            if base.endswith(".csv") or base.endswith(".tsv"):
                return canonical_paths.get("issue_log.csv")
            return canonical_paths.get("cleaning_log.txt") if "clean" in base else canonical_paths.get("issue_log.csv")
        if "duplicate" in base:
            return canonical_paths.get("duplicate_groups.csv")
        if "removed" in base:
            return canonical_paths.get("removed_rows.csv")
        if "excluded" in base:
            return canonical_paths.get("excluded_rows.csv")
        if "dict" in base or "schema" in base or "mapping" in base:
            return canonical_paths.get("data_dictionary_resolved.json")
        if "provenance" in base or "manifest" in base:
            return canonical_paths.get("provenance.json")
        if "self" in base and "check" in base:
            return canonical_paths.get("self_check.json")
        if base.endswith(".csv") or base.endswith(".tsv"):
            return canonical_paths.get("cleaned_data.csv")
        if base.endswith(".json"):
            return canonical_paths.get("result.json") or canonical_paths.get("quality_report.json")
        if base.endswith(".md"):
            return canonical_paths.get("quality_report.md")
        if base.endswith(".txt"):
            return canonical_paths.get("cleaning_log.txt")
        return None

    def _read_table(path: Path) -> tuple[list[str], list[list[str]]]:
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        if not rows:
            return [], []
        return rows[0], rows[1:]

    def _write_table(path: Path, header: list[str], rows: list[list[str]], delim: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=delim, lineterminator="\n")
            w.writerow(header)
            w.writerows(rows)

    def _augment_cleaned(target: Path, req_cols: list[Any], delim: str, use_flags_base: bool = False) -> dict[str, Any]:
        flags_src = canonical_paths.get("cleaned_data_with_flags.csv")
        clean_src = canonical_paths.get("cleaned_data.csv")
        base_src = flags_src if use_flags_base and flags_src and flags_src.exists() else clean_src
        if not base_src or not base_src.exists():
            base_src = flags_src if flags_src and flags_src.exists() else clean_src
        if not base_src or not base_src.exists():
            return {"status": "source_missing", "required": req_cols, "missing": req_cols}
        hdr, rows = _read_table(base_src)
        fhdr, frows = _read_table(flags_src) if flags_src and flags_src.exists() else (hdr, rows)
        req = list(dict.fromkeys(str(c) for c in req_cols))
        missing = [c for c in req if c not in hdr]
        if not missing:
            if target.resolve() != base_src.resolve():
                if delim == "," and target.name.lower().endswith(".csv"):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(base_src, target)
                else:
                    _write_table(target, hdr, rows, delim)
            return {"status": "ok", "required": req, "missing": [], "added_columns": []}
        alias_map = {
            "rowid": "__row_id__", "recordid": "__row_id__", "id": "__row_id__",
            "sourcefile": "__source_file__", "sourcerow": "__source_row__", "tableid": "__table_id__",
            "flags": "__flags__", "flag": "__flags__", "qcflags": "__flags__", "qualityflags": "__flags__", "issueflags": "__flags__",
            "rowstatus": "__row_status__", "qcstatus": "__row_status__", "status": "__row_status__", "rowqcstatus": "__row_status__",
            "cellflags": "__cell_flags__",
        }
        issue_counts: dict[str, int] = {}
        issue_path = canonical_paths.get("issue_log.csv")
        if issue_path and issue_path.exists():
            try:
                ih, irows = _read_table(issue_path)
                if "row_id" in ih:
                    ri = ih.index("row_id")
                    for rr in irows:
                        rid = rr[ri] if ri < len(rr) else ""
                        issue_counts[rid] = issue_counts.get(rid, 0) + 1
            except Exception:
                pass
        # dictionary aliases and raw-header mapping for contract column names that differ from canonical names
        canonical_alias: dict[str, str] = {}
        try:
            dpath = canonical_paths.get("data_dictionary_resolved.json")
            if dpath and dpath.exists():
                dobj = json.loads(dpath.read_text(encoding="utf-8"))
                for f in dobj.get("fields", []):
                    fn = f.get("name")
                    if fn in hdr:
                        for a in [fn] + list(f.get("aliases", []) or []):
                            if isinstance(a, str) and a:
                                canonical_alias.setdefault(norm_key(a), fn)
            mpath = canonical_paths.get("column_mapping.csv")
            if mpath and mpath.exists():
                mh, mrows = _read_table(mpath)
                mi = {h: i for i, h in enumerate(mh)}
                if "raw_header" in mi and "canonical" in mi:
                    for mr in mrows:
                        raw_h = mr[mi["raw_header"]] if mi["raw_header"] < len(mr) else ""
                        can_h = mr[mi["canonical"]] if mi["canonical"] < len(mr) else ""
                        if can_h in hdr and raw_h:
                            canonical_alias.setdefault(norm_key(raw_h), can_h)
        except Exception:
            pass
        out_hdr = list(hdr)
        extra_specs = []
        for c in missing:
            nk = norm_key(c)
            mapped = alias_map.get(nk)
            if mapped and mapped in fhdr:
                extra_specs.append((c, mapped, "alias"))
            elif canonical_alias.get(nk) in hdr:
                extra_specs.append((c, canonical_alias[nk], "canonical"))
            elif nk in ("issuecount", "issuescount", "nissues", "issue_count", "issuecountperrow"):
                extra_specs.append((c, None, "issue_count"))
            else:
                extra_specs.append((c, None, "blank"))
            out_hdr.append(c)
        fidx = {h: i for i, h in enumerate(fhdr)}
        rid_idx = fidx.get("__row_id__")
        out_rows = []
        for idx, r in enumerate(rows):
            fr = frows[idx] if idx < len(frows) else r
            rr = list(r) + [""] * max(0, len(hdr) - len(r))
            rid = fr[rid_idx] if rid_idx is not None and rid_idx < len(fr) else ""
            for c, mapped, kind in extra_specs:
                if kind == "alias":
                    mi = fidx.get(mapped)
                    rr.append(fr[mi] if mi is not None and mi < len(fr) else "")
                elif kind == "canonical":
                    mi = hdr.index(mapped) if mapped in hdr else None
                    rr.append(rr[mi] if mi is not None and mi < len(rr) else "")
                elif kind == "issue_count":
                    rr.append(str(issue_counts.get(rid, 0)))
                else:
                    rr.append("")
            out_rows.append(rr)
        _write_table(target, out_hdr, out_rows, delim)
        return {"status": "ok_augmented", "required": req, "missing": missing,
                "added_columns": [c for c, _m, _k in extra_specs]}

    for rel, spec in contract_files.items():
        if not isinstance(spec, dict):
            continue
        try:
            target = _safe_output_path(output_dir, rel)
        except Exception as e:
            compliance["notes"].append(f"skipped unsafe contract file path {rel}: {e}")
            continue
        base = os.path.basename(rel).lower()
        # result.json: merged later; skip copy now
        if base == "result.json":
            compliance["declared_files"][rel] = {"status": "provided_by_result_json", "path": "result.json"}
            continue
        # clean-table CSV/TSV outputs get column-aware generation so required audit columns can be added
        req_cols = spec.get("required_columns") or spec.get("required_fields") or []
        if base.endswith((".csv", ".tsv")) and ("clean" in base or "table" in base or "flag" in base or not req_cols):
            is_clean_target = ("clean" in base or "table" in base or "data" in base or base in ("dataset.csv", "dataset.tsv", "table.csv", "table.tsv"))
            if is_clean_target:
                delim = "\t" if base.endswith(".tsv") else ","
                try:
                    if req_cols:
                        info = _augment_cleaned(target, list(req_cols), delim, use_flags_base=("flag" in base))
                        compliance["requested_columns"][rel] = info
                        compliance["declared_files"][rel] = {"status": info.get("status", "written"), "path": rel}
                    else:
                        src = canonical_paths.get("cleaned_data_with_flags.csv" if "flag" in base else "cleaned_data.csv")
                        if src and src.exists():
                            h, r = _read_table(src)
                            if delim == "," and target.name.lower().endswith(".csv") and src.resolve() != target.resolve():
                                target.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copyfile(src, target)
                            else:
                                _write_table(target, h, r, delim)
                            compliance["declared_files"][rel] = {"status": "written_from_" + src.name, "path": rel}
                        else:
                            compliance["declared_files"][rel] = {"status": "not_available", "path": rel}
                    continue
                except Exception as e:
                    compliance["notes"].append(f"failed to write clean table {rel}: {e}")
        src = choose_source(rel)
        if src and src.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.suffix.lower() in (".tsv",) and src.suffix.lower() in (".csv",):
                h, r = _read_table(src)
                _write_table(target, h, r, "\t")
            elif src.resolve() != target.resolve():
                shutil.copyfile(src, target)
            compliance["declared_files"][rel] = {"status": "written_from_" + src.name, "path": rel}
        else:
            # generate a small text/json artifact stating unavailable; do not fabricate data
            if base.endswith(".csv"):
                write_csv(target, [], header=[])
                compliance["declared_files"][rel] = {"status": "empty_placeholder_no_matching_artifact", "path": rel}
                compliance["notes"].append(f"contract file {rel} had no matching canonical artifact; wrote empty CSV placeholder")
            elif base.endswith(".json"):
                write_json(target, {"status": "not_available", "reason": "no matching artifact for requested contract file", "requested": rel})
                compliance["declared_files"][rel] = {"status": "not_available_marker", "path": rel}
                compliance["notes"].append(f"contract file {rel} had no matching canonical artifact; wrote explicit not_available marker")
            else:
                write_text(target, f"Requested artifact {rel} was not available from this case.\n")
                compliance["declared_files"][rel] = {"status": "not_available_marker", "path": rel}
        # requested columns for other CSV-like files
        if req_cols and base.endswith((".csv", ".tsv")) and src and src.name in ("cleaned_data.csv", "cleaned_data_with_flags.csv"):
            try:
                delim = "\t" if base.endswith(".tsv") else ","
                with open(target, encoding="utf-8", newline="") as f:
                    cols = next(csv.reader(f, delimiter=delim), [])
                missing = [c for c in req_cols if c not in cols]
                compliance["requested_columns"][rel] = {"required": req_cols, "missing": missing, "status": "ok" if not missing else "missing_columns"}
            except Exception as e:
                compliance["requested_columns"][rel] = {"required": req_cols, "error": str(e)}
    return compliance

def run_cleaning(input_dir: str, output_dir: str, work_dir: str) -> dict[str, Any]:
    t0 = time.time()
    out = Path(output_dir)
    work = Path(work_dir)
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    log_lines: list[str] = []

    def log(msg: str):
        log_lines.append(msg)
        print(msg, flush=True)

    config = build_configuration(input_dir)
    case_id = config["case_id"]
    log(f"[1/8] input={input_dir} case_id={case_id} files={len(config['files'])}")
    log(f"       dictionary fields={len(config['fields'])} rules_unmatched={len(config['unmatched_rules'])}")
    if config.get("errors"):
        for err in config["errors"]:
            log(f"       CONFIG_ERROR: {err}")
    if config.get("notes"):
        for n in config["notes"]:
            log(f"       CONFIG_NOTE: {n}")

    # Load and build tables
    raw_tables, load_notes = load_raw_tables(config)
    log(f"[2/8] raw table matrices={len(raw_tables)} load_notes={len(load_notes)}")
    tables, fields, build_notes = build_tables_from_raw(raw_tables, config["fields"])
    log(f"       parsed tables={len(tables)} rows={sum(len(t['rows']) for t in tables)} columns={[c for t in tables for c in t['columns']]}")
    if not tables:
        raise RuntimeError("no tabular data could be parsed from input; see load_notes in result.json")

    # clean each table
    cleaned_tables = []
    all_issues: list[dict[str, Any]] = []
    all_rows_all: list[dict[str, Any]] = []
    all_row_issues = []
    for t in tables:
        ct = clean_table(t, fields, config["directives"], {"decimal_comma": None})
        cleaned_tables.append(ct)
        all_issues.extend(ct["issues"])
        all_rows_all.extend(ct["rows"])
        log(f"[3/8] cleaned table {t['table_id']} source={t['source']} rows={len(ct['rows'])} long_mode={bool(ct['long_mode'])} unresolved_metric_values={len(ct['unmatched_metrics'])}")

    # Combine cleaned tables when schemas align; otherwise retain every table in a union view + per-table artifacts
    columns_by_table = [t["columns"] for t in cleaned_tables]
    same_schema = False
    per_table_mode = False
    per_table_dedupe: list[dict[str, Any]] = []
    if len(cleaned_tables) == 1:
        final_columns = list(cleaned_tables[0]["columns"])
        combined_rows = list(cleaned_tables[0]["rows"])
        combined_issues = list(all_issues)
        combined_tables = tables
        same_schema = True
    else:
        # if every table has same column list (order may vary), combine
        first_set = set(columns_by_table[0])
        if all(set(c) == first_set for c in columns_by_table):
            same_schema = True
            final_columns = list(cleaned_tables[0]["columns"])
            combined_rows = []
            combined_issues = []
            for ct in cleaned_tables:
                combined_rows.extend(ct["rows"])
                combined_issues.extend(ct["issues"])
            combined_tables = tables
        else:
            # Different schemas: keep all tables. cleaned_data.csv is a union-column view with every table's rows;
            # per-table cleaned files are written alongside, and dedupe is performed within each table.
            per_table_mode = True
            final_columns = []
            for ct in cleaned_tables:
                for c in ct["columns"]:
                    if c not in final_columns:
                        final_columns.append(c)
            combined_rows = []
            combined_issues = list(all_issues)
            combined_tables = tables
            log(f"       multiple schemas found ({len(cleaned_tables)} tables); cleaned_data.csv will use a union of {len(final_columns)} columns and per-table cleaned outputs")

    # renumber combined row ids/order for dedupe if combined
    if not per_table_mode:
        for i, r in enumerate(combined_rows):
            r.setdefault("_order", i)
            if "row_id" not in r:
                r["row_id"] = f"R{i+1:05d}"

    # key fields and long-mode metric key
    key_fields = determine_key_fields(fields, final_columns, config["directives"])
    long_modes = [ct.get("long_mode") for ct in cleaned_tables if ct.get("long_mode")]
    if long_modes and not any(f.get("primary_key") for f in fields):
        explicit_key = any(k in config["directives"] for k in ("primary_key", "primary_keys", "key", "keys", "id_columns", "unique_key"))
        if not explicit_key:
            metric_col = long_modes[0].get("metric_col")
            if metric_col and metric_col in final_columns and metric_col not in key_fields:
                key_fields.append(metric_col)
    # dedupe
    if per_table_mode:
        removed = []
        excluded = []
        duplicate_groups = []
        combined_rows = []
        combined_issues = list(all_issues)
        key_fields_all = []
        dd_policy = "most_complete"
        for ct in cleaned_tables:
            tcols = ct["columns"]
            mk = [k for k in determine_key_fields(fields, tcols, config["directives"]) if k in tcols]
            lm = ct.get("long_mode")
            if lm and lm.get("metric_col") in tcols and lm["metric_col"] not in mk and not any(f.get("primary_key") for f in fields):
                explicit_key = any(k in config["directives"] for k in ("primary_key", "primary_keys", "key", "keys", "id_columns", "unique_key"))
                if not explicit_key:
                    mk.append(lm["metric_col"])
            tdd = dedupe_rows(ct["rows"], mk, fields, config["directives"], group_prefix=f"{ct['table']['table_id']}_DUP")
            per_table_dedupe.append({"table": ct["table"], "table_id": ct["table"]["table_id"], "columns": tcols,
                                     "rows": tdd["rows"], "removed": tdd["removed_rows"], "excluded": tdd["excluded_rows"],
                                     "duplicate_groups": tdd["duplicate_groups"], "key_fields": mk, "policy": tdd["policy"]})
            combined_rows.extend(tdd["rows"])
            removed.extend(tdd["removed_rows"])
            excluded.extend(tdd["excluded_rows"])
            duplicate_groups.extend(tdd["duplicate_groups"])
            key_fields_all.extend(mk)
            dd_policy = tdd["policy"]
            for rem in tdd["removed_rows"]:
                combined_issues.append({
                    "row_id": rem["row_id"], "source_file": rem.get("source_file"), "source_row": rem.get("source_row"),
                    "column": "__row__", "metric": "", "raw_value": "", "issue_type": "duplicate_removed",
                    "action": "removed_duplicate", "detail": rem.get("reason", ""), "rule_source": "duplicate_policy",
                })
            for ex in tdd["excluded_rows"]:
                combined_issues.append({
                    "row_id": ex["row_id"], "source_file": ex.get("source_file"), "source_row": ex.get("source_row"),
                    "column": "__row__", "metric": "", "raw_value": "", "issue_type": "row_excluded_out_of_range",
                    "action": "excluded_row", "detail": "explicit out-of-range rule required row exclusion", "rule_source": "qc_rule",
                })
        key_fields = list(dict.fromkeys(key_fields_all))
        rows_final = combined_rows
        for i, r in enumerate(rows_final):
            r["_order"] = i
        dd = {"policy": dd_policy, "duplicate_groups": duplicate_groups, "removed_rows": removed, "excluded_rows": excluded, "skipped_missing_key": 0}
        log(f"[4/8] dedupe per-table keys={[x['key_fields'] for x in per_table_dedupe]} policy={dd_policy} rows_before={sum(len(x['rows'])+len(x['removed'])+len(x['excluded']) for x in per_table_dedupe)} removed={len(removed)} excluded={len(excluded)} final={len(rows_final)} groups={len(duplicate_groups)}")
    else:
        dd = dedupe_rows(combined_rows, key_fields, fields, config["directives"])
        rows_final = dd["rows"]
        removed = dd["removed_rows"]
        excluded = dd["excluded_rows"]
        duplicate_groups = dd["duplicate_groups"]
        log(f"[4/8] dedupe key={key_fields} policy={dd['policy']} rows_before={len(combined_rows)} removed={len(removed)} excluded={len(excluded)} final={len(rows_final)} groups={len(duplicate_groups)}")
    # add duplicate/exclusion summary issue records (not per-table mode, already appended there)
    if not per_table_mode:
        for rem in removed:
            combined_issues.append({
                "row_id": rem["row_id"], "source_file": rem.get("source_file"), "source_row": rem.get("source_row"),
                "column": "__row__", "metric": "", "raw_value": "", "issue_type": "duplicate_removed",
                "action": "removed_duplicate", "detail": rem.get("reason", ""), "rule_source": "duplicate_policy",
            })
        for ex in excluded:
            combined_issues.append({
                "row_id": ex["row_id"], "source_file": ex.get("source_file"), "source_row": ex.get("source_row"),
                "column": "__row__", "metric": "", "raw_value": "", "issue_type": "row_excluded_out_of_range",
                "action": "excluded_row", "detail": "explicit out-of-range rule required row exclusion", "rule_source": "qc_rule",
            })

    # stats
    stats = build_quality_stats(all_rows_all, rows_final, removed, excluded, combined_issues, final_columns, fields, combined_tables, duplicate_groups)
    metric_summary = build_metric_stats(all_rows_all, rows_final, cleaned_tables, fields)
    log(f"[5/8] stats raw={stats['summary']['raw_rows']} final={stats['summary']['rows_after_cleaning']} issues={stats['summary']['issues_total']}")

    # ----- write canonical artifacts -----
    canonical: dict[str, Path] = {}
    # column mapping
    colmap_rows = []
    for t in tables:
        for m in t.get("column_map", []):
            colmap_rows.append({
                "source_file": t.get("source"), "table_id": t.get("table_id"), **m,
            })
    canonical["column_mapping.csv"] = out / "column_mapping.csv"
    write_csv(canonical["column_mapping.csv"], colmap_rows, ["source_file", "table_id", "index", "raw_header", "canonical", "matched_dictionary", "dictionary_field", "header_unit"])

    # raw snapshot (all rows before dedupe)
    raw_rows_out = []
    union_cols = list(final_columns)
    for r in all_rows_all:
        d = {c: r.get("raw", {}).get(c, "") for c in union_cols}
        d.update({
            "__row_id__": r.get("row_id", ""), "__source_file__": r.get("source_file", ""),
            "__source_row__": r.get("source_row", ""), "__table_id__": r.get("table_id", ""),
            "__row_status_before_dedupe__": "",
        })
        raw_rows_out.append(d)
    canonical["raw_snapshot.csv"] = out / "raw_snapshot.csv"
    write_csv(canonical["raw_snapshot.csv"], raw_rows_out, union_cols + ["__row_id__", "__source_file__", "__source_row__", "__table_id__", "__row_status_before_dedupe__"])

    # cleaned data
    canonical["cleaned_data.csv"] = out / "cleaned_data.csv"
    _write_cleaned_csv(canonical["cleaned_data.csv"], rows_final, final_columns, extra_cols=False)
    canonical["cleaned_data_with_flags.csv"] = out / "cleaned_data_with_flags.csv"
    _write_cleaned_csv(canonical["cleaned_data_with_flags.csv"], rows_final, final_columns, extra_cols=True)
    if per_table_mode:
        for ptd in per_table_dedupe:
            tid = ptd["table_id"]
            cp = out / f"cleaned_{tid}.csv"
            _write_cleaned_csv(cp, ptd["rows"], ptd["columns"], extra_cols=False)
            canonical[cp.name] = cp
            cfp = out / f"cleaned_{tid}_with_flags.csv"
            _write_cleaned_csv(cfp, ptd["rows"], ptd["columns"], extra_cols=True)
            canonical[cfp.name] = cfp

    # issue log
    canonical["issue_log.csv"] = out / "issue_log.csv"
    write_csv(canonical["issue_log.csv"], _issue_rows(combined_issues), ["row_id", "source_file", "source_row", "column", "metric", "raw_value", "issue_type", "action", "detail", "rule_source"])

    # duplicates / removed / excluded
    dup_out = []
    for g in duplicate_groups:
        dup_out.append({
            "group_id": g["group_id"], "status": g["status"], "key_fields": "|".join(g.get("key_fields", [])) if isinstance(g.get("key_fields"), list) else str(g.get("key_fields", "")),
            "key": json.dumps(g.get("key", {}), ensure_ascii=False, default=json_default),
            "row_ids": "|".join(g.get("row_ids", [])), "kept_row_id": g.get("kept_row_id") or "",
            "reason": g.get("reason", ""), "conflicting_columns": "|".join(g.get("conflicting_columns", [])),
            "exact_raw": g.get("exact_raw", ""),
        })
    canonical["duplicate_groups.csv"] = out / "duplicate_groups.csv"
    write_csv(canonical["duplicate_groups.csv"], dup_out, ["group_id", "status", "key_fields", "key", "row_ids", "kept_row_id", "reason", "conflicting_columns", "exact_raw"])
    canonical["removed_rows.csv"] = out / "removed_rows.csv"
    write_csv(canonical["removed_rows.csv"], removed, ["row_id", "source_file", "source_row", "duplicate_group", "kept_row_id", "key", "reason", "raw_row", "cleaned_row"])
    canonical["excluded_rows.csv"] = out / "excluded_rows.csv"
    write_csv(canonical["excluded_rows.csv"], [
        {"row_id": r["row_id"], "source_file": r.get("source_file"), "source_row": r.get("source_row"),
         "row_status": r.get("row_status"), "flags": "|".join(r.get("row_flags", [])),
         "cleaned_row": json.dumps(r.get("cleaned", {}), ensure_ascii=False, default=json_default)}
        for r in excluded
    ], ["row_id", "source_file", "source_row", "row_status", "flags", "cleaned_row"])

    # data dictionary resolved
    dict_out = {
        "fields": fields,
        "unmatched_rules": config["unmatched_rules"],
        "sources": [
            {"file": x.get("file", {}).get("rel"), "encoding": x.get("info", {}).get("encoding")} for x in config.get("dictionary_raw", [])
        ] + [{"origin": e.get("origin")} for e in config.get("embedded_dict", [])],
        "notes": config.get("notes", []),
    }
    canonical["data_dictionary_resolved.json"] = out / "data_dictionary_resolved.json"
    write_json(canonical["data_dictionary_resolved.json"], dict_out)

    # rules applied
    rules_applied = {
        "directives": {k: v for k, v in config["directives"].items() if k not in ("_text", "workorder_objects")},
        "text_directives_excerpt": config["directives"].get("_text", "")[:12000],
        "field_rules": [{"field": f["name"], "rules": f.get("rules", []), "hard_min": f.get("hard_min"), "hard_max": f.get("hard_max"), "min": f.get("min"), "max": f.get("max"), "target_unit": f.get("target_unit"), "source_unit": f.get("source_unit"), "lod": f.get("lod"), "loq": f.get("loq")} for f in fields if f.get("rules") or any(f.get(x) is not None for x in ("min", "max", "hard_min", "hard_max", "lod", "loq"))],
        "duplicate_policy_used": {"key_fields": key_fields, "keep_policy": dd["policy"]},
        "no_imputation": True,
    }
    canonical["rules_applied.json"] = out / "rules_applied.json"
    write_json(canonical["rules_applied.json"], rules_applied)

    # uncertainty list
    uncertainties: list[dict[str, Any]] = []
    for err in config.get("errors", []):
        uncertainties.append({"type": "configuration_error", "detail": err})
    for n in config.get("notes", []):
        uncertainties.append({"type": "configuration_note", "detail": n})
    for ln in load_notes:
        uncertainties.append({"type": "table_load_note", "detail": json.dumps(ln, ensure_ascii=False)})
    for bn in build_notes:
        uncertainties.append({"type": "table_build_note", "detail": json.dumps(bn, ensure_ascii=False)})
    if not config["fields"]:
        uncertainties.append({"type": "missing_dictionary", "detail": "no data dictionary fields were found; columns were cleaned with inferred generic rules"})
    if not config["rules_raw"] and not config["embedded_rules"]:
        uncertainties.append({"type": "missing_metric_rules", "detail": "no per-metric QC/unit rules file was found; only dictionary/workorder rules were available"})
    for um in config.get("unmatched_rules", []):
        uncertainties.append({"type": "unmatched_metric_rule", "detail": f"rule metric {um.get('metric')!r} did not match any dictionary field; kept in rules_applied.json for audit"})
    for t in tables:
        if t.get("unmapped_columns"):
            uncertainties.append({"type": "unmapped_columns", "detail": f"{t['table_id']}: columns without dictionary mapping: {', '.join(t['unmapped_columns'])}"})
        if t.get("preamble"):
            uncertainties.append({"type": "preamble_text_ignored", "detail": f"{t['table_id']}: preamble rows preserved in metadata: {t['preamble'][:3]}"})
        if t.get("notes"):
            pass
    for ct in cleaned_tables:
        for um in ct.get("unmatched_metrics", []):
            uncertainties.append({"type": "unknown_metric_in_long_table", "detail": f"metric value {um.get('metric')!r} appears {um.get('count')} times but has no dictionary rule; base value-column rules used"})
    # duplicate conflicts
    for g in duplicate_groups:
        if g.get("conflicting_columns"):
            uncertainties.append({"type": "duplicate_conflicting_values", "detail": f"{g['group_id']}: conflicting columns {', '.join(g['conflicting_columns'])}; kept {g.get('kept_row_id')} by policy {dd['policy']}"})
        if g.get("status") != "merged":
            uncertainties.append({"type": "near_duplicate_not_merged", "detail": f"{g['group_id']}: {g.get('reason')}"})
    # unit conversion ambiguities
    for iss in combined_issues:
        if iss.get("issue_type") in ("unit_unconverted", "source_unit_missing", "ambiguous_decimal_separator", "unit_conversion_assumption", "date_ambiguity"):
            uncertainties.append({"type": iss["issue_type"], "detail": f"row {iss.get('row_id')} col {iss.get('column')}: {iss.get('detail')}"})
    # dedupe uncertainties count compressed
    if dd.get("skipped_missing_key"):
        uncertainties.append({"type": "missing_primary_key", "detail": f"{dd['skipped_missing_key']} rows had no usable key value; exact full-row duplicate check applied to them"})
    # ensure unique-ish details
    seen_u = set()
    unc_unique = []
    for u in uncertainties:
        k = (u.get("type"), u.get("detail"))
        if k not in seen_u:
            seen_u.add(k)
            unc_unique.append(u)
    uncertainties = unc_unique

    # write quality report json/md
    qr = {
        "case_id": case_id, "title": config.get("title"),
        "summary": stats["summary"], "fields": stats["fields"],
        "duplicate_groups": duplicate_groups,
        "key_fields": key_fields,
        "duplicate_policy": dd["policy"],
        "uncertainty": uncertainties,
        "method_notes": [
            "No imputation of missing or invalid source values.",
            "Descriptive statistics are computed on retained valid values only and are not used to infer population parameters.",
            "All report numbers are computed from the same retained rows written to cleaned_data.csv; self_check recomputes from disk.",
        ],
        "field_rule_sources": [
            {"field": f["name"], "origin": f.get("_origin", ""), "rule_count": len(f.get("rules", []))} for f in fields
        ],
        "metric_summary": metric_summary,
    }
    canonical["quality_report.json"] = out / "quality_report.json"
    write_json(canonical["quality_report.json"], qr)
    canonical["quality_report.md"] = out / "quality_report.md"
    _write_quality_report_md(canonical["quality_report.md"], case_id, stats, duplicate_groups, combined_issues, uncertainties)

    # cleaning log
    for ct in cleaned_tables:
        log(f"       {ct['table']['table_id']}: columns={ct['columns']} long_mode={ct['long_mode']}")
    log("[6/8] wrote cleaned_data.csv, quality_report.*, issue_log.csv, rules/dictionary artifacts")
    canonical["cleaning_log.txt"] = out / "cleaning_log.txt"
    write_text(canonical["cleaning_log.txt"], "\n".join(log_lines) + "\n")

    # provenance (artifact hashes computed after all canonical writes except provenance/selfcheck/result)
    input_sources = []
    for f in config["files"]:
        entry = {"rel": f["rel"], "role": f["role"], "size": f.get("size"), "sha256": f.get("sha256")}
        # add per-file detected encoding for text-ish files that were read
        if f["role"] in ("case", "task", "dictionary", "rules", "workorder", "data", "structured", "text"):
            try:
                relpath = Path(config["input_dir"]) / f["rel"]
                if relpath.exists() and f.get("ext") in (".csv", ".tsv", ".md", ".json", ".yaml", ".yml", ".txt"):
                    from sdc_utils import decode_bytes
                    dec = decode_bytes(relpath.read_bytes()[:2_000_000])
                    entry["detected_encoding"] = dec["encoding"]
                    entry["decoding_notes"] = dec.get("notes", [])
            except Exception:
                pass
        input_sources.append(entry)

    artifacts_list = []
    for name, p in canonical.items():
        try:
            artifacts_list.append({
                "path": p.name, "type": p.suffix.lstrip("."), "description": DEFAULT_OUTPUT_FILES.get(p.name, ""),
                "bytes": p.stat().st_size, "sha256": sha256_file(p),
                "rows": (len(rows_final) if p.name == "cleaned_data.csv" else None),
            })
        except Exception:
            pass
    provenance = {
        "skill_version": VERSION,
        "case_id": case_id, "input_dir": str(Path(input_dir).resolve()),
        "output_dir": str(out.resolve()), "work_dir": str(work.resolve()),
        "python": sys.version, "platform": platform.platform(),
        "command": " ".join(sys.argv),
        "generated_at_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "sources": input_sources,
        "input_manifest": config["inventory"],
        "artifacts": artifacts_list,
        "rules_sources": [{"origin": x.get("origin") or x.get("file", {}).get("rel")} for x in config.get("rules_raw", [])] + [{"origin": e.get("origin")} for e in config.get("embedded_rules", [])],
        "dictionary_sources": [{"origin": x.get("file", {}).get("rel")} for x in config.get("dictionary_raw", [])] + [{"origin": e.get("origin")} for e in config.get("embedded_dict", [])],
        "workorder_sources": [{"origin": x.get("file", {}).get("rel")} for x in config.get("workorder_raw", [])] + [{"origin": e.get("origin")} for e in config.get("embedded_work", [])],
        "no_imputation_policy": True,
        "notes": ["All numeric conversions use Decimal; no population statistics are inferred and missing/invalid values are not imputed."],
    }
    canonical["provenance.json"] = out / "provenance.json"
    write_json(canonical["provenance.json"], provenance)

    # result.json assembly (before contract aliases/self-check? build after self-check so checks included)
    artifacts_map = {p.name: p.name for p in canonical.values()}
    contract = config["contract"]
    contract_raws = contract.get("raw") or []
    required_top_fields, contract_file_map = _collect_contract_aliases(contract_raws)
    for rf in contract.get("required_fields", []):
        if isinstance(rf, str) and rf not in required_top_fields:
            required_top_fields.append(rf)

    result: dict[str, Any] = {
        "case_id": case_id,
        "title": config.get("title"),
        "status": "success",
        "summary": stats["summary"],
        "output_contract": {
            "raw": contract_raws,
            "normalized": {
                "files": {k: {kk: vv for kk, vv in v.items() if kk != "declared"} for k, v in contract.get("files", {}).items()},
                "required_fields": contract.get("required_fields", []),
                "required_columns": contract.get("required_columns", []),
                "mentioned_files": contract.get("mentioned_files", []),
            },
            "compliance": {},
        },
        "artifacts": artifacts_list,
        "data_quality": {
            "summary": stats["summary"],
            "quality_report_path": "quality_report.json",
            "issue_log_path": "issue_log.csv",
            "fields": stats["fields"],
            "metric_summary": metric_summary,
        },
        "cleaning_rules": rules_applied,
        "issues": combined_issues[:20000],
        "uncertainty": uncertainties,
        "sources": input_sources,
        "change_log": [
            {"step": "ingest", "detail": f"read {len(config['files'])} input files; parsed {len(tables)} table(s), {sum(len(t['rows']) for t in tables)} data rows"},
            {"step": "dictionary_rules", "detail": f"{len(fields)} field definitions; {len(config['unmatched_rules'])} unmatched rule(s); {len(config['directives'])} directive keys"},
            {"step": "unit_qc", "detail": f"{stats['summary']['converted_cells']} unit-converted cells; {stats['summary']['out_of_range_cells']} out-of-range cell flag(s); no imputation applied"},
            {"step": "dedupe", "detail": f"key fields={key_fields}; policy={dd['policy']}; removed {len(removed)} duplicate row(s); excluded {len(excluded)} row(s) by rule"},
            {"step": "report", "detail": "all quality numbers generated from same in-memory and on-disk cleaned data; see self_check.json"},
        ],
        "self_check": {},
        "provenance": "provenance.json",
    }
    # contract top-level fields
    for fname in required_top_fields:
        if fname in result:
            continue
        val = _artifact_value_for(fname, artifacts_map, result)
        result[fname] = val
        if val is None:
            result.setdefault("contract_unresolved_fields", []).append(fname)
    # alias names commonly expected by contracts
    aliases = {
        "cleaned_data": "cleaned_data.csv", "cleaned_table": "cleaned_data.csv", "clean_data": "cleaned_data.csv",
        "quality_report": "quality_report.json", "qa_report": "quality_report.json",
        "issue_log": "issue_log.csv", "rules_applied": "rules_applied.json", "data_dictionary": "data_dictionary_resolved.json",
    }
    for k, v in aliases.items():
        if k in required_top_fields and k not in result:
            result[k] = v
    # common contract-friendly aliases (extra fields are additive; original contract stays under output_contract)
    try:
        _sum = stats["summary"]
        common_aliases = {
            "cleaned_data_file": "cleaned_data.csv", "cleaned_data_path": "cleaned_data.csv",
            "cleaned_table_file": "cleaned_data.csv", "cleaned_table_path": "cleaned_data.csv",
            "cleaned_csv": "cleaned_data.csv", "cleaned_table": "cleaned_data.csv",
            "quality_report_file": "quality_report.json", "quality_report_path": "quality_report.json",
            "quality_report_json": "quality_report.json",
            "issue_log_file": "issue_log.csv", "issue_log_path": "issue_log.csv",
            "rule_log": "rules_applied.json", "rules_log": "rules_applied.json",
            "rules_applied_path": "rules_applied.json",
            "data_dictionary_path": "data_dictionary_resolved.json",
            "dictionary_path": "data_dictionary_resolved.json",
            "provenance_path": "provenance.json",
            "cleaning_log_path": "cleaning_log.txt",
            "self_check_file": "self_check.json",
            "raw_rows": _sum.get("raw_rows"), "cleaned_rows": _sum.get("rows_after_cleaning"),
            "rows_after_cleaning": _sum.get("rows_after_cleaning"),
            "removed_duplicates": _sum.get("rows_removed_as_duplicates"),
            "duplicate_rows_removed": _sum.get("rows_removed_as_duplicates"),
            "duplicate_groups_count": _sum.get("duplicate_groups"),
            "issues_total": _sum.get("issues_total"),
            "missing_cells_final": _sum.get("missing_cell_count_final"),
            "out_of_range_cells": _sum.get("out_of_range_cells"),
            "converted_cells": _sum.get("converted_cells"),
            "self_check_passed": _sum.get("self_check_passed"),
            "qc_summary": _sum,
            "quality_summary": _sum,
            "stats": _sum,
        }
        for k, v in common_aliases.items():
            result.setdefault(k, v)
        # if contract explicitly asks for cleaned records, include actual cleaned rows (not fabricated)
        for rk in ("cleaned_records", "cleaned_rows_data", "records", "cleaned_data_records"):
            if rk in required_top_fields:
                result[rk] = [{c: r["cleaned"].get(c, "") for c in final_columns} for r in rows_final]
    except Exception:
        pass

    # write contract-requested alias files before final result? result.json itself handled after
    canonical["result.json"] = out / "result.json"
    canonical_paths = {p.name: p for p in canonical.values()}
    # provisional result.json so contract-requested arbitrary JSON outputs can copy real content
    write_json(out / "result.json", result)
    effective_contract_files = dict(contract.get("files", {}))
    global_req_cols = contract.get("required_columns") or []
    if global_req_cols:
        # apply global required columns to cleaned_data.csv unless a specific cleaned-table entry already carries columns
        clean_rel = None
        for rel, spec in effective_contract_files.items():
            if isinstance(spec, dict) and os.path.basename(rel).lower() in ("cleaned_data.csv", "cleaned_data.tsv"):
                clean_rel = rel
                break
        if clean_rel is None:
            effective_contract_files["cleaned_data.csv"] = {"declared": True, "required_columns": list(global_req_cols)}
        else:
            sp = dict(effective_contract_files[clean_rel] or {})
            if not (sp.get("required_columns") or sp.get("required_fields")):
                sp["required_columns"] = list(global_req_cols)
                effective_contract_files[clean_rel] = sp
    compliance = _write_contract_aliases(out, effective_contract_files, artifacts_map, canonical_paths)
    result["output_contract"]["compliance"] = compliance
    # if contract asked custom cleaned columns, note missing; maybe augment cleaned copy? record only here.

    # Self-check recompute from written cleaned_data.csv
    checks = []
    def add_check(name: str, passed: bool, detail: str):
        checks.append({"check": name, "passed": bool(passed), "detail": detail})
    try:
        with open(canonical["cleaned_data.csv"], encoding="utf-8", newline="") as f:
            rd = list(csv.reader(f))
        disk_header = rd[0] if rd else []
        disk_rows = rd[1:] if rd else []
        add_check("cleaned_file_row_count_matches_report", len(disk_rows) == stats["summary"]["rows_after_cleaning"], f"disk={len(disk_rows)} report={stats['summary']['rows_after_cleaning']}")
        expected_header = list(final_columns)
        for _rel, _info in (compliance.get("requested_columns") or {}).items():
            if os.path.basename(_rel).lower() == "cleaned_data.csv" and isinstance(_info, dict) and _info.get("status") == "ok_augmented":
                for _c in _info.get("added_columns", []):
                    if _c not in expected_header:
                        expected_header.append(_c)
        add_check("cleaned_file_columns_match_report", disk_header == expected_header, f"disk_cols={len(disk_header)} report_cols={len(expected_header)}")
        # recount missing final cells in disk over the original canonical data columns
        missing_disk = 0
        col_positions = [(c, disk_header.index(c)) for c in final_columns if c in disk_header]
        for row in disk_rows:
            for col, i in col_positions:
                val = row[i] if i < len(row) else ""
                fspec = next((x for x in fields if x["name"] == col), {})
                if str(val).strip() == "" and fspec.get("type") in ("numeric", "integer", "text", "categorical", "auto", None):
                    missing_disk += 1
        # report counterpart computed on same final rows: count blank cleaned cells (all columns)
        report_blank = sum(1 for r in rows_final for c in final_columns if r["cleaned"].get(c, "") in (None, ""))
        add_check("missing_blank_count_matches_report", missing_disk == report_blank, f"disk_blank={missing_disk} computed_blank={report_blank}")
        # duplicate accounting
        add_check("row_accounting_matches", stats["summary"]["raw_rows"] - stats["summary"]["rows_removed_as_duplicates"] - stats["summary"]["rows_excluded_by_rule"] == stats["summary"]["rows_after_cleaning"], f"raw={stats['summary']['raw_rows']} - removed={stats['summary']['rows_removed_as_duplicates']} - excluded={stats['summary']['rows_excluded_by_rule']} = final={stats['summary']['rows_after_cleaning']}")
        # issue log row count
        with open(canonical["issue_log.csv"], encoding="utf-8", newline="") as f:
            issue_disk_rows = max(0, sum(1 for _ in csv.reader(f)) - 1)
        add_check("issue_log_row_count_matches", issue_disk_rows == len(combined_issues), f"disk={issue_disk_rows} memory={len(combined_issues)}")
        # provenance artifacts exist
        missing_artifacts = [a["path"] for a in artifacts_list if not (out / a["path"]).exists()]
        add_check("canonical_artifacts_exist", not missing_artifacts, f"missing={missing_artifacts}")
        # required columns contract
        for rel, spec in contract.get("files", {}).items():
            if not isinstance(spec, dict):
                continue
            req = spec.get("required_columns") or (spec.get("required_fields") if spec.get("ext") in (".csv", ".tsv") else []) or []
            if req:
                p = out / rel
                ok = p.exists() and p.suffix.lower() in (".csv", ".tsv")
                if ok:
                    delim = "\t" if p.suffix.lower() == ".tsv" else ","
                    with open(p, encoding="utf-8", newline="") as f:
                        hdr = next(csv.reader(f, delimiter=delim), [])
                    missing = [c for c in req if c not in hdr]
                    add_check(f"contract_columns:{rel}", not missing, f"missing={missing}")
    except Exception as e:
        add_check("self_check_execution", False, f"{type(e).__name__}: {e}")
    self_check = {
        "case_id": case_id,
        "passed": all(c["passed"] for c in checks) if checks else False,
        "checks": checks,
        "summary": {"passed": sum(1 for c in checks if c["passed"]), "failed": sum(1 for c in checks if not c["passed"])},
    }
    canonical["self_check.json"] = out / "self_check.json"
    write_json(canonical["self_check.json"], self_check)

    # determine status
    critical_failures = [c for c in checks if not c["passed"]]
    major_config_gap = (not config["fields"]) or (not config["rules_raw"] and not config["embedded_rules"])
    if critical_failures or not rows_final:
        result["status"] = "partial" if rows_final else "failed"
    elif major_config_gap or config.get("errors"):
        result["status"] = "partial"
    else:
        result["status"] = "success"
    result["self_check"] = self_check
    # add artifact for self_check/result/provenance if not listed
    for extra_name in ("self_check.json", "result.json"):
        p = out / extra_name
        if p.exists() or extra_name == "result.json":
            if not any(a.get("path") == extra_name for a in result["artifacts"]):
                # include selfcheck if exists; result path always listed with size later after write
                if extra_name != "result.json":
                    result["artifacts"].append({"path": extra_name, "type": "json", "description": DEFAULT_OUTPUT_FILES.get(extra_name, ""), "bytes": p.stat().st_size, "sha256": sha256_file(p)})
    result["artifacts"].append({"path": "result.json", "type": "json", "description": "central structured result and contract binding", "bytes": None, "sha256": None})
    result["cleaning_log"] = "cleaning_log.txt"
    result["self_check_path"] = "self_check.json"
    # add self_check status to summary
    result["summary"]["self_check_passed"] = self_check["passed"]
    result["summary"]["self_check_failed_checks"] = self_check["summary"]["failed"]
    # rebuild provenance artifact inventory after all contract copies/augmentations so hashes match what is on disk
    try:
        prov_path = out / "provenance.json"
        if prov_path.exists():
            prov_obj = json.loads(prov_path.read_text(encoding="utf-8"))
            final_prov_artifacts = []
            for p in sorted(out.rglob("*")):
                if not p.is_file() or p.name in ("result.json", "provenance.json"):
                    continue
                rel = p.relative_to(out).as_posix()
                final_prov_artifacts.append({
                    "path": rel, "type": p.suffix.lstrip("."),
                    "description": DEFAULT_OUTPUT_FILES.get(p.name, "additional output artifact"),
                    "bytes": p.stat().st_size, "sha256": sha256_file(p),
                    "rows": (len(rows_final) if p.name == "cleaned_data.csv" else None),
                })
            prov_obj["artifacts"] = final_prov_artifacts
            prov_obj["generated_at_utc"] = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
            prov_obj["status"] = result.get("status", "success")
            write_json(prov_path, prov_obj)
    except Exception:
        pass
    # refresh artifact inventory with every actual output file (including contract-requested copies)
    listed = {a.get("path"): a for a in result["artifacts"]}
    # refresh canonical sizes/hashes (contract aliases may have augmented canonical cleaned_data.csv)
    for rel, a in listed.items():
        if rel == "result.json":
            continue
        p = out / rel
        if p.exists():
            a["bytes"] = p.stat().st_size
            a["sha256"] = sha256_file(p)
    for p in sorted(out.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(out).as_posix()
        if rel in listed:
            continue
        result["artifacts"].append({
            "path": rel, "type": p.suffix.lstrip("."),
            "description": DEFAULT_OUTPUT_FILES.get(p.name, "additional output artifact"),
            "bytes": p.stat().st_size, "sha256": sha256_file(p), "rows": None,
        })
        listed[rel] = result["artifacts"][-1]
    result["elapsed_seconds"] = round(time.time() - t0, 3)
    write_json(out / "result.json", result)
    result_path = out / "result.json"
    # refresh result artifact hash/size now that file exists (write again)
    for a in result["artifacts"]:
        if a.get("path") == "result.json":
            a["bytes"] = result_path.stat().st_size
            a["sha256"] = sha256_file(result_path)
    # note: writing again changes hash/size; keep conservative: list result.json without self-referential hash
    for a in result["artifacts"]:
        if a.get("path") == "result.json":
            a["bytes"] = None
            a["sha256"] = None
    write_json(out / "result.json", result)
    log(f"[7/8] self_check passed={self_check['passed']} checks={len(checks)} failed={self_check['summary']['failed']}")
    log(f"[8/8] status={result['status']} result={out / 'result.json'}")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Scientific Data Cleaning Skill runner")
    ap.add_argument("--input", default="/input", help="input directory containing case.json/task.md/materials")
    ap.add_argument("--output", default="/app/output", help="output directory for results and artifacts")
    ap.add_argument("--work", default="/app/work", help="working directory for scratch files")
    ap.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = ap.parse_args()
    try:
        res = run_cleaning(args.input, args.output, args.work)
        # compact stdout summary
        summary = {
            "case_id": res.get("case_id"), "status": res.get("status"),
            "summary": res.get("summary"), "self_check": res.get("self_check", {}).get("summary"),
            "result_path": str(Path(args.output) / "result.json"),
        }
        print("RESULT_JSON_SUMMARY=" + json.dumps(summary, ensure_ascii=False, default=json_default))
        return 0 if res.get("status") in ("success", "partial") else 2
    except Exception as e:
        tb = traceback.format_exc()
        out = Path(args.output)
        out.mkdir(parents=True, exist_ok=True)
        # write an honest failure result even when pipeline fails
        fail_case_id = Path(args.input).name or "unknown"
        fail_contract = None
        try:
            inp = Path(args.input)
            for cf in list(inp.glob("case.json")) + list(inp.glob("*.json")):
                if cf.name.lower() in ("case.json", "case.yaml", "case.yml"):
                    obj = json.loads(cf.read_text(encoding="utf-8"))
                    if isinstance(obj, dict):
                        for k in ("case_id", "caseId", "id", "task_id"):
                            if obj.get(k) not in (None, ""):
                                fail_case_id = str(obj[k]); break
                        for ck in ("output_contract", "contract", "outputs_contract", "expected_outputs"):
                            if ck in obj:
                                fail_contract = obj[ck]; break
                    break
        except Exception:
            pass
        failure = {
            "case_id": fail_case_id,
            "status": "failed",
            "error": {"type": type(e).__name__, "message": str(e), "traceback": tb[-8000:]},
            "source": {"input_dir": str(Path(args.input).resolve()), "output_dir": str(out.resolve())},
            "output_contract": fail_contract,
            "summary": {},
            "issues": [],
            "uncertainty": [{"type": "pipeline_failure", "detail": f"{type(e).__name__}: {e}"}],
            "change_log": [{"step": "failure", "detail": f"pipeline stopped before cleaning: {type(e).__name__}: {e}"}],
            "artifacts": [],
        }
        write_json(out / "result.json", failure)
        print("PIPELINE_FAILED: " + tb, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
