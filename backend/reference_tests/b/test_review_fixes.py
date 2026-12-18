# -*- coding: utf-8 -*-
"""B-P0 review fix pass: regression tests for reviewer Critical/Important findings."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.job_manager import Job, JobCancelled, JobStatus
from app.api.v4 import runner
from app.v4.models import FieldDisagreement, HLRRequirement
from app.v4.reference_integration import attachments as att
from app.v4.reference_integration import resolution, store, units
from app.v4.reference_integration.options import normalize_reference_options
from reference_tests.b import test_aggregate_gate as agg
from reference_tests.b import test_failure_cancel_resume as fail_mod
from reference_tests.b import test_report_view as report_mod
from reference_tests.b.test_aggregate_gate import (
    _attrs,
    build_fixture,
    make_hlr_output,
    make_one_result,
    make_resolution,
    make_two_group_result,
    run_aggregate,
)


def _hlr(reqs):
    return make_hlr_output(reqs)


class CoverageLedgerReviewTests(unittest.TestCase):
    def test_multi_group_missing_expected_row_marks_gap_and_needs_review(self):
        hlr_out = _hlr([
            HLRRequirement(requirement_id="HLR-REQ0", content="需求零：多分组周期约束。")
        ])
        result = make_two_group_result(0, "HLR-REQ0", doc2="att-0")
        result["expected_row_keys"].append("att-0/Sheet1/99")
        fixture = build_fixture(hlr_out, make_resolution([result]))
        self.assertEqual(len(fixture.units), 2)
        for unit in fixture.units:
            self.assertEqual(unit.coverage_state["expected_rows"], 3)
            self.assertEqual(unit.coverage_state["unmatched_rows"], 1)
            self.assertFalse(unit.coverage_state["complete"])
            self.assertIn("MISSING_ROWS", unit.coverage_state["gap_codes"])

        merged = run_aggregate(fixture)
        coverage = merged.coverage["main:0"]
        self.assertEqual(coverage["expected_rows"], 3)
        self.assertEqual(coverage["processed_rows"], 2)
        self.assertEqual(coverage["unmatched_rows"], 1)
        self.assertFalse(coverage["complete"])
        self.assertIn("MISSING_ROWS", coverage["gap_codes"])
        consensus = merged.consensus_out.results[0]
        self.assertEqual(consensus.final_coverage_status, "needs_review")
        note = merged.reference_notes_by_req["main:0"]
        self.assertIn("MISSING_ROWS", note["gap_codes"])
        self.assertEqual(note["status"], "needs_review")

    def test_single_group_subset_of_expected_marks_missing_row(self):
        hlr_out = _hlr([
            HLRRequirement(requirement_id="HLR-001", content="需求：周期发送。")
        ])
        result = make_one_result("HLR-001", 0)
        result["expected_row_keys"].append("att-0/Sheet1/77")
        built = agg.build_units(hlr_out, make_resolution([result]))
        self.assertEqual(len(built), 1)
        ledger = built[0].coverage_state
        self.assertEqual(ledger["expected_rows"], 2)
        self.assertEqual(ledger["unmatched_rows"], 1)
        self.assertFalse(ledger["complete"])
        self.assertIn("MISSING_ROWS", ledger["gap_codes"])

        fixture = build_fixture(hlr_out, make_resolution([result]))
        merged = run_aggregate(fixture)
        self.assertEqual(
            merged.consensus_out.results[0].final_coverage_status, "needs_review"
        )
        self.assertIn("MISSING_ROWS", merged.reference_notes_by_req["main:0"]["gap_codes"])

    def test_cross_group_evidence_duplicates_and_out_of_scope_are_counted(self):
        hlr_out = _hlr([
            HLRRequirement(requirement_id="HLR-REQ0", content="需求零：重复行约束。")
        ])
        result = make_two_group_result(0, "HLR-REQ0", doc2="att-0")
        row1 = result["expected_row_keys"][0]
        row2 = result["expected_row_keys"][1]
        outside = "att-0/Sheet1/88"
        result["groups"][0]["row_keys"] = [row1, row1]
        result["groups"][1]["row_keys"] = [row2, row1, outside]
        dup_evidence = copy.deepcopy(result["evidence"][0])
        dup_evidence["evidence_id"] = "Edup"
        result["evidence"].append(dup_evidence)

        resolution_doc = make_resolution([result])
        coverage = resolution._build_coverage(resolution_doc)["requirements"]["main:0"]
        self.assertEqual(coverage["expected_rows"], 2)
        self.assertEqual(coverage["processed_rows"], 2)
        self.assertEqual(coverage["duplicate_row_keys"], 3)
        self.assertEqual(coverage["out_of_scope_rows"], 1)
        self.assertFalse(coverage["complete"])
        self.assertIn("DUPLICATE_ROW_KEY", coverage["gap_codes"])
        self.assertIn("OUT_OF_SCOPE_ROWS", coverage["gap_codes"])

        fixture = build_fixture(hlr_out, resolution_doc)
        for unit in fixture.units:
            ledger = unit.coverage_state
            self.assertEqual(ledger["duplicate_row_keys"], 3)
            self.assertEqual(ledger["out_of_scope_rows"], 1)
            self.assertFalse(ledger["complete"])
            self.assertIn("DUPLICATE_ROW_KEY", ledger["gap_codes"])
            self.assertIn("OUT_OF_SCOPE_ROWS", ledger["gap_codes"])
        merged = run_aggregate(fixture)
        merged_cov = merged.coverage["main:0"]
        self.assertEqual(merged_cov["duplicate_row_keys"], 3)
        self.assertEqual(merged_cov["out_of_scope_rows"], 1)
        self.assertFalse(merged_cov["complete"])
        self.assertIn("DUPLICATE_ROW_KEY", merged.reference_notes_by_req["main:0"]["gap_codes"])
        self.assertIn("OUT_OF_SCOPE_ROWS", merged.reference_notes_by_req["main:0"]["gap_codes"])


class ReportRestrictionReviewTests(unittest.TestCase):
    def test_report_disallowed_suppresses_model_narrative_in_outputs(self):
        reqs = [
            HLRRequirement(requirement_id="HLR-001", content="需求一受限。", source_file="x.docx"),
            HLRRequirement(requirement_id="HLR-002", content="需求二允许。", source_file="x.docx"),
        ]
        hlr_out = _hlr(reqs)
        resolution_doc = make_resolution([
            make_one_result("HLR-001", 0, doc_id="att-0"),
            make_one_result("HLR-002", 1, doc_id="att-1"),
        ])
        attachments = [
            _attrs("att-0", name="受限字典.xlsx", model=True, report=False),
            _attrs("att-1", name="公开字典.xlsx", model=True, report=True),
        ]
        fixture = build_fixture(
            hlr_out,
            resolution_doc,
            attachments=attachments,
            consensus_specs=[
                {
                    "status": "covered",
                    "agreement": "full",
                    "star": 4,
                    "confidence": 0.77,
                    "analysis": "SECRET_CONSENSUS_LLL",
                    "attrs": [{
                        "attribute": "Period",
                        "detail": "SECRET_ATTR_DDD",
                        "providers": ["deepseek"],
                    }],
                },
                {"status": "covered", "analysis": "ALLOWED_CONSENSUS_OK"},
            ],
        )
        for provider in ("deepseek", "minimax", "qwen"):
            raw = fixture.multi.results[0].judgments[provider]
            raw["analysis"] = "SECRET_MODEL_ANALYSIS_ZZZ"
            raw["inconsistent_points"] = ["SECRET_POINT_QQQ"]
            raw["missing_points"] = ["SECRET_MISSING_WWW"]
            raw["suggested_action"] = "SECRET_ACTION_EEE"
            raw["extra_unsafe"] = "SECRET_EXTRA_KEY_KKK"
        fixture.consensus.results[0].field_disagreements = [
            FieldDisagreement(
                field="Period",
                category="key",
                providers=["deepseek"],
                values=["SECRET_VALUE_VVV"],
                detail="SECRET_FIELD_FVV",
            )
        ]
        tokens = (
            "SECRET_MODEL_ANALYSIS_ZZZ",
            "SECRET_POINT_QQQ",
            "SECRET_MISSING_WWW",
            "SECRET_ACTION_EEE",
            "SECRET_EXTRA_KEY_KKK",
            "SECRET_CONSENSUS_LLL",
            "SECRET_ATTR_DDD",
            "SECRET_VALUE_VVV",
            "SECRET_FIELD_FVV",
        )
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            merged = run_aggregate(fixture)
            notes = report_mod.build_reference_notes(
                units=fixture.units,
                resolution=fixture.resolution,
                attachments=fixture.attachments,
                coverage=merged.coverage,
                merged_notes=merged.reference_notes_by_req,
            )
            restricted_judgments = json.dumps(
                merged.multi_out.results[0].judgments, ensure_ascii=False
            )
            allowed_judgments = json.dumps(
                merged.multi_out.results[1].judgments, ensure_ascii=False
            )
            restricted_consensus = merged.consensus_out.results[0]
            allowed_consensus = merged.consensus_out.results[1]
            with tempfile.TemporaryDirectory() as tmp:
                paths = report_mod._build_reports(Path(tmp), merged, notes)
                combined = report_mod._all_output_text(paths)
                notes_json = json.dumps(notes, ensure_ascii=False)
        self.assertIn("REPORT_DISALLOWED", restricted_judgments)
        self.assertIn("REPORT_DISALLOWED", restricted_consensus.final_analysis)
        self.assertEqual(restricted_consensus.inconsistent_attributes, [])
        self.assertEqual(restricted_consensus.field_disagreements, [])
        self.assertEqual(restricted_consensus.final_coverage_status, "covered")
        self.assertEqual(restricted_consensus.star_rating, 4)
        self.assertEqual(restricted_consensus.agreement_level, "full")
        self.assertAlmostEqual(restricted_consensus.confidence, 0.77)
        for provider in ("deepseek", "minimax", "qwen"):
            judgment = merged.multi_out.results[0].judgments[provider]
            self.assertEqual(judgment["coverage_status"], "covered")
            self.assertAlmostEqual(judgment["confidence"], 0.8)
            self.assertEqual(judgment["missing_points"], [])
            self.assertEqual(judgment["inconsistent_points"], [])
            self.assertEqual(judgment["suggested_action"], "")
            self.assertEqual(judgment["error_type"], "")
            self.assertNotIn("extra_unsafe", judgment)
        self.assertIn("ALLOWED_CONSENSUS_OK", allowed_consensus.final_analysis)
        self.assertIn("deepseek-unit1-分析", allowed_judgments)
        for token in tokens:
            self.assertNotIn(token, restricted_judgments)
            self.assertNotIn(token, json.dumps(restricted_consensus.model_dump(), ensure_ascii=False, default=str))
            self.assertNotIn(token, combined)
            self.assertNotIn(token, notes_json)
            self.assertNotIn(token, stdout.getvalue())
            self.assertNotIn(token, stderr.getvalue())
        self.assertIn("REPORT_DISALLOWED", combined)
        self.assertIn("需人工确认", combined)
        self.assertIn("REPORT_DISALLOWED", notes["main:0"]["gap_codes"])


class AttachmentPathReviewTests(unittest.TestCase):
    def test_tampered_out_of_root_attachment_is_filtered_before_parse(self):
        with tempfile.TemporaryDirectory() as root_tmp:
            base = Path(root_tmp)
            job_dir = base / "job"
            (job_dir / "output").mkdir(parents=True)
            outside = base / "secret_outside.xlsx"
            outside.write_bytes(b"OUTSIDE-SECRET-BYTES")
            main = job_dir / "main.docx"
            main.write_bytes(b"main")
            inside = job_dir / "ok.xlsx"
            inside.write_bytes(b"inside-bytes")
            opts = normalize_reference_options({"enabled": True})
            main_snap = att.build_main_snapshot(
                job_dir, main, reference_options=opts, enabled=True
            )
            outside_sha = hashlib.sha256(outside.read_bytes()).hexdigest()
            tampered = {
                "doc_id": "att-0",
                "name": "secret.xlsx",
                "path": "../secret_outside.xlsx",
                "service_path": "../secret_outside.xlsx",
                "size": outside.stat().st_size,
                "sha256": outside_sha,
                "selected": True,
                "model_allowed": True,
                "report_allowed": True,
                "security_level": "public",
                "supported": True,
                "normalization": "original",
                "normalization_error": None,
            }
            absolute = dict(
                tampered,
                doc_id="att-2",
                path=str(outside),
                service_path=str(outside),
            )
            valid_inside = {
                "doc_id": "att-1",
                "name": "ok.xlsx",
                "path": "ok.xlsx",
                "service_path": "ok.xlsx",
                "size": inside.stat().st_size,
                "sha256": hashlib.sha256(inside.read_bytes()).hexdigest(),
                "selected": True,
                "model_allowed": True,
                "report_allowed": True,
                "security_level": "public",
                "supported": True,
                "normalization": "original",
                "normalization_error": None,
            }
            self.assertEqual(
                att.approved_attachments_for_service(job_dir, [tampered], opts), []
            )
            self.assertEqual(
                att.approved_attachments_for_service(job_dir, [absolute], opts), []
            )
            approved = att.approved_attachments_for_service(
                job_dir, [tampered, absolute, valid_inside], opts
            )
            self.assertEqual([item["doc_id"] for item in approved], ["att-1"])
            self.assertEqual(Path(approved[0]["path"]), inside.resolve())

            effective, changed = resolution._effective_attachments(
                job_dir, [tampered, absolute, valid_inside]
            )
            self.assertTrue(changed)
            self.assertEqual([item["doc_id"] for item in effective], ["att-1"])
            for item in effective:
                self.assertNotIn("..", str(item.get("service_path")))

            service = fail_mod.StubReferenceService()
            with mock.patch.object(resolution, "_reference_service", return_value=service):
                resolution.run_reference_stage(
                    hlr_path=main,
                    profile={"profile_id": "ams", "version": "1"},
                    attachment_snapshots=[tampered, absolute],
                    main_snapshot=main_snap,
                    options=opts,
                    job_dir=job_dir,
                    job_id="job-path",
                    invoke=None,
                    check_cancel=lambda: None,
                )
            self.assertEqual(len(service.parse_calls), 1)
            passed = service.parse_calls[0]["attachments"]
            self.assertEqual(passed, [])


class AggregateAlignmentReviewTests(unittest.TestCase):
    def test_reordered_match_results_align_by_internal_key_and_preserve_order(self):
        reqs = [
            HLRRequirement(requirement_id="HLR-001", content="需求零：周期发送。", source_file="x.docx"),
            HLRRequirement(requirement_id="HLR-002", content="需求一：方向发送。", source_file="x.docx"),
        ]
        hlr_out = _hlr(reqs)
        resolution_doc = make_resolution([
            make_one_result("HLR-001", 0),
            make_two_group_result(1, "HLR-002", doc2="att-0"),
        ])
        fixture = build_fixture(hlr_out, resolution_doc)
        self.assertEqual(len(fixture.units), 3)
        fixture.match.results = list(reversed(fixture.match.results))
        merged = run_aggregate(fixture)
        self.assertEqual(
            [row.hlr_id for row in merged.match_output.results],
            ["HLR-001", "HLR-002"],
        )
        self.assertEqual(len(merged.cases), 2)
        self.assertEqual(len(merged.consensus_out.results), 2)
        self.assertEqual(set(merged.reference_notes_by_req), {"main:0", "main:1"})
        self.assertEqual(
            [row.match_type for row in merged.match_output.results],
            ["已匹配", "已匹配"],
        )

        bad_missing = copy.deepcopy(fixture.match)
        bad_missing.results[0] = bad_missing.results[0].model_copy(
            update={"internal_key": ""}
        )
        with self.assertRaises(resolution.ReferenceAdapterError) as ctx:
            run_aggregate(fixture._replace(match=bad_missing))
        self.assertEqual(ctx.exception.code, "resolution_schema_invalid")

        bad_duplicate = copy.deepcopy(fixture.match)
        dup_key = fixture.units[0].unit_key
        bad_duplicate.results[0] = bad_duplicate.results[0].model_copy(
            update={"internal_key": dup_key}
        )
        bad_duplicate.results[1] = bad_duplicate.results[1].model_copy(
            update={"internal_key": dup_key}
        )
        with self.assertRaises(resolution.ReferenceAdapterError) as ctx:
            run_aggregate(fixture._replace(match=bad_duplicate))
        self.assertEqual(ctx.exception.code, "resolution_schema_invalid")


class ResumeReuseReviewTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.job_dir = Path(self._tmp.name)
        (self.job_dir / "output").mkdir()
        self.output_dir = self.job_dir / "output"
        self.main = self.job_dir / "main.docx"
        self.main.write_bytes(b"main-document-bytes")
        self.att0 = self.job_dir / "dd_v21.xlsx"
        self.att0.write_bytes(b"attachment-0-bytes")
        self.att1 = self.job_dir / "dd_v10.xlsx"
        self.att1.write_bytes(b"attachment-1-bytes")
        self.options = normalize_reference_options({"enabled": True})
        self.service = fail_mod.StubReferenceService()
        self.snapshots = att.build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[
                {"path": self.att0.name, "name": "设备数据字典_V2.1.xlsx", "size": self.att0.stat().st_size},
                {"path": self.att1.name, "name": "设备数据字典_V1.0.xlsx", "size": self.att1.stat().st_size},
            ],
            option_items=[
                {"selected": True, "model_allowed": True, "report_allowed": True},
                {"selected": False, "model_allowed": False, "report_allowed": False},
            ],
            security_levels=["public", "public"],
            reference_options=self.options,
            enabled=True,
        )
        self.main_snapshot = att.build_main_snapshot(
            self.job_dir, self.main, reference_options=self.options, enabled=True
        )
        self.profile = {"profile_id": "ams", "version": "1"}

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, service=None, snapshots=None, main_snapshot="default"):
        service = service or self.service
        if main_snapshot == "default":
            main_snapshot = self.main_snapshot
        with mock.patch.object(resolution, "_reference_service", return_value=service):
            return resolution.run_reference_stage(
                hlr_path=self.main,
                profile=self.profile,
                attachment_snapshots=self.snapshots if snapshots is None else snapshots,
                main_snapshot=main_snapshot,
                options=self.options,
                job_dir=self.job_dir,
                job_id="job-reuse",
                invoke=None,
                check_cancel=lambda: None,
            )

    def test_external_attachment_change_reparses_once_then_reuses(self):
        first = self._run()
        self.assertFalse(first.reused_parse)
        self.att0.write_bytes(b"modified-attachment-0-bytes-longer")
        second = self._run(snapshots=self.snapshots)
        self.assertFalse(second.reused_parse)
        self.assertFalse(second.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 2)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertNotEqual(second.parse_fingerprint, first.parse_fingerprint)
        passed = self.service.parse_calls[1]["attachments"][0]
        self.assertEqual(
            passed["sha256"], hashlib.sha256(self.att0.read_bytes()).hexdigest()
        )
        third = self._run(snapshots=self.snapshots)
        self.assertTrue(third.reused_parse)
        self.assertTrue(third.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 2)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertEqual(third.parse_fingerprint, second.parse_fingerprint)

    def test_missing_selected_attachment_reuses_committed_artifacts(self):
        first = self._run()
        self.att0.unlink()
        second = self._run(snapshots=self.snapshots)
        self.assertTrue(second.reused_parse)
        self.assertTrue(second.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)
        self.assertEqual(second.parse_fingerprint, first.parse_fingerprint)

    def test_external_main_change_reparses_once_then_reuses(self):
        first = self._run()
        self.main.write_bytes(b"modified-main-document-bytes")
        second = self._run()
        self.assertFalse(second.reused_parse)
        self.assertEqual(len(self.service.parse_calls), 2)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertNotEqual(second.parse_fingerprint, first.parse_fingerprint)
        third = self._run()
        self.assertTrue(third.reused_parse)
        self.assertTrue(third.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 2)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertEqual(third.parse_fingerprint, second.parse_fingerprint)


class ResolveFailureStatsReviewTests(unittest.TestCase):
    def _env(self, tmpdir: Path):
        job_dir = tmpdir / "job"
        (job_dir / "output").mkdir(parents=True)
        main = job_dir / "main.docx"
        main.write_bytes(b"main")
        att0 = job_dir / "dd.xlsx"
        att0.write_bytes(b"attachment-0-bytes")
        opts = normalize_reference_options({"enabled": True})
        main_snap = att.build_main_snapshot(
            job_dir, main, reference_options=opts, enabled=True
        )

        def make_snaps(model=True, report=True):
            return att.build_attachment_snapshots(
                job_dir=job_dir,
                uploaded=[{
                    "path": "dd.xlsx",
                    "name": "设备数据字典_V2.1.xlsx",
                    "size": att0.stat().st_size,
                }],
                option_items=[{
                    "selected": True,
                    "model_allowed": model,
                    "report_allowed": report,
                }],
                security_levels=["public"],
                reference_options=opts,
                enabled=True,
            )

        def run(service, snapshots):
            with mock.patch.object(resolution, "_reference_service", return_value=service):
                return resolution.run_reference_stage(
                    hlr_path=main,
                    profile={"profile_id": "ams", "version": "1"},
                    attachment_snapshots=snapshots,
                    main_snapshot=main_snap,
                    options=opts,
                    job_dir=job_dir,
                    job_id="job-stats",
                    invoke=None,
                    check_cancel=lambda: None,
                )

        return job_dir, make_snaps, run

    def _stats(self, job_dir: Path) -> dict:
        return json.loads(
            (job_dir / "output" / "reference_statistics.json").read_text(encoding="utf-8")
        )

    def test_failed_or_cancelled_resolution_is_not_all_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, make_snaps, run = self._env(Path(tmp))
            service = fail_mod.StubReferenceService()
            service.fail_resolve = True
            with self.assertRaises(resolution.ReferenceAdapterError) as ctx:
                run(service, make_snaps())
            self.assertEqual(ctx.exception.code, "resolve_failed")
            self.assertEqual(str(ctx.exception), "resolve_failed")
            self.assertIsNone(ctx.exception.__cause__)
            stats = self._stats(job_dir)
            summary = stats["summary"]
            self.assertTrue(summary["enabled"])
            self.assertFalse(summary["all_verified"])
            self.assertGreaterEqual(summary["gap_count"], 1)
            self.assertIn("resolve_failed", summary["gap_reason_counts"])
            self.assertEqual(stats["errors"], ["resolve_failed"])
            self.assertNotIn("SECRET-raw-eval-value", json.dumps(stats, ensure_ascii=False))

        with tempfile.TemporaryDirectory() as tmp:
            job_dir, make_snaps, run = self._env(Path(tmp))
            service = fail_mod.StubReferenceService()
            service.cancel_resolve = True
            with self.assertRaises(JobCancelled):
                run(service, make_snaps())
            summary = self._stats(job_dir)["summary"]
            self.assertFalse(summary["all_verified"])
            self.assertGreaterEqual(summary["gap_count"], 1)
            self.assertIn("resolve_cancelled", summary["gap_reason_counts"])

    def test_statistics_counts_permission_and_coverage_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir, make_snaps, run = self._env(Path(tmp))
            service = fail_mod.StubReferenceService()
            run(service, make_snaps(model=False, report=True))
            summary = self._stats(job_dir)["summary"]
            self.assertFalse(summary["all_verified"])
            self.assertEqual(summary["resolved_count"], 0)
            self.assertGreaterEqual(summary["gap_count"], 1)
            self.assertIn("MODEL_DISALLOWED", summary["gap_reason_counts"])

        with tempfile.TemporaryDirectory() as tmp:
            job_dir, make_snaps, run = self._env(Path(tmp))
            service = fail_mod.StubReferenceService()
            run(service, make_snaps(model=True, report=False))
            summary = self._stats(job_dir)["summary"]
            self.assertFalse(summary["all_verified"])
            self.assertEqual(summary["resolved_count"], 0)
            self.assertIn("REPORT_DISALLOWED", summary["gap_reason_counts"])

        with tempfile.TemporaryDirectory() as tmp:
            job_dir, make_snaps, run = self._env(Path(tmp))
            service = fail_mod.StubReferenceService()

            def factory():
                result = fail_mod.make_resolved_result()
                result["expected_row_keys"] = [
                    "att-0/状态发送/18",
                    "att-0/状态发送/99",
                ]
                return fail_mod.make_resolution([result])

            service.resolution_factory = factory
            run(service, make_snaps())
            summary = self._stats(job_dir)["summary"]
            self.assertFalse(summary["all_verified"])
            self.assertIn("MISSING_ROWS", summary["gap_reason_counts"])

    def test_resolve_exception_does_not_leak_raw_message_into_job_or_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job"
            input_dir = job_dir / "input"
            input_dir.mkdir(parents=True)
            hlr = input_dir / "hlr.docx"
            hlr.write_bytes(b"main-bytes")
            pub = input_dir / "pub.xlsx"
            pub.write_bytes(b"pub-bytes")
            att_file = input_dir / "dict.xlsx"
            att_file.write_bytes(b"dict-bytes")
            opts = normalize_reference_options({"enabled": True})
            snaps = att.build_attachment_snapshots(
                job_dir=job_dir,
                uploaded=[{"path": "input/dict.xlsx", "name": "dict.xlsx", "size": 10}],
                option_items=[{"selected": True, "model_allowed": True, "report_allowed": True}],
                security_levels=["public"],
                reference_options=opts,
                enabled=True,
            )
            main_snapshot = att.build_main_snapshot(
                job_dir, hlr, reference_options=opts, enabled=True
            )
            job = Job(task_type="correctness", owner_id="1", owner_username="u")
            job.job_id = "job-secret"
            job.set_dir(
                job_dir,
                {
                    "hlr_path": "input/hlr.docx",
                    "publisher_path": "input/pub.xlsx",
                    "reference_options": opts,
                    "reference_main": main_snapshot,
                    "attachment_files": snaps,
                },
            )
            service = fail_mod.StubReferenceService()
            service.fail_resolve = True

            def reference_only_pipeline(**kwargs):
                resolution.run_reference_stage(
                    hlr_path=Path(kwargs["hlr"]),
                    profile=kwargs["profile"],
                    attachment_snapshots=kwargs.get("attachment_snapshots"),
                    main_snapshot=kwargs.get("main_snapshot"),
                    options=kwargs["reference_options"],
                    job_dir=job_dir,
                    output_dir=kwargs["output_dir"],
                    job_id=job.job_id,
                    invoke=None,
                    check_cancel=lambda: None,
                )
                raise AssertionError("unreachable")

            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(
                runner, "run_reverse_pipeline", reference_only_pipeline
            ), mock.patch.object(
                resolution, "_reference_service", return_value=service
            ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                runner.run_v4_pipeline_thread(
                    job=job,
                    job_dir=job_dir,
                    hlr_path=hlr,
                    publisher_path=pub,
                    subscriber_path=None,
                    trace_dir=None,
                    judge_providers=[],
                    use_mock_llm=True,
                    controller_profile="ams",
                    no_refine=True,
                    reference_options=opts,
                    attachment_snapshots=snaps,
                    main_snapshot=main_snapshot,
                )
            self.assertEqual(job.status, JobStatus.FAILED)
            secret = "SECRET-raw-eval-value"
            manifest_text = (job_dir / "job.json").read_text(encoding="utf-8")
            artifacts_text = "\n".join(
                path.read_text(encoding="utf-8")
                for path in (job_dir / "output").glob("reference_*.json")
            )
            surfaces = [
                json.dumps(job.error, ensure_ascii=False, default=str),
                str(job.message),
                json.dumps(job.result, ensure_ascii=False, default=str),
                manifest_text,
                artifacts_text,
                stdout.getvalue(),
                stderr.getvalue(),
            ]
            for text in surfaces:
                self.assertNotIn(secret, text)
            self.assertIn("resolve_failed", str(job.message))
            self.assertIn("ReferenceAdapterError: resolve_failed", job.result["errors"])


if __name__ == "__main__":
    unittest.main()
