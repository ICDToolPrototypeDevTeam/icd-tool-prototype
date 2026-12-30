import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ChevronDown,
  ClipboardList,
  FileJson,
  FileSpreadsheet,
  FileText,
  Paperclip,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  Trash2,
  type LucideIcon,
} from 'lucide-react'
import {
  ApiError,
  deleteHistoryV4,
  getAttachmentDownloadUrlV4,
  getDownloadUrlV4,
  getForwardDownloadUrlV4,
  getInputDownloadUrlV4,
  getJobLogDownloadUrlV4,
  getManifestDownloadUrlV4,
  getReverseMatchesViewUrlV4,
  listHistoryV4,
} from '../api'
import { useAuth } from '../auth/AuthContext'
import type { V4HistoryItem, V4HistoryOutputs } from '../types'
import { classifyCorrectnessResult } from '../utils/taskView'
import AdminHistoryDiagnosticsDialog from './AdminHistoryDiagnosticsDialog'
import '../styles/task-view.css'

const TASK_LABEL: Record<string, string> = {
  correctness: '正确性分析',
  completeness: '完整性分析',
}

const INPUT_KIND_LABEL: Record<string, string> = {
  hlr: 'HLR',
  publisher: '发布方',
  subscriber: '订阅方',
  traceability: '追溯表',
}

const STATUS_LABEL: Record<string, string> = {
  pending: '等待开始',
  running: '正在分析',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
  abandoned: '已放弃',
  canceled: '已终止',
  unknown: '记录缺失',
}

// 还在跑的任务不能删：目录仍会被写，后端也会 409。这里同步禁掉勾选框。
const UNDELETABLE = new Set(['pending', 'running'])

interface DownloadSpec {
  key: keyof V4HistoryOutputs
  label: string
  Icon: LucideIcon
  url: (jobId: string) => string
}

const REVERSE_DOWNLOADS: DownloadSpec[] = [
  {
    key: 'eoicd_xlsx',
    label: 'EoICD 条目化清单',
    Icon: FileSpreadsheet,
    url: (id) => getDownloadUrlV4(id, 'eoicd-xlsx'),
  },
  {
    key: 'consistency_deepseek_xlsx',
    label: '差异报告 (DeepSeek)',
    Icon: FileSpreadsheet,
    url: (id) => getDownloadUrlV4(id, 'consistency/deepseek'),
  },
  {
    key: 'consistency_minimax_xlsx',
    label: '差异报告 (MiniMax)',
    Icon: FileSpreadsheet,
    url: (id) => getDownloadUrlV4(id, 'consistency/minimax'),
  },
  {
    key: 'consistency_qwen_xlsx',
    label: '差异报告 (Qwen)',
    Icon: FileSpreadsheet,
    url: (id) => getDownloadUrlV4(id, 'consistency/qwen'),
  },
  {
    key: 'consensus_xlsx',
    label: '多模型差异报告',
    Icon: FileSpreadsheet,
    url: (id) => getDownloadUrlV4(id, 'consensus-xlsx'),
  },
  {
    key: 'analysis_xlsx',
    label: '不一致问题清单',
    Icon: FileSpreadsheet,
    url: (id) => getDownloadUrlV4(id, 'analysis-xlsx'),
  },
]

const FORWARD_DOWNLOADS: DownloadSpec[] = [
  {
    key: 'forward_xlsx',
    label: '正向完整性明细',
    Icon: FileSpreadsheet,
    url: (id) => getForwardDownloadUrlV4(id, 'forward-xlsx'),
  },
  {
    key: 'forward_docx',
    label: '正向完整性报告',
    Icon: ClipboardList,
    url: (id) => getForwardDownloadUrlV4(id, 'forward-docx'),
  },
]

/** 任务类型未知（上传失败留下的残留目录）时两类都列，实际只渲染存在的产物。 */
function downloadsFor(taskType: string): DownloadSpec[] {
  if (taskType === 'completeness') return FORWARD_DOWNLOADS
  if (taskType === 'correctness') return REVERSE_DOWNLOADS
  return [...REVERSE_DOWNLOADS, ...FORWARD_DOWNLOADS]
}

function formatTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { hour12: false })
}

function formatSize(bytes: number): string {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${unit === 0 || value >= 10 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`
}

interface FileMenuItem {
  key: number
  name: string
  size: number
  /** 文件类别（上传输入文件用；任务附件不传） */
  kind?: string
  href: string
}

/**
 * 历史结果的文件下载下拉菜单：一个按钮 + 下拉清单，按 index 定位文件。
 * 「上传文件」（输入文件）与「支撑材料」（任务附件）共用，两者均仅管理员可用。
 */
function FileDownloadMenu({
  label,
  Icon,
  items,
}: {
  label: string
  Icon: LucideIcon
  items: FileMenuItem[]
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    function onDocClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [open])

  return (
    <div className="history__attach" ref={ref}>
      <button
        type="button"
        className="history__download history__attach-toggle"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="menu"
      >
        <Icon size={14} />
        {label}
        <ChevronDown size={12} />
      </button>
      {open && (
        <div className="history__attach-menu" role="menu">
          {items.map((item) => (
            <a
              key={item.key}
              className="history__attach-item"
              href={item.href}
              download
              role="menuitem"
              title={`下载 ${item.name}`}
            >
              {item.kind && (
                <span className="history__attach-kind">{item.kind}</span>
              )}
              <span className="history__attach-name">{item.name}</span>
              <span className="history__attach-size">{formatSize(item.size)}</span>
            </a>
          ))}
        </div>
      )}
    </div>
  )
}

export default function HistoryList() {
  const { user } = useAuth()
  // 删除接口仅管理员可用；普通用户不渲染勾选与删除入口（后端仍会兜底 403）
  const isAdmin = user?.is_admin ?? false
  const [items, setItems] = useState<V4HistoryItem[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [confirming, setConfirming] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [diagnosticsTask, setDiagnosticsTask] = useState<{ jobId: string; taskLabel: string } | null>(null)
  const closeDiagnostics = useCallback(() => setDiagnosticsTask(null), [])

  function load() {
    setLoading(true)
    listHistoryV4()
      .then((all) => {
        setItems(all)
        setError('')
      })
      .catch(() => setError('历史结果加载失败，请重试'))
      .finally(() => setLoading(false))
  }

  useEffect(load, [])

  const deletable = items.filter((i) => !UNDELETABLE.has(i.status))
  const selectedItems = items.filter((i) => selected.has(i.job_id))
  const selectedBytes = selectedItems.reduce((sum, i) => sum + i.size_bytes, 0)
  const totalBytes = items.reduce((sum, i) => sum + i.size_bytes, 0)
  const allSelected = deletable.length > 0 && deletable.every((i) => selected.has(i.job_id))

  function toggle(jobId: string) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(jobId)) next.delete(jobId)
      else next.add(jobId)
      return next
    })
    setNotice('')
  }

  function toggleAll() {
    setSelected(allSelected ? new Set() : new Set(deletable.map((i) => i.job_id)))
    setNotice('')
  }

  async function handleDelete() {
    const ids = [...selected]
    if (ids.length === 0) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const res = await deleteHistoryV4(ids)
      const failed = res.failed.length
        ? `；${res.failed.length} 个删除失败：${res.failed.map((f) => f.error).join('、')}`
        : ''
      setNotice(`已删除 ${res.deleted.length} 项，释放 ${formatSize(res.total_freed_bytes)}${failed}`)
      setSelected(new Set())
      load()
    } catch (e) {
      // 409 = 批次里有任务正在跑（后端整批不删）：如实说明，别让用户以为已经删了
      setError(
        e instanceof ApiError && e.status === 409
          ? '选中的任务里有正在分析的任务，本次未删除任何内容'
          : '删除失败，请重试',
      )
    } finally {
      setConfirming(false)
      setBusy(false)
    }
  }

  return (
    <div className="history">
      <div className="history__header">
        <span className="history__title">历史结果（{items.length}）</span>
        <span className="history__hint">
          结果保存在服务器上，共占用 {formatSize(totalBytes)}；
          {isAdmin ? '可直接下载，也可删除以释放磁盘' : '可直接下载'}
        </span>
        <button className="btn btn--ghost" onClick={load} disabled={loading || busy}>
          <RefreshCw size={14} /> 刷新
        </button>
      </div>

      {isAdmin && items.length > 0 && (
        <div className="history__toolbar">
          <label className="history__check-all">
            <input
              type="checkbox"
              checked={allSelected}
              disabled={deletable.length === 0 || busy}
              onChange={toggleAll}
            />
            全选可删除项（{deletable.length}）
          </label>
          <button
            className="btn btn--danger"
            disabled={selected.size === 0 || busy}
            onClick={() => setConfirming(true)}
          >
            <Trash2 size={14} /> 删除选中（{selected.size}）
          </button>
        </div>
      )}

      {/* 二次确认：删除是整目录硬删除，必须把后果写清楚再让用户点第二下 */}
      {confirming && (
        <div className="history__confirm">
          <div className="history__confirm-text">
            将永久删除 <strong>{selected.size}</strong> 个历史结果（约 {formatSize(selectedBytes)}），
            包含这些任务<strong>上传的输入文件</strong>与全部中间产物，<strong>不可恢复</strong>。
          </div>
          <div className="history__confirm-actions">
            <button className="btn btn--secondary" disabled={busy} onClick={() => setConfirming(false)}>
              取消
            </button>
            <button className="btn btn--danger" disabled={busy} onClick={() => void handleDelete()}>
              {busy ? '删除中…' : '确认删除'}
            </button>
          </div>
        </div>
      )}

      {error && <div className="history__error">{error}</div>}
      {notice && <div className="history__notice">{notice}</div>}

      {!loading && items.length === 0 && !error && (
        <div className="history__placeholder">服务器上还没有历史结果</div>
      )}

      <div className="history__list">
        {items.map((item) => {
          const locked = UNDELETABLE.has(item.status)
          const isReverse = item.task_type === 'correctness'
          // 诊断只读取已完成任务的最终文件；历史列表仅在管理员显式点击后请求。
          const canInspectDiagnostics = isAdmin && isReverse && item.status === 'completed'
          const taskLabel = item.input_files.length > 0 ? item.input_files.join('、') : item.job_id
          const reverseView = isReverse
            ? classifyCorrectnessResult({ overview: item.overview, reports: item.reports, outputs: item.outputs })
            : null
          // 只有旧任务按六个历史布尔值提供固定下载；新任务或未知形状不退回猜测。
          const available = reverseView !== null
            ? (reverseView.kind === 'legacy'
                ? downloadsFor(item.task_type).filter((s) => item.outputs[s.key])
                : [])
            : downloadsFor(item.task_type).filter((s) => item.outputs[s.key])
          const reportEntries = reverseView?.kind === 'v1' ? reverseView.reports : []
          // 输入文件与任务附件均仅管理员可下载（后端对普通用户已置空，双保险）
          const inputs = item.inputs ?? []
          const showInputs = isAdmin && inputs.length > 0
          const showAttachments = isAdmin && item.attachments.length > 0
          return (
            <div key={item.job_id} className="history__item">
              {isAdmin && (
                <label
                  className="history__pick"
                  title={locked ? '任务正在分析，不能删除' : '选中以删除'}
                >
                  <input
                    type="checkbox"
                    checked={selected.has(item.job_id)}
                    disabled={locked || busy}
                    onChange={() => toggle(item.job_id)}
                  />
                </label>
              )}

              <div className="history__info">
                <div className="history__files">
                  <span className="history__tag">{TASK_LABEL[item.task_type] || '未知类型'}</span>
                  <span className={`history__status history__status--${item.status}`}>
                    {STATUS_LABEL[item.status] || item.status}
                  </span>
                  {item.mock && <span className="history__tag history__tag--mock">MOCK</span>}
                  {item.input_files.length > 0 ? item.input_files.join('、') : item.job_id}
                </div>
                <div className="history__meta">
                  {formatTime(item.finished_at || item.created_at)} · {formatSize(item.size_bytes)}
                  {item.security_level_label && (
                    <> · 密级：{item.security_level_label}</>
                  )}
                  {item.token_usage != null && (
                    <> · Token {item.token_usage.total_tokens.toLocaleString()}</>
                  )}
                  {isAdmin && (
                    <>
                      {' · 所属：'}
                      <span className="history__owner">
                        {item.owner_username || '未归属'}
                      </span>
                    </>
                  )}
                </div>

                {reverseView?.kind === 'v1' && (
                  <div className="tv-history-adoption">
                    <strong>模型采用：</strong>
                    {reverseView.overview.adopted_models.length > 0 ? (
                      <>
                        {reverseView.overview.adopted_models.map((model, index) => (
                          <span key={model.instance_id}>
                            {index > 0 ? '、' : ''}{model.display_name}（采用 {model.adopted_requirement_count} 项）
                          </span>
                        ))}
                        <span>；无实际采用模型的需求：{reverseView.overview.zero_adopted_requirements} 项</span>
                      </>
                    ) : (
                      <span>无实际采用模型（保守处理）；共 {reverseView.overview.total_requirements} 项需求</span>
                    )}
                  </div>
                )}
                {reverseView?.kind === 'legacy' && (
                  <div className="tv-history-adoption">旧任务仅保留历史输出，不含模型采用统计。</div>
                )}
                {reverseView?.kind === 'unavailable' && (
                  <div className="tv-history-adoption">暂无可发布的输出记录，暂不提供报告下载或模型采用统计。</div>
                )}
                {reverseView?.kind === 'invalid' && (
                  <div className="tv-history-adoption">结果信息格式异常，暂不展示报告下载或模型采用统计。</div>
                )}

                {/* 日志与产物并列：失败 / 中断的任务一个产物都没有，日志往往
                    正是用户唯一能拿到、也唯一想看的东西（出错原因与执行过程）；
                    匹配中间产物（reverse_matches）是「查看」而非下载——新标签页
                    打开、浏览器直接按 JSON 渲染，排查匹配问题时不必先把文件下走。 */}
                {reportEntries.length > 0 || available.length > 0 || item.has_reverse_matches || item.has_log || showInputs || showAttachments || canInspectDiagnostics ? (
                  <div className="history__downloads">
                    {reportEntries.map((report) => report.exists ? (
                      <a
                        key={report.key}
                        className="history__download"
                        href={getManifestDownloadUrlV4(item.job_id, report.key)}
                        download={report.filename}
                        title={report.filename}
                      >
                        <FileSpreadsheet size={14} />
                        {report.label}
                      </a>
                    ) : (
                      <span
                        key={report.key}
                        className="history__download"
                        style={{ opacity: 0.48, cursor: 'default' }}
                        aria-disabled="true"
                        title={`${report.filename} · 文件不可用`}
                      >
                        <FileSpreadsheet size={14} />
                        {report.label}（文件不可用）
                      </span>
                    ))}
                    {available.map((spec) => (
                      <a key={spec.key} className="history__download" href={spec.url(item.job_id)} download>
                        <spec.Icon size={14} />
                        {spec.label}
                      </a>
                    ))}
                    {item.has_reverse_matches && (
                      <a
                        className="history__download"
                        href={getReverseMatchesViewUrlV4(item.job_id)}
                        target="_blank"
                        rel="noopener noreferrer"
                        title="reverse_matches.json · 浏览器内直接查看（新标签页）"
                      >
                        <FileJson size={14} />
                        匹配中间产物
                      </a>
                    )}
                    {item.has_log && (
                      <a className="history__download" href={getJobLogDownloadUrlV4(item.job_id)} download>
                        <ScrollText size={14} />
                        运行日志
                      </a>
                    )}
                    {canInspectDiagnostics && (
                      <button
                        type="button"
                        className="history__download history__diagnostics-trigger"
                        aria-haspopup="dialog"
                        aria-label={`查看管理员模型诊断：${taskLabel}`}
                        onClick={() => setDiagnosticsTask({ jobId: item.job_id, taskLabel })}
                      >
                        <ShieldCheck size={14} aria-hidden="true" />
                        管理员诊断
                      </button>
                    )}
                    {showInputs && (
                      <FileDownloadMenu
                        label="上传文件"
                        Icon={FileText}
                        items={inputs.map((f) => ({
                          key: f.index,
                          name: f.name,
                          size: f.size,
                          kind: INPUT_KIND_LABEL[f.kind] || f.kind,
                          href: getInputDownloadUrlV4(item.job_id, f.index),
                        }))}
                      />
                    )}
                    {showAttachments && (
                      <FileDownloadMenu
                        label="支撑材料"
                        Icon={Paperclip}
                        items={item.attachments.map((a) => ({
                          key: a.index,
                          name: a.name,
                          size: a.size,
                          href: getAttachmentDownloadUrlV4(item.job_id, a.index),
                        }))}
                      />
                    )}
                  </div>
                ) : reverseView?.kind === 'v1' ? (
                  <div className="history__missing">本次任务没有可下载的报告。</div>
                ) : (
                  <div className="history__missing">无可下载产物（任务未跑完或生成失败）</div>
                )}
              </div>
            </div>
          )
        })}
      </div>
      {diagnosticsTask && (
        <AdminHistoryDiagnosticsDialog
          key={diagnosticsTask.jobId}
          jobId={diagnosticsTask.jobId}
          taskLabel={diagnosticsTask.taskLabel}
          onClose={closeDiagnostics}
        />
      )}
    </div>
  )
}
