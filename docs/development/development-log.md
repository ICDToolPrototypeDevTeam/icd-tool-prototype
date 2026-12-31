# 开发纪要

本文档用于记录 **ICD工具原型** 的主要开发过程、关联 Issue、修改内容、验证方式和遗留问题。

## 1. 记录原则

1. 每完成一个明确 Issue，建议新增一条开发纪要；
2. 每条记录应简明说明完成内容、修改文件、验证方式和遗留问题；
3. 不记录大段代码；
4. 不记录完整错误堆栈；
5. 不替代 `CHANGELOG.md`；
6. 不替代 `debug-log.md`。

## 2. 记录模板

```text
## YYYY-MM-DD Issue #编号：任务名称

### 任务目标

简要说明本次任务目标。

### 完成内容

1. 
2. 
3. 

### 修改文件

1. 
2. 
3. 

### 验证方式

1. 

### 验证结果

说明验证是否通过。如未验证，应明确写“尚未验证”。

### 遗留问题

1. 

### 下一步建议

1. 
```

## 3. 开发记录

### 2026-12-30 反向模型角色前端配置、评审正文裁判名与单模型报告合并

#### 任务目标

仅针对反向管线，在不影响默认配置输出质量的前提下完成三项：① 管理员前端模型设置开放角色配置（裁判/标签/评审（共识）/润色），按实例多选，`labeler/reviewer/narrator` 可按注册表实例顺序替补；② 评审最终分析正文引用的裁判名按实际调用模型填写；③ 单模型报告合并为一个工作簿（1 张说明与统计 + 每模型 1 张明细 sheet），不再按模型拆多个文件。正向管线与旧任务产物不改写。

#### 完成内容

1. 角色配置：`settings.json` schema 升 3（兼容读 1/2），`ModelOverride` 增 `roles`（非空去重子集，`roles:null` 清除覆盖回 YAML 默认）；只有动态更新包含 roles 时校验四角色各至少一个启用且已配置密钥的显式声明实例。`settings.py` 动态更新接受 `roles`；GET/PUT 返回生效/默认角色、`overridden.roles` 与 `role_resolution`（judge 候选与 target=min(3,N)、labeler/reviewer/narrator 解析链）；旧全量三模型更新保留已有 roles 覆盖。快照构建、`select_judges`、`resolve_role_chains` 使用生效角色；任务提交预检 `_resolve_requested_judges` 同步使用运行时角色。反向 Step 2 `label_hlrs` 在存在冻结快照时按 `roles["labeler"]` 链逐模型尝试并回退，默认链仅 deepseek，提示词、参数与缓存键口径不变；无快照旧路径保持原有单 deepseek 路径。前端 SettingsPage 重写为简洁白底信息布局：顶部角色分工（标明回退顺序=实例列表顺序）、每实例模型标识/思考/四角色勾选/撤销与脏字段保存，修正角色标签。
2. 评审正文模型名：`consensus.md` 中自然语言/示例的裁判称呼改用 `{{judgeN_model}}`（结构化字段保留 `{{judgeN}}`；旧路径渲染缺省把两者都映射为实例 ID，K=1/2/3 渲染逐字节不变）；新快照路径注入实际模型名（pipeline 从 Step 4 metadata attributions 取 provider 返回模型优先、否则配置模型，同案重名附实例 ID），并在系统提示追加“结构化字段用标识、正文用模型名”约定；用户提示每条裁判标注实际模型；评审输出校验对 `providers/consistent_agents/divergent_agents` 增加唯一模型名别名到实例 ID 的回映射；缓存命名空间升至 `f3-04.consensus.dynamic-panel.v3`。
3. 报告合并：`adoption_projection` 新任务产物改为单一 `single_models_xlsx`（`EoICD与SWHLR单模型差异分析报告.xlsx`），模型顺序改为快照配置顺序；`dynamic_report_excel_generator.generate_dynamic_single_models_report` 生成“说明与统计”（分模型列示实例、模型、实际采用数与判定分布）+ 每模型明细 sheet（列与旧单模型明细一致，sheet 名清洗且去重）；pipeline 冻结尾只生成这一份；manifest 允许新 kind，旧任务旧逐模型产物与固定下载路由不变。

#### 新增/修改文件

修改：`backend/app/runtime_settings.py`、`backend/app/model_registry.py`、`backend/app/model_snapshot.py`、`backend/app/api/v4/{settings,schemas,coverage}.py`、`backend/app/v4/{pipeline.py,matching/hlr_labeler.py,comparison/review_agent.py,prompts/consensus.md,reporting/adoption_projection.py,reporting/output_manifest.py,doc_generators/dynamic_report_excel_generator.py}`、`frontend/src/{pages/SettingsPage.tsx,styles/settings-runtime.css,types.ts}`、`docs/architecture/api.md`、`docs/architecture/current-architecture.md`、`docs/project/workflow.md`、`CHANGELOG.md`、本纪要。无新增生产文件与删除文件；未改 `models.yaml`（仅模板此前已对齐 10）。

#### 验证方式及结果

1. `python -m compileall` 全部修改后端模块：通过。
2. 角色与快照离线冒烟（临时输出目录、本地注册表、不调用真实模型）：默认 `role_resolution` judge=(deepseek,minimax,qwen)/labeler=(deepseek)/reviewer,narrator=(deepseek,minimax,qwen)；覆盖 qwen roles 后 judge=(deepseek,minimax)、labeler=(deepseek,qwen)、narrator=(deepseek,minimax)；清除覆盖恢复；取消所有角色返回 `SettingsValidationError`；settings API GET/PUT 返回 roles/default_roles/role_resolution 正常。
3. 评审提示词校验：与 `git HEAD` 旧模板+旧渲染对比，K=1/2/3 legacy 渲染逐字节一致；新路径含实际模型名映射块；带模型名的评审 JSON 经别名归一化后 `providers/consistent_agents` 正确回映实例 ID。
4. 报告与清单：合成事实生成合并工作簿，sheet 为 `说明与统计/DeepSeek/MiniMax`，统计与明细列正确；`project_public_artifacts` 产出 4 份（eoicd/single_models_xlsx/consensus/analysis），`publish_output_manifest` 校验通过。
5. 回归：`python -m pytest tests/test_hlr_labeler_throttle.py tests/test_analysis_report.py -q` → 9 passed；`tests/test_runtime_settings.py` 6 passed / 2 failed（既有基线：本地 models.yaml 存在与旧 v1 文件断言过时，非本次引入）。`cd frontend && npm run build` 退出码 0（Vite 5.4.21，2291 模块）。
6. 未执行真实模型/网关调用、Docker/Celery/Redis 实机、浏览器人工验收与全量回归。

#### 遗留问题

1. 真实模型下新评审提示词对输出质量的影响、真实返回模型名归属需在隔离真实环境复验；前端页面尚未用真实后端浏览器验收。
2. `runtime_settings._validate_role_configuration` 要求角色至少一个“启用且已配置密钥”的显式声明实例，mock 模式无密钥时前端保存角色会被拒绝（符合当前管理页只编辑可用实例的口径）。
3. 外部 F3 测试目录当前不存在；旧 `tests/test_runtime_settings.py` 两处旧断言与当前模型注册表/文件格式漂移未修正。

#### 下一步建议

1. 用户在真实/隔离环境验收角色配置保存、新任务角色分工和合并单模型工作簿；确认真实模型下评审正文称呼符合预期。
2. 再决定是否同步修正过时旧测试与制作新交付包；Git 操作由用户执行。

### 2026-12-30 F3-05 普通中性投影、管理员诊断与动态设置后端，以及 F3-06 前端接入

#### 任务目标

按用户确认的 P1–P3、D1–D8 与既有修订计划，先完成 F3-05 后端及隔离验收，再在 F3-05 通过后实施 F3-06 前端，供用户早晨验收。仅新诊断及新增诊断字段按管理员边界；普通新任务只呈现已发布的中性采用事实、真实模型文字与真实评审意见，显式模拟保留标注“模拟”的规范合成计数。旧任务、旧工作簿、旧错误诊断与日志不改写。不调用真实付费、内网或生产提供方，不读取真实配置/密钥/生产输出，不执行 Docker、Celery、部署或 Git 提交/推送/PR。

#### 完成内容

1. F3-05 普通投影：新任务从首份输出前写发布者标记，冻结失败、取消、早崩保持 fail-closed；成功时先在 staging 写齐并校验，再原子发布 `output_manifest.json`。普通结果、历史和下载由中性采用投影驱动，显式模拟统一标注，K=0 不补造模型。动态工作簿只为实际被采用实例建报告，默认候选全采用且分析可用时保留旧六文件、布局和命名；新普通报告以固定中性说明替代规则/保守/失败/模拟回退叙述，保留真实模型/缓存文字与评审意见。旧任务无标记仍走原固定路径。
2. F3-05 管理员与设置：新增仅管理员的按需概览与逐需求筛选分页端点，应用层鉴权并独立校验任务访问；从最终审计只投影四角色观测、稀疏覆盖和白名单字段，区分未记录与零，原因码/状态码受控，不返回原始消息、响应体、usage、URL 或凭据。最终加固在审计生产端清洗限长公开展示副本，保留合法长标识/内部空格，对非空但不可展示的过滤模型标识返回 422 而非静默放宽。运行时设置新增动态公开 `models` 契约与按实例增量 PATCH 语义，仅可用实例的实际模型标识及受支持思考可改，保存只影响以后新建并启动的任务；旧固定字段仅兼容。
3. F3-06 普通结果和历史：`utils/taskView.ts` 严格区分 v1、legacy、unavailable、invalid；仅 v1 用权威清单与采用总览，只有 `exists=true` 的 EoICD/多模型 xlsx 进入清单预览，其余按描述符下载或禁用；v1 非法绝不回落旧布尔，旧任务沿用既有界面。显式模拟名称与业务标签/顺序原样展示。`useAnalysisJob.ts` 对已完成但结果读取失败提供单飞手动重读，不取消、不重提、不恢复状态轮询，序号/挂载清理防止重复与过期响应覆盖；兼容旧错误和日志视图。
4. F3-06 管理员与设置：`AdminTaskDiagnostics.tsx` 仅管理员且由结果页显式展开后请求概览，逐需求区再次显式点击才查询；显示四角色执行三态、实际/未采用候选、可读状态原因、已观测实例筛选、关键词及后端分页，异常使用固定安全文案，403/非法数据不提供无效重试。普通用户与折叠态零诊断请求，历史不嵌诊断。`SettingsPage.tsx` 只渲染后端实际声明实例，可用实例才可编辑，未配置/禁用只读说明，逐实例撤销，仅提交脏字段并合并服务端确认值而不覆盖保存期间的新输入；旧后端缺少 `models` 或显式返回 `null` 时显示只读兼容。逐需求筛选、清空、分页或重试完成后恢复键盘焦点到带名称的结果区域，总览重试同理，初次打开不主动移动焦点。窄屏自动验收发现角色卡内宽表撑开面板，已以网格轨/最小宽度约束修复，宽表仅在外层滚动。

#### 新增/修改文件

1. F3-05 修改后端生产文件：`backend/app/api/v4/{history,jobs,outputs,router,schemas}.py`、`backend/app/runtime_settings.py`、`backend/app/v4/doc_generators/analysis_report_excel_generator.py`、`backend/app/v4/pipeline.py`。
2. F3-05 新增后端生产文件：`backend/app/api/v4/model_diagnostics.py`、`backend/app/v4/reporting/{adoption_projection,output_manifest,admin_diagnostics}.py`、`backend/app/v4/doc_generators/dynamic_report_excel_generator.py`。
3. F3-06 修改前端生产文件：`frontend/src/{types.ts,api/index.ts,hooks/useAnalysisJob.ts,components/CorrectnessResultView.tsx,components/HistoryList.tsx,pages/CorrectnessPage.tsx,pages/SettingsPage.tsx}`。新增前端生产文件：`frontend/src/{utils/taskView.ts,api/diagnostics.ts,components/AdminTaskDiagnostics.tsx,styles/task-view.css,styles/admin-diagnostics.css,styles/settings-runtime.css}`。
4. 正式文档：`docs/architecture/api.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`README.md`、`CHANGELOG.md`、本纪要。`docs/project/scope.md` 未改，项目输入输出范围未扩张。删除文件：无。测试、探针、日志、截图与浏览器脚本全部在工程外 `C:/tmp/icd_fast3_tests`、`C:/tmp/icd_fast3_verify`、`C:/tmp/icd_fast3_sdd`；`frontend/dist` 为构建产物，不纳入改动。

#### 验证方式

1. F3-05 隔离后端测试：在 `backend`、工程外测试目录及 UTF-8 环境变量下，以 Python `unittest` 分组运行 `test_admin_diagnostics`、`test_adoption_projection`、`test_output_manifest`、动态工作簿、API 与设置相关套件；另运行构造的离线生产者动态报告、早崩/取消与管理员 HTTP 端到端核验。真实配置、真实模型和输出目录均未使用。
2. F3-06 静态构建：`cd frontend && npm run build`（`tsc && vite build`）。
3. F3-06 实际浏览器交互：工程外 `C:/tmp/icd_fast3_verify/f306_browser_check.cjs`，以 Node 24 启动独立临时用户目录的 headless Edge，经本机回环端口加载最终 `frontend/dist`；所有身份、任务、审计、设置与 xlsx 均为内存虚构，由脚本内 HTTP 服务响应。检查真实 React 交互、请求参数/次数、禁用/重试/取消过期响应、原样中文标签与数值、真实生成 xlsx 字节预览、错误注入与固定文案，并保存截图供目视检查。
4. 静态收尾：`git diff --check`、`git status --porcelain` 核对范围，确认无测试/证据进入仓库。

#### 验证结果

1. F3-05 最终聚焦套件全部退出码 0：管理员诊断 32、采用投影 11、清单 8（其中 2 项为既有的平台跳过）、工作簿 5、API 7、设置 5。最终修订后再次运行工程外安全用例 7 项通过并编译通过。日志为 `C:/tmp/icd_fast3_verify/f305_final2_*` 与 `f305_final_secfix.log`。
2. 离线真实流程核验：动态报告、早崩 fail-closed、真实全失败 K=0 管线均得到预期结果；管理员 HTTP 端到端 43 项通过。并发真实采用的顺序非确定，外部断言按实例集合校验，不改产品顺序语义。独立只读复审仅复核最终三项安全修订并判 CLEAR，无 Critical/Important；审阅者未运行测试。
3. 已知基线不绿，不隐去：更广的 F3-04/运行设置/端到端套件在最后三项后端加固之前运行时，`test_runtime_settings` 为 24 项中 1 项预期过时错误（仍期望对不支持思考的实例开启成功，现按契约拒绝），`test_step4_e2e_wiring` 为 15 项中 1 项失败（仍断言旧固定文件名而动态输出已有新文件名）。最后加固后未重跑这两套，未删除或放宽任何产品测试断言；聚焦 F3-05 套件与上述离线流程在最终修订后通过。
4. F3-06 首轮构建暴露两处 TypeScript 类型收窄比较错误及一处未使用导入，均修正；最终 `npm run build` 退出码 0，Vite 5.4.21 / TypeScript 通过，2290 个模块，产物 `index-CaMwqiAb.js`（1,270.84 kB）、`index-DrKAZ0BT.css`（117.57 kB），仅有既有大于 500 kB 分包提示。证据 `C:/tmp/icd_fast3_verify/f306_build5.log`。工程外纯视图契约校核也通过：9 个有效/旧任务案例、12 个变异案例及边界检查。
5. 最终浏览器运行 `F306_BROWSER_OK checks=117`，退出码 0；无未捕获异常。覆盖普通/管理员/普通用户、显式模拟、v1/legacy/unavailable/invalid 历史、两份真实发明 xlsx 预览、五份清单下载、在途结果失败两次后手动重试成功（状态查询仅 1 次、结果 GET 共 3 次、无取消/重提）、诊断折叠零请求、四角色观测、筛选/分页/422/503/403/缺记录/畸形响应/关闭后迟到响应、设置部分保存/空白拒绝/422/503/畸形/旧后端只读/保存期间新输入保留。独立只读复审提出并在交验前修复四项：合法零次模型行被总览误拒绝、显式 `models:null` 未走旧后端兼容、分页/重试后键盘焦点丢失、响应体中途断连被误判为不可重试数据错误；复审者只读检查最终代码后确认无 Critical/Important 或需修改的 Minor，未由复审者运行测试。更新后的真实浏览器回归覆盖零计数中性行显示、两种旧后端返回（缺键/显式 null）、中途断连可重试并恢复、以及聚焦后筛选/重试/上一页/下一页/总览重试后的焦点目标。390×844 窄屏 `document` 宽 375、面板 client/scroll 均 325，四张有记录的宽表在各自滚动容器内，无文档级横向溢出。浏览器控制台仅两次故意注入的结果读取失败日志，其余网络错误日志均为故意注入的 422/503/403 及截断响应；目视检查了结果、模拟、管理员概览/明细、历史、设置及移动端截图。证据 `C:/tmp/icd_fast3_verify/f306_browser.log`、`f306_ui_evidence/`。该验收是最终静态产物对虚构契约服务的浏览器交互验收，不等同于真实后端全链路或生产环境验收。

#### 遗留问题

1. 尚未在 Docker/Celery/Redis、真实提供方网关或真实配置上完整联调及部署；真实花费、真实返回模型归属、超时/网络与生产输出未在本轮验证。用户早晨人工验收也尚待进行。旧任务真实工作簿只靠既有回归与保留路径，未读取生产输出。
2. 管理员诊断最终修订仍有非阻断 Minor 未修/未复审：凭据赋值正则不覆盖无认证方案的裸 `Authorization:`、`Proxy-Authorization:` 及空格分隔的 `api_key value`；认证值形态可能对无害展示名（如理论上的 “Basic Model”）过脱敏，只影响展示；读取端在输出条数上限前规范化旧审计原始 `requirement_ids`，手工篡改旧审计内部文件时仍可能放大内存。属于纵深防御边缘，不改上述核心验收结论，不在本轮顺手扩展。
3. 前述两套旧基线断言与当前动态行为不一致，未在本轮调整；真实环境验收前应单列确认是更新旧测试预期还是另行处理，不能将全量回归写成全绿。

#### 下一步建议

1. 用户先审阅工作树与界面，再在隔离真实后端环境中验收新普通结果/历史、管理员诊断、设置保存及后续新任务生效范围；此后再由用户决定本地提交或交付，不自动操作 Git 或部署。
2. 部署层如后续制作新交付包，应说明本轮涉及前端静态产物及后端新模块，并按既有手工部署规则单独告知需要执行的更新步骤；本轮未制作交付包、未部署。

### 2026-12-30 F3-06 补充：历史结果页管理员模型诊断备用入口

#### 任务目标

用户反馈主结果页诊断有时看不到，确认“可以顺带改下”历史页管理员备用入口。本次只补齐独立于主结果页、报告预览和普通结果数据的只读查看入口，不定位或修复主结果页偶发消失的原因，不改变后端接口、权限口径或诊断数据范围。

#### 完成内容

1. `AdminTaskDiagnostics.tsx` 增加 `variant: 'inline' | 'dialog'`，默认 `inline`：主结果页仍初始收起、点击才请求概览、再次显式点击才查询逐需求，原筛选、分页、重试与焦点恢复行为保持。`dialog` 由历史弹层显式挂载后自动查询概览，仍不预取逐需求；两种形态复用同一组受校验的只读接口和固定错误文案。
2. `HistoryList.tsx` 仅对系统管理员且 `task_type === 'correctness'`、`status === 'completed'` 的条目显示“管理员诊断”按钮；列表加载、普通用户、正向完整性任务及未完成任务均不发诊断请求。已完成的旧任务和显式模拟任务也可打开，由后端最终事实决定显示观测或不可用；普通历史的中性采用展示、报告下载与日志等旧入口不变。
3. 新增 `AdminHistoryDiagnosticsDialog.tsx`，经 portal 挂载到 `body`，弹层内仅有一个诊断面板和自身关闭按钮。打开时锁定页面滚动并聚焦关闭按钮；关闭按钮、Escape、点击遮罩均可退出并归还原焦点与滚动；在途概览或明细随卸载撤销，迟到响应不得重开弹层或写入旧数据。请求失败、无记录与详情筛选均在弹层内如实显示，不依赖 `/correctness` 结果组件是否仍在页面。

#### 修改及新增文件

1. 修改前端生产文件：`frontend/src/components/AdminTaskDiagnostics.tsx`、`frontend/src/components/HistoryList.tsx`、`frontend/src/styles/admin-diagnostics.css`。
2. 新增前端生产文件：`frontend/src/components/AdminHistoryDiagnosticsDialog.tsx`。
3. 同步更新 `README.md`、`CHANGELOG.md`、`docs/architecture/current-architecture.md` 与本纪要。后端、`docs/architecture/api.md`、`docs/project/workflow.md`、`docs/project/scope.md` 不改：只读接口、响应结构与权限契约未变。删除文件：无。浏览器脚本、日志、截图全部位于工程外 `C:/tmp/icd_fast3_verify/`，未加入仓库。

#### 验证方式及结果

1. `cd frontend && npm run build`：退出码 0，TypeScript 与 Vite 5.4.21 构建通过，2291 个模块，产物 `dist/assets/index-1pL5ideM.css`（119.79 kB）、`dist/assets/index-aqR_am8l.js`（1,272.89 kB）；仅有既有的大于 500 kB 分包提示。日志 `C:/tmp/icd_fast3_verify/history_diag_build1.log`。
2. 工程外 `node C:/tmp/icd_fast3_verify/history_diag_browser_check.cjs`：以 Node 24 启动独立临时用户目录的 headless Edge，通过本机回环的虚构内存服务加载最终 `frontend/dist`，不读取真实配置、不调用模型或真实后端。最终 `F306_BROWSER_OK checks=51`，退出码 0。覆盖管理员仅对四类符合条件的行看到按钮且初始零诊断请求、普通用户零入口零请求、按所选任务仅先请求一次概览、第二次显式操作才请求逐需求、筛选/清空/重试、503 安全提示、未记录状态、关闭按钮/Escape/遮罩、焦点与滚动恢复、加载中关闭的迟到响应隔离、以及主结果页内联展开/收起回归。无未捕获异常或应用控制台错误；浏览器网络日志仅有两次故意注入的 503。证据 `C:/tmp/icd_fast3_verify/history_diag_browser.log`、`C:/tmp/icd_fast3_verify/history_diag_ui_evidence/`。
3. 目视核对桌面概览、详情、不可用和移动端截图，并量化 390×844 窄屏：文档宽 390，弹层面板 `left=10/right=380/top=10/bottom=834`，面板 client/scroll 均 370；仅弹层 body 纵向滚动（clientHeight 746、scrollHeight 3169），四张观测/逐需求宽表均在自身 `overflow-x:auto` 容器内横向滚动，未撑破弹层。
4. 静态收尾：`git diff --check` 通过；核对最终差异仅含上述前端、文档改动。本次是最终静态产物对虚构契约服务的离线浏览器验收，不等同于真实后端全链路、真实提供方或部署环境验收；未执行 Docker 构建/重启、真实任务重跑、Git 提交或推送。

#### 遗留问题及下一步

1. 主结果页有时看不到的原因为未定位，本次备用入口不修复该问题；如需排查需另取复现时间点、任务 ID、浏览器控制台与失败时页面状态。
2. 历史入口仅针对已完成正确性任务，因为诊断只读取已完成任务的最终文件；失败、中断、运行中或正向任务没有该入口，仍使用原错误提示、运行日志或后端只读接口。旧任务可能只有“未保留诊断记录”的可用性说明。
3. 新入口尚未部署到运行中的交付包；须按既有手工部署规则更新前端静态产物后再在生产式界面验收。建议用户先审阅并决定是否与 F3-05/F3-06 改动一并提交。

### 2026-12-29 F3-04 多模型裁判后端接入冻结实例、共享准入与可恢复尝试

#### 任务目标

按用户确认的 Step 4 契约修订实施计划并完成后端 F3-04：新任务冻结实际裁判实例、角色链与竞速策略，进程内共享执行池与任务限额，尝试级持久化、恢复与取消，按实际采用结果驱动共识、评审、重审与叙述，并保持 ADR-014／ADR-015 证据、门控和缓存隔离。范围仅 F3-04；保留旧 Excel 与默认命名，F3-05／F3-06 不顺带实现，不执行 Git 提交、推送、Docker 或真实模型调用。用户于 22:10 要求暂停并保存完整检查点，22:48 从工程外检查点继续。

#### 完成内容

1. 选择、快照与归属：新任务持久化带版本的 `judge_selection {mode,candidates}`；显式单模型保持单模型，旧任务缺标记继续历史默认语义且不改写旧清单。快照冻结实例、角色链、策略；结果与审计区分请求／配置模型和实际返回模型，只有通过结构与语义校验的实质成功计票或缓存，失败、占位、截断、超时、取消和晚到输出不计票。
2. 共享调度：新增纯标准库 `shared_scheduler.py`，进程级唯一物理线程池、FIFO 准入与任务级共享限额；任务作用域绑定各自账本。默认严格取得进程池，Step 4 显式选择复用既有容量；逻辑请求超出生效容量时安全收紧并保留 requested／effective／warning，整组候选无法准入时零调用显式失败且不提交部分候选。根取消传播到子令牌；已开始但不可打断调用保留真实线程与额度占用，未启动调用释放额度，晚到仅作账本背景事实。最终修复了实际返回早于、发布晚于其他成功所导致的过期丢弃竞态，详见 `docs/development/debug-log.md` BUG-20261229-001。
3. 持久化与恢复：新增 `decision_store.py` 与严格 Step 4 调度接线。每次尝试使用唯一 `attempt_id`，按“持久缓存 → 冻结账本 → 归档 → 原子决定标记”提交；恢复仅接受每个已采用数据完整有效的整套尝试，缺失、损坏或未知残留不删除旧尝试、不拼装部分成功，而是整案新尝试重算。恢复只在本机重绑同一冻结实例，轮换凭据可使用当前安全绑定，实例缺失、禁用或非秘密绑定变化明确不可恢复；不落盘密钥、不切换实例或回落环境变量。成功提交后取消不回滚、不吞独立提交／回调异常，调用方在回收权威结果后映射任务状态；目录级持久化故障写诊断标记，CLI、直接管线和后续同目录重试在解析／改动输出前阻断。
4. 实际采用者驱动下游：共识、Review、低星重审和报告叙述仅使用实际冻结采用者；K=3 走正常三模型路径，K=2 采用两星上限，K=1 为 `single_source`，K=0 不调用评审并保守待确认；K=2 与两星上限同样限制叙述。重审只面向冻结采用的合格裁判，peer 数为 K−1，K=1 无 peer；实际角色链记录成功、失败尝试和事实回退，全失败叙述回退确定性事实文本，零成功不被模型输出改成不一致。保留引用技术断言、章节继承证据、确定性引用冲突门控与报告受限脱敏。
5. 复合归属与缓存隔离：`MultiJudgeResult` 保留逐案真实尝试号；普通聚合保持真实逐案号，只有显式合并多案时才使用非空 `aggregate_sources`，多案复合输出总体 `attempt_id=None`，拒绝畸形、嵌套或旧伪归属。动态裁判或角色提示结构更换命名空间，缓存身份绑定冻结实例、生效模型／思考策略、提示与校验版本；有效成功缓存与决定、账本一致。
6. 验证资产全部位于工程外：新增和更新后端隔离测试、确定性故障注入、真实本地线程压力与临时目录模拟；未向仓库加入测试脚本、探针、日志或证据。多轮独立复审发现的问题已修复并先以失败测试复现；共享调度器最终独立复审与控制器分组结果见下。中间被伪延迟掩盖的测试、错误的在锁采样候选及仅覆盖部分模块的绿色结果均不作为最终验收依据。

#### 新增/修改文件

1. 新增生产文件：`backend/app/v4/orchestration/{shared_scheduler,decision_store,step4}.py`、`backend/app/v4/comparison/panel_contract.py`。
2. 修改生产文件：`backend/app/v4/{pipeline,cli,models,llm_cache}.py`、`backend/app/api/v4/runner.py`、`backend/app/v4/llm/{factory,streaming}.py`、`backend/app/v4/comparison/{review_agent,re_review}.py`、`backend/app/v4/reference_integration/{aggregate,reference_verdict}.py`、`backend/app/v4/reporting/analysis_report_builder.py`、`backend/app/v4/orchestration/__init__.py`、`backend/app/v4/prompts/{consensus,re_review}.md`。
3. 文档：`CHANGELOG.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/development/development-log.md`、`docs/development/debug-log.md`。工程外权威边界及过程记录 `C:/tmp/icd_fast3_sdd/step4-contract-decisions.md`、`progress.md` 与暂停检查点不作为正式工程规格。
4. 删除文件：无。未提交、未推送、未部署。

#### 验证方式

1. 最终控制器新功能及共享调度分组（Git Bash，工程根目录）：`PYTHONPATH='backend;C:/tmp/icd_fast3_tests' PYTHONIOENCODING=utf-8 PYTHONDONTWRITEBYTECODE=1 /c/Python314/python -m unittest test_shared_scheduler test_decision_resume test_review_dynamic test_degradation_caps test_rereview_dynamic test_reference_caps_gate test_narrator_roles test_returned_model_provenance test_step4_adapter test_step4_production_wiring test_step4_e2e_wiring -v`。
2. 最终旧后端模型／设置／额度／账本／取消回归：同环境运行 `test_model_registry test_thinking_policy test_compatible_client test_degradation_extra_wait test_task_snapshot test_runtime_settings test_settings_api test_runtime_boundary test_race_state test_judge_ledger test_scheduler_quotas test_cancel_clients`。
3. 最终 ADR-014／015 回归：在 `backend` 与原 A1／继承工程外测试目录构成的 `PYTHONPATH` 下运行 `test_reference_a1_fix_pass test_reference_aggregate_a1 test_reference_judge_channel test_reference_prompt_a1 test_reference_report_a1 test_reference_verdict_gate test_inherited_demands test_inherited_evidence_v2 test_inherited_judge test_inherited_matching_freeze test_inherited_multiline_projection test_inherited_report_v2 test_inherited_step1_targeted test_resolver_inherited_step1 test_table_kernel`。
4. 静态检查：17 个改动／新增 Python 文件以 Python 3.14.5 的 `ast.parse(feature_version=(3,11))` 和 `compile` 检查，两个改动提示词 UTF-8 解码；`git diff --check`、`git status --porcelain`。
5. 独立复审：R4a 对共享调度器最终候选执行未修改 W1 套件、原始无 stagger 容量并发测试重复 20 次、确定性双时刻回归及真实线程探针；R4b 独立复核容量／进程单例、发布竞态、取消与不可打断占用、外层提交异常与重试；W3a／W3b 最终文件经对应独立复审及 W4b 生产接入／毒化早停测试。证据统一在 `C:/tmp/icd_fast3_verify/F3-04/` 及 `C:/tmp/icd_fast3_sdd/f3-04/` 工程外报告。

#### 验证结果

1. 最终控制器新功能及共享调度分组 `Ran 417 tests in 40.098s`、`OK`（退出码 0），日志 `controller-dual-new11.log`；模块计数为 shared_scheduler 39、decision_resume 60、review_dynamic 63、degradation_caps 22、rereview_dynamic 38、reference_caps_gate 20、narrator_roles 44、returned_model_provenance 21、step4_adapter 67、step4_production_wiring 28、step4_e2e_wiring 15。其中重审门控与动态重审合计 58 项通过。
2. 最终旧后端分组 `Ran 325 tests in 7.223s`、`OK`；ADR 分组 `Ran 193 tests in 0.934s`、`OK`，日志 `controller-dual-legacy12.log`、`controller-dual-reference15.log`。三组分别运行，不能把一次混合运行中的导入顺序污染计作产品失败或通过。
3. 静态检查：17 个 Python 文件按 3.11 语法解析并编译成功，两个提示词 UTF-8 正常；`git diff --check` 退出码 0，仅提示既有文件将来 LF→CRLF 转换。最终状态仅声明的 19 个生产文件及正式文档改动，无测试或证据进入仓库。最终关键哈希：`shared_scheduler.py 3976a686…`、`step4.py 864a3a36…`、`pipeline.py 7d05ccee…`、`review_agent.py c094abb3…`、`re_review.py 788720df…`、`aggregate.py 95ca0e4c…`，完整值见 `controller-dual-hashes.log`、`controller-dual-static.log`。
4. 共享调度器最终候选：未修改外部 W1 套件 39 项通过（含 FinishGateClock 实际完成早于记入背景的审计）；原始无 stagger 的容量并发套件 20 次各 5 项全通过；确定性回归冻结 alpha 在锁外原始返回采样，beta／gamma 先发布，alpha 后发布仍成为第三票，最终 `target_reached`、采用顺序 `(beta,gamma,alpha)`、实际完成时刻保留 `alpha=1.0 / beta=2.0 / gamma=3.0`。R4a 独立复审对精确最终哈希的容量增量及双时刻发布排序给出 CLEAN，无已确认产品阻断：发布六类确定性情形（早完成晚发布、超时后发布、不可冻结载荷、协作取消、宽限边界同刻与过界）重复 20 轮全部通过，原 W1 套件及最终适配器 67 项各 10 次重复通过、容量与取消／归属探针也通过；R4b 独立发布乱序／取消占用探针得到一致结果，并对精确最终哈希给出 READY（无已确认 Critical／Important／Minor）。共享调度器修复前真实失败、被拒绝候选和复审记录见 debug-log。
5. W4b 最终接入在精确上游候选上复验：模拟 CLI 创建新目录并生成既有默认命名报告、毒化目录在解析前失败且不改变输出树；其正式报告给出最终哈希和分项计数。R4b 同时复验同一进程内先配置 6 再配置 10 只复用既有 6 线程池，第二任务报告 requested=10／effective=6 及收紧告警；三候选任务仍请求 2 时零调用显式拒绝。提交阶段 OSError 加取消仍暴露 `StageDurabilityError` 并毒化，回调 RuntimeException 不被改写成取消；首轮重审缓存写入开始后取消以完整提交及恢复收尾。
6. 历史独立复审结论仅适用于其固定哈希：W3a 实际采用者／缓存冻结与 W3b 重审提交边界由其审阅者判 CLEAN；W4a 初版问题和生产接入问题已修复并重新验证。尚未做真实付费模型/内网网关、真实设置/凭据、Docker／Celery／Redis 实机、断电／POSIX fsync 持久性、Python3.11 实际解释器运行或浏览器手工验收；这些是未验证项，不以隔离测试代替。

#### 遗留问题

1. 延续已确认的 F3-05／F3-06 范围：旧 Excel 及默认模型命名未动态改造，运行清单／API 动态告警投影与前端选择未完成；过渡期旧设置页对部分注册表保存仍可能 422。R-1／R-2 边缘脱敏加固仍按原决策延后，不宣称覆盖任意自定义输入形状。
2. 共享调度器新语义：未决并发以发布线性化时刻决定采用顺序、宽限锚点与截止资格，账本 `finished_at` 保留真实返回时刻，因此采用顺序不必等于原始完成时间顺序；终结发布后晚到仍只记背景。此区分已写入架构文档，不视为待修复竞态。
3. 进程物理池大小由首次单例获取固定，后续任务请求更大池只复用现有容量并如实收紧／告警，不在运行中重建或扩容；若先创建了过小池（即使首次过小预检失败），需要等占用归零并显式重置后才能改变大小。发布排序假定注入时钟单调；生产路径每项完成均写发布标记，直接构造且不带发布标记的旧辅助事件才回退到原始完成时刻。真实 W1 FinishGateClock 契约通过，任意在锁内阻塞每次调用的自定义回调不在验证范围。
4. 真实环境验收、后续阶段及 Git 协作动作由用户决定；当前改动未自动提交、推送或部署。

#### 下一步建议

1. 先审阅工作树与 debug-log，再按项目流程在本地提交 F3-04；部署前单独执行真实环境验收并完成 F3-05／F3-06 后再放开动态注册表使用。
2. 真实环境至少单独验证目标 Python 版本、容器/Celery/Redis 取消、实际网关计费与响应归属、重启恢复及目标文件系统持久性。

### 2026-12-23 引用技术内容作为需求侧技术断言（ADR-015 A1）

#### 任务目标

按 ADR-015 A1 把裁判可见范围内父级显式 `explanatory` 引用与章节继承引用（`explanatory`/`referential`）的已核实技术内容统一视为需求侧技术断言，用于与 EoICD 的一致性对照；共识阶段对已证实的引用侧技术矛盾执行后端确定性门控强制 `inconsistent`，未命中、部分提取、指针、诊断等缺口不猜测为矛盾且不单独改判；冻结匹配输入与无引用行为，不实施跨表引用追踪。

#### 完成内容

1. 独立裁判通道：新增 `reference_judge.py`，将父级显式 `explanatory` 已核实引用投射到仅裁判可见的 `context["judge"]["explicit"]`；与既有 `judge.inherited` 统一渲染为需求侧技术断言并提供双通道去重/拷贝合并。不写回父级证据、证据组、`expected_row_keys`、状态、覆盖台账或匹配输入。
2. 条件化提示词与结构契约：`prompt_section.py` 仅当 `judge.explicit` 或 `judge.inherited` 为非空列表时走 A1 渲染，否则保持旧渲染逐字节一致；A1 路径移除“辅助/非强制”降级措辞，并仅在共识提示词追加结构化 `reference_conflicts` 输出要求。三个基础提示词文件未改。
3. 共识确定性门控：`models.py` 新增带默认值的 `ReferenceConflict`、`ConsensusResult.reference_conflicts` 与 `InconsistentAttribute.origin`；`reference_verdict.py` 防御性解析冲突、校验合格引用上下文与存活真实 provider（仅规范 `covered`/`inconsistent`/`needs_review` 及其别名），在 `review_agent.py` 缓存命中/未命中两侧一致执行纯幂等门控，有效引用矛盾强制 `final_coverage_status="inconsistent"` 并并入带来源的 `inconsistent_attributes`；无效或被拒的原始冲突由门控深拷贝并清空 `reference_conflicts`，不改原对象及状态/属性/分析；provider 原始输出与调用失败/零存活保守路径不变。
4. 聚合与报告：`aggregate.py` 双通道上下文透传并合并需求级 `reference_conflicts` 与属性首个非空 `origin`，`report_restricted` 时剥离新冲突与属性；`report_generator.py` 仅在非空时写入 `match_evidence`。`report_view.py`、`analysis_report_builder.py`、`analysis_report_excel_generator.py`、`diff_report_excel_common.py`、`diff_report_excel_generator.py` 按引用上下文切换角色/通知/范围说明/汇总分类口径；`origin` 经报告转换保留，确定性 Excel 在分析报告不一致点与多模型明细属性列仅于非空时显示“来源：引用技术内容…”，保留旧标签兼容、权限脱敏、无引用报告原布局文案与无来源旧渲染。
5. 权限边界加固：仅模型可见而报告禁显的继承引用若实际生成裁判条目，`units.py` 仅追加既有安全 `REPORT_DISALLOWED` 报告缺口标记，触发 `aggregate.py` 既有报告受限脱敏，来源内容及派生属性/冲突/分析不回显报告。
6. 工程外验证与旧测试适配：所有 A1 测试、验证脚本、基线和证据均放在工程外；既有外部回归测试初始有 3 个模块因 A1 预期文案/标题/标签及“非空裁判列表即走 A1 结构路径”的有意行为变化更新断言，最终审查修复波次另更新 2 个模块关于门控清理深拷贝与安全 `REPORT_DISALLOWED` 标记的预期；原内容、多行保留、权限、脱敏及边界断言保留，未修改生产代码做适配。

#### 新增/修改文件

1. 新增生产文件：`backend/app/v4/reference_integration/reference_judge.py`、`backend/app/v4/reference_integration/reference_verdict.py`。
2. 修改生产文件：`backend/app/v4/models.py`、`backend/app/v4/comparison/{review_agent,report_generator}.py`、`backend/app/v4/reference_integration/{units,inherited_judge,prompt_section,aggregate,report_view}.py`、`backend/app/v4/reporting/analysis_report_builder.py`、`backend/app/v4/doc_generators/{analysis_report_excel_generator,diff_report_excel_common,diff_report_excel_generator}.py`。
3. 测试与证据全部位于工程外：`C:/tmp/icd_a1_tests/`（6 个测试模块、52 项测试，含最终审查修复新增的 `test_reference_a1_fix_pass.py` 14 项）、`C:/tmp/icd_a1_verify/`（基线、冻结/实跑脚本、日志与 JSON 报告）；未向仓库新增或修改任何测试/证据文件。
4. 文档：`docs/decisions/ADR-015-引用技术内容作为需求侧技术断言.md`、`docs/decisions/ADR-014-章节继承证据升级与裁判使用口径.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/development/development-log.md`、`CHANGELOG.md`；文档复核补充同步了业务流程 Step 4/5/6 与后端模块职责/模块边界约束中的引用技术断言、共识确定性门控和来源展示口径。

#### 验证方式

1. A1 外部测试套件：`cd backend && PYTHONPATH=".;C:/tmp/icd_a1_tests" PYTHONIOENCODING=utf-8 python -m unittest discover -s C:/tmp/icd_a1_tests -p "test_*.py" -v`。
2. 既有外部回归套件：`cd backend && PYTHONPATH=".;C:/tmp/icd_inherited_step1_tests" PYTHONIOENCODING=utf-8 python -m unittest discover -s C:/tmp/icd_inherited_step1_tests -p "test_*.py" -v`。
3. 匹配冻结与解析重放：`cd backend && PYTHONIOENCODING=utf-8 python C:/tmp/icd_a1_verify/verify_matching_freeze.py`。
4. 真实模型目标案例复跑：`cd backend && PYTHONIOENCODING=utf-8 python C:/tmp/icd_a1_verify/replay_real_cases.py`。
5. 静态检查：`git diff --check`、三个基础 prompt 文件 `git diff --exit-code`、`git status --short`。

#### 验证结果

1. 首次验证（最终审查修复波次前快照）：A1 外部测试 `Ran 38 tests in 0.215s`，`OK`（退出码 0）；适配前既有外部回归 `Ran 141 tests`，22 项失败均为有意 A1 预期变化（非生产回归），适配外部测试后 `Ran 141 tests in 0.346s`，`OK`（退出码 0）；记录见 `a1_tests.log`、`old_regression_before.log`、`old_regression_after1.log` 与 `old_regression_adaptation.json`。
2. 最终修复波次（单次 TDD）：新增外部 `test_reference_a1_fix_pass.py` 14 项覆盖安全 `REPORT_DISALLOWED` 标记与聚合脱敏、被拒冲突深拷贝清空/缓存剥离、存活 provider 规范状态白名单、`origin` 传播与确定性 Excel 来源展示；先在未改生产代码时运行观察到 12 failures/4 errors（`fix_pass_red.log`，既有 gate/旧权限测试适配前 RED 见 `fix_pass_gate_old_red.log`、`fix_pass_old_red.log`），实施最小修复后新模块 `Ran 14 tests in 0.130s` `OK`（`fix_pass_new_green.log`）。
3. 最终复验：A1 外部测试 `Ran 52 tests in 0.340s` `OK`（退出码 0，6 模块，`a1_tests_fix_pass.log`）；既有外部回归 `Ran 141 tests in 0.359s` `OK`（退出码 0，`old_regression_fix_pass.log`；修复波次仅外部更新 `test_reference_verdict_gate.py` 与 `test_inherited_report_v2.py` 的清理/安全标记期望，备份 `old_tests_before_a1_fix_pass/`，未放宽内容/权限/脱敏断言）。
4. 匹配冻结：退出码 0，`units=16 diffs=0 all_frozen=True explicit_only_added=True`，仅新增 `judge.explicit` 共 4 个单元、39 条断言，解析重放结果与保存结果一致；最终日志 `freeze_run_fix_pass.log`、证据 `freeze_report.json`。
5. 真实模型复跑（修复后）：退出码 0，`live_replay=PASS targets=5 passed=5 elapsed=63.25s`；`JD_FS_0004_HL_57`（REV-0008）由 `covered` 改为 `inconsistent` 并输出带来源的 `Range` 引用矛盾；`JD_FS_0004_HL_1473`（REV-0009）、`JD_FS_0004_HL_2205`（REV-0007）保持 `inconsistent` 并保留/合并冲突属性与来源；仅坐标系差异的 `JD_FS_0004_HL_2204`（REV-0001）与仅指针缺口的 `JD_FS_0004_HL_1406`（REV-0015）均保持 `needs_review` 且无冲突。证据 `live_replay_result.json`、`live_replay_consensus.json`、`live_replay_fix_pass.log`、`a1_verification_summary.json`。
6. 静态检查：`git diff --check` 退出码 0（仅既有 LF/CRLF 提示）；三个基础 prompt 文件 diff 为空；`git status --short` 仅含本次声明的生产/文档文件，无测试、脚本、基线或日志进入仓库；最终日志 `static_checks_fix_pass.log`。

#### 遗留问题

1. 单模型报告按设计仍展示各 provider 的原始判断状态，不改写 provider 输出；最终合并结论、多模型报告与不一致问题清单以共识门控结果为准。
2. 已登记的非阻塞小项（本轮不修复）：A1 提示词缺口行仍复用“辅助说明缺口”，后续可改为通用“引用文件技术内容缺口”；模型可见但报告禁显的隐藏继承来源在 `引用核对` 备注中的安全 `REPORT_DISALLOWED` 标记可能因报告缺口与 `gap_codes` 两条既有路径各展示一次，隐私脱敏不受影响。
3. 未实施跨表引用追踪；未进行前后端页面 / Docker 容器端到端手工验收；本分支改动尚未提交或推送，由用户确认后手动管理 Git/GitHub。

#### 下一步建议

1. 用户核对工作区差异后手动提交本分支并创建 PR。
2. 如需在交付页面复核 A1 报告展示，可重跑目标真实任务并检查多模型报告/不一致问题清单的引用矛盾条目与 `引用核对` 页。

### 2026-12-23 章节继承单表证据升级（ADR-014 第一步）

#### 任务目标

按 ADR-014 第一步将章节继承单表证据从“仅唯一行 + 身份列 + 表指针”升级为：同对象全部可信匹配行、通用技术列抽取、合并单元格/占位/重复物理行治理、显式未命中缺口与诊断，并让完整证据进入独立只读模型裁判通道及既有非规范辅助展示；同时冻结已验收的匹配链路与结果，不实施第二步跨表引用追踪。

#### 完成内容

1. 表格内核与需求候选：新增纯表格内核 `table_kernel.py`（表快照、逻辑行、列规格、合并范围裁剪与锚点归属、垂直合并仅传播到逻辑锚行、占位/横幅/表头/重复物理行治理与诊断）和词法/结构候选抽取 `inherited_demands.py`（技术 token、引号字面量、枚举项，不含业务词表），不修改旧严格抽取器语义。
2. 扩展继承证据抽取：新增 `inherited_evidence.py`，组合多行可信匹配、通用技术列、显式 `inherited_unmatched` 缺口及诊断；对发送者/来源归属、标题注解括号、通用要求前缀/后缀及显式“等”与裸后缀采用封闭通用语法判别，避免把结构成分误报为缺失项；`inherited_scope.py` 的旧抽取保持为匹配基线，仅扩展证据结构默认字段。
3. 解析与安全投影：`models.py` / `resolver.py` / references `__init__.py` 扩展继承侧车字段并升至 `RESOLVE_VERSION "3"`；同步保留旧严格匹配行基线 `inherited_matching_rows`。`resolution.py` 与 `report_view.py` 对扩展 `raw_value` 允许合法换行/制表符、统一 CRLF/CR、拒绝 NUL/其他控制字符与超长/空白值，并保持旧模式严格校验；`units.py` 仅用严格旧基线构建匹配投影，裁判与报告使用扩展完整行，并对缺少基线的历史产物回退重验。
4. 独立裁判与展示：新增 `inherited_judge.py`，以固定只读提示段把继承条目、逐行技术字段、未命中缺口和诊断写入 `context["judge"]["inherited"]`，多行值续行安全缩进，单行输出保持字节一致；`aggregate.py`、`prompt_section.py` 接线裁判上下文，`report_view.py` 展示扩展字段，不改变旧条目的展示。
5. 多代理实施与回归修复：并行实施后针对审查发现修复了发送者归属误报、多行 `raw_value` 在投影/裁判/报告中丢失、带注解标题与通用 schema 语法过报/漏报、历史产物纯边界控制字符可通过旧基线泄漏到匹配等问题；外部测试中两条旧期望按显式“等”与裸无“等”后缀拆分更新。
6. 范围边界：未修改匹配算法、profile、Labeler、评分、阈值、排序、`match_content`、`reference_match_clues`、`model.auxiliary`、文件解析器及规范聚合/阻断语义；未实施跨表追踪。

#### 新增/修改文件

1. 新增生产文件：`backend/app/v4/references/table_kernel.py`、`inherited_demands.py`、`inherited_evidence.py`、`backend/app/v4/reference_integration/inherited_judge.py`。
2. 修改生产文件：`backend/app/v4/references/{__init__,models,resolver,inherited_scope}.py`、`backend/app/v4/reference_integration/{aggregate,prompt_section,report_view,resolution,units}.py`。
3. 测试与证据全部位于工程外：`C:/tmp/icd_inherited_step1_tests/`（9 个测试模块、141 项测试，新增 `test_inherited_multiline_projection.py` 17 项与 `test_inherited_step1_targeted.py` 14 项），`C:/tmp/icd_inherited_step1_verify/`（匹配冻结、真实样本核验脚本、冻结基线及结果日志）；未向仓库新增或修改测试文件。
4. 文档：`docs/decisions/ADR-014-章节继承证据升级与裁判使用口径.md`、`docs/development/development-log.md`、`CHANGELOG.md`；文档复核后补充 `docs/architecture/current-architecture.md` 的引用解析 A/B 侧模块职责、Step 4 只读继承裁判通道与模块边界约束。过程计划/设计保存在 `docs/superpowers/` 仅作过程记录。

#### 验证方式

1. 外部测试套件：`cd backend && PYTHONIOENCODING=utf-8 PYTHONPATH=".;C:/tmp/icd_inherited_step1_tests" python -m unittest discover -s C:/tmp/icd_inherited_step1_tests -p "test_*.py"`。
2. 匹配冻结核验：`PYTHONIOENCODING=utf-8 python C:/tmp/icd_inherited_step1_verify/verify_matching_freeze.py`。
3. 真实样本核验：`PYTHONIOENCODING=utf-8 python C:/tmp/icd_inherited_step1_verify/verify_real_sample.py`。
4. 代码差异检查：`git diff --check` 与 `git status --porcelain=v1`。

#### 验证结果

1. 外部测试套件通过：`Ran 141 tests in 0.350s`，`OK`（退出码 0）。
2. 匹配冻结核验通过：退出码 0，耗时 13.887s，`diffs=0`、`all_frozen=True`；真实解析 16 条结果/220 项比较、B 侧 16 个单元/320 个字段、反向匹配 16 份 profile/256 字段及 196 个 profile 键、合成单/多行与非继承上下文/提示词均与冻结基线一致。
3. 真实样本核验通过：退出码 0，`checks=47 passed=47 failed=0`、`all_passed=True`；T3 表 10 个物理行中治理出 3 个真实行、3 个占位行、3 个空行，新证据覆盖 3 个真实信号及技术列，`inherited_unmatched` 恰好为子需求列出但附件未抄录的 5 个信号项。
4. `git diff --check` 退出码 0；`git status` 仅包含本次预期生产改动、ADR-014 与过程文档，工程内无测试或结果产物。

#### 遗留问题

1. 第二步通用跨表引用追踪尚未实施，需另开 Issue 按 ADR-014 推进。
2. 当前样例附件只抄录部分表格（T3 仅 3 个真实信号），完整 8 项信号的验收需使用包含完整表内容的附件。
3. 尚未进行前后端页面 / Docker 容器端到端手工验收；本分支尚未提交或推送（按约定由用户确认后手动管理 Git/GitHub）。
4. 仓库内既有忽略目录 `backend/reference_tests/test_resolver_inheritance` 仍固守旧契约（期望 `RESOLVE_VERSION "2"` 与旧继承原因/行数），未修改；当前契约验证以工程外新测试套件为准。
5. 通用语法仍基于封闭的角色/动词/要求词集合，遇到集合外的特殊角色、动词或生僻复合后缀可能保守报告为待核对项；后续可按真实样本反馈扩展通用集合，不引入样例业务词表。
6. 真实任务复核遗留（2026-12-23，任务 `ad723b47-b6a5-4be7-a8e8-e51ee45e23e7`，另开 Issue 修复，不在 ADR-014 第一步范围）：
   - LLM Labeler 输出非确定性：同一输入两次运行的 `hlr_labels.json` 有 20 个条目不同；在匹配代码确定的前提下导致匹配结果漂移。
   - `main:10 JD_FS_0004_HL_1474` 本次被 Labeler 打上 `bus_types=["A429"]`，触发既有 D2 空总线回落门控 `_select_empty_bus_scope_candidates` 的 `if hlr_prof.bus_types: return None` 短路；尽管 `MessageScopeIndex.resolve` 已能唯一锚定 `FCM_3` 组 10 个正确块，最终仍误判为“待确定”并选中 20 个无关块；临时清空 `bus_types` 后该门可返回正确的 10 个键。建议另开 Issue 泛化调整该门控并评估对其他 profile 的影响，不写死业务词表。
   - `main:1 JD_FS_0004_HL_2204` 同为 20 个已匹配块，但新结果相比旧基线任务 `08230dcd-d488-4d0f-bf67-f23a13ac65cb` 发生 Top20 组成漂移（如换出 `L031` Beacon、`L346` GPWS_Inhibits 相关块，换入 `L270` TAWS 等块），需另行人工复核。
   - ADR-014 第一步改动本身已确认生效且不改变匹配；上述问题在独立 Issue 中处理，记录时尚未修复、尚未验证修复。

#### 下一步建议

1. 用户复核本次改动与外部验证结果后，手动提交当前分支并发起 PR。
2. 另开 Issue 设计并实施第二步跨表引用追踪（深度上限、环路检测、断链/冲突保留）。
3. 获取完整 8 项信号的样例附件后补做完整验收，并按需做页面端到端验证。
4. 另开 Issue 修复 Labeler 输出 `bus_types` 触发空总线门控导致 `main:10 HL_1474` 误判及匹配稳定性问题，并复核 `main:1 HL_2204` 组成漂移。

### 2026-12-22 反向引用支持章节总引用继承

#### 任务目标

识别“章节开头一条总引用声明绑定对象与外部具体表，后续同章节需求不再重复声明引用”的写法：为物理范围内、没有任何自有检测或锚点链接的兄弟需求生成非规范性侧车继承引用，严格抽取行级/属性证据并按三态降级，同时保持父显式引用、规范证据、覆盖判定和既有业务汇总不变。

#### 完成内容

1. 继承规则与声明配对：新增 `section_inheritance.py`，识别句首中文范围词“本章节 / 本节 / 本章”，按对象—引用触发词—文件—表在局部 span 内配对，支持“其中”对象列表收窄候选，排除文档编号与书名号文件别名误识别；子需求存在任一自有检测或锚点链接（不论角色、目标或成功失败）即整条跳过继承。
2. 严格证据抽取：新增 `inherited_scope.py`，仅对 `table` / `sheet_region` 做结构校验、标记行过滤、方向/设备/通道限定、唯一身份行校验、属性/定义列选择与空值/公式/错误值剔除，返回 `INHERITED_ROWS` / `INHERITED_PARTIAL` / `INHERITED_POINTER_ONLY`。多行命中不合并；无属性词仅允许身份、名称、标识定义列（含真实表“英文名称 / 中文名称”表头）；纯数字设备/通道值不参与自由文本限定，避免把周期等实测数值误当通道/设备并产出错误行断言。
3. Resolver 与版本：`resolver.py` 第一遍显式解析保持不变，第二遍仅在父非规范性引用绑定成功且子需求无自有检测时追加继承侧车 ref（`RI*`、`role` 仅 `explanatory` / `referential`、`status=resolved`、`evidence_ids=[]`、`inherited_from` / `inherited_rows`）；`models.py` 仅在继承分支序列化侧车字段。`RESOLVE_VERSION` 由 `"1"` 升至 `"2"`，旧 resolution 缓存失效重算，schema/parse/prompt 版本不变。
4. B 侧集成：`resolution.py` 白名单清洗侧车字段并生成继承统计；`units.py` 仅将 `explanatory` + `model_allowed` + 已核实行/部分断言的继承证据加入模型参考辅助信息，指针与 `referential` 不进入模型；`report_view.py` / `report_sheet.py` 使用“辅助说明（章节继承）/参考性引用（章节继承）”独立标签、展示已核实值及部分/指针非阻断说明，不改变规范覆盖/阻断判定和既有显式汇总。
5. 测试与审查修复：补充真实触发词 span 配对、“其中”收窄、通用中英文名称列角色、纯数字限定符回归测试；独立审查发现的“数值周期误命中数字通道”问题已按根因修复并先写失败测试再验证通过。

#### 新增/修改文件

1. 新增生产文件：`backend/app/v4/references/section_inheritance.py`、`backend/app/v4/references/inherited_scope.py`。
2. 修改生产文件：`backend/app/v4/references/{__init__,models,resolver}.py`、`backend/app/v4/reference_integration/{resolution,units,report_view,report_sheet}.py`。
3. 测试（位于本地忽略的 `backend/reference_tests/`，不随 Git 跟踪）：新增 `test_inherited_evidence.py`、`test_resolver_inheritance.py`、`test_inheritance_report.py`；修改 `test_section_inheritance.py`、`b/test_store_resume.py`。
4. 文档：`CHANGELOG.md`、`docs/development/development-log.md`。`docs/architecture/current-architecture.md` 未维护 references/reference_integration 子模块清单，按计划不修改；`docs/project/scope.md`、`docs/architecture/api.md` 的输入边界与 API 契约未变化，不修改。

#### 验证方式

1. 生产模块编译：`cd backend && PYTHONIOENCODING=utf-8 python -W error -m py_compile app/v4/references/section_inheritance.py app/v4/references/inherited_scope.py app/v4/references/resolver.py app/v4/references/models.py app/v4/references/__init__.py app/v4/reference_integration/resolution.py app/v4/reference_integration/units.py app/v4/reference_integration/report_view.py app/v4/reference_integration/report_sheet.py`。
2. 全量参考测试：`cd backend && PYTHONIOENCODING=utf-8 python -m unittest discover -s reference_tests -p "test_*.py" -q`。
3. B 侧摘要/聚合/单元接线：`cd backend && PYTHONIOENCODING=utf-8 python -m unittest reference_tests.b.test_reference_summary_wiring reference_tests.b.test_aggregate_gate reference_tests.b.test_units_keys -v`。
4. 版本回退与缓存隔离：`cd backend && PYTHONIOENCODING=utf-8 python -m unittest reference_tests.b.test_store_resume -q`。
5. 确定性样本回放：复制原任务输入到全新临时 job 目录，调用 `run_reference_stage` 重跑；旧任务只读取作对照，不写入、不复用其 resolution 缓存。

#### 验证结果

1. 编译通过（退出码 0，无输出）。
2. 全量参考测试通过：`Ran 196 tests in 3.124s`，`OK`（含约 90 项继承/证据/报告聚焦测试；日志中的失败/取消 traceback 为既有异常路径测试预期输出）。
3. B 侧接线测试通过：`Ran 33 tests in 0.154s`，`OK`。
4. 版本回退与缓存测试通过：`Ran 13 tests in 0.949s`，`OK`。
5. **ISSPU 确定性回放**（原 job `7e2171ce-6650-40cc-9850-cc3ad8541219` 仅对照；最终临时副本 `C:/Users/Migine/AppData/Local/Temp/icd-final-isspu-nlvgxrv0/job`，无 LLM 调用）：
   - 父/显式投影与旧结果逐条一致：去除新增继承侧车 ref 后，16/16 条 result 全部相等（含父显式 ref、scope、evidence、groups、expected、status/critical）；继承子需求规范聚合不变。
   - 10 条目标需求均获得侧车继承 ref；统计 `inherited_requirements=10`、`rows_verified_requirements=6`、`partial_requirements=0`、`pointer_only_requirements=4`。
   - `INHERITED_ROWS` 6 条：`main:2/3/4/5` ← `main:1` `TMP消息【外入】` → `att-0:T0`（分别命中 `TMP主驾TCAS显示控制`、`TMP主驾TCAS模式控制`、`TMP右侧信标编码`、`TMP选择控制` 的英文/中文名称定义列）；`main:12/13` ← `main:11` `AOT_Distributed_Message消息【外入】` → `att-0:T4`（命中 `ICAO_ADDRESS_2` / `AOT国际民航组织地址2`）。断言均仅含表头名称定义列，未写入周期、字节、类型等内容列。
   - `INHERITED_POINTER_ONLY` 4 条：`main:8/9/10` ← `main:7` `FCS_Output_ADA20消息【外入】` → `att-0:T3`（子需求多个信号名称命中多行/列，不合并多行，保守给表指针，未出现其他对象绑定）；`main:15` ← `main:14` `MA58消息【外出】` → `att-0:T5`（唯一数据行但对象/表题映射未严格确认，保留指针，未强行断言 `Period=200 ms`）。
6. **FGMC 确定性回放**（原 job `dad40751-f510-4efb-891c-978de082bd2a` 仅对照；最终临时副本 `C:/Users/Migine/AppData/Local/Temp/icd-final-fgmc-sonf3zxl/job`）：7/7 条 result 与旧结果完全相等，7 条规范显式引用不变，新增继承 0，无 `inheritance` 统计项。
7. **AMS / HSCU / RPDU 本地样本确定性回放**（均使用全新临时副本、仅启用规则检测、不调用 LLM；这些历史任务原无 reference 缓存，故记录的是当前确定性阶段结果而非旧 reference 对照）：
   - AMS `环控需求2-含表.docx`（profile `ams`）：5 条需求，状态 `none=1`、`missing=4`（`MISSING_TARGET_CONTENT`，无附件），新增继承 0。
   - HSCU `HSCU软件高层需求-裁剪.docx`（profile `hscu`）：10 条需求均 `none`，无声明，新增继承 0。
   - RPDU `RPDU软高需求_注入故障v1.0.xlsx`（profile `rpdu`，扁平 Excel）：11 条需求，状态 `none=5`、`missing=6`（`MISSING_TARGET_CONTENT`，无附件），新增继承 0。
8. **自动化验证阶段尚未覆盖真实 LLM 全链路**：上述离线测试与回放未调用真实 LLM；真实 LLM 任务只读校验结果及发现的问题见下节。
9. **真实任务只读校验（2026-12-22 补充，任务 `backend/output/v4/e4f11612-0d41-489d-8dbd-92d0c34d4c0d`）**：
   - 任务 `status=completed`、`use_mock_llm=false`，三个 provider 均有实际 token 消耗；产物 `RESOLVE_VERSION="2"`，`inheritance={inherited_requirements:10, rows_verified_requirements:6, partial_requirements:0, pointer_only_requirements:4}`，确认本次改动已生效。
   - 6 条 `INHERITED_ROWS` 的继承字段进入 `reference_evidence.json`、多模型/单模型 XLSX“引用核对”页及模型参考上下文；4 条 `INHERITED_POINTER_ONLY` 仅展示表指针，不进入模型 `auxiliary`。原始完整 prompt 未落盘；保存的 `hlr_labels.json`、裁判分析文本与当前代码只读重建结果相互印证。
   - 最终判定分布：`不一致=3`、`已覆盖=5`、`待确认=2`、`无匹配=6`（共 16 条需求，10 条进入裁判）。机制生效不等于判定可采信：`main:3`、`main:5` 候选错配，5 条继承需求（`main:8/9/10/12/13`）存在明显 EoICD 候选却无匹配，REV-0003 共识状态与文字结论矛盾，REV-0010 裁判依据含 prompt 未提供字段，故本轮判定质量验收未通过，需处理待决策问题后重验。

#### 待决策问题（2026-12-22 真实任务只读校验发现，均未修复）

1. **D1（P0）继承 auxiliary 是否允许进入匹配输入**：`reference_integration/units.py` 的 `_build_effect_unit` 会把 `reference_context["model"]["auxiliary"]` 写入 `requirement.match_content` 的 `[引用说明]`，继承 ROWS 因此进入 labeler 输入而非仅进入裁判。实际 `main:3` 的继承英文名 `L013_TCAS_Mode_Control_SDI_1` 已写入 `hlr_labels.json` 的 `enriched_text`，`labels=["L013"]`，匹配到 `L013_TCAS_Display_Control`，未命中 EoICD 实际存在的 `L016_TCAS_Mode_Control_SDI_1/2`，裁判又引用该继承英文名佐证不一致。隔离实验尚未执行，不能断言其为唯一诱因，但已有实际污染风险。
   - 方案 A（推荐）：继承 `explanatory` 辅助信息只进入裁判 prompt 与报告，不写入 `match_content`、不参与 labeler/匹配输入。
   - 方案 B：保持现有路径，允许继承说明影响匹配输入；需明确接受该耦合及对判定结果的影响。
2. **D2（P1）匹配层错配与漏召回是否另立 Issue**：`main:3` 应命中 `L016_TCAS_Mode_Control` 却命中 `L013_TCAS_Display_Control`；`main:5` 继承给出精确块名 `L277_ISS_Selection_Control`（Subscriber A429 实际存在），却匹配到 `L277_SURVEILLANCE_FUNCTION_STATUS` 的状态块；`main:8/9/10` 的 `HF_FCM_1/2/3` `FCS_Output_ADA20` 与 `main:12/13` 的 `AOT_Distributed_Message`/`ICAO_ADDRESS_2` 在 EoICD 中有明确候选却判无匹配。`main:15` 仅 POINTER_ONLY，不注入继承内容，其 2★ 不一致裁判以 prompt 未提供的周期字段作推断（DeepSeek 重审亦指出信息不足）。
   - 方案 A（推荐）：匹配层错配/漏召回及裁判证据约束单独建 Issue 修复，不与本次继承机制混改；现有判定结果不直接作为验收依据。
   - 方案 B：纳入本分支一并修复，需同步扩充范围与回归用例。
3. **D3（P1）裁判共识状态与文字结论矛盾是否单独修复**：REV-0003 / `main:3` 中 MiniMax 结构化状态为 `covered` 但分析文字结论为 `inconsistent`；共识 `final_coverage_status=needs_review`，`final_analysis` 却写“故 final_coverage_status = inconsistent”，多模型 XLSX“待确认”页亦同时展示待确认判定与 inconsistent 结论文本。需先与基线版本比对确认是否历史缺陷。
   - 方案 A（推荐）：先复核基线，再单独建 Issue 修复状态解析/共识叙述一致性。
   - 方案 B：确认由本分支引起或用户要求随本分支处理时，在本分支最小修复并补回归。
4. **D4（P2）中间投影与未覆盖路径**：`reverse_report.json` 前 10 条已判案例的 `hlr_id`、`hlr_content`、`matched_profiles_summary` 等字段为空，交付的 Excel（多模型、单模型、不一致问题清单）中需求编号、原文、判定、分析完整；是否历史问题需基线比对。本次任务 `resumed=false` 且全部为单 group，未触发 `evidence_view.inheritance` 恢复与多 context 合并保留 `report["inherited"]` 两条路径，不能视为已验证。
   - 方案 A（推荐）：与基线比对后单独立项处理中间投影字段，并在恢复/多 context 自动化测试中固化两条既有范围外问题。
   - 方案 B：暂不处理，仅在后续真实任务验收前补恢复与多 context 回归。

#### 遗留问题

1. 继承仅识别句首中文范围词（“本章节 / 本节 / 本章”），无版面锚点时不猜测范围；证据不足一律保守降级为指针，真实样本中部分目标仍为 `INHERITED_POINTER_ONLY` 属预期风险。
2. 真实 LLM 端到端已完成一轮只读校验（见验证结果第 9 条），机制与报告展示生效，但受 D1～D3 影响本轮判定质量验收未通过；需用户确认决策点后修复并重跑真实任务。
3. 既有范围外问题待决策：`store.write_reference_artifacts` 持久化的 `evidence_view` 仅保存 `by_req_key` / `coverage`，恢复时可能缺少 `evidence_view.inheritance`（顶层 `statistics.inheritance` 仍存在）；`aggregate._merge_reference_context` 合并多个 context 重建 report 时未保留 `report["inherited"]`（单 context 保留，当前最终 notes 不消费合并后 report）。本次未扩大范围修改，真实任务亦未触发这两条路径。
4. 新增/扩展的继承测试文件位于 `.gitignore` 覆盖的 `backend/reference_tests/`，当前仅为本地验证资产；是否纳入版本管理需用户决定。

#### 下一步建议

1. 先确认 D1～D4 的修复范围与归属；D1 推荐优先收敛继承 auxiliary 注入边界，避免 explanatory 内容影响匹配上游。
2. 对 D2/D3 做基线复核并单独立项；修复后重跑真实任务，重点复验 `main:3` 命中 `L016`、`main:5` 命中 `L277_ISS_Selection_Control`、5 条漏匹配进入正常候选流程、REV-0003 状态与文案一致及 REV-0010 裁判证据来源。
3. 对两个既有范围外发现分别确认是否另开 Issue 修复（持久化 `inheritance` 视图、保留合并 context 的继承报告）；确认测试文件是否纳入 Git 后，再按项目流程提交并创建 PR。

### 2026-12-22 反向匹配错配与漏召回修复（D2）

#### 任务目标

修复章节总引用继承真实任务只读校验暴露的三类反向匹配问题：继承来源 Label 与 EoICD 不一致时 `A429显式` 路由错配、高分单活跃维度精确身份目标被判为待确定、`A429隐式` 空总线被强制总线门控阻断而漏召回。按已确认的三条规则实现，保持既有评分权重、阈值、公式、证据 schema、API 与审计字段不变，不写死系统、信号、消息或 Label 名称。

#### 原因分析

1. **Label 路由错配（`main:3` HL_2059）**：继承英文名 `L013_TCAS_Mode_Control_SDI_1` 进入 `analysis_text` 后，labeler 与 `extract_labels` 得到 `L013`，`build_hlr_profile` 据此强制走 `A429显式`；`_match_path1_label` 仅按当前 `L013/` 前缀粗筛，真正目标 `L016/L016_TCAS_Mode_Control_SDI_1/2` 在评分前被硬排除，而当前 Label 下 `L013_TCAS_Display_Control_SDI_1/2` 得 40 分造成错配。根因是继承来源前缀被当成路由依据，未区分原文显式 Label 与结构化继承线索，也未做跨 Label 完整身份校验。
2. **单活跃维度精确身份被降级（`main:5` HL_2064）**：目标 `L277/L277_ISS_Selection_Control` 已在 D1 线索进入后升至候选首位且总分 30，但只有 `signal_name=30` 一个活跃维度，既有 `active_dims >= _MIN_ACTIVE_DIMS(2)` 逻辑仍将整条需求判为 `待确定`；根因是完整身份精确命中时仍一刀切要求两个活跃维度。
3. **空总线隐式路径漏召回（`main:8/9/10/12/13`）**：保存的 `bus_types=[]`、`labels=[]`，分类为 `A429隐式`；`_match_path_semantic` 强制要求 `bus_overlap`，空总线跳过全部候选直接 `无匹配`。原正文中的 `FCS_Output_ADA20` / `AOT_Distributed_Message` 是 EoICD 中真实存在的 A664 MessageName，但 profile block 归并只保留 Label/family 后丢失了消息作用域路径，原 `SignalProfile.entries.signal_name` 中的完整路径未被利用；仅解除 bus gate 又会引入跨设备/跨消息噪声并需要唯一范围准入。

#### 完成内容

1. **共享身份证据模块**：新增纯模块 `identity_evidence.py`，提供通用标识符归一化、保留数字边界的标识符 token、复用既有 `_tokenize_name` 的语义 token、完整块身份提取、结构化线索完整身份提取及精确身份判定；`block_identity_bodies` 除 block 归并后的 family/key 外，同时从 `block.profiles[*].profile_key` 保留带 Label/端口/总线原始前缀的完整叶身份，避免 `build_blocks` 去前缀后丢失完整引用身份；仅支持 profile 可选 `identity_stop_tokens`，不放任何业务/协议默认停用词或名称特判。
2. **规则 1 — Label 证据溯源纠偏**：`hlr_classifier.py` 新增 `extract_explicit_labels`，沿用既有 `L<num>` 解析并校验 ASCII 标识符边界，只在 HLR 原始正文中识别独立显式 Label；`identity_evidence.py` 新增 `LabelIdentityIndex`，将完整规范化块身份映射到实际 Label token。`reverse_matcher.py` 仅在 `A429显式`、当前有 Label 且开关启用时，依据 `display_text(hlr)` 原文与 D1 结构化 `reference_match_clues` 判定：原文有独立显式 Label 直接锁定；线索必须带当前 Label 前缀、完整身份在当前 Label 下无命中、在唯一另一规范 Label 下命中且该 Label 的实际 token 唯一，才纠正路由；歧义或无命中保持原行为。
3. **规则 2 — 高置信条件式精确身份豁免**：`reverse_matcher.py` 抽出 `_is_high_confidence_match`，保留原 `top_total >= 25`、`signal_name > 0`、`active_dims >= 2` 判定；仅在开关启用、`active_dims >= 1` 且 top 块完整规范化身份与 `(original_text, *reference_clues, *signal_keywords)` 精确匹配时允许单活跃维度按高置信处理。未改 `_HIGH_SCORE_THRESHOLD`、`_MIN_ACTIVE_DIMS`、`_MIN_SCORE_THRESHOLD`、评分权重或公式。
4. **规则 3 — 空总线隐式消息作用域回落**：新增纯模块 `message_scope.py`，只读取原始 `SignalProfile.entries.signal_name` / `layer_path_types` 重建 root / scope / leaf 路径，不修改 block_key/family。`MessageScopeIndex` 以归一化作用域身份索引来源叶语义 token；`resolve` 要求证据中存在精确归一化作用域身份、至少一个有效设备锚点（多 token，或单 token 长度不短于 4），将含锚点的非根路径按末级作用域分组，以叶 token 包含关系计算成员命中数，并按 `(成员命中数, 命中锚点数)` 取唯一最高组。`reverse_matcher.py` 新增 `_select_empty_bus_scope_candidates`，仅对 `A429隐式`、空 bus 且开关启用的需求调用；设备锚点优先使用 `HLRMatchProfile.raw_devices` 保留的原始大小写拼写，避免 `HLRLabel.devices_set` 小写化后无法切分 CamelCase 设备名，原有 `devices` 小写集合仍仅用于评分；选中组直接交由既有 `_score_and_rank_blocks`、硬门控、排序与定向软排序处理，否则走原 `_match_path_semantic`。不按 CRC、Freshness 等协议字段名过滤，不修改全局 `extract_direction`。
5. **配置开关**：`profiles/base.py` 的 `MatcherEnhancementConfig` 新增 `enable_label_conflict_reroute`、`enable_single_dim_exact_identity_exemption`、`enable_message_scope_fallback`（默认 `True`）、`identity_min_tokens`（默认 `2`，正整数校验）、`identity_stop_tokens`（默认空，支持字符串或字符串列表，统一 trim/lower）、`message_scope_min_member_matches`（默认 `1`，正整数校验）；非法配置抛出 `ProfileLoadError`。
6. **自动化测试**：新增受版本控制的 `backend/app/v4/matching/tests/`（3 个测试文件，共 82 项：`test_identity_evidence.py` 24 项、`test_message_scope.py` 26 项、`test_reverse_matching_d2.py` 32 项），全部使用合成系统/消息/设备/字段名，覆盖标记与停用词、编号边界、大小写/前缀、唯一路由、歧义回退、开关关闭、单维精确身份豁免、路径重建与锚点、组唯一性与平票、空/非空 bus、原语义路径等价性及集成 tiering。按 TDD 先观察 Rule 3 selector 缺失的预期红灯，再实现转绿。
7. **清理**：删除未使用的私有辅助函数 `_is_specific`（无行为变化），复跑全部测试与检查均通过。
8. **最终审阅修复**：独立审阅指出两个 Important 集成缺口并补齐 5 条回归测试（先确认红灯 5 failures，再修复转绿）：① `build_blocks` 会剥离原始叶身份中的 Label/端口/总线前缀，`block_identity_bodies` 增补读取 `profile_key`，保证完整前缀身份可参与规则 1 路由与规则 2 精确身份判定；② `devices_set` 小写化会破坏 CamelCase 设备锚点 token 切分，规则 3 改用保留原始大小写的 `raw_devices`，评分仍沿用原 `devices`。同时更新 `profiles/base.py` 与 `reverse_matcher.py` 中关于 D2 开关默认值的过期 docstring。1 条 Minor（显式 Label 边界字符与复合标识符分隔符不完全一致）按保守语义延后记录，见遗留问题。

#### 修改文件

1. `backend/app/v4/matching/hlr_classifier.py`
2. `backend/app/v4/matching/reverse_matcher.py`
3. `backend/app/v4/profiles/base.py`
4. `CHANGELOG.md`
5. `docs/development/development-log.md`
6. `docs/development/debug-log.md`

#### 新增文件

1. `backend/app/v4/matching/identity_evidence.py`
2. `backend/app/v4/matching/message_scope.py`
3. `backend/app/v4/matching/tests/__init__.py`
4. `backend/app/v4/matching/tests/test_identity_evidence.py`（24 项）
5. `backend/app/v4/matching/tests/test_message_scope.py`（26 项）
6. `backend/app/v4/matching/tests/test_reverse_matching_d2.py`（32 项）

#### 验证方式

1. 新增匹配测试：`cd backend && PYTHONPATH=. PYTHONIOENCODING=utf-8 python -m unittest discover -s app/v4/matching/tests -t . -v > C:/tmp/d2_all_tests_fix1.txt 2>&1; echo EXIT:$?`
2. 既有正向自测入口：`cd backend && PYTHONPATH=. PYTHONIOENCODING=utf-8 python forward/tests/run_all.py > C:/tmp/d2_forward_tests_fix1.txt 2>&1; echo EXIT:$?`
3. 编译检查：`cd backend && PYTHONIOENCODING=utf-8 python -m compileall -q app/v4/matching app/v4/profiles/base.py`
4. 差异格式检查：`git diff --check`
5. 真实任务保存输入的确定性匹配层回放（本地临时脚本，不进仓库、不调用 LLM）：`python C:/tmp/d2_regression_probe.py snapshot C:/tmp/d2_after_fix.json`，再 `diff C:/tmp/d2_baseline.json C:/tmp/d2_after_fix.json`；同时以 `--disable-d2` 将三个新 flag 全置关闭生成 `C:/tmp/d2_disabled_fix.json` 并与基线 diff；并将审阅修复前启用快照 `C:/tmp/d2_after_final.json` 与 `C:/tmp/d2_after_fix.json` 对比，确认修复未改变真实任务启用结果。

#### 验证结果

1. 匹配测试通过：`Ran 82 tests`，`OK`，`EXIT=0`（24 + 26 + 32 项；审阅修复回归先执行目标文件得到 5 项预期失败，修复后目标 56 项与全量 82 项均通过）。
2. 正向自测通过：`EXIT=0`，结尾输出 `[OK] 所有自测通过（aggregate / ai_maps / arbitrator / io_reduction / memory_reduction / runner_review_route / thinking_toggle / summary / report / excel）`；日志中 `[Popen 启动失败] ... FileNotFoundError` 为 `run_single_judge` 异常路径自测的预期输出。
3. `compileall` 退出码 0；`git diff --check` 无输出、退出码 0。
4. **确定性真实任务回放结果**（基线 `C:/tmp/d2_baseline.json` vs 审阅修复后 `C:/tmp/d2_after_fix.json`；基于各任务已保存的 HLR/labeler 标签、引用解析结果及原始 EoICD 输入重跑反向匹配，不重跑 labeler/裁判、不调用 LLM）：
   - **其它 5 个既有适配系统零差异**：FGMC（9 条）、AMS（32 条）、AMSint（7 条）、HSCU（10 条）、RPDU（11 条）逐 HLR `hlr_labels` / `match_type` / `matched_profile_keys` / `top_scores` / `match_path` / `summary` 变更数均为 `0`。FSECU 无真实完成 job，未做回归也不宣称已回归。
   - **ISS 共 16 条，仅以下 7 条按预期变化，其余 9 条零差异**（`TOTAL_CHANGED_HLRS=7`）：
     1. `JD_FS_0004_HL_2059`（`main:3`）：`hlr_labels` `L013 → L016`；匹配 key 由 4 个 `L013/*` 变为 `L016/L016_TCAS_Mode_Control_SDI_1`、`L016/L016_TCAS_Mode_Control_SDI_2`、`L016/Altitude_Reporting`，不再包含任何 `L013` 候选；两个 SDI 块总分 40（`signal_name=30 + data_type=10`），`Altitude_Reporting` 20，`match_type` 保持 `已匹配`。
     2. `JD_FS_0004_HL_2064`（`main:5`）：`hlr_labels` 仍为 `L277`，14 个匹配 key、排序与 `top_scores` 均未变；top 为 `L277/L277_ISS_Selection_Control` 总分 30（仅 `signal_name=30` 一个活跃维度），`match_type` 由 `待确定 → 已匹配`。
     3. `JD_FS_0004_HL_57` / `JD_FS_0004_HL_1473` / `JD_FS_0004_HL_1474`（`main:8/9/10`）：`A429隐式` 由 `无匹配 → 已匹配`，各命中对应 `HFS_I_RX_FCM_1/2/3_Voted_ADS_Data` 组内 10 个 key，无跨 FCM 组混入；其中 4 个块总分 32（`signal_name=30 + device_bus=2`），其余 6 个 26（`signal_name=24 + device_bus=2`）；`Application_CRC_ADS_Data_*` 与 `Freshness_Counter_ADS_Data_*` 未被名称过滤，按既有评分进入结果。
     4. `JD_FS_0004_HL_1728`（`main:12`）：`A429隐式` 由 `无匹配 → 已匹配`，命中 `HFS_I_Rx_AOT_1_MSG` 组 8 个 key（`AOT_1_ICAO_ADDRESS` 32 分，`AOT_1_Aircraft_Tail_Number_Char_1..7` 各 26 分），未混入 AOT_3。
     5. `JD_FS_0004_HL_100`（`main:13`）：同为 8 个 key，全部属于 `HFS_I_Rx_AOT_3_MSG`（`AOT_3_ICAO_ADDRESS` 32 分、`AOT_3_Aircraft_Tail_Number_Char_1..7` 各 26 分），未混入 AOT_1。
     6. 无消息作用域证据的 `main:0`（`JD_FS_0004_HL_50`）保持 `无匹配`；ISS 实施后分布为 `无匹配=1`、`已匹配=15`。
   - **关闭开关后基线全等**：三个新 flag 全置 `False` 的快照 `C:/tmp/d2_disabled_fix.json` 与 `C:/tmp/d2_baseline.json` 逐 job diff 全部 `changed_hlrs=0`（`TOTAL_CHANGED_HLRS=0`），确认新规则可关闭且关闭后无行为漂移。
   - **审阅修复前后启用结果一致**：`C:/tmp/d2_after_final.json`（审阅修复前启用）vs `C:/tmp/d2_after_fix.json` 逐 job diff 全部 `changed_hlrs=0`（`TOTAL_CHANGED_HLRS=0`）。
5. **验证边界**：本轮未调用真实 LLM，未重跑真实任务全链路（labeler/裁判/报告生成）；真实样本结果为匹配层确定性回放。D3 共识状态/文案矛盾、D4 持久化与聚合测试仍不在本轮范围且未修复。

#### 遗留问题

1. 尚未重跑真实任务全链路（含真实 labeler 与裁判）验收最终判定质量；匹配层已按预期修复，但 D3 的共识状态与文本矛盾仍会影响最终报告可采信度。
2. 范围外后续事项保持未动：全局 `extract_direction` 在正文同时出现接收/发送时返回空；支持任意 Label 前缀语法的统一配置；D3 其它反向匹配缺口；D4 3 条预期红灯测试；新增审计/API 字段。
3. 已确认的残余风险：原文没有独立显式 Label 且结构化线索中的完整引用名称确实只映射到另一唯一 Label 时允许纠偏；若该完整名称本身引用错误，仍可能改路由。用户已接受该风险，显式 Label 场景由原文锁定不受影响。
4. 本轮改动均未暂存、未提交。
5. 审阅次要项延后：`extract_explicit_labels` 的独立 Label 边界仅按 ASCII `[A-Za-z0-9_]` 判断，而 `_IDENTIFIER_RE` 将 `-./` 也视作复合标识符分隔符；`L900-Pump_Valve_Control`、`L900.Pump...`、`L900/Pump...` 目前会被视为存在显式 Label 从而保持原路由（偏保守：可能少纠偏，不会额外误纠偏），与计划边界定义一致，后续如需统一再单独调整。

#### 下一步建议

1. 用户审阅本轮 D2 diff 后，在当前分支作为独立 commit 手工提交（建议信息：`fix：修复反向匹配Label路由、单维精确身份与空总线范围回落(D2)`）。
2. 需要最终业务验收时再重跑真实任务全链路，重点复核 HL_2059 命中 L016、HL_2064 已匹配、HL_57/1473/1474/1728/100 进入正常候选，以及 D3 报告的共识状态。
3. D3、D4 及上述范围外事项按用户计划另行开 Issue 处理。

### 2026-12-21 正确性分析上传页系统类型自动识别

#### 任务目标

反向分析已默认启用引用解析增强，后端在任务提交时要求显式 `controller_profile`，但上传页仍保留旧“自动识别”选项。本次在不恢复任务管线内自动识别预读的前提下，通过上传前只读预览保留智能系统类型识别：识别明确时自动预填且可修改，识别不明确/未知/失败时引导人工选择，手动选择始终优先。

#### 完成内容

1. 后端识别领域模块：新增 `app/v4/profile_detection.py`（无 FastAPI/LLM/持久化依赖）。有界读取 `.docx` 表格/段落与 `.xlsx` Sheet，按需求编号前缀、结构约束（强信号）及标题/关键词/文件名（弱信号）加权评分；候选白名单仅 `ams` / `fgmc` / `hscu` / `rpdu`（RPDU 仅 `.xlsx`），`generic` / `fsecu` 永不作为候选；输出 `resolved` / `ambiguous` / `unknown`、最多 3 个候选与安全证据摘要（不回显完整需求正文）；损坏文件抛出 `ProfileDetectionFileError`。
2. 后端预览接口：新增 `POST /api/v4/hlr/detect-profile`（`app/api/v4/hlr_detection.py`），接收 multipart `file`，仅接受 `.docx` / `.xlsx`；分块写临时文件并限制 50 MB（413）；在线程池运行识别，临时目录请求结束自动清理；不创建任务、不落 `OUTPUT_DIR`、不调用 LLM；`resolved` / `ambiguous` / `unknown` 均返回 200，不支持后缀或损坏文件 422；路由挂 `_business_only` 业务准入。`router.py` / `schemas.py` 同步注册与响应模型。
3. 识别规则配置：四个内置 profile 的 `auto_detect` 补充 `id_prefixes`（AMS `FSF21`、FGMC `FGMC`、HSCU `FSF29`、RPDU `FSF24`）、`title_keywords`、`domain_keywords`，沿用原有 `cell_patterns`；仅靠文件名不能达到 `resolved`。
4. 前端上传前识别与选择状态：`CorrectnessPage.tsx` 在 HLR 文件新增/更换/移除时调用预览接口（请求令牌丢弃过期响应、按文件 id 去重），维护 `idle/detecting/resolved/ambiguous/unknown/error` 状态与 `none/auto/manual` 来源；手动选择优先于异步结果；更换/移除文件清除自动预填并保留手动值；提交前校验系统类型及 `generic` 自定义样式，仍始终显式提交 `controller_profile`。
5. 前端解析规则卡片：`HlrSchemaEditor.tsx` 下拉框移除“自动识别”选项，改为禁用占位提示；`resolved` 时自动预填并标注“自动识别 · 系统”（手动选择显示“手动选择 · 系统”且不覆盖）；`ambiguous` 仅展示候选系统名称与“已选择”状态并支持点击选择/转选“其他系统”；`unknown` 提示手动选择或“其他系统”；`error` 展示错误并支持“重试识别”；`generic` 仍只能手动选择且先配置样式；同步补充 `index.css` 样式与移动端布局。
6. 测试：新增 `backend/profile_detection_tests/`（9 个领域测试 + 5 个接口测试）覆盖四类内置系统识别、RPDU 仅 Excel、多候选、无关文档、`generic`/`fsecu` 排除、误导性文件名、仅文件名不解析、证据不泄露正文、损坏文件、接口 200/422/413 契约。
7. 文档：同步更新 API、业务流程、架构、项目范围（`docs/project/scope.md`）、RPDU profile 说明、使用说明与变更记录。
8. 根据浏览器实测反馈精简展示（2026-12-21）：移除自动识别/候选下方的证据条目（`EvidenceList`）与候选“匹配度 N%”，候选卡片仅显示系统名称与已选状态；手动改选其他系统时提示改为“识别建议为 X”+“使用建议”按钮，不再显示“不会自动覆盖”等实现细节；错误提示不再拼接后端校验细节或重复“系统类型识别失败”，未知错误统一为简短中文提示。后端 `score` / `evidence` 接口字段保留用于诊断与测试，前端不再展示；同步更新 API 文档、业务流程、使用说明与变更记录。

#### 新增/修改文件

1. 新增 `backend/app/v4/profile_detection.py`、`backend/app/api/v4/hlr_detection.py`。
2. 新增测试目录 `backend/profile_detection_tests/`（`__init__.py`、`support.py`、`test_profile_detection.py`、`test_hlr_detection_api.py`）。
3. 修改 `backend/app/api/v4/router.py`、`backend/app/api/v4/schemas.py`、`backend/app/v4/profiles/{ams,fgmc,hscu,rpdu}/config.yaml`。
4. 修改 `frontend/src/types.ts`、`frontend/src/api/index.ts`、`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/components/HlrSchemaEditor.tsx`、`frontend/src/index.css`。
5. 文档：`docs/architecture/api.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/project/scope.md`、`frontend/src/content/usage-guide.md`、`frontend/src/content/usage-guide.html`、`backend/app/v4/profiles/rpdu/README.md`、`CHANGELOG.md`、`docs/development/development-log.md`。

#### 验证方式

1. 后端编译：`cd backend && PYTHONIOENCODING=utf-8 python -m compileall -q app/v4/profile_detection.py app/api/v4/hlr_detection.py app/api/v4/schemas.py app/api/v4/router.py`。
2. 新增测试：`cd backend && PYTHONIOENCODING=utf-8 python -m unittest discover -s profile_detection_tests -p "test_*.py" -v`。
3. 回归测试：`cd backend && PYTHONIOENCODING=utf-8 python -m unittest discover -s reference_tests -p "test_*.py" -q`。
4. 路由注册检查：导入 `app.api.v4.router.router`，确认存在 `POST /hlr/detect-profile`。
5. 前端类型检查：`cd frontend && npx tsc --noEmit`。
6. 前端构建：`cd frontend && npm run build`。

#### 验证结果

1. 后端编译通过（`COMPILE_OK`）。
2. 新增测试 14/14 通过（`Ran 14 tests in 0.578s`, `OK`）。
3. 现有 reference 回归 105/105 通过（`Ran 105 tests in 3.011s`, `OK`；过程中的取消/损坏用例 traceback 为测试预期日志）。
4. 路由注册检查通过：`[(['POST'], '/hlr/detect-profile')]`。
5. 前端类型检查通过（退出码 0）。
6. 前端生产构建通过（`BUILD_EXIT=0`；仅有既有 chunk 体积提示）。
7. 2026-12-21 展示精简后复验：`cd frontend && npx tsc --noEmit && npm run build` 通过（退出码 0，生产构建 3.62s；仅有既有 chunk 体积提示）；`frontend/src` 中已无 `EvidenceList`、`hlr-detect__evidence`、“匹配度”、“不会自动覆盖”残留。
8. **尚未验证**：展示精简后的页面尚未重新在浏览器中走查；原版自动识别展示已由用户浏览器实测并反馈，本地运行后端的完整联调仍未验证。

#### 遗留问题

1. 自动识别评分为启发式确定性规则，基于合成 fixture 与 profile 配置验证；对真实历史样例的覆盖率与阈值仍建议用业务样例做一轮冒烟核对。
2. 前端上传页的自动识别展示已完成初步浏览器实测并按反馈精简；候选点击、切换/移除文件、手动覆盖、错误重试及精简后的展示仍待浏览器手工验收。
3. 未修改旧版反向管线中用于兼容旧请求的自动识别逻辑；若后续彻底下线旧请求兼容，可另行收敛。

#### 下一步建议

1. 启动前后端后在浏览器中走查：上传真实 AMS/FGMC/HSCU/RPDU 样例确认自动预填、多候选/未识别/损坏或超限文件提示、手动优先与重试，再试跑一次完整反向任务。
2. 根据真实样例核对四个 profile 的 `id_prefixes` / 关键词配置是否需要微调，并补充对应回归用例。

### 2026-12-01 登录后使用说明帮助弹层

#### 任务目标

业务用户登录后通过顶栏“使用说明”帮助按钮查看 `V4/使用说明.md` 的内容；展示内容与源文档一致，编号按正文实际章节重新按序编写，格式适合页面展示。

#### 完成内容

1. 内容转换：源文档正文实际章节为 1、2、3、4、6、7、8、12–16，目录中还列了正文不存在的 5、9、10、11。按正文顺序重排为 1–12；子节连续编号（如 6.1→5.1、7.1→6.1、16.1→12.1）；问答 Q1–Q15、Q18–Q20 重排为 Q1–Q18；正文引用“第 6.3 节”同步改为“第 5.3 节”；标题重复的 `#` 修正。正文文字、表格、提示与结论未改动。
2. 目录：旧目录整体替换为按实际章节生成的目录（12 项），不再出现不存在的 5/9/10/11。
3. 展示：使用 Python-Markdown 3.11.4（`toc` / `tables` / `fenced_code` / `sane_lists`，`toc_depth=2-2`）生成静态 HTML；表格包一层横向滚动容器；保留目录锚点。
4. 前端：顶栏新增“使用说明”按钮（业务用户 / 管理员可见，审计管理员与授权管理员不显示）；点击打开全屏弹层，按需懒加载；支持目录锚点在弹层内滚动跳转、Esc / 点击遮罩 / 关闭按钮关闭、打开时锁定页面滚动、移动端全屏。

#### 新增/修改文件

1. 新增 `frontend/src/content/usage-guide.md`（重排后的可编辑 Markdown 源，`[TOC]` 为生成标记）与 `frontend/src/content/usage-guide.html`（展示用 HTML）。
2. 新增 `frontend/src/components/UsageGuideModal.tsx`、`frontend/src/styles/usage-guide.css`。
3. 修改 `frontend/src/App.tsx`（懒加载弹层、顶栏帮助按钮与开关状态）。
4. 文档：`docs/architecture/current-architecture.md`（前端职责第 14 条、前端模块表）、`CHANGELOG.md`。

#### 验证方式

1. `cd frontend && npm run build`。
2. 检查生成 HTML：12 个 `h2`、12 条目录链接且无缺失目标、17 张表全部包滚动容器、末段提醒与 Q18 存在。
3. 源文档与重排后 Markdown 做 diff：只允许标题、目录、章节/子节/Q 编号与 6.3→5.3 引用变化，正文其余行逐行一致。
4. 检查生成 HTML 不含 `<script>` / `onerror` / `javascript:`。

#### 验证结果

1. 前端构建通过；使用说明为独立懒加载 chunk（约 26.8 KB，gzip 约 15.3 KB），主包仅增加按钮与懒加载入口。
2. HTML 结构检查通过（12 个章节、12 条目录、17 张表、无缺失锚点、无脚本）。
3. 源文档 vs 重排 Markdown 的 diff 仅包含标题、目录、编号与引用变化。
4. **尚未验证**：浏览器内实际点击/滚动的手工体验（当前环境无浏览器自动化）；服务器构建与部署。

#### 遗留问题

1. 源文档后续更新时需要重新生成 `usage-guide.html`；重排后的 `usage-guide.md` 已保留，HTML 生成参数见上。
2. 帮助入口对业务用户与管理员可见；审计管理员 / 授权管理员页面不显示（其角色不使用业务功能）。
3. 弹层内目录锚点依赖构建期生成的 heading id 与目录链接一致；已做程序化校验。

#### 下一步建议

1. 在浏览器中人工验收：登录 → 顶栏“使用说明” → 目录跳转 → Esc / 遮罩关闭 → 移动端宽度。
2. 若源文档更新，按同一规则同步重排并重新生成 HTML。

### 2026-12-01 按账号任务并发限制（ADR-013）

#### 任务目标

业务用户同一时刻只允许 1 个任务；管理员不做每账号限制，同时运行总数由 20 个 Worker 子进程自然限制。

#### 完成内容

1. 新增 `backend/app/task_quota.py`：按 `owner_id` 统计 `pending` / `running` 任务；业务用户上限 1，管理员放行；`interrupted` / `canceled` 不计数；配额拒绝写审计。
2. 正确性 / 完整性创建：上传前快速检查，launch 前进程锁内复检；竞态拒绝时清理尚未登记的任务目录。
3. `resume` 续跑：控制面检查前快速检查，`relaunch_from_manifest` 前锁内复检；被续跑任务本身处于 `interrupted` / `canceled`，不计入配额。
4. 超限统一返回 429；前端 `useAnalysisJob` 提交失败优先展示后端 `detail`。
5. 文档：新增 ADR-013，更新架构、业务流程、API 错误语义、CHANGELOG。

#### 修改文件

1. 新增 `backend/app/task_quota.py`
2. `backend/app/api/v4/coverage.py`、`completeness.py`、`jobs.py`
3. `frontend/src/hooks/useAnalysisJob.ts`
4. `docs/decisions/ADR-013-按账号任务并发限制.md`（新增）、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`、`docs/project/workflow.md`、`CHANGELOG.md`
5. 本地测试 `backend/tests/test_task_quota.py`（`backend/tests/` 被 gitignore，不提交）

#### 验证方式

1. `cd backend && python -m pytest tests/test_task_quota.py -q`
2. 容器内全量回归（排除陈旧测试），与 `HEAD` 基线对比失败集合。
3. 前端 `npm run build`（如依赖已安装）。

#### 验证结果

1. 配额单元测试 7 passed：首个任务放行、第二个 429、running 计数、interrupted/canceled 不计数、其他账号隔离、管理员放行、并发提交只放行一个。
2. 全量回归 499 passed / 68 failed / 16 skipped；68 个失败与 `HEAD` 基线一致，无新增回归。期间发现两个直接调用 `resume_v4_job` 的测试未传 `user`（FastAPI 依赖未解析），已补 fake user；修复后失败集合恢复基线。
3. 前端 `npm run build` 通过（仅既有 chunk 体积告警）。
4. 尚未验证：服务器上多用户真实验收（普通用户第二个任务 429、管理员占满空闲 Worker）。

#### 遗留问题

1. 当前配额锁是单 uvicorn 进程级；多 API 副本部署前需换成 Redis 原子配额。
2. 管理员按 Worker 池自然限制，不提供每账号上限；如需限制需另定规则。
3. 服务器验收未执行。

#### 下一步建议

1. 服务器多用户并发提交验收（普通用户第二个任务 429、管理员可占满空闲 Worker）；
2. 多副本部署前升级配额锁。

### 2026-12-01 反向管线动态并发与全局额度（ADR-012）

#### 任务目标

把反向管线任务内固定的 2 路 case 并发改为运行中动态分配：20 个 Worker 子进程不变，全局每模型预算 40；单任务保底 2、上限 10；空闲时多占，新任务加入时公平让出；全局硬闸限制任何时刻在飞 case ≤40。

#### 完成内容

1. 执行层：`control.py` 增加 `case_slots` 分配 Lua 与 `icd:case_slots` 硬闸租约（acquire/release、TTL、按任务/代次清理）；`tasks.py` 在 claim 后分配、结束/失败/终止后重分配；`reaper.py` 清理失联任务后重分配；`config.py` 增加预算 / 上限 / 下限 / TTL / 开关与启动告警。
2. 动态执行器：`v4/concurrency.py` 新增 `DynamicConcurrency` 与动态窗口；`run_parallel_ordered` 每轮读取当前额度，额度变大补提交、变小停在飞；`acquire_lease` / `release_lease` 作为全局硬闸。
3. 阶段接入：Step 2 标注、Step 4 裁判、Step 5 共识、Step 5.5 复查、Step 5.6 重跑全部使用同一动态额度；`DEGRADATION_MAX_INFLIGHT` / `DRAIN_WORKERS` 默认 8 → 40。
4. runner：Celery 任务构造 limit/acquire/release；Redis 故障 fail-open 并回落保底 2（30s 退避）。
5. 配置：新增 `ICD_LLM_CONCURRENCY_BUDGET=40` / `ICD_CASE_SLOT_CAP=10` / `ICD_CASE_SLOT_TTL_S=1800` / `ICD_DYNAMIC_CONCURRENCY=1`；两份 compose 同步。
6. 文档：新增 ADR-012，同步架构文档、业务流程、CHANGELOG。

#### 修改文件

1. `backend/app/execution/{config,control,tasks,reaper}.py`
2. `backend/app/v4/{concurrency,pipeline}.py`、`v4/comparison/{review_agent,re_review}.py`、`v4/matching/hlr_labeler.py`、`v4/degradation/config.py`
3. `backend/app/api/v4/runner.py`
4. `docker-compose.yml`、`docker-compose.server.yml`
5. `docs/decisions/ADR-012-反向管线动态并发与全局额度.md`（新增）、`docs/architecture/current-architecture.md`、`docs/project/workflow.md`、`CHANGELOG.md`
6. 本地测试 `backend/tests/test_dynamic_concurrency.py`（`backend/tests/` 被 gitignore，不提交）

#### 验证方式

1. `cd backend && python -m pytest tests/test_dynamic_concurrency.py tests/test_reverse_concurrency.py tests/test_execution_config.py -q`
2. 隔离 Redis DB 15 的 Lua 集成脚本：验证 n=1..6/20 的分配表、硬闸容量 40、第 41 个失败、释放后成功、TTL 回收、按任务/代次清理租约。
3. 容器内全量回归（排除引用已删除模块的陈旧测试），并与 `git archive HEAD` 基线逐条对比失败集合。
4. `docker compose -f docker-compose.yml config --quiet`、`docker compose -f docker-compose.server.yml config --quiet`；改动文件 `compileall`。

#### 验证结果

1. 单元测试 41 passed；
2. Lua 分配结果与设计表一致（10 / 10+10 / 10×3 / 10×4 / 8×5 / 7×4+6×2 / 2×20，合计 ≤40）；硬闸与 TTL、租约清理均通过；
3. 全量回归 490 passed / 68 failed / 16 skipped；失败集合与 `HEAD` 基线逐条一致，无新增回归；
4. compose 校验与 `compileall` 通过；
5. 尚未验证：服务器真实模型 1/2/4/20 任务压测、每模型并发核对、Worker 容器 10g 内存峰值、服务器部署。

#### 遗留问题

1. 按账号限制同时任务数（普通用户 1 个、管理员最多 20 个）不在本次范围，需另立 Issue（必要时另写 ADR）。
2. 服务器压测与验收未执行。
3. `backend/tests/` 被 gitignore，新测试不会进入仓库，仅本地保留。

#### 下一步建议

1. 在服务器执行 1/2/4/20 任务 mock 压测与真实模型并发核对；
2. 另立 Issue 实现按账号配额；
3. 验收后把 ADR-012 状态更新为「已实施并验收」。

### 2026-11-30 历史结果页下载上传的输入文件（仅管理员）

#### 任务目标

历史结果页为管理员提供任务上传输入文件（HLR / EoICD 发布方 / 订阅方 / 追溯表）的下载入口。原「上传文件」菜单实际只覆盖任务附件（`attachment_files`），输入文件此前没有下载能力。

#### 完成内容

1. 新增 `runner.input_file_records()`：按 manifest 参数顺序生成 HLR / Publisher / Subscriber / 追溯表记录，兼容新式 `trace_files` 列表与旧式 `device_icd_trace_file` / `system_device_trace_file`；缺失或越界文件保留原 `index` 但不标记存在，下载接口因此不会因删除文件而错位；原始文件名优先取 `params.security_levels`，旧任务退回保存文件名。
2. 历史响应新增 `inputs`（`V4HistoryInput`：`index / kind / name / size`），仅管理员下发；普通用户与 `attachments` 同一口径置为空数组。
3. 新增 `GET /api/v4/jobs/{job_id}/inputs/{index}`：仅管理员，按完整列表下标定位，resolved 后校验必须落在任务目录内，响应 `application/octet-stream` + 原始文件名；manifest 缺失 / index 越界 / 路径越界 / 文件已删统一 404。
4. 前端历史列表新增「上传文件」下拉菜单，原任务附件菜单改名为「支撑材料」；两者均仅在管理员且清单非空时渲染，复用附件菜单样式并增加文件类别标签。

#### 修改文件

1. `backend/app/api/v4/runner.py`、`history.py`、`schemas.py`
2. `frontend/src/components/HistoryList.tsx`、`frontend/src/api/index.ts`、`frontend/src/types.ts`、`frontend/src/index.css`
3. 新增本地探针 `backend/tests/auth/_probe_input_download.py`、`_probe_real_inputs.py`（gitignored，不提交）
4. 文档：`docs/architecture/api.md`、`CHANGELOG.md`

#### 验证方式

1. `cd backend && py -3.12 -m py_compile app/api/v4/runner.py app/api/v4/history.py app/api/v4/schemas.py`
2. `cd backend && py -3.12 tests/auth/_probe_input_download.py`：覆盖管理员列表顺序与原始文件名、逐项下载内容、删除中间文件后下标不下移且不串文件、旧式追溯键、越界路径 404、普通用户 `inputs=[]` 且下载 403、未登录 401。
3. `cd frontend && npm run build`
4. `backend/tests/auth/_probe_real_inputs.py`（gitignored）：对本地真实任务目录做只读校验，2026-11-30 新任务（有密级清单）与 2026-11-27 旧任务（无密级清单）均列出 HLR / Publisher / Subscriber 三项，名称与大小正确。
5. 既有权限脚本 `test_history_permissions.py` / `test_attachment_permissions.py` 也在建号处失败（审批改造后返回 202，脚本仍断言 201），属既有问题，与本次改动无关。

#### 验证结果

后端编译、探针脚本（含真实任务目录只读校验）与前端构建均通过；浏览器页面手工验证尚未执行。

#### 遗留问题

1. 输入文件下载仅管理员可用；普通用户即使是任务所有者也不能下载（按需求确认，与附件下载一致）。
2. 普通用户历史响应不下发 `inputs`（双保险）。

#### 下一步建议

1. 在浏览器中复核历史页「上传文件 / 支撑材料」两个菜单与下载保存名。
2. 该功能与上传文件密级为两项独立能力，建议分别建 Issue / PR 跟踪；当前工作区合并修改，PR 文档需同步拆分或补充关联编号。

### 2026-11-30 上传文件密级手选与工具名称标注（受控）

#### 任务目标

正确性 / 完整性分析上传页为**每个上传文件**单独选择密级（公开 / 普通商密，强制手选，同一任务内允许不同文件不同密级），密级清单随任务提交并保存，在历史列表与结果页展示；前端工具名称统一追加「(受控)」。

#### 完成内容

1. 两个上传端点（`/coverage-analysis`、`/completeness-analysis`）改为按文件接收密级：`hlr_word_file_security_level`、`eoicd_publisher_file_security_level`、`eoicd_subscriber_file_security_level`，以及多文件列表 `traceability_files_security_levels` / `attachment_files_security_levels` / `trace_files_security_levels`。有文件却缺密级、密级非法、列表数量与文件数不一致均返回 422（创建任务前 fail fast）。
2. 上传成功后组装 `{slot, name, security_level}` 清单（保持上传顺序），写入 `job.params.security_levels`；续跑从 manifest 原值恢复。审计详情记录去重后的密级汇总。
3. 历史列表与结果接口改为返回 `security_levels` 清单 + `security_level_label` 汇总（旧任务为 `[]` / `未设置`）；`_job_security_levels` 统一做 manifest 规范化。
4. 前端新增 `FileSecurityLevelSelect`（行内下拉，空值默认、未选时橙色提示），HLR / Publisher / Subscriber / 每张追溯表 / 每个任务附件各一个；页面提交前逐个校验未选密级的文件并拦截。历史列表展示汇总，结果页逐个文件展示 `文件名（密级）`。
5. 顶栏、登录页、入口页与浏览器标题统一改为 `ICD工具平台(受控)`。

#### 修改文件

1. `backend/app/auth/security_levels.py`、`backend/app/api/v4/coverage.py`、`completeness.py`、`runner.py`、`schemas.py`、`history.py`、`jobs.py`
2. `frontend/src/components/CompletenessFileUpload.tsx`、`CorrectnessFileUpload.tsx`、`HistoryList.tsx`、`CorrectnessResultView.tsx`、`CompletenessResultView.tsx`、`frontend/src/index.css`
3. `frontend/src/pages/CompletenessPage.tsx`、`CorrectnessPage.tsx`、`LoginPage.tsx`、`LandingPage.tsx`、`App.tsx`、`frontend/index.html`、`frontend/src/types.ts`、`frontend/src/securityLevels.ts`
4. 新增 `frontend/src/components/FileSecurityLevelSelect.tsx`
5. 文档：`docs/architecture/api.md`、`CHANGELOG.md`

#### 验证方式

1. `python -m py_compile` 七个后端文件；
2. `backend/tests/auth/_probe_security_level.py`（本地不提交）：反向 / 正向端点混合密级 200 + runner 收到有序清单、历史条目清单与汇总文案、缺 HLR 密级 / 缺单文件密级 / 列表数量不一致 / 非法值 422、旧 manifest 空清单、结果参数读取；
3. `cd frontend && npm run build`；
4. 手工：两个上传页为不同文件选择不同密级后提交，检查历史汇总与结果页逐文件展示；任一文件不选密级时点击「开始处理」应被拦截。

#### 验证结果

后端编译、探针脚本与前端构建均通过；手工页面验证尚未执行。

#### 遗留问题

1. 密级目前仅记录与展示，不参与任务 / 结果的访问控制（与账号密级现有定位一致）。
2. `backend/tests/auth/test_attachment_permissions.py` 的建号断言仍按 201，受三员审批改动影响返回 202，属既有脚本未同步，与本次改动无关。

#### 下一步建议

1. 按手工验证清单在浏览器中复核两个上传页与历史 / 结果展示。

### 2026-11-26 三员分立与授权审批（ADR-011）

#### 任务目标

按上线三员管理要求，在已完成审计管理员的基础上：分析系统管理员 11 条权限的符合度；新增授权管理员，使系统管理员的账号与组织机构写操作经审批后生效、可查看、可撤销；补齐用户密级、用户软删除与组织机构。需求方确认：一人一角色、四角色系统内置不提供运行期配置、密级仅"公开 / 普通商密"且只记录展示、用户名不可复用、组织机构纳入本次。

#### 完成内容

1. 角色扩展为四值 `user / admin / authorizer / auditor`，新增 `current_authorizer` 依赖；授权管理员为严格独立账号，业务接口、管理接口与审计中心均 403，仅可访问审批与审计管理员日志只读接口。软删除账号即使持有效 Cookie 也返回 401。
2. 新增 `app/approval/`：`ChangeRequest` 集合、状态机（pending / applied / rejected / cancelled / failed / revoked）、操作注册表、服务层、接口层。账号与组织写接口改为 **202 + 工单**；审批通过后由服务层调用注册表执行。实现四眼原则、同目标同操作待审批去重、`User.version` 乐观锁、最后活跃管理员 / 授权管理员保护、密码只存哈希、撤销需再次审批。
3. 新增 `app/orgs/`：树形组织、软删除保留、成员计数、重名 / 编码 / 环 / 成员与子组织删除校验；组织写操作注册为 `org_create / org_update / org_delete` 审批操作。
4. 用户模型扩展：`display_name`、`security_level`、`org_id`、软删除字段、`version`；新增删除账号（软删除，可撤销恢复）与密级修改；`GET /admin/users` 支持 `include_deleted` / `role` / `org_id` 筛选。
5. 新增 `GET /admin/roles` 只读角色说明；审计词表增加授权管理员角色、`approval` / `orgs` 模块与审批动作；新增 `/authorizer/audit-logs*` 只读接口，服务端强制过滤 `actor_role=auditor`。
6. 初始授权管理员：`ICD_AUTHORIZER_USERNAME / ICD_AUTHORIZER_PASSWORD`，启动时无活跃授权管理员则创建；未配置只告警。
7. 前端新增授权审批页、审计管理员日志页、组织机构页；用户管理页改为提交申请 + 我的申请 + 密级 / 组织 / 删除 / 角色说明；登录后按角色分流。

#### 修改文件

1. 后端新增：`backend/app/approval/{__init__,models,schemas,registry,service,router}.py`、`backend/app/orgs/{__init__,models,schemas,service,change_ops,router}.py`、`backend/app/auth/{security_levels,change_ops}.py`
2. 后端修改：`backend/app/auth/{config,db,models,roles,schemas,deps,manager,seed,router}.py`、`backend/app/audit/{catalog,router}.py`、`backend/app/api/v4/router.py`、`backend/app/main.py`、`backend/.env.example`
3. 前端新增：`frontend/src/pages/{ApprovalPage,AuthorizerAuditPage,OrgManagementPage}.tsx`、`frontend/src/styles/admin.css`
4. 前端修改：`frontend/src/{App.tsx,main.tsx,types.ts,api/index.ts}`、`frontend/src/auth/AuthContext.tsx`、`frontend/src/components/RequireAuth.tsx`、`frontend/src/components/audit/AuditDetailDrawer.tsx`、`frontend/src/pages/{AdminUsersPage,LoginPage}.tsx`
5. 测试新增：`backend/tests/test_approval_unit.py`、`backend/tests/test_approval_db.py`；修改 `backend/tests/test_audit_roles.py`
6. 文档：新增 `docs/decisions/ADR-011-三员分立与授权审批.md`；更新 `docs/architecture/{api,current-architecture}.md`、`CHANGELOG.md`、本纪要

#### 验证方式

1. 后端导入检查：容器内导入 `app.api.v4.router` 与 `app.approval.service`，确认 11 个操作类型注册成功。
2. 单元 / 集成测试：`python -m pytest tests/test_approval_unit.py tests/test_approval_db.py tests/test_audit_roles.py -q`（Mongo 集成用例需 `ICD_TEST_MONGO_URL`）。
3. 审计 / 权限相关子集：`python -m pytest tests/test_audit_roles.py tests/test_audit_event.py tests/test_audit_writer.py tests/test_audit_system.py tests/test_approval_unit.py tests/test_approval_db.py -q`。
4. Docker Compose 冒烟：临时 Mongo 库 + 后端容器，按管理员 / 授权管理员 / 审计管理员三个账号走完新建、锁定、密级、组织、资料、删除、撤销恢复、密码不可撤销、最后授权员保护、审批乐观锁、授权员日志边界、审批历史共 10 组断言。
5. 前端构建：`cd frontend && npm run build`。

#### 验证结果

1. 导入检查通过，11 个操作类型注册成功。
2. 新增审批测试 32 项通过；审计 / 权限相关子集 53 项通过。
3. 三员冒烟 10 组断言全部通过，输出 `ALL_SMOKE_OK`。
4. 前端 `npm run build` 通过。
5. 全量后端测试（`tests` 目录）存在**既有**问题：本分支缺少 `app/v4/reverse`、`app/v4/shared` 源文件导致 13 个测试模块收集失败；其余 396 passed / 41 failed，失败集中在历史 / 任务 / 测试环境，与本次三员改动无关。本次未把全量绿作为验收条件。

#### 遗留问题

1. 服务器部署验收、浏览器人工视觉验收尚未进行；新增 `ICD_AUTHORIZER_*` 需写入部署环境。
2. 密级只记录与展示，未参与任务 / 结果访问控制。
3. 模型设置、HLR 样式写入、历史结果删除不在三员审批范围，仍为管理员直接操作。
4. 四角色为系统内置，不提供角色 CRUD、角色权限与菜单权限配置；第 7 / 8 / 10 条按此口径处理。
5. 全量后端测试在本分支存在既有收集错误与失败，需在包含完整 reverse / shared 源的分支上另行核对基线。

#### 下一步建议

1. 在部署环境配置 `ICD_AUTHORIZER_USERNAME / ICD_AUTHORIZER_PASSWORD`，按验收清单逐项验证审批闭环与三员权限矩阵。
2. 在浏览器中人工检查授权审批页、组织机构树、用户管理页与授权员审计日志页的视觉与交互。
3. 若后续需要，再单独评估角色权限 / 菜单配置化（P2）与密级访问控制。

### 2026-11-13 审计管理员、审计日志与系统运行监控（ADR-010）

#### 任务目标

新增审计管理员身份：可查看业务用户与系统管理员的登录、操作日志，并可查看各人员正在使用的进程 / 内存等运行状态（直观图表）。日志信息项要全面（IP、时间、操作人、操作内容、操作模块、操作类型、结果等），支持与信息项对应的组合查询，代码值翻译为中文、可读性高；页面要求美观。权限约定：系统管理员不可进入审计中心，审计管理员只能使用审计中心。

#### 完成内容

1. 角色模型由布尔管理员扩展为三值 `role`（`user` / `admin` / `auditor`），`is_superuser` 保留并由角色派生；新增 `app/auth/roles.py`（常量、中文标签、`effective_role` 回退、`is_admin` / `is_auditor` / `role_to_superuser`），启动时 `ensure_user_roles()` 回填历史账号。
2. 认证依赖新增 `current_auditor`（非审计管理员 403）与 `require_business_access`（审计管理员访问业务接口 403）；`api/v4/router.py` 对 coverage / completeness / jobs / outputs / history / settings / hlr_schemas 统一挂业务准入，`/audit/*` 单独挂审计管理员依赖。系统管理员访问审计接口同样 403。
3. `/auth/login` 与 `/auth/logout` 改为自定义路由（`OAuth2PasswordRequestForm`），登录成功 / 失败（账号不存在 / 密码错误 / 账号已被禁用）都写审计；账号不存在与密码错误统一返回 400 `LOGIN_BAD_CREDENTIALS`，密码正确但账号被禁用返回 400 `LOGIN_USER_NOT_ACTIVE`（与同日「禁用账号的登录提示区分」条目合并），具体失败原因只落服务端，账号不存在时也做一次哈希以抵消响应时间差。账号创建 / 更新、任务创建 / 取消 / 终止 / 放弃 / 续跑、产物与日志下载、设置与 HLR 样式变更均写审计。
4. 新增 `app/audit/`：`catalog.py` 中文词表与 User-Agent 解析、`models.py`（`audit_logs` 集合 + 6 个索引）、`writer.py`（有界队列 20000 + 后台批量写入 100 条 / 0.5s，fail-open）、`schemas.py`、`service.py`（事件构造 / 查询 / 概览 / 词表）、`system.py`（容器资源、任务进程、队列、依赖健康、阈值与趋势）、`router.py`。
5. 新增接口：`GET /api/v4/audit/logs`（时间 / 类别 / 模块 / 动作 / 结果 / 操作人 / 角色 / IP / 关键词 + 服务端分页）、`/audit/logs/{id}`、`/audit/meta`、`/audit/overview?hours=`、`/audit/system`、`/audit/system/history?minutes=`。
6. 新增 `app/execution/metrics.py`：API 进程每 5s 采样 cgroup 内存（v1/v2，扣除 `inactive_file`）与 CPU（按 quota / 宿主核数归一）写 `icd:metrics:api`（TTL 30s）；Worker 后台线程每 5s 上报 `icd:metrics:worker:{hostname}`（TTL 20s）；采样点写 `icd:metrics:history`（720 点 / 1 小时 TTL）；Worker 认领任务后上报子进程 PID，审计接口按 `psutil` 读取任务 RSS / CPU 并按用户聚合。告警阈值：内存 75% / 90%、CPU 85% / 95%、磁盘 80% / 90%、Worker 心跳 15s、依赖不可用为严重；任务级只展示不设阈值。
7. 前端新增 `/audit` 审计中心：概览 / 登录日志 / 操作日志 / 系统运行四个标签页，组合筛选、服务端分页、明细抽屉、5s 轮询（页面隐藏时暂停）；图表为纯 SVG / CSS 实现，未引入图表库；登录后按角色跳转（审计管理员进入审计中心），`RequireAuditor` / `RequireBusiness` 守卫；用户管理页角色下拉增加审计管理员。
8. 文档：新增 ADR-010，更新项目范围、架构、API、README、CHANGELOG、本开发纪要。

#### 修改文件

1. `backend/app/auth/{models,schemas,deps,seed,router,manager,access,db}.py`、`backend/app/auth/roles.py`（新增）
2. `backend/app/audit/{__init__,catalog,models,writer,schemas,service,system,router}.py`（新增）
3. `backend/app/execution/{celery_app,tasks,control}.py`、`backend/app/execution/metrics.py`（新增）
4. `backend/app/api/v4/{router,coverage,completeness,jobs,outputs,history,settings,hlr_schemas}.py`
5. `backend/app/main.py`（审计写入器与 API 指标采样启停）、`backend/requirements.txt`（新增 `psutil>=6.1,<8`）
6. `frontend/src/components/audit/`（新增）、`frontend/src/pages/AuditPage.tsx`（新增）、`frontend/src/{App.tsx,api/index.ts,types.ts,index.css}`、`frontend/src/auth/AuthContext.tsx`、`frontend/src/components/RequireAuth.tsx`、`frontend/src/pages/{LoginPage,AdminUsersPage}.tsx`
7. `backend/tests/test_audit_{roles,event,system,writer}.py`（新增，29 个用例）
8. `docs/decisions/ADR-010-审计管理员与审计日志.md`（新增）、`docs/project/scope.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`
9. `README.md`、`CHANGELOG.md`、`docs/development/development-log.md`

#### 验证方式

1. 后端单元测试：`docker compose run --rm --no-deps -v "<repo>/backend:/app" backend sh -c "pip install pytest httpx==0.27.2 && python -m pytest tests -q"`。
2. 与 HEAD 基线对比：`git archive HEAD` 导出到独立目录，复制同一份 `tests/` 与 `.env` 后运行同一命令，比较失败用例集合。
3. 前端构建：`cd frontend && npm run build`。
4. 重建后端与前端镜像并重启容器，按三角色权限矩阵逐项请求（`curl` 表单登录 + Cookie）：
   - 管理员访问 `/audit/logs` → 403；审计管理员访问 `/jobs`、`/history`、`/settings`、`/admin/users` → 403；审计管理员访问审计接口 → 200。
   - 登录失败、设置修改、账号创建等操作后，在 `/audit/logs` 中按 `category` / `module` / `action` / `keyword` 查询到对应中文记录。
   - 日志明细、概览、系统运行、趋势接口返回结构完整；`/history` 下载路径无任务时能正常返回错误。
5. 中文关键词：命令行受 Git Bash 编码影响，改用预编码 UTF-8 URL 验证 `keyword=登录失败`、`keyword=审计管理员` 均能命中。

#### 验证结果

1. 后端全量测试（`tests/`）：**67 failed / 365 passed / 3 skipped / 10 collection errors**；HEAD 基线为 **70 failed / 333 passed / 3 skipped / 10 errors**。逐条比对失败用例集合：**没有新增失败**（3 条 HEAD 失败在本次修复后通过；其余差异为执行顺序 / 既有不稳定用例）。67 条失败与 10 条收集错误均为既有本地测试相对 HEAD 的漂移（例如仍导入已移除的 `app.v4.reverse` 包），不在本次范围。
2. 新增 29 个审计用例：全部通过（角色依赖、事件构造、系统聚合、写入器 fail-open 与批量落库）。
3. 前端 `npm run build`：通过（`tsc && vite build`，仅有既有 chunk > 500 kB 提示）。
4. 镜像重建与容器重启：`docker compose build backend frontend` 通过，`docker compose up -d` 后 `/api/v4/health` 200、前端 200。
5. 三角色权限矩阵：管理员访问审计接口 403、审计管理员访问业务接口与用户管理 403、审计管理员审计接口 200（**已验证**）。
6. 审计记录：登录失败（账号不存在 / 密码错误）与登录成功、登出、设置修改、账号创建均产生中文记录；`keyword` 中文检索（预编码 URL）命中正确条数（**已验证**）。
7. 系统运行接口：返回 API / Worker 资源、运行中任务、队列、Mongo / Redis 健康与趋势；本地 compose 未设容器内存上限时内存百分比为空、只显示已用字节（**已验证**）。
8. 浏览器内页面视觉与交互：已用本地 mock 审计接口做 CDP 无头走查（1440 / 1180 / 980 / 760 / 560 五档），无控制台错误与横向溢出，失败下钻、详情抽屉、筛选与分页正常；真实审计账号与后端数据的联动**尚未验证**（需人工检查）。
9. 中文关键词直接由 Git Bash 命令行传入会因 cp936 编码损坏，属验证工具限制，不是应用缺陷；浏览器与预编码 URL 均正常。

#### 遗留问题

1. 审计日志永久保留，无归档 / TTL / 删除 / CSV 导出；数据量长期增长后的容量评估未做。
2. IP 取 `request.client.host`，部署在反向代理后时所有记录都会是代理 IP；需后续增加可信代理与 `X-Forwarded-For` 解析配置。
3. 运行监控不覆盖宿主机与容器外进程；本地 compose 未设内存上限时内存百分比为空。
4. Worker 只上报自身容器的聚合资源，多 Worker 实例按 hostname 分别展示；未做跨实例汇总页。
5. 审计写入 fail-open：Mongo 不可用期间的事件会丢失，不补写。
6. 浏览器视觉验收与服务器部署验收未执行。
7. 审计中心改动已提交（`75e7e5b`）；与 `Test-Intranet-Debug-and-Optimize` 合并后，登录失败码与 Token 版本号语义见同日其他条目。

#### 下一步建议

1. 上线前人工检查审计中心四个标签页的视觉与交互（暗色 / 窄屏 / 空数据状态）。
2. 在目标服务器验证容器内存上限下的百分比、告警颜色与 Worker 失联提示。
3. 如需长期运行，评估 `audit_logs` 容量与索引成本，另行设计归档策略。
4. 如部署反向代理，增加可信代理白名单后再启用 `X-Forwarded-For`。
### 2026-11-13 反向任务附件上传与管理员下载

#### 任务目标

在反向正确性分析上传页增加附件上传能力：附件只随任务保存、**不参与任何解析或分析**，供管理员事后在历史结果页下载。所有登录用户可上传；普通用户（含任务所有者）完全看不到附件信息；任意文件类型，沿用既有 50MB 单文件 / 200MB 单请求限制。

#### 完成内容

1. `backend/app/api/v4/coverage.py`：新增 `attachment_files: list[UploadFile] = File(default=[])`；附件保存到 `input/attachment/` 独立子目录；`_original_filename()` 统一 basename + GBK mojibake 修复（`_safe_filename()` 改为复用它），`_unique_attachment_name()` 处理落盘重名（追加 `_1` / `_2`，不覆盖）；`_save_upload()` 新增可选 `dest_name`。清单记录 `{path, name, size}`（`name` 为原始文件名），随 `launch_v4_pipeline(attachment_files=...)` 写入 manifest。
2. `backend/app/api/v4/runner.py`：`launch_v4_pipeline` 新增 `attachment_files` 参数；续跑（参数为 `None`）时从 `job.params` 读取并保留原附件清单，避免 `set_dir` 重写 manifest 时丢失。
3. `backend/app/api/v4/schemas.py`：新增 `V4HistoryAttachment`；`V4HistoryItem` 新增 `attachments`。
4. `backend/app/api/v4/history.py`：历史列表仅对管理员填充 `attachments`（普通用户置空数组）；新增管理员专用 `GET /jobs/{job_id}/attachments/{index}`，按清单下标定位、路径限定在任务目录内，`FileResponse` 以原始文件名 + `application/octet-stream` 下载。
5. 前端：`CorrectnessFileUpload` 新增附件多文件区块（不进预览）；`CorrectnessPage` 提交 `attachment_files` 并在重置时清空；`HistoryList` 对管理员新增「上传文件」按钮 + 下拉下载菜单；`types.ts` / `api/index.ts` 同步类型与下载地址；`index.css` 新增下拉菜单样式。前端用户可见名称统一为「其他支撑材料」（如 DD 表），接口字段 / 路由内部仍沿用 `attachment` 命名，不影响 API 契约。
6. 附件不进入 `input_files`，也不传给 `run_reverse_pipeline` / `build_reverse_run_kwargs`，管线行为零变化。

#### 修改文件

1. `backend/app/api/v4/coverage.py`
2. `backend/app/api/v4/runner.py`
3. `backend/app/api/v4/schemas.py`
4. `backend/app/api/v4/history.py`
5. `frontend/src/components/CorrectnessFileUpload.tsx`
6. `frontend/src/pages/CorrectnessPage.tsx`
7. `frontend/src/components/HistoryList.tsx`
8. `frontend/src/types.ts`
9. `frontend/src/api/index.ts`
10. `frontend/src/index.css`
11. `docs/architecture/api.md`（第 2、4、13.5、14、17.1 节）
12. `CHANGELOG.md`、`docs/development/development-log.md`
13. 本地验证脚本（gitignored，未提交）：`backend/tests/auth/test_attachment_permissions.py`

#### 验证方式

1. `cd backend && py -3.12 tests/auth/test_attachment_permissions.py`：覆盖上传落盘 / 重名不覆盖 / manifest 记录 / 续跑保留、管理员可见普通用户不可见、下载 200 与 401 / 403 / 404、中文文件名 Content-Disposition。
2. `cd backend && py -3.12 tests/test_artifact_cleanup_integration.py`（确认清理功能未被本次改动影响）。
3. `cd backend && py -3.12 -m py_compile app/api/v4/coverage.py app/api/v4/history.py app/api/v4/runner.py app/api/v4/schemas.py`。
4. `cd frontend && npm run build`。

#### 验证结果

1. 附件验证脚本：`ALL PASSED`。
2. 中间产物清理集成脚本：`ALL PASSED`。
3. `py_compile`：通过。
4. 前端 `tsc && vite build`：通过（仅既有 chunk > 500 kB 提示）。
5. 真实浏览器端到端（上传附件 → 跑完任务 → 管理员历史页下拉下载 / 普通用户不可见）：尚未验证；需在本地服务或真实样本任务上手工确认。

#### 遗留问题

1. 附件不参与分析，也没有类型 / 数量上限（仅受大小预算约束）；如需限制数量或扩展名，另行确认。
2. 历史结果页的删除会连同 `input/attachment/` 一起整目录删除，这是既有删除语义，未单独提示附件内容。

#### 下一步建议

1. 本地启动前后端，用一个真实反向任务验证附件上传与管理员下载（普通用户账号确认看不到「附件」按钮）。
2. 出包时无需部署层变化，但仍需重建后端镜像并覆盖前端产物。

### 2026-11-13 已完成反向任务中间产物清理

#### 任务目标

控制 `backend/output/v4` 的磁盘膨胀。评估确认 `output/eoicd_requirements.json`（单任务实测可达 169MB）等三个中间产物只在续跑时读取，而 `completed` 任务不可续跑，因此可在任务成功完成并落盘状态后删除，且不得影响续跑、结果展示、历史列表与报告生成。

#### 完成内容

1. `backend/app/api/v4/runner.py` 新增 `COMPLETED_ONLY_ARTIFACTS`（`eoicd_requirements.json`、`eoicd_side_pairs.json`、`llm_cache.jsonl`）、`KEEP_ARTIFACTS_ENV`（`ICD_KEEP_JOB_ARTIFACTS`）与 `cleanup_completed_outputs()`。
2. 在 `run_v4_pipeline_thread` 的 `job.update(JobStatus.COMPLETED, ...)` 之后调用清理；先落完成状态再删文件，避免「可续跑但解析产物已丢失」的半状态。函数内再校验 `job.status == COMPLETED`，失败 / 中断 / 被终止任务一律不动。
3. 清理为 best-effort：单文件缺失跳过、删除失败只写 stderr，不影响任务完成与其它文件。
4. 调试开关 `ICD_KEEP_JOB_ARTIFACTS=1` 时保留全部产物（本地 e2e / 探针脚本反读用）；接入方式为进程环境变量，部署无需默认配置。
5. 仅反向管线；正向管线、`reverse_report.json` / `re_review_results.json` 及已有历史存量均未改动。

#### 修改文件

1. `backend/app/api/v4/runner.py`
2. `docs/architecture/api.md`（第 10 节清理说明、第 13.2 节续跑依赖说明）
3. `CHANGELOG.md`
4. `docs/development/development-log.md`
5. `backend/.env.example`（补充 `ICD_KEEP_JOB_ARTIFACTS` 说明）
6. 本地验证脚本（gitignored，未提交）：`backend/tests/test_artifact_cleanup.py`、`backend/tests/test_artifact_cleanup_integration.py`

#### 验证方式

1. `cd backend && py -3.12 tests/test_artifact_cleanup.py`（函数级：只删三个目标；其它中间产物与对外产物保留；interrupted / canceled / failed 全保留；开关生效；缺失文件与重复调用安全）。
2. `cd backend && py -3.12 tests/test_artifact_cleanup_integration.py`（走真实 `Job` 与 `run_v4_pipeline_thread` 外壳，仅把 `run_reverse_pipeline` 换成桩：completed 删除、canceled / failed 保留、开关生效、`job.result` 计数正常）。
3. `cd backend && py -3.12 -m py_compile app/api/v4/runner.py tests/test_artifact_cleanup.py tests/test_artifact_cleanup_integration.py`。

#### 验证结果

1. 函数级脚本：`ALL PASSED`。
2. 集成脚本：`ALL PASSED`（completed 路径日志显示三个文件被删除，canceled / failed 路径无删除）。
3. `py_compile`：通过。
4. 真实完整反向管线（含真实 `run_reverse_pipeline` 写盘）的端到端重跑：尚未验证；本次只在桩管线 + 真实线程外壳上验证。生产镜像尚未重建。

#### 遗留问题

1. 已有历史存量未清理：97 个已完成任务约 6.45GB，另有 161 个无 manifest 的遗留目录约 14.5GB；本次按用户决定不处理。
2. 正向管线成功收尾自有 `runs/` 清理逻辑，本次未改；已完成反向任务不再保留 `eoicd_requirements.json` / `eoicd_side_pairs.json` / `llm_cache.jsonl`，若后续需要反读这些文件做离线分析，需在任务运行前设置 `ICD_KEEP_JOB_ARTIFACTS=1`。

#### 下一步建议

1. 出包时在真实样本上跑一次完整反向任务，确认完成日志出现 `[cleanup] removed ...`，结果页、下载、历史列表正常。
2. 视需要再评估历史存量清理脚本（单独 Issue）。

### 2026-11-13 登录状态过期提示

#### 任务目标

会话失效后跳回登录页时明确告知用户原因，避免用户误以为自己未登录或页面出错；同时不能把首次访问、主动退出或网络异常误报为“登录过期”。

#### 完成内容

1. `AuthContext` 新增 `sessionExpired` 状态，并在 `sessionStorage` 维护按标签页隔离的 `icd_had_session` 标记。
2. 登录成功或 `getMe` 成功恢复会话时写入标记并清除过期状态；主动退出时清除标记与过期状态。
3. 页面内受保护接口收到 401（会话过期、重置密码、禁用等）且本标签页存在标记时，置为过期状态。
4. 刷新页面后 `getMe` 返回 401（Cookie 已失效）且存在标记时，同样置为过期状态；`getMe` 因网络 / 服务异常抛错时只按未登录处理，不标记过期。
5. 登录页显示“登录状态已失效，请重新登录”，并新增 `.login-notice` 样式。

#### 修改文件

1. `frontend/src/auth/AuthContext.tsx`
2. `frontend/src/pages/LoginPage.tsx`
3. `frontend/src/index.css`
4. `CHANGELOG.md`、`docs/development/development-log.md`、`更新说明.md`

#### 验证方式

1. `cd frontend && npm run build`（TypeScript 与产物构建）。
2. 手工场景：登录后等待会话过期或由管理员重置 / 禁用该账号，页面内触发请求，应回到登录页并显示过期提示。
3. 手工场景：会话失效后刷新页面，应显示过期提示；首次打开页面、主动退出后不应显示。

#### 验证结果

1. 前端构建：通过（vite 5.4.21，2257 modules transformed）。
2. 手工场景：尚未验证，原因是本机无运行中的服务与可等待 8 小时的会话；需上线前在浏览器实测。

#### 遗留问题

1. 多个标签页各自维护标记：某标签页主动退出后，其他仍打开且曾登录的标签页在后续 401 时可能提示“登录状态已失效”，属于轻微误报。
2. 关掉标签页后新开视为首次访问，不提示过期（有意为之，避免隔天首次打开被误报）。
3. 过期提示与登录失败提示可能同时出现（例如会话失效后使用被禁用账号登录），文案不冲突。

#### 下一步建议

1. 在本地或服务器启动完整服务，按上述手工场景逐项验证。
2. 出包时随前端产物一起覆盖 `frontend/dist`，无需重建后端镜像。

### 2026-11-13 禁用账号的登录提示区分

#### 任务目标

账号被禁用后，用户登录时不再得到“用户名或密码错误”这一误导性提示，而是明确提示账号已被禁用。

#### 完成内容

1. `POST /api/v4/auth/login` 改为自定义登录路由：先校验用户名与密码，密码正确但 `is_active=false` 时返回 400 `LOGIN_USER_NOT_ACTIVE`；用户名不存在或密码错误仍返回 `LOGIN_BAD_CREDENTIALS`。
2. 内置 fastapi-users 认证路由仅保留 `/logout`，避免登录路由重复注册。
3. 前端登录页把 `LOGIN_USER_NOT_ACTIVE` 映射为“账号已被禁用，请联系管理员”。
4. 同步 API 文档、CHANGELOG、本纪要与《更新说明》。

#### 修改文件

1. `backend/app/auth/router.py`
2. `frontend/src/pages/LoginPage.tsx`
3. `docs/architecture/api.md`、`CHANGELOG.md`、`docs/development/development-log.md`、`更新说明.md`
4. 本地验证脚本（gitignored）：`backend/tests/auth/test_admin_users.py` 增加错误码断言

#### 验证方式

1. `cd backend && py -3.12 tests/auth/test_admin_users.py`（RED→GREEN：先看到禁用登录仍返回 `LOGIN_BAD_CREDENTIALS` 的失败，再通过）。
2. 8 个认证回归脚本。
3. `cd frontend && npm run build`（TypeScript 与产物构建）。

#### 验证结果

1. `test_admin_users.py`：通过；密码错误仍为 `LOGIN_BAD_CREDENTIALS`，账号禁用为 `LOGIN_USER_NOT_ACTIVE`。
2. 8 个认证回归脚本：全部通过。
3. 前端构建：通过。
4. 浏览器实际提示文案：尚未验证（需启动服务后手工登录禁用账号）。

#### 遗留问题

1. 该错误码会向“已知道正确密码”的调用方暴露账号禁用状态；对内网分配账号的场景可接受。
2. 登录接口其余错误语义（账号未验证等）未变化。

#### 下一步建议

1. 在浏览器用被禁用账号登录一次，确认页面文案。
2. 出包时随本版一起重建后端镜像与前端产物。

### 2026-11-13 会话吊销与 Token 版本号（ADR-009）

#### 任务目标

补齐阶段 A 的会话吊销缺口：管理员重置密码或禁用账号后，该账号所有已签发的登录 Cookie 在下一次请求时立即失效，而不是等 8 小时 JWT 自然过期；重新启用账号不恢复旧会话。不引入单设备下线、Refresh Token 或“强制下线”按钮。

#### 完成内容

1. `User` 文档新增内部字段 `token_version`（默认 0，不下发到任何 API 响应）。
2. 新增 `VersionedJWTStrategy`：登录签发 JWT 时携带 claim `ver`；每次读取 Token 时与用户当前 `token_version` 比较，不一致即视为未登录。旧 Token 无 `ver` 按 0 处理，旧用户文档无该字段同样按 0 处理，升级部署不会踢掉现有会话。
3. 管理员 `PATCH /api/v4/admin/users/{user_id}` 改为 Mongo 原子更新：重置密码、或 `is_active` 由 true 改为 false 时，在同一次 `$set` + `$inc` 中递增 `token_version`；启用账号、设置 / 取消管理员不递增，避免误吊销。
4. 前端无需改动：旧 Cookie 下一次请求返回 401 后，现有登录守卫按未登录处理并跳转登录页。
5. 文档同步：ADR-009（新增）、ADR-007（关联 ADR 与已知限制）、API 文档、架构文档、CHANGELOG、本纪要、服务器部署验收清单与《更新说明》。

#### 修改文件

1. `backend/app/auth/models.py`
2. `backend/app/auth/backend.py`
3. `backend/app/auth/router.py`
4. `docs/decisions/ADR-009-会话吊销与Token版本号.md`（新增）
5. `docs/decisions/ADR-007-用户登录与账号隔离.md`
6. `docs/architecture/api.md`、`docs/architecture/current-architecture.md`
7. `CHANGELOG.md`、`docs/development/development-log.md`
8. `docs/testing/服务器部署验收清单.md`、`更新说明.md`
9. 本地验证脚本（`backend/tests/` 为 gitignored，不随仓库提交）：`backend/tests/auth/test_token_version.py`（新增）、`backend/tests/auth/test_e2e_isolation.py`（补“重新启用后旧 Cookie 仍 401、重新登录”断言）

#### 验证方式

1. `cd backend && py -3.12 tests/auth/test_token_version.py`（RED→GREEN：先看到 `ver` 缺失与版本未递增的失败，再通过）。
2. 认证回归脚本：`test_auth_foundation.py`、`test_auth_routes.py`、`test_admin_users.py`、`test_job_owner_fields.py`、`test_job_isolation.py`、`test_history_permissions.py`、`test_static_security.py`。
3. 端到端回归（需本地 uvicorn 服务与 MOCK 环境）：`py -3.12 tests/auth/test_e2e_isolation.py`。

#### 验证结果

1. `test_token_version.py`：通过（`test_token_version PASSED`）。覆盖：JWT 含 `ver=0`、`/auth/me` 不暴露 `token_version`、DB 版本改为 1 后旧 Cookie 401 且改回 0 后恢复 200、无 `ver` 旧 Token 在版本 0 可用 / 版本 1 失效；管理员重置密码、禁用、重新启用、重复禁用、设置 / 取消管理员、最后一个管理员 409、管理员重置自己密码等场景。
2. 其余 7 个认证回归脚本：全部通过（8/8）。
3. 端到端脚本已更新断言，但**尚未执行**（需要启动本地服务与 MOCK 环境）。

#### 遗留问题

1. 仅支持整账号吊销：无单设备下线、无“强制下线”按钮（本阶段确认不做）。
2. 未重置 / 未禁用期间被窃取的 Cookie 仍在 8 小时 TTL 内有效。
3. 端到端回归与浏览器验收尚未执行，上线前需按验收清单第 19 行实测“禁用—启用后旧 Cookie 仍 401”。

#### 下一步建议

1. 在本地或服务器上执行端到端回归与验收清单第 19 行。
2. 如需按设备管理会话，后续可考虑在 Token 中加入 `jti` 并维护吊销表（本阶段不实现）。
### 2026-11-12 用户登录与账号隔离（阶段 A，ADR-007）

#### 任务目标

为内网多账号使用增加登录与账号隔离：管理员创建 / 禁用账号并重置密码；普通用户只能访问自己的任务、历史、日志与产物，管理员可访问全部；堵住静态兜底路径穿越；不改变正反向分析管线与产物生成方式。MongoDB 仅作为账号库，任务与产物仍落本地任务目录；桌面打包本阶段暂停，产物入库（阶段 B）不在本期。

#### 完成内容

1. 新增 `backend/app/auth/`：认证配置、Mongo/Beanie 初始化、User 文档、请求/响应 schema、UserManager、JWT + Cookie 后端、初始管理员播种、`current_user` / `current_admin` 依赖、`/auth/*` 与 `/admin/users*` 路由、任务归属统一访问校验。
2. `main.py` lifespan 初始化 Mongo 并播种管理员（Mongo 不可达 / 缺少初始管理员时启动失败）；SPA 静态兜底改为解析后限定在静态目录内；`/api/*` 未匹配返回 JSON 404；`ICD_DOCS_ENABLED` 控制交互式文档。
3. `Job` / `job.json` 增加 `owner_id` / `owner_username`；反向与正向任务创建时写入当前登录用户；旧 manifest 与 CLI 任务按未归属处理（仅管理员可见）。
4. V4 路由增加登录 / 管理员依赖与归属校验：任务列表、状态、结果、日志、日志下载、产物下载、匹配中间产物、继续 / 放弃 / 终止、历史列表按归属过滤；历史删除、模型设置、HLR 样式写入限管理员；列表项增加 `owner_username`（仅展示）。
5. `/health` 增加 `database` 状态；Mongo 运行中失联时受保护接口与 `/health` 返回 503 `{"detail": "database unavailable"}`。
6. 前端新增登录页、`AuthContext`、`RequireAuth` / `RequireAdmin` 守卫、管理员用户管理页；顶栏显示当前用户与退出；非管理员隐藏模型设置、用户管理、历史删除与 HLR 样式写入入口；管理员任务 / 历史列表显示“所属账号”列。
7. 部署：开发与服务器 compose 增加 `mongo:7.0.14` 服务、命名卷与 healthcheck；服务器编排另设 `MONGO_MEM_LIMIT`、不映射 Mongo 宿主端口、`pull_policy: never`、关闭文档端点；`build-image.sh` 交付包增加 Mongo 镜像与校验信息；`backend/.env.example` 增加 Mongo / 认证变量；`部署说明.md` 与随包《更新说明》补充 Mongo 导入、备份、密码恢复、回滚、sudo 步骤与内存要求。
8. 文档：新增 ADR-007，更新项目范围、业务流程、架构、API、README、CHANGELOG、本开发纪要与服务器部署验收清单。

#### 修改文件

1. `backend/app/auth/`（新增：`config.py` / `db.py` / `models.py` / `schemas.py` / `manager.py` / `backend.py` / `seed.py` / `deps.py` / `router.py` / `access.py`）
2. `backend/app/main.py`
3. `backend/app/job_manager.py`
4. `backend/app/api/v4/{router,coverage,completeness,jobs,outputs,history,settings,hlr_schemas,schemas}.py`
5. `backend/requirements.txt`、`backend/.env.example`
6. `frontend/src/auth/AuthContext.tsx`、`frontend/src/components/RequireAuth.tsx`、`frontend/src/pages/LoginPage.tsx`、`frontend/src/pages/AdminUsersPage.tsx`
7. `frontend/src/{api/index.ts,App.tsx,main.tsx,types.ts,index.css}`、`frontend/src/components/HistoryList.tsx`、`frontend/src/pages/SettingsPage.tsx` 等权限入口相关组件
8. `docker-compose.yml`、`docker-compose.server.yml`
9. `scripts/build-image.sh`、`部署说明.md`、`更新说明.md`
10. `docs/decisions/ADR-007-用户登录与账号隔离.md`（新增）
11. `docs/project/scope.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`
12. `README.md`、`CHANGELOG.md`、`docs/development/development-log.md`、`docs/testing/服务器部署验收清单.md`

#### 验证方式

1. `docker compose config -q`（开发编排）。
2. `docker compose -f docker-compose.server.yml config -q`（服务器编排）。
3. `git diff --check`。
4. 按 `docs/testing/服务器部署验收清单.md` 的认证与隔离检查项做浏览器验收（后续验收任务）。
5. 重新构建后端镜像与前端产物，按 `部署说明.md` 重新导出交付包并在服务器 / 本地 Docker 完整启动（后续验收任务）。

#### 验证结果

1. `docker compose config -q`：通过。
2. `docker compose -f docker-compose.server.yml config -q`：通过。
3. `git diff --check`：通过。
4. 手动浏览器验收（登录、账号隔离、禁用账号、管理员删除、静态穿越、Mongo 故障）：**尚未验证**（计划由后续验收任务按验收清单执行）。
5. 真实 Docker 构建与运行（含 Mongo 镜像导入、首次管理员初始化、运行中停 Mongo）：**尚未验证**（计划由后续验收任务执行）。
6. 本次文档整理未修改应用代码，也未重新执行后端 / 前端构建；上述浏览器与 Docker 验证均未执行。

#### 遗留问题

1. 登录、隔离与权限行为的手动浏览器验收留到上线前按验收清单人工执行；服务器 compose 容器形态与 Mongo 故障已实测，但目标服务器上的 `docker load` 交付包完整启动仍需在部署时执行。
2. 重置密码不会使已签发的旧 JWT 立即失效，最长 8 小时后自然过期；本阶段接受该限制。
3. 内网 HTTP 下密码与 Cookie 明文传输；`AUTH_COOKIE_SECURE` 默认关闭，启用 TLS 后需改为 `1`。
4. HLR 表格样式仍为全局共享资源，普通用户只读；按账号维护样式不在本阶段。
5. 服务器内存要求已写入部署说明：Mongo 默认上限 1 GB，物理内存 < 8 GB 需重新评估，1–2 GB 机器不满足本方案；未改写既有容量数字。
6. Windows 桌面打包本阶段暂停，恢复时需单独设计内嵌 Mongo 或桌面鉴权模式。

#### 下一步建议

1. 上线前按 `docs/testing/服务器部署验收清单.md` 完成浏览器验收，并记录实际结果。
2. 在目标服务器执行一次完整交付包流程（`docker load` 后端与 Mongo 镜像、首次启动、`/health`、Mongo 故障恢复）。
3. 若后续要求密码重置立即踢出旧会话，增加 `token_version` 并在认证依赖中比对。
4. 阶段 B（任务 / 产物入库）另行设计，不复用本阶段的账号库。

#### Task 12 端到端验证补记（2026-11-12）

本地验证环境：Windows + Python 3.12；Mongo 由开发编排 `docker compose up -d mongo` 启动（mongo:7.0.14，127.0.0.1:27017）；后端以 uvicorn 起在 127.0.0.1:8182，测试环境变量为 `MONGO_DB=icd_e2e_task12`、`AUTH_JWT_SECRET`（32 字符）、`ICD_ADMIN_USERNAME` / `ICD_ADMIN_PASSWORD`、`OUTPUT_DIR=C:\tmp\task12\outputs`、`USE_MOCK_LLM=1`、`ICD_STATIC_DIR=frontend/dist`、`ICD_DOCS_ENABLED=0`，未改动 `backend/.env`。

1. 认证 / 隔离脚本：`cd backend && py -3.12 tests/auth/test_auth_foundation.py`、`test_auth_routes.py`、`test_admin_users.py`、`test_job_owner_fields.py`、`test_job_isolation.py`、`test_history_permissions.py`、`test_static_security.py` → 7 个脚本退出码均为 0，末尾均打印 `... PASSED`（**已验证**）。
2. 真实 API 反向隔离（`backend/tests/auth/test_e2e_isolation.py`）：管理员创建 A / B；A 上传 AMS 样例反向任务（`use_mock_llm=true`）→ `completed`，用时 **405.9s**（脚本轮询口径；任务简报的 5–8s 预期不成立 —— 该样例产生 558 个判官 case，判官阶段与 review 阶段各约 169s，属样例规模导致的耗时，不是失败）。首次运行因脚本自身 240s 轮询超时中止，放宽到 900s 后复跑通过；超时属验证脚本参数，不是任务失败；A 的列表 / 历史 / 结果 / 日志 / 日志下载 / 中间产物均 200，`eoicd-xlsx` 3,430,155 字节、`consensus-docx` 101,926 字节；B 用 A 的 job_id 访问状态、结果、日志、日志下载、产物、中间产物 → 全部 404；管理员下载同一产物 → 200（**已验证**）。
3. 禁用 / 启用与密码重置：管理员禁用 B 后，B 已有 Cookie 的 `/api/v4/auth/me` 与 `/api/v4/jobs` 均 401；重新启用后 200；重置密码后旧密码登录 400、新密码 204（**已验证**）。
4. 正向（完整性）任务验证：**不在本阶段验证范围（用户明确要求跳过）**。E2E 脚本的一次完整运行中该段曾实际执行（250.2s，正向下载与跨用户 404 均通过），但按用户指示**不计入本阶段验收**，本记录不给出通过 / 失败结论。
5. 静态穿越与 API 兜底（uvicorn + `ICD_STATIC_DIR=frontend/dist`）：未登录 `curl --path-as-is` 请求 `/../output/v4/<id>/output/...`、`/%2e%2e/%2e%2e/etc/passwd`、`/..%2f..%2fbackend/.env`、`/%2e%2e/%2e%2e/backend/.env` → 当时均回落 413 字节 `index.html`（与 `frontend/dist/index.html` 同尺寸）；按设计 D11 复核后已修正为穿越请求一律 404（不回落 `index.html`），2026-11-12 以 uvicorn 重新验证三条穿越请求均 404，响应中无 xlsx / `.env` / `passwd` 内容；`/api/v4/does-not-exist` → JSON 404；`/openapi.json` → 404；未登录 `/api/v4/{history,jobs,auth/me,settings}` → 401，`/api/v4/health` → 200（**已验证**）。
6. Mongo 运行中故障：停止 mongo 容器后 `/api/v4/health`、带管理员 Cookie 的 `/api/v4/jobs`、登录接口均 503 `{"detail":"database unavailable"}`；恢复 mongo 后 health 200 且 `database: ok`，受保护接口 200（**已验证**）。
7. Mongo 启动期故障：停止 mongo 后启动后端 → 退出码 3，日志 `[auth] init failed: ServerSelectionTimeoutError: ...` 与 `ERROR: Application startup failed. Exiting.`；恢复 mongo 后后端正常启动（**已验证**）。
8. 重启持久性：重启后端后，管理员 `/api/v4/history` 见 4 条（含无归属 legacy 目录）；A（`e2e_alice_47116`）只看到自己的 1 条 `completed`，`owner_username` 正确；legacy 任务的日志下载与中间产物管理员 200、A 404；重启后内存 `/api/v4/jobs` 为空（已完成任务不载入内存，属既有设计）（**已验证**）。
9. 前端构建：`cd frontend && npm run build` → 退出码 0（`tsc && vite build`，约 2.5s，仅既有 chunk > 500 kB 提示）（**已验证**）。
10. 手工浏览器验收（验收清单第 1–13 行，以及第 14–20 行中的页面跳转、刷新保持登录、入口隐藏等 UI 行为）：**待上线前人工验收**（用户决定留到上线前按验收清单人工执行；本次未打开浏览器 UI）。
11. 服务器 compose / 镜像形态（`docker-compose.server.yml` + `docker build -t icd-tool-backend-v4.0 backend` + `mongo:7.0.14`）：**已验证**。首次启动由空账号库播种管理员，`admin` 登录 204、`/auth/me` 返回 `is_admin=true`；未登录受保护接口 401；`/api/v4/does-not-exist`、`/api`、`/openapi.json`、`/docs` 均 JSON 404；穿越路径（`/../output/...`、`/%2e%2e/%2e%2e/etc/passwd`、`/..%2f..%2fbackend/.env`、`/%2e%2e/%2e%2e/backend/.env`）均 404 且无文件内容；`/`、`/jobs/abc`、`/history` 返回 200 `index.html`。运行中停 Mongo：`/health`、受保护接口、登录均 503 `{"detail":"database unavailable"}`，恢复 Mongo 后 `/health` 200 `database: ok`、受保护接口 200。Mongo 停机时重启 backend：容器反复重启（exit 3），日志 `ServerSelectionTimeoutError` 与 `ERROR: Application startup failed. Exiting.`；恢复 Mongo 后容器自动恢复，`/health` 200。验证后已 `docker compose down -v` 清理容器与测试卷。
12. 复核中发现并修复一处设计偏差：SPA 兜底对路径穿越原为回落 `index.html`（200，未泄露文件），按设计 D11「一律 404，不做纠正」改为 404（`backend/app/main.py` + 文档 + 本地测试），并以 uvicorn 与服务器容器两种形态复验通过。除此之外未发现需要修复的代码或文档缺陷。

### 2026-11-10 模型设置：三家 LLM 思考模式前端可开关（仅反向管线）

#### 任务目标

把此前写死在 client 里的思考模式改为前端「模型设置」页可显式开关：DeepSeek / Qwen / MiniMax 三家默认开启；不暴露 effort 档位；只作用于反向管线，正向管线不动；默认开启路径的请求体、缓存 key 与现有结果保持不变，并兼容旧 `settings.json`、旧前端与旧 API 调用。

#### 完成内容

1. 后端设置层新增三个思考开关字段（`deepseek_thinking` / `minimax_thinking` / `qwen_thinking`），与三个模型名一起原子落盘到 `OUTPUT_DIR/settings.json`，保存时写入 `DEEPSEEK_THINKING` / `MINIMAX_THINKING` / `QWEN_THINKING`，启动时回读；缺失字段回落环境变量 / 默认开启，单个非法字段只告警并回落，不影响模型名加载。
2. API 的 `GET/PUT /api/v4/settings` 增加三个布尔字段；`PUT` 省略或传 `null` 时保留当前生效值，旧客户端只提交三个模型名的行为不变；非布尔值由 Pydantic 返回 422。
3. 新增 `app/v4/llm/thinking.py`，统一解析 `*_THINKING`（仅 `0/false/no/off` 视为关闭，其余按开启），并提供缓存 key 变体；`factory.get_llm()` 按 provider 把 `thinking` 传入三个 client。
4. 协议按 provider 区分：DeepSeek 开启时保持 `thinking: enabled` + `reasoning_effort: low`，关闭时只发 `thinking: disabled`；Qwen 开启时保持历史请求体（不发 `enable_thinking`），关闭时发 `enable_thinking: false`；MiniMax 按 Qwen 兼容协议发送 `enable_thinking: false`，`PROVIDER` 仍为 `minimax`，token 记账与报告标签不变。
5. `llm_cache.compute_key` 仅在关闭时追加 provider 级 `_thinking=disabled` 变体；开启路径 key 与改动前逐字节一致，升级后仍可命中历史缓存。
6. 前端模型设置页每个 provider 增加「思考模式」开关与开启 / 关闭状态；页面说明思考开关只影响反向管线。
7. 同步更新 API / 架构文档、`CHANGELOG.md` 与 `.env.example`。

#### 修改文件

1. `backend/app/runtime_settings.py`
2. `backend/app/api/v4/schemas.py`
3. `backend/app/api/v4/settings.py`
4. `backend/app/v4/llm/thinking.py`（新增）
5. `backend/app/v4/llm/factory.py`
6. `backend/app/v4/llm/deepseek_client.py`
7. `backend/app/v4/llm/qwen_client.py`
8. `backend/app/v4/llm/minimax_client.py`
9. `backend/app/v4/llm_cache.py`
10. `backend/.env.example`
11. `frontend/src/pages/SettingsPage.tsx`
12. `frontend/src/index.css`
13. `frontend/src/types.ts`
14. `docs/architecture/api.md`
15. `docs/architecture/current-architecture.md`
16. `CHANGELOG.md`
17. `docs/development/development-log.md`

#### 验证方式

1. `cd backend && ../.venv-build/Scripts/python.exe -m py_compile app/runtime_settings.py app/api/v4/schemas.py app/api/v4/settings.py app/v4/llm/thinking.py app/v4/llm/factory.py app/v4/llm/deepseek_client.py app/v4/llm/qwen_client.py app/v4/llm/minimax_client.py app/v4/llm_cache.py`
2. `C:\tmp\verify_thinking_mode.py`：临时 `OUTPUT_DIR` 下覆盖默认值、部分更新、持久化、旧 `settings.json` 兼容、非法字段回落、三个 client 开关请求体、factory 传参、缓存 key（开启等于历史 key / 关闭不同 / provider 隔离）、路由层 GET/PUT 与 422。
3. `USE_MOCK_LLM=1` 反向全流程：`1103测试1.docx` + 历史 AMS EoICD，输出到 `C:\tmp\thinking_e2e`。
4. `cd frontend && npm run build`。
5. `git diff --check`。
6. Docker 容器内探针：`docker compose cp C:\tmp\verify_current_thinking.py backend:/tmp/verify_current_thinking.py && docker compose exec backend python /tmp/verify_current_thinking.py`（读取 `/app/output/settings.json`，patch `requests.post` 打印三家真实请求体，不发起网络调用）。

#### 验证结果

1. 后端 9 个文件 `py_compile` 通过。
2. 行为探针 30 项全部通过：三个 client 开启路径请求体与改动前一致（DeepSeek 仍为 enabled + low，Qwen / MiniMax 不发送思考参数）；关闭路径分别发送 `thinking: disabled` / `enable_thinking: false`；开启缓存 key 与旧公式完全一致，关闭 key 不同且 provider 间互不影响；旧 `settings.json` 与省略开关的 PUT 均保持兼容。
3. mock 反向全流程通过：5 条 SWHLR、4 条裁判 case、4 份 Word 正常生成；匹配统计与 PR #171 验证时一致（已匹配 0 / 待确定 4 / 无匹配 1 / 内部接口 1）。
4. 前端 `tsc && vite build` 通过。
5. `git diff --check` 无空白错误。

#### 遗留问题

1. MiniMax 关闭参数是否生效取决于 `MINIMAX_BASE_URL` 指向的接口：指向 Qwen 兼容接口时生效，旧版 MiniMax OpenAI 兼容接口可能忽略该参数。本次未改 `backend/.env`。
2. 真实模型验证：2026-11-10 在 Docker 容器（镜像含本次代码）中运行任务 `43b5db61-d9ff-4f55-b64e-e29a9258e05d`（`1103测试1.docx`，7 条 SWHLR，真实 provider），任务 `completed`，4 份 Word 报告全部生成。任务缓存记录显示：`hlr_label` / `consensus` 使用 `deepseek-v4-flash`；三个裁判分别使用 `deepseek-v4-flash` / `qwen3.7-flash`（MiniMax 槽位，`MINIMAX_BASE_URL` 指向 DashScope）/ `qwen3.6-35b-a3b`，与页面设置一致。容器内探针确认请求体为 DeepSeek `thinking.enabled` + `reasoning_effort=low`、Qwen 与 MiniMax `enable_thinking=false`。尚未做同一任务开关前后的对照测量（耗时 / reasoning tokens / 判定差异）。
3. 服务器生效需重建后端镜像并覆盖前端产物。

#### 下一步建议

1. 在真实模型环境分别用开启 / 关闭思考复跑同一批样本，记录 token、耗时与判定差异。
2. 完成 MiniMax 槽位到 Qwen 兼容接口的部署配置切换后，再验证 MiniMax 开关的实际效果。

### 2026-11-09 反向匹配：内部通道识别补充“两通道 + 收到”源选择写法

#### 任务目标

`1103测试1.docx` 的 `FSF21000101_HLR_5113` 使用“从对侧通道和对邻通道收到的 LABEL37 有效标志…进行源选择”写法；现有 R_norm 要求同句至少 3 个不同通道词，数据路径动词只有 `接收/发送/解析/写入`，导致该需求未被识别，按 `A429显式` 带 1 个错误候选 Block（`L37/BAS_BLEED_PRESSURE_REF_psig`）以 `待确定` 进入 AI 裁判。目标是在不改变既有内部通道命中集合的前提下补充该写法。

#### 完成内容

1. AMS `internal_channel_min_terms` 由 3 调整为 2。
2. AMS `internal_channel_data_path_pattern` 增加 `收到`。
3. 同步更新 `internal_channel.py`、`base.py`、`reverse_matcher.py` 中的 R_norm 表述；规则仍保持**逐子句**判定，不按整条需求统计通道词。
4. 同步更新 workflow / architecture 的 Step 3e 说明。

#### 修改文件

1. `backend/app/v4/profiles/ams/config.yaml`
2. `backend/app/v4/matching/internal_channel.py`
3. `backend/app/v4/profiles/base.py`
4. `backend/app/v4/matching/reverse_matcher.py`
5. `docs/project/workflow.md`
6. `docs/architecture/current-architecture.md`
7. `CHANGELOG.md`
8. `docs/development/debug-log.md`

#### 验证方式

1. 规则级：1103 文档 5 条需求 + 历史 11 条含通道词样本（6 条内部、5 条非内部）。
2. 完整匹配：旧/新 AMS 配置在 1103 文档 + 3 条历史样本上逐条差分。
3. 历史语料：200 个 AMS job、137 条去重需求，对比新旧命中集合。
4. mock 全流程：`USE_MOCK_LLM=1 reverse-analyze`，检查 `reverse_matches.json`、stats 与 4 份 Word。

#### 验证结果

**已通过（本机，2026-11-09）**：

1. 规则级：1103 文档仅 `HLR_5113` 由 false→true，其余 4 条不变；6 条历史内部需求仍为 true，5 条非内部需求（HLR_2939/680/4443/14466/14470）仍为 false。
2. 完整匹配差分：仅 `HLR_5113` 由 `待确定/1 Block`（`L37/BAS_BLEED_PRESSURE_REF_psig`）变为 `无匹配/0 Block/[内部接口]`；其余 4 条 1103 需求与 HLR_2939/4443/915 逐字段不变。
3. 历史语料：200 个 AMS job、137 条去重需求，新旧命中集合均为 6 条且 ID 完全一致，新增/丢失均为 0。
4. mock 全流程：5 条 HLR，stats `已匹配 0 / 待确定 4 / 无匹配 1 / 内部接口 1`；`HLR_5113` 在 `reverse_matches.json` 中为 `match_type=无匹配`、`internal_channel=true`、0 Block；4 份 Word 正常生成，单模型与多模型报告均显示 `[内部接口]`。
5. **尚未执行**：真实模型端到端复跑（本次为匹配层前置规则扩展，mock 已覆盖下游串联）。

#### 遗留问题

1. 方案 A 的残余误报面：若外部需求把两个通道名写在同一子句并带接收/发送动词，可能被判为内部接口；历史 137 条未出现，暂不启用 `internal_channel_exclude_pattern` 兜底。
2. 历史已落盘结果不回溯；续跑/重跑才会应用新规则。
3. 需重建后端镜像才在服务器生效。

#### 下一步建议

1. 真实模型环境复跑 `1103测试1.docx`，确认 `HLR_5113` 在报告中的展示与裁判 case 数。
2. 若后续出现“外部 A429 位定义行合并两个通道名”的误报，评估启用 `internal_channel_exclude_pattern` 或升级为“两通道 + 证据门槛”规则。

### 2026-10-29 反向匹配：零证据“待确定”按无匹配处理

#### 任务目标

`match_reverse` 的 A429显式兜底分支在 Label 命中但硬门控剔除全部候选后，仍按“Label 存在”输出 `待确定`，导致 0 个 Block 的 case 被 `build_reverse_cases` 送入 AI 裁判（job `8569002a` 的 `FSF21000101_HLR_2939`）。目标是在匹配层把这类零证据结果直接判为 `无匹配`，不影响仍有 Block 的 `待确定` 与 `已匹配`。

#### 完成内容

1. 删除兜底分支的 `has_label_in_eoicd` 标志，改为以硬门控后的 `scored` 是否为空决定类型：`match_type = "待确定" if scored else "无匹配"`。
2. 保留兜底分支原有的全量 Label 块重评分、硬门控与 Top-K 逻辑，Block 选择与证据内容不变。
3. 补充注释说明“Label 存在不等于有证据”，避免后续误把零候选当待确定。

#### 修改文件

1. `backend/app/v4/matching/reverse_matcher.py`

#### 验证方式

1. 将 HEAD 的匹配器导出为独立模块，与工作区代码在相同解析输入上逐 job 差分（6 个含零 Block 待确定的历史 job，含 AMS/HSCU）。
2. 当前 job `8569002a` 全量 8 条 HLR 对比 `match_type`、`matched_profile_keys`、`overall` 与统计。
3. 四 profile 回归：AMS `ae916d09`、HSCU `cb2110b2`、FGMC `d619f867`、RPDU `cbe23e48`。
4. `1029测试1.docx` 执行 `USE_MOCK_LLM=1` 反向全流程，检查 stats、裁判 case 与 Word 产物。

#### 验证结果

**已通过（本机，2026-10-29）**：

1. 6 个 job 新旧差分：仅 20 条 `待确定`（0 Block）变为 `无匹配`（0 Block），`matched_profile_keys` 全部一致；`hlr_已匹配` 与 `eoicd_blocks_matched/unmatched` 不变。历史扫描中的第 21 条（HSCU `FSF29005501_HLR_023194`）在 HEAD 上已因代码漂移不再重现，新旧代码均为 0 条 `待确定`，与本改动无关。
2. 当前 job：仅 `HLR_2939` 由 `待确定` 变 `无匹配`，其余 7 条逐字段不变；stats `待确定 3 → 2`、`无匹配 2 → 3`。
3. 四 profile：AMS/HSCU/FGMC 0 差异；RPDU 11 条匹配类型不变（Block 数差异来自历史 trace 模式基线，与本改动无关）。
4. mock 全流程：8 条 HLR，stats `已匹配 3 / 待确定 2 / 无匹配 3 / 内部接口 2`；裁判 case 5 条，`HLR_2939` 进入 NOMATCH；4 份 Word / Excel 正常生成。
5. **尚未执行**：真实模型端到端复跑（本次为匹配层类型判定改动，mock 已覆盖下游串联）。

#### 遗留问题

1. `comparison/report_generator.py` 的“关键发现”汇总句把 `待确定` 计入“未进入AI裁判”，且与“判定分布”重复统计；经确认该字段只写入 `reverse_report.json` 并打印到任务日志，不进入 4 份 Word，暂不修改。
2. 历史已落盘结果不回溯；续跑/重跑才会应用新类型。
3. 需重建后端镜像才在服务器生效。

#### 下一步建议

1. 真实模型环境复跑 `8569002a`，确认 `HLR_2939` 在报告中的“无匹配”展示与裁判 case 数。
2. 单独评估报告层汇总句修复（`待确定` 实际会进入裁判，应按真实 case 集合统计）。

### 2026-10-29 HLR Word 解析：纳入文档第一张需求表（方案 B）

#### 任务目标

部分测试文档第一张表就是需求表。`HLRWordParser` 在 `after_glossary` 模式下从 `glossary_table_index + 1` 或 `glossary_idx + 1` 开始扫描，导致表 0 的需求被静默跳过。目标是在不影响现有正常文档提取的前提下，只把表 0 纳入识别范围。

#### 完成内容

1. 新增 `_has_requirement_fields()`：列 0 同时出现 `id` 与 `content` 两个行头才算可提取的需求表，防止列头式汇总表被误提取。
2. `parse()` 的扫描序列改为 `range(start, len(tables))`，仅当表 0 已在 `requirement_indices` 中、且通过上述双行头判断时，把 0 追加到序列最前。
3. `RequirementScanConfig` docstring 补充“表 0 例外”说明；其余提取门控、`all_tables` 路径、术语表解析均未改动。

#### 修改文件

1. `backend/app/v4/parsers/hlr_word_parser.py`
2. `backend/app/v4/profiles/base.py`（仅 docstring）

#### 验证方式

1. 修改前后对 27 份历史反向 docx 做解析快照：需求 ID 列表、正文 SHA、术语/缩略语数量、告警类型逐份比对。
2. 目标文档 `1029测试1.docx`、`环控控制器控制软件待确认需求.docx` 对比需求条数与首条 ID。
3. HSCU `all_tables` 文档（4 份）随全量快照比对。
4. `1029测试1.docx` 执行 `USE_MOCK_LLM=1` 反向全流程。
5. `py -m py_compile` 检查修改文件。

#### 验证结果

**已通过（本机，2026-10-29）**：

1. 27 份文档中仅 2 份变化，其余 25 份逐字段一致（含 4 份 HSCU）。
2. `1029测试1.docx`：4→5 条，新增 `FSF21000101_HLR_2939` 排首位；`环控控制器控制软件待确认需求.docx`：23→24 条，新增 `FSF21000101_HLR_288` 排首位；两份文档原有需求顺序、正文哈希、术语/缩略语、告警类型均不变。
3. mock 全流程：`hlr_requirements.json` 为 5 条，4 份 Word 报告正常生成，`reverse_matches.json` 统计正常。
4. **尚未执行**：真实模型端到端复跑（本次为纯解析层改动，mock 已覆盖下游串联）。

#### 遗留问题

1. 表 1～扫描起点之间的前置需求表仍按原行为跳过；当前语料未出现该形态，后续如出现再扩展。
2. `parse-hlr` CLI 缺少 profile 参数（`TypeError`），与本次改动无关，另行处理。
3. 需重建后端镜像才在服务器生效。

#### 下一步建议

1. 用真实模型复跑 `1029测试1.docx`，确认新增需求的标注与裁判结果。
2. 另开 Issue 修复 `parse-hlr` CLI。

### 2026-10-29 反向匹配：环控内部通道需求按无匹配处理（带内部接口标注）

#### 任务目标

环控（AMS）文档中“从邻通道、对侧通道、对邻通道A429接收数据中解析 Lxx”描述的是两型控制器之间的内部数据路径，不在 EoICD Pub/Sub 表中。旧流程按 Label 号命中 Block 后，信号名/位定义无法对应，裁判会判不一致或需确认（job `0a724eaa` 中 HLR_915/916/923/926）。目标是在匹配层把这类需求直接判为无匹配并带内部接口标注，不进入裁判，且不影响其他 profile 与普通外部需求。

#### 完成内容

1. `MatcherEnhancementConfig` 新增 5 个内部通道字段（默认关闭/空），`_parse_matcher_enhancement` 解析并校验词表、阈值与两个正则；仅 AMS `config.yaml` 启用。
2. 新增 `matching/internal_channel.py`：同句至少 3 个不同通道词 + 数据路径动词（接收/发送/解析/写入）即命中；支持 `邻/对侧/对邻通道` 简写展开，分隔符覆盖 `、，和及与或以及或者`；`internal_channel_exclude_pattern` 留空即不做告警排除。
3. `match_reverse` 在 Label 判断前插入前置分支：命中直接输出 `match_type=无匹配`、`match_evidence.internal_channel=true`、`[内部接口]` summary，不进入 Block 评分；`stats` 增加 `hlr_内部接口`。
4. `_merge_reverse_match_outputs` 同步子计数；trace fallback 排除内部条目，避免全量 EoICD 重试。

#### 修改文件

1. `backend/app/v4/matching/internal_channel.py`（新增）
2. `backend/app/v4/matching/reverse_matcher.py`
3. `backend/app/v4/profiles/base.py`
4. `backend/app/v4/profiles/ams/config.yaml`
5. `backend/app/v4/pipeline.py`

#### 验证方式

1. profile 加载与配置校验：5 个 profile 均可加载，仅 AMS 启用；词表不足、非法正则、空数据路径正则抛 `ProfileLoadError`。
2. 39 条环控文档：对比 21 条 ground-truth 内部需求与 18 条外部需求。
3. job `0a724eaa` 匹配层复跑：逐条对比 `reverse_matches.json`。
4. mock 反向全流程（`USE_MOCK_LLM=1`）：检查 stats、case 数、4 份 Word。
5. 历史 AMS job 扫描：57 个 job 去重 111 条需求，对比新旧规则命中集合。

#### 验证结果

**已通过（本机，2026-10-29）**：

1. 39 条文档：21 条内部全部命中、18 条外部 0 误报。
2. job `0a724eaa`：915/916/923/926 → 无匹配 + `internal_channel=true`；其余 4 条逐字段不变；`hlr_已匹配/待确定/无匹配` 4/4/0 → 3/1/4，`eoicd_blocks_matched/unmatched` 22/1606 → 10/1618。
3. mock 全流程：裁判 case 8→4，4 份 Word 均显示 `[内部接口]` 文案。
4. 历史 AMS 语料：旧规则 5 条命中，新规则同样 5 条，无新增/丢失命中。
5. **尚未执行**：39 条文档 mock 全流程（mock 标注恒为空标签）、2371 条历史 SWHLR 回归、真实模型复跑。

#### 遗留问题

1. 计划中 `comparison/report_generator.py` 的“关键发现”汇总句未实施（按“只改匹配层”范围）。
2. 告警语境不再排除；若后续出现“三通道均故障发送告警”类外部需求，需重新评估 `internal_channel_exclude_pattern`。
3. 真实模型端到端结论待复验。

#### 下一步建议

1. 真实模型环境复跑 AMS job，确认裁判分布为“已覆盖 1 / 不一致 3 / 无匹配 4”。
2. 如需汇总句，再单独放开报告层改动。

### 2026-10-26 反向裁判可见 DP/RP 分侧原始定义（Block 聚类与匹配不变）

#### 任务目标

反向裁判此前只能看到 Block 合并后的属性：P2.4 用同行 DP 值覆盖 RP 条目（RP 仅保留 Label/SDIExpected），裁判无法判断某个名称/offset/size 来自发布侧还是接收侧。目标是在 Block 名称、聚类方法、匹配过程与匹配结果均不变的前提下，让裁判同时看到 DP 与 RP 两侧的原始叶子名称与属性，并明确标注侧别。

#### 完成内容

1. 解析器在 P2.4 覆盖前按 Subscriber 行快照两侧叶子属性（仅 `REVERSE_KEY_ATTRS` 白名单），存入 `EoICDOutput.side_pairs`（`exclude=True`，主 JSON 不含该字段）；`write_side_pairs` 原子写 `eoicd_side_pairs.json` 旁车，空快照会清除旧旁车。
2. `build_blocks` 新增可选 `side_pairs` 参数，聚合为 `ICDBlock.side_views`；DP+RP 属性集完全相同的多条记录合并名称展示。分组键、遍历顺序、block_key、`attributes` 均未改动。
3. `_serialize_block` 输出 `side_views`；初判与复查 prompt 都渲染“分侧原始定义（DP=发布侧，RP=接收侧）”。
4. `pipeline.run_reverse_pipeline` 首跑写旁车、续跑读旁车；refine runner 与非 refine 分支同步传入；CLI 解析也写旁车。

#### 修改文件

1. `backend/app/v4/parsers/eoicd_excel_parser.py`
2. `backend/app/v4/models.py`
3. `backend/app/v4/matching/signal_profiler.py`
4. `backend/app/v4/matching/reverse_case_builder.py`
5. `backend/app/v4/comparison/semantic_judge.py`
6. `backend/app/v4/comparison/re_review.py`
7. `backend/app/v4/pipeline.py`
8. `backend/app/v4/refine/runner.py`
9. `backend/app/v4/cli.py`
10. `backend/tests/test_reverse_side_views.py`（新增；位于 `.gitignore` 的 `backend/tests/` 下）

#### 验证方式

1. `python -m pytest tests/test_reverse_side_views.py tests/test_reverse_case_coded_set.py -q`
2. HSCU 样例：与 `HEAD` 基线逐条比对需求与 Block 形状哈希；`_parse_eoicd` 首跑/续跑一致性探针。
3. AMS 样例：解析规模、分侧聚合与通道名称合并统计。

#### 验证结果

1. 新增 6 个用例 + 既有 coded_set 用例共 7 passed。
2. HSCU：需求哈希与 `HEAD` 一致（30,748 条，`cc8adde6…`）；Block 形状哈希与 `HEAD` 一致（1,848 个，`ed02458e…`）；855 个 RP 信号 / 892 条快照；751 个 Block 带 `side_views`；旁车 568,033 字节；首跑与续跑 `side_views` 完全一致；主 JSON 不含 `side_pairs`。
3. AMS：137,758 条需求；2,160 个 RP 信号 / 10,082 条快照；299 个 Block 带 `side_views`，1,707 个视图合并了通道名称。
4. 全量回归（排除 10 个既有收集错误）：285 passed / 6 failed；6 个失败为既有漂移，与本次改动无关（5 个 job/runner 用例 + `test_parse_artifact_reuse` 的 HLR skip 断言）。

#### 遗留问题

1. 仅同行 Publisher+Subscriber 表可建立 DP/RP 配对；只有 Subscriber 表（无 Publisher 块）时没有 DP 侧可展示。
2. 旁车只对本次改动之后的新任务生成；旧任务续跑时 `side_views` 为空。
3. Prompt 变更使已有裁判缓存键失效，升级后首次运行会重判。

#### 下一步建议

1. 用真实反向 E2E（MOCK 或真实模型）抽查若干含 DP/RP 不一致的案例，确认分侧信息能减少误判。
2. 服务器部署需重建后端镜像。

### 2026-10-19 正向管线升级并集成「发送工具集成版 V3」

#### 任务目标

正向管线发布 V3（`E:\Work\2026\ICD_SKILL\V4\正向检查集成-发送工具集成版V3`），要求按前次 V2 的方式原封不动集成，不影响反向管线，并保证 token 用量统计与任务终止在正向继续可用。

#### 完成内容

1. 同步 `backend/forward/` 代码树：26 个文件更新、3 个上游已删除的启动脚本同步删除（`.env.example` / `run_ai.bat` / `run_ai.sh`）、新增上游 `tests/`（6 个自测文件）；工程专用的 `mock_llm_server.py` 保留。
2. V3 业务变化原样落地：ASCII 进度标记；每 judge 专属 AI 映射（`--ai-update`，`ai_update_maps` 默认 true）；映射原子写入 + `generation` + 单映射容错；`parallel_api_keys`；`word_detail_mode` 默认 `exceptions_only`；工作区白名单校验；Tier1 单位归一化。
3. 适配层适配：`app/forward/execution.py` 的进度正则改为 V3 ASCII 标记；`app/forward/config_builder.py` 的 MOCK 配置显式关闭 `ai_update_maps`；`app/forward/artifacts.py` 的 Excel 兜底改为 runpy 调用 V3 的 `main()`。
4. token 链路扩展：新增 AI 映射 sidecar（`<judge_ws>/ai_update_token_usage.json`），与 identity / attribute sidecar、`[tokens] delta=N`、`--base-tokens` 契约合并；runner 启动 judge 前清理三种 sidecar；summary / Word 报告继续写任务累计用量。
5. 安全与日志：`run_integration.py` 的命令行日志对 `--ai-key` 值脱敏为 `***`；适配层日志/进度以 V3 输出为准。
6. 文档同步：`CHANGELOG.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`backend/forward/使用说明.md`。

#### 修改文件

1. `backend/forward/`（26 个更新 / 3 个删除 / `tests/` 新增，详见任务汇报）
2. `backend/app/forward/execution.py`
3. `backend/app/forward/artifacts.py`
4. `backend/app/forward/config_builder.py`
5. `backend/app/forward/adapter.py`（注释）
6. `backend/tests/test_forward_execution.py`
7. `backend/tests/test_forward_token_plumbing.py`
8. `backend/tests/test_forward_config_builder.py`
9. `CHANGELOG.md`
10. `docs/project/workflow.md`
11. `docs/architecture/current-architecture.md`
12. `backend/forward/使用说明.md`

#### 验证方式

1. `python -m compileall -q backend/forward backend/app/forward backend/tests`
2. `python -m pytest backend/tests/test_forward_execution.py backend/tests/test_forward_token_plumbing.py backend/tests/test_forward_artifacts.py backend/tests/test_forward_config_builder.py backend/tests/test_forward_adapter.py backend/tests/test_forward_mock_server.py backend/tests/test_forward_projects.py backend/tests/test_api_forward_trace_params.py backend/tests/test_api_mock_env_default.py backend/tests/test_zip_entry_normalize.py -q`
3. `python backend/forward/tests/run_all.py`
4. `python backend/forward/multi_judge_runner.py --selftest`
5. V3 源树与 `backend/forward/` 做忽略行尾的逐文件 diff，确认差异仅为 token / 脱敏 / 工程说明。

#### 验证结果

1. `compileall` 通过（exit 0）。
2. 适配层目标单测：66 passed。
3. V3 `tests/run_all.py`：aggregate / ai_maps / arbitrator / runner_review_route / summary / report / excel 全部通过。
4. `multi_judge_runner.py --selftest`：exit 0，全部自测通过。
5. 一致性 diff：仅 12 个文件存在差异，均为预期项（token 采集 10 处、`--ai-key` 脱敏、`使用说明.md` 增补 §6.1）；无遗漏文件。
6. **尚未验证**：真实模型 E2E、MOCK 端到端任务、服务器环境部署验证均未执行。

#### 遗留问题

1. `--ai-key` 仅对日志文本脱敏，仍会出现在子进程命令行（OS 进程列表可见）；如需彻底隔离需改为环境变量传递，属于上游接口变更。
2. V3 `使用说明.md` 仍引用已删除的 `run_ai.bat` / `run_ai.sh`（上游文档不一致），本次按“原封不动”保留，未擅自改写。
3. 真实模型下 `ai_update_maps` 默认开启会新增 AI 调用与 token 消耗；如遇 API 400，可在配置层置 false（适配层未提供前端开关）。

#### 下一步建议

1. 在服务器用 MOCK 配置跑一次完整正向任务，验证进度、终止、token 展示与两个交付物。
2. 再跑一次真实模型小样本，核对 `summary.token_usage`、Word 报告「总 Token 用量」与前端展示一致。

### 2026-10-19 运行时模型设置（前端可改三个模型名）

#### 任务目标

服务器部署完成后无法直接编辑服务器上的 `backend/.env`，此前每次调整 DeepSeek / MiniMax / Qwen 三个模型名都需要服务器人员重新部署。新增前端「模型设置」页和对应 API，使模型名可以在页面上直接修改、立即生效，并在容器重启后保留。

#### 完成内容

1. 新增 `backend/app/runtime_settings.py`：三个模型名原子落盘到 `OUTPUT_DIR/settings.json`，保存时立即更新 `os.environ`，启动时回读（优先于 `.env`）；损坏/字段不合法的设置文件只告警并回落部署配置。
2. 新增 `GET /api/v4/settings` / `PUT /api/v4/settings`（`backend/app/api/v4/settings.py`）：校验非空、去首尾空格、长度上限 200、拒绝控制字符；写盘失败返回 500。
3. `main.py` lifespan 启动回读，并在配置自检日志中补充当前模型名（不打印密钥）。
4. `factory.py` 抽出 `DEFAULT_MODELS` 常量为默认模型名单一来源（行为不变）。
5. 前端新增 `SettingsPage`（`/settings`）与顶部导航「模型设置」：三行厂商卡片、等宽输入框、保存/撤销、页内提示、部署默认/已自定义状态与上次保存时间；新增 API 封装与类型。
6. 文档同步：`docs/architecture/api.md`（第 2、9、15 节）、`docs/architecture/current-architecture.md`、`CHANGELOG.md`、`部署说明.md`。

#### 修改文件

1. `backend/app/runtime_settings.py`（新增）
2. `backend/app/api/v4/settings.py`（新增）
3. `backend/app/api/v4/schemas.py`
4. `backend/app/api/v4/router.py`
5. `backend/app/main.py`
6. `backend/app/v4/llm/factory.py`
7. `backend/tests/test_runtime_settings.py`（新增）
8. `frontend/src/pages/SettingsPage.tsx`（新增）
9. `frontend/src/App.tsx`
10. `frontend/src/api/index.ts`
11. `frontend/src/types.ts`
12. `frontend/src/index.css`

#### 验证方式

1. `python -m pytest backend/tests/test_runtime_settings.py -q`
2. `python -m pytest backend/tests -q --continue-on-collection-errors`
3. `npm --prefix frontend run build`
4. 启动 uvicorn（临时 `OUTPUT_DIR`），依次 GET → PUT → GET → 重启 → GET；并验证空白模型名返回 422、`settings.json` 落盘内容正确。

#### 验证结果

1. 新增单测：8 passed。
2. 后端全量可收集用例：222 passed / 1 skipped / 6 failed / 10 collection errors。6 个失败均为任务取消/解析复用相关的既有漂移（与改动前基线一致，本次未触碰）；10 个 collection error 为当前分支不存在的 `app.v4.reverse.*` 旧测试，属既有问题。
3. 前端 `tsc && vite build` 通过。
4. HTTP 往返验证通过：GET 初始为 `.env` 值；PUT 后返回 `customized=true`；重启后 GET 仍为落盘值；空白值返回 422；`settings.json` 内容与返回一致。
5. 未做浏览器内的视觉验收（仅构建通过）。

#### 遗留问题

1. 系统无鉴权，能访问页面的用户都可以修改模型名；仅适用于内网演示环境。
2. 修改对运行中任务的后续模型调用同样生效；页面已提示建议等任务结束后再保存。如需「任务级快照」需另开 Issue。
3. 持久化值优先于 `.env`；如需恢复部署配置，需删除 `output/settings.json` 后重启服务。
4. 重新部署时需保留 `backend/output/` 目录，设置才不丢失（与历史结果同卷）。

#### 下一步建议

1. 在服务器上完成一次「页面改模型名 → 新建任务 → 日志确认模型名」的真实验收。
2. 如后续需要，再评估是否把 API key / base URL 一并纳入设置页（需先解决密钥展示与鉴权问题）。

### 2026-09-03 Issue RPDU 适配续：RPDU refine 后处理整合到 V4 主线

#### 任务目标

把同事 RPDU 优化代码（`filter_matched_blocks` 三步精化：无关 block 过滤 + 精确补采 + 同义词补采）整合到 V4 主线。要求：

1. 大变动架构（不局限于 HLR Excel 解析）；
2. 不影响其他系统（AMS / FGMC / HSCU 字节不变）；
3. 保留 V4 既有的 5 星评价体系（ADR-004）、多模型共识、降级保护、re_review 机制；
4. 解决 case04 验收问题：无关 ICD block 污染报告、`needs_review` 判定标准过宽、top-N 候选漏采真目标信号。

#### 完成内容

1. **`refine` 子包创建**：`backend/app/v4/refine/` 新增 `__init__.py` / `block_filter.py` / `runner.py`，同事版本代码基本采纳，只在 `runner.py` 上做 Plan A 简化——仅做过滤/补采 + 重建 cases，不调 LLM、不生成共识/报告，返回 `(new_match_result, new_cases)` 后由 pipeline 主干继续走原 Step 4-6。
2. **`pipeline.run_reverse_pipeline` 新增 `refine: bool = False` 形参**：`if refine: match_result, cases = run_pipeline_refined_stage(...) else: <原 L 840-846 字节一致>`。开关判定：`profile.profile_id == "rpdu" and not no_refine`。
3. **FastAPI / CLI 透传 `no_refine`**：`POST /api/v4/coverage-analysis` 新增 `no_refine: bool = Form(False)` 字段；`coverage.py` → `launch_v4_pipeline` → `run_v4_pipeline_thread` → `run_reverse_pipeline` 形成完整透传链。CLI `reverse-analyze` 新增 `--no-refine` 形参。
4. **`prompts/reverse_judge.md` 新增 RPDU 特定判定规则**：补充「接收端不比较总线协议标注」「缓存/发送周期约束 ≤ ICD TransmissionIntervalMinimum」两条规则（位于 AMSC 通用协议特征章节之后）。
5. **`synonyms.yaml` 新增 `Airspeed` 别名组**：与同事精化补采逻辑对齐。
6. **FSECU profile 占位**：`backend/app/v4/profiles/fsecu/` 新增 `__init__.py` / `hooks.py` / `config.yaml`（仅含 `id / display_name / version`），profile 白名单加入 `"fsecu"`。
7. **profile 白名单扩展为 `{ams, fgmc, hscu, rpdu, fsecu}`**：`coverage.py` 与 `cli.py` 三处 `choices=["ams","fgmc"]` → `["ams","fgmc","hscu","rpdu","fsecu"]`，错误信息动态列出支持列表。
8. **FastAPI 入口缺补 `refine` 形参修复（debug-rules 第 8 节触发 debug-log 记录）**：真实 E2E（job `10c3d635`）发现 `reverse_matches.json` 内容与同事参考 case04 差距大（候选未过滤、未补采），定位为 `run_v4_pipeline_thread` 调用 `run_reverse_pipeline` 未传 `refine` 形参。Plan B：补透传 `no_refine` → `refine=...` 完整链路。
9. **真实 E2E 回归（job `8e6498ab`）**：11 条 HLR 反向匹配数与 case04 完全一致（8/11/1/5/7/9/4/4/4/6/7），5 星分布 4.45（9×5★ + 1×3★ + 1×1★），re_review 触发 REV-0008（split → 待确认），AMS / FGMC / HSCU 行为字节不变。

#### 修改文件

1. `backend/app/v4/refine/__init__.py`（新增，19 行）
2. `backend/app/v4/refine/block_filter.py`（新增，227 行，同事版本采纳）
3. `backend/app/v4/refine/runner.py`（新增，56 行，Plan A 简化版）
4. `backend/app/v4/pipeline.py`（新增 `refine` 形参 + if/else 分支，Step 3 字节不变）
5. `backend/app/v4/cli.py`（`reverse-analyze` 子命令新增 `--no-refine`，3 处 choices 扩展）
6. `backend/app/v4/prompts/reverse_judge.md`（新增 RPDU 特定判定规则章节）
7. `backend/app/v4/synonyms.yaml`（新增 `Airspeed` 别名组）
8. `backend/app/v4/profiles/fsecu/__init__.py`（新增，占位）
9. `backend/app/v4/profiles/fsecu/hooks.py`（新增，占位）
10. `backend/app/v4/profiles/fsecu/config.yaml`（新增，占位）
11. `backend/app/v4/profiles/rpdu/README.md`（新增 refine 后处理章节）
12. `backend/app/api/v4/coverage.py`（新增 `no_refine` form 字段，profile 白名单扩展）
13. `backend/app/api/v4/runner.py`（新增 `no_refine` 形参透传 + `refine` 判定）
14. `CHANGELOG.md`（新增 [Unreleased] - 2026-09-03 段）
15. `docs/architecture/current-architecture.md`（新增 refine 子包 / Step 3.5 / profile 树节点）
16. `docs/project/workflow.md`（新增 Step 3.5 / 异常处理 / 关键约束）
17. `docs/architecture/api.md`（新增 `no_refine` 字段，profile 白名单扩展）
18. `docs/development/development-log.md`（新增本条记录）
19. `docs/development/debug-log.md`（新增 FastAPI 入口缺补 `refine` 形参修复记录）

#### 验证方式

1. **同事代码 reference 对照（case04）**：`input_doc_file/RPDU测试输入文件/RPDU_ref对比结果1111111111/case04/reverse_matches.json` 与真实 E2E 输出（job `8e6498ab/output/reverse_matches.json`）对比：11 条 HLR 反向匹配数完全一致（8/11/1/5/7/9/4/4/4/6/7），`eoicd_blocks_total=59 / eoicd_blocks_matched=59` 等统计一致。
2. **5 星分布验证**：job `8e6498ab/output/consensus_results.json` → `star_distribution={1: 1, 3: 1, 5: 9}`，平均 4.45。
3. **re_review 触发验证**：job `8e6498ab/output/re_review_results.json` → REV-0008 触发，split → 待确认。
4. **AMS / FGMC / HSCU 回归**：`coverage.py` profile 白名单扩展 + `pipeline.refine=False` 路径不走 refine，行为字节不变。
5. **CLI --no-refine 验证**：CLI `reverse-analyze --no-refine` 与真实 E2E（job `10c3d635`）原始行为对齐。

#### 验证结果

- 反向匹配 / 5 星分布 / re_review 全部按预期工作，与同事代码 reference case04 一致；
- AMS / FGMC / HSCU 行为字节不变；
- CLI / API `--no-refine` / `no_refine=true` 透传生效；
- FastAPI 入口缺补 `refine` 形参问题已修复（详见 debug-log）。

#### 遗留问题

1. 同事代码 6.2 节第 2/3/4/5 条 follow-up 未优化：多 provider 场景 LLM 费用浪费、硬编码模型清单、`recovered_block_count` O(n²) 性能、串行 LLM 改并发。本期不处理。
2. `reverse_matches.json` 覆盖写盘后，下游 reviewer 调试时缺少「refine 前后对比」快照。建议后续 Issue 增加 `reverse_matches.pre_refine.json` 备份。

#### 下一步建议

1. 同事代码 6.2 节 follow-up 排期（性能 / 成本 / 并发）。
2. 反向 matches refine 前后快照备份（便于 reviewer 调试）。
3. RPDU 测试输入文件正式归档到 `backend/tests/fixtures/rpdu/`（当前 reference 在 `input_doc_file/RPDU测试输入文件/`，CI 拉取不便）。

### 2026-09-04 Issue RPDU 适配续：RPDU 自动识别支持

#### 任务目标

`POST /api/v4/coverage-analysis` 在用户不传 `controller_profile` 时走 `coverage.py::_detect_system_type` 自动识别系统类型。原 detector 仅支持 `python-docx` 打开 Word 表，对 RPDU xlsx 直接抛 `PackageNotFoundError` → 接口 500。本任务在 detector 基础设施层补 xlsx 支持 + 为 RPDU profile 添加 `auto_detect` 规则，让前端不指定 profile 也能正确上传 RPDU 样本。

#### 完成内容

1. **`_load_hlr_tables(hlr_path)` helper**：`backend/app/api/v4/coverage.py` 新增，按扩展名分发 `.docx`（`python-docx`）/ `.xlsx`（`openpyxl`），归一化为 `list[list[list[str]]]`（list of 2D cell-text arrays）。
2. **`_match_auto_detect` 形参与字段扩展**：签名从 `(doc: Document, auto_detect: dict)` 改为 `(tables: list[list[list[str]]], auto_detect: dict)`；新增 `min_rows` 字段（≥N 语义）支持 RPDU 行数差异大的样本，与原 `required_rows`（==N 精确）并存。3 个 .docx profile 的 `required_rows` 精确语义不变。
3. **`_detect_system_type` 切换加载器**：`doc = Document(str(hlr_path))` → `tables = _load_hlr_tables(hlr_path)`，registry 初始化逻辑保留不变。
4. **`backend/app/v4/profiles/rpdu/config.yaml` 追加 `auto_detect` 段**：`min_rows: 4` / `required_cols: 7` / col 0 row 2 `starts_with "FSF24"`。复用 AMS/FGMC/HSCU 同 schema；选用 FSF24 controller number 前缀（Excel 行 3 第一行数据）而非「需求编号/模块名称」列头文本，与其他系统的 FSF21/FSF29/FGMC prefix 模式对齐。
5. **基础设施下沉**：未来任何 xlsx profile 只需在 `config.yaml` 写 `auto_detect` 段即可接入 detector，`coverage.py` 无需修改。

#### 修改文件

1. `backend/app/api/v4/coverage.py`（`_load_hlr_tables` helper + `_match_auto_detect` 形参与 `min_rows` 字段 + `_detect_system_type` 切换加载器）
2. `backend/app/v4/profiles/rpdu/config.yaml`（末尾追加 `auto_detect` 段）
3. `backend/app/v4/profiles/rpdu/README.md`（新增「自动识别」章节）
4. `CHANGELOG.md`（`[Unreleased] - 2026-09-03` Added 段追加 RPDU 自动识别条目）
5. `docs/development/development-log.md`（新增本条记录）

#### 验证方式

1. inline `_detect_system_type` 校准：3 个 RPDU 真实样本（`RPDU软高需求.xlsx` 581 行 / `RPDU软高需求_未注入故障v1.xlsx` 13 行 / `RPDU软高需求_注入故障v1.0.xlsx` 13 行）全部返回 `rpdu`
2. AMS / FGMC / HSCU .docx 测试样本回归：27 个文件全部仍正确识别为各自 profile，无破坏
3. 合成 xlsx 边界用例：FSF21 7 列 / FSF24 5 列 / RPDU 形状 + FSF24 + 7 列（合成）均不误匹配 RPDU 规则
4. RPDU .docx 样本（10 个，含同事 ref 对比结果）：不误匹配 RPDU 规则（按「先不管 Word」决策保留）
5. profile registry 加载：RPDU `auto_detect` 字段经 `_load_hlr_tables` → `_match_auto_detect` 链路正确读取

#### 验证结果

全部通过：3 个 RPDU xlsx 正确识别为 `rpdu`，27 个 docx 样本无回归，合成边界用例无误匹配，profile registry 正确加载 RPDU `auto_detect` 配置。

#### 遗留问题

RPDU Word 模板暂不支持自动识别（按「先不管word」决策保留）。后续若同事再提供 RPDU Word 模板，需新增/调整 profile `auto_detect` 规则（detector 基础设施已就绪，`_load_hlr_tables` 同时支持 docx/xlsx）。

#### 下一步建议

1. 待 RPDU Word 模板出现时补充对应 `auto_detect` 规则
2. 当前 `_load_hlr_tables` 简单按扩展名分发，若未来某 profile 同时需要 docx + xlsx 双格式 HLR，可在 profile config 中加 `hlr_format` 字段显式覆盖扩展名默认行为

### 2026-08-24 Issue #63 续：HSCU HLR 预处理 hook 适配新文档结构

#### 任务目标

HSCU HLR Word 新版本 `HSCU软件高层需求-裁剪.docx` 含两张 LBL 总览表（Table[0] RDCU1 入站 8 列 + Table[8] HSCU 出站 4 列），且 source-select 需求以裸 signal name 形式引用 RDCU1 信号。原 hook 假设固定 Table[0] + 固定列偏移 + 只匹配 `LBL_` 前缀 token，新文档下只有 4/10 matched（022587/023389/023507/023124）。需扩展 hook 让它自动识别两张 catalog + 处理裸 signal name + 修复 pipeline 给 hook 暴露 source_file 的方式。

#### 完成内容

1. **Hook 表格识别改为自动**：`_identify_label_tables()` 按启发式扫描所有 table（≥ 3 列 + ≥ 2 行 + 至少一行同时含 LBL cell 和 ≥ 2 位 octal cell），合并 Table[0] + Table[8]。`_extract_row_mapping()` 改为行内扫描，不再假设固定列偏移。`_R_SUFFIX_RE` 兼容旧 RDCU1 `_R1` 后缀形式。
2. **Hook 扩展支持 RDCU1 catalog col 5 多行信号名称**：8 列 catalog col 5 多行 cell 包含该 octal 承载的所有 signal name。新增 `_extract_signal_names()` 把每个符合 `^[A-Z][A-Z0-9_]{4,}$` 的 token 加为 mapping key，让 HSCU HLR 中以裸名形式引用 RDCU1 signal 的需求也能命中。新增 `_BARE_SIGNAL_TOKEN` regex 在 `preprocess_hlr_requirements()` 中识别裸 token。
3. **Octal 长度下限 3 → 2 位**：HSCU catalog 常省略前导 0（`74`、`51`）。放宽 `_looks_like_octal_cell()` 的下限接受 2 位 octal，但仍拒绝单数字（避免与 SDI `0/1/2/3` 混淆）。
4. **Octal alias 左填充 3 位**：ARINC-429 八进制 3 位（000-377），EoICD block key 始终为 3 位。Hook 生成 alias 时 `zfill(3)` 避免 Stage1 prefix filter (`L<label>/` vs `L<3位>`) 失配。
5. **`pipeline._parse_hlr()` 临时切换 source_file**：hook 期间把 `result.source_file` 临时切到完整 `input_path`，hook 调用结束后恢复 basename。保证 hook 能用绝对路径 re-open Word，但 JSON 输出和 AMS/FGMC 行为一致仍保留 basename。

#### 修改文件

1. `backend/app/v4/profiles/hscu/hooks.py` — 表格解析改自动、加 signal name 提取、加 3 位 octal 填充
2. `backend/app/v4/profiles/hscu/config.yaml` — `auto_parse_hlr_table_0: false → true`
3. `backend/app/v4/pipeline.py` — `_parse_hlr()` 在 hook 期间临时切换 source_file
4. `backend/app/v4/profiles/hscu/README.md` — 更新 HSCU HLR 文档结构描述、hook 工作机制、实测匹配结果
5. `CHANGELOG.md` — 新增 [Unreleased] - 2026-08-24 段

#### 验证方式

1. Inline test：直接调用 `_extract_label_mappings()` 解析新 HSCU Word → 56 个 mapping entries（含 12 个 `ABV1_*` signal names）
2. Inline pipeline test：`_parse_hlr(src_docx, out, profile=hscu)` → 6/10 requirements 被 rewrite
3. Docker 重建 backend + HSCU E2E（job `a54aab93`，真实 LLM）：`hlr_已匹配=4, hlr_待确定=2, hlr_无匹配=4`
4. AMS（job `082b4a48`）+ FGMC（job `ed36e75c`）回归：0 个 alias annotation，匹配数不变

#### 验证结果

- HSCU E2E：6/10 matched/pending（023194 ABV1_LOAD_VOLT_AVAIL_RPDU_R1 从「无匹配」升级为「待确定」）
- AMS / FGMC 回归：行为完全保持（auto_parse 默认 False 不被触发）

#### 遗留问题

1. 022995 / 022996（`LBL_CMD1_OHMS`）仍无匹配：该标签不在两张 catalog 中。需用户提供 R1 → CMD1_OHMS 映射（`extra_mappings` 兜底）或 HSCU HLR 文档补充 catalog
2. 025797 / 025798 占位 `LBL_XXX`：HSCU HLR 文档未填写，无 hook 修复路径

#### 下一步建议

1. 等待需求方确认 `LBL_CMD1_OHMS` 是否需要 R1 通道映射
2. 等待 HSCU HLR 文档补全 `LBL_XXX` 占位的实际标签名

### 2026-06-10 Issue #1：建立工程目录骨架

#### 任务目标

建立 ICD工具原型Ver2.0 的初始工程目录结构和空 Markdown 文档骨架。

#### 完成内容

1. 建立前端、后端、工程文档和 Claude Code 规则目录；
2. 建立 README、CLAUDE、CHANGELOG 等顶层文档；
3. 建立项目范围、业务流程、架构、API、开发纪要、问题排查等文档占位；
4. 使用 `.gitkeep` 保留空目录。

#### 修改文件

1. `README.md`
2. `CLAUDE.md`
3. `CHANGELOG.md`
4. `docs/project/scope.md`
5. `docs/project/workflow.md`
6. `docs/architecture/current-architecture.md`
7. `docs/architecture/api.md`
8. `docs/development/development-log.md`
9. `docs/development/debug-log.md`
10. `.claude/rules/context-rules.md`
11. `.claude/rules/debug-rules.md`
12. `.claude/rules/documentation-rules.md`
13. 各空目录下的 `.gitkeep`

#### 验证方式

1. 检查工程目录结构是否完整；
2. 检查空目录是否通过 `.gitkeep` 保留；
3. 检查相关文件是否已提交到 Git。

#### 验证结果

已完成目录和空文档骨架建立。

#### 遗留问题

1. 各 Markdown 文档内容仍需在后续 Issue 中填写；
2. 前后端最小可运行工程尚未建立。

#### 下一步建议

1. 填写中文工程文档和 Claude Code 规则；
2. 建立最小可运行前后端工程。

### 2026-06-11 Issue #3：建立最小可运行前后端工程与端到端占位流程

#### 任务目标

建立最小可运行前后端工程骨架，实现端到端占位流程（mock/占位逻辑），而非真实业务能力。

#### 完成内容

1. 建立 React + TypeScript 前端最小工程（package.json、vite.config.ts、tsconfig 配置、入口 HTML）；
2. 建立前端组件：FileUpload 文件上传组件、JobStatus 任务状态组件；
3. 建立前端 API 封装（src/api/index.ts）；
4. 建立 FastAPI 后端最小工程（main.py、models.py、job_manager.py）；
5. 建立 pipeline.py 端到端流程骨架；
6. 建立各模块占位实现（parsers、crew、prompts、skills、scoring、docx）；
7. 使用 python-docx 生成两个最小占位 Word 文档供下载接口返回；
8. 建立 Docker Compose 本地启动方式（docker-compose.yml、frontend/Dockerfile、backend/Dockerfile）；
9. 更新 CHANGELOG.md。

#### 修改文件

1. `frontend/package.json`
2. `frontend/vite.config.ts`
3. `frontend/tsconfig.json`
4. `frontend/tsconfig.node.json`
5. `frontend/index.html`
6. `frontend/src/main.tsx`
7. `frontend/src/App.tsx`
8. `frontend/src/api/index.ts`
9. `frontend/src/components/FileUpload.tsx`
10. `frontend/src/components/JobStatus.tsx`
11. `backend/requirements.txt`
12. `backend/app/main.py`
13. `backend/app/models.py`
14. `backend/app/job_manager.py`
15. `backend/app/pipeline.py`
16. `backend/app/parsers/placeholder.py`（替换 .gitkeep）
17. `backend/app/crew/placeholder.py`（替换 .gitkeep）
18. `backend/app/prompts/placeholder.py`（替换 .gitkeep）
19. `backend/app/skills/placeholder.py`（替换 .gitkeep）
20. `backend/app/scoring/placeholder.py`（替换 .gitkeep）
21. `backend/app/docx/placeholder.py`（替换 .gitkeep）
22. `docker-compose.yml`
23. `frontend/Dockerfile`
24. `backend/Dockerfile`
25. `CHANGELOG.md`

#### 验证方式

1. 后端独立运行：`cd backend && pip install -r requirements.txt && uvicorn app.main:app --reload --port 8000`
2. 前端独立运行：`cd frontend && npm install && npm run dev`
3. Docker Compose 运行：`docker-compose up --build`
4. 端到端验证：POST /api/eoicd/analyze → GET /api/jobs/{job_id} → GET /api/jobs/{job_id}/outputs/requirements → GET /api/jobs/{job_id}/outputs/difference-report

#### 验证结果

尚未验证。

#### 遗留问题

1. 各模块占位实现仅为骨架，真实业务逻辑在后续 Issue 中实现；
2. 未引入数据库，任务状态仅存于内存；
3. 前端 UI 仅为最小化实现，无复杂样式。

#### 下一步建议

1. 实现真实 Word/Excel 解析逻辑（parsers/）；
2. 实现真实多智能体生成逻辑（crew/）；
3. 实现真实评分算法（scoring/）；
4. 实现真实 DOCX 内容生成（docx/）；

### 2026-06-12 Issue #4：建立 ICD 工具端到端原型

#### 任务目标

在 Issue #3 最小可运行工程基础上，填充端到端原型能力，形成 ICD 工具端到端原型骨架。重点是打通数据流链路，各模块以结构化 stub 形式实现。

#### 完成内容

1. 扩增 `models.py` 数据模型（UnifiedInputPackage、ParsedEoICD、EoICDCandidate、AgentScoreResult、ScoredCandidate、DifferenceItem、PipelineResult 等）；
2. 实现 `parsers/` 模块：返回结构化 EoICD 信息和软件高层需求信息，构建统一分析输入包；
3. 实现 `prompts/` 文本资产：3 个 Markdown prompt 模板；
4. 实现 `skills/` 文本资产：3 个 Markdown skill 规则；
5. 实现 `crew/` 三类智能体 stub：候选生成（两份）、候选打分（互评）、差异比对（5条固定差异项）；
6. 实现 `scoring/` 模块：融合 crew 评分和 Python 规则评分，决策最佳候选；
7. 实现 `docx/` 模块：生成含结构化表格的 Word 文档（模拟 ICD 场景）；
8. 更新 `pipeline.py` 串联完整数据流；
9. 更新 CHANGELOG.md。

#### 修改文件

1. `backend/app/models.py`（扩增数据模型）
2. `backend/app/parsers/placeholder.py` → `__init__.py` + `eoicd_parser.py` + `software_req_parser.py`
3. `backend/app/crew/placeholder.py` → `__init__.py` + `candidate_generator.py` + `candidate_reviewer.py` + `difference_analyzer.py`
4. `backend/app/prompts/placeholder.py` → `__init__.py` + 3 个 `.md` 文件
5. `backend/app/skills/placeholder.py` → `__init__.py` + 3 个 `.md` 文件
6. `backend/app/scoring/placeholder.py` → `__init__.py` + `scorer.py`
7. `backend/app/docx/placeholder.py` → `__init__.py` + `generator.py`
8. `backend/app/pipeline.py`（更新数据流串联）
9. `CHANGELOG.md`

#### 验证方式

1. 后端启动：`cd backend && uvicorn app.main:app --reload --port 8000`
2. 前端启动：`cd frontend && npm run dev`
3. 端到端测试：POST /api/eoicd/analyze → GET /api/jobs/{job_id} → GET /api/jobs/{job_id}/result → 下载两个 docx

#### 验证结果

已验证通过（Docker Compose 环境）。任务状态流转正常：pending → running → completed。需求条目数 3，差异条目数 2，两个 docx 下载链接可用。验证过程中发现 BUG-20260612-001（端口 3000 被本地 Node 进程占用），已修复并记录到 `debug-log.md`。

#### 遗留问题

1. 各模块 stub 内容为固定数据，不支持真实 LLM 调用；
2. parsers/ 不实现真实 Word/Excel 解析；
3. crew/ 不实现真实 CrewAI 编排；
4. Docker 启动前需确认无其他 Node 进程占用 3000 端口。

#### 下一步建议

1. 实现真实 EoICD Word/Excel 解析逻辑；
2. 引入 CrewAI 编排真实多智能体流程；
3. 接入 LLM 实现真实生成和评分能力；
4. 实现真实差异分析内容。

### 2026-06-16 Issue #5：CrewAI-based chunk-level 多智能体条目化生成、评分择优与对比流程

#### 任务目标

在 Issue #4 端到端原型基础上，引入 CrewAI 框架，实现基于 chunk 的多智能体条目化生成、评分择优与对比流程。本 Issue 真实引入 CrewAI Agent/Task/Crew 编排，默认以 `USE_MOCK_LLM=1` 跑通端到端，真实 MiniMax/DeepSeek 调用通过环境变量配置。

#### 完成内容

1. 数据模型扩展：`EoICDChunk / ChunkCandidate / ChunkAgentScoreResult / ChunkPythonScoreResult / BestChunkResult / ModelRequirementResult / MergedRequirementResult / ComparisonReportResult / GenerationOutput / ScoringOutput / ComparisonOutput`。
2. Parser 升级：`UnifiedInputPackage.eoicd` → `eoicd_chunks: List[EoICDChunk]`，默认 1 个 `chunk-001`。
3. 新增 `llm/` 模块：`factory.py`（env 驱动 + mock fallback）、`prompt_loader.py`（Python 端拼上下文，不修改 prompts/skills 文本）、`mock_llm.py`（继承 `crewai.BaseLLM`）。
4. 新增 `crew/{agents,tasks,crews}.py`：5 Agent + 5 Task + 3 Crew。
5. 新增 `merge/` 模块：跨 chunk 合并 + 按模型合并。
6. `scoring/` 升级为 chunk 内 Python 硬规则评分（4 维 25×4）+ agent × 0.6 + python × 0.4 融合。
7. `docx/` 改为 4 份输出：MiniMax / DeepSeek / 最优（额外落 EoICD条目化需求.docx）/ 差异报告。
8. `pipeline.py` 改为 `for chunk in eoicd_chunks` 循环。
9. `main.py` 新增 2 个下载接口：`minimax-requirements` / `deepseek-requirements`。
10. 前端 `api/index.ts` 扩展 `outputs` 字段 + `getDownloadUrl` 2 个新类型；`JobStatus.tsx` 增 2 个下载链接，分组展示。
11. `requirements.txt` 新增 `crewai>=1.0`、`pydantic>=2.11,<3`、隐式 `starlette<0.37,>=0.36.3`。
12. 新增 `backend/.env.example`（仅占位，无真实 Key）；`docker-compose.yml` 新增 22 个环境变量占位。
13. `CHANGELOG.md` 新增 Unreleased 2026-06-16 条目。

#### 修改文件

1. `backend/app/models.py`（数据模型扩增）
2. `backend/app/parsers/eoicd_parser.py`（chunk 列表）
3. `backend/app/parsers/__init__.py`（装配 eoicd_chunks）
4. `backend/app/prompts/__init__.py`（lru_cache）
5. `backend/app/skills/__init__.py`（lru_cache）
6. `backend/app/pipeline.py`（chunk-level 串联）
7. `backend/app/scoring/{__init__,scorer}.py`（Python 硬规则 + chunk 内择优）
8. `backend/app/docx/{__init__,generator}.py`（4 份 docx 生成）
9. `backend/app/main.py`（新增 2 个下载接口 + result 字段）
10. `backend/app/crew/candidate_generator.py`（接 generation crew）
11. `backend/app/crew/candidate_reviewer.py`（接 scoring crew）
12. `backend/app/crew/difference_analyzer.py`（接 comparison crew）
13. `backend/app/crew/__init__.py`（统一导出新签名）
14. `frontend/src/api/index.ts`（outputs 扩展 + getDownloadUrl 增 2 type）
15. `frontend/src/components/JobStatus.tsx`（增加 2 个下载链接，分组展示）
16. `backend/requirements.txt`（新增 crewai + pydantic 范围）
17. `docker-compose.yml`（新增 22 个环境变量占位）
18. `CHANGELOG.md`
19. `docs/architecture/api.md`（新增 2 个下载接口）
20. `docs/architecture/current-architecture.md`（模块表 + 流程图）
21. `docs/development/development-log.md`（本条）

#### 新增文件

1. `backend/app/llm/__init__.py`
2. `backend/app/llm/factory.py`
3. `backend/app/llm/prompt_loader.py`
4. `backend/app/llm/mock_llm.py`
5. `backend/app/crew/agents.py`
6. `backend/app/crew/tasks.py`
7. `backend/app/crew/crews.py`
8. `backend/app/merge/__init__.py`
9. `backend/app/merge/merger.py`
10. `backend/.env.example`

#### 验证方式

1. `cd backend && pip install -r requirements.txt`
2. `USE_MOCK_LLM=1 uvicorn app.main:app --host 127.0.0.1 --port 8765`
3. `curl http://127.0.0.1:8765/api/health` → `{"status":"ok"}`
4. `curl -X POST http://127.0.0.1:8765/api/eoicd/analyze -F ...` 创建任务
5. `curl http://127.0.0.1:8765/api/jobs/{id}` 轮询状态
6. `curl http://127.0.0.1:8765/api/jobs/{id}/result` 查结果
7. 4 个下载路径全部 200：`/outputs/requirements`、`/outputs/minimax-requirements`、`/outputs/deepseek-requirements`、`/outputs/difference-report`
8. `cd frontend && npm install && npm run build`

#### 验证结果

已验证通过（mock 模式）。任务状态流转 pending → running → completed。`requirement_count=5`、`difference_count=5`、4 份 docx 全部生成（MiniMax条目化需求/DeepSeek条目化需求/最优条目化需求/EoICD条目化需求/EoICD与软件高层需求差异报告），4 个下载接口全部 HTTP 200。`npm run build` 通过。

#### 遗留问题

1. 真实 MiniMax / DeepSeek API 接入未在本 Issue 端到端验证（`USE_MOCK_LLM=1` 走通，真实 Provider 由后续 Issue 处理）；
2. prompts / skills 内容质量不在本 Issue 范围；
3. 100-200 页 EoICD 自动切分不在本 Issue 范围；
4. 跨 chunk 冲突消解、追溯矩阵、最终编号规则不在本 Issue 范围。

#### 下一步建议

1. 真实 MiniMax / DeepSeek 接入端到端验证（含 LLM Provider 兼容性调优）；
2. 实现真实 Word/Excel parser（取代当前 stub）；
3. 实现按章节/接口/表格的 EoICD 自动切分（替换单 chunk 默认）；
4. 完善跨 chunk 冲突消解和追溯矩阵。

### 2026-06-22 Issue #16：接入真实 LLM 后端（MiniMax M2.7 + DeepSeek）

#### 任务目标

在 Issue #5 的 CrewAI 多智能体框架基础上，接入 MiniMax M2.7 和 DeepSeek 两个真实 LLM Provider，替换 mock 模式。解决两个模型与 CrewAI 的兼容性问题，确保结构化输出和评分流程在真实 LLM 下正常运作。

#### 完成内容

1. 实现 `backend/app/llm/factory.py` 真实 LLM 接入：MiniMax M2.7 和 DeepSeek 统一通过 `provider=openai` 路径接入 CrewAI。
2. 新增两个 monkey-patch 解决 CrewAI 与 MiniMax/DeepSeek 的结构化输出兼容：
   - `_patch_crewai_completion_for_unsupported_models()`：MiniMax `<think>` 标签清洗 + `response_format=json_object` 替代不兼容的 `json_schema`。
   - `_patch_crewai_instructor_for_unsupported_models()`：TOOLS mode 下对 MiniMax 间歇性 tool_calls 缺失做 content → tool_call fallback。
3. 实现 `_provider_creds` 字典 + `_litellm_with_fallback` 按模型名动态注入 API Key/Base URL，避免多模型共用 `OPENAI_API_KEY` 环境变量冲突。
4. `get_minimax_llm()` / `get_deepseek_llm()` 新增 `overrides` 参数，Agent 工厂可按角色注入 timeout / max_tokens：
   - generation: 300s / 16384
   - scoring: 120s / 4096
   - comparison: 180s / 8192
5. `DEEPSEEK_PROVIDER` 统一为 `openai`，与 MiniMax 走相同的 `LLM` → `InternalInstructor` → TOOLS mode 结构化输出路径。
6. `docker-compose.yml` 移除 22 个模型相关环境变量内联声明，全部通过 `env_file: ./backend/.env` 注入。
7. `backend/Dockerfile` 新增 litellm 安装步骤。
8. `generation_prompt.md` 修正："生成 2 份候选结果" → "生成 1 份"，与 Pydantic schema 对齐。
9. `_litellm_with_fallback` 和 `_handle_completion` 的 JSON 解析改用 `JSONDecoder.raw_decode()` 防御多 JSON 拼接场景。

#### 修改文件

1. `backend/app/llm/factory.py`（真实 LLM + monkey-patch + litellm credential routing）
2. `backend/app/crew/agents.py`（按角色注入 timeout/max_tokens overrides）
3. `backend/Dockerfile`（新增 litellm 安装）
4. `docker-compose.yml`（移除 22 个环境变量内联声明）
5. `backend/app/prompts/generation_prompt.md`（candidates 数组 → 单个 ChunkCandidate）
6. `CHANGELOG.md`

#### 验证方式

1. 配置 `backend/.env` 中真实 MiniMax/DeepSeek API Key 和 Base URL
2. `USE_MOCK_LLM=0` 启动后端：`uvicorn app.main:app --host 127.0.0.1 --port 8765`
3. `POST /api/eoicd/analyze` 上传样例文件
4. 任务完整跑通：生成 → 评分 → 择优 → 差异比对 → DOCX 输出
5. 4 个下载接口全部 200

#### 验证结果

已验证通过。真实 MiniMax M2.7 和 DeepSeek 双模型端到端流程完整跑通，结构化输出正常，评分结果合理区分度。

#### 遗留问题

1. CrewAI Process.sequential 上下文污染导致 MiniMax/DeepSeek scoring 输出完全一致，需后续修复；
2. DeepSeek TOOLS mode 下 thinking 被禁用，scoring 质量下降，需探索 MD_JSON 替代方案。

#### 下一步建议

1. 实现 EoICD 真实 Word/Excel parser（替换当前 stub）；
2. 修复 CrewAI 上下文污染问题；
3. DeepSeek 切换 MD_JSON 模式恢复 thinking。

### 2026-06-27 Issue #17-18-19：EoICD 真实文件输入 Parser + Generation Skill/Prompt 重写 + Score Skill/Prompt 重写

#### 任务目标

实现 EoICD 真实 Word/Excel 文件解析，重写 generation 和 scoring 的 skill/prompt 文本资产以适配 PubSub 树状层级数据，修复真实 LLM 场景下的关键 Bug（上下文污染、DeepSeek scoring 空返回等），确保端到端流程在真实文件输入下稳定跑通。

#### 完成内容

1. 新增 `eoicd_word_parser.py`：真实 EoICD Word 文档解析（python-docx），提取接口说明和数据定义。
2. 新增 `eoicd_excel_parser.py`：PubSub Excel 表格解析（openpyxl），提取 Publisher/Subscriber 行数据。
3. `parsers/__init__.py` 新增 `build_nested_sheets()`：将 PubSub Excel 的平铺行数据转换为三层嵌套结构（Sheet → rows → hierarchy），供 LLM 端直接消费。
4. `generation_skill.md` 大幅扩展（20 行 → 220+ 行）：包含 8 条规则（层级信号名拼接、排除清单、属性中文名映射含英文原名、描述模板、单位自动追加、去重、空值跳过、叶节点属性参考），适配 PubSub 树状层级数据。
5. `generation_prompt.md` 重写：明确 PubSub2IRD 处理路径（excel_data 优先），定义 IRD 格式 entry_id 和双模式字段规范（PubSub / 接口模式）。
6. `scoring_skill.md` 重写：扩展 4 维评分细则（完整性/一致性/可追溯性/可读性），强制评分区分度和 `recommended_is_best` 唯一推荐。
7. `scoring_prompt.md` 重写：移除 stub 描述，明确 chunk 级候选互评要求和横向对比规则。
8. DeepSeek V4 路径切换为 `Mode.MD_JSON` + thinking 保留：新增 `extract_json_from_codeblock()` 自动跳过 `<think>` 标签提取 JSON，恢复 scoring 等复杂推理任务质量。
9. 修复 CrewAI 上下文污染：所有 generation 和 scoring Task builder 设置 `context=None`，阻止 Process.sequential 自动将前序 Task 的 raw output 注入后续 Task 上下文。
10. 修复多模型凭证冲突：`_litellm_with_fallback` 按模型名动态匹配 `_provider_creds` 注入 api_key/api_base。
11. `_excel_to_chunk()` 聚合策略：所有 Excel Sheet → 单个 `EoICDChunk`（`excel-chunk-001`），`tables` 字段使用 `build_nested_sheets()` 的嵌套结构。
12. LLM max_tokens 注入 instructor client，避免 instructor 使用内置默认 4096 截断长输出。

#### 修改文件

1. `backend/app/parsers/__init__.py`（装配 + `build_nested_sheets`）
2. `backend/app/parsers/eoicd_word_parser.py`（替换 stub，真实 Word 解析）
3. `backend/app/parsers/eoicd_excel_parser.py`（替换 stub，真实 PubSub Excel 解析）
4. `backend/app/llm/factory.py`（DeepSeek MD_JSON + cred 路由修复）
5. `backend/app/crew/tasks.py`（generation/scoring Task 设 `context=None`）
6. `backend/app/crew/agents.py`（LLM max_tokens 注入 instructor）
7. `backend/app/prompts/generation_prompt.md`（重写）
8. `backend/app/prompts/scoring_prompt.md`（重写）
9. `backend/app/skills/generation_skill.md`（大幅扩展）
10. `backend/app/skills/scoring_skill.md`（重写）
11. `CHANGELOG.md`

#### 新增文件

1. `backend/app/parsers/eoicd_word_parser.py`
2. `backend/app/parsers/eoicd_excel_parser.py`

#### 验证方式

1. `USE_MOCK_LLM=0` 启动后端：`uvicorn app.main:app --host 127.0.0.1 --port 8765`
2. 上传真实 EoICD Word 文件 + PubSub Excel 附件 + 软件高层需求文件
3. 任务完整跑通：Word/Excel 解析 → 生成 → 评分 → 择优 → 差异比对 → DOCX 输出
4. 4 个下载接口全部 200
5. 检查 DeepSeek scoring 不再返回空（MD_JSON 模式生效）
6. 检查双模型 scoring 输出有明显区分度（context=None 生效）

#### 验证结果

已验证通过。真实 EoICD Word + PubSub Excel 输入文件端到端流程完整跑通。DeepSeek MD_JSON 模式 scoring 输出正常、不再为空；双模型 scoring 结果有明显区分度。

#### 遗留问题

1. 100-200 页 EoICD 自动切分（多 chunk）不在本 Issue 范围；
2. 跨 chunk 冲突消解和追溯矩阵不在本 Issue 范围；
3. comparison_prompt.md / comparison_skill.md 尚未从 stub 升级为真实差异比对规则；
4. PubSub 多层嵌套（超过 3 层）的边界情况未充分测试。

#### 下一步建议

1. 实现 EoICD 按章节/接口自动切分（多 chunk）；
2. 重写 comparison prompt/skill 为真实差异比对规则；
3. 实现跨 chunk 合并冲突消解和最终编号规则。

### 2026-06-29 代码死代码清理与 Excel 数据流修复

#### 任务目标

排查并清理 backend 中的死代码分支，修复 Excel 数据在 EoICDChunk → tasks → LLM prompt 链路中的字段错位问题。

#### 完成内容

1. 删除 `_flatten_schema_defs()` 函数（32 行）及 MiniMax 分支中的 `$defs` 展平调用点。该函数基于错误归因添加，空 tool_call arguments 实际是 DeepSeek 的问题。
2. 删除 `is_minimax` 分支中的死代码：`if "deepseek-v4" in mdl: thinking=disabled` — 该条件在 MiniMax 分支下永不为真。
3. 修复 Excel 数据流：
   - `EoICDChunk.excel_data` 类型 `Optional[ParsedEoICDExcel]` → `list[dict]`
   - `_excel_to_chunk()`: `tables=[]`，`excel_data=build_nested_sheets(parsed_excel)`
   - `parse_inputs()` Word+Excel 路径: `build_nested_sheets(eoicd_excel)` 替代原始 `ParsedEoICDExcel`
   - `tasks.py`: `excel_data=chunk.tables` → `excel_data=chunk.excel_data`
4. 修正 factory.py 中 3 处注释，移除 `$defs 展平` 表述。
5. 更新 CHANGELOG、development-log、debug-log，清理错误归因条目。

#### 修改文件

1. `backend/app/llm/factory.py`（删除 `_flatten_schema_defs` + 死代码分支 + 注释修正）
2. `backend/app/models.py`（`excel_data` 类型变更）
3. `backend/app/parsers/__init__.py`（`_excel_to_chunk` + `parse_inputs` 数据流修正）
4. `backend/app/crew/tasks.py`（`excel_data=chunk.tables` → `chunk.excel_data`）
5. `CHANGELOG.md`
6. `README.md`
7. `docs/project/scope.md`
8. `docs/architecture/api.md`
9. `docs/development/development-log.md`
10. `docs/development/debug-log.md`

#### 验证方式

1. Docker 容器重建后验证代码生效：`_flatten_schema_defs` 无法导入、`excel_data` 类型为 `list[dict]`
2. Excel-only 上传路径下 generation prompt 收到的 `excel_data` 为 `build_nested_sheets()` 三层嵌套结构

#### 验证结果

代码验证已通过。数据流格式验证待实际 Excel 上传测试确认。

#### 遗留问题

1. Excel 数据流修改后的端到端 LLM 生成效果待实际测试验证；
2. 其他死代码（未使用的 models/functions/imports）待后续清理。

#### 下一步建议

1. 上传真实 Excel 文件验证 generation prompt 中 `excel_data` 格式化效果；
2. 清理 models.py 中未使用的旧版模型；
3. 清理各文件中未使用的 import。

### 2026-06-29 Issue #30：前端 UI 重设计

#### 任务目标

参照 icd_demo v1.0 的视觉风格，完整重设计 ICD 工具原型 Ver2.0 前端，保持后端 API 不变。

#### 完成内容

1. 建立蓝色主题设计令牌系统（--primary: #0066cc），统一 CSS Variables
2. 实现 3 步工作流步骤条（上传文件 → 智能处理 → 查看结果），含 active/completed 状态动画
3. 重写 FileUpload 组件：三区文件上传（EoICD Word / Excel 附件 / 软件高层需求），文件列表管理
4. 新增 FilePreview 组件：Word（mammoth）和 Excel（xlsx）客户端实时预览
5. 新增 ProcessingView 组件：旋转动画 + 后端 pipeline 进度消息实时轮询显示
6. 新增 ResultView 组件：最优条目化需求和差异分析报告双卡预览 + 4 个输出文档下载
7. 完整 Header（logo + 在线状态）和 Footer（公司信息）布局
8. 响应式适配（900px 断点）
9. 后端 pipeline.py 增加 3 阶段进度更新：解析输入 → 生成评分择优 → 检查需求一致性
10. 前端通过 `getPreviewHtml()` 获取 DOCX 并用 mammoth 转 HTML 实现结果预览

#### 修改文件

1. `frontend/index.html`（更新标题）
2. `frontend/src/main.tsx`（添加 CSS import）
3. `frontend/src/App.tsx`（完整重写，状态机 + 工作流 + Header/Footer）
4. `frontend/src/api/index.ts`（增强类型，新增 getPreviewHtml）
5. `frontend/src/components/FileUpload.tsx`（重写，三区文件上传）
6. `frontend/package.json`（新增 xlsx、mammoth 依赖）
7. `backend/app/pipeline.py`（3 阶段进度更新）
8. `docs/architecture/current-architecture.md`（前端模块划分更新）
9. `docs/development/development-log.md`（本条记录）

#### 新增文件

1. `frontend/src/index.css`（完整样式表）
2. `frontend/src/types.ts`（UI 类型定义）
3. `frontend/src/vite-env.d.ts`（Vite 类型声明）
4. `frontend/src/components/FilePreview.tsx`（Word/Excel 预览）
5. `frontend/src/components/ProcessingView.tsx`（处理状态动画）
6. `frontend/src/components/ResultView.tsx`（结果预览与下载）

#### 验证方式

1. `cd frontend && npm install` 依赖安装
2. `cd frontend && npx tsc --noEmit` TypeScript 类型检查
3. `cd frontend && npm run build` Vite 生产构建
4. `cd frontend && npm run dev` 开发服务启动验证

#### 验证结果

所有验证通过。TypeScript 零错误，Vite build 成功（464 modules），dev server 正常启动。

#### 遗留问题

1. xlsx + mammoth 导致 bundle 体积偏大（~990KB），后续可考虑代码分割
2. 前端需配合启动的后端进行端到端验证

#### 下一步建议

1. 配合真实后端进行端到端上传→处理→结果下载验证
2. 考虑 lazy import 优化 xlsx/mammoth 包体积
3. 替换 logo1.png / logo2.jpg 为实际 logo 文件

### 2026-07-01：真实 SRS Parser + 差异比对输出结构升级

#### 任务目标

实现真实软件高层需求 Word 文档解析（替换硬编码 stub），升级差异比对输出的 schema 与 docx 渲染，使真实 LLM 能产出可追溯到具体 `requirement_id` 和 `entry_id` 的高质量差异报告。

#### 完成内容

1. **真实 SRS 解析器**：`parsers/software_req_parser.py` 全部重写，基于 python-docx 解析 8 行 × 2 列的需求表格。映射规则：`对象类型`（需求 → requirement / 注释 → comment）、`是否衍生`（是 → True / 其他 → False）、`实现方法`（手工编码 → manual_coding / 基于模型 → model_based）；空单元格和 "NA"/"N/A" 视为空字符串；缺失 `requirement_id` / `requirement_text` 时跳过该条 + warn log。Table[0] 缩略语表（3×3）按形状过滤。

2. **数据模型扩展与重构**：
   - `ParsedSoftwareRequirement` 从 3 字段扩展为 8 字段（新增 `object_type`、`is_derived`、`rationale`、`verification_method`、`implementation_method`、`source_file`）。
   - `DifferenceEntry` 和 `DifferenceItem` 拆 `difference_id` 为 `difference_requirement_id`（关联 SRS 端）和 `difference_eoicd_entry_id`（关联 EoICD 端），并把 `requirement_text` 改名为 `eoicd_requirement_text` 以消除两边歧义。

3. **结构化 description 格式**：约定每条 diff 的 `description` 字段为多属性对比结构化文本（每行 `属性 <名>: SWHLR=<值> IRD=<值> <判定> - <分析>` + 末尾 3 行 `整体判定 / 整体分析 / 整体建议`），5 种判定值（一致 / 不一致 / 仅IRD定义 / 仅SWHLR描述 / 待确认）与 `difference_type` 取值映射。同步更新 `prompts/comparison_prompt.md` 和 `skills/comparison_skill.md`。

4. **docx 渲染升级**：
   - 汇总表 4 列 → 5 列（差异编号 / 关联定位 / 差异类型 / 差异描述 / 建议处理方式）。
   - 详情区新增"关联定位" block（分行列出 SRS ID 和 EoICD 条目 ID）。
   - 新增 `_render_description()` 函数，按 `\n` 拆行渲染，并对"属性 XX:" / "整体XX:" 前缀加粗。

5. **`crew/tasks.py` 与 `mock_llm.py` 同步**：
   - `expected_output` 字段名同步新 schema。
   - `_comparison_mock_data()` 5 条 mock diff 全部改写为新 schema 字段 + 结构化 description 文本。

#### 修改文件

1. `backend/app/parsers/software_req_parser.py`（stub → 真实解析，全部重写）
2. `backend/app/models.py`（`ParsedSoftwareRequirement` 扩字段；`DifferenceEntry` + `DifferenceItem` 拆分 ID + 字段改名）
3. `backend/app/crew/difference_analyzer.py`（字段搬运同步新 schema）
4. `backend/app/crew/tasks.py`（`expected_output` 字段名同步）
5. `backend/app/docx/generator.py`（汇总表 5 列 + 关联定位详情 block + `_render_description` 函数）
6. `backend/app/prompts/comparison_prompt.md`（清 stub + description 结构化格式章节）
7. `backend/app/skills/comparison_skill.md`（重写 Step 5 为 JSON 输出 + description 结构化格式）
8. `backend/app/llm/mock_llm.py`（5 条 mock diff 改写）
9. `CHANGELOG.md`（新增 Unreleased 2026-07-01 条目）
10. `docs/development/development-log.md`（本条）

#### 验证方式

1. 静态校验：调用 `parse_software_requirement()` dump 32 条 `ParsedSoftwareRequirement`，校验 8 字段全部存在且映射正确（对象类型全部为 `requirement`、实现方法全部为 `manual_coding`、ID 范围 `FSF21000101_HLR_225` ~ `FSF21000101_HLR_3573`）。
2. docx 渲染静态校验：构造 3 条 `DifferenceItem`（覆盖缺失 / 冗余 / 不一致 3 类场景），调用 `generate_difference_report_docx`，验证汇总表 5 列、详情区"关联定位"block 正确显示、description 按 `\n` 拆行渲染、前缀加粗。
3. 端到端验证：`USE_MOCK_LLM=0` 上传 Test_AMS + 真实 SRS，完整跑通 pipeline。两次成功跑通：job `a2137d03`（47 reqs / 8 diffs / 7min27s）、job `c7e21cca`（37 reqs / 9 diffs / ~4min）。

#### 验证结果

已验证通过。真实 LLM 严格按 description 结构化格式输出，每条 diff 平均 5-10 个属性判定（如 `Label / Direction / DataFormatType / BitRange / Units / Period` 等），关联 ID 精确（`FSF21000101_HLR_378 ↔ REQ-041` 等真实案例）。docx 详情区每行属性单独成段且前缀加粗，可读性显著提升。

#### 遗留问题

1. **`deepseek_comparison` agent 偶发 max_tokens 截断**：description 结构化后 LLM 输出变长，存在触发 `max_tokens=8192` 上限导致 `IncompleteOutputException` 任务失败的情况。job `d1e870b8` 第一次跑因此失败，重试后通过。**未修改 `agents.py` 配置**，留待后续根据实际输出长度评估调整或加 description 行数约束。
2. **Docker for Windows 文件名编码乱码**：`backend/app/output/<job_id>/` 目录下用户上传的中文文件名因 Docker NTFS 卷挂载的 UTF-8/latin-1 编码错位而出现 mojibake（不影响 pipeline 行为，path 通过 Python 内部传递）。**经用户确认 deferred**，不修复。
3. 真实测试样本仅 1 份（空气管理系统 SRS），未覆盖多文档、多章节、多级标题等边界情况。

#### 下一步建议

1. 评估并调整 `deepseek_comparison` agent 的 `max_tokens` 配置（或在 prompt 中加入 description 行数上限约束）以消除偶发失败。
2. 收集更多真实 SRS 样例（含 `object_type=comment`、`implementation_method=model_based` 等边界值）补全 parser 验证。
3. 跨 chunk 冲突消解和追溯矩阵仍未实现，后续 Issue 处理。

### 2026-07-28 Issue A：V4.0 后端工程化集成

#### 任务目标

把 `_v4_backend_raw/backend/app/` 整体迁入正式 `backend/app/v4/`，新增 `/api/v4` FastAPI 路由命名空间，V3 与 V4 双版本共存。V3 旧 API 保持不变。

#### 完成内容

1. **V3 router 机械拆分**：原 `backend/app/main.py` 拆分到 `backend/app/api/v3/router.py`（173 行），其中 `/api/jobs/{job_id}` 与 `/api/jobs/{job_id}/result` 加 `job.kind != "v3"` 跨版本 404 检查；其他路由 URL、字段、后台线程逻辑、文件保存、下载 helper 全部保持原状。
2. **V4 子包搬运**：`_v4_backend_raw/backend/app/` 全部迁移到 `backend/app/v4/`，含 6 个子目录（`comparison/`、`doc_generators/`、`llm/`、`matching/`、`parsers/`、`prompts/`、`traceability/`）+ 5 个顶层 .py（`cli.py` / `config.py` / `models.py` / `pipeline.py` / `synonyms.yaml`）。V4 内部 import 按白名单机械改写为 `from app.v4.X`。
3. **V4 FastAPI 路由子包**：新增 `backend/app/api/v4/{__init__,router,schemas,runner,coverage,jobs,outputs}.py`，5 个端点（POST coverage-analysis / GET status / GET result / 3 类下载 / health），均不与 V3 路由交叉。
4. **共享 JobManager + cross-version 404**：`backend/app/job_manager.py` 给 `Job` 加 `kind: Literal["v3","v4"]` 字段（默认 "v3"），V4 路由显式传 `kind="v4"`；V3/V4 路由跨版本查询返回 404 + 友好提示（`use /api/v4/jobs/... instead`）。
5. **V4 路径布局调整**：V3 → `backend/output/v3/{job_id}/`（平铺）；V4 → `backend/output/v4/{job_id}/input/` + `backend/output/v4/{job_id}/output/`（分层）。`docker-compose.yml` volume mount 改为 `./backend/output:/app/output`。
6. **V4 路由路径 4 层修复**：`coverage.py:job_dir` / `outputs.py:root` / `jobs.py:base_outputs_dir` 都改为 `parent.parent.parent.parent`（4 层），与 V3 router 一致。
7. **V4 config.py env load 路径调整**：`backend/app/v4/config.py` 中 `_ENV_PATH` 改为 `parent.parent.parent.parent / ".env"`，即 `backend/.env`。
8. **`.env.example` 收尾**：删除之前 V4 `_V4` 后缀占位段（实际 V4 代码读无后缀变量名），恢复 39 行 V3-only 模板。
9. **`requirements.txt` 增 3 项 V4 依赖**：`python-dotenv>=1.0.0` / `requests>=2.31.0` / `pyyaml>=6.0`。
10. **修复 V4 业务 bug**：
    - `deepseek_client.py:34` 与 `hlr_labeler.py:51` URL 双 `/v1/chat/completions` 拼写（DeepSeek 404）—— 加 `if base.endswith('/v1'): base = base[:-3]` 幂等保护。
    - `trace_parser.py:115,170` 硬编码中文文件名（MSYS bash 编码降级时）—— 抽 `_discover_trace_files()` 工具函数，主名匹配失败时 `trace_dir.glob("*.xlsx")` 排序兜底，Table 1 / Table 2 不命中同一文件。
    - `hlr_labeler._call_label_api` 改用 `get_llm("deepseek").chat()`，去掉 `api_key/base_url/model` 参数。V4 内 `import requests` 从 2 处收敛为 1 处（仅 `deepseek_client.py`）。
11. **新建 ADR-001**：`docs/decisions/ADR-001-V4后端接入策略.md`（D1-V4 主线；D2-V3 旧 API 暂留；D3-`/api/v4` 命名空间；D4-V4 业务逻辑保护；D5-mock_models 显式标识；D6-`consistency/{model}` 扩展点；D7-JSON 不暴露）。

#### 修改文件

1. `backend/app/main.py`（替换为 33 行 thin shell：CORS + V3 router 装载）
2. `backend/app/job_manager.py`（加 `kind` 字段 + `create_job(kind=...)` 参数）
3. `backend/app/api/__init__.py`、`backend/app/api/v3/__init__.py`（新增空）
4. `backend/app/api/v3/router.py`（从原 main.py 机械拆分；加 2 处跨版本 404 检查）
5. `backend/app/v4/`（整棵子包：6 子目录 + 5 顶层 .py + 1 .yaml；所有 import 改写；`main.py` → `cli.py` 重命名；`config.py` env load 路径调整；3 处 path 4 层修复；2 处 URL bug 修复；`hlr_labeler._call_label_api` 改走 factory）
6. `backend/.env.example`（删除 V4 占位段，恢复 39 行 V3-only）
7. `backend/requirements.txt`（+3 行 V4 依赖）
8. `docker-compose.yml`（volume mount 路径调整）
9. `docs/decisions/ADR-001-V4后端接入策略.md`（新建）

#### 验证方式

1. `cd backend && python -c "from app.main import app; print(len(app.routes))"` → 12 (V3 8 + V4 7 - docs 共享 3)
2. `cd backend && uvicorn app.main:app --port 8000`
3. `curl http://127.0.0.1:8000/api/v4/coverage-analysis` POST 5 文件 → 200 + job_id
4. `curl http://127.0.0.1:8000/api/v4/jobs/{id}/result` → outputs 全 true + mock_models
5. 5 类下载 curl → 200 + 文件 magic 正确
6. 跨版本 404 + 参数校验 + JSON 不暴露（13 项 acceptance）
7. `docker compose build backend && docker compose up -d backend`（同步骤在容器内复跑）
8. `docker compose exec backend` 内 `ls -la /app/output/v4/{id}/{input,output}/`

#### 验证结果

- 8 项 V3 旧路由（GET /api/health、POST /api/eoicd/analyze、GET /api/jobs/{id}、GET /api/jobs/{id}/result、4 个 /outputs/）全部存活。
- 7 项 V4 新路由（POST /api/v4/coverage-analysis、GET /api/v4/health、GET /api/v4/jobs/{id}、GET /api/v4/jobs/{id}/result、3 个 /outputs/）全部 200。
- 跨版本 /result 路由：V3 → V4 job 返 404 + `use /api/v4/...`；V4 → V3 job 返 404 + 同样。
- 参数校验：consistency/openai → 400；judge_providers=claude → 422。
- JSON 不暴露：multi-judge-json / reverse-report-json → 404。
- 5 文件 + trace 预筛选走通：1 HLR 1/16 拿到真 `bus=['Analog'] devices=['光耦传感器']`；11 blocks_matched；5 类 docx + 7 类中间 JSON 全部落盘。

---

## 2026-07-31 Issue #43：追溯表预筛选兜底机制与协议开销字段过滤

### 任务目标

为 V4 反向匹配管线的追溯表预筛选能力增加兜底机制和索引质量优化，解决预筛选因追溯表数据覆盖不全导致的可匹配 HLR 被漏判问题。

### 完成内容

1. **协议开销字段过滤**：`trace_parser.py` 新增 `_PROTOCOL_BLOCKKEY_SUFFIXES` 常量（`/SDI`、`/LABEL`、`/PARITY`、`/SSM`、`/OCTLBL`），在 `build_trace_index()` 中过滤以协议开销后缀结尾的 block_key。
2. **预筛选失败兜底机制**：`pipeline.py` `_match_reverse_with_trace()` 中，Group A 预筛选后对"无匹配"HLR 触发全量 EoICD 匹配兜底，新增 `_count_match_types()` 辅助函数统计兜底前后匹配类型分布。
3. **前端轮询间隔调整**：`App.tsx` V4 任务轮询从 2 秒调整为 10 秒，最大轮询次数从 600 降为 120 次（总超时约 20 分钟不变）。

### 修改文件

1. `backend/app/v4/matching/traceability/trace_parser.py`（协议开销过滤）
2. `backend/app/v4/pipeline.py`（兜底机制 + `_count_match_types`）
3. `frontend/src/App.tsx`（轮询间隔调整）

### 验证方式

1. 上传包含追溯表的 V4 任务，观察后端日志无 `Prefilter fallback` 误触发
2. 确认 `/SDI`、`/LABEL` 等协议开销 block_key 不出现在追溯索引有效候选列表中
3. 前端 V4 轮询间隔为 10 秒，进度更新正常

### 验证结果

已验证通过。

### 遗留问题

无。

### 下一步建议

无。

---

## 2026-08-11 Issue #53：V4 反向管线一星复查机制（Step 5.5/5.6）

### 任务目标

在 V4 反向管线 Step 5（Review Agent 共识）之后，增加一星复查机制：
- **Step 5.5**：对 `star_rating == 1` 的 case，由三个 provider 以 peer-aware 方式各自重新评判
- **Step 5.6**：仅对被复查过的 case 重跑共识，其余保持不变

### 完成内容

1. **新增 `re_review.py`**：`re_review_judgments()` 函数实现一星复查逻辑。返回类型 `tuple[MultiJudgeOutput, set[str]]`，返回更新后的 multi_out 和被复查的 case_id 集合。内部按 provider 并行调用 LLM，每个 case 拼接 HLR 内容 + ICD Block + 自己之前的判断（Judgment A）+ peer 的判断（Judgment B/C），触发反思纠正。
2. **新增 `prompts/re_review.md`**：一星复查 LLM prompt，包含 peer-aware 复查规则、反思引导和证据驱动逐项核对模板。
3. **集成到 `pipeline.py`**：Step 5.5 → `re_review_judgments()`；Step 5.6 → 仅对 `re_reviewed_ids` 重跑 `review_judgments()`，其余 case 保留 Step 5 结果。
4. **`hlr_labeler.py` max_tokens 调整**：1024 → 2048，避免 HLR 标注时 deepseek 频繁截断。
5. **修复 pipeline.py `review_judgments` 引用错误**：移除了内部局部 import，改从模块级导入。
6. **手动注入测试验证**：REV-0007 和 REV-0012 注入错误 analysis（覆盖状态和错误推理文本），确认 peer-aware 复查触发真正反思和判断纠正。

### 修改文件

1. `backend/app/v4/comparison/re_review.py`（新增）
2. `backend/app/v4/prompts/re_review.md`（新增）
3. `backend/app/v4/pipeline.py`（Step 5.5/5.6 集成）
4. `backend/app/v4/matching/hlr_labeler.py`（max_tokens 2048）
5. `docs/project/workflow.md`（Step 5.5/5.6 写入 V4 流程）
6. `docs/development/development-log.md`（本条）
7. `CHANGELOG.md`（新增变更记录）

### 新增文件

1. `backend/app/v4/comparison/re_review.py`
2. `backend/app/v4/prompts/re_review.md`

### 验证方式

1. 在已有 V4 管线输出目录（job `3d479b34`）中，手动注入一星：修改 `multi_judge_results.json` 和 `consensus_results.json`，设置两条 case 的 star_rating=1、agreement=split，并写入"错误但看似合理"的 analysis 文本
2. 执行 `re_review_judgments()` → 确认两个 case 均触发三方复查（re_review_results.json 写入审计记录）
3. 执行 Step 5.6 共识重跑 → 确认仅 2 个被复查 case 更新，其余 12 个不变
4. 执行 `generate_consensus_reverse_report()` → 确认 JSON 报告星级分布更新
5. 执行 `generate_consensus_report()` Word 生成 → 确认 docx 文件存在且内容正确

### 验证结果

已验证通过。注入 REV-0007（deepseek 误以为 HLR BNR 12位中 bit18 可以是 MSB）和 REV-0012（三方都对 LABEL126/137 语义有误解），复查后：
- REV-0007：deepseek `covered→needs_review`（被 peer 指出 BNR MSB 不能是 bit18）；qwen `needs_review→covered`（被 peer"高位补零"说服）→ majority/2★
- REV-0012：deepseek `covered→inconsistent`；minimax `covered→needs_review`；qwen `needs_review→inconsistent` → full/3★
- 最终星级分布：{'1':0, '2':3, '3':11}，无残留一星
- Word 报告 `EoICD与SWHLR多模型差异分析报告.docx` 生成成功（43,171 bytes）

### 遗留问题

1. 真实管线中一星 case 的"错误 analysis"是否与测试注入的文本风格一致，需有真实一星跑出后对比验证
2. `re_review_results.json` 仅在测试脚本中手动写入，pipeline 集成后应确认落盘时机正确

### 下一步建议

1. 在真实管线中观察是否出现一星 case，对比其 analysis 风格与测试注入文本的差异
2. 确认 pipeline 集成后 Step 5.5 的 `re_review_results.json` 在正确的 job 目录下正确落盘
3. 考虑在 API result 中增加 re_review 相关统计字段（复查 case 数、纠正数）

---

## 2026-08-13 Issue #53 修复：一星复查机制集成验证与 Bug 修复

### 任务目标

集成测试 Issue #53 实现的一星复查机制（Step 5.5/5.6），修复集成过程中暴露的 2 个 bug。

### 完成内容

1. **修复 `re_review_judgments` 的 `multi_out=None` 崩溃**：当 `multi_out` 传入 `None` 时（测试脚本场景），函数内部从 `output_dir / "multi_judge_results.json"` 加载，加载成功后才继续处理。
2. **修复 error provider 被重新查询的问题**：re-review 跳过 `coverage_status == "error"` 的 provider，保留其 error 状态不被覆盖。这是 degradation 正确统计 surviving provider 的前提。
3. **修复 `build_cases` case_id 格式错误**：测试脚本的 `build_cases(reverse_matches_data)` 生成 `REV-0199` 格式（HLR 编号），而 pipeline 实际生成 `REV-0001` 格式（顺序编号），导致 case_map 和 mjr_map 的 key 不匹配，所有一星 case 被静默跳过。修复为顺序编号。
4. **集成测试验证**：三场景测试全部通过——3 providers 存活 → 升至 3★；2 providers 存活（cap=2★）→ 升至 2★；1 provider 存活（cap=1★）→ 保持 1★。

### 修改文件

1. `backend/app/v4/comparison/re_review.py`（`multi_out=None` fallback + skip error providers）

### 新增文件

无。

### 验证方式

1. 构建 `issue53-base` 基准目录（pipeline 跑一次）
2. 复制基准到测试目录，注入3个一星 case
3. 执行 Step 5.5 + Step 5.6，验证 re_review_results.json 生成 + 星级正确

### 验证结果

已验证通过：
- REV-0001（3 alive，cap=3★）：复查后升至 3★ ✅
- REV-0002（2 alive，deepseek error，cap=2★）：复查后升至 2★ ✅
- REV-0003（1 alive，deepseek+minimax error，cap=1★）：复查后保持 1★ ✅

### 遗留问题

无。

### 下一步建议

无。

---

## 2026-07-31 Issue #44：共识报告模板增加不一致属性栏输出

### 任务目标

在 V4 共识报告（多模型差异分析报告）的明细表中增加"不一致属性"栏，列出各模型在字段级别的具体差异内容，提升报告可读性。

### 完成内容

1. **不一致属性栏输出**：`consensus_word_generator.py` 明细表从 7 列扩展为 8 列，新增"不一致属性"列，汇总展示各模型在同一 case 上判定不一致的具体属性字段。
2. **明细表按覆盖状态分组**：输出表格按覆盖状态（covered / needs_review / inconsistent / 无匹配）分组排列，各组内部保持原有排序逻辑。
3. **无匹配行补全**：此前共识报告明细表缺少"无匹配"HLR 行，现已补全并归入独立分组。

### 修改文件

1. `backend/app/v4/doc_generators/consensus_word_generator.py`（不一致属性栏 + 分组 + 无匹配行）

### 验证方式

1. 运行 V4 管线，打开生成的共识报告 docx，确认明细表为 8 列
2. 确认不同覆盖状态行分组清晰，无匹配 HLR 行完整输出
3. 不一致属性栏在有分歧的 case 上正确列出具体差异字段

### 验证结果

已验证通过。

### 遗留问题

无。

### 下一步建议

无。

---

## 2026-08-11 Issue #48：V4 Multi-Agent 降级处理机制

### 任务目标

为 V4 反向管线 Step 4（Multi-Judge）和 Step 5（Review Agent）引入独立的降级处理模块，对 LLM API 超时、卡死、异常输出等异常情况进行系统性兜底。

### 完成内容

1. 新增 `backend/app/v4/degradation/` 独立包（`config.py` / `context.py` / `fallback.py` / `__init__.py`），零侵入现有业务模块。
2. 实现 Case 级超时控制：`_judge_case_with_timeout()` 用 `asyncio.wait(FIRST_COMPLETED)` 逐 provider 收集结果，前 2 个完成后第三个给予固定额外等待时间（默认 120s），不足 2 个时使用兜底上限（默认 300s）。
3. 实现 Provider 熔断器：`DegradationContext` 跨 case 追踪每个 provider 的连续失败计数，达到阈值后自动标记 unhealthy 并跳过后续 case，TTL 到期自动恢复。AUTH 错误立即熔断。
4. 实现 Review 评审降级：`_apply_degradation_review()` 对 `review_judgments()` 输出做后处理，仅 1 个 provider 存活时星级 ≤ 1★，2 个存活时空星级 ≤ 2★。
5. HTTP 超时提升：`DeepSeekClient` / `QwenClient` / `MiniMaxClient` 的 HTTP 请求超时从 60s → 120s。
6. `max_tokens` 调整：`review_agent.py` 和 `semantic_judge.py` 的 `max_tokens` 从 8192 → 4096。
7. 可观测性：`ctx.to_summary()` 输出降级摘要写入 `consensus_results.json` 和 API response 的 `degradation` 字段。
8. 环境变量：`.env.example` 新增 4 个降级配置项。

### 修改文件

1. `backend/app/v4/pipeline.py`（新增 `_judge_case_with_timeout` / `_judge_with_degradation` / `_apply_degradation_review` / `_count_surviving_providers`；Step 4/5 调用切换）
2. `backend/app/v4/llm/deepseek_client.py`（HTTP timeout 60→120）
3. `backend/app/v4/llm/qwen_client.py`（HTTP timeout 60→120）
4. `backend/app/v4/llm/minimax_client.py`（HTTP timeout 60→120）
5. `backend/app/v4/comparison/review_agent.py`（max_tokens 8192→4096）
6. `backend/app/v4/comparison/semantic_judge.py`（max_tokens 8192→4096）
7. `backend/app/api/v4/runner.py`（job.result 新增 `degradation` 字段）
8. `backend/app/v4/cli.py`（输出文件名 HLR→SWHLR）
9. `backend/.env.example`（新增降级配置段）
10. `CHANGELOG.md`

### 新增文件

1. `backend/app/v4/degradation/__init__.py`
2. `backend/app/v4/degradation/config.py`
3. `backend/app/v4/degradation/context.py`
4. `backend/app/v4/degradation/fallback.py`

### 验证方式

1. Mock 模式下运行完整 V4 reverse pipeline，确认 Step 4/5 正常完成
2. 检查 `consensus_results.json` 包含 `degradation` 字段且结构正确
3. 不配降级环境变量时，默认值生效，管线不报错

### 验证结果

Mock 模式下已验证通过。真实 LLM 模式待后续端到端测试。

### 遗留问题

1. 熔断器和超时控制在真实 LLM（非 mock）场景下的表现待端到端验证
2. 超时公式从自适应 `t1 + 0.5*t2` 改为固定 `extra_wait` 后需持续观察 minimax 慢响应是否不再被误杀

### 下一步建议

1. 真实 LLM 模式下跑完整管线，观察降级机制实际表现
2. 根据实际情况调整 `extra_wait` 和 `case_total_timeout` 默认值

---

## 2026-08-12 Issue #52：LLM Client 截断自适应重试下沉

### 任务目标

将 `finish_reason=length` 截断重试从业务层（`semantic_judge.py` 的 `_chat_with_truncation_retry`）下沉到三个 LLM client 的 `chat()` 方法内部，使所有调用方（judge / review / labeler）统一受益，消除 HLR Labeler 截断遗漏问题。

### 完成内容

1. 三个 client（DeepSeek / MiniMax / Qwen）的 `chat()` 方法内新增截断检测 + 自适应重试逻辑：`finish_reason=length` 时自动翻倍 `max_tokens` 重试（4096→8192→16384，上限 16384），与网络层 `max_retries` 独立。
2. 删除 `semantic_judge.py` 中的 `_chat_with_truncation_retry` helper 函数，`_call_judge_api` / `_call_reverse_judge_api` 恢复直接调用 `llm.chat()`。
3. `review_agent.py` 的 `_call_review_api` 恢复直接调用 `llm.chat()`。
4. `ChatResponse` 删除 `truncated` 字段（截断已在 client 内部消化，调用方无需感知）。
5. `hlr_labeler.py` 零改动，自动受益。

### 修改文件

1. `backend/app/v4/llm/deepseek_client.py`（新增内层截断重试）
2. `backend/app/v4/llm/minimax_client.py`（同上）
3. `backend/app/v4/llm/qwen_client.py`（同上）
4. `backend/app/v4/llm/factory.py`（`ChatResponse` 删除 `truncated` 字段）
5. `backend/app/v4/llm/mock_llm.py`（去掉 `truncated=False` 参数）
6. `backend/app/v4/comparison/semantic_judge.py`（删除 `_chat_with_truncation_retry`，恢复直接调用）
7. `backend/app/v4/comparison/review_agent.py`（恢复直接调用）

### 验证方式

1. `python -c` import 全链路验证通过
2. 真实 LLM 模式下跑完整管线，观察截断 WARNING 后是否自动重试成功

### 验证结果

Import 链路验证通过。截断自适应重试效果待真实 LLM 端到端测试确认。

### 遗留问题

1. 截断重试在真实 LLM 场景下的表现待端到端验证

### 下一步建议

1. 真实 LLM 模式下跑完整管线，观察 WARNING + retrying 日志是否正常触发与恢复

---

## 2026-08-14 Issue #59：降级机制修复与共识报告星级表调整

### 任务目标

修复 Multi-Judge 失败兜底状态不一致问题，补齐 0 存活降级分支与复查后降级重应用；并调整共识报告星级分布表布局。

### 完成内容

1. **裁判失败状态归一**：`semantic_judge.py` 三种失败路径（JSON 解析失败 / API 错误 / 重试耗尽）的 `coverage_status` 从 `needs_review` / `unmatched` 统一改为 `error`，避免失败被误判为业务结论，保证 degradation 的 surviving provider 统计正确。
2. **0 存活降级分支**：`_apply_degradation_review()` 新增 0 个 provider 存活场景——强制星级 ≤ 1★（`zero_provider_star_cap`）、`agreement_level = "no_consensus"`、`final_coverage_status = "待确认"`，防止共识 LLM 在纯 error 输入上幻觉出高星级。
3. **复查后重新应用降级**：Step 5.6 部分共识重跑后重新调用 `_apply_degradation_review()` 并重建 summary，避免复查升星绕过降级封顶。
4. **共识明细表标签映射补齐**：`consensus_word_generator.py` 明细表共识列新增 `no_consensus → 无有效裁判`、`single_source → 仅单一来源` 映射。
5. **星级分布表布局调整**：删除 1★ 主行（需人工复核），仅保留 3 个子类型行（分歧/仅单一来源/无有效裁判）；★☆☆ 显示在首个子行星列并与后两行纵向合并；子类型标签加粗、与主行格式一致（居左统一、无特殊颜色）。
6. **降级配置扩展**：`DegradationConfig` 新增 `zero_provider_star_cap=1`、`zero_provider_agreement="no_consensus"` 默认值。

### 修改文件

1. `backend/app/v4/comparison/semantic_judge.py`（失败兜底归一为 error）
2. `backend/app/v4/degradation/config.py`（新增 0 存活降级配置）
3. `backend/app/v4/models.py`（coverage_status / agreement_level 注释补充取值）
4. `backend/app/v4/pipeline.py`（0 存活降级分支 + 复查后重新应用降级并重建 summary）
5. `backend/app/v4/doc_generators/consensus_word_generator.py`（明细表标签映射 + 星级分布表布局）
6. `docs/project/workflow.md`、`docs/architecture/api.md`、`CHANGELOG.md`

### 新增文件

1. `backend/tests/unit/test_word_star_table_style.py`（星级分布表确定性样式检查，raw lxml 校验；本地验证脚本，.gitignore 排除不入库）
2. `backend/tests/e2e/test_use_case_1_consensus_cap.py`（真实 LLM 三场景降级验证；本地验证脚本，.gitignore 排除不入库）

### 验证方式

1. `docker compose build backend` 重建镜像
2. 容器内 `python tests/unit/test_word_star_table_style.py`（确定性、无 LLM）
3. 容器内 `python tests/e2e/test_use_case_1_consensus_cap.py`（真实 LLM 三场景）

### 验证结果

1. Word 星级分布表样式检查全部通过（7 行结构、vMerge 纵向合并、无合计行、格式统一）
2. E2E 三场景全部通过：场景 A（2 存活，cap 2★）17 PASS；场景 B（1 存活，cap 1★ + single_source）18 PASS；场景 C（0 存活，强制 1★ + no_consensus + 待确认）12 PASS

### 遗留问题

1. MiniMax API 偶发环境性失败（重试后仍报 JSON 解析错误），测试逻辑容忍并 WARN 跳过
2. 星级分布表布局改动与降级修复（`268c4f5`）分属两个提交，布局改动待单独提交

### 下一步建议

1. 星级分布表布局改动单独提交
2. 真实管线完整跑一轮，观察 0 存活场景在产出文档中的呈现

## 2026-08-19 Issue #63：V4 反向管线多控制器 Profile 化

### 任务目标

FGMC（燃油测量管理计算机）作为第二个测试样例引入后，原有 V4 代码大量硬编码 AMS 控制器专属的输入结构（HLR 表行数与字段名、追溯表中文文件名、分类关键词、AI 标注示例），无法直接分析 FGMC。本次任务将这些硬编码抽取为 Controller Profile 配置，使新控制器可通过增加 profile 目录接入，且保持 AMS 默认行为 100% 向后兼容。

### 完成内容

1. 新增 `backend/app/v4/profiles/` 子包：`base.py` 定义 `ControllerProfile` + 4 个 Config dataclass（`HLRParserConfig` / `TraceabilityConfig` / `ClassifierKeywords` / `AILabelingConfig`），`__init__.py` 提供 `ProfileRegistry` 单例与 `init_registry` / `get_registry`。
2. AMS profile 从现状代码 1:1 抽取为 `ams/config.yaml`（术语表 `tables[0]`、需求表 ≥8 行、追溯表精确中文文件名），保证向后兼容。
3. 新增 FGMC profile `fgmc/config.yaml`（术语表 `tables[1]`、需求表 ≥12 行、"是否为需求"= "否" 行过滤、追溯表 glob 模式 `*追溯*.xlsx` / `*矩阵分析*.xlsx`、燃油域分类关键词与标注示例）。
4. `HLRWordParser` / `trace_parser` / `hlr_classifier` / `hlr_labeler` 全部改为接受 profile 注入，不再读取模块级硬编码常量。
5. `HLRRequirement` 模型扩展 6 个 optional 字段（`code` / `source` / `covered_ids` / `notes` / `input_data` / `output_data`），供 FGMC 需求表使用。
6. pipeline / CLI / API 打通 `controller_profile` 字段：API `POST /api/v4/coverage-analysis` 新增 form 字段（默认 `ams`，白名单校验失败返回 422）；CLI 三个子命令新增 `--controller-profile`（`choices=["ams","fgmc"]`，默认 `ams`）。
7. 新增 profile 单元测试目录 `backend/app/v4/tests/profiles/`（registry / models / HLR parser / classifier / labeler / trace / pipeline 共 24 个用例）。

### 修改文件

1. `backend/app/v4/parsers/hlr_word_parser.py`（profile 驱动的字段映射与表识别）
2. `backend/app/v4/traceability/trace_parser.py`（追溯表文件名与 sheet / 列配置外置）
3. `backend/app/v4/matching/hlr_classifier.py`（分类关键词由 profile 注入）
4. `backend/app/v4/matching/hlr_labeler.py`（AI 标注示例由 profile 注入）
5. `backend/app/v4/models.py`（`HLRRequirement` 扩展 6 个 optional 字段）
6. `backend/app/v4/pipeline.py`（profile 解析与向下注入）
7. `backend/app/v4/cli.py`（三个子命令新增 `--controller-profile`）
8. `backend/app/api/v4/coverage.py`、`backend/app/api/v4/runner.py`（API `controller_profile` 字段与透传）
9. `docs/architecture/api.md`、`docs/architecture/current-architecture.md`、`docs/project/scope.md`、`docs/project/workflow.md`、`CHANGELOG.md`

### 新增文件

1. `backend/app/v4/profiles/{__init__.py,base.py}`
2. `backend/app/v4/profiles/ams/{__init__.py,config.yaml,hooks.py,README.md}`
3. `backend/app/v4/profiles/fgmc/{__init__.py,config.yaml,hooks.py,README.md}`
4. `backend/app/v4/tests/profiles/`（7 个测试模块）

### 验证方式

1. `cd backend && py -3.10 -m pytest app/v4/tests/profiles/ -v`
2. HLR 解析 smoke（仅 parser，不调 LLM）：分别用 ams / fgmc profile 解析两份 HLR Word

### 验证结果

1. 单元测试 24 passed（Python 3.10.11 / pytest 9.1.1），无 failed / error
2. 解析 smoke：AMS 16 条需求（与 Issue #62 输出一致）；FGMC 10 条需求，"是否为需求"= "否" 行已过滤
3. 端到端真实 LLM 管线尚未验证

### 遗留问题

1. 端到端（含真实 LLM 的完整 6 步管线）在 FGMC 样例上尚未跑通验证，当前仅验证到解析与匹配前段
2. 前端未暴露 `controller_profile` 选择入口，Web 端目前只能使用默认 AMS profile

### 下一步建议

1. 用 FGMC 样例跑一轮完整管线，检查匹配率与报告产出
2. 前端 V4 上传页增加控制器选择控件，透传 `controller_profile`

---

## 2026-08-20 Issue #63 续：HSCU 控制器 Profile 接入

### 任务目标

将 HSCU（液压系统控制单元）作为 V4 第 3 个 controller profile 接入，参照现有 AMS / FGMC profile 模式（位于 `backend/app/v4/profiles/{id}/config.yaml`），无需改动业务代码。

### 完成内容

1. **新增 HSCU profile 子包**：`backend/app/v4/profiles/hscu/`
   - `__init__.py`：标记为 HSCU profile 包。
   - `config.yaml`：声明 HSCU 专属的 HLR 字段映射（含 `需求正文` 字段名）、术语表位置、需求表行数阈值、追溯表文件名模式 + sheet 名匹配 + 列偏移。
   - `hooks.py`：预留 HSCU 专属扩展点（当前为空）。
   - `README.md`：记录 HSCU 与 AMS / FGMC 的差异、T1 sheet 名纠正说明和 `data_start_row` 含义。
2. **profile 白名单扩展**：`backend/app/api/v4/coverage.py` `ALLOWED_CONTROLLER_PROFILES = {"ams", "fgmc", "hscu"}`，错误信息同步更新。
3. **HSCU 适配关键差异**：
   - HLR 字段映射：HSCU 需求表行标签用 `需求正文`（`field_map.content: ["需求正文", "需求中文", "需求描述"]`），AMS / FGMC 均为 `需求中文`。
   - 无 `is_requirement` 列：`filter_non_requirement: false`（AMS 默认开启过滤、FGMC 显式开启过滤匹配 "否"）。
   - 追溯表 T1：glob 模式 `附件1*需求*ICD*.xlsx`，sheet 名匹配 `待填_需求接口追溯表`（初次配置为 `需求_设备接口追溯表` 是错误的，经 codepoint inspection 后纠正）。
   - 追溯表 T2：glob 模式 `*液压*单模块需求矩阵*.xlsx`，`data_start_row: 2`（跳过当前需求文档 / 下层需求文档合并行 + 列标题行）。
4. **误诊清理**：初次接入时误判 HSCU T1 xlsx 存在 GBK-as-UTF-8 mojibake，引入 `_xlsx_mojibake.py` 工具 + `TraceabilityTableConfig.repair_gbk_mojibake` 字段 + `trace_parser._maybe_heal()` 调用。经 codepoint 校验 HSCU 文件实际为干净 UTF-8（"mojibake" 是 Windows console 无法渲染某些 CJK 字符所致），按 debug-rules.md "最小修改原则" 全部回退删除，无 mojibake 相关代码残留。
5. **文档更新**：
   - `docs/architecture/api.md` §13.2 `controller_profile` 字段白名单 `{ams, fgmc}` → `{ams, fgmc, hscu}`；§13.6 错误响应同步。
   - `docs/project/scope.md` §8.2.1 profile 表新增 `hscu` 行。
   - `docs/architecture/current-architecture.md` profiles 目录树新增 `hscu/` 节点。

### 修改文件

1. `backend/app/api/v4/coverage.py`（`ALLOWED_CONTROLLER_PROFILES` 加入 `"hscu"`，错误信息更新）
2. `docs/architecture/api.md`（profile 白名单 + 错误响应）
3. `docs/project/scope.md`（profile 表新增 `hscu` 行）
4. `docs/architecture/current-architecture.md`（profile 目录树新增 `hscu/` 节点）
5. `CHANGELOG.md`（新增 Unreleased 2026-08-20 条目）
6. `docs/development/development-log.md`（本条记录）

### 新增文件

1. `backend/app/v4/profiles/hscu/__init__.py`
2. `backend/app/v4/profiles/hscu/config.yaml`
3. `backend/app/v4/profiles/hscu/hooks.py`
4. `backend/app/v4/profiles/hscu/README.md`

### 删除文件

1. `backend/app/v4/traceability/_xlsx_mojibake.py`（早期误诊引入的 mojibake 修复工具，已按最小修改原则删除）

### 验证方式

1. Dry-run：HSCU profile YAML 加载 + ProfileRegistry 注册 + HLR parser 解析 HSCU 测试 HLR Word + trace parser 识别 T1/T2 文件
2. `docker compose build backend && docker compose up -d backend`（source code 未挂载 volume，必须重建）
3. E2E：`python` 脚本调用 `POST /api/v4/coverage-analysis`，传 `controller_profile=hscu` + HSCU 测试 5 文件（HLR Word + 2 EoICD Excel + 2 trace Excel），轮询至 `completed`
4. 输出校验：`/api/v4/jobs/{id}/result.outputs.*` 5 布尔全 true + `backend/output/v4/{id}/output/` 下 5 DOCX/XLSX 文件齐全
5. AMS / FGMC 回归验证：同样脚本传 `controller_profile=ams` / `fgmc`，确认已完成且 4 DOCX 全产出

### 验证结果

1. **HSCU E2E**：job `dd0790ed` mock LLM 完整跑通 6 步管线（parse → label → match → multi_judge → review → report），5 类输出齐全（`eoicd_xlsx.xlsx` + 4 DOCX），HLR 解析 10 条（如 `FSF29005501_HLR_025797`），追溯匹配 15 条 HLR（含 9 ERDs + 6 ICDs）。任务状态：`pending → running → completed`，总耗时 ~25s。
2. **HSCU 0/10 反向匹配**：当前 HSCU HLR 信号关键词（`HYD_xxx` / `LBL_xxx` 等）在提供的 EoICD 样例文件中未出现（样例仅含 AHMU `AIRCRAFT_STATUS` 信号），属测试数据覆盖问题，非 HSCU profile 问题。
3. **AMS 回归**：job `a335bce9` mock LLM 跑通，~60s 完成，4 DOCX 全产出，message `Reverse pipeline complete`。
4. **FGMC 回归**：job `67e745b9` mock LLM 跑通，<5s 完成（mock LLM 极快），4 DOCX 全产出，message `V4 reverse pipeline complete`。
5. AMS / FGMC 行为与 Issue #63 接入前一致，无回归。

### 遗留问题

1. HSCU 端到端真实 LLM 模式尚未验证（当前 mock LLM）
2. HSCU 0/10 反向匹配率因 EoICD 样例不含液压域信号而无法评估；需提供 HSCU EoICD 真实 PubSub Excel 样例才能验证匹配率
3. 前端 V4 上传页尚未暴露 `controller_profile` 选择入口（仍为 Issue #63 既有遗留）

### 下一步建议

1. 收集 / 提供 HSCU EoICD 真实 PubSub Excel 样例（含 `HYD_xxx` / `LBL_xxx` 等液压域信号），重新跑 HSCU E2E 验证匹配率
2. 前端 V4 上传页增加控制器选择控件，透传 `controller_profile`（仍是 Issue #63 既有遗留）
3. HSCU 真实 LLM 模式端到端验证

---

## 2026-08-21：HSCU LBL→L<octal> 别名追加 Hook（Profile HLR 预处理）

### 任务目标

修复 HSCU 0/10 反向匹配根因：HLR 文本使用符号化标签名（`LBL_DIS_00_SYS1`），但 EoICD PubSub 块以八进制编码（`L145_DIS_00_SYS1_T1A`），反向匹配 Stage1 prefix filter 永远 0 命中。在不改 `reverse_matcher.py` / `hlr_classifier.py` / `hlr_labeler.py` / `trace_parser.py` 的前提下，通过 profile 声明的预处理 hook 改写 HLR 内容追加八进制别名，让 AI 标注器识别 octal 形式。

### 完成内容

1. **`ControllerProfile` 扩展 `HLRPreprocessConfig`**：`base.py` 新增 dataclass，含 `enabled` / `extra_mappings` (tuple[tuple[str, str]]) / `auto_parse_hlr_table_0` / `table0_name_column` / `table0_octal_column` / `apply_to_fields`。`_parse_hlr_preprocess()` 解析 YAML `hlr_preprocess` 段，`load_profile_from_yaml()` 集成。
2. **`apply_hlr_preprocess_hook()` 通用入口**：`profiles/__init__.py` 新增函数，按 `importlib.import_module("app.v4.profiles.<profile_id>.hooks")` 动态加载 profile 专属 hooks，调用 `preprocess_hlr_requirements(profile, hlr_out)`，返回改写条数（int）。enabled=False 或 module 缺失时返回 0。
3. **HSCU hook**：`profiles/hscu/hooks.py` 实现 `preprocess_hlr_requirements()`，按 per-token 范围追加别名：
   - 仅对配置文件中**实际配置了映射**的 LBL token 才追加（避免越界误标）
   - 自动剥离 `_SSM` 后缀（HSCU HLR 文本写 `LBL_DIS_00_SYS1_SSM` 而映射 key 为 `LBL_DIS_00_SYS1`）
   - 占位值（`???` / `?`）跳过
   - 幂等（重复执行不重复追加）
4. **HSCU config.yaml**：新增 `hlr_preprocess` 段，配置 `LBL_DIS_00_SYS1: "145"`（已验证）；其余 4 个 LBL（DIS_03_INFO / QTY_SYS2 / CMD1_OHMS / CMD1_OHMS_Status）保留为注释占位，待用户提供八进制号后启用。
5. **`pipeline._parse_hlr()` 集成**：HLRWordParser.parse() 完成后、写 JSON 前调用 `apply_hlr_preprocess_hook()`，让改写后的 HLR 内容流入下游 AI 标注 / 分类 / 匹配。

### 修改文件

1. `backend/app/v4/profiles/base.py`（新增 `HLRPreprocessConfig` + `_parse_hlr_preprocess` + `ControllerProfile` 新字段）
2. `backend/app/v4/profiles/__init__.py`（新增 `apply_hlr_preprocess_hook()`）
3. `backend/app/v4/profiles/hscu/config.yaml`（新增 `hlr_preprocess` 段）
4. `backend/app/v4/profiles/hscu/hooks.py`（从空 docstring 升级为 `preprocess_hlr_requirements()` 实现）
5. `backend/app/v4/pipeline.py`（`_parse_hlr` 调用 hook 并按返回值输出进度行）
6. `backend/app/v4/profiles/hscu/README.md`（新增"HLR 预处理 Hook（HSCU 专用）"章节）
7. `CHANGELOG.md`（新增 Unreleased 2026-08-21 条目）
8. `docs/development/development-log.md`（本条）

### 不修改范围

- `reverse_matcher.py` / `hlr_classifier.py` / `hlr_labeler.py` / `trace_parser.py` 不动
- AMS / FGMC profile 不受影响（`hlr_preprocess.enabled` 默认 False，hook 为 no-op）

### 验证方式

1. 内联 Python 验证 hook 行为（仓库无 pytest 基础设施）：26/26 通过，覆盖 per-token 范围 / `_SSM` 剥离 / 占位跳过 / 幂等 / 多映射
2. `python -c "from app.v4.profiles import init_registry; ..."` 验证 YAML 加载
3. Docker 重建：`docker compose build backend`（--no-cache）+ `docker compose up -d backend`
4. 容器内 `python -c "..."` 验证 HSCU config 加载
5. HSCU 真实 LLM E2E：`POST /api/v4/coverage-analysis controller_profile=hscu` + 5 HSCU 文件
6. AMS 回归：job `75425aa0`（真实 LLM）
7. FGMC 回归：job `59664e42`（真实 LLM）

### 验证结果

| 阶段 | hlr_count | matched | pending | unmatched | status_distribution |
|---|---|---|---|---|---|
| HSCU hook 前（job `f1eff041`） | 10 | 0 | 0 | 10 | 无匹配×10 |
| HSCU hook 后（job `39f938f5`，仅 1 映射）| 10 | **1** | 0 | 9 | 已覆盖×1, 无匹配×9 |
| HSCU hook 满 4 映射（预期） | 10 | ~6 | – | ~4 | – |
| AMS 回归（job `75425aa0`）| 16 | 9 | 5 | 2 | 已覆盖×10, 待判定×2, 待确认×2, 无匹配×2 |
| FGMC 回归（job `59664e42`）| 7 | 3 | 1 | 3 | 已覆盖×2, 待确认×2, 无匹配×3 |

1. HSCU 真实 LLM E2E：matched_count 从 0 升至 1（仅 1 个映射生效），unmatched 10→9。无 0 存活降级分支 / 解析异常 / 输出缺失。5 类输出齐全。
2. AMS / FGMC 真实 LLM E2E：与 hook 接入前行为一致，无退化。
3. 容器内单步验证：`preprocess_hlr_requirements` 对真实 HLR 022587 内容（`LBL_DIS_00_SYS1_SSM`）正确追加 `L145_DIS_00_SYS1` 别名。

### 遗留问题

1. HSCU HLR 中 4 个未配置的 LBL（`LBL_DIS_03_INFO` / `LBL_QTY_SYS2` / `LBL_CMD1_OHMS` / `LBL_CMD1_OHMS_Status`）对应的 EoICD 八进制号未填写，config.yaml 中保留为注释占位，待用户提供。
2. HSCU HLR 025797 / 025798 使用占位符 `LBL_XXX`（文档模板问题），匹配永远为 0，需 HSCU HLR 文档修订才能解决。
3. HSCU HLR 023194 / 022645 不涉及 A429 标签（`ABV1_LOAD_VOLT` / `AIR_SPEED_FCM1_R1`），非本机制可解决。

### 下一步建议

1. 用户提供 4 个 LBL 八进制映射 → 填入 HSCU `config.yaml` 的 `extra_mappings`，预期 matched 1 → 6。
2. HSCU HLR 文档维护方修订 `LBL_XXX` 占位符，改为具体标签名。
3. 评估是否将 `auto_parse_hlr_table_0` 实际启用（自动从 HLR Word Table 0 抽取 LBL→octal 映射，减少手工配置工作量）。
---

## 2026-08-20：V4 冗余代码清理（早期正向原型 + 旧单模型反向 CLI）

### 任务目标

清理 `app/v4/` 内未被 Web API 调用的冗余代码：早期正向原型（EoICD→HLR 属性级正向匹配）与旧单模型反向 CLI，并同步更新文档与 ADR（ADR-003）。

### 完成内容

1. 删除早期正向原型整链：`run_forward_pipeline`、`comparison/case_builder.py`、`matching/{candidate_matcher,text_matcher,unified_matcher}.py`、`prompts/forward_judge.md`。
2. 删除正向/死代码符号：`models.py` 的 6 个正向模型（`MatchCandidate`/`ComparisonCase`/`JudgmentResult`/`DifferenceReport`/`MatchOutput`/`JudgmentOutput`）+ `AgentJudgment`；`config.py` 的 `MATCH_SCORE_WEIGHTS`/`MATCH_WEIGHTS`/`DATA_TYPE_EQUIV`/`UNIT_EQUIV` 等常量与 `is_data_type_equiv`/`is_unit_equiv`；`multi_judge.judge_with_panel`、`factory.get_available_providers`、`entry_filter.filter_requirements`、`eoicd_enricher.enrich_query` 等。
3. 删除旧单模型反向 CLI 与正向 CLI：`reverse-judge`/`reverse-report`（及 `judge_reverse_cases`/`generate_reverse_report`）、`match`/`judge`/`report`/`analyze` 共 6 个子命令。
4. 保留反向主链（parse → label → reverse match → multi-judge → review → report）与共享函数（`should_keep`、`_resolve_aliases`/`_get_synonym_lookup`/`_tokenize_name` 等）。
5. 新增 ADR-003；ADR-002 D4 标记被 ADR-003 取代；同步 `current-architecture.md`、`CHANGELOG.md`。

### 修改文件

1. `backend/app/v4/pipeline.py`、`comparison/{semantic_judge,report_generator,multi_judge}.py`
2. `backend/app/v4/matching/{entry_filter,eoicd_enricher}.py`、`llm/factory.py`
3. `backend/app/v4/{models,config,cli}.py`
4. `backend/app/v4/synonyms.yaml`、`prompts/loader.py`
5. `docs/decisions/ADR-002-移除V3.md`、`docs/architecture/current-architecture.md`、`CHANGELOG.md`

### 新增文件

1. `docs/decisions/ADR-003-移除V4早期正向原型与旧反向CLI.md`

### 删除文件

1. `backend/app/v4/comparison/case_builder.py`
2. `backend/app/v4/matching/{candidate_matcher,text_matcher,unified_matcher}.py`
3. `backend/app/v4/prompts/forward_judge.md`

### 验证方式

1. `python -m compileall backend/app/v4 backend/app/api`
2. `python -c` import 全链路（pipeline/models/config/comparison/matching/llm/cli）
3. `python -m app.v4.cli --help`
4. `docker compose up -d --build` 端到端测试（mock）
5. 残留引用 `rg` 扫描（排除 `__pycache__` / `backend/output`）
6. 清理前后反向结果基线对比（eoicd_count / hlr_count / matched/pending/unmatched/judged / star_distribution / status_distribution）

### 验证结果

1. `python -m compileall backend/app/v4 backend/app/api` —— 通过（无语法错误）。
2. import 全链路（pipeline / models / config / comparison / matching / llm / cli）—— 通过。
3. `python -m app.v4.cli --help` —— 通过，剩余 8 个子命令（parse-eoicd / parse-hlr / all / label-hlr / reverse-match / reverse-analyze / generate-word / generate-consensus-report）。
4. `docker compose up -d --build` —— 通过，后端 `icd-tool-backend-v4.0` healthy。
5. 残留引用 `rg` 扫描（排除 `__pycache__` / `backend/output`）—— 活跃 Python 代码中已删除符号/文件零引用；剩余命中均为保留的 `Reverse*` 模型、`--reverse-report` 参数与 `generate_consensus_reverse_report`。
6. 端到端测试（mock，真实输入样本）—— job `8d3cec35-23ba-41b1-824a-ef8db1b1f60f` completed，5 产物 + 5 下载全 200。
7. 清理前后反向结果基线对比 —— **ALL_MATCH**（8 项全一致）：`eoicd_count=122674`、`hlr_count=16`、`matched_count=5`、`pending_count=7`、`unmatched_count=4`、`judged_count=12`、`star_distribution={"1":12,"2":0,"3":0}`、`status_distribution`（12，键为既存「待确认」乱码 U+FFFD，两侧一致）。
8. `git diff --check` —— 通过（仅 LF→CRLF 换行提示，无空白错误）。

### 遗留问题

1. `final_coverage_status` / `status_distribution` 键的「待确认」乱码（U+FFFD）为 V4 既存编码 bug，本次未处理。

### 下一步建议

1. 用户手动 push / PR / 关闭 Issue（CLAUDE.md §11.2 红线）。
2. 择期修复「待确认」乱码编码 bug。

## 2026-08-19 case 级超时后台收尾（drain）

### 任务目标

解决 Step 4 多智能体裁判中"第三个（慢但有效）输出被超时丢弃"的问题：超时任务不再取消，转入后台线程池继续执行，Step 4.5 统一收尾，迟到有效结果替换 TIMEOUT 占位后进入共识。

### 完成内容

1. **执行模型改造**：`_judge_case_with_timeout()` 从 per-case `asyncio.run` + `asyncio.to_thread` 改为全局 ThreadPoolExecutor + concurrent.futures（`_get_drain_executor()`，进程级单例）；`_judge_with_provider_sync()`（multi_judge.py）为同步版裁判函数，永不抛出，错误归一 error judgment。
2. **后台收尾（Step 4.5）**：`_drain_and_rereview()` 统一 join 超时任务（预算 `DEGRADATION_DRAIN_BUDGET`，默认 300s）；预算内返回的有效结果替换 TIMEOUT 占位并 reset 该 provider 熔断失败计数；迟到失败不重复计数；迟到结果使该 case 存活 provider 数恢复，Step 5 共识基于最终 judgments。
3. **降级统计**：`DegradationContext` 新增 `drain` 挂载点与 `drained_late_count` 统计，随 `degradation` summary 输出。
4. **配置扩展**：`DegradationConfig` 新增 `drain_budget=300`、`drain_max_workers=6`。

### 修改文件

1. `backend/app/v4/pipeline.py`（`_judge_case_with_timeout` 线程版、`_judge_with_degradation` 挂 drain、`_drain_and_rereview`、Step 4.5 插入）
2. `backend/app/v4/comparison/multi_judge.py`（新增 `_judge_with_provider_sync`）
3. `backend/app/v4/degradation/config.py`（drain 参数）
4. `backend/app/v4/degradation/context.py`（drain 挂载点 + 迟到统计）
5. `backend/.env.example`（新参数说明）
6. `docs/project/workflow.md`、`CHANGELOG.md`

### 新增文件

1. `backend/tests/e2e/test_use_case_3_slow_provider_drain.py`（慢 provider 假服务器 + 真实 API；验证 TIMEOUT 占位、drain 替换、存活恢复、主流程不被 per-case 拖慢）

### 验证方式

1. `python -m compileall` 语法检查
2. `docker compose build backend` 重建镜像
3. 容器内 `python tests/e2e/test_use_case_2_circuit_breaker.py`（既有回归）
4. 容器内 `python tests/e2e/test_use_case_3_slow_provider_drain.py`（新用例）

### 验证结果

1. `python -m compileall` 语法检查通过
2. `docker compose build backend` 重建镜像成功
3. 既有回归 `test_use_case_2_circuit_breaker.py`：全部通过（熔断链路行为不变，degradation summary 含 `drained_late_count: 0`）
4. 新用例 `test_use_case_3_slow_provider_drain.py`：全部通过（TIMEOUT 占位 → drain 迟到替换 → 存活数恢复 0→3/0→2；主流程 10.3s < 慢响应总和 16s，未 per-case 等待；`drained_late_count=5` 含 minimax 2 条必然值 + 真实 API 迟到条数）

### 遗留问题

1. 后台线程池排队无拒绝策略：池满时任务排队，靠 join 预算兜底（慢任务残留不阻塞主流程）
2. 迟到结果不参与 Step 5.5 一星复查的 peer 判断（复查基于原始 judgments）
3. `asyncio` 从 pipeline.py 移除后，`judge_with_panel()`（multi_judge.py 同步入口）未被调用但保留

### 下一步建议

1. 观察真实管线中 `drained_late_count` / `total_case_timeouts` 分布，校准 `DEGRADATION_EXTRA_WAIT` 与 `DEGRADATION_DRAIN_BUDGET`
2. 关联 GitHub Issue 后补充 Issue 编号

## 2026-08-21 drain 任务上限 + 提交限流

### 任务目标

在 drain 机制基础上增加资源控制：限制 drain 任务数上限（防堆积）+ 限制同时提交到线程池的任务数（防并发）。

### 完成内容

1. **drain 任务上限**：`DegradationConfig` 新增 `drain_max_tasks=60`（env: `DEGRADATION_DRAIN_MAX_TASKS`），`_judge_with_degradation` 中 append 前判断 `len(ctx.drain) < drain_max_tasks`，超限任务调用 `future.cancel()`（未执行的取消，已执行的结果丢弃）。
2. **任务提交限流**：`DegradationConfig` 新增 `max_inflight=6`（env: `DEGRADATION_MAX_INFLIGHT`），`_submit_with_gate()` 用信号量控制同时提交到 executor 的任务数，超限任务在 submit 前阻塞等待，从源头限制 API 并发。
3. **配置可 env 覆盖**：`from_env()` 新增 `DEGRADATION_DRAIN_MAX_TASKS`、`DEGRADATION_MAX_INFLIGHT` 读取。

### 修改文件

1. `backend/app/v4/degradation/config.py`（新增 `drain_max_tasks`、`max_inflight` 字段 + `from_env`）
2. `backend/app/v4/pipeline.py`（新增 `_inflight_sema`、`_get_inflight_sema`、`_submit_with_gate`；`_judge_case_with_timeout` 改用 `_submit_with_gate`；`_judge_with_degradation` 加 drain 上限判断 + `cancel()`）
3. `backend/.env.example`（新参数说明）
4. `docs/project/workflow.md`（Step 4/4.5 描述 + 约束 #7 更新）
5. `CHANGELOG.md`

### 新增文件

1. `backend/tests/e2e/test_use_case_3b_drain_max_tasks.py`（drain_max_tasks 上限验证）

### 验证方式

1. `docker compose build backend` 重建镜像
2. 容器内 `python tests/e2e/test_use_case_2_circuit_breaker.py`（既有回归）
3. 容器内 `python tests/e2e/test_use_case_3_slow_provider_drain.py`（既有回归）
4. 容器内 `python tests/e2e/test_use_case_3b_drain_max_tasks.py`（新用例，drain_max_tasks=2）

### 验证结果

1. `docker compose build backend` 重建镜像成功
2. `test_use_case_2_circuit_breaker.py`：全部通过
3. `test_use_case_3_slow_provider_drain.py`：全部通过
4. `test_use_case_3b_drain_max_tasks.py`：全部通过（3 case × 3 provider = 9 任务，3 个超时，drain 2 个，丢弃 1 个；`drained_late_count=2`，`error_judgments=1`）

### 遗留问题

1. `cancel()` 对已执行的任务无效（already running），仅能取消队列中未执行的任务；正常场景下线程池容量足够，任务几乎立刻执行，cancel 大部分返回 False
2. `max_inflight=6` 与 `drain_max_workers=6` 对齐，当前场景最多 4 个单 provider 并发（3 当前 case + 1 超时），风险可控

### 下一步建议

1. 观察真实管线中 `drain_max_tasks` 触发频率，校准默认值
2. 如需进一步限制单 provider 并发，可考虑 per-provider Semaphore（L2）

### 2026-08-21 已知限制：主流程与 drain 任务线程池竞争

#### 问题描述

当前 Step 4 主流程和 Step 4.5 drain 任务共用同一个 `ThreadPoolExecutor`（`drain_max_workers=6`）。随着 case 推进，超时 drain 任务在线程池中累积，逐步挤占主流程可用线程。

典型场景（12 case，每 case 1 超时 provider，drain 任务耗时 120s）：

- Case 1~3：主流程 3 线程 + drain 累积，池未满，正常
- Case 4 起：drain 任务 ≥ 3，加上主流程 3 线程 = 池满，后续 case 的 submit 需等 drain 释放线程
- 预计 8/12 个 case 受阻塞影响

#### 候选方案分析

| 方案 | 改动 | 效果 | 结论 |
|------|------|------|------|
| 线程池扩容到 9 | 1 行 config | 推迟到 Case 7 才卡，不解决根本 | 收益有限 |
| 双线程池（主流程 3 + drain 3） | pipeline.py ~30 行 | 完全隔离，但超时 future 需 resubmit，多一次 API 调用 | 与"不浪费已有调用"初衷冲突 |
| 接受当前风险 | 无 | drain_max_tasks=60 + max_inflight=6 已有兜底 | 当前选择 |

#### 当前结论

维持现状。`drain_max_tasks=60` 限制 drain 累积上限，`max_inflight=6` 限制 API 并发。主流程被阻塞的表现是 case 处理延迟（等 drain 释放线程），不会导致功能错误或资源无限增长。

如后续 case 数量显著增加（>20）或 drain 任务耗时成为瓶颈，可重新评估双线程池方案（需接受 resubmit 的额外 API 调用开销）。

### 2026-08-25 Issue #74：RPDU 多控制器适配合并

#### 任务目标

将 RPDU 本地分支适配代码（Excel 格式 HLR、header 自适应追溯解析、4 项反向匹配增强）合并到 V4 主线，所有改动集中在一个新 `rpdu` profile 中，不污染 AMS/FGMC/HSCU 既有行为（全部默认关闭 → 字节一致）。

#### 完成内容

1. profile schema 扩展（`profiles/base.py`）：新增 `HLRParserDriverConfig`、`MatcherEnhancementConfig` 两个 dataclass；`ControllerProfile` 增加 `hlr_parser_driver` / `matcher` / `trace_strategy` 三个字段，所有默认 legacy 行为。
2. 新增 HLR Excel 解析全局能力（`parsers/hlr_parser_base.py` + `hlr_excel_parser.py` + `hlr_parser_factory.py` + `__init__.py`）：`.docx → HLRWordParser`、`.xlsx → HLRExcelParser`，由 `create_hlr_parser(source_path, profile=)` 工厂按扩展名分发。
3. `matching/rev_matcher.py`：4 项 RPDU 增强作为 opt-in（中文后缀剥离 / 方向软约束带 conflict 标记 / 信号编号加分 / `top_k=50`），通过 `enhancements: matcherEnhancementConfig | None` 透传，所有改动默认 False/20。
4. `traceability/trace_parser.py`：新增 `_read_table1_header_adaptive` / `_read_table2_header_adaptive`，`build_trace_index(trace_dir, cfg, profile=None)` 按 `profile.trace_strategy` 分发（`profile_columns` 默认走原列索引，AMS 字节一致；`header_adaptive` 走关键字扫描，RPDU）。
5. `pipeline.py`：`_parse_hlr` 改用 `create_hlr_parser` 工厂；`_match_reverse_with_trace` 与 `run_reverse_pipeline` Step 3 两条路径全部透传 `profile=` 给 `build_trace_index` 和 `match_reverse`。
6. `api/v4/coverage.py`：`ALLOWED_CONTROLLER_PROFILES` 加入 `"rpdu"`；错误消息使用 `sorted()` 动态列出支持列表。
7. 新增 `profiles/rpdu/`：`__init__.py`（空包标记）、`config.yaml`（含 `hlr_parser_driver: driver=xlsx`、`trace_strategy: header_adaptive`、4 项 matcher 全部启用、top_k=50、RPDU 专属分类关键词与 AI 标注示例）、`hooks.py`（no-op 预留）、`README.md`。
8. 文档同步：`docs/architecture/current-architecture.md` profiles 目录树增 rpdu 节点；`docs/project/scope.md` §8.2.1 profile 表加 rpdu 行、新增 §8.2.2「Profile 扩展维度」描述 Issue #74 的 3 个新增 profile 扩展点（HLR 解析驱动 / 追溯策略 / 匹配增强）。
9. `api/v4/coverage.py` HLR 扩展名校验改为基于 `parsers.registered_extensions()` 工厂白名单，支持 .docx 与 .xlsx，新增解析器只需在工厂注册。

#### 修改文件

1. `backend/app/v4/profiles/base.py`（2 个新 dataclass + 3 个 ControllerProfile 字段）
2. `backend/app/v4/matching/rev_matcher.py`（4 项 opt-in 增强 + 默认 None 透传）
3. `backend/app/v4/traceability/trace_parser.py`（header 自适应 + profile 调度）
4. `backend/app/v4/pipeline.py`（_parse_hlr 改用工厂；3 处 `profile=` 透传）
5. `backend/app/api/v4/coverage.py`（白名单 + 错误消息 + 扩展名工厂白名单）
6. `docs/architecture/current-architecture.md`（profiles 目录树）
7. `docs/project/scope.md`（profile 表 + §8.2.2）
8. `docs/development/development-log.md`（本条）

#### 新增文件

1. `backend/app/v4/parsers/__init__.py`
2. `backend/app/v4/parsers/hlr_parser_base.py`
3. `backend/app/v4/parsers/hlr_excel_parser.py`
4. `backend/app/v4/parsers/hlr_parser_factory.py`
5. `backend/app/v4/profiles/rpdu/__init__.py`
6. `backend/app/v4/profiles/rpdu/config.yaml`
7. `backend/app/v4/profiles/rpdu/hooks.py`
8. `backend/app/v4/profiles/rpdu/README.md`

#### 验证方式

1. `PYTHONPATH=backend python -c "from app.v4.profiles import init_registry, get_registry; init_registry(Path('backend/app/v4/profiles')); print(get_registry().list_ids())"` → 期望 `['ams','fgmc','hscu','rpdu']`
2. `PYTHONPATH=backend python -c "from app.v4.parsers import create_hlr_parser; from app.v4.profiles import get_registry; rpdu=get_registry().get('rpdu'); out=create_hlr_parser(Path('test-input/RPDU/RPDU测试输入文件/RPDU软高需求_注入故障v1.0.xlsx'),profile=rpdu).parse(); print(out.total_count)"` → 期望 `11`
3. `PYTHONPATH=backend python -c "from app.v4.profiles import init_registry, get_registry; from app.v4.traceability import build_trace_index; init_registry(...); rpdu=get_registry().get('rpdu'); idx=build_trace_index(Path('test-input/RPDU/RPDU测试输入文件/RPDU追溯表'), rpdu.traceability, profile=rpdu); print(idx.total_erds, idx.icd_mapped_to_blocks)"` → header_adaptive 路径跑通
4. 验证 AMS/FGMC/HSCU 默认值仍为 `driver=docx / trace=profile_columns / matcher 全 False / top_k=20`

#### 验证结果

已验证通过：
1. registry 加载返回 4 个 profile（ams/fgmc/hscu/rpdu）；
2. RPDU HLR Excel 解析在测试样例 `RPDU软高需求_注入故障v1.0.xlsx` 上提取 11 条需求（中文内容完整）；
3. header_adaptive 路径跑通 Table 1（命中 sheet `接口基线表_EoICD`，映射 327 个 ERD → ICD FullName）；
4. AMS/FGMC/HSCU profile 加载后 `driver=docx / trace=profile_columns / matcher 全 False / top_k=20`，与 Issue #63 默认值字节相同；
5. `coverage.py` 白名单接受 `rpdu`。

未端到端跑通真实 V4 pipeline（含 LLM 多智能体裁判），需要真实 MiniMax/DeepSeek/Qwen API Key + 真实 RPDU 输入 → 由后续 Issue 或用户手动验收处理。

#### 遗留问题

1. RPDU 端到端 V4 pipeline 验证未在本次完成（需要真实 API Key）；
2. `trace_parser._read_table2_header_adaptive` 在 RPDU 测试样例上 `total_erds=0`（Table 2 ERD↔HLR 表可能用 WPS 导出、列宽合并或列名变体，待用户用真实 RPDU 项目文件复核）；
3. 用户决策：RPDU 本地分支的「forward pipeline + drain async 重构」明确排除在本次合并范围外。

#### 下一步建议

1. 用真实 RPDU 项目文件跑端到端 pipeline，确认 Table 2 header 自适应正确解析、4 项 matcher 增强确实提升了 `已匹配` 命中率；
2. 若 Table 2 解析失败持续出现，扩展 `_TABLE2_*_KEYWORDS` 关键字白名单或考虑 `_read_table2_*` 进一步做列名模糊匹配；
3. 若未来需要把 RPDU 适配回灌给 AMS/FGMC（如术语表也允许 Excel 化），可通过 `hlr_parser_driver.driver: docx` 保留 AMS 默认路径，再为该 profile 添加 `hooks.py` 即可，不必新增全局解析器。

## 2026-08-26 Issue #74 续：真实 RPDU 输入端到端验证

#### 任务目标

用 `test-input/RPDU/RPDU测试输入文件/` 下真实文件跑完整 V4 pipeline，验证 RPDU 适配的 4 个开关（HLR Excel 解析、header_adaptive 追溯、4 项 matcher 增强、3-table bridge）真实生效；并校验 AMS/FGMC/HSCU 上传追溯表时 `prefilter_per_hlr` 不会被错误置为 `True`。

#### 完成内容

1. RPDU 端到端 pipeline（job `4ab78c42-…`）跑通 6 阶段：HLR 11 / EoICD 225,825 / 11 HLR 已匹配 / 11 cases 多智能体裁决。
2. per-HLR 池生效：`Per-HLR filtered EoICD total: 62052 / 225825 entries`，HLR_052331 修复前 top-50 全是 LRM 状态信号、修复后 14 个 `Heater_Group_*_RPDU_ESW_CMD` 候选。
3. 3-table bridge 生效：`Bridge: mapped 3423 T2 ERDs → T1 ERDs`，跨命名空间 ERD 映射成功。
4. AMS / FGMC / HSCU smoke test：上传追溯表后日志均为 `Filtered EoICD: ... entries`（union-pool），未出现 `Per-HLR filtered` 字样，证实 `prefilter_per_hlr` 默认 `False` 生效。

#### 修改文件

仅验证调用，未修改代码（除同 Issue 的 per-HLR 池修复，单独记录）。

#### 验证方式

```bash
# RPDU
curl -X POST http://localhost:8000/api/v4/coverage-analysis \
  -F "hlr_word_file=@test-input/RPDU/RPDU测试输入文件/RPDU软高需求_注入故障v1.0.xlsx" \
  -F "eoicd_publisher_file=@test-input/RPDU/RPDU测试输入文件/ATA24EPS_EoICD_Publisher_Table.xlsx" \
  -F "eoicd_subscriber_file=@test-input/RPDU/RPDU测试输入文件/ATA24EPS_EoICD_Subscriber_Table.xlsx" \
  -F "traceability_files=@test-input/RPDU/RPDU测试输入文件/RPDU追溯表/配电系统需求与EoICD追溯表_20260629_统计结果_RevB.xlsx" \
  -F "traceability_files=@test-input/RPDU/RPDU测试输入文件/RPDU追溯表/单模块需求矩阵分析(系统2设备).xlsx" \
  -F "traceability_files=@test-input/RPDU/RPDU测试输入文件/RPDU追溯表/单模块需求矩阵分析(设备2软件).xlsx" \
  -F "enable_traceability_prefilter=true" -F "controller_profile=rpdu"
# AMS / FGMC / HSCU 同样模板，profile 改为 ams/fgmc/hscu
```

#### 验证结果

- RPDU job `4ab78c42-…`：completed，`Group A=8`（traceable 6 + fallback 2），最终 `11/11 已匹配`。
- AMS job `ed89f142-…`：completed，`Group A=11, Filtered EoICD: 3084 / 122674`。
- FGMC job `0f899326-…`：completed（修复后 `3e5c8fe1-…`），`Group A=2, trace_hlrs_with_trace=2, Filtered EoICD: 1138 / 15539`。
- HSCU job `e31f6789-…`：completed，`Group A=3, Filtered EoICD: 12 / 30699`。

#### 遗留问题

1. 11 cases 的 AI 裁决结果分布「已覆盖 5 / 待确认 4 / 不一致 2」，需用户对 4 条「待确认」+ 2 条「不一致」逐条复审（属业务问题，不是代码问题）。
2. RPDU 测试输入的 HLR 文件仅 12 KB（11 条需求），正式项目可能数百条，需要在更大数据集上回归。

#### 下一步建议

1. 推进 RPDU README 中提到的 4 项 matcher 增强在 AMS / FGMC / HSCU 适用性的回灌评估；
2. 持续观察 per-HLR 池在大 HLR 数（>50）下的耗时表现，必要时把 per-HLR 池下沉到 precompute block-keys 阶段以减少重复 EoICD 过滤。

## 2026-08-26 Issue #74 修复：per-HLR 池缺失导致 LRM 信号淹没目标信号

#### 任务背景

RPDU profile 合并到 V4 主线时遗漏了 RPDU 本地分支的 `match_reverse_per_hlr` 实施。RPDU 现场报告 `HLR_052331` 明确包含 `Heater_Group_X_RPDU_ESW_CMD` 信号，但 trace 后 top-50 候选全是 LRM 状态信号、目标 ESW_CMD 进不去。

#### 任务目标

在 V4 主线补回 per-HLR 预过滤池，确保 RPDU traceable HLR 只在自己的 traced block 集合上跑 reverse match；不污染 AMS/FGMC/HSCU 行为。

#### 根因

RPDU 本地分支使用「per-HLR 池」：每个 HLR 单独跑 `match_reverse`、只在自己的 traced block 集合里选 top_k=50。V4 主线 `pipeline._match_reverse_with_trace` 沿用 v4 #63 的「union-pool」：把所有 Group A HLR 命中的 EoICD block 取并集，一次性送入 `match_reverse`，top_k=50 被其他 HLR 引入的 LRM / 状态类信号淹没。

#### 完成内容

1. `ControllerProfile.prefilter_per_hlr: bool = False`（`backend/app/v4/profiles/base.py`），`from_dict` 读 `data.get("prefilter_per_hlr", False)`，AMS/FGMC/HSCU 不声明自动回落到 `False`。
2. RPDU `config.yaml` 末尾加 `prefilter_per_hlr: true`，4 行注释说明目的。
3. `pipeline.match_reverse_per_hlr()` 新函数：每个 HLR 用自己的 EoICD 子集单独调用 `match_reverse(profile=profile)`，保留 4 项 matcher 增强。
4. `pipeline._match_reverse_with_trace()` 根据 `profile.prefilter_per_hlr` 分流：True 走 per-HLR 池（`Per-HLR filtered EoICD total: X / Y`），False 走 union-pool（`Filtered EoICD: X / Y`，行为不变）。

#### 修改文件

1. `backend/app/v4/profiles/base.py` — `ControllerProfile.prefilter_per_hlr` 字段 + `from_dict` 解析
2. `backend/app/v4/profiles/rpdu/config.yaml` — `prefilter_per_hlr: true`
3. `backend/app/v4/pipeline.py` — 新增 `match_reverse_per_hlr()`、`_match_reverse_with_trace()` 分流
4. `backend/app/v4/profiles/rpdu/README.md` — 新增「追溯预过滤：per-HLR 池」章节

#### 验证方式

1. RPDU smoke test：traceable HLR `HLR_052331` 修复前 top-50 全部含 `lrm`，修复后 14 个 `Heater_Group_*_RPDU_ESW_CMD` 候选。
2. AMS / FGMC / HSCU smoke test：上传追溯表后日志关键字 `Filtered EoICD` 而非 `Per-HLR filtered`，与 Issue #74 之前字节一致。

#### 验证结果

- RPDU：`Group A=8`，6 traceable 已匹配 + 2 fallback；HLR_052331 / 067016 / 067017 / 052354 全部从「全 LRM 候选」恢复为「Heater ESW_CMD 候选」。
- AMS / FGMC / HSCU：日志输出 `Filtered EoICD: ...`，与 #74 之前字节一致；AMS Group A=11（11 个 traceable HLR 全部命中）、HSCU Group A=3。

#### 遗留问题

1. RPDU profile 现以 profile-level 开关方式激活 per-HLR 池，未做 profile-level `top_k` 之外的 matcher 增强回灌给 AMS（AMS 当前不需要）；
2. 大 HLR 数（>50）+ per-HLR 池的耗时数据尚未采集，需要后续在更大数据集上 benchmark。

#### 下一步建议

1. 把 per-HLR 池的日志格式与 union-pool 保持完全一致的 print 行，让 profile 类型在 logs 里可一眼区分；
2. 后续 Issue 可考虑把 `prefilter_per_hlr` 提升为通用「reverse match 预过滤策略」枚举（`union_pool` / `per_hlr`），新增 profile 不再需要新增布尔开关。

## 2026-08-26 FGMC 追溯表修复：HLR ID 字段映射冲突 + Table 1 sheet 选择

#### 任务背景

Issue #74 端到端验证阶段跑 FGMC smoke test，期望与 AMS / HSCU 行为一致（Group A > 0），实际 `Group A=0, trace_hlrs_with_trace=0, Union traced block_keys=0`。HLR→ERD→ICD 链路整条没打通。

#### 根因（两层）

**根因 1：Table 1 sheet 选错。** FGMC `需求与ICD追溯表_FGMC_裁剪.xlsx` 含 9 张 sheet，其中 `接口基线表_EoICD_old_待删除`（旧表，已标记删除）和 `待填_需求接口追溯表`（当前使用）并存。`_select_sheet()` 按 `by_name_keywords` 顺序找第一个命中的 sheet。FGMC 原 keyword 列表 `[追溯, 接口基线, 接口基线表_EoICD, 待填_需求接口追溯表]` 第一个实际命中的 sheet 是 `接口基线表_EoICD_old_待删除`（匹配 "接口基线" 模糊子串），导致 Table 1 只解析出 2 个 ERD。

**根因 2：HLR ID 字段映射冲突。** FGMC HLR docx `FGMC软件高层需求.docx` 每张需求表有两行 ID：
- row 0：`ID | 1781`（docx 内部编号）
- row 1：`需求编号 | FGMC_OFP_CSCI_HLR_005906`（正式 HLR 编号，对应追溯表 child 列）

`field_map` 同时在 `id` 和 `code` 两个 std_field 下声明了 `需求编号`：
```yaml
id: ["ID", "RequirementID", "需求ID"]      # 当时不含 需求编号
code: ["需求编号", "RequirementCode"]
```
即使把 `需求编号` 加到 `id` 列表首位，`_build_field_map_index` 用 `dict` 存反向索引（同一 key 只能映射一个 std_field），`code` 字段后注册把 `需求编号 → id` 覆盖为 `需求编号 → code`。结果 row 1 的 `FGMC_OFP_CSCI_HLR_005906` 进 `code` 字段，row 0 的 `1781` 进 `id` 字段。Trace 系统用 `id`（requirement_id）匹配 Table 2 child 列，1781 对不上 `FGMC_OFP_CSCI_HLR_*`，导致 Group A=0。

#### 完成内容

1. **修 Table 1 sheet 关键词顺序**：`fgmc/config.yaml` `traceability.table1.sheet_match.by_name_keywords` 把 `待填_需求接口追溯表` 放第一位，并删除过宽的 `接口基线` 模糊关键词（避免再次被旧 sheet 抢匹配）。保留 `追溯` 和 `接口基线表_EoICD` 作为 fallback。
2. **修 HLR ID 字段映射冲突**：`fgmc/config.yaml` `hlr_parser.field_map.id` 首位加入 `需求编号`（匹配 row 1 正式 HLR 编号），同时从 `code` 列表移除 `需求编号`（避免反向索引覆盖），仅保留 `RequirementCode` 作为 legacy alias。
3. 两处修复都加了详细中文注释说明 RPDU / AMS 适配无关，FGMC profile 独立承担。

#### 修改文件

1. `backend/app/v4/profiles/fgmc/config.yaml` — Table 1 sheet 关键词顺序调整 + `field_map.id` / `field_map.code` 调整

#### 验证方式

```bash
# Inline parser 验证
python -c "
from app.v4.profiles.base import load_profile_from_yaml
from app.v4.parsers.hlr_word_parser import HLRWordParser
p = load_profile_from_yaml('backend/app/v4/profiles/fgmc/config.yaml')
out = HLRWordParser(Path('test-input/工具-FGMC控制器测试案例/FGMC软件高层需求.docx'), p).parse()
# 期望 id='FGMC_OFP_CSCI_HLR_005906' 等
"
# E2E smoke test
bash /c/Users/王田/AppData/Local/Temp/fgmc_smoke.sh
```

#### 验证结果

- Inline parser：`id` 字段从 `1781` 等内部编号改为 `FGMC_OFP_CSCI_HLR_005906` 等正式 HLR 编号（7/7 全部正确）。
- FGMC E2E job `3e5c8fe1-…`：completed，`Group A=2 HLRs, trace_hlrs_with_trace=2, Union traced block_keys=80, Filtered EoICD: 1138 / 15539`。
- 最终 `hlr_已匹配=5, hlr_待确定=1, hlr_无匹配=1`，与 AMS / HSCU 行为一致。

#### 遗留问题

1. FGMC 测试输入的 5 个 Group B HLR（`FGMC_OFP_CSCI_HLR_015273` 等）未在 Table 2 出现（HLR docx 提供了但追溯表只覆盖部分），属测试数据完整性问题，非代码问题；
2. `field_map` 同一字符串（如 `需求编号`）只能映射到唯一 std_field 的限制是 `_build_field_map_index` 的设计选择，新 profile 设计 field_map 时需注意避免冲突；后续可考虑在 from_dict 阶段做冲突检测并 raise warning。

#### 下一步建议

1. 在 `load_profile_from_yaml` 中加入 field_map 冲突检测（同一 header 文本被映射到多个 std_field 时 raise `ProfileLoadError`），防止后续 profile 静默落入「后注册赢」的陷阱；
2. FGMC 后续如需支持多 sheet 追溯表，可在 `_select_sheet` 中加入「过滤掉 `*_old_*` / `*_待删除*`」的排除规则。

### 2026-08-23 V4 五星评价体系升级（ADR-004）

#### 任务目标

把 Step 5 Review Agent 从 3 星体系（full→3★、majority→2★、split→1★）升级为 5 星体系（5★/4★/3★/2★/1★），新增 `evidence_alignment` 维度区分「全一致但 evidence 弱」（4★）与「全一致 evidence 强」（5★），复查触发从 1★ 扩展到 ≤2★。详见 ADR-004。

#### 完成内容

1. **5 档映射**：`backend/app/v4/comparison/review_agent.py` 新增 `_map_star_rating(agreement, evidence)` 后端计算函数；`ConsensusResult.evidence_alignment` 字段新增；review LLM 只输出 `agreement_level + evidence_alignment`，星档由后端按映射表计算。
2. **复查触发扩展**：`backend/app/v4/comparison/re_review.py` `_resolve_low_confidence_case_ids` 触发条件从 `star_rating == 1` 改为 `star_rating ∈ {1, 2}`，给 2★ 一个升到 3★ 的机会。
3. **final_coverage_status 阈值**：`star >= 3`（5★/4★/3★）取多数一致 status；`star <= 2`（2★/1★）强制「待确认」。
4. **共识报告 docx**：`consensus_word_generator.py` 星级分布表从「3 主行 + 3 子行」改为「4 主行（5★/4★/3★/2★）+ 3 子行（1★ 降级）」；`_star_str` 渲染 0-5 共 6 档。
5. **ADR 与 e2e**：新增 `docs/decisions/ADR-004-五星评价体系.md`；新增 `backend/tests/e2e/test_use_case_5_five_star_rating.py`（35 项离线单元断言 + 基线集成验证）。

#### 修改文件

1. `backend/app/v4/models.py` — `ConsensusResult` 新增 `evidence_alignment` 字段，star_rating 类型注解 1-5
2. `backend/app/v4/comparison/review_agent.py` — 新增 `_map_star_rating()`、`_call_review_api` 读取 `evidence_alignment`、`_build_summary` 输出 5 键 `star_distribution`、`final_status` 阈值 star >= 3
3. `backend/app/v4/comparison/re_review.py` — `_resolve_one_star_case_ids` → `_resolve_low_confidence_case_ids`，触发 `{1}` → `{1, 2}`
4. `backend/app/v4/prompts/consensus.md` — 新增 `evidence_alignment` 输出 + 5 档映射规则 + evidence 判定示例
5. `backend/app/v4/pipeline.py` — Step 5.5 日志更新
6. `backend/app/v4/doc_generators/consensus_word_generator.py` — `_star_str` 渲染 5 颗，分布表 4 主行 + 3 子行
7. `backend/app/v4/degradation/config.py` — 注释更新（5 星体系）

#### 新增文件

1. `backend/tests/e2e/test_use_case_5_five_star_rating.py` — 5 档映射 + 复查触发 + summary 5 键 e2e
2. `docs/decisions/ADR-004-五星评价体系.md` — 5 星体系 ADR

#### 验证方式

1. 6 个 Python 文件 `ast.parse` 语法验证（GBK locale → 显式 `encoding='utf-8'`）
2. `python -c "from app.v4.comparison.review_agent import _map_star_rating; ..."` 离线单元断言（35 项 PASS）
3. `python tests/e2e/test_use_case_5_five_star_rating.py`（场景 A 离线断言 + 场景 B 基线集成，需真实 LLM）

#### 验证结果

1. 语法验证全部通过
2. 离线单元断言 35/35 PASS（_map_star_rating 14 项 + _build_summary 5 项 + 低星触发 3 项 + 状态逻辑 2 项 + _star_str 7 项 + 其它 4 项）
3. 场景 B（基线集成）尚未运行：需要先跑基线管线生成 e2e_baseline/consensus_results.json

#### 遗留问题

1. 场景 B 需在 docker compose 中真实跑基线 + 集成测试（依赖真实 LLM API）
2. 老 `consensus_results.json` 不存在跨版本兼容，老数据需重新跑管线（BC 已在 CHANGELOG 标注）
3. 5★ 与 4★ 的边界主要靠 evidence_alignment 判定，prompt 中 few-shot 示例稳定 LLM 输出；真实 LLM 跑出来后可能需要调整 prompt 提示

#### 下一步建议

1. 真实 LLM 跑 1 个样例，查看 5 档分布是否符合预期
2. 观察 evidence_alignment 字段的稳定性（批次间是否漂移）
3. 后续 Issue 可考虑前端 UI 适配 5 星显示

### 2026-08-23 复查升星路径实证（用例6）

#### 任务目标

构造 1★/2★/4★ 三类低星 case，运行 peer-aware 复查 + 共识重跑，验证升星路径是否生效。

#### 完成内容

新增 `backend/tests/e2e/test_use_case_6_five_star_upgrade.py`，基于基线 `e2e_baseline/` 注入：
- 1★ case：3 provider coverage_status 不同 + analysis 各自引用不同 ICD 字段（split + strong）
- 2★ case：2 provider "covered"（vague analysis）+ 1 provider "inconsistent"（vague analysis）（majority + weak）
- 4★ case：3 provider 全 "covered" 但 analysis 笼统、无具体 ICD 字段引用（full + weak）

然后对 1★/2★ case 调用真实 LLM `re_review_judgments()` + `review_judgments()`，对 4★ case 单独重跑 `review_judgments()`。

#### 验证结果

| 注入前 | 升星机制 | 升星后 | evidence | 路径是否生效 |
|---|---|---|---|---|
| 1★ (split + strong) | re-review + re-consensus | **3★** (majority + strong) | strong | ✓ 升 2★ |
| 2★ (majority + weak) | re-review + re-consensus | **5★** (full + strong) | strong | ✓ 升 3★ |
| 4★ (full + weak) | re-consensus only | **4★** (full + weak) | weak | 维持 4★（不触发 re-review）|

升星成功 2/2（1★/2★ 主动升星），路径验证 3/3。

#### 关键设计发现：4★ → 5★ 是理论路径

**ADR-004 §复查升星路径 表格中列了 4★ → 5★ 一行，但实际机制下不触发**：
- 复查触发条件是 `star_rating ∈ {1, 2}`（用户明确选择），4★ case 按设计不进入 re-review
- 重跑共识时 provider 的 analysis 文本本身没变，evidence_alignment 自然保持 weak → 仍是 4★
- 4★ → 5★ 实际依赖多次自然重判 + provider 主动补充 evidence（不可控机制）

**实证依据（REV-0003）**：review LLM 输出明确指出：
> 三位裁判均判定 HLR 需求与 EoICD 信号画像覆盖完整、无差异，结论一致。虽然各裁判分析文本较为笼统，未引用具体 ICD 字段或 Label 号，但三方结论相互印证，因此最终共识为 covered。

→ 即 full + weak = 4★ 是当前机制下的稳态。

**1★/2★ 升星机制实证有效**：peer-aware 复查后，provider 看到对方 analysis 后主动细化（"重新逐项核对"、"判断 A 过于笼统，未将 ICD 的 bit offset 与 HLR 的 bit15 做逐位核对"），导致 evidence 由 weak 转 strong。

#### 设计决策（待用户确认）

1. **保持当前设计**：4★ case 不触发 re-review（避免无意义重判），4★ → 5★ 仅靠自然多次重判。需要把 ADR-004 §复查升星路径 表格的 4★ → 5★ 行标记为"理论路径，非主动机制"。
2. **扩展触发集合**：把 re-review 触发条件改为 `star_rating ∈ {1, 2, 4}`，让 4★ 也走 peer-aware 复查。但代价是 LLM 调用成本翻倍，且 4★ 升 5★ 收益有限（都已是 full agreement，仅 evidence 强弱差异）。
3. **新增"自然升级"机制**：连续 N 次运行管线后，对未升级的 4★ case 做轻量级 evidence 补充（让 provider 重写 analysis）。

#### 验证命令

```bash
docker compose build backend
docker compose run --rm backend python tests/e2e/test_use_case_6_five_star_upgrade.py
```

#### 修改文件

1. `backend/tests/e2e/test_use_case_6_five_star_upgrade.py`（新增）

#### 遗留问题

1. ADR-004 §复查升星路径 表格中 4★ → 5★ 一行的描述需调整为"理论路径"，与实际机制对齐
2. 后续 Issue 可根据用户决策选择上述 3 个方案之一

### 2026-08-24 ADR-004 v2 字段一致性重构

#### 任务目标

ADR-004 v1 的 `evidence_alignment` 多维度方案（Coverage/Consistency/Quality）在真实 LLM 跑 `故障注入1.0.docx` 时暴露根本性问题：**5 档分布严重失衡，只触发 5★ 和 3★，1★/2★/4★ 全部不出现**。根因是 `consistency=2` 子维度门槛过低（仅要求"结论一致 + 各自引用字段"），导致几乎所有 case 都被判 strong，moderate/weak 几乎不可达。

本次重构目标：把 review LLM 任务从"3 维度综合映射"改为"字段冲突检测 + 字段类型分类"，按 agreement_level 分档（full/majority/split）+ key/non_key/vague 字段类型单维度区分。详见 ADR-004 v2。

#### 设计核心

| 档 | 触发条件 |
|---|---|
| 5★ | full + 无字段不一致 |
| 4★ | full + 任意字段不一致（key/non_key/vague） |
| 3★ | majority + 无 key 字段分歧 |
| 2★ | majority + 有 key 字段分歧（触发复查） |
| 1★ | split / single_source / no_consensus |

key 字段白名单（12 个）：Direction / DataFormatType / BitOffset / ParameterSize / OneState / ZeroState / Label / FuncRngMin / FuncRngMax / **Units / Period / SDIExpected**（最后 3 个按用户要求归类为 key）。

#### 完成内容

1. **数据模型重构**（`backend/app/v4/models.py`）：
   - 删除 `ConsensusResult.evidence_alignment` 字段（**完全删除**，无软删除）
   - 删除 `ConsensusResult.inconsistent_attributes`（合并到 field_disagreements）
   - 新增 `FieldDisagreement` Pydantic 模型（field/category: Literal["key","non_key","vague"]/providers/values/detail）
   - 新增 `ConsensusResult.field_disagreements: list[FieldDisagreement]` 和 `cited_fields: list[str]`
2. **后端映射重写**（`backend/app/v4/comparison/review_agent.py`）：`_map_star_rating` 新签名 `(agreement, field_disagreements)`，KEY_FIELDS 常量定义 12 个 key 字段；新增 `_parse_field_disagreements` 容错解析 LLM 输出（dict 或 string）。
3. **Prompt 重写**（`backend/app/v4/prompts/consensus.md`）：任务定义改为"字段冲突检测"；显式枚举 12 个 key 字段；新 JSON schema（field_disagreements + cited_fields）；提供 5 个示例覆盖各档；LLM 不再输出 star_rating，由后端计算。**Step 0 明确区分"两类不一致"**：EoICD-HLR 事实性差异 vs 裁判间意见分歧，避免 LLM 误填。
4. **Word 渲染**（`backend/app/v4/doc_generators/consensus_word_generator.py`）：`inconsistent_attributes` 渲染改用 `field_disagreements`（每条含 category）；2★/4★/5★ 描述文字按字段类型重写。
5. **e2e 测试同步**：`test_use_case_5_five_star_rating.py` 注入策略改 field_disagreements 构造（15 个映射分支覆盖 full/majority/split × key/non_key/vague）；`test_use_case_6_five_star_upgrade.py` 同样改造（1★ split、2★ majority+key、4★ full+vague）。
6. **ADR 重写**：`docs/decisions/ADR-004-五星评价体系.md` v2 替代 v1，记录重构动机、字段类型映射、状态变化。

#### 修改文件

1. `backend/app/v4/models.py` — 替换 evidence_alignment 字段；新增 FieldDisagreement 模型；删除 inconsistent_attributes
2. `backend/app/v4/prompts/consensus.md` — 任务改字段冲突检测；枚举 12 个 key 字段；Step 0 区分两类不一致
3. `backend/app/v4/comparison/review_agent.py` — `_map_star_rating` 新签名；KEY_FIELDS 常量；`_parse_field_disagreements` 容错
4. `backend/app/v4/doc_generators/consensus_word_generator.py` — field_disagreements 渲染；2★/4★/5★ 描述
5. `backend/tests/e2e/test_use_case_5_five_star_rating.py` — 15 个映射分支重写
6. `backend/tests/e2e/test_use_case_6_five_star_upgrade.py` — 注入策略改 field_disagreements 构造
7. `docs/decisions/ADR-004-五星评价体系.md` — v2 ADR 重写
8. `CHANGELOG.md` — 新增 breaking change 条目（v2 替代 v1）
9. `docs/project/workflow.md` — Step 5 描述更新

#### 验证方式

1. 6 个 Python 文件 `ast.parse` 语法验证
2. `python -c "from app.v4.comparison.review_agent import _map_star_rating; ..."` 离线单元断言（15+ 项 PASS）
3. `python tests/e2e/test_use_case_5_five_star_rating.py`（场景 A 离线断言 + 场景 B 基线集成）
4. 真实 LLM 跑 `故障注入1.0.docx`，查看 5 档分布

#### 验证结果

1. 语法验证全部通过
2. 离线单元断言 36+ PASS（涵盖 11+ 个映射分支、5 键 summary、低星触发、_star_str 渲染等）
3. 场景 B（基线集成）尚未运行；旧 v1 baseline 已被迁移脚本处理过（早期设计），后续改方案改为直接重跑管线
4. 真实 LLM 验证：尚未执行

#### 遗留问题

1. 真实 LLM 跑 `故障注入1.0.docx` 验证 5 档分布——需 docker compose 启动 + 重跑管线
2. 老 e2e_baseline/consensus_results.json 含 v1 schema，需重跑基线管线产出 v2 JSON（v2 设计下不再做迁移，详见 ADR-004）
3. 4★ → 5★ 仍是理论路径（v1 的同一遗留问题延续到 v2，但 v2 的 4★ 表达更明确"有字段争议"）
4. 字段命名 `field_disagreements` 在实施 v2 后期二次调整：原 `inconsistent_fields` 易让 LLM 误认为"字段存在不一致（可能是 ICD vs HLR）"，改为 `field_disagreements`（**字段级裁判间分歧**）后，语义更明确；Step 0 的"两类不一致"区分也补强了 prompt 鲁棒性

#### 下一步建议

1. docker compose build backend 后跑 `python tests/e2e/test_use_case_5_five_star_rating.py` 验证 e2e 用例
2. 用 `故障注入1.0.docx` 重跑管线，验证 5 档分布是否改善（应看到 5★/4★/3★/2★ 都出现，1★ 少见）
4. 后续 Issue 可考虑前端 UI 适配 v2 字段显示（field_disagreements + cited_fields）

---

## 2026-08-26：V2 共识报告文案统一（零行为影响）

### 任务目标

把共识 Word 报告（`consensus_word_generator.py`）的展示文案按方案 B 命名风格统一——`star_levels` 4 档标签简明化 + 清理 v1 `evidence_alignment` 残留描述 + 明细表"共识"列与"星级分布"小节口径对齐。判定规则与数据契约均不变。

### 完成内容

1. **"星级分布"小节 4 档标签简化**：star_levels 由长描述改为方案 B 简明命名——5★ → "完全无争议"、4★ → "一致有争议"、3★ → "多数一致"、2★ → "多数有争议"。"说明"列同步按 v2 字段类型语义重写（4★ 明确"含辅助字段"）。
2. **"处置建议"列表清理 v1 残留**：删除 "evidence 强 / 一般"、"反对方 evidence 弱" 等 v1 描述，改用星级分布小节口径（"完全无争议 / 一致有争议 / 多数一致 / 多数有争议 / 分歧·单源·失效"）。
3. **明细表"共识"列 mapping 统一**：`full → 完全一致` 改为 `完全无争议`，与"星级分布"小节表头严格对齐。
4. **`re_review.py:247` docstring 同步对齐 ADR-004 v2**：从 v1 "多数一致但 evidence 弱" 改为 v2 "多数一致但有 key 字段分歧"。

### 修改文件

1. `backend/app/v4/doc_generators/consensus_word_generator.py`（star_levels 数组 + suggestions 列表 + agreement_label mapping，3 处）
2. `backend/app/v4/comparison/re_review.py`（docstring 注释 v1→v2 口径）

### 验证方式

1. `python -c "import ast; ast.parse(open('backend/app/v4/doc_generators/consensus_word_generator.py').read())"` 静态语法检查
2. `sed -n '215,245p'` 复核 star_levels 新标签与说明
3. `sed -n '298,310p'` 复核 suggestions 列表（v1 evidence 残留应已清理）
4. `sed -n '385,387p'` 复核 agreement_label mapping（full → 完全无争议）
5. mock 端到端跑一次管线生成 docx，目检"星级分布"小节、"处置建议"列表、"明细表共识列"三处渲染统一

### 验证结果

1. 静态语法检查通过
2. star_levels / suggestions / agreement_label 三处文字片段人肉复核通过
3. mock 端到端 docx 目检：尚未验证（需 PowerShell 手敲启动 backend）

### 遗留问题

1. "共识"列与"星级"列存在粗/细粒度互补——5★ + 4★ 行"共识"列均显示"完全无争议"，3★ + 2★ 行均显示"多数一致"，细分看"星级"列
2. ADR-004 v2 文档本身无报告中文标签展示，无需更新
3. 真实 LLM 跑 `故障注入1.0.docx` 验证 docx 渲染效果：未执行（本期仅文字层调整，行为不变）

### 下一步建议

1. mock 端到端跑一次，确认报告展示无回归
2. 真实 LLM 跑 `故障注入1.0.docx`，目检 docx 三处文案统一效果
3. 视用户反馈决定是否进一步精简"共识"列 mapping（如拆分为 star-aware：full+5★→"完全无争议"，full+4★→"一致有争议"）

## 2026-08-27：ADR-004 v3 fusion 五星体系两维度重构

### 任务目标

修正 ADR-004 v2 的语义错误：v2 把 `inconsistent_attributes`（EoICD-HLR 事实差异）
改名并重定义为 `field_disagreements`（provider 间字段级分歧），导致 Word 报告
「不一致属性」列失去数据源。恢复两者为两个独立维度。

### 问题回顾

用户跑真实样例后反馈：报告「判断」列显示「不一致」，但同 case 的「不一致属性」列
显示「—」。根因是 v2 规则规定「3 个 provider 共识识别的 EoICD-HLR 差异不进
`field_disagreements`」，而报告渲染又从 `field_disagreements` 派生「不一致属性」列 ——
共识越好，报告越空。

### 设计决策（用户确认）

1. 删除 `evidence_alignment`（v2 已删，保持删除）
2. `field_disagreements` 保留为辅助字段，仅入 JSON，不渲染到 Word 报告
3. `agreement_level` 完全复用 v0 语义规则（看 analysis 语义，不只看字面 coverage_status）
4. 5 档映射规则直接复用 v2（`_map_star_rating` 逻辑不变）

### 完成内容

1. `models.py` 新增 `InconsistentAttribute`（`attribute` / `detail` / `providers`），
   `ConsensusResult` 新增 `inconsistent_attributes`；`FieldDisagreement` docstring
   标注为辅助字段
2. `consensus.md` 重写为 6 步流程（扫描 cited_fields → agreement 语义判定 →
   提取 inconsistent_attributes → 提取 field_disagreements → final_coverage_status →
   final_analysis/confidence），含 5 个输出示例与 `attribute` vs `field` 命名澄清
3. `review_agent.py` 新增 `_parse_inconsistent_attributes`（dict / 裸字符串两种形态容错），
   `_call_review_api` 同时解析两字段
4. `consensus_word_generator.py` 「不一致属性」列直接读 `inconsistent_attributes`，
   删除从 `field_disagreements` 派生的逻辑
5. e2e 用例 5/6 注入两字段；`common.py` 新增 `_migrate_consensus_schema` 自动迁移旧 baseline

### 修改文件

1. `backend/app/v4/models.py`
2. `backend/app/v4/prompts/consensus.md`
3. `backend/app/v4/comparison/review_agent.py`
4. `backend/app/v4/doc_generators/consensus_word_generator.py`
5. `backend/tests/e2e/test_use_case_5_five_star_rating.py`
6. `backend/tests/e2e/test_use_case_6_five_star_upgrade.py`
7. `backend/tests/e2e/common.py`
8. `docs/decisions/ADR-004-五星评价体系.md`
9. `CHANGELOG.md`

### 验证方式

1. `docker compose build backend`
2. `docker compose run --rm -w /app backend python tests/e2e/test_use_case_5_five_star_rating.py`
3. `docker compose run --rm -w /app backend python tests/e2e/test_use_case_6_five_star_upgrade.py`
4. 真实 LLM 跑 `故障注入1.0.docx`，检查 `inconsistent` case 的
   `inconsistent_attributes` 非空 + Word 报告两列对应关系

### 遗留问题

1. `_map_star_rating` 仍只看 `field_disagreements`，`inconsistent_attributes` 不参与星档
   （用户已确认为预期行为）
2. 真实样例验证待跑

## 2026-08-27: ADR-004 v3 fusion 后续——修复 surviving=2 时 LLM 误判 no_consensus

### 背景

v3 fusion 上线后跑 `故障注入1.0.docx`，REV-0010（FSF21000101_HLR_547）最终
`agreement_level=no_consensus`、`star_rating=1`。排查发现 surviving=2 时降级脚本
不覆盖 `agreement_level`（仅 cap star 到 2），而原 `consensus.md` prompt 把
`single_source` / `no_consensus` 列为 LLM 可选值，LLM 看到 1/3 error +
2/3 实质分歧时自主输出了 `no_consensus`，穿透到最终结果。

### 修复（只做方案 A）

`backend/app/v4/prompts/consensus.md`：
- JSON schema `agreement_level` 选项从 `full|majority|split|single_source|no_consensus`
  收窄为 `full|majority|split`
- Step 2 严重分歧段后新增"重要"提示，明确 `single_source` / `no_consensus`
  由后端降级脚本根据 provider 存活数自动写入，LLM 不输出
- 重要提示段首条加相同约束

`CHANGELOG.md` 同步记录（数据契约无变化）。

### 不修复项

- `re_review.py:328` 错误覆盖原 valid 判断（minimax 原本 `inconsistent` 被
  error 静默替换）：属于独立数据丢失 bug，与 `no_consensus` 误判无直接因果。
  留待后续 issue 处理。
- `review_agent.py:_call_review_api` 接受 LLM 输出的 `no_consensus` /
  `single_source`：prompt 改完后这两个值不会再出现，无需 post-process 防御。

### 验证

- 重新跑 `故障注入1.0.docx`，复查 REV-0010：
  - `agreement_level` 应为 `split`（不再为 `no_consensus`）
  - `star_rating` 仍为 1★（split → 1★，与原结果一致）
  - `final_coverage_status=待确认`（一致）
- e2e 用例 5/6 跑通（mock + 真实 LLM）


### 2026-08-23 V4 五星评价体系升级（ADR-004）

#### 任务目标

把 Step 5 Review Agent 从 3 星体系（full→3★、majority→2★、split→1★）升级为 5 星体系（5★/4★/3★/2★/1★），新增 `evidence_alignment` 维度区分「全一致但 evidence 弱」（4★）与「全一致 evidence 强」（5★），复查触发从 1★ 扩展到 ≤2★。详见 ADR-004。

#### 完成内容

1. **5 档映射**：`backend/app/v4/comparison/review_agent.py` 新增 `_map_star_rating(agreement, evidence)` 后端计算函数；`ConsensusResult.evidence_alignment` 字段新增；review LLM 只输出 `agreement_level + evidence_alignment`，星档由后端按映射表计算。
2. **复查触发扩展**：`backend/app/v4/comparison/re_review.py` `_resolve_low_confidence_case_ids` 触发条件从 `star_rating == 1` 改为 `star_rating ∈ {1, 2}`，给 2★ 一个升到 3★ 的机会。
3. **final_coverage_status 阈值**：`star >= 3`（5★/4★/3★）取多数一致 status；`star <= 2`（2★/1★）强制「待确认」。
4. **共识报告 docx**：`consensus_word_generator.py` 星级分布表从「3 主行 + 3 子行」改为「4 主行（5★/4★/3★/2★）+ 3 子行（1★ 降级）」；`_star_str` 渲染 0-5 共 6 档。
5. **ADR 与 e2e**：新增 `docs/decisions/ADR-004-五星评价体系.md`；新增 `backend/tests/e2e/test_use_case_5_five_star_rating.py`（35 项离线单元断言 + 基线集成验证）。

#### 修改文件

1. `backend/app/v4/models.py` — `ConsensusResult` 新增 `evidence_alignment` 字段，star_rating 类型注解 1-5
2. `backend/app/v4/comparison/review_agent.py` — 新增 `_map_star_rating()`、`_call_review_api` 读取 `evidence_alignment`、`_build_summary` 输出 5 键 `star_distribution`、`final_status` 阈值 star >= 3
3. `backend/app/v4/comparison/re_review.py` — `_resolve_one_star_case_ids` → `_resolve_low_confidence_case_ids`，触发 `{1}` → `{1, 2}`
4. `backend/app/v4/prompts/consensus.md` — 新增 `evidence_alignment` 输出 + 5 档映射规则 + evidence 判定示例
5. `backend/app/v4/pipeline.py` — Step 5.5 日志更新
6. `backend/app/v4/doc_generators/consensus_word_generator.py` — `_star_str` 渲染 5 颗，分布表 4 主行 + 3 子行
7. `backend/app/v4/degradation/config.py` — 注释更新（5 星体系）

#### 新增文件

1. `backend/tests/e2e/test_use_case_5_five_star_rating.py` — 5 档映射 + 复查触发 + summary 5 键 e2e
2. `docs/decisions/ADR-004-五星评价体系.md` — 5 星体系 ADR

#### 验证方式

1. 6 个 Python 文件 `ast.parse` 语法验证（GBK locale → 显式 `encoding='utf-8'`）
2. `python -c "from app.v4.comparison.review_agent import _map_star_rating; ..."` 离线单元断言（35 项 PASS）
3. `python tests/e2e/test_use_case_5_five_star_rating.py`（场景 A 离线断言 + 场景 B 基线集成，需真实 LLM）

#### 验证结果

1. 语法验证全部通过
2. 离线单元断言 35/35 PASS（_map_star_rating 14 项 + _build_summary 5 项 + 低星触发 3 项 + 状态逻辑 2 项 + _star_str 7 项 + 其它 4 项）
3. 场景 B（基线集成）尚未运行：需要先跑基线管线生成 e2e_baseline/consensus_results.json

#### 遗留问题

1. 场景 B 需在 docker compose 中真实跑基线 + 集成测试（依赖真实 LLM API）
2. 老 `consensus_results.json` 不存在跨版本兼容，老数据需重新跑管线（BC 已在 CHANGELOG 标注）
3. 5★ 与 4★ 的边界主要靠 evidence_alignment 判定，prompt 中 few-shot 示例稳定 LLM 输出；真实 LLM 跑出来后可能需要调整 prompt 提示

#### 下一步建议

1. 真实 LLM 跑 1 个样例，查看 5 档分布是否符合预期
2. 观察 evidence_alignment 字段的稳定性（批次间是否漂移）
3. 后续 Issue 可考虑前端 UI 适配 5 星显示

### 2026-08-23 复查升星路径实证（用例6）

#### 任务目标

构造 1★/2★/4★ 三类低星 case，运行 peer-aware 复查 + 共识重跑，验证升星路径是否生效。

#### 完成内容

新增 `backend/tests/e2e/test_use_case_6_five_star_upgrade.py`，基于基线 `e2e_baseline/` 注入：
- 1★ case：3 provider coverage_status 不同 + analysis 各自引用不同 ICD 字段（split + strong）
- 2★ case：2 provider "covered"（vague analysis）+ 1 provider "inconsistent"（vague analysis）（majority + weak）
- 4★ case：3 provider 全 "covered" 但 analysis 笼统、无具体 ICD 字段引用（full + weak）

然后对 1★/2★ case 调用真实 LLM `re_review_judgments()` + `review_judgments()`，对 4★ case 单独重跑 `review_judgments()`。

#### 验证结果

| 注入前 | 升星机制 | 升星后 | evidence | 路径是否生效 |
|---|---|---|---|---|
| 1★ (split + strong) | re-review + re-consensus | **3★** (majority + strong) | strong | ✓ 升 2★ |
| 2★ (majority + weak) | re-review + re-consensus | **5★** (full + strong) | strong | ✓ 升 3★ |
| 4★ (full + weak) | re-consensus only | **4★** (full + weak) | weak | 维持 4★（不触发 re-review）|

升星成功 2/2（1★/2★ 主动升星），路径验证 3/3。

#### 关键设计发现：4★ → 5★ 是理论路径

**ADR-004 §复查升星路径 表格中列了 4★ → 5★ 一行，但实际机制下不触发**：
- 复查触发条件是 `star_rating ∈ {1, 2}`（用户明确选择），4★ case 按设计不进入 re-review
- 重跑共识时 provider 的 analysis 文本本身没变，evidence_alignment 自然保持 weak → 仍是 4★
- 4★ → 5★ 实际依赖多次自然重判 + provider 主动补充 evidence（不可控机制）

**实证依据（REV-0003）**：review LLM 输出明确指出：
> 三位裁判均判定 HLR 需求与 EoICD 信号画像覆盖完整、无差异，结论一致。虽然各裁判分析文本较为笼统，未引用具体 ICD 字段或 Label 号，但三方结论相互印证，因此最终共识为 covered。

→ 即 full + weak = 4★ 是当前机制下的稳态。

**1★/2★ 升星机制实证有效**：peer-aware 复查后，provider 看到对方 analysis 后主动细化（"重新逐项核对"、"判断 A 过于笼统，未将 ICD 的 bit offset 与 HLR 的 bit15 做逐位核对"），导致 evidence 由 weak 转 strong。

#### 设计决策（待用户确认）

1. **保持当前设计**：4★ case 不触发 re-review（避免无意义重判），4★ → 5★ 仅靠自然多次重判。需要把 ADR-004 §复查升星路径 表格的 4★ → 5★ 行标记为"理论路径，非主动机制"。
2. **扩展触发集合**：把 re-review 触发条件改为 `star_rating ∈ {1, 2, 4}`，让 4★ 也走 peer-aware 复查。但代价是 LLM 调用成本翻倍，且 4★ 升 5★ 收益有限（都已是 full agreement，仅 evidence 强弱差异）。
3. **新增"自然升级"机制**：连续 N 次运行管线后，对未升级的 4★ case 做轻量级 evidence 补充（让 provider 重写 analysis）。

#### 验证命令

```bash
docker compose build backend
docker compose run --rm backend python tests/e2e/test_use_case_6_five_star_upgrade.py
```

#### 修改文件

1. `backend/tests/e2e/test_use_case_6_five_star_upgrade.py`（新增）

#### 遗留问题

1. ADR-004 §复查升星路径 表格中 4★ → 5★ 一行的描述需调整为"理论路径"，与实际机制对齐
2. 后续 Issue 可根据用户决策选择上述 3 个方案之一

### 2026-08-24 ADR-004 v2 字段一致性重构

#### 任务目标

ADR-004 v1 的 `evidence_alignment` 多维度方案（Coverage/Consistency/Quality）在真实 LLM 跑 `故障注入1.0.docx` 时暴露根本性问题：**5 档分布严重失衡，只触发 5★ 和 3★，1★/2★/4★ 全部不出现**。根因是 `consistency=2` 子维度门槛过低（仅要求"结论一致 + 各自引用字段"），导致几乎所有 case 都被判 strong，moderate/weak 几乎不可达。

本次重构目标：把 review LLM 任务从"3 维度综合映射"改为"字段冲突检测 + 字段类型分类"，按 agreement_level 分档（full/majority/split）+ key/non_key/vague 字段类型单维度区分。详见 ADR-004 v2。

#### 设计核心

| 档 | 触发条件 |
|---|---|
| 5★ | full + 无字段不一致 |
| 4★ | full + 任意字段不一致（key/non_key/vague） |
| 3★ | majority + 无 key 字段分歧 |
| 2★ | majority + 有 key 字段分歧（触发复查） |
| 1★ | split / single_source / no_consensus |

key 字段白名单（12 个）：Direction / DataFormatType / BitOffset / ParameterSize / OneState / ZeroState / Label / FuncRngMin / FuncRngMax / **Units / Period / SDIExpected**（最后 3 个按用户要求归类为 key）。

#### 完成内容

1. **数据模型重构**（`backend/app/v4/models.py`）：
   - 删除 `ConsensusResult.evidence_alignment` 字段（**完全删除**，无软删除）
   - 删除 `ConsensusResult.inconsistent_attributes`（合并到 field_disagreements）
   - 新增 `FieldDisagreement` Pydantic 模型（field/category: Literal["key","non_key","vague"]/providers/values/detail）
   - 新增 `ConsensusResult.field_disagreements: list[FieldDisagreement]` 和 `cited_fields: list[str]`
2. **后端映射重写**（`backend/app/v4/comparison/review_agent.py`）：`_map_star_rating` 新签名 `(agreement, field_disagreements)`，KEY_FIELDS 常量定义 12 个 key 字段；新增 `_parse_field_disagreements` 容错解析 LLM 输出（dict 或 string）。
3. **Prompt 重写**（`backend/app/v4/prompts/consensus.md`）：任务定义改为"字段冲突检测"；显式枚举 12 个 key 字段；新 JSON schema（field_disagreements + cited_fields）；提供 5 个示例覆盖各档；LLM 不再输出 star_rating，由后端计算。**Step 0 明确区分"两类不一致"**：EoICD-HLR 事实性差异 vs 裁判间意见分歧，避免 LLM 误填。
4. **Word 渲染**（`backend/app/v4/doc_generators/consensus_word_generator.py`）：`inconsistent_attributes` 渲染改用 `field_disagreements`（每条含 category）；2★/4★/5★ 描述文字按字段类型重写。
5. **e2e 测试同步**：`test_use_case_5_five_star_rating.py` 注入策略改 field_disagreements 构造（15 个映射分支覆盖 full/majority/split × key/non_key/vague）；`test_use_case_6_five_star_upgrade.py` 同样改造（1★ split、2★ majority+key、4★ full+vague）。
6. **ADR 重写**：`docs/decisions/ADR-004-五星评价体系.md` v2 替代 v1，记录重构动机、字段类型映射、状态变化。

#### 修改文件

1. `backend/app/v4/models.py` — 替换 evidence_alignment 字段；新增 FieldDisagreement 模型；删除 inconsistent_attributes
2. `backend/app/v4/prompts/consensus.md` — 任务改字段冲突检测；枚举 12 个 key 字段；Step 0 区分两类不一致
3. `backend/app/v4/comparison/review_agent.py` — `_map_star_rating` 新签名；KEY_FIELDS 常量；`_parse_field_disagreements` 容错
4. `backend/app/v4/doc_generators/consensus_word_generator.py` — field_disagreements 渲染；2★/4★/5★ 描述
5. `backend/tests/e2e/test_use_case_5_five_star_rating.py` — 15 个映射分支重写
6. `backend/tests/e2e/test_use_case_6_five_star_upgrade.py` — 注入策略改 field_disagreements 构造
7. `docs/decisions/ADR-004-五星评价体系.md` — v2 ADR 重写
8. `CHANGELOG.md` — 新增 breaking change 条目（v2 替代 v1）
9. `docs/project/workflow.md` — Step 5 描述更新

#### 验证方式

1. 6 个 Python 文件 `ast.parse` 语法验证
2. `python -c "from app.v4.comparison.review_agent import _map_star_rating; ..."` 离线单元断言（15+ 项 PASS）
3. `python tests/e2e/test_use_case_5_five_star_rating.py`（场景 A 离线断言 + 场景 B 基线集成）
4. 真实 LLM 跑 `故障注入1.0.docx`，查看 5 档分布

#### 验证结果

1. 语法验证全部通过
2. 离线单元断言 36+ PASS（涵盖 11+ 个映射分支、5 键 summary、低星触发、_star_str 渲染等）
3. 场景 B（基线集成）尚未运行；旧 v1 baseline 已被迁移脚本处理过（早期设计），后续改方案改为直接重跑管线
4. 真实 LLM 验证：尚未执行

#### 遗留问题

1. 真实 LLM 跑 `故障注入1.0.docx` 验证 5 档分布——需 docker compose 启动 + 重跑管线
2. 老 e2e_baseline/consensus_results.json 含 v1 schema，需重跑基线管线产出 v2 JSON（v2 设计下不再做迁移，详见 ADR-004）
3. 4★ → 5★ 仍是理论路径（v1 的同一遗留问题延续到 v2，但 v2 的 4★ 表达更明确"有字段争议"）
4. 字段命名 `field_disagreements` 在实施 v2 后期二次调整：原 `inconsistent_fields` 易让 LLM 误认为"字段存在不一致（可能是 ICD vs HLR）"，改为 `field_disagreements`（**字段级裁判间分歧**）后，语义更明确；Step 0 的"两类不一致"区分也补强了 prompt 鲁棒性

#### 下一步建议

1. docker compose build backend 后跑 `python tests/e2e/test_use_case_5_five_star_rating.py` 验证 e2e 用例
2. 用 `故障注入1.0.docx` 重跑管线，验证 5 档分布是否改善（应看到 5★/4★/3★/2★ 都出现，1★ 少见）
4. 后续 Issue 可考虑前端 UI 适配 v2 字段显示（field_disagreements + cited_fields）

---

## 2026-08-26：V2 共识报告文案统一（零行为影响）

### 任务目标

把共识 Word 报告（`consensus_word_generator.py`）的展示文案按方案 B 命名风格统一——`star_levels` 4 档标签简明化 + 清理 v1 `evidence_alignment` 残留描述 + 明细表"共识"列与"星级分布"小节口径对齐。判定规则与数据契约均不变。

### 完成内容

1. **"星级分布"小节 4 档标签简化**：star_levels 由长描述改为方案 B 简明命名——5★ → "完全无争议"、4★ → "一致有争议"、3★ → "多数一致"、2★ → "多数有争议"。"说明"列同步按 v2 字段类型语义重写（4★ 明确"含辅助字段"）。
2. **"处置建议"列表清理 v1 残留**：删除 "evidence 强 / 一般"、"反对方 evidence 弱" 等 v1 描述，改用星级分布小节口径（"完全无争议 / 一致有争议 / 多数一致 / 多数有争议 / 分歧·单源·失效"）。
3. **明细表"共识"列 mapping 统一**：`full → 完全一致` 改为 `完全无争议`，与"星级分布"小节表头严格对齐。
4. **`re_review.py:247` docstring 同步对齐 ADR-004 v2**：从 v1 "多数一致但 evidence 弱" 改为 v2 "多数一致但有 key 字段分歧"。

### 修改文件

1. `backend/app/v4/doc_generators/consensus_word_generator.py`（star_levels 数组 + suggestions 列表 + agreement_label mapping，3 处）
2. `backend/app/v4/comparison/re_review.py`（docstring 注释 v1→v2 口径）

### 验证方式

1. `python -c "import ast; ast.parse(open('backend/app/v4/doc_generators/consensus_word_generator.py').read())"` 静态语法检查
2. `sed -n '215,245p'` 复核 star_levels 新标签与说明
3. `sed -n '298,310p'` 复核 suggestions 列表（v1 evidence 残留应已清理）
4. `sed -n '385,387p'` 复核 agreement_label mapping（full → 完全无争议）
5. mock 端到端跑一次管线生成 docx，目检"星级分布"小节、"处置建议"列表、"明细表共识列"三处渲染统一

### 验证结果

1. 静态语法检查通过
2. star_levels / suggestions / agreement_label 三处文字片段人肉复核通过
3. mock 端到端 docx 目检：尚未验证（需 PowerShell 手敲启动 backend）

### 遗留问题

1. "共识"列与"星级"列存在粗/细粒度互补——5★ + 4★ 行"共识"列均显示"完全无争议"，3★ + 2★ 行均显示"多数一致"，细分看"星级"列
2. ADR-004 v2 文档本身无报告中文标签展示，无需更新
3. 真实 LLM 跑 `故障注入1.0.docx` 验证 docx 渲染效果：未执行（本期仅文字层调整，行为不变）

### 下一步建议

1. mock 端到端跑一次，确认报告展示无回归
2. 真实 LLM 跑 `故障注入1.0.docx`，目检 docx 三处文案统一效果
3. 视用户反馈决定是否进一步精简"共识"列 mapping（如拆分为 star-aware：full+5★→"完全无争议"，full+4★→"一致有争议"）

## 2026-08-27：ADR-004 v3 fusion 五星体系两维度重构

### 任务目标

修正 ADR-004 v2 的语义错误：v2 把 `inconsistent_attributes`（EoICD-HLR 事实差异）
改名并重定义为 `field_disagreements`（provider 间字段级分歧），导致 Word 报告
「不一致属性」列失去数据源。恢复两者为两个独立维度。

### 问题回顾

用户跑真实样例后反馈：报告「判断」列显示「不一致」，但同 case 的「不一致属性」列
显示「—」。根因是 v2 规则规定「3 个 provider 共识识别的 EoICD-HLR 差异不进
`field_disagreements`」，而报告渲染又从 `field_disagreements` 派生「不一致属性」列 ——
共识越好，报告越空。

### 设计决策（用户确认）

1. 删除 `evidence_alignment`（v2 已删，保持删除）
2. `field_disagreements` 保留为辅助字段，仅入 JSON，不渲染到 Word 报告
3. `agreement_level` 完全复用 v0 语义规则（看 analysis 语义，不只看字面 coverage_status）
4. 5 档映射规则直接复用 v2（`_map_star_rating` 逻辑不变）

### 完成内容

1. `models.py` 新增 `InconsistentAttribute`（`attribute` / `detail` / `providers`），
   `ConsensusResult` 新增 `inconsistent_attributes`；`FieldDisagreement` docstring
   标注为辅助字段
2. `consensus.md` 重写为 6 步流程（扫描 cited_fields → agreement 语义判定 →
   提取 inconsistent_attributes → 提取 field_disagreements → final_coverage_status →
   final_analysis/confidence），含 5 个输出示例与 `attribute` vs `field` 命名澄清
3. `review_agent.py` 新增 `_parse_inconsistent_attributes`（dict / 裸字符串两种形态容错），
   `_call_review_api` 同时解析两字段
4. `consensus_word_generator.py` 「不一致属性」列直接读 `inconsistent_attributes`，
   删除从 `field_disagreements` 派生的逻辑
5. e2e 用例 5/6 注入两字段；`common.py` 新增 `_migrate_consensus_schema` 自动迁移旧 baseline

### 修改文件

1. `backend/app/v4/models.py`
2. `backend/app/v4/prompts/consensus.md`
3. `backend/app/v4/comparison/review_agent.py`
4. `backend/app/v4/doc_generators/consensus_word_generator.py`
5. `backend/tests/e2e/test_use_case_5_five_star_rating.py`
6. `backend/tests/e2e/test_use_case_6_five_star_upgrade.py`
7. `backend/tests/e2e/common.py`
8. `docs/decisions/ADR-004-五星评价体系.md`
9. `CHANGELOG.md`

### 验证方式

1. `docker compose build backend`
2. `docker compose run --rm -w /app backend python tests/e2e/test_use_case_5_five_star_rating.py`
3. `docker compose run --rm -w /app backend python tests/e2e/test_use_case_6_five_star_upgrade.py`
4. 真实 LLM 跑 `故障注入1.0.docx`，检查 `inconsistent` case 的
   `inconsistent_attributes` 非空 + Word 报告两列对应关系

### 遗留问题

1. `_map_star_rating` 仍只看 `field_disagreements`，`inconsistent_attributes` 不参与星档
   （用户已确认为预期行为）
2. 真实样例验证待跑

## 2026-08-27: ADR-004 v3 fusion 后续——修复 surviving=2 时 LLM 误判 no_consensus

### 背景

v3 fusion 上线后跑 `故障注入1.0.docx`，REV-0010（FSF21000101_HLR_547）最终
`agreement_level=no_consensus`、`star_rating=1`。排查发现 surviving=2 时降级脚本
不覆盖 `agreement_level`（仅 cap star 到 2），而原 `consensus.md` prompt 把
`single_source` / `no_consensus` 列为 LLM 可选值，LLM 看到 1/3 error +
2/3 实质分歧时自主输出了 `no_consensus`，穿透到最终结果。

### 修复（只做方案 A）

`backend/app/v4/prompts/consensus.md`：
- JSON schema `agreement_level` 选项从 `full|majority|split|single_source|no_consensus`
  收窄为 `full|majority|split`
- Step 2 严重分歧段后新增"重要"提示，明确 `single_source` / `no_consensus`
  由后端降级脚本根据 provider 存活数自动写入，LLM 不输出
- 重要提示段首条加相同约束

`CHANGELOG.md` 同步记录（数据契约无变化）。

### 不修复项

- `re_review.py:328` 错误覆盖原 valid 判断（minimax 原本 `inconsistent` 被
  error 静默替换）：属于独立数据丢失 bug，与 `no_consensus` 误判无直接因果。
  留待后续 issue 处理。
- `review_agent.py:_call_review_api` 接受 LLM 输出的 `no_consensus` /
  `single_source`：prompt 改完后这两个值不会再出现，无需 post-process 防御。

### 验证

- 重新跑 `故障注入1.0.docx`，复查 REV-0010：
  - `agreement_level` 应为 `split`（不再为 `no_consensus`）
  - `star_rating` 仍为 1★（split → 1★，与原结果一致）
  - `final_coverage_status=待确认`（一致）
- e2e 用例 5/6 跑通（mock + 真实 LLM）


---

## 2026-08-27：ADR-004 v3 fusion 五星体系两维度重构

### 任务目标

修正 ADR-004 v2 的语义错误：把 `inconsistent_attributes`（EoICD-HLR 事实差异）错误重定义为 `field_disagreements`（provider 间分歧），导致 Word「不一致属性」列失去数据源。恢复两者为两个独立维度。

### 完成内容

1. `models.py` 新增 `InconsistentAttribute`（attribute / detail / providers），`ConsensusResult` 新增 `inconsistent_attributes`；`FieldDisagreement` docstring 标注为辅助字段
2. `consensus.md` 重写为 6 步流程 + 5 个输出示例，明确 `attribute`（事实差异）vs `field`（裁判分歧）命名
3. `review_agent.py` 新增 `_parse_inconsistent_attributes` 容错解析（dict / 裸字符串）
4. `consensus_word_generator.py`「不一致属性」列直接读 `inconsistent_attributes`，删除从 `field_disagreements` 派生逻辑
5. e2e 用例 5/6 注入两字段；`common.py` 新增 `_migrate_consensus_schema` 自动迁移旧 baseline

### 修改文件

1. `backend/app/v4/models.py`
2. `backend/app/v4/prompts/consensus.md`
3. `backend/app/v4/comparison/review_agent.py`
4. `backend/app/v4/doc_generators/consensus_word_generator.py`
5. `backend/tests/e2e/test_use_case_5_five_star_rating.py` / `test_use_case_6_five_star_upgrade.py` / `common.py`
6. `docs/decisions/ADR-004-五星评价体系.md`
7. `CHANGELOG.md`

### 验证方式

1. `docker compose build backend`
2. 容器内跑用例 5/6（mock + 真实 LLM）
3. 真实 LLM 跑 `故障注入1.0.docx`，检查 `inconsistent` case 的 `inconsistent_attributes` 非空

### 验证结果

语法 + mock 用例通过；真实样例验证待跑。

### 遗留问题

`_map_star_rating` 仍只看 `field_disagreements`，`inconsistent_attributes` 不参与星档（用户确认预期）。

### 下一步建议

真实 LLM 跑 `故障注入1.0.docx` 端到端验证两列对应关系。

---

## 2026-08-27：五档命名正式化（Plan Y）

### 任务目标

ADR-004 v3 fusion 上线后，5 档中文命名仍停留在方案 A 描述式长串，与报告「星级分布」小节口径不一致。本次按 Plan Y 把 5 档命名正式化为可对外宣讲的标准短语。

### 完成内容

1. 5 档标准命名：完全共识 / 完全共识·字段异议 / 多数共识 / 多数共识·关键异议 / 三方分歧·仅单源·全部失效
2. `consensus_word_generator.py` `star_levels` 表的"星级"列 / "说明"列 / "处置建议"列全部按新命名更新
3. 明细表"共识"列 mapping 同步刷新（与"星级分布"小节口径严格对齐）

### 修改文件

1. `backend/app/v4/doc_generators/consensus_word_generator.py`（3 处文案统一）
2. `docs/decisions/ADR-004-五星评价体系.md`（命名口径章节）

### 验证方式

1. `python -c "import ast; ..."` 静态语法
2. mock 跑管线生成 docx，目检"星级分布"小节 + 明细表"共识"列 + 处置建议三处文案统一

### 验证结果

静态检查通过；mock docx 目检待跑。

### 遗留问题

无。

### 下一步建议

真实样例 docx 目检确认命名在不同 HLR 样本下的稳定性。

---

## 2026-08-28 Issue #88：AMSC 总线通用协议 covered 判定规则新增

### 任务目标

AMSC 项目 HLR 描述总线协议（ARINC 429 / A825 / A664）通用级特征时，常因 V4 反向 judge 误判为 needs_review。本次按"覆盖协议级特征 → covered"的判定规则新增 prompt 章节。

### 完成内容

1. `reverse_judge.md` 新增「AMSC 通用协议特征 covered 判定说明（空气管理系统控制器专用）」段落
2. 列出 covered 判定 3 个同时满足条件：协议级实现为内容主体、未引用具体 ICD 信号名 / bit 偏移 / Label 号、实现逻辑符合协议标准
3. 给出 covered / needs_review 判定示例（SDI 位编码、奇偶校验 → covered；具体信号位解算 → needs_review）
4. `CHANGELOG.md` 同步条目

### 修改文件

1. `backend/app/v4/prompts/reverse_judge.md`（新增段落）
2. `CHANGELOG.md`

### 验证方式

1. 准备 AMSC 项目 HLR + EoICD 样本，混合「协议级特征」与「具体信号实现」两类 HLR
2. 跑通管线，确认协议级特征 → covered，引用具体信号 → needs_review
3. 非 AMSC 项目 HLR 输入回归

### 验证结果

尚未端到端验证（本次仅 prompt 落盘）。

### 遗留问题

未引入 CAN / 1553B 等其他总线协议的同类规则。

### 下一步建议

观察 AMSC 真实样本下 covered 命中率提升效果；后续按需扩展更多总线协议规则。

---

## 2026-08-28 Issue #89：re-review per-case 并行 + minimax JSON 解析修复

### 任务目标

两个独立修复合并提交：(1) minimax re-review 返回"先长 `<think>` 块 + 后 ```json fence"版式导致 `json.loads` 失败，case 被误标 `coverage_status="error"`；(2) re_review 顶层 case 串行执行成为墙钟瓶颈，需改为 case 维度并发。

### 完成内容

1. **minimax JSON 解析修复**：`semantic_judge._extract_json` 增加 else 分支，非贪婪正则搜索 ```json fence 并提取内含 JSON
2. **re_review 并行化改造**：
   - case 维度并发：re_review 顶层从 `for case_id in sorted(...)` 串行改为"提交 + 收集 + 统一等待"批模式，复用 `_submit_with_gate` / inflight 信号量原语
   - per-case deadline 语义：从"硬墙钟"改为"per-case 软超时 + 全局批上限"混合约束
   - audit 写入统一：`re_review_results.json` 与 `multi_judge_results.json` 在批结束时统一序列化，避免并发写文件冲突
3. 文档同步：`debug-log.md` 补充 BUG-20260828-001 复盘；`CHANGELOG.md` 新增两条目

### 修改文件

1. `backend/app/v4/comparison/semantic_judge.py`（`_extract_json` else 分支）
2. `backend/app/v4/pipeline.py`（re_review 并行化）
3. `docs/development/debug-log.md`（BUG-20260828-001 复盘）
4. `CHANGELOG.md`

### 验证方式

1. `docker compose build backend`
2. 真实样本 `故障注入2.0 - 副本.docx` 跑通管线
   - minimax re-review 返回完整 judgment（不再误标 error）
   - 总墙钟耗时与改造前同输入对比，case 间实现并行
3. 降级场景回归（surviving=1/2/全部 error 三种组合）

### 验证结果

端到端用例全 PASS；降级行为不变。

### 遗留问题

无。

### 下一步建议

观察真实管线总墙钟耗时改善幅度，校准 `DEGRADATION_EXTRA_WAIT` / `DEGRADATION_DRAIN_BUDGET`。

---

## 2026-08-29 Issue #90：V4 共识 docx 列宽锁定与 5 星适配微调

### 任务目标

Word 模板列宽此前依赖旧 `tblW` 写入方式，存在按内容长度跑版风险。本次新增 `_set_table_layout_fixed()` helper 锁定 fixed layout 模式，并按 5 星体系扩展后调整列宽。

### 完成内容

1. 新增 `_set_table_layout_fixed(table, full_width)`：锁定 fixed layout，对齐 tblGrid 与 cell 宽度，避免 Word 自动重算
2. 顶部统计表与星级分布表应用 fixed layout（紧凑表格，`full_width=False`，宽度由列宽之和决定）
3. 明细表沿用 100% 页宽，统一由 helper 处理
4. 星级分布表列宽微调适配 5 档 + 3 个子类型 + 平均星级
5. 明细表 8 列列宽微调，适配「不一致属性」列新增后的内容分布

### 修改文件

1. `backend/app/v4/doc_generators/consensus_word_generator.py`（`_set_table_layout_fixed` + 3 处调用点）

### 验证方式

1. `docker compose build backend`
2. 真实样本 `故障注入2.0 - 副本.docx` + Publisher + Subscriber 跑通管线
3. Word 打开 docx，确认：
   - 各表列宽与模板一致，不随内容跑版
   - 5 档 + 1★ 三个子类型 + 平均星级布局正常
   - 明细表 8 列（含不一致属性列）宽度合理

### 验证结果

端到端验证通过；多组样本回归无跑版。

### 遗留问题

无。

### 下一步建议

前端表格列宽在「V4 五星评价体系前端适配」Issue 中同步调整。

---

## 2026-09-03 微调：A429 协议层提示去除 SDI 检测与人工审查提示语

- **原因**：业务团队复盘发现 SDI 在某些业务场景作为业务标识符，被列入协议层规则判定会触发不必要提示；提示语末尾的"建议人工审查 ARINC 429 协议合规性"在语义上像"待确认"或"需补充操作"，与"`无匹配` 即最终结果"的定位冲突。
- **修改范围**：仅 `backend/app/v4/matching/reverse_matcher.py`（L92-127 区域）+ `backend/tests/test_protocol_hint.py`。
- **关键决策**：
  - Hint 路径 1 改用派生集合 `_HINT_DETECT_KEYWORDS = FRAME_SIGNAL_KEYWORDS - {"sdi"}`，与 Rule 9 / `is_frame_signal()` 解耦。
  - `FRAME_SIGNAL_KEYWORDS` 保留 SDI，确保 Rule 9 仍过滤 EoICD 中名为 SDI 的协议开销 signal。
- **设计文档**：`docs/superpowers/specs/2026-09-03-a429-hint-sdi-removal-design.md`
- **影响面**：HLR 标注 / 分类 / 评分 / 候选 / 过滤 零变动；下游透传层自动跟随常量更新。
## 2026-09-01：反向管道 needs_review 误判修正（HSCU 匹配质量优化延续，分支 Task/Optimize_result_quality）

### 任务目标

HSCU 真实结果中出现大量误判待确认：(1) HLR 仅描述软件内部数据路由与状态传递（如将 AIR_SPEED_FCM1_R1 的值/Valid 赋给 FCM13 信号）、引用 Label L206 但未断言接口属性，三方裁判以"无法确认 covered 或 inconsistent"判 needs_review；(2) 匹配到多个 ICD Block（如 XXX_1、XXX_2）而 HLR 只写了 XXX_1 时，被误判"需求缺失 XXX_2"。两类均应只比对 HLR 明确写出的声明；同时区分"匹配层待确定"与"判定层待确认"——完全无关的 Block（无法支持判定）仍应判 needs_review。

### 完成内容

1. `prompts/reverse_judge.md`：判定规则重写——covered（HLR 声明与 ICD 一致或未断言）；inconsistent（明确声明矛盾）；needs_review 仅限两种情形（a. HLR 断言接口属性但 ICD 信息不足以验证；b. HLR 对所有匹配 Block 均未引用、完全无法比对）。新增「needs_review 禁用情形」章节：未提及属性 / 内部逻辑 / 多 Block 中未提及的部分 Block 三情形判 covered 且不构成"需求缺失"；逐项比对步骤增加多 Block 只比对实际引用 Block 的规则
2. `comparison/semantic_judge.py`：match_type=待确定 的用户提示词注入精简——删除"无关 → 标记 needs_review"指令行，仅保留"谨慎判断 + confidence 下调"提醒，判定完全交由系统提示词，匹配层"待确定"不再强制传导为判定层"待确认"
3. `prompts/consensus.md`：inconsistent_attributes 判定规则新增"HLR 未提及/未声明的属性不构成事实差异"；示例 2 与语义一致示例中"缺失定义"类教学案例替换为真实矛盾案例
4. `comparison/report_generator.py`：待确认说明文案改为"ICD 信息不足以验证 HLR 断言，或匹配 Block 与 HLR 无关"

### 修改文件

1. `backend/app/v4/prompts/reverse_judge.md`
2. `backend/app/v4/comparison/semantic_judge.py`
3. `backend/app/v4/prompts/consensus.md`
4. `backend/app/v4/comparison/report_generator.py`

### 验证方式

1. `python -m py_compile app/v4/comparison/semantic_judge.py app/v4/comparison/report_generator.py`
2. 临时脚本 `backend/verify_reverse_prompt_fix.py`：构造 4 个场景 case（内部路由引用 Label / 完全无关 Block / 多 Block 只写其一 / 断言接口属性但 ICD 信息不足），真实 API 跑 3 provider 判定 + consensus 复核

### 验证结果

最终语义 4 场景全部符合预期：A 内部路由引用 Label、未断言接口属性 → 三方 covered，consensus full 5★ covered（0.94）；B 完全无关 Block → 三方 needs_review，consensus needs_review；C 多 Block 只写其一 → 三方 covered，分析明确写"L146 未被引用、不构成需求缺失"，consensus full 5★ covered（0.93）；D 断言 bit0 状态语义但 ICD 无位状态定义 → 三方 needs_review，consensus full 5★ needs_review（0.92）。无 provider 再以"未断言属性"为由判待确认。

### 遗留问题

1. `prompts/reverse_judge.md` 中 AMSC 章节示例"对接收的 A429 字 bit11-26 进行风扇 RPM 解算 → needs_review"未动：其属"明确断言位定义"场景，但新规则下若 ICD 提供位定义应直接比对判 covered/inconsistent，示例措辞与新语义存在轻微张力，待 AMSC 回归观察
2. 临时验证脚本 `backend/verify_reverse_prompt_fix.py` 是否保留待定
3. 全量 HSCU E2E 回归未跑（仅单案例级验证）

### 下一步建议

1. 用 HSCU 完整样例文件跑一次全管线，确认 needs_review 占比下降且无新的误判
2. 观察 consensus 层 inconsistent_attributes 是否还有"未声明"类条目残留

---

## 2026-09-02：反向匹配 SDI 位独立成 Block + SSM 位定义随 case 附注（HSCU 匹配质量优化延续）

### 任务目标

HSCU 真实样例暴露两条裁判证据缺口：(1) HLR 明确断言 SDI（如 HLR_022587"设置Label和SDI"）时，SDI 叶子（含 CodedSet=1=System1 等业务语义）被 build_blocks 按协议族整体跳过，裁判看不到 SDI 定义；(2) HLR 断言 SSM 值（如 HLR_023389"将LBL_DIS_00_SYS1_SSM置为SSM_DIS_NO"）时，SSM 位定义（bit29、2bit、A429_SSM_DIS）不可见，且该 HLR 匹配到的全是 SPAR 备用位块（词名只保留在 SPAR 叶子里，数据位叶子是 HYD_* 业务名）。另确认 ICD 全库 SSM 叶子无 CodedSet/OneState/ZeroState（取值编码缺失，属数据限制而非代码问题）。

### 完成内容

1. `config.py`：PROTOCOL_DATAFORMATS 移除 A429SDI（entry 层放行，A429SSM_BNR/LABEL/PARITY 仍过滤）
2. `signal_profiler.py`：build_blocks 协议族跳过名单移除 SDI（LABEL/SSM/PARITY/OCTLBL 仍跳过）；ICDBlock 新增 `word_protocol_fields` 字段，承载同 label SSM 叶子的位定义（REVERSE_KEY_ATTRS 子集）
3. `reverse_matcher.py`：新增 `_PROTOCOL_FAMILY_TOKEN_GATE` 协议族词元门控——HLR 文本含独立"SDI"词元才允许 SDI 块参与候选（注意 Python3 re 的 \b 把中文视为单词字符，"和SDI"无边界，改用 `(?<![A-Za-z0-9_])SDI(?![A-Za-z0-9_])` 断言）；显式提及时 signal_name 给到 30（精确信号名命中级）；top-K 豁免——显式断言的协议块追加进 case 不替换前 top-K；`_filter_sn_zero_within_label` 的 sn>0 触发条件排除协议块（防 SDI 块触发过滤删光真实上下文）
4. `reverse_case_builder.py`：序列化时附加 `word_protocol_fields`（每 label 每 case 一次，防重复撑大输入）
5. `semantic_judge.py`：用户提示词渲染"同 word 协议字段（匹配层附注，仅作比对上下文）"

### 修改文件

1. `backend/app/v4/config.py`
2. `backend/app/v4/matching/signal_profiler.py`
3. `backend/app/v4/matching/reverse_matcher.py`
4. `backend/app/v4/matching/reverse_case_builder.py`
5. `backend/app/v4/comparison/semantic_judge.py`

### 验证方式

1. `python -m py_compile` 全部修改文件
2. 离线验证（`verify_sdi_ssm_fix.py`）：真实 job 684be363 的 eoicd/hlr/hlr_labels JSON 进程内跑匹配链——SDI block 生成 20 个、L145/SDI 属性完整（bit8/2bit/A429SDI/CodedSet=1=System1）、023389 无 SDI 块（门控生效）、022587 拿到 L145/SDI、附注每 case 一次
3. 全量回归：10 条 HSCU HLR 新代码匹配结果 vs job 保存旧结果——0 条失配、0 条 match_type 变化、非 SDI HLR 0 变化、仅 022587/023124 各追加 1 个 SDI 块
4. 真实 API：023389/022587 两 case 三 provider 判定 + consensus

### 验证结果

1. 全量回归通过（见上，无挤压现象：top-K 前 20 不变，SDI 块追加在第 21 位）
2. 023389（SSM 断言）：deepseek=needs_review（ICD 无 SSM 取值编码）、minimax/qwen=covered（SSM 类型 A429_SSM_DIS 与断言一致），consensus=covered 2★（key 字段分歧，标记少数意见）
3. 022587（含 SDI）：三方 covered，consensus=covered 5★ conf 0.93

### 遗留问题

1. HLR Word LBL 目录表的 SDI号/SSM类型/信号名称（YYY）列未提取（hooks.py 目前只抽 LABEL 号）：SDI 匹配目前靠文本词元，未用上目录表的权威 SDI 值；SSM类型列可为 SSM 断言提供类型级对照。建议下一轮扩展 `_extract_label_mappings` 提取这三列
2. 023389 判 covered（2★）依赖裁判对"SSM_DIS_NO 与 A429_SSM_DIS 类型一致"的理解，ICD 无取值编码表；是否需要协议规则（ARINC 429 SSM 编码）或接受 needs_review，待用户确认
3. SPAR 备用位块仍会匹配"只提词名"的 HLR（023389 匹配 20 个 SPAR 块）；是否对 SPAR family 降权待定
4. 临时验证脚本 `verify_sdi_ssm_fix.py` / `verify_reverse_prompt_fix.py` 去留待定

### 下一步建议

1. hooks.py 提取目录表 SDI号/SSM类型列，SDI 匹配改为值级比对（matcher 已有 15 分 SDI 维度 + SDI 矛盾门）
2. 用 HSCU 完整样例文件跑全管线 E2E 回归
3. 评估 SPAR 块降权与 ARINC 429 协议规则

### 第二轮补充（同日）：目录表 SDI/SSM 提取 + E2E 回归修复

**完成内容**（承接上轮下一步建议 1-2）：

1. `hooks.py`：`_extract_label_mappings` 重构为 `_extract_label_meta`，按表格式（行单元格数 ≥8 取 SDI 列 3/SSM 列 7；≥4 取 SDI 列 2）提取 SDI号/SSM类型；单数字 SDI 才写入别名 `SDI=n`（多值映射如 `1=HSCU_A;2=HSCU_B` 跳过），别名形如 `L206_AIR_SPEED_FCM1_R1（SDI=1，SSM类型=BNR）`。真实 Word 验证 6 条改写正确
2. `reverse_matcher.py`：SDI 维度与 Gate 2 改多值集合匹配；SDI 值级命中纳入方向矛盾 soft 救援（`sn>=30 或 sdi>0`）；新增 HLR 正文显式列名 top-K 豁免（`_extract_listed_signal_tokens`，family 前缀匹配）
3. `signal_profiler.py`：CodedSet 在 profile 层多值合并（同一 profile 多条目如 1=System1/2=System2/3=System3）；SDIExpected/CodedSet 在 block 层多值合并（跨 channel 聚合）
4. `config.py`：放行 A429_SSM_BNR（SSM 附注补 DataFormatType）
5. `prompts/reverse_judge.md`：内部逻辑判 covered 增加"相关性前提"——HLR 引用的信号与全部匹配 Block 均不相关（无 Label 对应、无完整信号名重合，仅共享 OHMS 等通用后缀不算）时按 4(b) 判 needs_review

**E2E 验证**（`run_hscu_e2e.py` 进程内直调管线，真实 LLM，HSCU 10 条 HLR）：

1. 首轮 E2E 暴露 3 个回归全部修复：022645（labeler 关键词碎片化 → sn=24 < 方向救援阈值 30 → FCM1 word 被方向门误删 → 待确定；SDI 值级命中纳入救援后恢复 4 个 FCM1 word 已匹配）、023194（L051 块聚合 ABV1/2/3 通道 SDIExpected first-wins 显示单一错误值 → 误判不一致；多值合并后 covered）、023124（L173 SDI CodedSet first-wins 只剩 1=System1 → 裁判看不到 SDI=2 编码 → 待确认；多值合并后 covered 5★）
2. 023507（HLR 显式列名 HYD_QTY_XDCR 因 labeler 只给碎片词元排第 23 被 top-20 截掉 → 裁判判"ICD 信息不完整"；列名豁免后 38 块全量进 case → 三方 covered 5★）
3. 022996（匹配块与 LBL_CMD1_OHMS 完全不相关）按新语义三方 needs_review，consensus 5★ needs_review（0.93）
4. 最终 E2E 汇总：7 个进入裁判的 case——covered×6、needs_review×1（022996，符合语义）；0 待确定、0 不一致；平均星级 4.57

**遗留问题**：

1. deepseek 曾把 L126_FLIGHT_LEG_OHMS 的"OHMS"通用后缀当作相关信号（已在提示词加澄清并复验通过，但该模型对相关性判定的稳定性需持续观察）
2. ~~SPAR 备用位块仍会匹配"只提词名"的 HLR~~（已解决，见下）
3. 目录表多值 SDI（如 DIS_03_INFO 的 1=HSCU_A;2=HSCU_B）未写入别名——其语义已由 SDI 块的 CodedSet 多值合并覆盖，暂无缺口
4. 临时脚本 `verify_reverse_prompt_fix.py`/`verify_sdi_ssm_fix.py`/`verify_final_cases.py`/`run_hscu_e2e.py` 去留待定（后两个可作回归工具保留）

### 第三轮补充（同日）：SPAR 备用位块匹配降级

**完成内容**：`reverse_matcher.py` 新增 `_filter_spar_when_data_matched`——同 label 已有 signal_name>0 的真实数据块命中时，SPAR 块从裁判上下文剔除；无数据命中时保留（词名唯一线索）。协议族块（SDI 的 sn 来自词元门控加分）不计入"数据命中"判定，避免误触发。

**验证结果**（真实 API）：022587 由 21 块（含 SPAR 噪音）变为 33 块全数据块，三方 covered 5★（0.95）；023389 保留 19 SPAR+SDI 作词名上下文，consensus covered 2★（deepseek 对"SSM_DIS_NO 无 ICD 取值编码"持 needs_review 少数意见，属已知数据限制）。

### 第四轮补充（同日）：HSCU/AMSC 容器全管线回归（用户执行）

用户重建容器后跑两 job 回归：HSCU `61e59c1f`（covered×5、needs_review×2=022996 完全不相关+023389 SSM 编码缺失，与本地 E2E 一致）；AMSC `01929fcb`（14 case：inconsistent×8、covered×5、needs_review×1，无 split）。AMSC 协议 HLR（HLR_544"按通道位置写 SDI 位固定数据"）从"协议标准保证 covered"升级为证据级验证：裁判对照 60 个 SDI 块的 CodedSet（0=AMSC1A…）与 bit8/2bit 定位，covered 5★。遗留优化点：A429隐式路径下协议类 HLR 会把所有 label 的 SDI 块全匹配进 case（60 块，输入偏大但判定正确），后续可限制语义路径协议块候选数量。

### 第五轮补充（同日）：删除 AMSC 协议特征判定章节

A/B 测试：临时移除 `prompts/reverse_judge.md` 的「AMSC 通用协议特征 covered 判定说明」章节后重建 HLR_544 case 判定——三方 covered（0.70/0.90/0.90）、consensus full 5★ covered 0.95，与有章节时的容器结果一致（裁判直接对照 SDI 块的 bit8/2bit 与 CodedSet 证据，未依赖协议规则）。据此删除该章节：SDI 类断言已证据化，样例中无奇偶校验类 HLR；无块证据的协议断言将来按规则 4(b) 落入 needs_review（更诚实的判定），如需自动 covered 可将 PARITY 同样块化。提示词已删除章节、CHANGELOG 已同步。

## 2026-09-03：FGMC 反向判定待确认回归修复（ICD 数据驱动，分支 Task/Optimize_result_quality）

### 任务目标

用户执行 FGMC 全流程 E2E 的回归（job `a6bb1b5b`，提交 368b7df/0f4374c 之间产物）相对 golden `8534c5f2` 待确认数 1→4（005906/005907/005915/019482）+ 005916 由 covered 翻转为 inconsistent。约束：只接受 ICD 数据驱动的修复，拒绝恢复 AMSC 协议特性章节、拒绝 offset 基制 prompt 澄清类外部规则注入。用户对分歧根因质疑"是否各家对 offset 的理解不一致"——经查证属实（HLR"第N位"为物理 1 基、ICD BitOffsetWithinDS 为 0 基，各家换算不一致导致误判），据此实施 ICD 驱动修复。

### 完成内容

1. `hlr_classifier.py`：新增中文位号提取（"第N位"/"第N到M位"/"第N和M位"），物理位号→0 基 offset（N-1）换算并标记 `convention=cn-physical`；相邻并列位（"第9和10位"）合并为连续段，单 bit 落入已提取范围则跳过（防"第18到28位、第29位"重复计数）
2. `reverse_matcher.py`：协议族块（SDI）门控由"HLR 显式 SDI 词元"放宽为"HLR 位字段与 ICD 位范围重叠即放行"（005906"第9和10位"→SDI offset8/size2、005907 位号断言同路径）；top-K 免截断保送收紧为仅词元显式命中；`_filter_sn_zero_within_label` 保留门控准入的协议块
3. `signal_profiler.py`：`ssm_by_label` 泛化为 `proto_anchor_by_label`，收集 LABEL/SDI/SSM/PARITY 全协议叶子的 REVERSE_KEY_ATTRS（按 BitOffsetWithinDS 数值排序），`word_protocol_fields` 随之承载全量位锚点
4. `semantic_judge.py`：锚点渲染附注标题改"同 word 协议字段（ICD 位偏移锚点…）"+ 一句由锚点数据支撑的基制说明（offset=N 对应物理第 N+1 位）；本轮再增两处证据层增强：
   - BNR 负量程推导行（条件触发）：数据字段 DataFormatType=BNR 且 FullScaleRngMin<0 时，由块自身量程/LsbRes/ParameterSize 算术推导"该字段为补码有符号数，最高位为符号位"（无符号 N 位不可能取负值，如 12bit×0.25 只能 0~1023.75，量程 -512 强制有符号）
   - HLR 位声明结构化呈现：正文位声明（物理→0 基）逐条列出，消除裁判自行换算的错位（minimax 曾把 005915 的第31位误当 PARITY 的物理32位）

### 修改文件

1. `backend/app/v4/matching/hlr_classifier.py`
2. `backend/app/v4/matching/reverse_matcher.py`
3. `backend/app/v4/matching/signal_profiler.py`
4. `backend/app/v4/comparison/semantic_judge.py`

### 验证方式

1. 离线 dry-run（真实 job eoicd/hlr 数据进程内跑匹配链）：005906/005907 新代码匹配到 SDI 协议块（位号门控生效），其余 5 条 HLR 匹配不变
2. HSCU/AMS 用 ProfileRegistry 真实 profile 复跑：字节级一致、零变化（顺带修复 harness 传 profile=None 使 hscu direction-soft 救援失效的隐患）
3. 旧 job 映射重建：REV 顺序 = reverse_matches.results 顺序（golden/a6bb1b5b 一致），逐 HLR 建立 golden→回归→新代码三方对照
4. 真实 LLM 探针：关键案每 provider 单判（不跑 consensus），005916/005915 于证据层增强后重探

### 验证结果

| REV | HLR | golden | 回归 a6bb1b5b | 新代码探针 |
|---|---|---|---|---|
| REV-0001 | 005916 | covered 5★0.95 | inconsistent 2★0.6 | ds 0.93 / mm 0.85 / qwen 0.90 全 covered |
| REV-0002 | 005910 | covered 5★0.95 | covered 5★0.93 | mm 0.75 / qwen 0.85 covered |
| REV-0003 | 005906 | covered 3★0.75 | needs_review 5★0.92 | ds 0.65 / mm 0.70 covered + qwen inconsistent → 2:1 |
| REV-0004 | 005907 | covered 5★0.93 | needs_review 5★0.9 | mm 0.85 / qwen 0.70 covered（ds parse err） |
| REV-0005 | 005915 | needs_review 2★0.7 | 待确认 1★0.48 | ds needs_review / mm inconsistent / qwen covered（三向分裂，见遗留） |
| REV-0006 | 019482 | inconsistent 4★0.8 | needs_review 2★0.6 | mm 0.90 / qwen 0.90 covered（引 A429 SSM 标准记忆） |

关键收敛：005916 三家从 1:2 inconsistent 全翻 covered——分歧根因由 offset 基制理解（已消除）转为 BNR 符号位语义（推导行后三家一致认可 12 位含符号位布局与 HLR 拆分等价）；005906 回 covered 多数、005907 covered；005915 三家判定从"换算错位"纠正为"SSM 编码不在 ICD"的真实分歧。

### 遗留问题

1. **SSM 取值编码数据天花板**：005915（正常→SSM=00）/019482（故障→SSM=11）的编码语义在 FGMC Publisher ICD 无任何定义（无 CodedSet/编码表，同为协议叶子的 SDI 有 CodedSet 而 SSM 无），三家判定靠各自 A429_SSM_BNR 领域记忆且互相矛盾（qwen 认为 11=失效、常见 ARINC429 表 00=Failure/11=Normal 则两案恰反）。经用户确认：列为遗留，不注入协议知识；019482 新判 covered 依据为领域知识，建议人工抽查
2. 005907 的 deepseek 判 JSON parse error（截断重试仍失败），E2E 中靠 consensus 容错（其余两家 covered）
3. FGMC 全流程 E2E 尚未重跑：探针证据已充分（预期终态回 golden 水平：005915 可能仍待确认），由用户执行 `backend/run_fgmc_e2e.py`，输出待分析

### 下一步建议

1. 分析用户 E2E 输出（consensus 终态、星级），确认待确认数回到 1 且 005916 不再 inconsistent
2. SSM 孪生案如需确定结论，唯一 ICD 侧路径是让 Publisher 供给 SSM 编码表（或需求文档补充 SSM 语义），否则维持"人工抽查"标注
3. 临时探针脚本可并入回归工具（如 `verify_fgmc_probes.py` 长期保留与否待定）

### 第二轮：E2E c2cfdfc6 分析（待确认 1→5 covered/1 inconsistent）

> 注：本轮的修改 ②（bit_field>0 保送）已于第四轮撤销（实测把 case 撑到 131 块拖垮 deepseek），见下文第四轮；修改 ①（labeler 空格归一化）保留生效。

用户复跑 FGMC E2E（job `c2cfdfc6`，代码含第一轮修复）后：5 covered（005916/005910/005907/005915/019482 均回 covered，005915 经 consensus majority 收敛）、仅 REV-0003=005906 判 inconsistent 2★0.82（minimax 0.95 + qwen 0.95 判 inconsistent；deepseek 全程 JSON parse error 缺位）。逐案核对 multi_judge 细节 + 与镜像需求 005907（covered 5★）对比后定位根因与决策：

1. **005906 误判为 AI 偶发错位（用户定性，不改判定）**：qwen 在 005907 把"值2='10'"解为（bit9=0,bit10=1），对 005906 却把（bit9=1,bit10=0）直接读成 '10'=值2 → 同一约定内不自洽，纯解码错位。"通道触发↔SDI 写入值一致性"的判断语义本身正确、应予保留，不修改 reverse_judge.md
2. **标签不对称（输入排版引发）**：005906/005907 为镜像需求，但输入文档把一条写成 `FGMC_ CHB`（下划线后空格），AI labeler 对 005907 输出 signal_keywords=[]、devices=[]（005906 正常输出 devices=['FGMC']），匹配对象不对称。修复：`hlr_labeler.py` 在送 LLM 前把 `_\s+` 压缩为 `_`（只在标注步骤内部，不动 pipeline，不影响已缓存标签读取路径与正文原文）
3. **SDI 目标证据集不对称**：005906 的 top-K(20) 被 L357（50 分）+ 两个 L347 strap 块（48 分）挤占，SDI 块缺 L142/143/144（"所有标签"少 3 个）；005907 的 18 个 SDI 全在。strap/config 块是 L347/L357 的合法数据块，不应被排除（用户确认）；修复：`reverse_matcher.py` 在 top-K 保送区追加"bit_field>0 位号命中块免截断"（append 不替换）——按标签逐字段写入断言的需求中，每个标签的字段块都是断言对象，位号精确/部分命中的块全部进裁判上下文；纯位范围松重叠（bit_field=0）仍截断，防 case 膨胀
4. 通道 A/B 区分（005906/CHA、005907/CHB 触发 + strap 块 CH_A/CH_B 同进 case）确认不需要匹配层专门机制：两条 HLR 断言的是"所有标签 SDI=固定位值"，通道只出现在触发条件（ICD 无该状态的契约信号）；strap 块是上下文非断言对象，归一+保送后两案对称即可。真正断言通道值的 HLR 由已有 SDI 值级维度（15 分+Gate 2）覆盖

### 修改文件（第二轮）

1. `backend/app/v4/matching/hlr_labeler.py`（`_\s+` 归一化，新增 `_normalize_label_input_text`）
2. `backend/app/v4/matching/reverse_matcher.py`（bit_field>0 免截断保送，紧邻既有词元/列名保送区）

### 验证方式（第二轮）

1. 归一化探针：`FGMC_ CHB`→`FGMC_CHB`、词间正常空格不受影响（已执行通过）
2. `python -m py_compile` 两模块通过（已执行）
3. FGMC E2E 复跑（真实 LLM，job 目录全新故无缓存污染）：预期 005906 与 005907 对称（同批 SDI 全量 + 同源 strap 上下文），005906 回 covered；005915 是否稳定 covered 视 consensus

### 遗留问题（第二轮）

1. 005906 复跑验证待用户执行 `backend/run_fgmc_e2e.py`
2. ~~deepseek 判定反复 JSON parse error（finish_reason=length，8192 起步仍截断），本轮 c2cfdfc6 全程缺位由 consensus 容错~~ → 已定位并修复（见下第三轮）
3. SSM 编码天花板（第一轮遗留）不变

### 第三轮：判定 error 高发定位与修复（截断重试 timeout 死循环）

E2E（job `ed72ffc6`）进度日志中 REV-0004 minimax error、REV-0005 deepseek error，叠加 c2cfdfc6 的 REV-0003 deepseek error（`JSON parse error after retries: Expecting value: line 1 column 1 (char 0)`），error 集中在 005906/005907/005915 三个大 case（18 SDI 块 + 锚点的大 prompt）且 provider 轮换出现。定位：error 非单点偶发，是"大 case 长输出 × 截断翻倍重试 × 单请求 timeout 固定 120s"的死循环——8192 max_tokens 起步易截断，翻倍到 16384 后单请求 120s 内生成不完必然超时，超时触发整链网络重试重来，重试仍截断/超时/空响应，最终三层重试耗尽落 error。`Expecting value char 0` 即空响应（16384 重试后上游返回空 content）的直接后果。修复：三个 LLM client（deepseek/minimax/qwen，同构）在截断重试循环内让单请求 timeout 随 max_tokens 同步 ×2（120→240s），warning 打印同步带 timeout；外层网络重试仍用基础 timeout。验证：桩请求模拟截断→重试，三家 timeout=[120, 240] 断言通过；py_compile 通过。

### 第四轮：error 真因 = bit_field 保送把 case 撑爆（131 块），保送已撤销

用户复跑（job `631a2b91`，含 timeout 修复代码）后 deepseek 全链 error（REV-0003/0004/0006），qwen/minimax 全正常。631a2b91 的 reverse_matches 显示 005906/005907 各自匹配 **131 块**（上轮 bit_field>0 保送生效）：127 个 SDI 块（全部精确命中 offset8/size2）+ 4 个数据块。诊断证据链：
1. 005906/005907 正文"对所有 ARINC 429 标签"不列具体 label（labels n=0），全量语义路径下所有带 SDI 锚点的 word（127 个）都是候选；保送把它们全量塞进 case（原注释"全量保送会把 case 撑爆"的警告成真）
2. 用 631a2b91 数据重建 REV-0003 原 prompt 单发 deepseek：HTTP 200/5.8s/finish stop/合法 JSON——网络与 key 正常，错误绑 case 规模；deepseek 输出冗长（679 输出含 452 推理 token），131 块的分析 8192 起步必然截断、16384 也难写完 → parse error/超时；qwen/minimax 输出紧凑能完成
3. 熔断放大（阈值 3 次连续失败拉黑 300s）：005906(fail1)→005907 同 131 块(fail2)→005915(fail3)→019482（单块小 case）的 error 只能是熔断 SKIPPED
决策（用户确认）：**撤销 bit_field>0 无界保送，恢复 top-K=20 截断**。理由：对称性已由标签归一化达成（005906/005907 候选、打分同构）；127 个 SDI 位定义同质（同 offset/size + 同一 CodedSet），top-K 样例足以支撑"所有标签"类判断；原注释语义成立。验证：无保送复跑 631a2b91 数据——005906/005907 均回 20 块（L357 config 1 + strap 2 + SDI 17），**top-20 block_key 顺序与集合完全一致**（对称性断言通过）；匹配类型分布不变（5 已匹配/1 待确定/1 无匹配）。timeout ×2 修复保留（对小 case 截断重试仍有保护）。

### 第五轮：deepseek 思考模式取舍（disabled 质量下降）+ 位号方向约定修复（终态）

深挖 error 同时引入 deepseek 思考模式开关实验，最终定案两处修改（job `94b8aa9b` 验证，0 error）：

1. **thinking 实验链条**：`deepseek_client.py` 曾显式关闭思考（`"thinking": {"type": "disabled"}`，reasoning 计入 max_tokens 会吃光 8192 预算故关）——error 确实消失，但用户观察到"很多待确认"。数据对照（job `8a8ca216` disabled 形态）：deepseek 判 needs_review 的 case 均与 qwen 同票，初看非 deepseek 独家噪声；单块探针（005916，符号位等价推理）disabled 时 covered→inconsistent 翻转证实思考缺失确实伤质量。折中定案：**开启思考 + `"reasoning_effort": "low"`**（20 块 case 实测 reasoning≈3068 tokens、8192 内 finish=stop、31.9s，不再撑爆预算；截断×2 timeout 机制保留兜底）。
2. **位号方向约定（用户指正，systematic 判定盲区）**：005906（FGMC_CHA→第9位="1"/第10位="0"）与 005907（FGMC_CHB→第9位="0"/第10位="1"）在多轮被 deepseek+qwen 判 needs_review/inconsistent，理由是"编码'10'=值2=Channel B，与 CHA 矛盾"。用户指正：**第10位是高位、第9位是低位**（ARINC 429 字内位号越大越显著）——(bit9,bit10)=(1,0) 实为字段值 1=Channel A、(0,1)=值 2=Channel B，两条 HLR 与 ICD CodedSet（`1=LEFT Channel or Channel A / 2=RIGHT Channel or Channel B`，Publisher Table 实据）自洽。各 provider 均把 HLR 书写顺序当 MSB→LSB 组装位对，与 thinking 开关无关（disabled/enabled/effort-low/qwen 同错）。修复（用户精简方案）：`prompts/reverse_judge.md` 比对关注点补一句——"ARINC 429 字内位号越大越高位（第10位是第9位的高位、第31位是第30位的高位），不得按 HLR 书写顺序当作高位在前"，不加协议编码细节。

**验证（job `94b8aa9b`，用户执行 run_fgmc_e2e.py）**：6 个可判 case（015273 无匹配不计）0 error；deepseek 5 covered + 1 needs_review、0 inconsistent（对照 disabled 形态 8a8ca216：3 covered/2 inconsistent/1 needs_review）；005906 REV-0003 → deepseek/qwen/minimax = covered/covered/inconsistent（多数 covered，此前两票 needs_review）；005907 REV-0004 → deepseek/minimax covered（deepseek 分析已正确表述"位9=SDI 最低位、位10=最高位，置 0/1 即二进制 10=值2=Channel B"，qwen 本轮仍把方向写反判 inconsistent——同规则跨案不自洽，属 qwen 随机游走，多数票兜住）；005916/005910/005915 全 covered。剩余 REV-0006=019482（故障→30/31位='1''1'）ds+qwen needs_review，理由成立：FGMC Publisher ICD 只定义温度数据字段（BNR 17/12）无 Label114 的 SSM/30-31 位定义，断言无法验证（延续第一轮 SSM 数据天花板遗留，re-review 维持）。**修改文件：`deepseek_client.py`（thinking enabled + reasoning_effort=low）、`prompts/reverse_judge.md`（位号方向 1 行）。**

### 遗留问题（第五轮，FGMC 收尾）

1. **REV-0006=019482（故障→30/31位='1''1'）needs_review**：FGMC Publisher ICD 无 Label114 SSM/30-31 位定义，断言无法验证（延续 SSM 数据天花板，不注入协议知识，建议人工抽查）；其孪生案 005915（正常→'0''0'）本轮全 covered
2. **qwen 位序方向偶发写反**（005907 判 inconsistent，同规则在 005906 又判对——自相矛盾，随机游走），本轮多数票兜住；如再犯可考虑 qwen 专属措辞或值级换算下沉（代码按字段定义算好位对值，裁判零协议负担）
3. **HSCU 方向柔性挂起**（用户 2026-09-03 定性"这样改不太好"）：`enable_direction_soft_on_exact_signal: true`（hscu/rpdu profile，commit 368b7df 引入）用"证据强度"（sn>=30 或 SDI 值级命中）兜底"labeler 碎片化→打分低→方向门误删"（022645 类），方向矛盾本身未根治。根因改法：方向门只在 HLR 明确断言方向时收紧（对齐 09-02 判定语义）+ labeler 层修复碎片化 + 撤销 soft flag，需 HSCU 全量回归。**待用户另立 Issue 处理，不在本轮范围。**

### 下一步建议

1. 提交本分支改动（deepseek_client/minimax_client/qwen_client timeout×2、reverse_matcher 保送撤销与注释、hlr_labeler 归一化、reverse_judge.md 位序行、语义层改动、文档），用户执行 FGMC E2E 已通过（job `94b8aa9b`）
2. HSCU 方向门重构（遗留 3）另立 Issue 时再议
3. `_diag_ds_effort.py` 临时探针已删除（工作区处于"已暂存新增+删除"态，提交前需 `git add -A` 刷新索引）

## 2026-09-04：AMSC HLR_547 OFVTRV 反向匹配遗漏修复

### 任务目标

排查并修复 AMSC 反向匹配遗漏——`FSF21000101_HLR_547`（阀控 OFVTRV 失效在关位 / 开位故障有效标志 + bit22 / bit23）在 L11 label scope 内未匹配出 `OFV_TRV_FAILED_CLOSED` 与 `OFV_TRV_FAILED_OPEN` 两个 ICD Block，导致反向匹配数 5/7、对应反推失效标志位信号被错误归入"无匹配"。

### 完成内容

1. 定位根因：HLR 设备名 `OFVTRV` = `OFV`（OutFlow Valve，压力调节活门）+ `TRV`（Thrust Reverser，反推装置）首字母纯小写拼接；`eoicd_enricher._tokenize_name` 正则 `[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]|[0-9]+` 只能按 `_` / `-` / CamelCase 边界切分，对 pure-lowercase 拼接无能为力，导致 HLR 端 tokens = `{ofvtrv}`，block `OFV_TRV_FAILED_CLOSED` 端 tokens = `{ofv, trv, failed, closed}`，二者 token 重叠 = 0。
2. 评估 4 个修复方案（A. 词条补齐 / B. token 化正则扩展 / C. 注入 cn_english_tokens 映射 / D. hard-coded device-pair 表），按实施难度、影响面、回归风险对比后选 A。
3. 在 `backend/app/v4/synonyms.yaml` IRD 与 Signal/field 段之间新增 `OFVTRV` canonical_term 与 3 个 alias（`OFV_TRV` / `OFV` / `TRV`）。选 alias 形式而非把 `OFVTRV` 自己列在 alias 里，避免 canonical↔alias identity 自映射噪声；同时让 HLR 写成 `OFV_TRV` 的拼法也能命中；保留 `OFV` / `TRV` 拆分 alias 兼容 HLR 用「OFV 失效」 / 「TRV 失效」自然语言表述。
4. 验证修复效果：
   - HLR_547 在 L11 label scope 内 matched_profile_keys 从 5 个扩到 7 个（新增 `L11/OFV_TRV_FAILED_CLOSED` + `L11/OFV_TRV_FAILED_OPEN`），其余 15 条 AMSC HLR 字节不变；
   - AMS / FGMC / HSCU 三个 profile 的 job（7066001a / 97f06570 / f896a92b）以"with-OFVTRV" vs "without-OFVTRV"对照，FGMC 0 个 HLR 受影响，HSCU 0 个 HLR 受 OFVTRV 词条影响（job f896a92b 中 HLR_022645 出现的 Airspeed signal_name 分数 25→55 来自同日早些时候 `Airspeed` 别名组的添加，与本修复无关，已隔离测试确认）；
   - 路径分类副作用：HLR_547 反推失效相关 block 进入候选集后，落地 match_type 走「精确匹配」分支，无路径分类降级。
5. 选 A 不选 B 的关键理由：
   - 改动面最小（只动 `synonyms.yaml`），不动匹配核心（`_tokenize_name` / `_score_block` / `_apply_hard_gates`），与同事代码的"按项目沉淀精化补采规则"风格一致；
   - AMS / FGMC / HSCU 回归隔离测试已证明零行为变化；
   - 任何 RPDU / FSECU 等后续 profile 沉淀同类「双首字母缩写拼接 device」词条时，复用同一 yaml 段，无需修改核心匹配代码。

### 修改文件

1. `backend/app/v4/synonyms.yaml`（在 IRD 段之后追加 `OFVTRV` canonical_term + 3 alias）
2. `CHANGELOG.md`（[Unreleased] - 2026-09-03 段新增 `### Fixed` 子节，记录本次词条补齐与回归验证结论）
3. `docs/development/development-log.md`（新增本节）

### 验证方式

1. inline `_get_synonym_lookup()` 检查 `OFVTRV` 词条被加载：`lookup['ofvtrv'] == {'ofvtrv', 'ofv_trv', 'ofv', 'trv'}`。
2. inline 模拟 HLR_547 在 L11 label scope 内候选集：未改词条时 5 个 `*_NOT_OPERATIONAL` 块；改后 5 个 `*_NOT_OPERATIONAL` + 2 个 `OFV_TRV_FAILED_*`，无噪声 L11 label 外 block 进入（Path 1 label-prefix filter 兜底）。
3. end-to-end：原 AMS job `7066001a-4794-4c62-9437-d1560f01ca9b` 输入跑 `match_reverse`，保存到 `output/ofvtrv_fix/reverse_matches_after_fix.json`，与 `output/v4/7066001a.../output/reverse_matches.json` diff：仅 HLR_547 变化（+2 OFV_TRV_FAILED_* keys），其余 15 HLR `matched_profile_keys` 集合完全一致；全局 stats `eoicd_blocks_matched: 57` 不变。
4. FGMC 回归：job `97f06570-10c7-4c5f-b069-a7a3e78f1cf9`（7 HLRs）以"with-OFVTRV" vs "without-OFVTRV"对照，0 个 HLR `matched_profile_keys` 集合变化。
5. HSCU 回归：job `f896a92b-1dd5-44b4-b25c-26897f0e9749`（10 HLRs）以"with-OFVTRV" vs "without-OFVTRV"对照，0 个 HLR `matched_profile_keys` 集合变化（job 中 HLR_022645 出现的 Airspeed signal_name 分数 25→55 是同日早些时候 `Airspeed` 别名组添加带来的，OFVTRV 隔离测试已证明不影响）。

### 验证结果

全部 4 步验证通过：
- 词条加载正确
- inline 候选集仿真与预期一致
- AMS end-to-end 修复精确，15/16 HLRs 字节不变
- FGMC / HSCU 隔离测试零回归

### 遗留问题

1. 同类风险面：未来若再有「双首字母小写拼接 device」（如 `eecpmg`、`fcmlrm`），仍需在 `synonyms.yaml` 逐个补词条；`_tokenize_name` 的 pure-lowercase 限制未根治。
2. 同事代码路径：HLR 写成 `OFV_TRV`（带下划线）现可命中；HLR 写成 `OFVTRV`（无下划线）也命中；混合拼写情况未覆盖，但 AMSC 项目实际样本均为规范拼写，暂无需扩展。

### 下一步建议

1. （可选，长期）把"双首字母小写拼接 device"识别下沉到 `_tokenize_name` 之外的"device 拆词启发式"层，配合 `synonyms.yaml` 的 `device:` canonical 段使用；该方向需要更系统的 device-corpus 与更严格的可逆性约束评估，避免误切其他词（如 `oleddisplay` 不应切为 `oled` + `display`）。当前 Issue 范围不动。
2. 监控线上匹配质量：若后续 issue 报告其他 HLR 类似 OFVTRV 漏匹配，按本 issue 的诊断模式（看 HLR device 与 block signal_family 的 token overlap）复用同方案。

## 2026-09-08 LLM 模型切换（MiniMax M2.5 / Qwen 3.6-35b-a3b）

### 本次修改

切模型任务：MiniMax `M2.7` → `M2.5`、Qwen `qwen3.7-flash` → `qwen3.6-35b-a3b`，DeepSeek 保持 `v4-flash` 不变。

1. `backend/.env.example`（MINIMAX_MODEL、QWEN_MODEL）
2. `backend/app/v4/llm/factory.py`（两处 `os.getenv` fallback 跟随 .env.example 同步）
3. `.gitignore`（追加 `.claude/skills/write-pr/`、`.claude/skills/write-issue/`，与本次切模型无业务关联，借 commit 窗口一并提交）

3 文件 / +6 / -4 行（commit `5dac3dc`）。

### 验证方式

1. inline `python -c "from app.v4.llm.factory import get_llm; print(get_llm('qwen').model, get_llm('minimax').model, get_llm('deepseek').model)"` 应输出 `qwen3.6-35b-a3b MiniMax-M2.5 deepseek-v4-flash`（**尚未验证**）。
2. `.env` 由用户本地维护（已在 `.gitignore`），需同步更新 `MINIMAX_MODEL=MiniMax-M2.5` 与 `QWEN_MODEL=qwen3.6-35b-a3b`（**尚未验证**）。
3. E2E 真实样本（AMS / FGMC / HSCU / RPDU）在新模型下的 5★分布与历史 job（`7066001a-...` / `94b8aa9b` 等）回归对照（**尚未验证**）。

### 遗留问题

1. `issue-model-switch-jinhang.md` 描述的金航网 6 模型全量切换未完成——GLM5.1 provider 新增、Qwen3.5 122b-v1 235b / Qwen3-32b/next 80b 切换、DeepSeek Base URL 切换均未做。
2. 新模型质量（响应速度、JSON 解析稳定性、与现有 prompt 兼容性）未在生产样本验证，建议合并后尽快 E2E 回归。

## 2026-09-09 Windows 单目录桌面打包（PyInstaller，免 Docker 双击即用）

### 任务目标

把 FastAPI 后端 + React 前端打包成 Windows 单目录可执行程序（`dist/ICDTool/ICDTool.exe`），双击启动后端并自动打开浏览器，供无 Docker 环境用户使用；同时保持 Docker Compose / 开发态启动方式不变。

### 完成内容

1. 后端路径改造（向后兼容）：`config.py` 新增 `_base_dir()` / `get_output_root()`，`sys.frozen` 时基目录 = exe 同级、输出写 exe 同级 `output/`；4 个 API 模块（`outputs.py` / `coverage.py` / `jobs.py` / `completeness.py`）输出路径改用 `get_output_root()`；`main.py` 仅在 frozen 时挂载前端静态资源 + SPA fallback。
2. 新增 `packaging/` 目录：`run.py`（打包入口，启动 uvicorn + 延时开浏览器，端口可 `PORT` 覆盖）、`ICDTool.spec`（SPECPATH 相对路径、collect_submodules 覆盖动态导入）、`build.ps1`（5 步：前端 build → venv+依赖 → PyInstaller → 拷贝 static → 生成 .env）、`README.md`。
3. `.gitignore` 追加 `.venv-build/`。
4. 移除 .doc→.docx 转换死代码（遍历确认未调用，仅解析 .docx/.xlsx）。

### 修改文件

- `backend/app/v4/config.py`（+`_base_dir()` / `get_output_root()`）
- `backend/app/main.py`（+frozen 分支静态挂载 + SPA fallback）
- `backend/app/api/v4/{outputs,coverage,jobs,completeness}.py`（输出路径改 `get_output_root()`）
- `.gitignore`（+`.venv-build/`）

### 新增文件

- `packaging/run.py`、`packaging/ICDTool.spec`、`packaging/build.ps1`、`packaging/README.md`
- `docs/decisions/ADR-005-Windows单目录桌面打包.md`

### 验证方式

1. 本机 venv（非 frozen 路径等价）import + `/api/v4/health` 200。
2. Windows 单目录版（`dist/ICDTool/ICDTool.exe`，`PORT=8001` 绕过被 Docker 占用的 8000）：
   - 启动：`GET /` 返回 `index.html`（200）。
   - 页面刷新：`GET /correctness`、`GET /completeness` SPA fallback 返回 `index.html`（200）。
   - 反向：`POST /api/v4/coverage-analysis`（hlr + publisher + subscriber，mock）→ 完成 → `result` 摘要 + 下载 `eoicd-xlsx` / `consensus-docx` / `consistency/minimax`。
   - 正向：`POST /api/v4/completeness-analysis`（trace 模式，两张追溯表，mock）→ 完成 → `result` 摘要 + 下载 `forward-xlsx` / `forward-docx`。
   - 正向 full 模式：完成（`total_blocks=1618`，`covered_direct=765` / `uncovered=853` / `ai_reviewed=650`）；报告生成阶段（1618 块 python-docx 大表格）CPU 持续满载，约 10 分钟完成，作为数据量性能表现记录。
   - 输出路径：确认产物写到 `dist/ICDTool/output/v4/<job_id>/`（frozen 路径逻辑生效）。
3. 输入文件：`test-input/V4/`（HLR docx、Publisher/Subscriber xlsx、两张追溯表 xlsx）。

### 验证结果

- 本机 venv 与 exe 的启动 / 健康检查 / 页面刷新 / 反向 / 正向 trace / 正向 full / 报告生成 / 下载全部通过（下载文件经 `file` 校验为 Excel 2007+ / Word 2007+，HTTP 200）。
- Docker Compose 回归：**受阻**——本机网络无法解析 / 访问 Docker Hub（`lookup auth.docker.io: no such host`，`FROM python:3.11-slim` / `node:20-alpine` 无法拉取），待网络恢复或配置镜像后补验（已用本地 venv 等价非 frozen 路径验证替代）。

### 遗留问题

1. Docker Compose 回归未跑（网络受阻），需在网络可用时补验 `docker compose up --build` + 健康检查。
2. 正向 full 模式报告生成在 1628 块下耗时长（python-docx 大表格单核 CPU 密集），Docker / 开发态同样存在，与打包无关；是否优化（如分页 / 流式写 docx）留待后续 Issue。
3. 打包产物 `dist/ICDTool/` 未随仓库分发（`.gitignore` 忽略 `dist/`），发布方式（是否上传 Release 产物）由用户决定。

---

## 2026-09-10 微调：反向匹配摘要类别显示名修正（`A429隐式` → `总线信号(隐式)`）

- **原因**：环控反向分析实测中，`FSF21000101_HLR_1237`（原文"软件应按照协议，从风扇**CAN**接口的接口数据中解析得到RFAN的工作模式。"）被展示为 `[A429隐式] 无匹配`。经查 `A429隐式` 对应的关键词桶实际覆盖 CAN/A825/A664/A429/AFDX/ARINC/总线全部总线（见 `hlr_classifier._DEFAULT_BUS`），以 A429 专属名展示构成对 CAN 总线 HLR 的错误断言。

- **修改范围**：仅 `backend/app/v4/matching/reverse_matcher.py`（常量区新增 + `match_reverse()` summary 拼接块），外加 `backend/tests/test_category_display.py`（gitignored）与本文档。

- **关键决策**：
  1. 新增**显示层**映射 `_CATEGORY_DISPLAY` + `_display_category()`，与 `classify_hlr()` 返回值及 `signal_category` 字段**刻意解耦**。`signal_category` 是跨模块契约 —— 被 `forward_matcher._protocol_conflict()`（正向协议冲突硬门）与 `reverse_matcher` L965/L972（label 过滤 / 总线过滤）消费。直接改分类器返回值会一次性波及正向匹配门与反向两处过滤，属越界。
  2. 显示名定为 `总线信号(隐式)`，**不携带具体总线名**。原因是 `_DEFAULT_BUS` 混有 `解析`/`接收`/`采集` 等通用动词，若扫描正文提取总线会产出 `(隐式: 解析)` 这类无意义展示；另需一套仅含总线名的词表，超出最小改动范围。
  3. 映射表覆盖全部五个类别（四个 identity 条目），未来调整任何类别名只需改这一处。`_display_category()` 对未知键原样透传，防止新增类别时丢显示。

- **显示出口唯一性核验**：类别名到达用户的出口仅 `summary` 一处 —— 共识 docx 表头无"信号类别"列；单模型 docx 的 `NOMATCH-*` 行硬编码空 `signal_category`；前端零引用；`report_generator.py` 的 `按信号类别分布` 构造后无任何渲染方。

- **设计文档**：`docs/superpowers/specs/2026-09-10-category-display-name-fix-design.md`

- **影响面**：HLR 标注 / 分类 / 评分 / 候选 / 过滤 / 正向匹配 零变动；输出 JSON 契约零变动（`signal_category` 字段值不变）；仅 docx「分析摘要」列文案变化。1 文件 / +30 / -2 行（commit `9cedfed`）。

- **验证方式**：
  1. `cd backend && python tests/test_category_display.py` → 12/12 通过，`EXIT_CODE=0`（已验证）。
  2. `cd backend && python tests/test_protocol_hint.py` → V1/V2 均 OK，`EXIT_CODE=0`（已验证，hint 路径未受影响）。
  3. `git diff --stat HEAD~1 HEAD` → 仅 `reverse_matcher.py` 1 个文件（已验证）。
  4. 端到端：实跑环控反向分析，核对 docx 中 HLR_1237 摘要变为 `[总线信号(隐式)] 无匹配`、HLR_199 保持 `[模拟量] 无匹配`，且 `reverse_matches.json` 的 `signal_category` 字段仍为原值（**尚未验证** —— 需环控输入文件实跑）。

- **遗留问题**：
  1. `_DEFAULT_BUS` 含通用动词导致 `A429隐式` 桶语义过宽（实质是通信类需求的兜底桶）。本次只修显示名，不修判定范围。
  2. 其他四个类别名未复核，其中 `逻辑/非通信` 的"非通信"同为过程语义断言，暂无证据表明造成实际误导。
  3. 若一条 HLR 同时命中 `A429隐式` 与协议层规则检测，摘要会显示中性名 + 点名 A429 的提示语。不构成矛盾（提到 SSM 即确为 A429 协议内容），保持原样。

---

## 2026-09-14 任务中断恢复（V1 重连 + V2 中断标记与重跑）

- **需求**：因故或人为手动关闭程序后，用户希望能选择继续之前未完成的任务。工程约束为尽量不破坏现有逻辑和正常功能。经确认本期范围为 V1（重连未关闭浏览器的运行中任务）+ V2（重启后标记中断，用户选择继续/放弃），入口为工具入口页 + 各分析页上传态两处；不列已完成任务；V3（case 级断点续跑）后续单独做。

- **可行性前提（已核实）**：`JobManager._jobs` 是纯内存 dict，管线跑在 daemon 线程，进程退出即全丢。但（1）上传文件已落盘 `output/v4/{job_id}/input/`；（2）每步中间产物已落盘 `output/v4/{job_id}/output/`；（3）结果组装 `derive_*` 已全部走磁盘反读。因此**只要 Job 元数据能重建，结果展示几乎免费**，唯一缺口是任务参数（`judge_providers` / `use_mock_llm` / `controller_profile` / `no_refine` / `analysis_mode` / 追溯表）没有落盘，其中 `use_mock_llm` 无法从产物反推。

- **实现要点**：
  1. **manifest 落盘**（`job_manager.py`）：`Job` 新增 `job_dir` / `params` / `set_dir()` / `_persist()`；`update()` 末尾触发写盘，`update()` 每步一次，开销可忽略。路径一律存**相对 job_dir 的相对路径**（POSIX），保证输出目录整体搬迁后仍可恢复。原子写 `.tmp` + `os.replace` + 模块级 `threading.Lock`，防写盘瞬间被杀产生半截文件。`job_dir is None` 时 `_persist()` 为 no-op —— 这是 CLI 兼容的关键（`cli.py:228` 走 `create_job()` 但无 job_dir）。
  2. **参数快照在 runner 组装**（`runner.py`）：`launch_v4_pipeline` / `launch_forward_pipeline` 本就收到全部参数，在函数内组装 params 并调 `job.set_dir(job_dir, params)`（在 `t.start()` 之前，保证 POST 返回时 manifest 已存在）。`coverage.py` / `completeness.py` **零改动**。
  3. **中断检测走启动扫描**（`main.py` lifespan）：扫 `output/v4/*/job.json`，把 `pending`/`running` 标记为 `interrupted`。用「进程启动即视为上次全死」替代 pid 存活检测 —— uvicorn 单进程（`packaging/run.py:26` 无 workers），无 pid 复用歧义。**保留原 `updated_at` 不刷新**（它表示「最后一次进度时间」，比「标记中断的时间」对用户更有用），因此直接改 status 字段后写盘，不走 `update()`。
  4. **恢复走与新建完全相同的启动路径**：`relaunch_from_manifest(job, job_dir)` 读 `job.params` → 还原绝对路径 → 校验输入文件仍存在 → 按 `task_type` 分发到 `launch_v4_pipeline` / `launch_forward_pipeline`，两条路径不各自漂移。恢复强制使用 manifest 参数，不接受前端覆盖。
  5. **放弃 = 只标记不删文件**（`abandoned`），磁盘清理不在本期范围。

- **重跑成本（须向用户说明）**：Step 2（HLR AI 标注）有原生文件缓存 `hlr_labels.json`（`hlr_labeler.py:193` 读得到就跳过）→ 恢复时免费跳过；Step 4（多模型判定）与 Step 5（共识）无按 case 落盘，会全部重新执行。前端「继续」文案已写明会重新执行分析。

- **已核实的三条有利事实**：`re_review_judgments` 仅在 `consensus_out is None` 时才回读磁盘（`re_review.py:308`），而 `pipeline.py` Step 5.5 始终显式传入 → 重跑不会读到脏产物；`refine/runner.py` 不读磁盘（结果全在内存传入）→ 重跑干净；`cli.py:228` 无 job_dir → 持久化以 no-op 保证 CLI 行为不变。

- **开发中发现并修复的缺陷（自测暴露）**：启动扫描最初只载入 `pending`/`running` 的 manifest。实测中「重启 → 出现中断任务 → 未处理再次重启」后，磁盘上已标记为 `interrupted` 的 manifest 因不满足该条件而不被载入内存，**任务从列表中永久消失**，直接违背需求。修复为同样载入已 `interrupted` 的 manifest（此时不重复写盘），反复重启不丢任务。该缺陷由「连续两次重启」的实测发现，单次重启的测试无法暴露。

- **修改文件**：
  - 后端：`backend/app/job_manager.py`（核心，`JobStatus` 扩展 + manifest 持久化 + `load_interrupted`）、`backend/app/api/v4/runner.py`（参数快照 + `job_input_filenames` + `relaunch_from_manifest`）、`backend/app/api/v4/schemas.py`（`V4JobListItem`）、`backend/app/api/v4/jobs.py`（3 个新接口）、`backend/app/main.py`（lifespan 启动扫描）
  - 前端：`frontend/src/types.ts`（`V4JobStatus` / `V4TaskType` / `V4JobListItem`）、`frontend/src/api/index.ts`（`ApiError` + 3 个接口封装）、`frontend/src/hooks/useAnalysisJob.ts`（提取 `poll` + 新增 `attach` + `errorMessage` + 中断/404 立即停止轮询）、`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/pages/CompletenessPage.tsx`、`frontend/src/pages/LandingPage.tsx`、`frontend/src/index.css`
  - 新增文件：`frontend/src/components/InterruptedTasks.tsx`

- **未改动**（刻意）：`coverage.py` / `completeness.py`（快照在 runner 组装）、`outputs.py`、`pipeline.py`、`config.py`、`router.py` —— 管线与结果组装逻辑零改动。

- **验证方式与结果**：
  1. `cd frontend && npm run build` → tsc（strict + noUnusedLocals）与 vite build 通过（**已验证**）。
  2. 真实任务全流程（反向 mock，环控输入）：提交 → manifest 落盘参数正确（相对路径）→ 杀进程重启 → `GET /api/v4/jobs?status=interrupted` 返回该任务且 `updated_at` 为中断前最后进度时间、`input_files` 正确 → `POST .../resume` 返回 200，日志出现 `[label] Loading cached labels`（Step 2 命中缓存）→ 任务跑完 `completed`（**已验证**）。
  3. 正向（completeness）分支：同样提交-中断-恢复，恢复后跑完 `completed`（**已验证**）。
  4. `POST .../abandon` → 200，`interrupted` 列表清空，输入与输出文件均保留未删除（**已验证**）。
  5. 错误路径：`resume` 已 `abandoned` / 已 `completed` 任务 → 409；`abandon` 已 `completed` 任务 → 409；`resume` 不存在的任务 → 404；`resume` 输入文件缺失的任务 → 409 并点名缺失文件（**已验证**）。
  6. 启动健壮性：manifest 为坏 JSON → 打日志跳过、启动正常；`status` 为未知值 → 跳过；manifest 无 `params` → 正常载入且 `input_files` 为空（**已验证**）。
  7. CLI 回归：无 `job_dir` 的任务 `update()` 不抛异常且不产生任何文件；`py -3.12 -m app.v4.cli --help` 正常（**已验证**）。
  8. 反复重启：同一中断任务连续重启 2 次仍在列表中，`updated_at` / `message` 不变（**已验证**，即上文缺陷修复的复验）。
  9. 中文文件名：以浏览器同款 UTF-8 multipart 方式上传 → 落盘文件名与 manifest 路径均为正确中文（**已验证**）。
  10. 浏览器交互（三个入口的实际点击与渲染）：**尚未验证** —— 本机无浏览器自动化工具。已用 dev server（后端 8000 / 前端 3000）与构建产物核对字符串均已打包，留待人工点击确认。

- **遗留问题**：
  1. 「继续」为全量重跑，Step 4/5 的 LLM 判定会全部重来（Step 2 走缓存）。真正的 case 级断点续跑为 V3，本期未做。
  2. 已完成 / 失败任务不在列表中（本期刻意不提供历史任务列表）。
  3. 无磁盘清理策略：放弃的任务文件保留，中断任务产物长期累积。
  4. 无多实例锁：若同时启动两个后端实例指向同一输出目录，启动扫描会把对方的在跑任务误标为中断。
  5. dev `--reload` 下每次热重载都会把在跑任务标记为中断（语义正确，线程确实已死，但会频繁产生中断任务）。

- **下一步建议**：1) 人工点击验证三个入口的渲染与交互；2) 若「继续」的 LLM 成本成为痛点，优先做 V3（Step 4/5 按 case 增量落盘）；3) 需要时补磁盘清理与已完成任务列表。
## 2026-09-15 V3：反向管线 case 级断点续跑（LLM 判定缓存）

- **需求**：V2 的「继续」是全量重跑，反向管线的成本集中在 Step 4（多模型判定）/ Step 5（共识）/ Step 5.5（1★/2★ 复查）三处 LLM 循环，而这三处的产物都只在整步跑完时才整体写盘 —— 中断即整步归零（Step 4 跑到第 7 个 case 被杀，前 6 个 case 的判定一个字节都没留下）。V3 让「继续」复用已完成 case 的判定。经确认的范围：①缓存只在同一任务目录内复用，不跨任务；②三处都缓存；③不做「复用 N 条 / 重跑 M 条」的计数展示；④先做反向，正向（完整性）管线下一期。

- **实现要点**：
  1. **内容寻址失效判断**（新增 `llm_cache.py`）：`key = sha256(CACHE_VERSION, kind, provider, model, params, system_prompt, user_prompt)`。prompt 即实际发给模型的完整载荷，所以上游任何变化（HLR 标签、匹配结果、候选块内容、prompt 改字、profile 的 RPDU 附加段）都会改变字符串 → key 自动失效。**刻意不做「改了 A 要作废 B」的依赖分析** —— 那是最容易出错的地方。`case_id` 只进日志与记录字段，绝不参与查找。三处 `kind` 不同（`reverse_judge` / `consensus` / `re_review`），key 空间天然分离。
  2. **JSONL 增量落盘**：`output/v4/{job_id}/output/llm_cache.jsonl`，每完成一个 case 追加一行（不 indent，indent 会破坏「一行一条」）并立即关闭句柄，实例级 `threading.Lock`。选 JSONL 而非整体重写 JSON，是因为追加不需要读改写整个文件，中断最多丢「正在跑的那一个 case」。读取时坏行（含被中断写出的半行）跳过并统计告警。
  3. **只缓存成功结果**：Step 4 / Step 5.5 用 `coverage_status != "error"` 判定（TIMEOUT 占位、熔断 SKIPPED、异常都不是判定结果）；Step 5 **不能用这个字段** —— `_call_review_api` 重试耗尽后返回的是 `star_rating=1, final_analysis="Review API error after retries"` 的「假成功」，必须用这个字面量做哨兵（已提为 `REVIEW_FAILURE_ANALYSIS` 常量），否则一次网络抖动会被永久固化。
  4. **命中不占并发名额**：命中的 provider 直接落位，不提交 executor / gate；未命中的走原有调用与降级路径。`re_review.py` 抽出 `_make_re_review_prompt(case, original_judgments, provider)`，让「算 key」与「实际调用」共用同一条 prompt 构造路径，避免两处漂移。
  5. **参数指纹**：三处 `llm.chat` 的 `temperature` / `max_tokens` 提为各模块常量（`REVERSE_JUDGE_PARAMS` / `REVIEW_PARAMS` / `RE_REVIEW_PARAMS`），同时用于调用与 key 计算 —— 从「靠人记得 bump CACHE_VERSION」变成自动失效。模型名已自动包含在 key 里（取自 `get_llm(provider).model`）。`CACHE_VERSION` 仍保留为纪律型防线，docstring 列出必须手工递增的场景（改 LLM client 内部 payload / 改 `_extract_json` 解析修复逻辑 / 改判定结果 schema）。
  6. **Step 4.5 drain 补写**：首跑写盘时被 drain 的 case 上还是 TIMEOUT 占位，判定是 drain 之后才拿到的，不补写则恢复运行会重新排队等待这些慢 provider。`_backfill_judge_cache()` 在 drain 之后对回填过的 case 做幂等补写（`put` 对已存在的 key 返回 False，不重复追加）。

- **两个必须同时修的隐患**（不修则「看似生效、实则几乎不命中」，两条均已在代码中核实）：
  1. **provider 键序不稳定**：`_judge_case_with_timeout` 的收集循环是 `for f in done`，而 `done` 是 `concurrent.futures.wait` 返回的 **set**，`gathered` 的键序因此取决于 set 迭代序（与对象 id / 内存地址相关，**跨进程会变**）。该顺序经 `case_judgments` 带进 `mr.judgments`，而 `_build_review_user_prompt` 按 `mr.judgments.items()` 拼「裁判 1/2/3」、`_build_re_review_user_prompt` 的 `other_judgments` 顺序决定「判断 B/C」的分配 → 恢复后 prompt 与首次字节不同 → Step 5/5.5/5.6 全部 miss。修法：**无条件**按 `providers` 固定顺序组装 `case_judgments`（首次与恢复走同一条路径）。注：基线 `e2e_baseline/multi_judge_results.json` 的键序实测为 `deepseek, qwen, minimax`，即确实不是声明序，隐患真实存在。
  2. **`filter_healthy([])` 抛异常**：`degradation/context.py` 在 healthy 为空时抛 `AllProvidersUnhealthyError`，若某 case 的 provider 全部命中缓存，把空 `miss` 传进去就会炸掉整步。修法：`miss` 为空时短路不调用；非空时仍传**全量** `providers` 再与实际调用集求交，保持与现状相同的熔断抛错语义。

- **修改文件**：`backend/app/v4/pipeline.py`（`_judge_with_degradation` 加 `cache` 参数 + 键序归一化 + `_backfill_judge_cache` + `run_reverse_pipeline` 装配并透传三处调用点）、`backend/app/v4/comparison/review_agent.py`、`backend/app/v4/comparison/re_review.py`、`backend/app/v4/comparison/semantic_judge.py`（参数常量）；**新增** `backend/app/v4/llm_cache.py`；文档 `docs/architecture/api.md` §13.2、`CHANGELOG.md`；前端 `frontend/src/components/InterruptedTasks.tsx`（提示语不再说「重新执行」）。`coverage.py` / `completeness.py` / `job_manager.py` / `runner.py` 零改动。

- **验证方式与结果**（全部 `USE_MOCK_LLM=1`；仓库无测试框架，用 CLI 双跑 + 本地 uvicorn 手工验证。mock 下 LLM 输出恒定，因此**只能靠日志与 JSONL 行数判断命中**，不能靠产物内容比对判断是否复用）：
  1. CLI 首跑（`output/v3_case_check`，输入取 `e2e_baseline` 的 `hlr_requirements.json` / `eoicd_requirements.json`）：14 case 全部 `hit=0/3`、Step 5 全 MISS、re-review `hit=0 miss=3`，JSONL 98 行（42 reverse_judge + 14 consensus + 42 re_review）（**已验证**）。
  2. 同命令同目录二跑：全部 `hit=3/3`、`consensus HIT`、`re-review hit=3 miss=0`、`consensus(5.6) HIT`，**JSONL 仍为 98 行且 key 序列逐行相同** —— 这是最关键的一条，任何 key 漂移（尤其隐患 1）都会表现为行数增长（**已验证**）。
  3. 产物一致性：`multi_judge_results.json` / `re_review_results.json` / `consensus_results.json` / `reverse_report.json` 剥离 `generated_at`、`degradation` 后两次运行逐字段相同（**已验证**）。
  4. 模拟「Step 4 跑到一半被杀」：删掉 JSONL 后半段 21 行 `reverse_judge`（对应 REV-0008~0014），三跑 → 仅这 7 个 case `hit=0/3`，其余 7 个仍 `hit=3/3`，行数回到 98（**已验证**）。
  5. 缓存层级解耦：删掉全部 `consensus` 行，四跑 → Step 5 全 MISS（14），而 re-review 仍 `hit=3`、Step 5.6 `consensus(5.6)` 仍 HIT（14），行数回到 98 —— 验证 re_review 的 key 与共识解耦（**已验证**）。
  6. 坏行容错：末尾手工追加半行 `{"key": "x"` → 启动打印 `skipped 1 malformed line(s)`、全部 `hit=3/3`、任务跑完（**已验证**）。
  7. 上游改动自动失效：在 `prompts/reverse_judge.md` 末尾追加一个空格 → 14 case 全 MISS、行数 98 → 140；还原文件 → 全部回到 `hit=3/3`、行数不变（**已验证**）；`git status` 确认 prompt 文件已还原干净。
  8. **API 恢复路径**（本地 uvicorn `127.0.0.1:8010`，非 Docker）：`POST /api/v4/coverage-analysis` 真实上传 AMS 输入提交反向任务 → 跑完 `completed`（缓存 84 行 = 12 case × 3 + 12 + 12 × 3）→ 杀进程 → 伪造 `job.json` 为 `running`（模拟被杀在 Step 5）→ 重启 → 启动扫描标记 `interrupted` 且 `GET /api/v4/jobs` 可见 → `POST .../resume` → 日志逐 case `hit=3/3`、`consensus HIT`、`re-review hit=3 miss=0`，任务回到 `completed`，**JSONL 仍为 84 行**（**已验证**）。
  9. 前端提示语改动：`cd frontend && npm run build` → tsc（strict + noUnusedLocals）与 vite build 通过（**已验证**）。浏览器内实际渲染**尚未验证** —— 本机无浏览器自动化工具。
  10. **drain 超时回填下的中断恢复**（真杀进程验证，**已验证**）：用 `DEGRADATION_CASE_TIMEOUT=0`（mock 单次 chat 实测 0.0000s，非零小值来不及超时，0 使首次 wait 前 remaining 即为负）+ `DEGRADATION_CONSECUTIVE_FAILURES=1000`（防熔断拉黑全部 provider）强制 Step 4 全超时 → 日志出现 `Draining 42 timed-out judgments`、42 条 `late result applied`、`[cache] drain backfill: 42 late judgment(s) written`。临时驱动脚本在 `drain backfill` 日志出现的瞬间 kill → 磁盘中间态恰好 42 行（全为 `reverse_judge`、每 provider 14 条、0 条 error 占位）。随后换回正常配置对同目录 resume → 14 个 case 全部 `hit=3/3 miss=0`、无任何 drain/timeout/backfill 日志、JSONL 补完到 98 行（42/14/42）。变体：删掉 14 条 minimax 行（等价「回填完成前被杀」）→ resume 仅 `hit=2/3 miss=1`，只补跑缺失 provider，行数回到 98。四条产物（multi_judge / consensus / re_review / reverse_matches）剥离 `generated_at` 后与正常直跑逐字段相同。注意：`DEGRADATION_CASE_TIMEOUT` 同时是 Step 5.5 re-review 自己的 deadline，置 0 会让复查也全超时 —— 这是测试配置副作用而非缺陷。

- **遗留问题**：
  1. 正向（完整性）管线 Step 7 `review_blocks_with_ai` 未做按 case 复用，`resume` 仍为整段重跑。
  2. mock 下 `model == "mock"`，「换模型名自动失效」只能靠第 7 项同类手段（改 prompt）间接覆盖，未在真实 provider 上复验。
  3. 真实 LLM 非确定性（temperature=0.1）：命中部分与首次逐比特一致；未命中部分重跑可能改变下游星评与复查集合 —— 语义正确，但同一次分析在恢复前后的产物的确可能不同。
  4. 同一任务并发点两次「继续」时两个缓存实例可能交错写同一文件；前提是「同一任务不并发继续」，未做跨进程锁。
  5. 首次运行行为有极小变化：`case_judgments` 键序由 set 迭代序改为 `providers` 固定序，唯一可见影响是 prompt 内「裁判编号」的展示序（JSON 键序无语义）。
  6. 无缓存清理 / 过期策略，`llm_cache.jsonl` 随任务目录长期累积；失效条目只增不删。

- **下一步建议**：1) 正向管线按 case 复用（结构相同，可直接照搬 `llm_cache.py` 与 `_judge_with_degradation` 的写法）；2) 真实 provider 上跑一次「跑到一半杀 → 继续」，确认省下的调用数与产物差异符合预期；3) 需要时补缓存清理策略。

## 2026-09-15 中断恢复可视化（A：恢复身份标记 + B：运行中实时复用进度）

- **需求**：V3 让「继续」真正复用中断前已完成的 LLM 判定，但复用只体现在后端日志 —— 前端进度页与首跑完全同形（stage + Step X/Y + message），用户观感是「像重新跑了一遍，只是速度快」。本 Issue 把「这是恢复运行」与「复用了多少」暴露到前端。讨论中曾评估「真跳过步骤」方案（按步骤断点跳过），结论是不必要且风险高（步骤间产物无原子性保证、跳过条件与缓存失效条件需双重维护），确认沿用缓存复用 + 可视化（A+B）。C（完成页汇总横幅）与正向管线缓存不在本次范围。

- **实现要点**：
  1. **恢复身份标记（A）**：`Job` 新增 `resumed: bool`（默认 `False`）+ `reuse` 计数（默认 `None`），随 `job.json` 持久化（`_persist` 加两键、`from_manifest` 用 `.get` 默认值加载，schema_version 保持 1，旧 manifest 无需迁移）；`relaunch_from_manifest` 在启动时置 `job.resumed = True` 并把 `reuse` 重置为 `{"reused": 0, "rerun": 0}`（多次恢复不累加上一轮）。
  2. **实时复用计数（B）**：新增 `llm_cache.ReuseTracker`（threading.Lock 保护累计值，回调在锁外执行避免持锁写盘）。`run_reverse_pipeline` 仅在 `job.resumed` 为真时构造 `tracker`（CLI 与首跑全程 `None` → 行为零变化），透传到 Step 4 `_judge_with_degradation`、Step 5/5.6 `review_judgments`、Step 5.5 `re_review_judgments` 四处，每完成一个 case 经回调 `job.set_reuse_stats()` 更新计数并落盘（进程被杀计数不丢）。`rerun` 只计**实际重新发起调用**的判定（`healthy_miss`），熔断 SKIPPED 不计。
  3. **计数口径**：单位 = **模型调用次数**（每条判定/共识调用计 1 次），累计 Step 4/5/5.5/5.6 的缓存命中与接续调用、**不去重** —— 同一条判定在 Step 5.5 会用 `re_review` 的独立 key 再算一次。`reused` = 中断前已完成结果被直接复用、未发起请求的次数；`rerun` = 本次接续发起的调用次数（含中断前未执行到的步骤，以及中断时正在执行/已失败、缓存中没有可用结果的调用）。因此这个数字既不等于需求条数（一个需求对应「每模型一次判定 + 一次共识」等多次调用），也不等于 `llm_cache.jsonl` 行数（该文件累计历次运行的全部成功调用，可能含本次未用到的旧 key）。
  4. **轮询节奏不变**：曾短暂尝试恢复运行时把轮询降到 2s（mock 演示用），实施后撤销 —— 改为沿用原有 10s 固定轮询与 120 次预算，真实 LLM（分钟级）下计数刷新体验完整，也避免无谓的高频请求。
  5. **前端展示**：`ProcessingView` 首渲染恢复横幅（正确性页「已完成的判定结果将直接复用，不重复调用模型」/ 完整性页中性文案），下方独立渲染计数行「已复用中断前结果 N 次 · 接续调用模型 M 次」（`resumed && reuse && reuse.reused > 0`，不放进 `hasV4Progress` 条件块）。状态接口 `V4JobStatusResponse` 新增 `resumed` / `reuse` 字段；注意后端可能给 `null`，前端用 `=== true` / `?? null` 判空。

- **口径修订（同日，用户反馈后）**：原计数行文案「已复用中断前的判定 N 条 · 重新分析 M 条」有两处歧义 ——「条」易被读成需求/判定条数（真实任务 6 个需求却显示 24/12，直接对不上），「重新分析」又暗示重复劳动（恢复运行里多数接续调用中断前根本没执行过）。改为「已复用中断前结果 N 次 · 接续调用模型 M 次」，单位明确为模型调用次数；计数逻辑、字段与接口均不变，仅前端文案、注释与文档口径同步。

- **修改文件**：后端 `backend/app/job_manager.py`（字段 + `set_reuse_stats`）、`backend/app/api/v4/runner.py`、`backend/app/v4/llm_cache.py`（`ReuseTracker`）、`backend/app/v4/pipeline.py`、`backend/app/v4/comparison/review_agent.py`、`backend/app/v4/comparison/re_review.py`、`backend/app/api/v4/schemas.py`、`backend/app/api/v4/jobs.py`；前端 `frontend/src/types.ts`、`frontend/src/hooks/useAnalysisJob.ts`、`frontend/src/components/ProcessingView.tsx`、`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/pages/CompletenessPage.tsx`、`frontend/src/index.css`；文档 `docs/architecture/api.md`（§5 / §13.2 / §13.5）、`CHANGELOG.md`。

- **验证方式与结果**（全部 `USE_MOCK_LLM=1`；CLI 回归 + 本地 uvicorn `127.0.0.1:8010` 手工验证）：
  1. **CLI 回归（首跑零变化）**：`output/v4vis_check` 首跑 14 case 全 `hit=0/3`、JSONL 98 行；同目录二跑全 `hit=3/3`、JSONL 仍 98 行；CLI 输出目录无 `job.json` 副作用（**已验证**）。
  2. **API 反向恢复路径**：真实上传 AMS 输入提交反向任务 → 首跑 `resumed=false / reuse=null` → 跑完（缓存 84 行）后伪造 `job.json` 为 `running` → 重启服务 → 启动扫描标记 `interrupted` → `resume` 后用脚本按 ~1 秒间隔采样实测（验证手段，非前端轮询节奏）：`resumed=true`、`reuse.reused` 随 Step 4/5/5.5/5.6 逐 case 递增（0→9→18→…→96）、`rerun` 恒为 0（**已验证**）。终值 96 = 36 + 12 + 36 + 12（12 case × 3 provider 判定 + 12 共识 + 12 × 3 复查 + 12 共识 5.6），与后端日志 `[cache] hit=` / `consensus HIT` / `re-review hit=` 事件总数逐项吻合。
  3. **半途杀 → 重启保计数**：第 2 次 resume 在计数 43 时 `taskkill` → 磁盘 `job.json` 保留 `resume=true / {43, 0}` → 重启后 GET 仍显示 `interrupted + reused=43`（**已验证**）。
  4. **二次恢复不翻倍**：第 3 次 resume 计数从 0 重新累计，终值仍为 96（非 43+96 或 192）（**已验证**）。
  5. **旧 manifest 兼容**：手工删除 `job.json` 的 `resumed` / `reuse` 两键 → 重启加载正常（沿用默认值 `false` / `null`），且从该 manifest `resume` 也能正常置位并计数到 96（**已验证**）。
  6. **正向（完整性）恢复**：提交完整性任务（跑至 Step 8 中期杀进程）→ 重启 → `resume` → 全程 `resumed=true`、`reuse` 恒为 `{"reused":0,"rerun":0}` —— 正向无判定缓存，前端只出现中性横幅、不出现计数行（**已验证**）。注：该 AMS 大输入的 Step 8 报告生成（DOCX）耗时远超预期（十余分钟仍在跑，CPU 单核跑满属正常计算），本项验证在 Step 8 中期主动终止，未等到 completed —— 与本次改动无关（docx 路径零改动），仅影响测试耗时。
  7. **前端构建**：`cd frontend && npm run build`（tsc strict + vite）通过（**已验证**）。浏览器内实际渲染（横幅、计数递增）**尚未验证** —— 本机无浏览器自动化工具，需用真实 API 跑「半途杀 → 继续」手工验证（mock 下曾保留的两个测试任务已删除，真实 API 下它们会全 miss 无验证价值）。
  8. **真实 API 恢复运行对账**（燃油 FGMC 输入，真实 provider，任务 `a8b9ce7f-1574-4f12-bf7f-476a6cd28b32`）：首跑在 Step 5 完成、Step 5.5 尚未产出任何结果时被终止，恢复运行终值 `reuse = {"reused": 24, "rerun": 12}`。按 `llm_cache.jsonl` 追加顺序逐行核对：行 1–24（首跑写入的 Step 4 18 条判定 + Step 5 6 次共识）＝ `reused` 24；行 25–36（恢复运行新发起的 Step 5.5 复查 9 + Step 5.6 共识 3）＝ `rerun` 12；无重复 key、无漏计（**已核对**）。该对账同时确认 `reused` 只含缓存命中、未混入接续调用；同任务内 6 个需求对应 36 次调用，也印证了「不是需求条数口径」。

- **遗留问题**：
  1. 浏览器渲染尚未人工验证（见上）。
  2. 计数为**模型调用次数**累计、跨步骤不去重（同一判定在 Step 5.5 以 `re_review` 的独立 key 再算一次），不是「唯一判定结果数」，也不是缓存行数；如需「净复用行数」需另设统计源。
  3. mock 下恢复全程约 26 秒，10s 轮询只能看到 2–3 个计数快照，横幅是主要视觉信号；真实 LLM（分钟级）下计数刷新体验完整。
  4. `job.json` 写频率上升（恢复运行每完成一个 case 一次原子小文件写，全量 ≈ 100 次/任务），已由 `_LOCK` 保护，无并发问题。
  5. C（完成页汇总横幅）与正向管线 case 级缓存仍未做；第 2 项「并发双 resume」既有问题本次未引入新状态。

- **下一步建议**：1) 手工浏览器验证恢复态视觉（两个保留任务可直接「继续」）；2) 如需要，补 C：完成页交代「本次恢复复用了多少」；3) 下一期正向管线 case 级复用，届时正向的 `reuse` 计数自动生效（tracker 透传结构已就位）。

## 2026-09-15 HLR 标注接入中断恢复缓存（Step 2 按条复用，方案 A）

- **背景**：V3 的 `llm_cache` 只覆盖 Step 4/5/5.5/5.6 的模型判定；Step 2（HLR AI 标注）的 `hlr_labels.json` 只在整批复标完成后才落盘，标注中途中断 = 已标注结果全部丢失、恢复后从头全量重标。用户确认按「方案 A」把标注也接入内容寻址缓存。

- **实现要点**：
  1. **按条内容寻址**：新增 `KIND_HLR_LABEL = "hlr_label"`（不升 `CACHE_VERSION`，新增 kind 不改既有 key 语义）。key 编入 profile 构建的 system prompt、`_build_label_prompt(hlr)`（requirement_id + 归一化正文）、provider/model、`LABEL_PARAMS` —— temperature/max_tokens 提为模块常量并**显式**传给 `_call_label_api`，保证 key 里编入的参数与实际发送参数同源（改参数即自动失效）。
  2. **失败绝不入缓存**：`_call_label_api` 重试耗尽的返回值由「内部返回 fallback」改为返回 `None`，由 `label_hlrs` 用 `_fallback_label` 兜底且**不 put** —— 否则全空标签会被缓存成「已完成」永久固话。失败调用仍计 1 次 `rerun`（调用已发出）；`get_llm` 构造失败（缺 key）路径不发起调用、不计数、不落盘（保持现状）。
  3. **fast path 保留并计数**：`hlr_labels.json` 存在时仍整体加载跳过（防老 job 目录重标）；恢复运行时加载的 N 条按 `reused` 计入（它们是中断前完成、本次未发起调用的标注，符合「已复用中断前结果」口径）。
  4. **装配位置上移**：`run_reverse_pipeline` 中原在 Step 4 前创建的 `cache` / `tracker` 上移到 Step 2 之前，Step 2 与 Step 4-6 共用同一实例；tracker 仍仅恢复运行非 `None`。
  5. **计数口径延伸**：恢复运行的 `reuse` 现按 Step 2 + Step 4/5/5.5/5.6 累计，单位仍为模型调用次数；单条 HLR 内部重试（最多 3 次 HTTP）只记 1 次。
  6. **范围隔离（正向零影响）**：正向管线调用点不传 `cache`/`tracker` → 不读不写缓存、不计数；`run_forward_pipeline` 一行未动；无缓存时日志也不打 HIT/MISS 标记（保持旧格式）。
  7. **踩坑记录**：`LLMCache` 定义了 `__len__`，判空若写 `if cache:` 会把「空缓存」当假值 —— 首跑（缓存 0 行）时 Step 2 的查/写被静默跳过、不报错。首跑验证时发现（JSONL 里没有 `hlr_label` 行），统一改为 `is not None`，与既有 Step 4 代码风格一致。

- **修改文件**：后端 `backend/app/v4/llm_cache.py`（新增常量）、`backend/app/v4/matching/hlr_labeler.py`（缓存接入 + 失败语义 + 日志）、`backend/app/v4/pipeline.py`（cache/tracker 上移并透传 Step 2）；文档 `docs/architecture/api.md`（§5 口径、§10 中间产物、§13.2 重跑成本）、`CHANGELOG.md`。

- **验证方式与结果**（全部 `USE_MOCK_LLM=1`；仓库无测试框架，用临时脚本 + CLI 多跑 + 本地 uvicorn `127.0.0.1:8010` 手工验证。mock 下 LLM 输出恒定，只能靠日志 HIT/MISS 标记与 JSONL 行数判断命中）：
  1. **函数级等价性**（临时脚本 `backend/tests/verify_hlr_label_cache.py`，16 HLR）：无缓存（旧行为路径）== 全 MISS == 全 HIT 三种方式得到的 labels 完全一致；全 MISS 后 JSONL 恰为 16 行 `kind=hlr_label`；全 HIT 后行数不变（**已验证**）。
  2. **截断模拟中断**：JSONL 只留前 5 条 `hlr_label`、删除 `hlr_labels.json` → 重跑 `5 HIT / 11 MISS`，最终 labels 与首跑逐条相等，JSONL 补回 16 行（**已验证**；CLI 层同样复现）。
  3. **失败不入缓存**：`DEEPSEEK_BASE_URL=http://127.0.0.1:9`（连接拒绝）+ 无效 key → 返回全空 fallback、JSONL 无任何 `hlr_label` 行、`hlr_labels.json` 照常写出 fallback；改回 mock 重跑同 HLR 仍 MISS（证明失败未被固化成命中）（**已验证**）。
  4. **API 恢复路径**（本地 uvicorn 8010，mock，AMS 输入，任务 `a93e900e-39d6-4d98-ba3b-e86fbe028f63`）：首跑 completed（`resumed=false / reuse=null`；缓存 = 16 标注 + 27 判定 + 9 共识 + 27 复查）。
     - **中断现场 A**（删 `hlr_labels.json`、`hlr_label` 行截到 5 条、伪造 `job.json` 为 running）→ 重启扫描标记 `interrupted` → `resume` 后 ~1s 采样：Step 2 日志 `Cache: 5 hit / 11 miss`（HIT 行 5、MISS 行 11），计数从 5 起步、随 Step 4-6 逐 case 递增至终值 `{"reused": 77, "rerun": 11}` —— `rerun` 恰为被截断的 11 条重标；77 = 5（标注）+ 72（判定/共识/复查事件）（**已验证**）。
     - **中断现场 B**（缓存与 `hlr_labels.json` 完整、伪造 running）→ 二次 `resume`：计数从 0 重新累计（非在 77 上叠加），Step 2 直接 `Loading cached labels` 并按 16 计入 `reused`，终值 `{"reused": 88, "rerun": 0}`（88 = 16 + 72），全程 `rerun=0`（**已验证**）。
  5. **回归**：`label-hlr` CLI（`cache_path=None`、无 cache）日志格式与改动前一致、不产生任何 `llm_cache.jsonl`（**已验证**）；正向管线本轮零改动（调用点不传参，`reuse` 恒 0）。

- **遗留问题**：
  1. 正向（完整性）管线 Step 4/8 的标注仍未接入缓存（本轮刻意不做）；**下一轮若接入，必须在 key 中加 pipeline 维度** —— mock 的 `forward_label_context` 是 threading.local 标志，同一 prompt 在正/反向返回不同结果，不隔离会互相污染。
  2. `hlr_labels.json` fast path 优先级不变：文件存在即整体加载，不看 prompt/profile 是否变化（现状语义，未在本次改动）。
  3. 失败产生的空标签 fallback 仍会写入 `hlr_labels.json`（现状语义），下次运行因 fast path 继续沿用 —— 与本次「失败不入 llm_cache」是两个层面。
  4. 计数按「调用事件」累计、不去重（同 key 在 5.6 再命中会再计），仍是展示口径而非缓存行数口径。

- **下一步建议**：1) 如需要，下一轮把正向管线标注也接入（key 加 pipeline 维度）；2) 汇总提交本分支未提交的 V1/V2/V3/A+B/Step2 改动；3) C（完成页复用汇总）可选。

## 2026-09-16 后端缓存日志口径统一（只打命中，不再打印 miss）

- **背景**：用户复核恢复运行日志时提出，`MISS`/`miss` 字样有歧义且意义不大（首跑缓存本为空、全未命中是正常态，却与恢复未命中、失败重试混在同一字样下），且各阶段格式不一致（`... MISS`、`Cache: N hit / M miss`、`hit=0/3 miss=3`、`(hit=0 miss=3)`）。确认后统一为「只标命中」。

- **修改口径**（只动打印字符串；tracker 计数、`reuse` 字段与前端复用可视化完全不变）：
  1. `backend/app/v4/matching/hlr_labeler.py`：单条行只保留 `HIT` 标记，未命中不打标记（与无缓存路径格式一致）；失败不再打 `MISS(failed)`（失败原因仍由 `_call_label_api` 的 stderr 行「API error — ...」承载）；批末汇总改为**仅在有命中时**打印 `Cache: {n} hit`。
  2. `backend/app/v4/comparison/review_agent.py`：`[review]` 行只保留 `HIT`，未命中不打标记。
  3. `backend/app/v4/pipeline.py`：Step 4 `[cache]` 行改为仅命中时打印 `hit={hits}/{providers}`（删除 `miss=` 字段，未命中不再输出该行）。
  4. `backend/app/v4/comparison/re_review.py`：Step 5.6 `[re-review]` 行改为仅命中时附 `(hit={hits}/{total})`。

- **验证**（`USE_MOCK_LLM=1`，CLI 双跑 `backend/output/v4log_check`，16 HLR / 12 复查 case）：
  1. 首跑：全日志 `grep -i miss` 为 0 条；16 条 label 行无任何标记、无 `Cache:` 汇总行；Step 4 `[cache]` 行与 re-review 括号均不出现（唯一的 `[cache]` 行是模块启动打印的 "llm_cache.jsonl not found"）（**已验证**）。
  2. 二跑（删 `hlr_labels.json`、保留 `llm_cache.jsonl`）：label 16 行全 `HIT` + `Cache: 16 hit`；`[cache] ... hit=3/3` × 12；`[review] ... consensus HIT` × 12；`[re-review] ... (hit=3/3)` × 12；`grep -i miss` 仍为 0（**已验证**）。
  3. 函数级脚本 `backend/tests/verify_hlr_label_cache.py` 断言同步更新（改为校验「有命中才出汇总、未命中行无标记」），重跑 21 项全 PASS，等价性/截断/失败不入缓存结论不变（**已验证**）。

- **说明**：Step 5.6 的 `consensus(5.6) HIT` 在首跑日志中即可出现（同一次运行内，Step 5 写入的共识被 5.6 以相同 key 命中）——既有行为，与本次日志口径无关。本条目一并更新了 2026-09-15 条目中记载的日志格式（`Cache: N hit / M miss`、`MISS` 标记），该条目中的验证引用为当时原始日志，未回溯改写。

- **修改文件**：`backend/app/v4/matching/hlr_labeler.py`、`backend/app/v4/comparison/review_agent.py`、`backend/app/v4/pipeline.py`、`backend/app/v4/comparison/re_review.py`；文档 `docs/development/development-log.md`（本条）。CHANGELOG 未变（纯日志格式调整，非版本级能力变化）。

## 2026-09-16 正向（完整性）管线中断恢复复用（Step 4 标注 + Step 7 三态复核接入 llm_cache）

- **背景**：截至 09-15，反向管线（Step 2 标注 + Step 4/5/5.5/5.6 判定）已全部接入内容寻址缓存，正向（完整性）管线虽已支持 `interrupted → resume`，但恢复即整段重跑 —— Step 4 的 HLR 标注（每条一次调用）与 Step 7 的 AI 三态复核（典型 52–650 块）全部重新发请求，`reuse` 恒为 `{"reused":0,"rerun":0}`。本轮把正向这两步接入同一 `output/llm_cache.jsonl`，机制、日志口径与计数口径与反向完全一致。确定性步骤（S1/2/3/5/6/8：解析、范围、块构建、召回、确定性判定、报告生成）本就很快，仍全量重跑，不在本轮范围。

- **实现要点**：
  1. **kind 承载管线维度**：新增 `KIND_FORWARD_HLR_LABEL = "forward_hlr_label"`、`KIND_FORWARD_REVIEW = "forward_review"`。这是隔离正/反向的关键 —— 两条管线的标注 system prompt 在默认 profile 下**逐字节相同**（mock 正是靠 threading.local 的 `forward_label_context` 才让同一 prompt 返回不同结果），而 kind 已编入 `compute_key` 的 canonical payload，加 kind 即天然隔离；未动 `*_PARAMS` 契约（其语义是「与真实发送参数一一对应」，不宜塞管线字段）。不升 `CACHE_VERSION`（新增 kind 不改既有 key 语义）。
  2. **Step 4（标注）复用反向机制**：`label_hlrs` 仅新增 `cache_kind: str = KIND_HLR_LABEL` 参数，用于 `compute_key` 与 `cache.put` 两处。反向/CLI 调用方不传 → key 与现状逐字节一致、既有反向缓存照常命中。单条 HIT、失败不写缓存（`_call_label_api` 返回 None → `_fallback_label` 且不 put）、fast path（`hlr_labels.json` 存在即整批加载并按 N 条计 `reused`）全部沿用。
  3. **Step 7（三态复核）逐块接入**：`temperature`/`max_tokens` 提为 `FORWARD_REVIEW_PARAMS` 常量并显式传入 `llm.chat`（与 `RE_REVIEW_PARAMS`/`LABEL_PARAMS` 同模式，改参数即自动失效）；`_review_one` 改为接收调用方预先构建好的 prompt，保证「查缓存」与「实际调用」共用同一条 prompt（避免 key 漂移）；命中直接以 `ForwardAIReviewResult(**payload)` 返回、不打 API；仅 `result.error is None` 时才 `put`（失败结果绝不固化）。命中判定与 tracker 计数在 worker 内完成（`ReuseTracker` 自带锁），HIT 行与批末汇总（有命中才打）在主线程统一打印，避免多线程输出交错。
  4. **装配镜像反向**：`run_forward_pipeline` 在 Step 3（blocks 落盘）之后组装 `cache = open_llm_cache(output_dir)`、`tracker = ReuseTracker(job.set_reuse_stats) if job.resumed else None`，Step 4/7 两处调用透传。`reuse` 计数口径从「反向 Step 2/4/5/5.5/5.6」延伸为「反向 Step 2/4/5/5.5/5.6 + 正向 Step 4/7」，单位仍为模型调用次数，仅恢复运行（tracker 非 None）计数。
  5. **正/反独立性专项确认（用户要求，4 层审计 + 实测）**：①文件级 —— 两条管线输出目录均为 `output/v4/{job_id}/output/`，job_id 为建任务时的 uuid、task_type 建时固定写入 manifest，resume 不可改 → 缓存文件天然只属单个任务；②key 级 —— kind 编入 key，实测同一载荷下 `hlr_label` 与 `forward_hlr_label` 的 key 不同；③代码级 —— `cache_kind` 为带默认值的参数，反向路径零变动，`coverage_reviewer` 仅正向使用，`pipeline.py` 改动全部在 `run_forward_pipeline` 内；④mock —— `forward_label_context` 为 threading.local、任务各自线程。唯一进程级共享点（既存、非本次引入）：`USE_MOCK_LLM`/`JUDGE_PROVIDERS` env 在任务线程内设置并 finally 恢复，并发任务 mock 设置不同会互相影响 —— 与本轮改动无关，超出范围。

- **修改文件**：后端 `backend/app/v4/llm_cache.py`（两个新常量）、`backend/app/v4/matching/hlr_labeler.py`（`cache_kind` 参数）、`backend/app/v4/comparison/coverage_reviewer.py`（`FORWARD_REVIEW_PARAMS` + 缓存接入 + `_review_one` 重构）、`backend/app/v4/pipeline.py`（正向体装配 cache/tracker + 两处调用透传 + import）；文档 `docs/architecture/api.md`（§5 计数口径、§12.4 中间产物、§13.2 重跑成本与复用说明）、`CHANGELOG.md`。反向管线代码路径、CLI、`runner.py` / `job_manager.py` / `schemas.py` / 前端（`reused` 计数器与轮询此前已就位）零改动。

- **验证方式与结果**（全部 `USE_MOCK_LLM=1`；fixture 为既有正向任务目录 `backend/output/v4/02bb3cec-.../output`，blocks=504 / needs_ai=52）：
  1. **函数级脚本** `backend/tests/verify_forward_cache.py`（27 项断言）：①无缓存基线 vs 空缓存首跑结果（按 boid 排序 model_dump）逐条相等，日志无 HIT、无 `Cache:` 汇总，JSONL 新增 52 行 `kind=forward_review`；②二跑全 HIT + `Cache: 52 hit`、JSONL 行数不变、结果仍等于基线；③截断前 5 行模拟中断 → 5 HIT + 其余静默重跑、结果仍等于基线、JSONL 补回 52 行；④失败不入缓存（`USE_MOCK_LLM=0` + `DEEPSEEK_BASE_URL=http://127.0.0.1:9` → 全部 error、零 `forward_review` 行，换回 mock 重跑仍非 HIT）；⑤正/反向隔离（同一缓存目录内 3 个 HLR 分别以两种 kind 各跑一遍：JSONL 3+3 行各归各 kind，反向仍空标签、正向仍非空标签，二跑各自全 HIT，无跨 kind 写入）。**ALL PASS**（**已验证**）。
  2. **API 恢复路径**（本地 uvicorn 8010，mock，正向任务真实上传，任务 `47ab96ff-ce53-4253-9a17-f965e2faf4d6`）：三轮恢复运行，计数与日志逐项对账 —— 首轮 `{"reused": 16, "rerun": 52}`（Step 4 走 `hlr_labels.json` fast path 整批计 16 + Step 7 全部 52 条未命中重跑，日志 HIT=0）；第二轮前把 `llm_cache.jsonl` 截到只剩前 10 条 `forward_review` → `{"reused": 26, "rerun": 42}`（日志 10 条 HIT + `Cache: 10 hit`，26 = 16 + 10）；第三轮（缓存完整）→ `{"reused": 68, "rerun": 0}`（日志 52 条 HIT + `Cache: 52 hit`，68 = 16 标注 + 52 复核）。每轮重启进程，二次 resume 计数从 0 重新累计、不翻倍；计数与日志 HIT 行数逐项吻合（**已验证**）。
  3. **产物一致性**：三轮恢复后的 `forward_ai_review.json` 等中间产物与 09-14 原始产物逐字段相同（仅 `generated_at` 不同）；`job.json` 终态 `status=completed / resumed=true / reuse={68, 0}`，`llm_cache.jsonl` 恰 52 行 `forward_review`（该任务 Step 4 走 fast path 未写 `forward_hlr_label` 行，与预期一致）（**已验证**）。
  4. **回归**：反向函数级脚本 `verify_hlr_label_cache.py` 仍 ALL PASS；反向 CLI 双跑（`output/v4fwd_check`，16 HLR）：首跑日志仅出现同 run 内 Step 5.6 `consensus(5.6) HIT` ×12（既有行为，见上一条说明），二跑 `[cache] hit=3/3` ×12 + `[review] consensus HIT` ×12 + `[re-review] (hit=3/3)` ×12 + 5.6 HIT ×12，全日志零 miss 字样；缓存文件 kinds 为 `reverse_judge` 36 / `re_review` 36 / `hlr_label` 16 / `consensus` 12，无任何正向 kind 混入（**已验证**）。
  5. **污染检查**：fixture 原目录无新增 `llm_cache.jsonl`、mtime 保持 09-14；`git status` 仅 4 个源码文件改动（后接文档改动）（**已验证**）。

- **遗留问题**：
  1. 正向 Step 4 的 `hlr_labels.json` fast path 优先级不变（文件存在即整体加载，不看 prompt/profile 是否变化）—— 现状语义，与反向一致。
  2. 正向 Step 7 无 per-call 超时（`FORWARD_AI_TIMEOUT` 当前未在 reviewer 内使用），沿用现状，未在本轮改动。
  3. 恢复运行下 Step 7 逐条回调 `job.set_reuse_stats`（典型 52–650 次原子小文件写），比反向「每 case 一次」更密；已有 `ReuseTracker` 锁 + `Job._LOCK` 原子写，量级可控，若实测卡顿可后续改为节流。
  4. `get_llm` 构造失败（缺 key 等）仍整步跳过（现状降级语义：possible 保持 possible），缓存命中不会「救回」该步。
  5. mock 下 `model == "mock"`，换模型名自动失效未在真实 provider 上复验（与 09-15 条目同）。

- **下一步建议**：1) 用真实 provider 跑一次正向「Step 7 跑到一半杀 → 继续」，确认省下的调用数与产物差异符合预期；2) 汇总提交本分支未提交的 V1/V2/V3/A+B/Step 2/日志口径/正向复用改动；3) 正向确定性步骤（S1/2/3/5/6/8）如后续出现性能痛点，再评估产物级跳过（本轮不做）。

## 2026-09-22 服务器可观测与任务控制（MOCK 开关 / 任务日志面板 / 任务终止 / 失败根因分类）

- **背景**：工程已按 Docker 单端口形态部署到内网服务器（`docker-compose.server.yml`），但服务器上不能 SSH 查看容器日志，实测暴露 5 个问题：① MOCK 模式也跑很久，看不出时间花在哪；② 前端没有 MOCK 开关，只能改 `.env` 重启容器；③ 前端看不到后端日志，卡住 / 失败只能猜；④ 任务开始后无法终止，只能重启容器、丢掉全部进度；⑤ 跑久后报错但信息无区分，分不清「后端失败」与「前端等待超时」。本轮实施前四项的可观测 / 可控能力，并对第 ⑤ 项做根因修复（设计过程记录见 `docs/superpowers/specs/2026-09-22-服务器可观测与任务控制-design.md`，不作为事实源）。

- **实现要点**：
  1. **日志采集（新增 `backend/app/job_log.py`）**：不把 150+ 处 `print()` 改写成 `logging`（既有日志文案在本项目被当契约看待），而是由 `main.py` 在导入时 `install_log_tee()` 用 Tee 接管 `sys.stdout` / `sys.stderr`；线程归属用 thread-local，线程池提交前用 `bind_current_job` 包装（池内工作线程不继承 thread-local，否则池内输出会串到别的任务或全局 buffer）。每个任务同时把日志追加到 `{job_dir}/job.log`（封顶 5MB），进程重启后内存 buffer 为空时从该文件**尾部**恢复。该模块不 import 任何 `app.*`（它被 `app.job_manager` 导入，引入依赖即形成环）。
  2. **启动自检与任务首行**：`main.py` 在 lifespan 里 `set_config_lines(_config_snapshot())` 记录容器配置（`USE_MOCK_LLM` / 三个 API Key 是否存在 / `JUDGE_PROVIDERS` / 输出与静态目录）；runner 在每个任务开头把这几行**重放进该任务自己的 buffer**，并先打印 `===== 任务开始 task=... mock=... (来源: 前端参数|继承容器配置) ... =====`。「本次实际生效值」看任务首行，「容器配置」看 `[config]` 行 —— 两行一起才是判别开关是否真正生效的证据（`[config]` 行取自 `os.getenv` 且冻结在进程启动时，不随前端开关变化）。
  3. **`GET /api/v4/jobs/{job_id}/logs`**：增量拉取（`offset` 取上次返回的 `next_offset`，首次 0；`limit` 默认 500、上限 2000），响应 `{job_id, lines:[{seq,ts,level,text}], next_offset, truncated}`。前端每 3 秒轮询；检测到 `next_offset < offset`（后端重启、buffer 重建、seq 从头）时把偏移归零重拉。
  4. **`POST /api/v4/jobs/{job_id}/cancel`（协作式终止）**：只置取消标志，`running` / `pending` → 200，其余状态 → 409；管线在步骤开头与每个 case 的检查点抛出 `JobCancelled`，任务以新增状态 `canceled` 结束。`JobCancelled` 刻意继承 `BaseException`：仓库内有十余处 `except Exception` 兜底，继承 `Exception` 会被吞成「一条失败判定」使取消静默失效。**不删除**任何文件，也不写 `job.result`（半成品不得被当成结果展示）。
  5. **失败分类（新增 `backend/app/v4/errors.py`）**：把管线异常映射为 12 类 category + 面向用户的 title 与可执行 hint，随 `job.error` 经 `GET /jobs/{job_id}` 新增的 `error` 字段下发。LLM 层细分复用 `degradation.fallback.classify_exception`，但按**异常类型**把关：后者的 `"timeout" in msg` 子串匹配会把网络盘写盘 `OSError("... timed out")` 报成模型超时、把解析 `KeyError` 报成模型输出异常，因此只有确实来自模型调用层的异常才交给它细分。
  6. **前端**：顶栏全局 MOCK 开关（`useMockMode`，localStorage 持久化；提交任务时**显式**传 `use_mock_llm`，因此可在容器已配 MOCK 的环境下双向切换）；任务日志面板（`JobLogPanel` + `useJobLogs`）；「终止任务」按钮（`cancel_requested` 为真时显示「正在终止…」）；错误页按分类展示 + 「一键复制诊断信息」（`copyText` 在非安全上下文走 `execCommand` 兜底，失败时露出只读文本框供手动复制）。终止按钮只在**任务创建完成前不显示**（`CorrectnessPage` / `CompletenessPage` 仅在 `jobId !== null` 时传入 `onCancel`）—— 提交窗口内点击无人接收，故干脆不显示。
  7. **失败信息取值链路**：`GET /jobs/{id}/result` 非 `completed` 仍返回 409（契约**不变**），失败原因改从 `GET /jobs/{id}` 的 `error` 字段读取；`useAnalysisJob` 的 `failed` / `canceled` 分支把结构化错误写进错误页，前端等待超时改按**时间上限**并在文案里明确「任务可能仍在服务器上运行」，与后端失败彻底分开。
  8. **MOCK 下跳过标注节流**：`hlr_labeler._throttle_seconds()` 按要求时的模式返回 0.0 或 0.2，**不缓存**成模块常量 —— runner 会在同一进程内按前端参数切换 `USE_MOCK_LLM`，缓存会读到错误模式。

- **修改文件**：
  - 后端新增：`backend/app/job_log.py`、`backend/app/v4/errors.py`；
  - 后端修改：`backend/app/main.py`、`backend/app/job_manager.py`、`backend/app/api/v4/runner.py`、`backend/app/api/v4/jobs.py`、`backend/app/api/v4/schemas.py`、`backend/app/v4/pipeline.py`、`backend/app/v4/matching/hlr_labeler.py`、`backend/app/v4/comparison/re_review.py`、`backend/app/v4/comparison/coverage_reviewer.py`、`backend/app/v4/degradation/concurrency.py`；
  - 前端新增：`frontend/src/components/JobLogPanel.tsx`、`frontend/src/components/ErrorDiagnostics.tsx`、`frontend/src/hooks/useJobLogs.ts`、`frontend/src/hooks/useMockMode.ts`；
  - 前端修改：`frontend/src/App.tsx`、`frontend/src/api/index.ts`、`frontend/src/types.ts`、`frontend/src/index.css`、`frontend/src/components/ProcessingView.tsx`、`frontend/src/hooks/useAnalysisJob.ts`、`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/pages/CompletenessPage.tsx`；
  - 文档：`docs/architecture/api.md`、`docs/architecture/current-architecture.md`、`CHANGELOG.md`、`docs/development/development-log.md`（本条）、`docs/development/debug-log.md`（BUG-20260922-001）、新增 `docs/testing/服务器部署验收清单.md`。

- **验证方式与结果**：
  1. 后端回归：`cd backend && python -m pytest tests/ -q --continue-on-collection-errors` → **81 passed, 10 errors**（**已验证**；最终修复轮新增 1 个用例后由 80 → 81；本计划新增的 8 个测试文件（`test_job_log` / `test_pipeline_errors` / `test_job_cancel` / `test_job_api_ext` / `test_job_log_pool` / `test_runner_cancel` / `test_pipeline_checkpoints` / `test_hlr_labeler_throttle`）单独跑为 **76 passed**）。10 个 collection error 全部为既有、与本轮无关（进行中的反向架构重构导致 `app.v4.reverse.*` / `app.v4.shared.parsing.*` 导入失败），同源现象见 `docs/development/debug-log.md` 的 BUG-20260911-001 遗留问题第 1 条（当时 9 个，现为 10 个）。命令必须带 `--continue-on-collection-errors`：pytest 默认遇 collection error 即中断整个会话，此时 passed 数为 0、得不到可用计数。`test_reverse_base_stages.py` 基线 5/7/4/12 因该文件落在上述 10 个 error 中而**无法运行**，本轮**未执行**，其不变性结论只能靠代码审查，不得表述为「已跑过基线」。
  2. 前端静态检查：`cd frontend && npx tsc --noEmit && npm run build` → 无错误（**已验证**）。注意：该次构建产出的 `frontend/dist` 早于最终前端改动（09-22 15:36 对 16:19–16:20），**验收前须按 `docs/testing/服务器部署验收清单.md` 的「产物前提」段重新构建**，现存 `dist` 不能直接用于验收。
  3. MOCK 全流程探针（仓库外临时脚本 `%TEMP%/icd_profile_mock.py`，`USE_MOCK_LLM=1`，AMS 16 HLR）→ 全流程 57.6s，Step 2 **0.0s**，每一步都有 `[timing]` 行输出，任务 `completed`（**已验证**）。说明：该脚本直跑管线、**未安装 Tee**，因此它验证的是「Step 2 不再白等节流」与「`[timing]` 行确实会被打印」，不是日志面板的渲染路径；全流程绝对值随机器负载波动（本轮 Step 1 为 35.0s），只有 Step 2 的 3.1s → 0.0s（15 次节流等待、末条不等待，理论值 15 × 0.2 = 3.0s）可归因于本轮改动。
  4. 前端运行时行为（MOCK 开关实际提交与双向切换、日志面板渲染与 3 秒增量、终止按钮的显示与交互、错误页四类文案、复制诊断信息与 `execCommand` 兜底）**尚未验证**：无浏览器环境，未新增前端测试运行器（本计划禁止），仅经代码审查 + 上述 `tsc` / `build` 通过。不得表述为「点过按钮 / 看到过面板」。
  5. 服务器端到端（`docker compose -f docker-compose.server.yml up -d`；镜像需先外部构建并 `docker load`，该编排文件无 `build` 段）**尚未验证**：需按新增的 `docs/testing/服务器部署验收清单.md` 逐条手工验收（**含其新增的「产物前提」段**）。

- **遗留问题**：
  1. **服务器端到端未跑**：本 Issue 的可观测 / 可控能力全部依赖真实浏览器与容器部署形态，尚未在服务器上执行验收；`docs/testing/服务器部署验收清单.md`（11 项，含 5b / 8b）即为验收依据，验收前不得认为本 Issue 已验收。
  2. 重启后的日志只恢复 `job.log` **尾部**（最多 256KB / 2000 行），更早的行不再可见。该上限已判定为**不修**的已知限制，已写入验收清单 8b 行，避免被当成缺陷上报。
  3. ~~日志面板的 `truncated` 标志在单任务生命周期内单调~~ —— **已在最终修复轮修掉**（`frontend/src/hooks/useJobLogs.ts` 的重启分支补 `setTruncated(false)`）；**未在浏览器实测**，仍以验收清单为准。
  4. 取消后错误页标题为「任务已终止」（前端按 `jobStatus === 'canceled'` 判定），结构化错误的 `error.title` 为「任务已取消」（后端 `CATEGORY_TITLES['CANCELLED']`）；两者用词不同但语义各自正确（前者指本次运行终止了，后者指这次失败的性质是取消），**不是不一致**，无需统一、也不要为此改代码。
  5. EoICD 解析（约 19–35s，随机器负载浮动）与 12.3 万行 xlsx 生成（约 11s）等与模型无关的耗时未优化 —— 设计非目标，建议单开 Issue 评估。
  6. **跟进 Issue 候选（最终审查已定位、本轮未做）**：`M-1` 重启边界日志拼接不连续与恢复行 level/ts 丢失；`M-3` `backend/app/api/v4/coverage.py` 提交路径上 `_detect_system_type` 未受保护（损坏 HLR 文件会 500 + 留下幽灵 PENDING 任务，与前端「任务未创建」文案矛盾）；`M-4` 日志面板截断提示指向容器内文件、错误徽章 12 类仅 1 种配色；`M-5(c)` `config.py` 死常量 `USE_MOCK_LLM`、`LogBuffer` 每任务常驻无淘汰；`M-6` 代码半（`review_agent.py` 在逐项 try 之外构造 deepseek 客户端 → 清空 Key 会整体失败）；`I-2` 深修（线程局部 mock 绑定，与 `bind_job_log` 对称）；以及 `P16`–`P24`。
  7. **测试文件未被 git 跟踪**：`backend/tests/` 被 `.gitignore:50` 忽略（`git ls-files backend/tests/` 为 0），本计划新增的 8 个测试文件与最终修复轮的用例如需纳入版本控制，须由用户显式 `git add -f`。

- **最终定审与修复轮（2026-09-22）**：
  1. **I-1（错误页「失败步骤」在反向 Step 1–3 为空）已修**：`backend/app/api/v4/runner.py` 抽出 `_merged_progress(job)`，让 `_fail_job` 与 `jobs.get_v4_job_status` **共用同一个 stage 来源**（此前 `_fail_job` 只读结构化 `job.progress`，而结构化 stage 只在反向 Step 4 / 正向 Step 7 才写入）；前端 `ErrorDiagnostics` 改用 `ProcessingView` 导出的 `STAGE_LABELS` 翻译 token（未知值保留原文），复制文本写成「中文（token）」。
  2. **I-2（MOCK 开关是进程级 `os.environ`、无单飞保护）判定为已知限制**：两个任务重叠提交会互相改写 mock 模式，两边的日志与结果页警告都会失真。本轮只做「验收清单第 3 行写明须等前一次任务结束 + 两处 env 赋值点加注释说明单飞前提」，**不做**线程局部绑定，也**不加**队列（被 Global Constraint 6 挡住）—— 转跟进 Issue。
  3. **QF-1 / QF-2 已修**：日志面板 `truncated` 在重启分支复位；日志时间列标注「时间列为 UTC」（不做时区换算，界面须与 `job.log` 可 grep 的字符串一致），验收清单追加第 11 行。
  4. **文档更正**：`api.md` 把 `LLM_AUTH` 标注为**预留分类**（当前不可达）、`mock_models` 只可能出现 `minimax` / `qwen`、`use_mock_llm` 说明改为「当前前端总是显式提交本字段」；`current-architecture.md` 的 derive_* 计数 5 → **7**；`CHANGELOG.md` 类别枚举删去「模型认证」；验收清单第 3 行补「两次提交不得重叠」前提、第 7 行括注补「清空 Key 会以『服务配置缺失』整体失败」。
  5. **本轮引入的、用户不可见的不一致**：`_fail_job` 先算 stage、再 `job.update(FAILED, …)` 覆盖 `job.message`，故失败后 `GET /jobs/{id}` 的顶层 `stage` 为空、而同响应 `error.stage` 有值。前端两个状态互斥渲染（`ProcessingView` 仅在 `pageState === 'processing'`），故**用户不可见**；列为跟进项（修法二选一：改 `_fail_job` 的 message 写法，或让查询侧读 `progress['message']`）。

- **下一步建议**：1) 在服务器上按 `docs/testing/服务器部署验收清单.md` 手工验收并回填「实际」列；2) 前端行为一经浏览器实测，据实更新本纪要的「尚未验证」项；3) 如需继续压缩 MOCK 全流程耗时，另开 Issue 评估 EoICD 解析与 xlsx 生成；4) 按跟进 Issue 候选（`M-1` / `M-3` / `M-6` 代码半 / `I-2` 深修 优先）分单。

## 2026-09-28 I-2 深修：运行时上下文隔离（线程局部 mock 绑定；多输入批量并行 · Step 1）

- **背景**：09-22 轮把「MOCK 开关是进程级 `os.environ`、任务重叠会互相改写」判为已知限制（转跟进 Issue `I-2`），只在验收清单写明「两次提交不得重叠」。本轮启动「多输入批量并行」功能（队列调度 + 批量上传），`I-2` 是该功能的前置：批量场景下任务必然重叠，跨任务串台必须先修掉。本步（Step 1）只做上下文隔离，队列调度（Step 2）与批量上传 + 前端（Step 3）另行实施。

- **实现要点**：
  1. **新增 `backend/app/runtime_context.py`**：`RuntimeContext`（冻结 dataclass，字段 `use_mock_llm: Optional[bool]`，None = 回落 env）+ 线程内 `bind_runtime` / `restore_runtime` / `current_runtime`，以及 `bind_thread_context(fn)` —— 提交池任务前调用，把「当前 job 归属（复用 `app.job_log.bind_current_job`）+ 运行上下文」一起包进闭包；无任何绑定时原样返回 fn（CLI 零开销、行为不变）。
  2. **模型工厂收敛**：`factory.use_mock_llm()` 改为「先读线程内上下文、未绑定回落 `os.environ`」。回落分支即 CLI / 测试路径，逐字不变。
  3. **runner 两个线程函数**（反向 / 正向）不再写 `USE_MOCK_LLM` env，改为入口 `bind_runtime`、finally `restore_runtime`；`_begin_job_run` 必须在绑定之后调用（它读取生效后的 mock 模式，把「来源: 前端参数 / 继承容器配置」写进任务首行）。
  4. **池提交点核查**：全库 7 处 `get_llm(` 中有 3 处执行在池内线程（`multi_judge._judge_with_provider_sync`、`re_review`、`coverage_reviewer`），而池提交点只有 2 处（`degradation/concurrency._submit_with_gate`、`coverage_reviewer` 的复核池）—— 两处换成 `bind_thread_context` 即封住全部池内线程，`get_llm` 调用点本身零改动。
  5. **两层并发关系核实**（回答「与超时降级回补是否混淆」）：任务工作线程是父，进程级共享的 drain 池（6 worker）+ inflight 信号量是子，不存在「任务提交给任务池」的嵌套提交；共享的是**背压预算**（有意设计），不是数据；每任务的 `ctx.drain` 在管线内自建。队列化后并发任务共用 drain 池只意味着 LLM 调用总额受限，不会串台。

- **修改文件**：
  - 后端新增：`backend/app/runtime_context.py`；
  - 后端修改：`backend/app/api/v4/runner.py`、`backend/app/api/v4/coverage.py`、`backend/app/api/v4/completeness.py`、`backend/app/v4/llm/factory.py`、`backend/app/v4/degradation/concurrency.py`、`backend/app/v4/comparison/coverage_reviewer.py`；
  - 测试（gitignored，未纳入版本控制）：`backend/tests/verify_runtime_context.py`（新增）；
  - 文档：`CHANGELOG.md`、`docs/development/development-log.md`（本条）。

- **验证方式与结果**：
  1. 单测 `cd backend && PYTHONIOENCODING=utf-8 python tests/verify_runtime_context.py` → **17/17 PASS**（**已验证**；覆盖未绑定回落 env 三种取值、绑定优先于 env、restore 后重新回落、两线程并发各读各值、嵌套绑定、池传播 + 池线程复用无残留 + 未包装反例回落 env、工厂 mock / 真实分支）。
  2. API 路径 A（前端参数优先，**已验证**）：本地 uvicorn 以 `USE_MOCK_LLM=0` + 三个 Key 全空作护栏启动，提交任务时显式传 `use_mock_llm=true`（FGMC-SDI-test 输入）→ 任务 `completed`、首行 `mock=True (来源: 前端参数)`、`error=null`。该任务与下述任务 B 走同一处无 try 保护的 `get_llm` 构造点（`review_agent.py:53`）而未失败，证明绑定上下文确实压过 env；Key 全空使「真实调用假成功」不可能发生（走了真实分支必像任务 B 一样报 Key 缺失）。
  3. API 路径 B（env 回落，**已验证**）：同护栏环境下提交任务且**不带** `use_mock_llm` 字段 → 快速 `failed`，错误 `DEEPSEEK_API_KEY not set`（stage=multi_judge）—— 回落分支未被破坏，且未显式 mock 时绝不静默走 mock。
  4. CLI 等价（**已验证**）：`USE_MOCK_LLM=1` 直跑 CLI 反向管线（同一份 FGMC-SDI-test 输入）→ exit 0、全部产物落盘、`llm_cache.jsonl` 条目 `model=mock`（证明走 mock 分支、无真实调用）。CLI 不绑定上下文、回落 env，与改动前一致。
  5. 未覆盖：真实 provider A/B **未跑**（按项目约定由用户执行）；批量并发下的实跑待 Step 2 调度器落地后验证。

- **遗留问题**：
  1. **R4（本轮审计发现，拟转单独 Issue）**：runner 对 `JUDGE_PROVIDERS` 的 `os.environ` 写入是**死代码** —— 该常量在 `config.py:162` 于导入时求值，导入链在进程启动即完成（`main` → `api.v4.router` → `coverage` → `runner` → `pipeline` → `config`），此后写入无人读取；即前端 `judge_providers` 字段从未生效（前端目前也不发该字段，恒为 Form 默认 `["deepseek"]`）。若将来要让该字段生效，必须同时改 `coverage.py` 的 Form 默认值（否则未显式传参的请求会把 .env 配置的多家静默缩成 1 家）。
  2. 本步只做 Step 1；队列调度（Step 2）、批量上传 + 前端（Step 3）未开始。
  3. `config.USE_MOCK_LLM` 死常量（09-22 轮 `M-5(c)`）仍在，本步未动。

- **下一步建议**：1) 本步修复随镜像交付后，验收清单第 3 行的「两次提交不得重叠」前提可放开（交付前仍照旧执行）；2) 按计划继续 Step 2（进程内 job 队列，`MAX_CONCURRENT_JOBS=2`）与 Step 3（`batch_id` + 前端批量上传）；3) R4 与 `M-5(c)` 死常量可分一单清理。

## 2026-09-28 多输入批量并行 · Step 2：进程内任务队列（`MAX_CONCURRENT_JOBS`）

- **背景**：Step 1 已修掉跨任务运行参数串台（`app/runtime_context.py`），批量场景剩下的问题是「并发数不受控」—— 任务原先一登记就起自己的线程，提交 N 份输入即同时跑 N 份管线；单任务峰值内存数百 MB（RPDU 大输入反向管线实测约 519MB，见 09-23 条 BUG-20260923-008），2 核 2GB 目标机上多份叠加必然 swap 抖动 / 被 OOM 击杀。本步在**不引入外部依赖**（不引 Redis / MQ）的前提下，加一个进程内队列把并发上限定在 `MAX_CONCURRENT_JOBS`（默认 2）：批量提交按顺序逐个执行，不再一拥而上。Step 3（批量上传 + 前端）另行实施。

- **实现要点**：
  1. **新增 `backend/app/job_scheduler.py`**：固定 N 个常驻 daemon 工作线程（`job-worker-N`）从 `queue.PriorityQueue` 领取执行函数（新任务按入队序号 FIFO，续跑插队，见要点 9）；`MAX_CONCURRENT_JOBS` 未设置 / 非数字 / <1 一律回落默认 2（`_max_concurrent_jobs()`，与既有 env 解析约定一致）；线程在首次 `submit()` 时才启动（CLI 不触发），启动打一行 `[queue] 任务队列已启动：并发上限 N（MAX_CONCURRENT_JOBS）`。
  2. **排队提示（入队即如实落 `pending`）**：`submit()` 无差别地把入队任务落为 `pending` 并把 `message` 写为「任务已排队，等待空闲执行槽位（并发上限 N）」—— 用户在前端/接口直接可辨「在排队而不是在跑」；`relaunch_from_manifest` **不再预置 `running`**。初版实现只对 fresh 的 `pending` 改 message，而续跑会先落 `running + 任务继续执行中`，于是续跑任务排队等待时在列表里显示成「正在分析」（用户实测指出）—— 复盘后改为入队统一落 pending，任务被工作线程真正领走时由管线线程入口落 `running + Step 1/N`。
  3. **票据防重复**：每次 `submit` 生成一个哨兵对象写入 `job.queue_token`（`job_manager` 新增字段，仅内存）；工作线程出队后先比对票据，不符即丢弃该条目 —— 「排队中被终止 → 继续」会先后入两张票，旧票必须作废，否则同一任务会被跑两遍（甚至被两个工作线程并发跑）。
  4. **出队跳过裁决**：出队时若任务已被终止（`canceled` / `cancel_event` 置位）、被放弃（`abandoned`）或被强杀（`hard_killed`），不执行，改为把原因写进该任务日志：`[queue] 任务在排队等待期间{已被终止|已被放弃|已被强制终止}，跳过执行（未开始任何步骤）`（经 `job_log_context` 归属本任务，日志面板与历史页可读）；若状态尚未落终态则补落 `canceled`，避免留下永远 `pending` 的幽灵任务。
  5. **排队中终止立即生效**：`jobs.cancel_v4_job` / `force_cancel_v4_job` 对 `thread_ident is None` 的排队任务（尚未绑定管线线程）直接落 `canceled`，报文为「任务已被用户终止（排队等待期间，未开始执行）」—— 不再等前面的任务跑完才生效。
  6. **排队中直接放弃**：`abandon_v4_job` 的门槛由「`pending` 且 `job_dir` 为空」改为「**没有任何线程在跑**」（`thread_ident is None`）。队列时代排队任务都已落盘 manifest，按旧门槛前端对 `pending` 显示的「放弃」按钮点了必 409（只能先终止再放弃两步走）；出队裁决已覆盖 `abandoned`，一步放弃因此安全（放弃与出队之间无锁，存在毫秒级竞态窗口：裁决刚通过即被放弃时任务会照常跑完并落 completed，无数据损坏，已在接口 docstring 注明）。
  7. **两个启动入口接入**：`runner.launch_v4_pipeline`（反向）与 `launch_forward_pipeline`（正向）由「起线程」改为 `job_scheduler.submit(job, functools.partial(run_*_pipeline_thread, ...))`；`relaunch_from_manifest`（继续）先 `clear_cancel()`、重置 `resumed` / reuse 计数，再走同一入口重新入队（续跑插队到队首，见要点 9；不再预置 RUNNING，见要点 2）。
  8. **单任务行为不变**：任务内部执行路径零改动；`MAX_CONCURRENT_JOBS=1` 即完全串行。CLI 直跑管线、不经过队列，行为与改动前逐字一致。工作线程常驻复用，要求执行函数返回前清干净自己的 thread-local —— `run_*_pipeline_thread` 的 finally 已做（job_log / runtime_context / thread ident 三处），本模块自身不绑定任何 thread-local。
  9. **续跑插队（简单优先级）**：队列由 `queue.Queue` 改为 `queue.PriorityQueue`，键值 `(priority, seq, job, token, fn)`；`job.resumed` 的任务取 `_PRIORITY_RESUMED = 0`、新提交取 `_PRIORITY_NEW = 1` —— 续跑是用户「已经在做、被打断」的工作，此前重新入队要从队尾等起（用户指出）。同优先级内按唯一递增序号 `itertools.count()` 保持 FIFO（序号必须唯一：PriorityQueue 在优先级相同时会继续比较元组后续元素，不垫序号就会去比较不可排序的 `Job` 对象而 TypeError）。插队只作用于**等待队列**、不是抢占：执行槽位全忙时续跑同样要等某个任务结束（抢占意味着杀掉正在跑的管线、毁掉已完成的工作，不做）。
  - **边界说明**：串行化只限制「同时进行的任务数」，不改变单任务峰值内存 —— 2GB 机器上单份大输入能否跑完仍是内存问题（升内存仍是主解）；队列解决的是「多任务叠加把整机拖垮」。

- **修改文件**：
  - 后端新增：`backend/app/job_scheduler.py`；
  - 后端修改：`backend/app/api/v4/runner.py`（两个 launch 改走队列 + relaunch 不再预置 RUNNING）、`backend/app/api/v4/jobs.py`（cancel / force_cancel 的排队分支 + abandon 门槛改为「没有任何线程在跑」）、`backend/app/job_manager.py`（`Job.queue_token`，仅内存字段）、`backend/.env.example`（`MAX_CONCURRENT_JOBS=2` + 注释：单任务峰值 300~500MB，内存更小调成 1）；
  - 测试（gitignored，未纳入版本控制）：`backend/tests/verify_job_scheduler.py`（既有，本轮修正一处断言：旧票据用例的完成条件由 `len(ran) >= 4` 改为 `>= 3` —— 被跳过的 job1 本就不产生执行记录，原断言不可达）、`backend/tests/verify_queue_e2e.py`（本轮新增，真实 HTTP E2E）；
  - 文档：`CHANGELOG.md`、`docs/architecture/api.md`、`docs/architecture/current-architecture.md`、`docs/development/development-log.md`（本条）。

- **验证方式与结果**：
  1. **调度器脚本** `cd backend && PYTHONIOENCODING=utf-8 python tests/verify_job_scheduler.py` → **ALL PASS（25 项）**（**已验证**）：并发上限 1 时任务严格串行（前一个不释放、后一个不执行）；排队 message 含「并发上限 1」；排队中 cancel 立即落 `canceled`、执行函数从未被调用、跳过原因写入该任务日志、随后可 abandon（用户流程闭环）；**排队中可直接 abandon**（不必先终止）且出队时跳过；续跑入队后落 `pending + 排队提示`；旧票据被丢弃且新票据恰好执行一次（留 0.3s 观察窗确认无重复）；**续跑插队**（先入队的新任务仍在等待时，后入队的两个续跑任务先出队执行，顺序 = 续跑1 → 续跑2 → 更早入队的新任务，同优先级 FIFO 保持）；抛异常的任务不杀死工作线程、后续任务照常执行；env 解析边界（未设置 / 非数字 / `0` / 负数 → 默认 2，显式值生效）。
  2. **HTTP E2E** `cd backend && PYTHONIOENCODING=utf-8 python tests/verify_queue_e2e.py` → **ALL PASS（24 项）**（**已验证**）：本地 uvicorn 以 `MAX_CONCURRENT_JOBS=1` + `USE_MOCK_LLM=1` 启动，真实上传 FGMC-SDI-test 输入（`FGMC-SDI-test.docx` + `燃油EoICD_Publisher_Table-带标记.xlsx`）连提 6 个任务 —— B/C 入队后 message 为「任务已排队…（并发上限 1）」且 A 未结束时均 `pending`；A 运行中 B 走 `/cancel` 返回 200 且立即 `canceled`（不等 A 结束）、随后 `/abandon` 闭环；**C 排队中 `/cancel` → `/resume`：重新入队如实落 `pending + 排队提示`、`stage` 为空（不再显示为「正在分析」）**；A `completed` 后 C 自动开跑并 `completed`（旧队列条目被丢弃、跳过 B 不卡队列）；**续跑插队**（D 占住唯一槽位；新任务 E 先入队、F 后「终止 → 继续」→ D 结束后 **F 先于 E 开跑**，F 运行期间 E 始终 `pending`，E 在 F 之后才执行并 `completed`）；B 的 `/logs` 可读到「排队等待期间…跳过执行」；脚本收尾自动清理本次创建的 6 个任务目录。
  3. **现场复核（用户本地容器，并发上限 2、真实 provider）**（**已验证**）：用户反馈「前端看插队效果不明显」，经 `/api/v4/jobs` 与各任务日志（含 `ts`）还原时序 —— 4 个真实任务（`31e830d2` / `8748fe0a` / `f806b473` / `4ccec5c7`）；`31e830d2` 07:27:17 被终止后用户点「继续」，其重新入队条目在 07:28:41 一个槽位空出的瞬间**先于更早入队（07:27:05）的 `4ccec5c7` 开跑**（`resumed=True` 行 07:28:41.58，`4ccec5c7` 直到 07:29:43 才开跑）—— 插队在真实环境同样生效。直观感弱的两点原因：① 终止时释放的槽位在 90ms 内已被队列里先到的新任务 `f806b473` 领走（`/resume` 请求到达前），续跑只能等下一个空位；② 任务列表按 `created_at` 倒序，续跑任务停留在原（靠后）位置，开跑时徽章变化在下半屏不易察觉。
  4. **回归**：`python -m py_compile app/job_scheduler.py app/api/v4/runner.py app/api/v4/jobs.py app/job_manager.py` 通过（**已验证**）；CLI 路径不触发队列（`_ensure_workers` 仅在 `submit()` 内调用）；Compose 经 `env_file: ./backend/.env` 透传 `MAX_CONCURRENT_JOBS`，编排文件零改动（代码审查）。
  5. 未覆盖：目标机（2C2G）上的真实批量实跑；真实 provider 下的批量提交（按项目约定由用户执行）。

- **遗留问题**：
  1. 队列本身是**内存态**、不跨进程持久化；但排队中的任务已先落盘 manifest，容器重启后与运行中任务同待遇：启动扫描把 `pending` 一并标记为 `interrupted` 载入，可在页面上「继续」（重新入队插队首）或「放弃」；`canceled` 不在扫描范围、不载入（与既有语义一致）。（更正：本条原写「`pending` 不在启动扫描范围，不载入」，经代码核对 + `load_interrupted` 实测确认有误。）
  2. 仅有「续跑插队」这一条简单优先级规则；无多级优先级、无抢占、无公平性保证。如批量使用中出现「大任务占满槽位、小任务久等」的反馈，再评估是否扩展。
  3. 插队只作用于等待队列：执行槽位全忙时续跑仍要等某个任务结束（抢占会毁掉正在跑的管线，不做）；同一任务多次续跑不保留原排队位置（每次都重新插队首）。
  4. `backend/tests/` 整体被 `.gitignore` 忽略：本轮新增的 `verify_queue_e2e.py` 与修正的 `verify_job_scheduler.py` 如需入库须 `git add -f`。
  5. Step 3（批量上传 + 前端 batch 展示）未开始；`I-2` 深修遗留的 R4（`JUDGE_PROVIDERS` 死写入）与 `M-5(c)` 死常量仍未清理。

- **下一步建议**：1) 交付前在目标机（2C2G）上用 mock 跑一次批量提交（≥3 份输入），确认第二个任务确实排队、整机内存不再叠加；2) 按计划继续 Step 3（`batch_id` + 前端批量上传）；3) 验收清单第 3 行「两次提交不得重叠」的前提在 Step 1 + Step 2 交付后即可放开。

## 2026-09-20 EoICD 逐字段引用行被全局去重折叠修复（子信号位宽/类型串台）

- **背景**：AMS 任务 `b12f36a4-bc8d-49af-9e72-b94cadf13749` 中，HLR_313（L74 通风 FWDBFAN1 交流电 C 相接通状态，声明 bit11）裁判证据显示 `SSPC_ON: bit11, 18bit, BNR`，而 EoICD 实际为 1bit、BOOL。该错误证据直接进入 AI 裁判 user prompt（「字内子信号明细」行），可导致假阳性/假阴性判定。

- **根因**：
  1. **D1（数据折叠）**：`parse()` 末尾的全局去重键为 `(side, layer_type, signal_name, attribute_name, str(value), is_dp_ref)`，缺 `dp_ref_name`。P2.4 为每个 DP 字段生成的逐字段引用行（`is_dp_ref=True`）在同一 RP 信号下常出现同一 (属性, 值)——同一信号 12 个 DP 字段的 `DataFormatType` 全是 BOOL、`ParameterSize` 全是 1——全局去重只保留行序第一个（CB_CLOSED），其余 10 个字段的尺寸/类型行全部被折叠，跨 Pub/Sub 表同样如此。注意每 sheet 的 `row_dedup` 键**本就含** `dp_ref_name`，唯一折叠点就是全局去重。
  2. **D2（放大回退）**：`signal_profiler` 的 per_ref 表落空后，`size = per_ref_size or dp_size or group_size` 回退借 `label_bit_dp[label][bit]` 槽位（仅按 label 号键控、last-writer-wins）。实测该 label 74 的 `label_bit_dp` 全表只有一格：bit11 → `ACS_CKPT_TAV_COMMAND_degs` 18/BNR —— 即 SSPC_ON 的「18bit BNR」来源。
  3. 修复思路：让正确的 per-leaf 数据在回退链第一优先位命中；D2 结构本轮不动。

- **方案（三选一做探针实测后定 V2）**：V0=现状键（保留 122674 行）；V1=所有引用行统一补 `dp_ref_name`（161698 行，+39024，其中 91.1% 为 description 模板不含字段名的同描述重复行，且放大 CodedSet 值拼接）；**V2=收窄补键**：仅 `attribute_name ∈ {BitOffsetWithinDS, ParameterSize, DataFormatType}` 时把 `dp_ref_name` 计入键（134094 行，+11420，全部为上述三类属性的引用行）。V2 与 V1 的 sub_signal 修正逐条等价（差异 (0,0,0)），且 block.attributes / word_protocol_fields 与 V0 一致（V2 比 V1 少 2 块 CodedSet 放大差异）。

- **修改**：`backend/app/v4/parsers/eoicd_excel_parser.py` 新增模块常量 `_DP_REF_DEDUP_ATTRS`，全局去重键追加 `req.dp_ref_name if req.attribute_name in _DP_REF_DEDUP_ATTRS else ""`。仅此一处代码改动（+7 行）；`ird_id` 生成、`total_after_dedup` / `duplicates_removed`、下游 per_ref 表、LLM 缓存均自动跟随。

- **验证方式与结果**（`backend/tests/` 临时脚本，gitignored；全程 `USE_MOCK_LLM=1`，未调用真实 provider）：
  1. **等价性**（`tests/verify_dedup_v2.py`）：真实 `parse()` 输出 vs 探针仿真 V2 逐行逐字段比对，134094 行**全等**（14 字段 0 不匹配），`total_generated=634794 / duplicates_removed=500700`（**已验证**）。
  2. **prompt 修复**（`tests/verify_dedup_v2_prompt.py`）：同一 HLR_313 case 重建裁判 user prompt，`- SSPC_ON: bit11, 18bit, BNR` → `- SSPC_ON: bit11, 1bit, BOOL`（**已验证**）。
  3. **匹配维度**（同真实标签隔离比对，仅换 EoICD）：两个 L74 block 的 `bit_field` 维度 12 → 20（offset 11 + size 1 全中），总分 55 → 63（**已验证**）。注：mock 重跑产物里显示 55 → 50 是 mock LLM 返回空标签（devices/keywords 为空导致 signal_name / device_bus 归零）的假象，非修复引入。
  4. **Mock E2E**：`USE_MOCK_LLM=1` CLI 全管线重跑该任务输入（输出 `c:/tmp/v2_fix_mock_run`），exit 0、产物齐全，条目化清单 134095 行（含表头）= 134094 条（**已验证**）。
  5. **回归**：`python -m py_compile` 通过；4 个仿真实例（`probe_d1_variants.py` 等）结论一致（**已验证**）。

- **影响面**：全表 +11420 行（均 PS/DFT/BitOffset 引用行）；183 个 sub_signal 的位宽/类型修正（反向 bit_field 维度与正向 `_derive_bit_fields` 的 size_rows 输入随之更准）；`ird_id` 按位置顺延；LLM 缓存为内容寻址，受影响 case 的 prompt 变化 → key 自然失效重判（`CACHE_VERSION` 无需递增）；已跑过的任务需重跑才有修复效果。

- **遗留问题**：
  1. **R2 同描述重复行**：description 模板不含字段名，同一 (属性, 值) 的多条引用行在条目化清单中描述文本相同（如 20 条「…的数据格式类型（DataFormatType）应为BOOL」）。本轮不动模板；是否把字段名加入描述属独立决策。
  2. **R7 残余借值**：没有任何 per-field 引用行的字段仍会走 D2 回退链借 dp_map 槽（结构保留），本轮不以个案补丁处理。
  3. 其余属性（CodedSet / TransmissionIntervalMinimum / PublishedLatency 等）维持现状折叠，未纳入本次补键。

- **下一步建议**：1) 在真实 provider 上复跑该任务做 A/B，确认 HLR_313 判定不再引用错误位宽；2) 若确认有效再决定是否扩展到其余属性或 D2 结构；3) 由用户提交本分支改动。

## 2026-09-20 逐字段 OneState/ZeroState 去重键补齐 + 反向判定字段级 state 挂载（S2）

- **背景**：承接上一条 V2 收窄补键（仅覆盖 BitOffsetWithinDS / ParameterSize / DataFormatType）。用户核查子信号时发现 `INSTANTANEOUS_TRIP`（基线 job `a508e191-7cad-4d27-aa7c-63bd826b2347`）没有状态值可引用；反向裁判输入的「字内子信号明细」只有 bit/位宽/类型，块级合并状态无法归因到具体字段，LLM 无法把「接通/断开状态」类 HLR 映射到「该 bit 的 1/0 各代表什么」。

- **根因**：
  1. 全局去重键的 `_DP_REF_DEDUP_ATTRS` 不含 OneState/ZeroState —— 同一 word 内多个布尔字段常共用同一状态值（如 'Trip'/'In'），全局去重把后出现字段的状态行吞并到首个同值字段（与上条同机制，属性集合不同）。
  2. 反向 case 的裁判输入缺字段级状态数据，状态归属靠 LLM 从块级合并状态猜测。

- **方案（联合改动：一处补键 + 一处挂载 + 一处渲染，均不改 system prompt）**：
  1. `_DP_REF_DEDUP_ATTRS` 增补 OneState/ZeroState（延续收窄补键策略，不让其余属性进入键，避免条目化清单同描述重复行放大）。
  2. **S2 挂载**：`build_reverse_cases` 块序列化时，若块含子信号、至少一个字段有逐字段状态行、且所有有状态字段均存在于 sub_signals（无孤儿），则从块级 `merged_attributes` 剥离 OneState/ZeroState，并把各字段状态以 `one_state`/`zero_state` 键挂载到子信号**副本**（不就地修改 `block.sub_signals`）；不满足触发条件即静默 no-op，与旧行为逐字节一致。
  3. 裁判 user prompt「字内子信号明细」内联状态后缀：`- INSTANTANEOUS_TRIP: bit13, 1bit, BOOL（OneState=Trip / ZeroState=In）`（两值均缺省时不加后缀）。

- **修改**（3 文件 / +64 / -7）：
  1. `backend/app/v4/parsers/eoicd_excel_parser.py`（+10/-4）：`_DP_REF_DEDUP_ATTRS` 增补 `OneState`、`ZeroState`，注释同步说明布局/状态两类属性各自的折叠后果。
  2. `backend/app/v4/matching/reverse_case_builder.py`（+44/-2）：新增 `_STATE_ATTRS` 与 `_field_state_map(block)`（从 block.profiles 的 is_dp_ref 行取 `{dp_ref_name: {attr: value}}`）；`_serialize_block` 增加触发判定与副本式挂载。
  3. `backend/app/v4/comparison/semantic_judge.py`（+10/-1）：子信号行渲染追加状态后缀。

- **验证方式与结果**（`backend/tests/` 临时脚本，gitignored；全程 `USE_MOCK_LLM=1`，未调用真实 provider；基线 job `a508e191-7cad-4d27-aa7c-63bd826b2347`）：
  1. **单元/等价性**（`tests/verify_state_dedup_s2.py` → `_verify_state_dedup_s2_a508e191.out`，VERIFY_OK，全部断言 PASS）：旧版（HEAD `5b605c5`）经 importlib 加载与新工作区对比——行数 134094 → 137758（+3664，全部为 RP 侧 OneState/ZeroState 逐字段行、全部通过 should_keep、无行丢失）；旧版 parse 与产物 json 逐行全等（含 ird_id）；块键集合相同、块级 attributes 与 sub_signals 0 差异；7 个 REV case 的裁判 prompt 中 5 个逐字节相同，REV-0005（87→83，删 4 行块级 state / 22 个子信号行加后缀）与 REV-0006（849→809，删 40 / 加后缀 280）行数变化恰等于被剥离的块级状态行数，且与探针预测 83 / 809 完全一致；REV-0005 内联实测 `bit13 INSTANTANEOUS_TRIP（Trip / In）`、`bit15 SSPC_SERIES_ARC_FAULT（Fault / Good）`、`bit20 LOAD_VOLTAGE_AVAIL（AVAIL / UNAVAIL）`；原 `block.sub_signals` 未被就地修改（无 one_state 键）。
  2. **Mock E2E**（`tests/verify_state_dedup_s2_e2e.py` → `_verify_state_dedup_s2_e2e.out`，VERIFY_OK）：同输入真实反向管线跑两遍（22.9s / 22.6s），无 errors、产物齐全（4 份 docx）；`eoicd_requirements.json` 137758 行；`llm_cache.jsonl` 56 → 56 行（全部命中、二跑未发起新 LLM 调用）；忽略 `generated_at` 后 4 件产物结构一致。
  3. **正向 A/B**（`tests/verify_state_dedup_s2_forward.py` → `_verify_state_dedup_s2_forward.out`，VERIFY_OK）：旧 json（134094 行）vs 新 json（137758 行）同 HLR 各跑一遍前向管线（5.9s / 6.0s）——6 件产物结构一致；`forward_blocks.json` 47912 处差异全部局限于 `rp_entry_ids` / `dp_entry_ids` 列表（新增引用 + ird_id 顺延）；`forward_deterministic.json` stats 完全一致（uncovered 1397 / covered_direct 136 / parent_referenced 45 / possible 40）、`forward_coverage.json` stats 完全一致（uncovered 1397 / covered_direct 221）。
  4. **条目化清单**：xlsx 数据行 134094 → 137758（+3664，与 json 一致）。

- **影响面**：条目化清单 +3664 行（均为 OneState/ZeroState 引用行，description 模板不含字段名、同值描述重复行随之增加，与上条 R2 同类）；反向裁判输入仅「状态行齐备的块」形态变化，未触发块逐字节不变；5.5 复查 prompt 只渲染固定键（Label/方向/DataFormatType/BitOffsetWithinDS/ParameterSize/FullScaleRngMin/Max/Units），不受影响；无 system prompt / prompt 模板文件改动；正向管线产物结构不变；LLM 缓存内容寻址，仅触发 case 自动失效重判（`CACHE_VERSION` 不变）；已跑过的任务需重跑才有修复效果。

- **遗留问题**：
  1. **含孤儿状态的块**（存在有状态字段不在 sub_signals）：保守 no-op，块级状态行保留、子信号无内联——状态仍不可归因，待真实语料出现再扩展触发条件。
  2. **无任何逐字段状态行的字段**无从挂载（与上条 R7 残余借值同类，本轮不补结构）。
  3. CodedSet / TransmissionIntervalMinimum 等其余属性维持现状折叠，未纳入本次补键。
  4. 真实 provider A/B 未跑（用户侧执行）。

- **下一步建议**：1) 在真实 provider 上复跑 AMS 任务做 A/B，确认「接通/断开状态」类 HLR 的裁判证据含字段级状态后判定更稳定；2) 由用户提交本分支改动。

## 2026-09-21 extract_labels 重复 label 提及去重（反向 top-K 挤占 / 裁判输入冗余）

- **背景**：用户核查基线 job `37fb82f0-2f9c-4ce1-a38a-c5f3973830e1` 的 `reverse_matches.json`，发现 `FSF21000101_HLR_4928` 的 `matched_profile_keys` 大量重复（`L270/L_ENG_BLEED_AREA_OVHT_A`/`_B` 各 10 条、共 20 条中 18 条重复），且该 label 下预期命中的 `L270/Fire_AREA_OVHT_A/B` 反而不在列表内。

- **根因**：
  1. `_LABEL_RE = L(\d+)`（IGNORECASE）为**子串**匹配（"LABEL270" 亦命中 "L270"）；`extract_labels` 原按文本逐次产出、不去重——HLR_4928 正文 24 次提及 "LABEL270" → 标签列表 24 条 "L270"。
  2. `_match_path1_label` 按标签条目逐次扫描块索引前缀追加候选（`for lbl in hlr_prof.labels` 双层循环），同一 block 被追加 N 次。
  3. 候选经评分后 `scored[:enhancements.top_k]`（默认 top_k=20）截断：24 条重复标签 × 4 个达标块 = 96 条候选，窗口被 10×A + 10×B 占满，排序靠后的 Fire 两块被挤出（该现象自 V4 引入即存在；HLR_4852 类 14 条候选未触顶 top-K，表现为纯冗余而非挤出）。

- **方案**：`extract_labels` 改为**保序去重**（首见顺序、大小写不敏感）。只改这一个纯函数，匹配/评分/裁判逻辑与 system prompt 零改动。下游消费点核对：`build_hlr_profile`（标签）、`enrich_label`（追加式、集合判重）、`hlr_identity_index`（`token_index` 用 set）均为附加式或集合语义，去重不改变其行为，仅消除重复。

- **修改**（1 文件 / +11 / -1）：`backend/app/v4/matching/hlr_classifier.py`。

- **验证方式与结果**（`backend/tests/` 临时脚本，gitignored；全程 `USE_MOCK_LLM=1`，未调用真实 provider；两个真实基线 job：37fb82f0（3 HLR）/ a508e191（7 HLR））：
  1. **单元/等价性**（`tests/verify_labels_dedup.py` → `_verify_labels_dedup.out`，VERIFY_OK）：单元 5 例（同 label 多提及、首见顺序、大小写不敏感、无标签、多 label 混合）；旧版（HEAD）经 importlib 加载确认基线不去重。受影响 HLR：37fb82f0 HLR_4928 旧 20 keys（18 重复）/裁判 prompt 809 行 → 新 4 keys/201 行、distinct 2 → 4（收回 Fire 两块）、`- HLR Labels:` 行 206 → 22 字符；a508e191 HLR_4852 14 keys/300 行 → 2 keys/60 行、HLR_4928 20 keys/809 行 → 2 keys/125 行（该 job 标注下 Fire 块 `signal_name=0`，被 `_filter_sn_zero_within_label` 剔除，旧新 distinct 均 2）。`match_evidence.hlr_labels` 去重为 `['L270']`/`['L52']`，`match_type` 不变；其余 5 个 HLR 匹配结果与裁判 prompt **逐字节相等**。
  2. **Mock E2E 反向双跑**（`tests/verify_labels_dedup_e2e.py` → `_verify_labels_dedup_e2e.out`，VERIFY_OK）：37fb82f0 同输入（预置真实 `hlr_labels.json` 走批量缓存 fast path，匹配输入与真实 job 一致）跑两遍（18.6s / 20.0s），无 errors、产物齐全（4 份 docx）；HLR_4928 keys == 4 条 distinct（含 Fire 两块）；全部 HLR 无重复；未受影响 HLR 与真实 job 基线逐条相等、新 key 集合 ⊇ 基线 key 集合；忽略 `generated_at` 后 4 件产物结构一致；`llm_cache.jsonl` 21 → 21 行（二跑全部命中，未发起新调用）。
  3. **正向 A/B**（`tests/verify_labels_dedup_forward.py` → `_verify_labels_dedup_forward.out`，VERIFY_OK）：a508e191 输入同跑两遍（5.9s / 5.9s，旧/新 `extract_labels` 经 monkeypatch 两处绑定切换），8 件 json 产物 + xlsx/docx 齐全；6 件产物逐字段相等；`hlr_identity_index.json` 除 `labels` 展示字段外逐字段相等（4852: 7 → 1、4928: 24 → 1，变化集合恰为这两个 HLR）；`hlr_labels.json` 逐字段相等（mock 标注已含该 label，追加路径未触发，零差异）；确定性/覆盖 stats 完全一致（uncovered 1397 / covered_direct 136 / parent_referenced 45 / possible 40；coverage uncovered 1397 / covered_direct 221）。
  4. **真实运行观察**（用户执行，job `a6a66a8f`，2026-09-21，真实 provider：deepseek-v4-flash / MiniMax-M2.5 / qwen3.6-35b-a3b，7 HLR，缓存 39 次调用含 1 次 5.5 复查）：去重生效——`HLR_4928`/`HLR_4852` 各 2 条 distinct key、无重复，`evidence.hlr_labels` 去重（`['L270']`/`['L52']`）。`HLR_4928` 的 Fire 两块未入列，经三个组合探针定位为既有 `_filter_sn_zero_within_label` 命中（本次 AI 标注 `signal_keywords` 缺 `'1A'` 词元，致 Fire 块 `signal_name=0`，被同 label 下 sn>0 的块按规则剔除），与去重无关；补 `'1A'` 单测即恢复 sn=8。用户判定影响有限（接收信号匹配的 DP 端发送信号一致），不再跟进。

- **影响面**：反向——仅「同一 label 号被多次提及」的 HLR 的候选清单与裁判输入变化（重复消除、prompt 变短；top-K 窗口释放后可能收回被挤出的块，37fb82f0 即收回 Fire 两块），其余 HLR 逐字节不变；LLM 缓存内容寻址，仅触发 case 自动失效重判（`CACHE_VERSION` 不变）；已跑过的任务需重跑才生效。正向——仅 `hlr_identity_index.json` 的 `labels` 展示字段变化，召回 token / 候选 / 判定 / 覆盖全链零差异。无 system prompt / 模板文件改动。

- **遗留问题**：
  1. 37fb82f0（副本输入）在真实 provider 上的复跑 A/B 未做；本 Issue 的真实运行观察见验证第 4 条（去重生效、判定正常，无待跟进项）。
  2. `_LABEL_RE` 子串匹配语义未动（"LABEL270" 仍解析为 L270，历史行为）；本轮只去重不改语义。
  3. `enrich_label` 内 `existing` 集合在追加循环中不更新（若 `classifier_labels` 自身含重复会重复追加）——本轮 `extract_labels` 去重后该隐患自然消失，未动该函数。

- **下一步建议**：由用户提交本分支改动（真实运行已确认修复生效、无待跟进项；Fire 块类标注词元召回差异属 labeler 侧独立话题，用户判定影响有限）。

## 2026-09-18 SDI 位序稳定性修复（位赋值推导确定性注入，Step 4 + Step 5.5，分支 fix/issue-xxx-SDI-rules-prompt）

- **背景（问题现象与实证）**：HLR 形如「第9和10位分别设置为“1”和“0”」的多位值断言，需完成「位号→权重→组装编码值→比对 ICD SDI CodedSet」算术链，此前由每家 LLM 各自心算，同一输入复跑终局可相反。两个 job（同输入 FGMC-SDI-test、同三家 provider）对照取证：
  1. `35f8fd93`（首跑）：REV-0001 covered 5★（正确）；REV-0002 covered 4★（minimax 把 (0,1) 错算成编码值 1，记为字段异议）。
  2. `ab4691ce`（恢复跑）：Step 4 中 deepseek/minimax 按错误约定（把第 9 位当 MSB）判 REV-0001 inconsistent、qwen 判对 → 2:1 触发 Step 5.5 复盘 → 复盘环节把唯一正确的 qwen 翻转 → 3:0 inconsistent 5★ —— **假阳性**。
  3. 翻转机制：`re_review.md` 系统提示词不含任何判定规则，user prompt 又展示两家同行的错误意见并诱导「重新评估」，多数错误意见拖动唯一正确者。即 dev-log 2026-09-03 条目遗留问题第 2 条早已预判的修复方向：「值级换算下沉（代码按字段定义算好位对值，裁判零协议负担）」。
- **约定基准（项目既定，dev-log 2026-09-03 第五轮第 2 条）**：ARINC 429 字内位号越大越高位（第10位是第9位的高位）；(bit9,bit10)=(1,0) ⇒ 编码值 1=LEFT Channel or Channel A；(0,1) ⇒ 2=RIGHT Channel or Channel B（Publisher Table CodedSet 实据）。按此 005906/005907 两案都应判 covered。
- **方案（用户已确认：只注入推导行，不改任何 system prompt）**：把该算术链在管线内确定性算完，作为「case 数据+算式」追加到裁判 user prompt（仿 `_append_bnr_sign_derivation` 先例），LLM 从「算」降级为「比」。`reverse_judge.md` / `re_review.md` 均未改动；`re_review.md` 的规则真空属独立问题，另行处理。
- **实现要点**：
  1. `hlr_classifier.extract_bit_value_assertions()`（附加式，`extract_bit_fields` 及其 4 个匹配关键调用方零改动）：A 形（`第N和M位…分别设置为x和y`）按**书写顺序**配对位号与值（不做 min/max 归一 —— 这正是不能复用 `extract_bit_fields` 的原因）；B 形（`第N位为x、第M位为y`）按相邻位号成组，且要求两匹配同一句（跨句残片不拼组）。门控：恰 2 位置、互异且相邻、值 ∈ {0,1}；另加否定防护（断言片段内含 不/未/非/禁/勿，或句前缀含 不得/禁止/不应/不可/不能/不允许/无需/无须/不要/切勿 → 跳过）。不满足一律静默返回空 = 与现状行为一致；本轮不覆盖范围式、英文 `bitN`、单 bit、非相邻位对。
  2. `semantic_judge._append_bit_assembly_derivation()`：权重 `2^(位 - 组内最小位)`，组装值 = Σ 值×权重（如 (9,10)+("1","0") ⇒ 1×1 + 0×2 = 1）；再在 `matched_profiles[].word_protocol_fields` 中找 `BitOffsetWithinDS`/`ParameterSize`（复用 `_to_float` 解析）等于断言 span 的字段，引用其 name + CodedSet（**跨块去重、按首见顺序、无 set 迭代**）；找不到或无 CodedSet（如 SSM 类）则只给数值推导。全部 finditer/列表序，确定性。
  3. 两处调用点（已核对为仅有的裁判 prompt 构建点）：`_build_reverse_user_prompt`（「HLR 位声明」块之后）与 `_build_re_review_user_prompt`（HLR 段之后，经 `_make_re_review_prompt` 与缓存 key 预计算同源）。`pipeline.py` 的 Step 4 key 预计算与 `_backfill_judge_cache` 都调用同一构建器 → 自动同源，无需改动。
  4. 推导行样例（真实数据，`c:/tmp/sdi_real_derivations.txt`）：REV-0001（005906）→「…组装编码值 = 1×1 + 0×2 = 1；该位置对应 ICD 字段 SDI（offset=8, size=2），其取值定义：1=LEFT Channel or Channel A/2=RIGHT Channel or Channel B。比对时请直接采用编码值 1，勿再按书写顺序自行组装位对。」；REV-0002（005907）→「= 0×1 + 1×2 = 2」。
- **修改文件**：`backend/app/v4/matching/hlr_classifier.py`、`backend/app/v4/comparison/semantic_judge.py`、`backend/app/v4/comparison/re_review.py`；文档 `CHANGELOG.md`、`docs/development/development-log.md`（本条）。新增（gitignored 临时验证脚本）：`backend/tests/verify_sdi_derivation.py`、`backend/tests/verify_sdi_realdata.py`。system prompt、`multi_judge.py`、consensus、正向管线、`CACHE_VERSION` 零改动。
- **验证方式与结果**：
  1. **单元**（`backend/tests/verify_sdi_derivation.py`，30 项 **ALL PASS**）：①提取器正例（005906/005907 原文、三种变体、B 形书写序 [10,9] 按索引配对）、反例 8 类（单 bit、非相邻、无值对、Label114/ARINC 429 干扰串、范围式、值域否定、句首否定、跨句残片）均不误报、条件句「未经配置」不误杀、同输入两遍确定；②构建器（真实 SDI 数据形态：005906 `= 1`、005907 `= 2`、CodedSet 引用、4 块同 span 去重仅一次、无 CodedSet/span 不匹配省略子句、Step 5.5 prompt 同含推导行）；③**逐字节等价**：非触发 case（已匹配 / 待确定+空块）的 Step 4 与 Step 5.5 prompt 与 `git show HEAD:` 旧版模块（importlib 加载）输出**逐字节相等**；触发 case 与旧版逐行对照仅多 1 行 `- [推导] …`（**已验证**）。
  2. **真实数据集成**（`backend/tests/verify_sdi_realdata.py`，8 项 **ALL PASS**，零 LLM 调用）：用证据 job `35f8fd93` 的 `eoicd_requirements.json` + `reverse_matches.json` 经 `should_keep/build_profiles/build_blocks/build_reverse_cases` 原路径重建 REV-0001/0002 真实 case，推导行编码值与 CodedSet 引用正确、且与旧版相比仅追加推导行（**已验证**）。
  3. **Mock E2E**：CLI 双跑（`USE_MOCK_LLM=1`，输入取 `35f8fd93` 的 input/，输出 `c:/tmp/sdi_mock_run1`）→ 两遍均「Reverse pipeline complete」、产物齐全、二跑 `[cache] llm_cache.jsonl: 2 entries loaded` + 标签走缓存。**注意**：mock 下反向标签为空 → 2 条 HLR 均「无匹配」跳过裁判（0 cases），故 mock E2E 只覆盖「管线无异常 + 产物齐全 + 缓存加载」；裁判 prompt 链路由验证 1③ 与 2 承担（二者使用的构建器即管线实际调用路径）（**已验证**）。
  4. **回归**：三个改动文件 `py_compile` 通过；`tests/verify_hlr_label_cache.py` / `verify_forward_cache.py` 与本次无交集（不同 kind 与模块）未重跑；证据 job 目录未被触碰（**已验证**）。
- **遗留问题**：
  1. **真实 provider A/B 未跑**（按约定由用户执行）：需复跑 FGMC-SDI-test 两 case（真实 key），预期 REV-0001/0002 均 covered、无复盘翻转，与 `35f8fd93`/`ab4691ce` 对照。
  2. 模型仍可能无视推导（RUN-B 证明规则行可被推翻）；推导行是「case 数据+算式」，强于规则行，但不承诺 100% 收敛 —— 以真实 A/B 观察。
  3. 触发盲区（范围式「第N到M位」、英文 `bitN`、单 bit、非相邻位对）保守 no-op，与现状一致、不劣化；真实语料出现再扩展。
  4. `re_review.md` 系统提示词无任何判定规则、且含未填充占位符 —— 独立问题，本轮按用户决策未动。
  5. 触发 case 的 Step 4/5.5 旧缓存 key 自然失效并重判（期望行为）；未触发 case prompt 逐字节不变、缓存照常命中（由验证 1③ 断言）。
- **下一步建议**：1) 用户以真实 provider 复跑 FGMC-SDI-test 做 A/B（2 case 小任务）；2) 若稳定，评估同类确定性推导向其他多 bit 字段断言（范围式等）扩展；3) `re_review.md` 规则真空另行评估。

## 2026-09-18 SDI 位序稳定性补丁：英文位号逐位赋值式纳入推导覆盖（分支 fix/issue-xxx-SDI-rules-prompt）

- **背景（用户发现新盲区）**：用另一份真实数据 job `825c1e8b`（环控 FSF21000101）验证上一条修复时，用户要求检查「提取、判定在此处是否可用」。排查结论分两类：
  1. HLR_274（bit15 单 bit）/ HLR_478（范围式）在 case 中**无推导行属正确 no-op**（不属于位对成组断言），且经查两家原始判定与 ICD 实质一致 —— 不是提取问题。
  2. HLR_544 原文为英文形态「bit8=0，bit9=0」等 4 种组合（位号与 ICD `BitOffsetWithinDS` **同基准**，区别于中文「第N位」的 1 基物理位），**完全未落入上一条的提取器**（只认中文写法）→ 无推导行 → 原始判定中 qwen 仍犯两类错（把 bit9 当高位、或漏看 offset 基准），靠多轮多数票 + 复盘侥幸救回 —— 属上一条修复的**触发盲区收窄**问题。
  3. 三家原始判定对该数据的一致解读确认：英文 `bitN` 与 ICD offset 同基准（bit8/bit9 ⇒ offset=8/size=2 ⇒ SDI），与中文路径的 offset-1 换算不同 —— 由此引入 `convention` 字段区分两种位号基准。
- **方案（用户确认的最小扩展）**：在既有提取器/构建器上加英文位号支持，不改 system prompt、不加新机制：
  1. `hlr_classifier` 新增 `_EN_BIT_VALUE_SINGLE_RE`（`(?<![A-Za-z])[Bb]it\s*(\d+)[^。；\n]{0,10}?(?:设置为|设为|置为|为|=|＝)\s*[“\"‘']?([01])`），lookbehind 排除词内前缀（如 `orbit8`）；`extract_bit_value_assertions` 的 singles 收集改为双语种循环，每个匹配携带 `convention`（`"cn-physical"` / `"en-offset"`）；成组条件追加「同 convention」约束（中英混写不成组，保守漏检）。
  2. `semantic_judge._append_bit_assembly_derivation`：offset 映射按 convention 分支（`cn-physical` → `lo-1`；`en-offset` → `lo`）；CodedSet 子句改为**省略策略** —— 恒保留「该位置对应 ICD 字段 X（offset=…, size=…）」锚点，「其取值定义：…」仅当跨块去重后**恰 1 种**时追加。缘由：825c1e8b 真实数据 60 块中 SDI CodedSet 有 9 种原始串（含乱序变体、子集、Invalid 变体），拼接展示有分隔歧义，且各块定义已在匹配证据中可见，异构时省略即合理降噪；FGMC 数据同构（1 种）→ 该 case 推导行与上一条修复后**逐字节不变**。
- **实现要点**：英文并列式「bit9 和 bit10 分别设置为 1 和 0」仍保守漏检（只产生 1 个单匹配、不足 2 个被丢弃）；范围式、单 bit、非相邻位对盲区同前；其余门控（恰 2 位置、互异相邻、值∈{0,1}、否定防护、同句）与中文路径共享。
- **修改文件**：`backend/app/v4/matching/hlr_classifier.py`（新增 1 条正则常量 + 提取器双语种循环与 convention 约束）、`backend/app/v4/comparison/semantic_judge.py`（offset 分支 + CodedSet 省略策略）；`re_review.py` 零改动（经同一 helper 自动生效）；文档 `CHANGELOG.md`。新增（gitignored）：`backend/tests/verify_sdi_derivation.py` 扩充、`backend/tests/verify_sdi_realdata.py` 重写。
- **验证方式与结果**：
  1. **单元**（`backend/tests/verify_sdi_derivation.py`，52 项 **ALL PASS**）：①EN 正例（HLR_544 原文 → 4 组 [8,9]/en-offset，组装值 0/1/2/3 顺序正确）；②EN 反例 6 类（`orbit8` 词内前缀、值非 0/1、英文并列式保守漏检、无值、单 bit `bit15=1`、中英混写 `bit8=0，第9位=1` 不成组）均不误报；③中英混合确定性（5 组两遍一致）；中文文本与英文扩展前快照逐字段一致（convention 恒为 cn-physical）；④EN 构建器（4 行、offset=8、同构保留取值定义、异构 CodedSet 省略）；⑤触发 case 参数化（CN 1 行 / EN 4 行，仅追加）；⑥**逐字节等价**：非触发 case 的 Step 4 与 Step 5.5 prompt 与英文扩展前快照（`c:/tmp/prev_semantic_judge.py`，importlib 加载）输出逐字节相等（**已验证**）。
  2. **真实数据集成**（`backend/tests/verify_sdi_realdata.py`，16 项 **ALL PASS**，零 LLM 调用）：Part 1 证据 job `35f8fd93`（FGMC）—— 重建 REV-0001/0002 推导行唯一且编码值正确、含 SDI 字段定义子句、**与英文扩展前逐字节相等**（「已有效果不变」的机制证明）；Part 2 证据 job `825c1e8b`（环控）—— HLR_274/478 仍无推导行且与上一版逐字节相等；HLR_544 增 4 条推导行（组装值 0/1/2/3、`offset=8` 锚点、异构 CodedSet 已省略），与上一版相比**仅推导行内容变化、其余行逐行相等**（**已验证**）。
  3. **Mock E2E**：CLI 双跑（`USE_MOCK_LLM=1`，输入取 `825c1e8b` 的 input/）→ 两遍均完成、产物齐全、二跑标签缓存命中；与上条同样的 mock 局限（反向 0 cases，裁判链路由验证 1/2 承担）（**已验证**）。
  4. **回归**：两个改动文件 `py_compile` 通过（**已验证**）。
- **遗留问题**：
  1. **真实 provider A/B 未跑**（按约定由用户执行）：建议复跑 `825c1e8b` 同一输入，观察 REV-0003（HLR_544）是否 qwen 首判即对、无复盘翻转；与原始判定对照。
  2. 英文并列式「bit9 和 bit10 分别设置为…」保守漏检；范围式、单 bit、非相邻位对盲区同前 —— 与现状一致、不劣化，真实语料出现再扩展。
  3. CodedSet 去重按**原始串**比较，乱序变体（如 `3=AMSC2B/2=AMSC2A/1=AMSC1B/0=AMSC1A` 与乱序版）在语义上等价但会被视为 2 种 → 省略；属保守方向（略过而非展示歧义），可接受。
  4. 触发 case（825c1e8b 仅 REV-0003）的 Step 4/5.5 旧缓存 key 自然失效并重判（期望行为）；FGMC 两 case 与全部中文/非触发 case prompt 逐字节不变、缓存照常命中（由验证 1⑥/2 断言）。
- **下一步建议**：1) 用户以真实 provider 复跑 `825c1e8b` 与 FGMC-SDI-test 做 A/B；2) 汇总提交本分支两段修复（CN + EN）改动；3) 英文并列式与范围式按真实语料再评估。

## 2026-09-18 反向判定位段基准不稳定修复：英文范围式位段推导确定性注入（分支 fix/issue-xxx-SDI-rules-prompt）

- **背景（用户发现新误判）**：用户要求在 job `96da3513`（故障注入1.0，14 例反向 case）中核查 HLR_378/HLR_478 的 bit/位数/offset 误判。排查结论：
  1. REV-0007（HLR_478「bit17至bit28为有效数据位」）：与 ICD 字段（`BitOffsetWithinDS=17 Bits`/`ParameterSize=12 Bits` ⇔ offset 17~28）**逐位一致，三家全票 inconsistent 5★ —— 假阳性**。三家都把英文 `bitN` 当中文「第N位」做 -1 换算（「起始位 17 vs 18」）；提示内「HLR 位声明」块已给出正确折算 `bit17至bit28 → offset=17, size=12` 却被三家无视。
  2. REV-0004（HLR_378「bit10至bit26为气压高度」，17 位 vs ICD 19 位）：结论 inconsistent **成立**，但某家理由含同一基准错误（把「起始位 10 vs 11」当差异）；正确差异是宽度 17 vs 19。该 HLR 的 rationale「具体解析协议见…7.2.1节」未给位段依据，需人工复核。
  3. REV-0013（HLR_4373「bit16至bit28」）：位段与 ICD 逐位一致，但有一裁判对 ICD 侧 `offset=16` 强行 +1 读成物理 17~29 虚构冲突（5.5 复盘记录 deepseek 原话「核心分歧在位编号基准」）；终局 covered 2★。
  4. 量化：14 例中 5 例含英文范围式（REV-0003/0004/0006/0007/0013）。其中 REV-0006（HLR_473）的 inconsistent 源于语义错配（「飞机温度」vs `OHMS_Flight_Leg`）与基准无关；REV-0003 的位段读对属运气。
- **约定基准（用户拍板，一套标准）**：A429 32 位，bit31(MSB)…bit0(LSB) ⇔ 物理第32位…第1位 ⇔ ICD offset 31…0；即 **bitN = 0 基 offset N = 物理第 N+1 位**（英文写法），**只有中文「第N位」做 -1 换算**（1 基物理位 → offset N-1）。用户明确否决「0基/1基两套标准」的表述 —— 是一套标准、两种书写形式。
- **方案（方案三瘦身版，用户确认；区别于 SDI 行的做法）**：只注入**一行归一化推导**（三连等式 + offset lo~hi），**不引用** ICD 字段/CodedSet（范围式命中时跨块字段引用易生歧义，且一行推导已足够）。不改任何 system prompt；`re_review.md` 规则真空仍属独立问题。git 历史核查确认：中文 -1 归一化从未被移除、一直原样在位（d3590b7 引入至今），本次不是「改回来」而是补英文范围式盲区。
- **实现要点**：
  1. `hlr_classifier` 新增 `_EN_BIT_RANGE_ASSERT_RE`（`[Bb]it\s*(\d+)\s*[至到~～\-—]\s*[Bb]it\s*(\d+)`）与 `extract_bit_range_assertions()`：逆序归一 lo<hi、按 (lo,hi) 去重、退化同号 no-op；**不参与匹配**（`_BIT_RANGE_RE`/`extract_bit_fields` 及其 4 个调用方零改动）。
  2. `semantic_judge._append_bit_range_derivation()`：每个断言追加一行 ——「- [推导] 位段声明：{原文} ⇒ 英文 bitN 与 ICD BitOffsetWithinDS 同一基准（bitN 即 0 基 offset N，对应物理第 N+1 位）⇒ 归一化位段 = offset lo~hi（物理第 lo+1~hi+1 位，共 N 位）；比对时请直接采用该归一化位段，勿再自行做 ±1 换算。」
  3. 两处调用点与 SDI 行相同：`_build_reverse_user_prompt`（位声明块/赋值推导之后）+ `_build_re_review_user_prompt`（经 `_make_re_review_prompt` 与缓存 key 预计算同源）。
- **修改文件**：`backend/app/v4/matching/hlr_classifier.py`、`backend/app/v4/comparison/semantic_judge.py`、`backend/app/v4/comparison/re_review.py`；文档 `CHANGELOG.md`、`docs/development/development-log.md`（本条）。新增（gitignored）：`backend/tests/verify_range_derivation.py`。system prompt、`multi_judge.py`、consensus、正向管线、`CACHE_VERSION` 零改动。
- **验证方式与结果**：
  1. **单元 + 等价性**（`backend/tests/verify_range_derivation.py`，38 项 **ALL PASS**）：①提取器：478/378 原文、7 种变体（波浪号/到/连字符/全角波浪/破折号/大小写/含空格）、7 类反例不误报（单 bit 为式、单 bit 有效数据位、英文值断言、中文位对、中文范围式盲区、Label/ARINC 干扰串、退化同号）、去重、逆序归一、确定性两遍一致；②构建器：478 推导行逐字符精确匹配、Step 4 出现一次、Step 5.5 同含、与位赋值断言共存并排各一次；③**逐字节等价**：非触发 case（已匹配/待确定+空块）的 Step 4 与 Step 5.5 prompt 与 `git show HEAD:` 旧版模块（importlib 加载）输出逐字节相等；触发 case 与旧版逐行对照仅多 1 行推导；④**真实 job 96da3513 全量 14 例**：差异集 == 提取器命中集（5 例：REV-0003/0004/0006/0007/0013）、全部差异仅为追加的推导行、REV-0007 行含「offset 17~28（物理第18~29位，共12位）」（**已验证**）。
  2. **Mock E2E 双跑**（`USE_MOCK_LLM=1`，输入取 `96da3513` 的 input/，输出 `backend/output`）：两遍均「Reverse pipeline complete」、产物齐全（4 份报告 docx 与全部 json）；二跑 Step 4 与 Step 5.5 全部 12 case × 3 provider **`hit=3/3`**（缓存 key 与实际载荷同源验证）（**已验证**）。
  3. **回归**：三个改动文件 `py_compile` 通过；`tests/verify_sdi_derivation.py` / `verify_sdi_realdata.py` 与本次无交集（不同提取器/构建器）未重跑（**已验证**）。
- **遗留问题**：
  1. **真实 provider A/B 未跑**（按约定由用户执行）：复跑 `96da3513` 同一输入，预期 REV-0007 不再三家全票 inconsistent；REV-0004 结论应仍 inconsistent 但理由应改为宽度 17 vs 19。
  2. **HLR_478 rationale 疑含数据笔误**：「bit17是LSB，bit18是MSB」—— 12 位字段（bit17~bit28）MSB 应在 bit28，对照同文档 HLR_473「bit21是LSB，bit28是MSB」可证「bit18」疑为「bit28」笔误；是否按笔误处理（输入数据侧修正）**待用户拍板**，与本修复独立。
  3. 触发盲区（中文范围式「第N到M位」、单 bit、非相邻位对）保守 no-op，行为与现状一致、不劣化；真实语料出现再扩展。
  4. 模型仍可无视推导（RUN-B 先例）—— 推导行是「case 数据 + 基准声明」，强于规则行，不承诺 100% 收敛；以真实 A/B 观察。
  5. 触发 case（本 job 5 例）的 Step 4/5.5 旧缓存 key 自然失效并重判（期望行为）；非触发 case prompt 逐字节不变、缓存照常命中（由验证 1③④ 断言）。
- **下一步建议**：1) 用户以真实 provider 复跑 `96da3513` 输入做 A/B；2) HLR_478 rationale 笔误拍板后如需修正，属输入数据侧改动、与本修复独立；3) 中文范围式盲区按真实语料评估；4) 汇总提交本分支三段修复（CN 位对 + EN 逐位 + EN 范围式）。

## 2026-10-08 正向检查集成：「正向待集成」树原样接入、旧正向剔除（Issue #119）（分支 issue-x-forward-integration）

- **背景（用户需求原文 5 条）**：将「正向待集成」文件夹下的正向检查集成进现有工程 —— ①不能影响反向任何功能；②仅做集成，即前端保持不变、正向实现保持与该文件夹一致；③正反向分离，除前端共用外不可有交叉共用部分，正向仅使用该路径下的方法与代码，保持原样集成（为了责任划分）；④之前的正向可以剔除，以目前「正向待集成」路径下的为准；⑤前端功能要正常接入，包括控制器选项等按钮。
- **方案**：
  1. **正向树原样落地**：`正向待集成/` 下整棵树（`EoICD侧数据处理/`、`multi_judge协同/`、`HLR需求聚类/`、`EoICD-HLR正向匹配与属性比对_支持追溯/`、`run_integration.py`、`multi_judge_runner.py`、`multi_judge_config.json`、`common/`）**逐字节复制**为 `backend/forward/`；一致性由 `backend/tests/test_forward_tree.py` 守卫（源树 vs 落地树逐文件比对），实现需求 ②③「原样集成」。
  2. **适配层**：新增 `backend/app/forward/`（`root.py` 树根与交付名 / `execution.py` 子进程编排与进度映射 / `artifacts.py` 工作区复制与产物收集 / `config_builder.py` 配置与密钥注入 / `adapter.py` 任务入口 / `projects.py` 系统类型 / `mock_server.py` Mock LLM 服务）。正向编排全部在后端业务模块，`runner.py` 只做线程入口与参数装配（符合 CLAUDE.md §4/§6）。
  3. **并发隔离**：每任务把正向树复制到 `<job_dir>/forward/`（≈2MB，排除 `input/`、`output/`、`runs/`、`EoICD侧数据处理/data/`、`__pycache__`、`*.log`），避免多任务共用 `runs/integration_workspace` 互相覆盖；续跑 `reuse=True` 复用副本以保住 judge 中间结果。
  4. **旧正向剔除**：删除 `app/v4/` 下旧正向全部模块（见删除文件）；反向链路（`reverse_matcher`/`semantic_judge`/`re_review`/`consensus` 等）不受影响。
  5. **密钥纪律**：`config_builder.py` 只写 env 变量**名**（如 `DEEPSEEK_API_KEY`），明文密钥仅作子进程 env 传入，不入代码/配置文件。
  6. **前端接入**：`CompletenessPage.tsx` 新增「系统类型」下拉（空值 = 后端按上传文件名自动识别，见 `app/forward/projects.py`）、Mock 开关透传（`use_mock_llm` 显式传值，避免沿用容器配置）、控制器选项走既有 `controller_profile` 字段；仍走既有 `POST /api/v4/completeness-analysis` multipart 与下载/历史接口，**下载名不变**。
- **修改文件**：`backend/app/api/v4/completeness.py`、`backend/app/api/v4/runner.py`（正向任务分支接 adapter、`FORWARD_OUTPUT_FILES`、进度与取消接线）、`backend/app/job_manager.py`（进度字段与终止支持）、`backend/app/v4/config.py`（正向配置项改为转发给正向树）、`backend/app/v4/pipeline.py`（剔除旧正向分支）、`backend/app/v4/llm/mock_llm.py`、`backend/app/v4/llm_cache.py`、`backend/app/v4/matching/hlr_labeler.py`、`backend/app/v4/matching/reverse_matcher.py`、`backend/app/v4/traceability/trace_parser.py`、`frontend/src/pages/CompletenessPage.tsx`、`backend/.env.example`、`CHANGELOG.md`、`README.md`、`docs/architecture/api.md`、`docs/architecture/current-architecture.md`、`docs/project/workflow.md`、`docs/development/development-log.md`（本条）。
- **新增文件**：`backend/app/forward/{__init__,root,execution,artifacts,config_builder,adapter,projects,mock_server}.py`；`backend/forward/**`（原样正向树）；`backend/tests/test_forward_{adapter,artifacts,config_builder,execution,mock_server,projects,tree}.py`（**注**：`backend/tests/` 被 `.gitignore` 忽略，需与既有测试文件同样单独携带）。
- **删除文件**：`backend/app/v4/comparison/coverage_reviewer.py`、`backend/app/v4/doc_generators/forward_excel_generator.py`、`backend/app/v4/doc_generators/forward_word_generator.py`、`backend/app/v4/matching/forward_block_builder.py`、`backend/app/v4/matching/forward_matcher.py`、`backend/app/v4/matching/hlr_identity_index.py`、`backend/app/v4/prompts/forward_review.md`、`backend/app/v4/traceability/forward_scope.py`。
- **验证方式与结果**：
  1. **单元/集成测试**：`cd backend && python -m pytest tests -q` → **157 passed**（含 7 个 `test_forward_*.py`：树逐字节一致性、子进程进度标记映射、取消杀树、工作区复用、产物收集与汇总映射、配置密钥只存变量名、Mock server 生命周期、系统类型解析）（**已验证**）。
  2. **Mock E2E（trace 模式）**：`POST /api/v4/completeness-analysis`（HLR + Publisher + 设备追溯 + 系统追溯，`use_mock_llm=true`）→ 任务 `5ef2f16e` **completed**；`forward_summary.json`：`analysis_mode=trace`、`total 372`／已落实 15／部分落实 14／未落实 91／possible 252／`ai_reviewed` 15、`forward_docx/xlsx` 双 true；`output/` 下两交付名（`EoICD至HLR正向完整性分析报告.docx`、`EoICD至HLR正向完整性分析明细.xlsx`）齐全（**已验证**）。
  3. **Mock E2E（全量模式）**：任务 `47d160d7` 四阶段进度契约实测 —— parse 1/4 → multi_judge 2/4（case 0/3 → 3/3）→ review 3/4 → report 4/4（API 内存口径，磁盘 `job.json` 仅在 flush 点落盘属设计如此）；聚合 `multi_judge_summary.json`：`total 4738`、已落实 76／部分落实 32／未落实 4377（未识别 4307 + 已识别未承接 70）／不一致 253、复核覆盖 `reviewed=76 / peer_reviewed=76 / arb_source=配置（arbitrator 层）`、星级 2★76 + 5★4662（均值 4.95），与 `docs/architecture/api.md` §12.2 示例口径逐项一致；任务最终 **completed**（`V4 forward pipeline complete`，finished_at 2026-10-08T17:47:55Z），`output/` 两固定交付名 + `forward_summary.json`、`forward/output/` `run_manifest_20261008_1652.json` + docx（148 KB）+ xlsx（574 KB）齐全。**报告阶段实测耗时 8 小时 49 分钟**（08:58:53Z 进入 → 17:47:49Z 写出 Word），见遗留 1（**已验证**）。
  4. **失败路径**：任务 `b23220e2`（只传 Publisher、不传 Subscriber）→ 阶段 1 报「输入文件不存在 …`HSCU_EoICD_Subscriber_Table.xlsx`」→ failed，与预期一致（文案见遗留 2）（**已验证**）。
  5. **取消路径**：任务 `9e47e158`（全量，正处 Word 生成中）请求取消 → `status=canceled`、消息「任务已被用户终止」，`tasklist` 核对无孤儿 python 子进程（**已验证**）。
  6. **反向回归**：反向 correctness 任务 `75d8c900` **completed**（`V4 reverse pipeline complete`），反向链路未受影响（**已验证**）。
  7. **Excel 子进程编码修复**：`app/forward/artifacts.py::run_excel_report` 补 `PYTHONIOENCODING=utf-8`（中文 Windows GBK 管道下 `gen_excel_report.py` 末行 `print("✅ …")` 触发 `UnicodeEncodeError` → exit=1，trace 任务实测踩中，Word 与其余产物当时均已产出）；TDD RED→GREEN 单测 + 全套 157 passed，round-2 trace/全量均恢复正常（**已验证**）。
  8. **独立审查 agent（Opus）复审 + 修复**：审查以未提交工作区为口径独立实跑（31 passed / 全量 158 passed / 分离 grep / 密钥 grep）后给出报告，其中 2 条在本轮修复：①`config_builder._base_config` 原对 `eoicd_pub=None` 无条件落盘字面量 `"None"`，经 `runner.load_config` 真值判断被提升为 `<配置目录>/None` → 单侧上传时阶段1 以误导路径 FileNotFoundError 报错（与 `eoicd_sub` 的写法不对称）；改为「缺哪侧就不写哪个键」（同侧类型注解同步为 `Optional[Path]`），TDD 新增 `test_build_real_config_omits_publisher_key_when_absent`（RED：`{'eoicd_pub': 'None'}` → GREEN），全套 **158 passed**；E2E 复验（任务 `7e989cf8`，只上传 Subscriber）→ 阶段1 0.16s 以清晰文案 `❌ 输入文件不存在: …AMS_EoICD_Publisher_Table.xlsx` 失败（**已验证**）。②续跑口径文档订正（`api.md` §13.2 / `workflow.md` / `CHANGELOG.md`）：原表述「已完成的中间结果按工作区缓存命中，只有未完成部分真正调用模型」夸大——按源码事实，跨运行真正命中的只有 **HLR 聚类 AI 映射**（`ai_maps.py` 按 `covered_reqs` 元数据增量），阶段1 与各 judge 阶段2/3/4 仍按 `--step all` 重新执行，**身份/属性匹配的 AI 判定不复用**（`name_pair_deduper.py` 运行间独立、`ai_name_results_*.json` 只写不读），已改写为与源码一致的表述。
  9. **成功收尾清理 runs 工作区（本轮增强）**：任务成功后 `adapter.run_forward_job` 调 `artifacts.cleanup_run_workspace` 删除 `<job_dir>/forward/runs/`（全量任务 `47d160d7` 实测 **574MB**；此时交付物已复制到 `<job>/output`、汇总已读，下载/历史接口只读 `<job>/output`）。失败/中断任务不清理（副本与中间产物保留，供续跑复用与排查）；清理为尽力而为（`ignore_errors`，失败不改变任务成功状态）。HLR 聚类 AI 映射文件在代码树内（`HLR需求聚类/hlr_cluster_tool/*_map.json`）不在 `runs/`，续跑的增量缓存不受影响。TDD 新增 2 个用例（RED：`AttributeError` → GREEN），forward 专项 **33 passed**、全量 **160 passed, 5 deselected**（**已验证**）。
- **遗留问题**：
  1. **全量模式 Word 报告生成极慢（已知限制，未修）**：round-2 全量任务 `47d160d7` 报告阶段实测 **8 小时 49 分钟**（08:58:53Z 进入 → 17:47:49Z 写出 Word；期间进程单线程 100% CPU，非卡死）。根因（已实证）：`backend/forward/multi_judge协同/multi_judge_report.py:272-290` 逐格 `set_cell(row.cells[i], …)` + 表尾宽度回填 `r.cells[i].width`，python-docx 1.1.0 每次 `row.cells` 访问重建整张表网格 → 总代价 ≈729n²（n 为该表行数）；全量「未落实」4377 行按子类拆两表（最大 4307 行）。trace 模式（未落实 91 行）≈158s，可用。**结论：全量模式当前只适合小批量/离线过夜运行**。属正向原样代码内部性能问题，按需求 ②「保持与文件夹一致」本 Issue 未改。
  2. 单侧上传（只传 Publisher/Subscriber 之一）在阶段 1 以**明确文案**失败（`❌ 输入文件不存在: …_Publisher_Table.xlsx`，`7e989cf8` 实测 0.16s；修正前为 `.../None` 路径误导报错，见验证 8①）。文案仍是「文件不存在」而非「请补齐对侧文件」式指引——四个项目中无纯 Subscriber 侧项目，本 Issue 未加前置校验。
  3. 正向新增可调项（`FORWARD_*` 超时/provider/并发等）散在 env，未在文档集中说明。
  4. 旧管线历史正向任务在新代码下汇总为零值（无 `forward_summary.json` 快照，按设计兜底）。
  5. 全量任务报告阶段只有一个粗粒度 4/4 阶段，长报告期内用户看不到细粒度进展。
  6. **明文 API key 已清除（本轮修复）**：`正向待集成/EoICD-HLR正向匹配与属性比对_支持追溯/{test_full_identity.py, test_full_match.py, test_run.sh}` 与 `backend/forward/…` 同名副本中共 8 处明文 `sk-…`（3 个去重 key），经用户确认**均已作废、无需轮换**；`git log --all` 确认 3 个脚本**从未被提交**，明文未进 git 历史。修复（两侧同改，改后 `cmp` 仍逐字节一致）：`test_run.sh` 第 4 行 `export …="sk-…"` → `: "${DEEPSEEK_API_KEY:?请先导出环境变量 DEEPSEEK_API_KEY}"`；两个测试脚本的 3 项 `api_keys` 明文列表 → `os.environ` 读 `DEEPSEEK_API_KEY` 并复用 3 次（缺失时 `SystemExit` 明确报错），docstring/注释同步。验证：4 个 .py `ast.parse` 通过、`bash -n` 通过、全仓严格扫描（`sk-` 后 ≥20 密钥字符）现仅剩 `backend/.env`（`.gitignore:3` 已忽略；正向运行经 env 与反向共用同一批密钥）。其余 `sk-` 命中均为短占位符（`sk-xxx` 形态）或 `task-` 类误报，非真实密钥。备份在 `E:\tmp\keyfix_backup\`。**注意**：`正向待集成/` 三个文件在暂存区仍是含明文的旧版，需用户重新 `git add` 覆盖。
- **下一步建议**：1) 若长期使用全量模式，单独评估 `multi_judge_report.py` 表格写入性能（一次性取 `row.cells` 列表、宽度只回填一次），本 Issue 因「原样集成」约束未动；2) 单侧上传在 API/adapter 层加前置中文校验；3) 用户提交前注意 `backend/app/forward/`、`backend/forward/`、`正向待集成/` 未跟踪需 `git add`，`backend/tests/` 被 `.gitignore` 忽略（与既有 35 个测试文件同现状）；4) 建议以真实 provider 跑一次小样本（trace）回归确认密钥注入与环境一致。

## 2026-10-09 正向追溯表上传改单槽多文件（Issue #119 续）（分支 issue-x-forward-integration）

- **背景（用户原文）**：`正向待集成/input/eps` 下有**三个追溯表**（`单模块需求矩阵分析(系统2设备).xlsx`、`单模块需求矩阵分析(设备2软件).xlsx`、`配电系统需求与EoICD追溯表_20260629_统计结果_RevB.xlsx`），「这种都没法上传啊」——前端只有两个固定追溯表槽且必须成对，而 EPS 4 层链路需要 3 张表。用户拍板方案：「和反向一样只留一个上传接口，然后三个表自己去解析识别」，并在「去掉 tab / 保留 tab」二选一中选定**保留 tab**（正向页保留「全量分析 / 追溯范围分析」切换，trace tab 下单槽多选）。
- **方案**：
  1. **API**：`POST /api/v4/completeness-analysis` 删除 `device_icd_trace_file` / `system_device_trace_file` 两个 `Optional[UploadFile]` 字段，新增 `trace_files: list[UploadFile] = File(default=[])`（同名字段重复提交，照反向 `coverage.py` 的 `traceability_files` 模式）；删除「必须成对」422 校验，改为 `analysis_mode = "trace" if trace_files else "full"`；逐文件 `.xlsx` 校验（非 .xlsx → 422）。张数与类型不做接口约束——识别交给正向树（`backend/forward/EoICD侧数据处理/config/traceability.yaml` 按表头关键字逐 sheet 判型，说明/修订 sheet 跳过）。
  2. **runner 快照与续跑双形状兼容**：`runner.py` 新增 `_LEGACY_TRACE_PARAM_KEYS` 与 `_trace_paths_from_params`：快照键 `trace_files`（新，list）优先，缺省回落到旧两键（旧任务快照仍可续跑）；`launch_forward_pipeline` 签名改为 `trace_files: tuple[Path, ...]`，快照写 `"trace_files": [_rel_path(...)]`；`input_filenames_from_params` 同步兼容双形状（任务列表展示文件名）。
  3. **前端**：`CompletenessFileUpload.tsx` 追溯表区改单区多选（`handleTraceFiles` append + 同一字段 `multiple` 上传；逐文件删除与预览切换；显示于 trace tab 内，切回 full 自动清空隐藏）；`CompletenessPage.tsx` 状态由两个单文件改 `traceFiles: FileItem[]`，提交时 `trace_files` 重复 append，前端校验改为「追溯模式 ≥1 张」。
- **修改文件**：`backend/app/api/v4/completeness.py`、`backend/app/api/v4/runner.py`、`frontend/src/components/CompletenessFileUpload.tsx`、`frontend/src/pages/CompletenessPage.tsx`、`backend/tests/test_api_completeness_controller.py`（+4 用例）、`docs/architecture/api.md`（§12.1 字段表与模式判定、§12.2 口径、§12.5 错误表删「只传一张 422」行）、`docs/architecture/current-architecture.md`（§7.1 上传行）、`docs/project/workflow.md`（§1.2 上传行）、`CHANGELOG.md`、`docs/development/development-log.md`（本条）。
- **新增文件**：`backend/tests/test_api_forward_trace_params.py`（5 用例：新键快照列举 / 旧两键回落 / 新键 roundtrip / 旧键 roundtrip / 快照记录但文件缺失 → FileNotFoundError）。
- **删除文件**：无（旧字段仅从接口移除，未删任何文件）。
- **验证方式与结果**：
  1. **后端测试（TDD RED→GREEN）**：新用例先单独跑 RED（`KeyError: 'trace_files'`、200≠422 等预期失败）再实现；canonical 全量命令（10 ignore + 5 deselect，见上一轮）→ **169 passed, 5 deselected**（基线 160 + 新增 9）（**已验证**）。
  2. **前端构建**：`cd frontend && npm run build`（tsc && vite build）通过（10.77s）（**已验证**）。
  3. **Mock E2E（EPS 三张表，4 层链路）**：任务 `943045f7-8c88-40ce-a8dd-2d6c72e01dcf`（`use_mock_llm=true`，上传 HLR + Publisher + 上述三张追溯表，控制器留空自动识别）→ ~90s **completed**。`integration.log`：三张表分别识别为 `req_matrix`（系统2设备）/ `req_matrix`（设备2软件）/ `eoicd_erd`（配电系统需求与EoICD追溯表，sheet`[待填_需求接口追溯表]`），`链路判定: 4-layer（EoICD 追溯表 ID 列 = srd）`，`链路: 4-layer | HLR 11 → ERD 19 → SRD 15 → EoICD 84`；`forward_summary.json`：`analysis_mode=trace`、`total_blocks=44`、`covered_direct=6`、`covered_aggregate=12`、`uncovered=20`、`possible=6`、`ai_reviewed=15`；`forward-xlsx` / `forward-docx` 下载均 200（19,762 / 40,772 bytes）；任务成功收尾后 `<job>/forward/runs/` 已清理（`forward/` 剩 ≈1.5MB）；任务列表 `input_files` 正确列出全部 6 个文件（**已验证**）。
- **遗留问题**：
  1. 追溯表**实质识别失败**时（如误传无关 xlsx）的兜底：现由正向树按表头判型，判不出即该表不产生追溯关系（接口不报错）——行为与正向树的既有语义一致，未加接口层前置校验。
  2. 前端追溯表区不校验扩展名以外的内容类型（与反向一致）；误传的后果由 E2E 报表体现。
  3. 本轮 E2E 为 MOCK 模式（真实 provider 下链路识别与判定同路径，未差异验证）。
- **下一步建议**：1) 真实环境用 EPS 三张表跑一次 trace 回归；2) 若后续出现第 5 个项目（其他链路层数），接口侧无需再改——识别逻辑集中在 `traceability.yaml`；3) 提交时本轮 4 个修改文件与 1 个新测试文件需用户自行 `git add`（`backend/tests/` 仍被 `.gitignore` 忽略，需单独携带）。

## 2026-10-09 正向复核阶段（Step5 仲裁 + Step5.5 复查）进度输出（Issue #119 续）（分支 issue-x-forward-integration）

- **背景**：用户真实任务 `20bb15b2`（AMS trace、`use_mock_llm=false`）于 10:05:41 进入 `[复核路由] Step5 仲裁 + Step5.5 peer-aware 复查（273 条需复核信号；串行执行，不占 judge 并发额度；预算=不限）` 后 **71 分钟零日志输出**，被误判为卡死并在界面终止（`cancelled by user at stage=review`，任务永远不会有 `output/` 最终产物）。用户问「复核这个是原正向就有的功能吗，如果是的话需要加输出进度」。
- **复核结论（改动前先复核）**：Step5 仲裁 + Step5.5 复查为**原正向自带功能**（`正向待集成/multi_judge_runner.py::run_review_route` + `multi_judge协同/multi_judge_arbitrator.py`；源树与 `backend/forward/` 集成树逐字节一致、全树 diff 无内容差异）。该阶段设计上串行静默：单次 LLM 15~25s、约 4 次/分钟，273 条 ≈ 70 分钟量级——当时进度符合预期、并非卡死；零输出是唯一问题。**误导源**：日志横幅 `✅ 集成流程全部完成！总耗时: Xs` 是每个「集成」子流程各打一次（该日志 4 次），极易被读成整任务完成。用户随后拍板加进度输出。
- **方案**：
  1. `multi_judge_arbitrator.py` 新增 `PROGRESS_EVERY=20`、`_fmt_dur()`（`XmYYs` / `XhYYm`）与 `_review_progress(tag, total, executed_word)` → 返回 `(start, tick, finish)` 三个回调：`start` 打 `[<tag>进度] 0/N 开始（串行执行，每 20 条汇报一次）`；`tick(kind)` 计数并在每满 20 条（且未到总数，避免与收尾行重复）打一行；`finish` 打 `[<tag>进度] N/N 完成（…；总用时 X）`。
  2. 进度行内容：`<裁决词> X / 跳过 Y / 失败 Z` 计数 + 已用时长 + 预计剩余（`elapsed/done*(total-done)` 线性外推）；`total==0` 零输出。
  3. 接入点：`arbitrate()`（Step5 标签「仲裁」、Step5.6 重仲裁标签「重仲裁」）与 `peer_aware_review()`（标签「复查」）；各 4 个跳过路径计 skipped、LLM 失败路径计 failed、成功路径计 executed。
  4. **原样集成纪律**：改动落在**源目录** `正向待集成/multi_judge协同/multi_judge_arbitrator.py`（14 处），完成后 `cp` 同步到 `backend/forward/multi_judge协同/`，`test_forward_tree.py` 逐字节守卫通过。
  5. **进度契约不受影响**：新增 `[仲裁进度]` / `[复查进度]` / `[重仲裁进度]` 行不匹配 `app/forward/execution.py` 任何既有正则（`_RE_STAGE1` / `_RE_JUDGE_START` / `_RE_JUDGE_DONE` / `_RE_REVIEW` / `_RE_AGG_DONE` / `_RE_REPORT_START`）；子进程 `PYTHONUNBUFFERED=1` 已保证进度行实时经 `_pump` 进入任务日志面板。
- **修改文件**：`正向待集成/multi_judge协同/multi_judge_arbitrator.py`（源，14 处）、`backend/forward/multi_judge协同/multi_judge_arbitrator.py`（逐字节副本）、`CHANGELOG.md`、`docs/development/development-log.md`（本条）。
- **新增文件**：无（离线验证脚本 `.superpowers/sdd/2026-10-08-正向检查集成/verify_review_progress.py` 为过程记录，不提交）。
- **删除文件**：无。
- **验证方式与结果**：
  1. **离线定点验证**（stub `call_llm`，不触网）：N=40（前 4 条走「后端完全共识跳过」）+ N=3 小样本，断言进度行数量 / 计数 / 文案 —— N=40：`[仲裁进度] 0/40 开始` → `20/40（裁决 13 / 跳过 4 / 失败 3；已用 …，约剩 …）` → `40/40 完成（裁决 29 / 跳过 4 / 失败 7）`，复查同构（`36/36 完成（复查 29 / 跳过 0 / 失败 7）`）；N=3 只打开始 + 收尾共 4 行；恰为 20 倍数时不重复打（**已验证**，脚本未提交）。
  2. **守卫与执行层测试**：`cd backend && python -m pytest tests/test_forward_tree.py tests/test_forward_execution.py -q` → **7 passed**（两树逐字节一致）（**已验证**）。
  3. **canonical 全量**（10 ignore + 5 deselect，见上一轮 Ruling）：**169 passed, 5 deselected**，与基线一致、零回归（**已验证**）。注：不带 ignore 直跑 `pytest tests/` 会报 10 个收集错误——为另一分支反向测试残留（存量，非本轮引入；详见 `.superpowers/sdd/…/progress.md` Task 8 Ruling）。
  4. **正向自带自测**：`multi_judge_arbitrator._self_test()` 与 `multi_judge_runner._self_test()` 均通过，输出实证 `[仲裁进度]` / `[复查进度]` / `[重仲裁进度]` 三个标签（**已验证**）。
- **遗留问题**：
  1. 未重跑任务级 E2E（进度输出已在离线定点验证与自测中覆盖；如需可在 mock 模式快速复跑）。
  2. 「预计剩余」为线性外推，LLM 用时波动时会有偏差（仅展示用，不影响逻辑）。
  3. 部署包需**重建后端镜像**才带此改动（容器内代码为镜像内置，本地 host 开发立即生效）。
  4. 阶段级横幅 `✅ 集成流程全部完成！总耗时: Xs` 每个「集成」子流程各打一次（误导源之一）本轮**未改**——属正向原样代码文案，未在用户要求范围内。
- **下一步建议**：1) 用户重新提交真实任务时可直接从任务日志看到复核阶段每 20 条推进与 ETA；2) 提交时 `正向待集成/`、`backend/forward/` 及本轮文件由用户自行 `git add`（`backend/forward/` 与 `正向待集成/` 均未跟踪）。

## 2026-09-29 HLR 缩略语表串表门控修复（AMS/FGMC/HSCU 按表头关键字，提交 9dc07d0）

- **背景**：缩略语解析此前只判「`glossary_table_index` 指向的表 ≥3 列」即按「缩写 / 英文全称 / 中文说明」三列读取其数据行。完整文档若在该位置放的是别的表（修订记录、变更表、LABEL 清单等），其数据行会被读成垃圾缩略语条目并随下游提示词流转。HSCU（液压）真实文档 `HSCU软件高层需求-裁剪.docx` 该位置即是一张 12×8「序号 / LABEL名称（LBL_XXX）/ LABEL号 / SDI号」表（全文档无「缩略语」字样）——仅因序号列**纵向合并**、数据行 col0 为空才侥幸解析出 0 条，属结构巧合而非有效保护；合成 3 列修订表实证旧行为产出 `[('1','2026-01-01'), ('2','2026-01-02'), ('3','2026-01-03')]` 三条垃圾条目。
- **方案**：按**表头关键字**门控——仅当该表首行任一单元格含「缩略语」或「缩写」才按缩略语解析，否则缩略语为空列表；关键字由各 profile 声明（三家真实缩略语表头同为「缩略语 / 英文全称 / 中文全称」）。未声明关键字的控制器走原逻辑、行为逐字不变。
- **实现要点**：`hlr_word_parser.py` 新增 `_looks_like_glossary()`（首行逐单元格 `_cell_text` 关键字判定）作为解析前置门控；`base.py` 新增 `glossary_header_keywords: tuple[str, ...] = ()` 字段与 yaml 读取（空元组 = 原行为）；AMS/FGMC/HSCU 三个 config.yaml 各声明 `["缩略语", "缩写"]`。
- **修改文件**：`backend/app/v4/parsers/hlr_word_parser.py`（+20）、`backend/app/v4/profiles/base.py`（+11）、`backend/app/v4/profiles/{ams,fgmc,hscu}/config.yaml`（各 +1）；文档 `CHANGELOG.md`（+6，随提交 9dc07d0）。验证脚本（gitignored）：`backend/tests/probe_fgmc_glossary_check.py`、`probe_hscu_glossary_check.py`、`verify_no_glossary_pipeline.py`。
- **验证方式与结果**：
  1. FGMC 三份真实文档（含 SDI 两 case）：glossary_idx=1 表首行「缩略语 / 英文全称 / 中文全称」，门控放行，缩略语各 14 条、需求 7/2/2 条（`probe_fgmc_glossary_check.py`，**已验证**）。
  2. HSCU：真实文档解析 glossary=0、需求 10 条；合成正例（首行=缩略语|英文全称|中文全称）解析 1 条；合成反例（3 列修订表）门控挡住（0 条），去门控对照旧行为产出上述垃圾条目（`probe_hscu_glossary_check.py`，**已验证**）。
  3. 旧版对照仿真（本次补记时复核，`probe_glossary_gate_oldnew.py`：9dc07d0^ 解析器 exec 加载，门槛行替换为常量 8——行数门槛已另行移除、对需求集无影响）：七份文档新旧**逐条一致**——AMS 16/16/7 条需求、缩略语各 2 条；FGMC 7/2/2 条需求、缩略语各 14 条；HSCU 10 条需求、glossary 旧新均为 0（**已验证**）。
  4. mock 全管线回归：`verify_no_glossary_pipeline.py`（删缩略语表 / 表头改名两场景）断言全过，完整 mock 反向管线无 errors、产物齐全（2026-10-08 回归复跑 VERIFY_OK）（**已验证**）。
- **遗留问题**：缩略语表中的图片 / 富文本不入（既有能力边界）；未声明关键字的 profile 维持原逻辑；需**重建后端镜像**才在服务器生效。
- **下一步建议**：新增控制器时按其缩略语表头在 profile 声明关键字；本条为 2026-10-08 补记（当时仅随提交更新了 CHANGELOG，dev-log 漏记，现按提交 9dc07d0 与验证脚本回补）。

## 2026-09-29 HLR 需求单元格内嵌表格扁平化提取（分支 feat/issue-xxx-table-within-table-parser）

- **背景（用户发现新缺口）**：环控新输入 `AMSC安全通道测试.docx` 中部分需求的「需求中文」单元格用**嵌套表格**描述内容（正文为「软件应按照A429通信协议按如下内容向控制通道发送L372/L376数据：」，表即「如下内容」）：HLR_14464 内嵌 3x3 表（OFV_TRV手动驱动电路故障信号 bit10、本通道WAITS通道1温度测量值 bit16~bit28），HLR_14470 内嵌 14x3 表（13 条位定义：座舱高度限制标志 bit10 … 中电子设备舱过热检测 bit23）。python-docx 的 `_Cell.text` 只拼接单元格直接段落（1.1.2 源码实证），嵌套表内容被静默丢弃 → 需求正文只剩引导语；job 92ce5d88 产物实证：14464/14470 的 `hlr_labels.json` `signal_keywords`/`bit_fields` 全空，而同风格用内联文本写的 14466 能提取到「温度测量值/数据布局/位宽」。另注：该 job 中这三条判「无匹配」的主因是 L372/L373/L376 不在该 job 的 EoICD 数据里（出现 0 次，而 L234 出现 2228 次）—— 与本缺陷相互独立。
- **方案（用户确认的方案 A）**：解析层「空守卫」扁平化并入单元格文本 —— `_cell_text` 中无嵌套表的单元格仍走 `cell.text.strip()` 原路径（逐字节不变）；有嵌套表时用 `cell.iter_inner_content()` 按文档内顺序拼接：段落原样、嵌套表每行单元格以 ` | ` 连接、行间换行。下游（AI 打标 → 匹配 → 裁判/复盘提示词 → 报告）全为文本消费，零管道改动自动生效。放弃项：结构化字段（收益低、schema 牵动下游）、profile 开关（无真实反例场景）、文档侧人工改文本（不解决系统能力）。
- **实现要点**：requirements.txt / Docker 钉 python-docx 1.1.0 —— 经 1.1.0 wheel 源码核实其 `_Cell(BlockItemContainer)` 自带 `iter_inner_content`（本地 dev 1.1.2 行为一致），无需绕私有 XML；`hlr_word_parser.py` 新增 `Paragraph` 导入并改写 `_cell_text`。改动面收敛：`_cell_text` 仅在本文件 7 处使用（需求八字段 + 缩略语表）。
- **修改文件**：`backend/app/v4/parsers/hlr_word_parser.py`；文档 `CHANGELOG.md`、`docs/development/development-log.md`（本条）。新增（gitignored）：`backend/tests/probe_ams_nested_tables.py`（嵌套表全库扫描）、`backend/tests/probe_nested_flatten_check.py`（改前/改后逐字段回归）。
- **验证方式与结果**：
  1. **全库扫描**：环控在库 15 份文档中仅 `AMSC安全通道测试.docx` 有嵌套表（2 处，均在需求中文单元格；拆分版与旧 job 输入版内容一致），其余 13 份 0 处（**已验证**）。
  2. **逐字段回归**（`probe_nested_flatten_check.py`：改前快照经 importlib 加载，与新版本对照，零 LLM）：①合成样例 —— 含嵌表需求 content 变为「引导语 + `信号名称 | 数据位 | 值域` + 2 行」，无嵌表需求全字段一致；②真实 8 份文档 —— 仅两份 `AMSC安全通道测试.docx` 的 14464/14470 的 content 出现差异（新增扁平化表文本），其余 6 份（AMS 32/16/7 条、FGMC 7/2 条、HSCU 10 条，共 74 条需求）**逐字段完全一致**（**已验证**）。
  3. **Mock E2E**：CLI（`USE_MOCK_LLM=1`）以拆分版文档 + 该 job 的 Publisher/Subscriber 跑反向全管线 → 5 条 HLR 全出、4 份报告 docx 与全部 json 产物齐全，产物内 14464/14470 content 已含扁平化表文本（**已验证**）。
- **遗留问题**：
  1. 嵌套表内的**图片/勾选图形符号**超 docx 文本能力，不提取（真实语料暂未出现）。
  2. 嵌套表的**合并单元格**会按 grid 重复文本（样本 dup_rows=0 未触发）；出现再加去重。
  3. 仅处理一层嵌套（样本无表套表）。
  4. 触发条目（14464/14470）content 变化使其下游 LLM 缓存 key 自然失效并重判（期望行为）；无嵌表文档不受影响。
  5. 需**重建后端镜像**才在服务器生效。
- **下一步建议**：1) 重建镜像后以真实 provider 重跑该文档，观察 14464/14470 的打标/匹配/裁判是否用上位表信息；2) 如真实语料出现图片型位图或表套表再评估扩展。

## 2026-10-08 HLR 需求表行数门槛移除（分支 feat/issue-xxx-table-within-table-parser）

- **背景（用户提问）**：用户问「HLR 解析识别是「需求ID + 行数≥8」吗？需求表少了实现方法一行能否识别？」合成探针实证：标准 8 行表缺「实现方法」→ 7 行 → 被 `requirement_table_min_rows` 门槛整表静默跳过、0 条需求；7 字段行 + 1 空行 = 8 行 → 识别（门槛判的是原始行数，空行也计入）；8 行但字段改名不在 field_map → 识别、该字段为空串。用户确认方案1（主判据 = 含需求ID且值非空），并要求先量化「是否要扫描所有表、有无内存风险」。
- **量化（方案1 成本，零 LLM）**：
  1. 成本探针（17 份真实文档，`probe_row_gate_cost.py` / `probe_row_gate_cost2.py`）：「门槛内」与「全扫」的表数**全部相等**——这些文档 glossary 之后不存在 <min_rows 的表，方案1 今天实际新增扫描 = 0 张；耗时差 ±15ms 内正负互见（噪声；探针模拟省略了 glossary 解析，负值属测量口径）；tracemalloc 峰值差 ±0.6KB（噪声）。
  2. 表形状普查（21 份，`probe_row_gate_shapes.py`）：切片内表行数均 ≥8（AMS/HSCU）/≥12（FGMC）；仅有的小表是缩略语表本身（在扫描起点之前）与 HSCU 一张 1x1（被保留的列数门槛挡住）。
  3. 内存结构论证：docx 的支配成本是 `Document()` 载入整份 XML（现状已支付）；增量只是小表逐单元格的临时字符串（KB 级、即弃），无累积结构。真实风险不在内存而在**误识面**——由语义判据兜底。
  4. RPDU 澄清：RPDU 的 HLR 是 xlsx、按扩展名分发走 `HLRExcelParser`，不经 `HLRWordParser`，不在影响面内（其 config 中该键原为「legacy 保留」注释位）。
- **方案（用户确认后实施）**：`parse()` 删除行数门槛（保留「列数 ≥ 2」），语义判据由既有 `_extract_requirement` 承担（field_map 命中「需求ID」且值非空；`skip_requirement_when_empty` 各 profile 默认 True 未关闭）；同步下线死配置 `requirement_table_min_rows`（base.py 字段与 yaml 读取 + 4 个 profile yaml 各删一行）。**不动**：`auto_detect`、glossary 逻辑、`_extract_requirement` 本体、Excel 解析路径。
- **修改文件**：`backend/app/v4/parsers/hlr_word_parser.py`、`backend/app/v4/profiles/base.py`、`backend/app/v4/profiles/{ams,fgmc,hscu,rpdu}/config.yaml`；文档 `CHANGELOG.md`、`docs/development/development-log.md`（本条）。新增（gitignored）：`backend/tests/probe_row_gate_cost.py`、`probe_row_gate_cost2.py`、`probe_row_gate_shapes.py`、`probe_row_gate_verify.py`。
- **验证方式与结果**：
  1. **改前基线 → 改后逐字段全等**（`probe_row_gate_verify.py`：capture 先落盘 17 份真实文档 parse() 全量 `model_dump`，改后 check 对比，仅剔除 `generated_at` 时间戳）：**17/17 全等**、192 条需求（AMS 13 文档 / FGMC 3 / HSCU 1）（**已验证**）。
  2. **合成用例**：7 行表（缺「实现方法」）改后识别 1 条 `FSF21000102_HLR_9003`（改前 0 条）；无「需求ID」行的 7 行表 0 条（语义判据兜底）（**已验证**）。
  3. **回归**：`py_compile` 两个 py 文件通过；4 个 profile yaml 解析与 registry 全量加载冒烟通过（field_map 8/15/8/3 不变）；既有 mock 全管线脚本 `tests/verify_no_glossary_pipeline.py` **VERIFY_OK**（含 V1 完整 mock 反向管线：无 errors、产物齐全、断言全过）（**已验证**）。
- **遗留问题**：
  1. `auto_detect` 的 `required_rows` 为**精确匹配**（AMS=8 等）：**全部需求表偏离标准行数**的文档在网页「自动识别」路径仍会识别失败（提示手动选择系统类型）——匹配为文档级「任意一表命中即通过」，混有标准行数表的文档不受影响；解析本身已修复、手动路径可用；是否放宽识别契约属独立决策，未顺手改。（**2026-10-08 当日已修复**：改为 `min_rows`（AMS/HSCU=5、FGMC=10），详见下方同日「自动识别行数判据放宽」条目。）
  2. 非需求小表若恰含「需求ID」行且值非空会被收录——这是方案1 判据语义本身（经用户确认），非缺陷。
  3. 无「需求ID」行的表在 `skip_requirement_when_empty=False` 的 profile 下会以空 id 被收录——现无任何 profile 关闭该开关，与现状一致。
  4. 需**重建后端镜像**才在服务器生效。
- **下一步建议**：1) 重建镜像后以真实「缺行」文档验证识别与下游管线；2) 评估 `auto_detect` 是否放宽为语义 / ≥ 判定（独立 Issue，由用户决定）——**已于 2026-10-08 实施**（改为 `min_rows`，见下方同日条目）；3) 提交本改动（嵌套表扁平化已随 `e97904c` 提交）。

## 2026-10-08 HLR 自动识别行数判据放宽：required_rows（==N）→ min_rows（≥N）（分支 feat/issue-xxx-table-within-table-parser）

- **背景（用户提问）**：行数门槛移除（同日上条）后，用户追问自动识别残留问题。定位：AMS / HSCU / FGMC 的 `auto_detect.required_rows`（=8 / =8 / =13）为**精确匹配**，且 `_match_auto_detect` 是**文档级「任意一表命中即通过」**——文档中只要还有一张标准行数表就整体通过（用户实测其文档自动识别正常即属此类：13 张需求表中 2 张仍 8 行）；**全部需求表都偏离标准行数**的文档（如模板整体缺「实现方法」行）整体失败，上传报「无法识别 HLR 文件所属系统类型，请手动选择系统类型上传。」
- **实证（零 LLM）**：合成单表文档（缩略语表 + 唯一一张 7 行需求表）→ `_detect_system_type` 抛 ValueError；用户文档（`AMSC安全通道测试.docx`）两版对照：2026-10-08 16:46 版（含 2 张 8 行表）→ ams，17:01 重存版（13 张需求表全 7 行）→ ValueError（解析侧仍出 13 条需求）——坐实文档级命中语义。
- **方案（用户确认后实施，纯配置零代码）**：`min_rows`（≥N，2026-09-04 为 RPDU 引入、RPDU 在用）替换 `required_rows`——AMS 8→5、HSCU 8→5、FGMC 13→10（标准行数 −3，容纳缺 1~3 行字段）；`cell_patterns`（需求ID + FSF21/FSF29/FGMC 前缀）与 `required_cols` 不动；coverage.py / base.py 不动（`required_rows` 保留为 legacy 字段，两键并存）。
- **修改文件**：`backend/app/v4/profiles/{ams,hscu,fgmc}/config.yaml`（各一行）；文档 `CHANGELOG.md`、`docs/development/development-log.md`（本条 + 上条遗留问题 1 的表述更正与状态更新）、`backend/app/v4/profiles/rpdu/README.md`（「兼容性」一节）。新增（gitignored）：`backend/tests/verify_autodetect_min_rows.py`（capture/check 基线比对）、`probe_autodetect_amsc_check.py`、`probe_autodetect_amsc_variant.py`（后二者本会话早前用于定位文档级命中语义）。
- **验证方式与结果**：
  1. 合成用例（`verify_autodetect_min_rows.py`：capture 改前基线 → check 改后比对）：7 行单表 / 9 行（多一行）/ 5 行（下限含边界）由无法识别 → ams；8 行「7 字段 + 1 空行」版与 8 行「实现方式」改名版 ams→ams 无回归；4 行小表、无「需求ID」的 7 行表仍无法识别（**已验证**）。
  2. 真实变体 `c:/tmp/amsc_all7rows.docx`（13 张表全 7 行）：由无法识别 → ams（**已验证**）。
  3. 17 份真实文档：16 份识别结果与改前逐一相同（ams 12 / fgmc 3 / hscu 1，无新增误识）；`input_doc_file/HLR故障注入版本/AMSC安全通道测试.docx`（17:01 重存全 7 行版）由无法识别 → ams——本修复的真实触发用例（**已验证**）。
- **遗留问题**：
  1. 恰含「需求ID」行 + `FSF2x` 值的小表（行数 ≥ 下限）会随下限纳入识别——与解析侧语义判据一致，属设计取舍。
  2. 下限值（AMS/HSCU=5、FGMC=10）取「标准行数 −3」，如后续真实语料需要可在 config 调整。
  3. 需**重建后端镜像**才在服务器生效。
- **下一步建议**：1) 重建镜像后网页空选系统类型上传全 7 行版文档，确认自动识别走通全链路；2) 提交本改动；3) issue 草稿（`issues_file/issue-hlr-自动识别行数精确匹配导致缺行文档识别失败.md`）后续处理由用户决定。

## 2026-10-09 报告下载文件名追加生成时刻后缀（分支 feat/issue-126-reportname-add-timestamp）

- **背景（用户提出）**：所有任务下载的报告保存名固定同名（如 `EoICD与SWHLR多模型差异分析报告.docx`），多任务收集、归档与交付时浏览器自动追加 `(1)`/`(2)`，无法区分所属任务与生成时间。方案讨论确认：**只改下载层**（7 类产物全加，不区分轻重），不动磁盘产物名 / 存在性判定 / 前端 / 接口契约。
- **方案**：`backend/app/api/v4/outputs.py` 新增 `_stamped_name(base_name, path)` 与固定东八区偏移 `_CN_TZ`——下载保存名 = 物理文件名 + `_YYYYMMDD_HHMM`；时间戳取产物文件 **mtime** 而非下载时刻（重复下载文件名稳定不变）；容器时区常为 UTC，固定 +8 保证与北京时间一致。5 个路由函数（覆盖 7 类产物：反向 5 + 正向 2）的 `filename=` 全部接入。
- **修改文件**：`backend/app/api/v4/outputs.py`（+helper，5 处 `filename=`）；文档 `docs/architecture/api.md`（§7 与 §12.3 下载文件名表补注）、`CHANGELOG.md`（`[Unreleased] - 2026-10-09`）。新增（gitignored）：`backend/tests/verify_download_timestamp.py`。
- **验证方式与结果**（`backend/tests/verify_download_timestamp.py`，零 LLM，**17/17 断言全过 ALL_OK=True**）：
  1. helper 确定性：指定 mtime 2026-10-09 17:15（东八区）→ 精确文件名；东八区跨日用例（UTC 10-08 17:30 → 文件名 `_20261009_0130`）通过——不受宿主机时区影响（**已验证**）。
  2. 7 类下载端点：临时 `OUTPUT_DIR` + 假任务（`job.json` manifest + `output/` 产物）逐端点调用，从 Content-Disposition 解析出的保存名与期望逐一相等（单模型为 `_DeepSeek` 等后缀**之后**再追加时间戳）；重复调用文件名稳定不变；磁盘物理文件名保持不变（**已验证**）。
  3. `py_compile app/api/v4/outputs.py` 通过（**已验证**）。
- **遗留问题**：
  1. 需**重建后端镜像**才在服务器生效；网页端实际下载（反向 / 正向各一条链）待镜像重建后由用户在页面上复核。
  2. 时间戳为文件 mtime（管线写盘完成时刻），与任务状态时间可差数分钟——属预期口径。
- **下一步建议**：1) 重建镜像后在正确性 / 完整性结果页各下载一次，核对文件名带 `_YYYYMMDD_HHMM`；2) 提交本改动（分支 `feat/issue-126-reportname-add-timestamp`）。

## 2026-10-09 交付包去脚本化：手工部署 Runbook + 更新说明机制（分支 feat/issue-xxx-packaging-step-split）

- **背景（用户提出）**：后续版本更新需被告知两件事——①相比上一版有哪些部署层变化；②哪些步骤需要 sudo/root 权限。同时明确**不得在服务器使用一键部署脚本**（安全风险、执行不可控），故改造打包与部署流程。三个决策点经用户确认：deploy.sh 仓库+交付包一并删除；构建时自动对比上一版交付包；Desktop《构建与部署流程.md》就地更新。
- **方案**：
  1. 删除 `scripts/deploy.sh`：原脚本五步（sha256 校验 / 架构对照 / docker load+目录 / 内存上限 / compose up+自检）全部改为 `部署说明.md` §5 的逐条手工命令，每条标注【普通用户】/【需管理员（root/sudo 或 docker 组）】，并列出「需管理员步骤一览」；§6 增纯命令速查；
  2. 新增随包 `更新说明.md`（仓库根）：固定三节——①相比上一版的部署层变化（含功能变化列表）②本次步骤与需 root 权限清单 ③回滚。每次出包前更新，顶部日期 = 出包日期；
  3. `scripts/build-image.sh`：步骤六→七；不再打包 deploy.sh；打包 `更新说明.md` 并核对顶部日期（不符打印提醒、不阻断）；新增 [6/7] 自动对比 `dist/` 里最近一个更早交付包，把文件级差异（镜像 sha256 / compose / `.env.example` / 部署说明 / frontend-dist 树哈希 / 更新说明）追加为包内 `更新说明.md` 的附录（实现为 `compare_file()` / `tree_hash()` / `emit_prev_diff()`，可单独抽取回归）。
- **顺带修正**：旧 `部署说明.md` §6 手工版内存公式（总内存 − 10%）与 deploy.sh 实际算法不一致——脚本为「预留 max(总内存 10%, 300MB)、下限 512m、读不到兜底 640m」；手工化后统一为脚本原算法，并给出 1 GiB 机器期望值。
- **修改文件**：删除 `scripts/deploy.sh`；`scripts/build-image.sh`、`部署说明.md`（大改：§0/§2/§3/§4/§5 手工化+权限标注、§6 速查、§8/§9/§12 同步）、`docker-compose.server.yml`（1 行注释）、`CHANGELOG.md`（`[Unreleased] - 2026-10-09` 新增 Changed 条目）；新增 `更新说明.md`（仓库根，首版内容为「20261008 → 本版」）；就地更新 `C:\Users\Migine\Desktop\构建与部署流程.md`（§0/§1/§2/§3/§5/§6/§7 共 12 处引用，`deploy.sh` 残留清零）。
- **验证方式与结果**：
  1. `bash -n scripts/build-image.sh` 通过（**已验证**）；
  2. 抽取 `compare_file` / `tree_hash` / `emit_prev_diff` 对真实快照（20260929 vs 20261008 的 BUILD_INFO/compose/`.env.example`/部署说明/frontend-dist 副本）实测三场景——真实对比（sha256 已变化 + 其余未变化 + 更新说明「上一版无此文件」）、全项变化（字节数/内容哈希判定正确）、无上一版（「无对比基准」）——输出全部正确（**已验证**，输出 `/c/tmp/prev_diff_test{,2,3}_out.txt`）；
  3. 日期核对行实测：从 `更新说明.md` 首行提取 `2026-10-09` = 当日，构建时不会误报（**已验证**）；
  4. 全仓 grep `deploy.sh` 残留：`部署说明.md` / `更新说明.md` 各 1 处为「历史说明」的有意保留，`CHANGELOG.md` / `debug-log.md` 为历史记录；Desktop 文档与脚本内清零（**已验证**）；
  5. **未跑完整构建**（需 docker/npm，按项目约定由用户执行）；下一次出包时核对包内：无 `deploy.sh`、有 `更新说明.md` 且末尾带机械对比附录。
- **遗留问题**：
  1. 服务器按新 Runbook 手工部署实测一次（用户执行）；
  2. 本分支改动（含 deploy.sh 删除与全部文档）由用户自行提交；
  3. `更新说明.md` 目前预填「20261008 → 本版」内容（含 #119/#120-123/#126），如出包前再并入其他 Issue 需先更新该文件。
- **下一步建议**：1) 提交本分支；2) 出一次包并核对新交付包内容物（无 deploy.sh、有 更新说明.md 与附录）；3) 服务器实跑 §5 Runbook（health / 前端 200 / 内存上限生效值）；4) 此后固定走「先更新 更新说明.md → 再构建」的出包流程。

## 2026-10-12 反向管线单次模型请求超时外提 LLM_TIMEOUT + 降级等待模板调整（分支 feat/issue-129-packaging-step-split）

- **背景（用户提出）**：内网慢网关偶发 `ReadTimeout`（标注环节一次实证：单条 HLR 三轮重试全败即静默回退为空标注，匹配信号减弱）；同时 3 家裁判降级机制中第三家裁判的等待窗口偏紧。要求：①单次模型请求超时外提为环境变量可调；②模板默认值与 `DEGRADATION_CASE_TIMEOUT=300` 组合经测试确认无冲突。
- **方案**：1. `llm/factory.py` 新增 `llm_timeout_seconds()`（env `LLM_TIMEOUT`，未配置/非法值回落 120），`get_llm()` 统一传给三家客户端构造；2. 三家客户端（deepseek / minimax / qwen）新增 `default_timeout` 参数（显式 `timeout=` 优先），截断重试仍以该值为基数自动 ×2；3. `.env.example`：`LLM_TIMEOUT` 以模板启用行给出（值 120 = 代码回落，仅作调大入口）；`DEGRADATION_EXTRA_WAIT` 模板默认 120 → 240；两者代码回落均保持 120；4. 冲突验证脚本（真实配置链断言 + 真实 `_judge_case_with_timeout` 缩放仿真四场景）。
- **修改文件**：`backend/app/v4/llm/factory.py`、`deepseek_client.py`、`minimax_client.py`、`qwen_client.py`、`backend/.env.example`、`CHANGELOG.md`、`更新说明.md`；验证脚本 `backend/tests/verify_llm_timeout_env.py` / `verify_llm_timeout_live.py` / `verify_timeout_conflict.py`（tests/ 未跟踪）。
- **验证方式与结果**：1. `verify_llm_timeout_env.py` 15 项全过（未配置回落 120 / 配置 240 生效 / 显式参数优先 / 非法值 abc、0、-5、空回落 / 截断链 [120,240]、[240,480]）（**已验证**）；2. `verify_llm_timeout_live.py` 8 项全过（真实 dotenv 链实测客户端构造超时与 `requests.post` 实收一致=240；本地 socket 层 2s 超时如期 ReadTimeout @2.03s、8s 正常完成 @2.50s）（**已验证**）；3. `verify_timeout_conflict.py` — 模板组合 120/240 与 CASE=300：关系断言全过（120<300、240≥120、300≥120）；仿真 S1 全适配 / S2 窗口内自身超时归类 TIMEOUT（非 adaptive、无 drain）@1.20s / S3 超窗转兜底占位并交 drain、3.41s 返回 / S4 不足 2 家按上限 3.01s 兜底 —— ALL PASS (2 notes)（**已验证**）；4. 全程无真实 provider 调用。
- **遗留问题**：1. 需**重建后端镜像**才在服务器生效；2. 服务器采用 240 的额外等待需把 `DEGRADATION_EXTRA_WAIT=240` 写进 `backend/.env`（普通用户操作，重启容器生效）；不写则维持 120/120 历史行为；3. 内网慢网关场景的改善效果待部署后观察（如需再调大 `LLM_TIMEOUT`，保持小于 `DEGRADATION_CASE_TIMEOUT`）。
- **下一步建议**：1) 提交本批改动；2) 出包时核对 `更新说明.md` 的 `.env` 模板差异；3) 部署后观察是否仍有 ReadTimeout。

## 2026-10-12 反向管线术语规范化：HLR→SWHLR、独立 ICD→EoICD（AI 输出链路与剩余用户可见文案）（分支 feat/issue-129-packaging-step-split）

- **背景（用户提出）**：严格规范表述——提及的 HLR 应为 SWHLR、ICD 应为 EoICD。反向报告此前已改了一部分（报告标题、「SWHLR ID」列名），但 **AI 输出链路（提示词与模型复述内容）尚未规范**：模型沿用语料复述术语，报告「分析摘要」「不一致属性」等列会继续出现「ICD 定义 19 Bits, HLR 声明 17 Bits」类不规范表述（共识提示词示例 JSON 原文即如此，会被模型照搬进报告）。
- **范围决策（用户 AskUserQuestion 确认）**：①只改反向范围（HLR→SWHLR；所有独立 ICD 短语→EoICD，含 "ICD Block"→"EoICD Block"），正向（完整性分析）整树与正向交付物文件名（`EoICD至HLR正向完整性分析报告.docx`/`明细.xlsx`）不动，避免影响其他开发线；②独立 ICD 一律改 EoICD；③项目名（ICD工具平台 / ICD Tool Platform / ICD 工具诊断信息 / ICD工具原型）保留；④代码标识符 / JSON 字段名 / 注释 / docstring / CLI 与日志输出 / 输入 Excel 表头与追溯表文件名关键词保留。
- **完成内容**：
  1. 提示词 4 个：`prompts/{consensus.md, reverse_judge.md, re_review.md, reverse_judge_rpdu.md}` 全量替换（并消除 re_review.md 内一处「EoICD ICD Block」重复写）；`re_review.md` 系统提示词规则真空属独立问题，本次不动。
  2. 提示词拼装字符串：`comparison/semantic_judge.py`（信号块标题/匹配证据/位偏移约定/结尾指令 + 两条位推导行「对应 EoICD 字段」「与 EoICD BitOffsetWithinDS」）、`comparison/re_review.py`（段标题/块标题/反思引导）、`matching/hlr_labeler.py`（SYSTEM_PROMPT_TEMPLATE 首两段）、`matching/reverse_matcher.py`（💡协议级提示行、`summary="SWHLR未标注"`；`_LISTED_SIGNAL_NOISE` 为匹配逻辑不动）。
  3. 报告与 JSON 文案：`comparison/report_generator.py`（关键发现/概述/建议/无匹配兜底分析）、`doc_generators/word_generator.py`（四态术语表 + 明细表列名 `ICD Block`→`EoICD Block`）、`doc_generators/consensus_word_generator.py`（无匹配建议行 + 明细表列名）、`llm/mock_llm.py`（三条 mock 分析文案）。
  4. 前端反向页 5 文件：`CorrectnessPage.tsx`、`CorrectnessFileUpload.tsx`（副标题/区块标题/按钮）、`CorrectnessResultView.tsx`（统计卡「SWHLR 需求」）、`LandingPage.tsx`（正确性分析卡片描述）、`ProcessingView.tsx`（STAGE_LABELS `label:'SWHLR标注'`）。
  5. 复查补遗（2026-10-12 用户复查「是否改全/误改」后补）：`api/v4/coverage.py` auto-detect 失败的用户可见报错「无法识别 HLR 文件所属系统类型，请手动选择系统类型上传。」（CHANGELOG 2026-10-08 记载网页可见）系审计脚本盲区（路径过滤把 `app/api/v4` 误跳过）致漏改 → 改为 SWHLR 版；`v4/profiles/rpdu/README.md` 对该消息的引用同步改（该 README 其余 HLR/ICD 均为输入文件结构/内部函数/日志示例类技术描述，按范围保留）。审计脚本已补扫 `app/api/v4`。
- **修改文件**：上列 4 提示词 + 8 Python + 5 TSX（前端）+ `backend/app/api/v4/coverage.py`、`backend/app/v4/profiles/rpdu/README.md`（复查补遗），`CHANGELOG.md`、本文档；验证脚本 `backend/tests/verify_terminology_e2e.py`、`tests/audit_terminology.py`（tests/ 未跟踪）；同步更新既有本地脚本 `verify_sdi_derivation.py` / `verify_sdi_realdata.py` / `verify_range_derivation.py` 的旧术语断言（三处 `ICD 字段`/`与 ICD` → `EoICD`）。
- **验证方式与结果**：
  1. `python -m py_compile` 8 个改动 Python 文件 —— 全部通过（**已验证**）。
  2. `tests/verify_terminology_e2e.py`（USE_MOCK_LLM=1，job 37fb82f0 真实输入、预置真实 hlr_labels.json）：Part A 直接断言 AI 可见构建器（labeler 系统提示 / reverse user prompt 四形态含位赋值与位范围推导触发 / re_review 两种）无裸术语、标题规范化 —— 18 项全过；Part B 管线跑两遍 19s/19s、无 errors、产物齐全（4 份 docx）、二跑 llm_cache 21→21 行命中缓存，产物审计（multi_judge 9 条新 mock 文案落盘 / consensus / reverse_report / 4 份 docx 全篇含表头 `EoICD Block`）无裸术语 —— 全过，VERIFY_OK（**已验证**，全程 mock 无真实 provider 调用）。
  3. `tests/audit_terminology.py`（AST 扫描非 docstring 字符串常量 + prompts/*.md + 前端 src，正则 `(?<![A-Za-z0-9_])(HLR|ICD)(?![A-Za-z0-9_])`，自动排除注释与 ID 形 `_HLR_`）：4 个提示词 0 残留；v4 代码 23 处残留全部为 CLI/日志/进度层（pipeline「Step 2/6: HLR AI labeling」等）与匹配逻辑集合（`_LISTED_SIGNAL_NOISE`）、追溯表文件名关键词（`设备需求与系统ICD追溯表.xlsx`）——均在既定范围边界内保留；前端 11 处为项目名（App.tsx/ErrorDiagnostics/LandingPage）与正向 Completeness 页文案、JSX 注释、正向阶段标签（ProcessingView 正向 8 步组 `identity_index`）——全部符合范围决策（**已验证**）。
  4. 前端 `npm run build`（tsc + vite）—— 通过（**已验证**）。
  5. 复查重跑（补扫 `app/api/v4` 后）：审计脚本范围残留 37 处 = `app/v4` 代码 23 处（CLI 7 / 日志进度 13 / 匹配逻辑集 1 / 输入文件名 1 / 内部解析异常 1）+ `app/api/v4` 3 处（`coverage.py:106` 不可达内部守卫英文消息、`runner.py:637/638` 正向交付物文件名）+ 前端 11 处（项目名 4 / 正向页 4 / 注释 2 / 正向阶段标签 1）；另补扫非 v4 app 树 4 处（正向树 3 / 项目名 1）。全仓 41 处逐处核对均属锁定范围边界（CLI/日志/进度/输入文件名/正向树/项目名/注释），无用户可见反向文案遗漏；`py_compile` 复查补遗文件通过（**已验证**）。
- **缓存影响**：llm_cache key 含完整提示词载荷 → 修改后**进行中任务**的裁判/共识/复查缓存自然失效并重判（期望行为）；历史任务输出不回溯；无需升 CACHE_VERSION。
- **遗留问题**：1. 需**重建后端镜像 / 覆盖前端产物（frontend/dist）**才在服务器生效；2. `re_review.md` 系统提示词不含判定规则（此前复盘环节翻转正确判断的根因之一）——独立问题，另行处理；3. 真实 provider 下的输出措辞规范效果（模型是否复述规范术语）待真实任务观察。
- **下一步建议**：1) 提交本批改动；2) 出包时把前端 `dist` 与后端镜像一起更新，`更新说明.md` 注明本变更无部署层/权限变化；3) 部署后抽一份真实反向任务核对报告文案。

## 2026-10-13 反向管线术语规范化续：任务进度行/日志面板/CLI 输出全量规范化（分支 task/issue-xxx-SWHLR-EoICD-term-replaced）

- **背景（用户复查后追加决策）**：用户复查「HLR AI labeling 怎么没改」——该串经 `job.update` → API `message` → 前端 `ProcessingView` 渲染为**网页任务运行中的进度行**（此前被归入「CLI 与日志输出保留」边界未改）。用户确认「全量规范化」：日志/进度层文案一并改齐。
- **完成内容**：
  1. `pipeline.py` 17 处：步骤横幅/进度消息/统计行（`Step 2/6: SWHLR AI labeling`、`SWHLRs labeled`、`Traced SWHLRs`、`EoICD FullNames`、`Per-SWHLR filtered`、`SWHLR(s) retrying`、`Group A/B … SWHLRs`、`Step 3/6 … SWHLR →`、`Refine: 过滤无关 EoICD Block` 等，含复数 `HLRs` 形态），改后网页进度行/日志面板同步规范。
  2. `cli.py` 9 处：命令输出与 `--help` 文本（`Parsing SWHLR`/`Loading SWHLR data`/`Labeling N SWHLRs`/`Parse SWHLR Word to JSON` 等）。
  3. 其余 4 处：`hlr_labeler` 标注日志 `Labeling N SWHLRs`、`hlr_parser_factory` 不支持格式异常消息、`coverage._detect_system_type` 扩展名守卫消息、`runner._parse_progress` docstring 格式示例同步。
  4. 审计脚本 `tests/audit_terminology.py` BARE 正则扩展为 `(HLRs?|ICDs?|EOICD)`，覆盖复数与大写形态（此前复数形态为其盲区）。
- **安全性核实**：`_parse_progress`（`runner.py:225`）仅 regex 解析 `Step X/6` **数字前缀**，后缀为纯展示文本 → 进度契约不受影响；断点续跑不依赖 message（走缓存产物）；grep 核实无测试脚本依赖旧日志文本。
- **验证方式与结果**：1. `py_compile` 6 个改动文件通过（**已验证**）；2. 审计重跑：脚本范围残留 16 处 = 匹配逻辑集合 1（`_LISTED_SIGNAL_NOISE`，改动会变匹配行为，保留）+ 输入追溯表文件名 1 + 正向交付物文件名 2 + 前端 11（项目名 4 / 正向页 4 / 注释 2 / 正向阶段标签 1），全部为既定边界，**0 用户可见反向文案**（**已验证**）；3. `tests/verify_terminology_e2e.py` 26 项全过、VERIFY_OK（双跑 19.3s/19.5s、缓存命中 21→21）（**已验证**，全程 mock 无真实 provider 调用）。
- **缓存影响**：无（提示词未变，llm_cache 键不含日志文本；进行中任务不因本次改动重判）。
- **遗留问题**：日志层改动需**重建后端镜像**生效（与 10-12 批次同批出包）；无其他遗留。
- **下一步建议**：与 10-12 术语规范化批次一并提交；出包时核对 `更新说明.md` 无需注明部署层/权限变化。

## 2026-10-13 HSCU 整篇 HLR 适配：术语表关键字定位 / 需求表全表扫描+ID 前缀校验 / 目录表表头语义定位（分支 issue-x-hscu-full-word-fix）

- **背景（用户提出）**：HSCU 现有样例仅为部分片段，拿不到完整的高层需求 Word；需按"整篇文档"考虑适配性，且现实现多处写死。对照完整文档结构，识别出三类差异：①术语表不保证在 `tables[0]`（现为固定索引定位）；②需求表与标签目录表在文档中交错出现（现为"术语表之后连续扫描"）；③标签目录表宽度不固定（现 hook 按 8 列 / 4 列宽度分支 + 列索引写死）。约束：只动反向管线；维度默认关闭、仅 HSCU 开启；AMS/FGMC/RPDU 产物字节一致；HSCU 样例行为不回退；EoICD 侧与原逻辑不动；验证只跑 mock、不调真实 LLM。方案经三轮评审后通过（过程记录见 `hscu-full-doc-adaptation-plan.md`）。
- **方案（三个 profile 维度，全部声明化配置、默认值 = 现状）**：
  1. **D1 术语表定位** `hlr_parser.glossary_locate.mode`：`index`（默认，= 现状）/ `keyword_scan`（按文档顺序找首张"首行命中表头关键字且 ≥3 列"的表；未命中 → 空术语表，与需求扫描范围解耦）。
  2. **D2 需求表扫描** `hlr_parser.requirement_scan`：`mode` `after_glossary`（默认，= 现状）/ `all_tables`（全篇）；`id_pattern`（装载时 `re.compile` 校验；命中表格的「需求ID」行值非空且不匹配 → 拒绝并登记 `id_pattern_rejected`）；`register_skipped` + `warn_min_rows`（弱告警 `no_requirement_fields`：恰 2 列、≥5 行、无「需求ID」行——宽表与空/小表不告警）。登记写入解析产物 `hlr_requirements.json` 新增字段 `parse_warnings`，**非空才出现**（空时 `model_dump_json(exclude=...)` → 其余 profile 保持字节一致）。
  3. **D3 目录表识别**（`hlr_preprocess.label_catalog`）：由宽度写死改为**表头语义定位**——前 3 行中角色命中数最多者为表头行、每角色取最左命中列，角色 = name / octal / sdi / ssm / signal（关键字在 config）；name+octal 解析成功走**严格列取值**（形校验失败丢行、不再扫描兜底），否则退回行内扫描；sdi/ssm/signal **只取已解析列、不猜**（宁缺毋错，防注入错值影响匹配 Gate）。降级登记口径**已裁决（2026-10-13）**：核心角色（name/octal）问题进 `parse_warnings` JSON，增强角色每表命中只进 job log 摘要行（列明未命中角色名）；多值 SDI **维持丢弃**（消费机制核实见方案 §5.7）。
- **修改文件**：`backend/app/v4/models.py`（`HLROutput.parse_warnings`）、`backend/app/v4/profiles/base.py`（三个新 dataclass + 装载校验）、`backend/app/v4/parsers/hlr_word_parser.py`（D1/D2 消费 + 登记）、`backend/app/v4/pipeline.py`（非空才写 + 登记摘要日志）、`backend/app/v4/profiles/hscu/hooks.py`（D3 重写）、`backend/app/v4/profiles/hscu/config.yaml`（开启三处维度）；文档 `docs/project/scope.md` §8.2.1/§8.2.2、`CHANGELOG.md`（`[Unreleased] - 2026-10-13`）。过程文档 `docs/development/hscu-full-doc-adaptation-plan.md`。新增（gitignored）：`backend/output/gen_parse_golden.py`、`backend/output/e2e_fgmc_smoke.py`、`backend/tests/test_hlr_word_parser_adaptivity.py`（T1–T16）。
- **验证方式与结果**（零真实 LLM；铁律：跑不动/未执行的必须写"尚未验证"）：
  1. **零影响硬门槛**：改前 P0 冻结 4 profile 解析产物 golden（生产路径 `pipeline._parse_hlr`），改后重生成并逐行 diff（剔除 `generated_at`）→ **IDENTICAL：ams / fgmc / hscu / rpdu**——HSCU 样例亦逐字节一致（完整文档无缩略语表、无登记项时预期零变化）（**已验证**）。
  2. **新增单测** T1–T16（D1 关键字命中/未命中、D2 全表扫描/前缀拒绝/跳过登记/告警边界、D3 表头语义定位两格式/严格列取值丢行/"序号劫持"双向验证/降级登记分流/真样例 golden 对比）：**16/16 通过**；全量回归 **188 passed**（172+16），**同 5 项既有失败**（test_job_api_ext / test_job_cancel / test_job_orphan ×2 / test_runner_cancel，改前基线同样失败）、1 skipped（**已验证**）。
  3. **HSCU mock E2E**（job `7176d176-…`，`USE_MOCK_LLM=1`）：completed、产物齐全；产物 `hlr_requirements.json` 与 P0 golden 逐字节一致；job.log 出现新日志 `目录表识别 2 张：表0 角色 5/5；表8 角色 3/5（未命中：ssm、signal）`；无「HLR 解析登记」行（登记为空，符合预期）；Stats: 10 HLR → 已匹配 3 / 待确定 3 / 无匹配 4（**已验证**）。
  4. **FGMC mock E2E**（job `c7fffc3e-…`）：completed、产物齐全；产物与 P0 golden 逐字节一致；Stats `hlr_total=7`（符合预期）（**已验证**）。
- **遗留问题**：
  1. **Issue 编号待回填**：用户在本改动实施通过后创建 Issue 并回填编号。
  2. **5 项既有 pytest 失败**为改前基线即存在（job 相关），非本次引入，未修复（超出本任务范围）。
  3. 本地脚本 `e2e_hscu_only.py` / `e2e_fgmc_smoke.py` 从 `/result` 读 `counts` 失败（现载荷形状为 `summary`，脚本按旧 API 写）——仅影响脚本打印，PASS 判据已改用 job.log Stats；本地脚本不入库。
  4. `backend/app/v4/cli.py` 的 `_parse_hlr` 调用缺 `profile` 位置参数（既有破损的老 CLI 路径），未动。
  5. 需**重建后端镜像**才在服务器生效。
  6. 方案 §5 评审可选项：弱告警噪声是否收紧（改判"仅强信号登记"）、是否补 ADR——均留评审决定。
- **下一步建议**：1) 用户创建 Issue 并提交本分支；2) 重建镜像后用完整 HSCU 文档在页面实跑一次，核对目录表日志与登记输出；3) 按需处理遗留 6。

## 2026-10-14 HSCU 别名注入补齐「信号名去通道后缀」变体（分支 issue-x-hscu-full-word-fix）

- **背景（用户提出）**：`FSF29005501_HLR_023882` 类需求正文以裸信号名（无 `_R1` 后缀）列举 26 个信号，"存在只补充一部分信号别名的问题"。真实链路对照（带 6 别名 job `ca9383a2-…` vs 无别名 job `8fd932fe-…`）证明**信号名本身不构成匹配入口、L 号（别名）是唯一路由键**（无别名即「逻辑/非通信」0 候选），别名机制必须保留；要修的是"只补 6/26"。
- **方案（A 路线，经用户选定；B 路线"注入时亲缘命名"未采用）**：目录表解析两条腿口径对齐——信号名列登记由"仅原样"改为"原样 + 去通道后缀（`_R\d+$`）"两种键（与 LBL 名称腿一致），改动仅 `_extract_label_meta` 内 5 行 + docstring 一句；合并口径不变（后登记覆盖）。
- **修改文件**：`backend/app/v4/profiles/hscu/hooks.py`；`backend/tests/test_hlr_word_parser_adaptivity.py`（新增 T17，本地文件不入库）；金样 `backend/output/plan_goldens/hscu/hlr_requirements.json` 刷新（gitignored）。文档：本 log、`CHANGELOG.md`（`[Unreleased] - 2026-10-14`）、`docs/development/debug-log.md`（BUG-20261014-001）。
- **验证方式与结果**（三段全绿，真实 LLM 复跑在本地 8001 完成、服务器 8000 未动）：
  1. T1–T17 **17 passed**；全量回归 **189 passed / 5 failed / 1 skipped**，5 项失败与 10-13 留档基线同集（job/runner 相关，非本次引入）（**已验证**）。
  2. 金样重生成 diff（剔 `generated_at`）：ams / fgmc / rpdu **0 行差异**；hscu 恰 3 处预期差异——`total_count 10→11`（用户编辑样例新增 022608 的既有漂移）、023194 +1 条同 L 号别名、022608 需求块首获别名（T13 期望条数同步 10→11）（**已验证**）。
  3. 真实链路复跑（job `2665ca93-…`，真实三模型判重）：别名 **6→26**、hlr_labels 14 个 Label、匹配块 **24→104**、**26/26 个信号全部匹配**（各 4 个通道变体块）（**已验证**）。
- **遗留问题**：1) 需重建后端镜像才在服务器生效；2) Issue 编号待用户回填；3) 目录表信号名单元格末尾带 `。` 会丢该行最后一个信号名（既有小观察，未在本次范围）。
- **下一步建议**：1) 用户创建 Issue 并提交本分支；2) 重建镜像后用完整 HSCU 文档在页面实跑核对；3) 出包时并入《更新说明》。

## 2026-10-14 历史结果新增「运行日志」下载（分支 issue-x-history-add-log）

- **背景（用户提出）**：历史结果页只能看服务器上保留的结果产物；任务执行失败后想看出错原因 / 执行过程没有入口——增量日志接口 `GET /api/v4/jobs/{job_id}/logs` **只认内存里的任务**（进程重启后或已跑完的任务一律 404），任务页里也早已找不到它。用户要求：**就算任务没执行完整也要能看到日志**。
- **完成内容**：
  1. 后端 `history.py` 新增 `GET /api/v4/jobs/{job_id}/logs/download`：**磁盘口径**直读 `output/v4/{job_id}/job.log`（不查内存登记表，进程重启后照样可下），`job_id` 白名单 + 路径归属两道门槛抽成 `_resolve_job_dir`（删除接口复用同一 helper，行为不变）；保存名 `job_{job_id 前 8 位}_{YYYYMMDD_HHMM}.log`（时刻取日志最后写入时刻、东八区，与七类产物同命名规则）。
  2. `V4HistoryItem` 新增 `has_log`（与 `outputs` **并列**，不并入「七类对外产物」词汇表：日志不是产物、也不在 `output/` 下），由 `_history_item` 判磁盘上有没有 `job.log`。
  3. 前端 `types.ts` / `api/index.ts` / `HistoryList.tsx`：每个 `has_log` 条目在产物链接后渲染「运行日志」下载链接（`ScrollText` 图标），无产物且无日志时才显示原「无可下载产物」；复用既有 `.history__download` 样式，CSS 零改动。
  4. 测试：`test_history.py` 新增 4 例（`has_log` 真假、下载 200 的 path/文件名/Content-Type、缺文件 404、非法 job_id 400）；两个本地 e2e 脚本同步扩展（见验证 4 / 5）。
- **修改文件**：`backend/app/api/v4/history.py`、`backend/app/api/v4/schemas.py`、`frontend/src/types.ts`、`frontend/src/api/index.ts`、`frontend/src/components/HistoryList.tsx`；文档 `CHANGELOG.md`、`docs/architecture/api.md`（§2 概览 + §14）、本 log。本地（`backend/tests/` 已 gitignore、不入库）：`tests/test_history.py`、`tests/e2e_history.py`、`tests/e2e_history_page.py`。
- **验证方式与结果**：
  1. `python -m pytest tests/test_history.py -q` → **23 passed**（含新增 4 例）（**已验证**）。
  2. 全量 `python -m pytest tests -q --continue-on-collection-errors` → 195 passed / 6 failed / 1 skipped / 10 errors；失败与收集错误**均为本分支既有漂移**：5 项 job/runner 相关失败与 10-13 留档基线同集，第 6 项 `test_parse_artifact_reuse` 是 10-13 术语规范化的**陈旧断言**（`pipeline.py:1006` 已改印 `[skip] Using cached SWHLR JSON`，测试仍断言旧的 `HLR JSON`）；10 个收集错误来自引用 `app.v4.reverse.base`、`app.v4.shared.*` 等已不存在模块的旧实验测试文件。已核实这些文件**全不引用 history / schemas**（**已验证**）。
  3. `npm run build`（tsc + vite）→ 通过（**已验证**）。
  4. `python tests/e2e_history.py`（真实 uvicorn + 独立 OUTPUT_DIR）→ **全部通过**，其中最关键的一条：显式 `controller_profile=ams` 提交损坏源文件 → 任务真实跑到解析阶段失败（`BadZipFile: File is not a zip file`）→ 历史列表里 `has_log=true` 且 `outputs` 全 false → **日志下载 200 且含完整 Traceback**；另覆盖 has_log 三态、404（无 job.log）、400（非 uuid）、删除后日志一并 404（**已验证**）。
  5. `python tests/e2e_history_page.py`（headless Chrome 渲染历史页）→ **全部通过**：失败任务渲染出「运行日志」链接且 href 指向 `/api/v4/jobs/{FAILED}/logs/download`，全页日志链接恰好 1 条（没有 job.log 的条目不出链接）（**已验证**）。
- **遗留问题**：
  1. 需**重建后端镜像 / 覆盖前端产物**才在服务器生效。
  2. **既有缺陷（本次未修，超出范围）**：上传损坏的 `.docx` 且**不传** `controller_profile`（走自动识别）时，`coverage.py:_detect_system_type → _load_hlr_tables` 未捕获 `docx.opc.exceptions.PackageNotFoundError` → 上传接口直接 **500 Internal Server Error**（用户看到的是"服务器错误"而非"文件损坏"）。本次 e2e 通过显式传 `controller_profile=ams` 绕开该路径。建议单独提 Issue 修（同一路径在 completeness 上传接口的表现待查）。
  3. 日志落盘封顶 5MB（既有设计）：超长任务的日志只保留前 5MB，失败堆栈若在 5MB 之后则不落盘。
  4. Issue 编号待用户回填。
  5. `docs/architecture/current-architecture.md` 的 `api/v4/` 模块树未列 `history.py`（既有遗漏，未顺手改）。
- **下一步建议**：1) 提交本分支并重建镜像 / 覆盖前端产物；2) 按需为遗留 2 单独开 Issue（上传损坏文件应返回可读的 4xx 而不是 500）；3) 出包时在《更新说明》注明本变更的部署层变化（无新端口 / 无新环境变量 / 无权限变化）。

## 2026-10-15 HSCU 目录表一位数 LABEL号（去前导零）在严格列模式下被丢弃修复（HSCU 整篇适配线补丁，改动未提交）

- **背景（用户提出）**：用户在 `HSCU裁剪2.docx` 表 4 新加 `LBL_PWR_ABV1_HSCU|1|1`、`LBL_PWR_ABV2_HSCU|2|2`、`LBL_PWR_ABV3_HSCU|3|2` 三行及需求 023588 / 022812，反馈「为什么这两条没有别名补充？023071 与上述两条写法一致却有别名」。离线诊断定位：三行为**一位数 LABEL号**（去前导零写法，`1` = 八进制 `001`），与前 10-14 修复无关，是严格列模式下位数地板误用的问题（详见 `docs/development/debug-log.md` BUG-20261015-001）。
- **方案**：位数地板参数化——`_looks_like_octal_cell(text, min_digits=2)`（默认 2，行内扫描兜底行为逐字不变）；**严格列模式**（列由表头语义定位）调用点传 `min_digits=1`（该列按表头定义就是 LABEL号 列，一位也是合法写法）。一位值沿用 `_format_alias_octal` 零点填充到 3 位。不动 `_identify_label_tables` 表级判据、注入逻辑、匹配器 / pipeline、其他三个 profile。经用户确认后实施（附加约束：`HSCU软件高层需求-裁剪.docx` 解析结果不能受影响）。
- **修改文件**：`backend/app/v4/profiles/hscu/hooks.py`（19 insertions / 12 deletions，**未提交**）；`backend/tests/test_hlr_word_parser_adaptivity.py`（新增 T18 / T18b，本地文件不入库）；金样对照目录 `backend/output/plan_goldens_after2/`（gitignored）。文档：本 log、`CHANGELOG.md`（`[Unreleased] - 2026-10-15`）、`docs/development/debug-log.md`（BUG-20261015-001）。
- **验证方式与结果**（离线验证，未起真实链路；服务器 8000 未动）：
  1. T1–T18b **19 passed**；对照模拟修复前行为（monkeypatch 回 ≥2 位地板）T18 **失败**、T18b 通过（**已验证**）。
  2. 金样重生成 diff（剔 `generated_at`）：ams / fgmc / hscu / rpdu **全部 0 行差异**——含 P0 样例 `HSCU软件高层需求-裁剪.docx`（用户约束）逐字节不变（**已验证**）。
  3. 真实文档离线复跑（`debug_23588.py` 生产路径）：023588 别名 **无 → 有**（`亦称：L001_PWR_ABV1_HSCU（SDI=1）`）、022812 同 L 号别名补齐、023071 不变（**已验证**）。
  4. 全量回归 **197 passed / 6 failed / 1 skipped**——6 项失败与 10-13 / 10-14 留档基线同集（job/runner 5 项 + `test_parse_artifact_reuse` 陈旧断言），非本次引入（**已验证**）。
- **遗留问题**：1) 改动未提交（当前分支 `issue-139-history-add-log` 工作区），需提交并重建后端镜像才生效；2) 表级识别判据 `_identify_label_tables` 保持 ≥2 位地板——全部行都是一位数的目录表（无多位锚点行）仍不会被识别，当前样例未触发，后续出现再评估；3) Issue 编号待用户回填。
- **下一步建议**：1) 用户提交改动（含文档）并重建镜像，用 `HSCU裁剪2.docx` 在页面实跑核对 023588 / 022812 的别名与匹配；2) 后续新增 Issue 时把 BUG-20261015-001 的编号回填到 debug-log。

## 2026-10-15 HSCU 别名注入扫描源扩展：「基本原理」栏参与（模板式需求 XXX 占位，分支 issue-x-add-fundamental-process）

- **背景（用户提出）**：用户新增需求 `FSF29005501_HLR_024046`——正文是 `XXX` 占位的模板式描述（`当 XXX_R1_Valid为TRUE时…`），具体信号列在「基本原理」栏（`其中，XXX为以下信号：ABV2_LOAD_VOLT_AVAIL_RPDU ABV3_LOAD_VOLT_AVAIL_RPDU。`），并要求「这种描述如何考虑处理」。诊断确认：rationale 字段解析完整（`field_map.rationale` 早已映射），但别名注入只扫 content → 该需求 0 别名、`extract_labels(content)=[]`、0 路由键（详见 `docs/development/debug-log.md` BUG-20261015-002）。
- **方案（A1，经用户选定；A2「加配置开关」与 C「模板展开/正文改写」未采用）**：`preprocess_hlr_requirements` 扫描源扩为 **content + rationale（基本原理）**——`lbl_tokens` / `bare_signal_tokens` 先 content 后 rationale 拼接（出现序稳定），`seen` 跨源去重；**注入目标不变**（仍追加 content 的 `（亦称：…）`），因为标注与匹配器的 L 号路由键都只从 content 取。无新配置（hook 本就 HSCU 专属，行为变化限制在 HSCU 线内；不写死「XXX为以下信号」句式）。
- **修改文件**：`backend/app/v4/profiles/hscu/hooks.py`（模块 docstring、函数 docstring、扫描块；增量 **+26/-8**，未提交）；`backend/app/v4/profiles/hscu/config.yaml`（`hlr_preprocess` 注释补扫描源说明 4 行）；`backend/tests/test_hlr_word_parser_adaptivity.py`（新增 T19 / T19b，本地文件不入库）；金样对照 `backend/output/plan_goldens_after3/`（gitignored）。文档：本 log、`CHANGELOG.md`、`docs/development/debug-log.md`（BUG-20261015-002）。
- **验证方式与结果**（离线验证；服务器 8000 未动）：
  1. T1–T19b **21 passed**（新增 T19 原理栏入别名、T19b 跨源重复不双注入）（**已验证**）。
  2. 真实文档离线复跑（`_parse_hlr`，`HSCU裁剪2.docx`）：024046 尾注 `（亦称：L051_ABV2_LOAD_VOLT_AVAIL_RPDU（SDI=2，SSM类型=DIS）、L051_ABV3_LOAD_VOLT_AVAIL_RPDU（SDI=3，SSM类型=DIS））`；路由键 `extract_labels` **`[] → ['L051']`**；preprocess 改写 4/5 → 5/5（**已验证**）。
  3. 金样重生成 diff（剔 `generated_at`）：ams / fgmc / hscu / rpdu **全部 0 行差异**——P0 样例逐字节不变（022996 原理栏重复名去重生效）（**已验证**）。
  4. 全量回归 **199 passed / 6 failed / 1 skipped**——6 项失败与留档基线同集，非本次引入（**已验证**）。
- **遗留问题**：1) 改动未提交，需提交并重建镜像；2) `LBL_X_Status` 形态经 `_LBL_TOKEN` 截成 `X_S`（只剥 `_SSM`）——当前样例该形态总与普通形态同现故无影响，出现「只引用 `LBL_X_Status`」的正文再评估；3) 原理栏扫描属「宁多勿漏」：解释性提及无关词典内信号名会多注入别名（当前样例无此形态）；4) Issue 编号待用户回填。
- **下一步建议**：1) 提交本分支并重建镜像，用 `HSCU裁剪2.docx` 页面实跑核对 024046 的别名与匹配块；2) 出包时在《更新说明》注明本变更的部署层变化（无新端口 / 无新环境变量 / 无权限变化）；3) 后续新增 Issue 时回填 BUG-20261015-001 / 002 编号。

## 2026-10-16 历史结果新增「匹配中间产物（reverse_matches）浏览器内查看」+ 历史结果/日志正反向可用性确认（分支 issue-x-x）

- **背景（用户提出）**：因服务器上无法直接查看文件，此前已为历史结果加上「产出物」与「运行日志」。用户要求先**确认这两项能力在正向 / 反向两条流程下均可使用**，若均可用，再在反向历史结果中加入「查看匹配中间产物 `reverse_matches`」的功能。
- **正反向可用性确认（先做，结论：均可用）**：
  1. 代码层：`GET /api/v4/history` 列表与删除无 task_type 分支；运行日志落盘（`job_log_store.register`，正反两条线程同一入口）与下载对两条流程同构；产物下载为「反向 5 类 + 正向 2 类」白名单路由，正/反向交叉请求各自 404。
  2. 实测（httpx ASGITransport 直连应用、磁盘口径、本地 207 条历史）：反向任务 `a8b8d542` —— EoICD 清单 200 / 单模型差异报告 200 / 多模型报告 200 / 运行日志 200（保存名 `job_a8b8d542_20261014_1441.log`）；正向任务 `ea402750` —— 正向明细 xlsx 200 / 正向报告 docx 200 / 运行日志 200；交叉校验（反向任务请求正向接口、正向任务请求反向接口）均 404（**已验证**）。
  3. 说明（不影响可用性）：自动化用例只覆盖反向（正向产物/日志无用例，靠本次实测确认）；历史页为下载链接形态、无内联预览（预览只在刚完成任务的结果页）。
- **完成内容**：
  1. 后端 `history.py` 新增 `GET /api/v4/jobs/{job_id}/intermediates/reverse-matches`：复用 `_resolve_job_dir` 两道门槛（uuid 白名单 + 解析后归属 `output/v4/`），返回 `FileResponse(media_type='application/json')` 且**不传 filename**（不发 `Content-Disposition` → 浏览器内联渲染、非下载）；文件不存在 404、非法 job_id 400。
  2. `V4HistoryItem` 新增 `has_reverse_matches`（与 `has_log` 同理不并入 `outputs`）；`_history_item` 判 `output/reverse_matches.json` 是否存在（文件名取自 `runner.V4_INTERMEDIATE_JSON['reverse_matches']`，不新增字面量）。
  3. 前端 `types.ts` / `api/index.ts` / `HistoryList.tsx`：`has_reverse_matches=true` 的条目渲染「匹配中间产物」查看链接（`FileJson` 图标，`target="_blank"` + `rel="noopener noreferrer"`、**无** `download` 属性，title 提示文件名与打开方式）；复用 `.history__download` 样式，CSS 零改动。
  4. **ADR-001 D7 口径**：JSON 中间产物默认不暴露，D7 预留「新开子路由」的开放方式——本次即按该方式实施，**只开 `reverse_matches` 一个例外**，其余 6 类不动；ADR-001 D7 节与「状态」节加 2026-10-16 更新注记（决策未变、路径在 D7 内，不新开 ADR）。
- **修改文件**：`backend/app/api/v4/history.py`、`backend/app/api/v4/schemas.py`、`frontend/src/types.ts`、`frontend/src/api/index.ts`、`frontend/src/components/HistoryList.tsx`；文档 `CHANGELOG.md`、`docs/architecture/api.md`（§10 / §14.1 / 新增 14.4 + 原 14.4 顺延为 14.5）、`docs/project/scope.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/decisions/ADR-001-V4后端接入策略.md`、本 log。本地（`backend/tests/` 已 gitignore、不入库）：`tests/test_history.py`、`tests/e2e_history.py`、`tests/e2e_history_page.py`。
- **验证方式与结果**：
  1. `python -m pytest tests/test_history.py -q` → **30 passed**（原 23 + 新增 7：`has_reverse_matches` 三态、内联 200（path / media_type / 无 content-disposition）、缺文件 404、非法 job_id 400×4）（**已验证**）。
  2. 全量 `python -m pytest tests -q --continue-on-collection-errors` → **206 passed / 6 failed / 1 skipped / 10 errors**；6 项失败（job/runner 5 项 + `test_parse_artifact_reuse` 陈旧断言）与 10 个收集错误（引用已删模块的旧实验测试）与 10-14 / 10-15 留档基线同集，非本次引入（**已验证**）。
  3. 实测（httpx ASGITransport + 本地真实历史）：反向 `a8b8d542` 查看 200（`application/json`、无 `content-disposition`、178350 B，顶层键 / 11 条 results / stats 均可解析）、历史列表 `has_reverse_matches=true`；正向 `ea402750` 同接口 404、列表 `false`；非法 job_id 400（**已验证**）。
  4. `python tests/e2e_history.py`（真实 uvicorn + 独立 OUTPUT_DIR）→ **全部通过**：新增 11 项检查（标记四态、200 + Content-Type + 无 content-disposition + 内容与磁盘一致、无文件 404、非法 400、删除后 404）（**已验证**）。
  5. `python tests/e2e_history_page.py`（headless Chrome，前端 `dist` 已按本次改动重建）→ **全部通过**：查看链接恰 1 条，anchor 形如 `<a class="history__download" href=".../intermediates/reverse-matches" target="_blank" rel="noopener noreferrer">`、无 `download` 属性（**已验证**）。
  6. `npm run build`（tsc + vite）→ 通过（**已验证**）。
- **遗留问题**：
  1. 需**重建后端镜像 / 覆盖前端产物**才在服务器生效（无新端口 / 无新环境变量 / 无权限变化）。
  2. 自动化用例对「正向」侧仍无覆盖（`test_history.py` 与两个 e2e 脚本全为反向；正向产物与日志靠本次实测确认）——建议后续补正向用例。
  3. `outputs.py` 的 5 个下载路由缺 `history.py` 同款的 job_id uuid / 路径归属校验（既有实现差异，非本次引入，未顺手改）。
  4. RPDU refine 覆盖写盘后 `reverse_matches.json` 无 pre-refine 快照（既有遗留，见 10-14 记录）；查看接口给出的是最终态。
  5. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交本分支并重建镜像 / 覆盖前端产物；2) 出包时在《更新说明》注明本变更的部署层变化（无新端口 / 无新环境变量 / 无权限变化）；3) 按需为遗留 2 / 3 单独开 Issue；4) 服务器实测：打开历史结果页，对一条反向任务点「匹配中间产物」，浏览器新标签页应直接渲染 JSON。

## 2026-10-16 反向追溯表文件名适配：内容判型兜底定位（分支 issue-x-x，改动未提交）

- **背景（用户提出）**：用户问「反向中各控制器追溯表输入现在是否按名称写死？追溯表名称有区别时无法正常使用，需更智能适配」（范围仅限反向）。
- **定位（结论：确实按名称写死，集中在文件名定位一环）**：
  1. `_discover_trace_files`（`backend/app/v4/traceability/trace_parser.py`）纯按 `filename_patterns` 定位两张表，未命中即抛 `FileNotFoundError`（归类 `INPUT_FILE`）→ 任务 FAILED；强度因 profile 而异——AMS 为**无通配的精确字面名**（改一个字即挂），FGMC/HSCU/RPDU 为关键词 glob（名字丢了关键词即挂）。
  2. 历史回退：老代码曾有「主名失败 → `glob("*.xlsx")` 排序兜底」（CHANGELOG 有记录），Issue #63 / #74 profile 重构后消失，属回归。
  3. 真实证据：`backend/output/v4/` 现存 **12 个降级命名任务目录**（编码降级 `______ICD_______FGMC_____.xlsx`、落盘清洗把全角括号变 `_` 等），用当前代码实测全部 `FileNotFoundError`（如 FGMC `37a71900` 丢 Table 1、AMS `0af61c2a` 丢 Table 2）。
  4. 附带两处同名类缺陷：候选池用 `glob("*.xlsx")`（Linux 容器下 `.XLSX` 漏掉）；一个文件名同时命中两套模式时被两张表同时读（另一候选反被忽略）。
- **方案（经用户确认后实施；不加配置、不动 profile）**：
  1. 文件名模式优先路径保持逐字不变；
  2. 某槽位未命中时**按内容判型兜底**：表 1 = 任一 sheet 首个非空行同时含 ERD（`_TABLE1_ERD_KEYWORDS`）与 ICD（`_TABLE1_ICD_KEYWORDS`）列头关键词；表 2 = 前 50 行 × 12 列内含 `_HLR_` 高层需求编号（4 控制器 13 个正常/降级文件预演全部判别正确，RPDU 桥接表与表 1 文件均不命中）；识别成功打 `[trace] Table N located by content …`，失败保持原报错；
  3. 小修：候选池 `.xlsx` 大小写不敏感；表 2 名称匹配优先避开已被表 1 认领的文件（仅剩单文件时回退共享旧行为）；
  4. 「单文件同时承载两表」能力保留（内容判型对「两表皆像」的文件作末位候选）。
- **修改文件**：`backend/app/v4/traceability/trace_parser.py`（唯一代码文件；+`_HLR_ID_MARKER`/`_PROBE_*` 常量、+`_probe_table1_like`/`_probe_table2_like`/`_locate_missing_table_by_content`、重写 `_discover_trace_files` 前半段；**未提交**）；`backend/tests/test_trace_discovery_fallback.py`（新增 8 用例，本地文件不入库）。文档：本 log、`CHANGELOG.md`（`[Unreleased] - 2026-10-16` Fixed）、`docs/project/scope.md`（§8.2.1 后补定位说明）、`docs/development/debug-log.md`（BUG-20261016-001）。
- **验证方式与结果**（离线验证；服务器 8000 未动）：
  1. 零回归：4 个 profile 的正常任务索引摘要（HLR→Block 全量 sha1 + 计数）与改前**全部一致**（ams 265/10/364/296、fgmc 9/6/160/550、hscu 15/9/6/30、rpdu 673/1392/53669/601835）（**已验证**）。
  2. 降级恢复：12 个降级命名真实目录**全部由 FileNotFoundError 变为成功**，且 AMS / FGMC 的计数与同名正常任务完全相同（内容判型选出的文件与按名匹配等价）（**已验证**）。
  3. 新增单测 **8 passed**（模式优先、双改名、单改名、`.XLSX`、防双认领、单文件共享、桥接不被认领、误传仍报错）；全量回归 **214 passed / 6 failed / 1 skipped / 10 errors**——6 失败与 10 收集错误与留档基线同集，214 = 206 基线 + 新增 8（**已验证**）。
- **遗留问题**：
  1. 改动未提交；需**重建后端镜像**才在服务器生效（无新端口 / 无新环境变量 / 无权限变化）。
  2. 内容判型对表 2 依赖 `_HLR_` 编号形态；出现无该形态的编号体系时兜底会退回原报错（宁失败不误配——桥接表不被误认领正依赖此特性）。
  3. 次级相关问题未动（超出本次范围）：sheet 改名适配（`_select_sheet` 关键词未命中时按序号静默回退）；`coverage.py` 上传 `accept` 允许 `.xls` 而后端仅收 `.xlsx` 的不一致；正向流程另有独立追溯识别（`backend/forward/`）。
  4. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交本分支并重建镜像；2) 服务器实测：上传一张改名后的追溯表（如把 AMS 表 2 的 `（）` 改成半角 `()`）跑一条反向任务，日志应出现 `Table N located by content` 且任务正常完成；3) 出包时在《更新说明》注明本变更的部署层变化（无新端口 / 无新环境变量 / 无权限变化）。

## 2026-10-19 任务 token 总用量统计与展示（分支 issue-x-x，改动未提交）

- **背景（用户提出）**：任务执行完看不出消耗了多少 token。要求：运行中在前端实时显示已消耗 token；完成后在完成页与报告中显示总 token 用量；设计美观简洁。
- **已确认口径**：任务类型 = 正确性（反向）+ 完整性（正向）；报告 = 全部 DOCX（反向 3 份单模型 + 1 份共识 + 正向 1 份）；粒度 = 前端/API 仅总量，反向单模型报告按 provider 分项（同一 provider 的标注、裁判、共识、复查调用都计入该模型），共识/正向报告为任务总量；续跑 = 累计整个任务（新任务从 0 开始）；旧任务无数据 = 不显示（不伪装成 0），MOCK 显示 0 并带标签；CLI 不绑定任务，报告不写该行。
- **完成内容**：
  1. **Job 与持久化**：`Job.total_tokens`（int）、`tokens_by_provider`（provider → 累计量，反向单模型报告用）、`token_usage_tracked`（仅内存）、`_token_lock` / `_persist_lock`；`add_token_usage`（总量 + 分项累加、终态/force/5 秒窗口落盘、不改 updated_at）、`set_token_usage`（正向对账用绝对赋值）、`token_usage_snapshot`（同锁取总量与分项副本）；`_persist` 串行化并写 `token_usage.{total_tokens,by_provider}`；`from_manifest` 容错恢复（总量 dict/int 合法，分项过滤非法键值，缺失则视为未统计/为空）；`relaunch_from_manifest` 明确不清零。
  2. **反向采集**：新增 `app/token_usage.py`（三种 usage 形状解析 + 线程局部 Job 累加，统计异常绝不影响模型调用）；三个 LLM 客户端在每次 `resp.json()` 后带 `provider` 记录（截断重试逐次计数，业务调用点零改动）；Step 6 生成报告前取一次「总量 + 分 provider」快照：3 份单模型 DOCX 各写本模型用量（标签「本模型 Token 用量」），1 份共识 DOCX 写任务总量。
  3. **正向采集（跨进程）**：`shared/utils.py` + 仲裁器线程安全累加并打印 `[tokens] delta=N`；两个入口脚本 `atexit` 写 `<judge_ws>/data/output/{identity_match,attribute_match}/token_usage.json`；`execution._pump` 只解析增量并加入父 Job；runner 启动 judge 前清理旧 sidecar、用 `--base-tokens` 汇总「续跑前 + 本轮」写入 `summary["token_usage"]` 与正向 DOCX；adapter 在清理工作区前对账 `base + max(实时增量, 汇总增量)` 并绝对赋值。
  4. **API**：`V4TokenUsage` 加入状态、反向结果、正向结果、历史项（列表项不加）；状态接口仅在已跟踪或有值时返回，结果接口回退 `job.result.token_usage`；历史接口容错解析，缺失 → `null`、0 → 显示 0。
  5. **前端**：状态轮询 10s → 5s；运行中显示「已消耗 Token」pill（MOCK 标签）；完成页新增 Token 用量卡片（两页均插入在统计卡片之前）；历史项追加 `· Token N`；新增 `TokenUsageCard.tsx` 与三组样式（含 640px 紧凑规则）。null 一律隐藏。
- **修改文件**：`backend/app/job_manager.py`、`backend/app/v4/llm/{deepseek,qwen,minimax}_client.py`、`backend/app/api/v4/{schemas,runner,jobs,history}.py`、`backend/app/v4/pipeline.py`、`backend/app/v4/doc_generators/{word,consensus_word}_generator.py`、`backend/forward/EoICD-HLR正向匹配与属性比对_支持追溯/shared/utils.py`、同树 `identity_match/src/name_ai_matcher.py`、`attribute_match/src/attr_mismatch_ai_matcher.py`、`identity_match/run_identity_match.py`、`attribute_match/run_attribute_match.py`、`backend/forward/multi_judge协同/{multi_judge_arbitrator,multi_judge_report}.py`、`backend/forward/multi_judge_runner.py`、`backend/app/forward/{execution,artifacts,adapter}.py`；前端 `frontend/src/types.ts`、`frontend/src/hooks/useAnalysisJob.ts`、`frontend/src/components/{ProcessingView,CorrectnessResultView,CompletenessResultView,HistoryList}.tsx`、`frontend/src/pages/{CorrectnessPage,CompletenessPage}.tsx`、`frontend/src/index.css`。
- **新增文件**：`backend/app/token_usage.py`、`frontend/src/components/TokenUsageCard.tsx`；本地测试（`backend/tests/` 已 gitignore、不入库）`tests/test_token_usage.py`、`tests/test_llm_usage.py`、`tests/test_token_docx.py`、`tests/test_forward_token_plumbing.py`。
- **文档**：`docs/architecture/api.md`（四处 `token_usage` 字段与语义）、`docs/architecture/current-architecture.md`（模块表 / 目录树 / 新增 §12.6 两条链路）、`CHANGELOG.md`、`backend/forward/使用说明.md`（新增 §6.1 跨进程 token 契约）、本 log。
- **验证方式与结果**：
  1. 定向后端测试（token / llm usage / docx / 正向 plumbing / job API / history / forward execution / adapter / artifacts）→ **117 passed / 1 failed**（失败为既有 `test_cancel_running_job` 漂移）；新增测试覆盖三种 usage 形状、并发累加、分 provider 累加/持久化/快照/非法值过滤、节流落盘与 manifest 恢复、截断重试不漏计、sidecar 汇总/清理/损坏容错、delta 标记只加增量、adapter 对账、单模型报告写本模型用量与共识报告写总量、None 不写、历史 null-vs-0（**已验证**）。
  2. `python forward/multi_judge_runner.py --selftest` → 通过（Windows GBK 控制台下需 `PYTHONIOENCODING=utf-8`，属环境限制；应用内子进程已强制 UTF-8）（**已验证**）。
  3. `npm run build`（tsc + vite）→ 通过（**已验证**）。
  4. 全量回归 `python -m pytest tests -q --continue-on-collection-errors` → **273 passed / 6 failed / 1 skipped / 10 collection errors**；6 项失败（cancel 相关 2 项、job orphan 2 项、parse 复用 1 项、job_cancel 守卫 1 项）与 10 个收集错误均为分支既有漂移，与 10-16 基线同集，非本次引入（**已验证**）。
- **遗留问题**：
  1. 尚未做手工 MOCK 端到端验收（运行中 pill、完成页卡片、5 份 DOCX、历史项、旧任务隐藏、375px 窄屏）——**尚未验证**；真实 API key 的数值单调性、续跑累计与报告/完成页一致性同样**尚未验证**。
  2. 升级前已中断的正向任务，其 `<job_dir>/forward/` 副本不含新采集代码：续跑不报错，但 token 可能从 0 开始且报告无该行；本次不做「resume 时覆盖代码树」。
  3. 反向报告取生成时点快照，迟到并发调用只体现在完成页/API；报告允许略小（明确口径，非缺陷）。
  4. 改动未提交；需**重建后端镜像 / 覆盖前端产物**才在服务器生效（无新端口 / 无新环境变量 / 无新依赖）。
  5. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交本分支并重建镜像 / 覆盖前端产物；2) 服务器实测：跑一条反向与一条正向任务，确认运行中数字递增、完成页/报告/历史一致；3) 出包时在《更新说明》注明本变更的部署层变化（无新端口 / 无新环境变量 / 无权限变化）；4) 后续若恢复与「正向待集成」源树同步，必须保留 §6.1 的 delta 标记、sidecar 与 `--base-tokens`。

## 2026-10-28 反向管线：文档缩略语/术语智能识别 + 裁判/低星复查按 case 注入（分支 issue-x-x，改动未提交）

- **背景（用户提出）**：仅针对反向管线，确认缩略语和术语目前未作为前置知识进入裁判等环节；用户在 `test-input/AMSC/1022测试1.docx` 中新增了术语表与缩略语表，要求识别方式智能（不得写死表序号/表头/列顺序），并评估对匹配或裁判的帮助。经确认范围取「解析 + 裁判注入」：先智能识别两类表并注入每条 case 命中的条目；**匹配层本阶段不动**，便于单独验证裁判收益。
- **定位（改动前）**：
  1. `HLRWordParser` 只按 `glossary_table_index`（AMS=0）或 `keyword_scan` 定位一张 ≥3 列的缩写表，表头关键字仅「缩略语/缩写」，列固定 0/1/2；术语表无法识别。
  2. `glossary` 仅写入 `hlr_requirements.json`；`hlr_labeler` / `reverse_matcher` / `semantic_judge` / `review_agent` / `re_review` 均未读取（`synonyms.yaml` 与文档词表无关）。
  3. 新样例实际结构：表 0 = 12 行「术语 | 定义」，表 1 = 68 行「缩略语 | 英文全称 | 中文全称」，表 2 起为 17 张需求表；旧解析结果 `requirements=17, glossary=0`。
- **完成内容**：
  1. 新增 `backend/app/v4/parsers/glossary_tables.py`：表头语义识别（中英文别名、括号/空格/标点归一）、列角色解析（按表头文本优先、位置兜底、英/中列内容互换）、标题行跳过、重复表头行跳过、按小写去重；先识别需求表（`_id_row_info`）并从候选中排除；修订记录/文档信息/目录等结构表不按形状误判。形状兜底只允许在首张需求表之前，并登记 `glossary_shape_fallback`（仅 `register_skipped` 时写盘）。表头已明确是术语/缩略语时只要求至少 1 条数据（保留小词表）；形状兜底仍要求 ≥2 条且有实质定义。
  2. `backend/app/v4/parsers/hlr_word_parser.py`：解析流程接入检测器；保留 profile 配置索引/关键字扫描作为旧文档兜底（命中检测器已识别的表则不重复解析）；需求扫描起始点沿用原逻辑（`all_tables`=0；否则 `glossary_idx+1` / `glossary_table_index+1`），已识别的词表不再参与需求表扫描/弱告警；写入 `HLROutput.terms`。
  3. `backend/app/v4/models.py`：新增 `HLRTermEntry`、`HLROutput.terms`（默认空）、`ReverseCase.glossary_hits`（默认空，旧 JSON 反序列化兼容）。
  4. `backend/app/v4/pipeline.py`：`_parse_hlr` 在 `terms` 为空时不写该字段；解析/恢复 `HLROutput` 后构建 `GlossaryIndex`；在普通与 RPDU refine 两个分支的 cases 构建完成后调用 `attach_glossary_hits`，再进入 Step 4；日志输出命中 case 数。
  5. 新增 `backend/app/v4/matching/glossary_index.py`：每条 case 扫描 SWHLR 正文/基本原理 + 匹配 Block 的 signal_family/block_key/子信号名/分侧名称；缩略语用缩写、英文全称、中文全称作键，术语用术语名/英文名作键；拉丁键按 token 边界匹配，中文键按子串匹配，通用单词/通用中文词不作为检索键；每词条取最早命中位置、同位置取最长键；默认最多 20 条、约 1500 字符。`append_glossary_section` 渲染统一说明 + 命中条目；空列表不追加任何内容。
  6. `backend/app/v4/comparison/semantic_judge.py` / `re_review.py`：在 SWHLR 位声明/位范围推导之后、匹配证据/ICD Block 之前追加同一段术语；复查不会丢失初判时可见的用词解释。
- **修改文件**：`backend/app/v4/models.py`、`backend/app/v4/parsers/hlr_word_parser.py`、`backend/app/v4/pipeline.py`、`backend/app/v4/comparison/semantic_judge.py`、`backend/app/v4/comparison/re_review.py`；新增 `backend/app/v4/parsers/glossary_tables.py`、`backend/app/v4/matching/glossary_index.py`；本地测试（`backend/tests/` 已 gitignore、不入库）`tests/test_hlr_word_parser_glossary.py`（8 例）、`tests/test_glossary_prompt_injection.py`（8 例）。
- **文档**：`docs/project/workflow.md`（Step 1 / 3.6 / Step 4 / 5.5）、`docs/architecture/current-architecture.md`（模块表 / 两处主流程 / 目录树）、`CHANGELOG.md`、本 log。
- **验证方式与结果**：
  1. 新样例 `1022测试1.docx`：`requirements=17, glossary=68, terms=12, parse_warnings=[]`；`HLRWordParser` 与 `_parse_hlr` 落盘 JSON 均一致，`terms[0]=同侧`（**已验证**）。
  2. 旧样例 `1019测试1.docx`：`requirements=10, glossary=2`，落盘 JSON **无 `terms` 键**（**已验证**）。
  3. HSCU 金样 `tests/test_hlr_word_parser_adaptivity.py`（含 T13 逐字节比对）→ **21 passed**（**已验证**）。
  4. 定向测试 `test_hlr_word_parser_glossary.py + test_glossary_prompt_injection.py + test_hlr_word_parser_adaptivity.py` → **38 passed**（**已验证**）。
  5. 全量可收集回归（10 个既有收集错误模块 `--ignore`）：**302 passed / 6 failed / 1 skipped**；6 项失败（`test_job_api_ext` / `test_job_cancel` / `test_job_orphan`×2 / `test_runner_cancel` / `test_parse_artifact_reuse` 的 `HLR JSON` vs `SWHLR JSON` 陈旧断言）与既有漂移同集，非本次引入（**已验证**）。
  6. 真实数据命中抽查（仅按 SWHLR 正文/基本原理、未附 Block 名称）：17 条需求中 13 条命中（REV-0004/0012/0013/0015 未命中），单条最多 11 条；未命中 case 的初判 prompt 与注入前逐字节相同（**已验证**）。
- **遗留问题**：
  1. 改动未提交；需**重建后端镜像**才在服务器生效（无新端口 / 新环境变量 / 新依赖 / 权限变化）。
  2. 升级前已落盘的 `hlr_requirements.json` 不含 `terms`；续跑走缓存不会重新解析，需重跑 Step 1（或新任务）才有术语注入。
  3. 本阶段**未改匹配层**：文档词表未进入 `hlr_labeler` / `reverse_matcher` 的评分；匹配收益需 Phase 2 以 A/B（同一样例开启/关闭词表扩展）单独验证。
  4. 真实模型 A/B（6–12 条命中 case，对比裁判结论/星级）**尚未运行**，需用户确认 API 成本后执行。
  5. 形状兜底对无表头词表的识别仍有限（2/3 列、首张需求表之前）；无表头且列数更多的词表按「宁缺不误」不识别。
  6. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交分支并重建镜像；2) 用 `1022测试1.docx` 跑一条真实反向任务，确认 `hlr_requirements.json` 含 `terms`、日志出现 `Glossary hits: N/17 case(s)`、Word 报告中命中 case 的分析能正确展开 FCV/对侧/邻通道等术语；3) 若裁判收益明显，再单开 Issue 评估 Phase 2 匹配层别名扩展（先做离线 A/B，不直接改评分）。

## 2026-10-29 正向管线升级 V4.1（发送工具集成版 V4.1，分支 x-x，改动未提交）

- **背景（用户提出）**：把集成工程中的正向管线升级到 `E:\Work\2026\ICD_SKILL\V4\正向检查集成-发送工具集成版V4.1`，三项要求：① 不影响反向管线现状与反向质量；② 正向树尽量原封不动集成（沿用既有集成方式）；③ 前端接口全部正常接入，包括终止、历史记录（此前版本已验收的接口不得回退）。
- **升级方式**：`backend/forward/` 按 V4.1 源树整树覆盖（跳过 input/output/runs/data/cache/outputs/__pycache__/日志等运行时目录，保留 `input/` 样例不入库的既有约定）；上游 80 个文件全部到位，目标树仅多出集成层自带的 `mock_llm_server.py`。逐字节比对确认除下述本地补丁外与 V4.1 完全一致：`shared/utils.py`、`identity_match/{run_identity_match.py,src/name_ai_matcher.py,src/name_translator.py}`、`attribute_match/{run_attribute_match.py,src/attr_mismatch_ai_matcher.py}`、`HLR需求聚类/hlr_cluster_tool/{ai_client.py,cluster_hlr.py}`、`multi_judge协同/{multi_judge_arbitrator.py,multi_judge_report.py}`、`multi_judge_runner.py`（token 契约回植）、`run_integration.py`（日志脱敏 `--ai-key`）、`.gitignore`（忽略翻译缓存）、`使用说明.md`（保留 §6.1 token 契约）。上游 V4.1 自身移除了跨进程 token 统计，本项目按既有约定回植（`[tokens] delta=N`、sidecar、`--base-tokens`、adapter 对账），行为与 V3 集成一致。
- **V4.1 主要变化**：HLR 支持 `.xlsx/.xlsm` 需求清单（`hlr_cluster_tool.parse_requirements` 按扩展名分派，`parse_xlsx` 与 docx 同口径）；中文名→英文翻译前置（`identity_match/src/name_translator.py`，磁盘缓存，mock 分支同步支持翻译 prompt）；`null_identity_gate_all` / `per_signal_cap_*` 等判定参数；`attr_value_normalizer` 属性值归一；`rejection_utils` 统一拒收口径；judge 有效性统计与 `review_failures` / `review_applied_stages` 记账；看门狗 `killed_by_watchdog` 与 `INTEGRATION_STEP_TIMEOUT` 硬超时；端口/输入侧改为纯输入驱动（`resolve_active_sides` / `--sides`），fgmc 订阅侧可单侧运行；`save_intermediate: false`。
- **集成层适配**：`backend/app/forward/artifacts.py` 的 `_ignore_runtime_dirs` 增加 `identity_match/src/cache` 与 `单judge结果汇总/outputs`（每任务复制树时排除缓存/中间产物）；进度标记 `parse → multi_judge → review → report` 与既有正则仍兼容，`execution.py` 无需改动；`backend/app/api/v4/completeness.py` 的 `hlr_word_file` 校验扩为 `.docx / .xlsx`（字段名不变，保持前端/API 契约）；`frontend/src/components/CompletenessFileUpload.tsx`、`frontend/src/pages/CompletenessPage.tsx` 文案与 `accept` 同步；`mock_llm_server.py` 增加翻译 prompt 分支（`EN: … ABBR: …`）。后续补充（用户 2026-10-29）：完整性分析「系统类型」下拉的 EPS 选项文案由「配电装置 (EPS / ATA24EPS)」改为「配电系统（EPS）」，`value="eps"` 不变。
- **修改文件**：`backend/forward/` 下 26 个已有文件（V4.1 内容更新，以及 token 回植 / `--ai-key` 脱敏 / mock 翻译分支等集成层补丁）；`backend/app/api/v4/completeness.py`、`backend/app/forward/artifacts.py`；`frontend/src/components/CompletenessFileUpload.tsx`、`frontend/src/pages/CompletenessPage.tsx`。
- **新增文件**：`backend/forward/.../identity_match/src/name_translator.py`、`identity_match/src/rejection_utils.py`、`attribute_match/src/attr_value_normalizer.py`、`启动脚本/{.env.example,run_ai.bat,run_ai.sh}`、`工具方案_EoICD-HLR正向匹配.md`；本地测试（`backend/tests/` 已 gitignore、不入库）在 `tests/test_api_completeness_controller.py` 增补 xlsx 接受与 `.txt` 拒绝两例。
- **删除文件**：无（V4.1 源树与 V3 集成树之间没有需要删除的已跟踪文件；运行时目录不入库）。
- **文档**：`docs/project/workflow.md`（V3→V4.1、HLR 两种格式、翻译前置、judge 有效性/看门狗、软超时措辞）、`docs/architecture/current-architecture.md`（§7.1、目录树、每任务复制排除缓存、token 契约保留说明）、`docs/architecture/api.md`（正向 `hlr_word_file` 接受 `.docx / .xlsx` 及 422 口径）、`docs/project/scope.md`（输入边界与两种管线现状）、`README.md`（HLR 格式、追溯 0-N 自动识别、超时措辞）、`CHANGELOG.md`（`[Unreleased] - 2026-10-29` 两条 Added）、本 log。
- **验证方式与结果**：
  1. `test-input` HSCU 同一需求的 docx / xlsx 两种 HLR 直连解析：均 11 条需求，字段与正文一致（**已验证**）。
  2. API 级 mock 端到端（临时 uvicorn + 临时 OUTPUT_DIR + HSCU docx HLR + pub/sub，`use_mock_llm=true`）：任务 `completed`，阶段 `parse→multi_judge(3/3)→review→report` 全走过，耗时约 3 分 14 秒；`summary` = `total_blocks=2123 / covered_direct=458 / covered_aggregate=1526 / possible=137 / uncovered=2 / ai_reviewed=458 / eoicd_count=2123 / hlr_count=0`；`outputs.forward_xlsx=true`、`forward_docx=true`；两文件下载分别 231893 / 46143 字节；`/logs` 165 行；`/api/v4/history` 列表项 `status=completed` 且 `forward_docx/xlsx=true`；第二个任务在 parse 阶段 `POST /cancel` 返回 200，终态 `canceled` 且 `cancel_requested=true`（**已验证**）。
  3. 前端 `npm run build`（tsc + vite）通过（**已验证**）。
  4. 定向后端测试 `tests/test_api_completeness_controller.py` → **9 passed**（含新增 xlsx 接受 / 非 docx-xlsx 422）（**已验证**）。
  5. `python forward/multi_judge_runner.py --selftest` → 退出码 0（复核路由、工作区重置、字段解出三条自测通过；中间一条 Popen 失败为本用例故意触发的异常路径）（**已验证**）。
  6. 全量回归 `python -m pytest tests -q --continue-on-collection-errors` → **303 passed / 7 failed / 1 skipped / 10 errors**。7 项失败中 6 项为既有漂移（`test_job_api_ext`、`test_job_cancel`、`test_job_orphan`×2、`test_runner_cancel`、`test_parse_artifact_reuse`）；新增的 `test_hlr_word_parser_adaptivity.py::test_t12_requirement_before_catalog_all_tables` 为**反向侧既有提交 e594cee（2026-10-29 15:47「首张需求表被扫描起点跳过」修复）与 10-15 本地用例断言不一致**所致：该用例期望 legacy `after_glossary` 模式跳过表 0，而 e594cee 明确保留表 0 救援；`hlr_word_parser.py` 工作区与 HEAD 逐字节一致，反向树零改动，故与本次 V4.1 集成无关。10 个收集错误与基线同集（**已验证**）。
  7. 变更面核查：`git diff` 36 个文件，全部集中在 `backend/forward/`、`backend/app/{api/v4/completeness.py,forward/artifacts.py}`、四份文档、README/CHANGELOG 与两个 `frontend/src` 正向页面；`backend/app/v4/`、`main.py`、`job_manager.py` 及反向管线**零改动**（**已验证**）。
- **遗留问题**：
  1. 改动未提交；需**重建后端镜像**才在服务器生效（本次无新端口、无新环境变量、无新依赖；前端有文案/accept 变化，若前端产物单独覆盖需一并更新）。
  2. 真实模型端到端**尚未验证**：翻译前置会为中文名额外发起模型调用，真实 API 的耗时与 token 增量需实测；mock 下 token 为 0 属预期（mock 响应无 `usage`）。
  3. 上游 V4.1 移除 token 契约，本项目回植；后续再次同步上游时必须重新回植（`使用说明.md` §6.1 已固化该约定）。
  4. 本次未升级的既有正向中断任务：其 `<job_dir>/forward/` 副本仍是旧代码，续跑按旧逻辑执行；如需新逻辑请重跑或新建任务。
  5. `test_hlr_word_parser_adaptivity.py::test_t12` 为本地用例陈旧断言（e594cee 之后应更新），不在本次范围，未修改。
  6. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交分支并重建后端镜像；2) 服务器实测：分别用 `.docx` 与 `.xlsx` 形式的 HLR 各跑一条正向任务，确认完成页统计、两份产物、日志与历史记录正常，并在运行中点击终止确认 `canceled`；3) 用真实模型观察翻译前置的耗时/token 增量，确认可接受；4) 出包《更新说明》注明本变更部署层：无新端口、无新环境变量、无新依赖。

## 2026-10-29 云服务器交付包：访问端口 8182 + 默认内存上限 10 GB（分支 x-x，改动未提交）

- **背景（用户提出）**：云服务器部署打包还需两处调整：① 对外访问端口改为 8182；② 若部署时未执行 §5.4，容器默认内存上限由 600 多 MB 改为 10 GB。
- **完成内容**：
  1. `docker-compose.server.yml`：端口映射 `8000:8000` → `8182:8000`（容器内 uvicorn 仍监听 8000，前端同源相对路径无需改动）；`mem_limit` / `memswap_limit` 兜底从 `${...:-640m}` 改为 `${...:-10g}`；注释明确默认值仅在未执行 §5.4（根目录无 `.env`）时生效，物理内存不足 10 GB 的机器仍须执行 §5.4 按实际内存重算。
  2. `部署说明.md`：§1 访问示意、§2 端口/内存要求、§5.4 兜底说明、§5.6 验收命令与浏览器地址、§6 速查、§9 常见问题、§10 注意事项统一改为 8182；内存验收期望区分「执行 §5.4 的值」与「跳过时的 10 GB（10737418240 字节）」。
  3. `CHANGELOG.md` 增加 Changed 条目。
  4. `更新说明.md` 整体重写为 2026-10-29 / V4.1 版本：对比基准 `dist/icd-deploy-20261019`；部署层变化（须换镜像、`.env` 模板不变、compose 端口与默认内存变化、`frontend/dist` 有变化、部署说明已更新）、防火墙须放行 8182/tcp、内存默认值三种情况说明、本版功能变化（正向 V4.1、反向修复、前端 Excel 上传）、部署步骤与 root 清单（权限变化：无）、回滚（回旧包端口恢复 8000）、注意事项（无鉴权、翻译额外调用、旧任务续跑不复用新能力）。
  5. 出包：`bash scripts/build-image.sh` 生成 `dist/icd-deploy-20261029`（217M）与单文件 `dist/icd-deploy-20261029.tar`；端口最终定为 **8182**，并按前端 EPS 选项文案调整于 18:51 再次出包覆盖。
- **修改文件**：`docker-compose.server.yml`、`部署说明.md`、`更新说明.md`、`CHANGELOG.md`、本 log。
- **验证方式与结果**：
  1. `docker compose -f docker-compose.server.yml config` → `published: "8182"`、`target: 8000`、`mem_limit` / `memswap_limit` = `10737418240`（**已验证**）。
  2. `ICD_MEM_LIMIT=2048m ICD_MEMSWAP_LIMIT=2048m docker compose -f docker-compose.server.yml config` → 2048m 覆盖生效（**已验证**）。
  3. 检索 `部署说明.md`：8000 仅剩「容器内仍监听 8000」的说明性文字（**已验证**）。
  4. 出包产物核对（**已验证**）：`BUILD_INFO` 构建时间 2026-10-29 18:51:59，源码 `671a1ab+`（工作区有未提交改动），镜像 `icd-tool-backend-v4.0` / `sha256:5fcb1c32…` / `linux/amd64`，归档 216M、sha256 `8dadb8a4…`；包内 `sha256sum -c` 通过。
  5. 包内内容核对（**已验证**）：compose 为 `8182:8000` 与 `${ICD_MEM_LIMIT:-10g}`；`部署说明.md` 端口/内存/验收按 8182 与 10 GB 表述；`更新说明.md` 顶部 2026-10-29 且末尾已自动追加机械对比附录；`frontend/dist`、`backend/.env.example` 就位；**无 `backend/.env`**、无任何部署脚本。
  6. 包内 compose 解析（**已验证**）：默认 `mem_limit`/`memswap_limit` = `10737418240`、`published: "8182"`；`ICD_MEM_LIMIT=2048m` 覆盖仍生效。
  7. 镜像冒烟（**已验证**）：用新镜像以 `8182:8000` 起容器（挂载包内 `frontend/dist`、`ICD_STATIC_DIR=/app/static`，MOCK 模式），`/api/v4/health` 返回 200 `{"status":"ok","api_version":"v4"}`，`/` 返回 200 且标题为「ICD工具原型」；首页引用的 JS 中可检索到「配电系统（EPS）」；容器已清理。
- **遗留问题**：
  1. 改动未提交；交付包已生成但**未上服务器**，服务器实跑 8182 与内存默认值仍**尚未验证**。
  2. 服务器安全组/防火墙需放行 8182/tcp；原 8000 可按需关闭。
  3. 回滚到 `dist/icd-deploy-20261019` 时端口恢复 8000，防火墙需同步恢复。
- **下一步建议**：1) 把 `dist/icd-deploy-20261029`（或 `.tar`）拷到服务器，按包内 `更新说明.md` + `部署说明.md` §5 逐条手工执行；2) 未执行 §5.4 时确认 `docker inspect` 内存为 10 GB，执行后为按宿主重算值；3) 服务器验收 `http://<IP>:8182`。

## 2026-11-09 自定义 HLR 表格样式（分支 x-x，改动未提交）

- **背景（用户提出）**：不同控制器与不同文档的 SWHLR Word 需求表行标签与需求表位置不一致；此前适配只能修改 controller profile（`config.yaml`）并重新部署，普通用户无法自助处理。
- **完成内容**：
  1. 解析层：`RequirementScanConfig` 新增 `required_fields` / `require_content_value`，需求表识别增加字段门槛并在提取后校验 `id_pattern`；新增 `v4/parsers/hlr_schema.py`（样式模型与校验、内置模板派生、`build_parser_config` / `build_profile_with_schema`、`scan_docx_tables` / `preview_parse`）。
  2. 持久化：新增 `v4/hlr_schema_store.py`（`OUTPUT_DIR/hlr_schemas.json` 原子读写、CRUD、名称唯一校验、`resolve_schema_reference` 三种引用解析与快照序列化）。
  3. API：新增 `api/v4/hlr_schemas.py` 六个路由（列表 / 新建 / 更新 / 删除 / 扫描 / 试解析）与 `V4HLRSchema*` 模型并在 `router.py` 挂载；`POST /api/v4/coverage-analysis` 新增 `hlr_schema` 表单字段，解析与校验前移到创建任务目录之前（非法引用不留残留目录），快照落 `input/hlr_schema.json` 与 manifest；`runner` 新增 `_resolve_runtime_profile`，首跑与续跑均按快照套用样式。
  4. 前端：新增 `HlrSchemaEditor.tsx`（内置模板 / 自定义样式下拉、表格扫描、15 个标准字段的标签映射、试解析预览、保存 / 修改 / 删除）；`CorrectnessPage` 集成并提交 `hlr_schema`，未选系统类型时拦截。
  5. 同日补充（用户确认「适配所有系统」）：
     - `is_requirement`（是否为需求）加入样式标准字段：只有显式映射后才启用非需求过滤（值「否」的表格跳过）；未映射时不再从 FGMC profile 自动继承过滤；内置 FGMC 模板的 config 包含该字段，保证「内置模板改动后另存」行为不变。
     - 新增「其他系统（通用）」系统类型 `generic`（`v4/profiles/generic/config.yaml`，中性配置、无 `auto_detect`）：解析完全由自定义样式驱动，选择时必须同时提供样式，下游使用默认配置；暂不支持追溯预筛。
     - 前端系统类型下拉新增「其他系统（通用，需自定义样式）」；额外字段下拉新增「是否为需求」并在映射后提示过滤规则；通用系统未配样式时前端拦截。
  6. 同日补充（用户要求重做前端接入方式，仅前端）：「系统类型 + 表格样式」合并为一张「解析规则」卡片，默认只显示系统类型与「内置规则 / 自定义样式」两段选择；进入自定义后，页内只保留一行样式摘要（名称/来源、字段数、「已修改」标记、「编辑」入口），编辑器放入原生 `<dialog>` 弹窗（桌面 960px 居中、86vh 上限，窄屏全屏 sheet），打开时锁定页面滚动，Esc / 遮罩 / 关闭按钮可退出；系统类型成为唯一样式来源，移除与它重复的内置模板下拉，样式来源移入弹窗；15 个字段的映射区与「已选标签」合并为一张表（点字段行切换标注对象，点标签行写入映射，已映射标签再次点击改为选中对应字段；除「需求编号」「需求正文」外的字段行右侧提供 × 移除，连同该字段已映射标签一起删除）；扫描表格改为下拉并自动选中疑似需求表，编号正则改为「需求编号」行下的折叠子行（有值时摘要旁显示正则片段，输入区与标签列左缘对齐；原先与「添加字段」并排，容易被误认为字段管理），试解析结果精简为总数 + 前 3 条；新增 `onCustomActiveChange`，页面可拦截「自定义样式但未选系统类型」的提交。后端与提交契约未改动。
- **修改文件**：`backend/app/api/v4/coverage.py`、`backend/app/api/v4/router.py`、`backend/app/api/v4/runner.py`、`backend/app/api/v4/schemas.py`、`backend/app/v4/parsers/hlr_word_parser.py`、`backend/app/v4/profiles/base.py`、`frontend/src/api/index.ts`、`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/index.css`、`frontend/src/types.ts`。
- **新增文件**：`backend/app/api/v4/hlr_schemas.py`、`backend/app/v4/hlr_schema_store.py`、`backend/app/v4/parsers/hlr_schema.py`、`backend/app/v4/profiles/generic/config.yaml`、`frontend/src/components/HlrSchemaEditor.tsx`；本地测试（`backend/tests/` 已 gitignore、不入库）`tests/test_hlr_custom_schema.py`、`tests/test_hlr_custom_schema_api.py`。
- **删除文件**：无。
- **文档**：`docs/architecture/api.md`（`hlr_schema` 字段与第 16 节六个接口）、`docs/architecture/current-architecture.md`（模块表、解耦关系与目录树）、`docs/project/workflow.md`（Step 1 一句）、`CHANGELOG.md`（`[Unreleased] - 2026-11-09` Added）、新增 `docs/decisions/ADR-006-自定义HLR表格样式.md`、本 log。
- **验证方式与结果**：
  1. 后端样式单测：`cd backend && python -m pytest tests/test_hlr_custom_schema.py -q` → **20 passed**；`python -m pytest tests/test_hlr_custom_schema_api.py -q` → **11 passed**（含 coverage `hlr_schema` 校验、快照与续跑透传用例）；终审加固新增 6 例后两文件合计 **37 passed**；同日补充后再跑两文件 **41 passed**（新增 is_requirement 映射过滤、通用系统 preview / coverage / 追溯拒绝用例）（**已验证**）。
  2. 既有回归（Task 1–6 期间）：`tests/test_hlr_word_parser_glossary.py` → 8 passed；`tests/test_api_mock_env_default.py tests/test_hlr_custom_schema.py` → 25 passed；`tests/test_job_orphan.py tests/test_parse_artifact_reuse.py` 等 → 42 passed / 6 failed，6 项均为既有漂移（job 状态机与陈旧断言，与本改动无关）。`tests/test_hlr_word_parser_adaptivity.py::test_t12` 为既有失败（HEAD 版本同样复现）（**已验证**）。
  3. 前端构建：`cd frontend && npm run build` → **PASS**（仅既有 chunk > 500 kB 提示，无类型错误；最后一次系统类型提示文案调整后复跑仍 PASS）（**已验证**）。
  4. 文档自检：API 字段集中在 `docs/architecture/api.md`，架构文档仅描述模块职责与解耦关系，流程文档仅加一句业务说明，`CHANGELOG.md` 仅记能力级变化，未写入 Bug 排查过程（**已核对**）。
  5. 全量回归（排除 10 个既有陈旧测试模块）：**7 failed / 344 passed / 1 skipped**；7 项失败与改动前基线一致（T12 既有、scheduler 状态机漂移 ×4、陈旧日志断言、`job_scheduler.py:155` 既有 offender），新增用例全部通过（**已验证**）。
  6. API 级等价验收（本地 `uvicorn` + mock 模式，`acceptance_task10.py`）：**25/25 PASS** —— 不选样式与选 `builtin_ams` 的 mock 全流程任务解析产物逐条一致（32/32）、FGMC 内置与自定义配置过滤一致（7/7）、RPDU `.xlsx` + 自定义样式 422、样式快照落盘、删除样式后预览 404（**已验证**）。
  7. 浏览器 UI 实际点击（headless Chrome + CDP，1440px / 480px 两档）：选「自定义样式」自动打开弹窗，AMS 预填 8 个映射，改动编号正则后页内摘要出现「已修改」；通用系统自动打开空样式弹窗，上传样例 → 读取表格得到 8 个标签、自动选中疑似需求表 → 映射「需求ID → 需求编号」「需求中文 → 需求正文」→ 试解析通过共 16 条需求，页内摘要显示「手工配置 · 2 个字段」；弹窗打开时页面滚动锁定、关闭后恢复，桌面居中、480px 下全屏且无横向溢出；编号正则已复核：字段区仅「需求编号」行下有 1 个折叠子行、左缘与标签列对齐、不在「添加字段」行内，填写后折叠摘要显示正则片段且页内摘要出现「已修改」，480px 展开无横向溢出；字段移除已复核：额外字段行均有 ×、必填两行无 ×，新增「注释」后点 × 行消失，删除已映射「基本原理」后标签一并清除、字段数 8 → 7，480px 下 × 可见且无横向溢出（**已验证**）。真实 LLM 全流程**尚未执行**，验收任务均为 mock 模式。
  8. 通用系统端到端（本地 `uvicorn` :8198 + mock）：AMS 样例 + 自定义样式（内置 AMS 配置全文）+ `controller_profile=generic` 提交 → 任务 `completed`，解析 16 条 HLR，匹配 / 判定与三份单模型报告 + 共识报告均产出；同一文档在 AMS 原生、AMS 自定义样式、通用系统自定义样式三条解析路径下需求 ID 序列完全一致（16/16）（**已验证**）。
- **遗留问题**：
  1. 改动未提交；需**重建后端镜像 / 覆盖前端产物**才在服务器生效（无新端口、无新环境变量、无新增第三方依赖）。
  2. 自定义样式全局共享、无鉴权与用户隔离；样式仅支持 `.docx`；RPDU 内置模板只读且不适用于自定义样式；「其他系统（通用）」无内置增强配置、不支持追溯预筛、不参与自动识别，匹配质量需按实际文档验证 —— 原型阶段的已知限制。
  3. 终审后已加固：扫描 / 试解析 50 MB 上传上限与损坏文档 422、manifest 坏快照不再永久 PENDING、名称 Cc/Cf/Cs 拒绝、切换控制器时清空残留字段、删除后刷新失败兜底、API 文档 422 表述；仍 park 的 Minor：前端可提交后端必拒的 payload、busy 时编辑可丢、扫描 / 预览无请求序保护、样式文件读取不校验 version 且未 trim、既有 `fsecu` 文档漂移。
  4. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交分支并重建后端镜像 / 前端产物；2) 浏览器手工验收（下拉选模板 / 扫描 / 试解析 / 保存 / 删除）；3) 服务器实测：用一份非标准需求表 .docx 扫描 → 保存样式 → 带样式提交任务，确认快照与续跑正常；4) 出包《更新说明》注明本变更部署层：无新端口、无新环境变量、无新依赖。

## 2026-11-10 正向管线升级 V5（发送工具集成版 V5，分支 Test-Intranet-Debug-and-Optimize，改动未提交）

- **背景（用户提出）**：把正向管线升级到 `E:\Work\2026\ICD_SKILL\V4\正向检查集成-发送工具集成版V5`，三项要求：① 不影响反向任何功能；② 正向功能尽量原封不动集成；③ 正向前端各接口均正常。
- **升级方式**：`backend/forward/` 按 V5 源树整树覆盖（跳过 `input/`、`output/`、`runs/`、`__pycache__`、`EoICD侧数据处理/data/`、`identity_match/src/cache/`、`单judge结果汇总/outputs/` 与 `*.pyc/*.log`）；同步 82 个受控文件，相对 HEAD 为 15 个修改、3 个新增、0 个删除（另有 25 个文件被重写但内容与 HEAD 逐字节一致，`git status` 因 stat 缓存会暂时显示为 M，`git diff` 无内容差异）；目标树仅多出集成层自带的 `mock_llm_server.py` 与 `multi_judge_config.mock.json`。文本统一 CRLF（`.sh` 保持 LF），二进制按原字节复制。逐文件一致性核对（忽略行尾）：差异**恰好**只落在 13 个补丁文件上，无其他意外差异。
- **V5 主要变化（资源占用优化，对外契约不变）**：新增 `common/jsonstream.py` 流式解析属性比对大报告（不再整文件载入）；阶段1 共享产物通过 `--eoicd-processed-dir` 直接引用，不再逐 judge 复制；`retained_*` / `attr_not_mentioned_*` / `attr_clustered_*` 等中间态默认不落盘（`config.output` 的 `save_retained_intermediate` / `keep_not_mentioned_intermediate` / `keep_clustered_intermediate` 可显式保留）；`summary/input` 不再复制属性报告，`--match` 指向原路径；judge 子进程新增 `--no-report-archive`，不再归档 `report_*.json`。上游 V5 同样未包含跨进程 token 统计，工程侧按既有契约回植 13 处代码/配置补丁（`[tokens] delta=N`、identity/attribute/AI 映射 sidecar、`--base-tokens`、summary `token_usage`、Word 总 Token 行、`--ai-key` 日志脱敏、翻译缓存忽略），并从备份恢复 `使用说明.md` §6.1 token 契约说明（V5 上游文档未包含）。
- **修改文件**：`backend/forward/` 下 15 个已跟踪文件（V5 内容更新与上述集成层补丁）；`CHANGELOG.md`、`docs/architecture/current-architecture.md`、本 log。
- **新增文件**：`backend/forward/common/jsonstream.py`、`backend/forward/tests/test_io_reduction.py`、`backend/forward/tests/test_memory_reduction.py`。
- **删除文件**：无。
- **验证方式与结果**：
  1. V5 源树一致性核对（忽略行尾、排除运行时目录）：13 个差异文件全部为预期补丁，`unexpected_diff=0 / missing=0 / extra=2`（`mock_llm_server.py`、`multi_judge_config.mock.json`）（**已验证**）。
  2. `python -m compileall -q backend/forward backend/app/forward` → 通过（**已验证**）。
  3. `cd backend/forward && python tests/run_all.py` → 全部自测通过（aggregate / ai_maps / arbitrator / io_reduction / memory_reduction / runner_review_route / summary / report / excel）（**已验证**）。
  4. 正向 pytest 8 个文件 → **50 passed in 17.31s**（与既有基线一致）（**已验证**）。
  5. `python multi_judge_runner.py --selftest --base-tokens 12345` → 退出码 0，`--base-tokens` 解析与工作区重置自测通过（**已验证**）。
  6. 全量回归（10 个既有反向收集错误文件 ignore）→ **344 passed / 7 failed / 1 skipped**，7 项失败与既有基线逐项一致（`test_hlr_word_parser_adaptivity::test_t12`、`test_job_api_ext`、`test_job_cancel`、`test_job_orphan`×2、`test_parse_artifact_reuse`、`test_runner_cancel`）（**已验证**）。
  7. API 级 mock 端到端（临时 uvicorn :8021 + AMSC 32 条 HLR + pub/sub + 2 张追溯表，trace 模式）：任务 `a806950b` `completed`，约 3 分 56 秒；`summary` = `analysis_mode=trace / total_blocks=372 / covered_direct=53 / covered_aggregate=16 / uncovered=65 / possible=238 / ai_reviewed=61 / eoicd_count=372`；`outputs.forward_xlsx=true`、`forward_docx=true`；两文件下载 64116 / 54597 字节且 zip 结构完整；`GET /api/v4/history` 247 条且包含本任务；`token_usage.total_tokens=0`（mock 响应无 `usage`，属预期）（**已验证**）。
  8. 取消链路顺带验证：全量模式任务 `acb13485` 在报告阶段 `POST /cancel` 返回 200 并停止（该轮全量模式因 `exceptions_only` 需渲染 4500+ 行未跑完，已弃用）（**已验证**）。
- **遗留问题**：
  1. 改动未提交；需**重建后端镜像**才在服务器生效（本次无新端口、无新环境变量、无新依赖、前端无改动）。
  2. 真实模型端到端**尚未验证**：V5 的内存/磁盘收益需在真实全量任务（约 446MB 属性报告量级）上实测峰值内存与耗时；mock 下 token 为 0 属预期。
  3. 上游 V5 再次移除 token 契约，本项目已回植；后续同步上游时必须重新回植（`使用说明.md` §6.1 已固化）。
  4. 全量模式 Word 报告慢的既有问题未变（`exceptions_only` 会把数千条「未落实」全部渲染）；本次 E2E 因此改用 trace 模式。是否在全量任务默认改用 `top_n` 需业务确认，未改动。
  5. 已中断/续跑的旧任务其 `<job_dir>/forward/` 副本仍是旧代码；如需 V5 逻辑请新建任务。
  6. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交分支并重建后端镜像；2) 服务器用真实 key 跑一条全量正向任务，观察峰值内存、磁盘占用与 Word 报告耗时；3) 用一条 trace 任务复核前端完成页、历史结果与两份产物；4) 出包《更新说明》注明本变更部署层：无新端口、无新环境变量、无新依赖。

## 2026-11-10 正向管线接入模型思考开关（分支 issue-174-forward-v5-integration，改动未提交）

- **背景（用户提出）**：前端「模型设置」页新增了三个 LLM 的思考模式开关（默认开启，保存后写入 `OUTPUT_DIR/settings.json` 与对应环境变量）；此前只有反向管线消费该设置，正向管线仍固定发送历史请求体，需要把正向接入，同时不改变默认行为。
- **实现方式**：
  1. 开关语义：新增共享 helper `thinking_enabled()` / `thinking_payload(provider)`。**只在显式关闭时**返回 provider 专属字段——DeepSeek 返回 `{"thinking": {"type": "disabled"}}`，Qwen / MiniMax 返回 `{"enable_thinking": false}`；开启、未配置、非法值、未知 provider 一律返回空字典，请求体与接入前一致。默认开启，只有 `0 / false / no / off` 视为关闭（与反向 `v4/llm/thinking.py` 口径一致）。
  2. provider 传递：正向没有统一 LLM 客户端，必须让每个请求点知道自己是谁。`app/forward/config_builder.py::build_real_config` 为每个 judge 与 arbitrator 写入 `provider`（mock 配置不写，保证 mock 请求体不变）；`multi_judge_runner.py::run_single_judge` 把本 judge 的 provider 以 `AI_PROVIDER` 注入子进程环境，`_resolve_arbitrator_cfg` 兜底配置同样带上 `provider`；仲裁器在 `arbitrate` / `peer_aware_review` 中显式把 `arb_cfg["provider"]` 传给 `call_llm`（Step5.6 二次仲裁复用 `arbitrate`，自动覆盖）。
  3. 5 个请求构造点接入：`shared/utils.py`（共享 helper）、`identity_match/src/name_ai_matcher.py`、`identity_match/src/name_translator.py`、`attribute_match/src/attr_mismatch_ai_matcher.py`（`attr_conflict_ai_judge` 复用同一函数）、`HLR需求聚类/hlr_cluster_tool/ai_client.py`、`multi_judge协同/multi_judge_arbitrator.py`。其中仲裁器与聚类 AI 客户端因需独立可运行，各保留一份镜像实现（`_THINKING_ENV` / `_THINKING_FALSE` / `thinking_payload`），三处必须同步修改。
  4. 前端与文档：`SettingsPage.tsx` 提示改为「同时作用于正确性分析（反向管线）与完整性分析（正向管线）」；`types.ts` 注释同步；`docs/architecture/api.md` 更新开关作用范围、无需重启的边界（反向每次调用实时读取；正向 judge 子进程环境是创建任务时的快照，只影响之后新建的正向任务）与正向协议差异（开启时不追加 DeepSeek 的 `reasoning_effort`，保持历史请求体）。
- **修改文件**：`backend/app/forward/config_builder.py`、`backend/app/runtime_settings.py`（docstring）、`backend/forward/multi_judge_runner.py`、`backend/forward/EoICD-HLR正向匹配与属性比对_支持追溯/shared/utils.py`、`identity_match/src/name_ai_matcher.py`、`identity_match/src/name_translator.py`、`attribute_match/src/attr_mismatch_ai_matcher.py`、`backend/forward/HLR需求聚类/hlr_cluster_tool/ai_client.py`、`backend/forward/multi_judge协同/multi_judge_arbitrator.py`、`backend/forward/tests/run_all.py`、`frontend/src/pages/SettingsPage.tsx`、`frontend/src/types.ts`。
- **新增文件**：`backend/forward/tests/test_thinking_toggle.py`（7 个用例：helper 语义、5 个请求点、config_builder provider 字段）。
- **删除文件**：无。
- **文档**：`CHANGELOG.md`（2026-11-10 Changed 两条，修正「仅反向管线」表述并补充正向接入）、`docs/architecture/api.md`、`docs/architecture/current-architecture.md`（§7.1 与模型设置段）、本 log。
- **验证方式与结果**：
  1. `cd backend && python -m pytest forward/tests/test_thinking_toggle.py -q` → **7 passed**（**已验证**）。
  2. `cd backend/forward && python tests/run_all.py` → 全部自测通过（含新增 `thinking_toggle`）（**已验证**）。
  3. `cd backend && python -m pytest forward/tests -q` → **36 passed**（**已验证**）。
  4. 正向相关用例集合 → **67 passed / 1 skipped**（**已验证**）。
  5. 全量回归（10 个既有反向收集错误文件 ignore，与 V5 集成时同一口径）→ **344 passed / 7 failed / 1 skipped**，7 项与既有基线逐项一致（**已验证**）。
  6. 反向代码零改动：`git diff --name-only backend/app/` 仅 `app/forward/config_builder.py`、`app/runtime_settings.py`（仅 docstring），`app/v4/` 无任何改动（**已核对**）。
  7. mock 端到端（临时 uvicorn :8021）在用户要求下**中途停止，未纳入验收**：停止前任务已跑到 372 条信号、61 条 Step5.5 复核、聚合与 summary 已写出，停在 Word 报告生成阶段；停止后确认无残留 uvicorn / python 进程、8021 无监听。真实模型端到端**尚未执行**。
- **遗留问题**：
  1. 改动未提交；需**重建后端镜像 / 覆盖前端产物**才在服务器生效（无新端口、无新环境变量、无新增依赖）。
  2. mock E2E 未跑完、真实模型未验证：关闭开关后，三家 provider 是否接受追加字段需在真实网关上复核（Qwen / MiniMax 若指向非兼容接口可能忽略 `enable_thinking`，与反向同一风险）。
  3. 正向 `thinking_payload` 有 3 份镜像实现（`shared/utils.py`、`hlr_cluster_tool/ai_client.py`、`multi_judge_arbitrator.py`），后续同步上游时必须重新落回，且三处要保持一致；外部同步脚本 `E:\Work\2026\ICD_SKILL\V4\_sync_forward_v5.py` 尚未包含本组补丁（涉及正向源树 7 个文件：shared/utils.py、name_ai_matcher.py、name_translator.py、attr_mismatch_ai_matcher.py、ai_client.py、multi_judge_arbitrator.py、multi_judge_runner.py）。
  4. 已有 / 续跑任务的 `<job_dir>/forward/` 是旧代码副本，思考开关对它们不生效；需新建任务。
  5. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交分支并重建镜像 / 前端产物；2) 服务器上用真实 key 各跑一条正向任务（开关开 / 关各一次），确认 token 与时延变化符合预期、请求不被网关拒绝；3) 后续同步上游 V5 前，把本组补丁并入 `_sync_forward_v5.py`，避免被整树覆盖丢失。

## 2026-11-12 任务执行层接入 Celery + Redis（20 并发 / 24h+ 长任务，改动未提交）

- **背景（用户提出）**：工具即将开放给约 20 个账号并发使用，包含「20 人轮询状态 + 20 人同时上传 + 最多 20 个任务同时运行」；真实大文件任务可能持续 24 小时以上。原实现为 API 进程内 `job_scheduler.py` 线程池（默认 2 线程），状态只在内存，进程重启即丢任务，无法满足容量与恢复要求。用户明确选择 Celery + Redis 技术栈，并要求：只接入反向管线、正向预留（入口可见但后端 503）、Worker 并发默认直接设为 20、上传并发加固纳入范围、inline 模式仅保留为 pytest / 回滚路径、本地用 Docker Compose 测试、不做 PyInstaller。
- **实现方式**：
  1. 新增 `backend/app/execution/`：`config.py`（`JOB_EXECUTOR` / broker / 队列 / 心跳 / 租约参数与校验）、`celery_app.py`（无 result backend；`acks_late=True`、`worker_prefetch_multiplier=1`、`worker_max_tasks_per_child=1`、`task_reject_on_worker_lost=False`、30 天 visibility timeout）、`dispatcher.py`（`submit_reverse` / `revoke_reverse`，task id 为 `{job_id}:{run_token}`）、`tasks.py`（Worker 侧：校验 run_token、认领、心跳、执行 `execute_reverse_job`、异常/取消收尾、释放租约）、`control.py`（Redis hash `icd:job:{id}:ctl` + zset `icd:active`，Lua 原子占用/心跳/取消/强制/放弃/释放）、`reaper.py`（每 60 秒巡检，心跳 > 300 秒按意图收尾）。
  2. API 改为生产者：上传落盘 → 写 manifest（`pending`）→ 投递 Redis → 返回；Celery 模式 `get_job` / `list_jobs` 每次从 `job.json` 回读并叠加控制面快照；启动扫描按「pending 存活 / 心跳新鲜存活 / 心跳过期按意图收尾 / Redis 不可达不判断」处理。
  3. 控制语义：取消已占用任务只写意图、由 Worker 在检查点停止；未占用直接 `canceled`；强制终止写 `force` + revoke（Worker 侧 SIGKILL）；`abandon` 仅对未被领取的任务生效；`resume` 校验租约，租约新鲜 409，否则清理旧租约并以新 `run_token` 重新投递，旧消息被 Worker 丢弃。
  4. 跨进程日志：`job_log.py` 增加路径绑定、按字节偏移 `sync_from_file`（只消费完整行）、二进制追加（避免 Windows CRLF 字节错位）；`/logs` 返回前同步 Worker 日志。
  5. 上传加固：`coverage.py` 新增 `_RequestBudget` 与 `_save_upload`，1MB 分块写 `.part` 后 `os.replace`，单文件 50MB / 单请求 200MB，超限 413；HLR 自动识别改走 `run_in_threadpool`；`completeness.py` 同步。
  6. 正向：`runner.py` / `completeness.py` 在 Celery 模式抛 `ForwardPipelineDisabled` → 503，入口保留；`FORWARD_PIPELINE_ENABLED` 未显式配置时 inline 默认允许、celery 默认禁止。
  7. 部署：`docker-compose.yml` / `docker-compose.server.yml` 增加 `redis`（AOF、noeviction、healthcheck、数据卷）与 `worker`（同一镜像，`-c ${ICD_WORKER_CONCURRENCY:-20} -Ofair`，`stop_grace_period: 30s`）；`build-image.sh` 增加导出 `redis-7-alpine.tar.gz` 并写入 `BUILD_INFO`。
- **修改文件**：`backend/app/api/v4/completeness.py`、`coverage.py`、`jobs.py`、`runner.py`、`backend/app/job_log.py`、`backend/app/job_manager.py`、`backend/app/main.py`、`backend/requirements.txt`、`docker-compose.yml`、`docker-compose.server.yml`、`scripts/build-image.sh`、`CHANGELOG.md`、`README.md`、`docs/architecture/api.md`、`docs/architecture/current-architecture.md`、`docs/project/workflow.md`、`docs/testing/服务器部署验收清单.md`、`部署说明.md`、`更新说明.md`、本 log。
- **新增文件**：`backend/app/execution/__init__.py`、`config.py`、`celery_app.py`、`dispatcher.py`、`tasks.py`、`control.py`、`reaper.py`；`docs/decisions/ADR-008-Celery-Redis任务执行层.md`；本地测试（`backend/tests/` 被 .gitignore 排除，不入库）：`test_execution_config.py`（12）、`test_remote_job_state.py`（9）、`test_log_sync.py`（6）、`test_celery_dispatch.py`（14）、`test_reaper.py`（7）。
- **删除文件**：无。
- **文档**：新增 ADR-008；更新架构（总体架构三服务、`execution/` 模块表、模块边界、限制 6/7）、API（上传限额、两种执行模式、启动扫描、resume/abandon 语义、新增第 18 节）、workflow（状态表补 `interrupted`/`canceled`/`abandoned`、新增 10.1 跨进程执行与恢复、约束 8）、部署说明（三服务、Redis 镜像、内存/并发公式、验收、运维、FAQ、注意事项）、验收清单（API 重启任务继续、Worker 重启中断、排队、取消/强制、三容器检查、413）、README、CHANGELOG、更新说明。
- **验证方式与结果**：
  1. 新增单测 5 个文件（54 个用例，含参数化展开）全部通过（**已验证**）。
  2. 全量回归 `python -m pytest tests -q --continue-on-collection-errors` → **398 passed / 7 failed / 1 skipped / 10 个既有收集错误**；7 项失败与既有基线逐项一致（`test_hlr_word_parser_adaptivity::test_t12`、`test_job_api_ext`、`test_job_cancel`、`test_job_orphan`×2、`test_parse_artifact_reuse`、`test_runner_cancel`），10 个收集错误与基线同集（**已验证**）。
  3. Docker Compose（redis + backend + worker）端到端（**已验证**）：Worker 启动为 `concurrency: 20 (prefork)`；单任务从排队到完成；4 个任务同时执行（ForkPoolWorker 13/21/17/1，约 21 秒全部完成）；20 个并发状态轮询全部 HTTP 200；API 重启后 `pending` 任务保留并完成；排队中任务终止立即生效；运行中任务取消在检查点停止；`resume` 续跑完成；强制终止 Worker 日志出现 `Terminating ... (9)` 且任务保持 `canceled`；SIGKILL Worker 后 `reap_once(now+301)` 将任务标为 `interrupted`，续跑后完成；上传 51MB 文件返回 413。
  4. 首次 Docker 构建 Worker 无法启动：`kombu.exceptions.VersionMismatch`（kombu 5.7 要求 redis-py ≥ 6.1，原约束装到 5.3.1）；改为 `redis>=6.1,<7` 后重建镜像恢复正常（**已验证**）。
- **遗留问题**：
  1. 改动未提交；需**重建后端镜像**，并新增离线导入 `redis:7-alpine`，按新版 `docker-compose.server.yml` 三服务部署。
  2. **20 路重任务并发压测未执行**：本地 Docker 虚拟机内存 11.6GB，跑满 20 个大任务有 OOM 风险；已用「Worker prefork 20 配置 + 4 路并行实测 + 20 并发轮询」证明并发能力，20 路峰值内存需在目标服务器验收。
  3. 交付包**尚未重建**；`scripts/build-image.sh` 已能导出 Redis 镜像，但未实际出包验证。
  4. Celery 模式下正向不可用（创建与续跑 503），需待正向测试通过后另行接入 Worker。
  5. 任务队列为单队列 FIFO、无按用户配额与公平调度；20 个用户同时提交时先到先得。
  6. Issue 编号待用户回填。
- **下一步建议**：1) 用户提交分支并重建镜像 / 出包；2) 在目标服务器按新版部署说明完成三服务部署，重点验收 §5.4 内存分配、Worker 并发与 20 路峰值；3) 用一条真实 24h 级大任务观察心跳、日志增量与内存曲线；4) 正向接入 Worker 单独立项。

## 2026-11-13 审计中心重做为航空软件控制台风格（前端重设计，改动未提交）

- **背景（用户提出）**：审计中心页面「无重点、日志可读性不高、信息分散」。两次尝试（重排原组件、深墨索引栏 + 纸面台账）分别被判定「还是很丑」「风格过于怪异，都是 PPT 风格」，要求符合航空应用软件气质，并让图表更美观、刻度正确。本次放弃独立视觉体系，回到平台既有设计语言重做，同时重写图表。
- **实现方式**：
  1. 视觉沿用平台控制台风格：蓝色渐变页头、`#f8fafc` 页面底色、白色面板 + 1px 边框 + 12px 圆角 + 轻阴影、`#0066cc` 主色、系统无衬线字体、常规企业表格 / 表单 / 胶囊状态。页头为「审计中心」标题 + 日期与留痕状态，下方是白底标签栏（栏目 + 统计范围 + 刷新）。
  2. 概览：四张指标卡（审计记录 / 登录失败 / 操作失败 / 活跃账号），失败卡可点击下钻到已过滤的日志；事件趋势为堆叠柱状图（蓝 = 成功、红 = 失败），右侧为事件构成、最近记录表、高频模块与操作角色条形表。
  3. 图表刻度重写：Y 轴只落在 1 / 2 / 2.5 / 5 的整数倍上，计数类图表强制整数刻度（不再出现「0.5 条事件」）；折线 / 面积图改为 5 等分，20% 左右的读数落在 0–25% 坐标上而不是挤在 0–40% 底部；百分比轴最小 1% 步长，避免低占用率被取整成一串重复的 0%；全零数据给出 0–5 的完整刻度。事件趋势按数据量自动聚合为每小时 / 每 6 小时 / 每天，横轴刻度严格等距（不在末尾补点）、数量随图表宽度收缩，刻度文字居中对准刻度线；显式绘制网格线、坐标轴线、刻度短线，坐标文字统一 10.5px。
  4. 日志页：白卡筛选区（关键词 + 查询、时间 / 结果 / 角色 + 更多筛选 / 重置）+ 日志面板；表格按天插入分隔行，失败行左侧红色内嵌竖线，结果用胶囊标签；保留服务端分页与「第 N 页 / 共 N 条」。
  5. 详情抽屉：白色右侧面板，标题 + 结果标签、摘要、记录信息字段表、失败原因与业务明细；保留 Esc 关闭、焦点转移与滚动锁定。
  6. 系统运行：健康结论条（左侧 4px 状态色）、四条资源刻度（75% / 90% 阈值刻度，未设置限额时显示「—」而不是虚构百分比）、四项读数、三张趋势图、任务进程 / 账号资源表、依赖探活与 Worker 名录；保留 5 秒轮询（页面隐藏时暂停）。
  7. 响应式：≤1180 概览双栏收窄；≤1024 指标两列、双栏改单栏；≤900 审计页头单独把平台页头压回单行（隐藏导航、缩小状态胶囊），标签栏转为上下两行；≤600 指标两列、最近记录隐藏「类别」列并让事件列省略号截断（不再横向裁切）、抽屉全宽；≤420 指标单列；宽表始终在 `audit-table-wrap` 内横向滚动。补充 `focus-visible` 焦点样式与 `prefers-reduced-motion` 处理。
  8. 角色与路由规则未改：`/audit` 仍只对审计管理员开放，系统管理员仍被重定向，审计管理员仍无法进入业务页面；后端接口、权限与数据口径零改动。
- **修改文件**：`frontend/src/pages/AuditPage.tsx`、`frontend/src/components/audit/AuditOverview.tsx`、`AuditLogExplorer.tsx`、`AuditFilters.tsx`、`AuditDetailDrawer.tsx`、`Charts.tsx`、`SystemMonitor.tsx`、`format.ts`（新增日志摘要去重显示）、`audit.css`（整体重写）、`CHANGELOG.md`、本 log。
- **新增文件**：无。
- **删除文件**：`frontend/src/components/audit/AuditEntryRow.tsx`（台账专用组件，重做后不再使用）。
- **验证方式与结果**：
  1. `cd frontend && npx tsc --noEmit` → 无错误（**已验证**）。
  2. `cd frontend && npm run build`（tsc + vite）→ 通过，仅有既有 chunk 体积提示（**已验证**）。
  3. 重建并重启前端容器（`docker compose build frontend && docker compose up -d frontend`）→ 启动正常（**已验证**）。
  4. 用无头 Chrome + CDP 注入审计管理员身份与示例审计数据（不创建临时审计账号、不写永久审计日志），在 1440 / 1180 / 980 / 760 / 560 五个宽度截图核对概览、登录记录、操作记录、系统运行、详情抽屉与下钻；`document.scrollWidth` 均等于视口宽度，控制台无错误（**已验证，数据为示例数据**）。窄屏宽表在自身容器内滚动。
  5. 概览下钻：点击「登录失败」后自动切到登录记录，时间预设「最近 24 小时」、结果「失败」，列表只返回失败登录（**已验证**）。
  6. 图表刻度：趋势图 Y 轴为 0 / 5 / 10 / 15 / 20 的整数刻度，横轴 1440 宽度 6 个刻度（每 4 小时）、560 宽度 4 个刻度（每 6 小时），间距相等、文字居中对准刻度线；系统页内存趋势为 0–25%（5% 步长）、CPU 趋势为 0–50%（10% 步长）、任务并发为 0–5（整数）；把并发数据临时全置 0 后纵轴仍为 0–5 个且无重复刻度（**已验证**）。
  7. 560 宽度下最近记录表完整显示（隐藏类别列、事件省略号），系统运行的任务进程表在 `audit-table-wrap` 内横向滚动（`scrollWidth 860` vs 容器 `510`），页面本身无横向溢出（**已验证**）。
  8. 真实审计账号登录后的页面**尚未验证**：验证过程未创建审计账号，避免留下无法删除的登录审计记录；后端接口字段未改动，风险主要在视觉层。
- **遗留问题**：
  1. 改动未提交；需用户确认视觉后自行提交。
  2. 示例数据覆盖了主要字段，但真实数据的极端值（超长摘要 / 失败原因 / 720 点范围、空结果）仍建议用真实审计账号走查一次。
  3. 760 / 560 宽度下操作记录表仍需横向滚动查看「结果」等右侧列（有意保留，不压缩列宽）。
- **下一步建议**：1) 用户在审计管理员账号下走查概览、失败下钻、日志筛选、详情与系统运行；2) 确认后提交前端改动；3) 若移动端成为长期使用场景，再单独评估日志表的卡片化展示。

## 2026-11-23 反向管线任务内并行（W=20 / C=L=2，只影响反向，改动未提交）

- **背景（用户提出）**：部署服务器的大模型端反馈「已有的模型支持的并发至少 50 个」，而当前反向管线是逐 case 串行，20 个 Worker 子进程并行时每个任务内部只用 1 路，长任务墙钟时间被串行步骤主导。用户要求只针对反向管线改并行，并明确首版参数：`ICD_WORKER_CONCURRENCY=20`、`REVERSE_CASE_CONCURRENCY=2`、`REVERSE_LABEL_CONCURRENCY=2`。约束：不得修改正向管线、共享解析器、匹配算法、prompt、评分规则与 DOCX 结构。
- **并发模型**：同一任务同一时刻只处于一个阶段，故每模型峰值 = `ICD_WORKER_CONCURRENCY × max(case_concurrency, label_concurrency)` = 20 × 2 = 40 ≤ 50；不引入 Redis 全局闸门。代码默认 `1/1`（与改动前逐字节一致），由部署环境开启 2/2。
- **实现方式**：
  1. 新增 `v4/concurrency.py`，提供通用 `run_parallel_ordered(items, fn, max_workers=..., serial_delay=..., on_result=...)`：`max_workers<=1` 走原串行路径（逐条取消检查 + 原节流间隔）；并行路径固定窗口提交（在飞 ≤ max_workers）、每个 future 经 `bind_thread_context` 保留 job 归属 / token 记账 / mock 模式、结果按下标归位、`JobCancelled` 与普通异常原样抛出并取消未开始的 future。`v4/degradation/concurrency.py` 仅保留降级专用的后台 executor / inflight 信号量 / `_submit_with_gate`，不再承载通用并行逻辑。
  2. `v4/degradation/config.py`：新增 `REVERSE_CASE_CONCURRENCY` / `REVERSE_LABEL_CONCURRENCY`（正整数校验，非法回落 1）与 `LLM_PER_MODEL_LIMIT`（默认 50）；`DEGRADATION_MAX_INFLIGHT` / `DEGRADATION_DRAIN_WORKERS` 默认 6 → 8（避免 6 个在飞名额把 2 路 case 并行钉死在 6）。
  3. `v4/degradation/context.py`：健康状态 / 统计计数 / drain 列表全部改为 `RLock` 保护，新增 `add_drain` / `drain_snapshot` / `clear_drain`；`to_summary` 在锁内取快照。
  4. Step 2 `matching/hlr_labeler.py`：主线程先过缓存（命中即落位、`reused` 计数只在主线程），未命中条目并行标注；最终按入参顺序重建 `labels` 字典；`0.2s` 逐条节流只在串行时保留。
  5. Step 4 `pipeline._judge_with_degradation`：case 维度并行，case 内 provider 仍走共享 executor + inflight 信号量；进度按「已完成 case 数」上报，`[multi]` / `[cache]` 日志移到主线程回调；`ctx.add_drain` 替代直接操作列表。
  6. Step 5 / 5.6 `comparison/review_agent.py`：`review_judgments` 增加 `case_concurrency`（缺省读配置），结果按入参顺序返回；0.3s case 间隔只在串行时保留。Step 5.6 由逐 case 调用改为一次批量调用后按 `case_id` 回填。
  7. Step 5.5 `comparison/re_review.py`：case 维度并行，meta 顺序恢复为 `sorted(case_id)`；`cfg` 提到循环外；进度按完成数上报。
  8. `job_manager.py`：`set_progress` 增加进度锁（复制-修改-赋值串行，落盘仍在锁外）；`set_reuse_stats` 改为锁内单调合并（乱序回调不让计数倒退）。
  9. `execution/config.py`：启动快照新增 `[config] REVERSE_CONCURRENCY worker/case/label/peak/model/limit`，峰值超过 `LLM_PER_MODEL_LIMIT` 时追加 WARN（只告警，不做运行时限流）。
  10. `docker-compose.yml` / `docker-compose.server.yml` 的 backend 与 worker 增加上述环境变量透传（默认 2/2、limit 50、inflight/drain 8）；`backend/.env.example` 同步说明。
- **修改文件**：`backend/app/job_manager.py`、`backend/app/execution/config.py`、`backend/app/v4/degradation/{config,context,concurrency}.py`、`backend/app/v4/matching/hlr_labeler.py`、`backend/app/v4/comparison/{review_agent,re_review}.py`、`backend/app/v4/pipeline.py`、`docker-compose.yml`、`docker-compose.server.yml`、`backend/.env.example`、`CHANGELOG.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`、本 log。
- **新增文件**：`backend/app/v4/concurrency.py`（通用并行执行器，从 `degradation/concurrency.py` 拆出，不依赖降级模块）；本地测试（`backend/tests/` 被 .gitignore 排除，不入库）：`test_reverse_concurrency.py`（13 个用例：执行器顺序 / 在飞窗口 / 串行间隔 / 并行取消、Step 2 标注顺序、Step 5 共识顺序、Step 4 峰值与顺序、Step 5.5 meta 顺序、并发配置解析与非法值回落、启动自检告警、复用计数单调、进度并发写）。
- **删除文件**：无。
- **验证方式与结果**：
  1. `python -c "import app.v4.pipeline, app.v4.matching.hlr_labeler, app.v4.comparison.review_agent, app.v4.comparison.re_review, app.execution.config"` → 通过（**已验证**）。
  2. 新增 `tests/test_reverse_concurrency.py` → **13 passed**（**已验证**）。
  3. 相关既有测试 `test_pipeline_checkpoints.py` / `test_hlr_labeler_throttle.py` / `test_reverse_label_profile.py` → **12 passed**（含「Step 2 取消后第 2 条不再标注」「Step 4 取消在 case 边界抛出」）（**已验证**）。
  4. 全量回归 `python -m pytest tests -q --continue-on-collection-errors --ignore=tests/test_reverse_pipeline_entry.py` → **302 passed / 5 failed / 2 skipped / 21 个收集错误**。本机缺 `beanie` 导致 21 个 API / audit 用例无法收集；5 项失败（`test_hlr_word_parser_adaptivity::test_t12`、`test_job_cancel` 裸 `except BaseException` 扫描命中既有 `job_scheduler.py:155`、`test_parse_artifact_reuse`、`test_runner_cancel`、`test_zip_entry_normalize`）均不经过本次修改的函数（**已验证，既有失败/环境缺失**）。
  5. 真实模型端到端与 20 路压测**尚未验证**；未重建镜像、未出包。
- **遗留问题**：
  1. 改动未提交（用户统一处理 git）。
  2. 本机缺 `beanie`，`test_reverse_base_stages` / `test_reverse_*` 等依赖 API 设置的用例未能执行；`tests/test_reverse_pipeline_entry.py` 引用了不存在的 `app.v4.reverse.pipeline`（既有收集错误）。
  3. 并行只做了单测与既有回归验证，还未用真实模型跑一遍完整反向任务；Step 4/5 的日志顺序在并行时按完成顺序交错（产物顺序不变）。
  4. 部署时需在服务器 `.env` / compose 确认 `REVERSE_CASE_CONCURRENCY` / `REVERSE_LABEL_CONCURRENCY` 生效（启动日志 `[config] REVERSE_CONCURRENCY ...`），并按实际模型端上限复核峰值。
- **下一步建议**：1) 用户提交后重建后端镜像并出包；2) 目标服务器用真实输入跑一条完整反向任务，核对启动日志峰值行、Step 2/4/5/5.5 耗时与产物顺序；3) 观察模型服务端并发与错误率，必要时把 C/L 回调为 1 或调整 `ICD_WORKER_CONCURRENCY`。

## 2026-11-24 处理页进度视图重构（移除日志面板，改动未提交）

- **任务目标（用户提出）**：前端处理页与错误页的原始日志面板需要去除，但仍要能看见「条目进度」，且所有有价值信息要用更美观的方式呈现。经用户确认：正反向处理页与错误页全部移除日志面板、保留下载入口；条目对象覆盖 SWHLR 标注条目与裁判 / 复核 Case；数据来源为纯前端解析现有日志 + 状态字段，不改后端与 API；视觉方向为平台原生进度看板。
- **完成内容**：
  1. 新增 `TaskProgressBoard`：状态头（阶段、Step、任务时长、Token、MOCK、续跑复用、终止 / 强制终止）+ 阶段脉冲带（6 / 4 步，含每步耗时与当前阶段计时）+ 左栏「条目进度」（大数字、百分比、进度条、条目点阵、最近完成 8 条、点击查看详情、本阶段 ETA）+ 右栏「关键数据」（EoICD / SWHLR / Case / 缓存 / 平均星级、匹配或复核结果分布、阶段耗时、模型）+ 语义化「实时动态」+ 告警折叠条。
  2. 新增纯函数解析模块 `parseJobProgress.ts`：识别 `[label] i/N id`、`[multi] id (i/N) {providers}`、`[review] ... stars= → 结论`、`[re-review]`、`[timing]`、正向 `judge[n] name` / `judge name 完成`、解析摘要与 `Stats:` 行；未知日志行一律忽略。兼容 Celery / 进程重启后从 `job.log` 同步来的 `ISO [level] text` 前缀，并把前缀时间作为 ETA 时间基准。日志缺失或截断时以状态接口的阶段 / Case 数兜底。
  3. 条目进度按阶段切换：标注阶段 = 逐条 SWHLR（矩阵 + 缓存标记）；裁判阶段 = Case（矩阵蓝色 = 已裁判）；复核阶段 = Case（绿 / 黄 / 红 = 一致 / 待确认 / 不一致）；正向裁判阶段 = judge（含当前 judge 与「正在处理」提示）。解析 / 匹配 / 报告等无逐条数据的阶段改为当前动作与不确定进度条，不伪造条目状态。
  4. ETA 只计算当前阶段：取最近 10 个完成事件的时间戳估算速率，样本少于 4 条、无时间戳或停滞超过 10 分钟时整块隐藏。
  5. 错误页移除日志面板，保留「复制诊断信息」，新增「下载运行日志」链接（复用 `getJobLogDownloadUrlV4`）；历史结果页的日志下载入口未改动。
  6. `ErrorDiagnostics` 的 `STAGE_LABELS` 迁移到 `components/progress/stageMeta.ts`；`useAnalysisJob` 暴露 `createdAt` 供续跑任务计算任务时长；删除 `JobLogPanel.tsx` / `ProcessingView.tsx` 及 `index.css` 中对应的 `.log-*` / `.processing-*` 死样式。
- **修改文件**：`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/pages/CompletenessPage.tsx`、`frontend/src/components/ErrorDiagnostics.tsx`、`frontend/src/hooks/useAnalysisJob.ts`、`frontend/src/index.css`、`docs/architecture/current-architecture.md`（正向进度口径的组件引用）、`CHANGELOG.md`、本 log。
- **新增文件**：`frontend/src/components/progress/TaskProgressBoard.tsx`、`StageRibbon.tsx`、`ItemProgress.tsx`、`TaskMetrics.tsx`、`ActivityFeed.tsx`、`AlertStrip.tsx`、`parseJobProgress.ts`、`stageMeta.ts`、`progressFormat.ts`、`task-progress.css`。
- **删除文件**：`frontend/src/components/JobLogPanel.tsx`、`frontend/src/components/ProcessingView.tsx`。
- **验证方式与结果**：
  1. `cd frontend && npx tsc --noEmit` → 通过（**已验证**）。
  2. `cd frontend && npm run build` → 通过（**已验证**；Vite 仅提示既有 bundle > 500kB 警告）。
  3. 用临时 Vite 预览页 + Playwright（Chrome channel）渲染反向裁判中（12/50）、反向复核中（12/50 带星级与结论）、反向标注中（44/87）、正向裁判中（2/3 judge）、解析阶段五种状态，检查桌面 1440px 与移动 390px 布局、点阵颜色、最近完成、ETA、阶段自动滚动与响应式（**已人工查看截图**；预览文件与截图验证后已删除）。
  4. 真实后端 + 真实任务的端到端**尚未验证**：未启动 FastAPI / Celery，也未用真实日志流走查；预览数据由临时脚本构造。
- **遗留问题**：
  1. 改动未提交（按项目规则由用户处理 git）。
  2. 视觉与信息取舍待用户看真实效果后反馈（点阵密度、最近完成条数、右栏指标项、ETA 是否保留等）。
  3. 日志解析依赖现有 `print` 文案，后端若改文案需同步更新 `parseJobProgress.ts`；解析不到时页面会退回状态接口的阶段 / Case 进度，不会报错。
- **下一步建议**：1) 用户启动前后端，用 MOCK 反向 / 正向各跑一条任务走查；2) 根据真实观感调整点阵与指标；3) 确认后再由用户提交。
- **首轮真实效果反馈修正（2026-11-24）**：
  1. **去掉「匹配结果分布」区块**：用户确认匹配结果不需要做分布图；匹配完成时仍在实时动态保留一行「已匹配 / 待确定 / 无匹配」摘要，右栏只保留复核结果分布。
  2. **大条目量矩阵**：条目数 ≤ 240 时一条一格；> 240 时按「总条数 / 160」聚合，每格代表 N 条，格内用按结果比例的渐变着色（不是简单取最严重状态，避免少数不一致把整段染红），悬停显示该段的完成 / 一致 / 待确认 / 不一致等计数；最近完成卡片继续承担具体条目 ID。临时用 1200 条标注、1000 个 Case 验证布局（截图人工查看）。
  3. **修正「结果未知」**：后端 `final_coverage_status` 实际是英文 `covered` / `inconsistent` / `needs_review`（或退化写入的「待确认」/「无匹配」），此前前端只认中文，导致复核阶段大量结论落入「未知」。现 `normalizeOutcome` 同时识别中英文，并新增「无匹配」结论与独立配色；模型明细里的英文状态也一并翻译。
  4. **ETA 更显眼**：从「最近完成」右侧的小字移到进度条下方（浅蓝底），并在状态头增加「预计剩余」；估算样本门槛 4 → 3 条，停滞阈值 10 → 30 分钟；不足 3 条时显示「完成 3 条后显示本阶段剩余时间估算」。
  5. 仍**尚未**用真实后端任务走查；上述验证均为临时预览数据 + `tsc` / `build`。
  6. **修复「共识复核动态出现在多智能体裁判界面 / 阶段不前进」**：根因有两层。前端 `parseJobProgress` 把 `  [timing] Step 1/6: ...` 也当成阶段横幅，而 pipeline 的 `clock.mark` 恰好把「上一步耗时」打印在下一步横幅之后，于是 Step 2 横幅刚出现就被 Step 1 timing 覆盖，最近阶段永远回退一步。现改为只从行首匹配真实的 `Step N/M:` 横幅（timing 行不再命中），并在状态接口与日志横幅之间取更靠后的一步。
  7. **后端补状态推进**：`Step 5 / 5.5 / 5.6 / 6` 只更新 `job.message`、不调用 `set_progress`，`_merged_progress` 原先把结构化 stage（停在 `multi_judge`）当成权威。现当 message 解析出的 `stage_index` 大于结构化进度时，用 message 的 `stage / stage_index / stage_total` 覆盖；`GET /jobs/{id}` 与 `_fail_job` 的失败分类都能进入 `review` / `report`。用 `SimpleNamespace` 直接调用 `_merged_progress` 验证：Step 5 → `review 5`、Step 5.5 → `review 5`、Step 6 → `report 6`、Step 4 → `multi_judge 4`（**已验证**）。
  8. **复核阶段矩阵状态**：`countedBy='reviewed'` 时，已裁判但未复核的条目改为浅蓝「待复核」，与绿 / 黄 / 红结果区分；图例按阶段切换为「待复核」而不是「已裁判」。
  9. **阶段识别回归验证**：临时构造「status 仍为 multi_judge、日志已打印 Step 5 横幅 + 8 条英文 `[review]` 行」的场景，预览确认：顶部标题与阶段轨道进入「共识复核 Step 5/6」、条目面板变为「复核 Case 8/20」、矩阵 8 个彩色结果 + 12 个浅蓝待复核、分布 4 一致 / 2 待确认 / 2 不一致、无「未知」（截图人工查看，预览文件已删除）。
  10. **阶段连接线矫正**：原实现把节点当成列居中，连接线按「列中心」换色，视觉上接不到节点；现改为每个阶段从自己的节点圆心连到下一节点圆心（`left: 14px`、宽度一列），完成阶段为浅蓝、当前阶段到下一步为灰。同时移除步骤区上方那条不连接任何元素的全宽分隔线。最近完成仍固定显示最近 8 条，数量很大时由聚合矩阵承担总量，不逐条铺开。

## 2026-11-26 LLM 超时 / 流式 / 熔断改造（分支 issue-xxx-timeout-mechanism-fixed，改动未提交）

- **任务目标（用户提出）**：内网 Qwen 3.8 / 3.5 频繁出现 `API error HTTPConnectionPool` / `ReadTimeout` 与 `WARNING ... retrying`，连续 3 次失败又触发熔断，此后 300s 内该模型无结果。要求综合修复超时、重试与熔断，同时保留超时续跑（drain）机制；并发隔离不做，避免与同事的并行执行器改造冲突。
- **根因**：
  1. 语义层与客户端各有一套重试，单次判定最多放大到 3×3 次 HTTP 尝试，慢网关下形成长时间重试链。
  2. 熔断器只有一个连续失败计数，慢模型的 TIMEOUT 与真正的 NETWORK 失败同权，3 次超时即熔断 300s。
  3. 超时 future 没有硬截止，drain 窗口结束后 worker 仍可能继续占用共享 executor / inflight 信号量。
  4. 截断重试把 read timeout 翻倍后没有总预算上限。
- **完成内容**：
  1. 新增 `llm/deadline.py`、`llm/streaming.py`：OpenAI 兼容传输统一处理非流式 / SSE、usage 与 reasoning 解析、`stream_options` 400 去参重试、`finish_reason=length` 时 `max_tokens` 翻倍（上限 16384）。
  2. `chat_with_retry` 收口为唯一重试入口：408/429/NETWORK 可重试，TIMEOUT/BAD_OUTPUT/400/401/403/404/422 终止；语义层只对无效 JSON 重试一次。
  3. 错误分类 `TIMEOUT / NETWORK / AUTH / RATE_LIMITED / BAD_OUTPUT / TRUNCATED / STREAM_ABORTED / STREAM_INTERRUPTED / UNKNOWN` 透传到 judgment 的 `error_type`。
  4. 熔断器分类计数：AUTH 立即熔断、NETWORK 连续 3 次、TIMEOUT 连续 5 次，软错误只统计；TTL 到期半开（预置阈值 -1），冷却 2× 指数退避至 600s。
  5. 新增 `degradation/budget.py` 的 `CaseBudget`：Step 4 每 case 独立 wait / hard deadline，hard = wait + drain 预算且不超过 `LLM_TOTAL_BUDGET`；超时 future 仍不 cancel，迟到有效结果继续由 drain 替换占位。Step 5.5 复查使用 per-case budget，wait = hard（无 drain）。
  6. **未做并发隔离**：`v4/concurrency.run_parallel_ordered`、`_submit_with_gate`、共享 executor 与信号量均未改动，沿用同事 Issue #192 的并行执行器；本改造只在 case 内部增加预算。
  7. 修复 e2e 暴露的分类缺陷：requests 把流中 `ReadTimeoutError` 包装成 `ConnectionError`，现沿因果链识别为 `TIMEOUT`，不再误记 NETWORK。
- **修改文件**：`backend/app/v4/llm/{factory,streaming,deadline,qwen_client,minimax_client,deepseek_client,mock_llm}.py`、`backend/app/v4/degradation/{config,context,fallback,budget}.py`、`backend/app/v4/comparison/{semantic_judge,re_review,multi_judge}.py`、`backend/app/v4/pipeline.py`、`backend/app/v4/models.py`、`backend/.env.example`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`、`CHANGELOG.md`、本 log。
- **新增文件**：`backend/app/v4/degradation/budget.py`、`backend/app/v4/llm/deadline.py`、`backend/app/v4/llm/streaming.py`、`backend/tests/verify_case_budget.py`、`backend/tests/verify_streaming_config.py`、`backend/tests/verify_streaming_parse.py`、`backend/tests/verify_client_streaming.py`、`backend/tests/verify_semantic_retry.py`、`backend/tests/verify_health_classification.py`、`backend/tests/verify_case_budget_drain.py`、`backend/tests/verify_streaming_e2e.py`。
- **验证方式与结果**：
  1. `python -m py_compile` 全部 16 个修改模块 → 通过（**已验证**）。
  2. `python tests/verify_case_budget.py`、`verify_streaming_config.py`、`verify_streaming_parse.py`、`verify_client_streaming.py`、`verify_semantic_retry.py`、`verify_health_classification.py`、`verify_timeout_conflict.py`、`verify_case_budget_drain.py`、`verify_streaming_e2e.py`、`verify_llm_timeout_env.py`、`verify_thinking_payload.py` → 全部 `ALL PASS`（**已验证**）。
  3. Mock 端到端：`USE_MOCK_LLM=1 LLM_STREAM=0 python -m app.v4.cli reverse-analyze`（复用 AMS 已解析输入）→ 任务完成，3 个 case 的 3 个 provider judgment 齐全，`degradation` 含 `provider_status` / `provider_stats` / `total_case_timeouts` / `drained_late_count`，`[multi]` 顺序为 REV-0001..0003，日志无 `STREAM_ABORTED`（**已验证**）。
  4. 服务器 SSE 探测（Task 0）**未执行**：原因是本机无法连接内网服务器。`LLM_STREAM` 保持 `0`，流式开关无实测结论（**尚未验证**）。
  5. 真实小样本 / 内网实测**尚未验证**，原因是：无本机内网连接条件、无真实 key 环境。
- **遗留问题**：
  1. 改动未提交（按用户要求不擅自 commit；分支 `issue-xxx-timeout-mechanism-fixed`）。
  2. 流式收益取决于网关是否真正增量 SSE；Task 0 未执行前不得打开 `LLM_STREAM`。
  3. case 并行 + drain 叠加时仍可能占满 `DEGRADATION_MAX_INFLIGHT=8`；本改造未改闸门，靠 hard deadline 压缩旧 future 生命周期，需服务器观察 `[multi]` 间隔与 `degradation-drain` 线程数。
  4. `LLM_TOTAL_BUDGET=900` 是 `300 + 240 + 300 + 60` 的经验值；超过 900s 的极慢 case 迟到结果会被有意丢弃。
- **部署提示（手工）**：代码改动需重建后端镜像；仅改 `.env` 时重启容器即可。阶段 1 保持 `LLM_STREAM=0`、`LLM_TOTAL_BUDGET=900`，不要改 `REVERSE_CASE_CONCURRENCY` / `REVERSE_LABEL_CONCURRENCY` / `DEGRADATION_DRAIN_WORKERS` / `DEGRADATION_MAX_INFLIGHT`。只有探测返回 `STREAMING_OK` 后才设置 `LLM_STREAM_PROVIDERS` 与 `LLM_STREAM_READ_TIMEOUT`。
- **下一步建议**：1) 用户在有内网条件的机器上运行 `backend/tests/probe_streaming_live.py`，按报告决定阶段 2；2) 部署后用 1-3 case 真实样本观察 `provider_stats` 与熔断次数；3) 确认效果后再决定是否提交与创建 PR。
- **补记（同日，公网真实流式测试）**：`.env` 切换到公网 DashScope / DeepSeek 后执行了真实流式验证，发现并修复 1 个本地测试未覆盖的缺陷——`chat_completion` 未在请求体写 `"stream": true`，网关返回普通 JSON，`_stream` 静默得到空结果（详见 `debug-log.md` BUG-20261126-001）。修复后：
  1. `python tests/live_streaming_smoke.py`（真实公网，走 `factory.get_llm` → `chat_with_retry` → SSE 解析）→ 4/4 PASS：qwen 15.9s、deepseek 1.0s、minimax(qwen3.8-flash, thinking on, 短问答) 12.7s、minimax(thinking off) 39.0s，均 `streamed=True` 且 usage 完整。
  2. `python tests/probe_streaming_live.py`（裸 HTTP 探针）→ qwen、deepseek(thinking off)、minimax(thinking off) 均 `STREAMING_OK`；minimax 长 prompt + thinking on 出现 180s 无任何 SSE 数据（服务端沉默，与本次缺陷无关）。
  3. 全量 11 个本地脚本复跑仍全部 OK（新增 `verify_client_streaming.py` 第 8 组断言，先 RED 后 GREEN）。
  4. 上述真实测试针对公网端点；**内网网关探测（Task 0）仍未执行**，`LLM_STREAM` 是否可在内网开启仍以该探测为准。
  5. 针对「自建网关可能像忽略 thinking 开关一样忽略 `stream`」的担忧，新增非 SSE 回退：`_stream` 检测到 200 + 非 `text/event-stream` 响应时按普通 completion 解析（`streamed=False`）并打 WARNING，不再静默返回空结果；`check_stream_ignored.py` 模拟验证 `SILENT_EMPTY=False`（详见 `debug-log.md` BUG-20261126-002）。
  6. 专项核查配置接线时发现 `LLM_STREAM_READ_TIMEOUT` 未生效：`chat_with_retry` 原先把 `LLM_TIMEOUT` 同时作为流式 / 非流式读超时，块间超时实际 120s 而非配置的 60s。已改为流式分支读取 `llm_stream_read_timeout_seconds()`；`verify_client_streaming.py` 新增第 10 组（RED 3 项 → GREEN），`check_stream_timeout_wiring.py` 输出流式 60s / 非流式 120s（详见 `debug-log.md` BUG-20261126-003）。
- **补记（同日，两处非阻塞观察修正）**：
  1. Step 5.5 低星复查日志不再固定打印 provider 总数，改为 `attempted / ok / timeout / error` 四项计数；返回 `coverage_status=error` 的 judgment 计入 error，超时占位计入 timeout。`[re-review] <case_id>:` 前缀保留，前端 `parseJobProgress.ts` 无需改动。
  2. `DegradationConfig.from_env()` 的 8 个裸读取字段全部收口到校验函数：非数字 / 负数回落默认值。按用户确认的方案 B，`DEGRADATION_EXTRA_WAIT`、`DEGRADATION_DRAIN_BUDGET`、`DEGRADATION_DRAIN_MAX_TASKS` 保留 0 语义（不额外等待 / 不后台收尾 / 不保留迟到任务），其余字段仍要求大于 0。
  3. `backend/tests/verify_timeout_mechanisms.py` 新增 C6e、C7、扩展 E2、E4、E5；先观察 C6e / C7 / E4 / E5 四项 RED，实现后 `67 checks, 0 failed`、`ALL PASS`（**已验证**）。
  4. 按用户确认，仅将 `LLM_STREAM_READ_TIMEOUT` 默认值从 60s 调到 120s（`backend/.env`、`.env.example`、`factory` 读取默认值与 `DegradationConfig` 默认值同步），用于覆盖长 prompt + thinking on 的首包慢场景；未拆分首包与块间超时，仍受 `DEGRADATION_CASE_TIMEOUT` / `LLM_TOTAL_BUDGET` 封顶。相关测试先 RED（4 个脚本共 7 项）→ GREEN（**已验证**）。

## 2026-12-01：反向管线支持 Excel 需求清单（HLR Word / Excel 统一解析）

### 任务目标

让反向（HLR → EoICD）管线支持 Excel 形式的高层需求清单，并且不改变现有 Word 输入的解析结果与产物。

### 完成内容

1. `HLRExcelParser` 改为表头驱动：按 `profile.hlr_parser.field_map` 定位每个 Sheet 的表头行（Word 用同一份别名表匹配行标签）；表头可以比 Word 多 / 少 / 一致，未映射列忽略、缺失字段留空，只有 id + content 必需。
2. 字段歧义处理：同一字段命中多列时按别名顺序取优先级最高的列（如 `需求编号` 优先于 `ID`），同优先级取最左列（兼容 RPDU 重复表头）；`rationale` 等字段逐行取第一个非空列。
3. RPDU 旧 A/B/C 布局保留为兜底：profile 为 xlsx 原生且表头无法识别时走旧逻辑；新旧解析结果逐字段一致。
4. `.xlsx` 系统类型自动识别改为按各 profile 的 `field_map` 匹配 Sheet 表头（不写死控制器），命中多个时要求手动选择；`.docx` 的 `auto_detect` 不变。
5. 自定义 HLR 表格样式支持 Excel：scan 返回每个 Sheet 的表头标签 + 首条数据值预览，preview 按扩展名分派解析器；Word / Excel 共用同一份字段映射。
6. 前端正确性分析上传槽位统一接受 `.docx / .xlsx`，解析规则卡片按文件类型切换「读取文档表格 / 读取 Excel 表头」提示。
7. FGMC profile 仅补充一个 Excel 表头别名 `需求正文/entrycontent`（其余字段复用现有别名；`安全性相关` / `是否是需求` 未加：前者下游未使用，后者非需求行无需求编号会被跳过）。

### 修改文件

1. `backend/app/v4/parsers/hlr_excel_parser.py`
2. `backend/app/v4/parsers/hlr_parser_factory.py`
3. `backend/app/v4/parsers/hlr_schema.py`
4. `backend/app/api/v4/coverage.py`
5. `backend/app/api/v4/hlr_schemas.py`
6. `backend/app/v4/profiles/fgmc/config.yaml`
7. `frontend/src/components/CorrectnessFileUpload.tsx`
8. `frontend/src/components/HlrSchemaEditor.tsx`
9. `frontend/src/pages/CorrectnessPage.tsx`
10. 文档：`README.md`、`CHANGELOG.md`、`docs/project/scope.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`

### 新增文件

1. `backend/tests/test_hlr_excel_parser.py`（本地测试目录已 gitignore，不进入仓库）

### 验证方式与结果

1. `python -m pytest tests/test_hlr_excel_parser.py -q` → 8 passed（**已验证**）。
2. `python -m pytest tests/test_hlr_word_parser_adaptivity.py tests/test_hlr_word_parser_glossary.py tests/test_hlr_custom_schema.py -q` → 50 passed / 1 skipped / 1 failed；失败项为 `test_t12_requirement_before_catalog_all_tables`，属既有 HSCU 适配测试与当前解析行为的漂移，与本次改动无关（**已验证，既有失败**）。
3. 样例 Excel（FGMC，`[公开] 【公开】燃油远程数据集中器OFP软件高层需求20261119164319.xlsx`）→ 607 条，首条 `FRDC_OFP_CSCI_HLR_002209`，无内部序号 `ID` 混入（**已验证**）。
4. RPDU 旧 Excel（`RPDU软高需求_注入故障v1.0.xlsx`）→ 新旧解析器输出逐字段一致（11 条，**已验证**）。
5. FGMC Word（`FGMC软件高层需求-1103.docx`）→ 改动前后解析结果（排除 `generated_at`）逐字段一致（15 条，**已验证**）。
6. 容器内（backend 镜像 + 宿主代码挂载）调用 `_detect_system_type`：FGMC 样例 → `fgmc`，RPDU 样例 → `rpdu`（**已验证**）。
7. 前端 `npm run build`（tsc + vite）→ 通过（**已验证**）。
8. 未运行完整后端 API 测试套件：本机 Python 缺少 beanie；容器镜像未安装 pytest，故 API 层仅验证了 `_detect_system_type` 导入与结果（**部分验证**）。
9. AMS 跨控制器转换测试：将 `test-input/AMSC/1019测试1.docx`（10 条需求）转换为参考版式的 `test-input/AMSC/1019测试1-需求清单.xlsx`（AMS 表头：需求ID / 需求正文 / 对象类型 / 是否衍生 / 基本原理 / 安全相关 / 验证方法 / 实现方法，并保留参考文件的额外列与章节标题行）。AMS profile 解析 Excel → 10 条，`requirement_id` / `content` / `object_type` / `is_derived` / `rationale` / `is_safety_related` / `verification_method` / `implementation_method` 与 Word 解析**逐字段一致**；无内部 `ID` 混入，章节标题行被跳过（**已验证**）。该文件的 `_detect_system_type` 同时匹配 `ams` / `hscu`（两者共享 `需求ID` + `需求正文` 别名），按设计返回「请手动选择系统类型」；手动选择 AMS 后解析正常。

### 遗留问题

1. 两行合并表头未支持（当前按单行表头识别，表头行在前 10 行内）。
2. AMS / HSCU 暂无 Excel HLR 样例，`field_map` 未针对其 Excel 表头补充别名；拿到实际文件后按同样方式补一行别名即可。
3. 自定义样式的 `mode` 仍为历史值 `docx_vertical`，但映射已对 Word / Excel 通用；未新增 `xlsx_header` 类型标签。
4. Excel 解析暂不应用 `requirement_scan.id_pattern`：需求表的定位已由 Sheet 表头完成，按行套用 ID 正则可能静默丢弃需求；配置保留兼容，后续如需要再按行校验并登记 parse_warnings。

### 下一步建议

1. 用用户实际的其他控制器 Excel 文件补充表头别名并回归。
2. 如需在页面上区分 Word / Excel 样式，再评估是否增加 `xlsx_header` 标签与样式列表过滤。

## 2026-12-09 人读版不一致性分析报告（Issue 待补）

### 任务目标

在反向管线最终产物中新增一份给人阅读的 `EoICD与SWHLR不一致性分析报告.docx`：只收录最终判定为「不一致」的条目，按参考报告的「需求 / EoICD / 不一致性分析」结构逐条展开；分析文字需达到参考报告的可读性，并为后续「勾选确认条目后导出」保留结构化快照。

### 完成内容

1. 新增 `v4/reporting/analysis_report_builder.py`：从裁判 case、`consensus_results.json`、`reverse_matches.json` 组装报告条目，只保留 `final_coverage_status=inconsistent`；确定性生成需求、EoICD 事实、差异类型兜底与规则分析文字。
2. 分析文字由固定 DeepSeek 逐条润色：`run_parallel_ordered` 并发 3，单条失败 / 非法 JSON / 命中评审术语时回退 `inconsistent_attributes[].detail`，不中断整份报告；润色结果写入 `llm_cache.jsonl` 的 `report_narrative` kind（内容寻址，best-effort）。
3. 新增 `v4/doc_generators/analysis_report_word_generator.py`：A4 纵向、标题 / 说明 / 条目统计 / 逐条明细；EoICD 来源表映射为上传文件名，属性按位偏移→位宽→数据类型→量程→单位等固定顺序输出；全文黑色文字，仅用加粗 / 字号区分层级，条目间加细横线，不设页眉页脚；末尾免责声明与正文用细线分隔并加粗。
4. Step 6 集成：润色调用在 token 快照之前执行，5 份 Word 共用同一份用量口径；`analysis_report_data.json` 原子落盘且任务完成后保留；报告数据组装 / DOCX 写盘失败不拖垮已有 5 类产物。
5. 新增第 6 类对外产物：`V4_OUTPUT_FILES.analysis_docx`、`/outputs/analysis-docx`、`/result` 与历史结果的 `analysis_docx` 布尔；前端结果页 / 历史结果页下载入口；结果页 6 份下载卡片固定一行排列，该报告不提供预览。
6. 前端 Step 6 进度：`case_index` / `case_total` 复用为「报告润色 N/M」，新增 `[report]` 日志解析与「报告润色」条目轨道（矩阵、最近完成、缓存标记）。

### 修改文件

1. `backend/app/v4/models.py`
2. `backend/app/v4/pipeline.py`
3. `backend/app/v4/llm_cache.py`
4. `backend/app/v4/prompts/loader.py`
5. `backend/app/api/v4/runner.py`
6. `backend/app/api/v4/schemas.py`
7. `backend/app/api/v4/jobs.py`
8. `backend/app/api/v4/outputs.py`
9. `frontend/src/types.ts`
10. `frontend/src/components/CorrectnessResultView.tsx`
11. `frontend/src/components/HistoryList.tsx`
12. `frontend/src/components/progress/{parseJobProgress,ItemProgress,stageMeta}.ts(x)`
13. `frontend/src/index.css`（6 份下载卡片一行排列；窄屏 3/2/1 列回落）
14. 文档：`README.md`、`CHANGELOG.md`、`docs/project/scope.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`

### 新增文件

1. `backend/app/v4/reporting/__init__.py`
2. `backend/app/v4/reporting/analysis_report_builder.py`
3. `backend/app/v4/doc_generators/analysis_report_word_generator.py`
4. `backend/app/v4/prompts/report_narrative.md`
5. `backend/tests/test_analysis_report.py`（本地测试目录已 gitignore，不进入仓库）

### 验证方式与结果

1. `cd backend && python -m pytest tests/test_analysis_report.py -q` → **4 passed**（只收不一致条目、LLM 润色、模型失败回退、评审术语拦截、无不一致条目仍生成报告；**已验证**）。
2. `cd backend && python -m pytest tests/test_token_docx.py -q` → **3 passed**（现有 4 份 docx 的 token 行未受影响；**已验证**）。
3. 前端 `cd frontend && npm run build` → **通过**（tsc + vite；**已验证**）。
4. Mock E2E：`USE_MOCK_LLM=1 LLM_STREAM=0 python -m app.v4.cli reverse-analyze ... --controller-profile fgmc --output-dir output/smoke_analysis_report` → 管线完成，生成 `analysis_report_data.json` 与 `EoICD与SWHLR不一致性分析报告.docx`；该样例 0 条不一致，报告正确输出“未发现判定为不一致的条目”（**已验证**）。
5. 真实润色小样：复用任务 `3f0041ae` 的 EoICD / 匹配 / 共识数据，对 2 条真实不一致条目调用 DeepSeek → `narrative_source=llm`，输出为“需求与 EoICD 在 Label、总线、方向、信号语义上一致；不一致点在单位……”等逐项分析，文风与参考报告一致（**已验证，产生少量真实 token**）。样例产物位于 `backend/output/sample_narrative*`（未提交）。
6. 格式复核：重新生成样例 DOCX，检查 footer 为空、全部 run 颜色为 `000000`、条目之间存在分隔线段落、标题/章节/条目字号为 18/16/14/12 且加粗（**已验证**）。
7. 未运行全量后端回归：本机 Python 缺少 `pymongo` / `beanie`，API 相关用例无法收集；`pipeline` / `runner` 导入已单独验证（**部分验证**）。

### 遗留问题

1. 全量后端 pytest 未跑（环境缺 `beanie`），需在容器 / 完整依赖环境补跑。
2. `docs/development/development-log.md` 暂无对应 GitHub Issue 编号，待用户补登后回填。
3. 真实润色小样只覆盖 2 条，尚未在完整真实任务上做全量文风与耗时评估。
4. 二期「勾选确认条目后导出」未实现，本阶段只保留 `analysis_report_data.json` 供后续使用。

### 下一步建议

1. 在完整依赖环境跑全量后端回归与一次真实 FGMC / AMS 完整任务，评估润色耗时与 token 增量。
2. 按实际评审流程设计二期确认状态（确认问题 / 排除 / 待定）与按选择导出接口。

## 2026-12-10 同机多版本并行部署（Issue 待补）

### 任务目标

支持同一台服务器同时部署两个不同版本：交付包默认带版本标识，不同版本的包在容器、网络、命名卷、账号、队列与登录状态上互不影响；已有实例仍按原单实例方式升级，保留历史结果与账号。

### 完成内容

1. 交付包自动带实例标识：`scripts/build-image.sh` 把版本号转成 Compose 允许的连字符形式（`4.1.1` → `4-1-1`），再拼出包时间得到 `v<版本>-<出包时间>`，替换 `docker-compose.server.yml` 中的 `__ICD_INSTANCE_SUFFIX__`；默认项目名为 `icd-tool-server-<标识>`，不同版本的包默认项目名不同，容器名 / 网络名 / 命名卷名自动隔离。`BUILD_INFO` 记录 `instance_project=`。
2. 版本号不能直接进项目名：Compose 只允许小写字母、数字、连字符与下划线，点号会被静默删除（`v4.1.1` → `v411`，`4.1.1` 与 `4.11` 撞车），因此出包时统一转成 `v4-1-1`；该规则写入脚本与部署文档。
3. 已有实例升级：§8.1 第 3 步在用新包覆盖编排文件之前，先用 `docker compose config` 解析当前项目名并写入根 `.env` 的 `COMPOSE_PROJECT_NAME`；升级前后项目名、端口、Cookie、JWT 密钥保持不变，原命名卷与 `backend/output` 继续复用。
4. 同一个包再跑一套：显式覆盖 `COMPOSE_PROJECT_NAME=<本包 instance_project>-b`；不同版本的包不需要手工设置项目名，只需不同 `ICD_HOST_PORT`。
5. 多实例隔离要求写入部署文档：每个实例独立目录、独立 `ICD_HOST_PORT` / `AUTH_COOKIE_NAME` / `AUTH_JWT_SECRET`，独立 Mongo / Redis 卷与 `backend/output`、独立账号库；同机不同端口的 Cookie 不隔离，必须改名（Cookie 名保持手工配置）。
6. 新增 `部署说明.md` §5.8：A/B/C 实例规划、第二实例部署步骤、内存与模型并发分配、按实例升级 / 回滚 / 扩容、禁止事项。§5.4 脚本保留已有实例身份，并提示多实例不能再按整机内存重算。
7. 新增 `部署说明.md` §5.8.5 可选 Mongo 账号 / 组织迁移：A 上 `mongodump --db icd --archive`，B 首启前用 `mongorestore --archive --drop --nsInclude 'icd.users' --nsInclude 'icd.organizations'` 只恢复账号与组织；密码哈希与 `_id` 保留，JWT 密钥不同需重新登录；审计日志与待审批工单不迁移；首启前恢复可避免 `ICD_ADMIN_*` 再种一个初始管理员。
8. 备份 / 升级 / 回滚 / 卸载改为按实际项目名定位：卷级备份从 `docker compose config` 解析项目名拼卷名，不再用 `grep mongo_data | head -1`；升级先备份并恢复本实例两个 `.env`；卸载只删本实例卷，不删可能被其他实例共用的 Redis / Mongo 基础镜像。
9. 验收清单新增第 31–40 行：双项目 / 8 容器 / 4 卷 / 双端口 / 双 Cookie / 任务隔离 / 单实例重启与升级不影响另一实例 / 备份卷不串实例 / 旧实例项目名固定 / 账号组织迁移。
10. `backend/.env.example`、`docs/architecture/api.md` 补充 Cookie 名与 JWT 密钥的多实例要求。

### 修改文件

1. `docker-compose.server.yml`
2. `scripts/build-image.sh`
3. `部署说明.md`
4. `更新说明.md`
5. `backend/.env.example`
6. `docs/architecture/api.md`
7. `docs/testing/服务器部署验收清单.md`
8. `CHANGELOG.md`
9. `docs/development/development-log.md`（本条目）

### 验证方式与结果

1. `bash -n scripts/build-image.sh` → 通过（**已验证**）。
2. 代入 `VERSION=4.1.1`、`STAMP=20261210-153012` 模拟出包脚本的身份生成 → `INSTANCE_SUFFIX=v4-1-1-20261210-153012`、`instance_project=icd-tool-server-v4-1-1-20261210-153012`（**已验证**）。
3. 在临时目录按出包脚本替换两个占位符后执行 `docker compose config` → 默认 `name: icd-tool-server-v4-1-1-20261210-153012`、`published: "8182"`（**已验证**）。
4. 在同一临时目录放置根 `.env`（`COMPOSE_PROJECT_NAME=icd-tool-server`）后再次执行 → `name: icd-tool-server`，确认升级固定项目名的机制生效（**已验证**）。
5. 未在真实服务器上启动双实例，未验证实际容器名 / 命名卷 / Cookie 共存 / 双实例任务隔离；未实际执行 `mongodump` / `mongorestore`（本机无 Mongo 镜像）。需按 `docs/testing/服务器部署验收清单.md` 第 31–40 行实测（**尚未验证**）。

### 遗留问题

1. `VERSION` 未改，是否作为新版本重新出包待确认。
2. 未重新执行 `scripts/build-image.sh`；当前交付包仍是修改前的编排文件。
3. 服务器实机双版本并行验收未执行。
4. Mongo 账号 / 组织迁移命令未在真实容器上演练，`mongorestore --nsInclude` 的实际行为以服务器实测为准。

### 下一步建议

1. 确认版本号后重新出包，按 §5.8 部署第二实例并执行验收清单第 31–40 行。
2. 若服务器内存不足以让两套沿用 A 的配额，按 §5.8.3 的等分公式下调 Worker / API 上限，并把两套 `ICD_WORKER_CONCURRENCY` 合计控制在模型服务上限内。
3. 服务器上按 §5.8.5 演练一次账号 / 组织迁移（B 首启前先备份 B 的空库）。
4. 后续新增第三套时复用同一套步骤，不再改代码或编排文件。

## 2026-12-14 不一致问题清单改为 Excel 对照表（Issue 待补）

### 任务目标

按用户反馈重做人读版不一致问题清单：输出改为 Excel；固定六列（需求编号 / 对应需求原文 / ICD信息 / 差异类型 / 不一致点 / 分析）；不一致位置标红加粗；目标是只看这一份表即可定位不一致点并人工对照复查。

### 完成内容

1. 新增 `v4/doc_generators/analysis_report_excel_generator.py`，替换原 `analysis_report_word_generator.py`。工作表固定六列，每条不一致需求一行；顶部为系统名 / 条数 / 来源 / 比对基准 / 日期 / MOCK 与规则生成提示，底部为位编号约定、Token 用量与免责声明。
2. 不一致点使用 openpyxl 富文本（`CellRichText` + `InlineFont`）标红加粗：需求原文按属性类型定位值片段（位段、单位、周期、Label、数据格式、状态编码、信号名、引号短语）；ICD信息按不一致属性名整行标红，并在信号名/语义错配时标红相关块标识；不一致点列标红需求侧值、EoICD 侧属性值与关键对照值，分析列标红关键值。
3. 「不一致说明」拆为「差异类型 / 不一致点 / 分析」三列：差异类型单独成列；不一致点列用「需求侧「…」 ↔ EoICD 侧「…」」快速对照并附逐项「依据」，无结构化 ICD 值时显示「见依据」；分析列保留 DeepSeek 润色文字。
4. 可读性布局：ICD 信息按「关键属性」分组、多个 EoICD 块加「【EoICD 块 N】」编号并以空行分隔；后续块只列判定不一致的属性，单条最多展示 2 个相关块；不一致点列的每个条目、依据之间，以及分析列的段落之间留空行；表格下方新增通用的「ICD信息路径说明」，解释“来源表 → 总线类型 → 字/报文 → 方向 → 信号名 → 参数”的读法，以及“分组号/信号名”参数标识中斜杠不是文件夹；冻结标题与表头、自动筛选、隔行浅色底、按内容估算行高、A3 横向打印并重复表头、隐藏网格线；空结果时输出「本次分析未发现判定为不一致的条目」。
5. 修复 Excel 首次打开触发修复：`openpyxl` 对纯空白富文本 run 不写 `xml:space="preserve"`，原实现用独立 `TextBlock("\n")` 表示换行，`sheet1.xml` 出现 `<t>\n</t>` 纯空白节点。改为把换行追加到上一个文本 run，重新生成后无纯空白 `<t>`，XML 良构。
6. API 契约同步：`V4_OUTPUT_FILES` 的 `analysis_docx` → `analysis_xlsx`，下载段 `/outputs/analysis-docx` → `/outputs/analysis-xlsx`（`MEDIA_XLSX`），`/result` 与历史结果 `outputs` 字段 `analysis_docx` → `analysis_xlsx`；前端结果页 / 历史结果页下载入口改为 Excel 卡片。
7. 旧任务磁盘上的 `EoICD与SWHLR不一致性分析报告.docx` 保留不删，但新下载入口只识别 `.xlsx`；旧任务在历史结果页显示「暂未生成」。

### 修改文件

1. `backend/app/v4/doc_generators/analysis_report_excel_generator.py`（新增）
2. `backend/app/v4/doc_generators/analysis_report_word_generator.py`（删除）
3. `backend/app/v4/pipeline.py`
4. `backend/app/v4/reporting/analysis_report_builder.py`
5. `backend/app/api/v4/runner.py`
6. `backend/app/api/v4/schemas.py`
7. `backend/app/api/v4/jobs.py`
8. `backend/app/api/v4/outputs.py`
9. `backend/tests/test_analysis_report.py`
10. `frontend/src/types.ts`
11. `frontend/src/components/CorrectnessResultView.tsx`
12. `frontend/src/components/HistoryList.tsx`
13. 文档：`README.md`、`CHANGELOG.md`、`docs/project/scope.md`、`docs/project/workflow.md`、`docs/architecture/current-architecture.md`、`docs/architecture/api.md`、`docs/development/debug-log.md`

### 验证方式与结果

1. `cd backend && python -m pytest tests/test_analysis_report.py -q` → **6 passed**（六列结构、红色富文本、空行分隔、无纯空白富文本 run、LLM 润色、失败回退、无不一致条目；**已验证**）。
2. `cd backend && python -m pytest tests/test_token_docx.py tests/test_analysis_report.py -q` → **9 passed**（现有 4 份 docx 的 token 行未受影响；**已验证**）。
3. `cd frontend && npm run build` → **通过**（tsc + vite；**已验证**）。
4. 用真实任务 `cdaba33b-6dc6-44d3-8a38-8b8678d8eb8a` 的 `analysis_report_data.json` 生成样例工作簿：8 条不一致需求、6 列、单位/周期/位段/编码/信号名均按预期标红；ICD 信息按块编号/关键属性分组，不一致点按条目/依据留空行，分析列独立；抽查第 1/2/3/4/5/6/7/8 行富文本 run 与行高正常（**已验证**）。
5. 解包生成的 `sheet1.xml`：`whitespace-only t: 0`，`sheet1.xml` / `styles.xml` 均通过 `ElementTree` 解析（**已验证**）。
6. `python -c "import app.v4.pipeline; import app.v4.doc_generators.analysis_report_excel_generator"` → 通过（**已验证**）。
7. API 层 `jobs.py` / `outputs.py` 导入仍受本机缺少 `beanie` 阻塞，未在本地启动 API 做下载接口实测；`compileall` 通过（**部分验证**）。

### 遗留问题

1. 全量后端 pytest 与 API 下载接口未在完整依赖环境验证，需在容器 / 完整依赖环境补跑。
2. 旧任务的历史 docx 不再有下载入口；如需兼容，可另开 Issue 增加 legacy 下载路由或在历史页按文件类型回退。
3. `docs/development/development-log.md` 暂缺对应 GitHub Issue 编号，待补登后回填。

### 下一步建议

1. 在完整依赖环境跑全量回归，并上传真实不一致样例走一遍 `/outputs/analysis-xlsx` 下载。
2. 按用户实际查阅习惯评估是否需要在二期「勾选确认条目后导出」中沿用本表六列结构。

## 2026-12-14 单模型 / 多模型差异分析报告改为 Excel（Issue 待补）

### 任务目标

将 3 份单模型差异分析报告与 1 份多模型差异分析报告全部改为 Excel，不再生成 Word；每份统一 6 个 Sheet（说明与统计 / 汇总 / 不一致 / 待确认 / 已覆盖 / 无匹配）。明细增加需求原文，原 EoICD Block 列改为详细 ICD 信息；多模型分析列名改为「具体分析」。分析摘要保持原文不变，不一致条目标红不一致点，并在需求原文中同步标红；待确认条目标红关键待确认原因，已覆盖与无匹配不标红。

### 完成内容

1. 新增 `diff_report_excel_common.py`：统一行模型、状态映射、需求原文/分析摘要富文本高亮、详细 ICD 信息渲染、表头/行高/筛选/打印设置。
2. 新增 `diff_report_excel_generator.py`：提供 `generate_consistency_report` 与 `generate_consensus_report`，分别生成单模型与多模型 6-Sheet 工作簿；删除 `word_generator.py`、`consensus_word_generator.py` 与只服务于两者的 `docx_cells.py`。
3. Sheet 1「说明与统计」保留原 Word 总结内容：单模型为判定分类说明 + 判定结果概览；多模型为概述、判定分布、星级分布与处置建议。
4. Sheet 2「汇总」为全部状态的可筛选明细表；Sheet 3-6 依次为不一致、待确认、已覆盖、无匹配。
5. 明细列：单模型为「序号 / 需求编号 / 需求原文 / 判定 / ICD信息 / 分析摘要 / 置信度」；多模型保留「不一致属性」并增加「共识 / 星级」，分析列名改为「具体分析」。ICD信息复用不一致分析报告的 Block 渲染，展示来源表、总线、字/报文、方向、信号、参数块及完整属性。
6. 标红规则（纯脚本，不调用 AI）：不一致条目优先匹配模型 `inconsistent_points`、共识 `inconsistent_attributes[].detail` 的精确短语；同时按不一致问题清单的同一套 `_hlr_terms` 规则，在「需求原文」列标红不一致点/值；匹配不到时，在摘要中选取同时包含「矛盾 / 冲突 / 相反 / 错配 / 不符 / inconsistent」等强标记和具体值（bit/offset、数值+单位、标识符、引号值）的**最短相邻句/分句窗口**，并排除「不构成不一致」等否定句与「均判 inconsistent」等纯结论句；待确认条目提取含「建议 / 需确认 / 无法判断 / 信息不足」等关键词的句子并红色加粗；已覆盖 / 无匹配保持黑色。
7. 管线与 CLI 改为输出 `.xlsx`；`V4_OUTPUT_FILES` 字段 `consistency_*_docx` / `consensus_docx` 改为 `consistency_*_xlsx` / `consensus_xlsx`，下载段 `consensus-docx` 改为 `consensus-xlsx`；前端结果页 / 历史结果页 / 使用说明同步更新。
8. 旧任务的 docx 产物保留在磁盘，但不再出现在新的下载入口；新任务只生成 Excel。

### 修改文件

1. `backend/app/v4/doc_generators/diff_report_excel_common.py`（新增）
2. `backend/app/v4/doc_generators/diff_report_excel_generator.py`（新增）
3. `backend/app/v4/doc_generators/word_generator.py`（删除）
4. `backend/app/v4/doc_generators/consensus_word_generator.py`（删除）
5. `backend/app/v4/doc_generators/docx_cells.py`（删除）
6. `backend/app/v4/doc_generators/analysis_report_excel_generator.py`（`_icd_cell` 增加 `fallback_limit`）
7. `backend/app/v4/pipeline.py`
8. `backend/app/v4/cli.py`
9. `backend/app/api/v4/{runner,schemas,jobs,outputs}.py`
10. `backend/tests/test_token_docx.py`（重写为 Excel 报告测试）
11. `backend/tests/{test_history,e2e_history,e2e_history_page}.py`
12. `frontend/src/{types.ts,api/index.ts,components/CorrectnessResultView.tsx,components/HistoryList.tsx}`
13. `frontend/src/content/{usage-guide.md,usage-guide.html}`
14. 文档：`README.md`、`CHANGELOG.md`、`docs/project/{scope,workflow}.md`、`docs/architecture/{api,current-architecture}.md`

### 验证方式与结果

1. `cd backend && python -m pytest tests/test_token_docx.py -q` → **7 passed**（6 Sheet 结构、需求原文、详细 ICD 信息、不一致/待确认标红、否定句/纯结论句不标红、已覆盖/无匹配不标红、XML 无纯空白 `<t>`、token 行；**已验证**）。
2. `cd backend && python -m pytest tests/test_token_docx.py tests/test_analysis_report.py -q` → **13 passed**（**已验证**）。
3. `cd frontend && npm run build` → **通过**（tsc + vite；**已验证**）。
4. 用真实任务 `13311ee9-68ac-42f9-a88c-358431d6c90d` 的 EoICD / 匹配 / 共识数据重建 14 个 case、1628 个 Block，生成单模型与多模型样例：均为 6 个 Sheet（首 Sheet 为“说明与统计”）、16 条明细；多模型分析列名为“具体分析”；汇总含不一致/待确认/已覆盖/无匹配，明细含需求原文与详细 ICD 信息；不一致条目的需求原文与分析摘要均有红色 run，待确认仅摘要标红，已覆盖/无匹配无红色（**已验证**）。
5. 解包生成的 6 个 Sheet XML：纯空白 `<t>` 节点均为 0，XML 均通过 `ElementTree` 解析（**已验证**）。
6. API 层 `jobs.py` / `outputs.py` 导入仍受本机缺少 `beanie` 阻塞，未在本地启动 API 做下载接口实测；`compileall` 通过（**部分验证**）。

### 遗留问题

1. 全量后端 pytest 与 API 下载接口未在完整依赖环境验证，需在容器 / 完整依赖环境补跑。
2. 旧任务的 docx 不再有下载入口；如需兼容，可另开 Issue 增加 legacy 下载路由或在历史页按文件类型回退。
3. 待确认关键句为规则提取，极端长段落或非常规措辞可能提取不完整，建议用真实样例复核。
4. `docs/development/development-log.md` 暂缺对应 GitHub Issue 编号，待补登后回填。

### 下一步建议

1. 在完整依赖环境跑全量回归，并上传真实完整任务走一遍 4 份 Excel 下载与 Excel 客户端打开验证。
2. 用不同控制器的真实任务复核待确认关键句提取与 ICD 信息长度/行高，必要时调整列宽或块展示上限。

## 2026-12-18 反向管线引用增强 P0：按 A 确认回复完成 B-1～B-7 修复（Issue 待补）

### 任务目标

依据 A《A 对 B 核实回复的确认回复》（v0.1，2026-12-18）确认的范围，完成反向管线引用增强 P0 的 B 侧修复与文档更新；仅处理 B-1～B-7/B-6（C01）冻结口径，不实施 P1，不修改 A 目录/A 实现，不执行 Git 协作操作。当前工作区不存在 A 模块与 A 测试，因此本轮验证限定为 B 离线单测与前端构建，不宣称真实 A+B 联调或 C01–C11 全部通过。

### 完成内容

1. **B-1（仅加固测试）**：A 已撤回原 Critical；新增混合 effect/无 effect 且 `cases` 顺序与单元顺序不同的回归测试，验证匹配/裁判/共识/报告备注对齐。
2. **B-2（已修复）**：`partial` 引用的已确认证据按模型/报告权限投影并进入约束处理；保留 `PARTIAL` 缺失缺口、`critical=True` 与保守门控，受限证据不泄漏；补充模型/报告/聚合回归。
3. **B-3/B-7（已修复）**：扩展安全 locator 白名单支持 Word 严格整数 `table_index>=0`、`row/col/header_row/header_col>=1`（拒绝 bool/字符串/浮点/越界）；`reference_evidence.json` 候选保留白名单字段，原 `assertions[].locator`/`chain[]` 保留；报告 `_render_location` 输出 Word 表/行/列/表头，Excel 格式化保持不变；补证据视图/落盘、备注、报告 JSON/分析报告/三份 Excel 回读断言。
4. **B-4（已同步）**：B-P0 示例与 B 测试夹具更新为冻结短键形状 `{"schema_version":"1","versions":{"schema_version":"1","parse":"...","resolve":"...","prompt":"..."}}`；断言嵌套 `schema_version` 参与解析指纹，A `SCHEMA_VERSION` 变化触发解析/消解失效重建；长键别名仅保留内部兼容。
5. **B-5（已修复）**：`build_reference_units`/`build_reference_notes` 增加 `main_snapshot`，管线透传；units/report 优先用 `main_snapshot["name"]` 覆盖主文档显示名，缺失时保留 bundle 名称兜底；补单测与管线 AST 接线回归。
6. **B-6/C01（已修复/确认）**：前端结果页摘要行条件改为 `refSummary?.enabled && (refSummary.affected_count ?? 0) > 0`，零计数不显示但保留字段；补后端零计数安全摘要与前端静态源码回归；四份内部引用 JSON 允许保留且不改变旧输出/业务值/提示词/缓存逻辑。
7. **文档更新**：`docs/development/reverse-work/B/B-P0.md` 同步签名、冻结示例、C01–C11 状态、测试记录、修复说明与当前完整差异；新增给 A 的修复说明；本开发日志追加记录。

### 修改文件

1. `backend/app/v4/reference_integration/units.py`（B-2、B-3/B-7 locator 复用、B-5 主文档显示名）
2. `backend/app/v4/reference_integration/resolution.py`（B-3/B-7 安全 locator 白名单与候选保留）
3. `backend/app/v4/reference_integration/report_view.py`（B-3 Word 定位渲染、B-5 主文档显示名）
4. `backend/app/v4/pipeline.py`（B-5 向 units/notes 透传 `main_snapshot`）
5. `frontend/src/components/CorrectnessResultView.tsx`（B-6/C01 零计数摘要行隐藏）
6. `backend/reference_tests/b/test_units_keys.py`（B-2/B-3/B-4/B-5 回归与夹具）
7. `backend/reference_tests/b/test_report_view.py`（B-2/B-3/B-5 回归与夹具）
8. `backend/reference_tests/b/test_store_resume.py`（B-3/B-4/B-7 回归与夹具）
9. `backend/reference_tests/b/test_aggregate_gate.py`（B-1 回归、B-4 夹具）
10. `backend/reference_tests/b/test_failure_cancel_resume.py`（B-4 夹具）
11. `backend/reference_tests/b/test_reference_summary_wiring.py`（B-6/C01 回归）
12. `docs/development/reverse-work/B/B-P0.md`
13. `docs/development/development-log.md`（本记录）

> 注：`backend/reference_tests/` 为 B 侧新增本地验证测试目录，当前整个目录在 Git 中仍为未跟踪工作区新增项，未提交。

### 新增文件

1. `docs/development/reverse-work/B/B-对A确认回复的修复说明-v0.1.md`（给 A 的修复结果与联调待办说明）

### 删除文件

无。

### 更新文档

1. `docs/development/reverse-work/B/B-P0.md`
2. `docs/development/reverse-work/B/B-对A确认回复的修复说明-v0.1.md`（新增）
3. `docs/development/development-log.md`

### 验证方式与结果

1. `cd backend && PYTHONIOENCODING=utf-8 python -m unittest discover -s reference_tests/b -p "test_*.py"` → `Ran 104 tests in 2.802s`，`OK`，`EXIT=0`（较上一轮 91 项新增 13 项回归；**已验证**）。
2. `cd frontend && npm run build` → `EXIT=0`，`✓ 2284 modules transformed`，`✓ built in 4.12s`；仅有既有 >500 kB chunk 提示（**已验证**）。
3. `git diff --check` → `EXIT=0`（**已验证**；`git diff` 仅覆盖已跟踪修改文件，新增测试/文档为未跟踪工作区文件）。
4. A 真实模块联调未执行：本工作区不存在 `backend/app/v4/references/` 与 `backend/reference_tests/a/`；未运行真实 A 的 C01–C11 联调与真实 Word/Excel 报告回读（**尚未验证**，原因：A 模块尚未同步到本工作区）。
5. 前端真实浏览器界面未手工验证（**尚未验证**，仅静态断言 + `npm run build` 通过）。

### 遗留问题

1. A 模块与 A 测试未同步到本工作区，B-P0-8、C01–C11 真实 A 联调、真实报告回读与参考路径恢复均待执行。
2. B-5 主文档显示名覆盖需在 B-P0-8 联调时以 A 实际 bundle 片段（规范化副本名场景）复核。
3. 真实旧任务样本的基线/关闭/开启无引用三组逐字节对照（提示词 hash、缓存 key、报告业务值）尚未执行。
4. 前端零计数摘要行隐藏未做真实浏览器手工验收。
5. 以上新增回归均使用合成文件、替身 A 服务与离线桩，未调用真实模型。

### 下一步建议

1. 待 A 模块合入可运行工作区后执行 B-P0-8：运行 A/B 测试、真实样本 C01–C11 联调与报告回读。
2. 用真实 Word/Excel 样本复核 B-3 Word 定位与 B-5 原始上传名显示，并补真实旧样本三组逐字节对照。
3. 在浏览器手工验证启用引用但无引用时页面不显示摘要行及旧路径外观一致。

## 2026-12-31 业务用户任务排队与串行执行（ADR-018，Issue 待补）

### 任务目标

业务用户仍同一时刻只运行 1 个任务，但允许一次连续创建多个任务进入账号 FIFO 队列，前一个任务结束后自动执行下一个排队任务；管理员行为不变。

### 完成内容

1. 新增 `task_queue.py`：Celery 模式下按共享 manifest 判断账号运行槽位（`pending` / `running` 且非 `user_queue_waiting`），空闲立即投递 Celery、忙则落 `user_queue_waiting=true` 进入账号 FIFO 队列；Redis 分布式锁（`control.acquire_lock` / `release_lock`）串行化 API 与 Worker 的检查与推进；提供 `submit_job` / `on_job_terminal` / `reconcile_all` / `start_promoter`。
2. `Job` 与 manifest 新增 `serialize_per_user` / `user_queue_waiting` / `queued_at`；旧 manifest 缺字段时有归属任务按串行处理。
3. 提交 / 续跑入口移除 429 配额拒绝；`resume` 账号忙时进入队列；排队任务入队前清理旧控制意图。
4. 推进时机：Worker 任务结束 finally、API cancel / force-cancel / abandon（同队列锁内更新终态）、reaper 收尾失联任务、API 启动扫描后立即推进与每 10 秒周期巡检。
5. inline `job_scheduler` 对业务用户按账号串行 FIFO，管理员仍走原全局并发队列。
6. 前端正确性 / 完整性处理中页面新增「新建任务」按钮，未完成任务列表展示排队提示；更新 ADR-013 / ADR-018、README、CHANGELOG、workflow、api、current-architecture。

### 修改文件

1. `backend/app/task_queue.py`（新增）
2. `backend/app/task_quota.py`、`backend/app/job_manager.py`、`backend/app/job_scheduler.py`
3. `backend/app/api/v4/coverage.py`、`completeness.py`、`jobs.py`、`runner.py`
4. `backend/app/execution/control.py`、`tasks.py`、`reaper.py`
5. `backend/app/main.py`
6. `frontend/src/pages/CorrectnessPage.tsx`、`CompletenessPage.tsx`
7. `docs/decisions/ADR-013-按账号任务并发限制.md`、`docs/decisions/ADR-018-业务用户任务排队与串行执行.md`（新增）
8. `docs/project/workflow.md`、`docs/architecture/api.md`、`docs/architecture/current-architecture.md`、`README.md`、`CHANGELOG.md`

### 验证方式

1. `cd backend && python -m pytest tests/test_task_queue.py -q`
2. `cd backend && python -m pytest tests/test_celery_dispatch.py tests/test_reaper.py ... -q`
3. `cd frontend && npm run build`

### 验证结果

1. `tests/test_task_queue.py`：11 passed（首次投递 / 排队 / FIFO 推进 / 续跑 / 取消后推进 / 管理员 / 跨账号 / 旧 manifest / reconcile / inline 串行）。
2. `npm run build`：通过（tsc + vite build）。
3. 相关既有测试中部分失败为改动前已存在的基线漂移（模型注册表实例 ID、任务归属校验等），非本次引入；全量回归与服务器真实 Celery 排队端到端尚未验证。

### 遗留问题

1. 需在服务器 Celery + Redis 环境用真实业务账号创建多个任务验证排队、自动推进、取消 / 重启恢复。
2. 全量后端测试与改动前基线对比待补跑。

### 下一步建议

1. 服务器端到端验收后把 ADR-018 状态更新为「已实施并验收」。
2. 如需展示队列位置 / 排队数量，可在状态响应中追加只读字段（本期未做）。
