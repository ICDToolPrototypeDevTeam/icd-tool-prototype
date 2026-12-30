# -*- coding: utf-8 -*-
"""GET /api/v4/jobs/{job_id}/outputs/* 下载。

ADR-001 Issue A：
- 反向 6 类对外：eoicd-xlsx / consistency/{model} / consensus-xlsx /
  analysis-xlsx；
- {model} 白名单 ∈ {deepseek,minimax,qwen}；非法 → 400。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from app.api.v4.runner import FORWARD_OUTPUT_FILES, V4_OUTPUT_FILES
from app.audit import catalog
from app.audit.service import elapsed_ms, record_event
from app.auth.access import is_valid_job_id, require_job_access
from app.auth.deps import current_user
from app.auth.models import User
from app.job_manager import MANIFEST_NAME, job_manager
from app.v4.config import get_output_root
from app.v4.reporting.output_manifest import (
    PUBLISHER_MARKER,
    read_manifest,
    resolve_manifest_download,
)


router = APIRouter()

ALLOWED_MODELS = {"deepseek", "minimax", "qwen"}

MEDIA_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MEDIA_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# 容器时区常为 UTC；固定东八区偏移，保证文件名中的生成时刻与北京时间一致。
_CN_TZ = timezone(timedelta(hours=8))


def _stamped_name(base_name: str, path: Path) -> str:
    """下载保存名 = 物理文件名 + 产物生成时刻后缀（东八区 YYYYMMDD_HHMM）。

    取产物 mtime 而非下载时刻：同一产物重复下载文件名稳定不变。
    """
    stamp = datetime.fromtimestamp(path.stat().st_mtime, _CN_TZ).strftime('%Y%m%d_%H%M')
    stem, _, ext = base_name.rpartition('.')
    return f'{stem}_{stamp}.{ext}'


def _manifest_task_type(job_dir: Path) -> Optional[str]:
    """读磁盘 manifest 里的 task_type；文件缺失 / JSON 损坏时返回 None。"""
    try:
        data = json.loads((job_dir / MANIFEST_NAME).read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001 — 目录被删、manifest 损坏一律按「不知道」处理
        return None
    task_type = data.get('task_type') if isinstance(data, dict) else None
    return task_type if isinstance(task_type, str) and task_type else None


def _record_download(
    request: Request,
    user: User,
    job_id: str,
    task_type: str,
    file_label: str,
    path: Path,
    started: float,
) -> None:
    """记录一次成功的产物下载；失败（404）不记录。"""
    task_label = catalog.task_type_label(task_type)
    try:
        size_text = catalog.format_bytes(path.stat().st_size)
    except OSError:
        size_text = '未知'
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='outputs',
        action='output_download',
        summary=f'下载{file_label}（{task_label}）',
        user=user,
        target_type='job',
        target_id=job_id,
        target_label=task_label,
        detail={
            '任务编号': job_id,
            '任务类型': task_label,
            '下载文件': file_label,
            '文件大小': size_text,
        },
        duration_ms=elapsed_ms(started),
    )


def _output_root(job_id: str, expected_task_type: str, user: User) -> Path:
    """定位任务的 output 目录；归属或任务类型不符时 404。

    归属校验必须在任何文件存在性判断之前完成：否则非本人可以从 404/200 的差异
    探测他人任务是否存在。非法 job_id 管理员也直接 404，避免拼出
    ``output/v4/`` 之外的路径。

    任务类型的来源按优先级取：**内存**（本进程新建的任务）→ **磁盘 manifest**。
    进程重启后跑完的任务不在内存里（启动扫描只载入未完成的任务），修复前这里
    直接 404，于是「历史结果」点进去全是死链。两者都取不到（上传失败留下的残留
    目录没有 manifest）就不再校验类型：五类产物的文件名互不重名，下面每个下载
    接口按类型取的是各自的文件名，不存在把 A 类任务的产物当 B 类发出去的可能。
    """
    if not is_valid_job_id(job_id):
        raise HTTPException(status_code=404, detail='job not found')
    require_job_access(job_id, user)
    base = get_output_root() / 'v4' / job_id
    job = job_manager.get_job(job_id)
    actual_task_type = job.task_type if job is not None else _manifest_task_type(base)
    if actual_task_type is not None and actual_task_type != expected_task_type:
        raise HTTPException(
            status_code=404,
            detail=f'job task_type is {actual_task_type}, not {expected_task_type}; this output belongs to a different analysis',
        )
    root = base / 'output'
    if not root.exists():
        raise HTTPException(status_code=404, detail='output dir does not exist (job likely failed before pipeline produced files)')
    return root


def _legacy_download_path(root: Path, job_id: str, key: str) -> Optional[Path]:
    """New tasks: old fixed keys are served only through the manifest allowlist.

    Historical tasks keep their original physical-file behaviour.  A partial or
    invalid publication never falls back to bare filesystem existence.
    """
    _manifest, status = read_manifest(root, job_id)
    if status == "ok":
        resolved = resolve_manifest_download(root, job_id, key)
        return resolved[0] if resolved is not None else None
    if status == "invalid" or (root / PUBLISHER_MARKER).exists():
        return None
    candidate = root / V4_OUTPUT_FILES[key]
    return candidate if candidate.is_file() else None


@router.get('/jobs/{job_id}/outputs/manifest/{key}')
def download_manifest_report(
    job_id: str,
    key: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    started = time.perf_counter()
    root = _output_root(job_id, "correctness", user)
    resolved = resolve_manifest_download(root, job_id, key)
    if resolved is None:
        raise HTTPException(status_code=404, detail='report unavailable')
    path, artifact = resolved
    filename = _stamped_name(artifact["filename"], path)
    _record_download(request, user, job_id, "correctness", artifact["label"], path, started)
    return FileResponse(path=path, filename=filename, media_type=MEDIA_XLSX)


@router.get('/jobs/{job_id}/outputs/eoicd-xlsx')
def download_eoicd_xlsx(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    started = time.perf_counter()
    root = _output_root(job_id, "correctness", user)
    f = _legacy_download_path(root, job_id, "eoicd_xlsx")
    if f is None:
        raise HTTPException(status_code=404, detail='eoicd xlsx not generated (job may be running or failed)')
    filename = _stamped_name(V4_OUTPUT_FILES["eoicd_xlsx"], f)
    _record_download(
        request, user, job_id, "correctness",
        "EoICD 条目化需求.xlsx", f, started,
    )
    return FileResponse(
        path=f,
        filename=filename,
        media_type=MEDIA_XLSX,
    )


@router.get('/jobs/{job_id}/outputs/consensus-xlsx')
def download_consensus_xlsx(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    started = time.perf_counter()
    root = _output_root(job_id, "correctness", user)
    f = _legacy_download_path(root, job_id, "consensus_xlsx")
    if f is None:
        raise HTTPException(status_code=404, detail='consensus xlsx not generated (job may be running or failed)')
    filename = _stamped_name(V4_OUTPUT_FILES["consensus_xlsx"], f)
    _record_download(
        request, user, job_id, "correctness",
        "EoICD与SWHLR多模型差异分析报告.xlsx", f, started,
    )
    return FileResponse(
        path=f,
        filename=filename,
        media_type=MEDIA_XLSX,
    )


@router.get('/jobs/{job_id}/outputs/analysis-xlsx')
def download_analysis_xlsx(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    started = time.perf_counter()
    root = _output_root(job_id, "correctness", user)
    f = _legacy_download_path(root, job_id, "analysis_xlsx")
    if f is None:
        raise HTTPException(
            status_code=404,
            detail='analysis xlsx not generated (job may be running or failed)',
        )
    filename = _stamped_name(V4_OUTPUT_FILES["analysis_xlsx"], f)
    _record_download(
        request, user, job_id, "correctness",
        "EoICD与SWHLR不一致问题清单.xlsx", f, started,
    )
    return FileResponse(
        path=f,
        filename=filename,
        media_type=MEDIA_XLSX,
    )


@router.get('/jobs/{job_id}/outputs/consistency/{model}')
def download_consistency_xlsx(
    job_id: str,
    model: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    started = time.perf_counter()
    if model not in ALLOWED_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"invalid model: {model}; allowed: deepseek|minimax|qwen",
        )
    root = _output_root(job_id, "correctness", user)
    key = f"consistency_{model}_xlsx"
    if key not in V4_OUTPUT_FILES:
        raise HTTPException(status_code=400, detail=f"unknown output kind: {key}")
    f = _legacy_download_path(root, job_id, key)
    if f is None:
        raise HTTPException(
            status_code=404,
            detail=f'consistency {model} xlsx not generated (job may be running or failed)',
        )
    filename = _stamped_name(V4_OUTPUT_FILES[key], f)
    _record_download(
        request, user, job_id, "correctness",
        f'{catalog.model_label(model)} 一致性报告.xlsx', f, started,
    )
    return FileResponse(
        path=f,
        filename=filename,
        media_type=MEDIA_XLSX,
    )


@router.get('/jobs/{job_id}/outputs/forward-xlsx')
def download_forward_xlsx(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    started = time.perf_counter()
    root = _output_root(job_id, "completeness", user)
    f = root / FORWARD_OUTPUT_FILES["forward_xlsx"]
    if not f.exists():
        raise HTTPException(status_code=404, detail='forward xlsx not generated (job may be running or failed)')
    filename = _stamped_name(FORWARD_OUTPUT_FILES["forward_xlsx"], f)
    _record_download(
        request, user, job_id, "completeness",
        "完整性分析结果.xlsx", f, started,
    )
    return FileResponse(
        path=f,
        filename=filename,
        media_type=MEDIA_XLSX,
    )


@router.get('/jobs/{job_id}/outputs/forward-docx')
def download_forward_docx(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    started = time.perf_counter()
    root = _output_root(job_id, "completeness", user)
    f = root / FORWARD_OUTPUT_FILES["forward_docx"]
    if not f.exists():
        raise HTTPException(status_code=404, detail='forward docx not generated (job may be running or failed)')
    filename = _stamped_name(FORWARD_OUTPUT_FILES["forward_docx"], f)
    _record_download(
        request, user, job_id, "completeness",
        "完整性分析报告.docx", f, started,
    )
    return FileResponse(
        path=f,
        filename=filename,
        media_type=MEDIA_DOCX,
    )
