import { request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * InboxView（未分配池）的接口层。
 * 缩略图地址用 client.js 的 inboxThumbnailUrl，不要把原图塞进列表。
 */
export const inboxViewApi = {
  list(params = {}) {
    return request(`/inbox/images${toQuery(params)}`)
  },

  /** 物理删除；二次确认后再调用。 */
  remove(fileId) {
    return request(`/inbox/images/${id(fileId)}`, { method: 'DELETE' })
  },

  /** role=standard 时 imageIds 必须恰好一张。 */
  assignToKit(kitId, imageIds, role) {
    return request(`/kits/${id(kitId)}/inbox-images`, {
      method: 'POST',
      body: { image_ids: imageIds, role },
    })
  },
}
