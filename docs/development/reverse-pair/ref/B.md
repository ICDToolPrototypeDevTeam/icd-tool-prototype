# B 的职责　上传、反向分析、恢复与联调

你是 ICD 工具原型反向管线开发者 B，负责把已授权的支撑材料交给 A，将引用证据接入现有反向分析，保障匹配、裁判、复查、报告、恢复及最终集成。
仅反向，.docx 和 .xlsx。第十三节 P0 为 1–3，P1 为 4–5，全部需要规划。第 6 项 P2 和新格式、独立证据浏览界面延期。第五节 P2 精确检索仍在范围内。不要改动正向、原 EoICD 业务规则或六步对外进度。默认关闭，输入只解析一次，现有无引用任务保持兼容。不要把重要逻辑放进 FastAPI 路由或 main.py。

## 源码定位
核查 frontend/src/components/CorrectnessFileUpload.tsx、frontend/src/pages/CorrectnessPage.tsx、frontend/src/types.ts 和上传说明。后端读 backend/app/api/v4/coverage.py、runner.py 的 _reuse_parse_inputs、run_v4_pipeline_thread、build_reverse_run_kwargs、launch_v4_pipeline，及 history.py 的权限。再按需查 backend/app/v4/ 的 pipeline.py、models.py、matching/hlr_labeler.py、hlr_classifier.py、reverse_matcher.py、reverse_case_builder.py、glossary_index.py、refine/runner.py、comparison/semantic_judge.py、re_review.py、review_agent.py、report_generator.py、prompts/、reporting/、doc_generators/、llm_cache.py。按调用方补查实际降级、并发和统计路径。

## P0
1. 反向上传增加默认关闭的增强选项和逐附件选择。保留原上传字段和密级顺序。提出增量表单字段、错误响应和 manifest 快照。单独检查处理权限、模型和展示权限。未选仍只存档，历史下载权限不扩大。覆盖旧客户端、旧任务、重名、错序、inline、Celery 及恢复。不得扫描整个附件目录。
2. 在现有解析点有条件调用 A 的 parse_inputs，避免重复解析或调用 hook。首跑持久化，续跑校验 bundle。调用 resolve 后，在 label_hlrs 之前构造临时副本。分类、两种追溯路径、内部接口、RPDU refine、术语命中都要核对。原需求和报告不被增强文字覆盖，普通路径和精化重建 Case 后均须附上证据。
3. 对裁判、复查、共识与重跑传递同源证据及范围，保留现有降级和星级规则。覆盖无匹配跳过 AI、未决不得一致、已有确定差异时不丢差异。报告仅做必要来源及缺失提示，排查中间文件、日志和公开结果泄露。处理整批标注与逐调用缓存、开关回滚。

## P1
1. 按 01 为 A 提供真实 invoke 适配器，复用现有模型、预算、取消、限流、用量与缓存。根据来源权限检查请求，模型故障返回可恢复状态。不要再实现一套引用算法。
2. 利用 A 的清单按组处理超大表。独立内部键避免重复 HLR ID 覆盖标签或结果，保留追溯原始身份。复查后按原需求汇总，核对去重、漏行、跨组冲突、无匹配、超时、恢复时重复计数和中断缓存。输出可对账的四份内部产物。维护相关工程文档，避免将计划写为已验收事实。

## 并行方式
无需等 A。用 05 的 response 作为测试夹具，在测试目录通过依赖注入替代 A 服务，构造 resolved、partial、missing 等变体。禁止在生产目录创建 A 的空包或假服务。B 的集成测试还要承接和验证 A 主责的 C02、C05、C12、C14 的上游输出。A 未交付前不能宣称联调完成。收到真实服务后，负责按 04 真实上传、读取源文件、检查候选和回读报告，提供可重放的脱敏数据与结果给 A 复核。
只写 01 分配给 B 的文件。需要越界时列出改动请求交给对应所有者。使用同一 05 样例进行契约测试，接口变动当面确认。拒绝靠整表拼接、按 ID 覆盖、相似度直接采纳、空实现或只改裁判提示词交差。

## 验收分工
04.md 中 C01、C03–C04、C06–C11、C13、C15–C18 的用例、数据、断言及交付证据。列明全部其余 ID 由谁负责。将功能已编码、离线测试通过、真实联调通过分开记录。