# 结果与产物字段说明

本文档描述 `scripts/clean_case.py` 在 `--output` 目录写出的结构化结果与审计文件。所有字段名与脚本实际输出一致；部分字段是可选/条件出现（多表、契约字段、长表指标摘要等）。

## 1. `result.json`

### 1.1 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 输入 `case.json` 的 `case_id`（或 `caseId`/`id`/`task_id` 回退；无 case 文件时为输入目录名） |
| `title` | string/null | `case.json` 的 `title`/`name` |
| `status` | string | `success` / `partial` / `failed` |
| `summary` | object | 本次运行核心摘要，见 1.2 |
| `output_contract` | object | `raw`（原始契约对象列表）、`normalized`（`files`/`required_fields`/`required_columns`/`mentioned_files`）、`compliance`（`declared_files`/`requested_columns`/`notes`） |
| `artifacts` | array | 输出目录内实际文件清单：`path`（相对路径）、`type`、`description`、`bytes`、`sha256`、`rows`（`cleaned_data.csv` 有）；`result.json` 自身哈希为 `null` 以避免自引用 |
| `data_quality` | object | `summary`、`quality_report_path`、`issue_log_path`、`fields`（逐字段统计）、`metric_summary`（长表逐指标摘要，非长表为空数组） |
| `cleaning_rules` | object | 与 `rules_applied.json` 相同内容：`directives`、`text_directives_excerpt`、`field_rules`、`duplicate_policy_used`、`no_imputation` |
| `issues` | array | 问题记录列表（完整写入 `issue_log.csv`；`result.json` 中最多保留前 20,000 条） |
| `uncertainty` | array | 不确定性/限制对象列表：`type`、`detail` |
| `sources` | array | 输入文件来源：`rel`、`role`、`size`、`sha256`，文本类附 `detected_encoding`/`decoding_notes` |
| `change_log` | array | 阶段记录：`step`、`detail` |
| `self_check` | object | `case_id`、`passed`、`checks`、`summary`（`passed`/`failed` 数） |
| `provenance` | string | `"provenance.json"` |
| `cleaning_log` / `self_check_path` | string | `"cleaning_log.txt"` / `"self_check.json"` |
| `raw_rows`、`cleaned_rows`、`rows_after_cleaning`、`removed_duplicates`、`duplicate_rows_removed`、`duplicate_groups_count`、`issues_total`、`missing_cells_final`、`out_of_range_cells`、`converted_cells`、`self_check_passed` | scalar | 常见契约友好的摘要别名（与 `summary` 对应值一致） |
| `cleaned_data`、`cleaned_data_file`、`cleaned_data_path`、`cleaned_table`、`cleaned_table_file`、`cleaned_table_path`、`cleaned_csv` | string | `"cleaned_data.csv"` |
| `quality_report`、`quality_report_file`、`quality_report_path`、`quality_report_json` | string | `"quality_report.json"` |
| `issue_log`、`issue_log_file`、`issue_log_path` | string | `"issue_log.csv"` |
| `rule_log`、`rules_log`、`rules_applied`、`rules_applied_path` | string/object | 路径或规则摘要；`rule_log` 指向 `rules_applied.json` |
| `data_dictionary`、`data_dictionary_path`、`dictionary_path` | string | `"data_dictionary_resolved.json"` |
| `provenance_path` | string | `"provenance.json"` |
| `cleaning_log_path` | string | `"cleaning_log.txt"` |
| `qc_summary`、`quality_summary`、`stats` | object | 与 `summary` 相同的摘要对象 |
| `elapsed_seconds` | number | 本次运行耗时（秒） |
| 契约字段 | any | 由 `_artifact_value_for` 从 `output_contract` 声明映射的顶层字段；未解析字段列入 `contract_unresolved_fields` |
| `cleaned_records` 等 | array | 仅当契约显式要求 `cleaned_records`/`cleaned_rows_data`/`records`/`cleaned_data_records` 时，附实际保留行记录列表 |
| `contract_unresolved_fields` | array | 条件出现：契约要求但脚本无法映射为真实值的字段名 |

失败结果（`status=failed`）包含：`case_id`、`status`、`error`（`type`/`message`/`traceback` 尾部）、`source`（`input_dir`/`output_dir`）、`output_contract`（若能读取）、`summary`（空对象）、`issues`（空数组）、`uncertainty`（`pipeline_failure`）、`change_log`、`artifacts`（空数组）。

### 1.2 `summary` 字段

| 字段 | 说明 |
|---|---|
| `raw_rows` | 解析出的原始数据行数（去重前，所有表之和） |
| `rows_after_cleaning` | 最终保留在 `cleaned_data.csv` 的行数 |
| `rows_removed_as_duplicates` | 作为重复删除的行数 |
| `rows_excluded_by_rule` | 被显式规则排除的行数 |
| `duplicate_groups` | 重复组总数 |
| `duplicate_groups_merged` | 状态为已合并的重复组数 |
| `duplicate_groups_not_merged_context_differs` | 因上下文字段不同而未合并的组数 |
| `issues_total` | 问题记录总数（= `issue_log.csv` 数据行数） |
| `issue_type_counts` | 问题类型 → 计数（如 `missing_token`、`missing_empty`、`below_detection_limit`、`invalid_numeric`、`sentinel_value`、`out_of_range_qc`、`out_of_range_hard`、`unit_conversion`、`unit_conversion_assumption`、`unit_unconverted`、`unit_column_updated`、`encoding_mojibake`、`footnote_marker_ignored`、`reported_uncertainty_ignored`、`duplicate_removed`、`row_excluded_out_of_range` 等） |
| `issue_action_counts` | 动作 → 计数（如 `left_blank_not_imputed`、`keep_flag`、`set_blank`、`exclude_row`、`removed_duplicate`、`excluded_row`、`converted`、`updated_to_target_unit`、`kept_numeric_flagged`、`kept_flagged`） |
| `row_status_counts` | 行状态 → 计数（`valid`、`valid_flagged`、`invalid_or_missing`、`duplicate_removed`、`excluded_out_of_range` 等） |
| `row_flag_counts` | 行标记 → 计数 |
| `table_count` | 数据表数量 |
| `source_files` | 数据来源列表（CSV 相对路径或 `case.json:data` / `file#sheet=Name`） |
| `columns` | 最终清洗表列名（多表不同结构时为列并集） |
| `field_count` | 数据字典/合成字段数 |
| `missing_cell_count_raw` | 原始表中空/缺失/未检出/无效/删失/哨兵单元格数 |
| `missing_cell_count_final` | 最终清洗表中空单元格数（含规则置空） |
| `out_of_range_cells` | 越界单元格计数（硬/软边界违规） |
| `converted_cells` | 发生单位换算的单元格数 |
| `self_check_passed` / `self_check_failed_checks` | 自检通过/失败检查数 |

## 2. `quality_report.json`

| 字段 | 说明 |
|---|---|
| `case_id`、`title` | 输入标识 |
| `summary` | 与 `result.json.summary` 相同（写入时尚未加自检状态字段的版本；最终状态在 `result.json`） |
| `fields` | 列表：每个字段含 `field`、`type`、`declared_unit`、`target_unit`、`raw_cell_count`、`final_cell_count`、`present_count_final`、`missing_or_blank_count_final`、`missing_or_blank_rate_final`、`status_counts`、`flag_counts`、`action_counts`、`numeric_summary`（`n_valid`/`min`/`median`/`max`/`q1`/`q3`）、`description` |
| `metric_summary` | 列表：长表逐指标 `metric`、`raw_rows`、`final_rows`、`missing_raw`、`missing_final`、`out_of_range_raw`、`converted_cells`、`status_counts_raw`、`flag_counts_raw`、`flag_counts_final`、`target_unit`、`field_rule_source`、`qc_bounds`、`missing_codes`、`numeric_summary`（`n`/`min`/`median`/`max`） |
| `duplicate_groups` | 重复组列表：`group_id`、`status`、`key_fields`、`key`、`row_ids`、`kept_row_id`、`reason`、`conflicting_columns`、`exact_raw`（未合并组还含 `context_fields_differ`） |
| `key_fields` | 全局/主表去重键字段（多表模式为各表键的并集，具体见 `rules_applied.json.duplicate_policy_used` 与日志） |
| `duplicate_policy` | 实际使用的保留策略 |
| `uncertainty` | 与 `result.json.uncertainty` 相同 |
| `method_notes` | 方法说明（不插补、描述统计仅基于保留有效值、报告与磁盘清洗表一致） |
| `field_rule_sources` | 字段规则来源与规则数 |

`quality_report.md` 是该报告的 Markdown 可读版本，包含摘要、字段表、问题类型计数、重复组、不确定性与处理原则。

## 3. `issue_log.csv`

表头固定为：

```
row_id, source_file, source_row, column, metric, raw_value, issue_type, action, detail, rule_source
```

- `row_id`：`T1_r00001` 等，与 `raw_snapshot.csv.__row_id__` 对应；
- `source_file` / `source_row`：原始来源文件与原始行号（XLSX 为 `file#sheet=Name`；嵌入 JSON 数据为 `case.json:data` 等）；
- `column`：出现问题的列（行级问题如重复删除/排除为 `__row__`）；
- `metric`：长表指标值（宽表为空）；
- `raw_value`：原始单元格文本；
- `issue_type`：问题类型；
- `action`：处理动作；
- `detail`：人类可读说明（含边界值、转换因子/公式、假设、阈值等）；
- `rule_source`：规则来源（如 `duplicate_policy`、`qc_rule` 或字段来源）。

常见 `issue_type` 与动作语义：

| issue_type | 典型 action | 说明 |
|---|---|---|
| `missing_empty` | `left_blank_not_imputed` | 空单元格，未插补 |
| `missing_token` | `left_blank_not_imputed` | 匹配通用缺失词或字段 `missing_codes` |
| `invalid_code` / `sentinel_value` | `left_blank_not_imputed` | 字段无效码或通用哨兵（`-999` 等） |
| `below_detection_limit` / `not_detected` | `left_blank_not_imputed` | `<LOD` / 非检出文本；不视为 0 |
| `above_limit` | `left_blank_not_imputed` | `>x` 删失，不静默截断 |
| `invalid_numeric` | `left_blank_not_imputed` | 数值列无法解析 |
| `out_of_range_qc` | `keep_flag` / `set_blank` / `exclude_row` | 软 QC 范围违规；按规则/默认保留并标记 |
| `out_of_range_hard` | `set_blank`（默认）/`keep_flag`/`exclude_row` | 硬边界违规；按规则动作 |
| `value_below_lod` / `value_below_loq` | `kept_flagged` | 数值低于 LOD/LOQ，保留并标记 |
| `unit_conversion` | `converted` | 单位换算；detail 记录源/目标单位、factor/formula/offset |
| `unit_conversion_assumption` | `flagged` | 换算假设（如 molar_mass、密度 1 kg/L） |
| `unit_unconverted` | `kept_numeric_flagged` | 无法换算，保留原单位数值并标记 |
| `source_unit_missing` | `kept_numeric_flagged` | 缺少源单位，未静默换算 |
| `unit_column_updated` | `updated_to_target_unit` | 长表 `unit` 列更新为目标单位 |
| `ambiguous_decimal_separator` | `parsed_with_note` | 逗号/点号含义歧义或推断 |
| `reported_uncertainty_ignored` | `kept_numeric_flagged` | 原始 `±` 不确定度未进入数值列，保留中心值 |
| `footnote_marker_ignored` | `kept_value_stripped_marker` | 数字后的脚注标记被剥离 |
| `encoding_mojibake` | `repaired_text` | 单元格级 mojibake 修复 |
| `duplicate_removed` | `removed_duplicate` | 重复行删除（行级 `__row__`） |
| `row_excluded_out_of_range` | `excluded_row` | 规则要求排除的行（行级 `__row__`） |
| `rounded` | `rounded_by_rule` | 规则显式要求舍入 |
| `date_ambiguity` | `parsed_with_note` | 日期格式歧义 |
| `extra_cells` | `preserved_in_audit_only` | 行尾多余单元格（审计保留） |

## 4. 其他产物

| 文件 | 关键字段/说明 |
|---|---|
| `cleaned_data.csv` | 最终清洗表，列与 `summary.columns` 一致；缺失/无效留空；单位已按规则换算；多表不同结构时为列并集 |
| `cleaned_data_with_flags.csv` | 在清洗表后追加 `__row_id__`、`__source_file__`、`__source_row__`、`__table_id__`、`__row_status__`、`__flags__`、`__cell_flags__` |
| `raw_snapshot.csv` | 去重前原始单元格：`final_columns` + `__row_id__`、`__source_file__`、`__source_row__`、`__table_id__`、`__row_status_before_dedupe__` |
| `column_mapping.csv` | `source_file, table_id, index, raw_header, canonical, matched_dictionary, dictionary_field, header_unit` |
| `duplicate_groups.csv` | 重复组详情（`key_fields` 以 `|` 连接、`key` 为 JSON 字符串、`row_ids` 以 `|` 连接、`conflicting_columns` 以 `|` 连接） |
| `removed_rows.csv` | 去重删除行：`row_id, source_file, source_row, duplicate_group, kept_row_id, key, reason, raw_row, cleaned_row` |
| `excluded_rows.csv` | 规则排除行：`row_id, source_file, source_row, row_status, flags, cleaned_row` |
| `data_dictionary_resolved.json` | `fields`（归一化字段定义）、`unmatched_rules`、`sources`、`notes` |
| `rules_applied.json` | `directives`（不含内部 `_text`/`workorder_objects`）、`text_directives_excerpt`、`field_rules`、`duplicate_policy_used`（`key_fields`/`keep_policy`）、`no_imputation: true` |
| `provenance.json` | `skill_version`、`case_id`、`input_dir`、`output_dir`、`work_dir`、`python`、`platform`、`command`、`generated_at_utc`、`sources`、`input_manifest`、`artifacts`（排除 result/provenance 自身）、`rules_sources`、`dictionary_sources`、`workorder_sources`、`no_imputation_policy`、`notes`、`status` |
| `self_check.json` | `case_id`、`passed`、`checks`（每项 `check`/`passed`/`detail`）、`summary`（`passed`/`failed`） |
| `cleaning_log.txt` | 逐阶段日志文本（与标准输出一致） |
| `cleaned_T*.csv`、`cleaned_T*_with_flags.csv` | 多表不同结构时的逐表清洗产物 |

## 5. 输出契约解析与合规

`output_contract` 支持：

- 顶层 `required_files`/`files`/`output_files`/`deliverables`/`required_outputs`/`artifacts` 列表（字符串或文件规格）；
- 文件→列列表映射，如 `{"cleaned_data.csv": ["sample_id", "value"]}`；
- 文件→规格对象映射，如 `{"cleaned_data.csv": {"required_columns": [...], "required_fields": [...]}}`；
- 带 `path`/`file`/`filename`/`name`/`output`/`artifact` 的文件规格对象；
- JSON Schema 风格 `required` + `properties`；
- 任务文本中的围栏 JSON、Markdown 或反引号/普通文件名提及（自动排除与输入文件同名者）；
- 说明文字中 “result.json must include ... / 必须包含 ...” 的常见字段名。

`compliance` 结构：

```json
{
  "declared_files": {
    "cleaned_data.csv": {"status": "written_from_cleaned_data.csv", "path": "cleaned_data.csv"},
    "cleaned_table.tsv": {"status": "ok_augmented", "path": "cleaned_table.tsv"},
    "extra_audit.json": {"status": "written_from_result.json", "path": "extra_audit.json"},
    "result.json": {"status": "provided_by_result_json", "path": "result.json"}
  },
  "requested_columns": {
    "cleaned_data.csv": {
      "status": "ok_augmented",
      "required": ["sample_id", "row_id", "qc_flags", "issue_count", "source_file"],
      "missing": ["row_id", "qc_flags", "issue_count", "source_file"],
      "added_columns": ["row_id", "qc_flags", "issue_count", "source_file"]
    }
  },
  "notes": []
}
```

- `status` 以 `written_from_...` 表示直接来自规范产物；`ok` 表示列已满足；`ok_augmented` 表示从审计列/字典别名/表头映射补齐列并写入；`empty_placeholder_no_matching_artifact`、`not_available_marker` 表示无匹配产物时写出明确的占位文件（不会伪装成成功数据）。
- `output_contract.raw` 完整保留原始契约，`normalized` 给出脚本解析出的文件/字段/列/提及文件。

## 6. 自检项

`self_check.json.checks` 至少包含：

1. `cleaned_file_row_count_matches_report`：磁盘清洗表行数 == `summary.rows_after_cleaning`；
2. `cleaned_file_columns_match_report`：磁盘表头 == 期望列（若契约向 `cleaned_data.csv` 追加列，则期望列为原列 + 已补列）；
3. `missing_blank_count_matches_report`：磁盘清洗表原始列空值计数 == 从保留行计算的空值数；
4. `row_accounting_matches`：`raw_rows - rows_removed_as_duplicates - rows_excluded_by_rule == rows_after_cleaning`；
5. `issue_log_row_count_matches`：磁盘 `issue_log.csv` 行数 == 内存问题记录数；
6. `canonical_artifacts_exist`：规范产物清单中的文件均存在；
7. `contract_columns:<rel>`（若有契约必需列）：对应 CSV/TSV 表头包含所有必需列。

任一检查不通过时，`result.json.status` 会降为 `partial`（除非无最终行则为 `failed`），`self_check.json` 与 `result.json.self_check` 保留具体差异。
