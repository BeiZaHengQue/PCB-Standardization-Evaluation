import { computed, ref } from 'vue'
import { reportsViewApi } from '../api/reportsview_api.js'

const DIMENSION_LABELS = {
  completeness: '完整度',
  correctness: '匹配度',
  orientation: '方向',
  position: '偏移',
}

const DEFECT_LABELS = {
  missing: '漏装',
  wrong: '错装',
  reversed: '装反',
  shifted: '偏位',
  changed: '外观不符',
  unknown: '无法判断',
}

/** 检测报告详情的数据层：记录、报告、评分维度与失分项。 */
export function useDetectionReport(kitId, recordId) {
  const detail = ref(null)
  const loading = ref(false)
  const error = ref(null)

  const record = computed(() => detail.value?.record || null)
  const report = computed(() => detail.value?.report || null)
  const evaluation = computed(() => report.value?.evaluation || null)
  const scoring = computed(() => evaluation.value?.scoring || null)
  const items = computed(() => evaluation.value?.items || [])

  const mainImage = computed(() => {
    const artifacts = report.value?.artifacts || {}
    const url =
      record.value?.aligned_image_url
      || artifacts.aligned_image_url
      || record.value?.overlay_image_url
      || artifacts.overlay_image_url
      || artifacts.rectified_image_url
      || null
    return url ? { key: 'aligned', label: '检测结果图', url } : null
  })

  const score = computed(() => scoring.value?.score ?? null)
  const pendingReview = computed(() => scoring.value?.pending_review ?? 0)
  const scoreText = computed(() =>
    score.value == null ? '—' : Number(score.value).toFixed(2),
  )
  const scoreStatus = computed(() => {
    if (scoring.value?.status === 'pending_review') return '待审核'
    if (scoring.value?.status === 'environment_unreliable') return '环境不可靠'
    if (score.value == null) return '未评分'
    if (score.value >= 85) return '优秀'
    if (score.value >= 70) return '良好'
    if (score.value >= 60) return '要继续努力'
    return '有待提高'
  })
  const scoreTone = computed(() => {
    if (scoring.value?.status === 'environment_unreliable') return 'bad'
    if (scoring.value?.status === 'pending_review') return 'review'
    if (score.value == null) return 'neutral'
    if (score.value >= 70) return 'good'
    if (score.value >= 60) return 'review'
    return 'bad'
  })

  const dimensions = computed(() =>
    Object.entries(DIMENSION_LABELS).map(([key, label]) => {
      const dimension = scoring.value?.dimensions?.[key] || {}
      return {
        key,
        label,
        score: dimension.score ?? null,
        text: dimension.score == null ? '—' : `${Number(dimension.score).toFixed(2)}%`,
        status: dimension.status || 'not_evaluable',
        width: dimension.score == null ? 0 : Math.max(0, Math.min(100, dimension.score)),
      }
    }),
  )

  const defects = computed(() => {
    const byId = new Map(
      items.value.map((item) => [String(item.annotation_id || ''), item]),
    )
    const source = scoring.value?.defects || []
    if (source.length) {
      return source.map((defect, index) => {
        const item = byId.get(String(defect.annotation_id || '')) || null
        const types = defect.types || []
        const componentName = defect.component_name || item?.component_name || '未命名元件'
        const designator = defect.reference_designator || item?.reference_designator || ''
        return {
          key: String(defect.annotation_id || `defect-${index}`),
          annotationId: defect.annotation_id || null,
          name: designator || componentName,
          component: componentName,
          label: designator ? `${componentName}（${designator}）` : componentName,
          types,
          typeText: types.map((type) => DEFECT_LABELS[type] || type).join(' / '),
          bbox: item?.bbox_norm || null,
          status: item?.status || '',
        }
      })
    }
    return items.value
      .filter((item) => item.status && item.status !== 'pass')
      .map((item, index) => {
        const types = [item.status]
        const componentName = item.component_name || '未命名元件'
        const designator = item.reference_designator || ''
        return {
          key: String(item.annotation_id || `item-${index}`),
          annotationId: item.annotation_id || null,
          name: designator || componentName,
          component: componentName,
          label: designator ? `${componentName}（${designator}）` : componentName,
          types,
          typeText: types.map((type) => DEFECT_LABELS[type] || type).join(' / '),
          bbox: item.bbox_norm || null,
          status: item.status,
        }
      })
  })

  async function load() {
    loading.value = true
    error.value = null
    try {
      const payload = await reportsViewApi.getRecord(kitId.value, recordId.value)
      detail.value = payload?.data || null
    } catch (err) {
      detail.value = null
      error.value = err
    } finally {
      loading.value = false
    }
  }

  return {
    record,
    report,
    evaluation,
    mainImage,
    scoreText,
    scoreStatus,
    scoreTone,
    pendingReview,
    dimensions,
    defects,
    loading,
    error,
    load,
  }
}
