# -*- coding: utf-8 -*-
"""HLR 表格样式管理 API：自定义样式 CRUD、文档扫描与试解析。

- GET    /api/v4/hlr-schemas                内置模板 + 自定义样式列表
- POST   /api/v4/hlr-schemas                新建自定义样式（201）
- PUT    /api/v4/hlr-schemas/{schema_id}    更新自定义样式
- DELETE /api/v4/hlr-schemas/{schema_id}    删除自定义样式
- POST   /api/v4/hlr-schemas/scan           扫描 .docx 表格结构（不调用 LLM）
- POST   /api/v4/hlr-schemas/preview        用指定样式试解析 .docx（不调用 LLM）

内置模板只读（``deletable=False``）；扫描 / 试解析的上传文件写入临时目录，
请求结束自动清理，不落到 OUTPUT_DIR。``scan`` / ``preview`` 必须定义在
``/{schema_id}`` 路由之前。
"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from app.api.v4.coverage import ALLOWED_CONTROLLER_PROFILES
from app.api.v4.schemas import (
    V4HLRSchemaCreate,
    V4HLRSchemaItem,
    V4HLRSchemaListResponse,
    V4HLRSchemaPreviewResponse,
    V4HLRSchemaScanResponse,
    V4HLRSchemaUpdate,
)
from app.audit import catalog
from app.audit.service import elapsed_ms, record_event
from app.auth.deps import current_admin, current_user
from app.auth.models import User
from app.v4 import hlr_schema_store as store
from app.v4.parsers.hlr_schema import (
    BuiltinTemplate,
    HLRSchemaValidationError,
    builtin_templates,
    preview_parse,
    scan_document_tables,
    schema_to_config,
    validate_schema_payload,
)
from app.v4.profiles import ProfileLoadError, ProfileRegistry


router = APIRouter()

PROFILES_DIR = Path(__file__).resolve().parents[2] / "v4" / "profiles"

# 上传文件大小上限：分块读取，避免超大文件一次性读入内存拖垮服务。
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_UPLOAD_CHUNK_SIZE = 1024 * 1024


def _load_profile(profile_id: str):
    """加载指定控制器 profile（``load_all`` 返回 None，不能链式调用）。"""
    reg = ProfileRegistry()
    reg.load_all(PROFILES_DIR)
    return reg.get_or_raise(profile_id)


def _item_from_builtin(tpl: BuiltinTemplate) -> V4HLRSchemaItem:
    """内置模板 → 列表项（只读、不可删除）。"""
    return V4HLRSchemaItem(
        id=tpl.template_id,
        name=tpl.display_name,
        source="builtin",
        deletable=False,
        usable_for_custom_style=tpl.usable_for_custom_style,
        config=tpl.config,
        created_at=None,
        updated_at=None,
    )


def _item_from_stored(stored: store.StoredSchema) -> V4HLRSchemaItem:
    """已持久化的自定义样式 → 列表项 / 响应。"""
    return V4HLRSchemaItem(
        id=stored.id,
        name=stored.name,
        source="custom",
        deletable=True,
        usable_for_custom_style=True,
        config=schema_to_config(stored.schema),
        created_at=stored.created_at,
        updated_at=stored.updated_at,
    )


_ALLOWED_HLR_SUFFIXES = (".docx", ".xlsx")


def _require_hlr_file(filename: str | None) -> str:
    """校验上传文件名并返回小写扩展名（.docx / .xlsx）。

    表格样式是通用的「标签 → 标准字段」映射：Word 按行标签、Excel 按表头
    生效，因此扫描 / 试解析对两种文件都开放。
    """
    if not filename:
        raise HTTPException(
            status_code=422,
            detail="上传文件缺少文件名，无法识别格式；请选择 .docx 或 .xlsx 文件",
        )
    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED_HLR_SUFFIXES:
        raise HTTPException(
            status_code=422,
            detail=(
                f"仅支持 .docx / .xlsx 文件（当前文件：{filename}）；"
                "请另存为受支持的格式后重试"
            ),
        )
    return suffix


async def _write_upload(file: UploadFile, path: Path) -> None:
    """分块写入上传文件；超过 ``_MAX_UPLOAD_BYTES`` 立即 422。

    分块读取避免把整个文件一次读进内存；超限时不继续写入剩余内容。
    """
    total = 0
    with path.open("wb") as fh:
        while True:
            chunk = await file.read(_UPLOAD_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=422,
                    detail="文件过大，请上传不超过 50 MB 的 HLR 文件",
                )
            fh.write(chunk)


@router.get('/hlr-schemas', response_model=V4HLRSchemaListResponse)
def list_hlr_schemas(
    _user: User = Depends(current_user),
) -> V4HLRSchemaListResponse:
    """内置模板在前（AMS/FGMC/HSCU/RPDU），自定义样式按创建时间在后。

    样式为全局共享资源：查看 / 扫描 / 试解析对全部登录用户开放，只有新建 /
    更新 / 删除限管理员。
    """
    try:
        schemas = [_item_from_builtin(tpl) for tpl in builtin_templates()]
    except ProfileLoadError as exc:
        raise HTTPException(
            status_code=422,
            detail=(
                f"内置控制器配置加载失败：{exc}；"
                f"请检查部署包中的 profile 目录（{PROFILES_DIR}）"
            ),
        ) from exc
    schemas.extend(
        _item_from_stored(stored) for stored in store.list_custom_schemas()
    )
    return V4HLRSchemaListResponse(schemas=schemas)


@router.post(
    '/hlr-schemas', response_model=V4HLRSchemaItem, status_code=201
)
def create_hlr_schema(
    payload: V4HLRSchemaCreate,
    user: User = Depends(current_admin),
    request: Request = None,
) -> V4HLRSchemaItem:
    """新建自定义样式（仅管理员）；样式配置非法 422，名称冲突 409。"""
    started = time.perf_counter()
    try:
        schema = validate_schema_payload(payload.config)
        stored = store.create_custom_schema(payload.name, schema)
    except (HLRSchemaValidationError, store.SchemaValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except store.SchemaConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='hlr',
        action='hlr_schema_create',
        summary=f'新建 HLR 表格样式「{stored.name}」',
        user=user,
        target_type='hlr_schema',
        target_id=stored.id,
        target_label=stored.name,
        detail={'样式编号': stored.id, '样式名称': stored.name},
        duration_ms=elapsed_ms(started),
    )
    return _item_from_stored(stored)


# scan / preview 必须定义在 /{schema_id} 之前（路由按声明顺序匹配）。
@router.post('/hlr-schemas/scan', response_model=V4HLRSchemaScanResponse)
async def scan_hlr_schema(
    file: UploadFile = File(...),
    _user: User = Depends(current_user),
) -> V4HLRSchemaScanResponse:
    """扫描上传文件的结构（.docx 表格 / .xlsx Sheet 表头）；不调用 LLM。"""
    suffix = _require_hlr_file(file.filename)
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / f"scan{suffix}"
        await _write_upload(file, path)
        try:
            tables = scan_document_tables(path)
        except Exception as exc:  # noqa: BLE001 — 解析器异常统一映射为 422
            raise HTTPException(
                status_code=422,
                detail="无法解析该 HLR 文件，请确认文件为有效的 .docx / .xlsx",
            ) from exc
    return V4HLRSchemaScanResponse(tables=tables)


@router.post('/hlr-schemas/preview', response_model=V4HLRSchemaPreviewResponse)
async def preview_hlr_schema(
    file: UploadFile = File(...),
    schema: str = Form(...),
    controller_profile: str = Form(...),
    _user: User = Depends(current_user),
) -> V4HLRSchemaPreviewResponse:
    """用指定样式试解析上传的 HLR 文件（.docx / .xlsx）；不调用 LLM。"""
    suffix = _require_hlr_file(file.filename)
    if controller_profile not in ALLOWED_CONTROLLER_PROFILES:
        raise HTTPException(
            status_code=422,
            detail=(
                f"不支持的控制器类型：{controller_profile!r}；"
                f"可选值：{', '.join(sorted(ALLOWED_CONTROLLER_PROFILES))}"
            ),
        )

    try:
        profile = _load_profile(controller_profile)
    except ProfileLoadError as exc:
        raise HTTPException(
            status_code=422,
            detail=(
                f"控制器配置加载失败（{controller_profile}）：{exc}；"
                f"可用的控制器：{', '.join(sorted(ALLOWED_CONTROLLER_PROFILES))}"
            ),
        ) from exc

    try:
        resolved = store.resolve_schema_reference(schema)
    except (HLRSchemaValidationError, store.SchemaValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except store.SchemaNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if resolved.mode == "native" and resolved.profile_id != controller_profile:
        raise HTTPException(
            status_code=422,
            detail=(
                f"内置模板 {resolved.template_id} 属于控制器 "
                f"{resolved.profile_id}，与所选控制器 {controller_profile} 不一致；"
                "请选择匹配的控制器，或改用自定义样式"
            ),
        )

    schema_obj = None if resolved.mode == "native" else resolved.schema
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / f"preview{suffix}"
        await _write_upload(file, path)
        try:
            result = preview_parse(path, profile, schema_obj)
        except Exception as exc:  # noqa: BLE001 — 解析器异常统一映射为 422
            raise HTTPException(
                status_code=422,
                detail="无法解析该 HLR 文件，请确认文件为有效的 .docx / .xlsx",
            ) from exc
    return V4HLRSchemaPreviewResponse(**result)


@router.put('/hlr-schemas/{schema_id}', response_model=V4HLRSchemaItem)
def update_hlr_schema(
    schema_id: str,
    payload: V4HLRSchemaUpdate,
    user: User = Depends(current_admin),
    request: Request = None,
) -> V4HLRSchemaItem:
    """更新自定义样式（仅管理员）；内置模板只读（403），未知 ID 404。"""
    started = time.perf_counter()
    old_name: str | None = None
    try:
        old_name = store.get_custom_schema(schema_id).name
    except Exception:  # noqa: BLE001 — 原值只用于审计展示，取不到不影响更新
        old_name = None
    try:
        schema = validate_schema_payload(payload.config)
        stored = store.update_custom_schema(schema_id, payload.name, schema)
    except (HLRSchemaValidationError, store.SchemaValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except store.SchemaConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except store.SchemaReadOnlyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except store.SchemaNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    detail = {'样式编号': stored.id, '样式名称': stored.name}
    if old_name and old_name != stored.name:
        detail['原名称'] = old_name
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='hlr',
        action='hlr_schema_update',
        summary=f'修改 HLR 表格样式「{stored.name}」',
        user=user,
        target_type='hlr_schema',
        target_id=stored.id,
        target_label=stored.name,
        detail=detail,
        duration_ms=elapsed_ms(started),
    )
    return _item_from_stored(stored)


@router.delete('/hlr-schemas/{schema_id}')
def delete_hlr_schema(
    schema_id: str,
    user: User = Depends(current_admin),
    request: Request = None,
) -> dict:
    """删除自定义样式（仅管理员）；内置模板只读（403），未知 ID 404。"""
    started = time.perf_counter()
    name: str | None = None
    try:
        name = store.get_custom_schema(schema_id).name
    except Exception:  # noqa: BLE001 — 原值只用于审计展示
        name = None
    try:
        store.delete_custom_schema(schema_id)
    except store.SchemaReadOnlyError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except store.SchemaNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='hlr',
        action='hlr_schema_delete',
        summary=f'删除 HLR 表格样式「{name or schema_id}」',
        user=user,
        target_type='hlr_schema',
        target_id=schema_id,
        target_label=name or schema_id,
        detail={'样式编号': schema_id, '样式名称': name or '未知'},
        duration_ms=elapsed_ms(started),
    )
    return {"deleted": True}
