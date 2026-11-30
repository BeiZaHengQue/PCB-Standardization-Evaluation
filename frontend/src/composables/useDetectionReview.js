import { computed, ref } from 'vue'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'
import { reportsViewApi } from '../api/reportsview_api.js'

/** 检测报告人工审核：待审项、逐项结论与提交重算。 */
export function useDetectionReview(kitId, recordId) {
  const record = ref(null)
  const review = ref(null)
  const items = ref([])
  const kit = ref(null)
  const loading = ref(false)
  const submitting = ref(false)
  const error = ref(null)
  const decisions = ref({})

  const standardImageUrl = computed(() => {
    const template = kit.value?.standard_template
    const preparation = kit.value?.standard_preparation
    return (
      template?.rectified_image_url
      || preparation?.rectified_image_url
      || kit.value?.standard_image?.relative_url
      || null
    )
  })

  const testImageUrl = computed(
    () => record.value?.aligned_image_url || record.value?.overlay_image_url || null,
  )

  const decidedCount = computed(
    () => items.value.filter((item) => Boolean(decisions.value[item.annotation_id])).length,
  )

  const allDecided = computed(
    () => items.value.length > 0 && decidedCount.value === items.value.length,
  )

  function decide(annotationId, result, defectType = '') {
    decisions.value = {
      ...decisions.value,
      [annotationId]: { result, defect_type: defectType || null },
    }
  }

  async function load() {
    loading.value = true
    error.value = null
    try {
      const [reviewPayload, kitPayload] = await Promise.all([
        reportsViewApi.getReview(kitId.value, recordId.value),
        kitDetailViewApi.getKit(kitId.value),
      ])
      const data = reviewPayload?.data || {}
      record.value = data.record || null
      review.value = data.review || null
      items.value = data.items || []
      kit.value = kitPayload?.data || null
      decisions.value = {}
    } catch (err) {
      record.value = null
      review.value = null
      items.value = []
      kit.value = null
      error.value = err
    } finally {
      loading.value = false
    }
  }

  async function submit() {
    if (!allDecided.value || submitting.value) return null
    submitting.value = true
    error.value = null
    try {
      const payload = await reportsViewApi.submitReview(
        kitId.value,
        recordId.value,
        items.value.map((item) => {
          const decision = decisions.value[item.annotation_id]
          return decision.result === 'pass'
            ? { annotation_id: item.annotation_id, result: 'pass' }
            : {
                annotation_id: item.annotation_id,
                result: 'defect',
                defect_type: decision.defect_type,
              }
        }),
      )
      return payload?.data?.review || null
    } catch (err) {
      error.value = err
      return null
    } finally {
      submitting.value = false
    }
  }

  return {
    record,
    review,
    items,
    kit,
    loading,
    submitting,
    error,
    decisions,
    standardImageUrl,
    testImageUrl,
    decidedCount,
    allDecided,
    decide,
    load,
    submit,
  }
}
