# 科研数据清洗与处理 Skill 提交说明

作品：`scientific-data-cleaning`（可被 Agent 调用的科研汇总表清洗 Skill）  
GitHub 公开作品：https://github.com/fuseroly/scientific-data-cleaning-skill-a0e888fa （同一链接见 `GITHUB_URL.txt`）  
Skill 版本：`1.0.0`（Python 标准库，无第三方依赖，无网络调用，无凭证）

## 好任务

科研论文和补充材料中的已发表汇总表（aggregate table）在转录、存储和跨工具流转时经常同时出现多类故障：BOM/UTF-16/GBK/乱码、逗号与分号混用、说明行和单位行、空值与 `-999`/`ND`/`<LOD` 混在一起、小数逗号、表格单元格里再写单位（`5.5 mmol/L`、`1,25 g/L`）、近似重复只在大小写/空格/单位写法/备注上不同、同一编号出现在不同批次、软 QC 范围与硬物理边界并存。这些问题单看都不复杂，但一次处理错就会导致下游统计口径错误；现有通用 Agent 常见做法是按列均值填补缺失、把未检出当作 0、只删除完全相同的行、忽略单位量纲、把报告数字和清洗表分开生成，导致结果不可复核。

这道题值得做，因为组织方固定案例是**已发表汇总表转录 + 显式注入的存储/编码故障 + 数据字典 + 按指标单位/QC 规则 + 显式清洗工单**，要求的不是“写一段通用脚本”，而是可重复执行的字段级规则、明确的不插补/不推断边界、可回查的原始证据，以及和 `output_contract` 对齐的结构化结果。把上述流程做进一个 Skill，可以在相同输入和工具条件下把清洗口径、问题分类、转换记录、重复决策和报告一致性稳定下来，并让其他人按同一命令复跑。

**适用边界**：已发表汇总表转录与类似格式化表格的清洗、异常/缺失标记、重复识别、单位换算、质量报告和契约交付。**不适用**：原始实验数据的统计建模/假设检验、总体参数推断、对缺失或无效原始值做插补、PDF 扫描件 OCR、需要跨表连接/透视但规则未明的数据仓库任务。

## 好作品

### 方案与使用方式

`SKILL.md` 描述触发条件、硬性规则、执行流程与排错；实际逻辑全部在 `scripts/` 四个仅依赖 Python 标准库的脚本中：

- `scripts/clean_case.py`：命令行入口，负责读输入、编排清洗/去重/报告、写出规范产物、按 `output_contract` 映射文件/列/字段、执行磁盘自检。
- `scripts/sdc_config.py`：发现输入文件并识别 case/task/字典/规则/工单/契约角色；解析 JSON/YAML/CSV/TSV/Markdown 表格和 `case.json` 嵌入配置；归一化字段、别名、单位、边界、缺失/无效码、主键、输出契约。
- `scripts/sdc_pipeline.py`：解析宽表/长表/多文件/多工作表/XLSX，识别表头单位与单元格单位，逐格区分空值、缺失码、哨兵、未检出、数值删失、无效值与合法 0；用 `Decimal` 精确换算；按硬/软规则执行保留/置空/排除；按组合键归一化近似重复并保护不同上下文；生成逐字段/逐指标统计。
- `scripts/sdc_utils.py`：编码探测（UTF-8/UTF-16/GB18030/CP1252/Latin-1）与可逆 mojibake 修复、`Decimal` 数字解析（小数逗号、千分位、科学计数法、`±`、脚注）、十维量纲单位解析与换算（质量/体积/摩尔/能量/温度/压力/百分数/ppm/质量分数）、YAML 子集、XLSX 最小读取和哈希/CSV/JSON 写出。

标准调用（默认路径即 `/input`、`/app/output`、`/app/work`）：

```bash
python /skills/weekly-skill/scripts/clean_case.py \
  --input /input --output /app/output --work /app/work
```

**输入**：`/input/case.json`、`task.md`、表格数据、数据字典、按指标规则、清洗工单；材料可独立文件或嵌入 `case.json`，字典/规则可为 JSON/YAML/CSV/TSV/Markdown 表格。  
**输出**：`cleaned_data.csv`、`cleaned_data_with_flags.csv`、`quality_report.json/.md`、`issue_log.csv`、`duplicate_groups.csv`、`removed_rows.csv`、`excluded_rows.csv`、`data_dictionary_resolved.json`、`rules_applied.json`、`raw_snapshot.csv`、`column_mapping.csv`、`provenance.json`、`cleaning_log.txt`、`self_check.json`、`result.json`（含 `case_id`、`status`、`summary`、`output_contract.raw/normalized/compliance`、`data_quality`、`cleaning_rules`、`issues`、`uncertainty`、`sources`、`change_log`、`self_check` 与全部契约字段）；多表不同结构时另有逐表 `cleaned_T*.csv`。契约声明的其他文件名/列/TSV/JSON 由 `output_contract.compliance` 记录来源并生成。

**关键设计**：

1. **不插补、不推断**：缺失/无效/未检出/删失在清洗表留空，问题日志区分 `missing_empty`、`missing_token`、`sentinel_value`、`below_detection_limit`、`invalid_numeric` 等类型；合法 0 保留；描述统计只用于报告，不用于填补或总体推断。
2. **规则外置且可追踪**：数据字典、按指标规则、工单自然语言和顶层指令按优先级合并；每个问题带 `raw_value`、`row_id`、来源文件/原始行号、动作与规则来源；未匹配规则保留在 `rules_applied.json` 与不确定性中。
3. **精确单位换算**：`Decimal` 运算、不静默舍入；重量/体积/摩尔/摩尔质量、能量、温度、`%`/ppm/质量分数等常见量纲；无法换算或缺少摩尔质量/源单位时保留原值并标记；显式规则可提供换算因子/偏移/简单线性公式。
4. **去重不误合并**：显式组合主键优先；自动推断键在批次/日期/访视/站点不同时保留为不同记录；归一化大小写/空格/分隔符；输出重复组、保留理由和冲突列。
5. **报告与表一致性自检**：`self_check.json` 从磁盘重读清洗表和问题日志，核对行数、列、空值计数、行数账目、问题日志行数与产物存在性；契约列另做检查。
6. **输出契约绑定**：支持 `required_files`、文件→列映射、文件规格、JSON Schema 风格 `required`/`properties`、围栏 JSON/说明文字；自动映射常见结果字段和审计列（`row_id`、`qc_flags`、`row_status`、`issue_count`、`source_file` 等），并把无法解析的字段诚实列入 `contract_unresolved_fields`。

### 文档、模板与复用资源

- `references/method.md`：字段语义、规则优先级、缺失/异常/去重/单位方法、报告与契约机制、边界与限制。
- `references/usage.md`：安装、标准调用、输入格式、输出解释、状态定义、复跑/自查步骤、排错表。
- `references/result_schema.md`：`result.json`、`quality_report.json`、`issue_log.csv` 等字段与合规结构。
- `assets/`：可直接复用的 `data_dictionary_template.csv`、`metric_rules_template.csv`、`workorder_template.md`、`output_contract_template.json`。
- `examples/minimal_case/` 与 `examples/EXPECTED_EXAMPLE.md`：明确标注的合成最小调用示例、预期清洗表与摘要；不包含任何官方隐藏案例或正式答案。

### 异常处理与可靠性

- 空目录/无表格/损坏输入：退出码 `2`，仍写出 `status=failed` 的 `result.json`（含 `error`、`uncertainty`、`change_log`、能读到的 `output_contract`），不伪造结果。
- 缺少字典/规则：继续按保守默认清洗，`status=partial` 并在 `uncertainty` 中说明；`column_mapping.csv` 暴露未映射列。
- 未知单位/缺少源单位/缺摩尔质量：保留原值并标记 `unit_unconverted`/`source_unit_missing`，不猜测密度或分子量；质量分数与 ppm 的换算采用明示的密度 1 kg/L 假设并写入问题日志。
- 重复/契约/编码问题均有对应审计文件与状态，不静默覆盖输入；脚本按显式路径读取输入、只写入 `--output`/`--work`。

## 好效果

**说明**：组织方的 3 个固定隐藏案例由平台在相同输入/工具条件下分别运行基础 Agent 与加载本 Skill 的 Agent；作者无法访问隐藏输入或官方评分，因此下面不报告任何官方隐藏案例得分，只报告可复核的本地合成验证与机制证据。所有数字均来自本 Skill 实际运行输出，合成示例可通过 `examples/minimal_case/` 复现。

### 1. 与朴素清洗脚本的本地合成对照（非官方基础 Agent 结果）

在 `examples/minimal_case/`（12 行、6 列合成长表，分号分隔，含 2 组近似重复、3 个缺失/哨兵/删失单元格、小数逗号、`g/L` 和 `mmol/L`、1 个软 QC 越界）上：

| 项目 | 朴素脚本（只按原始整行完全相等去重、忽略单位语义、按列均值填补） | 本 Skill |
|---|---|---|
| 重复处理 | 12 行完全相同删除 0 行；2 组近似重复都留在表中 | 删除 2 行，合并 2 个重复组；保留 10 行 |
| 缺失/未检出 | 若按数值列均值 66.35 填补 3 个空/缺失/删失位置，会把 `<5` 与缺失混为同一数值 | 3 个位置全部留空，分别记录 `missing_token`、`sentinel_value`、`below_detection_limit`，不插补 |
| 单位与格式 | 把 `1,25 g/L` 解析为 `1.25`、`5.5 mmol/L` 解析为 `5.5`，未按目标单位换算，数值口径混用 | `1,25 g/L` → `125 mg/dL`；`5.5 mmol/L` → `99.0858 mg/dL`（`molar_mass=180.156`）；记录换算因子/假设 |
| 越界/上下文 | 若不处理规则会直接留用或删除；未保护批次 | `180 mg/dL` 按 `flag_only` 保留并标记；`S-09` 的 B1/B2 两条记录均保留 |
| 报告一致性 | 需人工另行写报告，难复核 | 11 条问题记录；`self_check.json` 6/6 通过；`result.json` 与磁盘清洗表/问题日志一致 |
| 运行方式 | 需为每个案例改脚本 | 单命令、无第三方依赖、秒级完成 |

该对照说明的是可复核的口径差异，不是官方白板对比；平台会另行生成官方基础 Agent/白板对照。

### 2. 本地合成鲁棒性验证（实际运行，全部为合成数据）

| 合成验证场景 | 实际结果（脚本输出） |
|---|---|
| 基础最小案例（`examples/minimal_case`，CSV 分号、长表、缺失/哨兵/`<5`/小数逗号/多单位/近似重复/跨批次） | `status=success`；raw 12 → final 10；删除重复 2；重复组 2；问题 11；单位换算 2；越界 1；自检 6/6 |
| 宽表故障场景（UTF-16 LE BOM 制表符 TSV、表头含单位、`a 01` 与 `A-01` 近似重复、`NA`/`-999`/`<5`/`1.234,5`/`5.5 mmol/L`/`1,25 g/L`、自然语言 Markdown 工单、字典 CSV + 规则 CSV） | `status=success`；raw 9 → final 8；删除重复 1；问题 13；单位换算 2；越界 3；自检 6/6；`A-01`/`a 01` 归一化后合并，`A-06`/`A-07` 分别换算为 `99.0858`/`125 mg/dL` |
| 嵌入 `case.json` 的字典/规则/工单/数据（字段映射 + 长表规则叠加） | `status=success`；raw 7 → final 6；删除重复 1；问题 6；单位换算 1；越界 2；自检 6/6 |
| 任务 Markdown 表格内嵌字典/规则 + 自然语言工单 | `status=success`；字段与规则均解析；raw 3 → final 3；问题 1；自检 6/6 |
| 输出契约含自定义必需列/TSV/任意 JSON 副本（`row_id`、`qc_flags`、`issue_count`、`source_file`） | `status=success`；契约列补齐并映射真实审计值；生成 TSV、JSON 副本；自检 8/8 |
| 显式规则换算因子/偏移（`conversion_factor=0.5, offset=10`） | `status=success`；`100→60`、`10→15`，单位列更新为目标单位；问题 5；自检 6/6 |
| 规则动作 `set_blank` 与 `exclude_row` | `set_blank`：`status=success`，越界值置空并保留行（6 行）；`exclude_row`：`status=success`，2 条越界行移入 `excluded_rows.csv`，最终 4 行；均记录 `excluded_out_of_range`/`out_of_range_qc` 动作 |
| 多文件/多结构表（宽表 + 独立指标表） | `status=success`；raw 6 → final 6；保留所有表行，写出 `cleaned_T1.csv`/`cleaned_T2.csv` 与并集视图；自检 6/6 |
| 最小 XLSX 表（无字典/规则） | `status=partial`（如实报告缺少字典/规则，不伪造成功）；清洗表 2 行生成；自检 6/6 |
| 空输入目录 | 退出码 2；写出 `status=failed` 的 `result.json` 与错误信息 |

### 3. 可复现性与效率

- 在示例上只需一条命令，脚本纯标准库、无网络、无模型调用、无随机过程；确定性排序与精确 `Decimal` 运算便于重复运行和逐字段核对。
- `provenance.json` 记录输入/输出 SHA-256、检测编码、命令、环境与来源；`raw_snapshot.csv` 保留原始单元格；`issue_log.csv` 可按行/列/指标回查每条决策；`self_check.json` 自动校验报告与磁盘产物一致性，减少人工改表和返工核对。
- 所有示例和测试数据均为合成，不冒充正式结果；官方三个固定案例的实际分数由平台评测产生，本提交不作未经证实的声明。
