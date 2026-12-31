# 变更记录

本文档记录 ICD工具原型 的版本级变化。

## [Unreleased] - 2026-12-31

### Changed

- **业务用户任务排队与串行执行（ADR-018，修订 ADR-013）**：业务用户同一时刻仍只真正运行 1 个任务，但不再因已有活动任务返回 429，可连续提交 / 续跑多个任务进入账号 FIFO 队列，前一个任务完成、失败、取消、放弃或被 reaper 收尾后自动开始下一个。Celery 模式下排队任务不投递 Celery，manifest 新增 `serialize_per_user` / `user_queue_waiting` / `queued_at`；API 与 Worker 通过 Redis 分布式锁串行化检查与推进，Worker 结束、API 取消 / 强制终止 / 放弃、reaper 收尾、API 启动与每 10 秒周期巡检均会推进队首；管理员不受每账号限制。inline 调度器对业务用户同样按账号串行 FIFO。前端处理中页面新增「新建任务」入口（当前任务后台继续运行），未完成任务列表展示排队提示。任务状态枚举、API 响应结构、管线与输出不变。

### Fixed

- **反向冻结裁判路径恢复逐需求实时进度**：F3 冻结快照路径进入 Step 4 时立即上报并落盘 `case_index=0` / `case_total`，前端同时识别冻结启动横幅的 `candidates=` 与旧路径的 `providers=`；每案完成持久提交或从决定账本恢复后，按实际回调顺序上报单调计数并追加 `[multi]` 摘要，逐案计数、快速判断面板、近期结果、预计剩余时间与逐实例状态重新可用。逐实例状态只取 `MultiJudgeResult.judgments` 中实际采用的有效成功结果，失败及未采用候选不计入已采用状态；K=0 作为已完成事项回报，不把它当成调用成功或已采用。进度和摘要属于尽力观测，其普通异常不进入裁判失败面；不改变调度、竞态、准入、投票、采用、恢复、报告或 API 字段，旧任务已落盘记录与旧 `providers=` 路径保持兼容。

## [Unreleased] - 2026-12-30

### Changed

- **反向模型角色可在前端配置（仅反向）**：系统管理员在「模型设置」页可为每个可用实例勾选裁判 / 标签 / 评审（共识）/ 润色四类角色；`settings.json` 升为 schema v3（兼容读取 v1/v2），按实例保存非秘密 `roles` 覆盖，`roles:null` 清除覆盖回 YAML 默认；保存时校验每个角色至少有一个启用且已配置密钥的显式声明实例。`judge` 多选全部参赛（每案仍取最先成功的至多 3 个），`labeler / reviewer / narrator` 多选按模型注册表实例顺序组成回退替补链（与勾选顺序无关，首个成功即采用）；GET `/settings` 返回 `default_roles`、`overridden.roles` 与解析后的 `role_resolution`。反向 Step 2 标签改为消费冻结 `roles["labeler"]` 链（默认仅 deepseek，提示词/参数/默认行为不变）；正向管线未改。
- **评审最终分析正文中的裁判名按实际调用模型填写**：快照路径评审提示词把自然语言叙述中的裁判称呼切到实际调用模型名（provider 返回模型优先，否则冻结生效配置模型；同案重名附实例标识），结构化 `providers / consistent_agents / divergent_agents` 继续使用实例标识并支持唯一模型名别名回映射；模板改动使旧路径按实例 ID 渲染保持逐字节不变，评审缓存命名空间升级至 v3。
- **反向单模型报告合并为一个工作簿**：新任务不再按每个实际采用模型各生成一个文件，改为一份 `EoICD与SWHLR单模型差异分析报告.xlsx`（`single_models_xlsx`）：首张「说明与统计」sheet 分模型列示实例、模型、判定分布，之后每个实际被采用模型各一张明细 sheet（按实例配置顺序、Excel 安全且去重命名）；旧任务旧文件与旧固定下载路由保持不改写。

### Added

- **普通结果与历史的中性多模型采用投影（F3-05）**：带冻结快照的新反向任务在普通结果、历史与工作簿中仅呈现已发布事实：实际采用模型的公开名称、按需求计数且允许重叠的采用条数，以及无实际采用模型（保守处理）的需求数；K=0 明确为零/无采用措辞，不把模型列表或统计补成调用次数。显式模拟任务保留规范合成计数，但普通视图与报告统一标注“模拟”，不冒充真实调用；管理员真实角色统计将模拟与真实调用分开。普通报告保留真实模型生成/缓存文字与真实评审意见，将新普通报告中的回退、保守、失败或模拟规则文字替换为固定中性分析说明，不携带失败原因或次数。旧任务、旧工作簿、旧固定下载以及旧错误诊断/日志的既有权限与展示不改写。
- **原子输出清单、动态报告工作簿与清单下载（F3-05）**：冻结新任务在写首份输出前落发布标记，输出先在 staging 写齐校验，再原子发布 `output_manifest.json`；普通结果、历史与下载只消费通过校验的清单，失败、取消、早崩或清单缺失/损坏留下的半成品不回落旧布尔键或猜测文件名。动态报告只为实际被采用实例生成自己的单模型报告；默认候选全部采用且分析可用时保留旧六文件、旧布局与默认命名，其他情况不创建空壳。新增按不透明清单键下载与有限种类的 Excel 预览路径，标签、文件名、顺序与可用性由后端清单给出。
- **管理员按需只读模型诊断（F3-05）**：仅系统管理员可显式查询已完成新任务的四角色（裁判、评审、低星复查、叙述）逐实例观测、稀疏覆盖记录，以及经服务端筛选、分页的逐需求实际采用与未采用候选状态/原因。应用层独立鉴权并校验任务访问；仅白名单字段，不返回原始消息、请求响应正文、usage、URL、密钥或异常原文；缺失记录与真实零区分，未执行角色不发问需求分页，不把跨阶段计数相加或把合成模拟计为真实调用。普通结果与历史不内嵌诊断，折叠时不请求，普通用户无入口；旧 `ErrorDiagnostics` 与旧接口不纳入本次改造。
- **运行时模型设置的动态公开契约（F3-05）**：设置读写新增公开 `models` 实例列表，只允许对实际注册且可用的实例修改生效模型标识及已声明支持的思考模式；保存为按实例增量补丁，不修改角色、启用状态、并发、注册表、密钥或 URL，错误使用固定安全文案。修改只影响之后新建并启动的任务快照，不热更新运行中、已完成或历史任务；排队或恢复时需按旧配置重建的任务可能失败。旧三实例字段只为兼容保留，旧后端缺少动态列表时前端只读提示。
- **前端中性结果/历史、结果重读、按需管理员诊断与动态设置（F3-06）**：结果与历史新增严格任务视图分类器，只用同时合法的 `overview`/`reports` 判为 v1，两字段均为空才按旧六键决定历史兼容或不可用，非法形状绝不悄悄回退；新普通任务只展示中性“模型采用情况”、权威清单中的报告预览/下载（缺失文件禁用），显式模拟名称原样标注，旧任务保留原展示与下载。已完成任务结果读取失败显示独立提示与手动重试，仅重读结果，不取消、不重启状态轮询、不重复提交；单飞与序号保护避免重复请求及过期响应覆盖。管理员可在已完成任务的结果页按需展开四角色观测、原因/实例/关键词筛选与分页；已完成的正确性任务也可从历史列表的管理员专用入口在独立弹层查看同一诊断，旧任务未保留记录时如实提示不可用。历史列表响应与普通历史仍不内嵌诊断，不进入普通用户界面或普通下载，错误不透传服务器正文。模型设置页改为按实际声明实例动态编辑、只读展示未配置/禁用实例、仅保存脏字段并保护保存期间的新输入。新增窄屏布局使管理员诊断表在外层容器内滚动，不撑破页面。

### Fixed

- **引用误报与外部文件缺失导致的过度待确认（ADR-017）**：电子表格单单元格坐标仅在显式 `单元格`/`cell`、工作表/工作簿前缀地址或明确范围语境中识别，显式语境内的并列坐标和自然范围延续继续识别；带引号名称允许 `!` 后普通空格和取值动作；未加引号时仅受约束的显式英文/中文表名与 ASCII 结构化后缀（如 `Sheet1`、`SheetData`、`Workbook__Config`、`workbook配置`、`工作表Config_v2`、`数据表2`）可带普通空格和动作；下划线是标识符材料，单独的尾随下划线也有效（如 `Sheet_! A1`），`.`、`-` 等纯标点连接符后须有实际名称字符。名称以 ASCII 字母或数字起步，或前导连接符/下划线后进入 ASCII 标识符时，若直接接无分隔汉语谓语则不作为表名（如 `数据表2表明!`、`工作表Config显示!`、`Sheet1显示!`、`Workbook_Config显示!`、`工作表_Config显示!`、紧贴的 `配置2表明!A1`、`配置_Config显示!A1`）；纯 ASCII 标识符经显式分隔混写、分隔符后直接接汉字仍可识别（如 `工作表Config_配置! B2`、`Workbook_Config_说明! A1`、`Workbook-配置! A1`、`工作表_配置! B2`、`配置_配置!A1`），英文显式前缀后汉字起始后缀仍支持（如 `workbook配置! A1`、`Workbook配置! A1`）。普通英文完整词、仅标点的感叹句和普通连续汉语（如 `not a sheet!`、`sheet...!`、`数据表明!`、`工作表配置!`）不拆成表名；完整的英文复数关键词直接跟空白、`!` 或取值动作而无额外名称材料时也不作表名，大小写不限且末尾字母不得回溯冒充名称后缀（如 `SHEETS! A1`、`Those are WORKSHEETS! A1`、`sheets!A1`、`SHEETS!取 A1`、`sheetS! A1`）；完整复数后仅跟纯点号/横线串再接可选空白、`!` 或取值动作同样是普通词边界，不把点横线当名称材料（如 `SHEETS...! A1`、`SHEETS--! A1`、`WORKBOOKS...! A1`、`sheets--!A1`、`Sheets...!取 A1`）。但确有后续真实名称材料或含下划线的 `SHEETSeries!`、`SHEETS1!`、`SHEETS_Config!`、`SHEETS_!`、`SHEETS...Config!` 及引号形式 `'SHEETS'! A1` 保留；带汉字前缀的通用混合名称保留既有保守边界。纯中文追加名称改用引号或“工作表配置中的 B2”等明确语境。英文、中文显式结构化名称允许 `!` 前后普通空白及 `!` 后取值动作（如 `Sheet1 ! A1`、`数据表2 ! A1`、`工作表Config\t!\tB2`）；其余未加引用前缀的通用结构化名称仍须紧贴 `!` 与地址或动作，避免将感叹句误当引用。协议名或 Label 等裸字母数字词不再生成虚假 `cell_range` 引用，不增加业务词或警告词黑名单，不改其他引用检测/匹配。对仅因真实显式引用的外部目标文件未随附（`MISSING_TARGET_FILE`）且无警告、无其他未决、来源行核对完整的上下文，原始解析状态原样保留，该缺失仅作独立非阻断来源说明，不计入阻断缺口或关键未决；反向初判、低星复查、共识共享实质核验规则：背景提及仅溯源，可由权威 EoICD 与已确认证据独立核实的明确采用断言不因原文件未附被阻断，确需缺失内容才能核验的实质断言仍保留真实缺口并待确认，已证实矛盾始终优先不一致。后端仅在全部实际采用原始状态为 `covered` 且无其他阻断时放行，不自动改票，不改采用/投票阈值、复查触发、匹配或冲突门控；真实阻断与中性来源说明在安全文本、报告与 Excel 分开展示，安全摘要可选附带 `provenance_count`。旧任务已落盘结果不改写，实际模型复跑与部署待验证。

## [Unreleased] - 2026-12-29

### Added

- **反向多模型裁判后端接入冻结实例、共享准入与可恢复尝试（F3-04）**：反向新任务与 CLI 在启动时持久化版本化 `judge_selection`，冻结实际裁判实例、角色链与竞速策略；显式单模型不扩张，缺标记的旧任务保持历史默认语义，恢复只在本机重绑同一冻结实例。Step 4 使用进程级共享执行池和任务作用域限额，保留请求值、生效值及收紧告警；多个任务复用同一物理池，不因配置不一致另建池，无法容纳整组候选时零调用显式失败。每次尝试使用唯一 `attempt_id`，仅在裁决成功后按“持久缓存 → 冻结账本 → 原子决定标记”恢复整套尝试；不完整或未知残留整案重算。只有绑定实例返回且通过结构、语义校验的实质判断计票或入缓存，返回模型与配置模型分开审计，失败、占位与迟到输出不计票；未决并发按发布线性化顺序计票，工作线程实际返回时刻仍单独保留在账本审计中，先返回但后发布的合格成功不会丢失。取消与提交采用一致边界：提交前观察取消则零效果中止，提交开始后完成整套持久化并交调用方转换任务状态，独立 I/O／回调异常不被改写为取消。共识、Review、低星重审与报告叙述全部按实际采用者及其冻结角色链运行，保留 ADR-014／ADR-015 的引用证据、门控与独立缓存版本；K=0 不调用评审且保守待确认。后端沿用旧 Excel 与默认文件名，动态报表／API 告警及前端选择属后续 F3-05／F3-06；目录级持久化故障通过任务目录诊断标记阻断同目录重试，恢复应换新目录或人工处理 — `backend/app/v4/orchestration/{shared_scheduler,decision_store,step4}.py`、`backend/app/v4/comparison/{panel_contract,review_agent,re_review}.py`、`reference_integration/aggregate.py`、`reporting/analysis_report_builder.py`、`llm/{factory,streaming}.py`、`llm_cache.py`、`models.py`、`pipeline.py`、`cli.py`、`prompts/{consensus,re_review}.md`、`api/v4/runner.py`。

## [Unreleased] - 2026-12-23

### Added

- **引用技术内容作为需求侧技术断言并增加共识确定性门控（ADR-015 A1）**：父级显式 `explanatory` 引用与章节继承引用的已核实技术内容统一经仅裁判可见通道参与 EoICD 一致性核查，提示词与报告不再将其表述为“非强制/不改变判断”；共识结果新增结构化 `reference_conflicts`，后端确定性门控在有合格引用断言、有效冲突与存活真实 provider（仅规范状态 `covered`/`inconsistent`/`needs_review` 及其别名）时强制最终结论为 `inconsistent` 并展示冲突属性，缓存命中/未命中一致，被门控拒绝的原始冲突不再经缓存、聚合或报告透传。模型可见但报告禁显的继承引用若生成裁判条目仅输出安全 `REPORT_DISALLOWED` 标记并触发既有报告脱敏，不回显来源内容；`InconsistentAttribute` 新增可选 `origin`，门控/聚合/报告透传首个非空来源，确定性 Excel 在分析报告不一致点与多模型明细属性列按非空来源显示引用技术内容来源，旧无来源渲染不变。未命中、部分提取、指针、诊断、坐标系差异或语义等价等缺口不猜测为矛盾且不单独改判；`引用核对` 仍展示来源、已核实内容与缺口并保留权限脱敏。匹配算法、`match_content`、`reference_match_clues`、`model.*`、基础提示词文件及无引用系统/报告行为保持不变；单模型报告仍展示各 provider 原始判断状态，最终合并结论与多模型报告以共识门控为准。
- **章节继承单表证据升级（ADR-014 第一步）**：在 2026-12-22 章节总引用继承基础上，同表同一对象命中多行时返回全部可信匹配行，不再要求全表唯一行；通过通用表格内核治理合并单元格、分段/重复物理占位行、空行与表头/横幅行，记录重复物理行折叠诊断但不因此降级；按通用列角色/表头语义抽取技术列并保留通用要求后缀判别，不写死样例表头、信号、消息或系统名称；子需求列出但表中未找到的身份项输出为显式未命中缺口，不猜值。完整继承证据进入独立只读模型裁判通道 `context["judge"]["inherited"]`（固定只读提示段，逐行、技术字段、缺口与诊断对照）及既有非规范性继承辅助展示，原始单元格换行在投影/展示中保留并按安全规则缩进；继承继续作为非规范侧车，不改变父级证据、规范覆盖与阻断判定。现有匹配链路与结果保持不变：`match_content`、`reference_match_clues`、`model.auxiliary` 及匹配算法/结果冻结，严格旧抽取保留为匹配基线。`RESOLVE_VERSION` 由 `"2"` 升至 `"3"`，旧 resolution 缓存自动失效并重算，`schema_version` / `PARSE_VERSION` / `PROMPT_VERSION` 保持 `"1"` — `backend/app/v4/references/{table_kernel,inherited_demands,inherited_evidence,inherited_scope,models,resolver,__init__}.py`、`backend/app/v4/reference_integration/{inherited_judge,units,resolution,report_view,aggregate,prompt_section}.py`。

## [Unreleased] - 2026-12-22

### Added

- **反向引用支持章节总引用继承**：当句首“本章节 / 本节 / 本章”需求将 `<对象【方向】>` 显式绑定到具体外部表时，同物理范围内后续没有任何自有检测或锚点链接的兄弟需求自动获得一条非规范性侧车继承引用，父需求显式结果不变；不新增配置开关，复用既有 `reference_options`。继承分支独立做严格行列证据抽取，仅采信唯一可信行与可信列（子需求显式属性列；无属性词时仅身份、名称、标识定义字段），不合并多行，不把实测数值误当设备或通道限定，无法确认时保守降级为表指针；输出 `INHERITED_ROWS` / `INHERITED_PARTIAL` / `INHERITED_POINTER_ONLY` 三种状态。继承 ref 固定 `role` 为 `explanatory` / `referential`、`status=resolved`、`evidence_ids=[]`，`inherited_from` / `inherited_rows` 为独立侧车字段，不进入规范证据、覆盖或阻断判定；模型仅将 `explanatory` 且 `model_allowed` 的已核实行或部分断言作为辅助对照，报告与 XLSX 使用“辅助说明（章节继承）/参考性引用（章节继承）”独立标签并展示部分核实或仅指针的非阻断说明；新增继承统计（继承需求数、行核实数、部分核实数、仅指针数），不改变既有显式引用汇总。`RESOLVE_VERSION` 升至 `"2"`，旧 resolution 缓存自动失效并重算（可复用 parse 缓存），`schema_version` / `PARSE_VERSION` / `PROMPT_VERSION` 保持 `"1"` — `backend/app/v4/references/{section_inheritance,inherited_scope,resolver,models,__init__}.py`、`backend/app/v4/reference_integration/{resolution,units,report_view,report_sheet}.py`。

### Fixed

- **反向匹配错配与漏召回修复（D2）**：在反向匹配层新增三条默认启用、可由 profile `matcher` 配置单独关闭的通用规则，不调整既有评分权重、阈值或公式，也不新增 API 或审计字段。① Label 路由溯源纠偏：HLR 原文存在独立显式 Label 时始终锁定当前路由；仅当原文没有显式 Label、D1 结构化继承引用线索携带当前 Label 前缀的完整规范化身份且当前 Label 下无命中时，才在另一唯一 Label 存在唯一实际 Label 标记的情况下纠正路由。② 单活跃维度精确完整身份豁免：高置信判定保留原高总分、`signal_name>0` 与多活跃维度门槛；仅当候选只有一个活跃评分维度且与原文、结构化线索或信号关键词存在完整规范化身份精确匹配时，才按高置信（`已匹配`）处理。③ 空总线 `A429隐式` 消息作用域回落：当原文或结构化线索包含 EoICD 原始路径中的唯一消息作用域身份，并由设备边界锚点在排除根节点后的原始路径中唯一定位候选组时，仅对该组复用既有评分、硬门控与定向排序；无唯一组或证据不足时保持原语义匹配路径，且不按协议/字段名称筛选候选。新增 profile 可选配置 `enable_label_conflict_reroute`、`enable_single_dim_exact_identity_exemption`、`enable_message_scope_fallback`（默认均为 `true`）、`identity_min_tokens`（默认 `2`）、`identity_stop_tokens`（默认空）、`message_scope_min_member_matches`（默认 `1`） — `backend/app/v4/matching/{hlr_classifier,identity_evidence,message_scope,reverse_matcher}.py`、`backend/app/v4/profiles/base.py`、`backend/app/v4/matching/tests/`。

## [Unreleased] - 2026-12-21

### Added

- **正确性分析上传页系统类型自动识别**：前端上传 HLR 文件后先调用新的只读预览接口 `POST /api/v4/hlr/detect-profile`（只校验 `.docx` / `.xlsx`、分块写入临时文件并在请求结束清理，不创建任务、不写 `OUTPUT_DIR`、不调用 LLM 或 profile hook），由确定性评分给出 `resolved` / `ambiguous` / `unknown` 结论、最多 3 个候选及安全证据摘要（需求编号前缀 / 结构 / 标题或 Sheet 名 / 关键词 / 文件名，不回显完整需求正文）。仅对内置 `ams` / `fgmc` / `hscu` / `rpdu` 自动推荐（RPDU 仅 `.xlsx`），`generic` / `fsecu` 永不自动推荐。识别明确时页面自动预填并标注“自动识别”，预填值可见、可修改；多候选时仅列出候选系统供人工选择，页面不展示匹配度、依据等内部评分细节（`score` / `evidence` 仅保留在接口响应中用于诊断与测试）；未识别或失败时不自动选择并支持重试/手动选择；手动选择始终优先于异步识别结果，更换或移除 HLR 时清除自动预填值，移除文件或“清空全部”后回到未选择状态。下拉框不再提供“自动识别”选项，提交任务时始终显式携带 `controller_profile`；“其他系统”仍只能手动选择并须完成自定义表格样式配置 — `backend/app/v4/profile_detection.py`、`backend/app/api/v4/hlr_detection.py`、`backend/app/api/v4/{router,schemas}.py`、`backend/app/v4/profiles/{ams,fgmc,hscu,rpdu}/config.yaml`、`frontend/src/{api/index.ts,types.ts,components/HlrSchemaEditor.tsx,pages/CorrectnessPage.tsx,index.css}`、`backend/profile_detection_tests/`。
- **上传前识别规则配置**：四个内置 profile 的 `auto_detect` 补充 `id_prefixes`、`title_keywords` 与 `domain_keywords`（AMS `FSF21`、FGMC `FGMC`、HSCU `FSF29`、RPDU `FSF24`），沿用各 profile 原有 `cell_patterns` 结构约束；评分优先使用需求编号前缀与结构匹配，文件名仅作弱信号，单独文件名不能触发自动预填。

### Changed

- **正确性分析系统类型选择语义**：旧版上传页“自动识别”选项已移除；启用引用解析增强（前端默认）时任务提交必须显式提供 `controller_profile`，未识别时用户需手动选择内置系统或“其他系统”。仅未提交 `reference_options` / `attachment_files_options` 的旧请求省略该字段时，后端继续沿用历史自动识别逻辑，原反向管线解析入口未改动。

### 文档

- 同步更新 `docs/architecture/api.md`（新增 16.8 上传前识别接口契约、字段、证据与错误码，补充 `controller_profile` 必填/兼容说明）、`docs/project/workflow.md`（Step 0 上传前识别预览与显式系统类型流程）、`docs/architecture/current-architecture.md`（新增模块与路由聚合关系）、`docs/project/scope.md`（控制器 profile 范围、`generic` 与上传前识别/显式选择语义）、`frontend/src/content/usage-guide.{md,html}`（系统类型自动识别/手动选择、候选/未识别/失败处理与故障排查；页面仅展示识别结论与候选系统，不展示匹配度或依据条目）、`backend/app/v4/profiles/rpdu/README.md`（`auto_detect` 新增字段与预览识别用途）、`docs/development/development-log.md`。

## [Unreleased] - 2026-12-14

### Changed

- **人读版不一致问题清单改为 Excel 对照表**：产物由 `EoICD与SWHLR不一致性分析报告.docx` 改为 `EoICD与SWHLR不一致问题清单.xlsx`，固定六列——需求编号 / 对应需求原文 / ICD信息 / 差异类型 / 不一致点 / 分析；每条需求一行，不一致位置以红色加粗富文本标出（需求侧值、EoICD 侧属性值、不一致点列的关键对照值），不一致点列附「需求侧 ↔ EoICD 侧」快速对照与逐项判定依据，分析列保留 DeepSeek 润色文字，便于只看这一份表即可人工复查。ICD 信息按「关键属性」分组、多块编号并以空行分隔；不一致点列的每个条目、依据之间，以及分析列的段落之间留空行。顶部保留系统名、条数、来源、比对基准、日期与 MOCK / 规则生成提示；底部保留位编号约定与免责声明，并新增通用的「ICD信息路径说明」，解释“来源表 → 总线类型 → 字/报文 → 方向 → 信号名 → 参数”的读法，以及“分组号/信号名”参数标识中斜杠不是文件夹。API 下载段由 `analysis-docx` 改为 `analysis-xlsx`，`/result` 与历史结果 `outputs` 字段由 `analysis_docx` 改为 `analysis_xlsx`；生成器由 `analysis_report_word_generator.py` 改为 `analysis_report_excel_generator.py`。旧任务磁盘上的 docx 文件仍保留，但不再出现在新的下载入口 — `v4/doc_generators/analysis_report_excel_generator.py`、`v4/pipeline.py`、`api/v4/{runner,schemas,jobs,outputs}.py`、`frontend/src/{types.ts,components/CorrectnessResultView.tsx,components/HistoryList.tsx}`。
- **单模型 / 多模型差异分析报告改为 Excel（4 份）**：3 份单模型报告与 1 份多模型报告全部由 `.docx` 改为 `.xlsx`，不再生成 Word 版本。每份统一 6 个 Sheet：`说明与统计`（现 Word 总结内容）、`汇总`（全部状态明细，可筛选）、`不一致`、`待确认`、`已覆盖`、`无匹配`。明细列新增「需求原文」，原「EoICD Block」列改为「ICD信息」（来源表 / 总线 / 字或报文 / 方向 / 信号 / 参数块 + 完整 Block 属性）；多模型明细保留「不一致属性 / 共识 / 星级」，分析列名改为「具体分析」。分析摘要文字保持不变：不一致条目用脚本规则在摘要原文中只红色加粗实际不一致点（精确短语，或同时含强矛盾标记与具体值的最短句/分句窗口，排除否定句与纯结论句），并在需求原文中同步标红不一致点/值；待确认条目自动提取并红色加粗关键待确认原因句，已覆盖 / 无匹配不标红。API 字段 `consistency_*_docx` / `consensus_docx` 改为 `consistency_*_xlsx` / `consensus_xlsx`，下载段 `consensus-docx` 改为 `consensus-xlsx`；结果页 / 历史结果页入口同步改为 Excel — `v4/doc_generators/{diff_report_excel_generator,diff_report_excel_common}.py`、`v4/pipeline.py`、`v4/cli.py`、`api/v4/{runner,schemas,jobs,outputs}.py`、`frontend/src/{types.ts,api/index.ts,components/CorrectnessResultView.tsx,components/HistoryList.tsx}`。

### Fixed

- **不一致性分析 Excel 首次打开触发 Excel 修复**：`openpyxl` 对纯空白富文本 run 不写 `xml:space="preserve"`，生成器用独立 `TextBlock("\n")` 表示换行，导致 `sheet1.xml` 出现 `<t>\n</t>` 纯空白节点，Excel 提示「已修复的记录：/xl/worksheets/sheet1.xml 部分的 字符串属性」。现将换行追加到上一个文本 run，避免生成纯空白节点；重新生成的样例已无纯空白 `<t>`，XML 良构 — `v4/doc_generators/analysis_report_excel_generator.py`。

### 文档

- 同步更新 `README.md`、`docs/project/scope.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`、`docs/development/development-log.md`。

## [Unreleased] - 2026-12-10

### Added

- **同一服务器并行部署多个版本**：交付包默认带版本标识——出包脚本把 `__ICD_INSTANCE_SUFFIX__` 替换成 `v<版本>-<出包时间>`（如 `v4-1-1-20261210-153012`）写进服务器编排的默认项目名（`name: ${COMPOSE_PROJECT_NAME:-icd-tool-server-<标识>}`）。不同版本的包默认项目名不同，容器名 / 网络名 / 命名卷名自动隔离，新实例解包即用、无需手工起名；项目名只允许小写字母、数字、连字符与下划线，版本号中的点会被 Compose 静默删除，出包脚本统一转成连字符形式（`4.1.1` → `4-1-1`）。`ICD_HOST_PORT` 仍按实例手工指定（默认 8182）。升级已有实例时必须在替换编排文件前按 §8.1 第 3 步把当前项目名固定进根 `.env`，历史结果与账号留在原卷；同一个包再跑一套时显式覆盖 `COMPOSE_PROJECT_NAME=<本包标识>-b`。每个实例的 `AUTH_COOKIE_NAME` / `AUTH_JWT_SECRET` 必须不同。`部署说明.md` 新增 §5.8（新增第二实例、内存与模型并发分配、按实例升级 / 回滚 / 卸载）与 §5.8.5 可选 Mongo 账号 / 组织迁移（`users` + `organizations`，在第二实例首启前 `mongorestore`，避免重建几十个账号）；备份、升级、卸载命令改为按实际项目名定位卷 — `docker-compose.server.yml`、`scripts/build-image.sh`、`部署说明.md`、`更新说明.md`、`backend/.env.example`。

### 文档

- 同步更新 `docs/testing/服务器部署验收清单.md`（第 31–40 行多实例验收，新增旧实例项目名固定与账号 / 组织迁移）与 `docs/architecture/api.md`（Cookie 名称多实例说明）。

## [Unreleased] - 2026-12-09

### Added

- **人读版不一致性分析报告**：反向管线 Step 6 新增第 6 类对外产物 `EoICD与SWHLR不一致性分析报告.docx`，只收录最终判定为 `inconsistent` 的条目；每条按「需求 / EoICD / 不一致性分析」组织，需求与 EoICD 事实走确定性模板，分析文字由 DeepSeek 逐条润色（固定 DeepSeek、并发 3，失败回退 `inconsistent_attributes[].detail` 规则文字）。报告采用黑色文字，仅用加粗与字号区分层级，条目之间加细线分隔，不设页眉页脚；末尾免责声明与正文用细线隔开并加粗提示。新增结构化快照 `analysis_report_data.json`（任务完成后保留，供后续按确认条目导出）。前端结果页 / 历史结果页新增下载入口，结果页 6 份产物在一行内排列，该报告不提供预览；Step 6 进度显示「报告润色 N/M」— `v4/reporting/analysis_report_builder.py`、`v4/doc_generators/analysis_report_word_generator.py`、`v4/prompts/report_narrative.md`、`api/v4/{runner,schemas,jobs,outputs}.py`、`frontend/src/{types.ts,components/CorrectnessResultView.tsx,components/HistoryList.tsx,components/progress/*}`、`frontend/src/index.css`。
- **报告润色 token 统计**：Step 6 润色调用计入任务累计 token，并参与单模型报告的分模型用量；5 份 Word 报告共用同一份快照。

### Changed

- **前端工具显示名称**：由 `ICD工具平台(受控)` 统一改为 `EoICD和软件高层需求一致性智能检查工具(受控)`（顶栏、登录页、入口页与浏览器标题）；镜像标题标签同步更新。
- **反向管线 Step 6 报告数量**：由 1 份 xlsx + 4 份 docx 变为 1 份 xlsx + 5 份 docx；`V4_OUTPUT_FILES` 新增 `analysis_docx`，`/result` 与历史结果的 `outputs` 新增 `analysis_docx` 布尔。

### 文档

- 同步更新 `README.md`、`docs/project/scope.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`、`docs/development/development-log.md`。

## [Unreleased] - 2026-12-01

### Added

- **登录后使用说明帮助弹层**：业务用户 / 管理员顶栏新增“使用说明”帮助按钮，打开弹层查看使用说明全文；内容按正文实际章节重排为 1–12，子节与 Q 编号连续，正文文字与表格与源文档一致；支持目录锚点在弹层内跳转、Esc / 点击遮罩关闭、移动端全屏。内容为构建期静态 HTML，按需懒加载 — `frontend/src/components/UsageGuideModal.tsx`、`frontend/src/content/usage-guide.html`、`frontend/src/styles/usage-guide.css`、`frontend/src/App.tsx`。
- **按账号任务并发限制（ADR-013）**：业务用户同一时刻最多 1 个 `pending` / `running` 任务，覆盖正确性 / 完整性创建与续跑；管理员不做每账号限制，同时运行总数由 20 个 Worker 子进程自然限制。超限返回 429 并写审计；早期快速拒绝 + 进程锁内权威复检，防止并发提交绕过；`interrupted` / `canceled` 不占配额但续跑重新计数。前端提交失败优先展示后端 `detail` 文案 — `task_quota.py`、`coverage.py`、`completeness.py`、`jobs.py`、`useAnalysisJob.ts`。
- **反向管线动态并发与全局额度（ADR-012）**：Celery 模式下 20 个 Worker 子进程保持不变，反向管线 Step 2 / 4 / 5 / 5.5 / 5.6 的 case 并发改为按全局每模型预算 40 公平分配——单任务保底 2、上限 10，任务认领 / 结束 / reaper 清理时原子重分配；新任务加入时旧任务自动让出额度，任务结束后剩余任务自动涨额度。新增 Redis case 租约全局硬闸（`icd:case_slots`，容量 40，TTL 1800s），限制任何时刻在飞 case ≤40；Redis 不可用时 fail-open 并回落到保底 2。新增 `ICD_LLM_CONCURRENCY_BUDGET` / `ICD_CASE_SLOT_CAP` / `ICD_CASE_SLOT_TTL_S` / `ICD_DYNAMIC_CONCURRENCY`，`DEGRADATION_MAX_INFLIGHT` / `DEGRADATION_DRAIN_WORKERS` 默认 8 → 40；inline / CLI 行为不变 — `execution/control.py`、`execution/tasks.py`、`execution/reaper.py`、`v4/concurrency.py`、`v4/pipeline.py`、`comparison/review_agent.py`、`comparison/re_review.py`、`matching/hlr_labeler.py`、`api/v4/runner.py`。
- **反向管线支持 Excel 需求清单（HLR → EoICD）**：`.xlsx` SWHLR 输入按 Sheet 表头定位字段，与 Word 共用 `profile.hlr_parser.field_map`（Word 按行标签、Excel 按表头，同一份别名表）；表头字段可比 Word 多、少或一致，未映射列忽略、缺失字段留空，仅需求编号与需求正文必需。四类内置控制器按各自 profile 别名解析（FGMC 补充 `需求正文/entrycontent` 表头别名），其他控制器复用自定义 HLR 表格样式手动标注；`.xlsx` 系统类型自动识别按各 profile 别名匹配 Sheet 表头，命中多个时要求手动选择。旧 RPDU A/B/C 布局保留为兜底，解析结果不变；Word 解析路径与产物不受影响 — `parsers/hlr_excel_parser.py`、`parsers/hlr_parser_factory.py`、`profiles/fgmc/config.yaml`、`api/v4/coverage.py`。
- **自定义 HLR 表格样式支持 Excel**：样式扫描 / 试解析接受 `.xlsx`（返回每个 Sheet 的表头标签 + 首条数据值预览），同一份字段映射用于 Word 行标签与 Excel 表头 — `parsers/hlr_schema.py`、`api/v4/hlr_schemas.py`。
- **正确性分析上传入口统一接受 Word / Excel**：HLR 需求文件槽位接受 `.docx` / `.xlsx`，解析规则卡片按文件类型切换「读取文档表格 / 读取 Excel 表头」提示 — 前端 `CorrectnessFileUpload` / `HlrSchemaEditor`。

### 文档

- 同步更新 `scope.md`、`workflow.md`、`current-architecture.md`、`api.md`、`README.md` 的 HLR 输入范围与 Excel 表头解析说明。

## [Unreleased] - 2026-11-30

### Added

- **内部串行总线前置过滤（全控制器共享）**：反向匹配在 Block 评分前识别 SCI / UART / RS422 / RS232 / RS485 / 串口 / 串行总线 / 内部总线等内部串行总线；命中且未引用显式 A429 Label 时直接输出 `match_type=无匹配` + `match_evidence.internal_bus=true`，不生成 case、不调用裁判，`stats.hlr_内部接口` 同时统计内部通道与内部总线。支持大小写不敏感、RS 分隔符变体、`SCIA/SCIB/SCIC/SCID`、`SCI1/SCI2`、`SCI-A/SCI_A/SCI A` 等写法；`SCIENTIFIC/SCISSOR/ASCII` 不误命中；否定语境（不通过/非/禁止/未使用/不是等）与混合需求（显式 Label）不判内部。所有 profile 默认开启，可用 `matcher.enable_internal_bus_detection=false` 关闭，`internal_bus_terms` 可追加字面词 — `matching/internal_bus.py`。
- **ARINC 429 SSM 先验知识注入**：case 涉及 SSM / 状态矩阵 / 物理第 29~31 位时，初判与低星复查 user prompt 追加 BNR（00=FW/01=NCD/10=FT/11=NO，第29位为符号位）与离散量（00=正常/01=NCD/10=FT/11=FW）SSM 位定义及编码组装规则；非 SSM case 的 prompt 与缓存 key 逐字节不变 — `prompts/a429_ssm.md` + `comparison/ssm_knowledge.py`。
- **历史结果页支持管理员下载上传的输入文件**：历史列表新增 `inputs` 清单（`{index, kind, name, size}`，仅管理员下发），新增 `GET /api/v4/jobs/{job_id}/inputs/{index}` 下载 HLR / EoICD 发布方 / 订阅方 / 追溯表。原始文件名优先取创建任务时的密级清单，旧任务退回保存文件名；文件缺失时下标不下移，避免下载错文件。历史页对应下载菜单为「上传文件」，原任务附件菜单改名为「支撑材料」。
- **上传文件密级手选（正确性 / 完整性两个上传页）**：每个上传文件（HLR / Publisher / Subscriber / 每张追溯表 / 每个任务附件）行内各自选择密级，取值公开 / 普通商密，强制手选（前端提交前逐个校验；后端按文件字段接收，缺失 / 非法 / 数量不一致 → 422）。密级清单随任务参数写入 manifest 的 `params.security_levels`（条目 `{slot, name, security_level}`，保持上传顺序），续跑沿用原值；历史列表展示去重汇总，结果页逐个文件展示 `文件名（密级）`，旧任务显示「未设置」。

### Changed

- **前端工具名称标注「(受控)」**：顶栏、登录页、入口页与浏览器标题统一显示为 `ICD工具平台(受控)`。

### Fixed

- **FGMC 文档 table 1 需求被静默跳过**：FGMC 原 `glossary_table_index=1` 使扫描从 table 2 开始，且只救援 table 0；文档没有缩略语表、需求卡片从索引 0/1 连续排布时，table 1（如 `FGMC_OFP_CSCI_HLR_007967`）永远不被提取。FGMC profile 改为 `requirement_scan.mode=all_tables` + `required_fields=[id, content]`；真实 FGMC 三份样例解析结果逐条不变，测试集从 15 条恢复为 16 条 — `profiles/fgmc/config.yaml`。
- **三方 covered 但最终判“不一致”**：共识最终状态原取 review LLM `consistent_agents` 中第一个 provider 的字面 `coverage_status`；弱模型按语义把不同字面状态的 provider 列入 consistent 时，2 covered + 1 inconsistent 会被翻转。现改为严格多数票（忽略 error/非法值），并归一化大小写、中文别名、尾随标点；无严格多数回落“待确认”，不再任取首个 provider。`agreement_level` 与 `field_disagreements.category` 同步归一化 — `comparison/review_agent.py`。

### 文档

- 同步更新 `docs/project/workflow.md`（Step 3e 内部总线前置过滤、Step 4 SSM 注入）与 `docs/architecture/current-architecture.md`（matching 模块、数据流 Step 4/5）。
- 同步更新 `docs/architecture/api.md`（两个上传端点的逐文件密级请求字段、结果 / 历史响应的 `security_levels` 清单与 422 错误表；历史 `inputs` 清单、输入文件下载端点与权限矩阵）。

## [Unreleased] - 2026-11-26

### Added

- **三员分立与授权审批（ADR-011）**：新增第四角色 `authorizer`（授权管理员），与业务用户 / 系统管理员 / 审计管理员互斥，严格独立账号（不能使用业务功能或管理系统）。系统管理员的账号与组织机构写操作不再直接落库，改为提交变更工单（**202** + 工单），由授权管理员审批通过后执行；工单支持查看、撤回、驳回、执行失败标记与撤销（撤销仍需审批）。实现四眼原则、同目标同操作待审批去重、基于 `User.version` 的审批乐观锁、最后一个活跃管理员 / 授权管理员保护、密码只存哈希且不可撤销。
- **账号模型扩展**：用户新增 `display_name`（姓名）、`security_level`（公开 / 普通商密，本阶段只记录展示）、`org_id`（单组织归属）、软删除字段（`deleted_at` / `deleted_by` / `deleted_reason`，信息保留、用户名不可复用）与 `version`。新增删除账号能力（软删除，可撤销恢复）；`GET /admin/users` 支持 `include_deleted` / `role` / `org_id` 筛选。
- **组织机构管理（ADR-011）**：新增 `organizations` 集合与 `backend/app/orgs/`，支持树形组织、软删除保留、重名 / 编码 / 环 / 成员与子组织删除校验；新建 / 修改 / 删除均提交审批工单。用户管理页支持组织归属与筛选。
- **授权审批与审计日志页面**：前端新增"授权审批"页（待审批 / 已生效 / 已驳回 / 已撤销 / 执行失败 / 全部，字段级差异与通过 / 驳回操作）、"审计管理员日志"只读页（服务端固定过滤审计管理员日志）、"组织机构"页；用户管理页新增密级、组织、删除、我的申请与只读角色说明；登录后按角色分流。
- **初始授权管理员**：新增 `ICD_AUTHORIZER_USERNAME` / `ICD_AUTHORIZER_PASSWORD`；启动时若不存在活跃授权管理员则播种（对已有部署升级同样生效），未配置只告警不阻断启动。
- **审计词表**：新增 `approval` / `orgs` 模块与提交、撤回、审批通过、驳回、执行失败、撤销等动作；角色筛选新增"授权管理员"。
- **LLM 调用总预算与 per-case 预算**：新增 `LLM_TOTAL_BUDGET`（默认 900s，覆盖传输重试与截断翻倍）、`LLM_CONNECT_TIMEOUT`（默认 5s）。新增 `degradation/budget.py` 的 `CaseBudget`：Step 4 每个 case 的 `wait_deadline` 只决定何时写 TIMEOUT 占位，`hard_deadline = min(wait + DEGRADATION_DRAIN_BUDGET, LLM_TOTAL_BUDGET)` 决定 worker 自停；drain 窗口与 worker 生命周期对齐。Step 5.5 复查同样使用 per-case budget（wait = hard，无 drain）。`run_parallel_ordered`、`_submit_with_gate`、共享 executor / 信号量均未改动。
- **SSE 流式传输（默认关闭）**：新增 `llm/streaming.py` 与 `llm/deadline.py`，OpenAI 兼容传输支持非流式 / SSE；`LLM_STREAM` / `LLM_STREAM_PROVIDERS` / `LLM_STREAM_READ_TIMEOUT` 控制启用与块间读超时。流式成功时 `ChatResponse.streamed=True`；`stream_options` 被网关 400 拒绝时自动去参重试一次。默认 `LLM_STREAM=0`，需服务器探测确认增量流式后再启用。
- **分类熔断与半开恢复**：`DegradationContext` 按错误类型计数——AUTH 立即熔断、NETWORK 连续 3 次、TIMEOUT 连续 5 次，BAD_OUTPUT / TRUNCATED / RATE_LIMITED 等软错误只统计不熔断；TTL 到期进入半开（预置阈值 -1），再次失败立即熔断，冷却按 2× 指数退避至 `DEGRADATION_MAX_UNHEALTHY_TTL`（默认 600s）。任务结果 `degradation` 新增 `provider_stats` 与 `drained_late_count`。

### Changed

- **账号管理接口语义**：`POST/PATCH/DELETE /api/v4/admin/users*` 由直接生效改为提交审批工单；`PATCH` 每次只接受一类变更（密码 / 状态 / 角色 / 密级 / 资料），混合提交 422。其他管理员直接操作（模型设置、HLR 样式、历史删除）保持原行为。
- **权限与准入**：业务接口同时拒绝授权管理员（403）；系统管理员不能调用审批接口；授权管理员只能访问审批与审计管理员日志只读接口。`/auth/me` 增加 `is_authorizer` 与密级字段；软删除账号即使持有效 Cookie 也 401。
- **角色为系统内置**：四个角色不提供运行期增删改、角色权限配置与菜单权限配置；新增 `GET /api/v4/admin/roles` 只读角色说明。
- **重试收口到传输层**：`chat_with_retry` 成为唯一重试入口，语义层不再叠加 HTTP 重试，只对无效 JSON 重试一次。408/429/NETWORK 可重试，TIMEOUT、BAD_OUTPUT、400/401/403/404/422 直接终止；`finish_reason=length` 时 `max_tokens` 翻倍（上限 16384），非流式同步放大 read timeout，流式保持块间读超时不变。
- **流式读超时默认 60s → 120s**：qwen3.8-flash 长 prompt + thinking on 时首包可能超过 60s（历史探针曾出现 180s 无 SSE 数据），因此把 `LLM_STREAM_READ_TIMEOUT` 默认值上调到 120s，与非流式 `LLM_TIMEOUT` 对齐。响应头、首包与块间仍共用该值，没有拆分首包超时；仍受 `DEGRADATION_CASE_TIMEOUT` 与 `LLM_TOTAL_BUDGET` 封顶。
- **错误类型透传**：`TIMEOUT / NETWORK / AUTH / RATE_LIMITED / BAD_OUTPUT / TRUNCATED / STREAM_ABORTED / STREAM_INTERRUPTED / UNKNOWN` 写入 judgment 的 `error_type`，熔断与统计按类型区分，避免慢模型 3 次超时即熔断 300s。

### Fixed

- **SSE 缓冲网关的读超时被误判为 NETWORK**：requests 会把流中 `ReadTimeoutError` 包装成 `ConnectionError`，现沿异常因果链识别超时并归类 `TIMEOUT`，不再计入网络失败阈值。
- **流式请求体缺少 `stream: true`**：真实调用时即使 `LLM_STREAM=1`，网关按请求体判定仍返回普通 JSON，`_stream` 静默得到空结果（`streamed=True` 但 content / reasoning / usage 全空）。现流式分支在请求体显式携带 `stream: true`，并在验证脚本中增加请求体断言防回归。
- **网关忽略 `stream: true` 时的非 SSE 回退**：部分自建 OpenAI 兼容网关可能忽略流式开关、以 200 + `application/json` 返回普通 completion；此前会被当成非 SSE 行丢弃并静默返回空结果。现检测到非 `text/event-stream` 响应时按普通 completion 解析（`streamed=False`）并输出 WARNING；非 JSON body 则判 `BAD_OUTPUT`。
- **流式读超时配置未生效**：`LLM_STREAM_READ_TIMEOUT` 此前只被读取、无消费点，流式实际使用 `LLM_TIMEOUT`（默认 120s）作为块间读超时。现在 `chat_with_retry` 的流式分支使用 `LLM_STREAM_READ_TIMEOUT`（当时默认 60s，后上调至 120s，见 Changed），非流式继续使用 `LLM_TIMEOUT`；流式截断重试保持该超时不变。
- **降级配置非法值导致启动失败**：`DEGRADATION_CASE_TIMEOUT` / `EXTRA_WAIT` / `DRAIN_BUDGET` / `DRAIN_WORKERS` / `DRAIN_MAX_TASKS` / `MAX_INFLIGHT` / `CONSECUTIVE_FAILURES` / `UNHEALTHY_TTL` 原先直接 `float()` / `int()` 读取，`.env` 写错会抛 `ValueError`。现统一校验：非数字或负数回落默认值；其中 `EXTRA_WAIT`、`DRAIN_BUDGET`、`DRAIN_MAX_TASKS` 允许 0（分别表示不额外等待、不后台收尾、不保留迟到任务），其余字段 0 视为非法。
- **Step 5.5 全超时仍打印「re-reviewed N providers」**：低星复查日志只按 provider 总数打印，全部超时时也会显示成功。现改为 `attempted / ok / timeout / error` 四项计数，`coverage_status=error` 的返回也计入 error；`[re-review] <case_id>:` 前缀保持不变，前端解析不受影响。

### 文档

- 新增 `docs/decisions/ADR-011-三员分立与授权审批.md`；同步更新 `docs/architecture/api.md`（权限矩阵、账号 / 组织 / 审批接口）、`docs/architecture/current-architecture.md`（approval / orgs 模块与认证章节）、`backend/.env.example`、`docs/development/development-log.md`。

## [Unreleased] - 2026-11-24

### Changed

- **处理页进度视图重构（仅前端）**：移除正向 / 反向处理页与错误页的原始日志面板（`JobLogPanel`），改为结构化任务进度看板 `TaskProgressBoard`：阶段轨道（含每步耗时）、当前阶段条目进度矩阵、最近完成条目与详情、关键数据（EoICD / SWHLR / Case / 缓存复用 / 平均星级）、复核结果分布、语义化实时动态和降级提示。条目数超过 240 时矩阵按段聚合（每格代表多条，格内按结果比例着色，悬停显示该段计数），上百 / 上千条仍能稳定展示；复核阶段已裁判未复核的条目使用浅蓝「待复核」，与一致 / 待确认 / 不一致结果区分。条目进度由现有任务日志解析（`components/progress/parseJobProgress.ts`），复核结论兼容后端英文 `coverage_status`（`covered` / `inconsistent` / `needs_review`）与「无匹配」，兼容 Celery / 进程重启后带 `ISO [level]` 前缀的日志行，并以状态接口兜底；错误页保留「复制诊断信息」并新增「下载运行日志」。

### Fixed

- **复核 / 报告阶段状态误报为多智能体裁判**：`Step 5 / 5.5 / 5.6 / 6` 只更新 `job.message`、不调用 `set_progress`，结构化进度里的 `stage` 仍停在 `multi_judge`。`backend/app/api/v4/runner.py` 的 `_merged_progress` 改为：message 解析出的步骤序号大于结构化进度时以 message 为准，`GET /jobs/{id}` 与失败分类现在能正确进入 `review` / `report`。
- **前端阶段横幅被计时行回退**：`  [timing] Step 1/6: ...` 这类「上一步耗时」行此前被当成阶段横幅，会把最近阶段回退到上一步（Step 2 之后被 Step 1 覆盖），导致界面永远停在多智能体裁判。现仅从行首匹配真实的 `Step N/M:` 横幅，并在状态接口与日志横幅之间取更靠后的一步。

## [Unreleased] - 2026-11-23

### Added

- **反向管线任务内并行（只影响反向）**：新增 `REVERSE_CASE_CONCURRENCY`（Step 4 多智能体裁判 / Step 5 共识 / Step 5.5 低星复查 / Step 5.6 局部共识同时处理的 case 数）与 `REVERSE_LABEL_CONCURRENCY`（Step 2 HLR 标注同时处理的条数），默认均为 1，即未配置时行为与改动前完全一致。并行入口统一走 `v4/concurrency.run_parallel_ordered()`：固定窗口提交、结果按输入顺序归位、线程经 `bind_thread_context` 继承任务归属与运行上下文、取消时停止调度未提交条目、异常原样抛出。Step 5.6 由「逐 case 调用共识」改为一次批量调用。新增 `LLM_PER_MODEL_LIMIT`（默认 50）与启动日志行 `[config] REVERSE_CONCURRENCY worker/case/label/peak/model/limit`，当每模型峰值（`ICD_WORKER_CONCURRENCY × max(case, label)`）超过该值时追加 WARN（只告警，不做运行时限流）。
- **并行安全加固**：`DegradationContext` 的 provider 健康状态、统计计数与 drain 列表改为锁保护（新增 `add_drain` / `drain_snapshot` / `clear_drain`）；`Job.set_progress` 增加进度锁；`Job.set_reuse_stats` 改为锁内单调合并，避免乱序回调让前端计数倒退。

### Changed

- **部署默认启用 2 路任务内并行**：`docker-compose.yml` / `docker-compose.server.yml` 的 backend 与 worker 服务新增 `REVERSE_CASE_CONCURRENCY=2`、`REVERSE_LABEL_CONCURRENCY=2`、`LLM_PER_MODEL_LIMIT=50`、`ICD_WORKER_CONCURRENCY` 透传；`DEGRADATION_MAX_INFLIGHT` / `DEGRADATION_DRAIN_WORKERS` 默认值由 6 调整为 8（避免 6 个在飞名额把 2 路 case 并行钉死在 6，且为 drain 留出余量）。按 20 个 Worker 子进程计算，每模型并发峰值 40 ≤ 服务端声明的 50。`backend/.env.example` 同步补充说明。
### Fixed

- **Qwen / MiniMax 关闭思考在内网自建模型服务上不生效**：此前关闭时只发送顶层 `enable_thinking: false`，该字段仅 DashScope 等云兼容接口识别；内网 `dtagtcore.jz.ai` 上的 `qwen35-397b-int8` 等自建 OpenAI 兼容服务（vLLM / SGLang）只从 `chat_template_kwargs` 读取思考开关，顶层字段被静默忽略，设置页关闭后模型仍按开启思考运行。现反向 `QwenClient` / `MiniMaxClient` 与正向 3 个共享 helper（覆盖 5 个请求构造点）在关闭时同时发送顶层 `enable_thinking: false` 与 `chat_template_kwargs: {"enable_thinking": false}`，云接口与自建服务各取所需；开启 / 未知 provider / mock 的请求体不变。DeepSeek 字段未改动；真实内网网关的 reasoning token 变化待部署后探针复核。

## [Unreleased] - 2026-11-13

### Added

- **审计管理员角色与审计中心（ADR-010）**：账号角色由布尔管理员扩展为三值 `role`（`user` 业务用户 / `admin` 系统管理员 / `auditor` 审计管理员），`is_superuser` 保留兼容并由角色派生，历史账号启动时自动回填。职责分离：系统管理员不可进入审计中心（前后端 403），审计管理员只能使用审计中心（除登录 / 登出 / `/auth/me` / 健康检查外，业务接口一律 403）。新增 `backend/app/audit/`：`catalog.py` 中文词表（模块 / 动作 / 动作类型 / 角色 / 结果 / 任务类型 / profile / 模型）与 User-Agent 解析、`models.py`（MongoDB `audit_logs` 集合，6 个索引，永久保留）、`writer.py`（有界队列 20000 + 批量写入 100 条 / 0.5s，fail-open 不阻塞业务）、`service.py`（事件构造、查询、概览、词表）、`system.py`（容器资源 / 任务进程 / 队列 / 依赖健康 / 趋势）、`router.py`。新增接口 `GET /api/v4/audit/logs`、`/audit/logs/{id}`、`/audit/meta`、`/audit/overview`、`/audit/system`、`/audit/system/history`，仅审计管理员可访问。日志记录时间、IP、客户端、操作人 / 角色、模块、动作、操作类型、内容摘要、结果、对象、详情、错误与耗时，代码值同时保存中文标签；支持时间范围、类别、模块、动作、结果、操作人、角色、IP、中文关键词查询与服务端分页。登录成功 / 失败（账号不存在与密码错误统一返回 400 `LOGIN_BAD_CREDENTIALS`，密码正确但账号被禁用返回 400 `LOGIN_USER_NOT_ACTIVE`；具体原因只记服务端）、登出、账号创建 / 修改、任务创建 / 取消 / 终止 / 放弃 / 续跑、下载、设置与 HLR 样式变更均写审计。前端新增 `/audit` 页面（概览 / 登录日志 / 操作日志 / 系统运行四个标签页，明细抽屉、组合筛选、5s 轮询在页面隐藏时暂停），图表用纯 SVG / CSS 实现，未引入图表库。
- **系统运行监控与 Redis 指标采集**：新增 `backend/app/execution/metrics.py`。API 进程每 5s 采样自身 cgroup 内存（v1/v2，扣除 `inactive_file`）与 CPU（按 quota / 宿主核数归一）写 `icd:metrics:api`（TTL 30s）；Celery Worker 后台线程每 5s 上报 `icd:metrics:worker:{hostname}`（TTL 20s）；采样点写入 `icd:metrics:history`（720 点 / 1 小时 TTL）形成趋势；Worker 认领任务后上报子进程 PID，审计接口按 `psutil` 读取任务 RSS / CPU 并按用户聚合。告警阈值：内存 75% / 90%、CPU 85% / 95%、磁盘 80% / 90%、Worker 心跳 15s、Redis / Mongo 不可用为严重；任务级指标只展示不设阈值。不挂载 `docker.sock`、不做宿主机级监控。
- **其他支撑材料（任务附件，只存储、不参与分析）**：反向正确性分析上传页新增「其他支撑材料」多文件上传框（如 DD 表），任意文件类型，沿用单文件 50MB / 单请求 200MB 限制。附件保存到任务目录 `input/attachment/` 独立子目录（落盘重名自动追加序号，不覆盖），**不传给管线、不进入 `input_files`**；每个附件的 `{path, name, size}` 写入 manifest `params.attachment_files`，续跑重写 manifest 时保留。历史结果页对管理员新增「上传文件」按钮 + 下拉下载入口（`GET /api/v4/jobs/{job_id}/attachments/{index}`，按清单下标定位、限定在任务目录内）；普通用户即使为任务所有者，列表中的 `attachments` 也恒为空数组（文件名不下发），下载接口返回 403。所有登录用户均可上传附件。
- **登录状态过期提示**：会话失效后回到登录页时明确提示“登录状态已失效，请重新登录”，覆盖两类场景：页面内请求因会话失效（8 小时过期、管理员重置密码 / 禁用等）返回 401；刷新页面后发现 Cookie 已失效。首次访问、主动退出不提示；网络 / 服务异常不误报为登录失效。实现仅在前端使用按标签页的 `sessionStorage` 标记，不改后端与接口。
- **禁用账号的登录提示可区分**：`POST /api/v4/auth/login` 改为自定义登录路由。用户名不存在或密码错误仍返回 400 `LOGIN_BAD_CREDENTIALS`；密码正确但账号被禁用时返回 400 `LOGIN_USER_NOT_ACTIVE`，前端提示“账号已被禁用，请联系管理员”，不再与密码错误混用同一文案。响应状态码与 Cookie 下发方式不变。

### Changed

- **登录路由改为自定义实现（审计 + 禁用提示）**：`/auth/login` 与 `/auth/logout` 不再直接挂载 fastapi-users 自带路由，改为 `OAuth2PasswordRequestForm` 自定义处理，登录成功与失败均写审计；账号不存在 / 密码错误统一返回 400 `LOGIN_BAD_CREDENTIALS`，密码正确但账号被禁用返回 400 `LOGIN_USER_NOT_ACTIVE`，具体失败原因只写服务端，账号不存在时也做一次密码哈希以抵消响应时间差。
- **管理接口兼容字段**：创建 / 更新账号接受 `role`，旧字段 `is_admin` / `is_superuser` 继续兼容（冲突 422）；仍禁止禁用或降级最后一个活跃管理员（409）。
- **业务路由准入**：`api/v4/router.py` 对 coverage、completeness、jobs、outputs、history、settings、hlr_schemas 统一挂 `require_business_access`，审计管理员访问业务接口统一 403。
- **API 响应新增字段**：`/auth/me` 与用户管理响应增加 `role` / `role_label` / `is_auditor`；旧字段保留不变。
- **新增依赖**：`psutil>=6.1,<8`（审计中心系统运行页的容器 / 任务进程 RSS 与 CPU 采集）；需重建后端镜像。
- **审计中心页面重做为平台控制台风格（仅前端展示）**：沿用蓝色页头、白底面板与常规企业表格，概览为四张指标卡（失败卡可下钻）+ 事件趋势堆叠柱状图 + 事件构成 + 最近记录 + 高频模块 / 操作角色；日志页为筛选卡 + 按天分组的表格 + 胶囊结果标签；详情为右侧抽屉；系统运行保留健康结论、资源刻度、读数、趋势图与进程 / Worker 名录。图表重写：Y 轴刻度只取 1 / 2 / 2.5 / 5 的整数倍，计数类强制整数刻度，百分比轴最小 1% 步长且全零数据也能给出 0–5 的完整刻度，折线图 5 等分使低占比读数不再挤在底部，事件趋势按数据量聚合为每小时 / 6 小时 / 天，横轴刻度严格等距、随宽度收缩并居中对准刻度线。窄屏下页头单行、指标两列、最近记录隐藏类别列并省略长事件，宽表在自身容器内横向滚动。接口、权限、审计记录字段与数据口径不变。
- **重置密码 / 禁用立即吊销会话（ADR-009）**：`users` 文档新增内部字段 `token_version`，登录 JWT 携带 `ver`；管理员重置密码或把账号从启用改为禁用时原子递增版本号，该账号所有已签发 Cookie 在下一次请求立即 401。重新启用不会恢复旧会话，必须重新登录；设置 / 取消管理员不影响会话。旧 Token 无 `ver` 时按 0 处理，升级部署不会踢掉现有会话。属于行为变化：重置 / 禁用后，被影响账号的所有已登录页面会回到登录页。
- **已完成反向任务自动清理中间产物**：`backend/app/api/v4/runner.py` 在反向任务完成状态落盘后，删除 `output/eoicd_requirements.json`（单任务实测可达 169MB，是 `backend/output/v4` 磁盘膨胀的主要来源）、`output/eoicd_side_pairs.json`、`output/llm_cache.jsonl`。三者只在续跑时被读取，而 `completed` 任务不可续跑；失败 / 中断 / 被终止的任务原样保留。清理为 best-effort，失败不影响任务完成、结果页、历史列表与报告生成。需要保留这些文件时（如本地 e2e 反读）设置 `ICD_KEEP_JOB_ARTIFACTS=1`。仅作用于反向管线；正向管线、已有历史任务存量清理不在本次范围。

### Fixed

- **路由函数无法直接调用**：业务路由与认证路由中新增的 `request: Request` 参数改为末位可选参数（`request: Request = None`），恢复既有 pytest 直接调用路由函数的兼容性；FastAPI 运行时仍正常注入 `Request`。

## [Unreleased] - 2026-11-12

### Added

- **任务执行层升级为 Celery + Redis，支撑 20 账号并发与 24 小时+ 长任务**：此前任务由 API 进程内的 `job_scheduler.py` 线程池执行（默认 2 线程），状态只存内存，进程重启任务即丢。本次新增 `backend/app/execution/`：`config.py`（`JOB_EXECUTOR` 模式解析）、`celery_app.py`（Celery 应用，无 result backend，`acks_late`、`worker_prefetch_multiplier=1`、`worker_max_tasks_per_child=1`、30 天 visibility timeout、队列 `icd.reverse`）、`dispatcher.py`（投递 / revoke）、`tasks.py`（Worker 侧认领、心跳、执行反向管线）、`control.py`（Redis 控制面：每任务 hash `icd:job:{id}:ctl` + 活跃 zset，Lua 原子占用 / 心跳 / 取消 / 强制 / 放弃 / 释放）、`reaper.py`（每 60 秒巡检心跳超过 300 秒的任务）。API 变为生产者：上传落盘 → 写 `job.json`（`pending`）→ 投递 Redis → 返回；Worker prefork 默认 **20** 并发（`ICD_WORKER_CONCURRENCY`），一子进程一任务。`job.json` 为唯一权威状态，API 每次查询回读并叠加控制面快照；API 重启不丢排队任务，Worker 崩溃由巡检标为 `interrupted` 并可续跑。取消 / 强制终止 / 放弃在跨进程下按「控制意图 + Worker 检查点 / revoke」执行。**只接入反向管线**：Celery 模式下正向创建与续跑返回 503（入口保留），inline 模式行为不变（pytest / 回滚路径）。新增依赖 `celery[redis]>=5.4,<6` 与 `redis>=6.1,<7`（kombu 5.7 要求 redis-py ≥ 6.1）。该改动需**重建后端镜像**，并把部署形态升为 redis / backend / worker / mongo 四服务（见 `部署说明.md`）。
- **跨进程任务日志与状态同步**：Worker 写 `job.log`，API 的 `/jobs/{id}/logs` 按字节偏移增量同步（只消费完整行，二进制追加避免 CRLF 字节错位），24 小时+ 任务不会把整份日志反复读入内存；manifest 新增 `run_token` / `result` / token 字段回读，补全跨进程结果与 token 展示。
- **上传并发加固**：上传按 1MB 分块流式写 `.part` 临时文件、完成后 `os.replace` 原子改名；单文件 50MB、单请求 200MB 预算，超限 413；HLR 表格自动识别等 CPU 型探测移入线程池，不阻塞事件循环。
- **用户登录与账号隔离（阶段 A，ADR-007）**：新增 `backend/app/auth/`（fastapi-users 13.0.0 + Beanie/Motor）与 `/api/v4/auth/login`、`/auth/logout`、`/auth/me`、`/admin/users*` 接口。账号为“用户名 + 密码”（用户名统一小写），管理员可创建账号、重置密码、禁用 / 启用、设置 / 取消管理员，不开放自注册，不提供账号删除，且禁止禁用或降级最后一个活跃管理员。登录态使用 HttpOnly Cookie（JWT，`SameSite=Lax`、`Path=/`、默认 8 小时，`Secure` 由 `AUTH_COOKIE_SECURE` 控制）。普通用户只能访问、下载、继续、终止、放弃自己的任务与结果（历史删除仅管理员）；管理员可访问全部任务与历史；升级前的旧任务与 CLI 任务无归属，只对管理员可见。前端新增登录页、登录守卫（`RequireAuth` / `RequireAdmin`）、管理员用户管理页，非管理员隐藏模型设置、用户管理、历史删除与 HLR 样式写入入口。
- **MongoDB 账号库与离线交付**：`docker-compose.yml` / `docker-compose.server.yml` 新增独立 `mongo` 服务（`mongo:7.0.14`，命名卷 `mongo_data`，healthcheck，后端 `depends_on: service_healthy`）；服务器编排不映射 Mongo 宿主端口、设 `pull_policy: never` 与 `MONGO_MEM_LIMIT`（默认 1g）。`scripts/build-image.sh` 交付包新增 `mongo-image.tar.gz` 及 sha256，`BUILD_INFO` 增加 `mongo_image` / `mongo_archive` / `mongo_sha256` / `mongo_arch`；`backend/.env.example` 新增 `MONGO_URL` / `MONGO_DB` / `AUTH_JWT_SECRET` / `AUTH_TOKEN_TTL_SECONDS` / `AUTH_COOKIE_NAME` / `AUTH_COOKIE_SECURE` / `ICD_ADMIN_USERNAME` / `ICD_ADMIN_PASSWORD` / `ICD_DOCS_ENABLED` / `MONGO_MEM_LIMIT`。MongoDB 只存账号，不存任务与产物。
- **统一访问校验与静态兜底加固**：所有按 `job_id` 访问的任务级接口经 `app/auth/access.py` 的 `require_job_access()` / `ensure_owner()` 按 `owner_id` 校验（`owner_username` 仅展示）；任务 / 历史列表按 `owner_id` 过滤；越权与任务不存在统一 404，未登录 401，普通用户访问管理员接口 403，Mongo 运行中失联返回 503。SPA 静态兜底改为 `unquote` + 拒绝 `..` + `resolve/relative_to` 限定静态目录，未匹配 `/api/*` 返回 JSON 404；`ICD_DOCS_ENABLED=0` 时关闭 `/docs` / `/redoc` / `/openapi.json`（服务器编排默认关闭）。

### Changed

- **Docker Compose 部署形态改为四服务**：新增 `redis`（AOF、`maxmemory-policy noeviction`、healthcheck、独立数据卷 `icd-redis-data`）与 `worker`（同一后端镜像，Celery `-c ${ICD_WORKER_CONCURRENCY:-20} -Ofair`）服务，并与登录功能新增的 `mongo`（账号库）并存；`backend` 设置 `JOB_EXECUTOR=celery`、`CELERY_BROKER_URL=redis://redis:6379/0`、`FORWARD_PIPELINE_ENABLED=0`、`MONGO_URL=mongodb://mongo:27017/icd`。`docker-compose.server.yml` 新增 Redis / Worker / Mongo 内存上限变量（`ICD_REDIS_MEM_LIMIT` / `ICD_WORKER_MEM_LIMIT` / `ICD_WORKER_MEMSWAP_LIMIT` / `MONGO_MEM_LIMIT`）与 Worker `stop_grace_period: 30s`。交付包需额外离线提供 `redis:7-alpine` 与 `mongo:7.0.14` 镜像；`scripts/build-image.sh` 已同步导出三个归档（后端 / Redis / Mongo）并写入 `BUILD_INFO`。
- **部署说明改为四服务部署**：§1 部署形态、§2 内存/CPU 建议、§3 交付物、§4 目录、§5.2 镜像导入、§5.4 内存与 Worker 并发分配公式（API 20%、Redis 512MB、Mongo 1GB、其余给 Worker，并发按每路 ≥1GB 自动调小）、§5.5 启动、§5.6 验收（Redis PING / Worker concurrency / 四容器内存上限）、§6 命令速查、§7 运维、§8 更新、§9 常见问题、§10 注意事项同步更新。
- **API 文档补充 Celery 模式语义**：新增 `api.md` 第 18 节，说明执行模型、跨进程状态/日志同步、取消 / 强制终止 / 放弃 / 续跑的 409/503 语义、故障恢复与正向 503；第 5、13 节的启动扫描与队列描述按执行模式区分。接口路径与请求/响应字段不变。
- **权限变化**：`GET/PUT /api/v4/settings`、`POST /api/v4/history/delete`、HLR 表格样式新建 / 更新 / 删除改为仅管理员；HLR 样式列表 / 扫描 / 试解析对登录用户开放。`GET /jobs`、`GET /history`、任务状态 / 结果 / 日志 / 日志下载 / 产物下载 / 匹配中间产物查看 / 继续 / 放弃 / 终止均按归属过滤；`V4JobListItem` 与 `V4HistoryItem` 新增 `owner_username`（仅展示）。`GET /api/v4/health` 新增 `"database": "ok"`，Mongo 不可用时返回 503。未登录调用受保护接口由原先可用变为 401，属于预期行为变化。
- **交付形态**：Windows 桌面打包（PyInstaller）本阶段暂停，只保证内网服务器 Docker 部署；任务与分析产物入库（阶段 B）不在本期范围。服务器内存预算需为 Mongo 预留（默认上限 1 GB），物理内存 < 8 GB 需按 `部署说明.md` 重新评估，1–2 GB 机器不满足本方案要求。该改动需**重建后端镜像 / 覆盖前端产物 / 重新导出交付包**才生效。

### Fixed

- **Celery Worker 无法启动（`kombu.exceptions.VersionMismatch`）**：kombu 5.7 的 Redis transport 要求 redis-py ≥ 6.1，原依赖 `redis>=5.0,<6` 会安装 5.3.1，Worker 启动即报 `Redis transport requires redis-py versions 6.1.0 or later`。已改为 `redis>=6.1,<7`。该问题在 2026-11-12 本地 Docker 实测定位。

## [Unreleased] - 2026-11-10

### Changed

- **正向管线升级并原样集成「发送工具集成版 V5」（内存 / 磁盘占用优化，接口与产物不变）**：`backend/forward/` 代码树整体同步到 V5（同步 82 个受控文件，相对当前 HEAD 为 15 个内容修改、3 个新增、0 个删除；新增 `common/jsonstream.py`、`tests/test_io_reduction.py`、`tests/test_memory_reduction.py`；工程专用的 `mock_llm_server.py` / `multi_judge_config.mock.json` 保留；`input/`、`output/`、`runs/`、`__pycache__`、`EoICD侧数据处理/data/`、`identity_match/src/cache/`、`单judge结果汇总/outputs/` 不参与同步）。V5 的变化集中在资源占用：属性比对大报告改用 `common/jsonstream.py` 流式解析（不再整文件载入）；阶段1 共享产物由 `--eoicd-processed-dir` 直接引用，不再逐 judge 复制；`retained_*`、`attr_not_mentioned_*`、`attr_clustered_*` 等中间态默认不落盘（`config.output` 的 `save_retained_intermediate` / `keep_not_mentioned_intermediate` / `keep_clustered_intermediate` 可显式保留）；judge 子进程增加 `--no-report-archive`，不再归档 `report_*.json`。工程集成层契约（`[tokens] delta=N` 增量标记、三类 sidecar、`--base-tokens`、Word 报告总 Token 行、`--ai-key` 日志脱敏、`使用说明.md` §6.1）在上游删除后由工程侧重新落回（13 处代码/配置补丁 + 1 处文档补丁）。上传字段、结果口径与两份交付物名称不变，**反向管线零改动**。该改动需**重建后端镜像**才生效。
- **模型设置：三家 LLM 的思考模式改为前端可开关（反向 + 正向）**：前端「模型设置」页在三个模型名下方各新增一个「思考模式」开关，默认开启；保存后与模型名一起写入 `OUTPUT_DIR/settings.json`（`deepseek_thinking` / `minimax_thinking` / `qwen_thinking`）并立即写入 `DEEPSEEK_THINKING` / `MINIMAX_THINKING` / `QWEN_THINKING`，无需重启。协议按 provider 区分：DeepSeek 开启时保持 `thinking: enabled` + `reasoning_effort: low`，关闭时只发 `thinking: disabled` 且不发 `reasoning_effort`；Qwen 开启时保持历史请求体（不发送 `enable_thinking`），关闭时发 `enable_thinking: false`；MiniMax 按 Qwen 兼容协议发送 `enable_thinking: false`，是否生效取决于 `MINIMAX_BASE_URL` 指向的接口：指向 Qwen 兼容接口时生效，旧版 MiniMax OpenAI 兼容接口可能忽略该参数；槽位仍按 minimax 记账与出报告。缓存 key 在关闭时追加 provider 级 `_thinking=disabled` 变体，开启路径沿用历史 key。旧 `settings.json` 缺开关字段时回落环境变量 / 默认开启；`PUT` 省略开关字段时保留当前值。**正向管线（完整性分析）同日接入同一开关**：正向没有统一 LLM 客户端，`forward/config_builder` 为每个真实 judge / 仲裁器写入 `provider`，`multi_judge_runner` 以 `AI_PROVIDER` 传入 judge 子进程；HLR 聚类 AI 映射、名称判定、术语翻译、属性比对（含冲突判定）、Step5 / 5.5 仲裁共 5 个请求构造点在**关闭时**追加对应 provider 字段（DeepSeek `thinking: disabled`，Qwen / MiniMax `enable_thinking: false`），开启 / 未知 provider / mock 时请求体与历史一致。正向该改动需**重建后端镜像**才生效；无新增第三方依赖与端口。

## [Unreleased] - 2026-11-09

### Added

- **自定义 HLR 表格样式：扫描 Word 表格、编辑行标签映射、试解析并保存样式，适配不同控制器 / 文档的需求表写法**：不同控制器与文档的 SWHLR Word 需求表在行标签（如「需求编号 / 需求正文 / 基本原理」）与需求表位置上写法不一，此前只能修改 controller profile 的 YAML 并重新部署来适配。现在新增一套「HLR 表格样式」能力：新增 `GET/POST /api/v4/hlr-schemas` 与 `PUT/DELETE /api/v4/hlr-schemas/{schema_id}` 管理自定义样式（服务端持久化在 `OUTPUT_DIR/hlr_schemas.json`、全局共享，名称忽略大小写唯一，内置模板只读）；`POST /api/v4/hlr-schemas/scan` 扫描上传 .docx 的表格结构（表序号、行列数、疑似需求表、行标签与值预览）；`POST /api/v4/hlr-schemas/preview` 用指定样式试解析并预览前 5 条需求与告警——扫描与试解析均在本地完成，**不调用 LLM**。内置 4 个只读模板（`builtin_ams` / `builtin_fgmc` / `builtin_hscu` / `builtin_rpdu`）由现有 controller profile 派生，可直接作为编辑起点；RPDU 使用内置解析路径，仅列出、不适用于自定义样式。`POST /api/v4/coverage-analysis` 新增可选表单字段 `hlr_schema`，支持完整样式配置、`{"template_id": ...}`、`{"schema_id": ...}` 三种形式：仅支持 `.docx`，使用时必须显式选择系统类型，内置模板须与所选控制器一致；样式快照写入任务目录与 manifest，续跑与历史结果不依赖样式是否仍存在。**不传 `hlr_schema` 时行为与改动前一致**；样式只影响 HLR 解析（行标签映射与需求表识别），匹配、追溯、标注 hook 与后续判定流程不变。前端上传页新增样式编辑器（扫描、标签映射、试解析、保存 / 修改 / 删除）。新增「其他系统（通用）」系统类型 `generic`：没有内置解析规则，必须配合自定义样式使用，不支持追溯预筛，且不参与自动识别（需显式选择）；样式的「是否为需求」列改为可选映射，映射后才启用非需求过滤（未映射时即使 FGMC 系统类型也不过滤）。该改动需**重建后端镜像 / 覆盖前端产物**才生效；无新增第三方依赖、无新增环境变量与端口。

### Fixed

- **反向匹配：内部通道识别补充“两通道 + 收到”的源选择写法（HLR_5113）**：AMS 内部通道前置判断（R_norm）此前要求同一子句至少 3 个不同通道词，且数据路径动词只有 `接收/发送/解析/写入`；`1103测试1.docx` 的 `FSF21000101_HLR_5113` 使用“从对侧通道和对邻通道收到的 LABEL37 有效标志…进行源选择”写法，同句只有 2 个通道词且动词为“收到”，因此未被识别，按 `A429显式` 带 1 个错误候选 Block（`L37/BAS_BLEED_PRESSURE_REF_psig`）以 `待确定` 进入 AI 裁判。现将 AMS `internal_channel_min_terms` 由 3 调整为 2，并在 `internal_channel_data_path_pattern` 增加“收到”；规则仍保持**逐子句**判定，不按整条需求统计通道词。**验证**：HLR_5113 由 `待确定/1 Block` 变为 `无匹配/0 Block/[内部接口]`，`1103测试1.docx` 其余 4 条需求与 HLR_4443、HLR_2939、HLR_915 等回归样本逐条不变；历史 200 个 AMS job / 137 条去重需求中，新规则命中集合与旧规则完全一致（6 条），新增命中 0 条，5 条非内部通道需求（HLR_2939/680/4443/14466/14470）均未被误判。**边界**：仅 AMS 启用；仍只做逐子句判定，HLR_4443 这类“通道词分散在不同表格行”的外部需求不受影响；需重建后端镜像才生效。

## [Unreleased] - 2026-10-29

### Added

- **正向管线升级并原样集成「发送工具集成版 V4.1」**：`backend/forward/` 代码树整体同步到 V4.1（上游 80 个文件全部到位；相对仓库 HEAD 内容变化 26 个（含集成层补丁）、新增 7 个；工程专用的 `mock_llm_server.py` 保留；运行时目录 `input/`、`output/`、`runs/`、`__pycache__`、`identity_match/src/cache/`、`单judge结果汇总/outputs/` 不参与同步）。V4.1 的业务变化包括：**HLR 需求文件新增 .xlsx 支持**（`cluster_hlr.parse_xlsx` 按表头定位字段、支持双段布局）；中文名称信号在身份匹配前做**术语翻译预扫**（`name_translator.py`，按名去重 + 磁盘缓存，API 失败回退原名）；新增 `null_identity_gate_all`、`per_signal_cap_*` 等召回门控配置；新增 `attr_value_normalizer.py` 属性值归一化与 `rejection_utils.py` 拒答识别；聚合/报告新增 **judge 有效性**（正常完成 / 超时 / 被硬上限 watchdog 终止）与**复核失败记账**（`review_failures` / `review_applied_stages`，区分「获得第二裁决」与「复核调用失败」）；judge 增加硬上限 watchdog 与 `killed_by_watchdog` 标记；单 judge 阶段超时可由 `INTEGRATION_STEP_TIMEOUT` 控制；EoICD 侧处理改为**纯输入驱动**（`resolve_active_sides` / `--sides`：用户给了哪一侧输入就处理哪一侧，不再按 `projects.py` 的 sides 硬开关），并补齐 fgmc subscriber 侧；`save_intermediate` 默认关闭。工程适配层同步更新：进度标记正则确认兼容 V4.1（`> [阶段1 共享]` / `> judge[n]` / `> [复核路由]` / `> 多 judge 聚合完成` / `[汇总] 已写出` / `[tokens] delta=`）；token 统计契约（增量标记、identity/attribute/AI 映射 sidecar、`--base-tokens`、summary `token_usage`、Word 总用量行）在上游 V4.1 删除后由工程侧**重新落回源树**并在 `使用说明.md` §6.1 保留说明；`run_integration.py` 的 `--ai-key` 日志脱敏在 V4.1 移除后重新加回；`mock_llm_server.py` 新增术语翻译请求分支（`术语翻译助手` + `ABBR:`），避免 mock 模式把翻译请求当通用 JSON 缓存。适配层还对每任务代码树副本跳过 `identity_match/src/cache` 与 `单judge结果汇总/outputs` 运行时缓存。**反向管线未改动**。该改动需**重建后端镜像 / 覆盖前端产物**才生效。
- **正向接口与前端支持 .xlsx HLR 需求文件**：`POST /api/v4/completeness-analysis` 的 `hlr_word_file` 校验从 `.docx` 放宽为 `.docx / .xlsx`（字段名不变）；前端上传区文案改为「HLR 需求文件（Word/Excel）」、`accept` 增加 `.xlsx`、未上传提示同步更新；完整性分析「系统类型」下拉的 EPS 选项文案改为「配电系统（EPS）」（`value="eps"` 不变）。

### Changed

- **云服务器交付包：对外访问端口改为 8182，未执行 §5.4 时默认容器内存上限改为 10 GB**：`docker-compose.server.yml` 的端口映射由 `8000:8000` 改为 `8182:8000`（容器内 uvicorn 仍监听 8000，前端同源相对路径无需改动）；`mem_limit` / `memswap_limit` 的兜底值由 `640m` 改为 `10g`，仅在未写根目录 `.env`（即跳过 `部署说明.md` §5.4）时生效；执行 §5.4 时仍按宿主实际内存重算并覆盖。`部署说明.md` 同步更新端口、内存说明与验收命令。该改动随下一交付包生效；服务器防火墙/安全组需放行 **8182/tcp**（原 8000 可关闭）。

### Fixed

- **反向匹配：Label 存在但候选被硬门控全部剔除时按无匹配处理，不再以 0 证据进入 AI 裁判**：`match_reverse` 的 A429显式兜底分支在 Path1 无候选时，会重评分全部 Label 块并执行硬门控；旧逻辑仅按“Label 是否存在于 EoICD”决定 `match_type`，候选被硬门控全部剔除后仍输出 `待确定`，`build_reverse_cases` 随即把 0 个 Block 的 case 送裁判（job `8569002a` 的 `FSF21000101_HLR_2939`：EoICD 仅有 `L20/AFT_CED_U1`，方向为接收、`signal_name=0`，与 HLR 发送方向冲突被门控剔除，仍进入裁判）。现改为以“硬门控后是否仍有候选”为准：`match_type = "待确定" if scored else "无匹配"`。**验证**：HEAD 与工作区代码在同一输入上差分（6 个历史 job 全量 HLR），仅 20 条零 Block `待确定` 变为 `无匹配`，全部 `matched_profile_keys` 逐条一致，`hlr_已匹配` 与 `eoicd_blocks_matched/unmatched` 不变；当前 job 仅 HLR_2939 变化（其余 7 条逐字段不变）；四 profile 回归（AMS 23 / HSCU 10 / FGMC 7 / RPDU 11 条）匹配类型 0 变化；`1029测试1.docx` mock 全流程 8 条 HLR、裁判 case 5 条，HLR_2939 进入无匹配，3 份单模型/共识 Word 正常生成。**边界**：仅 A429显式兜底分支；仍有 Block 的 `待确定`（历史 509 条）不受影响；`reverse_report.json` 与任务日志中的“未进入AI裁判”汇总句仍按原逻辑统计 `待确定`，但不渲染进任何 Word，经确认暂不修改。该改动需**重建后端镜像**才生效。
- **反向匹配：环控（AMS）内部通道需求按 Label 号巧合匹配，被裁判误报不一致**：`邻通道、对侧通道、对邻通道A429接收数据` 描述的是两型控制器之间的内部数据路径，不体现为 EoICD Pub/Sub 接口；旧流程仅按 Label 号命中 Block，信号名/位定义无法对应，裁判据此判 inconsistent/needs_review（job `0a724eaa` 中 HLR_915/916/923/926 共 4 条，3 条待确定 + 1 条误判已匹配）。本次在匹配层增加 AMS 专属前置判断（R_norm3）：新增 `matching/internal_channel.py`，同一子句（按 `。；;\n` 切分）内至少出现 3 个不同通道词（`邻通道`/`对侧通道`/`对邻通道`，先展开 `邻/对侧/对邻通道` 等共用后缀简写，分隔符支持 `、，和及与或以及或者`）且出现数据路径动词（`接收/发送/解析/写入`，可带 `A429`）即命中；命中后直接输出 `match_type=无匹配`、`match_evidence.internal_channel=true`、summary `[内部接口] 内部通道数据（labels: …），不在 EoICD Pub/Sub 范围，按无匹配处理`，不进入 Block 评分、不占用 `matched_block_keys`，并跳过 trace 模式的全量 EoICD 兜底重试。规则由 profile `matcher` 配置驱动：`MatcherEnhancementConfig` 新增 5 个字段（默认关闭/空），仅 AMS `config.yaml` 启用；`internal_channel_exclude_pattern` 预留告警语境排除，AMS 当前留空（不排除）。`match_reverse` 与 `_merge_reverse_match_outputs` 的 `stats` 增加 `hlr_内部接口` 子计数。**验证**：job `0a724eaa` 匹配层复跑，4 条内部需求全部 `无匹配` + `internal_channel=true`，其余 4 条 `match_type`/`matched_profile_keys`/`summary` 逐字段不变；`hlr_已匹配/待确定/无匹配` 4/4/0 → 3/1/4，`eoicd_blocks_matched/unmatched` 22/1606 → 10/1618；39 条环控文档 21 条内部全部命中、18 条外部 0 误报；57 个历史 AMS job 去重 111 条需求，新旧规则命中集合一致（5 条）；mock 全流程 4 份 Word 均显示 `[内部接口]`。**边界**：仅 AMS 启用；两通道/单通道不命中；告警语境暂不排除；HLR 级整条判定（混合范围需求也会整条无匹配）。该改动需**重建后端镜像**才生效。
- **反向输入解析：HLR Word 文档第一张表是需求表时被静默跳过**：`HLRWordParser` 的需求表扫描起点按 `glossary_table_index + 1`（未定位术语表时）或 `glossary_idx + 1` 计算，AMS（索引 0）、FGMC（索引 1）等 profile 因此永远不会扫描文档表 0。部分测试文档第一张表就是需求表，该表需求既不出现在 `hlr_requirements.json`，也不产生 parse warning（AMS/FGMC 未开启 `register_skipped`），属于静默丢失。实测 `1029测试1.docx` 丢失 `FSF21000101_HLR_2939`（4→5 条），`环控控制器控制软件待确认需求.docx` 丢失 `FSF21000101_HLR_288`（23→24 条）。修复：在 `after_glossary` 模式下，仅当表 0 已被识别为需求表（列 0 存在 `id` 行头）且同时含 `id` + `content` 两个行头时，将其追加到扫描序列最前；其余前置表、`all_tables` 路径、既有提取门控与术语表解析均不变。**验证**：对 27 份历史反向 docx 做修改前后逐份快照比对，仅上述 2 份各多 1 条需求且排首位，其余 25 份的需求 ID、正文哈希、术语/缩略语数量、告警类型完全一致（含 4 份 HSCU 文档）；`1029测试1.docx` mock 全流程通过（5 条需求、4 份 Word 正常生成）。**边界**：本次只纳入表 0，表 1～扫描起点之间的前置需求表仍保持原行为；该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-28

### Added

- **反向管线：SWHLR 文档缩略语/术语作为前置知识注入裁判与低星复查（匹配层不变）**：此前 `hlr_requirements.json` 虽可能解析出 `glossary`，但标注、匹配、裁判、共识、复查均未消费；同时旧解析只认 `glossary_table_index` 指向的 3 列缩写表，表头改为「术语」、列顺序变化或表序号变化即失效。本次新增 `parsers/glossary_tables.py`：按**表头语义**识别缩略语表（缩写/缩略语/简称/英文缩写/代号/abbreviation/acronym 等别名）与术语表（术语/名词/词汇/用语/term 等别名），列角色（缩写/英文全称/中文全称/定义）按表头文本解析、再按位置兜底，不依赖固定表序号、列数或列顺序；需求表先由 `id` 行头识别并排除，修订记录/文档信息等结构表不按形状误判。仅对**首张需求表之前**的前置表启用形状兜底（左列短词 / 右列长定义），并登记 `glossary_shape_fallback`（仅 `register_skipped` 开启时写盘）。新增 `HLROutput.terms`（术语表）与 `ReverseCase.glossary_hits`；`terms` 为空时不写入 `hlr_requirements.json`，无术语表的文档产物与改动前**逐字节一致**，HSCU 金样通过。新增 `matching/glossary_index.py`：按每条 case 的 SWHLR 正文/基本原理（及匹配 Block 的信号名）检索缩略语/术语，只把命中项写入 `glossary_hits`（拉丁键按 token 边界、中文键按子串，通用词不作为检索键，默认上限 20 条 / 1500 字符）；初判与低星复查 prompt 在 SWHLR 位声明之后追加「文档术语与缩略语（仅本 case 命中项）」，明确其仅用于理解 SWHLR 用词、不是 EoICD 定义、冲突时以 EoICD 为准。未命中 case 的 prompt 与 LLM 缓存 key **逐字节不变**；匹配评分/聚类/匹配结果未改动。实测新样例 `1022测试1.docx`：17 条需求、68 条缩略语、12 条术语、0 解析告警；旧样例 `1019测试1.docx` 仍为 10 条需求 / 2 条缩略语 / 无 `terms` 字段。**边界**：升级前已落盘的 `hlr_requirements.json` 不含 `terms`，续跑不会重新解析，需重跑 Step 1 才有术语注入；该改动需**重建后端镜像**才生效。

### Fixed

- **反向裁判：修正英文范围端点被拆成独立单 bit、以及位偏移只认 `BitOffsetWithinDS` 导致的误判**：SWHLR `bit13至bit28为…` 的端点 `bit28` 此前被 `extract_bit_fields` 追加为独立的 `offset=28,size=1` 断言，裁判 prompt 同时出现“范围 13~28”与“单 bit 28”两条互相矛盾的声明；现英文单 bit 的三个提取器在命中位置紧邻范围分隔符（至/到/~/～/-/—）时跳过，`_BIT_RANGE_RE` 的分隔符同步扩到与范围推导正则一致，逗号后真正独立的断言不受影响。同时，EoICD 对同一信号可同时提供 `BitOffsetWithinMsg`（消息内）与 `BitOffsetWithinDS`（数据集内）两套坐标，旧规则把英文 `bitN` 绑定 DS，三家裁判因此把与 RP `BitOffsetWithinMsg=13` 完全吻合的 HLR 511 判成不一致；现初判/复查规则改为“与任一可用基准吻合即一致，与全部基准都不吻合才判不一致”，不按发送/接收侧预先指定基准，并在 prompt 中按数据列出两套基准的 offset / 位宽 / 来源侧。实测 `1028测试.docx`：HLR 511 由三家一致 inconsistent 转为全部 covered（5★ full），真实位号对调的 HLR 288 仍保持三家一致 inconsistent。匹配/聚类/评分/Block 组成未改动；提示词变更使旧裁判缓存失效。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-26

### Added

- **反向裁判可见 DP / RP 分侧原始定义（Block 名称、聚类方法、匹配过程与匹配结果全部不变）**：P2.4 合并以同行 DP 值覆盖 RP 条目（RP 仅保留 `Label` / `SDIExpected`），裁判只能看到合并后的 `merged_attributes`，无法判断某个名称 / offset / size 究竟来自发布侧（DP）还是接收侧（RP）——两侧写法不同（如 DP 用 `BitOffsetWithinDS`、RP 用 `BitOffsetWithinMsg`）时容易被判成不一致或漏判。本次在解析器 P2.4 覆盖**之前**按 Subscriber 行快照两侧叶子属性，存入 `EoICDOutput.side_pairs`（`Field(exclude=True)`，主 `eoicd_requirements.json` 逐字节不变），仅保留裁判可见的 `REVERSE_KEY_ATTRS` 白名单属性、沿用统一的 `值 单位` 格式；`build_blocks` 新增可选 `side_pairs` 参数聚合成 `ICDBlock.side_views`（**只挂数据**：分组键、遍历顺序、`block_key`、`attributes` 与匹配结果均未改动，无快照时为空列表），同侧属性集完全相同的多条记录合并名称展示（通道型数据不会刷出一长串重复视图）。初判与复查提示词同步渲染「分侧原始定义（DP=发布侧，RP=接收侧）」，并对两侧不一致的情形提示在分析中说明。**续跑一致性**：`side_pairs` 是内存字段，续跑走缓存的 `eoicd_requirements.json` 时会静默丢失，因此 `_parse_eoicd` 在旁边原子写 `eoicd_side_pairs.json` 旁车（空快照会清除旧旁车），续跑时加载，CLI `parse-eoicd` 同样写出。**边界**：仅同行 Publisher + Subscriber 表可建立分侧配对，只有 Subscriber 表时无 DP 侧可展示；旁车只对本次升级后的新任务生成，旧任务续跑 `side_views` 为空；提示词变更使已有裁判缓存键失效，升级后首次运行会重判。实测：HSCU 样例需求与 Block 形状哈希与改前**逐字节一致**（30,748 条 / 1,848 个），751 个 Block 带分侧视图，首跑与续跑结果完全一致；AMS 样例 137,758 条需求、2,160 个 RP 信号快照、1,707 个视图合并了通道名称；新增单测 6 个。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-20

### Fixed

- 修复 **反向匹配把「SDI=0或1」这类行内枚举只取第一个值，导致 SDI 兄弟 Block 被硬门控剔除、裁判误报「EoICD 的 SDI 只有 0」**：`_SDI_RE` 只捕获每个 `SDI` 关键字后的单个数字，`SDI=0或1` / `SDI=2或3` 分别只得 `{'0'}` / `{'2'}`；`_apply_hard_gates` 的 SDI 矛盾门控据此把 SDI=1（EEC1B）/ SDI=3（EEC2B）等合法 Block 直接删除，裁判只看到一个 SDI 变体。新增 `extract_sdi_values()`（`hlr_classifier.py`）解析用 `或`、`、`、`/`、`和`、`及`、`,`、`，` 连接的枚举，`_score_block` 的 SDI 打分与 Gate 2 统一改用该集合；`_SDI_RE` / `extract_sdi()` 保持原样。单 SDI（`SDI=1`）与多段独立 `SDI=1 … SDI=2` 的提取结果与旧实现完全一致——2371 条历史 SWHLR 回归仅 `HLR_512`/`HLR_513` 两条枚举写法发生变化，其余 0 差异；job `e114c550` 复算后 HLR_512 保留 EEC1A+EEC1B、HLR_513 保留 EEC2A+EEC2B，其余 6 条 SWHLR 匹配结果逐条不变。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-19

### Added

- **正向管线升级并原样集成「发送工具集成版 V3」**：`backend/forward/` 代码树同步到 V3（26 个文件更新、3 个上游删除的启动脚本同步删除、新增 `tests/` 自测 6 个；工程专用的 `mock_llm_server.py` 保留）。V3 的业务变化包括：控制台进度标记改为 ASCII（`> [阶段1 共享]` / `> judge[n]` / `> [复核路由]` / `> 多 judge 聚合完成`，替代 V2 的 emoji 标记）；新增每 judge 专属 AI 映射（`--ai-update`，`ai_update_maps` 默认 true；MOCK 配置由适配层显式置 false，保证免密钥可跑）；映射写入原子化 + `generation` 字段 + 单映射失败容错；新增 `parallel_api_keys`（同一 judge 多密钥并发）与 `word_detail_mode`（默认 `exceptions_only`，Word 只列异常项，Excel 仍全量）；工作区白名单校验、Tier1 单位归一化等。工程适配层同步更新：`app/forward/execution.py` 进度正则改为 V3 标记；token 统计新增 AI 映射 sidecar（`<judge_ws>/ai_update_token_usage.json`）并与既有 `[tokens] delta=N` / identity·attribute sidecar / `--base-tokens` 契约合并，父进程对带 `[judge_N name]` 前缀的回显行按 `search` 解析；`run_integration.py` 日志对 `--ai-key` 值脱敏（显示 `***`）；Excel 兜底改为调用 V3 脚本的 `main()`（V3 的 `__main__` 是自测入口）。**反向管线未改动**；终止任务仍按进程树整体 kill（V3 子进程未创建新进程组）。该改动需**重建后端镜像**才生效。
- **任务 token 用量统计与展示：运行中实时累计、完成页、全部 DOCX 报告与历史列表**：此前任务执行过程中和完成后都看不到模型 token 消耗。本次新增按任务累计的**总 token 用量**：反向在三个 LLM 客户端每次 `resp.json()` 后采集（截断重试的每一次响应都计入，业务调用点零改动）；正向在三个真实调用点（identity / attribute matcher + 仲裁器）采集，经子进程 stdout 增量标记逐层汇总到父任务。任务状态接口、反向/正向结果接口与历史列表展示任务总量；5 份 DOCX 中，反向 3 份单模型报告各展示**该模型自身**的累计用量（同一 provider 的标注、裁判、共识、复查调用均计入该模型），多模型共识报告与正向报告展示任务总量。口径：接口与前端**只展示总量**（不拆输入/输出、不展示调用次数）；报告所需的分 provider 用量独立累计并随 manifest 持久化，不进入 API；**续跑累计**（`relaunch_from_manifest` 不清零，正向经 `--base-tokens` 传入续跑前总量）；**旧任务**（升级前 manifest 无该字段）接口返回 `null`、前端隐藏、DOCX 不写行，不伪装成 0；**MOCK** 任务 0 为有效值并带 MOCK 标签；**CLI** 不绑定任务，报告不写该行。前端：运行中显示「已消耗 Token」pill（状态轮询 10s → 5s），完成页新增 Token 用量卡片，历史项追加 `· Token N`；数值为空时自动隐藏，窄屏有紧凑样式。内部实现：`Job.total_tokens` 线程安全累加 + 5 秒节流落 manifest；正向 `[tokens] delta=N` 增量标记 + 每 stage sidecar + adapter 绝对对账 `base + max(实时增量, 汇总增量)`；反向 Step 6 在生成 4 份 DOCX 前取一次「总量 + 分模型」快照共用。**无新增依赖 / 环境变量 / 端口**，数据写入现有 `job.json`。该改动需**重建后端镜像 / 覆盖前端产物**才生效。
- **前端新增「模型设置」页：运行时修改 DeepSeek / MiniMax / Qwen 三个模型名，无需重新部署**：服务器部署完成后现场无法编辑 `backend/.env`，此前每次改模型名都必须让服务器人员重建容器。新增 `GET /api/v4/settings`（读取当前生效值、是否自定义、上次保存时间）与 `PUT /api/v4/settings`（三个字段全量提交，校验空/超长/控制字符）。保存时原子写入 `OUTPUT_DIR/settings.json`（Docker 中即挂载的 `./backend/output/settings.json`，容器重建后保留）并立即更新 `os.environ`；反向 `v4/llm/factory.get_llm()` 每次调用、正向 `forward/config_builder` 每个任务开始时读取模型名，因此保存后无需重启。启动时 `main.py` lifespan 回读落盘值（优先于 `.env`），损坏/字段不合法的设置文件只告警并回落部署配置。前端顶部导航新增「模型设置」（`/settings`）：三行厂商卡片 + 等宽输入框 + 保存/撤销 + 页内成功/失败提示，沿用现有视觉语言；默认状态显示「部署默认」，保存后显示「已自定义」与上次保存时间。API key / base_url / `JUDGE_PROVIDERS` 不在本页管理；当前系统无鉴权，能访问页面的用户都可以修改（内网演示原型的已知限制）。新增后端单测 8 个。该改动需**重建后端镜像 / 覆盖前端产物**才生效。

### Fixed

- 修复 **正向 V3 集成后 Excel 兜底报告在「报告生成」步骤失败（`ModuleNotFoundError: No module named 'multi_judge_aggregate'`）**：V3 的 `gen_excel_report.py` 在模块顶层导入同目录的 `multi_judge_aggregate` / `multi_judge_report` / `multi_judge_summary`；正常执行脚本时 Python 会自动把脚本所在目录加入 `sys.path`，但适配层为调用 V3 的 `main()`（V3 的 `__main__` 是自测入口）改用 `python -c` + `runpy.run_path`，此时 `sys.path[0]` 是工程根而非 `multi_judge协同/`，三个兄弟模块不可见。runner 自己生成的 xlsx 虽已写出，兜底调用抛异常仍使任务判失败。修复：`run_excel_report` 在 runpy 前把脚本所在目录插入 `sys.path`，等价于正常脚本执行。本地已复现原错误并验证修复后 import 通过；新增回归用例后 `test_forward_artifacts.py` 10 passed、正向目标套件 67 passed。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-16

### Added

- **历史结果新增「匹配中间产物」（reverse_matches）浏览器内查看**：历史结果页此前只能拿到七类对外产物与运行日志，而反向匹配阶段的中间明细 `output/v4/{job_id}/output/reverse_matches.json`（Step 3 输出：每条 SWHLR 的 `match_type`、命中的 `matched_profile_keys`、匹配证据与全局统计）按 ADR-001 D7 不对任何接口暴露——排查「某条 SWHLR 为什么没匹配上」时只能登服务器看文件，而部署环境下这正是拿不到的东西。新增 `GET /api/v4/jobs/{job_id}/intermediates/reverse-matches`：**只读查看**（`Content-Type: application/json` 且不发 `Content-Disposition`，浏览器新标签页内联渲染、不落盘，需要留档时在页内另存；**响应体即磁盘原文，不重新序列化**，与同事参考文件 diff 时逐字节可比）。`GET /api/v4/history` 列表项新增 `has_reverse_matches` 字段（与 `has_log` 同理、**不属于** `outputs` 七类词汇表：只有反向任务会写该文件，正向任务恒为 `false`），前端历史结果页据此渲染「匹配中间产物」查看链接（新标签页打开、无 `download` 属性）。`job_id` 非法 → 400，文件不存在（正向任务 / Step 3 未跑完 / 目录已被删）→ 404。**ADR-001 D7 边界**：JSON 中间产物默认不暴露，本次按 D7 预留的「新开子路由」方式实施，**只开 `reverse_matches.json` 这一个例外**，其余 6 类中间产物仍不暴露（ADR-001 D7 节与「状态」节已加 2026-10-16 更新注记）。该改动需**重建后端镜像 / 覆盖前端产物**才生效。

### Fixed

- 修复 **反向追溯表文件改名（版本后缀 / 落盘清洗 / 编码降级）后任务直接失败的问题**：追溯表此前纯按 `filename_patterns` 定位（AMS 为精确字面名，FGMC/HSCU/RPDU 为关键词 glob），未命中即抛 `FileNotFoundError`（归 `INPUT_FILE`）→ 任务 FAILED——早前记录的「主名失败 → `trace_dir.glob("*.xlsx")` 排序兜底」在 profile 重构（Issue #63 / #74）后已不存在。现 `_discover_trace_files` 改分层定位：**文件名模式优先（行为不变）；未命中时按内容判型兜底**——表 1 = 任一 sheet 首个非空行同时含 ERD 与 ICD 列头关键词（复用既有 `_TABLE1_*_KEYWORDS`），表 2 = 前 50 行内含 `_HLR_` 高层需求编号（RPDU 桥接表与表 1 文件实测均不命中，不会被误认领，保证三表场景桥接表旁落正确）；命中打 `[trace] Table N located by content …` 日志；均识别不出保持原报错（不引入静默行为）。同名类两处小修：候选池 `.xlsx` 改为大小写不敏感收集（Linux 容器下 `.XLSX` 不再漏掉）；表 2 名称匹配优先避开已被表 1 认领的文件（一个文件名同时命中两套模式时让位另一候选；仅剩单文件时才沿用共享旧行为）。实测：4 个 profile 正常任务的索引摘要（HLR→Block 全量映射摘要 + 计数）与改前**一致（零回归）**；`backend/output/v4/` 现存 12 个降级命名任务目录**全部由失败恢复**，且 AMS / FGMC 的索引计数与同名正常任务完全相同（内容判型选出的文件与按名匹配等价）；新增单测 8 passed，全量回归与留档基线同集（214 = 206 + 8）。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-15

### Fixed

- 修复 **HSCU 目录表「一位数 LABEL号」（去前导零写法，`1` = 八进制 `001`）在严格列模式下被静默丢弃，相关需求得不到别名、无法进入匹配**：目录表解析的 octal 单元格校验 `_looks_like_octal_cell` 带有「≥2 位」位数地板——本意是防**行内扫描兜底**路径把 SDI 单值（`0`/`1`/`2`/`3`）误读成 LABEL号，但地板同时作用在**严格列模式**（列已由表头关键字语义定位，该列按表头定义就是 LABEL号 列）上，合法的一位写法被当噪声、整行静默跳过。用户样例 `HSCU裁剪2.docx` 表 4 新增的 `LBL_PWR_ABV1_HSCU|1|1`、`LBL_PWR_ABV2_HSCU|2|2` 两行因此未进字典，需求 `023588` / `022812` 的 `（亦称：…）` 全部缺失（同表多位行如 `LBL_DIS_01_SYS2|146` 不受影响——与 `023071` 有别名、前述两条没有的差异即源于此）。修复：`_looks_like_octal_cell` 增加 `min_digits` 参数（默认 2，行内扫描兜底路径行为逐字不变；严格列模式传 1），一位值沿用既有 `_format_alias_octal` 零点填充到 3 位（`1` → `L001_…`），与 EoICD 块键口径一致。实测：`023588` 获得 `亦称：L001_PWR_ABV1_HSCU（SDI=1）`、`022812` 同 L 号别名补齐；ams / fgmc / rpdu 及 **HSCU 全篇样例（`HSCU软件高层需求-裁剪.docx`）解析产物逐字节不变**；适配性单测 T1–T18b **19 passed**（新增 T18：严格列一位数入典并注出别名；T18b：行内扫描仍拒一位数的回归守卫；对照模拟修复前行为 T18 失败 / T18b 通过）。该改动需**重建后端镜像**才生效。
- 修复 **HSCU 模板式需求（正文以 `XXX` 占位、具体信号列在「基本原理」栏）拿不到别名、匹配无路由键**：别名注入此前只扫描 `content`（需求正文），而新增样例需求 `024046` 的正文是 `当 XXX_R1_Valid为TRUE时，…将XXX_R1的值赋给XXX…`，具体信号写在「基本原理」——`其中，XXX为以下信号：ABV2_LOAD_VOLT_AVAIL_RPDU ABV3_LOAD_VOLT_AVAIL_RPDU。`（目录表词典中二者均在：L051/SDI=2、L051/SDI=3）。正文里既无 `LBL_` 引用也无词典内信号名 → `（亦称：…）` 为空，而标注环节与匹配器都只从 content 取路由键（`extract_labels(hlr.content)`，修复前实测 **`[]`**）→ 该需求必然落入「逻辑/非通信」0 候选。现扫描源扩展为 **content + rationale（基本原理）**（同名跨源去重、按出现序注入），别名依旧只写入 content。实测：`024046` 得到 `（亦称：L051_ABV2_LOAD_VOLT_AVAIL_RPDU（SDI=2，SSM类型=DIS）、L051_ABV3_LOAD_VOLT_AVAIL_RPDU（SDI=3，SSM类型=DIS））`、路由键 **`[] → ['L051']`**；**P0 样例解析产物逐字节不变**（022996 的原理栏提及 `LBL_CMD1_OHMS` 与正文重复、跨源去重后无新增）；ams / fgmc / rpdu 金样 0 行差异；适配性单测 T1–T19b **21 passed**（新增 T19：原理栏信号入别名；T19b：正文/原理重复不双注入）。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-12

### Added

- **反向管线单次模型请求超时外提为环境变量 `LLM_TIMEOUT`（默认 120s，不设置时行为与改前逐字一致）**：此前三家 provider 客户端的每次 HTTP 请求固定 120s 静默超时（非总时长上限；截断自适应重试以该值为基数自动 ×2）。内网网关较慢时会把「慢但活着」的调用误杀——标注环节曾偶发一次 `ReadTimeout`（该条 HLR 三轮重试全败即静默回退为空标注，虽有脚本分类器兜底但匹配信号减弱）。现在客户端经工厂统一读取 `LLM_TIMEOUT`（秒；未配置或非法值回落 120），启用只需在服务器 `backend/.env` 写一行（普通用户操作，无 sudo）；与 `DEGRADATION_CASE_TIMEOUT`（默认 300s）配合时应保持前者小于后者。该改动需**重建后端镜像**才生效。

### Changed

- **环境变量模板调整：`LLM_TIMEOUT` 由注释选项改为模板启用行（值 120，与代码回落一致，仅作调大入口），`DEGRADATION_EXTRA_WAIT` 模板默认 120 → 240**（配套上一条外提能力）。模板组合（120/240）与 `DEGRADATION_CASE_TIMEOUT=300` 经缩放仿真（真实 `_judge_case_with_timeout` 函数、生产值 ÷100、假 provider）验证无冲突：单请求超时（120s）先于 case 上限（300s）触发（挂起请求归类为 TIMEOUT 错误而非 unclassified 截杀）；第 2 个有效结果后落后者拿到两倍于单次请求的等待窗口（`EXTRA_WAIT` 240s = 2×120s），能在 case 内走到自己的超时；被 deadline 截杀的迟到结果由 drain（300s ≥ 120s）吸收一个完整尝试；截断自愈的单次翻倍值（2×120s=240s）仍小于 case 窗口，极端链条（首次请求耗满 + 翻倍重试）的溢出部分由 drain 兜底。**代码回落值不变**：服务器 `backend/.env` 未写这两行时仍为 120/120，行为与改前逐字一致；采用 240 的额外等待需在 `.env` 写对应一行（普通用户操作，无 sudo；重启容器生效）。
- **反向管线术语规范化：`HLR` → `SWHLR`、独立 `ICD` → `EoICD`（AI 输出链路与剩余用户可见文案）**：此前反向报告标题与「SWHLR ID」列名已规范，但 **AI 提示词与模型输出链路**仍用 `HLR`/`ICD` —— 模型会沿用语料复述术语，报告「分析摘要」「不一致属性」等内容列（如 `"EoICD 定义 19 Bits"` 类示例经模型照搬为 `"ICD 定义 19 Bits"`）继续出现不规范表述。本次统一反向**全链路**（AI 可见 + 用户可见）：4 个提示词（`consensus.md` / `reverse_judge.md` / `re_review.md` / `reverse_judge_rpdu.md`）、提示词拼装字符串（`semantic_judge` / `re_review` / `hlr_labeler` / `reverse_matcher`）、报告与 JSON 文案（`report_generator` / `word_generator` / `consensus_word_generator` / `mock_llm`）、前端正确性分析页文案（5 个文件）；报告明细表列名 `ICD Block` → `EoICD Block`；任务进度行（如网页运行中的 `Step 2/6: SWHLR AI labeling`）/ 任务日志面板输出 / CLI 输出文案（`pipeline` / `cli` / `hlr_labeler` / `hlr_parser_factory` / `coverage`，含复数 `HLRs` 形态；经 2026-10-13 补充决策一并规范化）。**范围边界（保持原样）**：正向（完整性分析）整树与正向交付物文件名、项目名称（ICD工具平台 / ICD 工具诊断信息）、代码标识符 / JSON 字段名 / 注释 / docstring / 输入 Excel 文件名关键词 / 匹配逻辑集合（`_LISTED_SIGNAL_NOISE`）。提示词变更使**进行中任务**的裁判/共识/复查缓存键自然失效并重判（期望行为）；历史任务输出不回溯。该改动需**重建后端镜像 / 覆盖前端产物**才生效。

### Fixed

- **修复 AMS 需求 Word 行标签使用「需求正文」时该行正文（含嵌套表）整体丢失**：部分 AMS 文档采用「需求正文」标签（与 HSCU 风格一致）而非标准「需求中文」，AMS profile 的 `field_map.content` 精确匹配未命中即跳过整行 → 全部需求正文为空并连带标注/匹配降级（实证 job `9153b86b`：5 条需求 `content` 全空、`hlr_无匹配: 5`、嵌套表未被拍平）。修复：`profiles/ams/config.yaml` 的 `content` 别名补「需求正文」（`["需求中文", "需求正文"]`，纯配置、加法式）。隔离回归：同一代码上旧/新别名对既有「需求中文」文档解析输出逐条比对一致（`92ce5d88` 4 条、`31d52e70` 13 条，零扰动）；修复后该输入 5 条正文全部正确提取（含嵌套表拍平 1832/258/549/85/281 字符）。嵌套表拍平逻辑本身无缺陷（经真实 `_cell_text` 在缺陷单元格上直接验证）。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-14

### Added

- **历史结果新增「运行日志」下载（任务失败 / 中断后仍能拿到出错原因与执行过程）**：此前历史结果页只能下载七类产物（Word / Excel），任务一旦失败 / 中断 / 被终止，日志没有任何入口——增量日志接口 `GET /api/v4/jobs/{job_id}/logs` **只认内存里的任务**（进程重启后或已跑完的任务一律 404），用户只能对着「无可下载产物」无从排查。新增 `GET /api/v4/jobs/{job_id}/logs/download`：**磁盘口径**直接返回 `output/v4/{job_id}/job.log`（该任务 stdout/stderr 全集，Tee 逐行同步落盘、封顶 5MB，含失败堆栈；任务中途被 OOM 杀掉也已写到最后一行为止），`Content-Type: text/plain`，保存名 `job_{job_id 前 8 位}_{YYYYMMDD_HHMM}.log`（时刻取日志最后写入时刻，与七类产物同命名规则）。`GET /api/v4/history` 列表项新增 `has_log` 字段（与 `outputs` **并列**，不属于七类对外产物），前端历史结果页据此对每个有日志的条目渲染「运行日志」下载链接——**失败 / 中断的任务常常一个产物都没有，日志是它唯一能给出的东西**。`job_id` 非法 → 400，日志不存在（任务从未真正开始、目录已被删）→ 404；日志随历史结果的整目录删除一并消失。该改动需**重建后端镜像 / 覆盖前端产物**才生效。

### Fixed

- 修复 **HSCU 反向别名注入对「裸信号名」漏补**（需求正文以裸名引用信号时只补一部分别名、其余信号无法进入匹配）：目录表解析的**信号名列登记与 LABEL 名称列口径不一致**——名称列会去通道后缀（`_R1`/`_R2`）登记，信号名列只按原样登记。正文写裸名（如 `EDP1A_SW_ICCP`）时，只有"裸名恰好等于某个 LABEL 名去后缀"的信号能命中（真实样例 26 个信号仅 6 个获得别名；其余 20 个信号在 EoICD 侧存在对应块却全部无法匹配）。现信号名列与名称列同口径、同时登记「原样 + 去通道后缀」两种键，组名型 LABEL（`LBL_OVHD_5_ICCP_R1` 等，信号名列携带 `_R1/_R2`）下的信号也能被正文裸名命中。实测：样例需求别名 6→26、匹配块 24→104、**26/26 信号全部匹配**；ams / fgmc / rpdu 解析产物逐字节不变（无此代码路径）。仅 HSCU 生效，无需新增配置。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-13

### Added

- **HSCU HLR 解析整篇文档适配（解析层新增 profile 维度，默认关闭；仅 HSCU 启用）**：HSCU 目前只有裁剪版样例、拿不到完整的高层需求 Word，而解析层有三处照样例拟合——术语表按固定表索引定位、"需求表 = 术语表之后的所有表"（实际文档中标签总览目录表与需求表交错）、目录表按行宽猜 SDI/SSM/信号名列。现在把三处改为可配置的语义识别，新增三个 profile 维度（`profiles/base.py` dataclass，config 不声明 = 现状行为）：① `glossary_locate.mode: keyword_scan` —— 术语表按"首行命中缩略语关键字"全表扫描定位，未命中则为空且不再约束需求表扫描范围；② `requirement_scan.mode: all_tables` —— 需求表全表扫描（与术语表/目录表位置解耦），`id_pattern` 校验需求 ID 值形态（HSCU 用 `^FSF29`），`register_skipped` 把"疑似需求表却未收录"的表分层登记（强信号 `id_pattern_rejected` / 弱信号 `no_requirement_fields`；宽表目录表与空表/小表不告警）写入解析产物的 `parse_warnings` 字段（**非空才出现**，未启用登记的 profile 产物逐字节不变）；③ `hlr_preprocess.label_catalog` —— 标签总览目录表识别参数声明化：表级判断 `min_columns`/`min_rows`，列级改为**表头关键字语义定位**（`header_keywords` 按角色 name/octal/sdi/ssm/signal 取最左命中列，替代按行宽猜列），`name`+`octal` 命中则严格按列取值（杜绝"序号列劫持 octal"类串列），否则退回行内扫描保底；`sdi`/`ssm`/`signal` 为增强角色、定位不了不猜（宁缺毋错），增强角色的每表命中情况只打一行任务日志（如 `目录表识别 2 张：表0 角色 5/5；表8 角色 3/5（未命中：ssm、signal）`）。降级时写 `label_catalog_not_found` / `label_catalog_header_unresolved` 登记。**验收**：ams / fgmc / hscu / rpdu 四个 profile 的解析产物（含 HSCU hook 别名注入结果）经实测逐字节一致（剔时间戳）；其余三个 profile 的 config.yaml 与 hook 零改动；前端与 `/api/v4` 契约不变。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-10

### Fixed

- 修复**非规范 OOXML 上传包（zip 条目名含反斜杠）使正向多 judge 全部解析失败**的问题（服务器任务 `53f2e670` 实测）。第三方 Office / 故障注入工具产出的 .docx/.xlsx，zip 中央目录里的条目名可能写成 `word\document.xml`（反斜杠），而 CPython 的 `zipfile` 只在 `os.sep != "/"` 时把它归一为 `/` —— 即**只有 Windows 容忍这类包，Linux 容器不归一**：三个 judge 读 `word/document.xml` 全部 KeyError，聚合 0 信号、报告被「优雅跳过」，任务最终却报出与真实原因无关的 `正向交付物缺失：['word_report', 'excel_report']`。现在正向适配层在进管线前对全部上传输入（HLR / EoICD 两张表 / 追溯表）复用反向同款组件（`v4/parsers/zip_entry_normalize`，同 BUG-20260923-001）检测并**就地归一化**（同名同目录替换——规范副本留在 `_normalized/` 子目录会改掉 runner 的配套文件扫描目录、漏配追溯表），已规范的包原样直通、重复调用幂等；同时执行层解析 runner 的聚合与跳过标记，**judge 全挂（0/N）或 0 信号时提前以真实原因失败**（写明「输入文件解析失败（非规范 OOXML 包、文件损坏）或模型服务不可用」），不再让用户看到误导性的「交付物缺失」。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-10-09

### Added

- **正向复核阶段（Step5 仲裁 + Step5.5 复查）新增进度输出（Issue #119 续）**：该阶段设计上串行静默执行（单次 LLM 15~25s、约 4 次/分钟），273 条需复核信号会长达七十余分钟零日志——真实任务（`20bb15b2`）即因此被误判为卡死而终止。裁决与复查现均按**每 20 条**输出一行进度（首行 `开始`、每 20 条一行、末行 `完成`），含 裁决/复查、跳过、失败 计数与已用时长、预计剩余（按已完成条数线性外推）；`total==0` 时零输出。新增的 `[仲裁进度]` / `[复查进度]` / `[重仲裁进度]` 行不匹配后端既有进度解析正则，进度契约不受影响。改动落在源目录 `正向待集成/multi_judge协同/multi_judge_arbitrator.py` 后原样复制到 `backend/forward/`（逐字节一致性守卫通过）。该改动需**重建后端镜像**才生效。

### Changed

- **正向追溯表上传由「两个固定槽（必须成对）」改为「单槽多文件」（Issue #119 续）**：正向页原先只提供两个固定追溯表槽位（设备→ICD / 设备→高层需求），且**必须成对**提交——只传一张返回 422。这只对应 AMS 的 3 层链路（2 张表），而 EPS 实为 4 层链路（HLR→ERD→SRD→EoICD），需要 **3 张**表（2×需求矩阵 + 1 张 EoICD 追溯表），用户根本无法上传。现在改为与反向 `traceability_files` 同款模式：单字段多文件 `trace_files`（0-N 张），几张、各是什么表（EoICD 追溯表 / 需求矩阵）由正向树按**表头关键字与需求编号规则自动识别**（说明/修订类 sheet 自动跳过），接口不做配对与张数约束。分析模式随之按下表自动判定：**未上传（0 张）→ `full` 全量分析；上传任意张（≥1，含 1 张）→ `trace` 追溯范围分析**（判定仍不接受请求侧的 `analysis_mode` 字段）。前端保留「全量分析 / 追溯范围分析」tab，trace tab 下追溯表区为**单区多选**（可分批追加、逐文件删除与预览），切回全量自动清空。任务参数快照与续跑同时兼容新旧两种键形——旧任务快照的 `device_icd_trace_file` / `system_device_trace_file` 两键仍可正常续跑。该改动需**重建后端镜像 / 覆盖前端产物**才生效。
- **下载的对外报告文件名追加生成时刻后缀**。此前所有任务下载的报告保存名固定同名（如 `EoICD与SWHLR多模型差异分析报告.docx`、`EoICD至HLR正向完整性分析报告.docx`），从多个任务收集、归档与交付报告时浏览器自动追加 `(1)`/`(2)`，无法区分所属任务与生成时间。现在 7 类下载产物（反向 5 类 + 正向 2 类）的**下载保存名**在原文件名基础上追加 `_YYYYMMDD_HHMM`（东八区，取自产物文件落盘时刻，非下载时刻——同一产物重复下载文件名稳定不变）。仅作用于下载响应中的保存文件名：磁盘产物名、产物存在性判定、前端展示、接口路径与响应体均不变；历史任务的下载同样自动生效，无需迁移。该改动需**重建后端镜像**才生效。
- **服务器交付包取消一键部署脚本（deploy.sh），改为手工部署与随包《更新说明》机制**：出于安全考量（不在服务器上执行随包脚本，执行过程需完全可控），交付包不再包含 `deploy.sh`（仓库内一并删除，可随时从 git 历史取回）。部署改为按 `部署说明.md` §5 的逐条手工命令执行（校验 sha256 → 导入镜像 → 目录与 `.env` → 内存上限 → 启动自检），每条步骤标注权限（root/`sudo` 或普通用户），并附命令速查与排障表；容器内存上限改由文档给出的三行命令计算（算法与原脚本一致：总内存 − max(10%, 300MB)，下限 512m）。新增随包《更新说明.md》：每次交付须写明本版相比上一版的部署层变化、需 root 的步骤与回滚方式；`build-image.sh` 出包时核对其顶部日期（不符则提醒、不阻断），并自动追加「与上一版交付包的机械对比」附录（镜像 sha256、编排文件、`.env` 模板、前端产物、部署说明的文件级差异）。服务器运行形态不变（单容器、8000 端口、`backend/output/` 数据目录、两个 `.env` 位置均不变）。

## [Unreleased] - 2026-10-08

### Changed

- **正向完整性分析替换为多 judge 一致性管线（Issue #119）**：完整性（EoICD→HLR 正向）分析不再走工程内旧正向管线（确定性身份索引 + 单模型 AI 三态复核），改为**原样集成**「正向待集成」代码树：阶段1 共享（EoICD 数据处理，只跑一次）→ N 个 judge 并行独立判定（真实模式 deepseek / minimax / qwen 三个；MOCK 模式为三个 mock judge；阶段2/3/4 由各 judge 子进程完成）→ 聚合 + Step5 仲裁 + Step5.5 peer-aware 复查（仲裁固定 deepseek）→ Word 报告 + Excel 明细。**对外契约不变**：`POST /api/v4/completeness-analysis`、`.../outputs/forward-xlsx`、`.../outputs/forward-docx` 三个接口与两个固定交付文件名（`EoICD至HLR正向完整性分析明细.xlsx` / `EoICD至HLR正向完整性分析报告.docx`）均未变；前端完整性页进度口径（`parse → multi_judge → review → report`）未变。**正反向严格分离**：正向实现为 `backend/forward/` 原样代码树（唯一事实源；每个任务把代码树复制到任务目录内运行——并发隔离，续跑复用），工程侧只新增 `backend/app/forward/` 适配层（编排与翻译，零业务算法，不 import 任何 `app.v4.*` 业务模块）；旧正向模块（`v4/matching/forward_*`、`v4/comparison/coverage_reviewer`、`v4/doc_generators/forward_*`、`v4/prompts/forward_review.md`、`v4/traceability/forward_scope.py`）全部删除。
- **完整性页新增「系统类型」下拉**（与反向页控制器下拉相互独立）：可选 自动识别 / ams / eps / fgmc / hscu；留空 = 按上传文件名自动识别，显式选择优先；未知取值返回 422。新增可调项 `FORWARD_JUDGE_TIMEOUT`（单 judge 软预算，默认 3600s）与 `FORWARD_TOTAL_TIMEOUT`（整轮墙钟安全网，默认不限）。
- **正向结果口径随新管线对齐**：6 张统计卡取自多 judge 判定分布——已落实→`covered_direct`、部分落实→`covered_aggregate`、未落实→`uncovered`，其余需人工判断项（含「不一致」桶）汇总为 `possible`；`ai_reviewed` 取复核覆盖的已复核条数；`hlr_count` 恒 0；`analysis_mode` 仅表示是否上传追溯表（`full`/`trace`）。正向续跑复用任务目录内的工作区（代码树与中间产物原样保留；其中 HLR 聚类 AI 映射按 map 元数据增量命中，阶段1 与各 judge 判定步骤仍重新执行，身份/属性匹配 AI 判定不复用）；任务成功收尾时清理 `<job_dir>/forward/runs/` 中间产物（全量任务实测约 574MB；失败/中断任务保留，供续跑与排查）。`forward_hlr_label` / `forward_review` 两类 LLM 缓存随旧正向删除，正向 `reuse` 恒为 0。

### Fixed

- 修复正向任务进度长时间停在「Step 1/4」的问题（E2E 实测）：进度标记行都是正向 runner 自身 `print` 的，而子进程 stdout 经管道被 Python 块缓冲，标记直到进程退出才一次性送达父进程（整轮 1220 行日志中标记命中数为 0，进度与日志都停在第一步）。执行层现向子进程注入 `PYTHONUNBUFFERED=1`（judge/阶段子进程继承同一 env），进度与任务日志实时可见。
- 正向进度新增「报告阶段起点」映射：`[汇总] 已写出` 之后进入最耗时的 Word 报告生成（逐行填表），此前无进度标记、UI 停在 Step 3/4；现在映射为 `report 4/4「Step 4/4: 生成报告」`。
- 修复 **HLR 需求表「少一行字段就整表不识别」**的问题。此前解析对缩略语表之后的候选表设了行数硬门槛（`requirement_table_min_rows`，AMS/HSCU=8、FGMC=12），而标准需求表恰好 8 行——文档中任一张需求表少一行字段（如缺「实现方法」）即被整表静默跳过（该表 0 条需求、无任何提示）；反之 7 个字段行 + 1 空行凑满 8 行却能识别，门槛判的是行数而非内容。现在取消行数门槛（保留「列数 ≥ 2」结构门槛），改由**语义判据**兜底：表内须命中 field_map 的「需求ID」行且值非空，否则不入库。**对现有真实文档零扰动**：17 份真实文档（AMS 13 份含故障注入与 SDI 系列、FGMC 3 份、HSCU 1 份，共 192 条需求）改前改后解析输出**逐字段全等**；合成 7 行表（缺「实现方法」）改前 0 条 → 改后正确识别；无「需求ID」行的 7 行小表仍被语义判据挡住（0 条）；完整 mock 反向管线回归通过。耗时与内存无可见变化（同 17 份文档基准：扫描表集合完全相同，差异全在测量噪声内）。`requirement_table_min_rows` 配置项随之下线（`profiles/base.py` 与 AMS/FGMC/HSCU/RPDU 四个 config.yaml）。该改动需**重建后端镜像**才生效。
- 修复 **HLR 上传「自动识别系统类型」对行数偏差过于苛刻**的问题（上一条的识别侧对偶：解析已不限行数，识别仍贴边）。AMS / HSCU / FGMC 的 `auto_detect` 此前用 `required_rows` **精确匹配**（=8 / =8 / =13，恰为标准需求表行数），而行数判定是**文档级「任意一表命中即通过」**——文档中只要还有一张标准行数表就整体通过，**全部需求表都偏离标准行数**（如模板整体缺「实现方法」行）时整体识别失败，网页上传报「无法识别 HLR 文件所属系统类型，请手动选择系统类型上传。」。现在三家改用 `min_rows`（AMS / HSCU = 5、FGMC = 10，即标准行数 −3，容纳缺 1~3 行字段；RPDU 本就在用 `min_rows`），`cell_patterns`（需求ID + FSF21 / FSF29 / FGMC 前缀）与列数判定仍是主判据。改后实测：合成 7 行 / 9 行单表文档由无法识别 → 正确识别为 AMS；5 行（下限含边界）→ AMS；4 行小表与无「需求ID」表仍被挡；16 份真实文档识别结果与改前逐一相同（无新增误识）；含 13 张全 7 行需求表的 `AMSC安全通道测试.docx` 由无法识别 → AMS。该改动为**纯配置**（3 个 config.yaml 各一行），需**重建后端镜像**才生效。

## [Unreleased] - 2026-09-29

### Fixed

- 修复 HLR Word 解析中**缩略语表可能串表**的问题（AMS / FGMC / HSCU）。此前只要 `glossary_table_index` 指向的表格 ≥3 列就按缩略语解析，而完整文档若在该位置放了其他表格（修订记录、变更表等），其数据行会被读成「缩写 / 英文全称 / 中文说明」垃圾条目、真正的缩略语表同时失效。现在 AMS / FGMC / HSCU 的 profile 声明 `glossary_header_keywords: ["缩略语", "缩写"]`，仅当该表**首行含关键字**时才按缩略语解析，否则缩略语为空列表（三家缩略语表头同为「缩略语 / 英文全称 / 中文全称」三列）。AMS 三份真实文档（16/16/7 条需求，缩略语各 2 条）、FGMC 真实缩略语表（14 条）与 HSCU（液压）真实文档（缩略语 0 条、需求 10 条）解析结果均不变；未声明关键字的其他系统走原逻辑、行为逐字不变。该改动需**重建后端镜像**才生效。
- 修复 HLR 解析时**需求单元格内嵌表格内容被静默丢弃**的问题。部分需求用嵌套表格描述内容（正文为「软件应按照A429通信协议按如下内容向控制通道发送L372/L376数据：」，表即「如下内容」—— 信号名称 / 数据位 / 值域三列，如 OFV_TRV手动驱动电路故障信号 bit10、本通道WAITS通道1温度测量值 bit16~bit28，以及座舱高度限制标志 bit10 起的 13 条位定义），而 python-docx 的 `cell.text` 只取单元格直接段落、不含嵌套表，导致需求正文只剩引导语，下游 AI 打标 / 匹配 / 裁判全部拿不到位级信息（job 92ce5d88 实证：14464/14470 的 `signal_keywords`/`bit_fields` 全空，而同风格用内联文本写的 14466 能正常提取）。现在若单元格含嵌套表，解析时按文档内顺序把表扁平化并入文本（单元格以 ` | ` 连接、行间换行）；**无嵌套表的单元格走原路径、输出逐字节不变**（6 份真实文档共 74 条需求回归全等）。该改动需**重建后端镜像**才生效。

## [Unreleased] - 2026-09-28

### Added

- **批量提交不再一拥而上：进程内任务队列（并发上限 `MAX_CONCURRENT_JOBS`，默认 2）**（「多输入批量并行」Step 2）。此前每个任务一登记就起自己的线程，提交 N 份输入就同时跑 N 份管线 —— 而单任务峰值内存本就有数百 MB（RPDU 这类大输入反向管线实测约 519MB，见 09-23 条），多份叠加会把 2 核 2GB 的服务器直接拖进 swap 抖动甚至被 OOM 击杀。现在任务不再各自起线程，而是统一进入**进程内队列**（新增 `backend/app/job_scheduler.py`：固定 `MAX_CONCURRENT_JOBS` 个常驻工作线程领取执行，未设置 / 非数字 / 小于 1 一律回落默认 2；新任务按入队先后 FIFO，**续跑任务插到队首** —— 它是用户「已经在做、被打断」的工作，不该排在刚提交的新任务后面从队尾重新等起；插队只作用于等待队列，不是抢占，执行槽位全忙时续跑同样要等某个任务结束），超出的输入在队列中等待 —— 排队中的任务 `status` 为 `pending`、`message` 写明「任务已排队，等待空闲执行槽位（并发上限 N）」。**终止**对排队任务**立即生效**（尚未绑定管线线程的任务直接落 `canceled`，不再等前面的任务跑完），被终止 / 放弃的排队任务在出队时**跳过执行**、原因写入该任务自己的日志；同一任务「排队中被终止 → 继续」时旧队列条目凭**票据**（`job.queue_token`）在出队时被识别丢弃，不会新旧两张票把同一任务跑两遍。**排队状态如实显示**：入队即落 `pending` + 排队提示，「继续」续跑的任务同样如此 —— 此前续跑会先把状态置成 `running`，排队等待时在任务列表里显示成「正在分析」；被工作线程真正领走的一刻才翻为 `running`（Step 1/N）。排队中的任务可以直接「放弃」（门槛统一为「没有任何线程在跑」），不必先终止再放弃。串行化不改变单任务内部行为：`MAX_CONCURRENT_JOBS=1` 时任务严格逐个执行，日志与产物与单独提交时一致；CLI 路径不经过队列，行为逐字不变。该改动需**重建后端镜像**才生效（Compose 已透传 `backend/.env` 的 `MAX_CONCURRENT_JOBS`，编排文件无需改动）。详见 `docs/development/development-log.md`。

### Fixed

- 修复**并行任务之间运行参数互相串台**的问题（「MOCK 开关是进程级状态」这一已知限制的深修，也是「多输入批量并行」的前置修复）。任务启动时原先把 MOCK 模式直接写进**进程环境变量** `USE_MOCK_LLM`（`os.environ`），而这是进程级共享状态：两个任务重叠运行时会互相覆盖，把只打算开 MOCK 的任务切去发起真实调用、或反之——09-22 轮曾以「验收须等前一次任务结束」的约束规避。现在改为**线程内绑定的运行上下文**（新增 `app/runtime_context.py`：`bind_runtime` / `restore_runtime`，模型工厂 `use_mock_llm()` 优先读上下文、未绑定回落进程 env），任务线程在入口绑定自己的参数快照；线程池任务在提交时经 `bind_thread_context` 把提交方的快照一并带入（池内工作线程不继承 thread-local）。CLI 与单测路径不绑定上下文、行为与改动前逐字不变，单任务使用方式不受影响。该改动需**重建后端镜像**才生效。详见 `docs/development/development-log.md`。

## [Unreleased] - 2026-09-27

### Added

- **历史结果页：结果留在服务器上，可随时下载，也可自行删除释放磁盘**。此前结果只存在服务器磁盘上、「结果」页只在**当前进程内存**里认任务 —— 容器重启（部署更新、被 OOM 拉起、手工 `restart`）之后，之前跑完的任务在页面上全部消失，产物文件明明还在 `backend/output/v4/<任务ID>/` 里却再也下不回来；磁盘只能由运维手工 `rm`，用户不知道删了会怎样、也不知道哪些能删。现在新增「历史结果」页（顶栏入口，与「未完成的任务」并列），走**磁盘口径**列出服务器上保留的全部分析结果：任务类型、状态（清单在就能读出「已完成 / 已中断 / 失败」，目录残破读不出清单则标「记录缺失」）、**上传的输入文件名**、占用空间、MOCK 标记，以及该任务**实际存在的**可下载产物（反向 5 项 / 正向 2 项），点开即下载。删除为**整目录硬删除**（真的释放磁盘，不是标记），页面上有二次确认并写明「连同上传的输入文件一并删除、不可恢复」；正在分析的任务不可勾选（后端同样拒绝，整批不删、不做半截事），删除后该任务的下载链接立即失效。相应的后端接口为 `GET /api/v4/history` 与 `POST /api/v4/history/delete`（需显式 `confirm`），详见 `docs/architecture/api.md` 第 14 节。

### Fixed

- 修复**进程重启后已完成任务无法再下载产物**的问题（上一条的另一半）。下载接口原先只按**内存**里的任务表判断任务类型，而重启后内存任务表是空的（`load_interrupted` 只载入未完成的），于是已知根因的产物文件被当成「不属于本类型任务」而 404 —— 服务器上表现为「文件还在、就是下不了」。现在下载接口定位任务类型按「**内存 → 磁盘 `job.json`**」回退，重启后照样能下；同时保留原有的类型校验收紧（拿反向接口去下正向产物仍然 404，不会串）。该改动需**重建后端镜像**才生效。

### Added

- **服务器交付包构建脚本与一键部署脚本**：新增 `scripts/build-image.sh`（构建方在本机执行：`npm run build` 生成前端产物 → 构建后端镜像 → `docker save` 导出归档并计算 sha256 → 组装交付目录并写 `BUILD_INFO`）与 `scripts/deploy.sh`（随交付包发出，服务器上一条命令完成「校验归档 → 复核 CPU 架构 → 导入镜像 → 启动 → 健康自检」）。交付包内新增 `BUILD_INFO` 记录镜像标签、架构、归档 sha256 与源码版本，`deploy.sh` 据此在架构不符（避免 `exec format error`）或文件损坏时立刻中止；本机 Compose 不认 `pull_policy` 时自动去掉该行重试。`部署说明.md` 相应重写：以一键部署为主路径，手工步骤等同于脚本行为，并补充「前端产物覆盖式更新无需换镜像」「改动类型与是否需换镜像」等对照表。仓库新增 `.gitattributes`（`*.sh eol=lf`），避免脚本以 CRLF 交付到 Linux 后报 `\r` 类错误。

### Fixed

- 修复第三方 Office（WPS 等）重存过的 .docx / .xlsx 在 Linux 上必然解析失败的问题。这类包的 zip 条目名可能是反斜杠（`word\document.xml`），而 CPython 的 `zipfile` 只在 Windows 上把它换成正斜杠 —— 于是同一份文件本机解析正常、容器与服务器报「文件无法解析」。解析入口现在会先按中央目录原始字节检查条目名，不规范时改写成一份规范副本（与原文件同名，落在原目录的 `_normalized/` 下）再解析，并打一行 `[fix]` 日志；规范文件零额外开销、行为逐字不变。此前各服务器「有的全失败、有的只失败个别文件」的差异由此解释：差别不在系统或镜像，而在文件是否经 WPS 重存过。详见 `docs/development/debug-log.md` BUG-20260923-001。
- 修复上传页「文件预览」对同一类文件显示「无法解析 Word 文件」的问题。预览是**浏览器端**用 mammoth / JSZip 直接解析所选文件，而这套库同样不做 zip 条目名的反斜杠归一化 —— 与上一条同根因，但**任何平台的浏览器都会失败**，且因为预览不经过后端，重建后端镜像对它无效。预览现在会先做一次字节级归一化（等长替换、不重新压缩，规范文件零开销直通），Word 与 Excel 两个分支各过一次；后者实测 SheetJS 本可容忍这类包，属预防性处理。该改动需**重建前端镜像**才生效。详见 `docs/development/debug-log.md` BUG-20260923-002。
- 修复选择「自动识别」系统类型时提交即报 `Internal Server Error`、**任务根本没创建**（因而无任务日志可看）的问题。系统类型自动识别在接口内同步读一次 HLR 文件，不属于后台管线，因而没享受到上一条的归一化、也没有兜底 —— 同一份 WPS 重存的文件在这里抛 `KeyError` 直接变成裸 500。归一化现在覆盖接口侧与追溯表侧（`traceability/trace_parser.py` 5 处、`forward_scope.py` 1 处）的 7 个「直接开上传文件」调用点，判定逻辑与解析结果格式不变。上一轮若手动指定了系统类型则可绕过（该分支不读文件）；该改动需**重建后端镜像**才生效。详见 `docs/development/debug-log.md` BUG-20260923-003。
- 修复上传请求失败后留下「幽灵任务」的问题。此前上传接口先创建任务、再保存上传文件与识别系统类型，后两步失败（文件过大 413、追溯表格式错 422、识别不出系统类型 500）时请求结束、管线线程从未启动，而记录已进任务表：没有线程所以「终止」无效，状态是 `pending` 所以不满足「放弃」的门槛，又没有 `job.json` 所以重启扫描也扫不到——用户只能看着列表里那条「等待开始」。现在改为「登记即承诺运行」：接口用 `JobManager.new_job()` 构造但不登记，`launch_*_pipeline` 在起线程前 `register()`；`abandon` 的门槛改为「没有任何线程在跑」（放行从未启动过的 `pending`，已进入启动窗口的 `pending` 仍须先终止），前端对这类记录也给出「放弃」。详见 `docs/development/debug-log.md` BUG-20260923-004。
- 界面图标由 emoji 改为内联 SVG（`lucide-react`，无新增依赖）。容器镜像里只有 9 种西文字体，emoji 在服务器上会渲染成方框——上传区、预览区、任务状态、结果下载卡与工具入口页共 8 个组件、64 处。保留 `→`、`★/☆`、`▾/▸` 这些由字体覆盖的符号，其余全部换成同名 SVG（如 📄→`FileText`、📊→`FileSpreadsheet`、📋→`ClipboardList`、📎→`Paperclip`、👁️→`Eye`、⏳→`Hourglass`、⚠️→`TriangleAlert`、⏹→`CircleStop`）。**前端改动用覆盖 `frontend/dist` 的方式更新即可，无需重建镜像。**
- 修复**点「终止」后要等第一步跑完才生效**的问题。取消是协作式的（`cancel` 只置标志，须由管线在检查点读取），而检查点原先只埋在**每个 Step 的开头**，Step 1 内部一个都没有 —— 第一步恰恰是「一次调用几十秒到几分钟」的长任务（十万行级 EoICD 表的解析，服务器上更慢），于是终止请求只能等两个大表全部解析完（反向管线还要再等条目化清单生成完）走到 Step 2 开头的检查点才被消费。现在 EoICD 解析器在**整表物化**与**逐行解析**两个循环里按行间隔（5000 行）检查、每张表开头再兜一次（多张小表时行间隔永远数不到）；两个管线的 Step 1 子步骤边界（解析发布方 → 解析订阅方 → 解析 HLR →〔反向〕生成条目化清单）也各补一个检查点。终止由「等整步跑完」变为**秒级响应**；未绑定任务（CLI / 单测）时检查静默 no-op，解析结果与判定逻辑逐字不变。**注意：「第一步慢」本身未变** —— 解析已是 openpyxl 的 `read_only + values_only` 快路径，不引入新依赖没有数量级优化空间，本次只让它随时可停。该改动需**重建后端镜像**才生效。详见 `docs/development/debug-log.md` BUG-20260923-006。
- 修复**大输入时内存峰值把服务器撑爆**的问题（服务器上表现为整机假死，或进程被内核 OOM 击杀）。反向与正向管线各有一处把 87.9MB 的 `eoicd_requirements.json` 整份物化在堆上：Step 1 落盘用 `model_dump_json` + `write_text`（122,674 条时先在堆上造 171MB 的 str，再编出 88MB 的 bytes），收尾又为了取两个整数把它整份反读（`derive_eoicd_hlr_counts`）。现在 Step 1 改为按 2000 行**分块流式写盘**（落盘那一步的内存增量由 +252MB 降到 +0MB，Step 1 峰值 621MB→391MB，且峰值不再随条数放大）；收尾那两个计数改由 `PipelineResult` 随管线回传（新增 `eoicd_count` / `hlr_count`，均带默认值、向后兼容），两个管线与两处 runner 收尾都不再反读。`derive_eoicd_hlr_counts` 保留给旧任务兜底，并把正向结果接口里对它的**无条件调用**改为惰性——原先每打开一次正向结果页就会整份读一遍那 87.9MB。反向管线全局峰值实测 630MB→519MB，落盘文件与原实现**逐字节一致**（对下游 `json.loads` 完全透明）。**注意：改后峰值仍高于服务器可用内存（519MB vs 476MB），升内存仍是主解**，本改动是必要的风险削减——在 RPDU 225,825 条的输入上尤其关键。该改动需**重建后端镜像**才生效。详见 `docs/development/debug-log.md` BUG-20260923-008。
- 修复**正向任务停在 Step 8、看起来「卡死」**的问题。python-docx 的 `row.cells` 并不是「取本行单元格」，它每次调用都用 `iter_tcs()` 把整张表的单元格网格重建一遍（含 vMerge / gridSpan 回溯），而逐行填表时每行要取 6 次 —— 整表因此退化为 O(行数²)：1618 行的正向报告在服务器上十余分钟不产出文件，看着像死锁，实际是平方级重算。现在改为直接读本行 `tr.tc_lst`（`docx_cells.row_cells`，逐行开销只与列数有关；遇横向合并则回落 python-docx 原路径），三个 Word 生成器的逐行填表共 11 处改用它。同名同数据的 800 行对照实测 **19.57s → 1.13s**（17.3×），且 `word/document.xml` 与旧实现**逐字节相同**（同 sha1），1618 行全量 2.73s。顺带给四个报告生成器（含 Excel）补齐协作式取消检查点（Word 每 200 行、Excel 每 5000 行）并打印行数 —— Step 8 现在既能秒级响应终止，也能从日志看出停在哪个报告、多少行。该改动需**重建后端镜像**才生效。详见 `docs/development/debug-log.md` BUG-20260923-009。
- 修复**大输入会把服务器整机拖进假死**的问题（部署层加固）：SSH 与页面全部无响应，连页面上的「终止」都点不动，只能从容器外面杀进程。根因是交付编排文件没给容器设内存上限——容器与宿主共享内存，超限时要么由宿主内核挑最大的进程杀掉（曾击杀 uvicorn），要么整机陷入 swap 抖动。现在后端容器设了内存上限（`mem_limit` 与 `memswap_limit` 取同值，即**该容器不许用 swap**：宁可干脆失败，也不要「慢慢假死」），取值由 `deploy.sh` 从宿主 `/proc/meminfo` 算出（总内存 − 10%，预留不低于 300 MB；上限下限 512 MB；读不到时兜底 640 MB）写入部署目录的根 `.env` 供 Compose 变量替换，启动后还会回读 `HostConfig.Memory` 确认真的落到 cgroup 上（Compose 版本偏低可能不认 `mem_limit`）。设上限后超限**只在容器内** OOM：宿主机始终可用，容器由 `restart` 策略自动拉起，那个任务变成「已中断」，用户在页面上点「放弃」即可。**这是部署层兜底，不替代升内存**：896 MB 的机器上 RPDU 这类 22.5 万条输入依然跑不完，只是不再拖死整机。`部署说明.md` 相应更新（§2 内存要求、§4 目录结构与两个 `.env` 的区别、§5.1 五件事、§6 手工部署步骤、§9 常见问题）。

## [Unreleased] - 2026-09-22

### Added

- **前端全局 MOCK 开关**：顶栏新增开关，开启时全站常驻警示条；提交任务时显式传递该开关，可在容器已配置 MOCK 的环境下双向切换（日志中来源标记为「前端参数」）。
- **任务日志面板**：执行过程中可实时查看后端日志（每 3 秒增量拉取）；进程重启后仍可查看重启前的日志（来自 `job.log` 尾部，最多 256KB / 2000 行）。
- **任务终止**：可在前端终止运行中的任务，任务在当前步骤或 Case 边界停止，已产出的文件保留。
- **失败信息按根因分类**：输入文件 / 文件格式 / 服务配置 / 网络 / 超时 / 限流 / 模型输出 / 全部不可用 / 磁盘 / 已取消 / 内部错误，并提供可执行建议与「一键复制诊断信息」。

### Changed

- **被终止的任务现在可以续跑 / 放弃**：`POST /jobs/{id}/resume` 与 `POST /jobs/{id}/abandon` 的状态门槛由 `interrupted` 放宽到 `interrupted` / `canceled`，前端「未完成的任务」列表把 `canceled` 一并展示并提供「继续 / 放弃」；被终止任务的错误页（「任务已终止」）底部同样给出「继续执行 / 放弃」（复用同一对接口，不再出现「重新尝试」——任务没有失败，文件和已完成判定都还在）。错误视图的收尾动作统一到一行：诊断卡片与日志面板之下是「继续执行 / 放弃」（或失败状态的「重新尝试」）＋弱化的「复制诊断信息」，后者不再埋在诊断卡片内部。续跑按原参数快照重跑、已完成的 LLM 判定照旧复用；续跑前复位取消标志（`Job.clear_cancel()`），否则同一进程内续跑会被上一次的取消事件在第一个检查点立刻再取消。容器重启后已终止的任务仍不载入（`canceled` 不在启动扫描范围），即**续跑只在本次进程存活期间可用**——与 `completed` / `failed` 同待遇。

### Fixed

- 修复前端把「后端任务失败」与「前端轮询超时」当作同一种错误展示、导致无法判断根因的问题；两者现在有明确不同的文案，任务失败原因改从 `GET /api/v4/jobs/{job_id}` 的 `error` 字段读取。
- MOCK 模式下 HLR 标注不再逐条等待 0.2s（16 条 HLR 共 15 次节流等待、末条不等待，实测 3.1s → 0.0s）。
- 终止任务不再等整批标注跑完：HLR 标注（反向 Step 2 / 正向 Step 4）的取消检查点由「每 20 条」改为**每条**。此前十几条的批次在整批之内只有开头 1 次检查，点终止后要等剩余条目全部标完才生效；现在一条标完即停（正在飞的那次模型调用仍会跑完并写入缓存）。
- 续跑不再重跑文件解析：反向与正向管线在**续跑**（`resumed=true`）且上轮解析产物仍在时，改把已落盘的 `eoicd_requirements.json` / `hlr_requirements.json` 交给管线（走管线已有的 `[skip] Using cached EoICD JSON / HLR JSON` 分支），Step 1 只剩《EoICD条目化清单.xlsx》的重新生成（交付物），预计由约 38s 降到约 11s 量级（按原日志拆分推算：EoICD 解析约 26s 被跳过，HLR 解析同被跳过）。首跑路径逐字不变——首跑时同名文件可能是上一轮残留，当成解析结果用会让新上传的输入文件完全不生效；两份产物缺一不可，避免把两次不同输入的产物拼在一起。该复用不计入 `reuse` 计数（那是文件解析、不是模型调用）。配套把 `_parse_eoicd` / `_parse_hlr` 的落盘改为「写 `.tmp` + 原子改名」：这两个文件一旦会被续跑直接当作解析结果加载，半截文件（容器在写盘窗口内被重启）的后果就从「白跑一次」升级为「该任务此后永远续跑失败、只能放弃重传」。

## [Unreleased] - 2026-09-21

### Fixed

- **HLR 正文重复 label 提及导致反向候选重复入列并挤占 top-K 窗口**：`extract_labels` 原按文本逐次产出标签（`L(\d+)` 为子串匹配，"LABEL270" 亦命中），正文提及 N 次即产出 N 条；`_match_path1_label` 按标签条目逐次追加候选，同一候选块重复入列（实测基线 job `37fb82f0`：`FSF21000101_HLR_4928` 正文 24 次 "LABEL270" → 20 条 `matched_profile_keys` 中 18 条重复、`top_k=20` 窗口被 `L270/L_ENG_BLEED_AREA_OVHT_A/B` 各 10 条占满，排序靠后的 `L270/Fire_AREA_OVHT_A/B` 两块被挤出；`a508e191`：同 HLR 同现象，`HLR_4852` 14 条 keys 中 12 条重复）。修复为**保序去重**（首见顺序、大小写不敏感）。实测：受影响 HLR 候选 key 由重复清单变为 4 条 distinct（37fb82f0）/ 2 条（a508e191），裁判 prompt 行数 809→201、809→125、300→60，`match_evidence.hlr_labels` 去重为 `['L270']`/`['L52']`，`match_type` 不变；未受影响 HLR 的匹配结果与裁判 prompt 逐字节相等；正向 A/B 除 `hlr_identity_index.json` 的 `labels` 展示字段（7→1 / 24→1）外全部产物逐字段相等、确定性/覆盖 stats 零差异。LLM 判定缓存为内容寻址，仅触发 case 自动失效重判（`CACHE_VERSION` 不变）；已跑过的任务需重跑才生效。1 文件 / +11 / -1 行。

## [Unreleased] - 2026-09-20

### Changed

- **反向判定输入下沉字段级 OneState/ZeroState（S2 挂载）**：裁判 user prompt 的「字内子信号明细」由 bit/位宽/类型三要素扩为内联字段状态定义（`- INSTANTANEOUS_TRIP: bit13, 1bit, BOOL（OneState=Trip / ZeroState=In）`），使「接通/断开状态」类断言可对「该 bit 的 1/0 各代表什么」做比对，不再依赖 LLM 从块级合并状态猜测归属。实现：`build_reverse_cases` 序列化块时，若块含子信号、至少一个字段有逐字段状态行、且所有有状态字段均存在于 sub_signals（无孤儿），则从块级 `merged_attributes` 剥离 OneState/ZeroState，并把逐字段状态以 `one_state`/`zero_state` 键挂载到子信号**副本**（不就地修改 `block.sub_signals`）；不满足触发条件时静默 no-op，与旧行为逐字节一致（实测基线 job 的 7 个 REV case：5 个裁判 prompt 逐字节相同；触发 case 行数变化恰等于被剥离的块级状态行数，REV-0005 87→83、REV-0006 849→809）。5.5 复查 prompt 只渲染固定键、不受影响；正向管线产物结构不变（前向 A/B：6 件产物结构一致，确定性/覆盖 stats 零差异）；LLM 判定缓存为内容寻址，仅触发 case 自动失效重判（`CACHE_VERSION` 不变）。3 文件 / +64 / -7 行。

### Fixed

- **EoICD 逐字段引用行被全局去重折叠，导致子信号位宽/类型串台**：`parse()` 末尾的全局去重键缺 `dp_ref_name`，使 P2.4 生成的逐字段引用行中同一 (属性, 值) 只保留行序第一个 DP 字段（如同一 RP 信号下 12 个 DP 字段均为 `DataFormatType=BOOL` / `ParameterSize=1` 时，仅 CB_CLOSED 存活，其余被折叠）。下游 `signal_profiler` 的 per_ref 表落空后回退借 `label_bit_dp` 同 label 槽位，产生错误证据（实测 AMS 任务：`SSPC_ON` 被判成 bit11、18bit、BNR，实际为 1bit、BOOL，直接污染相关 HLR 的 AI 裁判输入）。修复为**收窄补键**：仅当属性 ∈ {BitOffsetWithinDS, ParameterSize, DataFormatType} 时把 `dp_ref_name` 计入全局去重键，其余属性保持现状（避免条目化清单大量同描述重复行与 CodedSet 值拼接放大）。修复后全表 122674 → 134094 行（+11420，均为上述三类属性的引用行），183 个子信号的位宽/类型修正；`ird_id` 按位置顺延（既有机制，格式不变）。LLM 判定缓存为内容寻址，受影响 case 自动失效重判（`CACHE_VERSION` 不变）；已跑过的任务需重跑才生效。1 文件 / +7 / -0 行。

- **逐字段 OneState/ZeroState 引用行被全局去重折叠（子信号无状态可引用）**：承接上一条 V2 收窄补键，`_DP_REF_DEDUP_ATTRS` 增补 `OneState`/`ZeroState` —— 同一 word 内多个布尔字段常共用同一状态值（如 'Trip'/'In'），全局去重会把后出现字段的状态行吞并到首个同值字段（实测 `INSTANTANEOUS_TRIP` 等子信号无状态）。修复后全表 134094 → 137758 行（+3664，均为 RP 侧 OneState/ZeroState 逐字段引用行且全部通过 should_keep，无行丢失），条目化清单 xlsx 数据行同步 +3664；块键集合、block 级 attributes / sub_signals 与旧版零差异；`ird_id` 按位置顺延（既有机制）。LLM 判定缓存为内容寻址，受影响 case 自动失效重判；已跑过的任务需重跑才生效。

## [Unreleased] - 2026-09-18

### Fixed

- **反向判定 SDI 位序不稳定修复（位赋值推导确定性注入，Step 4 + Step 5.5）**：HLR「第9和10位分别设置为“1”和“0”」类断言此前依赖各家 LLM 自行完成「位号→权重→组装编码值→比对 ICD SDI CodedSet」算术链，同一输入复跑结论可翻转 —— 恢复运行实证（job `ab4691ce`，同输入 job `35f8fd93` 判对）：Step 4 两家按错误位序判 inconsistent、唯一正确的一家判对 → 2:1 触发复盘 → 复盘环节（`re_review.md` 系统提示词不含任何判定规则）把正确者翻转成 3:0 5★ 假阳性。修复为把该算术链在管线内**确定性算完并注入裁判 user prompt**（仿 `_append_bnr_sign_derivation` 先例），LLM 从「算」降级为「比」：新增 `hlr_classifier.extract_bit_value_assertions()` 提取位对+值对断言（按书写顺序配对、门控恰两位相邻且值∈{0,1}、带否定防护；`extract_bit_fields` 及其 4 个匹配关键调用方零改动），`semantic_judge._append_bit_assembly_derivation()` 按「ARINC 429 字内位号越大越高位」组装编码值、并按断言 span 引用 `word_protocol_fields` 的字段定义（`BitOffsetWithinDS`/`ParameterSize`/`CodedSet`，跨块去重；无 CodedSet 时只给数值推导），注入 `_build_reverse_user_prompt`（Step 4）与 `_build_re_review_user_prompt`（Step 5.5，经 `_make_re_review_prompt` 与缓存 key 预计算同源）。**未改任何 system prompt**（`reverse_judge.md`/`re_review.md` 均不动）：未触发 case 的裁判 prompt 逐字节不变、缓存 key 不变（已用 `git show HEAD:` 旧版模块经 importlib 对照断言），已有效果零扰动；触发 case 的 Step 4/5.5 缓存自然失效并重判。触发盲区（范围式「第N到M位」、英文 `bitN`、单 bit、非相邻位对）保守 no-op，行为与现状一致。修改文件：`backend/app/v4/matching/hlr_classifier.py`、`backend/app/v4/comparison/semantic_judge.py`、`backend/app/v4/comparison/re_review.py`。CLI 与 API 契约零变化。

- **反向判定 SDI 稳定性补丁：英文位号逐位赋值式纳入推导覆盖（上一条盲区收窄）**：环控实证 job（`825c1e8b`）中 HLR 以英文写 SDI 逐位赋值（`bit8=0，bit9=0` 逐通道四行），属上一条声明的触发盲区 → 推导未注入，Step 4 中一方 LLM 复现了与 FGMC 同类的两个错误（把位号按 1 基物理位换算成偏移、按书写顺序误判位序），靠 2:1 多数 + 复盘翻转才得正确终局。本轮把英文 `bitN` 逐位赋值式纳入 `extract_bit_value_assertions`（新增 `_EN_BIT_VALUE_SINGLE_RE`，与中文共用同一套门控/否定防护/相邻同句成组，词内 `bit` 前缀由 `(?<![A-Za-z])` 排除，混合语言不成组），断言新增 `convention` 字段区分位号基准——中文「第N位」为 1 基物理位（offset=N-1，行为不变），英文 `bitN` 与 ICD `BitOffsetWithinDS` 同基准（offset=N，与 `825c1e8b` 各模型终局的一致解读相同），使推导行能正确定位 ICD SDI 字段。配套：同一 span 的去重 CodedSet 多于一种时**省略「其取值定义」清单**、仅保留「对应 ICD 字段 X（offset, size）」定位（本 job 60 块异构且拼接存在分隔歧义；FGMC 同构场景输出逐字节不变）。未触发 case 的裁判 prompt 仍逐字节不变（与扩展前快照经 importlib 对照断言），触发 case 的 Step 4/5.5 缓存自然失效并重判。范围式（`bit17至bit28`）与单 bit/符号式（`SDI=1`）仍不注入（无「位对→编码值」组装算术）。修改文件：`backend/app/v4/matching/hlr_classifier.py`、`backend/app/v4/comparison/semantic_judge.py`；`re_review.py` 零改动。CLI 与 API 契约零变化。

- **反向判定位段基准不稳定修复：英文范围式（`bitN至bitM`）位段推导确定性注入（上一条声明的范围式盲区收窄）**：job `96da3513` 实证 —— HLR_478「bit17至bit28为有效数据位」与 ICD 字段逐位一致（`BitOffsetWithinDS=17 Bits`/`ParameterSize=12 Bits` ⇔ offset 17~28），三家却全票 inconsistent 5★ **假阳性**：现有全局提示句只教中文「第N位」的 -1 换算，各家把该规则过度泛化到英文 `bitN` 范围式上（同 job REV-0013 反向出错：有裁判把 ICD `offset=16` 强行 +1 成物理 17~29 虚构冲突），而提示内「HLR 位声明」块已给出正确折算 `bit17至bit28 → offset=17, size=12` 仍被三家无视。修复：新增 `hlr_classifier.extract_bit_range_assertions()` 提取英文范围式（`bitN至bitM`，分隔符兼容 至/到/~/～/-/—，大小写与空格不限，逆序归一 lo<hi，按 (lo,hi) 去重，退化同号 no-op；**不参与匹配**，`_BIT_RANGE_RE`/`extract_bit_fields` 及其 4 个匹配调用方零改动），`semantic_judge._append_bit_range_derivation()` 输出一行归一化推导（三连等式：英文 bitN 与 ICD `BitOffsetWithinDS` 同一基准 = 0 基 offset N = 物理第 N+1 位，并给出 offset lo~hi），注入 Step 4 与 Step 5.5（经 `_make_re_review_prompt` 与缓存 key 预计算同源）。**未改任何 system prompt**：非触发 case 的裁判 prompt 逐字节不变（`git show HEAD:` 旧版对照断言），本 job 14 例中 5 例命中（REV-0003/0004/0006/0007/0013）且差异集 == 提取器命中集、仅追加推导行；触发 case 的 Step 4/5.5 缓存自然失效并重判。中文范围式（「第N到M位」）与单 bit 仍保守 no-op。修改文件：`backend/app/v4/matching/hlr_classifier.py`、`backend/app/v4/comparison/semantic_judge.py`、`backend/app/v4/comparison/re_review.py`。CLI 与 API 契约零变化。

## [Unreleased] - 2026-09-16

### Added

- **正向（完整性）管线中断恢复复用（Step 4 标注 + Step 7 AI 三态复核按条复用）**：正向管线的 `resume` 不再把 LLM 调用整段重跑。Step 4（HLR AI 标注）复用反向 Step 2 的机制，正向以新 kind `forward_hlr_label` 写入同一 `output/llm_cache.jsonl`；Step 7（AI 三态复核）的**已完成的单条复核结果**按内容寻址写入（`kind=forward_review`，`temperature`/`max_tokens` 提为 `FORWARD_REVIEW_PARAMS` 常量并编入 key），未完成的才真正调用模型，失败结果（`error` 非空）绝不入缓存，避免一次网络抖动被固化。两个 kind 是 key 中的**管线维度**：正/反向的标注 prompt 在默认 profile 下逐字节相同（mock 靠 `forward_label_context` 区分），不区分就可能把另一条管线的结果当成命中。复用计数口径相应延伸：恢复运行的 `reuse` 现按**反向 Step 2/4/5/5.5/5.6 + 正向 Step 4/7** 累计，正向恢复的横幅与实时计数行（前端零改动）自然生效；日志沿用「只打命中、汇总仅在有命中时打印」口径。涉及 `llm_cache.py`（2 个 KIND 常量）、`matching/hlr_labeler.py`（`label_hlrs` 新增 `cache_kind` 参数，默认值与反向行为逐字节不变）、`comparison/coverage_reviewer.py`（可选 `cache`/`tracker`、prompt 预构建共用一条路径）、`pipeline.py`（`run_forward_pipeline` 内装配缓存与 tracker，反向管线零改动）。详见 `docs/architecture/api.md` 第 5 节与第 13.2 节。

## [Unreleased] - 2026-09-15

### Added

- **HLR AI 标注接入中断恢复缓存（Step 2 按条复用）**：中断发生在 Step 2（HLR 标注）时不再整批丢失——每条标注按内容寻址写入 `llm_cache.jsonl`（`kind=hlr_label`，key 含 profile 的 system prompt、需求正文与 requirement_id、调用参数），恢复运行只对未完成的 HLR 真正调用模型；整批完成后仍落盘 `hlr_labels.json` 并直接整体加载（该路径加载的 N 条同样按 `reused` 计入）。失败（重试耗尽）结果用空标签兜底但**不入缓存**，避免把一次失败固化为「已完成」。复用计数口径相应延伸：恢复运行的 `reuse` 现按 Step 2 + Step 4/5/5.5/5.6 累计。范围限反向（正确性）管线，正向（完整性）管线的标注行为与 `reuse` 恒为 0 的契约不变。详见 `docs/architecture/api.md` 第 5 节与第 13.2 节。
- **中断恢复可视化（恢复身份标记 + 运行中实时复用进度）**：恢复运行不再与首跑「长一个样」。任务模型新增 `resumed`（本次运行是否为恢复运行）与 `reuse`（实时复用/接续调用的模型调用次数）两个字段，随 `job.json` 持久化并经 `GET /api/v4/jobs/{id}` 暴露；`resume` 启动时置 `resumed=true` 并把计数从 0 重置（多次恢复不累加），管线内新增 `llm_cache.ReuseTracker` 累计 Step 4/5/5.5/5.6 的缓存命中与接续调用（每完成一个 case 即落盘，进程被杀计数不丢）。前端进度页据此显示恢复横幅「中断恢复执行 · 已完成的判定结果将直接复用，不重复调用模型」（完整性页为中性文案）与「已复用中断前结果 N 次 · 接续调用模型 M 次」实时计数行（沿用原有 10s 轮询节奏）。计数单位为**模型调用次数**：`reused` 为中断前已完成结果被直接复用、未发起请求的次数，`rerun` 为本次接续发起的调用次数；按步骤逐条累计、不去重（同一步骤 5.6 再次命中同一共识 key 会再计一次），与 `llm_cache.jsonl` 行数非同一口径，也与需求条数不同（一个需求对应多次调用）。tracker 仅在恢复运行构造，CLI 与首跑行为零变化。C 项（完成页汇总横幅）与正向管线缓存未做，正向恢复目前只显示横幅、`reuse` 恒为 0。

### Changed

- **反向管线 case 级断点续跑（V3）**：「继续」不再把多模型判定整段重跑，改为复用同一任务目录内**已完成的单条 LLM 判定结果**。失效判断采用内容寻址：`key = sha256(CACHE_VERSION, kind, provider, model, 调用参数, system_prompt, user_prompt)`，其中 prompt 即实际发给模型的完整载荷，因此 HLR 标签、匹配结果、候选块内容、提示词改字、profile 附加段等上游任何变化都会改变 key 自动失效（不做「改了 A 要作废 B」的依赖分析）。结果按完成顺序增量追加到 `output/v4/{job_id}/output/llm_cache.jsonl`（一行一条、立即 flush），中断最多丢「正在跑的那一个 case」。覆盖 Step 4（多模型判定）、Step 5（共识）、Step 5.5（1★/2★ 复查）三处 LLM 循环；仅缓存成功结果 —— 判定 `coverage_status == "error"`、超时占位、熔断 SKIPPED 一律不写，共识侧另用 `REVIEW_FAILURE_ANALYSIS` 哨兵识别 `_call_review_api` 重试耗尽后的「假成功」兜底对象，避免一次网络抖动被永久固化。新增 `backend/app/v4/llm_cache.py`；`pipeline.py` 装配缓存并新增 Step 4.5 drain 后的晚期判定幂等补写；`comparison/review_agent.py`、`comparison/re_review.py` 支持缓存查/写；三处 `llm.chat` 的 `temperature`/`max_tokens` 提为模块常量并编入 key，改参数即自动失效。`CACHE_VERSION` 为纪律型防线，需手工递增的场景（LLM client 内部 payload、`_extract_json` 解析修复逻辑、判定结果 schema）已写入模块 docstring。范围限反向管线、限同一任务目录，正向（完整性）管线仍整段重跑；CLI 二次运行到同一 `--output-dir` 同样复用（缓存路径取自输出目录）。详见 `docs/architecture/api.md` 第 13.2 节。

### Fixed

- **key 跨进程不可复现（隐患，会导致 Step 5/5.5/5.6 缓存永不命中）**：`_judge_with_degradation` 原先按 `concurrent.futures.wait()` 返回的 **set 迭代序**（`for f in done`）收集判定，该顺序与对象内存地址相关、跨进程会变。该顺序经 `case_judgments` 带进 `mr.judgments`，而下游共识/复查 prompt 正是按这个顺序拼「裁判 1/2/3」与「判断 B/C」，导致恢复运行后 prompt 与首次运行字节不同 → 下游缓存全部 miss。修复为**无条件**按 `providers` 固定顺序组装 `case_judgments`（首次运行与恢复运行走同一条路径；JSON 对象键序无语义，唯一可见变化是 prompt 内「裁判编号」的展示序）。
- **全部命中缓存时 `filter_healthy([])` 抛异常**：`degradation/context.py::filter_healthy` 在 healthy 为空时抛 `AllProvidersUnhealthyError`，若某 case 的 provider 全部命中缓存，空 miss 列表会把整步炸掉。修复为 miss 为空时短路不调用；非空时仍传全量 `providers` 再与实际调用集求交，保持与原有相同的熔断抛错语义。

## [Unreleased] - 2026-09-14

### Added

- **任务中断恢复（V1 重连 + V2 中断标记与重跑）**：因故或人为关闭程序后，可在工具入口页或各分析页的「未完成的任务」区选择**继续**（按原参数快照全量重跑，输入文件无需重新上传）或**放弃**；仍在运行的任务（如关闭浏览器后后端未退出）可直接重新挂上轮询查看进度。实现方式：任务元数据（含参数快照）随每步进度原子持久化到 `output/v4/{job_id}/job.json`，进程启动时扫描并把仍为 `pending`/`running` 的任务标记为 `interrupted`（保留原 `updated_at` 作为中断前最后进度时间）。新增 `GET /api/v4/jobs`、`POST /api/v4/jobs/{job_id}/resume`、`POST /api/v4/jobs/{job_id}/abandon` 三个接口与 `interrupted` / `abandoned` 两个任务状态；放弃仅标记状态，不删除任何文件。重跑时 Step 2（HLR 标注）命中 `hlr_labels.json` 缓存自动跳过，Step 4/5 会全部重新执行（该点已由下方 2026-09-15 的 V3 条目改进为 case 级复用）。CLI 直跑（无 `job_dir`）不写 manifest，行为不变。详见 `docs/architecture/api.md` 第 13 节。
- **前端「未完成的任务」区**：新增 `InterruptedTasks` 组件（工具入口页展示全部类型、分析页按 `task_type` 过滤），上传态与工具入口页均可操作；分析页支持 `?job=<id>` 直接挂载已有任务。

### Fixed

- **中断任务在二次重启后从列表消失**：启动扫描原先只载入 `pending`/`running` 的 manifest，导致用户未处理中断任务就再次关闭程序后，磁盘上已标记为 `interrupted` 的任务不再被载入内存，列表中永久消失。修复后扫描同样载入已为 `interrupted` 的 manifest（不重复写盘），反复重启不丢任务。

## [Unreleased] - 2026-09-11

### Fixed

- **Mock 模式恢复由 `.env` 控制（`USE_MOCK_LLM=1` 失效修复）**：HTTP 入口 `use_mock_llm` Form 字段原默认 `False` 且前端从不发送该字段，导致 runner 线程启动时把 `.env` 加载好的 `USE_MOCK_LLM=1` 强制覆盖为 `"0"`，反向/正向分析均不走 Mock（无 API Key 时任务直接 failed）。修复后字段改为 `Optional[bool] = Form(None)`：未显式提供时以 `.env` 为准（Mock 仅由 env 控制），显式传 true/false 仍可覆盖（curl 调试通道不变）。涉及 `coverage.py` / `completeness.py` / `runner.py`，新增回归测试 `backend/tests/test_api_mock_env_default.py`，`docs/architecture/api.md` 字段契约同步更新。

## [Unreleased] - 2026-09-09

### Added

- **Windows 单目录桌面打包（PyInstaller）**：新增 `packaging/` 目录（`ICDTool.spec` / `build.ps1` / `run.py` / `README.md`），支持把 FastAPI 后端 + React 前端打包成 Windows 单目录可执行程序 `dist/ICDTool/ICDTool.exe`。双击后启动后端（默认 `127.0.0.1:8000`）并自动打开浏览器；前端静态资源内嵌于 exe 同级 `static/`，同源访问 `/api/v4`，无需跨域、无需 Docker。为兼容打包态，`backend/app/v4/config.py` 新增 `_base_dir()` / `get_output_root()`（`sys.frozen` 时基目录 = exe 同级，输出写 exe 同级 `output/`），`backend/app/main.py` 在 `sys.frozen` 时挂载前端静态资源 + SPA fallback，4 个 API 模块（`outputs.py` / `coverage.py` / `jobs.py` / `completeness.py`）的 output 路径改用 `get_output_root()`。Docker / 开发环境（非 frozen）行为不变。详见 `docs/decisions/ADR-005-*.md`。

## [Unreleased] - 2026-09-10

### Fixed

- **反向匹配摘要类别显示名修正（`[A429隐式]` → `[总线信号(隐式)]`）**：`A429隐式` 对应的关键词桶实际覆盖 CAN/A825/A664/A429/AFDX/ARINC/总线等全部总线（见 `hlr_classifier._DEFAULT_BUS`），以 A429 专属名展示会对 CAN 接口 HLR 造成错误断言（实测 `FSF21000101_HLR_1237`，原文含"风扇CAN接口"，被展示为 `[A429隐式] 无匹配`）。修复方式为新增**纯显示层**映射 `_CATEGORY_DISPLAY` 与 `_display_category()`，仅在 `match_reverse()` 拼接 summary 字符串时替换类别名。`classify_hlr()` 返回值、`HLRCoverageResult.signal_category` 字段、`match_evidence["signal_category"]` 及正向 `_protocol_conflict()` / 反向 L965/L972 过滤逻辑零变动（该字段是跨模块契约，显示名与内部值刻意解耦）。1 文件 / +30 / -2 行（commit `9cedfed`）。

## [Unreleased] - 2026-09-08

### Changed

- **MiniMax / Qwen 模型升级**：`backend/.env.example` 与 `backend/app/v4/llm/factory.py` 的 `MINIMAX_MODEL` 由 `MiniMax-M2.7` 切换为 `MiniMax-M2.5`，`QWEN_MODEL` 由 `qwen3.7-flash` 切换为 `qwen3.6-35b-a3b`。`factory.py` 的 `os.getenv` fallback 默认值同步更新。DeepSeek 保持 `deepseek-v4-flash` 不变。`JUDGE_PROVIDERS` 不变（仍为 `deepseek,minimax,qwen`）。3 个 LLM client 实现未变，仅模型标识字符串切换。3 文件 / +6 / -4 行（commit `5dac3dc`）。

## [Unreleased] - 2026-09-03

### Added

- **RPDU refine 后处理模块（Issue RPDU 适配续）**：新增 `backend/app/v4/refine/` 子包（`__init__.py` / `block_filter.py` / `runner.py`），在 Step 3 反向匹配后、Step 4 多智能体裁判前，对 matched ICD Block 做「无关 block 过滤 + 精确补采 + 同义词补采」三步精化，仅 RPDU profile 启用。`block_filter.filter_matched_blocks()` 接收 `match_result` + `hlr_labels` + `block_index`，输出与 `reverse_matches.json` 同构的新 `ReverseMatchOutput`；`refine.runner.run_pipeline_refined_stage()` 串联「重建 block 索引 → 过滤+补采 → 覆盖写盘 → 用过滤后匹配重建 cases」全流程，返回 `(new_match_result, new_cases)` 供 Step 4-6 复用。`pipeline.run_reverse_pipeline()` 新增 `refine: bool = False` 参数；开启时 refine 阶段覆盖写盘 `reverse_matches.json`，关闭时跑原 Step 3 链路（字节一致）。其他 profile（AMS/FGMC/HSCU）行为字节不变。

- **FSECU profile 占位**：新增 `backend/app/v4/profiles/fsecu/` 子包（含 `__init__.py` / `hooks.py` / `config.yaml`，仅含 `id / display_name / version` 三项）作为前舱座椅电子控制单元的预留位；`coverage.py` 与 `cli.py` 的 profile 白名单加入 `"fsecu"`，但当前未挂任何业务逻辑。

- **RPDU 特定判定规则（reverse_judge.md）**：在 `prompts/reverse_judge.md` 新增「RPDU 特定判定规则」章节（位于 AMSC 通用协议特征章节之后），补充两条 RPDU 项目背景下的判定口径——「接收端不比较总线协议标注」（EoICD Publisher/Subscriber 表格中各总线协议 Sheet 仅描述发送端总线协议，接收端 HLR 不强制要求与发送端物理总线标注一致）、「缓存/发送周期约束」（HLR 周期 ≤ ICD `TransmissionIntervalMinimum`，否则判 inconsistent）。

- **`synonyms.yaml` 新增 Airspeed 别名组**：在 FCM 与 FCU 之间插入 `Airspeed` canonical_term 与 6 个 alias（空速 / 空速信号 / AIRSPEED / Airspeed / airspeed / Air_Speed / air_speed），与原同事代码的精化补采逻辑对齐。

- **RPDU 自动识别支持（Issue RPDU 适配续）**：`backend/app/api/v4/coverage.py::_detect_system_type` 拆出 `_load_hlr_tables(hlr_path)` helper 按扩展名分发 `.docx`（`python-docx`）与 `.xlsx`（`openpyxl`），归一化为 `list[list[list[str]]]`；`_match_auto_detect` 形参从 `(doc: Document, auto_detect: dict)` 改为新数据结构，并新增 `min_rows` 字段（≥N 语义，与原 `required_rows` 的 ==N 精确语义并存）。`backend/app/v4/profiles/rpdu/config.yaml` 末尾追加 `auto_detect` 段（`min_rows: 4` / `required_cols: 7` / col 0 row 2 `starts_with "FSF24"`），复用 AMS/FGMC/HSCU 同 schema；选用 RPDU controller number FSF24 前缀（Excel 行 3 第一行数据）而非「需求编号/模块名称」列头文本，与其他系统的 FSF21/FSF29/FGMC prefix 模式对齐。前端不传 `controller_profile` 时 RPDU xlsx 现在可自动识别。3 个 .docx profile + FSECU 行为字节不变；detector 基础设施下沉后未来任何 xlsx profile 只需写 `auto_detect` 段即可接入。

### Changed

- **FastAPI `no_refine` 形参透传**：`POST /api/v4/coverage-analysis` 新增 `no_refine: bool = Form(False)` 字段；`coverage.py` → `api/v4/runner.py::launch_v4_pipeline` → `run_v4_pipeline_thread` → `pipeline.run_reverse_pipeline` 形成完整透传链。CLI `reverse-analyze` 子命令新增 `--no-refine` 形参（默认 False）。`refine` 启用判定：`profile.profile_id == "rpdu" and not no_refine`。与 CLI `--no-refine` 配合做 A-B 对照。

- **profile 白名单扩展为 `{ams, fgmc, hscu, rpdu, fsecu}`**：`backend/app/api/v4/coverage.py` 与 `backend/app/v4/cli.py` 三处 `choices=["ams", "fgmc"]` → `["ams", "fgmc", "hscu", "rpdu", "fsecu"]`，错误信息动态列出支持列表。

## [Unreleased] - 2026-09-03

### Fixed

- **判定 error 高发修复（截断重试 timeout 死循环）**：大 case（多 ICD Block）判定响应频繁截断（finish_reason=length），翻倍 max_tokens 重试时单请求 timeout 仍固定 120s，16384 tokens 生成必然超时 → 整链重试 → 空响应/error，同一缺陷使 deepseek/minimax 在重 case 上轮番 error（c2cfdfc6 REV-0003、ed72ffc6 REV-0004/0005）。修复：三个 LLM client（`deepseek_client.py`/`minimax_client.py`/`qwen_client.py`）截断重试循环内单请求 timeout 随 max_tokens 同步 ×2（120→240s），warning 打印同步带 timeout。桩测验证：三家截断重试 timeout=[120, 240] 断言通过。
- **FGMC 反向判定标签/证据集对称性修复（含保送尝试与撤销）**：E2E（job `c2cfdfc6`）中镜像需求 005906（inconsistent）与 005907（covered）行为不对称，根因与处理：(1) 输入文档把通道写成 `FGMC_ CHB`（下划线后空格），AI labeler 因此漏标 devices/keywords——`hlr_labeler.py` 在送 LLM 前压缩 `_\s+`，标注输入与排版无关（保留生效）；(2) 曾尝试对 bit_field>0（位号精确/部分命中 ICD 位范围）的块免 top-K 截断补全 SDI 目标证据集——实测"所有 ARINC 429 标签"类 HLR 的候选含 127 个同质 SDI 块（同为 offset8/size2 + 同一 CodedSet），全量保送把 case 从 20 块撑到 131 块，prompt 膨胀使长输出 provider（deepseek，输出含大量推理 token）8192 起步即截断、翻倍仍难写完→error→连续失败触发熔断后全链 SKIPPED（单块小 case 019482 亦 error 即熔断所致），已撤销保送（2026-09-03）——归一化后两案打分同构，top-K 截断天然对称（复测 005906/005907 top-20 块顺序+集合完全一致），无需保送。005906 的 inconsistent 本身定性为 AI 位序解码偶发错位（通道↔SDI 一致性判断语义保留，不改判定提示词）；strap/config 块为合法数据块不予排除；通道 A/B 区分确认不需要匹配层专门机制。验证：无保送复跑 005906/005907 均回到 20 块且完全一致。
- **FGMC 反向判定待确认回归修复（ICD 数据驱动）**：FGMC 全流程回归（job `a6bb1b5b`）相对 golden 待确认 1→4（005906/005907/005915/019482），005916 由 covered 翻 inconsistent。根因：HLR"第N位"为物理 1 基、ICD BitOffsetWithinDS 为 0 基，各 provider 换算不一致导致误判。修复全部由 ICD 数据驱动、无协议规则注入：`hlr_classifier.py` 新增中文位号提取并统一换算 0 基（"第9和10位"→offset8/size2 等）；`reverse_matcher.py` SDI 协议块门控由"HLR 显式 SDI 词元"放宽为"位字段与 ICD 位范围重叠即放行"；`signal_profiler.py` word_protocol_fields 泛化为 LABEL/SDI/SSM/PARITY 全协议位锚点；`semantic_judge.py` 附 ICD 锚点基制说明、BNR 负量程符号位推导行（量程 -512 且 LsbRes/ParameterSize 在场时由算术强制"补码有符号、最高位为符号位"，仅条件触发）、HLR 位声明结构化呈现（物理→0 基逐条列出，防裁判换算错位）。验证：真实 LLM 探针 005916 三家全票 covered（此前 1:2 inconsistent）、005906 回 covered 多数、005907 covered、005910 covered；005915/019482 的 SSM 取值编码在 FGMC Publisher ICD 无定义（无 CodedSet），三家判定靠领域记忆互相矛盾，列为已知数据天花板（不注入协议知识，建议人工抽查）。

- **判定位对组装位序修正（reverse_judge.md 位号方向约定）**：FGMC 005906（FGMC_CHA→"所有标签"第9位="1"/第10位="0"）与 005907（CHB→"0"/"1"）被 multi_judge 多轮判 needs_review/inconsistent，判词称"编码'10'=值2=Channel B 与 CHA 矛盾"。实为各 provider 把 HLR 书写顺序当作位序：ARINC 429 字内位号越大越高位（第10位是第9位的高位），(9位,10位)=(1,0) 即字段值 1=Channel A、(0,1) 即值 2=Channel B，与 ICD CodedSet（`1=LEFT Channel or Channel A / 2=RIGHT Channel or Channel B`）自洽，两案均应 covered。该盲区与思考开关无关（deepseek disabled/enabled/effort-low 与 qwen 同错）。修复：`prompts/reverse_judge.md` 比对关注点补一句位号方向约定（第10位是第9位的高位、第31位是第30位的高位，不得按 HLR 书写顺序当作高位在前），不注入协议编码细节。E2E（job `94b8aa9b`）验证：005906/005907 均翻回多数 covered。
- **deepseek 思考模式定案（enabled + reasoning_effort=low）**：为压制 error 曾显式关闭 deepseek 思考（reasoning 计入 max_tokens，思考会吃光判定输出预算），error 确实消失但质量下降（用户观察"很多待确认"；单块探针 005916 因缺符号位等价推理从 covered 翻 inconsistent）。定案折中：`deepseek_client.py` 恢复 `"thinking": {"type": "enabled"}` 并加 `"reasoning_effort": "low"`——20-block case 实测 reasoning≈3068 tokens，8192 预算内 finish=stop，既保留关键推理又控制输出长度；截断重试 max_tokens/timeout ×2 机制继续兜底。E2E（job `94b8aa9b`）验证：0 error，deepseek 6 case 中 5 covered + 1 合规 needs_review（019482，ICD 无 SSM 定义）、0 inconsistent。

## [Unreleased] - 2026-09-02

### Changed

- **反向匹配：SDI 位独立成 Block + SSM 位定义随 case 附注**：HSCU 样例暴露两条证据缺口——(1) HLR 明确断言 SDI（"设置Label和SDI"）时，SDI 叶子（含 CodedSet，如 1=System1）被 build_blocks 按协议族整体跳过，裁判无 SDI 定义可看；(2) HLR 断言 SSM（"将 LBL_xxx_SSM 置为 SSM_DIS_NO"）时，SSM 位定义（bit29/2bit/A429_SSM_DIS）同样不可见。修改点：`config.py` PROTOCOL_DATAFORMATS 移除 A429SDI/A429_SSM_BNR（entry 层放行，SSM 附注补 dtype）；`signal_profiler.py` build_blocks 放行 SDI 族生成 Block、ICDBlock 新增 `word_protocol_fields` 承载同 label 的 SSM 位定义附注、CodedSet（profile 层）与 SDIExpected/CodedSet（block 层）改为多值合并（修复 first-wins 使裁判看不到 `2=System2` 等编码、误判 inconsistent/needs_review）；`reverse_matcher.py` 新增协议族词元门控（HLR 文本含"SDI"才允许 SDI 块候选）、显式提及按精确信号名命中给 signal_name 30 分、top-K 豁免（显式断言的协议块与 HLR 正文显式列名的信号块追加不替换）、sn-zero 过滤触发条件排除协议块、SDI 维度与 Gate 2 改为多值集合匹配、SDI 值级命中纳入方向矛盾 soft 救援条件（修复 labeler 关键词碎片化导致 sn<30 时 FCM1 word 被方向门误删的回归）；`reverse_case_builder.py` 序列化附注每 label 每 case 一次；`semantic_judge.py` 渲染附注为裁判上下文；`hooks.py` 目录表提取扩展 SDI号/SSM类型列（8 列表与 4 列表分别处理，单数字 SDI 写入别名 `SDI=n`，多值映射跳过），别名形如 `L206_AIR_SPEED_FCM1_R1（SDI=1，SSM类型=BNR）`；`prompts/reverse_judge.md` 内部逻辑判 covered 增加"相关性前提"（HLR 引用的信号与全部匹配 Block 均不相关时判 needs_review，仅共享通用后缀不视为相关）。E2E 结果：HSCU 10 条 HLR 全管线跑通，7 个进入裁判的 case 中 6 个 covered、1 个 needs_review（022996 匹配块完全不相关，符合新语义）；历史误判 023124/023194/022645/023389/023507 全部修复。
- **SPAR 备用位块匹配降级**：`reverse_matcher.py` 新增 `_filter_spar_when_data_matched`——同 label 已有 signal_name>0 的真实数据块命中时，SPAR（备用位）块从裁判上下文剔除（HLR 不会对备用位做断言，SPAR 命中纯属词名巧合）；HLR 只提词名、无数据块命中时保留 SPAR（它是词名上下文的唯一线索）。协议族块（SDI）不计入"数据命中"判定，避免"只提词名"场景下 SDI 块误触发过滤。验证：022587 从 21 块（含 SPAR 噪音）变为 33 块全数据块，三方 covered 5★（0.95）；023389 保留 19 SPAR+SDI，covered 2★。
- **删除「AMSC 通用协议特征 covered 判定说明」章节（reverse_judge.md）**：SDI 位独立成 Block 后，协议类 HLR（如 HLR_544"按通道位置写 SDI 位固定数据"）已能凭 SDI 块的位定义与 CodedSet 证据级验证。A/B 测试实证：移除该章节后 HLR_544 仍三方 covered、consensus 5★（0.95），与有章节时一致；AMS 样例中无奇偶校验类协议 HLR，删除对当前结果零影响。无块证据的协议断言（如未来文档出现"奇偶校验位设为奇校验"）将按判定规则 4(b) 落入 needs_review——比"协议标准保证 covered"更诚实；如需自动 covered 可后续将 PARITY 位同样块化。
- **判定初始 max_tokens 4096→8192**（`semantic_judge.py`）：FGMC 慢跑排查发现 deepseek 判定响应频繁截断、触发翻倍重试（截断→4096→8192→16384 从头重新生成，单次耗时成倍）。大 case（20 Block）下 4096 几乎必截断，初始提到 8192 后多数 case 一次生成完成，减少一轮"生成→截断→重来"。共识（review_agent）与复查（re_review）本就是 8192，不受影响。

## [Unreleased] - 2026-09-01

### Fixed

- **反向管道 needs_review 误判修正（判定语义对齐"只比对 HLR 明确写出的声明"）**：真实 HSCU 样例暴露两类误判——(1) HLR 仅描述软件内部数据路由/状态传递、引用信号 Label 但未断言接口属性（BNR 格式/位偏移/位宽/LSB/量程/周期/方向）时，三方裁判判 needs_review；(2) 一个 HLR 匹配到多个 ICD Block 而只写了其中一个时，被误判"需求缺失"其余 Block。修正后判定语义：HLR 未提及的属性与多 Block 中未提及的部分 Block 不在比对范围内，不构成不一致、也不构成 needs_review，判 covered；needs_review 仅限三种情形——HLR 明确断言了接口属性但所给 ICD 信息不足以验证、HLR 对所有匹配 Block 均未引用（Block 无法支持判定）、provider 分歧。修改点：`prompts/reverse_judge.md`（判定规则重写 + 新增「needs_review 禁用情形」章节 + 逐项比对多 Block 规则）、`comparison/semantic_judge.py`（"待确定"匹配的用户提示词注入精简为谨慎提醒）、`prompts/consensus.md`（inconsistent_attributes 排除"未提及"属性 + 2 处教学示例修正）、`comparison/report_generator.py`（待确认说明文案同步）。对外 API、数据契约、星级机制无变化。

### Fixed

- **OFVTRV 词条补齐（HLR `FSF21000101_HLR_547` 反向匹配遗漏修复）**：`backend/app/v4/synonyms.yaml` 在 IRD 与 Signal/field 段之间新增 `OFVTRV` canonical_term 与 3 个 alias（`OFV_TRV` / `OFV` / `TRV`），对应 AMSC 控制器「压力调节活门+反推装置」组合缩写。根因：`_tokenize_name` 只能按 `_` / `-` / CamelCase 边界切分，pure-lowercase 拼接的 `ofvtrv` 永远切不开，HLR device `OFVTRV` 与 ICD block `OFV_TRV_FAILED_CLOSED/OPEN` 零 token 重叠。修复后 HLR_547 在 L11 label scope 内 matched_profile_keys 从 5 个扩到 7 个（新增 `L11/OFV_TRV_FAILED_CLOSED` 与 `L11/OFV_TRV_FAILED_OPEN` 两个反推失效标志 + bit22/bit23 位对应 block），其余 15 条 AMSC HLR 字节不变；FGMC / HSCU job 用「strip OFVTRV 重跑」对照后，0 个 HLR 受 OFVTRV 词条影响（HSCU job f896a92b 中 HLR_022645 出现的 Airspeed 分数变化来自同日早些时候添加的 `Airspeed` 别名组，与本修复无关）。选词原则：`(canonical: OFVTRV, aliases: OFV_TRV, OFV, TRV)` —— alias 写成 `OFV_TRV` 而非 `OFVTRV` 自身可避免与 canonical 形成「identity self-mapping」噪声，同时让 HLR 写成 `OFV_TRV` 的拼法也能命中；保留 `OFV` / `TRV` 两个拆分 alias 是为兼容 HLR 写「OFV 失效」 / 「TRV 失效」之类的自然语言表述。

## [Unreleased] - 2026-09-03

### 修正

- A429 协议层提示移除 SDI 检测与人工审查提示语：`_is_a429_protocol_rule()` 不再因 SDI 触发协议层规则提示（SDI 在某些业务场景作为业务标识符，不应触发），提示文案末尾"建议人工审查 ARINC 429 协议合规性"删除（与"无匹配即最终结果"语义对齐）。范围严格限于原 commit `901c7f7` 触及的 `reverse_matcher.py` 与本地测试脚本，未触动 `FRAME_SIGNAL_KEYWORDS` / Rule 9 / 透传层。

## [Unreleased] - 2026-08-29

### Changed

- **共识报告 docx 列宽锁定（fixed layout + full_width 区分）**：`consensus_word_generator.py` 新增 `_set_table_layout_fixed(table, full_width=True)` helper，给 3 张表（判定分布 / 星级分布 / 分析明细）加 `<w:tblLayout w:type="fixed"/>` 并同步 `<w:tblGrid>` 到首行 tcW，让 cell.width 真正生效不再被 Word autofit 按内容撑开。判定 / 星级分布表调用时 `full_width=False`（tblW 保持 auto，按内容算总宽，不再被强制拉到 100% 页宽）；分析明细表调用时 `full_width=True` 默认（占满 100% 页宽保持原行为）。分析明细表 cm 值调整：列 2「SWHLR ID」5.25→4.61、列 4「ICD Block」4.5→5.1、列 5「不一致属性」2.0→2.11、列 6「分析摘要」10.5→9.93、列 8「星级」1.39→1.93，其余 3 列微调 ±0.02。判定规则、数据契约、对外 API、下载文件均无变化。

## [Unreleased] - 2026-08-28

### Changed

- **Step 5.5 re-review per-case 内并行**：re-review 阶段两层串行循环（先 case、后 provider）改为 per-case gather：每个 case 内部的 3 个 provider 调用一次性 submit 到 Step 4 共享的 `_get_drain_executor()` 线程池（通过 `_submit_with_gate()` 走信号量闸门），用 `concurrent.futures.wait` + `FIRST_COMPLETED` 在固定 `case_total_timeout` ceiling 内收集结果，单 case wall time 从 `sum(providers)` 降到 `max(providers)`。复用 Step 4 已有的 `_get_drain_executor` / `_get_inflight_sema` / `_submit_with_gate` / `make_error_judgment` / `classify_exception` 基础设施，**对外契约零变化**（`re_review_results.json` schema、`re_review_judgments()` 入参返回、`multi_judge_results.json` 落盘时机不变）；仅内部执行模型从串行改为并行。
- **AMSC 通用协议特征 covered 判定规则（reverse_judge.md）**：在 `prompts/reverse_judge.md` 的「审查方法」之后新增「AMSC 通用协议特征 covered 判定说明（空气管理系统控制器专用）」章节，给出 AMSC 项目背景下判定「协议级 covered」的 3 个同时满足条件（HLR 描述协议级实现 / 不引用 AMSC 具体信号名 / 符合协议标准要求）+ 3 个判定示例（SDI 位 → covered、奇偶校验 → covered、fan RPM 解算 → needs_review）。作用域暂设为全局（fgmc / hscu 等其他 profile 同样适用，但 AMSC 关键词不命中时无实际影响）。

### Fixed

- **minimax re-review JSON 解析失败**：`semantic_judge.py::_extract_json` 在 minimax 返回内容以 ```json fence 开头、但前面带 markdown 分析段时，无法从 fence 内提取 JSON，导致 `JSONDecodeError`，所有 minimax re-review 调用落入 `coverage_status="error"`。修复：增加 else 分支——text 不以 ``` 开头时，先在 text 内用正则 `r'```(?:json)?\s*\n?(\{.*?\})\s*\n?```'` 搜索 ```json fence 并提取其中的 `{...}`；找不到再退到找首个 `{`。think 块剥离、markdown fence 移除、JSON 截断修复逻辑均不变。

## [Unreleased] - 2026-08-27

### Changed

- **5 星评价体系重构（ADR-004 v3 fusion：两维度并行）**：修正 v2 把「EoICD-HLR 事实差异」与「provider 间字段级分歧」混为一谈的语义错误。v2 上线后真实样例暴露：Word 报告「判断」列显示「不一致」而「不一致属性」列大面积显示「—」，因为 3 个 provider 对同一 EoICD-HLR 差异往往共识识别，按 v2 规则不进 `field_disagreements`，渲染源为空。v3 fusion 恢复 `inconsistent_attributes`（语义回到 v0/v1：HLR 与 ICD 实际不符的 EoICD 属性，**不管 provider 是否一致都填**），结构为 `{attribute, detail, providers}`，作为 Word 报告「不一致属性」列的唯一数据源；`field_disagreements`（provider 间分歧，v2 设计）保留但降为辅助字段，**仅入 JSON、不再渲染**。`agreement_level` 明确按 v0 语义规则判定（看 analysis 语义，不只看字面 coverage_status）。5 档星档映射规则不变（`_map_star_rating(agreement, field_disagreements)`），复查触发条件 `{1, 2}` 不变。详见 ADR-004。

### Breaking Change

- **`ConsensusResult.inconsistent_attributes`**：**恢复**为 `list[InconsistentAttribute]`（`{attribute, detail, providers}`），语义 = EoICD-HLR 事实差异。
- **`ConsensusResult.field_disagreements`**：字段保留、结构不变，但不再作为 Word 报告渲染源。
- **`ConsensusResult.evidence_alignment`**：保持删除（v2 起）。
- **旧 baseline 兼容**：`backend/tests/e2e/common.py:_migrate_consensus_schema` 在拷贝 baseline 时自动补齐缺失的 `inconsistent_attributes` / `field_disagreements`（并把 v0/v1 的字符串形态转为 dict），无需重新生成 baseline。
- **`consensus.md` 移除 `single_source` / `no_consensus` 描述**：prompt 中不再出现这两个值，LLM 只能输出 `full` / `majority` / `split`。这两个值由后端降级脚本根据 provider 存活数自动写入（surviving=1 → `single_source`、surviving=0 → `no_consensus`）。修复 surviving=2 时 LLM 误判 `no_consensus` 穿透到最终结果的盲区。数据契约无变化，后端解析照旧。
- **`ConsensusResult.cited_fields: list[str]` 完全移除**：v2 引入的字段（列出所有被 provider analysis 引用的字段名）始终未被消费（不进入 Word 渲染、不被任何业务逻辑使用），仅作为调试占位字段。删除后 prompt 无需让 LLM 输出该数组，节省 token；`models.py` / `review_agent.py` / `consensus_word_generator.py` / e2e 注入逻辑同步清理。已存 baseline JSON 中的 `cited_fields` 字段会被 Pydantic 静默忽略（`extra="ignore"` 默认行为），不需迁移。
- **`final_coverage_status` 阈值扩展**：v2 设计 `2★ → 强制「待确认」` 会让 majority provider 已达成共识的判断被吞（少数意见仅关 key 字段却让整条 case 看起来"毫无信息"），改为 2★ 取 majority coverage_status。复盘链路：`review_agent.py:134` 阈值 `star >= 3` 放宽到 `star >= 2`；2★ case 从 Word 报告「待确认」组迁到 majority 的实际组（covered/inconsistent/needs_review），但 `field_disagreements` 仍记录少数 key 字段反对意见。复查触发条件 `{1, 2}` 不变（仍由 `star_rating` 驱动）。e2e 用例5断言同步调整。
- **5 星档位命名正式化（方案 Y：共识轴 + 异议子档）**：v3 fusion 上线后旧命名"完全无争议 / 一致有争议 / 多数一致 / 多数有争议"存在两处歧义——(1) 「一致有争议」自相矛盾，「争议」易与 HLR-ICD 实际差异混淆；(2) 1★ 子档「分歧 / 仅单一来源 / 无有效裁判」口语化。重构后命名锚定到「共识」轴，4 主档：「完全共识（5★）/ 完全共识·字段异议（4★）/ 多数共识（3★）/ 多数共识·关键异议（2★）」；1★ 三降级子类型独立正式化：「三方分歧（split）/ 仅单源（single_source）/ 全部失效（no_consensus）」；fallback 标签仍兜底为「降级」。三档颜色映射不变（5★ 绿 / 4★·3★ 黄 / 2★·1★ 红）。受影响文案：`consensus_word_generator.py` 的 `_map_consensus_label` / `star_levels` / `one_star_subs` / `suggestions` 4 处（共 7 个标签字面量）；`prompts/consensus.md` 的 4 行档位描述；`re_review.py` 2 处 docstring；`docs/project/workflow.md` 的 final_coverage_status 阈值描述同步对齐。判断逻辑（`_map_star_rating` / 阈值规则 / 复查触发）完全不变，仅 UI 文字调整。

## [Unreleased] - 2026-08-26

### Added

- **V4 正向完整性分析（EoICD → HLR 漏写检测）**：新增正向分析管线（解析 → 追溯范围 → 业务对象块 → 确定性 HLR 身份索引 → 候选召回 → 确定性覆盖判定 → AI 三态复核 → JSON/Excel/Word 报告），回答「EoICD 业务对象在 HLR 正文中是否漏写」，与既有反向分析（正确性比对）互补。正向分析复用确定性 HLR 身份索引（不依赖 AI 标注），AI 复核采用单模型（`FORWARD_REVIEW_PROVIDER`，默认 DeepSeek），无三模型裁判/共识。
- **正向 API 与下载分发**：新增 `POST /api/v4/completeness-analysis`（`analysis_mode` ∈ `full`/`trace`）、`GET /api/v4/jobs/{job_id}/forward-result`、`GET /api/v4/jobs/{job_id}/outputs/forward-xlsx`、`GET /api/v4/jobs/{job_id}/outputs/forward-docx`；`Job` 新增 `task_type` 字段（`reverse`/`forward`）区分两类任务。
- **EoICD 解析字段**：`EoICDRequirement` 新增 `layer_path_types`（层级路径类型，加性字段），供正向协议分类（A429/A825/模拟量/离散量/A664）使用，不影响反向解析计数。

## [Unreleased] - 2026-08-27

### Changed

- **正向判定统一规则（业务信号/字段颗粒度）**：正向覆盖判定固定为「EoICD 业务信号/字段是否在 HLR 中被描述」，不扩展到通道/设备副本/冗余来源/接口实例的逐一覆盖检查。A429 子对象身份仅在证据可靠时参与判定：SDI 仅当该 Label 存在 >1 个不同非 N/A SDI 值（`sdi_is_discriminator`）且双方显式带 SDI 时用作区分依据；bit 通过结构化关系（叶子自身 BitOffsetWithinDS，或 dp_ref 子字段名与叶名对应）推导，不依据 DataFormatType/ParameterSize 做「排除 BOOL / 优先 BNR」等类型推断，推导不可靠则不留 bit 证据。缺失候选统一收口：在场候选均被确定性规则证明为其他对象时，若存在追溯缺失候选（未出现在上传 HLR）判 `possible` 并记录缺失，无缺失候选才判 `uncovered`。确定性身份冲突（名称/Label/SDI/bit 充分时）不可被 AI 覆盖，语义无法确定性确认时仍进入 AI 复核。正向结果新增 `reason` 字段（缺失候选 / 通道条件审计信息）。反向管线和反向基线保持不变。

## [Unreleased] - 2026-08-26

### Fixed

- **RPDU per-HLR 追溯预过滤池（Issue #74 修复）**：新增 `ControllerProfile.prefilter_per_hlr: bool`（默认 `False`）和 `pipeline.match_reverse_per_hlr()`。RPDU profile 显式声明 `prefilter_per_hlr: true`，每个 traceable HLR 只在自己的 traced EoICD block 集合上跑 reverse match，避免其他 HLR 引入的 LRM / 状态类信号淹没 `Heater_Group_*_RPDU_ESW_CMD` 这类目标信号。修复前 HLR_052331 top-50 全是 LRM 状态信号，修复后 14 个 `Heater_Group_*` ESW_CMD 候选。AMS/FGMC/HSCU profile 不声明该字段自动回落到 `False`，仍走原有 union-pool 路径，行为字节一致。

- **FGMC 追溯表 HLR ID 字段映射冲突**：`profiles/fgmc/config.yaml` 的 `hlr_parser.field_map` 中 `id` 和 `code` 两个 std_field 同时声明了 header 文本 `需求编号`，被 `_build_field_map_index` 的反向 dict 索引机制覆盖（`code` 后注册赢），导致 docx row 1 的正式 HLR 编号（`FGMC_OFP_CSCI_HLR_005906`）落到 `code` 字段、docx row 0 的内部编号（`1781`）落到 `id` 字段。修复：`id` 首位加入 `需求编号`，`code` 列表移除 `需求编号`（保留 `RequirementCode` 作为 legacy alias）。

- **FGMC Table 1 sheet 选择冲突**：`需求与ICD追溯表_FGMC_裁剪.xlsx` 含 9 张 sheet，其中 `接口基线表_EoICD_old_待删除`（旧表，标记删除）和 `待填_需求接口追溯表`（当前使用）并存。原 `by_name_keywords` 列表把模糊关键词 `接口基线` 放在 `待填_需求接口追溯表` 之前，导致 `_select_sheet` 选到了已废弃 sheet，Table 1 只产出 2 个 ERD。修复：把 `待填_需求接口追溯表` 移至关键词列表首位，并删除过宽的 `接口基线` 模糊关键词。

## [Unreleased] - 2026-08-26

### Changed

- **V2 共识报告文案统一（零行为影响）**：`consensus_word_generator.py` 3 处文字层面对齐方案 B 命名风格——"星级分布"小节 4 档标签改为"完全无争议 / 一致有争议 / 多数一致 / 多数有争议"；"处置建议"列表清理 v1 `evidence_alignment` 残留（"evidence 强 / 一般 / 反对方 evidence 弱"），改用星级分布小节口径；明细表"共识"列 `full → 完全一致` 改为 `完全无争议`，与"星级分布"小节表头对齐。判定规则与数据契约均未变，仅 UI 文字调整。`re_review.py:247` docstring 同步从 v1 "多数一致但 evidence 弱"改为 v2 "多数一致但有 key 字段分歧"，保持与 ADR-004 v2 口径一致。

## [Unreleased] - 2026-08-24

### Changed

- **5 星评价体系重构（ADR-004 v2：字段不一致驱动）**：V4 反向管线 Step 5 Review Agent 由 v1 的 `evidence_alignment` 多维度方案重构为「字段类型驱动的单维度映射」。review LLM 改为扫描 3 provider 的 analysis 文本输出结构化字段级**裁判间分歧**列表 `field_disagreements: list[{field, category, providers, values, detail}]`（注意：仅追踪 provider 之间的判断分歧，EoICD-HLR 事实性差异由各 provider 自己的 analysis 承载），后端 `_map_star_rating(agreement, field_disagreements)` 按 agreement_level 分档 + 是否有 key 字段分歧映射到 5 档星评。映射规则：full+无字段不一致→5★、full+任意字段不一致→4★、majority+无 key 字段分歧→3★、majority+有 key 字段分歧→2★（触发复查）、split/single_source/no_consensus→1★。key 字段白名单（12 个）：Direction / DataFormatType / BitOffset / ParameterSize / OneState / ZeroState / Label / FuncRngMin / FuncRngMax / Units / Period / SDIExpected。vague 表达（无具体字段名）不影响降级。Prompt 增加 Step 0 明确区分「EoICD-HLR 事实性不一致」与「裁判间意见分歧」两类语义。e2e 用例5/6 同步重构注入策略。详见 ADR-004。

### Breaking Change

- **`ConsensusResult.evidence_alignment`**：**完全移除**（无软删除），保留 1 个版本。
- **`ConsensusResult.inconsistent_attributes`**：删除（合并到 `field_disagreements`，后者带 `category` 分类）。
- **`ConsensusResult.field_disagreements: list[FieldDisagreement]`**：新增字段（Pydantic Literal 类型 `category ∈ {key, non_key, vague}`）。
- **`ConsensusResult.cited_fields: list[str]`**：新增字段，列出所有被 provider 引用的字段名（vague 案例为空数组）。
- **e2e_baseline 需重新生成**：旧 v1 baseline（含 `evidence_alignment`）无法被 pydantic 解析；直接跑基线管线产出 v2 JSON 即可，无迁移脚本。

## [Unreleased] - 2026-08-23

### Added

- **5 星评价体系（ADR-004 v1，已被 v2 替代）**：V4 反向管线 Step 5 Review Agent 升级为 5 档星评（5★/4★/3★/2★/1★），新增 `evidence_alignment` 字段（strong/moderate/weak）由 review LLM 自评 evidence 强度，后端按 `(agreement_level, evidence_alignment)` 二维映射到 5 档星评，避免 LLM 直接选星的批次漂移。映射规则：full+strong→5★、full+moderate/weak→4★、majority+strong/moderate→3★、majority+weak→2★、split/single_source/no_consensus→1★。新增 e2e 用例5（`backend/tests/e2e/test_use_case_5_five_star_rating.py`）。**该版本在真实 LLM 跑 `故障注入1.0.docx` 暴露根本性问题（5 档分布失衡：仅 5★/3★ 触发），2026-08-24 由 v2 字段不一致方案替代**。

### Changed

- **Step 5.5 一星复查触发条件扩展**：`_resolve_low_confidence_case_ids` 触发条件从 `star_rating == 1` 扩展到 `star_rating ∈ {1, 2}`，peer-aware 复查给 2★（多数一致但 evidence 弱）一个升到 3★ 的机会。
- **共识报告星级分布表**：从「3 主行 + 3 子行」扩展为「4 主行（5★/4★/3★/2★）+ 3 子行（1★ 三降级子类型）」，`_star_str` 渲染 0-5 共 6 档（含无匹配 0 颗）。
- **`final_coverage_status` 阈值**：5★/4★/3★（star ≥ 3）取多数一致的 coverage_status；2★/1★ 强制「待确认」，防止 majority+weak 的低 evidence 共识被当成业务结论采纳。v2 阈值未变。

### Breaking Change

- **`ConsensusResult.star_rating`**：类型注解从 `1-3` 扩展到 `1-5`（数据契约变化）。
- **`star_distribution` summary 字段**：键从 `{1, 2, 3}` 扩展为 `{1, 2, 3, 4, 5}`，前端读取要兼容。
- **`ConsensusResult.evidence_alignment`**：新增字段（默认 ""），老 mock 数据缺失可视为 ""；review LLM 不再输出 `star_rating`，仅输出 `agreement_level` + `evidence_alignment`，由后端按映射规则算星。**该字段在 v2 中已完全移除**。
- 老 `consensus_results.json` 不存在跨版本兼容，老数据需重新跑管线。v2 提供迁移脚本回填关键字段。

## [Unreleased] - 2026-08-28

### Changed

- **Step 5.5 re-review per-case 内并行**：re-review 阶段两层串行循环（先 case、后 provider）改为 per-case gather：每个 case 内部的 3 个 provider 调用一次性 submit 到 Step 4 共享的 `_get_drain_executor()` 线程池（通过 `_submit_with_gate()` 走信号量闸门），用 `concurrent.futures.wait` + `FIRST_COMPLETED` 在固定 `case_total_timeout` ceiling 内收集结果，单 case wall time 从 `sum(providers)` 降到 `max(providers)`。复用 Step 4 已有的 `_get_drain_executor` / `_get_inflight_sema` / `_submit_with_gate` / `make_error_judgment` / `classify_exception` 基础设施，**对外契约零变化**（`re_review_results.json` schema、`re_review_judgments()` 入参返回、`multi_judge_results.json` 落盘时机不变）；仅内部执行模型从串行改为并行。

### Fixed

- **minimax re-review JSON 解析失败**：`semantic_judge.py::_extract_json` 在 minimax 返回内容以 ```json fence 开头、但前面带 markdown 分析段时，无法从 fence 内提取 JSON，导致 `JSONDecodeError`，所有 minimax re-review 调用落入 `coverage_status="error"`。修复：增加 else 分支——text 不以 ``` 开头时，先在 text 内用正则 `r'```(?:json)?\s*\n?(\{.*?\})\s*\n?```'` 搜索 ```json fence 并提取其中的 `{...}`；找不到再退到找首个 `{`。think 块剥离、markdown fence 移除、JSON 截断修复逻辑均不变。

## [Unreleased] - 2026-08-27

### Changed

- **5 星评价体系重构（ADR-004 v3 fusion：两维度并行）**：修正 v2 把「EoICD-HLR 事实差异」与「provider 间字段级分歧」混为一谈的语义错误。v2 上线后真实样例暴露：Word 报告「判断」列显示「不一致」而「不一致属性」列大面积显示「—」，因为 3 个 provider 对同一 EoICD-HLR 差异往往共识识别，按 v2 规则不进 `field_disagreements`，渲染源为空。v3 fusion 恢复 `inconsistent_attributes`（语义回到 v0/v1：HLR 与 ICD 实际不符的 EoICD 属性，**不管 provider 是否一致都填**），结构为 `{attribute, detail, providers}`，作为 Word 报告「不一致属性」列的唯一数据源；`field_disagreements`（provider 间分歧，v2 设计）保留但降为辅助字段，**仅入 JSON、不再渲染**。`agreement_level` 明确按 v0 语义规则判定（看 analysis 语义，不只看字面 coverage_status）。5 档星档映射规则不变（`_map_star_rating(agreement, field_disagreements)`），复查触发条件 `{1, 2}` 不变。详见 ADR-004。

### Breaking Change

- **`ConsensusResult.inconsistent_attributes`**：**恢复**为 `list[InconsistentAttribute]`（`{attribute, detail, providers}`），语义 = EoICD-HLR 事实差异。
- **`ConsensusResult.field_disagreements`**：字段保留、结构不变，但不再作为 Word 报告渲染源。
- **`ConsensusResult.evidence_alignment`**：保持删除（v2 起）。
- **旧 baseline 兼容**：`backend/tests/e2e/common.py:_migrate_consensus_schema` 在拷贝 baseline 时自动补齐缺失的 `inconsistent_attributes` / `field_disagreements`（并把 v0/v1 的字符串形态转为 dict），无需重新生成 baseline。
- **`consensus.md` 移除 `single_source` / `no_consensus` 描述**：prompt 中不再出现这两个值，LLM 只能输出 `full` / `majority` / `split`。这两个值由后端降级脚本根据 provider 存活数自动写入（surviving=1 → `single_source`、surviving=0 → `no_consensus`）。修复 surviving=2 时 LLM 误判 `no_consensus` 穿透到最终结果的盲区。数据契约无变化，后端解析照旧。
- **`ConsensusResult.cited_fields: list[str]` 完全移除**：v2 引入的字段（列出所有被 provider analysis 引用的字段名）始终未被消费（不进入 Word 渲染、不被任何业务逻辑使用），仅作为调试占位字段。删除后 prompt 无需让 LLM 输出该数组，节省 token；`models.py` / `review_agent.py` / `consensus_word_generator.py` / e2e 注入逻辑同步清理。已存 baseline JSON 中的 `cited_fields` 字段会被 Pydantic 静默忽略（`extra="ignore"` 默认行为），不需迁移。
- **`final_coverage_status` 阈值扩展**：v2 设计 `2★ → 强制「待确认」` 会让 majority provider 已达成共识的判断被吞（少数意见仅关 key 字段却让整条 case 看起来"毫无信息"），改为 2★ 取 majority coverage_status。复盘链路：`review_agent.py:134` 阈值 `star >= 3` 放宽到 `star >= 2`；2★ case 从 Word 报告「待确认」组迁到 majority 的实际组（covered/inconsistent/needs_review），但 `field_disagreements` 仍记录少数 key 字段反对意见。复查触发条件 `{1, 2}` 不变（仍由 `star_rating` 驱动）。e2e 用例5断言同步调整。
- **5 星档位命名正式化（方案 Y：共识轴 + 异议子档）**：v3 fusion 上线后旧命名"完全无争议 / 一致有争议 / 多数一致 / 多数有争议"存在两处歧义——(1) 「一致有争议」自相矛盾，「争议」易与 HLR-ICD 实际差异混淆；(2) 1★ 子档「分歧 / 仅单一来源 / 无有效裁判」口语化。重构后命名锚定到「共识」轴，4 主档：「完全共识（5★）/ 完全共识·字段异议（4★）/ 多数共识（3★）/ 多数共识·关键异议（2★）」；1★ 三降级子类型独立正式化：「三方分歧（split）/ 仅单源（single_source）/ 全部失效（no_consensus）」；fallback 标签仍兜底为「降级」。三档颜色映射不变（5★ 绿 / 4★·3★ 黄 / 2★·1★ 红）。受影响文案：`consensus_word_generator.py` 的 `_map_consensus_label` / `star_levels` / `one_star_subs` / `suggestions` 4 处（共 7 个标签字面量）；`prompts/consensus.md` 的 4 行档位描述；`re_review.py` 2 处 docstring；`docs/project/workflow.md` 的 final_coverage_status 阈值描述同步对齐。判断逻辑（`_map_star_rating` / 阈值规则 / 复查触发）完全不变，仅 UI 文字调整。

## [Unreleased] - 2026-08-26

### Changed

- **V2 共识报告文案统一（零行为影响）**：`consensus_word_generator.py` 3 处文字层面对齐方案 B 命名风格——"星级分布"小节 4 档标签改为"完全无争议 / 一致有争议 / 多数一致 / 多数有争议"；"处置建议"列表清理 v1 `evidence_alignment` 残留（"evidence 强 / 一般 / 反对方 evidence 弱"），改用星级分布小节口径；明细表"共识"列 `full → 完全一致` 改为 `完全无争议`，与"星级分布"小节表头对齐。判定规则与数据契约均未变，仅 UI 文字调整。`re_review.py:247` docstring 同步从 v1 "多数一致但 evidence 弱"改为 v2 "多数一致但有 key 字段分歧"，保持与 ADR-004 v2 口径一致。

## [Unreleased] - 2026-08-24

### Changed

- **5 星评价体系重构（ADR-004 v2：字段不一致驱动）**：V4 反向管线 Step 5 Review Agent 由 v1 的 `evidence_alignment` 多维度方案重构为「字段类型驱动的单维度映射」。review LLM 改为扫描 3 provider 的 analysis 文本输出结构化字段级**裁判间分歧**列表 `field_disagreements: list[{field, category, providers, values, detail}]`（注意：仅追踪 provider 之间的判断分歧，EoICD-HLR 事实性差异由各 provider 自己的 analysis 承载），后端 `_map_star_rating(agreement, field_disagreements)` 按 agreement_level 分档 + 是否有 key 字段分歧映射到 5 档星评。映射规则：full+无字段不一致→5★、full+任意字段不一致→4★、majority+无 key 字段分歧→3★、majority+有 key 字段分歧→2★（触发复查）、split/single_source/no_consensus→1★。key 字段白名单（12 个）：Direction / DataFormatType / BitOffset / ParameterSize / OneState / ZeroState / Label / FuncRngMin / FuncRngMax / Units / Period / SDIExpected。vague 表达（无具体字段名）不影响降级。Prompt 增加 Step 0 明确区分「EoICD-HLR 事实性不一致」与「裁判间意见分歧」两类语义。e2e 用例5/6 同步重构注入策略。详见 ADR-004。

### Breaking Change

- **`ConsensusResult.evidence_alignment`**：**完全移除**（无软删除），保留 1 个版本。
- **`ConsensusResult.inconsistent_attributes`**：删除（合并到 `field_disagreements`，后者带 `category` 分类）。
- **`ConsensusResult.field_disagreements: list[FieldDisagreement]`**：新增字段（Pydantic Literal 类型 `category ∈ {key, non_key, vague}`）。
- **`ConsensusResult.cited_fields: list[str]`**：新增字段，列出所有被 provider 引用的字段名（vague 案例为空数组）。
- **e2e_baseline 需重新生成**：旧 v1 baseline（含 `evidence_alignment`）无法被 pydantic 解析；直接跑基线管线产出 v2 JSON 即可，无迁移脚本。

## [Unreleased] - 2026-08-23

### Added

- **5 星评价体系（ADR-004 v1，已被 v2 替代）**：V4 反向管线 Step 5 Review Agent 升级为 5 档星评（5★/4★/3★/2★/1★），新增 `evidence_alignment` 字段（strong/moderate/weak）由 review LLM 自评 evidence 强度，后端按 `(agreement_level, evidence_alignment)` 二维映射到 5 档星评，避免 LLM 直接选星的批次漂移。映射规则：full+strong→5★、full+moderate/weak→4★、majority+strong/moderate→3★、majority+weak→2★、split/single_source/no_consensus→1★。新增 e2e 用例5（`backend/tests/e2e/test_use_case_5_five_star_rating.py`）。**该版本在真实 LLM 跑 `故障注入1.0.docx` 暴露根本性问题（5 档分布失衡：仅 5★/3★ 触发），2026-08-24 由 v2 字段不一致方案替代**。

### Changed

- **Step 5.5 一星复查触发条件扩展**：`_resolve_low_confidence_case_ids` 触发条件从 `star_rating == 1` 扩展到 `star_rating ∈ {1, 2}`，peer-aware 复查给 2★（多数一致但 evidence 弱）一个升到 3★ 的机会。
- **共识报告星级分布表**：从「3 主行 + 3 子行」扩展为「4 主行（5★/4★/3★/2★）+ 3 子行（1★ 三降级子类型）」，`_star_str` 渲染 0-5 共 6 档（含无匹配 0 颗）。
- **`final_coverage_status` 阈值**：5★/4★/3★（star ≥ 3）取多数一致的 coverage_status；2★/1★ 强制「待确认」，防止 majority+weak 的低 evidence 共识被当成业务结论采纳。v2 阈值未变。

### Breaking Change

- **`ConsensusResult.star_rating`**：类型注解从 `1-3` 扩展到 `1-5`（数据契约变化）。
- **`star_distribution` summary 字段**：键从 `{1, 2, 3}` 扩展为 `{1, 2, 3, 4, 5}`，前端读取要兼容。
- **`ConsensusResult.evidence_alignment`**：新增字段（默认 ""），老 mock 数据缺失可视为 ""；review LLM 不再输出 `star_rating`，仅输出 `agreement_level` + `evidence_alignment`，由后端按映射规则算星。**该字段在 v2 中已完全移除**。
- 老 `consensus_results.json` 不存在跨版本兼容，老数据需重新跑管线。v2 提供迁移脚本回填关键字段。

## [Unreleased] - 2026-08-20

### Removed

- 移除 V3 旧版代码与依赖：后端顶层 `crew/` / `merge/` / `scoring/` / `docx/` / `parsers/` / `llm/` / `prompts/` / `skills/` / `pipeline.py` / `models.py` 及 `api/v3/` 路由全部删除；`requirements.txt` 移除 `crewai` / `litellm`。详见 ADR-002。
- 移除 `Job.kind` 字段与 V3/V4 跨版本分派逻辑（ADR-002 D3）；`JobStatus` 枚举迁入 `job_manager.py`。
- 移除 V4 冗余代码：早期正向原型（`run_forward_pipeline`、`comparison/case_builder.py`、`matching/{candidate_matcher,text_matcher,unified_matcher}.py`、`prompts/forward_judge.md` 及配套正向模型/config 常量与 CLI 命令 `match`/`judge`/`report`/`analyze`）与旧单模型反向 CLI（`reverse-judge`/`reverse-report` 及 `judge_reverse_cases`/`generate_reverse_report`）。详见 ADR-003。

### Changed

- FastAPI 入口仅保留 `/api/v4` 命名空间；旧 `/api/health`、`/api/eoicd/analyze`、`/api/jobs/*` 全部移除（现返 404）。
- 前端移除 V3 上传 / 状态 / 结果组件与 `api/index.ts`、`types.ts` 中的 V3 符号；仅保留 V4 界面。
- 文档同步：`README.md`、`docs/architecture/*`、`docs/project/*`、`backend/.env.example` 移除 V3 表述；新增 ADR-002；ADR-001 标记 Partially Superseded。
- 新增 ADR-003（移除 V4 早期正向原型与旧单模型反向 CLI）；ADR-002 D4 标记由 ADR-003 取代；`docs/architecture/current-architecture.md` 同步更新 prompts 资产清单与 ADR 引用。

## [Unreleased] - 2026-08-21

### Added

- **drain 任务数上限**：新增 `DEGRADATION_DRAIN_MAX_TASKS`（默认 60）配置，超过上限的超时任务被 cancel（未执行的取消，已执行的结果丢弃），防止极端场景下 drain 任务无限堆积。
- **任务提交限流**：新增 `DEGRADATION_MAX_INFLIGHT`（默认 6）配置，信号量控制同时提交到线程池的任务数，超限任务在 submit 前阻塞等待，从源头限制并发。新增 e2e 用例3b（drain_max_tasks 上限验证）。

## [Unreleased] - 2026-08-19

### Added

- **case 级超时后台收尾（drain）**：Step 4 多智能体裁判改为线程池执行（concurrent.futures），超时的裁判任务不再取消丢弃，而是转入后台线程池继续执行；Step 4.5 在总预算（`DEGRADATION_DRAIN_BUDGET`，默认 300s）内统一收尾，迟到的有效结果替换 TIMEOUT 占位后进入共识，慢但有效的输出不再被舍掉。新增 `degradation.drained_late_count` 统计与 e2e 用例3（慢 provider 收尾验证）。

## [Unreleased] - 2026-08-25

### Added

- **RPDU 多控制器适配合并（Issue #74）**：新增 `rpdu` controller profile，支持远程功率分配单元的 Excel 格式 HLR 输入、header 自适应追溯解析、4 项反向匹配增强（中文后缀剥离、方向软约束带 conflict 标记、信号编号加分、`top_k=50`）。
- **profile 扩展维度**：V4 profile schema 新增三个 profile 维度的扩展点（HLR 解析驱动 `hlr_parser_driver.driver` / 追溯策略 `trace_strategy` / 匹配增强 `matcher`），所有新增字段全部默认关闭 → AMS/FGMC/HSCU 行为字节不变。
- **HLR 解析工厂**：新增 `create_hlr_parser(source_path, profile=)`，按扩展名分发到 `HLRWordParser`（.docx，默认）或 `HLRExcelParser`（.xlsx，RPDU）。
- **API HLR 扩展名校验**：`POST /api/v4/coverage-analysis` 的 HLR 文件扩展名校验改为基于 `parsers.registered_extensions()` 工厂白名单，支持 .docx 和 .xlsx；新增解析器只需在工厂注册，API 自动同步。

### Changed

- `backend/app/api/v4/coverage.py` 白名单加入 `"rpdu"`；错误消息改为动态列出支持列表。
- `backend/app/v4/pipeline.py`：`_parse_hlr` 改用 `create_hlr_parser` 工厂；Step 3 两条路径全部透传 `profile=` 给 `build_trace_index` 和 `match_reverse`。

## [Unreleased] - 2026-08-24

### Changed

- **HSCU HLR 预处理 hook 适配新文档结构**：`profiles/hscu/hooks.py` 表格解析从固定位置改为自动识别。`_identify_label_tables()` 按启发式（≥ 3 列 + ≥ 2 行 + 至少一行同时含 LBL cell 和 ≥ 2 位数字 octal cell）扫描所有 table，识别 HSCU 新文档中同时存在的 Table[0]（RDCU1 入站 11 行 × 8 列，含 `_R1` 后缀）和 Table[8]（HSCU 出站 12 行 × 4 列，无 `_R1`）两张 LBL 总览表，全部合并入 mapping。`_extract_row_mapping()` 改为行内扫描，定位 LBL cell 和 octal cell 时不再假设固定列偏移。
- **Hook 扩展支持 RDCU1 catalog col 5 多行信号名称**：8 列 RDCU1 catalog 的 col 5（信号名称列）每个 cell 多行，每行是一个独立 signal name 由同 octal 承载（如 `LBL_ABV1_RPDU_R1 → 51` 承载 `ABV1_CB_CLOSED_RPDU_R1`、`ABV1_LOAD_VOLT_AVAIL_RPDU_R1` 等 12 个信号）。新增 `_extract_signal_names()` 把这些裸 signal 名作为额外 mapping key，让 HSCU HLR 中以裸名形式引用 RDCU1 signal 的需求（023194、022645）也能命中 EoICD 块。
- **Hook 输出 octal 左填充 3 位**：ARINC-429 八进制是 3 位（000-377），EoICD block key 始终为 3 位形式。HSCU catalog 常省略前导 0（如 `74`、`51`），hook 生成 alias 时统一 `zfill(3)` 避免 Stage1 prefix filter (`L<label>/` vs `L<3位>`) 失配。同时 `_looks_like_octal_cell()` 把长度下限从 3 位降到 2 位以接受省略前导 0 的 octal，但仍拒绝单数字以避免与 SDI（`0/1/2/3`）混淆。
- **`pipeline._parse_hlr()` 临时暴露完整 source_file 给 hook**：`HLRWordParser.parse()` 把 `result.source_file` 存为 basename，hook 用 `Path(source_file).exists()` 在 backend cwd 下找不到文件导致 auto_parse 静默失败。`_parse_hlr()` 在调用 hook 前临时把 `result.source_file` 切到完整 `input_path`，hook 调用结束后恢复 basename — JSON 输出和 AMS/FGMC 行为一致仍保留 basename。

### Verified

- HSCU E2E（job `a54aab93`，真实 LLM）：`hlr_已匹配=4, hlr_待确定=2, hlr_无匹配=4`，6/10 HLR 拿到 EoICD block key。新文档中 023194（ABV1_LOAD_VOLT_AVAIL_RPDU_R1）从「无匹配」升级到「待确定」。
- AMS（job `082b4a48`）+ FGMC（job `ed36e75c`）回归：`hlr_requirements.json` 中 0 个 alias annotation（auto_parse 默认 False 不被触发），匹配数不变。

## [Unreleased] - 2026-08-21

### Added

- **Profile HLR 预处理 Hook 机制**：`ControllerProfile` 新增 `HLRPreprocessConfig` 配置段（`enabled` + `extra_mappings` + `auto_parse_hlr_table_0` + `apply_to_fields`）。`profiles/__init__.py` 新增 `apply_hlr_preprocess_hook()` 通用调用入口，通过 `importlib` 动态加载各 profile 的 `preprocess_hlr_requirements()` 函数。`pipeline._parse_hlr()` 在 HLR Word 解析后、写 JSON 前调用 hook，让改写后的内容对下游 AI 标注、分类、匹配可见。
- **HSCU LBL→L<octal> 别名追加 hook（`profiles/hscu/hooks.py`）**：HSCU HLR 文本使用符号化标签名（`LBL_DIS_00_SYS1`），而 EoICD PubSub 块以八进制编码（`L145_DIS_00_SYS1_T1A`）。Hook 通过 YAML `extra_mappings` 配置映射，按 per-token 范围追加 `（亦称：L<octal>_<NAME>）` 别名，让 AI 标注器在两种形式间识别，从而让反向匹配 Stage1 的 prefix filter 能命中 EoICD 块。规则：仅对实际出现且已映射的 LBL token 追加、自动剥离 `_SSM` 后缀、占位值跳过、幂等。
- **HSCU 当前映射 1 个（`LBL_DIS_00_SYS1` → `145`）**：job `39f938f5`（真实 LLM）HSCU E2E：matched_count `0 → 1`，unmatched `10 → 9`。补全 4 个映射后预期 ~6/10 matched。

### Changed

- 不修改 `reverse_matcher.py` / `hlr_classifier.py` / `hlr_labeler.py` / `trace_parser.py`。
- AMS / FGMC profile 不受影响：`hlr_preprocess.enabled` 默认为 `False`。

## [Unreleased] - 2026-08-12

### Changed

- **LLM Client 截断自适应重试下沉**：`finish_reason=length` 截断重试从业务层 (`_chat_with_truncation_retry`) 下沉到三个 LLM client（DeepSeek / MiniMax / Qwen）的 `chat()` 方法内部，截断时自动翻倍 `max_tokens` 重试（4096→8192→16384，上限 16384），覆盖所有 LLM 调用方（judge / review / labeler）。`ChatResponse.truncated` 字段随之移除。

## Unreleased

### Added

- 初始化工程目录和工程文档体系。
- 建立最小可运行前后端工程（React + TypeScript 前端，FastAPI 后端）。
- Docker Compose 本地启动方式。
- 前端文件上传页面和任务状态查询。
- 后端接收 EoICD Word、多个 Excel 附件和软件高层需求文件。
- 后端 job_id 创建与任务状态管理（内存）。
- 两个占位下载接口。
- pipeline.py 端到端流程骨架（mock 实现）。
- 预留 parsers、crew、prompts、skills、scoring、docx 等模块边界。

## [Unreleased] - 2026-06-12

### Added

- 端到端原型数据流：parsers/ → crew/生成候选 → crew/打分 → scoring/融合评分 → crew/差异比对 → docx/ 生成结构化文档。
- parsers/ 模块：结构化 EoICD 解析结果（UnifiedInputPackage），支持接口级条目。
- crew/ 模块三类智能体 stub：候选生成（固定两份）、候选打分（固定评分）、差异比对（固定5条差异项）。
- prompts/ 文本资产：generation_prompt.md、scoring_prompt.md、comparison_prompt.md。
- skills/ 文本资产：generation_skill.md、scoring_skill.md、comparison_skill.md。
- scoring/ 模块：融合 crew 评分（×0.6）和 Python 规则评分（×0.4），决策最佳候选。
- docx/ 模块：生成含结构化表格的 Word 文档（接口名称、信号名、数据类型等 ICD 场景字段）。
- pipeline.py 串联完整数据流，各 stub 模块数据在各阶段流转。

## [Unreleased] - 2026-06-16

### Added

- 引入 CrewAI 框架（crewai>=1.0），实现基于 chunk 的多智能体条目化生成、评分择优与对比流程。
- 新增 `backend/app/llm/` 模块：`factory.py`（env 驱动 + mock fallback）、`prompt_loader.py`（Python 端上下文拼接，不修改 prompts/skills 文本）、`mock_llm.py`（继承 `crewai.BaseLLM` 的结构化 mock LLM）。
- 新增 `backend/app/crew/{agents,tasks,crews}.py`：5 个 Agent 工厂、5 个 Task 工厂、3 个 Crew 工厂。
- 新增 `backend/app/merge/` 模块：跨 chunk 合并 + 按模型维度合并。
- `backend/app/models.py` 扩增 `EoICDChunk / ChunkCandidate / ChunkAgentScoreResult / ChunkPythonScoreResult / BestChunkResult / ModelRequirementResult / MergedRequirementResult / ComparisonReportResult / GenerationOutput / ScoringOutput / ComparisonOutput`。
- `parsers/` 升级为 `List[EoICDChunk]`（默认 1 个 chunk-001，但 pipeline 已按 `for chunk in eoicd_chunks` 编写）。
- `scoring/` 升级为 chunk 内 Python 硬规则评分（4 维 25×4=100）+ agent 评分 × 0.6 + python × 0.4 融合。
- `docx/` 输出 4 份 Word：MiniMax条目化需求 / DeepSeek条目化需求 / 最优条目化需求（额外落 EoICD条目化需求.docx） / EoICD与软件高层需求差异报告。
- 新增 2 个下载接口：`/api/jobs/{job_id}/outputs/minimax-requirements`、`/api/jobs/{job_id}/outputs/deepseek-requirements`。
- `requirements.txt` 新增 `crewai>=1.0`、`pydantic>=2.11,<3`。
- 新增 `backend/.env.example`（仅占位，不含真实 Key；`.env` 已被 `.gitignore` 忽略）。
- `docker-compose.yml` 新增 22 个模型相关环境变量占位 + `env_file` 引用 `.env`。
- 新增环境变量：`USE_MOCK_LLM`、`CREWAI_VERBOSE`、`MINIMAX_*`（11 项）、`DEEPSEEK_*`（11 项），全部走 env 读取，**不在代码中写死**任何 API Key、Base URL、Model Name 或运行参数。
- 前端 `api/index.ts` 扩展 `JobResultResponse.outputs` 字段；`getDownloadUrl` 支持 `minimax-requirements` / `deepseek-requirements`。
- 前端 `JobStatus.tsx` 增 2 个下载链接（MiniMax / DeepSeek），保留原 2 个链接，分组展示。

### Changed

- `crew/{candidate_generator,candidate_reviewer,difference_analyzer}.py` 改为调用真实 CrewAI Crew。
- `UnifiedInputPackage.eoicd` 替换为 `eoicd_chunks: List[EoICDChunk]`。
- `JobOutputs.outputs` 扩展 `minimax_docx` / `deepseek_docx` 字段。
- 旧 `/api/jobs/{job_id}/outputs/requirements` 接口语义重映射为"最优条目化需求"（物理文件 `EoICD条目化需求.docx` 保留）。
- `prompts/__init__.py` 和 `skills/__init__.py` 的加载器加 `lru_cache` 缓存。

### Fixed

- 由于 crewai 拉入的 starlette 1.3.1 与 fastapi 0.109.2 冲突，requirements 中显式指定 `starlette<0.37,>=0.36.3` 兼容范围（实际安装验证后记录为 0.36.3）。
- `docker-compose.yml` `env_file: ./backend/.env` 改为 `env_file: { path: ./backend/.env, required: false }`，让 `.env` 可选（详见 `debug-log.md` BUG-20260617-001）。
- `requirements.txt` `uvicorn[standard]==0.27.1` 改为 `uvicorn[standard]>=0.31.1,<0.37`，解决 crewai 间接依赖 mcp>=1.16 要求 uvicorn>=0.31.1 导致的 `ResolutionImpossible`（详见 `debug-log.md` BUG-20260617-002）。
- `docker-compose.yml` volume 路径从 `./backend/app/output:/app/output` 改为 `./backend/app/output:/app/app/output`，对齐 `main.py` 实际写入路径（详见 `debug-log.md` BUG-20260617-003）。

## [Unreleased] - 2026-06-22

### Added

- 引入真实 LLM 后端（Issue #16）：MiniMax M2.7 和 DeepSeek 通过统一的 `provider=openai` 路径接入 CrewAI，`USE_MOCK_LLM=0` 时调用真实 API。
- `backend/app/llm/factory.py` 新增两个 monkey-patch，解决 CrewAI 与 MiniMax/DeepSeek 的结构化输出兼容：
  - `_patch_crewai_completion_for_unsupported_models()`：MiniMax `<think>` 清洗 + `response_format=json_object` 替代不兼容的 `json_schema`。
  - `_patch_crewai_instructor_for_unsupported_models()`：TOOLS mode 下对 MiniMax 间歇性 tool_calls 缺失做 content → tool_call fallback。
- `_provider_creds` 字典 + `_litellm_with_fallback` 按模型名动态注入 API Key/Base URL，避免多模型共用 `OPENAI_API_KEY` 环境变量冲突。
- `get_minimax_llm()` / `get_deepseek_llm()` 新增 `overrides` 参数，Agent 工厂可按角色注入 timeout / max_tokens。
- 5 个 Agent 按职责设定 timeout/max_tokens：generation 300s/16384、scoring 120s/4096、comparison 180s/8192。

### Changed

- `DEEPSEEK_PROVIDER` 统一为 `openai`，与 MiniMax 走相同的 `LLM` → `InternalInstructor` → TOOLS mode 结构化输出路径。
- `docker-compose.yml` 移除 22 个模型相关环境变量内联声明，全部通过 `env_file: ./backend/.env` 注入，简化维护。
- `backend/Dockerfile` 新增 litellm 安装步骤。

### Fixed

- `generation_prompt.md` 修正："生成 2 份候选结果" → "生成 1 份"，wrapper `candidates` 数组 → 单个 `ChunkCandidate` 对象，与 Pydantic schema 对齐，避免 MiniMax 输出多 JSON 拼接导致解析失败。
- `_litellm_with_fallback` 和 `_handle_completion` 的 JSON 解析改用 `JSONDecoder.raw_decode()` 防御多 JSON 拼接场景。

## [Unreleased] - 2026-06-27

### Added

- **EoICD 真实文件输入支持**：新增 `eoicd_word_parser.py`（Word 文档解析）和 `eoicd_excel_parser.py`（PubSub Excel 表格解析），替代旧版 stub 解析器。
- **PubSub 嵌套数据预处理**：`parsers/__init__.py` 新增 `build_nested_sheets()`，将 PubSub Excel 的 Publisher/Subscriber 行数据转换为三层嵌套结构（Sheet → rows → hierarchy），供 LLM 端直接消费。
- **generation_skill.md 大幅扩展**：从 20 行 stub 扩展为 220+ 行完整生成规则，包含 8 条规则（层级信号名拼接、排除清单、属性中文名映射含英文原名、描述模板、单位自动追加、去重、空值跳过、叶节点属性参考），适配 PubSub 树状层级数据。
- **generation_prompt.md 重写**：明确 PubSub2IRD 处理路径（excel_data 优先），定义 IRD 格式 entry_id 和双模式字段规范（PubSub / 接口模式）。
- **scoring_skill.md 重写**：扩展 4 维评分细则（完整性/一致性/可追溯性/可读性），强制评分区分度和 `recommended_is_best` 唯一推荐。
- **scoring_prompt.md 重写**：移除 stub 描述，明确 chunk 级候选互评要求和横向对比规则，新增 scoring 输出关键提醒。
- **DeepSeek V4 Mode.MD_JSON 支持**：DeepSeek 路径切换为 `Mode.MD_JSON` + thinking 保留，`extract_json_from_codeblock()` 自动跳过 `<think>` 标签提取 JSON，恢复 scoring 等复杂推理任务质量。
- **generation_skill.md 规则 8·叶节点属性参考**：明确 DP/RP 叶节点常见属性列表，中间层级元数据（IDAL、XsdVersion、CANMessageProtocolType 等）不应生成需求条目，抑制模型输出非需求性属性。

### Changed

- DeepSeek 路径从 `Mode.TOOLS` + `thinking=disabled` 切换到 `Mode.MD_JSON` + thinking 保留。
- MiniMax TOOLS mode fallback：content → tool_call fallback 在 tool_calls 缺失时自动提取 JSON 包装。
- `_excel_to_chunk()` 聚合策略：所有 Excel Sheet → 单个 EoICDChunk（`excel-chunk-001`），`excel_data` 字段使用 `build_nested_sheets()` 的嵌套结构。
- `_build_real_llm()` 默认 `provider=openai`，MiniMax/DeepSeek 统一走 LLM → InternalInstructor 路径。
- LLM max_tokens 注入 instructor client，避免 instructor 使用内置默认 4096 截断长输出。

### Fixed

- **CrewAI 上下文污染修复**：所有 generation 和 scoring Task builder 设置 `context=None`，阻止 Process.sequential 自动将前序 Task 的 raw output 注入后续 Task 上下文，消除 MiniMax/DeepSeek scoring 输出完全一致的 bug。
- **多模型凭证冲突修复**：`_litellm_with_fallback` 按模型名动态匹配 `_provider_creds` 注入 api_key/api_base，避免多模型共用 `OPENAI_API_KEY`/`OPENAI_BASE_URL` 环境变量冲突。

### 2026-06-29 代码清理与数据流修复

#### Removed

- 删除 `_flatten_schema_defs()` 函数及调用点（MiniMax $defs 展平逻辑）。该函数基于错误的归因添加：空 tool_call arguments 实际是 DeepSeek TOOLS mode 的问题，已通过切换 MD_JSON 解决，与 MiniMax $defs 无关。
- 删除 MiniMax 分支中的死代码：`if "deepseek-v4" in mdl: thinking=disabled` — 该条件在 `is_minimax=True` 分支下永不为真，从未实际执行。

#### Fixed

- **Excel 数据流修复**：`EoICDChunk.excel_data` 类型从 `Optional[ParsedEoICDExcel]` 改为 `list[dict]`，直接存储 `build_nested_sheets()` 的嵌套结构；`tables` 字段回归只存 Word 内嵌表格。修复了 tasks.py 中 `excel_data=chunk.tables`（将 Word 表格误传为 Excel 数据）的 bug。
- **文档清理**：CHANGELOG、development-log、debug-log 中移除所有基于错误归因的 MiniMax $defs 展平/空 tool_call 相关描述。

## [Unreleased] - 2026-06-29

### Changed

- **前端 UI 完整重设计**：参照 icd_demo v1.0 视觉风格，统一蓝色主题（#0066cc），实现 3 步工作流步骤条（上传文件 → 智能处理 → 查看结果），卡片式布局，Header/Footer 完整框架。
- 文件上传页改为三区布局（EoICD Word / Excel 附件 / 软件高层需求），支持文件列表管理与移除。
- 新增 Word（mammoth）和 Excel（xlsx）客户端实时文件预览。
- 处理中页面新增 3 阶段进度同步：后端 pipeline 实时推送进度文字（解析输入 → 生成评分择优 → 检查需求一致性），前端轮询显示。
- 结果页新增最优条目化需求和差异分析报告双卡 DOCX 预览，保留全部 4 个输出文档下载入口。
- 新增全局 CSS 设计令牌系统（CSS Variables），响应式适配（900px 断点）。

### Added

- 前端新增依赖：`xlsx`（Excel 预览）、`mammoth`（Word 预览）。
- 前端新增组件：`FilePreview.tsx`、`ProcessingView.tsx`、`ResultView.tsx`。
- 前端新增 `index.css` 全局样式表、`types.ts` UI 类型定义。
- 后端 `pipeline.py` 新增 3 阶段 `job.update` 进度消息。

## [Unreleased] - 2026-07-01

### Added

- **真实 SRS Parser 实现**：`backend/app/parsers/software_req_parser.py` 从硬编码 stub 改为基于 python-docx 的真实解析。从"软件需求"章节下的 8 行 × 2 列需求表格中提取字段，按文档约定映射（对象类型 `需求 → requirement`、`注释 → comment`；实现方法 `手工编码 → manual_coding`、`基于模型 → model_based`），并跳过 Table[0] 缩略语表（3×3）。处理空单元格和 "NA"/"N/A" 标记，`requirement_id` 或 `requirement_text` 为空时跳过该条 + warn log。
- **`ParsedSoftwareRequirement` 数据模型扩展**：从 3 字段扩展为 8 字段，新增 `object_type`（"requirement" / "comment"）、`is_derived`（bool）、`rationale`、`verification_method`、`implementation_method`（"manual_coding" / "model_based"）、`source_file`。
- **差异比对输出结构升级**：`DifferenceEntry` 和 `DifferenceItem` 拆 `difference_id` 为两个关联 ID（`difference_requirement_id` 关联 SRS 端 `requirement_id`、`difference_eoicd_entry_id` 关联 EoICD 端 `entry_id`），并把 `requirement_text` 改名为 `eoicd_requirement_text` 以消除歧义。
- **结构化 description 格式**：每条差异的 `description` 字段约定为多属性对比的结构化文本，每行一条 `属性 <名>: SWHLR=<值> IRD=<值> <判定> - <分析>`，末尾追加 `整体判定 / 整体分析 / 整体建议` 三行。判定值 5 种：`一致` / `不一致` / `仅IRD定义` / `仅SWHLR描述` / `待确认`，由 `difference_type` 取值映射。
- **差异报告 docx 渲染升级**：汇总表从 4 列扩展为 5 列（差异编号 / 关联定位 / 差异类型 / 差异描述 / 建议处理方式），详情区新增"关联定位"block（分行列出 SRS ID 和 EoICD 条目 ID）。新增 `_render_description()` 函数按 `\n` 拆行渲染 description，并对"属性 XX:" / "整体XX:" 前缀加粗。
- **comparison_prompt.md 与 comparison_skill.md 同步更新**：清除原"stub"提示，明确两边均为真实解析后的结构化数据；新增 description 结构化格式章节与判定值映射表。

### Changed

- `crew/difference_analyzer.py` 字段搬运更新，对齐新 schema。
- `crew/tasks.py` `expected_output` 字段名同步（`requirement_text` → `eoicd_requirement_text`，新增两个关联 ID 字段名）。
- `llm/mock_llm.py` `_comparison_mock_data()` 5 条 mock diff 改写为新 schema 字段 + 结构化 description 文本（供 mock 模式演示）。

### Known Issues

- 真实 LLM 模式下 `deepseek_comparison` agent 在 description 结构化后输出变长，存在偶发 `max_tokens` 上限触发 `IncompleteOutputException` 的情况，导致任务失败。当前未修改 `agents.py` 的 `max_tokens=8192` 配置，建议后续根据实际输出长度评估调整，或在 prompt 中限制 description 行数上限。

## [Unreleased] - 2026-07-28：V4.0 后端工程化集成（Issue A 落地）

### Added

- **V4.0 后端工程化集成**：把 `_v4_backend_raw/backend/app/` 整体迁入 `backend/app/v4/`，新增 `/api/v4` FastAPI 路由命名空间，V3 与 V4 双版本共存。
- 新增 5 个 V4 FastAPI 端点（`/api/v4/*` 前缀）：
  - `POST /api/v4/coverage-analysis`：multipart 接收 `hlr_word_file` + `eoicd_publisher_file` / `eoicd_subscriber_file` + 可选 `traceability_files` + `use_mock_llm` / `judge_providers` / `enable_traceability_prefilter`，同步返回 V4JobId。
  - `GET /api/v4/jobs/{job_id}`：返回 `V4JobStatusResponse`（含 `stage` / `stage_index` / `case_index` / `mock_models`）。
  - `GET /api/v4/jobs/{job_id}/result`：返回 `V4JobResultResponse`（含 `summary` / `outputs` / `mock_models` / `errors`）。
  - `GET /api/v4/jobs/{job_id}/outputs/{eoicd-xlsx|consensus-docx|consistency/{model}}`：3 类对外下载。
  - `GET /api/v4/health`：V4 健康检查。
- 新增 V4 Pydantic schemas：`V4AnalyzeResponse` / `V4JobStatusResponse` / `V4JobOutputs` / `V4JobResultSummary` / `V4JobResultResponse`（位于 `backend/app/api/v4/schemas.py`），与 V3 响应 schema 互不污染。
- 新增 V4 runner 工具（`backend/app/api/v4/runner.py`）：`run_v4_pipeline_thread()` 后台线程包装，env 保存/恢复（修正 #2：进入线程前 `os.environ.get` 备份，退出时 `try/finally` 恢复），落盘后反读 `multi_judge_results.json` 派生 `mock_models`（D5 规则：`mock_models = [p for p in actual_providers if p in {"minimax","qwen"}]`）。
- 新增 ADR-001：`docs/decisions/ADR-001-V4后端接入策略.md`（D1-V4 作为后续主线；D2-V3 旧 API 暂留；D3-`/api/v4` 独立命名空间；D4-V4 业务逻辑保护；D5-mock_models 显式标识；D6-`consistency/{model}` 扩展点；D7-JSON 不暴露）。
- 新增追溯表预筛选能力（V4 `enable_traceability_prefilter=true`）：`backend/app/v4/traceability/trace_parser.py` 在主名匹配失败时 `glob(*.xlsx)` 排序兜底（解决 MSYS bash 中文文件名编码降级场景）。

### Changed

- **V4 路径布局（按 Issue A 决定）**：
  - V3 任务目录：`backend/output/v3/{job_id}/`（平铺，input + output 不分）。
  - V4 任务目录：`backend/output/v4/{job_id}/input/` + `backend/output/v4/{job_id}/output/`（分两层）。
  - 此前 V4 临时目录 `backend/app/output/` 已删除，所有输出迁到 `backend/output/` 根下。
- **V3 与 V4 共享 JobManager**：`backend/app/job_manager.py` 给 `Job` 加 `kind: Literal["v3","v4"]` 字段（默认 "v3"），V4 路由显式传 `kind="v4"`；V3/V4 路由跨版本查询返回 404 + 友好提示。
- **V3 旧 V3 router（机械拆分）**：原 `backend/app/main.py` 拆分到 `backend/app/api/v3/router.py`（173 行），其中 `/api/jobs/{job_id}` 与 `/api/jobs/{job_id}/result` 加 `job.kind != "v3"` 跨版本 404 检查；其他路由 URL、字段、后台线程逻辑、文件保存、下载 helper 全部保持原状。`backend/app/main.py` 改为 33 行的 thin shell（CORS + V3 router 装载，预留 V4 router 装载位）。
- **V4 router 路径表达式统一 4 层**：`coverage.py:job_dir` / `outputs.py:root` / `jobs.py:base_outputs_dir` 都从 `parent.parent.parent` 升级为 `parent.parent.parent.parent`，与 V3 共享 `backend/output/` 根目录对齐。
- **V4 路由层 V4 路径计算都用 4 层**（不再走 3 层）；3 处都用 `Path(__file__).resolve().parent.parent.parent.parent / 'output' / 'v4' / {job_id} [/output]` 模式。
- **`backend/.env.example` 收尾**：删去之前为 V4 加的 `_V4` 后缀占位段（`DEEPSEEK_API_KEY_V4` / `DEEPSEEK_BASE_URL_V4` 等），恢复 39 行 V3-only 模板。V4 直接读 `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `JUDGE_PROVIDERS` / `USE_MOCK_LLM`。
- **`backend/requirements.txt` 增 3 项 V4 依赖**：`python-dotenv>=1.0.0`、`requests>=2.31.0`、`pyyaml>=6.0`。
- **`docker-compose.yml` volume 路径调整**：`. / backend/app/output:/app/app/output` → `./backend/output:/app/output`，与 V3/V4 共享根目录。
- **`backend/app/v4/config.py` 环境加载路径**：`_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"`（原 `_v4_backend_raw/backend/.env`）改为 `parent.parent.parent / ".env"`（`backend/.env`）。

### Fixed

- **V4 DeepSeek URL 双 `/v1` 拼写 bug**：`backend/app/v4/llm/deepseek_client.py:34` 和 `backend/app/v4/matching/hlr_labeler.py:51` 各自拼 `f"{base_url.rstrip('/')}/v1/chat/completions"`，与 `.env` 里 `DEEPSEEK_BASE_URL=https://api.deepseek.com/v1`（带 `/v1` 后缀）叠加成 `/v1/v1/chat/completions`，DeepSeek 报 404。修复：两处都加 `if base.endswith('/v1'): base = base[:-3]` 幂等保护。
- **V4 trace_parser 硬编码中文文件名 brittleness**：`backend/app/v4/traceability/trace_parser.py:115,170` 直接 `trace_dir / "单模块需求矩阵分析（设备2软件高层）-裁剪.xlsx"` 等中文字符串，与 `enable_traceability_prefilter=true` 路径上 MSYS bash 编码降级冲突。修复：抽 `_discover_trace_files(trace_dir)` 工具函数，**先按主名精确匹配 → 失败则 `trace_dir.glob("*.xlsx")` 排序兜底**，并保证 Table 1 / Table 2 不会命中同一文件。
- **V4 outputs.py / coverage.py path 4 层 Bug（Issue A 期间发现）**：`parent.parent.parent.parent`（4 层）导致容器内落点 `/app/output/v4/...` 落到了 volume mount 之外。修到 3 层（`parent.parent.parent`），与 V3 router 一致。
- **V4 `parent.parent.parent.parent` / `parent.parent.parent` 4 vs 3 层 Bug（Issue A 期间发现）**：`jobs.py:70` 和 `outputs.py:32` 仍在 3 层，与 coverage.py 写盘 4 层错位，导致 `/result.outputs` 全部 false / 5 类下载 404。修到 4 层，对齐 coverage.py。
- **V4 `hlr_labeler` 直接 `requests.post`**：原 `_call_label_api` 独立拼 URL / Authorization 头 / retry 循环，不走 `get_llm()` factory，与 `comparison/*.py` 的 3 处调用方式分裂。修复：`_call_label_api` 改用 `get_llm("deepseek").chat(messages=..., max_retries=0)`，外层 retry 仅兜 JSON 解析错误；`label_hlrs` 去掉 `api_key/base_url/model` 参数，全部由 factory 从 env 读。V4 内部 `import requests` 从 2 处（deepseek_client.py + hlr_labeler.py）收敛为 1 处（deepseek_client.py 抽象层）。

### Notes

- 本次 Issue A 是 V4 后端工程化集成的"包装层"工作，V4 业务逻辑零修改（除 bug 1 / bug 2 两处修复外）。Issue A 期间两次对 V4 内部模块（deepseek_client.py、hlr_labeler.py、trace_parser.py）的修改按用户授权"特权"实施，未建立 ADR-002。
- 本期 V4 仅暴露 3 类对外下载（`eoicd-xlsx` / `consensus-docx` / `consistency/{model}`）；4 类内部 JSON（`multi_judge_results.json` / `consensus_results.json` / `reverse_matches.json` / `reverse_report.json` 等）按 D7 不暴露给 API。
- `/api/v4/jobs/{id}/result.outputs.eoicd_xlsx` 等 5 个布尔字段在 V4 落盘成功后均为 true，由 `runner.derive_outputs()` 反读盘与 SSoT 一致。
- V4 业务内部 import `requests` 仅 1 处（`backend/app/v4/llm/deepseek_client.py`）；其余 4 处 LLM 调用（`comparison/{semantic_judge,multi_judge,review_agent}.py` + `matching/hlr_labeler.py`）均走 `get_llm("deepseek").chat()` 工厂。

## [Unreleased] - 2026-07-31：V4 追溯表兜底机制与共识报告增强

### Added

- **追溯索引协议开销字段过滤**：`trace_parser.py` 新增 `_PROTOCOL_BLOCKKEY_SUFFIXES` 常量，在构建 HLR→BlockKey 追溯索引时自动跳过 `/SDI`、`/LABEL`、`/PARITY`、`/SSM`、`/OCTLBL` 等 A429 协议开销后缀的 block_key，避免虚增 traced-block 统计。
- **追溯表预筛选兜底机制**：`pipeline.py` 中 `_match_reverse_with_trace()` 新增 per-HLR fallback 逻辑——预筛选匹配结果为"无匹配"的 HLR 自动回退到全量 EoICD 匹配，防止因追溯表数据覆盖不全或 label 不匹配导致的漏判。
- **共识报告不一致属性栏输出**：`consensus_word_generator.py` 明细表新增"不一致属性"列（位于 ICD Block 和分析摘要之间），Review Agent 识别出的不一致属性（总线类型、信号方向等）以 " | " 分隔显式列出，并按判定状态（已覆盖/不一致/待确认/无匹配）分组展示。
- **前端 V4 专用组件**：新增 `V4FileUpload.tsx`（HLR Word + Pub/Sub Excel + 追溯表上传）、`V4ResultView.tsx`（状态分布卡片 + 星级柱状图 + 预览 + 下载），替换 V3 旧组件。
- **前端依赖**：新增 `lucide-react`（图标库）。
- **环境变量模板**：`.env.example` 新增 Qwen (DashScope) 配置段（`QWEN_API_KEY` 等 11 项）。

### Changed

- **管线步骤编号统一**：`pipeline.py` 中所有 Step 编号从 1/3、1.5/3、2/3、3/5、4/5、5/5 统一为 1/6、2/6、3/6、4/6、5/6、6/6。stage 映射同步调整：1→parse, 2→label, 3→match, 4→multi_judge, 5→review, 6→report。`runner.py` 中 `_parse_progress()` 同步更新。
- **V4 result.summary 字段调整**：`status_distribution` 增加"无匹配"键（值来自 `match_stats["unmatched_count"]`），使前端可直接展示四种状态分布。
- **前端轮询间隔**：V4 任务轮询从 2 秒/600 次调整为 10 秒/120 次（总超时约 20 分钟不变）。
- **前端 `App.tsx`**：完全切换为 V4 管线（`V4FileUpload` / `V4ResultView` / V4 API client），增加 V4 独立健康检查，保留 V3 旧组件文件不动。
- **HLR Labeler prompt 修正**：bus_types 标准名称明确化（CAN→A825、AFDX→A664、ARINC429→A429）。
- **DeepSeekClient**：默认 `max_tokens` 从 1024 调整为 4096，新增 `finish_reason=length` 截断告警。

### Fixed

- **共识报告"判定分布"表无匹配缺失**：`consensus_word_generator.py` 中"判定分布"表新增"无匹配"行（紫色标注，来自 `match_stats["hlr_无匹配"]`），合计 = 裁判数 + 无匹配数。
- **V4ResultView STATUS_META 键名不匹配**：前端 `STATUS_META` 键名从英文（`covered`/`inconsistent`/`needs_review`）改为中文（`已覆盖`/`不一致`/`待确认`），与后端 `status_distribution` 实际键名对齐。

## [Unreleased] - 2026-08-11：V4 Multi-Agent 降级处理机制

### Added

- **降级模块**：新增 `backend/app/v4/degradation/` 独立包（`config.py` / `context.py` / `fallback.py`），对 Step 4 Multi-Judge 和 Step 5 Review Agent 提供系统性异常兜底。
- **Case 级超时控制**：3 个 provider 并行裁判时，前 2 个完成后第三个给予固定额外等待时间（默认 120s），超时后生成 error judgment 而不中断 case。不足 2 个完成时使用兜底上限（默认 300s）。
- **Provider 熔断器**：连续失败达阈值（默认 3 次）后自动跳过该 provider，TTL 到期自动恢复。401/403 认证错误立即熔断。
- **Review 评审降级**：1 个 provider 存活 → 星 ≤ 1★，agreement = "single_source"；2 个存活 → 星 ≤ 2★。对 review_judgments() 输出做后处理。
- **降级可观测性**：`consensus_results.json` 和 API response 新增 `degradation` 字段，包含 provider 健康状态、超时次数、星级截断次数。
- **HTTP 超时提升**：DeepSeek / MiniMax / Qwen 三个 client 的 HTTP 请求超时从 60s → 120s，与 case 级超时配合。
- **新增 4 个环境变量**：`DEGRADATION_CASE_TIMEOUT`（300） / `DEGRADATION_EXTRA_WAIT`（120） / `DEGRADATION_CONSECUTIVE_FAILURES`（3） / `DEGRADATION_UNHEALTHY_TTL`（300），全部通过 `.env.example` 暴露，不配时用默认值。

### Changed

- **Step 4 调用切换**：pipeline 中 Step 4 从 `judge_with_panel()` 切换为 `_judge_with_degradation()`。
- **Step 5 增加后处理**：Review Agent 执行后增加 `_apply_degradation_review()` 对星级和 agreement 做硬上限约束。
- **LLM Client 默认参数**：`review_agent.py` 和 `semantic_judge.py` 的 `max_tokens` 从 8192 → 4096。

## [Unreleased] - 2026-08-11：V4 一星复查机制（Issue #53）

### Added

- **Step 5.5 一星复查（peer-aware 反思）**：新增 `comparison/re_review.py`，`re_review_judgments()` 对 `star_rating == 1` 的 case 由三个 provider 以 peer-aware 方式各自重新评判。每个 provider 看到自己之前的判断（Judgment A）和 peer 的判断（Judgment B/C），携带完整 analysis 文本触发反思纠正。返回类型 `tuple[MultiJudgeOutput, set[str]]`（更新后的 multi_out + 被复查 case_id 集合）。
- **Step 5.6 部分共识重跑**：仅对 `re_reviewed_ids` 中的 case 重跑 `review_judgments()`，其余 case 保持 Step 5 原结果不变。
- **新增 `prompts/re_review.md`**：一星复查 LLM prompt，包含 peer-aware 复查规则、反思引导和证据驱动逐项核对模板。
- **`hlr_labeler.py` max_tokens 调整**：DeepSeek HLR 标注 `max_tokens` 从 1024 调整为 2048，避免频繁截断告警。
- **workflow.md Step 5.5/5.6 更新**：V4 总体流程图、单步输入输出表、异常处理表均已同步新增两个步骤。

### Fixed

- **pipeline.py `review_judgments` 局部引用错误**：原 `re_review_judgments()` 内部存在局部 `from review_agent import review_judgments` 导入，导致 Step 5.6 的外层调用因变量遮蔽产生 `UnboundLocalError`。修复：移除内部局部 import，统一从模块级导入。
- **`re_review_judgments` 的 `multi_out=None` 崩溃**：集成测试中发现当 `multi_out` 传入 `None` 时，函数访问 `.results` 报 `AttributeError`。修复：从 `output_dir / "multi_judge_results.json"` 加载 MultiJudgeOutput 后再继续处理。
- **error provider 被重新查询的问题**：re-review 对所有一星 case 的所有 provider 都重新调用 LLM，即使该 provider 在原始 judgment 中已经是 `coverage_status="error"`。error judgment 被覆盖丢失，导致 degradation 统计错误。修复：跳过 `coverage_status == "error"` 的 provider，不重新查询。
- **`build_cases` case_id 格式错误**：测试脚本生成的 case_id 格式为 `REV-0199`（来自 HLR 编号），与 pipeline 实际生成的 `REV-0001`（顺序编号）不一致，导致 `case_map` 和 `mjr_map` 的 key 无法匹配，所有一星 case 被静默跳过。修复：`build_cases` 改用顺序编号。

### Notes

- 一星复查的测试方式为手动注入"错误但看似合理"的 analysis 文本，而非仅修改 coverage_status 标签。peer-aware 机制要求 provider 看到自己之前的错误分析才能触发真正反思和判断纠正。
- `re_review_results.json` 写入审计记录，`multi_judge_results.json` 更新供 Step 5.6 继续使用，两者落盘时机由 `re_review_judgments()` 内部管理。
- 集成测试三场景验证通过：3 providers 存活 → 3★；2 providers 存活 → cap 2★；1 provider 存活 → cap 1★。

## [Unreleased] - 2026-08-14：V4 降级机制修复与共识报告星级表调整（Issue #59）

### Fixed

- **裁判失败状态归一为 error**：`semantic_judge.py` 三种失败路径（JSON 解析失败 / API 错误 / 重试耗尽）的 `coverage_status` 从 `needs_review` / `unmatched` 统一改为 `error`，避免失败被误判为业务结论，保证 degradation 的 surviving provider 统计正确。
- **0 存活降级分支缺失**：`_apply_degradation_review()` 新增 0 个 provider 存活场景——强制星级 ≤ 1★、`agreement = "no_consensus"`、`final_coverage_status = "待确认"`，防止共识 LLM 在纯 error 输入上幻觉出高星级。
- **复查后降级封顶失效**：Step 5.6 部分共识重跑后重新应用 `_apply_degradation_review()` 并重建 summary，避免复查升星绕过降级封顶。

### Changed

- **共识报告星级分布表**：删除 1★ 主行（需人工复核），仅保留 3 个子类型行（分歧/仅单一来源/无有效裁判）；★☆☆ 显示在首个子行星列并纵向合并 3 行；子类型标签加粗、与主行格式统一。
- **共识明细表共识列标签映射**：新增 `no_consensus → 无有效裁判`、`single_source → 仅单一来源`。
- **降级配置**：`DegradationConfig` 新增 `zero_provider_star_cap=1`、`zero_provider_agreement="no_consensus"` 默认值。

## [Unreleased] - 2026-08-19：V4 反向管线多控制器 Profile 化（Issue #63）

### Added

- **Controller Profile 子包**：新增 `backend/app/v4/profiles/`，`base.py` 定义 `ControllerProfile` + 4 个 Config dataclass（`HLRParserConfig` / `TraceabilityConfig` / `ClassifierKeywords` / `AILabelingConfig`），`__init__.py` 提供 `ProfileRegistry` 单例。profile 配置以 `profiles/{id}/config.yaml` 声明，新控制器可通过新增目录接入，无需改动业务代码。
- **AMS profile（默认）**：从现状代码 1:1 抽取，行为与 Issue A 完全一致，向后兼容。
- **FGMC profile（燃油测量管理计算机）**：术语表位于 `tables[1]`、需求表 ≥12 行、支持"是否为需求"= "否" 行过滤、追溯表用 glob 模式（`*追溯*.xlsx` / `*矩阵分析*.xlsx`）、燃油域分类关键词与 AI 标注示例。
- **API 新增 `controller_profile` 字段**：`POST /api/v4/coverage-analysis` 新增 form 字段，默认 `ams`，白名单 `{ams, fgmc}`，非法值在创建任务前返回 422。
- **CLI 新增 `--controller-profile`**：`label` / `reverse` / `reverse-analyze` 三个子命令支持，`choices=["ams","fgmc"]`，默认 `ams`。
- **Profile 单元测试**：新增 `backend/app/v4/tests/profiles/`，覆盖 registry / models / HLR parser / classifier / labeler / 追溯表 / pipeline 共 24 个用例。

### Changed

- `HLRWordParser` / `trace_parser` / `hlr_classifier` / `hlr_labeler` 改为 profile-driven，profile 由 pipeline 统一注入，不再依赖模块级硬编码常量；未传 profile 时退化为 AMS 默认行为。
- `HLRRequirement` 模型扩展 6 个 optional 字段（`code` / `source` / `covered_ids` / `notes` / `input_data` / `output_data`），供 FGMC 需求表使用；AMS 侧保持为空不影响既有输出。

### Fixed

- V4 不再硬编码 AMS 专属的追溯表中文文件名、sheet 名、HLR 表行数阈值和字段名；接入新控制器不再需要修改 parser / matcher 源码。

## [Unreleased] - 2026-08-20：V4 HSCU 控制器 Profile 接入（Issue #63 续）

### Added

- **HSCU profile（液压系统控制单元）**：新增 `backend/app/v4/profiles/hscu/` 子包，含 `__init__.py` / `config.yaml` / `hooks.py` / `README.md`。基于现有 AMS / FGMC profile 模式，无需改动业务代码即可接入。
- **HSCU 适配要点**（与 AMS / FGMC 差异）：
  - HLR 字段映射：HSCU 需求表行标签用 `需求正文` 而非 `需求中文`（其他控制器均为 `需求中文`）；术语表位于 `tables[0]`，需求表 ≥ 8 行。
  - 无 `is_requirement` 列：HSCU 需求表中没有"是否需求"列，`filter_non_requirement` 关闭；其他控制器中 AMS 默认开启，FGMC 通过 `filter_non_requirement: true` + 匹配 "否" 过滤。
  - 追溯表 T1：glob 模式 `附件1*需求*ICD*.xlsx`（AMS 用精确中文文件名，FGMC 用 `*追溯*.xlsx`）；sheet 名匹配关键词 `待填_需求接口追溯表`。
  - 追溯表 T2：glob 模式 `*液压*单模块需求矩阵*.xlsx`，`data_start_row: 2`（跳过当前需求文档 / 下层需求文档合并行 + 列标题行）。
- **API `controller_profile` 白名单扩展**：`POST /api/v4/coverage-analysis` form 字段 `controller_profile` 白名单由 `{ams, fgmc}` 扩展为 `{ams, fgmc, hscu}`，非法值仍返回 422。
- **HSCU 测试文档**：在 `backend/app/v4/profiles/hscu/README.md` 中记录 HSCU 与 AMS / FGMC 的差异、T1 sheet 名纠正（`待填_需求接口追溯表` 而非 `需求_设备接口追溯表`）和 `data_start_row` 含义。

### Changed

- `backend/app/api/v4/coverage.py` `ALLOWED_CONTROLLER_PROFILES` 集合加入 `"hscu"`，错误信息更新为 `allowed: ams, fgmc, hscu`。
- `docs/architecture/api.md` §13.2 `controller_profile` 字段白名单由 `{ams, fgmc}` 改为 `{ams, fgmc, hscu}`，§13.6 错误响应同步更新。
- `docs/project/scope.md` §8.2.1 profile 表新增 `hscu` 行，描述 HSCU 适用控制器 / 术语表位置 / HLR 需求表结构 / 追溯表文件名。
- `docs/architecture/current-architecture.md` profiles 目录树新增 `hscu/` 节点。

### Fixed

- **HSCU T1 sheet 名配置纠正**：最初错误将 T1 sheet 名配置为 `需求_设备接口追溯表`，通过对 `wb.sheetnames` 做 codepoint inspection 后改为 `待填_需求接口追溯表`（HSCU 实际 sheet 名），与 trace_parser `by_name_keywords` 匹配逻辑对齐。
- **HSCU 早期误诊的 GBK mojibake 修复已删除**：首次接入时误判 HSCU T1 xlsx 存在 GBK-as-UTF-8 mojibake，引入 `_xlsx_mojibake.py` 工具 + 在 `TraceabilityTableConfig` 加 `repair_gbk_mojibake` 字段 + 在 `trace_parser._read_table1/2` 加 `_maybe_heal()` 调用。经 codepoint 校验 HSCU 文件实际为干净 UTF-8，"mojibake" 现象是 Windows console 无法渲染某些 CJK 字符所致。按 debug-rules.md "最小修改原则" 全部回退删除，无 mojibake 相关代码残留。

### Notes

- HSCU E2E 已通过 mock LLM 验证：job `dd0790ed` 跑通完整 6 步管线，4 类 DOCX 输出齐全，HLR 解析 10 条 / 追溯匹配 15 条。
- HSCU 0/10 反向匹配：当前 HSCU HLR 信号关键词（如 `HYD_xxx` / `LBL_xxx`）在提供的 EoICD 样例文件中未出现（样例仅含 AHMU `AIRCRAFT_STATUS` 信号），属测试数据问题，非 profile 问题。
- AMS / FGMC 回归验证通过：AMS job `a335bce9`（~60s）+ FGMC job `67e745b9`（<5s）均产出 4 DOCX，无回归。