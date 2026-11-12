import { computed, ref } from 'vue'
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

  /** 确认上传后先跑板面矫正；模板冻结留到发布时再补。 */
  async function prepareStandardImage() {
    if (!standardImage.value?.id || preparing.value) return false
    preparing.value = true
    prepareError.value = null
    try {
      const created = await kitDetailViewApi.createProcessingJob(kitId.value, {
        image_id: standardImage.value.id,
      })
      const processing = await pollJob(
        (jobId) => kitDetailViewApi.getProcessingJob(jobId),
        created?.data?.job_id,
      )
      if (!processing.result?.preparation_id) {
        throw new Error('板面处理没有返回 preparation_id')
      }
      await load()
      return true
    } catch (err) {
      prepareError.value = err
      return false
    } finally {
      preparing.value = false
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
    preparing,
    prepareError,
    standardImage,
    canFinish,
    load,
    openCapture,
    onCaptureUploaded,
    uploadPc,
    prepareStandardImage,
  }
}
