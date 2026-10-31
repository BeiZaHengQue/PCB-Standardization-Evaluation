<script setup>
import { ref } from 'vue'
import { RouterLink } from 'vue-router'
import { useUploadQueue } from '../../composables/useUploadQueue.js'
import { formatFileSize } from '../../utils/format.js'
import { uploadStatusText } from '../../utils/display.js'

// 上传目标池：标准池留给建套件的标准图，待测池给检测用。
const role = ref('detection')
const { items, pendingCount, uploading, successCount, addFiles, removeItem, uploadItem, uploadAll } =
  useUploadQueue(role)

function onFiles(event) {
  addFiles(Array.from(event.target.files || []))
  event.target.value = ''
}

function onDrop(event) {
  addFiles(Array.from(event.dataTransfer?.files || []))
}
</script>

<template>
  <section class="upload-view">
    <header class="upload-view__head">
      <div>
        <p class="upload-view__eyebrow">Upload</p>
        <h2 class="upload-view__title">上传图片</h2>
        <p class="upload-view__sub">
          从电脑选择图片上传到未分配池；原图直传，HEIC 由服务端转成 JPEG。
        </p>
      </div>
      <RouterLink class="upload-view__link" to="/workspace/inbox">
        去未分配池查看
      </RouterLink>
    </header>

    <div class="upload-view__role">
      <span class="upload-view__role-label">上传到</span>
      <label class="upload-view__role-option">
        <input v-model="role" type="radio" value="standard" />
        标准图池（建套件用）
      </label>
      <label class="upload-view__role-option">
        <input v-model="role" type="radio" value="detection" />
        待测图池（检测用）
      </label>
    </div>

    <label
      class="dropzone"
      @dragover.prevent
      @drop.prevent="onDrop"
    >
      <input
        class="dropzone__input"
        type="file"
        accept="image/*,.heic,.heif"
        multiple
        @change="onFiles"
      />
      <span class="dropzone__icon" aria-hidden="true">＋</span>
      <span class="dropzone__title">点击选择图片，或拖拽到这里</span>
      <span class="dropzone__hint">支持 JPEG / PNG / HEIC，可多选</span>
    </label>

    <div v-if="items.length" class="upload-list">
      <article v-for="item in items" :key="item.key" class="upload-item">
        <img class="upload-item__preview" :src="item.previewUrl" :alt="item.file.name" />
        <div class="upload-item__body">
          <p class="upload-item__name">{{ item.file.name }}</p>
          <p class="upload-item__meta">
            {{ formatFileSize(item.file.size) }} · {{ item.file.type || '未知类型' }}
          </p>
          <p v-if="item.error" class="upload-item__error">
            {{ item.error.message || item.error }}
            <template v-if="item.error.code">（{{ item.error.code }}）</template>
          </p>
          <p v-else-if="item.result" class="upload-item__ok">
            已上传 · {{ item.result.width }}×{{ item.result.height }}
            <template v-if="item.result.source_format"> · {{ item.result.source_format }}</template>
            · file_id {{ String(item.result.file_id).slice(0, 8) }}
          </p>
          <p v-else class="upload-item__status" :class="`upload-item__status--${item.status}`">
            {{ uploadStatusText(item.status) }}
          </p>
        </div>
        <div class="upload-item__actions">
          <button
            v-if="item.status === 'error'"
            type="button"
            class="upload-item__action"
            @click="uploadItem(item)"
          >
            重试
          </button>
          <button
            type="button"
            class="upload-item__action"
            :disabled="item.status === 'uploading'"
            @click="removeItem(item.key)"
          >
            移除
          </button>
        </div>
      </article>
    </div>

    <footer class="upload-view__actions">
      <button
        type="button"
        class="upload-view__upload"
        :disabled="!pendingCount || uploading"
        @click="uploadAll"
      >
        {{ uploading ? '上传中…' : `上传全部（${pendingCount}）` }}
      </button>
      <span class="upload-view__hint">
        已上传 {{ successCount }} 张；成功后可在「未分配池」看到。
      </span>
    </footer>
  </section>
</template>

<style scoped>
.upload-view {
  display: grid;
  gap: 24px;
}

.upload-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.upload-view__eyebrow {
  margin-bottom: 8px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.upload-view__title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.upload-view__sub {
  margin-top: 8px;
  color: #6f7672;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.upload-view__link {
  flex: none;
  color: #16795f;
  font-size: 12px;
  text-decoration: none;
}

.upload-view__link:hover {
  text-decoration: underline;
  text-underline-offset: 4px;
}

.upload-view__role {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  margin-bottom: 16px;
  font-size: 14px;
}

.upload-view__role-label {
  color: #556;
}

.upload-view__role-option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.dropzone {
  position: relative;
  display: grid;
  justify-items: center;
  gap: 8px;
  padding: 44px 24px;
  border: 1px dashed rgba(0, 0, 0, 0.18);
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.5);
  cursor: pointer;
  transition:
    border-color 160ms ease,
    background-color 160ms ease;
}

.dropzone:hover {
  border-color: rgba(22, 121, 95, 0.5);
  background: rgba(255, 255, 255, 0.75);
}

.dropzone__input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}

.dropzone__icon {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border: 1px solid rgba(0, 0, 0, 0.14);
  border-radius: 50%;
  color: #5d6561;
  font-size: 18px;
  font-weight: 200;
}

.dropzone__title {
  color: #333b38;
  font-size: 13px;
  font-weight: 300;
  letter-spacing: 0.06em;
}

.dropzone__hint {
  color: #a0a6a2;
  font-size: 11px;
  font-weight: 300;
}

.upload-list {
  display: grid;
  gap: 10px;
}

.upload-item {
  display: grid;
  grid-template-columns: 84px minmax(0, 1fr) auto;
  gap: 14px;
  align-items: center;
  padding: 10px 14px 10px 10px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.66);
}

.upload-item__preview {
  width: 84px;
  height: 62px;
  object-fit: contain;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.035);
}

.upload-item__body {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.upload-item__name {
  overflow: hidden;
  color: #111413;
  font-size: 13px;
  font-weight: 400;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.upload-item__meta,
.upload-item__status {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.upload-item__status--pending {
  color: #8a8f8c;
}

.upload-item__status--uploading {
  color: #b45309;
}

.upload-item__status--success {
  color: #16795f;
}

.upload-item__ok {
  color: #16795f;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.upload-item__error {
  color: #b42318;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.upload-item__actions {
  display: flex;
  gap: 6px;
}

.upload-item__action {
  padding: 4px 10px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.upload-item__action:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.upload-item__action:disabled {
  opacity: 0.5;
  cursor: default;
}

.upload-view__actions {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.upload-view__upload {
  height: 44px;
  padding: 0 28px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 13px;
  font-weight: 400;
  letter-spacing: 0.08em;
  cursor: pointer;
}

.upload-view__upload:hover:not(:disabled) {
  background: #12654f;
}

.upload-view__upload:disabled {
  opacity: 0.45;
  cursor: default;
}

.upload-view__hint {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

@media (max-width: 640px) {
  .upload-view__head {
    align-items: flex-start;
    flex-direction: column;
  }

  .upload-item {
    grid-template-columns: 68px minmax(0, 1fr);
  }

  .upload-item__preview {
    width: 68px;
    height: 52px;
  }

  .upload-item__actions {
    grid-column: 1 / -1;
    justify-content: flex-end;
  }
}
</style>
