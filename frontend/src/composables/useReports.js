import { computed, ref } from 'vue'
import { kitsViewApi } from '../api/kitsview_api.js'
import { reportsViewApi } from '../api/reportsview_api.js'

/** 报告页数据：已上线套件及其最近检测记录。 */
export function useReports({ kitLimit = 20, recordLimit = 3 } = {}) {
  const groups = ref([])
  const loading = ref(false)
  const error = ref(null)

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
            const recordPayload = await reportsViewApi.listRecords(kit.id, {
              limit: recordLimit,
              offset: 0,
            })
            return {
              kit,
              records: recordPayload?.data || [],
              total: recordPayload?.meta?.total ?? 0,
            }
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
  }
}
