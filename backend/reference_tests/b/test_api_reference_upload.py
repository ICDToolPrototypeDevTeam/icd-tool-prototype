# -*- coding: utf-8 -*-
"""B-P0-2: upload form, attachment permissions and runner manifest tests."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import HTTPException
from starlette.datastructures import UploadFile

from app.api.v4 import coverage, history, runner
from app.job_manager import Job, JobStatus


def _upload(filename: str, content: bytes = b"payload") -> UploadFile:
    return UploadFile(filename=filename, file=io.BytesIO(content))


def _write_backslash_zip(path: Path, entry: str, body: bytes = b"ok") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    slash_name = entry.replace("\\", "/")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(slash_name, body)
    raw = path.read_bytes().replace(
        slash_name.encode("ascii"), slash_name.replace("/", "\\").encode("ascii")
    )
    path.write_bytes(raw)


def _write_standard_zip(path: Path, entry: str, body: bytes = b"ok") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(entry, body)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _RouteHarness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.captured: list[dict] = []
        self.detect_calls: list[Path] = []

        def _capture(**kwargs):
            self.captured.append(kwargs)

        def _detect(path):
            self.detect_calls.append(path)
            return "ams"

        patchers = [
            mock.patch.object(coverage, "get_output_root", lambda: self.root),
            mock.patch.object(coverage, "ensure_can_submit", lambda *a, **k: None),
            mock.patch.object(
                coverage, "submission_slot", lambda *a, **k: contextlib.nullcontext()
            ),
            mock.patch.object(coverage, "launch_v4_pipeline", _capture),
            mock.patch.object(coverage, "record_event", lambda **k: None),
            mock.patch.object(coverage, "_detect_system_type", _detect),
        ]
        self._patchers = patchers
        for p in patchers:
            p.start()

    async def asyncTearDown(self):
        for p in reversed(self._patchers):
            p.stop()
        self._tmp.cleanup()

    def _task_dirs(self) -> list[Path]:
        v4 = self.root / "v4"
        if not v4.is_dir():
            return []
        return list(v4.iterdir())

    async def _call(self, **overrides):
        base = dict(
            hlr_word_file=_upload("HLR.docx", b"hlr"),
            eoicd_publisher_file=None,
            eoicd_subscriber_file=_upload("Data.xlsx", b"sub"),
            traceability_files=[],
            attachment_files=[],
            use_mock_llm=None,
            judge_providers=["deepseek"],
            enable_traceability_prefilter=False,
            controller_profile=None,
            no_refine=False,
            hlr_schema=None,
            hlr_word_file_security_level="public",
            eoicd_publisher_file_security_level="",
            eoicd_subscriber_file_security_level="public",
            traceability_files_security_levels=[],
            attachment_files_security_levels=[],
            reference_options=None,
            attachment_files_options=None,
            user=SimpleNamespace(id=1, email="tester@example.com"),
            request=None,
        )
        base.update(overrides)
        return await coverage.coverage_analysis(**base)


class ReferenceUploadApiTests(_RouteHarness):
    async def test_old_form_keeps_archive_only_shape_and_no_reference_artifacts(self):
        await self._call(
            attachment_files=[_upload("legacy.xlsx", b"legacy-bytes")],
            attachment_files_security_levels=["public"],
        )
        self.assertEqual(len(self.captured), 1)
        kwargs = self.captured[0]
        self.assertEqual(kwargs["controller_profile"], "ams")
        self.assertTrue(self.detect_calls, "old form still auto-detects profile")
        self.assertIsNone(kwargs["reference_options"])
        self.assertIsNone(kwargs.get("main_snapshot"))
        records = kwargs["attachment_files"]
        self.assertEqual(len(records), 1)
        self.assertEqual(set(records[0].keys()), {"path", "name", "size"})
        job_dir = kwargs["job_dir"]
        self.assertFalse(list(job_dir.rglob("_normalized")), "old form must not normalize")

    async def test_permission_alignment_and_out_of_range_rejected(self):
        att = [_upload("a.xlsx", b"a")]
        bad_payloads = [
            json.dumps([]),
            json.dumps([{"selected": False}, {"selected": False}]),
            json.dumps([{"selected": "true"}]),
            json.dumps([{"selected": 1}]),
            json.dumps([{"selected": True, "unknown_key": False}]),
            json.dumps([{"index": 0, "selected": True}]),
            "{not json",
            json.dumps({"selected": True}),
        ]
        for raw in bad_payloads:
            with self.subTest(raw=raw):
                with self.assertRaises(HTTPException) as ctx:
                    await self._call(
                        attachment_files=att,
                        attachment_files_security_levels=["public"],
                        reference_options=json.dumps({"enabled": True}),
                        attachment_files_options=raw,
                        controller_profile="ams",
                    )
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertEqual(self._task_dirs(), [])
                self.captured.clear()

        bad_refs = [
            "{bad",
            json.dumps({"unknown": True}),
            json.dumps({"enabled": "true"}),
            json.dumps({"enabled": True, "max_reference_depth": 0}),
            json.dumps({"enabled": True, "enable_semantic_search": True}),
            json.dumps({"enabled": True, "preserve_original_content": False}),
        ]
        for raw in bad_refs:
            with self.subTest(raw=raw):
                with self.assertRaises(HTTPException) as ctx:
                    await self._call(reference_options=raw, controller_profile="ams")
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertEqual(self._task_dirs(), [])
                self.captured.clear()

    async def test_duplicate_names_receive_stable_distinct_doc_ids(self):
        with mock.patch.object(
            coverage, "_detect_system_type", side_effect=AssertionError("preflight must be skipped")
        ):
            await self._call(
                attachment_files=[
                    _upload("设备数据字典.xlsx", b"first"),
                    _upload("设备数据字典.xlsx", b"second"),
                ],
                attachment_files_security_levels=["public", "public"],
                reference_options=json.dumps({"enabled": True}),
                attachment_files_options=json.dumps([
                    {"selected": True, "model_allowed": True, "report_allowed": True},
                    {"selected": True, "model_allowed": True, "report_allowed": True},
                ]),
                controller_profile="ams",
            )
        self.assertEqual(len(self.captured), 1)
        snaps = self.captured[0]["attachment_files"]
        self.assertEqual([s["doc_id"] for s in snaps], ["att-0", "att-1"])
        self.assertEqual([s["name"] for s in snaps], ["设备数据字典.xlsx", "设备数据字典.xlsx"])
        self.assertNotEqual(snaps[0]["path"], snaps[1]["path"])
        self.assertNotEqual(snaps[0]["sha256"], snaps[1]["sha256"])
        self.assertEqual(snaps[0]["sha256"], hashlib.sha256(b"first").hexdigest())
        self.assertEqual(snaps[1]["sha256"], hashlib.sha256(b"second").hexdigest())
        main = self.captured[0]["main_snapshot"]
        self.assertEqual(main["doc_id"], "main")
        self.assertEqual(main["sha256"], hashlib.sha256(b"hlr").hexdigest())

    async def test_selected_false_forces_subsidiary_permissions_and_only_selected_passed(self):
        with mock.patch.object(
            coverage, "_detect_system_type", side_effect=AssertionError("skip preflight")
        ):
            await self._call(
                attachment_files=[_upload("archive.xlsx", b"archive"), _upload("selected.xlsx", b"selected")],
                attachment_files_security_levels=["public", "commercial_secret"],
                reference_options=json.dumps({"enabled": True}),
                attachment_files_options=json.dumps([
                    {"selected": False, "model_allowed": True, "report_allowed": True},
                    {"selected": True, "model_allowed": False, "report_allowed": True},
                ]),
                controller_profile="ams",
            )
        snapshots = self.captured[0]["attachment_files"]
        self.assertFalse(snapshots[0]["selected"])
        self.assertFalse(snapshots[0]["model_allowed"])
        self.assertFalse(snapshots[0]["report_allowed"])
        self.assertIsNone(snapshots[0]["sha256"])
        self.assertFalse(snapshots[1]["model_allowed"])
        self.assertTrue(snapshots[1]["report_allowed"])
        from app.v4.reference_integration.attachments import approved_attachments_for_service
        from app.v4.reference_integration.options import normalize_reference_options

        approved = approved_attachments_for_service(
            self.captured[0]["job_dir"],
            snapshots,
            normalize_reference_options({"enabled": True}),
        )
        self.assertEqual([a["doc_id"] for a in approved], ["att-1"])

    async def test_enabled_requires_explicit_profile_and_skips_upload_preflight(self):
        for profile in (None, "fsecu", "unknown"):
            with self.subTest(profile=profile):
                with mock.patch.object(
                    coverage, "_detect_system_type", side_effect=AssertionError("no preflight")
                ):
                    with self.assertRaises(HTTPException) as ctx:
                        await self._call(
                            reference_options=json.dumps({"enabled": True}),
                            controller_profile=profile,
                        )
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertEqual(self._task_dirs(), [])
                self.captured.clear()

        with mock.patch.object(
            coverage, "_detect_system_type", side_effect=AssertionError("no preflight")
        ):
            await self._call(
                reference_options=json.dumps({"enabled": True}),
                controller_profile="ams",
            )
        self.assertEqual(len(self.captured), 1)
        self.assertEqual(self.captured[0]["controller_profile"], "ams")

    async def test_supported_attachment_normalized_sha_and_unsupported_pdf_rejected(self):
        # Prepare upload bytes in memory before calling the async route.
        xlsx_buf = io.BytesIO()
        with zipfile.ZipFile(xlsx_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("xl/workbook.xml", "sheet")
        xlsx_bytes = xlsx_buf.getvalue().replace(
            b"xl/workbook.xml", b"xl\\workbook.xml"
        )
        pdf_bytes = b"%PDF-1.4 fake"
        with mock.patch.object(
            coverage, "_detect_system_type", side_effect=AssertionError("skip preflight")
        ):
            await self._call(
                attachment_files=[_upload("字典.xlsx", xlsx_bytes)],
                attachment_files_security_levels=["public"],
                reference_options=json.dumps({"enabled": True}),
                attachment_files_options=json.dumps([
                    {"selected": True, "model_allowed": True, "report_allowed": True},
                ]),
                controller_profile="ams",
            )
        kwargs = self.captured[0]
        job_dir: Path = kwargs["job_dir"]
        snaps = kwargs["attachment_files"]
        first = snaps[0]
        self.assertEqual(first["normalization"], "normalized")
        self.assertTrue(first["supported"])
        normalized = job_dir / first["service_path"]
        self.assertTrue(normalized.is_file())
        self.assertIn("_normalized", first["service_path"])
        self.assertEqual(first["sha256"], _sha256(normalized))
        self.assertNotEqual(first["sha256"], hashlib.sha256(xlsx_bytes).hexdigest())
        self.assertTrue((job_dir / first["path"]).is_file())

        # PDF 等非 Word/Excel 附件在上传阶段直接拒绝，不创建新的任务目录。
        self.captured.clear()
        dirs_before = self._task_dirs()
        for filename in ("说明.pdf", "旧格式.doc", "无扩展名"):
            with self.subTest(filename=filename):
                with mock.patch.object(
                    coverage,
                    "_detect_system_type",
                    side_effect=AssertionError("skip preflight"),
                ):
                    with self.assertRaises(HTTPException) as ctx:
                        await self._call(
                            attachment_files=[_upload(filename, pdf_bytes)],
                            attachment_files_security_levels=["public"],
                            reference_options=json.dumps({"enabled": True}),
                            attachment_files_options=json.dumps([
                                {"selected": True, "model_allowed": True, "report_allowed": True},
                            ]),
                            controller_profile="ams",
                        )
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertIn("attachment_files extension", ctx.exception.detail)
                self.assertEqual(self._task_dirs(), dirs_before)
                self.captured.clear()

    async def test_enabled_false_with_explicit_permission_true_rejected(self):
        for key in ("selected", "model_allowed", "report_allowed"):
            item = {"selected": False, "model_allowed": False, "report_allowed": False}
            item[key] = True
            with self.subTest(key=key):
                with self.assertRaises(HTTPException) as ctx:
                    await self._call(
                        attachment_files=[_upload("a.xlsx", b"a")],
                        attachment_files_security_levels=["public"],
                        reference_options=json.dumps({"enabled": False}),
                        attachment_files_options=json.dumps([item]),
                        controller_profile="ams",
                    )
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertEqual(self._task_dirs(), [])
                self.captured.clear()


class RunnerManifestTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.job_dir = self.root / "job"
        self.input_dir = self.job_dir / "input"
        self.input_dir.mkdir(parents=True)
        self.hlr = self.input_dir / "hlr.docx"
        self.hlr.write_bytes(b"hlr")
        self.pub = self.input_dir / "pub.xlsx"
        self.pub.write_bytes(b"pub")
        self.output_dir = self.job_dir / "output"
        self.output_dir.mkdir(parents=True)
        self.job = Job(task_type="correctness", owner_id="1", owner_username="u")

    def tearDown(self):
        self._tmp.cleanup()

    def _options(self):
        return {
            "enabled": True,
            "same_document": True,
            "cross_document": True,
            "enable_rule_detection": True,
            "enable_llm_detection": True,
            "enable_semantic_search": False,
            "max_reference_depth": 3,
            "max_candidate_blocks": 10,
            "enable_evidence_validation": True,
            "preserve_original_content": True,
        }

    def _snapshots(self):
        return [{
            "doc_id": "att-0",
            "index": 0,
            "name": "dict.xlsx",
            "path": "input/attachment/dict.xlsx",
            "service_path": "input/attachment/dict.xlsx",
            "size": 3,
            "sha256": "a" * 64,
            "security_level": "public",
            "selected": True,
            "model_allowed": True,
            "report_allowed": False,
            "supported": True,
            "normalization": "original",
            "normalization_error": None,
        }]

    def _main_snapshot(self):
        return {
            "doc_id": "main",
            "name": "hlr.docx",
            "path": "input/hlr.docx",
            "service_path": "input/hlr.docx",
            "size": 3,
            "sha256": "b" * 64,
            "normalization": "original",
            "normalization_error": None,
        }

    def test_runner_manifest_roundtrip_inline_and_build_kwargs(self):
        submitted: list = []

        def _fake_submit(job, fn):
            submitted.append((job, fn))

        with mock.patch.object(runner.job_scheduler, "submit", _fake_submit), \
             mock.patch.object(runner.execution_config, "use_celery", lambda: False):
            runner.launch_v4_pipeline(
                job=self.job,
                job_dir=self.job_dir,
                hlr_path=self.hlr,
                publisher_path=self.pub,
                subscriber_path=None,
                trace_dir=None,
                judge_providers=["deepseek"],
                use_mock_llm=None,
                controller_profile="ams",
                attachment_files=self._snapshots(),
                reference_options=self._options(),
                main_snapshot=self._main_snapshot(),
            )
        self.assertEqual(len(submitted), 1)
        partial = submitted[0][1]
        self.assertEqual(partial.keywords["reference_options"], self._options())
        self.assertEqual(partial.keywords["attachment_snapshots"], self._snapshots())
        self.assertEqual(partial.keywords["main_snapshot"], self._main_snapshot())

        manifest = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        params = manifest["params"]
        self.assertEqual(params["reference_options"], self._options())
        self.assertEqual(params["reference_main"], self._main_snapshot())
        self.assertEqual(params["attachment_files"], self._snapshots())

        kwargs = runner.build_reverse_run_kwargs(self.job, self.job_dir)
        self.assertEqual(kwargs["reference_options"], self._options())
        self.assertEqual(kwargs["attachment_snapshots"], self._snapshots())
        self.assertEqual(kwargs["main_snapshot"], self._main_snapshot())
        self.assertEqual(kwargs["controller_profile"], "ams")

        # Recovery keeps the original options/snapshots (no overwrite to defaults).
        submitted.clear()
        self.job.status = JobStatus.INTERRUPTED
        with mock.patch.object(runner.job_scheduler, "submit", _fake_submit), \
             mock.patch.object(runner.execution_config, "use_celery", lambda: False):
            runner.relaunch_from_manifest(self.job, self.job_dir)
        self.assertEqual(len(submitted), 1)
        recovered = submitted[0][1]
        self.assertEqual(recovered.keywords["reference_options"], self._options())
        self.assertEqual(recovered.keywords["attachment_snapshots"], self._snapshots())
        self.assertEqual(recovered.keywords["main_snapshot"], self._main_snapshot())

    def test_old_manifest_omits_new_keys_and_keeps_old_attachment_shape(self):
        old_records = [{"path": "input/attachment/a.xlsx", "name": "a.xlsx", "size": 1}]
        with mock.patch.object(runner.job_scheduler, "submit", lambda *a: None), \
             mock.patch.object(runner.execution_config, "use_celery", lambda: False):
            runner.launch_v4_pipeline(
                job=self.job,
                job_dir=self.job_dir,
                hlr_path=self.hlr,
                publisher_path=self.pub,
                subscriber_path=None,
                trace_dir=None,
                judge_providers=["deepseek"],
                use_mock_llm=None,
                controller_profile="ams",
                attachment_files=old_records,
            )
        params = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))["params"]
        self.assertNotIn("reference_options", params)
        self.assertNotIn("reference_main", params)
        self.assertEqual(params["attachment_files"], old_records)
        kwargs = runner.build_reverse_run_kwargs(self.job, self.job_dir)
        self.assertIsNone(kwargs["reference_options"])
        self.assertIsNone(kwargs["attachment_snapshots"])
        self.assertIsNone(kwargs["main_snapshot"])

    def test_reuse_parse_inputs_when_reference_enabled_only_reuses_eoicd_json(self):
        eoicd_json = self.output_dir / "eoicd_requirements.json"
        hlr_json = self.output_dir / "hlr_requirements.json"
        eoicd_json.write_text("{}", encoding="utf-8")
        hlr_json.write_text("{}", encoding="utf-8")
        self.job.resumed = True
        self.assertEqual(
            runner._reuse_parse_inputs(self.job, self.output_dir, self.hlr),
            (hlr_json, eoicd_json),
        )
        self.assertEqual(
            runner._reuse_parse_inputs(
                self.job, self.output_dir, self.hlr, reference_enabled=True
            ),
            (self.hlr, eoicd_json),
        )

    def test_cleanup_keeps_reference_artifacts(self):
        eoicd = self.output_dir / "eoicd_requirements.json"
        eoicd.write_text("{}", encoding="utf-8")
        reference_files = [
            "reference_document_blocks.json",
            "reference_resolution.json",
            "reference_evidence.json",
            "reference_statistics.json",
        ]
        for name in reference_files:
            (self.output_dir / name).write_text("{}", encoding="utf-8")
        self.job.status = JobStatus.COMPLETED
        with mock.patch.dict("os.environ", {}, clear=False):
            runner.cleanup_completed_outputs(self.job, self.output_dir)
        self.assertFalse(eoicd.exists())
        for name in reference_files:
            self.assertTrue((self.output_dir / name).exists(), name)

    def test_history_admin_boundary_and_extended_attachment_lookup(self):
        snapshot = self._snapshots()[0]
        (self.job_dir / snapshot["path"]).parent.mkdir(parents=True, exist_ok=True)
        (self.job_dir / snapshot["path"]).write_bytes(b"abc")
        self.job.set_dir(self.job_dir, {
            "hlr_path": "input/hlr.docx",
            "publisher_path": "input/pub.xlsx",
            "subscriber_path": None,
            "attachment_files": [snapshot],
        })
        admin_item, _, _ = history._history_item(self.job_dir, include_admin_fields=True)
        self.assertEqual(len(admin_item.attachments), 1)
        self.assertEqual(admin_item.attachments[0].name, "dict.xlsx")
        self.assertEqual(admin_item.attachments[0].size, 3)
        plain_item, _, _ = history._history_item(self.job_dir, include_admin_fields=False)
        self.assertEqual(plain_item.attachments, [])
        self.assertEqual(plain_item.inputs, [])

        with mock.patch.object(history, "_resolve_job_dir", lambda job_id: self.job_dir):
            response = history.download_attachment(
                job_id="whatever", index=0, user=SimpleNamespace(id=1)
            )
        self.assertEqual(Path(response.path), (self.job_dir / snapshot["path"]).resolve())
        self.assertEqual(response.filename, "dict.xlsx")


if __name__ == "__main__":
    unittest.main()
