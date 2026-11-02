import { request, toFormData, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * 套件内分配池的接口层（方案 B，后端待实现）。
 *
 * 契约见：docs/套件内分配池接口需求.md
 *
 * 和全局未分配池的区别：
 * - 上传时不带 intended_role，图片只属于当前套件；
 * - 用户回到套件里，再把池中的图分配为标准图 / 待测图；
 * - 不再出现“先选标准池/待测池才能上传”的步骤。
 */
export const kitPoolApi = {
  /** 当前套件分配池列表。 */
  list(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/pool/images${toQuery(params)}`)
  },

  /** 上传一张图到当前套件的分配池，不指定角色。 */
  upload(kitId, file) {
    return request(`/kits/${id(kitId)}/pool/images`, {
      method: 'POST',
      formData: toFormData({ file }),
    })
  },

  /** 从分配池物理删除；已被分配走的图不在这里。 */
  remove(kitId, imageId) {
    return request(`/kits/${id(kitId)}/pool/images/${id(imageId)}`, {
      method: 'DELETE',
    })
  },

  /**
   * 把池中的图分配进套件。
   * role=standard：只能单张，可能替换旧标准图并触发自动链；
   * role=detection：作为待测图追加。
   */
  assign(kitId, imageId, role) {
    return request(`/kits/${id(kitId)}/pool/images/${id(imageId)}/assign`, {
      method: 'POST',
      body: { role },
    })
  },
}
