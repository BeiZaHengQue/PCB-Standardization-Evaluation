import { request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * DetectionView（检测执行 / 结果）的接口层。
 *
 * 检测入口统一从待测池进图：一张图一条记录，任务排成一队串行执行。
 * 池里那张在检测成功后才删，失败保留可原样重新提交。
 */
export const detectionViewApi = {
  getKit(kitId) {
    return request(`/kits/${id(kitId)}`)
  },

  listImages(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/images${toQuery(params)}`)
  },

  /** 待测池选图检测：返回 { jobs: [{ inbox_file_id, job_id, status, deduplicated }] } */
  createFromInbox(kitId, imageIds) {
    return request(`/kits/${id(kitId)}/detection-jobs/from-inbox`, {
      method: 'POST',
      body: { image_ids: imageIds },
    })
  },

  /** 套件内已有图片检测：三选一 { image_id } / { preparation_id } / { capture_ids } */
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

  listRecords(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/detection-records${toQuery(params)}`)
  },

  /** 记录详情：摘要 + 当时的完整报告快照。 */
  getRecord(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/${id(recordId)}`)
  },

  /** 删除记录：连同记录目录移入回收站，保留期内可还原。 */
  removeRecord(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/${id(recordId)}`, {
      method: 'DELETE',
    })
  },
}
