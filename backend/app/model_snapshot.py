# -*- coding: utf-8 -*-
"""任务级模型快照（F3-02）：冻结有效绑定、候选、角色链、思考与竞速策略。

设计要点：
- :class:`TaskModelSnapshot` 是冻结值对象。公开字段（``models`` /
  ``judge_candidates`` / ``roles`` / ``policy`` / ``thinking_by_id`` /
  ``revision``）可安全序列化；:meth:`TaskModelSnapshot.public_dict` 只做白名单
  投影，不含 API Key、base URL/URL、主机名或路径。
- 进程内私有 ``bindings`` 在构造快照时从注册表捕获为不可变
  :class:`ClientBinding` 副本（实际模型名与思考值已按运行时覆盖冻结），不参与
  ``repr`` 与相等比较，也不进入 ``public_dict`` / 缓存键 / 后续任务元数据；仅
  :meth:`TaskModelSnapshot.resolve_client` 供当前进程执行使用。
- 思考解析只调用 :func:`app.model_registry.resolve_thinking`（唯一权威）；本模块
  不重复实现旧/新模型默认规则，也不读取或改写进程环境变量。

本模块保持中立：只依赖标准库、:mod:`app.model_registry` 与
:mod:`app.race_policy`，不导入任何 V4 模块。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from app.model_registry import (
    ClientBinding,
    InvalidModelConfig,
    InvalidModelSelection,
    ModelRegistry,
    ModelSpec,
)
from app.race_policy import RacePolicy

#: 辅助角色（按此顺序投影）；``judge_panel`` 由 ``judge_candidates`` 表达。
AUXILIARY_ROLES: tuple[str, ...] = ("labeler", "reviewer", "narrator")
#: 旧配置默认角色优先保留的 DeepSeek 实例标识。
DEFAULT_DEEPSEEK_ID = "deepseek"
#: 运行时可覆盖模型名的长度上限（与 RuntimeSettings 存储校验一致）。
MAX_OVERRIDE_MODEL_LENGTH = 200

_SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _safe_label(value: Any) -> str:
    if isinstance(value, str) and _SAFE_ID_PATTERN.match(value):
        return repr(value)
    return "<invalid>"


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _dedupe(ids: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for model_id in ids:
        if model_id not in seen:
            seen.add(model_id)
            ordered.append(model_id)
    return tuple(ordered)


@dataclass(frozen=True)
class SelectedModel:
    """快照内一个被选中模型的公开描述（绝不含密钥/端点）。

    ``max_concurrency`` 是该实例声明的有效每模型并发上限（``None`` 表示未声明，
    由全局在飞额度约束）。``thinking`` 是按任务冻结后的有效思考开关。
    """

    id: str
    display_name: str
    adapter: str
    model: str
    roles: tuple[str, ...] = ("judge",)
    thinking: bool = False
    thinking_supported: bool = False
    thinking_default: bool = False
    max_concurrency: int | None = None
    enabled: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("SelectedModel.id must be a non-empty string")
        if not isinstance(self.display_name, str) or not self.display_name:
            raise ValueError("SelectedModel.display_name must be a non-empty string")
        if not isinstance(self.adapter, str) or not self.adapter:
            raise ValueError("SelectedModel.adapter must be a non-empty string")
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("SelectedModel.model must be a non-empty string")
        if isinstance(self.roles, (str, bytes)) or not isinstance(self.roles, Sequence):
            raise ValueError("SelectedModel.roles must be a sequence of role names")
        roles = tuple(self.roles)
        if not roles or any(not isinstance(role, str) or not role for role in roles):
            raise ValueError("SelectedModel.roles must be a non-empty sequence of strings")
        if len(set(roles)) != len(roles):
            raise ValueError("SelectedModel.roles must not contain duplicates")
        object.__setattr__(self, "roles", roles)
        if not isinstance(self.thinking, bool):
            raise ValueError("SelectedModel.thinking must be a boolean")
        if not isinstance(self.thinking_supported, bool):
            raise ValueError("SelectedModel.thinking_supported must be a boolean")
        if not isinstance(self.thinking_default, bool):
            raise ValueError("SelectedModel.thinking_default must be a boolean")
        if self.max_concurrency is not None:
            if (isinstance(self.max_concurrency, bool)
                    or not isinstance(self.max_concurrency, int)
                    or self.max_concurrency < 1):
                raise ValueError("SelectedModel.max_concurrency must be a positive integer or None")
        if not isinstance(self.enabled, bool):
            raise ValueError("SelectedModel.enabled must be a boolean")

    def to_public_dict(self) -> dict[str, Any]:
        """Fresh whitelist projection (safe to serialize; no secrets/endpoints)."""
        return {
            "id": self.id,
            "display_name": self.display_name,
            "adapter": self.adapter,
            "model": self.model,
            "roles": list(self.roles),
            "thinking": self.thinking,
            "thinking_supported": self.thinking_supported,
            "thinking_default": self.thinking_default,
            "max_concurrency": self.max_concurrency,
            "enabled": self.enabled,
        }


def _freeze_roles(roles: Any, models: Mapping[str, SelectedModel]) -> Mapping[str, tuple[str, ...]]:
    if not isinstance(roles, Mapping):
        raise ValueError("roles must be a mapping of role name to ordered model ids")
    expected = set(AUXILIARY_ROLES)
    keys = set(roles.keys())
    missing = sorted(expected - keys)
    extra = sorted(str(key) for key in keys - expected)
    if missing:
        raise ValueError(f"roles missing auxiliary roles: {', '.join(missing)}")
    if extra:
        raise ValueError(f"roles has unknown roles: {', '.join(extra)}")
    frozen: dict[str, tuple[str, ...]] = {}
    for role in AUXILIARY_ROLES:
        raw_chain = roles[role]
        if isinstance(raw_chain, (str, bytes)) or not isinstance(raw_chain, Sequence):
            raise ValueError(f"roles[{role!r}] must be a non-empty sequence of model ids")
        chain = tuple(raw_chain)
        if not chain:
            raise ValueError(f"roles[{role!r}] must not be empty")
        for model_id in chain:
            if not isinstance(model_id, str) or model_id not in models:
                raise ValueError(f"roles[{role!r}] references a model outside the snapshot")
        if len(set(chain)) != len(chain):
            raise ValueError(f"roles[{role!r}] must not contain duplicates")
        frozen[role] = chain
    return MappingProxyType(frozen)


@dataclass(frozen=True)
class TaskModelSnapshot:
    """一个任务在启动时冻结的有效模型配置。

    公开字段按内容参与相等比较；私有 ``bindings`` 设置 ``repr=False`` 与
    ``compare=False``，既不出现在 ``repr``/公开比较里，也不能被 JSON 序列化。
    """

    revision: str
    models: Mapping[str, SelectedModel]
    judge_candidates: tuple[str, ...]
    roles: Mapping[str, tuple[str, ...]]
    policy: RacePolicy
    thinking_by_id: Mapping[str, bool]
    bindings: Mapping[str, ClientBinding] = field(
        default_factory=dict, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if not isinstance(self.revision, str) or not self.revision.strip():
            raise ValueError("revision must be a non-empty string")
        if not isinstance(self.policy, RacePolicy):
            raise ValueError("policy must be a RacePolicy instance")

        if not isinstance(self.models, Mapping) or not self.models:
            raise ValueError("models must be a non-empty mapping")
        frozen_models: dict[str, SelectedModel] = {}
        for model_id, selected in self.models.items():
            if not isinstance(model_id, str) or not isinstance(selected, SelectedModel):
                raise ValueError("models must map model ids to SelectedModel values")
            if selected.id != model_id:
                raise ValueError("models key must match SelectedModel.id")
            frozen_models[model_id] = selected
        frozen_models_proxy = MappingProxyType(frozen_models)
        object.__setattr__(self, "models", frozen_models_proxy)

        raw_candidates = self.judge_candidates
        if isinstance(raw_candidates, (str, bytes)) or not isinstance(raw_candidates, Sequence):
            raise ValueError("judge_candidates must be a non-empty sequence of model ids")
        candidates = tuple(raw_candidates)
        if not candidates:
            raise ValueError("judge_candidates must not be empty")
        if len(set(candidates)) != len(candidates):
            raise ValueError("judge_candidates must not contain duplicates")
        for model_id in candidates:
            if not isinstance(model_id, str) or model_id not in frozen_models_proxy:
                raise ValueError("judge_candidates references a model outside the snapshot")
        object.__setattr__(self, "judge_candidates", candidates)

        frozen_roles = _freeze_roles(self.roles, frozen_models_proxy)
        object.__setattr__(self, "roles", frozen_roles)

        if not isinstance(self.thinking_by_id, Mapping):
            raise ValueError("thinking_by_id must be a mapping")
        if set(self.thinking_by_id.keys()) != set(frozen_models_proxy.keys()):
            raise ValueError("thinking_by_id must cover exactly the snapshot models")
        frozen_thinking: dict[str, bool] = {}
        for model_id, selected in frozen_models_proxy.items():
            value = self.thinking_by_id[model_id]
            if not isinstance(value, bool):
                raise ValueError("thinking_by_id values must be booleans")
            if value != selected.thinking:
                raise ValueError("thinking_by_id must match SelectedModel.thinking")
            frozen_thinking[model_id] = value
        object.__setattr__(self, "thinking_by_id", MappingProxyType(frozen_thinking))

        raw_bindings = {} if self.bindings is None else self.bindings
        if not isinstance(raw_bindings, Mapping):
            raise ValueError("bindings must be a mapping")
        frozen_bindings: dict[str, ClientBinding] = {}
        for model_id, binding in raw_bindings.items():
            if model_id not in frozen_models_proxy:
                raise ValueError("bindings may only cover models selected in this snapshot")
            if not isinstance(binding, ClientBinding):
                raise ValueError("bindings values must be ClientBinding instances")
            selected = frozen_models_proxy[model_id]
            if (binding.model_id != model_id
                    or binding.adapter != selected.adapter
                    or binding.model != selected.model
                    or binding.thinking != frozen_thinking[model_id]):
                raise ValueError("binding does not match the frozen effective model configuration")
            frozen_bindings[model_id] = binding
        object.__setattr__(self, "bindings", MappingProxyType(frozen_bindings))

    def __hash__(self) -> int:
        """Hash by public content revision; private bindings never participate.

        Equal snapshots always share ``revision`` (it is part of equality), so
        this stays consistent with ``__eq__`` while keeping the value usable as
        a mapping key without touching credentials.
        """
        return hash(self.revision)

    # -- private process-local access -------------------------------------
    def resolve_client(self, model_id: str) -> ClientBinding:
        """Return the frozen process-local binding for a selected model.

        Only ids present in this snapshot are served; unknown/unselected ids and
        snapshots constructed without bindings raise :class:`InvalidModelSelection`.
        The returned binding's repr redacts credentials and endpoint.
        """
        if not isinstance(model_id, str) or model_id not in self.models:
            raise InvalidModelSelection(
                f"model is not part of this task snapshot: {_safe_label(model_id)}"
            )
        binding = self.bindings.get(model_id)
        if binding is None:
            raise InvalidModelSelection(
                f"model binding unavailable in this process for: {_safe_label(model_id)}"
            )
        return binding

    def effective_model_limits(self) -> Mapping[str, int | None]:
        """Per-model concurrency declarations frozen for this task's scheduler."""
        return MappingProxyType({
            model_id: selected.max_concurrency
            for model_id, selected in self.models.items()
        })

    # -- public whitelist projection --------------------------------------
    def public_dict(self) -> dict[str, Any]:
        """JSON-serializable whitelist projection (fresh copy; never secrets)."""
        return {
            "revision": self.revision,
            "models": {
                model_id: self.models[model_id].to_public_dict()
                for model_id in self.models
            },
            "judge_candidates": list(self.judge_candidates),
            "roles": {
                role: list(self.roles[role])
                for role in AUXILIARY_ROLES
            },
            "policy": self.policy.to_dict(),
            "thinking_by_id": dict(self.thinking_by_id),
        }


# ---------------------------------------------------------------------------
# Role resolution & revision helpers (used by ModelRegistry.build_task_snapshot)
# ---------------------------------------------------------------------------


def _role_is_available(registry: ModelRegistry, spec: ModelSpec, mock: bool) -> bool:
    if not spec.enabled:
        return False
    if mock:
        return True
    return registry.is_configured(spec.id)


def resolve_role_chains(
    registry: ModelRegistry,
    *,
    mock: bool = False,
    roles_by_id: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Resolve ordered, de-duplicated, non-empty fallback chains per role.

    Rules (ADR-016 D2 / spec §3.3):

    1. A model is eligible when it is enabled and available (mock mode: declared;
       real mode: non-empty local API key).
    2. If one or more eligible models explicitly declare the role in the registry
       (``roles: [...]``), they form the chain in registry config order. Explicit
       declarations therefore take precedence over legacy defaults.
    3. Otherwise (legacy simple configs that only declare ``judge``) the default
       chain is all eligible models in config order with the legacy ``deepseek``
       instance hoisted first. If no ``deepseek`` instance is available the first
       enabled eligible instance naturally leads.
    4. If no eligible model exists at all, raise :class:`InvalidModelConfig` with a
       clear, secret-free configuration error.

    ``roles_by_id`` optionally overrides each instance's declared roles with
    effective runtime roles (settings.json). The chain order is always the
    registry config order, regardless of how roles are listed.
    """
    specs = tuple(registry.specs)
    eligible = [spec for spec in specs if _role_is_available(registry, spec, mock)]

    def effective_roles(spec: ModelSpec) -> tuple[str, ...]:
        if roles_by_id is not None and spec.id in roles_by_id:
            return tuple(roles_by_id[spec.id])
        return tuple(spec.roles)

    chains: dict[str, tuple[str, ...]] = {}
    for role in AUXILIARY_ROLES:
        declared = [spec.id for spec in eligible if role in effective_roles(spec)]
        if declared:
            chain = _dedupe(declared)
        else:
            available_ids = [spec.id for spec in eligible]
            if not available_ids:
                raise InvalidModelConfig(
                    f"no available model for role {role!r}: configure at least one enabled "
                    "model with a non-empty api_key in the local model registry, "
                    "or enable mock mode"
                )
            if DEFAULT_DEEPSEEK_ID in available_ids:
                available_ids = [DEFAULT_DEEPSEEK_ID] + [
                    model_id for model_id in available_ids if model_id != DEFAULT_DEEPSEEK_ID
                ]
            chain = _dedupe(available_ids)
        if not chain:  # defensive: validation demands non-empty chains
            raise InvalidModelConfig(f"role {role!r} resolved to an empty fallback chain")
        chains[role] = chain
    return chains


def build_run_snapshot(
    registry: ModelRegistry,
    *,
    requested_judges: Sequence[str] | None = None,
    runtime_settings: Any = None,
    mock: bool = False,
    degradation_config: Any = None,
) -> "TaskModelSnapshot":
    """Shared runner/CLI execution-start assembly (F3-02).

    ``degradation_config`` is any ``DegradationConfig``-like object; its values
    are copied through :meth:`RacePolicy.from_degradation_config` (``None`` uses
    the immutable policy defaults). No environment variable is read here.
    """
    policy = (
        RacePolicy()
        if degradation_config is None
        else RacePolicy.from_degradation_config(degradation_config)
    )
    requested = list(requested_judges) if requested_judges else None
    return registry.build_task_snapshot(
        requested_judges=requested,
        runtime_settings=runtime_settings,
        mock=bool(mock),
        policy=policy,
    )


def _runtime_override_entry(runtime_settings: Any, model_id: str) -> Any:
    if runtime_settings is None:
        return None
    container = getattr(runtime_settings, "models", None)
    if container is None:
        if isinstance(runtime_settings, Mapping):
            # Accept either a direct ``{model_id: override}`` mapping or the
            # public projection produced by ``RuntimeSettings.to_dict()``
            # (which wraps overrides under a ``models`` key with metadata).
            nested = runtime_settings.get("models")
            if isinstance(nested, Mapping) and any(
                key in runtime_settings for key in ("schema_version", "customized", "updated_at")
            ):
                container = nested
            else:
                container = runtime_settings
        else:
            raise InvalidModelConfig("runtime_settings must expose a 'models' mapping")
    if not isinstance(container, Mapping):
        raise InvalidModelConfig("runtime_settings.models must be a mapping")
    return container.get(model_id)


def runtime_roles_for(runtime_settings: Any, model_id: str) -> tuple[str, ...] | None:
    """Read the per-instance ``roles`` override (``None`` = no role override)."""
    override = _runtime_override_entry(runtime_settings, model_id)
    if override is None:
        return None
    if isinstance(override, Mapping):
        raw = override.get("roles")
    else:
        raw = getattr(override, "roles", None)
    if raw is None:
        return None
    if isinstance(raw, (str, bytes)):
        raise InvalidModelConfig("runtime roles override must be a sequence of role names")
    try:
        roles = tuple(raw)
    except TypeError:
        raise InvalidModelConfig("runtime roles override must be a sequence of role names") from None
    return roles


def runtime_override_for(runtime_settings: Any, model_id: str) -> tuple[str | None, bool | None]:
    """Read ``(model, thinking)`` overrides for one instance, duck-typed.

    Accepts a ``RuntimeSettings``-like object exposing ``.models`` (mapping of
    id to objects with ``.model``/``.thinking``) or a plain mapping of id to
    mapping/object overrides. ``None`` means "no runtime overrides".
    """
    override = _runtime_override_entry(runtime_settings, model_id)
    if override is None:
        return None, None
    if isinstance(override, Mapping):
        model_name = override.get("model")
        thinking = override.get("thinking")
    else:
        model_name = getattr(override, "model", None)
        thinking = getattr(override, "thinking", None)
    if model_name is not None:
        if not isinstance(model_name, str):
            raise InvalidModelConfig(
                f"runtime model override for {_safe_label(model_id)} must be a string"
            )
        cleaned = model_name.strip()
        if (not cleaned or len(cleaned) > MAX_OVERRIDE_MODEL_LENGTH
                or _has_control_chars(cleaned)):
            raise InvalidModelConfig(
                f"runtime model override for {_safe_label(model_id)} is not a valid model name"
            )
        model_name = cleaned
    # ``thinking`` is handed to resolve_thinking unchanged so that the single
    # authority applies the legacy/new illegal-value fallback semantics.
    return model_name, thinking


def compute_snapshot_revision(
    *,
    models: Mapping[str, SelectedModel],
    judge_candidates: Sequence[str],
    roles: Mapping[str, tuple[str, ...]],
    policy: RacePolicy,
) -> str:
    """Content hash of canonical non-secret effective inputs.

    - Model entries are sorted by id (canonical), role chains keep their order.
    - Judge candidate order and role-chain order are preserved (order changes
      change the revision).
    - Thinking, effective model names, roles, limits and policy values all
      participate; credentials/endpoints never do.
    """
    canonical = {
        "schema": 1,
        "models": [models[model_id].to_public_dict() for model_id in sorted(models)],
        "judge_candidates": list(judge_candidates),
        "roles": {role: list(roles[role]) for role in sorted(roles)},
        "policy": policy.to_dict(),
    }
    text = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


__all__ = [
    "AUXILIARY_ROLES",
    "DEFAULT_DEEPSEEK_ID",
    "MAX_OVERRIDE_MODEL_LENGTH",
    "SelectedModel",
    "TaskModelSnapshot",
    "build_run_snapshot",
    "compute_snapshot_revision",
    "resolve_role_chains",
    "runtime_override_for",
    "runtime_roles_for",
]
