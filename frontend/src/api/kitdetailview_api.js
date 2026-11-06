import { request, toFormData, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * KitDetailView（套件详情）的接口层。
 * 负责套件本身、图片、板面处理、标准模板与发布/下线；
 * 标注走 annotateview_api，检测记录走 reportsview_api。
 */
export const kitDetailViewApi = {
  getKit(kitId) {
    return request(`/kits/${id(kitId)}`)
  },

  updateKit(kitId, payload) {
    return request(`/kits/${id(kitId)}`, { method: 'PATCH', body: payload })
  },

  deleteKit(kitId) {
    return request(`/kits/${id(kitId)}`, { method: 'DELETE' })
  },

  publish(kitId) {
    return request(`/kits/${id(kitId)}/publish`, { method: 'POST' })
  },

  unpublish(kitId) {
    return request(`/kits/${id(kitId)}/unpublish`, { method: 'POST' })
  },

  listImages(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/images${toQuery(params)}`)
  },

  uploadStandardImage(kitId, file, { autoAnnotate = true } = {}) {
    return request(`/kits/${id(kitId)}/standard-image`, {
      method: 'POST',
      formData: toFormData({ file, auto_annotate: String(autoAnnotate) }),
    })
  },

  uploadTestImage(kitId, file) {
    return request(`/kits/${id(kitId)}/images`, {
      method: 'POST',
      formData: toFormData({ file }),
    })
  },

  /** 删除待测图会移入图片回收站，不是物理删除。 */
  deleteImage(kitId, imageId) {
    return request(`/kits/${id(kitId)}/images/${id(imageId)}`, { method: 'DELETE' })
  },

  listImageTrash(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/images/trash${toQuery(params)}`)
  },

  restoreImageTrash(kitId, entryId) {
    return request(
      `/kits/${id(kitId)}/images/trash/${id(entryId)}/restore`,
      { method: 'POST' },
    )
  },

  purgeImageTrash(kitId, entryId) {
    return request(`/kits/${id(kitId)}/images/trash/${id(entryId)}`, {
      method: 'DELETE',
    })
  },

  createProcessingJob(kitId, payload) {
    return request(`/kits/${id(kitId)}/processing-jobs`, { method: 'POST', body: payload })
  },

  getProcessingJob(jobId) {
    return request(`/processing-jobs/${id(jobId)}`)
  },

  freezeTemplate(kitId, preparationId) {
    return request(`/kits/${id(kitId)}/standard-template`, {
      method: 'POST',
      body: { preparation_id: preparationId },
    })
  },

  /** 通用任务查询；板面处理/自动标注也可用它。 */
  getJob(jobId) {
    return request(`/jobs/${id(jobId)}`)
  },

  /** 取消即删除；前端需二次确认后再调用。 */
  cancelJob(jobId) {
    return request(`/jobs/${id(jobId)}/cancel`, { method: 'POST' })
  },
}
