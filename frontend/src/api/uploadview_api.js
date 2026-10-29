import { request, toFormData, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * UploadView（电脑端上传图片）的接口层。
 * 图片先进入「未分配池」，再由未分配池分配给套件。
 */
export const uploadViewApi = {
  upload(file, intendedRole = null) {
    return request('/inbox/images', {
      method: 'POST',
      formData: toFormData({ file, intended_role: intendedRole }),
    })
  },

  listInbox(params = {}) {
    return request(`/inbox/images${toQuery(params)}`)
  },

  /** 物理删除，二次确认后再调用。 */
  remove(fileId) {
    return request(`/inbox/images/${id(fileId)}`, { method: 'DELETE' })
  },
}
