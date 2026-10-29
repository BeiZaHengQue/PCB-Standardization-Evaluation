import { computed, onMounted, ref } from 'vue'
import { systemViewApi } from '../api/systemview_api.js'
import { capabilityCards, checkRows, runtimeRows } from '../utils/display.js'

/** SystemView 的数据流：健康状态、能力自检、依赖问题。页面只渲染卡片。 */
export function useSystem() {
  const health = ref(null)
  const capabilities = ref(null)
  const loading = ref(false)
  const error = ref(null)

  const cards = computed(() => capabilityCards(capabilities.value))
  const checks = computed(() => checkRows(capabilities.value?.checks))
  const runtime = computed(() => runtimeRows(capabilities.value?.runtime))
  const dependencies = computed(() => capabilities.value?.dependencies || null)

  async function load() {
    loading.value = true
    error.value = null
    try {
      const [healthPayload, capabilityPayload] = await Promise.all([
        systemViewApi.getHealth(),
        systemViewApi.getCapabilities(),
      ])
      health.value = healthPayload?.data ?? null
      capabilities.value = capabilityPayload?.data ?? null
    } catch (err) {
      health.value = null
      capabilities.value = null
      error.value = err
    } finally {
      loading.value = false
    }
  }

  onMounted(load)

  return {
    health,
    capabilities,
    loading,
    error,
    cards,
    checks,
    runtime,
    dependencies,
    load,
  }
}
