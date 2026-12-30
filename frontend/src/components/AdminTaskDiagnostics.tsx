import { useEffect, useRef, useState, type FormEvent } from 'react'
import { RefreshCw, ShieldCheck } from 'lucide-react'
import {
  AdminDiagnosticsError,
  adminDiagnosticsErrorMessage,
  getAdminTaskDiagnostics,
  queryAdminTaskRequirements,
  type AdminCoverage,
  type AdminOverviewEnvelope,
  type AdminRequirementEnvelope,
  type AdminRequirementQuery,
  type AdminRoleDiagnostics,
  type AdminRoleName,
} from '../api/diagnostics'
import '../styles/admin-diagnostics.css'

interface Props {
  jobId: string
  /** inline：主结果页折叠区；dialog：历史页弹层内打开，挂载即加载且不渲染自身入口。 */
  variant?: 'inline' | 'dialog'
}

type LoadState = 'idle' | 'loading' | 'ready' | 'error'
interface FilterDraft {
  modelId: string
  causeCode: string
  query: string
}

const EMPTY_DRAFT: FilterDraft = { modelId: '', causeCode: '', query: '' }
const EMPTY_QUERY: AdminRequirementQuery = { page: 1, pageSize: 50 }

const ROLE_LABELS: Record<AdminRoleName, string> = {
  judge: '裁判',
  reviewer: '评审',
  re_review: '低星复查',
  narrator: '叙述',
}

const ROLE_DESCRIPTIONS: Record<AdminRoleName, string> = {
  judge: '独立裁判的实际调用、恢复与失败观测',
  reviewer: '多模型评审的来源与共识结果',
  re_review: '低星或特定结果触发后的复查记录',
  narrator: '分析说明的来源与生成记录',
}

const EXECUTED_LABELS: Record<'true' | 'false' | 'null', string> = {
  true: '已执行',
  false: '未执行',
  null: '执行情况未记录',
}

const STATUS_LABELS: Record<string, string> = {
  succeeded: '调用成功',
  restored: '恢复复用',
  completed: '已完成',
  cache: '缓存复用',
  mock: '模拟（非真实调用）',
  failed: '调用失败',
  fallback: '规则/模板回退',
  conservative: '保守处理',
  skipped: '已跳过',
  not_invoked: '未调用',
  returned: '返回模型标识',
  configured: '配置模型',
  unknown: '状态未记录',
}

const CAUSE_LABELS: Record<string, string> = {
  adopted: '已有实际采用模型',
  authentication: '身份认证未通过',
  configuration: '配置不可用（含鉴权）',
  timeout: '调用超时',
  rate_limit: '触发限流',
  server: '服务端错误',
  transport: '网络传输失败',
  invalid_output: '输出格式无效',
  incomplete: '返回内容不完整',
  early_stop: '达到采用目标后未继续',
  budget: '达到预算上限',
  cancelled: '已终止',
  grace_expired: '宽限等待到期',
  late_background: '后台完成较晚，未被采用',
  invoked_not_adopted: '已返回，但未被采用',
  restored_details_unavailable: '恢复记录未保留逐次详情',
  unknown: '原因未记录',
}

const CAUSE_OPTIONS = [
  'adopted', 'authentication', 'configuration', 'timeout', 'rate_limit', 'server', 'transport',
  'invalid_output', 'incomplete', 'early_stop', 'budget', 'cancelled', 'grace_expired',
  'late_background', 'invoked_not_adopted', 'restored_details_unavailable', 'unknown',
] as const

const TOP_FIELDS: Record<AdminRoleName, [string, string][]> = {
  judge: [
    ['requirements_total', '需求总数'],
    ['with_adopted', '有实际采用模型的需求'],
    ['without_adopted', '无实际采用模型的需求'],
    ['unknown_adoption', '采用情况未记录的需求'],
    ['restored_cases', '恢复复用的需求'],
  ],
  reviewer: [
    ['requirements_total', '需求总数'],
    ['failed_role_attempts', '本角色失败调用尝试'],
  ],
  re_review: [
    ['attempted_cases', '尝试复查的需求'],
    ['updated_cases', '已更新判定的需求'],
    ['updated_judges', '已更新的裁判判定'],
    ['skipped_zero_judge_cases', '因无裁判成功结果跳过的需求'],
  ],
  narrator: [
    ['entries_total', '分析说明条目总数'],
    ['failed_role_attempts', '本角色失败调用尝试'],
  ],
}

const SOURCE_FIELDS: [string, string][] = [
  ['fresh', '新生成'],
  ['llm', '模型生成'],
  ['cache', '缓存复用'],
  ['fallback', '规则/模板回退'],
  ['conservative', '保守处理'],
  ['mock', '模拟（非真实调用）'],
  ['failed', '调用失败'],
  ['unknown', '来源未记录'],
]

const K_FIELDS: [string, string][] = [
  ['0', 'K=0（无成功裁判）'],
  ['1', 'K=1'],
  ['2', 'K=2'],
  ['3', 'K=3'],
]

function statusLabel(code: string): string {
  return STATUS_LABELS[code] ?? '未识别状态'
}

function causeLabel(code: string): string {
  return CAUSE_LABELS[code] ?? '未识别原因'
}

function asDiagnosticError(error: unknown): AdminDiagnosticsError {
  return error instanceof AdminDiagnosticsError
    ? error
    : new AdminDiagnosticsError('server', true)
}

function CoverageView({ role, coverage }: { role: AdminRoleName; coverage: AdminCoverage }) {
  const own = (key: string) => Object.prototype.hasOwnProperty.call(coverage, key)
  const topValues = TOP_FIELDS[role].filter(([key]) => own(key) && typeof coverage[key] === 'number')
  const sources = coverage.sources
  const sourceValues = typeof sources === 'object'
    ? SOURCE_FIELDS.filter(([key]) => Object.prototype.hasOwnProperty.call(sources, key))
    : []
  const kDistribution = coverage.k_distribution
  const kValues = typeof kDistribution === 'object'
    ? K_FIELDS.filter(([key]) => Object.prototype.hasOwnProperty.call(kDistribution, key))
    : []
  if (topValues.length === 0 && sourceValues.length === 0 && kValues.length === 0) {
    return <p className="adm-diag__muted">该角色暂无可展示的覆盖记录。</p>
  }
  return (
    <div className="adm-cov">
      {topValues.length > 0 && (
        <dl className="adm-cov__grid">
          {topValues.map(([key, label]) => (
            <div className="adm-cov__item" key={key}>
              <dt>{label}</dt>
              <dd>{coverage[key] as number}</dd>
            </div>
          ))}
        </dl>
      )}
      {typeof sources === 'object' && sourceValues.length > 0 && (
        <div className="adm-cov__block">
          <div className="adm-cov__block-title">来源记录</div>
          <dl className="adm-cov__pairs">
            {sourceValues.map(([key, label]) => (
              <div className="adm-cov__pair" key={key}>
                <dt>{label}</dt>
                <dd>{sources[key]}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
      {typeof kDistribution === 'object' && kValues.length > 0 && (
        <div className="adm-cov__block">
          <div className="adm-cov__block-title">成功裁判数量分布</div>
          <dl className="adm-cov__pairs">
            {kValues.map(([key, label]) => (
              <div className="adm-cov__pair" key={key}>
                <dt>{label}</dt>
                <dd>{kDistribution[key]}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </div>
  )
}

function RoleCard({ role }: { role: AdminRoleDiagnostics }) {
  const executedKey = String(role.executed) as 'true' | 'false' | 'null'
  return (
    <article className="adm-role" aria-labelledby={`adm-role-${role.role}`}>
      <header className="adm-role__head">
        <div>
          <h3 id={`adm-role-${role.role}`}>{ROLE_LABELS[role.role]}</h3>
          <p>{ROLE_DESCRIPTIONS[role.role]}</p>
        </div>
        <span className={`adm-role__exec adm-role__exec--${executedKey}`}>{EXECUTED_LABELS[executedKey]}</span>
      </header>
      <div className="adm-cov-wrap">
        <div className="adm-role__label">覆盖记录</div>
        <CoverageView role={role.role} coverage={role.coverage} />
      </div>
      <div className="adm-role__label">逐实例观测</div>
      {role.models.length > 0 ? (
        <div className="adm-table-wrap" tabIndex={0} aria-label={`${ROLE_LABELS[role.role]}逐实例观测表`}>
          <table className="adm-table">
            <thead>
              <tr>
                <th scope="col">实例</th>
                <th scope="col">配置模型</th>
                <th scope="col">返回模型</th>
                <th scope="col">状态</th>
                <th scope="col">记录数</th>
              </tr>
            </thead>
            <tbody>
              {role.models.map((model, index) => (
                <tr key={`${model.instance_id}-${model.status_code}-${index}`}>
                  <td>
                    <span className="adm-ident adm-ident--strong">{model.display_name}</span>
                    <span className="adm-ident adm-ident--sub">{model.instance_id}</span>
                  </td>
                  <td>{model.configured_model === null
                    ? <span className="adm-diag__muted">未记录</span>
                    : <span className="adm-ident">{model.configured_model}</span>}</td>
                  <td>{model.returned_models.length === 0
                    ? <span className="adm-diag__muted">未记录</span>
                    : model.returned_models.map((name, nameIndex) => (
                        <span className="adm-ident" key={`${name}-${nameIndex}`}>{name}</span>
                      ))}</td>
                  <td>{statusLabel(model.status_code)}</td>
                  <td className="adm-table__number">{model.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="adm-diag__muted">暂无逐实例观测记录；这不代表该角色执行成功或失败。</p>
      )}
    </article>
  )
}

export default function AdminTaskDiagnostics({ jobId, variant = 'inline' }: Props) {
  const isDialog = variant === 'dialog'
  const [open, setOpen] = useState(isDialog)
  const [overviewState, setOverviewState] = useState<LoadState>('idle')
  const [overview, setOverview] = useState<AdminOverviewEnvelope | null>(null)
  const [overviewError, setOverviewError] = useState<AdminDiagnosticsError | null>(null)

  const [detailOpen, setDetailOpen] = useState(false)
  const [detailState, setDetailState] = useState<LoadState>('idle')
  const [detail, setDetail] = useState<AdminRequirementEnvelope | null>(null)
  const [detailError, setDetailError] = useState<AdminDiagnosticsError | null>(null)
  const [drafts, setDrafts] = useState<FilterDraft>(EMPTY_DRAFT)
  const [applied, setApplied] = useState<AdminRequirementQuery>(EMPTY_QUERY)

  const overviewAbortRef = useRef<AbortController | null>(null)
  const detailAbortRef = useRef<AbortController | null>(null)
  const overviewSeqRef = useRef(0)
  const detailSeqRef = useRef(0)
  const overviewPanelRef = useRef<HTMLDivElement | null>(null)
  const detailResultRef = useRef<HTMLDivElement | null>(null)
  const restoreOverviewFocusRef = useRef(false)
  const restoreDetailFocusRef = useRef(false)

  function cancelDetail() {
    detailAbortRef.current?.abort()
    detailAbortRef.current = null
    detailSeqRef.current += 1
  }

  function resetDetail() {
    cancelDetail()
    restoreDetailFocusRef.current = false
    setDetailOpen(false)
    setDetailState('idle')
    setDetail(null)
    setDetailError(null)
    setDrafts(EMPTY_DRAFT)
    setApplied(EMPTY_QUERY)
  }

  function resetAll(nextOpen = false) {
    overviewAbortRef.current?.abort()
    overviewAbortRef.current = null
    overviewSeqRef.current += 1
    restoreOverviewFocusRef.current = false
    setOpen(nextOpen)
    setOverviewState('idle')
    setOverview(null)
    setOverviewError(null)
    resetDetail()
  }

  useEffect(() => {
    // 主结果页初始收起时不发请求；历史页弹层已由管理员显式打开，挂载后直接加载概览。
    resetAll(isDialog)
    if (isDialog) void loadOverview()
    return () => {
      overviewAbortRef.current?.abort()
      detailAbortRef.current?.abort()
      overviewSeqRef.current += 1
      detailSeqRef.current += 1
    }
    // 换到另一任务时撤销旧诊断请求和已展开内容。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, isDialog])

  useEffect(() => {
    if (!open || !restoreOverviewFocusRef.current) return
    if (overviewState !== 'ready' && overviewState !== 'error') return
    restoreOverviewFocusRef.current = false
    overviewPanelRef.current?.focus()
  }, [open, overviewState])

  useEffect(() => {
    if (!detailOpen || !restoreDetailFocusRef.current) return
    if (detailState !== 'ready' && detailState !== 'error') return
    restoreDetailFocusRef.current = false
    detailResultRef.current?.focus()
  }, [detailOpen, detailState])

  async function loadOverview(restoreFocus = false) {
    const controller = new AbortController()
    overviewAbortRef.current?.abort()
    overviewAbortRef.current = controller
    const seq = ++overviewSeqRef.current
    restoreOverviewFocusRef.current = restoreFocus
    setOverviewState('loading')
    setOverview(null)
    setOverviewError(null)
    try {
      const data = await getAdminTaskDiagnostics(jobId, controller.signal)
      if (controller.signal.aborted || seq !== overviewSeqRef.current) return
      setOverview(data)
      setOverviewState('ready')
    } catch (error) {
      if (controller.signal.aborted || seq !== overviewSeqRef.current) return
      setOverviewError(asDiagnosticError(error))
      setOverviewState('error')
    }
  }

  function handleOpen() {
    resetDetail()
    setOpen(true)
    void loadOverview()
  }

  function handleClose() {
    resetAll()
  }

  async function runDetail(query: AdminRequirementQuery, restoreFocus: boolean) {
    const controller = new AbortController()
    detailAbortRef.current?.abort()
    detailAbortRef.current = controller
    const seq = ++detailSeqRef.current
    restoreDetailFocusRef.current = restoreFocus
    setApplied(query)
    setDetailState('loading')
    setDetail(null)
    setDetailError(null)
    try {
      const data = await queryAdminTaskRequirements(jobId, query, controller.signal)
      if (controller.signal.aborted || seq !== detailSeqRef.current) return
      setDetail(data)
      setDetailState('ready')
    } catch (error) {
      if (controller.signal.aborted || seq !== detailSeqRef.current) return
      setDetailError(asDiagnosticError(error))
      setDetailState('error')
    }
  }

  function openDetail() {
    if (overviewState !== 'ready' || !overview?.available) return
    setDetailOpen(true)
    void runDetail(EMPTY_QUERY, false)
  }

  function closeDetail() {
    resetDetail()
  }

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (detailState === 'loading') return
    const modelId = drafts.modelId.trim()
    const query = drafts.query.trim()
    void runDetail({
      page: 1,
      pageSize: 50,
      ...(modelId ? { modelId } : {}),
      ...(drafts.causeCode ? { causeCode: drafts.causeCode } : {}),
      ...(query ? { query } : {}),
    }, true)
  }

  function clearFilters() {
    if (detailState === 'loading') return
    setDrafts(EMPTY_DRAFT)
    void runDetail(EMPTY_QUERY, true)
  }

  function goToPage(page: number) {
    if (detailState === 'loading') return
    void runDetail({ ...applied, page }, true)
  }

  const roles = overview?.available ? overview.overview?.roles ?? [] : []
  const observedIds = Array.from(new Set(roles.flatMap((role) => role.models.map((model) => model.instance_id))))
  const total = detail?.total ?? 0
  const totalPages = Math.max(1, Math.ceil(total / (detail?.page_size ?? 50)))

  return (
    <section
      className={`adm-diag${isDialog ? ' adm-diag--dialog' : ''}`}
      aria-labelledby={isDialog ? undefined : 'adm-diag-title'}
    >
      {!isDialog && (
        <div className="adm-diag__launcher">
          <div>
            <h2 id="adm-diag-title">管理员模型诊断</h2>
            <p>按需查看任务级角色观测与逐需求采用情况。此区域仅管理员可见，不改变上方普通结果与下载。</p>
          </div>
          <button
            type="button"
            className="btn btn--secondary"
            aria-expanded={open}
            aria-controls="adm-diag-panel"
            onClick={open ? handleClose : handleOpen}
          >
            <ShieldCheck size={16} aria-hidden="true" />
            {open ? '收起管理员诊断' : '查看管理员模型诊断'}
          </button>
        </div>
      )}

      {open && (
        <div
          id="adm-diag-panel"
          className="adm-diag__panel"
          ref={overviewPanelRef}
          role="region"
          aria-label="管理员模型诊断结果"
          tabIndex={-1}
        >
          <p className="adm-diag__explain">
            各角色按自身口径记录调用、恢复、回退与采用情况。不同阶段不能相加为调用次数，实例记录也不是投票数；
            “未记录”不等于零，模拟不代表真实调用。
          </p>

          {overviewState === 'loading' && (
            <div className="adm-diag__state" role="status">正在加载管理员诊断…</div>
          )}

          {overviewState === 'error' && overviewError && (
            <div className="adm-diag__error" role="alert">
              <span>{adminDiagnosticsErrorMessage(overviewError)}</span>
              {overviewError.retryable && (
                <button type="button" className="btn btn--secondary" onClick={() => void loadOverview(true)}>
                  <RefreshCw size={14} aria-hidden="true" /> 重试诊断
                </button>
              )}
            </div>
          )}

          {overviewState === 'ready' && overview && !overview.available && (
            <div className="adm-diag__unavailable" role="status">
              {overview.reason_code === 'not_complete'
                ? '任务尚未完成，暂无最终模型诊断。'
                : '任务未保留模型诊断记录，无法展示角色或逐需求诊断。'}
            </div>
          )}

          {overviewState === 'ready' && overview?.available && (
            <>
              <div className="adm-diag__roles">
                {roles.map((role) => <RoleCard key={role.role} role={role} />)}
              </div>

              <div className="adm-detail">
                <div className="adm-detail__launcher">
                  <div>
                    <h3>逐需求采用与候选诊断</h3>
                    <p>查看每项需求实际采用的模型，以及未采用候选的状态与原因。</p>
                  </div>
                  <button
                    type="button"
                    className="btn btn--secondary"
                    aria-expanded={detailOpen}
                    aria-controls="adm-detail-panel"
                    onClick={detailOpen ? closeDetail : openDetail}
                  >
                    {detailOpen ? '收起逐需求诊断' : '查看逐需求采用与候选诊断'}
                  </button>
                </div>

                {detailOpen && (
                  <div id="adm-detail-panel" className="adm-detail__panel">
                    <form className="adm-filters" onSubmit={applyFilters}>
                      <label className="adm-filter">
                        <span>模型实例</span>
                        <input
                          type="text"
                          list="adm-observed-model-ids"
                          value={drafts.modelId}
                          maxLength={200}
                          placeholder="完整实例 ID"
                          autoComplete="off"
                          spellCheck={false}
                          disabled={detailState === 'loading'}
                          onChange={(event) => setDrafts((current) => ({ ...current, modelId: event.target.value }))}
                        />
                      </label>
                      <datalist id="adm-observed-model-ids">
                        {observedIds.map((id) => <option value={id} key={id} />)}
                      </datalist>
                      <label className="adm-filter">
                        <span>候选原因</span>
                        <select
                          value={drafts.causeCode}
                          disabled={detailState === 'loading'}
                          onChange={(event) => setDrafts((current) => ({ ...current, causeCode: event.target.value }))}
                        >
                          <option value="">全部原因</option>
                          {CAUSE_OPTIONS.map((code) => <option value={code} key={code}>{causeLabel(code)}</option>)}
                        </select>
                      </label>
                      <label className="adm-filter adm-filter--query">
                        <span>需求检索</span>
                        <input
                          type="search"
                          value={drafts.query}
                          maxLength={200}
                          placeholder="规范需求编号或内部 case ID"
                          autoComplete="off"
                          spellCheck={false}
                          disabled={detailState === 'loading'}
                          onChange={(event) => setDrafts((current) => ({ ...current, query: event.target.value }))}
                        />
                      </label>
                      <div className="adm-filters__actions">
                        <button type="submit" className="btn btn--primary" disabled={detailState === 'loading'}>应用筛选</button>
                        <button type="button" className="btn btn--secondary" disabled={detailState === 'loading'} onClick={clearFilters}>清空条件</button>
                      </div>
                    </form>

                    <div
                      ref={detailResultRef}
                      className="adm-detail__results"
                      role="region"
                      aria-label="逐需求诊断结果"
                      tabIndex={-1}
                    >
                      {detailState === 'loading' && (
                        <div className="adm-diag__state" role="status">正在加载逐需求诊断…</div>
                      )}
                      {detailState === 'error' && detailError && (
                        <div className="adm-diag__error" role="alert">
                          <span>{adminDiagnosticsErrorMessage(detailError)}</span>
                          {detailError.retryable && (
                            <button type="button" className="btn btn--secondary" onClick={() => void runDetail(applied, true)}>
                              <RefreshCw size={14} aria-hidden="true" /> 重试加载
                            </button>
                          )}
                        </div>
                      )}
                      {detailState === 'ready' && detail && !detail.available && (
                        <div className="adm-diag__unavailable" role="status">
                          {detail.reason_code === 'not_complete'
                            ? '任务尚未完成，暂无逐需求诊断。'
                            : '任务未保留逐需求诊断记录，无法展示采用与候选明细。'}
                        </div>
                      )}
                      {detailState === 'ready' && detail?.available && (
                        <>
                          {detail.items.length === 0 ? (
                            <div className="adm-diag__empty">没有符合当前条件的逐需求记录。</div>
                          ) : (
                            <div className="adm-table-wrap" tabIndex={0} aria-label="逐需求采用与候选诊断表">
                              <table className="adm-table adm-table--requirements">
                                <thead>
                                  <tr>
                                    <th scope="col">需求</th>
                                    <th scope="col">实际采用模型</th>
                                    <th scope="col">其他候选与状态</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {detail.items.map((item) => (
                                    <tr key={item.case_id}>
                                      <td>
                                        <span className="adm-ident adm-ident--strong">{item.requirement_id}</span>
                                        <span className="adm-ident adm-ident--sub">case：{item.case_id}</span>
                                      </td>
                                      <td>
                                        {item.adopted.length === 0 ? (
                                          <span className="adm-diag__muted">无实际采用模型（保守处理）</span>
                                        ) : (
                                          <div className="adm-candidates">
                                            {item.adopted.map((model, index) => (
                                              <div className="adm-candidate" key={`${model.instance_id}-${index}`}>
                                                <span className="adm-ident adm-ident--strong">{model.display_name}</span>
                                                <span className="adm-ident adm-ident--sub">{model.instance_id}</span>
                                              </div>
                                            ))}
                                          </div>
                                        )}
                                      </td>
                                      <td>
                                        {item.others.length === 0 ? (
                                          <span className="adm-diag__muted">无其他候选记录</span>
                                        ) : (
                                          <div className="adm-candidates">
                                            {item.others.map((model, index) => (
                                              <div className="adm-candidate" key={`${model.instance_id}-${index}`}>
                                                <span className="adm-ident adm-ident--strong">{model.display_name}</span>
                                                <span className="adm-ident adm-ident--sub">{model.instance_id}</span>
                                                <span className="adm-candidate__reason">
                                                  状态：{statusLabel(model.status_code)} · 原因：{causeLabel(model.cause_code)}
                                                </span>
                                              </div>
                                            ))}
                                          </div>
                                        )}
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          )}
                          <div className="adm-pager">
                            <span>共 {detail.total} 项 · 第 {detail.page} / {totalPages} 页</span>
                            <div className="adm-pager__actions">
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={detail.page <= 1}
                                onClick={() => goToPage(detail.page - 1)}
                              >
                                上一页
                              </button>
                              <button
                                type="button"
                                className="btn btn--secondary"
                                disabled={detail.page >= totalPages}
                                onClick={() => goToPage(detail.page + 1)}
                              >
                                下一页
                              </button>
                            </div>
                          </div>
                        </>
                      )}
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </section>
  )
}
