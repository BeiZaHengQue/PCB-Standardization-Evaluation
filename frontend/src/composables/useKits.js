import { computed, reactive, ref } from 'vue'
import { kitsViewApi } from '../api/kitsview_api.js'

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

  const page = computed(() => Math.floor(meta.value.offset / meta.value.limit) + 1)
  const pageCount = computed(() => Math.max(1, Math.ceil(meta.value.total / meta.value.limit)))
  const isEmpty = computed(() => !loading.value && !error.value && kits.value.length === 0)

  async function load() {
    loading.value = true
    error.value = null
    try {
      const payload = await kitsViewApi.list({
        limit: pageSize,
        offset: filters.offset,
        status: filters.status || undefined,
        q: filters.q.trim() || undefined,
      })
      kits.value = payload?.data || []
      meta.value = payload?.meta || { total: 0, limit: pageSize, offset: filters.offset }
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

  async function create() {
    if (!createForm.name.trim()) {
      createError.value = '套件名称不能为空'
      return false
    }
    creating.value = true
    createError.value = null
    try {
      await kitsViewApi.create({
        name: createForm.name.trim(),
        description: createForm.description,
      })
      filters.q = ''
      filters.status = ''
      filters.offset = 0
      await load()
      return true
    } catch (err) {
      createError.value = err
      return false
    } finally {
      creating.value = false
    }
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
    page,
    pageCount,
    isEmpty,
    load,
    applyFilters,
    goPage,
    resetCreate,
    create,
  }
}
