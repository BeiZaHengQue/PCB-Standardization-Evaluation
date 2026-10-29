import { request, toQuery } from './client.js'

const id = encodeURIComponent

/**
 * AnnotateView（标注查看）的接口层。
 * 前端不做人工标注，只读取后端/模型产出的内容用于只读展示。
 */
export const annotateViewApi = {
  getKit(kitId) {
    return request(`/kits/${id(kitId)}`)
  },

  listImages(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/images${toQuery(params)}`)
  },

  listAnnotations(kitId, params = {}) {
    return request(`/kits/${id(kitId)}/annotations${toQuery(params)}`)
  },

  /**
   * 模型处理后的整图（叠加框/结果图），后端待实现。
   * 约定：GET /kits/{kit_id}/model-result?image_id=...
   * 返回 { data: { image_id, image_url, annotations_count, model, generated_at } }
   */
  getModelResult(kitId, imageId) {
    return request(`/kits/${id(kitId)}/model-result${toQuery({ image_id: imageId })}`)
  },
}
