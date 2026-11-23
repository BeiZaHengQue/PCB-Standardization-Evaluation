import { computed, onBeforeUnmount, ref } from 'vue'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'
import { pollJob } from './useJobPolling.js'

/** 创建向导的数据层：套件、标准图上传、扫码会话与标准图预处理。 */
export function useKitSetup(kitId) {
  const kit = ref(null)
  const loading = ref(false)
  const error = ref(null)
  const captureOpen = ref(false)
  const uploading = ref(false)
  const uploadError = ref(null)
  const uploadNotice = ref('')
  const preparing = ref(false)
  const prepareError = ref(null)
  let prepareController = null

  const standardImage = computed(() => kit.value?.standard_image || null)
  const standardPreparation = computed(() => kit.value?.standard_preparation || null)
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

  /** 确认上传后先跑板面矫正；已有当前标准图的矫正结果时直接复用。 */
  async function prepareStandardImage() {
    if (!standardImage.value?.id || preparing.value) return false
    const existing = standardPreparation.value
    if (
      existing
      && String(existing.source_image_id || '') === String(standardImage.value.id)
    ) {
      return true
    }
    preparing.value = true
    prepareError.value = null
    prepareController = new AbortController()
    try {
      const created = await kitDetailViewApi.createProcessingJob(kitId.value, {
        image_id: standardImage.value.id,
      })
      const processing = await pollJob(
        (jobId) => kitDetailViewApi.getProcessingJob(jobId),
        created?.data?.job_id,
        { signal: prepareController.signal },
      )
      if (!processing.result?.preparation_id) {
        throw new Error('板面处理没有返回 preparation_id')
      }
      await load()
      return true
    } catch (err) {
      if (err?.name !== 'AbortError') prepareError.value = err
      return false
    } finally {
      prepareController = null
      preparing.value = false
    }
  }

  onBeforeUnmount(() => {
    prepareController?.abort()
  })

  return {
    kit,
    loading,
    error,
    captureOpen,
    uploading,
    uploadError,
    uploadNotice,
    preparing,
    prepareError,
    standardImage,
    standardPreparation,
    canFinish,
    load,
    openCapture,
    onCaptureUploaded,
    uploadPc,
    prepareStandardImage,
  }
}
