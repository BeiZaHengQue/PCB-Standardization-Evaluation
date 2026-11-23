import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { annotateViewApi } from '../api/annotateview_api.js'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'
import { kitsViewApi } from '../api/kitsview_api.js'
import { pollJob } from './useJobPolling.js'
import { boxStyle, buildImageOptions } from '../utils/annotation.js'

/** AnnotateView 的数据流：套件、图片、标注、模型结果图。页面只绑定与渲染。 */
export function useAnnotate() {
  const route = useRoute()
  const kits = ref([])
  const kitId = ref(route.query.kit ? String(route.query.kit) : '')
  const kit = ref(null)
  const images = ref([])
  const annotations = ref([])
  const currentImageId = ref('')
  const selectedAnnotationId = ref('')
  const loadingKits = ref(false)
  const loading = ref(false)
  const error = ref(null)
  const modelResult = ref(null)
  const modelResultLoading = ref(false)
  const modelResultError = ref('')
  const actionLoading = ref(false)
  const actionError = ref(null)
  const actionMessage = ref('')
  let autoController = null

  const imageOptions = computed(() =>
    buildImageOptions(
      images.value,
      kit.value?.standard_template,
      kit.value?.standard_preparation,
    ),
  )

  const currentImage = computed(
    () => imageOptions.value.find((item) => item.id === currentImageId.value) || null,
  )

  const imageAnnotations = computed(() => annotations.value)

  const selectedAnnotation = computed(
    () => imageAnnotations.value.find((item) => item.id === selectedAnnotationId.value) || null,
  )

  const isEmpty = computed(
    () =>
      !loading.value &&
      !loadingKits.value &&
      !error.value &&
      (!kit.value || imageOptions.value.length === 0),
  )

  async function loadKits() {
    loadingKits.value = true
    error.value = null
    try {
      const payload = await kitsViewApi.list({ limit: 100, offset: 0 })
      kits.value = payload?.data || []
      const requestedKitId = kitId.value
      if (requestedKitId) {
        if (!kits.value.some((item) => item.id === requestedKitId)) {
          kit.value = null
          images.value = []
          annotations.value = []
          currentImageId.value = ''
          selectedAnnotationId.value = ''
          error.value = new Error('未找到指定套件，可能已被删除或下线')
          return
        }
        await loadKit()
        return
      }
      if (kits.value.length) kitId.value = kits.value[0].id
    } catch (err) {
      error.value = err
    } finally {
      loadingKits.value = false
    }
  }

  async function loadAnnotations() {
    if (!kitId.value || !currentImageId.value) {
      annotations.value = []
      return
    }
    try {
      const payload = await annotateViewApi.listAnnotations(kitId.value, {
        image_id: currentImageId.value,
        limit: 500,
      })
      annotations.value = payload?.data || []
    } catch (err) {
      annotations.value = []
      error.value = err
    }
  }

  async function loadKit() {
    if (!kitId.value) {
      kit.value = null
      images.value = []
      annotations.value = []
      currentImageId.value = ''
      selectedAnnotationId.value = ''
      return
    }

    loading.value = true
    error.value = null
    try {
      const [kitPayload, imagePayload] = await Promise.all([
        annotateViewApi.getKit(kitId.value),
        annotateViewApi.listImages(kitId.value, { limit: 100 }),
      ])
      kit.value = kitPayload?.data || null
      images.value = imagePayload?.data || []

      const templateImageId =
        kit.value?.standard_template?.rectified_image_id
        || kit.value?.standard_preparation?.rectified_image_id
      const standardImageId = kit.value?.standard_image?.id
      const nextImageId = templateImageId || standardImageId || imageOptions.value[0]?.id || ''
      if (!imageOptions.value.some((item) => item.id === currentImageId.value)) {
        currentImageId.value = nextImageId
      }
      selectedAnnotationId.value = ''
      modelResult.value = null
      modelResultError.value = ''
      await loadAnnotations()
    } catch (err) {
      error.value = err
    } finally {
      loading.value = false
    }
  }

  function selectAnnotation(annotationId) {
    selectedAnnotationId.value = annotationId
  }

  function clearAction() {
    actionError.value = null
    actionMessage.value = ''
  }

  async function createAnnotation(payload) {
    if (!kitId.value || !currentImageId.value) return false
    actionLoading.value = true
    clearAction()
    try {
      const response = await annotateViewApi.createAnnotation(kitId.value, {
        image_id: currentImageId.value,
        ...payload,
      })
      await loadAnnotations()
      selectedAnnotationId.value = response?.data?.id || ''
      actionMessage.value = '标注已新增'
      return true
    } catch (err) {
      actionError.value = err
      return false
    } finally {
      actionLoading.value = false
    }
  }

  async function updateAnnotation(annotationId, payload) {
    if (!kitId.value || !annotationId) return false
    actionLoading.value = true
    clearAction()
    try {
      await annotateViewApi.updateAnnotation(kitId.value, annotationId, payload)
      await loadAnnotations()
      actionMessage.value = '标注已保存'
      return true
    } catch (err) {
      actionError.value = err
      return false
    } finally {
      actionLoading.value = false
    }
  }

  async function deleteAnnotation(annotationId) {
    if (!kitId.value || !annotationId) return false
    actionLoading.value = true
    clearAction()
    try {
      await annotateViewApi.deleteAnnotation(kitId.value, annotationId)
      if (selectedAnnotationId.value === annotationId) selectedAnnotationId.value = ''
      await loadAnnotations()
      actionMessage.value = '标注已删除'
      return true
    } catch (err) {
      actionError.value = err
      return false
    } finally {
      actionLoading.value = false
    }
  }

  async function reviewAnnotations(annotationIds, action) {
    if (!kitId.value || !annotationIds.length) {
      return { updated: 0, failed: [] }
    }
    actionLoading.value = true
    clearAction()
    try {
      const payload = await annotateViewApi.bulkReview(kitId.value, annotationIds, action)
      await loadAnnotations()
      const result = payload?.data || { updated: 0, failed: [] }
      if (result.updated) actionMessage.value = `已更新 ${result.updated} 个标注`
      if (result.failed?.length) {
        actionError.value = result.failed
          .map((item) => item.message || '标注未更新')
          .join('；')
      }
      return result
    } catch (err) {
      actionError.value = err
      return { updated: 0, failed: [] }
    } finally {
      actionLoading.value = false
    }
  }

  /** 一键确认当前图片里所有还没确认的标注。 */
  async function confirmAllAnnotations() {
    const pending = annotations.value.filter(
      (annotation) => annotation.status !== 'confirmed',
    )
    if (!pending.length) {
      clearAction()
      actionMessage.value = '当前图片没有待确认标注'
      return false
    }
    const result = await reviewAnnotations(
      pending.map((annotation) => annotation.id),
      'confirm',
    )
    const skipped = result.failed?.length || 0
    actionMessage.value = skipped
      ? `已确认 ${result.updated} 个，跳过 ${skipped} 个冲突标注`
      : `已确认当前图片 ${result.updated} 个标注`
    return result.updated > 0
  }

  async function autoAnnotate() {
    if (!kitId.value || !currentImageId.value) return false
    actionLoading.value = true
    clearAction()
    autoController = new AbortController()
    try {
      const payload = await annotateViewApi.autoAnnotate(kitId.value, currentImageId.value)
      const jobId = payload?.data?.job_id
      if (jobId) {
        await pollJob(
          (id) => kitDetailViewApi.getJob(id),
          jobId,
          { signal: autoController.signal },
        )
      }
      await loadAnnotations()
      actionMessage.value = '自动标注完成'
      return true
    } catch (err) {
      if (err?.name !== 'AbortError') actionError.value = err
      return false
    } finally {
      autoController = null
      actionLoading.value = false
    }
  }

  function cancelAutoAnnotate() {
    autoController?.abort()
  }

  onBeforeUnmount(() => cancelAutoAnnotate())

  async function selectImage(imageId) {
    currentImageId.value = imageId
    selectedAnnotationId.value = ''
    modelResult.value = null
    modelResultError.value = ''
    await loadAnnotations()
  }

  async function loadModelResult() {
    if (!kitId.value || !currentImageId.value) return
    modelResultLoading.value = true
    modelResultError.value = ''
    try {
      const payload = await annotateViewApi.getModelResult(kitId.value, currentImageId.value)
      modelResult.value = payload?.data || null
    } catch (err) {
      modelResult.value = null
      if (err.code === 'model_result_not_found') {
        modelResultError.value = '后端还没有生成这张图的模型结果。'
      } else if (err.code === 'model_not_ready') {
        modelResultError.value = '模型尚未就绪。'
      } else {
        modelResultError.value = err.message || '加载模型结果失败'
      }
    } finally {
      modelResultLoading.value = false
    }
  }

  onMounted(loadKits)
  watch(kitId, loadKit)

  return {
    kits,
    kitId,
    kit,
    images,
    annotations,
    currentImageId,
    selectedAnnotationId,
    loadingKits,
    loading,
    error,
    modelResult,
    modelResultLoading,
    modelResultError,
    actionLoading,
    actionError,
    actionMessage,
    imageOptions,
    currentImage,
    imageAnnotations,
    selectedAnnotation,
    isEmpty,
    loadKits,
    loadKit,
    selectImage,
    loadModelResult,
    selectAnnotation,
    createAnnotation,
    updateAnnotation,
    deleteAnnotation,
    reviewAnnotations,
    confirmAllAnnotations,
    autoAnnotate,
    cancelAutoAnnotate,
    loadAnnotations,
    boxStyle,
  }
}
