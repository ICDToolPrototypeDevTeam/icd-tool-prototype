import type { SecurityLevel, V4FileSecurityLevel } from './types'

/** 上传文件密级选项（公开 / 普通商密）。 */
export const SECURITY_LEVEL_OPTIONS: { value: SecurityLevel; label: string }[] = [
  { value: 'public', label: '公开' },
  { value: 'commercial_secret', label: '普通商密' },
]

/** 密级值 → 展示文案；空值显示「未设置」。 */
export function securityLevelLabel(
  level: SecurityLevel | '' | null | undefined,
): string {
  return SECURITY_LEVEL_OPTIONS.find((option) => option.value === level)?.label ?? '未设置'
}

/** 结果页逐文件展示：`文件名（密级）`，多个用 ` · ` 连接；无记录返回空串。 */
export function fileSecurityLevelsText(
  entries: V4FileSecurityLevel[] | null | undefined,
): string {
  if (!entries || entries.length === 0) return ''
  return entries
    .map((entry) => `${entry.name || '未命名文件'}（${securityLevelLabel(entry.security_level)}）`)
    .join(' · ')
}
