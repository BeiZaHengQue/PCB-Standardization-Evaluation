import { request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * ReportsView / 报告详情的接口层。
 * 检测记录按套件隔离，所以所有方法都带 kitId；历史结果不要用 /jobs 列表拼。
 */
export const reportsViewApi = {
  listRecords(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/detection-records${toQuery(params)}`)
  },

  getRecord(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/${id(recordId)}`)
  },

  getReview(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/${id(recordId)}/review`)
  },

  submitReview(kitId, recordId, items) {
    return request(`/kits/${id(kitId)}/detection-records/${id(recordId)}/review`, {
      method: 'POST',
      body: { items },
    })
  },
}
