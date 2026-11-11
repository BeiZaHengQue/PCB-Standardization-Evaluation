import { computed, ref } from 'vue'
import { mobileCaptureViewApi } from '../api/mobilecaptureview_api.js'

const STATUS_TEXT = {
  active: '等待上传',
  consumed: '上传完成',
  revoked: '二维码已作废',
  expired: '二维码已过期',
}

export function useMobileCapture(token) {
  const session = ref(null)
  const loading = ref(false)
  const error = ref(null)
  const uploadError = ref(null)
  const uploading = ref(false)
  const uploadingIndex = ref(0)

  const statusText = computed(() => STATUS_TEXT[session.value?.status] || session.value?.status || '')
  const active = computed(() => session.value?.status === 'active')
  const isStandard = computed(() => session.value?.role === 'standard')
  const roleText = computed(() => (isStandard.value ? '标准图' : '待测图'))
  const countText = computed(() => {
    if (!session.value) return '0'
    return session.value.limit
      ? `${session.value.upload_count} / ${session.value.limit}`
      : `${session.value.upload_count} 张`
  })
  const expiresText = computed(() => {
    if (!session.value?.expires_at) return ''
    const date = new Date(session.value.expires_at)
    if (Number.isNaN(date.getTime())) return ''
    return `有效至 ${date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}`
  })

  async function load() {
    loading.value = true
    error.value = null
    uploadError.value = null
    try {
      const payload = await mobileCaptureViewApi.getSession(token.value)
      session.value = payload?.data || null
    } catch (err) {
      error.value = err
      session.value = null
    } finally {
      loading.value = false
    }
  }

  async function upload(files) {
    if (!active.value || !files.length) return false
    uploading.value = true
    uploadError.value = null
    try {
      for (let index = 0; index < files.length; index += 1) {
        uploadingIndex.value = index + 1
        const payload = await mobileCaptureViewApi.upload(token.value, files[index])
        session.value = payload?.data?.session || session.value
        if (!active.value) break
      }
      return true
    } catch (err) {
      uploadError.value = err
      return false
    } finally {
      uploading.value = false
      uploadingIndex.value = 0
    }
  }

  return {
    session,
    loading,
    error,
    uploadError,
    uploading,
    uploadingIndex,
    statusText,
    active,
    isStandard,
    roleText,
    countText,
    expiresText,
    load,
    upload,
  }
}
