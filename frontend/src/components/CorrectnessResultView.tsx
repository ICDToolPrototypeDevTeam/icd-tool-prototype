import { useEffect, useState } from 'react'
import {
  CircleCheck, CircleX, CircleHelp, CircleDashed, Table2, FileText, FileSpreadsheet,
  Hourglass, TriangleAlert, RefreshCw, type LucideIcon,
} from 'lucide-react'
import {
  getDownloadUrlV4,
  getManifestDownloadUrlV4,
  getManifestPreviewHtmlV4,
  getPreviewHtmlV4,
} from '../api'
import type { V4JobResultResponse, V4DownloadKind, PublicReportV1 } from '../types'
import { fileSecurityLevelsText } from '../securityLevels'
import { correctnessViewOf, isPreviewableReport } from '../utils/taskView'
import TokenUsageCard from './TokenUsageCard'
import '../styles/task-view.css'

interface Props {
  data: V4JobResultResponse
  jobId: string
  onNewTask: () => void
  /** MOCK 模式下 token 为 0 是正确值，用标签说明 */
  mock?: boolean
}

// 仅旧任务使用这六个固定入口；新任务只按后端发布的报告描述生成下载。
const DOWNLOADS: { kind: V4DownloadKind; label: string; desc: string; Icon: LucideIcon }[] = [
  { kind: 'eoicd-xlsx', label: 'EoICD 条目化清单', desc: '条目化需求清单', Icon: FileSpreadsheet },
  { kind: 'consistency/deepseek', label: '差异对比报告(DeepSeek)', desc: 'DeepSeek 模型分析', Icon: FileSpreadsheet },
  { kind: 'consistency/minimax', label: '差异对比报告(MiniMax)', desc: 'MiniMax 模型分析', Icon: FileSpreadsheet },
  { kind: 'consistency/qwen', label: '差异对比报告(Qwen)', desc: 'Qwen 模型分析', Icon: FileSpreadsheet },
  { kind: 'consensus-xlsx', label: '多模型差异分析报告', desc: '三模型分析', Icon: FileSpreadsheet },
  { kind: 'analysis-xlsx', label: '不一致问题清单', desc: '需求原文 / EoICD 信息 / 差异类型 / 不一致点 / 分析', Icon: FileSpreadsheet },
]

const PREVIEWS: { kind: V4DownloadKind; title: string; desc: string; Icon: LucideIcon }[] = [
  { kind: 'eoicd-xlsx', title: 'EoICD 条目化清单', desc: '条目化需求 Excel 清单', Icon: FileSpreadsheet },
  { kind: 'consensus-xlsx', title: '多模型差异分析报告', desc: '三模型差异分析 Excel', Icon: FileSpreadsheet },
]

function legacyOutputAvailable(data: V4JobResultResponse, kind: V4DownloadKind): boolean {
  switch (kind) {
    case 'eoicd-xlsx': return data.outputs.eoicd_xlsx
    case 'consistency/deepseek': return data.outputs.consistency_deepseek_xlsx
    case 'consistency/minimax': return data.outputs.consistency_minimax_xlsx
    case 'consistency/qwen': return data.outputs.consistency_qwen_xlsx
    case 'consensus-xlsx': return data.outputs.consensus_xlsx
    case 'analysis-xlsx': return data.outputs.analysis_xlsx
    default: return false
  }
}

function PreviewCard({
  title,
  desc,
  Icon,
  jobId,
  isAvailable,
  legacyKind,
  manifestKey,
}: {
  title: string
  desc: string
  Icon: LucideIcon
  jobId: string
  isAvailable: boolean
  legacyKind?: V4DownloadKind
  manifestKey?: string
}) {
  const [htmlContent, setHtmlContent] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!isAvailable) {
      setLoading(false)
      setError('')
      setHtmlContent('')
      return
    }
    const controller = new AbortController()
    let active = true
    setLoading(true)
    setError('')
    setHtmlContent('')
    const load = manifestKey !== undefined
      ? getManifestPreviewHtmlV4(jobId, manifestKey, controller.signal)
      : legacyKind !== undefined
        ? getPreviewHtmlV4(jobId, legacyKind)
        : Promise.reject(new Error('No preview source'))
    load
      .then((html) => {
        if (!active) return
        setHtmlContent(html)
        setLoading(false)
      })
      .catch(() => {
        if (!active || controller.signal.aborted) return
        setError('暂无法加载预览')
        setLoading(false)
      })
    return () => {
      active = false
      controller.abort()
    }
  }, [jobId, legacyKind, manifestKey, isAvailable, attempt])

  return (
    <div className="card tv-preview-card">
      <div className="card__header">
        <div className="card__icon card__icon--blue"><Icon size={20} /></div>
        <div>
          <div className="card__title">{title}</div>
          <div className="card__subtitle">{desc}</div>
        </div>
      </div>
      <div className="card__body tv-preview-card__body">
        {!isAvailable ? (
          <div className="preview-content">
            <div className="preview-empty">
              <div className="preview-empty__icon"><FileText size={48} /></div>
              <p>暂未生成</p>
            </div>
          </div>
        ) : loading ? (
          <div className="preview-content">
            <div className="preview-empty">
              <div className="preview-empty__icon"><Hourglass size={48} /></div>
              <p>加载中...</p>
            </div>
          </div>
        ) : error ? (
          <div className="preview-content">
            <div className="preview-empty">
              <div className="preview-empty__icon"><TriangleAlert size={48} /></div>
              <p>{error}</p>
              <button type="button" className="btn btn--secondary tv-preview-retry" onClick={() => setAttempt((value) => value + 1)}>
                <RefreshCw size={14} /> 重试预览
              </button>
            </div>
          </div>
        ) : (
          <div
            className={`preview-content${legacyKind === 'eoicd-xlsx' ? ' tv-preview-content--limited' : ''}`}
            dangerouslySetInnerHTML={{ __html: htmlContent }}
          />
        )}
      </div>
    </div>
  )
}

const STATUS_META: Record<string, { label: string; color: string; Icon: LucideIcon }> = {
  "已覆盖": { label: '已覆盖', color: '#2e7d32', Icon: CircleCheck },
  "不一致": { label: '不一致', color: '#c62828', Icon: CircleX },
  "待确认": { label: '待确认', color: '#e65100', Icon: CircleHelp },
  "无匹配": { label: '无匹配', color: '#6a1b9a', Icon: CircleDashed },
}

function StarBar({
  dist,
  agreementDist,
}: {
  dist: Record<string, number>
  agreementDist?: Record<string, number>
}) {
  const total = Object.values(dist).reduce((a, b) => a + b, 0) || 1

  const oneStarCount = agreementDist
    ? (agreementDist.split || 0) +
      (agreementDist.single_source || 0) +
      (agreementDist.no_consensus || 0)
    : (dist['1'] || 0)

  return (
    <div className="star-bar">
      {[5, 4, 3, 2, 1].map((star) => {
        const count = star === 1 ? oneStarCount : (dist[String(star)] || 0)
        const pct = Math.round((count / total) * 100)
        return (
          <div key={star} className="star-bar__item">
            <span className="star-bar__label">{'★'.repeat(star)}{'☆'.repeat(5 - star)}</span>
            <div className="star-bar__track">
              <div className="star-bar__fill" style={{ width: `${pct}%` }} />
            </div>
            <span className="star-bar__count">{count}</span>
          </div>
        )
      })}
    </div>
  )
}

function NeutralResultNotice({
  title,
  children,
  onNewTask,
}: {
  title: string
  children: string
  onNewTask: () => void
}) {
  return (
    <>
      <section className="tv-notice" role="status">
        <FileText size={22} aria-hidden="true" />
        <div>
          <h2>{title}</h2>
          <p>{children}</p>
        </div>
      </section>
      <div className="action-bar">
        <button className="btn btn--new" onClick={onNewTask}>处理新文件</button>
      </div>
    </>
  )
}

export default function CorrectnessResultView({ data, jobId, onNewTask, mock }: Props) {
  const view = correctnessViewOf(data)

  if (view.kind === 'unavailable') {
    return (
      <NeutralResultNotice title="暂无可发布的输出记录" onNewTask={onNewTask}>
        该任务没有可确认的输出清单，暂不提供报告预览、下载或模型采用统计。
      </NeutralResultNotice>
    )
  }
  if (view.kind === 'invalid') {
    return (
      <NeutralResultNotice title="结果信息格式异常" onNewTask={onNewTask}>
        当前结果缺少一致、可核验的输出与采用信息，暂不展示下载或统计，请重新分析。
      </NeutralResultNotice>
    )
  }

  const s = data.summary
  const statusDist = s.status_distribution || {}
  const starDist = s.star_distribution || {}
  // 逐文件密级（`文件名（密级）`）；旧任务无清单时回退到汇总文案
  const fileSecurityText = fileSecurityLevelsText(data.security_levels) || data.security_level_label
  const refSummary = data.reference_summary
  const refReasonCodes = refSummary?.gap_reason_counts
    ? Object.entries(refSummary.gap_reason_counts)
        .filter(([, count]) => count > 0)
        .map(([code, count]) => `${code}×${count}`)
        .join('、')
    : ''

  const statCards = [
    { label: 'EoICD 条目', value: s.eoicd_count.toLocaleString(), Icon: Table2, color: '#1565c0' },
    { label: 'SWHLR 需求', value: String(s.hlr_count), Icon: FileText, color: '#1565c0' },
    ...Object.entries(STATUS_META).map(([key, meta]) => ({
      label: meta.label,
      value: String(statusDist[key] || 0),
      Icon: meta.Icon,
      color: meta.color,
    })),
  ]
  const previewReports = view.kind === 'v1' ? view.reports.filter(isPreviewableReport) : []

  return (
    <>
      {fileSecurityText && (
        <div className="tv-file-security">上传文件密级：{fileSecurityText}</div>
      )}
      {refSummary?.enabled && (refSummary.affected_count ?? 0) > 0 && (
        <div className="tv-ref-summary">
          引用解析增强：受影响需求 {refSummary.affected_count ?? 0} · 已解决{' '}
          {refSummary.resolved_count ?? 0} · 存在缺口 {refSummary.gap_count ?? 0}
          {(refSummary.critical_unresolved_count ?? 0) > 0 &&
            ` · 关键未核实 ${refSummary.critical_unresolved_count}`}
          {refSummary.all_verified === false && ' · 存在未核实引用'}
          {refReasonCodes && ` · 原因码：${refReasonCodes}`}
        </div>
      )}
      <TokenUsageCard totalTokens={data.token_usage?.total_tokens ?? null} mock={mock} />

      <div className="stat-cards">
        {statCards.map((sc) => (
          <div key={sc.label} className="stat-card">
            <sc.Icon size={22} className="stat-card__icon" style={{ color: sc.color }} />
            <div className="stat-card__value" style={{ color: sc.color }}>{sc.value}</div>
            <div className="stat-card__label">{sc.label}</div>
          </div>
        ))}
      </div>

      {view.kind === 'v1' && (
        <section className="tv-adoption" aria-labelledby="tv-adoption-title">
          <div className="tv-adoption__head">
            <h2 id="tv-adoption-title">模型采用情况</h2>
            <span>共 {view.overview.total_requirements} 项需求</span>
          </div>
          {view.overview.adopted_models.length > 0 ? (
            <div className="tv-adoption__models">
              {view.overview.adopted_models.map((model) => (
                <div className="tv-adoption__model" key={model.instance_id}>
                  <span className="tv-adoption__name">{model.display_name}</span>
                  <span>采用 {model.adopted_requirement_count} 项需求</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="tv-adoption__none">无实际采用模型（保守处理）</p>
          )}
          <p className="tv-adoption__note">
            {view.overview.zero_adopted_requirements === view.overview.total_requirements && view.overview.total_requirements > 0
              ? `全部 ${view.overview.total_requirements} 项需求均未采用模型结论。`
              : `无实际采用模型的需求：${view.overview.zero_adopted_requirements} 项。`}
            采用项数按需求计数，模型可重叠；名称标注“模拟”的为模拟结果，不代表真实模型调用。
          </p>
        </section>
      )}

      {view.kind === 'legacy' && (
        <p className="tv-legacy-note">旧任务仅保留历史输出，不含模型采用统计。</p>
      )}

      <div className="star-section">
        <div className="star-section__header">
          <span>星级评价分布</span>
          <span className="star-section__rating">
            平均星级 <strong>{s.average_star_rating?.toFixed(1)}</strong>
          </span>
        </div>
        <StarBar dist={starDist} agreementDist={s.agreement_distribution} />
      </div>

      {view.kind === 'v1' ? (
        previewReports.length > 0 && (
          <div className="content-grid tv-preview-grid">
            {previewReports.map((report) => (
              <PreviewCard
                key={report.key}
                title={report.label}
                desc={`${report.filename} · Excel 表格预览`}
                Icon={FileSpreadsheet}
                jobId={jobId}
                manifestKey={report.key}
                isAvailable
              />
            ))}
          </div>
        )
      ) : (
        <div className="content-grid tv-preview-grid">
          {PREVIEWS.map((p) => (
            <PreviewCard
              key={p.kind}
              title={p.title}
              desc={p.desc}
              Icon={p.Icon}
              jobId={jobId}
              legacyKind={p.kind}
              isAvailable={legacyOutputAvailable(data, p.kind)}
            />
          ))}
        </div>
      )}

      <div className="downloads-section">
        <div className="downloads-section__title">下载输出文档</div>
        {view.kind === 'v1' ? (
          view.reports.length > 0 ? (
            <div className="downloads-grid tv-downloads">
              {view.reports.map((report: PublicReportV1) => (
                <ReportDownload key={report.key} jobId={jobId} report={report} />
              ))}
            </div>
          ) : <p className="tv-no-reports">本次任务没有可下载的报告。</p>
        ) : (
          <div className="downloads-grid downloads-grid--six">
            {DOWNLOADS.map((d) => {
              const available = legacyOutputAvailable(data, d.kind)
              return available ? (
                <a key={d.kind} href={getDownloadUrlV4(jobId, d.kind)} download className="download-card">
                  <span className="download-card__icon"><d.Icon size={24} /></span>
                  <div className="download-card__info">
                    <div className="download-card__name">{d.label}</div>
                    <div className="download-card__hint">{d.desc}</div>
                  </div>
                </a>
              ) : (
                <div key={d.kind} className="download-card tv-download--disabled">
                  <span className="download-card__icon"><d.Icon size={24} /></span>
                  <div className="download-card__info">
                    <div className="download-card__name">{d.label}</div>
                    <div className="download-card__hint">暂未生成</div>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>

      <div className="action-bar">
        <button className="btn btn--new" onClick={onNewTask}>处理新文件</button>
      </div>
    </>
  )
}

function ReportDownload({ jobId, report }: { jobId: string; report: PublicReportV1 }) {
  const body = (
    <>
      <span className="download-card__icon"><FileSpreadsheet size={24} /></span>
      <div className="download-card__info">
        <div className="download-card__name">{report.label}</div>
        <div className="download-card__hint">
          {report.exists ? report.filename : `${report.filename} · 文件不可用`}
        </div>
      </div>
    </>
  )
  return report.exists ? (
    <a href={getManifestDownloadUrlV4(jobId, report.key)} download={report.filename} className="download-card">
      {body}
    </a>
  ) : (
    <div className="download-card tv-download--disabled" aria-disabled="true">{body}</div>
  )
}
