# -*- coding: utf-8 -*-
"""OpenAI-compatible chat completions transport with optional SSE streaming.

The transport owns exactly one HTTP request.  Retry policy (transport retries,
truncation retries, max_tokens doubling) lives in :func:`chat_with_retry` so
the semantic layer never multiplies attempts again.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any, Callable

import requests
from requests.exceptions import (
    ChunkedEncodingError,
    ConnectionError as RequestsConnectionError,
    RequestException,
    Timeout as RequestsTimeout,
)

from app.token_usage import record_token_usage
from app.v4.llm.deadline import Deadline, StaticDeadline
from app.v4.llm.factory import ChatResponse
from app.v4.orchestration.cancellation import cancel_requested, clean_cancellation_boundary, raise_if_cancelled


class StreamError(Exception):
    def __init__(self, message: str, error_type: str = "UNKNOWN"):
        super().__init__(message)
        self.error_type = error_type


class StreamHTTPError(StreamError):
    def __init__(self, status_code: int, body: str):
        super().__init__(f"HTTP {status_code}: {body[:200]}", "NETWORK")
        self.status_code = status_code
        self.body = body


class StreamInterrupted(StreamError):
    """The stream started but failed before a usable completion arrived."""


class StreamAborted(StreamError):
    """The caller's total budget expired; stop without retrying."""

    def __init__(self, message: str):
        super().__init__(message, "STREAM_ABORTED")


_RETURNED_MODEL_MAX_LENGTH = 256


def _response_text(resp: Any) -> str:
    try:
        return resp.text or ""
    except Exception:  # noqa: BLE001 — body text is diagnostic only
        return ""


def _declared_returned_model(value: Any) -> str | None:
    """Validate provider-declared model metadata without synthesizing a value.

    Accept only a non-empty string after trimming surrounding whitespace.
    Case, aliases and inner characters are left untouched. Malformed or
    overlong values are ignored as absent; the raw value is never logged or
    included in an exception.
    """
    if not isinstance(value, str):
        return None
    model = value.strip()
    if not model or len(model) > _RETURNED_MODEL_MAX_LENGTH:
        return None
    return model


def _completion_from_json(
    data: Any, provider: str, *, streamed: bool
) -> ChatResponse:
    """Build a ChatResponse from a non-streaming completion JSON body."""
    try:
        choice = (data.get("choices") or [])[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        finish_reason = choice.get("finish_reason") or ""
        usage = data.get("usage") or {}
        declared_model = data.get("model")
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise StreamInterrupted(f"invalid response shape: {exc}", "BAD_OUTPUT") from exc

    returned_model = _declared_returned_model(declared_model)
    record_token_usage(usage, provider=provider)
    return ChatResponse(
        content=content,
        usage=usage,
        finish_reason=finish_reason,
        reasoning_content=reasoning,
        streamed=streamed,
        returned_model=returned_model,
        returned_model_conflict=False,
    )


def _caused_by_timeout(exc: BaseException) -> bool:
    """Detect a mid-stream read timeout wrapped by requests.

    ``requests.Response.iter_content`` converts urllib3's
    ``ReadTimeoutError`` into ``requests.ConnectionError``, so the outer
    exception type alone cannot distinguish a slow/stalled gateway from a
    refused connection. Walk the cause chain and fall back to the message.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (RequestsTimeout, TimeoutError)):
            return True
        text = str(current).lower()
        if "timed out" in text or "timeout" in text:
            return True
        current = current.__cause__ or current.__context__
    return False


def _backoff_sleep(seconds: float, cancel: Any = None) -> None:
    """Sleep between transport retries; interruptible when a token is given.

    ``cancel is None`` calls ``time.sleep`` exactly as before (legacy tests
    patch it).  With a cooperative token we wait on its event and re-check the
    flag before and after; a cancelled call never backs off or retries.
    """
    if cancel is None:
        time.sleep(seconds)
        return
    raise_if_cancelled(cancel)
    wait = getattr(cancel, "wait", None)
    if callable(wait):
        wait(seconds)
    else:
        time.sleep(seconds)
    raise_if_cancelled(cancel)


def _request_timeout(
    read_timeout: float,
    connect_timeout: float,
    deadline: Deadline | None,
) -> tuple[float, float]:
    read = float(read_timeout)
    if deadline is not None:
        remaining = deadline.remaining_hard()
        if remaining <= 0:
            raise StreamAborted("total budget exhausted before request")
        read = min(read, max(1.0, remaining))
    return (float(connect_timeout), read)


@clean_cancellation_boundary
def chat_completion(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    provider: str,
    *,
    deadline: Deadline | None,
    read_timeout: float,
    connect_timeout: float,
    stream: bool,
    include_usage: bool = True,
    transport: Callable[..., Any] | None = None,
    cancel: Any = None,
) -> ChatResponse:
    """Perform one chat-completion HTTP call (streaming or non-streaming).

    ``transport`` optionally replaces ``requests.post`` (same call signature;
    used by the compatible adapter for injected local fakes). ``cancel`` is an
    optional cooperative token: checked before the request, after any blocking
    transport read returns, and at every stream chunk boundary.  Cancelled
    calls close their response and raise canonical ``CallCancelled``.
    """
    raise_if_cancelled(cancel)
    timeout = _request_timeout(read_timeout, connect_timeout, deadline)

    if not stream:
        return _non_stream(
            url, headers, payload, provider,
            deadline=deadline, timeout=timeout, transport=transport, cancel=cancel,
        )

    body = dict(payload)
    # The gateway selects SSE from the JSON body flag; requests' stream=True
    # only controls HTTP-level buffering on our side.
    body["stream"] = True
    if include_usage:
        body["stream_options"] = {"include_usage": True}
    return _stream(
        url, headers, body, provider,
        deadline=deadline, timeout=timeout, transport=transport, cancel=cancel,
    )


def _non_stream(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    provider: str,
    *,
    deadline: Deadline | None,
    timeout: tuple[float, float],
    transport: Callable[..., Any] | None = None,
    cancel: Any = None,
) -> ChatResponse:
    body = dict(payload)
    body.pop("stream_options", None)
    post = transport or requests.post
    raise_if_cancelled(cancel)
    resp = post(url, headers=headers, json=body, timeout=timeout, stream=False)
    try:
        # The synchronous transport call cannot be killed while blocked; as
        # soon as it returns, a cancelled call closes the response and never
        # parses or accepts its payload.
        raise_if_cancelled(cancel)
        if resp.status_code >= 400:
            raise StreamHTTPError(resp.status_code, _response_text(resp))
        try:
            data = resp.json()
        except (ValueError, TypeError) as exc:
            raise StreamInterrupted(f"invalid JSON response: {exc}", "BAD_OUTPUT") from exc
        raise_if_cancelled(cancel)
        result = _completion_from_json(data, provider, streamed=False)
        raise_if_cancelled(cancel)
        return result
    except RequestsTimeout as exc:
        raise_if_cancelled(cancel)
        raise StreamInterrupted(str(exc), "TIMEOUT") from exc
    except RequestException as exc:
        raise_if_cancelled(cancel)
        raise StreamInterrupted(str(exc), "NETWORK") from exc
    finally:
        resp.close()


def _stream(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    provider: str,
    *,
    deadline: Deadline | None,
    timeout: tuple[float, float],
    transport: Callable[..., Any] | None = None,
    cancel: Any = None,
) -> ChatResponse:
    post = transport or requests.post
    raise_if_cancelled(cancel)
    resp = post(url, headers=headers, json=body, timeout=timeout, stream=True)
    try:
        # A blocking transport read returning a response for a cancelled call:
        # do not inspect or retry it; the finally below closes it.
        raise_if_cancelled(cancel)
        # Some OpenAI-compatible gateways reject stream_options even though they
        # support streaming. Retry once without it before declaring streaming
        # unsupported.
        if resp.status_code == 400 and "stream_options" in body:
            resp.close()
            raise_if_cancelled(cancel)
            body = dict(body)
            body.pop("stream_options", None)
            resp = post(
                url, headers=headers, json=body, timeout=timeout, stream=True,
            )
            raise_if_cancelled(cancel)

        if resp.status_code >= 400:
            raise StreamHTTPError(resp.status_code, _response_text(resp))
        raise_if_cancelled(cancel)
        if deadline is not None and deadline.hard_expired():
            raise StreamAborted("total budget exhausted while streaming")

        # Some self-hosted OpenAI-compatible gateways ignore the body
        # stream=true flag and answer with a plain completion. Parse it as a
        # non-stream response instead of silently returning an empty result
        # (the same silent-failure class as the ignored thinking switch).
        headers = getattr(resp, "headers", None) or {}
        content_type = (headers.get("Content-Type") or "").lower()
        if content_type and "text/event-stream" not in content_type:
            text = _response_text(resp)
            raise_if_cancelled(cancel)
            try:
                data = json.loads(text)
            except (ValueError, TypeError) as exc:
                raise_if_cancelled(cancel)
                raise StreamInterrupted(
                    f"stream requested but got non-SSE body: {text[:200]}",
                    "BAD_OUTPUT",
                ) from exc
            raise_if_cancelled(cancel)
            print(
                f"  [{provider}] WARNING: gateway ignored stream=true "
                f"(Content-Type={content_type!r}), falling back to non-stream parse",
                file=sys.stderr,
            )
            fallback = _completion_from_json(data, provider, streamed=False)
            raise_if_cancelled(cancel)
            return fallback

        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        usage: dict = {}
        finish_reason = ""
        first_declared_model: str | None = None
        returned_model_conflict = False

        for raw in resp.iter_lines():
            # Chunk boundary: a blocking next-chunk read cannot be interrupted
            # mid-read, but as soon as a chunk arrives for a cancelled call we
            # stop before processing it; finally closes the response.
            raise_if_cancelled(cancel)
            if deadline is not None and deadline.hard_expired():
                raise StreamAborted("total budget exhausted while streaming")
            if not raw:
                continue

            line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
            line = line.strip()
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue

            data_text = line[5:].strip()
            if data_text == "[DONE]":
                break
            try:
                chunk = json.loads(data_text)
            except json.JSONDecodeError:
                # Gateways occasionally emit a comment/keepalive line that still
                # starts with data:. One bad line must not discard the stream.
                continue
            if not isinstance(chunk, dict):
                continue

            # Provenance is success metadata from every parsed chunk, including
            # the final usage-only chunk (which has no choices). Invalid values
            # never erase an earlier valid declaration or interrupt the stream.
            declared_model = _declared_returned_model(chunk.get("model"))
            if declared_model is not None:
                if first_declared_model is None:
                    first_declared_model = declared_model
                elif declared_model != first_declared_model:
                    returned_model_conflict = True

            if chunk.get("usage"):
                usage = chunk["usage"]

            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}
            piece = delta.get("content")
            if piece:
                content_parts.append(piece)
            reasoning_piece = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning_piece:
                reasoning_parts.append(reasoning_piece)
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]

        raise_if_cancelled(cancel)
        record_token_usage(usage, provider=provider)
        response = ChatResponse(
            content="".join(content_parts),
            usage=usage,
            finish_reason=finish_reason,
            reasoning_content="".join(reasoning_parts),
            streamed=True,
            returned_model=(
                None if returned_model_conflict else first_declared_model
            ),
            returned_model_conflict=returned_model_conflict,
        )
        raise_if_cancelled(cancel)
        return response
    except RequestsTimeout as exc:
        raise_if_cancelled(cancel)
        raise StreamInterrupted(str(exc), "TIMEOUT") from exc
    except ChunkedEncodingError as exc:
        raise_if_cancelled(cancel)
        error_type = "TIMEOUT" if _caused_by_timeout(exc) else "NETWORK"
        raise StreamInterrupted(str(exc), error_type) from exc
    except RequestsConnectionError as exc:
        raise_if_cancelled(cancel)
        error_type = "TIMEOUT" if _caused_by_timeout(exc) else "NETWORK"
        raise StreamInterrupted(str(exc), error_type) from exc
    except RequestException as exc:
        raise_if_cancelled(cancel)
        raise StreamInterrupted(str(exc), "NETWORK") from exc
    finally:
        resp.close()


@clean_cancellation_boundary
def chat_with_retry(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    provider: str,
    *,
    max_tokens: int,
    timeout: float,
    max_retries: int,
    deadline: Deadline | None,
    stream: bool,
    transport: Callable[..., Any] | None = None,
    cancel: Any = None,
) -> ChatResponse:
    """Run one chat completion with transport retries and truncation growth.

    ``max_retries`` counts *transport* retries only.  Truncated responses may
    grow ``max_tokens`` up to three times, bounded by the hard deadline.
    Read timeouts are raised immediately: retrying a slow model only burns the
    same budget again.

    ``timeout`` is the non-streaming whole-response read timeout.  Streaming
    is bounded per chunk by ``LLM_STREAM_READ_TIMEOUT`` instead, so a slow
    first token has its own budget.
    """
    from app.v4.llm.factory import (
        MAX_TOKEN_CAP,
        llm_connect_timeout_seconds,
        llm_stream_read_timeout_seconds,
        llm_total_budget_seconds,
    )

    if deadline is None:
        deadline = StaticDeadline(time.monotonic() + llm_total_budget_seconds())

    attempts = max(1, max_retries) + 1
    last_error: Exception | None = None

    for attempt in range(attempts):
        raise_if_cancelled(cancel)
        if deadline.hard_expired():
            raise StreamAborted("total budget exhausted before request")

        token_budget = max_tokens
        request_timeout = (
            llm_stream_read_timeout_seconds() if stream else timeout
        )
        try:
            for _ in range(3):
                # Before the first attempt and before every truncation retry.
                raise_if_cancelled(cancel)
                if deadline.hard_expired():
                    raise StreamAborted(
                        "total budget exhausted before truncation retry"
                    )
                body = dict(payload)
                body["max_tokens"] = token_budget
                resp = chat_completion(
                    url,
                    headers,
                    body,
                    provider,
                    deadline=deadline,
                    read_timeout=request_timeout,
                    connect_timeout=llm_connect_timeout_seconds(),
                    stream=stream,
                    include_usage=True,
                    transport=transport,
                    cancel=cancel,
                )
                # Cancellation observed while the blocking call was returning
                # (e.g. response.close() firing the token) wins over both
                # success acceptance and any truncation retry.
                raise_if_cancelled(cancel)
                if (
                    resp["finish_reason"] != "length"
                    or token_budget >= MAX_TOKEN_CAP
                ):
                    return resp

                # Truncated response: do not grow budget / retry if cancelled.
                raise_if_cancelled(cancel)
                token_budget = min(token_budget * 2, MAX_TOKEN_CAP)
                if not stream:
                    # Preserve the historical non-streaming behaviour: grow the
                    # read timeout with the output budget, capped by the hard
                    # deadline so a truncation retry cannot outlive the case.
                    request_timeout = min(
                        int(request_timeout * 2),
                        max(1, int(deadline.remaining_hard())),
                    )
                print(
                    f"  [{provider}] WARNING: response truncated "
                    f"(finish_reason=length), retrying with "
                    f"max_tokens={token_budget}, timeout={request_timeout}s, "
                    f"stream={stream}",
                    file=sys.stderr,
                )
            return resp
        except StreamAborted:
            raise_if_cancelled(cancel)
            raise
        except StreamHTTPError as exc:
            raise_if_cancelled(cancel)
            if exc.status_code in (400, 401, 403, 404, 422):
                raise
            last_error = exc
            if attempt + 1 >= attempts:
                raise
            _backoff_sleep(min(2.0, deadline.remaining_hard()), cancel)
        except StreamInterrupted as exc:
            raise_if_cancelled(cancel)
            if exc.error_type in {"TIMEOUT", "BAD_OUTPUT"}:
                raise
            last_error = exc
            if attempt + 1 >= attempts:
                raise
            _backoff_sleep(min(2.0, deadline.remaining_hard()), cancel)
        except RequestsTimeout:
            raise_if_cancelled(cancel)
            raise
        except RequestException as exc:
            raise_if_cancelled(cancel)
            last_error = exc
            if attempt + 1 >= attempts:
                raise
            _backoff_sleep(min(2.0, deadline.remaining_hard()), cancel)

    raise last_error or StreamAborted("retry loop exhausted")
