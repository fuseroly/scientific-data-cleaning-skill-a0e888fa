# 方法说明：科研汇总表清洗与可核验交付

## 1. 目标与适用对象

本方法面向**已发表汇总表（aggregate table）及其转录文件**的清洗，而不是原始实验记录或需要统计建模的数据。输入通常包含：实际表格文件、数据字典/字段语义、按指标的单位与 QC 规则、显式清洗工单和输出契约。常见存储/格式故障包括：

- 编码与 BOM：UTF-8 with BOM、UTF-16、GBK/GB18030、CP1252/Latin-1、UTF-8 被错误解码后再保存形成的 mojibake；
- 分隔符与版式：逗号/分号/制表符混用、前导标题行、单位行、脚注行、重复表头、空行、尾注；
- 缺失与删失：空白、`NA`/`N/A`/`null`/`none`/`-`/`—`、`-999`/`9999` 等哨兵、`ND`/`n.d.`/`<LOD`/`<LOQ`/`BQL`、数值型删失 `<5`/`>100`；
- 数值格式：小数逗号、点号千分位、空格千分位、同时出现点/逗号、科学计数法（`e` 或 `×10^`）、百分号、`±` 不确定度、脚注上标/星号；
- 单位与量纲：`mg/L`、`μg/mL`、`g/L`、`mg/dL`、`mmol/L`、`%`、`kcal/mol`、`kJ/mol`、`eV`、`cm-1`、`K`/`°C`/`°F`、`ppm`/`ppb`、`mg/kg` 等；
- 重复与近似重复：同一记录因大小写、空白、分隔符、单位写法、缺失码或小数位不同而重复；相同样本 ID 但不同批次/日期/访视/站点；
- 异常/越界：软 QC 范围与硬物理边界、保留/置空/排除策略、真实高值与录入错误并存。

**不适用**：统计建模、假设检验、从原始实验记录重新计算总体统计量、对缺失或无效原始值做插补、仅需自由文本总结而没有清洗表/契约的任务。描述性统计只用于质量报告，不作为填补或总体推断依据。

## 2. 输入契约与发现顺序

脚本递归扫描 `--input` 目录（跳过 `.git`、隐藏目录、`node_modules`、`__pycache__`），按文件名/扩展名角色分类：

| 角色 | 典型文件名/键 | 说明 |
|---|---|---|
| case | `case.json` / `case.yaml` | `case_id`、`title`、`output_contract`，以及可选的嵌入数据字典/规则/工单/表格数据 |
| task | `task.md`、`instruction*`、`README*` | 自然语言任务说明；支持 Markdown 管道表格形式的字典/规则与围栏 JSON 输出契约 |
| dictionary | `*dictionary*`、`codebook`、`schema*`、`*字段*`、`data_dictionary.*` | JSON/YAML/CSV/TSV/Markdown 表格；字段级定义 |
| rules | `*rule*`、`*qc*`、`*unit_conversion*`、`*threshold*`、`*spec*`、`*规则*` | 按指标的单位/QC 规则；JSON/YAML/CSV/TSV/Markdown 表格 |
| workorder | `*workorder*`、`*work_order*`、`*cleaning_order*`、`*工单*`、`*清洗要求*` | 显式清洗指令；JSON/YAML/Markdown/文本 |
| data | `.csv`、`.tsv`、`.txt`（表格内容）、`.xlsx`/`.xlsm`、`.json`/`.jsonl` 表格 | 实际表格数据；支持多文件、多工作表、JSON 记录/列式/`columns+rows` 形态 |
| structured | 其他 `.json`/`.yaml`/`.yml` | 若包含字典/规则/工单/契约容器键则自动归入对应角色，否则作为参考文本 |

**嵌入配置**：`case.json` 中 `data_dictionary`、`fields`、`variables`、`columns`、`rules`、`metric_rules`、`qc_rules`、`workorder`、`cleaning_workorder`、`data`、`tables`、`records` 等容器会被递归查找（排除 `output_contract` 子树，避免把输出契约字段误当输入字段）。`primary_key`、`duplicate_policy`、`outlier_policy`、`target_units` 等顶层/浅层指令也会被采集。

**编码处理**：对文本文件依次尝试 UTF-8-sig、UTF-8、UTF-16（含 BOM）、GB18030（兼容 GBK/GB2312）、CP1252、Latin-1，按替换字符/控制字符/CJK 与可打印字符评分选择；对非 ASCII 或控制字符文本尝试可逆的 UTF-8 mojibake 修复（仅当解码后文本评分显著改善），并在 `provenance.json` 记录检测编码与解码说明。单元格级 mojibake 也会尝试修复并写入 `issue_log.csv`（`encoding_mojibake`）。HTML 实体（如 `&lt;`、`&micro;`）会被还原。

**表头与版式**：CSV/TSV 自动探测分隔符（`,`、`;`、`\t`、`|`）；跳过前导标题/说明行，识别单位行与子表头；表头中的单位（如 `Glucose (mg/dL)`、`HbA1c [%]`、`Weight (kg)`）解析为 `header_unit`，并按数据字典别名映射到规范字段。重复表头或重复列名会被唯一化并记录在 `column_mapping.csv`；无字典映射的列创建合成字段并列入 `uncertainty.unmapped_columns`。

## 3. 数据字典与规则归一化

每个字段规范化为：`name`、`aliases`、`type`（`numeric`/`integer`/`text`/`categorical`/`date`/`boolean`/`auto`）、`unit`/`source_unit`/`target_unit`、`allowed_units`、`hard_min`/`hard_max`、`min`/`max`（软 QC 范围）、`lod`/`loq`、`allowed_values`、`missing_codes`、`invalid_codes`、`primary_key`、`required`、`decimals`、`molar_mass`、`explicit_conversion`、`description`。字段名/别名匹配使用规范化键（NFKC、大小写折叠、空白/标点归一化）；表头先做精确别名匹配，再做保守的相似度匹配（阈值 0.90），未匹配时保留合成列而不是丢弃数据。

**规则来源优先级**：字段/指标规则（包括逐指标叠加到长表 `value` 的规则）优先于字典字段默认值，字典/规则优先于清洗工单自然语言，工单文本优先于脚本保守默认。规则可声明：

- `missing_codes` / `invalid_codes`（支持 `|;,\n` 分隔；数值码如 `-999` 按数值相等比较，`999` 不会误匹配 `-999`）；
- `target_unit` / `unit` / `source_unit` / `allowed_units`；
- `min`/`max`（软 QC 范围）与 `hard_min`/`hard_max`（硬物理边界）；
- `lod`/`loq`（目标单位下使用）；
- `out_of_range_action`/`action`/`qc_action`：`flag_only`、`set_blank`、`exclude_row` 或其自然语言变体（“flag and retain”“do not remove”“置空”“剔除”等）；
- `molar_mass`/`molecular_weight`/`mw`（g/mol）；
- `conversion_factor`/`multiply_by`/`factor`、`offset`/`add`、`formula`（仅支持安全的线性四则运算，如 `x * 100 + 32`）或按源单位映射的换算字典；
- `decimals`（仅在显式声明时执行四舍五入并记录）。

**无字典/规则时**：脚本仍按保守默认值清洗并写入 `status=partial` 与 `uncertainty`（`missing_dictionary`、`missing_metric_rules`）；不会假造阈值。

## 4. 数值解析与语义区分

`parse_number` 使用 `Decimal`，返回 `status ∈ {number, below_limit, above_limit, invalid, empty}`、`value`、`unit_in_cell`、`notes`、`prefix`。关键行为：

- 支持前置比较符 `<`、`<=`、`≤`、`>`、`>=`、`≥`；`<5` 为 `below_limit`，保留阈值信息但不以 0/LOD/2 替代；`>100` 为 `above_limit`，同样不静默替代。
- 小数逗号/点号/千分位：`,` 与 `.` 同时出现时以最右分隔符为小数点；单逗号根据位数推断小数或千分位并记录 `ambiguous_decimal_separator`/推断说明；空白和细空格可作千分位；科学计数法 `1.2e3`、`1.2×10^3`、`1.2×103`、`1.2 x 10^3`、`10^3` 可解析并记录归一化标记。
- 单元格单位（如 `5.5 mmol/L`、`1,25 g/L`、`95 (mg/dL)`）优先于表头/字段单位；`±`/`+/-` 不确定度保留中心值并标记 `reported_uncertainty_ignored`（不把不确定度误当单位）；数字后的脚注标记（`95a`、`95*`、`95†`）被剥离并标记 `footnote_marker_ignored`；日期样字符串（`2024-01-02`）在数值列按无效数值处理并记录，不会静默转成数字。
- 缺失空值、通用缺失词、字段缺失码、`invalid_code`、通用哨兵（`-999`/`-9999`/`9999` 等）分别产生 `missing_empty`、`missing_token`、`invalid_code`/`sentinel_value` 等不同问题类型；合法 `0` 保留，除非字段规则明确把 0 列为缺失码或范围违规。
- 非数值字段（文本/类别/日期/布尔）：文本保留并按需规范化；日期支持 ISO、`YYYY/MM/DD`、`MM/DD/YYYY` 等并标注歧义；布尔识别 `true/yes/y/1/是` 等；自由文本备注字段（`note`/`comment`/`备注`/`说明` 等）保留“below LOD”等原文，不误判为数据缺失码。

## 5. 单位换算

单位解析为 10 维量纲向量（质量、体积、物质的量、时间、长度、能量、温度、压力、角度、分数）与到 SI 基准的精确因子，支持复合单位（`mg/L`、`μg/mL`、`mg L-1`、`g/100 mL`、`mmol/L`、`kcal/mol`、`kJ/mol`、`J/mol`、`cm-1`、`eV`、`Ha`、`%`、`ppm`/`ppb`/`ppt`、`mg/kg` 等）。

- **同量纲**：`value * factor_from / factor_to`，全流程 `Decimal`，不静默舍入。
- **质量浓度 ↔ 摩尔浓度**：字段提供 `molar_mass`（g/mol）时换算，并在 `issue_log.csv` 写入 `unit_conversion_assumption`（`molar_mass=... g/mol`）；未提供时返回 `unit_unconverted`，保留原值并标记。
- **温度**：`°C`/`K`/`°F` 通过开尔文做仿射换算，记录 `affine_temperature_conversion`。
- **质量分数 ↔ 质量浓度**：`mg/kg`、`%`、`mg/L`、`ppm` 之间在需要时采用水溶液密度 1 kg/L 假设，记录 `fraction_mass_volume_assumes_density_1kg_per_L`/`ppm_or_ppb_assumes_density_1kg_per_L`，不隐藏假设。
- **相同单位（包括脚本单位库未收录的单位）**：若规范化后源/目标单位字符串相同（如 `CFU/mL` → `CFU/mL`、`µS/cm` → `µS/cm`），视为 `same`，不误标 `unit_unconverted`；不支持的真正跨量纲换算会保留原值并标记。
- **显式换算规则**：规则提供 `conversion_factor`/`multiply_by`/`factor`、`offset`/`add`、`formula` 或源单位映射时优先使用规则；`formula` 通过受限 AST 仅允许数字、`x`/`value`、四则运算和一元正负号，不执行任意代码。
- **LOD/LOQ**：在目标单位数值上比较，低于 LOD/LOQ 的值保留并标记 `value_below_lod`/`value_below_loq`，除非字段规则另行声明；不自动改写为 LOD/sqrt(2) 等。

## 6. 异常/越界处理策略

- 硬边界违规：默认 `set_blank`（留空并保留 `out_of_range_hard`/`out_of_range` 标记与问题记录）；若字段/规则/工单显式声明 `flag_only`/`keep` 则保留原值并标记；显式 `exclude_row` 则移入 `excluded_rows.csv`。
- 软 QC 范围违规：默认 `keep_flag`（保留值并标记 `out_of_range_qc`）；显式 `set_blank`/`exclude_row` 按规则执行并记录。
- 规则动作解析会先检查否定措辞（如 “do not remove”“不剔除”），避免把“保留并标记”误判为排除；动作写入 `issue_log.csv.action` 和 `rules_applied.json`。
- 被规则排除的行不写入 `cleaned_data.csv`，但完整保留在 `excluded_rows.csv` 和 `issue_log.csv`，并计入 `rows_excluded_by_rule`；置空单元格的空值计入 `missing_cell_count_final`。

## 7. 重复记录识别与去重

- **键来源**：优先使用数据字典/工单显式声明的组合键（如 `sample_id + batch + metric`）；否则在长表自动加入指标列；否则保守推断“样本 ID + 批次/访视/日期/站点/重复”组合键；无可用键时退回整行归一化签名。
- **键归一化**：文本键使用 NFKC、小写、去除标点/空白分隔差异（`S-01`、`s 01`、`S_01` 归一为同一键）；数值键按数值归一化；缺失键全部缺失时使用整行签名并计入 `skipped_missing_key`。
- **保留策略**：默认 `most_complete`（有效字段最多、非缺失最多、标记最少、最早出现优先），也支持 `first`、`last`、`most_recent`（按日期列）；每个重复组记录 `group_id`、`status`、`key_fields`、`key`、`row_ids`、`kept_row_id`、保留理由、冲突列与 `exact_raw`。
- **上下文保护**：当键是自动推断且同组记录的批次/日期/访视/站点等上下文字段不同，标记 `not_merged_context_differs` 并保留为不同记录；若显式主键确有冲突，保留按策略选择的行并在 `uncertainty.duplicate_conflicting_values` 中记录冲突列，不静默合并。
- **多表**：结构相同的多表合并后统一去重；结构不同的多表逐表去重并写出逐表 `cleaned_T*.csv`，`cleaned_data.csv` 为所有表按列并集的视图（缺失列留空），不丢失任何表的数据。

## 8. 质量报告与可核验性

- `quality_report.json` 中包含：`summary`（原始/最终行数、删除/排除、重复组、问题类型/动作/状态/标记计数、表数、源文件、字段数、原始/最终缺失单元格、越界与换算单元格数）、`fields`（逐字段 raw/final 计数、缺失率、状态/标记/动作计数、描述性数值摘要）、`metric_summary`（长表逐指标计数与数值摘要、目标单位、QC 边界、规则来源）、`duplicate_groups`、`uncertainty`、`method_notes`、`field_rule_sources`。
- `issue_log.csv` 每个问题包含行/列/指标/原始值/问题类型/动作/详情/规则来源，便于按 `row_id` 回查 `raw_snapshot.csv` 与原始文件。
- `self_check.json` 从磁盘重新读取 `cleaned_data.csv` 与 `issue_log.csv`，校验：磁盘行数与报告一致、列与报告一致、磁盘空值计数与计算一致、行数账目一致、问题日志行数一致、规范产物均存在、契约必需列满足；任一关键检查失败将 `status` 降为 `partial`。
- `provenance.json` 记录输入文件 SHA-256、角色、检测编码、输出文件哈希/大小、Python/平台/命令/时间、字典/规则/工单来源；输出产物在契约别名/列补齐后会重新刷新哈希。
- `raw_snapshot.csv` 保存去重前所有原始单元格、来源文件/行号和表 ID；`column_mapping.csv` 保存表头→规范字段、匹配字典字段与表头单位。

## 9. 输出契约与 `result.json`

- `output_contract` 可为对象、文件名映射、文件规格列表、JSON Schema 风格 `required`/`properties`、Markdown/文本中的围栏 JSON 或说明文字；脚本解析声明的文件、必需列和必需字段。
- `result.json` 保留 `output_contract.raw`、`normalized`、`compliance`，并确保 `case_id` 与契约顶层字段存在。常见字段自动映射到产物或摘要：`cleaned_data`/`cleaned_table`/`cleaned_data_path`、`quality_report`/`quality_report_path`、`issue_log`/`rule_log`、`data_dictionary`、`provenance`、`self_check`、`uncertainty`/`limitations`、`change_log`、`artifacts`、`raw_rows`、`cleaned_rows`、`missing_cells_final`、`out_of_range_cells`、`converted_cells`、`duplicate_groups_count`、`issues_total`、`stats`/`quality_summary` 等；无法解析的字段列入 `contract_unresolved_fields`。
- 契约声明的 CSV/TSV 文件若要求 `cleaned_data` 中不存在的列，脚本可从审计列映射 `row_id`/`record_id`、`qc_flags`/`flags`、`row_status`/`status`、`source_file`、`source_row`、`issue_count`、`cell_flags`，并根据数据字典别名/`column_mapping.csv` 映射原始表头名；其余未知列追加为空列并在 `compliance.requested_columns` 标明 `ok_augmented`/`added_columns`，不伪造数据。
- 契约请求的任意 JSON 文件会复制真实的 `result.json` 内容（若与质量报告更匹配则复制 `quality_report.json`）；`output_contract.compliance.declared_files` 记录每个文件的来源与状态，不会写出虚假的成功标记。

## 10. 限制与边界

- 不内置 PDF/扫描件 OCR 或表格结构识别；仅有 PDF/HTML 时需先用环境工具提取可见表格再运行脚本。
- 不实现跨表按键连接/透视（多表不同结构按逐表清洗 + 并集视图交付；不在缺少规则时猜测连接语义）。
- 不推断缺失值或总体统计量；不自动选择统计模型；不做实验设计或论文写作。
- 单位库覆盖常见质量/体积/摩尔/能量/温度/压力/角度/分数/ppm 单位；未知单位跨量纲转换保留原值并标记，不猜测密度或分子量；质量分数↔质量浓度与 ppm 使用明示的密度 1 kg/L 假设。
- 数值输出使用 `Decimal` 精确算术并去除无意义的尾随零；只有规则显式给出 `decimals` 才舍入；若下游需要固定有效位/格式，应在规则中声明 `decimals` 或用表格后处理显式格式化。
- 多工作表 XLSX 中结构相同的表会合并/逐表处理；图表、图片、批注、公式缓存以外的 Excel 特性不在处理范围内。
- 输出目录应为本次运行专用目录；脚本不删除目录内既有文件，但会覆盖同名产物。
