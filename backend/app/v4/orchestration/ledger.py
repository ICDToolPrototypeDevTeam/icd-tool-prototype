# -*- coding: utf-8 -*-
"""Thread-safe per-run judge call ledger with atomic JSON persistence (F3-03).

The ledger stores **metadata only**: call lifecycle facts, sanitised/bounded
error text, adoption attribution and frozen case decisions with opaque cache
references.  It never stores prompts, request bodies, model outputs,
credentials or endpoints.

Authoritative state (a frozen :class:`CaseDecision` and its adoption /
ranks) is immutable once :meth:`JudgeLedger.freeze_case` succeeds.  Late
background outcomes of calls that were ``abandoned`` at decision time are
accepted only through the background-outcome update path:

* before the case is frozen, an abandoned call may truthfully transition to
  its real final state (``succeeded`` / ``failed`` / ``timed_out`` /
  ``cancelled``) while keeping ``adopted=False`` and no rank, also recording
  ``background_outcome`` / ``outcome_recorded_at``;
* after the case is frozen, the call's stored ``state`` and every other
  authoritative field stay untouched; only ``background_outcome`` and
  ``outcome_recorded_at`` are filled in (and only for a known call).

Everything here is stdlib-only.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import tempfile
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.v4.orchestration.contracts import (
    SAFE_MESSAGE_LIMIT,
    CallState,
    CaseDecision,
    CaseRaceResult,
    DecisionReason,
    Failure,
    is_secret_key_name,
    redact_text,
)

SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# Domain errors
# ---------------------------------------------------------------------------


class LedgerError(Exception):
    """Base class for ledger domain errors."""


class LedgerSchemaError(LedgerError, ValueError):
    """Persisted ledger JSON does not match schema_version=1."""


class UnsupportedSchemaVersion(LedgerSchemaError):
    """The file declares a schema version this code does not understand."""


class UnknownCallError(LedgerError, KeyError):
    """No call with the given identifier is registered."""


class InvalidTransitionError(LedgerError, ValueError):
    """A call state transition or argument is not legal."""


class FrozenCaseError(LedgerError, ValueError):
    """The case decision is frozen / attribution conflicts with authority."""


# ---------------------------------------------------------------------------
# Sanitising task metadata
# ---------------------------------------------------------------------------

_BODY_KEYS = {
    "messages",
    "message",
    "prompt",
    "prompts",
    "requestbody",
    "rawbody",
    "body",
    "request",
    "payload",
    "completion",
    "choices",
    "content",
    "contents",
}
_MAX_CONFIG_DEPTH = 16
_OUTCOME_VALUES = {
    CallState.SUCCEEDED.value,
    CallState.FAILED.value,
    CallState.TIMED_OUT.value,
    CallState.CANCELLED.value,
}
_FINAL_STATES = {
    CallState.SUCCEEDED,
    CallState.FAILED,
    CallState.TIMED_OUT,
    CallState.CANCELLED,
}
_RANKED_STATES = _FINAL_STATES
_CALL_FIELDS = (
    "call_id",
    "case_id",
    "provider",
    "revision",
    "state",
    "queued_at",
    "started_at",
    "finished_at",
    "error_type",
    "error_message",
    "error_category",
    "adopted",
    "rank",
    "adoption_rank",
    "abandoned_reason",
    "background_outcome",
    "outcome_recorded_at",
)
_CALL_REQUIRED_ON_LOAD = (
    "call_id",
    "case_id",
    "provider",
    "revision",
    "state",
    "queued_at",
    "started_at",
    "finished_at",
    "error_type",
    "error_message",
    "adopted",
    "rank",
    "abandoned_reason",
    "background_outcome",
    "outcome_recorded_at",
)
_CASE_FIELDS = (
    "case_id",
    "candidates",
    "target",
    "adopted_order",
    "judge_order",
    "decision",
    "decided_at",
    "revision",
    "cache_refs",
    "frozen",
)


def _sensitive_key(key: str) -> tuple[bool, bool]:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    if normalized in _BODY_KEYS or normalized.endswith("body") or normalized.endswith("messages") or normalized.endswith("prompt"):
        return False, True
    # Shared with free-text redaction: every token-shaped key is sensitive
    # unless it is tight non-secret accounting metadata.
    if is_secret_key_name(key):
        return True, False
    return False, False


_TASK_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_TASK_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TASK_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_TASK_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,127}$")
_REVISION_KEY_NAMES = frozenset({
    "revision",
    "contentrevision",
    "taskrevision",
    "snapshotrevision",
    "configrevision",
    "modelrevision",
    "policyrevision",
})
_DIRECT_ID_KEY_NAMES = frozenset({"modelid", "instanceid", "providerid", "judgeid", "candidateid"})
_ID_LIST_PATH_NAMES = frozenset({"judgecandidates", "modelids", "instanceids", "candidateids", "providerids", "judgeorder"})


def _norm_path_segment(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _is_safe_task_metadata_string(value: str, key: str, path: tuple[str, ...]) -> bool:
    """Preserve known structured, non-secret task metadata during sanitisation.

    Only self-describing digests (``sha256:<64 lowercase hex>``), validated
    instance/model-id values in recognised snapshot identity slots, and safe
    revision strings under recognised revision keys are preserved verbatim.
    Everything else still goes through the generic ``redact_text`` (so opaque
    or unlabeled long values, tokens and endpoints remain masked).  Generic
    free-text redaction elsewhere is intentionally NOT relaxed.
    """
    if _TASK_DIGEST_RE.match(value):
        return True
    key_norm = _norm_path_segment(key) if key else ""
    path_norm = tuple(_norm_path_segment(segment) for segment in path)
    if key_norm in _REVISION_KEY_NAMES:
        if re.match(r"^[A-Za-z0-9][A-Za-z0-9._:+-]{0,127}$", value):
            return True
    if _TASK_INSTANCE_ID_RE.match(value):
        if key_norm in _DIRECT_ID_KEY_NAMES:
            return True
        parent = path_norm[:-1] if path_norm else ()
        if key_norm == "id" and "models" in parent:
            return True
        if key_norm in {"id", "displayname", "model"} and "models" in parent:
            if key_norm == "id":
                return True
            if key_norm == "displayname" and _TASK_SAFE_NAME_RE.match(value):
                return True
            if key_norm == "model" and _TASK_MODEL_NAME_RE.match(value):
                return True
        if path and path[-1] == "[]":
            if any(segment in _ID_LIST_PATH_NAMES for segment in parent):
                return True
            if "roles" in parent:
                return True
    return False


def _sanitize_config(
    value: Any,
    *,
    depth: int = 0,
    seen: frozenset[int] = frozenset(),
    path: tuple[str, ...] = (),
    key: str = "",
) -> Any:
    if depth > _MAX_CONFIG_DEPTH:
        return "<max-depth>"
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        if _is_safe_task_metadata_string(value, key, path):
            return value
        return redact_text(value, limit=512)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise LedgerError("task_config contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        if id(value) in seen:
            raise LedgerError("task_config contains a reference cycle")
        next_seen = seen | {id(value)}
        result: dict[str, Any] = {}
        for raw_key, item in value.items():
            item_key = raw_key if isinstance(raw_key, str) else str(raw_key)
            redact_value, omit_value = _sensitive_key(item_key)
            if redact_value:
                result[item_key] = "***"
            elif omit_value:
                result[item_key] = "<omitted>"
            else:
                result[item_key] = _sanitize_config(
                    item,
                    depth=depth + 1,
                    seen=next_seen,
                    path=path + (item_key,),
                    key=item_key,
                )
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        if id(value) in seen:
            raise LedgerError("task_config contains a reference cycle")
        next_seen = seen | {id(value)}
        items = value if isinstance(value, (list, tuple)) else sorted(value, key=repr)
        return [
            _sanitize_config(item, depth=depth + 1, seen=next_seen, path=path + ("[]",), key=key)
            for item in items
        ]
    raise LedgerError(f"task_config contains non-JSON metadata value of type {type(value).__name__}")


def _finite(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidTransitionError(f"{field} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise InvalidTransitionError(f"{field} must be finite")
    return 0.0 if number == 0 else number


def _bounded_reason(value: Any) -> str:
    return redact_text(value if value not in (None, "") else "abandoned", limit=80)


class JudgeLedger:
    """Thread-safe call ledger for one judge run (schema_version = 1)."""

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def __init__(self, task_config: Mapping[str, Any]) -> None:
        sanitized = _sanitize_config(task_config)
        if not isinstance(sanitized, dict):
            raise LedgerError("task_config must be a mapping")
        try:
            json.dumps(sanitized, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise LedgerError(f"task_config is not JSON-serialisable: {type(exc).__name__}") from None
        self._lock = threading.RLock()
        self._task_config = sanitized
        self._calls: dict[str, dict[str, Any]] = {}
        self._cases: dict[str, dict[str, Any]] = {}
        self._attribution: dict[str, tuple[str, ...]] = {}
        self._abandoned_at: dict[str, float | None] = {}
        self._roles: dict[str, Any] = {}
        self._next_seq = 1

    @classmethod
    def new_run(cls, task_config: Mapping[str, Any]) -> "JudgeLedger":
        """Create an empty ledger for a run described by non-secret metadata."""
        if not isinstance(task_config, Mapping):
            raise LedgerError("task_config must be a mapping")
        return cls(task_config)

    # ------------------------------------------------------------------
    # Call registration / lookup
    # ------------------------------------------------------------------
    def register_call(
        self,
        case_id: str,
        provider: str,
        revision: str,
        *,
        queued_at: float,
    ) -> str:
        if not isinstance(case_id, str) or not case_id.strip():
            raise LedgerError("case_id must be a non-empty string")
        if not isinstance(provider, str) or not provider.strip():
            raise LedgerError("provider must be a non-empty string")
        if not isinstance(revision, str):
            raise LedgerError("revision must be a string")
        when = _finite(queued_at, "queued_at")
        with self._lock:
            if case_id in self._cases:
                raise FrozenCaseError(f"case {case_id!r} is frozen; cannot register more calls")
            call_id = self._allocate_call_id_locked()
            self._calls[call_id] = {
                "call_id": call_id,
                "case_id": case_id,
                "provider": provider,
                "revision": revision,
                "state": CallState.QUEUED,
                "queued_at": when,
                "started_at": None,
                "finished_at": None,
                "error_type": None,
                "error_message": None,
                "error_category": None,
                "adopted": False,
                "rank": None,
                "adoption_rank": None,
                "abandoned_reason": None,
                "background_outcome": None,
                "outcome_recorded_at": None,
            }
            return call_id

    def _allocate_call_id_locked(self) -> str:
        while True:
            candidate = f"call-{self._next_seq:06d}"
            self._next_seq += 1
            if candidate not in self._calls:
                return candidate

    def _call_locked(self, call_id: str) -> dict[str, Any]:
        try:
            return self._calls[call_id]
        except (KeyError, TypeError):
            raise UnknownCallError(f"unknown call_id: {call_id!r}") from None

    @staticmethod
    def _public_call(record: Mapping[str, Any]) -> dict[str, Any]:
        return {field: record[field] for field in _CALL_FIELDS if field in record}

    def record_for(self, call_id: str) -> dict[str, Any]:
        """Return a defensive plain-dict copy of one call record."""
        with self._lock:
            return self._public_call(self._call_locked(call_id))

    # ------------------------------------------------------------------
    # Transition validation helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _manual_adoption(call: Mapping[str, Any], adopted: Any, rank: Any, *, attribution: tuple[str, ...] | None) -> None:
        if adopted is not None and not isinstance(adopted, bool):
            raise InvalidTransitionError("adopted must be a bool or None")
        if rank is not None:
            if isinstance(rank, bool) or not isinstance(rank, int) or rank < 1:
                raise InvalidTransitionError("rank must be a positive integer or None")
        if adopted is None:
            if rank is not None:
                raise InvalidTransitionError("rank requires adopted=True")
            return
        if adopted is False:
            if rank is not None:
                raise InvalidTransitionError("rank requires adopted=True")
            return
        # adopted is True
        if rank is None:
            raise InvalidTransitionError("adopted=True requires an adoption rank")
        if attribution is not None:
            provider = call["provider"]
            if provider not in attribution or attribution.index(provider) + 1 != rank:
                raise FrozenCaseError(
                    f"adoption rank {rank} for provider {provider!r} conflicts with authoritative attribution"
                )
        elif call.get("adopted") and call.get("rank") != rank:
            raise FrozenCaseError("adoption rank conflicts with previously recorded attribution")

    @staticmethod
    def _set_error(call: dict[str, Any], error: Failure | None) -> None:
        if error is None:
            call["error_type"] = None
            call["error_message"] = None
            call["error_category"] = None
            return
        message = redact_text(error.message, limit=SAFE_MESSAGE_LIMIT)
        error_type = redact_text(error.error_type or error.category.name, limit=80)
        call["error_type"] = error_type
        call["error_message"] = message
        call["error_category"] = error.category.value

    def _apply_background_completion(
        self,
        call: dict[str, Any],
        target: CallState,
        at: float,
        *,
        error: Failure | None,
        adopted: Any,
        rank: Any,
        background_outcome: str | None,
        frozen: bool,
        recorded_at: float | None = None,
    ) -> None:
        if target not in _FINAL_STATES:
            raise InvalidTransitionError(
                f"abandoned call can only record a final background outcome, got {getattr(target, 'value', target)!r}"
            )
        if adopted is True or rank is not None:
            raise FrozenCaseError("an abandoned call can never become adopted or receive a rank")
        outcome = target.value if background_outcome is None else background_outcome
        if outcome not in _OUTCOME_VALUES:
            raise InvalidTransitionError(f"invalid background_outcome: {background_outcome!r}")
        if outcome != target.value:
            raise InvalidTransitionError("background_outcome must match the call's real final state")
        if target in (CallState.SUCCEEDED, CallState.CANCELLED) and error is not None:
            raise InvalidTransitionError("successful/cancelled background outcome cannot carry an error")
        if target is CallState.CANCELLED and error is not None:
            raise InvalidTransitionError("cancelled call cannot carry a model error")
        if target is CallState.SUCCEEDED and background_outcome not in (None, "succeeded"):
            raise InvalidTransitionError("successful background outcome must be 'succeeded'")
        recorded = call["background_outcome"]
        # ``at`` is the *actual completion timestamp* sampled by the worker.
        # Abandonment bookkeeping may happen slightly later; ``recorded_at``
        # (the observation/recording instant) is what must not precede
        # abandonment.  Direct callers that omit recorded_at get a conservative
        # fallback of max(actual completion, abandonment time).
        abandoned_at = self._abandoned_at.get(call["call_id"])
        actual_at = at
        if recorded_at is None:
            recorded_when = actual_at if abandoned_at is None or actual_at >= abandoned_at else abandoned_at
        else:
            recorded_when = recorded_at
            if abandoned_at is not None and recorded_when < abandoned_at:
                raise InvalidTransitionError("background outcome recording time precedes abandonment")
        if recorded_when < actual_at:
            raise InvalidTransitionError("background outcome recording time precedes actual completion")
        if frozen:
            if recorded is not None:
                if recorded == outcome and call["outcome_recorded_at"] == recorded_when:
                    return  # identical retry is idempotent
                if recorded == outcome:
                    # same outcome with a later timestamp: keep the first recorded instant
                    return
                raise FrozenCaseError(
                    f"background outcome already recorded as {recorded!r}; frozen ledger cannot be rewritten"
                )
            # ONLY these two telemetry fields may change after freeze.
            call["background_outcome"] = outcome
            call["outcome_recorded_at"] = recorded_when
            return
        # Unfrozen abandoned call: record the truthful final state too.
        # finished_at keeps the real completion instant; outcome_recorded_at is
        # the later observation instant.
        if recorded is not None:
            if recorded == outcome:
                return
            raise FrozenCaseError(
                f"background outcome already recorded as {recorded!r}; cannot rewrite to {outcome!r}"
            )
        call["state"] = target
        call["finished_at"] = actual_at
        call["outcome_recorded_at"] = recorded_when
        call["background_outcome"] = outcome
        call["adopted"] = False
        call["rank"] = None
        call["adoption_rank"] = None
        if target in (CallState.FAILED, CallState.TIMED_OUT):
            self._set_error(call, error)
        else:
            self._set_error(call, None)

    # ------------------------------------------------------------------
    # Public transition
    # ------------------------------------------------------------------
    def transition(
        self,
        call_id: str,
        state: CallState | str,
        *,
        at: float,
        error: Failure | None = None,
        adopted: bool | None = None,
        rank: int | None = None,
        background_outcome: str | None = None,
        abandoned_reason: str | None = None,
        recorded_at: float | None = None,
    ) -> None:
        """Record a legal lifecycle transition for a known call.

        ``recorded_at`` is optional and only valid for the background outcome
        of an abandoned call: it is the observation/recording timestamp written
        to ``outcome_recorded_at`` (``at`` stays the actual completion time).
        """
        when = _finite(at, "at")
        recorded_when = None if recorded_at is None else _finite(recorded_at, "recorded_at")
        try:
            target = state if isinstance(state, CallState) else CallState(state)
        except (ValueError, TypeError):
            raise InvalidTransitionError(f"invalid call state: {state!r}") from None
        if error is not None and not isinstance(error, Failure):
            raise InvalidTransitionError("error must be a Failure or None")
        if background_outcome is not None and not isinstance(background_outcome, str):
            raise InvalidTransitionError("background_outcome must be a string or None")
        if adopted is not None and not isinstance(adopted, bool):
            raise InvalidTransitionError("adopted must be a bool or None")
        if rank is not None and (isinstance(rank, bool) or not isinstance(rank, int) or rank < 1):
            raise InvalidTransitionError("rank must be a positive integer or None")
        with self._lock:
            call = self._call_locked(call_id)
            case_id = call["case_id"]
            frozen = case_id in self._cases
            current: CallState = call["state"]
            attribution = self._attribution.get(case_id)

            if recorded_when is not None and current is not CallState.ABANDONED:
                raise InvalidTransitionError("recorded_at is only valid for a background outcome of an abandoned call")

            if current is CallState.ABANDONED:
                self._apply_background_completion(
                    call,
                    target,
                    when,
                    error=error,
                    adopted=adopted,
                    rank=rank,
                    background_outcome=background_outcome,
                    frozen=frozen,
                    recorded_at=recorded_when,
                )
                return

            if frozen:
                if adopted is True or rank is not None:
                    raise FrozenCaseError(f"case {case_id!r} is frozen; adoption/rank cannot be modified")
                raise FrozenCaseError(
                    f"case {case_id!r} is frozen; call {call_id!r} cannot transition from {current.value!r} to {target.value!r}"
                )

            manual = adopted is True or rank is not None or adopted is False
            if manual:
                self._manual_adoption(call, adopted, rank, attribution=attribution)

            if current is CallState.QUEUED:
                if target is CallState.RUNNING:
                    if background_outcome is not None:
                        raise InvalidTransitionError("background_outcome is only valid for a terminal/abandoned outcome")
                    if error is not None:
                        raise InvalidTransitionError("a running call cannot carry an error")
                    if adopted is True or rank is not None:
                        raise InvalidTransitionError("adoption can only be recorded on a succeeded call")
                    if when < call["queued_at"]:
                        raise InvalidTransitionError("started_at cannot precede queued_at")
                    call["state"] = CallState.RUNNING
                    call["started_at"] = when
                    return
                if target is CallState.CANCELLED:
                    if background_outcome is not None:
                        raise InvalidTransitionError("background_outcome is only valid for an abandoned call")
                    if error is not None:
                        raise InvalidTransitionError("cancelled call cannot carry a model error")
                    if adopted is True or rank is not None:
                        raise InvalidTransitionError("a never-started cancelled call cannot be adopted")
                    if when < call["queued_at"]:
                        raise InvalidTransitionError("finished_at cannot precede queued_at")
                    call["state"] = CallState.CANCELLED
                    call["finished_at"] = when
                    call["adopted"] = False
                    return
                raise InvalidTransitionError(
                    f"illegal transition for call {call_id!r}: queued -> {target.value}"
                )

            if current is CallState.RUNNING:
                if target not in _RANKED_STATES and target is not CallState.ABANDONED:
                    raise InvalidTransitionError(
                        f"illegal transition for call {call_id!r}: running -> {target.value}"
                    )
                started_at = call["started_at"]
                if started_at is not None and when < started_at:
                    raise InvalidTransitionError("transition time cannot precede started_at")
                if target is CallState.ABANDONED:
                    if error is not None:
                        raise InvalidTransitionError("abandoned call is not a model failure; error must be None")
                    if adopted is True or rank is not None or adopted is False:
                        if adopted is True or rank is not None:
                            raise InvalidTransitionError("an abandoned call can never be adopted")
                    if background_outcome is not None:
                        raise InvalidTransitionError("background_outcome is only valid for the later real outcome")
                    call["state"] = CallState.ABANDONED
                    call["abandoned_reason"] = _bounded_reason(abandoned_reason)
                    self._abandoned_at[call_id] = when
                    call["adopted"] = False
                    call["rank"] = None
                    call["adoption_rank"] = None
                    return
                if target is CallState.SUCCEEDED:
                    if error is not None:
                        raise InvalidTransitionError("successful call cannot carry an error")
                    if background_outcome not in (None, "succeeded"):
                        raise InvalidTransitionError("background_outcome must be 'succeeded' for a successful call")
                    if when < call["queued_at"]:
                        raise InvalidTransitionError("finished_at cannot precede queued_at")
                    call["state"] = CallState.SUCCEEDED
                    call["finished_at"] = when
                    self._set_error(call, None)
                    if adopted is True:
                        call["adopted"] = True
                        call["rank"] = rank
                        call["adoption_rank"] = rank
                    elif adopted is False:
                        call["adopted"] = False
                        call["rank"] = None
                        call["adoption_rank"] = None
                    if background_outcome == "succeeded":
                        call["background_outcome"] = "succeeded"
                        call["outcome_recorded_at"] = when
                    return
                if target in (CallState.FAILED, CallState.TIMED_OUT):
                    if adopted is True or rank is not None:
                        raise InvalidTransitionError("failed/timed-out call cannot be adopted")
                    if adopted is False:
                        call["adopted"] = False
                    if background_outcome is not None and background_outcome != target.value:
                        raise InvalidTransitionError("background_outcome must match the terminal state")
                    call["state"] = target
                    call["finished_at"] = when
                    self._set_error(call, error)
                    if background_outcome == target.value:
                        call["background_outcome"] = background_outcome
                        call["outcome_recorded_at"] = when
                    return
                if target is CallState.CANCELLED:
                    if error is not None:
                        raise InvalidTransitionError("cancelled call cannot carry a model error")
                    if adopted is True or rank is not None:
                        raise InvalidTransitionError("cancelled call cannot be adopted")
                    if background_outcome not in (None, "cancelled"):
                        raise InvalidTransitionError("background_outcome must be 'cancelled' for a cancelled call")
                    call["state"] = CallState.CANCELLED
                    call["finished_at"] = when
                    self._set_error(call, None)
                    if background_outcome == "cancelled":
                        call["background_outcome"] = "cancelled"
                        call["outcome_recorded_at"] = when
                    return

            # current is a terminal final state (SUCCEEDED/FAILED/TIMED_OUT/CANCELLED)
            raise InvalidTransitionError(
                f"illegal transition for call {call_id!r}: {current.value} is terminal, cannot become {target.value}"
            )

    # ------------------------------------------------------------------
    # Adoption attribution / freezing authority
    # ------------------------------------------------------------------
    def _attribute_locked(self, case_id: str, adopted_order: tuple[str, ...]) -> None:
        if case_id in self._cases:
            raise FrozenCaseError(f"case {case_id!r} is frozen; adoption cannot be changed")
        calls = [c for c in self._calls.values() if c["case_id"] == case_id]
        chosen: dict[str, dict[str, Any]] = {}
        for provider in adopted_order:
            matches = [c for c in calls if c["provider"] == provider and c["state"] is CallState.SUCCEEDED]
            if len(matches) != 1:
                raise FrozenCaseError(
                    f"adopted provider {provider!r} must have exactly one succeeded call in case {case_id!r} (found {len(matches)})"
                )
            chosen[provider] = matches[0]
        for call in calls:
            if call.get("adopted"):
                provider = call["provider"]
                if provider not in chosen:
                    raise FrozenCaseError(
                        f"call {call['call_id']!r} is marked adopted but provider {provider!r} is not in the authoritative adopted order"
                    )
                expected_rank = adopted_order.index(provider) + 1
                if call.get("rank") != expected_rank:
                    raise FrozenCaseError(
                        f"call {call['call_id']!r} rank {call.get('rank')!r} conflicts with authoritative rank {expected_rank}"
                    )
        existing = self._attribution.get(case_id)
        if existing is not None and existing != adopted_order:
            raise FrozenCaseError(
                f"case {case_id!r} adoption was already attributed as {list(existing)!r}; cannot change to {list(adopted_order)!r}"
            )
        for call in calls:
            provider = call["provider"]
            if provider in chosen and call is chosen[provider]:
                call["adopted"] = True
                call["rank"] = adopted_order.index(provider) + 1
                call["adoption_rank"] = call["rank"]
            else:
                call["adopted"] = False
                call["rank"] = None
                call["adoption_rank"] = None
        self._attribution[case_id] = adopted_order

    def attribute_adoption(self, case_id: str, adopted_order: tuple[str, ...] | list[str]) -> None:
        """Attribute an unfrozen case's succeeded calls to adopted ranks.

        The scheduler uses this when a race reaches its terminal decision so
        call records carry ``adopted``/``rank``; it never freezes authority.
        """
        if not isinstance(case_id, str) or not case_id.strip():
            raise LedgerError("case_id must be a non-empty string")
        if isinstance(adopted_order, (str, bytes)) or not isinstance(adopted_order, (tuple, list)):
            raise LedgerError("adopted_order must be a sequence of provider names")
        order = tuple(adopted_order)
        if any(not isinstance(p, str) for p in order) or len(set(order)) != len(order):
            raise LedgerError("adopted_order must contain unique provider names")
        with self._lock:
            self._attribute_locked(case_id, order)

    def freeze_case(
        self,
        result: CaseRaceResult,
        cache_refs: Mapping[str, str] | None = None,
    ) -> None:
        """Freeze the authoritative decision/adoption for ``result.decision``."""
        if not isinstance(result, CaseRaceResult):
            raise LedgerError("freeze_case requires a CaseRaceResult")
        decision = result.decision
        if cache_refs is None:
            refs: dict[str, str] = {}
        else:
            if not isinstance(cache_refs, Mapping):
                raise LedgerError("cache_refs must be a mapping of provider -> opaque reference")
            refs = {}
            for key, value in cache_refs.items():
                if not isinstance(key, str) or not isinstance(value, str):
                    raise LedgerError("cache_refs keys and values must be strings")
                if len(value) > 1024 or any(ord(ch) < 32 for ch in value):
                    raise LedgerError("cache_refs values must be bounded printable references")
                refs[key] = value
        case_id = decision.case_id
        with self._lock:
            if case_id in self._cases:
                raise FrozenCaseError(f"case {case_id!r} is already frozen; decision is immutable")
            calls = [c for c in self._calls.values() if c["case_id"] == case_id]
            unfinished = [c["call_id"] for c in calls if c["state"] in (CallState.QUEUED, CallState.RUNNING)]
            if unfinished:
                raise FrozenCaseError(
                    f"cannot freeze case {case_id!r} while calls are unfinished: {unfinished!r}"
                )
            foreign = sorted({c["provider"] for c in calls if c["provider"] not in decision.candidates})
            if foreign:
                raise FrozenCaseError(
                    f"case {case_id!r} has calls for providers outside the decision candidates: {foreign!r}"
                )
            self._attribute_locked(case_id, decision.adopted_order)
            self._cases[case_id] = {
                "case_id": decision.case_id,
                "candidates": list(decision.candidates),
                "target": decision.target,
                "adopted_order": list(decision.adopted_order),
                "judge_order": list(decision.judge_order),
                "decision": decision.decision.value,
                "decided_at": decision.decided_at,
                "revision": decision.revision,
                "cache_refs": dict(refs),
                "frozen": True,
            }

    # ------------------------------------------------------------------
    # Snapshots
    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        """Return a fresh, JSON-serialisable, defensive copy of the ledger."""
        with self._lock:
            calls: dict[str, dict[str, Any]] = {}
            for call_id, record in self._calls.items():
                public = self._public_call(record)
                public["state"] = record["state"].value
                calls[call_id] = public
            return {
                "schema_version": SCHEMA_VERSION,
                "task_config": copy.deepcopy(self._task_config),
                "calls": calls,
                "cases": copy.deepcopy(self._cases),
                "roles": copy.deepcopy(self._roles),
            }

    # ------------------------------------------------------------------
    # Atomic persistence
    # ------------------------------------------------------------------
    def atomic_write(self, path: Path | str) -> None:
        """Deterministically serialise and atomically replace ``path``.

        Serialization happens fully in memory first.  The payload is written
        to a uniquely named temporary file in the *same directory*, flushed
        and fsynced, then swapped in with :func:`os.replace`.  Any failure
        leaves an existing valid file untouched and removes the temp file.
        """
        target = Path(path)
        with self._lock:
            snapshot = self.snapshot()
        # Serialization failure happens before any file is opened/truncated.
        payload = json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        data = (payload + "\n").encode("utf-8")
        parent = target.parent if str(target.parent) else Path(".")
        temp_name: str | None = None
        fd: int | None = None
        try:
            fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(parent))
            try:
                handle = os.fdopen(fd, "wb")
            except BaseException:
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
                raise
            fd = None
            with handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            # On Windows a concurrent reader can make the atomic rename fail
            # transiently with PermissionError; retry briefly.  Other OSErrors
            # (and the final attempt) propagate immediately.
            attempts = 200 if os.name == "nt" else 1
            for attempt in range(attempts):
                try:
                    os.replace(temp_name, str(target))
                    break
                except PermissionError:
                    if attempt + 1 >= attempts:
                        raise
                    import time as _time

                    _time.sleep(0.002)
            temp_name = None
        finally:
            if temp_name is not None:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass

    # ------------------------------------------------------------------
    # Loading / schema validation
    # ------------------------------------------------------------------
    @classmethod
    def _from_snapshot(cls, data: Any) -> "JudgeLedger":
        def fail(message: str) -> "LedgerSchemaError | UnsupportedSchemaVersion":
            return LedgerSchemaError(message)

        if not isinstance(data, dict):
            raise LedgerSchemaError("ledger root must be a JSON object")
        core_required = ("schema_version", "task_config", "calls", "cases")
        missing = [field for field in core_required if field not in data]
        if missing:
            raise LedgerSchemaError(f"ledger file missing required top-level field(s): {', '.join(missing)}")
        allowed = {"schema_version", "task_config", "calls", "cases", "roles"}
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise LedgerSchemaError(f"ledger file has unknown top-level field(s): {', '.join(unknown)}")
        version = data["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int):
            raise LedgerSchemaError(f"schema_version must be integer 1, got {version!r}")
        if version != SCHEMA_VERSION:
            raise UnsupportedSchemaVersion(
                f"unsupported ledger schema_version {version!r}; only schema_version {SCHEMA_VERSION} is supported"
            )
        if not isinstance(data["task_config"], dict):
            raise LedgerSchemaError("task_config must be a JSON object")
        try:
            config = _sanitize_config(data["task_config"])
            json.dumps(config, allow_nan=False)
        except LedgerError as exc:
            raise LedgerSchemaError(f"task_config is invalid: {exc}") from None
        roles = data.get("roles", {})
        if not isinstance(roles, dict):
            raise LedgerSchemaError("roles must be a JSON object")
        try:
            json.dumps(roles, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise LedgerSchemaError(f"roles is not JSON-serialisable: {type(exc).__name__}") from None
        if not isinstance(data["calls"], dict):
            raise LedgerSchemaError("calls must be a JSON object keyed by call_id")
        if not isinstance(data["cases"], dict):
            raise LedgerSchemaError("cases must be a JSON object keyed by case_id")

        obj = cls.__new__(cls)
        obj._lock = threading.RLock()
        obj._task_config = config
        obj._calls = {}
        obj._cases = {}
        obj._attribution = {}
        obj._abandoned_at = {}
        obj._roles = copy.deepcopy(roles)

        # ---- calls -------------------------------------------------
        for call_id, raw in data["calls"].items():
            if not isinstance(call_id, str) or not call_id:
                raise LedgerSchemaError(f"call key must be a non-empty string, got {call_id!r}")
            if not isinstance(raw, dict):
                raise LedgerSchemaError(f"call {call_id!r} must be a JSON object")
            for field in _CALL_REQUIRED_ON_LOAD:
                if field not in raw:
                    raise LedgerSchemaError(f"call {call_id!r} missing required field {field!r}")
            unknown_call = sorted(set(raw) - set(_CALL_FIELDS))
            if unknown_call:
                raise LedgerSchemaError(f"call {call_id!r} has unknown field(s): {', '.join(unknown_call)}")
            if raw["call_id"] != call_id:
                raise LedgerSchemaError(f"call {call_id!r} field 'call_id' is {raw['call_id']!r}; does not match its key")
            for field in ("case_id", "provider"):
                if not isinstance(raw[field], str) or not raw[field].strip():
                    raise LedgerSchemaError(f"call {call_id!r} field {field!r} must be a non-empty string")
            if not isinstance(raw["revision"], str):
                raise LedgerSchemaError(f"call {call_id!r} field 'revision' must be a string")
            try:
                state = raw["state"] if isinstance(raw["state"], CallState) else CallState(raw["state"])
            except (ValueError, TypeError):
                raise LedgerSchemaError(
                    f"call {call_id!r} has invalid state {raw['state']!r}; allowed: {[s.value for s in CallState]}"
                ) from None

            def load_time(value: Any, field: str, *, required: bool) -> float | None:
                if value is None:
                    if required:
                        raise LedgerSchemaError(f"call {call_id!r} field {field!r} must be a number")
                    return None
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                    raise LedgerSchemaError(f"call {call_id!r} field {field!r} must be a finite number or null")
                return float(value)

            queued_at = load_time(raw["queued_at"], "queued_at", required=True)
            started_at = load_time(raw["started_at"], "started_at", required=False)
            finished_at = load_time(raw["finished_at"], "finished_at", required=False)
            outcome_at = load_time(raw["outcome_recorded_at"], "outcome_recorded_at", required=False)
            if started_at is not None and started_at < queued_at:
                raise LedgerSchemaError(f"call {call_id!r} started_at precedes queued_at")
            if finished_at is not None and started_at is not None and finished_at < started_at:
                raise LedgerSchemaError(f"call {call_id!r} finished_at precedes started_at")
            if finished_at is not None and finished_at < queued_at:
                raise LedgerSchemaError(f"call {call_id!r} finished_at precedes queued_at")
            adopted_value = raw["adopted"]
            if not isinstance(adopted_value, bool):
                raise LedgerSchemaError(f"call {call_id!r} field 'adopted' must be a bool")
            rank_value = raw["rank"]
            if rank_value is not None and (isinstance(rank_value, bool) or not isinstance(rank_value, int) or rank_value < 1):
                raise LedgerSchemaError(f"call {call_id!r} field 'rank' must be a positive integer or null")
            adoption_rank = raw.get("adoption_rank", rank_value)
            if adoption_rank is not None and (isinstance(adoption_rank, bool) or not isinstance(adoption_rank, int) or adoption_rank < 1):
                raise LedgerSchemaError(f"call {call_id!r} field 'adoption_rank' must be a positive integer or null")
            if adoption_rank != rank_value:
                raise LedgerSchemaError(f"call {call_id!r} fields 'rank' and 'adoption_rank' disagree")
            # lifecycle consistency between state and timestamps
            if state is CallState.QUEUED:
                if started_at is not None:
                    raise LedgerSchemaError(f"call {call_id!r} is queued but has started_at")
                if finished_at is not None:
                    raise LedgerSchemaError(f"call {call_id!r} is queued but has finished_at")
            elif state is CallState.RUNNING:
                if started_at is None:
                    raise LedgerSchemaError(f"call {call_id!r} is running without started_at")
                if finished_at is not None:
                    raise LedgerSchemaError(f"call {call_id!r} is running but has finished_at")
            elif state in (CallState.SUCCEEDED, CallState.FAILED, CallState.TIMED_OUT):
                if started_at is None:
                    raise LedgerSchemaError(f"call {call_id!r} is {state.value} without started_at")
                if finished_at is None:
                    raise LedgerSchemaError(f"call {call_id!r} is {state.value} without finished_at")
            elif state is CallState.CANCELLED:
                if finished_at is None:
                    raise LedgerSchemaError(f"call {call_id!r} is cancelled without finished_at")
            elif state is CallState.ABANDONED:
                if started_at is None:
                    raise LedgerSchemaError(f"call {call_id!r} is abandoned without started_at")
                if finished_at is not None:
                    raise LedgerSchemaError(f"call {call_id!r} is abandoned but has finished_at")
            if adopted_value:
                if state is not CallState.SUCCEEDED or rank_value is None:
                    raise LedgerSchemaError(
                        f"call {call_id!r} is adopted but is not a ranked succeeded call"
                    )
            elif rank_value is not None:
                raise LedgerSchemaError(f"call {call_id!r} has a rank but adopted is false")
            for field in ("error_type", "error_message", "error_category", "abandoned_reason", "background_outcome"):
                value = raw[field]
                if value is not None and not isinstance(value, str):
                    raise LedgerSchemaError(f"call {call_id!r} field {field!r} must be a string or null")
            if raw["error_message"] is not None and len(raw["error_message"]) > SAFE_MESSAGE_LIMIT + 8:
                raise LedgerSchemaError(f"call {call_id!r} error_message exceeds the bounded safe limit")
            if raw["error_type"] is not None and len(raw["error_type"]) > 96:
                raise LedgerSchemaError(f"call {call_id!r} error_type exceeds the bounded safe limit")
            category_value = raw.get("error_category")
            if category_value is not None:
                from app.v4.orchestration.contracts import ErrorCategory

                try:
                    ErrorCategory(category_value)
                except (ValueError, TypeError):
                    raise LedgerSchemaError(f"call {call_id!r} has invalid error_category {category_value!r}") from None
            outcome_value = raw["background_outcome"]
            if outcome_value is not None and outcome_value not in _OUTCOME_VALUES:
                raise LedgerSchemaError(
                    f"call {call_id!r} has invalid background_outcome {outcome_value!r}; allowed: {sorted(_OUTCOME_VALUES)}"
                )
            if outcome_value is not None and outcome_at is None:
                raise LedgerSchemaError(f"call {call_id!r} has background_outcome without outcome_recorded_at")
            if outcome_at is not None and outcome_value is None:
                raise LedgerSchemaError(f"call {call_id!r} has outcome_recorded_at without background_outcome")
            if outcome_at is not None and finished_at is not None and outcome_at < finished_at:
                raise LedgerSchemaError(f"call {call_id!r} outcome_recorded_at precedes finished_at")
            if raw["abandoned_reason"] is not None and len(raw["abandoned_reason"]) > 96:
                raise LedgerSchemaError(f"call {call_id!r} abandoned_reason exceeds the bounded safe limit")
            if state is CallState.ABANDONED and not raw["abandoned_reason"]:
                raise LedgerSchemaError(f"call {call_id!r} is abandoned but has no abandoned_reason")
            record = {
                "call_id": call_id,
                "case_id": raw["case_id"],
                "provider": raw["provider"],
                "revision": raw["revision"],
                "state": state,
                "queued_at": queued_at,
                "started_at": started_at,
                "finished_at": finished_at,
                "error_type": raw["error_type"],
                "error_message": raw["error_message"],
                "error_category": raw.get("error_category"),
                "adopted": adopted_value,
                "rank": rank_value,
                "adoption_rank": rank_value,
                "abandoned_reason": raw["abandoned_reason"],
                "background_outcome": outcome_value,
                "outcome_recorded_at": outcome_at,
            }
            obj._calls[call_id] = record
            obj._abandoned_at[call_id] = None

        # ---- frozen cases -----------------------------------------
        for case_id, raw in data["cases"].items():
            if not isinstance(case_id, str) or not case_id:
                raise LedgerSchemaError(f"case key must be a non-empty string, got {case_id!r}")
            if not isinstance(raw, dict):
                raise LedgerSchemaError(f"case {case_id!r} must be a JSON object")
            for field in _CASE_FIELDS:
                if field not in raw:
                    raise LedgerSchemaError(f"case {case_id!r} missing required field {field!r}")
            unknown_case = sorted(set(raw) - set(_CASE_FIELDS))
            if unknown_case:
                raise LedgerSchemaError(f"case {case_id!r} has unknown field(s): {', '.join(unknown_case)}")
            if raw["case_id"] != case_id:
                raise LedgerSchemaError(f"case {case_id!r} field 'case_id' is {raw['case_id']!r}; does not match its key")
            if raw["frozen"] is not True:
                raise LedgerSchemaError(f"case {case_id!r} field 'frozen' must be true; unfrozen decisions are not authoritative")
            for field in ("candidates", "adopted_order", "judge_order"):
                value = raw[field]
                if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                    raise LedgerSchemaError(f"case {case_id!r} field {field!r} must be a list of strings")
            if not isinstance(raw["decision"], str):
                raise LedgerSchemaError(f"case {case_id!r} field 'decision' must be a string")
            if isinstance(raw["decided_at"], bool) or not isinstance(raw["decided_at"], (int, float)) or not math.isfinite(float(raw["decided_at"])):
                raise LedgerSchemaError(f"case {case_id!r} field 'decided_at' must be a finite number")
            if not isinstance(raw["revision"], str):
                raise LedgerSchemaError(f"case {case_id!r} field 'revision' must be a string")
            refs = raw["cache_refs"]
            if not isinstance(refs, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in refs.items()):
                raise LedgerSchemaError(f"case {case_id!r} field 'cache_refs' must be an object of string references")
            try:
                decision = CaseDecision(
                    case_id=raw["case_id"],
                    candidates=tuple(raw["candidates"]),
                    target=raw["target"],
                    adopted_order=tuple(raw["adopted_order"]),
                    judge_order=tuple(raw["judge_order"]),
                    decision=DecisionReason(raw["decision"]),
                    decided_at=raw["decided_at"],
                    revision=raw["revision"],
                )
            except (ValueError, TypeError) as exc:
                raise LedgerSchemaError(f"case {case_id!r} has an invalid decision: {exc}") from None
            # cross-check call records against frozen authority
            case_calls = [c for c in obj._calls.values() if c["case_id"] == case_id]
            for call in case_calls:
                if call["state"] in (CallState.QUEUED, CallState.RUNNING):
                    raise LedgerSchemaError(
                        f"case {case_id!r} is frozen but call {call['call_id']!r} is still {call['state'].value}"
                    )
                if call["provider"] not in decision.candidates:
                    raise LedgerSchemaError(
                        f"call {call['call_id']!r} provider {call['provider']!r} is outside frozen case {case_id!r} candidates"
                    )
            rank_owner: dict[int, str] = {}
            for provider in decision.adopted_order:
                matches = [c for c in case_calls if c["provider"] == provider and c["state"] is CallState.SUCCEEDED and c["adopted"]]
                if len(matches) != 1:
                    raise LedgerSchemaError(
                        f"frozen case {case_id!r} adopted provider {provider!r} must have exactly one adopted succeeded call (found {len(matches)})"
                    )
                call = matches[0]
                expected_rank = decision.adopted_order.index(provider) + 1
                if call["rank"] != expected_rank:
                    raise LedgerSchemaError(
                        f"frozen case {case_id!r} call {call['call_id']!r} rank {call['rank']!r} disagrees with adopted position {expected_rank}"
                    )
                if expected_rank in rank_owner:
                    raise LedgerSchemaError(f"frozen case {case_id!r} has duplicate adoption rank {expected_rank}")
                rank_owner[expected_rank] = call["call_id"]
            for call in case_calls:
                if call["provider"] not in decision.adopted_order and call["adopted"]:
                    raise LedgerSchemaError(
                        f"frozen case {case_id!r} call {call['call_id']!r} is adopted but its provider is not in adopted_order"
                    )
            obj._cases[case_id] = {
                "case_id": decision.case_id,
                "candidates": list(decision.candidates),
                "target": decision.target,
                "adopted_order": list(decision.adopted_order),
                "judge_order": list(decision.judge_order),
                "decision": decision.decision.value,
                "decided_at": decision.decided_at,
                "revision": decision.revision,
                "cache_refs": dict(refs),
                "frozen": True,
            }
            obj._attribution[case_id] = tuple(decision.adopted_order)

        # next call id sequence after the highest existing numeric suffix
        highest = 0
        for call_id in obj._calls:
            match = re.fullmatch(r"call-(\d+)", call_id)
            if match:
                highest = max(highest, int(match.group(1)))
        obj._next_seq = max(highest + 1, len(obj._calls) + 1)
        return obj


def load_ledger(path: Path | str) -> JudgeLedger:
    """Strictly load and validate a schema_version=1 ledger JSON file."""
    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise LedgerSchemaError(f"ledger file is not valid UTF-8: {exc.reason} at byte {exc.start}") from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LedgerSchemaError(f"ledger file is not valid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})") from None
    return JudgeLedger._from_snapshot(data)


__all__ = [
    "FrozenCaseError",
    "InvalidTransitionError",
    "JudgeLedger",
    "LedgerError",
    "LedgerSchemaError",
    "SCHEMA_VERSION",
    "UnknownCallError",
    "UnsupportedSchemaVersion",
    "load_ledger",
]
