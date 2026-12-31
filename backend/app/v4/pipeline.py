# -*- coding: utf-8 -*-
"""Pipeline orchestration: reverse analysis workflow."""

# 取消检查点策略：每个 Step 开头 + Step 4 / Step 5.5 的每个 case 边界
# + Step 1 的子步骤边界（解析发布方 / 解析订阅方 / 解析 HLR / 生成条目化清单，
#   其中 Excel 解析另在 parsers/eoicd_excel_parser 里按行间隔埋点）。
# 取消是协作式的——已发出的 HTTP 请求无法中断，其结果会被丢弃。
# 模块级 raise_if_cancelled / report_progress 在未绑定 job（CLI 路径）时静默 no-op。

from __future__ import annotations

import concurrent.futures
import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import textwrap
import threading
import time
import types
import unicodedata
from collections.abc import Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from pathlib import Path

from app.v4.comparison.multi_judge import (
    _judge_with_provider_sync,
    _build_judge_system_prompt,
)
from app.v4.comparison.report_generator import generate_consensus_reverse_report
from app.v4.comparison.re_review import re_review_judgments
from app.v4.comparison.review_agent import merge_authoritative_consensus, review_judgments, _build_summary
from app.v4.config import JUDGE_PROVIDERS
from app.v4.concurrency import DynamicConcurrency, run_parallel_ordered
from app.v4.degradation import DegradationConfig, DegradationContext
from app.v4.degradation.budget import CaseBudget
from app.v4.degradation.concurrency import (
    _get_drain_executor,
    _submit_with_gate,
)
from app.v4.degradation.fallback import classify_exception, make_error_judgment
from app.v4.doc_generators.excel_generator import generate_eoicd_excel
from app.v4.doc_generators.diff_report_excel_generator import (
    generate_consistency_report,
    generate_consensus_report as gen_consensus_report,
)
from app.v4.doc_generators.analysis_report_excel_generator import generate_analysis_report
from app.v4.doc_generators.dynamic_report_excel_generator import (
    generate_dynamic_consensus_report,
    generate_dynamic_single_report,
    generate_dynamic_single_models_report,
)
from app.v4.reporting.adoption_projection import (
    project_adoption_facts,
    project_public_artifacts,
)
from app.v4.reporting.output_manifest import (
    PUBLISHER_MARKER,
    manifest_path,
    publish_output_manifest,
    read_manifest,
)
from app.v4.reporting.analysis_report_builder import (
    ANALYSIS_REPORT_DATA_FILENAME,
    build_analysis_report_data,
)
from app.job_manager import Job, JobStatus, raise_if_cancelled, report_progress
from app.runtime_context import current_model_snapshot
from app.v4.matching.glossary_index import (
    attach_glossary_hits,
    build_glossary_index,
)
from app.v4.matching.hlr_classifier import enrich_all_labels
from app.v4.matching.hlr_labeler import label_hlrs
from app.v4.matching.internal_bus import is_internal_match_evidence
from app.v4.matching.reverse_case_builder import build_reverse_cases
from app.v4.matching.reverse_matcher import match_reverse
from app.v4.matching.signal_profiler import build_profiles, build_blocks, ICDBlock
from app.v4.matching.entry_filter import should_keep
from app.v4.llm_cache import LLMCache, ReuseTracker, open_llm_cache
from app.v4.models import (
    ConsensusOutput,
    EoICDOutput,
    HLROutput,
    HLRLabelOutput,
    MultiJudgeOutput,
    PipelineResult,
    ReverseJudgmentOutput,
    ReverseMatchOutput,
)
from app.v4.parsers.eoicd_excel_parser import (
    EoICDExcelParser,
    load_side_pairs,
    write_side_pairs,
)
from app.v4.parsers import create_hlr_parser
from app.v4.parsers.zip_entry_normalize import ensure_standard_zip
from app.v4.profiles.base import ControllerProfile, TraceabilityConfig
from app.v4.profiles import apply_hlr_preprocess_hook
from app.v4.reference_integration import store as reference_store
from app.v4.reference_integration.aggregate import (
    aggregate_reference_stage,
    merge_units_for_judging,
)
from app.v4.reference_integration.keys import analysis_text, req_internal_key
from app.v4.reference_integration.options import normalize_reference_options
from app.v4.reference_integration.prompt_section import review_context_by_case_id
from app.v4.reference_integration.report_view import (
    build_reference_notes,
    build_safe_reference_summary,
)
from app.v4.reference_integration.resolution import run_reference_stage
from app.v4.reference_integration.units import build_reference_units
from app.v4.traceability import build_trace_index, name_to_block_key


def _resolve_profile(profile: ControllerProfile | None) -> ControllerProfile:
    """Return the provided profile, or fall back to the registry's AMS default.

    Centralizes registry lookup so that callers passing ``profile=None`` get
    byte-identical behaviour to pre-#63 code (AMS defaults). Raises a clear
    RuntimeError if neither is available.
    """
    if profile is not None:
        return profile
    from app.v4.profiles import init_registry, get_registry

    reg_dir = Path(__file__).resolve().parent / "profiles"
    try:
        init_registry(reg_dir)
        return get_registry().get_or_raise("ams")
    except Exception as e:
        raise RuntimeError(
            "No profile provided and default AMS profile not found. "
            "Pass profile=... explicitly or initialize the registry."
        ) from e


def _write_text_atomic(path: Path, text: str) -> None:
    """先写同目录临时文件再原子改名，避免留下半截 JSON。

    续跑会把落盘的解析产物直接当成解析结果加载（见 runner._reuse_parse_inputs），
    因此半截文件不只是让本次运行失败 —— 该任务此后每次续跑都会解析失败，只能
    放弃重传。退出码非 0 或容器在写盘窗口内被重启都会造成这种残留。
    """
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)  # POSIX/Windows 均为原子替换


# Filesystem durability is fatal to a task/output directory, not just one
# process-local stage instance.  W4a raises StageDurabilityError for W2
# begin/commit OSError; W4b records that fact in the owned task directory so
# an API retry, a restarted process or a direct pipeline invocation cannot
# silently reuse the same directory as if it were clean.  The marker holds
# only safe identifiers/remediation, never an exception message, binding or
# secret.  Writing the marker is best-effort; the original fatal error is
# always re-raised even if the filesystem cannot record it.
TASK_DIRECTORY_DURABILITY_FAILURE_FILENAME = "task_directory_durability_failed.json"
_TASK_DIRECTORY_DURABILITY_NAMESPACE = "f3-04.task-directory-durability-failure.v1"


def _durability_failure_marker_path(output_dir: Path | str) -> Path:
    return Path(output_dir) / TASK_DIRECTORY_DURABILITY_FAILURE_FILENAME


def _raise_if_task_directory_durability_failed(output_dir: Path | str) -> None:
    """Fail closed on a directory previously poisoned by StageDurabilityError."""
    from app.v4.orchestration.step4 import StageDurabilityError

    marker = _durability_failure_marker_path(output_dir)
    try:
        raw = marker.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    except OSError as exc:
        raise StageDurabilityError(
            "durability_marker_read", error_type=type(exc).__name__
        ) from None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    error = StageDurabilityError(
        data.get("operation") if isinstance(data.get("operation"), str) else "directory_previously_failed",
        case_id=data.get("case_id") if isinstance(data.get("case_id"), str) else None,
        attempt_id=data.get("attempt_id") if isinstance(data.get("attempt_id"), str) else None,
        error_type=data.get("error_type") if isinstance(data.get("error_type"), str) else "OSError",
    )
    error.from_persisted_task_failure = True
    raise error


def _record_task_directory_durability_failure(output_dir: Path | str, exc: BaseException) -> None:
    """Persist safe failure evidence after StageDurabilityError; never mask it."""
    from app.v4.orchestration.step4 import StageDurabilityError

    marker = _durability_failure_marker_path(output_dir)
    tmp = None
    try:
        if marker.exists():
            return
        payload = {
            "schema_version": 1,
            "namespace": _TASK_DIRECTORY_DURABILITY_NAMESPACE,
            "failed": True,
            "operation": getattr(exc, "operation", "artifact_write"),
            "error_type": getattr(exc, "error_type", "OSError"),
            "case_id": getattr(exc, "case_id", None),
            "attempt_id": getattr(exc, "attempt_id", None),
            "remediation": getattr(exc, "remediation", StageDurabilityError.REMEDIATION),
            "recorded_at_unix": time.time(),
        }
        text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
        tmp = marker.with_name(marker.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
        with open(tmp, "x", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, marker)
    except Exception as marker_exc:  # noqa: BLE001 - diagnostic persistence must not mask the fatal error
        print(
            f"[durability] could not record task-directory failure marker ({type(marker_exc).__name__}); "
            "original failure is preserved; use a fresh task/output directory or manual remediation",
            file=sys.stderr,
        )
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


# ============================================================================
# F3-04: 裁判选择冻结标记（任务清单 params.judge_selection / CLI 输出目录文件）
# ============================================================================
# 新任务启动时只解析一次模型选择并冻结 TaskModelSnapshot；这里持久化的是
# 「选择了哪些已启用的裁判实例 + 冻结快照修订号 + 是否 mock」，不含凭证、
# endpoint 或任何 ClientBinding 内容。续跑/重放必须按该标记严格重建同一快照，
# 不允许回落到环境默认值或改用其它模型。

JUDGE_SELECTION_KEY = "judge_selection"
JUDGE_SELECTION_FILENAME = "judge_selection.json"
JUDGE_SELECTION_SCHEMA_VERSION = 1
JUDGE_SELECTION_MODES = ("default", "explicit")
_JUDGE_SELECTION_FIELDS = frozenset({
    "schema_version", "mode", "candidates", "snapshot_revision", "mock",
})
_JUDGE_SELECTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_JUDGE_SELECTION_REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_JUDGE_SELECTION_MAX_CANDIDATES = 64


class JudgeSelectionError(ValueError):
    """冻结的裁判选择标记缺失字段、类型错误、版本不支持或候选不合法。"""


class JudgeSelectionUnrecoverable(RuntimeError):
    """标记存在且格式合法，但本机现状无法重建出完全相同的冻结快照。"""


def normalize_judge_selection(raw: object) -> dict:
    """严格校验版本化的裁判选择标记，返回一份全新的纯 dict/list 副本。"""
    if not isinstance(raw, Mapping):
        raise JudgeSelectionError("judge_selection 标记必须是 JSON 对象")
    keys = set(raw.keys())
    if keys != _JUDGE_SELECTION_FIELDS:
        missing = sorted(_JUDGE_SELECTION_FIELDS - keys)
        extra = sorted(str(k) for k in (keys - _JUDGE_SELECTION_FIELDS))
        parts = []
        if missing:
            parts.append("缺少字段: " + ", ".join(missing))
        if extra:
            parts.append("未知字段: " + ", ".join(extra[:8]))
        raise JudgeSelectionError("judge_selection 标记字段不合法（" + "；".join(parts) + "）")
    version = raw.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int) or version != JUDGE_SELECTION_SCHEMA_VERSION:
        raise JudgeSelectionError(
            f"不支持的 judge_selection.schema_version（仅支持 {JUDGE_SELECTION_SCHEMA_VERSION}）"
        )
    mode = raw.get("mode")
    if not isinstance(mode, str) or mode not in JUDGE_SELECTION_MODES:
        raise JudgeSelectionError("judge_selection.mode 只能是 default 或 explicit")
    candidates = raw.get("candidates")
    if not isinstance(candidates, (list, tuple)):
        raise JudgeSelectionError("judge_selection.candidates 必须是模型实例 id 列表")
    if not candidates or len(candidates) > _JUDGE_SELECTION_MAX_CANDIDATES:
        raise JudgeSelectionError("judge_selection.candidates 必须是非空且数量有界的列表")
    clean: list[str] = []
    for index, item in enumerate(candidates):
        if not isinstance(item, str) or not item.strip() or not _JUDGE_SELECTION_ID_RE.match(item):
            raise JudgeSelectionError(
                f"judge_selection.candidates[{index}] 不是合法的模型实例 id"
            )
        if item in clean:
            raise JudgeSelectionError("judge_selection.candidates 不允许重复实例")
        clean.append(item)
    revision = raw.get("snapshot_revision")
    if not isinstance(revision, str) or not _JUDGE_SELECTION_REVISION_RE.match(revision):
        raise JudgeSelectionError(
            "judge_selection.snapshot_revision 必须是 sha256:<64位十六进制> 形式的快照修订号"
        )
    mock_flag = raw.get("mock")
    if not isinstance(mock_flag, bool):
        raise JudgeSelectionError("judge_selection.mock 必须是布尔值")
    return {
        "schema_version": JUDGE_SELECTION_SCHEMA_VERSION,
        "mode": mode,
        "candidates": clean,
        "snapshot_revision": revision,
        "mock": mock_flag,
    }


def build_judge_selection_marker(
    snapshot,
    *,
    requested_judges: list[str] | tuple[str, ...] | None = None,
    mock: bool = False,
) -> dict:
    """从冻结快照生成标记。

    - 请求为空/未给（None 或空列表）→ ``mode="default"``：冻结启动时默认解析出的
      全部候选（不是运行时再取默认集）。
    - 显式给出实例 id → ``mode="explicit"``：按请求顺序冻结（去重后不得重排），
      单个裁判永远保持 1 个候选，不扩成默认全员。
    """
    if snapshot is None:
        raise JudgeSelectionError("生成 judge_selection 标记需要冻结的 TaskModelSnapshot")
    if isinstance(requested_judges, str):
        raise JudgeSelectionError("requested_judges 必须是实例 id 列表，不能是字符串")
    requested: list[str] = []
    for item in (requested_judges or []):
        if not isinstance(item, str):
            raise JudgeSelectionError("requested_judges 只能包含字符串实例 id")
        if item not in requested:
            requested.append(item)
    candidates = list(getattr(snapshot, "judge_candidates", None) or ())
    mode = "explicit" if requested else "default"
    if mode == "explicit" and requested != candidates:
        raise JudgeSelectionError(
            "冻结快照的裁判候选与实际请求的选择不一致，拒绝生成可能错误的标记"
        )
    marker = {
        "schema_version": JUDGE_SELECTION_SCHEMA_VERSION,
        "mode": mode,
        "candidates": candidates,
        "snapshot_revision": getattr(snapshot, "revision", None),
        "mock": bool(mock),
    }
    return normalize_judge_selection(marker)


def rebuild_snapshot_from_judge_selection(
    marker: Mapping,
    *,
    registry,
    runtime_settings=None,
    mock: bool,
    degradation_config=None,
):
    """按已落盘标记严格重建冻结快照；任何偏差显式失败，不回落、不换模型。

    判定口径：快照修订号覆盖实际启用的适配器/模型/思考配置、角色链与竞速策略
    （以及候选集合及其顺序）。同一实例内轮换凭证/私有 endpoint 重绑定不改变
    对外模型身份，重建后使用当前绑定里的新凭证，这是唯一允许的差异。
    """
    frozen = normalize_judge_selection(marker)
    frozen_mock = frozen["mock"]
    if bool(mock) != frozen_mock:
        raise JudgeSelectionUnrecoverable(
            "模型冻结快照无法重建：任务创建时冻结 mock="
            f"{str(frozen_mock).lower()}，当前执行环境解析为 mock={str(bool(mock)).lower()}。"
            "修复建议：恢复任务创建时的 --use-mock-llm / USE_MOCK_LLM 设置后重试续跑，"
            "或新建任务；不会改用其他模型、环境默认值或静默降级。"
        )
    from app.model_registry import InvalidModelConfig, InvalidModelSelection
    from app.model_snapshot import build_run_snapshot

    try:
        snapshot = build_run_snapshot(
            registry,
            requested_judges=list(frozen["candidates"]),
            runtime_settings=runtime_settings,
            mock=frozen_mock,
            degradation_config=degradation_config,
        )
    except (InvalidModelConfig, InvalidModelSelection) as exc:
        raise JudgeSelectionUnrecoverable(
            "模型冻结快照无法重建：任务冻结的模型实例/角色配置在当前注册表或运行时设置中不可用"
            f"（{type(exc).__name__}: {exc}）。"
            "修复建议：恢复任务创建时冻结的模型实例（保持启用并配置；同一实例允许轮换凭证），"
            "以及当时冻结的注册表/运行时设置后重试续跑，或新建任务；"
            "不会改用其他模型、环境默认值或静默降级。"
        ) from exc
    if tuple(snapshot.judge_candidates) != tuple(frozen["candidates"]):
        raise JudgeSelectionUnrecoverable(
            "模型冻结快照无法重建：重建得到的裁判候选集合或顺序与任务冻结的 "
            f"{frozen['candidates']} 不一致。修复建议：恢复原注册表/运行时设置后重试续跑，"
            "或新建任务；不会改用其他模型、环境默认值或静默降级。"
        )
    if snapshot.revision != frozen["snapshot_revision"]:
        raise JudgeSelectionUnrecoverable(
            "模型冻结快照无法重建：任务创建时冻结的配置（"
            f"{frozen['snapshot_revision'][:23]}…）与本机注册表/运行时设置当前重建结果"
            f"（{snapshot.revision[:23]}…）不一致。"
            "修复建议：恢复任务创建时的模型/适配器、思考配置、角色链与竞速策略设置"
            "（同一实例仅允许轮换凭证或重绑定私有 endpoint）后重试续跑，或新建任务；"
            "不会改用其他模型、环境默认值或静默降级。"
        )
    return snapshot


def read_judge_selection_file(path: Path) -> dict | None:
    """读取 CLI 输出目录中的冻结标记；不存在返回 None，损坏则显式报错。"""
    path = Path(path)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise JudgeSelectionError(
            f"无法读取冻结的裁判选择文件 {path.name}（{type(exc).__name__}）；"
            "请恢复该文件或换用新的输出目录，不会回落到默认模型。"
        ) from exc
    return normalize_judge_selection(raw)


def write_judge_selection_file(path: Path, marker: Mapping) -> dict:
    """把校验后的标记原子写入输出目录。"""
    frozen = normalize_judge_selection(marker)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_text_atomic(
        path,
        json.dumps(frozen, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return frozen


_JSON_CHUNK_ROWS = 2000  # 每块约 1.4MB，12 万条 → 62 块


def _write_json_streaming(path: Path, model, big_field: str = "requirements") -> None:
    """分块写出「标量头部 + 一个超大列表」的模型，峰值内存与条目数无关。

    ``_write_text_atomic(path, model.model_dump_json(indent=2, ensure_ascii=False))``
    等价但更省内存：12 万条时 ``model_dump_json`` 先在堆上造 171MB 的 str
    （含中文时 CPython 按 UCS-2 存，2 字节/字符），``write_text`` 再编出 88MB 的
    bytes —— 实测 Step 1 的 630MB 峰值里有 ~254MB 来自这一步（BUG-20260923-008）。
    分块后每块只驻留约 1.4MB，峰值不再随 EoICD 条数线性放大。

    原子性同 ``_write_text_atomic``（先写 ``.tmp`` 再改名），续跑复用同样安全。
    输出与 ``indent=2`` **逐字节一致**（已用 7 组用例验证：空列表 / 单条 / 整块边界 /
    跨块余数 / 多块小尺寸 / 无其它字段 / 中文与嵌套结构），因此对下游
    ``json.loads`` 与 ``model_validate_json`` 完全透明。``big_field`` 在文件中排在最后。
    """
    head = model.model_dump(mode="json", exclude={big_field})
    items = getattr(model, big_field)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:  # TextIOWrapper 增量编码，不整份编 bytes
        head_text = json.dumps(head, indent=2, ensure_ascii=False)
        # {"a": 1\n} → 去掉尾部的 "\n}" 换成逗号，把大列表接在后面
        fh.write("{" if head_text == "{}" else head_text[:-2] + ",")
        if not items:
            fh.write(f'\n  "{big_field}": []\n')
            fh.write("}")
        else:
            fh.write(f'\n  "{big_field}": [\n')
            for start in range(0, len(items), _JSON_CHUNK_ROWS):
                chunk = [
                    r.model_dump(mode="json")
                    for r in items[start:start + _JSON_CHUNK_ROWS]
                ]
                # 缩进 +2：json.dumps 给整个列表加的 "[" / "]" 与首尾换行去掉后，
                # 元素在块内是 2 空格，落到文件里应是 4 空格（与 indent=2 对齐）
                body = json.dumps(chunk, indent=2, ensure_ascii=False)[1:-1].strip("\n")
                fh.write(",\n" if start else "")
                fh.write(textwrap.indent(body, "  "))
            fh.write("\n  ]\n}")
    tmp.replace(path)


def _parse_eoicd(
    publisher_path: Path | None,
    subscriber_path: Path | None,
    output_path: Path,
) -> EoICDOutput:
    """Parse Publisher and/or Subscriber Excel files into merged JSON output."""
    if not publisher_path and not subscriber_path:
        raise ValueError("at least one of publisher or subscriber is required")

    paths_desc = []
    if publisher_path:
        paths_desc.append(f"Publisher={publisher_path.name}")
    if subscriber_path:
        paths_desc.append(f"Subscriber={subscriber_path.name}")
    print(f"Parsing EoICD ({', '.join(paths_desc)})")

    # WPS 等第三方 Office 保存的包可能用反斜杠作条目名分隔符，Linux 上读不出部件
    # （见 parsers/zip_entry_normalize）。
    zip_fixed = False
    if publisher_path:
        publisher_path, fixed = ensure_standard_zip(publisher_path)
        zip_fixed = zip_fixed or fixed
    if subscriber_path:
        subscriber_path, fixed = ensure_standard_zip(subscriber_path)
        zip_fixed = zip_fixed or fixed
    if zip_fixed:
        print("  [fix] Non-standard package entry names normalized")

    parser = EoICDExcelParser(
        publisher_path=publisher_path,
        subscriber_path=subscriber_path,
    )
    result: EoICDOutput = parser.parse()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    # 分块写：12 万条时整份序列化会额外占 ~254MB 堆（BUG-20260923-008）
    _write_json_streaming(output_path, result)
    # 反向分侧快照旁车：side_pairs 是内存字段，续跑只读主 JSON 会静默丢失
    # （P2.4 已把 RP 原值覆盖成 DP 值，无法事后反推）。
    write_side_pairs(output_path, result.side_pairs)

    print(f"  Output: {output_path}")
    print(f"  Generated (before any dedup): {result.total_generated}")
    print(f"  After per-sheet dedup: {result.total_raw}")
    print(f"  After global dedup: {result.total_after_dedup}")
    print(f"  Duplicates removed: {result.duplicates_removed}")
    return result


def _parse_hlr(
    input_path: Path,
    output_path: Path,
    profile: ControllerProfile | None = None,
) -> HLROutput:
    """Parse the HLR input file.

    The parser is selected by extension via ``create_hlr_parser``:

      - ``.docx`` -> ``HLRWordParser`` (AMS/FGMC/HSCU; profile-driven field map).
      - ``.xlsx`` -> ``HLRExcelParser`` (RPDU; fixed column mapping A/B/C from row 3).

    When ``profile`` is ``None`` the registry's AMS default is used (so that
    pre-#63 callers get byte-identical output).
    """
    print(f"Parsing SWHLR: {input_path}")
    resolved = _resolve_profile(profile)
    # WPS 等第三方 Office 保存的包可能用反斜杠作条目名分隔符，Linux 上读不出部件
    # （见 parsers/zip_entry_normalize）。非规范包改用规范化副本解析；hook 也用它。
    input_path, zip_fixed = ensure_standard_zip(input_path)
    if zip_fixed:
        print(f"  [fix] Non-standard package entry names normalized: {input_path}")
    parser = create_hlr_parser(input_path, profile=resolved)
    result: HLROutput = parser.parse()

    # Profile-specific HLR content rewrite (e.g. HSCU LBL_X → L<octal>_X
    # alias annotations). No-op for profiles that don't declare
    # hlr_preprocess.enabled. Mutates ``result.requirements[i].content``
    # in-place so the persisted JSON reflects the rewritten text.
    #
    # HSCU's hook needs to re-open the source Word to auto-parse the LBL
    # catalog table; ``HLRWordParser`` only stored the basename in
    # ``result.source_file``, which fails ``Path(...).exists()`` in the
    # backend cwd. Temporarily expose the full input path for the hook
    # call, then restore the basename so the persisted JSON keeps the
    # same display value (avoids changing AMS/FGMC behaviour).
    _saved_source_file = result.source_file
    result.source_file = str(input_path)
    rewritten = apply_hlr_preprocess_hook(resolved, result)
    result.source_file = _saved_source_file

    output_path.parent.mkdir(parents=True, exist_ok=True)
    # 解析登记（parse_warnings）与术语表（terms）仅在非空时写入 JSON：没有
    # 对应维度的文档，产物与改动前逐字节一致。
    text = reference_store.serialize_hlr_output(result)
    _write_text_atomic(output_path, text)

    print(f"  Output: {output_path}")
    print(f"  Requirements: {result.total_count}")
    print(f"  Glossary entries: {len(result.glossary)}")
    if result.terms:
        print(f"  Terminology entries: {len(result.terms)}")
    if result.parse_warnings:
        kinds: dict[str, int] = {}
        for w in result.parse_warnings:
            kind = str(w.get("kind", "unknown"))
            kinds[kind] = kinds.get(kind, 0) + 1
        summary = ", ".join(f"{k}={v}" for k, v in kinds.items())
        print(f"  HLR 解析登记：{len(result.parse_warnings)} 项（{summary}）")
    if rewritten:
        print(f"  SWHLR preprocess: {rewritten} requirement(s) rewritten by profile hook")
    return result


def _count_match_types(results: list) -> dict[str, int]:
    """Count results by match_type for logging."""
    counts: dict[str, int] = {}
    for r in results:
        counts[r.match_type] = counts.get(r.match_type, 0) + 1
    return counts


def match_reverse_per_hlr(
    hlr_requirements: list,
    hlr_labels: dict,
    per_hlr_eoicd: dict[str, list],
    profile: ControllerProfile | None = None,
) -> ReverseMatchOutput:
    """Run reverse matching per-HLR with a per-HLR EoICD subset.

    Each HLR is matched against its own EoICD subset, not a global union.
    This is the correct semantics for traceability-based prefiltering:
    HLR_A should not see HLR_B's traced blocks (Issue #74).

    ``profile`` is forwarded to each per-HLR ``match_reverse`` call so RPDU's
    four matcher enhancements (Chinese-suffix stripping, direction-soft
    matching, signal-number bonus, top_k=50) still apply.
    """
    from app.v4.matching.reverse_matcher import match_reverse as _match_reverse

    all_results: list = []
    for hlr in hlr_requirements:
        unit_key = req_internal_key(hlr)
        eoicd_subset = per_hlr_eoicd.get(unit_key, [])
        single_hlr_labels = (
            {unit_key: hlr_labels[unit_key]}
            if unit_key in hlr_labels
            else {}
        )
        out = _match_reverse(
            [hlr],
            single_hlr_labels,
            eoicd_subset,
            profile=profile,
        )
        all_results.extend(out.results)

    total_hlr = len(hlr_requirements)
    total_eoicd = sum(len(v) for v in per_hlr_eoicd.values())
    stats = _count_match_types(all_results)
    return ReverseMatchOutput(
        total_hlr=total_hlr,
        total_eoicd_profiles=total_eoicd,
        stats=stats,
        results=all_results,
        eoicd_unmatched_profile_keys=[],
    )


def _merge_reverse_match_outputs(
    result_a: ReverseMatchOutput,
    result_b: ReverseMatchOutput,
    trace_stats: dict,
) -> ReverseMatchOutput:
    """Merge traceability-filtered group (A) and fallback group (B) results."""
    merged_results = result_a.results + result_b.results

    all_block_keys_a = set(result_a.eoicd_unmatched_profile_keys or [])
    all_block_keys_b = set(result_b.eoicd_unmatched_profile_keys or [])
    unmatched_keys = sorted(all_block_keys_a | all_block_keys_b)

    total_blocks = len(all_block_keys_a | all_block_keys_b | {
        bk for r in merged_results for bk in r.matched_profile_keys
    })

    stats = {
        "hlr_total": len(merged_results),
        "hlr_已匹配": sum(1 for r in merged_results if r.match_type == "已匹配"),
        "hlr_待确定": sum(1 for r in merged_results if r.match_type == "待确定"),
        "hlr_无匹配": sum(1 for r in merged_results if r.match_type == "无匹配"),
        "hlr_内部接口": sum(
            1 for r in merged_results
            if is_internal_match_evidence(r.match_evidence)
        ),
        "eoicd_blocks_total": total_blocks if total_blocks > 0 else result_b.stats.get("eoicd_blocks_total", 0),
        "eoicd_blocks_matched": sum(1 for r in merged_results if r.matched_profile_keys),
        "eoicd_blocks_unmatched": len(unmatched_keys),
    }
    for tk, tv in trace_stats.items():
        if isinstance(tv, int):
            stats[f"trace_{tk}"] = tv

    return ReverseMatchOutput(
        total_hlr=len(merged_results),
        total_eoicd_profiles=total_blocks if total_blocks > 0 else result_b.total_eoicd_profiles,
        stats=stats,
        results=merged_results,
        eoicd_unmatched_profile_keys=unmatched_keys,
    )


def _match_reverse_with_trace(
    hlr_requirements: list,
    hlr_labels: dict,
    eoicd_requirements: list,
    trace_dir: Path,
    trace_cfg: TraceabilityConfig,
    profile: ControllerProfile | None = None,
) -> ReverseMatchOutput:
    """Run reverse matching with traceability-based pre-filtering.

    Splits HLRs into:
      - Group A (has trace data): match against filtered EoICD subset
      - Group B (no trace data): fallback to full EoICD matching

    ``trace_cfg`` is required (Task 7 made the second arg to
    ``build_trace_index`` non-optional). Callers resolve it from a profile
    (via ``_resolve_profile``) so AMS defaults keep working.

    ``profile`` (Issue #74) is forwarded to ``build_trace_index`` so the
    ``header_adaptive`` trace strategy activates for RPDU, and to each
    ``match_reverse`` call so RPDU's enhancements (Chinese-suffix stripping,
    direction-soft matching, signal-number bonus, top-k=50) are applied.
    ``profile=None`` keeps the AMS default behaviour (byte-identical to
    pre-#63 / pre-#74 code).
    """
    trace_index = build_trace_index(trace_dir, trace_cfg, profile=profile)
    print(f"  Traced SWHLRs: {trace_index.total_hlrs_traced}")
    print(f"  ERDs: {trace_index.total_erds}")
    print(f"  EoICD FullNames: {trace_index.total_icd_fullnames}")
    print(f"  Mapped to blocks: {trace_index.icd_mapped_to_blocks}")
    print(f"  Unmapped: {len(trace_index.icd_unmapped)}")

    group_a_hlrs: list = []
    group_b_hlrs: list = []
    all_traced_block_keys: set[str] = set()
    # Issue #74 (RPDU): per-HLR traced block sets so each HLR only sees its
    # own traced blocks, not the global union of all HLRs' blocks.
    hlr_traced_blocks: dict[str, set[str]] = {}

    for hlr in hlr_requirements:
        # Traceability lookup remains by the original HLR display id; grouping
        # and result maps use the unique unit key so duplicate ids never merge.
        traced_blocks = trace_index.hlr_to_blocks.get(hlr.requirement_id)
        if traced_blocks:
            group_a_hlrs.append(hlr)
            all_traced_block_keys.update(traced_blocks)
            hlr_traced_blocks[req_internal_key(hlr)] = traced_blocks
        else:
            group_b_hlrs.append(hlr)

    print(f"  Group A (traceable): {len(group_a_hlrs)} SWHLRs")
    print(f"  Group B (fallback):  {len(group_b_hlrs)} SWHLRs")
    print(f"  Union traced block_keys: {len(all_traced_block_keys)}")

    group_a_ids = {req_internal_key(h) for h in group_a_hlrs}
    group_b_ids = {req_internal_key(h) for h in group_b_hlrs}

    # Issue #74 (RPDU): opt-in per-HLR prefilter pool. AMS/FGMC/HSCU keep
    # legacy union-pool semantics (``profile.prefilter_per_hlr`` defaults
    # to False).
    use_per_hlr = bool(profile and getattr(profile, "prefilter_per_hlr", False))

    # Group A: filtered EoICD
    if group_a_hlrs:
        if use_per_hlr:
            # Per-HLR filtered EoICD: each HLR sees only its own traced
            # blocks. Prevents unrelated blocks (from other HLRs sharing
            # the same EoICD) from polluting top_k=50 with status/noise.
            per_hlr_filtered: dict[str, list] = {}
            for hlr_id, traced_bks in hlr_traced_blocks.items():
                per_hlr_filtered[hlr_id] = [
                    req for req in eoicd_requirements
                    if (bk := name_to_block_key(req.signal_name)) in traced_bks
                ]
            total_filtered = sum(len(v) for v in per_hlr_filtered.values())
            print(
                f"  Per-SWHLR filtered EoICD total: {total_filtered} / "
                f"{len(eoicd_requirements)} entries"
            )
            result_a = match_reverse_per_hlr(
                group_a_hlrs,
                {k: v for k, v in hlr_labels.items() if k in group_a_ids},
                per_hlr_filtered,
                profile=profile,
            )
        else:
            # Legacy union-pool (AMS/FGMC/HSCU): all Group A HLRs share one
            # filtered EoICD subset built from the union of traced blocks.
            filtered_eoicd = []
            for req in eoicd_requirements:
                bk = name_to_block_key(req.signal_name)
                if bk in all_traced_block_keys:
                    filtered_eoicd.append(req)
            print(
                f"  Filtered EoICD: {len(filtered_eoicd)} / "
                f"{len(eoicd_requirements)} entries"
            )
            result_a = match_reverse(
                group_a_hlrs,
                {k: v for k, v in hlr_labels.items() if k in group_a_ids},
                filtered_eoicd,
                profile=profile,
            )
        print(f"  Group A stats: {result_a.stats}")

        # Per-HLR fallback: if prefilter matching produced "无匹配" for
        # any HLR, retry against the full EoICD set.  The traceability
        # table may be incomplete or its block_keys may be incompatible
        # with the HLR's matching path (e.g. label mismatch).
        # 内部接口条目（内部通道 / 内部总线）是有意判无匹配，不应触发
        # 全量 EoICD 重试。
        fallback_ids = {
            (r.internal_key or r.hlr_id)
            for r in result_a.results
            if r.match_type == "无匹配"
            and not is_internal_match_evidence(r.match_evidence)
        }
        if fallback_ids:
            fallback_hlrs = [
                h for h in group_a_hlrs if req_internal_key(h) in fallback_ids
            ]
            print(f"  Prefilter fallback: {len(fallback_hlrs)} SWHLR(s) retrying on full EoICD")
            result_fb = match_reverse(
                fallback_hlrs,
                {k: v for k, v in hlr_labels.items() if k in fallback_ids},
                eoicd_requirements,
                profile=profile,
            )
            # Replace the failed results with fallback results (keyed by unit
            # key, never by display hlr_id, so duplicate ids are not collapsed).
            fb_map = {
                (r.internal_key or r.hlr_id): r for r in result_fb.results
            }
            result_a.results = [
                fb_map.get((r.internal_key or r.hlr_id), r)
                for r in result_a.results
            ]
            print(f"  After fallback — Group A stats: {_count_match_types(result_a.results)}")
    else:
        result_a = ReverseMatchOutput(
            total_hlr=0, total_eoicd_profiles=0,
            stats={}, results=[], eoicd_unmatched_profile_keys=[],
        )

    # Group B: full EoICD (fallback)
    if group_b_hlrs:
        result_b = match_reverse(
            group_b_hlrs,
            {k: v for k, v in hlr_labels.items() if k in group_b_ids},
            eoicd_requirements,
            profile=profile,
        )
        print(f"  Group B stats: {result_b.stats}")
    else:
        result_b = ReverseMatchOutput(
            total_hlr=0, total_eoicd_profiles=0,
            stats={}, results=[], eoicd_unmatched_profile_keys=[],
        )

    trace_stats = {
        "hlrs_with_trace": len(group_a_hlrs),
        "hlrs_without_trace": len(group_b_hlrs),
        "traced_icd_fullnames_total": trace_index.total_icd_fullnames,
        "traced_icd_fullnames_mapped": trace_index.icd_mapped_to_blocks,
        "traced_icd_fullnames_unmapped": len(trace_index.icd_unmapped),
        "avg_blocks_per_hlr_after_trace": (
            len(all_traced_block_keys) // max(len(group_a_hlrs), 1)
        ),
    }

    return _merge_reverse_match_outputs(result_a, result_b, trace_stats)


# ── Degradation helpers ────────────────────────────────────


def _judge_case_with_timeout(
    case,
    providers: list[str],
    system_prompt: str,
    ceiling: float,
    extra_wait: float,
    executor: ThreadPoolExecutor,
    *,
    drain_budget: float = 300.0,
    total_budget: float = 900.0,
) -> tuple[dict[str, dict], bool, list[tuple[str, Future]], CaseBudget]:
    """Run all providers in parallel with fixed extra-wait timeout (thread version).

    Waits for providers one-by-one (FIRST_COMPLETED). Once 2 valid (non-error)
    completions are collected, sets a fixed deadline for the remaining:

        deadline = start + t2 + extra_wait

    Before 2 valid samples, uses *ceiling* as the fallback timeout.
    Fast errors (connection refused, etc.) are excluded from valid_times
    so they do not pollute the formula.

    Timed-out tasks are NOT cancelled: they keep running in the shared drain
    executor, and the caller joins them after Step 4 via _drain_and_rereview()
    so late-but-valid outputs are not wasted. The returned ``CaseBudget``
    carries both deadlines: ``wait_deadline`` ends the case, ``hard_deadline``
    stops a drained worker so it cannot outlive the drain window.
    """
    submit_at = time.monotonic()
    budget = CaseBudget(
        start=submit_at,
        wait_deadline=submit_at + ceiling,
        hard_deadline=submit_at + min(ceiling + drain_budget, total_budget),
    )
    judge = partial(_judge_with_provider_sync, budget=budget)
    futures = {
        _submit_with_gate(executor, judge, case, p, system_prompt): p
        for p in providers
    }
    # start 计时放在 submit 之后，避免信号量阻塞时间吃掉超时预算。
    # budget 同步 rebase：gate 排队时间不计入 case 的等待/硬截止预算。
    start = time.monotonic()
    budget.rebase(start, ceiling, drain_budget, total_budget)

    pending = set(futures.keys())
    results: dict[str, dict] = {}
    valid_times: list[float] = []   # elapsed times of non-error completions
    had_timeout = False

    while pending:
        if len(valid_times) >= 2:
            wait_deadline = start + valid_times[-1] + extra_wait
            budget.update(
                wait_deadline,
                start + min(
                    (wait_deadline - start) + drain_budget,
                    total_budget,
                ),
            )
        else:
            wait_deadline = budget.wait_deadline

        remaining = wait_deadline - time.monotonic()

        if remaining <= 0:
            for f in pending:
                results[futures[f]] = make_error_judgment(
                    futures[f], "adaptive timeout", "TIMEOUT"
                )
            had_timeout = True
            break

        done, pending = concurrent.futures.wait(
            pending, timeout=remaining, return_when=concurrent.futures.FIRST_COMPLETED,
        )

        for f in done:
            elapsed = time.monotonic() - start
            p = futures[f]
            try:
                result = f.result()
            except Exception as exc:
                results[p] = make_error_judgment(
                    p, str(exc), classify_exception(exc) if exc else "UNKNOWN"
                )
            else:
                results[p] = result
                if result.get("coverage_status") != "error":
                    valid_times.append(elapsed)

    # Timed-out futures are handed back for draining; results already hold
    # their TIMEOUT placeholders.
    timed_out = [(futures[f], f) for f in pending]
    return results, had_timeout, timed_out, budget


class _StepClock:
    """步骤耗时计时器：``mark(label)`` 报告 ``label`` 这一步用了多久。

    每行命名并计时的是**刚结束**的那一步（第 1 次 mark 即第 1 步自己的耗时，不特殊），
    mark 插在该步收尾处、与该步自己的 ``job.update(...)`` 相邻，因此它相对**下一步
    横幅**的落点随插桩点而变：16 处中 2 处在其之前、12 处在其之后、末步 2 处落在输出末尾。

    目的是让「慢在哪一步」在日志面板里直接可见——MOCK 模式耗时 65s 而真实模式
    Step 4 要 11 分钟，此前日志里只有步骤横幅、没有耗时，无法判断。

    用「插入一行 mark」而不是 ``with`` 包裹，是为了避免在 1300 行的既有函数里
    做大规模重排缩进。
    """

    def __init__(self) -> None:
        self._t = time.monotonic()

    def mark(self, label: str) -> None:
        print(f'  [timing] {label}: {time.monotonic() - self._t:.1f}s', flush=True)
        self._t = time.monotonic()


def _is_failure(judgment: dict) -> bool:
    """Check if a judgment dict represents a failure (error or very low confidence)."""
    return judgment.get("coverage_status") == "error"


def _judge_with_degradation(
    cases: list,
    providers: list[str],
    ctx: DegradationContext,
    profile=None,
    cache=None,
    tracker=None,
    dynamic: DynamicConcurrency | None = None,
) -> MultiJudgeOutput:
    """Judge cases with provider health tracking, timeout, and circuit breaking.

    Handles:
    - Skipping providers marked unhealthy
    - Case-level timeout via concurrent.futures.wait
    - Recording per-provider failures for circuit breaker
    - Handing timed-out judgments to ctx.drain for background finishing
    - Reusing already-finished judgments from ``cache`` (同一 job 目录内)

    ``cache`` 命中与否不改变语义：未命中的 provider 走原有调用与降级路径，
    命中的直接落位且不占 executor / gate 名额。case_judgments 一律**按
    providers 顺序**组装 —— 它决定下游 prompt 里「裁判 N」的编号，必须跨
    进程可复现（原先取自 wait() 返回的 set 迭代序，恢复运行时会整体错位）。
    """
    from app.v4.comparison.semantic_judge import (
        REVERSE_JUDGE_PARAMS,
        _build_reverse_user_prompt,
    )
    from app.v4.llm_cache import KIND_REVERSE_JUDGE, compute_key, resolve_model
    from app.v4.models import MultiJudgeOutput, MultiJudgeResult

    system_prompt = _build_judge_system_prompt(profile)
    total = len(cases)
    executor = _get_drain_executor()
    models = {p: resolve_model(p) for p in providers} if cache is not None else {}
    # case 维度并行：峰值 = 当前额度 ×（每 case 的 provider 数），provider 级
    # 仍共用 executor + inflight 信号量这一份背压预算。ADR-012：Celery 模式下
    # 额度由全局公平分配动态给出；inline / CLI 仍用 ctx 中的固定配置。
    if dynamic is not None:
        workers = max(1, int(dynamic.max_workers))
        serial_delay = 0.0
    else:
        workers = max(1, int(ctx.config.case_concurrency))
        serial_delay = 0.3 if workers <= 1 else 0.0
    completed = 0

    def _judge_one(item: tuple[int, object]) -> tuple[MultiJudgeResult, int]:
        _idx, case = item
        hit: dict[str, dict] = {}
        keys: dict[str, str] = {}
        if cache is not None:
            user_prompt = _build_reverse_user_prompt(case)
            for p in providers:
                keys[p] = compute_key(
                    kind=KIND_REVERSE_JUDGE,
                    provider=p,
                    model=models[p],
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    params=REVERSE_JUDGE_PARAMS,
                )
                payload = cache.get(keys[p])
                if payload is not None:
                    hit[p] = payload
        miss = [p for p in providers if p not in hit]

        # filter_healthy([]) 会抛 AllProvidersUnhealthyError，全部命中时短路；
        # 非空时仍传全量 providers，保持与现状一致的抛错语义。
        healthy_all = ctx.filter_healthy(providers) if miss else []
        healthy_miss = [p for p in miss if p in healthy_all]

        # 恢复运行计数：命中即复用；rerun 只计实际重新发起调用的判定
        # （被熔断 SKIPPED 的 provider 不算「重新分析」）
        if tracker is not None:
            tracker.add(reused=len(hit), rerun=len(healthy_miss))

        # Pre-fill skipped providers
        skipped = {
            p: make_error_judgment(p, "provider unhealthy", "SKIPPED")
            for p in miss if p not in healthy_all
        }

        # Parallel judge with adaptive timeout
        gathered, had_timeout, timed_out, _budget = _judge_case_with_timeout(
            case, healthy_miss, system_prompt,
            ceiling=ctx.config.case_total_timeout,
            extra_wait=ctx.config.extra_wait,
            executor=executor,
            drain_budget=ctx.config.drain_budget,
            total_budget=ctx.config.total_budget,
        )
        if had_timeout:
            ctx.record_case_timeout()
            for p, f in timed_out:
                if not ctx.add_drain(case.case_id, p, f):
                    cancelled = f.cancel()
                    print(
                        f"  [degradation] drain limit ({ctx.config.drain_max_tasks}) reached, "
                        f"discarding {case.case_id} {p}"
                        f"{' (cancelled)' if cancelled else ' (already running)'}",
                        file=sys.stderr,
                    )

        # Update health per provider from actual results
        for provider, judgment in gathered.items():
            if _is_failure(judgment):
                ctx.record_failure(
                    provider, judgment.get("error_type") or "UNKNOWN"
                )
            else:
                ctx.record_success(provider)

        # 只固化成功判定：TIMEOUT 占位、SKIPPED、异常都不是判定结果
        if cache is not None:
            for provider, judgment in gathered.items():
                if judgment.get("coverage_status") != "error":
                    cache.put(
                        keys[provider],
                        kind=KIND_REVERSE_JUDGE,
                        provider=provider,
                        model=models[provider],
                        case_id=case.case_id,
                        payload=judgment,
                        params=REVERSE_JUDGE_PARAMS,
                    )

        case_judgments = {
            p: hit[p] if p in hit else (skipped[p] if p in skipped else gathered[p])
            for p in providers
        }
        mjr = MultiJudgeResult(
            case_id=case.case_id,
            judgments=case_judgments,
        )
        return mjr, len(hit)

    def _on_judged(pos: int, _item: tuple[int, object], outcome: tuple[MultiJudgeResult, int]) -> None:
        # 进度按「已完成 case 数」上报；回调在主线程执行，串行/并行语义一致。
        nonlocal completed
        mjr, hit_count = outcome
        completed += 1
        report_progress(case_index=completed, case_total=total)
        statuses = {p: j.get("coverage_status", "?") for p, j in mjr.judgments.items()}
        print(
            f"  [multi] {mjr.case_id} ({pos + 1}/{total}) {statuses}",
            file=sys.stderr,
        )
        # 仅命中时打缓存行（miss 不打印）：首跑全未命中时不再出现 hit=0/3 噪声
        if cache is not None and hit_count:
            print(
                f"  [cache] {mjr.case_id} hit={hit_count}/{len(providers)}",
                file=sys.stderr,
            )

    outcomes = run_parallel_ordered(
        list(enumerate(cases)),
        _judge_one,
        max_workers=workers,
        thread_name_prefix="multi-judge-case",
        serial_delay=serial_delay,
        on_result=_on_judged,
        limit_provider=dynamic.limit_provider if dynamic else None,
        acquire_lease=dynamic.acquire_lease if dynamic else None,
        release_lease=dynamic.release_lease if dynamic else None,
    )
    results = [mjr for mjr, _ in outcomes]

    return MultiJudgeOutput(
        total_cases=total,
        providers=providers,
        results=results,
    )


def _drain_and_rereview(
    multi_out: MultiJudgeOutput,
    ctx: DegradationContext,
    budget: float,
) -> tuple[MultiJudgeOutput, set[str]]:
    """Join timed-out judgments (Step 4.5) and apply late results.

    Waits up to *budget* seconds for every future in ctx.drain. Late results
    replace the TIMEOUT placeholder in the case's judgments so Step 5
    consensus sees final judgments. Late valid results reset the provider's
    failure counter; late errors keep the counter as-is (the TIMEOUT
    placeholder already counted one failure).

    The draining worker's own ``CaseBudget.hard_deadline`` is what actually
    stops it; the caller passes the same ``drain_budget`` here and into
    _judge_case_with_timeout, so the join window and the worker's remaining
    lifetime expire together.
    """
    drain = ctx.drain_snapshot()
    if not drain:
        return multi_out, set()

    futures = [f for _, _, f in drain]
    done, _ = concurrent.futures.wait(futures, timeout=budget)

    case_map = {r.case_id: r for r in multi_out.results}
    updated: set[str] = set()

    for case_id, provider, future in drain:
        if future not in done:
            continue
        mjr = case_map.get(case_id)
        if mjr is None:
            continue
        old = mjr.judgments.get(provider, {})
        if old.get("coverage_status") != "error":
            # 不是 TIMEOUT 占位（已有真实结果），不覆盖
            continue
        try:
            result = future.result()
        except Exception as exc:
            result = make_error_judgment(
                provider, str(exc), classify_exception(exc) if exc else "UNKNOWN"
            )
        mjr.judgments[provider] = result
        if result.get("coverage_status") != "error":
            updated.add(case_id)
            ctx.record_success(provider)
            ctx.record_drained_late()
            print(
                f"  [degradation] drain: {case_id} {provider} late result "
                f"applied ({result.get('coverage_status', '?')})",
                file=sys.stderr,
            )
        else:
            print(
                f"  [degradation] drain: {case_id} {provider} late result "
                f"is also error ({result.get('analysis', '')[:60]})",
                file=sys.stderr,
            )

    ctx.clear_drain()
    return multi_out, updated


def _backfill_judge_cache(
    multi_out: MultiJudgeOutput,
    cases: list,
    providers: list[str],
    profile,
    cache,
    case_ids: set[str],
) -> int:
    """把 Step 4.5 drain 回填的晚期判定补写进缓存（幂等，已存在的 key 跳过）。

    首跑写盘时这些 case 上还是 TIMEOUT 占位，判定是 drain 之后才拿到的；
    不补写的话恢复运行会重新排队等待这些慢 provider，等于白跑一次。
    """
    from app.v4.comparison.semantic_judge import (
        REVERSE_JUDGE_PARAMS,
        _build_reverse_user_prompt,
    )
    from app.v4.llm_cache import KIND_REVERSE_JUDGE, compute_key, resolve_model

    system_prompt = _build_judge_system_prompt(profile)
    models = {p: resolve_model(p) for p in providers}
    case_map = {c.case_id: c for c in cases}
    added = 0

    for mr in multi_out.results:
        if mr.case_id not in case_ids:
            continue
        case = case_map.get(mr.case_id)
        if case is None:
            continue
        user_prompt = _build_reverse_user_prompt(case)
        for p in providers:
            judgment = (mr.judgments or {}).get(p)
            if not judgment or judgment.get("coverage_status") == "error":
                continue
            key = compute_key(
                kind=KIND_REVERSE_JUDGE,
                provider=p,
                model=models[p],
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                params=REVERSE_JUDGE_PARAMS,
            )
            # put 幂等：Step 4 已写入的 (case, provider) 返回 False，不重复追加
            if cache.put(
                key,
                kind=KIND_REVERSE_JUDGE,
                provider=p,
                model=models[p],
                case_id=mr.case_id,
                payload=judgment,
                params=REVERSE_JUDGE_PARAMS,
            ):
                added += 1

    return added


def _count_surviving_providers(judgments: dict[str, dict]) -> int:
    """Count how many providers returned non-error judgments for a case."""
    return sum(
        1 for j in judgments.values()
        if j.get("coverage_status") != "error"
    )


def _apply_degradation_review(
    consensus_out: ConsensusOutput,
    ctx: DegradationContext,
) -> ConsensusOutput:
    """Apply star cap and agreement override based on surviving provider count.

    Does NOT modify review_judgments(). Operates as post-processing on
    the already-computed ConsensusOutput.
    """
    for result in consensus_out.results:
        surviving = _count_surviving_providers(result.model_results)
        if surviving == 0:
            # 所有 provider 均失败：共识输入全部失效，共识 LLM 在纯 error 输入上
            # 可能幻觉出高星级，强制最低置信度并转入人工审核
            if result.star_rating > ctx.config.zero_provider_star_cap:
                result.star_rating = ctx.config.zero_provider_star_cap
                ctx.record_review_star_capped()
            result.agreement_level = ctx.config.zero_provider_agreement
            result.final_coverage_status = "待确认"
            print(
                f"  [degradation] review downgraded: {result.case_id} "
                f"0 surviving → star_cap={ctx.config.zero_provider_star_cap}, "
                f"agreement={ctx.config.zero_provider_agreement}, status=待确认",
                file=sys.stderr,
            )
        elif surviving == 1:
            if result.star_rating > ctx.config.single_provider_star_cap:
                result.star_rating = ctx.config.single_provider_star_cap
                ctx.record_review_star_capped()
            result.agreement_level = ctx.config.single_provider_agreement
            print(
                f"  [degradation] review downgraded: {result.case_id} "
                f"1 surviving → star_cap={ctx.config.single_provider_star_cap}, "
                f"agreement={ctx.config.single_provider_agreement}",
                file=sys.stderr,
            )
        elif surviving == 2:
            if result.star_rating > ctx.config.two_provider_star_cap:
                result.star_rating = ctx.config.two_provider_star_cap
                ctx.record_review_star_capped()

        # 共识多数投票可能含 error 票（如 2 error + 1 真实），此时
        # final_coverage_status="error" 不是可展示状态，统一转待确认
        if result.final_coverage_status == "error":
            result.final_coverage_status = "待确认"
            print(
                f"  [degradation] review downgraded: {result.case_id} "
                f"status=error → 待确认（多数票含 error 票）",
                file=sys.stderr,
            )

    return consensus_out


def _extract_frozen_providers(multi_out: MultiJudgeOutput, all_providers: list[str]) -> list[str]:
    """从 multi_out 中提取本轮有效的 provider 集合。

    一个 provider 被纳入集合的条件：在 multi_out 的任意 case 中，
    其 judgment 的 coverage_status 不是 "error"。

    即：该 provider 在本轮的至少一个 case 上成功返回过有效结果（OR 逻辑）。
    """
    successful_providers = set()
    for mr in multi_out.results:
        for p, j in (mr.judgments or {}).items():
            if j.get("coverage_status") != "error":
                successful_providers.add(p)
    return [p for p in all_providers if p in successful_providers]


# F3-04 snapshot 路径的角色审计与隔离缓存
# ---------------------------------------------------------------
# 新路径的裁判决定/采用缓存由 W4a 直接通过 W2 store 落盘；下游三个实际角色共用
# 一份独立的角色结果缓存（新 v2 namespace 由 W3 负责），绝不复用 legacy
# llm_cache.jsonl（那份旧缓存会在 COMPLETED 清理）。任务级角色审计只投影各阶段
# 已脱敏、已持久化的事件与真实成功实例，不是 JudgeLedger，也不写任何绑定/凭证。
ROLE_RUNTIME_CACHE_FILENAME = "role_runtime_cache.jsonl"
ROLE_USAGE_AUDIT_FILENAME = "role_usage_audit.json"
ROLE_USAGE_AUDIT_NAMESPACE = "f3-04.task-role-usage.v1"
ROLE_USAGE_AUDIT_SCHEMA_VERSION = 1
# F3-05：最终审计随附的只读展示事实，供管理员诊断还原冻结展示名与需求编号。
# 只是快照公开展示名及规范输入编号的副本，不复制注册表绑定、端点或凭据。
AUDIT_PUBLIC_MODEL_NAMES_KEY = "public_model_names"
AUDIT_REQUIREMENT_IDS_KEY = "requirement_ids"
AUDIT_PUBLIC_TEXT_MAX_LENGTH = 200
AUDIT_PUBLIC_MAX_ENTRIES = 200_000


def _audit_public_text(value: object) -> str:
    """审计展示副本的有界文本；保留合法长标识和内部空格，去控制字符。"""
    if not isinstance(value, str):
        return ""
    cleaned = "".join(
        ch for ch in value if unicodedata.category(ch) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}
    ).strip()
    return cleaned if cleaned and len(cleaned) <= AUDIT_PUBLIC_TEXT_MAX_LENGTH else ""


def _ordered_unique_strings(values: object) -> list[str]:
    result: list[str] = []
    if not isinstance(values, (list, tuple)):
        return result
    for value in values:
        if isinstance(value, str) and value and value not in result:
            result.append(value)
    return result


def _build_role_usage_audit(
    *,
    snapshot,
    multi_out: MultiJudgeOutput,
    consensus_out: ConsensusOutput,
    analysis_report_data=None,
    cases=None,
) -> dict:
    """Build the additive, JSON-safe task role audit from persisted role outputs.

    Actual instance ids are counted only for real successful outputs: restored
    decisions carry canonical attributions with ``model_source`` ``returned`` or
    ``unknown``; synthetic mock, failed attempts, K=0 conservative results and
    terminal fallbacks are never listed as actual. Event streams are copied as
    produced by the role stages (already redacted) and keep failed diagnostics.
    """
    multi_meta = multi_out.metadata if isinstance(multi_out.metadata, Mapping) else {}
    judge_events = copy.deepcopy(multi_meta.get("judge_usage") or [])
    judge_actual: list[str] = []
    raw_cases = multi_meta.get("cases")
    if isinstance(raw_cases, list):
        for case_meta in raw_cases:
            if not isinstance(case_meta, Mapping):
                continue
            attributions = case_meta.get("attributions")
            if not isinstance(attributions, Mapping):
                continue
            for instance_id in _ordered_unique_strings(case_meta.get("adopted_order")):
                attr = attributions.get(instance_id)
                if not isinstance(attr, Mapping):
                    continue
                if attr.get("model_source") in ("returned", "unknown"):
                    if instance_id not in judge_actual:
                        judge_actual.append(instance_id)

    rr_meta = multi_meta.get("re_review")
    rr_audit = copy.deepcopy(rr_meta) if isinstance(rr_meta, Mapping) else {}
    rr_actual = _ordered_unique_strings(rr_audit.get("actual_rereviewers"))
    rr_events = copy.deepcopy(rr_audit.get("role_usage") or [])

    reviewer_meta = consensus_out.metadata if isinstance(consensus_out.metadata, Mapping) else {}
    reviewer_actual = _ordered_unique_strings(consensus_out.actual_reviewers)
    reviewer_events = copy.deepcopy(consensus_out.role_usage or [])

    narrator_available = analysis_report_data is not None
    narrator_events: list[dict] = []
    narrator_actual: list[str] = []
    narrator_models: list[str] = []
    narrator_entries: list[dict] = []
    narrator_uniform = False
    narrator_model_source = None
    if narrator_available:
        narrator_events = copy.deepcopy(getattr(analysis_report_data, "role_usage", None) or [])
        narrator_actual = _ordered_unique_strings(
            getattr(analysis_report_data, "narrator_actual_instances", None)
        )
        narrator_models = _ordered_unique_strings(
            getattr(analysis_report_data, "narrator_actual_models", None)
        )
        narrator_uniform = bool(
            getattr(analysis_report_data, "narrator_attribution_uniform", False)
        )
        narrator_model_source = getattr(analysis_report_data, "narrator_model_source", None)
        for entry in getattr(analysis_report_data, "entries", None) or []:
            narrator_entries.append({
                "case_id": getattr(entry, "case_id", None),
                "hlr_id": getattr(entry, "hlr_id", None),
                "narrative_source": getattr(entry, "narrative_source", None),
                "narrator_instance_id": getattr(entry, "narrator_instance_id", None),
                "narrator_configured_model": getattr(entry, "narrator_configured_model", None),
                "narrator_returned_model": getattr(entry, "narrator_returned_model", None),
                "narrator_model": getattr(entry, "narrator_model", None),
                "narrator_model_source": getattr(entry, "narrator_model_source", None),
                "narrator_mock": bool(getattr(entry, "narrator_mock", False)),
            })

    public_model_names: dict[str, str] = {}
    snapshot_models = getattr(snapshot, "models", None)
    if isinstance(snapshot_models, Mapping):
        for model_id, selected in snapshot_models.items():
            display_name = _audit_public_text(getattr(selected, "display_name", None))
            if isinstance(model_id, str) and model_id and display_name:
                public_model_names[model_id] = display_name
    requirement_ids: dict[str, str] = {}
    for case in cases or ():
        if len(requirement_ids) >= AUDIT_PUBLIC_MAX_ENTRIES:
            break
        case_id = getattr(case, "case_id", None)
        requirement = getattr(case, "hlr_requirement", None)
        if not isinstance(case_id, str) or not case_id or not isinstance(requirement, Mapping):
            continue
        hlr_id = _audit_public_text(requirement.get("hlr_id"))
        if hlr_id:
            requirement_ids[case_id] = hlr_id

    audit = {
        "schema_version": ROLE_USAGE_AUDIT_SCHEMA_VERSION,
        "namespace": ROLE_USAGE_AUDIT_NAMESPACE,
        "snapshot_revision": getattr(snapshot, "revision", None),
        "candidates": list(getattr(snapshot, "judge_candidates", ()) or ()),
        AUDIT_PUBLIC_MODEL_NAMES_KEY: public_model_names,
        AUDIT_REQUIREMENT_IDS_KEY: requirement_ids,
        "task_run_id": multi_meta.get("task_run_id"),
        "roles": {
            "judge": {
                "role": "judge",
                "stage": "fast_judge",
                "actual_instances": judge_actual,
                "role_usage": judge_events,
            },
            "re_review": {
                "role": "re_review",
                "stage": "re_review",
                "executed": bool(rr_audit),
                "actual_instances": rr_actual,
                "role_usage": rr_events,
                "audit": rr_audit,
            },
            "reviewer": {
                "role": "reviewer",
                "stage": "review",
                "actual_instances": reviewer_actual,
                "role_usage": reviewer_events,
                "metadata": copy.deepcopy(dict(reviewer_meta)),
            },
            "narrator": {
                "role": "narrator",
                "stage": "narrate",
                "available": narrator_available,
                "actual_instances": narrator_actual,
                "actual_models": narrator_models,
                "attribution_uniform": narrator_uniform,
                "model_source": narrator_model_source,
                "role_usage": narrator_events,
                "entries": narrator_entries,
            },
        },
    }
    # Fail before writing anything if an upstream audit accidentally carried a
    # non-JSON / non-finite value; never sanitise by dropping provenance here.
    json.dumps(audit, ensure_ascii=False, allow_nan=False)
    return audit


def _review_judge_model_names_by_case(multi_out, snapshot) -> dict[str, dict[str, str]]:
    """Actual model label per adopted judge and case for reviewer prose.

    Provider-returned model names (model_source == "returned") win; otherwise
    the frozen effective configured model is used. Structured provider fields
    stay instance ids; only the natural-language naming guidance uses these.
    """
    mapping: dict[str, dict[str, str]] = {}
    metadata = getattr(multi_out, "metadata", None)
    cases_meta = metadata.get("cases") if isinstance(metadata, Mapping) else None
    if not isinstance(cases_meta, (list, tuple)):
        return mapping
    for meta in cases_meta:
        if not isinstance(meta, Mapping):
            continue
        case_id = meta.get("case_id")
        attrs = meta.get("attributions")
        if not isinstance(case_id, str) or not case_id or not isinstance(attrs, Mapping):
            continue
        per: dict[str, str] = {}
        for provider, attr in attrs.items():
            if not isinstance(provider, str) or not isinstance(attr, Mapping):
                continue
            label = ""
            if attr.get("model_source") == "returned":
                raw_returned = attr.get("returned_model")
                if isinstance(raw_returned, str) and raw_returned.strip():
                    label = raw_returned.strip()
            if not label:
                raw_configured = attr.get("configured_model")
                if isinstance(raw_configured, str) and raw_configured.strip():
                    label = raw_configured.strip()
            if not label:
                try:
                    raw_model = getattr(snapshot.models[provider], "model", "")
                    if isinstance(raw_model, str) and raw_model.strip():
                        label = raw_model.strip()
                except Exception:  # noqa: BLE001 — prompt label fallback only
                    label = ""
            if label:
                per[provider] = label
        if per:
            mapping[case_id] = per
    return mapping


class _FrozenJudgeProgress:
    """Best-effort UI observer for committed outcomes of the frozen Step 4.

    The stage treats an ``on_result`` exception as a failure, so ordinary
    progress/logging errors must stop at this boundary and never affect
    adjudication. The stage delivers results on its driving thread after each
    case is durably committed or restored; the id guard keeps the displayed
    count monotonic even if delivery is ever repeated.
    """

    def __init__(self, total_cases: int) -> None:
        self.total = max(0, int(total_cases))
        self.completed = 0
        self._seen: set[str] = set()

    def on_result(self, _index: int, _case: object, result: object) -> None:
        try:
            case_id = result.case_id
            if not isinstance(case_id, str) or not case_id or case_id in self._seen:
                return
            self._seen.add(case_id)
            self.completed += 1
            completed = self.completed
            try:
                report_progress(case_index=completed, case_total=self.total)
            except Exception:  # noqa: BLE001 — UI progress is diagnostic only
                pass
            try:
                judgments = result.judgments
                # On the frozen path judgments contains exactly the actual
                # adopted successes; configured candidates/failures never vote
                # and must not be presented here as adopted results.
                statuses = (
                    {
                        provider: judgment.get("coverage_status", "?")
                        for provider, judgment in judgments.items()
                    }
                    if isinstance(judgments, Mapping)
                    else {}
                )
                print(
                    f"  [multi] {case_id} ({completed}/{self.total}) {statuses}",
                    file=sys.stderr,
                )
            except Exception:  # noqa: BLE001 — UI logging is diagnostic only
                pass
        except Exception:  # noqa: BLE001 — observer must never abort the stage
            pass


def _run_frozen_reverse_tail(
    *,
    job: Job,
    hlr: Path,
    publisher: Path | None,
    subscriber: Path | None,
    output_dir: Path,
    resolved_profile: ControllerProfile,
    eoicd_out: EoICDOutput,
    hlr_out: HLROutput,
    match_result: ReverseMatchOutput,
    cases: list,
    analysis_units,
    reference_units,
    reference_stage,
    reference_effect: bool,
    reference_enabled: bool,
    attachment_snapshots: list[dict] | None,
    main_snapshot: dict | None,
    dynamic: DynamicConcurrency | None,
    tracker: ReuseTracker | None,
    clock: _StepClock,
    review_contexts_by_case: dict[str, dict] | None,
    snapshot,
) -> PipelineResult:
    """Frozen-snapshot reverse tail (Steps 4–6) for F3-04.

    Only this branch uses the fastest-three stage and the actual-adopter
    downstream roles.  The legacy tail below stays byte-for-byte dormant for
    snapshot-bearing runs: no old drain, degradation override, placeholder
    backfill or legacy role cache is entered here.  Exceptions from a stage
    (including StageDurabilityError and JobCancelled) propagate unchanged to
    the runner/CLI; a partial decision is never promoted to task success.
    """
    from app.v4.orchestration.step4 import StageDurabilityError, run_fast_judge_stage

    # A prior durability failure poisons this task directory across processes:
    # fail before any new model work, cache operation or artifact overwrite.
    _raise_if_task_directory_durability_failed(output_dir)
    cfg = DegradationConfig.from_env()
    role_cache = LLMCache(output_dir / ROLE_RUNTIME_CACHE_FILENAME)
    frozen_providers = list(snapshot.judge_candidates)
    judge_progress = _FrozenJudgeProgress(len(cases))

    # Step 4: shared fastest-three stage.  W4a owns the process singleton,
    # task group, per-case recovery/commit and the frozen race policy.
    print()
    print("=" * 50)
    print(f"Step 4/6: Multi-agent judging ({len(cases)} cases, candidates={frozen_providers})")
    print("=" * 50)
    report_progress(
        message="Step 4/6: Fastest-three judging",
        stage="multi_judge",
        stage_index=4,
        stage_total=6,
        case_index=0,
        case_total=judge_progress.total,
        force_flush=True,
    )
    job.update(JobStatus.RUNNING, "Step 4/6: Multi-agent judging")
    try:
        multi_out = run_fast_judge_stage(
            cases,
            snapshot=snapshot,
            output_dir=output_dir,
            profile=resolved_profile,
            use_mock=None,
            cancel_event=job.cancel_event,
            config=cfg,
            dynamic=dynamic,
            tracker=tracker,
            on_result=judge_progress.on_result,
        )
    except StageDurabilityError as exc:
        # W2 begin/commit durability failure is fatal to this task directory,
        # including future explicit/API attempts.  Never rollback committed
        # decisions or delete the scene; mark only, then surface unchanged.
        _record_task_directory_durability_failure(output_dir, exc)
        raise
    raise_if_cancelled()
    multi_path = output_dir / "multi_judge_results.json"
    _write_text_atomic(
        multi_path,
        multi_out.model_dump_json(indent=2, ensure_ascii=False),
    )
    print(f"  Output: {multi_path}")

    # Step 5: first-pass consensus through the frozen reviewer role chain.
    print()
    print("=" * 50)
    print(f"Step 5/6: Review agent consensus ({len(multi_out.results)} cases)")
    print("=" * 50)
    clock.mark("Step 4/6: Multi-agent judging + drain")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 5/6: Review agent consensus")
    review_judge_names = _review_judge_model_names_by_case(multi_out, snapshot)
    consensus_out = review_judgments(
        multi_out.results,
        cache=role_cache,
        tracker=tracker,
        dynamic=dynamic,
        reference_context_by_case_id=review_contexts_by_case,
        snapshot=snapshot,
        degradation_config=cfg,
        judge_model_names_by_case_id=review_judge_names,
    )
    raise_if_cancelled()
    consensus_path = output_dir / "consensus_results.json"
    _write_text_atomic(
        consensus_path,
        consensus_out.model_dump_json(indent=2, ensure_ascii=False),
    )
    print(f"  Output: {consensus_path}")
    print(f"  Summary: {consensus_out.summary}")

    # Step 5.5: re-review only actual adopted judges of low-confidence cases.
    print()
    print("=" * 50)
    print("Step 5.5/6: Re-review low-confidence cases (1★/2★)")
    print("=" * 50)
    clock.mark("Step 5/6: Review agent consensus")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 5.5/6: Re-review low-confidence cases")
    multi_out, re_reviewed_ids = re_review_judgments(
        multi_out=multi_out,
        consensus_out=consensus_out,
        cases=cases,
        output_dir=output_dir,
        providers=frozen_providers,
        cache=role_cache,
        tracker=tracker,
        dynamic=dynamic,
        snapshot=snapshot,
    )
    raise_if_cancelled()

    # Step 5.6: re-consensus only for cases with at least one applied update.
    print()
    print("=" * 50)
    print("Step 5.6/6: Re-run consensus after re-review")
    print("=" * 50)
    clock.mark("Step 5.5/6: Re-review")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 5.6/6: Re-run consensus after re-review")
    if re_reviewed_ids:
        mr_map = {item.case_id: item for item in multi_out.results}
        target_ids = [cid for cid in sorted(re_reviewed_ids) if cid in mr_map]
        if len(target_ids) != len(re_reviewed_ids):
            raise RuntimeError("re-review returned an unknown case id")
        if target_ids:
            refreshed = review_judgments(
                [mr_map[cid] for cid in target_ids],
                cache=role_cache,
                tag="consensus(5.6)",
                tracker=tracker,
                dynamic=dynamic,
                reference_context_by_case_id=review_contexts_by_case,
                snapshot=snapshot,
                degradation_config=cfg,
                judge_model_names_by_case_id=review_judge_names,
            )
            raise_if_cancelled()
            refreshed_ids = [item.case_id for item in refreshed.results]
            if len(refreshed_ids) != len(target_ids) or set(refreshed_ids) != set(target_ids):
                raise RuntimeError("re-consensus result ids do not match targeted re-review cases")
            # W3a public pure helper: preserve first-pass order, replace only
            # the freshly reviewed targets, and rebuild the aggregate authority
            # (summary, actual_reviewers, flattened role usage, metadata).
            consensus_out = merge_authoritative_consensus(consensus_out, refreshed)
            _write_text_atomic(
                consensus_path,
                consensus_out.model_dump_json(indent=2, ensure_ascii=False),
            )
            print(f"  Updated {len(target_ids)} case(s): {target_ids}")
            print(f"  Summary: {consensus_out.summary}")
    else:
        print("  No cases re-reviewed, skipping consensus update")
        print(f"  Summary: {consensus_out.summary}")

    # Reference aggregation (ADR-014/015): new authoritative mode preserves
    # actual adopted judges, attribution, events, caps and the evidence gate.
    reference_notes = None
    if reference_effect:
        merged_stage = aggregate_reference_stage(
            units=analysis_units,
            match_result=match_result,
            cases=cases,
            multi_out=multi_out,
            consensus_out=consensus_out,
            resolution=getattr(reference_stage, "resolution", None),
            attachments=attachment_snapshots or [],
            coverage=None,
            degradation_ctx=types.SimpleNamespace(config=cfg),
        )
        match_result = merged_stage.match_output
        cases = merged_stage.cases
        multi_out = merged_stage.multi_out
        consensus_out = merged_stage.consensus_out
        reference_notes = build_reference_notes(
            units=reference_units,
            resolution=getattr(reference_stage, "resolution", None),
            attachments=attachment_snapshots or [],
            coverage=merged_stage.coverage,
            merged_notes=merged_stage.reference_notes_by_req,
            main_snapshot=main_snapshot,
            bundle=getattr(reference_stage, "bundle", None),
        ) or None
        _write_text_atomic(
            output_dir / "reverse_matches.json",
            match_result.model_dump_json(indent=2, ensure_ascii=False),
        )
        _write_text_atomic(
            multi_path,
            multi_out.model_dump_json(indent=2, ensure_ascii=False),
        )
        _write_text_atomic(
            consensus_path,
            consensus_out.model_dump_json(indent=2, ensure_ascii=False),
        )
        safe_stats = merged_stage.statistics or {}
        print(
            "  [reference] merged: "
            f"requirements={safe_stats.get('total_requirements', 0)} "
            f"cases={safe_stats.get('merged_cases', 0)} "
            f"status_counts={safe_stats.get('final_status_counts', {})}"
        )
    else:
        reference_notes = None

    # Step 6: deliverables.  The narrator runs in this same pipeline thread,
    # which the runner bound to the real Job; concurrent entries inherit it,
    # so the narrator's cooperative cancel token reflects job.cancel_event.
    print()
    print("=" * 50)
    print("Step 6/6: Generating report")
    print("=" * 50)
    clock.mark("Step 5.6/6: Re-run consensus")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 6/6: Generating report")
    report_progress(case_index=0, case_total=0, message="Step 6/6: Generating report")
    report = generate_consensus_reverse_report(
        consensus_out,
        match_output=match_result,
        reference_notes=reference_notes,
    )
    report_path = output_dir / "reverse_report.json"
    _write_text_atomic(
        report_path,
        report.model_dump_json(indent=2, ensure_ascii=False),
    )
    print(f"  Report: {report_path}")
    print(f"  Total: {report.total_cases}")
    print(f"  Summary: {report.summary}")

    # Actual-panel narration.  Unexpected contract/storage errors are fatal in
    # the new path (ordinary model failures already become truthful factual
    # fallback entries inside the builder); never swallow them as old path did.
    if hlr.suffix.lower() == ".json":
        system_name = resolved_profile.display_name
        hlr_file_name = ""
    else:
        system_name = hlr.stem
        hlr_file_name = hlr.name
    consensus_data = json.loads(
        consensus_out.model_dump_json(indent=2, ensure_ascii=False)
    )
    analysis_report_data = build_analysis_report_data(
        cases=cases,
        consensus_data=consensus_data,
        match_output=match_result,
        hlr_file=hlr_file_name,
        publisher_file=publisher.name if publisher is not None else "",
        subscriber_file=subscriber.name if subscriber is not None else "",
        system_name=system_name,
        cache=role_cache,
        reference_notes=reference_notes,
        snapshot=snapshot,
    )
    raise_if_cancelled()
    analysis_data_path = output_dir / ANALYSIS_REPORT_DATA_FILENAME
    # Dump the returned subclass itself so narrator additive fields survive.
    _write_text_atomic(
        analysis_data_path,
        analysis_report_data.model_dump_json(indent=2, ensure_ascii=False),
    )
    print(f"  Analysis report data: {analysis_data_path}")

    # Redacted task-level role projection.  This is additive task metadata,
    # not the W1 JudgeLedger (which has no public role-event writer).
    role_usage_audit = _build_role_usage_audit(
        snapshot=snapshot,
        multi_out=multi_out,
        consensus_out=consensus_out,
        analysis_report_data=analysis_report_data,
        cases=cases,
    )
    audit_path = output_dir / ROLE_USAGE_AUDIT_FILENAME
    _write_text_atomic(
        audit_path,
        json.dumps(role_usage_audit, indent=2, ensure_ascii=False, allow_nan=False),
    )
    print(f"  Role usage audit: {audit_path}")

    if getattr(job, "token_usage_tracked", False):
        token_snapshot, tokens_by_model = job.token_usage_snapshot()
    else:
        token_snapshot, tokens_by_model = None, {}

    # F3-05: render in a task-private staging directory, then replace managed
    # reports and finally publish the immutable manifest as the success marker.
    # Only the frozen canonical adoption drives the roster and row selection.
    task_id = str(getattr(job, "job_id", "") or output_dir.parent.name)
    facts = project_adoption_facts(
        task_id=task_id, snapshot=snapshot, multi_out=multi_out,
        cases=cases, match_output=match_result,
    )
    planned = project_public_artifacts(facts, include_analysis=True)
    by_key = {item["key"]: item for item in planned}
    old_manifest, _old_status = read_manifest(output_dir, task_id)
    target_manifest = manifest_path(output_dir)
    # Invalidate the previous publication before touching any managed report.
    # From here until the final atomic replace, readers see no valid manifest.
    if target_manifest.is_symlink() or target_manifest.is_dir():
        raise RuntimeError("unsafe output manifest path")
    target_manifest.unlink(missing_ok=True)
    (output_dir / PUBLISHER_MARKER).write_text("f3-05", encoding="utf-8")
    staging = Path(tempfile.mkdtemp(prefix=".f3-05-staging-", dir=str(output_dir)))
    include_analysis = False
    try:
        try:
            print("  → 不一致性分析报告")
            generate_analysis_report(
                analysis_report_data,
                staging / by_key["analysis_xlsx"]["filename"],
                total_tokens=token_snapshot,
                reference_notes=reference_notes,
                neutral=True,
            )
            include_analysis = True
        except Exception as exc:  # optional report: never advertised when absent
            print(f"  [report] optional analysis report not generated: {type(exc).__name__}", file=sys.stderr)
        if facts.models:
            single_artifact = next(
                a for a in planned if a["kind"] == "single_models_xlsx"
            )
            print(f"  → 单模型差异分析报告（{len(facts.models)} 个实际采用模型）")
            generate_dynamic_single_models_report(
                staging / single_artifact["filename"],
                facts=facts,
                multi_out=multi_out,
                consensus_out=consensus_out,
                cases=cases,
                system_name=system_name,
                reference_notes=reference_notes,
            )
        print("  → 多模型报告")
        consensus_artifact = by_key["consensus_xlsx"]
        generate_dynamic_consensus_report(
            staging / consensus_artifact["filename"], facts=facts, multi_out=multi_out,
            consensus_out=consensus_out, match_output=match_result, cases=cases,
            system_name=system_name, reference_notes=reference_notes,
        )
        # All required reports exist in staging; publish only after every move.
        raise_if_cancelled()
        final_artifacts = project_public_artifacts(facts, include_analysis=include_analysis)
        for artifact in final_artifacts:
            if artifact["key"] == "eoicd_xlsx":
                continue
            source = staging / artifact["filename"]
            if not source.is_file() or source.is_symlink() or source.stat().st_size <= 0:
                raise RuntimeError(f"report staging verification failed: {artifact['key']}")
            os.replace(source, output_dir / artifact["filename"])
        new_names = {a["filename"] for a in final_artifacts}
        if old_manifest is not None:
            for old in old_manifest["reports"]:
                if old["filename"] not in new_names and old["key"] != "eoicd_xlsx":
                    (output_dir / old["filename"]).unlink(missing_ok=True)
        if not include_analysis:
            analysis_path = output_dir / by_key["analysis_xlsx"]["filename"]
            if analysis_path.is_file() and not analysis_path.is_symlink():
                analysis_path.unlink(missing_ok=True)
        published = publish_output_manifest(output_dir, task_id=task_id, facts=facts, include_analysis=include_analysis)
        if published["reports"] != final_artifacts:
            raise RuntimeError("published manifest differs from planned reports")
        print(f"  Output manifest: {target_manifest}")
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    # A cancel observed while reports were being rendered must not be turned
    # into COMPLETED by this tail or by the runner's post-return bookkeeping.
    raise_if_cancelled()
    print()
    print("Reverse pipeline complete.")

    clock.mark("Step 6/6: Generating report")
    report_progress(force_flush=True)
    job.update(JobStatus.COMPLETED, "Reverse pipeline complete")
    reference_summary = None
    if reference_enabled:
        reference_summary = build_safe_reference_summary(
            {"enabled": True}, reference_notes
        )
    return PipelineResult(
        parsed_count=len(hlr_out.requirements),
        match_count=len(match_result.results),
        judged_count=len(consensus_out.results),
        report_path=str(report_path),
        eoicd_count=eoicd_out.total_after_dedup,
        hlr_count=len(hlr_out.requirements),
        reference_summary=reference_summary,
    )


def run_reverse_pipeline(
    hlr: Path,
    eoicd_json: Path | None,
    publisher: Path | None,
    subscriber: Path | None,
    output_dir: Path,
    job: Job,
    trace_dir: Path | None = None,
    profile: ControllerProfile | None = None,
    refine: bool = False,
    dynamic: DynamicConcurrency | None = None,
    reference_options: dict | None = None,
    attachment_snapshots: list[dict] | None = None,
    main_snapshot: dict | None = None,
) -> PipelineResult:
    """Run reverse pipeline: parse → label → match → judge → report.

    If trace_dir is provided, enables traceability-based pre-filtering
    to narrow the EoICD search space before reverse matching.

    ``profile`` (Task 10, Issue #63) is threaded into every profile-aware
    consumer: ``HLRWordParser``, ``label_hlrs``, ``enrich_all_labels``, and
    ``build_trace_index``. ``None`` falls back to the registry's AMS default
    so pre-#63 callers keep byte-identical output.

    When ``refine=True`` (RPDU-only via CLI), the pipeline runs an extra
    pre-processing stage after Step 3 (reverse match): filter irrelevant
    ICD blocks, recover signals missed by top-N candidates (including
    Chinese→English synonym recovery such as 空速→airspeed), then re-build
    cases for the standard Step 4-6. ``refine=False`` keeps byte-identical
    original behaviour.
    """
    # F3-04：poisoned 输出目录必须在 profile/解析/Job 状态或任何产物变更前失败。
    _raise_if_task_directory_durability_failed(output_dir)
    # F3-05：携带冻结快照的任务从写入第一份输出前就是新发布者。运行中、失败、
    # 取消或中途崩溃时只有标记、没有有效清单；普通结果/历史/下载不得把此时
    # Step 1 的半成品 EoICD 表当成旧任务的可用输出。成功时仍只认原子发布清单。
    if current_model_snapshot() is not None:
        (output_dir / PUBLISHER_MARKER).write_text("f3-05", encoding="utf-8")
    clock = _StepClock()
    if not (eoicd_json or publisher or subscriber):
        raise ValueError("need eoicd (parsed JSON) or publisher/subscriber (Excel)")

    # Resolve profile once (loads AMS from registry if profile=None). Done
    # eagerly so any registry/load error surfaces before the long-running
    # parse/label steps.
    resolved_profile = _resolve_profile(profile)
    reference_enabled = bool(
        reference_options is not None
        and normalize_reference_options(reference_options)["enabled"]
    )
    if reference_enabled and hlr.suffix.lower() == ".json":
        raise ValueError("reference_resolution_requires_source_hlr")
    reference_stage = None

    # Step 1: Parse
    print("=" * 50)
    print("Step 1/6: Parsing input files")
    print("=" * 50)
    job.update(JobStatus.RUNNING, "Step 1/6: Parsing input files")

    if eoicd_json and eoicd_json.exists():
        print(f"  [skip] Using cached EoICD JSON: {eoicd_json}")
        eoicd_data = json.loads(eoicd_json.read_text(encoding="utf-8"))
        eoicd_out = EoICDOutput(**eoicd_data)
        # 分侧快照不在主 JSON 里（exclude=True），从同名旁车恢复，保证续跑
        # 与首跑的裁判输入一致；旧任务没有旁车时退化为空。
        eoicd_out.side_pairs = load_side_pairs(eoicd_json)
    else:
        eoicd_out = _parse_eoicd(
            publisher, subscriber,
            output_dir / "eoicd_requirements.json",
        )

    # Step 1 的子步骤边界检查点：解析十万行级的表要几十秒，而取消是协作式的，
    # 没有检查点就只能等整步跑完（见 job_manager.raise_if_cancelled）
    raise_if_cancelled()

    if hlr.suffix == ".json":
        print(f"  [skip] Using cached SWHLR JSON: {hlr}")
        hlr_data = json.loads(hlr.read_text(encoding="utf-8"))
        hlr_out = HLROutput(**hlr_data)
    elif reference_enabled:
        stage = run_reference_stage(
            hlr_path=hlr,
            profile=resolved_profile,
            attachment_snapshots=attachment_snapshots or [],
            main_snapshot=main_snapshot,
            options=reference_options,
            job_dir=output_dir.parent,
            output_dir=output_dir,
            job_id=str(getattr(job, "job_id", None) or "unknown"),
            invoke=None,
            check_cancel=raise_if_cancelled,
        )
        hlr_out = stage.baseline_hlr_out
        reference_stage = stage
    else:
        hlr_out = _parse_hlr(
            hlr,
            output_dir / "hlr_requirements.json",
            profile=resolved_profile,
        )

    raise_if_cancelled()

    # Reference integration: build runtime analysis units once after the
    # single parse stage.  Without any reference effect the original
    # requirement objects, prompt text, labels and serialized files stay
    # byte-identical to the legacy path.
    reference_contexts: dict[str, dict] | None = None
    reference_match_texts: dict[str, str] | None = None
    reference_digest: str | None = None
    reference_units = None
    analysis_units = None
    pipeline_hlrs = hlr_out.requirements
    if reference_stage is not None and reference_stage.resolution is not None:
        reference_units = build_reference_units(
            baseline_hlr_out=reference_stage.baseline_hlr_out,
            resolution=reference_stage.resolution,
            bundle=reference_stage.bundle,
            options=reference_options,
            attachments=attachment_snapshots or [],
            permissions=None,
            main_snapshot=main_snapshot,
        )
        if any(unit.has_effect for unit in reference_units):
            pipeline_hlrs = [unit.requirement for unit in reference_units]
            reference_contexts = {
                unit.unit_key: unit.reference_context
                for unit in reference_units
                if unit.has_effect
            }
            reference_match_texts = {
                unit.unit_key: analysis_text(unit.requirement)
                for unit in reference_units
            }
            digest_payload = [
                {
                    "unit_key": unit.unit_key,
                    "req_key": unit.req_key,
                    "group_id": unit.group_id,
                    "hlr_id": unit.hlr_id,
                    "ordinal": unit.ordinal,
                    "content": unit.requirement.content,
                    "analysis_text": analysis_text(unit.requirement),
                    "reference_context": unit.reference_context,
                    "has_effect": unit.has_effect,
                }
                for unit in reference_units
            ]
            canonical = json.dumps(
                digest_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            reference_digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    # Document glossary/terminology index: case-scoped hits are attached to
    # the judge cases below.  An empty index leaves every prompt unchanged.
    glossary_index = build_glossary_index(hlr_out)

    # Step 1: EoICD itemization Excel
    # 传 eoicd_out 复用刚解析好的对象：12 万条时重读 JSON 峰值 +410MB（BUG-20260923-007）
    eoicd_json_path = output_dir / "eoicd_requirements.json"
    generate_eoicd_excel(
        eoicd_json_path,
        output_dir / "EoICD条目化清单.xlsx",
        eoicd_out=eoicd_out,
    )

    # 同一 job 目录内的 LLM 判定缓存：内容寻址，命中即复用（见 app/v4/llm_cache.py）
    cache = open_llm_cache(output_dir)
    # 恢复运行才累计复用计数（首跑与 CLI 全程 None，行为与之前一致）
    tracker = ReuseTracker(job.set_reuse_stats) if job.resumed else None

    # Step 2: HLR labeling
    print()
    print("=" * 50)
    print("Step 2/6: SWHLR AI labeling")
    print("=" * 50)
    clock.mark("Step 1/6: Parsing input files")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 2/6: SWHLR AI labeling")
    labels_cache = output_dir / "hlr_labels.json"
    hlr_labels = label_hlrs(
        pipeline_hlrs,
        cache_path=labels_cache,
        profile=resolved_profile,
        cache=cache,
        tracker=tracker,
        dynamic=dynamic,
        cache_context_digest=reference_digest,
    )
    hlr_labels = enrich_all_labels(
        pipeline_hlrs,
        hlr_labels,
        keywords=resolved_profile.classifier_keywords,
    )
    print(f"  SWHLRs labeled: {len(hlr_labels)}")

    clock.mark("Step 2/6: SWHLR AI labeling")
    raise_if_cancelled()
    # Step 3: Reverse match
    print()
    print("=" * 50)
    if trace_dir:
        print(f"Step 3/6: Traceability-filtered reverse matching ({len(pipeline_hlrs)} SWHLR → {len(eoicd_out.requirements)} EoICD)")
        print("=" * 50)
        job.update(JobStatus.RUNNING, "Step 3/6: Traceability-filtered reverse matching")
        match_result = _match_reverse_with_trace(
            pipeline_hlrs,
            hlr_labels,
            eoicd_out.requirements,
            trace_dir,
            resolved_profile.traceability,
            profile=resolved_profile,
        )
    else:
        print(f"Step 3/6: Reverse matching ({len(pipeline_hlrs)} SWHLR → {len(eoicd_out.requirements)} EoICD)")
        print("=" * 50)
        job.update(JobStatus.RUNNING, "Step 3/6: Reverse matching")
        match_result = match_reverse(
            pipeline_hlrs,
            hlr_labels,
            eoicd_out.requirements,
            profile=resolved_profile,
        )
    match_path = output_dir / "reverse_matches.json"
    match_path.write_text(
        match_result.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  Output: {match_path}")
    print(f"  Stats: {match_result.stats}")

    # 精化分支：仅 RPDU profile 走过滤+补采（refine runner 内部自构 block_index），
    # 后续继续走原 Step 4-6（多模型并发 + drain + degradation + 5星共识 + re_review）。
    case_block_index: dict[str, ICDBlock] | None = None
    if refine:
        print()
        print("=" * 50)
        print("Refine: 过滤无关 EoICD Block + 精确补采 + 同义词补采")
        print("=" * 50)
        job.update(JobStatus.RUNNING, "Refine: 过滤无关 EoICD Block + 补采")
        from app.v4.refine.runner import run_pipeline_refined_stage
        refine_kwargs = {}
        if reference_contexts:
            refine_kwargs["reference_contexts"] = reference_contexts
            refine_kwargs["match_texts"] = reference_match_texts
        match_result, cases = run_pipeline_refined_stage(
            eoicd_out=eoicd_out,
            hlr_labels=hlr_labels,
            match_result=match_result,
            output_dir=output_dir,
            **refine_kwargs,
        )
        match_path.write_text(  # 覆盖写过滤后的 reverse_matches.json
            match_result.model_dump_json(indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"  Output: {match_path}")
        print(f"  Stats: {match_result.stats}")
    else:
        # Build block index for case building
        eoicd_kept = [req for req in eoicd_out.requirements if should_keep(req)]
        eoicd_profiles = build_profiles(eoicd_kept)
        blocks = build_blocks(
            eoicd_profiles,
            eoicd_out.protocol_anchors,
            eoicd_out.side_pairs,
        )
        block_index: dict[str, ICDBlock] = {b.block_key: b for b in blocks}
        case_block_index = block_index

        cases = build_reverse_cases(
            match_result,
            block_index,
            reference_contexts=reference_contexts,
        )

    # 引用效果需求在进入裁判前按原始需求合并：保留 Step 2/3 按行精确匹配，
    # 但同一需求的所有引用行及其命中 EoICD Block 放进同一个裁判 Case，
    # 只产生一个覆盖性结论，不再按内部单元分别裁判后拼接。
    reference_effect = reference_units is not None and any(
        getattr(unit, "has_effect", False) for unit in reference_units
    )
    if reference_effect:
        if case_block_index is None:
            # refine 分支：用同一完整 EoICD 索引重建合并后的裁判 Case
            eoicd_kept = [
                req for req in eoicd_out.requirements if should_keep(req)
            ]
            eoicd_profiles = build_profiles(eoicd_kept)
            blocks = build_blocks(
                eoicd_profiles,
                eoicd_out.protocol_anchors,
                eoicd_out.side_pairs,
            )
            case_block_index = {b.block_key: b for b in blocks}
        analysis_units, match_result = merge_units_for_judging(
            units=reference_units,
            match_result=match_result,
        )
        merged_reference_contexts = {
            unit.unit_key: unit.reference_context
            for unit in analysis_units
            if getattr(unit, "has_effect", False) and unit.reference_context
        }
        cases = build_reverse_cases(
            match_result,
            case_block_index,
            reference_contexts=merged_reference_contexts,
        )
    else:
        analysis_units = reference_units

    attach_glossary_hits(cases, glossary_index)
    review_contexts_by_case = review_context_by_case_id(cases) or None
    glossary_case_count = sum(1 for case in cases if case.glossary_hits)
    if glossary_case_count:
        print(
            f"  Glossary hits: {glossary_case_count}/{len(cases)} case(s) "
            "carry document terminology"
        )

    clock.mark("Step 3/6: Reverse matching")
    raise_if_cancelled()
    snapshot = current_model_snapshot()
    if snapshot is not None:
        return _run_frozen_reverse_tail(
            job=job,
            hlr=hlr,
            publisher=publisher,
            subscriber=subscriber,
            output_dir=output_dir,
            resolved_profile=resolved_profile,
            eoicd_out=eoicd_out,
            hlr_out=hlr_out,
            match_result=match_result,
            cases=cases,
            analysis_units=analysis_units,
            reference_units=reference_units,
            reference_stage=reference_stage,
            reference_effect=reference_effect,
            reference_enabled=reference_enabled,
            attachment_snapshots=attachment_snapshots,
            main_snapshot=main_snapshot,
            dynamic=dynamic,
            tracker=tracker,
            clock=clock,
            review_contexts_by_case=review_contexts_by_case,
            snapshot=snapshot,
        )
    report_progress(message="Step 4/6: Multi-agent judging", stage="multi_judge", stage_index=4, stage_total=6, force_flush=True)
    # Step 4: Multi-agent judging (with degradation)
    print()
    print("=" * 50)
    print(f"Step 4/6: Multi-agent judging ({len(cases)} cases, providers={JUDGE_PROVIDERS})")
    print("=" * 50)
    job.update(JobStatus.RUNNING, "Step 4/6: Multi-agent judging")
    ctx = DegradationContext(config=DegradationConfig.from_env())
    multi_out = _judge_with_degradation(
        cases, JUDGE_PROVIDERS, ctx, profile=resolved_profile, cache=cache,
        tracker=tracker, dynamic=dynamic,
    )

    # Step 4.5: Drain timed-out judgments — late-but-valid outputs are kept
    # and replace their TIMEOUT placeholders before consensus runs.
    if ctx.drain:
        print()
        print("=" * 50)
        print(f"Step 4.5/6: Draining {len(ctx.drain)} timed-out judgments "
              f"(budget {ctx.config.drain_budget:.0f}s)")
        print("=" * 50)
        multi_out, drained_ids = _drain_and_rereview(
            multi_out, ctx, ctx.config.drain_budget
        )
        print(f"  Late results applied to {len(drained_ids)} case(s): "
              f"{sorted(drained_ids) if drained_ids else 'none'}")
    else:
        drained_ids = set()

    if drained_ids:
        backfilled = _backfill_judge_cache(
            multi_out, cases, JUDGE_PROVIDERS, resolved_profile, cache, drained_ids
        )
        if backfilled:
            print(f"  [cache] drain backfill: {backfilled} late judgment(s) written")

    multi_path = output_dir / "multi_judge_results.json"
    multi_path.write_text(
        multi_out.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  Output: {multi_path}")

    # Freeze provider set after Step 4 — used for all subsequent steps
    frozen_providers = _extract_frozen_providers(multi_out, JUDGE_PROVIDERS)
    print(f"  Frozen providers: {frozen_providers}")

    # Step 5: Review agent consensus (first pass — identifies one-star cases for re-review)
    print()
    print("=" * 50)
    print(f"Step 5/6: Review agent consensus ({len(multi_out.results)} cases)")
    print("=" * 50)
    clock.mark("Step 4/6: Multi-agent judging + drain")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 5/6: Review agent consensus")
    consensus_out = review_judgments(
        multi_out.results,
        cache=cache,
        tracker=tracker,
        dynamic=dynamic,
        reference_context_by_case_id=review_contexts_by_case,
    )
    consensus_out = _apply_degradation_review(consensus_out, ctx)
    consensus_path = output_dir / "consensus_results.json"
    consensus_data = json.loads(consensus_out.model_dump_json(indent=2, ensure_ascii=False))
    consensus_data["degradation"] = ctx.to_summary()
    consensus_path.write_text(
        json.dumps(consensus_data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"  Output: {consensus_path}")
    print(f"  Summary: {consensus_out.summary}")
    print(f"  Degradation: {consensus_data['degradation']}")

    # Step 5.5: Re-review low-confidence cases (1★/2★, ADR-004)
    print()
    print("=" * 50)
    print("Step 5.5/6: Re-review low-confidence cases (1★/2★)")
    print("=" * 50)
    clock.mark("Step 5/6: Review agent consensus")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 5.5/6: Re-review low-confidence cases")
    multi_out, re_reviewed_ids = re_review_judgments(
        multi_out=multi_out,
        consensus_out=consensus_out,
        cases=cases,
        output_dir=output_dir,
        providers=frozen_providers,
        cache=cache,
        tracker=tracker,
        dynamic=dynamic,
    )

    # Step 5.6: Re-run consensus only for re-reviewed cases
    print()
    print("=" * 50)
    print("Step 5.6/6: Re-run consensus after re-review")
    print("=" * 50)
    clock.mark("Step 5.5/6: Re-review")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 5.6/6: Re-run consensus after re-review")

    if re_reviewed_ids:
        # Partial update: re-run consensus only for re-reviewed cases。
        # 一次批量调用（内部按 case 并行）而不是逐 case 调用，避免每个 case
        # 各自建一次线程池；结果顺序与 target_ids 一致，按下标回填。
        consensus_map = {r.case_id: r for r in consensus_out.results}
        mr_map = {m.case_id: m for m in multi_out.results}
        target_ids = [cid for cid in sorted(re_reviewed_ids) if cid in mr_map]
        if target_ids:
            new_consensus = review_judgments(
                [mr_map[cid] for cid in target_ids],
                cache=cache,
                tag="consensus(5.6)",
                tracker=tracker,
                dynamic=dynamic,
                reference_context_by_case_id=review_contexts_by_case,
            )
            for case_id, cr in zip(target_ids, new_consensus.results):
                consensus_map[case_id] = cr
        all_results = list(consensus_map.values())
        new_summary = _build_summary(all_results)
        consensus_out = ConsensusOutput(
            total_cases=len(consensus_out.results),
            summary=new_summary,
            results=all_results,
        )
        # 复查改变了部分 case 的 judgments，需重新应用降级星封顶
        _apply_degradation_review(consensus_out, ctx)
        consensus_out.summary = _build_summary(consensus_out.results)
        consensus_path = output_dir / "consensus_results.json"
        consensus_data = json.loads(consensus_out.model_dump_json(indent=2, ensure_ascii=False))
        consensus_data["degradation"] = ctx.to_summary()
        consensus_path.write_text(
            json.dumps(consensus_data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"  Updated {len(re_reviewed_ids)} case(s): {sorted(re_reviewed_ids)}")
        print(f"  Summary: {consensus_out.summary}")
    else:
        print("  No cases re-reviewed, skipping consensus update")
        print(f"  Summary: {consensus_out.summary}")

    # Reference aggregation: merge all runtime units of one original
    # requirement into one logical match/case/consensus row and enforce the
    # conservative evidence gate.  No reference effect keeps legacy products.
    reference_notes = None
    if reference_effect:
        merged_stage = aggregate_reference_stage(
            units=analysis_units,
            match_result=match_result,
            cases=cases,
            multi_out=multi_out,
            consensus_out=consensus_out,
            resolution=getattr(reference_stage, "resolution", None),
            attachments=attachment_snapshots or [],
            coverage=None,
            degradation_ctx=ctx,
        )
        match_result = merged_stage.match_output
        cases = merged_stage.cases
        multi_out = merged_stage.multi_out
        consensus_out = merged_stage.consensus_out
        reference_notes = build_reference_notes(
            units=reference_units,
            resolution=getattr(reference_stage, "resolution", None),
            attachments=attachment_snapshots or [],
            coverage=merged_stage.coverage,
            merged_notes=merged_stage.reference_notes_by_req,
            main_snapshot=main_snapshot,
            bundle=getattr(reference_stage, "bundle", None),
        ) or None
        match_path = output_dir / "reverse_matches.json"
        match_path.write_text(
            match_result.model_dump_json(indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        multi_path = output_dir / "multi_judge_results.json"
        multi_path.write_text(
            multi_out.model_dump_json(indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        consensus_path = output_dir / "consensus_results.json"
        consensus_data = json.loads(
            consensus_out.model_dump_json(indent=2, ensure_ascii=False)
        )
        consensus_data["degradation"] = ctx.to_summary()
        consensus_path.write_text(
            json.dumps(consensus_data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        safe_stats = merged_stage.statistics or {}
        print(
            "  [reference] merged: "
            f"requirements={safe_stats.get('total_requirements', 0)} "
            f"cases={safe_stats.get('merged_cases', 0)} "
            f"status_counts={safe_stats.get('final_status_counts', {})}"
        )

    # Step 6: Report (uses re-reviewed multi_judge + re-computed consensus)
    print()
    print("=" * 50)
    print("Step 6/6: Generating report")
    print("=" * 50)
    clock.mark("Step 5.6/6: Re-run consensus")
    raise_if_cancelled()
    job.update(JobStatus.RUNNING, "Step 6/6: Generating report")
    # 清掉 Step 5.5 留下的 case 计数：Step 6 的 case_total 由报告润色重新定义，
    # 若本任务没有不一致条目 / 直接走 MOCK 回退，前端不应继续显示 9/9。
    report_progress(case_index=0, case_total=0, message="Step 6/6: Generating report")
    report = generate_consensus_reverse_report(
        consensus_out,
        match_output=match_result,
        reference_notes=reference_notes,
    )
    report_path = output_dir / "reverse_report.json"
    report_path.write_text(
        report.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"  Report: {report_path}")
    print(f"  Total: {report.total_cases}")
    print(f"  Summary: {report.summary}")

    # ── 人读版不一致性分析报告（只含 inconsistent 条目）──
    # 这段会为每条不一致条目发起一次 DeepSeek 润色调用；放在 token 快照之前，
    # 保证所有报告共用同一份用量口径。单条失败（模型/解析）只回退该条，
    # 不让整份报告或整个任务失败；取消（JobCancelled，BaseException）照常上抛。
    analysis_report_data = None
    if hlr.suffix.lower() == ".json":
        system_name = resolved_profile.display_name
        hlr_file_name = ""
    else:
        system_name = hlr.stem
        hlr_file_name = hlr.name
    try:
        analysis_report_data = build_analysis_report_data(
            cases=cases,
            consensus_data=consensus_data,
            match_output=match_result,
            hlr_file=hlr_file_name,
            publisher_file=publisher.name if publisher is not None else "",
            subscriber_file=subscriber.name if subscriber is not None else "",
            system_name=system_name,
            cache=cache,
            reference_notes=reference_notes,
        )
        analysis_data_path = output_dir / ANALYSIS_REPORT_DATA_FILENAME
        _write_text_atomic(
            analysis_data_path,
            analysis_report_data.model_dump_json(indent=2, ensure_ascii=False),
        )
        print(f"  Analysis report data: {analysis_data_path}")
    except Exception as exc:  # noqa: BLE001 — 新报告失败不拖垮已有交付物
        print(
            f"  [report] analysis report data build failed: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        analysis_report_data = None

    # ── Reports ──
    # 总量与分模型用量在同一把锁内取一次快照：单模型报告写各自模型用量
    # （同一 provider 的标注/裁判/共识/报告润色调用都算它的），多模型报告写
    # 任务总量。迟到 drain future 可能在本行之后继续累加；共用一次快照可保证
    # 各份文档口径一致。未启用统计（CLI）时传 None，报告不写该行。
    if getattr(job, "token_usage_tracked", False):
        token_snapshot, tokens_by_model = job.token_usage_snapshot()
    else:
        token_snapshot, tokens_by_model = None, {}

    if analysis_report_data is not None:
        try:
            print("  → 不一致性分析报告")
            generate_analysis_report(
                analysis_report_data,
                output_dir / "EoICD与SWHLR不一致问题清单.xlsx",
                total_tokens=token_snapshot,
                reference_notes=reference_notes,
            )
        except Exception as exc:  # noqa: BLE001 — 新报告失败不影响其余 5 份产物
            print(
                f"  [report] analysis xlsx generation failed: "
                f"{type(exc).__name__}: {exc}",
                file=sys.stderr,
            )

    model_display = {"deepseek": "DeepSeek", "minimax": "MiniMax", "qwen": "Qwen"}
    for model in ("deepseek", "minimax", "qwen"):
        display = model_display[model]
        print(f"  → {display} 单模型报告")
        generate_consistency_report(
            report_path,
            output_dir / f"EoICD与SWHLR单模型差异分析报告_{display}.xlsx",
            model=model,
            total_tokens=(
                tokens_by_model.get(model, 0) if token_snapshot is not None else None
            ),
            cases=cases,
            consensus_path=consensus_path,
            system_name=system_name,
            hlr_file=hlr_file_name,
            publisher_file=publisher.name if publisher is not None else "",
            subscriber_file=subscriber.name if subscriber is not None else "",
            reference_notes=reference_notes,
        )

    print("  → 多模型报告")
    gen_consensus_report(
        consensus_path,
        output_dir / "reverse_matches.json",
        output_dir / "EoICD与SWHLR多模型差异分析报告.xlsx",
        total_tokens=token_snapshot,
        cases=cases,
        system_name=system_name,
        hlr_file=hlr_file_name,
        publisher_file=publisher.name if publisher is not None else "",
        subscriber_file=subscriber.name if subscriber is not None else "",
        reference_notes=reference_notes,
    )

    print()
    print("Reverse pipeline complete.")

    clock.mark("Step 6/6: Generating report")
    report_progress(force_flush=True)
    job.update(JobStatus.COMPLETED, "Reverse pipeline complete")
    reference_summary = None
    if reference_enabled:
        # 最终判定口径以合并后的 reference_notes 为准，避免 resolution 阶段
        # 的旧计数覆盖模型权限/无匹配等最终门控结果。
        reference_summary = build_safe_reference_summary(
            {"enabled": True}, reference_notes
        )
    return PipelineResult(
        parsed_count=len(hlr_out.requirements),
        match_count=len(match_result.results),
        judged_count=len(consensus_out.results),
        report_path=str(report_path),
        # 计数在手上直接回传：runner 收尾反读同一份 JSON 只为取这两个整数，
        # 12 万条时峰值 +163~247MB（BUG-20260923-008）
        eoicd_count=eoicd_out.total_after_dedup,
        hlr_count=len(hlr_out.requirements),
        reference_summary=reference_summary,
    )
