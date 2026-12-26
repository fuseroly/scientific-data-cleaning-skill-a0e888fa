# 最小调用示例与示意输出（合成示例，非正式测试结果）

本示例用于说明 Skill 的输入格式、调用方式和输出接口，**全部内容为人工合成的示例数据，不是组织方三个固定案例的任何输入、答案或正式测试结果**。请勿把本示例输出当作正式评测结果提交。

## 1. 示例输入

目录：`examples/minimal_case/`

| 文件 | 说明 |
|---|---|
| `case.json` | `case_id = synthetic-example-case-001`，声明 `output_contract`（`cleaned_data.csv`、`quality_report.json`、`result.json` 及必需字段） |
| `task.md` | 合成任务说明 |
| `data/measurements.csv` | 分号分隔的合成长表（12 行）：含空值、`NA`、`-999`、`<5`、小数逗号、`g/L`、`mmol/L`、重复记录、越界值；其中 `S-09` 的 B1/B2 两条记录批次不同，必须保留 |
| `dictionary.json` | 合成数据字典（字段类型、主键、别名、目标单位、摩尔质量等） |
| `metric_rules.csv` | 合成按指标 QC/单位规则（Glucose/HbA1c 的范围、LOD、缺失码、`flag_only` 动作） |
| `workorder.json` | 合成清洗工单（组合主键、`most_complete` 保留策略、不插补、越界仅标记） |

## 2. 调用命令

假设 Skill 安装在 `/skills/weekly-skill`：

```bash
python /skills/weekly-skill/scripts/clean_case.py \
  --input /skills/weekly-skill/examples/minimal_case \
  --output /tmp/sdc_example_out \
  --work /tmp/sdc_example_work
```

本地工作副本等价调用：

```bash
python bohrium/skills/scientific-data-cleaning/scripts/clean_case.py \
  --input bohrium/skills/scientific-data-cleaning/examples/minimal_case \
  --output bohrium/work/example_out \
  --work bohrium/work/example_work
```

预期退出码为 `0`；标准输出最后一行包含 `RESULT_JSON_SUMMARY={...}`。产物写入输出目录；本示例不依赖网络、不调用模型。

## 3. 示意输出：`cleaned_data.csv`

以下为在该合成示例上实际运行得到的清洗结果（与当前脚本版本一致；`status=success`，自检 6/6 通过）：

```csv
sample_id,batch,metric,value,unit,note
S-01,B1,Glucose,95,mg/dL,baseline
S-02,B1,Glucose,,mg/dL,missing token
S-03,B1,Glucose,,mg/dL,sentinel value
S-04,B1,Glucose,,mg/dL,below LOD
S-05,B1,Glucose,180,mg/dL,above soft QC max 140
S-06,B2,Glucose,125,mg/dL,decimal comma and unit conversion
S-07,B2,Glucose,99.0858,mg/dL,molar unit conversion using molar mass
S-08,B1,HbA1c,5.2,%,first record
S-09,B1,Glucose,90,mg/dL,batch B1 distinct record
S-09,B2,Glucose,120,mg/dL,batch B2 distinct record
```

要点（合成示例）：

- `S-02` 的 `NA`、`S-03` 的 `-999`、`S-04` 的 `<5` 均留空并被分别标记为缺失 token/哨兵/低于检出限，未用均值或 0 替代。
- `S-05` 的 `180 mg/dL` 高于软 QC 上限 140：按 `flag_only` 规则**保留并标记**，未删除。
- `S-06` 的 `1,25 g/L`（小数逗号）换算为 `125 mg/dL`；`S-07` 的 `5.5 mmol/L` 按 `molar_mass=180.156 g/mol` 换算为 `99.0858 mg/dL`；`S-08` 的 HBA1C 保持 `%`。
- 近似重复组 `S-01`（含单位写法/格式差异）与 `S-08` 各保留最完整/最有效的一条；`S-09` 的 B1 与 B2 因批次不同保留为两条独立记录。

## 4. 示意输出摘要（`result.json` / `quality_report.json`）

```json
{
  "case_id": "synthetic-example-case-001",
  "status": "success",
  "summary": {
    "raw_rows": 12,
    "rows_after_cleaning": 10,
    "rows_removed_as_duplicates": 2,
    "rows_excluded_by_rule": 0,
    "duplicate_groups": 2,
    "issues_total": 11,
    "missing_cell_count_final": 3,
    "out_of_range_cells": 1,
    "converted_cells": 2,
    "self_check_passed": true,
    "self_check_failed_checks": 0
  },
  "self_check": {"passed": 6, "failed": 0}
}
```

`summary.issue_type_counts` 预期为：

```json
{
  "missing_token": 2,
  "below_detection_limit": 1,
  "out_of_range_qc": 1,
  "unit_conversion": 2,
  "unit_column_updated": 2,
  "unit_conversion_assumption": 1,
  "duplicate_removed": 2
}
```

`issue_log.csv` 包含 11 行问题记录，对应缺失 token、`<5` 删失、越界保留、单位换算/假设、`unit` 列更新和重复删除；`duplicate_groups.csv` 包含 2 个已合并组；`removed_rows.csv` 包含 2 条删除的重复行；`excluded_rows.csv` 无数据行（仅表头）。`self_check.json.checks` 6 项全部通过。

## 5. 示意输出文件清单

在输出目录中会生成（至少）：

```text
cleaned_data.csv
cleaned_data_with_flags.csv
quality_report.json
quality_report.md
issue_log.csv
duplicate_groups.csv
removed_rows.csv
excluded_rows.csv
data_dictionary_resolved.json
rules_applied.json
raw_snapshot.csv
column_mapping.csv
provenance.json
cleaning_log.txt
self_check.json
result.json
```

若输入 `output_contract` 声明额外文件/列，还会生成对应别名文件并在 `result.json.output_contract.compliance` 中记录来源；本示例的 `output_contract` 声明 `cleaned_data.csv`、`quality_report.json`、`result.json`。

## 6. 如何确认“示意而非正式答案”

- 本文件与 `examples/minimal_case/` 位于 Skill 资源中，明确标注为合成示例。
- 输出中的 `case_id` 为 `synthetic-example-case-001`，与组织方固定隐藏案例无关。
- 正式评测时平台在 `/input` 提供实际案例，并由平台运行 Skill 生成 `/app/output/result.json`；本示例不作为正式提交答案。
