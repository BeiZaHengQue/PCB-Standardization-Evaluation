import { request } from './client.js'

const id = encodeURIComponent

/**
 * 扫码直传（Capture）的接口层。
 *
 * 电脑端生成二维码 → 手机扫码 → 图片直接进目标套件。
 * 契约见 docs/扫码直传方案.md。
 */
export const captureViewApi = {
  /** 给指定套件生成标准图/待测图上传码。 */
  create(kitId, role) {
    return request(`/kits/${id(kitId)}/capture-sessions`, {
      method: 'POST',
      body: { role },
    })
  },

  /** 查询会话状态；电脑端轮询已收到几张。 */
  get(token) {
    return request(`/capture/${id(token)}`)
  },

  /** 手动作废二维码。 */
  revoke(token) {
    return request(`/capture-sessions/${id(token)}`, { method: 'DELETE' })
  },
}
