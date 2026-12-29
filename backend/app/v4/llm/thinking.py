# -*- coding: utf-8 -*-
"""各 provider 的思考模式运行时开关（旧环境变量兼容层）。

模型实例的旧/新思考语义统一由 :func:`app.model_registry.resolve_thinking`
决定；本模块只保留旧调用方依赖的环境变量辅助函数 ``thinking_enabled`` 与
缓存变体 ``cache_variant``，行为与改动前一致（读取 ``os.environ``）：

- 旧 ``deepseek / minimax / qwen`` 默认开启（兼容升级前行为）；只有显式的
  关闭值（0/false/no/off）才视为关闭；未配置、空串或非法值一律按开启处理。
- 缓存层只对「关闭」生成 key 变体，开启路径沿用历史 key，保证升级后默认
  配置仍能命中旧缓存。
"""

from __future__ import annotations

import os

from app.model_registry import LEGACY_THINKING_ENV, legacy_thinking_enabled

# 兼容既有导入名；内容与注册表的旧标识环境变量映射一致。
THINKING_ENV = dict(LEGACY_THINKING_ENV)


def thinking_enabled(provider: str) -> bool:
    """该旧 provider 当前是否开启思考；未知 provider / 非法值 → True。

    新模型实例不经过本函数：由 ``model_registry.resolve_thinking`` 按其
    ``thinking_supported`` / ``thinking_default`` 与实例级显式覆盖解析。
    """
    return legacy_thinking_enabled(provider, os.environ)


def cache_variant(provider: str) -> dict[str, str]:
    """缓存 key 的思考模式变体：仅关闭时返回标记，开启时为空。"""
    return {} if thinking_enabled(provider) else {"_thinking": "disabled"}
