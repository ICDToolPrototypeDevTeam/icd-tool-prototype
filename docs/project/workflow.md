# 业务流程说明

本文档用于说明 **ICD工具原型** 的业务处理流程。当前版本包含两条相互独立的管线：反向管线（HLR → EoICD 正确性比对，§1.1）与正向完整性分析（EoICD → HLR 漏写检查，§1.2）；V3 旧流程已随 V3 代码移除（见 ADR-002）。

## 1. 总体流程

### 1.1 反向管线（HLR → EoICD，6 步）

反向管线的总体流程（6 步）如下：

```text
用户上传 HLR 需求文件（Word / Excel）+ EoICD PubSub Excel (Publisher 或 Subscriber 至少一个) + 可选追溯 Excel
    ↓
Step 0: Profile 加载（显式系统类型 + 上传前识别预览）
    前端上传页在用户选择 HLR 文件后调用只读预览接口 POST /api/v4/hlr/detect-profile
    （仅临时读取文件并确定性评分，不创建任务、不写输出、不调用 LLM；后台任务仍只在
    Step 1 解析一次输入文件，不复用预览结果、不在任务内自动识别）
    预览结果：
      - resolved（高置信度唯一推荐）→ 界面自动预填对应内置系统类型（可见、可修改）
      - ambiguous → 不自动选择，展示候选系统供用户选择（不展示匹配度与依据）
      - unknown / 失败 → 不自动选择，用户手动选择内置系统或「其他系统」，失败可重试
    手动选择始终优先于异步预览结果；更换/移除 HLR 时清除自动预填值，保留手动选择。
    自动识别候选白名单仅 {ams, fgmc, hscu, rpdu}（rpdu 仅 .xlsx）；generic / fsecu 永不自动推荐。
    正式提交时始终显式携带 controller_profile（前端启用引用解析增强时后端要求必填）；
    根据该字段从 backend/app/v4/profiles/{id}/config.yaml 加载 ControllerProfile
    （HLR 字段映射、分类关键词、追溯表配置、AI 标注示例）
    白名单 {ams, fgmc, hscu, rpdu, generic}；generic 只能手动选择且须完成自定义表格样式配置。
    兼容：未提交 reference_options / attachment_files_options 的旧请求省略 controller_profile 时，
    后端沿用历史自动识别（仅 ams/fgmc/hscu/rpdu，不覆盖 generic）。
    模块: api/v4/hlr_detection.py + v4/profile_detection.py；profiles/__init__.py（ProfileRegistry）+ profiles/base.py
    ↓
Step 1: 解析输入
    HLR 需求文件（Word / Excel）+ EoICD PubSub Excel → 结构化需求列表
    HLR Word 同时按表头语义识别「缩略语表」（缩写/英文全称/中文全称）与
    「术语表」（术语/定义），不依赖固定表序号、列数或列顺序；识别结果写入
    hlr_requirements.json 的 glossary / terms（terms 为空时不写该字段）
    HLR Excel 按 Sheet 表头定位字段：复用 profile 的 field_map（与 Word 同一份
    别名表），表头字段可比 Word 多、少或一致；未映射列忽略、缺失字段留空，
    仅需求编号与需求正文必需；只有 id+content 的 Sheet 才识别为需求表
    可选：提供自定义 HLR 表格样式（完整配置 / 内置模板 / 已保存样式）时，本步按该样式映射行标签（Word）或表头（Excel）并识别需求表；样式只影响解析，不改变后续步骤的输入与产物结构
    自定义样式与系统类型：「其他系统（通用）」没有内置解析规则，必须提供样式；样式映射「是否为需求」后才启用非需求过滤
    模块: parsers/{eoicd_excel_parser,hlr_word_parser,hlr_excel_parser,glossary_tables}.py

Step 2: HLR AI 标注
    DeepSeek 对每条 HLR 标注 bus_types / labels / devices / signal_keywords
    并发：缓存命中的条目在主线程逐条落位；未命中条目按「单次窗口」并行标注
    （REVERSE_LABEL_CONCURRENCY，默认 1 = 原串行），结果按入参顺序归位；
    逐条 0.2s 节流只在串行时保留。每条一个取消检查点
    模块: matching/hlr_labeler.py

Step 3: 反向匹配（含条目过滤→信号画像→Block 聚合→HLR 分类→匹配→可选追溯预筛选）
    3a: 条目过滤（排除协议 DataFormatType 条目）— matching/entry_filter.py
    3b: 信号画像聚类（按 (Label, LeafName) 聚类 → SignalProfile，仅取 leaf 层 DP/RP 条目）— matching/signal_profiler.py
    3c: ICD Block 聚合（按 (label, signal_family) 分组 → ICDBlock）
    3d: HLR 分类（4 路正则分类 + 提取 Label/位字段/SDI/方向）— matching/hlr_classifier.py
    3e: 两阶段 Block 级匹配（Label 前缀粗筛 → 6 维评分 → 三层过滤 → 三级分层）— matching/reverse_matcher.py
        A429显式路径在 Label 命中但硬门控剔除全部候选时输出“无匹配”，不生成 0 Block 的“待确定” case
        内部串行总线前置判断（所有 profile 默认开启，`matcher.enable_internal_bus_detection`）：HLR 正文命中 RS422/RS232/RS485/SCI/UART/串口/串行总线/内部总线等内部串行总线，且未引用显式 A429 Label（Label 123 / 标签270 / L240）时，评分前输出“无匹配”+ `internal_bus` 内部接口标注，不进入 Block 评分与 AI 裁判；否定语境（“不通过/非/禁止/未使用”）不判内部
        内部通道前置判断（仅 AMS profile，`matcher.enable_internal_channel_detection`）：同句 ≥ `internal_channel_min_terms` 个不同通道词（AMS 当前 2 个）+ 数据路径动词（含“收到”）→ 纳入“无匹配”并加内部接口标注，不进入 Block 评分与 AI 裁判；`stats.hlr_内部接口` 同时统计内部通道与内部总线
    3f: 可选追溯表预筛选 + 兜底机制 — matching/traceability.py

Step 3.5: RPDU refine 后处理（仅 RPDU profile，由 pipeline `refine=True` 触发；`refine=False` / `no_refine=True` 时跳过此步走原 Step 4 字节一致）
    重建完整 ICD Block 索引 → matched ICD Block 无关过滤（按 HLR 引用信号名剥离方向/数据源前缀精确比对）+ 精确补采（完整 ICD 中存在但 top-N 候选漏采的同名 block 补回）+ 同义词补采（Airspeed 等同义词组覆盖）→ 覆盖写盘 reverse_matches.json → 用过滤后匹配重建 cases
    模块: refine/runner.py（run_pipeline_refined_stage）+ refine/block_filter.py（filter_matched_blocks）
    触发判定: `profile.profile_id == "rpdu" and not no_refine`（CLI `--no-refine` / API `no_refine=true` 可关闭做 A-B 对照）

Step 3.6: 文档术语索引（不新增 LLM 调用）
    按每条 case 的 SWHLR 正文/基本原理（及匹配 Block 的信号名）检索文档术语表/
    缩略语表，只把命中的条目写入 ReverseCase.glossary_hits；未命中的 case 该字段
    保持为空。匹配层（标注/聚类/评分/匹配结果）不使用该索引
    模块: matching/glossary_index.py

Step 4: 多智能体裁判（含降级保护）
    DeepSeek / MiniMax / Qwen 三模型并行独立判定（线程池 + concurrent.futures 执行模型）
    Case 维度并发（REVERSE_CASE_CONCURRENCY，默认 1 = 原串行）：固定窗口提交、
    按完成顺序上报进度、结果按入参顺序归位；case 内 provider 并行改为提交到
    共享 executor，因此每模型峰值 ≈ ICD_WORKER_CONCURRENCY × case_concurrency
    任务提交限流：信号量（DEGRADATION_MAX_INFLIGHT，默认 8）控制同时提交到线程池的任务数，超限任务在 submit 前阻塞等待
    Case 级超时控制：每个 case 一个 CaseBudget——wait_deadline 只决定 controller 何时写 TIMEOUT 占位（前 2 个完成后第三个固定额外等待，默认 120s；不足 2 个时用 300s 兜底），hard_deadline 决定 case 内 worker 何时自停
    超时任务不取消：转后台线程池继续执行，等待 Step 4.5 统一收尾（迟到但有效的输出不丢弃）
    Provider 熔断器：按错误类型分类计数——AUTH 立即熔断；NETWORK 连续 3 次；TIMEOUT 连续 5 次；软错误只统计不熔断；TTL 到期半开恢复，再次熔断按 2× 指数退避（上限 600s）
    模块: comparison/{multi_judge,semantic_judge}.py + degradation/{config,context,fallback}.py
    LLM 抽象: llm/factory.py → get_llm(provider)
    术语注入: 初判 user prompt 在 SWHLR 位声明之后追加「文档术语与缩略语（仅本
    case 命中项）」；条目只用于理解 SWHLR 用词，不是 EoICD 依据，与 EoICD 冲突时
    以 EoICD 为准。未命中 case 的 prompt 与缓存 key 逐字节不变
    SSM 先验知识: case 涉及 SSM / 状态矩阵 / 物理第 29~31 位时，在初判与低星复查
    user prompt 追加 ARINC 429 BNR / 离散量 SSM 位定义（prompts/a429_ssm.md）；
    非 SSM case 的 prompt 与缓存 key 逐字节不变
    引用技术断言（ADR-015 A1）：启用引用解析增强时，父级显式 explanatory 引用与章节
    继承引用的已核实技术内容经仅裁判可见的 judge.explicit / judge.inherited 通道作为
    需求侧技术断言参与一致性核查（属性、数值、单位、位宽、位偏移、周期、格式、状态等）；
    未命中、部分提取、指针、诊断、EoICD 未定义属性、坐标系差异或语义等价等缺口不猜测
    为矛盾且不单独改判；不写回父级证据/覆盖台账，不改变匹配输入与 provider 原始输出

Step 4.5: 超时任务后台收尾（drain）
    统一 join Step 4 中超时的裁判任务，总预算默认 300s（DEGRADATION_DRAIN_BUDGET）
    drain 任务数上限（DEGRADATION_DRAIN_MAX_TASKS，默认 60）：超限的超时任务被 cancel（未执行的取消，已执行的结果丢弃）
    预算内返回的有效结果替换该 provider 的 TIMEOUT 占位，进入 Step 5 共识
    预算到期未返回的维持 TIMEOUT 降级；迟到失败不重复计入熔断失败计数
    统计: degradation.drained_late_count
    模块: pipeline.py `_drain_and_rereview()` + degradation/context.py

Step 4 超时、预算与续跑
    每个 case 独立 CaseBudget（degradation/budget.py）：wait_deadline = case 停止等待并写占位的时刻；
    hard_deadline = case 内 worker 的最终自停时刻。pipeline 在 submit 后统一 rebase，避免信号量排队时间吃掉预算
    hard_deadline = min(wait_deadline + DEGRADATION_DRAIN_BUDGET, LLM_TOTAL_BUDGET)；
    drain join 窗口与 worker 生命周期对齐，超时 future 不 cancel，迟到有效结果仍替换 TIMEOUT 占位
    case 级并行（REVERSE_CASE_CONCURRENCY=2）下每个 case 有独立 budget；run_parallel_ordered、
    _submit_with_gate、共享 executor / 信号量均不变
    Step 5.5 复查同样使用 per-case CaseBudget，但 wait = hard（无 drain）：case 一结束，遗留 worker 自停
    流式（SSE）仅在 LLM_STREAM / LLM_STREAM_PROVIDERS 显式打开时启用；网关缓冲时按 TIMEOUT 中断；
    保持 LLM_STREAM=0 可完全退回非流式，超时 / 重试 / 预算改造仍然生效

Step 5: Review Agent 共识（含降级后处理，ADR-004 v3 fusion 两维度并行）
    对三模型判定结果综合复核并给出星级评价（1-5★，ADR-004 v3 fusion）
    5 档映射：full+无字段不一致→5★、full+任意字段不一致→4★、majority+无 key 字段分歧→3★、majority+有 key 字段分歧→2★、split/single_source/no_consensus→1★
    review LLM 扫描各 provider analysis，输出两类独立字段：(1) `inconsistent_attributes`（EoICD-HLR 事实差异，主字段，**不管 provider 是否一致都填**），渲染到 Word「不一致属性」列；(2) `field_disagreements`（provider 字段级分歧，辅助字段，仅入 JSON 不渲染）。`agreement_level` 用 v0 语义规则判定（看 analysis 语义，不只看字面 coverage_status）。星档由后端 `_map_star_rating(agreement, field_disagreements)` 单维度映射（按 5 档映射规则表）
    key 字段白名单（12 个）：Direction / DataFormatType / BitOffset / ParameterSize / OneState / ZeroState / Label / FuncRngMin / FuncRngMax / Units / Period / SDIExpected；vague 表达（无具体字段名）不影响降级
    final_coverage_status 阈值：star ≥ 2（5★/4★/3★/2★）取 majority 的 coverage_status；star ≤ 1（1★）强制「待确认」
    引用冲突确定性门控（ADR-015 A1）：共识阶段在缓存命中/未命中两侧解析结构化 reference_conflicts；
    仅当上下文含合格引用技术断言、存在有效冲突且冲突所列 provider 中有真实存活者（规范状态
    covered/inconsistent/needs_review 及既有别名）时，强制 final_coverage_status="inconsistent"
    并并入带 origin 来源的 inconsistent_attributes（不受多数票/agreement 影响）；被拒原始冲突清空
    不透传；无引用场景及“covered 但保留少数派 inconsistent_attributes”的既有融合策略不变
    降级后处理：存活 provider 不足时硬上限约束（0 个 → 强制 1★ + no_consensus + 待确认；1 个 → ≤1★；2 个 → ≤2★）
    并发：case 维度并发（REVERSE_CASE_CONCURRENCY，默认 1 = 原串行），结果按
    入参顺序返回；case 间 0.3s 间隔只在串行时保留
    模块: comparison/review_agent.py + degradation/context.py

Step 5.5: 低星复查（peer-aware 反思，5 星体系）
    对 star_rating ∈ {1, 2} 的 case，由三个 provider 各自重新评判
    1★ → 复查后可达 2★（原本分歧/单源/无共识，peer-aware 后形成 majority）
    2★ → 复查后可达 3★（minority provider 重新审视反对方 key 字段意见，弱化立场）
    每个 provider 看到自己之前的判断（Judgment A）和 peer 的判断（Judgment B/C），触发反思纠正
    error provider 跳过：不重新查询 coverage_status="error" 的 provider，保留其 error 状态
    并发模型：per-case 内并行 3 个 provider——每个 case 一次性 submit 到 Step 4 共享的 drain executor（`_get_drain_executor()` + `_submit_with_gate()`），用 `concurrent.futures.wait` + `FIRST_COMPLETED` 在 `case_total_timeout` ceiling 内 gather；case 维度按 REVERSE_CASE_CONCURRENCY 并发（默认 1 = 原串行），跨 case 共用同一份 executor + 信号量预算。单 case wall time = `max(providers)`（非 `sum(providers)`）。复用 Step 4 的 `_get_drain_executor` / `_get_inflight_sema` / `_submit_with_gate` / `make_error_judgment` / `classify_exception` 基础设施，无新引入组件。
    模块: comparison/re_review.py
    术语注入: 复查 prompt 与初判使用同一段 case 命中术语，避免复查模型失去
    初判时已看到的用词解释

引用检测与未附外部文件的语义（ADR-017）
    引用检测只在真实表格语境中把单字母加数字词识别为单元格坐标（显式单元格/cell、工作表/工作簿地址、原有明确范围），协议名或 Label 裸词不生成 cell_range；并列列表中的各坐标（含中英文连接词及 Oxford comma）与至/到/to/through 等范围延续沿用同一显式语境。带引号名称允许 ! 前后普通空格和 ! 后取值动作；英文显式前缀 sheet/worksheet/workbook 左侧不接 ASCII 标识符且紧接结构化名称后缀，后缀以数字、下划线、大写 ASCII 字母或汉字起始，显式结构化名称允许 ! 前后普通空白和取值动作（Sheet1 ! A1、workbook配置 ! A1、数据表2 ! A1、工作表Config\t!\tB2）；下划线是名称材料，单独的尾随下划线有效（Sheet_! A1、Workbook_.-! A1），点/横线只有标点而无实际名称字符不算名称。中文显式前缀 工作表/工作簿/数据表 的裸形式只在短语起始或空白/标点后，带后缀时以 ASCII 字母/数字/下划线开头（SheetData! D24、Workbook__Config! A1、workbook配置! A1、工作表Config_v2! B2、数据表2!取 A1）。名称以 ASCII 字母/数字起步时，在显式 ._- 分隔前保持 ASCII 结构，无分隔的汉语谓语不并入（工作表Config_配置! B2、Sheet1_说明! A1 保留；数据表2表明! A1、Sheet1显示! A1 拒绝）；前导连接符/下划线不豁免内部 ASCII 标识符的同一边界（Workbook_Config显示! A1、工作表-Config显示! B2、配置_Config显示!A1 拒绝；Workbook_Config_说明! A1、Workbook-配置! A1、工作表_配置! B2、配置_配置!A1 保留）。英文前缀后汉字起始后缀仍支持（workbook配置! A1）。普通英文完整词、完整复数关键词直接接 !/空白/动作或仅接纯点号/横线串再接感叹号而无额外名称材料（SHEETS! A1、sheets!A1、SHEETS!取 A1、Those are WORKSHEETS! A1、SHEETS...! A1、WORKBOOKS--! A1、sheets...!A1、Sheets...!取 A1；不因末尾 S 回溯冒充后缀，不把纯点横线当名称材料）、单数词的纯标点后缀、普通连续汉语、中文动词后的裸前缀均不拆作表名（not a sheet! A1、sheet...! A1、数据表明! A1、读取工作表! A1）；下划线及真实后续名称材料保留（SHEETS_!、SHEETS...Config!、SHEETSeries!、SHEETS1!、SHEETS_Config!），引号 'SHEETS'! A1 及带汉字前缀的通用混合名称保留既有保守边界。纯中文追加名称用引号或“工作表配置中的 B2”等明确语境。未加引用前缀的其余通用结构化名称须紧贴 ! 与地址或动作（配置2!B2、Sheet!A1 保留；配置2 ! A1消息、参数Config ! A1消息 拒绝），纯中文裸词加 ! 不单独作表名证据。不维护警告词或业务词黑名单，不改其他引用类型或匹配
    外部引用未决原因仅为 MISSING_TARGET_FILE，且无警告、无其他未决引用、来源行核对完整时，该缺失是独立的非阻断来源说明；不进入阻断缺口或关键未决计数。原始解析状态原样保留：仅规范引用缺失时通常为 missing；另有已核实规范证据时可为 partial（证据照常保留，不追加部分提取阻断）；缺失仅属非规范引用时可为 none，或与已核实规范引用并存时为 resolved。真正的部分提取或其他缺失（如目标内容/行缺失）、歧义、警告、权限或覆盖缺口继续按原规则阻断
    来源缺失不自动推定已覆盖也不自动改票：反向初判、低星复查与共识提示统一要求按实质断言的实际依赖判断——仅背景/出处提及不阻断；明确采用且可由本次权威 EoICD 与已确认证据独立核实的断言，来源缺失仅作说明且无矛盾时可 covered；依赖未提供外部内容且不能独立核实的实质断言保留真实缺口并 needs_review；已证实矛盾始终优先 inconsistent
    后端仅在全部实际采用状态为 covered 且无其他强制阻断时允许 covered；原始 needs_review/inconsistent/error 不改写，投票阈值、五星映射、复查触发、冲突门控、匹配及解析缓存均不变；报告将来源说明与真实核对缺口分开展示，不追溯改写旧任务已落盘判定

Step 5.6: 部分共识重跑（含降级后处理）
    仅对被复查过的 case（re_reviewed_ids）重跑共识，更新对应条目
    一次批量调用（内部按 REVERSE_CASE_CONCURRENCY 并行），结果按 case_id 回填
    其余 case 保持不变
    共识结果经 `_apply_degradation_review()` 重新应用 star cap 并重建 summary
    模块: comparison/review_agent.py + degradation/context.py

Step 6: 报告生成
    旧任务 6 份 xlsx：条目化清单 + 3 份单模型差异分析 + 1 份多模型差异分析 + 1 份不一致问题清单
    新任务（冻结快照 + 发布清单）4 份 xlsx：条目化清单 + 合并单模型差异分析报告（1 张说明与统计 + 每模型 1 张明细 sheet） + 多模型差异分析 + 不一致问题清单
    多模型报告分为 6 个 Sheet：说明与统计 / 汇总 / 不一致 / 待确认 /
    已覆盖 / 无匹配；明细含需求原文与详细 ICD 信息，分析摘要保持不变，不一致点与待确认
    关键原因在摘要原文中红色加粗；已覆盖与无匹配不标红
    不一致问题清单只收最终判定为 inconsistent 的条目，固定六列：需求编号 / 对应需求原文 /
    ICD信息 / 差异类型 / 不一致点 / 分析；每条用一次 DeepSeek 调用合成“不一致性分析”
    （并发 3，单条失败回退规则文字），进度按 case_index / case_total 展示为「报告润色」；
    条目数据落盘 analysis_report_data.json（任务完成后保留）
    引用解析增强且存在引用技术矛盾时，属性/不一致点展示来源为引用技术内容；确定性 Excel
    仅在属性携带非空 origin 时显示来源，旧无来源渲染不变；引用核对保留来源、已核实内容、
    缺口与权限脱敏（模型可见但报告禁显的继承引用若实际生成裁判条目则仅展示安全 REPORT_DISALLOWED 标记）；
    纯外部文件未附的 MISSING_TARGET_FILE 仅在独立的【非阻断来源说明】展示，真实阻断仍列【未核实项 / 引用核对缺口】（ADR-017）
    模块: doc_generators/{excel_generator,diff_report_excel_common,
    diff_report_excel_generator,analysis_report_excel_generator}.py
    + comparison/report_generator.py + reporting/analysis_report_builder.py
```

### 1.2 正向完整性分析（EoICD → HLR，多 judge 一致性管线）

正向完整性分析回答「EoICD 业务对象在 HLR 正文中是否漏写」，与反向分析互补。管线为「正向检查集成-发送工具集成版 V4.1」工程的整体原样集成（唯一事实源：`backend/forward/` 代码树；每任务整体复制到 `<job_dir>/forward/` 运行），前端进度为 4 步：

```text
用户上传 HLR 需求文件（.docx / .xlsx）+ EoICD PubSub Excel (Publisher 或 Subscriber 至少一个) + 可选追溯表（0-N 张，单槽多文件；
    未上传 = 全量分析 `full`，上传任意张 = 追溯范围分析 `trace`；几张、各是什么表由正向树按表头自动识别，接口不做配对约束）
    ↓
Step 1/4: 解析输入文件（阶段1 共享）
    系统类型（controller_profile：ams/eps/fgmc/hscu，空 = 按文件名自动识别）确定项目配置；
    集成层将原始输入映射为正向代码树要求的配置与数据布局；
    V4.1 起 HLR 需求文件支持 .docx 与 .xlsx（.xlsx 为扁平需求清单，按表头定位字段）；
    中文名称信号进入身份匹配前先做术语翻译预扫（结果落盘缓存，进程内只翻一次）；
    阶段1 的 EoICD 数据处理（确定性、无 AI）在全管线只执行一次，产物 copy 给各 judge 复用 ——
    这就是「输入只解析一次」原则在正向管线中的落点
    ↓
Step 2/4: 多模型裁判判定（judge 数 = 配置的 judge 总数，MOCK 为 3）
    每个 judge 一次完整正向检查运行（阶段2/3/4，均调 AI），在独立子进程 + 独立 env +
    独立工作区 + 独立 map 缓存中并行执行，互不干扰；软超时 judge 不立即 kill，
    由后台线程补收，超过硬上限再由 watchdog 终止并记入 judge 有效性。
    V3 起每个 judge 默认在 HLR 聚类阶段调用 AI 增量生成该 judge 专属的
    name / state / signal 映射（--ai-update）；MOCK 配置由适配层显式关闭，保证免密钥可跑
    ↓
Step 3/4: 共识复核
    各 judge 的阶段5 结果（report_{pub,sub}.json）按 signal_full_name 对齐聚合 →
    Step5 仲裁（仲裁固定 DeepSeek）+ Step5.5 peer-aware 复查；
    V4.1 起额外记录每个 judge 的有效性（正常完成 / 超时 / 被硬上限 watchdog 终止）
    与复核失败次数，供报告展示与排障
    ↓
Step 4/4: 生成报告
    Word 报告 + Excel 明细（明细表由集成层脚本生成），整理复制为两个固定交付名：
    EoICD至HLR正向完整性分析报告.docx / EoICD至HLR正向完整性分析明细.xlsx
```

进度口径：`parse → multi_judge → review → report`，judge 完成数按 `case_index / case_total`（已完成 judge 数 / judge 总数）实时展示。终止任务会杀掉整个正向子进程树（不留孤儿）；恢复运行复用任务目录内的正向工作区（代码树副本与中间产物原样保留——失败/中断任务才需要恢复，成功任务收尾时 `runs/` 已清理；其中 HLR 聚类 AI 映射按 map 元数据增量命中；阶段1 与各 judge 判定步骤仍重新执行，身份/属性匹配 AI 判定不复用——口径见 `docs/architecture/api.md` 第 12.4 / 13.2 节）。

两条管线完全独立：正向仅使用 `backend/forward/` 代码树及其适配层 `backend/app/forward/`，与反向模块（`backend/app/v4/`）不交叉共用业务代码；除前端页面外，正反向无共享实现（见 `docs/architecture/current-architecture.md` §7.1）。

## 2. 输入文件上传

用户上传以下文件：

1. HLR Word 文档（必填）；
2. EoICD Publisher PubSub Excel（与 Subscriber 二选一）；
3. EoICD Subscriber PubSub Excel（与 Publisher 二选一）；
4. 追溯 Excel（可选，0-N 个）。

上传完成后，系统创建分析任务，并返回任务标识。

### 2.1 登录、任务归属与访问校验（阶段 A）

登录与账号隔离是任务创建和查看的前置条件，**不改变本文档第 1 节的任何管线步骤**：

1. **登录后创建任务**：用户先通过 `POST /api/v4/auth/login` 登录，浏览器持有 HttpOnly Cookie；创建反向 / 正向任务的请求未登录时返回 401，任务创建成功后才会进入第 3 节及之后的解析、标注、匹配、裁判与报告流程。
2. **归属写入**：创建任务时，后端把当前登录用户的 `owner_id`（权限键）与 `owner_username`（展示用）写入 `Job` 及 `job.json` manifest；续跑沿用原归属，不允许修改归属；CLI 任务与升级前的旧任务没有归属。
3. **访问校验**：任务列表、状态、结果、日志、日志下载、产物下载、匹配中间产物查看、继续 / 放弃 / 终止，以及历史列表，统一按归属校验——普通用户只能访问 `owner_id` 等于自己的任务，管理员可访问全部任务；未登录 401，越权或任务不存在统一 404，不暴露任务是否存在。
4. **管理员管理历史**：历史结果列表对所有登录用户开放，但普通用户只看到自己的任务；删除任意账号的历史任务仅管理员可操作，普通用户调用删除接口返回 403。历史列表中的 `owner_username` 仅用于识别归属，不参与权限判断。
5. **全局资源权限**：模型设置为全局配置，仅管理员可读写；HLR 表格样式为全局共享资源，登录用户可查看、扫描、试解析，新建 / 修改 / 删除仅管理员。
6. **审计管理员（ADR-010）**：审计管理员只能使用审计中心（登录 / 登出 / 本人信息 / 健康检查 + `/api/v4/audit/*`），不参与任务创建与查看，访问业务接口统一 403；系统管理员不能进入审计中心，访问审计接口 403。登录、账号与组织变更、审批 / 执行 / 撤销、任务创建 / 取消 / 终止 / 放弃 / 续跑、下载、全局设置变更均写入审计日志，**不改变**第 1 节的管线步骤与产物。
7. **授权管理员与审批（ADR-011）**：授权管理员为严格独立账号，只能访问 `/auth/*`、`/health`、`/api/v4/approvals*` 与 `/api/v4/authorizer/audit-logs*`，不能使用业务功能或管理系统。系统管理员的账号与组织机构写操作提交 `change_requests` 工单，授权管理员通过后才执行；工单支持查看、撤回、驳回与撤销（撤销仍需审批）。审批流是任务管线之外的管理流程，**不改变**第 1 节的任何管线步骤与产物。
8. **存储边界**：MongoDB 存账号、组织机构、变更工单与审计日志（`users` / `organizations` / `change_requests` / `audit_logs`），不存任务与产物；运行指标存 Redis（短期 TTL）；任务状态仍按第 10 节管理，产物仍落任务目录。
9. **按账号任务串行与排队（ADR-013 修订 / ADR-018）**：业务用户同一时刻最多真正运行 1 个任务（含已投递 Celery、尚未被 Worker 领取的 `pending` 任务）；可继续提交或续跑多个任务进入账号 FIFO 队列，前一个任务结束后自动开始下一个，不再返回 429。排队任务不投递 Celery，manifest 以 `user_queue_waiting=true` / `queued_at` 标记；管理员不做每账号限制，同时运行总数由 20 个 Worker 子进程自然限制。正确性、完整性与续跑入口共用同一排队规则；终止 / 放弃排队任务后自动推进下一个。

## 3. 输入解析与结构化

系统对输入文件进行解析，提取后续分析所需内容。

- HLR Word：从「软件需求」章节提取每条需求条目。
- EoICD PubSub Excel：解析生成**多层级属性**（HL 高层 / DP 数据点 / RP 接收参数，带 `layer_type` / `side` 等字段）。

> **说明**：EoICD 解析阶段会保留完整的多层级属性结构；后续 `SignalProfile` 聚类（Step 3b）才**只取 leaf 层 DP/RP 条目**（`layer_type ∈ {DP, RP}`，见 `matching/signal_profiler.py`），HL 层条目不参与信号画像。

解析结果应保留必要的来源信息，便于后续结果追溯。

## 4. 输入只解析一次

```text
输入文件只解析一次，后续阶段复用统一分析输入包。
不得在裁判或共识阶段重新解析原始输入文件。
```

Step 1 解析出的 `hlr_requirements.json` / `eoicd_requirements.json` 供后续所有步骤复用。

## 5. HLR AI 标注

DeepSeek 为每条 HLR 需求标注关键信息（总线类型 `bus_types`、Label 号 `labels`、关联设备 `devices`、信号关键词 `signal_keywords`），作为反向匹配的线索。

## 6. 反向匹配

根据标注线索，为每条 HLR 需求在 EoICD 接口清单中寻找最可能对应的接口定义（Block），得到候选匹配结果。

匹配链路：条目过滤 → 信号画像 → Block 聚合 → HLR 分类 → 两阶段匹配 → 可选追溯预筛选。匹配失败时自动回退到全量匹配。

## 7. 多智能体裁判

模型分别独立判断「每条 HLR 需求是否在 EoICD 中找到了正确对应的接口，且两者描述（数据类型、方向、范围等）是否一致」，各自给出结论。新反向任务和 CLI 启动时把版本化 `judge_selection` 与解析后的快照一起冻结：默认选择可保持多个已配置实例，显式选择单实例时只运行该实例；缺少标记的旧任务保持历史默认语义，不改写旧清单。恢复时在本机严格重绑同一冻结实例（允许同实例凭证轮换），不换模型、不回落环境变量。

Step 4 通过进程级共享执行池与任务作用域限额运行；实际准入受可预留线程约束，安全收紧时保留请求值、生效值和告警，且整组候选须能一起准入，不能先提交部分候选。该池仅在同一进程内共享；跨 Celery 进程的外层任务并发仍由 ADR-012 约束。每次执行使用唯一 `attempt_id`；只有绑定实例返回、且通过结构及语义校验的实质成功判断才能投票或写入角色缓存，错误、占位、截断、超时、取消及迟到输出均不计票。对外归因使用经校验的提供方返回模型名，缺失或冲突标为未知；配置的冻结模型只作请求及审计元数据。取消协作传播；进入成功提交后完成整套持久化，结果是否转为任务 `canceled` 由外层检查点决定。

## 8. Review 共识与星级评分

Review Agent 汇总**实际采用的裁判**结论，不把失败或未采用的冻结候选写入评审提示词，对分歧处复核，给出最终判定和 1-5★ 星级（星级代表判定结果的可靠程度）。有效票数 K 与降级上限一起约束结果：K=3 正常评审；K=2 最多 2★（两名成功也按双源上限）；K=1 记 `single_source`、最多 1★；K=0 记保守待确认，不调用 Review。5 档映射基于 agreement_level 分档 + field_disagreements 字段类型联合判定（详见 ADR-004 v3 fusion）。review LLM 扫描各实际 provider analysis，输出两类独立字段：(1) `inconsistent_attributes`（EoICD-HLR 事实差异，主字段，不管 provider 是否一致都填），用于一致性明细与不一致问题清单的「不一致属性」；(2) `field_disagreements`（provider 字段级分歧，辅助字段，仅入分项审计）。后端 `_map_star_rating()` 单维度映射：full+无字段不一致→5★、full+任意字段不一致→4★、majority+无 key 字段分歧→3★、majority+有 key 字段分歧→2★、split/single_source/no_consensus→1★，再受实际票数上限约束。

Review 自身按冻结角色链调用并审计真实尝试、失败与回退；对 1★ / 2★ case 执行低星复查（peer-aware 反思）时只允许冻结且已采用的合格裁判参与，同伴数为 K−1；K=1 无同伴，K=0 不调用重审。复查只更新实际成功返回的维度，随后按实际采用结果部分重跑共识，不把失败或旧占位当新票。新提示词与校验版本使用独立缓存命名空间；ADR-014 引用继承只读通道和 ADR-015 引用冲突确定性门控在命中缓存、未命中、部分重审与重新共识中保持，零成功或任一模型／迟到输出都不能把保守结论改成不一致。

## 9. 报告生成

将以上结果整理为 xlsx 报告：旧任务保持 6 份（条目化清单 + 3 份单模型差异分析 + 1 份多模型差异分析 + 只含不一致条目的人读版分析报告）；新任务改为 4 份（条目化清单 + 合并单模型差异分析报告 + 多模型差异分析 + 人读版不一致问题清单）。合并单模型报告首张“说明与统计”sheet 汇总各实际采用模型的实例/模型/判定分布，之后每个实际被采用模型各一张明细 sheet，信息量与原单模型报告一致，不再按模型拆文件。多模型报告 6 个 Sheet，明细含需求原文、详细 ICD 信息及实际采用来源；人读版报告不改变任何判定结果，只对不一致条目的文字做整理。评审提示词为自然语言正文注入各裁判实际调用模型名（provider 返回模型优先，否则冻结配置模型），结构化 provider 字段保持实例标识；标签 role 按冻结 roles["labeler"] 链依实例顺序回退（默认仅 deepseek）。叙述润色按冻结角色链记录真实成功、失败尝试及回退，不把失败模型显示为实际生成者；全部失败时使用确定性事实文本。F3-05 后端在不改写旧任务和旧工作簿的前提下，为带冻结快照的新任务原子发布输出清单、生成仅含实际采用实例的中性报告并提供动态下载；显式模拟运行在普通结果中明确标注“模拟”，合成计数不冒充真实调用。回退、保守或失败的规则文字不写入新普通报告的分析说明，真实模型生成/缓存文字与真实评审意见保留；管理员按需只读诊断单独投影，不进入普通响应或报告。

## 10. 任务状态

系统应记录分析任务的基本状态。

| 状态          | 含义           |
| ----------- | ------------ |
| `pending`   | 任务已创建 / 已排队，尚未被 Worker 领取执行 |
| `running`   | 任务正在处理       |
| `completed` | 任务处理完成       |
| `failed`    | 任务处理失败       |
| `interrupted` | 执行进程中断（API / Worker 重启、崩溃），可续跑或放弃 |
| `canceled`  | 用户终止；可续跑或放弃，不是终态 |
| `abandoned` | 用户放弃；终态，不删除文件 |

任务完成后，用户可查看结果并下载输出文档。

### 10.1 跨进程执行与恢复（Celery 模式）

生产部署（`JOB_EXECUTOR=celery`）下，API 进程与 Worker 进程分离，任务状态以任务目录的 `job.json`（manifest）为唯一权威：

1. **创建**：API 保存输入 → 写 manifest（`pending`）→ 业务用户按账号串行判定：账号空闲立即投递 Redis 队列，否则写入账号 FIFO 队列（manifest `user_queue_waiting=true`，不投递 Celery）→ 返回；Worker 领取后翻为 `running`，任务结束后自动推进同账号下一个排队任务；
2. **执行**：Worker 子进程调用反向管线，进度写入 manifest，每 30 秒向 Redis 写心跳；日志写 `job.log`；
3. **取消 / 强制终止 / 放弃**：API 把控制意图写入 Redis 控制面，Worker 在检查点读取并在收尾时写 manifest；强制终止额外向 Worker 发送 revoke（SIGKILL）；
4. **失联判定**：API 侧巡检线程每 60 秒检查活跃任务，心跳超过 300 秒未更新时按控制意图收尾（`canceled` / `abandoned`），无意图则 `interrupted`；Redis 不可达时不做判断；
5. **重启**：API 重启后已投递 Redis 的排队任务保持 `pending`（消息仍在），账号队列中等待的任务保持 `pending`（`user_queue_waiting=true`），启动扫描后自动推进每个账号的队首且后台每 10 秒兜底巡检；运行中任务按心跳判断是否仍然存活；Worker 结束任务、reaper 收尾失联任务或任务被终止 / 放弃时都会自动推进同账号下一个排队任务；已中断任务可 `resume`（新 `run_token` 重新投递或进入账号队列，旧队列消息被 Worker 丢弃）或 `abandon`；
6. **长任务**：Celery 消息可见性超时设为 30 天，覆盖 24 小时+ 任务；`worker_max_tasks_per_child=1`，每个任务结束后重建子进程，避免长任务间内存累积。
7. **任务内动态并发（ADR-012）**：Celery 模式下反向管线 Step 2 / 4 / 5 / 5.5 / 5.6 的 case 并发由全局每模型预算 40 公平分配（单任务保底 2、上限 10），运行中随活跃任务数重分配；全局硬闸限制在飞 case ≤40。inline 模式仍用固定 `REVERSE_CASE_CONCURRENCY` / `REVERSE_LABEL_CONCURRENCY`。
8. **冻结 Step 4 的进程内池与跨进程边界（F3-04）**：同一 Python 进程内多个任务复用同一个共享裁判执行池及准入状态，各任务只绑定自己的冻结模型／角色限额、请求与生效容量及账本；后续任务请求不同线程数时复用既有物理池，按实际容量收紧并告警，不另建池或静默扩容。Celery 子进程仍由外层 ADR-012 的任务额度与租约约束；冻结路径的目录级诊断、提交后取消转换与恢复复用不改变上述跨进程职责。

inline 模式（pytest / 回滚）继续使用 `job_scheduler.py` 进程内线程池，状态只存内存，进程重启后 `pending` / `running` 一律标记为 `interrupted`；同一调度器对 `serialize_per_user=true` 的业务用户任务按账号串行、FIFO 释放，管理员任务仍受全局 `MAX_CONCURRENT_JOBS` 限制。

## 11. 关键约束

1. **输入只解析一次**：HLROutput / EoICDOutput 一次解析后供后续步骤复用。
2. **mock_models 显式标识**：ADR-001 D5。`/result.mock_models` 与 `/status.mock_models` 都返回当前实际 mock 的 provider 列表。
3. **JSON 中间产物不暴露**：ADR-001 D7。7 类 JSON 仅落盘，不通过 API 下载；唯一例外：`reverse_matches.json` 按用户要求开放**只读查看**（历史结果页新标签页内联渲染，非下载，见 `docs/architecture/api.md` 14.4）。
4. **env 保存/恢复**：V4 runner 后台线程在进入时备份 `JUDGE_PROVIDERS` 与 `USE_MOCK_LLM`，`try/finally` 按 None/赋值恢复。
5. **追溯表预筛选（可选）**：仅 `enable_traceability_prefilter=true` 时走 `matching/traceability.py`，否则 `_match_reverse_with_trace` 跳过。
6. **降级保护**：Step 4 的 `_judge_with_degradation()` 在每 case 前过滤 unhealthy provider，已熔断的 provider 不再发起 HTTP 调用。任务提交受信号量限流（`DEGRADATION_MAX_INFLIGHT`，默认 6），超限任务在 submit 前阻塞等待。超时的 provider 先补 error judgment 占位而不中断 case，任务本体转入后台线程池。Step 4.5 在总预算（`DEGRADATION_DRAIN_BUDGET`，默认 300s）内统一 join，drain 任务数受上限约束（`DEGRADATION_DRAIN_MAX_TASKS`，默认 60），超限任务被 cancel（未执行的取消，已执行的结果丢弃）。迟到的有效结果替换占位后进入 Step 5 共识。Step 4 失败兜底（JSON 解析失败 / API 错误 / 重试耗尽）统一归一为 `coverage_status="error"`。Step 5 的 `_apply_degradation_review()` 对 Review Agent 输出做后处理，不修改 `review_judgments()` 本身；Step 5.6 复查后重新应用降级约束。降级 star cap 与 5 星体系一致（0 存活 → 1★、1 存活 → ≤1★、2 存活 → ≤2★，3 存活不限）。
7. **RPDU refine 后处理（可选 Step 3.5）**：仅 RPDU profile 启用（`profile.profile_id == "rpdu" and not no_refine`）。`refine/runner.run_pipeline_refined_stage()` 重建完整 ICD Block 索引后做无关过滤 + 精确补采 + 同义词补采，覆盖写盘 `reverse_matches.json` 后重建 cases。`refine=False` 或 `no_refine=True` 时跳过此步，行为与 refine 引入前字节一致；其他 profile（AMS/FGMC/HSCU）行为字节不变。
8. **执行层不写死在路由**：任务投递、Worker 执行、控制面与失联巡检统一在 `backend/app/execution/`；`api/v4/*` 只调用其接口。Celery 模式只接入反向管线，正向入口保留但后端返回 503（ADR-008）。上传按 50MB/文件、200MB/请求限额流式落盘。

## 12. 异常处理

| 阶段 | 异常类型 | 失败后果 | 用户可观察 |
| --- | --- | --- | --- |
| Step 1 解析 | `parser` 抛异常 | `job.status = failed` | `/api/v4/jobs/{id}/result` 返 409，`message` 含异常摘要 |
| Step 2 HLR 标注 | DeepSeek API 错误 / 解析失败 | label 退化为空 + `errors: [...]` 累计 | `/api/v4/jobs/{id}/result.errors` 数组；UI 标注 `部分 HLR 标签缺失` |
| Step 3 反向匹配 | 反向匹配抛异常 | `job.status = failed` | 同 Step 1 |
| Step 3.5 RPDU refine | `filter_matched_blocks` 抛异常 / HLR 标签数据缺失 | refine 阶段失败 → `job.status = failed`；`refine=False` 路径不被影响 | 同 Step 1 |
| Step 4 多智能体 | 3 provider 全失败 | 各 provider judgment 归一为 `error`，Step 5 后 0 存活强制 1★ + no_consensus + 待确认 | `status_distribution` 出现 待确认；`degradation.review_star_capped_count` 递增 |
| Step 5 Review 共识 | Review 失败 | `consensus_results.json` 中 `summary: {"all_failed": true}` | `mock_models` 仅含失败 provider |
| Step 5.5 低星复查（1★/2★） | 单 provider 复查 API 失败 | 该 provider 标记为 `error`，其余 provider 继续；最终以已有结果计 | re_review_results.json 中该 provider 为 `error` 状态，不阻断其他 provider |
| Step 5.5 error provider | 原始 judgment 中 coverage_status="error" | 该 provider 不发起 LLM 调用，保留 error 状态 | degradation 统计 surviving provider 时正确排除 |
| Step 5.6 部分共识重跑 | 共识重跑失败 | 该 case 保持 Step 5 原结果 | 仅影响 re_reviewed_ids 中的失败条目 |
| Step 5.6 降级 | 存活 provider ≤ 2 | 星级受硬上限约束（0 个存活强制 1★，1 个 ≤1★，2 个 ≤2★），agreement 可能被覆盖为 single_source / no_consensus | `degradation.review_star_capped_count` 递增 |
| Step 6 报告生成 | 报告写盘失败 | `outputs.<key>` 某项为 false | `/result.outputs` 部分 false |
| Step 6 人读版报告 | 单条润色调用失败 / 返回非法 JSON / 命中评审术语 | 该条回退 `inconsistent_attributes[].detail` 规则文字，其余条目继续；整份报告仍生成 | 报告内标注“规则生成”条数 |
| Step 6 人读版报告 | 报告数据组装或 xlsx 写盘失败 | 不影响已有 5 类产物；`analysis_xlsx` 为 false | `/result.outputs.analysis_xlsx` 为 false |
| Step 4 降级超时 | 单 case 超时（t2+120s 或 300s 兜底） | 超时 provider 先得 TIMEOUT error judgment，任务转后台；drain 上限（`drain_max_tasks`）内任务保留等待 join，超限任务 cancel；Step 4.5 预算内返回的有效结果替换占位 | `degradation.total_case_timeouts` 递增；迟到有效结果使 `degradation.drained_late_count` 递增 |
| Step 4 降级熔断 | NETWORK 连续 3 次 / TIMEOUT 连续 5 次 / AUTH 1 次 | 该 provider 被标记 unhealthy，后续 case 跳过；软错误只计数不熔断 | `degradation.provider_status` 显示 unhealthy，`provider_stats` 记录分类计数 |
| Step 4 全部 unhealthy | 所有 provider 均熔断 | `AllProvidersUnhealthyError` → job FAILED | `/result` 返 409 |

## 13. 流程变更原则

- 增加 / 删除 / 修改 stage 须同步更新本节；
- 新增 stage 须有 ADR；
- 流程变更后应同步更新本文档。
