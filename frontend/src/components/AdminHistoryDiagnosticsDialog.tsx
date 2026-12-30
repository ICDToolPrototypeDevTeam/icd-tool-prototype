import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import { X } from 'lucide-react'
import AdminTaskDiagnostics from './AdminTaskDiagnostics'
import '../styles/admin-diagnostics.css'

interface Props {
  jobId: string
  /** 历史记录的文件名摘要，仅用于让管理员确认正在查看哪一次任务。 */
  taskLabel: string
  onClose: () => void
}

/**
 * 历史结果页的管理员诊断备用入口。
 *
 * 复用结果页的诊断组件与只读接口，仅在管理员显式打开时挂载；弹层渲染到 body，
 * 不依赖主结果页、报告预览或普通结果数据。Escape、点击遮罩或关闭按钮退出，
 * 退出后把焦点还给触发它的历史记录按钮。
 */
export default function AdminHistoryDiagnosticsDialog({ jobId, taskLabel, onClose }: Props) {
  const closeRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeRef.current?.focus({ preventScroll: true })
    return () => {
      document.body.style.overflow = previousOverflow
      if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true })
    }
  }, [])

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return createPortal(
    <div
      className="adm-history-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="adm-history-dialog-title"
    >
      <div className="adm-history-modal__backdrop" aria-hidden="true" onClick={onClose} />
      <div className="adm-history-modal__panel">
        <header className="adm-history-modal__header">
          <div className="adm-history-modal__heading">
            <h2 id="adm-history-dialog-title">管理员模型诊断</h2>
            <div className="adm-history-modal__identity">
              <span className="adm-history-modal__task">{taskLabel}</span>
              <span className="adm-history-modal__job">任务 ID：{jobId}</span>
            </div>
          </div>
          <button
            ref={closeRef}
            type="button"
            className="adm-history-modal__close"
            onClick={onClose}
            aria-label="关闭管理员模型诊断"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>
        <div className="adm-history-modal__body">
          <AdminTaskDiagnostics jobId={jobId} variant="dialog" />
        </div>
      </div>
    </div>,
    document.body,
  )
}
