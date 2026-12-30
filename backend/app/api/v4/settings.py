# -*- coding: utf-8 -*-
"""运行时模型设置接口（F3-02：旧契约兼容 + 动态非秘密模型列表）。

- GET /api/v4/settings  返回旧三字段生效值 + 已声明模型的公开元数据
  （id/展示名/adapter/有效模型名/角色/思考/状态/覆盖标记），绝不返回密钥或 URL。
- PUT /api/v4/settings  兼容旧前端全量提交三模型名与思考开关；新增
  ``{"models": {"<实例ID>": {"model"?, "thinking"?}}}`` 动态形式，只允许已注册
  且启用的实例、只允许 model/thinking 两个非秘密字段。未知/禁用/非法/密钥或
  端点字段一律显式 422，不静默忽略、不落盘。

保存后无需重启：设置写入 OUTPUT_DIR/settings.json（v2，仅非秘密 model/thinking；
旧 v1 可读并在下次保存时升级）。新任务在启动时冻结设置快照；已运行任务/已
构建快照不受影响。为兼容旧（未快照化）调用路径，仍把旧三家有效模型名与思考
开关同步到原有环境变量（见 app.runtime_settings），动态新实例不写任何环境变量。
"""
from __future__ import annotations

import time
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request

from app import runtime_settings
from app.api.v4.schemas import V4ModelSettings, V4ModelSettingsUpdate
from app.audit import catalog
from app.audit.service import elapsed_ms, record_event
from app.auth.deps import current_admin
from app.auth.models import User
from app.model_registry import InvalidModelConfig, ModelRegistry


router = APIRouter()

_FIELD_LABELS = {
    'deepseek_model': 'DeepSeek 模型',
    'minimax_model': 'MiniMax 模型',
    'qwen_model': 'Qwen 模型',
    'deepseek_thinking': 'DeepSeek 思考模式',
    'minimax_thinking': 'MiniMax 思考模式',
    'qwen_thinking': 'Qwen 思考模式',
}

_LEGACY_MODEL_FIELDS = ('deepseek_model', 'minimax_model', 'qwen_model')
_LEGACY_THINKING_FIELDS = ('deepseek_thinking', 'minimax_thinking', 'qwen_thinking')
_LEGACY_FIELDS = _LEGACY_MODEL_FIELDS + _LEGACY_THINKING_FIELDS
_LEGACY_PROVIDER_IDS = frozenset(
    provider for _field, (_env_name, provider) in runtime_settings.MODEL_FIELDS.items()
)


def _format_value(value) -> str:
    if isinstance(value, bool):
        return '开启' if value else '关闭'
    return str(value)


def _settings_changes(before, after) -> dict[str, str]:
    changes: dict[str, str] = {}
    for field, label in _FIELD_LABELS.items():
        old = getattr(before, field, None)
        new = getattr(after, field, None)
        if old != new:
            changes[label] = f'{_format_value(old)} → {_format_value(new)}'
    return changes


def _dynamic_changes(before_options: list[dict], after_options: list[dict]) -> dict[str, str]:
    """Audit changes of non-legacy (dynamic) instances; values are public names only."""
    before_by_id = {option['id']: option for option in before_options}
    changes: dict[str, str] = {}
    for option in after_options:
        model_id = option['id']
        if model_id in _LEGACY_PROVIDER_IDS:
            continue
        previous = before_by_id.get(model_id)
        if previous is None:
            continue
        if previous['model'] != option['model']:
            changes[f'{model_id}.model'] = f'{previous["model"]} → {option["model"]}'
        if previous['thinking'] != option['thinking']:
            changes[f'{model_id}.thinking'] = (
                f'{_format_value(previous["thinking"])} → {_format_value(option["thinking"])}'
            )
        if previous.get('roles') != option.get('roles'):
            changes[f'{model_id}.roles'] = (
                f'{"、".join(previous.get("roles") or []) or "无"} → '
                f'{"、".join(option.get("roles") or []) or "无"}'
            )
    return changes


def _role_changes(before_options: list[dict], after_options: list[dict]) -> dict[str, str]:
    """Roles may also change on legacy provider ids; audit them separately."""
    before_by_id = {option['id']: option for option in before_options}
    changes: dict[str, str] = {}
    for option in after_options:
        model_id = option['id']
        if model_id not in _LEGACY_PROVIDER_IDS:
            continue
        previous = before_by_id.get(model_id)
        if previous is None:
            continue
        if previous.get('roles') != option.get('roles'):
            changes[f'{model_id}.roles'] = (
                f'{"、".join(previous.get("roles") or []) or "无"} → '
                f'{"、".join(option.get("roles") or []) or "无"}'
            )
    return changes


def _load_registry_or_503() -> ModelRegistry:
    try:
        return runtime_settings.load_registry()
    except InvalidModelConfig as exc:
        # Registry errors are sanitised (no keys/URLs); surface as server config error.
        raise HTTPException(status_code=503, detail=f'模型注册表配置无效: {exc}') from None


def _current_state(registry: ModelRegistry):
    runtime = runtime_settings.get_runtime_settings(registry=registry)
    legacy = runtime_settings.effective_model_settings(runtime, registry)
    options = runtime_settings.describe_model_options(registry, runtime)
    return runtime, legacy, options


def _to_response(
    settings: runtime_settings.ModelSettings,
    options: list[dict],
    registry: ModelRegistry | None = None,
    runtime=None,
) -> V4ModelSettings:
    role_resolution = None
    if registry is not None and runtime is not None:
        role_resolution = runtime_settings.describe_role_resolution(registry, runtime)
    return V4ModelSettings(
        **asdict(settings), models=options, role_resolution=role_resolution
    )


def _apply_update_payload(payload: V4ModelSettingsUpdate, registry: ModelRegistry) -> None:
    """Validate request shape and delegate to the settings service.

    Unknown top-level / per-model fields are rejected explicitly here (422 via
    ``SettingsValidationError``) without echoing submitted values.
    """
    if getattr(payload, 'model_extra', None):
        raise runtime_settings.SettingsValidationError(
            '请求包含不允许的字段；仅支持旧三模型字段或 models 动态更新'
        )

    legacy_present = [name for name in _LEGACY_FIELDS if name in payload.model_fields_set]
    models_present = 'models' in payload.model_fields_set

    if not legacy_present and not models_present:
        raise runtime_settings.SettingsValidationError('请求未提供任何设置项')
    if legacy_present and models_present:
        raise runtime_settings.SettingsValidationError(
            '不能同时提交旧三模型字段与 models 动态更新'
        )

    if models_present:
        models = payload.models
        if not isinstance(models, dict) or not models:
            raise runtime_settings.SettingsValidationError('models 必须是非空对象')
        updates: dict[str, dict[str, object]] = {}
        for model_id, entry in models.items():
            if getattr(entry, 'model_extra', None):
                raise runtime_settings.SettingsValidationError(
                    'models 条目只允许更新 model、thinking 与 roles，禁止保存密钥或端点字段'
                )
            fields_set = entry.model_fields_set
            patch: dict[str, object] = {}
            if 'model' in fields_set:
                if entry.model is None:
                    raise runtime_settings.SettingsValidationError(
                        'models 条目的 model 必须是非空字符串'
                    )
                patch['model'] = entry.model
            if 'thinking' in fields_set:
                if entry.thinking is None:
                    raise runtime_settings.SettingsValidationError(
                        'models 条目的 thinking 必须是布尔值'
                    )
                patch['thinking'] = entry.thinking
            if 'roles' in fields_set:
                patch['roles'] = list(entry.roles) if entry.roles is not None else None
            if not patch:
                raise runtime_settings.SettingsValidationError(
                    'models 条目至少需要提供 model、thinking 或 roles'
                )
            updates[model_id] = patch
        runtime_settings.update_runtime_settings(updates, registry=registry)
        return

    missing_models = [
        name for name in _LEGACY_MODEL_FIELDS
        if name not in payload.model_fields_set or getattr(payload, name) is None
    ]
    if missing_models:
        raise runtime_settings.SettingsValidationError(
            '旧格式更新必须同时提供 deepseek_model、minimax_model、qwen_model'
        )
    runtime_settings.update_model_settings(
        deepseek_model=payload.deepseek_model,
        minimax_model=payload.minimax_model,
        qwen_model=payload.qwen_model,
        deepseek_thinking=payload.deepseek_thinking,
        minimax_thinking=payload.minimax_thinking,
        qwen_thinking=payload.qwen_thinking,
        registry=registry,
    )


@router.get('/settings', response_model=V4ModelSettings)
def get_settings(user: User = Depends(current_admin)) -> V4ModelSettings:
    """返回当前生效值（旧三字段 + 动态模型公开元数据）；仅管理员可读。"""
    registry = _load_registry_or_503()
    _runtime, legacy, options = _current_state(registry)
    return _to_response(legacy, options, registry, _runtime)


@router.put('/settings', response_model=V4ModelSettings)
def update_settings(
    payload: V4ModelSettingsUpdate,
    user: User = Depends(current_admin),
    request: Request = None,
) -> V4ModelSettings:
    """校验并保存非秘密模型/思考设置；仅影响此后构建的新任务快照（仅管理员）。"""
    started = time.perf_counter()
    registry = _load_registry_or_503()
    _before_runtime, before, before_options = _current_state(registry)
    before_role_options = before_options
    try:
        _apply_update_payload(payload, registry)
    except runtime_settings.SettingsValidationError as exc:
        record_event(
            request=request,
            category=catalog.CATEGORY_OPERATION,
            module='settings',
            action='settings_update',
            summary='修改模型设置失败：参数校验未通过',
            user=user,
            target_type='settings',
            target_label='模型设置',
            result=catalog.RESULT_FAILURE,
            error=str(exc),
            duration_ms=elapsed_ms(started),
        )
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except OSError as exc:
        record_event(
            request=request,
            category=catalog.CATEGORY_OPERATION,
            module='settings',
            action='settings_update',
            summary='修改模型设置失败：无法写入设置文件',
            user=user,
            target_type='settings',
            target_label='模型设置',
            result=catalog.RESULT_FAILURE,
            error=str(exc),
            duration_ms=elapsed_ms(started),
        )
        raise HTTPException(
            status_code=500,
            detail=f'无法写入设置文件 {runtime_settings.settings_path()}: {exc}',
        )

    _after_runtime, updated, after_options = _current_state(registry)
    changes = _settings_changes(before, updated)
    changes.update(_dynamic_changes(before_options, after_options))
    changes.update(_role_changes(before_role_options, after_options))
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='settings',
        action='settings_update',
        summary=(
            f'修改模型设置：{"；".join(f"{key}{value}" for key, value in changes.items())}'
            if changes
            else '保存模型设置（无变化）'
        ),
        user=user,
        target_type='settings',
        target_label='模型设置',
        detail=changes or {'变更内容': '无'},
        duration_ms=elapsed_ms(started),
    )
    return _to_response(updated, after_options, registry, _after_runtime)
