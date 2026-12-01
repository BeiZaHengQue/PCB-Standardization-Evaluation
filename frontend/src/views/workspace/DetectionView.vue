<script setup>

defineOptions({ name: 'DetectionView' })
import { computed, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { useDetection } from '../../composables/useDetection.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import CaptureDialog from '../../components/CaptureDialog.vue'
import ComputerCameraDialog from '../../components/ComputerCameraDialog.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { formatDate, formatFileSize } from '../../utils/format.js'

const {
  kits,
  kitId,
  selectedKit,
  images,
  meta,
  submittedImageIds,
  selectedCount,
  jobs,
  activeJobs,
  finishedJobs,
  allFinished,
  succeededCount,
  failedCount,
  loading,
  error,
  submitting,
  uploading,
  actionMessage,
  actionError,
  stopPolling,
  isSelected,
  toggleSelect,
  setSelection,
  loadAll,
  loadPool,
  loadRecords,
  selectKit,
  clearKit,
  uploadFiles,
  unpublishKit,
  submitSelected,
} = useDetection()

const takingOffline = ref(false)
const captureOpen = ref(false)
const cameraOpen = ref(false)
const offlineId = ref('')
const fileInput = ref(null)
const router = useRouter()
const route = useRoute()
const gridRef = ref(null)
const marquee = ref({
  visible: false,
  left: 0,
  top: 0,
  width: 0,
  height: 0,
})

let dragState = null
let suppressClick = false
let autoScrollFrame = null

function onCardClick(fileId) {
  if (suppressClick) {
    suppressClick = false
    return
  }
  toggleSelect(fileId)
}

function getScrollParent(element) {
  let parent = element.parentElement
  while (parent && parent !== document.body && parent !== document.documentElement) {
    const style = window.getComputedStyle(parent)
    if (
      /(auto|scroll)/.test(style.overflowY)
      && parent.scrollHeight > parent.clientHeight + 1
    ) {
      return parent
    }
    parent = parent.parentElement
  }
  return null
}

function stopAutoScroll() {
  if (autoScrollFrame !== null) {
    cancelAnimationFrame(autoScrollFrame)
    autoScrollFrame = null
  }
}

function scrollBy(delta) {
  const grid = gridRef.value
  if (!grid) return false
  const container = getScrollParent(grid)
  if (container) {
    const before = container.scrollTop
    container.scrollTop = before + delta
    return container.scrollTop !== before
  }
  const before = window.scrollY
  window.scrollTo(0, before + delta)
  return window.scrollY !== before
}

function updateMarqueePosition(clientX, clientY) {
  const grid = gridRef.value
  if (!grid || !dragState) return false

  const rect = grid.getBoundingClientRect()
  const x = Math.max(0, Math.min(rect.width, clientX - rect.left))
  const y = Math.max(0, Math.min(rect.height, clientY - rect.top))
  dragState.currentX = x
  dragState.currentY = y

  if (
    !dragState.moved
    && Math.hypot(x - dragState.startX, y - dragState.startY) < 5
  ) {
    return false
  }

  dragState.moved = true
  try {
    grid.setPointerCapture(dragState.pointerId)
  } catch {
    // 老浏览器不支持 pointer capture 时，仍可在网格内完成框选。
  }
  marquee.value = {
    visible: true,
    left: Math.min(dragState.startX, x),
    top: Math.min(dragState.startY, y),
    width: Math.abs(x - dragState.startX),
    height: Math.abs(y - dragState.startY),
  }
  return true
}

function autoScrollStep() {
  autoScrollFrame = null
  if (!dragState?.moved) return

  const grid = gridRef.value
  if (!grid) return
  const container = getScrollParent(grid)
  const viewport = container
    ? container.getBoundingClientRect()
    : { top: 0, bottom: window.innerHeight }
  const edge = 90
  const y = dragState.clientY
  let delta = 0

  if (y > viewport.bottom - edge) {
    delta = Math.ceil(Math.min(28, ((y - (viewport.bottom - edge)) / edge) * 28))
  } else if (y < viewport.top + edge) {
    delta = -Math.ceil(Math.min(28, (((viewport.top + edge) - y) / edge) * 28))
  }

  if (!delta) return

  const moved = scrollBy(delta)
  updateMarqueePosition(dragState.clientX, dragState.clientY)
  if (moved) autoScrollFrame = requestAnimationFrame(autoScrollStep)
}

function startAutoScroll() {
  if (autoScrollFrame === null) {
    autoScrollFrame = requestAnimationFrame(autoScrollStep)
  }
}

function startMarquee(event) {
  if (event.button !== 0 || event.pointerType === 'touch') return
  if (event.target.closest('button, a, input, select, textarea')) return
  const grid = gridRef.value
  if (!grid) return

  stopAutoScroll()
  const rect = grid.getBoundingClientRect()
  dragState = {
    pointerId: event.pointerId,
    startX: event.clientX - rect.left,
    startY: event.clientY - rect.top,
    currentX: event.clientX - rect.left,
    currentY: event.clientY - rect.top,
    clientX: event.clientX,
    clientY: event.clientY,
    moved: false,
  }
  marquee.value = { visible: false, left: 0, top: 0, width: 0, height: 0 }
}

function moveMarquee(event) {
  if (!dragState || event.pointerId !== dragState.pointerId) return
  dragState.clientX = event.clientX
  dragState.clientY = event.clientY

  if (!updateMarqueePosition(event.clientX, event.clientY)) return
  event.preventDefault()
  startAutoScroll()
}

function endMarquee(event) {
  if (!dragState || event.pointerId !== dragState.pointerId) return
  stopAutoScroll()
  const grid = gridRef.value
  if (!grid) return

  if (dragState.moved) {
    const rect = grid.getBoundingClientRect()
    const left = rect.left + Math.min(dragState.startX, dragState.currentX)
    const top = rect.top + Math.min(dragState.startY, dragState.currentY)
    const right = rect.left + Math.max(dragState.startX, dragState.currentX)
    const bottom = rect.top + Math.max(dragState.startY, dragState.currentY)

    const picked = [...grid.querySelectorAll('[data-image-id]')]
      .filter((element) => {
        const box = element.getBoundingClientRect()
        return !(box.right < left || box.left > right || box.bottom < top || box.top > bottom)
      })
      .map((element) => element.dataset.imageId)

    setSelection(picked, event.shiftKey)
    suppressClick = true
    window.setTimeout(() => {
      suppressClick = false
    }, 80)
  }

  if (grid.hasPointerCapture(event.pointerId)) {
    grid.releasePointerCapture(event.pointerId)
  }
  dragState = null
  marquee.value = { visible: false, left: 0, top: 0, width: 0, height: 0 }
}

function cancelMarquee(event) {
  stopAutoScroll()
  const grid = gridRef.value
  if (grid?.hasPointerCapture(event.pointerId)) {
    grid.releasePointerCapture(event.pointerId)
  }
  dragState = null
  marquee.value = { visible: false, left: 0, top: 0, width: 0, height: 0 }
}

const feedback = computed(() => actionError.value || actionMessage.value)
const feedbackTone = computed(() => (actionError.value ? 'error' : 'success'))

const visibleImages = computed(() =>
  images.value.filter((image) => {
    if (submittedImageIds.value.has(image.file_id)) return false
    return !jobs.value.some(
      (job) =>
        job.image_id === image.file_id
        && ['queued', 'running', 'succeeded'].includes(job.status),
    )
  }),
)

const allVisibleSelected = computed(
  () =>
    visibleImages.value.length > 0
    && visibleImages.value.every((image) => isSelected(image.file_id)),
)

function toggleSelectAll() {
  if (allVisibleSelected.value) {
    setSelection([])
    return
  }
  setSelection(visibleImages.value.map((image) => image.file_id))
}

async function takeKitOffline(kit) {
  if (!kit?.id || offlineId.value) return
  if (!window.confirm(`下线「${kit.name}」？下线后回到套件库继续编辑。`)) return
  offlineId.value = kit.id
  const ok = await unpublishKit(kit.id)
  offlineId.value = ''
  if (ok) actionMessage.value = `已下线「${kit.name}」`
}

async function openKit(kit) {
  await selectKit(kit.id)
  router.replace({ name: 'workspace-detection', query: { kit: kit.id } })
}

async function backToKits() {
  clearKit()
  router.replace({ name: 'workspace-detection' })
}

async function takeOffline() {
  if (!kitId.value || takingOffline.value) return
  if (!window.confirm(`下线「${selectedKit?.name || '当前套件'}」？下线后回到套件库继续编辑。`)) {
    return
  }
  takingOffline.value = true
  const ok = await unpublishKit()
  takingOffline.value = false
  if (ok) router.push({ name: 'workspace-kits' })
}

async function onFilesPicked(event) {
  const files = Array.from(event.target.files || [])
  event.target.value = ''
  if (!files.length) return
  await uploadFiles(files)
}

async function onCaptureUploaded() {
  actionMessage.value = '已扫码上传待测图'
  await loadPool()
}

async function onCameraImported() {
  cameraOpen.value = false
  actionMessage.value = '已导入摄像头待测图'
  await loadPool()
}

function showDetail(job) {
  if (!job.record) return
  router.push({
    name: 'workspace-detection-report',
    params: { kitId: kitId.value, recordId: job.record.id },
  })
}

function isReviewPending(job) {
  return job.record?.review?.status === 'pending'
}

function showReview(job) {
  if (!job.record) return
  router.push({
    name: 'workspace-detection-review',
    params: { kitId: kitId.value, recordId: job.record.id },
  })
}

function routeKitId() {
  const value = route.query.kit
  return typeof value === 'string' ? value : ''
}

let hasMounted = false
onMounted(async () => {
  const initialKit = routeKitId()
  if (initialKit) kitId.value = initialKit
  await loadAll()
  hasMounted = true
})
onActivated(async () => {
  if (!hasMounted) return

  const nextKit = routeKitId()
  if (nextKit && nextKit !== kitId.value) {
    await selectKit(nextKit)
    return
  }
  if (!nextKit && kitId.value) {
    clearKit()
    return
  }

  if (activeJobs.value.length) {
    await loadRecords()
    return
  }
  await loadAll()
  if (jobs.value.length) await loadRecords()
})

watch(
  () => route.query.kit,
  async (value) => {
    if (!hasMounted) return
    const nextKit = typeof value === 'string' ? value : ''
    if (nextKit === kitId.value) return
    if (nextKit) await selectKit(nextKit)
    else clearKit()
  },
)
onBeforeUnmount(stopAutoScroll)
</script>

<template>
  <section class="detection-view">
    <header class="detection-view__head">
      <div>
        <p class="detection-view__eyebrow">Detection</p>
        <p class="detection-view__sub">
          {{
            selectedKit
              ? '当前套件检测：选择套件内待测图，逐张提交检测'
              : '选择一个已上线套件，进入后查看标注并开始检测'
          }}
        </p>
      </div>
      <div class="detection-view__head-actions">
        <button
          v-if="kitId"
          type="button"
          class="detection-view__link is-button"
          @click="backToKits"
        >
          ← 返回套件
        </button>
        <RouterLink
          v-if="kitId"
          class="detection-view__link"
          :to="{ name: 'workspace-annotate', query: { kit: kitId } }"
        >
          查看标注
        </RouterLink>
        <button
          v-if="kitId"
          type="button"
          class="detection-view__link is-button is-danger"
          :disabled="takingOffline"
          @click="takeOffline"
        >
          {{ takingOffline ? '下线中…' : '下线' }}
        </button>
        <RouterLink class="detection-view__link" to="/workspace/kits">套件库</RouterLink>
      </div>
    </header>

    <div v-if="!kits.length" class="detection-view__notice">
      还没有已发布的套件。先到
      <RouterLink class="detection-view__link" to="/workspace/kits">套件库</RouterLink>
      完成标注并发布，再回来检测。
    </div>

    <template v-else>
      <div v-if="!kitId" class="detection-kit-grid">
        <article
          v-for="kit in kits"
          :key="kit.id"
          class="detection-kit-card"
          @click="openKit(kit)"
        >
          <div class="detection-kit-card__thumb">
            <img
              v-if="kit.standard_image?.relative_url"
              :src="fileUrl(kit.standard_image.relative_url)"
              :alt="kit.name"
              loading="lazy"
            />
            <span v-else class="detection-kit-card__empty">无标准图</span>
          </div>
          <div class="detection-kit-card__body">
            <div class="detection-kit-card__row">
              <h3 class="detection-kit-card__name">{{ kit.name }}</h3>
              <StatusBadge :status="kit.status" />
            </div>
            <p v-if="kit.description" class="detection-kit-card__desc">
              {{ kit.description }}
            </p>
            <div class="detection-kit-card__actions">
              <button
                type="button"
                class="detection-kit-card__offline"
                :disabled="offlineId === kit.id"
                @click.stop="takeKitOffline(kit)"
              >
                {{ offlineId === kit.id ? '下线中…' : '下线' }}
              </button>
              <button
                type="button"
                class="detection-kit-card__enter"
                @click.stop="openKit(kit)"
              >
                进入检测
              </button>
            </div>
            <p class="detection-kit-card__meta is-updated">
              更新：{{ formatDate(kit.updated_at) }}
            </p>
          </div>
        </article>
      </div>

      <template v-else>
        <div class="detection-toolbar">
          <span class="detection-toolbar__current">
            当前套件：{{ selectedKit?.name || '' }}
          </span>
          <button
            type="button"
            class="detection-toolbar__ghost"
            :disabled="uploading"
            title="用手机扫码上传待测图"
            @click="captureOpen = true"
          >
            扫码传待测图
          </button>
          <button
            type="button"
            class="detection-toolbar__ghost"
            :disabled="uploading"
            title="从电脑选择一张或多张待测图"
            @click="fileInput?.click()"
          >
            {{ uploading ? '上传中…' : '电脑传待测图' }}
          </button>
          <button
            type="button"
            class="detection-toolbar__ghost"
            :disabled="uploading"
            title="用电脑摄像头拍待测图"
            @click="cameraOpen = true"
          >
            电脑摄像头
          </button>
          <input
            ref="fileInput"
            type="file"
            accept="image/*,.heic,.heif"
            multiple
            hidden
            @change="onFilesPicked"
          />
          <button
            type="button"
            class="detection-toolbar__ghost"
            :disabled="loading"
            title="重新加载当前套件的待测图"
            @click="loadPool"
          >
            刷新套件图片
          </button>
          <span v-if="feedback" class="detection-toolbar__message" :class="`is-${feedbackTone}`">
            {{ feedback }}
          </span>
          <button
            type="button"
            class="detection-toolbar__primary"
            :disabled="!selectedCount || submitting"
            title="提交当前选中的待测图，按选择顺序检测"
            @click="submitSelected"
          >
            {{ submitting ? '提交中…' : `检测选中（${selectedCount}）` }}
          </button>
        </div>

        <AsyncState
          :loading="loading"
          :error="error"
          :empty="!loading && !error && images.length === 0"
          empty-text="当前套件还没有待测图：在检测页扫码或从电脑上传。"
          @retry="loadPool"
        >
          <div class="detection-pool-head">
            <p class="detection-view__pool-hint">
              套件内待测图共 {{ meta.total }} 张 · 检测记录会保留在套件里
              <span class="detection-view__pool-tip">按住空白拖动可框选多张</span>
            </p>
            <button
              type="button"
              class="detection-select-all"
              :disabled="!visibleImages.length"
              @click="toggleSelectAll"
            >
              {{ allVisibleSelected ? '取消全选' : '全选' }}
            </button>
          </div>
          <div
            ref="gridRef"
            class="detection-grid"
            @pointerdown="startMarquee"
            @pointermove="moveMarquee"
            @pointerup="endMarquee"
            @pointercancel="cancelMarquee"
            @dragstart.prevent
          >
            <div
              v-if="marquee.visible"
              class="detection-marquee"
              :style="{
                left: `${marquee.left}px`,
                top: `${marquee.top}px`,
                width: `${marquee.width}px`,
                height: `${marquee.height}px`,
              }"
            ></div>

            <article
              v-for="image in visibleImages"
              :key="image.file_id"
              class="detection-card"
              :class="{ 'is-selected': isSelected(image.file_id) }"
              :data-image-id="image.file_id"
              @click="onCardClick(image.file_id)"
            >
              <div class="detection-card__thumb">
                <img
                  :src="fileUrl(image.thumbnail_url)"
                  :alt="image.original_filename"
                  loading="lazy"
                  draggable="false"
                />
                <span v-if="isSelected(image.file_id)" class="detection-card__check">✓</span>
              </div>
              <div class="detection-card__body">
                <p class="detection-card__name">{{ image.original_filename }}</p>
                <p class="detection-card__meta">
                  {{ image.width }}×{{ image.height }} · {{ formatFileSize(image.size_bytes) }} ·
                  {{ formatDate(image.uploaded_at) }}
                </p>
              </div>
            </article>
          </div>
          <p v-if="images.length && !visibleImages.length" class="detection-view__pool-empty">
            已提交检测的图片已从列表隐藏。
          </p>
        </AsyncState>

      <section v-if="jobs.length" class="detection-jobs">
        <header class="detection-jobs__head">
          <h3 class="detection-jobs__title">检测任务</h3>
          <p class="detection-jobs__summary">
            <template v-if="allFinished">
              全部结束：成功 {{ succeededCount }} 张 · 失败 {{ failedCount }} 张
            </template>
            <template v-else>
              进行中 {{ activeJobs.length }} 张 · 已完成 {{ finishedJobs.length }} 张
            </template>
          </p>
          <button v-if="allFinished" type="button" class="detection-jobs__back" @click="backToKits">
            继续选套件检测
          </button>
          <button
            v-else
            type="button"
            class="detection-jobs__back"
            @click="stopPolling"
          >
            停止刷新
          </button>
        </header>

        <ul class="detection-jobs__list">
          <li v-for="job in jobs" :key="job.job_id" class="detection-job">
            <div class="detection-job__thumb">
              <img
                v-if="job.thumbnailUrl"
                :src="fileUrl(job.thumbnailUrl)"
                :alt="job.filename"
                loading="lazy"
              />
            </div>
            <div class="detection-job__body">
              <div class="detection-job__row">
                <p class="detection-job__name">{{ job.filename }}</p>
                <StatusBadge :status="job.status" />
                <span v-if="job.deduplicated" class="detection-job__tag">复用原任务</span>
                <span v-if="isReviewPending(job)" class="detection-job__tag is-review">
                  待审核
                </span>
              </div>
              <p class="detection-job__message">
                {{ job.error?.message || job.message || job.stage || '排队中' }}
              </p>
              <div
                v-if="job.status === 'queued' || job.status === 'running'"
                class="detection-job__bar"
              >
                <span :style="{ width: `${Math.round((job.progress || 0) * 100)}%` }"></span>
              </div>
            </div>
            <div class="detection-job__actions">
              <button
                v-if="job.record"
                type="button"
                class="detection-job__detail"
                @click="showDetail(job)"
              >
                查看报告
              </button>
              <button
                v-if="isReviewPending(job)"
                type="button"
                class="detection-job__review"
                @click="showReview(job)"
              >
                人工审核
              </button>
            </div>
          </li>
        </ul>

      </section>
      </template>
    </template>

    <CaptureDialog
      v-if="kitId"
      :open="captureOpen"
      :kit-id="kitId"
      :kit-name="selectedKit?.name || ''"
      role="detection"
      @close="captureOpen = false"
      @uploaded="onCaptureUploaded"
    />

    <ComputerCameraDialog
      v-if="kitId"
      :open="cameraOpen"
      :kit-id="kitId"
      :kit-name="selectedKit?.name || ''"
      role="detection"
      @close="cameraOpen = false"
      @imported="onCameraImported"
    />
  </section>
</template>

<style scoped>
.detection-view {
  display: grid;
  gap: 24px;
}

.detection-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.detection-view__eyebrow {
  margin-bottom: 8px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.detection-view__title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.detection-view__sub {
  margin-top: 8px;
  color: #8a8f8c;
  font-size: 12px;
  font-weight: 300;
}

.detection-view__head-actions {
  display: flex;
  align-items: center;
  gap: 14px;
}

.detection-view__link {
  color: #16795f;
  font-size: 12px;
  text-decoration: none;
}

.detection-view__link:hover {
  text-decoration: underline;
  text-underline-offset: 4px;
}

.detection-view__notice {
  padding: 16px 18px;
  border: 1px solid rgba(180, 83, 9, 0.22);
  border-radius: 12px;
  background: rgba(180, 83, 9, 0.06);
  color: #8a5a17;
  font-size: 12px;
  line-height: 1.7;
}

.detection-view__pool-hint {
  margin-bottom: 0;
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.detection-pool-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.detection-select-all {
  flex: none;
  padding: 5px 12px;
  border: 1px solid rgba(22, 121, 95, 0.28);
  border-radius: 999px;
  background: transparent;
  color: #16795f;
  font-size: 10px;
  cursor: pointer;
}

.detection-select-all:hover:not(:disabled) {
  background: rgba(22, 121, 95, 0.06);
}

.detection-select-all:disabled {
  opacity: 0.4;
  cursor: default;
}

.detection-view__pool-empty {
  padding: 12px 0;
  color: #a0a6a2;
  font-size: 11px;
  font-weight: 300;
}

.detection-view__pool-tip {
  margin-left: 8px;
  color: #a0a6a2;
  font-size: 10px;
}

.detection-view__link.is-button {
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}

.detection-view__link.is-danger {
  color: #b42318;
}

.detection-kit-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 14px;
}

.detection-kit-card {
  display: grid;
  grid-template-rows: 150px auto;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.72);
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.15s ease;
}

.detection-kit-card:hover {
  border-color: rgba(22, 121, 95, 0.35);
  transform: translateY(-1px);
}

.detection-kit-card__thumb {
  display: grid;
  min-width: 0;
  min-height: 0;
  place-items: center;
  overflow: hidden;
  background: rgba(0, 0, 0, 0.035);
}

.detection-kit-card__thumb img {
  display: block;
  width: 100%;
  height: 100%;
  max-width: 100%;
  max-height: 100%;
  object-fit: cover;
  object-position: center;
}

.detection-kit-card__empty {
  color: #a0a6a2;
  font-size: 11px;
}

.detection-kit-card__body {
  display: grid;
  gap: 5px;
  padding: 12px 14px 14px;
}

.detection-kit-card__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.detection-kit-card__name {
  overflow: hidden;
  color: #111413;
  font-size: 14px;
  font-weight: 400;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detection-kit-card__desc {
  overflow: hidden;
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detection-kit-card__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.detection-kit-card__meta.is-updated {
  text-align: right;
}

.detection-kit-card__actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
  margin-top: 2px;
}

.detection-kit-card__offline,
.detection-kit-card__enter {
  min-height: 28px;
  padding: 0 11px;
  border-radius: 999px;
  font-size: 10px;
  cursor: pointer;
}

.detection-kit-card__offline {
  border: 1px solid rgba(0, 0, 0, 0.12);
  background: transparent;
  color: #5d6561;
}

.detection-kit-card__offline:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.detection-kit-card__enter {
  border: 1px solid #16795f;
  background: #16795f;
  color: #fff;
}

.detection-kit-card__enter:hover {
  background: #12654f;
}

.detection-kit-card__offline:disabled {
  opacity: 0.45;
  cursor: default;
}

.detection-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.detection-toolbar__current {
  color: #5d6561;
  font-size: 12px;
  font-weight: 300;
}

.detection-toolbar__select {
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

.detection-toolbar__primary {
  height: 38px;
  margin-left: auto;
  padding: 0 18px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

.detection-toolbar__primary:hover:not(:disabled) {
  background: #12654f;
}

.detection-toolbar__ghost {
  height: 38px;
  padding: 0 16px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: transparent;
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.detection-toolbar__ghost:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.03);
}

.detection-toolbar__primary:disabled,
.detection-toolbar__ghost:disabled {
  opacity: 0.45;
  cursor: default;
}

.detection-toolbar__file {
  display: none;
}

.detection-toolbar__message {
  font-size: 11px;
  font-weight: 300;
}

.detection-toolbar__message.is-success {
  color: #16795f;
}

.detection-toolbar__message.is-error {
  color: #b42318;
}

.detection-grid {
  position: relative;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 16px;
  user-select: none;
}

.detection-marquee {
  position: absolute;
  z-index: 5;
  border: 1px dashed #16795f;
  border-radius: 4px;
  background: rgba(22, 121, 95, 0.08);
  box-shadow: inset 0 0 0 1px rgba(22, 121, 95, 0.08);
  pointer-events: none;
}

.detection-card {
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.66);
  cursor: pointer;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.detection-card:hover {
  border-color: rgba(0, 0, 0, 0.16);
}

.detection-card.is-selected {
  border-color: rgba(22, 121, 95, 0.65);
  box-shadow: 0 0 0 3px rgba(22, 121, 95, 0.12);
}

.detection-card__thumb {
  position: relative;
  display: grid;
  place-items: center;
  aspect-ratio: 4 / 3;
  background: rgba(0, 0, 0, 0.035);
  overflow: hidden;
}

.detection-card__thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.detection-card__check {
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

.detection-card__body {
  display: grid;
  gap: 4px;
  padding: 10px 12px 12px;
}

.detection-card__name {
  overflow: hidden;
  color: #111413;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detection-card__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.detection-jobs {
  display: grid;
  gap: 12px;
  padding: 18px 20px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.detection-jobs__head {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.detection-jobs__title {
  color: #111413;
  font-size: 14px;
  font-weight: 300;
  letter-spacing: 0.08em;
}

.detection-jobs__summary {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.detection-jobs__back {
  margin-left: auto;
  height: 32px;
  padding: 0 14px;
  border: 1px solid rgba(22, 121, 95, 0.4);
  border-radius: 999px;
  background: transparent;
  color: #16795f;
  font-size: 11px;
  cursor: pointer;
}

.detection-jobs__list {
  display: grid;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.detection-job {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.7);
}

.detection-job__thumb {
  width: 56px;
  height: 42px;
  flex: none;
  overflow: hidden;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.04);
}

.detection-job__thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.detection-job__body {
  display: grid;
  gap: 5px;
  min-width: 0;
  flex: 1;
}

.detection-job__row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.detection-job__name {
  overflow: hidden;
  color: #111413;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detection-job__tag {
  color: #8a8f8c;
  font-size: 10px;
}

.detection-job__tag.is-review {
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(245, 185, 66, 0.16);
  color: #8a5a17;
}

.detection-job__message {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.detection-job__bar {
  height: 3px;
  overflow: hidden;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.06);
}

.detection-job__bar span {
  display: block;
  height: 100%;
  background: #16795f;
  transition: width 240ms ease;
}

.detection-job__detail {
  height: 30px;
  padding: 0 12px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  background: transparent;
  color: #111413;
  font-size: 11px;
  cursor: pointer;
}

.detection-job__actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
}

.detection-job__review {
  height: 30px;
  padding: 0 12px;
  border: 1px solid #16795f;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 11px;
  cursor: pointer;
}

.detection-job__review:hover {
  background: #12654f;
}

.detection-job__detail:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

@media (max-width: 640px) {
  .detection-view__head {
    align-items: flex-start;
    flex-direction: column;
  }

  .detection-toolbar__select {
    flex: 1;
    max-width: none;
  }


}
</style>
