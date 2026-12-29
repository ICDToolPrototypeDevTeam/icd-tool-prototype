# -*- coding: utf-8 -*-
"""Deterministic reference-conflict verdict gate (ADR-015 A1).

The consensus model may report structured ``reference_conflicts``.  This
module validates those conflicts against the eligible unit reference context
and the surviving real providers, then deterministically forces the final
status to ``inconsistent`` and merges confirmed conflicts into
``inconsistent_attributes``.  Non-reference fusion behavior is untouched;
malformed or unverified gaps never gate.
"""
from __future__ import annotations

from typing import Any

from app.v4.models import ConsensusResult, InconsistentAttribute, ReferenceConflict

_LIVE_STATUSES = frozenset({"covered", "inconsistent", "needs_review"})
_STATUS_ALIASES = {
    "covered": "covered",
    "已覆盖": "covered",
    "一致": "covered",
    "inconsistent": "inconsistent",
    "不一致": "inconsistent",
    "needs_review": "needs_review",
    "needsreview": "needs_review",
    "待确认": "needs_review",
    "需确认": "needs_review",
}


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


def _normalize_status(value: Any) -> str:
    if isinstance(value, str):
        text = value
    elif value is None:
        text = ""
    else:
        text = str(value)
    text = _clean_text(text).lower()
    text = text.strip("。．.,，;；:：\"'“”‘’")
    text = text.replace("-", "_").replace(" ", "_")
    return _STATUS_ALIASES.get(text, "")


def _meaningful(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if value is None:
        return False
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def parse_reference_conflicts(raw: Any) -> list[ReferenceConflict]:
    """Parse structured reference conflicts defensively; never raises."""
    if not isinstance(raw, list):
        return []
    out: list[ReferenceConflict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            attribute = _clean_text(item.get("attribute"))
            detail = _clean_text(item.get("detail"))
            origin = _clean_text(item.get("origin"))
            raw_providers = item.get("providers")
            providers: list[str] = []
            if isinstance(raw_providers, (list, tuple)):
                for provider in raw_providers:
                    if not isinstance(provider, str):
                        continue
                    cleaned = _clean_text(provider)
                    if cleaned:
                        providers.append(cleaned)
            if not (attribute or detail or providers or origin):
                continue
            out.append(
                ReferenceConflict(
                    attribute=attribute,
                    detail=detail,
                    providers=providers,
                    origin=origin,
                )
            )
        except Exception:
            continue
    return out


def context_has_reference_assertions(context: dict | None) -> bool:
    """True when authorized context carries verified reference assertions.

    Reads only structural assertion channels (``model.normative``,
    ``model.auxiliary``, ``judge.explicit``, ``judge.inherited`` verified
    rows); never reads ``report``, ``status`` or ``critical_unresolved``.
    """
    if not isinstance(context, dict) or not context:
        return False
    model = context.get("model")
    if isinstance(model, dict):
        for key in ("normative", "auxiliary"):
            entries = model.get(key)
            if not isinstance(entries, (list, tuple)):
                continue
            for entry in entries:
                if isinstance(entry, dict) and any(
                    _meaningful(value) for value in entry.values()
                ):
                    return True
    judge = context.get("judge")
    if not isinstance(judge, dict):
        return False
    explicit = judge.get("explicit")
    if isinstance(explicit, (list, tuple)):
        for entry in explicit:
            if not isinstance(entry, dict):
                continue
            assertions = entry.get("assertions")
            if not isinstance(assertions, (list, tuple)):
                continue
            for assertion in assertions:
                if not isinstance(assertion, dict):
                    continue
                for field in ("attribute", "value", "raw_value"):
                    value = assertion.get(field)
                    if isinstance(value, str) and value.strip():
                        return True
    inherited = judge.get("inherited")
    if isinstance(inherited, (list, tuple)):
        for entry in inherited:
            if not isinstance(entry, dict):
                continue
            if entry.get("reason_code") == "INHERITED_POINTER_ONLY":
                continue
            rows = entry.get("rows")
            if isinstance(rows, list) and rows:
                return True
    return False


def _real_provider_lookup(consensus: ConsensusResult) -> tuple[str, ...]:
    """Return the live surviving provider IDs as exact case-sensitive keys.

    Resolution (shared semantics with panel_contract.resolve_panel_provider):
    an exact frozen-ID match always wins, so distinct IDs such as ``Alpha`` and
    ``alpha`` never collide; a case-insensitive alias is honoured only when it
    identifies exactly one live provider.  Legacy unique-name behavior is
    therefore unchanged.
    """
    model_results = consensus.model_results
    if not isinstance(model_results, dict):
        return ()
    live: list[str] = []
    for key, value in model_results.items():
        if not isinstance(key, str) or not key:
            continue
        if not isinstance(value, dict):
            continue
        status = _normalize_status(value.get("coverage_status"))
        if status not in _LIVE_STATUSES:
            continue
        live.append(key)
    return tuple(live)


def _resolve_live_provider(cleaned: str, live_providers: tuple[str, ...]) -> str | None:
    if cleaned in live_providers:
        return cleaned
    folded = cleaned.casefold()
    matches = [key for key in live_providers if key.casefold() == folded]
    return matches[0] if len(matches) == 1 else None


def _canonical_valid_conflicts(
    raw_conflicts: Any,
    provider_lookup: tuple[str, ...],
) -> list[ReferenceConflict]:
    if not isinstance(raw_conflicts, (list, tuple)):
        return []
    order: list[tuple[str, str]] = []
    merged: dict[tuple[str, str], dict] = {}
    for raw in raw_conflicts:
        if isinstance(raw, ReferenceConflict):
            attribute_raw = raw.attribute
            detail_raw = raw.detail
            origin_raw = raw.origin
            providers_raw = raw.providers
        elif isinstance(raw, dict):
            attribute_raw = raw.get("attribute")
            detail_raw = raw.get("detail")
            origin_raw = raw.get("origin")
            providers_raw = raw.get("providers")
        else:
            continue
        attribute = _clean_text(attribute_raw)
        detail = _clean_text(detail_raw)
        origin = _clean_text(origin_raw)
        if not attribute or not detail:
            continue
        providers: list[str] = []
        if isinstance(providers_raw, (list, tuple)):
            for provider in providers_raw:
                if not isinstance(provider, str):
                    continue
                cleaned = _clean_text(provider)
                if not cleaned:
                    continue
                canonical = _resolve_live_provider(cleaned, provider_lookup)
                if canonical is None:
                    continue
                if canonical not in providers:
                    providers.append(canonical)
        if not providers:
            continue
        key = (attribute, detail)
        existing = merged.get(key)
        if existing is None:
            merged[key] = {
                "attribute": attribute,
                "detail": detail,
                "providers": providers,
                "origin": origin,
            }
            order.append(key)
            continue
        for provider in providers:
            if provider not in existing["providers"]:
                existing["providers"].append(provider)
        if not existing["origin"] and origin:
            existing["origin"] = origin
    return [
        ReferenceConflict(
            attribute=merged[key]["attribute"],
            detail=merged[key]["detail"],
            providers=list(merged[key]["providers"]),
            origin=merged[key]["origin"],
        )
        for key in order
    ]


def apply_reference_conflict_gate(
    consensus: ConsensusResult,
    reference_context: dict | None,
) -> ConsensusResult:
    """Force inconsistent when verified reference conflicts survive.

    Returns the original object unchanged when there are no raw conflicts.
    When raw conflicts exist but the context has no eligible reference
    assertions, no real surviving provider supports them, or none are valid,
    returns a deep-copied result with ``reference_conflicts=[]`` while
    leaving status, attributes, analysis and model results unchanged.
    Otherwise returns a deep-copied result with
    ``final_coverage_status="inconsistent"`` and conflicts merged into
    ``inconsistent_attributes``.  Pure and idempotent.
    """
    raw_conflicts = getattr(consensus, "reference_conflicts", None)
    if not raw_conflicts:
        return consensus

    def _sanitized_copy() -> ConsensusResult:
        copied = consensus.model_copy(deep=True)
        copied.reference_conflicts = []
        return copied

    if not context_has_reference_assertions(reference_context):
        return _sanitized_copy()
    provider_lookup = _real_provider_lookup(consensus)
    if not provider_lookup:
        return _sanitized_copy()
    valid = _canonical_valid_conflicts(raw_conflicts, provider_lookup)
    if not valid:
        return _sanitized_copy()

    out = consensus.model_copy(deep=True)
    out.reference_conflicts = [item.model_copy(deep=True) for item in valid]
    out.final_coverage_status = "inconsistent"
    attr_map: dict[str, InconsistentAttribute] = {}
    for attr in out.inconsistent_attributes:
        if attr.attribute and attr.attribute not in attr_map:
            attr_map[attr.attribute] = attr
    for conflict in out.reference_conflicts:
        existing = attr_map.get(conflict.attribute)
        if existing is None:
            new_attr = InconsistentAttribute(
                attribute=conflict.attribute,
                detail=conflict.detail,
                providers=list(conflict.providers),
                origin=conflict.origin,
            )
            out.inconsistent_attributes.append(new_attr)
            attr_map[conflict.attribute] = new_attr
            continue
        for provider in conflict.providers:
            if provider and provider not in existing.providers:
                existing.providers.append(provider)
        if not existing.origin and conflict.origin:
            existing.origin = conflict.origin
        if not existing.detail and conflict.detail:
            existing.detail = conflict.detail
        elif (
            conflict.detail
            and conflict.detail != existing.detail
            and conflict.detail not in existing.detail
        ):
            existing.detail = f"{existing.detail}；{conflict.detail}"
    return out


def merge_reference_conflicts(
    results: list[ConsensusResult],
) -> list[ReferenceConflict]:
    """Stable-merge conflict lists by (attribute, detail) with provider union."""
    if not isinstance(results, (list, tuple)):
        return []
    order: list[tuple[str, str]] = []
    merged: dict[tuple[str, str], dict] = {}
    for result in results:
        if result is None:
            continue
        conflicts = getattr(result, "reference_conflicts", None)
        if not isinstance(conflicts, (list, tuple)):
            continue
        for raw in conflicts:
            if isinstance(raw, ReferenceConflict):
                attribute = raw.attribute
                detail = raw.detail
                origin = raw.origin
                providers_raw = raw.providers
            elif isinstance(raw, dict):
                attribute = raw.get("attribute")
                detail = raw.get("detail")
                origin = raw.get("origin")
                providers_raw = raw.get("providers")
            else:
                continue
            attribute = attribute if isinstance(attribute, str) else ""
            detail = detail if isinstance(detail, str) else ""
            origin = origin if isinstance(origin, str) else ""
            providers: list[str] = []
            if isinstance(providers_raw, (list, tuple)):
                for provider in providers_raw:
                    if (
                        isinstance(provider, str)
                        and provider
                        and provider not in providers
                    ):
                        providers.append(provider)
            key = (attribute, detail)
            existing = merged.get(key)
            if existing is None:
                merged[key] = {
                    "attribute": attribute,
                    "detail": detail,
                    "origin": origin,
                    "providers": providers,
                }
                order.append(key)
                continue
            for provider in providers:
                if provider not in existing["providers"]:
                    existing["providers"].append(provider)
            if not existing["origin"] and origin:
                existing["origin"] = origin
    return [
        ReferenceConflict(
            attribute=merged[key]["attribute"],
            detail=merged[key]["detail"],
            providers=list(merged[key]["providers"]),
            origin=merged[key]["origin"],
        )
        for key in order
    ]
