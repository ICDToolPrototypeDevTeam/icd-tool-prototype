import { useState, useEffect } from 'react'
import {
  CircleCheck, CircleX, CircleHelp, CircleDashed, Table2, FileText, FileSpreadsheet,
  Hourglass, TriangleAlert, type LucideIcon,
} from 'lucide-react'
import { getDownloadUrlV4, getPreviewHtmlV4 } from '../api'
import type { V4JobResultResponse, V4DownloadKind } from '../types'
import { fileSecurityLevelsText } from '../securityLevels'
import TokenUsageCard from './TokenUsageCard'

interface Props {
  data: V4JobResultResponse
  jobId: string
  onNewTask: () => void
  /** MOCK 模式下 token 为 0 是正确值，用标签说明 */
  mock?: boolean
}

// 图标用 lucide-react 内联 SVG：服务器镜像里只有 9 种西文字体，emoji 会渲染成方框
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

function outputAvailable(data: V4JobResultResponse, kind: V4DownloadKind): boolean {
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
  kind,
  isAvailable,
}: {
  title: string; desc: string; Icon: LucideIcon; jobId: string; kind: V4DownloadKind; isAvailable: boolean
}) {
  const [htmlContent, setHtmlContent] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!isAvailable) return
    setLoading(true)
    getPreviewHtmlV4(jobId, kind)
      .then((html) => { setHtmlContent(html); setLoading(false) })
      .catch(() => { setError('暂无法加载预览'); setLoading(false) })
  }, [jobId, kind, isAvailable])

  return (
    <div className="card" style={{ height: 480 }}>
      <div className="card__header">
        <div className="card__icon card__icon--blue"><Icon size={20} /></div>
        <div>
          <div className="card__title">{title}</div>
          <div className="card__subtitle">{desc}</div>
        </div>
      </div>
      <div className="card__body" style={{ height: 'calc(100% - 81px)', overflow: 'auto' }}>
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
            </div>
          </div>
        ) : kind === 'eoicd-xlsx' ? (
          <div
            className="preview-content"
            style={{ maxHeight: 320, overflow: 'auto' }}
            dangerouslySetInnerHTML={{ __html: htmlContent }}
          />
        ) : (
          <div
            className="preview-content"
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

export default function CorrectnessResultView({ data, jobId, onNewTask, mock }: Props) {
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

  return (
    <>
      {fileSecurityText && (
        <div style={{ fontSize: 13, color: '#666', marginBottom: 12 }}>
          上传文件密级：{fileSecurityText}
        </div>
      )}
      {refSummary?.enabled && (refSummary.affected_count ?? 0) > 0 && (
        <div style={{ fontSize: 13, color: '#555', marginBottom: 12 }}>
          引用解析增强：受影响需求 {refSummary.affected_count ?? 0} · 已解决{' '}
          {refSummary.resolved_count ?? 0} · 存在缺口 {refSummary.gap_count ?? 0}
          {(refSummary.critical_unresolved_count ?? 0) > 0 &&
            ` · 关键未核实 ${refSummary.critical_unresolved_count}`}
          {refSummary.all_verified === false && ' · 存在未核实引用'}
          {refReasonCodes && ` · 原因码：${refReasonCodes}`}
        </div>
      )}
      <TokenUsageCard totalTokens={data.token_usage?.total_tokens ?? null} mock={mock} />

      {/* Stat cards row */}
      <div className="stat-cards">
        {statCards.map((sc) => (
          <div key={sc.label} className="stat-card">
            <sc.Icon size={22} className="stat-card__icon" style={{ color: sc.color }} />
            <div className="stat-card__value" style={{ color: sc.color }}>{sc.value}</div>
            <div className="stat-card__label">{sc.label}</div>
          </div>
        ))}
      </div>

      {/* Star distribution + rating */}
      <div className="star-section">
        <div className="star-section__header">
          <span>星级评价分布</span>
          <span className="star-section__rating">
            平均星级 <strong>{s.average_star_rating?.toFixed(1)}</strong>
          </span>
        </div>
        <StarBar dist={starDist} agreementDist={s.agreement_distribution} />
      </div>

      {/* Preview cards grid */}
      <div className="content-grid" style={{ marginTop: 24 }}>
        {PREVIEWS.map((p) => (
          <PreviewCard
            key={p.kind}
            title={p.title}
            desc={p.desc}
            Icon={p.Icon}
            jobId={jobId}
            kind={p.kind}
            isAvailable={outputAvailable(data, p.kind)}
          />
        ))}
      </div>

      {/* Downloads */}
      <div className="downloads-section">
        <div className="downloads-section__title">下载输出文档</div>
        <div className="downloads-grid downloads-grid--six">
          {DOWNLOADS.map((d) => {
            const available = outputAvailable(data, d.kind)
            return available ? (
              <a key={d.kind} href={getDownloadUrlV4(jobId, d.kind)} download className="download-card">
                <span className="download-card__icon"><d.Icon size={24} /></span>
                <div className="download-card__info">
                  <div className="download-card__name">{d.label}</div>
                  <div className="download-card__hint">{d.desc}</div>
                </div>
              </a>
            ) : (
              <div key={d.kind} className="download-card" style={{ opacity: 0.4 }}>
                <span className="download-card__icon"><d.Icon size={24} /></span>
                <div className="download-card__info">
                  <div className="download-card__name">{d.label}</div>
                  <div className="download-card__hint">暂未生成</div>
                </div>
              </div>
            )
          })}
        </div>
      </div>

      <div className="action-bar">
        <button className="btn btn--new" onClick={onNewTask}>
          处理新文件
        </button>
      </div>
    </>
  )
}
