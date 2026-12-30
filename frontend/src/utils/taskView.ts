import type {
  PublicReportV1,
  PublicTaskOverviewV1,
  V4JobResultResponse,
} from '../types'

/**
 * 普通正确性结果只认两类权威口径：
 * - v1：后端发布清单投影的采用总览和报告描述；空报告列表也是有效事实。
 * - legacy：旧任务没有新字段，仅有旧六项布尔值可决定是否提供历史下载。
 * 新字段存在但形状有误时绝不悄悄退回旧口径，也不根据文件名猜测产物。
 */
export const LEGACY_REVERSE_OUTPUT_KEYS = [
  'eoicd_xlsx',
  'consistency_deepseek_xlsx',
  'consistency_minimax_xlsx',
  'consistency_qwen_xlsx',
  'consensus_xlsx',
  'analysis_xlsx',
] as const

export type LegacyReverseOutputKey = (typeof LEGACY_REVERSE_OUTPUT_KEYS)[number]

export type CorrectnessTaskView =
  | { kind: 'v1'; overview: PublicTaskOverviewV1; reports: PublicReportV1[] }
  | { kind: 'legacy' }
  | { kind: 'unavailable' }
  | { kind: 'invalid' }

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isCount(value: unknown, maximum: number): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 && value <= maximum
}

function isText(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0
}

function validOverview(value: unknown): value is PublicTaskOverviewV1 {
  if (!isRecord(value)) return false
  const total = value.total_requirements
  if (!isCount(total, Number.MAX_SAFE_INTEGER)) return false
  if (!isCount(value.zero_adopted_requirements, total)) return false
  if (!Array.isArray(value.adopted_models)) return false
  const ids = new Set<string>()
  for (const entry of value.adopted_models as unknown[]) {
    if (!isRecord(entry)) return false
    if (!isText(entry.instance_id) || ids.has(entry.instance_id)) return false
    if (!isText(entry.display_name)) return false
    if (!isCount(entry.adopted_requirement_count, total) || entry.adopted_requirement_count < 1) return false
    ids.add(entry.instance_id)
  }
  return true
}

function validReports(value: unknown): value is PublicReportV1[] {
  if (!Array.isArray(value)) return false
  const keys = new Set<string>()
  for (const raw of value as unknown[]) {
    if (!isRecord(raw)) return false
    if (!isText(raw.key) || keys.has(raw.key)) return false
    if (!isText(raw.kind) || !isText(raw.label) || !isText(raw.filename)) return false
    if (typeof raw.exists !== 'boolean') return false
    if (raw.display_name !== undefined && raw.display_name !== null && typeof raw.display_name !== 'string') return false
    if (
      raw.model_instance_id !== undefined
      && raw.model_instance_id !== null
      && typeof raw.model_instance_id !== 'string'
    ) return false
    keys.add(raw.key)
  }
  return true
}

export function classifyCorrectnessResult(result: unknown): CorrectnessTaskView {
  if (!isRecord(result)) return { kind: 'invalid' }

  const hasOverview = result.overview !== undefined && result.overview !== null
  const hasReports = result.reports !== undefined && result.reports !== null
  if (hasOverview || hasReports) {
    if (!hasOverview || !hasReports) return { kind: 'invalid' }
    if (!validOverview(result.overview) || !validReports(result.reports)) return { kind: 'invalid' }
    // 返回后端对象本身：标签、文件名、顺序与新增字段都不改写。
    return { kind: 'v1', overview: result.overview, reports: result.reports }
  }

  if (!isRecord(result.outputs)) return { kind: 'invalid' }
  const outputs = result.outputs
  let anyAvailable = false
  for (const key of LEGACY_REVERSE_OUTPUT_KEYS) {
    if (!Object.prototype.hasOwnProperty.call(outputs, key)) return { kind: 'invalid' }
    const value: unknown = outputs[key]
    if (typeof value !== 'boolean') return { kind: 'invalid' }
    if (value) anyAvailable = true
  }
  return anyAvailable ? { kind: 'legacy' } : { kind: 'unavailable' }
}

/** 给普通结果列表项构造分类输入，不修改原对象。 */
export function correctnessViewOf(item: V4JobResultResponse): CorrectnessTaskView {
  return classifyCorrectnessResult({
    overview: item.overview,
    reports: item.reports,
    outputs: item.outputs,
  })
}

/** 仅这几类清单由前端 Excel 预览器解析；其余报告绝不按扩展名猜测解析方式。 */
export function isPreviewableReport(report: PublicReportV1): boolean {
  return report.exists && (report.kind === 'eoicd_xlsx' || report.kind === 'consensus_xlsx')
}
