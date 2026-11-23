<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import AsyncState from '../components/AsyncState.vue'
import { useMobileCapture } from '../composables/useMobileCapture.js'
import { formatFileSize } from '../utils/format.js'

const route = useRoute()
const token = computed(() => String(route.params.token || ''))
const {
  session,
  loading,
  error,
  uploadError,
  uploading,
  uploadingIndex,
  statusText,
  active,
  isStandard,
  roleText,
  countText,
  expiresText,
  load,
  upload,
} = useMobileCapture(token)

const files = ref([])
const cameraInput = ref(null)
const albumInput = ref(null)
let seq = 0

function toItem(file) {
  return {
    key: ++seq,
    file,
    url: URL.createObjectURL(file),
  }
}

function revokeFiles() {
  files.value.forEach((item) => URL.revokeObjectURL(item.url))
}

function addFiles(fileList) {
  const incoming = Array.from(fileList || [])
  if (!incoming.length) return
  if (isStandard.value) {
    revokeFiles()
    files.value = [toItem(incoming[0])]
    return
  }
  files.value = [...files.value, ...incoming.map(toItem)]
}

function onFilesChange(event) {
  addFiles(event.target.files)
  event.target.value = ''
}

function removeFile(key) {
  const target = files.value.find((item) => item.key === key)
  if (target) URL.revokeObjectURL(target.url)
  files.value = files.value.filter((item) => item.key !== key)
}

function clearFiles() {
  revokeFiles()
  files.value = []
}

async function submit() {
  if (!active.value || !files.value.length) return
  const selected = files.value.map((item) => item.file)
  const ok = await upload(selected)
  if (ok) clearFiles()
}

function openCamera() {
  cameraInput.value?.click()
}

function openAlbum() {
  albumInput.value?.click()
}

onMounted(load)
onBeforeUnmount(revokeFiles)
</script>

<template>
  <main class="mobile-capture">
    <header class="mobile-capture__head">
      <p class="mobile-capture__eyebrow">Capture</p>
      <h1 class="mobile-capture__title">PCB 拍照上传</h1>
      <p class="mobile-capture__sub">
        {{ active ? '拍照或选图，确认后上传' : statusText }}
      </p>
    </header>

    <AsyncState :loading="loading" :error="error" @retry="load">
      <template v-if="session">
        <section class="mobile-card mobile-summary">
          <div class="mobile-summary__row">
            <div>
              <p class="mobile-label">套件</p>
              <p class="mobile-value">{{ session.kit_name || '套件已删除' }}</p>
            </div>
            <span class="mobile-status" :class="{ 'is-closed': !active }">
              {{ statusText }}
            </span>
          </div>
          <div class="mobile-summary__row">
            <div>
              <p class="mobile-label">用途</p>
              <p class="mobile-value">{{ roleText }}</p>
            </div>
            <div class="mobile-summary__right">
              <p class="mobile-label">已上传</p>
              <p class="mobile-value">{{ countText }}</p>
            </div>
          </div>
          <p v-if="expiresText" class="mobile-hint">{{ expiresText }}</p>
        </section>

        <section v-if="active" class="mobile-card">
          <div class="mobile-upload__head">
            <div>
              <p class="mobile-label">{{ isStandard ? '标准图' : '待测图' }}</p>
              <p class="mobile-hint">
                {{
                  isStandard
                    ? '拍一张清晰的整板照片，上传后回电脑端确认并完成板面矫正。'
                    : '可连续拍照或从相册多选，有效期内不限张数。'
                }}
              </p>
            </div>
          </div>

          <div class="mobile-actions">
            <button type="button" class="mobile-button" @click="openCamera">拍照</button>
            <button type="button" class="mobile-button" @click="openAlbum">从相册选</button>
          </div>
          <input
            ref="cameraInput"
            type="file"
            accept="image/*"
            capture="environment"
            hidden
            @change="onFilesChange"
          />
          <input
            ref="albumInput"
            type="file"
            accept="image/*,.heic,.heif"
            :multiple="!isStandard"
            hidden
            @change="onFilesChange"
          />

          <div v-if="files.length" class="mobile-queue">
            <article v-for="item in files" :key="item.key" class="mobile-item">
              <img :src="item.url" :alt="item.file.name" />
              <div class="mobile-item__body">
                <p class="mobile-item__name">{{ item.file.name || '照片' }}</p>
                <p class="mobile-item__meta">{{ formatFileSize(item.file.size) }}</p>
              </div>
              <button
                type="button"
                class="mobile-item__remove"
                :disabled="uploading"
                @click="removeFile(item.key)"
              >
                移除
              </button>
            </article>
          </div>

          <p v-if="uploading" class="mobile-hint">
            正在上传第 {{ uploadingIndex }} / {{ files.length }} 张…
          </p>
          <p v-if="uploadError" class="mobile-error">
            {{ uploadError.message || uploadError }}
          </p>

          <button
            type="button"
            class="mobile-button is-primary mobile-submit"
            :disabled="!files.length || uploading"
            @click="submit"
          >
            {{ uploading ? '上传中…' : `上传（${files.length}）` }}
          </button>
        </section>

        <section v-else class="mobile-card mobile-closed">
          <p class="mobile-value">
            {{ session.status === 'consumed' ? '本次上传已完成，可以回到电脑端继续操作。' : '二维码已失效，请在电脑端重新生成。' }}
          </p>
        </section>
      </template>
    </AsyncState>
  </main>
</template>

<style scoped>
.mobile-capture {
  min-height: 100svh;
  padding: calc(20px + env(safe-area-inset-top)) 16px
    calc(24px + env(safe-area-inset-bottom));
  /* 沿用 App.vue 的全局背景，不在这里覆盖成纯色。 */
  background: transparent;
  color: #0f172a;
}

.mobile-capture__head {
  max-width: 560px;
  margin: 0 auto 16px;
}

.mobile-capture__eyebrow {
  color: #94a3b8;
  font-size: 10px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.mobile-capture__title {
  margin-top: 6px;
  color: #0f172a;
  font-size: 24px;
  font-weight: 300;
  letter-spacing: 0.08em;
}

.mobile-capture__sub {
  margin-top: 6px;
  color: #64748b;
  font-size: 13px;
  font-weight: 300;
}

.mobile-card {
  display: grid;
  gap: 12px;
  max-width: 560px;
  margin: 0 auto 12px;
  padding: 16px;
  border: 1px solid #e2e8f0;
  border-radius: 16px;
  background: #fff;
}

.mobile-summary__row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.mobile-summary__right {
  text-align: right;
}

.mobile-label {
  color: #94a3b8;
  font-size: 11px;
  letter-spacing: 0.08em;
}

.mobile-value {
  margin-top: 3px;
  color: #0f172a;
  font-size: 15px;
  font-weight: 500;
  line-height: 1.5;
}

.mobile-hint {
  color: #64748b;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.mobile-status {
  flex: none;
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(22, 121, 95, 0.1);
  color: #16795f;
  font-size: 11px;
}

.mobile-status.is-closed {
  background: rgba(180, 35, 24, 0.08);
  color: #b42318;
}

.mobile-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.mobile-button {
  min-height: 46px;
  padding: 0 14px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
  color: #0f172a;
  font-size: 14px;
  cursor: pointer;
}

.mobile-button.is-primary {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.mobile-button:disabled {
  opacity: 0.45;
  cursor: default;
}

.mobile-submit {
  width: 100%;
  margin-top: 4px;
}

.mobile-queue {
  display: grid;
  gap: 8px;
}

.mobile-item {
  display: grid;
  grid-template-columns: 60px minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
  padding: 8px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.mobile-item img {
  width: 60px;
  height: 60px;
  border-radius: 8px;
  object-fit: cover;
  background: #f1f5f9;
}

.mobile-item__body {
  min-width: 0;
}

.mobile-item__name {
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mobile-item__meta {
  margin-top: 2px;
  color: #94a3b8;
  font-size: 10px;
}

.mobile-item__remove {
  padding: 4px 8px;
  border: 0;
  background: transparent;
  color: #b42318;
  font-size: 11px;
  cursor: pointer;
}

.mobile-error {
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(180, 35, 24, 0.06);
  color: #b42318;
  font-size: 12px;
  line-height: 1.6;
}

.mobile-closed {
  text-align: center;
}

@media (max-width: 380px) {
  .mobile-capture {
    padding-right: 12px;
    padding-left: 12px;
  }

  .mobile-actions {
    grid-template-columns: 1fr;
  }
}
</style>
