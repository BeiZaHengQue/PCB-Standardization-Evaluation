/** 标注相关的纯函数：图片选项合并、按图片过滤、归一化坐标转样式。 */

/**
 * 套件图片列表 + 模板矫正图。
 * 自动标注默认绑在模板矫正图上，它不在 images.json 里，需要补进来。
 */
export function buildImageOptions(images = [], template = null) {
  const list = [...images]
  if (template?.rectified_image_id && !list.some((item) => item.id === template.rectified_image_id)) {
    list.unshift({
      id: template.rectified_image_id,
      relative_url: template.rectified_image_url,
      original_filename: `模板矫正图 v${template.version}`,
      kind: 'template_rectified',
      width: null,
      height: null,
    })
  }
  return list
}

export function annotationsForImage(annotations = [], imageId = '') {
  return annotations.filter((item) => item.image_id === imageId)
}

export function boxStyle(bbox) {
  if (!bbox) return { display: 'none' }
  return {
    left: `${bbox.x * 100}%`,
    top: `${bbox.y * 100}%`,
    width: `${bbox.width * 100}%`,
    height: `${bbox.height * 100}%`,
  }
}
