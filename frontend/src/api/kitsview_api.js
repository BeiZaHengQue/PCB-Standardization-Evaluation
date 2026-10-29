import { request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * KitsView（套件库）的接口层。
 * 列表、搜索、分页、创建；单套件详情走 kitdetailview_api。
 */
export const kitsViewApi = {
  list(params = {}) {
    return request(`/kits${toQuery(params)}`)
  },

  create(payload) {
    return request('/kits', { method: 'POST', body: payload })
  },

  publish(kitId) {
    return request(`/kits/${id(kitId)}/publish`, { method: 'POST' })
  },

  unpublish(kitId) {
    return request(`/kits/${id(kitId)}/unpublish`, { method: 'POST' })
  },

  /** 物理删除套件；已发布需先下线，有运行任务返回 409。 */
  remove(kitId) {
    return request(`/kits/${id(kitId)}`, { method: 'DELETE' })
  },
}
