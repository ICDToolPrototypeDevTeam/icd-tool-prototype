# -*- coding: utf-8 -*-
"""任务状态 / 结果查询 + 中断任务列表与继续/放弃。

- GET  /api/v4/jobs/{job_id}          状态查询
- GET  /api/v4/jobs/{job_id}/result   结果查询
- GET  /api/v4/jobs                   任务列表（可选 status / task_type 过滤）
- POST /api/v4/jobs/{job_id}/resume   继续被中断/被终止的任务（按参数快照重新执行）
- POST /api/v4/jobs/{job_id}/abandon  放弃被中断/被终止的任务（不删除文件）
- POST /api/v4/jobs/{job_id}/cancel  终止运行中的任务（不删除文件）
- GET  /api/v4/jobs/{job_id}/logs    任务日志增量拉取
"""
from __future__ import annotations

import time
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.v4.runner import (
    _merged_progress,
    derive_consensus_summary,
    derive_eoicd_hlr_counts,
    derive_forward_outputs,
    derive_forward_summary,
    derive_mock_models,
    derive_outputs,
    derive_reference_summary,
    ForwardPipelineDisabled,
    job_input_filenames,
    relaunch_from_manifest,
    V4_INTERMEDIATE_JSON,
)
from app.api.v4.schemas import (
    V4AnalyzeResponse,
    V4FileSecurityLevel,
    V4ForwardJobOutputs,
    V4ForwardJobResultResponse,
    V4ForwardJobResultSummary,
    V4JobListItem,
    V4JobLogsResponse,
    V4JobOutputs,
    V4JobResultResponse,
    V4JobResultSummary,
    V4JobStatusResponse,
    V4TokenUsage,
)
from app.audit import catalog
from app.audit.service import elapsed_ms, record_event
from app.auth.access import ensure_owner
from app.auth.deps import current_user
from app.auth.models import User
from app.auth.roles import is_admin
from app.auth.security_levels import (
    normalize_file_security_levels,
    security_levels_label,
)
from app.execution import config as execution_config
from app.execution import control as job_control
from app.execution import dispatcher
from app import task_queue
from app.job_log import LOG_FILE_NAME, job_log_store
from app.job_manager import Job, JobStatus, job_manager
from app.task_quota import serialize_per_user
from app.v4.config import get_output_root
from app.v4.reference_integration.report_view import build_safe_reference_summary
from app.v4.reporting.output_manifest import (
    PUBLISHER_MARKER,
    load_task_result_read_model,
    output_flags_from_manifest,
    read_manifest,
)

import json
from pathlib import Path


router = APIRouter()


def _get_job(job_id: str, user: User) -> Job:
    """取内存中的任务并校验归属；任务不存在或不属于当前用户一律 404。"""
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail='job not found')
    ensure_owner(job.owner_id, user)
    return job


def _control_or_503(job_id: str) -> dict:
    """读取 Redis 控制面；不可用返回 503（不能假装任务可操作）。"""
    try:
        return job_control.snapshot_or_raise(job_id)
    except job_control.RedisUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=f'任务控制服务不可用：{exc}',
        )


def _parse_token_usage(raw) -> Optional[V4TokenUsage]:
    """容错解析 ``{"total_tokens": N}`` 或裸数字；无有效值返回 None。

    旧任务没有该字段 → None（前端隐藏）；MOCK 任务的 0 是有效值。
    """
    if isinstance(raw, dict):
        raw = raw.get('total_tokens')
    elif isinstance(raw, bool):
        return None
    if raw is None:
        return None
    try:
        return V4TokenUsage(total_tokens=max(0, int(raw)))
    except (TypeError, ValueError):
        return None


def _job_token_usage(job, res: Optional[dict] = None) -> Optional[V4TokenUsage]:
    """取任务的累计 token 用量。

    优先读内存（``token_usage_tracked`` 或总量 > 0）；未启用统计时回退到结果
    字典（正向对账会把最终值写进 ``job.result``）。都没有 → None：旧任务不得
    伪装成 0。
    """
    tracked = bool(getattr(job, 'token_usage_tracked', False))
    try:
        total = max(0, int(getattr(job, 'total_tokens', 0) or 0))
    except (TypeError, ValueError):
        total = 0
    if tracked or total > 0:
        return V4TokenUsage(total_tokens=total)
    if isinstance(res, dict):
        return _parse_token_usage(res.get('token_usage'))
    return None


def _job_log_path(job) -> Path:
    job_dir = job.job_dir if job.job_dir is not None else (get_output_root() / 'v4' / job.job_id)
    return Path(job_dir) / LOG_FILE_NAME


def _record_job_action(
    request: Request,
    user: User,
    action: str,
    job: Job,
    started: float,
    *,
    summary: Optional[str] = None,
    detail: Optional[dict] = None,
) -> None:
    """记录任务控制类操作；失败不影响接口返回。"""
    task_label = catalog.task_type_label(job.task_type)
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='jobs',
        action=action,
        summary=summary or f'{catalog.action_label(action)}（{task_label}）',
        user=user,
        target_type='job',
        target_id=job.job_id,
        target_label=task_label,
        detail={
            '任务编号': job.job_id,
            '任务类型': task_label,
            '任务状态': catalog.task_status_label(job.status.value),
            **(detail or {}),
        },
        duration_ms=elapsed_ms(started),
    )


@router.get('/jobs', response_model=list[V4JobListItem])
def list_v4_jobs(
    status: Optional[str] = None,
    task_type: Optional[str] = None,
    user: User = Depends(current_user),
):
    """任务列表（内存中的任务：本进程新建 + 启动扫描恢复的中断任务）。

    按创建时间倒序。典型用法：`?status=interrupted&task_type=correctness`
    取出待用户选择「继续 / 放弃」的任务。普通用户只看得到自己的任务；
    管理员看全部（未归属的遗留任务也包含在内）。
    """
    jobs = job_manager.list_jobs()
    if not is_admin(user):
        jobs = [j for j in jobs if j.owner_id == str(user.id)]
    if status:
        jobs = [j for j in jobs if j.status.value == status]
    if task_type:
        jobs = [j for j in jobs if j.task_type == task_type]
    jobs.sort(key=lambda j: j.created_at, reverse=True)
    return [
        V4JobListItem(
            job_id=j.job_id,
            task_type=j.task_type,
            status=j.status,
            message=j.message,
            created_at=j.created_at.isoformat(),
            updated_at=j.updated_at.isoformat(),
            input_files=job_input_filenames(j),
            owner_username=j.owner_username,
        )
        for j in jobs
    ]


@router.get('/jobs/{job_id}', response_model=V4JobStatusResponse)
def get_v4_job_status(job_id: str, user: User = Depends(current_user)):
    job = _get_job(job_id, user)
    # 优先用 pipeline 上报的结构化进度；老 manifest 没有该字段时回落到
    # 从 message 正则解析（保证向后兼容，行为与改动前一致）。
    progress = _merged_progress(job)

    mock_models: list[str] = []
    if job.result and "mock_models" in job.result:
        mock_models = list(job.result["mock_models"])  # type: ignore[arg-type]
    return V4JobStatusResponse(
        job_id=job.job_id,
        status=job.status,
        task_type=job.task_type,
        stage=progress.get("stage") or "",
        stage_index=progress.get("stage_index"),
        stage_total=progress.get("stage_total"),
        case_index=progress.get("case_index"),
        case_total=progress.get("case_total"),
        message=job.message,
        resumed=job.resumed,
        reuse=job.reuse,
        mock_models=mock_models,
        mock=bool(job.mock),
        cancel_requested=bool(job.cancel_requested),
        token_usage=_job_token_usage(job),
        error=job.error or None,
        created_at=job.created_at.isoformat(),
        updated_at=job.updated_at.isoformat(),
    )


def _base_outputs_dir(job_id: str) -> Path:
    return get_output_root() / 'v4' / job_id / 'output'


def _job_security_levels(job) -> tuple[list[V4FileSecurityLevel], str]:
    """任务参数里的上传文件密级清单；旧任务 / 非法值条目直接丢弃。"""
    entries = normalize_file_security_levels((job.params or {}).get('security_levels'))
    models = [V4FileSecurityLevel(**item) for item in entries]
    return models, security_levels_label(item["security_level"] for item in entries)


def _reverse_result(job, base_outputs_dir: Path) -> V4JobResultResponse:
    """组装正确性（反向）结果响应。"""
    consensus = derive_consensus_summary(base_outputs_dir)
    mock_models = derive_mock_models(base_outputs_dir)
    security_levels, security_level_label_text = _job_security_levels(job)

    manifest, manifest_status = read_manifest(base_outputs_dir, job.job_id)
    read_model = load_task_result_read_model(base_outputs_dir, job.job_id) if manifest is not None else None
    if manifest_status == "ok":
        outputs = output_flags_from_manifest(read_model)
    elif manifest_status == "invalid" or (base_outputs_dir / PUBLISHER_MARKER).exists():
        outputs = output_flags_from_manifest(None)
    else:
        outputs = derive_outputs(base_outputs_dir)
    res = job.result or {}

    summary = V4JobResultSummary(
        eoicd_count=int(res.get('eoicd_count', 0)),
        eoicd_blocks_total=int(res.get('eoicd_blocks_total', 0)),
        eoicd_blocks_matched=int(res.get('eoicd_blocks_matched', 0)),
        hlr_count=int(res.get('hlr_count', 0)),
        matched_count=int(res.get('matched_count', 0)),
        pending_count=int(res.get('pending_count', 0)),
        unmatched_count=int(res.get('unmatched_count', 0)),
        judged_count=int(res.get('judged_count', 0)),
        agreement_distribution=res.get('agreement_distribution', consensus["agreement_distribution"]) or {},
        star_distribution=res.get('star_distribution', consensus["star_distribution"]) or {},
        status_distribution=res.get('status_distribution', consensus["status_distribution"]) or {},
        average_star_rating=float(res.get('average_star_rating', consensus["average_star_rating"]) or 0.0),
    )

    job_outputs = V4JobOutputs(
        eoicd_xlsx=outputs["eoicd_xlsx"],
        consistency_deepseek_xlsx=outputs["consistency_deepseek_xlsx"],
        consistency_minimax_xlsx=outputs["consistency_minimax_xlsx"],
        consistency_qwen_xlsx=outputs["consistency_qwen_xlsx"],
        consensus_xlsx=outputs["consensus_xlsx"],
        analysis_xlsx=outputs["analysis_xlsx"],
    )

    reference_summary = None
    raw_ref_summary = res.get('reference_summary')
    if isinstance(raw_ref_summary, dict):
        candidate = build_safe_reference_summary(raw_ref_summary, None)
        if candidate.get("enabled") is True:
            reference_summary = candidate
    else:
        raw_ref_options = (job.params or {}).get('reference_options')
        if isinstance(raw_ref_options, dict) and raw_ref_options.get('enabled') is True:
            reference_summary = derive_reference_summary(base_outputs_dir)

    return V4JobResultResponse(
        job_id=job.job_id,
        status=job.status,
        task_type=job.task_type,
        summary=summary,
        outputs=job_outputs,
        mock_models=res.get('mock_models', mock_models) or [],
        errors=res.get('errors', []) or [],
        token_usage=_job_token_usage(job, res),
        security_levels=security_levels,
        security_level_label=security_level_label_text,
        reference_summary=reference_summary,
        overview=read_model["overview"] if read_model else None,
        reports=read_model["reports"] if read_model else None,
    )


def _forward_result(job, base_outputs_dir: Path) -> V4ForwardJobResultResponse:
    """组装完整性（正向）结果响应。"""
    outputs = derive_forward_outputs(base_outputs_dir)
    summary = derive_forward_summary(base_outputs_dir)
    security_levels, security_level_label_text = _job_security_levels(job)
    res = job.result or {}
    # 只有 job.result 缺计数（旧任务）才回退反读 JSON：那份文件 87.9MB，
    # 原先是无条件读，等于每打开一次正向结果页就白占 ~200MB 峰值（BUG-20260923-008）
    counts = (
        derive_eoicd_hlr_counts(base_outputs_dir)
        if 'eoicd_count' not in res or 'hlr_count' not in res
        else {'eoicd_count': 0, 'hlr_count': 0}
    )

    result_summary = V4ForwardJobResultSummary(
        analysis_mode=res.get('analysis_mode', summary['analysis_mode']) or '',
        total_blocks=int(res.get('total_blocks', summary['total_blocks']) or 0),
        covered_direct=int(res.get('covered_direct', summary['covered_direct']) or 0),
        covered_aggregate=int(res.get('covered_aggregate', summary['covered_aggregate']) or 0),
        parent_referenced=int(res.get('parent_referenced', summary['parent_referenced']) or 0),
        possible=int(res.get('possible', summary['possible']) or 0),
        uncovered=int(res.get('uncovered', summary['uncovered']) or 0),
        unsupported=int(res.get('unsupported', summary['unsupported']) or 0),
        input_error=int(res.get('input_error', summary['input_error']) or 0),
        ai_reviewed=int(res.get('ai_reviewed', summary['ai_reviewed']) or 0),
        eoicd_count=int(res.get('eoicd_count', counts['eoicd_count']) or 0),
        hlr_count=int(res.get('hlr_count', counts['hlr_count']) or 0),
    )

    job_outputs = V4ForwardJobOutputs(
        forward_xlsx=outputs['forward_xlsx'],
        forward_docx=outputs['forward_docx'],
    )

    return V4ForwardJobResultResponse(
        job_id=job.job_id,
        status=job.status,
        task_type=job.task_type,
        summary=result_summary,
        outputs=job_outputs,
        errors=res.get('errors', []) or [],
        token_usage=_job_token_usage(job, res),
        security_levels=security_levels,
        security_level_label=security_level_label_text,
    )


@router.get('/jobs/{job_id}/result', response_model=Union[V4JobResultResponse, V4ForwardJobResultResponse])
def get_v4_job_result(job_id: str, user: User = Depends(current_user)):
    """共用结果接口：按 job.task_type 分发到正确性 / 完整性两种响应 schema。"""
    job = _get_job(job_id, user)
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(status_code=409, detail=f'job not finished: status={job.status.value}')

    base_outputs_dir = _base_outputs_dir(job_id)
    if job.task_type == "completeness":
        return _forward_result(job, base_outputs_dir)
    # 默认走正确性（反向）分支，保证旧反向调用方（task_type=correctness）向后兼容
    return _reverse_result(job, base_outputs_dir)


@router.post('/jobs/{job_id}/resume', response_model=V4AnalyzeResponse)
def resume_v4_job(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    """继续一个被中断或被用户终止的任务。

    按 manifest 中落盘的参数快照重新执行整条管线（已上传的输入文件直接复用，
    Step 2 HLR 标签走缓存）。任务状态不是 ``interrupted`` / ``canceled`` → 409；
    输入文件缺失 → 409，且任务状态保持不变。续跑前由 ``relaunch_from_manifest``
    复位取消标志，否则第一个检查点会立刻再次取消。
    """
    started = time.perf_counter()
    job = _get_job(job_id, user)
    previous_status = job.status.value
    if job.status not in (JobStatus.INTERRUPTED, JobStatus.CANCELED):
        raise HTTPException(
            status_code=409,
            detail=f'job not resumable: status={job.status.value}',
        )
    if job.task_type == "completeness" and not execution_config.forward_enabled():
        raise HTTPException(
            status_code=503,
            detail='正向完整性分析在当前部署中未启用（仅启用反向管线）',
        )

    # 续跑任务同样按账号串行排队：若账号已有任务在运行 / 已在 Celery 排队，
    # 续跑任务进入账号队列等待自动开始（不再返回 429）。
    # 串行策略按任务归属账号设置：本人续跑按本人角色；管理员代续跑他人任务
    # 保持原任务归属账号的策略，避免绕过业务用户的串行限制。
    if job.owner_id == str(user.id):
        job.serialize_per_user = serialize_per_user(user)

    if execution_config.use_celery():
        ctl = _control_or_503(job_id)
        if ctl.get('claimed_token'):
            if job_control.is_fresh(ctl):
                # Worker 正在收尾上一个运行；此时换票会让两个代次短暂并存
                raise HTTPException(
                    status_code=409,
                    detail='worker still stopping the previous run; retry shortly',
                )
            # 失联 Worker 的旧租约：清掉后再入队，否则新任务会被 claim 拒绝
            try:
                job_control.clear(job_id)
            except job_control.RedisUnavailable as exc:
                raise HTTPException(
                    status_code=503, detail=f'任务控制服务不可用：{exc}',
                )

    job_dir = get_output_root() / 'v4' / job_id
    try:
        relaunch_from_manifest(job, job_dir)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=409,
            detail=f'cannot resume, input or trace file missing: {e}',
        )
    except ForwardPipelineDisabled as e:
        raise HTTPException(status_code=503, detail=str(e))
    except dispatcher.QueueUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))

    _record_job_action(
        request,
        user,
        'task_resume',
        job,
        started,
        summary='继续任务（重新运行分析流程）',
        detail={
            '操作前状态': catalog.task_status_label(previous_status),
            '续跑方式': '按参数快照重新执行',
        },
    )
    return V4AnalyzeResponse(
        job_id=job.job_id,
        status=job.status.value,
        message='任务已继续执行（将重新运行分析流程）',
    )


@router.post('/jobs/{job_id}/abandon', response_model=V4AnalyzeResponse)
def abandon_v4_job(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    """放弃一个被中断或被用户终止的任务；只改状态，不删除输入与中间产物。

    ``abandoned`` 是这套状态机里的**终态**：任务被中断/终止后，用户要么续跑，
    要么放弃。因此 ``canceled`` 同样可以放弃 —— 否则已终止的任务没有收尾方式。

    排队中的 ``pending`` 任务（已入队、尚未绑定管线线程）同样可放弃 —— 工作线程
    出队时会按状态跳过执行并往该任务日志写一行原因（见 :mod:`app.job_scheduler`），
    不必先「终止」再「放弃」两步走。**从未启动过**的 ``pending``（``job_dir is
    None``）也在此列：它没有线程，若不放行，这条记录会一直挂在任务列表里且没有
    任何操作能去掉它。于是这里的门槛统一为「没有任何线程在跑」（``thread_ident
    is None``）—— ``running`` 的任务总有线程；``pending`` 而无线程即排队中或
    从未启动。放弃与工作线程出队之间没有锁，存在毫秒级竞态窗口（出队裁决刚通过
    即被放弃），此时任务会照常跑完并落 completed，无数据损坏。
    """
    started = time.perf_counter()
    job = _get_job(job_id, user)
    previous_status = job.status.value
    queued_unstarted = (
        job.status == JobStatus.PENDING and job.thread_ident is None
    )
    if job.status not in (JobStatus.INTERRUPTED, JobStatus.CANCELED) and not queued_unstarted:
        raise HTTPException(
            status_code=409,
            detail=f'job not abandonable: status={job.status.value}',
        )

    if execution_config.use_celery():
        try:
            with task_queue.guard_for(job):
                ctl = _control_or_503(job_id)
                if ctl.get('claimed_token') and not job_control.is_fresh(ctl):
                    # 失联 Worker 的旧租约：不先清掉的话 Lua 会一直认为「有人在跑」
                    try:
                        job_control.clear(job_id)
                    except job_control.RedisUnavailable as exc:
                        raise HTTPException(
                            status_code=503, detail=f'任务控制服务不可用：{exc}',
                        )
                try:
                    recorded = job_control.request_abandon(job_id)
                except job_control.RedisUnavailable as exc:
                    raise HTTPException(
                        status_code=503, detail=f'任务控制服务不可用：{exc}',
                    )
                if not recorded:
                    raise HTTPException(
                        status_code=409,
                        detail='job is running; cancel it before abandoning',
                    )
                job.update(JobStatus.ABANDONED, '用户已放弃继续')
                # 放掉的是排队中 / 已投递任务时，同账号下一个排队任务自动开始
                task_queue.on_job_terminal(job)
        except dispatcher.QueueUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))
    else:
        job.update(JobStatus.ABANDONED, '用户已放弃继续')
    _record_job_action(
        request,
        user,
        'task_abandon',
        job,
        started,
        summary='放弃任务（文件保留在输出目录）',
        detail={'操作前状态': catalog.task_status_label(previous_status)},
    )
    return V4AnalyzeResponse(
        job_id=job.job_id,
        status=job.status.value,
        message='任务已放弃（文件保留在输出目录，未删除）',
    )


@router.post('/jobs/{job_id}/cancel', response_model=V4AnalyzeResponse)
def cancel_v4_job(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    """终止一个任务（协作式）。

    运行中的任务：只置取消标志，管线在下一个检查点（步骤开头 / 每个 case）抛出
    ``JobCancelled`` 并以 ``canceled`` 结束。**不删除**已产出的文件，也不写
    ``job.result``（避免半成品被当成结果展示）。

    **排队等待中**的任务（已入队但尚未绑定管线线程，``thread_ident is None``）：
    没有检查点会消费取消标志，直接落 ``canceled`` 终态，工作线程出队时按状态
    跳过执行（见 ``app.job_scheduler``）——否则用户要在队列里干等到轮到自己，
    期间既看不到进度也处理不了这条记录（「放弃」另有一步到位的入口，见
    :func:`abandon_v4_job`）。

    返回体里的 ``status`` 是**当前真实状态**（``running`` / ``pending`` /
    排队任务立即终止后的 ``canceled``），不是虚构的 ``canceling``：前端靠
    ``cancel_requested`` 展示「正在终止…」，避免再出现「同一个词表示两件事」的歧义。
    """
    started = time.perf_counter()
    job = _get_job(job_id, user)
    previous_status = job.status.value
    if job.status not in (JobStatus.PENDING, JobStatus.RUNNING):
        raise HTTPException(
            status_code=409,
            detail=f'job not cancelable: status={job.status.value}',
        )

    if execution_config.use_celery():
        try:
            with task_queue.guard_for(job):
                try:
                    claimed = job_control.request_cancel(job_id)
                except job_control.RedisUnavailable as exc:
                    raise HTTPException(
                        status_code=503, detail=f'任务控制服务不可用：{exc}',
                    )
                if claimed:
                    # Worker 已占用：只写控制面，由心跳/管线检查点消费；manifest 由
                    # Worker 落 canceled。内存标记让本进程的响应立即显示「正在终止」。
                    job.cancel_requested = True
                    _record_job_action(
                        request,
                        user,
                        'task_cancel',
                        job,
                        started,
                        summary='终止运行中的任务（等待检查点停止）',
                        detail={'操作前状态': catalog.task_status_label(previous_status)},
                    )
                    return V4AnalyzeResponse(
                        job_id=job.job_id,
                        status=job.status.value,
                        message='已请求终止，任务将在当前步骤/Case 边界停止（已产出文件保留）',
                    )
                # 未被占用：消息还在队列里，Worker 的 claim 会因 cancel 标志被拒绝
                job.update(JobStatus.CANCELED, '任务已被用户终止（排队等待期间，未开始执行）')
                # 被终止的是账号当前占用槽位的任务（已投递/排队中）：推进下一个
                task_queue.on_job_terminal(job)
                _record_job_action(
                    request,
                    user,
                    'task_cancel',
                    job,
                    started,
                    summary='终止排队中的任务（未开始执行）',
                    detail={'操作前状态': catalog.task_status_label(previous_status)},
                )
                return V4AnalyzeResponse(
                    job_id=job.job_id,
                    status=job.status.value,
                    message='任务尚未开始执行，已直接终止（已产出文件保留）',
                )
        except dispatcher.QueueUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    job.request_cancel()
    if job.thread_ident is None:
        # 还没绑定管线线程 = 还没真正开始执行（排队等待中）。竞态说明：若此刻
        # 工作线程刚好在「出队→绑线程」的窗口里，它会先被状态覆盖回 running，
        # 但取消标志已置位，管线第一个检查点立刻再落回 canceled —— 两种时序
        # 都收敛到「未执行任何步骤即终止」。
        job.update(JobStatus.CANCELED, '任务已被用户终止（排队等待期间，未开始执行）')
        _record_job_action(
            request,
            user,
            'task_cancel',
            job,
            started,
            summary='终止排队中的任务（未开始执行）',
            detail={'操作前状态': catalog.task_status_label(previous_status)},
        )
        return V4AnalyzeResponse(
            job_id=job.job_id,
            status=job.status.value,
            message='任务尚未开始执行，已直接终止（已产出文件保留）',
        )

    _record_job_action(
        request,
        user,
        'task_cancel',
        job,
        started,
        summary='终止运行中的任务（等待检查点停止）',
        detail={'操作前状态': catalog.task_status_label(previous_status)},
    )
    return V4AnalyzeResponse(
        job_id=job.job_id,
        status=job.status.value,
        message='已请求终止，任务将在当前步骤/Case 边界停止（已产出文件保留）',
    )


@router.post('/jobs/{job_id}/force-cancel', response_model=V4AnalyzeResponse)
def force_cancel_v4_job(
    job_id: str,
    user: User = Depends(current_user),
    request: Request = None,
):
    """强制终止一个运行中的任务（不等待检查点）。

    与 ``/cancel`` 的区别：``/cancel`` 只置标志，管线要跑到检查点才停；本接口
    **立即**把任务置为 ``canceled``，并向该任务自己的管线线程注入
    ``JobCancelled``（见 :meth:`Job.force_cancel`）。用于「点了终止但管线卡在没有
    检查点的地方」的场景。

    作用范围严格限定在**这一个任务**：不重启进程、不改全局状态、不影响其他任务
    与后续「重新执行」。**不删除**已产出的文件，也不写 ``job.result``。

    排队等待中的任务同样可强制终止：无绑定线程可注入，直接落 ``canceled`` 终态，
    工作线程出队时跳过执行。
    """
    started = time.perf_counter()
    job = _get_job(job_id, user)
    previous_status = job.status.value
    if job.status not in (JobStatus.PENDING, JobStatus.RUNNING):
        raise HTTPException(
            status_code=409,
            detail=f'job not force-cancelable: status={job.status.value}',
        )

    if execution_config.use_celery():
        try:
            with task_queue.guard_for(job):
                try:
                    claimed = job_control.request_force(job_id)
                except job_control.RedisUnavailable as exc:
                    raise HTTPException(
                        status_code=503, detail=f'任务控制服务不可用：{exc}',
                    )
                if claimed:
                    # 快速路径：让 Celery 直接 SIGKILL 当前 Worker 子进程；
                    # 控制面的 force 是兜底（广播丢失时心跳仍会让子进程退出）。
                    dispatcher.revoke_reverse(job)
                # force 已原子写入：之后 Worker 的 claim 会被拒绝，不会有新执行。
                job.update(
                    JobStatus.CANCELED,
                    '已强制终止：Worker 已收到终止指令（已产出文件保留，不支持续跑）',
                )
                # 被强制终止的任务释放账号槽位后，推进下一个排队任务
                task_queue.on_job_terminal(job)
                _record_job_action(
                    request,
                    user,
                    'task_force_cancel',
                    job,
                    started,
                    summary='强制终止运行中的任务',
                    detail={
                        '操作前状态': catalog.task_status_label(previous_status),
                        'Worker 是否已占用': '是' if claimed else '否',
                    },
                )
                return V4AnalyzeResponse(
                    job_id=job.job_id,
                    status=job.status.value,
                    message=(
                        '已强制终止：已通知 Worker 立即结束任务（已产出文件保留，不支持续跑）'
                        if claimed
                        else '已强制终止：任务在队列中，已标记终止（已产出文件保留）'
                    ),
                )
        except dispatcher.QueueUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    injected = job.force_cancel()
    _record_job_action(
        request,
        user,
        'task_force_cancel',
        job,
        started,
        summary='强制终止运行中的任务',
        detail={
            '操作前状态': catalog.task_status_label(previous_status),
            '是否中断执行线程': '是' if injected else '否',
        },
    )
    return V4AnalyzeResponse(
        job_id=job.job_id,
        status=job.status.value,
        message=(
            '已强制终止：任务线程已中断（已产出文件保留，不支持续跑）'
            if injected
            else '已强制终止：任务已标记终止（无正在执行的线程，已产出文件保留）'
        ),
    )


@router.get('/jobs/{job_id}/logs', response_model=V4JobLogsResponse)
def get_v4_job_logs(
    job_id: str,
    offset: int = 0,
    limit: int = 500,
    user: User = Depends(current_user),
):
    """任务日志增量拉取。

    ``offset`` 传上一次返回的 ``next_offset``（首次传 0）。内存 buffer 为空
    （进程重启后）时，``register`` 会从输出目录的 job.log 尾部恢复，因此
    服务器重启后仍能看到重启前的日志。
    """
    job = _get_job(job_id, user)
    safe_limit = max(1, min(limit, 2000))
    safe_offset = max(0, offset)
    buf = job_log_store.register(job_id, _job_log_path(job))
    # Celery 模式下日志由 Worker 进程追加：先把文件里的新行读进当前进程的
    # buffer，否则前端只能看到 API 进程自己写的那几行（或者重启前的旧日志）。
    job_log_store.sync(job_id)
    data = buf.read(offset=safe_offset, limit=safe_limit)
    return V4JobLogsResponse(job_id=job_id, **data)
