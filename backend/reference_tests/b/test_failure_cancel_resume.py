# -*- coding: utf-8 -*-
"""B-P0-7: cancellation, failure isolation, resume and cleanup policy."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app.api.v4 import jobs, outputs, runner
from app.api.v4 import history as history_api
from app.job_manager import Job, JobCancelled, JobStatus
from app.v4.errors import classify_pipeline_error
from app.v4.models import (
    EoICDOutput,
    HLRRequirement,
    HLROutput,
    PipelineResult,
)
from app.v4.reference_integration import attachments as att
from app.v4.reference_integration import report_view, resolution, store, units
from app.v4.reference_integration.options import normalize_reference_options


class BadZipFile(Exception):
    """Test-only parser failure type matching pipeline error classification."""


def _write_corrupt_backslash_zip(path: Path) -> None:
    """Write an OOXML-like zip with backslash entry names and corrupt payload.

    ``ensure_standard_zip`` detects the non-standard central-directory name and
    then fails while reading/copying the corrupt entry, producing B's isolated
    ``attachment_normalization_failed`` snapshot state.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/workbook.xml", b"payload-" * 20)
    raw = bytearray(buf.getvalue().replace(b"xl/workbook.xml", b"xl\\workbook.xml"))
    cd = raw.find(b"PK\x01\x02")
    data_start = 30 + len("xl\\workbook.xml")
    if cd <= data_start:
        raise AssertionError("unexpected zip layout in fixture")
    raw[data_start + 2] ^= 0xFF
    path.write_bytes(bytes(raw))


def make_hlr_output(*, two: bool = False) -> HLROutput:
    requirements = [
        HLRRequirement(
            requirement_id="HLR-017",
            content="软件应按 DD 文件中 A 通道设备状态的周期发送 DEV_STATUS。",
            source_file="设备软件高层需求.docx",
        )
    ]
    if two:
        requirements.append(
            HLRRequirement(
                requirement_id="HLR-018",
                content="软件应记录设备上电自检结果。",
                source_file="设备软件高层需求.docx",
            )
        )
    return HLROutput(
        source_file="设备软件高层需求.docx",
        generated_at="2026-01-01T00:00:00+00:00",
        total_count=len(requirements),
        requirements=requirements,
        glossary=[],
        terms=[],
        parse_warnings=[],
    )


def make_bundle(
    versions: dict,
    *,
    two: bool = False,
    warnings: list | None = None,
    documents: list | None = None,
) -> dict:
    hlr = make_hlr_output(two=two)
    anchors = [
        {
            "req_key": f"main:{index}",
            "hlr_id": req.requirement_id,
            "ordinal": index,
            "raw_content": req.content,
        }
        for index, req in enumerate(hlr.requirements)
    ]
    return {
        "schema_version": "1",
        "versions": versions,
        "documents": documents
        if documents is not None
        else [{"doc_id": "main", "name": "设备软件高层需求.docx"}],
        "anchors": anchors,
        "blocks": [],
        "warnings": list(warnings or []),
    }


def make_resolved_result(req_key: str = "main:0", hlr_id: str = "HLR-017") -> dict:
    return {
        "req_key": req_key,
        "hlr_id": hlr_id,
        "status": "resolved",
        "critical_unresolved": False,
        "refs": [
            {
                "ref_id": "R1",
                "role": "normative",
                "status": "resolved",
                "scope": ["Period"],
                "reason_code": "RESOLVED",
                "candidates": [{"doc_id": "att-0", "evidence_ids": ["E1"]}],
            }
        ],
        "expected_row_keys": ["att-0/状态发送/18"],
        "evidence": [
            {
                "evidence_id": "E1",
                "ref_id": "R1",
                "row_key": "att-0/状态发送/18",
                "identity": {"signal": "DEV_STATUS", "channel": "A"},
                "chain": [
                    {"doc_id": "att-0", "sheet": "状态发送", "range": "C18"}
                ],
                "assertions": [
                    {
                        "attribute": "Period",
                        "raw_value": "100",
                        "unit": "ms",
                        "locator": {
                            "doc_id": "att-0",
                            "sheet": "状态发送",
                            "range": "C18",
                        },
                    }
                ],
            }
        ],
        "groups": [
            {
                "group_id": f"{req_key}/g1",
                "row_keys": ["att-0/状态发送/18"],
                "evidence_ids": ["E1"],
                "match_text": "A 通道 发送 DEV_STATUS 周期 100 ms SECRET-MATCH",
            }
        ],
    }


def make_resolution(results: list | None = None, warnings: list | None = None) -> dict:
    return {
        "schema_version": "1",
        "results": results if results is not None else [make_resolved_result()],
        "warnings": list(warnings or []),
    }


class StubReferenceService:
    SCHEMA_VERSION = "1"
    PARSE_VERSION = "parse-1"
    RESOLVE_VERSION = "resolve-1"
    PROMPT_VERSION = "prompt-1"

    def __init__(self) -> None:
        self.parse_calls: list[dict] = []
        self.resolve_calls: list[dict] = []
        self.fail_resolve = False
        self.cancel_resolve = False
        self.cancel_parse = False
        self.raise_main_error = False
        self.two_requirements = False
        self.bundle_warnings: list = []
        self.documents: list | None = None
        self.resolution_factory = None

    def _versions(self) -> dict:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "parse": self.PARSE_VERSION,
            "resolve": self.RESOLVE_VERSION,
            "prompt": self.PROMPT_VERSION,
        }

    def parse_inputs(self, *, hlr_path, profile, attachments, options, check_cancel):
        self.parse_calls.append(
            {
                "hlr_path": hlr_path,
                "profile": profile,
                "attachments": list(attachments),
                "options": dict(options),
            }
        )
        check_cancel()
        if self.cancel_parse:
            raise JobCancelled("cancel parse")
        if self.raise_main_error:
            raise BadZipFile("main document corrupted")
        hlr_out = make_hlr_output(two=self.two_requirements)
        return hlr_out, make_bundle(
            self._versions(),
            two=self.two_requirements,
            warnings=self.bundle_warnings,
            documents=self.documents,
        )

    def resolve(self, *, hlr_out, bundle, options, invoke, check_cancel):
        self.resolve_calls.append(
            {
                "hlr_out": hlr_out,
                "bundle": bundle,
                "options": dict(options),
                "invoke": invoke,
            }
        )
        check_cancel()
        if self.cancel_resolve:
            raise JobCancelled("cancel resolve")
        if self.fail_resolve:
            raise RuntimeError("SECRET-raw-eval-value should not leak")
        if self.resolution_factory is not None:
            return self.resolution_factory()
        return make_resolution()


class FailureCancelResumeTests(unittest.TestCase):
    def setUp(self) -> None:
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
        self.service = StubReferenceService()
        self.snapshots = att.build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[
                {
                    "path": self.att0.name,
                    "name": "设备数据字典_V2.1.xlsx",
                    "size": self.att0.stat().st_size,
                },
                {
                    "path": self.att1.name,
                    "name": "设备数据字典_V1.0.xlsx",
                    "size": self.att1.stat().st_size,
                },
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
            self.job_dir,
            self.main,
            reference_options=self.options,
            enabled=True,
        )
        self.profile = {"profile_id": "ams", "version": "1"}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, service=None, snapshots=None, check_cancel=None, main_snapshot="default"):
        service = service or self.service
        if check_cancel is None:
            check_cancel = lambda: None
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
                job_id="job-1",
                invoke=None,
                check_cancel=check_cancel,
            )

    def _artifact_docs(self) -> dict[str, dict]:
        names = (
            "reference_document_blocks.json",
            "reference_resolution.json",
            "reference_evidence.json",
            "reference_statistics.json",
        )
        return {
            name: json.loads((self.output_dir / name).read_text(encoding="utf-8"))
            for name in names
            if (self.output_dir / name).is_file()
        }

    def _artifact_text(self) -> str:
        parts = []
        for path in self.output_dir.glob("reference_*.json"):
            parts.append(path.read_text(encoding="utf-8"))
        return "\n".join(parts)

    def test_cancel_in_parse_or_resolve_propagates_and_leaves_no_half_commit(self) -> None:
        self.service.cancel_parse = True
        with self.assertRaises(JobCancelled):
            self._run()
        self.assertFalse(list(self.output_dir.glob("reference_*.json")))
        self.assertFalse((self.output_dir / "hlr_requirements.json").exists())
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 0)

        # Resolve cancellation propagates and may keep an explicit retry
        # checkpoint, but never a complete or partial resolution.
        self.service.cancel_parse = False
        self.service.cancel_resolve = True
        with self.assertRaises(JobCancelled):
            self._run()
        docs = self._artifact_docs()
        self.assertEqual(len(docs), 4)
        commits = [doc["commit"] for doc in docs.values()]
        for commit in commits[1:]:
            self.assertEqual(commit, commits[0])
        self.assertEqual(commits[0]["state"], "failed")
        resolution_doc = docs["reference_resolution.json"]["resolution"]
        self.assertIsNone(resolution_doc)
        self.assertEqual(
            docs["reference_resolution.json"]["failure"], {"code": "resolve_cancelled"}
        )
        self.assertEqual(
            docs["reference_evidence.json"]["by_req_key"], {}
        )
        self.assertEqual(
            docs["reference_statistics.json"]["errors"],
            ["resolve_cancelled"],
        )
        self.assertEqual(len(self.service.parse_calls), 2)
        self.assertEqual(len(self.service.resolve_calls), 1)

    def test_resolve_failure_then_resume_does_not_call_parse_inputs_again(self) -> None:
        input_dir = self.job_dir / "input"
        input_dir.mkdir()
        hlr = input_dir / "hlr.docx"
        hlr.write_bytes(b"hlr-bytes")
        pub = input_dir / "pub.xlsx"
        pub.write_bytes(b"pub-bytes")
        att_file = input_dir / "dict.xlsx"
        att_file.write_bytes(b"dict-bytes")
        opts = normalize_reference_options({"enabled": True})
        snaps = att.build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[
                {"path": "input/dict.xlsx", "name": "dict.xlsx", "size": 10}
            ],
            option_items=[
                {"selected": True, "model_allowed": True, "report_allowed": True}
            ],
            security_levels=["public"],
            reference_options=opts,
            enabled=True,
        )
        main_snapshot = att.build_main_snapshot(
            self.job_dir, hlr, reference_options=opts, enabled=True
        )
        job = Job(task_type="correctness", owner_id="1", owner_username="u")
        job.job_id = "job-failure-resume"
        job.set_dir(
            self.job_dir,
            {
                "hlr_path": "input/hlr.docx",
                "publisher_path": "input/pub.xlsx",
                "subscriber_path": None,
                "trace_dir": None,
                "judge_providers": ["deepseek"],
                "use_mock_llm": True,
                "controller_profile": "ams",
                "no_refine": True,
                "hlr_schema": None,
                "reference_options": opts,
                "reference_main": main_snapshot,
                "attachment_files": snaps,
            },
        )
        first_service = StubReferenceService()
        first_service.fail_resolve = True
        second_service = StubReferenceService()
        stages: list = []

        def reference_only_pipeline(**kwargs):
            stage = resolution.run_reference_stage(
                hlr_path=Path(kwargs["hlr"]),
                profile=kwargs["profile"],
                attachment_snapshots=kwargs.get("attachment_snapshots"),
                main_snapshot=kwargs.get("main_snapshot"),
                options=kwargs["reference_options"],
                job_dir=self.job_dir,
                output_dir=kwargs["output_dir"],
                job_id=job.job_id,
                invoke=None,
                check_cancel=lambda: None,
            )
            stages.append(stage)
            return PipelineResult(
                eoicd_count=0,
                hlr_count=len(stage.baseline_hlr_out.requirements),
            )

        with mock.patch.object(
            runner, "run_reverse_pipeline", reference_only_pipeline
        ), mock.patch.object(
            resolution, "_reference_service", return_value=first_service
        ):
            runner.run_v4_pipeline_thread(
                job=job,
                job_dir=self.job_dir,
                hlr_path=hlr,
                publisher_path=pub,
                subscriber_path=None,
                trace_dir=None,
                judge_providers=["deepseek"],
                use_mock_llm=True,
                controller_profile="ams",
                no_refine=True,
                reference_options=opts,
                attachment_snapshots=snaps,
                main_snapshot=main_snapshot,
            )
        self.assertEqual(job.status, JobStatus.FAILED)
        self.assertEqual(len(first_service.parse_calls), 1)
        self.assertEqual(len(first_service.resolve_calls), 1)
        manifest = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        resumed_job = Job.from_manifest(manifest, self.job_dir)
        resumed_job.resumed = True

        with mock.patch.object(
            runner, "run_reverse_pipeline", reference_only_pipeline
        ), mock.patch.object(
            resolution, "_reference_service", return_value=second_service
        ):
            runner.execute_reverse_job(resumed_job, self.job_dir)
        self.assertEqual(resumed_job.status, JobStatus.COMPLETED)
        self.assertEqual(len(first_service.parse_calls), 1)
        self.assertEqual(len(second_service.parse_calls), 0)
        self.assertEqual(len(first_service.resolve_calls), 1)
        self.assertEqual(len(second_service.resolve_calls), 1)
        self.assertEqual(len(stages), 1)
        self.assertTrue(stages[0].reused_parse)
        self.assertFalse(stages[0].reused_resolution)
        self.assertEqual(manifest["params"]["reference_options"], opts)
        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.resolution_state, "complete")

    def test_attachment_failure_isolated_main_parse_preserved(self) -> None:
        bad_xlsx = self.job_dir / "bad.xlsx"
        _write_corrupt_backslash_zip(bad_xlsx)
        pdf = self.job_dir / "notes.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        snaps = att.build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[
                {
                    "path": bad_xlsx.name,
                    "name": "损坏字典.xlsx",
                    "size": bad_xlsx.stat().st_size,
                },
                {"path": pdf.name, "name": "说明.pdf", "size": 13},
            ],
            option_items=[
                {"selected": True, "model_allowed": True, "report_allowed": True},
                {"selected": True, "model_allowed": False, "report_allowed": True},
            ],
            security_levels=["public", "public"],
            reference_options=self.options,
            enabled=True,
        )
        self.assertEqual(snaps[0]["normalization"], "failed")
        self.assertEqual(
            snaps[0]["normalization_error"], "attachment_normalization_failed"
        )
        self.assertEqual(snaps[1]["normalization"], "unsupported_format")

        self.service.two_requirements = True
        self.service.bundle_warnings = [
            {"code": "ATTACHMENT_CORRUPT", "doc_id": "att-0"},
            {"code": "ATTACHMENT_UNSUPPORTED", "doc_id": "att-1"},
        ]
        self.service.documents = [
            {"doc_id": "main", "name": "设备软件高层需求.docx"},
            {"doc_id": "att-0", "name": "损坏字典.xlsx"},
            {"doc_id": "att-1", "name": "说明.pdf"},
        ]

        def resolution_factory():
            return make_resolution(
                results=[
                    {
                        "req_key": "main:0",
                        "hlr_id": "HLR-017",
                        "status": "unsupported",
                        "critical_unresolved": True,
                        "refs": [
                            {
                                "ref_id": "R1",
                                "role": "normative",
                                "status": "unsupported",
                                "reason_code": "ATTACHMENT_CORRUPT",
                                "warnings": [
                                    {
                                        "code": "ATTACHMENT_CORRUPT",
                                        "doc_id": "att-0",
                                        "row_key": "att-0/Sheet/1",
                                    }
                                ],
                                "candidates": [],
                            }
                        ],
                        "expected_row_keys": [],
                        "evidence": [],
                        "groups": [],
                        "warnings": [
                            {
                                "code": "ATTACHMENT_UNSUPPORTED",
                                "doc_id": "att-1",
                            }
                        ],
                    },
                    {
                        "req_key": "main:1",
                        "hlr_id": "HLR-018",
                        "status": "none",
                        "critical_unresolved": False,
                        "refs": [],
                        "expected_row_keys": [],
                        "evidence": [],
                        "groups": [],
                    },
                ]
            )

        self.service.resolution_factory = resolution_factory
        stage = self._run(snapshots=snaps)
        self.assertFalse(stage.reused_parse)

        # Main parse output is preserved with both requirements; the failed
        # normalization and unsupported PDF were still handed to A isolated.
        self.assertEqual(
            [req.requirement_id for req in stage.baseline_hlr_out.requirements],
            ["HLR-017", "HLR-018"],
        )
        passed = self.service.parse_calls[0]["attachments"]
        self.assertEqual([a["doc_id"] for a in passed], ["att-0", "att-1"])
        self.assertEqual(Path(passed[0]["path"]), bad_xlsx.resolve())
        self.assertEqual(Path(passed[1]["path"]), pdf.resolve())
        self.assertEqual(
            passed[0]["sha256"], hashlib.sha256(bad_xlsx.read_bytes()).hexdigest()
        )

        docs = self._artifact_docs()
        blocks = docs["reference_document_blocks.json"]
        self.assertEqual(blocks["bundle"]["warnings"], self.service.bundle_warnings)
        evidence = docs["reference_evidence.json"]["by_req_key"]
        self.assertEqual(
            evidence["main:0"]["warnings"][0]["code"], "ATTACHMENT_UNSUPPORTED"
        )
        self.assertEqual(
            docs["reference_statistics.json"]["parse"]["bundle_warning_count"],
            2,
        )

        built_units = units.build_reference_units(
            baseline_hlr_out=stage.baseline_hlr_out,
            resolution=stage.resolution,
            bundle=stage.bundle,
            options=self.options,
            attachments=snaps,
            permissions=None,
        )
        by_req: dict[str, list] = {}
        for unit in built_units:
            by_req.setdefault(unit.req_key, []).append(unit)
        self.assertTrue(any(unit.has_effect for unit in by_req["main:0"]))
        self.assertFalse(any(unit.has_effect for unit in by_req["main:1"]))
        main0_contexts = [
            unit.reference_context for unit in by_req["main:0"] if unit.has_effect
        ]
        gap_text = json.dumps(main0_contexts, ensure_ascii=False)
        self.assertIn("ATTACHMENT_CORRUPT", gap_text)
        self.assertIn("ATTACHMENT_UNSUPPORTED", gap_text)
        self.assertNotIn("SECRET-MATCH", gap_text)
        for context in main0_contexts:
            self.assertEqual(context["report"]["normative"], [])
            self.assertEqual(context["report"]["sources"], [])
            allowed_codes = {
                "UNSUPPORTED",
                "ATTACHMENT_CORRUPT",
                "ATTACHMENT_UNSUPPORTED",
            }
            self.assertTrue(set(context["gap_codes"]).issubset(allowed_codes))

        notes = report_view.build_reference_notes(
            units=built_units,
            resolution=stage.resolution,
            attachments=snaps,
            coverage=stage.evidence_view.get("coverage"),
        )
        self.assertIn("main:0", notes)
        self.assertNotIn("main:1", notes)
        self.assertFalse(notes["main:0"]["resolved"])
        self.assertTrue(notes["main:0"]["has_gap"])
        self.assertIn("ATTACHMENT_CORRUPT", notes["main:0"]["gap_codes"])
        self.assertIn("ATTACHMENT_UNSUPPORTED", notes["main:0"]["gap_codes"])
        summary = report_view.build_safe_reference_summary(
            {"enabled": True}, notes
        )
        self.assertFalse(summary["all_verified"])
        self.assertNotIn("SECRET-MATCH", json.dumps(summary, ensure_ascii=False))

    def test_interrupted_after_commit_resumes_without_parse_or_resolve(self) -> None:
        first = self._run()
        self.assertFalse(first.reused_parse)
        self.assertFalse(first.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)

        # Simulate a restart that reloads the manifest snapshots into a fresh
        # service instance; the committed round must be reusable without calls.
        job = Job(task_type="correctness", owner_id="1", owner_username="u")
        job.set_dir(
            self.job_dir,
            {
                "reference_options": self.options,
                "reference_main": self.main_snapshot,
                "attachment_files": self.snapshots,
            },
        )
        manifest = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        restored = Job.from_manifest(manifest, self.job_dir)
        restored.resumed = True
        fresh_service = StubReferenceService()
        second = self._run(
            service=fresh_service,
            snapshots=restored.params["attachment_files"],
            main_snapshot=restored.params["reference_main"],
        )
        self.assertTrue(second.reused_parse)
        self.assertTrue(second.reused_resolution)
        self.assertEqual(len(fresh_service.parse_calls), 0)
        self.assertEqual(len(fresh_service.resolve_calls), 0)
        self.assertEqual(second.parse_fingerprint, first.parse_fingerprint)
        self.assertEqual(
            second.resolution_fingerprint, first.resolution_fingerprint
        )
        self.assertEqual(second.resolution, first.resolution)

    def test_truncated_commit_is_rejected_and_rebuilt_by_dependency(self) -> None:
        first = self._run()
        old_commit = self._artifact_docs()["reference_resolution.json"]["commit"]
        evidence_path = self.output_dir / "reference_evidence.json"
        evidence_path.write_text(
            evidence_path.read_text(encoding="utf-8")[:12], encoding="utf-8"
        )
        self.assertIsNone(store.load_reference_artifacts(self.output_dir))

        rebuild_service = StubReferenceService()
        second = self._run(service=rebuild_service)
        self.assertFalse(second.reused_parse)
        self.assertFalse(second.reused_resolution)
        self.assertEqual(len(rebuild_service.parse_calls), 1)
        self.assertEqual(len(rebuild_service.resolve_calls), 1)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)

        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.resolution_state, "complete")
        docs = self._artifact_docs()
        self.assertEqual(len(docs), 4)
        commits = [doc["commit"]["version"] for doc in docs.values()]
        self.assertEqual(len(set(commits)), 1)
        self.assertNotEqual(commits[0], old_commit["version"])
        for doc in docs.values():
            self.assertEqual(doc["commit"]["state"], "complete")
            self.assertEqual(len(doc["commit"]["digest"]), 64)
        self.assertEqual(second.parse_fingerprint, loaded.parse_fingerprint)

    def test_main_parse_error_keeps_existing_failure_type_message_path(self) -> None:
        input_dir = self.job_dir / "input"
        input_dir.mkdir()
        hlr = input_dir / "hlr.docx"
        hlr.write_bytes(b"corrupt-main-bytes")
        pub = input_dir / "pub.xlsx"
        pub.write_bytes(b"pub-bytes")
        opts = normalize_reference_options({"enabled": True})
        snaps = att.build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[
                {
                    "path": self.att0.name,
                    "name": "设备数据字典_V2.1.xlsx",
                    "size": self.att0.stat().st_size,
                }
            ],
            option_items=[
                {"selected": True, "model_allowed": True, "report_allowed": True}
            ],
            security_levels=["public"],
            reference_options=opts,
            enabled=True,
        )
        main_snapshot = att.build_main_snapshot(
            self.job_dir, hlr, reference_options=opts, enabled=True
        )
        job = Job(task_type="correctness", owner_id="1", owner_username="u")
        job.set_dir(
            self.job_dir,
            {
                "hlr_path": "input/hlr.docx",
                "publisher_path": "input/pub.xlsx",
                "reference_options": opts,
            },
        )
        failing = StubReferenceService()
        failing.raise_main_error = True
        minimal_eoicd = EoICDOutput(
            total_generated=0,
            total_raw=0,
            total_after_dedup=0,
            duplicates_removed=0,
            sheet_statistics={},
            requirements=[],
        )
        with mock.patch.object(
            resolution, "_reference_service", return_value=failing
        ), mock.patch(
            "app.v4.pipeline._parse_eoicd", return_value=minimal_eoicd
        ):
            runner.run_v4_pipeline_thread(
                job=job,
                job_dir=self.job_dir,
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
        expected = classify_pipeline_error(BadZipFile("main document corrupted"))
        error = job.error
        self.assertIsNotNone(error)
        for key in (
            "category",
            "title",
            "error_type",
            "message",
            "detail",
            "hint",
        ):
            self.assertEqual(error[key], expected[key], key)
        self.assertEqual(error["category"], "INPUT_FORMAT")
        self.assertEqual(error["title"], "文件无法解析")
        self.assertEqual(error["error_type"], "BadZipFile")
        self.assertEqual(error["message"], "main document corrupted")
        self.assertEqual(error["detail"], "BadZipFile: main document corrupted")
        self.assertEqual(
            job.message,
            "V4 pipeline failed: BadZipFile: main document corrupted",
        )
        self.assertEqual(
            job.result["errors"], ["BadZipFile: main document corrupted"]
        )
        self.assertEqual(
            classify_pipeline_error(BadZipFile("x"))["category"], "INPUT_FORMAT"
        )
        self.assertFalse(list(self.output_dir.glob("reference_*.json")))
        self.assertFalse((self.output_dir / "hlr_requirements.json").exists())
        self.assertEqual(len(failing.parse_calls), 1)
        self.assertEqual(len(failing.resolve_calls), 0)

    def test_permission_tightening_on_resume_invalidates_old_evidence(self) -> None:
        first = self._run()
        old_commit = self._artifact_docs()["reference_resolution.json"]["commit"]
        old_units = units.build_reference_units(
            baseline_hlr_out=first.baseline_hlr_out,
            resolution=first.resolution,
            bundle=first.bundle,
            options=self.options,
            attachments=self.snapshots,
            permissions=None,
        )
        old_notes = report_view.build_reference_notes(
            units=old_units,
            resolution=first.resolution,
            attachments=self.snapshots,
            coverage=first.evidence_view.get("coverage"),
        )
        self.assertEqual(
            old_notes["main:0"]["source_locators"],
            ["设备数据字典_V2.1.xlsx/状态发送!C18"],
        )
        self.assertIn("100", old_notes["main:0"]["constraints"][0]["raw_value"])

        # Defense in depth: without attachment metadata, non-main sources must
        # be denied rather than allowed by a missing permission map.
        unscoped = report_view.build_reference_notes(
            units=old_units,
            resolution=first.resolution,
            attachments=None,
            coverage=first.evidence_view.get("coverage"),
        )
        self.assertEqual(unscoped["main:0"]["constraints"], [])
        self.assertEqual(unscoped["main:0"]["source_locators"], [])
        self.assertIn("REPORT_DISALLOWED", unscoped["main:0"]["gap_codes"])

        tightened = copy.deepcopy(self.snapshots)
        tightened[0]["report_allowed"] = False
        second = self._run(snapshots=tightened)
        self.assertTrue(second.reused_parse)
        self.assertFalse(second.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertNotEqual(
            second.resolution_fingerprint, first.resolution_fingerprint
        )
        new_commit = self._artifact_docs()["reference_resolution.json"]["commit"]
        self.assertNotEqual(new_commit["version"], old_commit["version"])
        stats = self._artifact_docs()["reference_statistics.json"]
        self.assertEqual(stats["permissions"]["report_allowed"], 0)
        self.assertEqual(stats["permissions"]["selected"], 1)
        self.assertEqual(
            self._artifact_docs()["reference_evidence.json"]["commit"]["version"],
            new_commit["version"],
        )

        new_units = units.build_reference_units(
            baseline_hlr_out=second.baseline_hlr_out,
            resolution=second.resolution,
            bundle=second.bundle,
            options=self.options,
            attachments=tightened,
            permissions=None,
        )
        new_notes = report_view.build_reference_notes(
            units=new_units,
            resolution=second.resolution,
            attachments=tightened,
            coverage=second.evidence_view.get("coverage"),
        )
        note = new_notes["main:0"]
        self.assertTrue(note["redacted"])
        self.assertIn("REPORT_DISALLOWED", note["gap_codes"])
        self.assertEqual(note["constraints"], [])
        self.assertEqual(note["source_locators"], [])
        rendered = report_view.format_report_note(note)
        self.assertNotIn("100", json.dumps(note, ensure_ascii=False))
        self.assertNotIn("C18", json.dumps(note, ensure_ascii=False))
        self.assertNotIn("状态发送", json.dumps(note, ensure_ascii=False))
        self.assertNotIn("100", rendered)
        self.assertNotIn("C18", rendered)

    def test_cleanup_policy_does_not_break_resume_or_reports_and_no_public_download(
        self,
    ) -> None:
        stage = self._run()
        reference_files = (
            "reference_document_blocks.json",
            "reference_resolution.json",
            "reference_evidence.json",
            "reference_statistics.json",
        )
        for name in reference_files:
            self.assertTrue((self.output_dir / name).is_file(), name)
            self.assertNotIn(name, runner.V4_OUTPUT_FILES.values())
            self.assertNotIn(name, runner.V4_INTERMEDIATE_JSON.values())
            self.assertNotIn(name, runner.COMPLETED_ONLY_ARTIFACTS)
        self.assertEqual(
            set(runner.V4_OUTPUT_FILES),
            {
                "eoicd_xlsx",
                "consistency_deepseek_xlsx",
                "consistency_minimax_xlsx",
                "consistency_qwen_xlsx",
                "consensus_xlsx",
                "analysis_xlsx",
            },
        )
        self.assertNotIn("reference_resolution", runner.V4_INTERMEDIATE_JSON)
        for route in outputs.router.routes:
            path = getattr(route, "path", "")
            self.assertNotIn("reference", path)
        with self.assertRaises(Exception) as ctx:
            outputs.download_consistency_xlsx(
                job_id="job-1", model="reference_resolution", user=None
            )
        self.assertEqual(getattr(ctx.exception, "status_code", None), 400)

        job = Job(task_type="correctness", owner_id="1", owner_username="u")
        job.job_id = "job-cleanup"
        job.result = {"hlr_count": 1}
        job.set_dir(
            self.job_dir,
            {
                "hlr_path": "main.docx",
                "reference_options": self.options,
                "reference_main": self.main_snapshot,
                "attachment_files": self.snapshots,
            },
        )
        for status in (
            JobStatus.RUNNING,
            JobStatus.FAILED,
            JobStatus.INTERRUPTED,
            JobStatus.CANCELED,
        ):
            job.status = status
            runner.cleanup_completed_outputs(job, self.output_dir)
            for name in reference_files:
                self.assertTrue((self.output_dir / name).is_file(), (status, name))

        eoicd_json = self.output_dir / "eoicd_requirements.json"
        eoicd_json.write_text("{}", encoding="utf-8")
        job.status = JobStatus.COMPLETED
        runner.cleanup_completed_outputs(job, self.output_dir)
        self.assertFalse(eoicd_json.exists())
        for name in reference_files:
            self.assertTrue((self.output_dir / name).is_file(), name)

        # Reports and history can still read the reference summary/artifacts
        # and the four files are never advertised as public outputs.
        job.result = {"hlr_count": 1}
        response = jobs._reverse_result(job, self.output_dir)
        self.assertEqual(response.reference_summary["enabled"], True)
        self.assertFalse(hasattr(response.outputs, "reference_resolution"))
        item, _, _ = history_api._history_item(
            self.job_dir, include_admin_fields=True
        )
        self.assertFalse(item.has_reverse_matches)
        self.assertNotIn("reference", item.outputs.model_dump())
        derived = runner.derive_outputs(self.output_dir)
        self.assertEqual(set(derived), set(runner.V4_OUTPUT_FILES))
        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(
            loaded.resolution_fingerprint, stage.resolution_fingerprint
        )


if __name__ == "__main__":
    unittest.main()
