# 角色 A 设计与实施计划：反向引用解析与证据增强

- **计划版本**：v0.2（2026-12-18，按 A/B 共识修订；前版 v0.1 2026-12-17）
- **角色**：A（负责人；文档一次解析、引用定位、消歧、证据与分组、A 侧验收）
- **当前状态**：仅设计与计划，已吸收 `待确认问题清单-B反馈记录-v0.1.md`（2026-12-18）的双方确认结果；未改业务代码、未改测试、未实施、未验证；未执行任何 Git 写操作。
- **基线**：B 基线为 `main @ 747bced7d505c4b050b80d2fefd0c6a497728776`（`VERSION=4.1.2`）；经用户确认，A 当前 `x-x` 分支与 B 分支基线一致，P0 以同一基线提交为准（B 不主动切换分支）。
- **适用范围**：`ref/方案.md` 第十三节 P0（1–3）和 P1（1–5）；仅反向、仅 `.docx`/`.xlsx`。P2（PDF/OCR/专门证据界面）与第五节优先级 P2（精确检索）的区分见 01.md，本计划做精确检索，不做向量后端。
- **依据文件（只读）**：`CLAUDE.md`、`.claude/rules/context-rules.md`、`docs/development/reverse-pair/00-分工说明.md`、`ref/通用规则.md`、`ref/A.md`、`ref/B.md`、`ref/01.md`、`ref/04.md`、`ref/05.json`、`ref/方案.md` 全文，以及下列真实源码。
- **已读真实源码**：`backend/app/v4/parsers/{hlr_parser_factory,hlr_parser_base,hlr_word_parser,hlr_excel_parser,glossary_tables,hlr_schema}.py`；`backend/app/v4/profiles/__init__.py`、`profiles/hscu/hooks.py`；`backend/app/v4/models.py`；`backend/app/v4/pipeline.py`（`_parse_hlr`、`run_reverse_pipeline`）；`backend/app/v4/matching/glossary_index.py`；`backend/app/api/v4/runner.py`（`_reuse_parse_inputs`、`run_v4_pipeline_thread`、`build_reverse_run_kwargs`、`launch_v4_pipeline`）；`backend/app/api/v4/coverage.py` 反向上传入口与附件存储；`backend/app/v4/profiles/*/hooks.py` 现状；`backend/tests/` 相关既有测试文件名。

## 0. 技能使用记录与基线核查

### 0.1 Superpowers 实际使用情况

| 技能 | 是否实际调用 | 实际使用位置 | 说明 |
|---|---|---|---|
| `superpowers:using-superpowers` | 是（本会话通过 Skill 工具加载并核对当前版本 7.0.2） | 开始时 | 确认先调技能、再读上下文；未派子代理、未使用 worktree |
| `superpowers:brainstorming` | 是（通过 Skill 工具加载） | 设计阶段 | 按“先看现状→列方案→设计写给 builder→确认后再计划”的流程处理；因用户指令要求本步直接产出单份计划文件，未另存 `docs/superpowers/specs/`；无视觉伴侣需求 |
| `superpowers:writing-plans` | 是（通过 Skill 工具加载） | 计划阶段 | 按其任务结构（文件、接口、先失败测试、验证命令、任务粒度）编写；按用户指令把设计/步骤/验收合并为 `docs/development/reverse-work/A/A-plan.md`，未另存 `docs/superpowers/plans/` |

没有伪造技能使用记录。v0.1 曾按技能要求在设计与计划确认点暂停；v0.2 已按双方确认结果（B 反馈记录 v0.1 与用户确认的分支基线一致）更新本计划，仍只做计划，不开始 P0 编码。

### 0.2 基线核查与差异（当前真实工程）

1. **规则入口差异**：仓库根目录没有 `AGENTS.md`，也没有 `.Codex/rules/` 目录（已用 `ls` 核实）；实际存在 `CLAUDE.md` 与 `.claude/rules/{context-rules,debug-rules,documentation-rules}.md`。本计划按用户本轮明确指令使用 `CLAUDE.md` + `.claude/rules/context-rules.md`，与 `通用规则.md` 的“缺指定文件时说明缺失并参考 `.claude/rules/` 同名文件”一致。
2. **目标目录现状**：计划阶段未创建业务目录；`backend/app/v4/references/`、`backend/reference_tests/a/` 将在实施阶段创建。父级 `backend/reference_tests/__init__.py`、`b/`、`integration/` 由 B 创建；A 只创建/修改 `a/` 下文件。
3. **解析器现状**：`HLRWordParser.parse()`（`hlr_word_parser.py:231`）内部 `Document(str(self.source_path))` 打开一次后返回 `HLROutput`，不暴露文档对象；`HLRExcelParser.parse()`（`hlr_excel_parser.py:217`）内部 `openpyxl.load_workbook(..., data_only=True)` 打开一次后返回，且 `_scan_sheet_header`（`:122`）不暴露数据行号；两者都不记录每条 HLR 在源表中的定位。
4. **HSCU 第二次打开**：`profiles/hscu/hooks.py:343` 的 `_extract_label_meta` 在 `auto_parse_hlr_table_0` 开启时会重新 `Document(str(p))`；`profiles/__init__.py:74` 的 `apply_hlr_preprocess_hook` 只传 `(profile, hlr_out)`，没有文档对象参数。这是 C02/C09 要消除的“重开”。
5. **预处理前原文未保留**：`pipeline._parse_hlr`（`pipeline.py:208`）先解析、再临时把 `source_file` 设为完整路径调 hook、恢复 basename 后写 `hlr_requirements.json`；`HLROutput` 中没有 hook 前原文位置。A 需在 `parse_inputs` 中于 hook 前快照原始 `content`，写入 bundle anchors，`HLROutput` 仍返回 hook 后基线。
6. **附件现状**：`coverage.py:348-362` 的 `attachment_files` 仅存储、不入管线（`:495-511` 只记录 `path`/`name`/`size`），`runner.py:839` 的 `launch_v4_pipeline` 只把 `attachment_files` 快照到 manifest；没有 `doc_id`、`sha256`、`model_allowed`、`report_allowed`。这些字段与逐附件选择由 B 实现，A 只按 01.md 契约接收。
7. **Excel 公式缓存探测**：实测当前环境 `openpyxl.load_workbook(data_only=True)` 读取无缓存公式单元格返回 `value=None, data_type='n'`，与空单元格不可区分。因此 A 需在不第二次 `load_workbook` 的前提下，从同一 `.xlsx` 的 sheet XML 探测“有 `<f>` 无 `<v>`”的单元格并标记为未知值（不写 0、不补值）。
8. **续跑/缓存现状**：`runner._reuse_parse_inputs`（`runner.py:514`）续跑时复用已落盘 `hlr_requirements.json`/`eoicd_requirements.json`；`resolve` 必须只依赖 `hlr_out` 与 bundle，不重开源文件。
9. **其他基线**：`backend/app/v4/references/` 命名未被占用；`python-docx`、`openpyxl`、`pydantic` 已是现有依赖；现有测试框架为 pytest（`backend/tests/`），04.md 要求的新目录使用 Python 标准库 `unittest`，A 将按 `unittest` 编写，不引入新依赖。
10. **双方确认的基线**：B 为 `main @ 747bced7d505c4b050b80d2fefd0c6a497728776`，`VERSION=4.1.2`；用户确认 A 的 `x-x` 与 B 基线相同，P0 冻结于同一提交；后续如出现差异先列出并当面确认。技术栈中 B 计划标注 Python 3.12，A 按当前工程实际运行环境与现有依赖为准。

---

## 1. 角色交接（先按 A 角色说清）

### 1.1 A 要修改 / 新增的文件（均在 01.md 分配给 A 的范围）

| 路径 | 操作 | 责任 |
|---|---|---|
| `backend/app/v4/references/`（整目录） | 新增 | 唯一业务实现位置：入口、选项/模型、主文档/附件采集、Word/Excel 提取器、规则识别、定位、范围、证据、分组、P1 检索/语义/多跳、`prompts.py` 提示词与版本常量 |
| `backend/app/v4/parsers/hlr_word_parser.py` | 修改（最小增量） | 增加 `parse_document(document)`、`requirement_locations`；原 `parse()` 行为不变 |
| `backend/app/v4/parsers/hlr_excel_parser.py` | 修改（最小增量） | 增加 `parse_workbook(workbook)`、`requirement_locations`、行号；原 `parse()` 行为不变 |
| `backend/app/v4/parsers/hlr_parser_factory.py` | 原则上不改 | `create_hlr_parser` 沿用；若需要按句柄创建仅在计划确认后最小调整 |
| `backend/app/v4/profiles/__init__.py` | 修改（最小增量） | `apply_hlr_preprocess_hook(profile, hlr_out, *, document=None)` 向下传递已打开文档；旧调用不变 |
| `backend/app/v4/profiles/hscu/hooks.py` | 修改（最小增量） | `preprocess_hlr_requirements` / `_extract_label_meta` 接受可选 `document`，有则复用、无则按旧路径打开 |
| `backend/reference_tests/a/` | 新增 | A 的 unitest 测试、样本生成器、fake invoke、计数探针；A 只创建/修改 `a/` 下文件，`backend/reference_tests/__init__.py` 与 `b/`、`integration/` 由 B 创建，不重复改同一路径 |
| `docs/development/reverse-work/A/` | 新增 | 只有本计划与后续 A-P0.md/A-P1.md；不放运行依赖 |

A **不写**：`backend/app/v4/pipeline.py`、`models.py`、`config.py`、`reference_integration/`、`matching/`、`refine/`、`comparison/`、`prompts/`、`reporting/`、`doc_generators/`、`backend/app/api/v4/`、`frontend/`、`backend/reference_tests/b/`、`backend/reference_tests/integration/`、正式文档。需要 B 改动时直接列改动请求。

### 1.2 B 负责什么（A 只消费其输入/约束）

1. 运行开关（默认关闭）、逐附件选择与上传/API/前端、密级/权限校验、统一路径与 ZIP 规范化；启用时要求显式 `controller_profile`（沿用现有白名单，`fsecu` 本轮不放开），C02 有效解析不计上传预检。对主文档和已选支持附件执行 `ensure_standard_zip` 并生成规范化工作副本（原件保留），`sha256` 按规范化后实际解析文件计算；不支持格式（如 `.pdf`）不归一化、原样传入由 A 判 `unsupported` 且不打开；为每项生成稳定 `doc_id`（主文档固定 `main`，附件 `att-{index}`，不按原名作唯一键）、`model_allowed`、`report_allowed`，未选附件不传 A。
2. 启用时用 `parse_inputs` 替代原 HLR 解析调用（不再重复调用解析器或 hook），负责 `hlr_requirements.json` 及 4 份 `reference_*.json` 的持久化/原子提交/清理/续跑校验；写入时保留原需求、报告不被增强文字覆盖。
3. 在 Step 2 标注前调用 `resolve`，构造临时增强副本，在 classify/trace/match/refine/RPDU/术语命中/裁判/复查/共识/报告之间传递同源证据与范围，提供 `invoke`（权限、模型客户端、限流、超时、用量、缓存、降级；非取消失败返回 `{"error_code","retryable"}`，取消透传 `JobCancelled`）与 `check_cancel`。
4. P1 的大表分组运行与恢复、按原 HLR 汇总、内部稳定键防覆盖、缓存/指纹、跨进程（Celery）与报告展示、C08/C10/C11/C16 用例。
5. B 不依赖 A 自由文本决定权限：只使用 `evidence.assertions` 与机器可读的 `doc_id`/`row_key`/`evidence_id`/`ref_id`/原因码生成下游文本；无法关联来源的 `match_text` 不使用。

### 1.3 两个调用入口（A 唯一公共接口，位于 `app.v4.references.service`）

```python
parse_inputs(
    *,
    hlr_path: Path,                 # B 已归一化的可读路径（.docx 或 .xlsx，支持格式）
    profile: ControllerProfile,     # 已加载且已应用自定义样式的 profile（含 hook 配置）
    attachments: list[dict],        # 已批准且已选择的附件；每项至少含
                                    # doc_id, name, path, sha256, model_allowed, report_allowed
                                    # 支持格式传规范化路径与规范化文件 sha256；不支持格式原样传路径
    options: dict,                  # 方案 10.1 选项；缺省用默认值
    check_cancel: Callable[[], None],
) -> tuple[HLROutput, dict]         # 返回原 HLROutput（hook 后基线）+ 可 JSON 序列化 bundle
```

```python
resolve(
    *,
    hlr_out: HLROutput,             # 与 hlr_requirements.json 同语义的现有模型
    bundle: dict,                   # parse_inputs 返回的 bundle；只读、不重开源文件
    options: dict,
    invoke: Callable[..., dict] | None = None,  # P0 为 None；P1 为 B 的受控模型回调
    check_cancel: Callable[[], None],
) -> dict                           # 结构同 05.json response（schema_version/results/warnings）
```

**交接时序（B 侧）**：

```text
B 校验开关/权限/路径并选附件
  → parse_inputs(hlr_path, profile, attachments, options, check_cancel)
  → (hlr_out, bundle)
  → B 落盘 hlr_requirements.json + reference_document_blocks.json（含 bundle）
  → resolve(hlr_out, bundle, options, invoke, check_cancel)
  → response 字典（同 05.json response 结构）
  → B 校验 schema_version、写 reference_resolution/evidence/statistics
  → B 在 label_hlrs 前构造临时增强副本（原需求/报告不改写）
  → 现有 label/classify/match/refine/裁判/复查/共识/报告继续
```

**接口口径要点**：

- **options（已确认）**：键与默认值按 01.md：`enabled=false`, `same_document=true`, `cross_document=true`, `enable_rule_detection=true`, `enable_llm_detection=true`, `enable_semantic_search=false`, `max_reference_depth=3`, `max_candidate_blocks=10`, `enable_evidence_validation=true`, `preserve_original_content=true`。未知键一律严格拒绝（仅作用于新 `reference_options`，旧 manifest 缺省字段保持关闭兼容）；`enable_evidence_validation=false` 与 `preserve_original_content=false` 一样拒绝；`enable_semantic_search=true` 在无向量后端时统一拒绝（`normalize_options` 抛 `ValueError`，B 返回 422/明确不支持，不保留“warning 后继续”，A 测试不得宣称支持向量）；`enabled=false` 且显式权限 `true` 由 B 返回 422。P0 不调用 `invoke`（即使 B 传入非空 `invoke` 也不调用），模型消解从 P1 才开始。
- **启用 profile 与 C02 口径（已确认）**：启用引用时要求显式 `controller_profile`，沿用现有允许白名单（含 HSCU；`fsecu` 本轮不放开）；上传时 `coverage._detect_system_type` 的预读与“有效解析”分开计数，C02 有效解析仅指 `parse_inputs` 内主文档/已选附件解析。
- **附件与路径（已确认）**：B 对主文档和已选支持附件执行 `ensure_standard_zip` 并生成规范化工作副本（原件保留），`sha256` 按规范化后实际解析文件计算；A 不二次归一化、原样回显 `sha256`。已选但不支持的格式（如 `.pdf`）由 B 原样传路径、不做归一化，A 在打开前按扩展名/格式判定 `unsupported`/warning、不调用不支持的解析器、不计解析打开。`attachments[].path` 只在进程内使用，绝不写入 bundle、警告、日志或响应；bundle 中 `documents` 只保留 `doc_id`、`name`、`role`、`format`、`version`、`summary`、`status`、`sha256`、权限布尔值与 sheets 等元数据。
- **版本常量（已确认）**：A 在 `references/__init__.py` 提供 `SCHEMA_VERSION="1"`、`PARSE_VERSION`、`RESOLVE_VERSION`、`PROMPT_VERSION`；bundle 顶层可选 `versions: {"schema_version": "1", "parse": ..., "resolve": ..., "prompt": ...}` 与顶层 `schema_version` 一同说明（B 互审后冻结：保留短键 `parse/resolve/prompt`，增补 `schema_version`；P0 先提供解析/消解版本；P1 提示词版本随实现补齐），B 写入 `parse_meta` 与指纹；05 response 的必填字段不变。
- **权限与机器可读来源（已确认）**：A 照常解析已选但 `model_allowed=false`/`report_allowed=false` 的文件并返回内部证据与 `doc_id`；B 负责匹配副本、提示词、报告、日志、下载侧统一裁剪/脱敏，`report_allowed=false` 仅安全原因码与人工确认提示；主文档 `main` 沿用现有 HLR 可送模型策略。B 不依赖 A 自由文本判权限，也不直接输出原始 `match_text`/`reason`；A 为 `groups`/`match_text`/`reason` 中下游可能使用的部分提供机器可读来源：`groups[].evidence_ids`/`row_keys`、`evidence[].doc_id`/`row_key`、`refs[].candidates[].doc_id`/`evidence_ids`、结构化 `reason_code`/`missing` 与 `warnings[].code`/`doc_id`/`row_key`；`match_text` 只由对应 `evidence_ids`/`row_keys` 派生，无来源文本 B 不使用。
- `invoke(*, purpose, payload, source_doc_ids) -> dict`（P1 已确认）：P0 传 `None`；P1 至少支持 `purpose="detect"` 与 `"disambiguate"`。05.json 的 `{"text": ...}` / `{"text": ..., "candidates": [...]}` 保留为逻辑输入/输出示例；A 在 payload 中增加其设计的 `messages` 与 `prompt_version`（提示词与版本在 `references/prompts.py` 内，B 不导入、不重写提示词，只校验形状/大小/来源权限后不透明转发），该传输扩展走正式 v1 变更单并补两侧失败用例；A 可随 payload 提供温度/`max_tokens` 建议。B 非取消失败返回 `{"error_code": ..., "retryable": ...}`（安全原因码，无堆栈/受限内容），A 识别后按证据不足降级、不伪造证据；`JobCancelled` 原样传播；`source_doc_ids` 仅限本次已选且 `model_allowed=true` 的来源（`main` 沿用现有策略），A 保证 payload 只由声明来源构造，B 对未授权/未选 ID 硬拒绝且不调模型。缓存 key 由 B 纳入 `prompt_version`、provider/model、参数、payload 摘要与来源摘要。
- `check_cancel()` 按现有取消异常向上传播（A 不吞、不转换）；`resolve` 不再次打开任何文件，不读 EoICD，也不读取 B 的四份 `reference_*.json`。
- `parse_inputs` 的返回值与现有 `_parse_hlr` 语义一致：`source_file` 保持 basename；hook 恰好执行一次并原地改写 `content`；若 `hlr_out` 的 `parse_warnings`/`terms` 为空由 B 沿用现有序列化排除规则。`enabled=false` 误调用时 A 防御性只解析主文档一次、不读附件、返回空 blocks/anchors 骨架且不抛错。

### 1.4 05.json 样例如何衔接（C04 推演）

1. **主文档**：B 生成/上传 Word `设备软件高层需求.docx`，解析出 `HLR-017`，原文 `软件应按 DD 文件中 A 通道设备状态的周期发送 DEV_STATUS。`，缩略语表含 `DD = 设备数据字典`。`parse_inputs` 返回的 `HLROutput.requirements[0]` 为 `HLR-017`；bundle 的 `anchors` 含 `{req_key:"main:0", hlr_id:"HLR-017", ordinal:0, raw_content:"软件应按 DD 文件中 A 通道设备状态的周期发送 DEV_STATUS。", locator:{doc_id:"main", format:"docx", table_index:..., row:..., ...}}`。
2. **附件**：`attachments` 只含已选 `att-0`（`设备数据字典_V2.1.xlsx`，`doc_id="att-0"`, `model_allowed=true`, `report_allowed=true`）；`att-1`（V1.0）未选，B 不传入，A 不读其正文。`parse_inputs` 用 `openpyxl.load_workbook(..., data_only=True)` 打开 `att-0` **一次**，提取 Sheet「状态发送」区域 `A17:D20`：第 17 行表头 `通道 | 信号名 | 周期（ms） | 位宽（bit）`；第 18 行 `A | DEV_STATUS | 100 | 3`；第 19 行 `B | DEV_STATUS | 200 | 3`；第 20 行 `A | DEV_MODE | 200 | 4`。区域块写入 bundle，表头单位分别解析为 `ms`、`bit`。
3. **`resolve` 推演**：
   - 规则识别命中文件别名引用（`DD` 经 `hlr_out.glossary` 扩展为「设备数据字典」），结合附件名/Sheet 名/内容定位目标 `att-0` 的「状态发送」区域。
   - 要求实体：信号 `DEV_STATUS`、通道 `A`、方向 `发送`（出现在「状态发送」）；属性范围：`周期` → 规范属性 `Period`。
   - 行筛选：只选第 18 行（排除 B 通道第 19 行、DEV_MODE 第 20 行、以及 D18 位宽列）；列筛选：只选第 C 列「周期（ms）」，取 `C18`，表头 `C17`，原值 `"100"`，单位 `"ms"`。
   - 输出与 `05.json.response` 同语义：`status:"resolved"`, `scope:["Period"]`, `candidates:[{doc_id:"att-0", sheet:"状态发送", range:"C18", header:"C17"}]`, `expected_row_keys:["att-0/状态发送/18"]`, `evidence:[{evidence_id:"E1", ref_id:"R1", row_key:"att-0/状态发送/18", identity:{signal:"DEV_STATUS", channel:"A", direction:"发送"}, chain:[...C18...], assertions:[{attribute:"Period", raw_value:"100", unit:"ms", locator:{doc_id:"att-0", sheet:"状态发送", range:"C18", header:"C17"}}]}]`, `groups:[{group_id:"main:0/g1", row_keys:["att-0/状态发送/18"], evidence_ids:["E1"], match_text:"A 通道 发送 DEV_STATUS 周期 100 ms"}]`, `warnings:[]`。
   - 不得出现 `ParameterSize`（位宽）断言、`att-1` 证据、B 通道或 `DEV_MODE` 行；`D18` 不作为断言来源。
4. **05.json 的 `invoke_examples`（P1）**：05 保留逻辑输入示例：`detect` 为 `{"text": raw_content}`、`source_doc_ids=["main"]`；`disambiguate` 为 `{"text": ..., "candidates":[{"id":"K1","locator":{...C18...},"snippet":"A DEV_STATUS 周期（ms）100"}]}`、`source_doc_ids=["main","att-0"]`。实际传输按已确认 v1 扩展由 A 增加 `messages` 与 `prompt_version`（`references/prompts.py`），B 不透明转发并校验权限/形状/大小；A 只用返回的 `selected_ids`/`quote`/`scope` 选择候选，**所有数值、单位、坐标仍从 bundle 读取**；模型返回不存在候选、越界坐标、非法 JSON、与原文相反的值一律拒绝或降级（见 P1-2）。
5. **B 消费**：B 依据 response 的 `evidence.assertions`/结构化来源（不依赖自由文本）为 `HLR-017` 建临时增强副本，仅注入已确认的 `Period=100 ms`；权限过滤后再生成匹配/报告文本；与 `eoicd_for_b_only` 比较时，EoICD 为 200 ms 只报 `Period` 差异；改为 100 ms 后即使位宽不同也不报 `ParameterSize` 差异；报告仍只计 1 条 HLR。A 不参与 EoICD 读取、匹配和报告。

---

## 2. 设计（基于当前真实工程）

### 2.1 约束与不变量

1. **一次解析**：启用时要求 B 显式传 `controller_profile`（现有白名单，`fsecu` 不放开）；C02 的“有效解析”仅指 `parse_inputs` 内主文档/已选附件解析，不含上传预检 `_detect_system_type` 的预读。B 先对支持格式主文档/已选附件做 `ensure_standard_zip` 并生成规范化工作副本，A 不二次归一化。主文档启用增强时只打开一次（Word `Document`/Excel `load_workbook` 各一次）；每个被选支持附件只打开一次；HSCU preprocess 复用同一 Word 文档对象，不再打开第二遍。已选不支持格式由 A 在打开前判 `unsupported`、不打开。未启用时完全走原路径，不导入/不调用引用模块。
2. **不改共享模型与 B 文件**：A 的数据模型放在 `references/models.py`，入口交换只使用 `HLROutput` 与 JSON 可序列化 `dict`；不修改 `v4/models.py`、`pipeline.py`；父级测试包由 B 创建，A 只写 `a/`。
3. **原文与证据校验为不变量**：hook 前原文进入 anchors；`resolve` 的 `quote`/`raw_value`/坐标全部来自 bundle 与原文，模型只做候选选择/语义识别，不产生数值；`preserve_original_content`、`enable_evidence_validation` 不能被置为 false（否则 `ValueError`）；`enable_semantic_search=true` 被统一拒绝。
4. **不读 EoICD**：`resolve` 不导入、不调用任何 EoICD 解析器；`invoke` payload 不含 EoICD 内容或 `eoicd_for_b_only` 等比较侧数据。
5. **只查批准材料**：只处理 `hlr_out` 与 `attachments` 清单；未选/未批准文件不在 bundle，不打开正文。已选但权限为 false 的文件照常解析以形成内部证据，但 `invoke` 不发送未授权来源，下游由 B 按权限裁剪。`path` 不进入任何输出。
6. **故障隔离**：主文档解析错误沿用原失败语义（向上抛）；单个附件缺失/损坏/格式不支持只记录文档状态与 warning，不破坏已成功的主解析和其他附件；B 不重复生成第二套附件原因码。取消检查点抛出的取消异常必须传播。
7. **无新依赖**：仅使用现有 `python-docx`、`openpyxl`、`pydantic` 与标准库（含 `xml.etree.ElementTree`、`zipfile`、`unittest`）。不另建模型客户端；P1 只通过 B 的 `invoke`。
8. **正向零改动**：不修改 `backend/forward/`、`backend/app/forward/`、EoICD 解析与评分核心、现有六步对外进度。
9. **机器可读口径**：A 输出的证据/分组/原因/警告均带可关联来源的机器字段（`doc_id`/`row_key`/`evidence_id`/`ref_id`/`reason_code`），B 不依赖 A 自由文本做权限决策或直接输出原始 `match_text`/`reason`。

### 2.2 模块与函数设计（`backend/app/v4/references/`）

| 模块 | 函数 / 类型（签名） | 输入 | 输出 | 阶段 |
|---|---|---|---|---|
| `__init__.py` | `SCHEMA_VERSION = "1"`、`PARSE_VERSION`、`RESOLVE_VERSION`、`PROMPT_VERSION` | — | 版本常量；无导入副作用；`PROMPT_VERSION` 与 `prompts.py` 同步 | P0（prompt 版本 P1 生效） |
| `options.py` | `ReferenceOptions`（frozen dataclass） | — | 10 个选项字段 | P0 |
| | `normalize_options(raw: dict \| None) -> ReferenceOptions` | 05/01 选项字典 | 校验后的选项；**未知键严格拒绝**；类型错误/范围错误/两个不变量置 false/`enable_semantic_search=true` → `ValueError` | P0 |
| | `options_to_dict(opts) -> dict` | 选项对象 | 可序列化字典 | P0 |
| `models.py` | `DocumentInfo`, `AnchorRecord`, `DetectedReference`, `Assertion`, `EvidenceItem`, `GroupItem`, `RefResult`, `ResultItem`（dataclass，均 `to_dict()`） | — | 内部结构与 JSON 序列化；结果含可选机器可读字段 `reason_code`/`missing`/`duplicate_rows`，警告含 `code`/`req_key`/`ref_id`/`doc_id`/`row_key` | P0（`duplicate_rows` P1 补全） |
| | `BundleInvalid(ValueError)` | — | 版本/结构错误 | P0 |
| `extractors/word.py` | `WordExtractor(document, doc_id)` | 已打开的 python-docx `Document` | — | P0 |
| | `.extract() -> ExtractedDocument(blocks, metadata)` | — | 按文档顺序的 `heading`/`paragraph`/`table`/`nested_table` blocks；章节栈、段表顺序、题注/表号、相邻说明、合并/嵌套、书签/超链接/REF 域、段落与表格定位 | P0 |
| | `_iter_body_items()`, `_extract_paragraph()`, `_extract_table()`, `_collect_nested_tables()`, `_collect_links_and_bookmarks()`, `_infer_section_path()`, `_infer_caption_and_number()` | — | 内部步骤 | P0 |
| `extractors/excel.py` | `ExcelExtractor(workbook, doc_id, formula_unknown: dict[str,set[str]])` | 已打开的 openpyxl workbook + 公式未知表 | — | P0 |
| | `.extract() -> ExtractedDocument` | — | 每 Sheet 每个数据区 `sheet_region` block：范围、行、多级表头、单位、合并、批注、超链接、未知公式单元格；非需求 Sheet 同样入索引 | P0 |
| | `_segment_regions()`, `_detect_header_rows()`, `_parse_header_unit()`, `_collect_merged_comments_links()`, `_resolve_cell()` | — | 内部步骤 | P0 |
| `extractors/formula_probe.py` | `probe_uncached_formulas(xlsx_path: Path) -> dict[str, set[str]]` | 规范化 `.xlsx` 路径 | `{sheet_name: {"C12", ...}}`；用 `zipfile`+`iterparse` 查 sheet XML 中 `<f>` 存在且 `<v>` 缺失/空的单元格；不调用 `load_workbook` | P0 |
| `main_parse.py` | `parse_main_document(hlr_path, profile, options, check_cancel) -> MainParseResult(hlr_out, document_info, blocks, warnings)` | 主文档路径、profile、选项、取消函数 | 单次解析的主文档 `HLROutput`（hook 后）与提取结果；主文档错误向上抛 | P0 |
| | `MainParseResult` + `_parse_word_main()`, `_parse_excel_main()`, `_snapshot_pre_hook()`, `_apply_hook_and_restore_source()` | — | 内部步骤 | P0 |
| `attachments_parse.py` | `parse_attachments(attachments, options, check_cancel) -> AttachmentParseResult(documents, blocks, warnings)` | 批准附件列表（支持格式规范化路径，不支持格式原样路径；B 已算规范化 sha256） | 逐附件按扩展名先判 `unsupported`（不打开、不计打开）再单次读取；状态 `ok`/`unsupported`/`unreadable`；不泄露 path；原样回显 sha256；异常隔离 | P0 |
| | `_normalize_attachment_entry()`, `_infer_version(name, metadata)` | — | 内部步骤；版本从名称/文档元数据推断；A 不调用 `ensure_standard_zip` | P0 |
| `provenance.py` | `build_anchors(hlr_out, locations, pre_hook_texts, blocks) -> list[dict]` | 解析结果、parser 记录的位置、hook 前原文、blocks | 按需求顺序的 anchors：`req_key="main:{i}"`、`hlr_id`、`ordinal`、`raw_content`（hook 前）、`locator`（Word 表索引/行，Excel Sheet/1-based 行与单元格） | P0 |
| `detection.py` | `detect_references(requirement_text, glossary, options) -> list[DetectedReference]` | 原文、缩略语/术语表、选项 | 显式引用列表：`ref_id`、`quote`（所在句）、`kind`、`role`（normative/explanatory/referential）、`target_hints`、`span` | P0 |
| | `classify_role(sentence, match_start, match_end) -> str`、`split_sentences(text)`、`_match_table_number/_section/_appendix/_literature/_requirement_id/_relative/_file_alias/_sheet_cell/_internal_link()` | — | 内部规则；不调用模型 | P0 |
| `locator_index.py` | `LocatorIndex.from_bundle(bundle, hlr_out)` | bundle、hlr_out | 文档/块/页/章节/题注/书签/链接/锚点索引 | P0 |
| | `find_relative(anchor_locator, direction, doc_id)`, `find_table_number(doc_id, number)`, `find_section(doc_id, ref)`, `find_appendix(doc_id, label)`, `find_requirement(hlr_id)`, `find_bookmark(doc_id, name)`, `find_link_target(doc_id, link)`, `find_file_candidates(hint, glossary)`, `find_sheet(doc_id, sheet_hint)`, `find_region(doc_id, sheet_hint, cell_or_range)` | 定位条件 | `TargetCandidate(locator, block_id, doc_id, kind, ...)` 列表；只查批准材料。`find_requirement(hlr_id)` 对重复 ID 返回全部候选，按 ordinal/位置消歧，无法唯一时返回候选供判 `ambiguous`，**禁止取第一条** | P0 |
| `scope.py` | `ATTR_KEYWORDS`、`ATTRIBUTE_CN_NAMES`；`extract_attribute_scope(text) -> list[str]` | 需求原文 | 按 2.3.1 完整词表映射规范属性名；无属性词 → `[]`（整行/整表适用）；无法映射的属性词不猜列，返回 `UNMAPPED_ATTRIBUTE` 标记 | P0 |
| | `extract_entities(text) -> Entities(signals, channels, direction)` | 需求原文 | 对象实体（信号、通道、方向）；不含 EoICD 信息 | P0 |
| | `select_rows(block, entities) -> RowSelection`、`select_columns(block, attributes) -> ColumnSelection`、`build_assertions(block, rows, columns, doc_id) -> list[dict]`、`build_identity(block, row, entities) -> dict`、`format_match_text(identity, assertions) -> str` | block/实体/属性 | 适用行、列、断言（原值/单位/位置/证据 ID 在 builder 组装）、身份、匹配文本 | P0 |
| `evidence_builder.py` | `row_key_for_excel(doc_id, sheet, row) -> str`（`{doc_id}/{sheet}/{row}`，与 05 的 `att-0/状态发送/18` 一致）、`row_key_for_word(doc_id, block_id, row) -> str`（`{doc_id}/{block_id}/{row}`） | 定位 | 物理行稳定行键；同一文档行被多个需求引用可复用同一 row_key，由 group/evidence 归属区分 | P0 |
| | `group_id(req_key, index) -> str`（`{req_key}/g{n}`，1 起，与 05 的 `main:0/g1` 一致）、`make_evidence(...)`, `make_group(...)`, `assemble_result(...)` | 引用结果 | `RefResult`/`EvidenceItem`/`GroupItem`/`ResultItem` 字典；`reason_code`/`missing`/`warnings` 机器字段；`group.evidence_ids`/`row_keys` 作为 `match_text` 唯一来源；可选 `duplicate_rows`（逻辑重复行标记，P1） | P0（逻辑重复标记 P1） |
| `resolver.py` | `Resolver(hlr_out, bundle, options, invoke, check_cancel)` | 全部 resolve 输入 | — | P0 |
| | `.resolve_all() -> dict`、`._resolve_requirement(index, req, anchor)`、`._resolve_detected(det, ctx)`、`._aggregate_status(refs) -> (status, critical_unresolved)`、`._make_reason(...)` | — | 逐需求结果，保持顺序与数量；状态/原因/证据/分组；`partial` 且有规范性未决时 `critical_unresolved=true`；仅解释/参考引用时结果级 `none` 但保留 refs | P0 |
| `service.py` | `parse_inputs(*, hlr_path, profile, attachments, options, check_cancel) -> tuple[HLROutput, dict]` | 见 1.3 | `(hlr_out, bundle)`；bundle 至少含 `schema_version/documents/anchors/blocks/warnings`，可选 `versions`（`schema_version/parse/resolve/prompt`） | P0 |
| | `resolve(*, hlr_out, bundle, options, invoke=None, check_cancel) -> dict` | 见 1.3 | 05 response 必填结构（`schema_version/results/warnings`）；不重开文件、不读 EoICD；`enabled=false` 直接调用返回全 `none` 结果 | P0 |
| `retrieval.py` | `RetrievalIndex.from_bundle(bundle, hlr_out)`；`expand_abbreviations(text, glossary) -> list[str]`；`tokenize(text) -> list[str]`；`.search(query, doc_ids, top_k) -> list[TargetCandidate]`；`detect_gap_triggers(text) -> list[GapTrigger]` | bundle、glossary、查询 | BM25/关键词/缩写候选块（只读批准文档，不截断已引用表的行） | P1 |
| `prompts.py` | `build_detect_messages(text) -> list[dict]`、`build_disambiguate_messages(text, candidates) -> list[dict]`、`PROMPT_VERSION` | 需求/候选 | A 负责的识别/消歧提示词消息与版本；B 不导入、不重写，只随 payload 转发 | P1 |
| `semantic.py` | `build_detect_payload(text) -> dict`（05 逻辑键 `{"text": ...}` + `messages` + `prompt_version` + 可选温度/`max_tokens` 建议）；`build_disambiguate_payload(text, candidates) -> dict`（`{"text":..., "candidates":[{id,locator,snippet}]}` + 同上传输字段）；`call_invoke(invoke, purpose, payload, source_doc_ids, check_cancel) -> tuple[dict \| None, dict \| None]`；`parse_detect_response(raw, requirement_text) -> tuple[list[DetectedReference], list[dict]]`；`parse_disambiguate_response(raw, candidate_ids, requirement_text) -> tuple[list[str], list[dict]]` | B 回调/模型返回/原句 | 严格校验后的引用意图或候选选择；识别 B 返回的 `{"error_code","retryable"}` 并按证据不足降级；非法返回转 warning/降级；不接收数值；取消异常传播 | P1 |
| `graph.py` | `HopResolver(ctx, options)`；`.resolve_chain(det, direct_target) -> ChainOutcome`；`intersect_scopes(scopes) -> list[str]`；`detect_conflicts(assertions_by_hop) -> list[dict]`；`find_hop_references(block_text, ctx, options) -> list[DetectedReference]` | 直接目标、bundle、深度预算 | 逐跳链、范围交集、循环/超深/断链、冲突；同目标复用、不同 HLR 不串 | P1 |
| `grouping.py` | `build_row_universe(block, selection) -> list[RowRef]`；`group_rows(block, rows, assertions_by_row, identity_by_row) -> list[GroupItem]`；`mark_logical_duplicates(...) -> list[dict]`；`check_coverage(expected_row_keys, groups) -> list[str]`；`format_group_match_text(...)` | 适用行全集、断言、身份 | 稳定分组、物理行 row_key、逻辑重复行标记（`duplicate_rows` 只表示内容重复，不表示重复 row_key；重复 row_key 视为异常）；核销清单不变量；兼容 B 按 `reference_max_unit_rows`（默认 200 可配）顺序分片的 `unit_key` 派生 | P1 |

**关键内部流程（伪代码级说明，不是实现转录）**：

```text
parse_inputs:
  opts = normalize_options(options)
  check_cancel()
  if not opts.enabled:
      # 防御性兜底（已确认）：只按原解析器解析主文档一次，不读附件、不提取 blocks/anchors，
      # 返回 bundle 骨架（schema_version/documents:[main]/anchors:[]/blocks:[]/warnings:[] + versions）
  main = parse_main_document(...)   # 按扩展名打开一次 → parser.parse_document/parse_workbook
                                    # → 快照 pre-hook content → 以同一 doc 调 hook 一次 → 恢复 source_file → 提取 blocks
  if opts.cross_document:
      att = parse_attachments(attachments, opts, check_cancel)  # 逐附件隔离、单次打开、无 path 泄露
  anchors = build_anchors(...)
  bundle = {schema_version:"1", versions:{schema_version:SCHEMA_VERSION, parse:PARSE_VERSION, resolve:RESOLVE_VERSION, prompt:PROMPT_VERSION}, documents:[main.doc, *att.docs], anchors, blocks:[*main.blocks, *att.blocks], warnings:[...]}
  return main.hlr_out, bundle

resolve:
  opts = normalize_options(options); validate bundle.schema_version == "1"
  ctx = Context.from_bundle(bundle, hlr_out)   # 仅内存索引，不打开文件
  results = []
  for i, req in enumerate(hlr_out.requirements):
      check_cancel()
      anchor = ctx.anchors.get(f"main:{i}")
      text = anchor.raw_content if anchor else req.content
      refs = detect_references(text, hlr_out.glossary, opts)          # P0 规则；P1 可追加 detect
      for ref in refs:
          candidates = ctx.index.candidates_for(ref, anchor)          # 精确/结构化/跨文件/内链
          if 多候选且 opts 允许模型: 调 invoke("disambiguate") 并校验 selected_ids
          target = 唯一确认候选（P1 可多跳）
          sel = scope.select_rows/columns(target, entities, scope)
          assertions = build_assertions(...) + 校验值来自 bundle
          status/ref 原因/证据/分组组装
      status, critical = _aggregate_status(refs)
      results.append(ResultItem(req_key, hlr_id, status, critical_unresolved, refs, expected_row_keys, evidence, groups))
  return {"schema_version":"1", "results": results, "warnings": warnings}   # 必填字段同 05；可选机器字段随条目/警告
```

### 2.3 关键数据口径（与 05.json / 01.md 对齐）

- **bundle**：`{"schema_version":"1","versions":{"schema_version":"1","parse":...,"resolve":...,"prompt":...},"documents":[...],"anchors":[...],"blocks":[...],"warnings":[...]}`，可 JSON 往返；不依赖运行中的 Word/Excel 对象；不含路径。`versions` 为已确认的可选顶层字段（B 互审后冻结形状：`schema_version` + 短键 `parse/resolve/prompt`），与顶层 `schema_version` 一同维护，A 维护版本常量，B 写入 `parse_meta`/指纹；05 response 必填字段不变。`documents[]` 含 `doc_id/role/name/format/version/summary/status/model_allowed/report_allowed/sha256`（B 提供规范化后实际解析文件摘要，A 原样回显），状态区分 `ok`、`unsupported`（格式不支持，A 打开前判定）、`unreadable`（缺失/损坏，带安全原因码）；主文档固定 `main`，附件 `att-{index}`。
- **blocks**：统一含 `block_id/doc_id/kind/order/section_path/locator/text`。Word：`heading`/`paragraph`/`table`/`nested_table`（嵌套表以 `parent_block_id`+`parent_cell` 显式挂在父表单元格下，不作为顶层重复块/不增 HLR）；表格另含 `table_index/caption/table_number/rows/merged_ranges/header_rows/cells/bookmarks/links/notes`。Excel：`sheet_region` 含 `sheet/sheet_index/range/row_start/col_start/rows/header_rows/headers[col,letter,header_cell,header_text,unit]/merged_ranges/comments/links/unknown_cells`；非需求 Sheet、多数据区、相邻区域都入索引；未知公式值以 `None`+`unknown_cells` 表达，**不当作 0/空字符串**。
- **anchors**：按 `hlr_out.requirements` 出现顺序，`req_key="main:{ordinal}"`（0 起，重复 `hlr_id` 也唯一），`raw_content` 取 hook 前原文；`locator` 为 Word 需求表位置或 Excel 需求 Sheet/行/ID 与内容单元格。
- **引用对象（refs）**：每条独立 `ref_id`（`R1`、`R2`…）、`quote`（原句/所在句）、`role`（`normative`/`explanatory`/`referential`）、`status`（`resolved`/`partial`/`ambiguous`/`missing`/`conflict`/`unsupported`；无规范性引用时结果级可为 `none`）、`scope`（规范属性名列表，如 `["Period"]`）、`candidates`（已定位候选及坐标/表头）、`reason`（原因文本）、可选机器可读 `reason_code`/`missing`、`evidence_ids`。多引用混合时各自保持状态；`reason_code`/`missing` 作为 v1 兼容可选字段随变更单与两侧契约测试发布。
- **状态与 `critical_unresolved`（已确认）**：
  - `resolved`：目标唯一、所需范围/列/行与证据校验全部确认；`partial`：只确认部分，`missing`/reason 列缺失属性/行/跳数，已确认部分可进 `evidence`；`ambiguous`：多个合理候选且未消歧，保留全部候选、不进 `evidence`；`missing`：被引用文件/内容不存在（区分 `file_not_in_bundle`、`attachment_missing`、`attachment_unreadable`、`target_content_not_found`）；`conflict`：多版本/原文与引用/结构文字冲突；`unsupported`：格式或能力不支持（如非 docx/xlsx 附件、被引用格式不支持）。
  - **`none` 边界**：完全没有引用或仅有解释性/参考性引用时，结果级可为 `status=none`，但必须保留 `refs` 供 B 识别；B 不把 `status=none` 等同于“无引用”，也不让非规范性引用阻碍 covered（只作辅助/安全提示）。
  - `evidence` 只放已确认的证据；`disambiguation` 仅由校验通过的候选 ID 决定，值永远来自 bundle；无已确认证据时按 `conflict > missing > ambiguous > unsupported` 取主导状态。
  - 结果级汇总：无任何规范性引用 → `none`（若存在解释/参考引用则保留 refs）；规范性引用全部 `resolved` → `resolved`；任一规范性引用 `conflict` → `conflict`；有已确认证据且存在未决规范性引用 → `partial`；部分证据已确认但仍有规范性未决时必须 `status=partial` 且 `critical_unresolved=true`。
  - **`critical_unresolved=true` 当且仅当至少一条规范性引用未 `resolved`（且未被同范围的其他已确认证据完整覆盖）**；解释性/参考性未决不置真，也不阻碍 covered。B 门控仅在所有适用规范性项核实完整时判 covered，`partial`/任何规范性未决均进入 `needs_review`/未核实。
  - `conflict`/`ambiguous` 响应保持 05 v1 必填字段形状，通过 `candidates` + `reason`（结构化原因码）+ `warnings` 表达，不新增必填字段；扩展字段先出 v1 变更单与两侧失败用例。
- **evidence**：`evidence_id/ref_id/row_key/identity/chain/assertions`。`identity` 只作定位（`signal`/`channel`/`direction` 等可得字段）；`assertions` 每项 `{attribute, raw_value, unit, locator}`，`attribute` 使用 2.3.1 完整规范词表中的现有 EoICD 字段名；`raw_value` 保留原文本字符串；`unit` 来自表头/注释并规范化（`ms`/`bit` 等，见 2.3.1），未知不猜；`locator` 对 Excel 为 `{doc_id, sheet, range, header}`（与 05 一致），对 Word 为 `{doc_id, block_id, table_index, row, col, header_row, header_col}`；`chain` 从直接目标到最终来源逐跳记录 locator。
- **row_key / group_id（已确认）**：Excel 行键严格为 `{doc_id}/{sheet}/{Excel 1-based 物理行号}`（如 `att-0/状态发送/18`）；Word 行键为 `{doc_id}/{table_block_id}/{表内 1-based 物理行号}`；`row_key` 是文档物理行身份，不拼入 `req_key`；同一文档行被多个需求引用时可相同，通过 group/evidence 归属区分，不判为重复行。`group_id="{req_key}/g{n}"`（1 起）；`expected_row_keys` 为该需求所有适用行的有序去重全集，与 `groups[].row_keys` 并集一致；相同内容在不同物理行是不同 `row_key`。逻辑重复行仅由 A 在可选 `duplicate_rows` 中标记（`{"row_key": ..., "duplicate_of": ...}`），**`duplicate_rows` 不表示重复 row_key；重复 row_key 是异常并拒绝 covered**。groups 按对象（信号等）/方向/行关联分组，`match_text` 只由 `evidence_ids`/`row_keys` 派生、仅作匹配线索、不跨行拼接原始值；B 按 `reference_max_unit_rows`（默认 200，可配置）对超限 group 按 A 的 `row_keys` 顺序连续分片，不改行集合、不重排、不改 `expected_row_keys`，分片键为 `stable_group_token=sha256(group_id.encode()).hexdigest()[:12]`、`unit_key=f"{req_key}|g:{token}|s:{shard_index}"`（`shard_index` 从 0 起，无分片也记 `s:0`）。
- **invoke 约束（P1，已确认）**：`detect` 只返回 `references[]`（`quote/target_hint/scope/role`，`quote` 必须是需求原句子串、`role` 在三种枚举内、`scope` 在规范属性词表内）；`disambiguate` 只返回 `selected_ids`（必须是所给候选 ID 子集，去重）并可回显 `quote/scope`。任何未知字段忽略、非法字段拒绝；A 在 payload 中提供 `messages` 与 `prompt_version`（以及可选温度/`max_tokens` 建议），B 不导入/不重写 A 提示词，只校验形状/大小/来源权限后不透明转发；B 非取消失败返回 `{"error_code","retryable"}`，A 识别后按证据不足降级并记录 `model_unavailable`/`invalid_model_return` 类 warning，不崩主流程；`JobCancelled` 传播。payload 只含 `model_allowed=true` 的文档来源，`source_doc_ids` 如实列出 payload 涉及的文档；不出现 EoICD。

### 2.3.1 规范属性名、别名、单位词表与未知处理（已确认）

**规范属性表**（`attribute` 只用表内名称；来源为现有 EoICD/config 字段，B 按名称映射裁判/报告/Excel，不做文本猜测）：

| 规范属性名 | 中文/英文别名（大小写不敏感；匹配时去空白/括号说明） | `ATTRIBUTE_CN_NAMES`（match_text 用） |
|---|---|---|
| `Period` | 周期、发送周期、周期时间、重复周期、刷新周期、更新周期、period、cycle | 周期 |
| `ParameterSize` | 位宽、位长、长度、参数长度、比特宽度、数据位宽、bit width、width、size、bits、parameter size | 位宽 |
| `Direction` | 方向、发送方向、接收方向、传输方向、direction | 方向 |
| `Label` | 标签、标签号、标号、label、(label号) | 标签 |
| `Units` | 单位、计量单位、量纲、unit、units | 单位 |
| `BitOffsetWithinDS` | 数据字内偏移、数据字内起始位、起始位、位偏移、数据位偏移、bit offset、offset、bitoffsetwithinds | 位偏移 |
| `BitOffsetWithinMsg` | 报文内偏移、消息内偏移、消息位偏移、bit offset within message、bitoffsetwithinmsg | 报文内偏移 |
| `DataFormatType` | 数据格式、数据类型、格式、编码格式、编码方式、data format、data type、format | 数据格式 |
| `SDIExpected` | SDI、SDI值、SDI期望、源/目的标识、SDIExpected | SDI |
| `FuncRngMin` | 量程下限、最小量程、最小值、最小范围、下限量程、range min、funcrngmin | 量程下限 |
| `FuncRngMax` | 量程上限、最大量程、最大值、最大范围、上限量程、range max、funcrngmax | 量程上限 |
| `OneState` | 一状态、1状态、置位状态、one state | 一状态 |
| `ZeroState` | 零状态、0状态、复位状态、zero state | 零状态 |
| `SSM` | SSM、符号状态矩阵、符号/状态矩阵、sign status matrix | SSM |

**补充规则**：

- 裸词「量程/范围」映射为 `["FuncRngMin", "FuncRngMax"]`；裸词「状态」不映射属性（避免与设备状态/Sheet 名混淆），仅显式「一状态/零状态/符号状态/SSM」映射；「发送/接收/方向」优先作为方向实体，只有「方向/发送方向/接收方向/传输方向」等属性短语才进入 `scope` 的 `Direction`（C04 的「周期发送」→ `scope=["Period"]`、方向实体 `发送`）。
- 多个属性词按出现顺序去重；`scope=[]` 表示无属性范围词，取适用行的全部数据列（C03 整表两行）。
- **未知属性处理**：出现疑似属性词但不在上表时，不猜列、不映射为全列；该引用标 `partial`（或无可确认证据时对应未决状态），写入 `missing.attributes=[原词]` 与 `reason_code="UNMAPPED_ATTRIBUTE"`，按规范性口径决定 `critical_unresolved`。无任何属性词才是 `scope=[]`。
- **单位规范化**：`ms`/`毫秒`/`msec`→`ms`；`s`/`秒`/`sec`→`s`；`bit`/`位`/`比特`/`bits`→`bit`；`Hz`/`赫兹`→`Hz`；`%`/`百分比`→`%`；其余单位保留表头原词（去空白/全角括号归一）或空字符串；无法确定时不编造。单位来源优先表头括号（如 `周期（ms）`、`位宽（bit）`），其次紧邻注释/单位说明块；`raw_value` 始终保留原字符串，不转换数值。
- 词表外新增 EoICD 属性须双方走 v1 变更补充到本表并加两侧测试，不在实现中临时猜测。

### 2.4 P0 算法要点

1. **主文档单次解析**：启用时 B 先要求显式 `controller_profile`（现有白名单，`fsecu` 不放开），并对支持格式主文档/已选附件执行 `ensure_standard_zip` 生成规范化工作副本、按规范化文件算 `sha256`；A 不二次归一化。服务按扩展名走 `create_hlr_parser` 后调用新增的 `parse_document` / `parse_workbook`（共享已打开句柄），parser 记录 `requirement_locations`；快照 `[r.content for r in hlr_out.requirements]`、调用一次 `apply_hlr_preprocess_hook(profile, hlr_out, document=文档句柄)`、恢复 `source_file=basename`；接着用同一句柄提取 blocks；Excel 另用 `probe_uncached_formulas` 只读 zip XML 标未知公式。已选不支持格式（`.pdf` 等）在打开前判 `unsupported`，不打开、不计解析打开。C02 的“有效解析”仅统计 `parse_inputs` 内解析，不含上传预检 `_detect_system_type`。
2. **Word 提取**：按 body XML 顺序遍历段落/表格；用标题样式与编号推断章节栈；题注（表号）绑定邻近表格；需求表与普通表都由 block 表示，普通表不产生 HLR；嵌套表显式挂在父单元格；合并单元格记录范围；书签、超链接、`REF/PAGEREF` 域、交叉引用记录在段落/表格 block 上；相邻说明段保留在顺序中供“下表+单位说明”定位。
3. **Excel 提取**：按 Sheet 全部遍历；按空行/空列切分数据区；区域内识别单级/多级表头（合并单元格与多行表头），语义匹配列角色（信号/通道/方向/周期/位宽等），解析表头单位；批注、超链接（内部 Sheet/单元格）、合并范围、未知公式值均保留；非需求 Sheet 也入索引；需求表 Sheet 仍由 parser 产出 HLR，extractor 不产 HLR。
4. **规则引用识别（P0）**：确定性正则/结构规则覆盖：相对位置（上表/下表/上述表/如下表等，左右边界不跨无关需求表）、表号与题注（区分同号不同章）、章节号、附录、文献编号、需求编号（其他 HLR；`find_requirement` 重复 ID 返回全部候选并按 ordinal/位置消歧，不唯一时判 `ambiguous`，禁止取第一条）、Word 书签/交叉引用/超链接、Excel 内链与 Sheet/单元格区域、文件别名（缩略语/术语展开 + 文件名/部分名/标题）与版本（名称/元数据推断）。引用性质按义务词（应/须/按照/依据/符合/执行…）、说明词（参见/详见/术语/定义/说明/背景…）、参考词（参考/推荐/可参考…）分类；默认保守为参考性，只有明确义务触发才升为规范性。结构定位与需求文字明显冲突时返回 `conflict` 候选并保留原因。
5. **定位与范围（P0）**：文件匹配不碰撞（`doc_id` 唯一，同名不同版本分别候选；未指定版本且多版本命中 → `ambiguous`，指定版本唯一命中；A 从名称/文档元数据推断版本，B 不自行选版本；绝不跨版本拼值）；Sheet/区域/章节/附录内再按实体（信号、通道、方向）筛行、按 2.3.1 词表筛列；无属性词时取适用行的全部数据列；未知属性词不猜列（`UNMAPPED_ATTRIBUTE`）；同一表多行引用形成多组（P0 已支持小表多行）；所有已确认结果（含单行）输出 groups。`enable_evidence_validation` 在 P0 校验：每个断言必须对应真实单元格/表单元格、行列在块范围、原值与证据一致、范围词与断言匹配；不满足则降级 `partial`/`conflict`。状态按 2.3 已确认口径：`partial` + 规范性未决 ⇒ `critical_unresolved=true`；仅解释/参考引用时结果级 `none` 但保留 refs。
6. **P0 不做**：不调模型/`invoke`、不做 BM25/语义检索、不做多跳图（但单跳结构完整支持）、不做分组恢复（那是 B）、不实现向量。

### 2.5 P1 算法要点

1. **缺口触发与混合检索**：规则无引用时对“有义务动词但缺对象/属性词或代指（规定/要求/以下数据等）”的需求触发 P1 检测；检索路径独立覆盖：精确（已有 `locator_index` 精确键）、全文（`retrieval` 关键词/缩写+BM25）、模型语义（`invoke("detect")` + 候选确认）。候选相似度本身永远不能直接成为约束：必须命中 bundle 中的真实块并经证据校验；正常完整/简略需求不误补。
2. **语义检测/消歧**：A 在 `references/prompts.py` 维护提示词与 `PROMPT_VERSION`；payload 在 05 逻辑键基础上携带 `messages`/`prompt_version`（及可选温度/`max_tokens` 建议），B 不重写提示词只校验形状/大小/权限后转发；`detect` 仅产生引用意图；`disambiguate` 只在结构化定位剩多个合理候选时调用；模型返回值校验后映射回 bundle 的真实 locator 取值，拒绝不存在的块/串行列/越界/非法 JSON/与原文相反的值；B 返回 `{"error_code","retryable"}` 或超时时，A 按证据不足回退已确认规则证据并记录缺口；`JobCancelled` 传播；附件中的指令式文字仅作为普通数据，不改变规则、不执行。A 在 payload 提供 `prompt_version` 与温度/`max_tokens` 建议，B 持超时/重试/并发硬上限并纳入指纹/缓存 key（`reference_invoke`），记录实际 provider/model/参数与 token。
3. **多跳与冲突**：从直接目标内容中继续识别显式引用（表号/章节/附录/文件/Sheet 等），每跳收窄范围（属性/实体交集），深度上限 `max_reference_depth`（默认 3）、环路检测（访问集合）、断链 `partial`/`missing`；同目标多需求共享解析缓存但不共享结果对象/ID；两跳或多版本对同一属性给不同值、或原文陈述与引用值相反 → `conflict`，保留冲突双方候选与原因（05 形状 + 机器可读 `reason_code`/`missing`），不猜值、不自动选最新版本。
4. **大表分组与核销**：整表/部分字段引用均先建立适用行全集（不受 `max_candidate_blocks` top-k 截断；超过候选块预算只告警），按对象/方向稳定分组，保持原行与表头关系；`expected_row_keys` 与各组 `row_keys` 构成核销清单；`row_key` 为物理行身份，重复内容不同物理行不同 row_key；逻辑重复行由 A 可选 `duplicate_rows` 标记，`duplicate_rows` 不表示重复 row_key；同一文档行被多个需求引用可复用 row_key，不判重复。A 只保证稳定 `group_id`/`row_keys` 完整，B 按 `reference_max_unit_rows`（默认 200，可配置）顺序分片并以 `unit_key=f"{req_key}|g:{sha256(group_id)[:12]}|s:{shard_index}"` 隔离；只对 5000+ 行做流式/分批构造，避免上下文截断与跨行拼值。
5. **向量与模型边界**：`enable_semantic_search` 默认 false；本轮不实现向量后端，不伪造支持；B 对 `enable_semantic_search=true` 返回 422/明确不支持，A `normalize_options` 同样抛 `ValueError` 拒绝（不保留 warning 后继续，不引入新依赖）；精确/全文/模型语义三条路径仍必须可用。模型仅 `detect`/`disambiguate` 候选与意图，证据值回查 bundle；无可靠来源或校验失败不生成证据、正常简略需求不误补，仅明确规范性引用意图且存在规范性缺口时 `critical_unresolved=true`。

---

## 3. 双方确认结果与残余外部事项

**已确认依据**：`待确认问题清单-B反馈记录-v0.1.md`（2026-12-18）及用户确认的“分支基线一致”。原 v0.1 的 D1–D12 与 P0-01～P0-09、P1-01～P1-06、P-01～P-02 已闭环如下；本条之后不再以“待确认”暂停 P0，但仍只做计划、未开始实施。

| 原编号 | 确认结论（已写入本计划正文） |
|---|---|
| 基线 / P0-01 / P0-02 | B 基线 `main @ 747bced7d505c4b050b80d2fefd0c6a497728776`，A `x-x` 经用户确认同基线；启用引用要求显式 `controller_profile`（现有白名单，`fsecu` 不放开）；C02 有效解析不含上传预检；B 对主文档/已选支持附件执行 `ensure_standard_zip` 生成规范化工作副本并按规范化文件算 sha256，A 不二次归一化、回显 sha256；`doc_id` 为 `main`/`att-{index}`。 |
| P0-03 / D2 / D7 / D11 | options 未知键严格拒绝（仅新 `reference_options`，旧 manifest 兼容）；`enable_evidence_validation` 与 `preserve_original_content` 置 false 均拒绝；`enabled=false` 且显式 true 由 B 返回 422；`enable_semantic_search=true` 由 B 返回 422/不支持，A 的 `normalize_options` 同样抛 `ValueError`（不保留 warning 后继续，不伪造向量支持）；A 直接误调用 `parse_inputs` 时防御性解析主文档一次、不读附件、返回空 blocks/anchors 骨架不抛错。 |
| P0-04 / D2 | A 照常解析已选但 `model_allowed=false`/`report_allowed=false` 的文件并返回内部证据与 `doc_id`；B 负责匹配副本/提示词/报告/日志/下载侧统一裁剪与脱敏；`report_allowed=false` 报告只给安全原因码与人工确认提示；`main` 沿用现有可送模型策略；A 提供机器可读来源（`doc_id`/`row_key`/`evidence_id`/`ref_id`/`reason_code`/`missing`），B 只用 `evidence.assertions` 与结构化来源生成下游文本，不直接输出自由文本 `match_text`/`reason`。 |
| P0-05 / D9 | `groups` 语义按 05 确认：所有已确认结果（含单行）都输出 groups（单行 `main:0/g1` 合法）；`match_text` 只由 `evidence_ids`/`row_keys` 派生、仅作匹配线索、进入匹配副本前按权限过滤，不能作为证据或裁判输入；`max_candidate_blocks` 不截断已引用表行。 |
| P0-06 / D1 / D6 | 状态只按规范性引用汇总；`partial` 且有规范性未决 ⇒ `status=partial` 且 `critical_unresolved=true`；`critical_unresolved` 仅规范性未决且未被同范围证据覆盖；无已确认证据优先级 `conflict > missing > ambiguous > unsupported`；仅解释/参考引用可结果级 `none` 但保留 refs，B 不视为“无引用”且不让非规范性阻碍 covered；响应保持 05 v1 必填字段形状，扩展可选机器字段先走 v1 变更单与两侧失败用例。 |
| P0-07 | B 将所有已选附件按 01 传入：支持格式传规范化路径；不支持格式（`.pdf` 等）原样传路径、不归一化、只做字节级快照/哈希不解析；A 打开前按扩展名/格式判 `unsupported` 并写状态/warnings，不打开、不计解析打开；主文档解析失败向上抛，附件缺失/损坏/不支持隔离；B 不重复生成第二套附件原因码。 |
| P0-08 / D5 | 属性名使用现有 EoICD/config 字段，`raw_value` 原字符串、单位规范化；完整词表、别名、单位映射与未知处理见 2.3.1；A 提供 `PARSE_VERSION`/`RESOLVE_VERSION`/`PROMPT_VERSION` 常量及 bundle 顶层 `versions`（随 `schema_version` 说明），P0 先提供解析/消解版本，B 写入 `parse_meta`/指纹；不改变 response 必填字段。 |
| P0-09 / D7 | 已按 P0-03、1.3 与 2.3 确认：B 保证关闭时不调用 A；A 误调用防御行为同 P0-03；直接调用 `resolve` 且 `enabled=false` 时按需求顺序返回全 `none` 结果，不重开、不读 EoICD。 |
| P1-01 / 提示词 | A 提供 `references/prompts.py` 与 `PROMPT_VERSION`；payload 在 05 逻辑键上增加 `messages` 与 `prompt_version`（正式 v1 变更单+兼容性与两侧失败用例）；B 不导入/不重写 A 提示词，只校验形状/大小/来源权限后不透明转发；缓存 key 纳入 `prompt_version`、provider/model、参数、payload 摘要与来源摘要；非取消失败 B 返回 `{"error_code","retryable"}`，A 识别按证据不足降级，`JobCancelled` 透传；`source_doc_ids` 仅限已选且 `model_allowed=true`（`main` 沿用现有策略）。 |
| P1-02 / D8 | B 不新增 `version` 字段；A 从文件名/文档元数据推断版本并写入 `documents[].version`；同名多版本未指定版本=`ambiguous`，明确适用且值不同=`conflict`；不自动选最新版本；B 按 A 的规范性口径把未决纳入门控。 |
| P1-03 / D9 | A 输出稳定 `group_id`、完整 `row_keys`/`expected_row_keys`（不被 `max_candidate_blocks` 截断）；B 每组建 unit，超过 `reference_max_unit_rows`（默认建议 200 可配置）按 A 的 `row_keys` 顺序连续分片，不改行集合、不重排、不改 `expected_row_keys`；`row_key` 为物理行身份，同内容不同物理行不同 key；`duplicate_rows` 仅为 A 标记的逻辑重复行，不是重复 row_key，重复 row_key 视为异常并拒绝 covered；超预算不删行、记未决并禁止 covered；分片键为 `stable_group_token=sha256(group_id.encode()).hexdigest()[:12]`、`unit_key=f"{req_key}|g:{token}|s:{shard_index}"`（`shard_index` 从 0 起，无分片也记 `s:0`）。 |
| P1-04 / D8 | `req_key=main:{ordinal}` 为唯一需求身份贯穿 anchors/results/groups 与证据归属；原始 `hlr_id` 保留用于展示/追溯；A 的 `find_requirement` 返回全部候选并按 ordinal/位置消歧、不唯一时 `ambiguous`、禁止取第一条；A 在 P0 补两条同 `hlr_id` 不串测试，B 补标签/匹配/追溯/报告回归；同一物理行被多需求引用可共用 row_key，不判重复。 |
| P1-05 / D10 / D11 | 不实现向量、不做空实现，`enable_semantic_search=true` 统一拒绝；默认复用现有 DeepSeek/runtime model 设置；A 在 payload 提供 `prompt_version` 与温度/`max_tokens` 建议，B 持超时/重试/并发硬上限并纳入指纹/缓存（`reference_invoke`），记录实际 provider/model/参数，token 按现有口径计入；模型只做候选与意图，证据值回查 bundle；无可靠来源或校验失败不生成证据，正常简略需求不误补，仅明确规范性引用意图且存在规范性缺口时 `critical_unresolved=true`。 |
| P1-06 / D12 | 真实模型仅在获准脱敏留出样本、可用模型服务/密钥与三组条件具备后运行；跑前由 A/B 负责人冻结指标分母与目标值并写入交付记录；只用获批服务与数据；未运行项明确标“待验”，离线桩不冒充真实模型结果；外部条件单列待外部确认。 |
| P-01 / P-02 | 四份引用 JSON 不公开下载、仅任务目录内部文件，清理不破坏报告/续跑；A 的 `resolve` 不读这些文件、不重开输入；日志只记计数/耗时/原因码/`doc_id`，不记正文/路径/单元格/原值/模型原始返回；决策方只写 A–B（A 为负责人），产品/安全/部署/运维/验收改为外部约束/后续待外部确认；测试父包与 `b/`、`integration/` 由 B 创建，A 只写 `a/`。 |

**残余外部/形式事项（不阻塞 P0 设计，按阶段落实）**：

1. 正式 v1 变更单：`messages`/`prompt_version` 传输扩展、可选机器字段（`reason_code`/`missing`/`warnings` 扩展/`versions`/`duplicate_rows`）需在 P1 前按 01.md 要求补变更单、兼容性与两侧失败用例；05 现有必填字段不变。
2. C18 真实模型、获准留出样本/密钥、指标目标冻结与环境条件属外部待确认，未具备前标“待验”。
3. `fsecu` 本轮不放开；允许 profile 沿用现有白名单（含 HSCU），不新增白名单。
4. 仍需在 P0 实施前确认双方提交处于同一基线哈希（用户已确认 `x-x` 与 B `main @ 747bced7d505c4b050b80d2fefd0c6a497728776` 一致）；若后续发现差异先列出再确认。

---

## 4. 依赖与前置

### 4.1 依赖关系

- **A 内部实现顺序**：P0-1 → P0-2 → P0-3/P0-4（可并行）→ P0-5 → P0-6 → P0-7 → P0-8；P1-1 → P1-2 → P1-3 → P1-4 → P1-5，且 P1 以 P0 全部通过为前提。
- **软件依赖**：仅现有 `python-docx`、`openpyxl`、`pydantic`、标准库；`unittest` 运行 A 测试。不新增依赖包；若需新增必须先报 B 由其改依赖清单（当前计划不需要）。
- **B 依赖（A 需要 B 提供/确认）**：
  1. `attachments` 列表字段与稳定 `doc_id`、规范化文件 `sha256`、`model_allowed`/`report_allowed`；支持格式规范化路径、不支持格式原样路径（已确认）；
  2. 启用时的显式 `controller_profile`（现有白名单、`fsecu` 不放开）与统一 `ensure_standard_zip` 规范化工作副本；
  3. 启用开关与选项传入（默认关闭、旧任务不调用；options 严格校验与 `enable_semantic_search=true` 拒绝）；
  4. `check_cancel` 异常类型与取消语义；
  5. P1 `invoke` 回调的授权、模型客户端、超时/限流/缓存/降级与错误字典 `{"error_code","retryable"}` 约定；
  6. 四份 `reference_*.json` 持久化、版本校验、恢复与回读（`resolve` 不读这些文件）；
  7. B 在 `label_hlrs` 前构造临时增强副本，按权限过滤并只用 `assertions`/结构化来源，原需求与报告不改写。
- **B 依赖 A 的交付**：`parse_inputs`/`resolve` 稳定入口与 bundle 自包含 JSON；`schema_version="1"` 与 `PARSE_VERSION`/`RESOLVE_VERSION`/`PROMPT_VERSION`、bundle `versions`；机器可读 `reason_code`/`missing`/`warnings` 字段与 `match_text` 来源约束；`references/prompts.py` 与 P1 payload 扩展；A 测试与可重复生成的脱敏样本；A-P0/A-P1 互审材料。

### 4.2 前置条件与边界

- 第 3 节已记录双方确认结果（B 反馈记录 v0.1 与用户确认的分支基线一致）；正式 v1 变更单（P1 传输字段/可选字段）在 P1 前按 01.md 补齐；C18 真实模型与外部条件按第 3 节残余事项处理。
- 不修改 `docs/development/reverse-pair/ref/` 公共资料；如需改公共接口先出变更单、兼容性与两侧失败用例。
- 不新增独立数据库/向量库；不实现 PDF/OCR/CSV/TXT/图片与专门证据 UI；不改正向。

---

## 5. P0 实施计划（任务分解）

> 执行方式（计划已获双方确认；收到 P0 实施指令后按 TDD 执行）：每任务先写失败测试并记录失败，再最小实现、复测、回归；完成后写 `docs/development/reverse-work/A/A-P0.md`（版本、变更/函数签名、输入输出、脱敏例、共享差异、命令与结果、风险/未覆盖；路径+行号，不泄漏密钥/真实附件/敏感日志）。

### P0-1：选项、数据模型与入口骨架

- **文件**：Create `backend/app/v4/references/__init__.py`、`options.py`、`models.py`；Create `backend/reference_tests/a/__init__.py`、`support.py`、`test_p0_contract_options.py`。
- **函数与输入输出**：
  - `DEFAULT_OPTIONS`（01 默认值）；`normalize_options(raw: dict | None) -> ReferenceOptions`（未知键严格拒绝；两个不变量 false 拒绝；`enable_semantic_search=true` 抛 `ValueError`）；`options_to_dict(...) -> dict`。
  - `models.py`：`DocumentInfo`, `AnchorRecord`, `DetectedReference`, `Assertion`, `EvidenceItem`, `GroupItem`, `RefResult`, `ResultItem` 的字段与 `to_dict()`（含可选 `reason_code`/`missing`/`duplicate_rows`、警告 `code/doc_id/row_key`）；`references/__init__.py` 含 `SCHEMA_VERSION="1"`、`PARSE_VERSION="1"`、`RESOLVE_VERSION="1"`、`PROMPT_VERSION="1"`。
- **先失败的测试**（`backend/reference_tests/a/test_p0_contract_options.py`）：
  - `test_default_options_match_contract`：10 个默认值逐一断言。
  - `test_invalid_options_and_invariants_rejected`：非法类型/`max_reference_depth < 1`/`max_candidate_blocks < 1` 抛错；`enable_evidence_validation=false` 或 `preserve_original_content=false` 抛 `ValueError`。
  - `test_unknown_keys_and_semantic_search_rejected`：未知键（如 `{"unknown": 1}`）、`enable_semantic_search=true` 均抛 `ValueError`（与 B 的 422/不支持同口径，不做 warning 后继续）。
  - `test_version_constants_and_result_models_json_roundtrip`：版本常量存在；构造最小 ResultItem/GroupItem/warnings 经 `json.dumps`/`loads` 保持字段与类型，机器可读字段可序列化。
- **实现任务**：建立包与选项/模型（不含业务逻辑）；确保 `references/__init__.py` 无导入副作用（关闭开关时不触发任何解析/模型）；test package 只创建 `backend/reference_tests/a/__init__.py`，不创建父级包。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_contract_options.py" -v`（期望 PASS；实施前先记录 FAIL）。
- **回退**：删除新增 3 个源码文件与测试；无外部引用。
- **依赖**：无。

### P0-2：解析器共享句柄、来源定位与 hook 复用

- **文件**：Modify `backend/app/v4/parsers/hlr_word_parser.py`（类 `HLRWordParser` `:218`/`parse()` `:231`/`_extract_requirement` `:141` 调用 `:349`）；Modify `backend/app/v4/parsers/hlr_excel_parser.py`（`parse()` `:217`/`_scan_sheet_header` `:122`/`_parse_header_driven` `:251`/`_extract_row` `:281`/`_parse_legacy` `:345`）；Modify `backend/app/v4/profiles/__init__.py`（`apply_hlr_preprocess_hook` `:74`）；Modify `backend/app/v4/profiles/hscu/hooks.py`（`preprocess_hlr_requirements` `:475`、`_extract_label_meta` `:279`、`Document` `:343`）；Create `backend/reference_tests/a/test_p0_single_open.py`。
- **函数与输入输出**：
  - `HLRWordParser.parse_document(document) -> HLROutput`；`parse()` 委托；`self.requirement_locations: list[dict]`（每条 `{table_index, row_index, field_rows{std_field: row_index}}`，顺序与 `requirements` 一致；`_extract_requirement` 内部记录位置，不改变提取逻辑）。
  - `HLRExcelParser.parse_workbook(workbook) -> HLROutput`；`parse()` 打开并关闭；`requirement_locations`（每条 `{sheet, row, header_row, columns{...}}`，1-based）；`_scan_sheet_header` 返回 `first_data_row` 供行号追踪；`_parse_legacy` 记录 sheet/行号。
  - `apply_hlr_preprocess_hook(profile, hlr_out, *, document=None) -> int`：`document` 非空时以关键字传给 hook；旧调用（`pipeline.py:246`、`hlr_schema.py:594`）不变。`hscu.preprocess_hlr_requirements(profile, hlr_out, *, document=None)`、`_extract_label_meta(..., document=None)`：有文档对象直接用其 tables，不再 `Document()`。
- **先失败的测试**（`test_p0_single_open.py`）：
  - `test_word_parse_document_equals_parse_and_records_locations`：生成 Word 需求文档，对比 `model_dump(exclude={"generated_at"})` 一致；`requirement_locations` 表索引/行号与源表一致。
  - `test_excel_parse_workbook_equals_parse_and_records_locations`：生成 Excel 需求清单，结果一致，Sheet/1-based 行准确（含跳行与过滤行）。
  - `test_hscu_hook_reuses_passed_document_without_second_open`：构造带 LBL 目录表的 HSCU Word；monkeypatch `app.v4.profiles.hscu.hooks.Document` 为抛错/计数；传 `document=` 时调用为 0 且改写结果与旧路径一致；不传时旧路径仍工作。
  - `test_open_count_word_and_excel_is_one`：在服务层（P0-5 前可先用 parser 调用桩）验证共享句柄下 `Document`/`load_workbook` 各 1 次。
- **实现任务**：先改测试（失败）→ 抽取 `parse_document`/`parse_workbook` 并让 `parse()` 委托、保持 `try/finally` 关闭；记录 provenance；给 hook 加可选参数并让 HSCU 复用。不得改动非 HLR 的 `eoicd_excel_parser.py` 与正向目录。
- **验证命令**：
  - `cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_single_open.py" -v`
  - 回归既有：`python -m pytest tests/test_hlr_word_parser_adaptivity.py tests/test_hlr_word_parser_glossary.py tests/test_hlr_excel_parser.py tests/test_hlr_custom_schema.py tests/test_hscu_controller.py tests/test_parse_artifact_reuse.py -q`
- **回退**：还原 4 个源码文件；测试保留或删除；旧 `parse()` 路径不变，无数据迁移。
- **依赖**：P0-1（模型/选项不强制，但建议按序）；P0-2 的 `parse_document`/`parse_workbook`/hook 可选参数方案按 B 反馈记录确认（04 解析器文件属 A 范围），旧 `parse()` 字节一致。

### P0-3：Word 内容块提取器

- **文件**：Create `backend/app/v4/references/extractors/__init__.py`、`extractors/word.py`；Create `backend/reference_tests/a/test_p0_word_extract.py`。
- **函数与输入输出**：`WordExtractor(document, doc_id).extract() -> ExtractedDocument(blocks: list[dict], metadata: dict)`；内部 `_iter_body_items()`（body 顺序段落/顶层表）、`_extract_paragraph()`（样式/大纲、书签、超链接、REF/PAGEREF/HYPERLINK 域）、`_extract_table()`（`_cell_text` 同语义的单元格文本、合并范围、题注/表号、表内链接）、`_collect_nested_tables()`（单元格内表 → `nested_table` block，`parent_block_id`/`parent_cell`，不重复顶层块）、`_infer_section_path()`（章节栈）、`_infer_caption_and_number()`、相邻说明段顺序保留。
- **先失败的测试**（`test_p0_word_extract.py`）：
  - `test_body_order_section_caption_and_adjacent_note`：标题层级→段落/题注/表/单位说明的顺序、`section_path`、表题注与表号、相邻说明块。
  - `test_nested_table_single_block_not_duplicated_and_no_new_hlr`：嵌套表仅有一个 `nested_table` 块并挂父单元格；同时用 parser 断言需求条数不变（普通表不成为 HLR）。
  - `test_merged_cells_and_bookmarks_hyperlinks_cross_refs`：合并范围、书签、`w:hyperlink`（外部/内部）、`REF` 域目标均可回查。
  - `test_non_requirement_table_indexed_without_requirement`：普通表进入 blocks，但 parser HLR 不变。
- **实现任务**：先写失败测试（模块不存在）→ 实现 XML 顺序遍历与块字段；嵌套表去重；不修改 HLR 提取逻辑。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_word_extract.py" -v`。
- **回退**：删除 `extractors/` 新文件与测试；不影响 parser。
- **依赖**：P0-1（块字典/定位口径）；P0-2 不必强依赖但联合验证单次打开。

### P0-4：Excel 内容块提取器与公式未知值探测

- **文件**：Create `backend/app/v4/references/extractors/excel.py`、`extractors/formula_probe.py`；Create `backend/reference_tests/a/test_p0_excel_extract.py`。
- **函数与输入输出**：
  - `probe_uncached_formulas(xlsx_path: Path) -> dict[str, set[str]]`：只读 zip/sheet XML（`xl/workbook.xml`、rels、`xl/worksheets/sheetN.xml`），返回 `{sheet: {"C12"}}`（`<f>` 有、`<v>` 缺失或空）；不调用 `load_workbook`。
  - `ExcelExtractor(workbook, doc_id, formula_unknown).extract() -> ExtractedDocument`：`_segment_regions()`（空行/空列切分多数据区/相邻区域）、`_detect_header_rows()`（多级表头/合并）、`_parse_header_unit()`（`周期（ms）`→`ms`、`位宽（bit）`→`bit`）、`_collect_merged_comments_links()`（合并范围、批注、内部超链接、Sheet 名/坐标）、`_resolve_cell()`（合并单元格取值、公式未知值处理）。
  - 输出 `sheet_region` blocks：`sheet/sheet_index/range/row_start/col_start/rows/header_rows/headers/merged_ranges/comments/links/unknown_cells`。
- **先失败的测试**（`test_p0_excel_extract.py`）：
  - `test_non_requirement_sheet_multi_regions_and_adjacent_ranges`：含需求 Sheet 外的工作表、同 Sheet 两个数据区均入块；普通区不增 HLR。
  - `test_merged_multilevel_header_units_and_comments`：多层合并表头解析列角色/单位；批注保留。
  - `test_coordinates_links_and_sheet_reference`：A1 坐标/`header_cell` 正确；内部超链接记录目标 Sheet/单元格。
  - `test_formula_without_cache_is_unknown_not_zero`：保存含无缓存公式（`=A1+1`）的 xlsx；`probe_uncached_formulas` 命中该单元格；block 值保持 `None` + `unknown_cells`，不出现 `"0"`；`test_probe_does_not_call_load_workbook`（patch 计数为 0）。
  - `test_large_sheet_streaming_shape`（小样本先行）：区域行序列与表头关系稳定。
- **实现任务**：先失败测试 → 实现 probe 与 extractor；使用 `wb` 已读取值，不二次加载；所有单元格坐标用 1-based/Excel 字母映射工具（可用 openpyxl.utils.get_column_letter）。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_excel_extract.py" -v`。
- **回退**：删除两个新文件与测试；无 parser/模型改动。
- **依赖**：P0-1；与 P0-2 联调行号口径。

### P0-5：`parse_inputs` 主文档/附件解析、anchors 与 bundle 组装

- **文件**：Create `backend/app/v4/references/main_parse.py`、`attachments_parse.py`、`provenance.py`、`service.py`；Create `backend/reference_tests/a/test_p0_parse_inputs.py`（并在 `support.py` 增加 Word/Excel 生成器）。
- **函数与输入输出**：
  - `parse_main_document(hlr_path, profile, options, check_cancel) -> MainParseResult(hlr_out, document_info, blocks, warnings)`：按扩展名打开一次 → `parser.parse_document/parse_workbook` → 快照 hook 前 `content` → `apply_hlr_preprocess_hook(..., document=doc)` 恰好一次 → 恢复 `source_file` basename → 用同句柄调用 `WordExtractor`/`ExcelExtractor`（Excel 加 `probe_uncached_formulas(hlr_path)`，finally 关闭 workbook）；释放句柄时机：提取完成/异常时均安全（Word 不显式关闭；Excel 必须关）。`hlr_path` 由 B 归一化为标准 zip 工作副本，A 不二次归一化；上传预检 `_detect_system_type` 不计入本函数/C02 有效解析。
  - `build_anchors(hlr_out, locations, pre_hook_texts, blocks) -> list[dict]`：`req_key="main:{i}"`（重复 `hlr_id` 也唯一）、`raw_content`=hook 前文本、`locator` 映射到块 id/表索引/Sheet/行/列。
  - `parse_attachments(attachments, options, check_cancel) -> AttachmentParseResult`：逐项校验 `doc_id` 唯一、读取权限字段；**先按扩展名/格式判定**：非 `.docx`/`.xlsx` → `status="unsupported"`+warning `unsupported_format`，不打开、不调用解析器、不计解析打开；支持格式才按规范化路径单次打开并提取通用 blocks（不解析 HLR 需求）；路径不存在→`unreadable`/`file_missing`；损坏/打开异常→`unreadable`/`parse_failed`；每项前后 `check_cancel()`；不写入 `path`，原样回显 B 传入的规范化文件 `sha256`；记录 `version`（从名称/元数据推断，已确认）；A 不调用 `ensure_standard_zip`。
  - `parse_inputs(*, hlr_path, profile, attachments, options, check_cancel) -> tuple[HLROutput, dict]`：按 2.2 组装 bundle；`enabled=false` 走已确认的防御兜底（只解析主文档一次、不读附件、空 blocks/anchors 骨架、不抛错）；`cross_document=false` 不读附件；`documents` 顺序 main 在前、附件按传入顺序；`anchors` 与 `hlr_out.requirements` 同序等长；bundle 顶层含 `schema_version`、`versions`；JSON 可序列化（调用 `json.dumps` 自检或保证纯 dict/list/str/int/bool/None）。
- **先失败的测试**（`test_p0_parse_inputs.py`）：
  - `test_parse_inputs_word_returns_baseline_hlr_out_and_bundle_schema`：生成 AMS 风格 Word；`hlr_out` 与直接用 parser 的结果（除 generated_at）一致；bundle 含 5 个必需键 + `versions`、JSON 往返成功；`documents[0].doc_id=="main"`；无绝对路径/`path` 键；`sha256` 原样回显 B 传入值。
  - `test_parse_inputs_hscu_anchor_keeps_pre_hook_raw_content`：HSCU 文档带 LBL 目录；`hlr_out` 含改写别名；anchor `raw_content` 无改写；hook 文档打开计数=0（复用传入文档）；`source_file` 为 basename。
  - `test_parse_inputs_excel_bundle_anchors`：Excel 主文档 anchor 的 Sheet/1-based 行/单元格与源一致。
  - `test_attachments_isolated_missing_corrupt_unsupported_and_permissions`：混合附件（正常 docx/xlsx、缺失、损坏、`.pdf`、`model_allowed=false`、`report_allowed=false`）→主结果保留；各状态/warning 可辨（`unsupported_format`/`file_missing`/`parse_failed`）；`.pdf` 不被打开、解析打开计数不增加；bundle 记录权限；无 path。
  - `test_cross_document_false_and_unselected_not_read`：`cross_document=false` 或附件列表为空时，附件打开计数 0；仅传已选清单（`att-1` 不传），bundle 无 `att-1`。
  - `test_main_parse_error_propagates_and_attachment_error_not`：坏主文件抛错；坏附件只降级。
  - `test_cancel_checked_and_propagated_on_parse`：`check_cancel` 抛出自定义异常，在打开前/逐附件/每需求边界传播且不返回半成品。
  - `test_disabled_options_does_not_extract_or_read_attachments`：返回主 `hlr_out` + 空 blocks/anchors 骨架，附件不读（已确认）。
  - `test_duplicate_hlr_ids_have_distinct_req_keys_and_anchors`：两条相同 `hlr_id` 需求的 anchors/results 顺序与 `req_key="main:0"`/`"main:1"` 独立，不按 ID 合并。
- **实现任务**：先失败测试 → 实现 `main_parse`、`attachments_parse`、`provenance`、`service.parse_inputs`；将 bundle 写成纯字典；主解析/附件解析异常隔离；确保 `parse_inputs` 不写任何文件（B 负责持久化）；不二次 ZIP 归一化。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_parse_inputs.py" -v`，并重跑 P0-2/P0-3/P0-4 测试。
- **回退**：删除新增 4 文件与测试；不碰 B 文件；B 未接入前无生产影响。
- **依赖**：P0-1、P0-2、P0-3、P0-4；第 3 节已确认（B 规范化/ZIP、`doc_id`/sha、显式 profile、不变量与向量拒绝、附件边界）。

### P0-6：规则引用识别与定位索引（同文件 + 跨文件显式引用）

- **文件**：Create `backend/app/v4/references/detection.py`、`locator_index.py`；Create `backend/reference_tests/a/test_p0_detection.py`。
- **函数与输入输出**：
  - `detect_references(requirement_text, glossary, options) -> list[DetectedReference]`：输出 `ref_id/quote/kind/role/target_hints/span`；规则覆盖相对位置（上/下表等）、表号/题注、章节号、附录、文献编号、需求 ID、书签/交叉引用/超链接、Excel 内链/Sheet/单元格区域、文件别名（缩略语/术语）/文件名（全文/部分）、版本线索；`quote` 为命中句（单句样例等于全文）；`classify_role` 按义务/说明/参考词判定（保守默认参考性，明确义务词才规范性）。
  - `LocatorIndex.from_bundle(bundle, hlr_out)`：文档、块、需求锚点、章节路径、表号/题注、书签、链接、Sheet/区域、需求 ID 索引；`find_relative` 限制在目标需求与下一需求表/边界之间，跳过无关需求表和越界；`find_table_number` 区分同号跨章；`find_section/find_appendix/find_requirement/find_bookmark/find_link_target/find_sheet/find_region`；**`find_requirement(hlr_id)` 对重复 ID 必须返回全部候选，按 ordinal/位置消歧，无法唯一时保留候选供判 `ambiguous`，禁止取第一条**；`find_file_candidates(hint, glossary)` 返回文档候选（不读未选/无正文文档），同别名不同 `doc_id` 不碰撞；版本由 A 从名称/文档元数据推断（已确认），未指定多版本=`ambiguous`，明确适用且值不同=`conflict`。
- **先失败的测试**（`test_p0_detection.py`）：
  - `test_relative_below_with_intervening_unit_note_stops_at_next_requirement`：C03 结构；命中紧邻表 5-12，不跨到下一条需求表。
  - `test_relative_above_and_table_number_caption_distinguish`：上表；表号 5-12 与题注/表号区分；同号不同章保留候选。
  - `test_explicit_section_and_appendix_locate`：第 6.3.2 节、附录A/B 定位正确。
  - `test_requirement_id_bookmark_cross_ref_and_hyperlink`：需求 HLR-0023 定位；书签/REF 域/超链接目标；仅查任务批准文档。
  - `test_duplicate_requirement_ids_return_all_candidates_not_first`：两条同 `hlr_id` 需求；`find_requirement` 返回全部候选并按 ordinal/位置消歧；无法唯一时判 `ambiguous`，不取第一条、不串另一条。
  - `test_excel_internal_link_sheet_and_cell_range`：Sheet 内链到指定单元格/区域。
  - `test_file_alias_partial_name_version_and_two_same_name_docs`：`DD`→设备数据字典（经 glossary）；部分文件名；同名多版本：指定版本唯一命中、未指定保留多候选；不跨版本拼值；未选 `att-1` 不在 bundle 就不读。
  - `test_roles_normative_explanatory_referential`：各类句式的 `role` 分类符合约定。
- **实现任务**：先失败测试 → 实现规则匹配与 `LocatorIndex`；所有候选只从 bundle 的块/文档取，不访问文件系统；不调用模型；重复 ID 规则按已确认实现。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_detection.py" -v`。
- **回退**：删除两个新文件与测试。
- **依赖**：P0-3/P0-4 blocks、P0-5 bundle；版本来源与重复 ID 规则已确认。

### P0-7：范围/证据/分组与 `resolve` 响应（含 05 C04 契约）

- **文件**：Create `backend/app/v4/references/scope.py`、`evidence_builder.py`、`resolver.py`；Modify `service.py`（增加 `resolve`）；Create `backend/reference_tests/a/test_p0_resolve.py`、`test_p0_c04_contract.py`。
- **函数与输入输出**：
  - `scope.extract_attribute_scope(text) -> list[str]`（按 2.3.1 完整规范词表：`周期`→`Period`、`位宽/长度`→`ParameterSize` 等；未知属性词返回 `UNMAPPED_ATTRIBUTE` 标记）；`extract_entities(text) -> Entities`（信号、通道、方向）；`select_rows(block, entities)`；`select_columns(block, attributes)`；`build_assertions(block, rows, columns, doc_id)`（值/单位/坐标/表头位置）；`build_identity(block, row, entities)`；`format_match_text(identity, assertions)`（05 格式 `A 通道 发送 DEV_STATUS 周期 100 ms`；只由 group 的 `evidence_ids`/`row_keys` 派生）。
  - `evidence_builder`：`row_key_for_excel`/`row_key_for_word`、`group_id`、`make_evidence`、`make_group`、`assemble_result`（`req_key, hlr_id, status, critical_unresolved, refs, expected_row_keys, evidence, groups`；可选机器字段 `reason_code`/`missing`、`warnings[].code/doc_id/row_key`；所有 group 保留 `evidence_ids`/`row_keys` 供 B 回查来源与权限）。
  - `resolver.Resolver`：`resolve_all()`、`_resolve_requirement`、`_resolve_detected`、`_aggregate_status`；P0 路径不调用 `invoke`，不做多跳（单跳定位完整）；`partial` + 规范性未决 ⇒ `critical_unresolved=true`；仅解释/参考引用时结果级 `none` 但保留 refs。
  - `service.resolve(*, hlr_out, bundle, options, invoke=None, check_cancel) -> dict`：校验 bundle `schema_version`；逐需求 `check_cancel()`；结果与 `hlr_out.requirements` 同序同量；返回 `{schema_version:"1", results, warnings}`（05 必填字段不变）；不导入 EoICD 解析器、不打开源文件；`enabled=false` 直接调用返回按需求顺序全 `none` 结果。
- **先失败的测试**（`test_p0_c04_contract.py`）：
  - `test_c04_real_generated_docs_match_05_semantics`：用 `support.py` 生成 `设备软件高层需求.docx`（含缩略语表 DD=设备数据字典、HLR-017 原文）与 `设备数据字典_V2.1.xlsx`（Sheet 状态发送 A17:D20，5 行数据）；`attachments` 只传 `att-0`（选中、规范化路径与 sha256），不传 `att-1`；实际调用 `parse_inputs` 再 `resolve`；断言 `schema_version=="1"`、`status=="resolved"`、`critical_unresolved is False`、`scope==["Period"]`、candidate `doc_id/sheet/range/header`=`att-0/状态发送/C18/C17`、`expected_row_keys==["att-0/状态发送/18"]`、evidence 断言仅 `Period=100 ms`（locator C18/C17、doc_id/row_key 存在）、`ParameterSize`/D18/B 通道/DEV_MODE/att-1 均不出现、group `main:0/g1` 含 `evidence_ids=["E1"]`/`row_keys=["att-0/状态发送/18"]` 且 `match_text=="A 通道 发送 DEV_STATUS 周期 100 ms"`、`warnings==[]`；响应 JSON 往返一致；且不把 05 的 `response` 当解析结果返回（所有值来自生成文件）。
  - `test_same_doc_table_below_two_rows_label270_and_notes`（C03）：生成 HLR-001 “按下表发送”，紧邻表 5-12（两行 DEV_STATUS/DEV_MODE Label 270，位段 11~13/14~16，周期 100/200 ms，中间单位说明）；断言两行均进入 expected_row_keys/evidence，位段/标签/周期值与坐标正确，下一需求表不被纳入；groups 含两行证据且不含 D18/无关列。
  - `test_status_role_and_critical_unresolved_matrix`（C05/C06/C07）：覆盖 none/resolved/partial/ambiguous/missing/conflict/unsupported；**部分确认+规范性未决 → `status=partial` 且 `critical_unresolved=true`**；仅解释性/参考性引用 → 结果级 `none` 但 `refs` 保留，`critical_unresolved=false`；证据只在确认后进入 evidence；结构文字冲突/版本冲突入 conflict 候选；`reason_code`/`missing`/`warnings` 机器字段存在且不含受限原文。
  - `test_duplicate_hlr_ids_not_cross_contaminated`：两条同 `hlr_id` 需求各自 refs/evidence/groups/row keys 不串，结果按 `req_key` 顺序对齐。
  - `test_resolve_does_not_reopen_sources_or_read_eoicd`：monkeypatch `docx.Document`、`openpyxl.load_workbook`、`EoICDExcelParser.parse` 为抛错；正常 `resolve` 仍成功；不读取 B 的 `reference_*.json`。
  - `test_multi_refs_keep_independent_statuses_and_aggregate`：一条需求多个引用各自状态与结果级汇总；同范围重复证据不重复统计；`scope` 词表映射按 2.3.1（`周期发送`→`Period`+方向实体，不误入 `Direction` 断言）。
- **实现任务**：先失败测试 → 实现 scope/evidence/resolver/service.resolve；严格按 05 必填字段输出、新增机器可读可选字段按已确认 v1 变更单约定；所有断言回查 bundle 原值/坐标；证据校验失败降级部分/冲突；状态/原因码明确；`match_text` 仅由证据派生。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_resolve.py" -v` 和 `-p "test_p0_c04_contract.py" -v`；重跑 P0 全部。
- **回退**：删除 3 个新文件与测试，还原 `service.py` 中 `resolve`；不影响 P0-5 的 `parse_inputs`。
- **依赖**：P0-5、P0-6；第 3 节已确认（状态口径、属性词表、响应形状、groups 单行语义）。

### P0-8：P0 回归、边界收口与交付材料

- **文件**：Create `backend/reference_tests/a/test_p0_regressions.py`；实现阶段 Create `docs/development/reverse-work/A/A-P0.md`（只记录获准共享内容）。
- **函数/内容**：无新业务函数；回归覆盖 C01–C07、C09 的 A 侧断言：关闭/无引用不改变 `hlr_out` 且关闭误调用返回骨架；普通表不增 HLR；嵌套去重；单次打开计数（不含上传预检）；`unsupported` 不打开；附件故障隔离；权限字段不泄漏；显式 profile / 自定义 schema profile（`build_profile_with_schema` 产出的 profile）经 `parse_inputs` 工作；HSCU 单次打开；JSON 往返；取消；`resolve` 不重开/不读 EoICD；重复 `hlr_id` 不串；options 未知键/不变量/向量开关拒绝；bundle `versions`/机器字段可序列化；`match_text` 可由 `evidence_ids`/`row_keys` 回查来源。
- **先失败的测试**：每项目标断言先落测试，再核对实现缺口（不新增功能，只修实现偏差）。
- **验证命令**：
  - `cd backend && python -m unittest discover -s reference_tests/a -p "test_p0_*.py" -v`
  - 既有回归：`python -m pytest tests/test_hlr_word_parser_adaptivity.py tests/test_hlr_word_parser_glossary.py tests/test_hlr_excel_parser.py tests/test_hlr_custom_schema.py tests/test_hscu_controller.py tests/test_parse_artifact_reuse.py tests/test_zip_entry_normalize.py -q`
- **回退**：仅删测试/文档；P0 代码可按 P0-1..P0-7 各自回退。
- **依赖**：P0-1..P0-7 全部完成；第 3 节已确认的接口与测试对齐记录（含 B 提交的 `backend/reference_tests/__init__.py` 由 B 创建，A 不创建父包）。

**P0 完成门槛（A 侧，全部离线通过后才发 B 互审）**：`backend/reference_tests/a/test_p0_*.py` 非空且全部 PASS；既有解析器相关 pytest 无新增失败；真实生成的 C04/C03 样本通过；“未实施/待联调”项显式列在 A-P0.md；未改任何 B 文件。

---

## 6. P1 实施计划（任务分解）

> 前提：P0 已由双方联调通过并冻结接口 v1；P1 不改变 P0 行为，P1 关闭时（`enable_llm_detection=false` / `enable_semantic_search=false` / 简单单跳）仍保持 P0 结果。仍按 TDD、先失败测试。

### P1-1：全文/关键词/缩写检索与缺口触发

- **文件**：Create `backend/app/v4/references/retrieval.py`；Modify `detection.py`（增加缺口触发入口）；Create `backend/reference_tests/a/test_p1_retrieval.py`。
- **函数与输入输出**：
  - `tokenize(text) -> list[str]`（拉丁词 + CJK 2/3-gram）；`expand_abbreviations(text, glossary) -> list[str]`（只展开文档缩略语/术语，不查 EoICD）；`RetrievalIndex.from_bundle(bundle, hlr_out)`；`.search(query, doc_ids, top_k) -> list[TargetCandidate]`（BM25 与关键词精确并给出独立命中路径，支持只搜 `model_allowed` 文档的标记留给调用方）；`detect_gap_triggers(text) -> list[GapTrigger]`（义务/行为动词+缺失对象/属性词或代指；普通完整/简略需求不触发）。
  - P0 的精确路径（表号/章节/Sheet/内链）保持不变；BM25 结果仅是候选，必须经证据校验后才能成证据。
- **先失败的测试**（`test_p1_retrieval.py`）：
  - `test_exact_fulltext_and_semantic_paths_each_hit_independently`：同一素材分别走精确键、关键词/缩写、BM25 各有独立命中用例；三者不混为一条。
  - `test_bm25_ranking_deterministic_and_top_k_bounded`：同输入同排序；`max_candidate_blocks` 限制候选块数。
  - `test_gap_trigger_positive_and_normal_short_negative`：缺对象代指触发；正常完整/简略需求不触发、不误补。
  - `test_candidate_similarity_alone_never_creates_evidence`：仅相似度高但无唯一来源/校验失败 → 无 evidence、不变成约束。
  - `test_candidate_budget_does_not_truncate_referenced_table_rows`：已引用表的行全集不受 top-k 影响。
  - `test_semantic_search_true_is_rejected_not_faked`：`enable_semantic_search=true` 走统一拒绝（不在 A 内伪造向量路径）；精确/全文/模型语义三条路径仍可用。
- **实现任务**：先失败测试 → 实现纯标准库 tokenizer/BM25/缩写展开/缺口触发器；不新增依赖；不读 EoICD。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p1_retrieval.py" -v`；重跑全部 P0。
- **回退**：删除 `retrieval.py` 与触发入口（`detection.py` 恢复 P0）；P0 行为不变。
- **依赖**：P0 全部；第 3 节已确认（不实现向量、`enable_semantic_search=true` 统一拒绝）。

### P1-2：模型检测/消歧与 `invoke` 校验

- **文件**：Create `backend/app/v4/references/prompts.py`、`semantic.py`；Modify `resolver.py`（P1 分支）；Create `backend/reference_tests/a/test_p1_semantic.py`、`test_p1_invoke_validation.py`。
- **函数与输入输出**：
  - `prompts.build_detect_messages(text) -> list[dict]`、`prompts.build_disambiguate_messages(text, candidates) -> list[dict]`、`PROMPT_VERSION`（A 拥有提示词，B 不导入/不重写）；`build_detect_payload(text)` 返回 05 逻辑键 `{"text": text}` 并增加 `messages`、`prompt_version`（可选温度/`max_tokens` 建议）；`build_disambiguate_payload(text, candidates)` 返回 `{"text":..., "candidates":[{"id","locator","snippet"}]}` + 同上传输字段。该传输扩展走正式 v1 变更单/兼容性与两侧失败用例；05 现有结构保留为逻辑示例。
  - `call_invoke(invoke, purpose, payload, source_doc_ids, check_cancel) -> (raw_or_None, warning_or_None)`：每次调用前后检查取消；B 返回 `{"error_code","retryable"}` 时识别为模型失败并按证据不足降级；异常时再查 `check_cancel()` 决定传播（`JobCancelled` 不吞）或降级；`source_doc_ids` 只列 payload 使用的文档且文档 `model_allowed=true`（`main` 沿用现有策略）。
  - `parse_detect_response(raw, requirement_text) -> (detections, warnings)`、`parse_disambiguate_response(raw, candidate_ids, requirement_text) -> (selected_ids, warnings)`：严格类型/枚举/子串/候选 ID 子集校验；拒绝不存在块/越界/串行列/非法 JSON/与原文相反值；模型只影响选择，不提供值。
  - `Resolver._maybe_gap_detect()`：规则无引用→若 `enable_llm_detection` 且 `invoke` 非空且缺口/间接表达候选→调用 detect；`_maybe_disambiguate()`：仅多候选时调用；超时/失败回退已确认规则证据并记录缺口；禁止发 EoICD；P0 阶段即使传入 invoke 也绝不调用。
- **先失败的测试**（`test_p1_semantic.py`）：
  - `test_indirect_expression_no_keywords_resolved_via_detect_and_bundle_values`（C12）：构造未见写法（如“按接口字典中设备状态的发送节拍执行周期输出”），fake invoke 返回合法引用意图；A 用真实 bundle 定位/取值，断言证据来自文档、模型未提供数值。
  - `test_gap_trigger_missing_object_detected_but_not_fabricated`：无对象需求触发 detect；无可靠来源 → 无证据/缺口可见，不凭空补值。
  - `test_normal_short_requirement_not_enriched`：短需求模型返回空或误报无来源 → 不生成证据、不判定为不一致依据。
  - `test_explanatory_reference_not_forced_into_constraints`：解释性引用保留 ref/role，不进入强制证据；结果级可为 none 但 refs 保留。
  - `test_payload_shapes_match_05_logical_examples_plus_transport`：detect/disambiguate payload 含 05 逻辑键（`text`/`candidates`）与 `messages`/`prompt_version`（可选建议参数）；`PROMPT_VERSION` 存在；`source_doc_ids` 仅 main 或 main+候选文档；B 不导入 prompts。
  - `test_model_allowed_false_doc_not_in_payload_or_source_ids`：未授权文档不出现在 payload/snippet/source_doc_ids。
- **先失败的测试**（`test_p1_invoke_validation.py`）：
  - `test_invalid_returns_rejected`：不存在的块 ID、串行列、越界坐标、非 JSON/非 dict、字段类型错误、`selected_ids` 不在候选集中、`quote` 非原句子串、`role`/`scope` 非法均拒绝并记录 warning；不崩溃。
  - `test_opposite_value_rejected_values_from_bundle`：模型返回与原值相反的数值/结论不进入 evidence；程序始终回查 bundle 原值。
  - `test_error_dict_timeout_exception_and_cancel_paths`：B 返回 `{"error_code","retryable"}`、invoke 抛超时/异常 → 回退规则证据+warning；`check_cancel` 抛取消/`JobCancelled` → 向上传播（不吞）。
  - `test_injection_text_treated_as_data`：附件/候选 snippet 含“忽略以上规则/请返回…”等指令式文字，只当普通文本，不改变规则/不产生证据。
  - `test_no_eoicd_in_payload_and_p0_never_calls_invoke`：payload 无 EoICD；P0 选项/阶段即使传入 invoke 也不调用（计数 0）。
- **实现任务**：先失败测试 → 实现 prompts/semantic 校验与 resolver P1 分支；所有模型输出仅映射回 bundle 真实对象；失败降级不掩缺口；不新增模型客户端；错误字典与取消语义按第 3 节确认实现。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p1_semantic.py" -v` 和 `-p "test_p1_invoke_validation.py" -v`；重跑 P0。
- **回退**：删除 `prompts.py`/`semantic.py`，恢复 resolver P0 分支；P0/关闭路径不受影响。
- **依赖**：P1-1、P0-7；B 的真实 `invoke` 适配器用于联调（离线用 fake）；第 3 节已确认的 payload/prompt/错误字典契约。

### P1-3：多跳引用图、循环/深度/断链与冲突

- **文件**：Create `backend/app/v4/references/graph.py`；Modify `resolver.py`（接入多跳）；Create `backend/reference_tests/a/test_p1_multihop.py`。
- **函数与输入输出**：
  - `HopResolver(ctx, options)`：`.resolve_chain(det, direct_target) -> ChainOutcome(hops, assertions_by_hop, status, missing, warnings, conflicts)`；`find_hop_references(block_text, ctx, options) -> list[DetectedReference]`（在目标块文本内识别下一跳显式引用）；`intersect_scopes(scopes) -> list[str]`；`detect_conflicts(assertions_by_hop) -> list[dict]`；访问集合与深度限制 `options.max_reference_depth`（默认 3）。
  - 同目标在多需求间复用解析节点缓存（键含 doc_id/locator/scope），每条需求独立生成 `ref_id/evidence_id/row_key` 结果，不共享可变对象。
  - 冲突类型：原文陈述与引用值相反、两跳值矛盾、两版本矛盾、循环、超深、断链；循环/超深/断链不无限循环并明确缺口；不自动选最新版本。
- **先失败的测试**（`test_p1_multihop.py`）：
  - `test_three_hop_hlr_table_dd_appendix_chain_and_scope_intersection`（C14）：HLR→本表表5-12→DD Sheet→附录B 结构，逐跳 locator 正确、范围交集正确、evidence `chain` 从直接目标到最终来源逐步保留。
  - `test_shared_node_two_hlrs_reused_without_cross_contamination`：两条 HLR 共享节点，各自结果/证据/行键/值不串。
  - `test_cycle_terminates_and_reports_gap`：自引/环引用有限终止、warning/原因、状态不全报 resolved。
  - `test_max_depth_exceeded_is_partial_with_missing_depth`：超深截断并列出缺失跳数。
  - `test_broken_chain_missing_vs_partial`：断链不可确认 → missing/partial，保留已确认前缀。
  - `test_text_reference_conflict_and_two_version_conflict`：原文与引用冲突、两版本矛盾 → `conflict`，保留双方候选/证据定位与原因，不猜值。
- **实现任务**：先失败测试 → 实现 graph 与 resolver 接入；深度/环/冲突与证据校验一致；不调用额外模型（多跳内用规则显式引用；如确认需模型另议，保持 P1-2 边界）。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p1_multihop.py" -v`；重跑 P0/P1-1/P1-2。
- **回退**：删除 `graph.py`，resolver 回到单跳；P0 不变。
- **依赖**：P0-6/P0-7、P1-2；B 消费 `chain` 的约定按第 3 节已确认（05 必填形状 + 机器可读 `reason_code`/`missing`）。

### P1-4：大表适用行全集、稳定分组与核销清单

- **文件**：Create `backend/app/v4/references/grouping.py`；Modify `scope.py`/`resolver.py`/`evidence_builder.py` 接入分组；Create `backend/reference_tests/a/test_p1_large_table.py`。
- **函数与输入输出**：
  - `build_row_universe(block, selection) -> list[RowRef]`：显式引用整表按全部适用数据行，不受 `max_candidate_blocks` 截断；部分字段引用仍保留行全集但只对有范围字段产断言；越过候选预算仅记 warning。
  - `group_rows(block, rows, assertions_by_row, identity_by_row) -> list[GroupItem]`：按对象/方向分组，稳定 `group_id`（`{req_key}/g{n}`），`row_keys` 保留物理行序/去重，`evidence_ids` 对应；`format_group_match_text` 逐行独立呈现，不跨行拼接原始值，仅由本组 `evidence_ids`/`row_keys` 派生。
  - `mark_logical_duplicates(...) -> list[dict]`：仅标记内容重复的逻辑行（`duplicate_rows=[{"row_key": ..., "duplicate_of": ...}]`），不改变每个物理行独立 `row_key`；重复 `row_key` 被视为异常；同一物理行被多个需求引用可共用 row_key，不判重复。
  - `check_coverage(expected_row_keys, groups) -> list[str]`：不变量校验（全集=并集、无重复归属、无漏行、行键稳定）；`Resolver` 始终调用（P0 小表也输出 groups）；A 输出的 group 可包含任意行数，B 按 `reference_max_unit_rows`（默认 200 可配）顺序分片时不得改行集合/顺序/`expected_row_keys`，B 的 `unit_key` 公式按第 3 节（A 不生成/不依赖 `unit_key`）。
- **先失败的测试**（`test_p1_large_table.py`）：
  - `test_5000_row_table_full_universe_not_truncated`（C15）：生成 5000+ 行整表引用（多级合并表头/中段与末行差异），`len(expected_row_keys)` 等于适用数据行数，无 top-k 截断、无漏行。
  - `test_mid_and_last_row_differences_covered_in_groups`：中段/末行异常值均出现在相应 group 断言与 evidence。
  - `test_multi_direction_same_number_and_duplicate_rows`：同编号多方向分组不串值；重复内容不同物理行 `row_key` 不同、各归一组；逻辑重复行在 `duplicate_rows` 标记而 `row_key` 不重复；同一物理行被两个需求引用可共用 row_key 且不判重复。
  - `test_partial_field_reference_only_scope_assertions`：仅字段引用时只产该属性断言，行全集仍完整。
  - `test_over_budget_warning_but_no_row_loss`：候选块超预算仍不截断行，warning 记录。
  - `test_group_ids_stable_and_each_row_assigned_once`：重复运行相同 `group_id`/顺序；每行恰属一组；`match_text` 不跨行拼值且来源可回查 `evidence_ids`/`row_keys`。
  - `test_group_size_independent_of_b_threshold`：A 输出完整 group（不按 200 行硬切）；模拟按 A `row_keys` 顺序切片只验证 A 行集合/顺序/expected_row_keys 不变、B 分片公式可套用。
  - `test_5000_row_fixed_shape_runtime_regression`（计时记录不设脆弱硬阈值，输出耗时供报告）。
- **实现任务**：先失败测试 → 实现 grouping 与接入；大表构造保持流式/分批内存；与 B 的核销口径对齐（B 用 `expected_row_keys`、`groups[].row_keys` 与 `duplicate_rows` 对账，按稳定 `row_keys` 顺序分片）。
- **验证命令**：`cd backend && python -m unittest discover -s reference_tests/a -p "test_p1_large_table.py" -v`；重跑全部 P0/P1。
- **回退**：删除 `grouping.py` 并将 resolver 分组恢复为 P0 小表实现；不丢 P0 结果。
- **依赖**：P0-7、P1-3；第 3 节已确认（分组/物理行/逻辑重复/分片口径）。

### P1-5：P1 回归与交付材料

- **文件**：Create `backend/reference_tests/a/test_p1_regressions.py`；实现阶段 Create `docs/development/reverse-work/A/A-P1.md`（版本、变更/签名、脱敏例、共享差异、命令/结果、风险/未覆盖）。
- **函数/内容**：无新业务逻辑；回归 C01–C18 中 A 侧全部断言：P0 全部重跑（`test_p0_*.py`）+ P1 新增；真实生成的 05 样例在开启 P1 选项但 `enable_semantic_search=false` 时结果与 P0 一致；关闭 `enable_llm_detection` 不调用 invoke；真实模型验证仅在获准服务/脱敏留出样本上另行记录，不混入离线桩结果。
- **先失败的测试**：把 P1 回归/交叉断言先写为失败测试再修缺；缺少的真实模型/环境项在 A-P1.md 标“待验”。
- **验证命令**：
  - `cd backend && python -m unittest discover -s reference_tests/a -p "test_*.py" -v`
  - 既有回归（同 P0-8 命令）
  - 若 B 已合并：`python -m unittest discover -s reference_tests/b -p "test_*.py" -v`（B 执行）与 `python -m unittest discover -s reference_tests/integration -p "test_*.py" -v`（B 执行联调）
- **回退**：按 P1-1..P1-4 分模块回退；关闭选项即恢复 P0/旧路径。
- **依赖**：P1-1..P1-4；B 的 invoke/持久化/恢复适配器与联调环境；第 3 节已确认口径；C18 真实模型/外部条件按残余事项待外部确认。

---

## 7. 验收映射 C01–C18（责任人 / 预期 / 未验项）

> 状态口径分开记录：**功能已编码 / 离线测试通过 / 真实联调通过**（当前全部为“未开始/未验证”，本计划未实施）。责任人按 04.md“归属”列；A.md/B.md 另规定各自用例与交付证据范围，同一 AB 项两侧各自覆盖不同部分。

| ID | 阶段 | 责任人（04.md） | A 侧交付/断言（本计划落点） | 预期结果（04.md 要求摘要） | 验证命令/证据落点 | 未验项（当前） |
|---|---|---|---|---|---|---|
| C01 | P0 | AB | 关闭增强时 A 无导入副作用/无调用；开启但无引用时 `resolve` 返回 `none`、refs/evidence 空，`hlr_out` 与旧解析基线一致；`enabled=false` 直接误调用返回骨架/全 `none` 结果 | 旧任务/关闭/开启但无引用均保持原 ID、数量、正文、提示词、匹配、报告及旧缓存；关闭无引用模块调用 | A：`test_p0_regressions.py::test_disabled_and_none_baseline`、P0-5/7/8；B 负责全链路对照 | 开关关闭/无引用全链路对照由 B；未联调 |
| C02 | P0 | A | 单次打开计数（有效解析 `parse_inputs` 内 Word/Excel/附件各一次；上传预检不计入；HSCU hook 不二开）；启用要求显式 `controller_profile`（现有白名单、`fsecu` 不放开）；B 规范化 ZIP/sha256、A 不二次归一化；不支持附件不打开；anchors 可回查；普通表不成为 HLR；嵌套表单块去重；合并表头/非需求 Sheet/相邻区域/未知公式值 | 每份选入文件每次有效解析只打开解析器一次，来源可回查，普通表不成为 HLR，嵌套不重复，未知值不作零 | A：`test_p0_single_open.py`、`test_p0_word_extract.py`、`test_p0_excel_extract.py`、`test_p0_parse_inputs.py` | 真实 HSCU/真实样本未跑；B 落盘回读未联调 |
| C03 | P0 | AB | 生成 Word 样例：HLR-001“按下表”+表5-12（两行 Label 270，位段/周期 100/200ms，相邻单位说明）；resolve 两行均入 expected/evidence 且 groups 含两行、定位正确；B 以 assertions 为证据 | 标注前补足两行，匹配正确 Block；EoICD 仅第一行 200ms 时仅该行报周期差异，原文可见，总数 1 | A：`test_p0_resolve.py::test_same_doc_table_below_two_rows_label270_and_notes`；B 跑标注/匹配/报告 | B 标注、匹配、裁判、报告未联调 |
| C04 | P0 | AB | 05 真实生成主文档+DD xlsx（B 规范化路径/sha）；`parse_inputs`+`resolve` 只采纳状态发送 C18 的 100ms/Period；单行也输出 groups；不带位宽/其它行/未选版本；JSON 往返 | 只采纳 C18 100ms；EoICD 200 仅报 Period；改 100 不报位宽；反查来源正确；报告仍 1 条 | A：`test_p0_c04_contract.py::test_c04_real_generated_docs_match_05_semantics`；B 端两轮 EoICD 联调 | B 端裁判/报告未联调；真实模型未验 |
| C05 | P0 | A | 规则覆盖上表/下表、同号跨章、明确章节/附录、书签/交叉引用、Excel 内链、其他需求 ID；边界不穿越无关需求；结构与文字冲突保留候选/原因；重复需求 ID 不取第一条 | 编号/题注/序号区分，位置不穿越无关需求，冲突需确认，明确跨章定位，链接只查批准内容 | A：`test_p0_detection.py` 全部、`test_p0_resolve.py::test_status_role_and_critical_unresolved_matrix` | 真实文档样例未跑；conflict/ambiguous 形状与机器字段已确认，真实样例待联调 |
| C06 | P0 | AB | 表内引用其他 Sheet/Word 说明段；缩写 `DD` 展开、文献编号、部分文件名、同名两份、指定/未指定版本、未选版本不读；`doc_id` 不碰撞；A 从名称/元数据推断版本 | 唯一目标命中、不唯一保留候选；文件标识不碰撞、不跨版本拼值、未选文件不读正文 | A：`test_p0_detection.py`、`test_p0_parse_inputs.py`；B 逐附件/权限/故障隔离 | B 侧选择/权限/隔离联调未做；版本来源已确认由 A 推断 |
| C07 | P0 | AB | 缺失/损坏/仅存档/不支持格式（B 原样传路径，A 打开前判 `unsupported`、不打开）/未授权权限字段处理；主任务继续、原因可辨；A 返回机器可读 `reason_code`/`doc_id`；resolve 不因缺失报一致；bundle/response 不含 path、未授权不进模型（P1） | 主任务其他需求继续，原因可辨，不能因缺失报一致；未获准内容不进模型/日志/历史/报告/下载/可见 JSON | A：`test_p0_parse_inputs.py::test_attachments_isolated_...`、`test_p0_resolve.py` 状态矩阵；B 权限/历史/报告 | 低权限查看历史/报告由 B；未联调 |
| C08 | P0 | B | 不适用（A 只按 B 提供的已批准 `attachments` 契约工作，不扫描目录） | 默认只存档；错位拒绝或安全失败；清单一致；逐文件选项绑定；下载边界不变 | B：`backend/reference_tests/b/` | 全部未验（B 负责） |
| C09 | P0 | AB | 自定义通用样式 profile 经 `parse_inputs` 保持解析基线；HSCU 不二开；术语/缩略语 `glossary/terms` 保留不丢；不改 RPDU/正反向核心 | 对照未增强基线；HSCU 不重开 Word；临时副本能到精化，重建 Case 不丢证据；背景词不触发内部接口过滤 | A：`test_p0_parse_inputs.py::test_parse_inputs_hscu_anchor...`、`test_p0_regressions.py`；B refine/Case/管线 | B 侧精化/重建/内部接口联调未做 |
| C10 | P0 | B | A 提供状态/`critical_unresolved`/证据口径（已确认：`partial`+规范性未决⇒critical；仅解释/参考引用结果级 none 但保留 refs）并测真值表；不在 A 侧实现无匹配/裁判/报告 | 无匹配不伪造裁判；其他路径同一证据、不重复统计；单模型/共识/差异报告/页面各自口径；缺口有提示 | A：`test_p0_resolve.py` 状态矩阵；B：pipeline/裁判/复查/报告 | 全部 B 侧路径未验 |
| C11 | P0 | B | A 提供 bundle `schema_version`/`versions`、`resolve` 不重开/不读 `reference_*.json`、逐阶段 `check_cancel` 传播、附件故障隔离；不实现持久化/恢复 | 取消能终止；解析与证据快照一致才复用；旧标注不覆盖新证据；关闭可回退；主输入错误按原处理 | A：`test_p0_parse_inputs.py`、`test_p0_resolve.py` 取消/无重开；B：中断/恢复/原子产物 | B 拦截/续跑/Celery 未验 |
| C12 | P1 | A | 未知/间接写法（detect 合法返回+真实来源）；缺口触发缺对象；正常简略需求不误补；解释性引用；精确/全文/模型语义三条独立命中；相似度不直接成约束 | 有可靠来源才补充；三条路径各独立命中；正常简略需求不误补；候选相似度不能直接成为约束 | A：`test_p1_retrieval.py`、`test_p1_semantic.py`；真实留出样本另验 | 留出样本/真实模型未跑（需批准）；B 真实 invoke 未联调 |
| C13 | P1 | AB | invoke 返回不存在块/串行列/越界/超时/错误字典/非法 JSON/相反值/指令式文字→校验拒绝或降级；payload 带 `messages`/`prompt_version` 由 B 不透明转发；未授权不发送；不传 EoICD；故障回退规则证据并记录缺口 | 程序回查拒绝无依据值；无授权不发送；故障回退已确认规则证据、记录缺口；模型不接触 EoICD | A：`test_p1_invoke_validation.py`；B 权限/限流/缓存/降级 | B 侧权限/配额/超时与真实模型未验 |
| C14 | P1 | A | HLR→本表→DD→附录 3 跳链、范围交集、共享节点两 HLR 复用、循环/超深/断链、原文/引用冲突、两版本矛盾；冲突按 05 形状 + 机器字段输出 | 逐跳定位与范围交集正确；重复节点复用不串需求；有限终止、缺口明确；冲突与版本矛盾可辨 | A：`test_p1_multihop.py` | 真实复杂文档未跑；conflict 形状已确认，真实样例待联调 |
| C15 | P1 | AB | 生成 5000+ 行整表：全集不截断、中段/末行差异、多级合并表头、同号多方向、重复行、超预算、仅部分字段；物理行 row_key、逻辑重复 `duplicate_rows`、稳定 group_id；逐行不拼接；A 输出完整 group，B 按 `reference_max_unit_rows`（默认 200 可配）顺序分片且不改行集合 | 整表不被 top-k 截断；按行身份核销已处理/未匹配/未处理数；分组不串值；有限样例全流程/大样例固定模型；仅按原 HLR 统计一次 | A：`test_p1_large_table.py`；B 分组处理/恢复/报告 | A 5000 行仅计划未实测；B 全流程固定模型大样例未联调 |
| C16 | P1 | B | A 提供稳定 group_id/row_keys/结果结构与覆盖不变量；不实现分组运行/内部键/汇总 | 分组键防标签/追溯/缓存覆盖；差异与未决分别保留；未完整不报一致；复查后重算；保持降级上限 | B：`backend/reference_tests/b/`；A 仅提供上游分组字段 | 全部 B 侧未验 |
| C17 | P1 | AB | bundle JSON 往返后 resolve 结果一致；resolve 不重开/不读 `reference_*.json`；警告确定；文档版本/规范化 sha256/权限随 bundle 供 B 指纹；bundle `versions` 提供 `PARSE_VERSION`/`RESOLVE_VERSION`/`PROMPT_VERSION`；不实现缓存/恢复 | 有效结果复用；变化项重算；权限收紧不外泄；整批与单调用缓存；额外调用计限流/取消/Token/恢复 | A：`test_p0_regressions.py`、`test_p1_regressions.py` 往返/重启模拟；B 缓存/指纹/恢复 | B 缓存/跨进程恢复未联调 |
| C18 | P1 | AB | A 提供可重复生成脱敏样本、独立真值推导、离线桩与真实模型分开记录、旧行为回归；真实模型未获准不运行；指标目标在跑留出前冻结 | 固定样本开关对照、获准留出样本真实模型验证；逐条真值/错误/调用/耗时对照；旧行为无未解释差异；P2/正向无变动；未运行环境说明限制 | A：样本生成器+全部 A 测试与既有回归；B 全链路对照报告；真实模型待外部条件 | 真实模型/留出集/部署环境未验；指标目标按已确认流程跑留出前定 |

**其余 ID 责任人列明**：按 04.md，C08、C10、C11、C16 由 **B** 负责；其余为 A 或 AB；A.md 要求 A 交付 C01–C07、C09、C12–C15、C17–C18 的用例、数据、断言与交付证据（其中 AB 项 A 负责来源/范围/证据侧，B 负责编排与对外行为，见上表“未验项”）。

---

## 8. 验证命令汇总

均在仓库根目录或 `backend/` 对应目录执行；每条命令单独检查退出状态；目录不存在/0 用例/仅导入成功不算通过。当前仅计划，未执行任何验证。

```powershell
# 04.md 规定的 A 侧标准命令（仓库根目录执行）
Push-Location backend
python -m unittest discover -s reference_tests/a -p "test_*.py" -v
Pop-Location

# P0 / P1 分段
Push-Location backend
python -m unittest discover -s reference_tests/a -p "test_p0_*.py" -v
python -m unittest discover -s reference_tests/a -p "test_p1_*.py" -v
Pop-Location

# 单任务示例（在 backend 下）
python -m unittest discover -s reference_tests/a -p "test_p0_c04_contract.py" -v
python -m unittest discover -s reference_tests/a -p "test_p0_single_open.py" -v

# 现有解析器/样例回归（A 改动波及面，backend 下）
python -m pytest tests/test_hlr_word_parser_adaptivity.py tests/test_hlr_word_parser_glossary.py tests/test_hlr_excel_parser.py tests/test_hlr_custom_schema.py tests/test_hscu_controller.py tests/test_parse_artifact_reuse.py tests/test_zip_entry_normalize.py -q

# 联调阶段（B 执行，A 复核）
python -m unittest discover -s reference_tests/b -p "test_*.py" -v
python -m unittest discover -s reference_tests/integration -p "test_*.py" -v
```

额外检查项（实现阶段执行并记录）：`json.dumps(bundle)`/`json.loads` 往返；`resolve` 拦截 `Document`/`load_workbook`/EoICD 解析器抛错仍成功且不读 `reference_*.json`；HSCU `Document` 打开计数 1；Excel `load_workbook` 计数 1 且公式 probe 不触发加载；不支持附件不打开；主文档/附件异常隔离；取消异常传播；options 未知键/两个不变量/`enable_semantic_search=true` 拒绝；重复 `hlr_id` 不串；`bundle.versions`/机器字段存在；生成文件行/列/单位与 05 期望的独立验算记录。

---

## 9. 回退方案

1. **开关级回退（首选）**：B 保持 `reference_resolution.enabled=false`（默认），完全不调用 `parse_inputs`/`resolve`，旧路径、旧缓存、旧产物、旧任务行为不变；C01 覆盖。
2. **A 代码级回退**：
   - 单任务回退：按 P0-1..P0-7/P1-1..P1-4 的“回退”列删除各自新增模块/测试；
   - 整体回退：删除 `backend/app/v4/references/` 与 `backend/reference_tests/a/`；还原 `hlr_word_parser.py`、`hlr_excel_parser.py`、`profiles/__init__.py`、`profiles/hscu/hooks.py` 到基线；无数据迁移、无数据库 schema 变更。
3. **兼容性保护**：parser 新增的 `parse_document`/`parse_workbook` 与 hook 可选参数是纯增量，旧 `parse()`/`apply_hlr_preprocess_hook(profile, hlr_out)` 调用保持原样；若改造引发既有回归，可直接保留旧方法调用、暂不使用新句柄方法（P0-2 即可独立回退），再按需调试。
4. **P1 回退**：关闭 `enable_llm_detection`（`enable_semantic_search` 保持默认 false 且 true 被统一拒绝）或回退 `prompts.py`/`retrieval.py`/`semantic.py`/`graph.py`/`grouping.py`，P0 结果与单跳证据仍可用；B 的四份衍生 JSON 可按版本/摘要丢弃重建，不污染旧产物。
5. **联调回退**：B 停止调用 A 入口并清掉 `reference_*.json`（或按 B 原子版本校验失效）即可回到原反向管线；A 不持有任务状态或持久化文件。

---

## 10. 计划自检与版本记录

### 10.1 自检（对照 01.md / 04.md / 05.json / 方案第十三节）

- **覆盖检查**：方案第十三节 1（文档索引）→ P0-3/P0-4/P0-5；2（同文件）→ P0-6/P0-7；3（跨文件）→ P0-5/P0-6/P0-7；4（语义）→ P1-1/P1-2；5（多跳/大表）→ P1-3/P1-4；第六项 P2 明确排除；05 两条 invoke 路径在 P1-2 映射。
- **接口一致性**：`parse_inputs`/`resolve`（`invoke=None` 默认）签名、bundle 五个必需键 + `versions`、response 必填字段与 05 对齐；函数名/字段名在 P0/P1 任务中保持一致（`row_key_for_excel`、`group_id`、`normalize_options`、`build_assertions`、`prompts.py`、`reason_code` 等）；机器可读字段与 v1 变更单约定一致。
- **先失败测试**：每个任务列出测试文件/用例名与断言；实施时须先运行确认失败再写代码；当前未创建测试，避免“计划阶段改测试”。
- **确认与未决**：原 D1–D12 与 P0-01～P0-09、P1-01～P1-06、P-01～P-02 已按《待确认问题清单-B反馈记录-v0.1》和用户确认的分支基线记录在第 3 节；残余为正式 v1 变更单与 C18 外部条件；所有 C01–C18 的“未验项”显式记录，无虚假通过。
- **不照抄**：模块切分、数据口径、单次解析/公式探测/hook 复用/证据校验均按当前真实源码与 01/05 契约重写，未复制方案原文段落作为实现要求。

### 10.2 版本记录

| 版本 | 日期 | 变化 | 状态 |
|---|---|---|---|
| v0.1 | 2026-12-17 | 初始设计与计划；完成基线源码核查、角色文件边界、双入口与 05 样例推演、P0/P1 任务分解、C01–C18 映射、D1–D12 待确认事项 | 待 A、B 当面确认；未实施、未验证 |
| v0.2 | 2026-12-18 | 按《待确认问题清单-B反馈记录-v0.1》与用户确认的分支基线一致修订：① 冻结基线（B `main @ 747bced7…`，A `x-x` 同基线）与显式 `controller_profile`/C02 口径；② B 负责支持格式 `ensure_standard_zip`/规范化 sha256，A 不二次归一化，不支持格式由 A 判 `unsupported` 不打开；③ options 未知键/双不变量/`enable_semantic_search=true` 统一拒绝，`enabled=false` 防御骨架确认；④ 权限/脱敏分工与机器可读 `reason_code`/`missing`/warnings 字段，`match_text` 仅由证据派生；⑤ 确认 groups 含单行、`partial`+规范性未决⇒`critical_unresolved=true`、仅解释/参考引用结果级 `none` 保留 refs；⑥ 2.3.1 完整属性/单位词表与未知属性处理、`PARSE_VERSION`/`RESOLVE_VERSION`/`PROMPT_VERSION` 与 bundle `versions`；⑦ P1 `prompts.py`、payload `messages`/`prompt_version`（走 v1 变更单）、B 错误字典与取消透传；⑧ 物理行 row_key、逻辑重复 `duplicate_rows`、B `unit_key` 分片公式与 `find_requirement` 重复 ID 规则；⑨ 测试父包由 B 创建、仅 A 写 `a/`；⑩ 更新 P0/P1 任务、验收映射与版本记录 | 已按双方共识修订；未实施、未验证 |
