import { request } from './client.js'

/**
 * SystemView（系统状态）的接口层。
 * capabilities 是真实探测结果，不要在前端写死。
 */
export const systemViewApi = {
  getHealth() {
    return request('/health')
  },

  getCapabilities() {
    return request('/system/capabilities')
  },
}
