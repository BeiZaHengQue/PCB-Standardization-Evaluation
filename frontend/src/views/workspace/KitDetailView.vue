<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { kitDetailViewApi } from '../../api/kitdetailview_api.js'
import { uploadViewApi } from '../../api/uploadview_api.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import InboxPoolPanel from '../../components/InboxPoolPanel.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { formatDate, formatFileSize } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const kitId = computed(() => route.params.kitId)

const kit = ref(null)
const images = ref([])
const loading = ref(false)
const error = ref(null)

const pendingItems = ref([])
let pendingSeq = 0
const fileInput = ref(null)
// 上传目标池：与「上传图片」页一致，标准池建套件用、待测池检测用。
const uploadRole = ref('detection')
const uploading = ref(false)
const uploadError = ref(null)
const uploadNotice = ref('')
const deletingId = ref('')
const previewImage = ref(null)
const inboxPool = ref(null)
const publishing = ref(false)
const publishError = ref(null)

const pipeline = ref({
  active: false,
  error: '',
  steps: [
    { key: 'processing', label: '板面矫正', status: 'pending', message: '' },
    { key: 'template', label: '冻结模板', status: 'pending', message: '' },
    { key: 'annotation', label: '自动标注', status: 'pending', message: '' },
  ],
})

const pipelineVisible = computed(
  () =>
    pipeline.value.active ||
    Boolean(pipeline.value.error) ||
    pipeline.value.steps.some((step) => step.status !== 'pending'),
)

const publishIssues = computed(() => {
  if (publishError.value?.details?.blocking_issues) {
    return publishError.value.details.blocking_issues
  }
  return kit.value?.publish_check?.blocking_issues || []
})

const standardImage = computed(() => kit.value?.standard_image || null)
const testImages = computed(() =>
  images.value.filter((image) => image.id !== standardImage.value?.id),
)
const locked = computed(() => kit.value?.status === 'ready')
const annotationSummary = computed(
  () => kit.value?.annotation_summary || { total: 0, confirmed: 0 },
)

async function load() {
  loading.value = true
  error.value = null
  try {
    const [kitPayload, imagePayload] = await Promise.all([
      kitDetailViewApi.getKit(kitId.value),
      kitDetailViewApi.listImages(kitId.value, { limit: 100 }),
    ])
    kit.value = kitPayload?.data || null
    images.value = imagePayload?.data || []
  } catch (err) {
    kit.value = null
    images.value = []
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
  if (!pendingItems.value.length) {
    uploadError.value = '请先选择图片'
    return
  }

  uploading.value = true
  uploadError.value = null
  uploadNotice.value = ''
  let success = 0
  let failed = 0
  try {
    for (const item of [...pendingItems.value]) {
      if (item.status === 'uploading') continue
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
        failed += 1
      }
    }

    const completed = pendingItems.value.filter((item) => item.status === 'success')
    completed.forEach((item) => {
      if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
    })
    pendingItems.value = pendingItems.value.filter((item) => item.status !== 'success')
    uploadNotice.value = `已上传 ${success} 张到未分配池${
      failed ? `，${failed} 张失败` : ''
    }。请在上方未分配池中选择标准图 / 待测图并分配。`
    await inboxPool.value?.reload()
  } finally {
    uploading.value = false
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function setStep(key, status, message = '') {
  const step = pipeline.value.steps.find((item) => item.key === key)
  if (!step) return
  step.status = status
  step.message = message
}

function statusText(status) {
  return (
    {
      pending: '等待',
      running: '进行中',
      success: '完成',
      warning: '需注意',
      error: '失败',
    }[status] || ''
  )
}

function resetPipeline() {
  pipeline.value = {
    active: false,
    error: '',
    steps: [
      { key: 'processing', label: '板面矫正', status: 'pending', message: '' },
      { key: 'template', label: '冻结模板', status: 'pending', message: '' },
      { key: 'annotation', label: '自动标注', status: 'pending', message: '' },
    ],
  }
}

async function pollJob(fetcher, jobId, timeoutMs = 120000) {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    const payload = await fetcher(jobId)
    const job = payload?.data || payload
    if (['succeeded', 'completed'].includes(job.status)) return job
    if (['failed', 'cancelled', 'canceled'].includes(job.status)) {
      throw new Error(job.error?.message || '任务执行失败')
    }
    await sleep(1000)
  }
  throw new Error('任务超时，请稍后重试')
}

/**
 * 标准图分配后，后端已经启动「板面处理 → 冻结模板 → 自动标注」。
 * 前端只轮询 auto_setup.processing_job_id，不再手动调三个接口。
 */
async function runAutoSetup(autoSetup) {
  if (!autoSetup || pipeline.value.active) return
  resetPipeline()
  pipeline.value.active = true
  try {
    if (!autoSetup.processing_job_id) {
      const message = autoSetup.error?.message || '自动处理没有启动，请重新分配标准图'
      pipeline.value.error = message
      setStep('processing', 'error', message)
      return
    }

    setStep('processing', 'running')
    const processing = await pollJob(
      (jobId) => kitDetailViewApi.getJob(jobId),
      autoSetup.processing_job_id,
    )
    const result = processing.result || {}
    setStep(
      'processing',
      'success',
      result.quality?.review_required ? '完成，建议复核板面' : '完成',
    )

    const auto = result.auto_setup || {}
    if (auto.template_id) {
      setStep('template', 'success', auto.template_version ? `v${auto.template_version}` : '完成')
    } else {
      setStep('template', 'error', auto.error?.message || '冻结模板失败')
    }

    if (auto.annotation_job_id) {
      setStep('annotation', 'running')
      try {
        const annotationJob = await pollJob(
          (jobId) => kitDetailViewApi.getJob(jobId),
          auto.annotation_job_id,
        )
        const createdCount =
          annotationJob.result?.created ?? annotationJob.result?.kept ?? 0
        setStep('annotation', 'success', `生成 ${createdCount} 个候选框`)
      } catch (err) {
        setStep(
          'annotation',
          'warning',
          err.code === 'model_not_ready'
            ? '模型未就绪，可稍后在标注页重跑自动标注'
            : err.message || '自动标注失败',
        )
      }
    } else if (auto.error) {
      setStep(
        'annotation',
        auto.error.code === 'model_not_ready' ? 'warning' : 'error',
        auto.error.message,
      )
    }
    await load()
  } catch (err) {
    pipeline.value.error = err.message || '自动处理失败'
    const running = pipeline.value.steps.find((step) => step.status === 'running')
    if (running) {
      running.status = 'error'
      running.message = pipeline.value.error
    }
  } finally {
    pipeline.value.active = false
  }
}

async function onPoolAssigned(payload) {
  await load()
  if (payload?.role !== 'standard') return
  if (payload.auto_setup) {
    await runAutoSetup(payload.auto_setup)
  } else {
    pipeline.value.error = '后端没有返回自动处理任务，请重新分配标准图'
    setStep('processing', 'error', pipeline.value.error)
  }
}

async function publishKit() {
  if (!window.confirm('发布后套件详情进入只读，确定发布？')) return
  publishing.value = true
  publishError.value = null
  try {
    const payload = await kitDetailViewApi.publish(kitId.value)
    kit.value = payload?.data || kit.value
    await load()
  } catch (err) {
    publishError.value = err
  } finally {
    publishing.value = false
  }
}

async function unpublishKit() {
  if (!window.confirm('下线后套件恢复可编辑，确定下线？')) return
  publishing.value = true
  publishError.value = null
  try {
    const payload = await kitDetailViewApi.unpublish(kitId.value)
    kit.value = payload?.data || kit.value
    await load()
  } catch (err) {
    publishError.value = err
  } finally {
    publishing.value = false
  }
}

async function removeImage(image) {
  const isStandard = standardImage.value?.id === image.id
  const extra = isStandard ? '这是标准图，删除后标准模板与标注基准会失效。' : ''
  if (
    !window.confirm(
      `确定删除「${image.original_filename}」？${extra}图片会退回未分配池，不是物理删除。`,
    )
  ) {
    return
  }
  deletingId.value = image.id
  uploadError.value = null
  try {
    await kitDetailViewApi.deleteImage(kitId.value, image.id)
    if (isStandard) resetPipeline()
    await load()
    await inboxPool.value?.reload()
  } catch (err) {
    uploadError.value = err
  } finally {
    deletingId.value = ''
  }
}

function openImage(image) {
  if (image?.relative_url) previewImage.value = image
}

function onKeydown(event) {
  if (event.key === 'Escape') previewImage.value = null
}

watch(kitId, async () => {
  await load()
  await inboxPool.value?.reload()
})

onMounted(() => {
  load()
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  pendingItems.value.forEach((item) => {
    if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
  })
})
</script>

<template>
  <section class="kit-detail">
    <header class="kit-detail__head">
      <button type="button" class="kit-detail__back" @click="router.push({ name: 'workspace-kits' })">
        ← 套件库
      </button>
      <button
        type="button"
        class="kit-detail__exit"
        @click="router.push({ name: 'workspace-kits' })"
      >
        退出
      </button>
      <p class="kit-detail__eyebrow">Kit</p>
      <div class="kit-detail__title-row">
        <h2 class="kit-detail__title">{{ kit?.name || '套件详情' }}</h2>
        <StatusBadge v-if="kit" :status="kit.status" />
      </div>
      <div v-if="kit" class="kit-detail__meta">
        <span>标注 {{ annotationSummary.total }} · 已确认 {{ annotationSummary.confirmed }}</span>
        <span v-if="kit.standard_template">模板 v{{ kit.standard_template.version }}</span>
        <span>更新 {{ formatDate(kit.updated_at) }}</span>
      </div>
      <div v-if="kit" class="kit-detail__actions">
        <button
          v-if="!locked"
          type="button"
          class="kit-detail__publish"
          :disabled="publishing"
          @click="publishKit"
        >
          {{ publishing ? '发布中…' : '发布' }}
        </button>
        <button
          v-else
          type="button"
          class="kit-detail__unpublish"
          :disabled="publishing"
          @click="unpublishKit"
        >
          {{ publishing ? '下线中…' : '下线' }}
        </button>
      </div>
    </header>

    <div v-if="locked" class="kit-readonly-banner">
      已发布，当前页面只读；需要修改请先下线。
    </div>
    <div v-else-if="publishIssues.length" class="kit-publish-check">
      <p class="kit-publish-check__title">发布检查未通过：</p>
      <ul>
        <li v-for="issue in publishIssues" :key="issue.code">{{ issue.message }}</li>
      </ul>
    </div>
    <p v-if="publishError" class="kit-publish-error">
      {{ publishError.message || publishError }}
    </p>

    <AsyncState :loading="loading" :error="error" empty-text="套件不存在" @retry="load">
      <div v-if="kit" class="kit-detail__body">
        <InboxPoolPanel
          ref="inboxPool"
          :kit-id="kitId"
          :disabled="locked"
          @assigned="onPoolAssigned"
        />

        <section v-if="pipelineVisible && !locked" class="kit-pipeline">
          <div class="kit-pipeline__head">
            <div>
              <p class="kit-pipeline__title">标准图自动处理</p>
              <p class="kit-pipeline__sub">板面矫正 → 冻结模板 → 自动标注，三步全自动。</p>
            </div>
            <span v-if="pipeline.error" class="kit-pipeline__error">{{ pipeline.error }}</span>
          </div>
          <ol class="kit-pipeline__steps">
            <li
              v-for="step in pipeline.steps"
              :key="step.key"
              class="kit-pipeline__step"
              :class="`is-${step.status}`"
            >
              <span class="kit-pipeline__dot"></span>
              <span class="kit-pipeline__label">{{ step.label }}</span>
              <span class="kit-pipeline__message">
                {{ step.message || statusText(step.status) }}
              </span>
            </li>
          </ol>
        </section>

        <section v-if="!locked" class="kit-upload">
          <div class="kit-upload__head">
            <div>
              <p class="kit-upload__label">上传图片到未分配池</p>
              <p class="kit-upload__hint">先进入未分配池，再由你选择作为标准图 / 待测图。</p>
            </div>
          </div>

          <div class="kit-upload__role">
            <span class="kit-upload__role-label">上传到</span>
            <label class="kit-upload__role-option">
              <input
                v-model="uploadRole"
                type="radio"
                value="standard"
                :disabled="locked || uploading"
              />
              标准图池（建套件用）
            </label>
            <label class="kit-upload__role-option">
              <input
                v-model="uploadRole"
                type="radio"
                value="detection"
                :disabled="locked || uploading"
              />
              待测图池（检测用）
            </label>
          </div>

          <div class="kit-upload__row">
            <label class="kit-upload__filebox">
              <input
                ref="fileInput"
                type="file"
                accept="image/*,.heic,.heif"
                multiple
                :disabled="locked || uploading"
                @change="onFilesChange"
              />
              <span>选择图片（可多选）</span>
            </label>

            <button
              type="button"
              class="kit-upload__submit"
              :disabled="!pendingItems.length || locked || uploading"
              @click="uploadPending"
            >
              {{ uploading ? '上传中…' : `上传到未分配池（${pendingItems.length}）` }}
            </button>
          </div>

          <p class="kit-upload__hint">
            上传后图片会进入所选未分配池，在上方切到对应池勾选后再分配。
          </p>

          <div v-if="pendingItems.length" class="pending-grid">
            <article v-for="item in pendingItems" :key="item.key" class="pending-card">
              <img :src="item.previewUrl" :alt="item.file.name" />
              <div class="pending-card__body">
                <p class="pending-card__name">{{ item.file.name }}</p>
                <p class="pending-card__meta">{{ formatFileSize(item.file.size) }}</p>
                <p v-if="item.error" class="pending-card__error">
                  {{ item.error.message || item.error }}
                </p>
              </div>
              <button
                type="button"
                class="pending-card__remove"
                :disabled="uploading"
                @click="removePending(item.key)"
              >
                移除
              </button>
            </article>
          </div>

          <p v-if="uploadNotice" class="kit-upload__notice">{{ uploadNotice }}</p>
          <p v-if="uploadError" class="kit-upload__error">
            {{ uploadError.message || uploadError }}
          </p>
          <p v-if="locked" class="kit-upload__locked">套件已发布，先下线才能改图。</p>
        </section>

        <section class="kit-images">
          <div class="kit-images__head">
            <div>
              <p class="kit-images__label">套件图片</p>
              <p class="kit-images__hint">只展示当前套件内的图片。</p>
            </div>
            <span class="kit-images__count">{{ images.length }} 张</span>
          </div>

          <div v-if="standardImage" class="kit-standard">
            <div class="kit-standard__head">
              <p class="kit-standard__label">标准图</p>
              <button
                type="button"
                class="kit-standard__delete"
                :disabled="locked || deletingId === standardImage.id"
                @click="removeImage(standardImage)"
              >
                {{ deletingId === standardImage.id ? '删除中…' : '删除' }}
              </button>
            </div>
            <img
              :src="fileUrl(standardImage.relative_url)"
              :alt="standardImage.original_filename"
              @click="openImage(standardImage)"
            />
            <p class="kit-standard__meta">
              {{ standardImage.original_filename }} · {{ standardImage.width }}×{{ standardImage.height }}
              · {{ formatFileSize(standardImage.size_bytes) }}
            </p>
          </div>

          <div v-if="testImages.length" class="kit-images__grid">
            <article v-for="image in testImages" :key="image.id" class="kit-image">
              <img
                :src="fileUrl(image.relative_url)"
                :alt="image.original_filename"
                loading="lazy"
                @click="openImage(image)"
              />
              <div class="kit-image__body">
                <p class="kit-image__name">{{ image.original_filename }}</p>
                <p class="kit-image__meta">
                  {{ image.width }}×{{ image.height }} · {{ formatFileSize(image.size_bytes) }}
                </p>
                <button
                  type="button"
                  class="kit-image__delete"
                  :disabled="locked || deletingId === image.id"
                  @click="removeImage(image)"
                >
                  {{ deletingId === image.id ? '删除中…' : '删除' }}
                </button>
              </div>
            </article>
          </div>

          <p v-if="!standardImage && !testImages.length" class="kit-images__empty">
            这个套件还没有图片，先上传一张标准图或待测图。
          </p>
        </section>
      </div>
    </AsyncState>

    <Teleport to="body">
      <div v-if="previewImage" class="image-preview" @click.self="previewImage = null">
        <button
          type="button"
          class="image-preview__close"
          aria-label="退出预览"
          @click="previewImage = null"
        >
          × 退出
        </button>
        <img
          :src="fileUrl(previewImage.relative_url)"
          :alt="previewImage.original_filename"
        />
        <p class="image-preview__caption">{{ previewImage.original_filename }}</p>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.kit-detail {
  display: grid;
  gap: 24px;
}

.kit-detail__head {
  position: relative;
  display: grid;
  gap: 8px;
}

.kit-detail__back {
  justify-self: start;
  padding: 0;
  border: 0;
  background: transparent;
  color: #16795f;
  font-size: 12px;
  cursor: pointer;
}

.kit-detail__back:hover {
  text-decoration: underline;
  text-underline-offset: 4px;
}

.kit-detail__exit {
  position: absolute;
  top: 0;
  right: 0;
  padding: 6px 16px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.7);
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.kit-detail__exit:hover {
  background: #fff;
  color: #111413;
}

.kit-detail__eyebrow {
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.kit-detail__title-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.kit-detail__title {
  color: #111413;
  font-size: 28px;
  font-weight: 200;
  letter-spacing: 0.08em;
  line-height: 1.1;
}

.kit-detail__meta {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.kit-detail__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 4px;
}

.kit-detail__publish,
.kit-detail__unpublish {
  height: 34px;
  padding: 0 18px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

.kit-detail__unpublish {
  background: #5d6561;
}

.kit-detail__publish:disabled,
.kit-detail__unpublish:disabled {
  opacity: 0.45;
  cursor: default;
}

.kit-readonly-banner {
  padding: 11px 14px;
  border: 1px solid rgba(180, 83, 9, 0.2);
  border-radius: 10px;
  background: rgba(251, 191, 36, 0.08);
  color: #8a5a12;
  font-size: 12px;
  font-weight: 300;
}

.kit-publish-check {
  padding: 12px 14px;
  border: 1px solid rgba(180, 35, 24, 0.16);
  border-radius: 10px;
  background: rgba(180, 35, 24, 0.04);
  color: #8f2d24;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.kit-publish-check__title {
  margin-bottom: 4px;
  font-weight: 400;
}

.kit-publish-check ul {
  padding-left: 18px;
}

.kit-publish-error {
  color: #b42318;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.6;
}

.kit-pipeline {
  display: grid;
  gap: 12px;
  padding: 18px;
  border: 1px solid rgba(22, 121, 95, 0.14);
  border-radius: 16px;
  background: rgba(22, 121, 95, 0.035);
}

.kit-pipeline__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.kit-pipeline__title {
  color: #111413;
  font-size: 13px;
  font-weight: 400;
}

.kit-pipeline__sub {
  margin-top: 4px;
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
}

.kit-pipeline__error {
  color: #b42318;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.kit-pipeline__steps {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.kit-pipeline__step {
  display: flex;
  align-items: center;
  gap: 10px;
  color: #6f7672;
  font-size: 12px;
  font-weight: 300;
}

.kit-pipeline__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.16);
}

.kit-pipeline__step.is-running .kit-pipeline__dot {
  background: #16795f;
  animation: pipeline-pulse 1s ease-in-out infinite;
}

.kit-pipeline__step.is-success .kit-pipeline__dot {
  background: #16795f;
}

.kit-pipeline__step.is-warning .kit-pipeline__dot {
  background: #b45309;
}

.kit-pipeline__step.is-error .kit-pipeline__dot {
  background: #b42318;
}

.kit-pipeline__step.is-running .kit-pipeline__label {
  color: #16795f;
}

.kit-pipeline__step.is-error .kit-pipeline__label {
  color: #b42318;
}

.kit-pipeline__message {
  color: #8a8f8c;
  font-size: 11px;
}

.kit-pipeline__retry {
  justify-self: start;
  padding: 5px 14px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.kit-pipeline__retry:hover {
  background: rgba(0, 0, 0, 0.04);
}

@keyframes pipeline-pulse {
  0%,
  100% {
    opacity: 0.35;
  }
  50% {
    opacity: 1;
  }
}

.kit-detail__body {
  display: grid;
  gap: 20px;
}

.kit-upload {
  display: grid;
  gap: 12px;
  padding: 18px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.kit-upload__role {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  font-size: 14px;
}

.kit-upload__role-label {
  color: #556;
}

.kit-upload__role-option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.kit-upload__head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
}

.kit-upload__label,
.kit-images__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.2em;
  text-transform: uppercase;
}

.kit-upload__hint,
.kit-images__hint,
.kit-upload__file {
  margin-top: 6px;
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.kit-upload__row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.pending-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
  gap: 12px;
}

.pending-card {
  display: grid;
  gap: 6px;
  padding: 8px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.7);
}

.pending-card > img {
  width: 100%;
  height: 110px;
  object-fit: contain;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.035);
}

.pending-card__body {
  display: grid;
  gap: 5px;
}

.pending-card__name {
  overflow: hidden;
  color: #111413;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pending-card__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.pending-card__error {
  color: #b42318;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.5;
}

.pending-card__remove {
  justify-self: start;
  padding: 3px 10px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 10px;
  cursor: pointer;
}

.pending-card__remove:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.pending-card__remove:disabled {
  opacity: 0.45;
  cursor: default;
}

.kit-upload__filebox {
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

.kit-upload__filebox:hover {
  border-color: rgba(22, 121, 95, 0.5);
}

.kit-upload__filebox input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}

.kit-upload__role {
  height: 38px;
  padding: 0 12px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.7);
  color: #111413;
  font-size: 12px;
}

.kit-upload__submit {
  height: 38px;
  padding: 0 18px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

.kit-upload__submit:hover:not(:disabled) {
  background: #12654f;
}

.kit-upload__submit:disabled {
  opacity: 0.45;
  cursor: default;
}

.kit-upload__notice {
  color: #16795f;
  font-size: 11px;
  font-weight: 300;
}

.kit-upload__error {
  color: #b42318;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.kit-upload__locked {
  color: #b45309;
  font-size: 11px;
  font-weight: 300;
}

.kit-images {
  display: grid;
  gap: 12px;
}

.kit-images__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.kit-images__count {
  color: #8a8f8c;
  font-size: 11px;
}

.kit-standard {
  display: grid;
  gap: 8px;
  padding: 16px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.kit-standard__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.2em;
  text-transform: uppercase;
}

.kit-standard__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.kit-standard__delete {
  padding: 3px 10px;
  border: 1px solid rgba(180, 35, 24, 0.18);
  border-radius: 999px;
  background: transparent;
  color: #b42318;
  font-size: 10px;
  cursor: pointer;
}

.kit-standard__delete:hover:not(:disabled) {
  background: rgba(180, 35, 24, 0.06);
}

.kit-standard__delete:disabled {
  opacity: 0.45;
  cursor: default;
}

.kit-standard img {
  max-width: 100%;
  max-height: 360px;
  object-fit: contain;
  justify-self: start;
  border-radius: 12px;
  background: rgba(0, 0, 0, 0.035);
  cursor: zoom-in;
}

.kit-standard__meta {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.kit-images__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 12px;
}

.kit-image {
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.66);
}

.kit-image img {
  display: block;
  width: 100%;
  height: 120px;
  object-fit: contain;
  background: rgba(0, 0, 0, 0.035);
  cursor: zoom-in;
}

.kit-image__body {
  display: grid;
  gap: 5px;
  padding: 10px 12px 12px;
}

.kit-image__name {
  overflow: hidden;
  color: #111413;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kit-image__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.kit-image__delete {
  justify-self: start;
  padding: 3px 10px;
  border: 1px solid rgba(180, 35, 24, 0.18);
  border-radius: 999px;
  background: transparent;
  color: #b42318;
  font-size: 10px;
  cursor: pointer;
}

.kit-image__delete:hover:not(:disabled) {
  background: rgba(180, 35, 24, 0.06);
}

.kit-image__delete:disabled {
  opacity: 0.45;
  cursor: default;
}

.kit-images__empty {
  padding: 28px 0;
  color: #a0a6a2;
  font-size: 12px;
  font-weight: 300;
  text-align: center;
}

.image-preview {
  position: fixed;
  inset: 0;
  z-index: 200;
  display: grid;
  place-items: center;
  gap: 12px;
  padding: 48px 24px;
  background: rgba(10, 14, 12, 0.9);
}

.image-preview img {
  max-width: 92vw;
  max-height: 82vh;
  object-fit: contain;
  border-radius: 8px;
  box-shadow: 0 30px 80px -30px rgba(0, 0, 0, 0.6);
}

.image-preview__close {
  position: fixed;
  top: 20px;
  right: 24px;
  padding: 8px 16px;
  border: 1px solid rgba(255, 255, 255, 0.35);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
  font-size: 13px;
  cursor: pointer;
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}

.image-preview__close:hover {
  background: rgba(255, 255, 255, 0.22);
}

.image-preview__caption {
  color: rgba(255, 255, 255, 0.72);
  font-size: 12px;
  font-weight: 300;
}

@media (max-width: 640px) {
  .kit-detail__title {
    font-size: 24px;
  }

  .kit-images__grid {
    grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  }
}
</style>
