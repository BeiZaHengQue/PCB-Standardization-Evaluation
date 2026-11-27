<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { useDetectionReport } from '../../composables/useDetectionReport.js'
import { boxStyle } from '../../utils/annotation.js'
import { fileUrl } from '../../api/client.js'
import { formatDate } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const kitId = computed(() => String(route.params.kitId || ''))
const recordId = computed(() => String(route.params.recordId || ''))
const hovered = ref('')
const failedImages = ref([])

const {
  record,
  report,
  evaluation,
  artifactImages,
  scoreText,
  scoreStatus,
  scoreTone,
  dimensions,
  defects,
  loading,
  error,
  load,
} = useDetectionReport(kitId, recordId)

const kitName = computed(() => report.value?.kit?.name || '检测报告')
const reportNo = computed(() => {
  const id = record.value?.id || ''
  return id ? `D-${id.slice(0, 8).toUpperCase()}` : '—'
})

const mainImage = computed(() =>
  artifactImages.value.find((item) => item.key === 'aligned')
  || artifactImages.value[0]
  || null,
)

function activate(key) {
  hovered.value = key
}

function clearActive() {
  hovered.value = ''
}

function goBack() {
  if (window.history.state?.back) router.back()
  else router.push({ name: 'workspace-reports' })
}

function markImageFailed(key) {
  if (!failedImages.value.includes(key)) failedImages.value.push(key)
}

function isImageFailed(key) {
  return failedImages.value.includes(key)
}

onMounted(load)
</script>

<template>
  <section class="report-view">
    <div class="report-shell">
      <header class="report-head">
      <div>
        <p class="report-head__eyebrow">DETECTION REPORT</p>
        <div class="report-head__title-row">
          <span class="report-head__kit">{{ kitName }}</span>
        </div>
      </div>
      <div class="report-head__meta">
        <p>检测时间 {{ formatDate(record?.finished_at) || '—' }}</p>
        <p>报告编号 {{ reportNo }}</p>
      </div>
    </header>

    <AsyncState :loading="loading" :error="error" empty-text="报告不存在" @retry="load">
      <div v-if="record" class="report-content">
        <section class="report-body">
          <section class="report-visual">
            <div class="report-figure" :class="{ 'is-inspecting': hovered }">
              <img
                v-if="mainImage && !isImageFailed(mainImage.key)"
                :src="fileUrl(mainImage.url)"
                :alt="mainImage.label"
                @error="markImageFailed(mainImage.key)"
              />
              <div v-else class="report-figure__empty">结果图已不可访问</div>

              <template v-if="mainImage && !isImageFailed(mainImage.key)">
                <span
                  v-for="defect in defects"
                  v-show="defect.bbox"
                  :key="defect.key"
                  class="report-box"
                  :class="{ 'is-active': hovered === defect.key }"
                  :style="boxStyle(defect.bbox)"
                  @mouseenter="activate(defect.key)"
                  @mouseleave="clearActive"
                ></span>
              </template>
            </div>
            <p class="report-visual__hint">
              鼠标移到右侧失分项，左侧对应元器件框会高亮。
            </p>
          </section>

          <aside class="report-side">
            <section class="report-score">
              <div class="report-score__main">
                <div class="score-card__top">
                  <p class="score-card__label">总得分</p>
                  <span class="score-card__state" :class="`is-${scoreTone}`">
                    {{ scoreStatus }}
                  </span>
                </div>
                <p class="score-card__value">{{ scoreText }}</p>
              </div>

              <div class="score-bars">
                <div v-for="dimension in dimensions" :key="dimension.key" class="score-bar">
                  <div class="score-bar__row">
                    <span>{{ dimension.label }}</span>
                    <strong>{{ dimension.text }}</strong>
                  </div>
                  <div class="score-bar__track">
                    <span :style="{ width: `${dimension.width}%` }"></span>
                  </div>
                </div>
              </div>
            </section>

            <section class="defect-card">
              <header class="defect-card__head">
                <p class="defect-card__title">失分项</p>
                <span class="defect-card__count">{{ defects.length }} 处</span>
              </header>
              <ul v-if="defects.length" class="defect-list">
                <li
                  v-for="defect in defects"
                  :key="defect.key"
                  class="defect-item"
                  :class="{ 'is-active': hovered === defect.key }"
                  @mouseenter="activate(defect.key)"
                  @mouseleave="clearActive"
                >
                  <span class="defect-item__name">
                    {{ defect.name }}
                    <small v-if="defect.component">{{ defect.component }}</small>
                  </span>
                  <span class="defect-item__type">{{ defect.typeText }}</span>
                </li>
              </ul>
              <p v-else class="defect-card__empty">未发现失分项。</p>
              <p v-if="defects.length > 6" class="defect-card__more">
                列表可滚动查看全部 {{ defects.length }} 项
              </p>
            </section>
          </aside>
        </section>

        <section v-if="evaluation?.message" class="report-note">
          <p>{{ evaluation.message }}</p>
          <p v-if="evaluation.reason" class="report-note__reason">
            {{ evaluation.reason }}
          </p>
        </section>
        <section class="report-images-section">
          <header class="report-images__head">
            <div>
              <p class="report-images__title">检测图像报告</p>
              <p class="report-images__sub">对齐、叠加与矫正结果</p>
            </div>
            <a
              v-if="record.report_url"
              class="report-images__download"
              :href="fileUrl(record.report_url)"
              target="_blank"
              rel="noreferrer"
            >
              下载完整报告 JSON
            </a>
          </header>

          <div v-if="artifactImages.length" class="report-images">
            <figure
              v-for="artifact in artifactImages"
              :key="artifact.key"
              class="report-image-item"
            >
              <div class="report-figure">
                <img
                  v-if="!isImageFailed(artifact.key)"
                  :src="fileUrl(artifact.url)"
                  :alt="artifact.label"
                  @error="markImageFailed(artifact.key)"
                />
                <div v-else class="report-figure__empty">图像不可访问</div>
              </div>
              <figcaption>{{ artifact.label }}</figcaption>
            </figure>
          </div>
          <p v-else class="report-figure__empty">本次没有检测结果图</p>
        </section>      </div>
      <div v-else class="report-empty">
        该检测记录没有可用报告，可能检测失败或报告文件已丢失。
      </div>
    </AsyncState>

    <footer class="report-foot">
      <button type="button" class="report-foot__back" @click="goBack">
        ← 返回上一页
      </button>
      <StatusBadge v-if="record" :status="record.status" />
    </footer>
    </div>
  </section>
</template>

<style scoped>
.report-view {
  display: grid;
}

.report-shell {
  display: grid;
  width: min(95%, 1200px);
  gap: 18px;
  margin-inline: auto;
}

.report-head {
  display: flex;
  width: 100%;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-inline: auto;
  padding-bottom: 16px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.08);
}

.report-head__eyebrow {
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
  letter-spacing: 0.22em;
}

.report-head__title-row {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-top: 7px;
}

.report-head__title {
  color: #111413;
  font-size: 28px;
  font-weight: 200;
  letter-spacing: 0.08em;
}

.report-head__kit {
  color: #8a8f8c;
  font-size: 12px;
  font-weight: 300;
}

.report-head__meta {
  display: grid;
  gap: 4px;
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
  text-align: right;
}

.report-content {
  display: grid;
  width: 100%;
  gap: 16px;
}

.report-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  align-items: start;
  gap: 14px;
}

.report-visual {
  min-width: 0;
}

.report-side {
  display: grid;
  gap: 12px;
}

.report-images-section {
  display: grid;
  gap: 8px;
  padding-top: 16px;
  border-top: 1px solid rgba(0, 0, 0, 0.08);
}

.report-images__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.report-images__title {
  color: #111413;
  font-size: 14px;
  font-weight: 400;
}

.report-images__sub {
  margin-top: 3px;
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.report-images__download {
  color: #16795f;
  font-size: 10px;
  text-decoration: none;
}

.report-images {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.report-image-item {
  display: grid;
  align-content: start;
  gap: 6px;
  min-width: 0;
  margin: 0;
}

.report-image-item .report-figure {
  aspect-ratio: 16 / 9;
}

.report-image-item .report-figure img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.report-image-item figcaption {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.report-figure {
  position: relative;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(0, 0, 0, 0.03);
}

.report-figure img {
  display: block;
  width: 100%;
  height: auto;
}

.report-figure__empty {
  display: grid;
  min-height: 260px;
  place-items: center;
  color: #a0a6a2;
  font-size: 12px;
}

.report-box {
  position: absolute;
  display: block;
  border: 2px solid #c34f3f;
  border-radius: 3px;
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.92),
    inset 0 0 0 2px rgba(17, 20, 19, 0.28);
  pointer-events: auto;
  transition:
    opacity 140ms ease,
    filter 140ms ease,
    border-color 140ms ease,
    box-shadow 140ms ease,
    background-color 140ms ease;
}

.report-box.is-active {
  z-index: 3;
  border-color: #e53935;
  background: rgba(229, 57, 53, 0.16);
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.95),
    inset 0 0 0 2px rgba(17, 20, 19, 0.22),
    0 0 0 2px #fff,
    0 0 0 5px rgba(229, 57, 53, 0.82),
    0 0 24px rgba(229, 57, 53, 0.42);
}

.report-figure.is-inspecting .report-box:not(.is-active) {
  opacity: 0.26;
  filter: saturate(0.4);
}

.report-visual__hint {
  margin-top: 4px;
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.defect-card,
.report-note {
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.72);
}

.score-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.score-card__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.12em;
}

.score-card__state {
  padding: 3px 9px;
  border-radius: 999px;
  background: rgba(22, 121, 95, 0.08);
  color: #16795f;
  font-size: 9px;
}

.score-card__state.is-bad {
  background: rgba(180, 35, 24, 0.08);
  color: #b42318;
}

.score-card__state.is-review {
  background: rgba(180, 83, 9, 0.08);
  color: #8a5a17;
}

.score-card__state.is-neutral {
  background: rgba(0, 0, 0, 0.05);
  color: #8a8f8c;
}

.score-card__value {
  color: #16795f;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 54px;
  font-weight: 300;
  letter-spacing: -0.04em;
  line-height: 1;
}

.score-bars {
  display: grid;
  gap: 10px;
}

.score-bar {
  display: grid;
  gap: 5px;
}

.score-bar__row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  color: #5d6561;
  font-size: 10px;
}

.score-bar__row strong {
  color: #8a8f8c;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
  font-weight: 400;
}

.score-bar__track {
  height: 4px;
  overflow: hidden;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.06);
}

.score-bar__track span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: #16795f;
}

.defect-card {
  display: grid;
  gap: 8px;
  max-height: 380px;
  padding: 14px;
  overflow: hidden;
}

.defect-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.defect-card__title {
  color: #111413;
  font-size: 12px;
  font-weight: 400;
}

.defect-card__count {
  color: #b42318;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
}

.defect-list {
  display: grid;
  gap: 2px;
  margin: 0;
  padding: 0;
  overflow-y: auto;
  list-style: none;
}

.defect-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  padding: 7px 6px;
  border-radius: 6px;
  cursor: default;
  transition: background-color 120ms ease;
}

.defect-item.is-active {
  background: rgba(22, 121, 95, 0.08);
}

.defect-item__name {
  display: grid;
  gap: 2px;
  color: #333b38;
  font-size: 10px;
}

.defect-item__name small {
  color: #a0a6a2;
  font-size: 9px;
}

.defect-item__type {
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(180, 35, 24, 0.07);
  color: #b42318;
  font-size: 8px;
  white-space: nowrap;
}

.defect-card__empty {
  padding: 12px 0;
  color: #a0a6a2;
  font-size: 10px;
}

.report-note {
  padding: 12px 14px;
  color: #6f7672;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.7;
}

.report-note__reason {
  margin-top: 4px;
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 8px;
}

.report-empty {
  padding: 24px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 14px;
  color: #a0a6a2;
  font-size: 12px;
  text-align: center;
}

.report-foot {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-inline: auto;
  padding-top: 4px;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
}

.report-foot__back {
  padding: 0;
  border: 0;
  background: transparent;
  color: #16795f;
  font-size: 11px;
  cursor: pointer;
}

@media (max-width: 1000px) {
  .report-body {
    grid-template-columns: minmax(0, 1fr) 260px;
  }
}

@media (max-width: 900px) {
  .report-shell {
    width: 100%;
  }
}

@media (max-width: 760px) {
  .report-head {
    flex-direction: column;
  }

  .report-head__meta {
    text-align: left;
  }

  .report-score {
    grid-template-columns: minmax(0, 1fr);
  }

  .report-body {
    grid-template-columns: minmax(0, 1fr);
  }

  .report-images {
    grid-template-columns: minmax(0, 1fr);
  }

  .report-images__head {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }
}
</style>
