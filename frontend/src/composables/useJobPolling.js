const SUCCESS_STATUSES = new Set(['succeeded', 'completed'])
const FAILURE_STATUSES = new Set(['failed', 'cancelled', 'canceled'])

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/**
 * 轮询一个异步任务直到成功、失败或超时。
 * fetcher(jobId) 返回 { data: job } 或 job。
 */
export async function pollJob(fetcher, jobId, { timeoutMs = 120000, intervalMs = 1000 } = {}) {
  if (!jobId) throw new Error('缺少任务 id')
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    const payload = await fetcher(jobId)
    const job = payload?.data || payload
    if (SUCCESS_STATUSES.has(job?.status)) return job
    if (FAILURE_STATUSES.has(job?.status)) {
      throw new Error(job.error?.message || '任务执行失败')
    }
    await sleep(intervalMs)
  }
  throw new Error('任务超时，请稍后重试')
}
