# -*- coding: utf-8 -*-
"""B-P0-6: safe reference report notes, count alignment and redaction."""
from __future__ import annotations

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openpyxl import load_workbook

from app.v4.comparison.report_generator import (
    generate_consensus_reverse_report,
    generate_reverse_report,
)
from app.v4.doc_generators.analysis_report_excel_generator import (
    generate_analysis_report,
)
from app.v4.doc_generators.diff_report_excel_generator import (
    _load_hlr_metadata,
    generate_consensus_report,
    generate_consistency_report,
)
from app.v4.models import HLRRequirement, ReverseJudgmentResult
from app.v4.reference_integration.report_view import (
    build_reference_notes,
    build_safe_reference_summary,
    format_report_note,
)
from app.v4.reporting.analysis_report_builder import build_analysis_report_data
from reference_tests.b.test_aggregate_gate import (
    _attrs,
    build_fixture,
    make_hlr_output,
    make_resolution,
    make_two_group_result,
    run_aggregate,
)
from reference_tests.b.test_units_keys import (
    C04_CONTENT,
    C04_GROUP_ID,
    C04_ROW,
    make_c04_resolution,
    make_one_result,
)


def _hlr(reqs: list[HLRRequirement]):
    return make_hlr_output(reqs)


def _c04_hlr():
    return _hlr([
        HLRRequirement(
            requirement_id="HLR-017",
            content=C04_CONTENT,
            source_file="设备软件高层需求.docx",
        )
    ])


def _write_json(path: Path, data) -> None:
    if hasattr(data, "model_dump_json"):
        path.write_text(data.model_dump_json(indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _build_reports(tmp: Path, merged, notes, *, analysis_data=None):
    """Write merged outputs + all report deliverables and return paths/text."""
    tmp.mkdir(parents=True, exist_ok=True)
    match_path = tmp / "reverse_matches.json"
    multi_path = tmp / "multi_judge_results.json"
    consensus_path = tmp / "consensus_results.json"
    report_path = tmp / "reverse_report.json"

    _write_json(match_path, merged.match_output)
    _write_json(multi_path, merged.multi_out)
    consensus_data = json.loads(
        merged.consensus_out.model_dump_json(indent=2, ensure_ascii=False)
    )
    consensus_data["degradation"] = {}
    _write_json(consensus_path, consensus_data)

    report = generate_consensus_reverse_report(
        merged.consensus_out,
        match_output=merged.match_output,
        reference_notes=notes,
    )
    _write_json(report_path, report)

    if analysis_data is None:
        with mock.patch(
            "app.v4.reporting.analysis_report_builder.use_mock_llm",
            return_value=True,
        ):
            analysis_data = build_analysis_report_data(
                cases=merged.cases,
                consensus_data=consensus_data,
                match_output=merged.match_output,
                hlr_file="设备软件高层需求.docx",
                system_name="测试系统",
                reference_notes=notes,
            )
    analysis_path = tmp / "analysis_report_data.json"
    _write_json(analysis_path, analysis_data)

    single_path = tmp / "single.xlsx"
    consensus_xlsx = tmp / "consensus.xlsx"
    analysis_xlsx = tmp / "analysis.xlsx"
    generate_consistency_report(
        report_path,
        single_path,
        model="deepseek",
        cases=merged.cases,
        consensus_path=consensus_path,
        reference_notes=notes,
    )
    generate_consensus_report(
        consensus_path,
        match_path,
        consensus_xlsx,
        cases=merged.cases,
        reference_notes=notes,
    )
    generate_analysis_report(analysis_data, analysis_xlsx, reference_notes=notes)

    return {
        "match_path": match_path,
        "multi_path": multi_path,
        "consensus_path": consensus_path,
        "report_path": report_path,
        "analysis_path": analysis_path,
        "single_path": single_path,
        "consensus_xlsx": consensus_xlsx,
        "analysis_xlsx": analysis_xlsx,
        "analysis_data": analysis_data,
    }


def _workbook_text(path: Path) -> str:
    wb = load_workbook(path, rich_text=True)
    parts: list[str] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for value in row:
                if value is not None:
                    parts.append(str(value))
    wb.close()
    return "\n".join(parts)


def _workbook_values(path: Path) -> dict:
    wb = load_workbook(path, rich_text=True)
    out = {}
    for ws in wb.worksheets:
        rows = []
        for row in ws.iter_rows(values_only=True):
            values = []
            for value in row:
                if value is None:
                    values.append(None)
                    continue
                text = str(value)
                text = re.sub(r"生成时间：[^\n]*", "生成时间：<ts>", text)
                text = re.sub(r"日期：[^\n]*", "日期：<date>", text)
                values.append(text)
            rows.append(tuple(values))
        out[ws.title] = rows
    wb.close()
    return out


def _xlsx_rows(path: Path, sheet: str) -> list[tuple]:
    wb = load_workbook(path, rich_text=True)
    ws = wb[sheet]
    rows = [tuple(row) for row in ws.iter_rows(min_row=2, values_only=True)]
    wb.close()
    return rows


def _all_output_text(paths: dict) -> str:
    parts = [
        paths["match_path"].read_text(encoding="utf-8"),
        paths["multi_path"].read_text(encoding="utf-8"),
        paths["consensus_path"].read_text(encoding="utf-8"),
        paths["report_path"].read_text(encoding="utf-8"),
        paths["analysis_path"].read_text(encoding="utf-8"),
        _workbook_text(paths["single_path"]),
        _workbook_text(paths["consensus_xlsx"]),
        _workbook_text(paths["analysis_xlsx"]),
    ]
    return "\n".join(parts)


class ReportViewTests(unittest.TestCase):
    def test_basic_source_locator_and_missing_hint_rendered_in_reports(self):
        hlr_out = _c04_hlr()
        resolution = make_c04_resolution()
        resolution["refs"].append({
            "ref_id": "R2",
            "role": "normative",
            "status": "missing",
            "scope": ["Period"],
            "reason_code": "MISSING",
            "reason": "缺失 C19/C20；D18=999 旧值；att-1 未选；自由文本匹配线索",
            "evidence_ids": [],
            "candidates": [],
        })
        attachments = [
            _attrs("att-0", name="设备数据字典_V2.1.xlsx"),
            _attrs("att-1", name="设备数据字典_V1.0.xlsx", selected=False),
        ]
        fixture = build_fixture(
            hlr_out,
            make_resolution([resolution]),
            attachments=attachments,
            provider_statuses=[{p: "inconsistent" for p in ("deepseek", "minimax", "qwen")}],
            consensus_specs=[{
                "status": "inconsistent",
                "agreement": "full",
                "star": 5,
                "analysis": "已证实周期约束不一致，同时存在未核实引用。",
                "attrs": [{
                    "attribute": "Period",
                    "detail": "HLR 周期与引用约束不一致",
                    "providers": ["deepseek"],
                }],
            }],
        )
        merged = run_aggregate(fixture)
        notes = build_reference_notes(
            units=fixture.units,
            resolution=fixture.resolution,
            attachments=fixture.attachments,
            coverage=merged.coverage,
        )
        self.assertIn("main:0", notes)
        note = notes["main:0"]
        formatted = format_report_note(note)
        self.assertIn("设备数据字典_V2.1.xlsx/状态发送!C18（表头 C17）", formatted)
        self.assertIn("MISSING", formatted)
        self.assertIn("需人工确认", formatted)

        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_reports(Path(tmp), merged, notes)
            combined = _all_output_text(paths)
            self.assertIn("设备数据字典_V2.1.xlsx/状态发送!C18（表头 C17）", combined)
            self.assertIn("MISSING", combined)
            # Free-text match_text/reason and excluded evidence must never leak.
            for forbidden in (
                "D18", "C19", "C20", "att-1", "V1.0",
                "A 通道 发送 DEV_STATUS 周期 100 ms",
                "match_text", "自由文本",
            ):
                self.assertNotIn(forbidden, formatted)
                self.assertNotIn(forbidden, combined)
            analysis_text = paths["analysis_data"].entries[0].analysis
            self.assertIn("设备数据字典_V2.1.xlsx/状态发送!C18", analysis_text)
            self.assertIn("MISSING", analysis_text)
            # Old single-model report generator also accepts optional notes.
            legacy = generate_reverse_report(
                [ReverseJudgmentResult(case_id="REV-0001", coverage_status="inconsistent")],
                match_output=merged.match_output,
                reference_notes=notes,
            )
            text = json.dumps(
                legacy.model_dump(exclude={"generated_at"}),
                ensure_ascii=False,
            )
            self.assertIn("设备数据字典_V2.1.xlsx/状态发送!C18", text)

    def test_report_disallowed_evidence_redacted_to_reason_code(self):
        hlr_out = _c04_hlr()
        row_key = "att-0/机密SheetX/99"
        result = {
            "req_key": "main:0",
            "hlr_id": "HLR-017",
            "status": "resolved",
            "critical_unresolved": False,
            "refs": [{
                "ref_id": "R1",
                "role": "normative",
                "status": "resolved",
                "scope": ["Period"],
                "reason_code": "RESOLVED",
                "reason": "CONFIDENTIAL_REASON_ZZZ_98765",
                "evidence_ids": ["E1"],
                "candidates": [{"doc_id": "att-0", "evidence_ids": ["E1"]}],
            }],
            "expected_row_keys": [row_key],
            "evidence": [{
                "evidence_id": "E1",
                "ref_id": "R1",
                "row_key": row_key,
                "chain": [{
                    "doc_id": "att-0",
                    "sheet": "机密SheetX",
                    "range": "ZZ99",
                    "header": "ZZ98",
                }],
                "assertions": [{
                    "attribute": "Period",
                    "raw_value": "98765",
                    "unit": "密单位99",
                    "locator": {
                        "doc_id": "att-0",
                        "sheet": "机密SheetX",
                        "range": "ZZ99",
                        "header": "ZZ98",
                    },
                }],
            }],
            "groups": [{
                "group_id": C04_GROUP_ID,
                "row_keys": [row_key],
                "evidence_ids": ["E1"],
                "match_text": "CONFIDENTIAL_MATCH_TEXT_QQQ 98765",
            }],
        }
        attachments = [
            _attrs(
                "att-0",
                name="高度机密设备字典_V9.9.xlsx",
                model=True,
                report=False,
            )
        ]
        fixture = build_fixture(
            hlr_out,
            make_resolution([result]),
            attachments=attachments,
            provider_statuses=[{p: "inconsistent" for p in ("deepseek", "minimax", "qwen")}],
            consensus_specs=[{
                "status": "inconsistent",
                "agreement": "full",
                "star": 5,
                "analysis": "已证实周期不一致。",
                "attrs": [{
                    "attribute": "Period",
                    "detail": "周期不一致",
                    "providers": ["deepseek"],
                }],
            }],
        )
        merged = run_aggregate(fixture)
        notes = build_reference_notes(
            units=fixture.units,
            resolution=fixture.resolution,
            attachments=fixture.attachments,
            coverage=merged.coverage,
        )
        formatted = format_report_note(notes["main:0"])
        self.assertIn("REPORT_DISALLOWED", formatted)
        self.assertIn("需人工确认", formatted)
        self.assertNotIn("att-0", formatted)

        forbidden_tokens = (
            "高度机密设备字典_V9.9.xlsx",
            "机密SheetX",
            "ZZ99",
            "ZZ98",
            "98765",
            "密单位99",
            "CONFIDENTIAL_REASON_ZZZ",
            "CONFIDENTIAL_MATCH_TEXT_QQQ",
        )
        for token in forbidden_tokens:
            self.assertNotIn(token, formatted)
            self.assertNotIn(token, json.dumps(notes, ensure_ascii=False))

        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_reports(Path(tmp), merged, notes)
            combined = _all_output_text(paths)
            self.assertIn("REPORT_DISALLOWED", combined)
            self.assertIn("需人工确认", combined)
            for token in forbidden_tokens:
                self.assertNotIn(token, combined)

    def test_report_counts_each_original_requirement_once_after_group_merge_and_no_match(self):
        reqs = [
            HLRRequirement(requirement_id="HLR-REQ0", content="需求零：多分组周期约束。", source_file="x.docx"),
            HLRRequirement(requirement_id="HLR-REQ1", content="需求一：单分组方向约束。", source_file="x.docx"),
            HLRRequirement(requirement_id="HLR-REQ2", content="需求二：无匹配引用。", source_file="x.docx"),
        ]
        hlr_out = _hlr(reqs)
        resolution = make_resolution([
            make_two_group_result(0, "HLR-REQ0", doc2="att-0"),
            make_one_result("HLR-REQ1", 1),
            make_one_result("HLR-REQ2", 2),
        ])
        fixture = build_fixture(
            hlr_out,
            resolution,
            match_types=["已匹配", "已匹配", "已匹配", "无匹配"],
            provider_statuses=[
                {p: "covered" for p in ("deepseek", "minimax", "qwen")},
                {p: "covered" for p in ("deepseek", "minimax", "qwen")},
                {p: "inconsistent" for p in ("deepseek", "minimax", "qwen")},
                {p: "covered" for p in ("deepseek", "minimax", "qwen")},
            ],
            consensus_specs=[
                {"status": "covered", "analysis": "分组一已覆盖"},
                {"status": "covered", "analysis": "分组二已覆盖"},
                {
                    "status": "inconsistent",
                    "analysis": "方向约束不一致",
                    "attrs": [{
                        "attribute": "Direction",
                        "detail": "方向不一致",
                        "providers": ["deepseek"],
                    }],
                },
            ],
        )
        self.assertEqual(len(fixture.units), 4)
        merged = run_aggregate(fixture)
        notes = build_reference_notes(
            units=fixture.units,
            resolution=fixture.resolution,
            attachments=fixture.attachments,
            coverage=merged.coverage,
            merged_notes=merged.reference_notes_by_req,
        )
        self.assertEqual(set(notes.keys()), {"main:0", "main:1", "main:2"})
        self.assertEqual(len(merged.match_output.results), 3)
        self.assertEqual(merged.match_output.total_hlr, 3)
        self.assertEqual(len(merged.cases), 2)
        self.assertEqual(merged.consensus_out.total_cases, 2)
        self.assertEqual(len(merged.consensus_out.results), 2)

        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_reports(Path(tmp), merged, notes)
            reverse = json.loads(paths["report_path"].read_text(encoding="utf-8"))
            self.assertEqual(reverse["total_cases"], 3)
            self.assertEqual(len(reverse["results"]), 3)

            consensus_rows = _xlsx_rows(paths["consensus_xlsx"], "汇总")
            self.assertEqual(len(consensus_rows), 3)
            self.assertEqual(
                sorted(str(row[1]) for row in consensus_rows),
                ["HLR-REQ0", "HLR-REQ1", "HLR-REQ2"],
            )
            single_rows = _xlsx_rows(paths["single_path"], "汇总")
            self.assertEqual(len(single_rows), 3)
            self.assertEqual(
                sorted(str(row[1]) for row in single_rows),
                ["HLR-REQ0", "HLR-REQ1", "HLR-REQ2"],
            )
            analysis = paths["analysis_data"]
            self.assertEqual(analysis.total_hlr, 3)
            self.assertEqual(len(analysis.entries), 1)
            self.assertEqual(analysis.entries[0].hlr_id, "HLR-REQ1")
            analysis_rows = _xlsx_rows(paths["analysis_xlsx"], "不一致问题清单")
            entry_rows = [
                row for row in analysis_rows
                if row and str(row[0]) == "HLR-REQ1"
            ]
            self.assertEqual(len(entry_rows), 1)
            self.assertIn("摘自 3 条 SWHLR", _workbook_text(paths["analysis_xlsx"]))

            summary = build_safe_reference_summary(
                {
                    "summary": {
                        "enabled": True,
                        "affected_count": 3,
                        "resolved_count": 2,
                        "gap_count": 1,
                        "critical_unresolved_count": 0,
                        "gap_reason_counts": {"UNMATCHED_UNIT": 1},
                        "all_verified": False,
                    }
                },
                notes,
            )
            self.assertEqual(summary["enabled"], True)
            self.assertEqual(summary["affected_count"], 3)
            self.assertEqual(summary["resolved_count"], 2)
            self.assertEqual(summary["gap_count"], 1)
            self.assertEqual(summary["gap_reason_counts"], {"UNMATCHED_UNIT": 1})
            self.assertFalse(summary["all_verified"])

    def test_duplicate_hlr_ids_do_not_overwrite_in_excel_rows(self):
        reqs = [
            HLRRequirement(requirement_id="HLR-DUP", content="需求A：发送信号 A_SIG。", source_file="x.docx"),
            HLRRequirement(requirement_id="HLR-DUP", content="需求B：发送信号 B_SIG。", source_file="x.docx"),
        ]
        resolution = make_resolution([
            make_one_result("HLR-DUP", 0),
            make_one_result("HLR-DUP", 1),
        ])
        fixture = build_fixture(
            _hlr(reqs),
            resolution,
            provider_statuses=[
                {p: "covered" for p in ("deepseek", "minimax", "qwen")},
                {p: "covered" for p in ("deepseek", "minimax", "qwen")},
            ],
            consensus_specs=[
                {"status": "covered", "analysis": "需求A已覆盖"},
                {"status": "covered", "analysis": "需求B已覆盖"},
            ],
        )
        merged = run_aggregate(fixture)
        self.assertEqual(len(merged.match_output.results), 2)
        self.assertEqual(
            [row.hlr_id for row in merged.match_output.results],
            ["HLR-DUP", "HLR-DUP"],
        )
        notes = build_reference_notes(
            units=fixture.units,
            resolution=fixture.resolution,
            attachments=fixture.attachments,
            coverage=merged.coverage,
            merged_notes=merged.reference_notes_by_req,
        )
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_reports(Path(tmp), merged, notes)
            lookup, ai_matched = _load_hlr_metadata(Path(tmp))
            self.assertEqual(len(ai_matched), 2)
            self.assertEqual(len(lookup), 1)
            for xlsx, analysis_col in (
                (paths["consensus_xlsx"], 6),
                (paths["single_path"], 5),
            ):
                rows = _xlsx_rows(xlsx, "汇总")
                dup_rows = [row for row in rows if str(row[1]) == "HLR-DUP"]
                self.assertEqual(len(dup_rows), 2)
                by_content = {str(row[2]): str(row[analysis_col]) for row in dup_rows}
                self.assertIn("需求A：发送信号 A_SIG。", by_content)
                self.assertIn("需求B：发送信号 B_SIG。", by_content)
                # 引用信息从具体分析列移出，改写到独立的引用核对 sheet。
                self.assertNotIn("Sheet1!C1", by_content["需求A：发送信号 A_SIG。"])
                self.assertNotIn("Sheet1!C2", by_content["需求B：发送信号 B_SIG。"])
                ref_rows = _xlsx_rows(xlsx, "引用核对")
                ref_by_content = {str(row[2]): row for row in ref_rows}
                self.assertIn("设备数据字典_V2.1.xlsx/Sheet1!C1", str(ref_by_content["需求A：发送信号 A_SIG。"][3]))
                self.assertNotIn("Sheet1!C2", str(ref_by_content["需求A：发送信号 A_SIG。"][3]))
                self.assertIn("设备数据字典_V2.1.xlsx/Sheet1!C2", str(ref_by_content["需求B：发送信号 B_SIG。"][3]))
                self.assertNotIn("Sheet1!C1", str(ref_by_content["需求B：发送信号 B_SIG。"][3]))

    def test_disabled_or_no_notes_outputs_business_values_unchanged(self):
        hlr_out = _hlr([
            HLRRequirement(
                requirement_id="HLR-001",
                content="普通需求无引用。",
                source_file="x.docx",
            )
        ])
        no_effect_resolution = make_resolution([{
            "req_key": "main:0",
            "hlr_id": "HLR-001",
            "status": "none",
            "critical_unresolved": False,
            "refs": [],
            "expected_row_keys": [],
            "evidence": [],
            "groups": [],
        }])
        fixture = build_fixture(
            hlr_out,
            no_effect_resolution,
            match_types=["已匹配"],
            provider_statuses=[{p: "covered" for p in ("deepseek", "minimax", "qwen")}],
            consensus_specs=[{"status": "covered", "analysis": "普通分析"}],
        )
        self.assertFalse(any(u.has_effect for u in fixture.units))
        merged_no_effect = run_aggregate(fixture)
        empty_notes = build_reference_notes(
            units=fixture.units,
            resolution=fixture.resolution,
            attachments=fixture.attachments,
            coverage=merged_no_effect.coverage,
        )
        self.assertEqual(empty_notes, {})
        self.assertEqual(format_report_note({}), "")
        self.assertFalse(build_safe_reference_summary({}, {}).get("enabled"))

        # Compare generated outputs with reference_notes omitted vs empty dict.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            paths_a = _build_reports(tmp / "a", merged_no_effect, None)
            paths_b = _build_reports(tmp / "b", merged_no_effect, {})
            report_a = json.loads(paths_a["report_path"].read_text(encoding="utf-8"))
            report_b = json.loads(paths_b["report_path"].read_text(encoding="utf-8"))
            for data in (report_a, report_b):
                data.pop("generated_at", None)
            self.assertEqual(report_a, report_b)
            for key in ("single_path", "consensus_xlsx", "analysis_xlsx"):
                self.assertEqual(
                    _workbook_values(paths_a[key]),
                    _workbook_values(paths_b[key]),
                )
            combined = _all_output_text(paths_a)
            self.assertNotIn("【引用核对提示】", combined)

    def test_restricted_evidence_absent_from_reverse_matches_consensus_logs_and_summary(self):
        reqs = [
            HLRRequirement(
                requirement_id="HLR-OK",
                content="需求一：按有效字典发送 DEV_STATUS。",
                source_file="x.docx",
            ),
            HLRRequirement(
                requirement_id="HLR-SECRET",
                content="需求二：读取受限设备字典中的机密参数。",
                source_file="x.docx",
            ),
        ]
        resolution = make_resolution([
            make_one_result("HLR-OK", 0, doc_id="att-0"),
            {
                "req_key": "main:1",
                "hlr_id": "HLR-SECRET",
                "status": "resolved",
                "critical_unresolved": False,
                "refs": [{
                    "ref_id": "R2",
                    "role": "normative",
                    "status": "resolved",
                    "scope": ["Period"],
                    "reason_code": "RESOLVED",
                    "reason": "CONFIDENTIAL_REASON_XYZZY",
                    "evidence_ids": ["E2"],
                    "candidates": [{"doc_id": "att-1", "evidence_ids": ["E2"]}],
                }],
                "expected_row_keys": ["att-1/机密Sheet/99"],
                "evidence": [{
                    "evidence_id": "E2",
                    "ref_id": "R2",
                    "row_key": "att-1/机密Sheet/99",
                    "chain": [{
                        "doc_id": "att-1",
                        "sheet": "机密Sheet",
                        "range": "ZZ99",
                        "header": "ZZ98",
                    }],
                    "assertions": [{
                        "attribute": "Period",
                        "raw_value": "CONFIDENTIAL_VALUE_998877",
                        "unit": "miu",
                        "locator": {
                            "doc_id": "att-1",
                            "sheet": "机密Sheet",
                            "range": "ZZ99",
                            "header": "ZZ98",
                        },
                    }],
                }],
                "groups": [{
                    "group_id": "main:1/g1",
                    "row_keys": ["att-1/机密Sheet/99"],
                    "evidence_ids": ["E2"],
                    "match_text": "CONFIDENTIAL_MATCH_TEXT_ABC 增强副本机密正文",
                }],
            },
        ])
        attachments = [
            _attrs("att-0", name="设备数据字典_V2.1.xlsx", model=True, report=True),
            _attrs(
                "att-1",
                name="高度机密设备字典_V9.9.xlsx",
                model=False,
                report=False,
            ),
        ]
        fixture = build_fixture(
            hlr_out := _hlr(reqs),
            resolution,
            attachments=attachments,
            provider_statuses=[
                {p: "covered" for p in ("deepseek", "minimax", "qwen")},
                {p: "covered" for p in ("deepseek", "minimax", "qwen")},
            ],
            consensus_specs=[
                {"status": "covered", "analysis": "需求一覆盖"},
                {"status": "covered", "analysis": "需求二模型认为覆盖"},
            ],
        )
        self.assertEqual(hlr_out.total_count, 2)
        log_buf = io.StringIO()
        with contextlib.redirect_stdout(log_buf), contextlib.redirect_stderr(log_buf):
            merged = run_aggregate(fixture)
            notes = build_reference_notes(
                units=fixture.units,
                resolution=fixture.resolution,
                attachments=fixture.attachments,
                coverage=merged.coverage,
                merged_notes=merged.reference_notes_by_req,
            )
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                paths = _build_reports(tmp_path, merged, notes)
                stats_path = tmp_path / "reference_statistics.json"
                statistics = {
                    "schema_version": "1",
                    "summary": {
                        "enabled": True,
                        "affected_count": 2,
                        "resolved_count": 1,
                        "gap_count": 1,
                        "critical_unresolved_count": 1,
                        "gap_reason_counts": {"MODEL_DISALLOWED": 1, "REPORT_DISALLOWED": 1},
                        "all_verified": False,
                    },
                }
                _write_json(stats_path, statistics)
                summary = build_safe_reference_summary(statistics, notes)
                job_result = {
                    "hlr_count": 2,
                    "reference_summary": summary,
                }
                _write_json(tmp_path / "job_result.json", job_result)
                scan_text = "\n".join([
                    _all_output_text(paths),
                    (tmp_path / "job_result.json").read_text(encoding="utf-8"),
                    json.dumps(notes, ensure_ascii=False),
                ])
                self.assertIn("reference_summary", job_result)
                self.assertIn("MODEL_DISALLOWED", scan_text)
                self.assertIn("REPORT_DISALLOWED", scan_text)
                for token in (
                    "高度机密设备字典_V9.9.xlsx",
                    "机密Sheet",
                    "ZZ99",
                    "ZZ98",
                    "CONFIDENTIAL_VALUE_998877",
                    "CONFIDENTIAL_REASON_XYZZY",
                    "CONFIDENTIAL_MATCH_TEXT_ABC",
                    "增强副本机密正文",
                    "att-1",
                    "att-0",
                ):
                    self.assertNotIn(token, scan_text)
                # The restricted requirement must not be reported as covered.
                self.assertEqual(
                    merged.consensus_out.results[1].final_coverage_status,
                    "needs_review",
                )
        self.assertNotIn("CONFIDENTIAL_VALUE_998877", log_buf.getvalue())
        self.assertNotIn("高度机密设备字典_V9.9.xlsx", log_buf.getvalue())


    def test_partial_ref_report_shows_confirmed_constraint_and_keeps_gap_codes(self):
        hlr_out = _c04_hlr()
        resolution = make_resolution([make_c04_resolution(
            status="partial",
            critical_unresolved=False,
        )])
        result = resolution["results"][0]
        result["evidence"][0]["assertions"][0]["raw_value"] = "250"
        result["refs"][0]["status"] = "partial"
        result["refs"][0]["scope"] = ["Period"]
        result["refs"][0]["reason_code"] = "PARTIAL"
        result["refs"].append({
            "ref_id": "R2",
            "role": "normative",
            "status": "missing",
            "scope": ["Direction"],
            "reason_code": "MISSING",
            "evidence_ids": [],
            "candidates": [],
        })
        fixture = build_fixture(
            hlr_out,
            resolution,
            provider_statuses=[{
                p: "covered" for p in ("deepseek", "minimax", "qwen")
            }],
            consensus_specs=[{"status": "covered", "analysis": "已确认部分一致"}],
        )
        merged = run_aggregate(fixture)
        self.assertEqual(
            merged.consensus_out.results[0].final_coverage_status,
            "needs_review",
        )
        notes = build_reference_notes(
            units=fixture.units,
            resolution=fixture.resolution,
            attachments=fixture.attachments,
            coverage=merged.coverage,
            merged_notes=merged.reference_notes_by_req,
        )
        note = notes["main:0"]
        self.assertTrue(note["critical_unresolved"])
        self.assertIn("PARTIAL", note["gap_codes"])
        self.assertIn("MISSING", note["gap_codes"])
        self.assertTrue(any(
            item.get("attribute") == "Period"
            and item.get("raw_value") == "250"
            and item.get("unit") == "ms"
            for item in note["constraints"]
        ))
        self.assertIn(
            "设备数据字典_V2.1.xlsx/状态发送!C18（表头 C17）",
            note["source_locators"],
        )
        formatted = format_report_note(note)
        self.assertIn("Period=250 ms", formatted)
        self.assertIn("设备数据字典_V2.1.xlsx/状态发送!C18（表头 C17）", formatted)
        self.assertIn("PARTIAL", formatted)
        self.assertIn("MISSING", formatted)
        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_reports(Path(tmp), merged, notes)
            combined = _all_output_text(paths)
            self.assertIn("Period=250 ms", combined)
            self.assertIn("设备数据字典_V2.1.xlsx/状态发送!C18（表头 C17）", combined)
            self.assertIn("PARTIAL", combined)
            self.assertIn("MISSING", combined)


    def test_word_locator_fields_rendered_in_notes_and_all_reports(self):
        hlr_out = _c04_hlr()
        word_locator = {
            "doc_id": "att-0",
            "block_id": "att-0:T2",
            "table_index": 2,
            "row": 2,
            "col": 2,
            "header_row": 1,
            "header_col": 2,
        }
        row_key = "att-0/T2/2"
        result = {
            "req_key": "main:0",
            "hlr_id": "HLR-017",
            "status": "resolved",
            "critical_unresolved": False,
            "refs": [{
                "ref_id": "R1",
                "role": "normative",
                "status": "resolved",
                "scope": ["Period"],
                "reason_code": "RESOLVED",
                "evidence_ids": ["E1"],
                "candidates": [dict(word_locator, evidence_ids=["E1"])],
            }],
            "expected_row_keys": [row_key],
            "evidence": [{
                "evidence_id": "E1",
                "ref_id": "R1",
                "row_key": row_key,
                "chain": [dict(word_locator)],
                "assertions": [{
                    "attribute": "Period",
                    "raw_value": "100",
                    "unit": "ms",
                    "locator": dict(word_locator),
                }],
            }],
            "groups": [{
                "group_id": C04_GROUP_ID,
                "row_keys": [row_key],
                "evidence_ids": ["E1"],
                "match_text": "A 通道 周期 100 ms",
            }],
        }
        fixture = build_fixture(
            hlr_out,
            make_resolution([result]),
            attachments=[_attrs("att-0", name="接口数据字典.docx")],
            provider_statuses=[{
                p: "covered" for p in ("deepseek", "minimax", "qwen")
            }],
            consensus_specs=[{"status": "inconsistent", "analysis": "差异说明"}],
        )
        merged = run_aggregate(fixture)
        notes = build_reference_notes(
            units=fixture.units,
            resolution=fixture.resolution,
            attachments=fixture.attachments,
            coverage=merged.coverage,
            merged_notes=merged.reference_notes_by_req,
        )
        expected_locator = (
            "接口数据字典.docx/表2/第2行第2列/表头第1行第2列/块 att-0:T2"
        )
        note = notes["main:0"]
        self.assertEqual(note["source_locators"], [expected_locator])
        formatted = format_report_note(note)
        self.assertIn(f"引用来源：{expected_locator}", formatted)
        self.assertIn("Period=100 ms", formatted)

        with tempfile.TemporaryDirectory() as tmp:
            paths = _build_reports(Path(tmp), merged, notes)
            self.assertIn(
                expected_locator,
                paths["report_path"].read_text(encoding="utf-8"),
            )
            self.assertIn(
                expected_locator,
                paths["analysis_data"].entries[0].analysis,
            )
            for key in ("single_path", "consensus_xlsx", "analysis_xlsx"):
                workbook_text = _workbook_text(paths[key])
                self.assertIn("引用核对", workbook_text)
                self.assertIn("接口数据字典.docx", workbook_text)
                self.assertIn("表2", workbook_text)
                self.assertIn("第2行第2列", workbook_text)
                self.assertIn("表头第1行第2列", workbook_text)
                self.assertIn("块 att-0:T2", workbook_text)
                # 具体分析/分析列本身不再拼接引用核对提示。
                wb = load_workbook(paths[key], rich_text=True)
                detail_sheet = wb["汇总"] if key != "analysis_xlsx" else wb["不一致问题清单"]
                detail_text = "\n".join(
                    str(v)
                    for row in detail_sheet.iter_rows(min_row=2, values_only=True)
                    for v in row
                    if v is not None
                )
                wb.close()
                self.assertNotIn("引用核对提示", detail_text)
                self.assertNotIn("未核实项 / 引用核对缺口", detail_text)

    def test_main_snapshot_display_name_overrides_normalized_source_in_notes(self):
        from types import SimpleNamespace

        unit = SimpleNamespace(
            req_key="main:0",
            hlr_id="HLR-017",
            has_effect=True,
            reference_context={
                "status": "resolved",
                "critical_unresolved": False,
                "report": {
                    "normative": [{
                        "attribute": "Period",
                        "value": "100",
                        "unit": "ms",
                        "source": {
                            "doc_id": "main",
                            "name": "20260101_hlr_normalized.docx",
                            "block_id": "main:T2",
                            "table_index": 2,
                            "row": 2,
                            "col": 2,
                            "header_row": 1,
                            "header_col": 2,
                        },
                    }],
                },
            },
        )
        expected = (
            "设备软件高层需求.docx/表2/第2行第2列/表头第1行第2列/块 main:T2"
        )
        notes = build_reference_notes(
            units=[unit],
            resolution=None,
            attachments=[],
            coverage=None,
            main_snapshot={"name": "设备软件高层需求.docx"},
        )
        note = notes["main:0"]
        self.assertEqual(note["source_locators"], [expected])
        self.assertEqual(note["constraints"][0]["locator"], expected)
        self.assertIn(f"引用来源：{expected}", format_report_note(note))

        fallback_locator = (
            "20260101_hlr_normalized.docx/表2/第2行第2列/表头第1行第2列/块 main:T2"
        )
        for snapshot in (None, {"name": ""}, {"name": "   "}, "ignored"):
            fallback = build_reference_notes(
                units=[unit],
                resolution=None,
                attachments=[],
                coverage=None,
                main_snapshot=snapshot,
            )
            self.assertEqual(
                fallback["main:0"]["source_locators"],
                [fallback_locator],
            )


if __name__ == "__main__":
    unittest.main()
