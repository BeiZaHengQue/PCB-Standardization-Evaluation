import { request, toFormData } from './client.js'

const id = encodeURIComponent

/** 手机扫码上传页的接口层；电脑端建码后由 /c/{token} 进入。 */
export const mobileCaptureViewApi = {
  getSession(token) {
    return request(`/capture/${id(token)}`)
  },

  upload(token, file) {
    return request(`/capture/${id(token)}/images`, {
      method: 'POST',
      formData: toFormData({ file }),
    })
  },
}
