import { Link, useNavigate } from 'react-router-dom'
import { Puzzle, Search } from 'lucide-react'
import InterruptedTasks from '../components/InterruptedTasks'
import type { V4JobListItem } from '../types'

export default function LandingPage() {
  const navigate = useNavigate()

  function handleOpen(item: V4JobListItem) {
    const path = item.task_type === 'completeness' ? '/completeness' : '/correctness'
    navigate(`${path}?job=${encodeURIComponent(item.job_id)}`)
  }

  return (
    <div className="landing">
      <div className="landing-hero">
        <h1 className="landing-hero__title">EoICD和软件高层需求一致性智能检查工具(受控)</h1>
        <p className="landing-hero__subtitle">
          面向 EoICD 源文件与软件高层需求的智能化需求生成与差异分析工具
        </p>
      </div>

      <div className="landing-cards">
        <Link to="/correctness" className="entry-card">
          <div className="entry-card__icon"><Search size={40} /></div>
          <div className="entry-card__title">正确性分析</div>
          <div className="entry-card__desc">
            由软件高层需求（SWHLR）反向比对 EoICD 条目，识别差异与不一致
          </div>
          <div className="entry-card__cta">进入 ›</div>
        </Link>

        <Link to="/completeness" className="entry-card">
          <div className="entry-card__icon"><Puzzle size={40} /></div>
          <div className="entry-card__title">完整性分析</div>
          <div className="entry-card__desc">
            由 EoICD 条目正向检查高层需求覆盖情况，识别漏写与缺失
          </div>
          <div className="entry-card__cta">进入 ›</div>
        </Link>
      </div>

      {/* 未完成的任务：被中断的可选择继续/放弃，运行中的可重新连上查看进度 */}
      <InterruptedTasks onOpen={handleOpen} />
    </div>
  )
}
