# -*- coding: utf-8 -*-
"""中立模型注册表：本地声明式模型实例、适配解析、凭证封装与思考策略。

职责（F3-01）：
- 从本地 ``backend/models.yaml``（或 ``ICD_MODELS_CONFIG`` 指定路径）加载
  模型实例；保留简单条目的 ``api_key / model / url`` 直接配置方式，同时
  支持显式 ``adapter / roles / enabled / thinking_* / max_concurrency`` 的
  高级条目。
- 适配器解析顺序：高级条目显式声明优先；旧标识 ``deepseek / minimax /
  qwen`` 沿用原专用适配器；其他简单条目只按明确的官方主机名推断，无法
  确认时回落 ``compatible``。URL 只作加载期推断提示，不进入公开投影。
- 解析后的运行期凭证（base_url / api_key）只放在不可变 :class:`ClientBinding`
  中；其 repr/str 脱敏。``ModelSpec``、异常、``public_models()`` 不包含密钥
  或 URL。
- :func:`resolve_thinking` 是旧/新模型思考语义的唯一权威：旧三家标识保持
  历史默认开启与旧非法值行为；新实例默认关闭，仅在显式配置/覆盖开启且
  声明支持时开启。设置覆盖只作用于传入的那个实例，不读写全局环境。

本模块是后端中立基础设施，不导入 ``app.v4`` 任何模块。配置缺失（默认路径
不存在或不是普通文件，例如 Docker 短语法挂载自动生成的同名目录）时按旧
``.env`` 方式合成 deepseek/minimax/qwen 三个旧标识实例，保持升级前行为；
显式指定/覆盖的路径不存在或不是普通文件则抛 :class:`InvalidModelConfig`。
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

import yaml

from app.race_policy import RacePolicy

# ---------------------------------------------------------------------------
# Public constants (also reused by the V4 LLM factory/thinking adapter)
# ---------------------------------------------------------------------------

LEGACY_PROVIDERS: tuple[str, ...] = ("deepseek", "minimax", "qwen")
SUPPORTED_ADAPTERS: tuple[str, ...] = LEGACY_PROVIDERS + ("compatible",)
VALID_ROLES: tuple[str, ...] = ("judge", "labeler", "reviewer", "narrator")

LEGACY_API_KEY_ENV: Mapping[str, str] = MappingProxyType({
    "deepseek": "DEEPSEEK_API_KEY",
    "minimax": "MINIMAX_API_KEY",
    "qwen": "QWEN_API_KEY",
})
LEGACY_BASE_URL_ENV: Mapping[str, str] = MappingProxyType({
    "deepseek": "DEEPSEEK_BASE_URL",
    "minimax": "MINIMAX_BASE_URL",
    "qwen": "QWEN_BASE_URL",
})
LEGACY_MODEL_ENV: Mapping[str, str] = MappingProxyType({
    "deepseek": "DEEPSEEK_MODEL",
    "minimax": "MINIMAX_MODEL",
    "qwen": "QWEN_MODEL",
})
LEGACY_THINKING_ENV: Mapping[str, str] = MappingProxyType({
    "deepseek": "DEEPSEEK_THINKING",
    "minimax": "MINIMAX_THINKING",
    "qwen": "QWEN_THINKING",
})
LEGACY_DEFAULT_MODELS: Mapping[str, str] = MappingProxyType({
    "deepseek": "deepseek-v4-flash",
    "minimax": "MiniMax-M2.5",
    "qwen": "qwen3.6-35b-a3b",
})
LEGACY_DEFAULT_BASE_URLS: Mapping[str, str] = MappingProxyType({
    "deepseek": "https://api.deepseek.com",
    "minimax": "https://api.minimax.chat",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
})

#: Default local config path. Deployments mount/place the real (gitignored) file
#: at this location; tests may patch this module attribute.
DEFAULT_MODELS_PATH: Path = Path(__file__).resolve().parent.parent / "models.yaml"

# Historical thinking switch parsing: only explicit false-like values disable.
_THINKING_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_MISSING = object()

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SAFE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

_ENTRY_FIELDS = frozenset({
    "id",
    "display_name",
    "adapter",
    "api_key",
    "model",
    "url",
    "base_url",
    "roles",
    "enabled",
    "thinking_default",
    "thinking_supported",
    "max_concurrency",
})
_TOP_LEVEL_META = frozenset({"version"})
_MODEL_CONTAINER_KEYS = ("models", "providers")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class InvalidModelConfig(ValueError):
    """模型注册表配置非法。消息只描述字段/结构，不含密钥或 URL 值。"""


class InvalidModelSelection(ValueError):
    """显式模型/裁判选择非法（未知、禁用、非裁判、未配置或空集合）。"""


# ---------------------------------------------------------------------------
# Public value objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """非秘密的模型实例声明；可进入公开投影与任务快照。"""

    id: str
    display_name: str
    adapter: str
    model: str
    roles: tuple[str, ...] = ("judge",)
    enabled: bool = True
    thinking_default: bool = False
    thinking_supported: bool = False
    max_concurrency: int | None = None


def effective_roles(
    spec: ModelSpec,
    roles_by_id: Mapping[str, Sequence[str]] | None = None,
) -> tuple[str, ...]:
    """Return the effective roles for ``spec`` (runtime override wins over YAML)."""
    if roles_by_id is not None and spec.id in roles_by_id:
        return tuple(roles_by_id[spec.id])
    return tuple(spec.roles)


@dataclass(frozen=True, slots=True)
class ClientBinding:
    """进程内解析后的客户端绑定。

    ``base_url`` 与 ``api_key`` 是私密字段：不进入 repr/str，仅由 LLM 工厂在
    当前进程内消费。F3-02 的任务快照以 ``repr=False`` 持有该对象，不序列化。
    """

    model_id: str
    adapter: str
    model: str
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)
    thinking: bool = False

    @property
    def id(self) -> str:
        """Instance id alias (same value as :attr:`model_id`)."""
        return self.model_id

    @property
    def provider(self) -> str:
        """Usage/report attribution key: the stable instance id."""
        return self.model_id

    def __repr__(self) -> str:
        return (
            "ClientBinding("
            f"model_id={self.model_id!r}, adapter={self.adapter!r}, "
            f"model={self.model!r}, thinking={self.thinking!r}, "
            "base_url='<redacted>', api_key='<redacted>')"
        )

    def __str__(self) -> str:
        return self.__repr__()


# ---------------------------------------------------------------------------
# Thinking policy (single source of truth)
# ---------------------------------------------------------------------------


def _thinking_env_decision(provider: str, env: Mapping[str, Any]) -> bool | None:
    """Return the old env-toggle decision, or ``None`` when the var is absent."""
    name = LEGACY_THINKING_ENV.get(provider)
    if not name:
        return None
    raw = env.get(name, _MISSING)
    if raw is _MISSING or raw is None:
        return None
    return str(raw).strip().lower() not in _THINKING_FALSE_VALUES


def legacy_thinking_enabled(provider: str, env: Mapping[str, Any] | None = None) -> bool:
    """Historical ``*_THINKING`` semantics used by non-snapshot legacy callers.

    Unknown provider or absent/invalid value -> True (old behavior). Prefer
    :func:`resolve_thinking` for registry instances.
    """
    if provider not in LEGACY_THINKING_ENV:
        return True
    source = os.environ if env is None else env
    decision = _thinking_env_decision(provider, source)
    return True if decision is None else decision


def resolve_thinking(
    spec: ModelSpec,
    explicit: bool | None,
    env: Mapping[str, Any] | None = None,
) -> bool:
    """Resolve effective thinking mode for one model instance.

    Precedence and failure semantics:
    - Capability gate first: ``spec.thinking_supported`` false -> always False.
    - Old identifiers (``deepseek/minimax/qwen``): a valid boolean ``explicit``
      wins; otherwise the historical per-provider env variable is parsed with
      the old rules (false-like values disable, absent/invalid -> old default);
      when the env var is absent the spec's declared default is used (legacy
      default is True). Non-boolean ``explicit`` values are ignored as invalid.
    - New instances: only an explicit ``True`` (or a configured default True)
      together with declared capability enables thinking. ``None`` yields the
      spec default (False unless configured); unsupported or illegal values
      fall closed to False.

    ``env=None`` falls back to ``os.environ`` for old identifiers only. Passing
    a mapping never mutates the process environment and affects only the given
    spec.
    """
    if not bool(getattr(spec, "thinking_supported", False)):
        return False

    legacy_id = spec.id in LEGACY_PROVIDERS

    if explicit is not None and not isinstance(explicit, bool):
        # Illegal override: old identifiers ignore it and continue with the
        # old env/default rule; new instances fall closed.
        if not legacy_id:
            return False
        explicit = None

    if legacy_id:
        if explicit is not None:
            return explicit
        source = os.environ if env is None else env
        decision = _thinking_env_decision(spec.id, source)
        if decision is not None:
            return decision
        return bool(spec.thinking_default)

    if explicit is not None:
        return explicit
    return bool(spec.thinking_default)


# ---------------------------------------------------------------------------
# YAML loading helpers (duplicate-key aware, sanitised errors)
# ---------------------------------------------------------------------------


class _DuplicateKeyError(Exception):
    def __init__(self, key: Any) -> None:
        self.key = key
        super().__init__("duplicate key")


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys instead of last-wins."""


def _construct_unique_mapping(loader: _UniqueKeyLoader, node: Any, deep: bool = False) -> dict:
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError:
            raise yaml.constructor.ConstructorError(
                None, None, "unhashable mapping key", key_node.start_mark
            ) from None
        if duplicate:
            raise _DuplicateKeyError(key)
        mapping[key] = loader.construct_object(value_node, deep=True)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _safe_name(value: Any) -> str:
    if isinstance(value, str) and _SAFE_NAME_PATTERN.match(value):
        return repr(value)
    return "<invalid>"


def _invalid_yaml_location(exc: yaml.YAMLError) -> str:
    """Extract only a numeric line/column; never echo parser snippets."""
    mark = getattr(exc, "problem_mark", None)
    if mark is not None and hasattr(mark, "line") and hasattr(mark, "column"):
        return f" at line {int(mark.line) + 1}, column {int(mark.column) + 1}"
    return ""


def _load_yaml_text(text: str) -> Any:
    try:
        return yaml.load(text, Loader=_UniqueKeyLoader)
    except _DuplicateKeyError as exc:
        raise InvalidModelConfig(
            f"duplicate key {_safe_name(exc.key)} in model config"
        ) from None
    except yaml.YAMLError as exc:
        # PyYAML's own message may quote the offending source line, which can
        # contain an API key. Keep only the location.
        raise InvalidModelConfig(
            "invalid YAML syntax in model config" + _invalid_yaml_location(exc)
        ) from None


# ---------------------------------------------------------------------------
# Entry validation
# ---------------------------------------------------------------------------


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_model_id(value: Any) -> str:
    if not isinstance(value, str) or not _ID_PATTERN.match(value):
        raise InvalidModelConfig(
            "invalid model id; expected 1-64 chars of letters, digits, '.', '_' or '-' starting alphanumeric"
        )
    return value


def _validate_display_name(model_id: str, value: Any, *, default: str | None = None) -> str:
    if value is None:
        return default or model_id
    if not isinstance(value, str):
        raise InvalidModelConfig(f"model {model_id!r}: display_name must be a string")
    text = value.strip()
    if not text or _has_control_chars(text):
        raise InvalidModelConfig(
            f"model {model_id!r}: display_name must be a non-empty single-line string"
        )
    return text


def _validate_api_key(model_id: str, value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidModelConfig(f"model {model_id!r}: api_key must be a string")
    if _has_control_chars(value):
        raise InvalidModelConfig(f"model {model_id!r}: api_key must not contain control characters")
    return value.strip()


def _validate_model_name(model_id: str, value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidModelConfig(f"model {model_id!r}: model must be a non-empty string")
    text = value.strip()
    if not text or _has_control_chars(text):
        raise InvalidModelConfig(f"model {model_id!r}: model must be a non-empty single-line string")
    return text


def _validate_url_value(model_id: str, field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidModelConfig(f"model {model_id!r}: {field_name} must be a non-empty http(s) URL")
    text = value.strip()
    if not text or _has_control_chars(text):
        raise InvalidModelConfig(f"model {model_id!r}: {field_name} must be a non-empty http(s) URL")
    try:
        parts = urlsplit(text)
        hostname = parts.hostname
    except ValueError:
        raise InvalidModelConfig(f"model {model_id!r}: {field_name} is not a valid URL") from None
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc or not hostname:
        raise InvalidModelConfig(f"model {model_id!r}: {field_name} must be an absolute http(s) URL")
    return text.rstrip("/")


def _validate_url(model_id: str, entry: Mapping[str, Any]) -> str:
    has_url = "url" in entry
    has_base_url = "base_url" in entry
    if not has_url and not has_base_url:
        raise InvalidModelConfig(f"model {model_id!r}: url must not be empty")
    url = _validate_url_value(model_id, "url", entry["url"]) if has_url else None
    base_url = _validate_url_value(model_id, "base_url", entry["base_url"]) if has_base_url else None
    if url is not None and base_url is not None and url != base_url:
        raise InvalidModelConfig(f"model {model_id!r}: url and base_url disagree")
    return url if url is not None else base_url  # type: ignore[return-value]


def _validate_adapter(model_id: str, entry: Mapping[str, Any], url: str) -> str:
    if "adapter" in entry:
        raw = entry["adapter"]
        if not isinstance(raw, str):
            raise InvalidModelConfig(
                f"model {model_id!r}: adapter must be one of deepseek, minimax, qwen, compatible"
            )
        adapter = raw.strip().lower()
        if adapter not in SUPPORTED_ADAPTERS:
            raise InvalidModelConfig(f"model {model_id!r}: unknown adapter (allowed: deepseek, minimax, qwen, compatible)")
        return adapter
    return _infer_adapter(model_id, url)


def _infer_adapter(model_id: str, url: str) -> str:
    """Resolve adapter only at load time. Explicit declarations never reach here."""
    if model_id in LEGACY_PROVIDERS:
        return model_id
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        host = ""
    if host == "deepseek.com" or host.endswith(".deepseek.com"):
        return "deepseek"
    if (
        host == "minimax.chat" or host.endswith(".minimax.chat")
        or host == "minimaxi.com" or host.endswith(".minimaxi.com")
        or host == "minimax.io" or host.endswith(".minimax.io")
    ):
        return "minimax"
    if (
        host == "dashscope.aliyuncs.com" or host.endswith(".dashscope.aliyuncs.com")
        or host == "dashscope-intl.aliyuncs.com" or host.endswith(".dashscope-intl.aliyuncs.com")
    ):
        return "qwen"
    return "compatible"


def _validate_roles(model_id: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise InvalidModelConfig(f"model {model_id!r}: roles must be a non-empty list")
    roles: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise InvalidModelConfig(f"model {model_id!r}: roles entries must be strings")
        role = item.strip().lower()
        if role not in VALID_ROLES:
            raise InvalidModelConfig(
                f"model {model_id!r}: roles contains an unsupported role (allowed: judge, labeler, reviewer, narrator)"
            )
        if role not in roles:
            roles.append(role)
    if not roles:
        raise InvalidModelConfig(f"model {model_id!r}: roles must be a non-empty list")
    return tuple(roles)


def _validate_bool(model_id: str, field_name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise InvalidModelConfig(f"model {model_id!r}: {field_name} must be a boolean")
    return value


def _validate_optional_bool(model_id: str, field_name: str, value: Any) -> bool | None:
    if value is None:
        return None
    return _validate_bool(model_id, field_name, value)


def _validate_max_concurrency(model_id: str, value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidModelConfig(f"model {model_id!r}: max_concurrency must be a positive integer or null")
    return value


def _parse_entry(model_id: str, entry: Mapping[str, Any]) -> tuple[ModelSpec, str, str]:
    if not isinstance(entry, Mapping):
        raise InvalidModelConfig(f"model {model_id!r}: entry must be a mapping")
    for key in entry:
        if not isinstance(key, str) or key not in _ENTRY_FIELDS:
            raise InvalidModelConfig(f"model {model_id!r}: unknown field {_safe_name(key)}")

    if "id" in entry and entry["id"] != model_id:
        raise InvalidModelConfig(f"model {model_id!r}: id field does not match its mapping key")

    api_key = _validate_api_key(model_id, entry.get("api_key", ""))
    model_name = _validate_model_name(model_id, entry.get("model"))
    display_name = _validate_display_name(model_id, entry.get("display_name"), default=model_name)
    url = _validate_url(model_id, entry)
    adapter = _validate_adapter(model_id, entry, url)
    roles = _validate_roles(model_id, entry["roles"]) if "roles" in entry else ("judge",)
    enabled = _validate_bool(model_id, "enabled", entry["enabled"]) if "enabled" in entry else True
    declared_default = _validate_optional_bool(model_id, "thinking_default", entry.get("thinking_default"))
    declared_supported = _validate_optional_bool(model_id, "thinking_supported", entry.get("thinking_supported"))
    max_concurrency = _validate_max_concurrency(model_id, entry.get("max_concurrency"))

    legacy_id = model_id in LEGACY_PROVIDERS
    # Specialized legacy adapters implement the private thinking protocols.
    # The standard compatible adapter never sends vendor-private fields, so it
    # must be declared thinking-capable explicitly to opt in.
    thinking_supported = (
        declared_supported if declared_supported is not None else (adapter in LEGACY_PROVIDERS)
    )
    default_requested = declared_default if declared_default is not None else legacy_id
    thinking_default = bool(default_requested and thinking_supported)

    spec = ModelSpec(
        id=model_id,
        display_name=display_name,
        adapter=adapter,
        model=model_name,
        roles=roles,
        enabled=enabled,
        thinking_default=thinking_default,
        thinking_supported=thinking_supported,
        max_concurrency=max_concurrency,
    )
    # The registry combines these non-exported values with the resolved thinking
    # policy inside a redacted, immutable ClientBinding.
    return spec, url, api_key


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class ModelRegistry:
    """Loaded model declarations plus process-local private client bindings."""

    def __init__(
        self,
        specs: Sequence[ModelSpec],
        bindings: Mapping[str, ClientBinding],
        *,
        thinking_env: Mapping[str, Any] | None = None,
    ) -> None:
        spec_tuple = tuple(specs)
        ids = [spec.id for spec in spec_tuple]
        if len(ids) != len(set(ids)):
            raise InvalidModelConfig("duplicate model id in registry")
        self._specs: tuple[ModelSpec, ...] = spec_tuple
        self._by_id: Mapping[str, ModelSpec] = MappingProxyType({s.id: s for s in spec_tuple})
        self._bindings: Mapping[str, ClientBinding] = MappingProxyType(dict(bindings))
        # Only the non-secret thinking toggles are retained for later snapshot
        # resolution (F3-02); never keep the whole environment mapping.
        self._thinking_env: Mapping[str, Any] = MappingProxyType(dict(thinking_env or {}))

    def __repr__(self) -> str:
        return f"ModelRegistry(models={len(self._specs)})"

    def __str__(self) -> str:
        return self.__repr__()

    @property
    def thinking_env(self) -> Mapping[str, Any]:
        """Non-secret snapshot of legacy ``*_THINKING`` values seen at load time."""
        return self._thinking_env

    @property
    def specs(self) -> tuple[ModelSpec, ...]:
        """All declared model specs in config order (immutable)."""
        return self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def __iter__(self):
        return iter(self._specs)

    def model_ids(self) -> tuple[str, ...]:
        return tuple(spec.id for spec in self._specs)

    def get_spec(self, model_id: str) -> ModelSpec | None:
        """Return the declared spec by instance id, or ``None`` if unknown."""
        if not isinstance(model_id, str):
            return None
        return self._by_id.get(model_id)

    def public_models(
        self, *, roles_by_id: Mapping[str, Sequence[str]] | None = None
    ) -> list[dict[str, Any]]:
        """Non-secret projection safe for settings/UI/snapshots (no key or URL)."""
        return [
            {
                "id": spec.id,
                "display_name": spec.display_name,
                "adapter": spec.adapter,
                "model": spec.model,
                "roles": list(effective_roles(spec, roles_by_id)),
                "enabled": spec.enabled,
                "thinking_default": spec.thinking_default,
                "thinking_supported": spec.thinking_supported,
                "max_concurrency": spec.max_concurrency,
            }
            for spec in self._specs
        ]

    def _is_configured(self, model_id: str) -> bool:
        binding = self._bindings.get(model_id)
        return bool(binding is not None and binding.api_key.strip())

    def enabled_judge_ids(
        self,
        mock: bool = False,
        *,
        roles_by_id: Mapping[str, Sequence[str]] | None = None,
    ) -> tuple[str, ...]:
        """Enabled judge-capable instance ids in config order.

        Real mode requires a non-empty local api_key; mock mode accepts any
        declared enabled judge because MockLLMClient needs no credential.
        """
        result: list[str] = []
        for spec in self._specs:
            if not spec.enabled or "judge" not in effective_roles(spec, roles_by_id):
                continue
            if not mock and not self._is_configured(spec.id):
                continue
            result.append(spec.id)
        return tuple(result)

    def select_judges(
        self,
        requested: Sequence[str] | None,
        mock: bool = False,
        *,
        roles_by_id: Mapping[str, Sequence[str]] | None = None,
    ) -> tuple[str, ...]:
        """Resolve explicit candidate ids, or the enabled default set when None.

        An explicit request must be a non-empty subset of enabled, configured
        judge instances; any invalid id raises :class:`InvalidModelSelection`
        and never falls back to the default panel.
        """
        if requested is None:
            return self.enabled_judge_ids(mock=mock, roles_by_id=roles_by_id)
        if isinstance(requested, (str, bytes)) or not isinstance(requested, Sequence):
            raise InvalidModelSelection("requested judges must be a non-empty sequence of model ids")
        if len(requested) == 0:
            raise InvalidModelSelection("requested judges must not be empty")
        selected: list[str] = []
        for raw in requested:
            if not isinstance(raw, str) or not raw:
                raise InvalidModelSelection("invalid judge model id in requested judges")
            spec = self._by_id.get(raw)
            label = _safe_name(raw)
            if spec is None:
                raise InvalidModelSelection(f"unknown judge model: {label}")
            if not spec.enabled:
                raise InvalidModelSelection(f"judge model is disabled: {label}")
            if "judge" not in effective_roles(spec, roles_by_id):
                raise InvalidModelSelection(f"model does not have the judge role: {label}")
            if not mock and not self._is_configured(raw):
                raise InvalidModelSelection(f"judge model is not configured (missing api_key): {label}")
            if raw not in selected:
                selected.append(raw)
        return tuple(selected)

    def client_binding(self, model_id: str) -> ClientBinding:
        """Return the process-local immutable binding for an enabled instance."""
        if not isinstance(model_id, str):
            raise InvalidModelSelection("model id must be a string")
        spec = self._by_id.get(model_id)
        label = _safe_name(model_id)
        if spec is None:
            raise InvalidModelSelection(f"unknown model: {label}")
        if not spec.enabled:
            raise InvalidModelSelection(f"model is disabled: {label}")
        binding = self._bindings.get(model_id)
        if binding is None:  # defensive: construction always creates one
            raise InvalidModelSelection(f"model binding unavailable: {label}")
        return binding

    def is_configured(self, model_id: str) -> bool:
        """Whether an enabled known instance has a non-empty local API key.

        Only a boolean is exposed; the key itself never leaves the registry.
        """
        if not isinstance(model_id, str):
            return False
        spec = self._by_id.get(model_id)
        if spec is None or not spec.enabled:
            return False
        return self._is_configured(model_id)

    def build_task_snapshot(
        self,
        *,
        requested_judges: Sequence[str] | None = None,
        runtime_settings: Any = None,
        mock: bool = False,
        policy: RacePolicy | None = None,
    ) -> "TaskModelSnapshot":
        """Freeze this registry + runtime settings into a task snapshot (F3-02).

        - ``requested_judges``: explicit candidate ids (order preserved, deduped);
          ``None`` selects all enabled+available judge instances. Explicit invalid
          requests raise :class:`InvalidModelSelection` and never fall back.
        - ``runtime_settings``: optional ``RuntimeSettings``-like object (or plain
          mapping) with per-instance ``model`` / ``thinking`` overrides. ``None``
          means no overrides; this method never reads the settings file itself.
        - ``mock``: mock mode accepts declared enabled instances without keys and
          never invents models that are not declared in the registry.
        - ``policy``: immutable racing policy copied into the snapshot (``None``
          uses :class:`RacePolicy` defaults).

        All effective values (including thinking and the private, process-local
        :class:`ClientBinding` copies) are captured at build time. Neither this
        registry nor any older snapshot is mutated afterwards; no process
        environment variable is read or written here.
        """
        from app.model_snapshot import (
            AUXILIARY_ROLES,
            SelectedModel,
            TaskModelSnapshot,
            compute_snapshot_revision,
            resolve_role_chains,
            runtime_override_for,
            runtime_roles_for,
        )

        if policy is None:
            policy = RacePolicy()
        if not isinstance(policy, RacePolicy):
            raise InvalidModelConfig("policy must be a RacePolicy instance")
        mock_flag = bool(mock)

        roles_by_id: dict[str, tuple[str, ...]] = {}
        for spec in self._specs:
            override_roles = runtime_roles_for(runtime_settings, spec.id)
            if override_roles is not None:
                roles_by_id[spec.id] = override_roles

        candidates = self.select_judges(
            requested_judges, mock=mock_flag, roles_by_id=roles_by_id
        )
        if not candidates:
            raise InvalidModelConfig(
                "no available judge model: configure at least one enabled judge instance with "
                "a non-empty api_key in the local model registry, or enable mock mode"
            )
        role_chains = resolve_role_chains(self, mock=mock_flag, roles_by_id=roles_by_id)

        selected_ids: list[str] = []
        for model_id in list(candidates) + [
            member for role in AUXILIARY_ROLES for member in role_chains[role]
        ]:
            if model_id not in selected_ids:
                selected_ids.append(model_id)
        selected_set = set(selected_ids)

        models: dict[str, SelectedModel] = {}
        thinking_by_id: dict[str, bool] = {}
        bindings: dict[str, ClientBinding] = {}
        # Registry config order for the public models mapping (deterministic).
        for spec in self._specs:
            if spec.id not in selected_set:
                continue
            override_model, override_thinking = runtime_override_for(runtime_settings, spec.id)
            effective_model = override_model if override_model is not None else spec.model
            effective_thinking = resolve_thinking(
                spec, override_thinking, env=self._thinking_env
            )
            models[spec.id] = SelectedModel(
                id=spec.id,
                display_name=(
                    effective_model if spec.display_name == spec.model else spec.display_name
                ),
                adapter=spec.adapter,
                model=effective_model,
                roles=effective_roles(spec, roles_by_id),
                thinking=effective_thinking,
                thinking_supported=spec.thinking_supported,
                thinking_default=spec.thinking_default,
                max_concurrency=spec.max_concurrency,
                enabled=spec.enabled,
            )
            thinking_by_id[spec.id] = effective_thinking
            base_binding = self._bindings.get(spec.id)
            if base_binding is None:  # defensive: construction always creates one
                raise InvalidModelConfig(f"model binding unavailable: {_safe_name(spec.id)}")
            # Fresh immutable copy with task-effective model name/thinking; the
            # registry's original binding and other snapshots stay untouched.
            bindings[spec.id] = replace(
                base_binding, model=effective_model, thinking=effective_thinking
            )

        revision = compute_snapshot_revision(
            models=models,
            judge_candidates=candidates,
            roles=role_chains,
            policy=policy,
        )
        return TaskModelSnapshot(
            revision=revision,
            models=models,
            judge_candidates=candidates,
            roles=role_chains,
            policy=policy,
            thinking_by_id=thinking_by_id,
            bindings=bindings,
        )


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _iter_document_entries(data: Any) -> list[tuple[str, Mapping[str, Any]]]:
    """Normalise supported YAML document shapes into (id, mapping) pairs."""
    if data is None:
        raise InvalidModelConfig("model config is empty")
    if isinstance(data, list):
        return _iter_model_container(data)
    if not isinstance(data, Mapping):
        raise InvalidModelConfig("model config must be a mapping or list")

    containers = [key for key in _MODEL_CONTAINER_KEYS if key in data]
    if containers:
        for key in data:
            if key not in _TOP_LEVEL_META and key not in _MODEL_CONTAINER_KEYS:
                raise InvalidModelConfig(f"unknown top-level key {_safe_name(key)} in model config")
        if len(containers) > 1:
            raise InvalidModelConfig("model config must use only one of 'models' or 'providers'")
        if "version" in data:
            version = data["version"]
            if version not in (1, "1") or isinstance(version, bool):
                raise InvalidModelConfig("unsupported model config version (expected 1)")
        return _iter_model_container(data[containers[0]])

    # Top-level direct mapping: model_id -> entry (optionally with a version key).
    direct = {key: value for key, value in data.items() if key != "version"}
    if "version" in data:
        version = data["version"]
        if version not in (1, "1") or isinstance(version, bool):
            raise InvalidModelConfig("unsupported model config version (expected 1)")
    if not direct:
        raise InvalidModelConfig("model config defines no models")
    return _iter_model_container(direct)


def _iter_model_container(container: Any) -> list[tuple[str, Mapping[str, Any]]]:
    entries: list[tuple[str, Mapping[str, Any]]] = []
    seen: set[str] = set()
    if isinstance(container, Mapping):
        iterable = container.items()
        for key, entry in iterable:
            if not isinstance(key, str) or not _ID_PATTERN.match(key):
                raise InvalidModelConfig(
                    "invalid model id; expected 1-64 chars of letters, digits, '.', '_' or '-' starting alphanumeric"
                )
            model_id = key
            if not isinstance(entry, Mapping):
                raise InvalidModelConfig(f"model {model_id!r}: entry must be a mapping")
            if "id" in entry and entry["id"] != model_id:
                raise InvalidModelConfig(f"model {model_id!r}: id field does not match its mapping key")
            if model_id in seen:
                raise InvalidModelConfig(f"duplicate model id {model_id!r}")
            seen.add(model_id)
            entries.append((model_id, entry))
        return entries

    if isinstance(container, list):
        for index, entry in enumerate(container):
            if not isinstance(entry, Mapping):
                raise InvalidModelConfig(f"model entry #{index + 1} must be a mapping")
            if "id" not in entry:
                raise InvalidModelConfig(f"model entry #{index + 1} is missing id")
            model_id = _validate_model_id(entry["id"])
            if model_id in seen:
                raise InvalidModelConfig(f"duplicate model id {model_id!r}")
            seen.add(model_id)
            entries.append((model_id, entry))
        if not entries:
            return []
        return entries

    raise InvalidModelConfig("'models' must be a mapping or list of entries")


def _read_text(path: Path, *, missing_is_error: bool) -> str | None:
    try:
        is_file = path.is_file()
    except OSError:
        is_file = False
    if not is_file:
        if not missing_is_error:
            # Default path only: missing OR non-regular (for example the
            # root-owned directory Docker auto-creates for a short bind mount
            # when backend/models.yaml was not created) both mean "no file",
            # so legacy .env-only startup keeps working.
            return None
        try:
            exists = path.exists()
        except OSError:
            exists = False
        if exists:
            raise InvalidModelConfig("model config path is not a regular file")
        raise InvalidModelConfig(f"model config file not found: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise InvalidModelConfig("model config file is not valid UTF-8") from None
    except OSError:
        raise InvalidModelConfig("model config file could not be read") from None


def _env_text(source: Mapping[str, Any], name: str, default: str) -> str:
    raw = source.get(name, _MISSING)
    if raw is _MISSING or raw is None:
        return default
    text = str(raw).strip()
    return text or default


def _legacy_env_entries(source: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """Synthesise the old three identifiers from process env when no file exists."""
    raw_judges = source.get("JUDGE_PROVIDERS", _MISSING)
    if raw_judges is _MISSING or raw_judges is None:
        listed = set(LEGACY_PROVIDERS)
    else:
        listed = {part.strip().lower() for part in str(raw_judges).split(",") if part.strip()}
    entries: list[tuple[str, Mapping[str, Any]]] = []
    for provider in LEGACY_PROVIDERS:
        api_key = source.get(LEGACY_API_KEY_ENV[provider], "")
        entries.append((
            provider,
            {
                "api_key": "" if api_key is None else str(api_key).strip(),
                "model": _env_text(source, LEGACY_MODEL_ENV[provider], LEGACY_DEFAULT_MODELS[provider]),
                "url": _env_text(source, LEGACY_BASE_URL_ENV[provider], LEGACY_DEFAULT_BASE_URLS[provider]),
                "enabled": provider in listed,
            },
        ))
    return entries


def _resolve_config_path(
    path: Path | str | None,
    source: Mapping[str, Any],
) -> tuple[Path, bool]:
    """Return (path, missing_is_error)."""
    if path is not None:
        return Path(path), True
    override = source.get("ICD_MODELS_CONFIG", _MISSING)
    if override is not _MISSING and override is not None and str(override).strip():
        return Path(str(override).strip()), True
    return DEFAULT_MODELS_PATH, False


def _build_registry(
    entries: Sequence[tuple[str, Mapping[str, Any]]],
    source_env: Mapping[str, Any],
) -> ModelRegistry:
    specs: list[ModelSpec] = []
    bindings: dict[str, ClientBinding] = {}
    for model_id, entry in entries:
        spec, base_url, api_key = _parse_entry(model_id, entry)
        if spec.id in bindings:
            raise InvalidModelConfig(f"duplicate model id {spec.id!r}")
        binding = ClientBinding(
            model_id=spec.id,
            adapter=spec.adapter,
            model=spec.model,
            base_url=base_url,
            api_key=api_key,
            thinking=resolve_thinking(spec, None, env=source_env),
        )
        specs.append(spec)
        bindings[spec.id] = binding
    thinking_env = {
        env_name: source_env[env_name]
        for env_name in LEGACY_THINKING_ENV.values()
        if env_name in source_env
    }
    return ModelRegistry(specs, bindings, thinking_env=thinking_env)


def load_registry(
    path: Path | None = None,
    env: Mapping[str, Any] | None = None,
) -> ModelRegistry:
    """Load model instances from ``models.yaml`` using only the supplied env mapping.

    ``env={}`` completely isolates loading from process environment; ``env=None``
    reads ``os.environ``. Never loads ``.env`` files or reads any external handoff
    directory. Credentials are wrapped into redacted :class:`ClientBinding`s.
    A missing or non-regular default path falls back to legacy env configuration.
    """
    source_env: Mapping[str, Any] = os.environ if env is None else env
    config_path, missing_is_error = _resolve_config_path(path, source_env)
    text = _read_text(config_path, missing_is_error=missing_is_error)
    if text is None:
        entries = _legacy_env_entries(source_env)
    else:
        data = _load_yaml_text(text)
        entries = _iter_document_entries(data)
    return _build_registry(entries, source_env)


__all__ = [
    "ClientBinding",
    "DEFAULT_MODELS_PATH",
    "InvalidModelConfig",
    "InvalidModelSelection",
    "LEGACY_API_KEY_ENV",
    "LEGACY_BASE_URL_ENV",
    "LEGACY_DEFAULT_BASE_URLS",
    "LEGACY_DEFAULT_MODELS",
    "LEGACY_MODEL_ENV",
    "LEGACY_PROVIDERS",
    "LEGACY_THINKING_ENV",
    "ModelRegistry",
    "ModelSpec",
    "SUPPORTED_ADAPTERS",
    "VALID_ROLES",
    "effective_roles",
    "legacy_thinking_enabled",
    "load_registry",
    "resolve_thinking",
]
