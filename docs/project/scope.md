# 项目范围说明

本文档用于说明 **ICD工具原型** 的项目范围、输入输出边界和当前版本限制。当前版本包含 V4 反向管线（HLR→EoICD 正确性比对）与正向完整性分析管线（EoICD→HLR 漏写检查）；V3 旧范围已随 V3 代码移除（见 ADR-002）。

## 1. 项目定位

ICD工具原型 是一套双向覆盖性分析工具：

- **反向**（HLR → EoICD）：从软件高层需求（HLR）出发，判断每条 HLR 是否在 EoICD 文档（PubSub Excel）里有对应的接口定义；如缺失或不匹配，输出差异报告；
- **正向**（EoICD → HLR）：从 EoICD 源文件出发，检查每个业务对象是否在 HLR 正文中被对应描述，识别漏写并输出完整性分析报告与明细。

当前版本定位为本地演示原型，重点验证以下能力：

1. EoICD PubSub Excel 与 HLR 需求文件（.docx / .xlsx）解析；
2. HLR 需求 AI 标注；
3. HLR→EoICD 反向匹配（含追溯表预筛选）；
4. 多模型裁判与 Review Agent 共识评分；
5. 条目化清单与差异分析报告（均为 xlsx）输出；
6. EoICD→HLR 多 judge 正向完整性分析（含追溯范围分析）。

## 2. 当前支持范围

工具输入包括：

1. **HLR 需求文件**（必填）：反向管线支持 .docx（从「软件需求」章节下的需求表中提取字段）与 .xlsx 需求清单（按 Sheet 表头定位字段，表头映射复用各控制器 profile 的 `field_map`；其他系统通过自定义表格样式手动标注，详见第 8.2.2 节）；正向管线支持 .docx 与 .xlsx 扁平需求清单；统一命名为 `hlr_word_file`。
2. **EoICD Publisher PubSub Excel**（与 Subscriber 二选一）：`.xlsx`，命名为 `eoicd_publisher_file`。
3. **EoICD Subscriber PubSub Excel**（与 Publisher 二选一）：`.xlsx`，命名为 `eoicd_subscriber_file`。
4. **追溯 Excel**（可选，0-N 个）：设备→HLR / 设备→ICD 追溯表，启用预筛选时必填，命名为 `traceability_files`。

工具输出（6 类对外 + 8 类内部 JSON）包括：

1. `EoICD条目化清单.xlsx` — EoICD 条目结构化清单（HL vs leaf 属性表）。
2. `EoICD与SWHLR单模型差异分析报告_DeepSeek.xlsx` — DeepSeek 单模型裁判结论；6 个 Sheet（说明与统计 / 汇总 / 不一致 / 待确认 / 已覆盖 / 无匹配），含需求原文与详细 ICD 信息。
3. `EoICD与SWHLR单模型差异分析报告_MiniMax.xlsx` — MiniMax 单模型裁判结论（当前 mock fallback，内容同上）。
4. `EoICD与SWHLR单模型差异分析报告_Qwen.xlsx` — Qwen 单模型裁判结论（当前 mock fallback，内容同上）。
5. `EoICD与SWHLR多模型差异分析报告.xlsx` — 3 模型共识 + Review Agent 复核 + 星级 1-5；同样 6 个 Sheet，含不一致属性、共识与星级列。
6. `EoICD与SWHLR不一致问题清单.xlsx` — 人读版逐条分析，仅包含最终判定为「不一致」的条目；固定六列——需求编号 / 对应需求原文 / ICD信息 / 差异类型 / 不一致点 / 分析，ICD 信息按 EoICD 块与关键属性分组，不一致点按条目 / 依据分段留空行，底部附通用的「ICD信息路径说明」，不一致点用红色加粗标出（DeepSeek 润色，失败回退规则文字）。
7. 8 个内部 JSON 中间产物（按 ADR-001 D7 **不**作为下载 API 暴露；唯一例外：`reverse_matches.json` 按用户要求开放**只读查看**入口——历史结果页新标签页内联渲染、非下载，见 `docs/architecture/api.md` 第 10 / 14.4 节）：
   - `multi_judge_results.json` / `consensus_results.json` / `reverse_matches.json` / `reverse_report.json`
   - `eoicd_requirements.json` / `hlr_requirements.json` / `hlr_labels.json` / `analysis_report_data.json`

> `analysis_report_data.json` 体积小且任务完成后**保留**，供后续「勾选确认条目后导出」阶段复用；其余可清理中间产物仍按原规则处理。

> **说明**：EoICD PubSub Excel 解析阶段会生成**多层级属性**（HL 高层 / DP 数据点 / RP 接收参数，带 `layer_type` / `side`）；后续 `SignalProfile` 聚类才**只取 leaf 层 DP/RP 条目**（`layer_type ∈ {DP, RP}`，见 `matching/signal_profiler.py`）。

### 2.1 用户登录、账号隔离与四种角色（阶段 A，ADR-007 / ADR-010 / ADR-011）

当前范围新增以下能力：

1. **用户登录**：用户名 + 密码登录，登录态通过 HttpOnly Cookie 保持；账号由管理员创建、重置密码、锁定 / 解锁、设置密级、软删除，不开放自注册、邮箱验证、找回密码邮件、单点登录或 LDAP/AD 对接。
2. **四种角色**：业务用户（默认）、系统管理员、授权管理员、审计管理员；一人一角色，旧字段 `is_superuser` 保留兼容并由角色派生。
3. **账号隔离**：除管理员外，每个账号只能查看、下载、继续、终止、放弃自己的任务与结果，不能删除任务（历史删除仅管理员）；管理员可查看、下载、终止、删除全部账号的任务与结果。
4. **旧任务归属**：升级前已存在的任务目录没有归属信息，只对管理员可见、可下载、可删除；不做事后批量迁移。
5. **全局配置权限**：模型设置（`/settings`）仅管理员可读写；HLR 表格样式的新建 / 修改 / 删除仅管理员可操作，普通用户可查看、扫描、试解析 HLR 样式。
6. **前端入口**：登录页、登录守卫、当前用户展示与退出登录、管理员用户管理与组织机构页、授权审批页、审计中心与审计管理员日志页；非管理员不显示模型设置、用户管理、组织机构、历史删除与 HLR 样式写入入口；登录后按角色跳转（授权管理员进入授权审批，审计管理员进入审计中心）。

### 2.2 审计管理员与审计日志（ADR-010）

1. **审计管理员**：可查看业务用户、系统管理员与授权管理员的登录日志、操作日志，以及系统运行状态；只能使用审计中心（登录 / 登出 / 本人信息 / 健康检查以外接口 403）。
2. **系统管理员**：不可进入审计中心（页面与接口均 403），保留业务与账号 / 组织管理权限；账号与组织写操作需授权管理员审批。
3. **日志信息项**：时间（展示为北京时间）、IP、客户端、操作人 / 角色、操作模块、操作类型、操作内容、操作结果、对象、详情、错误信息、耗时；模块 / 动作 / 角色 / 结果等代码值统一翻译为中文，支持中文关键词检索。
4. **查询能力**：按时间范围、类别、模块、动作、结果、操作人、角色、IP、关键词组合查询；服务端分页；日志明细抽屉查看。
5. **系统运行监控**：API 容器与 Worker 容器的内存 / CPU、任务进程数与各任务资源占用、运行中任务按用户聚合、Redis 队列、Mongo / Redis 健康与延迟、最近 1 小时趋势；阈值内存 75% / 90%、CPU 85% / 95%、磁盘 80% / 90%、Worker 心跳 15s。
6. **保留与边界**：审计日志永久保留，v1 不提供删除与 CSV 导出；不记录密码、令牌、Cookie、API Key 与文件内容；不挂载 `docker.sock`、不做宿主机级监控；任务级资源只展示不设阈值。

### 2.3 三员分立与授权审批（ADR-011）

1. **授权管理员**：严格独立账号，只能审批系统管理员提交的变更申请，并只读查看审计管理员自身的登录 / 操作日志；不能使用业务功能或管理系统。
2. **变更工单**：系统管理员的账号与组织机构写操作（新建、资料、密码、锁定 / 解锁、角色、密级、删除、组织增删改）提交工单，授权管理员通过后才生效；支持查看、撤回、驳回与撤销。
3. **撤销**：管理员对已生效且可撤销的操作发起撤销申请，仍需授权管理员审批；密码重置不可撤销。
4. **安全约束**：申请人不能审批自己的申请；同一目标同类操作待审批时不可重复提交；审批期间目标被改动则执行失败，不覆盖；密码只存哈希；最后活跃管理员 / 授权管理员受保护。
5. **用户信息与密级**：用户增加姓名、密级（公开 / 普通商密，仅记录展示，不参与访问控制）与单组织归属；删除为软删除，信息保留、用户名不可复用、可撤销恢复。
6. **组织机构**：树形多级、软删除保留；同一上级下重名、编码重复、移动到子孙节点、存在成员或子组织时删除均被拒绝。
7. **角色边界**：四个角色为系统内置，不提供运行期角色增删改、角色权限配置与菜单权限配置；管理员可在用户管理页查看只读角色说明。

存储边界：

- **MongoDB 存账号、组织机构、变更工单与审计日志**（账号：用户名、密码哈希、启用状态、角色、密级、组织、姓名、软删除与版本字段；组织：`organizations`；工单：`change_requests`；审计日志：`audit_logs`），不存任务、分析产物、设置或 HLR 样式；
- 任务归属写入 `job.json` manifest；分析产物仍落 `backend/output/v4/{job_id}/`，模型设置与 HLR 样式仍落 `backend/output/` 下的 JSON 文件；运行指标存 Redis（短期 TTL）；
- **阶段 B（任务 / 产物入库）不在本期范围**；Windows 桌面打包版本阶段暂停交付，只保证内网服务器 Docker 部署。

## 3. 当前不支持范围

当前版本暂不支持以下内容：

1. EICD 处理；
2. MICD 处理；
3. 通用 ICD 文档处理；
4. EoICD Word 主文件解析（V4 仅需 PubSub Excel）；
5. 多项目管理；
6. 用户自助注册、邮箱验证、找回密码、单点登录、LDAP/AD 对接；
7. 自定义角色、一人多角色、角色权限配置与菜单权限配置（四个角色为系统内置：业务用户 / 系统管理员 / 授权管理员 / 审计管理员）；审计日志删除、CSV 导出与宿主机级监控；
8. 在线协同编辑；
9. 任务与分析产物入库（阶段 B；MongoDB 仅存账号、组织、工单与审计日志）；
10. 云端部署；
11. 通用企业级工作流引擎（仅实现账号 / 组织变更的线性审批，不含会签、条件分支、消息通知等）；
12. 密级访问控制（密级仅记录与展示，不限制任务 / 结果可见性）；
13. 正式生产环境发布；
13. Windows 桌面打包交付（本阶段暂停，见 ADR-007）。

### 8.2.1 V4 Controller Profile（Issue #63 / Issue #74）

V4 通过 `controller_profile` 字段控制输入解析规则，反向正确性分析支持 `ams` / `fgmc` / `hscu` / `rpdu` / `generic` 五种系统类型。上传 HLR 文件后提供内置系统类型自动识别辅助（仅 `ams` / `fgmc` / `hscu` / `rpdu`，RPDU 仅 `.xlsx`）：识别明确时自动预填且可修改；识别不明确、未识别或失败时不自动选择，由用户手动选择；`generic`（其他系统）只能手动选择并须配置自定义 HLR 表格样式。提交任务时始终显式携带用户确认后的 `controller_profile`。

| profile id | 适用控制器 | 术语表位置 | HLR 需求表结构 | 追溯表文件名 |
| --- | --- | --- | --- | --- |
| `ams` | 空气管理系统控制器 | `tables[0]` | ≥ 8 行 × ≥ 2 列 | `设备需求与系统ICD追溯表.xlsx` + `单模块需求矩阵分析（设备2软件高层）-裁剪.xlsx`（精确名） |
| `fgmc` | 燃油测量管理计算机 | `tables[1]` | ≥ 12 行 × ≥ 2 列（含"是否为需求"= "否" 过滤） | `*追溯*.xlsx` + `*矩阵分析*.xlsx`（glob 模式） |
| `hscu` | 液压系统控制单元 | 关键字扫描（首行含"缩略语/缩写"的表；未命中 → 空） | 全表扫描；「需求ID」行头 + 值以 `FSF29` 开头；跳过登记写入 `parse_warnings`（行标签用 `需求正文` 而非 `需求中文`） | `附件1*需求*ICD*.xlsx` + `*液压*单模块需求矩阵*.xlsx` |
| `rpdu` | 远程功率分配单元（Issue #74） | N/A（Excel 无术语表） | `.xlsx` 需求清单：按表头定位（旧版式 A/B/C → 需求编号 / 模块名称 / 需求内容 作为兜底） | `*配电系统需求与EoICD追溯表*.xlsx` + `*单模块需求矩阵分析*.xlsx`（header 关键字自适应） |
| `generic` | 其他系统（通用） | 由自定义样式驱动 | 无内置规则，必须配置自定义 HLR 表格样式（至少映射需求编号与需求正文） | 不支持追溯预筛 |

profile 配置位于 `backend/app/v4/profiles/{id}/config.yaml`，覆盖 HLR 字段映射、分类关键词（analog / discrete / bus 等）、追溯表配置和 AI 标注示例四类内容。

Excel 需求清单与 Word 共用同一份 `hlr_parser.field_map`：Word 按行标签匹配，Excel 按表头行匹配；表头字段可比 Word 多、少或一致，未映射列忽略、缺失字段留空，仅需求编号与需求正文为必需。四类内置控制器按各自 profile 别名自动解析；其他控制器与 Word 一样，通过自定义表格样式手动标注（`.docx` 扫表格行标签、`.xlsx` 扫 Sheet 表头，映射规则相同）。

追溯表文件定位为「模式优先 + 内容兜底」：先按上表模式匹配文件名；某张表未命中模式时按内容判型自动识别（表 1 = 任一 sheet 首个非空行同时含 ERD 与 ICD 列头关键词；表 2 = 前 50 行内含 `_HLR_` 高层需求编号），以适配改名（版本后缀、落盘清洗、编码降级）后的文件；两类判定均不命中时仍报「输入文件缺失」（任务失败）。候选池按 `.xlsx` 扩展名收集、不区分大小写。

当前前端正确性分析任务始终显式提交 `controller_profile`；仅未提交 `reference_options` / `attachment_files_options` 的旧请求省略该字段时保留历史兼容行为（由后端按文件内容自动识别 `ams` / `fgmc` / `hscu` / `rpdu`，不覆盖 `generic`）。

如需扩展新的系统类型或解析规则，应通过新的 Issue、设计文档或 ADR 明确。

### 8.2.2 Profile 扩展维度（Issue #74）

Issue #74 在不破坏 AMS/FGMC/HSCU 既有行为（默认全部关闭）的前提下，为后续 controller 接入预留了三个 profile 维度的扩展点：

1. **HLR 解析驱动**：`hlr_parser_driver.driver` 声明 profile 的原生 HLR 格式（`docx` 默认 / `xlsx`，如 RPDU）。`parsers/hlr_parser_factory.py::create_hlr_parser` 按扩展名分发；`.xlsx` 一律走表头驱动解析（复用 `field_map`），`driver: xlsx` 的 profile 在表头无法识别时回退旧版 A/B/C 布局，保证存量 Excel 文件行为不变。
2. **追溯表解析策略**：`trace_strategy` 选择 `profile_columns`（默认，硬编码列索引，AMS/FGMC/HSCU）或 `header_adaptive`（RPDU，按 header 关键字扫描定位列）。
3. **反向匹配增强开关**：`matcher` 段四个 boolean/int 开关（中文后缀剥离、方向软约束、信号编号加分、top_k 候选窗口），RPDU 全部启用，其余 profile 全部默认关闭。
4. **HLR 整篇文档适配维度**（HSCU 整篇 HLR 适配）：`hlr_parser.glossary_locate.mode` 选择 `index`（默认，= 现状）或 `keyword_scan`（关键字全表扫描定位术语表）；`hlr_parser.requirement_scan` 选择 `after_glossary`（默认，= 现状）或 `all_tables` 需求表全表扫描，并可选 `id_pattern` 值形态校验与 `register_skipped` 跳过登记（写入解析产物 `hlr_requirements.json` 的 `parse_warnings` 字段，**非空才出现**）；`hlr_preprocess.label_catalog` 将标签总览目录表识别参数声明化（`min_columns` / `min_rows` / 表头关键字角色定位 `header_keywords` / `channel_suffix_pattern`）。仅 HSCU 启用；其余 profile 默认关闭。

所有增强默认关闭 → 不影响 AMS/FGMC/HSCU 输出字节一致（HSCU 的 HLR 解析产物经实测亦逐字节一致，见开发纪要）。

## 4. 输入边界

| 字段 | 扩展名 | 大小限制 | 必填 |
| --- | --- | --- | --- |
| `hlr_word_file` | `.docx` / `.xlsx`（反向与正向均支持） | ≤ 50 MB | 是 |
| `eoicd_publisher_file` | `.xlsx` | ≤ 50 MB | 二选一 |
| `eoicd_subscriber_file` | `.xlsx` | ≤ 50 MB | 二选一 |
| `traceability_files` (list) | `.xlsx` | ≤ 50 MB / 文件 | 0-N；启用 `enable_traceability_prefilter=true` 时建议 ≥1 |

整请求 ≤ 200 MB。

文件名校验：仅保留 `[A-Za-z0-9._\-一-龥]`，否则替换为 `_`（V4 `coverage._safe_filename()` 实现）。

输入文件只在预处理阶段解析一次，后续流程复用解析后的结构化数据。当前版本不保证处理所有历史格式、扫描件、图片化表格或严重非结构化文档。

## 5. 输出边界

6 类对外下载对应 `V4_OUTPUT_FILES` 常量（`backend/app/api/v4/runner.py`）。当前稳定版本：

```text
eoicd_xlsx                  -> EoICD条目化清单.xlsx
consistency_deepseek_xlsx   -> EoICD与SWHLR单模型差异分析报告_DeepSeek.xlsx
consistency_minimax_xlsx    -> EoICD与SWHLR单模型差异分析报告_MiniMax.xlsx
consistency_qwen_xlsx       -> EoICD与SWHLR单模型差异分析报告_Qwen.xlsx
consensus_xlsx              -> EoICD与SWHLR多模型差异分析报告.xlsx
analysis_xlsx               -> EoICD与SWHLR不一致问题清单.xlsx
```

当前版本输出结果用于辅助需求整理和差异分析，不替代人工工程判断；输出结果应尽量保留来源信息，便于人工追溯。

## 6. 当前版本限制

当前版本为原型阶段，存在以下限制：

1. 优先保证端到端流程可运行，不追求完整产品化能力；
2. 优先支持典型 EoICD 输入样例，不保证覆盖所有文档格式；
3. 生成结果和差异分析结果需要人工复核；
4. 多模型裁判结果仅作为判定依据，Review Agent 共识给出可靠度星级；
5. 工具输出不作为最终适航、审查或交付结论。

## 7. 范围变更原则

如需调整项目范围，应遵守以下原则：

1. 范围变化应先通过 Issue 明确；
2. 涉及重大方向变化时，应新增 ADR 记录；
3. 修改范围后，应同步更新本文档；
4. 不应在普通开发任务中顺手扩大项目范围。

## 8. V4 mock 行为与真实 LLM 行为

V4 当前 LLM 接入现状：

- DeepSeek 真实接入（`backend/app/v4/llm/deepseek_client.py`，含 URL 幂等 /v1 拼接修复）。
- MiniMax / Qwen 走 `get_llm("minimax")` / `get_llm("qwen")` 时**仍**固定返回 `MockLLMClient`（`backend/app/v4/llm/factory.py`），与 V3 移除前行为一致。
- V4 `mock_models` 字段（`/result.mock_models` + `/status.mock_models`）按 D5 规则从 `multi_judge_results.json.providers ∩ {"minimax","qwen"}` 自动提取，无需前端配置。
- 前端若要按 `mock_models` 区分「哪些是真实 / 哪些是 mock」，可以按列表内容判别。

V4 MiniMax / Qwen 真实 Provider 接入留作后续 Issue。

## 9. V4 bug 与局限声明

| 编号 | 现象 | 状态 |
| --- | --- | --- |
| BUG-20260728-001 | `backend/.env` 仍含真实 DeepSeek / MiniMax Key（已多次实调消费） | 建议轮换；记为 debug-log |
| BUG-20260728-002 | MSYS bash 编码降级导致上传中文文件名变成 `______________.xlsx`；V4 `_discover_trace_files` 已 glob 兜底，但前端 Content-Disposition 头标准化 deferred | 后续 Issue |
| BUG-20260728-003 | V4 `pipeline.py` 与 `runner.V4_OUTPUT_FILES` 文件名常量双重硬编码 | 后续 Issue |
| BUG-20260728-004 | V4 `factory.py` / `mock_llm.py` 直接 `os.getenv` 绕开 `config.py` module attr | 后续 Issue |
| BUG-20260728-005 | 4 处 retry + temperature 模板近相同（`semantic_judge.py × 2` + `review_agent.py` + `hlr_labeler.py`） | 后续 Issue |
| BUG-20260728-006 | `runner.py` 写完 `job.result` 后 `/result` endpoint 又重读盘 | 后续 Issue（不阻塞使用） |
| 局限 | `SYSTEM_PROMPT` 在 hlr_labeler.py 内嵌 vs `comparison/*.py` 走 `app.prompts.load_prompt` 的 .md | 后续 Issue（不阻塞使用） |
| 局限 | V4 多模型对比结果仍非真实（MiniMax / Qwen 走 mock） | 后续 Issue |

## 10. V4 范围变更原则

1. V4 输出文档命名变更须同步更新本节 §5 与 `docs/architecture/api.md` §7；
2. 启用新的 V4 LLM provider（如 `minimax` / `qwen` 真实接入）须同步更新本节 §8 + ADR-001 + `backend/app/v4/llm/factory.py`；
3. 改变 V4 反向管线的步骤（增加 stage）须同步更新 `docs/project/workflow.md`。
