import { computed, ref } from 'vue'
import { overviewViewApi } from '../api/overviewview_api.js'

/** 概览页数据：套件统计、最近套件、最近任务。 */
export function useOverview() {
  const kits = ref([])
  const jobs = ref([])
  const kitTotal = ref(0)
  const jobTotal = ref(0)
  const loading = ref(false)
  const error = ref(null)

  const stats = computed(() => {
    const byStatus = (status) => kits.value.filter((kit) => kit.status === status).length
    return {
      kits: kitTotal.value,
      ready: byStatus('ready'),
      annotating: byStatus('annotating'),
      draft: byStatus('draft'),
      jobs: jobTotal.value,
      running: jobs.value.filter((job) => ['queued', 'running'].includes(job.status)).length,
    }
  })

  const recentKits = computed(() =>
    [...kits.value]
      .sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')))
      .slice(0, 5),
  )
  const recentJobs = computed(() => jobs.value.slice(0, 6))

  async function load() {
    loading.value = true
    error.value = null
    try {
      const [kitPayload, jobPayload] = await Promise.all([
        overviewViewApi.listKits({ limit: 100 }),
        overviewViewApi.listJobs({ limit: 6 }),
      ])
      kits.value = kitPayload?.data || []
      jobs.value = jobPayload?.data || []
      kitTotal.value = kitPayload?.meta?.total ?? kits.value.length
      jobTotal.value = jobPayload?.meta?.total ?? jobs.value.length
    } catch (err) {
      kits.value = []
      jobs.value = []
      error.value = err
    } finally {
      loading.value = false
    }
  }

  return {
    kits,
    jobs,
    stats,
    recentKits,
    recentJobs,
    loading,
    error,
    load,
  }
}
