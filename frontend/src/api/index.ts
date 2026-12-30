import mammoth from 'mammoth'
import * as XLSX from 'xlsx'
import type {
  V4JobStatusResponse,
  V4JobResultResponse,
  V4JobListItem,
  V4JobLogsResponse,
  V4DownloadKind,
  V4ForwardJobResultResponse,
  V4ForwardDownloadKind,
  V4HistoryItem,
  V4HistoryDeleteResponse,
  V4ModelSettings,
  V4ModelSettingsUpdate,
  V4DynamicModelUpdate,
  HlrSchemaItem,
  HlrSchemaConfig,
  HlrSchemaScanTable,
  HlrSchemaPreviewResult,
  HlrSchemaPayload,
  HlrProfileDetectionResult,
  AuthUser,
  AdminUser,
  AdminUserCreatePayload,
  AdminUserUpdatePayload,
  RoleInfo,
  ChangeRequest,
  ChangeRequestList,
  OrgListResponse,
  OrgRead,
  OrgCreatePayload,
  AuditQuery,
  AuditLogListResponse,
  AuditLogDetail,
  AuditMeta,
  AuditOverview,
  AuditSystemResponse,
  AuditHistoryResponse,
} from '../types'

// ========== V4 API ==========

const API_V4_BASE = '/api/v4'

/** 带 HTTP 状态码的错误；轮询据此区分「任务不存在(404)」与网络抖动。 */
export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** 401 全局事件名：AuthContext 监听后清空当前用户，路由守卫随即回到登录页。 */
export const AUTH_UNAUTHORIZED_EVENT = 'icd:unauthorized'

/**
 * 统一 API 请求入口：默认同源携带登录 Cookie。
 * 非 `/auth/*` 请求返回 401 时派发全局事件；仍原样返回 Response，
 * 由各调用方照常抛 ApiError，不改变既有错误处理方式。
 */
export async function apiFetch(
  input: RequestInfo | URL,
  init: RequestInit = {},
): Promise<Response> {
  const res = await fetch(input, { credentials: 'same-origin', ...init })
  if (res.status === 401) {
    const url =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url
    if (!/\/auth\//.test(url)) {
      window.dispatchEvent(new Event(AUTH_UNAUTHORIZED_EVENT))
    }
  }
  return res
}

// ========== 认证 ==========

/** 登录：后端通过 HttpOnly Cookie 下发会话；失败抛出 ApiError。 */
export async function loginV4(username: string, password: string): Promise<void> {
  // 裸 fetch：登录失败的 401 不应触发全局未登录事件
  const res = await fetch(`${API_V4_BASE}/auth/login`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ username, password }),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
}

/** 登出：由 AuthContext 负责无论成败都清空本地登录态。 */
export async function logoutV4(): Promise<void> {
  const res = await apiFetch(`${API_V4_BASE}/auth/logout`, { method: 'POST' })
  if (!res.ok) throw new ApiError(res.status, await res.text())
}

/** 当前登录用户；未登录（401）返回 null，其它错误抛出。 */
export async function getMeV4(): Promise<AuthUser | null> {
  // 裸 fetch：未登录是正常状态，不应触发全局未登录事件
  const res = await fetch(`${API_V4_BASE}/auth/me`, { credentials: 'same-origin' })
  if (res.status === 401) return null
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

// ========== 管理员用户管理 ==========

/** 账号列表（仅管理员；默认不含已删除账号）。 */
export async function listAdminUsersV4(
  filter: { includeDeleted?: boolean; role?: string; orgId?: string } = {},
): Promise<AdminUser[]> {
  const params = new URLSearchParams()
  if (filter.includeDeleted) params.set('include_deleted', 'true')
  if (filter.role) params.set('role', filter.role)
  if (filter.orgId) params.set('org_id', filter.orgId)
  const suffix = params.toString() ? `?${params.toString()}` : ''
  const res = await apiFetch(`${API_V4_BASE}/admin/users${suffix}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 内置角色只读说明。 */
export async function listRoleInfosV4(): Promise<RoleInfo[]> {
  const res = await apiFetch(`${API_V4_BASE}/admin/roles`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return (await res.json()).roles
}

/** 提交新建账号申请（202 + 工单）；用户名重复时返回 409。 */
export async function createAdminUserV4(
  payload: AdminUserCreatePayload,
): Promise<ChangeRequest> {
  const res = await apiFetch(`${API_V4_BASE}/admin/users`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 提交单类账号变更申请（202 + 工单）。 */
export async function updateAdminUserV4(
  id: string,
  payload: AdminUserUpdatePayload,
): Promise<ChangeRequest> {
  const res = await apiFetch(`${API_V4_BASE}/admin/users/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 提交删除账号申请（软删除，信息保留）。 */
export async function deleteAdminUserV4(
  id: string,
  reason: string,
): Promise<ChangeRequest> {
  const res = await apiFetch(`${API_V4_BASE}/admin/users/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason }),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

// ========== 授权审批 ==========

export interface ChangeRequestQuery {
  status?: string
  page?: number
  page_size?: number
}

function changeQueryString(query: ChangeRequestQuery): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    params.set(key, String(value))
  }
  const suffix = params.toString()
  return suffix ? `?${suffix}` : ''
}

/** 我的申请（系统管理员）。 */
export async function listMyChangeRequests(
  query: ChangeRequestQuery = {},
): Promise<ChangeRequestList> {
  const res = await apiFetch(
    `${API_V4_BASE}/admin/change-requests${changeQueryString(query)}`,
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 撤回待审批申请。 */
export async function cancelChangeRequest(id: string): Promise<ChangeRequest> {
  const res = await apiFetch(
    `${API_V4_BASE}/admin/change-requests/${encodeURIComponent(id)}/cancel`,
    { method: 'POST' },
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 对已生效操作发起撤销申请（仍需授权管理员审批）。 */
export async function revokeChangeRequest(
  id: string,
  reason: string,
): Promise<ChangeRequest> {
  const res = await apiFetch(
    `${API_V4_BASE}/admin/change-requests/${encodeURIComponent(id)}/revoke`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    },
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 待审批 / 审批历史（授权管理员）。 */
export async function listApprovals(
  query: ChangeRequestQuery = {},
): Promise<ChangeRequestList> {
  const res = await apiFetch(
    `${API_V4_BASE}/approvals${changeQueryString(query)}`,
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 通过并执行。 */
export async function approveRequest(
  id: string,
  comment = '',
): Promise<ChangeRequest> {
  const res = await apiFetch(
    `${API_V4_BASE}/approvals/${encodeURIComponent(id)}/approve`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ comment }),
    },
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 驳回（意见必填）。 */
export async function rejectRequest(
  id: string,
  comment: string,
): Promise<ChangeRequest> {
  const res = await apiFetch(
    `${API_V4_BASE}/approvals/${encodeURIComponent(id)}/reject`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ comment }),
    },
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

// ========== 组织机构 ==========

/** 组织树（仅管理员；默认不含已删除组织）。 */
export async function listOrgTreeV4(
  includeDeleted = false,
): Promise<OrgListResponse> {
  const suffix = includeDeleted ? '?include_deleted=true' : ''
  const res = await apiFetch(`${API_V4_BASE}/admin/orgs${suffix}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function getOrgV4(
  id: string,
  includeDeleted = true,
): Promise<OrgRead> {
  const suffix = includeDeleted ? '?include_deleted=true' : ''
  const res = await apiFetch(
    `${API_V4_BASE}/admin/orgs/${encodeURIComponent(id)}${suffix}`,
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 提交新建组织申请。 */
export async function createOrgV4(
  payload: OrgCreatePayload,
): Promise<ChangeRequest> {
  const res = await apiFetch(`${API_V4_BASE}/admin/orgs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 提交修改组织申请；只传需要变更的字段。 */
export async function updateOrgV4(
  id: string,
  payload: Record<string, unknown>,
): Promise<ChangeRequest> {
  const res = await apiFetch(
    `${API_V4_BASE}/admin/orgs/${encodeURIComponent(id)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 提交删除组织申请（软删除，信息保留）。 */
export async function deleteOrgV4(
  id: string,
  reason: string,
): Promise<ChangeRequest> {
  const res = await apiFetch(
    `${API_V4_BASE}/admin/orgs/${encodeURIComponent(id)}`,
    {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    },
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

// ========== 授权管理员：审计管理员日志（只读） ==========

function authorizerQueryString(query: AuditQuery): string {
  return auditQueryString(query)
}

export async function getAuthorizerAuditLogs(
  query: AuditQuery,
): Promise<AuditLogListResponse> {
  const res = await apiFetch(
    `${API_V4_BASE}/authorizer/audit-logs${authorizerQueryString(query)}`,
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function getAuthorizerAuditLog(
  id: string,
): Promise<AuditLogDetail> {
  const res = await apiFetch(
    `${API_V4_BASE}/authorizer/audit-logs/${encodeURIComponent(id)}`,
  )
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function getAuthorizerAuditMeta(): Promise<AuditMeta> {
  const res = await apiFetch(`${API_V4_BASE}/authorizer/audit-logs/meta`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

// ========== 审计中心（仅审计管理员） ==========

function auditQueryString(query: AuditQuery): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    params.set(key, String(value))
  }
  const suffix = params.toString()
  return suffix ? `?${suffix}` : ''
}

/** 登录日志 / 操作日志列表（服务端分页）。 */
export async function getAuditLogs(query: AuditQuery): Promise<AuditLogListResponse> {
  const res = await apiFetch(`${API_V4_BASE}/audit/logs${auditQueryString(query)}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 单条日志详情（含中文明细字段）。 */
export async function getAuditLog(id: string): Promise<AuditLogDetail> {
  const res = await apiFetch(`${API_V4_BASE}/audit/logs/${encodeURIComponent(id)}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 筛选词表：模块 / 动作 / 角色 / 结果 / 时间段预设，均为中文标签。 */
export async function getAuditMeta(): Promise<AuditMeta> {
  const res = await apiFetch(`${API_V4_BASE}/audit/meta`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 概览：KPI、按小时趋势、模块与角色分布、最近事件。 */
export async function getAuditOverview(hours = 24): Promise<AuditOverview> {
  const res = await apiFetch(`${API_V4_BASE}/audit/overview?hours=${hours}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 系统运行状态：容器资源、任务进程、队列、依赖与告警。 */
export async function getAuditSystem(): Promise<AuditSystemResponse> {
  const res = await apiFetch(`${API_V4_BASE}/audit/system`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 系统资源历史曲线（Redis 保留最近 1 小时，每 5 秒一个采样点）。 */
export async function getAuditSystemHistory(minutes = 30): Promise<AuditHistoryResponse> {
  const res = await apiFetch(`${API_V4_BASE}/audit/system/history?minutes=${minutes}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function analyzeFilesV4(formData: FormData): Promise<{ job_id: string; status: string; message: string }> {
  const res = await apiFetch(`${API_V4_BASE}/coverage-analysis`, {
    method: 'POST',
    body: formData,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(text || 'Failed to create V4 job')
  }
  return res.json()
}

export async function analyzeCompletenessV4(formData: FormData): Promise<{ job_id: string; status: string; message: string }> {
  const res = await apiFetch(`${API_V4_BASE}/completeness-analysis`, {
    method: 'POST',
    body: formData,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(text || 'Failed to create completeness job')
  }
  return res.json()
}

export async function getJobStatusV4(jobId: string): Promise<V4JobStatusResponse> {
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

// ========== 中断任务：列表 / 继续 / 放弃 ==========

export async function listJobsV4(
  filter: { status?: string; taskType?: string } = {},
): Promise<V4JobListItem[]> {
  const query = new URLSearchParams()
  if (filter.status) query.set('status', filter.status)
  if (filter.taskType) query.set('task_type', filter.taskType)
  const suffix = query.toString() ? `?${query.toString()}` : ''
  const res = await apiFetch(`${API_V4_BASE}/jobs${suffix}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function resumeJobV4(jobId: string): Promise<{ job_id: string; status: string; message: string }> {
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}/resume`, { method: 'POST' })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function abandonJobV4(jobId: string): Promise<{ job_id: string; status: string; message: string }> {
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}/abandon`, { method: 'POST' })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** MOCK 开关的 localStorage 键（顶栏开关与提交参数共用同一来源）。 */
export const MOCK_STORAGE_KEY = 'icd.useMock'

export async function cancelJobV4(jobId: string): Promise<{ job_id: string; status: string; message: string }> {
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}/cancel`, { method: 'POST' })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/**
 * 强制终止：不等管线检查点，后端立即置终态并中断该任务的执行线程。
 * 只影响这一个任务，不重启进程、不影响其他任务；不删文件、不支持续跑。
 */
export async function forceCancelJobV4(jobId: string): Promise<{ job_id: string; status: string; message: string }> {
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}/force-cancel`, { method: 'POST' })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function getJobLogsV4(
  jobId: string,
  offset: number,
  limit = 500,
): Promise<V4JobLogsResponse> {
  const query = new URLSearchParams({ offset: String(offset), limit: String(limit) })
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}/logs?${query.toString()}`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function getJobResultV4(jobId: string): Promise<V4JobResultResponse> {
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}/result`)
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export async function getForwardJobResultV4(jobId: string): Promise<V4ForwardJobResultResponse> {
  const res = await apiFetch(`${API_V4_BASE}/jobs/${jobId}/result`)
  if (!res.ok) throw new Error(await res.text())
  return res.json()
}

export function getDownloadUrlV4(jobId: string, kind: V4DownloadKind): string {
  return `${API_V4_BASE}/jobs/${encodeURIComponent(jobId)}/outputs/${kind}`
}

/** 清单描述中的产物键由后端给出；这里只做 URL 编码，不拼文件名或猜测类别。 */
export function getManifestDownloadUrlV4(jobId: string, key: string): string {
  return `${API_V4_BASE}/jobs/${encodeURIComponent(jobId)}/outputs/manifest/${encodeURIComponent(key)}`
}

export async function getManifestPreviewHtmlV4(
  jobId: string,
  key: string,
  signal?: AbortSignal,
): Promise<string> {
  const res = await apiFetch(getManifestDownloadUrlV4(jobId, key), { signal })
  if (!res.ok) throw new Error('Failed to fetch preview')
  return xlsxToHtml(await res.arrayBuffer())
}

export function getForwardDownloadUrlV4(jobId: string, kind: V4ForwardDownloadKind): string {
  return `${API_V4_BASE}/jobs/${jobId}/outputs/${kind}`
}

/**
 * 运行日志（job.log）下载地址。与产出物不同，它走磁盘口径：任务失败 / 中断、
 * 甚至进程重启之后，日志仍能下载，用于排查出错原因与执行过程。
 */
export function getJobLogDownloadUrlV4(jobId: string): string {
  return `${API_V4_BASE}/jobs/${jobId}/logs/download`
}

/**
 * 任务附件下载地址（**仅管理员**；普通用户请求返回 403）。
 * 用上传清单下标定位文件，不把文件名拼进 URL。
 */
export function getAttachmentDownloadUrlV4(jobId: string, index: number): string {
  return `${API_V4_BASE}/jobs/${jobId}/attachments/${index}`
}

/**
 * 上传的输入文件（HLR / EoICD / 追溯表）下载地址（**仅管理员**；普通用户请求返回 403）。
 * 用 manifest 参数快照中的完整顺序下标定位文件，不把文件名拼进 URL。
 */
export function getInputDownloadUrlV4(jobId: string, index: number): string {
  return `${API_V4_BASE}/jobs/${jobId}/inputs/${index}`
}

/**
 * 反向匹配中间产物（reverse_matches.json，Step 3 匹配明细）的查看地址。
 * **浏览器内直接查看**：后端按 application/json 返回且不发 attachment，
 * 新标签页打开即渲染，不落盘；需要留档时在页内另存。
 */
export function getReverseMatchesViewUrlV4(jobId: string): string {
  return `${API_V4_BASE}/jobs/${jobId}/intermediates/reverse-matches`
}

// ========== 历史结果：列表 / 删除 ==========

/** 服务器上保留的全部历史结果（磁盘口径，按创建时间倒序）。 */
export async function listHistoryV4(): Promise<V4HistoryItem[]> {
  const res = await apiFetch(`${API_V4_BASE}/history`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/**
 * 硬删除历史结果：整目录删除，**含该任务上传的输入文件**，不可恢复。
 * 后端要求显式 confirm，因此这里固定带 `confirm: true`（前端已做过二次确认）。
 */
export async function deleteHistoryV4(jobIds: string[]): Promise<V4HistoryDeleteResponse> {
  const res = await apiFetch(`${API_V4_BASE}/history/delete`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_ids: jobIds, confirm: true }),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

// ========== 运行时模型设置 ==========

/** 读取服务器当前公开的模型设置；动态界面只使用返回的 models，不假设固定三实例。 */
export async function getModelSettingsV4(): Promise<V4ModelSettings> {
  const res = await apiFetch(`${API_V4_BASE}/settings`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 旧契约保留给旧客户端；新界面仅提交实际修改的公开模型名/受支持思考开关。 */
export async function updateModelSettingsV4(
  payload: V4ModelSettingsUpdate | V4DynamicModelUpdate,
): Promise<V4ModelSettings> {
  const res = await apiFetch(`${API_V4_BASE}/settings`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function checkV4Health(): Promise<boolean> {
  try {
    const res = await fetch(`${API_V4_BASE}/health`)
    return res.ok
  } catch {
    return false
  }
}

function xlsxToHtml(buf: ArrayBuffer): string {
  const data = new Uint8Array(buf)
  const workbook = XLSX.read(data, { type: 'array' })
  const sheet = workbook.Sheets[workbook.SheetNames[0]]
  const rows = XLSX.utils.sheet_to_json(sheet, { header: 1 }) as unknown[][]
  const truncated = rows.slice(0, 200)
  const newSheet = XLSX.utils.aoa_to_sheet(truncated)
  return XLSX.utils.sheet_to_html(newSheet)
}

export async function getPreviewHtmlV4(jobId: string, kind: V4DownloadKind): Promise<string> {
  const url = getDownloadUrlV4(jobId, kind)
  const res = await apiFetch(url)
  if (!res.ok) throw new Error('Failed to fetch preview')

  const buf = await res.arrayBuffer()

  if (
    kind === 'eoicd-xlsx'
    || kind === 'consensus-xlsx'
    || kind === 'analysis-xlsx'
    || kind.startsWith('consistency/')
  ) {
    return xlsxToHtml(buf)
  }

  // docx files
  const result = await mammoth.convertToHtml({ arrayBuffer: buf })
  return result.value
}

export async function getForwardPreviewHtmlV4(jobId: string, kind: V4ForwardDownloadKind): Promise<string> {
  const url = getForwardDownloadUrlV4(jobId, kind)
  const res = await apiFetch(url)
  if (!res.ok) throw new Error('Failed to fetch preview')

  const buf = await res.arrayBuffer()

  if (kind === 'forward-xlsx') {
    return xlsxToHtml(buf)
  }

  const result = await mammoth.convertToHtml({ arrayBuffer: buf })
  return result.value
}

export async function listHlrSchemas(): Promise<HlrSchemaItem[]> {
  const res = await apiFetch(`${API_V4_BASE}/hlr-schemas`)
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return (await res.json()).schemas
}

export async function createHlrSchema(payload: {
  name: string; config: HlrSchemaConfig
}): Promise<HlrSchemaItem> {
  const res = await apiFetch(`${API_V4_BASE}/hlr-schemas`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function updateHlrSchema(
  id: string,
  payload: { name: string; config: HlrSchemaConfig },
): Promise<HlrSchemaItem> {
  const res = await apiFetch(`${API_V4_BASE}/hlr-schemas/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

export async function deleteHlrSchema(id: string): Promise<void> {
  const res = await apiFetch(`${API_V4_BASE}/hlr-schemas/${id}`, { method: 'DELETE' })
  if (!res.ok) throw new ApiError(res.status, await res.text())
}

export async function scanHlrSchema(file: File): Promise<HlrSchemaScanTable[]> {
  const fd = new FormData()
  fd.append('file', file)
  const res = await apiFetch(`${API_V4_BASE}/hlr-schemas/scan`, { method: 'POST', body: fd })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return (await res.json()).tables
}

export async function previewHlrSchema(
  file: File, schema: HlrSchemaPayload, controllerProfile: string,
): Promise<HlrSchemaPreviewResult> {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('schema', JSON.stringify(schema))
  fd.append('controller_profile', controllerProfile)
  const res = await apiFetch(`${API_V4_BASE}/hlr-schemas/preview`, { method: 'POST', body: fd })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}

/** 上传前识别 HLR 可能归属的内置系统类型：不创建任务，仅返回识别建议。 */
export async function detectHlrProfile(file: File): Promise<HlrProfileDetectionResult> {
  const fd = new FormData()
  fd.append('file', file)
  const res = await apiFetch(`${API_V4_BASE}/hlr/detect-profile`, {
    method: 'POST',
    body: fd,
  })
  if (!res.ok) throw new ApiError(res.status, await res.text())
  return res.json()
}
