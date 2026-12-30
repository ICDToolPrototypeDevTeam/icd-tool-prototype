# -*- coding: utf-8 -*-
"""V4.0 FastAPI Pydantic Schemas。

ADR-001 Issue A：
- V4Job* 响应 schema 不与 V3 Job* schema 互通（独立 import、无依赖）；
- `mock_models` 取值规则严格按 ADR-001 D5。
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from app.job_manager import JobStatus


class SystemType(str, Enum):
    HVAC = "hvac"
    FUEL = "fuel"
    HYDRAULIC = "hscu"


# ============================================================================
# 上传接口响应
# ============================================================================


class V4AnalyzeResponse(BaseModel):
    """POST /api/v4/coverage-analysis 同步返回；后台任务在 thread 中执行。"""

    job_id: str
    status: str
    message: str


# ============================================================================
# 状态接口响应
# ============================================================================


class V4ReuseStats(BaseModel):
    """恢复运行中的实时复用计数（判定条数：命中复用 / 重新分析）。"""

    reused: int = 0
    rerun: int = 0


class V4TokenUsage(BaseModel):
    """任务累计 token 用量（只对外暴露总量）。

    ``None``（响应中该字段为 null）= 该任务没有统计口径（旧任务 / CLI）；
    ``{"total_tokens": 0}`` = 已统计但确实为 0（如 MOCK 模式）。前端据此
    区分「显示为空」与「显示 0」。
    """

    total_tokens: int = 0


class V4FileSecurityLevel(BaseModel):
    """单个上传文件的密级（创建任务时逐个手选，随 manifest 保存）。"""

    slot: str = ""
    name: str = ""
    security_level: str


class V4JobError(BaseModel):
    """结构化失败信息。

    问题 5 的根因修复：后端此前只把原因塞进一句 message，且 `/result` 在非
    completed 时返回 409，前端拿不到 → 所有失败在 UI 上同形。
    """

    category: str = 'INTERNAL'
    title: str = ''
    stage: str = ''
    stage_index: Optional[int] = None
    error_type: str = ''
    message: str = ''
    detail: str = ''
    traceback_tail: str = ''
    hint: str = ''
    at: str = ''


class V4LogLine(BaseModel):
    """任务日志单行。seq 在单个任务内单调递增，供增量拉取做偏移。"""

    seq: int
    ts: str = ''
    level: str = 'info'
    text: str


class V4JobLogsResponse(BaseModel):
    """GET /api/v4/jobs/{job_id}/logs 响应。"""

    job_id: str
    lines: list[V4LogLine] = []
    next_offset: int = 0
    truncated: bool = False


class V4JobStatusResponse(BaseModel):
    """GET /api/v4/jobs/{job_id} 响应。"""

    job_id: str
    status: JobStatus
    task_type: str = "correctness"
    stage: str = ""
    stage_index: Optional[int] = None
    stage_total: Optional[int] = None
    case_index: Optional[int] = None
    case_total: Optional[int] = None
    message: Optional[str] = None
    resumed: bool = False
    reuse: Optional[V4ReuseStats] = None
    mock_models: list[str] = []
    # 本次运行是否 MOCK 模式（结果页据此提示「模拟数据不可用于验收」）
    mock: bool = False
    # 已请求终止、等待管线在检查点停止
    cancel_requested: bool = False
    # 累计 token 用量；旧任务 / 尚未开始统计时为 None
    token_usage: Optional[V4TokenUsage] = None
    # 结构化失败信息；成功 / 运行中为 None
    error: Optional[V4JobError] = None
    created_at: str
    updated_at: str


class V4JobListItem(BaseModel):
    """GET /api/v4/jobs 列表项（轻量，不含结果字段）。"""

    job_id: str
    task_type: str = "correctness"
    status: JobStatus
    message: Optional[str] = None
    created_at: str
    updated_at: str
    input_files: list[str] = []
    # 任务归属账号（仅展示；权限判断仍用 Job.owner_id）
    owner_username: Optional[str] = None


# ============================================================================
# 结果接口响应
# ============================================================================


class V4JobOutputs(BaseModel):
    """V4 输出文件存在性布尔（反向 6 类对外）。"""

    eoicd_xlsx: bool
    consistency_deepseek_xlsx: bool
    consistency_minimax_xlsx: bool
    consistency_qwen_xlsx: bool
    consensus_xlsx: bool
    analysis_xlsx: bool = False


class PublicAdoptedModelV1(BaseModel):
    instance_id: str
    display_name: str
    adopted_requirement_count: int


class PublicTaskSummaryV1(BaseModel):
    """Positive task-level facts only; never carries diagnostics."""

    total_requirements: int
    adopted_models: list[PublicAdoptedModelV1] = []
    zero_adopted_requirements: int


class PublicArtifactV1(BaseModel):
    key: str
    kind: str
    label: str
    filename: str
    exists: bool
    display_name: Optional[str] = None
    model_instance_id: Optional[str] = None


class PublicTaskResultV1(BaseModel):
    overview: PublicTaskSummaryV1
    reports: list[PublicArtifactV1] = []


class V4JobResultSummary(BaseModel):
    """V4 反向管线结果摘要。"""

    eoicd_count: int = 0
    eoicd_blocks_total: int = 0
    eoicd_blocks_matched: int = 0
    hlr_count: int = 0
    matched_count: int = 0
    pending_count: int = 0
    unmatched_count: int = 0
    judged_count: int = 0
    agreement_distribution: dict = {}
    star_distribution: dict = {}
    status_distribution: dict = {}
    average_star_rating: float = 0.0


class V4JobResultResponse(BaseModel):
    """GET /api/v4/jobs/{job_id}/result 响应。"""

    job_id: str
    status: JobStatus
    task_type: str = "correctness"
    summary: V4JobResultSummary
    outputs: V4JobOutputs
    mock_models: list[str]
    errors: list[str]
    # 累计 token 用量；旧任务为 None
    token_usage: Optional[V4TokenUsage] = None
    # 上传文件密级（创建任务时逐个手选）；旧任务为空列表
    security_levels: list[V4FileSecurityLevel] = []
    # 去重后的密级汇总文案（如「公开、普通商密」）；旧任务为「未设置」
    security_level_label: str = "未设置"
    # 引用解析增强安全摘要（仅计数/原因码）；旧任务或未启用为 None
    reference_summary: Optional[dict] = None
    # F3-05 additive neutral view; None for historical tasks without manifest.
    overview: Optional[PublicTaskSummaryV1] = None
    reports: Optional[list[PublicArtifactV1]] = None


# ============================================================================
# 正向完整性分析（EoICD → HLR）结果接口响应
# ============================================================================


class V4ForwardJobOutputs(BaseModel):
    """正向完整性分析输出文件存在性布尔（2 类对外）。"""

    forward_xlsx: bool
    forward_docx: bool


class V4ForwardJobResultSummary(BaseModel):
    """V4 正向完整性分析结果摘要。"""

    analysis_mode: str = ""
    total_blocks: int = 0
    covered_direct: int = 0
    covered_aggregate: int = 0
    parent_referenced: int = 0
    possible: int = 0
    uncovered: int = 0
    unsupported: int = 0
    input_error: int = 0
    ai_reviewed: int = 0
    eoicd_count: int = 0
    hlr_count: int = 0


class V4ForwardJobResultResponse(BaseModel):
    """GET /api/v4/jobs/{job_id}/result（task_type=completeness）响应。"""

    job_id: str
    status: JobStatus
    task_type: str = "completeness"
    summary: V4ForwardJobResultSummary
    outputs: V4ForwardJobOutputs
    errors: list[str]
    # 累计 token 用量；旧任务为 None
    token_usage: Optional[V4TokenUsage] = None
    # 上传文件密级（创建任务时逐个手选）；旧任务为空列表
    security_levels: list[V4FileSecurityLevel] = []
    security_level_label: str = "未设置"


# ============================================================================
# 历史结果：列表与删除
# ============================================================================


class V4HistoryOutputs(BaseModel):
    """历史结果里各类产物的存在性（反向 6 类 + 正向 2 类，与下载接口一一对应）。"""

    eoicd_xlsx: bool = False
    consistency_deepseek_xlsx: bool = False
    consistency_minimax_xlsx: bool = False
    consistency_qwen_xlsx: bool = False
    consensus_xlsx: bool = False
    analysis_xlsx: bool = False
    forward_xlsx: bool = False
    forward_docx: bool = False


class V4HistoryAttachment(BaseModel):
    """任务附件（上传时只保存、不参与分析）。

    ``index`` 为该附件在 manifest ``params.attachment_files`` 列表中的下标，
    管理员下载接口用它定位文件；``name`` 是上传时的原始文件名（下载时使用），
    ``size`` 为字节数，仅用于展示。
    """

    index: int
    name: str
    size: int = 0


class V4HistoryInput(BaseModel):
    """历史结果中可下载的上传输入文件（HLR / EoICD / 追溯表）。

    ``index`` 为该文件在 manifest 参数快照中的完整顺序下标（缺失文件也占位，
    不会让后续文件下标前移）；下载接口 ``GET /jobs/{job_id}/inputs/{index}``
    用它定位。``kind`` 取 ``hlr`` / ``publisher`` / ``subscriber`` /
    ``traceability``，前端据此显示文件类别。
    """

    index: int
    kind: str
    name: str
    size: int = 0


class V4HistoryItem(BaseModel):
    """GET /api/v4/history 列表项。

    **磁盘口径**：列的是 ``output/v4/`` 下的任务目录，因此内存里没有的任务
    （进程重启前就跑完的）同样会出现 —— 这正是历史结果页与 ``/jobs`` 的区别。
    """

    job_id: str
    # 任务归属账号（仅展示；权限判断仍用 manifest 的 owner_id）
    owner_username: Optional[str] = None
    task_type: str = ""
    # JobStatus 的取值；目录里没有可读 manifest（上传失败留下的残留目录）时为 "unknown"
    status: str = "unknown"
    message: Optional[str] = None
    created_at: str
    updated_at: str
    finished_at: Optional[str] = None
    input_files: list[str] = []
    outputs: V4HistoryOutputs = V4HistoryOutputs()
    # 该任务目录占用的字节数（含上传的输入文件与中间产物），删除前据此告知释放空间
    size_bytes: int = 0
    # 目录里是否有运行日志（job.log）。**不属于** outputs：那是「八类对外产物」的
    # 词汇表，而日志是任务跑过就有的过程记录 —— 失败 / 中断的任务往往一个产物都
    # 没有，日志却是它唯一能给出的东西，前端据此单独给一个下载入口。
    has_log: bool = False
    # 目录里是否有反向匹配中间产物（output/reverse_matches.json，Step 3 输出）。
    # 同样不属于 outputs；按 ADR-001 D7 预留的「新开子路由」方式为它单独开了
    # 只读查看入口（GET /jobs/{job_id}/intermediates/reverse-matches），其余
    # 6 类中间产物仍不暴露。只有反向任务会写它，正向任务恒为 False。
    has_reverse_matches: bool = False
    # 本次运行是否 MOCK（含义同状态接口：模拟数据不可用于验收）
    mock: bool = False
    # 累计 token 用量；旧 manifest 无该字段时为 None
    token_usage: Optional[V4TokenUsage] = None
    # 上传文件密级（创建任务时逐个手选）；旧 manifest 无该字段时为空列表 / 未设置
    security_levels: list[V4FileSecurityLevel] = []
    security_level_label: str = "未设置"
    # 任务附件（只存储、不参与分析）。**仅管理员可见**：普通用户的列表项由
    # 后端置为空数组，文件名也不下发（下载接口同样仅管理员可用）。
    attachments: list[V4HistoryAttachment] = []
    # 上传的输入文件（HLR / EoICD 发布方 / 订阅方 / 追溯表）下载清单。
    # **仅管理员可见**：与附件同一口径，普通用户拿到的列表项为空数组。
    inputs: list[V4HistoryInput] = []
    # F3-05 neutral on-demand projection from the published manifest; legacy
    # history has these absent (None), never inferred from present-day config.
    overview: Optional[PublicTaskSummaryV1] = None
    reports: Optional[list[PublicArtifactV1]] = None


class V4HistoryDeleteRequest(BaseModel):
    """POST /api/v4/history/delete 请求体。

    ``confirm`` 必须显式为 ``true``：删除是整目录 ``rmtree``，不可恢复。
    """

    job_ids: list[str]
    confirm: bool = False


class V4HistoryDeleteResult(BaseModel):
    """单个任务删除成功的结果。"""

    job_id: str
    freed_bytes: int = 0


class V4HistoryDeleteFailure(BaseModel):
    """单个任务删除失败的结果（不影响同批其它任务）。"""

    job_id: str
    error: str


class V4HistoryDeleteResponse(BaseModel):
    """POST /api/v4/history/delete 响应。"""

    deleted: list[V4HistoryDeleteResult] = []
    failed: list[V4HistoryDeleteFailure] = []
    total_freed_bytes: int = 0


# ============================================================================
# 运行时模型设置
# ============================================================================


class V4ModelOverrideUpdate(BaseModel):
    """PUT /api/v4/settings 的单个模型实例更新（F3-02 动态形式 + 角色配置）。

    只允许 ``model``、``thinking`` 与 ``roles`` 三个非秘密字段。字段类型严格：
    ``model`` 必须是非空字符串（先去首尾空格再校验长度，与旧模型名契约一致），
    ``thinking`` 必须是布尔值；``roles`` 为角色名称列表，显式 ``null`` 表示
    清除角色覆盖、回到 YAML 默认。其他非法值在路由层返回 422。

    ``extra="allow"`` 不是放行未知字段：路由会检查 ``model_extra``，发现任何
    其他字段（包括 ``api_key`` / ``url`` / ``base_url`` 等）都会显式返回 422，
    且不会在错误消息中回显提交值。这样可避免 FastAPI 默认校验错误把调用方
    误填的密钥原样回显到响应中。
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    model: Optional[StrictStr] = Field(default=None, min_length=1, max_length=200)
    thinking: Optional[StrictBool] = None
    roles: Optional[list[StrictStr]] = None


class V4ModelSettingsUpdate(BaseModel):
    """PUT /api/v4/settings 请求体：旧三模型契约（全量）或动态 ``models`` 更新。

    - 旧前端 / 旧脚本：提交 ``deepseek_model / minimax_model / qwen_model`` 三个
      模型名（必填）与可省略的思考开关；省略的开关保留当前生效值。仍与改动前
      一致，只映射到旧三个模型实例。
    - 新动态形式：只提交 ``{"models": {"<实例ID>": {"model": ..., "thinking": ...}}}``，
      可只更新其中一个字段。两种形式不能混用，否则 422。
    - 未知字段（顶层或 ``models`` 条目内）由路由显式拒绝为 422，不静默忽略，
      防止借设置接口新增密钥/端点字段。``extra="allow"`` 仅用于让路由给出
      不含提交值的统一错误（见 :class:`V4ModelOverrideUpdate`）。
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    deepseek_model: Optional[str] = Field(default=None, min_length=1, max_length=200)
    minimax_model: Optional[str] = Field(default=None, min_length=1, max_length=200)
    qwen_model: Optional[str] = Field(default=None, min_length=1, max_length=200)
    deepseek_thinking: Optional[bool] = None
    minimax_thinking: Optional[bool] = None
    qwen_thinking: Optional[bool] = None
    # F3-02：按注册实例 ID 的动态非秘密更新（可省略）
    models: Optional[dict[str, V4ModelOverrideUpdate]] = None


class V4ModelOption(BaseModel):
    """单个已声明模型的公开元数据（不含密钥、URL 或主机）。"""

    id: str
    display_name: str
    adapter: str
    model: str
    default_model: str
    roles: list[str]
    default_roles: list[str] = Field(default_factory=list)
    thinking: bool
    thinking_supported: bool
    thinking_default: bool
    max_concurrency: Optional[int] = None
    enabled: bool
    configured: bool
    status: str
    overridden: dict[str, bool]


class V4RoleResolution(BaseModel):
    """按生效角色解析出的分工预览（链顺序 = 模型注册表实例顺序）。"""

    judge_candidates: list[str] = Field(default_factory=list)
    judge_target: int = 0
    labeler: list[str] = Field(default_factory=list)
    reviewer: list[str] = Field(default_factory=list)
    narrator: list[str] = Field(default_factory=list)


class V4ModelSettings(BaseModel):
    """GET/PUT /api/v4/settings 响应：旧字段兼容 + 动态模型列表。"""

    deepseek_model: str
    minimax_model: str
    qwen_model: str
    # 思考模式开关：默认开启；当前 MiniMax 接口暂不识别关闭参数
    deepseek_thinking: bool = True
    minimax_thinking: bool = True
    qwen_thinking: bool = True
    # False = 沿用部署配置（backend/.env）或 factory 默认值
    customized: bool = False
    # 仅 customized=True 时有值（ISO 8601，带 +08:00 偏移）
    updated_at: Optional[str] = None
    # F3-02：已声明模型的非秘密公开元数据（含当前有效值/角色/思考/adapter/状态）
    models: list[V4ModelOption] = Field(default_factory=list)
    role_resolution: Optional[V4RoleResolution] = None


# ============================================================================
# HLR 表格样式管理（自定义样式 CRUD / 文档扫描 / 试解析）
# ============================================================================


class V4HLRSchemaCreate(BaseModel):
    """POST /api/v4/hlr-schemas 请求体。"""

    name: str
    config: dict


class V4HLRSchemaUpdate(BaseModel):
    """PUT /api/v4/hlr-schemas/{schema_id} 请求体（全量替换）。"""

    name: str
    config: dict


class V4HLRSchemaItem(BaseModel):
    """样式列表项 / 新建与更新的响应。"""

    id: str
    name: str
    source: str  # "builtin" | "custom"
    deletable: bool
    usable_for_custom_style: bool
    config: dict
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class V4HLRSchemaListResponse(BaseModel):
    """GET /api/v4/hlr-schemas 响应。"""

    schemas: list[V4HLRSchemaItem]


class V4HLRSchemaScanRow(BaseModel):
    """扫描结果中的一行：第 0 列行标签 + 第 1 列值预览。"""

    label: str
    value_preview: str


class V4HLRSchemaScanTable(BaseModel):
    """扫描结果中的一张表。"""

    table_index: int
    row_count: int
    column_count: int
    looks_like_requirement: bool
    rows: list[V4HLRSchemaScanRow]


class V4HLRSchemaScanResponse(BaseModel):
    """POST /api/v4/hlr-schemas/scan 响应。"""

    tables: list[V4HLRSchemaScanTable]


class V4HLRSchemaPreviewRequirement(BaseModel):
    """试解析结果中的单条需求（正文/原理截断为预览）。"""

    requirement_id: str
    content_preview: str = ""
    rationale_preview: str = ""
    extra_fields: dict = {}


class V4HLRSchemaPreviewWarning(BaseModel):
    """试解析警告（重复 ID / 空正文 / 解析器登记项）。"""

    kind: str
    message: str


class V4HLRSchemaPreviewResponse(BaseModel):
    """POST /api/v4/hlr-schemas/preview 响应。"""

    total_count: int
    requirements: list[V4HLRSchemaPreviewRequirement]
    warnings: list[V4HLRSchemaPreviewWarning]
    parse_warnings: list[dict] = []
    hook_applied: bool = False


# ============================================================================
# HLR 系统类型识别预览
# ============================================================================


class V4HLRDetectionEvidence(BaseModel):
    """单条识别依据（只包含统计、字段名或配置关键词，不返回需求正文）。"""

    kind: str  # requirement_id_prefix | structure | title | keyword | filename
    text: str


class V4HLRDetectionCandidate(BaseModel):
    """一个内置系统候选的评分与依据。"""

    profile: str
    display_name: str
    score: float
    evidence: list[V4HLRDetectionEvidence] = Field(default_factory=list)


class V4HLRDetectionResponse(BaseModel):
    """POST /api/v4/hlr/detect-profile 响应。"""

    status: str  # resolved | ambiguous | unknown
    recommended: Optional[str] = None
    confidence: str  # high | medium | low
    candidates: list[V4HLRDetectionCandidate] = Field(default_factory=list)
    message: str
