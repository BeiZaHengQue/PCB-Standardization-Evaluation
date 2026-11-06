<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { kitDetailViewApi } from '../../api/kitdetailview_api.js'
import { annotateViewApi } from '../../api/annotateview_api.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { boxStyle } from '../../utils/annotation.js'
import { formatDate, formatFileSize } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const kitId = computed(() => route.params.kitId)

const kit = ref(null)
const images = ref([])
const annotations = ref([])
const loading = ref(false)
const error = ref(null)

const deletingId = ref('')
const previewImage = ref(null)
const publishing = ref(false)
const publishError = ref(null)
const annotationStage = ref(null)
const annotationImage = ref(null)
const annotationCanvasStyle = ref({})
const trashEntries = ref([])
const trashOpen = ref(false)
const trashLoading = ref(false)
const trashError = ref(null)
const trashBusy = ref('')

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
const annotationPreview = computed(() => {
  const items = annotations.value.filter((item) => item?.bbox_norm)
  if (!items.length) return null

  const template = kit.value?.standard_template
  const standard = standardImage.value
  const preferredId = template?.rectified_image_id || standard?.id || ''
  const imageId = items.some((item) => item.image_id === preferredId)
    ? preferredId
    : items[0].image_id

  let image = null
  if (template?.rectified_image_id === imageId) {
    image = {
      id: imageId,
      relative_url: template.rectified_image_url,
      original_filename: `模板矫正图 v${template.version}`,
    }
  } else if (standard?.id === imageId) {
    image = standard
  } else {
    image = images.value.find((item) => item.id === imageId) || null
  }
  if (!image?.relative_url) return null

  return {
    image,
    annotations: items.filter((item) => item.image_id === imageId),
    total: items.length,
  }
})
const locked = computed(() => kit.value?.status === 'ready')
const annotationSummary = computed(
  () => kit.value?.annotation_summary || { total: 0, confirmed: 0 },
)
const completionIssues = computed(() => {
  if (!kit.value || kit.value.status === 'ready') return []
  const issues = []
  if (!standardImage.value) {
    issues.push({ key: 'standard', label: '标准图' })
  } else if (!kit.value.standard_template) {
    issues.push({ key: 'template', label: '标准模板' })
  }
  if (!annotationSummary.value.confirmed) {
    issues.push({ key: 'annotation', label: '已确认标注' })
  }
  return issues
})

function continueKit() {
  if (!standardImage.value) {
    router.push({
      name: 'workspace-kit-setup',
      params: { kitId: kitId.value, step: 'upload' },
    })
    return
  }
  if (!kit.value?.standard_template) {
    runStandardSetup()
    return
  }
  router.push({ name: 'workspace-annotate', query: { kit: kitId.value } })
}

async function load() {
  loading.value = true
  error.value = null
  try {
    const [kitPayload, imagePayload, annotationPayload, trashPayload] = await Promise.all([
      kitDetailViewApi.getKit(kitId.value),
      kitDetailViewApi.listImages(kitId.value, { limit: 100 }),
      annotateViewApi
        .listAnnotations(kitId.value, { limit: 500 })
        .catch(() => ({ data: [] })),
      kitDetailViewApi
        .listImageTrash(kitId.value, { limit: 100 })
        .catch(() => ({ data: [] })),
    ])
    kit.value = kitPayload?.data || null
    images.value = imagePayload?.data || []
    annotations.value = annotationPayload?.data || []
    trashEntries.value = trashPayload?.data || []
  } catch (err) {
    kit.value = null
    images.value = []
    annotations.value = []
    trashEntries.value = []
    error.value = err
  } finally {
    loading.value = false
  }
}

async function loadTrash() {
  trashLoading.value = true
  trashError.value = null
  try {
    const payload = await kitDetailViewApi.listImageTrash(kitId.value, { limit: 100 })
    trashEntries.value = payload?.data || []
  } catch (err) {
    trashError.value = err
  } finally {
    trashLoading.value = false
  }
}

function toggleTrash() {
  trashOpen.value = !trashOpen.value
  if (trashOpen.value) loadTrash()
}

async function restoreTrash(entry) {
  if (!window.confirm(`还原「${entry.original_filename}」到套件？`)) return
  trashBusy.value = entry.entry_id
  try {
    await kitDetailViewApi.restoreImageTrash(kitId.value, entry.entry_id)
    await Promise.all([load(), loadTrash()])
  } catch (err) {
    window.alert(err.message || '还原失败')
  } finally {
    trashBusy.value = ''
  }
}

async function purgeTrash(entry) {
  if (!window.confirm(`彻底删除「${entry.original_filename}」？此操作不可恢复。`)) return
  trashBusy.value = entry.entry_id
  try {
    await kitDetailViewApi.purgeImageTrash(kitId.value, entry.entry_id)
    await loadTrash()
  } catch (err) {
    window.alert(err.message || '彻底删除失败')
  } finally {
    trashBusy.value = ''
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

async function runStandardSetup() {
  if (!standardImage.value?.id || pipeline.value.active) return
  resetPipeline()
  pipeline.value.active = true
  try {
    setStep('processing', 'running')
    const created = await kitDetailViewApi.createProcessingJob(kitId.value, {
      image_id: standardImage.value.id,
    })
    const processing = await pollJob(
      (jobId) => kitDetailViewApi.getProcessingJob(jobId),
      created?.data?.job_id,
    )
    const preparationId = processing.result?.preparation_id
    if (!preparationId) throw new Error('板面处理没有返回 preparation_id')
    setStep(
      'processing',
      'success',
      processing.result?.quality?.review_required ? '完成，建议复核板面' : '完成',
    )

    setStep('template', 'running')
    const frozen = await kitDetailViewApi.freezeTemplate(kitId.value, preparationId)
    const version = frozen?.data?.template?.version
    setStep('template', 'success', version ? `v${version}` : '完成')
    setStep('annotation', 'warning', '模板已生成，请到标注查看手动确认标注')
    await load()
  } catch (err) {
    pipeline.value.error = err.message || '处理失败'
    const running = pipeline.value.steps.find((step) => step.status === 'running')
    if (running) {
      running.status = 'error'
      running.message = pipeline.value.error
    }
  } finally {
    pipeline.value.active = false
  }
}

async function publishKit() {
  if (!window.confirm('发布后套件会进入检测页，套件库只保留未上线套件，确定发布？')) return
  publishing.value = true
  publishError.value = null
  try {
    const payload = await kitDetailViewApi.publish(kitId.value)
    kit.value = payload?.data || kit.value
    await load()
    router.push({ name: 'workspace-detection' })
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
    router.push({ name: 'workspace-kits' })
  } catch (err) {
    publishError.value = err
  } finally {
    publishing.value = false
  }
}

function replaceStandard() {
  router.push({
    name: 'workspace-kit-setup',
    params: { kitId: kitId.value, step: 'upload' },
  })
}

async function removeImage(image) {
  if (standardImage.value?.id === image.id) return
  if (
    !window.confirm(
      `确定移除「${image.original_filename}」？图片会移入图片回收站，7 天内可还原。`,
    )
  ) {
    return
  }
  deletingId.value = image.id
  try {
    await kitDetailViewApi.deleteImage(kitId.value, image.id)
    await Promise.all([load(), loadTrash()])
  } catch (err) {
    window.alert(err.message || '移除失败')
  } finally {
    deletingId.value = ''
  }
}

function openImage(image) {
  if (image?.relative_url) previewImage.value = image
}

/** 让标注容器严格等于图片显示尺寸，百分比标注框才能和图片中点对齐。 */
function syncAnnotationCanvas(event) {
  const stage = annotationStage.value
  const img = event?.target?.naturalWidth ? event.target : annotationImage.value
  if (!stage || !img?.naturalWidth || !img?.naturalHeight) return
  const maxWidth = stage.clientWidth
  const maxHeight = 420
  if (!maxWidth) return
  const ratio = img.naturalWidth / img.naturalHeight
  const width = Math.min(maxWidth, maxHeight * ratio)
  const height = width / ratio
  annotationCanvasStyle.value = {
    width: `${width}px`,
    height: `${height}px`,
  }
}

function onKeydown(event) {
  if (event.key === 'Escape') previewImage.value = null
}

watch(kitId, load)

onMounted(() => {
  load()
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('resize', syncAnnotationCanvas)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', syncAnnotationCanvas)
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
          class="kit-detail__upload"
          @click="
            router.push({
              name: 'workspace-kit-setup',
              params: { kitId, step: 'upload' },
            })
          "
        >
          重新上传图片
        </button>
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
      已发布：标准图/标注只读；待测图仍可移入图片回收站。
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

    <div v-if="kit && !locked && completionIssues.length" class="kit-continue">
      <div>
        <p class="kit-continue__title">套件还未完成</p>
        <p class="kit-continue__hint">
          还差：{{ completionIssues.map((issue) => issue.label).join('、') }}
        </p>
      </div>
      <button type="button" class="kit-continue__button" @click="continueKit">
        继续完成
      </button>
    </div>

    <AsyncState :loading="loading" :error="error" empty-text="套件不存在" @retry="load">
      <div v-if="kit" class="kit-detail__body">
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
              <div class="kit-standard__actions">
                <button
                  v-if="!kit.standard_template"
                  type="button"
                  class="kit-standard__process"
                  :disabled="locked || pipeline.active"
                  @click="runStandardSetup"
                >
                  {{ pipeline.active ? '处理中…' : '开始处理' }}
                </button>
                <span v-else class="kit-standard__template">
                  模板 v{{ kit.standard_template.version }}
                </span>
                <button
                  v-if="!locked"
                  type="button"
                  class="kit-standard__replace"
                  @click="replaceStandard"
                >
                  更换标准图
                </button>
              </div>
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

          <div v-if="annotationPreview" class="kit-annotation-preview">
            <div class="kit-annotation-preview__head">
              <p class="kit-annotation-preview__label">已有标注</p>
              <span class="kit-annotation-preview__count">
                {{ annotationPreview.annotations.length }} 个框
              </span>
            </div>
            <div ref="annotationStage" class="kit-annotation-stage">
              <div class="kit-annotation-canvas" :style="annotationCanvasStyle">
                <img
                  ref="annotationImage"
                  :src="fileUrl(annotationPreview.image.relative_url)"
                  :alt="annotationPreview.image.original_filename"
                  @load="syncAnnotationCanvas"
                />
                <span
                  v-for="annotation in annotationPreview.annotations"
                  :key="annotation.id"
                  class="kit-annotation-box"
                  :style="boxStyle(annotation.bbox_norm)"
                ></span>
              </div>
            </div>
            <p class="kit-annotation-preview__hint">
              只显示标注框，不显示分类、位号等文字。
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
                  :disabled="deletingId === image.id"
                  @click="removeImage(image)"
                >
                  {{ deletingId === image.id ? '删除中…' : '移入回收站' }}
                </button>
              </div>
            </article>
          </div>

          <p v-if="!standardImage && !testImages.length" class="kit-images__empty">
            这个套件还没有图片，先上传一张标准图或待测图。
          </p>
        </section>

        <section class="kit-trash">
          <div class="kit-trash__head">
            <div>
              <p class="kit-trash__title">
                图片回收站
                <span v-if="trashEntries.length" class="kit-trash__count">
                  {{ trashEntries.length }}
                </span>
              </p>
              <p class="kit-trash__hint">
                删除的待测图、更换标准图时换下的旧图会保留 7 天，可还原或彻底删除。
              </p>
            </div>
            <button type="button" class="kit-trash__toggle" @click="toggleTrash">
              {{ trashOpen ? '收起' : '查看回收站' }}
            </button>
          </div>

          <div v-if="trashOpen" class="kit-trash__body">
            <p v-if="trashLoading" class="kit-trash__empty">正在读取回收站…</p>
            <p v-else-if="trashError" class="kit-trash__empty is-error">
              {{ trashError.message || trashError }}
            </p>
            <p v-else-if="!trashEntries.length" class="kit-trash__empty">
              回收站为空。
            </p>
            <div v-else class="kit-trash__grid">
              <article
                v-for="entry in trashEntries"
                :key="entry.entry_id"
                class="kit-trash-card"
              >
                <img
                  :src="fileUrl(entry.thumbnail_url)"
                  :alt="entry.original_filename"
                  loading="lazy"
                />
                <div class="kit-trash-card__body">
                  <p class="kit-trash-card__name">{{ entry.original_filename }}</p>
                  <p class="kit-trash-card__meta">
                    {{ entry.kind === 'standard' ? '标准图' : '待测图' }} ·
                    {{ entry.source === 'replace_standard' ? '更换标准图' : '删除待测图' }}
                  </p>
                  <p class="kit-trash-card__meta">
                    删除 {{ formatDate(entry.deleted_at) }} · 到期
                    {{ formatDate(entry.expires_at) }}
                  </p>
                  <div class="kit-trash-card__actions">
                    <button
                      type="button"
                      class="kit-trash-card__restore"
                      :disabled="trashBusy === entry.entry_id"
                      @click="restoreTrash(entry)"
                    >
                      还原
                    </button>
                    <button
                      type="button"
                      class="kit-trash-card__purge"
                      :disabled="trashBusy === entry.entry_id"
                      @click="purgeTrash(entry)"
                    >
                      彻底删除
                    </button>
                  </div>
                </div>
              </article>
            </div>
          </div>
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

.kit-detail__upload {
  height: 34px;
  padding: 0 16px;
  border: 1px solid rgba(22, 121, 95, 0.25);
  border-radius: 999px;
  background: transparent;
  color: #16795f;
  font-size: 12px;
  cursor: pointer;
}

.kit-detail__upload:hover {
  background: rgba(22, 121, 95, 0.06);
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

.kit-continue {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 14px 16px;
  border: 1px solid rgba(22, 121, 95, 0.18);
  border-radius: 12px;
  background: rgba(22, 121, 95, 0.05);
}

.kit-continue__title {
  color: #111413;
  font-size: 13px;
  font-weight: 400;
}

.kit-continue__hint {
  margin-top: 3px;
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
}

.kit-continue__button {
  height: 32px;
  padding: 0 16px;
  border: 1px solid #16795f;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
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

.kit-standard__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.kit-standard__process {
  padding: 4px 12px;
  border: 1px solid #16795f;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 11px;
  cursor: pointer;
}

.kit-standard__process:disabled {
  opacity: 0.45;
  cursor: default;
}

.kit-standard__template {
  color: #16795f;
  font-size: 11px;
}

.kit-standard__replace {
  padding: 3px 10px;
  border: 1px solid rgba(22, 121, 95, 0.2);
  border-radius: 999px;
  background: transparent;
  color: #16795f;
  font-size: 10px;
  cursor: pointer;
}

.kit-standard__replace:hover {
  background: rgba(22, 121, 95, 0.06);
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

.kit-annotation-preview {
  display: grid;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
}

.kit-annotation-preview__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.kit-annotation-preview__label {
  color: #111413;
  font-size: 12px;
  font-weight: 400;
}

.kit-annotation-preview__count,
.kit-annotation-preview__hint {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.kit-annotation-stage {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  max-height: 420px;
  overflow: hidden;
}

.kit-annotation-canvas {
  position: relative;
  flex: none;
  max-width: 100%;
  max-height: 420px;
  line-height: 0;
  border-radius: 12px;
  overflow: hidden;
  background: rgba(0, 0, 0, 0.035);
}

.kit-annotation-canvas img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: fill;
}

.kit-annotation-box {
  position: absolute;
  box-sizing: border-box;
  border: 2px solid #d94b3d;
  background: rgba(217, 75, 61, 0.06);
  pointer-events: none;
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

.kit-trash {
  display: grid;
  gap: 12px;
  padding: 18px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.kit-trash__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.kit-trash__title {
  color: #111413;
  font-size: 13px;
  font-weight: 400;
}

.kit-trash__count {
  display: inline-grid;
  place-items: center;
  min-width: 18px;
  height: 18px;
  margin-left: 6px;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(22, 121, 95, 0.1);
  color: #16795f;
  font-size: 10px;
}

.kit-trash__hint,
.kit-trash__empty {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.7;
}

.kit-trash__empty.is-error {
  color: #b42318;
}

.kit-trash__toggle {
  height: 30px;
  padding: 0 12px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.kit-trash__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}

.kit-trash-card {
  display: grid;
  gap: 6px;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: #fff;
}

.kit-trash-card img {
  display: block;
  width: 100%;
  height: 140px;
  object-fit: contain;
  background: rgba(0, 0, 0, 0.035);
}

.kit-trash-card__body {
  display: grid;
  gap: 4px;
  padding: 9px 10px 10px;
}

.kit-trash-card__name {
  overflow: hidden;
  color: #111413;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kit-trash-card__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.5;
}

.kit-trash-card__actions {
  display: flex;
  gap: 6px;
  padding-top: 4px;
}

.kit-trash-card__restore,
.kit-trash-card__purge {
  flex: 1;
  height: 26px;
  border-radius: 999px;
  background: transparent;
  font-size: 10px;
  cursor: pointer;
}

.kit-trash-card__restore {
  border: 1px solid rgba(22, 121, 95, 0.25);
  color: #16795f;
}

.kit-trash-card__purge {
  border: 1px solid rgba(180, 35, 24, 0.2);
  color: #b42318;
}

.kit-trash-card__restore:disabled,
.kit-trash-card__purge:disabled {
  opacity: 0.45;
  cursor: default;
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
