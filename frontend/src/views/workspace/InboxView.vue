<script setup>
import { computed, onMounted } from 'vue'
import { RouterLink } from 'vue-router'
import { useInbox } from '../../composables/useInbox.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import { formatDate, formatFileSize } from '../../utils/format.js'
import { inboxRoleText } from '../../utils/display.js'

const {
  images,
  meta,
  kits,
  kitId,
  role,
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
} = useInbox()

const feedback = computed(() =>
  actionError.value ? actionError.value.message || actionError.value : actionMessage.value,
)
const feedbackType = computed(() => (actionError.value ? 'error' : 'success'))

async function removeImage(image) {
  if (!window.confirm(`确定删除「${image.original_filename}」？这是物理删除，不可恢复。`)) {
    return
  }
  await remove(image.file_id)
}

onMounted(async () => {
  await Promise.all([load(), loadKits()])
})
</script>

<template>
  <section class="inbox-view">
    <header class="inbox-view__head">
      <div>
        <p class="inbox-view__eyebrow">Inbox</p>
        <h2 class="inbox-view__title">未分配池</h2>
        <p class="inbox-view__sub">
          共 {{ meta.total }} 张 · 标准图与待测图分池存放，不能混用 · 超过 7 天未分配会自动清理
        </p>
      </div>
      <div class="inbox-view__head-actions">
        <RouterLink class="inbox-view__link" to="/workspace/upload">上传图片</RouterLink>
        <button type="button" class="inbox-view__refresh" :disabled="loading" @click="load">
          刷新
        </button>
      </div>
    </header>

    <AsyncState
      :loading="loading"
      :error="error"
      :empty="!loading && !error && images.length === 0"
      empty-text="还没有图片，先去上传一张吧。"
      @retry="load"
    >
      <div class="inbox-toolbar">
        <select v-model="kitId" class="inbox-toolbar__select" :disabled="!kits.length">
          <option v-if="!kits.length" value="">暂无套件，请先创建</option>
          <option v-for="kit in kits" :key="kit.id" :value="kit.id">{{ kit.name }}</option>
        </select>
        <select v-model="role" class="inbox-toolbar__select">
          <option value="detection">待测图池（分配为待测图，可多张）</option>
          <option value="standard">标准图池（分配为标准图，只能 1 张）</option>
        </select>
        <button
          type="button"
          class="inbox-toolbar__assign"
          :disabled="!selectedCount || !kitId || assigning"
          @click="assign"
        >
          {{ assigning ? '分配中…' : `分配选中（${selectedCount}）` }}
        </button>
        <span v-if="feedback" class="inbox-toolbar__message" :class="`is-${feedbackType}`">
          {{ feedback }}
        </span>
      </div>

      <div class="inbox-grid">
        <article
          v-for="image in images"
          :key="image.file_id"
          class="inbox-card"
          :class="{ 'is-selected': isSelected(image.file_id) }"
          @click="toggleSelect(image.file_id)"
        >
          <div class="inbox-card__thumb">
            <img :src="fileUrl(image.thumbnail_url)" :alt="image.original_filename" loading="lazy" />
            <span v-if="isSelected(image.file_id)" class="inbox-card__check">✓</span>
            <button
              type="button"
              class="inbox-card__remove"
              title="删除"
              @click.stop="removeImage(image)"
            >
              ×
            </button>
          </div>
          <div class="inbox-card__body">
            <p class="inbox-card__name">{{ image.original_filename }}</p>
            <p class="inbox-card__meta">
              {{ image.width }}×{{ image.height }} · {{ formatFileSize(image.size_bytes) }}
            </p>
            <p class="inbox-card__meta">
              {{ image.source_format || image.content_type }} · {{ formatDate(image.uploaded_at) }}
            </p>
            <p v-if="image.intended_role" class="inbox-card__role">
              手机标记：{{ inboxRoleText(image.intended_role) }}
            </p>
          </div>
        </article>
      </div>
    </AsyncState>
  </section>
</template>

<style scoped>
.inbox-view {
  display: grid;
  gap: 24px;
}

.inbox-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.inbox-view__eyebrow {
  margin-bottom: 8px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.inbox-view__title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.inbox-view__sub {
  margin-top: 8px;
  color: #8a8f8c;
  font-size: 12px;
  font-weight: 300;
}

.inbox-view__head-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.inbox-view__link {
  color: #16795f;
  font-size: 12px;
  text-decoration: none;
}

.inbox-view__link:hover {
  text-decoration: underline;
  text-underline-offset: 4px;
}

.inbox-view__refresh {
  height: 38px;
  padding: 0 16px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: transparent;
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.inbox-view__refresh:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.03);
}

.inbox-view__refresh:disabled {
  opacity: 0.5;
  cursor: default;
}

.inbox-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.inbox-toolbar__select {
  height: 38px;
  max-width: 260px;
  padding: 0 12px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.7);
  color: #111413;
  font-size: 12px;
  font-weight: 300;
}

.inbox-toolbar__assign {
  height: 38px;
  padding: 0 18px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

.inbox-toolbar__assign:hover:not(:disabled) {
  background: #12654f;
}

.inbox-toolbar__assign:disabled {
  opacity: 0.45;
  cursor: default;
}

.inbox-toolbar__message {
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.inbox-toolbar__message.is-success {
  color: #16795f;
}

.inbox-toolbar__message.is-error {
  color: #b42318;
}

.inbox-toolbar__message.is-info {
  color: #8a8f8c;
}

.inbox-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 16px;
}

.inbox-card {
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.66);
  cursor: pointer;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.inbox-card:hover {
  border-color: rgba(0, 0, 0, 0.16);
  box-shadow: 0 16px 36px -30px rgba(0, 0, 0, 0.4);
}

.inbox-card.is-selected {
  border-color: rgba(22, 121, 95, 0.65);
  box-shadow: 0 0 0 3px rgba(22, 121, 95, 0.12);
}

.inbox-card__thumb {
  position: relative;
  display: grid;
  place-items: center;
  aspect-ratio: 4 / 3;
  background: rgba(0, 0, 0, 0.035);
  overflow: hidden;
}

.inbox-card__thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.inbox-card__check {
  position: absolute;
  top: 8px;
  left: 8px;
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #16795f;
  color: #fff;
  font-size: 12px;
}

.inbox-card__remove {
  position: absolute;
  top: 8px;
  right: 8px;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 1px solid rgba(255, 255, 255, 0.5);
  border-radius: 50%;
  background: rgba(17, 20, 19, 0.55);
  color: #fff;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}

.inbox-card__remove:hover {
  background: rgba(180, 35, 24, 0.85);
}

.inbox-card__body {
  display: grid;
  gap: 5px;
  padding: 10px 12px 12px;
}

.inbox-card__name {
  overflow: hidden;
  color: #111413;
  font-size: 12px;
  font-weight: 400;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inbox-card__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.inbox-card__role {
  color: #16795f;
  font-size: 10px;
  font-weight: 300;
}

@media (max-width: 640px) {
  .inbox-view__head {
    align-items: flex-start;
    flex-direction: column;
  }

  .inbox-toolbar__select {
    flex: 1;
    max-width: none;
  }
}
</style>
