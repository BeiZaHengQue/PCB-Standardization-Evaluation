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

  /** 删除进回收站，7 天内可还原；二次确认后调用。 */
  deleteRecord(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/${id(recordId)}`, { method: 'DELETE' })
  },

  /** payload: { record_ids: [...] } 或 { all: true } */
  bulkDeleteRecords(kitId, payload) {
    return request(`/kits/${id(kitId)}/detection-records/bulk-delete`, {
      method: 'POST',
      body: payload,
    })
  },

  listTrash(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/detection-records/trash${toQuery(params)}`)
  },

  restoreTrash(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/trash/${id(recordId)}/restore`, {
      method: 'POST',
    })
  },

  /** 彻底删除，物理删除，不可恢复。 */
  purgeTrash(kitId, recordId) {
    return request(`/kits/${id(kitId)}/detection-records/trash/${id(recordId)}`, {
      method: 'DELETE',
    })
  },

  /** 清空该套件回收站，物理删除。 */
  emptyTrash(kitId) {
    return request(`/kits/${id(kitId)}/detection-records/trash`, { method: 'DELETE' })
  },

  /** 仅 status=succeeded 的任务有报告。 */
  getReport(jobId) {
    return request(`/detection-jobs/${id(jobId)}/report`)
  },
}
