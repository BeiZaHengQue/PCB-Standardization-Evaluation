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

  autoAnnotate(kitId, imageId, options = {}) {
    return request(`/kits/${id(kitId)}/annotations/auto`, {
      method: 'POST',
      body: {
        image_id: imageId,
        use_bom: false,
        replace_existing_candidates: false,
        ...options,
      },
    })
  },

  createAnnotation(kitId, payload) {
    return request(`/kits/${id(kitId)}/annotations`, { method: 'POST', body: payload })
  },

  updateAnnotation(kitId, annotationId, payload) {
    return request(`/kits/${id(kitId)}/annotations/${id(annotationId)}`, {
      method: 'PATCH',
      body: payload,
    })
  },

  deleteAnnotation(kitId, annotationId) {
    return request(`/kits/${id(kitId)}/annotations/${id(annotationId)}`, {
      method: 'DELETE',
    })
  },

  bulkReview(kitId, annotationIds, action) {
    return request(`/kits/${id(kitId)}/annotations/bulk-review`, {
      method: 'POST',
      body: { annotation_ids: annotationIds, action },
    })
  },
}
