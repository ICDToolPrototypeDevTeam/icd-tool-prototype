# A 对 B-P0.md 的静态交叉审查回复

- **回复版本**：v0.1（2026-12-18）
- **审查对象**：`B-P0.md`（B《B-P0 实施交付与自审材料》，对应 `B-plan.md` v0.2；工程 V4.1.2，共同基线 `747bced7d505c4b050b80d2fefd0c6a497728776`）
- **对照材料**：`A-P0.md` v0.2、A 当前 `backend/app/v4/references/**` 源码、`ref/01.md`、`ref/04.md`、`ref/05.json`、C01–C11
- **审查边界**：本次仅做静态交叉检查；A 工作区没有 `backend/app/v4/reference_integration/**`、`backend/reference_tests/b/**`、`backend/reference_tests/integration/**`，未运行 B 的 91 个测试，也未运行 A+B 联调；以下不是运行结果。A 工作区现已存在可运行的真实 `app.v4.references.service.parse_inputs/resolve` 与 67 项 A 侧测试，B-P0 中“A 模块不存在”为 B 当时工作区状态，请把 A 文件同步到同一工程后补 B-P0-8 联调。

## 一、需要 B 优先修复的问题

### B-1（Critical）无引用效果的 HLR 在同任务存在其他引用效果时丢失 case/裁判/共识结果

- **文件/函数**：`backend/app/v4/reference_integration/aggregate.py` → `aggregate_reference_stage()`（`unit_case_map` 构建及 `if not has_effect:` 分支）
- **原因**：B 只按 case 的 `hlr_requirement.reference_context["unit_key"]` 建立 `unit_case_map`。当任务中至少一条 HLR 有引用效果时，`pipeline` 只给有 effect 的单元注入 `reference_context`；无 effect 单元（如 `status="none"`、无 refs）的 case 没有该 context，查不到 `old_case`。非 effect 分支只 `append(new_match_results)`，没有把该单元的 `cases`/`multi_out`/`consensus_out` 加回合并输出。
- **可复现反例**：同一任务两条 HLR 都匹配：`main:0` 有 resolved 引用并生成 group；`main:1` 的 A 结果为 `status="none"`、`refs=[]`（模拟 C01 无引用需求）。调用 `aggregate_reference_stage()` 后，`merged.cases`、`merged.multi_out.results`、`merged.consensus_out.results` 只有 `main:0` 的 case；`main:1` 在 match 输出中仍存在但无对应 case/裁判/共识，导致单模型/共识/Excel 报告漏掉该需求，且 `multi_out.total_cases` 与 `match_output.total_hlr` 不一致。
- **建议修复**：对无 effect 单元按 unit 顺序或 `internal_key` 回退匹配其原 case（或让 pipeline 为所有 unit 建立可对齐映射）；保证 `match_output`、`cases`、`multi_out`、`consensus_out` 对原需求数量一致；补“有 effect + 无 effect 混合任务”回归测试。**责任人：B**。

### B-2（Critical）A 的 `partial` 已确认证据被 B 丢弃

- **文件/函数**：`backend/app/v4/reference_integration/units.py` → `_build_unit_context()`（只处理 `if status == "resolved":`，`partial` 引用进入 `else` 仅加 gap）
- **原因**：A/01 约定 `partial` 只激活已确认部分、同时列出缺失项；A `resolve` 在部分属性/行已确认时可返回 `ref.status="partial"` 且带 `evidence_ids`/`evidence`。B 对非 `resolved` 的 ref 不调用 `process_evidence`，导致已确认的 `model/report` 约束为空，只在 context/model/report gaps 中记录 `PARTIAL_MISSING_ATTRIBUTES` 之类的缺口。
- **可复现反例**：A 返回 `results[0]`：`status="partial"`, `critical_unresolved=true`, `refs=[{status:"partial", role:"normative", evidence_ids:["E1"], scope:["Period"], reason_code:"PARTIAL_MISSING_ATTRIBUTES"}]`, `evidence=[{evidence_id:"E1", row_key:"att-0/状态发送/18", assertions:[{attribute:"Period", raw_value:"100", unit:"ms", locator:{doc_id:"att-0",sheet:"状态发送",range:"C18",header:"C17"}}]}]`。B `build_reference_units()` 生成的 context 中 `model.normative=[]`、`report.normative=[]`，`match_content` 不含 `Period=100 ms`，匹配/裁判看不到已确认部分。
- **建议修复**：对 `role="normative"`、`status="partial"` 且含已确认 `evidence`/`evidence_ids` 的 ref，先按权限投影已确认 evidence，再追加缺失项/未决 gap；补 partial-with-evidence 的 B 单元与门控回归测试。**责任人：B**。

### B-3（Important）Word 证据行列定位在 B 报告投影中丢失

- **文件/函数**：`backend/app/v4/reference_integration/units.py` → `_source_dict()`；`report_view.py` → `_render_location()`
- **原因**：A Word assertion locator 提供 `{doc_id, block_id, table_index, row, col, header_row, header_col}`；B `_source_dict` 只保留 `block_id` 等少数字段，`_render_location` 对 Word 只渲染到“块 <block_id>”，不输出具体 `row/col/header_row/header_col`。
- **可复现反例**：A C03 Word 证据 `locator={doc_id:"main", block_id:"main:T2", table_index:2, row:2, col:2, header_row:1, header_col:2}` 经 B `build_reference_notes()` → `format_report_note()` 后来源仅显示 `…/块 main:T2`，无法从报告反查第 2 行第 2 列及表头位置，C03/C05 来源可回查性受损。
- **建议修复**：`_source_dict` 保留 `table_index/row/col/header_row/header_col`，`_render_location` 增加 Word 行列/表头显示格式；补 Word 证据报告回读断言。**责任人：B**（A 已提供这些字段，不需要 A 改证据结构）。

## 二、需要 A/B 对齐或进一步处理的问题

### B-4（Important，A/B 对齐）bundle `versions` 字段形状不一致，影响指纹字段完整性

- **文件/函数**：A `backend/app/v4/references/service.py::_bundle`（以及 `__init__.py` 版本常量）；B `backend/app/v4/reference_integration/store.py::_parse_versions`/`build_parse_fingerprint`
- **现状**：A 实测 bundle 为顶层 `schema_version:"1"` + `versions:{"parse":"1","resolve":"1","prompt":"1"}`；B-P0 §3.7.3 示例与 `_parse_versions` 期望 `versions` 内包含 `schema_version`/`parse_version`/`resolve_version`/`prompt_version`。B 按当前代码处理 A bundle 时 `bundle_schema_version=None`，`parse_meta.bundle_versions` 缺少 schema version；若 B 后续加严格校验/对账会失败，且指纹语义与 B 自己文档示例不一致。
- **可复现反例**：将 A C04 实测 bundle（`schema_version:"1"`, `versions:{"parse":"1","resolve":"1","prompt":"1"}`）交给 B `store.build_parse_fingerprint(..., bundle_versions=bundle["versions"])`，B `_parse_versions` 返回的 `bundle_schema_version` 为 `None`，`parse_meta.bundle_versions` 不含 `schema_version`。
- **建议**：A 在 `versions` 增加兼容键（如 `schema_version`、`parse_version`/`resolve_version`/`prompt_version` 别名，保留现有键）**或** B 明确从 `bundle["schema_version"]` 读取并在示例/测试中固定；双方在 B-P0-8 前补契约断言。**责任人：A + B**（A 可调整自己的 bundle 输出；B 同步 `_parse_versions`/示例/测试）。

### B-5（Important）非标准 ZIP 主文档规范化副本名进入 B 报告来源显示

- **文件/函数**：B `backend/app/v4/reference_integration/resolution.py`（`_effective_main` 传 `service_path`）+ `units.py::_build_permission_map` / `report_view.py`；A `references/main_parse.py::parse_main_document`
- **反例**：主文档 `设备软件高层需求.docx` 经 `ensure_standard_zip` 生成 `*_normalized.docx` 工作副本后，B 将副本路径交给 A；A `DocumentInfo.name` 取 `hlr_path.name`，bundle 的 `documents[0].name` 为规范化副本名；B `build_reference_units` 未接收 `main_snapshot.name`，报告来源可能显示副本名而非原始 `main_snapshot.name`。
- **建议**：B 在 `units`/`report_view` 中用 `main_snapshot.name` 覆盖主文档显示名（或通过 `build_reference_units`/bundle 补充主文档原始显示名）；A 可保留现有路径取 name 语义（A 无法知道原始上传名，除非 B 通过接口传入）。**责任人：B**。

### B-6（需确认）启用但所有需求无引用时仍写四份引用产物和 `reference_summary.enabled=true`

- **文件/函数**：B `resolution.py::run_reference_stage`、`pipeline.py`、`runner.py` 的 `reference_summary` 汇总；对照 C01
- **反例**：启用引用、A `resolve` 返回全部 `status="none"`/`refs=[]`；B 仍以 `resolution_state="complete"` 写四份 `reference_*.json`，`pipeline` 末尾以 `{"enabled": True}` + notes 生成 `reference_summary` 写入 `job.result`（计数 0）。若 C01 要求“开启但无引用”严格保持旧产物/旧页面形状，需确认是否应跳过四份引用文件与页面摘要；B-P0 中相关表述需与代码一致。
- **建议**：B 对照 `A-plan`/04 C01 明确口径并补 C01 三组对照测试；A 侧不写文件，无额外改动。**责任人：B（确认后按共识收口）**。

### B-7（证据完整性）`reference_evidence.json` 的 ref candidates 丢失定位字段

- **文件/函数**：B `resolution.py::_safe_ref` / `_build_evidence_view`
- **反例**：A C04 candidate `{doc_id:"att-0", sheet:"状态发送", range:"C18", header:"C17"}` 经 B `_safe_ref` 后只保留 `doc_id/evidence_ids/row_key/ref_id`，`reference_evidence.json` 中该候选只剩 `{"doc_id":"att-0"}`；虽然 `evidence[].assertions.locator` 仍保留 C18/C17，但若恢复/对账/审计只读 `reference_evidence.json` 会丢失候选定位（尤其无法区分 A 的 C18/D18、Word 行列）。
- **建议**：B 在 `_safe_ref` 中保留 A 候选 locator 或明确以 `evidence[].assertions.locator` 作为唯一恢复定位来源并在测试中固定；至少补 C04 C18/C17 与 Word C03 行列的 evidence_view 断言。**责任人：B**。

## 三、已对齐/未发现阻断的接口与待联调范围

- A/B 两个入口签名、A `HLROutput`/`bundle.anchors` 基本字段、A `refs/evidence/groups/expected_row_keys`、B `_validate_resolution_alignment`、B `units` 的 `req_key`/`unit_key`/权限/`group` 消费方向基本能对上；A 的 `resolve` 不重开、不读 EoICD，B P0 `invoke=None` 一致。
- C04 的 A 实测输出（`main:0`、`HLR-017`、`Period=100 ms`、`att-0/状态发送/C18/C17`、`main:0/g1`）与 B 替身测试的 C04 消费字段一致；但 B-P0-8 真实 A 集成测试未创建，A 模块在 B 工作区缺失，因此 **C04/C03/C06/C07/C09/C10/C11 的真实 A 联调均未执行**，不能以 B 的 91 个替身测试视为联调通过。
- C01–C11 责任边界：C02/C05 的 A 自测已在 A 工作区通过（67 tests OK）；B 的 B-P0-8 集成、真实 A 模块、真实 Word/Excel 样本、Celery 路径、真实模型与浏览器人工验证均仍待验；请 B 在收到 A 文件后补 `backend/reference_tests/integration/` 并联合复核本回复 B-1～B-7。

**A 侧动作**：本回复不改 B 文件；B-4 中 A 可配合在 `references/service.py::_bundle` 的 `versions` 增加兼容键并补 A 测试，待双方确认后实施。其余 B-1/B-2/B-3/B-5/B-6/B-7 由 B 在其负责文件修复并复测后，再与 A 做真实联调。
