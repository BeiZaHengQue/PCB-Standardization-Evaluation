import { onBeforeUnmount, ref } from 'vue'
import { cameraViewApi } from '../api/cameraview_api.js'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'

const PREVIEW_INTERVAL_MS = 110

const ERROR_MESSAGES = {
  camera_unavailable: '摄像头没有画面，检查设备是否被其他程序占用。',
  camera_session_closed: '摄像头会话已关闭，请重新打开。',
  camera_session_not_found: '摄像头会话已失效，请重新打开。',
  capture_failed: '拍照失败，请重试。',
  file_not_found: '照片已失效，请重新拍摄。',
  file_too_large: '照片太大，无法导入。',
  file_type_not_supported: '照片格式不支持，无法导入。',
}

/** 电脑摄像头拍照：设备枚举、会话、预览、拍照、丢弃与导入。 */
export function useComputerCamera({ kitId, role }) {
  const devices = ref([])
  const selectedIndex = ref(null)
  const session = ref(null)
  const previewSrc = ref('')
  const capture = ref(null)
  const loadingDevices = ref(false)
  const opening = ref(false)
  const capturing = ref(false)
  const importing = ref(false)
  const error = ref(null)
  const notice = ref('')

  let previewTimer = null

  function humanError(err) {
    if (!err) return ''
    return ERROR_MESSAGES[err.code] || err.message || '摄像头操作失败'
  }

  function stopPreview() {
    if (previewTimer) {
      clearInterval(previewTimer)
      previewTimer = null
    }
  }

  function refreshFrame() {
    if (!session.value?.session_id || capture.value) return
    const base = cameraViewApi.previewUrl(session.value.session_id)
    previewSrc.value = `${base}&t=${Date.now()}`
  }

  function startPreview() {
    stopPreview()
    refreshFrame()
    previewTimer = setInterval(refreshFrame, PREVIEW_INTERVAL_MS)
  }

  async function loadDevices() {
    loadingDevices.value = true
    error.value = null
    notice.value = ''
    try {
      const payload = await cameraViewApi.listDevices()
      devices.value = (payload?.data || []).filter((item) => item.available)
      if (
        selectedIndex.value === null
        || !devices.value.some((item) => item.index === selectedIndex.value)
      ) {
        selectedIndex.value = devices.value[0]?.index ?? null
      }
      if (!devices.value.length) {
        error.value = new Error('没有可用的摄像头')
      }
    } catch (err) {
      devices.value = []
      error.value = err
    } finally {
      loadingDevices.value = false
    }
  }

  async function closeSession() {
    stopPreview()
    const current = session.value
    const currentCapture = capture.value
    session.value = null
    capture.value = null
    previewSrc.value = ''
    if (!current?.session_id) return

    if (currentCapture?.capture_id) {
      try {
        await cameraViewApi.deleteCapture(current.session_id, currentCapture.capture_id)
      } catch {
        // 会话关闭时后端仍会清理该会话的拍照。
      }
    }
    try {
      await cameraViewApi.closeSession(current.session_id)
    } catch {
      // 关闭失败不阻塞用户回到原页面。
    }
  }

  async function openSession() {
    if (selectedIndex.value === null) return
    await closeSession()
    opening.value = true
    error.value = null
    notice.value = ''
    try {
      const payload = await cameraViewApi.openSession(selectedIndex.value)
      session.value = payload?.data || null
      if (!session.value?.session_id) throw new Error('摄像头没有返回会话')
      startPreview()
    } catch (err) {
      error.value = err
    } finally {
      opening.value = false
    }
  }

  async function capturePhoto() {
    if (!session.value?.session_id || capture.value || capturing.value) return false
    capturing.value = true
    error.value = null
    try {
      const payload = await cameraViewApi.capture(session.value.session_id)
      capture.value = payload?.data || null
      stopPreview()
      return Boolean(capture.value)
    } catch (err) {
      error.value = err
      return false
    } finally {
      capturing.value = false
    }
  }

  async function discardCapture() {
    const current = session.value
    const currentCapture = capture.value
    if (!current?.session_id || !currentCapture?.capture_id) return
    error.value = null
    try {
      await cameraViewApi.deleteCapture(current.session_id, currentCapture.capture_id)
      capture.value = null
      startPreview()
    } catch (err) {
      error.value = err
    }
  }

  /** 显式确认后导入；成功后关闭会话，不触发后端会话兜底自动导入。 */
  async function importCapture() {
    const current = session.value
    const currentCapture = capture.value
    if (!current?.session_id || !currentCapture?.image?.id || importing.value) return null
    if (!kitId.value) {
      error.value = new Error('缺少套件，无法导入照片')
      return null
    }

    importing.value = true
    error.value = null
    try {
      const payload = role.value === 'standard'
        ? await kitDetailViewApi.importStandardImageFromFile(
            kitId.value,
            currentCapture.image.id,
            { autoAnnotate: false },
          )
        : await kitDetailViewApi.importDetectionImageFromFile(
            kitId.value,
            currentCapture.image.id,
          )
      const imported = payload?.data || null
      stopPreview()
      session.value = null
      capture.value = null
      previewSrc.value = ''
      try {
        await cameraViewApi.closeSession(current.session_id)
      } catch {
        // 导入已完成，关闭失败只影响摄像头释放，不阻塞后续流程。
      }
      notice.value = role.value === 'standard' ? '标准图已导入' : '待测图已导入'
      return imported
    } catch (err) {
      error.value = err
      return null
    } finally {
      importing.value = false
    }
  }

  function closeKeepalive() {
    const current = session.value
    session.value = null
    capture.value = null
    previewSrc.value = ''
    stopPreview()
    if (!current?.session_id) return
    const url = cameraViewApi.closeSessionUrl(current.session_id)
    window.fetch?.(url, { method: 'DELETE', keepalive: true }).catch(() => {})
  }

  onBeforeUnmount(closeKeepalive)

  return {
    devices,
    selectedIndex,
    session,
    previewSrc,
    capture,
    loadingDevices,
    opening,
    capturing,
    importing,
    error,
    notice,
    humanError,
    loadDevices,
    openSession,
    capturePhoto,
    discardCapture,
    importCapture,
    closeSession,
  }
}
