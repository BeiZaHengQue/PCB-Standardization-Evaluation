import { computed, ref, watch } from 'vue'
import { inboxViewApi } from '../api/inboxview_api.js'
import { kitsViewApi } from '../api/kitsview_api.js'

/**
 * InboxView 的数据流：列表、套件、选中、分配、删除。
 *
 * ``role`` 同时决定"看哪个池"和"分配给套件的角色"：标准池只能分给
 * 套件作标准图，待测池只能作待测图，池之间不搬动。切换角色会清空选择
 * 并重新拉该池的列表。
 */
export function useInbox({ pageSize = 50 } = {}) {
  const images = ref([])
  const meta = ref({ total: 0, limit: pageSize, offset: 0 })
  const kits = ref([])
  const kitId = ref('')
  const role = ref('detection')
  const selectedIds = ref([])
  const loading = ref(false)
  const error = ref(null)
  const assigning = ref(false)
  const actionMessage = ref('')
  const actionError = ref(null)

  const selectedCount = computed(() => selectedIds.value.length)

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

  async function load() {
    loading.value = true
    error.value = null
    try {
      const payload = await inboxViewApi.list({
        limit: pageSize,
        offset: 0,
        role: role.value,
      })
      images.value = payload?.data || []
      meta.value = payload?.meta || { total: 0, limit: pageSize, offset: 0 }
      selectedIds.value = selectedIds.value.filter((id) =>
        images.value.some((image) => image.file_id === id),
      )
    } catch (err) {
      images.value = []
      error.value = err
    } finally {
      loading.value = false
    }
  }

  // 切换池：选中项作废，重新拉对应池的列表。
  watch(role, () => {
    selectedIds.value = []
    clearAction()
    load()
  })

  async function loadKits() {
    try {
      const payload = await kitsViewApi.list({ limit: 100, offset: 0 })
      kits.value = payload?.data || []
      if (kits.value.length && !kits.value.some((kit) => kit.id === kitId.value)) {
        kitId.value = kits.value[0].id
      }
    } catch (err) {
      actionError.value = err.message || '套件列表加载失败'
    }
  }

  async function assign() {
    clearAction()
    if (!kitId.value) {
      actionError.value = '请先选择套件'
      return false
    }
    if (!selectedIds.value.length) {
      actionError.value = '请先选择图片'
      return false
    }
    if (role.value === 'standard' && selectedIds.value.length !== 1) {
      actionError.value = '标准图只能选 1 张'
      return false
    }

    assigning.value = true
    try {
      await inboxViewApi.assignToKit(kitId.value, selectedIds.value, role.value)
      actionMessage.value =
        role.value === 'standard'
          ? '已分配为标准图；需要重新走「板面处理 → 冻结模板 → 自动标注」。'
          : '已分配为待测图。'
      selectedIds.value = []
      await load()
      return true
    } catch (err) {
      actionError.value = err.message || '分配失败'
      return false
    } finally {
      assigning.value = false
    }
  }

  async function remove(fileId) {
    clearAction()
    try {
      await inboxViewApi.remove(fileId)
      selectedIds.value = selectedIds.value.filter((id) => id !== fileId)
      await load()
      actionMessage.value = '已删除。'
      return true
    } catch (err) {
      actionError.value = err.message || '删除失败'
      return false
    }
  }

  return {
    images,
    meta,
    kits,
    kitId,
    role,
    selectedIds,
    selectedCount,
    loading,
    error,
    assigning,
    actionMessage,
    actionError,
    load,
    loadKits,
    isSelected,
    toggleSelect,
    assign,
    remove,
    clearAction,
  }
}
