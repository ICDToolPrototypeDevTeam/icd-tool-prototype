import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CircleStop, Download, TriangleAlert } from 'lucide-react'
import CompletenessFileUpload from '../components/CompletenessFileUpload'
import CompletenessResultView from '../components/CompletenessResultView'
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
  analyzeCompletenessV4,
  getForwardJobResultV4,
  getJobLogDownloadUrlV4,
  resumeJobV4,
} from '../api'
import type { FileItem, ForwardAnalysisMode, SecurityLevel, V4ForwardJobResultResponse, V4JobListItem } from '../types'

export default function CompletenessPage() {
  const job = useAnalysisJob<V4ForwardJobResultResponse>()
  const { mockMode } = useMockMode()
  const { lines: logLines, truncated: logTruncated } = useJobLogs(job.jobId)

  const [searchParams, setSearchParams] = useSearchParams()
  const attachRef = useRef(false)
  const [hlrWordFile, setHlrWordFile] = useState<FileItem | null>(null)
  const [publisherFile, setPublisherFile] = useState<FileItem | null>(null)
  const [subscriberFile, setSubscriberFile] = useState<FileItem | null>(null)
  // 追溯表：单槽多文件（0-N）；几张、各是什么表由后端/正向树识别（AMS 2 张 / EPS 3 张）
  const [traceFiles, setTraceFiles] = useState<FileItem[]>([])
  const [analysisMode, setAnalysisMode] = useState<ForwardAnalysisMode>('full')
  const [selectedPreviewFile, setSelectedPreviewFile] = useState<FileItem | null>(null)
  // 系统类型（正向项目）：'' = 自动识别（后端按上传文件名判定，见 app/forward/projects.py）
  const [systemType, setSystemType] = useState<string>('')

  function handleModeChange(mode: ForwardAnalysisMode) {
    setAnalysisMode(mode)
    // 切换到全量分析时清空追溯表（全量模式不提交追溯表）
    if (mode === 'full') {
      setTraceFiles([])
    }
  }

  // 从工具入口页带 ?job=<id> 跳转过来时自动挂到该任务上（StrictMode 下 effect 会跑两次，用 ref 防重入）
  useEffect(() => {
    const resumeId = searchParams.get('job')
    if (!resumeId || attachRef.current) return
    attachRef.current = true
    setSearchParams({}, { replace: true })
    job.attach(resumeId, (id) => getForwardJobResultV4(id))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, setSearchParams])

  function handleOpenTask(item: V4JobListItem) {
    job.attach(item.job_id, (id) => getForwardJobResultV4(id))
  }

  /** 按文件 id 更新该文件的密级（单文件槽与多文件列表都查一遍） */
  function handleFileSecurityLevelChange(fileId: string, level: SecurityLevel | '') {
    const patch = (f: FileItem | null) =>
      f && f.id === fileId ? { ...f, securityLevel: level } : f
    setHlrWordFile(patch)
    setPublisherFile(patch)
    setSubscriberFile(patch)
    setTraceFiles((files) =>
      files.map((f) => (f.id === fileId ? { ...f, securityLevel: level } : f)),
    )
    setSelectedPreviewFile(patch)
  }

  function handleStart() {
    if (!hlrWordFile) {
      alert('请上传 HLR 需求文件（Word/Excel）')
      return
    }
    if (!publisherFile && !subscriberFile) {
      alert('请至少上传 Publisher Excel 或 Subscriber Excel')
      return
    }
    // 追溯模式至少一张追溯表；张数与类型不做限制（识别交给正向树，EPS 需 3 张）
    if (analysisMode === 'trace' && traceFiles.length === 0) {
      alert('追溯范围分析至少上传一张追溯表')
      return
    }
    // 每个上传文件都必须单独选择密级（默认空值，不提供统一默认）
    const missingLevel = [
      hlrWordFile,
      publisherFile,
      subscriberFile,
      ...traceFiles,
    ]
      .filter((f): f is FileItem => f !== null)
      .find((f) => !f.securityLevel)
    if (missingLevel) {
      alert(`请为上传文件「${missingLevel.name}」选择密级`)
      return
    }

    const formData = new FormData()
    if (hlrWordFile.file) formData.append('hlr_word_file', hlrWordFile.file)
    if (publisherFile?.file) formData.append('eoicd_publisher_file', publisherFile.file)
    if (subscriberFile?.file) formData.append('eoicd_subscriber_file', subscriberFile.file)
    // 单字段多文件：同名字段重复提交，后端 trace_files: list[UploadFile] 接收
    traceFiles.forEach((f) => {
      if (f.file) {
        formData.append('trace_files', f.file)
        formData.append('trace_files_security_levels', f.securityLevel || '')
      }
    })
    // 注意：不向接口提交 analysis_mode，后端按追溯表上传情况自动判定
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
    // 系统类型（空串 = 自动识别）；后端 422 时提示用户显式选择
    if (systemType) formData.append('controller_profile', systemType)

    job.start(
      () => analyzeCompletenessV4(formData),
      (id) => getForwardJobResultV4(id),
    )
  }

  function handleReset() {
    job.reset()
    setHlrWordFile(null)
    setPublisherFile(null)
    setSubscriberFile(null)
    setTraceFiles([])
    setAnalysisMode('full')
    setSelectedPreviewFile(null)
    setSystemType('')
  }

  /** 已终止的任务：就地续跑（后端按参数快照重启并复位取消标志），再挂回轮询 */
  function handleResume() {
    const id = job.jobId
    if (!id) return
    resumeJobV4(id)
      .then(() => job.attach(id, (jid) => getForwardJobResultV4(jid)))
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
    taskType: 'completeness',
    mockMode: job.mock,
    jobStatus: job.jobStatus,
    lines: logLines,
  }

  return (
    <div className="page">
      <WorkflowSteps pageState={job.pageState} />

      {job.pageState === 'upload' && (
        <>
          <InterruptedTasks taskType="completeness" onOpen={handleOpenTask} />
          <CompletenessFileUpload
            onFileSecurityLevelChange={handleFileSecurityLevelChange}
            hlrWordFile={hlrWordFile}
            eoicdPublisherFile={publisherFile}
            eoicdSubscriberFile={subscriberFile}
            traceFiles={traceFiles}
            analysisMode={analysisMode}
            selectedPreviewFile={selectedPreviewFile}
            onHlrWordChange={(f) => { setHlrWordFile(f); if (f) setSelectedPreviewFile(f) }}
            onEoicdPublisherChange={(f) => { setPublisherFile(f); if (f) setSelectedPreviewFile(f) }}
            onEoicdSubscriberChange={(f) => { setSubscriberFile(f); if (f) setSelectedPreviewFile(f) }}
            onTraceFilesChange={setTraceFiles}
            onAnalysisModeChange={handleModeChange}
            onPreviewSelect={setSelectedPreviewFile}
          />
          {/* 系统类型 selector — forward pipeline only.
              Values come from backend/forward/common/projects.py (ams/eps/fgmc/hscu);
              empty = auto-detect from uploaded file names. */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginTop: 16, marginBottom: 16 }}>
            <span style={{ fontSize: 14, color: '#555' }}>系统类型：</span>
            <select
              value={systemType}
              onChange={(e) => setSystemType(e.target.value)}
              style={{
                padding: '6px 12px',
                borderRadius: 6,
                border: '1px solid #ddd',
                fontSize: 14,
                minWidth: 160,
              }}
            >
              <option value="">自动识别</option>
              <option value="ams">空气管理系统 (AMS)</option>
              <option value="eps">配电系统（EPS）</option>
              <option value="fgmc">燃油系统 (FGMC)</option>
              <option value="hscu">液压系统 (HSCU)</option>
            </select>
            <span style={{ fontSize: 12, color: '#888' }}>（默认自动识别；无法识别时请显式选择）</span>
          </div>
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
        <>
          <TaskProgressBoard
            taskType="completeness"
            progress={job.progress}
            stage={job.stage}
            stageIndex={job.stageIndex}
            stageTotal={job.stageTotal}
            caseIndex={job.caseIndex}
            caseTotal={job.caseTotal}
            resumed={job.resumed}
            reuse={job.reuse}
            resumedHint="中断恢复执行，已完成的检查结果将直接复用，不重复调用模型"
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
          <CompletenessResultView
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
