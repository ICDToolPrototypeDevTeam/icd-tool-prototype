import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Info } from 'lucide-react'
import { ApiError, getModelSettingsV4, updateModelSettingsV4 } from '../api'
import type { V4DynamicModelUpdate, V4ModelOption, V4ModelSettings, V4RoleResolution } from '../types'
import '../styles/settings-runtime.css'

interface ModelDraft {
  model: string
  thinking: boolean
  roles: string[]
}

const ROLE_ORDER = ['judge', 'labeler', 'reviewer', 'narrator'] as const

const ROLE_LABELS: Record<string, string> = {
  judge: '裁判',
  labeler: '标签',
  reviewer: '评审（共识）',
  narrator: '润色',
}

const ROLE_OPTIONS: { key: string; label: string; hint: string }[] = [
  { key: 'judge', label: '裁判', hint: 'Step 4 判定' },
  { key: 'labeler', label: '标签', hint: 'HLR 预标注' },
  { key: 'reviewer', label: '评审（共识）', hint: 'Step 5 共识' },
  { key: 'narrator', label: '润色', hint: '报告正文' },
]

const RESOLUTION_ROWS: { key: 'judge_candidates' | 'reviewer' | 'narrator' | 'labeler'; label: string; rule: string }[] = [
  { key: 'judge_candidates', label: '裁判', rule: '全部参赛，每案取最先成功的至多 3 个' },
  { key: 'reviewer', label: '评审（共识）', rule: '按实例顺序回退，首个成功即采用' },
  { key: 'narrator', label: '润色', rule: '按实例顺序回退，首个成功即采用' },
  { key: 'labeler', label: '标签', rule: '按实例顺序回退，失败自动换下一个' },
]

const STATUS_LABELS: Record<string, string> = {
  available: '可用',
  unconfigured: '未配置密钥',
  disabled: '已禁用',
}

class SettingsFormatError extends Error {}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === 'string')
}

function isModelOption(value: unknown): value is V4ModelOption {
  if (!isRecord(value)) return false
  if (typeof value.id !== 'string' || !value.id || typeof value.display_name !== 'string') return false
  if (typeof value.model !== 'string' || typeof value.default_model !== 'string') return false
  if (!isStringArray(value.roles)) return false
  if (value.default_roles !== undefined && !isStringArray(value.default_roles)) return false
  if (
    typeof value.thinking !== 'boolean'
    || typeof value.thinking_supported !== 'boolean'
    || typeof value.thinking_default !== 'boolean'
  ) return false
  if (typeof value.enabled !== 'boolean' || typeof value.configured !== 'boolean') return false
  if (typeof value.status !== 'string' || !isRecord(value.overridden)) return false
  if (!Object.values(value.overridden).every((flag) => typeof flag === 'boolean')) return false
  return true
}

function isRoleResolution(value: unknown): value is V4RoleResolution {
  if (!isRecord(value)) return false
  if (!isStringArray(value.judge_candidates)) return false
  if (typeof value.judge_target !== 'number') return false
  return isStringArray(value.labeler) && isStringArray(value.reviewer) && isStringArray(value.narrator)
}

/** 新后端必须返回形状正确的 models 数组；缺失/null 才是旧后端只读兼容。 */
function validateSettings(data: unknown): V4ModelSettings {
  if (!isRecord(data) || typeof data.customized !== 'boolean') throw new SettingsFormatError('settings')
  if (data.models === undefined || data.models === null) {
    return data as unknown as V4ModelSettings
  }
  if (!Array.isArray(data.models)) throw new SettingsFormatError('settings')
  if (!data.models.every(isModelOption)) throw new SettingsFormatError('settings')
  if (
    data.role_resolution !== undefined
    && data.role_resolution !== null
    && !isRoleResolution(data.role_resolution)
  ) throw new SettingsFormatError('settings')
  const seen = new Set<string>()
  for (const model of data.models) {
    if (seen.has(model.id)) throw new SettingsFormatError('settings')
    seen.add(model.id)
  }
  return data as unknown as V4ModelSettings
}

function isEditable(model: V4ModelOption): boolean {
  return model.enabled && model.configured && model.status === 'available'
}

function canonicalRoles(roles: readonly string[]): string[] {
  return ROLE_ORDER.filter((role) => roles.includes(role))
}

function rolesKey(roles: readonly string[]): string {
  return canonicalRoles(roles).join(',')
}

function baselineDrafts(settings: V4ModelSettings): Record<string, ModelDraft> {
  const next: Record<string, ModelDraft> = {}
  for (const model of settings.models ?? []) {
    next[model.id] = {
      model: model.model,
      thinking: model.thinking,
      roles: canonicalRoles(model.roles),
    }
  }
  return next
}

function rowIsDirty(model: V4ModelOption, draft: ModelDraft | undefined): boolean {
  if (!isEditable(model) || !draft) return false
  return (
    draft.model.trim() !== model.model.trim()
    || (model.thinking_supported && draft.thinking !== model.thinking)
    || rolesKey(draft.roles) !== rolesKey(model.roles)
  )
}

function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

/** 设置接口的错误正文可能含部署细节；界面只使用固定、安全的操作提示。 */
function settingsError(error: unknown, action: 'load' | 'save'): string {
  if (error instanceof SettingsFormatError) {
    return action === 'load'
      ? '服务器返回的模型设置格式无法识别，请刷新后重试。'
      : '服务器返回的设置结果无法确认，请重新加载后在列表中核对。'
  }
  if (error instanceof ApiError) {
    if (error.status === 401) return '登录状态已失效，请重新登录。'
    if (error.status === 403) return '当前账号没有权限管理模型设置。'
    if (error.status === 422) {
      return action === 'save'
        ? '保存内容未通过校验，请检查模型名称、思考模式与角色配置。'
        : '模型设置请求参数无法识别，请刷新页面后重试。'
    }
    if (error.status === 409) return '当前无法保存模型设置，请稍后重试。'
    if (error.status === 503) return '模型配置服务当前不可用，请联系部署管理员检查服务端配置。'
    if (error.status >= 500) {
      return action === 'load' ? '模型设置加载失败，请稍后重试。' : '保存失败，请稍后重试。'
    }
    return action === 'load' ? '模型设置加载失败，请重试。' : '保存失败，请检查后重试。'
  }
  return '无法连接服务器，请检查网络后重试。'
}

function badgeText(index: number): string {
  return String(index + 1).padStart(2, '0')
}

function roleLabel(role: string): string {
  return ROLE_LABELS[role] ?? role
}

function modelRef(models: V4ModelOption[], id: string): string {
  const index = models.findIndex((model) => model.id === id)
  if (index < 0) return id
  const name = models[index].model?.trim()
  return name ? `模型 ${index + 1}（${name}）` : `模型 ${index + 1}`
}

export default function SettingsPage() {
  const [saved, setSaved] = useState<V4ModelSettings | null>(null)
  const [drafts, setDrafts] = useState<Record<string, ModelDraft>>({})
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const mountedRef = useRef(true)
  const requestSeqRef = useRef(0)
  const savingRef = useRef(false)

  useEffect(() => {
    mountedRef.current = true
    return () => { mountedRef.current = false }
  }, [])

  const loadSettings = useCallback(async () => {
    const seq = ++requestSeqRef.current
    setLoading(true)
    setError('')
    setNotice('')
    try {
      const data = validateSettings(await getModelSettingsV4())
      if (!mountedRef.current || requestSeqRef.current !== seq) return
      setSaved(data)
      setDrafts(baselineDrafts(data))
    } catch (e) {
      if (!mountedRef.current || requestSeqRef.current !== seq) return
      setSaved(null)
      setDrafts({})
      setError(settingsError(e, 'load'))
    } finally {
      if (mountedRef.current && requestSeqRef.current === seq) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadSettings()
  }, [loadSettings])

  const models = Array.isArray(saved?.models) ? saved.models : null
  const dirty = models !== null && models.some((model) => rowIsDirty(model, drafts[model.id]))

  function clearMessages() {
    setNotice('')
    setError('')
  }

  function updateField(id: string, value: string) {
    setDrafts((current) => {
      const draft = current[id]
      return draft ? { ...current, [id]: { ...draft, model: value } } : current
    })
    clearMessages()
  }

  function updateThinking(id: string, value: boolean) {
    setDrafts((current) => {
      const draft = current[id]
      return draft ? { ...current, [id]: { ...draft, thinking: value } } : current
    })
    clearMessages()
  }

  function toggleRole(id: string, role: string, checked: boolean) {
    setDrafts((current) => {
      const draft = current[id]
      if (!draft) return current
      const nextRoles = checked
        ? canonicalRoles([...draft.roles, role])
        : draft.roles.filter((item) => item !== role)
      return { ...current, [id]: { ...draft, roles: nextRoles } }
    })
    clearMessages()
  }

  function resetOne(model: V4ModelOption) {
    if (!isEditable(model)) return
    setDrafts((current) => ({
      ...current,
      [model.id]: {
        model: model.model,
        thinking: model.thinking,
        roles: canonicalRoles(model.roles),
      },
    }))
    clearMessages()
  }

  function handleReset() {
    if (!saved) return
    setDrafts(baselineDrafts(saved))
    clearMessages()
  }

  async function handleSave() {
    if (!saved || !models || savingRef.current) return
    const updates: V4DynamicModelUpdate['models'] = {}
    const submitted: Record<string, ModelDraft> = {}
    for (const model of models) {
      if (!isEditable(model)) continue
      const draft = drafts[model.id]
      if (!draft) continue
      const trimmed = draft.model.trim()
      const patch: { model?: string; thinking?: boolean; roles?: string[] } = {}
      const modelChanged = trimmed !== model.model.trim()
      const thinkingChanged = model.thinking_supported && draft.thinking !== model.thinking
      const rolesChanged = rolesKey(draft.roles) !== rolesKey(model.roles)
      if (!modelChanged && !thinkingChanged && !rolesChanged) continue
      if (!trimmed) {
        setNotice('')
        setError(`「${model.display_name || model.id}」的模型标识不能为空。`)
        return
      }
      if (rolesChanged && canonicalRoles(draft.roles).length === 0) {
        setNotice('')
        setError(`「${model.display_name || model.id}」至少保留一个角色。`)
        return
      }
      if (modelChanged) patch.model = trimmed
      if (thinkingChanged) patch.thinking = draft.thinking
      if (rolesChanged) patch.roles = canonicalRoles(draft.roles)
      updates[model.id] = patch
      submitted[model.id] = { model: draft.model, thinking: draft.thinking, roles: [...draft.roles] }
    }
    if (Object.keys(updates).length === 0) return

    savingRef.current = true
    setSaving(true)
    clearMessages()
    const seq = ++requestSeqRef.current
    try {
      const updated = validateSettings(await updateModelSettingsV4({ models: updates }))
      if (!mountedRef.current || requestSeqRef.current !== seq) return
      setSaved(updated)
      // 仅把服务端确认的字段回写基线；等待响应期间继续输入的其他草稿不覆盖。
      setDrafts((current) => {
        const next = { ...current }
        for (const model of updated.models ?? []) {
          const sent = submitted[model.id]
          const draft = current[model.id]
          if (!sent || !draft) continue
          const merged = { ...draft }
          if (sent.model === draft.model) merged.model = model.model
          if (model.thinking_supported && draft.thinking === sent.thinking) {
            merged.thinking = model.thinking
          }
          if (rolesKey(draft.roles) === rolesKey(sent.roles)) {
            merged.roles = canonicalRoles(model.roles)
          }
          next[model.id] = merged
        }
        return next
      })
      setNotice('已保存。新设置只对之后新建的任务生效；运行中、已完成和历史任务保持原配置。')
    } catch (e) {
      if (mountedRef.current && requestSeqRef.current === seq) setError(settingsError(e, 'save'))
    } finally {
      if (mountedRef.current && requestSeqRef.current === seq) {
        savingRef.current = false
        setSaving(false)
      }
    }
  }

  const resolution = saved?.role_resolution ?? null

  return (
    <div className="settings-page">
      <header className="settings-page__head">
        <div>
          <h1 className="settings-page__title">模型设置</h1>
          <p className="settings-page__subtitle">
            按模型配置模型名、思考模式与职责。序号仅表示实例位置；模型名是实际区分依据。保存后仅对之后新建的任务生效。
          </p>
        </div>
        {saved && (
          <div className="settings-page__meta">
            <span className={`settings-pill${saved.customized ? ' settings-pill--on' : ''}`}>
              {saved.customized ? '已自定义' : '部署默认'}
            </span>
            {saved.customized && saved.updated_at && (
              <span className="settings-page__updated">上次保存 {formatTime(saved.updated_at)}</span>
            )}
          </div>
        )}
      </header>

      {loading && <div className="settings-state">正在加载当前配置…</div>}

      {!loading && !saved && (
        <section className="settings-panel">
          <div className="settings-state settings-state--error">
            <span>{error || '模型设置加载失败，请重试。'}</span>
            <button className="btn btn--secondary" onClick={() => void loadSettings()}>重新加载</button>
          </div>
        </section>
      )}

      {!loading && saved && models === null && (
        <div className="settings-compat" role="status">
          当前后端未返回动态模型列表，无法在此查看或修改实例设置。本页不会改写旧版三项模型配置。
        </div>
      )}

      {!loading && saved && models !== null && models.length === 0 && (
        <div className="settings-compat" role="status">当前没有已声明的模型实例。</div>
      )}

      {!loading && saved && models !== null && models.length > 0 && (
        <>
          {resolution && (
            <section className="settings-panel settings-roles" aria-labelledby="role-resolution-title">
              <div className="settings-panel__head">
                <div>
                  <h2 id="role-resolution-title" className="settings-panel__title">当前角色分工</h2>
                  <p className="settings-panel__desc">
                    回退链顺序固定按模型序号顺序，与勾选顺序无关。
                  </p>
                </div>
              </div>
              <dl className="role-map">
                {RESOLUTION_ROWS.map((row) => {
                  const chain = resolution[row.key]
                  return (
                    <div className="role-map__row" key={row.key}>
                      <dt className="role-map__role">{row.label}</dt>
                      <dd className="role-map__detail">
                        <div className="role-map__chain" aria-label={`${row.label}顺序`}>
                          {chain.length === 0 ? (
                            <span className="role-map__empty">未指定</span>
                          ) : chain.map((id, index) => (
                            <span className="role-map__item" key={id}>
                              {index > 0 && <span className="role-map__arrow" aria-hidden="true">→</span>}
                              <span className="role-map__name">
                                {modelRef(models, id)}
                              </span>
                            </span>
                          ))}
                        </div>
                        <span className="role-map__rule">
                          {row.key === 'judge_candidates' && resolution.judge_target > 0
                            ? `全部参赛，每案取最先成功的至多 ${resolution.judge_target} 个`
                            : row.rule}
                        </span>
                      </dd>
                    </div>
                  )
                })}
              </dl>
            </section>
          )}

          <section className="settings-panel" aria-labelledby="model-instances-title">
            <div className="settings-panel__head">
              <div>
                <h2 id="model-instances-title" className="settings-panel__title">模型实例</h2>
                <p className="settings-panel__desc">
                  可修改项仅对之后新建的任务生效；密钥与接口地址只来自服务器模型配置文件。
                </p>
              </div>
            </div>

            <div className="model-list">
              {models.map((model, index) => {
                const editable = isEditable(model)
                const draft = drafts[model.id] ?? {
                  model: model.model,
                  thinking: model.thinking,
                  roles: canonicalRoles(model.roles),
                }
                const rowDirty = rowIsDirty(model, drafts[model.id])
                const modelChanged = editable && draft.model.trim() !== model.model.trim()
                return (
                  <article className={`model-item${editable ? '' : ' model-item--readonly'}`} key={model.id}>
                    <div className="model-item__id">
                      <span className="model-item__badge" aria-hidden="true">{badgeText(index)}</span>
                      <div className="model-item__heading">
                        <h3 className="model-item__name">模型 {index + 1}</h3>
                      </div>
                      <span className={`model-item__status model-item__status--${editable ? 'ok' : 'muted'}`}>
                        {STATUS_LABELS[model.status] || '状态未知'}
                      </span>
                    </div>

                    {editable ? (
                      <div className="model-item__body">
                        <div className="model-item__field">
                          <label className="field-label" htmlFor={`model-input-${model.id}`}>模型名</label>
                          <input
                            id={`model-input-${model.id}`}
                            className="field-input"
                            value={draft.model}
                            maxLength={200}
                            spellCheck={false}
                            autoComplete="off"
                            aria-describedby={modelChanged ? `model-input-${model.id}-hint` : undefined}
                            onChange={(event) => updateField(model.id, event.target.value)}
                          />
                          {modelChanged && (
                            <span id={`model-input-${model.id}-hint`} className="field-hint">
                              保存后生效：{draft.model.trim() || '（空）'}
                            </span>
                          )}
                        </div>

                        <div className="model-item__field">
                          <span className="field-label">思考模式</span>
                          {model.thinking_supported ? (
                            <label className="switch-line" htmlFor={`thinking-${model.id}`}>
                              <input
                                id={`thinking-${model.id}`}
                                type="checkbox"
                                checked={draft.thinking}
                                onChange={(event) => updateThinking(model.id, event.target.checked)}
                              />
                              <span>{draft.thinking ? '开启' : '关闭'}</span>
                            </label>
                          ) : (
                            <span className="field-hint">该实例不支持思考模式</span>
                          )}
                        </div>

                        <div className="model-item__field model-item__field--roles">
                          <span className="field-label">担任角色</span>
                          <div className="role-options" role="group" aria-label={`模型 ${index + 1} 角色`}>
                            {ROLE_OPTIONS.map((option) => {
                              const checked = draft.roles.includes(option.key)
                              return (
                                <label
                                  key={option.key}
                                  className={`role-option${checked ? ' role-option--checked' : ''}`}
                                  title={option.hint}
                                >
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={(event) => toggleRole(model.id, option.key, event.target.checked)}
                                  />
                                  <span>{option.label}</span>
                                </label>
                              )
                            })}
                          </div>
                          <span className="field-hint">
                            裁判：多选参赛；其余角色：按实例顺序回退，失败换下一个
                          </span>
                        </div>

                        <div className="model-item__actions">
                          <button
                            type="button"
                            className="btn btn--secondary btn--compact"
                            disabled={!rowDirty || saving}
                            onClick={() => resetOne(model)}
                          >
                            撤销此实例
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="model-item__readonly">
                        <span className="field-hint">模型名：{model.model || '未配置'}</span>
                        <span className="field-hint">思考模式：{model.thinking_supported ? (model.thinking ? '开启' : '关闭') : '不支持'}</span>
                        <span className="field-hint">
                          角色：{canonicalRoles(model.roles).map(roleLabel).join('、') || '无'}
                        </span>
                      </div>
                    )}
                  </article>
                )
              })}
            </div>

            <div className="settings-note">
              <Info size={15} aria-hidden="true" />
              <span>
                设置保存在服务器输出目录，仅记录模型名、思考模式与角色，不修改密钥、接口地址或实例注册。
                角色变更与新模型名均只影响之后新建并启动的任务；排队中或中断恢复时需按旧配置重建的任务可能失败。
              </span>
            </div>

            {notice && (
              <div className="settings-message settings-message--ok" role="status">
                <CheckCircle2 size={15} aria-hidden="true" />
                {notice}
              </div>
            )}
            {error && (
              <div className="settings-message settings-message--error" role="alert">
                <AlertCircle size={15} aria-hidden="true" />
                {error}
              </div>
            )}

            <div className="settings-actions">
              <button
                className="btn btn--secondary"
                onClick={handleReset}
                disabled={!dirty || saving}
              >
                撤销修改
              </button>
              <button
                className="btn btn--primary"
                onClick={() => void handleSave()}
                disabled={!dirty || saving}
              >
                {saving ? '保存中…' : '保存设置'}
              </button>
            </div>
          </section>
        </>
      )}
    </div>
  )
}
