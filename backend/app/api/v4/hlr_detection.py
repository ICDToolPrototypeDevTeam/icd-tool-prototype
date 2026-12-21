# -*- coding: utf-8 -*-
"""上传前 HLR 系统类型识别预览 API。

- POST /api/v4/hlr/detect-profile
- 只读取临时文件并运行确定性评分：不创建任务、不写输出目录、不调用 LLM/profile hook；
- 返回 resolved / ambiguous / unknown 均为 200；损坏或不支持的文件映射为 422，
  超过 50MB 映射为 413。
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api.v4.schemas import (
    V4HLRDetectionCandidate,
    V4HLRDetectionEvidence,
    V4HLRDetectionResponse,
)
from app.auth.deps import current_user
from app.auth.models import User
from app.v4.profile_detection import (
    ProfileDetectionFileError,
    detect_hlr_profile,
)


router = APIRouter()

_ALLOWED_SUFFIXES = (".docx", ".xlsx")
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_UPLOAD_CHUNK_SIZE = 1024 * 1024


def _require_hlr_suffix(filename: str | None) -> str:
    if not filename:
        raise HTTPException(
            status_code=422,
            detail="上传文件缺少文件名，请选择 .docx 或 .xlsx 文件",
        )
    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=422,
            detail="仅支持 .docx / .xlsx 文件，请转换格式后重试",
        )
    return suffix


async def _write_upload(file: UploadFile, path: Path) -> None:
    """分块写入临时文件；超过大小上限立即返回 413。"""
    total = 0
    with path.open("wb") as fh:
        while True:
            chunk = await file.read(_UPLOAD_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="文件过大，请上传不超过 50 MB 的 HLR 文件",
                )
            fh.write(chunk)


@router.post('/hlr/detect-profile', response_model=V4HLRDetectionResponse)
async def detect_hlr_profile_api(
    file: UploadFile = File(...),
    _user: User = Depends(current_user),
) -> V4HLRDetectionResponse:
    """识别上传 HLR 文件可能归属的内置系统类型（上传前预览，不创建任务）。"""
    suffix = _require_hlr_suffix(file.filename)
    filename = Path((file.filename or "").replace("\\", "/")).name
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / f"detect{suffix}"
        await _write_upload(file, path)
        try:
            result = await run_in_threadpool(
                detect_hlr_profile,
                path,
                original_filename=filename,
            )
        except ProfileDetectionFileError as exc:
            raise HTTPException(
                status_code=422,
                detail="无法解析该 HLR 文件，请确认文件为有效的 .docx / .xlsx",
            ) from exc

    return V4HLRDetectionResponse(
        status=result.status,
        recommended=result.recommended,
        confidence=result.confidence,
        candidates=[
            V4HLRDetectionCandidate(
                profile=candidate.profile,
                display_name=candidate.display_name,
                score=candidate.score,
                evidence=[
                    V4HLRDetectionEvidence(kind=item.kind, text=item.text)
                    for item in candidate.evidence
                ],
            )
            for candidate in result.candidates
        ],
        message=result.message,
    )
