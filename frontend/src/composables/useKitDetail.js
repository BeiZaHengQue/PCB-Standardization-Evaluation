import { computed, ref } from 'vue'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'
import { annotateViewApi } from '../api/annotateview_api.js'

/**
 * 套件详情的数据层：套件、图片、标注、回收站与只读/完成度派生状态。
 * 页面只负责渲染与交互动作。
 */
export function useKitDetail(kitId) {
  const kit = ref(null)
  const images = ref([])
  const annotations = ref([])
  const loading = ref(false)
  const error = ref(null)

  const trashEntries = ref([])
  const trashOpen = ref(false)
  const trashLoading = ref(false)
  const trashError = ref(null)
  const trashBusy = ref('')

  const standardImage = computed(() => kit.value?.standard_image || null)
  const standardPreparation = computed(() => kit.value?.standard_preparation || null)
  const testImages = computed(() =>
    images.value.filter((image) => image.id !== standardImage.value?.id),
  )
  const noTestImages = computed(() => Boolean(kit.value) && testImages.value.length === 0)
  const locked = computed(() => kit.value?.status === 'ready')
  const annotationSummary = computed(
    () => kit.value?.annotation_summary || { total: 0, confirmed: 0 },
  )
  const completionIssues = computed(() => {
    if (!kit.value || kit.value.status === 'ready') return []
    const issues = []
    if (!standardImage.value) {
      issues.push({ key: 'standard', label: '标准图' })
    } else if (!standardPreparation.value && !kit.value.standard_template) {
      issues.push({ key: 'correction', label: '板面矫正' })
    }
    if (!annotationSummary.value.confirmed) {
      issues.push({ key: 'annotation', label: '已确认标注' })
    }
    return issues
  })

  async function load() {
    loading.value = true
    error.value = null
    try {
      const [kitPayload, imagePayload, annotationPayload, trashPayload] = await Promise.all([
        kitDetailViewApi.getKit(kitId.value),
        kitDetailViewApi.listImages(kitId.value, { limit: 100 }),
        annotateViewApi
          .listAnnotations(kitId.value, { limit: 500 })
          .catch(() => ({ data: [] })),
        kitDetailViewApi
          .listImageTrash(kitId.value, { limit: 100 })
          .catch(() => ({ data: [] })),
      ])
      kit.value = kitPayload?.data || null
      images.value = imagePayload?.data || []
      annotations.value = annotationPayload?.data || []
      trashEntries.value = trashPayload?.data || []
    } catch (err) {
      kit.value = null
      images.value = []
      annotations.value = []
      trashEntries.value = []
      error.value = err
    } finally {
      loading.value = false
    }
  }

  async function loadTrash() {
    trashLoading.value = true
    trashError.value = null
    try {
      const payload = await kitDetailViewApi.listImageTrash(kitId.value, { limit: 100 })
      trashEntries.value = payload?.data || []
    } catch (err) {
      trashError.value = err
    } finally {
      trashLoading.value = false
    }
  }

  function toggleTrash() {
    trashOpen.value = !trashOpen.value
    if (trashOpen.value) loadTrash()
  }

  async function restoreTrash(entry) {
    if (!window.confirm(`还原「${entry.original_filename}」到套件？`)) return
    trashBusy.value = entry.entry_id
    try {
      await kitDetailViewApi.restoreImageTrash(kitId.value, entry.entry_id)
      await Promise.all([load(), loadTrash()])
    } catch (err) {
      window.alert(err.message || '还原失败')
    } finally {
      trashBusy.value = ''
    }
  }

  async function purgeTrash(entry) {
    if (!window.confirm(`彻底删除「${entry.original_filename}」？此操作不可恢复。`)) return
    trashBusy.value = entry.entry_id
    try {
      await kitDetailViewApi.purgeImageTrash(kitId.value, entry.entry_id)
      await loadTrash()
    } catch (err) {
      window.alert(err.message || '彻底删除失败')
    } finally {
      trashBusy.value = ''
    }
  }

  return {
    kit,
    images,
    annotations,
    loading,
    error,
    standardImage,
    standardPreparation,
    testImages,
    noTestImages,
    locked,
    annotationSummary,
    completionIssues,
    trashEntries,
    trashOpen,
    trashLoading,
    trashError,
    trashBusy,
    load,
    loadTrash,
    toggleTrash,
    restoreTrash,
    purgeTrash,
  }
}
