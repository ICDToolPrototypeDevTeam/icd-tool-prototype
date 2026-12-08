# -*- coding: utf-8 -*-
"""Generic bounded, order-preserving parallel execution for the V4 pipeline.

只负责把一批互相独立的条目分给 N 个线程执行并保持输入顺序，不涉及降级、
熔断或 provider 健康状态；降级专用的后台线程池与背压信号量仍在
``app.v4.degradation.concurrency``。
"""

from __future__ import annotations

import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, TypeVar

from app.job_manager import JobCancelled, raise_if_cancelled
from app.runtime_context import bind_thread_context

T = TypeVar("T")
R = TypeVar("R")
_MISSING = object()


@dataclass(frozen=True)
class DynamicConcurrency:
    """ADR-012：运行中可伸缩的 case 并发配置。

    - ``limit_provider``：返回本任务当前允许的在飞 case 数（全局公平分配）；
    - ``max_workers``：线程池上限（单任务额度上限，例如 10）；
    - ``acquire_lease`` / ``release_lease``：全局硬闸（在飞 case 租约），可选。
    """

    limit_provider: Callable[[], int]
    max_workers: int
    acquire_lease: Optional[Callable[[], Optional[str]]] = None
    release_lease: Optional[Callable[[str], None]] = None


def run_parallel_ordered(
    items: Sequence[T],
    fn: Callable[[T], R],
    *,
    max_workers: int,
    thread_name_prefix: str = "reverse-parallel",
    serial_delay: float = 0.0,
    on_result: Optional[Callable[[int, T, R], None]] = None,
    limit_provider: Optional[Callable[[], int]] = None,
    limit_refresh_s: float = 1.0,
    acquire_lease: Optional[Callable[[], Optional[str]]] = None,
    release_lease: Optional[Callable[[str], None]] = None,
) -> list[R]:
    """Run ``fn`` over ``items`` with bounded concurrency, preserving input order.

    ``max_workers <= 1`` 且未启用动态额度时走原串行路径：逐项取消检查 +
    可选的 ``serial_delay``，保证单测、CLI 和未开启并行的部署与改动前一致。

    静态并行路径：
    - 固定窗口提交（最多 ``max_workers`` 个 future 在飞），不一次性提交全部；
    - 每个 future 都经 ``bind_thread_context`` 包装，池线程仍归属当前 job；
    - 结果按输入下标写入，完成顺序不影响返回顺序；
    - 主线程在每次提交前检查取消；任一任务抛出 ``JobCancelled`` 或普通异常时，
      取消尚未开始的 future 并原样抛出（不吞异常）。

    动态并行路径（ADR-012，``limit_provider`` 非空）：
    - ``max_workers`` 是线程池上限，实际窗口每轮从 ``limit_provider`` 读取；
    - 额度变大立即补提交，额度变小停止提交新 case、在飞 case 自然跑完；
    - ``wait`` 最多 ``limit_refresh_s`` 秒醒一次，保证运行中能感知额度变化；
    - ``acquire_lease`` / ``release_lease`` 是全局硬闸：每个 case 提交前占用一个
      名额，future 完成（含取消/异常）时释放；拿不到名额时等待后重试。
    """
    total = len(items)
    if total == 0:
        return []

    if acquire_lease is not None and release_lease is None:
        raise ValueError("release_lease is required when acquire_lease is set")

    workers = max(1, int(max_workers))
    dynamic = limit_provider is not None

    if not dynamic and acquire_lease is None and (workers == 1 or total == 1):
        results: list[R] = []
        for idx, item in enumerate(items):
            raise_if_cancelled()
            result = fn(item)
            results.append(result)
            if on_result is not None:
                on_result(idx, item, result)
            if serial_delay and idx < total - 1:
                time.sleep(serial_delay)
        return results

    def _release_quietly(lease: Optional[str]) -> None:
        if lease is None or release_lease is None:
            return
        try:
            release_lease(lease)
        except Exception:  # noqa: BLE001 — 释放失败交给 TTL 回收，不影响结果
            pass

    slots: list[object] = [_MISSING] * total
    futures: dict[Future, tuple[int, T]] = {}
    next_idx = 0
    aborted = False
    current_limit = workers
    executor = ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix=thread_name_prefix,
    )
    try:
        while next_idx < total or futures:
            raise_if_cancelled()
            if dynamic:
                try:
                    current_limit = max(1, int(limit_provider()))
                except Exception:  # noqa: BLE001 — 读取失败沿用上一轮额度
                    current_limit = max(1, current_limit)
                current_limit = min(workers, current_limit)
            else:
                current_limit = workers

            while next_idx < total and len(futures) < current_limit:
                raise_if_cancelled()
                item = items[next_idx]
                lease: Optional[str] = None
                if acquire_lease is not None:
                    lease = acquire_lease()
                    if not lease:
                        break
                try:
                    future = executor.submit(bind_thread_context(fn), item)
                except Exception:
                    _release_quietly(lease)
                    raise
                futures[future] = (next_idx, item)
                if lease is not None:
                    future.add_done_callback(
                        lambda _f, _lease=lease: _release_quietly(_lease)
                    )
                next_idx += 1

            if not futures:
                if next_idx >= total:
                    break
                # 所有提交都被全局硬闸挡住：等名额释放后重试（不忙等）。
                time.sleep(min(0.2, max(0.05, limit_refresh_s)))
                continue

            if dynamic:
                done, _ = wait(
                    futures,
                    timeout=max(0.05, limit_refresh_s),
                    return_when=FIRST_COMPLETED,
                )
            else:
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
            for future in done:
                idx, item = futures.pop(future)
                result = future.result()
                slots[idx] = result
                if on_result is not None:
                    on_result(idx, item, result)
    except JobCancelled:
        aborted = True
        raise
    except Exception:
        aborted = True
        raise
    finally:
        # 正常结束时所有 future 都已收完；异常时取消排队任务，运行中的 HTTP
        # 请求无法中断，交给进程退出/降级逻辑处理。排队 future 被取消时
        # done callback 仍会释放其 case 租约。
        executor.shutdown(wait=not aborted, cancel_futures=aborted)

    if any(result is _MISSING for result in slots):
        raise RuntimeError("run_parallel_ordered: missing result for submitted item")
    return slots  # type: ignore[return-value]
