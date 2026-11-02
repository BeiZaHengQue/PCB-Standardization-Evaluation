import { request, toFormData, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * UploadView（电脑端上传图片）的接口层。
 * 图片先进入「未分配池」，再由未分配池分配给套件。
 */
export const uploadViewApi = {
  /**
   * 后端要求 intended_role 必填：
   * standard → 标准池，detection → 待测池。
   * 默认 detection，避免漏传时被 422 拒绝。
   */
  upload(file, intendedRole = 'detection') {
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
