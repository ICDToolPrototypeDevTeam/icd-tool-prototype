import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Building2, Pencil, Plus, Trash2, X } from 'lucide-react'
import {
  ApiError,
  createOrgV4,
  deleteOrgV4,
  listOrgTreeV4,
  updateOrgV4,
} from '../api'
import type { OrgNode } from '../types'

interface OrgFormState {
  mode: 'create' | 'edit'
  org: OrgNode | null
  parentId: string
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

function flatten(
  nodes: OrgNode[],
  depth = 0,
): { node: OrgNode; depth: number }[] {
  const rows: { node: OrgNode; depth: number }[] = []
  for (const node of nodes) {
    rows.push({ node, depth })
    rows.push(...flatten(node.children, depth + 1))
  }
  return rows
}

function collectIds(node: OrgNode): string[] {
  return [node.id, ...node.children.flatMap(collectIds)]
}

export default function OrgManagementPage() {
  const [tree, setTree] = useState<OrgNode[]>([])
  const [includeDeleted, setIncludeDeleted] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [form, setForm] = useState<OrgFormState | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [parentId, setParentId] = useState('')
  const [sortOrder, setSortOrder] = useState('0')
  const [description, setDescription] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const result = await listOrgTreeV4(includeDeleted)
      setTree(result.items)
    } catch (err) {
      setError(describeError(err))
    } finally {
      setLoading(false)
    }
  }, [includeDeleted])

  useEffect(() => {
    void load()
  }, [load])

  const rows = useMemo(() => flatten(tree), [tree])

  const excludedIds = useMemo(() => {
    if (!form?.org) return new Set<string>()
    return new Set(collectIds(form.org))
  }, [form])

  const parentOptions = useMemo(
    () =>
      rows.filter(
        ({ node }) => !node.is_deleted && !excludedIds.has(node.id),
      ),
    [rows, excludedIds],
  )

  function openCreate(parent?: OrgNode) {
    setForm({ mode: 'create', org: null, parentId: parent?.id || '' })
    setName('')
    setCode('')
    setParentId(parent?.id || '')
    setSortOrder('0')
    setDescription('')
    setError('')
    setNotice('')
  }

  function openEdit(org: OrgNode) {
    setForm({ mode: 'edit', org, parentId: org.parent_id || '' })
    setName(org.name)
    setCode(org.code || '')
    setParentId(org.parent_id || '')
    setSortOrder(String(org.sort_order))
    setDescription(org.description || '')
    setError('')
    setNotice('')
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting || !form) return
    if (!name.trim()) {
      setError('请填写组织名称')
      return
    }
    setSubmitting(true)
    setError('')
    setNotice('')
    try {
      if (form.mode === 'create') {
        await createOrgV4({
          name: name.trim(),
          code: code.trim() || null,
          parent_id: parentId || null,
          sort_order: Number(sortOrder) || 0,
          description: description.trim() || null,
        })
        setNotice('已提交「新建组织机构」申请，等待授权管理员审批后生效')
      } else if (form.org) {
        const payload: Record<string, unknown> = {
          name: name.trim(),
          code: code.trim() || null,
          parent_id: parentId || null,
          sort_order: Number(sortOrder) || 0,
          description: description.trim() || null,
        }
        await updateOrgV4(form.org.id, payload)
        setNotice('已提交「修改组织机构」申请，等待授权管理员审批后生效')
      }
      setForm(null)
      await load()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setSubmitting(false)
    }
  }

  function handleDelete(org: OrgNode) {
    const reason = window.prompt(
      `删除组织机构「${org.name}」的原因（必填）。删除后信息保留，可由申请撤销恢复。`,
      '',
    )
    if (reason === null) return
    if (!reason.trim()) {
      setError('删除原因不能为空')
      return
    }
    setSubmitting(true)
    setError('')
    setNotice('')
    void deleteOrgV4(org.id, reason.trim())
      .then(async () => {
        setNotice(`已提交「删除组织机构『${org.name}』」申请，等待授权管理员审批后生效`)
        await load()
      })
      .catch((err) => setError(describeError(err)))
      .finally(() => setSubmitting(false))
  }

  return (
    <div className="landing">
      <div className="landing-hero">
        <h1 className="landing-hero__title">组织机构</h1>
        <p className="landing-hero__subtitle">
          维护树形组织机构；新增、修改、删除均需授权管理员审批后生效，删除为软删除并保留信息
        </p>
      </div>

      <section className="settings-card">
        <header className="settings-card__header">
          <div className="settings-card__icon">
            <Building2 size={22} />
          </div>
          <div className="settings-card__heading">
            <div className="settings-card__title-row">
              <h2 className="settings-card__title">组织树</h2>
              {!loading && !error && (
                <span className="settings-card__badge">{rows.length} 个组织</span>
              )}
            </div>
            <p className="settings-card__subtitle">
              同一上级下不允许重名；存在成员或子组织时不能删除
            </p>
          </div>
        </header>

        <div className="settings-card__body">
          <div className="org-toolbar">
            <button
              type="button"
              className="btn btn--primary"
              onClick={() => openCreate()}
            >
              <Plus size={16} /> 新建根组织
            </button>
            <label className="org-toolbar__toggle">
              <input
                type="checkbox"
                checked={includeDeleted}
                onChange={(e) => setIncludeDeleted(e.target.checked)}
              />
              显示已删除组织
            </label>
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

          {loading && <div className="settings-state">正在加载组织机构…</div>}

          {!loading && !error && rows.length === 0 && (
            <div className="settings-state">还没有任何组织机构</div>
          )}

          {!loading && rows.length > 0 && (
            <div className="admin-users__table-wrap">
              <table className="admin-users__table">
                <thead>
                  <tr>
                    <th>组织名称</th>
                    <th>编码</th>
                    <th>成员</th>
                    <th>状态</th>
                    <th>说明</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(({ node, depth }) => (
                    <tr key={node.id} className={node.is_deleted ? 'org-row--deleted' : ''}>
                      <td>
                        <span
                          className="org-tree__name"
                          style={{ paddingLeft: `${depth * 20}px` }}
                        >
                          {depth > 0 && <span className="org-tree__branch">└</span>}
                          {node.name}
                        </span>
                      </td>
                      <td>{node.code || '—'}</td>
                      <td>{node.member_count}</td>
                      <td>
                        <span
                          className={`admin-users__badge ${
                            node.is_deleted
                              ? 'admin-users__badge--inactive'
                              : 'admin-users__badge--active'
                          }`}
                        >
                          {node.is_deleted ? '已删除' : '正常'}
                        </span>
                        {node.is_deleted && node.deleted_reason && (
                          <div className="org-row__reason" title={node.deleted_reason}>
                            {node.deleted_reason}
                          </div>
                        )}
                      </td>
                      <td className="org-row__desc" title={node.description || ''}>
                        {node.description || '—'}
                      </td>
                      <td>
                        <div className="admin-users__actions">
                          {!node.is_deleted && (
                            <>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={submitting}
                                onClick={() => openCreate(node)}
                              >
                                新建子组织
                              </button>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={submitting}
                                onClick={() => openEdit(node)}
                              >
                                <Pencil size={14} /> 修改
                              </button>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={submitting}
                                onClick={() => handleDelete(node)}
                              >
                                <Trash2 size={14} /> 删除
                              </button>
                            </>
                          )}
                          {node.is_deleted && (
                            <span className="org-row__deleted-at">
                              {formatTime(node.deleted_at)}
                            </span>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>

      {form && (
        <div className="approval-modal" role="dialog" aria-modal="true">
          <div className="approval-modal__backdrop" onClick={() => setForm(null)} />
          <div className="approval-modal__panel approval-modal__panel--narrow">
            <header className="approval-modal__head">
              <h2 className="approval-modal__title">
                {form.mode === 'create' ? '新建组织机构' : `修改「${form.org?.name}」`}
              </h2>
              <button
                type="button"
                className="audit-sheet__close"
                aria-label="关闭"
                onClick={() => setForm(null)}
              >
                <X size={18} />
              </button>
            </header>
            <form className="approval-modal__body org-form" onSubmit={handleSubmit}>
              <label className="org-form__field">
                <span>组织名称 *</span>
                <input
                  type="text"
                  value={name}
                  maxLength={64}
                  onChange={(e) => setName(e.target.value)}
                  required
                />
              </label>
              <label className="org-form__field">
                <span>组织编码</span>
                <input
                  type="text"
                  value={code}
                  maxLength={64}
                  onChange={(e) => setCode(e.target.value)}
                />
              </label>
              <label className="org-form__field">
                <span>上级组织</span>
                <select
                  value={parentId}
                  onChange={(e) => setParentId(e.target.value)}
                >
                  <option value="">（根组织）</option>
                  {parentOptions.map(({ node, depth }) => (
                    <option key={node.id} value={node.id}>
                      {'　'.repeat(depth)}
                      {node.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="org-form__field">
                <span>排序</span>
                <input
                  type="number"
                  value={sortOrder}
                  onChange={(e) => setSortOrder(e.target.value)}
                />
              </label>
              <label className="org-form__field org-form__field--wide">
                <span>说明</span>
                <textarea
                  value={description}
                  maxLength={500}
                  rows={3}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </label>
              <div className="approval-modal__actions">
                <button type="submit" className="btn btn--primary" disabled={submitting}>
                  {submitting ? '提交中…' : '提交申请'}
                </button>
                <button
                  type="button"
                  className="btn btn--secondary"
                  disabled={submitting}
                  onClick={() => setForm(null)}
                >
                  取消
                </button>
                <span className="approval-modal__hint">
                  提交后需授权管理员审批，审批通过才生效
                </span>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
