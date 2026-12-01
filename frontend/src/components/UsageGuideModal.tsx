import { useEffect, useRef } from 'react'
import type { MouseEvent } from 'react'
import { X } from 'lucide-react'
import guideHtml from '../content/usage-guide.html?raw'

interface UsageGuideModalProps {
  onClose: () => void
}

/**
 * 使用说明查看弹层。
 *
 * 内容来自 `src/content/usage-guide.html`（由使用说明文档按序重排编号后生成），
 * 是构建期静态内容、不含任何用户输入，因此用 dangerouslySetInnerHTML 渲染。
 * 目录锚点在弹层内部滚动到对应章节，不改变当前页面路由与上传表单状态。
 */
export default function UsageGuideModal({ onClose }: UsageGuideModalProps) {
  const bodyRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', handleKey)
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeRef.current?.focus()
    return () => {
      document.removeEventListener('keydown', handleKey)
      document.body.style.overflow = previousOverflow
    }
  }, [onClose])

  const handleContentClick = (event: MouseEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement
    const anchor = target.closest('a')
    if (!anchor) return
    const href = anchor.getAttribute('href') || ''
    if (!href.startsWith('#')) return
    event.preventDefault()

    let id = href.slice(1)
    try {
      id = decodeURIComponent(id)
    } catch {
      // 保留原始 id（不合法编码时不做解码）
    }
    if (!id) return

    const container = bodyRef.current
    if (!container) return
    // 目录锚点由构建期 HTML 生成，id 只含字母、数字、下划线和短横线。
    const heading = container.querySelector<HTMLElement>(
      `[id="${id.replace(/"/g, '\\"')}"]`,
    )
    heading?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  return (
    <div
      className="usage-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="usage-guide-title"
    >
      <div className="usage-modal__backdrop" onClick={onClose} />
      <div className="usage-modal__panel">
        <header className="usage-modal__header">
          <div>
            <div className="usage-modal__eyebrow">帮助</div>
            <div className="usage-modal__title" id="usage-guide-title">
              使用说明
            </div>
          </div>
          <button
            ref={closeRef}
            type="button"
            className="usage-modal__close"
            onClick={onClose}
            aria-label="关闭使用说明"
          >
            <X size={20} />
          </button>
        </header>
        <div
          className="usage-modal__body"
          ref={bodyRef}
          onClick={handleContentClick}
        >
          <div
            className="usage-guide"
            dangerouslySetInnerHTML={{ __html: guideHtml }}
          />
        </div>
      </div>
    </div>
  )
}
