import { useEffect, useRef, useState } from 'react'
import { ApiError, cancelJobV4, forceCancelJobV4, getJobStatusV4 } from '../api'
import type { PageState, V4JobError, V4JobStatus } from '../types'

const POLL_INTERVAL_MS = 5000

/**
 * 点了「终止」多久之后放出「强制终止」。
 *
 * 协作式终止要等管线跑到检查点；正常情况是秒级，超过这个时间说明管线卡在
 * 没有检查点的地方（例如报告生成的长循环），此时才需要强制终止兜底。
 * 立刻放出按钮会让用户习惯性点它，丢掉「协作式终止优先」这个前提。
 */
const FORCE_CANCEL_AFTER_MS = 15000
/**
 * 前端等待上限。
 *
 * 原实现是 MAX_RETRIES=120 × 10s = 20 分钟，超时后进错误页且 errorMessage 为空，
 * 与「后端真的失败」在 UI 上完全同形 —— 这正是问题 5 的第二条根因。改为按时间
 * 上限，并在超时文案里明确写出「任务可能仍在服务器上运行」。
 */
const POLL_DEADLINE_MS = 6 * 60 * 60 * 1000

/**
 * 提交失败时的展示文案：ApiError 的 message 是响应原文，HTTPException 的
 * 响应是 {"detail":"..."}；优先展示 detail（例如账号并发配额的 429 提示）。
 */
function toSubmitErrorMessage(err: unknown): string {
  if (!(err instanceof Error)) return '提交任务失败'
  try {
    const body = JSON.parse(err.message) as { detail?: unknown }
    if (typeof body.detail === 'string' && body.detail.trim()) return body.detail
  } catch {
    // 非 JSON 错误，按原文返回
  }
  return err.message || '提交任务失败'
}

export interface AnalysisJobState<T> {
  pageState: PageState
  progress: string
  stage: string
  stageIndex: number
  stageTotal: number
  caseIndex: number
  caseTotal: number
  /** 恢复运行标记 / 实时复用计数（按模型调用次数计） */
  resumed: boolean
  reuse: { reused: number; rerun: number } | null
  resultData: T | null
  /** 后端返回的结构化失败信息；前端等待超时时为 null（两者语义不同，不可混同） */
  error: V4JobError | null
  errorMessage: string
  /** 本次运行是否为 MOCK 模式（结果页据此提示「不可用于验收」） */
  mock: boolean
  jobId: string | null
  jobStatus: V4JobStatus | null
  /** 任务创建时间（ISO）；用于续跑任务计算准确的任务时长 */
  createdAt: string | null
  /** 已请求终止，等待管线在检查点停止 */
  cancelRequested: boolean
  /** 已请求终止且迟迟没停住 —— 此时才允许「强制终止」 */
  forceCancelAvailable: boolean
  /** 累计 token 用量；null = 该任务未统计（旧任务）或尚未拿到第一个值 */
  tokenUsage: number | null
  /** 任务已完成，但结果请求失败；保留观察入口，不发取消、不重新提交任务 */
  resultLoadFailed: boolean
  resultLoadRetrying: boolean
  /** 仅重新获取已完成任务的结果，不修改任务状态 */
  retryResult: () => void
  start: (
    submit: () => Promise<{ job_id: string }>,
    fetchResult: (jobId: string) => Promise<T>,
  ) => void
  /** 挂到已存在的任务上继续观察（中断任务「继续」/ 从工具入口页跳转过来）。 */
  attach: (jobId: string, fetchResult: (jobId: string) => Promise<T>) => void
  /** 请求终止当前任务（后端在步骤/case 边界停止） */
  cancel: () => void
  /** 强制终止：不等检查点，后端立即置终态并中断该任务的执行线程 */
  forceCancel: () => void
  reset: () => void
}

export function useAnalysisJob<T>(): AnalysisJobState<T> {
  const [pageState, setPageState] = useState<PageState>('upload')
  const [progress, setProgress] = useState('已提交，等待开始')
  const [stage, setStage] = useState('')
  const [stageIndex, setStageIndex] = useState(0)
  const [stageTotal, setStageTotal] = useState(0)
  const [caseIndex, setCaseIndex] = useState(0)
  const [caseTotal, setCaseTotal] = useState(0)
  const [resumed, setResumed] = useState(false)
  const [reuse, setReuse] = useState<{ reused: number; rerun: number } | null>(null)
  const [resultData, setResultData] = useState<T | null>(null)
  const [error, setError] = useState<V4JobError | null>(null)
  const [errorMessage, setErrorMessage] = useState('')
  const [mock, setMock] = useState(false)
  const [jobId, setJobId] = useState<string | null>(null)
  const [jobStatus, setJobStatus] = useState<V4JobStatus | null>(null)
  const [createdAt, setCreatedAt] = useState<string | null>(null)
  const [cancelRequested, setCancelRequested] = useState(false)
  const [forceCancelAvailable, setForceCancelAvailable] = useState(false)
  const [tokenUsage, setTokenUsage] = useState<number | null>(null)
  const [resultLoadFailed, setResultLoadFailed] = useState(false)
  const [resultLoadRetrying, setResultLoadRetrying] = useState(false)

  /** 每次重新开始/挂接/清空递增；旧请求返回即使晚到也不能改写当前页面。 */
  const runSeqRef = useRef(0)
  const resultFetchRef = useRef<((jobId: string) => Promise<T>) | null>(null)
  const resultRetryInFlightRef = useRef(false)
  const timerRef = useRef<number | null>(null)
  const forceTimerRef = useRef<number | null>(null)
  /** 本次运行是否已经发过强制终止。发过之后不再布防计时器，
   *  否则轮询每隔一轮就把按钮重新放出来，用户再点只会拿到 409。 */
  const forceSentRef = useRef(false)
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current)
        timerRef.current = null
      }
      if (forceTimerRef.current !== null) {
        clearTimeout(forceTimerRef.current)
        forceTimerRef.current = null
      }
    }
  }, [])

  function clearTimer() {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
    if (forceTimerRef.current !== null) {
      clearTimeout(forceTimerRef.current)
      forceTimerRef.current = null
    }
  }

  function clearProgress() {
    runSeqRef.current += 1
    resultFetchRef.current = null
    resultRetryInFlightRef.current = false
    setResultLoadFailed(false)
    setResultLoadRetrying(false)
    setProgress('已提交，等待开始')
    setStage('')
    setStageIndex(0)
    setStageTotal(0)
    setCaseIndex(0)
    setCaseTotal(0)
    setResumed(false)
    setReuse(null)
    setError(null)
    setErrorMessage('')
    setResultData(null)
    setMock(false)
    setJobId(null)
    setJobStatus(null)
    setCreatedAt(null)
    setCancelRequested(false)
    setForceCancelAvailable(false)
    setTokenUsage(null)
    forceSentRef.current = false
  }

  function reset() {
    clearTimer()
    setPageState('upload')
    clearProgress()
  }

  /** 后端失败 / 已取消 / 中断 —— 一律用结构化信息填充错误页。 */
  function failWith(
    status: V4JobStatus,
    structured: V4JobError | null,
    fallbackMessage: string,
  ) {
    setJobStatus(status)
    setError(structured)
    setErrorMessage(structured?.title || structured?.message || fallbackMessage)
    setPageState('error')
  }

  function start(
    submit: () => Promise<{ job_id: string }>,
    fetchResult: (jobId: string) => Promise<T>,
  ) {
    clearTimer()
    clearProgress()
    const seq = runSeqRef.current
    resultFetchRef.current = fetchResult
    setPageState('processing')

    submit()
      .then((res) => {
        if (!mountedRef.current || runSeqRef.current !== seq) return
        setJobId(res.job_id)
        poll(res.job_id, fetchResult, seq)
      })
      .catch((err) => {
        console.error(err)
        if (mountedRef.current && runSeqRef.current === seq) {
          setErrorMessage(toSubmitErrorMessage(err))
          setPageState('error')
        }
      })
  }

  function attach(id: string, fetchResult: (jobId: string) => Promise<T>) {
    clearTimer()
    clearProgress()
    const seq = runSeqRef.current
    resultFetchRef.current = fetchResult
    setPageState('processing')
    setJobId(id)
    setProgress('正在连接任务…')
    poll(id, fetchResult, seq)
  }

  /** 布防「强制终止」计时器；已布防则不动（见 forceTimerRef 注释）。 */
  function scheduleForceCancel() {
    if (forceSentRef.current) return
    if (forceTimerRef.current !== null) return
    forceTimerRef.current = window.setTimeout(() => {
      forceTimerRef.current = null
      if (mountedRef.current) setForceCancelAvailable(true)
    }, FORCE_CANCEL_AFTER_MS)
  }

  function cancel() {
    const id = jobId
    if (!id || resultLoadFailed) return
    const seq = runSeqRef.current
    setCancelRequested(true)          // 乐观置位：按钮立即变「正在终止…」
    scheduleForceCancel()
    cancelJobV4(id).catch((e) => {
      console.error(e)
      if (mountedRef.current && runSeqRef.current === seq) setCancelRequested(false)
    })
  }

  function forceCancel() {
    const id = jobId
    if (!id || resultLoadFailed) return
    const seq = runSeqRef.current
    // 只停「强制终止」自己的计时器，**不能**动轮询计时器：终止后的最终状态
    // 由后端置位，前端要靠下一次轮询才会翻到「已终止」页
    if (forceTimerRef.current !== null) {
      clearTimeout(forceTimerRef.current)
      forceTimerRef.current = null
    }
    forceSentRef.current = true
    setForceCancelAvailable(false)
    forceCancelJobV4(id).catch((e) => {
      console.error(e)
      if (mountedRef.current && runSeqRef.current === seq) {
        // 请求没发出去（网络/409）：把按钮放回去让用户能重试
        forceSentRef.current = false
        setForceCancelAvailable(true)
      }
    })
  }

  /** 拉取已完成任务的结果。失败只进入结果重试态；同一时刻最多一个获取请求。 */
  async function loadCompletedResult(
    id: string,
    fetchResult: (jobId: string) => Promise<T>,
    seq: number,
    isRetry: boolean,
  ) {
    const active = () => mountedRef.current && runSeqRef.current === seq
    if (!active() || resultRetryInFlightRef.current) return
    resultRetryInFlightRef.current = true
    if (isRetry) setResultLoadRetrying(true)
    try {
      const result = await fetchResult(id)
      if (!active()) return
      setResultData(result)
      setResultLoadFailed(false)
      setResultLoadRetrying(false)
      setPageState('success')
    } catch (e) {
      console.error('Failed to fetch results:', e)
      if (!active()) return
      setResultData(null)
      setResultLoadFailed(true)
      setResultLoadRetrying(false)
    } finally {
      if (active()) resultRetryInFlightRef.current = false
    }
  }

  function retryResult() {
    const id = jobId
    const fetchResult = resultFetchRef.current
    if (!id || !fetchResult || !resultLoadFailed || resultRetryInFlightRef.current) return
    void loadCompletedResult(id, fetchResult, runSeqRef.current, true)
  }

  function poll(id: string, fetchResult: (jobId: string) => Promise<T>, seq: number) {
    const deadline = Date.now() + POLL_DEADLINE_MS
    const active = () => mountedRef.current && runSeqRef.current === seq

    const check = async () => {
      if (!active()) return
      try {
        const status = await getJobStatusV4(id)
        if (!active()) return
        if (status.message) setProgress(status.message)
        if (status.stage) setStage(status.stage)
        // 这几个字段后端是 Optional[...]，会回 null；必须用 != null 同时挡掉
        // null 与 undefined（写成 !== undefined 会把 null 放行进来）
        if (status.stage_index != null) setStageIndex(status.stage_index)
        if (status.stage_total != null) setStageTotal(status.stage_total)
        if (status.case_index != null) setCaseIndex(status.case_index)
        if (status.case_total != null) setCaseTotal(status.case_total)
        if (status.resumed === true) setResumed(true)
        setMock(status.mock === true)
        setJobStatus(status.status)
        if (status.created_at) setCreatedAt(status.created_at)
        const requested = status.cancel_requested === true
        setCancelRequested(requested)
        // 后端已经在终止中（例如刷新页面后挂到任务上）：同样要给出强制终止兜底，
        // 否则「终止中但停不下来」的任务在前端没有任何出口
        if (requested) scheduleForceCancel()
        setReuse(status.reuse ?? null)
        // 只有拿到值才覆盖：旧任务（null）不能把运行中已显示的数字抹掉
        if (status.token_usage != null) setTokenUsage(status.token_usage.total_tokens)

        if (status.status === 'completed') {
          // 完成状态已确认，不再轮询；结果载入失败由页面上的重试按钮恢复。
          await loadCompletedResult(id, fetchResult, seq, false)
        } else if (status.status === 'failed') {
          if (active()) failWith('failed', status.error, '任务在后端执行失败')
        } else if (status.status === 'canceled') {
          if (active()) failWith('canceled', status.error, '任务已被终止')
        } else if (status.status === 'interrupted' || status.status === 'abandoned') {
          // 进程曾关闭（或用户已放弃）：立即停止轮询，回到上传页由用户选择继续/放弃
          if (active()) {
            failWith(
              status.status,
              status.error,
              status.status === 'interrupted'
                ? '任务已中断（程序曾关闭）。请返回上传页选择「继续」或「放弃」该任务。'
                : '该任务已被放弃。',
            )
          }
        } else if (Date.now() < deadline) {
          if (active()) timerRef.current = window.setTimeout(check, POLL_INTERVAL_MS)
        } else {
          // 前端放弃轮询 ≠ 任务失败：必须与后端失败明确区分
          if (active()) {
            setError(null)
            setErrorMessage(
              '前端等待已超时（6 小时）。任务可能仍在服务器上运行，' +
              '请稍后回到任务列表查看；也可在任务详情中查看日志判断进度。',
            )
            setPageState('error')
          }
        }
      } catch (e) {
        // 任务不存在（后端重启且该任务未留下可恢复记录）→ 立即报错，不再空转
        if (e instanceof ApiError && e.status === 404) {
          if (active()) {
            setError(null)
            setErrorMessage('任务已不存在（服务可能已重启）。请重新提交或从任务列表继续。')
            setPageState('error')
          }
          return
        }
        if (Date.now() < deadline) {
          if (active()) timerRef.current = window.setTimeout(check, POLL_INTERVAL_MS)
        } else {
          if (active()) {
            setError(null)
            setErrorMessage(
              '与服务器连接持续失败（6 小时内未能获取任务状态）。' +
              '请检查网络或联系管理员查看服务器状态。',
            )
            setPageState('error')
          }
        }
      }
    }
    check()
  }

  return {
    pageState,
    progress,
    stage,
    stageIndex,
    stageTotal,
    caseIndex,
    caseTotal,
    resumed,
    reuse,
    resultData,
    error,
    errorMessage,
    mock,
    jobId,
    jobStatus,
    createdAt,
    cancelRequested,
    forceCancelAvailable,
    tokenUsage,
    resultLoadFailed,
    resultLoadRetrying,
    retryResult,
    start,
    attach,
    cancel,
    forceCancel,
    reset,
  }
}
