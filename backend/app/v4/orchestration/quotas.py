# -*- coding: utf-8 -*-
"""Whole-group atomic quota accounting for in-flight judge calls (stdlib only).

The quota manager knows nothing about HTTP, threads or clocks.  It simply
tracks how many calls are currently in flight globally and per model, and
grants a whole candidate group atomically: either every provider of the
group is reserved at once or nothing is reserved.

Admission fairness (FIFO ordering of waiting cases) is implemented by the
scheduler; this class only answers "can this entire group be granted now?".
"""
from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Mapping


def _validate_limit(value: object, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive integer or None")
    if value < 1:
        raise ValueError(f"{name} must be >= 1")
    return value


class QuotaManager:
    """Thread-safe global + per-model in-flight call accounting."""

    def __init__(self, global_limit: int, per_model: Mapping[str, int | None] | None) -> None:
        if isinstance(global_limit, bool) or not isinstance(global_limit, int):
            raise ValueError("global_limit must be a positive integer")
        if global_limit < 1:
            raise ValueError("global_limit must be >= 1")
        if per_model is None:
            per_model = {}
        if not isinstance(per_model, Mapping):
            raise ValueError("per_model must be a mapping of provider -> positive int or None")
        normalized: dict[str, int | None] = {}
        for provider, limit in per_model.items():
            if not isinstance(provider, str) or not provider.strip():
                raise ValueError("per_model keys must be non-empty provider names")
            normalized[provider] = _validate_limit(limit, f"per_model[{provider!r}]")
        self._global_limit = global_limit
        self._per_model = normalized
        self._lock = threading.Lock()
        self._used_global = 0
        self._used_by_model: Counter[str] = Counter()

    # ------------------------------------------------------------------
    @property
    def global_limit(self) -> int:
        return self._global_limit

    def per_model_limit(self, provider: str) -> int | None:
        return self._per_model.get(provider)

    @property
    def used(self) -> int:
        with self._lock:
            return self._used_global

    def used_for(self, provider: str) -> int:
        with self._lock:
            return int(self._used_by_model.get(provider, 0))

    # ------------------------------------------------------------------
    def _validate_group(self, candidates: tuple[str, ...]) -> Counter[str]:
        if isinstance(candidates, (str, bytes)) or not isinstance(candidates, (tuple, list)):
            raise ValueError("candidates must be a non-empty sequence of provider names")
        if not candidates:
            raise ValueError("candidates must not be empty")
        counts: Counter[str] = Counter()
        for provider in candidates:
            if not isinstance(provider, str) or not provider.strip():
                raise ValueError("each candidate must be a non-empty provider name")
            counts[provider] += 1
        return counts

    def can_acquire(self, candidates: tuple[str, ...]) -> bool:
        """Pure check: would :meth:`try_acquire` succeed right now?"""
        counts = self._validate_group(candidates)
        with self._lock:
            return self._can_locked(counts, len(candidates))

    def _can_locked(self, counts: Counter[str], total: int) -> bool:
        if self._used_global + total > self._global_limit:
            return False
        for provider, needed in counts.items():
            limit = self._per_model.get(provider)
            if limit is not None and self._used_by_model.get(provider, 0) + needed > limit:
                return False
        return True

    def try_acquire(self, candidates: tuple[str, ...]) -> bool:
        """Atomically reserve one slot for every entry of ``candidates``.

        Returns ``True`` only when the whole group was reserved; on ``False``
        no counter has been modified.
        """
        counts = self._validate_group(candidates)
        total = len(candidates)
        with self._lock:
            if not self._can_locked(counts, total):
                return False
            self._used_global += total
            for provider, needed in counts.items():
                self._used_by_model[provider] += needed
            return True

    def release_one(self, provider: str) -> None:
        """Release one in-flight slot for ``provider``.

        Over-release (releasing something that is not held) raises
        ``ValueError`` and leaves counters untouched; counters never go below
        zero.  The scheduler guards each call slot so its release is
        idempotent.
        """
        if not isinstance(provider, str) or not provider.strip():
            raise ValueError("provider must be a non-empty string")
        with self._lock:
            held = self._used_by_model.get(provider, 0)
            if held <= 0 or self._used_global <= 0:
                raise ValueError(f"cannot release quota for {provider!r}: no slot is held")
            if held == 1:
                del self._used_by_model[provider]
            else:
                self._used_by_model[provider] = held - 1
            self._used_global -= 1

    def snapshot(self) -> dict[str, object]:
        """Small JSON-friendly diagnostic view (never contains secrets)."""
        with self._lock:
            return {
                "global_limit": self._global_limit,
                "used": self._used_global,
                "used_by_model": {k: v for k, v in sorted(self._used_by_model.items()) if v},
            }

    def __repr__(self) -> str:  # pragma: no cover — diagnostic
        return f"QuotaManager(global_limit={self._global_limit}, used={self.used})"


__all__ = ["QuotaManager"]
