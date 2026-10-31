import { computed, onBeforeUnmount, ref } from 'vue'
import { detectionViewApi } from '../api/detectionview_api.js'
import { kitsViewApi } from '../api/kitsview_api.js'
import { inboxViewApi } from '../api/inboxview_api.js'
import { uploadViewApi } from '../api/uploadview_api.js'

/** 轮询节奏：任务排队/运行期间每 800ms 拉一次，全部结束即停。 */
const POLL_INTERVAL_MS = 800
const TERMINAL_STATUSES = new Set(['succeeded', 'failed', 'cancelled'])

function isImageFile(file) {
  return file.type.startsWith('image/') || /\.(heic|heif)$/i.test(file.name)
}

/**
 * DetectionView 的数据流：选套件 → 从待测池挑图（或现场上传）→ 批量提交 →
 * 轮询任务 → 出结果。
 *
 * 检测入口只走待测池：每张图先复制进自己的记录目录，原图留在池里；
 * 检测成功后池图才删，失败保留可重新提交。后端按提交顺序串行执行，
 * 前端只负责提交与轮询，不假设并发。
 */
export function useDetection({ pageSize = 60 } = {}) {
  const kits = ref([])
  const kitId = ref('')
  const images = ref([])
  const meta = ref({ total: 0 })
  const selectedIds = ref([])
  const jobs = ref([])
  const loading = ref(false)
  const error = ref(null)
  const submitting = ref(false)
  const uploading = ref(false)
  const actionMessage = ref('')
  const actionError = ref(null)

  let timer = null

  const selectedKit = computed(
    () => kits.value.find((kit) => kit.id === kitId.value) || null,
  )
  const selectedCount = computed(() => selectedIds.value.length)
  const activeJobs = computed(() =>
    jobs.value.filter((job) => !TERMINAL_STATUSES.has(job.status)),
  )
  const finishedJobs = computed(() =>
    jobs.value.filter((job) => TERMINAL_STATUSES.has(job.status)),
  )
  const allFinished = computed(
    () => jobs.value.length > 0 && activeJobs.value.length === 0,
  )
  const succeededCount = computed(
    () => finishedJobs.value.filter((job) => job.status === 'succeeded').length,
  )
  const failedCount = computed(
    () => finishedJobs.value.filter((job) => job.status === 'failed').length,
  )

  function clearAction() {
    actionMessage.value = ''
    actionError.value = null
  }

  function isSelected(fileId) {
    return selectedIds.value.includes(fileId)
  }

  function toggleSelect(fileId) {
    const index = selectedIds.value.indexOf(fileId)
    if (index >= 0) selectedIds.value.splice(index, 1)
    else selectedIds.value.push(fileId)
    clearAction()
  }

  async function loadKits() {
    try {
      // 只有已发布的套件才能检测；其余套件留给套件库处理。
      const payload = await kitsViewApi.list({ limit: 100, offset: 0, status: 'ready' })
      kits.value = payload?.data || []
      if (kits.value.length && !kits.value.some((kit) => kit.id === kitId.value)) {
        kitId.value = kits.value[0].id
      }
    } catch (err) {
      actionError.value = err.message || '套件列表加载失败'
    }
  }

  async function loadPool() {
    loading.value = true
    error.value = null
    try {
      const payload = await inboxViewApi.list({
        limit: pageSize,
        offset: 0,
        role: 'detection',
      })
      images.value = payload?.data || []
      meta.value = payload?.meta || { total: 0, limit: pageSize, offset: 0 }
      selectedIds.value = selectedIds.value.filter((fileId) =>
        images.value.some((image) => image.file_id === fileId),
      )
    } catch (err) {
      images.value = []
      error.value = err
    } finally {
      loading.value = false
    }
  }

  async function loadAll() {
    clearAction()
    await Promise.all([loadKits(), loadPool()])
  }

  /** 把新提交的任务挂到任务面板；同一 job_id 只留一条。 */
  function trackJobs(created, lookup = {}) {
    ;(created || []).forEach((item) => {
      const image = lookup[item.inbox_file_id]
      const existing = jobs.value.find((job) => job.job_id === item.job_id)
      if (existing) {
        existing.deduplicated = Boolean(item.deduplicated)
        return
      }
      jobs.value.push({
        job_id: item.job_id,
        inbox_file_id: item.inbox_file_id,
        filename: image?.original_filename || '待测图',
        thumbnailUrl: image?.thumbnail_url || null,
        status: item.status || 'queued',
        progress: 0,
        stage: '',
        message: item.deduplicated ? '已在排队，复用原任务' : '任务已排队',
        error: null,
        result: null,
        record: null,
        deduplicated: Boolean(item.deduplicated),
      })
    })
    ensurePolling()
  }

  async function submitSelected() {
    clearAction()
    if (!kitId.value) {
      actionError.value = '请先选择已发布的套件'
      return false
    }
    if (!selectedIds.value.length) {
      actionError.value = '请先选择要检测的图片'
      return false
    }
    submitting.value = true
    const lookup = Object.fromEntries(
      images.value.map((image) => [image.file_id, image]),
    )
    try {
      const payload = await detectionViewApi.createFromInbox(
        kitId.value,
        [...selectedIds.value],
      )
      trackJobs(payload?.data?.jobs, lookup)
      actionMessage.value = `已提交 ${selectedIds.value.length} 张，按顺序串行检测`
      selectedIds.value = []
      await loadPool()
      return true
    } catch (err) {
      actionError.value = err.message || '提交检测失败'
      return false
    } finally {
      submitting.value = false
    }
  }

  /** 检测页现场上传：先进待测池，再立刻提交检测；拍完可以继续传。 */
  async function uploadAndDetect(files = []) {
    clearAction()
    if (!kitId.value) {
      actionError.value = '请先选择已发布的套件'
      return false
    }
    const targets = files.filter(isImageFile)
    if (!targets.length) {
      actionError.value = '请选择图片文件'
      return false
    }
    uploading.value = true
    let submitted = 0
    try {
      for (const file of targets) {
        const uploaded = await uploadViewApi.upload(file, 'detection')
        const image = uploaded?.data?.image
        if (!image) continue
        const payload = await detectionViewApi.createFromInbox(kitId.value, [
          image.file_id,
        ])
        trackJobs(payload?.data?.jobs, { [image.file_id]: image })
        submitted += 1
      }
      actionMessage.value = `已上传并提交 ${submitted} 张`
      await loadPool()
      return submitted > 0
    } catch (err) {
      actionError.value = err.message || '上传检测失败'
      return false
    } finally {
      uploading.value = false
    }
  }

  function ensurePolling() {
    if (timer !== null) return
    timer = window.setInterval(poll, POLL_INTERVAL_MS)
  }

  function stopPolling() {
    if (timer === null) return
    window.clearInterval(timer)
    timer = null
  }

  async function poll() {
    const pending = jobs.value.filter(
      (job) => !TERMINAL_STATUSES.has(job.status),
    )
    if (!pending.length) {
      stopPolling()
      return
    }
    await Promise.all(pending.map(refreshJob))
    if (!activeJobs.value.length) {
      stopPolling()
      // 池图在成功后才删，结束后刷新一次池子与记录。
      await Promise.all([loadPool(), loadRecords()])
    }
  }

  async function refreshJob(job) {
    try {
      const payload = await detectionViewApi.getJob(job.job_id)
      const data = payload?.data
      if (!data) return
      job.status = data.status
      job.progress = data.progress
      job.stage = data.stage
      job.message = data.message
      job.error = data.error
      job.result = data.result
    } catch (err) {
      // 任务被取消删除后查询 404：保留失败样式但不再轮询它。
      job.status = 'failed'
      job.error = { code: err.code || 'job_missing', message: err.message || '任务已不存在' }
    }
  }

  /** 把记录挂到对应任务上，成功/失败都能点开看详情。 */
  async function loadRecords() {
    if (!kitId.value) return
    try {
      const payload = await detectionViewApi.listRecords(kitId.value, {
        limit: 100,
        offset: 0,
      })
      const records = payload?.data || []
      jobs.value.forEach((job) => {
        job.record = records.find((record) => record.job_id === job.job_id) || null
      })
    } catch (err) {
      // 记录只是补充信息，拉不到不影响任务状态展示。
      actionError.value = err.message || '检测记录加载失败'
    }
  }

  async function loadRecordDetail(recordId) {
    if (!kitId.value) return null
    const payload = await detectionViewApi.getRecord(kitId.value, recordId)
    return payload?.data || null
  }

  /** 清空任务面板：从"检测结果"回到"挑图"时用。 */
  function resetJobs() {
    stopPolling()
    jobs.value = []
    clearAction()
  }

  onBeforeUnmount(stopPolling)

  return {
    kits,
    kitId,
    selectedKit,
    images,
    meta,
    selectedIds,
    selectedCount,
    jobs,
    activeJobs,
    finishedJobs,
    allFinished,
    succeededCount,
    failedCount,
    loading,
    error,
    submitting,
    uploading,
    actionMessage,
    actionError,
    clearAction,
    isSelected,
    toggleSelect,
    loadAll,
    loadPool,
    loadKits,
    submitSelected,
    uploadAndDetect,
    loadRecordDetail,
    resetJobs,
  }
}
