import { computed, reactive, ref } from 'vue'
import { kitsViewApi } from '../api/kitsview_api.js'
import { kitDetailViewApi } from '../api/kitdetailview_api.js'
import { reportsViewApi } from '../api/reportsview_api.js'

/** KitsView 的数据流：列表、筛选、分页、创建。页面只绑定状态和事件。 */
export function useKits({ pageSize = 12 } = {}) {
  const kits = ref([])
  const meta = ref({ total: 0, limit: pageSize, offset: 0 })
  const filters = reactive({ q: '', status: '', offset: 0 })
  const loading = ref(false)
  const error = ref(null)

  const creating = ref(false)
  const createError = ref(null)
  const createForm = reactive({ name: '', description: '' })
  const draftKits = ref([])
  const checkingDrafts = ref(false)

  const deleteTarget = ref(null)
  const deleteInfo = ref(null)
  const deleteLoading = ref(false)
  const deleteBusy = ref(false)
  const deleteError = ref(null)

  const page = computed(() => Math.floor(meta.value.offset / meta.value.limit) + 1)
  const pageCount = computed(() => Math.max(1, Math.ceil(meta.value.total / meta.value.limit)))
  const isEmpty = computed(() => !loading.value && !error.value && kits.value.length === 0)

  async function load() {
    loading.value = true
    error.value = null
    try {
      // ready 套件已经进入检测页，不再留在套件库。
      // 后端 status 只能精确匹配，所以先取一页再在前端过滤。
      const payload = await kitsViewApi.list({
        limit: 100,
        offset: 0,
        status: filters.status || undefined,
        q: filters.q.trim() || undefined,
      })
      const visible = (payload?.data || []).filter((kit) => kit.status !== 'ready')
      const maxOffset = Math.max(
        0,
        Math.floor(Math.max(0, visible.length - 1) / pageSize) * pageSize,
      )
      const offset = Math.min(filters.offset, maxOffset)
      if (offset !== filters.offset) filters.offset = offset
      kits.value = visible.slice(offset, offset + pageSize)
      meta.value = { total: visible.length, limit: pageSize, offset }
    } catch (err) {
      kits.value = []
      error.value = err
    } finally {
      loading.value = false
    }
  }

  function applyFilters() {
    filters.offset = 0
    load()
  }

  function goPage(delta) {
    const next = filters.offset + delta * pageSize
    if (next < 0 || next >= meta.value.total) return
    filters.offset = next
    load()
  }

  function resetCreate() {
    createForm.name = ''
    createForm.description = ''
    createError.value = null
  }

  /** 新建前检查是否已有草稿，避免用户忘记上次没走完的套件。 */
  async function checkDrafts() {
    checkingDrafts.value = true
    try {
      const payload = await kitsViewApi.list({ status: 'draft', limit: 20, offset: 0 })
      draftKits.value = payload?.data || []
    } catch {
      draftKits.value = []
    } finally {
      checkingDrafts.value = false
    }
    return draftKits.value
  }

  async function create() {
    if (!createForm.name.trim()) {
      createError.value = '套件名称不能为空'
      return false
    }
    creating.value = true
    createError.value = null
    try {
      const payload = await kitsViewApi.create({
        name: createForm.name.trim(),
        description: createForm.description,
      })
      filters.q = ''
      filters.status = ''
      filters.offset = 0
      await load()
      return payload?.data || true
    } catch (err) {
      createError.value = err
      return false
    } finally {
      creating.value = false
    }
  }

  /** 打开删除确认前，先统计会一起删掉的图片 / 标注 / 检测记录数量。 */
  async function prepareDelete(kit) {
    deleteTarget.value = kit
    deleteInfo.value = null
    deleteError.value = null
    deleteLoading.value = true
    try {
      const [detailPayload, recordPayload] = await Promise.all([
        kitDetailViewApi.getKit(kit.id),
        reportsViewApi.listRecords(kit.id, { limit: 1 }),
      ])
      const detail = detailPayload?.data
      deleteInfo.value = {
        images: detail?.images_count ?? '—',
        annotations:
          detail?.annotation_summary?.total ?? kit.annotation_summary?.total ?? '—',
        records: recordPayload?.meta?.total ?? '—',
      }
    } catch (err) {
      // 统计失败不阻塞删除，用列表里已有的标注数兜底。
      deleteInfo.value = {
        images: '—',
        annotations: kit.annotation_summary?.total ?? '—',
        records: '—',
      }
    } finally {
      deleteLoading.value = false
    }
  }

  async function confirmDelete() {
    if (!deleteTarget.value) return
    deleteBusy.value = true
    deleteError.value = null
    try {
      await kitsViewApi.remove(deleteTarget.value.id)
      // 删掉当前页最后一条时回退一页，避免停在空页。
      if (kits.value.length === 1 && filters.offset > 0) {
        filters.offset = Math.max(0, filters.offset - pageSize)
      }
      deleteTarget.value = null
      deleteInfo.value = null
      await load()
    } catch (err) {
      deleteError.value = err
    } finally {
      deleteBusy.value = false
    }
  }

  function cancelDelete() {
    if (deleteBusy.value) return
    deleteTarget.value = null
    deleteInfo.value = null
    deleteError.value = null
  }

  return {
    kits,
    meta,
    filters,
    loading,
    error,
    creating,
    createError,
    createForm,
    draftKits,
    checkingDrafts,
    deleteTarget,
    deleteInfo,
    deleteLoading,
    deleteBusy,
    deleteError,
    page,
    pageCount,
    isEmpty,
    load,
    applyFilters,
    goPage,
    resetCreate,
    checkDrafts,
    create,
    prepareDelete,
    confirmDelete,
    cancelDelete,
  }
}
