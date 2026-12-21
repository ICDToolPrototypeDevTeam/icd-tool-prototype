# -*- coding: utf-8 -*-
"""B-P0-6: safe reference summary wiring across pipeline/runner/API/frontend."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.api.v4 import jobs, runner
from app.job_manager import Job, JobStatus
from app.v4.models import PipelineResult
from app.v4.reference_integration.report_view import build_safe_reference_summary


FINAL_SUMMARY = {
    "enabled": True,
    "affected_count": 2,
    "resolved_count": 1,
    "gap_count": 1,
    "critical_unresolved_count": 1,
    "gap_reason_counts": {"MODEL_DISALLOWED": 1, "UNMATCHED_UNIT": 1},
    "all_verified": False,
}


class SafeSummaryTests(unittest.TestCase):
    def test_top_level_config_can_enable_summary_with_empty_or_final_notes(self):
        empty = build_safe_reference_summary({"enabled": True}, None)
        self.assertEqual(
            empty,
            {
                "enabled": True,
                "affected_count": 0,
                "resolved_count": 0,
                "gap_count": 0,
                "critical_unresolved_count": 0,
                "gap_reason_counts": {},
                "all_verified": True,
            },
        )
        # C01: enabled with no reference notes still yields the zero-count
        # summary contract (field is kept; frontend hides the zero-count line).
        self.assertEqual(build_safe_reference_summary({"enabled": True}, {}), empty)
        self.assertEqual(build_safe_reference_summary({"summary": {"enabled": True}}, {}), empty)
        self.assertEqual(
            build_safe_reference_summary(
                {
                    "enabled": True,
                    "affected_count": 0,
                    "resolved_count": 0,
                    "gap_count": 0,
                    "critical_unresolved_count": 0,
                    "gap_reason_counts": {},
                    "all_verified": True,
                },
                {},
            ),
            empty,
        )

        notes = {
            "main:0": {
                "resolved": True,
                "has_gap": False,
                "critical_unresolved": False,
                "gap_codes": [],
            },
            "main:1": {
                "resolved": False,
                "has_gap": True,
                "critical_unresolved": True,
                "gap_codes": [
                    "MODEL_DISALLOWED",
                    "REPORT_DISALLOWED",
                    "RESOLVED",
                ],
                "raw_value": "CONFIDENTIAL_VALUE_SHOULD_NOT_LEAK",
            },
        }
        summary = build_safe_reference_summary({"enabled": True}, notes)
        self.assertEqual(summary["enabled"], True)
        self.assertEqual(summary["affected_count"], 2)
        self.assertEqual(summary["resolved_count"], 1)
        self.assertEqual(summary["gap_count"], 1)
        self.assertEqual(summary["critical_unresolved_count"], 1)
        self.assertEqual(
            summary["gap_reason_counts"],
            {"MODEL_DISALLOWED": 1, "REPORT_DISALLOWED": 1},
        )
        self.assertFalse(summary["all_verified"])
        self.assertNotIn("CONFIDENTIAL_VALUE_SHOULD_NOT_LEAK", json.dumps(summary))
        self.assertEqual(
            set(summary),
            {
                "enabled",
                "affected_count",
                "resolved_count",
                "gap_count",
                "critical_unresolved_count",
                "gap_reason_counts",
                "all_verified",
            },
        )


class RunnerSummaryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.job_dir = self.root / "job"
        self.output_dir = self.job_dir / "output"
        self.output_dir.mkdir(parents=True)
        self.job = Job(task_type="correctness", owner_id="1", owner_username="u")
        self.job.set_dir(self.job_dir, {})

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, fake_pipeline, *, enabled: bool, job: Job | None = None):
        target = job or self.job
        kwargs = {}
        if enabled:
            kwargs["reference_options"] = {"enabled": True}
            kwargs["attachment_snapshots"] = []
            kwargs["main_snapshot"] = None
        with mock.patch.object(runner, "run_reverse_pipeline", fake_pipeline):
            runner.run_v4_pipeline_thread(
                job=target,
                job_dir=target.job_dir,
                hlr_path=self.job_dir / "input" / "hlr.docx",
                publisher_path=None,
                subscriber_path=None,
                trace_dir=None,
                judge_providers=[],
                use_mock_llm=True,
                controller_profile="ams",
                no_refine=True,
                hlr_schema=None,
                **kwargs,
            )

    def test_runner_prefers_pipeline_final_summary_and_omits_when_disabled(self):
        # Stale resolution-stage statistics must not override the final gate summary.
        (self.output_dir / "reference_statistics.json").write_text(
            json.dumps(
                {
                    "schema_version": "1",
                    "summary": {
                        "enabled": True,
                        "affected_count": 1,
                        "resolved_count": 1,
                        "gap_count": 0,
                        "critical_unresolved_count": 0,
                        "gap_reason_counts": {},
                        "all_verified": True,
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        def fake_enabled(**kwargs):
            return PipelineResult(
                eoicd_count=1,
                hlr_count=1,
                match_count=1,
                judged_count=1,
                reference_summary=dict(FINAL_SUMMARY),
            )

        self._run(fake_enabled, enabled=True)
        self.assertEqual(self.job.status, JobStatus.COMPLETED)
        self.assertEqual(self.job.result["reference_summary"], FINAL_SUMMARY)
        self.assertNotIn("CONFIDENTIAL", json.dumps(self.job.result, ensure_ascii=False))
        manifest = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["result"]["reference_summary"], FINAL_SUMMARY)

        # Disabled path: legacy result shape unchanged, even if a stray statistics
        # artifact exists on disk.
        disabled_dir = self.root / "disabled"
        (disabled_dir / "output").mkdir(parents=True)
        disabled_job = Job(task_type="correctness", owner_id="1", owner_username="u")
        disabled_job.set_dir(disabled_dir, {})
        (disabled_dir / "output" / "reference_statistics.json").write_text(
            json.dumps({"summary": {"enabled": True, "gap_count": 1}}),
            encoding="utf-8",
        )

        def fake_disabled(**kwargs):
            return PipelineResult(eoicd_count=1, hlr_count=1)

        self._run(fake_disabled, enabled=False, job=disabled_job)
        self.assertEqual(disabled_job.status, JobStatus.COMPLETED)
        self.assertNotIn("reference_summary", disabled_job.result)

    def test_runner_falls_back_to_sanitized_statistics_when_pipeline_omits_field(self):
        (self.output_dir / "reference_statistics.json").write_text(
            json.dumps(
                {
                    "schema_version": "1",
                    "summary": {
                        "enabled": True,
                        "affected_count": 2,
                        "resolved_count": 1,
                        "gap_count": 1,
                        "critical_unresolved_count": 1,
                        "gap_reason_counts": {"MODEL_DISALLOWED": 1},
                        "all_verified": False,
                    },
                    "raw_value": "CONFIDENTIAL_VALUE",
                    "path": "input/secret.xlsx",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        def fake_no_summary(**kwargs):
            return PipelineResult(eoicd_count=1, hlr_count=1)

        self._run(fake_no_summary, enabled=True)
        summary = self.job.result["reference_summary"]
        self.assertEqual(summary["enabled"], True)
        self.assertEqual(summary["gap_count"], 1)
        self.assertEqual(summary["gap_reason_counts"], {"MODEL_DISALLOWED": 1})
        self.assertNotIn("CONFIDENTIAL_VALUE", json.dumps(summary))
        self.assertNotIn("secret.xlsx", json.dumps(summary))


class JobsSummaryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.job_dir = self.root / "job"
        self.output_dir = self.job_dir / "output"
        self.output_dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _make_job(self, result: dict, params: dict | None = None) -> Job:
        job = Job(task_type="correctness", owner_id="1", owner_username="u")
        job.job_id = "job-summary-test"
        job.status = JobStatus.COMPLETED
        job.result = result
        job.set_dir(self.job_dir, params or {})
        return job

    def test_reverse_result_passes_sanitized_summary_and_restores_from_manifest_or_stats(self):
        job = self._make_job(
            {
                "hlr_count": 1,
                "reference_summary": {
                    **FINAL_SUMMARY,
                    "raw_value": "CONFIDENTIAL_VALUE",
                    "path": "input/secret.xlsx",
                },
            },
            {"reference_options": {"enabled": True}},
        )
        response = jobs._reverse_result(job, self.output_dir)
        self.assertEqual(response.reference_summary, FINAL_SUMMARY)
        self.assertNotIn("CONFIDENTIAL_VALUE", json.dumps(response.reference_summary))
        self.assertNotIn("secret.xlsx", json.dumps(response.reference_summary))

        manifest = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        restored = Job.from_manifest(manifest, self.job_dir)
        response_restored = jobs._reverse_result(restored, self.output_dir)
        self.assertEqual(response_restored.reference_summary, FINAL_SUMMARY)

        # Legacy/incomplete result without inline summary can recover safe counts
        # from the persisted statistics file for reference-enabled jobs only.
        (self.output_dir / "reference_statistics.json").write_text(
            json.dumps(
                {
                    "schema_version": "1",
                    "summary": {
                        "enabled": True,
                        "affected_count": 2,
                        "resolved_count": 0,
                        "gap_count": 2,
                        "critical_unresolved_count": 1,
                        "gap_reason_counts": {"UNMATCHED_UNIT": 2},
                        "all_verified": False,
                    },
                    "raw_value": "CONFIDENTIAL_VALUE",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        fallback_job = self._make_job(
            {"hlr_count": 1},
            {"reference_options": {"enabled": True}},
        )
        fallback = jobs._reverse_result(fallback_job, self.output_dir)
        self.assertEqual(fallback.reference_summary["enabled"], True)
        self.assertEqual(fallback.reference_summary["gap_count"], 2)
        self.assertEqual(
            fallback.reference_summary["gap_reason_counts"],
            {"UNMATCHED_UNIT": 2},
        )
        self.assertNotIn(
            "CONFIDENTIAL_VALUE", json.dumps(fallback.reference_summary)
        )

        # Old job or reference-disabled job stays None; no stray file is read.
        old_job = self._make_job({"hlr_count": 1}, {})
        old_response = jobs._reverse_result(old_job, self.output_dir)
        self.assertIsNone(old_response.reference_summary)


class FrontendZeroCountSummaryTests(unittest.TestCase):
    def test_zero_count_reference_summary_line_is_hidden_but_field_kept(self):
        root = Path(__file__).resolve().parents[3]
        view = (
            root / "frontend" / "src" / "components" / "CorrectnessResultView.tsx"
        ).read_text(encoding="utf-8")
        self.assertRegex(
            view,
            r"\{refSummary\?\.enabled\s*&&\s*\(refSummary\.affected_count \?\? 0\)\s*>\s*0\s*&&\s*\(",
        )
        self.assertIn("引用解析增强", view)
        types = (root / "frontend" / "src" / "types.ts").read_text(encoding="utf-8")
        self.assertIn("reference_summary?:", types)

    def test_upload_page_auto_enables_reference_and_rejects_pdf(self):
        """支撑材料默认全部参与引用解析，不再要求用户逐项勾选。"""
        root = Path(__file__).resolve().parents[3]
        page = (
            root / "frontend" / "src" / "pages" / "CorrectnessPage.tsx"
        ).read_text(encoding="utf-8")
        upload = (
            root / "frontend" / "src" / "components" / "CorrectnessFileUpload.tsx"
        ).read_text(encoding="utf-8")
        self.assertNotIn("referenceEnabled", page)
        self.assertNotIn("启用引用解析增强", upload)
        self.assertNotIn("参与引用分析", upload)
        self.assertNotIn("允许发送模型", upload)
        self.assertNotIn("允许在报告中展示", upload)
        self.assertIn("reference_options", page)
        self.assertRegex(page, r"enabled\s*:\s*true")
        self.assertIn("selected: true", page)
        self.assertIn("model_allowed: true", page)
        self.assertIn("report_allowed: true", page)
        self.assertIn("'.docx,.xlsx'", upload)
        self.assertIn("lower.endsWith('.docx') || lower.endsWith('.xlsx')", upload)


if __name__ == "__main__":
    unittest.main()
