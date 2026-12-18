import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CircleStop, Download, TriangleAlert } from 'lucide-react'
import CorrectnessFileUpload from '../components/CorrectnessFileUpload'
import CorrectnessResultView from '../components/CorrectnessResultView'
import HlrSchemaEditor from '../components/HlrSchemaEditor'
import InterruptedTasks from '../components/InterruptedTasks'
import TaskProgressBoard from '../components/progress/TaskProgressBoard'
import WorkflowSteps from '../components/WorkflowSteps'
import { useAnalysisJob } from '../hooks/useAnalysisJob'
import ErrorDiagnostics, { DiagnosticsCopyButton } from '../components/ErrorDiagnostics'
import type { ErrorDiagnosticsProps } from '../components/ErrorDiagnostics'
import { useJobLogs } from '../hooks/useJobLogs'
import { useMockMode } from '../hooks/useMockMode'
import {
  abandonJobV4,
  analyzeFilesV4,
  getJobLogDownloadUrlV4,
  getJobResultV4,
  resumeJobV4,
} from '../api'
import type {
  AttachmentPermissions,
  FileItem,
  HlrSchemaPayload,
  SecurityLevel,
  V4JobListItem,
  V4JobResultResponse,
} from '../types'

export default function CorrectnessPage() {
  const job = useAnalysisJob<V4JobResultResponse>()
  const { mockMode } = useMockMode()
  const { lines: logLines, truncated: logTruncated } = useJobLogs(job.jobId)

  const [searchParams, setSearchParams] = useSearchParams()
  const attachRef = useRef(false)
  const [hlrWordFile, setHlrWordFile] = useState<FileItem | null>(null)
  const [publisherFile, setPublisherFile] = useState<FileItem | null>(null)
  const [subscriberFile, setSubscriberFile] = useState<FileItem | null>(null)
  const [traceabilityFiles, setTraceabilityFiles] = useState<FileItem[]>([])
  // 任务附件：默认只保存、不参与分析（仅管理员可在历史结果页下载）
  const [attachmentFiles, setAttachmentFiles] = useState<FileItem[]>([])
  // 引用解析增强总开关：默认关闭；关闭时前端不发送任何逐文件权限字段。
  const [referenceEnabled, setReferenceEnabled] = useState(false)
  const [selectedPreviewFile, setSelectedPreviewFile] = useState<FileItem | null>(null)
  // Reverse-pipeline only: AMS / FGMC / HSCU / RPDU / generic controller profile.
  // Forward (Completeness) analysis does not use this selector.
  const [v4ControllerProfile, setV4ControllerProfile] = useState<string>('')
  // 自定义样式是否处于激活状态：与 hlrSchemaPayload 分开，避免「配置不完整
  // （payload 为 null）」被误判为「未使用自定义样式」。
  const [hlrCustomActive, setHlrCustomActive] = useState(false)
  // 自定义 HLR 表格样式引用（完整配置 / template_id / schema_id），随请求提交。
  const [hlrSchemaPayload, setHlrSchemaPayload] = useState<HlrSchemaPayload | null>(null)
  // 「清空全部」时递增：即使当前没有 HLR 文件（hlrFile 保持 null、effect 不会重跑），
  // 也能强制重挂载样式编辑器，让组件内的选择/字段/试解析结果一并清空。
  const [hlrEditorResetKey, setHlrEditorResetKey] = useState(0)

  // 从工具入口页带 ?job=<id> 跳转过来时自动挂到该任务上（StrictMode 下 effect 会跑两次，用 ref 防重入）
  useEffect(() => {
    const resumeId = searchParams.get('job')
    if (!resumeId || attachRef.current) return
    attachRef.current = true
    setSearchParams({}, { replace: true })
    job.attach(resumeId, (id) => getJobResultV4(id))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, setSearchParams])

  function handleOpenTask(item: V4JobListItem) {
    job.attach(item.job_id, (id) => getJobResultV4(id))
  }

  /** 按文件 id 更新该文件的密级（单文件槽与多文件列表都查一遍） */
  function handleFileSecurityLevelChange(fileId: string, level: SecurityLevel | '') {
    const patch = (f: FileItem | null) =>
      f && f.id === fileId ? { ...f, securityLevel: level } : f
    setHlrWordFile(patch)
    setPublisherFile(patch)
    setSubscriberFile(patch)
    setTraceabilityFiles((files) =>
      files.map((f) => (f.id === fileId ? { ...f, securityLevel: level } : f)),
    )
    setAttachmentFiles((files) =>
      files.map((f) => (f.id === fileId ? { ...f, securityLevel: level } : f)),
    )
    setSelectedPreviewFile(patch)
  }

  /** 更新单个附件的引用权限；取消“参与引用分析”时强制清空模型/报告权限。 */
  function handleAttachmentOptionsChange(
    fileId: string,
    patch: Partial<AttachmentPermissions>,
  ) {
    setAttachmentFiles((files) =>
      files.map((f) => {
        if (f.id !== fileId) return f
        const prev = f.attachmentOptions ?? {
          selected: false,
          model_allowed: false,
          report_allowed: false,
        }
        const next = { ...prev, ...patch }
        if (!next.selected) {
          next.model_allowed = false
          next.report_allowed = false
        }
        return { ...f, attachmentOptions: next }
      }),
    )
  }

  function handleReferenceEnabledChange(enabled: boolean) {
    setReferenceEnabled(enabled)
    if (!enabled) {
      // 关闭后不保留也不发送逐文件权限，回到仅存档。
      setAttachmentFiles((files) =>
        files.map((f) => ({ ...f, attachmentOptions: undefined })),
      )
    }
  }

  function handleStart() {
    if (!hlrWordFile) {
      alert('请上传 SWHLR 需求文件（Word / Excel）')
      return
    }
    if (!publisherFile && !subscriberFile) {
      alert('请至少上传 Publisher Excel 或 Subscriber Excel')
      return
    }
    // 每个上传文件都必须单独选择密级（默认空值，不提供统一默认）
    const missingLevel = [
      hlrWordFile,
      publisherFile,
      subscriberFile,
      ...traceabilityFiles,
      ...attachmentFiles,
    ]
      .filter((f): f is FileItem => f !== null)
      .find((f) => !f.securityLevel)
    if (missingLevel) {
      alert(`请为上传文件「${missingLevel.name}」选择密级`)
      return
    }
    if (hlrCustomActive && !v4ControllerProfile) {
      alert('使用自定义样式时请选择系统类型')
      return
    }
    if (v4ControllerProfile === 'generic' && !hlrSchemaPayload) {
      alert('其他系统需要先完成表格样式配置')
      return
    }
    if (referenceEnabled && !v4ControllerProfile) {
      alert('启用引用解析增强时请先在解析规则中选择系统类型')
      return
    }

    const formData = new FormData()
    if (hlrWordFile.file) formData.append('hlr_word_file', hlrWordFile.file)
    if (publisherFile?.file) formData.append('eoicd_publisher_file', publisherFile.file)
    if (subscriberFile?.file) formData.append('eoicd_subscriber_file', subscriberFile.file)
    if (v4ControllerProfile) formData.append('controller_profile', v4ControllerProfile)
    if (hlrSchemaPayload) formData.append('hlr_schema', JSON.stringify(hlrSchemaPayload))
    // 显式传值（而不是「不传即沿用容器配置」）：容器 .env 可能已开 mock，
    // 只有显式 false 才能让顶栏开关双向可用。
    formData.append('use_mock_llm', mockMode ? 'true' : 'false')
    // 每个上传文件的密级（必选）：随任务保存，历史 / 结果页展示
    formData.append('hlr_word_file_security_level', hlrWordFile.securityLevel || '')
    if (publisherFile?.securityLevel) {
      formData.append('eoicd_publisher_file_security_level', publisherFile.securityLevel)
    }
    if (subscriberFile?.securityLevel) {
      formData.append('eoicd_subscriber_file_security_level', subscriberFile.securityLevel)
    }

    if (traceabilityFiles.length > 0) {
      traceabilityFiles.forEach((f) => {
        if (f.file) {
          formData.append('traceability_files', f.file)
          formData.append('traceability_files_security_levels', f.securityLevel || '')
        }
      })
      formData.append('enable_traceability_prefilter', 'true')
    }

    // 附件：关闭引用增强时保持旧表单（仅存档）；开启时按同序附加逐文件权限。
    const uploadableAttachments = attachmentFiles.filter((f) => f.file)
    uploadableAttachments.forEach((f) => {
      if (f.file) {
        formData.append('attachment_files', f.file)
        formData.append('attachment_files_security_levels', f.securityLevel || '')
      }
    })
    if (referenceEnabled) {
      formData.append('reference_options', JSON.stringify({ enabled: true }))
      const attachmentOptions = uploadableAttachments.map((f) => {
        const opts: AttachmentPermissions = f.attachmentOptions ?? {
          selected: false,
          model_allowed: false,
          report_allowed: false,
        }
        const selected = !!opts.selected
        return {
          selected,
          model_allowed: selected && !!opts.model_allowed,
          report_allowed: selected && !!opts.report_allowed,
        }
      })
      formData.append('attachment_files_options', JSON.stringify(attachmentOptions))
    }

    job.start(
      () => analyzeFilesV4(formData),
      (id) => getJobResultV4(id),
    )
  }

  function handleReset() {
    job.reset()
    setHlrWordFile(null)
    setPublisherFile(null)
    setSubscriberFile(null)
    setTraceabilityFiles([])
    setAttachmentFiles([])
    setReferenceEnabled(false)
    setSelectedPreviewFile(null)
    setHlrSchemaPayload(null)
    setHlrCustomActive(false)
    setHlrEditorResetKey((k) => k + 1)
  }

  /** 已终止的任务：就地续跑（后端按参数快照重启并复位取消标志），再挂回轮询 */
  function handleResume() {
    const id = job.jobId
    if (!id) return
    resumeJobV4(id)
      .then(() => job.attach(id, (jid) => getJobResultV4(jid)))
      .catch((e) => {
        console.error(e)
        alert('继续任务失败，请返回上传页重试')
      })
  }

  /** 已终止的任务：放弃（终态，不删除输入与中间产物），收尾后回到上传页 */
  function handleAbandon() {
    const id = job.jobId
    if (!id) return
    abandonJobV4(id)
      .then(() => handleReset())
      .catch((e) => {
        console.error(e)
        alert('放弃任务失败，请返回上传页操作')
      })
  }

  // 错误视图的公共入参：诊断卡片与「复制诊断信息」按钮共用同一份
  const diagProps: ErrorDiagnosticsProps = {
    error: job.error,
    jobId: job.jobId,
    taskType: 'correctness',
    mockMode: job.mock,
    jobStatus: job.jobStatus,
    lines: logLines,
  }

  return (
    <div className="page">
      <WorkflowSteps pageState={job.pageState} />

      {job.pageState === 'upload' && (
        <>
          <InterruptedTasks taskType="correctness" onOpen={handleOpenTask} />
          <CorrectnessFileUpload
            onFileSecurityLevelChange={handleFileSecurityLevelChange}
            hlrWordFile={hlrWordFile}
            eoicdPublisherFile={publisherFile}
            eoicdSubscriberFile={subscriberFile}
            traceabilityFiles={traceabilityFiles}
            attachmentFiles={attachmentFiles}
            referenceEnabled={referenceEnabled}
            onReferenceEnabledChange={handleReferenceEnabledChange}
            onAttachmentOptionsChange={handleAttachmentOptionsChange}
            selectedPreviewFile={selectedPreviewFile}
            onHlrWordChange={(f) => { setHlrWordFile(f); if (f) setSelectedPreviewFile(f) }}
            onEoicdPublisherChange={(f) => { setPublisherFile(f); if (f) setSelectedPreviewFile(f) }}
            onEoicdSubscriberChange={(f) => { setSubscriberFile(f); if (f) setSelectedPreviewFile(f) }}
            onTraceabilityChange={(files) => {
              setTraceabilityFiles(files)
              if (files.length > 0) setSelectedPreviewFile(files[files.length - 1])
            }}
            onAttachmentChange={setAttachmentFiles}
            onPreviewSelect={setSelectedPreviewFile}
          />
          {/* 解析规则：系统类型与表格样式合并在同一张卡片内选择。
              controller_profile 取值与 backend/api/v4/coverage.py 的
              ALLOWED_CONTROLLER_PROFILES 一致：ams / fgmc / hscu / rpdu / generic。 */}
          <HlrSchemaEditor
            key={hlrEditorResetKey}
            hlrFile={hlrWordFile?.file ?? null}
            controllerProfile={v4ControllerProfile}
            onControllerProfileChange={setV4ControllerProfile}
            onChange={setHlrSchemaPayload}
            onCustomActiveChange={setHlrCustomActive}
          />
          <div className="action-bar">
            <button className="btn btn--secondary btn--large" onClick={handleReset}>
              清空全部
            </button>
            <button className="btn btn--primary btn--large" onClick={handleStart}>
              开始处理
            </button>
          </div>
        </>
      )}

      {job.pageState === 'processing' && (
        <TaskProgressBoard
          taskType="correctness"
          progress={job.progress}
          stage={job.stage}
          stageIndex={job.stageIndex}
          stageTotal={job.stageTotal}
          caseIndex={job.caseIndex}
          caseTotal={job.caseTotal}
          resumed={job.resumed}
          reuse={job.reuse}
          resumedHint="中断恢复执行，已完成的判定结果将直接复用，不重复调用模型"
          tokenUsage={job.tokenUsage}
          mock={job.mock}
          lines={logLines}
          truncated={logTruncated}
          createdAt={job.createdAt}
          onCancel={job.jobId !== null ? job.cancel : undefined}
          cancelRequested={job.cancelRequested}
          onForceCancel={job.jobId !== null ? job.forceCancel : undefined}
          forceCancelAvailable={job.forceCancelAvailable}
        />
      )}

      {job.pageState === 'success' && job.resultData && (
        <>
          {job.mock && (
            <div className="mock-banner mock-banner--inline">
              本次任务运行于 MOCK 模式：以下为模拟数据，不可用于验收。
            </div>
          )}
          <CorrectnessResultView
            data={job.resultData}
            jobId={job.resultData.job_id}
            onNewTask={handleReset}
            mock={job.mock}
          />
        </>
      )}

      {job.pageState === 'error' && (
        <div className="error-state">
          <div className="error-icon">
            {job.jobStatus === 'canceled' ? <CircleStop size={56} /> : <TriangleAlert size={56} />}
          </div>
          <h3 className="error-title">
            {job.jobStatus === 'canceled' ? '任务已终止' : '处理失败'}
          </h3>
          <p className="error-message">{job.errorMessage}</p>
          <ErrorDiagnostics {...diagProps} />
          <div className="error-state__actions">
            {job.jobStatus === 'canceled' ? (
              <>
                <button className="btn btn--primary" onClick={handleResume}>
                  继续执行
                </button>
                <button className="btn btn--secondary" onClick={handleAbandon}>
                  放弃
                </button>
              </>
            ) : (
              <button className="btn btn--new" onClick={handleReset}>
                重新尝试
              </button>
            )}
            <DiagnosticsCopyButton {...diagProps} />
            {job.jobId && (
              <a
                className="btn btn--ghost"
                href={getJobLogDownloadUrlV4(job.jobId)}
                download
              >
                <Download size={15} aria-hidden="true" />
                下载运行日志
              </a>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
