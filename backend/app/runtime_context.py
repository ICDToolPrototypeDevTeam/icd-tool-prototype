# -*- coding: utf-8 -*-
"""运行时上下文（thread-local）：让前端传入的运行参数按「任务」生效，而非按进程。

背景：``USE_MOCK_LLM`` 原由 runner 直接写入 ``os.environ``，而它是进程级状态
——两个任务重叠时，后提交者会改写先提交者的 mock 模式，两边的判定、日志头与
结果页警告都会失真（I-2）。本模块提供与 :mod:`app.job_log` 同范式的线程局部
绑定：任务在自己的线程内绑定参数，LLM 工厂按当前线程读取；进程 env 只作为
「未绑定时的回落」，因此 CLI / 测试路径行为完全不变。

F3-02：上下文额外携带不可变的 :class:`~app.model_snapshot.TaskModelSnapshot`
（``model_snapshot``）。任务执行开始时由 runner / CLI 构造一次并绑定；快照
是冻结值对象，之后注册表重载或运行时设置保存只影响新任务的新快照，不会
修改已绑定的旧对象，也不需要也不允许改写进程环境变量来传参。

线程池注意：池内工作线程不继承 thread-local，提交方必须用
:func:`bind_thread_context` 包装（同时带上 job 日志归属与运行上下文，快照
随上下文原样传递）。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional

from app.job_log import bind_current_job

if TYPE_CHECKING:  # pragma: no cover - typing only (avoids eager imports)
    from app.model_snapshot import TaskModelSnapshot


@dataclass(frozen=True)
class RuntimeContext:
    """一次任务运行的参数快照；``None`` 字段 = 未指定，回落到进程 env。"""

    use_mock_llm: Optional[bool] = None
    #: 本任务冻结的模型快照（F3-02）。``None`` = 旧路径尚未附加快照。
    model_snapshot: Optional["TaskModelSnapshot"] = None


_local = threading.local()


def current_runtime() -> Optional[RuntimeContext]:
    """当前线程绑定的运行上下文；未绑定返回 ``None``（调用方据此回落 env）。"""
    return getattr(_local, 'context', None)


def current_model_snapshot() -> Optional["TaskModelSnapshot"]:
    """当前线程绑定上下文中的任务模型快照；未绑定或旧路径返回 ``None``。"""
    context = current_runtime()
    return None if context is None else context.model_snapshot


def bind_runtime(context: RuntimeContext) -> Optional[RuntimeContext]:
    """绑定当前线程的运行上下文；返回上一层绑定，供 :func:`restore_runtime`。"""
    prev = current_runtime()
    _local.context = context
    return prev


def restore_runtime(prev: Optional[RuntimeContext]) -> None:
    _local.context = prev


def bind_model_snapshot(snapshot: "TaskModelSnapshot") -> Optional[RuntimeContext]:
    """为当前线程绑定一个**新的**携带 ``snapshot`` 的运行上下文。

    返回上一层绑定供 :func:`restore_runtime`。旧上下文对象不会被修改（frozen
    值对象），``use_mock_llm`` 原样复制；不触碰进程环境变量。
    """
    current = current_runtime()
    use_mock_llm = None if current is None else current.use_mock_llm
    return bind_runtime(RuntimeContext(use_mock_llm=use_mock_llm, model_snapshot=snapshot))


def bind_thread_context(fn: Callable) -> Callable:
    """把 ``fn`` 包成「在提交方的 job 归属 + 运行上下文内执行」，供线程池提交。

    池内工作线程既不继承 job 归属也不继承运行上下文，两者都必须在**提交瞬间**
    捕获并在池内重绑；否则池内的 LLM 客户端会按进程 env 构造，mock 判定串台。
    无任何绑定时原样返回 ``fn``（CLI 路径零开销）。
    """
    job_bound = bind_current_job(fn)
    context = current_runtime()
    if context is None:
        return job_bound

    def _wrapped(*args, **kwargs):
        prev = bind_runtime(context)
        try:
            return job_bound(*args, **kwargs)
        finally:
            restore_runtime(prev)

    return _wrapped
