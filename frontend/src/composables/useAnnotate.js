import { computed, onMounted, ref, watch } from 'vue'
import { annotateViewApi } from '../api/annotateview_api.js'
import { kitsViewApi } from '../api/kitsview_api.js'
import { boxStyle, buildImageOptions } from '../utils/annotation.js'

/** AnnotateView 的数据流：套件、图片、标注、模型结果图。页面只绑定与渲染。 */
export function useAnnotate() {
  const kits = ref([])
  const kitId = ref('')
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

  const imageOptions = computed(() => buildImageOptions(images.value, kit.value?.standard_template))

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
      if (kits.value.length && !kits.value.some((item) => item.id === kitId.value)) {
        kitId.value = kits.value[0].id
      }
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

      const templateImageId = kit.value?.standard_template?.rectified_image_id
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
      } else if (err.status === 404) {
        modelResultError.value = '后端尚未实现该接口（404）。'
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
    boxStyle,
  }
}
