import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, Info, SlidersHorizontal } from 'lucide-react'
import { ApiError, getModelSettingsV4, updateModelSettingsV4 } from '../api'
import type { V4DynamicModelUpdate, V4ModelOption, V4ModelSettings } from '../types'
import '../styles/settings-runtime.css'

interface ModelDraft {
  model: string
  thinking: boolean
}

const ROLE_LABELS: Record<string, string> = {
  judge: '裁判',
  reviewer: '评审',
  re_review: '低星复查',
  narrator: '叙述',
}

const STATUS_LABELS: Record<string, string> = {
  available: '可修改',
  unconfigured: '未配置',
  disabled: '已禁用',
}

class SettingsFormatError extends Error {}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isModelOption(value: unknown): value is V4ModelOption {
  if (!isRecord(value)) return false
  if (typeof value.id !== 'string' || !value.id || typeof value.display_name !== 'string') return false
  if (typeof value.model !== 'string' || typeof value.default_model !== 'string') return false
  if (!Array.isArray(value.roles) || !value.roles.every((role) => typeof role === 'string')) return false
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

/** 新后端必须返回形状正确的 models 数组；缺失/null 才是旧后端只读兼容。 */
function validateSettings(data: unknown): V4ModelSettings {
  if (!isRecord(data) || typeof data.customized !== 'boolean') throw new SettingsFormatError('settings')
  if (data.models === undefined || data.models === null) {
    return data as unknown as V4ModelSettings
  }
  if (!Array.isArray(data.models)) throw new SettingsFormatError('settings')
  if (!data.models.every(isModelOption)) throw new SettingsFormatError('settings')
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

function baselineDrafts(settings: V4ModelSettings): Record<string, ModelDraft> {
  const next: Record<string, ModelDraft> = {}
  for (const model of settings.models ?? []) {
    next[model.id] = { model: model.model, thinking: model.thinking }
  }
  return next
}

function rowIsDirty(model: V4ModelOption, draft: ModelDraft | undefined): boolean {
  if (!isEditable(model) || !draft) return false
  return (
    draft.model.trim() !== model.model.trim()
    || (model.thinking_supported && draft.thinking !== model.thinking)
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
        ? '保存内容未通过校验，请检查模型名称与实例是否支持思考模式。'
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

function badgeText(model: V4ModelOption): string {
  const name = model.display_name.trim() || model.id
  return Array.from(name).slice(0, 2).join('').toUpperCase()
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

  function resetOne(model: V4ModelOption) {
    if (!isEditable(model)) return
    setDrafts((current) => ({
      ...current,
      [model.id]: { model: model.model, thinking: model.thinking },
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
      const patch: { model?: string; thinking?: boolean } = {}
      const modelChanged = trimmed !== model.model.trim()
      const thinkingChanged = model.thinking_supported && draft.thinking !== model.thinking
      if (!modelChanged && !thinkingChanged) continue
      if (!trimmed) {
        setNotice('')
        setError(`「${model.display_name || model.id}」的模型名称不能为空。`)
        return
      }
      if (modelChanged) patch.model = trimmed
      if (thinkingChanged) patch.thinking = draft.thinking
      updates[model.id] = patch
      submitted[model.id] = { model: draft.model, thinking: draft.thinking }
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
          next[model.id] = merged
        }
        return next
      })
      setNotice(
        '已保存。仅之后新建并启动的任务使用新设置；运行中、已完成和历史任务不会热更新。'
        + '排队中或恢复时需按旧配置重建的任务可能失败。',
      )
    } catch (e) {
      if (mountedRef.current && requestSeqRef.current === seq) setError(settingsError(e, 'save'))
    } finally {
      if (mountedRef.current && requestSeqRef.current === seq) {
        savingRef.current = false
        setSaving(false)
      }
    }
  }

  return (
    <div className="landing">
      <div className="landing-hero">
        <h1 className="landing-hero__title">模型设置</h1>
        <p className="landing-hero__subtitle">
          查看已声明的模型实例，并修改模型名称与受支持的思考模式。保存仅影响之后新建并启动的任务。
        </p>
      </div>

      <section className="settings-card">
        <header className="settings-card__header">
          <div className="settings-card__icon">
            <SlidersHorizontal size={22} />
          </div>
          <div className="settings-card__heading">
            <div className="settings-card__title-row">
              <h2 className="settings-card__title">分析模型</h2>
              {saved && (
                <span className={`settings-card__badge ${saved.customized ? 'settings-card__badge--custom' : ''}`}>
                  {saved.customized ? '已自定义' : '部署默认'}
                </span>
              )}
            </div>
            <p className="settings-card__subtitle">
              以下为服务端实际声明的模型实例；只可调整可用实例的模型标识与受支持的思考模式。
            </p>
          </div>
          {saved?.customized && saved.updated_at && (
            <div className="settings-card__updated">
              上次保存
              <br />
              {formatTime(saved.updated_at)}
            </div>
          )}
        </header>

        <div className="settings-card__body">
          {loading && <div className="settings-state">正在加载当前配置…</div>}

          {!loading && !saved && (
            <div className="settings-state settings-state--error">
              <span>{error || '模型设置加载失败，请重试。'}</span>
              <button className="btn btn--secondary" onClick={() => void loadSettings()}>重新加载</button>
            </div>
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
              <div className="model-fields">
                {models.map((model, index) => {
                  const editable = isEditable(model)
                  const draft = drafts[model.id] ?? { model: model.model, thinking: model.thinking }
                  const tones = ['blue', 'violet', 'amber'] as const
                  const tone = tones[index % tones.length]
                  const roles = model.roles
                    .map((role) => ROLE_LABELS[role])
                    .filter((role): role is string => Boolean(role))
                  const rowDirty = rowIsDirty(model, drafts[model.id])
                  const inputId = `runtime-model-${index}`
                  const thinkingId = `runtime-thinking-${index}`
                  return (
                    <div className="model-field settings-runtime__row" key={model.id}>
                      <span className={`model-field__badge model-field__badge--${tone}`} aria-hidden="true">
                        {badgeText(model)}
                      </span>
                      <div className="model-field__info">
                        <div className="model-field__name settings-runtime__name">
                          <span>{model.display_name || model.id}</span>
                          {roles.map((role) => <span className="model-field__role" key={role}>{role}</span>)}
                        </div>
                        <span className="model-field__desc settings-runtime__id">实例：{model.id}</span>
                        <span className={`model-field__desc settings-runtime__status settings-runtime__status--${editable ? 'available' : 'readonly'}`}>
                          {STATUS_LABELS[model.status] || '状态不可识别'}
                          {editable ? ' · 可在下方修改' : ' · 只读，不可在此修改'}
                        </span>
                      </div>
                      <div className="model-field__control settings-runtime__control">
                        {editable ? (
                          <>
                            <label className="settings-runtime__label" htmlFor={inputId}>模型标识</label>
                            <input
                              id={inputId}
                              className="model-field__input"
                              value={draft.model}
                              maxLength={200}
                              spellCheck={false}
                              autoComplete="off"
                              aria-describedby={`${inputId}-hint`}
                              onChange={(event) => updateField(model.id, event.target.value)}
                            />
                            <span id={`${inputId}-hint`} className="settings-runtime__hint">
                              {draft.model.trim() !== model.model.trim()
                                ? `保存前生效值：${model.model}`
                                : '当前生效的模型标识'}
                            </span>
                            {model.thinking_supported ? (
                              <div className="settings-runtime__actions">
                                <label className="model-thinking" htmlFor={thinkingId}>
                                  <input
                                    id={thinkingId}
                                    type="checkbox"
                                    checked={draft.thinking}
                                    onChange={(event) => updateThinking(model.id, event.target.checked)}
                                  />
                                  <span className="model-thinking__label">思考模式</span>
                                  <span className={`model-thinking__state ${draft.thinking ? 'model-thinking__state--on' : 'model-thinking__state--off'}`}>
                                    {draft.thinking ? '开启' : '关闭'}
                                  </span>
                                </label>
                                <button
                                  type="button"
                                  className="btn btn--secondary settings-runtime__reset"
                                  disabled={!rowDirty || saving}
                                  onClick={() => resetOne(model)}
                                >
                                  撤销此实例
                                </button>
                              </div>
                            ) : (
                              <div className="settings-runtime__actions">
                                <span className="settings-runtime__hint">该实例不支持思考模式。</span>
                                <button
                                  type="button"
                                  className="btn btn--secondary settings-runtime__reset"
                                  disabled={!rowDirty || saving}
                                  onClick={() => resetOne(model)}
                                >
                                  撤销此实例
                                </button>
                              </div>
                            )}
                          </>
                        ) : (
                          <>
                            <span className="settings-runtime__label">当前模型标识</span>
                            <span className="settings-runtime__value">{model.model || '未配置模型标识'}</span>
                            <span className="settings-runtime__hint">
                              {model.thinking_supported ? `思考模式：${model.thinking ? '开启' : '关闭'}（只读）` : '该实例不支持思考模式。'}
                            </span>
                          </>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>

              <div className="settings-card__hint">
                <Info size={15} />
                <span>
                  设置保存在服务器输出目录，仅记录模型标识与受支持的思考模式。保存不会重启服务，也不会修改密钥、端点或实例注册。
                  <br />
                  只影响之后新建并启动的任务快照；运行中、已完成和历史任务保持原配置。排队中或中断恢复时需按旧配置重建的任务可能失败。
                </span>
              </div>

              {notice && (
                <div className="settings-card__notice settings-card__notice--success" role="status">
                  <CheckCircle2 size={15} />
                  {notice}
                </div>
              )}
              {error && (
                <div className="settings-card__notice settings-card__notice--error" role="alert">
                  <AlertCircle size={15} />
                  {error}
                </div>
              )}

              <div className="settings-card__footer">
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
            </>
          )}
        </div>
      </section>
    </div>
  )
}
