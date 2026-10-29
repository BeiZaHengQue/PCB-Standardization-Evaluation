/**
 * 所有 View 共用的 HTTP 基础层。
 * 只负责：拼地址、解析 {data, meta, request_id} / {error}、FormData、文件 URL。
 * 具体某个页面调哪些接口，放在同目录的 *_api.js 里。
 */

/** 默认走同源相对路径（配合 Vite proxy 或后端托管）；需要直连时设 VITE_API_BASE。 */
export const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '')
export const API_PREFIX = '/api/v1'

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'unknown_error', details = null, requestId = null } = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
    this.requestId = requestId
  }

  /** 面向用户的短提示；联调排查时再把 code / requestId 一起带上。 */
  toUserMessage() {
    if (this.code === 'network_error') {
      return '连不上后端服务，请确认后端已启动。'
    }
    return this.message || '请求失败'
  }
}

/**
 * 发起请求。
 * 返回完整响应体（含 data / meta / request_id），列表页需要 meta 分页信息。
 */
export async function request(path, { method = 'GET', body, formData, signal } = {}) {
  const url = /^https?:/i.test(path) ? path : `${API_BASE}${API_PREFIX}${path}`
  const options = { method, signal, headers: {} }

  if (formData) {
    options.body = formData
  } else if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }

  let response
  try {
    response = await fetch(url, options)
  } catch (error) {
    if (error?.name === 'AbortError') throw error
    throw new ApiError('无法连接后端服务', { code: 'network_error' })
  }

  const text = await response.text()
  let payload = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = null
    }
  }

  if (!response.ok) {
    const errorBody = payload?.error || {}
    throw new ApiError(errorBody.message || `请求失败（HTTP ${response.status}）`, {
      status: response.status,
      code: errorBody.code || 'http_error',
      details: errorBody.details ?? null,
      requestId: errorBody.request_id || response.headers.get('X-Request-ID'),
    })
  }

  return payload
}

/** 把查询参数里的空值去掉，避免后端把 '' 当成筛选条件。 */
export function toQuery(params = {}) {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    search.set(key, String(value))
  })
  const text = search.toString()
  return text ? `?${text}` : ''
}

/** 上传字段转 FormData；null / undefined 字段直接跳过。 */
export function toFormData(fields = {}) {
  const form = new FormData()
  Object.entries(fields).forEach(([key, value]) => {
    if (value === undefined || value === null) return
    form.append(key, value)
  })
  return form
}

/** 后端返回的 relative_url 是同源相对路径；绝对地址、data:、blob: 原样返回。 */
export function fileUrl(url) {
  if (!url) return ''
  if (/^(https?:|data:|blob:)/i.test(url)) return url
  return `${API_BASE}${url}`
}

/** 未分配池缩略图：列表页必须用这个，不要直接加载原图。 */
export function inboxThumbnailUrl(fileId) {
  return `${API_BASE}${API_PREFIX}/inbox/images/${encodeURIComponent(fileId)}/thumbnail`
}
