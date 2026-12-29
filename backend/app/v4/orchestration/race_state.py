# -*- coding: utf-8 -*-
"""Pure single-case race state machine (stdlib only, no threads, no clocks).

The state machine is driven exclusively by explicit ``now`` timestamps; it
never reads the system clock and never sleeps.  The scheduler serializes all
calls to one instance from its own thread.

Timing rules implemented here (see F3-03 brief / design spec 4.3):

* ``target = min(3, len(candidates))``.  Reaching it stops the race
  immediately with ``target_reached``.
* With exactly two observed successes and ``target == 3`` the next deadline
  is anchored on the *actual completion time of the second success* plus
  ``policy.extra_wait_seconds`` (``grace_expired`` if it passes without a
  third success).
* With zero or one success (or when the grace deadline is later) the next
  deadline is the effective hard deadline: ``started_at +
  policy.case_timeout_seconds`` capped by an explicitly supplied earlier
  ``hard_deadline`` (``case_deadline`` / ``total_budget``).
* Failures never count toward the target.  If every candidate has resolved
  (success or failure) with fewer than ``target`` successes, the race is
  terminal immediately: the earliest effective hard/grace deadline selects the
  decision *reason*, while ``decided_at`` is the actual observation/trigger
  timestamp of the resolution that exhausted the race (never a future logical
  deadline).
* Results observed at the same timestamp form a batch that is ordered by
  canonical candidate order when adopted; results observed at strictly
  different timestamps keep strict completion order.  The batch is closed
  when the clock advances, when ``expire``/``cancel`` is called, or when the
  target is reached.
* ``decided_at`` is the actual trigger instant: the completion timestamp for
  ``target_reached``, the deadline instant when a timer/deadline expires, the
  observation time of the event that makes the target impossible for an
  exhausted-below-target race (never a future logical deadline), and the
  cancellation observation time for ``cancelled``.  On exhaustion the earliest
  effective hard/grace deadline still selects the decision *reason*.
* Only calls that were admitted (``mark_started``) and not already finished
  may contribute exactly one outcome.  Anything else, and anything arriving
  after the terminal result, is recorded only as non-adopting telemetry.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from app.v4.orchestration.contracts import (
    CaseDecision,
    CaseRaceResult,
    DecisionReason,
    Failure,
    RaceRequest,
    freeze_judgment,
    race_revision,
)


def _finite(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    return 0.0 if number == 0 else number


class RaceState:
    """Pure, deterministic state machine for one case race."""

    def __init__(
        self,
        request: RaceRequest,
        started_at: float,
        hard_deadline: float | None = None,
        *,
        revision: str | None = None,
    ) -> None:
        if not isinstance(request, RaceRequest):
            raise TypeError("request must be a RaceRequest")
        self._request = request
        self._started_at = _finite(started_at, "started_at")
        if hard_deadline is not None:
            hard_deadline = _finite(hard_deadline, "hard_deadline")
        if revision is not None and (not isinstance(revision, str) or not revision.strip()):
            raise ValueError("revision must be a non-empty string or None")
        self._revision = revision if revision is not None else race_revision(request)
        self._candidates = request.candidates
        self._index = {provider: position for position, provider in enumerate(self._candidates)}
        self._policy = request.policy
        self._target = request.target
        case_hard = self._started_at + self._policy.case_timeout_seconds
        if hard_deadline is not None and hard_deadline < case_hard:
            self._hard_deadline = hard_deadline
            self._hard_reason = DecisionReason.TOTAL_BUDGET
        else:
            self._hard_deadline = case_hard
            self._hard_reason = DecisionReason.CASE_DEADLINE
        #: Logical time: the latest timestamp observed by record/expire/cancel.
        self._now = self._started_at
        self._started: dict[str, float] = {}
        self._status: dict[str, str] = {}
        self._pending: list[tuple[str, Mapping[str, Any]]] = []
        self._pending_at: float | None = None
        self._adopted: list[str] = []
        self._judgments: dict[str, Mapping[str, Any]] = {}
        self._second_success_at: float | None = None
        self._failures: dict[str, Failure] = {}
        self._terminal: CaseRaceResult | None = None
        self._telemetry: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Introspection (read-only)
    # ------------------------------------------------------------------
    @property
    def request(self) -> RaceRequest:
        return self._request

    @property
    def target(self) -> int:
        return self._target

    @property
    def result(self) -> CaseRaceResult | None:
        """The frozen terminal result, or ``None`` while racing."""
        return self._terminal

    @property
    def is_terminal(self) -> bool:
        return self._terminal is not None

    @property
    def effective_hard_deadline(self) -> float:
        """Absolute monotonic instant of the effective hard deadline."""
        return self._hard_deadline

    @property
    def hard_deadline_reason(self) -> DecisionReason:
        return self._hard_reason

    @property
    def revision(self) -> str:
        return self._revision

    @property
    def adopted_order(self) -> tuple[str, ...]:
        return tuple(self._adopted)

    @property
    def late_telemetry(self) -> tuple[dict[str, Any], ...]:
        """Non-adopting events observed after (or invalid for) the race."""
        return tuple(dict(item) for item in self._telemetry)

    # ------------------------------------------------------------------
    # Public transitions
    # ------------------------------------------------------------------
    def mark_started(self, provider: str, now: float) -> None:
        """Record that ``provider`` actually began running at ``now``.

        Only started candidates can contribute an outcome.  Unknown,
        duplicate, or post-terminal notifications are ignored.
        """
        now_v = _finite(now, "now")
        if self._terminal is not None:
            self._telemetry.append({"kind": "started_after_terminal", "provider": provider, "at": now_v})
            return
        if provider not in self._index or provider in self._started:
            self._telemetry.append({"kind": "started_ignored", "provider": provider, "at": now_v})
            return
        self._started[provider] = now_v

    def record_success(
        self,
        provider: str,
        now: float,
        judgment: Mapping[str, Any] | None = None,
    ) -> CaseRaceResult | None:
        """Report a successful completion; returns the terminal result if any."""
        now_v = _finite(now, "now")
        if judgment is not None and not isinstance(judgment, Mapping):
            raise TypeError("judgment must be a mapping or None")
        if self._terminal is not None:
            self._telemetry.append({"kind": "late_success", "provider": provider, "at": now_v})
            return None
        if now_v < self._now:
            self._telemetry.append({"kind": "stale_success", "provider": provider, "at": now_v})
            return None
        if provider not in self._index:
            self._telemetry.append({"kind": "unknown_provider_success", "provider": provider, "at": now_v})
            return None
        if provider in self._status:
            self._telemetry.append({"kind": "duplicate_success", "provider": provider, "at": now_v})
            return None
        if provider not in self._started:
            self._telemetry.append({"kind": "unstarted_success", "provider": provider, "at": now_v})
            return None

        frozen = freeze_judgment({} if judgment is None else judgment)

        # Close any older same-timestamp batch first (clock advanced).
        if self._pending and self._pending_at is not None and now_v > self._pending_at:
            self._flush_pending()

        deadline_at, deadline_reason = self._deadline()
        if now_v > deadline_at:
            # The effective deadline had already passed strictly before this
            # completion was observed: it is late telemetry only.
            self._telemetry.append({"kind": "late_success", "provider": provider, "at": now_v})
            return self._finalize(deadline_reason, deadline_at)

        self._status[provider] = "succeeded"
        if not self._pending:
            self._pending_at = now_v
        self._pending.append((provider, frozen))
        assert self._pending_at is not None

        if len(self._adopted) + len(self._pending) >= self._target:
            trigger_at = self._pending_at
            self._flush_pending()
            return self._finalize(DecisionReason.TARGET_REACHED, trigger_at)

        if all(p in self._status for p in self._candidates):
            # Every candidate has now resolved (the last one by succeeding)
            # yet fewer than target succeeded: no further votes are possible,
            # so the race is terminal immediately.  The earliest effective
            # deadline supplies the *reason*; decided_at is the actual trigger
            # instant now_v (never a future deadline extrapolation).
            self._flush_pending()
            _deadline_basis, terminal_reason = self._deadline()
            return self._finalize(terminal_reason, now_v)

        if now_v >= deadline_at:
            # Tie at the deadline without reaching target: completions
            # observed at this timestamp are adopted, then the deadline wins.
            self._flush_pending()
            return self._finalize(deadline_reason, deadline_at)

        self._now = now_v
        return None

    def record_failure(self, provider: str, failure: Failure, now: float) -> CaseRaceResult | None:
        """Report a failed/timed-out call; failures never count as successes."""
        now_v = _finite(now, "now")
        if not isinstance(failure, Failure):
            raise TypeError("failure must be a Failure")
        if self._terminal is not None:
            self._telemetry.append({"kind": "late_failure", "provider": provider, "at": now_v})
            return None
        if now_v < self._now:
            self._telemetry.append({"kind": "stale_failure", "provider": provider, "at": now_v})
            return None
        if provider not in self._index:
            self._telemetry.append({"kind": "unknown_provider_failure", "provider": provider, "at": now_v})
            return None
        if provider in self._status:
            self._telemetry.append({"kind": "duplicate_failure", "provider": provider, "at": now_v})
            return None
        if provider not in self._started:
            self._telemetry.append({"kind": "unstarted_failure", "provider": provider, "at": now_v})
            return None

        if self._pending and self._pending_at is not None and now_v > self._pending_at:
            self._flush_pending()

        deadline_at, deadline_reason = self._deadline()
        if now_v > deadline_at:
            self._telemetry.append({"kind": "late_failure", "provider": provider, "at": now_v})
            return self._finalize(deadline_reason, deadline_at)

        self._status[provider] = "failed"
        self._failures[provider] = failure

        if all(p in self._status for p in self._candidates):
            # Every candidate resolved below target: terminal immediately.
            # The earliest effective deadline supplies the reason only;
            # decided_at is the actual last-resolution trigger instant now_v.
            self._flush_pending()
            _deadline_basis, deadline_reason = self._deadline()
            return self._finalize(deadline_reason, now_v)

        if now_v >= deadline_at:
            self._flush_pending()
            return self._finalize(deadline_reason, deadline_at)

        self._now = now_v
        return None

    def expire(self, now: float) -> CaseRaceResult | None:
        """Advance logical time to ``now``; finalize when a deadline passed."""
        now_v = _finite(now, "now")
        if self._terminal is not None:
            return None
        if now_v < self._now:
            return None
        # Completions observed up to ``now`` (including the boundary instant)
        # are adopted before expiry: ties at the deadline favour completions.
        self._flush_pending()
        self._now = now_v
        deadline_at, deadline_reason = self._deadline()
        if now_v >= deadline_at:
            return self._finalize(deadline_reason, deadline_at)
        return None

    def cancel(self, now: float) -> CaseRaceResult | None:
        """Cancel the race explicitly, adopting successes already observed.

        Pending same-instant completions observed before the cancellation are
        flushed first (ties favour completions).  Cancellation after a
        terminal result is a no-op returning ``None``.
        """
        now_v = _finite(now, "now")
        if self._terminal is not None:
            return None
        effective_now = max(now_v, self._now)
        self._flush_pending()
        self._now = effective_now
        return self._finalize(DecisionReason.CANCELLED, effective_now)

    def next_deadline(self) -> float | None:
        """Absolute instant of the next timer, or ``None`` once terminal."""
        if self._terminal is not None:
            return None
        deadline_at, _ = self._deadline()
        return deadline_at

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _observed_success_count(self) -> int:
        return len(self._adopted) + len(self._pending)

    def _deadline(self) -> tuple[float, DecisionReason]:
        count = self._observed_success_count()
        if self._target == 3 and count == 2:
            if len(self._adopted) >= 2:
                second_at = self._second_success_at
            else:
                second_at = self._pending_at
            if second_at is not None:
                grace_at = second_at + self._policy.extra_wait_seconds
                if grace_at <= self._hard_deadline:
                    return grace_at, DecisionReason.GRACE_EXPIRED
        return self._hard_deadline, self._hard_reason

    def _flush_pending(self) -> None:
        if not self._pending:
            self._pending_at = None
            return
        batch_at = self._pending_at
        ordered = sorted(self._pending, key=lambda item: self._index[item[0]])
        self._pending = []
        self._pending_at = None
        for provider, frozen in ordered:
            self._adopted.append(provider)
            self._judgments[provider] = frozen
            if len(self._adopted) == 2:
                self._second_success_at = batch_at

    def _finalize(self, reason: DecisionReason, decided_at: float) -> CaseRaceResult:
        self._flush_pending()
        adopted = tuple(self._adopted)
        adopted_set = set(adopted)
        decision = CaseDecision(
            case_id=self._request.case_id,
            candidates=self._candidates,
            target=self._target,
            adopted_order=adopted,
            judge_order=tuple(p for p in self._candidates if p in adopted_set),
            decision=reason,
            decided_at=float(decided_at),
            revision=self._revision,
        )
        result = CaseRaceResult(
            decision=decision,
            judgments={p: self._judgments[p] for p in adopted},
            failures={p: f for p, f in self._failures.items() if p in self._started},
        )
        self._terminal = result
        return result


__all__ = ["RaceState"]
