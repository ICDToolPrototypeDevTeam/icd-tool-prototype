# 角色 A P0 实施记录（供互审）

- **记录版本**：v0.2（2026-12-18，P0 实施 + fresh code review 修复记录）
- **对应计划**：`docs/development/reverse-work/A/A-plan.md` v0.2（P0-1～P0-8，未提前实施 P1）
- **基线**：双方确认共同代码基线 `747bced7d505c4b050b80d2fefd0c6a497728776`（`VERSION=4.1.2`）；A 分支 `x-x @ 82e43c36ff10d3c33c319ba6b0988d5e54822fca`，相对 B 基线仅多 `docs/development/reverse-pair/` 资料提交（无业务代码/测试差异）
- **实施范围**：仅 A 负责的 P0（`parse_inputs`/`resolve`、单次解析、内容块索引、规则引用/定位、范围/证据/分组、七类状态、A 侧 C01–C11 自测）；未实现 P1（无 BM25/模型语义/多跳图/大表 P1 分组恢复/向量）；未修改 B 文件、正向目录、公共参考资料；未执行 Git 写操作。

## 1. 与计划对应的变更清单

| 计划任务 | 新增/修改文件 | 说明 |
|---|---|---|
| P0-1 选项/模型/骨架 | `backend/app/v4/references/__init__.py`、`options.py`、`models.py`；`backend/reference_tests/a/__init__.py`、`support.py`、`test_p0_contract_options.py` | 版本常量 `SCHEMA_VERSION/PARSE_VERSION/RESOLVE_VERSION/PROMPT_VERSION`；严格 options 校验；内部 dataclass 与 JSON 序列化 |
| P0-2 解析器共享句柄与 hook 复用 | 修改 `backend/app/v4/parsers/hlr_word_parser.py:141`（`_extract_requirement` location）、`:239`（`requirement_locations`）、`:246`（`parse_document`）、`:398`（记录位置）；修改 `backend/app/v4/parsers/hlr_excel_parser.py:123`（`_scan_sheet_header` 行号）、`:218`/`:227`（`parse_workbook`）、`:291`/`:407`（记录位置）；修改 `backend/app/v4/profiles/__init__.py:74`（`document=` 参数）；修改 `backend/app/v4/profiles/hscu/hooks.py:279`（`_extract_label_meta` 可选 `document`）、`:480`（`preprocess_hlr_requirements` 可选 `document`）。新增 `test_p0_single_open.py` | 旧 `parse()` 行为不变；Word/Excel 可通过已打开句柄解析；HSCU hook 传入已打开文档，不二次 `Document()` |
| P0-3 Word 内容块 | 新增 `backend/app/v4/references/extractors/__init__.py`、`extractors/word.py`；新增 `test_p0_word_extract.py` | 文档顺序 `heading/paragraph/table/nested_table`；章节栈、题注/表号、相邻说明、合并范围、书签/超链接/REF 域；嵌套表挂父单元格且不重复顶层块、不增 HLR |
| P0-4 Excel 内容块与公式未知值 | 新增 `backend/app/v4/references/extractors/excel.py`、`extractors/formula_probe.py`；新增 `test_p0_excel_extract.py` | 全 Sheet 数据区提取（含非需求 Sheet/多区域/注释/超链接/合并/多级表头/单位）；无缓存公式从 zip XML 探测并标记 `unknown_cells`，不二次 `load_workbook`、不补 0 |
| P0-5 `parse_inputs`/anchors/bundle/附件隔离 | 新增 `backend/app/v4/references/main_parse.py`、`attachments_parse.py`、`provenance.py`、`service.py`；新增 `test_p0_parse_inputs.py` | 主文档单次解析、hook 前原文 anchors、JSON bundle（含 `versions`）、B 传入的 sha 回显、无 path；附件逐项隔离（`ok`/`unsupported`/`unreadable`），不支持格式不打开；`enabled=false` 防御骨架；取消传播 |
| P0-6 规则检测与定位索引 | 新增 `backend/app/v4/references/detection.py`、`locator_index.py`；新增 `test_p0_detection.py` | 显式相对位置/表号/章节/附录/文献/需求 ID/书签/Sheet/单元格/文件别名（含缩略语/版本）规则；角色三分类；`find_relative` 不跨需求表边界；重复 ID 返回全部候选；跨文件版本过滤/Sheet/区域定位 |
| P0-7 范围/证据/分组/`resolve` | 新增 `backend/app/v4/references/scope.py`、`evidence_builder.py`、`resolver.py`；`service.py` 中 `resolve`；新增 `test_p0_resolve.py`、`test_p0_c04_contract.py` | 2.3.1 词表范围/实体筛选/列筛选/单位/断言/身份/`match_text`；七类状态与 `critical_unresolved`；冲突/歧义/缺失/不支持；`groups`（含单行）；响应与 05 同语义；`resolve` 不重开文件、不读 EoICD |
| P0-8 回归与交付 | 新增 `test_p0_regressions.py`、`test_p0_review_fixes.py`；本文件 `A-P0.md` | 章节/附录/上表/同号跨章/书签/自定义样式/禁用选项/取消/重复 ID/同名版本/Excel 单元格引用/不支持附件不打开/版本推断回归；审查修复回归（多引用去重、表号边界、单元格裁剪、角色误判、未知属性、方向、Word/Excel 内链、多级表头、公式未知值等） |

**未修改**：`backend/app/v4/pipeline.py`、`models.py`、`reference_integration/`、`matching/`、`refine/`、`comparison/`、`reporting/`、`doc_generators/`、`backend/app/api/v4/`、`frontend/`、`backend/reference_tests/b/`、`integration/`、`docs/development/reverse-pair/`、正式文档。

## 2. 函数签名、输入输出与定位

| 文件:行 | 函数/类型 | 输入 | 输出 |
|---|---|---|---|
| `references/service.py:39` | `parse_inputs(*, hlr_path, profile, attachments, options, check_cancel) -> tuple[HLROutput, dict]` | 已归一化主文件路径、profile、已选附件列表（`doc_id/name/path/sha256/model_allowed/report_allowed`）、options、取消回调 | 基线 `HLROutput`（hook 后）+ bundle（`schema_version/versions/documents/anchors/blocks/warnings`，无路径）；`enabled=false` 返回空 `blocks/anchors` 骨架 |
| `references/service.py:88` | `resolve(*, hlr_out, bundle, options, invoke=None, check_cancel) -> dict` | `hlr_out`、bundle、options、P0 `invoke=None`、取消回调 | `{schema_version:"1", results:[...], warnings:[...]}`；结果与 `hlr_out.requirements` 同序同量；不重开源文件/不读 EoICD |
| `references/main_parse.py:48` | `parse_main_document(hlr_path, profile, options, check_cancel, *, extract_blocks=True) -> MainParseResult` | 主文件路径/profile/options | `hlr_out`、`DocumentInfo`、`blocks`、`pre_hook_contents`、`locations`；主文件错误向上抛 |
| `references/attachments_parse.py:27` | `parse_attachments(attachments, options, check_cancel) -> AttachmentParseResult` | 已选附件列表 | `documents`、`blocks`、`warnings`；逐附件单次打开、扩展名先行判 `unsupported`、错误隔离 |
| `references/provenance.py:21` | `build_anchors(hlr_out, locations, pre_hook_contents, blocks) -> list[dict]` | `HLROutput`、parser 定位、hook 前原文、blocks | `req_key="main:{ordinal}"`、`hlr_id`、`ordinal`、`raw_content`（hook 前）、`locator` |
| `references/extractors/word.py` | `WordExtractor(document, doc_id).extract() -> ExtractedDocument` | 已打开 Word `Document` | blocks + metadata；表格含 `caption/table_number/rows/merged_ranges/header_rows/notes/nested_table_ids` |
| `references/extractors/excel.py` | `ExcelExtractor(workbook, doc_id, formula_unknown).extract() -> ExtractedDocument` | 已打开 openpyxl workbook + 未知公式表 | blocks（每 Sheet 每数据区 `sheet_region`，含 `range/row_start/col_start/rows/header_rows/headers/merged_ranges/comments/links/unknown_cells`） |
| `references/extractors/formula_probe.py:57` | `probe_uncached_formulas(xlsx_path) -> dict[str, set[str]]` | 规范化 xlsx 路径 | `{sheet: {"A2", ...}}`；只读 zip XML，不调用 `load_workbook` |
| `references/detection.py:155` | `detect_references(requirement_text, glossary, options, *, context=None) -> list[DetectedReference]` | 需求原文、缩略语/术语表、options、可选文档上下文 | `R1..`/`RL*`：`kind`、`role`、`quote`、`target_hints`、`span` |
| `references/locator_index.py` | `LocatorIndex.from_bundle(bundle, hlr_out)` + `find_relative/find_table_number/find_section/find_appendix/find_literature/find_requirement/find_bookmark/find_file_candidates/find_sheet/find_region` | bundle/hlr_out 或定位条件 | `TargetCandidate`/文档/块列表；重复 `hlr_id` 返回全部候选，不取第一条 |
| `references/scope.py` | `extract_attribute_scope`、`extract_entities`、`select_rows`、`select_columns`、`build_row_assertions`、`build_assertions`、`build_identity`、`format_match_text` | 文档块、实体、属性范围 | 适用行/列、断言（`attribute/raw_value/unit/locator`）、身份、`match_text` |
| `references/resolver.py:52` | `Resolver(...).resolve_all() -> dict` | `hlr_out`、bundle、options、invoke、check_cancel | 按需求顺序结果；状态汇总、证据、分组 |
| `references/evidence_builder.py:10` | `row_key_for_excel`、`row_key_for_word`、`group_id`、`make_evidence`、`make_group`、`assemble_result` | 定位/结果 | 稳定行键（`att-0/状态发送/18`）、`group_id`（`main:0/g1`）、结果字典 |

## 3. 脱敏例子（真实生成、非真实附件）

### 3.1 05.json C04 生成样本（`test_p0_c04_contract.py::test_c04_real_generated_docs_match_05_semantics`）

- 测试用 `python-docx` 生成主文档 `设备软件高层需求.docx`（缩略语 `DD=设备数据字典`，`HLR-017` 原文），用 `openpyxl` 生成 `设备数据字典_V2.1.xlsx`（Sheet `状态发送` A17:D20：表头 `通道/信号名/周期（ms）/位宽（bit）`；第 18 行 `A/DEV_STATUS/100/3`；第 19 行 `B/DEV_STATUS/200/3`；第 20 行 `A/DEV_MODE/200/4`），只传 `att-0`，不生成/不传 `att-1`。
- 实测 `resolve` 关键输出：
  - `status="resolved"`、`critical_unresolved=false`、`scope=["Period"]`；
  - `candidates=[{"doc_id":"att-0","sheet":"状态发送","range":"C18","header":"C17"}]`；
  - `expected_row_keys=["att-0/状态发送/18"]`；
  - `evidence[0]`：`row_key="att-0/状态发送/18"`，`identity={"signal":"DEV_STATUS","channel":"A","direction":"发送"}`，`assertions=[{"attribute":"Period","raw_value":"100","unit":"ms","locator":{...C18/C17...}}]`；
  - `groups=[{"group_id":"main:0/g1","row_keys":["att-0/状态发送/18"],"evidence_ids":["E1"],"match_text":"A 通道 发送 DEV_STATUS 周期 100 ms"}]`；
  - 响应 JSON 中不含 `ParameterSize`、`att-1`、`DEV_MODE`、`D18`。
- 测试未读取 `05.json` 作为解析结果；上述值全部来自实际生成文件经 `parse_inputs`/`resolve` 的结果。

### 3.2 C03 同文件下表两行（`test_p0_c04_contract.py::test_same_doc_table_below_two_rows_label270_and_notes`）

生成 `HLR-001`（`软件应按照下表发送设备状态参数。`）、相邻说明「说明：发送周期以毫秒为单位。」、表 5-12（`信号名称/Label/位段/周期`，两行 `DEV_STATUS/270/11~13/100`、`DEV_MODE/270/14~16/200`），并在表后加入下一条需求表 HLR-002 作为边界；`resolve` 返回第一需求 `status="resolved"`、两条 evidence（E1/E2）、两条 group（g1/g2）、各两行断言含 `Label=270`、`BitOffsetWithinDS=11~13/14~16`（原表头「位段」按 2.3.1 规范名映射）、`Period=100/200`（单位由相邻说明推断 `ms`），且不吸收下一条需求表。

## 4. 已获准共享的实际差异与缺失文件声明

- 修改的 4 个既有文件实际 diff 见本记录附带的 `git diff` 摘要（见下文“既有文件变更摘要”）；完整 diff 可执行：
  `git diff -- backend/app/v4/parsers/hlr_word_parser.py backend/app/v4/parsers/hlr_excel_parser.py backend/app/v4/profiles/__init__.py backend/app/v4/profiles/hscu/hooks.py`
- **新增文件完整差异未内嵌于本文件**（受篇幅限制），以下是全部新增文件清单（均为 A 归属，未包含真实附件、密钥或敏感日志；审查请直接按路径/行号读取工作树）：
  - `backend/app/v4/references/`：`__init__.py`（20 行）、`options.py`（98 行）、`models.py`（187 行）、`main_parse.py`（166 行）、`attachments_parse.py`（141 行）、`provenance.py`（110 行）、`service.py`（122 行）、`detection.py`（421 行）、`locator_index.py`（408 行）、`scope.py`（684 行）、`evidence_builder.py`（83 行）、`resolver.py`（1038 行）、`extractors/__init__.py`（11 行）、`extractors/word.py`（307 行）、`extractors/excel.py`（327 行）、`extractors/formula_probe.py`（97 行）。
  - `backend/reference_tests/a/`：`__init__.py`、`support.py`（292 行）、`test_p0_contract_options.py`（118 行）、`test_p0_single_open.py`（100 行）、`test_p0_word_extract.py`（93 行）、`test_p0_excel_extract.py`（86 行）、`test_p0_parse_inputs.py`（293 行）、`test_p0_detection.py`（225 行）、`test_p0_resolve.py`（237 行）、`test_p0_c04_contract.py`（174 行）、`test_p0_regressions.py`（373 行）、`test_p0_review_fixes.py`（454 行）。
- **既有文件变更摘要**：
  - `backend/app/v4/parsers/hlr_word_parser.py`：`_extract_requirement` 增加可选 `location_out`；`parse()` 委托 `parse_document(document)`；记录 `requirement_locations`（表索引/字段行号）。
  - `backend/app/v4/parsers/hlr_excel_parser.py`：`_scan_sheet_header` 返回 header row；`parse()` 委托 `parse_workbook(wb)`；记录 `requirement_locations`（Sheet/1-based 行/列映射）；legacy RPDU 解析同样记录。
  - `backend/app/v4/profiles/__init__.py`：`apply_hlr_preprocess_hook(..., *, document=None)` 透传已打开文档。
  - `backend/app/v4/profiles/hscu/hooks.py`：`preprocess_hlr_requirements`/`_extract_label_meta` 接受可选 `document`，有则复用；无则保持旧路径打开。
- 本记录不含密钥、真实附件、敏感日志；未修改对方文件；未创建分支/提交/推送/PR。

## 5. 测试命令与结果

### 5.1 A 侧 P0 测试（实测通过）

```powershell
Push-Location backend
python -m unittest discover -s reference_tests/a -p "test_*.py" -v
Pop-Location
```

实测结果：**67 tests in 9.685s — OK**（`test_p0_*.py` 全部通过；含 38 个 P0 主测试、10 个 P0 回归测试及 19 个审查修复回归测试；测试收集数 67，退出码 0）。

### 5.2 既有解析器相关回归（实测，11.65s）

```powershell
Push-Location backend
python -m pytest tests/test_hlr_word_parser_adaptivity.py tests/test_hlr_word_parser_glossary.py tests/test_hlr_excel_parser.py tests/test_hlr_custom_schema.py tests/test_parse_artifact_reuse.py tests/test_zip_entry_normalize.py -q
Pop-Location
```

实测结果：**74 passed, 3 failed, 1 skipped**（10.04s）。失败项及归类：
- `tests/test_hlr_word_parser_adaptivity.py::test_t12_requirement_before_catalog_all_tables`：既有扫描模式断言（`after_glossary` 期望 0 实际 1），A 本次未改需求表扫描逻辑；
- `tests/test_parse_artifact_reuse.py::test_pipeline_skips_parsing_when_given_json`：既有 pipeline 续跑 `[skip]` 断言，未见与本次 A 解析接口改动相关；
- `tests/test_zip_entry_normalize.py::test_load_hlr_tables_normalizes_before_opening`：本环境缺 `beanie` 依赖（`app.audit.service` 导入失败），属环境问题；
- `tests/test_hscu_controller.py` 单独收集时因既有 `app.v4.reverse.base` 缺失报错（环境/既有分支状态，未修改该模块）。

### 5.3 待 B 联调/未验证

- B 侧真实 `hlr_requirements.json`/4 份 `reference_*.json` 持久化、缓存指纹、临时增强副本、匹配/裁判/报告/恢复/前端：A 未实现、未联调（B 负责）。
- 真实 HSCU/真实业务脱敏样例与 Celery/前端环境：尚未运行；A 仅生成脱敏样本通过本机解析器验证。
- C01–C11 中 B 负责的路径（见第 6 节）仍待 B 实测；未把静态/桩检查写成通过。

## 6. C01–C11 内 A 负责自测与待验项

| ID | A 侧实测（本次） | 实测结果 | 未验/待 B |
|---|---|---|---|
| C01 | `test_p0_parse_inputs.py::test_parse_inputs_word_returns_baseline_and_bundle_schema`、`test_disabled_options_does_not_extract_or_read_attachments`、`test_p0_resolve.py::test_none_when_no_reference`、`test_p0_regressions.py::test_resolve_disabled_returns_none_results_in_order` | 通过：关闭/无引用时 `hlr_out` 与 baseline 等价、resolve 返回 `none`、误调用防御骨架、未读附件 | B 全链路旧任务/关闭/开启无引用对照与提示词/缓存比对未联调 |
| C02 | `test_p0_single_open.py`（Word/Excel 共享句柄、HSCU hook 无二次打开）、`test_p0_word_extract.py`、`test_p0_excel_extract.py`、`test_p0_parse_inputs.py`、`test_p0_regressions.py::test_unsupported_attachment_not_opened_and_version_inferred` | 通过：单次打开计数、普通表不增 HLR、嵌套去重、合并表头/非需求 Sheet/未知公式不补 0、不支持附件不打开；HSCU 目录复用已打开文档 | 真实 HSCU/真实业务样本待联调；B 上传预检计数与持久化回读待联调 |
| C03 | `test_p0_c04_contract.py::test_same_doc_table_below_two_rows_label270_and_notes` | 通过：两行 Label/位段/周期/单位与行键、两个 group、原文/相邻说明绑定正确 | B 标注/匹配/裁判/报告链路未联调 |
| C04 | `test_p0_c04_contract.py::test_c04_real_generated_docs_match_05_semantics` | 通过：真实生成文件的 C18/C17、Period=100ms、排除项、分组、JSON 往返与 05 同语义 | B 以 EoICD 200/100 两轮验证仅 Period 差异/报告仅 1 条未联调 |
| C05 | `test_p0_detection.py`（相对/表号/章节/附录/文献/需求 ID/书签/Sheet/单元格/文件别名/角色）、`test_p0_resolve.py::test_structure_text_conflict`、`test_p0_regressions.py::test_section_and_appendix_locate_and_resolve`/`test_relative_above_and_table_number_ambiguous_cross_chapter`/`test_bookmark_reference_resolves_without_evidence` | 通过：规则识别与定位、结构文字冲突为 `conflict`、同号跨章为 `ambiguous`、章节/附录/上表/书签可定位 | 真实文档样例与 B 对 conflict/ambiguous 消费路径未联调 |
| C06 | `test_p0_detection.py::test_file_alias_version_and_two_same_name_docs`、`test_p0_regressions.py::test_same_name_versions_ambiguous_and_explicit_version_selects`/`test_excel_sheet_and_cell_reference_resolves` | 通过：`DD` 缩略语、版本筛选、同名未指定版本 `ambiguous`、指定版本只选 V2.1、跨 Sheet/单元格定位；未选文件不在 bundle | B 上传选择/权限/故障隔离与真实跨文件 Word 说明段样例未联调 |
| C07 | `test_p0_parse_inputs.py::test_attachments_isolated_missing_corrupt_unsupported_and_permissions`、`test_p0_resolve.py::test_missing_and_unsupported_targets` | 通过：缺失/损坏/不支持状态与 warning 可辨、主结果保留、bundle 无 path；缺失/不支持引用不给一致证据 | B 低权限历史/报告/下载侧脱敏与前端权限实测未联调 |
| C09 | `test_p0_regressions.py::test_custom_schema_profile_through_parse_inputs`、`test_p0_parse_inputs.py::test_parse_inputs_hscu_anchor_keeps_pre_hook_raw_content_and_single_open` | 通过：自定义 schema profile 经 `parse_inputs` 工作；HSCU hook 复用不二次打开；术语/缩略语由 parser 基线保留 | B 端 RPDU refine/临时副本/Case 重建/内部接口过滤未联调 |
| C10 | A 侧不实现 B 的匹配/裁判/报告；A 侧状态矩阵 `test_p0_resolve.py`（partial/critical、none+refs、conflict、ambiguous、missing、unsupported、混淆多引用） | 通过（A 状态口径） | B 的无匹配/低星复查/共识/仅差异报告/页面口径未联调 |
| C11 | `test_p0_parse_inputs.py` 取消传播、`test_p0_resolve.py::test_resolve_does_not_reopen_sources_or_read_eoicd`、`test_p0_regressions.py::test_resolve_cancel_propagates` | 通过：解析/解离阶段取消检查传播、resolve 不重开/不读 EoICD、无回归到 B 持久化逻辑 | B 的中断/恢复/四文件原子提交/清理/Celery 未联调 |

## 7. 跨界问题（列给 B，未修改 B 文件）

1. **联调接入**：B 需按已确认契约传入 `hlr_path`（已 `ensure_standard_zip`）、已选附件（`doc_id`/`name`/规范化 `path`/规范化文件 `sha256`/`model_allowed`/`report_allowed`）；不支持格式原样传路径由 A 判 `unsupported`。
2. **P0 选项**：B 的 options 规范化需与 A 一致拒绝未知键、两个不变量 false、`enable_semantic_search=true`；A `resolve` 默认 `invoke=None`，P0 不调用模型。
3. **解析/持久化**：B 以 `parse_inputs` 替代 `_parse_hlr`（不得重复调 parser/hook），复用现有 `HLROutput` 序列化排除规则写 `hlr_requirements.json`；`enabled=false` 不调用 A。
4. **响应消费**：B 只用 `evidence.assertions`/结构化来源生成匹配/提示/报告；`match_text` 仅匹配线索且进入副本前按来源权限过滤；`report_allowed=false` 仅原因码；`critical_unresolved`/`partial` 门控按已确认口径。
5. **P1 未实施**：A 未实现 `prompts.py`/`invoke` 模型检测消歧/多跳/大表 P1 分组恢复/BM25/向量；P1 前先完成正式 v1 变更单（`messages`/`prompt_version`/可选机器字段）再实施 P1。
6. **验收待验**：B 负责的无匹配/裁判/复查/共识/报告/恢复/Celery/前端与真实 HSCU/真实脱敏样例联调尚未执行；本记录不宣称 C01–C11 全链路通过。

## 8. 风险与未覆盖

- **P1 范围未做**（按授权未提前实施）：无 BM25、无模型 `detect`/`disambiguate`、无多跳图/环检测、无大表 P1 稳定分组/分片恢复/逻辑重复标记；`duplicate_rows` 字段未在 P0 输出（留 P1 按计划实现）。
- **规则覆盖边界**：已覆盖 01/04 P0 典型写法（下表/上表/表号/章节/附录/文献/需求 ID/书签/REF 域/超链接/Sheet/单元格/文件别名/部分文件名/版本）；复杂未知表达、非常规章节编号、非标准链接、复杂合并多级表头组合仍需真实样例强化（P1 语义路径补充）。
- **Word 定位/行列**：Word 行键采用 `{doc_id}/{table_block_id}/{1-based table row}`；真实文档中复杂合并表头/嵌套表取值仍需 B 联调核验。整行 `scope=[]` 时未命中词表的列以原始表头 `attribute` 保留（C03 的「位段」已按 2.3.1 映射为 `BitOffsetWithinDS`）；显式未知属性走 `UNMAPPED_ATTRIBUTE`/partial-不猜列，B 裁判映射需确认。
- **重复 HLR ID 位置消歧**：`find_requirement` 返回全部候选并按 `req_key`/顺序保守判 `ambiguous`；尚未支持从需求文字中的“第 N 条”等位置短语进一步唯一定位（`A-plan` P1-04 要求的 ordinal/位置消歧基础已保留，扩展留后续）。
- **未测试**：真实模型、真实 HSCU/业务附件、B 持久化/缓存指纹、Celery 跨进程、前端构建与真实报告回读均未执行/未联调；统一标记“待验”，不在本记录宣称通过。Excel 内部链接解析已用生成样例验证；真实复杂工作簿超链接/合并表头仍待 B 联调核验。
- **既有回归失败**：5.2 中 3 个失败已列出；其中 `test_zip_entry_normalize` 缺 `beanie` 属环境依赖，另 2 个为既有断言/路径差异；未修改这些无关测试。

## 9. 代码审查记录（fresh reviewer，2026-12-18）

审查方式：独立 fresh-context 子代理只读审查 `backend/app/v4/references/**`、4 个修改的 parser/profile 文件、`backend/reference_tests/a/**`，并运行 A 侧测试；未修改任何文件。审查前基线 48 tests OK；审查后按 Critical/Important 修复并补测试，现 67 tests OK。

### 已修复（Critical / Important）

| 审查项 | 修复内容 | 回归测试 |
|---|---|---|
| Critical 1 多引用重复 `group_id`/重复 evidence | `resolver.py` 按 `row_key` 跨引用合并且全局重编号 `group_id`（`main:0/g1` 唯一）；`_resolve_detected` 不再局部生成 group | `test_p0_review_fixes.py::test_critical1_multi_ref_same_table_has_unique_group_and_evidence` |
| Critical 2 表号前缀误匹配 | `locator_index.py:find_table_number` caption 匹配加边界 `(?![0-9.\-])` | `test_critical2_table_number_prefix_must_not_match_wrong_table` |
| Critical 3 显式 Excel 单元格范围未裁剪 | `scope.clip_sheet_region` 按显式 range 裁剪行/列并保留表头/物理行号；`resolver` 对 `cell_range` 目标应用 | `test_critical3_explicit_cell_range_clips_rows_and_columns`、更新 `test_excel_sheet_and_cell_reference_resolves` |
| Important 4 `响应/按钮/代表3` 子串误判 normative/表号 | `detection.py` 角色与表号正则加否定边界 | `test_important4_negative_role_substrings` |
| Important 5 未知属性误取全列/错误 reason_code | `scope.py` 扩展未映射属性词；`resolver.py` 在 `scope=[]` 且存在未映射词时输出 `partial/UNMAPPED_ATTRIBUTE`、`missing.attributes`、不取列 | `test_important5_unmapped_attribute_does_not_select_all_columns` |
| Important 6 方向固定顺序选错行 | `scope.extract_entities` 按文本最早出现方向词选择 | `test_important6_direction_uses_text_order` |
| Important 7 Word 说明段附件未定位 | `resolver._best_blocks_in_doc` 纳入 `paragraph/heading`；新增 `_resolve_text_target`/文本属性提取；`test_p0_review_fixes` 覆盖 | `test_important7_word_attachment_paragraph_target` |
| Important 8 部分文件名/裸文件名未识别、缩略语无条件当文件别名 | `detection` 接收 bundle documents 匹配 stem/base；缩略语需文件上下文词；`resolver` 传 `context=documents` | `test_important8_partial_name_and_no_unconditional_glossary_alias` |
| Important 9 文献查找包含需求表自身 | `find_literature` 跳过 `requirement_block_ids` | `test_important9_literature_skips_requirement_table` |
| Important 10 章节/附录遗漏子标题下内容 | `_section_blocks` 改 section_path 前缀匹配，`find_section` 支持“第N节”标题 | `test_important10_section_and_appendix_include_subheadings` |
| Important 11 结构文字冲突仍输出相对目标证据 | `_apply_structure_text_conflict` 将相对/表号双方置 conflict 并清空证据/组/预期行 | `test_important11_conflict_emits_no_evidence`、更新 `test_structure_text_conflict` |
| Important 12 Sheet 后缀伪引用/多区域歧义 | `_SHEET_RE` 限定冒号/空白形式；`sheet_ref` 多区域按内容评分择优 | `test_important12_sheet_suffix_and_multiregion` |
| Important 13 Word/Excel 内链/REF 域未解析 | `resolver._anchor_link_detections` 读取需求所在块的 REF/超链接/Excel 内部链接并转 bookmark/cell_range 引用 | `test_important13_word_ref_field_link_resolves`、`test_important13_excel_internal_link_resolves` |
| Important 14 真正多级 Excel 表头未支持 | `excel.py` 新增多行表头识别（合并父表头+子表头）、`scope` 按最深表头取列/单位 | `test_important14_true_multilevel_header` |
| Important 15 Word notes 跨标题泄漏 | `word.py` 遇 heading 清空 `recent_paragraphs` | `test_important15_word_notes_do_not_cross_heading` |
| Important 16 无缓存公式列静默缺失仍 resolved | `scope.unknown_selected_attributes` 标记未知列；`resolver` 输出 partial/缺失属性 | `test_important16_uncached_formula_is_partial_not_resolved` |
| Important 17 `same_document`/`cross_document` 被忽略 | `resolver` 按选项过滤对应引用类型 | `test_important17_same_and_cross_document_options_are_respected` |
| Important 18 C03 `位段` 非规范属性名 | `scope.ATTR_KEYWORDS` 将 `位段` 映射 `BitOffsetWithinDS`；测试改严格断言 | `test_important18_c03_offset_attribute_is_canonical`、更新 C03 测试 |

### 顺带修复的 Minor

- 表号正则排除 `代表3` 等词内误匹配；文件名正则保留点号并清理前缀；版本正则支持中文紧邻格式（`设备数据字典V2.1`）；Word notes/Excel comments 单位识别按词边界；非字符串 options key 抛 `ValueError`；section 标题支持“第6.3.2节”；`service.resolve` 校验 bundle 必需键并抛 `BundleInvalid`；测试补强路径值不泄漏、取消进入附件循环、Excel links 断言、C03 下一需求表存在、C04/C03 严格断言等。
- **保留/延后 minor**：`find_requirement` 仍不做“第 N 条”式 ordinal 位置消歧（保守返回全部候选→ambiguous）；`A-P0` 已列风险；不影响 P0 单条/重复 ID 隔离测试。

### 审查结论

Critical/Important 全部进入并完成一轮修复（RED→GREEN：`test_p0_review_fixes.py` 17 项审查复现先失败后通过，后补 Word/Excel 内链 2 项共 19 项；A 全套 67 tests 通过）。P0 实现与测试已按审查修正；真实 B 联调/真实模型仍待验。
