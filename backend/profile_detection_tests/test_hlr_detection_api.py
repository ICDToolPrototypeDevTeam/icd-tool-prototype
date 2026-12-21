# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException
from starlette.datastructures import UploadFile

from app.api.v4 import hlr_detection
from profile_detection_tests.support import ams_table, write_docx


class HlrDetectionApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _upload(self, filename: str, data: bytes) -> UploadFile:
        return UploadFile(file=io.BytesIO(data), filename=filename)

    def _call(self, upload: UploadFile):
        return asyncio.run(
            hlr_detection.detect_hlr_profile_api(file=upload, _user=None)
        )

    def test_resolved_response_contract(self) -> None:
        source = write_docx(self.tmp / "ams.docx", title="环控", tables=[ams_table()])
        response = self._call(self._upload("ams.docx", source.read_bytes()))
        self.assertEqual(response.status, "resolved")
        self.assertEqual(response.recommended, "ams")
        self.assertEqual(response.confidence, "high")
        self.assertEqual(response.candidates[0].profile, "ams")
        self.assertTrue(response.candidates[0].evidence)

    def test_unknown_is_200_result_not_error(self) -> None:
        source = write_docx(
            self.tmp / "notes.docx",
            title="会议纪要",
            tables=[[["姓名", "任务"], ["张三", "整理文档"]]],
        )
        response = self._call(self._upload("notes.docx", source.read_bytes()))
        self.assertEqual(response.status, "unknown")
        self.assertIsNone(response.recommended)

    def test_unsupported_extension_is_422(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            self._call(self._upload("requirements.pdf", b"%PDF-1.4"))
        self.assertEqual(ctx.exception.status_code, 422)

    def test_corrupt_file_is_422(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            self._call(self._upload("broken.docx", b"not a docx"))
        self.assertEqual(ctx.exception.status_code, 422)

    def test_oversized_upload_is_413(self) -> None:
        with mock.patch.object(hlr_detection, "_MAX_UPLOAD_BYTES", 4):
            with self.assertRaises(HTTPException) as ctx:
                self._call(self._upload("big.docx", b"123456789"))
        self.assertEqual(ctx.exception.status_code, 413)


if __name__ == "__main__":
    unittest.main()
