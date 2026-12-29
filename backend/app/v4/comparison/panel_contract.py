# -*- coding: utf-8 -*-
"""Pure, stateless helpers for the authoritative actual-adopter panel (F3-04 W3a).

This module is deliberately **stdlib only** and side-effect free: no I/O, no
environment reads, no model/provider imports.  It freezes the small vocabulary
shared by the reviewer/consensus path (W3a) and the downstream re-review /
reporting / integration work packages (W3b/W3c/W4):

* explicit ``legacy`` vs ``authoritative`` adoption resolution for
  :class:`app.v4.models.MultiJudgeResult` / ``MultiJudgeOutput``;
* actual-adopter head-count caps resolved from ``DegradationConfig`` values;
* truthful model attribution from a chat response (``returned_model`` only
  when the provider response actually supplied it, otherwise the frozen
  configured model, clearly labelled);
* a JSON-safe, secret-free ``role_usage`` event schema (attempt + settlement).

Nothing here counts reviewers as judges, reads candidate lists as survivors or
derives any cap from a percentage of the candidate pool.
"""
from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

#: Maximum authoritative adopted judges (mirrors the fastest-three target cap).
MAX_ADOPTED_JUDGES = 3

AUTHORITATIVE = "authoritative"
LEGACY = "legacy"

#: Coverage statuses that represent a real, live judgment (never an error placeholder).
LIVE_COVERAGE_STATUSES = frozenset({"covered", "inconsistent", "needs_review"})

#: Defaults mirrored from :class:`app.v4.degradation.config.DegradationConfig`.
DEFAULT_ZERO_PROVIDER_STAR_CAP = 1
DEFAULT_ZERO_PROVIDER_AGREEMENT = "no_consensus"
DEFAULT_SINGLE_PROVIDER_STAR_CAP = 1
DEFAULT_SINGLE_PROVIDER_AGREEMENT = "single_source"
DEFAULT_TWO_PROVIDER_STAR_CAP = 2

#: Canonical status spellings (same normalization as the legacy reviewer).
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

#: Canonical failure categories (same string values as orchestration ErrorCategory).
FAILURE_CATEGORIES = frozenset(
    {
        "auth_or_config",
        "rate_limit",
        "timeout",
        "transport",
        "invalid_output",
        "provider_error",
        "cancelled",
        "unknown",
    }
)

EVENT_ATTEMPT = "attempt"
EVENT_SETTLEMENT = "settlement"

OUTCOME_SUCCEEDED = "succeeded"
OUTCOME_FAILED = "failed"
OUTCOME_SKIPPED = "skipped"

ATTEMPT_SOURCES = frozenset({"llm", "mock"})
SETTLEMENT_SOURCES = frozenset({"llm", "mock", "cache", "fallback", "conservative"})

#: Key order of every role usage event dict (all keys are always present).
ROLE_USAGE_KEYS = (
    "role",
    "stage",
    "event",
    "case_id",
    "attempt",
    "candidate_index",
    "instance_id",
    "configured_model",
    "returned_model",
    "attributed_model",
    "model_source",
    "synthetic_mock",
    "outcome",
    "source",
    "failure_category",
    "failure_type",
    "failure_stage",
    "usage",
)


class PanelContractError(ValueError):
    """Explicit error for missing/inconsistent authoritative panel metadata."""


# ---------------------------------------------------------------------------
# Coverage-status normalization / live-judgment validation
# ---------------------------------------------------------------------------

def normalize_coverage_status(value: Any) -> str:
    """Normalize provider status spellings; ``error``/unknown -> ``""``.

    Identical semantics to the legacy reviewer normalization, exposed here so
    the panel helpers and ``review_agent`` share one implementation.
    """
    text = str(value or "").strip().lower()
    text = text.strip("。．.,，;；:：\"'“”‘’")
    text = text.replace("-", "_").replace(" ", "_")
    return _STATUS_ALIASES.get(text, "")


def is_live_judgment(value: Any) -> bool:
    """True only for a real, well-formed live success judgment.

    Beyond a canonical live ``coverage_status`` this rejects masked error
    placeholders (a truthy ``error_type`` marker even when the status claims
    ``covered``) and malformed field types that would corrupt reviewer prompt
    formatting (non-numeric/out-of-range confidence, non-string point lists or
    text fields).  Missing optional display fields keep their legacy defaults.
    """
    if not isinstance(value, Mapping):
        return False
    if normalize_coverage_status(value.get("coverage_status")) not in LIVE_COVERAGE_STATUSES:
        return False
    if "error_type" in value:
        marker = value.get("error_type")
        if marker is not None and not isinstance(marker, str):
            return False
        if isinstance(marker, str) and marker.strip():
            return False
    if "confidence" in value:
        confidence = value.get("confidence")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            return False
        if not math.isfinite(float(confidence)) or confidence < 0.0 or confidence > 1.0:
            return False
    for points_key in ("missing_points", "inconsistent_points"):
        if points_key in value:
            points = value.get(points_key)
            if isinstance(points, (str, bytes)) or not isinstance(points, (list, tuple)):
                return False
            if not all(isinstance(item, str) for item in points):
                return False
    for text_key in ("analysis", "difference_type", "suggested_action", "agent_name"):
        if text_key in value and not isinstance(value.get(text_key), str):
            return False
    return True


# ---------------------------------------------------------------------------
# Adoption resolution (explicit legacy vs authoritative)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CasePanel:
    """Resolved judge panel for one case.

    ``authoritative`` is the discriminator.  When ``False`` the fields are
    *derived legacy advisories only* (live judgment keys in dict order) and
    must not be treated as a frozen adoption record.  When ``True``
    ``adopted_order`` is the frozen actual adopted set in success order and is
    guaranteed consistent with ``judgments`` (exactly the live adopted keys,
    nothing else).
    """

    case_id: str
    authoritative: bool
    adopted_order: tuple[str, ...]
    target: int | None = None
    candidates: tuple[str, ...] = ()
    failures: tuple[dict[str, Any], ...] = ()
    attempt_id: str | None = None
    decision: str | None = None
    #: R3a composite provenance rows (tuple of exact {"case_id","attempt_id"}
    #: dicts in matched-unit order); empty for ordinary results and legacy.
    aggregate_sources: tuple[dict[str, str], ...] = ()

    @property
    def k(self) -> int:
        """Actual number of adopted valid judges used for every cap decision."""
        return len(self.adopted_order)

    @property
    def is_aggregate_composite(self) -> bool:
        """True only for an explicit aggregate-composite authoritative row."""
        return bool(self.aggregate_sources)


@dataclass(frozen=True)
class MultiOutputPanel:
    """Resolved panel summary for a whole ``MultiJudgeOutput``."""

    authoritative: bool
    attempt_id: str | None
    candidates: tuple[str, ...]
    target: int | None
    adopted_order: tuple[str, ...]
    cases: tuple[CasePanel, ...]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def k_values(self) -> tuple[int, ...]:
        return tuple(case.k for case in self.cases)


def _case_id_of(obj: Any) -> str:
    raw = getattr(obj, "case_id", "")
    return raw if isinstance(raw, str) else str(raw or "")


def is_authoritative_case(mr: Any) -> bool:
    """True when the result carries an explicit authoritative ``adopted_order``.

    ``adopted_order is None`` (absent in old JSON / old constructor) = legacy
    unknown.  An explicit empty list = authoritative K=0 new-path result.
    """
    return getattr(mr, "adopted_order", None) is not None


def is_authoritative_output(multi_out: Any) -> bool:
    """True when output-level or any per-case authoritative markers exist."""
    for name in ("candidates", "target", "attempt_id", "adopted_order"):
        if getattr(multi_out, name, None) is not None:
            return True
    results = getattr(multi_out, "results", None) or []
    return any(is_authoritative_case(mr) for mr in results)


def _ordered_union(sequences: Sequence[Sequence[str]]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for seq in sequences:
        for item in seq:
            if item not in seen:
                seen.add(item)
                out.append(item)
    return tuple(out)


def _resolve_legacy_case(mr: Any) -> CasePanel:
    raw_aggregate = getattr(mr, "aggregate_sources", None)
    if raw_aggregate not in (None, [], ()):
        raise PanelContractError(
            f"case {_case_id_of(mr)!r}: aggregate_sources requires complete authoritative metadata "
            "(legacy/unknown result cannot carry an aggregate-composite marker)"
        )
    case_id = _case_id_of(mr)
    judgments = getattr(mr, "judgments", None)
    live: list[str] = []
    all_keys: list[str] = []
    if isinstance(judgments, Mapping):
        for provider, judgment in judgments.items():
            if not isinstance(provider, str) or not provider:
                continue
            all_keys.append(provider)
            if is_live_judgment(judgment):
                live.append(provider)
    return CasePanel(
        case_id=case_id,
        authoritative=False,
        adopted_order=tuple(live),
        target=None,
        candidates=tuple(all_keys),
        failures=(),
        attempt_id=None,
        decision=None,
    )


def _json_safe_copy(value: Any, *, what: str) -> Any:
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        return json.loads(text)
    except (TypeError, ValueError) as exc:
        raise PanelContractError(f"{what} must be JSON-safe: {type(exc).__name__}") from None


def _clean_source_identifier(value: Any) -> bool:
    if not isinstance(value, str) or not value or len(value) > 256:
        return False
    if value != value.strip():
        return False
    return all(ord(ch) >= 32 and ord(ch) != 127 for ch in value)


def _resolve_aggregate_sources(raw: Any, prefix: str) -> tuple[dict[str, str], ...]:
    """Validate optional R3a aggregate-composite provenance rows.

    Absent/None/[] means an ordinary row (ordinary strict attempt_id rules
    still apply).  A non-empty value is the ONLY composite marker and must be
    a sequence of >=2 mappings each with exactly ``case_id`` and
    ``attempt_id``: both non-empty clean strings, case_ids unique, attempt_ids
    unique, in matched-unit order.  The caller additionally requires
    ``decision == "merged"`` and ``attempt_id is None`` for composites.
    """
    if raw is None:
        return ()
    if isinstance(raw, (str, bytes, Mapping)) or not isinstance(raw, Sequence):
        raise PanelContractError(prefix + "aggregate_sources must be a sequence of source-row mappings")
    if not raw:
        return ()
    if len(raw) < 2:
        raise PanelContractError(prefix + "aggregate_sources requires at least two source rows")
    rows: list[dict[str, str]] = []
    seen_cases: set[str] = set()
    seen_attempts: set[str] = set()
    for row in raw:
        if not isinstance(row, Mapping):
            raise PanelContractError(prefix + "aggregate_sources rows must be mappings")
        if set(row.keys()) != {"case_id", "attempt_id"}:
            raise PanelContractError(prefix + "aggregate_sources rows must have exactly case_id and attempt_id keys")
        source_case = row.get("case_id")
        source_attempt = row.get("attempt_id")
        if not _clean_source_identifier(source_case) or not _clean_source_identifier(source_attempt):
            raise PanelContractError(prefix + "aggregate_sources rows require clean non-empty string case_id and attempt_id")
        if source_case in seen_cases:
            raise PanelContractError(prefix + f"aggregate_sources contains duplicate source case_id {source_case!r}")
        if source_attempt in seen_attempts:
            raise PanelContractError(prefix + f"aggregate_sources contains duplicate source attempt_id {source_attempt!r}")
        seen_cases.add(source_case)
        seen_attempts.add(source_attempt)
        rows.append({"case_id": source_case, "attempt_id": source_attempt})
    return tuple(rows)


def _resolve_authoritative_case(mr: Any, adopted_raw: Any) -> CasePanel:
    case_id = _case_id_of(mr)
    prefix = f"case {case_id!r}: "
    if isinstance(adopted_raw, (str, bytes)) or not isinstance(adopted_raw, Sequence):
        raise PanelContractError(prefix + "adopted_order must be a sequence of provider instance ids")
    adopted: list[str] = []
    for item in adopted_raw:
        if not isinstance(item, str) or not item.strip():
            raise PanelContractError(prefix + "adopted_order entries must be non-empty strings")
        if item in adopted:
            raise PanelContractError(prefix + f"adopted_order contains duplicate provider {item!r}")
        adopted.append(item)

    judgments = getattr(mr, "judgments", None)
    if not isinstance(judgments, Mapping):
        raise PanelContractError(prefix + "judgments must be a mapping")
    for provider in adopted:
        if provider not in judgments:
            raise PanelContractError(prefix + f"adopted provider {provider!r} has no judgment entry")
        if not is_live_judgment(judgments[provider]):
            raise PanelContractError(
                prefix + f"adopted provider {provider!r} is not a valid live success "
                "(error placeholder / invalid status cannot be adopted)"
            )
    extras = [key for key in judgments.keys() if key not in adopted]
    if extras:
        raise PanelContractError(
            prefix + "judgments contains entries outside the authoritative adopted_order: "
            + ", ".join(repr(item) for item in extras)
        )

    raw_candidates = getattr(mr, "candidate_providers", None)
    if isinstance(raw_candidates, (str, bytes)) or not isinstance(raw_candidates, Sequence) or not raw_candidates:
        raise PanelContractError(prefix + "authoritative result requires explicit non-empty candidate_providers")
    candidates: list[str] = []
    for item in raw_candidates:
        if not isinstance(item, str) or not item.strip():
            raise PanelContractError(prefix + "candidate_providers entries must be non-empty strings")
        if item in candidates:
            raise PanelContractError(prefix + f"candidate_providers contains duplicate instance {item!r}")
        candidates.append(item)
    missing = [provider for provider in adopted if provider not in candidates]
    if missing:
        raise PanelContractError(prefix + f"adopted providers are not part of the frozen candidates: {missing!r}")

    target = getattr(mr, "target", None)
    if isinstance(target, bool) or not isinstance(target, int) or target < 0:
        raise PanelContractError(prefix + "authoritative result requires explicit non-negative integer target")
    expected_target = min(MAX_ADOPTED_JUDGES, len(candidates))
    if target != expected_target:
        raise PanelContractError(prefix + f"target {target} must equal min(3, len(candidates)) = {expected_target}")
    if len(adopted) > target:
        raise PanelContractError(prefix + f"adopted count {len(adopted)} exceeds frozen target {target}")

    raw_failures = getattr(mr, "failures", None)
    if raw_failures is None:
        raw_failures = []
    if isinstance(raw_failures, (str, bytes, Mapping)) or not isinstance(raw_failures, Sequence):
        raise PanelContractError(prefix + "failures must be a sequence of diagnostic mappings")
    failures: list[dict[str, Any]] = []
    for item in raw_failures:
        if not isinstance(item, Mapping):
            raise PanelContractError(prefix + "failures entries must be diagnostic mappings")
        clean = _json_safe_copy(dict(item), what=prefix + "failures entry")
        failures.append(clean)

    decision = getattr(mr, "decision", None)
    if hasattr(decision, "value"):
        decision = decision.value
    if not isinstance(decision, str) or not decision.strip():
        raise PanelContractError(prefix + "authoritative result requires explicit non-empty decision")
    attempt_id = getattr(mr, "attempt_id", None)
    aggregate_sources = _resolve_aggregate_sources(getattr(mr, "aggregate_sources", None), prefix)
    if aggregate_sources:
        # Explicit aggregate composite: never borrows a real per-case attempt id.
        if decision != "merged":
            raise PanelContractError(prefix + "aggregate_sources is only valid with decision exactly 'merged'")
        if attempt_id is not None:
            raise PanelContractError(prefix + "aggregate composite requires attempt_id=None (never borrow a source attempt id)")
    elif not isinstance(attempt_id, str) or not attempt_id.strip():
        raise PanelContractError(prefix + "authoritative result requires explicit non-empty attempt_id")

    return CasePanel(
        case_id=case_id,
        authoritative=True,
        adopted_order=tuple(adopted),
        target=target,
        candidates=tuple(candidates),
        failures=tuple(failures),
        attempt_id=attempt_id,
        decision=decision,
        aggregate_sources=aggregate_sources,
    )


def resolve_case_panel(mr: Any, *, require_authoritative: bool = False) -> CasePanel:
    """Resolve one result's actual adopted panel.

    Raises :class:`PanelContractError` when ``require_authoritative`` is set
    and the result is legacy/unknown, or whenever explicit authoritative
    metadata is inconsistent with ``judgments`` (error placeholder adopted,
    unadopted judgment leaked, duplicate/unknown ids, count above target...).
    """
    adopted_raw = getattr(mr, "adopted_order", None)
    if adopted_raw is None:
        if require_authoritative:
            raise PanelContractError(
                f"case {_case_id_of(mr)!r}: missing authoritative adopted_order "
                "(legacy/unknown metadata cannot be treated as actual adoption)"
            )
        return _resolve_legacy_case(mr)
    return _resolve_authoritative_case(mr, adopted_raw)


def _sequence_of_ids(raw: Any, what: str) -> tuple[str, ...]:
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or not raw:
        raise PanelContractError(f"authoritative MultiJudgeOutput.{what} must be a non-empty sequence of instance ids")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise PanelContractError(f"authoritative MultiJudgeOutput.{what} entries must be non-empty strings")
        if item in out:
            raise PanelContractError(f"authoritative MultiJudgeOutput.{what} contains duplicate instance {item!r}")
        out.append(item)
    return tuple(out)


def resolve_multi_output_panel(multi_out: Any, *, require_authoritative: bool = False) -> MultiOutputPanel:
    """Resolve a whole ``MultiJudgeOutput`` with explicit legacy/authoritative semantics.

    Authoritative outputs must carry output-level ``candidates`` (non-empty,
    frozen order), ``target`` (= ``min(3, len(candidates))``); every result
    must itself carry complete authoritative metadata (``adopted_order``,
    ``candidate_providers``, ``target``, per-case ``attempt_id`` and
    ``decision``).  Ordinary rows require a real non-empty per-case
    ``attempt_id``.  An explicit aggregate composite row is marked ONLY by a
    non-empty ``aggregate_sources`` list (>=2 unique real source case/attempt
    rows, ``decision == "merged"``, ``attempt_id is None``); see
    :func:`_resolve_aggregate_sources`.  ``MultiJudgeResult.attempt_id`` is
    the real per-case attempt id for ordinary rows (distinct cases may have
    distinct attempts).  ``MultiJudgeOutput.attempt_id`` is only an aggregate
    convenience: **any composite row present requires output attempt_id=None**;
    otherwise for a single ordinary row it must equal that row's real attempt
    id; for multiple ordinary rows it may be ``None`` (required ``None`` when
    per-case attempts differ) and when non-None must equal every row's real
    attempt id; zero-case output must use ``None``.  The overall
    ``adopted_order`` (if supplied) must equal the ordered union of per-case
    adopted orders (case order, then adoption order).  Legacy outputs are
    flagged ``authoritative=False`` and their ``adopted_order`` is only an
    advisory derivation from live judgments; legacy rows carrying
    ``aggregate_sources`` are rejected.
    """
    results = list(getattr(multi_out, "results", None) or [])
    out_candidates_raw = getattr(multi_out, "candidates", None)
    out_target = getattr(multi_out, "target", None)
    out_attempt = getattr(multi_out, "attempt_id", None)
    out_adopted_raw = getattr(multi_out, "adopted_order", None)
    output_marked = any(
        value is not None
        for value in (out_candidates_raw, out_target, out_attempt, out_adopted_raw)
    )
    any_case_auth = any(is_authoritative_case(mr) for mr in results)
    authoritative = output_marked or any_case_auth
    if not authoritative:
        if require_authoritative:
            raise PanelContractError("MultiJudgeOutput lacks authoritative adoption metadata (legacy/unknown)")
        cases = tuple(_resolve_legacy_case(mr) for mr in results)
        providers = getattr(multi_out, "providers", None)
        candidates = tuple(p for p in providers if isinstance(p, str)) if isinstance(providers, (list, tuple)) else ()
        return MultiOutputPanel(
            authoritative=False,
            attempt_id=None,
            candidates=candidates,
            target=None,
            adopted_order=_ordered_union([case.adopted_order for case in cases]),
            cases=cases,
            metadata={},
        )

    cases_list: list[CasePanel] = []
    for mr in results:
        if getattr(mr, "adopted_order", None) is None:
            raise PanelContractError(
                f"case {_case_id_of(mr)!r}: authoritative MultiJudgeOutput contains a result without adopted_order"
            )
        cases_list.append(_resolve_authoritative_case(mr, mr.adopted_order))
    cases = tuple(cases_list)

    candidates = _sequence_of_ids(out_candidates_raw, "candidates")
    if isinstance(out_target, bool) or not isinstance(out_target, int) or out_target < 0:
        raise PanelContractError("authoritative MultiJudgeOutput.target must be a non-negative integer")
    expected_target = min(MAX_ADOPTED_JUDGES, len(candidates))
    if out_target != expected_target:
        raise PanelContractError(
            f"authoritative MultiJudgeOutput.target {out_target} must equal min(3, len(candidates)) = {expected_target}"
        )
    case_attempts = [case.attempt_id for case in cases]
    composite_present = any(case.is_aggregate_composite for case in cases)
    if composite_present:
        if out_attempt is not None:
            raise PanelContractError(
                "authoritative MultiJudgeOutput containing any aggregate composite row must use attempt_id=None"
            )
    elif len(cases) == 0:
        if out_attempt is not None:
            raise PanelContractError("authoritative MultiJudgeOutput with no cases must use attempt_id=None")
    elif len(cases) == 1:
        if out_attempt != case_attempts[0]:
            raise PanelContractError(
                "authoritative single-case MultiJudgeOutput.attempt_id must equal the case's real attempt_id"
            )
    elif out_attempt is not None:
        if not isinstance(out_attempt, str) or not out_attempt.strip():
            raise PanelContractError("authoritative MultiJudgeOutput.attempt_id must be None or a non-empty string")
        mismatched = [case.case_id for case in cases if case.attempt_id != out_attempt]
        if mismatched:
            raise PanelContractError(
                "authoritative multi-case MultiJudgeOutput.attempt_id must be None when per-case attempts differ "
                f"(cases {mismatched!r} have their own attempt ids)"
            )

    union = _ordered_union([case.adopted_order for case in cases])
    if out_adopted_raw is not None:
        if isinstance(out_adopted_raw, (str, bytes)) or not isinstance(out_adopted_raw, Sequence):
            raise PanelContractError("authoritative MultiJudgeOutput.adopted_order must be a sequence")
        declared: list[str] = []
        for item in out_adopted_raw:
            if not isinstance(item, str) or not item.strip() or item in declared:
                raise PanelContractError("authoritative MultiJudgeOutput.adopted_order must contain unique non-empty strings")
            declared.append(item)
        if tuple(declared) != union:
            raise PanelContractError(
                "authoritative MultiJudgeOutput.adopted_order must equal the ordered union of per-case adopted orders"
            )

    for case in cases:
        if case.candidates != candidates:
            raise PanelContractError(
                f"case {case.case_id!r}: candidate_providers differ from the output-level frozen candidates"
            )
        if case.target != out_target:
            raise PanelContractError(f"case {case.case_id!r}: target differs from the output-level frozen target")
        for provider in case.adopted_order:
            if provider not in candidates:
                raise PanelContractError(
                    f"case {case.case_id!r}: adopted provider {provider!r} is not a frozen candidate"
                )

    raw_metadata = getattr(multi_out, "metadata", None)
    if raw_metadata is None:
        raw_metadata = {}
    if not isinstance(raw_metadata, Mapping):
        raise PanelContractError("authoritative MultiJudgeOutput.metadata must be a mapping")
    metadata = _json_safe_copy(dict(raw_metadata), what="MultiJudgeOutput.metadata")

    return MultiOutputPanel(
        authoritative=True,
        attempt_id=out_attempt,
        candidates=candidates,
        target=out_target,
        adopted_order=union,
        cases=cases,
        metadata=metadata,
    )


# ---------------------------------------------------------------------------
# Head-count caps (actual adopted K only)
# ---------------------------------------------------------------------------

def _config_int(config: Any, name: str, default: int) -> int:
    if config is None:
        return default
    value = getattr(config, name, default)
    if isinstance(value, bool):
        raise PanelContractError(f"{name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise PanelContractError(f"{name} must be an integer") from None


def _config_str(config: Any, name: str, default: str) -> str:
    if config is None:
        return default
    value = getattr(config, name, default)
    if not isinstance(value, str) or not value.strip():
        raise PanelContractError(f"{name} must be a non-empty string")
    return value.strip()


@dataclass(frozen=True)
class PanelCaps:
    """Caps derived solely from the actual adopted judge count K."""

    k: int
    band: str                       # "normal" | "two_provider" | "single_provider" | "zero_provider"
    star_cap: int | None            # None = uncapped
    forced_agreement: str | None    # forced authority-level label, or None = keep reviewer value
    forced_status: str | None       # forced coverage status, or None = keep normalized reviewer value
    confidence_cap: float | None    # None = keep reviewer confidence


def resolve_panel_caps(k: int, config: Any | None = None) -> PanelCaps:
    """Resolve caps for actual adopted count ``k`` from configurable values.

    Defaults equal :class:`app.v4.degradation.config.DegradationConfig`.
    K>=3 normal (no cap); K=2 two-provider star cap; K=1 single-source star cap
    + forced ``single_source`` agreement; K=0 zero-provider star cap + forced
    ``no_consensus`` agreement + conservative ``待确认`` + zero confidence.
    """
    if isinstance(k, bool) or not isinstance(k, int) or k < 0:
        raise PanelContractError("actual adopted count k must be a non-negative integer")
    zero_cap = _config_int(config, "zero_provider_star_cap", DEFAULT_ZERO_PROVIDER_STAR_CAP)
    zero_agreement = _config_str(config, "zero_provider_agreement", DEFAULT_ZERO_PROVIDER_AGREEMENT)
    single_cap = _config_int(config, "single_provider_star_cap", DEFAULT_SINGLE_PROVIDER_STAR_CAP)
    single_agreement = _config_str(config, "single_provider_agreement", DEFAULT_SINGLE_PROVIDER_AGREEMENT)
    two_cap = _config_int(config, "two_provider_star_cap", DEFAULT_TWO_PROVIDER_STAR_CAP)
    if k == 0:
        return PanelCaps(k=0, band="zero_provider", star_cap=zero_cap, forced_agreement=zero_agreement, forced_status="待确认", confidence_cap=0.0)
    if k == 1:
        return PanelCaps(k=1, band="single_provider", star_cap=single_cap, forced_agreement=single_agreement, forced_status=None, confidence_cap=None)
    if k == 2:
        return PanelCaps(k=2, band="two_provider", star_cap=two_cap, forced_agreement=None, forced_status=None, confidence_cap=None)
    return PanelCaps(k=k, band="normal", star_cap=None, forced_agreement=None, forced_status=None, confidence_cap=None)


@dataclass(frozen=True)
class PanelCappedValues:
    star_rating: int
    agreement_level: str
    final_coverage_status: str
    confidence: float


def apply_panel_caps(
    *,
    star_rating: int,
    agreement_level: str,
    final_coverage_status: str,
    confidence: float,
    caps: PanelCaps,
) -> PanelCappedValues:
    """Apply caps to reviewer-derived values (pure; upper bounds only)."""
    if not isinstance(caps, PanelCaps):
        raise PanelContractError("caps must be a PanelCaps instance")
    star = int(star_rating)
    if caps.star_cap is not None:
        star = min(star, caps.star_cap)
    agreement = caps.forced_agreement if caps.forced_agreement is not None else agreement_level
    status = caps.forced_status if caps.forced_status is not None else final_coverage_status
    conf = float(confidence)
    if caps.confidence_cap is not None:
        conf = max(0.0, min(conf, caps.confidence_cap))
    return PanelCappedValues(
        star_rating=star,
        agreement_level=agreement,
        final_coverage_status=status,
        confidence=conf,
    )


# ---------------------------------------------------------------------------
# Truthful model attribution (consumes optional ChatResponse.returned_model)
# ---------------------------------------------------------------------------

def _json_safe_usage(raw: Any) -> dict[str, Any]:
    """Return a JSON-safe copy of raw usage (non-identity audit only)."""
    if not isinstance(raw, Mapping):
        return {}
    try:
        converted = json.loads(json.dumps(dict(raw), ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError):
        return {}
    return converted if isinstance(converted, dict) else {}


def _bounded_text(value: Any, limit: int = 256) -> str | None:
    """Bound an untrusted metadata string; returns None when empty/not a string."""
    if not isinstance(value, str):
        return None
    cleaned = "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)
    cleaned = cleaned.strip()[:limit].strip()
    return cleaned or None


def _declared_returned_model(value: Any) -> str | None:
    """Return a valid provider-declared model name, else None (never fabricate).

    Valid = non-empty string after surrounding-whitespace trim, at most 256
    characters, no embedded control characters.  Overlong/control-bearing
    declarations are invalid and are NOT truncated or rewritten into a
    different model name.
    """
    if not isinstance(value, str):
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 256:
        return None
    return cleaned


def resolve_panel_provider(name: Any, panel_order: Sequence[str]) -> str | None:
    """Resolve a model-emitted provider name to an exact frozen panel ID.

    Exact (case-sensitive) frozen-ID match always wins, so distinct IDs such
    as ``"Alpha"`` and ``"alpha"`` never collide.  A case-insensitive alias is
    accepted only when it maps to exactly one actual panel ID; ambiguous or
    unknown names return None (callers on the strict path reject them).
    """
    if not isinstance(name, str):
        return None
    cleaned = name.strip()
    if not cleaned:
        return None
    if cleaned in panel_order:
        return cleaned
    folded = cleaned.casefold()
    matches = [provider for provider in panel_order if provider.casefold() == folded]
    if len(matches) == 1:
        return matches[0]
    return None


@dataclass(frozen=True)
class ModelAttribution:
    """Truthful attribution of one real or synthetic model response.

    ``configured_model`` / ``instance_id`` are frozen request/audit identity
    only and are NEVER presented as the actual model unless the provider
    really declared it.  ``model_source`` is one of:

    * ``"returned"``  — trusted provider response declared a valid
      non-conflicting model name (``returned_model == attributed_model``,
      non-empty string);
    * ``"unknown"``   — real response supplied no usable provider-returned
      declaration (absent/None/empty/invalid or ``returned_model_conflict``);
      ``returned_model=None`` and ``attributed_model=None``;
    * ``"synthetic"`` — explicit trusted ``mock=True`` runtime only;
      ``synthetic_mock=True`` and ``attributed_model="mock"``.

    ``synthetic_mock`` is decided only by the caller's explicit trusted
    ``mock=True`` runtime flag, never by the textual value of a real
    provider's returned model name (a real literal ``"mock"`` stays
    ``"returned"``).
    """

    instance_id: str
    configured_model: str
    returned_model: str | None
    model_source: str            # "returned" | "unknown" | "synthetic"
    attributed_model: str | None
    synthetic_mock: bool
    usage: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "configured_model": self.configured_model,
            "returned_model": self.returned_model,
            "model_source": self.model_source,
            "attributed_model": self.attributed_model,
            "synthetic_mock": self.synthetic_mock,
            "usage": copy.deepcopy(self.usage),
        }


def attribute_chat_response(
    response: Any,
    *,
    instance_id: str,
    configured_model: str,
    mock: bool = False,
) -> ModelAttribution:
    """Attribute a chat response to its actual model, truthfully.

    * Explicit trusted ``mock=True`` (mock runtime flag) → ``model_source=
      "synthetic"``, ``synthetic_mock=True``, ``attributed_model="mock"``.
      This is the only way a reply becomes synthetic; a real provider that
      happens to declare the literal model name ``"mock"`` is still a real
      returned model.
    * ``response["returned_model_conflict"]`` truthy (W3d sets it when SSE
      chunks disagree; the value is then untrusted even if a returned string
      is also present) → ``model_source="unknown"``, ``attributed_model=None``,
      ``returned_model=None``, ``synthetic_mock=False``.
    * Non-conflicting valid non-empty ``returned_model`` string → the only
      path to a real actual-model attribution: ``model_source="returned"``,
      ``returned_model == attributed_model == <declared name>``.
    * Missing/None/empty/non-string/overlong/invalid declaration without
      conflict → ``model_source="unknown"``, ``returned_model=None``,
      ``attributed_model=None``, ``synthetic_mock=False``.  The frozen
      ``configured_model`` is kept separately for audit only; it is never
      promoted to ``attributed_model``.
    """
    if not isinstance(instance_id, str) or not instance_id.strip():
        raise PanelContractError("instance_id must be a non-empty string")
    configured = configured_model if isinstance(configured_model, str) else ""
    mapping = response if isinstance(response, Mapping) else {}
    raw_returned = mapping.get("returned_model")
    returned = _declared_returned_model(raw_returned)
    usage = _json_safe_usage(mapping.get("usage")) if mapping else {}
    conflict = bool(mapping.get("returned_model_conflict", False)) if mapping else False
    if mock:
        return ModelAttribution(
            instance_id=instance_id,
            configured_model=configured,
            returned_model=None if conflict else returned,
            model_source="synthetic",
            attributed_model="mock",
            synthetic_mock=True,
            usage=usage,
        )
    if conflict or returned is None:
        # No trustworthy provider-returned actual attribution.  Never fall
        # back to configured/frozen identity as if it were the actual model.
        return ModelAttribution(
            instance_id=instance_id,
            configured_model=configured,
            returned_model=None,
            model_source="unknown",
            attributed_model=None,
            synthetic_mock=False,
            usage=usage,
        )
    return ModelAttribution(
        instance_id=instance_id,
        configured_model=configured,
        returned_model=returned,
        model_source="returned",
        attributed_model=returned,
        synthetic_mock=False,
        usage=usage,
    )


# ---------------------------------------------------------------------------
# Failure classification + role usage events
# ---------------------------------------------------------------------------

_SAFE_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")


def _safe_token(value: Any, default: str = "") -> str:
    if not isinstance(value, str):
        return default
    text = value.strip()
    if _SAFE_TOKEN_RE.fullmatch(text):
        return text
    return default


def classify_role_failure(exc: BaseException) -> tuple[str, str]:
    """Return ``(canonical_category, safe_failure_type)`` without any message text."""
    type_name = type(exc).__name__
    safe_type = _safe_token(type_name, "exception")
    raw_category = getattr(exc, "category", None)
    category_value = getattr(raw_category, "value", raw_category)
    if isinstance(category_value, str) and category_value in FAILURE_CATEGORIES:
        return category_value, safe_type
    lower = safe_type.lower()
    if isinstance(exc, (TimeoutError,)) or "timeout" in lower:
        return "timeout", safe_type
    if any(token in lower for token in ("ratelimit", "rate_limit", "toomanyrequests")):
        return "rate_limit", safe_type
    if any(token in lower for token in ("auth", "permission", "config", "invalidmodel", "apikey")):
        return "auth_or_config", safe_type
    if any(token in lower for token in ("transport", "connection", "network")):
        return "transport", safe_type
    if any(token in lower for token in ("invalidoutput", "jsondecode", "parse")):
        return "invalid_output", safe_type
    if "provider" in lower:
        return "provider_error", safe_type
    if isinstance(exc, ConnectionError):
        return "transport", safe_type
    if isinstance(exc, PermissionError):
        return "auth_or_config", safe_type
    if isinstance(exc, json.JSONDecodeError):
        return "invalid_output", safe_type
    return "unknown", safe_type


def _coerce_attribution(attribution: Any) -> dict[str, Any] | None:
    if attribution is None:
        return None
    if isinstance(attribution, ModelAttribution):
        return attribution.to_dict()
    if isinstance(attribution, Mapping):
        raw_usage = attribution.get("usage")
        if raw_usage is None:
            raw_usage = {}
        if not isinstance(raw_usage, Mapping):
            raise PanelContractError("attribution usage must be a mapping or None")
        return {
            "instance_id": attribution.get("instance_id"),
            "configured_model": attribution.get("configured_model"),
            "returned_model": attribution.get("returned_model"),
            "model_source": attribution.get("model_source"),
            "attributed_model": attribution.get("attributed_model"),
            "synthetic_mock": attribution.get("synthetic_mock", False),
            "usage": _json_safe_usage(raw_usage),
        }
    raise PanelContractError("attribution must be a ModelAttribution, a mapping or None")


def _validated_attribution_fields(attr: Mapping[str, Any], *, source: str) -> dict[str, Any]:
    """Validate attribution/source consistency for one event.

    Real sources (``llm`` / ``cache``) accept only:
      * ``returned`` — returned_model == attributed_model, a valid non-empty
        provider-declared model string (a literal ``"mock"`` is allowed here);
      * ``unknown`` — returned_model is None and attributed_model is None.
    Configured/frozen identity is audit-only and is never a valid actual
    attribution.  ``mock`` requires the explicit synthetic attribution.
    """
    instance_id = attr.get("instance_id")
    if not isinstance(instance_id, str) or not instance_id.strip():
        raise PanelContractError("attribution instance_id must be a non-empty string")
    configured = attr.get("configured_model")
    if not isinstance(configured, str):
        raise PanelContractError("attribution configured_model must be a string")
    raw_returned = attr.get("returned_model")
    if raw_returned is None:
        returned: str | None = None
    else:
        returned = _declared_returned_model(raw_returned)
        if returned is None:
            raise PanelContractError("attribution returned_model is invalid")
    source_model = attr.get("model_source")
    attributed = attr.get("attributed_model")
    synthetic = attr.get("synthetic_mock")
    if not isinstance(synthetic, bool):
        raise PanelContractError("attribution synthetic_mock must be a bool")
    usage = attr.get("usage")
    if not isinstance(usage, Mapping):
        raise PanelContractError("attribution usage must be a mapping")
    if source == "mock":
        if not synthetic or source_model != "synthetic" or attributed != "mock":
            raise PanelContractError("mock source requires synthetic attribution (model_source='synthetic', attributed_model='mock')")
    else:
        if synthetic:
            raise PanelContractError(f"real source {source!r} cannot carry synthetic attribution")
        if source_model == "returned":
            if returned is None or attributed != returned:
                raise PanelContractError("returned attribution requires attributed_model == returned_model")
        elif source_model == "unknown":
            if returned is not None or attributed is not None:
                raise PanelContractError("unknown attribution must not declare returned/attributed model")
        else:
            raise PanelContractError(
                f"real source {source!r} attribution model_source must be 'returned' or 'unknown', got {source_model!r}"
            )
    return {
        "instance_id": instance_id,
        "configured_model": configured,
        "returned_model": returned,
        "attributed_model": attributed,
        "model_source": source_model,
        "synthetic_mock": synthetic,
        "usage": _json_safe_usage(usage),
    }


def build_role_usage_event(
    *,
    role: str,
    stage: str,
    event: str,
    outcome: str,
    source: str,
    instance_id: str | None = None,
    configured_model: str | None = None,
    attribution: ModelAttribution | Mapping[str, Any] | None = None,
    case_id: str | None = None,
    attempt: int | None = None,
    candidate_index: int | None = None,
    failure_category: str | None = None,
    failure_type: str | None = None,
    failure_stage: str | None = None,
) -> dict[str, Any]:
    """Build one JSON-safe, secret-free role usage event.

    ``event="attempt"`` records every model invocation attempt (``source`` in
    ``llm|mock``, ``outcome`` in ``succeeded|failed``).  ``event="settlement"``
    records the role outcome for the case (``source`` in
    ``llm|mock|cache|fallback|conservative``; ``outcome`` is ``succeeded`` for
    llm/mock/cache, ``failed`` for fallback, ``skipped`` for conservative).
    The same schema is reused by re-review / narrator roles (different
    ``role``/``stage`` values).

    Semantic validation (hardened): ``model_source`` is only
    ``returned|unknown|synthetic`` (plus ``None`` when there is no
    attribution).  Real sources accept only returned/unknown attribution;
    synthetic attribution is accepted only for source ``mock``; configured or
    invalid enum values are rejected.  Failed attempts with no response never
    receive ``attributed_model=configured_model`` (both attributed fields stay
    None; configured_model remains an audit field only).  ``fallback`` and
    ``conservative`` settlements must not carry model identity/attribution.
    """
    role_t = _safe_token(role, "")
    stage_t = _safe_token(stage, "")
    if not role_t or not stage_t:
        raise PanelContractError("role and stage must be safe non-empty tokens")
    if event not in (EVENT_ATTEMPT, EVENT_SETTLEMENT):
        raise PanelContractError(f"unknown role usage event: {event!r}")
    if outcome not in (OUTCOME_SUCCEEDED, OUTCOME_FAILED, OUTCOME_SKIPPED):
        raise PanelContractError(f"unknown role usage outcome: {outcome!r}")
    if source not in ATTEMPT_SOURCES and source not in SETTLEMENT_SOURCES:
        raise PanelContractError(f"unknown role usage source: {source!r}")
    if instance_id is not None and (not isinstance(instance_id, str) or not instance_id.strip()):
        raise PanelContractError("instance_id must be a non-empty string or None")
    if configured_model is not None and not isinstance(configured_model, str):
        raise PanelContractError("configured_model must be a string or None")
    case_t = None
    if case_id is not None:
        case_t = _bounded_text(case_id, 200)
        if case_t is None:
            raise PanelContractError("case_id must be a non-empty string or None")

    attr = _coerce_attribution(attribution)
    if attr is not None:
        if instance_id is not None and instance_id != attr.get("instance_id"):
            raise PanelContractError("instance_id disagrees with attribution")
        if configured_model is not None and configured_model != attr.get("configured_model"):
            raise PanelContractError("configured_model disagrees with attribution")

    returned_model: str | None = None
    attributed_model: str | None = None
    model_source: str | None = None
    synthetic_mock = False
    failure_cat: str | None = None
    failure_t: str | None = None
    failure_stage_t: str | None = None
    usage: dict[str, Any] | None = None

    if event == EVENT_ATTEMPT:
        if source not in ATTEMPT_SOURCES:
            raise PanelContractError("attempt events require source 'llm' or 'mock'")
        if outcome not in (OUTCOME_SUCCEEDED, OUTCOME_FAILED):
            raise PanelContractError("attempt events are succeeded or failed")
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            raise PanelContractError("attempt events require a 1-based integer attempt")
        if candidate_index is not None and (isinstance(candidate_index, bool) or not isinstance(candidate_index, int) or candidate_index < 1):
            raise PanelContractError("candidate_index must be a positive integer or None")
    else:
        if source not in SETTLEMENT_SOURCES:
            raise PanelContractError("settlement events require source llm|mock|cache|fallback|conservative")
        expected_outcome = {
            "llm": OUTCOME_SUCCEEDED,
            "mock": OUTCOME_SUCCEEDED,
            "cache": OUTCOME_SUCCEEDED,
            "fallback": OUTCOME_FAILED,
            "conservative": OUTCOME_SKIPPED,
        }[source]
        if outcome != expected_outcome:
            raise PanelContractError(f"settlement source {source!r} requires outcome {expected_outcome!r}")
        if attempt is not None or candidate_index is not None:
            raise PanelContractError("settlement events do not carry attempt ordinals")

    if outcome == OUTCOME_SUCCEEDED:
        if attr is None:
            raise PanelContractError("succeeded role usage requires model attribution")
        validated = _validated_attribution_fields(attr, source=source)
        instance_id = validated["instance_id"]
        configured_model = validated["configured_model"]
        returned_model = validated["returned_model"]
        attributed_model = validated["attributed_model"]
        model_source = validated["model_source"]
        synthetic_mock = validated["synthetic_mock"]
        usage = validated["usage"]
        if failure_category is not None or failure_type is not None or failure_stage is not None:
            raise PanelContractError("succeeded role usage must not carry failure fields")
    elif outcome == OUTCOME_FAILED:
        if event == EVENT_SETTLEMENT and source == "fallback":
            if attr is not None or instance_id is not None or configured_model is not None:
                raise PanelContractError("fallback settlement must not carry model identity or attribution")
        elif attr is not None:
            validated = _validated_attribution_fields(attr, source=source)
            instance_id = validated["instance_id"]
            configured_model = validated["configured_model"]
            returned_model = validated["returned_model"]
            attributed_model = validated["attributed_model"]
            model_source = validated["model_source"]
            synthetic_mock = validated["synthetic_mock"]
            usage = validated["usage"]
        else:
            # No response/attribution was available (call raised / binding
            # failed).  Never fall back to configured_model as actual.
            returned_model = None
            attributed_model = None
            model_source = None
            synthetic_mock = source == "mock"
        if failure_category is not None:
            if failure_category not in FAILURE_CATEGORIES:
                raise PanelContractError(f"unknown failure_category: {failure_category!r}")
            failure_cat = failure_category
        elif event == EVENT_ATTEMPT:
            raise PanelContractError("failed attempt events require failure_category")
        if failure_type is not None:
            failure_t = _safe_token(failure_type, "")
            if not failure_t:
                raise PanelContractError("failure_type must be a safe token")
        if failure_stage is not None:
            if failure_stage not in ("call", "validation"):
                raise PanelContractError(f"unknown failure_stage: {failure_stage!r}")
            failure_stage_t = failure_stage
    else:  # skipped
        if not (event == EVENT_SETTLEMENT and source == "conservative"):
            raise PanelContractError("only a conservative settlement may be skipped")
        if attr is not None or instance_id is not None or configured_model is not None:
            raise PanelContractError("skipped role usage must not carry model identity")
        if failure_category is not None or failure_type is not None or failure_stage is not None:
            raise PanelContractError("skipped role usage must not carry failure fields")
        instance_id = None
        configured_model = None

    event_dict: dict[str, Any] = {
        "role": role_t,
        "stage": stage_t,
        "event": event,
        "case_id": case_t,
        "attempt": attempt if event == EVENT_ATTEMPT else None,
        "candidate_index": candidate_index if event == EVENT_ATTEMPT else None,
        "instance_id": instance_id,
        "configured_model": configured_model,
        "returned_model": returned_model,
        "attributed_model": attributed_model,
        "model_source": model_source,
        "synthetic_mock": synthetic_mock,
        "outcome": outcome,
        "source": source,
        "failure_category": failure_cat,
        "failure_type": failure_t,
        "failure_stage": failure_stage_t,
        "usage": usage,
    }
    # Guarantee JSON-safety and key order stability.
    ordered = {key: event_dict[key] for key in ROLE_USAGE_KEYS}
    json.dumps(ordered, ensure_ascii=False, allow_nan=False)
    return ordered

__all__ = [
    "ATTEMPT_SOURCES",
    "AUTHORITATIVE",
    "CasePanel",
    "DEFAULT_SINGLE_PROVIDER_AGREEMENT",
    "DEFAULT_SINGLE_PROVIDER_STAR_CAP",
    "DEFAULT_TWO_PROVIDER_STAR_CAP",
    "DEFAULT_ZERO_PROVIDER_AGREEMENT",
    "DEFAULT_ZERO_PROVIDER_STAR_CAP",
    "EVENT_ATTEMPT",
    "EVENT_SETTLEMENT",
    "FAILURE_CATEGORIES",
    "LEGACY",
    "LIVE_COVERAGE_STATUSES",
    "MAX_ADOPTED_JUDGES",
    "ModelAttribution",
    "MultiOutputPanel",
    "OUTCOME_FAILED",
    "OUTCOME_SKIPPED",
    "OUTCOME_SUCCEEDED",
    "PanelCappedValues",
    "PanelCaps",
    "PanelContractError",
    "ROLE_USAGE_KEYS",
    "SETTLEMENT_SOURCES",
    "apply_panel_caps",
    "attribute_chat_response",
    "build_role_usage_event",
    "classify_role_failure",
    "is_authoritative_case",
    "is_authoritative_output",
    "is_live_judgment",
    "normalize_coverage_status",
    "resolve_case_panel",
    "resolve_multi_output_panel",
    "resolve_panel_caps",
    "resolve_panel_provider",
]
