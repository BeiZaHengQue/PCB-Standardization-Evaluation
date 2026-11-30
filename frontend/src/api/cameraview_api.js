import { API_BASE, API_PREFIX, request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * 电脑摄像头接口层。
 * 摄像头只负责“拍一张已登记图片”，导入套件由 kitdetailview_api 的 from-file 完成。
 */
export const cameraViewApi = {
  listDevices() {
    return request('/camera/devices')
  },

  openSession(deviceIndex, { width = 1280, height = 720 } = {}) {
    return request('/camera/sessions', {
      method: 'POST',
      body: { device_index: deviceIndex, width, height },
    })
  },

  /** 预览是原始 JPEG，不是 JSON；调用方直接放入 img.src。 */
  previewUrl(sessionId, width = 960) {
    return `${API_BASE}${API_PREFIX}/camera/sessions/${id(sessionId)}/preview${toQuery({ width })}`
  },

  capture(sessionId) {
    return request(`/camera/sessions/${id(sessionId)}/captures`, {
      method: 'POST',
      body: { label: null },
    })
  },

  deleteCapture(sessionId, captureId) {
    return request(
      `/camera/sessions/${id(sessionId)}/captures/${id(captureId)}`,
      { method: 'DELETE' },
    )
  },

  /**
   * 关闭会话。
   * 不带 kit_id/role 时只清理已导入拍照，未导入文件保留；
   * 带参数时后端会兜底自动导入，所以正常取消流程不传这两个参数。
   */
  closeSession(sessionId, { kitId, role } = {}) {
    return request(
      `/camera/sessions/${id(sessionId)}${toQuery({ kit_id: kitId, role })}`,
      { method: 'DELETE' },
    )
  },

  /** 供页面卸载时 keepalive 关闭会话使用。 */
  closeSessionUrl(sessionId) {
    return `${API_BASE}${API_PREFIX}/camera/sessions/${id(sessionId)}`
  },
}
