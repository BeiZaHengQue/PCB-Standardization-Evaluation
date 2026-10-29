/** 展示层文案与结构映射：只做「后端字段 → 页面可渲染内容」，不发起请求。 */

export const CHECK_LABELS = {
  assembly: '装配',
  orientation: '方向',
  solder: '焊点',
  cleanliness: '清洁度',
}

const UPLOAD_STATUS_TEXT = {
  pending: '待上传',
  uploading: '上传中…',
  success: '已上传',
  error: '上传失败',
}

export function uploadStatusText(status) {
  return UPLOAD_STATUS_TEXT[status] || status
}

export function annotationSummaryText(summary) {
  if (!summary) return '暂无标注'
  return `确认 ${summary.confirmed} · 候选 ${summary.candidate} · 待复核 ${summary.needs_review}`
}

export function inboxRoleText(role) {
  if (role === 'standard') return '标准图'
  if (role === 'detection') return '待测图'
  return ''
}

export function capabilityCards(capabilities) {
  if (!capabilities) return []
  return [
    { key: 'detector', label: '检测模型', ...(capabilities.detector || {}) },
    { key: 'camera', label: '相机', ...(capabilities.camera || {}) },
    { key: 'stitching', label: '拼接', ...(capabilities.stitching || {}) },
  ]
}

export function runtimeRows(runtime = {}) {
  return [
    { label: 'Python', value: runtime.python_version },
    { label: 'PyTorch', value: runtime.torch_available ? '已安装' : '未安装' },
    {
      label: 'CUDA',
      value: runtime.torch_cuda_available ? runtime.cuda_runtime || '可用' : '不可用',
    },
    { label: 'GPU', value: runtime.gpu_name },
  ]
}

export function checkRows(checks = {}) {
  return Object.entries(checks).map(([key, status]) => ({
    key,
    label: CHECK_LABELS[key] || key,
    status,
  }))
}
