# -*- coding: utf-8 -*-
"""POST /api/v4/coverage-analysis 上传与任务创建。

ADR-001 Issue A：
- multipart 字段：hlr_word_file 必填；publisher/subscriber 二选一；traceability_files 可选；
- judge_providers / use_mock_llm 由前端可选；use_mock_llm 由 runner 在本任务线程内
  绑定运行上下文（见 app/runtime_context.py；不写进程 env，支持并发任务）；
- F3-02：judge_providers 缺省（None）表示由本地注册表选默认全部可用裁判；显式
  提交时必须是已注册、启用、具备 judge 角色且（真实模式）已配置密钥的实例 ID
  子集（mock 模式接受已声明启用的裁判）。未知/禁用/非裁判/未配置一律在创建任务
  前返回 422，绝不悄悄回退到其他集合；不再使用固定三家白名单。任务请求只带
  非秘密候选 ID 与模式，绑定由执行开始时构建的任务快照在本地解析。
- 仅校验文件扩展名 / 所选项；不做深度字段解析（V4 pipeline 内部自检）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

import openpyxl
from docx import Document
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api.v4.runner import launch_v4_pipeline
from app.api.v4.schemas import V4AnalyzeResponse
from app.audit import catalog
from app.audit.service import elapsed_ms, record_event
from app.auth.deps import current_user
from app.auth.models import User
from app.auth.security_levels import VALID_SECURITY_LEVELS, security_levels_label
from app.job_manager import job_manager
from app.model_registry import InvalidModelConfig, InvalidModelSelection, load_registry
from app.task_quota import QuotaExceeded, ensure_can_submit, submission_slot
from app.v4.config import get_output_root
from app.v4.llm.factory import use_mock_llm as mock_mode_enabled
from app.v4.hlr_schema_store import (
    SchemaNotFoundError,
    SchemaValidationError,
    resolve_schema_reference,
)
from app.v4.parsers import registered_extensions
from app.v4.parsers.hlr_excel_parser import sheet_matches_profile
from app.v4.parsers.hlr_schema import HLRSchemaValidationError
from app.v4.parsers.zip_entry_normalize import ensure_standard_path
from app.v4.profiles import get_registry, init_registry, _registry
from app.v4.reference_integration.attachments import (
    SUPPORTED_ATTACHMENT_EXTENSIONS,
    build_attachment_snapshots,
    build_main_snapshot,
    parse_attachment_options_form,
    validate_attachment_options_for_reference,
)
from app.v4.reference_integration.options import (
    ReferenceValidationError,
    parse_reference_options_form,
)


router = APIRouter()


def _resolve_requested_judges(
    judge_providers: Optional[list[str]],
    use_mock_llm: Optional[bool],
    *,
    registry=None,
) -> Optional[list[str]]:
    """Validate explicit judge candidate ids BEFORE creating any job/task dirs.

    - ``None`` / empty list -> ``None`` (no explicit selection; the task snapshot
      resolves the default set of available judge instances from the registry).
    - Non-empty explicit list -> must be a non-empty subset of registered,
      enabled, judge-capable instances (real mode additionally requires a local
      API key); invalid input raises HTTP 422 and never falls back to another set.
    - Mock mode accepts declared enabled judges without credentials and never
      invents undeclared models.
    - A deployment with no available judge at all (default request, not mock)
      also fails clearly with 422 before a job directory is created.
    """
    requested = list(judge_providers) if judge_providers else None
    try:
        reg = load_registry() if registry is None else registry
    except InvalidModelConfig as exc:
        # Registry errors are sanitised (no keys/URLs); server-side config problem.
        raise HTTPException(status_code=503, detail=f"模型注册表配置无效: {exc}") from None
    if use_mock_llm is not None:
        mock = bool(use_mock_llm)
    else:
        # No RuntimeContext is bound in the API request thread -> env fallback
        # (same semantics as app.v4.llm.factory.use_mock_llm()).
        mock = bool(mock_mode_enabled())
    try:
        from app import runtime_settings as _runtime_settings

        runtime = _runtime_settings.get_runtime_settings(registry=reg)
        roles_by_id = _runtime_settings.effective_roles_by_id(reg, runtime)
    except Exception:  # noqa: BLE001 — role preview/preflight falls back to registry roles
        roles_by_id = None
    try:
        if requested is not None:
            reg.select_judges(requested, mock=mock, roles_by_id=roles_by_id)
        elif not reg.enabled_judge_ids(mock=mock, roles_by_id=roles_by_id):
            raise InvalidModelConfig(
                "no available judge model: configure at least one enabled judge instance "
                "with a non-empty api_key in the local model registry, or enable mock mode"
            )
    except (InvalidModelSelection, InvalidModelConfig) as exc:
        raise HTTPException(status_code=422, detail=f"judge_providers: {exc}") from None
    return requested


# Issue #74: HLR file extensions come from the parser factory. New
# parsers registered in ``parsers/hlr_parser_factory.py`` are accepted
# here without changing the API surface.
SUPPORTED_HLR_EXTENSIONS = frozenset(registered_extensions())
# Issue #63 / Task 12 + Issue #74: v4 controller profile whitelist.
# Must match the directories under ``backend/app/v4/profiles/``.
# ``generic`` = 其他系统（通用）：解析完全由自定义表格样式驱动，必须显式选择
# 且同时提供样式；自动识别不会返回它（profile 未声明 auto_detect）。
ALLOWED_CONTROLLER_PROFILES = {"ams", "fgmc", "hscu", "rpdu", "generic"}

# 文件名安全字符：保留中英数 + . _ - + 空格 + 各种括号（合法 FS 字符）
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._\-一-龥\s()（）\[\]【】]")
MAX_FILE_BYTES = 50 * 1024 * 1024          # 50 MB 单文件
MAX_REQUEST_BYTES = 200 * 1024 * 1024      # 200 MB 总

# 流式写盘分块：20 并发上传时不能每个请求都把 50MB 一次性读进内存
_UPLOAD_CHUNK_BYTES = 1024 * 1024


class _RequestBudget:
    """单次请求所有上传文件的总字节预算。

    FastAPI 的 multipart 解析本身也会落盘/占内存，这里至少保证业务层不再
    额外把整份文件读进内存，并把「单请求总量」限制在 ``MAX_REQUEST_BYTES``。
    """

    def __init__(self, limit: int = MAX_REQUEST_BYTES) -> None:
        self._limit = int(limit)
        self.used = 0

    def add(self, size: int) -> None:
        self.used += int(size)
        if self.used > self._limit:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"request too large: uploaded files exceed "
                    f"{self._limit} bytes"
                ),
            )


def _original_filename(name: str) -> str:
    """multipart filename → 原始文件名（basename + GBK mojibake 修复）。

    Windows + curl 中文路径会在 multipart filename 字段做 GBK-as-latin1 mojibake。
    反向修复:把 latin-1 unicode 字符还原为 GBK 字节再按 GBK 解出真中文。
    仅在含非 ASCII 时尝试,失败则保持原值。附件下载用这份名字，落盘名另走
    :func:`_safe_filename`。
    """
    base = Path(name).name
    if any(ord(c) > 127 for c in base):
        try:
            base = base.encode("latin-1").decode("gbk")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return base


def _safe_filename(name: str) -> str:
    base = _original_filename(name).replace(" ", "_")
    cleaned = _SAFE_NAME_RE.sub("_", base)
    if not cleaned:
        raise HTTPException(status_code=422, detail=f"invalid filename: {name}")
    return cleaned


def _unique_attachment_name(dest_dir: Path, name: str) -> str:
    """附件落盘名：安全化后若重名，追加 ``_1`` / ``_2`` …，绝不覆盖已有文件。"""
    safe = _safe_filename(name)
    stem, suffix = Path(safe).stem, Path(safe).suffix
    candidate = safe
    n = 1
    while (dest_dir / candidate).exists():
        candidate = f"{stem}_{n}{suffix}"
        n += 1
    return candidate


def _require_security_level(level: str, field: str) -> str:
    """单个上传文件的密级必填校验。"""
    if level not in VALID_SECURITY_LEVELS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{field} is required and must be one of: "
                f"{', '.join(sorted(VALID_SECURITY_LEVELS))}"
            ),
        )
    return level


def _require_security_levels(levels: list[str], expected: int, field: str) -> list[str]:
    """多文件密级列表校验：数量与文件数一致，且每个值合法。"""
    if len(levels) != expected:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{field} must provide one security level per file "
                f"(got {len(levels)} for {expected} files)"
            ),
        )
    for level in levels:
        if level not in VALID_SECURITY_LEVELS:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field} contains invalid security level {level!r}; "
                    f"allowed: {', '.join(sorted(VALID_SECURITY_LEVELS))}"
                ),
            )
    return levels


async def _save_upload(
    file: UploadFile,
    dest_dir: Path,
    budget: Optional[_RequestBudget] = None,
    dest_name: Optional[str] = None,
) -> Path:
    """流式保存上传文件：1MB 分块，不在内存里保留整份文件。

    先写 ``.part`` 临时文件，成功后再 ``os.replace`` 原子替换；中途超限 /
    客户端断开时删除临时文件，不会留下半份可被管线读到的输入。
    """
    if not file.filename:
        raise HTTPException(status_code=422, detail="uploaded file has no filename")
    safe = dest_name or _safe_filename(file.filename)
    dest = dest_dir / safe
    tmp = dest.with_name(f".{dest.name}.part")
    total = 0
    try:
        with tmp.open("wb") as out:
            while True:
                chunk = await file.read(_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"file too large: {safe} "
                            f"({total} > {MAX_FILE_BYTES})"
                        ),
                    )
                if budget is not None:
                    budget.add(len(chunk))
                out.write(chunk)
        os.replace(tmp, dest)
    finally:
        # 成功时 tmp 已被 os.replace 移走（missing_ok 吞掉）；失败/客户端断开时
        # 清理半份文件，避免管线读到不完整输入。finally 也覆盖 BaseException。
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return dest


def _load_hlr_tables(hlr_path: Path) -> list[list[list[str]]]:
    """Load HLR file as list of 2D cell-text arrays (one per table/sheet).

    .docx → list of Word tables; .xlsx → list of sheets. Each table/sheet
    becomes a 2D array of stripped cell text strings. Lets the downstream
    ``_match_auto_detect`` operate on a format-agnostic structure.
    """
    # 自动识别在请求内同步跑，一旦读不出来就是未捕获异常 → 裸 500（任务还没创建，
    # 前端连日志都没有）。WPS 等第三方存盘的包条目名可能是反斜杠，先归一化再读。
    hlr_path = ensure_standard_path(hlr_path)

    ext = hlr_path.suffix.lower()
    if ext == ".docx":
        doc = Document(str(hlr_path))
        return [
            [[cell.text.strip() for cell in row.cells] for row in table.rows]
            for table in doc.tables
        ]
    if ext == ".xlsx":
        wb = openpyxl.load_workbook(str(hlr_path), data_only=True)
        try:
            return [
                [
                    ["" if c.value is None else str(c.value).strip() for c in row]
                    for row in ws.iter_rows(values_only=False)
                ]
                for ws in wb.worksheets
            ]
        finally:
            wb.close()
    raise ValueError(f"Unsupported SWHLR extension for auto-detect: {ext}")


def _match_auto_detect(tables: list[list[list[str]]], auto_detect: dict) -> bool:
    """Match a single auto_detect rule against a list of 2D cell-text arrays.

    Schema (same as AMS/FGMC/HSCU docx profiles):
      - ``required_rows`` (optional int): exact row count to match (legacy field)
      - ``min_rows`` (optional int): minimum row count to match (≥ N; used by
        profiles whose sample row count varies, e.g. RPDU has both 13 and 581
        row test files)
      - ``required_cols`` (optional int): exact column count to match
      - ``cell_patterns``: ``{"<col_idx>": {"contains"|"starts_with": "...",
        "row": N}}`` — 0-based column key, 0-based row offset (default 0)
    """
    required_rows = auto_detect.get("required_rows")
    min_rows = auto_detect.get("min_rows")
    required_cols = auto_detect.get("required_cols")
    cell_patterns = auto_detect.get("cell_patterns", {})

    for table in tables:
        rows = len(table)
        cols = max((len(row) for row in table), default=0)
        if required_rows is not None and rows != required_rows:
            continue
        if min_rows is not None and rows < min_rows:
            continue
        if required_cols is not None and cols != required_cols:
            continue

        matched = True
        for cell_pos, pattern in cell_patterns.items():
            row_idx = pattern.get("row", 0)
            col_idx = int(cell_pos)
            if row_idx >= rows or col_idx >= cols:
                matched = False
                break
            try:
                cell_text = table[row_idx][col_idx]
            except IndexError:
                matched = False
                break
            if "contains" in pattern and pattern["contains"] not in cell_text:
                matched = False
                break
            if "starts_with" in pattern and not cell_text.startswith(pattern["starts_with"]):
                matched = False
                break
        if matched:
            return True
    return False


def _detect_system_type(hlr_path: Path) -> str:
    """Auto-detect HLR file system type.

    ``.docx`` files keep the existing per-profile ``auto_detect`` rules.
    ``.xlsx`` files are matched by header semantics first: every profile's
    ``hlr_parser.field_map`` is tried against each sheet's header row (the
    same rules the Excel parser uses), so detection needs no controller-
    specific branch.  A unique match wins; multiple matches require a manual
    choice; no match falls back to the legacy ``auto_detect`` rules (keeps
    existing RPDU Excel workbooks detectable exactly as before).

    Ensures registry is initialized before scanning (coverage.py is synchronous,
    while init_registry() is called in the background runner thread).
    """
    if not _registry._profiles:
        init_registry(Path(__file__).resolve().parents[2] / "v4" / "profiles")

    tables = _load_hlr_tables(hlr_path)
    reg = get_registry()

    if hlr_path.suffix.lower() == ".xlsx":
        matches = [
            pid
            for pid in reg.list_ids()
            if any(
                sheet_matches_profile(table, reg.get(pid).hlr_parser.field_map)
                for table in tables
            )
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(
                "无法唯一识别 SWHLR Excel 所属系统类型（同时匹配："
                + "、".join(matches)
                + "），请手动选择系统类型上传。"
            )

    for pid in reg.list_ids():
        cfg = reg.get(pid)
        ad = cfg.auto_detect
        if not ad:
            continue
        if _match_auto_detect(tables, ad):
            return pid
    raise ValueError("无法识别 SWHLR 文件所属系统类型，请手动选择系统类型上传。")


@router.post('/coverage-analysis', response_model=V4AnalyzeResponse)
async def coverage_analysis(
    hlr_word_file: UploadFile = File(...),
    eoicd_publisher_file: Optional[UploadFile] = File(None),
    eoicd_subscriber_file: Optional[UploadFile] = File(None),
    traceability_files: list[UploadFile] = File(default=[]),
    # 任务附件：只存储、不参与任何解析/分析（供管理员事后在历史结果页下载）
    attachment_files: list[UploadFile] = File(default=[]),
    # Mock 仅由 .env 的 USE_MOCK_LLM 控制；此字段仅作显式覆盖（None = 不动 env）
    use_mock_llm: Optional[bool] = Form(None),
    # F3-02：缺省 None = 未显式指定（快照默认全部可用裁判）；显式提交必须为
    # 已注册可用 judge 实例子集（见 _resolve_requested_judges），不再默认 deepseek。
    judge_providers: Optional[list[str]] = Form(None),
    enable_traceability_prefilter: bool = Form(False),
    controller_profile: Optional[str] = Form(None),
    no_refine: bool = Form(False),
    hlr_schema: Optional[str] = Form(None),
    # 上传文件密级（每个文件必选）：public / commercial_secret
    hlr_word_file_security_level: str = Form(""),
    eoicd_publisher_file_security_level: str = Form(""),
    eoicd_subscriber_file_security_level: str = Form(""),
    traceability_files_security_levels: list[str] = Form(default=[]),
    attachment_files_security_levels: list[str] = Form(default=[]),
    # 引用解析增强（默认关闭；旧表单不提交这两个字段，保持仅存档行为）
    reference_options: Optional[str] = Form(None),
    attachment_files_options: Optional[str] = Form(None),
    # 未登录由 fastapi-users 返回 401；归属写入创建的任务（后续任务按 owner_id 隔离）
    user: User = Depends(current_user),
    # 审计用；FastAPI 自动注入，直接调用（测试）时可省略
    request: Request = None,
):
    started = time.perf_counter()
    # —— 字段校验 ——
    _hlr_ext = Path(hlr_word_file.filename or "").suffix.lower()
    if _hlr_ext not in SUPPORTED_HLR_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"hlr_word_file extension must be one of "
                f"{sorted(SUPPORTED_HLR_EXTENSIONS)} (got {_hlr_ext!r})"
            ),
        )

    if eoicd_publisher_file is None and eoicd_subscriber_file is None:
        raise HTTPException(status_code=422, detail="at least one of eoicd_publisher_file or eoicd_subscriber_file is required")

    for ef in (eoicd_publisher_file, eoicd_subscriber_file):
        if ef is not None and not ef.filename.lower().endswith(".xlsx"):
            raise HTTPException(status_code=422, detail=f"{ef.filename} must be .xlsx")

    _require_security_level(hlr_word_file_security_level, "hlr_word_file_security_level")
    if eoicd_publisher_file is not None:
        _require_security_level(
            eoicd_publisher_file_security_level,
            "eoicd_publisher_file_security_level",
        )
    if eoicd_subscriber_file is not None:
        _require_security_level(
            eoicd_subscriber_file_security_level,
            "eoicd_subscriber_file_security_level",
        )
    if enable_traceability_prefilter and traceability_files:
        _require_security_levels(
            traceability_files_security_levels,
            len(traceability_files),
            "traceability_files_security_levels",
        )
    if attachment_files:
        _require_security_levels(
            attachment_files_security_levels,
            len(attachment_files),
            "attachment_files_security_levels",
        )
        # 支撑材料仅支持文档/表格直接解析；PDF 等格式在上传阶段直接拒绝。
        for af in attachment_files:
            suffix = Path(af.filename or "").suffix.lower()
            if suffix not in SUPPORTED_ATTACHMENT_EXTENSIONS:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"attachment_files extension must be one of "
                        f"{sorted(SUPPORTED_ATTACHMENT_EXTENSIONS)} (got {suffix!r})"
                    ),
                )

    # 显式候选 ID 在创建任务目录之前按本地模型注册表校验（未知/禁用/非裁判/
    # 未配置/mock 模式下未声明的模型 → 422，不回退到默认集合）。
    requested_judges = _resolve_requested_judges(judge_providers, use_mock_llm)

    # —— 引用解析增强：严格选项/逐附件权限校验（在创建任务目录之前）——
    reference_options_submitted = not (
        reference_options is None
        or (isinstance(reference_options, str) and reference_options.strip() == "")
    )
    attachment_options_submitted = not (
        attachment_files_options is None
        or (isinstance(attachment_files_options, str) and attachment_files_options.strip() == "")
    )
    new_reference_form = reference_options_submitted or attachment_options_submitted
    try:
        resolved_reference_options = parse_reference_options_form(reference_options)
        attachment_option_items = parse_attachment_options_form(
            attachment_files_options, len(attachment_files)
        )
        attachment_option_items = validate_attachment_options_for_reference(
            attachment_option_items, resolved_reference_options
        )
    except ReferenceValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"reference options invalid: {exc.code} ({exc.message})",
        )
    if resolved_reference_options["enabled"]:
        if not controller_profile:
            raise HTTPException(
                status_code=422,
                detail=(
                    "启用引用解析增强时必须显式选择系统类型"
                    "（controller_profile），不允许自动识别预读"
                ),
            )
        if controller_profile not in ALLOWED_CONTROLLER_PROFILES:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"controller_profile: unsupported '{controller_profile}'; "
                    f"allowed: {', '.join(sorted(ALLOWED_CONTROLLER_PROFILES))}"
                ),
            )

    # —— 自定义表格样式：必须在创建任务目录之前解析校验 ——
    # 否则非法样式会留下一个永远不会启动的任务目录（幽灵任务）。
    resolved_schema = None
    # 直接调用路由函数的场景不经过 FastAPI 表单解析，缺省值仍是 Form(...) 哨兵；
    # 只有真正的字符串才算「传了样式」（空串按未传处理）。
    if isinstance(hlr_schema, str) and hlr_schema:
        # 表格样式是通用的「标签 → 标准字段」映射：Word 按行标签生效，
        # Excel 按表头行生效，因此不再限制文件类型。映射与文件不匹配时
        # 由解析器给出明确错误，或由用户在「解析规则」中修正。
        if not controller_profile:
            raise HTTPException(status_code=422, detail="使用自定义样式时请选择系统类型")
        try:
            resolved = resolve_schema_reference(hlr_schema)
        except (SchemaValidationError, HLRSchemaValidationError, SchemaNotFoundError) as e:
            raise HTTPException(status_code=422, detail=str(e))
        if resolved.mode == "native" and resolved.profile_id != controller_profile:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"内置模板 {resolved.template_id} 属于 {resolved.profile_id}，"
                    f"与系统类型 {controller_profile} 不一致"
                ),
            )
        resolved_schema = resolved.to_snapshot()

    # 通用系统没有内置解析规则：必须由自定义表格样式提供行标签映射。
    if controller_profile == "generic":
        if resolved_schema is None:
            raise HTTPException(
                status_code=422,
                detail="使用通用系统时请配置自定义表格样式",
            )
        if enable_traceability_prefilter and traceability_files:
            raise HTTPException(
                status_code=422,
                detail="通用系统暂不支持追溯预筛，请关闭后重试",
            )

    # —— 账号并发配额（ADR-013）：业务用户同时最多 1 个 pending/running 任务 ——
    # 先在上传前快速拒绝；真正权威的检查在 launch 前、进程锁内再做一次。
    ensure_can_submit(user, request=request, task_type="correctness")

    # —— 创建 Job 与目录（V4 路径：backend/output/v4/{job_id}/input/ + output/）——
    # 此刻**不登记**进任务列表：下面的保存上传与自动识别都可能抛错（413/422/500），
    # 那样请求就结束了、线程不会启动，登记了就是一条永远停在「等待开始」的幽灵任务。
    # 登记推迟到 launch_v4_pipeline（JobManager.new_job 有详细说明）。
    job = job_manager.new_job(
        task_type="correctness",
        owner_id=str(user.id),
        owner_username=user.email,
    )
    job_dir = get_output_root() / 'v4' / job.job_id
    input_dir = job_dir / 'input'
    input_dir.mkdir(parents=True, exist_ok=True)

    # —— 保存上传文件到 input/（1MB 分块流式写盘 + 单请求总预算）——
    budget = _RequestBudget()
    hlr_path = await _save_upload(hlr_word_file, input_dir, budget)
    pub_path = (
        await _save_upload(eoicd_publisher_file, input_dir, budget)
        if eoicd_publisher_file else None
    )
    sub_path = (
        await _save_upload(eoicd_subscriber_file, input_dir, budget)
        if eoicd_subscriber_file else None
    )

    trace_dir: Optional[Path] = None
    if enable_traceability_prefilter and traceability_files:
        trace_dir = input_dir / 'traceability'
        trace_dir.mkdir(parents=True, exist_ok=True)
        for tf in traceability_files:
            if not tf.filename.lower().endswith(".xlsx"):
                raise HTTPException(status_code=422, detail=f"traceability file {tf.filename} must be .xlsx")
            await _save_upload(tf, trace_dir, budget)

    # —— 任务附件：独立目录保存 ——
    # 落盘名与原始文件名分开：落盘名走安全化并处理重名；``name`` 保留原始
    # 文件名，管理员下载时用它作为 Content-Disposition 的文件名。
    # 旧表单（未提交引用相关字段）保持 {path,name,size} 仅存档记录；
    # 新表单记录额外权限/规范化/sha 快照，原件仍在 path 供历史下载。
    attachment_records: list[dict] = []
    if attachment_files:
        attach_dir = input_dir / 'attachment'
        attach_dir.mkdir(parents=True, exist_ok=True)
        for af in attachment_files:
            if not af.filename:
                raise HTTPException(status_code=422, detail="attachment file has no filename")
            dest_name = _unique_attachment_name(attach_dir, af.filename)
            saved = await _save_upload(af, attach_dir, budget, dest_name=dest_name)
            attachment_records.append({
                "path": saved.relative_to(job_dir).as_posix(),
                "name": _original_filename(af.filename),
                "size": saved.stat().st_size,
            })

    attachment_snapshots: Optional[list[dict]] = None
    main_snapshot: Optional[dict] = None
    if new_reference_form:
        try:
            attachment_snapshots = build_attachment_snapshots(
                job_dir=job_dir,
                uploaded=attachment_records,
                option_items=attachment_option_items,
                security_levels=attachment_files_security_levels,
                reference_options=resolved_reference_options,
                enabled=bool(resolved_reference_options["enabled"]),
            )
            if resolved_reference_options["enabled"]:
                main_snapshot = build_main_snapshot(
                    job_dir,
                    hlr_path,
                    reference_options=resolved_reference_options,
                    enabled=True,
                )
        except ReferenceValidationError as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise HTTPException(
                status_code=422,
                detail=f"reference attachments invalid: {exc.code} ({exc.message})",
            )

    # —— 上传文件密级清单（顺序 = 上传顺序，随任务 manifest 保存供历史/结果展示） ——
    security_level_entries: list[dict] = [
        {
            "slot": "hlr_word_file",
            "name": _original_filename(hlr_word_file.filename or ""),
            "security_level": hlr_word_file_security_level,
        },
    ]
    if eoicd_publisher_file is not None:
        security_level_entries.append({
            "slot": "eoicd_publisher_file",
            "name": _original_filename(eoicd_publisher_file.filename or ""),
            "security_level": eoicd_publisher_file_security_level,
        })
    if eoicd_subscriber_file is not None:
        security_level_entries.append({
            "slot": "eoicd_subscriber_file",
            "name": _original_filename(eoicd_subscriber_file.filename or ""),
            "security_level": eoicd_subscriber_file_security_level,
        })
    if trace_dir is not None:
        for idx, tf in enumerate(traceability_files):
            security_level_entries.append({
                "slot": "traceability_files",
                "name": _original_filename(tf.filename or ""),
                "security_level": traceability_files_security_levels[idx],
            })
    for record, level in zip(attachment_records, attachment_files_security_levels):
        security_level_entries.append({
            "slot": "attachment_files",
            "name": record["name"],
            "security_level": level,
        })

    # 自定义样式快照落盘（供追溯与续跑；未传样式时不写，任务目录内容不变）
    if resolved_schema is not None:
        (input_dir / "hlr_schema.json").write_text(
            json.dumps(resolved_schema, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # —— 自动识别或校验 controller_profile ——
    if controller_profile is None:
        if resolved_reference_options["enabled"]:
            # 启用引用时禁止上传阶段预读（前面已校验应显式提供 profile）。
            raise HTTPException(
                status_code=422,
                detail="启用引用解析增强时必须显式选择系统类型（controller_profile）",
            )
        # 读 docx/xlsx 是同步阻塞的；放线程池，避免 20 并发上传时卡住事件循环
        # （卡住期间所有轮询任务状态的请求也会一起变慢）。
        detected = await run_in_threadpool(_detect_system_type, hlr_path)
        controller_profile = detected
        print(f"自动识别系统类型: {controller_profile}")
    else:
        if controller_profile not in ALLOWED_CONTROLLER_PROFILES:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"controller_profile: unsupported '{controller_profile}'; "
                    f"allowed: {', '.join(sorted(ALLOWED_CONTROLLER_PROFILES))}"
                ),
            )

    launch_attachment_records = (
        attachment_snapshots if new_reference_form else attachment_records
    )

    audit_detail = {
        '任务编号': job.job_id,
        '任务类型': catalog.task_type_label('correctness'),
        '密级': security_levels_label(
            entry["security_level"] for entry in security_level_entries
        ),
        '系统类型': catalog.profile_label(controller_profile),
        'HLR 文件': hlr_path.name,
        'EoICD 发布方文件': pub_path.name if pub_path else '未提供',
        'EoICD 订阅方文件': sub_path.name if sub_path else '未提供',
        '追溯文件数': len(traceability_files),
        '评审模型': '、'.join(
            catalog.model_label(item) for item in (requested_judges or [])
        ) or '未指定',
        '模拟模式': (
            '跟随系统配置' if use_mock_llm is None else ('开启' if use_mock_llm else '关闭')
        ),
        '自定义表格样式': '使用' if resolved_schema is not None else '未使用',
        '追溯预筛': '开启' if enable_traceability_prefilter else '关闭',
        '引用解析增强': '开启' if resolved_reference_options["enabled"] else '关闭',
        '引用参与附件数': sum(
            1 for item in (launch_attachment_records or [])
            if item.get("selected") is True
        ),
    }

    # —— 后台线程跑 V4 管线（use_mock_llm 由 runner 在线程内绑定运行上下文） ——
    try:
        with submission_slot(user, request=request, task_type="correctness"):
            launch_v4_pipeline(
                job=job,
                job_dir=job_dir,
                hlr_path=hlr_path,
                publisher_path=pub_path,
                subscriber_path=sub_path,
                trace_dir=trace_dir,
                judge_providers=requested_judges,
                use_mock_llm=use_mock_llm,
                controller_profile=controller_profile,
                no_refine=no_refine,
                hlr_schema=resolved_schema,
                security_levels=security_level_entries,
                attachment_files=launch_attachment_records,
                reference_options=(
                    resolved_reference_options if new_reference_form else None
                ),
                main_snapshot=main_snapshot,
            )
    except QuotaExceeded:
        # 早期检查通过后、上传期间账号可能有另一个任务开始；此时任务尚未登记，
        # 清掉本次上传目录，避免留下幽灵历史记录。
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001 — 记录失败后按原逻辑返回 503 等
        record_event(
            request=request,
            category=catalog.CATEGORY_OPERATION,
            module='jobs',
            action='task_create',
            summary=f'创建正确性分析任务失败：{type(exc).__name__}',
            user=user,
            target_type='job',
            target_id=job.job_id,
            target_label='正确性分析任务',
            detail=audit_detail,
            result=catalog.RESULT_FAILURE,
            error=str(exc),
            duration_ms=elapsed_ms(started),
        )
        raise

    record_event(
        request=request,
        category=catalog.CATEGORY_OPERATION,
        module='jobs',
        action='task_create',
        summary=(
            f'创建正确性分析任务（{catalog.profile_label(controller_profile)}）'
        ),
        user=user,
        target_type='job',
        target_id=job.job_id,
        target_label='正确性分析任务',
        detail=audit_detail,
        duration_ms=elapsed_ms(started),
    )

    return V4AnalyzeResponse(
        job_id=job.job_id,
        status=job.status.value,
        message='V4 反向管线任务已创建',
    )