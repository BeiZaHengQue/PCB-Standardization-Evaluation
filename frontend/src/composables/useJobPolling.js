const SUCCESS_STATUSES = new Set(['succeeded', 'completed'])
const FAILURE_STATUSES = new Set(['failed', 'cancelled', 'canceled'])

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('任务已取消', 'AbortError'))
      return
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      reject(new DOMException('任务已取消', 'AbortError'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

/**
 * 轮询一个异步任务直到成功、失败、超时或被取消。
 * fetcher(jobId) 返回 { data: job } 或 job。
 */
export async function pollJob(
  fetcher,
  jobId,
  { timeoutMs = 120000, intervalMs = 1000, signal } = {},
) {
  if (!jobId) throw new Error('缺少任务 id')
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    if (signal?.aborted) throw new DOMException('任务已取消', 'AbortError')
    const payload = await fetcher(jobId)
    const job = payload?.data || payload
    if (SUCCESS_STATUSES.has(job?.status)) return job
    if (FAILURE_STATUSES.has(job?.status)) {
      throw new Error(job.error?.message || '任务执行失败')
    }
    await sleep(intervalMs, signal)
  }
  throw new Error('任务超时，请稍后重试')
}
