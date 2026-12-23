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
"""

from __future__ import annotations

import json
import re
import time

from app.job_manager import raise_if_cancelled, report_progress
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
) -> AnalysisReportData:
    """Assemble (and narrate) the human-readable inconsistency report data."""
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
