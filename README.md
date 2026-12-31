# ICD工具原型Ver4.1

ICD工具原型Ver4.1是一个面向EoICD源文件和软件高层需求（HLR）文件的智能化差异分析与需求生成工具。对外部署显示名称为 **EoICD和软件高层需求一致性智能检查工具(受控)**。

当前工具运行版本为 **V4.1**，提供两个方向的智能化分析：

- **反向（HLR→EoICD）可追溯性分析**：从软件高层需求（HLR）出发，验证每条 HLR 需求是否能在 EoICD 接口定义中找到对应项（即 HLR 到 EoICD 的可追溯性），从而表明 HLR 是否覆盖了对应的 EoICD 条目，通过 DeepSeek / MiniMax / Qwen 三模型并行裁判 + Review Agent 共识复核，输出条目化清单和一致性分析报告。
- **正向（EoICD→HLR）完整性分析**：从 EoICD 源文件出发，检查每个业务对象（业务信号/字段）是否在 HLR 正文中被对应描述，用于识别"漏写"；由多 judge（判官模型）各自独立执行并聚合共识（含仲裁复核），输出正向完整性分析报告与明细。

早期 V3.0 代码已移除（见 [ADR-002](docs/decisions/ADR-002-移除V3.md)）。

## 1. 主要功能

- **用户登录与账号隔离**：用户名 + 密码登录，账号由管理员创建、重置密码、锁定 / 解锁、软删除，不开放自注册；普通用户只能查看、下载、继续、终止、放弃自己的任务与结果（历史删除仅管理员），管理员可管理全部账号的任务与历史。账号保存在 MongoDB，任务与产物仍落本地任务目录（详见 [ADR-007](docs/decisions/ADR-007-用户登录与账号隔离.md)）。
- **三员分立与授权审批**：业务用户 / 系统管理员 / 授权管理员 / 审计管理员四种互斥角色。系统管理员的账号与组织机构写操作（新建、修改、重置密码、锁定 / 解锁、角色、密级、删除、组织增删改）提交变更工单，由授权管理员审批后生效；工单可查看、撤回、驳回与撤销，密码重置不可撤销。授权管理员仅能审批并只读查看审计管理员的登录 / 操作日志；审计管理员只能进入审计中心。新增组织机构树、用户密级（公开 / 普通商密）与用户软删除（信息保留、用户名不可复用）（详见 [ADR-011](docs/decisions/ADR-011-三员分立与授权审批.md)）。
- **审计中心**：审计管理员可查看业务用户、系统管理员与授权管理员的登录日志、操作日志，以及 API 容器、Worker 容器、任务进程的内存 / CPU 与 Redis 队列、依赖健康、最近 1 小时趋势；系统管理员不能进入审计中心。日志信息项含时间、IP、客户端、操作人 / 角色、模块、动作、类型、内容、结果、对象、详情与耗时，代码值统一翻译为中文，支持按信息项组合查询与中文关键词检索（详见 [ADR-010](docs/decisions/ADR-010-审计管理员与审计日志.md)）。
- **使用说明帮助弹层**：登录后顶栏提供「使用说明」按钮，按章节展示使用说明全文；支持目录锚点跳转、Esc / 点击遮罩关闭和移动端全屏，内容构建期静态打包、按需加载。
- **文件密级与输入文件下载**：正确性 / 完整性两个上传页的 HLR、EoICD 发布 / 订阅方与每张追溯表逐个选择密级（公开 / 普通商密），正确性页的其他支撑材料同样逐个选择；强制手选并随任务保存。管理员可在历史结果页下载上传的原始输入文件与支撑材料，普通用户只能访问自己任务的产物。
- **HLR→EoICD 可追溯性分析**：从软件高层需求（HLR）出发，逐条验证每条 HLR 需求是否能在 EoICD 接口定义中找到对应项，从而判断 HLR 到 EoICD 的追溯与覆盖情况。
- **输入解析与 HLR 标注**：解析 HLR 需求文件（Word / Excel）和 EoICD PubSub Excel，得到结构化的 HLR 需求列表与 EoICD 接口清单；用 DeepSeek 为每条 HLR 需求标注总线类型、Label 号、关联设备、信号关键词，作为匹配线索。
- **反向匹配（含追溯表预筛选）**：根据标注线索为每条 HLR 需求寻找最可能对应的 EoICD 接口定义（Block）；支持上传追溯表预先缩小匹配范围，匹配失败时自动回退到全量匹配。
- **三模型裁判与共识评分**：DeepSeek / MiniMax / Qwen 三模型并行独立判定，Review Agent 综合复核并给出 1-3★ 星级评分。
- **多维度报告输出**：输出条目化清单（.xlsx）和单模型/多模型一致性分析报告（.xlsx，6 个 Sheet），含需求原文、详细 ICD 信息与分状态标红。
- **EoICD→HLR 完整性分析（漏写检测）**：从 EoICD 源文件出发，逐个检查业务对象（业务信号/字段）是否在 HLR 正文中被对应描述；由多个判官模型（judge）各自完整执行正向检查，结果按信号对齐聚合（多数投票 + 共识 + 星级），分歧处由仲裁模型复核，每个对象判定为 已落实 / 部分落实 / 未落实（其余归入「不一致」，需人工判断）。
- **正向报告与明细输出**：输出正向一致性多模型共识分析报告（.docx：一致性分析总结 + 判定/星级分布 + 处置建议 + 分析明细）与 Excel 明细（.xlsx：一致性分析总结 + 汇总页 + 按判定分类分表）。
- **任务进度看板**：处理页以阶段轨道、条目进度矩阵、关键数据、复核结果分布和实时动态展示反向 / 正向任务；条目数超过 240 时矩阵按段聚合，错误页支持复制诊断信息和下载运行日志。
- **并发与稳定性**：业务用户同一时刻最多真正运行 1 个任务，但可连续提交多个任务进入账号 FIFO 队列，前一个结束后自动开始下一个（ADR-018，修订 ADR-013）；管理员不做每账号限制。反向管线在 20 个 Worker 子进程内按全局每模型预算 40 动态分配 case 并发（单任务保底 2、上限 10），并用 Redis case 租约限制在飞 case（ADR-012）。LLM 传输支持 SSE 流式、分类熔断 / 半开恢复、总预算与 per-case 预算；`LLM_STREAM` 默认关闭，需按网关能力开启。

## 2. 输入输出

### 输入

| 文件 | 格式 | 说明 |
|------|------|------|
| HLR 需求文件 | .docx / .xlsx | **必填**；反向管线支持 Word 需求表与 Excel 需求清单（Excel 按表头定位字段，映射复用各控制器 profile；其他系统通过自定义表格样式手动标注），正向管线支持 .docx 与 .xlsx 扁平需求清单 |
| EoICD Publisher Excel | .xlsx | 与 Subscriber 二选一，发送侧接口定义 |
| EoICD Subscriber Excel | .xlsx | 与 Publisher 二选一，接收侧接口定义 |
| 追溯 Excel | .xlsx | 选填（0-N 个），设备需求（ERD）→HLR / 设备需求（ERD）→ICD 追溯表 |

> 每个上传文件都需单独选择密级（公开 / 普通商密），密级随任务参数保存，并在历史列表和结果页按文件展示。

> 正向完整性分析复用上述 HLR 需求文件 + EoICD Pub/Sub 作为输入；启用"追溯范围分析"时上传 0-N 张追溯表即可（AMS 约 2 张 / EPS 4 层链约 3 张），张数与类型由正向树按表头自动识别，接口不做成对约束。

### 输出

> 反向新任务的对外文件由该任务的发布清单决定：实际被采用的实例与已生成的报告决定文件数量、标签和动态文件名，缺失项不创建空壳。默认候选全部被采用且分析报告可用时保留下表六个文件名及布局；旧任务文件名与内容不改写。普通结果、历史列表与报告的中性展示只呈现“模型采用情况”，不展示调用失败、回退原因或管理员诊断；仅系统管理员可从已完成的正确性任务历史条目显式打开独立的“管理员诊断”弹层，按需查看角色观测、失败或未记录状态及逐需求采用情况，它不属于普通历史或报告内容。显式模拟任务统一标注“模拟”，不冒充真实调用。

| 输出文件（旧任务及默认完整产出命名） | 内容说明 |
|------|------|
| `EoICD条目化清单.xlsx` | 把 EoICD PubSub Excel 中嵌套的接口信号（HL 高层 / DP 数据点 / RP 接收参数）解析、整理成的结构化条目清单 |
| `EoICD与SWHLR单模型差异分析报告_DeepSeek.xlsx` | DeepSeek 单独判定的结果：每条 HLR 需求是否在 EoICD 中找到对应接口、两者是否一致；6 个 Sheet（说明与统计 / 汇总 / 不一致 / 待确认 / 已覆盖 / 无匹配），含需求原文与详细 ICD 信息，不一致点同时在需求原文与分析摘要中标红 |
| `EoICD与SWHLR单模型差异分析报告_MiniMax.xlsx` | MiniMax 单独判定的结果（内容同上） |
| `EoICD与SWHLR单模型差异分析报告_Qwen.xlsx` | Qwen 单独判定的结果（内容同上） |
| `EoICD与SWHLR多模型差异分析报告.xlsx` | 汇总实际采用模型的判定并给出中性采用情况，经 Review Agent 复核后给出最终结论与 1-5★ 星级评分；同样 6 个 Sheet，含不一致属性、具体分析、共识与星级列 |
| `EoICD与SWHLR不一致问题清单.xlsx` | 人读版逐条分析：只列判定为"不一致"的条目，固定六列——需求编号 / 对应需求原文 / ICD信息 / 差异类型 / 不一致点 / 分析；ICD 信息按 EoICD 块与关键属性分组，不一致点按条目 / 依据分段留空行；底部附通用的「ICD信息路径说明」；不一致点用红色加粗标出，便于人工对照复查。旧任务保留既有润色/规则回退内容；新普通报告只保留真实模型生成或缓存文字，未提供模型分析时统一使用固定中性说明 |
| `EoICD至HLR正向完整性分析报告.docx` | 正向一致性多模型共识分析报告：一致性分析总结（判定分布 + 星级分布 + 处置建议）与按判定分组的分析明细（不一致属性、共识、星级、分析摘要） |
| `EoICD至HLR正向完整性分析明细.xlsx` | 正向一致性分析明细：一致性分析总结 + 汇总页 + 按判定（不一致 / 未落实 / 部分落实 / 已落实 / 覆盖缺口）分类的分工作表 |

> **报告含义**：本工具的核心是判断"每条 HLR 软件需求，是否能在 EoICD 接口定义中找到对应的接口"（即 HLR 到 EoICD 的可追溯性）。"一致性"指的就是"HLR 需求与 EoICD 接口定义之间是否对应、对应得是否一致"。单模型报告来自对应实际被采用实例的独立判断，多模型报告综合实际采用模型的共识结论与可靠度评分；采用项数按需求计数、同一需求可为多个模型采用，单个模型的采用条数不是调用次数，也不能把各模型条数相加当作需求总数。无实际采用模型的需求按保守结论处理并单独计数。

## 3. 处理流程

```text
反向可追溯性分析（HLR→EoICD）：
上传文件 → 解析输入 → HLR 需求标注 → 反向匹配（找对应接口）
         → 多模型裁判判定（是否对应一致） → 共识复核 → 生成报告
```

1. **解析输入**：读取 HLR 需求文件（Word 提取"软件需求"章节的每条需求；Excel 按 Sheet 表头提取需求清单）和 EoICD PubSub Excel（提取接口信号），整理成结构化的"HLR 需求列表"和"EoICD 接口清单"。
2. **HLR 需求标注**：用 DeepSeek 为每条 HLR 需求自动标注关键信息（总线类型、Label 号、关联设备、信号关键词），作为后续匹配的线索。
3. **反向匹配**：根据标注线索，为每条 HLR 需求在 EoICD 接口清单中寻找最可能对应的接口定义（Block），得到候选匹配结果。
4. **多模型裁判判定**：任务启动时冻结实际配置的候选实例（默认部署通常为 DeepSeek / MiniMax / Qwen），各实例分别独立判断"每条 HLR 需求是否在 EoICD 中找到了正确对应的接口，且两者描述（数据类型、方向、范围等）是否一致"。只有实际返回并通过校验的合格判断才被采用；管理员可在模型设置页调整实际声明的可用实例标识与受支持的思考模式，设置仅影响之后新建并启动的任务。
5. **共识复核**：由 Review Agent 汇总每条需求实际采用模型的结论，对分歧处复核，给出最终判定和 1-5★ 星级（星级代表判定结果的可靠程度）。成功裁判数量越少，星级上限越保守；K=0 时保守待确认，不调用评审。
6. **生成报告**：默认候选全部被实际采用且分析可用时整理成 6 份 xlsx（条目化清单、3 份单模型差异分析报告、多模型差异分析报告、只含不一致条目的人读版分析报告）；动态新任务只为实际采用实例和自己的已发布产物生成文件，结果页与历史以清单展示实际可用的预览与下载。

正向完整性分析（EoICD→HLR）流程：

```text
上传文件 → 解析输入（阶段1 共享） → 多 judge 并行判定 → 共识复核（仲裁 + 复查） → 生成报告
```

1. **解析输入**：读取 HLR 需求文件（.docx / .xlsx）与 EoICD PubSub Excel；按系统类型（`controller_profile`：ams/eps/fgmc/hscu，空 = 按文件名自动识别）确定项目配置；阶段1 的 EoICD 数据处理（确定性、无 AI）在整轮只执行一次，产物复制给各 judge 复用。
2. **多 judge 并行判定**：每个 judge 一次完整正向检查运行（阶段2/3/4），在独立子进程与独立工作区中并行执行、互不干扰；软超时 judge 不立即 kill（后台线程补收），超过硬上限由 watchdog 终止并记入 judge 有效性。
3. **共识复核**：各 judge 结果按信号对齐聚合（多数投票 + 共识 + 星级），分歧处由仲裁模型（固定 DeepSeek）做第二裁决，再做 peer-aware 复查。
4. **生成报告**：输出 Word 报告与 Excel 明细，整理为两个固定交付名。

正向流程的「输入只解析一次」落在阶段1 共享：整轮只跑一次、产物 copy 给各 judge。

详细流程说明见 [`docs/project/workflow.md`](docs/project/workflow.md)。

## 4. 快速开始

### 4.1 环境要求

- Docker ≥ 24.0 + Docker Compose ≥ v2.26
- DeepSeek API Key（真实模式必填）
- MiniMax / Qwen API Key（可选，未配置时需从 `JUDGE_PROVIDERS` 中移除，否则报错）

### 4.2 配置

在项目根目录创建 `backend/.env`（复制 `backend/.env.example` 后按需填写）。

#### 方式一：Mock 模式（无需 API Key，开箱即用）

```bash
USE_MOCK_LLM=1
```

此模式下所有模型走本地 mock，无需任何 API Key，可快速验证完整流程。

#### 方式二：真实模式（以只接入 DeepSeek 为例）

```bash
USE_MOCK_LLM=0
DEEPSEEK_API_KEY=sk-xxxxxxxx
JUDGE_PROVIDERS=deepseek
```

> **重要**：`.env.example` 中的 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL` 等字段**不要留空值**。留空会覆盖代码默认值（`https://api.deepseek.com` / `deepseek-v4-flash`），导致 `Invalid URL: No scheme supplied` 报错。要么删除这些行，要么填写正确值。

如需同时接入 MiniMax / Qwen，补充对应 Key 并更新 `JUDGE_PROVIDERS`：

```bash
MINIMAX_API_KEY=sk-xxxxxxxx
QWEN_API_KEY=sk-xxxxxxxx
JUDGE_PROVIDERS=deepseek,minimax,qwen
```

> **规则**：`JUDGE_PROVIDERS` 中列出的每个模型都必须有对应 API Key，否则任务会报错。配了几个模型，就只写几个模型名。

#### 认证配置与初始管理员（必填）

本版起登录是硬依赖，`backend/.env` 还必须配置：

```bash
MONGO_URL=mongodb://127.0.0.1:27017/icd
AUTH_JWT_SECRET=<至少 32 字符的随机串>
ICD_ADMIN_USERNAME=<初始管理员用户名>
ICD_ADMIN_PASSWORD=<初始管理员密码，至少 8 位>
ICD_AUTHORIZER_USERNAME=<初始授权管理员用户名>
ICD_AUTHORIZER_PASSWORD=<初始授权管理员密码，至少 8 位>
```

- `MONGO_URL` 仅在本机直接用 uvicorn 连宿主 Mongo 时使用；用 compose 启动时由编排注入 `mongodb://mongo:27017/icd`，无需在 `.env` 中写。
- `AUTH_JWT_SECRET` 缺失或短于 32 字符时后端拒绝启动；不得使用示例值上线。
- 首次启动且用户集合为空时，用 `ICD_ADMIN_USERNAME` / `ICD_ADMIN_PASSWORD` 创建初始管理员；未配置且用户集合为空 → 后端启动失败。用户集合非空后，这两个变量不再生效，不会重置已有账号。
- `ICD_AUTHORIZER_*` 用于播种**初始授权管理员**：启动时若不存在活跃授权管理员则创建（对已有部署升级同样生效）。未配置时只打印告警，不阻断启动，但系统管理员的账号 / 组织写操作将停留在待审批，直到配置或由其他授权管理员创建。
- 首次登录后建议在管理员页面重置一次初始密码；唯一管理员忘记密码时按 `部署说明.md` 的 `mongosh` 命令手工恢复。
- 内网 HTTP 默认 `AUTH_COOKIE_SECURE=0`；启用 TLS 后改为 `1`。Cookie 名、有效期等其余变量见 `backend/.env.example`。

### 4.3 启动

在项目根目录中启动（先单独拉起 MongoDB 账号库，再构建并启动后端 / 前端）：

```bash
docker compose up -d mongo
docker compose up -d --build
```

该命令启动 `redis`（任务队列 + 控制面）、`mongo`（账号库）、`backend`（API + 前端页面）、`worker`（Celery，默认 20 个并行子进程执行反向分析）以及本地开发用的 `frontend`。首次构建后 Worker 拉起 20 个子进程需要数秒，可用下面的命令确认：

```bash
docker compose logs worker | grep concurrency   # 期望：concurrency: 20 (prefork)
```

并发数与内存上限可用环境变量调整：`ICD_WORKER_CONCURRENCY`（Worker 子进程数，默认 20）、`ICD_WORKER_MEM_LIMIT`（默认 10g）。反向管线在 Worker 内按 `ICD_LLM_CONCURRENCY_BUDGET`（全局每模型预算，默认 40）动态分配 case 并发，单任务保底 2、上限由 `ICD_CASE_SLOT_CAP` 控制（默认 10）；`ICD_DYNAMIC_CONCURRENCY` 默认开启。业务用户同一时刻最多 1 个 `pending` / `running` 任务，管理员不限。20 路并行的内存预算与服务器部署步骤见 `部署说明.md` §5.4。

> 当前 `docker-compose.yml` / `docker-compose.server.yml` 默认设置 `FORWARD_PIPELINE_ENABLED=0`，正向完整性入口返回 503；本版服务器交付以反向可追溯性分析为主。正向能力保留在代码与本地运行路径中，启用前需确认执行方式与队列配置。

> MongoDB 是登录、账号管理、组织机构与审批的硬依赖：`mongo` 未就绪时后端不会启动。账号、组织与变更工单保存在命名卷 `mongo_data`，容器重建不丢；备份与恢复见 `部署说明.md`。

> **桌面版**：Windows 桌面打包（PyInstaller 单目录）本阶段**暂停交付**，只保证内网服务器 Docker 部署（见 [ADR-007](docs/decisions/ADR-007-用户登录与账号隔离.md)）。

### 4.4 访问

| 地址 | 说明 |
|------|------|
| `http://localhost:3000` | 前端界面（未登录会跳转登录页） |
| `http://localhost:8000/api/v4/health` | 后端健康检查（含 MongoDB 状态） |

首次访问使用 `ICD_ADMIN_USERNAME` / `ICD_ADMIN_PASSWORD` 配置的初始管理员登录；登录后可在「用户管理」提交创建账号申请，角色可选业务用户 / 系统管理员 / 授权管理员 / 审计管理员，经授权管理员审批后生效。普通账号只能看到自己的任务与历史，管理员可看到全部任务与历史并管理账号与组织机构；授权管理员登录后直接进入授权审批页；审计管理员登录后直接进入审计中心，只能查看日志与系统运行状态。

### 4.5 使用演示

启动完成后，打开 `http://localhost:3000`，按以下步骤操作。以下截图取自 V4.1 实际界面（反向分析示例）。

#### 步骤 0：登录

首次访问会跳转登录页，使用 `ICD_ADMIN_USERNAME` / `ICD_ADMIN_PASSWORD` 配置的初始管理员登录；账号由管理员统一创建，不开放自注册。普通账号看不到「模型设置」「用户管理」以及历史删除等管理员入口。

![登录页](docs/images/v4.1/01-login.png)

#### 步骤 1：选择分析类型

登录后进入工具入口页，提供「正确性分析」与「完整性分析」两个入口。当前服务器部署默认只启用反向（正确性）分析；完整性分析入口保留，但提交会返回 503。页面右上角显示后端服务连接状态。

![工具入口](docs/images/v4.1/02-landing.png)

#### 步骤 2：上传文件

在“文件上传”卡片中，按需上传三类文件：

| 文件 | 必填性 | 说明 |
|------|------|------|
| HLR 需求文件 | 必填 | 软件高层需求文件（反向 / 正向均支持 .docx / .xlsx；Excel 按 Sheet 表头解析） |
| EoICD Publisher Excel | 与 Subscriber 至少填一 | 发送侧接口定义（.xlsx/.xls） |
| EoICD Subscriber Excel | 与 Publisher 至少填一 | 接收侧接口定义（.xlsx/.xls） |
| 追溯表 | 选填（0-N 个） | 设备需求（ERD）→HLR / 设备需求（ERD）→ICD 追溯表，可多选 |

> 每个上传文件都需要单独选择密级（公开 / 普通商密）：HLR、Publisher、Subscriber、每张追溯表，以及正确性页的其他支撑材料；未选择时前端不允许提交。

点击文件条目可在右侧“文件预览”卡片查看内容；点击文件旁的 ✕ 可移除已选文件。

![上传文件与逐文件密级](docs/images/v4.1/03-upload.png)

#### 步骤 3：开始处理

点击底部“开始处理”按钮。若未上传 HLR 需求文件、Publisher/Subscriber 均未填写，或有文件未选择密级，前端会弹窗提示。进入“文件处理”页面后，以结构化任务进度看板展示阶段轨道、条目进度矩阵、关键数据、复核结果分布与实时动态；反向任务对应六步流程（解析文件 → HLR 标注 → 反向匹配 → 多模型裁判 → 共识复核 → 报告生成）。业务用户同一账号同时只运行 1 个任务；处理中页面可点击“新建任务”继续提交，后续任务自动排入账号队列，前一个任务结束后自动开始下一个。

![任务进度看板](docs/images/v4.1/04-progress.png)

#### 步骤 4：查看结果与下载

处理完成后自动进入"查看结果"页面，包含三部分：

1. **统计卡片与星级评价分布**：EoICD 条目数、HLR 需求数，以及已覆盖 / 不一致 / 待确认 / 无匹配的数量分布，1-3★ 星级分布与平均星级。

   ![结果统计与星级分布](docs/images/v4.1/05-result-summary.png)

2. **EoICD 条目化清单与多模型差异分析报告预览**：展示条目化需求 Excel 清单和三模型差异分析报告的预览。

   ![结果预览](docs/images/v4.1/06-result-preview.png)

3. **下载输出文档**：点击下方下载卡片即可下载对应产物（条目化清单 XLSX、三份单模型分析报告、多模型共识报告）。

   ![下载输出文档](docs/images/v4.1/07-result-download.png)

处理完成后如需再次分析，点击"处理新文件"按钮即可回到上传界面重新开始。

#### 步骤 5：历史结果、输入文件下载与使用说明

「历史结果」页保留服务器上的全部分析结果，可按任务重新下载产物、匹配中间产物与运行日志，也可勾选后删除以释放磁盘。管理员在历史结果页还能通过「上传文件」「支撑材料」菜单下载原始输入文件与附件。

![历史结果与输入文件下载](docs/images/v4.1/08-history.png)

顶栏「使用说明」按章节展示 V4.1 使用说明全文，支持目录锚点跳转、Esc / 点击遮罩关闭。

![使用说明](docs/images/v4.1/09-usage-guide.png)

## 5. 工程结构

```text
icd-tool-prototype/
├── frontend/                     # 前端工程
│   ├── src/                      #   源代码
│   │   ├── api/                  #     后端 API 调用封装
│   │   ├── auth/                 #     登录状态与路由守卫
│   │   ├── components/           #     页面组件（progress/ 进度看板、audit/ 审计）
│   │   ├── content/              #     构建期静态内容（使用说明）
│   │   ├── hooks/                #     任务轮询等 hooks
│   │   ├── pages/                #     页面级组件
│   │   ├── styles/               #     全局与组件样式
│   │   ├── utils/                #     工具函数
│   │   ├── App.tsx               #     应用入口
│   │   └── types.ts              #     TypeScript 类型定义
│   ├── Dockerfile
│   └── package.json
├── backend/                      # 后端工程
│   ├── app/
│   │   ├── api/v4/               # V4 API 路由（router / schemas / runner / coverage / jobs / outputs）
│   │   ├── execution/            # Celery 执行层（任务、控制面、动态额度、reaper、指标）
│   │   ├── auth/                 # 登录 / 账号管理 / 角色 / 任务归属校验（MongoDB 账号库）
│   │   ├── approval/             # 授权审批（change_requests 工单 / 四眼 / 乐观锁 / 撤销）
│   │   ├── orgs/                 # 组织机构（树形 / 软删除 / 成员归属 / 审批操作）
│   │   ├── audit/                # 审计日志与运行监控（audit_logs 集合 / 异步写入 / 系统运行状态）
│   │   ├── forward/              # 正向适配层（配置构建 / MOCK 服务 / 子进程执行 / 产物收集；编排与翻译，零业务算法）
│   │   ├── v4/                   # V4 反向业务模块
│   │   │   ├── comparison/       #   多模型裁判 + Review Agent 共识 + 一星复查 + 报告生成
│   │   │   ├── concurrency.py    #   任务内并行调度与额度感知
│   │   │   ├── degradation/      #   多智能体降级保护（超时、熔断、星级降级）
│   │   │   ├── matching/         #   反向匹配（HLR 标注、信号画像、Block 聚合）
│   │   │   ├── llm/              #   LLM 抽象层（DeepSeek / MiniMax / Qwen Client + Mock）
│   │   │   ├── doc_generators/   #   条目化 / 单模型 / 多模型 / 不一致分析 xlsx
│   │   │   ├── parsers/          #   EoICD PubSub Excel + HLR Word/Excel 解析
│   │   │   ├── profiles/         #   控制器 profile（ams/eps/fgmc/hscu/rpdu/fsecu/generic）
│   │   │   ├── refine/           #   Block 过滤与匹配结果细化
│   │   │   ├── traceability/     #   追溯表预筛选
│   │   │   └── prompts/          #   V4 Prompt 文本资产
│   │   ├── job_manager.py        # 内存任务状态管理（JobStatus / Job / JobManager）
│   │   ├── task_quota.py         # 按账号执行串行策略（ADR-018 修订 ADR-013）
│   │   ├── task_queue.py         # 业务用户账号 FIFO 队列与自动推进（ADR-018）
│   │   └── main.py               # FastAPI 入口（thin shell，仅 CORS + 路由装载）
│   ├── forward/                  # 正向多 judge 一致性管线原样代码树（唯一事实源；每任务整树复制到 <job_dir>/forward/ 运行）
│   ├── output/                   # 运行时输出文件（v4/{job_id}/）
│   ├── Dockerfile
│   ├── requirements.txt
│   └── .env.example
├── docs/                         # 正式工程文档
│   ├── project/                  #   项目范围与流程说明
│   ├── architecture/             #   架构与 API 设计
│   ├── development/              #   开发纪要与问题记录
│   └── decisions/                #   重大技术决策（ADR）
├── .github/                      # GitHub Issue 模板与 PR 模板
├── .claude/                      # Claude Code 规则
├── docker-compose.yml
├── docker-compose.server.yml
├── 部署说明.md
├── 更新说明.md
├── CLAUDE.md
├── CHANGELOG.md
├── LICENSE.md
└── README.md
```

详细架构说明见 [`docs/architecture/current-architecture.md`](docs/architecture/current-architecture.md)。

## 6. 文档索引

| 文档 | 说明 |
|------|------|
| `CLAUDE.md` | Claude Code 工作入口和项目规则 |
| `CHANGELOG.md` | 版本级变更记录 |
| `部署说明.md` | Docker 部署、升级、备份与恢复 |
| `更新说明.md` | 当前交付包的部署层变化与升级步骤 |
| `LICENSE.md` | ICD工具使用许可协议 |
| `docs/project/scope.md` | 项目范围、输入输出边界、V4 能力说明 |
| `docs/project/workflow.md` | 业务流程、各阶段输入输出 |
| `docs/architecture/current-architecture.md` | 软件架构、模块职责 |
| `docs/architecture/api.md` | API 接口定义 |
| `docs/decisions/ADR-001-V4后端接入策略.md` | V4 后端工程化集成关键决策（Partially Superseded） |
| `docs/decisions/ADR-002-移除V3.md` | 移除 V3 旧版代码决策 |
| `docs/decisions/ADR-007-用户登录与账号隔离.md` | 登录、账号隔离与任务归属决策 |
| `docs/decisions/ADR-008-Celery-Redis任务执行层.md` | Celery + Redis 任务执行层决策 |
| `docs/decisions/ADR-009-会话吊销与Token版本号.md` | 重置密码 / 禁用账号立即吊销会话 |
| `docs/decisions/ADR-010-审计管理员与审计日志.md` | 审计管理员角色、审计日志与运行监控决策 |
| `docs/decisions/ADR-011-三员分立与授权审批.md` | 授权管理员、变更工单、组织机构与用户密级决策 |
| `docs/decisions/ADR-012-反向管线动态并发与全局额度.md` | 反向 case 动态并发与全局额度决策 |
| `docs/decisions/ADR-013-按账号任务并发限制.md` | 业务用户任务并发配额决策（已由 ADR-018 修订为排队） |
| `docs/decisions/ADR-018-业务用户任务排队与串行执行.md` | 业务用户账号 FIFO 排队与串行执行决策 |
| `docs/development/development-log.md` | 开发纪要 |
| `docs/development/debug-log.md` | 问题排查记录 |
| `.claude/rules/context-rules.md` | Claude Code 上下文读取规则 |
| `.claude/rules/debug-rules.md` | Claude Code 调试规则 |
| `.claude/rules/documentation-rules.md` | Claude Code 文档更新规则 |

## 7. 技术栈

| 层级 | 技术 |
|------|------|
| 前端 | React、TypeScript、mammoth、xlsx、lucide-react |
| 后端框架 | Python、FastAPI、Pydantic |
| 文件处理 | openpyxl、python-docx、PyYAML、python-dotenv |
| AI/LLM | DeepSeek、MiniMax、Qwen / DashScope |
| 任务执行 | Celery（prefork，默认 20 并发）+ Redis（队列 + 跨进程控制面） |
| 并发控制 | Redis case 租约 + 全局每模型预算（ADR-012）、按账号任务串行与 FIFO 排队（ADR-018） |
| LLM 传输 | OpenAI 兼容 HTTP / 可选 SSE 流式、分类熔断与半开恢复 |
| 账号库 / 审批 / 审计日志 | MongoDB 7.0（独立容器，存账号、组织机构、变更工单与 `audit_logs`；任务与产物仍落本地任务目录） |
| 运行监控 | psutil + Redis 短期指标（cgroup 内存 / CPU、任务进程、1 小时趋势） |
| 部署 | Docker Compose（redis / backend / worker / mongo 四服务） |

## 8. 当前阶段

工程处于 ICD 工具 4.1 试运行与交付验证阶段。

- **V4.0**：已完成 HLR→EoICD 可追溯性分析全流程（6 步），三模型并行裁判 + 星级评分共识，输出 5 份产物。DeepSeek 为必填（同时用于 HLR 标注和 Review Agent），MiniMax / Qwen 为可选（未配置时从 `JUDGE_PROVIDERS` 中移除即可）。
- **V4.1 正向完整性分析**：已完成 EoICD→HLR 完整性分析全流程（多 judge 一致性管线：阶段1 共享解析 → 各 judge 并行判定 → 共识复核（仲裁 + 复查）→ 生成报告），输出 1 份 Word 报告 + 1 份 Excel 明细。
- **V4.1 试运行增强**：反向支持 Excel 需求清单与自定义 HLR 表格样式；上传文件逐个密级；历史结果页管理员可下载上传的原始输入文件；新增使用说明帮助弹层与结构化任务进度看板；业务用户按账号串行与任务 FIFO 排队（ADR-018，修订 ADR-013）；反向动态并发与全局额度（ADR-012）；LLM 传输支持可选 SSE 流式、分类熔断 / 半开恢复、总预算与 per-case 预算。
- **用户登录与账号隔离（阶段 A）**：已完成登录、账号管理、任务归属与访问隔离，MongoDB 作为独立账号库随交付包部署。任务与产物不入库（阶段 B 后续设计）；Windows 桌面打包本阶段暂停交付（见 [ADR-007](docs/decisions/ADR-007-用户登录与账号隔离.md)）。
- **审计管理员与审计中心（ADR-010）**：已完成审计管理员角色、登录 / 操作审计（中文词表 + 组合查询）、容器与任务级运行监控（纯 SVG / CSS 图表）。审计日志永久保留，v1 不提供删除与导出；不做宿主机级监控。
- **三员分立与授权审批（ADR-011）**：已完成四角色互斥、账号与组织机构写操作审批闭环（提交 / 通过 / 驳回 / 撤回 / 撤销）、用户密级、用户软删除与组织机构树。四角色为系统内置，不提供运行期角色增删改、角色权限与菜单权限配置；密级仅记录展示，不参与访问控制。
- **当前服务器交付配置**：`docker-compose.server.yml` 默认 `FORWARD_PIPELINE_ENABLED=0`，对外仅开放反向可追溯性分析；正向完整性分析代码保留，启用前需确认执行方式与队列配置。
- **前端**：默认使用 V4.1 界面（含登录页、用户管理、组织机构、授权审批、审计中心与审计管理员日志页，以及使用说明弹层和任务进度看板）。
- **版本记录**：版本级变更见 [CHANGELOG.md](CHANGELOG.md)。
- **V3.0 旧版代码**：已移除（见 [ADR-002](docs/decisions/ADR-002-移除V3.md)）。

## 9. 贡献者

**中航机载系统有限公司：** 谭家鑫、戴晨洪、王田、刘雨龙

## 10. 许可协议

本项目及相关文档版权归 **中航机载系统有限公司** 所有，并依据《ICD工具使用许可协议》进行分发和使用。
完整许可条款请参阅 [`LICENSE.md`](LICENSE.md)

## 11. 开发约定

本项目采用 GitHub Repo + GitHub Projects + Claude Code 的轻量化敏捷开发方式。

### 11.1 基本原则

1. `main` 分支保持稳定；
2. 每个明确任务通过 Issue 跟踪；
3. 重要功能开发使用独立分支；
4. 大功能开发前先形成计划；
5. Debug 任务先定位问题，再进行最小修改；
6. 工程事实源以 `CLAUDE.md` 和 `docs/` 下文档为准；
7. Claude Code 不得主动创建分支、push、创建/合并 PR、关闭 Issue 或修改 Project 看板状态（由用户手动完成）。

### 11.2 分支命名约定

推荐分支命名格式如下：

```text
类型/issue编号-任务简述
```

常用类型包括：

```text
docs/      文档任务
feature/   功能开发
fix/       问题修复
chore/     工程杂项
refactor/  重构
```

示例：

```text
docs/issue-2-project-docs
feature/issue-3-minimal-skeleton
feature/issue-4-end-to-end-prototype
fix/issue-12-upload-error
```

### 11.3 Issue 与 PR 关联

PR 描述中可以使用以下语法关联或关闭 Issue：

```text
Closes #2
Related to #3
Part of #4
```

使用规则：

1. 当该 PR 完整满足某个 Issue 的验收标准时，可以使用 `Closes #编号`；
2. 当该 PR 只与某个 Issue 相关，但尚未完成验收时，应使用 `Related to #编号`；
3. 当该 PR 只完成某个 Issue 的一部分时，应使用 `Part of #编号`；
4. 不得关闭尚未验收通过的 Issue。

## 12. 版本与发布

当前版本为 **V4.1**，版本级变更见 [CHANGELOG.md](CHANGELOG.md)。GitHub Release 标签与构建产物以仓库 Releases 页面为准。

---

© 2026 ICD工具开发团队
<br/>
© 中航机载系统有限公司 版权所有。AVIC Airborne Systems Co., Ltd. All rights reserved.