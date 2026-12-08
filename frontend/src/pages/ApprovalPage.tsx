import { useCallback, useEffect, useMemo, useState } from 'react'
import { CheckCircle2, Clock3, ShieldCheck, X, XCircle } from 'lucide-react'
import { ApiError, approveRequest, listApprovals, rejectRequest } from '../api'
import type { ChangeRequest, ChangeStatus } from '../types'

const PAGE_SIZE = 20

const TABS: { value: string; label: string }[] = [
  { value: 'pending', label: '待审批' },
  { value: 'applied', label: '已生效' },
  { value: 'rejected', label: '已驳回' },
  { value: 'revoked', label: '已撤销' },
  { value: 'failed', label: '执行失败' },
  { value: '', label: '全部' },
]

const STATUS_CLASS: Record<ChangeStatus, string> = {
  pending: 'approval-badge--pending',
  applied: 'approval-badge--applied',
  rejected: 'approval-badge--rejected',
  cancelled: 'approval-badge--muted',
  failed: 'approval-badge--failed',
  revoked: 'approval-badge--muted',
}

const FIELD_LABELS: Record<string, string> = {
  username: '账号',
  display_name: '姓名',
  role: '角色',
  security_level: '密级',
  org_id: '所属组织',
  org_name: '组织名称',
  password: '密码',
  password_hash: '密码',
  is_active: '账号状态',
  reason: '原因',
  name: '名称',
  code: '编码',
  parent_id: '上级组织',
  parent_name: '上级组织',
  sort_order: '排序',
  description: '说明',
  original_id: '原申请单号',
}

const ROLE_LABELS: Record<string, string> = {
  user: '业务用户',
  admin: '系统管理员',
  authorizer: '授权管理员',
  auditor: '审计管理员',
}

function fieldLabel(key: string): string {
  return FIELD_LABELS[key] || key
}

function displayValue(key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (key === 'is_active') return value ? '启用' : '锁定'
  if (key === 'role') return ROLE_LABELS[String(value)] || String(value)
  if (key === 'security_level') {
    if (value === 'public') return '公开'
    if (value === 'commercial_secret') return '普通商密'
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function formatTime(value: string | null): string {
  if (!value) return '—'
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)
  const date = new Date(hasZone ? value : `${value}Z`)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    try {
      const body = JSON.parse(error.message) as { detail?: unknown }
      if (typeof body.detail === 'string') return body.detail
    } catch {
      // 非 JSON 错误体：按原文展示
    }
    return error.message || '请求失败'
  }
  return error instanceof Error ? error.message : '请求失败'
}

/** 详情里展示的字段差异：before 与 payload 的并集。 */
function diffRows(record: ChangeRequest): { key: string; before: string; after: string }[] {
  const before = record.before || {}
  const after = record.payload || {}
  const keys = Array.from(new Set([...Object.keys(before), ...Object.keys(after)]))
  return keys.map((key) => ({
    key,
    before: displayValue(key, before[key]),
    after: displayValue(key, after[key]),
  }))
}

export default function ApprovalPage() {
  const [status, setStatus] = useState('pending')
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<ChangeRequest[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [selected, setSelected] = useState<ChangeRequest | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const result = await listApprovals({
        status: status || undefined,
        page,
        page_size: PAGE_SIZE,
      })
      setItems(result.items)
      setTotal(result.total)
      setSelected((current) => {
        if (!current) return null
        return result.items.find((item) => item.id === current.id) || current
      })
    } catch (err) {
      setError(describeError(err))
    } finally {
      setLoading(false)
    }
  }, [status, page])

  useEffect(() => {
    void load()
  }, [load])

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))

  const counts = useMemo(() => {
    if (status !== 'pending') return items.length
    return total
  }, [items.length, status, total])

  async function handleApprove(record: ChangeRequest) {
    if (submitting) return
    const comment = window.prompt(
      `确认通过该申请？可填写审批意见（留空直接确定）\n\n${record.summary}`,
      '',
    )
    if (comment === null) return
    setSubmitting(true)
    setError('')
    setNotice('')
    try {
      const updated = await approveRequest(record.id, comment)
      if (updated.status === 'failed') {
        setError(`审批通过但执行失败：${updated.apply_error || '未知原因'}`)
      } else {
        setNotice(`已通过并生效：${updated.summary}`)
      }
      setSelected(updated)
      await load()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setSubmitting(false)
    }
  }

  async function handleReject(record: ChangeRequest) {
    if (submitting) return
    const comment = window.prompt(
      `请填写驳回意见（必填）\n\n${record.summary}`,
      '',
    )
    if (comment === null) return
    if (!comment.trim()) {
      setError('驳回意见不能为空')
      return
    }
    setSubmitting(true)
    setError('')
    setNotice('')
    try {
      const updated = await rejectRequest(record.id, comment.trim())
      setNotice(`已驳回：${updated.summary}`)
      setSelected(updated)
      await load()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="landing">
      <div className="landing-hero">
        <h1 className="landing-hero__title">授权审批</h1>
        <p className="landing-hero__subtitle">
          系统管理员的账号与组织机构写操作需经您审批后生效；审批历史可查看，已生效且可撤销的操作由管理员发起撤销申请
        </p>
      </div>

      <section className="settings-card">
        <header className="settings-card__header">
          <div className="settings-card__icon">
            <ShieldCheck size={22} />
          </div>
          <div className="settings-card__heading">
            <div className="settings-card__title-row">
              <h2 className="settings-card__title">变更申请</h2>
              <span className="settings-card__badge">
                {status === 'pending' ? `${counts} 条待审批` : `共 ${total} 条`}
              </span>
            </div>
            <p className="settings-card__subtitle">
              通过后立即执行；执行失败会在详情中显示原因，申请人和审批人都可查看
            </p>
          </div>
        </header>

        <div className="settings-card__body">
          <div className="approval-tabs" role="tablist">
            {TABS.map((tab) => (
              <button
                key={tab.value || 'all'}
                type="button"
                role="tab"
                aria-selected={status === tab.value}
                className={`approval-tab${status === tab.value ? ' is-active' : ''}`}
                onClick={() => {
                  setStatus(tab.value)
                  setPage(1)
                }}
              >
                {tab.label}
              </button>
            ))}
          </div>

          {notice && (
            <div className="settings-card__notice settings-card__notice--success">
              {notice}
            </div>
          )}
          {error && (
            <div className="settings-card__notice settings-card__notice--error">
              {error}
            </div>
          )}

          {loading && <div className="settings-state">正在加载申请…</div>}

          {!loading && !error && items.length === 0 && (
            <div className="settings-state">
              {status === 'pending' ? '当前没有待审批的申请' : '没有符合条件的申请'}
            </div>
          )}

          {!loading && items.length > 0 && (
            <div className="admin-users__table-wrap">
              <table className="admin-users__table approval-table">
                <thead>
                  <tr>
                    <th>提交时间</th>
                    <th>操作</th>
                    <th>摘要</th>
                    <th>申请人</th>
                    <th>状态</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr key={item.id}>
                      <td className="admin-users__time">{formatTime(item.requested_at)}</td>
                      <td>{item.op_label}</td>
                      <td className="approval-table__summary" title={item.summary}>
                        {item.summary}
                      </td>
                      <td>{item.requested_username}</td>
                      <td>
                        <span className={`approval-badge ${STATUS_CLASS[item.status]}`}>
                          {item.status_label}
                        </span>
                      </td>
                      <td>
                        <div className="admin-users__actions">
                          <button
                            type="button"
                            className="btn btn--secondary"
                            onClick={() => setSelected(item)}
                          >
                            查看
                          </button>
                          {item.status === 'pending' && (
                            <>
                              <button
                                type="button"
                                className="btn btn--primary"
                                disabled={submitting}
                                onClick={() => void handleApprove(item)}
                              >
                                通过
                              </button>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={submitting}
                                onClick={() => void handleReject(item)}
                              >
                                驳回
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {totalPages > 1 && (
            <div className="approval-pager">
              <button
                type="button"
                className="btn btn--secondary"
                disabled={page <= 1 || loading}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
              >
                上一页
              </button>
              <span>
                第 {page} / {totalPages} 页
              </span>
              <button
                type="button"
                className="btn btn--secondary"
                disabled={page >= totalPages || loading}
                onClick={() => setPage((value) => value + 1)}
              >
                下一页
              </button>
            </div>
          )}
        </div>
      </section>

      {selected && (
        <div className="approval-modal" role="dialog" aria-modal="true">
          <div className="approval-modal__backdrop" onClick={() => setSelected(null)} />
          <div className="approval-modal__panel">
            <header className="approval-modal__head">
              <div>
                <h2 className="approval-modal__title">{selected.op_label}</h2>
                <span className={`approval-badge ${STATUS_CLASS[selected.status]}`}>
                  {selected.status_label}
                </span>
              </div>
              <button
                type="button"
                className="audit-sheet__close"
                aria-label="关闭"
                onClick={() => setSelected(null)}
              >
                <X size={18} />
              </button>
            </header>

            <div className="approval-modal__body">
              <p className="approval-modal__summary">{selected.summary}</p>

              <dl className="approval-modal__meta">
                <div>
                  <dt>申请人</dt>
                  <dd>{selected.requested_username}</dd>
                </div>
                <div>
                  <dt>提交时间</dt>
                  <dd>{formatTime(selected.requested_at)}</dd>
                </div>
                <div>
                  <dt>审批人</dt>
                  <dd>{selected.reviewed_by_username || '—'}</dd>
                </div>
                <div>
                  <dt>审批时间</dt>
                  <dd>{formatTime(selected.reviewed_at)}</dd>
                </div>
                <div>
                  <dt>审批意见</dt>
                  <dd>{selected.review_comment || '—'}</dd>
                </div>
                <div>
                  <dt>生效时间</dt>
                  <dd>{formatTime(selected.applied_at)}</dd>
                </div>
              </dl>

              <h3 className="approval-modal__section">变更内容</h3>
              {diffRows(selected).length === 0 ? (
                <p className="settings-state">本次操作没有字段级差异。</p>
              ) : (
                <table className="approval-diff__table">
                  <thead>
                    <tr>
                      <th>项目</th>
                      <th>变更前</th>
                      <th>申请变更</th>
                    </tr>
                  </thead>
                  <tbody>
                    {diffRows(selected).map((row) => (
                      <tr key={row.key}>
                        <td>{fieldLabel(row.key)}</td>
                        <td>{row.before}</td>
                        <td>{row.after}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}

              {selected.apply_error && (
                <>
                  <h3 className="approval-modal__section">执行失败原因</h3>
                  <div className="approval-modal__error">{selected.apply_error}</div>
                </>
              )}

              {selected.status === 'pending' && (
                <div className="approval-modal__actions">
                  <button
                    type="button"
                    className="btn btn--primary"
                    disabled={submitting}
                    onClick={() => void handleApprove(selected)}
                  >
                    <CheckCircle2 size={16} /> 通过并生效
                  </button>
                  <button
                    type="button"
                    className="btn btn--secondary"
                    disabled={submitting}
                    onClick={() => void handleReject(selected)}
                  >
                    <XCircle size={16} /> 驳回
                  </button>
                  <span className="approval-modal__hint">
                    <Clock3 size={14} /> 申请人不能审批自己的申请
                  </span>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
