import { apiFetch } from './index'

/**
 * F3-05/F3-06 管理员按需诊断。仅接受版本化白名单形状；校验后再生成展示模型，
 * 不透传扩展字段、原始消息、响应正文、URL 或服务器错误正文。
 */
export const ADMIN_ROLE_NAMES = ['judge', 'reviewer', 're_review', 'narrator'] as const
export type AdminRoleName = (typeof ADMIN_ROLE_NAMES)[number]

export type AdminCoverage = Record<string, number | Record<string, number>>

export interface AdminModelUsage {
  instance_id: string
  display_name: string
  configured_model: string | null
  returned_models: string[]
  status_code: string
  count: number
}

export interface AdminRoleDiagnostics {
  role: AdminRoleName
  executed: boolean | null
  models: AdminModelUsage[]
  coverage: AdminCoverage
}

export interface AdminOverviewEnvelope {
  schema_version: 1
  available: boolean
  reason_code: 'not_complete' | 'not_recorded' | null
  overview: { roles: AdminRoleDiagnostics[] } | null
}

export interface AdminAdoptedRow {
  instance_id: string
  display_name: string
}

export interface AdminOtherRow extends AdminAdoptedRow {
  status_code: string
  cause_code: string
}

export interface AdminRequirementRow {
  case_id: string
  requirement_id: string
  adopted: AdminAdoptedRow[]
  others: AdminOtherRow[]
}

export interface AdminRequirementQuery {
  page?: number
  pageSize?: number
  modelId?: string
  causeCode?: string
  query?: string
}

export interface AdminRequirementEnvelope {
  schema_version: 1
  available: boolean
  reason_code: 'not_complete' | 'not_recorded' | null
  items: AdminRequirementRow[]
  total: number
  page: number
  page_size: number
  filters: { model_id?: string; cause_code?: string; query?: string }
}

export type AdminDiagnosticsErrorCode =
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'invalid_query'
  | 'network'
  | 'server'
  | 'invalid_data'

export class AdminDiagnosticsError extends Error {
  code: AdminDiagnosticsErrorCode
  retryable: boolean

  constructor(code: AdminDiagnosticsErrorCode, retryable: boolean) {
    super(code)
    this.name = 'AdminDiagnosticsError'
    this.code = code
    this.retryable = retryable
  }
}

export function adminDiagnosticsErrorMessage(error: unknown): string {
  if (!(error instanceof AdminDiagnosticsError)) return '诊断暂时无法加载，请稍后重试。'
  switch (error.code) {
    case 'unauthorized': return '登录状态已失效，请重新登录。'
    case 'forbidden': return '当前账号无权查看管理员模型诊断。'
    case 'not_found': return '任务不存在或不可访问。'
    case 'invalid_query': return '分页或过滤参数不合法，请调整后重试。'
    case 'network': return '无法连接服务器，请检查网络后重试。'
    case 'server': return '诊断加载失败，请稍后重试。'
    case 'invalid_data': return '诊断数据格式无法识别，暂不展示。'
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function isPositiveCount(value: unknown): value is number {
  return isCount(value) && value > 0
}

function isText(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0
}

function validCoverageValue(value: unknown, depth: number): boolean {
  if (isCount(value)) return true
  if (!isRecord(value) || depth >= 2) return false
  return Object.entries(value).every(([key, child]) => Boolean(key) && validCoverageValue(child, depth + 1))
}

function normalizeCoverage(value: unknown): AdminCoverage | null {
  if (!isRecord(value)) return null
  const result: AdminCoverage = {}
  for (const [key, child] of Object.entries(value)) {
    if (!key || !validCoverageValue(child, 0)) return null
    if (typeof child === 'number') result[key] = child
    else if (isRecord(child)) {
      const nested: Record<string, number> = {}
      for (const [nestedKey, nestedValue] of Object.entries(child)) {
        if (!nestedKey || !isCount(nestedValue)) return null
        nested[nestedKey] = nestedValue
      }
      result[key] = nested
    } else return null
  }
  return result
}

function normalizeUsage(value: unknown): AdminModelUsage | null {
  if (!isRecord(value)) return null
  if (!isText(value.instance_id) || !isText(value.display_name)) return null
  if (value.configured_model !== null && !isText(value.configured_model)) return null
  if (!Array.isArray(value.returned_models) || !value.returned_models.every((model) => isText(model))) return null
  if (!isText(value.status_code) || !isCount(value.count)) return null
  return {
    instance_id: value.instance_id,
    display_name: value.display_name,
    configured_model: value.configured_model,
    returned_models: [...value.returned_models],
    status_code: value.status_code,
    count: value.count,
  }
}

export function validateAdminOverviewEnvelope(raw: unknown): AdminOverviewEnvelope {
  if (!isRecord(raw) || raw.schema_version !== 1 || typeof raw.available !== 'boolean') {
    throw new AdminDiagnosticsError('invalid_data', false)
  }
  if (!raw.available) {
    if (
      raw.overview !== null
      || (raw.reason_code !== 'not_complete' && raw.reason_code !== 'not_recorded')
    ) throw new AdminDiagnosticsError('invalid_data', false)
    return { schema_version: 1, available: false, reason_code: raw.reason_code, overview: null }
  }
  if (raw.reason_code !== null || !isRecord(raw.overview) || !Array.isArray(raw.overview.roles)) {
    throw new AdminDiagnosticsError('invalid_data', false)
  }
  const roles: AdminRoleDiagnostics[] = []
  for (let index = 0; index < raw.overview.roles.length; index += 1) {
    const role = raw.overview.roles[index]
    if (!isRecord(role) || role.role !== ADMIN_ROLE_NAMES[index]) {
      throw new AdminDiagnosticsError('invalid_data', false)
    }
    if (role.executed !== null && typeof role.executed !== 'boolean') {
      throw new AdminDiagnosticsError('invalid_data', false)
    }
    if (!Array.isArray(role.models)) throw new AdminDiagnosticsError('invalid_data', false)
    const models: AdminModelUsage[] = []
    for (const rawUsage of role.models) {
      const usage = normalizeUsage(rawUsage)
      if (!usage) throw new AdminDiagnosticsError('invalid_data', false)
      models.push(usage)
    }
    const coverage = normalizeCoverage(role.coverage)
    if (!coverage) throw new AdminDiagnosticsError('invalid_data', false)
    roles.push({
      role: ADMIN_ROLE_NAMES[index],
      executed: role.executed,
      models,
      coverage,
    })
  }
  if (roles.length !== ADMIN_ROLE_NAMES.length) throw new AdminDiagnosticsError('invalid_data', false)
  return { schema_version: 1, available: true, reason_code: null, overview: { roles } }
}

function normalizeAdopted(value: unknown): AdminAdoptedRow | null {
  if (!isRecord(value) || !isText(value.instance_id) || !isText(value.display_name)) return null
  return { instance_id: value.instance_id, display_name: value.display_name }
}

function normalizeOther(value: unknown): AdminOtherRow | null {
  const row = normalizeAdopted(value)
  if (!row || !isRecord(value) || !isText(value.status_code) || !isText(value.cause_code)) return null
  return { ...row, status_code: value.status_code, cause_code: value.cause_code }
}

export function validateAdminRequirementEnvelope(raw: unknown): AdminRequirementEnvelope {
  if (!isRecord(raw) || raw.schema_version !== 1 || typeof raw.available !== 'boolean') {
    throw new AdminDiagnosticsError('invalid_data', false)
  }
  if (!isCount(raw.total) || !isPositiveCount(raw.page) || !isPositiveCount(raw.page_size) || raw.page_size > 100) {
    throw new AdminDiagnosticsError('invalid_data', false)
  }
  if (!isRecord(raw.filters)) throw new AdminDiagnosticsError('invalid_data', false)
  const filters: AdminRequirementEnvelope['filters'] = {}
  for (const key of ['model_id', 'cause_code', 'query'] as const) {
    const value = raw.filters[key]
    if (value === undefined || value === null) continue
    if (typeof value !== 'string') throw new AdminDiagnosticsError('invalid_data', false)
    filters[key] = value
  }
  if (!Array.isArray(raw.items)) throw new AdminDiagnosticsError('invalid_data', false)
  if (!raw.available) {
    if (
      raw.reason_code !== 'not_complete' && raw.reason_code !== 'not_recorded'
    ) throw new AdminDiagnosticsError('invalid_data', false)
    if (raw.items.length !== 0 || raw.total !== 0) throw new AdminDiagnosticsError('invalid_data', false)
    return {
      schema_version: 1,
      available: false,
      reason_code: raw.reason_code,
      items: [],
      total: 0,
      page: raw.page,
      page_size: raw.page_size,
      filters,
    }
  }
  if (raw.reason_code !== null) throw new AdminDiagnosticsError('invalid_data', false)
  const items: AdminRequirementRow[] = []
  for (const rawItem of raw.items) {
    if (
      !isRecord(rawItem)
      || !isText(rawItem.case_id)
      || !isText(rawItem.requirement_id)
      || !Array.isArray(rawItem.adopted)
      || !Array.isArray(rawItem.others)
      || rawItem.adopted.length + rawItem.others.length > 128
    ) throw new AdminDiagnosticsError('invalid_data', false)
    const adopted: AdminAdoptedRow[] = []
    for (const rawAdopted of rawItem.adopted) {
      const row = normalizeAdopted(rawAdopted)
      if (!row) throw new AdminDiagnosticsError('invalid_data', false)
      adopted.push(row)
    }
    const others: AdminOtherRow[] = []
    for (const rawOther of rawItem.others) {
      const row = normalizeOther(rawOther)
      if (!row) throw new AdminDiagnosticsError('invalid_data', false)
      others.push(row)
    }
    items.push({ case_id: rawItem.case_id, requirement_id: rawItem.requirement_id, adopted, others })
  }
  return {
    schema_version: 1,
    available: true,
    reason_code: null,
    items,
    total: raw.total,
    page: raw.page,
    page_size: raw.page_size,
    filters,
  }
}

function statusError(status: number): AdminDiagnosticsError {
  if (status === 401) return new AdminDiagnosticsError('unauthorized', false)
  if (status === 403) return new AdminDiagnosticsError('forbidden', false)
  if (status === 404) return new AdminDiagnosticsError('not_found', false)
  if (status === 422 || status === 400) return new AdminDiagnosticsError('invalid_query', false)
  if (status >= 500 || status === 429) return new AdminDiagnosticsError('server', true)
  return new AdminDiagnosticsError('server', false)
}

async function requestAdminJson(path: string, signal?: AbortSignal): Promise<unknown> {
  let response: Response
  try {
    response = await apiFetch(path, { signal })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new AdminDiagnosticsError('network', true)
  }
  if (!response.ok) throw statusError(response.status)
  try {
    return await response.json() as unknown
  } catch (error) {
    if (signal?.aborted) throw error
    if (error instanceof SyntaxError) throw new AdminDiagnosticsError('invalid_data', false)
    throw new AdminDiagnosticsError('network', true)
  }
}

export async function getAdminTaskDiagnostics(
  jobId: string,
  signal?: AbortSignal,
): Promise<AdminOverviewEnvelope> {
  const raw = await requestAdminJson(
    `/api/v4/admin/tasks/${encodeURIComponent(jobId)}/model-diagnostics`,
    signal,
  )
  return validateAdminOverviewEnvelope(raw)
}

export async function queryAdminTaskRequirements(
  jobId: string,
  query: AdminRequirementQuery,
  signal?: AbortSignal,
): Promise<AdminRequirementEnvelope> {
  const params = new URLSearchParams({
    page: String(query.page ?? 1),
    page_size: String(query.pageSize ?? 50),
  })
  if (query.modelId) params.set('model_id', query.modelId)
  if (query.causeCode) params.set('cause_code', query.causeCode)
  if (query.query) params.set('query', query.query)
  const raw = await requestAdminJson(
    `/api/v4/admin/tasks/${encodeURIComponent(jobId)}/requirements?${params.toString()}`,
    signal,
  )
  return validateAdminRequirementEnvelope(raw)
}
