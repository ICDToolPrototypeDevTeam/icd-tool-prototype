# -*- coding: utf-8 -*-
"""V4.0 后台线程 runner。

ADR-001 Issue A 修正 #2（多输入批量并行 Step 1 收口）：
- ``USE_MOCK_LLM`` 不再写进程 env，改由 :mod:`app.runtime_context` 在本任务的
  线程内绑定 —— 原先「同一时刻只能有一个分析任务在跑（单飞）」的限制随之解除；
- F3-02：显式候选 ID（无则 None）与 mock 模式作为任务请求数据保存/传递；任务
  真正开始时由本地注册表 + 运行时设置构造不可变的 TaskModelSnapshot 并放入
  RuntimeContext（随 ``bind_thread_context`` 传入子线程）。runner 不再为传候选
  临时改写 ``JUDGE_PROVIDERS`` 等进程环境变量。
- F3-04：新任务在提交时冻结裁判选择标记 ``params.judge_selection``（默认/显式
  候选、顺序、快照修订号、mock 位，无凭证/端点）；worker 与 relaunch 只按该
  标记重建同一快照。完全缺少该标记的历史任务只读兼容：不补标记、不把旧的
  ``judge_providers`` 表单默认值当成新的显式选择，按默认候选走新 Step 4。
  绑定快照存在时 pipeline 走最快三裁判 + 实际采用者下游角色路径。

多输入批量并行 Step 2：``launch_*_pipeline`` 不再直接起 daemon 线程，改为交给
:mod:`app.job_scheduler` 的进程内队列（并发上限 ``MAX_CONCURRENT_JOBS``，默认 2）。
"""
from __future__ import annotations

import functools
import itertools
import json
import os
import re
import sys
import time
import traceback
import uuid
from pathlib import Path
from typing import Optional

from app import job_scheduler
from app import task_queue
from app.execution import config as execution_config
from app.execution import dispatcher
from app.forward import artifacts as forward_artifacts
from app.forward.adapter import ForwardJobParams, run_forward_job
from app.job_log import (
    LOG_FILE_NAME,
    bind_job_log,
    config_lines,
    job_log_store,
    restore_job_log,
)
from app.job_manager import Job, JobCancelled, JobStatus, job_manager
from app.runtime_context import RuntimeContext, bind_runtime, restore_runtime
from app.v4.concurrency import DynamicConcurrency
from app.v4.errors import classify_pipeline_error
from app.v4.llm.factory import use_mock_llm as mock_mode_enabled
from app.v4.parsers.hlr_schema import (
    build_profile_with_schema,
    validate_schema_payload,
)
from app.v4.pipeline import (
    JUDGE_SELECTION_KEY,
    _raise_if_task_directory_durability_failed,
    build_judge_selection_marker,
    normalize_judge_selection,
    rebuild_snapshot_from_judge_selection,
    run_reverse_pipeline,
)
from app.v4.profiles import ControllerProfile, ProfileRegistry
from app.v4.reference_integration.options import normalize_reference_options
from app.v4.reference_integration.report_view import build_safe_reference_summary


# V4 输出文件路径常量（与 V4 pipeline.py 输出一致；ADR-001 §6）
V4_OUTPUT_FILES = {
    "eoicd_xlsx": "EoICD条目化清单.xlsx",
    "consistency_deepseek_xlsx": "EoICD与SWHLR单模型差异分析报告_DeepSeek.xlsx",
    "consistency_minimax_xlsx": "EoICD与SWHLR单模型差异分析报告_MiniMax.xlsx",
    "consistency_qwen_xlsx": "EoICD与SWHLR单模型差异分析报告_Qwen.xlsx",
    "consensus_xlsx": "EoICD与SWHLR多模型差异分析报告.xlsx",
    "analysis_xlsx": "EoICD与SWHLR不一致问题清单.xlsx",
}

# V4 内部使用的 JSON 中间产物；D7 不作为下载 API 暴露
V4_INTERMEDIATE_JSON = {
    "multi_judge": "multi_judge_results.json",
    "consensus": "consensus_results.json",
    "reverse_matches": "reverse_matches.json",
    "reverse_report": "reverse_report.json",
    "analysis_report": "analysis_report_data.json",
    "eoicd_requirements": "eoicd_requirements.json",
    "hlr_requirements": "hlr_requirements.json",
    "hlr_labels": "hlr_labels.json",
}

MOCK_ONLY_PROVIDERS = {"minimax", "qwen"}

# 已完成反向任务可以立即删除的中间产物：它们只在续跑时被读取，而 completed
# 任务不可续跑（resume 仅接受 interrupted / canceled）。单任务
# eoicd_requirements.json 可达 169MB，是 output/v4 膨胀的主要原因。
COMPLETED_ONLY_ARTIFACTS = (
    V4_INTERMEDIATE_JSON["eoicd_requirements"],
    "eoicd_side_pairs.json",
    "llm_cache.jsonl",
)

# 调试开关：设为 1 时保留上述中间产物（本地 e2e / 探针脚本需要反读时使用）
KEEP_ARTIFACTS_ENV = "ICD_KEEP_JOB_ARTIFACTS"


class ForwardPipelineDisabled(RuntimeError):
    """当前部署未启用正向管线（Celery 模式默认关闭，入口保留但返回 503）。"""

# 参数快照中被视为「上传文件」的 key（用于任务列表展示 + 恢复前存在性校验）
_INPUT_FILE_PARAM_KEYS = (
    "hlr_path", "publisher_path", "subscriber_path",
)

# 追溯表的旧快照键：Issue #119 早期为两个固定单文件字段，现为 trace_files 列表。
# 兼容读取是为了历史任务列表展示与旧任务续跑（快照已落盘，改不掉）。
_LEGACY_TRACE_PARAM_KEYS = ("device_icd_trace_file", "system_device_trace_file")


def _rel_path(job_dir: Path, p: Optional[Path]) -> Optional[str]:
    """绝对路径 → 相对 job_dir 的 POSIX 相对路径（输出目录整体搬移后仍可用）。"""
    if p is None:
        return None
    resolved = Path(p).resolve()
    try:
        return resolved.relative_to(Path(job_dir).resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def _abs_path(job_dir: Path, rel: Optional[str]) -> Optional[Path]:
    if not rel:
        return None
    p = Path(rel)
    return p if p.is_absolute() else Path(job_dir) / p


def _require_file(job_dir: Path, rel: Optional[str]) -> Optional[Path]:
    """还原参数快照中的文件路径；记录在案但已不存在 → FileNotFoundError。"""
    p = _abs_path(job_dir, rel)
    if p is not None and not p.exists():
        raise FileNotFoundError(str(p))
    return p


def _trace_paths_from_params(job_dir: Path, params: dict) -> tuple[Path, ...]:
    """还原快照中的追溯表路径：新式 ``trace_files`` 列表；旧式两个单文件键兼容。

    与 :func:`input_filenames_from_params` 同一份兼容口径，仅多一层存在性校验
    （续跑时记录在案但已删除的文件按 FileNotFoundError 处理）。
    """
    trace = params.get("trace_files")
    rels = list(trace) if isinstance(trace, list) else [
        params.get(k) for k in _LEGACY_TRACE_PARAM_KEYS]
    return tuple(p for p in (_require_file(job_dir, r) for r in rels if r) if p is not None)


def input_file_records(
    job_dir: Path,
    params: Optional[dict],
    names_by_slot: Optional[dict[str, list[str]]] = None,
) -> list[dict]:
    """按 manifest 参数顺序列出任务上传的输入文件（HLR / EoICD / 追溯表）。

    返回记录含 ``index / kind / name / size / rel / exists`` 六个字段。**缺失的
    文件也会占一个 ``index``**：历史列表只展示 ``exists=True`` 的记录，而下载
    接口按完整列表取下标，因此某个文件被删后，其他文件的下标不会前移，避免
    「点 A 下到 B」。``rel`` 仅供下载接口定位，不进入历史响应。

    ``names_by_slot`` 是创建任务时记下的原始文件名（``security_levels`` 的
    ``slot -> [name, ...]``）；旧任务没有这份记录时退回保存时的文件名。
    权限过滤由调用方负责（本函数只读任务目录内的文件）。
    """
    if not isinstance(params, dict):
        params = {}
    slots = names_by_slot if isinstance(names_by_slot, dict) else {}
    used: dict[str, int] = {}
    records: list[dict] = []
    job_root = Path(job_dir).resolve()

    def take_name(slot: str, fallback: str) -> str:
        names = slots.get(slot) or []
        pos = used.get(slot, 0)
        used[slot] = pos + 1
        if pos < len(names):
            candidate = names[pos]
            if isinstance(candidate, str) and candidate:
                return candidate
        return fallback

    def add(kind: str, rel: object, slot: str) -> None:
        if not isinstance(rel, str) or not rel:
            return
        path = _abs_path(job_dir, rel)
        exists = False
        size = 0
        if path is not None:
            try:
                resolved = path.resolve()
                resolved.relative_to(job_root)
            except (OSError, ValueError):
                # manifest 被篡改 / 路径越出任务目录：按「不存在」处理，列表不展示
                resolved = None
            if resolved is not None:
                try:
                    exists = resolved.is_file()
                    if exists:
                        size = resolved.stat().st_size
                except OSError:
                    exists = False
        records.append({
            "index": len(records),
            "kind": kind,
            "name": take_name(slot, Path(rel).name),
            "size": size,
            "rel": rel,
            "exists": exists,
        })

    for kind, key, slot in (
        ("hlr", "hlr_path", "hlr_word_file"),
        ("publisher", "publisher_path", "eoicd_publisher_file"),
        ("subscriber", "subscriber_path", "eoicd_subscriber_file"),
    ):
        add(kind, params.get(key), slot)

    # 反向任务的密级槽位叫 traceability_files，正向任务叫 trace_files；
    # manifest 里两者都存成 trace_files，按存在的槽位决定用哪份原始文件名。
    trace_slot = "traceability_files" if slots.get("traceability_files") else "trace_files"
    trace = params.get("trace_files")
    if isinstance(trace, list):
        for rel in trace:
            add("traceability", rel, trace_slot)
    else:
        for key in _LEGACY_TRACE_PARAM_KEYS:
            add("traceability", params.get(key), trace_slot)
    return records


def _begin_job_run(job: Job, job_dir: Path, requested_mock: Optional[bool]) -> Optional[tuple]:
    """进入管线线程的统一开场：绑定日志上下文 + 写日志头 + 记录模式与来源。

    必须在调用方 :func:`app.runtime_context.bind_runtime` **之后**调用，否则记录
    的模式不准（``mock_mode_enabled()`` 读的是线程内绑定值）。
    ``requested_mock`` 是前端传来的参数（``None`` 表示未传、沿用容器配置）；
    记下来源是为了让「容器配置」与「前端开关」谁生效在日志面板里一眼可辨 ——
    本次实测中曾因本地容器未关闭而误判 mock 状态，正是缺少这条信息。
    返回上一层线程绑定，供 finally 中 :func:`restore_job_log`；返回 ``None``
    表示「本次未绑定成功」，调用方据此跳过恢复。

    **本函数刻意不抛异常**：日志绑定与日志头只是可观测性，不得让一个正常任务
    失败（约束见 spec「日志/进度持久化失败不得影响主流程」）。调用方传入的对象
    未必是完整 Job（既有测试用只实现 ``update`` 的 stub 驱动本线程），因此注册
    或取字段失败时一律降级为「不进任务日志」。

    降级告警写进该任务**自己的** buffer，用户据此在日志面板与 ``job.log`` 里
    看到「日志为什么是空的」；只有连 buffer 都没拿到的残余情形才退回 stderr，
    那条通道对用户不可见（详见下方分支注释）。
    """
    prev: Optional[tuple] = None
    buf = None
    # 记录本任务线程 ident，供强制终止按 ident 注入 JobCancelled。放在 try 之外：
    # 这只是可观测/可控制性元数据，不得因它失败而丢掉日志绑定
    try:
        job.bind_thread()
    except Exception:  # noqa: BLE001 — stub job（既有测试）没有该方法时忽略
        pass
    try:
        # API 任务从本次运行开始启用 token 统计（CLI 不走本函数）。只置内存标记：
        # 报告据此决定是否写「总 Token 用量」行，不能把未统计伪装成 0。
        job.token_usage_tracked = True
    except Exception:  # noqa: BLE001 — stub job / __slots__ 时忽略
        pass
    try:
        buf = job_log_store.register(job.job_id, job_dir / LOG_FILE_NAME)
        prev = bind_job_log(job.job_id, job)
        job.mock = mock_mode_enabled()
        source = '前端参数' if requested_mock is not None else '继承容器配置'
        buf.append(
            f'===== 任务开始 task={job.task_type} mock={job.mock} (来源: {source}) '
            f'resumed={job.resumed} job_id={job.job_id} =====',
            'info',
        )
        for line in config_lines():
            buf.append(line, 'info')
        return prev
    except Exception as e:  # noqa: BLE001 — 见 docstring：日志失败不得影响任务
        if prev is not None:
            restore_job_log(prev)
        warning = f'[job] 任务日志绑定失败，本次降级为不进任务日志: {type(e).__name__}: {e}'
        if buf is not None:
            # 已经拿到该任务的 buffer：告警写进它，用户就能在日志面板与 job.log
            # 里看到「日志为什么是空的」。这条写入同为 best-effort —— 告警自身
            # 失败不得影响任务，因此就地兜住，绝不外抛。
            try:
                buf.append(warning, 'error')
            except Exception:  # noqa: BLE001 — 告警写不进去就放弃，绝不外抛
                pass
        else:
            # 残余情形：连该任务的 buffer 都没拿到（register 本身失败，或调用方
            # 传入的不是完整 Job）。此时告警只能进 stderr；装了 Tee 后它落在
            # global_buffer，而该 buffer 没有任何接口暴露给前端、服务上也没有
            # SSH —— 这条告警**用户看不到**。不假装它可见：此处只保证不静默
            # （留在容器日志里），用户侧的可见性由后续任务承接。
            print(warning, file=sys.stderr)
        return None


def _fail_job(job: Job, exc: BaseException, label: str) -> None:
    """统一的失败收尾：分类 → 结构化错误 → 状态。

    ``JobCancelled`` 单独走 canceled 分支：它是用户主动终止，不是失败，
    也不应写 ``job.result``（半成品不得被当成结果展示）。
    """
    progress = _merged_progress(job)
    stage = progress.get('stage') or ''
    stage_index = progress.get('stage_index')
    error = classify_pipeline_error(exc, stage=stage, stage_index=stage_index)

    if isinstance(exc, JobCancelled):
        job.set_error(error)
        job.update(JobStatus.CANCELED, '任务已被用户终止')
        print(f'[job] cancelled by user at stage={stage or "(未知)"}', file=sys.stderr)
        return

    job.set_error(error)
    job.update(JobStatus.FAILED, f'{label} failed: {type(exc).__name__}: {exc}')
    traceback.print_exc()


def input_filenames_from_params(params: Optional[dict]) -> list[str]:
    """从参数快照取出上传文件名（不含目录）。

    与 :func:`job_input_filenames` 同源，区别只在数据来源：历史结果列表读的是
    磁盘 manifest 里的 ``params``，那时内存中并没有对应的 ``Job`` 对象（进程
    重启后跑完的任务不会被启动扫描载入）。

    追溯表兼容两套快照形状：新式为 ``trace_files`` 列表，旧式（Issue #119 早期）
    为 device_icd_trace_file / system_device_trace_file 两个单文件键。
    """
    params = params or {}
    names = []
    for key in _INPUT_FILE_PARAM_KEYS:
        value = params.get(key)
        if value:
            names.append(Path(value).name)
    trace = params.get("trace_files")
    rels = list(trace) if isinstance(trace, list) else [
        params.get(k) for k in _LEGACY_TRACE_PARAM_KEYS]
    names.extend(Path(r).name for r in rels if r)
    return names


def job_input_filenames(job: Job) -> list[str]:
    """任务列表展示用：从参数快照取出上传文件名（不含目录）。"""
    return input_filenames_from_params(job.params)


def _parse_progress(message: Optional[str]) -> dict:
    """从 pipeline 写到 job.message 的字符串中解析 stage / case index。

    V4 pipeline.py 输出格式（反向 6 步 / 正向 8 步）：
      反向（correctness，6 步）：
      - "Step 1/6: Parsing input files"
      - "Step 2/6: SWHLR AI labeling"
      - "Step 3/6: Reverse matching ..."
      - "Step 4/6: Multi-agent judging ..."
      - "Step 5/6: Review agent consensus ..."
      - "Step 6/6: Generating report"
      正向（completeness，8 步）：
      - "Step 1/8: Parsing input files"
      - "Step 2/8: Forward scope"
      - "Step 3/8: Building forward ICD blocks"
      - "Step 4/8: Building HLR identity index"
      - "Step 5/8: Candidate recall"
      - "Step 6/8: Deterministic coverage judgment"
      - "Step 7/8: AI three-state review"
      - "Step 8/8: Consolidating coverage + generating reports"
    """
    out = {"stage": "", "stage_index": None, "stage_total": None, "case_index": None, "case_total": None}
    if not message:
        return out
    m = re.search(r"Step\s+([\d.]+)/(\d+)", message)
    if m:
        out["stage_index"] = int(float(m.group(1)))
        out["stage_total"] = int(m.group(2))
        si = out["stage_index"]
        if out["stage_total"] == 8:
            # 正向完整性分析（8 步）
            stage_names = {
                1: "parse", 2: "scope", 3: "blocks", 4: "identity_index",
                5: "candidate_recall", 6: "deterministic", 7: "ai_review", 8: "report",
            }
            out["stage"] = stage_names.get(si, "")
        else:
            if si == 1:
                out["stage"] = "parse"
            elif si == 2:
                out["stage"] = "label"
            elif si == 3:
                out["stage"] = "match"
            elif si == 4:
                out["stage"] = "multi_judge"
            elif si == 5:
                out["stage"] = "review"
            elif si == 6:
                out["stage"] = "report"
    m2 = re.search(r"\((\d+)\s*cases", message)
    if m2:
        out["case_total"] = int(m2.group(1))
    return out


def _merged_progress(job: Job) -> dict:
    """合并 pipeline 上报的结构化进度与 message 正则兜底。

    I-1：错误分类（_fail_job）与状态查询（jobs.get_v4_job_status）必须用
    同一个 stage 来源，否则同一次失败的 error.stage 会为空、而顶层 stage 非空。

    Step 5 / 5.5 / 5.6 / 6 只更新 ``job.message``、不调用 ``set_progress``，
    结构化进度里的 stage 仍停在 Step 4。message 解析出的步骤序号更大时以
    message 为准，否则复核 / 报告阶段会被误报成 multi_judge（前端进度条与
    失败分类都会受影响）。
    """
    progress = dict(job.progress or {})
    parsed = _parse_progress(job.message)
    parsed_index = parsed.get("stage_index")
    current_index = progress.get("stage_index")
    if parsed_index is not None and (current_index is None or parsed_index > current_index):
        for key in ("stage", "stage_index", "stage_total"):
            value = parsed.get(key)
            if value not in (None, ""):
                progress[key] = value
    for key, value in parsed.items():
        progress.setdefault(key, value)
    return progress


def derive_outputs(output_dir: Path) -> dict:
    """扫 output_dir 检查各 V4 输出文件是否存在，返回 V4JobOutputs 字段对应 dict。"""
    return {k: (output_dir / filename).exists() for k, filename in V4_OUTPUT_FILES.items()}


def derive_mock_models(output_dir: Path) -> list[str]:
    """按 ADR-001 D5 规则从 multi_judge_results.json.providers ∩ {"minimax","qwen"} 取 mock_models。"""
    path = output_dir / V4_INTERMEDIATE_JSON["multi_judge"]
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        sources = data.get("providers", []) or []
        return [p for p in sources if p in MOCK_ONLY_PROVIDERS]
    except Exception:
        return []


def derive_consensus_summary(output_dir: Path) -> dict:
    """反读 consensus_results.json 提取 agreement / star / status 分布。"""
    out = {"agreement_distribution": {}, "star_distribution": {}, "status_distribution": {}, "average_star_rating": 0.0, "judged_count": 0, "degradation": {}}
    path = output_dir / V4_INTERMEDIATE_JSON["consensus"]
    if not path.exists():
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        summary = data.get("summary", {}) or {}
        out["agreement_distribution"] = summary.get("agreement_distribution", {}) or {}
        out["star_distribution"] = summary.get("star_distribution", {}) or {}
        out["status_distribution"] = summary.get("status_distribution", {}) or {}
        out["average_star_rating"] = float(summary.get("average_star_rating", 0.0) or 0.0)
        out["judged_count"] = int(summary.get("total", 0) or 0)
        out["degradation"] = data.get("degradation", {}) or {}
    except Exception:
        pass
    return out


def derive_match_summary(output_dir: Path) -> dict:
    """反读 reverse_matches.json 提取 eoicd_blocks / matched/pending/unmatched 等计数。"""
    out = {
        "eoicd_blocks_total": 0,
        "eoicd_blocks_matched": 0,
        "matched_count": 0,
        "pending_count": 0,
        "unmatched_count": 0,
    }
    path = output_dir / V4_INTERMEDIATE_JSON["reverse_matches"]
    if not path.exists():
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        stats = data.get("stats", {}) or {}
        # V4 stats 键是中文："hlr_total", "hlr_已匹配", "hlr_待确定", "hlr_无匹配", "eoicd_blocks_total", "eoicd_blocks_matched"
        for k_zh, k_en in [("hlr_已匹配", "matched_count"), ("hlr_待确定", "pending_count"), ("hlr_无匹配", "unmatched_count")]:
            v = stats.get(k_zh, 0)
            try:
                out[k_en] = int(v)
            except Exception:
                out[k_en] = 0
        try:
            out["eoicd_blocks_total"] = int(stats.get("eoicd_blocks_total", 0))
        except Exception:
            pass
        try:
            out["eoicd_blocks_matched"] = int(stats.get("eoicd_blocks_matched", 0))
        except Exception:
            pass
    except Exception:
        pass
    return out


def derive_reference_summary(output_dir: Path) -> Optional[dict]:
    """从落盘 reference_statistics.json 派生安全摘要（缺失/损坏/未启用 → None）。"""
    path = output_dir / "reference_statistics.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    summary = build_safe_reference_summary(data, None)
    return summary if summary.get("enabled") is True else None


def derive_eoicd_hlr_counts(output_dir: Path) -> dict:
    """反读 eoicd_requirements.json 与 hlr_requirements.json 计数。"""
    out = {"eoicd_count": 0, "hlr_count": 0}
    eoicd_p = output_dir / V4_INTERMEDIATE_JSON["eoicd_requirements"]
    if eoicd_p.exists():
        try:
            data = json.loads(eoicd_p.read_text(encoding="utf-8"))
            out["eoicd_count"] = int(data.get("total_after_dedup", 0))
        except Exception:
            pass
    hlr_p = output_dir / V4_INTERMEDIATE_JSON["hlr_requirements"]
    if hlr_p.exists():
        try:
            data = json.loads(hlr_p.read_text(encoding="utf-8"))
            out["hlr_count"] = int(data.get("total_count", 0))
        except Exception:
            pass
    return out


def _reuse_parse_inputs(
    job: Job, output_dir: Path, hlr_path: Path, *, reference_enabled: bool = False
) -> tuple[Path, Optional[Path]]:
    """续跑时改传已落盘的解析产物，走管线自带的 ``[skip]`` 分支。

    Step 1 的解析（Excel/Word → JSON）不含 LLM 调用，产物落盘后即可复用：
    实测每次续跑省 ~26s（38s → 11s）。复用条件必须是**续跑**（job.resumed）——
    首跑时同名文件可能是上一轮的残留，当成解析结果用会让新上传的输入文件
    完全不生效。两份产物缺一不可：只复用其中一份会把两次不同的输入拼在一起。

    启用引用解析增强时，HLR 解析/消解由引用适配层按指纹决定是否复用，
    这里只复用 EoICD 解析产物，不再把旧的 ``hlr_requirements.json``
    当作“解析已完成”直接跳过。

    Returns:
        ``(hlr_arg, eoicd_json_arg)``。不满足复用条件时返回
        ``(hlr_path, None)``，与改动前的调用完全一致。
    """
    if not job.resumed:
        return hlr_path, None
    eoicd_json = output_dir / V4_INTERMEDIATE_JSON["eoicd_requirements"]
    hlr_json = output_dir / V4_INTERMEDIATE_JSON["hlr_requirements"]
    if reference_enabled:
        if eoicd_json.exists():
            return hlr_path, eoicd_json
        return hlr_path, None
    if eoicd_json.exists() and hlr_json.exists():
        return hlr_json, eoicd_json
    return hlr_path, None


def _resolve_runtime_profile(
    profile: ControllerProfile, hlr_schema: Optional[dict]
) -> ControllerProfile:
    """按任务快照套用自定义表格样式；native/未传样式时原样返回 profile。"""
    if not hlr_schema or hlr_schema.get("mode") != "custom":
        return profile
    return build_profile_with_schema(
        profile, validate_schema_payload(hlr_schema["schema"])
    )


def _env_flag(name: str) -> bool:
    """解析 1/true/yes/on 形式的布尔环境变量（大小写不敏感）。"""
    return (os.environ.get(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def cleanup_completed_outputs(job: Job, output_dir: Path) -> None:
    """删除已完成反向任务不再需要的中间产物（best-effort，绝不抛异常）。

    这些文件只在续跑时被读取，而 ``completed`` 任务不可续跑
    （``resume_v4_job`` 只接受 interrupted / canceled）。因此只在
    ``job.status == COMPLETED`` 时删除；失败 / 中断 / 终止任务原样保留，
    供续跑与排查。

    必须放在 ``job.update(JobStatus.COMPLETED)`` 之后调用：先落完成状态再删
    文件，进程若在中间崩溃，最坏只是留下可清理的旧文件，不会出现「任务可续跑
    但解析产物已丢」的半状态。
    """
    if job.status != JobStatus.COMPLETED:
        return
    if _env_flag(KEEP_ARTIFACTS_ENV):
        print(
            f"  [cleanup] {KEEP_ARTIFACTS_ENV}=1, keep completed-job artifacts: "
            f"{output_dir}"
        )
        return
    for name in COMPLETED_ONLY_ARTIFACTS:
        path = output_dir / name
        try:
            size = path.stat().st_size
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            # 清理失败不得把已完成任务转成失败，也不影响其它文件
            print(f"  [cleanup] failed to remove {name}: {exc}", file=sys.stderr)
            continue
        print(f"  [cleanup] removed {name} ({size} bytes)")


_DYNAMIC_REDIS_BACKOFF_S = 30.0


def _build_dynamic_concurrency(job: Job) -> Optional[DynamicConcurrency]:
    """ADR-012：为 Celery 任务构造运行中可伸缩的 case 并发配置。

    inline / CLI / 关闭动态并发时返回 None，沿用固定 env 并发。Redis 不可用
    时 fail-open：读取额度回落到保底 2，硬闸暂时放行；连续失败 30 秒内不再
    访问 Redis，避免长任务在控制面抖动时被每次 case 的 2s 超时拖慢。
    """
    if not execution_config.use_celery():
        return None
    if not execution_config.dynamic_concurrency_enabled():
        return None
    if not job.run_token:
        return None

    from app.execution import control

    budget = execution_config.llm_concurrency_budget()
    cap = execution_config.case_slot_cap()
    min_slots = execution_config.case_slot_min()
    counter = itertools.count(1)
    down_until = [0.0]

    def _redis_down() -> bool:
        return time.monotonic() < down_until[0]

    def _mark_redis_down(exc: BaseException) -> None:
        if _redis_down():
            return
        down_until[0] = time.monotonic() + _DYNAMIC_REDIS_BACKOFF_S
        print(
            f"[concurrency] redis unavailable, fail-open for "
            f"{int(_DYNAMIC_REDIS_BACKOFF_S)}s: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )

    def limit_provider() -> int:
        if _redis_down():
            return min_slots
        try:
            slots = control.case_slots(job.job_id)
        except control.RedisUnavailable as exc:
            _mark_redis_down(exc)
            return min_slots
        return int(slots) if slots else min_slots

    def acquire_lease() -> Optional[str]:
        token = f"{job.job_id}:{job.run_token}:{next(counter)}"
        if _redis_down():
            return token
        try:
            return (
                token
                if control.acquire_case_slot(token, budget)
                else None
            )
        except control.RedisUnavailable as exc:
            _mark_redis_down(exc)
            return token

    def release_lease(token: str) -> None:
        if _redis_down():
            return
        try:
            control.release_case_slot(token)
        except control.RedisUnavailable as exc:
            _mark_redis_down(exc)

    return DynamicConcurrency(
        limit_provider=limit_provider,
        max_workers=cap,
        acquire_lease=acquire_lease,
        release_lease=release_lease,
    )


def _build_reverse_model_snapshot(
    judge_providers: Optional[list[str]],
    *,
    mock: bool,
    registry=None,
    runtime_settings=None,
    degradation_config=None,
):
    """在任务执行开始边界冻结模型快照（F3-02）。

    任务请求只贡献非秘密数据：显式候选实例 ID（无则 ``None`` → 注册表默认可用
    裁判集合）与生效的 mock 模式。凭证/绑定始终在本进程按本地注册表重建并只
    保存在快照私有 ``bindings`` 中；不读取也不改写任何进程环境变量。

    ``registry`` / ``runtime_settings`` / ``degradation_config`` 仅用于测试注入；
    ``runtime_settings=None`` 表示读取当前落盘设置（``{}`` 表示无覆盖）。
    """
    from app.model_registry import load_registry
    from app.model_snapshot import build_run_snapshot
    from app.runtime_settings import get_runtime_settings
    from app.v4.degradation.config import DegradationConfig

    reg = load_registry() if registry is None else registry
    settings = (
        get_runtime_settings(registry=reg) if runtime_settings is None else runtime_settings
    )
    config = DegradationConfig.from_env() if degradation_config is None else degradation_config
    return build_run_snapshot(
        reg,
        requested_judges=judge_providers,
        runtime_settings=settings,
        mock=bool(mock),
        degradation_config=config,
    )


def _effective_mock_for_new_task(use_mock_llm: Optional[bool]) -> bool:
    """解析新任务在「此刻」生效的 mock 布尔值（与 _begin_job_run 同口径）。

    显式 ``use_mock_llm`` 优先；未传时继承当前运行时绑定/容器环境。该值写入
    冻结快照与 ``judge_selection.mock``：续跑时环境不一致会显式不可恢复，而不是
    静默换用真实调用或模拟输出。
    """
    previous = bind_runtime(RuntimeContext(use_mock_llm=use_mock_llm))
    try:
        return bool(mock_mode_enabled())
    finally:
        restore_runtime(previous)


def _rebuild_reverse_model_snapshot_from_marker(
    marker: Optional[dict],
    *,
    mock: bool,
    registry=None,
    runtime_settings=None,
    degradation_config=None,
):
    """按已落盘的 ``judge_selection`` 标记严格重建冻结快照（F3-04）。

    只有同一实例凭证轮换/私有端点重绑定可被接受（快照对外身份不变，执行时
    使用当前绑定的新凭证）；实例缺失/禁用/模型/适配器/思考/角色链/竞速策略
    任一变化 → :class:`JudgeSelectionUnrecoverable`（含修复指引，无回落）。
    """
    from app.model_registry import load_registry
    from app.runtime_settings import get_runtime_settings
    from app.v4.degradation.config import DegradationConfig

    reg = load_registry() if registry is None else registry
    settings = (
        get_runtime_settings(registry=reg) if runtime_settings is None else runtime_settings
    )
    config = DegradationConfig.from_env() if degradation_config is None else degradation_config
    return rebuild_snapshot_from_judge_selection(
        marker,
        registry=reg,
        runtime_settings=settings,
        mock=bool(mock),
        degradation_config=config,
    )


def run_v4_pipeline_thread(
    job: Job,
    job_dir: Path,
    hlr_path: Path,
    publisher_path: Optional[Path],
    subscriber_path: Optional[Path],
    trace_dir: Optional[Path],
    judge_providers: Optional[list[str]],
    use_mock_llm: Optional[bool],
    controller_profile: str = "ams",
    no_refine: bool = False,
    hlr_schema: Optional[dict] = None,
    reference_options: Optional[dict] = None,
    attachment_snapshots: Optional[list[dict]] = None,
    main_snapshot: Optional[dict] = None,
    judge_selection: Optional[dict] = None,
    legacy_manifest: bool = False,
) -> None:
    """在后台线程内跑 V4 反向管线；线程内绑定运行上下文；异常 → job.status=FAILED。

    ``judge_providers`` 为显式候选实例 ID 列表；``None``/空表示未显式指定（默认
    全部可用裁判）。执行开始时构建 :class:`TaskModelSnapshot` 并绑定到本任务
    线程的 ``RuntimeContext``；不修改 ``os.environ``。快照构建失败（例如没有任何
    已配置可用裁判）走统一失败收尾并给出清晰配置错误。

    F3-04 ``judge_selection``：新任务/新标记续跑只按冻结标记重建快照；``legacy_manifest=True``
    表示历史 manifest 完全没有标记，忽略旧原始 ``judge_providers`` 并按默认候选
    解析（不写回旧文件）。两者都未给时保留直接调用者的 F3-02 入口语义。
    """
    output_dir = job_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    # —— Issue #63 / Task 12: 加载 controller_profile（runner 在 backend/app/api/v4/runner.py，
    #     profiles 目录位于 backend/app/v4/profiles/；parents[2] 解析到 backend/app/）——
    reg = ProfileRegistry()
    reg.load_all(Path(__file__).resolve().parents[2] / "v4" / "profiles")
    profile = reg.get_or_raise(controller_profile)

    # 运行参数在本任务自己的线程内绑定（不再写进程 env，故任务可并发而不串台）；
    # 绑定是单次赋值，放在 try 之前，finally 中无条件恢复。
    prev_runtime = bind_runtime(RuntimeContext(use_mock_llm=use_mock_llm))
    prev_binding = None
    try:
        # F3-04 W4b durability boundary: a StageDurabilityError from an earlier
        # attempt poisoned this task output directory.  Fail every later API
        # run (same process or restarted) before logs/parsing/model/cache work;
        # never auto-retry in place or report cached recovery as success.  The
        # operator must use a fresh task/output directory or manually inspect
        # and remediate this scene first (removing the marker is deliberate).
        _raise_if_task_directory_durability_failed(output_dir)

        # 自定义表格样式只在解析之前套用一次，后续各阶段复用同一份 profile。
        # 必须放在 try 内：损坏的快照（如字符串 / 缺 schema）抛出的异常要落到
        # failed，否则会逃逸出工作线程，任务永远停在「等待开始」。
        profile = _resolve_runtime_profile(profile, hlr_schema)

        # 必须在绑定运行上下文之后调用：_begin_job_run 读取生效后的 mock 模式
        prev_binding = _begin_job_run(job, job_dir, use_mock_llm)

        # F3-04：新任务按冻结标记严格重建快照；历史 manifest 缺标记时忽略旧
        # judge_providers 表单默认值，按默认候选解析。标记缺失/不可恢复抛错走
        # 下方统一失败收尾（FAILED + 明确修复指引），绝不回落环境默认或换模型。
        # 直接调用且未带这两个新参数时保持 F3-02 请求候选语义。
        effective_mock = bool(mock_mode_enabled())
        if judge_selection is not None:
            snapshot = _rebuild_reverse_model_snapshot_from_marker(
                judge_selection, mock=effective_mock
            )
        elif legacy_manifest:
            snapshot = _build_reverse_model_snapshot(None, mock=effective_mock)
        else:
            snapshot = _build_reverse_model_snapshot(judge_providers, mock=effective_mock)
        bind_runtime(RuntimeContext(use_mock_llm=use_mock_llm, model_snapshot=snapshot))

        job.update(JobStatus.RUNNING, "Step 1/6: Parsing input files")

        # refine 仅 RPDU profile 启用，no_refine 可关闭（与 CLI --no-refine 一致做 A-B 对照）
        refine = (profile.profile_id == "rpdu") and (not no_refine)

        # 调 V4 in-process 流水线
        # 续跑时改传已落盘的解析产物（首跑仍传原始输入，eoicd_json=None）
        # 启用引用时由引用适配层决定 HLR 解析/消解复用，这里只复用 EoICD。
        reference_enabled = bool(
            reference_options and reference_options.get("enabled")
        )
        hlr_arg, eoicd_json_arg = _reuse_parse_inputs(
            job, output_dir, hlr_path, reference_enabled=reference_enabled
        )
        pipeline_kwargs = {
            "hlr": hlr_arg,
            "eoicd_json": eoicd_json_arg,
            "publisher": publisher_path,
            "subscriber": subscriber_path,
            "output_dir": output_dir,
            "job": job,
            "trace_dir": trace_dir,
            "profile": profile,
            "refine": refine,
            "dynamic": _build_dynamic_concurrency(job),
        }
        if reference_enabled:
            pipeline_kwargs.update(
                reference_options=reference_options,
                attachment_snapshots=list(attachment_snapshots or []),
                main_snapshot=main_snapshot,
            )
        result = run_reverse_pipeline(**pipeline_kwargs)

        # —— 反读落盘 JSON 派生结构化字段（避免在 runner 中实现 V4 Pydantic 序列化） ——
        outputs = derive_outputs(output_dir)
        mock_models = derive_mock_models(output_dir)
        consensus = derive_consensus_summary(output_dir)
        match_stats = derive_match_summary(output_dir)
        # 两个计数由管线随 PipelineResult 回传，不再反读 eoicd_requirements.json：
        # 那份 JSON 有 87.9MB，反读一次峰值 +163~247MB（BUG-20260923-008）。
        # getattr：测试桩的 run_reverse_pipeline 可能返回 None（既有契约），
        # 真实管线正常返回时两个字段必有值。
        counts = {
            "eoicd_count": getattr(result, "eoicd_count", 0),
            "hlr_count": getattr(result, "hlr_count", 0),
        }
        reference_summary = None
        if reference_enabled:
            raw_summary = getattr(result, "reference_summary", None)
            if isinstance(raw_summary, dict):
                candidate = build_safe_reference_summary(raw_summary, None)
                if candidate.get("enabled") is True:
                    reference_summary = candidate
            else:
                reference_summary = derive_reference_summary(output_dir)

        # 拼装 job.result
        job_result = {
            # V3 兼容字段
            "requirement_count": counts.get("hlr_count", 0),
            "difference_count": 0,
            # V4 输出（6 类对外）
            **outputs,
            "eoicd_count": counts.get("eoicd_count", 0),
            "eoicd_blocks_total": match_stats["eoicd_blocks_total"],
            "eoicd_blocks_matched": match_stats["eoicd_blocks_matched"],
            "hlr_count": counts.get("hlr_count", 0),
            "matched_count": match_stats["matched_count"],
            "pending_count": match_stats["pending_count"],
            "unmatched_count": match_stats["unmatched_count"],
            "judged_count": consensus["judged_count"],
            "star_distribution": consensus["star_distribution"],
            "status_distribution": {**consensus["status_distribution"], "无匹配": match_stats["unmatched_count"]},
            "average_star_rating": consensus["average_star_rating"],
            "mock_models": mock_models,
            "degradation": consensus.get("degradation", {}),
            "errors": [],
        }
        if reference_summary is not None:
            job_result["reference_summary"] = reference_summary
        job.result = job_result
        job.update(JobStatus.COMPLETED, "V4 reverse pipeline complete")
        # 完成状态已落盘后再删；非 completed（如强制终止）会在函数内直接返回
        cleanup_completed_outputs(job, output_dir)
    except JobCancelled as e:
        # 必须先于 Exception：JobCancelled 继承 BaseException，本不会被下面的
        # except Exception 捕获；显式列出是为了让取消走 canceled 而非 failed 分支。
        _fail_job(job, e, "V4 pipeline")
    except Exception as e:
        job.result = {
            "requirement_count": 0,
            "difference_count": 0,
            "eoicd_xlsx": (output_dir / V4_OUTPUT_FILES["eoicd_xlsx"]).exists(),
            "consistency_deepseek_xlsx": (output_dir / V4_OUTPUT_FILES["consistency_deepseek_xlsx"]).exists(),
            "consistency_minimax_xlsx": (output_dir / V4_OUTPUT_FILES["consistency_minimax_xlsx"]).exists(),
            "consistency_qwen_xlsx": (output_dir / V4_OUTPUT_FILES["consistency_qwen_xlsx"]).exists(),
            "consensus_xlsx": (output_dir / V4_OUTPUT_FILES["consensus_xlsx"]).exists(),
            "analysis_xlsx": (output_dir / V4_OUTPUT_FILES["analysis_xlsx"]).exists(),
            "mock_models": [],
            "degradation": {},
            "errors": [f"{type(e).__name__}: {e}"],
        }
        _fail_job(job, e, "V4 pipeline")
    finally:
        # 摘掉线程 ident（ident 会被后续线程复用，见 Job.unbind_thread）
        try:
            job.unbind_thread()
        except Exception:  # noqa: BLE001 — stub job 没有该方法时忽略
            pass
        # 恢复线程绑定（含模型快照），避免污染同线程的后续任务
        if prev_binding is not None:
            restore_job_log(prev_binding)
        restore_runtime(prev_runtime)


def build_reverse_run_kwargs(job: Job, job_dir: Path) -> dict:
    """按 manifest 参数快照重建反向管线入参（跨进程执行用）。

    调用方（Celery Worker）没有请求对象，路径只能从 ``job.params`` 还原；
    文件缺失时抛 FileNotFoundError，由路由或任务入口转成可读错误。
    """
    params = job.params or {}
    hlr_path = _require_file(job_dir, params.get("hlr_path"))
    publisher_path = _require_file(job_dir, params.get("publisher_path"))
    subscriber_path = _require_file(job_dir, params.get("subscriber_path"))
    if hlr_path is None or (publisher_path is None and subscriber_path is None):
        raise FileNotFoundError("manifest missing required input paths")

    trace_dir = _abs_path(job_dir, params.get("trace_dir"))
    if trace_dir is not None and not trace_dir.is_dir():
        raise FileNotFoundError(str(trace_dir))

    raw_ref_options = params.get("reference_options")
    reference_options = (
        normalize_reference_options(raw_ref_options)
        if isinstance(raw_ref_options, dict)
        else None
    )
    attachment_snapshots = (
        list(params.get("attachment_files") or [])
        if reference_options is not None
        else None
    )
    raw_judge_providers = params.get("judge_providers")
    if raw_judge_providers is None:
        requested_judges: Optional[list[str]] = None
    elif isinstance(raw_judge_providers, (list, tuple)):
        # None / 旧式空列表 = 未显式指定候选；非空列表 = 显式候选 ID 子集，原
        # 顺序保留。旧版本 manifest 曾把表单默认 ["deepseek"] 原样落盘，但旧
        # pipeline 读的是 import 期 env 常量、从未消费该字段；新任务未显式
        # 指定时明确写 null，不再写默认名字。
        requested_judges = [str(item) for item in raw_judge_providers] if raw_judge_providers else None
    else:
        raise ValueError("manifest judge_providers must be a list or null")
    # F3-04：标记存在即以它为准（结构严格校验）；完全缺失才是历史任务兼容。
    # 保留上方旧字段解析供既有调用方读取 judge_providers，但执行入口只消费标记。
    if JUDGE_SELECTION_KEY in params:
        judge_selection: Optional[dict] = normalize_judge_selection(
            params.get(JUDGE_SELECTION_KEY)
        )
        legacy_manifest = False
    else:
        judge_selection = None
        legacy_manifest = True
    return {
        "hlr_path": hlr_path,
        "publisher_path": publisher_path,
        "subscriber_path": subscriber_path,
        "trace_dir": trace_dir,
        "judge_providers": requested_judges,
        "use_mock_llm": params.get("use_mock_llm"),
        "controller_profile": params.get("controller_profile", "ams"),
        "no_refine": bool(params.get("no_refine", False)),
        "hlr_schema": params.get("hlr_schema"),
        "reference_options": reference_options,
        "attachment_snapshots": attachment_snapshots,
        "main_snapshot": params.get("reference_main"),
        "judge_selection": judge_selection,
        "legacy_manifest": legacy_manifest,
    }


def execute_reverse_job(job: Job, job_dir: Path) -> None:
    """Worker 进程入口：按 manifest 重建参数后复用 API 进程同一条管线线程函数。

    跨进程执行不能依赖请求上下文，因此这里只做「参数重建 + 调用」；状态写入、
    取消检查、失败分类都沿用 :func:`run_v4_pipeline_thread`，两种模式行为一致。
    """
    run_v4_pipeline_thread(job, job_dir, **build_reverse_run_kwargs(job, job_dir))


def launch_v4_pipeline(
    job: Job,
    job_dir: Path,
    hlr_path: Path,
    publisher_path: Optional[Path],
    subscriber_path: Optional[Path],
    trace_dir: Optional[Path],
    judge_providers: Optional[list[str]],
    use_mock_llm: Optional[bool],
    controller_profile: str = "ams",
    no_refine: bool = False,
    hlr_schema: Optional[dict] = None,
    security_levels: Optional[list[dict]] = None,
    attachment_files: Optional[list[dict]] = None,
    reference_options: Optional[dict] = None,
    main_snapshot: Optional[dict] = None,
    attachment_snapshots: Optional[list[dict]] = None,
    judge_selection: Optional[dict] = None,
    legacy_manifest: bool = False,
) -> None:
    """工厂：落盘参数快照 + 登记，然后按执行模式入队。

    - ``inline``：交给进程内队列（``job_scheduler``，并发上限
      ``MAX_CONCURRENT_JOBS``，默认 2，历史行为）；
    - ``celery``：先落 Redis 控制面票据，再发 Celery 消息；Worker 进程按
      manifest 重建参数执行。

    ``attachment_files`` 是只存储、不参与分析的附件快照（``path`` 相对
    ``job_dir`` / 原始 ``name`` / ``size``）。续跑时调用方不传该参数，函数会
    从 ``job.params`` 原样带回 —— 否则 ``set_dir`` 重写快照会把附件元数据清空，
    历史页就再也列不出/下不动这些文件。

    返回值恒为 None（三个调用方均不使用）。
    """
    # 每次运行生成新的代次票据：续跑不能复用旧 token，否则 Celery 的 revoked
    # 集合会把上一次被终止的任务 id 当成「已撤销」而拒绝执行新任务。
    job.run_token = uuid.uuid4().hex
    # 续跑（attachment_files=None）保留 manifest 里已有的附件记录；新任务
    # 由 coverage.py 显式传入本次上传的清单。恢复路径经 build_reverse_run_kwargs
    # 传入 attachment_snapshots 时作为等价来源（不覆盖原记录）。
    if attachment_files is not None:
        attachments_snapshot = list(attachment_files)
    elif attachment_snapshots is not None:
        attachments_snapshot = list(attachment_snapshots)
    else:
        attachments_snapshot = list(job.params.get("attachment_files") or [])
    normalized_ref_options = (
        normalize_reference_options(reference_options)
        if reference_options is not None
        else None
    )
    # F3-02：显式候选 ID（无则 None）与模式是任务请求数据；manifest 只落盘
    # 这些非秘密 ID/布尔值，不包含任何凭证、端点或完整快照绑定。Celery 消息
    # 只传 job_id + run_token，worker 启动时按本地注册表重建绑定并沿用请求 ID。
    requested_judges = list(judge_providers) if judge_providers else None
    # F3-04：新任务在此刻冻结实际生效候选（默认 = 启动解析结果；显式单/双/三
    # 保持请求顺序；显式单裁判绝不自动扩为三）。续跑只复用已有标记，不按当前
    # 请求/环境重新选择；完全无标记的历史 manifest 才走只读兼容。
    marker: Optional[dict] = None
    manifest_judges = requested_judges
    if judge_selection is not None:
        marker = normalize_judge_selection(judge_selection)
        # 已有标记是唯一权威：忽略原始 judge_providers 覆盖值（防篡改/旧字段漂移）。
        if marker["mode"] == "explicit":
            requested_judges = list(marker["candidates"])
        else:
            requested_judges = None
        manifest_judges = (
            list(marker["candidates"]) if marker["mode"] == "explicit" else None
        )
    elif legacy_manifest:
        # 保留历史文件原有表单字段字面值；不补标记，执行按默认候选。
        previous = job.params or {}
        raw_legacy = previous.get("judge_providers")
        manifest_judges = list(raw_legacy) if isinstance(raw_legacy, (list, tuple)) else raw_legacy
    else:
        effective_mock = _effective_mock_for_new_task(use_mock_llm)
        frozen_snapshot = _build_reverse_model_snapshot(
            requested_judges, mock=effective_mock
        )
        marker = build_judge_selection_marker(
            frozen_snapshot,
            requested_judges=requested_judges,
            mock=effective_mock,
        )
    # 落盘参数快照（供进程重启后按原参数继续执行）；必须在入队之前完成，
    # 保证 POST 返回时 manifest 已存在。
    manifest_params = {
        "hlr_path": _rel_path(job_dir, hlr_path),
        "publisher_path": _rel_path(job_dir, publisher_path),
        "subscriber_path": _rel_path(job_dir, subscriber_path),
        "trace_dir": _rel_path(job_dir, trace_dir),
        "judge_providers": manifest_judges,
        "use_mock_llm": use_mock_llm,
        "controller_profile": controller_profile,
        "no_refine": no_refine,
        "hlr_schema": hlr_schema,
        "security_levels": list(security_levels or []),
        "attachment_files": attachments_snapshot,
    }
    if marker is not None:
        manifest_params[JUDGE_SELECTION_KEY] = marker
    # 旧客户端/旧 manifest 不写新增引用键，保持原记录形状。
    if normalized_ref_options is not None:
        manifest_params["reference_options"] = normalized_ref_options
    if main_snapshot is not None:
        manifest_params["reference_main"] = main_snapshot
    # 每次运行都从「未排队」开始；是否进入账号队列由 task_queue.submit_job
    # 在落盘参数后按当前账号是否已有活动任务决定。
    job.user_queue_waiting = False
    job.queued_at = None
    job.set_dir(job_dir, manifest_params)
    # 登记即「已承诺运行」：在此之前失败的上传请求不会留下 pending 幽灵任务
    # （见 JobManager.new_job）。
    job_manager.register(job)

    if execution_config.use_celery():
        try:
            # 业务用户按账号串行：空闲立即投递 Celery，否则进入账号队列等待。
            task_queue.submit_job(job)
        except dispatcher.QueueUnavailable as exc:
            # 入队失败 ≠ 任务失败：输入已保存，队列恢复后用户可点「继续」。
            # 落 interrupted（可续跑态），而不是 failed（终态）。
            job.update(
                JobStatus.INTERRUPTED,
                f'任务队列不可用，未开始执行，可稍后继续：{exc}',
            )
            raise
        return

    job_scheduler.submit(job, functools.partial(
        run_v4_pipeline_thread,
        job, job_dir, hlr_path, publisher_path, subscriber_path, trace_dir,
        requested_judges, use_mock_llm, controller_profile, no_refine, hlr_schema,
        reference_options=normalized_ref_options,
        attachment_snapshots=attachments_snapshot if normalized_ref_options is not None else None,
        main_snapshot=main_snapshot,
        judge_selection=marker,
        legacy_manifest=(legacy_manifest and marker is None),
    ))


def relaunch_from_manifest(job: Job, job_dir: Path) -> None:
    """按参数快照重启一个被中断的任务。

    参数完全取自 ``job.params``（不接受调用方覆盖），保证恢复后的 label 缓存
    等语义与首次运行一致。先校验输入文件，缺失则抛 FileNotFoundError 且任务
    状态保持不变；校验通过后才入队（不预置 running —— 入队即落 pending +
    排队提示，任务真正开跑要等队列出空位，由管线线程入口落 running）。
    """
    params = job.params or {}
    forward = job.task_type == "completeness"

    # —— 先校验，再改状态：校验失败时任务必须保持原样（仍是 interrupted/canceled）——
    if forward:
        if not execution_config.forward_enabled():
            raise ForwardPipelineDisabled(
                '正向完整性分析在当前部署中未启用（仅启用反向管线）'
            )
        hlr_path = _require_file(job_dir, params.get("hlr_path"))
        publisher_path = _require_file(job_dir, params.get("publisher_path"))
        subscriber_path = _require_file(job_dir, params.get("subscriber_path"))
        if hlr_path is None or (
            publisher_path is None and subscriber_path is None
        ):
            raise FileNotFoundError("manifest missing required input paths")
    else:
        # 反向：统一从快照重建入参（文件/追溯目录存在性在这里一并校验）
        run_kwargs = build_reverse_run_kwargs(job, job_dir)

    # 复位取消标志：同一进程内续跑一个已终止的任务时，Job 仍带着上次取消置位
    # 的 Event（``from_manifest`` 的复位只在进程重启重建 Job 时发生）。不复位
    # 则管线第一个检查点立刻再抛 JobCancelled。
    job.clear_cancel()
    # 恢复运行标记 + 计数重置（二次恢复不得累加上一轮的计数）
    job.resumed = True
    job.reuse = {"reused": 0, "rerun": 0}
    # 刻意**不**重置 total_tokens：续跑口径是「累计整个任务」，新任务才从 0 开始。
    # 不在此处预置 RUNNING：入队由 job_scheduler/celery 统一落 pending + 排队提示，
    # 排队期间前端如实显示「等待开始 / 任务已排队…」；真正开跑由管线线程入口
    # 落 running + Step 1/N（否则排队等待时会被显示成「正在分析」）。

    if forward:
        return launch_forward_pipeline(
            job=job,
            job_dir=job_dir,
            hlr_path=hlr_path,
            publisher_path=publisher_path,
            subscriber_path=subscriber_path,
            analysis_mode=params.get("analysis_mode", "full"),
            trace_files=_trace_paths_from_params(job_dir, params),
            use_mock_llm=params.get("use_mock_llm"),
            controller_profile=params.get("controller_profile"),
            security_levels=params.get("security_levels") or [],
        )

    return launch_v4_pipeline(
        job=job,
        job_dir=job_dir,
        security_levels=params.get("security_levels") or [],
        **run_kwargs,
    )


# ============================================================
# Forward completeness (EoICD → HLR)
# ============================================================

# 正向完整性分析对外输出文件（2 类；ADR-001 D7 不对外暴露中间 JSON）
FORWARD_OUTPUT_FILES = {
    "forward_xlsx": "EoICD至HLR正向完整性分析明细.xlsx",
    "forward_docx": "EoICD至HLR正向完整性分析报告.docx",
}

def derive_forward_outputs(output_dir: Path) -> dict:
    """检查正向完整性分析两个对外文件是否存在。"""
    return {k: (output_dir / filename).exists() for k, filename in FORWARD_OUTPUT_FILES.items()}


# 正向汇总零值基线：新任务由 forward_summary.json 提供；Issue #119 之前的历史任务
# 只有旧口径的中间 JSON，数字无法映射到新口径，故不再反读（显示零值而非错误数字）。
_FORWARD_SUMMARY_ZERO = {
    "analysis_mode": "", "total_blocks": 0, "covered_direct": 0, "covered_aggregate": 0,
    "parent_referenced": 0, "possible": 0, "uncovered": 0, "unsupported": 0,
    "input_error": 0, "ai_reviewed": 0, "eoicd_count": 0, "hlr_count": 0,
}


def derive_forward_summary(output_dir: Path) -> dict:
    """读新正向管线落盘的 forward_summary.json（快照）；缺失 → 零值。"""
    out = dict(_FORWARD_SUMMARY_ZERO)
    data = forward_artifacts.read_summary(output_dir)
    if isinstance(data, dict):
        for key in out:
            if key in data and data[key] is not None:
                out[key] = data[key]
    return out


def run_forward_pipeline_thread(job: Job, job_dir: Path, params: ForwardJobParams) -> None:
    """在后台线程内跑正向多 judge 一致性分析；线程内绑定运行上下文；异常 → FAILED。"""
    prev_runtime = bind_runtime(RuntimeContext(use_mock_llm=params.use_mock_llm))
    prev_binding = None
    try:
        # 必须在绑定运行上下文之后调用：_begin_job_run 读取生效后的 mock 模式
        prev_binding = _begin_job_run(job, job_dir, params.use_mock_llm)
        run_forward_job(job, job_dir, params)
    except JobCancelled as e:
        # 必须先于 Exception：JobCancelled 继承 BaseException（同反向管线）
        _fail_job(job, e, "V4 forward pipeline")
    except Exception as e:
        output_dir = job_dir / "output"
        job.result = {
            "forward_xlsx": (output_dir / FORWARD_OUTPUT_FILES["forward_xlsx"]).exists(),
            "forward_docx": (output_dir / FORWARD_OUTPUT_FILES["forward_docx"]).exists(),
            "analysis_mode": params.analysis_mode,
            "total_blocks": 0,
            "errors": [f"{type(e).__name__}: {e}"],
        }
        _fail_job(job, e, "V4 forward pipeline")
    finally:
        # 摘掉线程 ident（ident 会被后续线程复用，见 Job.unbind_thread）
        try:
            job.unbind_thread()
        except Exception:  # noqa: BLE001 — stub job 没有该方法时忽略
            pass
        if prev_binding is not None:
            restore_job_log(prev_binding)
        restore_runtime(prev_runtime)


def launch_forward_pipeline(
    job: Job,
    job_dir: Path,
    hlr_path: Path,
    publisher_path: Optional[Path],
    subscriber_path: Optional[Path],
    analysis_mode: str,
    trace_files: tuple[Path, ...],
    use_mock_llm: Optional[bool],
    controller_profile: Optional[str] = None,
    security_levels: Optional[list[dict]] = None,
) -> None:
    """工厂：落盘参数快照 + 登记，然后交给进程内队列；语义同 launch_v4_pipeline。

    参数与落盘字段保持与旧正向一致（续跑/completeness 端点兼容），仅新增
    controller_profile（Issue #119 系统类型下拉）；追溯表为单字段多文件
    ``trace_files`` 列表（EPS 4 层链需 3 张表），旧快照双键由
    :func:`_trace_paths_from_params` 兼容读取。

    正向尚未接入 Celery Worker：Celery 部署下默认关闭（``FORWARD_PIPELINE_ENABLED``
    未设置即关闭），这里再做一次防御性拦截，避免其它调用点绕过路由直接启动。
    """
    if not execution_config.forward_enabled():
        raise ForwardPipelineDisabled(
            '正向完整性分析在当前部署中未启用（仅启用反向管线）'
        )
    params = ForwardJobParams(
        hlr_path=hlr_path,
        publisher_path=publisher_path,
        subscriber_path=subscriber_path,
        analysis_mode=analysis_mode,
        use_mock_llm=use_mock_llm,
        trace_files=tuple(trace_files),
        controller_profile=controller_profile,
    )
    job.user_queue_waiting = False
    job.queued_at = None
    job.set_dir(job_dir, {
        "hlr_path": _rel_path(job_dir, hlr_path),
        "publisher_path": _rel_path(job_dir, publisher_path),
        "subscriber_path": _rel_path(job_dir, subscriber_path),
        "analysis_mode": analysis_mode,
        "trace_files": [_rel_path(job_dir, p) for p in trace_files],
        "use_mock_llm": use_mock_llm,
        "controller_profile": controller_profile,
        "security_levels": list(security_levels or []),
    })
    job_manager.register(job)
    job_scheduler.submit(job, functools.partial(
        run_forward_pipeline_thread, job, job_dir, params,
    ))
