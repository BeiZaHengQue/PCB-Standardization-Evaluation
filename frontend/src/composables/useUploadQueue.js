import { computed, onBeforeUnmount, ref } from 'vue'
import { uploadViewApi } from '../api/uploadview_api.js'

/**
 * UploadView 的本地文件队列与上传状态机；页面只处理选择/拖拽事件。
 *
 * 未分配池分为标准池与待测池，上传时必须指明目标池；``role`` 由页面
 * 传入，上传那一刻读取当前值，所以中途切换不会影响已上传的图。
 */
export function useUploadQueue(role = ref('detection')) {
  const items = ref([])
  let sequence = 0

  const pendingCount = computed(
    () => items.value.filter((item) => item.status === 'pending' || item.status === 'error').length,
  )
  const uploading = computed(() => items.value.some((item) => item.status === 'uploading'))
  const successCount = computed(() => items.value.filter((item) => item.status === 'success').length)

  function isImageFile(file) {
    return file.type.startsWith('image/') || /\.(heic|heif)$/i.test(file.name)
  }

  function addFiles(files = []) {
    files.forEach((file) => {
      if (!isImageFile(file)) return
      items.value.push({
        key: ++sequence,
        file,
        previewUrl: URL.createObjectURL(file),
        status: 'pending',
        error: null,
        result: null,
      })
    })
  }

  function removeItem(key) {
    const item = items.value.find((entry) => entry.key === key)
    if (item?.previewUrl) URL.revokeObjectURL(item.previewUrl)
    items.value = items.value.filter((entry) => entry.key !== key)
  }

  async function uploadItem(item) {
    if (item.status === 'uploading' || item.status === 'success') return
    item.status = 'uploading'
    item.error = null
    try {
      const payload = await uploadViewApi.upload(item.file, role.value)
      item.result = payload?.data?.image || null
      item.status = 'success'
    } catch (err) {
      item.error = err
      item.status = 'error'
    }
  }

  async function uploadAll() {
    const targets = items.value.filter(
      (item) => item.status === 'pending' || item.status === 'error',
    )
    for (const item of targets) {
      // 串行上传，避免大图并发挤占带宽；失败也继续下一张。
      await uploadItem(item)
    }
  }

  onBeforeUnmount(() => {
    items.value.forEach((item) => {
      if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
    })
  })

  return {
    items,
    pendingCount,
    uploading,
    successCount,
    addFiles,
    removeItem,
    uploadItem,
    uploadAll,
  }
}
