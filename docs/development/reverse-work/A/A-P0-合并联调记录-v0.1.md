# A-P0 A/B 合并联调记录（v0.1）

- **记录日期**：2026-12-18
- **合并结果**：`x-x` 分支合并 `origin/Test/reverse-pair-Role-B-side-P0`（`e967372`）到 A 侧 `827fe69`，生成合并提交 `3e1407b`；合并基 `747bced`；无冲突、无手工解决差异。
- **合并后状态**：A 侧 `backend/app/v4/references/**`、A 修改的 parser/profile 与 B 侧 `backend/app/v4/reference_integration/**`、pipeline/runner/API/frontend 改动同时存在。

## 1. 本轮新增验证产物

1. `backend/reference_tests/integration/test_p0_real_ab.py`：真实 A + 真实 B 联调用例（5 项，非桩服务）：
   - C04 Excel 附件阶段契约、四份内部产物、指纹复用；
   - C03 Word 同文档表格定位、Word locator 字段/类型、B-5 原始上传主文档显示名覆盖；
   - C01 启用但无引用；
   - partial 已确认证据保留 + 报告权限脱敏（B-2）；
   - 真实完整反向管线（Mock LLM、匹配/裁判/共识/报告、引用合并与报告回读）。
2. `test-input/reverse-reference-samples/`：界面手工测试样例（5 组）与 `README.md` 操作说明/预期结果（后续按用户反馈已替换为真实 FGMC ICD 样例 `test-input/FGMC真实ICD引用测试样例/`，详见本目录 `A-真实ICD样例与默认引用简化-v0.1.md`）。
3. 本记录文件。

> 注：`.gitignore` 当前忽略 `backend/reference_tests/` 与 `test-input/`，以上新增验证文件默认不进入 `git status`；如需入库请由用户决定 `git add -f`。

## 2. 验证命令与结果

| 验证项 | 命令 | 结果 |
|---|---|---|
| A 侧单测 | `cd backend && python -m unittest discover -s reference_tests/a -p "test_*.py" -q` | `Ran 67 tests in 10.171s`，**OK** |
| B 侧单测 | `cd backend && python -m unittest discover -s reference_tests/b -p "test_*.py" -q` | `Ran 104 tests in 7.241s`，**OK**（本机补齐 `beanie`/`motor`/`fastapi-users`/`celery`/`redis`/`psutil` 后） |
| A+B 真实联调用例 | `cd backend && python -m unittest reference_tests.integration.test_p0_real_ab -v` | `Ran 5 tests in 1.825s`，**OK** |
| 全部 reference_tests | `cd backend && python -m unittest discover -s reference_tests -p "test_*.py" -q` | `Ran 176 tests in 16.548s`，**OK** |
| 前端构建 | `cd frontend && npm run build` | **EXIT 0**，`✓ 2284 modules transformed`，`✓ built in 11.13s`（仅既有 chunk 提示） |
| 编译/空白检查 | `python -m compileall -q app/v4/reference_integration app/v4/references app/api/v4`、`git diff --check` | 均 **EXIT 0** |
| 完整 Mock 管线（真实 A + B） | 见第 3 节 | `JobStatus.COMPLETED`，6 份 Excel 报告生成，引用提示进入 `reverse_report.json` 与单/多模型 Excel 报告 |
| 既有后端测试回归（排除 10 个既有收集错误文件） | `python -m pytest tests -q --ignore=...` | `511 passed, 68 failed, 14 skipped`；失败集中在历史/任务 API 直调路由（`Depends` 默认参数）、既有 `app.v4.reverse` 缺失等与本轮引用改动无关的用例，未修改这些测试（详见第 4 节） |

## 3. 真实 A+B 联调实测结论

### 3.1 引用阶段（真实 `parse_inputs`/`resolve` → B `run_reference_stage`）

- **C04 Excel 附件**：`schema_version=1`；`bundle.versions = {schema_version:"1", parse:"1", resolve:"1", prompt:"1"}`；`HLR-017` 为 `resolved`，`Period=100 ms`，locator 为 `{doc_id:"att-0", sheet:"状态发送", range:"C18", header:"C17"}`，`expected_row_keys=["att-0/状态发送/18"]`；四份 `reference_*.json` 落盘；再次调用 `reused_parse=True, reused_resolution=True`；B 报告提示定位和值正确。
- **C03 Word 同文档表格**：两条证据、Word locator 含 `doc_id/block_id/table_index/row/col/header_row/header_col`，数值字段均为 `int`；报告渲染为 `表2/第2行第4列/表头第1行第4列/块 main:T2`；主文档经规范化副本解析时，B 按 `main_snapshot.name` 显示原始上传名（B-5 实测通过）。
- **C01 开启但无引用**：`status=none`、`refs=[]`、`evidence=[]`；统计摘要 `affected_count=0, resolved_count=0, gap_count=0, all_verified=true`；无报告 note；仍保留内部四份产物。
- **B-2 partial**：`partial` 且已确认的 `Period=100 ms` 保留在模型/报告上下文，缺口 `PARTIAL_MISSING_ATTRIBUTES` 保留，`critical_unresolved=true`。
- **B-3/B-7**：Word locator 字段、整数类型、证据视图/报告回读由真实联调用例与合成文档确认。
- **权限脱敏**：`report_allowed=false` 时 `REPORT_DISALLOWED`，报告不出现 `Period=100`/`DEV_STATUS`/来源定位；`model_allowed=false` 时追加 `MODEL_DISALLOWED`；模型视图在 `report_allowed=false` 时仍可保留约束（符合权限预期）。
- **状态矩阵样例**：真实 A+B 引用阶段返回 `resolved / partial / missing / conflict / none / unsupported / ambiguous` 七种状态，`affected=6, resolved=1, gap=5, critical=5`。

### 3.2 完整反向 Mock 管线（真实 A + B）

1. C04 风格单条需求 + C04 DD + 真实 AMS EoICD（137,758 条/1,628 blocks）：
   - `JobStatus.COMPLETED`；6 份 Excel 报告生成；`reference_summary` `enabled=true, affected_count=1, gap_reason_counts={"UNMATCHED_UNIT":1}`；
   - `reverse_report.json` 和单/多模型报告均含 `【引用核对提示】` 与 `Period=100 ms`、`设备数据字典_V2.1.xlsx/状态发送!B2（表头 B1）`。
2. 构造可匹配 EoICD 信号 + 标签匹配路径（Mock LLM 裁判）：
   - `matched_count=1, judged_count=1`，引用合并后 `reference_summary` gap 为 `UNIT_NEEDS_REVIEW`；报告仍含引用提示与 `Period=100 ms`；`reverse_matches.json` 保留 `HLR-CB01`/`已匹配`。
   - 说明：真实模型路径未调用；Mock 下需求通常无匹配，对应引用提示仍进入报告。

## 4. 既有后端测试失败说明（非本轮引用改动）

命令：`cd backend && python -m pytest tests -q` 先因 10 个文件收集错误中断（`app.v4.reverse.pipeline`、`app.v4.shared.parsing.hlr_parser_config` 等旧模块路径缺失）。排除这 10 个文件后：`511 passed, 68 failed, 14 skipped`。失败文件：
- `tests/test_history.py`（17）：路由直接调用时 `user` 为 `Depends(...)` 默认对象（无 `id`）/下载接口 404；
- `tests/test_job_api_ext.py`（15）、`test_hlr_custom_schema_api.py`（13）、`test_api_completeness_controller.py`（9）、`test_job_orphan.py`（5）、`test_api_mock_env_default.py`（5）：同类路由直调/FastAPI 环境差异；
- `tests/test_job_cancel.py::test_no_bare_or_baseexception_handler_in_app_package`：扫描到既有 `job_scheduler.py:155 except BaseException`；
- `tests/test_runner_cancel.py::test_relaunch_clears_cancel_flag`：`relaunch_from_manifest` 后状态仍为 canceled；
- `tests/test_parse_artifact_reuse.py::test_pipeline_skips_parsing_when_given_json`、`tests/test_hlr_word_parser_adaptivity.py::test_t12_requirement_before_catalog_all_tables`：既有断言差异。

以上失败文件所在模块中，除 B 对 pipeline/runner 的引用接线外未见本轮合并修改相关根因；未做额外修复，避免扩大变更范围。全量回归是否需在完整依赖/基线环境复核，留给后续 Issue 处理。

## 5. 尚未验证 / 遗留

1. **真实浏览器手工界面操作**：未启动服务用真实点击验证；已提供 `test-input/FGMC真实ICD引用测试样例/README.md`，待用户按步骤界面操作（含真实 FGMC ICD 引用、报告下载与格式拒绝）。
2. **真实模型**：未调用真实 DeepSeek/MiniMax/Qwen；完整 Mock 管线已验证，真实模型下的 label/匹配/裁判行为不在此次承诺。
3. **Celery/Redis 异步执行、Docker 部署、真实 HSCU/真实业务附件**：未联调。
4. **B-P0-8 范围**：当前已验证真实 A+B 阶段、Mock 管线、报告回读；上述真实环境项待补。

## 6. P0 完成判断

按 P0 任务范围（A 解析/引用消解 + B 接入/权限/持久化/报告/前端摘要），代码已合并且 A/B 全部单测及真实 A+B 自动化联调（176 项引用测试 + 5 项真实联调）通过，Mock 全流程完成；P0 可判定为**已实现并完成离线/模拟环境验收**。真实浏览器手工验收和真实模型/部署环境仍需按第 5 节补验，未将未执行项写成已通过。
