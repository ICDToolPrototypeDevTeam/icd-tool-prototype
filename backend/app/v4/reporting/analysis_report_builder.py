# -*- coding: utf-8 -*-
"""Build the human-readable inconsistency report data.

The report contains **only** entries whose final consensus status is
``inconsistent``.  Each entry is written by one dedicated DeepSeek call:
the deterministic parts (HLR text, EoICD fact sheet, difference-type
fallback) come from the same structured data the judges saw, while the
narrative paragraph is produced from ``inconsistent_attributes`` plus all
provider analyses.  A failure in one narrative call never aborts the task —
that entry falls back to the factual attribute details.

The assembled ``AnalysisReportData`` is persisted as
``analysis_report_data.json`` so a later "confirmed export" phase can build a
filtered workbook without re-reading ``eoicd_requirements.json`` (deleted after
a successful reverse task).

F3-04 W3c adds an opt-in frozen-snapshot narrator path
(``build_analysis_report_data(..., snapshot=TaskModelSnapshot)``).  With
``snapshot=None`` the historical single-DeepSeek behaviour is preserved
verbatim.  With a snapshot every inconsistent entry is narrated through the
frozen ``snapshot.roles["narrator"]`` chain, real successful model attribution
and sanitised role-usage events are reported, and only strictly validated real
successes enter the new isolated narrator cache namespace.
"""

from __future__ import annotations

import copy
import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import Field

from app.job_manager import raise_if_cancelled, report_progress
from app.model_snapshot import TaskModelSnapshot
from app.v4.comparison import panel_contract as pc
from app.v4.concurrency import run_parallel_ordered
from app.v4.llm.deadline import StaticDeadline
from app.v4.llm.factory import get_llm, llm_total_budget_seconds, use_mock_llm
from app.v4.llm_cache import (
    KIND_REPORT_NARRATIVE,
    LLMCache,
    compute_key,
)
from app.v4.models import (
    AnalysisReportBlock,
    AnalysisReportData,
    AnalysisReportEntry,
    InconsistentAttribute,
    ReverseCase,
    ReverseMatchOutput,
)
from app.v4.prompts.loader import load_prompt
from app.v4.reference_integration.prompt_section import reference_context_for_case
from app.v4.reference_integration.report_view import (
    append_report_note,
    lookup_reference_note,
)

ANALYSIS_REPORT_DATA_FILENAME = "analysis_report_data.json"

# 报告只做文字整理，不参与判定；固定使用 DeepSeek（当前唯一真实 provider），
# 保证所有条目文风一致。MiniMax/Qwen 仍是 mock，不用于写作。
REPORT_NARRATIVE_PROVIDER = "deepseek"
REPORT_NARRATIVE_CONCURRENCY = 3
REPORT_NARRATIVE_PARAMS = {
    "temperature": 0.2,
    # DeepSeek 思考模式的 reasoning 计入 max_tokens；报告正文只有几百字，
    # 但复杂条目需要留足推理空间，避免被截断后触发整条回退。
    "max_tokens": 4096,
    "prompt_version": 1,
}

_MAX_ANALYSIS_CHARS = 6000
_MAX_PAYLOAD_CHARS = 24000

# 评审过程术语与模型名不得进入给人看的报告。命中即视为本次输出不可用，
# 重试一次后回退到规则文字。
_BANNED_TERMS = (
    "裁判",
    "模型",
    "provider",
    "共识",
    "星级",
    "confidence",
    "inconsistent",
    "5★",
    "三家",
    "AI ",
)

_DIFFERENCE_TYPE_NORMALIZE = {
    "单位量纲不符": "单位不符",
    "位段不符": "位偏移/位宽不符",
    "位宽不符": "位偏移/位宽不符",
    "信号语义不符": "信号语义不对应",
}

_DIFFERENCE_TYPE_BY_ATTRIBUTE = {
    "bitoffsetwithinds": "位偏移/位宽不符",
    "bitoffsetwithinmsg": "位偏移/位宽不符",
    "parametersize": "位偏移/位宽不符",
    "bitoffset": "位偏移/位宽不符",
    "dataformattype": "数据类型不符",
    "fullscalrngmin": "量程不符",
    "fullscalrngmax": "量程不符",
    "funcrngmin": "量程不符",
    "funcrngmax": "量程不符",
    "lsbres": "分辨率不符",
    "multiplier": "分辨率不符",
    "units": "单位不符",
    "codedset": "编码/状态语义不符",
    "onestate": "编码/状态语义不符",
    "zerostate": "编码/状态语义不符",
    "label": "Label 不符",
    "sdiexpected": "SDI 不符",
    "ssm": "SSM 不符",
    "direction": "方向不符",
    "period": "周期/传输约束不符",
    "transmissionintervalminimum": "周期/传输约束不符",
}


# ---------------------------------------------------------------------------
# F3-04 W3c: frozen-snapshot narrator role metadata (additive, new path only)
# ---------------------------------------------------------------------------

#: Role/stage names used by narrator role-usage events (W3a panel_contract schema).
REPORT_NARRATIVE_ROLE = "narrator"
REPORT_NARRATIVE_STAGE = "narrate"

#: Explicit, versioned cache namespace for the snapshot narrator path.  It is
#: intentionally isolated from legacy ``snapshot=None`` report narrative seeds;
#: bump on any prompt-structure / narrator-result semantic change.  ``v2`` is
#: the provider-returned-only attribution contract: configured model is audit
#: metadata, never an actual model attribution; cached provenance accepts only
#: ``returned`` or ``unknown`` real model sources.
REPORT_NARRATIVE_CACHE_NAMESPACE = "f3-04.report.narrator-role.v2"
#: Self-describing envelope schema stored inside the new-namespace payload.
REPORT_NARRATIVE_CACHE_SCHEMA = "f3-04.report.narrator-result.v2"

#: finish_reason values that mean the output was cut off and is never a success.
_TRUNCATED_FINISH_REASONS = frozenset(
    {"length", "max_tokens", "max_output_tokens", "max_output"}
)

#: Upper bound for the sanitised fallback diagnostic summary.
_MAX_NARRATOR_ERROR_CHARS = 600

#: Every cached narrator provenance mapping must carry all of these keys
#: explicitly (missing required provenance is never defaulted to a benign value).
_NARRATOR_PROVENANCE_REQUIRED_KEYS = (
    "instance_id",
    "configured_model",
    "returned_model",
    "model_source",
    "attributed_model",
    "synthetic_mock",
    "usage",
)


class NarratorContractError(ValueError):
    """Explicit error for a malformed frozen narrator role chain.

    A real :class:`TaskModelSnapshot` always carries a validated, non-empty,
    duplicate-free ``roles["narrator"]``.  This error is never replaced by an
    environment/default provider fallback.
    """


class NarratorReportEntry(AnalysisReportEntry):
    """Report entry with additive narrator attribution metadata (F3-04).

    Only produced by the ``snapshot is not None`` path.  ``narrative_source``
    keeps its existing vocabulary with snapshot meaning: ``llm`` (fresh real
    strict success), ``cache`` (validated reuse of a real success), ``fallback``
    (all narrator candidates failed; factual entry text) or ``mock`` (trusted
    mock runtime; rule-based text, no model call).  ``narrator_*`` fields
    describe the actual attributed model for ``llm``/``cache`` only; for
    ``mock`` they are a synthetic marker, never a real provider success, and
    ``fallback`` leaves them empty.
    """

    narrator_instance_id: str | None = None
    narrator_configured_model: str | None = None
    narrator_returned_model: str | None = None
    narrator_model: str | None = None
    narrator_model_source: str | None = None  # returned|unknown|synthetic|None
    narrator_mock: bool = False


class NarratorReportData(AnalysisReportData):
    """Report data with additive narrator role-usage / aggregate attribution.

    Actual model attribution is provider-returned only: a real success whose
    response lacks a valid non-conflicting ``returned_model`` has
    ``narrator_model=None`` / ``narrator_model_source="unknown"`` while
    ``narrator_configured_model`` remains frozen audit metadata and is never
    presented as actual.  ``narrative_provider`` / ``narrative_model``
    (inherited legacy fields) are populated on this path only when every real
    successful narration shares one identical, fully known returned
    ``(instance_id, attributed_model, "returned")`` attribution; mixed,
    unknown-only, fallback-only and mock results leave them empty.
    ``role_usage`` carries the JSON-safe W3a-schema events for all entries in
    entry order.  Failed candidates and synthetic mock rules never appear in
    ``narrator_actual_instances`` / ``narrator_actual_models``.
    """

    entries: list[NarratorReportEntry] = Field(default_factory=list)
    role_usage: list[dict[str, Any]] = Field(default_factory=list)
    narrator_actual_instances: list[str] = Field(default_factory=list)
    narrator_actual_models: list[str] = Field(default_factory=list)
    narrator_attribution_uniform: bool = False
    narrator_model_source: str | None = None


def build_narrator_cache_key(
    *,
    instance_id: str,
    configured_model: str,
    frozen_thinking: bool,
    system_prompt: str,
    user_prompt: str,
) -> str:
    """Return the isolated snapshot-narrator cache key for one candidate.

    Uses ``llm_cache.compute_key``'s explicit-identity format: frozen instance
    id (``provider``), frozen effective configured model, frozen thinking bool,
    complete rendered system + user prompt, explicit report params and the new
    versioned narrator namespace.  Legacy env thinking toggles are never read.
    """
    if not isinstance(frozen_thinking, bool):
        raise ValueError("frozen_thinking must be a bool")
    return compute_key(
        kind=KIND_REPORT_NARRATIVE,
        provider=instance_id,
        model=configured_model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        params=dict(REPORT_NARRATIVE_PARAMS),
        thinking=frozen_thinking,
        namespace=REPORT_NARRATIVE_CACHE_NAMESPACE,
    )


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if item is not None and str(item) != ""]


def _block_from_profile(raw: dict) -> AnalysisReportBlock:
    """Keep only the fields needed by the report (judge-serialized block)."""
    merged = raw.get("merged_attributes")
    attributes = {
        str(key): "" if value is None else str(value)
        for key, value in (merged.items() if isinstance(merged, dict) else [])
    }
    sub_signals = [
        item for item in (raw.get("sub_signals") or []) if isinstance(item, dict)
    ][:60]
    side_views = raw.get("side_views")
    return AnalysisReportBlock(
        block_key=str(raw.get("block_key") or ""),
        signal_family=str(raw.get("signal_family") or ""),
        label=str(raw.get("label") or ""),
        direction=str(raw.get("direction") or ""),
        bus_types=_string_list(raw.get("bus_types")),
        sources=_string_list(raw.get("sources")),
        words=_string_list(raw.get("words")),
        attributes=attributes,
        sub_signals=sub_signals,
        side_views=side_views if isinstance(side_views, dict) else {},
    )


def _coerce_attributes(raw_attributes: object) -> list[InconsistentAttribute]:
    result: list[InconsistentAttribute] = []
    if not isinstance(raw_attributes, list):
        return result
    for raw in raw_attributes:
        if not isinstance(raw, dict):
            continue
        result.append(
            InconsistentAttribute(
                attribute=str(raw.get("attribute") or ""),
                detail=str(raw.get("detail") or ""),
                providers=_string_list(raw.get("providers")),
                origin=str(raw.get("origin") or ""),
            )
        )
    return result


def _difference_type_from_attributes(
    attributes: list[InconsistentAttribute],
) -> str:
    labels: list[str] = []
    for attr in attributes:
        label = _DIFFERENCE_TYPE_BY_ATTRIBUTE.get(attr.attribute.strip().lower())
        if label and label not in labels:
            labels.append(label)
    if not labels:
        return "定义不符" if attributes else ""
    return "、".join(labels)


def _clean_report_text(text: str) -> str:
    """Remove review-internal wording from fallback / prompt details."""
    cleaned = text.strip()
    cleaned = cleaned.replace("EoICD Block ", "EoICD 中 ")
    cleaned = cleaned.replace(" Block ", " ")
    cleaned = cleaned.replace("SWHLR", "需求")
    cleaned = cleaned.replace("inconsistent", "不一致")
    return cleaned


def _fallback_analysis(attributes: list[InconsistentAttribute]) -> str:
    details = [
        _clean_report_text(attr.detail)
        for attr in attributes
        if attr.detail.strip()
    ]
    if details:
        return "差异点：" + "；".join(details)
    names = [attr.attribute.strip() for attr in attributes if attr.attribute.strip()]
    if names:
        return "差异点：" + "、".join(names)
    return "本条被判定为不一致，但现有分析未提取到可复述的具体属性差异，建议人工复核。"


def _judge_analyses(consensus_result: dict) -> list[str]:
    """Provider analyses as anonymous texts (provider names are stripped)."""
    analyses: list[str] = []
    model_results = consensus_result.get("model_results")
    if not isinstance(model_results, dict):
        return analyses
    for result in model_results.values():
        if not isinstance(result, dict):
            continue
        text = str(result.get("analysis") or "").strip()
        if not text:
            points = result.get("inconsistent_points") or []
            if isinstance(points, list):
                text = "；".join(str(point) for point in points if str(point).strip())
        if text:
            analyses.append(text[:_MAX_ANALYSIS_CHARS])
    return analyses[:3]


def _blocks_for_prompt(
    entry: AnalysisReportEntry,
    limit: int = 12,
) -> list[AnalysisReportBlock]:
    detail_text = " ".join(
        attr.detail for attr in entry.inconsistent_attributes if attr.detail
    )
    mentioned = [
        block
        for block in entry.blocks
        if block.block_key and block.block_key in detail_text
    ]
    mentioned_keys = {block.block_key for block in mentioned}
    ordered = mentioned + [
        block for block in entry.blocks if block.block_key not in mentioned_keys
    ]
    return ordered[:limit]


def _compact_block(block: AnalysisReportBlock) -> dict:
    data = {
        "block_key": block.block_key,
        "signal_family": block.signal_family,
        "label": block.label,
        "direction": block.direction,
        "bus_types": block.bus_types,
        "sources": block.sources,
        "words": block.words,
        "merged_attributes": block.attributes,
    }
    if block.sub_signals:
        data["sub_signals"] = block.sub_signals[:40]
    return data


def _prompt_payload(
    entry: AnalysisReportEntry,
    consensus_result: dict,
) -> dict:
    payload = {
        "hlr": {
            "id": entry.hlr_id,
            "content": entry.hlr_content,
            "rationale": "" if entry.hlr_rationale.strip().lower() == "n/a" else entry.hlr_rationale,
        },
        "eoicd_blocks": [
            _compact_block(block) for block in _blocks_for_prompt(entry)
        ],
        "inconsistent_attributes": [
            {
                "attribute": attr.attribute,
                "detail": _clean_report_text(attr.detail),
            }
            for attr in entry.inconsistent_attributes
        ],
        "judge_analyses": _judge_analyses(consensus_result),
    }

    # Keep one prompt bounded: drop the third analysis first, then truncate
    # each remaining analysis; sub-signals are the last resort.
    raw = json.dumps(payload, ensure_ascii=False)
    if len(raw) <= _MAX_PAYLOAD_CHARS:
        return payload

    analyses = payload.get("judge_analyses") or []
    if len(analyses) > 2:
        payload["judge_analyses"] = analyses[:2]
    payload["judge_analyses"] = [text[:3000] for text in payload["judge_analyses"]]
    raw = json.dumps(payload, ensure_ascii=False)
    if len(raw) <= _MAX_PAYLOAD_CHARS:
        return payload

    for block in payload.get("eoicd_blocks") or []:
        if isinstance(block.get("sub_signals"), list):
            block["sub_signals"] = block["sub_signals"][:15]
    return payload


def _parse_json_object(text: str) -> dict:
    """Extract one JSON object from a model response."""
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        value = json.loads(cleaned)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    if start < 0:
        raise ValueError("no JSON object found")
    decoder = json.JSONDecoder()
    value, _ = decoder.raw_decode(cleaned[start:])
    if not isinstance(value, dict):
        raise ValueError("JSON value is not an object")
    return value


def _validate_narrative(data: dict) -> tuple[str, str]:
    difference_type = str(data.get("difference_type") or "").strip()
    analysis = str(data.get("analysis") or "").strip()
    for old, new in _DIFFERENCE_TYPE_NORMALIZE.items():
        difference_type = difference_type.replace(old, new)
    if len(difference_type) > 60:
        difference_type = difference_type[:60]
    if len(analysis) < 30:
        raise ValueError("analysis too short")
    if len(analysis) > 4000:
        analysis = analysis[:4000].rstrip()

    combined = f"{difference_type}\n{analysis}"
    lowered = combined.lower()
    for term in _BANNED_TERMS:
        if term.lower() in lowered:
            raise ValueError(f"banned term in narrative: {term}")
    return difference_type or "定义不符", analysis


def _polish_entry(
    entry: AnalysisReportEntry,
    consensus_result: dict,
    *,
    llm,
    system_prompt: str,
    cache: LLMCache | None,
) -> tuple[str, str, str, str]:
    """Return ``(difference_type, analysis, source, error)``.

    ``source`` ∈ ``llm`` / ``cache`` / ``fallback``.  This function never
    raises for model/parse failures; only :class:`JobCancelled` (a
    ``BaseException``) is allowed through.
    """
    payload = _prompt_payload(entry, consensus_result)
    user_prompt = json.dumps(payload, ensure_ascii=False, indent=2)
    model = str(getattr(llm, "model", "") or "")

    cache_key = ""
    if cache is not None:
        cache_key = compute_key(
            kind=KIND_REPORT_NARRATIVE,
            provider=REPORT_NARRATIVE_PROVIDER,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            params=REPORT_NARRATIVE_PARAMS,
        )
        hit = cache.get(cache_key)
        if hit:
            try:
                difference_type, analysis = _validate_narrative(hit)
                return difference_type, analysis, "cache", ""
            except ValueError:
                pass

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    last_error = ""
    for attempt in range(2):
        try:
            response = llm.chat(
                messages=messages,
                temperature=REPORT_NARRATIVE_PARAMS["temperature"],
                max_tokens=REPORT_NARRATIVE_PARAMS["max_tokens"],
                deadline=StaticDeadline(
                    time.monotonic() + llm_total_budget_seconds()
                ),
            )
        except Exception as exc:  # noqa: BLE001 — 单条失败回退，不中断整份报告
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                time.sleep(0.5)
                continue
            return entry.difference_type, entry.analysis, "fallback", last_error

        try:
            data = _parse_json_object(str(response.get("content") or ""))
            difference_type, analysis = _validate_narrative(data)
        except Exception as exc:  # noqa: BLE001 — 同上
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                time.sleep(0.5)
                continue
            return entry.difference_type, entry.analysis, "fallback", last_error

        if cache is not None and cache_key:
            try:
                cache.put(
                    cache_key,
                    kind=KIND_REPORT_NARRATIVE,
                    provider=REPORT_NARRATIVE_PROVIDER,
                    model=model,
                    case_id=entry.case_id,
                    payload={
                        "difference_type": difference_type,
                        "analysis": analysis,
                    },
                    params=REPORT_NARRATIVE_PARAMS,
                )
            except Exception:  # noqa: BLE001 — 缓存是旁路，不影响报告
                pass
        return difference_type, analysis, "llm", ""

    return entry.difference_type, entry.analysis, "fallback", last_error


def _build_entry(
    consensus_result: dict,
    case: ReverseCase | None,
) -> AnalysisReportEntry:
    case_id = str(consensus_result.get("case_id") or "")
    hlr_id = ""
    content = ""
    rationale = ""
    blocks: list[AnalysisReportBlock] = []

    if case is not None:
        hlr = case.hlr_requirement or {}
        hlr_id = str(hlr.get("hlr_id") or "")
        content = str(hlr.get("content") or "")
        rationale = str(hlr.get("rationale") or "")
        blocks = [
            _block_from_profile(raw)
            for raw in (case.matched_profiles or [])
            if isinstance(raw, dict)
        ]

    attributes = _coerce_attributes(consensus_result.get("inconsistent_attributes"))
    return AnalysisReportEntry(
        case_id=case_id,
        hlr_id=hlr_id or case_id,
        hlr_content=content,
        hlr_rationale=rationale,
        difference_type=_difference_type_from_attributes(attributes),
        analysis=_fallback_analysis(attributes),
        blocks=blocks,
        inconsistent_attributes=attributes,
        narrative_source="fallback",
    )


def _build_analysis_report_data_legacy(
    *,
    cases: list[ReverseCase],
    consensus_data: dict,
    match_output: ReverseMatchOutput,
    hlr_file: str = "",
    publisher_file: str = "",
    subscriber_file: str = "",
    system_name: str = "",
    cache: LLMCache | None = None,
    reference_notes=None,
) -> AnalysisReportData:
    """Historical ``snapshot=None`` implementation (kept behaviour-identical)."""
    consensus_results = consensus_data.get("results") or []
    case_by_id = {case.case_id: case for case in cases}
    matched_rows = [
        (row_index, row)
        for row_index, row in enumerate(match_output.results or [])
        if row.match_type in ("已匹配", "待确定")
    ]

    entries_with_consensus: list[tuple[AnalysisReportEntry, dict]] = []
    note_by_entry_id: dict[int, dict] = {}
    for consensus_index, raw in enumerate(consensus_results):
        if not isinstance(raw, dict):
            continue
        if raw.get("final_coverage_status") != "inconsistent":
            continue
        case_id = str(raw.get("case_id") or "")
        case = case_by_id.get(case_id)
        entry = _build_entry(raw, case)
        entries_with_consensus.append((entry, raw))
        if reference_notes:
            context = reference_context_for_case(case)
            req_key = ""
            if isinstance(context, dict):
                req_key = str(context.get("req_key") or "")
            row_index = consensus_index
            match_row = None
            if consensus_index < len(matched_rows):
                row_index, match_row = matched_rows[consensus_index]
            if not req_key and match_row is not None:
                req_key = str(getattr(match_row, "internal_key", "") or "")
            note = lookup_reference_note(
                reference_notes,
                case_id=case_id,
                req_key=req_key,
                index=row_index,
                hlr_id=entry.hlr_id,
            )
            if note:
                note_by_entry_id[id(entry)] = note

    def _apply_reference_notes() -> None:
        for entry, _ in entries_with_consensus:
            note = note_by_entry_id.get(id(entry))
            if note:
                entry.analysis = append_report_note(entry.analysis, note)

    data = AnalysisReportData(
        system_name=system_name,
        hlr_file=hlr_file,
        publisher_file=publisher_file,
        subscriber_file=subscriber_file,
        total_hlr=match_output.total_hlr,
        inconsistent_count=len(entries_with_consensus),
        narrative_provider=REPORT_NARRATIVE_PROVIDER,
        mock=use_mock_llm(),
        entries=[entry for entry, _ in entries_with_consensus],
    )

    if not entries_with_consensus:
        print("  [report] No inconsistent entries; report will state that.")
        return data

    if data.mock:
        print(
            f"  [report] MOCK mode: {len(entries_with_consensus)} inconsistent entries "
            "use rule-based analysis text"
        )
        for entry, _ in entries_with_consensus:
            entry.narrative_source = "mock"
        _apply_reference_notes()
        return data

    try:
        llm = get_llm(REPORT_NARRATIVE_PROVIDER)
    except Exception as exc:  # noqa: BLE001 — 报告仍可生成，文字回退
        message = f"{type(exc).__name__}: {exc}"
        print(f"  [report] narrative model unavailable: {message}")
        for entry, _ in entries_with_consensus:
            entry.narrative_error = message
        _apply_reference_notes()
        return data

    data.narrative_model = str(getattr(llm, "model", "") or "")
    system_prompt = load_prompt("report_narrative")
    total = len(entries_with_consensus)
    print(
        f"  [report] Polishing {total} inconsistent entries "
        f"(provider={REPORT_NARRATIVE_PROVIDER}, workers={REPORT_NARRATIVE_CONCURRENCY})"
    )
    report_progress(
        case_index=0,
        case_total=total,
        message=f"Step 6/6: 润色不一致条目 0/{total}",
    )

    def _run(item: tuple[AnalysisReportEntry, dict]):
        entry, consensus_result = item
        raise_if_cancelled()
        return _polish_entry(
            entry,
            consensus_result,
            llm=llm,
            system_prompt=system_prompt,
            cache=cache,
        )

    completed = 0

    def _on_result(index: int, item, result) -> None:
        nonlocal completed
        entry, _ = item
        difference_type, analysis, source, error = result
        entry.difference_type = difference_type
        entry.analysis = analysis
        entry.narrative_source = source
        entry.narrative_error = error
        completed += 1
        print(f"  [report] {completed}/{total} {entry.hlr_id} {source}")
        report_progress(
            case_index=completed,
            case_total=total,
            message=f"Step 6/6: 润色不一致条目 {completed}/{total}",
        )
        raise_if_cancelled()

    run_parallel_ordered(
        entries_with_consensus,
        _run,
        max_workers=REPORT_NARRATIVE_CONCURRENCY,
        thread_name_prefix="report-narrative",
        on_result=_on_result,
    )

    # Reference notes are deterministic and appended after narrative polish so
    # the model can neither rewrite nor drop them.
    _apply_reference_notes()
    report_progress(
        case_index=total,
        case_total=total,
        message="Step 6/6: 生成报告",
    )
    return data


# ---------------------------------------------------------------------------
# F3-04 W3c: frozen-snapshot narrator path
# ---------------------------------------------------------------------------


def _resolve_narrator_chain(snapshot: TaskModelSnapshot) -> tuple[str, ...]:
    """Return the validated ordered narrator chain from a frozen snapshot.

    Never falls back to the legacy ``"deepseek"`` provider or environment
    configuration: a malformed/missing chain is an explicit contract error.
    """
    roles = getattr(snapshot, "roles", None)
    if not isinstance(roles, Mapping) or "narrator" not in roles:
        raise NarratorContractError("snapshot.roles['narrator'] is required for report narration")
    raw = roles["narrator"]
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise NarratorContractError("snapshot.roles['narrator'] must be an ordered sequence of model ids")
    chain = tuple(raw)
    if not chain:
        raise NarratorContractError("snapshot.roles['narrator'] must not be empty")
    for item in chain:
        if not isinstance(item, str) or not item.strip():
            raise NarratorContractError("snapshot.roles['narrator'] entries must be non-empty strings")
    if len(set(chain)) != len(chain):
        raise NarratorContractError("snapshot.roles['narrator'] must not contain duplicates")
    return chain


def _snapshot_configured_model(snapshot: TaskModelSnapshot, instance_id: str) -> str:
    """Frozen configured/effective model for audit; never a secret or endpoint."""
    try:
        selected = snapshot.models[instance_id]
        model = getattr(selected, "model", "")
        return model if isinstance(model, str) else ""
    except Exception:  # noqa: BLE001 — audit fallback only
        return ""


def _strict_validate_narrative_fields(
    data: Mapping,
) -> tuple[tuple[str, str] | None, str]:
    """Validate parsed narrator JSON fields; returns ``((type, text), code)``.

    Reuses the existing substantive validator :func:`_validate_narrative`
    unchanged.  Additionally requires the JSON ``analysis`` field to actually
    be a string (the legacy helper coerces arbitrary values via ``str``) and a
    present/non-null ``difference_type`` to be a string.  On failure the first
    element is ``None`` and the second is a stable, secret-free failure code.
    """
    if not isinstance(data, Mapping):
        return None, "invalid_json_object"
    raw_analysis = data.get("analysis")
    if not isinstance(raw_analysis, str):
        return None, "invalid_analysis_type"
    raw_difference_type = data.get("difference_type")
    if raw_difference_type is not None and not isinstance(raw_difference_type, str):
        return None, "invalid_difference_type"
    try:
        difference_type, analysis = _validate_narrative(dict(data))
    except ValueError as exc:
        message = str(exc)
        if message == "analysis too short":
            return None, "analysis_too_short"
        if message.startswith("banned term"):
            return None, "banned_term"
        return None, "invalid_narrative"
    except Exception:  # noqa: BLE001 — malformed cached/model shapes are failures, never success
        return None, "invalid_narrative"
    return (difference_type, analysis), ""


def _strict_validate_narrative_content(
    content: Any,
    finish_reason: Any,
) -> tuple[tuple[str, str] | None, str]:
    """Strictly parse + validate one real narrator response's content."""
    if (
        isinstance(finish_reason, str)
        and finish_reason.strip().lower() in _TRUNCATED_FINISH_REASONS
    ):
        return None, "truncated_output"
    if not isinstance(content, str):
        return None, "invalid_content_type"
    if not content.strip():
        return None, "empty_content"
    try:
        parsed = _parse_json_object(content)
    except Exception:  # noqa: BLE001 — bad/empty/truncated JSON is a failed attempt
        return None, "json_parse_error"
    return _strict_validate_narrative_fields(parsed)


def _attribution_from_narrator_provenance(
    provenance: Any,
    *,
    instance_id: str,
    configured_model: str,
) -> pc.ModelAttribution | None:
    """Re-validate cached narrator attribution; never trust stored metadata blindly."""
    if not isinstance(provenance, Mapping):
        return None
    # R3c: required provenance keys must be explicitly present; absent keys are
    # never defaulted (e.g. missing synthetic_mock must not become False and
    # missing usage must not become {}).
    if any(key not in provenance for key in _NARRATOR_PROVENANCE_REQUIRED_KEYS):
        return None
    if provenance["instance_id"] != instance_id:
        return None
    if provenance["configured_model"] != configured_model:
        return None
    source = provenance["model_source"]
    attributed = provenance["attributed_model"]
    usage_raw = provenance["usage"]
    if not isinstance(usage_raw, Mapping):
        return None
    try:
        usage = json.loads(
            json.dumps(dict(usage_raw), ensure_ascii=False, allow_nan=False)
        )
    except (TypeError, ValueError):
        return None
    if not isinstance(usage, dict):
        return None
    # Strict bool identity: only a present literal False marker is cacheable;
    # absent/None/0/strings are rejected before this point or here.
    if provenance["synthetic_mock"] is not False:
        return None
    if source == "returned":
        # Delegate provider-returned string validation to the finalized shared
        # helper (non-empty trimmed str, no control chars, <=256 chars).  A real
        # literal "mock" stays real; synthetic provenance is never cacheable.
        raw_returned = provenance["returned_model"]
        if not isinstance(raw_returned, str):
            return None
        checked = pc.attribute_chat_response(
            {
                "returned_model": raw_returned,
                "returned_model_conflict": False,
                "usage": usage,
            },
            instance_id=instance_id,
            configured_model=configured_model,
            mock=False,
        )
        if checked.model_source != "returned" or checked.synthetic_mock:
            return None
        if attributed != checked.attributed_model or checked.returned_model != checked.attributed_model:
            return None
        returned = checked.returned_model
        model_source = "returned"
        attributed_model = checked.attributed_model
    elif source == "unknown":
        # Missing/invalid/no-declaration provenance and returned_model_conflict
        # both mean the actual model is unknown.  Configured is audit-only and
        # is NEVER an accepted actual attribution (old configured fallback is
        # rejected as a miss).
        if provenance["returned_model"] is not None or attributed is not None:
            return None
        returned = None
        model_source = "unknown"
        attributed_model = None
    else:
        return None
    return pc.ModelAttribution(
        instance_id=instance_id,
        configured_model=configured_model,
        returned_model=returned,
        model_source=model_source,
        attributed_model=attributed_model,
        synthetic_mock=False,
        usage=usage,
    )


def _read_narrator_cache(
    cache,
    key: str,
    *,
    instance_id: str,
    configured_model: str,
    thinking: bool,
    case_id: str,
) -> tuple[str, str, pc.ModelAttribution] | None:
    """Return ``(difference_type, analysis, attribution)`` for a valid hit.

    Any read error, malformed shape, wrong schema/namespace/identity/case,
    non-real/synthetic provenance or narrative failing strict re-validation is
    a miss (``None``), never a success and never a recorded model failure.
    """
    try:
        cached = cache.get(key)
    except Exception:  # noqa: BLE001 — cache read errors are always a miss
        return None
    if not isinstance(cached, Mapping):
        return None
    try:
        if cached.get("schema") != REPORT_NARRATIVE_CACHE_SCHEMA:
            return None
        if cached.get("namespace") != REPORT_NARRATIVE_CACHE_NAMESPACE:
            return None
        if cached.get("case_id") != case_id:
            return None
        identity = cached.get("identity")
        if not isinstance(identity, Mapping):
            return None
        if identity.get("instance_id") != instance_id:
            return None
        if identity.get("configured_model") != configured_model:
            return None
        stored_thinking = identity.get("thinking")
        if not isinstance(stored_thinking, bool) or stored_thinking is not thinking:
            return None
        attribution = _attribution_from_narrator_provenance(
            cached.get("provenance"),
            instance_id=instance_id,
            configured_model=configured_model,
        )
        if attribution is None:
            return None
        result = cached.get("result")
        if not isinstance(result, Mapping):
            return None
        validated, _code = _strict_validate_narrative_fields(result)
        if validated is None:
            return None
        difference_type, analysis = validated
        return difference_type, analysis, attribution
    except Exception:  # noqa: BLE001 — malformed cache payload is a miss, never a crash
        return None


def _format_narrator_failure_summary(
    failures: list[tuple[str, str, str, str]],
) -> str:
    """Build a sanitised, bounded, actionable fallback diagnostic.

    Only frozen instance ids, canonical failure categories, safe failure-type
    codes and stages are included.  Raw exception messages, endpoints, keys,
    bindings and model output are never copied here.
    """
    parts = [
        f"{instance_id}={category}/{failure_type}@{stage}"
        for instance_id, category, failure_type, stage in failures
    ]
    text = "narrator role failed: " + "; ".join(parts)
    if len(text) > _MAX_NARRATOR_ERROR_CHARS:
        text = text[:_MAX_NARRATOR_ERROR_CHARS].rstrip()
    return text


@dataclass
class _NarratorOutcome:
    difference_type: str
    analysis: str
    source: str  # "llm" (fresh real success) | "cache" | "fallback"
    error: str = ""
    attribution: pc.ModelAttribution | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


def _current_job_chat_cancel_token():
    """Return a sanctioned cooperative ``CancelToken`` for the current Job.

    The token is the public externally-backed ``CancelToken(event=...)`` form
    wrapping the real bound ``Job.cancel_event`` (raw ``Event.set()`` /
    ``request_cancel()`` are reflected immediately).  Real clients receive it
    as ``cancel=`` so in-flight transports can abort cooperatively.  Returns
    ``None`` when no Job is bound (CLI/legacy tests), preserving the historical
    call shape; cancellation checkpoints around every call still apply.
    """
    try:
        from app.job_log import current_job

        job = current_job()
        if job is None:
            return None
        event = getattr(job, "cancel_event", None)
        if event is None:
            return None
        from app.v4.orchestration.cancellation import CancelToken

        return CancelToken(event=event)
    except Exception:  # noqa: BLE001 — cancellation checkpoints still guard the call
        return None


def _narrate_entry_from_snapshot(
    entry: NarratorReportEntry,
    consensus_result: dict,
    *,
    snapshot: TaskModelSnapshot,
    narrator_chain: tuple[str, ...],
    cache,
    system_prompt: str,
) -> _NarratorOutcome:
    """Narrate one entry via the frozen narrator chain (one attempt/candidate).

    Each candidate is resolved to its own frozen binding and bound client.
    A candidate succeeds only after a real response passes the existing JSON
    parse + narrative validation strictly; any ordinary binding/client/parse/
    validation failure moves to the next candidate.  ``JobCancelled`` and any
    other ``BaseException`` propagate.  Cancellation requested while a call is
    in flight wins over any late success: no late text is accepted, cached or
    settled (success or fallback).  When every candidate fails the factual
    entry text is returned with ``source="fallback"`` and no attribution.
    """
    payload = _prompt_payload(entry, consensus_result)
    user_prompt = json.dumps(payload, ensure_ascii=False, indent=2)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    event_case_id = entry.case_id or None
    events: list[dict[str, Any]] = []
    failures: list[tuple[str, str, str, str]] = []
    attempt_counter = 0
    chat_cancel = _current_job_chat_cancel_token()

    for candidate_index, instance_id in enumerate(narrator_chain, 1):
        raise_if_cancelled()
        # ---- resolve this candidate's frozen process-local binding --------
        try:
            binding = snapshot.resolve_client(instance_id)
            configured_model = str(getattr(binding, "model", "") or "")
            frozen_thinking = bool(getattr(binding, "thinking", False))
        except Exception as exc:  # noqa: BLE001 — binding/config failure is a candidate failure
            category, failure_type = pc.classify_role_failure(exc)
            attempt_counter += 1
            events.append(
                pc.build_role_usage_event(
                    role=REPORT_NARRATIVE_ROLE,
                    stage=REPORT_NARRATIVE_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="llm",
                    instance_id=instance_id,
                    configured_model=_snapshot_configured_model(snapshot, instance_id),
                    case_id=event_case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category=category,
                    failure_type=failure_type,
                    failure_stage="call",
                )
            )
            failures.append((instance_id, category, failure_type, "call"))
            continue

        # ---- isolated new-namespace cache lookup for this identity ---------
        key = ""
        if cache is not None:
            key = build_narrator_cache_key(
                instance_id=instance_id,
                configured_model=configured_model,
                frozen_thinking=frozen_thinking,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
            hit = _read_narrator_cache(
                cache,
                key,
                instance_id=instance_id,
                configured_model=configured_model,
                thinking=frozen_thinking,
                case_id=entry.case_id,
            )
            if hit is not None:
                difference_type, analysis, attribution = hit
                # Cancellation observed while reading/validating the cache entry
                # wins over the hit: never emit a cache success settlement or
                # return an entry after cancellation.
                raise_if_cancelled()
                events.append(
                    pc.build_role_usage_event(
                        role=REPORT_NARRATIVE_ROLE,
                        stage=REPORT_NARRATIVE_STAGE,
                        event=pc.EVENT_SETTLEMENT,
                        outcome=pc.OUTCOME_SUCCEEDED,
                        source="cache",
                        attribution=attribution,
                        case_id=event_case_id,
                    )
                )
                raise_if_cancelled()
                return _NarratorOutcome(
                    difference_type=difference_type,
                    analysis=analysis,
                    source="cache",
                    error="",
                    attribution=attribution,
                    events=events,
                )

        # Cancellation may have been requested during cache lookup/validation:
        # do not start a new model call after it was observed.
        raise_if_cancelled()

        # ---- one real attempt on this candidate ---------------------------
        attempt_counter += 1
        chat_kwargs: dict[str, Any] = {
            "messages": messages,
            "temperature": REPORT_NARRATIVE_PARAMS["temperature"],
            "max_tokens": REPORT_NARRATIVE_PARAMS["max_tokens"],
            "deadline": StaticDeadline(time.monotonic() + llm_total_budget_seconds()),
        }
        if chat_cancel is not None:
            # Cooperative cancel token for real transports (CLI/unbound keeps
            # the historical call shape with cancel defaulting to None).
            chat_kwargs["cancel"] = chat_cancel
        try:
            llm = get_llm(instance_id, binding=binding)
            response = llm.chat(**chat_kwargs)
        except Exception as exc:  # noqa: BLE001 — JobCancelled/CallCancelled are BaseException and propagate
            category, failure_type = pc.classify_role_failure(exc)
            events.append(
                pc.build_role_usage_event(
                    role=REPORT_NARRATIVE_ROLE,
                    stage=REPORT_NARRATIVE_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="llm",
                    instance_id=instance_id,
                    configured_model=configured_model,
                    case_id=event_case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category=category,
                    failure_type=failure_type,
                    failure_stage="call",
                )
            )
            failures.append((instance_id, category, failure_type, "call"))
            continue

        # Cancellation requested while the call was in flight wins over any
        # late reply (valid or otherwise): check immediately after chat returns
        # and outside except Exception so JobCancelled/CallCancelled propagate.
        raise_if_cancelled()

        if not isinstance(response, Mapping):
            events.append(
                pc.build_role_usage_event(
                    role=REPORT_NARRATIVE_ROLE,
                    stage=REPORT_NARRATIVE_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="llm",
                    instance_id=instance_id,
                    configured_model=configured_model,
                    case_id=event_case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category="invalid_output",
                    failure_type="invalid_response_shape",
                    failure_stage="validation",
                )
            )
            failures.append((instance_id, "invalid_output", "invalid_response_shape", "validation"))
            continue

        # Real transport response: truthful provenance.  ``mock=False`` always:
        # rule-based mock never reaches this branch and synthetic replies are
        # possible only through the trusted mock runtime flag.
        attribution = pc.attribute_chat_response(
            response,
            instance_id=instance_id,
            configured_model=configured_model,
            mock=False,
        )
        validated, error_code = _strict_validate_narrative_content(
            response.get("content"), response.get("finish_reason")
        )
        if validated is None:
            events.append(
                pc.build_role_usage_event(
                    role=REPORT_NARRATIVE_ROLE,
                    stage=REPORT_NARRATIVE_STAGE,
                    event=pc.EVENT_ATTEMPT,
                    outcome=pc.OUTCOME_FAILED,
                    source="llm",
                    instance_id=instance_id,
                    configured_model=configured_model,
                    attribution=attribution,
                    case_id=event_case_id,
                    attempt=attempt_counter,
                    candidate_index=candidate_index,
                    failure_category="invalid_output",
                    failure_type=error_code or "invalid_output",
                    failure_stage="validation",
                )
            )
            failures.append((instance_id, "invalid_output", error_code or "invalid_output", "validation"))
            continue

        difference_type, analysis = validated
        # Cancellation may have been requested while parsing/validating the
        # late response: never build a success attribution/event, write cache
        # or settle as success after cancellation was observed.
        raise_if_cancelled()
        events.append(
            pc.build_role_usage_event(
                role=REPORT_NARRATIVE_ROLE,
                stage=REPORT_NARRATIVE_STAGE,
                event=pc.EVENT_ATTEMPT,
                outcome=pc.OUTCOME_SUCCEEDED,
                source="llm",
                attribution=attribution,
                case_id=event_case_id,
                attempt=attempt_counter,
                candidate_index=candidate_index,
            )
        )
        # Only a real, strictly validated fresh success is cacheable.  The
        # cache is a side channel: a write error cannot convert this genuine
        # success into a failure nor fabricate one from a failed attempt.
        if cache is not None and key:
            # Cancellation wins before any cache side effect.
            raise_if_cancelled()
            envelope = {
                "schema": REPORT_NARRATIVE_CACHE_SCHEMA,
                "namespace": REPORT_NARRATIVE_CACHE_NAMESPACE,
                "case_id": entry.case_id,
                "identity": {
                    "instance_id": instance_id,
                    "configured_model": configured_model,
                    "thinking": frozen_thinking,
                },
                "provenance": attribution.to_dict(),
                "result": {
                    "difference_type": difference_type,
                    "analysis": analysis,
                },
            }
            try:
                cache.put(
                    key,
                    kind=KIND_REPORT_NARRATIVE,
                    provider=instance_id,
                    model=configured_model,
                    case_id=entry.case_id,
                    payload=envelope,
                    params=dict(REPORT_NARRATIVE_PARAMS),
                )
            except Exception:  # noqa: BLE001 — cache writes are optional; the real success stands
                pass
            # If cancellation was requested while the side-channel write ran,
            # do not report a late success settlement.
            raise_if_cancelled()
        # Cancellation wins before a success settlement / returned outcome.
        raise_if_cancelled()
        events.append(
            pc.build_role_usage_event(
                role=REPORT_NARRATIVE_ROLE,
                stage=REPORT_NARRATIVE_STAGE,
                event=pc.EVENT_SETTLEMENT,
                outcome=pc.OUTCOME_SUCCEEDED,
                source="llm",
                attribution=attribution,
                case_id=event_case_id,
            )
        )
        raise_if_cancelled()
        return _NarratorOutcome(
            difference_type=difference_type,
            analysis=analysis,
            source="llm",
            error="",
            attribution=attribution,
            events=events,
        )

    # Every narrator candidate failed: factual fallback, no model success claim.
    # Cancellation requested during the final failed call/binding attempt wins
    # over the terminal fallback: no fallback settlement is emitted/returned.
    raise_if_cancelled()
    events.append(
        pc.build_role_usage_event(
            role=REPORT_NARRATIVE_ROLE,
            stage=REPORT_NARRATIVE_STAGE,
            event=pc.EVENT_SETTLEMENT,
            outcome=pc.OUTCOME_FAILED,
            source="fallback",
            case_id=event_case_id,
            failure_type="all_candidates_failed",
        )
    )
    raise_if_cancelled()
    return _NarratorOutcome(
        difference_type=entry.difference_type,
        analysis=entry.analysis,
        source="fallback",
        error=_format_narrator_failure_summary(failures),
        attribution=None,
        events=events,
    )


def _apply_narrator_outcome_to_entry(
    entry: NarratorReportEntry, outcome: _NarratorOutcome
) -> None:
    entry.difference_type = outcome.difference_type
    entry.analysis = outcome.analysis
    entry.narrative_source = outcome.source
    entry.narrative_error = outcome.error
    attribution = outcome.attribution
    if (
        attribution is None
        or outcome.source not in ("llm", "cache")
        or attribution.synthetic_mock
    ):
        entry.narrator_instance_id = None
        entry.narrator_configured_model = None
        entry.narrator_returned_model = None
        entry.narrator_model = None
        entry.narrator_model_source = None
        entry.narrator_mock = False
        return
    entry.narrator_instance_id = attribution.instance_id
    entry.narrator_configured_model = attribution.configured_model
    entry.narrator_returned_model = attribution.returned_model
    entry.narrator_model = attribution.attributed_model
    entry.narrator_model_source = attribution.model_source
    entry.narrator_mock = attribution.synthetic_mock


def _aggregate_narrator_outcomes(
    data: NarratorReportData,
    outcomes: list[_NarratorOutcome],
) -> None:
    """Populate aggregate attribution from actual real successes only."""
    role_usage: list[dict[str, Any]] = []
    success_attributes: list[pc.ModelAttribution] = []
    for outcome in outcomes:
        role_usage.extend(copy.deepcopy(event) for event in outcome.events)
        attribution = outcome.attribution
        if (
            outcome.source in ("llm", "cache")
            and attribution is not None
            and not attribution.synthetic_mock
            and attribution.model_source in ("returned", "unknown")
        ):
            success_attributes.append(attribution)

    actual_instances: list[str] = []
    actual_models: list[str] = []
    for attribution in success_attributes:
        if attribution.instance_id not in actual_instances:
            actual_instances.append(attribution.instance_id)
        if attribution.attributed_model and attribution.attributed_model not in actual_models:
            actual_models.append(attribution.attributed_model)

    leading = success_attributes[0] if success_attributes else None
    uniform = (
        leading is not None
        and bool(leading.attributed_model)
        and leading.model_source == "returned"
        and all(
            attribution.instance_id == leading.instance_id
            and attribution.attributed_model == leading.attributed_model
            and attribution.model_source == "returned"
            for attribution in success_attributes
        )
    )
    data.role_usage = role_usage
    data.narrator_actual_instances = actual_instances
    data.narrator_actual_models = actual_models
    data.narrator_attribution_uniform = uniform
    if uniform and leading is not None:
        data.narrative_provider = leading.instance_id
        data.narrative_model = leading.attributed_model or ""
        data.narrator_model_source = leading.model_source
    else:
        data.narrative_provider = ""
        data.narrative_model = ""
        data.narrator_model_source = None


def _build_analysis_report_data_with_snapshot(
    *,
    cases: list[ReverseCase],
    consensus_data: dict,
    match_output: ReverseMatchOutput,
    hlr_file: str = "",
    publisher_file: str = "",
    subscriber_file: str = "",
    system_name: str = "",
    cache: LLMCache | None = None,
    reference_notes=None,
    snapshot: TaskModelSnapshot,
) -> NarratorReportData:
    """Snapshot narrator path: ordered role chain, honest attribution, new cache."""
    narrator_chain = _resolve_narrator_chain(snapshot)
    mock_runtime = bool(use_mock_llm())
    consensus_results = consensus_data.get("results") or []
    case_by_id = {case.case_id: case for case in cases}
    matched_rows = [
        (row_index, row)
        for row_index, row in enumerate(match_output.results or [])
        if row.match_type in ("已匹配", "待确定")
    ]

    entries_with_consensus: list[tuple[NarratorReportEntry, dict]] = []
    note_by_entry_id: dict[int, dict] = {}
    for consensus_index, raw in enumerate(consensus_results):
        if not isinstance(raw, dict):
            continue
        if raw.get("final_coverage_status") != "inconsistent":
            continue
        case_id = str(raw.get("case_id") or "")
        case = case_by_id.get(case_id)
        base_entry = _build_entry(raw, case)
        entry = NarratorReportEntry.model_validate(base_entry.model_dump())
        entries_with_consensus.append((entry, raw))
        if reference_notes:
            context = reference_context_for_case(case)
            req_key = ""
            if isinstance(context, dict):
                req_key = str(context.get("req_key") or "")
            row_index = consensus_index
            match_row = None
            if consensus_index < len(matched_rows):
                row_index, match_row = matched_rows[consensus_index]
            if not req_key and match_row is not None:
                req_key = str(getattr(match_row, "internal_key", "") or "")
            note = lookup_reference_note(
                reference_notes,
                case_id=case_id,
                req_key=req_key,
                index=row_index,
                hlr_id=entry.hlr_id,
            )
            if note:
                note_by_entry_id[id(entry)] = note

    def _apply_reference_notes() -> None:
        for entry, _ in entries_with_consensus:
            note = note_by_entry_id.get(id(entry))
            if note:
                entry.analysis = append_report_note(entry.analysis, note)

    data = NarratorReportData(
        system_name=system_name,
        hlr_file=hlr_file,
        publisher_file=publisher_file,
        subscriber_file=subscriber_file,
        total_hlr=match_output.total_hlr,
        inconsistent_count=len(entries_with_consensus),
        narrative_provider="",
        narrative_model="",
        mock=mock_runtime,
        entries=[entry for entry, _ in entries_with_consensus],
    )

    if not entries_with_consensus:
        print("  [report] No inconsistent entries; report will state that.")
        _apply_reference_notes()
        return data

    if mock_runtime:
        # Trusted runtime mock: rule-based text only.  No model/binding/cache is
        # touched and the rule text is explicitly marked synthetic/non-real.
        print(
            f"  [report] MOCK mode: {len(entries_with_consensus)} inconsistent entries "
            "use rule-based analysis text"
        )
        for entry, _ in entries_with_consensus:
            entry.narrative_source = "mock"
            entry.narrator_mock = True
            entry.narrator_model = "mock"
            entry.narrator_model_source = "synthetic"
        _apply_reference_notes()
        return data

    system_prompt = load_prompt("report_narrative")
    total = len(entries_with_consensus)
    print(
        f"  [report] Polishing {total} inconsistent entries "
        f"(role={REPORT_NARRATIVE_ROLE}, candidates={len(narrator_chain)}, "
        f"workers={REPORT_NARRATIVE_CONCURRENCY})"
    )
    report_progress(
        case_index=0,
        case_total=total,
        message=f"Step 6/6: 润色不一致条目 0/{total}",
    )

    def _run(item: tuple[NarratorReportEntry, dict]):
        entry, consensus_result = item
        raise_if_cancelled()
        return _narrate_entry_from_snapshot(
            entry,
            consensus_result,
            snapshot=snapshot,
            narrator_chain=narrator_chain,
            cache=cache,
            system_prompt=system_prompt,
        )

    completed = 0

    def _on_result(index: int, item, result: _NarratorOutcome) -> None:
        nonlocal completed
        entry, _ = item
        _apply_narrator_outcome_to_entry(entry, result)
        completed += 1
        print(f"  [report] {completed}/{total} {entry.hlr_id} {entry.narrative_source}")
        report_progress(
            case_index=completed,
            case_total=total,
            message=f"Step 6/6: 润色不一致条目 {completed}/{total}",
        )
        raise_if_cancelled()

    outcomes = run_parallel_ordered(
        entries_with_consensus,
        _run,
        max_workers=REPORT_NARRATIVE_CONCURRENCY,
        thread_name_prefix="report-narrative",
        on_result=_on_result,
    )
    _aggregate_narrator_outcomes(data, outcomes)

    # Deterministic reference notes are appended after all narration/fallback/
    # cache paths so no model or cache entry can rewrite or drop them.
    _apply_reference_notes()
    report_progress(
        case_index=total,
        case_total=total,
        message="Step 6/6: 生成报告",
    )
    return data


def build_analysis_report_data(
    *,
    cases: list[ReverseCase],
    consensus_data: dict,
    match_output: ReverseMatchOutput,
    hlr_file: str = "",
    publisher_file: str = "",
    subscriber_file: str = "",
    system_name: str = "",
    cache: LLMCache | None = None,
    reference_notes=None,
    snapshot: TaskModelSnapshot | None = None,
) -> AnalysisReportData:
    """Assemble (and narrate) the human-readable inconsistency report data.

    ``snapshot=None`` preserves the historical legacy report implementation
    byte-for-byte (single DeepSeek narrative provider, legacy cache keys and
    base ``AnalysisReportData`` serialization).  Passing a frozen
    :class:`TaskModelSnapshot` selects the F3-04 narrator role-chain path and
    returns an additive :class:`NarratorReportData` (entries are
    :class:`NarratorReportEntry`).
    """
    if snapshot is None:
        return _build_analysis_report_data_legacy(
            cases=cases,
            consensus_data=consensus_data,
            match_output=match_output,
            hlr_file=hlr_file,
            publisher_file=publisher_file,
            subscriber_file=subscriber_file,
            system_name=system_name,
            cache=cache,
            reference_notes=reference_notes,
        )
    return _build_analysis_report_data_with_snapshot(
        cases=cases,
        consensus_data=consensus_data,
        match_output=match_output,
        hlr_file=hlr_file,
        publisher_file=publisher_file,
        subscriber_file=subscriber_file,
        system_name=system_name,
        cache=cache,
        reference_notes=reference_notes,
        snapshot=snapshot,
    )
