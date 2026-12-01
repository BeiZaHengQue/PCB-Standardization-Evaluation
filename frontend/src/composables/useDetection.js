import { computed, onBeforeUnmount, ref } from 'vue'
import { detectionViewApi } from '../api/detectionview_api.js'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'
import { kitsViewApi } from '../api/kitsview_api.js'

/** 轮询节奏：任务排队/运行期间每 800ms 拉一次，全部结束即停。 */
const POLL_INTERVAL_MS = 800
const POLL_TIMEOUT_MS = 5 * 60 * 1000
const TERMINAL_STATUSES = new Set(['succeeded', 'failed', 'cancelled'])
const JOB_STORAGE_PREFIX = 'pcb:detection:jobs:'
const ACTIVE_KIT_KEY = 'pcb:detection:active-kit'

/**
 * DetectionView 的数据流：选已发布套件 → 从套件内待测图挑图 → 逐张提交 →
 * 轮询任务 → 出结果。
 *
 * 检测图直接来自当前套件，不再经过全局待测池。
 */
export function useDetection({ pageSize = 60 } = {}) {
  const kits = ref([])
  const kitId = ref('')
  const images = ref([])
  const meta = ref({ total: 0 })
  const selectedIds = ref([])
  const jobs = ref([])
  const submittedImageIds = ref(new Set())
  const loading = ref(false)
  const error = ref(null)
  const submitting = ref(false)
  const uploading = ref(false)
  const actionMessage = ref('')
  const actionError = ref(null)

  let timer = null
  let polling = false
  let pollStartedAt = 0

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

  /** 框选：默认替换当前选择，按住 Shift 时追加。 */
  function setSelection(fileIds, additive = false) {
    const valid = new Set(images.value.map((image) => image.file_id))
    const picked = [...new Set(fileIds)].filter((fileId) => valid.has(fileId))
    selectedIds.value = additive
      ? [...new Set([...selectedIds.value, ...picked])]
      : picked
    clearAction()
  }

  async function loadKits() {
    try {
      // 只有已发布的套件才能检测；其余套件留给套件库处理。
      const payload = await kitsViewApi.list({ limit: 100, offset: 0, status: 'ready' })
      kits.value = payload?.data || []
      if (kitId.value && !kits.value.some((kit) => kit.id === kitId.value)) {
        kitId.value = ''
        submittedImageIds.value = new Set()
        setActiveKitId('')
      }
    } catch (err) {
      actionError.value = err.message || '套件列表加载失败'
    }
  }

  async function loadPool() {
    if (!kitId.value) {
      images.value = []
      meta.value = { total: 0 }
      submittedImageIds.value = new Set()
      return
    }
    loading.value = true
    error.value = null
    try {
      const payload = await detectionViewApi.listImages(kitId.value, {
        limit: pageSize,
        offset: 0,
      })
      const items = (payload?.data || [])
        .filter((image) => image.kind === 'detection_uploaded')
        .map((image) => ({
          ...image,
          file_id: image.id,
          thumbnail_url: image.relative_url,
          uploaded_at: image.created_at,
        }))
      images.value = items
      meta.value = { total: items.length }
      selectedIds.value = selectedIds.value.filter((fileId) =>
        images.value.some((image) => image.file_id === fileId),
      )
      await loadRecords()
    } catch (err) {
      images.value = []
      error.value = err
    } finally {
      loading.value = false
    }
  }

  async function loadAll() {
    clearAction()
    if (!kitId.value) kitId.value = getActiveKitId()
    await loadKits()
    if (kitId.value) {
      if (!jobs.value.length) restoreJobs(kitId.value)
      await loadPool()
    } else {
      images.value = []
      meta.value = { total: 0 }
    }
  }

  async function selectKit(id) {
    resetJobs({ clearStored: false })
    kitId.value = id
    setActiveKitId(id)
    clearAction()
    restoreJobs(id)
    await loadPool()
  }

  function clearKit() {
    resetJobs()
    setActiveKitId('')
    kitId.value = ''
    images.value = []
    meta.value = { total: 0 }
    submittedImageIds.value = new Set()
    clearAction()
  }

  function getActiveKitId() {
    try {
      return sessionStorage.getItem(ACTIVE_KIT_KEY) || ''
    } catch {
      return ''
    }
  }

  function setActiveKitId(id) {
    try {
      if (id) sessionStorage.setItem(ACTIVE_KIT_KEY, id)
      else sessionStorage.removeItem(ACTIVE_KIT_KEY)
    } catch {
      // ignore
    }
  }

  function jobsStorageKey(id) {
    return `${JOB_STORAGE_PREFIX}${id}`
  }

  function persistJobs() {
    if (!kitId.value) return
    const snapshot = jobs.value.map((job) => ({
      job_id: job.job_id,
      image_id: job.image_id,
      filename: job.filename,
      thumbnailUrl: job.thumbnailUrl,
      status: job.status,
      progress: job.progress,
      stage: job.stage,
      message: job.message,
      error: job.error,
      deduplicated: job.deduplicated,
    }))
    try {
      if (snapshot.length) {
        sessionStorage.setItem(jobsStorageKey(kitId.value), JSON.stringify(snapshot))
      } else {
        sessionStorage.removeItem(jobsStorageKey(kitId.value))
      }
    } catch {
      // 隐私模式或存储满时只失去恢复能力，不影响当前检测。
    }
  }

  function clearStoredJobs(id) {
    if (!id) return
    try {
      sessionStorage.removeItem(jobsStorageKey(id))
    } catch {
      // ignore
    }
  }

  function restoreJobs(id) {
    if (!id) return
    let saved = []
    try {
      saved = JSON.parse(sessionStorage.getItem(jobsStorageKey(id)) || '[]')
    } catch {
      saved = []
    }
    if (!Array.isArray(saved)) return

    jobs.value = saved
      .filter((job) => job?.job_id && job?.image_id)
      .map((job) => ({
        job_id: job.job_id,
        image_id: job.image_id,
        filename: job.filename || '待测图',
        thumbnailUrl: job.thumbnailUrl || null,
        status: job.status || 'queued',
        progress: job.progress || 0,
        stage: job.stage || '',
        message: job.message || '任务已恢复',
        error: job.error || null,
        result: null,
        record: null,
        deduplicated: Boolean(job.deduplicated),
      }))
    if (jobs.value.some((job) => !TERMINAL_STATUSES.has(job.status))) {
      ensurePolling()
    }
  }

  /** 把新提交的任务挂到任务面板；同一 job_id 只留一条。 */
  function trackJobs(created, lookup = {}) {
    ;(created || []).forEach((item) => {
      const image = lookup[item.image_id]
      const existing = jobs.value.find((job) => job.job_id === item.job_id)
      if (existing) {
        existing.deduplicated = Boolean(item.deduplicated)
        return
      }
      jobs.value.push({
        job_id: item.job_id,
        image_id: item.image_id,
        filename: image?.original_filename || '待测图',
        thumbnailUrl: image?.relative_url || image?.thumbnail_url || null,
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
    persistJobs()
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
      const created = []
      for (const imageId of [...selectedIds.value]) {
        const payload = await detectionViewApi.createJob(kitId.value, {
          image_id: imageId,
        })
        created.push({
          ...payload?.data,
          image_id: imageId,
          inbox_file_id: imageId,
        })
      }
      trackJobs(created, lookup)
      actionMessage.value = `已提交 ${selectedIds.value.length} 张，按顺序串行检测`
      selectedIds.value = []
      await loadPool()
      return true
    } catch (err) {
      actionError.value =
        err.code === 'kit_not_ready'
          ? '套件还未发布，请先完成发布'
          : err.message || '提交检测失败'
      return false
    } finally {
      submitting.value = false
    }
  }

  async function uploadFiles(files = []) {
    clearAction()
    if (!kitId.value || !files.length) return false
    uploading.value = true
    let success = 0
    try {
      for (const file of files) {
        await kitDetailViewApi.uploadTestImage(kitId.value, file)
        success += 1
      }
      actionMessage.value = `已上传 ${success} 张待测图`
      await loadPool()
      return true
    } catch (err) {
      actionError.value = err
      return false
    } finally {
      uploading.value = false
    }
  }

  async function unpublishKit(targetKitId = kitId.value) {
    const id = targetKitId || kitId.value
    if (!id) return false
    clearAction()
    try {
      await kitDetailViewApi.unpublish(id)
      await loadKits()
      return true
    } catch (err) {
      actionError.value = err
      return false
    }
  }
  function ensurePolling() {
    if (timer !== null) return
    pollStartedAt = Date.now()
    timer = window.setInterval(poll, POLL_INTERVAL_MS)
  }

  function stopPolling() {
    if (timer === null) return
    window.clearInterval(timer)
    timer = null
    polling = false
  }

  async function poll() {
    if (polling) return
    if (Date.now() - pollStartedAt > POLL_TIMEOUT_MS) {
      stopPolling()
      actionError.value = '检测任务轮询超时，请刷新后查看结果'
      return
    }
    const pending = jobs.value.filter(
      (job) => !TERMINAL_STATUSES.has(job.status),
    )
    if (!pending.length) {
      stopPolling()
      return
    }
    polling = true
    try {
      await Promise.all(pending.map(refreshJob))
    } finally {
      polling = false
    }
    if (!activeJobs.value.length) {
      stopPolling()
      await loadPool()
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
      persistJobs()
    } catch (err) {
      // 任务被取消删除后查询 404：保留失败样式但不再轮询它。
      job.status = 'failed'
      job.error = { code: err.code || 'job_missing', message: err.message || '任务已不存在' }
      persistJobs()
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
      submittedImageIds.value = new Set(
        records
          .filter((record) => record.status === 'succeeded')
          .map((record) => record.source?.image_id)
          .filter(Boolean),
      )
      jobs.value.forEach((job) => {
        job.record = records.find((record) => record.job_id === job.job_id) || null
      })
    } catch (err) {
      // 记录只是补充信息，拉不到不影响任务状态展示。
      actionError.value = err.message || '检测记录加载失败'
    }
  }

  /** 清空任务面板：从"检测结果"回到"挑图"时用。 */
  function resetJobs({ clearStored = true } = {}) {
    stopPolling()
    if (clearStored) clearStoredJobs(kitId.value)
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
    submittedImageIds,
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
    isSelected,
    toggleSelect,
    setSelection,
    loadAll,
    loadPool,
    loadRecords,
    selectKit,
    clearKit,
    uploadFiles,
    unpublishKit,
    submitSelected,
    stopPolling,
  }
}
