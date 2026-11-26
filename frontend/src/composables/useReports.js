import { computed, ref } from 'vue'
import { kitsViewApi } from '../api/kitsview_api.js'
import { reportsViewApi } from '../api/reportsview_api.js'

/** 报告页数据：已上线套件及其全部检测记录。 */
export function useReports({ kitLimit = 20, recordPageSize = 100 } = {}) {
  const groups = ref([])
  const loading = ref(false)
  const error = ref(null)

  const GROUP_STATES = Object.freeze({
    COLLAPSED: 'collapsed',
    EXPANDED: 'expanded',
  })
  const GROUP_TRANSITIONS = Object.freeze({
    [GROUP_STATES.COLLAPSED]: GROUP_STATES.EXPANDED,
    [GROUP_STATES.EXPANDED]: GROUP_STATES.COLLAPSED,
  })
  const groupStates = ref({})

  function groupState(kitId) {
    return groupStates.value[kitId] || GROUP_STATES.COLLAPSED
  }

  function isExpanded(kitId) {
    return groupState(kitId) === GROUP_STATES.EXPANDED
  }

  function toggleGroup(kitId) {
    const next = GROUP_TRANSITIONS[groupState(kitId)]
    groupStates.value = { ...groupStates.value, [kitId]: next }
  }

  const stats = computed(() => {
    const records = groups.value.flatMap((group) => group.records)
    return {
      kits: groups.value.length,
      records: groups.value.reduce((sum, group) => sum + group.total, 0),
      displayed: records.length,
      succeeded: records.filter((record) => record.status === 'succeeded').length,
      failed: records.filter((record) => record.status === 'failed').length,
    }
  })

  async function load() {
    loading.value = true
    error.value = null
    try {
      const kitPayload = await kitsViewApi.list({
        limit: kitLimit,
        offset: 0,
        status: 'ready',
      })
      const kits = kitPayload?.data || []
      groups.value = await Promise.all(
        kits.map(async (kit) => {
          try {
            const records = []
            let offset = 0
            let total = 0
            do {
              const recordPayload = await reportsViewApi.listRecords(kit.id, {
                limit: recordPageSize,
                offset,
              })
              const page = recordPayload?.data || []
              records.push(...page)
              total = recordPayload?.meta?.total ?? records.length
              offset += page.length
              if (!page.length) break
            } while (records.length < total)
            return { kit, records, total }
          } catch (err) {
            return { kit, records: [], total: 0, error: err }
          }
        }),
      )
    } catch (err) {
      groups.value = []
      error.value = err
    } finally {
      loading.value = false
    }
  }

  return {
    groups,
    stats,
    loading,
    error,
    load,
    isExpanded,
    toggleGroup,
  }
}
