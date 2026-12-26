# Cleaning workorder template (synthetic example; replace with the actual workorder)

- Do not impute missing, invalid, or non-detect source values; leave them blank in the cleaned table and record them in the issue log.
- Deduplicate on `sample_id` + `batch`; keep the most complete record. Records with the same auto-inferred sample ID but different batch/date/visit context must remain distinct.
- Convert glucose to mg/dL and HbA1c to %. Use the per-metric rules for other units; if a conversion has no rule or molar mass, keep the source value and flag it instead of guessing.
- Flag out-of-range values but do not remove them unless a per-metric rule explicitly says exclude/set blank.
- Record every rule, conversion factor/assumption, missing/ND/out-of-range decision and duplicate decision with row and column provenance.
- Output `cleaned_data.csv`, `quality_report.json`, `issue_log.csv`, and `result.json`; preserve the original output contract fields and case_id.

Optional structured directives (if the workorder is JSON/YAML instead of Markdown):

```json
{
  "primary_key": ["sample_id", "batch"],
  "duplicate_policy": {"keep": "most_complete"},
  "missing_policy": "do not impute; leave blank and flag",
  "outlier_policy": "flag_only",
  "target_units": {"glucose": "mg/dL", "hba1c": "%"}
}
```
