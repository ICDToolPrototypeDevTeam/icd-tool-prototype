# -*- coding: utf-8 -*-
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.v4.profile_detection import (
    AUTO_DETECTABLE_PROFILES,
    ProfileDetectionFileError,
    detect_hlr_profile,
)
from profile_detection_tests.support import (
    ambiguous_table,
    ams_table,
    fgmc_table,
    hscu_table,
    rpdu_rows,
    write_docx,
    write_xlsx,
)


class ProfileDetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_resolves_builtin_word_profiles(self) -> None:
        cases = [
            ("ams", ams_table(), "环控系统需求.docx"),
            ("fgmc", fgmc_table(), "燃油系统需求.docx"),
            ("hscu", hscu_table(), "液压系统需求.docx"),
        ]
        for expected, table, filename in cases:
            with self.subTest(profile=expected):
                path = write_docx(self.tmp / filename, title="系统需求", tables=[table])
                result = detect_hlr_profile(path, original_filename=filename)
                self.assertEqual(result.status, "resolved")
                self.assertEqual(result.recommended, expected)
                self.assertEqual(result.confidence, "high")
                self.assertEqual(result.candidates[0].profile, expected)

    def test_resolves_rpdu_excel(self) -> None:
        path = write_xlsx(
            self.tmp / "RPDU软高需求.xlsx",
            sheets={"需求": rpdu_rows()},
        )
        result = detect_hlr_profile(path, original_filename=path.name)
        self.assertEqual(result.status, "resolved")
        self.assertEqual(result.recommended, "rpdu")
        self.assertEqual(result.confidence, "high")

    def test_ambiguous_without_distinctive_id_prefix(self) -> None:
        path = write_docx(
            self.tmp / "unknown-system.docx",
            title="系统需求",
            tables=[ambiguous_table()],
        )
        result = detect_hlr_profile(path, original_filename=path.name)
        self.assertEqual(result.status, "ambiguous")
        self.assertIsNone(result.recommended)
        self.assertIn("ams", [c.profile for c in result.candidates])
        self.assertIn("hscu", [c.profile for c in result.candidates])

    def test_unrelated_document_is_unknown(self) -> None:
        path = write_docx(
            self.tmp / "notes.docx",
            title="会议纪要",
            tables=[[["姓名", "任务"], ["张三", "整理文档"]]],
        )
        result = detect_hlr_profile(path, original_filename=path.name)
        self.assertEqual(result.status, "unknown")
        self.assertIsNone(result.recommended)
        self.assertEqual(result.candidates, ())

    def test_generic_and_fsecu_never_candidates(self) -> None:
        path = write_docx(
            self.tmp / "ams.docx",
            title="环控系统",
            tables=[ams_table()],
        )
        result = detect_hlr_profile(path, original_filename=path.name)
        ids = {c.profile for c in result.candidates}
        self.assertTrue(ids <= set(AUTO_DETECTABLE_PROFILES))
        self.assertNotIn("generic", ids)
        self.assertNotIn("fsecu", ids)

    def test_misleading_filename_does_not_override_content(self) -> None:
        filename = "液压系统_HSCU_需求.docx"
        path = write_docx(self.tmp / filename, title="液压系统需求", tables=[fgmc_table()])
        result = detect_hlr_profile(path, original_filename=filename)
        self.assertEqual(result.status, "resolved")
        self.assertEqual(result.recommended, "fgmc")

    def test_filename_alone_cannot_resolve(self) -> None:
        filename = "FGMC_燃油_需求.docx"
        path = write_docx(
            self.tmp / filename,
            title="会议纪要",
            tables=[[["姓名", "任务"], ["张三", "整理文档"]]],
        )
        result = detect_hlr_profile(path, original_filename=filename)
        self.assertNotEqual(result.status, "resolved")
        self.assertIsNone(result.recommended)

    def test_evidence_does_not_leak_requirement_text(self) -> None:
        sentinel = "机密需求正文_SENTINEL_12345"
        path = write_docx(
            self.tmp / "fgmc.docx",
            title="燃油系统需求",
            tables=[fgmc_table(sentinel)],
        )
        result = detect_hlr_profile(path, original_filename=path.name)
        texts = [
            evidence.text
            for candidate in result.candidates
            for evidence in candidate.evidence
        ]
        self.assertTrue(texts)
        self.assertFalse(any(sentinel in text for text in texts))

    def test_corrupt_file_raises_domain_error(self) -> None:
        path = self.tmp / "broken.docx"
        path.write_bytes(b"not a zip file")
        with self.assertRaises(ProfileDetectionFileError):
            detect_hlr_profile(path, original_filename=path.name)


if __name__ == "__main__":
    unittest.main()
