# -*- coding: utf-8 -*-
"""F3-05 管理员模型诊断只读路由（薄控制器）。

挂载方式（由路由聚合层接线）：``app.include_router(..., prefix='/api/v4')``。
本模块只声明相对路径：

* ``GET /admin/tasks/{job_id}/model-diagnostics``  四角色任务级诊断总览；
* ``GET /admin/tasks/{job_id}/requirements``       裁判逐需求分页（过滤在服务端）。

两层授权：``current_admin``（未登录 / 已删账号 401，非系统管理员 403）且
``require_business_access``（审计 / 授权管理员不可借业务路由绕过）。鉴权先于
任务存在性检查；仅系统管理员可得到 404 / 200。所有业务投影与参数校验都在
``app.v4.reporting.admin_diagnostics``，本文件不读写磁盘、不拼装诊断内容。
错误体只含固定 detail，不回显输入或内部异常文本；不写审计日志、无写副作用。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth.deps import current_admin, require_business_access
from app.auth.models import User
from app.v4.reporting import admin_diagnostics as service

router = APIRouter()

_TASK_NOT_FOUND_DETAIL = "任务不存在或不可访问"
_INVALID_QUERY_DETAIL = "分页或过滤参数不合法"


@router.get("/admin/tasks/{job_id}/model-diagnostics")
async def get_admin_task_model_diagnostics(
    job_id: str,
    _admin: User = Depends(current_admin),
    _business: User = Depends(require_business_access),
) -> dict:
    """系统管理员读取任务级四角色诊断；正式事实不满足时返回固定不可用原因。"""
    try:
        return service.load_admin_diagnostics(job_id)
    except service.TaskNotFoundError:
        raise HTTPException(status_code=404, detail=_TASK_NOT_FOUND_DETAIL) from None


@router.get("/admin/tasks/{job_id}/requirements")
async def get_admin_task_model_diagnostic_requirements(
    job_id: str,
    page: str | None = Query(default=None),
    page_size: str | None = Query(default=None),
    model_id: str | None = Query(default=None),
    cause_code: str | None = Query(default=None),
    query: str | None = Query(default=None),
    _admin: User = Depends(current_admin),
    _business: User = Depends(require_business_access),
) -> dict:
    """系统管理员读取裁判逐需求诊断页；先验证参数，再读取，再服务端过滤分页。"""
    try:
        return service.query_judge_requirements(
            job_id,
            page=page,
            page_size=page_size,
            model_id=model_id,
            cause_code=cause_code,
            query=query,
        )
    except service.AdminDiagnosticsQueryError:
        raise HTTPException(status_code=422, detail=_INVALID_QUERY_DETAIL) from None
    except service.TaskNotFoundError:
        raise HTTPException(status_code=404, detail=_TASK_NOT_FOUND_DETAIL) from None
