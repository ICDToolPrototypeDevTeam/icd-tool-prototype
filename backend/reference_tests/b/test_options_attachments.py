# -*- coding: utf-8 -*-
"""B-P0-1 / B-P0-2: reference options and attachment snapshot contract tests."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app.v4.reference_integration.options import (
    DEFAULT_REFERENCE_OPTIONS,
    ReferenceRuntimeLimits,
    ReferenceValidationError,
    normalize_reference_options,
    parse_reference_options_form,
    reference_options_digest,
    runtime_limits_from_env,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_standard_zip(path: Path, entry: str = "word/document.xml", body: bytes = b"ok") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(entry, body)


def _write_backslash_zip(path: Path, entry: str = "word\\document.xml", body: bytes = b"ok") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    slash_name = entry.replace("\\", "/")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(slash_name, body)
    # CPython's writer normalizes entry names on Windows; rewrite the raw
    # headers with the same-length backslash form to emulate WPS output.
    raw = path.read_bytes().replace(
        slash_name.encode("ascii"), slash_name.replace("/", "\\").encode("ascii")
    )
    path.write_bytes(raw)


class ReferenceOptionsTests(unittest.TestCase):
    def test_missing_form_defaults_to_disabled_and_preserves_legacy_behavior(self):
        self.assertEqual(parse_reference_options_form(None), DEFAULT_REFERENCE_OPTIONS)
        self.assertEqual(parse_reference_options_form(""), DEFAULT_REFERENCE_OPTIONS)
        options = parse_reference_options_form(None)
        self.assertFalse(options["enabled"])
        self.assertEqual(
            options,
            {
                "enabled": False,
                "same_document": True,
                "cross_document": True,
                "enable_rule_detection": True,
                "enable_llm_detection": True,
                "enable_semantic_search": False,
                "max_reference_depth": 3,
                "max_candidate_blocks": 10,
                "enable_evidence_validation": True,
                "preserve_original_content": True,
            },
        )

    def test_unknown_key_and_strict_type_rejected(self):
        cases = [
            {"unknown": 1},
            {"max_reference_depth": True},
            {"enabled": 1},
            {"enabled": "true"},
            {"max_reference_depth": -1},
            {"max_candidate_blocks": 0},
            {"max_candidate_blocks": "10"},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ReferenceValidationError) as ctx:
                    parse_reference_options_form(json.dumps(payload))
                self.assertTrue(str(ctx.exception.code))

    def test_invalid_json_and_non_object_rejected(self):
        for raw in ("{bad json", "[]", "null", "\"x\""):
            with self.subTest(raw=raw):
                with self.assertRaises(ReferenceValidationError):
                    parse_reference_options_form(raw)

    def test_preserve_original_content_and_evidence_validation_false_rejected(self):
        for key in ("preserve_original_content", "enable_evidence_validation"):
            with self.subTest(key=key):
                with self.assertRaises(ReferenceValidationError) as ctx:
                    normalize_reference_options({"enabled": True, key: False})
                self.assertEqual(ctx.exception.code, "unsupported_option_value")

    def test_semantic_search_true_rejected_without_vector_backend(self):
        with self.assertRaises(ReferenceValidationError) as ctx:
            normalize_reference_options({"enabled": True, "enable_semantic_search": True})
        self.assertEqual(ctx.exception.code, "semantic_search_unsupported")
        with self.assertRaises(ValueError):
            normalize_reference_options({"enabled": True, "enable_semantic_search": True})

    def test_explicit_values_normalized_and_key_order_independent(self):
        first = normalize_reference_options(
            {
                "enabled": True,
                "same_document": False,
                "max_reference_depth": 2,
                "max_candidate_blocks": 5,
            }
        )
        second = normalize_reference_options(
            {
                "max_candidate_blocks": 5,
                "max_reference_depth": 2,
                "same_document": False,
                "enabled": True,
            }
        )
        self.assertEqual(first, second)
        self.assertEqual(first["max_reference_depth"], 2)
        self.assertFalse(first["same_document"])
        self.assertTrue(first["preserve_original_content"])

    def test_digest_is_key_order_independent_and_changes_with_value(self):
        a = normalize_reference_options({"enabled": True})
        b = normalize_reference_options({"enabled": True})
        self.assertEqual(reference_options_digest(a), reference_options_digest(b))
        c = normalize_reference_options({"enabled": True, "max_candidate_blocks": 11})
        self.assertNotEqual(reference_options_digest(a), reference_options_digest(c))
        self.assertEqual(len(reference_options_digest(a)), 64)

    def test_runtime_limits_defaults_and_env_override(self):
        limits = runtime_limits_from_env({})
        self.assertIsInstance(limits, ReferenceRuntimeLimits)
        self.assertEqual(limits.reference_max_unit_rows, 200)
        self.assertEqual(limits.reference_max_units_per_requirement, 1000)
        self.assertEqual(limits.reference_invoke_retries, 2)
        overridden = runtime_limits_from_env(
            {
                "REFERENCE_MAX_UNIT_ROWS": "50",
                "REFERENCE_MAX_UNITS_PER_REQUIREMENT": "12",
                "REFERENCE_INVOKE_CONCURRENCY": "3",
                "REFERENCE_INVOKE_TIMEOUT_S": "5",
                "REFERENCE_INVOKE_RETRIES": "1",
            }
        )
        self.assertEqual(overridden.reference_max_unit_rows, 50)
        self.assertEqual(overridden.reference_max_units_per_requirement, 12)
        self.assertEqual(overridden.reference_invoke_concurrency, 3)
        self.assertEqual(overridden.reference_invoke_timeout_s, 5.0)
        self.assertEqual(overridden.reference_invoke_retries, 1)


class AttachmentOptionsParsingTests(unittest.TestCase):
    def test_missing_form_yields_archive_only_defaults_per_file(self):
        from app.v4.reference_integration.attachments import (
            parse_attachment_options_form,
        )

        off = {"selected": False, "model_allowed": False, "report_allowed": False}
        self.assertEqual(parse_attachment_options_form(None, 0), [])
        self.assertEqual(parse_attachment_options_form("", 2), [off, off])
        self.assertEqual(parse_attachment_options_form("   ", 1), [off])

    def test_explicit_options_parsed_and_missing_keys_default_false(self):
        from app.v4.reference_integration.attachments import (
            parse_attachment_options_form,
        )

        parsed = parse_attachment_options_form(
            json.dumps([{"selected": True, "report_allowed": True}, {}]), 2
        )
        self.assertEqual(
            parsed,
            [
                {"selected": True, "model_allowed": False, "report_allowed": True},
                {"selected": False, "model_allowed": False, "report_allowed": False},
            ],
        )

    def test_misaligned_out_of_range_and_unknown_keys_rejected(self):
        from app.v4.reference_integration.attachments import (
            parse_attachment_options_form,
        )

        cases = [
            (json.dumps([]), 1),
            (json.dumps([{"selected": False}, {"selected": False}]), 1),
            (json.dumps([{"selected": False}, {"selected": False}]), 0),
            ("not json", 1),
            (json.dumps({"selected": True}), 1),
            (json.dumps([{"selected": "true"}]), 1),
            (json.dumps([{"selected": 1}]), 1),
            (json.dumps([{"selected": True, "extra": False}]), 1),
            (json.dumps([{"index": 0, "selected": True}]), 1),
            (json.dumps([None]), 1),
        ]
        for raw, count in cases:
            with self.subTest(raw=raw, count=count):
                with self.assertRaises(ReferenceValidationError) as ctx:
                    parse_attachment_options_form(raw, count)
                self.assertTrue(ctx.exception.code)


class AttachmentSnapshotTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.job_dir = Path(self._tmp.name) / "job"
        self.attach_dir = self.job_dir / "input" / "attachment"
        self.attach_dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _enabled_options(self):
        return normalize_reference_options({"enabled": True})

    def _uploaded(self, name: str, filename: str, content: bytes | None = None) -> dict:
        p = self.attach_dir / name
        if content is None:
            _write_standard_zip(p)
        else:
            p.write_bytes(content)
        return {
            "path": p.relative_to(self.job_dir).as_posix(),
            "name": filename,
            "size": p.stat().st_size,
        }

    def test_supported_attachment_normalized_sha_and_unsupported_pdf_passed_raw(self):
        from app.v4.reference_integration.attachments import (
            approved_attachments_for_service,
            build_attachment_snapshots,
        )

        # Non-standard OOXML (backslash entry) must be normalized before hashing.
        xlsx = self.attach_dir / "dict.xlsx"
        _write_backslash_zip(xlsx, entry="xl\\workbook.xml")
        raw_sha = _sha256(xlsx)
        pdf = self.attach_dir / "notes.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        std = self.attach_dir / "std.docx"
        _write_standard_zip(std, entry="word/document.xml", body=b"std")

        uploaded = [
            {
                "path": xlsx.relative_to(self.job_dir).as_posix(),
                "name": "设备数据字典.xlsx",
                "size": xlsx.stat().st_size,
            },
            {
                "path": pdf.relative_to(self.job_dir).as_posix(),
                "name": "说明.pdf",
                "size": pdf.stat().st_size,
            },
            {
                "path": std.relative_to(self.job_dir).as_posix(),
                "name": "标准.docx",
                "size": std.stat().st_size,
            },
        ]
        options = [
            {"selected": True, "model_allowed": True, "report_allowed": True},
            {"selected": True, "model_allowed": False, "report_allowed": True},
            {"selected": True, "model_allowed": True, "report_allowed": False},
        ]
        snapshots = build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=uploaded,
            option_items=options,
            security_levels=["public", "commercial_secret", "public"],
            reference_options=self._enabled_options(),
            enabled=True,
        )
        self.assertEqual([s["doc_id"] for s in snapshots], ["att-0", "att-1", "att-2"])
        first = snapshots[0]
        self.assertEqual(first["normalization"], "normalized")
        self.assertTrue(first["supported"])
        self.assertEqual(first["path"], uploaded[0]["path"])
        normalized_file = self.job_dir / first["service_path"]
        self.assertIn("_normalized", str(normalized_file))
        self.assertTrue(normalized_file.is_file())
        self.assertEqual(first["sha256"], _sha256(normalized_file))
        self.assertNotEqual(first["sha256"], raw_sha)
        self.assertTrue(xlsx.is_file(), "original upload must be preserved")

        second = snapshots[1]
        self.assertEqual(second["normalization"], "unsupported_format")
        self.assertFalse(second["supported"])
        self.assertEqual(second["service_path"], uploaded[1]["path"])
        self.assertEqual(second["sha256"], _sha256(pdf))

        third = snapshots[2]
        self.assertEqual(third["normalization"], "original")
        self.assertTrue(third["supported"])
        self.assertEqual(third["sha256"], _sha256(std))

        approved = approved_attachments_for_service(
            self.job_dir, snapshots, self._enabled_options()
        )
        self.assertEqual(len(approved), 3)
        self.assertEqual(
            set(approved[0].keys()),
            {"doc_id", "name", "path", "sha256", "model_allowed", "report_allowed"},
        )
        self.assertEqual(Path(approved[0]["path"]), normalized_file.resolve())
        self.assertEqual(Path(approved[1]["path"]), pdf.resolve())
        self.assertEqual(Path(approved[2]["path"]), std.resolve())
        self.assertFalse(approved[1]["model_allowed"])
        self.assertTrue(approved[1]["report_allowed"])
        self.assertTrue(approved[2]["model_allowed"])
        self.assertFalse(approved[2]["report_allowed"])

    def test_duplicate_names_get_distinct_stable_doc_ids_paths_and_hashes(self):
        from app.v4.reference_integration.attachments import (
            build_attachment_snapshots,
            parse_attachment_options_form,
        )

        first = self._uploaded("设备.xlsx", "设备.xlsx", content=b"first-bytes")
        second = self._uploaded("设备_1.xlsx", "设备.xlsx", content=b"second-bytes")
        # Both are non-OOXML bytes; supported extension still snapshots bytes raw
        # because ensure_standard_zip only rewrites backslash-entry packages.
        opts = parse_attachment_options_form(
            json.dumps([
                {"selected": True, "model_allowed": True, "report_allowed": False},
                {"selected": True, "model_allowed": False, "report_allowed": True},
            ]),
            2,
        )
        snaps = build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[first, second],
            option_items=opts,
            security_levels=["public", "public"],
            reference_options=self._enabled_options(),
            enabled=True,
        )
        self.assertEqual([s["doc_id"] for s in snaps], ["att-0", "att-1"])
        self.assertEqual([s["name"] for s in snaps], ["设备.xlsx", "设备.xlsx"])
        self.assertNotEqual(snaps[0]["path"], snaps[1]["path"])
        self.assertNotEqual(snaps[0]["sha256"], snaps[1]["sha256"])
        self.assertEqual(snaps[0]["sha256"], hashlib.sha256(b"first-bytes").hexdigest())

    def test_selected_false_forces_subsidiary_permissions_and_only_selected_passed(self):
        from app.v4.reference_integration.attachments import (
            approved_attachments_for_service,
            build_attachment_snapshots,
        )

        archive = self._uploaded("archive.xlsx", "archive.xlsx")
        selected = self._uploaded("selected.xlsx", "selected.xlsx")
        snaps = build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[archive, selected],
            option_items=[
                {"selected": False, "model_allowed": True, "report_allowed": True},
                {"selected": True, "model_allowed": False, "report_allowed": True},
            ],
            security_levels=["public", "commercial_secret"],
            reference_options=self._enabled_options(),
            enabled=True,
        )
        self.assertFalse(snaps[0]["selected"])
        self.assertFalse(snaps[0]["model_allowed"])
        self.assertFalse(snaps[0]["report_allowed"])
        self.assertIsNone(snaps[0]["sha256"])
        self.assertEqual(snaps[0]["normalization"], "unselected")
        self.assertTrue(snaps[1]["selected"])
        self.assertFalse(snaps[1]["model_allowed"])
        self.assertTrue(snaps[1]["report_allowed"])
        approved = approved_attachments_for_service(
            self.job_dir, snaps, self._enabled_options()
        )
        self.assertEqual([a["doc_id"] for a in approved], ["att-1"])

    def test_enabled_false_with_explicit_permission_true_rejected(self):
        from app.v4.reference_integration.attachments import (
            build_attachment_snapshots,
            validate_attachment_options_for_reference,
        )

        disabled = normalize_reference_options({})
        for key in ("selected", "model_allowed", "report_allowed"):
            item = {"selected": False, "model_allowed": False, "report_allowed": False}
            item[key] = True
            with self.subTest(key=key):
                with self.assertRaises(ReferenceValidationError) as ctx:
                    validate_attachment_options_for_reference([item], disabled)
                self.assertEqual(ctx.exception.code, "reference_disabled_permissions")
                with self.assertRaises(ReferenceValidationError):
                    build_attachment_snapshots(
                        job_dir=self.job_dir,
                        uploaded=[self._uploaded("a.xlsx", "a.xlsx")],
                        option_items=[item],
                        security_levels=["public"],
                        reference_options=disabled,
                        enabled=False,
                    )
        # Disabled + all-false options stays archive-only and approves nothing.
        snaps = build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[self._uploaded("a.xlsx", "a.xlsx")],
            option_items=[
                {"selected": False, "model_allowed": False, "report_allowed": False}
            ],
            security_levels=["public"],
            reference_options=disabled,
            enabled=False,
        )
        self.assertEqual(snaps[0]["normalization"], "disabled")
        self.assertIsNone(snaps[0]["sha256"])
        from app.v4.reference_integration.attachments import (
            approved_attachments_for_service,
        )

        self.assertEqual(approved_attachments_for_service(self.job_dir, snaps, disabled), [])

    def test_normalization_failure_is_isolated_and_main_not_interrupted(self):
        from app.v4.reference_integration.attachments import (
            approved_attachments_for_service,
            build_attachment_snapshots,
        )

        uploaded = [self._uploaded("broken.xlsx", "broken.xlsx", content=b"PK broken")]
        with mock.patch(
            "app.v4.reference_integration.attachments.ensure_standard_zip",
            side_effect=OSError("boom C:\\secret\\path"),
        ):
            snaps = build_attachment_snapshots(
                job_dir=self.job_dir,
                uploaded=uploaded,
                option_items=[
                    {"selected": True, "model_allowed": True, "report_allowed": True}
                ],
                security_levels=["public"],
                reference_options=self._enabled_options(),
                enabled=True,
            )
        self.assertEqual(snaps[0]["normalization"], "failed")
        self.assertEqual(snaps[0]["normalization_error"], "attachment_normalization_failed")
        # Safe reason code only; never leaks exception text / filesystem path.
        serialized = json.dumps(snaps[0], ensure_ascii=False)
        self.assertNotIn("secret", serialized)
        self.assertEqual(snaps[0]["sha256"], hashlib.sha256(b"PK broken").hexdigest())
        approved = approved_attachments_for_service(
            self.job_dir, snaps, self._enabled_options()
        )
        # A receives the original path and isolates the parse failure itself.
        self.assertEqual(len(approved), 1)
        self.assertEqual(Path(approved[0]["path"]), (self.attach_dir / "broken.xlsx").resolve())

    def test_main_snapshot_normalizes_and_hashes(self):
        from app.v4.reference_integration.attachments import build_main_snapshot

        main = self.job_dir / "input" / "hlr.docx"
        _write_backslash_zip(main, entry="word\\document.xml", body=b"hlr")
        snap = build_main_snapshot(
            self.job_dir, main, reference_options=self._enabled_options(), enabled=True
        )
        self.assertEqual(snap["doc_id"], "main")
        self.assertEqual(snap["path"], "input/hlr.docx")
        self.assertEqual(snap["normalization"], "normalized")
        service_file = self.job_dir / snap["service_path"]
        self.assertTrue(service_file.is_file())
        self.assertEqual(snap["sha256"], _sha256(service_file))
        # Disabled does not normalize or hash.
        disabled = build_main_snapshot(
            self.job_dir,
            main,
            reference_options=normalize_reference_options({}),
            enabled=False,
        )
        self.assertIsNone(disabled)

    def test_recheck_detects_hash_change_missing_and_unselected_not_read(self):
        from app.v4.reference_integration.attachments import (
            build_attachment_snapshots,
            recheck_attachment_snapshot,
        )

        ok = self._uploaded("ok.xlsx", "ok.xlsx")
        archived = self._uploaded("arch.xlsx", "arch.xlsx")
        snaps = build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[ok, archived],
            option_items=[
                {"selected": True, "model_allowed": True, "report_allowed": True},
                {"selected": False, "model_allowed": False, "report_allowed": False},
            ],
            security_levels=["public", "public"],
            reference_options=self._enabled_options(),
            enabled=True,
        )
        valid, errors, invalidate = recheck_attachment_snapshot(self.job_dir, snaps)
        self.assertEqual(errors, [])
        self.assertFalse(invalidate)
        self.assertEqual(len(valid), 2)

        # Removing an archived/unselected attachment does not invalidate resolution.
        (self.job_dir / archived["path"]).unlink()
        valid, errors, invalidate = recheck_attachment_snapshot(self.job_dir, snaps)
        self.assertFalse(invalidate)
        self.assertIn("attachment_missing", {e["code"] for e in errors})

        # Changing a selected attachment's bytes invalidates resolution.
        target = self.job_dir / ok["path"]
        target.write_bytes(b"changed-bytes")
        valid, errors, invalidate = recheck_attachment_snapshot(self.job_dir, snaps)
        self.assertTrue(invalidate)
        self.assertIn("attachment_sha_mismatch", {e["code"] for e in errors})
        self.assertNotIn("secret", json.dumps(errors))
        # Error payload must not contain absolute paths or file names.
        self.assertNotIn("ok.xlsx", json.dumps(errors, ensure_ascii=False))

        # Missing selected attachment invalidates and reports a safe code.
        target.unlink()
        valid, errors, invalidate = recheck_attachment_snapshot(self.job_dir, snaps)
        self.assertTrue(invalidate)
        self.assertIn("attachment_missing", {e["code"] for e in errors})

    def test_invalid_snapshot_permissions_and_security_codes(self):
        from app.v4.reference_integration.attachments import build_attachment_snapshots, recheck_attachment_snapshot

        u = self._uploaded("a.xlsx", "a.xlsx")
        snaps = build_attachment_snapshots(
            job_dir=self.job_dir,
            uploaded=[u],
            option_items=[
                {"selected": True, "model_allowed": True, "report_allowed": True}
            ],
            security_levels=["public"],
            reference_options=self._enabled_options(),
            enabled=True,
        )
        bad_security = [dict(snaps[0], security_level="unknown")]
        _, errors, invalidate = recheck_attachment_snapshot(self.job_dir, bad_security)
        self.assertTrue(invalidate)
        self.assertIn("attachment_security_invalid", {e["code"] for e in errors})

        bad_perm = [dict(snaps[0], selected=False, model_allowed=True)]
        _, errors, invalidate = recheck_attachment_snapshot(self.job_dir, bad_perm)
        self.assertIn("attachment_permissions_invalid", {e["code"] for e in errors})


if __name__ == "__main__":
    unittest.main()
