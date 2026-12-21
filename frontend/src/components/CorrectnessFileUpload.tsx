import { useRef, type ReactNode } from 'react'
import { Eye, FileSpreadsheet, FileText, FolderOpen, Paperclip, X } from 'lucide-react'
import type { FileItem, SecurityLevel } from '../types'
import FilePreview from './FilePreview'
import FileSecurityLevelSelect from './FileSecurityLevelSelect'

interface Props {
  /** 某个上传文件的密级变更（按文件 id 定位） */
  onFileSecurityLevelChange: (fileId: string, level: SecurityLevel | '') => void
  hlrWordFile: FileItem | null
  eoicdPublisherFile: FileItem | null
  eoicdSubscriberFile: FileItem | null
  traceabilityFiles: FileItem[]
  /** 任务附件：上传的 Word/Excel 自动参与引用解析（PDF 等格式不允许上传） */
  attachmentFiles: FileItem[]
  selectedPreviewFile: FileItem | null
  onHlrWordChange: (file: FileItem | null) => void
  onEoicdPublisherChange: (file: FileItem | null) => void
  onEoicdSubscriberChange: (file: FileItem | null) => void
  onTraceabilityChange: (files: FileItem[]) => void
  onAttachmentChange: (files: FileItem[]) => void
  onPreviewSelect: (file: FileItem | null) => void
}

function makeFileItem(file: File): FileItem {
  const isExcel = file.name.endsWith('.xlsx') || file.name.endsWith('.xls')
  return {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    name: file.name,
    size: file.size,
    type: isExcel ? 'excel' : 'word',
    file,
  }
}

function formatSize(bytes: number) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / (1024 * 1024)).toFixed(1) + ' MB'
}

export default function CorrectnessFileUpload({
  onFileSecurityLevelChange,
  hlrWordFile,
  eoicdPublisherFile,
  eoicdSubscriberFile,
  traceabilityFiles,
  attachmentFiles,
  selectedPreviewFile,
  onHlrWordChange,
  onEoicdPublisherChange,
  onEoicdSubscriberChange,
  onTraceabilityChange,
  onAttachmentChange,
  onPreviewSelect,
}: Props) {
  const hlrWordInputRef = useRef<HTMLInputElement>(null)
  const publisherInputRef = useRef<HTMLInputElement>(null)
  const subscriberInputRef = useRef<HTMLInputElement>(null)
  const traceabilityInputRef = useRef<HTMLInputElement>(null)
  const attachmentInputRef = useRef<HTMLInputElement>(null)

  function handleSingleFile(
    e: React.ChangeEvent<HTMLInputElement>,
    onChange: (item: FileItem | null) => void
  ) {
    const f = e.target.files?.[0]
    if (f) {
      const item = makeFileItem(f)
      onChange(item)
      onPreviewSelect(item)
    }
  }

  function handleTraceability(e: React.ChangeEvent<HTMLInputElement>) {
    const files = e.target.files
    if (!files) return
    const items = Array.from(files).map(makeFileItem)
    onTraceabilityChange([...traceabilityFiles, ...items])
  }

  function handleAttachments(e: React.ChangeEvent<HTMLInputElement>) {
    const files = e.target.files
    if (!files) return
    const picked = Array.from(files)
    const accepted = picked.filter((f) => {
      const lower = f.name.toLowerCase()
      return lower.endsWith('.docx') || lower.endsWith('.xlsx')
    })
    const rejected = picked.filter((f) => !accepted.includes(f))
    if (rejected.length > 0) {
      alert(
        `支撑材料仅支持 .docx / .xlsx，已拒绝：${rejected.map((f) => f.name).join('、')}`,
      )
    }
    if (accepted.length > 0) {
      onAttachmentChange([...attachmentFiles, ...accepted.map(makeFileItem)])
    }
    // 允许重复选择同名文件
    e.target.value = ''
  }

  function renderFileItem(
    file: FileItem | null,
    onChange: (f: FileItem | null) => void,
    icon: ReactNode
  ) {
    if (!file) return null
    return (
      <div className="file-list">
        <div
          className={`file-item ${selectedPreviewFile?.id === file.id ? 'selected' : ''}`}
          onClick={() => onPreviewSelect(file)}
        >
          <div className="file-item__icon">{icon}</div>
          <div className="file-item__info">
            <div className="file-item__name">{file.name}</div>
            <div className="file-item__meta">{formatSize(file.size)} · {file.type === 'excel' ? 'Excel' : 'Word'}</div>
          </div>
          <FileSecurityLevelSelect
            value={file.securityLevel}
            onChange={(level) => onFileSecurityLevelChange(file.id, level)}
          />
          <button
            className="file-item__remove"
            onClick={(ev) => {
              ev.stopPropagation()
              onChange(null)
              if (selectedPreviewFile?.id === file.id) onPreviewSelect(null)
            }}
          >
            <X size={14} />
          </button>
        </div>
      </div>
    )
  }

  function renderUploadButton(
    label: string,
    inputRef: React.RefObject<HTMLInputElement>,
    accept: string | undefined,
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => void,
    multiple = false
  ) {
    return (
      <div className="upload-btn-wrapper">
        <label className="upload-btn">
          <input
            ref={inputRef}
            type="file"
            accept={accept}
            multiple={multiple}
            onChange={onChange}
            style={{ display: 'none' }}
          />
          <span>+</span> {label}
        </label>
      </div>
    )
  }

  return (
    <div className="content-grid">
      <div className="card" style={{ height: 480 }}>
        <div className="card__header">
          <div className="card__icon card__icon--blue"><FolderOpen size={20} /></div>
          <div>
            <div className="card__title">文件上传</div>
            <div className="card__subtitle">上传 SWHLR 需求文件（Word / Excel）、EoICD Pub/Sub Excel、追溯表与其他支撑材料</div>
          </div>
        </div>
        <div className="card__body" style={{ height: 'calc(100% - 81px)', overflow: 'auto' }}>
          {/* HLR requirements file (required; Word or Excel) */}
          <div className="file-section">
            <div className="file-section__title">
              <FileText size={16} /> SWHLR 需求文件（Word / Excel） <span className="file-section__required">*必填</span>
            </div>
            {renderFileItem(hlrWordFile, onHlrWordChange, <FileText size={18} />)}
            {!hlrWordFile &&
              renderUploadButton('上传 SWHLR 需求文件', hlrWordInputRef, '.docx,.xlsx', (e) =>
                handleSingleFile(e, onHlrWordChange)
              )}
          </div>

          {/* EoICD Publisher Excel */}
          <div className="file-section">
            <div className="file-section__title">
              <FileSpreadsheet size={16} /> EoICD Publisher Excel <span className="file-section__required">*至少填一</span>
            </div>
            {renderFileItem(eoicdPublisherFile, onEoicdPublisherChange, <FileSpreadsheet size={18} />)}
            {!eoicdPublisherFile &&
              renderUploadButton('上传 Publisher Excel', publisherInputRef, '.xlsx,.xls', (e) =>
                handleSingleFile(e, onEoicdPublisherChange)
              )}
          </div>

          {/* EoICD Subscriber Excel */}
          <div className="file-section">
            <div className="file-section__title">
              <FileSpreadsheet size={16} /> EoICD Subscriber Excel <span className="file-section__required">*至少填一</span>
            </div>
            {renderFileItem(eoicdSubscriberFile, onEoicdSubscriberChange, <FileSpreadsheet size={18} />)}
            {!eoicdSubscriberFile &&
              renderUploadButton('上传 Subscriber Excel', subscriberInputRef, '.xlsx,.xls', (e) =>
                handleSingleFile(e, onEoicdSubscriberChange)
              )}
          </div>

          {/* Traceability files (optional, multi) */}
          <div className="file-section">
            <div className="file-section__title">
              <Paperclip size={16} /> 追溯表 <span className="file-section__optional">选填（0-N）</span>
            </div>
            {traceabilityFiles.length > 0 && (
              <div className="file-list">
                {traceabilityFiles.map((f) => (
                  <div
                    key={f.id}
                    className={`file-item ${selectedPreviewFile?.id === f.id ? 'selected' : ''}`}
                    onClick={() => onPreviewSelect(f)}
                  >
                    <div className="file-item__icon"><Paperclip size={18} /></div>
                    <div className="file-item__info">
                      <div className="file-item__name">{f.name}</div>
                      <div className="file-item__meta">{formatSize(f.size)} · Excel</div>
                    </div>
                    <FileSecurityLevelSelect
                      value={f.securityLevel}
                      onChange={(level) => onFileSecurityLevelChange(f.id, level)}
                    />
                    <button
                      className="file-item__remove"
                      onClick={(ev) => {
                        ev.stopPropagation()
                        const next = traceabilityFiles.filter((x) => x.id !== f.id)
                        onTraceabilityChange(next)
                        if (selectedPreviewFile?.id === f.id) {
                          onPreviewSelect(next.length > 0 ? next[0] : null)
                        }
                      }}
                    >
                      <X size={14} />
                    </button>
                  </div>
                ))}
              </div>
            )}
            {renderUploadButton(
              '添加追溯表',
              traceabilityInputRef,
              '.xlsx,.xls',
              handleTraceability,
              true
            )}
          </div>

          {/* Attachment files (optional, multi; Word/Excel auto-used for reference resolution) */}
          <div className="file-section">
            <div className="file-section__title">
              <Paperclip size={16} /> 其他支撑材料（如 ICD / DD 表） <span className="file-section__optional">选填（0-N）</span>
            </div>
            <div className="file-section__optional" style={{ margin: '4px 0 8px' }}>
              支持 .docx / .xlsx，上传后自动参与引用解析与报告展示（PDF 等其他格式不支持）。
            </div>
            {attachmentFiles.length > 0 && (
              <div className="file-list">
                {attachmentFiles.map((f) => (
                  <div key={f.id} className="file-item">
                    <div className="file-item__icon"><Paperclip size={18} /></div>
                    <div className="file-item__info">
                      <div className="file-item__name">{f.name}</div>
                      <div className="file-item__meta">{formatSize(f.size)}</div>
                    </div>
                    <FileSecurityLevelSelect
                      value={f.securityLevel}
                      onChange={(level) => onFileSecurityLevelChange(f.id, level)}
                    />
                    <button
                      className="file-item__remove"
                      onClick={() =>
                        onAttachmentChange(attachmentFiles.filter((x) => x.id !== f.id))
                      }
                    >
                      <X size={14} />
                    </button>
                  </div>
                ))}
              </div>
            )}
            {renderUploadButton(
              '添加支撑材料',
              attachmentInputRef,
              '.docx,.xlsx',
              handleAttachments,
              true
            )}
          </div>
        </div>
      </div>

      {/* Preview Panel */}
      <div className="card" style={{ height: 480 }}>
        <div className="card__header">
          <div className="card__icon card__icon--blue"><Eye size={20} /></div>
          <div>
            <div className="card__title">文件预览</div>
            <div className="card__subtitle">查看选中文件的内容</div>
          </div>
        </div>
        <div className="card__body" style={{ height: 'calc(100% - 81px)', overflow: 'auto' }}>
          <FilePreview file={selectedPreviewFile?.file || null} />
        </div>
      </div>
    </div>
  )
}
