import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Building2, UserCog, Users, X } from 'lucide-react'
import {
  ApiError,
  cancelChangeRequest,
  createAdminUserV4,
  deleteAdminUserV4,
  listAdminUsersV4,
  listMyChangeRequests,
  listOrgTreeV4,
  listRoleInfosV4,
  revokeChangeRequest,
  updateAdminUserV4,
} from '../api'
import { useAuth } from '../auth/AuthContext'
import type {
  AdminUser,
  AdminUserUpdatePayload,
  ChangeRequest,
  OrgNode,
  RoleInfo,
  SecurityLevel,
  UserRole,
} from '../types'

const ROLE_FALLBACK: RoleInfo[] = [
  { value: 'user', label: '业务用户', description: '使用分析工具。', permissions: '业务功能' },
  { value: 'admin', label: '系统管理员', description: '管理账号与组织。', permissions: '业务功能、账号、组织' },
  { value: 'authorizer', label: '授权管理员', description: '审批管理员变更。', permissions: '授权审批、审计管理员日志' },
  { value: 'auditor', label: '审计管理员', description: '使用审计中心。', permissions: '审计中心' },
]

const SECURITY_OPTIONS: { value: SecurityLevel; label: string }[] = [
  { value: 'public', label: '公开' },
  { value: 'commercial_secret', label: '普通商密' },
]

const REQUEST_STATUS_OPTIONS = [
  { value: 'pending', label: '待审批' },
  { value: 'applied', label: '已生效' },
  { value: 'rejected', label: '已驳回' },
  { value: 'revoked', label: '已撤销' },
  { value: 'failed', label: '执行失败' },
  { value: '', label: '全部' },
]

const STATUS_CLASS: Record<string, string> = {
  pending: 'approval-badge--pending',
  applied: 'approval-badge--applied',
  rejected: 'approval-badge--rejected',
  cancelled: 'approval-badge--muted',
  failed: 'approval-badge--failed',
  revoked: 'approval-badge--muted',
}

function flattenOrgs(nodes: OrgNode[], depth = 0): { node: OrgNode; depth: number }[] {
  const rows: { node: OrgNode; depth: number }[] = []
  for (const node of nodes) {
    rows.push({ node, depth })
    rows.push(...flattenOrgs(node.children, depth + 1))
  }
  return rows
}

function roleBadgeClass(role: UserRole): string {
  if (role === 'admin') return 'admin-users__badge--admin'
  if (role === 'authorizer') return 'admin-users__badge--authorizer'
  if (role === 'auditor') return 'admin-users__badge--auditor'
  return 'admin-users__badge--user'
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
      if (typeof body.detail === 'string') {
        return error.status === 409 ? `操作未完成：${body.detail}` : body.detail
      }
      if (Array.isArray(body.detail)) {
        const messages = body.detail
          .map((item) => (item as { msg?: unknown })?.msg)
          .filter((msg): msg is string => typeof msg === 'string')
        if (messages.length) return messages.join('；')
      }
    } catch {
      // 非 JSON 错误体：按原文展示
    }
    return error.message || '请求失败'
  }
  return error instanceof Error ? error.message : '请求失败'
}

export default function AdminUsersPage() {
  const { user } = useAuth()

  const [users, setUsers] = useState<AdminUser[]>([])
  const [orgs, setOrgs] = useState<OrgNode[]>([])
  const [roles, setRoles] = useState<RoleInfo[]>(ROLE_FALLBACK)
  const [requests, setRequests] = useState<ChangeRequest[]>([])
  const [requestTotal, setRequestTotal] = useState(0)

  const [roleFilter, setRoleFilter] = useState('')
  const [orgFilter, setOrgFilter] = useState('')
  const [includeDeleted, setIncludeDeleted] = useState(false)
  const [requestStatus, setRequestStatus] = useState('pending')

  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState('')
  const [creating, setCreating] = useState(false)

  const [newUsername, setNewUsername] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [newDisplayName, setNewDisplayName] = useState('')
  const [newRole, setNewRole] = useState<UserRole>('user')
  const [newSecurity, setNewSecurity] = useState<SecurityLevel>('public')
  const [newOrgId, setNewOrgId] = useState('')

  const [profileTarget, setProfileTarget] = useState<AdminUser | null>(null)
  const [profileName, setProfileName] = useState('')
  const [profileOrgId, setProfileOrgId] = useState('')

  const loadUsers = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      setUsers(
        await listAdminUsersV4({
          includeDeleted,
          role: roleFilter || undefined,
          orgId: orgFilter || undefined,
        }),
      )
    } catch (err) {
      setLoadError(describeError(err))
    } finally {
      setLoading(false)
    }
  }, [includeDeleted, roleFilter, orgFilter])

  const loadRequests = useCallback(async () => {
    try {
      const result = await listMyChangeRequests({
        status: requestStatus || undefined,
        page: 1,
        page_size: 50,
      })
      setRequests(result.items)
      setRequestTotal(result.total)
    } catch {
      // 申请列表加载失败不覆盖主列表错误，静默保留
    }
  }, [requestStatus])

  useEffect(() => {
    void loadUsers()
  }, [loadUsers])

  useEffect(() => {
    void loadRequests()
  }, [loadRequests])

  useEffect(() => {
    listOrgTreeV4(false)
      .then((data) => setOrgs(data.items))
      .catch(() => setOrgs([]))
    listRoleInfosV4()
      .then(setRoles)
      .catch(() => setRoles(ROLE_FALLBACK))
  }, [])

  const orgRows = useMemo(() => flattenOrgs(orgs), [orgs])
  const orgOptions = useMemo(
    () =>
      orgRows.filter(({ node }) => !node.is_deleted).map(({ node, depth }) => ({
        id: node.id,
        label: `${'　'.repeat(depth)}${node.name}`,
      })),
    [orgRows],
  )

  const pendingTargets = useMemo(() => {
    const map = new Set<string>()
    for (const request of requests) {
      if (request.status === 'pending' && request.target_id) {
        map.add(request.target_id)
      }
    }
    return map
  }, [requests])

  function refreshAfterSubmit(message: string) {
    setNotice(message)
    setError('')
    void loadUsers()
    void loadRequests()
  }

  async function submitUpdate(
    target: AdminUser,
    payload: AdminUserUpdatePayload,
    successText: string,
  ) {
    if (busyId) return
    setBusyId(target.id)
    setError('')
    setNotice('')
    try {
      await updateAdminUserV4(target.id, payload)
      refreshAfterSubmit(successText)
    } catch (err) {
      setError(describeError(err))
    } finally {
      setBusyId('')
    }
  }

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (creating) return
    const username = newUsername.trim()
    if (!username) {
      setNotice('')
      setError('请填写用户名')
      return
    }
    if (/\s/.test(username)) {
      setNotice('')
      setError('用户名不能包含空白字符')
      return
    }
    if (newPassword.length < 8) {
      setNotice('')
      setError('密码至少 8 位')
      return
    }

    setCreating(true)
    setError('')
    setNotice('')
    try {
      await createAdminUserV4({
        username,
        password: newPassword,
        role: newRole,
        display_name: newDisplayName.trim() || null,
        security_level: newSecurity,
        org_id: newOrgId || null,
      })
      setNewUsername('')
      setNewPassword('')
      setNewDisplayName('')
      setNewRole('user')
      setNewSecurity('public')
      setNewOrgId('')
      refreshAfterSubmit(`已提交新建账号「${username}」申请，等待授权管理员审批后生效`)
    } catch (err) {
      setError(describeError(err))
    } finally {
      setCreating(false)
    }
  }

  function handleResetPassword(target: AdminUser) {
    if (busyId) return
    const next = window.prompt(
      `为账号「${target.username}」设置新密码（至少 8 位）。提交后需授权管理员审批。`,
    )
    if (next === null) return
    if (next.length < 8) {
      setNotice('')
      setError('新密码至少 8 位')
      return
    }
    void submitUpdate(
      target,
      { password: next },
      `已提交重置「${target.username}」密码的申请，等待授权管理员审批`,
    )
  }

  function handleToggleActive(target: AdminUser) {
    if (busyId) return
    const action = target.is_active ? '锁定' : '解锁'
    void submitUpdate(
      target,
      { is_active: !target.is_active },
      `已提交${action}「${target.username}」的申请，等待授权管理员审批`,
    )
  }

  function handleChangeRole(target: AdminUser, role: UserRole) {
    if (busyId || role === target.role) return
    const label = roles.find((item) => item.value === role)?.label || role
    void submitUpdate(
      target,
      { role },
      `已提交将「${target.username}」调整为「${label}」的申请，等待授权管理员审批`,
    )
  }

  function handleChangeSecurity(target: AdminUser, level: SecurityLevel) {
    if (busyId || level === target.security_level) return
    const label = SECURITY_OPTIONS.find((item) => item.value === level)?.label || level
    void submitUpdate(
      target,
      { security_level: level },
      `已提交将「${target.username}」密级调整为「${label}」的申请，等待授权管理员审批`,
    )
  }

  function handleDelete(target: AdminUser) {
    if (busyId) return
    const reason = window.prompt(
      `删除账号「${target.username}」的原因（必填）。删除为软删除，信息保留，可由申请撤销恢复。`,
      '',
    )
    if (reason === null) return
    if (!reason.trim()) {
      setNotice('')
      setError('删除原因不能为空')
      return
    }
    setBusyId(target.id)
    setError('')
    setNotice('')
    void deleteAdminUserV4(target.id, reason.trim())
      .then(() => {
        refreshAfterSubmit(
          `已提交删除「${target.username}」的申请，等待授权管理员审批`,
        )
      })
      .catch((err) => setError(describeError(err)))
      .finally(() => setBusyId(''))
  }

  function openProfile(target: AdminUser) {
    setProfileTarget(target)
    setProfileName(target.display_name || '')
    setProfileOrgId(target.org_id || '')
    setError('')
    setNotice('')
  }

  async function handleProfileSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!profileTarget || busyId) return
    const payload: AdminUserUpdatePayload = {
      display_name: profileName.trim() || null,
      org_id: profileOrgId || null,
    }
    if (
      (payload.display_name || null) === (profileTarget.display_name || null) &&
      (payload.org_id || null) === (profileTarget.org_id || null)
    ) {
      setError('没有实际变更')
      return
    }
    setBusyId(profileTarget.id)
    setError('')
    setNotice('')
    try {
      await updateAdminUserV4(profileTarget.id, payload)
      setProfileTarget(null)
      refreshAfterSubmit(
        `已提交修改「${profileTarget.username}」资料的申请，等待授权管理员审批`,
      )
    } catch (err) {
      setError(describeError(err))
    } finally {
      setBusyId('')
    }
  }

  async function handleCancelRequest(request: ChangeRequest) {
    setError('')
    setNotice('')
    try {
      await cancelChangeRequest(request.id)
      setNotice('已撤回申请')
      await loadRequests()
    } catch (err) {
      setError(describeError(err))
    }
  }

  function handleRevokeRequest(request: ChangeRequest) {
    const reason = window.prompt(
      `撤销「${request.summary}」的原因（必填）。撤销申请同样需要授权管理员审批。`,
      '',
    )
    if (reason === null) return
    if (!reason.trim()) {
      setError('撤销原因不能为空')
      return
    }
    setError('')
    setNotice('')
    void revokeChangeRequest(request.id, reason.trim())
      .then(async () => {
        setNotice('已提交撤销申请，等待授权管理员审批')
        await loadRequests()
      })
      .catch((err) => setError(describeError(err)))
  }

  const writeBusy = busyId !== '' || creating

  return (
    <div className="landing">
      <div className="landing-hero">
        <h1 className="landing-hero__title">用户管理</h1>
        <p className="landing-hero__subtitle">
          创建、修改、锁定、重置密码、设定密级与删除账号；所有写操作提交授权管理员审批后生效
        </p>
      </div>

      <section className="settings-card">
        <header className="settings-card__header">
          <div className="settings-card__icon">
            <Users size={22} />
          </div>
          <div className="settings-card__heading">
            <div className="settings-card__title-row">
              <h2 className="settings-card__title">账号列表</h2>
              {!loading && !loadError && (
                <span className="settings-card__badge">{users.length} 个账号</span>
              )}
            </div>
            <p className="settings-card__subtitle">
              锁定立即生效前需审批；删除为软删除，账号信息保留且用户名不可复用
            </p>
          </div>
        </header>

        <div className="settings-card__body">
          <form className="admin-users__create admin-users__create--grid" onSubmit={handleCreate}>
            <label className="admin-users__create-field">
              <span className="admin-users__create-label">用户名</span>
              <input
                className="admin-users__input"
                type="text"
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                placeholder="例如 zhangsan"
                maxLength={64}
                autoComplete="off"
                spellCheck={false}
                disabled={creating}
              />
            </label>
            <label className="admin-users__create-field">
              <span className="admin-users__create-label">初始密码</span>
              <input
                className="admin-users__input"
                type="password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="至少 8 位"
                maxLength={128}
                autoComplete="new-password"
                disabled={creating}
              />
            </label>
            <label className="admin-users__create-field">
              <span className="admin-users__create-label">姓名（可选）</span>
              <input
                className="admin-users__input"
                type="text"
                value={newDisplayName}
                onChange={(e) => setNewDisplayName(e.target.value)}
                maxLength={64}
                disabled={creating}
              />
            </label>
            <label className="admin-users__create-field">
              <span className="admin-users__create-label">角色</span>
              <select
                className="admin-users__input"
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as UserRole)}
                disabled={creating}
              >
                {roles.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="admin-users__create-field">
              <span className="admin-users__create-label">密级</span>
              <select
                className="admin-users__input"
                value={newSecurity}
                onChange={(e) => setNewSecurity(e.target.value as SecurityLevel)}
                disabled={creating}
              >
                {SECURITY_OPTIONS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="admin-users__create-field">
              <span className="admin-users__create-label">组织机构</span>
              <select
                className="admin-users__input"
                value={newOrgId}
                onChange={(e) => setNewOrgId(e.target.value)}
                disabled={creating}
              >
                <option value="">未归属</option>
                {orgOptions.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="submit"
              className="btn btn--primary"
              disabled={creating}
            >
              {creating ? '提交中…' : '提交新建申请'}
            </button>
          </form>

          <div className="admin-users__filters">
            <label>
              <span>角色筛选</span>
              <select
                value={roleFilter}
                onChange={(e) => setRoleFilter(e.target.value)}
              >
                <option value="">全部角色</option>
                {roles.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>组织筛选</span>
              <select
                value={orgFilter}
                onChange={(e) => setOrgFilter(e.target.value)}
              >
                <option value="">全部组织</option>
                {orgOptions.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="admin-users__filters-check">
              <input
                type="checkbox"
                checked={includeDeleted}
                onChange={(e) => setIncludeDeleted(e.target.checked)}
              />
              显示已删除账号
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

          {loading && <div className="settings-state">正在加载账号列表…</div>}

          {!loading && loadError && (
            <div className="settings-state settings-state--error">
              <span>{loadError}</span>
              <button className="btn btn--secondary" onClick={() => void loadUsers()}>
                重新加载
              </button>
            </div>
          )}

          {!loading && !loadError && users.length === 0 && (
            <div className="settings-state">没有符合条件的账号</div>
          )}

          {!loading && !loadError && users.length > 0 && (
            <div className="admin-users__table-wrap">
              <table className="admin-users__table">
                <thead>
                  <tr>
                    <th>账号</th>
                    <th>角色</th>
                    <th>密级</th>
                    <th>组织机构</th>
                    <th>状态</th>
                    <th>创建时间</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {users.map((item) => (
                    <tr
                      key={item.id}
                      className={item.is_deleted ? 'org-row--deleted' : ''}
                    >
                      <td>
                        <div className="admin-users__username">{item.username}</div>
                        <div className="admin-users__sub">
                          {item.display_name || '未填写姓名'}
                          {pendingTargets.has(item.id) && (
                            <span className="approval-badge approval-badge--pending">
                              待审批
                            </span>
                          )}
                        </div>
                      </td>
                      <td>
                        <span className={`admin-users__badge ${roleBadgeClass(item.role)}`}>
                          {item.role_label}
                        </span>
                      </td>
                      <td>
                        <select
                          className="admin-users__role-select"
                          value={item.security_level}
                          disabled={writeBusy || item.is_deleted}
                          title="调整密级（提交审批）"
                          onChange={(e) =>
                            handleChangeSecurity(item, e.target.value as SecurityLevel)
                          }
                        >
                          {SECURITY_OPTIONS.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>{item.org_name || '未归属'}</td>
                      <td>
                        <span
                          className={`admin-users__badge ${
                            item.is_deleted
                              ? 'admin-users__badge--inactive'
                              : item.is_active
                                ? 'admin-users__badge--active'
                                : 'admin-users__badge--inactive'
                          }`}
                        >
                          {item.is_deleted
                            ? '已删除'
                            : item.is_active
                              ? '启用'
                              : '锁定'}
                        </span>
                        {item.is_deleted && item.deleted_reason && (
                          <div className="org-row__reason" title={item.deleted_reason}>
                            {item.deleted_reason}
                          </div>
                        )}
                      </td>
                      <td className="admin-users__time">{formatTime(item.created_at)}</td>
                      <td>
                        <div className="admin-users__actions">
                          {!item.is_deleted && (
                            <>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={writeBusy}
                                onClick={() => handleResetPassword(item)}
                              >
                                重置密码
                              </button>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={writeBusy}
                                onClick={() => handleToggleActive(item)}
                              >
                                {item.is_active ? '锁定' : '解锁'}
                              </button>
                              <select
                                className="admin-users__role-select"
                                value={item.role}
                                disabled={writeBusy}
                                title="调整角色（提交审批）"
                                onChange={(e) =>
                                  handleChangeRole(item, e.target.value as UserRole)
                                }
                              >
                                {roles.map((option) => (
                                  <option key={option.value} value={option.value}>
                                    {option.label}
                                  </option>
                                ))}
                              </select>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={writeBusy}
                                onClick={() => openProfile(item)}
                              >
                                编辑资料
                              </button>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={writeBusy || item.id === user?.id}
                                title={
                                  item.id === user?.id
                                    ? '不能删除当前登录账号'
                                    : '删除账号（提交审批）'
                                }
                                onClick={() => handleDelete(item)}
                              >
                                删除
                              </button>
                            </>
                          )}
                          {item.is_deleted && (
                            <span className="org-row__deleted-at">
                              删除于 {formatTime(item.deleted_at)}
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

          <details className="role-guide">
            <summary>内置角色说明（系统内置，不可在运行期增删改或配置权限）</summary>
            <div className="role-guide__grid">
              {roles.map((item) => (
                <div key={item.value} className="role-guide__item">
                  <h4>{item.label}</h4>
                  <p>{item.description}</p>
                  <p className="role-guide__perm">可访问：{item.permissions}</p>
                </div>
              ))}
            </div>
          </details>
        </div>
      </section>

      <section className="settings-card">
        <header className="settings-card__header">
          <div className="settings-card__icon">
            <UserCog size={22} />
          </div>
          <div className="settings-card__heading">
            <div className="settings-card__title-row">
              <h2 className="settings-card__title">我的申请</h2>
              <span className="settings-card__badge">共 {requestTotal} 条</span>
            </div>
            <p className="settings-card__subtitle">
              待审批申请可撤回；已生效且标记为可撤销的操作可发起撤销申请（需再次审批）
            </p>
          </div>
        </header>
        <div className="settings-card__body">
          <div className="admin-users__filters">
            <label>
              <span>状态</span>
              <select
                value={requestStatus}
                onChange={(e) => setRequestStatus(e.target.value)}
              >
                {REQUEST_STATUS_OPTIONS.map((option) => (
                  <option key={option.value || 'all'} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {requests.length === 0 ? (
            <div className="settings-state">没有符合条件的申请</div>
          ) : (
            <div className="admin-users__table-wrap">
              <table className="admin-users__table">
                <thead>
                  <tr>
                    <th>提交时间</th>
                    <th>操作</th>
                    <th>摘要</th>
                    <th>状态</th>
                    <th>审批人</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {requests.map((item) => (
                    <tr key={item.id}>
                      <td className="admin-users__time">{formatTime(item.requested_at)}</td>
                      <td>{item.op_label}</td>
                      <td className="approval-table__summary" title={item.summary}>
                        {item.summary}
                        {item.apply_error && (
                          <div className="org-row__reason">{item.apply_error}</div>
                        )}
                      </td>
                      <td>
                        <span className={`approval-badge ${STATUS_CLASS[item.status]}`}>
                          {item.status_label}
                        </span>
                      </td>
                      <td>{item.reviewed_by_username || '—'}</td>
                      <td>
                        <div className="admin-users__actions">
                          {item.can_cancel && (
                            <button
                              type="button"
                              className="btn btn--secondary"
                              onClick={() => void handleCancelRequest(item)}
                            >
                              撤回
                            </button>
                          )}
                          {item.can_revoke && (
                            <button
                              type="button"
                              className="btn btn--secondary"
                              onClick={() => handleRevokeRequest(item)}
                            >
                              申请撤销
                            </button>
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

      {profileTarget && (
        <div className="approval-modal" role="dialog" aria-modal="true">
          <div className="approval-modal__backdrop" onClick={() => setProfileTarget(null)} />
          <div className="approval-modal__panel approval-modal__panel--narrow">
            <header className="approval-modal__head">
              <h2 className="approval-modal__title">
                编辑资料：{profileTarget.username}
              </h2>
              <button
                type="button"
                className="audit-sheet__close"
                aria-label="关闭"
                onClick={() => setProfileTarget(null)}
              >
                <X size={18} />
              </button>
            </header>
            <form className="approval-modal__body org-form" onSubmit={handleProfileSubmit}>
              <label className="org-form__field">
                <span>姓名</span>
                <input
                  type="text"
                  value={profileName}
                  maxLength={64}
                  onChange={(e) => setProfileName(e.target.value)}
                />
              </label>
              <label className="org-form__field">
                <span>组织机构</span>
                <select
                  value={profileOrgId}
                  onChange={(e) => setProfileOrgId(e.target.value)}
                >
                  <option value="">未归属</option>
                  {orgOptions.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
              <div className="approval-modal__actions">
                <button type="submit" className="btn btn--primary" disabled={!!busyId}>
                  提交申请
                </button>
                <button
                  type="button"
                  className="btn btn--secondary"
                  onClick={() => setProfileTarget(null)}
                >
                  取消
                </button>
                <span className="approval-modal__hint">
                  <Building2 size={14} /> 组织归属变更同样需要授权管理员审批
                </span>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
