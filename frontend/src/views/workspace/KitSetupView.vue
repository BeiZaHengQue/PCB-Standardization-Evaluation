<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { kitDetailViewApi } from '../../api/kitdetailview_api.js'
import { inboxViewApi } from '../../api/inboxview_api.js'
import { uploadViewApi } from '../../api/uploadview_api.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import CaptureDialog from '../../components/CaptureDialog.vue'
import InboxPoolPanel from '../../components/InboxPoolPanel.vue'
import KitFlowSteps from '../../components/KitFlowSteps.vue'
import { formatFileSize } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const kitId = computed(() => route.params.kitId)

const steps = [
  { key: 'upload', label: '上传图片' },
  { key: 'assign', label: '分配图片' },
  { key: 'confirm', label: '展示并确认' },
]

const currentStep = computed(() =>
  steps.some((step) => step.key === route.params.step) ? route.params.step : 'upload',
)

const kit = ref(null)
const images = ref([])
const poolImages = ref([])
const loading = ref(false)
const error = ref(null)

const pendingItems = ref([])
let pendingSeq = 0
const uploading = ref(false)
const uploadError = ref(null)
const uploadNotice = ref('')
const uploadRole = ref('detection')
const captureOpen = ref(false)
const captureRole = ref('detection')

const standardImage = computed(() => kit.value?.standard_image || null)
const testImages = computed(() =>
  images.value.filter((image) => image.id !== standardImage.value?.id),
)
const canGoAssign = computed(
  () => poolImages.value.length > 0 || Boolean(standardImage.value),
)
const canGoConfirm = computed(() => Boolean(standardImage.value))

async function load() {
  loading.value = true
  error.value = null
  try {
    const [kitPayload, imagePayload, poolPayload] = await Promise.all([
      kitDetailViewApi.getKit(kitId.value),
      kitDetailViewApi.listImages(kitId.value, { limit: 100 }),
      inboxViewApi.list({ limit: 200, offset: 0 }),
    ])
    kit.value = kitPayload?.data || null
    images.value = imagePayload?.data || []
    poolImages.value = poolPayload?.data || []
  } catch (err) {
    kit.value = null
    images.value = []
    poolImages.value = []
    error.value = err
  } finally {
    loading.value = false
  }
}

function onFilesChange(event) {
  const files = Array.from(event.target.files || [])
  files.forEach((file) => {
    if (!file.type.startsWith('image/') && !/\.(heic|heif)$/i.test(file.name)) return
    pendingItems.value.push({
      key: ++pendingSeq,
      file,
      previewUrl: URL.createObjectURL(file),
      status: 'pending',
      error: null,
    })
  })
  event.target.value = ''
  uploadError.value = null
  uploadNotice.value = ''
}

function removePending(key) {
  const item = pendingItems.value.find((entry) => entry.key === key)
  if (item?.previewUrl) URL.revokeObjectURL(item.previewUrl)
  pendingItems.value = pendingItems.value.filter((entry) => entry.key !== key)
}

async function uploadPending() {
  if (!pendingItems.value.length) return
  uploading.value = true
  uploadError.value = null
  uploadNotice.value = ''
  let success = 0
  try {
    for (const item of [...pendingItems.value]) {
      item.status = 'uploading'
      item.error = null
      try {
        await uploadViewApi.upload(item.file, uploadRole.value)
        item.status = 'success'
        success += 1
      } catch (err) {
        item.status = 'error'
        item.error = err
        uploadError.value = err
      }
    }

    const completed = pendingItems.value.filter((item) => item.status === 'success')
    completed.forEach((item) => {
      if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
    })
    pendingItems.value = pendingItems.value.filter((item) => item.status !== 'success')
    uploadNotice.value = `已上传 ${success} 张到${
      uploadRole.value === 'standard' ? '标准图池' : '待测图池'
    }，可以进入下一步。`
    await load()
  } finally {
    uploading.value = false
  }
}

function goStep(step) {
  if (step === 'assign' && !canGoAssign.value) return
  if (step === 'confirm' && !canGoConfirm.value) return
  router.push({
    name: 'workspace-kit-setup',
    params: { kitId: kitId.value, step },
  })
}

function openCapture(role) {
  captureRole.value = role
  captureOpen.value = true
}

async function onCaptureUploaded() {
  await load()
}

function exitWizard() {
  // 草稿套件保留；图片留在未分配池，下次可以继续。
  router.push({ name: 'workspace-kits' })
}

function finishWizard() {
  if (!canGoConfirm.value) return
  router.push({ name: 'workspace-kits' })
}

function openImage(image) {
  window.open(fileUrl(image.relative_url), '_blank', 'noopener')
}

onMounted(load)
watch(currentStep, load)

onBeforeUnmount(() => {
  pendingItems.value.forEach((item) => {
    if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
  })
})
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
      <p class="kit-setup__hint">按三步完成套件创建；中途退出会保留草稿。</p>
    </header>

    <KitFlowSteps :steps="steps" :current="currentStep" />

    <AsyncState :loading="loading" :error="error" empty-text="套件不存在" @retry="load">
      <div v-if="kit" class="kit-setup__body">
        <section v-if="currentStep === 'upload'" class="setup-card">
          <div class="setup-step-head">
            <div>
              <p class="setup-card__label">第一步 · 上传图片</p>
              <p class="setup-card__hint">
                手机扫码直接把照片导入本套件；电脑上传保留在右上角，图片进入未分配池。
              </p>
            </div>

            <div class="setup-upload-compact">
              <label class="setup-filebox setup-filebox--compact">
                <input
                  type="file"
                  accept="image/*,.heic,.heif"
                  multiple
                  :disabled="uploading"
                  @change="onFilesChange"
                />
                <span>选择图片</span>
              </label>
              <button
                type="button"
                class="setup-btn is-small"
                :disabled="!pendingItems.length || uploading"
                @click="uploadPending"
              >
                {{ uploading ? '上传中…' : `上传（${pendingItems.length}）` }}
              </button>
            </div>
          </div>

          <div class="setup-capture">
            <div>
              <p class="setup-capture__title">手机扫码上传</p>
              <p class="setup-capture__hint">
                扫码后照片直接进当前套件，不需要先经过全局池。
              </p>
            </div>
            <div class="setup-capture__actions">
              <button
                type="button"
                class="setup-btn is-primary"
                @click="openCapture('standard')"
              >
                扫码传标准图
              </button>
              <button
                type="button"
                class="setup-btn"
                @click="openCapture('detection')"
              >
                扫码传待测图
              </button>
            </div>
          </div>

          <div v-if="standardImage || testImages.length" class="setup-pool">
            <p class="setup-pool__head">
              手机已导入套件：标准图 {{ standardImage ? 1 : 0 }} · 待测图
              {{ testImages.length }}
            </p>
            <div class="setup-gallery">
              <figure v-if="standardImage" class="setup-gallery__item">
                <img
                  :src="fileUrl(standardImage.relative_url)"
                  :alt="standardImage.original_filename"
                  loading="lazy"
                />
                <figcaption>
                  <span class="setup-gallery__name">{{ standardImage.original_filename }}</span>
                  <span class="setup-gallery__role">标准图</span>
                </figcaption>
              </figure>
              <figure
                v-for="image in testImages"
                :key="image.id"
                class="setup-gallery__item"
              >
                <img
                  :src="fileUrl(image.relative_url)"
                  :alt="image.original_filename"
                  loading="lazy"
                />
                <figcaption>
                  <span class="setup-gallery__name">{{ image.original_filename }}</span>
                  <span class="setup-gallery__role">待测图</span>
                </figcaption>
              </figure>
            </div>
          </div>

          <div v-if="pendingItems.length" class="setup-pending">
            <article v-for="item in pendingItems" :key="item.key" class="setup-pending-card">
              <img :src="item.previewUrl" :alt="item.file.name" />
              <p class="setup-pending-card__name">{{ item.file.name }}</p>
              <p class="setup-pending-card__meta">{{ formatFileSize(item.file.size) }}</p>
              <p v-if="item.error" class="setup-pending-card__error">
                {{ item.error.message || item.error }}
              </p>
              <button type="button" class="setup-link" @click="removePending(item.key)">
                移除
              </button>
            </article>
          </div>

          <p v-if="uploadNotice" class="setup-feedback is-success">{{ uploadNotice }}</p>
          <p v-if="uploadError" class="setup-feedback is-error">
            {{ uploadError.message || uploadError }}
          </p>

          <div class="setup-pool">
            <p class="setup-pool__head">
              未分配池（电脑上传）已有 <strong>{{ poolImages.length }}</strong> 张
            </p>
            <div v-if="poolImages.length" class="setup-gallery">
              <figure
                v-for="image in poolImages"
                :key="image.file_id"
                class="setup-gallery__item"
              >
                <img
                  :src="fileUrl(image.relative_url)"
                  :alt="image.original_filename"
                  loading="lazy"
                />
                <figcaption>
                  <span class="setup-gallery__name">{{ image.original_filename }}</span>
                  <span class="setup-gallery__role">
                    {{ image.intended_role === 'standard' ? '标准池' : '待测池' }}
                  </span>
                </figcaption>
              </figure>
            </div>
            <p v-else class="setup-card__hint">还没有图片。</p>
          </div>

          <div class="setup-actions setup-actions--right">
            <button
              type="button"
              class="setup-btn is-primary"
              :disabled="!canGoAssign"
              @click="goStep('assign')"
            >
              下一步：分配图片
            </button>
          </div>
        </section>

        <section v-else-if="currentStep === 'assign'" class="setup-card">
          <p class="setup-card__label">第二步 · 分配图片</p>
          <p class="setup-card__hint">
            标准图与待测图是分开的两个池：分配标准图时先把下方面板角色切到「作为标准图」，
            再从标准池选 1 张；待测图从待测池多选。
          </p>

          <InboxPoolPanel :kit-id="kitId" @assigned="load" />

          <p v-if="!standardImage" class="setup-feedback is-warning">
            还需要分配 1 张标准图，才能进入下一步。
          </p>
          <p v-else class="setup-feedback is-success">
            标准图已就绪：{{ standardImage.original_filename }}
          </p>

          <div class="setup-actions">
            <button type="button" class="setup-btn" @click="goStep('upload')">上一步</button>
            <button
              type="button"
              class="setup-btn is-primary"
              :disabled="!canGoConfirm"
              @click="goStep('confirm')"
            >
              下一步：展示并确认
            </button>
          </div>
        </section>

        <section v-else class="setup-card">
          <p class="setup-card__label">第三步 · 展示并确认</p>
          <p class="setup-card__hint">确认标准图和待测图无误后，点右下角「完成创建」。</p>

          <div v-if="standardImage" class="setup-standard">
            <p class="setup-standard__label">标准图</p>
            <img
              :src="fileUrl(standardImage.relative_url)"
              :alt="standardImage.original_filename"
              @click="openImage(standardImage)"
            />
            <p class="setup-standard__meta">
              {{ standardImage.original_filename }} · {{ standardImage.width }}×{{
                standardImage.height
              }}
            </p>
          </div>
          <p v-else class="setup-feedback is-error">还没有标准图，请先返回第二步分配。</p>

          <div class="setup-pool">
            <p class="setup-pool__head">
              待测图 <strong>{{ testImages.length }}</strong> 张
            </p>
            <div v-if="testImages.length" class="setup-thumbs setup-thumbs--large">
              <figure v-for="image in testImages" :key="image.id" class="setup-thumb">
                <img
                  :src="fileUrl(image.relative_url)"
                  :alt="image.original_filename"
                  loading="lazy"
                  @click="openImage(image)"
                />
                <figcaption>{{ image.original_filename }}</figcaption>
              </figure>
            </div>
            <p v-else class="setup-card__hint">没有待测图也可以先完成创建，之后再补。</p>
          </div>

          <div class="setup-actions">
            <button type="button" class="setup-btn" @click="goStep('assign')">上一步</button>
            <button
              type="button"
              class="setup-btn is-primary"
              :disabled="!canGoConfirm"
              @click="finishWizard"
            >
              完成创建
            </button>
          </div>
        </section>
      </div>
    </AsyncState>

    <CaptureDialog
      :open="captureOpen"
      :kit-id="kitId"
      :kit-name="kit?.name || ''"
      :role="captureRole"
      @close="captureOpen = false"
      @uploaded="onCaptureUploaded"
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

.kit-setup__back:hover,
.kit-setup__exit:hover {
  text-decoration: underline;
  text-underline-offset: 4px;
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

.kit-setup__desc {
  color: #6f7672;
  font-size: 12px;
  font-weight: 300;
}

.kit-setup__hint {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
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

.setup-filebox--compact {
  min-height: 30px;
  padding: 0 10px;
  font-size: 11px;
}

.setup-btn.is-small {
  height: 30px;
  padding: 0 12px;
  font-size: 11px;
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

.setup-upload {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.setup-filebox {
  position: relative;
  display: inline-flex;
  align-items: center;
  min-height: 38px;
  padding: 0 14px;
  border: 1px dashed rgba(0, 0, 0, 0.18);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.7);
  color: #333b38;
  font-size: 12px;
  font-weight: 300;
  cursor: pointer;
}

.setup-filebox:hover {
  border-color: rgba(22, 121, 95, 0.5);
}

.setup-filebox input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}

.setup-btn {
  height: 36px;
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

.setup-role {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  color: #5d6561;
  font-size: 12px;
  font-weight: 300;
}

.setup-role__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
}

.setup-role__option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.setup-role__option input {
  accent-color: #16795f;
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

.setup-pending,
.setup-thumbs {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(130px, 1fr));
  gap: 10px;
}

.setup-pending-card,
.setup-thumb {
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.7);
}

.setup-pending-card {
  display: grid;
  gap: 4px;
  padding: 8px;
}

.setup-pending-card img,
.setup-thumb img {
  display: block;
  width: 100%;
  height: 92px;
  object-fit: contain;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.035);
  cursor: zoom-in;
}

.setup-pending-card__name,
.setup-thumb figcaption {
  overflow: hidden;
  color: #111413;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.setup-pending-card__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.setup-pending-card__error {
  color: #b42318;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.5;
}

.setup-link {
  justify-self: start;
  padding: 0;
  border: 0;
  background: transparent;
  color: #b42318;
  font-size: 10px;
  cursor: pointer;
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

.setup-thumbs {
  grid-template-columns: repeat(auto-fill, minmax(110px, 1fr));
}

.setup-thumbs--large {
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
}

.setup-thumb figcaption {
  padding: 6px 8px;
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

.setup-feedback.is-warning {
  background: rgba(180, 83, 9, 0.08);
  color: #8a5a12;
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

@media (max-width: 640px) {
  .kit-setup__title {
    font-size: 24px;
  }
}
</style>
