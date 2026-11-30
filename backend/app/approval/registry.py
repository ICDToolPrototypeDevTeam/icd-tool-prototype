# -*- coding: utf-8 -*-
"""变更操作注册表。

审批核心只认识本注册表，不认识具体业务对象。新增一类可审批操作时，在所属
业务模块里实现 ``OperationSpec`` 并注册即可，无需修改状态机。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable


class OperationError(Exception):
    """操作校验 / 执行失败；``detail`` 直接作为接口错误文案。"""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class StaleTargetError(OperationError):
    """目标在提交后、审批前（或生效后、撤销前）已被其他操作改动。"""

    def __init__(self, detail: str = '目标对象在审批期间已被修改，请撤回后重新提交') -> None:
        super().__init__(detail, status_code=409)


@dataclass(frozen=True)
class ValidatedOperation:
    """提交阶段完成校验后的规范化结果，直接落 ChangeRequest。"""

    target_type: str
    target_id: str | None
    target_label: str | None
    payload: dict[str, Any]
    before: dict[str, Any] | None
    summary: str
    revertible: bool = True
    base_version: int | None = None
    dedupe_key: str | None = None


@dataclass(frozen=True)
class OperationSpec:
    op_type: str
    label: str
    module: str
    # validate(target_id, payload, actor) -> ValidatedOperation
    validate: Callable[[str | None, dict[str, Any], Any], Awaitable[ValidatedOperation]]
    # apply(record, actor) -> result dict，其中 version 为该对象执行后的版本号
    apply: Callable[[Any, Any], Awaitable[dict[str, Any]]]
    # revert(record, actor) -> result dict；None 表示不可撤销
    revert: Callable[[Any, Any], Awaitable[dict[str, Any]]] | None = None
    # get_version(target_id) -> int | None，用于乐观锁比对
    get_version: Callable[[str], Awaitable[int | None]] | None = None


_REGISTRY: dict[str, OperationSpec] = {}


def register(spec: OperationSpec) -> None:
    if spec.op_type in _REGISTRY:
        raise RuntimeError(f'操作类型重复注册：{spec.op_type}')
    _REGISTRY[spec.op_type] = spec


def get_operation(op_type: str) -> OperationSpec:
    try:
        return _REGISTRY[op_type]
    except KeyError:
        raise OperationError(f'不支持的操作类型：{op_type}', status_code=400) from None


def operation_label(op_type: str) -> str:
    spec = _REGISTRY.get(op_type)
    return spec.label if spec is not None else op_type


def registered_operations() -> dict[str, OperationSpec]:
    return dict(_REGISTRY)
