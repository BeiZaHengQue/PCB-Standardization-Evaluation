<script setup>
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { useDetection } from '../../composables/useDetection.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { formatDate, formatFileSize } from '../../utils/format.js'

const {
  kits,
  kitId,
  images,
  meta,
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
  isSelected,
  toggleSelect,
  loadAll,
  loadPool,
  submitSelected,
  uploadAndDetect,
  loadRecordDetail,
  resetJobs,
} = useDetection()

const detail = ref(null)
const detailLoading = ref(false)
const fileInput = ref(null)

const feedback = computed(() => actionError.value || actionMessage.value)
const feedbackTone = computed(() => (actionError.value ? 'error' : 'success'))

const evaluationText = computed(() => {
  const evaluation = detail.value?.record?.evaluation
  if (!evaluation) return '本次没有输出元件结论'
  if (evaluation.status === 'available') {
    const summary = evaluation.summary || {}
    const parts = Object.entries(summary).map(([key, value]) => `${key} ${value}`)
    return `元件结论：${parts.join(' · ') || '无明细'}`
  }
  return `元件结论：${evaluation.message || evaluation.reason || '未输出'}`
})

function openFilePicker() {
  fileInput.value?.click()
}

async function onFilesPicked(event) {
  const files = Array.from(event.target.files || [])
  event.target.value = ''
  await uploadAndDetect(files)
}

async function showDetail(job) {
  if (!job.record) return
  detailLoading.value = true
  try {
    detail.value = await loadRecordDetail(job.record.id)
  } catch (err) {
    detail.value = null
  } finally {
    detailLoading.value = false
  }
}

function backToPool() {
  detail.value = null
  resetJobs()
  loadPool()
}

onMounted(loadAll)
</script>

<template>
  <section class="detection-view">
    <header class="detection-view__head">
      <div>
        <p class="detection-view__eyebrow">Detection</p>
        <h2 class="detection-view__title">开始检测</h2>
        <p class="detection-view__sub">
          选已发布套件 → 从待测池挑图（或现场上传）→ 一张图一条记录，按顺序串行检测
        </p>
      </div>
      <div class="detection-view__head-actions">
        <RouterLink class="detection-view__link" to="/workspace/inbox">未分配池</RouterLink>
        <RouterLink class="detection-view__link" to="/workspace/kits">套件库</RouterLink>
      </div>
    </header>

    <div v-if="!kits.length" class="detection-view__notice">
      还没有已发布的套件。先到
      <RouterLink class="detection-view__link" to="/workspace/kits">套件库</RouterLink>
      完成标注并发布，再回来检测。
    </div>

    <template v-else>
      <div class="detection-toolbar">
        <select v-model="kitId" class="detection-toolbar__select" @change="resetJobs">
          <option v-for="kit in kits" :key="kit.id" :value="kit.id">{{ kit.name }}</option>
        </select>
        <button
          type="button"
          class="detection-toolbar__primary"
          :disabled="!selectedCount || submitting || uploading"
          @click="submitSelected"
        >
          {{ submitting ? '提交中…' : `检测选中（${selectedCount}）` }}
        </button>
        <button
          type="button"
          class="detection-toolbar__ghost"
          :disabled="uploading || submitting"
          @click="openFilePicker"
        >
          {{ uploading ? '上传中…' : '上传并检测' }}
        </button>
        <input
          ref="fileInput"
          class="detection-toolbar__file"
          type="file"
          accept="image/*"
          multiple
          @change="onFilesPicked"
        />
        <button type="button" class="detection-toolbar__ghost" :disabled="loading" @click="loadPool">
          刷新图片池
        </button>
        <span v-if="feedback" class="detection-toolbar__message" :class="`is-${feedbackTone}`">
          {{ feedback }}
        </span>
      </div>

      <AsyncState
        :loading="loading"
        :error="error"
        :empty="!loading && !error && images.length === 0"
        empty-text="待测池是空的：手机拍完会自动进来，也可以在右上角现场上传。"
        @retry="loadPool"
      >
        <p class="detection-view__pool-hint">
          待测池共 {{ meta.total }} 张 · 检测成功后池里那张才会删除，失败会保留
        </p>
        <div class="detection-grid">
          <article
            v-for="image in images"
            :key="image.file_id"
            class="detection-card"
            :class="{ 'is-selected': isSelected(image.file_id) }"
            @click="toggleSelect(image.file_id)"
          >
            <div class="detection-card__thumb">
              <img :src="fileUrl(image.thumbnail_url)" :alt="image.original_filename" loading="lazy" />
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
          <button v-if="allFinished" type="button" class="detection-jobs__back" @click="backToPool">
            继续检测（返回挑图）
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
            <button
              v-if="job.record"
              type="button"
              class="detection-job__detail"
              :disabled="detailLoading"
              @click="showDetail(job)"
            >
              查看报告
            </button>
          </li>
        </ul>

        <section v-if="detail" class="detection-detail">
          <header class="detection-detail__head">
            <h4 class="detection-detail__title">检测报告</h4>
            <button type="button" class="detection-detail__close" @click="detail = null">关闭</button>
          </header>
          <p class="detection-detail__line">
            {{ detail.record.finished_at || '' }} · {{ evaluationText }}
          </p>
          <p v-if="detail.record.review_required" class="detection-detail__warn">
            本次结果需要人工复核（告警 {{ detail.record.warnings_count }} 条）
          </p>
          <div class="detection-detail__images">
            <figure v-if="detail.record.aligned_image_url">
              <img :src="fileUrl(detail.record.aligned_image_url)" alt="对齐图" loading="lazy" />
              <figcaption>对齐后的待测板</figcaption>
            </figure>
            <figure v-if="detail.record.overlay_image_url">
              <img :src="fileUrl(detail.record.overlay_image_url)" alt="叠加图" loading="lazy" />
              <figcaption>标准 vs 待测叠加</figcaption>
            </figure>
            <figure v-if="detail.report?.artifacts?.rectified_image_url">
              <img
                :src="fileUrl(detail.report.artifacts.rectified_image_url)"
                alt="矫正图"
                loading="lazy"
              />
              <figcaption>矫正后的待测板</figcaption>
            </figure>
          </div>
          <a
            v-if="detail.record.report_url"
            class="detection-view__link"
            :href="fileUrl(detail.record.report_url)"
            target="_blank"
            rel="noreferrer"
          >
            下载完整报告 JSON
          </a>
        </section>
      </section>
    </template>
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
  margin-bottom: 12px;
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.detection-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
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
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 16px;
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

.detection-job__detail:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.detection-detail {
  display: grid;
  gap: 10px;
  margin-top: 6px;
  padding: 16px 18px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.8);
}

.detection-detail__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.detection-detail__title {
  color: #111413;
  font-size: 13px;
  font-weight: 300;
  letter-spacing: 0.08em;
}

.detection-detail__close {
  border: 0;
  background: transparent;
  color: #8a8f8c;
  font-size: 11px;
  cursor: pointer;
}

.detection-detail__line {
  color: #5d6561;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.detection-detail__warn {
  color: #b45309;
  font-size: 11px;
}

.detection-detail__images {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}

.detection-detail__images figure {
  display: grid;
  gap: 6px;
  width: 220px;
  margin: 0;
}

.detection-detail__images img {
  width: 100%;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.04);
}

.detection-detail__images figcaption {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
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

  .detection-detail__images figure {
    width: 100%;
  }
}
</style>
