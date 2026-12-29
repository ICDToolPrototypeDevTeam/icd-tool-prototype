# -*- coding: utf-8 -*-
"""最速三模型竞速策略值对象（F3-02，纯标准库）。

``RacePolicy`` 是任务快照中的不可变策略值：目标成功人数、两人成功后对第三
名的额外宽限、案例硬截止与任务总预算。它只保存数值，不读取环境变量，也不
依赖任何 V4 模块；后续 F3-03 的 ``contracts`` 直接重导出本类，避免出现两份
策略定义。环境变量到策略值的映射由 :meth:`RacePolicy.from_degradation_config`
适配完成（``DegradationConfig`` 仍负责解析 ``DEGRADATION_*`` 与 ``LLM_*``）。
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: 默认额外等待（秒）：与 ``DegradationConfig.extra_wait`` 的代码缺省一致。
DEFAULT_TARGET_SUCCESSES = 3
DEFAULT_EXTRA_WAIT_SECONDS = 240.0
DEFAULT_CASE_TIMEOUT_SECONDS = 300.0
DEFAULT_TOTAL_BUDGET_SECONDS = 900.0

_FIELDS = (
    "target_successes",
    "extra_wait_seconds",
    "case_timeout_seconds",
    "total_budget_seconds",
)


def _require_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _require_float(value: Any, field: str, *, strictly_positive: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{field} must be finite")
    if strictly_positive:
        if number <= 0:
            raise ValueError(f"{field} must be greater than 0")
    elif number < 0:
        raise ValueError(f"{field} must not be negative")
    # Normalise -0.0 to 0.0 for stable hashing/serialization.
    return 0.0 if number == 0 else number


@dataclass(frozen=True, slots=True)
class RacePolicy:
    """Frozen, validated racing policy carried by a :class:`TaskModelSnapshot`.

    Validation (all invalid values raise ``ValueError``):

    - ``target_successes``: integer >= 1 (``bool`` is rejected).
    - ``extra_wait_seconds``: finite number >= 0; ``0`` is valid and means
      "do not wait for a third result after two successes".
    - ``case_timeout_seconds`` / ``total_budget_seconds``: finite numbers > 0.

    Numeric timeout values are normalised to ``float``.
    """

    target_successes: int = DEFAULT_TARGET_SUCCESSES
    extra_wait_seconds: float = DEFAULT_EXTRA_WAIT_SECONDS
    case_timeout_seconds: float = DEFAULT_CASE_TIMEOUT_SECONDS
    total_budget_seconds: float = DEFAULT_TOTAL_BUDGET_SECONDS

    def __post_init__(self) -> None:
        target = _require_int(self.target_successes, "target_successes")
        if target < 1:
            raise ValueError("target_successes must be >= 1")
        extra_wait = _require_float(
            self.extra_wait_seconds, "extra_wait_seconds", strictly_positive=False
        )
        case_timeout = _require_float(
            self.case_timeout_seconds, "case_timeout_seconds", strictly_positive=True
        )
        total_budget = _require_float(
            self.total_budget_seconds, "total_budget_seconds", strictly_positive=True
        )
        object.__setattr__(self, "extra_wait_seconds", extra_wait)
        object.__setattr__(self, "case_timeout_seconds", case_timeout)
        object.__setattr__(self, "total_budget_seconds", total_budget)

    @classmethod
    def from_degradation_config(
        cls,
        config: Any,
        *,
        target_successes: int = DEFAULT_TARGET_SUCCESSES,
    ) -> "RacePolicy":
        """Adapt a ``DegradationConfig``-like object into an immutable policy.

        Reads ``extra_wait``, ``case_total_timeout`` and ``total_budget`` and
        validates them through this class. The policy does not keep a reference
        to the (mutable) config object, so later changes to it cannot affect a
        frozen snapshot.
        """
        try:
            extra_wait = getattr(config, "extra_wait")
            case_timeout = getattr(config, "case_total_timeout")
            total_budget = getattr(config, "total_budget")
        except AttributeError as exc:
            raise ValueError(
                "degradation config must expose extra_wait, case_total_timeout and total_budget"
            ) from None
        return cls(
            target_successes=target_successes,
            extra_wait_seconds=extra_wait,
            case_timeout_seconds=case_timeout,
            total_budget_seconds=total_budget,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a fresh JSON-serializable public dictionary."""
        return {
            "target_successes": self.target_successes,
            "extra_wait_seconds": self.extra_wait_seconds,
            "case_timeout_seconds": self.case_timeout_seconds,
            "total_budget_seconds": self.total_budget_seconds,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RacePolicy":
        """Strict inverse of :meth:`to_dict` (all four keys required, no extras)."""
        if not isinstance(data, Mapping):
            raise ValueError("race policy must be a mapping")
        keys = set(data.keys())
        expected = set(_FIELDS)
        missing = sorted(expected - keys)
        extra = sorted(str(key) for key in keys - expected)
        if missing:
            raise ValueError(f"race policy missing fields: {', '.join(missing)}")
        if extra:
            raise ValueError(f"race policy has unknown fields: {', '.join(extra)}")
        return cls(**{field: data[field] for field in _FIELDS})


__all__ = [
    "DEFAULT_CASE_TIMEOUT_SECONDS",
    "DEFAULT_EXTRA_WAIT_SECONDS",
    "DEFAULT_TARGET_SUCCESSES",
    "DEFAULT_TOTAL_BUDGET_SECONDS",
    "RacePolicy",
]
