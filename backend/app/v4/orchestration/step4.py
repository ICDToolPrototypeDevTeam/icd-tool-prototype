# -*- coding: utf-8 -*-
"""F3-04 W4a — new Step 4 fast-judge stage adapter (strict, bound, recoverable).

This module is the *only* production file owned by W4a.  It is a new stage
that replaces the legacy ``pipeline._judge_with_degradation`` behaviour for the
snapshot-driven path without modifying any legacy function.  Production wiring
(pipeline/CLI/API/runner) belongs to W4b.

What the stage guarantees
-------------------------

* **Frozen candidates only.**  ``snapshot.judge_candidates`` is the complete
  and ordered candidate set.  Every candidate is resolved through
  ``snapshot.resolve_client(instance_id)`` and built with
  ``get_llm(instance_id, binding=binding)`` (injectable for isolated tests).
  Same-vendor instances stay independent by instance id / effective model /
  thinking.  An explicit N=1/2 configuration stays N=1/2; no candidate is ever
  added or remapped.
* **Explicit runtime binding on worker threads.**  The W1 shared scheduler
  runs invocations on plain pool threads that do not inherit thread-local
  state.  Each invocation explicitly binds ``RuntimeContext(use_mock_llm=...,
  model_snapshot=snapshot)`` (and the caller's job-log binding) and restores
  the previous context in ``finally``.  Parallel tasks with different
  snapshots/mock flags therefore cannot cross-contaminate each other.
* **Strict, substantive success only.**  A transport response must be a
  mapping with non-empty string content and a non-truncated finish reason; the
  content must parse (without any truncation repair) to a JSON object whose
  judge fields pass strict semantic/type validation.  Error placeholders,
  ``SKIPPED``/``error`` statuses, vague/empty analysis, wrong types, truncated
  output, invalid JSON and exceptions are never successes and are never
  cached.  Invalid output raises an ``InvalidJudgeOutputError`` carrying the
  canonical ``ErrorCategory.INVALID_OUTPUT`` so the kernel records a failure
  instead of adopting a placeholder.
* **Authoritative vs. non-authoritative data.**  The mapping returned by the
  invoke closure is exactly the legacy-compatible judgment dict (business
  judgment only).  Real provenance (provider-supplied ``returned_model``,
  attribution source, final-response ``usage``) is recorded by
  ``panel_contract.attribute_chat_response`` and kept in separate metadata and
  in the optional W2 ``attributions=`` commit channel.  It never enters
  ``result.judgments``, the cache key or the cache envelope.  Downstream
  results are built from the *persisted sanitized canonical authority*
  returned by ``store.load`` after a successful commit (or from a validated
  restored decision), never from unsanitised in-memory payloads.
* **Attempt isolation / complete recovery only.**  One ``CaseDecisionStore``
  (durable ``FileJudgmentCache`` + new decision marker file) is used per task
  output directory.  A fully committed, validated decision is restored with
  zero model calls, zero cache writes and zero new attempts.  Anything
  incomplete/corrupt/different revision is an ``UnrestorableCase`` →
  diagnostic + brand-new whole-case attempt.  A top-level ``DecisionRecordError``
  is fatal and never retried/overwritten.
* **Whole-task shared quota.**  One ``ProcessJudgeScheduler`` task group
  (``runtime.bind_task``) is created for the task; every case attempt binds its
  own fresh ledger scope to that same group, so task ``max_inflight`` /
  per-model limits are aggregate across concurrently processed cases and
  never multiplied per case.  The physical pool is the process-shared W1 pool
  (``get_process_judge_scheduler``); no second model-call pool or semaphore is
  created here.  Optional case-dispatch threads only wait on ``race_case``; all
  model calls execute in the W1 pool.
* **Honest cancellation / deadlines / commit-wins linearization.**  ``cancel_event``
  (raw ``threading.Event``, ``CancelToken`` or duck-typed event) is bridged to
  a task root ``CancelToken``; the kernel propagates it to child call tokens
  and the transport.  An attempt cancelled during its race is abandoned
  through W2 (``abandon_partial``) and never committed; late/abandoned outputs
  never become votes or cache entries.  The **last pre-commit cancellation
  check**, after all result verification/attribution work and immediately
  before entering the durable commit, is the explicit **commit-wins
  linearization point**: cancellation observed at or before it rejects the
  attempt (no cache/freeze/marker/on_result/adoption, ``JobCancelled``);
  cancellation arriving once commit has been entered does not roll back,
  abandon or delete that attempt - W2 commit finishes normally and
  ``on_result``/tracker see the committed outcome.  If every requested case
  has a durable/restored outcome the stage returns authoritative output even
  if the raw event was set during final commits (W4b maps the job to CANCELED
  at its own boundary); only outputs arriving/validated after cancellation
  are rejected, while an already-validated commit-in-progress may win.
  Interrupted/incomplete attempts remain non-durable and rerun as new
  attempts.  Cancellation never masks independent errors: a W2 commit OSError
  still surfaces as ``StageDurabilityError`` and a raising ``on_result``
  callback still surfaces its own exception even when a raw cancel Event was
  set during that commit; only cancellation-class errors may be reported as
  ``JobCancelled`` because external cancellation was observed.  Deadline
  decisions returned by the kernel (including K=0,
  including total-budget expiry of a queued admission) are committed
  truthfully as complete K=0 outcomes; there is no silent retry.  A genuine
  commit failure propagates after the attempt is abandoned (or left committed
  if the marker was already durable) and is never followed by an automatic
  paid second attempt inside the same stage call.  Durability OSErrors from
  begin/commit are fatal to that task directory
  (``StageDurabilityError``); callers must use a fresh output directory or
  manual remediation rather than assuming same-directory recovery.

No real ``models.yaml`` / ``.env`` / credentials / runtime outputs are read or
written by this module.  Import has no side effects (no thread/pool creation).
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.job_log import bind_job_log, current_job, current_job_id, restore_job_log
from app.job_manager import JobCancelled
from app.model_snapshot import TaskModelSnapshot
from app.race_policy import RacePolicy
from app.runtime_context import (
    RuntimeContext,
    bind_runtime,
    current_runtime,
    restore_runtime,
)
from app.v4.comparison import panel_contract as pc
from app.v4.comparison.multi_judge import _build_judge_system_prompt
from app.v4.comparison.semantic_judge import (
    REVERSE_JUDGE_PARAMS,
    _build_reverse_user_prompt,
)
from app.v4.models import MultiJudgeOutput, MultiJudgeResult
from app.v4.orchestration import decision_store as _decision_store
from app.v4.orchestration.cancellation import CancelToken, cancel_requested
from app.v4.orchestration.contracts import (
    CallCancelled,
    CaseDecision,
    CaseRaceResult,
    DecisionReason,
    ErrorCategory,
    Failure,
    InvokeFn,
    RaceRequest,
    is_secret_key_name,
    redact_text,
    thaw_value,
)
from app.v4.orchestration.decision_store import (
    DECISION_RECORD_FILENAME,
    JUDGMENT_PROMPT_VERSION,
    AttemptHandle,
    CaseDecisionStore,
    DecisionRecordError,
    FileJudgmentCache,
    RestoredCase,
    UnrestorableCase,
)
from app.v4.orchestration.shared_scheduler import (
    JudgeTaskGroup,
    JudgeTaskScope,
    ProcessJudgeScheduler,
    get_process_judge_scheduler,
)

__all__ = [
    "FAST_JUDGE_STAGE",
    "FAST_JUDGE_ROLE",
    "FAST_JUDGE_NAMESPACE",
    "FAST_JUDGE_ADOPTED_CACHE_FILENAME",
    "FAST_JUDGE_DECISION_FILENAME",
    "FAST_JUDGE_VALIDITY_VERSION",
    "FAST_JUDGE_BASE_PROMPT_VERSION",
    "TRUNCATED_FINISH_REASONS",
    "FastJudgeStageError",
    "UnrecoverableBindingError",
    "StageCapacityError",
    "StageDecisionRecordError",
    "StageIntegrityError",
    "StagePostCommitError",
    "StageDurabilityError",
    "InvalidJudgeOutputError",
    "extract_judge_object",
    "normalize_judge_payload",
    "validate_judge_response",
    "is_valid_persisted_judgment",
    "sanitize_usage_for_metadata",
    "judge_prompt_version_for_profile",
    "fast_judge_store_paths",
    "run_fast_judge_stage",
]

# ---------------------------------------------------------------------------
# Public constants
# ---------------------------------------------------------------------------

FAST_JUDGE_STAGE = "fast_judge"
FAST_JUDGE_ROLE = "judge"
#: Non-secret namespace of this stage's output metadata (different from the
#: adopted-judgment cache namespace ``adopted-v1`` owned by W2).
FAST_JUDGE_NAMESPACE = "f3-04.fast-judge.step4.v1"

#: New task-output file names: intentionally distinct from legacy
#: ``llm_cache.jsonl`` (legacy LLM cache is never read or written here).
FAST_JUDGE_ADOPTED_CACHE_FILENAME = "adopted_judgments.jsonl"
FAST_JUDGE_DECISION_FILENAME = DECISION_RECORD_FILENAME  # "judge_decisions.json"

#: Version tag of this stage's strict judgment validity rules.  Passed to the
#: W2 store so old/looser entries cannot be restored under new semantics.
FAST_JUDGE_VALIDITY_VERSION = "fast3-judge-strict-v1"

#: Base prompt-family version.  The concrete prompt version passed to the W2
#: store is derived from the actual rendered system prompt bytes (base prompt
#: vs. profile addendum), so different templates never share one version tag.
FAST_JUDGE_BASE_PROMPT_VERSION = JUDGMENT_PROMPT_VERSION  # "fast3-judge-v1"

#: Persisted text bound used by W2's shared redactor (matches
#: decision_store.JUDGMENT_TEXT_LIMIT).  Kept as a local read-only value so
#: invoke-time validation can verify that the sanitised form stays substantive.
_PERSISTED_TEXT_LIMIT = int(getattr(_decision_store, "JUDGMENT_TEXT_LIMIT", 32768))

#: Finish reasons that mean the provider stopped because of a length/truncation
#: limit.  Any reason containing "length" or "truncat" is treated the same.
TRUNCATED_FINISH_REASONS = frozenset({
    "length",
    "max_tokens",
    "max_output_tokens",
    "max_output",
    "max_length",
    "truncated",
    "truncation",
    "content_filter_truncated",
})

_DEFAULT_TASK_RUN_ID_PREFIX = "run-"
_THREAD_PREFIX_CASE = "f3-fast-judge-case"
_CANCEL_POLL_SECONDS = 0.01

#: W2 ``UnrestorableCase`` codes that describe damage to the decision record as
#: a whole (not a merely stale/incomplete single case attempt).  They are
#: fatal: the record must be repaired rather than triggering paid recomputation
#: whose commit would be refused anyway (``DecisionRecordError`` at commit).
_FATAL_RECORD_UNRESTORABLE_CODES = frozenset({
    "record_json_invalid",
    "record_unreadable",
    "record_schema_invalid",
    "unsupported_schema_version",
    "record_entry_invalid",
    "record_entry_unattributable",
})


# ---------------------------------------------------------------------------
# Stage-level exceptions (messages are fixed/safe and bounded)
# ---------------------------------------------------------------------------

class FastJudgeStageError(Exception):
    """Base class for stage-level failures (never contains secrets/raw output)."""


class InvalidJudgeOutputError(Exception):
    """One invocation produced no substantive, structurally valid judgment.

    Carries the canonical error category understood by the W1 scheduler so
    the call is recorded as ``INVALID_OUTPUT`` and never adopted as a vote.
    """

    category = ErrorCategory.INVALID_OUTPUT
    stage = "validation"

    def __init__(self, code: str) -> None:
        safe = code if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code) else "invalid_output"
        self.code = safe
        self.error_type = safe
        super().__init__(f"invalid judge output: {safe}")


class UnrecoverableBindingError(FastJudgeStageError):
    """Frozen candidates cannot be bound locally; no model call was attempted.

    ``issues`` is a tuple of ``(instance_id, code)`` with ``code`` in
    ``binding_unavailable | instance_missing | instance_disabled |
    binding_mismatch | credential_missing``.  ``remediation`` is a fixed,
    actionable, secret-free instruction.  The stage never falls back to env
    credentials or a substitute model.
    """

    REMEDIATION = (
        "Restore the frozen judge instance in the local model registry with the same instance id, "
        "adapter, effective model and thinking setting (rotating the credential of the same instance "
        "is allowed), then rebuild the task snapshot. No substitute model, environment fallback or "
        "partial panel was used and no model call was attempted."
    )

    def __init__(self, issues: Sequence[tuple[str, str]]) -> None:
        self.issues: tuple[tuple[str, str], ...] = tuple((str(i), str(c)) for i, c in issues)
        self.instance_id = self.issues[0][0] if self.issues else None
        self.code = self.issues[0][1] if self.issues else "binding_unavailable"
        self.remediation = self.REMEDIATION
        detail = ", ".join(f"{_safe_label(iid)}:{code}" for iid, code in self.issues) or _safe_label(self.instance_id)
        super().__init__(f"unrecoverable judge binding for frozen candidates: {detail}. {self.remediation}")


class StageCapacityError(FastJudgeStageError):
    """Effective task capacity cannot admit all frozen candidates atomically.

    The kernel only admits a whole candidate group; submitting a subset would
    be unfair.  ``capacity`` carries the requested/effective values and W1
    clamp warnings.  No attempt or model call is started.
    """

    def __init__(self, *, required: int, effective_inflight: int, capacity: Mapping[str, Any]) -> None:
        self.required = int(required)
        self.effective_inflight = int(effective_inflight)
        self.capacity = copy.deepcopy(dict(capacity))
        super().__init__(
            f"task effective max_inflight {self.effective_inflight} is smaller than the {self.required} "
            "frozen judge candidate(s) required for one atomic race; increase the task worker/inflight "
            "allowance so every frozen candidate can be admitted together. No partial candidate set was "
            "submitted and no model call was attempted."
        )


class StageDecisionRecordError(FastJudgeStageError):
    """The task decision record itself is corrupt/unsupported (W2 DecisionRecordError).

    No new attempt, cache write, model call or overwrite is performed; the old
    bytes are left untouched for repair/inspection.
    """

    REMEDIATION = (
        "Preserve the task output directory and repair or restore the decision record file from a "
        "trusted backup before rerunning. The stage did not overwrite it, did not start a new paid "
        "attempt and will keep failing until the record is repaired."
    )

    def __init__(self, case_id: str, code: str) -> None:
        self.case_id = case_id
        self.code = code or "record_error"
        self.remediation = self.REMEDIATION
        super().__init__(
            f"decision record for case {_safe_label(case_id)} is unusable ({self.code}); "
            f"no model call or overwrite was performed. {self.REMEDIATION}"
        )


class StageIntegrityError(FastJudgeStageError):
    """The kernel returned a result that is inconsistent with frozen authority."""

    def __init__(self, case_id: str, reason: str) -> None:
        self.case_id = case_id
        self.reason = reason
        super().__init__(
            f"judge race result integrity check failed for case {_safe_label(case_id)}: {reason}; "
            "the attempt was not committed"
        )


class StagePostCommitError(FastJudgeStageError):
    """Commit reported success but canonical sanitised authority could not be reloaded."""

    def __init__(self, case_id: str, attempt_id: str, cause_type: str) -> None:
        self.case_id = case_id
        self.attempt_id = attempt_id
        self.cause_type = cause_type
        super().__init__(
            f"case {_safe_label(case_id)} attempt {_safe_label(attempt_id)} was committed but its "
            f"canonical sanitised authority could not be reloaded ({cause_type}); no unsanitised "
            "payload was used downstream and no automatic retry was performed"
        )


class StageDurabilityError(FastJudgeStageError):
    """A filesystem/durability OSError occurred while writing task artifacts.

    Per W2's accepted final semantics, an OSError from begin/commit (file or
    POSIX directory fsync, cache/ledger/marker writes) is fatal to that task
    output directory: the stage never retries automatically, in this process
    or after restart, and callers must treat the directory as failed.  W2's
    pending-new-directory fsync queue is process-local, so a restarted process
    cannot assume recovery by reusing the same directory.  Use a fresh task /
    output directory (or perform manual inspection/remediation) instead.
    """

    REMEDIATION = (
        "Filesystem durability failure while writing task artifacts. Treat this task output directory "
        "as failed: do not retry in this process or after restart against the same directory assuming "
        "recovery. Start a fresh task/output directory, or perform manual inspection/remediation "
        "before any reuse. No automatic retry was performed and no secret or binding was written."
    )

    def __init__(
        self,
        operation: str,
        *,
        case_id: str | None = None,
        attempt_id: str | None = None,
        error_type: str = "OSError",
    ) -> None:
        safe_op = operation if isinstance(operation, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,47}", operation) else "artifact_write"
        safe_type = error_type if isinstance(error_type, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", error_type) else "OSError"
        self.operation = safe_op
        self.case_id = case_id
        self.attempt_id = attempt_id
        self.error_type = safe_type
        self.remediation = self.REMEDIATION
        where = f" during {safe_op}"
        if case_id is not None:
            where += f" for case {_safe_label(case_id)}"
        if attempt_id is not None:
            where += f" attempt {_safe_label(attempt_id)}"
        super().__init__(f"durability error ({safe_type}){where}. {self.REMEDIATION}")


class _CaseCancelled(Exception):
    """Internal marker: this case attempt observed cancellation (never committed)."""


def _is_cancellation_error(exc: BaseException) -> bool:
    """True only for cancellation-class exceptions (never independent failures).

    Commit-wins / error-surfacing rule: an external cancellation event must
    never mask an independent failure (e.g. StageDurabilityError from a W2
    commit OSError, an ``on_result`` consumer RuntimeError, Integrity/PostCommit
    errors, KeyboardInterrupt/SystemExit, ...).  Only these cancellation-class
    errors may be reported as JobCancelled because external cancellation was
    observed.
    """
    return isinstance(exc, (JobCancelled, _CaseCancelled, CallCancelled, asyncio.CancelledError))


def _safe_label(value: Any, limit: int = 80) -> str:
    """Bounded printable label for diagnostics (never echoes raw long text)."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value):
        return value
    try:
        text = redact_text(value if value is not None else "<none>", limit=limit)
    except Exception:  # noqa: BLE001
        text = "<invalid>"
    return text if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ :<>-]{0,80}", text) else "<invalid>"


# ---------------------------------------------------------------------------
# Strict judge validator (pure functions; no I/O)
# ---------------------------------------------------------------------------

_LIVE_COVERAGE_STATUSES = frozenset({"covered", "inconsistent", "needs_review"})

_BAD_DIFFERENCE_VALUES = frozenset({
    "error", "errors", "failed", "failure", "skipped", "skip", "placeholder", "timeout",
    "timed_out", "cancelled", "canceled", "aborted", "unavailable", "invalid", "invalid_output",
})

_BAD_TOP_LEVEL_STATUS_VALUES = frozenset({
    "error", "errors", "errored", "failed", "fail", "failure", "skipped", "skip", "placeholder",
    "unavailable", "unhealthy", "cancelled", "canceled", "timeout", "timed_out", "aborted",
    "invalid", "invalid_output", "missing", "empty", "none", "null",
})

#: Truthy placeholder/failure marker keys (normalized lowercase alnum).  Mirrors
#: the shared conservative screen in W2's default validator so the stage and
#: store agree on what a placeholder looks like.
_PLACEHOLDER_MARKER_KEYS = frozenset({
    "error", "errors", "errorcode", "errormsg", "errormessage", "failure", "failures", "fallback",
    "iserror", "haserror", "iserrorplaceholder", "errorplaceholder", "isplaceholder", "placeholder",
    "skipped", "isskipped", "skip", "failed", "isfailed", "invalid", "isinvalid", "abandoned",
    "isabandoned", "ignored", "isignored",
})

_ANALYSIS_PLACEHOLDERS = frozenset({
    "n/a", "na", "none", "null", "nil", "todo", "tbd", "pending", "placeholder", "ok", "yes", "no",
    "unknown", "skipped", "error", "failed", "fail", "failure", "timeout", "cancelled", "canceled",
    "...", "…", "-", "--", "—", "无", "空", "略", "同上", "covered", "inconsistent", "needs_review",
    "needsreview", "一致", "不一致", "待确认", "需确认",
})

#: Legacy error-placeholder prefixes produced by make_error_judgment / the old
#: API wrapper, or exception-style text pretending to be an analysis.
_ANALYSIS_ERROR_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"\[(?:TIMEOUT|NETWORK|AUTH|RATE_LIMITED|BAD_OUTPUT|STREAM_ABORTED|STREAM_INTERRUPTED|"
    r"TRUNCATED|UNKNOWN|SKIPPED|ERROR|CANCELLED|INVALID|INVALID_OUTPUT)\]"
    r"|调用失败\s*[:：]?"
    r"|(?:error|exception|failed|timeout|skipped)\s*[:：]"
    r"|traceback\s*\(?"
    r")",
    re.IGNORECASE,
)


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {token}")


def _norm_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def _analysis_is_substantive_text(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if len(stripped) < 2:
        return False
    if stripped.lower() in _ANALYSIS_PLACEHOLDERS:
        return False
    if _ANALYSIS_ERROR_PREFIX_RE.match(stripped):
        return False
    if not any(ch.isalnum() for ch in stripped):
        return False
    return True


def extract_judge_object(response: Any) -> dict[str, Any]:
    """Validate the transport envelope and strictly extract a JSON object.

    No truncation repair is performed (an unterminated object is invalid even
    if ``finish_reason`` lies).  Raises :class:`InvalidJudgeOutputError` with a
    stable ``code``; messages never echo model content or credentials.
    """
    if not isinstance(response, Mapping):
        raise InvalidJudgeOutputError("response_not_mapping")
    for marker in ("error", "error_type"):
        value = response.get(marker)
        if value not in (None, "", False):
            raise InvalidJudgeOutputError("response_error_marker")
    finish = response.get("finish_reason")
    if finish is not None:
        if not isinstance(finish, str):
            raise InvalidJudgeOutputError("finish_reason_type")
        norm_finish = finish.strip().lower()
        if norm_finish in TRUNCATED_FINISH_REASONS or "truncat" in norm_finish or "length" in norm_finish:
            raise InvalidJudgeOutputError("truncated_output")
    content = response.get("content")
    if not isinstance(content, str) or not content.strip():
        raise InvalidJudgeOutputError("empty_content")
    text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>", "", content, flags=re.DOTALL).strip()
    if not text:
        raise InvalidJudgeOutputError("empty_content")
    if text.startswith("```"):
        lines = text.split("\n")
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    else:
        fence = re.search(r"```(?:json)?\s*\n?(\{.*?\})\s*\n?```", text, flags=re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        elif not text.startswith("{"):
            # A well-formed non-object JSON value (array/string/number/null)
            # is classified as such; only leading prose before a JSON object
            # is sliced to its first brace.
            try:
                direct = json.loads(text, parse_constant=_reject_json_constant)
            except (json.JSONDecodeError, ValueError, TypeError, RecursionError):
                if text.startswith(("[", '"')):
                    raise InvalidJudgeOutputError("json_parse_error") from None
                brace = text.find("{")
                if brace > 0:
                    text = text[brace:]
            else:
                if isinstance(direct, dict):
                    return direct
                raise InvalidJudgeOutputError("not_json_object")
    if not text:
        raise InvalidJudgeOutputError("empty_content")
    if not text.startswith("{"):
        raise InvalidJudgeOutputError("json_parse_error")
    try:
        data = json.loads(text, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError, TypeError, RecursionError):
        raise InvalidJudgeOutputError("json_parse_error") from None
    if not isinstance(data, dict):
        raise InvalidJudgeOutputError("not_json_object")
    return data


def _normalize_string_list(value: Any, container_code: str, item_code: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise InvalidJudgeOutputError(container_code)
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise InvalidJudgeOutputError(item_code)
        out.append(item.strip())
    return out


def normalize_judge_payload(data: Any, *, instance_id: str) -> dict[str, Any]:
    """Strictly validate one parsed judge payload and normalize the legacy shape.

    Returns the exact judgment dict consumed by downstream code (same keys and
    value types as the legacy sync call wrapper), with ``agent_name`` forced
    to the frozen instance identity, ``error_type`` empty and ``raw_response``
    empty.  Model self-reported identity/model fields are ignored and can
    never override attribution.  Raises :class:`InvalidJudgeOutputError`.
    """
    if not isinstance(instance_id, str) or not instance_id.strip():
        raise ValueError("instance_id must be a non-empty string")
    if isinstance(data, Mapping) and not isinstance(data, dict):
        data = dict(data)
    if not isinstance(data, dict):
        raise InvalidJudgeOutputError("not_json_object")

    # ---- Raw compact-alias prevalidation (mirrors W2's conservative screen) ----
    # Evidence must be rejected on the RAW payload, before normalisation drops
    # unknown/alias keys: otherwise an alias such as "errorType",
    # "error-type", "error type" or "ERRORTYPE" would bypass the canonical
    # error_type check only to disappear from the canonical downstream dict.
    # Compact aliases collapse to lowercase ASCII alphanumerics; an empty alias
    # or two keys with the same compact alias are ambiguous and always rejected
    # (e.g. error_type + errorType, coverage_status + coverageStatus) so one
    # spelling can never hide another.
    compact: dict[str, tuple[str, Any]] = {}
    for raw_key, raw_value in data.items():
        if not isinstance(raw_key, str):
            raise InvalidJudgeOutputError("invalid_key_alias")
        alias = _norm_key(raw_key)
        if not alias:
            raise InvalidJudgeOutputError("invalid_key_alias")
        if alias in compact:
            raise InvalidJudgeOutputError("duplicate_alias")
        compact[alias] = (raw_key, raw_value)

    # Canonical/aliased error marker: absent/null/exact "" allowed; ANY other
    # value (non-empty string incl. whitespace, number, bool, list, ...) rejects.
    if "errortype" in compact:
        _raw_et_key, raw_error_type = compact["errortype"]
        if raw_error_type is not None and raw_error_type != "":
            raise InvalidJudgeOutputError("error_type_present")

    # Compact status/difference markers from non-canonical spellings.  The
    # canonical coverage_status/difference_type keys keep their precise error
    # codes in the canonical validation below; aliases are screened here so a
    # hidden "covered" + "coverageStatus":"error"/"Status":"skipped" or bad
    # "differenceType" value cannot be silently dropped or last-win.
    for status_alias in ("coveragestatus", "status"):
        if status_alias in compact:
            raw_key, raw_status = compact[status_alias]
            if status_alias == "coveragestatus" and raw_key == "coverage_status":
                continue
            if (
                not isinstance(raw_status, str)
                or not raw_status.strip()
                or raw_status.strip().casefold() in _BAD_TOP_LEVEL_STATUS_VALUES
            ):
                raise InvalidJudgeOutputError("placeholder_marker")
    if "differencetype" in compact:
        raw_key, raw_difference = compact["differencetype"]
        if raw_key != "difference_type" and raw_difference is not None:
            if not isinstance(raw_difference, str):
                raise InvalidJudgeOutputError("invalid_difference_type")
            if raw_difference.strip().lower() in _BAD_DIFFERENCE_VALUES:
                raise InvalidJudgeOutputError("invalid_difference_type_value")

    # Placeholder / failure markers and explicit negative success flags.
    for key, value in data.items():
        if not isinstance(key, str):
            raise InvalidJudgeOutputError("placeholder_marker")
        norm_key = _norm_key(key)
        if norm_key in _PLACEHOLDER_MARKER_KEYS and bool(value):
            raise InvalidJudgeOutputError("placeholder_marker")
        if norm_key in ("ok", "success") and value is False:
            raise InvalidJudgeOutputError("placeholder_marker")
        if norm_key == "status":
            if isinstance(value, str) and value.strip().lower() in _BAD_TOP_LEVEL_STATUS_VALUES:
                raise InvalidJudgeOutputError("placeholder_marker")
            if norm_key == "status" and not isinstance(value, (str, type(None))):
                raise InvalidJudgeOutputError("placeholder_marker")

    if "coverage_status" not in data:
        raise InvalidJudgeOutputError("missing_coverage_status")
    raw_status = data.get("coverage_status")
    if not isinstance(raw_status, str):
        raise InvalidJudgeOutputError("invalid_coverage_status")
    status = pc.normalize_coverage_status(raw_status)
    if status not in _LIVE_COVERAGE_STATUSES:
        raise InvalidJudgeOutputError("invalid_coverage_status")

    if "analysis" not in data:
        raise InvalidJudgeOutputError("missing_analysis")
    raw_analysis = data.get("analysis")
    if not isinstance(raw_analysis, str):
        raise InvalidJudgeOutputError("invalid_analysis")
    if not _analysis_is_substantive_text(raw_analysis):
        raise InvalidJudgeOutputError("invalid_analysis")
    # W2 sanitises every persisted model string with the shared redactor.  A
    # judgment that would collapse to a mask/placeholder after sanitisation is
    # not substantive and must be rejected before it can be adopted.
    try:
        redacted_form = redact_text(raw_analysis, limit=_PERSISTED_TEXT_LIMIT)
    except Exception:  # noqa: BLE001
        raise InvalidJudgeOutputError("invalid_analysis") from None
    # A text that collapses to redaction masks only (e.g. "***", "sk-***")
    # carries no substantive analysis after sanitisation.
    residual = re.sub(r"(?i)sk-\*\*\*|\*\*\*|bearer\s+\*\*\*", "", redacted_form).strip()
    if not _analysis_is_substantive_text(residual):
        raise InvalidJudgeOutputError("invalid_analysis")

    if "confidence" not in data:
        raise InvalidJudgeOutputError("missing_confidence")
    raw_confidence = data.get("confidence")
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, (int, float)):
        raise InvalidJudgeOutputError("invalid_confidence")
    try:
        confidence = float(raw_confidence)
    except (OverflowError, ValueError, TypeError):
        # A huge JSON integer (e.g. 10**400) is a valid JSON number but cannot
        # be a valid confidence; classify it as a validation failure, never a
        # raw OverflowError/UNKNOWN call failure.
        raise InvalidJudgeOutputError("invalid_confidence") from None
    if not math.isfinite(confidence) or confidence < 0.0 or confidence > 1.0:
        raise InvalidJudgeOutputError("invalid_confidence")

    raw_difference = data.get("difference_type", None)
    if raw_difference is None:
        difference_type = "需确认"
    else:
        if not isinstance(raw_difference, str):
            raise InvalidJudgeOutputError("invalid_difference_type")
        stripped_difference = raw_difference.strip()
        if not stripped_difference:
            difference_type = "需确认"
        else:
            if stripped_difference.lower() in _BAD_DIFFERENCE_VALUES:
                raise InvalidJudgeOutputError("invalid_difference_type_value")
            difference_type = stripped_difference

    missing_points = _normalize_string_list(
        data.get("missing_points"), "invalid_missing_points", "invalid_missing_points_item"
    )
    inconsistent_points = _normalize_string_list(
        data.get("inconsistent_points"), "invalid_inconsistent_points", "invalid_inconsistent_points_item"
    )

    raw_suggested = data.get("suggested_action", None)
    if raw_suggested is None:
        suggested_action = ""
    elif isinstance(raw_suggested, str):
        suggested_action = raw_suggested.strip()
    else:
        raise InvalidJudgeOutputError("invalid_suggested_action")

    return {
        "agent_name": instance_id,
        "coverage_status": status,
        "difference_type": difference_type,
        "missing_points": missing_points,
        "inconsistent_points": inconsistent_points,
        "analysis": raw_analysis.strip(),
        "suggested_action": suggested_action,
        "confidence": confidence,
        "raw_response": "",
        "error_type": "",
    }


def validate_judge_response(response: Any, *, instance_id: str) -> dict[str, Any]:
    """Full strict validation of one transport response → normalized judgment."""
    data = extract_judge_object(response)
    return normalize_judge_payload(data, instance_id=instance_id)


def is_valid_persisted_judgment(judgment: Any) -> bool:
    """Inject into the W2 store: accept only canonical substantive judgments.

    Receives already-sanitised plain JSON data on commit/load.  It re-applies
    the same strict semantic/type rules (never accepts placeholders/empty
    analysis) and never mutates its input.  Any exception is a rejection.
    """
    try:
        if not isinstance(judgment, Mapping):
            return False
        agent = judgment.get("agent_name")
        if not isinstance(agent, str) or not agent.strip():
            return False
        raw_response = judgment.get("raw_response", "")
        if raw_response not in ("", None):
            return False
        normalized = normalize_judge_payload(dict(judgment), instance_id=agent)
        return isinstance(normalized, dict)
    except Exception:  # noqa: BLE001 - validator failures are safe rejections
        return False


# ---------------------------------------------------------------------------
# Usage / attribution helpers (non-authoritative, bounded, secret-free)
# ---------------------------------------------------------------------------

_USAGE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_USAGE_MAX_DEPTH = 3
_USAGE_MAX_ENTRIES = 64
_USAGE_MAX_CHILDREN = 32
_USAGE_VALUE_LIMIT = 10 ** 15


def sanitize_usage_for_metadata(raw: Any) -> dict[str, Any]:
    """Project raw provider usage to bounded safe accounting metrics.

    Only lowercase metric-style keys (never credential-looking names) with
    non-negative finite numeric / null / nested-mapping values are kept, within
    W2's attribution-usage bounds, so both output metadata and the optional
    persisted attribution channel accept the same sanitized copy.
    """
    if not isinstance(raw, Mapping):
        return {}
    counter = [0]

    def convert(mapping: Mapping[str, Any], depth: int) -> dict[str, Any]:
        if depth > _USAGE_MAX_DEPTH or len(mapping) > _USAGE_MAX_CHILDREN:
            return {}
        out: dict[str, Any] = {}
        for key, value in mapping.items():
            if counter[0] >= _USAGE_MAX_ENTRIES:
                break
            if not isinstance(key, str) or _USAGE_KEY_RE.fullmatch(key) is None or is_secret_key_name(key):
                continue
            if isinstance(value, Mapping):
                counter[0] += 1
                nested = convert(value, depth + 1)
                if nested:
                    out[key] = nested
            elif value is None:
                counter[0] += 1
                out[key] = None
            elif isinstance(value, bool):
                continue
            elif isinstance(value, int):
                if 0 <= value <= _USAGE_VALUE_LIMIT:
                    counter[0] += 1
                    out[key] = int(value)
            elif isinstance(value, float):
                if math.isfinite(value) and 0 <= value <= _USAGE_VALUE_LIMIT:
                    counter[0] += 1
                    out[key] = 0.0 if value == 0 else float(value)
        return out

    return convert(raw, 0)


def _sanitize_attribution_string(value: Any, *, limit: int = 256) -> str | None:
    """Sanitise an untrusted model-name string the same way W2 persists it.

    The shared redactor masks URLs/credentials/opaque long tokens; ordinary
    model names within bounds stay byte-for-byte unchanged.  Output metadata
    events therefore never echo a raw provider-declared secret-like value.
    """
    if not isinstance(value, str):
        return None
    if value == "" or not value.strip():
        return None
    cleaned = redact_text(value, limit=limit)
    normalised = " ".join(value.split())
    if len(normalised) > limit:
        baseline = normalised[: max(1, limit - 3)].rstrip() + "..."
    else:
        baseline = normalised
    if cleaned == baseline and len(value) <= limit:
        return value
    return cleaned or None


def _sanitized_attribution_object(attribution: pc.ModelAttribution) -> pc.ModelAttribution:
    """Copy a W3a ModelAttribution with sanitized strings/usage for output events."""
    configured = _sanitize_attribution_string(attribution.configured_model) or ""
    returned = _sanitize_attribution_string(attribution.returned_model)
    source = attribution.model_source
    if source == "returned" and returned is not None:
        attributed: str | None = returned
    elif source == "synthetic":
        attributed = "mock"
    elif source == "returned":
        # Inconsistent helper result: never fabricate another actual model.
        attributed = None
    else:
        attributed = None
    return pc.ModelAttribution(
        instance_id=attribution.instance_id,
        configured_model=configured,
        returned_model=returned,
        model_source=source,
        attributed_model=attributed,
        synthetic_mock=bool(attribution.synthetic_mock) and source == "synthetic",
        usage=sanitize_usage_for_metadata(attribution.usage),
    )


def _attribution_for_store(provider: str, attribution: pc.ModelAttribution) -> dict[str, Any]:
    """Translate W3a ModelAttribution to W2's explicit attribution channel.

    Only W2's whitelisted, non-identity fields are passed.  Extra W3a fields
    (``attributed_model``, ``synthetic_mock``, ``instance_id``) are never
    dumped wholesale.  ``configured_model`` is audit-only and is filled by W2
    from the frozen snapshot; it is never claimed as the actual model here.
    """
    return {
        "frozen_instance_id": provider,
        "returned_model": attribution.returned_model,
        "model_source": attribution.model_source,
        "usage": sanitize_usage_for_metadata(attribution.usage),
    }


def _metadata_attribution(provider: str, stored: Mapping[str, Any]) -> dict[str, Any]:
    """Reconstruct a W3a-shaped attribution from persisted, sanitized fields.

    Corrected attribution semantics: only a trusted provider-returned model
    is an actual ``returned`` model; explicit mock runtime is ``synthetic``;
    everything else (including missing returned provenance) is unknown
    (``attributed_model is None``) with ``configured_model`` kept for audit
    only.  Nothing is ever fabricated from the configured model.
    """
    raw_source = stored.get("model_source")
    source = raw_source if isinstance(raw_source, str) and raw_source.strip() else None
    returned_raw = stored.get("returned_model")
    returned = returned_raw.strip() if isinstance(returned_raw, str) and returned_raw.strip() else None
    configured_raw = stored.get("configured_model")
    configured = configured_raw if isinstance(configured_raw, str) else ""
    stored_instance = stored.get("frozen_instance_id")
    instance_id = stored_instance if isinstance(stored_instance, str) and stored_instance == provider else provider
    if source == "returned" and returned is not None:
        attributed_model: str | None = returned
        returned_model: str | None = returned
        synthetic_mock = False
    elif source == "synthetic":
        attributed_model = "mock"
        returned_model = returned
        synthetic_mock = True
    else:
        attributed_model = None
        returned_model = None
        synthetic_mock = False
    usage = sanitize_usage_for_metadata(stored.get("usage") or {})
    return {
        "instance_id": instance_id,
        "configured_model": configured,
        "returned_model": returned_model,
        "model_source": source,
        "attributed_model": attributed_model,
        "synthetic_mock": synthetic_mock,
        "usage": usage,
    }


def _metadata_attributions(adopted_order: Sequence[str], stored: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(stored, Mapping):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for provider in adopted_order:
        raw = stored.get(provider)
        if isinstance(raw, Mapping):
            out[provider] = _metadata_attribution(provider, raw)
    return out


# ---------------------------------------------------------------------------
# Prompt version / paths
# ---------------------------------------------------------------------------

def _prompt_version_for_system_prompt(system_prompt: str) -> str:
    digest = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:16]
    return f"{FAST_JUDGE_BASE_PROMPT_VERSION}-{digest}"


def judge_prompt_version_for_profile(profile: Any | None) -> str:
    """Stable prompt version tag for the actual rendered reverse-judge system prompt.

    Base prompt and profile addenda (e.g. RPDU) produce different tags derived
    from the real prompt bytes, so one version never pretends to cover two
    different templates.  Changes to the prompt file likewise change the tag
    and invalidate old adopted entries rather than silently mixing them.
    """
    return _prompt_version_for_system_prompt(_build_judge_system_prompt(profile))


def fast_judge_store_paths(output_dir: Path | str) -> tuple[Path, Path]:
    """Return ``(adopted_cache_path, decision_record_path)`` for a task dir."""
    out = Path(output_dir)
    return (out / FAST_JUDGE_ADOPTED_CACHE_FILENAME, out / FAST_JUDGE_DECISION_FILENAME)


# ---------------------------------------------------------------------------
# Small runtime utilities
# ---------------------------------------------------------------------------

class _BoundDeadline:
    """Existing ``Deadline`` protocol shape backed by the kernel deadline instant.

    ``kernel_deadline`` is absolute in the scheduler's monotonic clock domain;
    ``clock`` is the same monotonic clock (``time.monotonic`` in production).
    """

    __slots__ = ("_at", "_clock")

    def __init__(self, at: float, clock: Callable[[], float]) -> None:
        self._at = float(at)
        self._clock = clock

    def hard_expired(self) -> bool:
        return float(self._clock()) >= self._at

    def remaining_hard(self) -> float:
        return max(0.0, self._at - float(self._clock()))


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return int(value)


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _default_client_factory(provider: str, *, binding: Any) -> Any:
    from app.v4.llm.factory import get_llm

    return get_llm(provider, binding=binding)


class _CancelBridge:
    """Bridge an external ``cancel_event`` to a stage-owned root CancelToken.

    Supports raw ``threading.Event``, native ``CancelToken`` and duck-typed
    event-like objects without ever mutating the caller's event.  A tiny
    daemon watcher is used for sources whose raw Event does not notify
    callbacks; it is always stopped and joined by :meth:`close`.
    """

    def __init__(self, source: Any) -> None:
        self._source = source
        self._token = CancelToken()
        self._lock = threading.Lock()
        self._external_seen = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._callback: Callable[[], None] | None = None
        if source is None:
            return
        if self._source_is_cancelled():
            self._mark_external()
            return
        adder = getattr(source, "add_done_callback", None)
        if callable(adder):
            def _cb() -> None:
                self._mark_external()
            try:
                adder(_cb)
                self._callback = _cb
            except Exception:  # noqa: BLE001 - polling watcher still covers it
                self._callback = None
        self._thread = threading.Thread(
            target=self._watch, name="f3-fast-judge-cancel-bridge", daemon=True
        )
        self._thread.start()

    @property
    def token(self) -> CancelToken:
        return self._token

    @property
    def external_seen(self) -> bool:
        with self._lock:
            return bool(self._external_seen)

    def _source_is_cancelled(self) -> bool:
        try:
            return bool(cancel_requested(self._source))
        except Exception:  # noqa: BLE001
            return False

    def _mark_external(self) -> None:
        with self._lock:
            self._external_seen = True
        try:
            self._token.cancel("job_cancelled")
        except Exception:  # noqa: BLE001
            pass

    def poll_now(self) -> None:
        if self._source is not None and self._source_is_cancelled():
            self._mark_external()

    def _watch(self) -> None:
        while not self._stop.wait(_CANCEL_POLL_SECONDS):
            if self._source_is_cancelled():
                self._mark_external()
                return

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        if self._callback is not None:
            remover = getattr(self._source, "remove_done_callback", None)
            if callable(remover):
                try:
                    remover(self._callback)
                except Exception:  # noqa: BLE001
                    pass
            self._callback = None


def _classify_invocation_exception(exc: BaseException) -> tuple[str, str, str]:
    """Return ``(category, failure_type, stage)`` without secret/message text."""
    if isinstance(exc, InvalidJudgeOutputError):
        return "invalid_output", exc.code, "validation"
    if isinstance(exc, (CallCancelled, asyncio.CancelledError)):
        return "cancelled", type(exc).__name__, "call"
    try:
        category, failure_type = pc.classify_role_failure(exc)
    except Exception:  # noqa: BLE001
        category, failure_type = "unknown", "exception"
    if category not in pc.FAILURE_CATEGORIES:
        category = "unknown"
    if not isinstance(failure_type, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", failure_type):
        failure_type = "exception"
    return category, failure_type, "call"


# ---------------------------------------------------------------------------
# Per-attempt invocation recording (in-memory only; never persisted raw)
# ---------------------------------------------------------------------------

@dataclass
class _AttemptState:
    case_id: str
    candidates: tuple[str, ...]
    lock: threading.RLock = field(default_factory=threading.RLock)
    attributions: dict[str, pc.ModelAttribution] = field(default_factory=dict)
    judgments: dict[str, dict[str, Any]] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    failure_stages: dict[str, str] = field(default_factory=dict)
    invocation_count: int = 0

    def candidate_index(self, provider: str) -> int:
        try:
            return self.candidates.index(provider) + 1
        except ValueError:
            return 1

    def note_invocation(self) -> None:
        with self.lock:
            self.invocation_count += 1

    def record_success(
        self,
        provider: str,
        judgment: Mapping[str, Any],
        attribution: pc.ModelAttribution,
        event: Mapping[str, Any],
    ) -> None:
        with self.lock:
            self.judgments[provider] = copy.deepcopy(dict(judgment))
            self.attributions[provider] = attribution
            self.events.append(copy.deepcopy(dict(event)))

    def record_failure(self, provider: str, stage: str, event: Mapping[str, Any]) -> None:
        with self.lock:
            self.failure_stages[provider] = stage
            self.events.append(copy.deepcopy(dict(event)))

    def recorded_judgment(self, provider: str) -> dict[str, Any] | None:
        with self.lock:
            value = self.judgments.get(provider)
            return copy.deepcopy(value) if value is not None else None

    def attribution_for(self, provider: str) -> pc.ModelAttribution | None:
        with self.lock:
            return self.attributions.get(provider)

    def stage_for_failure(self, provider: str) -> str | None:
        with self.lock:
            return self.failure_stages.get(provider)

    def snapshot_counts(self) -> tuple[int, list[dict[str, Any]]]:
        with self.lock:
            return self.invocation_count, [copy.deepcopy(e) for e in self.events]

    def sorted_events(self) -> list[dict[str, Any]]:
        with self.lock:
            events = [copy.deepcopy(e) for e in self.events]
        return sorted(events, key=lambda e: (e.get("candidate_index") or 0, e.get("event") or "", e.get("outcome") or ""))


def _build_role_event(
    *,
    case_id: str,
    provider: str,
    configured_model: str,
    candidate_index: int,
    use_mock: bool,
    outcome: str,
    attribution: pc.ModelAttribution | None,
    failure_category: str | None = None,
    failure_type: str | None = None,
    failure_stage: str | None = None,
) -> dict[str, Any]:
    source = "mock" if use_mock else "llm"
    attribution_arg = _sanitized_attribution_object(attribution) if attribution is not None else None
    # ONE sanitized telemetry configured identity is used both inside the
    # attribution and for the event's configured_model audit arg.  Passing the
    # raw frozen configured name here while the attribution carried its masked
    # projection made W3a reject valid votes ("configured_model disagrees with
    # attribution") and turned them into UNKNOWN call failures.  The raw frozen
    # configured model still lives in the snapshot / W2 persisted configured_model
    # audit; only telemetry is projected through the shared redactor.
    if attribution_arg is not None:
        telemetry_configured = attribution_arg.configured_model
    else:
        telemetry_configured = _sanitize_attribution_string(configured_model) or ""
    kwargs: dict[str, Any] = dict(
        role=FAST_JUDGE_ROLE,
        stage=FAST_JUDGE_STAGE,
        event="attempt",
        outcome=outcome,
        source=source,
        instance_id=provider,
        configured_model=telemetry_configured,
        attribution=attribution_arg,
        case_id=case_id,
        attempt=1,
        candidate_index=candidate_index,
    )
    if outcome == "failed":
        kwargs.update(
            failure_category=failure_category or "unknown",
            failure_type=failure_type or "exception",
            failure_stage=failure_stage or "call",
        )
    event = pc.build_role_usage_event(**kwargs)
    # Corrected attribution contract: a failed attempt without any response
    # never claims the configured model as an actual model.  The shared helper
    # is authoritative; this defensive guard only clears a configured-fallback
    # attribution should an older helper revision still populate it.
    if outcome == "failed" and attribution is None and not use_mock:
        if event.get("model_source") == "configured":
            event["attributed_model"] = None
            event["model_source"] = None
            event["synthetic_mock"] = False
    return event


# ---------------------------------------------------------------------------
# Case outcome / metadata helpers
# ---------------------------------------------------------------------------

@dataclass
class _CaseOutcome:
    multi_result: MultiJudgeResult
    metadata: dict[str, Any]
    reused: int = 0
    rerun: int = 0


@dataclass
class _CaseFailure:
    exc: BaseException


@dataclass
class _LiveCase:
    """One dispatched case occupying a dispatch slot.

    A slot (and its global case lease) is released only after the case's
    thread has returned AND every candidate call of that attempt has really
    settled (abandoned/late calls keep the attempt's scope quota until their
    worker exits). ``done`` records that the case thread (freeze/commit) has
    already returned.
    """

    idx: int
    case_id: str
    lease: str | None
    done: bool = False


def _diagnostic_failure(provider: str, category: str, error_type: str, message: str) -> dict[str, Any]:
    failure = Failure(ErrorCategory(category), error_type, message)
    return {
        "instance_id": provider,
        "category": failure.category.value,
        "error_type": failure.error_type,
        "stage": "call",
        "message": failure.message,
    }


def _build_failures(result: CaseRaceResult, state: _AttemptState | None = None) -> list[dict[str, Any]]:
    """Sanitised non-adopted candidate diagnostics in frozen candidate order.

    Actual kernel failures keep their canonical category/error_type; they are
    augmented with the validation/call stage where known.  Candidates that are
    not adopted and have no recorded failure (abandoned/in-flight/cancelled or
    otherwise unadopted) receive an explicit, truthful non-voting diagnostic
    so K=0 and partial-K outcomes are self-describing.
    """
    adopted = set(result.decision.adopted_order)
    reason = result.decision.decision
    entries: list[dict[str, Any]] = []
    for provider in result.decision.candidates:
        if provider in adopted:
            continue
        failure = result.failures.get(provider)
        if isinstance(failure, Failure):
            stage = state.stage_for_failure(provider) if state is not None else None
            if not stage:
                stage = "validation" if failure.category is ErrorCategory.INVALID_OUTPUT else "call"
            entries.append({
                "instance_id": provider,
                "category": failure.category.value,
                "error_type": failure.error_type,
                "stage": stage,
                "message": failure.message,
            })
            continue
        if reason is DecisionReason.CANCELLED:
            entries.append(_diagnostic_failure(provider, "cancelled", "cancelled", "not adopted: race cancelled"))
        elif reason in (DecisionReason.CASE_DEADLINE, DecisionReason.TOTAL_BUDGET):
            entries.append(_diagnostic_failure(provider, "timeout", reason.value, f"not adopted: {reason.value}"))
        else:
            entries.append(_diagnostic_failure(provider, "cancelled", "not_adopted", f"not adopted: race decided ({reason.value})"))
    return entries


def _build_multi_judge_result(
    case_id: str,
    result: CaseRaceResult,
    attempt_id: str,
    state: _AttemptState | None,
) -> MultiJudgeResult:
    decision = result.decision
    ordered_judgments: dict[str, dict[str, Any]] = {}
    for provider in decision.adopted_order:
        ordered_judgments[provider] = thaw_value(result.judgments[provider])
    return MultiJudgeResult(
        case_id=case_id,
        judgments=ordered_judgments,
        adopted_order=list(decision.adopted_order),
        target=int(decision.target),
        candidate_providers=list(decision.candidates),
        failures=_build_failures(result, state),
        attempt_id=attempt_id,
        decision=decision.decision.value,
    )


def _ordered_union(orders: Sequence[Sequence[str]]) -> list[str]:
    seen: set[str] = set()
    union: list[str] = []
    for order in orders:
        for provider in order:
            if provider not in seen:
                seen.add(provider)
                union.append(provider)
    return union


# ---------------------------------------------------------------------------
# Stage context
# ---------------------------------------------------------------------------

class _StageContext:
    def __init__(
        self,
        *,
        snapshot: TaskModelSnapshot,
        candidates: tuple[str, ...],
        profile: Any | None,
        system_prompt: str,
        use_mock: bool,
        store: CaseStorePort,
        group: JudgeTaskGroup,
        scheduler: ProcessJudgeScheduler,
        task_deadline: float,
        clock: Callable[[], float],
        client_factory: Callable[..., Any],
        invoke_factory: Callable[..., InvokeFn] | None,
        root_token: CancelToken,
        cancel_source: Any,
        job_id: Any,
        job: Any,
        outer_runtime_context: RuntimeContext | None,
    ) -> None:
        self.snapshot = snapshot
        self.candidates = candidates
        self.target = min(3, len(candidates))
        self.policy: RacePolicy = snapshot.policy
        self.profile = profile
        self.system_prompt = system_prompt
        self.use_mock = use_mock
        self.store = store
        self.group = group
        self.scheduler = scheduler
        self.task_deadline = task_deadline
        self.clock = clock
        self.client_factory = client_factory
        self.invoke_factory = invoke_factory
        self.root = root_token
        self.cancel_source = cancel_source
        self.job_id = job_id
        self.job = job
        self.outer_runtime_context = outer_runtime_context
        self._preflight_lock = threading.Lock()
        self._preflight_done = False
        # Per-attempt judge scopes (keyed by case id) so the outer dispatcher
        # can tell when every candidate call of that case has settled.
        self._scope_lock = threading.Lock()
        self._scopes_by_case: dict[str, Any] = {}

    def _register_scope(self, case_id: str, scope: JudgeTaskScope) -> None:
        with self._scope_lock:
            self._scopes_by_case[case_id] = scope

    def _case_calls_settled(self, case_id: str) -> bool:
        """True once all candidate calls of ``case_id`` have really ended.

        No registered scope (restored case / failure before admission) means
        no call was ever issued. A registered scope's ``used`` counter holds
        even abandoned calls until their worker finally releases them
        (ADR-016 D4), so it reaching zero is the settlement point.
        """
        with self._scope_lock:
            scope = self._scopes_by_case.get(case_id)
        if scope is None:
            return True
        try:
            return int(scope.used) == 0
        except Exception:  # noqa: BLE001 - unreadable usage: lease TTL is the fallback
            return True

    # -- bindings preflight -------------------------------------------------
    def _binding_issue(self, instance_id: str) -> str | None:
        selected = self.snapshot.models.get(instance_id)
        if selected is None:
            return "instance_missing"
        if selected.enabled is not True:
            return "instance_disabled"
        try:
            binding = self.snapshot.resolve_client(instance_id)
        except Exception:  # noqa: BLE001 - unavailability is the diagnostic
            return "binding_unavailable"
        try:
            expected_thinking = bool(self.snapshot.thinking_by_id[instance_id])
            if (
                getattr(binding, "model_id", None) != instance_id
                or getattr(binding, "adapter", None) != selected.adapter
                or getattr(binding, "model", None) != selected.model
                or not isinstance(getattr(binding, "thinking", None), bool)
                or bool(getattr(binding, "thinking", None)) != expected_thinking
            ):
                return "binding_mismatch"
            if not self.use_mock:
                api_key = getattr(binding, "api_key", None)
                if not isinstance(api_key, str) or not api_key.strip():
                    return "credential_missing"
        except Exception:  # noqa: BLE001
            return "binding_mismatch"
        return None

    def ensure_bindings_available(self) -> None:
        with self._preflight_lock:
            if self._preflight_done:
                return
            issues: list[tuple[str, str]] = []
            for instance_id in self.candidates:
                code = self._binding_issue(instance_id)
                if code is not None:
                    issues.append((instance_id, code))
            if issues:
                raise UnrecoverableBindingError(issues)
            self._preflight_done = True

    # -- invocation closure -------------------------------------------------
    def _make_bound_invoke(self, case: Any, state: _AttemptState) -> InvokeFn:
        user_prompt = _build_reverse_user_prompt(case)
        system_prompt = self.system_prompt
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        snapshot = self.snapshot
        use_mock = bool(self.use_mock)
        case_id = case.case_id
        clock = self.clock
        client_factory = self.client_factory
        job_id, job = self.job_id, self.job
        temperature = float(REVERSE_JUDGE_PARAMS.get("temperature", 0.1))
        max_tokens = int(REVERSE_JUDGE_PARAMS.get("max_tokens", 8192))

        def _invoke(provider: str, token: CancelToken, kernel_deadline: float) -> Mapping[str, Any]:
            # ---- explicit worker-thread bindings (restored in finally) ----
            prev_job = None
            prev_runtime = None
            try:
                prev_job = bind_job_log(job_id, job)
            except Exception:  # noqa: BLE001 - logging attribution must not break calls
                prev_job = None
            try:
                prev_runtime = bind_runtime(RuntimeContext(use_mock_llm=use_mock, model_snapshot=snapshot))
                if cancel_requested(token):
                    try:
                        token.raise_if_cancelled()
                    except CallCancelled:
                        raise
                    raise CallCancelled("call cancelled", reason="cancelled")
                selected = snapshot.models[provider]
                binding = snapshot.resolve_client(provider)
                client = client_factory(provider, binding=binding)
                deadline = _BoundDeadline(kernel_deadline, clock)
                state.note_invocation()
                try:
                    response = client.chat(
                        messages=[{"role": m["role"], "content": m["content"]} for m in messages],
                        temperature=temperature,
                        max_tokens=max_tokens,
                        deadline=deadline,
                        cancel=token,
                    )
                except BaseException as exc:  # noqa: BLE001 - classified by kernel; never swallowed
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    category, failure_type, failure_stage = _classify_invocation_exception(exc)
                    try:
                        event = _build_role_event(
                            case_id=case_id,
                            provider=provider,
                            configured_model=selected.model,
                            candidate_index=state.candidate_index(provider),
                            use_mock=use_mock,
                            outcome="failed",
                            attribution=None,
                            failure_category=category,
                            failure_type=failure_type,
                            failure_stage=failure_stage,
                        )
                        state.record_failure(provider, failure_stage, event)
                    except Exception:  # noqa: BLE001 - telemetry must not mask the real failure
                        pass
                    raise
                # Response exists: truthful attribution from the same final
                # response (corrected W3a helper; synthetic only under mock).
                attribution: pc.ModelAttribution | None = None
                if isinstance(response, Mapping):
                    try:
                        attribution = pc.attribute_chat_response(
                            response,
                            instance_id=provider,
                            configured_model=selected.model,
                            mock=use_mock,
                        )
                    except Exception:  # noqa: BLE001 - attribution failure must not fake success
                        attribution = None
                try:
                    judgment = validate_judge_response(response, instance_id=provider)
                except InvalidJudgeOutputError as exc:
                    try:
                        event = _build_role_event(
                            case_id=case_id,
                            provider=provider,
                            configured_model=selected.model,
                            candidate_index=state.candidate_index(provider),
                            use_mock=use_mock,
                            outcome="failed",
                            attribution=attribution,
                            failure_category="invalid_output",
                            failure_type=exc.code,
                            failure_stage="validation",
                        )
                        state.record_failure(provider, "validation", event)
                    except Exception:  # noqa: BLE001
                        pass
                    raise
                if attribution is None:
                    # A mapping response always yields an attribution via the shared helper.
                    raise InvalidJudgeOutputError("attribution_unavailable")
                event = _build_role_event(
                    case_id=case_id,
                    provider=provider,
                    configured_model=selected.model,
                    candidate_index=state.candidate_index(provider),
                    use_mock=use_mock,
                    outcome="succeeded",
                    attribution=attribution,
                )
                state.record_success(provider, judgment, attribution, event)
                return judgment
            finally:
                if prev_runtime is not None:
                    try:
                        restore_runtime(prev_runtime)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    try:
                        restore_runtime(None)
                    except Exception:  # noqa: BLE001
                        pass
                if prev_job is not None:
                    try:
                        restore_job_log(prev_job)
                    except Exception:  # noqa: BLE001
                        pass

        return _invoke

    # -- per-case processing ------------------------------------------------
    def _abandon_quietly(self, attempt: AttemptHandle, reason: str) -> None:
        abandon = getattr(self.store, "abandon_partial", None)
        if not callable(abandon):
            return
        try:
            abandon(attempt, reason)
        except Exception:  # noqa: BLE001 - best-effort audit; original error/cancel wins
            pass

    def _now(self) -> float:
        value = float(self.clock())
        if not math.isfinite(value):
            raise ValueError("clock must return a finite number")
        return value

    def _restored_outcome(self, case_id: str, restored: RestoredCase) -> _CaseOutcome:
        result = restored.result
        if not isinstance(result, CaseRaceResult):
            raise StageIntegrityError(case_id, "restored_result_type")
        decision = result.decision
        if decision.case_id != case_id:
            raise StageIntegrityError(case_id, "restored_case_id_mismatch")
        if tuple(decision.candidates) != self.candidates:
            raise StageIntegrityError(case_id, "restored_candidates_mismatch")
        if tuple(result.judgments.keys()) != tuple(decision.adopted_order):
            raise StageIntegrityError(case_id, "restored_judgments_order_mismatch")
        for provider in decision.adopted_order:
            plain = thaw_value(result.judgments[provider])
            if not is_valid_persisted_judgment(plain):
                raise StageIntegrityError(case_id, "restored_judgment_invalid")
        multi = _build_multi_judge_result(case_id, result, restored.attempt_id, state=None)
        attributions = _metadata_attributions(decision.adopted_order, getattr(restored, "attributions", {}))
        meta = {
            "case_id": case_id,
            "status": "restored",
            "recovered": True,
            "attempt_id": restored.attempt_id,
            "decision": decision.decision.value,
            "target": int(decision.target),
            "candidates": list(decision.candidates),
            "adopted_order": list(decision.adopted_order),
            "adopted_count": len(decision.adopted_order),
            "failures": copy.deepcopy(multi.failures),
            "attributions": attributions,
            "committed_at": float(restored.committed_at),
            "invocations": 0,
            "role_usage": [],
            "previous_unrestorable": None,
            "cache_refs": {p: str(restored.cache_refs[p]) for p in decision.adopted_order if p in restored.cache_refs},
        }
        return _CaseOutcome(
            multi_result=multi,
            metadata=meta,
            reused=len(decision.adopted_order),
            rerun=0,
        )

    def _verify_race_result(
        self,
        result: Any,
        request: RaceRequest,
        state: _AttemptState | None,
        *,
        enforce_recorded: bool,
        check_agent_identity: bool = True,
    ) -> None:
        case_id = request.case_id
        if not isinstance(result, CaseRaceResult):
            raise StageIntegrityError(case_id, "result_type")
        decision = result.decision
        if not isinstance(decision, CaseDecision):
            raise StageIntegrityError(case_id, "decision_type")
        if decision.case_id != request.case_id:
            raise StageIntegrityError(case_id, "case_id_mismatch")
        if tuple(decision.candidates) != tuple(request.candidates):
            raise StageIntegrityError(case_id, "candidates_mismatch")
        if int(decision.target) != int(request.target):
            raise StageIntegrityError(case_id, "target_mismatch")
        adopted = tuple(decision.adopted_order)
        if len(set(adopted)) != len(adopted) or any(p not in request.candidates for p in adopted):
            raise StageIntegrityError(case_id, "adopted_membership")
        if len(adopted) > int(request.target):
            raise StageIntegrityError(case_id, "adopted_exceeds_target")
        if tuple(result.judgments.keys()) != adopted:
            raise StageIntegrityError(case_id, "judgments_keys_not_adopted_order")
        for provider in adopted:
            plain = thaw_value(result.judgments[provider])
            if not is_valid_persisted_judgment(plain):
                raise StageIntegrityError(case_id, "adopted_judgment_invalid")
            if enforce_recorded and state is not None:
                recorded = state.recorded_judgment(provider)
                if recorded is None:
                    raise StageIntegrityError(case_id, "adopted_provider_without_valid_invocation")
                if plain != recorded:
                    raise StageIntegrityError(case_id, "adopted_judgment_differs_from_invocation")
            if check_agent_identity and plain.get("agent_name") != provider:
                raise StageIntegrityError(case_id, "adopted_agent_identity_mismatch")
        for provider, failure in result.failures.items():
            if provider in adopted:
                raise StageIntegrityError(case_id, "failed_provider_adopted")
            if not isinstance(failure, Failure):
                raise StageIntegrityError(case_id, "failure_type_invalid")

    def _process_case(self, case: Any) -> _CaseOutcome:
        case_id = case.case_id
        previous_unrestorable: dict[str, Any] | None = None
        try:
            restored = self.store.load(case_id, self.snapshot)
        except UnrestorableCase as exc:
            raw_code = getattr(exc, "code", "unrestorable")
            safe_code = raw_code if isinstance(raw_code, str) and raw_code else "unrestorable"
            if safe_code in _FATAL_RECORD_UNRESTORABLE_CODES:
                # Whole-record damage is not a single-case stale attempt: do
                # not start a paid attempt whose commit would be refused.
                raise StageDecisionRecordError(case_id, safe_code) from None
            previous_unrestorable = {
                "case_id": case_id,
                "code": _safe_label(safe_code),
                "attempt_id": getattr(exc, "attempt_id", None),
                "reason": redact_text(getattr(exc, "reason", "") or "", limit=160),
            }
            restored = None
        except DecisionRecordError as exc:
            raise StageDecisionRecordError(case_id, getattr(exc, "code", "record_error")) from None
        if restored is not None:
            outcome = self._restored_outcome(case_id, restored)
            outcome.metadata["previous_unrestorable"] = None
            return outcome

        if self.root.cancelled or cancel_requested(self.cancel_source):
            raise _CaseCancelled()
        # Binding preflight is only required before real calls.  An already
        # expired task deadline lets the kernel return a terminal K=0 outcome
        # without any invocation, so no local credential is needed for it.
        deadline_passed = self._now() >= self.task_deadline
        if not deadline_passed:
            self.ensure_bindings_available()

        try:
            attempt: AttemptHandle = self.store.begin_attempt(case_id, self.snapshot)
        except OSError as exc:
            # W2 begin_attempt writes its initial archive/status; a durability
            # OSError poisons this task directory.  Never retry here.
            raise StageDurabilityError(
                "begin_attempt", case_id=case_id, error_type=type(exc).__name__
            ) from None
        scope: JudgeTaskScope | None = None
        state: _AttemptState | None = None
        committed = False
        commit_attempted = False
        try:
            scope = self.group.bind_scope(ledger=attempt.ledger)
            self._register_scope(case_id, scope)
            state = _AttemptState(case_id=case_id, candidates=self.candidates)
            if self.invoke_factory is not None:
                user_prompt = _build_reverse_user_prompt(case)
                invoke = self.invoke_factory(
                    case_id=case_id,
                    snapshot=self.snapshot,
                    use_mock=self.use_mock,
                    system_prompt=self.system_prompt,
                    user_prompt=user_prompt,
                    client_factory=self.client_factory,
                    clock=self.clock,
                )
                if not callable(invoke):
                    raise TypeError("invoke_factory must return a callable InvokeFn")
                custom_invoke = True
            else:
                invoke = self._make_bound_invoke(case, state)
                custom_invoke = False
            request = RaceRequest(case_id=case_id, candidates=self.candidates, policy=self.policy)
            result = scope.race_case(
                request,
                invoke,
                job_token=self.root,
                task_deadline=self.task_deadline,
                revision=None,
            )
            if (
                self.root.cancelled
                or result.decision.decision is DecisionReason.CANCELLED
                or cancel_requested(self.cancel_source)
            ):
                raise _CaseCancelled()
            self._verify_race_result(result, request, state, enforce_recorded=not custom_invoke)

            store_attributions: dict[str, dict[str, Any]] = {}
            if not custom_invoke:
                for provider in result.decision.adopted_order:
                    attribution = state.attribution_for(provider)
                    if attribution is None:
                        raise StageIntegrityError(case_id, "adopted_provider_missing_attribution")
                    store_attributions[provider] = _attribution_for_store(provider, attribution)

            # ---- COMMIT-WINS LINEARIZATION POINT --------------------------
            # This is the LAST pre-commit cancellation check, after all
            # verification/attribution work for the whole (possibly
            # multi-candidate) result and immediately before entering the
            # durable commit.  Cancellation observed at or before this point
            # rejects the attempt: no cache/ledger freeze/marker/on_result/
            # adoption, attempt abandoned, JobCancelled.  Cancellation arriving
            # once commit has been entered (e.g. from a raw threading.Event set
            # inside W2's cache-write hook) does NOT roll back, abandon or
            # delete the attempt: W2 commit wins and completes normally.
            if self.root.cancelled or cancel_requested(self.cancel_source):
                raise _CaseCancelled()

            commit_attempted = True
            try:
                self.store.commit(attempt, result, attributions=store_attributions)
            except OSError as exc:
                # Includes cache/ledger/marker writes and POSIX directory fsync
                # failures.  Fatal to this task directory: no automatic retry
                # (the outer handler abandons the attempt best-effort once).
                raise StageDurabilityError(
                    "commit",
                    case_id=case_id,
                    attempt_id=attempt.attempt_id,
                    error_type=type(exc).__name__,
                ) from None
            committed = True

            # Canonical sanitised authority + persisted attributions come from
            # the store itself; never hand unsanitised in-memory payloads on.
            try:
                canonical = self.store.load(case_id, self.snapshot)
            except BaseException as exc:  # noqa: BLE001 - reported as controlled stage error
                raise StagePostCommitError(case_id, attempt.attempt_id, type(exc).__name__) from None
            if canonical is None or canonical.attempt_id != attempt.attempt_id:
                raise StagePostCommitError(case_id, attempt.attempt_id, "canonical_record_missing_or_other_attempt")
            canonical_result = canonical.result
            if (
                not isinstance(canonical_result, CaseRaceResult)
                or tuple(canonical_result.decision.adopted_order) != tuple(result.decision.adopted_order)
                or tuple(canonical_result.decision.candidates) != self.candidates
                or canonical_result.decision.case_id != case_id
            ):
                raise StagePostCommitError(case_id, attempt.attempt_id, "canonical_result_mismatch")
            self._verify_race_result(
                canonical_result,
                request,
                state if not custom_invoke else None,
                enforce_recorded=False,
                # W2 may legitimately redact a credential-shaped/long identifier
                # string inside the persisted judgment; provider identity is
                # already bound by the adopted key and pre-commit raw check.
                check_agent_identity=False,
            )

            multi = _build_multi_judge_result(case_id, canonical_result, attempt.attempt_id, state if not custom_invoke else None)
            decision = canonical_result.decision
            attributions = _metadata_attributions(decision.adopted_order, canonical.attributions)
            invocations, _events = state.snapshot_counts() if not custom_invoke else (0, [])
            events = state.sorted_events() if not custom_invoke else []
            meta = {
                "case_id": case_id,
                "status": "committed",
                "recovered": False,
                "attempt_id": attempt.attempt_id,
                "decision": decision.decision.value,
                "target": int(decision.target),
                "candidates": list(decision.candidates),
                "adopted_order": list(decision.adopted_order),
                "adopted_count": len(decision.adopted_order),
                "failures": copy.deepcopy(multi.failures),
                "attributions": attributions,
                "committed_at": float(canonical.committed_at),
                "invocations": int(invocations),
                "role_usage": events,
                "previous_unrestorable": previous_unrestorable,
                "cache_refs": {
                    p: str(canonical.cache_refs[p]) for p in decision.adopted_order if p in canonical.cache_refs
                },
            }
            return _CaseOutcome(
                multi_result=multi,
                metadata=meta,
                reused=0,
                rerun=int(invocations),
            )
        except BaseException as exc:
            if not committed:
                if isinstance(exc, (_CaseCancelled, JobCancelled)):
                    reason = "cancelled"
                elif isinstance(exc, StageIntegrityError):
                    reason = "integrity_error"
                elif commit_attempted:
                    reason = "commit_failed"
                else:
                    reason = "attempt_failed"
                self._abandon_quietly(attempt, reason)
            if isinstance(exc, DecisionRecordError):
                # Includes commit-time DecisionRecordCorruptError/SchemaError:
                # never retried or overwritten; report an actionable safe error.
                raise StageDecisionRecordError(case_id, getattr(exc, "code", "record_error")) from None
            raise
        finally:
            if scope is not None:
                try:
                    scope.close()
                except Exception:  # noqa: BLE001 - cleanup must not mask outcome/error
                    pass

    # -- case thread / dispatcher -------------------------------------------
    def _run_case_safe(self, case: Any) -> _CaseOutcome | _CaseFailure:
        try:
            return self._process_case(case)
        except BaseException as exc:  # noqa: BLE001 - delivered to caller thread for deterministic re-raise
            return _CaseFailure(exc)

    def _run_in_case_thread(self, case: Any) -> _CaseOutcome | _CaseFailure:
        prev_job = None
        prev_runtime = None
        bound_job = False
        try:
            prev_job = bind_job_log(self.job_id, self.job)
            bound_job = True
        except Exception:  # noqa: BLE001
            bound_job = False
        if self.outer_runtime_context is not None:
            try:
                prev_runtime = bind_runtime(self.outer_runtime_context)
            except Exception:  # noqa: BLE001
                prev_runtime = None
        try:
            return self._run_case_safe(case)
        finally:
            if prev_runtime is not None:
                try:
                    restore_runtime(prev_runtime)
                except Exception:  # noqa: BLE001
                    pass
            if bound_job and prev_job is not None:
                try:
                    restore_job_log(prev_job)
                except Exception:  # noqa: BLE001
                    pass

    def _release_lease(self, release: Callable[[str], None] | None, lease: str | None) -> None:
        if lease is None or release is None:
            return
        try:
            release(lease)
        except Exception:  # noqa: BLE001 - lease release failure handled by outer lease TTL
            pass


# ---------------------------------------------------------------------------
# Type alias for injected store (duck-typed; production CaseDecisionStore)
# ---------------------------------------------------------------------------

CaseStorePort = Any


# ---------------------------------------------------------------------------
# Public stage entry point
# ---------------------------------------------------------------------------

def run_fast_judge_stage(
    cases: Sequence[Any],
    *,
    snapshot: TaskModelSnapshot,
    output_dir: Path | str | None = None,
    profile: Any | None = None,
    use_mock: bool | None = None,
    cancel_event: Any | None = None,
    scheduler: ProcessJudgeScheduler | None = None,
    pool_workers: int | None = None,
    max_inflight: int | None = None,
    per_model: Mapping[str, int | None] | None = None,
    max_workers: int | None = None,
    config: Any | None = None,
    dynamic: Any | None = None,
    tracker: Any | None = None,
    case_concurrency: int | None = None,
    task_deadline: float | None = None,
    store: Any | None = None,
    judgment_cache_path: Path | str | None = None,
    decision_path: Path | str | None = None,
    clock: Callable[[], float] | None = None,
    client_factory: Callable[..., Any] | None = None,
    invoke_factory: Callable[..., InvokeFn] | None = None,
    on_result: Callable[[int, Any, MultiJudgeResult], None] | None = None,
) -> MultiJudgeOutput:
    """Run Step 4 for all ``cases`` with frozen candidates, recovery and racing.

    Parameters (all keyword-only except ``cases``)
    ------------------------------------------------
    cases
        Ordered sequence of ``ReverseCase``-like objects.  Result order follows
        this input order; duplicate/empty ``case_id`` values are rejected.
    snapshot
        Frozen :class:`TaskModelSnapshot`.  Only ``snapshot.judge_candidates``
        are used as candidates; nothing is re-selected or read from env.
    output_dir
        Task output directory.  Default files are
        ``<output_dir>/adopted_judgments.jsonl`` (new durable adopted cache) and
        ``<output_dir>/judge_decisions.json`` (commit marker), with W2's
        ``judge_attempt_ledgers/`` beside the marker.  Required unless an
        injected ``store`` is supplied.
    profile
        Controller profile passed to the existing shared reverse-judge system
        prompt builder (``_build_judge_system_prompt``).  ``None`` = base prompt.
    use_mock
        Explicit mock runtime flag bound on worker threads.  ``None`` resolves
        from the current runtime context / existing ``use_mock_llm`` fallback.
    cancel_event
        Optional job cancellation source: raw ``threading.Event``,
        ``CancelToken`` or duck-typed event.  Bridged to the task root token;
        never mutated by the stage.
    scheduler / pool_workers
        Inject an independent :class:`ProcessJudgeScheduler` for isolation, or
        let production lazily use the single process-shared scheduler.  The
        automatic path calls
        ``get_process_judge_scheduler(max_workers=pool_workers or requested_inflight,
        clock=clock, reuse_existing_capacity=True)``: the first task fixes the
        physical pool; later tasks requesting a different size reuse that same
        physical pool (never recreated/resized, never a config-mismatch
        ValueError) and their own requested limits are safely clamped to it by
        ``bind_task`` with truthful requested/effective/warnings metadata.
    max_inflight, per_model, max_workers
        Task-requested capacity passed to ``scheduler.bind_task(...)`` exactly
        once for this stage call.  Defaults: ``max_inflight`` =
        effective case window × ``len(candidates)`` (the upper bound of live
        calls while a case occupies its dispatch slot; it sizes the pool and
        is never a separate throttle); ``per_model`` from each frozen model's
        declared ``max_concurrency``; ``max_workers=None`` (task allowance =
        physical pool size, or on the automatic path an explicitly supplied
        ``pool_workers`` becomes the requested worker allowance so a smaller
        existing pool yields an honest clamp warning).
        Requested/effective values and clamp warnings are reported truthfully
        in ``output.metadata``; a task never exceeds its explicit logical
        ``max_workers``/``max_inflight`` caps even when the shared physical
        pool is larger.
    config, dynamic, tracker, case_concurrency
        Optional legacy outer helpers: ``config`` only supplies a default
        ``case_concurrency`` (its legacy ``max_inflight`` no longer sizes this
        stage); ``dynamic`` (duck-typed ``DynamicConcurrency``) controls the
        outer case-dispatch window and leases. A dispatched case's dispatch
        slot and its global lease are released together only after the case
        thread returned AND all candidate calls of that attempt have really
        settled (abandoned/late calls keep the attempt's scope quota until
        their worker exits). Normal completion therefore waits for every
        attempt to settle before the stage returns; an abort/cancellation
        releases any remaining leases immediately instead of waiting.
        ``tracker`` receives ``add(reused=k, rerun=calls)``;
        effective case concurrency = ``dynamic.max_workers`` else
        ``case_concurrency`` else ``config.case_concurrency`` else 1.  Model
        calls always execute only in the W1 shared scheduler pool.
    task_deadline
        Optional absolute monotonic task deadline in ``clock`` domain.  Default
        ``clock() + snapshot.policy.total_budget_seconds``; passed to every
        ``race_case``.  Per-case timeout and grace come from the frozen policy.
    store
        Optional pre-built ``CaseDecisionStore`` (isolation tests / custom
        ports).  When omitted the stage builds one over the new paths above.
    judgment_cache_path, decision_path
        Optional explicit overrides for the constructed store's files.
    clock
        Monotonic clock used for the task deadline and the ``Deadline`` object
        handed to each chat call.  Must be the same clock domain as the
        scheduler's (default ``time.monotonic`` for both).
    client_factory
        Optional ``get_llm``-compatible factory ``(instance_id, binding=...)``.
        Default resolves the real ``app.v4.llm.factory.get_llm`` lazily inside
        the bound worker context.  Tests inject invented fake factories.
    invoke_factory
        Optional low-level override returning an ``InvokeFn`` for an attempt
        (advanced tests only).  When supplied, the stage still performs strict
        result validation/commit but cannot record default invocation
        attributions/events, so the optional attribution channel is empty.
    on_result
        Optional callback ``(index, case, MultiJudgeResult)`` invoked in the
        calling thread for each successfully completed case (deterministic
        input order in sequential mode).

    Returns
    -------
    MultiJudgeOutput
        Authoritative new-path output: legacy fields preserved
        (``generated_at``, ``total_cases``, ``providers``, ``results``) plus
        ``candidates``, ``target``, ``adopted_order`` (ordered union),
        ``attempt_id`` (single/common truthful W2 attempt id, otherwise
        ``None``; never invented) and JSON-safe non-secret ``metadata``.

    Raises
    ------
    JobCancelled
        Task/job cancellation was observed at or before the commit-wins
        linearization point for at least one requested case (that attempt is
        abandoned and never committed).  Cancellation arriving after a case
        already entered its durable commit does NOT cancel that committed
        attempt: W2 commit completes, its ``on_result`` callback runs, and if
        all requested cases end durable/restored this function returns the
        authoritative output even with the raw event set (W4b then maps the
        job via its own cancel check).  Independent non-cancellation errors
        (e.g. ``StageDurabilityError`` from a commit OSError reached after the
        event was set, or an ``on_result`` callback exception) always surface
        as themselves and are never rewritten to ``JobCancelled``.
        ``BaseException`` like the shared job cancellation type, so callers
        must catch it before ``Exception``.
    UnrecoverableBindingError, StageCapacityError, StageDecisionRecordError,
    StageIntegrityError, StagePostCommitError, FastJudgeStageError
        Explicit safe stage failures (see class docstrings).
    DecisionStoreError / OSError / etc.
        Store/commit failures propagate after best-effort attempt abandonment;
        no automatic second paid attempt is started inside the same call.
    """
    # ---- input validation (no side effects yet) ---------------------------
    if not isinstance(snapshot, TaskModelSnapshot):
        raise TypeError("snapshot must be a frozen TaskModelSnapshot")
    candidates = tuple(snapshot.judge_candidates)
    if not candidates:
        raise ValueError("snapshot.judge_candidates must not be empty")
    policy = snapshot.policy
    if not isinstance(policy, RacePolicy):
        raise TypeError("snapshot.policy must be a RacePolicy")
    case_list = list(cases)
    seen_ids: set[str] = set()
    for case in case_list:
        cid = getattr(case, "case_id", None)
        if not isinstance(cid, str) or not cid.strip():
            raise ValueError("every case must expose a non-empty string case_id")
        if cid in seen_ids:
            raise ValueError(f"duplicate case_id: {cid!r}")
        seen_ids.add(cid)

    if use_mock is None:
        from app.v4.llm.factory import use_mock_llm as _resolve_mock

        use_mock = bool(_resolve_mock())
    elif not isinstance(use_mock, bool):
        raise TypeError("use_mock must be a bool or None")

    if clock is None:
        clock = time.monotonic
    elif not callable(clock):
        raise TypeError("clock must be a zero-argument callable")
    if client_factory is None:
        client_factory = _default_client_factory
    elif not callable(client_factory):
        raise TypeError("client_factory must be callable or None")
    if invoke_factory is not None and not callable(invoke_factory):
        raise TypeError("invoke_factory must be callable or None")
    if on_result is not None and not callable(on_result):
        raise TypeError("on_result must be callable or None")

    if dynamic is not None:
        try:
            case_workers = _positive_int(getattr(dynamic, "max_workers", 1), "dynamic.max_workers")
        except Exception:
            case_workers = 1
    elif case_concurrency is not None:
        case_workers = _positive_int(case_concurrency, "case_concurrency")
    else:
        cfg_workers = getattr(config, "case_concurrency", None) if config is not None else None
        case_workers = int(cfg_workers) if isinstance(cfg_workers, int) and not isinstance(cfg_workers, bool) and cfg_workers >= 1 else 1

    # Task-level in-flight capacity follows the dispatch window and the frozen
    # candidate count: every live case may hold up to len(candidates) calls
    # until its attempt settles (the dispatch slot + global lease are released
    # only then). It is therefore a pool-sizing upper bound, not an independent
    # throttle. The legacy DEGRADATION_MAX_INFLIGHT / config.max_inflight value
    # is not used to size the frozen stage (it only served the old drain path).
    if max_inflight is None:
        requested_inflight = _positive_int(
            case_workers * len(candidates), "max_inflight"
        )
    else:
        requested_inflight = _positive_int(max_inflight, "max_inflight")
    if max_workers is not None:
        max_workers = _positive_int(max_workers, "max_workers")
    if pool_workers is not None:
        pool_workers = _positive_int(pool_workers, "pool_workers")
    if per_model is None:
        requested_per_model: Mapping[str, int | None] | None = {
            cid: snapshot.models[cid].max_concurrency for cid in candidates
        }
    else:
        if not isinstance(per_model, Mapping):
            raise TypeError("per_model must be a mapping of instance id -> int or None")
        requested_per_model = dict(per_model)

    # ---- store (constructed only when not injected) -----------------------
    system_prompt = _build_judge_system_prompt(profile)
    prompt_version = _prompt_version_for_system_prompt(system_prompt)
    if store is None:
        if output_dir is None:
            raise ValueError("run_fast_judge_stage requires output_dir when no store is injected")
        out_path = Path(output_dir)
        default_cache, default_decision = fast_judge_store_paths(out_path)
        cache_file = Path(judgment_cache_path) if judgment_cache_path is not None else default_cache
        decision_file = Path(decision_path) if decision_path is not None else default_decision
        if decision_path is None:
            try:
                out_path.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StageDurabilityError(
                    "prepare_output_dir", error_type=type(exc).__name__
                ) from None
        store = CaseDecisionStore(
            FileJudgmentCache(cache_file),
            decision_file,
            judgment_validator=is_valid_persisted_judgment,
            prompt_version=prompt_version,
            validity_version=FAST_JUDGE_VALIDITY_VERSION,
        )

    # ---- one task group on the process-shared scheduler -------------------
    automatic_scheduler = scheduler is None
    if automatic_scheduler:
        physical_workers = pool_workers if pool_workers is not None else requested_inflight
        # Opt in to safe capacity reuse: the first task fixes the one physical
        # process pool; later tasks requesting a different physical size get
        # that same pool back (never recreated/resized, never a raw ValueError)
        # and bind_task reports their own requested vs. effective clamp/warn.
        scheduler = get_process_judge_scheduler(
            max_workers=physical_workers,
            clock=clock,
            reuse_existing_capacity=True,
        )
    elif not isinstance(scheduler, ProcessJudgeScheduler):
        raise TypeError("scheduler must be a ProcessJudgeScheduler instance or None")

    # Explicit logical task worker request: ``max_workers`` wins; otherwise an
    # explicitly supplied ``pool_workers`` on the automatic-scheduler path is
    # also the task's requested worker allowance (on a fresh singleton this is
    # identical to W1's default; on an already-existing different physical
    # pool it truthfully yields requested_workers=pool_workers vs effective
    # clamped to the real pool with a W1 warning).  With neither supplied the
    # task allowance defaults to the actual pool size via bind_task(None).
    requested_task_workers = max_workers
    if requested_task_workers is None and automatic_scheduler and pool_workers is not None:
        requested_task_workers = pool_workers

    group: JudgeTaskGroup | None = None
    bridge = _CancelBridge(cancel_event)
    try:
        started_at = float(clock())
        if not math.isfinite(started_at):
            raise ValueError("clock must return a finite number")
        if task_deadline is None:
            effective_deadline = started_at + float(policy.total_budget_seconds)
            if not math.isfinite(effective_deadline):
                raise ValueError("task deadline is not finite")
        else:
            effective_deadline = _finite_number(task_deadline, "task_deadline")

        group = scheduler.bind_task(
            max_inflight=requested_inflight,
            per_model=requested_per_model,
            max_workers=requested_task_workers,
        )
        capacity_snapshot = copy.deepcopy(group.capacity)
        requested_capacity = {
            "max_inflight": int(group.requested_inflight),
            "max_workers": int(group.requested_workers),
            "per_model": dict(group.per_model_requested),
        }
        effective_capacity = {
            "max_inflight": int(group.effective_inflight),
            "max_workers": int(group.effective_workers),
            "per_model": dict(group.per_model_effective),
        }
        warnings = [copy.deepcopy(dict(w)) for w in group.capacity_warnings]
        if case_list and len(candidates) > int(group.effective_inflight):
            raise StageCapacityError(
                required=len(candidates),
                effective_inflight=int(group.effective_inflight),
                capacity=capacity_snapshot,
            )

        # Restart hygiene: mark leftover pending attempts of this task dir as
        # interrupted/unknown before any new attempt.  Complete committed
        # decisions are untouched.  A clean directory performs no write.
        interrupted_marked: list[dict[str, Any]] = []
        marker = getattr(store, "mark_interrupted_running_unknown", None)
        if callable(marker):
            try:
                marked = marker(reason="fast judge stage started; earlier in-flight attempts are unknown")
            except DecisionRecordError as exc:
                first_case = case_list[0].case_id if case_list else "<task>"
                raise StageDecisionRecordError(first_case, getattr(exc, "code", "record_error")) from None
            except OSError as exc:
                raise StageDurabilityError(
                    "restart_marker_scan", error_type=type(exc).__name__
                ) from None
            for info in marked or ():
                interrupted_marked.append({
                    "attempt_id": getattr(info, "attempt_id", None),
                    "case_id": getattr(info, "case_id", None),
                    "state": getattr(info, "state", None),
                })

        context = _StageContext(
            snapshot=snapshot,
            candidates=candidates,
            profile=profile,
            system_prompt=system_prompt,
            use_mock=bool(use_mock),
            store=store,
            group=group,
            scheduler=scheduler,
            task_deadline=effective_deadline,
            clock=clock,
            client_factory=client_factory,
            invoke_factory=invoke_factory,
            root_token=bridge.token,
            cancel_source=cancel_event,
            job_id=current_job_id(),
            job=current_job(),
            outer_runtime_context=current_runtime(),
        )

        # ---- outer case dispatch ------------------------------------------
        total = len(case_list)
        outcomes: list[_CaseOutcome | None] = [None] * total
        errors: list[BaseException] = []
        saw_cancel = False

        def _after_success(idx: int, case: Any, outcome: _CaseOutcome) -> None:
            if tracker is not None:
                add = getattr(tracker, "add", None)
                if callable(add):
                    add(reused=int(outcome.reused), rerun=int(outcome.rerun))
            if on_result is not None:
                on_result(idx, case, outcome.multi_result)

        def _handle_result(idx: int, case: Any, wrapped: _CaseOutcome | _CaseFailure) -> None:
            nonlocal saw_cancel
            if isinstance(wrapped, _CaseFailure):
                exc = wrapped.exc
                if isinstance(exc, (_CaseCancelled, JobCancelled)):
                    saw_cancel = True
                    return
                errors.append(exc)
                bridge.token.cancel("stage_aborted")
                return
            outcomes[idx] = wrapped
            try:
                _after_success(idx, case, wrapped)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
                bridge.token.cancel("stage_aborted")

        try:
            if total > 0 and (case_workers <= 1 or total == 1):
                for idx, case in enumerate(case_list):
                    bridge.poll_now()
                    if bridge.token.cancelled or errors:
                        if bridge.token.cancelled:
                            saw_cancel = True
                        break
                    wrapped = context._run_case_safe(case)
                    _handle_result(idx, case, wrapped)
            elif total > 0:
                executor = ThreadPoolExecutor(max_workers=case_workers, thread_name_prefix=_THREAD_PREFIX_CASE)
                futures: dict[Future, int] = {}
                live: dict[int, _LiveCase] = {}
                next_idx = 0
                current_limit = case_workers
                acquire_lease = getattr(dynamic, "acquire_lease", None) if dynamic is not None else None
                release_lease = getattr(dynamic, "release_lease", None) if dynamic is not None else None
                limit_provider = getattr(dynamic, "limit_provider", None) if dynamic is not None else None
                if not callable(acquire_lease):
                    acquire_lease = None
                if not callable(release_lease) or acquire_lease is None:
                    release_lease = None
                if not callable(limit_provider):
                    limit_provider = None

                def _drain_completed(timeout: float) -> None:
                    done, _pending = wait(
                        list(futures), timeout=timeout, return_when=FIRST_COMPLETED
                    )
                    for future in done:
                        idx = futures.pop(future)
                        entry = live.get(idx)
                        if entry is not None:
                            entry.done = True
                        try:
                            wrapped = future.result()
                        except BaseException as exc:  # noqa: BLE001
                            wrapped = _CaseFailure(exc)
                        _handle_result(idx, case_list[idx], wrapped)

                def _settle_finished() -> None:
                    # A case keeps its dispatch slot and global lease until its
                    # thread has returned AND every candidate call of that
                    # attempt has really settled (abandoned calls keep holding
                    # the scope quota until their worker finally exits).
                    for idx in list(live.keys()):
                        entry = live[idx]
                        if not entry.done:
                            continue
                        if not context._case_calls_settled(entry.case_id):
                            continue
                        context._release_lease(release_lease, entry.lease)
                        live.pop(idx, None)

                try:
                    while next_idx < total or futures or live:
                        bridge.poll_now()
                        _settle_finished()
                        stopping = bool(errors) or bridge.token.cancelled
                        if not stopping:
                            if limit_provider is not None:
                                try:
                                    current_limit = max(1, int(limit_provider()))
                                except Exception:  # noqa: BLE001 - keep previous allowance
                                    current_limit = max(1, current_limit)
                                current_limit = min(case_workers, current_limit)
                            else:
                                current_limit = case_workers
                            while (
                                next_idx < total
                                and len(live) < current_limit
                                and not errors
                                and not bridge.token.cancelled
                            ):
                                lease: str | None = None
                                if acquire_lease is not None:
                                    try:
                                        lease = acquire_lease()
                                    except BaseException as exc:  # noqa: BLE001
                                        errors.append(exc)
                                        bridge.token.cancel("stage_aborted")
                                        break
                                    if not lease:
                                        break
                                try:
                                    future = executor.submit(context._run_in_case_thread, case_list[next_idx])
                                except BaseException as exc:  # noqa: BLE001
                                    context._release_lease(release_lease, lease)
                                    errors.append(exc)
                                    bridge.token.cancel("stage_aborted")
                                    break
                                futures[future] = next_idx
                                live[next_idx] = _LiveCase(
                                    idx=next_idx,
                                    case_id=case_list[next_idx].case_id,
                                    lease=lease,
                                )
                                next_idx += 1
                        if not futures:
                            if stopping or next_idx >= total:
                                # Aborted, or every case was submitted and only
                                # unsettled candidate calls remain: stop dispatching.
                                # Abort path: the finally below releases remaining
                                # leases immediately; normal path: keep polling until
                                # every attempt settles and its lease is released.
                                if stopping or not live:
                                    break
                                time.sleep(0.05)
                                continue
                            # All submissions blocked by the global lease gate or
                            # by slots still held by unsettled attempts.
                            time.sleep(0.05)
                            continue
                        _drain_completed(0.05)
                finally:
                    _settle_finished()
                    for entry in list(live.values()):
                        context._release_lease(release_lease, entry.lease)
                    live.clear()
                    if errors or bridge.token.cancelled:
                        bridge.token.cancel("stage_aborted")
                    executor.shutdown(wait=True, cancel_futures=False)
        finally:
            context._preflight_done = False

        # ---- final disposition --------------------------------------------
        # COMMIT-WINS: a cancellation event raised after an attempt passed its
        # last pre-commit check is irrelevant to that durable outcome.  When
        # every requested case has a durable/restored outcome, return the
        # authoritative output even if the raw event is now set (W4b maps the
        # job to CANCELED via its own raise_if_cancelled boundary).  Only when
        # some case was unstarted/cancelled before its linearization point (or
        # genuinely failed/abandoned without commit) may the stage still raise
        # JobCancelled; already committed cases remain valid/restorable and
        # their on_result callbacks already ran.
        external_cancel = bridge.external_seen or cancel_requested(cancel_event)
        all_requested_durable = total > 0 and all(outcome is not None for outcome in outcomes)
        if errors:
            # Independent (non-cancellation) failures always win, regardless of
            # any raw/external cancel event that happened to be set before,
            # during or after a commit.  "Commit wins" means cancellation does
            # not alter an entered commit's outcome *or errors*: e.g. a W2
            # commit OSError must still surface as StageDurabilityError and a
            # raising on_result consumer must still surface its own exception
            # even if the raw job Event was set inside the commit hook.  Only
            # pure cancellation-class errors may be mapped to JobCancelled
            # because external cancellation was observed.
            independent_errors = [exc for exc in errors if not _is_cancellation_error(exc)]
            if independent_errors:
                raise independent_errors[0]
            if external_cancel:
                raise JobCancelled("fast judge stage was cancelled by the job")
            raise errors[0]
        if not all_requested_durable:
            if external_cancel:
                raise JobCancelled("fast judge stage was cancelled by the job")
            if saw_cancel or bridge.token.cancelled:
                raise JobCancelled("fast judge stage was cancelled")
            if any(outcome is None for outcome in outcomes):
                missing = [case_list[i].case_id for i, o in enumerate(outcomes) if o is None]
                raise StageIntegrityError(missing[0] if missing else "<task>", "missing_case_outcome")

        final_outcomes: list[_CaseOutcome] = [o for o in outcomes if o is not None]
        multi_results = [o.multi_result for o in final_outcomes]
        case_metas = [copy.deepcopy(o.metadata) for o in final_outcomes]
        all_attempt_ids = [r.attempt_id for r in multi_results]
        if multi_results and all(aid is not None for aid in all_attempt_ids) and len(set(all_attempt_ids)) == 1:
            output_attempt_id: str | None = all_attempt_ids[0]
        else:
            output_attempt_id = None
        union_order = _ordered_union([r.adopted_order or [] for r in multi_results])

        judge_usage: list[dict[str, Any]] = []
        recovered_cases: list[str] = []
        new_attempt_cases: list[str] = []
        unrestorable_cases: list[dict[str, Any]] = []
        for meta in case_metas:
            judge_usage.extend(copy.deepcopy(meta.get("role_usage") or []))
            if meta.get("status") == "restored":
                recovered_cases.append(meta["case_id"])
            else:
                new_attempt_cases.append(meta["case_id"])
            if meta.get("previous_unrestorable"):
                unrestorable_cases.append(copy.deepcopy(meta["previous_unrestorable"]))

        metadata: dict[str, Any] = {
            "namespace": FAST_JUDGE_NAMESPACE,
            "stage": FAST_JUDGE_STAGE,
            "role": FAST_JUDGE_ROLE,
            "snapshot_revision": snapshot.revision,
            "candidates": list(candidates),
            "target": min(3, len(candidates)),
            "mode": "mock" if use_mock else "llm",
            "use_mock": bool(use_mock),
            "total_budget_seconds": float(policy.total_budget_seconds),
            "case_timeout_seconds": float(policy.case_timeout_seconds),
            "extra_wait_seconds": float(policy.extra_wait_seconds),
            "task_deadline_monotonic": float(effective_deadline),
            "capacity": capacity_snapshot,
            "requested": requested_capacity,
            "effective": effective_capacity,
            "warnings": warnings,
            "store": {
                "namespace": getattr(store, "namespace", None),
                "prompt_version": getattr(store, "prompt_version", None),
                "validity_version": getattr(store, "validity_version", None),
            },
            "task_run_id": f"{_DEFAULT_TASK_RUN_ID_PREFIX}{uuid.uuid4().hex}",
            "interrupted_marked": interrupted_marked,
            "cases": case_metas,
            "attempt_ids": {meta["case_id"]: meta["attempt_id"] for meta in case_metas},
            "judge_usage": judge_usage,
            "recovered_cases": recovered_cases,
            "new_attempt_cases": new_attempt_cases,
            "unrestorable_cases": unrestorable_cases,
            "reused_judgments": int(sum(o.reused for o in final_outcomes)),
            "rerun_judgments": int(sum(o.rerun for o in final_outcomes)),
            "case_count": int(total),
            "completed": True,
        }
        # Defensive JSON-safety of the public metadata (no non-finite values).
        json.dumps(metadata, ensure_ascii=False, allow_nan=False)

        return MultiJudgeOutput(
            total_cases=int(total),
            providers=list(candidates),
            results=multi_results,
            candidates=list(candidates),
            target=min(3, len(candidates)),
            attempt_id=output_attempt_id,
            adopted_order=union_order,
            metadata=metadata,
        )
    finally:
        if group is not None:
            try:
                group.close()
            except Exception:  # noqa: BLE001
                pass
        bridge.close()
