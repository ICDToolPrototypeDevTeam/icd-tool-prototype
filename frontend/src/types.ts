export type PageState = 'upload' | 'processing' | 'success' | 'error';

export interface FileItem {
  id: string;
  name: string;
  size: number;
  type: 'excel' | 'word';
  file?: File;
  /** 该文件的密级（上传时手选）；空串 / 未设置 = 尚未选择 */
  securityLevel?: SecurityLevel | '';
}

/** 单个上传文件的密级（随任务保存，用于历史 / 结果展示）。 */
export interface V4FileSecurityLevel {
  slot: string
  name: string
  security_level: SecurityLevel
}

// ========== V4 Types ==========

/** 任务累计 token 用量（只对外暴露总量）。null = 该任务未统计（旧任务）。 */
export interface V4TokenUsage {
  total_tokens: number
}

export type V4DownloadKind =
  | 'eoicd-xlsx'
  | 'consistency/deepseek'
  | 'consistency/minimax'
  | 'consistency/qwen'
  | 'consensus-xlsx'
  | 'analysis-xlsx'

export type V4JobStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'interrupted'
  | 'abandoned'
  | 'canceled'

export type V4TaskType = 'correctness' | 'completeness'

/** 结构化失败信息（后端按异常分类，前端据此区分根因）。 */
export interface V4JobError {
  category: string
  title: string
  stage: string
  stage_index: number | null
  error_type: string
  message: string
  detail: string
  traceback_tail: string
  hint: string
  at: string
}

/** 任务日志单行。seq 在单个任务内单调递增，用于增量拉取。 */
export interface V4LogLine {
  seq: number
  ts: string
  level: string
  text: string
}

export interface V4JobLogsResponse {
  job_id: string
  lines: V4LogLine[]
  next_offset: number
  truncated: boolean
}

export interface V4JobStatusResponse {
  job_id: string
  status: V4JobStatus
  stage: string
  // 以下 5 个字段（含末尾的 message）后端为 Optional[...]，会回 null：新任务
  // 在第一步上报进度之前即为此状态；老 manifest 的进度由后端从 message 回落
  // 解析（_parse_progress），通常仍有值
  stage_index: number | null
  stage_total: number | null
  case_index: number | null
  case_total: number | null
  message: string | null
  /** 本次运行是否为中断后的恢复运行 */
  resumed?: boolean
  /** 恢复运行的实时复用计数（按模型调用次数计：缓存复用 / 接续调用） */
  reuse?: { reused: number; rerun: number } | null
  mock_models: string[]
  /** 本次运行是否为 MOCK 模式（结果页据此提示「模拟数据，不可用于验收」） */
  mock: boolean
  /** 已请求终止，等待管线在检查点停止 */
  cancel_requested: boolean
  /** 累计 token 用量；null = 该任务未统计（旧任务） */
  token_usage?: V4TokenUsage | null
  /** 结构化失败信息；成功 / 运行中为 null */
  error: V4JobError | null
  created_at: string
  updated_at: string
}

export interface V4JobListItem {
  job_id: string
  task_type: V4TaskType
  status: V4JobStatus
  message: string | null
  created_at: string
  updated_at: string
  input_files: string[]
  /** 任务归属账号（仅展示；权限判断仍由后端按 owner_id 执行） */
  owner_username?: string | null
}

/** 引用解析增强安全摘要（仅计数/原因码，无证据正文、文件名或路径）。 */
export interface V4ReferenceSummary {
  enabled: boolean
  affected_count?: number
  resolved_count?: number
  gap_count?: number
  critical_unresolved_count?: number
  gap_reason_counts?: Record<string, number>
  all_verified?: boolean
}

/** F3-05 普通任务的中性模型采用概况：只统计实际采用，不是调用次数或票数。 */
export interface PublicAdoptedModelV1 {
  instance_id: string
  display_name: string
  adopted_requirement_count: number
}

export interface PublicTaskOverviewV1 {
  total_requirements: number
  adopted_models: PublicAdoptedModelV1[]
  zero_adopted_requirements: number
}

/** 清单描述符；key 是不透明下载键，label / 顺序原样来自服务端。 */
export interface PublicReportV1 {
  key: string
  kind: string
  label: string
  filename: string
  exists: boolean
  display_name?: string | null
  model_instance_id?: string | null
}

export interface V4JobResultResponse {
  job_id: string
  status: string
  summary: {
    eoicd_count: number
    hlr_count: number
    pending_count: number
    unmatched_count: number
    star_distribution: Record<string, number>
    status_distribution: Record<string, number>
    average_star_rating: number
    agreement_distribution?: Record<string, number>
  }
  outputs: {
    eoicd_xlsx: boolean
    consistency_deepseek_xlsx: boolean
    consistency_minimax_xlsx: boolean
    consistency_qwen_xlsx: boolean
    consensus_xlsx: boolean
    analysis_xlsx: boolean
  }
  mock_models: string[]
  errors: string[]
  /** 累计 token 用量；null = 该任务未统计（旧任务） */
  token_usage?: V4TokenUsage | null
  /** 上传文件密级清单；旧任务为空数组 */
  security_levels?: V4FileSecurityLevel[] | null
  /** 密级汇总文案（去重）；未设置时为「未设置」 */
  security_level_label?: string
  /** 引用解析增强安全摘要；未启用或旧任务为 null/缺省 */
  reference_summary?: V4ReferenceSummary | null
  /** F3-05 增量字段；旧任务/旧后端缺省或为 null，不得据此补造采用统计。 */
  overview?: PublicTaskOverviewV1 | null
  reports?: PublicReportV1[] | null
}

// ========== V4 Forward (Completeness) Types ==========

export type ForwardAnalysisMode = 'full' | 'trace'

export type V4ForwardDownloadKind = 'forward-xlsx' | 'forward-docx'

export interface V4ForwardJobResultResponse {
  job_id: string
  status: string
  summary: {
    analysis_mode: ForwardAnalysisMode
    total_blocks: number
    covered_direct: number
    covered_aggregate: number
    parent_referenced: number
    possible: number
    uncovered: number
    unsupported: number
    input_error: number
    ai_reviewed: number
    eoicd_count: number
    hlr_count: number
  }
  outputs: {
    forward_xlsx: boolean
    forward_docx: boolean
  }
  errors: string[]
  /** 累计 token 用量；null = 该任务未统计（旧任务） */
  token_usage?: V4TokenUsage | null
  /** 上传文件密级清单；旧任务为空数组 */
  security_levels?: V4FileSecurityLevel[] | null
  /** 密级汇总文案（去重）；未设置时为「未设置」 */
  security_level_label?: string
}

// ========== V4 History（服务器上保留的历史结果）==========

/** 历史结果里各类产物的存在性（后端 V4HistoryOutputs）。 */
export interface V4HistoryOutputs {
  eoicd_xlsx: boolean
  consistency_deepseek_xlsx: boolean
  consistency_minimax_xlsx: boolean
  consistency_qwen_xlsx: boolean
  consensus_xlsx: boolean
  analysis_xlsx: boolean
  forward_xlsx: boolean
  forward_docx: boolean
}

/** 任务附件（上传时只保存、不参与分析）；后端只对管理员下发。 */
export interface V4HistoryAttachment {
  /** 在任务 manifest 附件清单中的下标，下载地址用它定位文件 */
  index: number
  /** 上传时的原始文件名（下载时作为保存名） */
  name: string
  /** 字节数；仅用于展示 */
  size: number
}

/** 历史结果里可下载的上传输入文件（HLR / EoICD / 追溯表）；后端只对管理员下发。 */
export interface V4HistoryInput {
  /** 在 manifest 参数快照完整顺序中的下标（缺失文件也占位），下载地址用它定位 */
  index: number
  /** hlr | publisher | subscriber | traceability */
  kind: string
  /** 上传时的原始文件名（下载时作为保存名） */
  name: string
  /** 字节数；仅用于展示 */
  size: number
}

/**
 * 历史结果条目。**磁盘口径**：后端扫的是 output/v4/ 下的任务目录，
 * 因此进程重启前就跑完的任务（内存里已经没有了）同样会出现。
 */
export interface V4HistoryItem {
  job_id: string
  /** 任务归属账号（仅展示；权限判断仍由后端按 manifest 的 owner_id 执行） */
  owner_username?: string | null
  /** 'correctness' | 'completeness'；目录里没有可读 manifest 时为空串 */
  task_type: string
  /** V4JobStatus 取值；目录里没有可读 manifest 时为 'unknown' */
  status: string
  message: string | null
  created_at: string
  updated_at: string
  finished_at: string | null
  input_files: string[]
  outputs: V4HistoryOutputs
  /** 该任务目录占用的字节数（含上传的输入文件与中间产物） */
  size_bytes: number
  /** 目录里是否有运行日志（job.log）；失败/中断的任务也可能有，是最需要日志的场景 */
  has_log: boolean
  /** 目录里是否有反向匹配中间产物（output/reverse_matches.json）；只有反向任务可能有 */
  has_reverse_matches: boolean
  mock: boolean
  /** 累计 token 用量；null = 旧任务（升级前未统计），前端不展示 */
  token_usage?: V4TokenUsage | null
  /** 上传文件密级清单；旧任务为空数组 */
  security_levels?: V4FileSecurityLevel[] | null
  /** 密级汇总文案（去重）；未设置时为「未设置」 */
  security_level_label?: string
  /** 任务附件（只存储、不参与分析）。普通用户恒为空数组（后端不下发文件名） */
  attachments: V4HistoryAttachment[]
  /** 上传的输入文件下载清单。普通用户恒为空数组（后端不下发） */
  inputs?: V4HistoryInput[] | null
  /** F3-05 反向任务的轻量中性概况与清单；旧任务缺省或为 null。 */
  overview?: PublicTaskOverviewV1 | null
  reports?: PublicReportV1[] | null
}

export interface V4HistoryDeleteResponse {
  deleted: { job_id: string; freed_bytes: number }[]
  failed: { job_id: string; error: string }[]
  total_freed_bytes: number
}

// ========== V4 运行时模型设置 ==========

/** 当前生效的三个模型名与思考开关；customized=false 表示沿用部署配置（.env）。 */
export interface V4ModelSettings {
  deepseek_model: string
  minimax_model: string
  qwen_model: string
  /** 是否开启思考模式；默认 true，作用于正确性（反向）与完整性（正向）分析 */
  deepseek_thinking: boolean
  minimax_thinking: boolean
  qwen_thinking: boolean
  customized: boolean
  /** 仅 customized=true 时有值（ISO 8601，带 +08:00 偏移） */
  updated_at: string | null
  /** 实际注册实例的公开只读元数据；旧后端没有此字段。 */
  models?: V4ModelOption[] | null
  /** 按生效角色解析出的分工预览；旧后端可能没有此字段。 */
  role_resolution?: V4RoleResolution | null
}

export interface V4ModelOption {
  id: string
  display_name: string
  adapter: string
  model: string
  default_model: string
  roles: string[]
  default_roles?: string[]
  thinking: boolean
  thinking_supported: boolean
  thinking_default: boolean
  max_concurrency?: number | null
  enabled: boolean
  configured: boolean
  status: 'available' | 'unconfigured' | 'disabled' | string
  overridden: Record<string, boolean>
}

export interface V4RoleResolution {
  judge_candidates: string[]
  judge_target: number
  labeler: string[]
  reviewer: string[]
  narrator: string[]
}

/** 动态设置只提交实际实例的 model / thinking / roles 增量，不提交任何秘密或注册表字段。 */
export interface V4DynamicModelUpdate {
  models: Record<string, { model?: string; thinking?: boolean; roles?: string[] | null }>
}

/** PUT /api/v4/settings 请求体（模型名 + 思考开关全量提交）。 */
export type V4ModelSettingsUpdate = Pick<
  V4ModelSettings,
  | 'deepseek_model'
  | 'minimax_model'
  | 'qwen_model'
  | 'deepseek_thinking'
  | 'minimax_thinking'
  | 'qwen_thinking'
>

export interface HlrSchemaConfig {
  version: number
  mode: 'docx_vertical'
  fields: Record<string, string[]>
  identify?: { id_pattern?: string }
}

export interface HlrSchemaItem {
  id: string
  name: string
  source: 'builtin' | 'custom'
  deletable: boolean
  usable_for_custom_style: boolean
  config: HlrSchemaConfig
  created_at?: string
  updated_at?: string
}

export interface HlrSchemaScanRow { label: string; value_preview: string }
export interface HlrSchemaScanTable {
  table_index: number
  row_count: number
  column_count: number
  looks_like_requirement: boolean
  rows: HlrSchemaScanRow[]
}

export interface HlrSchemaPreviewResult {
  total_count: number
  requirements: {
    requirement_id: string
    content_preview: string
    rationale_preview: string
    extra_fields: Record<string, string>
  }[]
  warnings: { kind: string; message: string }[]
  parse_warnings: Record<string, unknown>[]
  hook_applied: boolean
}

// `hlr_schema` 接受三种形式：完整配置对象 / 内置模板引用 / 已保存样式引用。
// 完整配置就是 HlrSchemaConfig 本身，不要再包一层 { config: ... }。
export type HlrSchemaPayload =
  | HlrSchemaConfig
  | { template_id: string }
  | { schema_id: string }

// ========== HLR 系统类型自动识别（上传前预览） ==========

export type HlrProfileDetectionStatus = 'resolved' | 'ambiguous' | 'unknown'
export type HlrProfileDetectionConfidence = 'high' | 'medium' | 'low'

export interface HlrProfileDetectionEvidence {
  kind: string
  text: string
}

export interface HlrProfileDetectionCandidate {
  profile: string
  display_name: string
  // score / evidence 仅作接口诊断字段，页面不向用户展示。
  score: number
  evidence: HlrProfileDetectionEvidence[]
}

export interface HlrProfileDetectionResult {
  status: HlrProfileDetectionStatus
  recommended: string | null
  confidence: HlrProfileDetectionConfidence
  candidates: HlrProfileDetectionCandidate[]
  message: string
}

/** 系统类型选择来源：自动预填可被手动选择覆盖，并随文件变化重置。 */
export type HlrProfileSource = 'none' | 'auto' | 'manual'

export type HlrDetectionState =
  | { phase: 'idle' }
  | { phase: 'detecting' }
  | { phase: 'resolved'; result: HlrProfileDetectionResult }
  | { phase: 'ambiguous'; result: HlrProfileDetectionResult }
  | { phase: 'unknown'; result: HlrProfileDetectionResult }
  | { phase: 'error'; message: string }

// ========== Auth Types ==========

/** 四值角色：业务用户 / 系统管理员 / 授权管理员 / 审计管理员（互斥）。 */
export type UserRole = 'user' | 'admin' | 'authorizer' | 'auditor'

/** 密级：公开 / 普通商密（仅记录与展示）。 */
export type SecurityLevel = 'public' | 'commercial_secret'

/** 当前登录用户（GET /api/v4/auth/me）。 */
export interface AuthUser {
  id: string
  username: string
  is_admin: boolean
  is_authorizer: boolean
  role: UserRole
  role_label: string
  is_auditor: boolean
  security_level: SecurityLevel
  security_level_label: string
}

/** 管理员用户管理列表项（GET /api/v4/admin/users）。 */
export interface AdminUser {
  id: string
  username: string
  display_name: string | null
  is_active: boolean
  is_superuser: boolean
  role: UserRole
  role_label: string
  is_authorizer: boolean
  is_auditor: boolean
  security_level: SecurityLevel
  security_level_label: string
  org_id: string | null
  org_name: string | null
  is_deleted: boolean
  deleted_at: string | null
  deleted_reason: string | null
  created_at: string
}

/**
 * POST /api/v4/admin/users 请求体（提交新建申请）。
 * 新前端统一传 `role`；`is_admin` 仅为兼容旧调用保留。
 */
export interface AdminUserCreatePayload {
  username: string
  password: string
  role?: UserRole
  is_admin?: boolean
  display_name?: string | null
  security_level?: SecurityLevel
  org_id?: string | null
}

/** PATCH /api/v4/admin/users/{id} 请求体；每次只提交一类变更。 */
export interface AdminUserUpdatePayload {
  password?: string
  is_active?: boolean
  role?: UserRole
  /** 兼容旧调用；新前端统一传 role。 */
  is_superuser?: boolean
  security_level?: SecurityLevel
  display_name?: string | null
  org_id?: string | null
}

/** 内置角色只读说明（GET /api/v4/admin/roles）。 */
export interface RoleInfo {
  value: UserRole
  label: string
  description: string
  permissions: string
}

// ========== 授权审批 Types ==========

export type ChangeStatus =
  | 'pending'
  | 'applied'
  | 'rejected'
  | 'cancelled'
  | 'failed'
  | 'revoked'

/** 一条变更工单。 */
export interface ChangeRequest {
  id: string
  op_type: string
  op_label: string
  target_type: string
  target_id: string | null
  target_label: string | null
  summary: string
  payload: Record<string, unknown>
  before: Record<string, unknown> | null
  status: ChangeStatus
  status_label: string
  requested_by_id: string
  requested_username: string
  requested_at: string
  reviewed_by_username: string | null
  reviewed_at: string | null
  review_comment: string | null
  applied_at: string | null
  apply_error: string | null
  result: Record<string, unknown>
  revertible: boolean
  can_cancel: boolean
  can_revoke: boolean
  revoke_of: string | null
  revoke_reason: string | null
  revoked_at: string | null
  revoked_by_username: string | null
}

export interface ChangeRequestList {
  items: ChangeRequest[]
  total: number
  page: number
  page_size: number
}

// ========== 组织机构 Types ==========

export interface OrgNode {
  id: string
  name: string
  code: string | null
  parent_id: string | null
  sort_order: number
  description: string | null
  member_count: number
  is_deleted: boolean
  deleted_at: string | null
  deleted_reason: string | null
  children: OrgNode[]
}

export interface OrgListResponse {
  items: OrgNode[]
  total: number
}

export interface OrgRead {
  id: string
  name: string
  code: string | null
  parent_id: string | null
  sort_order: number
  description: string | null
  member_count: number
  is_deleted: boolean
  deleted_at: string | null
  deleted_reason: string | null
}

export interface OrgCreatePayload {
  name: string
  code?: string | null
  parent_id?: string | null
  sort_order?: number
  description?: string | null
}

// ========== 审计中心 Types ==========

export interface AuditOption {
  value: string
  label: string
  module?: string | null
  module_label?: string | null
}

export interface AuditMeta {
  categories: AuditOption[]
  modules: AuditOption[]
  actions: AuditOption[]
  roles: AuditOption[]
  results: AuditOption[]
  time_presets: AuditOption[]
}

export interface AuditLogItem {
  id: string
  ts: string
  category: string
  category_label: string
  module: string
  module_label: string
  action: string
  action_label: string
  action_type: string
  action_type_label: string
  actor_username: string | null
  actor_role: string
  actor_role_label: string
  target_type: string | null
  target_id: string | null
  target_label: string | null
  summary: string
  result: string
  result_label: string
  error: string | null
  duration_ms: number | null
  ip: string | null
  client: string | null
  request_method: string | null
  request_path: string | null
}

export interface AuditLogDetail extends AuditLogItem {
  detail: Record<string, unknown>
  user_agent: string | null
}

export interface AuditLogListResponse {
  items: AuditLogItem[]
  total: number
  page: number
  page_size: number
}

/** GET /api/v4/audit/logs 的查询参数。 */
export interface AuditQuery {
  start?: string
  end?: string
  category?: string
  module?: string
  action?: string
  result?: string
  actor?: string
  role?: string
  ip?: string
  keyword?: string
  page?: number
  page_size?: number
}

export interface AuditTotals {
  total: number
  login_success: number
  login_failure: number
  operation_success: number
  operation_failure: number
  unique_actors: number
  active_users_30m: number
  running_jobs: number | null
}

export interface AuditHourPoint {
  hour: string
  total: number
  failure: number
}

export interface AuditCountItem {
  value: string
  label: string
  count: number
}

export interface AuditOverview {
  range_hours: number
  totals: AuditTotals
  by_hour: AuditHourPoint[]
  by_module: AuditCountItem[]
  by_role: AuditCountItem[]
  recent: AuditLogItem[]
}

export interface AuditResourceMetric {
  used_bytes: number | null
  limit_bytes: number | null
  percent: number | null
  source: string
}

export interface AuditChildInfo {
  pid: number
  rss_bytes: number
  cpu_percent: number | null
  status: string
  create_time: string | null
}

export interface AuditContainerInfo {
  pid: number
  hostname: string | null
  rss_bytes: number
  cpu_percent: number | null
  threads: number | null
  started_at: string | null
  uptime_seconds: number | null
  memory: AuditResourceMetric
  cpu_available_cores: number | null
  cpu_source: string
  updated_at: string | null
  pool_size: number | null
  children: AuditChildInfo[]
}

export interface AuditWorkerSummary {
  online: boolean
  count: number
  pool_size: number
  children_count: number
  running_jobs: number
  rss_bytes: number
  cpu_percent: number | null
  memory: AuditResourceMetric
  last_seen: string | null
}

export interface AuditQueueInfo {
  length: number | null
  running: number
  concurrency: number | null
}

export interface AuditDependencyInfo {
  ok: boolean
  latency_ms: number | null
  label: string
}

export interface AuditProcessInfo {
  job_id: string
  owner_username: string | null
  task_type: string
  task_type_label: string
  status: string
  status_label: string
  pid: number | null
  rss_bytes: number | null
  cpu_percent: number | null
  started_at: string | null
  runtime_seconds: number | null
  stage: string | null
  message: string | null
  worker: string | null
}

export interface AuditUserResource {
  username: string
  running_jobs: number
  rss_bytes: number
  cpu_percent: number | null
}

export interface AuditHealth {
  level: 'ok' | 'warning' | 'critical'
  label: string
  reasons: string[]
}

export interface AuditSystemResponse {
  generated_at: string
  mode: string
  health: AuditHealth
  api: AuditContainerInfo
  workers: AuditContainerInfo[]
  worker_summary: AuditWorkerSummary
  queue: AuditQueueInfo
  disk: AuditResourceMetric
  processes: AuditProcessInfo[]
  users: AuditUserResource[]
  dependencies: Record<string, AuditDependencyInfo>
}

export interface AuditHistoryPoint {
  ts: number
  api_rss_bytes: number | null
  api_cpu_percent: number | null
  api_memory_percent: number | null
  worker_rss_bytes: number | null
  worker_cpu_percent: number | null
  worker_memory_percent: number | null
  running_jobs: number | null
}

export interface AuditHistoryResponse {
  points: AuditHistoryPoint[]
  available: boolean
  warning: string | null
}
