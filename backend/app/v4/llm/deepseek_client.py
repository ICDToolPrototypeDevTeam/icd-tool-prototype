# -*- coding: utf-8 -*-
"""DeepSeek API client via OpenAI-compatible chat/completions."""

from __future__ import annotations

from typing import Any

from app.v4.llm.deadline import Deadline


class DeepSeekClient:
    """Calls DeepSeek API with timeout, retry, and JSON extraction."""

    PROVIDER = "deepseek"

    def __init__(self, api_key: str, base_url: str, model: str,
                 default_timeout: int = 120, thinking: bool = True, *,
                 provider: str | None = None):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._default_timeout = default_timeout
        self._thinking = thinking
        self._bound = bool(provider)
        if provider:
            # Per-instance attribution (token usage / stream selection / reports).
            self.PROVIDER = provider

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return self.PROVIDER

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
        """Send a chat completion request. Retries on network errors only."""
        from app.v4.llm.factory import ChatResponse, llm_stream_for
        from app.v4.llm.streaming import chat_with_retry
        from app.v4.llm.compatible_client import (
            CANCELLATION_EXCEPTIONS,
            AuthenticationError,
            translate_client_exception,
        )
        from app.v4.orchestration.cancellation import raise_if_cancelled, sanitize_call_cancelled

        # Cooperative cancellation: an already-cancelled call never reaches
        # the transport.  ``cancel=None`` keeps the historical legacy path.
        raise_if_cancelled(cancel)
        if timeout is None:
            timeout = self._default_timeout
        if stream is None:
            stream = llm_stream_for(self.PROVIDER)

        # 幂等拼接 /v1：若 base_url 已经以 /v1 收尾则不再叠一次（修 Bug：.env 写成
        # https://api.deepseek.com/v1 + client 再拼 /v1 时变成 /v1/v1/chat/completions 404）
        base = self._base_url
        if base.endswith("/v1"):
            base = base[: -3]
        url = f"{base}/v1/chat/completions"
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
        }
        # 思考模式由前端「模型设置」页控制，默认开启。
        # 开启：deepseek-v4-flash/pro 默认开启思考且 reasoning 计入 max_tokens；
        # 曾显式关闭思考换取低 error 率，但符号位/位对组装类等价推理质量下降
        # （covered 翻成 needs_review/inconsistent）。折中：开启思考 +
        # reasoning_effort=low，在 8192 预算内既保留关键推理又控制输出长度
        # （20-block case 实测 reasoning≈3k tokens、finish=stop）。
        # 关闭：只发 thinking disabled；无思考时 reasoning_effort 无意义，不发送。
        if self._thinking:
            payload["thinking"] = {"type": "enabled"}
            payload["reasoning_effort"] = "low"
        else:
            payload["thinking"] = {"type": "disabled"}

        # Missing credentials are a configuration/auth fact.  The bound
        # registry path and the new opt-in token path classify it explicitly
        # without calling the transport; legacy unbound calls without a token
        # keep their historical behaviour unchanged.
        classify_errors = self._bound or cancel is not None
        if classify_errors and not str(self._api_key or "").strip():
            raise AuthenticationError(
                f"API key is not configured for model {self.PROVIDER!r}. "
                "Check the local model registry configuration or set USE_MOCK_LLM=1 for offline development."
            )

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
                cancel=cancel,
            )
        except CANCELLATION_EXCEPTIONS as exc:
            sanitize_call_cancelled(exc)
            raise
        except Exception as exc:  # noqa: BLE001 — bound/token path classifies below
            if not classify_errors:
                raise
            # Registry-bound instances never surface raw upstream bodies,
            # credentials or endpoints; legacy unbound callers keep their
            # historical exception behaviour unchanged.
            raise translate_client_exception(
                exc,
                api_key=self._api_key,
                base_url=self._base_url,
                provider=self.PROVIDER,
            ) from None
