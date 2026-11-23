/** 标注相关的纯函数：图片选项合并、按图片过滤、归一化坐标转样式。 */

/**
 * 套件图片列表 + 标准侧矫正图。
 *
 * 未发布套件用 standard_preparation；已发布套件用 standard_template。
 * 两者都不在 images.json 里，需要补进图片选项。
 */
export function buildImageOptions(images = [], template = null, preparation = null) {
  const list = [...images]
  const source = template || preparation
  if (source?.rectified_image_id && !list.some((item) => item.id === source.rectified_image_id)) {
    list.unshift({
      id: source.rectified_image_id,
      relative_url: source.rectified_image_url,
      original_filename: template
        ? `模板矫正图 v${template.version}`
        : '矫正图',
      kind: template ? 'template_rectified' : 'preparation_rectified',
      width: source.width ?? null,
      height: source.height ?? null,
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
