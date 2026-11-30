import type { SecurityLevel } from '../types'
import { SECURITY_LEVEL_OPTIONS } from '../securityLevels'

interface Props {
  /** 该文件的密级；空串 / 未设置 = 尚未选择 */
  value: SecurityLevel | '' | undefined
  onChange: (level: SecurityLevel | '') => void
}

/**
 * 单个上传文件行内的密级下拉（必选，默认空值）。
 *
 * 阻止 click 冒泡：文件行本身可能绑定了预览 / 选中行为，操作下拉不应触发。
 */
export default function FileSecurityLevelSelect({ value, onChange }: Props) {
  return (
    <select
      className={`file-item__security-level ${value ? '' : 'file-item__security-level--unset'}`}
      value={value || ''}
      title="选择该上传文件的密级（必选）"
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => onChange(e.target.value as SecurityLevel | '')}
    >
      <option value="">密级*</option>
      {SECURITY_LEVEL_OPTIONS.map((opt) => (
        <option key={opt.value} value={opt.value}>{opt.label}</option>
      ))}
    </select>
  )
}
