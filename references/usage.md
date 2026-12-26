# 使用说明：安装、调用、输入输出与排错

## 1. 环境、版本与安装

- **运行环境**：Python 3.10+（本项目在 Python 3.15 上验证），仅使用标准库；不依赖 pandas、numpy、PyYAML、openpyxl 或网络。
- **版本**：`scripts/sdc_utils.py` 中 `VERSION = "1.0.0"`。
- **安装位置**：评测时平台把提交目录安装为 `/skills/weekly-skill`；本地使用时直接用工作副本目录 `bohrium/skills/scientific-data-cleaning/`。
- **文件结构**（提交包内）：

```
SKILL.md
scripts/
  clean_case.py        # 命令行入口（编排、产物写出、契约绑定、自检）
  sdc_config.py        # 输入发现、字典/规则/工单/契约解析
  sdc_pipeline.py      # 表格解析、单元格清洗、去重、质量统计
  sdc_utils.py         # 编码、数字/单位换算、YAML 子集、CSV/XLSX 读写
references/
  method.md            # 方法与边界
  usage.md             # 本文件
  result_schema.md     # result.json / 质量报告 / 问题日志字段
assets/
  data_dictionary_template.csv
  metric_rules_template.csv
  workorder_template.md
  output_contract_template.json
examples/
  EXPECTED_EXAMPLE.md
  minimal_case/...
```

平台限制：Skill 资源为 UTF-8 文本文件，最多 50 个、单个不超过 500 KB、总计不超过 2 MB，不允许符号链接；提交包不包含 PDF/DOCX/PPTX 等二进制文档、凭证或 API Key。运行时产物（`/app/output`）由平台独立保留，不受 Skill 资源文本限制约束，但本脚本本身只写文本 CSV/JSON/MD/TXT。

## 2. 一次完整调用

### 2.1 标准输入布局

评测输入目录为 `/input`，至少包含 `case.json` 与 `task.md`，并按题目提供表格材料。示例结构：

```
/input/
  case.json                # case_id、title、output_contract；可嵌入字典/规则/工单/数据
  task.md                  # 任务说明；可包含 Markdown 字典/规则表或输出契约
  data/measurements.csv    # 实际表格文件（CSV/TSV/XLSX/JSON 等，可分布在子目录）
  data_dictionary.json     # 可选：数据字典
  metric_rules.csv         # 可选：按指标的单位/QC 规则
  workorder.md             # 可选：清洗工单
```

脚本不要求固定文件名；它根据文件名关键词、扩展名和内容结构发现上述角色。材料也可以嵌入 `case.json`：例如 `data_dictionary`、`metric_rules`、`cleaning_workorder`、`data`（记录列表或 `{columns, rows}` 对象）、`output_contract`，或在 `task.md` 中使用 Markdown 管道表格/围栏 JSON。

### 2.2 运行命令

标准运行（在评测环境中推荐直接把结果写入 `/app/output`，临时文件写入 `/app/work`）：

```bash
python /skills/weekly-skill/scripts/clean_case.py \
  --input /input \
  --output /app/output \
  --work /app/work
```

等价的最短命令（三个默认值即上述路径）：

```bash
python /skills/weekly-skill/scripts/clean_case.py
```

本地示例（合成输入，非正式测试结果）：

```bash
python /skills/weekly-skill/scripts/clean_case.py \
  --input /skills/weekly-skill/examples/minimal_case \
  --output /tmp/sdc_example_out \
  --work /tmp/sdc_example_work
```

参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | `/input` | 输入目录；只读，脚本不修改其中文件 |
| `--output` | `/app/output` | 输出目录；不存在时自动创建；同名文件会被覆盖 |
| `--work` | `/app/work` | 工作目录；不存在时自动创建；用于临时记录/日志 |
| `--version` | - | 打印版本并退出 |

**退出码**：`0` 表示 `result.json.status` 为 `success` 或 `partial`；`2` 表示流水线失败（仍写出 `status=failed` 的 `result.json` 和错误回溯，便于复核）。**标准输出**：逐阶段日志（`[1/8]` 到 `[8/8]`）及末尾一行 `RESULT_JSON_SUMMARY={...}`。**标准错误**：仅失败时输出 `PIPELINE_FAILED: ...`。

### 2.3 运行阶段（对应日志）

1. `[1/8]` 发现输入文件、解析 `case.json`/`task.md`、归一化字典字段与规则匹配数。
2. `[2/8]` 加载原始表格矩阵（CSV/TSV/JSON/XLSX）并解析表头/单位/长宽表。
3. `[3/8]` 逐表清洗，输出长表模式与未匹配指标数。
4. `[4/8]` 去重：主键、策略、去重前/删除/排除/最终行数与重复组数（多表模式逐表去重）。
5. `[5/8]` 质量统计：原始/最终行数、问题总数与字段级/逐指标摘要。
6. `[6/8]` 写出 `cleaned_data.csv`、质量报告、`issue_log.csv`、规则/字典等规范产物。
7. `[7/8]` 自检结果（通过/失败检查数）。
8. `[8/8]` 最终 `status` 与 `result.json` 路径。

## 3. 输入文件格式说明

### 3.1 数据字典

支持 JSON/YAML/CSV/TSV/Markdown 表格。字段定义可包含：

| 键（常见别名） | 含义 |
|---|---|
| `field`/`name`/`column`/`字段` | 规范字段名（输出列名） |
| `aliases`/`alias`/`raw_name`/`别名`/`原列名` | 原始表头别名，支持 `|`/`;`/`,` 分隔 |
| `type`/`dtype`/`数据类型` | `numeric`、`integer`、`text`、`categorical`、`date`、`boolean`、`auto` |
| `unit`/`units`/`单位` | 字段默认单位 |
| `source_unit`/`raw_unit`/`原始单位` | 源单位（可与 `unit` 相同） |
| `target_unit`/`canonical_unit`/`标准单位`/`目标单位` | 输出目标单位 |
| `molar_mass`/`molecular_weight`/`mw` | 摩尔质量（g/mol），用于质量浓度↔摩尔浓度 |
| `hard_min`/`hard_max`/`physical_min`/`physical_max` | 硬物理边界 |
| `min`/`max`/`range`/`valid_range` | 软 QC 范围（`range` 写 `[min,max]` 或 `"min,max"`） |
| `lod`/`loq`/`detection_limit`/`quantitation_limit` | 检出限/定量限（目标单位） |
| `missing_codes`/`invalid_codes` | 缺失/无效码，支持 `|`/`;`/`,`/换行分隔；数值码按数值比较 |
| `allowed_values`/`categories` | 类别允许值/类别映射 |
| `primary_key`/`is_primary_key`/`unique_key` | 主键字段（多个字段各自为 true 构成组合键） |
| `decimals`/`decimal_places` | 显式舍入小数位（默认不舍入） |
| `conversion_factor`/`factor`/`multiply_by`/`offset`/`add`/`formula` | 显式线性换算规则 |
| `description`/`说明` | 字段语义说明（写入报告/不确定性与规则来源） |

JSON 形态可为：

```json
{"fields": [
  {"name": "sample_id", "type": "text", "primary_key": true, "aliases": ["Sample ID"]},
  {"name": "glucose", "type": "numeric", "unit": "mg/dL", "target_unit": "mg/dL", "molar_mass": 180.156}
]}
```

或字段名到规格的映射：

```json
{"data_dictionary": {"sample_id": {"type": "text", "primary_key": true}, "glucose": {"type": "numeric"}}}
```

CSV 模板见 `assets/data_dictionary_template.csv`。

### 3.2 按指标的单位/QC 规则

支持 JSON/YAML/CSV/TSV/Markdown 表格；每个指标可指定 `metric`/`name`/`field`，以及 `target_unit`、`min`/`max`、`hard_min`/`hard_max`、`lod`/`loq`、`out_of_range_action`、`missing_codes`、`molar_mass`、`conversion_factor`/`formula`、`decimals`。长表（`metric/value/unit`）中规则按 `metric` 单元格匹配字段名/别名后叠加到 `value` 列；宽表中规则直接叠加到对应列。

示例：

```csv
metric,target_unit,min,max,hard_min,hard_max,lod,loq,out_of_range_action,missing_codes
Glucose,mg/dL,40,140,0,600,5,10,flag_only,NA|-999
HbA1c,%,4,6,0,20,,,flag_only,NA|-999
```

模板见 `assets/metric_rules_template.csv`。规则中未匹配任何数据字典字段的条目不会被丢弃，会保留在 `rules_applied.json` 并列入 `uncertainty.unmatched_metric_rule`。

### 3.3 清洗工单

支持 JSON/YAML/Markdown/文本，显式键包括 `primary_key`/`keys`、`duplicate_policy`/`keep`、`missing_policy`、`outlier_policy`、`target_units` 等；Markdown/文本中的典型自然语言指令也会被解析（保守匹配）：

- `Deduplicate on sample_id + batch; keep the most complete record.`
- `Keep the first/last/most complete/most recent record.`
- `Do not impute missing values; leave blank and flag.`
- `Flag out-of-range values but do not remove them.` / `Flag and retain values; do not exclude them.`
- `Exclude rows with out-of-range values.` / `Set out-of-range values to blank/missing.`
- `Convert glucose to mg/dL and HbA1c to %.` / `Report all values in ...`
- `Missing codes: NA, -999, blank`；`Invalid codes: ...`
- `按 sample_id + batch 去重，保留最完整记录`；`异常值仅标记不剔除`；`缺失不填补`；`将 glucose 换算为 mg/dL`

模板见 `assets/workorder_template.md`。自然语言解析只作为规则来源补充，**显式 JSON/表格规则优先**；无法可靠解析的句子不会被编造为数值阈值。

### 3.4 表格数据

- **宽表**：一行一个观测，多个指标列（如 `Sample ID, Batch, Glucose (mg/dL), HbA1c (%)`）。表头单位/单元格单位均参与换算。
- **长表**：包含指标列、数值列和可选单位列（如 `sample_id, batch, metric, value, unit, note`）。自动识别常见列名（`metric`/`analyte`/`indicator`/`指标`，`value`/`result`/`measurement`/`数值`，`unit`/`单位`）。每行按 `metric` 值查找对应规则并叠加到 `value` 列；输出 `unit` 列在有换算/规则时更新为目标单位并记录 `unit_column_updated`。
- **多表/多文件/多工作表**：同结构自动合并清洗；不同结构逐表清洗并写出 `cleaned_T*.csv`，`cleaned_data.csv` 是列并集视图（每行保留原表列值，其他表列留空）。
- **JSON**：记录列表（`[{...}, ...]`）、列式字典（`{"a":[1,2],"b":[...]}`）、`{"columns":[...],"rows":[[...],...]}`、或带 `data`/`records`/`rows` 容器；空/元数据 JSON 会被跳过并记录 `load_notes`。
- **XLSX/XLSM**：最小 OOXML 读取器读取单元格值（共享字符串/内联字符串/数值/布尔），支持多工作表；不计算公式，读取缓存值；图表/图片不处理。
- **CSV/TSV 版式**：支持 BOM、UTF-16、分号/制表符/竖线分隔、引号转义、前导说明、单位行、脚注行、重复表头和尾注；表头重复出现时会拆分表段并保持列映射。

## 4. 输出解释与状态

`--output` 目录的规范产物见 `SKILL.md` 与 `references/result_schema.md`。要点：

- `result.json.status`：
  - `success`：清洗完成，自检通过，数据字典与按指标规则均存在，无配置错误；
  - `partial`：清洗表已生成且自检通过，但存在配置缺口（无字典/无规则/配置错误/未匹配规则）、或自检关键检查失败但有最终行/产物、或契约部分未满足；`uncertainty` 与 `output_contract.compliance` 给出具体限制；
  - `failed`：无法解析出任何表格或出现未恢复异常；`error` 含类型/消息/回溯尾部，退出码 `2`。
- `result.json.output_contract` 保留原始契约 `raw`、归一化结果 `normalized`（文件、必需列、必需字段、提及文件）、合规映射 `compliance`（每个声明文件的状态与列补齐情况）。
- `result.json.artifacts` 列出输出目录中实际存在的全部文件路径、大小、SHA-256（`result.json` 自身因自引用哈希置空）；`provenance.json.artifacts` 在契约别名/列补齐后重新计算（排除 `result.json` 与 `provenance.json` 自身）。
- `result.json.sources` / `provenance.json.sources` 记录输入文件 SHA-256、角色、检测编码、解码说明；`change_log` 按阶段记录读入、字典规则、单位 QC、去重、报告。
- `self_check.json.checks` 包含 6 项基础检查（行数、列、空值、行数账目、问题日志行数、规范产物存在）以及契约必需列检查；失败项会列出具体缺失/差异。

**状态与异常说明**：`uncertainty` 为对象列表，每项含 `type` 与 `detail`，覆盖配置错误/说明、表加载/构建说明、缺失字典/规则、未匹配规则、未映射列、前言忽略、长表未知指标、重复冲突、近似重复未合并、未换算/源单位缺失、单位假设、小数分隔符歧义、日期歧义、缺少主键等。最终答复应列出 `status`、主要计数、未解决项与限制，不要只重述自然语言。

## 5. 复跑与自查步骤

1. **保真复跑**：保持输入目录不变，用相同 Python 与 Skill 版本、干净输出目录重复上述命令；比对 `result.json.summary`、`quality_report.json`、`issue_log.csv` 和 `cleaned_data.csv`。脚本无随机过程，排序稳定。
2. **核对报告与结果表**：`raw_rows - rows_removed_as_duplicates - rows_excluded_by_rule == rows_after_cleaning`；`issue_log.csv` 行数 = `summary.issues_total`；`missing_cell_count_final` = 清洗表空格数；每字段缺失率/异常数/转换记录可回查 `issue_log.csv`。
3. **核对原始证据**：用 `raw_snapshot.csv` 的 `__row_id__`、`__source_file__`、`__source_row__` 对照原始输入行；`provenance.json` 的输入 SHA-256 确认读取的文件版本。
4. **核对规则生效**：`rules_applied.json` 列出 directives、字段级规则、去重策略与使用的键；`data_dictionary_resolved.json` 列出字段定义、匹配规则与来源；`uncertainty.unmatched_metric_rule` 检查未匹配规则。
5. **核对契约**：`result.json` 顶层是否包含 `case_id` 与 `output_contract` 要求的所有字段；检查 `output_contract.compliance.declared_files`、`requested_columns` 与 `contract_unresolved_fields`；用 `head`/`json.load` 检查实际文件存在且列/字段满足。
6. **独立复算**：`self_check.json` 是脚本自动从磁盘重读的校验；也可人工用任意 CSV/JSON 工具基于 `cleaned_data.csv` 重新计数与 `quality_report.json.summary` 对照。

## 6. 排错指南

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 退出码 2，`no tabular data could be parsed` | 输入无数据文件、文件损坏、JSON 仅为元数据、XLSX 非法 | 查看 `cleaning_log.txt`、输入目录与文件大小；确认表格文件格式；PDF/HTML 先用外部工具提取为 CSV/TSV/JSON |
| `status=partial`，`missing_dictionary` | 输入确实无字典或字典格式未识别 | 检查 `column_mapping.csv` 与输入文件；若字典存在但为特殊格式，转换为脚本支持的 JSON/CSV 模板格式并重新运行（保留原文件） |
| `missing_metric_rules` | 无规则文件/嵌入规则 | 若有规则但未识别，检查文件名/容器键；可把规则改写为 `metric_rules.csv` 模板后重跑；不要编造阈值 |
| `unmatched_metric_rule` | 规则指标名与字典字段/长表 metric 值不一致 | 检查 `rules_applied.json` 与 `data_dictionary_resolved.json`；在规则或字典的别名中补充实际标识 |
| 某些列 `unmapped_columns` | 表头未匹配字典别名/相似度 < 0.90 | 查看 `column_mapping.csv`；在字典别名补充原始表头，或确认是否确实为未定义列 |
| `unit_unconverted` / `source_unit_missing` | 单位不在支持量纲/缺少源单位/跨量纲 | 查看 `issue_log.csv` 与 `uncertainty`；补充 `target_unit`、`molar_mass` 或显式 `conversion_factor`/`formula`；无法确认时保持原值并说明 |
| 重复未合并或误合并 | 主键未声明/自动键只取样本 ID/上下文差异 | 查看 `duplicate_groups.csv` 的 `key_fields`、`status`、`conflicting_columns`；在字典或工单中显式声明组合键及保留策略 |
| 表格字符乱码 | 混合编码/不可逆替换字符/误用编码 | 查看 `provenance.json` 的 `detected_encoding`、`decoding_notes`；保留原文件并确认原始编码；脚本修复可逆 mojibake 并记录 `encoding_mojibake` |
| `contract_unresolved_fields` 非空 | 契约字段名不在常见别名或脚本无法推断 | 检查 `result.json` 与契约原文；在最终答复说明未满足项，必要时按契约字段语义从现有真实产物补充映射（不伪造数据） |
| `self_check` 失败 | 清洗表被外部修改/契约列未满足/文件缺失 | 查看 `self_check.json.checks` 的 `detail`；用干净输出目录重跑，核对契约列名/文件路径 |

## 7. 与平台评测的边界

- 本 Skill 只负责在运行时读取实际输入并产出真实结果，不包含三个官方隐藏案例的输入、答案或预生成结果；`examples/minimal_case/` 是明确标注的合成测试。
- 平台在相同输入/工具条件下比较基础 Agent 与加载本 Skill 的 Agent；作者无法预知或声称官方隐藏案例得分。`SUBMISSION.md` 中的效果说明仅报告可复核的本地合成验证与机制，不冒充官方测评结果。
- 运行预算（模型请求数、时间、单次响应 token）由平台 Harness 控制；脚本本身只做确定性文件处理，不调用模型或网络，通常在秒级完成。
