# Synthetic minimal task

This is a synthetic example (not one of the formal evaluation cases) used to show the Skill interface.

1. Read `case.json`, `dictionary.json`, `metric_rules.csv` and `workorder.json`.
2. Decode the semicolon-delimited `data/measurements.csv`, map columns using the dictionary and clean values.
3. Keep missing/sentinel/not-detect/invalid values blank and flagged; do not impute.
4. Convert units to the per-metric target unit where a conversion is possible, retaining exact Decimal precision.
5. Deduplicate on the explicit composite key sample_id + batch + metric; keep the most complete record; do not merge distinct batches.
6. Flag values outside QC/physical bounds according to the per-metric rule action.
7. Write cleaned_data.csv, issue_log.csv, quality_report.json, self_check.json and result.json under the output directory.
