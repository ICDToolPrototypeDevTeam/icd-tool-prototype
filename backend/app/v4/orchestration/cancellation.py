# -*- coding: utf-8 -*-
"""Cooperative, thread-safe cancellation token (stdlib only, no model deps).

A :class:`CancelToken` wraps a :class:`threading.Event`.  It can be shared
between the scheduler and real LLM clients running on worker threads:

- :meth:`CancelToken.cancel` is idempotent; the first non-empty reason wins.
- :meth:`CancelToken.cancelled` reflects the underlying event, so a caller
  may also supply an externally owned ``threading.Event`` and set it directly.
  Such an external-backed token (``externally_backed`` true) is not
  self-notifying when the raw Event is set directly: done-callbacks only run
  for :meth:`CancelToken.cancel`, so cooperative consumers such as the
  scheduler also poll ``cancelled``/``wait`` with a bounded interval.
- :meth:`CancelToken.raise_if_cancelled` raises the canonical
  :class:`app.v4.orchestration.contracts.CallCancelled`; the public
  ``reason`` property and exception ``reason`` are redacted/bounded.
- Optional done-callbacks let scheduler loops wake immediately on cancel
  (callbacks run outside the token lock and never on token state mutation
  ordering; exceptions in callbacks are swallowed). Callbacks can be removed
  with :meth:`CancelToken.remove_done_callback` so completed work does not pin
  payloads on a long-lived job token.

This module never imports anything outside the standard library at module
import time.
"""
from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from typing import Any


def _bound_reason(reason: Any, limit: int = 160) -> str:
    from app.v4.orchestration.contracts import redact_text

    return redact_text(reason if reason not in (None, "") else "cancelled", limit=limit)


def _raise_call_cancelled_clean(message: str, reason: Any) -> None:
    """Raise canonical ``CallCancelled`` with no chained raw exception context.

    Python implicitly attaches the currently handled exception as
    ``__context__`` when a new exception is raised inside an ``except`` block;
    ``raise ... from None`` only suppresses display while leaving the attribute
    populated.  Cancellation often originates inside a transport error handler
    (timeout/connection error) whose raw message may contain a host or a
    credential echoed by the upstream.  We therefore construct the exception,
    clear context/cause, catch it once inside this helper (so the active
    handled exception is the cancellation itself) and re-raise it cleanly.
    """
    from app.v4.orchestration.contracts import CallCancelled

    safe_reason = _bound_reason(reason if reason not in (None, "") else "cancelled")
    exc = CallCancelled(message, reason=safe_reason)
    exc.__cause__ = None
    exc.__context__ = None
    exc.__suppress_context__ = True
    try:
        raise exc from None
    except CallCancelled as caught:
        caught.__cause__ = None
        caught.__context__ = None
        caught.__suppress_context__ = True
        raise caught from None


def sanitize_call_cancelled(exc: BaseException) -> BaseException:
    """Strip raw context/cause from an already canonical ``CallCancelled`` instance.

    The instance identity is preserved (important when a transport raises a
    canonical cancellation object that callers expect to receive as-is).
    Other cancellation-like exceptions are returned untouched.
    """
    from app.v4.orchestration.contracts import CallCancelled

    if isinstance(exc, CallCancelled):
        exc.__cause__ = None
        exc.__context__ = None
        exc.__suppress_context__ = True
    return exc


def clean_cancellation_boundary(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator: ensure canonical cancellation leaves a boundary cleanly.

    Preserves the original ``CallCancelled`` instance and return values;
    clears any raw exception that Python may have attached as context/cause
    while the cancellation unwound through transport handlers.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except BaseException as exc:
            from app.v4.orchestration.contracts import CallCancelled

            if isinstance(exc, CallCancelled):
                exc.__cause__ = None
                exc.__context__ = None
                exc.__suppress_context__ = True
                raise exc from None
            raise

    return wrapper


class CancelToken:
    """Thread-safe cooperative cancellation flag with an optional reason."""

    def __init__(self, event: threading.Event | None = None, reason: str = "") -> None:
        if event is not None and not (
            isinstance(event, threading.Event)
            or (callable(getattr(event, "is_set", None)) and callable(getattr(event, "set", None)))
        ):
            raise TypeError("event must be a threading.Event-like object")
        self._event: threading.Event = event if event is not None else threading.Event()
        self._externally_backed = event is not None
        self._lock = threading.Lock()
        # Public reason is always sanitised/bounded at storage time; fixed
        # internal reasons ("policy", "target_reached", ...) pass unchanged.
        self._reason: str = "" if reason in (None, "") else _bound_reason(reason)
        self._callbacks: list[Callable[[], None]] = []
        self._notified = False

    # -- state ---------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return bool(self._event.is_set())

    @property
    def externally_backed(self) -> bool:
        """True when this token wraps a caller-owned Event set outside cancel().

        Direct ``raw_event.set()`` cannot notify done-callbacks; the scheduler
        uses bounded polling for such tokens and propagates cancellation to
        child call tokens through its normal cancel path.
        """
        return self._externally_backed

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "policy") -> None:
        """Request cancellation.  Idempotent and thread-safe."""
        callbacks: list[Callable[[], None]] = []
        with self._lock:
            if reason not in (None, "") and not self._reason:
                self._reason = _bound_reason(reason)
            self._event.set()
            if not self._notified:
                self._notified = True
                callbacks = self._callbacks
                self._callbacks = []
        for callback in callbacks:
            try:
                callback()
            except Exception:  # noqa: BLE001 — a broken watcher must not break cancellation
                pass

    def add_done_callback(self, callback: Callable[[], None]) -> None:
        """Register a watcher; invoked once immediately if already cancelled.

        Watchers are a local scheduling aid (used by :class:`JudgeScheduler`
        to wake its condition variable); they are not part of the public
        protocol required by the brief.
        """
        if not callable(callback):
            raise TypeError("callback must be callable")
        with self._lock:
            if not self.cancelled and not self._notified:
                self._callbacks.append(callback)
                return
        try:
            callback()
        except Exception:  # noqa: BLE001
            pass

    def remove_done_callback(self, callback: Callable[[], None]) -> bool:
        """Unregister a pending watcher; returns True only if one was removed.

        Thread-safe and idempotent.  If cancellation already took the callback
        list for notification, removal returns False and the callback may still
        run once (scheduler watchers treat late callbacks as harmless no-ops).
        """
        if not callable(callback):
            raise TypeError("callback must be callable")
        with self._lock:
            try:
                self._callbacks.remove(callback)
                return True
            except ValueError:
                return False

    def wait(self, timeout: float | None = None) -> bool:
        """Block until cancelled or ``timeout`` elapses; returns cancelled flag."""
        return bool(self._event.wait(timeout))

    def raise_if_cancelled(self) -> None:
        if not self._event.is_set():
            return
        reason = self.reason or "cancelled"
        bounded = _bound_reason(reason)
        _raise_call_cancelled_clean(f"call cancelled: {bounded}", reason)

    def __repr__(self) -> str:  # pragma: no cover — diagnostic only
        state = "cancelled" if self.cancelled else "active"
        return f"CancelToken({state})"


# ---------------------------------------------------------------------------
# Duck-typed helpers used by LLM adapters (``cancel=None`` keeps old paths)
# ---------------------------------------------------------------------------


def cancel_requested(cancel: Any) -> bool:
    """Return True when a token-like object (or raw Event) is cancelled."""
    if cancel is None:
        return False
    flag = getattr(cancel, "cancelled", None)
    if isinstance(flag, bool):
        return flag
    checker = getattr(cancel, "is_set", None)
    if callable(checker):
        try:
            return bool(checker())
        except Exception:  # noqa: BLE001
            return False
    return False


def raise_if_cancelled(cancel: Any) -> None:
    """Check an optional token-like object; raise canonical ``CallCancelled``.

    ``None`` is a no-op so legacy callers keep their historical behaviour
    with zero overhead beyond one ``is None`` test.
    """
    if cancel is None:
        return
    raiser = getattr(cancel, "raise_if_cancelled", None)
    if callable(raiser):
        raiser()
        # A duck-typed raiser that failed to raise: fall back to the flag.
        if cancel_requested(cancel):
            _raise_call_cancelled_clean("call cancelled", "cancelled")
        return
    if cancel_requested(cancel):
        reason = getattr(cancel, "reason", "")
        bounded = _bound_reason(reason)
        _raise_call_cancelled_clean(f"call cancelled: {bounded}", bounded)


__all__ = [
    "CancelToken",
    "cancel_requested",
    "clean_cancellation_boundary",
    "raise_if_cancelled",
    "sanitize_call_cancelled",
]
