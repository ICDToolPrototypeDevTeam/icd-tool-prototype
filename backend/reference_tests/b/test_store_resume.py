# -*- coding: utf-8 -*-
"""B-P0-3: reference artifacts, atomic commits and resume/reuse decision tree."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.job_manager import JobCancelled
from app.v4.models import HLRRequirement, HLROutput
from app.v4.reference_integration import attachments as att
from app.v4.reference_integration import resolution, store
from app.v4.reference_integration.options import normalize_reference_options


def make_hlr_output() -> HLROutput:
    return HLROutput(
        source_file="设备软件高层需求.docx",
        generated_at="2026-01-01T00:00:00+00:00",
        total_count=1,
        requirements=[
            HLRRequirement(
                requirement_id="HLR-017",
                content="软件应按 DD 文件中 A 通道设备状态的周期发送 DEV_STATUS。",
                source_file="设备软件高层需求.docx",
            )
        ],
        glossary=[],
        terms=[],
        parse_warnings=[],
    )


def make_bundle(versions: dict) -> dict:
    return {
        "schema_version": "1",
        "versions": versions,
        "documents": [{"doc_id": "main", "name": "设备软件高层需求.docx"}],
        "anchors": [
            {
                "req_key": "main:0",
                "hlr_id": "HLR-017",
                "ordinal": 0,
                "raw_content": "软件应按 DD 文件中 A 通道设备状态的周期发送 DEV_STATUS。",
            }
        ],
        "blocks": [],
        "warnings": [],
    }


def make_resolution() -> dict:
    return {
        "schema_version": "1",
        "results": [
            {
                "req_key": "main:0",
                "hlr_id": "HLR-017",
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
                        "chain": [{"doc_id": "att-0", "sheet": "状态发送", "range": "C18"}],
                        "assertions": [
                            {
                                "attribute": "Period",
                                "raw_value": "100",
                                "unit": "ms",
                                "locator": {"doc_id": "att-0", "sheet": "状态发送", "range": "C18"},
                            }
                        ],
                    }
                ],
                "groups": [
                    {
                        "group_id": "main:0/g1",
                        "row_keys": ["att-0/状态发送/18"],
                        "evidence_ids": ["E1"],
                        "match_text": "A 通道 发送 DEV_STATUS 周期 100 ms",
                    }
                ],
            }
        ],
        "warnings": [],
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
        hlr_out = make_hlr_output()
        return hlr_out, make_bundle(self._versions())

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
            raise JobCancelled("stop")
        if self.fail_resolve:
            raise RuntimeError("SECRET-raw-eval-value should not leak")
        if self.resolution_factory is not None:
            return self.resolution_factory()
        return make_resolution()


class ReferenceArtifactsResumeTests(unittest.TestCase):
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

    def _artifacts_text(self) -> str:
        parts = []
        for name in (
            "reference_document_blocks.json",
            "reference_resolution.json",
            "reference_evidence.json",
            "reference_statistics.json",
        ):
            path = self.output_dir / name
            if path.exists():
                parts.append(path.read_text(encoding="utf-8"))
        return "\n".join(parts)

    def test_four_artifacts_share_commit_version_and_digest(self) -> None:
        self._run()
        names = (
            "reference_document_blocks.json",
            "reference_resolution.json",
            "reference_evidence.json",
            "reference_statistics.json",
        )
        docs = [json.loads((self.output_dir / name).read_text(encoding="utf-8")) for name in names]
        commits = [doc["commit"] for doc in docs]
        self.assertEqual(commits[0], commits[1])
        self.assertEqual(commits[1], commits[2])
        self.assertEqual(commits[2], commits[3])
        commit = commits[0]
        self.assertEqual(commit["state"], "complete")
        self.assertEqual(commit["schema_version"], "1")
        self.assertTrue(commit["version"])
        self.assertEqual(len(commit["digest"]), 64)

        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.parse_fingerprint, commit["parse_fingerprint"])
        self.assertEqual(loaded.resolution_state, "complete")

        mutated = copy.deepcopy(docs[1])
        mutated["resolution"]["results"][0]["status"] = "missing"
        (self.output_dir / "reference_resolution.json").write_text(
            json.dumps(mutated, ensure_ascii=False), encoding="utf-8"
        )
        self.assertIsNone(store.load_reference_artifacts(self.output_dir))

    def test_truncated_or_mixed_artifacts_rejected_without_mixing_rounds(self) -> None:
        self._run()
        old_resolution = (self.output_dir / "reference_resolution.json").read_text(
            encoding="utf-8"
        )
        # New commit round (resolution version changes -> new commit identity).
        self.service.RESOLVE_VERSION = "resolve-2"
        self._run()
        new_resolution = json.loads(
            (self.output_dir / "reference_resolution.json").read_text(encoding="utf-8")
        )
        old_doc = json.loads(old_resolution)
        self.assertNotEqual(old_doc["commit"]["version"], new_resolution["commit"]["version"])
        # Mixed rounds: keep three new files, swap one old file back in.
        (self.output_dir / "reference_resolution.json").write_text(
            old_resolution, encoding="utf-8"
        )
        self.assertIsNone(store.load_reference_artifacts(self.output_dir))

        # Truncate one artifact -> whole round rejected.
        self._run()
        evidence_path = self.output_dir / "reference_evidence.json"
        evidence_path.write_text(evidence_path.read_text(encoding="utf-8")[:10], encoding="utf-8")
        self.assertIsNone(store.load_reference_artifacts(self.output_dir))

    def test_valid_parse_and_resolution_reuse_skips_both_service_calls(self) -> None:
        first = self._run()
        self.assertFalse(first.reused_parse)
        self.assertFalse(first.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)

        second = self._run()
        self.assertTrue(second.reused_parse)
        self.assertTrue(second.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)
        self.assertEqual(second.parse_fingerprint, first.parse_fingerprint)
        self.assertEqual(second.resolution_fingerprint, first.resolution_fingerprint)
        self.assertEqual(second.resolution, first.resolution)
        self.assertEqual(
            second.baseline_hlr_out.model_dump_json(),
            first.baseline_hlr_out.model_dump_json(),
        )

    def test_parse_valid_resolution_failed_reuses_bundle_and_reruns_resolve_only(self) -> None:
        self.service.fail_resolve = True
        with self.assertRaises(RuntimeError):
            self._run()
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)
        failed_loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(failed_loaded)
        self.assertEqual(failed_loaded.resolution_state, "failed")
        self.assertEqual(failed_loaded.failure["code"], "resolve_failed")
        self.assertIsNone(failed_loaded.resolution)
        self.assertEqual(
            failed_loaded.bundle["anchors"][0]["hlr_id"], "HLR-017"
        )

        self.service.fail_resolve = False
        result = self._run()
        self.assertTrue(result.reused_parse)
        self.assertFalse(result.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 2)
        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.resolution_state, "complete")

    def test_resolve_exception_commits_parse_retry_state_and_rethrows(self) -> None:
        self.service.fail_resolve = True
        with self.assertRaises(RuntimeError):
            self._run()
        for name in (
            "reference_document_blocks.json",
            "reference_resolution.json",
            "reference_evidence.json",
            "reference_statistics.json",
            "hlr_requirements.json",
        ):
            self.assertTrue((self.output_dir / name).is_file(), name)

        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.resolution_state, "failed")
        self.assertEqual(loaded.resolution_fingerprint, loaded.commit["resolution_fingerprint"])
        self.assertNotIn("SECRET-raw-eval-value", self._artifacts_text())
        self.assertNotIn("SECRET-raw-eval-value", loaded.statistics.get("errors", []))
        self.assertEqual(loaded.statistics.get("errors"), ["resolve_failed"])

    def test_hook_and_parse_called_once_per_effective_round(self) -> None:
        out = make_hlr_output()
        baseline_text = store.serialize_hlr_output(out)
        self.assertEqual(
            baseline_text,
            json.dumps(json.loads(baseline_text), indent=2, ensure_ascii=False),
        )
        self.assertNotIn('"parse_warnings"', baseline_text)
        self.assertNotIn('"terms"', baseline_text)
        self.assertEqual(
            json.loads(baseline_text)["requirements"][0]["requirement_id"], "HLR-017"
        )
        # Non-empty fields match the legacy include rule.
        out.parse_warnings = [{"kind": "skipped"}]
        out.terms = [{"term": "DD"}]
        with_fields = store.serialize_hlr_output(out)
        self.assertIn('"parse_warnings"', with_fields)
        self.assertIn('"terms"', with_fields)

        with mock.patch("app.v4.pipeline._parse_hlr") as pipeline_parse, mock.patch(
            "app.v4.pipeline.apply_hlr_preprocess_hook"
        ) as hook:
            self._run()
        self.assertEqual(pipeline_parse.call_count, 0)
        self.assertEqual(hook.call_count, 0)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(
            (self.output_dir / "hlr_requirements.json").read_text(encoding="utf-8"),
            baseline_text,
        )

    def test_a_versions_recorded_in_parse_meta_and_fingerprints(self) -> None:
        first = self._run()
        blocks = json.loads(
            (self.output_dir / "reference_document_blocks.json").read_text(encoding="utf-8")
        )
        parse_meta = blocks["parse_meta"]
        for key in (
            "SCHEMA_VERSION",
            "PARSE_VERSION",
            "RESOLVE_VERSION",
            "PROMPT_VERSION",
        ):
            self.assertEqual(parse_meta["a_versions"][key], getattr(self.service, key))
        self.assertEqual(parse_meta["parse_fingerprint"], first.parse_fingerprint)
        self.assertEqual(parse_meta["bundle_versions"], self.service._versions())
        self.assertEqual(
            parse_meta["bundle_versions"],
            {
                "schema_version": "1",
                "parse": "parse-1",
                "resolve": "resolve-1",
                "prompt": "prompt-1",
            },
        )
        self.assertEqual(blocks["bundle"]["versions"], self.service._versions())
        self.assertEqual(blocks["bundle"]["schema_version"], "1")

        # Resolution/prompt version change -> resolve only.
        self.service.RESOLVE_VERSION = "resolve-2"
        second = self._run()
        self.assertTrue(second.reused_parse)
        self.assertFalse(second.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertEqual(second.parse_fingerprint, first.parse_fingerprint)
        self.assertNotEqual(second.resolution_fingerprint, first.resolution_fingerprint)

        # Parse version change -> parse and resolve again.
        self.service.PARSE_VERSION = "parse-2"
        third = self._run()
        self.assertFalse(third.reused_parse)
        self.assertFalse(third.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 2)
        self.assertEqual(len(self.service.resolve_calls), 3)
        self.assertNotEqual(third.parse_fingerprint, first.parse_fingerprint)

    def test_bundle_schema_version_is_frozen_and_participates_in_parse_fingerprint(self) -> None:
        first = self._run()
        blocks = json.loads(
            (self.output_dir / "reference_document_blocks.json").read_text(encoding="utf-8")
        )
        frozen_versions = {
            "schema_version": "1",
            "parse": "parse-1",
            "resolve": "resolve-1",
            "prompt": "prompt-1",
        }
        self.assertEqual(blocks["bundle"]["versions"], frozen_versions)
        self.assertEqual(blocks["parse_meta"]["bundle_versions"], frozen_versions)

        a_versions = {
            "SCHEMA_VERSION": "1",
            "PARSE_VERSION": "parse-1",
            "RESOLVE_VERSION": "resolve-1",
            "PROMPT_VERSION": "prompt-1",
        }
        fingerprint_kwargs = dict(
            job_id="job-1",
            options=self.options,
            profile=self.profile,
            main_snapshot=self.main_snapshot,
            attachment_snapshots=self.snapshots,
            a_versions=a_versions,
        )
        fp_v1 = store.build_parse_fingerprint(
            **fingerprint_kwargs, bundle_versions=frozen_versions
        )
        fp_v2 = store.build_parse_fingerprint(
            **fingerprint_kwargs,
            bundle_versions={**frozen_versions, "schema_version": "2"},
        )
        self.assertNotEqual(fp_v1, fp_v2)
        self.assertEqual(first.parse_fingerprint, fp_v1)

        # A schema version bump changes both the reported version and the
        # nested bundle schema_version, invalidating parse reuse end-to-end.
        self.service.SCHEMA_VERSION = "2"
        second = self._run()
        self.assertFalse(second.reused_parse)
        self.assertFalse(second.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 2)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertNotEqual(second.parse_fingerprint, first.parse_fingerprint)
        blocks2 = json.loads(
            (self.output_dir / "reference_document_blocks.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            blocks2["parse_meta"]["bundle_versions"],
            {
                "schema_version": "2",
                "parse": "parse-1",
                "resolve": "resolve-1",
                "prompt": "prompt-1",
            },
        )
        self.assertEqual(blocks2["bundle"]["versions"]["schema_version"], "2")
        self.assertEqual(blocks2["parse_meta"]["a_versions"]["SCHEMA_VERSION"], "2")

    def test_permission_or_resolution_version_change_invalidates_resolution_only(self) -> None:
        first = self._run()
        tightened = copy.deepcopy(self.snapshots)
        tightened[0]["model_allowed"] = False
        second = self._run(snapshots=tightened)
        self.assertTrue(second.reused_parse)
        self.assertFalse(second.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 2)
        self.assertEqual(second.parse_fingerprint, first.parse_fingerprint)
        self.assertNotEqual(second.resolution_fingerprint, first.resolution_fingerprint)

        # Same tightened permissions again -> full reuse.
        third = self._run(snapshots=tightened)
        self.assertTrue(third.reused_parse)
        self.assertTrue(third.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 2)

        # Resolution version change still only reruns resolve.
        self.service.RESOLVE_VERSION = "resolve-2"
        fourth = self._run(snapshots=tightened)
        self.assertTrue(fourth.reused_parse)
        self.assertFalse(fourth.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 3)

    def test_resolve_v2_invalidates_old_resolution_only_and_old_program_never_mixes(self) -> None:
        self.service.RESOLVE_VERSION = "2"
        first = self._run()
        self.assertFalse(first.reused_parse)
        self.assertFalse(first.reused_resolution)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)

        # Simulate an old program's resolution cache written with version 1.
        # Parse may be reused, but the old resolution must never be mixed in.
        self.service.RESOLVE_VERSION = "1"
        old = self._run()
        self.assertTrue(old.reused_parse)
        self.assertFalse(old.reused_resolution)
        self.assertEqual(old.parse_fingerprint, first.parse_fingerprint)
        self.assertNotEqual(old.resolution_fingerprint, first.resolution_fingerprint)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 2)

        # Returning to version 2 invalidates the version-1 resolution again.
        self.service.RESOLVE_VERSION = "2"
        restored = self._run()
        self.assertTrue(restored.reused_parse)
        self.assertFalse(restored.reused_resolution)
        self.assertEqual(restored.parse_fingerprint, first.parse_fingerprint)
        self.assertNotEqual(restored.resolution_fingerprint, old.resolution_fingerprint)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 3)

        # A new run produced by the same current version can reuse all artifacts.
        same = self._run()
        self.assertTrue(same.reused_parse)
        self.assertTrue(same.reused_resolution)
        self.assertEqual(same.resolution_fingerprint, restored.resolution_fingerprint)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 3)

    def test_resolve_cancel_commits_retry_checkpoint_and_propagates(self) -> None:
        self.service.cancel_resolve = True
        with self.assertRaises(JobCancelled):
            self._run()
        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.resolution_state, "failed")
        self.assertEqual(loaded.failure["code"], "resolve_cancelled")
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 1)

        self.service.cancel_resolve = False
        result = self._run()
        self.assertTrue(result.reused_parse)
        self.assertEqual(len(self.service.parse_calls), 1)
        self.assertEqual(len(self.service.resolve_calls), 2)

    def test_alignment_mismatch_rejects_resolution(self) -> None:
        bad = make_resolution()
        bad["results"][0]["req_key"] = "main:1"
        with mock.patch.object(
            self.service, "resolve", return_value=bad
        ) as resolve_mock:
            with self.assertRaises(resolution.ReferenceAdapterError) as ctx:
                self._run()
        self.assertEqual(ctx.exception.code, "resolution_alignment_failed")
        self.assertEqual(resolve_mock.call_count, 1)
        loaded = store.load_reference_artifacts(self.output_dir)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.resolution_state, "failed")
        self.assertEqual(loaded.failure["code"], "resolution_alignment_failed")


    def test_evidence_view_and_artifact_keep_safe_candidate_locators_for_excel_and_word(self):
        word_locator = {
            "doc_id": "main",
            "block_id": "main:T2",
            "table_index": 2,
            "row": 2,
            "col": 2,
            "header_row": 1,
            "header_col": 2,
        }
        resolution_doc = make_resolution()
        result = resolution_doc["results"][0]
        result["refs"][0]["candidates"] = [
            {
                "doc_id": "att-0",
                "sheet": "状态发送",
                "range": "C18",
                "header": "C17",
                "evidence_ids": ["E1"],
                "secret_note": "SECRET_CANDIDATE_EXCEL",
            },
            {
                **word_locator,
                "evidence_ids": ["E2"],
                "free_text": "SECRET_CANDIDATE_WORD",
            },
            {
                "doc_id": "main",
                "block_id": "main:T2",
                "table_index": True,
                "row": 0,
                "col": "2",
                "header_row": -1,
                "header_col": 2,
                "evidence_ids": [],
            },
        ]
        result["expected_row_keys"] = ["main/T2/2"]
        result["groups"][0]["row_keys"] = ["main/T2/2"]
        result["evidence"][0]["row_key"] = "main/T2/2"
        result["evidence"][0]["chain"] = [dict(word_locator)]
        result["evidence"][0]["assertions"][0]["locator"] = dict(word_locator)
        self.service.resolution_factory = lambda: copy.deepcopy(resolution_doc)

        stage = self._run()
        expected_candidates = [
            {
                "doc_id": "att-0",
                "sheet": "状态发送",
                "range": "C18",
                "header": "C17",
                "evidence_ids": ["E1"],
            },
            {
                **word_locator,
                "evidence_ids": ["E2"],
            },
            {
                "doc_id": "main",
                "block_id": "main:T2",
                "header_col": 2,
                "evidence_ids": [],
            },
        ]
        view = stage.evidence_view["by_req_key"]["main:0"]
        self.assertEqual(view["refs"][0]["candidates"], expected_candidates)
        self.assertEqual(view["evidence"][0]["chain"], [word_locator])
        self.assertEqual(
            view["evidence"][0]["assertions"][0]["locator"],
            word_locator,
        )
        disk = json.loads(
            (self.output_dir / "reference_evidence.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            disk["by_req_key"]["main:0"]["refs"][0]["candidates"],
            expected_candidates,
        )
        evidence_text = (self.output_dir / "reference_evidence.json").read_text(
            encoding="utf-8"
        )
        for forbidden in ("SECRET_CANDIDATE_EXCEL", "SECRET_CANDIDATE_WORD", "secret_note", "free_text"):
            self.assertNotIn(forbidden, evidence_text)


if __name__ == "__main__":
    unittest.main()
