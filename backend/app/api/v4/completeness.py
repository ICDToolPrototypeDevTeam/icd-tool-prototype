# -*- coding: utf-8 -*-
"""POST /api/v4/completeness-analysis 正向完整性分析上传与任务创建。

正向分析（EoICD → HLR）回答「HLR 是否漏写了某个 EoICD 业务对象」，与反向分析
（HLR → EoICD，正确性比对）互补。字段约定：

- hlr_word_file 必填（.docx 或 .xlsx；V4.1 起正向树支持 Excel 形式的 HLR 需求表）；
- eoicd_publisher_file / eoicd_subscriber_file 二选一（.xlsx）；
- use_mock_llm 由前端可选，由 runner 在本任务线程内绑定运行上下文
  （见 app/runtime_context.py；不写进程 env，支持并发任务）。

正向缺陷修正 #5：analysis_mode 不再由前端指定（删除该字段，前端仍可透传但被忽略）。
分析模式按上传的追溯表自动判定：
  - 未上传追溯表        → full（全量完整性分析）
  - 上传任意张（0-N）    → trace（追溯范围完整性分析）

追溯表为单字段多文件 ``trace_files``（照反向 coverage 端点的 traceability_files
模式）：几张、各是什么表（EoICD↔需求追溯表 / 需求矩阵）由正向树按表头关键字与
需求编号规则自动识别（见 backend/forward/EoICD侧数据处理/config/traceability.yaml），
接口不做配对或张数约束——EPS 是 4 层链（HLR→ERD→SRD→EoICD），需要 3 张表。
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from app.api.v4.coverage import (
    _RequestBudget,
    _original_filename,
    _require_security_level,
    _require_security_levels,
    _save_upload,
)
from app.api.v4.runner import launch_forward_pipeline
from app.api.v4.schemas import V4AnalyzeResponse
from app.audit import catalog
from app.audit.service import elapsed_ms, record_event
from app.auth.deps import current_user
from app.auth.models import User
from app.auth.security_levels import security_levels_label
from app.execution import config as execution_config
from app.job_manager import job_manager
from app.task_quota import QuotaExceeded, ensure_can_submit, submission_slot
from app.v4.config import get_output_root


router = APIRouter()


@router.post('/completeness-analysis', response_model=V4AnalyzeResponse)
async def completeness_analysis(
    hlr_word_file: UploadFile = File(...),
    eoicd_publisher_file: Optional[UploadFile] = File(None),
    eoicd_subscriber_file: Optional[UploadFile] = File(None),
    trace_files: list[UploadFile] = File(default=[]),
    # 系统类型（正向项目）：空 = 按上传文件名自动识别（见 app/forward/projects.py）
    controller_profile: Optional[str] = Form(None),
    # Mock 仅由 .env 的 USE_MOCK_LLM 控制；此字段仅作显式覆盖（None = 不动 env）
    use_mock_llm: Optional[bool] = Form(None),
    # 上传文件密级（每个文件必选）：public / commercial_secret
    hlr_word_file_security_level: str = Form(""),
    eoicd_publisher_file_security_level: str = Form(""),
    eoicd_subscriber_file_security_level: str = Form(""),
    trace_files_security_levels: list[str] = Form(default=[]),
    # 未登录由 fastapi-users 返回 401；归属写入创建的任务（后续任务按 owner_id 隔离）
    user: User = Depends(current_user),
    # 审计用；FastAPI 自动注入，直接调用（测试）时可省略
    request: Request = None,
):
    started = time.perf_counter()
    # 正向尚未接入 Celery Worker：当前部署保留入口，但提交直接 503。
    if not execution_config.forward_enabled():
        record_event(
            request=request,
            category=catalog.CATEGORY_OPERATION,
            module='jobs',
            action='task_create',
            summary='创建完整性分析任务失败：当前部署未启用正向管线',
            user=user,
            target_type='job',
            target_label='完整性分析任务',
            detail={'任务类型': catalog.task_type_label('completeness')},
            result=catalog.RESULT_FAILURE,
            error='当前部署未启用正向管线',
            duration_ms=elapsed_ms(started),
        )
        raise HTTPException(
            status_code=503,
            detail='正向完整性分析在当前部署中未启用（仅启用反向管线）',
        )

    # —— 字段校验 ——
    # V4.1 正向树支持 .docx / .xlsx 两种 HLR 需求文件；字段名沿用 hlr_word_file
    # 以保持既有前端/API 契约不变。
    if not hlr_word_file.filename.lower().endswith((".docx", ".xlsx")):
        raise HTTPException(status_code=422, detail="hlr_word_file must be .docx or .xlsx")

    if eoicd_publisher_file is None and eoicd_subscriber_file is None:
        raise HTTPException(status_code=422, detail="at least one of eoicd_publisher_file or eoicd_subscriber_file is required")

    for ef in (eoicd_publisher_file, eoicd_subscriber_file):
        if ef is not None and not ef.filename.lower().endswith(".xlsx"):
            raise HTTPException(status_code=422, detail=f"{ef.filename} must be .xlsx")

    _require_security_level(hlr_word_file_security_level, "hlr_word_file_security_level")
    if eoicd_publisher_file is not None:
        _require_security_level(
            eoicd_publisher_file_security_level,
            "eoicd_publisher_file_security_level",
        )
    if eoicd_subscriber_file is not None:
        _require_security_level(
            eoicd_subscriber_file_security_level,
            "eoicd_subscriber_file_security_level",
        )
    if trace_files:
        _require_security_levels(
            trace_files_security_levels,
            len(trace_files),
            "trace_files_security_levels",
        )

    # —— 正向缺陷修正 #5：按上传的追溯表自动判定分析模式（0 张 = 全量，≥1 张 = 追溯） ——
    analysis_mode = "trace" if trace_files else "full"

    for tf in trace_files:
        if not tf.filename.lower().endswith(".xlsx"):
            raise HTTPException(status_code=422, detail=f"trace_files: {tf.filename} must be .xlsx")

    # —— 系统类型校验：非空且不在正向项目表内 → 422（与反向 ALLOWED_CONTROLLER_PROFILES 同款早失败） ——
    if controller_profile:
        from app.forward.projects import ForwardProjectError, project_ids, resolve_project

        try:
            controller_profile = resolve_project(controller_profile)
        except ForwardProjectError as e:
            raise HTTPException(status_code=422, detail=f"{e}（可选：{', '.join(project_ids())}）")

    # —— 账号并发配额（ADR-013）：业务用户同时最多 1 个 pending/running 任务 ——
    # 先在上传前快速拒绝；真正权威的检查在 launch 前、进程锁内再做一次。
    ensure_can_submit(user, request=request, task_type="completeness")

    # —— 创建 Job 与目录（正向与反向共用 output/v4/{job_id}/ 结构）——
    # 不登记：保存上传可能抛错（413/422），登记了就会留下停在「等待开始」的
    # 幽灵任务。登记推迟到 launch_forward_pipeline（见 JobManager.new_job）。
    job = job_manager.new_job(
        task_type="completeness",
        owner_id=str(user.id),
        owner_username=user.email,
    )
    job_dir = get_output_root() / 'v4' / job.job_id
    input_dir = job_dir / 'input'
    input_dir.mkdir(parents=True, exist_ok=True)

    # —— 保存上传文件到 input/（与反向同一套流式写盘 + 总预算）——
    budget = _RequestBudget()
    hlr_path = await _save_upload(hlr_word_file, input_dir, budget)
    pub_path = (
        await _save_upload(eoicd_publisher_file, input_dir, budget)
        if eoicd_publisher_file else None
    )
    sub_path = (
        await _save_upload(eoicd_subscriber_file, input_dir, budget)
        if eoicd_subscriber_file else None
    )

    trace_paths: list[Path] = []
    for tf in trace_files:
        trace_paths.append(await _save_upload(tf, input_dir, budget))

    # —— 上传文件密级清单（顺序 = 上传顺序，随任务 manifest 保存供历史/结果展示） ——
    security_level_entries: list[dict] = [
        {
            "slot": "hlr_word_file",
            "name": _original_filename(hlr_word_file.filename or ""),
            "security_level": hlr_word_file_security_level,
        },
    ]
    if eoicd_publisher_file is not None:
        security_level_entries.append({
            "slot": "eoicd_publisher_file",
            "name": _original_filename(eoicd_publisher_file.filename or ""),
            "security_level": eoicd_publisher_file_security_level,
        })
    if eoicd_subscriber_file is not None:
        security_level_entries.append({
            "slot": "eoicd_subscriber_file",
            "name": _original_filename(eoicd_subscriber_file.filename or ""),
            "security_level": eoicd_subscriber_file_security_level,
        })
    for tf, level in zip(trace_files, trace_files_security_levels):
        security_level_entries.append({
            "slot": "trace_files",
            "name": _original_filename(tf.filename or ""),
            "security_level": level,
        })

    audit_detail = {
        '任务编号': job.job_id,
        '任务类型': catalog.task_type_label('completeness'),
        '密级': security_levels_label(
            entry["security_level"] for entry in security_level_entries
        ),
        '系统类型': (
            catalog.profile_label(controller_profile)
            if controller_profile
            else '按文件名自动识别'
        ),
        '分析模式': '追溯范围分析' if analysis_mode == 'trace' else '全量分析',
        'HLR 文件': hlr_path.name,
        'EoICD 发布方文件': pub_path.name if pub_path else '未提供',
        'EoICD 订阅方文件': sub_path.name if sub_path else '未提供',
        '追溯文件数': len(trace_paths),
        '模拟模式': (
            '跟随系统配置' if use_mock_llm is None else ('开启' if use_mock_llm else '关闭')
        ),
    }

    # —— 后台线程跑正向管线 ——
    try:
        with submission_slot(user, request=request, task_type="completeness"):
            launch_forward_pipeline(
                job=job,
                job_dir=job_dir,
                hlr_path=hlr_path,
                publisher_path=pub_path,
                subscriber_path=sub_path,
                analysis_mode=analysis_mode,
                trace_files=tuple(trace_paths),
                use_mock_llm=use_mock_llm,
                controller_profile=controller_profile,
                security_levels=security_level_entries,
            )
    except QuotaExceeded:
        # 上传期间账号可能有另一个任务开始；任务尚未登记，清掉本次目录。
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001
        record_event(
            request=request,
            category=catalog.CATEGORY_OPERATION,
            module='jobs',
            action='task_create',
            summary=f'创建完整性分析任务失败：{type(exc).__name__}',
            user=user,
            target_type='job',
            target_id=job.job_id,
            target_label='完整性分析任务',
            detail=audit_detail,
            result=catalog.RESULT_FAILURE,
            error=str(exc),
            duration_ms=elapsed_ms(started),
        )
        raise

    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='jobs',
        action='task_create',
        summary='创建完整性分析任务',
        user=user,
        target_type='job',
        target_id=job.job_id,
        target_label='完整性分析任务',
        detail=audit_detail,
        duration_ms=elapsed_ms(started),
    )

    return V4AnalyzeResponse(
        job_id=job.job_id,
        status=job.status.value,
        message='V4 正向完整性分析任务已创建',
    )
