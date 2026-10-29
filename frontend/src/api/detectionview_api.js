import { request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * DetectionView（检测执行 / 结果）的接口层。
 * 检测任务同一套件同时只允许一个；换图提交会返回 409 detection_job_running。
 */
export const detectionViewApi = {
  getKit(kitId) {
    return request(`/kits/${id(kitId)}`)
  },

  listImages(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/images${toQuery(params)}`)
  },

  /** 三选一：{ image_id } / { preparation_id } / { capture_ids } */
  createJob(kitId, payload) {
    return request(`/kits/${id(kitId)}/detection-jobs`, { method: 'POST', body: payload })
  },

  getJob(jobId) {
    return request(`/detection-jobs/${id(jobId)}`)
  },

  getReport(jobId) {
    return request(`/detection-jobs/${id(jobId)}/report`)
  },

  /** 取消即删除；已结束任务返回 409 job_not_cancellable。 */
  cancelJob(jobId) {
    return request(`/jobs/${id(jobId)}/cancel`, { method: 'POST' })
  },
}
