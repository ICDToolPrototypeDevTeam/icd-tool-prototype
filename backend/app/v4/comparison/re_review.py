# -*- coding: utf-8 -*-
"""One-star re-review: Step 7.5 of the V4 pipeline.

Reviews the cases that the consensus step (Step 8) flagged with low
confidence (``star_rating in {1, 2}`` in the 5-star system, ADR-004;
previously ``star_rating == 1`` in the 3-star system) by re-querying each
of the three judging providers with a peer-aware prompt: each provider
sees its own previous judgment labeled as "Judgment A" and the other two
as "Judgment B" / "Judgment C", then reconsiders the case and outputs a
fresh structured JSON.

The re-reviewed judgments replace the originals in the
``MultiJudgeResult.judgments`` dict; the original judgments are preserved
under ``re_review_results.json`` (one entry per re-reviewed case) for
auditability. The updated ``MultiJudgeOutput`` is also written back to
``multi_judge_results.json`` so downstream steps (report generation) see
the post-review state.
"""

from __future__ import annotations

import concurrent.futures
import json
import sys
import time
from concurrent.futures import FIRST_COMPLETED, Future
from functools import partial
from pathlib import Path

import requests

from app.v4.comparison.semantic_judge import (
    _append_bit_assembly_derivation,
    _append_bit_range_derivation,
    _append_sdi_layout_note,
    _append_side_views,
    _extract_json,
    _http_error_type,
)
from app.v4.comparison.ssm_knowledge import append_ssm_knowledge
from app.v4.reference_integration.prompt_section import (
    reference_context_for_case,
    render_reference_prompt_section,
)
from app.v4.matching.glossary_index import append_glossary_section
from app.v4.config import JUDGE_PROVIDERS
from app.v4.concurrency import DynamicConcurrency, run_parallel_ordered
from app.v4.degradation.budget import CaseBudget
from app.v4.degradation.config import DegradationConfig
from app.v4.degradation.concurrency import (
    _get_drain_executor,
    _submit_with_gate,
)
from app.v4.degradation.fallback import classify_exception, make_error_judgment
from app.job_manager import report_progress
from app.v4.llm import get_llm
from app.v4.llm.deadline import Deadline
from app.v4.llm.streaming import (
    StreamAborted,
    StreamHTTPError,
    StreamInterrupted,
)
from app.v4.llm_cache import KIND_RE_REVIEW, compute_key, resolve_model
from app.v4.models import (
    ConsensusOutput,
    MultiJudgeOutput,
    MultiJudgeResult,
    ReverseCase,
)
from app.v4.prompts import load_prompt

# 调用参数指纹：既用于实际调用，也编入缓存 key（llm_cache.compute_key）。
RE_REVIEW_PARAMS = {"temperature": 0.1, "max_tokens": 8192}


# ============================================================
# 1. Identify low-confidence cases (5-star system, ADR-004)
# ============================================================


def _resolve_low_confidence_case_ids(
    consensus_out: ConsensusOutput | None,
    output_dir: Path,
) -> set[str]:
    """Return the set of case_id values whose star_rating is 1 or 2.

    5 星体系（ADR-004）：触发条件从 1★ 扩展到 ≤2★。peer-aware 复查给
    1★（三方分歧/仅单源/全部失效）一个升到 2★ 的机会，给 2★（多数共识·关键异议）
    一个升到 3★ 的机会。

    Uses ``consensus_out`` when provided; otherwise reads
    ``output_dir / "consensus_results.json"`` if it exists. Returns an
    empty set when neither source yields any low-confidence cases.
    """
    if consensus_out is not None:
        return {r.case_id for r in consensus_out.results if r.star_rating in (1, 2)}

    consensus_path = output_dir / "consensus_results.json"
    if not consensus_path.exists():
        return set()

    try:
        data = json.loads(consensus_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()

    return {
        r["case_id"]
        for r in data.get("results", [])
        if isinstance(r, dict) and r.get("star_rating") in (1, 2)
    }


# ============================================================
# 2. Build the per-provider user prompt
# ============================================================


def _build_re_review_user_prompt(
    case: ReverseCase,
    my_judgment: dict,
    other_judgments: list[dict],
) -> str:
    """Serialize a ReverseCase with three peer judgments for the re-review LLM.

    Structure: HLR (system intent) → ICD Block (benchmark evidence) → Judgment A
    (self) → Judgment B / C (peers) → reflection prompts.
    """
    parts: list[str] = []
    hlr = case.hlr_requirement

    # ── HLR (implementation to check) ──
    parts.append("## 软件高层需求 (SWHLR)")
    parts.append(f"- ID: {hlr.get('hlr_id', 'N/A')}")
    parts.append(f"- 内容: {hlr.get('content', 'N/A')}")
    if hlr.get("rationale"):
        parts.append(f"- 基本原理: {hlr.get('rationale', '')}")
    _append_bit_assembly_derivation(
        parts, hlr.get('content', ''), case.matched_profiles
    )
    _append_bit_range_derivation(parts, hlr.get('content', ''))
    append_ssm_knowledge(
        parts, hlr.get('content', ''), case.matched_profiles
    )
    append_glossary_section(parts, case.glossary_hits)
    parts.append("")

    # ── ICD Block (benchmark) ──
    if case.matched_profiles:
        parts.append("## EoICD 信号块（基准定义）")
        for i, blk in enumerate(case.matched_profiles, 1):
            parts.append(f"### EoICD Block {i}: {blk.get('signal_family', 'N/A')}")
            merged = blk.get("merged_attributes", {}) or {}
            label = blk.get("label") or merged.get("Label", "N/A")
            direction = (
                blk.get("direction")
                or merged.get("方向", merged.get("Direction", "N/A"))
            )
            parts.append(f"- Label号: {label}")
            parts.append(f"- 方向: {direction}")
            sources = blk.get("sources") or []
            if sources:
                parts.append(f"- 数据来源表: {', '.join(sources)}")
            words = blk.get("words") or []
            if words:
                parts.append(f"- 所属 A429 word: {', '.join(words)}")
            parts.append(f"- 数据类型: {merged.get('DataFormatType', 'N/A')}")
            parts.append(
                f"- Bit 偏移/宽度: {merged.get('BitOffsetWithinDS', 'N/A')}"
                f"/{merged.get('ParameterSize', 'N/A')}"
            )
            parts.append(
                f"- 取值范围: {merged.get('FullScaleRngMin', 'N/A')}"
                f"~{merged.get('FullScaleRngMax', 'N/A')}"
            )
            parts.append(f"- 单位: {merged.get('Units', 'N/A')}")

            # 分侧原始定义：初判 prompt 已给出，复查必须同样可见，否则
            # 复查模型会把合并值误当成单侧定义而翻转结论。
            _append_side_views(parts, blk.get("side_views") or [])

            # 状态/编码与子信号明细：初判时裁判能看到 OneState/ZeroState，
            # 复查 prompt 原先只列 Label/方向/类型/位/范围/单位，导致复查
            # 模型在缺少状态定义的情况下重判（如把 有效/无效 判成不一致）。
            sub_signals = blk.get("sub_signals", []) or []
            if sub_signals:
                parts.append(
                    "- 上述数据类型/位偏移/宽度/取值范围/单位为信号级公共属性"
                    "（Block 内合并参考值），针对某个子信号的声明以子信号明细为准。"
                )
                parts.append("- 字内子信号明细:")
                for ss in sub_signals:
                    details = []
                    if ss.get("coded_set"):
                        details.append(f"CodedSet={ss['coded_set']}")
                    if (
                        ss.get("one_state") is not None
                        or ss.get("zero_state") is not None
                    ):
                        details.append(
                            f"OneState={ss.get('one_state', '—')} / "
                            f"ZeroState={ss.get('zero_state', '—')}"
                        )
                    detail_suffix = f"（{'；'.join(details)}）" if details else ""
                    parts.append(
                        f"  - {ss.get('dp_name', '?')}: "
                        f"bit{ss.get('bit_offset', '?')}, "
                        f"{ss.get('size', '?')}bit, "
                        f"{ss.get('dtype', '?')}{detail_suffix}"
                    )
            for attr in ("OneState", "ZeroState", "CodedSet", "SDIExpected"):
                if attr in merged:
                    parts.append(f"- {attr}: {merged.get(attr)}")

            # 同 word 协议字段（初判 prompt 已给出，复查也必须看到，否则
            # 复查模型会因缺少 SDI/LABEL 位布局而把 SDI 位判成缺失）。
            proto_fields = blk.get("word_protocol_fields", []) or []
            if proto_fields:
                parts.append("- 同 word 协议字段（EoICD 位偏移锚点，仅作比对上下文）:")
                for pf in proto_fields:
                    name = pf.get("name", "?")
                    attrs = pf.get("attrs", {}) or {}
                    parts.append(
                        f"  - {name}: "
                        + ", ".join(f"{k} = {v}" for k, v in attrs.items())
                    )
            _append_sdi_layout_note(parts, merged, proto_fields)
            parts.append("")
    else:
        parts.append("## EoICD 信号块")
        parts.append("（无匹配信号）")
        parts.append("")

    # ── Judgment A (self) and B / C (peers) ──
    parts.append("## 复查规则")
    parts.append("")
    parts.append(
        "**你是判断 A**：你之前的判断是 "
        f"{my_judgment.get('coverage_status', 'N/A')}，"
        f"分析：{my_judgment.get('analysis', 'N/A')}"
    )
    parts.append("")
    for i, oj in enumerate(other_judgments, 1):
        label = "B" if i == 1 else "C"
        parts.append(
            f"**判断 {label}**：{oj.get('coverage_status', 'N/A')}，"
            f"分析：{oj.get('analysis', 'N/A')}"
        )
        parts.append("")

    # ── Reflection guidance (generic, no agent-specific failure analysis) ──
    parts.append("## 反思引导")
    parts.append(
        "- 反思你之前的判断：是否存在对 SWHLR 属性的误解？是否忽略了 EoICD 中的某些关键定义？"
    )
    parts.append("- 判断 B 和 C 的分析中，是否有你没有考虑到的关键证据？")
    parts.append("- 三个判断识别的差异点分别是什么？核心分歧在哪里？")
    parts.append("")
    parts.append("请重新评估并输出 JSON。")

    prompt = "\n".join(parts)
    section = render_reference_prompt_section(reference_context_for_case(case))
    if section:
        return prompt + "\n\n" + section
    return prompt


# ============================================================
# 3. Per-provider re-review LLM call
# ============================================================


def _re_review_error(agent_name: str, error_type: str, message: str) -> dict:
    return {
        "agent_name": agent_name,
        "coverage_status": "error",
        "difference_type": "",
        "missing_points": [],
        "inconsistent_points": [],
        "analysis": f"[{error_type}] {message}",
        "suggested_action": "",
        "confidence": 0.0,
        "raw_response": "",
        "error_type": error_type,
    }


def _call_re_review_api(
    llm,
    system_prompt: str,
    user_prompt: str,
    agent_name: str,
    *,
    budget: Deadline | None = None,
    json_max_retries: int = 1,
) -> dict:
    """Call the re-review LLM and return a fresh judgment dict.

    Transport retries live in ``chat_with_retry``; this layer retries only
    invalid JSON. On terminal failure the returned dict is marked with
    ``coverage_status == "error"`` and carries ``error_type`` so the caller
    can still write it back without breaking the overall flow.
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    for attempt in range(json_max_retries + 1):
        try:
            response = llm.chat(
                messages=messages, deadline=budget, **RE_REVIEW_PARAMS
            )
        except StreamHTTPError as exc:
            return _re_review_error(
                agent_name, _http_error_type(exc.status_code), str(exc)
            )
        except StreamAborted as exc:
            return _re_review_error(agent_name, "STREAM_ABORTED", str(exc))
        except StreamInterrupted as exc:
            return _re_review_error(agent_name, exc.error_type, str(exc))
        except requests.Timeout as exc:
            return _re_review_error(agent_name, "TIMEOUT", str(exc))
        except requests.RequestException as exc:
            return _re_review_error(agent_name, "NETWORK", str(exc))
        except Exception as exc:  # noqa: BLE001 — broad on purpose: re-review
            # is best-effort per provider; we never want one bad provider to
            # abort the whole re-review loop.
            return _re_review_error(agent_name, "UNKNOWN", str(exc))

        try:
            content = _extract_json(response["content"])
            data = json.loads(content)
        except (
            json.JSONDecodeError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
        ) as exc:
            if response.get("finish_reason") == "length":
                return _re_review_error(
                    agent_name,
                    "TRUNCATED",
                    f"finish_reason=length: {exc}",
                )
            if attempt < json_max_retries and (
                budget is None or not budget.hard_expired()
            ):
                time.sleep(1.0)
                continue
            return _re_review_error(
                agent_name, "BAD_OUTPUT", f"JSON parse error: {exc}"
            )

        return {
            "agent_name": agent_name,
            "coverage_status": data.get("coverage_status", "needs_review"),
            "difference_type": data.get("difference_type", "需确认"),
            "missing_points": data.get("missing_points", []) or [],
            "inconsistent_points": data.get("inconsistent_points", []) or [],
            "analysis": data.get("analysis", ""),
            "suggested_action": data.get("suggested_action", ""),
            "confidence": float(data.get("confidence", 0.5)),
            "raw_response": "",
            "error_type": "",
        }

    # Unreachable in practice — the loop above returns on every path — but
    # kept for type-checker happiness.
    return _re_review_error(agent_name, "UNKNOWN", "Max retries exceeded")


def _make_re_review_prompt(
    case: ReverseCase,
    original_judgments: dict[str, dict],
    provider: str,
) -> str:
    """构造某 provider 的复查 user prompt。

    查缓存与实际调用共用这一条构造路径：一旦两处各自拼接，key 就会与真正
    发给模型的载荷漂移，缓存要么永不命中、要么命中错误结果。
    """
    my_judgment = original_judgments.get(provider, {}) or {}
    other_judgments = [
        j for p, j in original_judgments.items() if p != provider
    ]
    return _build_re_review_user_prompt(
        case=case,
        my_judgment=my_judgment,
        other_judgments=other_judgments,
    )


def _call_one_re_review(
    case: ReverseCase,
    original_judgments: dict[str, dict],
    provider: str,
    system_prompt: str,
    deadline: Deadline | None = None,
) -> dict:
    """Sync wrapper for one provider's re-review call.

    Thread-pool-friendly: pure function over its inputs, no shared mutable
    state. The caller (re_review_judgments) submits this via _submit_with_gate
    so concurrent invocations of the same provider LLM client are safe.
    """
    user_prompt = _make_re_review_prompt(case, original_judgments, provider)
    llm = get_llm(provider)
    return _call_re_review_api(
        llm=llm,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        agent_name=provider,
        budget=deadline,
    )


# ============================================================
# 4. Top-level entry point
# ============================================================


def re_review_judgments(
    multi_out: MultiJudgeOutput,
    consensus_out: ConsensusOutput | None,
    cases: list[ReverseCase],
    output_dir: Path,
    providers: list[str] | None = None,
    cache=None,
    tracker=None,
    dynamic: DynamicConcurrency | None = None,
) -> tuple[MultiJudgeOutput, set[str]]:
    """Re-review every low-confidence (1★/2★) case with each judging provider.

    5 星体系（ADR-004 v3 fusion）：触发条件从 star_rating == 1 扩展到
    star_rating ∈ {1, 2}。peer-aware 复查给 1★ 一个升 2★ 的机会，
    给 2★（多数共识但有关键异议）一个升 3★ 的机会。

    For each case in ``consensus_out`` (or ``output_dir /
    consensus_results.json``) with ``star_rating in {1, 2}``, query every
    provider in ``providers`` (default :data:`JUDGE_PROVIDERS`) with a
    peer-aware user prompt and replace that provider's entry in the
    case's ``judgments`` dict. Original judgments are preserved under
    ``output_dir / re_review_results.json``; the updated
    ``MultiJudgeOutput`` is also written to
    ``output_dir / multi_judge_results.json``.

    Returns the updated ``multi_out`` (the same object passed in, mutated
    in place) so callers can chain it with downstream steps.

    A no-op when no low-confidence cases are present.
    """
    if providers is None:
        providers = JUDGE_PROVIDERS

    low_confidence_ids = _resolve_low_confidence_case_ids(consensus_out, output_dir)
    if not low_confidence_ids:
        return multi_out, set()

    # 当 multi_out=None 时从 output_dir 加载
    if multi_out is None:
        multi_path = output_dir / "multi_judge_results.json"
        if multi_path.exists():
            multi_data = json.loads(multi_path.read_text(encoding="utf-8"))
            multi_out = MultiJudgeOutput(**multi_data)

    case_map: dict[str, ReverseCase] = {c.case_id: c for c in cases}
    mjr_map: dict[str, MultiJudgeResult] = {r.case_id: r for r in multi_out.results}

    system_prompt = load_prompt("re_review")

    # case 维度并行：同一任务同一时刻只处于一个阶段，峰值只取决于
    # case_concurrency。每个 case 内部仍沿用「每 provider 一个 future + 共享
    # inflight 信号量」的既有背压，因此并发 case 共享同一份预算。
    cfg = DegradationConfig.from_env()
    # ADR-012：Celery 模式下使用全局公平分配的动态额度；inline / CLI 仍用 env。
    workers = (
        max(1, int(dynamic.max_workers))
        if dynamic is not None
        else max(1, int(cfg.case_concurrency))
    )
    ordered_ids = sorted(low_confidence_ids)
    case_total = len(ordered_ids)
    completed = 0

    def _re_review_one(case_id: str) -> dict | None:
        mjr = mjr_map.get(case_id)
        case = case_map.get(case_id)
        if mjr is None or case is None:
            # Nothing to re-review — likely a stale consensus entry. Skip
            # silently so a partial pipeline state does not break the run.
            return None

        original_judgments: dict[str, dict] = dict(mjr.judgments or {})

        # Re-query every provider (or the subset that has a recorded
        # judgment in this case). A provider missing from
        # ``original_judgments`` is skipped — it was never part of this
        # case's panel. Providers whose original judgment errored are
        # also skipped — their error status is meaningful and should not
        # be overwritten.
        active_providers: list[str] = [
            p for p in providers
            if p in original_judgments
            and (original_judgments.get(p, {}) or {}).get("coverage_status") != "error"
        ]

        # 先查缓存：命中的 provider 不占 executor / gate 名额，直接落位；
        # key 与真正发给模型的载荷同源（_make_re_review_prompt）。
        hit: dict[str, dict] = {}
        keys: dict[str, str] = {}
        models: dict[str, str] = {}
        if cache is not None:
            for p in active_providers:
                models[p] = resolve_model(p)
                keys[p] = compute_key(
                    kind=KIND_RE_REVIEW,
                    provider=p,
                    model=models[p],
                    system_prompt=system_prompt,
                    user_prompt=_make_re_review_prompt(case, original_judgments, p),
                    params=RE_REVIEW_PARAMS,
                )
                cached = cache.get(keys[p])
                if cached is not None:
                    hit[p] = cached
        miss = [p for p in active_providers if p not in hit]

        if tracker is not None:
            tracker.add(reused=len(hit), rerun=len(miss))

        # Per-case parallel submit (ADR-perf: re-review 3 provider wall
        # time dropped from sum → max). Reuses the Step 4 executor +
        # inflight semaphore so concurrent re-review tasks share the same
        # backpressure gate as multi-agent.
        futures: dict[Future, str] = {}
        # Per-case budget: re-review has no drain, so hard == wait — a worker
        # that outlives the case self-stops instead of running unattended.
        now = time.monotonic()
        budget = CaseBudget(
            start=now,
            wait_deadline=now + cfg.case_total_timeout,
            hard_deadline=now + cfg.case_total_timeout,
        )
        if miss:
            executor = _get_drain_executor()
            call = partial(_call_one_re_review, deadline=budget)
            futures = {
                _submit_with_gate(
                    executor,
                    call,
                    case,
                    original_judgments,
                    p,
                    system_prompt,
                ): p
                for p in miss
            }

        # Fixed ceiling per case (no adaptive "wait for 2 valid then
        # extra" — re-review needs every provider's fresh judgment to
        # replace the original, so timeout should force-quit stragglers
        # rather than hold the case hostage).
        deadline = budget.wait_deadline
        # dict(original_judgments) 已含全部 provider 键，后续赋值只覆盖不改序
        new_judgments: dict[str, dict] = dict(original_judgments)
        for p, j in hit.items():
            nj = dict(j)
            nj["agent_name"] = p
            new_judgments[p] = nj

        pending = set(futures.keys())
        ok_count = timeout_count = error_count = 0
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timeout_count = len(pending)
                for f in pending:
                    p = futures[f]
                    new_judgments[p] = make_error_judgment(
                        p, "re-review timeout", "TIMEOUT"
                    )
                break
            done, pending = concurrent.futures.wait(
                pending, timeout=remaining, return_when=FIRST_COMPLETED
            )
            for f in done:
                p = futures[f]
                try:
                    nj = f.result()
                except Exception as exc:  # noqa: BLE001 — broad on purpose
                    error_count += 1
                    new_judgments[p] = make_error_judgment(
                        p, f"re-review error: {exc}", classify_exception(exc)
                    )
                else:
                    if not isinstance(nj, dict) or nj.get("coverage_status") == "error":
                        error_count += 1
                    else:
                        ok_count += 1
                    # Always stamp the provider name explicitly — guards
                    # against an LLM echoing a different ``agent_name``.
                    nj["agent_name"] = p
                    new_judgments[p] = nj
                    if cache is not None and nj.get("coverage_status") != "error":
                        cache.put(
                            keys[p],
                            kind=KIND_RE_REVIEW,
                            provider=p,
                            model=models[p],
                            case_id=case_id,
                            payload=nj,
                            params=RE_REVIEW_PARAMS,
                        )

        mjr.judgments = new_judgments

        cache_note = f" (hit={len(hit)}/{len(active_providers)})" if hit else ""
        print(
            f"  [re-review] {case_id}: attempted={len(futures)} "
            f"ok={ok_count} timeout={timeout_count} error={error_count}"
            f"{cache_note}",
            file=sys.stderr,
        )
        return {
            "case_id": case_id,
            "original_judgments": original_judgments,
            "re_review_judgments": new_judgments,
        }

    def _on_re_reviewed(_pos: int, _case_id: str, _entry: dict | None) -> None:
        # 进度按「已完成 case 数」上报；回调在主线程执行，串行/并行语义一致。
        nonlocal completed
        completed += 1
        report_progress(case_index=completed, case_total=case_total)

    entries = run_parallel_ordered(
        ordered_ids,
        _re_review_one,
        max_workers=workers,
        thread_name_prefix="re-review-case",
        on_result=_on_re_reviewed,
        limit_provider=dynamic.limit_provider if dynamic else None,
        acquire_lease=dynamic.acquire_lease if dynamic else None,
        release_lease=dynamic.release_lease if dynamic else None,
    )
    # 结果已按输入顺序归位，meta 顺序与 sorted(low_confidence_ids) 一致
    re_review_meta = [entry for entry in entries if entry is not None]
    re_reviewed_count = len(re_review_meta)

    if re_reviewed_count == 0:
        # No actionable cases — write nothing and leave files untouched.
        return multi_out, set()

    # Persist audit trail.
    re_review_path = output_dir / "re_review_results.json"
    re_review_path.write_text(
        json.dumps(
            {
                "total_low_confidence_cases": len(low_confidence_ids),
                "re_reviewed_cases": re_reviewed_count,
                "results": re_review_meta,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Persist updated multi-judge output so downstream steps see the
    # post-review state.
    multi_path = output_dir / "multi_judge_results.json"
    multi_path.write_text(
        multi_out.model_dump_json(indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    re_reviewed_ids = {entry["case_id"] for entry in re_review_meta}
    return multi_out, re_reviewed_ids