import { request, toFormData } from './client.js'

const id = encodeURIComponent

/**
 * MobileUploadView（手机上传页）的接口层。
 * 手机端流程：本地预览 → 用户确认 → 才调用上传；失败保留本地缩略图并给重试。
 */
export const mobileUploadViewApi = {
  upload(file, intendedRole = null) {
    return request('/inbox/images', {
      method: 'POST',
      formData: toFormData({ file, intended_role: intendedRole }),
    })
  },

  /** 上传后反悔删除；物理删除，二次确认后调用。 */
  remove(fileId) {
    return request(`/inbox/images/${id(fileId)}`, { method: 'DELETE' })
  },
}
