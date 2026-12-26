---
name: scientific-data-cleaning
description: >-
  科研表格数据清洗与可核验交付。当任务提供 /input/case.json、task.md、数据字典或字段语义、按指标的单位与 QC 规则、显式清洗工单，以及带编码/分隔符/缺失码/单位/重复/越界等存储或格式故障的已发表汇总表（aggregate table）或其转录文件时使用。运行 scripts/clean_case.py，生成 cleaned_data.csv、quality_report.json、issue_log.csv、数据字典与规则记录、原始快照、self_check.json 和包含全部 output_contract 字段及 case_id 的 result.json。不适用于：需要统计建模、假设检验或从原始实验记录推断总体统计量；要求对缺失或无效原始值做插补；或只需一次性自由文本报告、没有明确清洗与输出契约的任务。
---

# Scientific Data Cleaning

## 适用范围

本 Skill 处理**已发表汇总表/汇总表转录**及其存储、编码和格式故障，不做原始实验数据的统计建模，也不推断总体统计量。典型输入包括：

- `/input/case.json`：`case_id`、`title`、`output_contract`，以及可选的嵌入数据字典、指标规则、清洗工单、表格数据或文件清单。
- `/input/task.md` 或其他任务说明：自然语言清洗要求；其中可包含 Markdown 表格形式的数据字典/指标规则，或围栏 JSON 形式的输出契约。
- 数据文件：CSV/TSV/JSON/JSONL/XLSX（可带 BOM、UTF-16、GBK/GB18030、CP1252/Latin-1、UTF-8 mojibake、分号/制表符分隔、前导说明行、单位行、脚注行、重复表头等）。
- 数据字典、按指标的单位/QC 规则、清洗工单：独立文件（JSON/YAML/CSV/TSV/Markdown 表格）或嵌入 `case.json`。

**硬性边界**：缺失、哨兵值、未检出、低于检出限、无效值保持为空并标记，不做均值/中位数/LOD 替代或任何插补；不伪造缺失软件状态或科学数据；不把“未检出”当成 0；不凭空推断规则。官方隐藏案例由平台运行，本 Skill 不包含、也不应包含预制答案或正式测试输出。

## 快速调用

Skill 安装目录为 `/skills/weekly-skill`（本地开发时使用工作副本目录）。脚本只依赖 Python 标准库（建议 Python 3.10+），不访问网络。

```bash
python /skills/weekly-skill/scripts/clean_case.py \
  --input /input \
  --output /app/output \
  --work /app/work
```

若 Skill 位于其他目录，将 `/skills/weekly-skill` 替换为实际路径；在 Skill 目录下也可用 `python scripts/clean_case.py --input ... --output ... --work ...`。默认值就是上述三个路径，因此最短调用为：

```bash
python /skills/weekly-skill/scripts/clean_case.py
```

退出码：`0` 表示 `result.json.status` 为 `success` 或 `partial`；`2` 表示流水线失败（仍会写出诚实的 `result.json`，其中 `status=failed` 并带错误信息）。标准输出末尾的 `RESULT_JSON_SUMMARY=...` 是本次运行摘要。

## 核心流程（脚本自动执行）

1. **输入发现与解码**：扫描输入目录，识别 case、task、dictionary、rules、workorder、data 及结构化配置文件；按 UTF-8/UTF-16/GB18030/CP1252/Latin-1 尝试解码，校验文本质量，并修复可逆的 UTF-8 mojibake；CSV/TSV 自动识别分隔符、BOM、前导说明、重复表头和尾注。
2. **规则归一化**：统一数据字典字段名、别名、类型、单位/目标单位、摩尔质量、硬/软上下限、LOD/LOQ、缺失码/无效码、允许值、主键；合并按指标规则与工单自然语言指令；解析 `output_contract` 声明的文件、必需列与必需字段。
3. **表格解析**：支持宽表、长表（`metric/value/unit`）、多文件、多工作表、JSON 记录/列式表、Markdown 表格字典和 XLSX；表头单位（如 `Glucose (mg/dL)`）和单元格单位（如 `5.5 mmol/L`）会被识别并按目标单位换算。
4. **逐单元格清洗**：区分空值、缺失码（`NA`/`-999` 等）、未检出（`ND`/`<LOD` 等）、数值型删失（`<5`/`>100`）、无效值、合法 0；解析小数逗号、千分位、科学计数法、`±` 不确定度、脚注标记；使用 `Decimal` 做精确单位换算并记录因子/假设；按硬/软 QC 边界与显式动作策略执行 `flag_only`、`set_blank` 或 `exclude_row`。
5. **重复识别与去重**：按数据字典/工单声明的主键（或保守自动推断的“样本 ID + 批次/访视/日期/站点”组合键）识别重复；归一化大小写、空白和分隔符差异（如 `S-01` 与 `s 01`）；支持 `most_complete`（默认）、`first`、`last`、`most_recent` 保留策略；自动推断键发现上下文（批次/日期等）不同时保留为不同记录，不误合并；输出重复组、保留依据、冲突列和删除行。
6. **质量统计与报告**：从保留的清洗后行计算描述性统计和逐字段/逐指标计数；记录原始值、规则来源、动作、影响范围、缺失率、异常数、转换记录和重复组；不把描述统计用于插补或总体推断。
7. **产物写出与自检**：写出清洗表、质量报告、问题日志、字典/规则/来源/日志、原始快照、重复/删除/排除审计文件和 `result.json`；从磁盘重新读取清洗表与问题日志做一致性自检；按 `output_contract` 映射/生成所需文件、列与字段。
8. **结果契约绑定**：`result.json` 保留 `output_contract.raw`、`output_contract.normalized`、`output_contract.compliance`，并把契约声明的顶层字段映射为实际产物/摘要；同时提供 `case_id`、`status`、`summary`、`data_quality`、`cleaning_rules`、`issues`、`uncertainty`、`sources`、`change_log`、`self_check` 与 `artifacts`。

## 硬性规则

- **不插补**：缺失/INVALID/未检出/删失值在 `cleaned_data.csv` 中留空（`cleaned_data_with_flags.csv` 保留审计标记）；不计算均值填补，不以 0 或 LOD/2 替代未检出。合法数值 0 保留（除非违反显式规则）。
- **单位换算精确且可审计**：使用 `Decimal`，不静默四舍五入；仅当规则显式给出 `decimals` 时才舍入并记录。每次换算记录源单位、目标单位、因子/公式、假设和问题类型；无法换算时保留原值并标记 `unit_unconverted`，不静默改单位。
- **规则优先**：字段/指标规则优先于工单文本，工单文本优先于保守默认值。硬边界违规且没有显式动作时默认置空并标记；软 QC 边界违规且没有显式动作时保留并标记；显式 `flag_only`/`set_blank`/`exclude_row` 遵循规则并留痕。
- **去重不误合并**：不把仅“样本 ID 相同但批次/日期/访视/站点不同”的自动键记录强行合并；冲突列和保留理由写入 `duplicate_groups.csv` 与报告。
- **契约优先**：若 `output_contract` 声明了文件名、必需列或必需字段，`result.json` 必须保留这些顶层字段及 `case_id`，并尽量生成对应文件/列；无法满足的部分写入 `output_contract.compliance` 或 `contract_unresolved_fields`，保持诚实 `status`。
- **原始证据不动**：不修改 `/input` 原始文件；原始快照、输入 SHA-256、检测编码、运行命令、规则来源、版本和时间写入 `raw_snapshot.csv`、`provenance.json`、`sources` 与 `change_log`。

## 主要输出（`--output` 目录）

| 文件 | 内容 |
|---|---|
| `result.json` | 结构化总结果：`case_id`、`status`、`summary`、`output_contract`、`artifacts`、`data_quality`、`cleaning_rules`、`issues`、`uncertainty`、`sources`、`change_log`、`self_check`、`provenance` 及契约字段 |
| `cleaned_data.csv` | 最终清洗表（缺失/无效保持为空；保留合法值、按规则标记或置空） |
| `cleaned_data_with_flags.csv` | 附带 `__row_id__`、来源、状态、行/单元格标记的审计版清洗表 |
| `quality_report.json` / `.md` | 汇总统计、逐字段缺失率/标记/动作/数值摘要、长表逐指标摘要、重复组、不确定性与方法说明 |
| `issue_log.csv` | 逐问题记录：`row_id, source_file, source_row, column, metric, raw_value, issue_type, action, detail, rule_source` |
| `duplicate_groups.csv`、`removed_rows.csv`、`excluded_rows.csv` | 重复组、去重删除行、规则排除行及原始/清洗后内容 |
| `data_dictionary_resolved.json`、`rules_applied.json` | 生效的字段定义、规则、来源、未匹配规则和去重策略 |
| `raw_snapshot.csv`、`column_mapping.csv` | 原始快照与表头→字段映射/表头单位 |
| `provenance.json`、`cleaning_log.txt`、`self_check.json` | 输入/输出哈希、编码、运行命令、日志、磁盘一致性自检 |
| `cleaned_T*.csv` / `cleaned_T*_with_flags.csv` | 多表不同结构时的逐表清洗产物（`cleaned_data.csv` 为并集视图） |
| 契约声明文件 | 由 `output_contract` 要求的文件名/列/TSV/JSON 别名，由 `output_contract.compliance` 记录映射来源 |

## 读取结果的顺序

1. 打开 `result.json`，先看 `status`（`success` / `partial` / `failed`）、`self_check.passed`、`self_check.checks`、`uncertainty`、`contract_unresolved_fields`。
2. 检查 `output_contract.compliance.declared_files` 与 `requested_columns`，确认契约文件已生成、必需列已满足（例如 `row_id`、`qc_flags`、`issue_count`、`source_file` 可从审计版映射）。
3. 核对 `summary` 与 `quality_report.json`：`raw_rows`、`rows_after_cleaning`、`rows_removed_as_duplicates`、`rows_excluded_by_rule` 满足 `raw - removed - excluded = final`；`issues_total` 与 `issue_log.csv` 行数一致；`missing_cell_count_final` 与磁盘清洗表空值一致。
4. 查看 `issue_log.csv` 中每类问题（缺失/未检出/删失/超界/单位换算/重复/编码）及动作，确认无静默修改；必要时按 `source_file` + `source_row` + `raw_value` 回查原始输入。
5. 查看 `provenance.json` 的输入/输出 SHA-256、检测编码与规则来源，使用相同输入目录复跑即可重现（相同 Python 版本与输入）。
6. 若 `status=partial`，根据 `uncertainty`、`column_mapping.csv`、`rules_applied.json` 判断是缺少字典/规则、未映射列、未知变量还是契约缺项；在最终回复中明确说明限制，不把 `partial` 写成 `success`。

## 异常与失败处理

- **空目录 / 无表格 / 文件损坏**：脚本以退出码 `2` 结束，仍写出 `result.json`（`status=failed`，含 `error`、`uncertainty`、`change_log`）。检查 `cleaning_log.txt`、输入文件是否存在及编码/损坏情况；不要伪造清洗表。
- **缺少字典或规则**：脚本仍按保守默认清洗并给出 `status=partial` 与 `uncertainty` 说明；`column_mapping.csv` 会列出未映射列。若任务实际提供了未识别格式的字典/规则，检查 `result.json.output_contract` 与输入目录中的实际文件后，将可解析的字典/规则转换为 `data_dictionary_resolved` 支持的 JSON/CSV 形式（或补充到输入副本）再运行；不要凭空编造阈值。
- **单位无法换算**：值保留原单位并标记 `unit_unconverted` / `source_unit_missing`，在 `uncertainty` 中汇总。检查规则是否提供 `target_unit`、`molar_mass` 或 `conversion_factor`/`formula` 线性换算；无法确认时保持未换算并在报告中说明。
- **输出契约含自定义字段/列**：脚本会映射常见别名（`cleaned_data`、`quality_report`、`rule_log`、`cleaning_log`、行数/缺失数/重复数等）并为 CSV 补齐可用的审计列（`row_id`、`qc_flags`、`row_status`、`issue_count`、`source_file` 等）；仍未解析的字段会列在 `contract_unresolved_fields`。Agent 应在最终答复中核对这些字段，不要宣称未满足的契约已完成。
- **PDF/HTML 等只能人工/工具提取的材料**：脚本不内置 PDF 表格识别。若输入仅有实际 PDF/HTML 而无表格文件，先用运行环境已有的 PDF/HTML 文本提取工具抽取可见表格并保存为 UTF-8 CSV/TSV/JSON 到 `/app/work/extracted/`，再把 `case.json`、`task.md` 与抽取文件复制到 `/app/work/input_with_extracted/` 后以 `--input /app/work/input_with_extracted` 运行。只使用从实际文件提取的内容，不从领域标签补造数据。
- **输入编码/乱码**：`provenance.json` 的 `detected_encoding` 和 `decoding_notes` 记录检测结果；单元格级 mojibake 也会被修复并记入 `issue_log.csv`（`encoding_mojibake`）。若仍显示异常字符，检查是否混合编码并保留原始文件，不覆盖 `/input`。

## 示例（合成示例，不是正式测试结果）

`examples/minimal_case/` 是完全合成的示例输入（分号 CSV；含空值、`NA`、`-999`、`<5`、小数逗号、`g/L`、`mmol/L`、重复记录和不同批次）。调用：

```bash
python /skills/weekly-skill/scripts/clean_case.py \
  --input /skills/weekly-skill/examples/minimal_case \
  --output /tmp/sdc_example_out \
  --work /tmp/sdc_example_work
```

示意结果摘要：`status=success`、`raw_rows=12`、`rows_after_cleaning=10`、`rows_removed_as_duplicates=2`、`duplicate_groups=2`、`self_check.passed=true`；`S-01` 与 `S-08` 的近似重复被合并，`S-09` 的 B1/B2 两批保留，缺失/哨兵/`<5` 留空并标记，`180 mg/dL` 保留并标记越界，`1,25 g/L`→`125 mg/dL`，`5.5 mmol/L`→`99.0858 mg/dL`（按 `molar_mass=180.156`），`S-08` 的 `5.2` 保持 `%`。完整说明与预期输出见 `examples/EXPECTED_EXAMPLE.md`。所有示例输出均标明为合成示例。

## 资源与文档

- `scripts/clean_case.py`：命令行入口与产物/契约/自检编排（仅标准库）。
- `scripts/sdc_utils.py`：编码检测与 mojibake 修复、数字/单位解析与精确换算、YAML 子集、XLSX/CSV 读写。
- `scripts/sdc_config.py`：输入发现、字典/规则/工单/输出契约解析与归一化。
- `scripts/sdc_pipeline.py`：表结构解析、单元格清洗、去重、质量统计。
- `references/method.md`：详细方法、字段语义、规则优先级、边界与限制。
- `references/usage.md`：完整调用步骤、输入/输出解释、状态与排错、复跑/自查步骤。
- `references/result_schema.md`：`result.json`、质量报告、问题日志与契约映射字段说明。
- `assets/`：可复用的数据字典、指标规则、工单和输出契约模板。
- `examples/EXPECTED_EXAMPLE.md` 与 `examples/minimal_case/`：合成最小调用示例及示意输出说明。

维护信息：Skill 版本 `1.0.0`（见 `scripts/sdc_utils.py` 的 `VERSION`），无第三方依赖、无网络请求、无凭证；模板与脚本均为 UTF-8 文本。
