# -*- coding: utf-8 -*-
"""Fastest-three judge scheduler: FIFO whole-group admission, worker pool,
timer wake-ups, cooperative cancellation and optional call-ledger wiring.

Design summary (F3-03):

* A caller thread runs :meth:`JudgeScheduler.race_case`.  It waits in a FIFO
  admission queue until the *whole* candidate group fits into the global
  ``max_inflight`` quota and every per-model limit.  Impossible capacities
  (``max_workers < max_inflight``, invalid per-model limits) fail at
  construction; a request wider than the global quota fails fast with
  ``ValueError`` before anything is registered or launched.
* Admission reserves every candidate's slot at once and submits all calls to
  the scheduler-owned thread pool (``max_workers >= max_inflight`` so a
  reserved call never lingers in the pool queue).  User ``invoke`` code is
  never executed while holding the scheduler lock.
* Each call gets its own :class:`CancelToken` and the absolute decision
  deadline.  The caller loop drives the pure :class:`RaceState` from worker
  completion events; timers come from the injectable clock (``time.monotonic``
  by default) and wake-ups from a :class:`threading.Condition`.
* Quota is released only by the worker's real ``finally`` after ``invoke``
  returned, or by the caller when a pending future was confirmed cancelled
  before it ever started.  Early stop never frees a slot of a call that is
  still blocked.
* A blocked call that ignores cancellation is marked ``abandoned`` in the
  ledger and keeps its thread/slot until it really returns.  Its late result
  is telemetry only (ledger background outcome); it can never be adopted or
  alter the frozen result of its case.  Late exceptions never reach the
  caller thread.
* With ``ledger=`` the scheduler records queued/running/succeeded/failed/
  timed_out/cancelled/abandoned and late background facts.  It attributes
  ``adopted``/``rank`` on call records when the race decides, but it never
  calls ``freeze_case``: freezing authoritative decisions belongs to the
  submission layer (F3-04).
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from app.race_policy import RacePolicy
from app.v4.orchestration.cancellation import CancelToken, cancel_requested, raise_if_cancelled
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
from app.v4.orchestration.ledger import JudgeLedger, LedgerError
from app.v4.orchestration.quotas import QuotaManager
from app.v4.orchestration.race_state import RaceState

_POLL_CLOCK_SECONDS = 0.01
_POLL_DUCK_TOKEN_SECONDS = 0.05
_THREAD_PREFIX = "f3-judge-race"
_LOGGER = logging.getLogger(__name__)


@dataclass
class _Outcome:
    provider: str
    call_id: str
    kind: str  # "success" | "failure" | "cancelled"
    judgment: Any = None
    failure: Failure | None = None
    started_at: float | None = None
    finished_at: float = 0.0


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
    calls: dict[str, _CallCtx] = field(default_factory=dict)
    by_call_id: dict[str, _CallCtx] = field(default_factory=dict)
    completions: deque[_Outcome] = field(default_factory=deque)
    finalized: bool = False
    job_callback: Any = None

    def cancel_all(self, reason: str) -> None:
        for ctx in self.calls.values():
            try:
                ctx.token.cancel(reason)
            except Exception:  # noqa: BLE001 — cancellation must stay best effort
                pass


class _Waiter:
    __slots__ = ("scheduler",)

    def __init__(self, scheduler: "JudgeScheduler") -> None:
        self.scheduler = scheduler

    def wake(self) -> None:
        self.scheduler._wake()


class JudgeScheduler:
    """Owns the worker pool, FIFO admission queue, timers and quota."""

    def __init__(
        self,
        *,
        max_inflight: int,
        max_workers: int,
        per_model: Mapping[str, int | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        ledger: JudgeLedger | None = None,
    ) -> None:
        if isinstance(max_inflight, bool) or not isinstance(max_inflight, int):
            raise ValueError("max_inflight must be a positive integer")
        if max_inflight < 1:
            raise ValueError("max_inflight must be >= 1")
        if isinstance(max_workers, bool) or not isinstance(max_workers, int):
            raise ValueError("max_workers must be a positive integer")
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        if max_workers < max_inflight:
            raise ValueError(
                f"invalid capacity: max_workers ({max_workers}) must be >= max_inflight ({max_inflight}) "
                "so admitted calls reserve real worker slots"
            )
        if not callable(clock):
            raise TypeError("clock must be a zero-argument callable returning monotonic seconds")
        if ledger is not None and not isinstance(ledger, JudgeLedger):
            raise TypeError("ledger must be a JudgeLedger or None")
        self._max_inflight = max_inflight
        self._max_workers = max_workers
        self._clock = clock
        self._is_default_clock = clock is time.monotonic
        self._ledger = ledger
        # QuotaManager validates per-model keys/limits (positive int or None).
        self._quota = QuotaManager(max_inflight, per_model)
        self._cond = threading.Condition(threading.RLock())
        self._shutdown = False
        self._queue: deque[_Waiter] = deque()
        self._active_runs: set[_Run] = set()
        self._ledger_diagnostics: list[dict[str, str]] = []
        self._diag_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=_THREAD_PREFIX)

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def quota(self) -> QuotaManager:
        return self._quota

    @property
    def ledger(self) -> JudgeLedger | None:
        return self._ledger

    @property
    def max_inflight(self) -> int:
        return self._max_inflight

    @property
    def max_workers(self) -> int:
        return self._max_workers

    @property
    def ledger_diagnostics(self) -> tuple[dict[str, str], ...]:
        """Sanitised diagnostics for unexpected ledger errors (never silent).

        Normal operation leaves this empty.  Telemetry/ledger failures that
        would otherwise only be swallowed (e.g. a broken custom ledger or an
        unexpected domain error while recording a background outcome) are
        recorded here (bounded, redacted) and logged at WARNING level.
        """
        with self._diag_lock:
            return tuple(dict(item) for item in self._ledger_diagnostics)

    def _note_ledger_error(self, operation: str, reference: str, exc: BaseException) -> None:
        try:
            raw = f"{type(exc).__name__}: {exc}"
        except Exception:  # noqa: BLE001 — diagnostics formatting must never raise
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
        except Exception:  # noqa: BLE001 — logging must never break scheduling
            pass

    def record_for(self, call_id: str) -> Mapping[str, Any]:
        """Defensive copy of one ledger call record (requires ``ledger=``)."""
        if self._ledger is None:
            from app.v4.orchestration.ledger import UnknownCallError

            raise UnknownCallError("scheduler was constructed without a ledger")
        return self._ledger.record_for(call_id)

    # ------------------------------------------------------------------
    # Clock / condition helpers (no user code under the lock)
    # ------------------------------------------------------------------
    def _now(self) -> float:
        return float(self._clock())

    def _wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def _wait_timeout(self, remaining: float, job_token: Any) -> float | None:
        """Bound one Condition.wait for timers and cooperative cancel wake-ups.

        With the default monotonic clock and a self-owned native CancelToken we
        sleep exactly until the next deadline (completion/cancel paths notify
        the condition).  A manual/fake clock, a foreign token, or a native
        CancelToken wrapping a caller-owned raw Event (``externally_backed``)
        is re-checked at a small bounded polling interval: direct
        ``raw_event.set()`` cannot invoke callbacks, so polling must detect it
        promptly and let the normal cancel path propagate to child tokens.
        """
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
    # Exception/return classification (duck-typed; no client dependency)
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
    # Worker thread body
    # ------------------------------------------------------------------
    def _execute(self, run: _Run, provider: str) -> None:
        ctx = run.calls[provider]
        token = ctx.token
        invoke_started_at: float | None = None
        outcome: _Outcome | None = None
        try:
            worker_started = self._now()
            if self._ledger is not None:
                self._ledger.transition(ctx.call_id, CallState.RUNNING, at=worker_started)
            with self._cond:
                ctx.running_started = True
                self._cond.notify_all()
            if token.cancelled:
                outcome = _Outcome(provider, ctx.call_id, "cancelled", started_at=None, finished_at=self._now())
            else:
                invoke_started_at = self._now()
                try:
                    value = run.invoke(provider, token, run.deadline)
                except BaseException as exc:  # noqa: BLE001 — classified, never re-raised into caller
                    outcome = self._classify_exception(provider, ctx.call_id, exc, invoke_started_at)
                else:
                    outcome = self._classify_value(provider, ctx.call_id, value, invoke_started_at, self._now())
        except BaseException as exc:  # noqa: BLE001 — internal/ledger failure still releases the slot
            if outcome is None:
                outcome = self._classify_exception(provider, ctx.call_id, exc, invoke_started_at, self._now())
        finally:
            if outcome is None:  # pragma: no cover — defensive
                outcome = self._make_failure(
                    provider, ctx.call_id, ErrorCategory.UNKNOWN, "Aborted", "worker aborted before producing an outcome", invoke_started_at, self._now()
                )
            with self._cond:
                ctx.finished = True
                run.completions.append(outcome)
                if not ctx.released:
                    try:
                        self._quota.release_one(provider)
                    except ValueError:  # pragma: no cover — guarded double release
                        pass
                    ctx.released = True
                finalized = run.finalized
                self._cond.notify_all()
            if finalized:
                # The race already returned: late result is background telemetry only.
                self._record_background(run, outcome)

    # ------------------------------------------------------------------
    # Ledger telemetry helpers (never mutate race state / authority)
    # ------------------------------------------------------------------
    def _record_background(self, run: _Run, outcome: _Outcome) -> None:
        ctx = run.by_call_id.get(outcome.call_id)
        if ctx is not None:
            ctx.handled = True
        if self._ledger is None:
            return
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
                # The worker may have sampled its real completion timestamp
                # before the caller recorded abandonment (clock inversion); the
                # observation/recording time is "now" and is >= abandonment.
                recorded_at = self._now()
                if ctx.abandoned_at is not None:
                    recorded_at = max(recorded_at, ctx.abandoned_at)
                extra["recorded_at"] = recorded_at
            self._ledger.transition(
                outcome.call_id,
                target,
                at=outcome.finished_at,
                error=error,
                adopted=False,
                background_outcome=target.value,
                **extra,
            )
        except Exception as exc:  # noqa: BLE001 — telemetry must never crash a worker or caller, but is never silent
            self._note_ledger_error("background_outcome", outcome.call_id, exc)

    # ------------------------------------------------------------------
    # Caller-side event application
    # ------------------------------------------------------------------
    def _drain(self, run: _Run) -> list[_Outcome]:
        with self._cond:
            events = list(run.completions)
            run.completions.clear()
            return events

    def _apply_event(self, run: _Run, state: RaceState, ev: _Outcome) -> CaseRaceResult | None:
        ctx = run.by_call_id[ev.call_id]
        ctx.handled = True
        outcome_before = state.result
        if ev.started_at is not None:
            state.mark_started(ev.provider, ev.started_at)
        if outcome_before is not None:
            # Late event observed after termination: telemetry only.
            ctx.handled = False  # let _record_background own it
            self._record_background(run, ev)
            return None
        ledger = self._ledger
        if ev.kind == "success":
            try:
                result = state.record_success(ev.provider, ev.finished_at, ev.judgment)
            except Exception as exc:  # noqa: BLE001 — unhashable/unfreezable payload is invalid output
                invalid = self._make_failure(
                    ev.provider, ev.call_id, ErrorCategory.INVALID_OUTPUT, "InvalidOutputError", str(exc) or "invalid judgment payload", ev.started_at, ev.finished_at
                )
                ctx.handled = False
                return self._apply_event(run, state, invalid)
            if ledger is not None:
                ledger.transition(ev.call_id, CallState.SUCCEEDED, at=ev.finished_at)
            return result
        if ev.kind == "failure":
            failure = ev.failure or Failure(ErrorCategory.UNKNOWN, "UNKNOWN", "unknown failure")
            target = CallState.TIMED_OUT if failure.category is ErrorCategory.TIMEOUT else CallState.FAILED
            if ledger is not None:
                ledger.transition(ev.call_id, target, at=ev.finished_at, error=failure)
            return state.record_failure(ev.provider, failure, ev.finished_at)
        # cancelled outcome from a call token: the whole undecided race is cancelled
        if ledger is not None:
            ledger.transition(ev.call_id, CallState.CANCELLED, at=ev.finished_at)
        result = state.cancel(ev.finished_at)
        if result is None:
            result = state.result
        return result

    # ------------------------------------------------------------------
    # Terminal finalisation: cancel outstanding work, abandon blocked calls,
    # attribute adoption on ledger call records (never freeze authority).
    # ------------------------------------------------------------------
    def _release_slot_locked(self, run: _Run, ctx: _CallCtx) -> bool:
        if ctx.released:
            return False
        try:
            self._quota.release_one(ctx.provider)
        except ValueError:  # pragma: no cover — guarded idempotence
            pass
        ctx.released = True
        return True

    def _finalize_run(self, run: _Run, result: CaseRaceResult) -> None:
        reason = result.decision.decision.value
        now = self._now()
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
                    # Confirmed never started: safe to release its reserved slot now.
                    self._release_slot_locked(run, ctx)
                    ctx.handled = True
                    if self._ledger is not None:
                        try:
                            self._ledger.transition(ctx.call_id, CallState.CANCELLED, at=now)
                        except Exception as exc:  # noqa: BLE001 — reported, never silent
                            self._note_ledger_error("mark_cancelled", ctx.call_id, exc)
                    continue
                # The worker really started/in flight. Wait (briefly) until its
                # entry handshake recorded RUNNING, then mark it abandoned; the
                # slot stays held until the worker's finally.
                while not ctx.running_started and not ctx.finished:
                    self._cond.wait(timeout=_POLL_CLOCK_SECONDS)
                if ctx.finished or ctx.handled:
                    continue
                ctx.abandoned = True
                ctx.abandoned_at = now
                if self._ledger is not None:
                    try:
                        self._ledger.transition(ctx.call_id, CallState.ABANDONED, at=now, abandoned_reason=reason)
                    except Exception as exc:  # noqa: BLE001 — reported, never silent
                        self._note_ledger_error("abandon", ctx.call_id, exc)
            # Outcomes already delivered before the decision are background facts.
            for ev in pending_events:
                if not run.by_call_id[ev.call_id].handled:
                    self._record_background(run, ev)
            if self._ledger is not None:
                try:
                    self._ledger.attribute_adoption(result.decision.case_id, result.decision.adopted_order)
                except Exception as exc:  # noqa: BLE001 — reported, never silent
                    self._note_ledger_error("attribute_adoption", result.decision.case_id, exc)
            self._cond.notify_all()

    # ------------------------------------------------------------------
    # Public racing API
    # ------------------------------------------------------------------
    def _cancel_queued_calls(self, call_ids: Mapping[str, str], at: float) -> None:
        if self._ledger is None:
            return
        for call_id in call_ids.values():
            try:
                self._ledger.transition(call_id, CallState.CANCELLED, at=at)
            except Exception as exc:  # noqa: BLE001 — reported, never silent
                self._note_ledger_error("queued_cancel", call_id, exc)

    def race_case(
        self,
        request: RaceRequest,
        invoke: InvokeFn,
        *,
        job_token: CancelToken | None = None,
        task_deadline: float | None = None,
        revision: str | None = None,
    ) -> CaseRaceResult:
        """Race the candidates of ``request`` and return the frozen decision."""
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
        if len(candidates) > self._max_inflight:
            raise ValueError(
                f"request {request.case_id!r} needs {len(candidates)} concurrent calls but max_inflight is {self._max_inflight}"
            )
        for provider in candidates:
            limit = self._quota.per_model_limit(provider)
            if limit is not None and limit < 1:  # pragma: no cover — QuotaManager rejects at construction
                raise ValueError(f"per-model limit for {provider!r} cannot admit even one call")

        now = self._now()
        if cancel_requested(job_token):
            state = RaceState(request, now, hard_deadline=task_deadline, revision=rev)
            result = state.cancel(now)
            assert result is not None
            return result
        if task_deadline is not None and now >= task_deadline:
            state = RaceState(request, now, hard_deadline=task_deadline, revision=rev)
            result = state.expire(now)
            if result is None:  # pragma: no cover — defensive
                result = state.cancel(now)
            assert result is not None
            return result

        with self._cond:
            if self._shutdown:
                raise RuntimeError("JudgeScheduler is shut down; new admissions are rejected")
        arrival = now
        call_ids: dict[str, str] = {}
        if self._ledger is not None:
            for provider in candidates:
                call_ids[provider] = self._ledger.register_call(request.case_id, provider, rev, queued_at=arrival)
        else:
            # Internal-only identity when no ledger is attached; never persisted.
            for provider in candidates:
                call_ids[provider] = f"internal|{request.case_id}|{provider}"

        waiter = _Waiter(self)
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
        with self._cond:
            if self._shutdown:
                self._cancel_queued_calls(call_ids, self._now())
                if waiter_callback_registered:
                    self._detach_callback(job_token, waiter_callback)
                raise RuntimeError("JudgeScheduler is shut down; new admissions are rejected")
            self._queue.append(waiter)
            try:
                while True:
                    if self._shutdown:
                        self._remove_waiter_locked(waiter)
                        self._cancel_queued_calls(call_ids, self._now())
                        if waiter_callback_registered:
                            self._detach_callback(job_token, waiter_callback)
                        self._cond.notify_all()
                        raise RuntimeError("JudgeScheduler was shut down while waiting for admission")
                    if cancel_requested(job_token):
                        self._remove_waiter_locked(waiter)
                        cancel_time = self._now()
                        cancelled_during_wait = True
                        self._cancel_queued_calls(call_ids, cancel_time)
                        self._cond.notify_all()
                        break
                    if self._queue and self._queue[0] is waiter:
                        if self._quota.try_acquire(candidates):
                            self._queue.popleft()
                            admitted = True
                            break
                    self._cond.wait(timeout=_POLL_DUCK_TOKEN_SECONDS)
            finally:
                if not admitted and not cancelled_during_wait:
                    self._remove_waiter_locked(waiter)
                    self._cond.notify_all()

            # Admission decision is made: the waiter callback is no longer
            # needed (also on cancel-while-waiting), so detach it immediately.
            if waiter_callback_registered:
                self._detach_callback(job_token, waiter_callback)
                waiter_callback_registered = False

            if admitted:
                started_at = self._now()
                state = RaceState(request, started_at, hard_deadline=task_deadline, revision=rev)
                run = _Run(request=request, state=state, invoke=invoke, job_token=job_token, deadline=state.effective_hard_deadline)
                for provider in candidates:
                    ctx = _CallCtx(provider=provider, call_id=call_ids[provider], token=CancelToken())
                    run.calls[provider] = ctx
                    run.by_call_id[ctx.call_id] = ctx
                self._active_runs.add(run)
                try:
                    for provider in candidates:
                        ctx = run.calls[provider]
                        ctx.future = self._executor.submit(self._execute, run, provider)
                except BaseException:
                    # Could not submit every reserved call.  Roll back:
                    #  * every context with no Future was never submitted ->
                    #    confirmed never started: release its reserved slot now;
                    #  * pending Future.cancel()==True -> never started: release;
                    #  * running workers keep their slot until their finally and
                    #    see run.finalized=True so they record background facts;
                    #  * outcomes already delivered are recorded as background.
                    failure_time = self._now()
                    for ctx in run.calls.values():
                        try:
                            ctx.token.cancel("submit_failed")
                        except Exception:  # noqa: BLE001
                            pass
                    for provider in candidates:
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
                            except Exception as exc:  # noqa: BLE001 — reported below via diagnostic
                                self._note_ledger_error("rollback_cancel_future", ctx.call_id, exc)
                                cancelled_pending = False
                        if not cancelled_pending:
                            continue  # actually running; worker finally releases and records background
                        self._release_slot_locked(run, ctx)
                        ctx.handled = True
                        if self._ledger is not None:
                            try:
                                self._ledger.transition(ctx.call_id, CallState.CANCELLED, at=failure_time)
                            except Exception as exc:  # noqa: BLE001 — reported, never silent
                                self._note_ledger_error("rollback_cancel", ctx.call_id, exc)
                    run.finalized = True
                    pending_events = list(run.completions)
                    run.completions.clear()
                    for ev in pending_events:
                        if not run.by_call_id[ev.call_id].handled:
                            self._record_background(run, ev)
                    self._active_runs.discard(run)
                    self._cond.notify_all()
                    raise
                if job_token is not None and callable(getattr(job_token, "add_done_callback", None)):
                    def _on_job_cancel(_run: _Run = run) -> None:
                        _run.cancel_all("job_cancelled")
                        self._wake()

                    run.job_callback = _on_job_cancel
                    try:
                        job_token.add_done_callback(_on_job_cancel)
                    except Exception:  # noqa: BLE001
                        run.job_callback = None
                self._cond.notify_all()
            elif cancelled_during_wait:
                pass

        if cancelled_during_wait:
            state = RaceState(request, max(cancel_time, self._now()), hard_deadline=task_deadline, revision=rev)
            result = state.cancel(cancel_time)
            assert result is not None
            return result
        assert admitted and run is not None and state is not None
        return self._drive(run, state, job_token)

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
            except Exception:  # noqa: BLE001 — detaching is best effort
                pass

    def _drive(self, run: _Run, state: RaceState, job_token: Any) -> CaseRaceResult:
        result: CaseRaceResult | None = None
        cancel_reason: str | None = None
        try:
            while result is None:
                # 1. Drain completions observed so far; same-instant completions are
                #    fed in canonical candidate order (strict times keep completion order).
                events = self._drain(run)
                if events:
                    events.sort(key=lambda ev: (ev.finished_at, state.request.candidates.index(ev.provider)))
                    for ev in events:
                        if result is not None:
                            self._record_background(run, ev)
                            continue
                        result = self._apply_event(run, state, ev)
                    if result is not None:
                        break
                    # Apply first, then re-drain before any control decision so a
                    # completion published while we were applying is never missed.
                    continue

                # 2/3. No unpublished events according to the last drain.  Take the
                # queue snapshot and the expiry/cancel decision under the SAME
                # condition lock that worker publication uses (worker finally
                # appends under _cond).  Any publication completed before this
                # lock is seen in run.completions and processed first; any
                # publication after the decision is genuinely later telemetry.
                with self._cond:
                    if run.completions:
                        # Published between _drain() and this decision: loop back to
                        # drain/apply it before evaluating expiry or cancellation.
                        continue
                    control_now = self._now()
                    if cancel_requested(job_token) or self._shutdown:
                        cancel_reason = "shutdown" if self._shutdown else "job_cancelled"
                        result = state.cancel(control_now)
                        if result is None:  # pragma: no cover — defensive
                            result = state.result
                        break
                    deadline_at = state.next_deadline()
                    if deadline_at is not None and control_now >= deadline_at:
                        expired = state.expire(control_now)
                        if expired is not None:
                            result = expired
                            break
                        if state.result is not None:  # pragma: no cover — defensive
                            result = state.result
                            break
                    wait_now = self._now()
                    deadline_at = state.next_deadline()
                    if deadline_at is None:
                        if state.result is not None:  # pragma: no cover — defensive
                            result = state.result
                            break
                        continue
                    if wait_now >= deadline_at:
                        continue
                    timeout = self._wait_timeout(deadline_at - wait_now, job_token)
                    self._cond.wait(timeout)
            if cancel_reason is not None:
                # Token cancellation notifications/watchers may run user-added
                # callbacks; dispatch them outside the scheduler condition lock.
                run.cancel_all(cancel_reason)
            self._finalize_run(run, result)
            return result
        except BaseException:
            # Unexpected failure: wake workers/cancel tokens; quota slots still
            # release in each worker's finally.
            with self._cond:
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
                # Completed/failed/cancelled run: release the job token's
                # reference to this _Run (and its invoke/result payloads).
                self._detach_callback(run.job_token, callback)

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def shutdown(self, wait: bool = True) -> None:
        """Stop admissions, cancel/wake all work and drain the worker pool.

        * Queued admissions wake and raise ``RuntimeError`` (their ledger
          call records are marked cancelled).
        * Active races have every call token cancelled; responsive clients
          raise ``CallCancelled`` and their races finish as ``cancelled``.
        * Pending futures confirmed never-started release their reserved quota
          immediately.  Running workers release theirs in their own
          ``finally``; ``wait=True`` blocks until they really returned.
        * New ``race_case`` calls after shutdown raise ``RuntimeError``.
        * Idempotent.
        """
        with self._cond:
            self._shutdown = True
            for run in list(self._active_runs):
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
                            self._release_slot_locked(run, ctx)
                            ctx.handled = True
                            if self._ledger is not None:
                                try:
                                    self._ledger.transition(ctx.call_id, CallState.CANCELLED, at=self._now())
                                except Exception as exc:  # noqa: BLE001 — reported, never silent
                                    self._note_ledger_error("shutdown_cancel", ctx.call_id, exc)
            self._cond.notify_all()
            # Wait for queued waiters to wake up and leave the queue.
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
                    self._cond.notify_all()


__all__ = ["JudgeScheduler"]
