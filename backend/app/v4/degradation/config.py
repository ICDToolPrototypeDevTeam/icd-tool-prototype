# -*- coding: utf-8 -*-
"""Degradation configuration: timeouts, circuit breaker, review caps."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Mapping

#: ``DEGRADATION_EXTRA_WAIT`` 的代码缺省与非法值回落（F3-02；spec §4.3）。
EXTRA_WAIT_DEFAULT: float = 240.0


def _source(env: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """Return the env mapping to read; ``None`` = process environment."""
    return os.environ if env is None else env


def _positive_int(name: str, default: str, env: Mapping[str, Any] | None = None) -> int:
    """读取正整数 env；未配置/非法/小于 1 时回落 default，避免 0 并发死锁。"""
    try:
        value = int(_source(env).get(name, default))
    except (TypeError, ValueError):
        value = int(default)
    return max(1, value)


def _positive_float(name: str, default: float, env: Mapping[str, Any] | None = None) -> float:
    """读取正浮点 env；未配置/非法/小于等于 0 时回落 default。"""
    try:
        value = float(_source(env).get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return value if value > 0 else default


def _positive_int_default(name: str, default: int, env: Mapping[str, Any] | None = None) -> int:
    """读取正整数 env；非法或小于等于 0 时回落 default（阈值类配置）。"""
    try:
        value = int(_source(env).get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _non_negative_float(name: str, default: float, env: Mapping[str, Any] | None = None) -> float:
    """读取非负浮点 env；未配置/非法/小于 0 时回落 default（0 合法）。"""
    try:
        value = float(_source(env).get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def _non_negative_int(name: str, default: int, env: Mapping[str, Any] | None = None) -> int:
    """读取非负整数 env；未配置/非法/小于 0 时回落 default（0 合法）。"""
    try:
        value = int(_source(env).get(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def parse_extra_wait(raw: Any, default: float = EXTRA_WAIT_DEFAULT) -> float:
    """Parse ``DEGRADATION_EXTRA_WAIT`` with an isolated, testable rule.

    Missing/``None``/non-numeric/non-finite/negative values fall back to
    ``default`` (240.0). ``"0"`` is valid and means "no extra wait after two
    successes"; positive finite numbers are honoured. The result is always a
    finite non-negative float (``-0.0`` is normalised to ``0.0``).
    """
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return default
        try:
            value = float(text)
        except ValueError:
            return default
    else:
        return default
    if not math.isfinite(value) or value < 0:
        return default
    return 0.0 if value == 0 else value


@dataclass
class DegradationConfig:
    """All thresholds have sane defaults; every value is overridable via env."""

    case_total_timeout: float = 300.0       # seconds, extreme fallback ceiling
    extra_wait: float = EXTRA_WAIT_DEFAULT  # extra wait for third provider after t2 (F3-02: 240)
    drain_budget: float = 300.0            # total wait for late (timed-out) judgments
    # 旧的每任务 LLM 提交闸门：仅服务无冻结快照的旧 Step 4 路径（超时占位后
    # drain 补回，10 × 3 个 provider = 30 再留 10 余量）。新的冻结快照路径
    # （step4.run_fast_judge_stage）任务内容量由 分发窗口 × 候选数 推导，且
    # 槽位/租约随该案所有候选调用结算释放，不再使用本值。
    drain_max_workers: int = 40            # background thread pool size for drained tasks
    drain_max_tasks: int = 60              # max timed-out tasks kept for draining; excess cancelled
    max_inflight: int = 40                 # legacy per-task submission gate (old drain path)
    # 反向管线任务内并行度（inline / CLI / 回滚路径）。Celery 模式下由 ADR-012
    # 的全局每模型预算动态分配；同一任务同一时刻只处于一个阶段。
    case_concurrency: int = 1              # Step 4 / 5 / 5.5 / 5.6 同时处理的 case 数
    label_concurrency: int = 1             # Step 2 同时标注的 HLR 数
    # 模型服务端「每模型并发上限」的署名声明的值（默认 50）。只用于启动自检：
    # ICD_WORKER_CONCURRENCY × max(case, label) 超过它时打警告，不做运行时限流。
    llm_per_model_limit: int = 50
    consecutive_fail_threshold: int = 3     # N consecutive failures → unhealthy
    unhealthy_ttl: float = 300.0            # seconds, auto-recovery TTL
    # 单次模型调用总预算（秒）：覆盖传输重试 + 截断翻倍；也是 worker 的硬截止
    # 时间上限。默认 900 = CASE_TIMEOUT 300 + EXTRA_WAIT 240 + DRAIN 300 + 余量。
    total_budget: float = 900.0
    timeout_fail_threshold: int = 5         # N consecutive timeouts → unhealthy
    max_unhealthy_ttl: float = 600.0        # exponential cooldown cap (seconds)
    stream_read_timeout: float = 120.0      # SSE first-chunk / inter-chunk read timeout (seconds)
    stream_connect_timeout: float = 5.0     # TCP connect timeout for streaming
    # 5 星体系（ADR-004）：star cap 上限 1-5。0/1/2 存活时硬上限分别 1/1/2。
    # 3 存活时不限制（用户确认不加 confidence cap）。
    zero_provider_star_cap: int = 1          # max stars when 0 providers alive
    zero_provider_agreement: str = "no_consensus"
    single_provider_star_cap: int = 1        # max stars when 1 provider alive
    single_provider_agreement: str = "single_source"
    two_provider_star_cap: int = 2           # max stars when 2 providers alive

    @classmethod
    def from_env(cls, env: Mapping[str, Any] | None = None) -> DegradationConfig:
        """Build config from ``env`` mapping (default: process environment).

        Passing an explicit mapping never reads or mutates ``os.environ``,
        which lets task snapshots and tests resolve values in isolation.
        """
        source = _source(env)
        return cls(
            case_total_timeout=_positive_float(
                "DEGRADATION_CASE_TIMEOUT", 300.0, source
            ),
            extra_wait=parse_extra_wait(
                source.get("DEGRADATION_EXTRA_WAIT"), EXTRA_WAIT_DEFAULT
            ),
            drain_budget=_non_negative_float(
                "DEGRADATION_DRAIN_BUDGET", 300.0, source
            ),
            drain_max_workers=_positive_int_default(
                "DEGRADATION_DRAIN_WORKERS", 40, source
            ),
            drain_max_tasks=_non_negative_int(
                "DEGRADATION_DRAIN_MAX_TASKS", 60, source
            ),
            max_inflight=_positive_int_default(
                "DEGRADATION_MAX_INFLIGHT", 40, source
            ),
            case_concurrency=_positive_int("REVERSE_CASE_CONCURRENCY", "1", source),
            label_concurrency=_positive_int("REVERSE_LABEL_CONCURRENCY", "1", source),
            llm_per_model_limit=_positive_int("LLM_PER_MODEL_LIMIT", "50", source),
            consecutive_fail_threshold=_positive_int_default(
                "DEGRADATION_CONSECUTIVE_FAILURES", 3, source
            ),
            unhealthy_ttl=_positive_float(
                "DEGRADATION_UNHEALTHY_TTL", 300.0, source
            ),
            total_budget=_positive_float("LLM_TOTAL_BUDGET", 900.0, source),
            timeout_fail_threshold=_positive_int_default(
                "DEGRADATION_TIMEOUT_FAILURES", 5, source
            ),
            max_unhealthy_ttl=_positive_float(
                "DEGRADATION_MAX_UNHEALTHY_TTL", 600.0, source
            ),
            stream_read_timeout=_positive_float(
                "LLM_STREAM_READ_TIMEOUT", 120.0, source
            ),
            stream_connect_timeout=_positive_float(
                "LLM_CONNECT_TIMEOUT", 5.0, source
            ),
        )
