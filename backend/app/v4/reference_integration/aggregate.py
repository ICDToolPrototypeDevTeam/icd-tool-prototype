# -*- coding: utf-8 -*-
"""Conservative evidence gate and per-requirement aggregation for B-P0-5.

The reverse pipeline runs Steps 2–5.6 per analysis unit (internal stable keys).
This module merges all units of one original requirement into one logical
case / match row / consensus row, enforces the §5.6 gate so unverified gaps can
never be hidden by a consensus vote, and recomputes safe statistics.

No ``report`` content is read here; ``final_analysis`` and notes only use the
model view, coverage ledger and safe reason codes.  Read-only
``judge.explicit`` / ``judge.inherited`` evidence is merged only into those
channels and never into ``model.*``, gaps, status or coverage.  Unit
``reference_conflicts`` are merged into the requirement-level consensus result
(and stripped together with inconsistent attributes when report display is
restricted).

F3-04 W3b: when the frozen W3a authoritative metadata is present on the
multi-judge and consensus inputs, aggregation projects only the actually
adopted live judges of each unit, applies the head-count caps from that
authoritative actual K (never from candidates, ``multi_out.providers``, dict
keys or failures) and preserves the authoritative projection on the merged
outputs.  Legacy inputs without those markers keep the historical behavior
exactly, including its provider-survivor cap counting.  Multi-unit composite
requirement rows use the ordered union of the units' actual adopted judges
and explicit R3a composite provenance (``attempt_id=None``, ``decision="merged"``,
``aggregate_sources=[{case_id, attempt_id}, ...]`` with the real source rows
only; never a borrowed or synthesized attempt id); when that union exceeds the
frozen per-case target the aggregation is refused explicitly instead of
truncating adopted votes.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any

from app.v4.comparison import panel_contract as pc
from app.v4.degradation.config import DegradationConfig
from app.v4.models import (
    ConsensusOutput,
    ConsensusResult,
    FieldDisagreement,
    HLRCoverageResult,
    InconsistentAttribute,
    MultiJudgeOutput,
    MultiJudgeResult,
    ReverseCase,
    ReverseMatchOutput,
)
from app.v4.reference_integration.gap_semantics import (
    PROVENANCE_CODES_KEY,
    PROVENANCE_KEY,
    PROVENANCE_ONLY_KEY,
    is_provenance_only_missing,
    provenance_entries,
)
from app.v4.reference_integration.inherited_judge import merge_judge_entries
from app.v4.reference_integration.prompt_section import (
    reference_context_for_case,
    render_reference_gap_summary,
)
from app.v4.reference_integration.reference_verdict import merge_reference_conflicts
from app.v4.reference_integration.resolution import ReferenceAdapterError


@dataclass
class MergedReferenceStage:
    match_output: ReverseMatchOutput
    cases: list[ReverseCase]
    multi_out: MultiJudgeOutput
    consensus_out: ConsensusOutput
    reference_notes_by_req: dict[str, dict]
    coverage: dict[str, dict]
    statistics: dict


_REASON_RANK = {
    "CONFIRMED_DIFFERENCE": 0,
    "CONFLICT": 10,
    "MISSING": 20,
    "AMBIGUOUS": 30,
    "UNSUPPORTED": 40,
    "PARTIAL": 50,
    "MODEL_DISALLOWED": 60,
    "MISSING_ROWS": 70,
    "DUPLICATE_ROWS": 71,
    "DUPLICATE_ROW_KEY": 72,
    "OUT_OF_SCOPE_ROWS": 73,
    "UNCONFIRMED": 80,
    "UNRESOLVED": 90,
    "MODEL_ERROR": 95,
    "UNIT_ERROR": 96,
    "UNMATCHED_UNIT": 97,
    "UNIT_NEEDS_REVIEW": 98,
    "CONSERVATIVE_REVIEW": 99,
    "DEGRADED": 100,
}

_COVERAGE_COUNTER_KEYS = (
    "expected_rows",
    "processed_rows",
    "unmatched_rows",
    "pending_rows",
    "duplicate_rows",
    "duplicate_row_keys",
    "out_of_scope_rows",
)

_AGREEMENT_RANK = {
    "no_consensus": 0,
    "single_source": 1,
    "split": 2,
    "majority": 3,
    "full": 4,
}


def _norm_status(status: Any) -> str:
    raw = str(status if status is not None else "").strip()
    lower = raw.lower()
    if lower in {"covered", "已覆盖", "一致"}:
        return "covered"
    if lower in {"inconsistent", "不一致"}:
        return "inconsistent"
    if lower in {"needs_review", "待确认", "需确认", "待确定", "partial"}:
        return "needs_review"
    if lower in {"error", "失败"}:
        return "error"
    if lower in {"无匹配", "unmatched"}:
        return "unmatched"
    return "needs_review"


def _safe_code(code: Any) -> str:
    text = str(code if code is not None else "").strip().upper()
    if text and all(ch.isalnum() or ch == "_" for ch in text):
        return text[:48]
    return "UNKNOWN"


def _sort_reasons(reasons: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in reasons:
        code = _safe_code(raw)
        if code not in seen:
            seen.add(code)
            cleaned.append(code)
    cleaned.sort(key=lambda item: (_REASON_RANK.get(item, 95), item))
    return cleaned


def _coverage_reasons(coverage: Any) -> list[str]:
    if not isinstance(coverage, dict):
        return []
    reasons: list[str] = []
    raw_codes = coverage.get("gap_codes")
    if isinstance(raw_codes, list):
        reasons.extend(_safe_code(code) for code in raw_codes)
    if coverage.get("complete") is False and not reasons:
        reasons.append("MISSING_ROWS")
    return reasons


def _coverage_state_reasons(coverage_state: Any) -> list[str]:
    if not isinstance(coverage_state, dict) or not coverage_state:
        return []
    if (
        "complete" in coverage_state
        or "gap_codes" in coverage_state
        or any(key in coverage_state for key in _COVERAGE_COUNTER_KEYS)
    ):
        return _coverage_reasons(coverage_state)
    reasons: list[str] = []
    for value in coverage_state.values():
        if isinstance(value, dict):
            reasons.extend(_coverage_reasons(value))
    return reasons


def _context_blocking_reasons(context: Any) -> list[str]:
    if not isinstance(context, dict):
        return []
    reasons: list[str] = []
    model = context.get("model")
    if isinstance(model, dict):
        raw_gaps = model.get("gaps")
        if isinstance(raw_gaps, list):
            for gap in raw_gaps:
                if not isinstance(gap, dict):
                    continue
                role = str(gap.get("role") or "").strip().lower()
                if role not in {"normative", "coverage"}:
                    continue
                code = gap.get("code")
                if code:
                    reasons.append(_safe_code(code))
    status = str(context.get("status") or "").strip().lower()
    if status in {"missing", "partial"} and is_provenance_only_missing(context):
        pass
    elif status in {"conflict", "missing", "ambiguous", "unsupported"}:
        reasons.append(status.upper())
    elif status == "partial":
        reasons.append("PARTIAL")
    if context.get("critical_unresolved") is True:
        reasons.append("UNRESOLVED")
    reasons.extend(_coverage_reasons(context.get("coverage")))
    return reasons


def _gate(
    unit_statuses: list[str] | None,
    unit_contexts: list[dict] | None,
    coverage_state: Any,
) -> tuple[str, list[str]]:
    statuses = [_norm_status(status) for status in (unit_statuses or [])]
    reasons: list[str] = []
    has_inconsistent = False
    for status in statuses:
        if status == "inconsistent":
            has_inconsistent = True
        elif status == "covered":
            continue
        elif status == "unmatched":
            reasons.append("UNMATCHED_UNIT")
        elif status == "error":
            reasons.append("UNIT_ERROR")
        else:
            reasons.append("UNIT_NEEDS_REVIEW")
    for context in unit_contexts or []:
        reasons.extend(_context_blocking_reasons(context))
    reasons.extend(_coverage_state_reasons(coverage_state))
    uniq = _sort_reasons(reasons)

    if has_inconsistent:
        ordered = ["CONFIRMED_DIFFERENCE"] + [
            r for r in uniq if r != "CONFIRMED_DIFFERENCE"
        ]
        return "inconsistent", ordered
    if not statuses:
        return "needs_review", uniq or ["UNIT_NEEDS_REVIEW"]
    if all(status == "covered" for status in statuses) and not uniq:
        return "covered", []
    return "needs_review", uniq or ["CONSERVATIVE_REVIEW"]


def merge_final_status(
    unit_statuses: list[str],
    unit_contexts: list[dict],
    coverage_state: Any,
) -> tuple[str, list[str]]:
    """Pure §5.6 final-status gate."""
    return _gate(unit_statuses, unit_contexts, coverage_state)


def merge_provider_status(
    unit_statuses: list[str],
    unit_contexts: list[dict],
    coverage_state: Any,
) -> tuple[str, list[str]]:
    """Pure single-provider merged gate (same rules as final gate)."""
    return _gate(unit_statuses, unit_contexts, coverage_state)


# ---------------------------------------------------------------------------
# Small merging helpers
# ---------------------------------------------------------------------------


def _dedup_dicts(entries: Any) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    if not isinstance(entries, list):
        return result
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            result.append(copy.deepcopy(entry))
    return result


def _dedup_gaps(entries: Any) -> list[dict]:
    result: list[dict] = []
    seen: set[tuple[str, str]] = set()
    if not isinstance(entries, list):
        return result
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        code = _safe_code(entry.get("code"))
        role = str(entry.get("role") or "normative").strip().lower()
        pair = (code, role)
        if pair not in seen:
            seen.add(pair)
            result.append({"code": code, "role": role})
    result.sort(key=lambda g: (_REASON_RANK.get(g["code"], 95), g["role"]))
    return result


def _dedup_strings(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        text = value.strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _union_keys(values: list[Any]) -> list[str]:
    return _dedup_strings([v for value in values if isinstance(value, list) for v in value])


def _merge_match_evidence(evidences: list[dict], merged_type: str) -> dict:
    merged: dict = {}
    for evidence in evidences:
        if not isinstance(evidence, dict):
            continue
        if not merged:
            merged = copy.deepcopy(evidence)
        if isinstance(evidence.get("hlr_labels"), list):
            merged["hlr_labels"] = _union_keys([
                merged.get("hlr_labels") or [],
                evidence.get("hlr_labels") or [],
            ])
        if isinstance(evidence.get("top_scores"), list):
            existing = (
                merged.get("top_scores")
                if isinstance(merged.get("top_scores"), list)
                else []
            )
            seen = {
                ts.get("block_key")
                for ts in existing
                if isinstance(ts, dict)
            }
            for item in evidence["top_scores"]:
                if isinstance(item, dict) and item.get("block_key") not in seen:
                    existing.append(copy.deepcopy(item))
                    seen.add(item.get("block_key"))
            merged["top_scores"] = existing
        if "recovered_block_count" in evidence:
            try:
                merged["recovered_block_count"] = int(
                    merged.get("recovered_block_count", 0) or 0
                ) + int(evidence.get("recovered_block_count", 0) or 0)
            except (TypeError, ValueError):
                pass
    merged["match_type"] = merged_type
    return merged


def _merge_matched_profiles(profiles: list[dict]) -> list[dict]:
    merged: list[dict] = []
    seen: set[str] = set()
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        key = str(profile.get("block_key") or "")
        identity = key or json.dumps(profile, ensure_ascii=False, sort_keys=True, default=str)
        if identity in seen:
            continue
        seen.add(identity)
        merged.append(copy.deepcopy(profile))
    return merged


def _merge_glossary_hits(hits: list[dict]) -> list[dict]:
    return _dedup_dicts([h for h in hits if isinstance(h, dict)])


def _merge_ledger(ledgers: list[dict], unmatched_present: bool) -> dict:
    totals = {key: 0 for key in _COVERAGE_COUNTER_KEYS}
    gap_codes: list[str] = []
    valid = [l for l in ledgers if isinstance(l, dict)]
    unique: list[dict] = []
    seen_ledgers: set[str] = set()
    for ledger in valid:
        identity = json.dumps(ledger, ensure_ascii=False, sort_keys=True, default=str)
        if identity in seen_ledgers:
            continue
        seen_ledgers.add(identity)
        unique.append(ledger)
    for ledger in unique:
        for key in _COVERAGE_COUNTER_KEYS:
            value = ledger.get(key, 0)
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] += max(0, value)
        raw_codes = ledger.get("gap_codes")
        if isinstance(raw_codes, list):
            gap_codes.extend(_safe_code(code) for code in raw_codes)
    if unmatched_present:
        gap_codes.append("UNMATCHED_UNIT")
    complete = bool(valid) and len(valid) == len(ledgers) and all(
        ledger.get("complete") is True for ledger in valid
    ) and not unmatched_present
    return {
        "expected_rows": totals["expected_rows"],
        "processed_rows": totals["processed_rows"],
        "unmatched_rows": totals["unmatched_rows"],
        "pending_rows": totals["pending_rows"],
        "duplicate_rows": totals["duplicate_rows"],
        "duplicate_row_keys": totals["duplicate_row_keys"],
        "out_of_scope_rows": totals["out_of_scope_rows"],
        "complete": complete,
        "gap_codes": sorted(set(gap_codes)),
    }


_REPORT_DISALLOWED_ANALYSIS = (
    "引用依据受报告展示权限限制，模型生成的说明已隐藏（REPORT_DISALLOWED），需人工确认。"
)


def _has_report_disallowed(contexts: list[dict]) -> bool:
    for context in contexts:
        if not isinstance(context, dict):
            continue
        report = context.get("report")
        if not isinstance(report, dict):
            continue
        for gap in report.get("gaps") or []:
            if (
                isinstance(gap, dict)
                and str(gap.get("code") or "").strip().upper() == "REPORT_DISALLOWED"
            ):
                return True
    return False


def _merge_reference_context(
    req_key: str,
    contexts: list[dict],
    ledger: dict,
    extra_gap_codes: list[str],
) -> dict:
    if (
        len(contexts) == 1
        and isinstance(contexts[0], dict)
        and contexts[0]
        and not extra_gap_codes
        and contexts[0].get("coverage") == ledger
    ):
        fast_context = copy.deepcopy(contexts[0])
        # The single-context fast path must normalise the read-only judge
        # channel exactly like the multi-context merge below: stable
        # first-seen de-duplication, deep copies only, and no judge key when
        # no dict entry survives.  All other fields stay untouched.
        merged_judge = merge_judge_entries(contexts)
        if merged_judge:
            fast_context["judge"] = merged_judge
        else:
            fast_context.pop("judge", None)
        return fast_context
    normative: list[dict] = []
    auxiliary: list[dict] = []
    gaps: list[dict] = []
    provenance: list[dict] = []
    provenance_only = True
    has_context = False
    critical = False
    statuses: list[str] = []
    for context in contexts:
        if not isinstance(context, dict):
            continue
        has_context = True
        statuses.append(str(context.get("status") or "none").strip().lower())
        if context.get("critical_unresolved") is True:
            critical = True
        entries = provenance_entries(context)
        provenance.extend(entries)
        if (
            not entries
            or not is_provenance_only_missing(context)
            or _context_blocking_reasons(context)
        ):
            provenance_only = False
        model = context.get("model")
        if isinstance(model, dict):
            normative.extend(model.get("normative") or [])
            auxiliary.extend(model.get("auxiliary") or [])
            gaps.extend(model.get("gaps") or [])
    status_priority = (
        "conflict", "missing", "ambiguous", "unsupported", "partial", "none", "resolved",
    )
    status = "none"
    for candidate in status_priority:
        if candidate in statuses:
            status = candidate
            break
    if statuses and all(s == "resolved" for s in statuses):
        status = "resolved"
    merged_gaps = _dedup_gaps(gaps)
    gap_codes = sorted(
        {g["code"] for g in merged_gaps}
        | {_safe_code(code) for code in (ledger.get("gap_codes") or [])}
        | {_safe_code(code) for code in extra_gap_codes}
    )
    # Judge evidence (explicit and inherited) is merged only into its own
    # read-only channels: it never enters model.*, gaps, status or coverage.
    merged_judge = merge_judge_entries(contexts)
    merged_context: dict = {
        "req_key": req_key,
        "unit_key": req_key,
        "group_id": "merged",
        "status": status,
        "critical_unresolved": critical,
        "model": {
            "normative": _dedup_dicts(normative),
            "auxiliary": _dedup_dicts(auxiliary),
            "gaps": merged_gaps,
        },
        "coverage": copy.deepcopy(ledger),
        "gap_codes": gap_codes,
    }
    if provenance:
        merged_context[PROVENANCE_KEY] = _dedup_gaps(provenance)
        merged_context[PROVENANCE_CODES_KEY] = sorted(
            {item["code"] for item in merged_context[PROVENANCE_KEY]}
        )
        if (
            provenance_only
            and has_context
            and not critical
            and ledger.get("complete") is True
            and not gap_codes
            and not extra_gap_codes
        ):
            merged_context[PROVENANCE_ONLY_KEY] = True
    if merged_judge:
        merged_context["judge"] = merged_judge
    return merged_context


def _external_coverage_codes(coverage: Any, req_key: str) -> list[str]:
    if not isinstance(coverage, dict):
        return []
    candidate: Any = None
    for container_key in ("by_req", "per_req", "results", "coverage"):
        container = coverage.get(container_key)
        if isinstance(container, dict) and req_key in container:
            candidate = container[req_key]
            break
    if candidate is None and isinstance(coverage.get(req_key), dict):
        candidate = coverage[req_key]
    if isinstance(candidate, dict):
        return _coverage_reasons(candidate)
    return []


def _merge_analysis_text(
    unit_items: list[tuple[int, str]],
    *,
    single_text: str = "",
) -> str:
    """Merge per-unit analyses; labels only when more than one unit had text."""
    cleaned = [(idx, text.strip()) for idx, text in unit_items if isinstance(text, str) and text.strip()]
    if not cleaned:
        return single_text
    if len(cleaned) == 1 and not single_text:
        return cleaned[0][1]
    if len(cleaned) == 1 and single_text:
        return single_text
    parts: list[str] = []
    seen: set[str] = set()
    for idx, text in cleaned:
        piece = f"[单元{idx + 1}] {text}"
        if piece not in seen:
            seen.add(piece)
            parts.append(piece)
    return "\n".join(parts)


def _context_provenance_codes(contexts: list[dict]) -> list[str]:
    return sorted({
        item["code"]
        for context in contexts
        for item in provenance_entries(context)
    })


def _append_gap_summary(
    base: str,
    contexts: list[dict],
    extra_codes: list[str],
) -> str:
    summary = render_reference_gap_summary(contexts, extra_codes=extra_codes)
    if not summary:
        return base
    if not base.strip():
        return summary
    return base.rstrip() + "\n\n" + summary


def _merge_consistency_reasons(reasons: list[str]) -> list[str]:
    mapped = ["MODEL_ERROR" if r == "UNIT_ERROR" else r for r in reasons]
    return _sort_reasons(mapped)


def _conservative_agreement(existing: str, cap: str) -> str:
    existing_key = str(existing or "").strip().lower()
    if existing_key not in _AGREEMENT_RANK:
        return cap
    if cap not in _AGREEMENT_RANK:
        return existing
    if _AGREEMENT_RANK[cap] < _AGREEMENT_RANK[existing_key]:
        return cap
    return existing_key


def _annotate_context_subject(context: dict, subject: str) -> dict:
    """Attach a per-group subject label to model constraints (prompt clarity)."""
    annotated = copy.deepcopy(context)
    if not subject:
        return annotated
    model = annotated.get("model")
    if isinstance(model, dict):
        for role in ("normative", "auxiliary"):
            entries = model.get(role)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if isinstance(entry, dict) and not entry.get("subject"):
                    entry["subject"] = subject
    return annotated


def merge_units_for_judging(
    *,
    units: list[Any],
    match_result: ReverseMatchOutput,
) -> tuple[list[Any], ReverseMatchOutput]:
    """Merge per-group reference units of one requirement before Step 4 judging.

    Per-row matching stays untouched: every unit is still labeled and matched
    independently.  This step only collapses units that share the same
    ``req_key`` into one analysis object (one judge case) so all referenced
    rows and their matched EoICD blocks are compared together and yield one
    conclusion.
    """
    from app.v4.reference_integration.units import ReferenceUnit

    match_results = list(match_result.results or [])
    result_by_key: dict[str, Any] = {}
    for result in match_results:
        result_key = getattr(result, "internal_key", "") or ""
        if not result_key or result_key in result_by_key:
            raise ReferenceAdapterError("resolution_schema_invalid")
        result_by_key[result_key] = result
    if len(match_results) != len(units):
        raise ReferenceAdapterError("resolution_schema_invalid")

    ordered_groups: dict[str, list[Any]] = {}
    for unit in units:
        key = getattr(unit, "unit_key", "") or ""
        if not key or key not in result_by_key:
            raise ReferenceAdapterError("resolution_schema_invalid")
        req_key = getattr(unit, "req_key", "") or ""
        if not req_key:
            raise ReferenceAdapterError("resolution_schema_invalid")
        ordered_groups.setdefault(req_key, []).append(unit)

    merged_units: list[Any] = []
    merged_results: list[HLRCoverageResult] = []
    for req_key, group_units in ordered_groups.items():
        group_results = [result_by_key[unit.unit_key] for unit in group_units]
        if len(group_units) == 1:
            merged_units.append(group_units[0])
            merged_results.append(group_results[0])
            continue

        contexts: list[dict] = []
        subjects: list[str] = []
        for unit in group_units:
            subject = (
                getattr(unit, "subject", "")
                or getattr(unit, "group_id", "")
                or "、".join(
                    str(key) for key in (getattr(unit, "expected_row_keys", []) or []) if key
                )
            )
            subjects.append(subject)
            context = getattr(unit, "reference_context", None)
            if (
                getattr(unit, "has_effect", False)
                and isinstance(context, dict)
                and context
            ):
                contexts.append(_annotate_context_subject(context, subject))

        match_types = [str(getattr(result, "match_type", "") or "") for result in group_results]
        all_unmatched = all(mt == "无匹配" for mt in match_types)
        any_unmatched = any(mt == "无匹配" for mt in match_types)
        if all_unmatched:
            merged_match_type = "无匹配"
        elif any(mt in ("无匹配", "待确定") for mt in match_types):
            merged_match_type = "待确定"
        else:
            merged_match_type = "已匹配"

        ledgers = [
            getattr(unit, "coverage_state", {}) or {}
            for unit in group_units
            if getattr(unit, "has_effect", False)
        ]
        merged_ledger = _merge_ledger(ledgers, any_unmatched)
        merged_context = (
            _merge_reference_context(req_key, contexts, merged_ledger, [])
            if contexts
            else {}
        )
        if merged_context:
            merged_context["req_key"] = req_key
            merged_context["unit_key"] = req_key
            merged_context["group_id"] = "merged"
            merged_context["coverage"] = copy.deepcopy(merged_ledger)
            merged_context["report"] = {
                role: _dedup_dicts([
                    entry
                    for context in contexts
                    for entry in (
                        (context.get("report") or {}).get(role) or []
                    )
                    if isinstance(entry, dict)
                ])
                for role in ("normative", "auxiliary", "referential", "sources")
            }
            merged_context["report"]["gaps"] = _dedup_gaps([
                gap
                for context in contexts
                for gap in ((context.get("report") or {}).get("gaps") or [])
                if isinstance(gap, dict)
            ])

        signal_category = ""
        for result in group_results:
            if getattr(result, "signal_category", ""):
                signal_category = str(result.signal_category)
                break
        if not signal_category:
            for unit in group_units:
                value = getattr(
                    getattr(unit, "requirement", None), "signal_category", ""
                )
                if value:
                    signal_category = str(value)
                    break

        matched_keys = _union_keys([
            list(getattr(result, "matched_profile_keys", []) or [])
            for result in group_results
        ])
        matched_from_evidence = _union_keys([
            (result.match_evidence or {}).get("matched_block_keys") or []
            for result in group_results
            if isinstance(result.match_evidence, dict)
        ])
        merged_keys = _dedup_strings(matched_keys + matched_from_evidence)
        merged_evidence = _merge_match_evidence(
            [
                result.match_evidence
                for result in group_results
                if isinstance(result.match_evidence, dict)
            ],
            merged_match_type,
        )
        merged_evidence["matched_block_keys"] = list(merged_keys)
        merged_evidence["matched_block_count"] = len(merged_keys)
        summaries = _dedup_strings([
            getattr(result, "summary", "") for result in group_results
        ])
        merged_summary = (
            summaries[0]
            if len(group_results) == 1 and summaries
            else "；".join(summaries)
        )
        overall = "unmatched" if all_unmatched else (
            "matched" if merged_match_type == "已匹配" else "uncertain"
        )

        base_req = getattr(group_units[0], "requirement")
        hlr_content = getattr(base_req, "content", "") or ""
        hlr_rationale = getattr(base_req, "rationale", "") or ""
        merged_results.append(
            HLRCoverageResult(
                hlr_id=getattr(group_units[0], "hlr_id", "") or "",
                hlr_content=hlr_content,
                hlr_rationale=hlr_rationale,
                signal_category=signal_category,
                match_type=merged_match_type,
                matched_profile_keys=list(merged_keys),
                matched_profile_count=len(merged_keys),
                match_evidence=merged_evidence,
                overall=overall,
                summary=merged_summary,
                internal_key=req_key,
            )
        )

        req_copy = base_req.model_copy(deep=True)
        req_copy.internal_key = req_key
        req_copy.content = hlr_content
        req_copy.match_content = ""
        req_copy.reference_context = merged_context
        expected_row_keys = _union_keys([
            list(getattr(unit, "expected_row_keys", []) or [])
            for unit in group_units
        ])
        merged_units.append(
            ReferenceUnit(
                unit_key=req_key,
                req_key=req_key,
                group_id="merged",
                hlr_id=getattr(group_units[0], "hlr_id", "") or "",
                ordinal=getattr(group_units[0], "ordinal", 0),
                requirement=req_copy,
                reference_context=merged_context,
                expected_row_keys=expected_row_keys,
                coverage_state=merged_ledger,
                has_effect=any(
                    getattr(unit, "has_effect", False) for unit in group_units
                ),
                subject=" / ".join(subject for subject in subjects if subject),
            )
        )

    stats = dict(match_result.stats or {})
    stats["hlr_total"] = len(merged_results)
    stats["hlr_已匹配"] = sum(
        1 for result in merged_results if result.match_type == "已匹配"
    )
    stats["hlr_待确定"] = sum(
        1 for result in merged_results if result.match_type == "待确定"
    )
    stats["hlr_无匹配"] = sum(
        1 for result in merged_results if result.match_type == "无匹配"
    )
    merged_match_output = ReverseMatchOutput(
        generated_at=match_result.generated_at,
        total_hlr=len(merged_results),
        total_eoicd_profiles=match_result.total_eoicd_profiles,
        stats=stats,
        results=merged_results,
        eoicd_unmatched_profile_keys=list(
            match_result.eoicd_unmatched_profile_keys or []
        ),
    )
    return merged_units, merged_match_output


def _validate_authoritative_unit_pair(
    mr: MultiJudgeResult,
    cr: ConsensusResult | None,
    panel: pc.CasePanel,
) -> ConsensusResult:
    """Cross-check one unit's frozen multi-judge and consensus projections.

    Both outputs were produced from the same frozen adopted panel; any
    disagreement (e.g. late/unadopted judgments injected into one side) is
    inconsistent authoritative metadata and is rejected before merging.
    """
    case_id = panel.case_id
    if cr is None:
        raise pc.PanelContractError(
            f"case {case_id!r}: authoritative multi-judge result has no consensus result"
        )
    if getattr(cr, "adopted_order", None) is None:
        raise pc.PanelContractError(
            f"case {case_id!r}: authoritative consensus result lacks adopted_order"
        )
    if list(cr.adopted_order) != list(panel.adopted_order):
        raise pc.PanelContractError(
            f"case {case_id!r}: consensus adopted_order differs from the frozen actual adopted panel"
        )
    if getattr(cr, "adopted_count", None) != panel.k:
        raise pc.PanelContractError(
            f"case {case_id!r}: consensus adopted_count differs from the frozen actual adopted count"
        )
    model_results = getattr(cr, "model_results", None)
    if not isinstance(model_results, dict):
        raise pc.PanelContractError(f"case {case_id!r}: consensus model_results must be a mapping")
    if list(model_results.keys()) != list(panel.adopted_order):
        raise pc.PanelContractError(
            f"case {case_id!r}: consensus model_results keys differ from the frozen actual adopted judges"
        )
    for provider in panel.adopted_order:
        if not pc.is_live_judgment(model_results.get(provider)):
            raise pc.PanelContractError(
                f"case {case_id!r}: consensus model_results[{provider!r}] is not a live adopted judgment"
            )
    return cr


def aggregate_reference_stage(
    *,
    units: list[Any],
    match_result: ReverseMatchOutput,
    cases: list[ReverseCase],
    multi_out: MultiJudgeOutput,
    consensus_out: ConsensusOutput,
    resolution: Any,
    attachments: Any,
    coverage: Any,
    degradation_ctx: Any,
) -> MergedReferenceStage:
    """Merge unit results per original requirement after Step 5.6."""
    if not units or not any(getattr(unit, "has_effect", False) for unit in units):
        return MergedReferenceStage(
            match_output=match_result,
            cases=cases,
            multi_out=multi_out,
            consensus_out=consensus_out,
            reference_notes_by_req={},
            coverage={},
            statistics={"skipped_no_effect": True},
        )

    match_results = list(match_result.results or [])
    unit_by_key: dict[str, Any] = {}
    for unit in units:
        key = getattr(unit, "unit_key", "") or ""
        if not key or key in unit_by_key:
            raise ReferenceAdapterError("resolution_schema_invalid")
        unit_by_key[key] = unit
    if len(match_results) != len(units):
        raise ReferenceAdapterError("resolution_schema_invalid")

    # ── F3-04 authority discriminator ─────────────────────────────────────
    # Legacy inputs (no W3a authoritative metadata anywhere) keep the exact
    # historical code path below.  New-path inputs must be consistently
    # authoritative on both the multi-judge output and the consensus output;
    # mixed/partial metadata is rejected explicitly rather than guessed.
    multi_panel = pc.resolve_multi_output_panel(multi_out)
    authoritative = bool(multi_panel.authoritative) or bool(
        getattr(consensus_out, "authoritative", False)
    )
    if authoritative:
        multi_panel = pc.resolve_multi_output_panel(multi_out, require_authoritative=True)
        if getattr(consensus_out, "authoritative", None) is not True:
            raise pc.PanelContractError(
                "authoritative aggregation requires an authoritative ConsensusOutput "
                "(consensus_out.authoritative=True)"
            )
        panel_by_case_id: dict[str, pc.CasePanel] = {}
        for item, case_panel in zip(multi_out.results, multi_panel.cases):
            panel_by_case_id[item.case_id] = case_panel
    else:
        panel_by_case_id = {}

    aligned_results: dict[str, Any] = {}
    for result in match_results:
        result_key = getattr(result, "internal_key", "") or ""
        if (
            not result_key
            or result_key not in unit_by_key
            or result_key in aligned_results
        ):
            raise ReferenceAdapterError("resolution_schema_invalid")
        aligned_results[result_key] = result
    ordered_pairs = [
        (unit, aligned_results[unit.unit_key]) for unit in units
    ]
    cases_by_old_id = {case.case_id: case for case in cases}
    multi_by_old_id = {item.case_id: item for item in multi_out.results}
    consensus_by_old_id = {item.case_id: item for item in consensus_out.results}

    # Align cases to units: explicit runtime unit_key first, then original order.
    unit_case_map: dict[str, ReverseCase] = {}
    used_case_ids: set[str] = set()
    for case in cases:
        context = reference_context_for_case(case)
        unit_key = context.get("unit_key") if isinstance(context, dict) else None
        if isinstance(unit_key, str) and unit_key in unit_by_key and unit_key not in unit_case_map:
            unit_case_map[unit_key] = case
            used_case_ids.add(case.case_id)
    unused_cases = [case for case in cases if case.case_id not in used_case_ids]
    for unit, result in ordered_pairs:
        if unit.unit_key in unit_case_map:
            continue
        if result.match_type in ("已匹配", "待确定") and unused_cases:
            unit_case_map[unit.unit_key] = unused_cases.pop(0)

    # Preserve original requirement order; units with same req_key form a group.
    ordered_groups: dict[str, list[Any]] = {}
    for unit, result in ordered_pairs:
        ordered_groups.setdefault(unit.req_key, []).append((unit, result))

    new_match_results: list[HLRCoverageResult] = []
    new_cases: list[ReverseCase] = []
    new_multi_results: list[MultiJudgeResult] = []
    new_consensus_results: list[ConsensusResult] = []
    reference_notes: dict[str, dict] = {}
    coverage_by_req: dict[str, dict] = {}
    case_seq = 0
    final_status_counts = {
        "covered": 0,
        "inconsistent": 0,
        "needs_review": 0,
        "unmatched": 0,
    }
    gap_code_counts: dict[str, int] = {}
    statistics_effect_requirements = 0
    statistics_effect_units = sum(1 for u in units if getattr(u, "has_effect", False))

    for req_key, pairs in ordered_groups.items():
        group_units = [unit for unit, _ in pairs]
        group_results = [result for _, result in pairs]
        has_effect = any(getattr(unit, "has_effect", False) for unit in group_units)

        # ── Requirement without any reference effect: preserve as-is ──
        if not has_effect:
            result = group_results[0]
            new_match_results.append(result)
            unit = group_units[0]
            old_case = unit_case_map.get(unit.unit_key)
            old_consensus = None
            if old_case is not None and result.match_type in ("已匹配", "待确定"):
                case_seq += 1
                new_case_id = f"REV-{case_seq:04d}"
                old_id = old_case.case_id
                if old_case.case_id == new_case_id:
                    new_case = old_case
                else:
                    new_case = old_case.model_copy(deep=True)
                    new_case.case_id = new_case_id
                new_cases.append(new_case)
                old_multi = multi_by_old_id.get(old_id)
                if old_multi is not None:
                    if old_multi.case_id == new_case_id:
                        new_multi = old_multi
                    else:
                        new_multi = old_multi.model_copy(deep=True)
                        new_multi.case_id = new_case_id
                    new_multi_results.append(new_multi)
                old_consensus = consensus_by_old_id.get(old_id)
                if old_consensus is not None:
                    if old_consensus.case_id == new_case_id:
                        new_consensus = old_consensus
                    else:
                        new_consensus = old_consensus.model_copy(deep=True)
                        new_consensus.case_id = new_case_id
                    new_consensus_results.append(new_consensus)
            if old_consensus is not None:
                status = _norm_status(old_consensus.final_coverage_status)
            elif result.match_type == "无匹配":
                status = "unmatched"
            else:
                status = "needs_review"
            if status not in final_status_counts:
                status = "needs_review"
            final_status_counts[status] += 1
            continue

        statistics_effect_requirements += 1
        hlr_id = group_units[0].hlr_id
        original_req = group_units[0].requirement
        hlr_content = getattr(original_req, "content", "") or ""
        hlr_rationale = getattr(original_req, "rationale", "") or ""
        signal_category = ""
        for result in group_results:
            if result.signal_category:
                signal_category = result.signal_category
                break
        if not signal_category:
            for unit in group_units:
                value = getattr(unit.requirement, "signal_category", "")
                if value:
                    signal_category = value
                    break

        contexts = [
            unit.reference_context
            for unit in group_units
            if getattr(unit, "has_effect", False)
            and isinstance(unit.reference_context, dict)
            and unit.reference_context
        ]
        report_restricted = _has_report_disallowed(contexts)
        match_types = [result.match_type for result in group_results]
        all_unmatched = all(mt == "无匹配" for mt in match_types)
        any_unmatched = any(mt == "无匹配" for mt in match_types)
        any_uncertain = any(mt == "待确定" for mt in match_types)
        if all_unmatched:
            merged_match_type = "无匹配"
        elif any_unmatched or any_uncertain:
            merged_match_type = "待确定"
        else:
            merged_match_type = "已匹配"

        ledgers = [
            getattr(unit, "coverage_state", {}) or {}
            for unit in group_units
            if getattr(unit, "has_effect", False)
        ]
        merged_ledger = _merge_ledger(ledgers, any_unmatched)
        coverage_by_req[req_key] = copy.deepcopy(merged_ledger)
        external_codes = _external_coverage_codes(coverage, req_key)

        # ── Merged match row (one per original requirement) ──
        matched_keys = _union_keys([
            result.matched_profile_keys or [] for result in group_results
        ])
        matched_keys_from_evidence = _union_keys([
            (result.match_evidence or {}).get("matched_block_keys") or []
            for result in group_results
            if isinstance(result.match_evidence, dict)
        ])
        merged_keys = _dedup_strings(matched_keys + matched_keys_from_evidence)
        merged_evidence = _merge_match_evidence(
            [result.match_evidence for result in group_results if isinstance(result.match_evidence, dict)],
            merged_match_type,
        )
        merged_evidence["matched_block_keys"] = list(merged_keys)
        merged_evidence["matched_block_count"] = len(merged_keys)
        summaries = _dedup_strings([result.summary for result in group_results])
        merged_summary = summaries[0] if len(group_results) == 1 and summaries else "；".join(summaries)
        overall = "unmatched" if all_unmatched else (
            "matched" if merged_match_type == "已匹配" else "uncertain"
        )
        merged_match = HLRCoverageResult(
            hlr_id=group_units[0].hlr_id,
            hlr_content=hlr_content,
            hlr_rationale=hlr_rationale,
            signal_category=signal_category,
            match_type=merged_match_type,
            matched_profile_keys=list(merged_keys),
            matched_profile_count=len(merged_keys),
            match_evidence=merged_evidence,
            overall=overall,
            summary=merged_summary,
            internal_key=req_key,
        )
        new_match_results.append(merged_match)

        # ── Per-unit status inputs ──
        unit_provider_error = False
        unit_entries: list[tuple[int, Any, HLRCoverageResult, ReverseCase | None, str]] = []
        for idx, (unit, result) in enumerate(pairs):
            case = unit_case_map.get(unit.unit_key)
            old_cid = case.case_id if case is not None else ""
            old_mr = multi_by_old_id.get(old_cid) if old_cid else None
            if authoritative:
                # Only the frozen actual adopted live judgments vote.  Judge
                # failures are diagnostics, never error-placeholder votes and
                # never a reason to downgrade an otherwise valid consensus.
                if result.match_type != "无匹配":
                    if case is None or old_mr is None:
                        raise pc.PanelContractError(
                            f"requirement {req_key!r}: matched unit {unit.unit_key!r} lacks an authoritative multi-judge case"
                        )
                    _validate_authoritative_unit_pair(
                        old_mr,
                        consensus_by_old_id.get(old_cid),
                        panel_by_case_id[old_cid],
                    )
            elif result.match_type != "无匹配" and old_mr is not None:
                for judgment in (old_mr.judgments or {}).values():
                    if isinstance(judgment, dict) and (
                        judgment.get("coverage_status") == "error"
                        or (judgment.get("error_type") and judgment.get("coverage_status") == "error")
                    ):
                        unit_provider_error = True
            elif result.match_type != "无匹配" and old_mr is None:
                unit_provider_error = True
            unit_entries.append((idx, unit, result, case, old_cid))

        # ── All units unmatched: no case / no fake judge ──
        if all_unmatched:
            statuses = ["unmatched"] * len(group_units)
            final_status, reasons = merge_final_status(statuses, contexts, merged_ledger)
            final_status = "unmatched"
            reasons = _sort_reasons(["UNMATCHED_UNIT"] + reasons + external_codes)
            gap_codes = sorted(
                {_safe_code(code) for code in reasons}
                | {_safe_code(code) for context in contexts for code in (context.get("gap_codes") or [])}
                | {_safe_code(code) for code in (merged_ledger.get("gap_codes") or [])}
            )
            final_status_counts["unmatched"] += 1
            for code in gap_codes:
                gap_code_counts[code] = gap_code_counts.get(code, 0) + 1
            reference_notes[req_key] = {
                "req_key": req_key,
                "case_id": "",
                "status": "unmatched",
                "critical_unresolved": any(
                    isinstance(c, dict) and c.get("critical_unresolved") is True
                    for c in contexts
                ),
                "reasons": reasons,
                "gap_codes": gap_codes,
                "coverage": copy.deepcopy(merged_ledger),
                "summary": render_reference_gap_summary(contexts, extra_codes=reasons),
                "has_effect": True,
            }
            provenance_codes = _context_provenance_codes(contexts)
            if provenance_codes:
                reference_notes[req_key]["provenance_codes"] = provenance_codes
            continue

        # ── Build merged logical case when there is a matched/uncertain part ──
        old_cases_in_group = [
            case for _, _, _, case, _ in unit_entries if case is not None
        ]
        need_case = any(mt in ("已匹配", "待确定") for mt in match_types)
        new_case_id = ""
        merged_case: ReverseCase | None = None
        if need_case:
            case_seq += 1
            new_case_id = f"REV-{case_seq:04d}"
            base_hlr: dict = {}
            for case in old_cases_in_group:
                if isinstance(case.hlr_requirement, dict):
                    base_hlr = copy.deepcopy(case.hlr_requirement)
                    break
            base_hlr["hlr_id"] = hlr_id
            base_hlr["content"] = hlr_content
            base_hlr["rationale"] = hlr_rationale
            if signal_category:
                base_hlr["signal_category"] = signal_category
            merged_context = _merge_reference_context(
                req_key, contexts, merged_ledger, []
            )
            base_hlr["reference_context"] = merged_context
            matched_profiles = _merge_matched_profiles([
                profile
                for case in old_cases_in_group
                for profile in (case.matched_profiles or [])
            ])
            evidence_merged = copy.deepcopy(merged_evidence)
            evidence_merged["match_type"] = merged_match_type
            glossary_hits = _merge_glossary_hits([
                hit
                for case in old_cases_in_group
                for hit in (case.glossary_hits or [])
            ])
            merged_case = ReverseCase(
                case_id=new_case_id,
                hlr_requirement=base_hlr,
                matched_profiles=matched_profiles,
                match_evidence=evidence_merged,
                glossary_hits=glossary_hits,
            )
            new_cases.append(merged_case)

        # ── Merged per-provider judgments ──
        adopted_union: list[str] = []
        if authoritative:
            # Actual adopted judges only: never multi_out.providers, never the
            # frozen candidate list, never dict keys of failures/late outputs,
            # never a hard-coded legacy roster or a synthetic default.
            for _, _, result, _, old_cid in unit_entries:
                if result.match_type == "无匹配":
                    continue
                for provider in panel_by_case_id[old_cid].adopted_order:
                    if provider not in adopted_union:
                        adopted_union.append(provider)
            providers = list(adopted_union)
            provider_surviving: dict[str, bool] = {provider: True for provider in providers}
        else:
            providers = []
            for provider in multi_out.providers or []:
                if isinstance(provider, str) and provider not in providers:
                    providers.append(provider)
            for _, _, _, _, old_cid in unit_entries:
                old_mr = multi_by_old_id.get(old_cid) if old_cid else None
                if old_mr is not None:
                    for provider in (old_mr.judgments or {}):
                        if isinstance(provider, str) and provider not in providers:
                            providers.append(provider)
            if not providers:
                providers = ["deepseek", "minimax", "qwen"]

            # Track which providers actually returned non-error judgments somewhere.
            provider_surviving = {provider: False for provider in providers}
            for _, _, result, _, old_cid in unit_entries:
                if result.match_type == "无匹配":
                    continue
                old_mr = multi_by_old_id.get(old_cid) if old_cid else None
                if old_mr is None:
                    continue
                for provider, judgment in (old_mr.judgments or {}).items():
                    if provider in provider_surviving and isinstance(judgment, dict):
                        if judgment.get("coverage_status") != "error":
                            provider_surviving[provider] = True

        merged_providers: dict[str, dict] = {}
        for provider in providers:
            provider_statuses: list[str] = []
            raw_judgments: list[dict | None] = []
            raw_units: list[int] = []
            provider_has_error = False
            own_error_type = ""
            own_error_analysis = ""
            for unit_idx, unit, result, _, old_cid in unit_entries:
                if authoritative:
                    if result.match_type == "无匹配":
                        continue
                    panel = panel_by_case_id[old_cid]
                    if provider not in panel.adopted_order:
                        # This judge was not actually adopted for this unit:
                        # it contributes no status, vote or error placeholder.
                        continue
                    old_mr = multi_by_old_id.get(old_cid)
                    judgment = (
                        (old_mr.judgments or {}).get(provider)
                        if old_mr is not None else None
                    )
                    if not isinstance(judgment, dict) or not pc.is_live_judgment(judgment):
                        raise pc.PanelContractError(
                            f"case {old_cid!r}: adopted judge {provider!r} has no live frozen judgment"
                        )
                    raw_judgments.append(judgment)
                    raw_units.append(unit_idx)
                    provider_statuses.append(_norm_status(judgment.get("coverage_status")))
                    continue
                if result.match_type == "无匹配":
                    provider_statuses.append("unmatched")
                    raw_judgments.append(None)
                    continue
                old_mr = multi_by_old_id.get(old_cid) if old_cid else None
                judgment = (
                    (old_mr.judgments or {}).get(provider)
                    if old_mr is not None else None
                )
                if not isinstance(judgment, dict):
                    provider_statuses.append("error")
                    raw_judgments.append(None)
                    provider_has_error = True
                    own_error_type = own_error_type or "MISSING_RESULT"
                    own_error_analysis = own_error_analysis or "[MISSING_RESULT] 裁判结果缺失"
                    continue
                raw_judgments.append(judgment)
                raw_status = _norm_status(judgment.get("coverage_status"))
                if raw_status == "error":
                    provider_statuses.append("error")
                    provider_has_error = True
                    own_error_type = own_error_type or str(judgment.get("error_type") or "")
                    own_error_analysis = own_error_analysis or str(judgment.get("analysis") or "")
                else:
                    provider_statuses.append(raw_status)

            gate_statuses = list(provider_statuses)
            if unit_provider_error:
                gate_statuses.append("error")
            p_status, p_reasons = merge_provider_status(
                gate_statuses, contexts, merged_ledger
            )
            if unit_provider_error or provider_has_error:
                p_reasons = _merge_consistency_reasons(p_reasons)

            extra_codes = [
                r for r in p_reasons if r != "CONFIRMED_DIFFERENCE"
            ]
            raw_confs = [
                float(raw.get("confidence", 0.0) or 0.0)
                for raw in raw_judgments
                if isinstance(raw, dict)
            ]
            confidence = min(raw_confs) if raw_confs else 0.0
            error_type = ""
            if provider_has_error:
                error_type = own_error_type
                if not error_type:
                    for raw in raw_judgments:
                        if isinstance(raw, dict) and raw.get("coverage_status") == "error":
                            error_type = str(raw.get("error_type") or "")
                            break

            if report_restricted:
                if p_status == "inconsistent":
                    difference_type = "不一致"
                elif p_status == "needs_review":
                    difference_type = "需确认"
                elif p_status == "covered":
                    difference_type = "无差异"
                else:
                    difference_type = "需确认"
                merged_judgment = {
                    "agent_name": provider,
                    "coverage_status": p_status,
                    "difference_type": difference_type,
                    "missing_points": [],
                    "inconsistent_points": [],
                    "analysis": _append_gap_summary(
                        _REPORT_DISALLOWED_ANALYSIS, contexts, extra_codes
                    ),
                    "suggested_action": "",
                    "confidence": confidence,
                    "error_type": error_type,
                }
            else:
                base = copy.deepcopy(raw_judgments[0]) if raw_judgments and isinstance(raw_judgments[0], dict) else {}
                analysis_items: list[tuple[int, str]] = []
                if authoritative:
                    for unit_idx, raw in zip(raw_units, raw_judgments):
                        if isinstance(raw, dict):
                            analysis_items.append((unit_idx, str(raw.get("analysis") or "")))
                else:
                    for idx, raw in enumerate(raw_judgments):
                        if isinstance(raw, dict):
                            analysis_items.append((idx, str(raw.get("analysis") or "")))
                merged_analysis = _merge_analysis_text(analysis_items)
                if not merged_analysis and own_error_analysis:
                    merged_analysis = own_error_analysis
                if any(
                    isinstance(raw, dict) and raw.get("coverage_status") == "error"
                    for raw in raw_judgments
                ):
                    if not merged_analysis:
                        merged_analysis = own_error_analysis
                if provider_has_error and not merged_analysis:
                    merged_analysis = own_error_analysis
                merged_analysis = _append_gap_summary(merged_analysis, contexts, extra_codes)

                missing_points = _union_keys([
                    raw.get("missing_points") or []
                    for raw in raw_judgments if isinstance(raw, dict)
                ])
                inconsistent_points = _union_keys([
                    raw.get("inconsistent_points") or []
                    for raw in raw_judgments if isinstance(raw, dict)
                ])
                actions = _dedup_strings([
                    raw.get("suggested_action") or ""
                    for raw in raw_judgments if isinstance(raw, dict)
                ])
                action = "；".join(actions)
                if p_status == "inconsistent":
                    difference_type = "不一致"
                elif p_status == "needs_review":
                    difference_type = "需确认"
                elif p_status == "covered":
                    difference_type = "无差异"
                else:
                    difference_type = str(base.get("difference_type") or "需确认")

                merged_judgment = dict(base)
                merged_judgment.update({
                    "agent_name": provider,
                    "coverage_status": p_status,
                    "difference_type": difference_type,
                    "missing_points": missing_points,
                    "inconsistent_points": inconsistent_points,
                    "analysis": merged_analysis,
                    "suggested_action": action,
                    "confidence": confidence,
                    "error_type": error_type,
                })
            merged_providers[provider] = merged_judgment

        if need_case and merged_case is not None:
            if authoritative:
                matched_mrs = [
                    multi_by_old_id[old_cid]
                    for _, _, result, _, old_cid in unit_entries
                    if result.match_type != "无匹配"
                ]
                merged_failures: list[dict] = []
                for matched_mr in matched_mrs:
                    for failure in matched_mr.failures or []:
                        if isinstance(failure, dict) and failure not in merged_failures:
                            merged_failures.append(copy.deepcopy(failure))
                matched_attempt_ids = [matched_mr.attempt_id for matched_mr in matched_mrs]
                out_target = multi_panel.target
                if out_target is None or len(adopted_union) > out_target:
                    raise pc.PanelContractError(
                        f"requirement {req_key!r}: merged actual adopted judges ({len(adopted_union)}) "
                        f"exceed the frozen per-case target ({out_target}); an authoritative result cannot represent them"
                    )
                for matched_mr in matched_mrs:
                    if getattr(matched_mr, "aggregate_sources", None) or matched_mr.attempt_id is None:
                        raise pc.PanelContractError(
                            f"requirement {req_key!r}: nested aggregate-composite input rows are not supported"
                        )
                if len(matched_mrs) == 1:
                    # Ordinary single-unit row: keep its real W2 per-case attempt id.
                    merged_attempt_id = matched_mrs[0].attempt_id
                    merged_decision = matched_mrs[0].decision
                    merged_aggregate_sources: list[dict] = []
                else:
                    # Explicit aggregate composite over >=2 real matched units:
                    # never borrow one source attempt id and never fabricate an id.
                    # The merged row has attempt_id=None + decision="merged" +
                    # exact per-unit source rows in matched-unit order; W3a's
                    # strict resolver accepts None only with this provenance.
                    merged_attempt_id = None
                    merged_decision = "merged"
                    merged_aggregate_sources = [
                        {"case_id": matched_mr.case_id, "attempt_id": matched_mr.attempt_id}
                        for matched_mr in matched_mrs
                    ]
                new_multi_results.append(
                    MultiJudgeResult(
                        case_id=new_case_id,
                        judgments=merged_providers,
                        adopted_order=list(adopted_union),
                        target=out_target,
                        candidate_providers=list(multi_panel.candidates),
                        failures=merged_failures,
                        attempt_id=merged_attempt_id,
                        decision=merged_decision,
                        aggregate_sources=merged_aggregate_sources,
                    )
                )
            else:
                new_multi_results.append(
                    MultiJudgeResult(case_id=new_case_id, judgments=merged_providers)
                )

        # ── Merged consensus result ──
        consensus_unit_statuses: list[str] = []
        raw_consensus: list[tuple[int, Any, HLRCoverageResult, ConsensusResult | None]] = []
        for idx, unit, result, case, old_cid in unit_entries:
            if result.match_type == "无匹配":
                consensus_unit_statuses.append("unmatched")
                raw_consensus.append((idx, unit, result, None))
                continue
            old_cr = consensus_by_old_id.get(old_cid) if old_cid else None
            if old_cr is None:
                consensus_unit_statuses.append("error")
            else:
                consensus_unit_statuses.append(_norm_status(old_cr.final_coverage_status))
            raw_consensus.append((idx, unit, result, old_cr))

        consensus_gate_statuses = list(consensus_unit_statuses)
        if unit_provider_error:
            consensus_gate_statuses.append("error")
        final_status, reasons = merge_final_status(
            consensus_gate_statuses, contexts, merged_ledger
        )
        if unit_provider_error:
            reasons = _merge_consistency_reasons(reasons)

        existing_crs = [cr for _, _, _, cr in raw_consensus if cr is not None]

        # star_rating: min across unit results, then conservative degradation cap.
        star_candidates = [
            int(cr.star_rating)
            for cr in existing_crs
            if isinstance(getattr(cr, "star_rating", None), int) and cr.star_rating > 0
        ]
        star_rating = min(star_candidates) if star_candidates else 1

        # agreement_level: single unit preserved, multiple -> most conservative.
        if len(existing_crs) == 1 and len(raw_consensus) == 1:
            agreement = str(existing_crs[0].agreement_level or "")
        elif existing_crs and len(existing_crs) == len(raw_consensus):
            values = [str(cr.agreement_level or "").strip().lower() for cr in existing_crs]
            if all(value in _AGREEMENT_RANK for value in values):
                agreement = min(values, key=lambda v: _AGREEMENT_RANK[v])
            else:
                agreement = "no_consensus"
        else:
            agreement = "no_consensus"
        confidence = (
            min(float(cr.confidence or 0.0) for cr in existing_crs)
            if existing_crs else 0.0
        )
        if len(existing_crs) != len(raw_consensus):
            confidence = 0.0

        # Apply degradation caps conservatively (never upgrade a unit result).
        k_group: int | None = None
        if authoritative:
            # Caps come from the authoritative actual adopted count only
            # (never candidates, multi_out.providers, dict keys or failures).
            k_group = len(adopted_union)
            raw_cfg = getattr(degradation_ctx, "config", None) if degradation_ctx is not None else None
            cfg_panel = raw_cfg if raw_cfg is not None else DegradationConfig()
            caps = pc.resolve_panel_caps(k_group, cfg_panel)
            capped = pc.apply_panel_caps(
                star_rating=star_rating,
                agreement_level=agreement,
                final_coverage_status=final_status,
                confidence=confidence,
                caps=caps,
            )
            star_rating = capped.star_rating
            agreement = capped.agreement_level
            confidence = float(capped.confidence)
            # Aggregate-level status vocabulary stays the historical canonical
            # English set (K=0 forced conservative "待确认" == needs_review).
            final_status = _norm_status(capped.final_coverage_status)
            if k_group == 0:
                reasons = _sort_reasons(reasons + ["DEGRADED"])
        elif degradation_ctx is not None and getattr(degradation_ctx, "config", None) is not None:
            cfg = degradation_ctx.config
            surviving = sum(1 for provider in providers if provider_surviving.get(provider))
            if surviving == 0:
                star_rating = min(star_rating, int(cfg.zero_provider_star_cap))
                agreement = _conservative_agreement(agreement, cfg.zero_provider_agreement)
                final_status = "needs_review"
                reasons = _sort_reasons(reasons + ["DEGRADED"])
            elif surviving == 1:
                star_rating = min(star_rating, int(cfg.single_provider_star_cap))
                agreement = _conservative_agreement(agreement, cfg.single_provider_agreement)
            elif surviving == 2:
                star_rating = min(star_rating, int(cfg.two_provider_star_cap))

        # Merge inconsistent attributes by attribute name.
        attr_order: list[str] = []
        attr_map: dict[str, InconsistentAttribute] = {}
        for cr in existing_crs:
            for attr in cr.inconsistent_attributes or []:
                key = str(getattr(attr, "attribute", "") or "")
                if not key:
                    continue
                if key not in attr_map:
                    copied = attr.model_copy(deep=True)
                    attr_map[key] = copied
                    attr_order.append(key)
                else:
                    existing = attr_map[key]
                    for provider in attr.providers or []:
                        if provider and provider not in existing.providers:
                            existing.providers.append(provider)
                    if not existing.origin and attr.origin:
                        existing.origin = attr.origin
                    if not existing.detail and attr.detail:
                        existing.detail = attr.detail
                    elif attr.detail and attr.detail != existing.detail and attr.detail not in existing.detail:
                        existing.detail = f"{existing.detail}；{attr.detail}"
        merged_attributes = [] if report_restricted else [attr_map[key] for key in attr_order]
        merged_conflicts = (
            [] if report_restricted else merge_reference_conflicts(existing_crs)
        )

        # Merge field disagreements by stable identity.
        field_map: dict[str, FieldDisagreement] = {}
        field_order: list[str] = []
        for cr in existing_crs:
            for item in cr.field_disagreements or []:
                key = json.dumps(
                    {
                        "field": item.field,
                        "category": item.category,
                        "values": item.values,
                        "detail": item.detail,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    default=str,
                )
                if key not in field_map:
                    field_map[key] = item.model_copy(deep=True)
                    field_order.append(key)
        merged_field_disagreements = [] if report_restricted else [field_map[key] for key in field_order]

        # final_analysis: preserve single analysis, order confirmed differences
        # first for multi-unit merges, then append safe reference gaps.
        if len(existing_crs) == 1 and len(raw_consensus) == 1:
            analysis_entries = [(raw_consensus[0][0], str(existing_crs[0].final_analysis or ""))]
        else:
            inconsistent_first: list[tuple[int, str]] = []
            others: list[tuple[int, str]] = []
            for idx, _, _, cr in raw_consensus:
                if cr is None:
                    continue
                text = str(cr.final_analysis or "")
                if not text.strip():
                    continue
                if _norm_status(cr.final_coverage_status) == "inconsistent":
                    inconsistent_first.append((idx, text))
                else:
                    others.append((idx, text))
            analysis_entries = inconsistent_first + others
        base_analysis = _merge_analysis_text(analysis_entries)
        extra_summary_codes = [r for r in reasons if r != "CONFIRMED_DIFFERENCE"]
        final_analysis = _append_gap_summary(base_analysis, contexts, extra_summary_codes)
        if report_restricted:
            final_analysis = _append_gap_summary(
                _REPORT_DISALLOWED_ANALYSIS, contexts, extra_summary_codes
            )

        consistent_agents = _dedup_strings([
            agent for cr in existing_crs for agent in (cr.consistent_agents or [])
        ])
        divergent_agents = _dedup_strings([
            agent for cr in existing_crs for agent in (cr.divergent_agents or [])
        ])

        if need_case and merged_case is not None:
            if authoritative:
                merged_role_usage: list[dict] = []
                for cr in existing_crs:
                    merged_role_usage.extend(copy.deepcopy(ev) for ev in (cr.role_usage or []))
                if len(unit_entries) == 1 and len(existing_crs) == 1:
                    # Pure single-unit requirement: the frozen W3a reviewer
                    # attribution still describes exactly this result.
                    src_cr = existing_crs[0]
                    reviewer_projection = {
                        "review_source": src_cr.review_source,
                        "reviewer_instance_id": src_cr.reviewer_instance_id,
                        "reviewer_configured_model": src_cr.reviewer_configured_model,
                        "reviewer_returned_model": src_cr.reviewer_returned_model,
                        "reviewer_model": src_cr.reviewer_model,
                        "reviewer_model_source": src_cr.reviewer_model_source,
                        "reviewer_mock": src_cr.reviewer_mock,
                    }
                else:
                    # Composite of several unit reviewer outcomes: no single
                    # reviewer attribution is truthful at requirement level;
                    # per-unit events remain in role_usage.
                    reviewer_projection = {
                        "review_source": None,
                        "reviewer_instance_id": None,
                        "reviewer_configured_model": None,
                        "reviewer_returned_model": None,
                        "reviewer_model": None,
                        "reviewer_model_source": None,
                        "reviewer_mock": False,
                    }
                consensus_result = ConsensusResult(
                    case_id=new_case_id,
                    model_results=copy.deepcopy(merged_providers),
                    agreement_level=agreement,
                    star_rating=star_rating,
                    inconsistent_attributes=merged_attributes,
                    reference_conflicts=merged_conflicts,
                    field_disagreements=merged_field_disagreements,
                    final_coverage_status=final_status,
                    final_analysis=final_analysis,
                    confidence=confidence,
                    consistent_agents=consistent_agents,
                    divergent_agents=divergent_agents,
                    adopted_order=list(adopted_union),
                    adopted_count=k_group,
                    judge_failures=copy.deepcopy(merged_failures),
                    role_usage=merged_role_usage,
                    **reviewer_projection,
                )
            else:
                consensus_result = ConsensusResult(
                    case_id=new_case_id,
                    model_results=copy.deepcopy(merged_providers),
                    agreement_level=agreement,
                    star_rating=star_rating,
                    inconsistent_attributes=merged_attributes,
                    reference_conflicts=merged_conflicts,
                    field_disagreements=merged_field_disagreements,
                    final_coverage_status=final_status,
                    final_analysis=final_analysis,
                    confidence=confidence,
                    consistent_agents=consistent_agents,
                    divergent_agents=divergent_agents,
                )
            new_consensus_results.append(consensus_result)
            # Keep merged case reference context gap codes aligned with final reasons.
            merged_case.hlr_requirement["reference_context"] = _merge_reference_context(
                req_key, contexts, merged_ledger, extra_summary_codes
            )

        if final_status not in final_status_counts:
            final_status = "needs_review"
        final_status_counts[final_status] += 1

        gap_codes = sorted(
            {_safe_code(code) for code in reasons}
            | {_safe_code(code) for context in contexts for code in (context.get("gap_codes") or [])}
            | {_safe_code(code) for code in (merged_ledger.get("gap_codes") or [])}
            | {_safe_code(code) for code in external_codes}
        )
        for code in gap_codes:
            gap_code_counts[code] = gap_code_counts.get(code, 0) + 1
        reference_notes[req_key] = {
            "req_key": req_key,
            "case_id": new_case_id,
            "status": final_status,
            "critical_unresolved": any(
                isinstance(c, dict) and c.get("critical_unresolved") is True
                for c in contexts
            ),
            "reasons": reasons,
            "gap_codes": gap_codes,
            "coverage": copy.deepcopy(merged_ledger),
            "summary": render_reference_gap_summary(contexts, extra_codes=extra_summary_codes),
            "has_effect": True,
        }
        provenance_codes = _context_provenance_codes(contexts)
        if provenance_codes:
            reference_notes[req_key]["provenance_codes"] = provenance_codes

    # Rebuild top-level outputs while preserving external structure.
    merged_stats = dict(match_result.stats or {})
    merged_stats["hlr_total"] = len(new_match_results)
    merged_stats["hlr_已匹配"] = sum(
        1 for item in new_match_results if item.match_type == "已匹配"
    )
    merged_stats["hlr_待确定"] = sum(
        1 for item in new_match_results if item.match_type == "待确定"
    )
    merged_stats["hlr_无匹配"] = sum(
        1 for item in new_match_results if item.match_type == "无匹配"
    )
    new_match_output = ReverseMatchOutput(
        generated_at=match_result.generated_at,
        total_hlr=len(new_match_results),
        total_eoicd_profiles=match_result.total_eoicd_profiles,
        stats=merged_stats,
        results=new_match_results,
        eoicd_unmatched_profile_keys=list(match_result.eoicd_unmatched_profile_keys or []),
    )

    from app.v4.comparison.review_agent import _build_summary as _consensus_summary

    consensus_summary = _consensus_summary(new_consensus_results)
    if authoritative:
        # Preserve authoritative metadata/projection through aggregation:
        # only actual adopted judges appear as providers / adopted_order.
        aggregate_providers: list[str] = []
        for item in new_multi_results:
            for provider in item.adopted_order or []:
                if provider not in aggregate_providers:
                    aggregate_providers.append(provider)
        # W3a R3a final contract: ordinary rows carry their real per-case W2
        # attempt id; explicit aggregate-composite rows carry attempt_id=None
        # plus aggregate_sources=[{real source case_id, real source attempt_id}].
        # Any composite row forces the output-level attempt_id to None (never
        # borrow a source id, never synthesize an "aggregate:..." identifier).
        composite_sources_by_case: dict[str, list[dict]] = {
            item.case_id: [copy.deepcopy(row) for row in item.aggregate_sources]
            for item in new_multi_results
            if getattr(item, "aggregate_sources", None)
        }
        composite_source_attempt_ids: list[str] = []
        for item in new_multi_results:
            for row in getattr(item, "aggregate_sources", None) or []:
                if row["attempt_id"] not in composite_source_attempt_ids:
                    composite_source_attempt_ids.append(row["attempt_id"])
        if composite_sources_by_case:
            aggregate_attempt_id = None
        elif len(new_multi_results) == 0:
            aggregate_attempt_id = None
        elif len(new_multi_results) == 1:
            aggregate_attempt_id = new_multi_results[0].attempt_id
        else:
            result_attempt_ids = {item.attempt_id for item in new_multi_results}
            aggregate_attempt_id = (
                next(iter(result_attempt_ids)) if len(result_attempt_ids) == 1 else None
            )
        merged_multi_metadata = copy.deepcopy(dict(multi_panel.metadata or {}))
        merged_multi_metadata["aggregate"] = {
            "authoritative": True,
            "source_cases": len(multi_out.results),
            "merged_cases": len(new_multi_results),
            "source_attempt_id": multi_panel.attempt_id,
            "composite_cases": len(composite_sources_by_case),
            "source_attempt_ids": list(composite_source_attempt_ids),
            "source_attempts_by_case": copy.deepcopy(composite_sources_by_case),
        }
        new_multi_output = MultiJudgeOutput(
            generated_at=multi_out.generated_at,
            total_cases=len(new_multi_results),
            providers=list(aggregate_providers),
            results=new_multi_results,
            candidates=list(multi_panel.candidates),
            target=multi_panel.target,
            attempt_id=aggregate_attempt_id,
            adopted_order=list(aggregate_providers),
            metadata=merged_multi_metadata,
        )

        actual_reviewers: list[str] = []
        merged_role_usage: list[dict] = []
        source_counts = {"fresh": 0, "cache": 0, "fallback": 0, "conservative": 0, "mock": 0}
        k_distribution = {"0": 0, "1": 0, "2": 0, "3": 0}
        failed_role_attempts = 0
        for cr in new_consensus_results:
            events = cr.role_usage or []
            merged_role_usage.extend(copy.deepcopy(ev) for ev in events)
            src = cr.review_source
            if src in source_counts:
                source_counts[src] += 1
            if src in ("fresh", "cache") and cr.reviewer_instance_id:
                if cr.reviewer_instance_id not in actual_reviewers:
                    actual_reviewers.append(cr.reviewer_instance_id)
            k_key = str(cr.adopted_count) if cr.adopted_count is not None else "0"
            if k_key in k_distribution:
                k_distribution[k_key] += 1
            failed_role_attempts += sum(
                1
                for ev in events
                if ev.get("event") == pc.EVENT_ATTEMPT and ev.get("outcome") == pc.OUTCOME_FAILED
            )
        consensus_metadata = copy.deepcopy(dict(consensus_out.metadata or {}))
        consensus_metadata.update(
            {
                "actual_reviewers": list(actual_reviewers),
                "sources": source_counts,
                "k_distribution": k_distribution,
                "failed_role_attempts": failed_role_attempts,
            }
        )
        aggregate_info = consensus_metadata.get("aggregate")
        aggregate_info = dict(aggregate_info) if isinstance(aggregate_info, dict) else {}
        consensus_composite_cases = sum(
            1 for cr in new_consensus_results if cr.case_id in composite_sources_by_case
        )
        aggregate_info.update(
            {
                "authoritative": True,
                "source_cases": len(consensus_out.results),
                "merged_cases": len(new_consensus_results),
                "composite_cases": consensus_composite_cases,
                "source_attempt_id": multi_panel.attempt_id,
                "source_attempt_ids": list(composite_source_attempt_ids),
                "source_attempts_by_case": copy.deepcopy(composite_sources_by_case),
            }
        )
        consensus_metadata["aggregate"] = aggregate_info
        new_consensus_output = ConsensusOutput(
            generated_at=consensus_out.generated_at,
            total_cases=len(new_consensus_results),
            summary=consensus_summary,
            results=new_consensus_results,
            authoritative=True,
            actual_reviewers=actual_reviewers,
            role_usage=merged_role_usage,
            metadata=consensus_metadata,
        )
    else:
        new_multi_output = MultiJudgeOutput(
            generated_at=multi_out.generated_at,
            total_cases=len(new_multi_results),
            providers=list(multi_out.providers or []),
            results=new_multi_results,
        )
        new_consensus_output = ConsensusOutput(
            generated_at=consensus_out.generated_at,
            total_cases=len(new_consensus_results),
            summary=consensus_summary,
            results=new_consensus_results,
        )

    total_expected = sum(item.get("expected_rows", 0) for item in coverage_by_req.values())
    total_processed = sum(item.get("processed_rows", 0) for item in coverage_by_req.values())
    total_unmatched = sum(item.get("unmatched_rows", 0) for item in coverage_by_req.values())
    total_duplicate = sum(item.get("duplicate_rows", 0) for item in coverage_by_req.values())
    total_duplicate_keys = sum(
        item.get("duplicate_row_keys", 0) for item in coverage_by_req.values()
    )
    total_outside = sum(item.get("out_of_scope_rows", 0) for item in coverage_by_req.values())
    statistics = {
        "skipped_no_effect": False,
        "total_requirements": len(ordered_groups),
        "total_units": len(units),
        "effect_units": statistics_effect_units,
        "affected_requirements": statistics_effect_requirements,
        "merged_cases": len(new_cases),
        "final_status_counts": final_status_counts,
        "gap_code_counts": gap_code_counts,
        "coverage": {
            "expected_rows": total_expected,
            "processed_rows": total_processed,
            "unmatched_rows": total_unmatched,
            "duplicate_rows": total_duplicate,
            "duplicate_row_keys": total_duplicate_keys,
            "out_of_scope_rows": total_outside,
            "complete": bool(coverage_by_req) and all(
                item.get("complete") is True for item in coverage_by_req.values()
            ),
        },
    }

    return MergedReferenceStage(
        match_output=new_match_output,
        cases=new_cases,
        multi_out=new_multi_output,
        consensus_out=new_consensus_output,
        reference_notes_by_req=reference_notes,
        coverage=coverage_by_req,
        statistics=statistics,
    )
