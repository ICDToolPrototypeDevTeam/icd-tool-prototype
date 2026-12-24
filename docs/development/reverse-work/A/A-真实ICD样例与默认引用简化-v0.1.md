# A-真实 ICD 样例与默认引用简化（v0.1）

- **日期**：2026-12-18
- **依据**：用户反馈（旧样例无法体现引用效果；上传页引用开关/逐文件勾选过复杂，要求默认全部引用、PDF 等格式直接拒绝）。

## 1. 前端上传页简化

修改文件：`frontend/src/pages/CorrectnessPage.tsx`、`frontend/src/components/CorrectnessFileUpload.tsx`、`frontend/src/types.ts`、`frontend/src/content/usage-guide.md`、`frontend/src/content/usage-guide.html`

- 移除“启用引用解析增强（实验）”总开关，正确性分析上传默认提交 `reference_options={"enabled":true}`。
- 移除附件“参与引用分析 / 允许发送模型 / 允许在报告中展示”逐文件勾选；上传的 `.docx` / `.xlsx` 支撑材料默认全部提交 `selected=true, model_allowed=true, report_allowed=true`。
- 支撑材料文件选择器仅接受 `.docx,.xlsx`；前端对混入的非 Word/Excel 文件直接提示拒绝，不再加入待上传列表。
- 因引用解析默认开启，解析规则中必须显式选择系统类型（后端要求 `controller_profile`）；未选择时提示“请先在解析规则中选择系统类型”。
- 已同步更新使用说明中的附件与引用解析章节；移除 `AttachmentPermissions` 及 `FileItem.attachmentOptions` 类型定义。

## 2. 后端上传格式拒绝

修改文件：`backend/app/api/v4/coverage.py`

- 在上传校验阶段（创建任务目录之前）拒绝 `attachment_files` 中扩展名不是 `.docx` / `.xlsx` 的附件，返回 HTTP 422，不产生任务目录；前端 accept + 后端双重拦截。
- 旧版 API 兼容路径保留：既有不提交引用字段的表单行为不变；B 内部 `build_attachment_snapshots` 对不支持格式的隔离逻辑保留，供内部健壮性测试。
- 同步更新 `backend/reference_tests/b/test_api_reference_upload.py` 新契约（PDF/`.doc`/无扩展名上传 422，不新建任务目录）。

## 3. A 侧真实 FGMC 样例暴露的检测缺陷修复

修改文件：`backend/app/v4/references/detection.py`；新增回归 `backend/reference_tests/a/test_p0_regressions.py::test_sheet_name_like_a429_is_not_treated_as_cell_reference`

- 真实 FGMC 工作表名 `A429发送` 原被 `_CELL_RE` 误识别为单元格 `A429`，导致显式工作表/单元格引用出现多余的 `missing` 引用、整体 `partial`。
- 修复：记录已识别的 `sheet_ref` 文本区间，`_CELL_RE` 跳过落在工作表名区间内的匹配；`G2` 等真正显式单元格仍保留识别。修复后 `04_文件名与工作表引用` 两条需求均为 `resolved`。

## 4. 新的真实 FGMC ICD 界面样例

旧 `test-input/reverse-reference-samples` 已删除，替换为 `test-input/FGMC真实ICD引用测试样例/`（README 含完整界面步骤和各样例预期）：

- 数据来源：真实 `test-input/工具-FGMC控制器测试案例/EoICD_Publisher_Table.xlsx`（A429-RP）与 `EoICD_Subscriber_Table.xlsx` 中 FGMC 的真实信号定义（Label 245/246/250/251/252/254/341）；`E-F228IC004_CXF飞机燃油系统电子接口控制文件.xlsx` 为据此抽取的真实 ICD 摘要表。
- `01_文档级跨文件引用`：参考原 10 条 FGMC 需求格式编写 7 条需求，覆盖文档标题引用 + 真实信号/属性（格式、周期、Label、单位、位宽、位偏移、量程、一/零状态），全部 `resolved`。
- `02_同文档表格引用`：`下表` / `上表` Word 表格引用（真实 Label245/246 参数），2/2 `resolved`。
- `03_章节与附录引用`：`第5.3.2节` + `附录A` 引用，2/2 `resolved`。
- `04_文件名与工作表引用`：完整文件名 + `A429发送` 工作表及显式 `G2` 单元格，2/2 `resolved`。
- `05_多附件默认全部引用`：同时上传真实 ICD 摘要表和无关辅助说明文档（均自动参与引用），仅匹配 ICD，无关文档不影响结果。
- `99_格式拒绝测试`：PDF 上传拒绝验证。

## 5. 验证

| 项 | 命令/方式 | 结果 |
|---|---|---|
| 全部引用测试 | `cd backend && python -m unittest discover -s reference_tests -p "test_*.py" -q` | `Ran 178 tests in 16.724s`，**OK** |
| 前端构建 | `cd frontend && npm run build` | **EXIT 0**，`✓ built in 7.39s`（仅 chunk 提示） |
| 真实 A+B 阶段验证（5 组样例） | 使用 B `build_attachment_snapshots`（默认全选全授权）+ `run_reference_stage` 真实 A | 01/02/03/04/05 全部需求 `resolved`，报告 note 含真实 ICD 值与定位 |
| 完整 FGMC Mock 管线（真实 FGMC EoICD） | `runner.run_v4_pipeline_thread`（fgmc profile，真实 `EoICD_Publisher/Subscriber`，样品 01） | `JobStatus.COMPLETED`；`eoicd_count=24400`，7 条均进入裁判；`reference_statistics` 阶段 `resolved_count=7, gap_count=0`；Excel 报告 14 处含 `【引用核对提示】` 与真实 ICD 参数/定位 |

## 6. 未验证 / 遗留

- 真实浏览器点击验收（本次未启动浏览器自动化）；已通过前端构建、静态源代码断言、后端路由测试和真实 A+B/完整 Mock 管线验证。
- 真实模型调用未执行；Mock 模式下最终结果页摘要会叠加 `UNIT_NEEDS_REVIEW`（见样例 README 说明）。
- 既有后端 pytest 的 68 项既有失败未在本轮处理。

## 7. 引用核对内容独立成 Sheet（用户反馈追加）

修改文件：`backend/app/v4/reference_integration/report_view.py`、`backend/app/v4/reference_integration/report_sheet.py`（新增）、`backend/app/v4/pipeline.py`、`backend/app/v4/doc_generators/diff_report_excel_generator.py`、`backend/app/v4/doc_generators/analysis_report_excel_generator.py`

- 在单模型（3 份）、多模型（1 份）、不一致问题清单（1 份）Excel 报告中，**仅当存在需求引用时**新增 `引用核对` sheet；列为：
  `序号 | 需求编号 | 需求原文 | 引用核对位置 | 引用核对具体引用部分内容 | 【未核实项 / 引用核对缺口】`。
- `引用核对具体引用部分内容` 通过 `bundle` 中原始表格/sheet 块还原被引用行的**完整字段与取值**（如 `通道：A`、`信号名：RWingTank_fuelQuantity_KGS`、`标签：252`、`数据格式：BNR`、`位偏移：10`、`位宽（bit）：19`、`周期（ms）：1000`、`单位：kg`、`方向：发送`）；无 bundle 的测试/旧路径回退到已确认约束文本。
- `引用核对位置` 保留原来源定位（文件名/工作表/单元格/表头，或 Word 表/行/列/块）；`【未核实项 / 引用核对缺口】` 来自引用合并后的 gap summary（含来源行核对、强制约束缺口等）。
- Excel 报告的 `具体分析` / `分析摘要` / `分析` 列不再拼接 `【引用核对提示】` 与 `【未核实项 / 引用核对缺口】`，由 `strip_reference_sections` 清理；`reverse_report.json` 等内部 JSON 的既有字段保持不变。
- 同步更新 `test_report_view.py`、`test_p0_real_ab.py` 断言（新 sheet 内容与具体分析不含引用块）；全部 178 项引用测试通过。
