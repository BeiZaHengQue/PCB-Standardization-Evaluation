<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import CaptureDialog from '../../components/CaptureDialog.vue'
import ComputerCameraDialog from '../../components/ComputerCameraDialog.vue'
import { useKitSetup } from '../../composables/useKitSetup.js'

const route = useRoute()
const router = useRouter()
const kitId = computed(() => route.params.kitId)
const cameraOpen = ref(false)

const {
  kit,
  loading,
  error,
  captureOpen,
  uploading,
  uploadError,
  uploadNotice,
  preparing,
  prepareError,
  standardImage,
  load,
  openCapture,
  onCaptureUploaded,
  uploadPc,
  prepareStandardImage,
} = useKitSetup(kitId)

function openDetail() {
  router.push({ name: 'workspace-kit-detail', params: { kitId: kitId.value } })
}

async function handlePcUpload(event) {
  await uploadPc(event)
}

async function handleCameraImported() {
  cameraOpen.value = false
  await load()
}

async function handleCaptureUploaded(payload) {
  await onCaptureUploaded(payload)
  if (!uploadError.value && standardImage.value) {
    captureOpen.value = false
  }
}

async function confirmAndOpen() {
  if (!standardImage.value || preparing.value) return
  const ready = await prepareStandardImage()
  if (ready && route.name === 'workspace-kit-setup') openDetail()
}

function exitWizard() {
  router.push({ name: 'workspace-kits' })
}

function openImage(image) {
  if (image?.relative_url) window.open(fileUrl(image.relative_url), '_blank', 'noopener')
}

onMounted(load)
</script>

<template>
  <section class="kit-setup">
    <header class="kit-setup__head">
      <div class="kit-setup__top">
        <button type="button" class="kit-setup__back" @click="exitWizard">
          ← 套件库
        </button>
        <button type="button" class="kit-setup__exit" @click="exitWizard">退出</button>
      </div>
      <p class="kit-setup__eyebrow">New Kit</p>
      <h2 class="kit-setup__title">{{ kit?.name || '创建套件' }}</h2>
      <p v-if="kit?.description" class="kit-setup__desc">{{ kit.description }}</p>
      <p class="kit-setup__hint">
        上传标准图后点「确认并进入套件详情」；待测图在发布后的检测页上传。
      </p>
    </header>

    <AsyncState :loading="loading" :error="error" empty-text="套件不存在" @retry="load">
      <div v-if="kit" class="kit-setup__body">
        <section class="setup-card">
          <div class="setup-step-head">
            <div>
              <p class="setup-card__label">上传标准图</p>
              <p class="setup-card__hint">
                套件创建只上传标准图；上传后点确认，先完成板面矫正再进入详情。
              </p>
            </div>

            <div class="setup-upload-compact">
              <label class="setup-filebox setup-filebox--compact">
                <input
                  type="file"
                  accept="image/*,.heic,.heif"
                  :disabled="uploading"
                  @change="handlePcUpload"
                />
                <span>电脑传标准图</span>
              </label>
              <button
                type="button"
                class="setup-camera-button"
                :disabled="uploading"
                title="用电脑摄像头拍标准图"
                @click="cameraOpen = true"
              >
                电脑摄像头
              </button>
            </div>
          </div>

          <div class="setup-capture">
            <div>
              <p class="setup-capture__title">手机扫码传标准图</p>
              <p class="setup-capture__hint">
                标准图一码一张；待测图在发布后的检测页扫码上传。
              </p>
            </div>
            <div class="setup-capture__actions">
              <button
                type="button"
                class="setup-btn is-primary"
                @click="openCapture"
              >
                扫码传标准图
              </button>
            </div>
          </div>

          <p v-if="uploadNotice" class="setup-feedback is-success">{{ uploadNotice }}</p>
          <p v-if="uploadError" class="setup-feedback is-error">
            {{ uploadError.message || uploadError }}
          </p>
          <p v-if="prepareError" class="setup-feedback is-error">
            {{ prepareError.message || prepareError }}
          </p>

          <div class="setup-pool">
            <p class="setup-pool__head">
              标准图：{{ standardImage ? standardImage.original_filename : '尚未上传' }}
            </p>
            <div v-if="standardImage" class="setup-gallery">
              <figure class="setup-gallery__item">
                <img
                  :src="fileUrl(standardImage.relative_url)"
                  :alt="standardImage.original_filename"
                  loading="lazy"
                  @click="openImage(standardImage)"
                />
                <figcaption>
                  <span class="setup-gallery__name">{{ standardImage.original_filename }}</span>
                  <span class="setup-gallery__role">标准图</span>
                </figcaption>
              </figure>
            </div>
            <p v-else class="setup-card__hint">还没有标准图，扫码或从右上角上传。</p>
          </div>

          <div v-if="standardImage" class="setup-actions setup-actions--right">
            <button
              type="button"
              class="setup-btn is-primary"
              :disabled="preparing"
              @click="confirmAndOpen"
            >
              {{ preparing ? '准备中…' : '确认并进入套件详情' }}
            </button>
          </div>
        </section>
      </div>
    </AsyncState>

    <div v-if="preparing" class="setup-progress" role="dialog" aria-modal="true" aria-live="polite">
      <div class="setup-progress__panel">
        <p class="setup-progress__kicker">PROCESSING</p>
        <p class="setup-progress__title">正在处理板面矫正</p>
        <div class="setup-progress__line">
          <span class="setup-progress__dot" aria-hidden="true"></span>
          正在对标准图进行板面矫正
        </div>
        <p class="setup-progress__hint">处理可能需要几十秒，请保持页面打开。</p>
      </div>
    </div>

    <CaptureDialog
      :open="captureOpen"
      :kit-id="kitId"
      :kit-name="kit?.name || ''"
      role="standard"
      @close="captureOpen = false"
      @uploaded="handleCaptureUploaded"
    />

    <ComputerCameraDialog
      :open="cameraOpen"
      :kit-id="kitId"
      :kit-name="kit?.name || ''"
      role="standard"
      @close="cameraOpen = false"
      @imported="handleCameraImported"
    />
  </section>
</template>

<style scoped>
.kit-setup {
  display: grid;
  gap: 22px;
}

.kit-setup__head {
  display: grid;
  gap: 6px;
}

.kit-setup__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.kit-setup__back,
.kit-setup__exit {
  padding: 0;
  border: 0;
  background: transparent;
  color: #16795f;
  font-size: 12px;
  cursor: pointer;
}

.kit-setup__exit {
  padding: 6px 16px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  color: #5d6561;
}

.kit-setup__eyebrow {
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.kit-setup__title {
  color: #111413;
  font-size: 28px;
  font-weight: 200;
  letter-spacing: 0.08em;
  line-height: 1.1;
}

.kit-setup__desc,
.kit-setup__hint {
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.7;
}

.kit-setup__body {
  display: grid;
  gap: 16px;
}

.setup-card {
  display: grid;
  gap: 14px;
  padding: 20px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.setup-card__label {
  color: #16795f;
  font-size: 10px;
  letter-spacing: 0.2em;
  text-transform: uppercase;
}

.setup-card__hint {
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.7;
}

.setup-step-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.setup-upload-compact {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.setup-filebox {
  position: relative;
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 0 10px;
  border: 1px dashed rgba(0, 0, 0, 0.18);
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.7);
  color: #333b38;
  font-size: 11px;
  font-weight: 300;
  cursor: pointer;
}

.setup-filebox:hover {
  border-color: rgba(22, 121, 95, 0.5);
}

.setup-camera-button {
  min-height: 30px;
  padding: 0 10px;
  border: 1px solid rgba(22, 121, 95, 0.25);
  border-radius: 9px;
  background: transparent;
  color: #16795f;
  font-size: 11px;
  font-weight: 300;
  cursor: pointer;
}

.setup-camera-button:hover:not(:disabled) {
  background: rgba(22, 121, 95, 0.06);
}

.setup-camera-button:disabled {
  opacity: 0.45;
  cursor: default;
}

.setup-filebox input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}

.setup-capture {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 14px;
  border: 1px solid rgba(22, 121, 95, 0.16);
  border-radius: 14px;
  background: rgba(22, 121, 95, 0.04);
}

.setup-capture__title {
  color: #111413;
  font-size: 13px;
  font-weight: 400;
}

.setup-capture__hint {
  margin-top: 4px;
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.setup-capture__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.setup-btn {
  height: 34px;
  padding: 0 16px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.setup-btn:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.setup-btn.is-primary {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.setup-btn.is-primary:hover:not(:disabled) {
  background: #12654f;
}

.setup-btn:disabled {
  opacity: 0.45;
  cursor: default;
}

.setup-pool {
  display: grid;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
}

.setup-pool__head {
  color: #5d6561;
  font-size: 12px;
  font-weight: 300;
}

.setup-pool__head strong {
  color: #16795f;
  font-weight: 500;
}

.setup-gallery {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
  padding: 12px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 14px;
  background: rgba(0, 0, 0, 0.018);
}

.setup-gallery__item {
  display: grid;
  gap: 6px;
  margin: 0;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: #fff;
}

.setup-gallery__item img {
  display: block;
  width: 100%;
  height: 200px;
  object-fit: contain;
  background: rgba(0, 0, 0, 0.035);
  cursor: zoom-in;
}

.setup-gallery__item figcaption {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 9px;
}

.setup-gallery__name {
  overflow: hidden;
  color: #111413;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.setup-gallery__role {
  flex: none;
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(22, 121, 95, 0.08);
  color: #16795f;
  font-size: 9px;
}

.setup-feedback {
  padding: 8px 12px;
  border-radius: 8px;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.setup-feedback.is-success {
  background: rgba(22, 121, 95, 0.08);
  color: #16795f;
}

.setup-feedback.is-error {
  background: rgba(180, 35, 24, 0.06);
  color: #b42318;
}

.setup-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 6px;
}

.setup-actions--right {
  justify-content: flex-end;
}

.setup-standard {
  display: grid;
  gap: 8px;
}

.setup-standard__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.2em;
  text-transform: uppercase;
}

.setup-standard img {
  max-width: 100%;
  max-height: 340px;
  object-fit: contain;
  justify-self: start;
  border-radius: 12px;
  background: rgba(0, 0, 0, 0.035);
  cursor: zoom-in;
}

.setup-standard__meta {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.setup-progress {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(246, 247, 245, 0.74);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}

.setup-progress__panel {
  display: grid;
  gap: 10px;
  width: min(100%, 360px);
  padding: 24px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 18px;
  background: #fff;
  box-shadow: 0 24px 64px rgba(17, 20, 19, 0.12);
}

.setup-progress__kicker {
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
  letter-spacing: 0.2em;
}

.setup-progress__title {
  color: #111413;
  font-size: 20px;
  font-weight: 300;
  letter-spacing: 0.06em;
}

.setup-progress__line {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #5d6561;
  font-size: 12px;
}

.setup-progress__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #16795f;
  animation: setup-pulse 1s ease-in-out infinite;
}

.setup-progress__steps {
  display: flex;
  gap: 12px;
  padding-top: 4px;
  color: #a0a6a2;
  font-size: 10px;
}

.setup-progress__steps .is-active {
  color: #16795f;
}

.setup-progress__steps .is-done {
  color: #5d6561;
}

.setup-progress__hint {
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.7;
}

@keyframes setup-pulse {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.8);
  }
  50% {
    opacity: 1;
    transform: scale(1);
  }
}

@media (prefers-reduced-motion: reduce) {
  .setup-progress__dot {
    animation: none;
  }
}

@media (max-width: 640px) {
  .kit-setup__title {
    font-size: 24px;
  }
}
</style>
