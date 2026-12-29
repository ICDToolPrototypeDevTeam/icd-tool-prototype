# -*- coding: utf-8 -*-
"""标准 OpenAI 兼容 Chat Completions 客户端 + 统一错误分类基础。

与三个旧专用客户端不同，本适配器只发送标准请求字段（``model / messages /
temperature``，重试层附加 ``max_tokens`` 与流式 ``stream*`` 开关），绝不发送
DeepSeek / MiniMax / Qwen 的私有思考字段；``thinking`` 仅作为实例元数据保存。

传输通过可注入的 ``transport``（默认 ``requests.post``）完成，测试用本地假
传输即可验证请求结构、重试、错误分类与脱敏，不需要也不应访问外网。

重试语义：
- 既有传输层重试（``streaming.chat_with_retry``）继续负责可重试 HTTP/网络
  错误、截断翻倍与总预算；流式 ``stream_options`` 被 400 拒绝时只去参重试一次。
- 兼容网关偶发瞬时 400：本客户端对每个 ``chat`` 调用额外允许一次同请求重试
  （流式带 ``stream_options`` 时由上述去参重试承担，合计仍只有一次）。
- 取消是协作式的：传入 ``cancel``（:class:`app.v4.orchestration.cancellation.CancelToken`）
  时在发起请求前、传输返回后、重试/截断重试/退避前及流式边界检查信号；取消时
  关闭响应并抛出规范的 ``CallCancelled``，绝不重试、不包装成普通模型错误。
  不传 ``cancel`` 时保持历史行为完全不变。

错误消息脱敏并限长：不包含 API Key、完整 URL 或主机名；不把原始响应体
挂在异常上。``ErrorCategory`` 与 ``CallCancelled`` 统一定义在仅依赖标准库的
``app.v4.orchestration.contracts``，此处导入并重导出同一对象，旧导入路径保持可用。
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import re
from collections.abc import Mapping
from typing import Any, Callable
from urllib.parse import urlsplit

import requests

from app.v4.llm.deadline import Deadline
from app.v4.orchestration.cancellation import raise_if_cancelled, sanitize_call_cancelled
from app.v4.orchestration.contracts import CallCancelled, ErrorCategory

_SAFE_MESSAGE_LIMIT = 240

# ErrorCategory and CallCancelled are canonical stdlib-only definitions from
# app.v4.orchestration.contracts; re-exported here so legacy
# ``from app.v4.llm.compatible_client import ErrorCategory`` keeps returning
# the exact same objects used by the scheduler/ledger.


class LLMClientError(Exception):
    """Base classified model-call failure with sanitised, bounded message."""

    category: ErrorCategory = ErrorCategory.UNKNOWN
    default_error_type: str = "UNKNOWN"

    def __init__(
        self,
        message: str,
        *,
        category: ErrorCategory | None = None,
        error_type: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.category = ErrorCategory(category) if category is not None else type(self).category
        self.error_type = error_type or type(self).default_error_type
        self.status_code = status_code
        self.retryable = retryable


class AuthenticationError(LLMClientError, ValueError):
    """Missing credential or HTTP 401/403: configuration category, never retried."""

    category = ErrorCategory.AUTH_OR_CONFIG
    default_error_type = "AUTH_OR_CONFIG"


class RateLimitError(LLMClientError):
    category = ErrorCategory.RATE_LIMIT
    default_error_type = "RATE_LIMIT"


class LLMTimeoutError(LLMClientError):
    category = ErrorCategory.TIMEOUT
    default_error_type = "TIMEOUT"


class TransportError(LLMClientError):
    category = ErrorCategory.TRANSPORT
    default_error_type = "TRANSPORT"


class InvalidOutputError(LLMClientError):
    category = ErrorCategory.INVALID_OUTPUT
    default_error_type = "INVALID_OUTPUT"


class ProviderError(LLMClientError):
    category = ErrorCategory.PROVIDER_ERROR
    default_error_type = "PROVIDER_ERROR"


class UnknownLLMError(LLMClientError):
    category = ErrorCategory.UNKNOWN
    default_error_type = "UNKNOWN"


class _CompatRetryTransport:
    """Give the compatible adapter at most one transient-HTTP-400 retry per call.

    Streaming requests carrying ``stream_options`` are excluded here because
    ``streaming._stream`` already performs exactly one compatibility retry
    without that option; the shared state prevents a second retry afterwards.
    """

    def __init__(self, inner: Callable[..., Any], state: dict[str, bool], cancel: Any = None) -> None:
        self._inner = inner
        self._state = state
        self._cancel = cancel

    @staticmethod
    def _close_quietly(response: Any) -> None:
        closer = getattr(response, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001 — closing a failed response is best effort
                pass

    def __call__(self, url: str, **kwargs: Any) -> Any:
        raise_if_cancelled(self._cancel)
        response = self._inner(url, **kwargs)
        if getattr(response, "status_code", None) != 400 or self._state["used"]:
            return response
        self._state["used"] = True
        payload = kwargs.get("json")
        if (
            kwargs.get("stream")
            and isinstance(payload, Mapping)
            and "stream_options" in payload
        ):
            # Hand the 400 to streaming._stream, which closes it and retries
            # once without stream_options (the existing compatibility retry).
            # If the token was cancelled meanwhile, close here and never hand
            # the response on as a usable retry input.
            try:
                raise_if_cancelled(self._cancel)
            except BaseException:
                self._close_quietly(response)
                raise
            return response
        # Close the rejected response first, then check cancellation before
        # spending the one allowed retry on a cancelled call.
        self._close_quietly(response)
        raise_if_cancelled(self._cancel)
        return self._inner(url, **kwargs)


#: Exceptions that signal cooperative/scheduler cancellation. Never retried,
#: never wrapped as an ordinary model/provider failure.
CANCELLATION_EXCEPTIONS: tuple[type[BaseException], ...] = (
    CallCancelled,
    asyncio.CancelledError,
    concurrent.futures.CancelledError,
)


def _redact_endpoint_text(text: str, base_url: str) -> str:
    """Remove endpoint URL/path/host variants (any case, with or without port)."""
    raw = (base_url or "").strip()
    if not raw:
        return text
    tokens: list[str] = [raw]
    stripped = raw.rstrip("/")
    if stripped:
        tokens.extend((stripped, stripped + "/"))
    hostname = ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        parts = None
    if parts is not None:
        netloc = parts.netloc
        if netloc:
            tokens.append(netloc)
            if parts.scheme:
                tokens.append(f"{parts.scheme}://{netloc}")
        try:
            hostname = parts.hostname or ""
        except ValueError:
            hostname = ""
        path = parts.path or ""
        if len(path) > 1:
            path_stripped = path.rstrip("/")
            if path_stripped and len(path_stripped) > 1:
                tokens.extend((path_stripped, path_stripped + "/"))
            if len(path) > 1:
                tokens.append(path)
        if parts.query:
            tokens.append(parts.query)
    # Longest first so full URLs disappear before their shorter components.
    for token in sorted({item for item in tokens if item}, key=len, reverse=True):
        text = re.sub(re.escape(token), "<redacted-endpoint>", text, flags=re.IGNORECASE)
    # urllib3 renders endpoints as host='lowercase-host', port=8443; the host may
    # differ in case from config and omit an explicit default port from config.
    text = re.sub(
        r"host\s*=\s*['\"][^'\"]*['\"](?:\s*,\s*port\s*=\s*\d+)?",
        "host=<redacted-host>",
        text,
        flags=re.IGNORECASE,
    )
    if hostname:
        text = re.sub(re.escape(hostname), "<redacted-host>", text, flags=re.IGNORECASE)
    return text


def sanitize_error_message(
    value: Any,
    *,
    api_key: str = "",
    base_url: str = "",
    limit: int = _SAFE_MESSAGE_LIMIT,
) -> str:
    """Redact credentials/endpoints from untrusted error text, then bound its length.

    Redaction happens on the complete text *before* any truncation so a secret
    can never survive as a fragment of an already-sliced upstream message.
    Callers handling raw upstream response bodies should prefer fixed status/
    category messages (see :func:`translate_client_exception`) instead.
    """
    text = value if isinstance(value, str) else str(value)
    key_variants = {item for item in (api_key, api_key.strip() if api_key else "") if item}
    for secret in sorted(key_variants, key=len, reverse=True):
        text = text.replace(secret, "***")
    text = _redact_endpoint_text(text, base_url)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: max(1, limit - 3)].rstrip() + "..."
    return text or "model request failed"


def translate_client_exception(
    exc: Exception,
    *,
    api_key: str = "",
    base_url: str = "",
    provider: str = "",
) -> LLMClientError:
    """Map a transport/stream exception to the stable, redacted taxonomy.

    HTTP and stream-layer failures can carry raw upstream response text
    (``StreamHTTPError`` embeds ``body[:200]`` before this layer sees it); for
    those categories only fixed status/category messages are emitted, never a
    slice of upstream text. Timeout/transport exceptions keep a diagnostic
    message only after full-text credential/endpoint redaction.
    """
    if isinstance(exc, CANCELLATION_EXCEPTIONS):
        # Cooperative/async cancellation is never an ordinary provider error.
        sanitize_call_cancelled(exc)
        raise exc
    if isinstance(exc, LLMClientError):
        return exc
    from app.v4.llm.streaming import StreamAborted, StreamHTTPError, StreamInterrupted

    if isinstance(exc, StreamHTTPError):
        status = int(getattr(exc, "status_code", 0) or 0)
        message = f"model provider returned HTTP {status}" if status else "model provider returned an HTTP error"
        if status in (401, 403):
            return AuthenticationError(message, error_type="AUTH_OR_CONFIG", status_code=status or None)
        if status == 429:
            return RateLimitError(message, error_type="RATE_LIMIT", status_code=status or None)
        return ProviderError(message, error_type="PROVIDER_ERROR", status_code=status or None)
    if isinstance(exc, StreamAborted):
        return LLMTimeoutError("model call exceeded its total time budget", error_type="STREAM_ABORTED")
    if isinstance(exc, StreamInterrupted):
        error_type = getattr(exc, "error_type", "UNKNOWN")
        if error_type == "TIMEOUT":
            return LLMTimeoutError("model request timed out", error_type="TIMEOUT")
        if error_type == "BAD_OUTPUT":
            return InvalidOutputError("model returned invalid or incomplete output", error_type="INVALID_OUTPUT")
        if error_type == "NETWORK":
            return TransportError("model transport interrupted", error_type="NETWORK")
        return UnknownLLMError("model call interrupted", error_type=error_type or "UNKNOWN")

    message = sanitize_error_message(
        str(exc) or type(exc).__name__,
        api_key=api_key,
        base_url=base_url,
        limit=_SAFE_MESSAGE_LIMIT,
    )
    if isinstance(exc, (requests.Timeout, TimeoutError)):
        return LLMTimeoutError(message, error_type="TIMEOUT")
    if isinstance(exc, (requests.RequestException, ConnectionError, OSError)):
        return TransportError(message, error_type="TRANSPORT")
    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        return InvalidOutputError(message, error_type="INVALID_OUTPUT")
    return UnknownLLMError(message, error_type="UNKNOWN")



class CompatibleClient:
    """Standard Chat Completions client for arbitrary compatible gateways."""

    PROVIDER = "compatible"

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        default_timeout: int = 120,
        thinking: bool = False,
        *,
        provider: str | None = None,
        transport: Callable[..., Any] | None = None,
    ) -> None:
        self._api_key = api_key or ""
        self._base_url = (base_url or "").rstrip("/")
        self._model = model
        self._default_timeout = default_timeout
        self._thinking = bool(thinking)
        if provider:
            # Instance attribution for token usage / caches / reports.
            self.PROVIDER = provider
        if transport is not None and not callable(transport):
            raise TypeError("transport must be callable")
        self._transport = transport

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return self.PROVIDER

    @property
    def thinking(self) -> bool:
        return self._thinking

    def __repr__(self) -> str:  # never include credentials or endpoint
        return (
            f"CompatibleClient(provider={self.PROVIDER!r}, model={self._model!r}, "
            f"thinking={self._thinking!r})"
        )

    def _sanitize_message(self, value: Any, *, limit: int = _SAFE_MESSAGE_LIMIT) -> str:
        return sanitize_error_message(
            value, api_key=self._api_key, base_url=self._base_url, limit=limit
        )

    def _translate_exception(self, exc: Exception) -> LLMClientError:
        return translate_client_exception(
            exc, api_key=self._api_key, base_url=self._base_url, provider=self.PROVIDER
        )

    def chat(
        self,
        messages: list[dict],
        temperature: float = 0.1,
        max_tokens: int = 1024,
        timeout: int | None = None,
        max_retries: int = 1,
        deadline: Deadline | None = None,
        stream: bool | None = None,
        cancel: Any = None,
    ) -> "ChatResponse":
        """Send a standard chat completion request; never sends vendor-private fields."""
        from app.v4.llm.factory import ChatResponse, llm_stream_for
        from app.v4.llm.streaming import chat_with_retry

        # Cancellation wins over everything, including configuration checks:
        # an already-cancelled call must not touch the transport at all.
        raise_if_cancelled(cancel)
        if not self._api_key.strip():
            raise AuthenticationError(
                f"API key is not configured for model {self.PROVIDER!r}. "
                "Check the local model registry configuration or set USE_MOCK_LLM=1 for offline development."
            )
        if timeout is None:
            timeout = self._default_timeout
        if stream is None:
            stream = llm_stream_for(self.PROVIDER)

        base = self._base_url
        if base.endswith("/v1"):
            base = base[: -3]
        url = f"{base}/v1/chat/completions"
        # Standard Chat Completions body only. The `thinking` flag is metadata
        # for cache/UI; this adapter intentionally never sends private vendor
        # thinking parameters (no thinking/reasoning_effort/enable_thinking/
        # chat_template_kwargs), even when thinking=True.
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
        }

        inner_transport = self._transport if self._transport is not None else requests.post
        retry_state = {"used": False}
        wrapped_transport = _CompatRetryTransport(inner_transport, retry_state, cancel=cancel)
        try:
            return chat_with_retry(
                url,
                {
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                payload,
                self.PROVIDER,
                max_tokens=max_tokens,
                timeout=timeout,
                max_retries=max_retries,
                deadline=deadline,
                stream=stream,
                transport=wrapped_transport,
                cancel=cancel,
            )
        except CANCELLATION_EXCEPTIONS as exc:
            sanitize_call_cancelled(exc)
            raise
        except LLMClientError:
            raise
        except Exception as exc:  # noqa: BLE001 — translated to a stable, sanitised category
            raise self._translate_exception(exc) from None


__all__ = [
    "AuthenticationError",
    "CANCELLATION_EXCEPTIONS",
    "CallCancelled",
    "CompatibleClient",
    "ErrorCategory",
    "InvalidOutputError",
    "LLMClientError",
    "LLMTimeoutError",
    "ProviderError",
    "RateLimitError",
    "TransportError",
    "UnknownLLMError",
    "sanitize_error_message",
    "translate_client_exception",
]
