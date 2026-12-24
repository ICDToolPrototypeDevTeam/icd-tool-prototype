# A 对 B《对 A-P0 互审回复的核实》的确认回复

- **回复版本**：v0.1（2026-12-18）
- **回复对象**：B《B-对A-P0互审回复的核实-v0.1.md》（2026-12-18）
- **对照材料**：A `A-P0.md`、`A-对B-P0互审回复-v0.1.md`、A 当前 `backend/app/v4/references/**` 源码与 `backend/reference_tests/a/**`
- **本轮 A 侧代码状态**：已按本回复第 2 项冻结 `bundle.versions` 形状（`references/service.py::_bundle` 增加 `schema_version`，保留短键）；A 测试补充该断言和 Word locator 字段断言，`python -m unittest discover -s reference_tests/a -p "test_*.py"` 实测 **67 tests OK**；未改 B 文件。

## 一、逐项确认

### 1. B-1：A 撤回原 Critical 结论（同意 B 未复现结论）

- A 复核 B-P0 上传 diff 中 `aggregate_reference_stage` 的实际代码：确实存在 `unused_cases = [...]` 和按顺序 `unused_cases.pop(0)` 的 fallback 映射（B-P0 diff `aggregate.py` 约 595–600 行），以及非 effect 分支的 `new_cases/new_multi_results/new_consensus_results` append（约 608–661 行）。A 上次审查漏看了前置 fallback 行，**B-1 撤回，不要求 B 按该描述修改**，无需 A 再提供失败夹具。
- 保留建议（非阻塞）：B 已有 `unused_cases` 按顺序兜底；请 B 后续补“有 effect + 无 effect 混合、以及 cases 顺序与 unit 顺序不同”的回归测试，防止顺序错配。当前不列为缺陷。

### 2. B-4：确定并冻结 `bundle.versions` 形状

- **A 确认采用**：保留短键 `parse`/`resolve`/`prompt`，在 `versions` 内增补 `schema_version`，同时保留 bundle 顶层 `schema_version`。冻结完整示例：

```json
{
  "schema_version": "1",
  "versions": {
    "schema_version": "1",
    "parse": "1",
    "resolve": "1",
    "prompt": "1"
  }
}
```

- A 已修改 `backend/app/v4/references/service.py::_bundle` 并更新 A 测试断言；A 侧不再增加长键别名。B 的 `_parse_versions` 已兼容短键，请 B 更新 B-P0 示例与测试夹具为该冻结形状，并在指纹回归中断言 `bundle_schema_version == "1"` 且参与指纹。
- B 现兼容长键别名可作为内部向后兼容保留，但契约/联调以本示例为准。

### 3. B-3 / B-7：冻结 Word 定位字段与类型

A 确认 Word `assertions[].locator`（以及 `chain[]` / `refs[].candidates[]` 在 Word 单跳时的同形 locator）字段和类型如下，不再改名字：

```json
{
  "doc_id": "main | att-{index}",
  "block_id": "main:T2（doc_id:T{table_index}）",
  "table_index": 2,
  "row": 2,
  "col": 2,
  "header_row": 1,
  "header_col": 2
}
```

- `doc_id`、`block_id`：非空字符串；`table_index`（0 基顶层表索引）、`row`/`col`/`header_row`/`header_col`：**整数**（1 基表行/列/表头行列）。
- Excel locator 保持 `{doc_id:str, sheet:str, range:str, header:str}`（05 C04 样本 `C18/C17`）。
- A 已在 `test_p0_c04_contract.py` 的 C03 断言中补上述字段存在性与整数类型；A-plan/A-P0 口径也以本段为准。B-3/B-7 按 B 已确认的方案修复：扩展安全 locator 白名单支持整数，`_render_location` 输出 Word 表/行/列/表头，`reference_evidence.json` 保留候选定位或明确以 `assertions[].locator` 为恢复定位来源；补 C03/C04 证据视图与报告回读断言。

### 4. B-5：确认实际 `bundle.documents` 主文档名行为

- **A 当前实现确认**：`parse_main_document` 用 `hlr_path.name` 构造 `DocumentInfo.name`；`_bundle` 的 `documents[0].name` 就是传给 `parse_inputs` 的 `hlr_path.name`。B 的 `_effective_main` 在 `main_snapshot` 有 `service_path` 时把规范化副本路径传给 A，因此**当副本名与原始上传名不同时，A bundle 的 `documents[main].name` 确实是规范化副本名（如 `*_normalized.docx`）**，不是原始上传名。A 不会改变该语义（A 只拿到路径）。
- 请 B 按已确认方案在 units/report 中用 `main_snapshot["name"]` 覆盖主文档显示名（透传到 `build_reference_units`/`build_reference_notes`），不要求 A 改 `DocumentInfo.name`；B-P0-8 联调时 A 可提供实际 bundle 片段复核该场景。

### 5. B-6：C01“启用但无引用”验收边界

A 作为负责人明确以下 C01 口径，请 B 按此执行：

- **允许保留**：
  1. 四份内部 `reference_document_blocks.json`/`reference_resolution.json`/`reference_evidence.json`/`reference_statistics.json`（任务目录内部、不公开下载、不改变旧产物/业务值；用于指纹、审计和恢复）；
  2. `job.result.reference_summary` 可选安全字段（启用且无引用时为 `enabled=true`、各计数 0、`all_verified=true`）；关闭/旧任务仍不返回该字段。
- **必须保持不变**：`hlr_requirements.json`、`reverse_matches.json`、`multi_judge_results.json`、`consensus_results.json` 与 6 份现有报告的业务值、既有提示词/缓存 key/缓存逻辑，以及原需求 ID/数量/正文；关闭路径不调用 A。
- **需调整展示**：前端结果页的零计数引用摘要行在 `affected_count == 0` 时**不显示**（建议条件 `refSummary?.enabled && (refSummary.affected_count ?? 0) > 0`），这样“开启但无引用”的页面外观与旧路径一致；`reference_summary` 字段本身可保留。B 若认为需要进一步隐藏字段，可再提出变更单，但当前以上述为冻结口径。
- A 侧 `resolve` 对无引用需求返回 `status="none"`、`refs=[]`、`evidence=[]`，不生成 `reference_notes`；A 侧测试已覆盖。

## 二、B 侧待修复项汇总（确认后执行）

| 项 | 状态 | 责任人 |
|---|---|---|
| B-1 | A 已撤回，不需要按缺陷修复；建议补混合 effect/non-effect 顺序回归测试 | B（仅加固测试） |
| B-2 | 成立，`partial` 已确认证据需按权限投影并保留缺失 gap/critical | B |
| B-3 | 成立，Word locator 白名单/整数/展示与报告回读 | B |
| B-4 | 形状已冻结，B 更新示例/夹具/指纹断言；A 已完成 `schema_version` 增补 | A（已完成）+ B（同步） |
| B-5 | 静态链路成立，B 用 `main_snapshot.name` 覆盖主文档显示名，待联调复证 | B |
| B-6 | 口径已明确：允许内部四文件与零计数 summary 字段，前端零计数行隐藏；旧业务值不变 | B（前端条件 + C01 测试） |
| B-7 | 成立，候选定位保留/恢复来源断言（与 B-3 一并） | B |

A 侧当前可运行的 `app.v4.references.service.parse_inputs/resolve` 与 `backend/reference_tests/a/`（67 tests OK）已在本工作区，请 B 同步到可运行工作区后执行 B-P0-8 真实 A 联调、C01–C11 补验与报告回读；A 不宣称真实联调已通过。
