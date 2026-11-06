import { computed, ref } from 'vue'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'

/** 创建向导的数据层：套件、标准图上传与扫码会话开关。 */
export function useKitSetup(kitId) {
  const kit = ref(null)
  const loading = ref(false)
  const error = ref(null)
  const captureOpen = ref(false)
  const uploading = ref(false)
  const uploadError = ref(null)
  const uploadNotice = ref('')

  const standardImage = computed(() => kit.value?.standard_image || null)
  const canFinish = computed(() => Boolean(standardImage.value))

  async function load() {
    loading.value = true
    error.value = null
    try {
      const kitPayload = await kitDetailViewApi.getKit(kitId.value)
      kit.value = kitPayload?.data || null
    } catch (err) {
      kit.value = null
      error.value = err
    } finally {
      loading.value = false
    }
  }

  function openCapture() {
    captureOpen.value = true
  }

  async function onCaptureUploaded() {
    await load()
  }

  async function uploadPc(event) {
    const file = (event.target.files || [])[0]
    event.target.value = ''
    if (!file) return

    uploading.value = true
    uploadError.value = null
    uploadNotice.value = ''
    try {
      await kitDetailViewApi.uploadStandardImage(kitId.value, file, {
        autoAnnotate: false,
      })
      uploadNotice.value = '标准图已上传。'
      await load()
    } catch (err) {
      uploadError.value = err
    } finally {
      uploading.value = false
    }
  }

  return {
    kit,
    loading,
    error,
    captureOpen,
    uploading,
    uploadError,
    uploadNotice,
    standardImage,
    canFinish,
    load,
    openCapture,
    onCaptureUploaded,
    uploadPc,
  }
}
