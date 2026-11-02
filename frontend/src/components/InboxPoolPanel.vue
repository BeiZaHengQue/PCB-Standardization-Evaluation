<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { inboxViewApi } from '../api/inboxview_api.js'
import { fileUrl } from '../api/client.js'
import { formatFileSize } from '../utils/format.js'

const props = defineProps({
  kitId: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})

const emit = defineEmits(['assigned'])

const images = ref([])
const loading = ref(false)
const error = ref(null)
const selectedIds = ref([])
const role = ref('detection')
const assigning = ref(false)
const actionError = ref(null)
const actionMessage = ref('')

const selectedCount = computed(() => selectedIds.value.length)

function isSelected(fileId) {
  return selectedIds.value.includes(fileId)
}

function toggleSelect(fileId) {
  const index = selectedIds.value.indexOf(fileId)
  if (index >= 0) selectedIds.value.splice(index, 1)
  else selectedIds.value.push(fileId)
  actionError.value = null
  actionMessage.value = ''
}

async function load() {
  loading.value = true
  error.value = null
  try {
    // 标准池与待测池物理分开：看哪个池就只能分配哪个角色。
    const payload = await inboxViewApi.list({
      limit: 200,
      offset: 0,
      role: role.value,
    })
    images.value = payload?.data || []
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

watch(role, () => {
  selectedIds.value = []
  actionError.value = null
  actionMessage.value = ''
  load()
})

async function assign() {
  actionError.value = null
  actionMessage.value = ''
  if (props.disabled) {
    actionError.value = '套件已发布，先下线才能分配图片'
    return
  }
  if (!props.kitId) {
    actionError.value = '缺少套件'
    return
  }
  if (!selectedIds.value.length) {
    actionError.value = '请先选择图片'
    return
  }
  if (role.value === 'standard' && selectedIds.value.length !== 1) {
    actionError.value = '标准图只能选 1 张'
    return
  }

  assigning.value = true
  try {
    const payload = await inboxViewApi.assignToKit(props.kitId, selectedIds.value, role.value)
    actionMessage.value =
      role.value === 'standard'
        ? '已分配为标准图；正在重新执行板面处理 → 冻结模板 → 自动标注。'
        : '已分配为待测图。'
    selectedIds.value = []
    await load()
    emit('assigned', {
      role: role.value,
      images: payload?.data?.images || [],
      warnings: payload?.data?.warnings || [],
      auto_setup: payload?.data?.auto_setup || null,
    })
  } catch (err) {
    actionError.value = err.message || '分配失败'
  } finally {
    assigning.value = false
  }
}

async function remove(image) {
  if (props.disabled) {
    actionError.value = '套件已发布，先下线才能操作'
    return
  }
  if (!window.confirm(`确定物理删除「${image.original_filename}」？删除后不可恢复。`)) {
    return
  }
  actionError.value = null
  actionMessage.value = ''
  try {
    await inboxViewApi.remove(image.file_id)
    selectedIds.value = selectedIds.value.filter((id) => id !== image.file_id)
    await load()
    actionMessage.value = '已删除。'
  } catch (err) {
    actionError.value = err.message || '删除失败'
  }
}

defineExpose({ reload: load })

onMounted(load)
</script>

<template>
  <section class="inbox-pool">
    <header class="inbox-pool__head">
      <div>
        <p class="inbox-pool__eyebrow">Inbox</p>
        <h3 class="inbox-pool__title">未分配池</h3>
        <p class="inbox-pool__sub">
          当前查看：{{ role === 'standard' ? '标准池' : '待测池' }} · 共
          {{ images.length }} 张；标准图与待测图分池存放，套件里删除的图片会退回原池，
          7 天内可重新分配或物理删除。
        </p>
      </div>
      <button type="button" class="inbox-pool__refresh" :disabled="loading" @click="load">
        刷新
      </button>
    </header>

    <div v-if="images.length" class="inbox-pool__toolbar">
      <select v-model="role" class="inbox-pool__select" :disabled="assigning || disabled">
        <option value="detection">待测图池 → 分配为待测图</option>
        <option value="standard">标准图池 → 分配为标准图</option>
      </select>
      <button
        type="button"
        class="inbox-pool__assign"
        :disabled="!selectedCount || !kitId || assigning || disabled"
        @click="assign"
      >
        {{ assigning ? '分配中…' : `分配选中（${selectedCount}）` }}
      </button>
      <span v-if="actionMessage" class="inbox-pool__message is-success">{{ actionMessage }}</span>
      <span v-if="actionError" class="inbox-pool__message is-error">{{ actionError }}</span>
    </div>

    <p v-if="loading" class="inbox-pool__empty">正在读取未分配池…</p>
    <p v-else-if="error" class="inbox-pool__empty is-error">
      {{ error.message || error }}
    </p>
    <p v-else-if="!images.length" class="inbox-pool__empty">未分配池为空。</p>
    <div v-else class="inbox-pool__grid">
      <article
        v-for="image in images"
        :key="image.file_id"
        class="pool-card"
        :class="{ 'is-selected': isSelected(image.file_id) }"
        @click="toggleSelect(image.file_id)"
      >
        <img :src="fileUrl(image.thumbnail_url)" :alt="image.original_filename" loading="lazy" />
        <div class="pool-card__body">
          <p class="pool-card__name">{{ image.original_filename }}</p>
          <p class="pool-card__meta">
            {{ image.width }}×{{ image.height }} · {{ formatFileSize(image.size_bytes) }}
          </p>
        </div>
        <button
          type="button"
          class="pool-card__delete"
          :disabled="disabled"
          @click.stop="remove(image)"
        >
          删除
        </button>
      </article>
    </div>
  </section>
</template>

<style scoped>
.inbox-pool {
  display: grid;
  gap: 12px;
  padding: 18px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.54);
}

.inbox-pool__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.inbox-pool__eyebrow {
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.inbox-pool__title {
  margin-top: 4px;
  color: #111413;
  font-size: 18px;
  font-weight: 300;
  letter-spacing: 0.08em;
}

.inbox-pool__sub {
  margin-top: 6px;
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.inbox-pool__refresh {
  flex: none;
  height: 32px;
  padding: 0 14px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.inbox-pool__refresh:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.inbox-pool__toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.inbox-pool__select {
  height: 34px;
  padding: 0 10px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 9px;
  background: #fff;
  color: #111413;
  font-size: 11px;
}

.inbox-pool__assign {
  height: 34px;
  padding: 0 16px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 11px;
  cursor: pointer;
}

.inbox-pool__assign:hover:not(:disabled) {
  background: #12654f;
}

.inbox-pool__assign:disabled {
  opacity: 0.45;
  cursor: default;
}

.inbox-pool__message {
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.inbox-pool__message.is-success {
  color: #16795f;
}

.inbox-pool__message.is-error {
  color: #b42318;
}

.inbox-pool__empty {
  padding: 20px 0;
  color: #a0a6a2;
  font-size: 12px;
  font-weight: 300;
  text-align: center;
}

.inbox-pool__empty.is-error {
  color: #b42318;
}

.inbox-pool__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 10px;
}

.pool-card {
  display: grid;
  gap: 6px;
  padding: 6px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.7);
  cursor: pointer;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.pool-card:hover {
  border-color: rgba(0, 0, 0, 0.16);
}

.pool-card.is-selected {
  border-color: rgba(22, 121, 95, 0.6);
  box-shadow: 0 0 0 3px rgba(22, 121, 95, 0.1);
}

.pool-card > img {
  width: 100%;
  height: 95px;
  object-fit: contain;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.035);
}

.pool-card__body {
  display: grid;
  gap: 3px;
}

.pool-card__name {
  overflow: hidden;
  color: #111413;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pool-card__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.pool-card__delete {
  justify-self: start;
  padding: 2px 9px;
  border: 1px solid rgba(180, 35, 24, 0.18);
  border-radius: 999px;
  background: transparent;
  color: #b42318;
  font-size: 10px;
  cursor: pointer;
}

.pool-card__delete:hover {
  background: rgba(180, 35, 24, 0.06);
}

.pool-card__delete:disabled {
  opacity: 0.45;
  cursor: default;
}
</style>
