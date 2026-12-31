import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CircleStop, Download, RefreshCw, TriangleAlert } from 'lucide-react'
import AdminTaskDiagnostics from '../components/AdminTaskDiagnostics'
import CorrectnessFileUpload from '../components/CorrectnessFileUpload'
import CorrectnessResultView from '../components/CorrectnessResultView'
import { useAuth } from '../auth/AuthContext'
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
  ApiError,
  detectHlrProfile,
  getJobLogDownloadUrlV4,
  getJobResultV4,
  resumeJobV4,
} from '../api'
import type {
  FileItem,
  HlrDetectionState,
  HlrProfileSource,
  HlrSchemaPayload,
  SecurityLevel,
  V4JobListItem,
  V4JobResultResponse,
} from '../types'

export default function CorrectnessPage() {
  const job = useAnalysisJob<V4JobResultResponse>()
  const { user } = useAuth()
  const { mockMode } = useMockMode()
  const { lines: logLines, truncated: logTruncated } = useJobLogs(job.jobId)

  const [searchParams, setSearchParams] = useSearchParams()
  const attachRef = useRef(false)
  const [hlrWordFile, setHlrWordFile] = useState<FileItem | null>(null)
  const [publisherFile, setPublisherFile] = useState<FileItem | null>(null)
  const [subscriberFile, setSubscriberFile] = useState<FileItem | null>(null)
  const [traceabilityFiles, setTraceabilityFiles] = useState<FileItem[]>([])
  // 任务附件：上传的 Word/Excel 支撑材料自动参与引用解析（无需逐项勾选）
  const [attachmentFiles, setAttachmentFiles] = useState<FileItem[]>([])
  const [selectedPreviewFile, setSelectedPreviewFile] = useState<FileItem | null>(null)
  // Reverse-pipeline only: AMS / FGMC / HSCU / RPDU / generic controller profile.
  // Forward (Completeness) analysis does not use this selector.
  const [v4ControllerProfile, setV4ControllerProfile] = useState<string>('')
  // 系统类型来源：自动预填可被手动选择覆盖，手动选择优先于异步识别结果。
  const [profileSource, setProfileSource] = useState<HlrProfileSource>('none')
  const profileSourceRef = useRef<HlrProfileSource>('none')
  const [profileDetection, setProfileDetection] = useState<HlrDetectionState>({
    phase: 'idle',
  })
  const detectionReqRef = useRef(0)
  const detectionFileIdRef = useRef<string | null>(null)
  // 自定义样式是否处于激活状态：与 hlrSchemaPayload 分开，避免「配置不完整
  // （payload 为 null）」被误判为「未使用自定义样式」。
  const [hlrCustomActive, setHlrCustomActive] = useState(false)
  // 自定义 HLR 表格样式引用（完整配置 / template_id / schema_id），随请求提交。
  const [hlrSchemaPayload, setHlrSchemaPayload] = useState<HlrSchemaPayload | null>(null)
  // 「清空全部」时递增：即使当前没有 HLR 文件（hlrFile 保持 null、effect 不会重跑），
  // 也能强制重挂载样式编辑器，让组件内的选择/字段/试解析结果一并清空。
  const [hlrEditorResetKey, setHlrEditorResetKey] = useState(0)

  function applyProfileSource(next: HlrProfileSource) {
    profileSourceRef.current = next
    setProfileSource(next)
  }

  function handleControllerProfileChange(value: string, source: HlrProfileSource) {
    setV4ControllerProfile(value)
    applyProfileSource(source)
  }

  function describeDetectionError(error: unknown): string {
    if (error instanceof ApiError) {
      try {
        const body = JSON.parse(error.message) as { detail?: unknown }
        if (typeof body.detail === 'string' && body.detail.trim()) {
          return body.detail
        }
        if (Array.isArray(body.detail)) {
          return '上传文件校验失败，请确认文件为有效的 .docx / .xlsx'
        }
      } catch {
        // 非 JSON 错误体：按状态码给出可读文案
      }
      if (error.status === 413) {
        return '文件过大，请上传不超过 50 MB 的 HLR 文件'
      }
      if (error.status === 422) {
        return '无法解析该 HLR 文件，请确认文件为有效的 .docx / .xlsx'
      }
      return '请稍后重试'
    }
    return '请检查网络后重试'
  }

  function startProfileDetection(file: File) {
    const reqId = ++detectionReqRef.current
    setProfileDetection({ phase: 'detecting' })
    detectHlrProfile(file)
      .then((result) => {
        if (reqId !== detectionReqRef.current) return
        if (result.status === 'resolved' && result.recommended) {
          setProfileDetection({ phase: 'resolved', result })
        } else if (result.status === 'ambiguous') {
          setProfileDetection({ phase: 'ambiguous', result })
        } else {
          setProfileDetection({ phase: 'unknown', result })
        }
      })
      .catch((error) => {
        if (reqId !== detectionReqRef.current) return
        setProfileDetection({ phase: 'error', message: describeDetectionError(error) })
      })
  }

  function handleRetryDetection() {
    const file = hlrWordFile?.file
    if (!file) return
    if (profileSourceRef.current === 'auto') {
      applyProfileSource('none')
      setV4ControllerProfile('')
    }
    startProfileDetection(file)
  }

  // HLR 文件新增 / 替换 / 移除时触发上传前识别。手动选择优先：保留用户选择，
  // 仅继续识别作为非阻塞建议；自动预填值在换文件或移除文件时清空。
  useEffect(() => {
    const file = hlrWordFile?.file ?? null
    const fileId = hlrWordFile?.id ?? null
    if (detectionFileIdRef.current === fileId) return
    detectionFileIdRef.current = fileId
    detectionReqRef.current += 1
    if (!file) {
      setProfileDetection({ phase: 'idle' })
      if (profileSourceRef.current === 'auto') {
        applyProfileSource('none')
        setV4ControllerProfile('')
      }
      return
    }
    if (profileSourceRef.current === 'auto') {
      applyProfileSource('none')
      setV4ControllerProfile('')
    }
    startProfileDetection(file)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hlrWordFile?.id, hlrWordFile?.file])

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
    if (!v4ControllerProfile) {
      // 引用解析默认开启，后端需要显式系统类型才能按 profile 解析引用。
      const message =
        profileDetection.phase === 'detecting'
          ? '正在识别系统类型，请稍候或手动选择系统类型'
          : hlrCustomActive
            ? '使用自定义样式时请选择系统类型'
            : '请先在解析规则中选择系统类型'
      alert(message)
      return
    }
    if (v4ControllerProfile === 'generic' && !hlrSchemaPayload) {
      alert('其他系统需要先完成表格样式配置')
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

    // 附件：上传后自动参与引用解析、模型与报告展示，前端无需逐文件授权。
    const uploadableAttachments = attachmentFiles.filter((f) => f.file)
    uploadableAttachments.forEach((f) => {
      if (f.file) {
        formData.append('attachment_files', f.file)
        formData.append('attachment_files_security_levels', f.securityLevel || '')
      }
    })
    formData.append('reference_options', JSON.stringify({ enabled: true }))
    formData.append(
      'attachment_files_options',
      JSON.stringify(
        uploadableAttachments.map(() => ({
          selected: true,
          model_allowed: true,
          report_allowed: true,
        })),
      ),
    )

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
    setSelectedPreviewFile(null)
    setHlrSchemaPayload(null)
    setHlrCustomActive(false)
    detectionReqRef.current += 1
    detectionFileIdRef.current = null
    setProfileDetection({ phase: 'idle' })
    applyProfileSource('none')
    setV4ControllerProfile('')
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
            profileSource={profileSource}
            detectionState={profileDetection}
            onControllerProfileChange={handleControllerProfileChange}
            onRetryDetection={handleRetryDetection}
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

      {job.pageState === 'processing' && job.resultLoadFailed && (
        <section className="tv-result-retry" role="alert">
          <TriangleAlert size={24} aria-hidden="true" />
          <div>
            <h2>结果加载失败</h2>
            <p>任务已完成，但分析结果加载失败，请重试。</p>
            <button
              type="button"
              className="btn btn--primary"
              onClick={job.retryResult}
              disabled={job.resultLoadRetrying}
            >
              <RefreshCw size={15} className={job.resultLoadRetrying ? 'tv-spin' : undefined} aria-hidden="true" />
              {job.resultLoadRetrying ? '正在重新加载…' : '重新加载结果'}
            </button>
          </div>
        </section>
      )}

      {job.pageState === 'processing' && !job.resultLoadFailed && (
        <>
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
          <div className="action-bar" style={{ marginTop: 16, alignItems: 'center' }}>
            <span style={{ fontSize: 13, color: '#666' }}>
              当前任务会在后台继续运行，可在「未完成的任务」中查看进度；可继续新建任务，任务将自动排队。
            </span>
            <button className="btn btn--secondary" onClick={handleReset}>
              新建任务
            </button>
          </div>
        </>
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
          {user?.is_admin === true && <AdminTaskDiagnostics jobId={job.resultData.job_id} />}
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
