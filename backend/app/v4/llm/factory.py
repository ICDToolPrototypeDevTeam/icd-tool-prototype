# -*- coding: utf-8 -*-
"""LLM factory: provider-agnostic LLM client creation."""

from __future__ import annotations

import os
from typing import Any, Protocol, TypedDict

from app.model_registry import ClientBinding, LEGACY_DEFAULT_MODELS
from app.runtime_context import current_runtime
from app.v4.llm.thinking import thinking_enabled


# 截断自适应重试的 max_tokens 上限（各模型的 max output 防止无限倍增）
MAX_TOKEN_CAP = 16384

# 各 provider 的默认模型名（.env 未配置对应 *_MODEL 时生效）。
# 运行时模型设置页也复用该表，避免两处 fallback 漂移。
# 旧标识缺省值统一来自中立注册表，兼容旧调法不变。
DEFAULT_MODELS = dict(LEGACY_DEFAULT_MODELS)


class _ChatResponseRequired(TypedDict):
    content: str
    usage: dict
    finish_reason: str
    reasoning_content: str
    streamed: bool


class ChatResponse(_ChatResponseRequired, total=False):
    """Five legacy fields stay required; provenance is additive both here and at runtime.

    Successful provider transport responses include both optional fields:
    ``returned_model`` is the unique non-empty model name declared by the
    provider's top-level response/chunks (``None`` when absent, invalid,
    ambiguous, or locally mocked), and ``returned_model_conflict`` is true
    only when distinct valid declarations disagree. They are never populated
    from the requested/configured model, binding, or usage-instance tag.
    """

    returned_model: str | None
    returned_model_conflict: bool


class LLMClient(Protocol):
    """Unified LLM call interface. All providers implement this."""

    def chat(self, messages: list[dict], cancel: Any = None, **kwargs: Any) -> ChatResponse:
        """Send messages and return content + usage info.

        ``cancel`` is an optional reserved keyword for the F3-03 cooperative
        cancellation token; F3-01 implementations accept and ignore it.
        """
        ...


def use_mock_llm() -> bool:
    """当前任务是否 mock：优先读线程内绑定的运行上下文，未绑定则回落 env。

    回落分支即 CLI / 测试路径（不绑定上下文），行为与改动前完全一致。
    """
    ctx = current_runtime()
    if ctx is not None and ctx.use_mock_llm is not None:
        return ctx.use_mock_llm
    return os.getenv("USE_MOCK_LLM", "0") == "1"


def llm_timeout_seconds() -> int:
    """单次请求超时（秒）：env LLM_TIMEOUT 供内网慢网关调大，未配置/非法值回落 120（历史行为）。"""
    try:
        value = int(os.getenv("LLM_TIMEOUT") or "120")
    except ValueError:
        return 120
    return value if value > 0 else 120


def _env_float(name: str, default: float) -> float:
    """读取正浮点 env；未配置/非法/小于等于 0 时回落 default。"""
    try:
        value = float(os.getenv(name) or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def llm_stream_for(provider: str) -> bool:
    """是否对该 provider 启用 SSE 流式。

    ``LLM_STREAM_PROVIDERS`` 非空时按白名单覆盖；否则读全局 ``LLM_STREAM``。
    默认关闭，只有服务器探测确认网关增量流式后才打开。
    """
    raw = (os.getenv("LLM_STREAM_PROVIDERS") or "").strip()
    if raw:
        allowed = {p.strip().lower() for p in raw.split(",") if p.strip()}
        return provider.lower() in allowed
    return (os.getenv("LLM_STREAM") or "0").strip().lower() in {"1", "true", "yes", "on"}


def llm_total_budget_seconds() -> float:
    """单次模型调用总预算（秒），覆盖传输重试与截断翻倍。"""
    return _env_float("LLM_TOTAL_BUDGET", 900.0)


def llm_stream_read_timeout_seconds() -> float:
    """流式首包 / 块间读超时（秒），不是整次生成的总时长。"""
    return _env_float("LLM_STREAM_READ_TIMEOUT", 120.0)


def llm_connect_timeout_seconds() -> float:
    """HTTP 连接超时（秒），流式与非流式共用。"""
    return _env_float("LLM_CONNECT_TIMEOUT", 5.0)


def _build_bound_client(binding: ClientBinding) -> LLMClient:
    """Instantiate the client described by a process-local registry binding.

    The stable instance id becomes ``PROVIDER`` so token usage and stream
    selection are attributed per configured instance, not merely per vendor.
    Credentials/URL only flow into the client instance; errors never echo them.
    """
    from app.v4.llm.compatible_client import AuthenticationError, CompatibleClient

    adapter = getattr(binding, "adapter", None)
    instance_id = getattr(binding, "model_id", None) or getattr(binding, "id", None)
    api_key = getattr(binding, "api_key", "") or ""
    base_url = getattr(binding, "base_url", "") or ""
    model = getattr(binding, "model", "") or ""
    thinking = bool(getattr(binding, "thinking", False))
    if not api_key.strip():
        raise AuthenticationError(
            f"API key is not configured for model {instance_id!r}. "
            "Check the local model registry configuration or set USE_MOCK_LLM=1 for offline development."
        )

    default_timeout = llm_timeout_seconds()
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "default_timeout": default_timeout,
        "thinking": thinking,
        "provider": instance_id,
    }
    if adapter == "deepseek":
        from app.v4.llm.deepseek_client import DeepSeekClient
        return DeepSeekClient(**kwargs)
    if adapter == "qwen":
        from app.v4.llm.qwen_client import QwenClient
        return QwenClient(**kwargs)
    if adapter == "minimax":
        from app.v4.llm.minimax_client import MiniMaxClient
        return MiniMaxClient(**kwargs)
    if adapter == "compatible":
        return CompatibleClient(**kwargs)
    raise ValueError(
        f"Unknown model adapter: {adapter!r}, available: deepseek, minimax, qwen, compatible"
    )


def get_llm(provider: str = "deepseek", *, binding: ClientBinding | None = None) -> LLMClient:
    """Create an LLM client by provider name or resolved registry binding.

    Legacy call ``get_llm("deepseek")`` keeps the original env-driven client
    construction for deepseek/minimax/qwen. Passing ``binding=`` builds the
    configured instance (including the standard ``compatible`` adapter) and
    tags usage with the instance id. USE_MOCK_LLM=1 overrides both paths and
    returns MockLLMClient.
    """
    if use_mock_llm():
        from app.v4.llm.mock_llm import MockLLMClient
        return MockLLMClient()

    if binding is not None:
        return _build_bound_client(binding)

    default_timeout = llm_timeout_seconds()

    if provider == "deepseek":
        from app.v4.llm.deepseek_client import DeepSeekClient
        api_key = os.getenv("DEEPSEEK_API_KEY", "")
        if not api_key:
            raise ValueError(
                "DEEPSEEK_API_KEY not set. Check your .env file "
                "or set USE_MOCK_LLM=1 for offline development."
            )
        return DeepSeekClient(
            api_key=api_key,
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            model=os.getenv("DEEPSEEK_MODEL", DEFAULT_MODELS["deepseek"]),
            default_timeout=default_timeout,
            thinking=thinking_enabled("deepseek"),
        )

    if provider == "qwen":
        from app.v4.llm.qwen_client import QwenClient
        api_key = os.getenv("QWEN_API_KEY", "")
        if not api_key:
            raise ValueError(
                "QWEN_API_KEY not set. Check your .env file "
                "or set USE_MOCK_LLM=1 for offline development."
            )
        return QwenClient(
            api_key=api_key,
            base_url=os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            model=os.getenv("QWEN_MODEL", DEFAULT_MODELS["qwen"]),
            default_timeout=default_timeout,
            thinking=thinking_enabled("qwen"),
        )

    if provider == "minimax":
        from app.v4.llm.minimax_client import MiniMaxClient
        api_key = os.getenv("MINIMAX_API_KEY", "")
        if not api_key:
            raise ValueError(
                "MINIMAX_API_KEY not set. Check your .env file "
                "or set USE_MOCK_LLM=1 for offline development."
            )
        return MiniMaxClient(
            api_key=api_key,
            base_url=os.getenv("MINIMAX_BASE_URL", "https://api.minimax.chat"),
            model=os.getenv("MINIMAX_MODEL", DEFAULT_MODELS["minimax"]),
            default_timeout=default_timeout,
            thinking=thinking_enabled("minimax"),
        )

    raise ValueError(
        f"Unknown provider: {provider!r}, available: deepseek, minimax, qwen"
    )
