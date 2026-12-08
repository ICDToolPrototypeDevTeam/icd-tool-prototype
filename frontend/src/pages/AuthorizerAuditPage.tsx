import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { FileSearch, Search } from 'lucide-react'
import {
  ApiError,
  getAuthorizerAuditLog,
  getAuthorizerAuditLogs,
  getAuthorizerAuditMeta,
} from '../api'
import type { AuditLogItem, AuditMeta } from '../types'
import { AuditDetailDrawer } from '../components/audit/AuditDetailDrawer'
import '../components/audit/audit.css'

const PAGE_SIZE = 20

type Category = 'login' | 'operation' | ''

interface Filters {
  preset: '1d' | '7d' | '30d'
  category: Category
  module: string
  action: string
  result: string
  keyword: string
}

const EMPTY_FILTERS: Filters = {
  preset: '7d',
  category: '',
  module: '',
  action: '',
  result: '',
  keyword: '',
}

function resolveRange(preset: Filters['preset']): { start: string; end: string } {
  const days = preset === '1d' ? 1 : preset === '30d' ? 30 : 7
  return {
    start: new Date(Date.now() - days * 24 * 60 * 60 * 1000).toISOString(),
    end: new Date().toISOString(),
  }
}

function formatTime(value: string): string {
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

export default function AuthorizerAuditPage() {
  const [meta, setMeta] = useState<AuditMeta | null>(null)
  const [draft, setDraft] = useState<Filters>({ ...EMPTY_FILTERS })
  const [applied, setApplied] = useState<Filters>({ ...EMPTY_FILTERS })
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<AuditLogItem[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)

  useEffect(() => {
    getAuthorizerAuditMeta()
      .then(setMeta)
      .catch(() => setMeta(null))
  }, [])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    const range = resolveRange(applied.preset)
    try {
      const result = await getAuthorizerAuditLogs({
        start: range.start,
        end: range.end,
        category: applied.category || undefined,
        module: applied.module || undefined,
        action: applied.action || undefined,
        result: applied.result || undefined,
        keyword: applied.keyword.trim() || undefined,
        page,
        page_size: PAGE_SIZE,
      })
      setItems(result.items)
      setTotal(result.total)
    } catch (err) {
      setError(describeError(err))
    } finally {
      setLoading(false)
    }
  }, [applied, page])

  useEffect(() => {
    void load()
  }, [load])

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPage(1)
    setApplied({ ...draft })
  }

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const moduleOptions = meta?.modules || []
  const actionOptions = meta?.actions || []

  return (
    <div className="landing">
      <div className="landing-hero">
        <h1 className="landing-hero__title">审计管理员日志</h1>
        <p className="landing-hero__subtitle">
          只读查看审计管理员的登录与操作日志；其他角色的日志不在授权管理员查看范围内
        </p>
      </div>

      <section className="settings-card">
        <header className="settings-card__header">
          <div className="settings-card__icon">
            <FileSearch size={22} />
          </div>
          <div className="settings-card__heading">
            <div className="settings-card__title-row">
              <h2 className="settings-card__title">日志查询</h2>
              {!loading && !error && (
                <span className="settings-card__badge">共 {total} 条</span>
              )}
            </div>
            <p className="settings-card__subtitle">
              服务端已固定按「审计管理员」角色过滤，不接受客户端改写
            </p>
          </div>
        </header>

        <div className="settings-card__body">
          <form className="authorizer-filters" onSubmit={handleSubmit}>
            <label className="authorizer-filters__field">
              <span>时间范围</span>
              <select
                value={draft.preset}
                onChange={(e) =>
                  setDraft((prev) => ({
                    ...prev,
                    preset: e.target.value as Filters['preset'],
                  }))
                }
              >
                <option value="1d">最近 24 小时</option>
                <option value="7d">最近 7 天</option>
                <option value="30d">最近 30 天</option>
              </select>
            </label>
            <label className="authorizer-filters__field">
              <span>类别</span>
              <select
                value={draft.category}
                onChange={(e) =>
                  setDraft((prev) => ({
                    ...prev,
                    category: e.target.value as Category,
                    module: '',
                    action: '',
                  }))
                }
              >
                <option value="">全部</option>
                <option value="login">登录日志</option>
                <option value="operation">操作日志</option>
              </select>
            </label>
            <label className="authorizer-filters__field">
              <span>模块</span>
              <select
                value={draft.module}
                onChange={(e) =>
                  setDraft((prev) => ({ ...prev, module: e.target.value, action: '' }))
                }
              >
                <option value="">全部</option>
                {moduleOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="authorizer-filters__field">
              <span>动作</span>
              <select
                value={draft.action}
                onChange={(e) => setDraft((prev) => ({ ...prev, action: e.target.value }))}
              >
                <option value="">全部</option>
                {actionOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="authorizer-filters__field">
              <span>结果</span>
              <select
                value={draft.result}
                onChange={(e) => setDraft((prev) => ({ ...prev, result: e.target.value }))}
              >
                <option value="">全部</option>
                <option value="success">成功</option>
                <option value="failure">失败</option>
              </select>
            </label>
            <label className="authorizer-filters__field authorizer-filters__field--wide">
              <span>关键词</span>
              <input
                type="text"
                value={draft.keyword}
                placeholder="账号、内容、IP、客户端…"
                onChange={(e) => setDraft((prev) => ({ ...prev, keyword: e.target.value }))}
              />
            </label>
            <button type="submit" className="btn btn--primary" disabled={loading}>
              <Search size={16} /> 查询
            </button>
            <button
              type="button"
              className="btn btn--secondary"
              disabled={loading}
              onClick={() => {
                setDraft({ ...EMPTY_FILTERS })
                setApplied({ ...EMPTY_FILTERS })
                setPage(1)
              }}
            >
              重置
            </button>
          </form>

          {error && (
            <div className="settings-card__notice settings-card__notice--error">
              {error}
            </div>
          )}

          {loading && <div className="settings-state">正在查询日志…</div>}

          {!loading && !error && items.length === 0 && (
            <div className="settings-state">当前条件下没有日志</div>
          )}

          {!loading && items.length > 0 && (
            <div className="admin-users__table-wrap">
              <table className="admin-users__table">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>操作人</th>
                    <th>类别</th>
                    <th>模块</th>
                    <th>动作</th>
                    <th>结果</th>
                    <th>摘要</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr
                      key={item.id}
                      className="authorizer-log-row"
                      onClick={() => setSelectedId(item.id)}
                    >
                      <td className="admin-users__time">{formatTime(item.ts)}</td>
                      <td>{item.actor_username || '—'}</td>
                      <td>{item.category_label}</td>
                      <td>{item.module_label}</td>
                      <td>{item.action_label}</td>
                      <td>{item.result_label}</td>
                      <td className="approval-table__summary" title={item.summary}>
                        {item.summary}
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

      <AuditDetailDrawer
        logId={selectedId}
        onClose={() => setSelectedId(null)}
        fetcher={getAuthorizerAuditLog}
      />
    </div>
  )
}
