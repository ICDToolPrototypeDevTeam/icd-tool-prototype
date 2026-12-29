# -*- coding: utf-8 -*-
"""In-process shared judge scheduling kernel (F3-04, stdlib only).

``JudgeScheduler`` (F3-03) keeps its strict, private-pool behaviour.  This
module adds an *explicit opt-in* shared runtime for concurrent tasks in the
same Python process:

* :class:`ProcessJudgeScheduler` owns exactly one ``ThreadPoolExecutor`` of
  fixed physical size, one FIFO admission queue and the physical thread
  accounting.  It is process-local only; cross-process admission stays with
  the outer worker lease layer.
* :class:`JudgeTaskGroup` owns one task-level flow-control/quota domain:
  requested vs. effective workers/in-flight, per-model limits, aggregate
  in-flight accounting and capacity-clamp warnings.  One task/attempt normally
  creates one group.  Several ledger scopes may belong to it so that e.g.
  per-case-attempt ledgers still share the task's frozen ``max_inflight`` and
  ``per_model`` limits.
* :class:`JudgeTaskScope` binds exactly one :class:`JudgeLedger` (one ledger
  per scope/attempt).  ``race_case`` has the same call contract as F3-03.
  ``runtime.bind_scope(...)`` is the standalone convenience form: it creates
  a private single-child group for that scope, preserving the F3-03-style
  "one scope owns its task quota and ledger" semantics.

Accounting model (all under the runtime's single ``Condition`` lock):

* A whole candidate group is admitted only when it is the FIFO head and
  ``physical_used + n <= pool.max_workers`` and the owning task group's
  ``group.inflight + n <= group.effective_inflight`` and every per-model
  effective limit fits.  Admission grants physical slots and task-quota slots
  atomically; the futures are submitted before the lock is released.  Since
  the pool has at least ``physical_used`` workers, admitted calls never wait
  in the executor's invisible queue for a thread.
* Slots are returned only by the worker's real ``finally`` or by the caller
  after a future was confirmed cancelled before it ever started.  An
  abandoned blocking call keeps its real thread, physical slot and task/scope
  quotas until it really returns.  Early stop never frees a running call.
* Capacity shortage is a safe clamp with retained requested/effective values
  and JSON-safe, redacted warning records; it never rejects a whole task and
  never starts a candidate group partially.

Nothing here imports FastAPI, Pydantic, provider SDKs, concrete clients or
parsers.  Worker threads do not inherit any runtime thread-local context; a
caller-supplied ``invoke`` closure is responsible for binding its own client.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import logging
import math
import threading
import time
import weakref
from collections import Counter, deque
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from app.v4.orchestration.cancellation import CancelToken, cancel_requested
from app.v4.orchestration.contracts import (
    CallCancelled,
    CallState,
    CaseRaceResult,
    ErrorCategory,
    Failure,
    InvokeFn,
    RaceRequest,
    race_revision,
    redact_text,
)
from app.v4.orchestration.ledger import JudgeLedger
from app.v4.orchestration.race_state import RaceState

_POLL_CLOCK_SECONDS = 0.01
_POLL_DUCK_TOKEN_SECONDS = 0.05
_THREAD_PREFIX = "f3-shared-judge"
_LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Validation / capacity helpers
# ---------------------------------------------------------------------------
def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive integer")
    if value < 1:
        raise ValueError(f"{name} must be >= 1")
    return value


def _normalize_per_model(per_model: Mapping[str, int | None] | None) -> dict[str, int | None]:
    if per_model is None:
        return {}
    if not isinstance(per_model, Mapping):
        raise ValueError("per_model must be a mapping of provider -> positive int or None")
    normalized: dict[str, int | None] = {}
    for provider, limit in per_model.items():
        if not isinstance(provider, str) or not provider.strip():
            raise ValueError("per_model keys must be non-empty provider names")
        if limit is None:
            normalized[provider] = None
            continue
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError(f"per_model[{provider!r}] must be a positive integer or None")
        if limit < 1:
            raise ValueError(f"per_model[{provider!r}] must be >= 1")
        normalized[provider] = limit
    return normalized


def _make_warning(kind: str, requested: int, effective: int, message: str, provider: str | None = None) -> dict[str, Any]:
    return {
        "code": f"capacity.{kind}",
        "kind": kind,
        "severity": "warning",
        "requested": int(requested),
        "effective": int(effective),
        "provider": provider,
        "message": redact_text(message, limit=240),
    }


# ---------------------------------------------------------------------------
# Internal run / call / waiter records
# ---------------------------------------------------------------------------
@dataclass
class _Outcome:
    provider: str
    call_id: str
    kind: str  # "success" | "failure" | "cancelled"
    judgment: Any = None
    failure: Failure | None = None
    started_at: float | None = None
    #: Raw actual completion instant sampled by the worker immediately after
    #: invoke returned/raised, OUTSIDE the scheduler lock.  Truthful audit
    #: telemetry only (ledger ``at``/finished_at, background/recorded_at).
    finished_at: float = 0.0
    #: Publication/linearization instant sampled under ``self._cond`` in the
    #: same critical section immediately before appending this outcome to
    #: ``run.completions``.  Only this ordering instant is fed to RaceState
    #: (votes/rank/grace/deadline eligibility/decided_at) and to the driver's
    #: event sort.  Every production appended outcome has it; helpers/direct
    #: legacy callers may leave None and fall back to raw ``finished_at``.
    published_at: float | None = None


@dataclass
class _CallCtx:
    provider: str
    call_id: str
    token: CancelToken
    future: Future | None = None
    running_started: bool = False
    finished: bool = False
    released: bool = False
    abandoned: bool = False
    abandoned_at: float | None = None
    handled: bool = False


@dataclass(eq=False)
class _Run:
    request: RaceRequest
    state: RaceState
    invoke: InvokeFn
    job_token: Any
    deadline: float
    scope: "JudgeTaskScope"
    calls: dict[str, _CallCtx] = field(default_factory=dict)
    by_call_id: dict[str, _CallCtx] = field(default_factory=dict)
    completions: deque[_Outcome] = field(default_factory=deque)
    finalized: bool = False
    #: Set under the runtime condition lock when an EXTERNAL cancellation
    #: (job token, runtime shutdown, submit rollback) is requested while this
    #: race is still undecided.  Normal terminal finalisation (target reached,
    #: grace/case/task deadline) does not set it, so a genuinely late result
    #: after a normal decision is still recorded as background truth.
    cancel_requested: bool = False
    job_callback: Any = None

    def cancel_all(self, reason: str) -> None:
        for ctx in self.calls.values():
            try:
                ctx.token.cancel(reason)
            except Exception:  # noqa: BLE001 - cancellation must stay best effort
                pass


class _Waiter:
    __slots__ = ("scheduler", "scope")

    def __init__(self, scheduler: "ProcessJudgeScheduler", scope: "JudgeTaskScope") -> None:
        self.scheduler = scheduler
        self.scope = scope

    def wake(self) -> None:
        self.scheduler._wake()


# ---------------------------------------------------------------------------
# Task-level flow-control group
# ---------------------------------------------------------------------------
class JudgeTaskGroup:
    """One task-level quota / flow-control domain shared by ledger scopes.

    Capacity is fixed at creation from the task snapshot: requested
    ``max_inflight`` and optional task-requested ``max_workers`` are clamped
    to the physical pool (``effective_workers`` / ``effective_inflight``).
    ``None`` per-model limits mean unlimited.  A configured per-model limit
    larger than the effective global in-flight is recorded as
    ``min(limit, effective_inflight)`` because no single model can ever hold
    more calls than the task's effective global in-flight.
    """

    def __init__(
        self,
        *,
        runtime: "ProcessJudgeScheduler",
        requested_inflight: int,
        requested_workers: int | None,
        per_model: Mapping[str, int | None],
    ) -> None:
        pool_workers = runtime._max_workers
        workers_requested = pool_workers if requested_workers is None else requested_workers
        effective_workers = min(workers_requested, pool_workers)
        effective_inflight = min(requested_inflight, effective_workers)
        per_model_requested = {provider: per_model[provider] for provider in sorted(per_model)}
        per_model_effective: dict[str, int | None] = {
            provider: (None if limit is None else min(limit, effective_inflight))
            for provider, limit in per_model_requested.items()
        }
        warnings: list[dict[str, Any]] = []
        if workers_requested > effective_workers:
            warnings.append(
                _make_warning(
                    "workers_clamped",
                    workers_requested,
                    effective_workers,
                    f"requested worker threads {workers_requested} exceed the shared physical pool of {pool_workers}; effective worker capacity is {effective_workers}",
                )
            )
        if requested_inflight > effective_inflight:
            warnings.append(
                _make_warning(
                    "inflight_clamped",
                    requested_inflight,
                    effective_inflight,
                    f"requested in-flight calls {requested_inflight} exceed effective worker capacity {effective_workers}; effective in-flight capacity is {effective_inflight}",
                )
            )
        for provider in sorted(per_model_requested):
            requested_limit = per_model_requested[provider]
            effective_limit = per_model_effective[provider]
            if requested_limit is not None and effective_limit is not None and requested_limit > effective_limit:
                warnings.append(
                    _make_warning(
                        "per_model_clamped",
                        requested_limit,
                        effective_limit,
                        f"requested per-model in-flight limit {requested_limit} for provider {provider!r} exceeds effective in-flight capacity {effective_inflight}; effective limit is {effective_limit}",
                        provider=provider,
                    )
                )
        self._runtime = runtime
        self._requested_inflight = requested_inflight
        self._requested_workers = workers_requested
        self._effective_workers = effective_workers
        self._effective_inflight = effective_inflight
        self._per_model_requested = per_model_requested
        self._per_model_effective = per_model_effective
        self._capacity: dict[str, Any] = {
            "pool_workers": pool_workers,
            "requested_workers": workers_requested,
            "effective_workers": effective_workers,
            "requested_inflight": requested_inflight,
            "effective_inflight": effective_inflight,
            "per_model_requested": dict(per_model_requested),
            "per_model_effective": dict(per_model_effective),
            "warnings": warnings,
        }
        self._closed = False
        self._inflight_used = 0
        self._used_by_model: dict[str, int] = {}
        self._scopes: "weakref.WeakSet[JudgeTaskScope]" = weakref.WeakSet()

    # -- static capacity / warnings ------------------------------------
    @property
    def requested_inflight(self) -> int:
        return self._requested_inflight

    @property
    def effective_inflight(self) -> int:
        return self._effective_inflight

    @property
    def requested_workers(self) -> int:
        return self._requested_workers

    @property
    def effective_workers(self) -> int:
        return self._effective_workers

    @property
    def max_inflight(self) -> int:
        """Effective task-level in-flight capacity actually enforced."""
        return self._effective_inflight

    @property
    def max_workers(self) -> int:
        """Effective task worker allowance actually enforced."""
        return self._effective_workers

    @property
    def per_model_requested(self) -> dict[str, int | None]:
        return dict(self._per_model_requested)

    @property
    def per_model_effective(self) -> dict[str, int | None]:
        return dict(self._per_model_effective)

    @property
    def capacity(self) -> dict[str, Any]:
        """Defensive plain-JSON copy of requested/effective capacity + warnings."""
        return copy.deepcopy(self._capacity)

    @property
    def capacity_warnings(self) -> tuple[dict[str, Any], ...]:
        return tuple(copy.deepcopy(self._capacity["warnings"]))

    # -- live state ------------------------------------------------------
    @property
    def closed(self) -> bool:
        runtime = self._runtime
        with runtime._cond:
            return bool(self._closed or runtime._shutdown)

    @property
    def used(self) -> int:
        runtime = self._runtime
        with runtime._cond:
            return int(self._inflight_used)

    def used_for(self, provider: str) -> int:
        runtime = self._runtime
        with runtime._cond:
            return int(self._used_by_model.get(provider, 0))

    def snapshot(self) -> dict[str, Any]:
        runtime = self._runtime
        with runtime._cond:
            used = int(self._inflight_used)
            by_model = {k: v for k, v in sorted(self._used_by_model.items()) if v}
            active_runs = sum(1 for run in runtime._active_runs if run.scope._group is self)
            bound_scopes = len(self._scopes)
            closed = bool(self._closed or runtime._shutdown)
        capacity = copy.deepcopy(self._capacity)
        return {
            "capacity": capacity,
            "capacity_warnings": copy.deepcopy(capacity["warnings"]),
            "closed": closed,
            "used": used,
            "used_by_model": by_model,
            "active_runs": active_runs,
            "bound_scopes": bound_scopes,
        }

    # -- children / lifecycle -------------------------------------------
    def bind_scope(self, *, ledger: JudgeLedger) -> "JudgeTaskScope":
        """Bind a fresh per-attempt/per-case ledger to this task group.

        Every child scope shares this group's effective task quota and the
        process-wide physical pool, while keeping its own ledger and
        diagnostics.  A ledger instance can be bound only once per runtime.
        """
        runtime = self._runtime
        if not isinstance(ledger, JudgeLedger):
            raise TypeError("ledger must be a JudgeLedger instance")
        with runtime._cond:
            if runtime._shutdown:
                raise RuntimeError("ProcessJudgeScheduler is shut down; cannot bind new scopes")
            if self._closed:
                raise RuntimeError("JudgeTaskGroup is closed; cannot bind new scopes")
            runtime._assert_ledger_unbound_locked(ledger)
            scope = JudgeTaskScope(runtime=runtime, group=self, ledger=ledger)
            runtime._register_scope_locked(self, scope)
        return scope

    def close(self) -> None:
        """Stop new admissions for every child scope; never cancel active runs.

        Queued (not yet admitted) requests of this task group are woken and
        rejected with ``RuntimeError``; their ledger calls are marked
        ``cancelled``.  Already admitted runs are untouched and keep holding
        real capacity until they finish/return.  Idempotent.
        """
        runtime = self._runtime
        with runtime._cond:
            if self._closed:
                return
            self._closed = True
            runtime._cond.notify_all()
            limit = time.monotonic() + 5.0
            while any(w.scope._group is self for w in runtime._queue) and time.monotonic() < limit:
                runtime._cond.wait(timeout=0.01)


# ---------------------------------------------------------------------------
# Per-ledger scope handle
# ---------------------------------------------------------------------------
class JudgeTaskScope:
    """One ledger bound to a :class:`JudgeTaskGroup` inside a runtime.

    ``race_case`` / ``close`` / ``ledger`` / ``ledger_diagnostics`` /
    ``record_for`` are scope-local.  Requested/effective capacity properties
    (``max_inflight``, ``max_workers`` are the *effective* values; explicit
    ``requested_*``/``effective_*`` are also provided) and warnings describe
    the owning task group because those limits are shared by all its scopes.
    ``used``/``used_for`` report this scope's own in-flight calls; task-wide
    aggregate usage is on ``scope.group`` (a ``JudgeTaskGroup``).
    """

    def __init__(self, *, runtime: "ProcessJudgeScheduler", group: JudgeTaskGroup, ledger: JudgeLedger) -> None:
        self._runtime = runtime
        self._group = group
        self._ledger = ledger
        self._closed = False
        self._inflight_used = 0
        self._used_by_model: dict[str, int] = {}
        self._ledger_diagnostics: list[dict[str, str]] = []
        self._diag_lock = threading.Lock()

    # -- identity / capacity introspection ------------------------------
    @property
    def group(self) -> JudgeTaskGroup:
        return self._group

    @property
    def ledger(self) -> JudgeLedger:
        return self._ledger

    @property
    def requested_inflight(self) -> int:
        return self._group.requested_inflight

    @property
    def effective_inflight(self) -> int:
        return self._group.effective_inflight

    @property
    def requested_workers(self) -> int:
        return self._group.requested_workers

    @property
    def effective_workers(self) -> int:
        return self._group.effective_workers

    @property
    def max_inflight(self) -> int:
        """Effective (not requested) task-group in-flight capacity enforced."""
        return self._group.effective_inflight

    @property
    def max_workers(self) -> int:
        """Effective (not requested) task-group worker allowance enforced."""
        return self._group.effective_workers

    @property
    def per_model_requested(self) -> dict[str, int | None]:
        return self._group.per_model_requested

    @property
    def per_model_effective(self) -> dict[str, int | None]:
        return self._group.per_model_effective

    @property
    def capacity(self) -> dict[str, Any]:
        return self._group.capacity

    @property
    def capacity_warnings(self) -> tuple[dict[str, Any], ...]:
        return self._group.capacity_warnings

    # -- live state ------------------------------------------------------
    @property
    def closed(self) -> bool:
        runtime = self._runtime
        with runtime._cond:
            return bool(self._closed or self._group._closed or runtime._shutdown)

    @property
    def used(self) -> int:
        """This scope's own in-flight calls (task aggregate: ``group.used``)."""
        runtime = self._runtime
        with runtime._cond:
            return int(self._inflight_used)

    def used_for(self, provider: str) -> int:
        runtime = self._runtime
        with runtime._cond:
            return int(self._used_by_model.get(provider, 0))

    @property
    def ledger_diagnostics(self) -> tuple[dict[str, str], ...]:
        """Sanitised diagnostics for unexpected ledger errors on this scope."""
        with self._diag_lock:
            return tuple(dict(item) for item in self._ledger_diagnostics)

    def _note_ledger_error(self, operation: str, reference: str, exc: BaseException) -> None:
        try:
            raw = f"{type(exc).__name__}: {exc}"
        except Exception:  # noqa: BLE001 - diagnostics formatting must never raise
            raw = type(exc).__name__
        message = redact_text(raw, limit=240)
        safe_ref = redact_text(str(reference), limit=120)
        entry = {
            "operation": str(operation),
            "call_id": safe_ref,
            "error_type": type(exc).__name__,
            "message": message,
        }
        with self._diag_lock:
            if len(self._ledger_diagnostics) < 100:
                self._ledger_diagnostics.append(entry)
        try:
            _LOGGER.warning("judge scheduler ledger %s failed for %s: %s", operation, safe_ref, message)
        except Exception:  # noqa: BLE001 - logging must never break scheduling
            pass

    def record_for(self, call_id: str) -> Mapping[str, Any]:
        """Defensive copy of one call record from this scope's own ledger."""
        return self._ledger.record_for(call_id)

    def snapshot(self) -> dict[str, Any]:
        """Defensive JSON-safe view; no ledger payloads or secrets are included."""
        runtime = self._runtime
        group = self._group
        with runtime._cond:
            used = int(self._inflight_used)
            by_model = {k: v for k, v in sorted(self._used_by_model.items()) if v}
            active_runs = sum(1 for run in runtime._active_runs if run.scope is self)
            closed = bool(self._closed or group._closed or runtime._shutdown)
            group_used = int(group._inflight_used)
        capacity = copy.deepcopy(group._capacity)
        return {
            "capacity": capacity,
            "capacity_warnings": copy.deepcopy(capacity["warnings"]),
            "closed": closed,
            "used": used,
            "used_by_model": by_model,
            "active_runs": active_runs,
            "group_used": group_used,
        }

    # -- lifecycle -------------------------------------------------------
    def close(self) -> None:
        """Stop new admissions on this ledger scope only.

        Active runs on this scope (and siblings in the same task group) are not
        cancelled and keep their real occupancy until they finish.  Requests of
        this scope still waiting in the admission queue are woken and rejected
        with ``RuntimeError`` (their ledger calls are marked ``cancelled``).
        Idempotent.
        """
        runtime = self._runtime
        with runtime._cond:
            if self._closed:
                return
            self._closed = True
            runtime._cond.notify_all()
            limit = time.monotonic() + 5.0
            while any(w.scope is self for w in runtime._queue) and time.monotonic() < limit:
                runtime._cond.wait(timeout=0.01)

    def _cancel_queued_calls(self, call_ids: Mapping[str, str], at: float) -> None:
        for call_id in call_ids.values():
            try:
                self._ledger.transition(call_id, CallState.CANCELLED, at=at)
            except Exception as exc:  # noqa: BLE001 - reported, never silent
                self._note_ledger_error("queued_cancel", call_id, exc)

    # -- public racing API ----------------------------------------------
    def race_case(
        self,
        request: RaceRequest,
        invoke: InvokeFn,
        *,
        job_token: CancelToken | None = None,
        task_deadline: float | None = None,
        revision: str | None = None,
    ) -> CaseRaceResult:
        """Race the candidates of ``request`` inside this ledger scope."""
        runtime = self._runtime
        group = self._group
        ledger = self._ledger
        if not isinstance(request, RaceRequest):
            raise TypeError("request must be a RaceRequest")
        if not callable(invoke):
            raise TypeError("invoke must be callable")
        if task_deadline is not None:
            if isinstance(task_deadline, bool) or not isinstance(task_deadline, (int, float)) or not math.isfinite(float(task_deadline)):
                raise ValueError("task_deadline must be a finite absolute monotonic time or None")
            task_deadline = float(task_deadline)
        if revision is not None and (not isinstance(revision, str) or not revision.strip()):
            raise ValueError("revision must be a non-empty string or None")
        rev = revision if revision is not None else race_revision(request)
        candidates = request.candidates
        if len(candidates) > group._effective_inflight:
            raise ValueError(
                f"request {request.case_id!r} needs {len(candidates)} concurrent calls but effective max_inflight is {group._effective_inflight}"
            )

        now = runtime._now()
        if cancel_requested(job_token):
            state = RaceState(request, now, hard_deadline=task_deadline, revision=rev)
            result = state.cancel(now)
            assert result is not None
            return result
        if task_deadline is not None and now >= task_deadline:
            state = RaceState(request, now, hard_deadline=task_deadline, revision=rev)
            result = state.expire(now)
            if result is None:  # pragma: no cover - defensive
                result = state.cancel(now)
            assert result is not None
            return result

        with runtime._cond:
            runtime._raise_if_not_admitting_locked(self)

        arrival = now
        call_ids: dict[str, str] = {}
        for provider in candidates:
            call_ids[provider] = ledger.register_call(request.case_id, provider, rev, queued_at=arrival)

        waiter = _Waiter(runtime, self)
        waiter_callback = waiter.wake
        waiter_callback_registered = False
        if job_token is not None and callable(getattr(job_token, "add_done_callback", None)):
            try:
                job_token.add_done_callback(waiter_callback)
                waiter_callback_registered = True
            except Exception:  # noqa: BLE001
                waiter_callback_registered = False

        admitted = False
        cancelled_during_wait = False
        cancel_time = now
        run: _Run | None = None
        state: RaceState | None = None
        with runtime._cond:
            if runtime._shutdown or group._closed or self._closed:
                message = runtime._not_admitting_message_locked(self)
                self._cancel_queued_calls(call_ids, runtime._now())
                if waiter_callback_registered:
                    runtime._detach_callback(job_token, waiter_callback)
                raise RuntimeError(message)
            runtime._queue.append(waiter)
            try:
                while True:
                    if runtime._shutdown or group._closed or self._closed:
                        message = runtime._not_admitting_message_locked(self, while_waiting=True)
                        runtime._remove_waiter_locked(waiter)
                        self._cancel_queued_calls(call_ids, runtime._now())
                        if waiter_callback_registered:
                            runtime._detach_callback(job_token, waiter_callback)
                        runtime._cond.notify_all()
                        raise RuntimeError(message)
                    if cancel_requested(job_token):
                        runtime._remove_waiter_locked(waiter)
                        cancel_time = runtime._now()
                        cancelled_during_wait = True
                        self._cancel_queued_calls(call_ids, cancel_time)
                        runtime._cond.notify_all()
                        break
                    if runtime._queue and runtime._queue[0] is waiter:
                        if runtime._try_admit_locked(self, candidates):
                            runtime._queue.popleft()
                            admitted = True
                            break
                    runtime._cond.wait(timeout=_POLL_DUCK_TOKEN_SECONDS)
            finally:
                if not admitted and not cancelled_during_wait:
                    runtime._remove_waiter_locked(waiter)
                    runtime._cond.notify_all()

            # Admission decision made: the admission watcher is no longer needed.
            if waiter_callback_registered:
                runtime._detach_callback(job_token, waiter_callback)
                waiter_callback_registered = False

            if admitted:
                started_at = runtime._now()
                state = RaceState(request, started_at, hard_deadline=task_deadline, revision=rev)
                run = _Run(
                    request=request,
                    state=state,
                    invoke=invoke,
                    job_token=job_token,
                    deadline=state.effective_hard_deadline,
                    scope=self,
                )
                for provider in candidates:
                    ctx = _CallCtx(provider=provider, call_id=call_ids[provider], token=CancelToken())
                    run.calls[provider] = ctx
                    run.by_call_id[ctx.call_id] = ctx
                runtime._active_runs.add(run)
                try:
                    for provider in candidates:
                        ctx = run.calls[provider]
                        ctx.future = runtime._executor.submit(runtime._execute, run, provider)
                except BaseException:
                    runtime._rollback_failed_submit_locked(run)
                    raise
                if job_token is not None and callable(getattr(job_token, "add_done_callback", None)):
                    def _on_job_cancel(_run: _Run = run) -> None:
                        # Record the external cancellation request under the
                        # same condition lock used for completion publication,
                        # BEFORE cancelling child tokens / waking the driver.
                        with runtime._cond:
                            if not _run.finalized:
                                _run.cancel_requested = True
                            runtime._cond.notify_all()
                        _run.cancel_all("job_cancelled")
                        runtime._wake()

                    run.job_callback = _on_job_cancel
                    try:
                        job_token.add_done_callback(_on_job_cancel)
                    except Exception:  # noqa: BLE001
                        run.job_callback = None
                runtime._cond.notify_all()
            elif cancelled_during_wait:
                pass

        if cancelled_during_wait:
            state = RaceState(request, max(cancel_time, runtime._now()), hard_deadline=task_deadline, revision=rev)
            result = state.cancel(cancel_time)
            assert result is not None
            return result
        assert admitted and run is not None and state is not None
        return runtime._drive(run, state, job_token)


# ---------------------------------------------------------------------------
# Shared process-local runtime
# ---------------------------------------------------------------------------
class ProcessJudgeScheduler:
    """One shared physical worker pool + FIFO admission for this process.

    ``max_workers`` is a positive integer and fixes the physical pool size at
    construction.  Independent instances are allowed (tests, injected
    runtimes); :func:`get_process_judge_scheduler` provides the lazy
    process-level singleton without silently recreating it for other sizes.
    """

    def __init__(self, *, max_workers: int, clock: Callable[[], float] = time.monotonic) -> None:
        max_workers = _positive_int(max_workers, "max_workers")
        if not callable(clock):
            raise TypeError("clock must be a zero-argument callable returning monotonic seconds")
        self._max_workers = max_workers
        self._clock = clock
        self._is_default_clock = clock is time.monotonic
        self._cond = threading.Condition(threading.RLock())
        self._shutdown = False
        self._drained = False
        self._queue: deque[_Waiter] = deque()
        self._active_runs: set[_Run] = set()
        self._phys_used = 0
        self._groups: "weakref.WeakSet[JudgeTaskGroup]" = weakref.WeakSet()
        self._scopes: "weakref.WeakSet[JudgeTaskScope]" = weakref.WeakSet()
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=_THREAD_PREFIX)

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def max_workers(self) -> int:
        """Fixed physical pool size (threads)."""
        return self._max_workers

    @property
    def used(self) -> int:
        """Physical thread slots reserved/occupied (including abandoned calls)."""
        with self._cond:
            return int(self._phys_used)

    @property
    def is_shutdown(self) -> bool:
        with self._cond:
            return bool(self._shutdown)

    @property
    def is_drained(self) -> bool:
        """True only after ``shutdown(wait=True)`` really drained the pool.

        ``shutdown(wait=False)`` returning does NOT make this true: blocked
        workers may still occupy real threads/slots until they return.
        """
        with self._cond:
            return bool(self._drained)

    def snapshot(self) -> dict[str, Any]:
        """Small JSON-safe health view (counts only; never payloads/secrets)."""
        with self._cond:
            return {
                "max_workers": self._max_workers,
                "used": int(self._phys_used),
                "queued_admissions": len(self._queue),
                "active_runs": len(self._active_runs),
                "bound_groups": len(self._groups),
                "bound_scopes": len(self._scopes),
                "shutdown": bool(self._shutdown),
            }

    def _log_capacity_warnings(self, group: JudgeTaskGroup) -> None:
        for warning in group._capacity["warnings"]:
            try:
                _LOGGER.warning("judge scheduler capacity clamped: %s", warning["message"])
            except Exception:  # noqa: BLE001 - logging must never break binding
                pass

    # ------------------------------------------------------------------
    # Binding groups and ledger scopes
    # ------------------------------------------------------------------
    def bind_task(
        self,
        *,
        max_inflight: int,
        per_model: Mapping[str, int | None] | None = None,
        max_workers: int | None = None,
    ) -> JudgeTaskGroup:
        """Create one task-level quota group; bind ledger scopes to it.

        ``max_inflight`` is the task-requested global in-flight limit;
        ``max_workers`` optionally caps the task-requested worker allowance
        (default: the physical pool size).  Values are clamped safely to the
        pool and every tightening is retained as requested/effective plus a
        JSON-safe warning record.
        """
        requested_inflight = _positive_int(max_inflight, "max_inflight")
        requested_workers = None if max_workers is None else _positive_int(max_workers, "max_workers")
        normalized = _normalize_per_model(per_model)
        with self._cond:
            if self._shutdown:
                raise RuntimeError("ProcessJudgeScheduler is shut down; cannot bind new task groups")
            group = JudgeTaskGroup(
                runtime=self,
                requested_inflight=requested_inflight,
                requested_workers=requested_workers,
                per_model=normalized,
            )
            self._groups.add(group)
        self._log_capacity_warnings(group)
        return group

    def bind_scope(
        self,
        *,
        max_inflight: int,
        ledger: JudgeLedger,
        per_model: Mapping[str, int | None] | None = None,
        max_workers: int | None = None,
    ) -> JudgeTaskScope:
        """Standalone scope: one private task group + one required ledger.

        Equivalent to ``group = bind_task(...); group.bind_scope(ledger=...)``
        with a group used by this scope only.  For several per-case-attempt
        ledgers sharing one task quota, create the group with
        :meth:`bind_task` and call ``group.bind_scope(ledger=...)`` per attempt.
        """
        requested_inflight = _positive_int(max_inflight, "max_inflight")
        requested_workers = None if max_workers is None else _positive_int(max_workers, "max_workers")
        if not isinstance(ledger, JudgeLedger):
            raise TypeError("ledger must be a JudgeLedger instance")
        normalized = _normalize_per_model(per_model)
        with self._cond:
            if self._shutdown:
                raise RuntimeError("ProcessJudgeScheduler is shut down; cannot bind new scopes")
            self._assert_ledger_unbound_locked(ledger)
            group = JudgeTaskGroup(
                runtime=self,
                requested_inflight=requested_inflight,
                requested_workers=requested_workers,
                per_model=normalized,
            )
            self._groups.add(group)
            scope = JudgeTaskScope(runtime=self, group=group, ledger=ledger)
            self._register_scope_locked(group, scope)
        self._log_capacity_warnings(group)
        return scope

    def _assert_ledger_unbound_locked(self, ledger: JudgeLedger) -> None:
        for existing in list(self._scopes):
            if existing._ledger is ledger:
                raise ValueError(
                    "ledger is already bound to another scope of this ProcessJudgeScheduler; "
                    "each scope/attempt requires its own ledger"
                )

    def _register_scope_locked(self, group: JudgeTaskGroup, scope: JudgeTaskScope) -> None:
        self._scopes.add(scope)
        group._scopes.add(scope)

    def _not_admitting_message_locked(self, scope: JudgeTaskScope, *, while_waiting: bool = False) -> str:
        if self._shutdown:
            return (
                "ProcessJudgeScheduler was shut down while waiting for admission"
                if while_waiting
                else "ProcessJudgeScheduler is shut down; new admissions are rejected"
            )
        if scope._group._closed:
            return (
                "JudgeTaskGroup was closed while waiting for admission"
                if while_waiting
                else "JudgeTaskGroup is closed; new admissions are rejected"
            )
        return (
            "JudgeTaskScope was closed while waiting for admission"
            if while_waiting
            else "JudgeTaskScope is closed; new admissions are rejected"
        )

    def _raise_if_not_admitting_locked(self, scope: JudgeTaskScope) -> None:
        if self._shutdown or scope._group._closed or scope._closed:
            raise RuntimeError(self._not_admitting_message_locked(scope))

    # ------------------------------------------------------------------
    # Clock / condition helpers (no user code under the lock)
    # ------------------------------------------------------------------
    def _now(self) -> float:
        return float(self._clock())

    def _wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def _wait_timeout(self, remaining: float, job_token: Any) -> float | None:
        if remaining <= 0:
            return 0.0
        timeout = remaining
        if not self._is_default_clock:
            timeout = min(timeout, _POLL_CLOCK_SECONDS)
        if job_token is not None:
            if not isinstance(job_token, CancelToken) or getattr(job_token, "externally_backed", False):
                timeout = min(timeout, _POLL_DUCK_TOKEN_SECONDS)
        return max(timeout, 0.0005)

    # ------------------------------------------------------------------
    # Exception/return classification
    # ------------------------------------------------------------------
    @staticmethod
    def _make_failure(
        provider: str,
        call_id: str,
        category: ErrorCategory,
        error_type: str,
        message: Any,
        started_at: float | None,
        finished_at: float,
    ) -> _Outcome:
        try:
            text = message if isinstance(message, str) else str(message)
        except Exception:  # noqa: BLE001
            text = error_type
        failure = Failure(category, error_type or category.name, redact_text(text or error_type, limit=240))
        return _Outcome(provider, call_id, "failure", failure=failure, started_at=started_at, finished_at=finished_at)

    def _classify_exception(
        self,
        provider: str,
        call_id: str,
        exc: BaseException,
        started_at: float | None,
        finished_at: float | None = None,
    ) -> _Outcome:
        finished = self._now() if finished_at is None else finished_at
        if isinstance(exc, (CallCancelled, asyncio.CancelledError, concurrent.futures.CancelledError)):
            return _Outcome(provider, call_id, "cancelled", started_at=started_at, finished_at=finished)
        category: ErrorCategory | None = None
        raw_category = getattr(exc, "category", None)
        if raw_category is not None:
            try:
                category = raw_category if isinstance(raw_category, ErrorCategory) else ErrorCategory(raw_category)
            except (ValueError, TypeError):
                category = None
        if category is ErrorCategory.CANCELLED:
            return _Outcome(provider, call_id, "cancelled", started_at=started_at, finished_at=finished)
        if category is not None:
            error_type = getattr(exc, "error_type", None) or type(exc).__name__
            try:
                text = str(exc)
            except Exception:  # noqa: BLE001
                text = type(exc).__name__
            return self._make_failure(provider, call_id, category, str(error_type), text or type(exc).__name__, started_at, finished)
        if isinstance(exc, TimeoutError):
            try:
                text = str(exc)
            except Exception:  # noqa: BLE001
                text = "timeout"
            return self._make_failure(provider, call_id, ErrorCategory.TIMEOUT, type(exc).__name__, text or "timed out", started_at, finished)
        try:
            text = str(exc)
        except Exception:  # noqa: BLE001
            text = type(exc).__name__
        return self._make_failure(provider, call_id, ErrorCategory.UNKNOWN, type(exc).__name__, text or type(exc).__name__, started_at, finished)

    def _classify_value(self, provider: str, call_id: str, value: Any, started_at: float | None, finished_at: float) -> _Outcome:
        if isinstance(value, Mapping):
            return _Outcome(provider, call_id, "success", judgment=value, started_at=started_at, finished_at=finished_at)
        return self._make_failure(
            provider,
            call_id,
            ErrorCategory.INVALID_OUTPUT,
            "InvalidOutputError",
            f"invoke returned non-mapping output of type {type(value).__name__}",
            started_at,
            finished_at,
        )

    # ------------------------------------------------------------------
    # Quota accounting (all callers hold self._cond)
    # ------------------------------------------------------------------
    def _try_admit_locked(self, scope: JudgeTaskScope, candidates: tuple[str, ...]) -> bool:
        group = scope._group
        if self._shutdown or group._closed or scope._closed:
            return False
        total = len(candidates)
        if self._phys_used + total > self._max_workers:
            return False
        if group._inflight_used + total > group._effective_inflight:
            return False
        counts: Counter[str] = Counter(candidates)
        for provider, needed in counts.items():
            limit = group._per_model_effective.get(provider)
            if limit is not None and group._used_by_model.get(provider, 0) + needed > limit:
                return False
        # Whole group granted atomically: physical threads + task group quota
        # + this scope's local view.  Nothing is granted on any failure above.
        self._phys_used += total
        group._inflight_used += total
        scope._inflight_used += total
        for provider, needed in counts.items():
            group._used_by_model[provider] = group._used_by_model.get(provider, 0) + needed
            scope._used_by_model[provider] = scope._used_by_model.get(provider, 0) + needed
        return True

    @staticmethod
    def _decrement_usage_locked(owner: Any, provider: str) -> None:
        if owner._inflight_used > 0:
            owner._inflight_used -= 1
        held = owner._used_by_model.get(provider, 0)
        if held <= 1:
            owner._used_by_model.pop(provider, None)
        else:
            owner._used_by_model[provider] = held - 1

    def _release_call_locked(self, run: _Run, ctx: _CallCtx) -> bool:
        """Release physical + task + scope slots exactly once (lock held)."""
        if ctx.released:
            return False
        scope = run.scope
        group = scope._group
        if self._phys_used > 0:
            self._phys_used -= 1
        self._decrement_usage_locked(group, ctx.provider)
        self._decrement_usage_locked(scope, ctx.provider)
        ctx.released = True
        return True

    # ------------------------------------------------------------------
    # Worker thread body
    # ------------------------------------------------------------------
    def _execute(self, run: _Run, provider: str) -> None:
        ctx = run.calls[provider]
        token = ctx.token
        scope = run.scope
        ledger = scope._ledger
        invoke_started_at: float | None = None
        finished_at: float | None = None
        outcome: _Outcome | None = None
        pending_exc: BaseException | None = None
        pending_value: Any = None
        have_value = False
        internal_exc: BaseException | None = None
        try:
            worker_started = self._now()
            ledger.transition(ctx.call_id, CallState.RUNNING, at=worker_started)
            with self._cond:
                ctx.running_started = True
                self._cond.notify_all()
            if token.cancelled:
                outcome = _Outcome(provider, ctx.call_id, "cancelled", started_at=None, finished_at=self._now())
            else:
                invoke_started_at = self._now()
                try:
                    value = run.invoke(provider, token, run.deadline)
                except BaseException as exc:  # noqa: BLE001 - classified at publication, never re-raised into caller
                    pending_exc = exc
                else:
                    pending_value = value
                    have_value = True
                # Sample the real finish instant in the worker thread right
                # after invoke returned/raised, before taking the scheduler lock.
                # This raw value is truthful audit telemetry only; race
                # ordering uses the separate publication instant sampled below
                # inside the publication critical section.
                finished_at = self._now()
        except BaseException as exc:  # noqa: BLE001 - internal/ledger failure still releases the slot
            if outcome is None:
                internal_exc = exc
            if finished_at is None:
                try:
                    finished_at = self._now()
                except BaseException:
                    finished_at = 0.0
        finally:
            with self._cond:
                # Classification AND publication happen in ONE critical section
                # under the same lock that records external cancellation
                # (job callback / driver cancel / shutdown / rollback).
                # finished_at remains the raw outside-lock worker completion
                # instant (audit telemetry).  Immediately before appending we
                # sample a separate published_at ordering instant here; only
                # that instant is fed to RaceState and the driver event sort.
                #
                #  * A return value or non-cancellation exception of a call that
                #    is still undecided when external cancellation has already
                #    been requested is NOT a vote and NOT a model failure: it is
                #    classified as cancelled (abandoned/no-vote).  This also
                #    covers raw/duck job tokens whose child token has not been
                #    updated by the driver yet.
                #  * A completion published here BEFORE the cancellation request
                #    is recorded stays a normal success/failure and is drained/
                #    applied first by the driver (published-before-cancel).
                #  * After a normal terminal decision (target/grace/deadline)
                #    run.finalized is already True and run.cancel_requested stays
                #    False, so a genuinely late worker result remains truthful
                #    background telemetry (e.g. late success after target).
                cancelled_unfinalized = False
                if outcome is None and internal_exc is None:
                    if run.cancel_requested:
                        cancelled_unfinalized = True
                    elif not run.finalized and (
                        ctx.token.cancelled or self._shutdown or cancel_requested(run.job_token)
                    ):
                        cancelled_unfinalized = True
                        run.cancel_requested = True
                try:
                    if outcome is None:
                        stamp = finished_at if finished_at is not None else self._now()
                        if internal_exc is not None:
                            outcome = self._classify_exception(provider, ctx.call_id, internal_exc, invoke_started_at, stamp)
                        elif cancelled_unfinalized:
                            outcome = _Outcome(
                                provider, ctx.call_id, "cancelled", started_at=invoke_started_at, finished_at=stamp
                            )
                        elif pending_exc is not None and not have_value:
                            outcome = self._classify_exception(provider, ctx.call_id, pending_exc, invoke_started_at, stamp)
                        elif have_value:
                            outcome = self._classify_value(provider, ctx.call_id, pending_value, invoke_started_at, stamp)
                        else:  # pragma: no cover - defensive
                            outcome = self._make_failure(
                                provider, ctx.call_id, ErrorCategory.UNKNOWN, "Aborted", "worker aborted before producing an outcome", invoke_started_at, stamp
                            )
                except BaseException as classify_exc:  # classification must never lose the slot
                    outcome = self._make_failure(
                        provider,
                        ctx.call_id,
                        ErrorCategory.UNKNOWN,
                        type(classify_exc).__name__ or "Aborted",
                        str(classify_exc) or "worker outcome classification failed",
                        invoke_started_at,
                        finished_at if finished_at is not None else self._now(),
                    )
                # Publication/linearization instant: sampled in this same
                # critical section immediately before append.  Under a
                # monotonic clock publication order is non-decreasing in
                # published_at, so out-of-order raw finish samples can never
                # make a published completion look stale to RaceState while
                # the race is still undecided.  Raw finished_at is unchanged.
                try:
                    outcome.published_at = self._now()
                except BaseException:
                    outcome.published_at = outcome.finished_at
                ctx.finished = True
                run.completions.append(outcome)
                if not ctx.released:
                    self._release_call_locked(run, ctx)
                finalized = run.finalized
                self._cond.notify_all()
            if finalized:
                # Race already returned: late result is background telemetry only.
                self._record_background(run, outcome)

    # ------------------------------------------------------------------
    # Ledger telemetry helpers (never mutate race state / authority)
    # ------------------------------------------------------------------
    def _record_background(self, run: _Run, outcome: _Outcome) -> None:
        scope = run.scope
        ledger = scope._ledger
        ctx = run.by_call_id.get(outcome.call_id)
        if ctx is not None:
            ctx.handled = True
        if outcome.kind == "success":
            target = CallState.SUCCEEDED
            error = None
        elif outcome.kind == "cancelled":
            target = CallState.CANCELLED
            error = None
        else:
            error = outcome.failure
            target = CallState.TIMED_OUT if error is not None and error.category is ErrorCategory.TIMEOUT else CallState.FAILED
        try:
            extra: dict[str, Any] = {}
            if ctx is not None and ctx.abandoned:
                # Worker may have sampled its real finish time before the caller
                # recorded abandonment (clock inversion); recording time is now
                # and never earlier than abandonment.
                recorded_at = self._now()
                if ctx.abandoned_at is not None:
                    recorded_at = max(recorded_at, ctx.abandoned_at)
                extra["recorded_at"] = recorded_at
            ledger.transition(
                outcome.call_id,
                target,
                at=outcome.finished_at,
                error=error,
                adopted=False,
                background_outcome=target.value,
                **extra,
            )
        except Exception as exc:  # noqa: BLE001 - telemetry must never crash a worker/caller, but is never silent
            scope._note_ledger_error("background_outcome", outcome.call_id, exc)

    # ------------------------------------------------------------------
    # Caller-side event application
    # ------------------------------------------------------------------
    def _drain(self, run: _Run) -> list[_Outcome]:
        with self._cond:
            events = list(run.completions)
            run.completions.clear()
            return events

    @staticmethod
    def _ordering_instant(ev: _Outcome) -> float:
        """Publication/linearization instant for RaceState ordering.

        Production outcomes always carry ``published_at`` sampled under the
        publication lock.  Raw ``finished_at`` is audit telemetry only; direct
        legacy/test helpers that omit ``published_at`` fall back to it.
        """
        published = ev.published_at
        return ev.finished_at if published is None else published

    def _apply_event(self, run: _Run, state: RaceState, ev: _Outcome) -> CaseRaceResult | None:
        scope = run.scope
        ledger = scope._ledger
        ctx = run.by_call_id[ev.call_id]
        ctx.handled = True
        outcome_before = state.result
        ordering_at = self._ordering_instant(ev)
        if ev.started_at is not None:
            state.mark_started(ev.provider, ev.started_at)
        if outcome_before is not None:
            # Late event observed after termination: telemetry only.
            ctx.handled = False
            self._record_background(run, ev)
            return None
        if ev.kind == "success":
            try:
                # RaceState votes/order/grace/deadlines use the publication
                # instant; ledger keeps the raw actual completion instant.
                result = state.record_success(ev.provider, ordering_at, ev.judgment)
            except Exception as exc:  # noqa: BLE001 - unhashable/unfreezable payload is invalid output
                invalid = self._make_failure(
                    ev.provider, ev.call_id, ErrorCategory.INVALID_OUTPUT, "InvalidOutputError", str(exc) or "invalid judgment payload", ev.started_at, ev.finished_at
                )
                # Carry the ORIGINAL publication instant; never invent a new one.
                invalid.published_at = ev.published_at
                ctx.handled = False
                return self._apply_event(run, state, invalid)
            ledger.transition(ev.call_id, CallState.SUCCEEDED, at=ev.finished_at)
            return result
        if ev.kind == "failure":
            failure = ev.failure or Failure(ErrorCategory.UNKNOWN, "UNKNOWN", "unknown failure")
            target = CallState.TIMED_OUT if failure.category is ErrorCategory.TIMEOUT else CallState.FAILED
            ledger.transition(ev.call_id, target, at=ev.finished_at, error=failure)
            return state.record_failure(ev.provider, failure, ordering_at)
        # Cancelled outcome from a call token: the whole undecided race is cancelled.
        ledger.transition(ev.call_id, CallState.CANCELLED, at=ev.finished_at)
        result = state.cancel(ordering_at)
        if result is None:
            result = state.result
        return result

    # ------------------------------------------------------------------
    # Terminal finalisation
    # ------------------------------------------------------------------
    def _finalize_run(self, run: _Run, result: CaseRaceResult) -> None:
        reason = result.decision.decision.value
        now = self._now()
        scope = run.scope
        ledger = scope._ledger
        with self._cond:
            run.finalized = True
            for ctx in run.calls.values():
                try:
                    ctx.token.cancel(reason)
                except Exception:  # noqa: BLE001
                    pass
            pending_events = list(run.completions)
            run.completions.clear()
            for provider in run.request.candidates:
                ctx = run.calls[provider]
                if ctx.handled or ctx.finished:
                    continue
                future = ctx.future
                cancelled_pending = False
                if future is not None:
                    try:
                        cancelled_pending = bool(future.cancel())
                    except Exception:  # noqa: BLE001
                        cancelled_pending = False
                if cancelled_pending:
                    # Confirmed never started: safe to release its reserved slots now.
                    self._release_call_locked(run, ctx)
                    ctx.handled = True
                    try:
                        ledger.transition(ctx.call_id, CallState.CANCELLED, at=now)
                    except Exception as exc:  # noqa: BLE001 - reported, never silent
                        scope._note_ledger_error("mark_cancelled", ctx.call_id, exc)
                    continue
                # The worker really started / is in flight: wait for its entry
                # handshake, then mark abandoned.  Slots stay held until its finally.
                while not ctx.running_started and not ctx.finished:
                    self._cond.wait(timeout=_POLL_CLOCK_SECONDS)
                if ctx.finished or ctx.handled:
                    continue
                ctx.abandoned = True
                ctx.abandoned_at = now
                try:
                    ledger.transition(ctx.call_id, CallState.ABANDONED, at=now, abandoned_reason=reason)
                except Exception as exc:  # noqa: BLE001 - reported, never silent
                    scope._note_ledger_error("abandon", ctx.call_id, exc)
            # Outcomes already delivered before the decision become background facts.
            for ev in pending_events:
                if not run.by_call_id[ev.call_id].handled:
                    self._record_background(run, ev)
            try:
                ledger.attribute_adoption(result.decision.case_id, result.decision.adopted_order)
            except Exception as exc:  # noqa: BLE001 - reported, never silent
                scope._note_ledger_error("attribute_adoption", result.decision.case_id, exc)
            self._cond.notify_all()

    # ------------------------------------------------------------------
    # Rollback / helpers
    # ------------------------------------------------------------------
    def _rollback_failed_submit_locked(self, run: _Run) -> None:
        """Roll back a partially submitted group (runtime condition lock held)."""
        scope = run.scope
        ledger = scope._ledger
        failure_time = self._now()
        # External cancellation (submit failure rollback) while the race is
        # still undecided: any already-started worker that later returns a value
        # or raises must be recorded as cancelled/no-vote, never as a vote.
        if not run.finalized:
            run.cancel_requested = True
        for ctx in run.calls.values():
            try:
                ctx.token.cancel("submit_failed")
            except Exception:  # noqa: BLE001
                pass
        for provider in run.request.candidates:
            ctx = run.calls[provider]
            if ctx.handled or ctx.finished:
                continue
            future = ctx.future
            cancelled_pending = False
            if future is None:
                cancelled_pending = True  # never submitted
            else:
                try:
                    cancelled_pending = bool(future.cancel())
                except Exception as exc:  # noqa: BLE001 - reported via diagnostic
                    scope._note_ledger_error("rollback_cancel_future", ctx.call_id, exc)
                    cancelled_pending = False
            if not cancelled_pending:
                continue  # actually running; worker finally releases and records background
            self._release_call_locked(run, ctx)
            ctx.handled = True
            try:
                ledger.transition(ctx.call_id, CallState.CANCELLED, at=failure_time)
            except Exception as exc:  # noqa: BLE001 - reported, never silent
                scope._note_ledger_error("rollback_cancel", ctx.call_id, exc)
        run.finalized = True
        pending_events = list(run.completions)
        run.completions.clear()
        for ev in pending_events:
            if not run.by_call_id[ev.call_id].handled:
                self._record_background(run, ev)
        self._active_runs.discard(run)
        self._cond.notify_all()

    def _remove_waiter_locked(self, waiter: _Waiter) -> None:
        try:
            self._queue.remove(waiter)
        except ValueError:
            pass

    @staticmethod
    def _detach_callback(token: Any, callback: Any) -> None:
        """Best-effort unregister of a scheduler watcher from a job token."""
        remover = getattr(token, "remove_done_callback", None)
        if callable(remover):
            try:
                remover(callback)
            except Exception:  # noqa: BLE001 - detaching is best effort
                pass

    # ------------------------------------------------------------------
    # Caller drive loop
    # ------------------------------------------------------------------
    def _drive(self, run: _Run, state: RaceState, job_token: Any) -> CaseRaceResult:
        result: CaseRaceResult | None = None
        cancel_reason: str | None = None
        try:
            while result is None:
                # 1. Drain completions observed so far.  Ordering uses the
                #    publication/linearization instant sampled under the lock
                #    immediately before append (monotonic in publication order);
                #    raw finished_at is audit telemetry only.  Within one
                #    publication instant non-cancellation outcomes are flushed
                #    first (canonical candidate order), then cancellation
                #    outcomes (canonical candidate order).  This keeps an
                #    already-published success/failure at the same instant
                #    admissible before another candidate's cancellation
                #    terminalises the partial race.
                events = self._drain(run)
                if events:
                    events.sort(
                        key=lambda ev: (
                            self._ordering_instant(ev),
                            ev.kind == "cancelled",
                            state.request.candidates.index(ev.provider),
                        )
                    )
                    for ev in events:
                        if result is not None:
                            self._record_background(run, ev)
                            continue
                        result = self._apply_event(run, state, ev)
                    if result is not None:
                        break
                    # Re-drain before any control decision so a completion
                    # published while applying is never missed.
                    continue

                # 2/3. Queue snapshot and expiry/cancel decision under the same
                # condition lock that worker publication uses.
                with self._cond:
                    if run.completions:
                        continue
                    control_now = self._now()
                    if cancel_requested(job_token) or self._shutdown:
                        cancel_reason = "shutdown" if self._shutdown else "job_cancelled"
                        if not run.finalized:
                            run.cancel_requested = True
                        result = state.cancel(control_now)
                        if result is None:  # pragma: no cover - defensive
                            result = state.result
                        break
                    deadline_at = state.next_deadline()
                    if deadline_at is not None and control_now >= deadline_at:
                        expired = state.expire(control_now)
                        if expired is not None:
                            result = expired
                            break
                        if state.result is not None:  # pragma: no cover - defensive
                            result = state.result
                            break
                    wait_now = self._now()
                    deadline_at = state.next_deadline()
                    if deadline_at is None:
                        if state.result is not None:  # pragma: no cover - defensive
                            result = state.result
                            break
                        continue
                    if wait_now >= deadline_at:
                        continue
                    timeout = self._wait_timeout(deadline_at - wait_now, job_token)
                    self._cond.wait(timeout)
            if cancel_reason is not None:
                # Token cancellation notifications may run user callbacks;
                # dispatch them outside the scheduler condition lock.
                run.cancel_all(cancel_reason)
            self._finalize_run(run, result)
            return result
        except BaseException:
            with self._cond:
                if not run.finalized:
                    run.cancel_requested = True
                run.finalized = True
                for ctx in run.calls.values():
                    try:
                        ctx.token.cancel("scheduler_error")
                    except Exception:  # noqa: BLE001
                        pass
                self._cond.notify_all()
            raise
        finally:
            callback = run.job_callback
            run.job_callback = None
            with self._cond:
                self._active_runs.discard(run)
                self._cond.notify_all()
            if callback is not None:
                self._detach_callback(run.job_token, callback)

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def shutdown(self, wait: bool = True) -> None:
        """Stop admissions, wake/cancel all work and drain the physical pool.

        * Closed scopes/groups and queued admissions wake; queued calls raise
          ``RuntimeError`` and their ledger records become ``cancelled``.
        * Active races have all call tokens cancelled; responsive clients raise
          ``CallCancelled`` and finish as ``cancelled``.
        * Pending futures confirmed never-started release physical + task +
          scope slots immediately.  Running workers (including previously
          abandoned blocking calls) release only in their own ``finally``;
          ``wait=True`` blocks until those real threads returned.
        * New admissions/bindings after shutdown raise ``RuntimeError``.
        * Idempotent.  Intended for tests and process termination.
        * ``is_drained`` becomes true only after a completed ``wait=True``
          shutdown has joined the real pool with zero active runs/occupancy;
          ``shutdown(wait=False)`` returning early does not.
        """
        with self._cond:
            self._shutdown = True
            for group in list(self._groups):
                group._closed = True
            for scope in list(self._scopes):
                scope._closed = True
            for run in list(self._active_runs):
                scope = run.scope
                ledger = scope._ledger
                # External cancellation requested while the race is undecided:
                # any later worker return/exception is cancelled/no-vote.
                if not run.finalized:
                    run.cancel_requested = True
                for ctx in run.calls.values():
                    try:
                        ctx.token.cancel("shutdown")
                    except Exception:  # noqa: BLE001
                        pass
                for ctx in run.calls.values():
                    if ctx.handled or ctx.finished or ctx.released:
                        continue
                    future = ctx.future
                    if future is not None:
                        try:
                            cancelled_pending = bool(future.cancel())
                        except Exception:  # noqa: BLE001
                            cancelled_pending = False
                        if cancelled_pending:
                            self._release_call_locked(run, ctx)
                            ctx.handled = True
                            try:
                                ledger.transition(ctx.call_id, CallState.CANCELLED, at=self._now())
                            except Exception as exc:  # noqa: BLE001 - reported, never silent
                                scope._note_ledger_error("shutdown_cancel", ctx.call_id, exc)
            self._cond.notify_all()
            limit = time.monotonic() + 5.0
            while self._queue and time.monotonic() < limit:
                self._cond.wait(timeout=0.01)
        executor = self._executor
        try:
            executor.shutdown(wait=wait, cancel_futures=True)
        finally:
            if wait:
                with self._cond:
                    limit = time.monotonic() + 10.0
                    while self._active_runs and time.monotonic() < limit:
                        self._cond.wait(timeout=0.01)
                    # Only a completed wait=True drain (executor joined + no
                    # active runs + zero physical occupancy) marks the runtime
                    # truly drained.  shutdown(wait=False) deliberately does not.
                    if not self._active_runs and self._phys_used == 0:
                        self._drained = True
                    self._cond.notify_all()


# ---------------------------------------------------------------------------
# Lazy process-level singleton (optional convenience; never silently rebuilt)
# ---------------------------------------------------------------------------
_PROCESS_RUNTIME_LOCK = threading.Lock()
_process_runtime: ProcessJudgeScheduler | None = None


def get_process_judge_scheduler(
    *,
    max_workers: int,
    clock: Callable[[], float] | None = None,
    reuse_existing_capacity: bool = False,
) -> ProcessJudgeScheduler:
    """Return the lazy process-wide :class:`ProcessJudgeScheduler`.

    The first successful call fixes the physical pool size and clock.  Later
    calls with the same size return the same instance; by default a different
    ``max_workers`` (or an explicitly different clock) raises ``ValueError``
    instead of silently creating another process pool.  After the singleton
    has been shut down this raises ``RuntimeError`` until tests explicitly
    clear it with :func:`reset_process_judge_scheduler_for_tests`.  Callers
    that need an isolated/injected runtime should construct
    ``ProcessJudgeScheduler(...)`` directly.

    ``reuse_existing_capacity=True`` is an explicit opt-in for safe-capacity
    callers (e.g. the Step4 stage): arguments, clock and active state are
    still validated, but an already-running process pool created with a
    different physical ``max_workers`` is returned unchanged instead of
    raising a configuration-mismatch ``ValueError``.  The caller keeps its own
    requested logical limits on a task group; the runtime's fixed physical
    pool size then provides the truthful effective clamp/warnings through the
    normal ``bind_task`` accounting.  The pool is never recreated or resized.
    """
    requested = _positive_int(max_workers, "max_workers")
    if clock is not None and not callable(clock):
        raise TypeError("clock must be a zero-argument callable returning monotonic seconds")
    if not isinstance(reuse_existing_capacity, bool):
        raise TypeError("reuse_existing_capacity must be a bool")
    global _process_runtime
    with _PROCESS_RUNTIME_LOCK:
        existing = _process_runtime
        if existing is not None:
            if existing.is_shutdown:
                raise RuntimeError("the process-level ProcessJudgeScheduler has been shut down and cannot be reused")
            if existing.max_workers != requested and not reuse_existing_capacity:
                raise ValueError(
                    f"process-level ProcessJudgeScheduler already exists with max_workers={existing.max_workers}; "
                    f"cannot silently recreate it with max_workers={requested}"
                )
            if clock is not None and clock is not existing._clock:
                raise ValueError("process-level ProcessJudgeScheduler already exists with a different clock")
            return existing
        runtime = ProcessJudgeScheduler(max_workers=requested, clock=time.monotonic if clock is None else clock)
        _process_runtime = runtime
        return runtime


def reset_process_judge_scheduler_for_tests() -> None:
    """Forget the process singleton after it was fully shut down and drained (tests/process end only).

    Refuses with ``RuntimeError`` while the singleton is still running, and
    also after a mere ``shutdown(wait=False)`` whose blocked workers still
    occupy real threads/slots (or have not been joined yet).  Call
    ``shutdown(wait=True)`` first and release any blocked fake calls so the
    real pool drains; only then may a fresh singleton be created explicitly.
    Production code does not need this function.
    """
    global _process_runtime
    with _PROCESS_RUNTIME_LOCK:
        existing = _process_runtime
        if existing is not None:
            if not existing.is_shutdown:
                raise RuntimeError("the process-level ProcessJudgeScheduler is still running; shut it down before resetting")
            if not existing.is_drained:
                raise RuntimeError(
                    "the process-level ProcessJudgeScheduler is shut down but not drained "
                    "(real workers may still be occupied); call shutdown(wait=True) until it returns before resetting"
                )
        _process_runtime = None


__all__ = [
    "JudgeTaskGroup",
    "JudgeTaskScope",
    "ProcessJudgeScheduler",
    "get_process_judge_scheduler",
    "reset_process_judge_scheduler_for_tests",
]
