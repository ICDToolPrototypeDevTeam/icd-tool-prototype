# -*- coding: utf-8 -*-
"""运行时模型设置（F3-02）：非秘密动态 model/thinking/roles 覆盖。

存储位置不变：``OUTPUT_DIR/settings.json``（与历史结果同卷，容器重建不丢）。
新格式（schema_version=3）只保存已注册模型实例的 **非秘密** 覆盖：

.. code-block:: json

    {
      "schema_version": 3,
      "models": {
        "deepseek": {"model": "deepseek-chat", "thinking": false, "roles": ["judge", "reviewer"]},
        "gateway-judge": {"model": "gw-model"}
      },
      "updated_at": "2026-12-29T12:00:00+08:00"
    }

约束：
- 只接受 ``model``、``thinking`` 与 ``roles`` 三个字段；绝不接受、读取或写回
  ``api_key`` / ``url`` / ``base_url`` 等密钥或端点字段。密钥与端点只来自本地注册表。
- ``roles`` 是该实例的生效角色覆盖（非空子集：judge/labeler/reviewer/narrator）；
  回退链顺序始终按模型注册表实例顺序，与 roles 列表顺序无关。
- 旧 v1 文件（无 ``schema_version``，三个 ``*_model`` / ``*_thinking`` 字段）仍可
  读取；读取不改写文件，下一次保存时升级为 v3（只含非秘密 model/thinking/roles）。
  v1 文件中的未知顶层字段（即使被手工塞入密钥/URL）一律忽略且不会写回。
- 旧 key/url 等字段出现在 v2 结构中视为无效文件，整体回落为“无运行时覆盖”。
- 有效值解析统一交给 :mod:`app.model_registry` 的 ``resolve_thinking``；本模块
  只负责存储、校验、旧字段投影与旧调用路径的环境变量应用。
- 已冻结的任务快照不受保存影响：新设置只作用于此后构建的新快照。为兼容旧
  （尚未接入快照的）管线调用，保存/启动回读仍把旧三家有效模型名与思考开关
  写入对应的 ``DEEPSEEK_* / MINIMAX_* / QWEN_*`` 环境变量；动态新实例没有
  环境变量映射，也不改写任何环境变量。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Optional

from app.model_registry import (
    LEGACY_DEFAULT_MODELS,
    VALID_ROLES,
    ModelRegistry,
    ModelSpec,
    effective_roles,
    legacy_thinking_enabled,
    load_registry,
    resolve_thinking,
)

SETTINGS_FILE_NAME = "settings.json"
SETTINGS_SCHEMA_VERSION = 3

# 前端旧字段名 → (环境变量名, factory/注册表中的 provider 键)。顺序即页面展示顺序。
MODEL_FIELDS: dict[str, tuple[str, str]] = {
    "deepseek_model": ("DEEPSEEK_MODEL", "deepseek"),
    "minimax_model": ("MINIMAX_MODEL", "minimax"),
    "qwen_model": ("QWEN_MODEL", "qwen"),
}

# 旧思考模式开关：值为 bool，默认开启。旧 settings.json 缺这些字段时回落 env/默认。
THINKING_FIELDS: dict[str, tuple[str, str]] = {
    "deepseek_thinking": ("DEEPSEEK_THINKING", "deepseek"),
    "minimax_thinking": ("MINIMAX_THINKING", "minimax"),
    "qwen_thinking": ("QWEN_THINKING", "qwen"),
}

# 模型标识的上限：正常模型名远小于该值，超长基本是误粘贴
MAX_MODEL_NAME_LENGTH = 200

# 旧工厂默认模型名（与 app.v4.llm.factory.DEFAULT_MODELS 同源：注册表常量）。
DEFAULT_MODELS: dict[str, str] = dict(LEGACY_DEFAULT_MODELS)

# 服务器时区常为 UTC；updated_at 固定带东八区偏移，与历史结果的时间口径一致
_CN_TZ = timezone(timedelta(hours=8))

_ALLOWED_OVERRIDE_FIELDS = frozenset({"model", "thinking", "roles"})
_V2_TOP_LEVEL_FIELDS = frozenset({"schema_version", "models", "updated_at"})
_SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# RLock：更新函数持锁时内部还会读取当前设置（get_runtime_settings）。
_lock = threading.RLock()


class SettingsValidationError(ValueError):
    """设置不合法（未知/禁用模型，密钥或端点字段，模型名或开关类型不对等）。"""


@dataclass(frozen=True)
class ModelSettings:
    """旧接口 ``get_model_settings`` 的当前生效模型设置（旧字段投影）。

    ``customized=False`` 表示没有自定义落盘值；``updated_at`` 仅在自定义时为
    ISO 字符串。
    """

    deepseek_model: str
    minimax_model: str
    qwen_model: str
    deepseek_thinking: bool = True
    minimax_thinking: bool = True
    qwen_thinking: bool = True
    customized: bool = False
    updated_at: Optional[str] = None


@dataclass(frozen=True)
class ModelOverride:
    """单个模型实例的非秘密运行时覆盖；字段为 ``None`` 表示未覆盖。"""

    model: str | None = None
    thinking: bool | None = None
    roles: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.model is not None and not isinstance(self.model, str):
            raise ValueError("ModelOverride.model must be a string or None")
        if self.thinking is not None and not isinstance(self.thinking, bool):
            raise ValueError("ModelOverride.thinking must be a boolean or None")
        if self.roles is not None:
            if isinstance(self.roles, (str, bytes)) or not isinstance(self.roles, tuple):
                raise ValueError("ModelOverride.roles must be a tuple of role names or None")
            for role in self.roles:
                if not isinstance(role, str) or role not in VALID_ROLES:
                    raise ValueError("ModelOverride.roles contains an unsupported role")


@dataclass(frozen=True)
class RuntimeSettings:
    """已校验、已按注册表过滤的运行时覆盖集合（不可变）。

    ``models`` 只包含注册表中存在且启用的模型实例；没有键即“无覆盖”。
    """

    models: Mapping[str, ModelOverride] = field(default_factory=dict)
    customized: bool = False
    updated_at: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.models, Mapping):
            raise ValueError("RuntimeSettings.models must be a mapping")
        frozen: dict[str, ModelOverride] = {}
        for model_id, override in self.models.items():
            if not isinstance(model_id, str) or not isinstance(override, ModelOverride):
                raise ValueError("RuntimeSettings.models must map ids to ModelOverride values")
            frozen[model_id] = override
        object.__setattr__(self, "models", MappingProxyType(frozen))

    def override_for(self, model_id: str) -> ModelOverride:
        """Return the override for ``model_id`` (empty override when absent)."""
        value = self.models.get(model_id)
        return value if value is not None else ModelOverride()

    def to_dict(self) -> dict[str, Any]:
        """Fresh public projection of persisted data (never secrets/endpoints)."""
        models: dict[str, dict[str, Any]] = {}
        for model_id in sorted(self.models):
            override = self.models[model_id]
            entry: dict[str, Any] = {}
            if override.model is not None:
                entry["model"] = override.model
            if override.thinking is not None:
                entry["thinking"] = override.thinking
            if override.roles is not None:
                entry["roles"] = list(override.roles)
            if entry:
                models[model_id] = entry
        return {
            "schema_version": SETTINGS_SCHEMA_VERSION,
            "models": models,
            "customized": self.customized,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# Paths / lazy v4 indirection
# ---------------------------------------------------------------------------


def get_output_root() -> Path:
    """懒加载 ``app.v4.config.get_output_root``，避免导入本模块即触发 dotenv 读取。"""
    from app.v4.config import get_output_root as _impl

    return _impl()


def settings_path() -> Path:
    """设置文件位置：输出根目录下（Docker 中即挂载的 /app/output）。"""
    return get_output_root() / SETTINGS_FILE_NAME


# ---------------------------------------------------------------------------
# Cleaning helpers
# ---------------------------------------------------------------------------


def _clean_model_name(field_name: str, value: object) -> str:
    if not isinstance(value, str):
        raise SettingsValidationError(f"{field_name} 必须是字符串")
    cleaned = value.strip()
    if not cleaned:
        raise SettingsValidationError(f"{field_name} 不能为空")
    if len(cleaned) > MAX_MODEL_NAME_LENGTH:
        raise SettingsValidationError(
            f"{field_name} 长度不能超过 {MAX_MODEL_NAME_LENGTH} 个字符"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise SettingsValidationError(f"{field_name} 不能包含换行或控制字符")
    return cleaned


def _clean_thinking(field_name: str, value: object) -> bool:
    """读取旧文件时的宽松布尔解析（手改 JSON 可能写成 0/1）。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool) and value in (0, 1):
        return bool(value)
    raise SettingsValidationError(f"{field_name} 必须是布尔值")


def _clean_roles(field_name: str, value: object) -> tuple[str, ...]:
    """Validate a role list (non-empty, unique subset of VALID_ROLES).

    Canonical order follows VALID_ROLES; chain order is always the model
    registry order and never this list order.
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise SettingsValidationError(f"{field_name} 必须是角色名称列表")
    picked: set[str] = set()
    for item in value:
        if not isinstance(item, str) or item not in VALID_ROLES:
            raise SettingsValidationError(
                f"{field_name} 含不支持的角色；允许: {', '.join(VALID_ROLES)}"
            )
        picked.add(item)
    if not picked:
        raise SettingsValidationError(f"{field_name} 至少需要选择一个角色")
    return tuple(role for role in VALID_ROLES if role in picked)


def _model_values(**raw: object) -> dict[str, str]:
    """按 MODEL_FIELDS 校验并归一化三个模型名（旧 v1 兼容入口）。"""
    return {
        field_name: _clean_model_name(field_name, raw.get(field_name))
        for field_name in MODEL_FIELDS
    }


def _safe_model_id(model_id: object) -> str:
    if isinstance(model_id, str) and _SAFE_ID_PATTERN.match(model_id):
        return repr(model_id)
    return "<invalid>"


def _thinking_field_for(provider: str) -> str:
    for field_name, (_env_name, candidate) in THINKING_FIELDS.items():
        if candidate == provider:
            return field_name
    raise KeyError(provider)


def _warn(message: str) -> None:
    print(f"[settings] {message}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Persisted v1 / v2 parsing (untrusted runtime data)
# ---------------------------------------------------------------------------


def _read_updated_at(raw: Mapping[str, Any]) -> Optional[str]:
    updated_at = raw.get("updated_at")
    if not isinstance(updated_at, str) or not updated_at:
        return None
    return updated_at


def _parse_v1(raw: Mapping[str, Any]) -> tuple[dict[str, dict[str, object]], Optional[str]]:
    """Read legacy v1 entries (three model names + optional thinking switches)."""
    values = _model_values(**raw)  # raises SettingsValidationError when incomplete/invalid
    overrides: dict[str, dict[str, object]] = {}
    for field_name, (_env_name, provider) in MODEL_FIELDS.items():
        entry: dict[str, object] = {"model": values[field_name]}
        thinking_field = _thinking_field_for(provider)
        if thinking_field in raw:
            try:
                entry["thinking"] = _clean_thinking(thinking_field, raw[thinking_field])
            except SettingsValidationError as exc:
                # Old behavior: invalid persisted thinking switch is ignored and
                # the deployment/env default applies for that provider.
                _warn(f"忽略无效的 {thinking_field}，按部署配置处理: {exc}")
        overrides[provider] = entry
    return overrides, _read_updated_at(raw)


def _parse_v2_entry(model_id: str, entry: object) -> dict[str, object]:
    if not isinstance(entry, Mapping):
        raise SettingsValidationError(f"models.{model_id} 必须是对象")
    for key in entry:
        if not isinstance(key, str) or key not in _ALLOWED_OVERRIDE_FIELDS:
            # Never echo arbitrary keys/values: a tampered file may contain a secret.
            raise SettingsValidationError(
                f"models.{model_id} 含不允许的字段（仅允许 model、thinking 与 roles）"
            )
    cleaned: dict[str, object] = {}
    if "model" in entry:
        cleaned["model"] = _clean_model_name(f"models.{model_id}.model", entry["model"])
    if "thinking" in entry:
        cleaned["thinking"] = _clean_thinking(f"models.{model_id}.thinking", entry["thinking"])
    if "roles" in entry:
        cleaned["roles"] = _clean_roles(f"models.{model_id}.roles", entry["roles"])
    if not cleaned:
        raise SettingsValidationError(f"models.{model_id} 至少需要 model、thinking 或 roles")
    return cleaned


def _parse_v2(raw: Mapping[str, Any]) -> tuple[dict[str, dict[str, object]], Optional[str]]:
    unknown_top = [key for key in raw if key not in _V2_TOP_LEVEL_FIELDS]
    if unknown_top:
        raise SettingsValidationError("设置文件含不允许的顶层字段")
    models_raw = raw.get("models")
    if not isinstance(models_raw, Mapping):
        raise SettingsValidationError("models 必须是对象")
    overrides: dict[str, dict[str, object]] = {}
    for model_id, entry in models_raw.items():
        if not isinstance(model_id, str) or not _SAFE_ID_PATTERN.match(model_id):
            raise SettingsValidationError("设置文件含无效的模型实例 ID")
        overrides[model_id] = _parse_v2_entry(model_id, entry)
    return overrides, _read_updated_at(raw)


def _read_persisted_raw(
    path: Path,
) -> Optional[tuple[dict[str, dict[str, object]], Optional[str]]]:
    """Read validated override entries; missing/corrupt/invalid -> ``None`` (warn)."""
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _warn(f"忽略不可读的设置文件 {path}: {type(exc).__name__}: {exc}")
        return None
    if not isinstance(raw, dict):
        _warn(f"忽略格式错误的设置文件 {path}: 顶层不是对象")
        return None
    try:
        if "schema_version" in raw:
            version = raw["schema_version"]
            if isinstance(version, bool) or version not in (2, SETTINGS_SCHEMA_VERSION):
                raise SettingsValidationError("不支持的 schema_version（仅支持 2、3）")
            overrides, updated_at = _parse_v2(raw)
        else:
            overrides, updated_at = _parse_v1(raw)
    except SettingsValidationError as exc:
        _warn(f"忽略无效的设置文件 {path}: {exc}")
        return None
    return overrides, updated_at


def _public_models_payload(overrides: Mapping[str, Mapping[str, object]]) -> dict[str, dict[str, object]]:
    """Whitelist serializer: only model/thinking/roles, deterministically sorted."""
    payload: dict[str, dict[str, object]] = {}
    for model_id in sorted(overrides):
        entry = overrides[model_id]
        cleaned: dict[str, object] = {}
        if entry.get("model") is not None:
            cleaned["model"] = entry["model"]
        if entry.get("thinking") is not None:
            cleaned["thinking"] = entry["thinking"]
        if entry.get("roles") is not None:
            cleaned["roles"] = list(entry["roles"])
        if cleaned:
            payload[model_id] = cleaned
    return payload


def _write_persisted(
    path: Path,
    overrides: Mapping[str, Mapping[str, object]],
    updated_at: str,
) -> None:
    payload = {
        "schema_version": SETTINGS_SCHEMA_VERSION,
        "models": _public_models_payload(overrides),
        "updated_at": updated_at,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, path)
    except OSError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Effective values (registry + runtime overrides)
# ---------------------------------------------------------------------------


def _runtime_from_raw(
    raw: tuple[dict[str, dict[str, object]], Optional[str]],
    registry: ModelRegistry,
) -> RuntimeSettings:
    overrides_raw, updated_at = raw
    models: dict[str, ModelOverride] = {}
    for model_id in sorted(overrides_raw):
        entry = overrides_raw[model_id]
        spec = registry.get_spec(model_id)
        if spec is None:
            _warn(f"忽略已不在模型注册表中的设置条目: {_safe_model_id(model_id)}")
            continue
        if not spec.enabled:
            _warn(f"忽略已禁用模型的设置条目: {_safe_model_id(model_id)}")
            continue
        models[model_id] = ModelOverride(
            model=entry.get("model"),  # type: ignore[arg-type]
            thinking=entry.get("thinking"),  # type: ignore[arg-type]
            roles=entry.get("roles"),  # type: ignore[arg-type]
        )
    return RuntimeSettings(models=models, customized=True, updated_at=updated_at)


def get_runtime_settings(
    *,
    registry: ModelRegistry | None = None,
    path: Path | None = None,
) -> RuntimeSettings:
    """Load validated runtime overrides for registered enabled instances.

    ``registry=None`` loads the current local registry; ``path=None`` uses
    :func:`settings_path`. Never rewrites the file.
    """
    reg = load_registry() if registry is None else registry
    target = settings_path() if path is None else Path(path)
    with _lock:
        raw = _read_persisted_raw(target)
    if raw is None:
        return RuntimeSettings(models={}, customized=False, updated_at=None)
    return _runtime_from_raw(raw, reg)


def _effective_thinking_for(spec: ModelSpec, override: ModelOverride | None,
                            registry: ModelRegistry) -> bool:
    explicit = None if override is None else override.thinking
    return resolve_thinking(spec, explicit, env=registry.thinking_env)


def _effective_model_name(spec: ModelSpec, override: ModelOverride | None) -> str:
    if override is not None and override.model is not None:
        return override.model
    return spec.model


def effective_model_settings(settings: RuntimeSettings, registry: ModelRegistry) -> ModelSettings:
    """Project effective values for the legacy three fields/booleans."""
    values: dict[str, object] = {}
    for field_name, (_env_name, provider) in MODEL_FIELDS.items():
        override = settings.models.get(provider)
        spec = registry.get_spec(provider)
        if override is not None and override.model is not None:
            values[field_name] = override.model
        elif spec is not None:
            values[field_name] = spec.model
        else:
            values[field_name] = DEFAULT_MODELS[provider]
    for field_name, (_env_name, provider) in THINKING_FIELDS.items():
        override = settings.models.get(provider)
        spec = registry.get_spec(provider)
        if spec is not None:
            values[field_name] = _effective_thinking_for(spec, override, registry)
        elif override is not None and override.thinking is not None:
            values[field_name] = bool(override.thinking)
        else:
            values[field_name] = legacy_thinking_enabled(provider, registry.thinking_env)
    return ModelSettings(
        deepseek_model=str(values["deepseek_model"]),
        minimax_model=str(values["minimax_model"]),
        qwen_model=str(values["qwen_model"]),
        deepseek_thinking=bool(values["deepseek_thinking"]),
        minimax_thinking=bool(values["minimax_thinking"]),
        qwen_thinking=bool(values["qwen_thinking"]),
        customized=settings.customized,
        updated_at=settings.updated_at,
    )


def effective_roles_by_id(registry: ModelRegistry, settings: RuntimeSettings) -> dict[str, tuple[str, ...]]:
    """Effective role tuple for every registered instance (runtime override wins)."""
    roles_by_id: dict[str, tuple[str, ...]] = {}
    for spec in registry.specs:
        override = settings.models.get(spec.id)
        if override is not None and override.roles is not None:
            roles_by_id[spec.id] = tuple(override.roles)
        else:
            roles_by_id[spec.id] = tuple(spec.roles)
    return roles_by_id


def describe_role_resolution(registry: ModelRegistry, settings: RuntimeSettings) -> dict[str, Any]:
    """Public role assignment preview for the settings UI (no secrets/endpoints).

    Preview uses declared/effective roles over enabled instances (mock-style
    availability) so it never raises on an unconfigured deployment; actual
    task execution still applies configured-key and judge_selection checks.
    """
    from app.model_snapshot import resolve_role_chains

    roles_by_id = effective_roles_by_id(registry, settings)
    judge_ids = list(
        registry.enabled_judge_ids(mock=True, roles_by_id=roles_by_id)
    )
    chains = resolve_role_chains(registry, mock=True, roles_by_id=roles_by_id)
    return {
        "judge_candidates": judge_ids,
        "judge_target": min(3, len(judge_ids)),
        "labeler": list(chains.get("labeler", ())),
        "reviewer": list(chains.get("reviewer", ())),
        "narrator": list(chains.get("narrator", ())),
    }


def describe_model_options(registry: ModelRegistry, settings: RuntimeSettings) -> list[dict[str, Any]]:
    """Public, secret-free metadata for GET/PUT ``/api/v4/settings`` (all declared models)."""
    options: list[dict[str, Any]] = []
    for spec in registry.specs:
        override = settings.models.get(spec.id)
        configured = registry.is_configured(spec.id)
        if not spec.enabled:
            status = "disabled"
        elif not configured:
            status = "unconfigured"
        else:
            status = "available"
        roles = effective_roles(spec, effective_roles_by_id(registry, settings))
        effective_model = _effective_model_name(spec, override)
        display_name = (
            effective_model if spec.display_name == spec.model else spec.display_name
        )
        options.append({
            "id": spec.id,
            "display_name": display_name,
            "adapter": spec.adapter,
            "model": effective_model,
            "default_model": spec.model,
            "roles": list(roles),
            "default_roles": list(spec.roles),
            "thinking": _effective_thinking_for(spec, override, registry),
            "thinking_supported": spec.thinking_supported,
            "thinking_default": spec.thinking_default,
            "max_concurrency": spec.max_concurrency,
            "enabled": spec.enabled,
            "configured": configured,
            "status": status,
            "overridden": {
                "model": bool(override is not None and override.model is not None),
                "thinking": bool(override is not None and override.thinking is not None),
                "roles": bool(override is not None and override.roles is not None),
            },
        })
    return options


# ---------------------------------------------------------------------------
# Legacy public API (current frontend contract, additive)
# ---------------------------------------------------------------------------


def get_model_settings(
    *,
    registry: ModelRegistry | None = None,
    path: Path | None = None,
) -> ModelSettings:
    """当前生效的旧三字段模型设置（不回写 env）。"""
    reg = load_registry() if registry is None else registry
    settings = get_runtime_settings(registry=reg, path=path)
    return effective_model_settings(settings, reg)


def _apply(values: Mapping[str, object], registry: ModelRegistry | None = None) -> None:
    """把旧三家模型名与思考开关写入进程环境；仅用于旧（未快照化）调用路径。

    当注册表使用通用实例 ID（不含 deepseek/minimax/qwen 旧标识）时，不覆盖
    旧环境变量，避免影响仍读取 .env 旧配置的路径（如正向管线）。
    """
    for field_name, (env_name, provider) in MODEL_FIELDS.items():
        if registry is not None and registry.get_spec(provider) is None:
            continue
        os.environ[env_name] = str(values[field_name])
    for field_name, (env_name, provider) in THINKING_FIELDS.items():
        if registry is not None and registry.get_spec(provider) is None:
            continue
        os.environ[env_name] = "1" if values[field_name] else "0"


def _settings_values(settings: ModelSettings) -> dict[str, object]:
    return {
        **{field_name: getattr(settings, field_name) for field_name in MODEL_FIELDS},
        **{field_name: getattr(settings, field_name) for field_name in THINKING_FIELDS},
    }


def _require_updatable(registry: ModelRegistry, model_id: str) -> ModelSpec:
    spec = registry.get_spec(model_id)
    label = _safe_model_id(model_id)
    if spec is None:
        raise SettingsValidationError(f"未知模型: {label}")
    if not spec.enabled:
        raise SettingsValidationError(f"模型已禁用，不能修改设置: {label}")
    return spec


def _to_overrides(settings: RuntimeSettings | Mapping[str, ModelOverride]) -> dict[str, ModelOverride]:
    if isinstance(settings, RuntimeSettings):
        source = settings.models
    else:
        source = settings
    return {
        model_id: ModelOverride(
            model=override.model,
            thinking=override.thinking,
            roles=override.roles,
        )
        for model_id, override in source.items()
    }


def _write_runtime_update(
    *,
    target: Path,
    registry: ModelRegistry,
    overrides: dict[str, ModelOverride],
) -> RuntimeSettings:
    updated_at = datetime.now(_CN_TZ).isoformat(timespec="seconds")
    payload_overrides: dict[str, dict[str, object]] = {}
    for model_id, override in overrides.items():
        entry: dict[str, object] = {}
        if override.model is not None:
            entry["model"] = override.model
        if override.thinking is not None:
            entry["thinking"] = override.thinking
        if override.roles is not None:
            entry["roles"] = list(override.roles)
        if entry:
            payload_overrides[model_id] = entry
    _write_persisted(target, payload_overrides, updated_at)
    new_settings = RuntimeSettings(models=overrides, customized=True, updated_at=updated_at)
    effective = effective_model_settings(new_settings, registry)
    _apply(_settings_values(effective), registry=registry)
    return new_settings


def update_model_settings(
    *,
    deepseek_model: object,
    minimax_model: object,
    qwen_model: object,
    deepseek_thinking: object = None,
    minimax_thinking: object = None,
    qwen_thinking: object = None,
    registry: ModelRegistry | None = None,
    path: Path | None = None,
) -> ModelSettings:
    """旧前端/旧脚本的 PUT 契约：三个模型名全量提交，思考开关可省略。

    校验 → 升级写入 v2（仅非秘密 model/thinking）→ 应用旧路径环境变量。
    省略的思考开关保留当前生效值（与改动前一致）。
    """
    reg = load_registry() if registry is None else registry
    target = settings_path() if path is None else Path(path)
    values = _model_values(
        deepseek_model=deepseek_model,
        minimax_model=minimax_model,
        qwen_model=qwen_model,
    )
    requested_thinking = {
        "deepseek_thinking": deepseek_thinking,
        "minimax_thinking": minimax_thinking,
        "qwen_thinking": qwen_thinking,
    }
    cleaned_thinking: dict[str, bool] = {}
    for field_name, value in requested_thinking.items():
        if value is not None:
            cleaned_thinking[field_name] = _clean_thinking(field_name, value)
    for (_field_name, (_env_name, provider)) in MODEL_FIELDS.items():
        _require_updatable(reg, provider)
    for thinking_field, value in cleaned_thinking.items():
        if value is True:
            provider = next(p for _field, (_env, p) in THINKING_FIELDS.items() if _field == thinking_field)
            spec = reg.get_spec(provider)
            if spec is None or not spec.thinking_supported:
                raise SettingsValidationError(
                    f"{thinking_field} 不支持开启：该模型实例未声明思考能力"
                )

    with _lock:
        base = get_runtime_settings(registry=reg, path=target)
        base_effective = effective_model_settings(base, reg)
        merged = _to_overrides(base)
        for field_name, (_env_name, provider) in MODEL_FIELDS.items():
            thinking_field = _thinking_field_for(provider)
            if thinking_field in cleaned_thinking:
                thinking_value = cleaned_thinking[thinking_field]
            else:
                thinking_value = bool(getattr(base_effective, thinking_field))
            previous = merged.get(provider)
            merged[provider] = ModelOverride(
                model=str(values[field_name]),
                thinking=thinking_value,
                roles=previous.roles if previous is not None else None,
            )
        new_settings = _write_runtime_update(target=target, registry=reg, overrides=merged)
    return effective_model_settings(new_settings, reg)


def _validate_dynamic_updates(
    updates: Mapping[str, object],
    registry: ModelRegistry,
) -> dict[str, dict[str, object]]:
    if not isinstance(updates, Mapping) or not updates:
        raise SettingsValidationError("至少需要提供一个已注册模型的更新")
    cleaned: dict[str, dict[str, object]] = {}
    for model_id, raw_patch in updates.items():
        if not isinstance(model_id, str):
            raise SettingsValidationError("模型实例 ID 必须是字符串")
        _require_updatable(registry, model_id)
        label = _safe_model_id(model_id)
        if isinstance(raw_patch, ModelOverride):
            patch: dict[str, object] = {}
            if raw_patch.model is not None:
                patch["model"] = raw_patch.model
            if raw_patch.thinking is not None:
                patch["thinking"] = raw_patch.thinking
            if raw_patch.roles is not None:
                patch["roles"] = raw_patch.roles
        else:
            patch = raw_patch  # type: ignore[assignment]
        if not isinstance(patch, Mapping) or not patch:
            raise SettingsValidationError(f"models.{label} 必须是非空对象")
        for key in patch:
            if not isinstance(key, str) or key not in _ALLOWED_OVERRIDE_FIELDS:
                # Do not echo arbitrary keys/values (may be secret material).
                raise SettingsValidationError(
                    f"models.{label} 只允许更新 model、thinking 与 roles，禁止保存密钥或端点字段"
                )
        normalized: dict[str, object] = {}
        if "model" in patch:
            normalized["model"] = _clean_model_name(f"models.{label}.model", patch["model"])
        if "thinking" in patch:
            value = patch["thinking"]
            if not isinstance(value, bool):
                raise SettingsValidationError(f"models.{label}.thinking 必须是布尔值")
            normalized["thinking"] = value
            spec = registry.get_spec(model_id)
            if value is True and (spec is None or not spec.thinking_supported):
                raise SettingsValidationError(
                    f"models.{label}.thinking 不支持开启：该模型实例未声明思考能力"
                )
        if "roles" in patch:
            value = patch["roles"]
            if value is None:
                normalized["roles"] = None
            else:
                normalized["roles"] = _clean_roles(f"models.{label}.roles", value)
        cleaned[model_id] = normalized
    return cleaned


def _validate_role_configuration(
    registry: ModelRegistry,
    overrides: Mapping[str, ModelOverride],
) -> None:
    """Each role must have at least one enabled, configured explicit declarer."""
    missing: list[str] = []
    for role in VALID_ROLES:
        covered = False
        for spec in registry.specs:
            if not spec.enabled or not registry.is_configured(spec.id):
                continue
            override = overrides.get(spec.id)
            roles = (
                override.roles
                if override is not None and override.roles is not None
                else spec.roles
            )
            if role in roles:
                covered = True
                break
        if not covered:
            missing.append(role)
    if missing:
        raise SettingsValidationError(
            "角色配置不完整：每个角色至少需要一个已启用且已配置密钥的模型实例；缺少: "
            + ", ".join(missing)
        )


def update_runtime_settings(
    updates: Mapping[str, object],
    *,
    registry: ModelRegistry | None = None,
    path: Path | None = None,
) -> RuntimeSettings:
    """动态更新已注册且启用实例的 ``model`` / ``thinking`` / ``roles``（非秘密字段）。

    - 未知实例、禁用实例、任何其他字段（``api_key`` / ``url`` /
      ``base_url`` 等）、非法类型均抛 :class:`SettingsValidationError`，不落盘。
    - 只更新给出的字段；未给出的字段保留已保存的覆盖值；``roles: null``
      清除角色覆盖、回到 YAML 默认。
    - 更新 roles 时校验四个角色各至少有一个启用且已配置的显式声明实例。
    - 成功时原子写入 v3 并返回新的不可变 :class:`RuntimeSettings`；旧返回值与
      已构建的任务快照不受影响。
    """
    reg = load_registry() if registry is None else registry
    target = settings_path() if path is None else Path(path)
    cleaned = _validate_dynamic_updates(updates, reg)
    with _lock:
        base = get_runtime_settings(registry=reg, path=target)
        merged = _to_overrides(base)
        for model_id, patch in cleaned.items():
            previous = merged.get(model_id, ModelOverride())
            merged[model_id] = ModelOverride(
                model=patch["model"] if "model" in patch else previous.model,
                thinking=patch["thinking"] if "thinking" in patch else previous.thinking,
                roles=patch["roles"] if "roles" in patch else previous.roles,
            )
        if any("roles" in patch for patch in cleaned.values()):
            _validate_role_configuration(reg, merged)
        return _write_runtime_update(target=target, registry=reg, overrides=merged)


def load_persisted_settings(
    *,
    registry: ModelRegistry | None = None,
    path: Path | None = None,
) -> Optional[ModelSettings]:
    """启动时回读并应用落盘设置；无文件或文件无效时返回 ``None``。

    For backward compatibility the effective legacy three model names / thinking
    switches are still applied to ``os.environ`` so old (pre-snapshot) callers
    keep working. The file itself is never rewritten here.
    """
    reg = load_registry() if registry is None else registry
    target = settings_path() if path is None else Path(path)
    with _lock:
        raw = _read_persisted_raw(target)
        if raw is None:
            return None
        settings = _runtime_from_raw(raw, reg)
        effective = effective_model_settings(settings, reg)
        _apply(_settings_values(effective), registry=reg)
    print(
        "[settings] 已加载运行时模型设置 "
        f"({target}): deepseek={effective.deepseek_model}, "
        f"minimax={effective.minimax_model}, qwen={effective.qwen_model}, "
        "thinking(deepseek/minimax/qwen)="
        f"{int(effective.deepseek_thinking)}/{int(effective.minimax_thinking)}/"
        f"{int(effective.qwen_thinking)}"
    )
    return effective
