# 角色 A 对 B 反馈记录的确认回复

- **回复版本**：v0.1（2026-12-18）
- **回复对象**：B《待确认问题清单-B反馈记录-v0.1》（2026-12-18）
- **对照计划**：`A-plan.md` v0.2（2026-12-18）
- **总体结论**：A 确认 B 反馈中的 15 项“同意”及 2 项“修改”均接受；双方确认项已闭环，无剩余阻塞设计确认问题。A 已按本回复更新 `A-plan.md` 至 v0.2；P0 可按双方确认口径推进，A 不提前实施 P1。

## 一、基线与一致性执行结论（已确认）

| 项目 | 确认结果 |
|---|---|
| B 基线 | 分支 `main`，`HEAD = 747bced7d505c4b050b80d2fefd0c6a497728776`，`VERSION = 4.1.2` |
| A 基线 | 分支 `x-x`，`HEAD = 82e43c36ff10d3c33c319ba6b0988d5e54822fca`；其父提交为 `747bced7d505c4b050b80d2fefd0c6a497728776` |
| 差异说明 | A 的 `x-x` 相对 B 基线仅多 1 个提交 `82e43c3 feat:上传reverse-pair文件夹`，`git show --stat 82e43c3` 显示仅新增 `docs/development/reverse-pair/` 下 12 个资料文件（1861 行），未改动 `backend/`、`frontend/` 代码或测试；因此双方**业务代码/测试基线一致**，`VERSION` 均为 4.1.2 |
| 冻结口径 | 以 `747bced7d505c4b050b80d2fefd0c6a497728776` 为共同代码基线；A 的 `x-x` 额外提交仅作为只读参考包引入，不计为业务差异。双方不切换分支；后续如出现超出上述范围的分支差异，先列出 diff 并当面确认后再实施 |
| 执行结论 | 双方计划与接口口径一致，基线已冻结；A 按 `A-plan.md` v0.2 执行 P0（不提前做 P1）；B 按修订后的 B-plan v0.2 执行 P0；跨角色问题只列请求，不改对方文件；正式 v1 变更单（P1 传输字段与可选机器字段）与 C18 真实模型/指标外部条件不阻塞 P0，按计划在对应阶段落实/标“待验” |

## 二、A 对 7 个闭环点的最终确认

1. **P0-01 基线、显式 profile 与 C02 口径**：A 确认 `x-x` 与 B 基线代码一致（见上表）；同意启用引用时要求显式 `controller_profile`，允许范围沿用现有白名单（`ams`、`fgmc`、`hscu`、`rpdu`、`generic`），`fsecu` 本轮不放开；上传时 `coverage._detect_system_type` 预读与“有效解析”分开计数，C02 仅统计 `parse_inputs` 内主文档/已选附件解析。
2. **P0-03 options 契约**：A 同意统一拒绝，不保留“warning 后继续”：未知键严格拒绝（仅作用于新 `reference_options`，旧 manifest 缺省字段保持关闭兼容）；`enable_evidence_validation=false` 与 `preserve_original_content=false` 均拒绝；`enabled=false` 且显式权限 true 由 B 返回 422；`enable_semantic_search=true` 由 B 返回 422/明确不支持，A 的 `normalize_options` 同步抛 `ValueError`；A 测试不宣称支持向量；P0 不调用 `invoke`。
3. **P0-04 机器可读来源与权限**：A 确认为 `groups`/`match_text`/`reason` 提供机器可读来源：`groups[].evidence_ids`/`row_keys`、`evidence[].doc_id`/`row_key`/`assertion`、`refs[].candidates[].doc_id`/`evidence_ids`、`reason_code`/`missing`、`warnings[].code`/`doc_id`/`row_key`。A 同意 `match_text` 只由 `evidence_ids`/`row_keys` 派生、仅作匹配线索、进入匹配副本前按来源权限过滤，不能作为证据或裁判输入；B 只用 `evidence.assertions` 与结构化来源生成下游文本，不直接输出自由文本 `match_text`/`reason`。A 照常解析 `model_allowed=false`/`report_allowed=false` 的已选文件并返回内部证据与 `doc_id`，B 统一裁剪/脱敏；`report_allowed=false` 仅安全原因码与人工确认提示；`main` 沿用现有可送模型策略。
4. **P0-06 状态与 `none` 边界**：A 确认：结果级状态只按规范性引用汇总；部分证据已确认但仍有规范性未决时 `status=partial` 且 `critical_unresolved=true`；`critical_unresolved=true` 当且仅当规范性引用未 `resolved` 且未被同范围其他已确认证据完整覆盖；无已确认证据时优先级 `conflict > missing > ambiguous > unsupported`；仅有解释性/参考性引用时结果级可为 `status=none` 但必须保留 `refs`，B 不把 `status=none` 等同于“无引用”，非规范性引用不阻碍 covered（仅辅助/安全提示）；响应保持 05 v1 必填字段形状，`conflict`/`ambiguous` 用 `candidates`+`reason`+`warnings` 表达；新增可选机器字段走正式 v1 变更单与两侧失败用例。
5. **P0-07 附件异常边界**：A 确认：B 将全部已选附件按 01 传入 `parse_inputs`；支持格式传规范化路径，不支持格式（如 `.pdf`）原样传路径、不做 `ensure_standard_zip`、不解析，仅字节级快照/哈希；A 在打开前按扩展名/格式判定 `unsupported` 并写入状态/`warnings`，不调用不支持的解析器、不计解析打开；主文档解析失败向上抛，附件缺失/损坏/不支持由 A 隔离处理，B 不重复生成第二套原因码；两侧分别测试。
6. **P0-08 属性/单位词表与版本常量**：A 确认已发布完整规范词表、别名、单位映射和未知属性处理（见 `A-plan.md` v0.2 第 2.3.1 节），`attribute` 使用现有 EoICD/config 字段名，`raw_value` 保持原字符串、单位规范到 `ms`/`bit` 等，未知属性不猜列并记 `UNMAPPED_ATTRIBUTE`；A 提供 `SCHEMA_VERSION="1"`、`PARSE_VERSION`、`RESOLVE_VERSION`、`PROMPT_VERSION` 常量及 bundle 顶层 `versions`（P0 先提供解析/消解版本，随 `schema_version` 说明），B 写入 `parse_meta`/指纹，不改变 response 必填字段。
7. **P1-04 内部键与重复 ID 规则**：A 确认 `req_key=main:{ordinal}` 为唯一需求身份贯穿 anchors/results/groups 与证据归属，原始 `hlr_id` 原样保留；A 确认 B 公示的 `stable_group_token = sha256(group_id.encode("utf-8")).hexdigest()[:12]` 与 `unit_key = f"{req_key}|g:{stable_group_token}|s:{shard_index}"`（`shard_index` 从 0 起，无分片也记 `s:0`）；A 的 `LocatorIndex.find_requirement` 对重复 `hlr_id` 返回全部候选，按 ordinal/位置消歧，无法唯一时判 `ambiguous`，禁止取第一条；A 在 P0 增加两条同 `hlr_id` 不串的测试，B 增加标签/匹配/追溯/报告回归。

## 三、其余已确认项（摘要）

- **P0-02**：B 对主文档和已选支持附件做 `ensure_standard_zip` 生成规范化工作副本（原件保留），`sha256` 按规范化后实际解析文件计算；`doc_id` 为主文档 `main`、附件 `att-{index}`；A 不二次归一化、原样回显 `sha256`；不支持格式不归一化；规范化失败不中断主流程，按安全原因码对齐 A 附件错误隔离口径。
- **P0-05**：所有已确认结果（含单行）输出 `groups`（单行 `main:0/g1` 合法）；B 为每个 group 建 unit；B 修订原“groups 仅含需匹配单元”表述；`match_text` 仅作匹配线索并按权限过滤。
- **P0-09**：A 确认 `enabled=false` 误调用时只防御性解析主文档一次、不读附件、返回空 blocks/anchors 骨架不抛错；B 保证关闭时不调用 A、不写四份引用文件；双方分别测试。
- **P1-01**：A 确认提供 `references/prompts.py` 与 `PROMPT_VERSION`；payload 在 05 逻辑键上增加 `messages`/`prompt_version`（及可选温度/`max_tokens` 建议），走正式 v1 变更单、兼容性与两侧失败用例；B 不导入/不重写 A 提示词，只校验形状/大小/来源权限后不透明转发；非取消失败 B 返回 `{"error_code","retryable"}`，A 识别后按证据不足降级；`JobCancelled` 原样传播；缓存 key 纳入 `prompt_version`、provider/model、参数、payload 摘要与来源摘要；`source_doc_ids` 仅限已选且 `model_allowed=true`（`main` 沿用现有策略）。
- **P1-02**：B 不新增 `version` 字段；A 从文件名/文档元数据推断版本写入 `documents`；同名多版本未指定=`ambiguous`，明确适用且值不同=`conflict`，不自动选最新版本。
- **P1-03**：A 输出稳定 `group_id`、完整 `row_keys`/`expected_row_keys`（不受 `max_candidate_blocks` 截断）；B 按 `reference_max_unit_rows`（建议默认 200，可配置）顺序分片，不改行集合、不重排、不改 `expected_row_keys`；`row_key` 为物理行身份，同内容不同物理行不同 key；`duplicate_rows` 仅 A 标记的逻辑重复行，不是重复 row_key，重复 row_key 视为异常并拒绝 covered；超预算不删行、记未决并禁止 covered。
- **P1-04 补充**：A 确认同一物理行被多个需求引用可共用 row_key，由 group/evidence 归属区分，不判重复行。
- **P1-05**：A 确认不实现向量、不做空实现，`enable_semantic_search=true` 按 P0-03 统一拒绝；默认复用现有 DeepSeek/runtime model 设置；A 在 payload 提供 `prompt_version` 与温度/`max_tokens` 建议，B 持超时/重试/并发硬上限并纳入指纹/缓存（`reference_invoke`），记录实际 provider/model/参数，token 按现有口径计入；模型只做 `detect`/`disambiguate` 候选与意图，证据值回查 bundle；无可靠来源/校验失败不生成证据，正常简略需求不误补，仅明确规范性引用意图且存在规范性缺口时 `critical_unresolved=true`。
- **P1-06**：A 确认真实模型仅在获准脱敏留出样本、可用模型服务/密钥与三组条件具备后运行；跑前由 A/B 负责人冻结指标分母与目标值并写入交付记录；未运行项明确标“待验”，离线桩不冒充真实模型结果；外部条件单列待外部确认。
- **P-01**：A 确认四份引用 JSON 不公开下载、仅任务目录内部文件；A 的 `resolve` 不读这些文件、不重开源文件；日志只记计数/耗时/原因码/`doc_id`，不记正文/路径/Sheet/单元格/原值/模型原始返回。
- **P-02**：A 确认决策方只写 A–B（A 为负责人），产品/安全/部署/运维/验收改为外部约束/后续待外部确认；测试父包 `backend/reference_tests/__init__.py` 与 `b/`、`integration/` 由 B 创建，A 只创建/修改 `a/` 下文件，双方不重复改同一路径。

## 四、执行约定

1. **计划版本**：A 已更新 `A-plan.md` v0.2；请 B 更新 `B-plan.md` v0.2（基线、ZIP/sha、options、脱敏来源、groups/match_text、状态门控、附件异常、属性词表/版本、duplicate_rows/row_key/unit_key、决策方与测试包）。
2. **实施范围**：A 仅实施 P0（`A-plan.md` P0-1～P0-8），不提前实施 P1；完成后交付 `docs/development/reverse-work/A/A-P0.md`（版本、变更清单、函数签名、输入输出、脱敏例子、共享差异、命令与结果、风险/未覆盖项）。
3. **未决事项边界**：正式 v1 变更单（P1 传输字段与可选机器字段）与 C18 真实模型/指标/部署环境外部条件不阻塞 P0；未测试项统一标“待验”，离线桩不冒充真实模型或真实来源验收。
4. **文件边界**：A 只改 `backend/app/v4/references/`、`backend/app/v4/parsers/` HLR 解析相关文件、`backend/app/v4/profiles/__init__.py` 与 `profiles/hscu/hooks.py` 复用 hook、`backend/reference_tests/a/`、`docs/development/reverse-work/A/`；不修改 B 负责的 `pipeline.py`、`models.py`、`reference_integration/`、API/前端、`backend/reference_tests/b/`、`integration/` 或公共资料；不执行 Git 协作操作。

确认无误后，A 按已冻结基线与本回复结论进入 P0 实施。
