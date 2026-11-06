import { request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * DetectionView（检测执行 / 结果）的接口层。
 *
 * 检测图直接来自当前套件的待测图，一张图一条记录，任务按提交顺序串行执行。
 */
export const detectionViewApi = {
  listImages(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/images${toQuery(params)}`)
  },

  /** 套件内已有图片检测：三选一 { image_id } / { preparation_id } / { capture_ids } */
  createJob(kitId, payload) {
    return request(`/kits/${id(kitId)}/detection-jobs`, { method: 'POST', body: payload })
  },

  getJob(jobId) {
    return request(`/detection-jobs/${id(jobId)}`)
  },

  listRecords(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/detection-records${toQuery(params)}`)
  },

  /** 记录详情：摘要 + 当时的完整报告快照。 */
  getRecord(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/${id(recordId)}`)
  },
}
