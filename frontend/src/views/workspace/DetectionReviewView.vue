<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { useDetectionReview } from '../../composables/useDetectionReview.js'
import { boxStyle } from '../../utils/annotation.js'
import { fileUrl } from '../../api/client.js'

const route = useRoute()
const router = useRouter()
const kitId = computed(() => String(route.params.kitId || ''))
const recordId = computed(() => String(route.params.recordId || ''))
const currentIndex = ref(0)

const {
  record,
  review,
  items,
  loading,
  submitting,
  error,
  decisions,
  standardImageUrl,
  testImageUrl,
  decidedCount,
  allDecided,
  decide,
  load,
  submit,
} = useDetectionReview(kitId, recordId)

const currentItem = computed(() => items.value[currentIndex.value] || null)
const completed = computed(() => review.value?.status === 'completed')
const pending = computed(() => review.value?.status === 'pending')
const progressText = computed(() => `${decidedCount.value} / ${items.value.length}`)

const defectChoices = [
  { type: 'missing', label: '漏装' },
  { type: 'wrong', label: '错装' },
  { type: 'reversed', label: '装反' },
  { type: 'shifted_obvious', label: '偏位明显' },
  { type: 'shifted_slight', label: '偏位轻微' },
]

function choose(result, defectType = '') {
  if (!currentItem.value) return
  decide(currentItem.value.annotation_id, result, defectType)
  const next = items.value.findIndex(
    (item, index) =>
      index > currentIndex.value && !decisions.value[item.annotation_id],
  )
  if (next >= 0) {
    currentIndex.value = next
    return
  }
  const previous = items.value.findIndex(
    (item) => !decisions.value[item.annotation_id],
  )
  if (previous >= 0) currentIndex.value = previous
}

function selectItem(index) {
  currentIndex.value = index
}

async function submitAll() {
  const result = await submit()
  if (!result) return
  router.replace({
    name: 'workspace-detection-report',
    params: { kitId: kitId.value, recordId: recordId.value },
  })
}

function backToReport() {
  router.push({
    name: 'workspace-detection-report',
    params: { kitId: kitId.value, recordId: recordId.value },
  })
}

watch(
  () => items.value.length,
  () => {
    const firstUndecided = items.value.findIndex(
      (item) => !decisions.value[item.annotation_id],
    )
    currentIndex.value = firstUndecided >= 0 ? firstUndecided : 0
  },
)

onMounted(load)
</script>

<template>
  <section class="review-view">
    <header class="review-head">
      <div>
        <p class="review-head__eyebrow">HUMAN REVIEW</p>
        <p class="review-head__meta">
          {{ record?.id ? `记录 ${record.id.slice(0, 8)}` : '' }}
          <span v-if="pending">· 待审核 {{ items.length }} 项</span>
        </p>
      </div>
      <div class="review-head__actions">
        <button type="button" class="review-btn" @click="backToReport">返回报告</button>
        <StatusBadge v-if="record" :status="record.status" />
      </div>
    </header>

    <AsyncState :loading="loading" :error="error" empty-text="没有待审核内容" @retry="load">
      <div v-if="completed" class="review-done">
        <p class="review-done__title">审核已完成</p>
        <p class="review-done__score">
          重算总分：{{ review?.score == null ? '—' : Number(review.score).toFixed(2) }}
        </p>
        <p class="review-done__hint">审核完成后不可重审。</p>
      </div>

      <div v-else-if="!pending || !items.length" class="review-done">
        <p class="review-done__title">暂不需要逐项审核</p>
        <p class="review-done__hint">
          当前记录没有待审核项，或环境不可靠建议重拍。
        </p>
        <div v-if="testImageUrl" class="review-overview">
          <img :src="fileUrl(testImageUrl)" alt="待测图整体查看" />
        </div>
      </div>

      <div v-else class="review-layout">
        <section class="review-stage">
          <div class="review-figures">
            <figure class="review-figure">
              <div class="review-figure__image">
                <img v-if="standardImageUrl" :src="fileUrl(standardImageUrl)" alt="标准图" />
                <span v-if="currentItem?.bbox_norm" class="review-box" :style="boxStyle(currentItem.bbox_norm)" />
              </div>
              <figcaption>标准图对应框</figcaption>
            </figure>
            <figure class="review-figure">
              <div class="review-figure__image">
                <img v-if="testImageUrl" :src="fileUrl(testImageUrl)" alt="待测图" />
                <span v-if="currentItem?.bbox_norm" class="review-box" :style="boxStyle(currentItem.bbox_norm)" />
              </div>
              <figcaption>待测图对应框</figcaption>
            </figure>
          </div>

          <div v-if="currentItem" class="review-detail">
            <div class="review-detail__head">
              <p class="review-detail__name">
                {{ currentItem.component_name || '未命名元件' }}
                <span v-if="currentItem.reference_designator">
                  · {{ currentItem.reference_designator }}
                </span>
              </p>
              <span class="review-detail__progress">{{ progressText }}</span>
            </div>
            <p class="review-detail__meta">
              状态 {{ currentItem.status }}
              <span v-if="currentItem.wrong_as">· 疑似装成 {{ currentItem.wrong_as }}</span>
            </p>
          </div>
        </section>

        <aside class="review-side">
          <div class="review-side__stack">
            <section class="review-side__card">
              <p class="review-side__label">当前审核项</p>
              <p class="review-side__count">{{ currentIndex + 1 }} / {{ items.length }}</p>
              <p class="review-side__hint">选择“通过”或缺陷类型，完成全部后提交。</p>

              <button type="button" class="review-action is-pass" @click="choose('pass')">
                通过
              </button>

              <p class="review-side__label">缺陷类型</p>
              <div class="review-defects">
                <button
                  v-for="choice in defectChoices"
                  :key="choice.type"
                  type="button"
                  class="review-action is-defect"
                  @click="choose('defect', choice.type)"
                >
                  {{ choice.label }}
                </button>
              </div>

              <button
                type="button"
                class="review-submit"
                :disabled="!allDecided || submitting"
                @click="submitAll"
              >
                {{ submitting ? '提交中…' : '提交审核结果' }}
              </button>
            </section>

            <section class="review-side__card">
              <p class="review-side__label">审核进度</p>
              <ul class="review-list">
                <li
                  v-for="(item, index) in items"
                  :key="item.annotation_id"
                  class="review-list__item"
                  :class="{
                    'is-current': index === currentIndex,
                    'is-done': Boolean(decisions[item.annotation_id]),
                  }"
                  @click="selectItem(index)"
                >
                  <span>{{ item.component_name || '未命名元件' }}</span>
                  <small>
                    {{ decisions[item.annotation_id]
                      ? decisions[item.annotation_id].result === 'pass'
                        ? '通过'
                        : '缺陷'
                      : '待审核' }}
                  </small>
                </li>
              </ul>
            </section>
          </div>
        </aside>
      </div>
    </AsyncState>
  </section>
</template>

<style scoped>
.review-view {
  display: grid;
  gap: 18px;
}

.review-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  padding-bottom: 14px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.08);
}

.review-head__eyebrow {
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
  letter-spacing: 0.2em;
}

.review-head__title {
  margin-top: 4px;
  color: #111413;
  font-size: 24px;
  font-weight: 300;
  letter-spacing: 0.08em;
}

.review-head__meta {
  margin-top: 5px;
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.review-head__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.review-btn {
  padding: 7px 14px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.review-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 260px;
  gap: 18px;
  align-items: start;
}

.review-figures {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.review-figure {
  margin: 0;
}

.review-figure__image {
  position: relative;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: rgba(0, 0, 0, 0.03);
}

.review-figure__image img {
  display: block;
  width: 100%;
  height: auto;
}

.review-figure figcaption {
  margin-top: 5px;
  color: #8a8f8c;
  font-size: 10px;
}

.review-box {
  position: absolute;
  border: 2px solid #e53935;
  border-radius: 3px;
  box-shadow:
    inset 0 0 0 1px rgba(255, 255, 255, 0.92),
    0 0 0 2px #fff,
    0 0 0 5px rgba(229, 57, 53, 0.78);
  pointer-events: none;
}

.review-detail {
  display: grid;
  gap: 5px;
  margin-top: 14px;
  padding: 12px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.65);
}

.review-detail__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.review-detail__name {
  color: #333b38;
  font-size: 13px;
}

.review-detail__progress,
.review-detail__meta,
.review-side__hint {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.review-side {
  position: sticky;
  top: 24px;
  display: grid;
  align-self: start;
}

.review-side__stack {
  display: grid;
  gap: 12px;
}

.review-side__card {
  display: grid;
  gap: 9px;
  padding: 14px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.72);
}

.review-side__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.12em;
}

.review-side__count {
  color: #16795f;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 22px;
  font-weight: 300;
}

.review-action,
.review-submit {
  min-height: 34px;
  padding: 0 10px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 8px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.review-action.is-pass {
  border-color: #16795f;
  color: #16795f;
}

.review-action.is-defect {
  text-align: left;
}

.review-defects {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}

.review-submit {
  margin-top: 6px;
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.review-submit:disabled {
  opacity: 0.4;
  cursor: default;
}

.review-list {
  display: grid;
  gap: 3px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.review-list__item {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 6px;
  border-radius: 6px;
  color: #5d6561;
  font-size: 10px;
  cursor: pointer;
}

.review-list__item.is-current {
  background: rgba(22, 121, 95, 0.08);
}

.review-list__item.is-done {
  color: #a0a6a2;
}

.review-list__item small {
  color: #a0a6a2;
  font-size: 9px;
}

.review-done {
  display: grid;
  gap: 7px;
  padding: 28px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.7);
  text-align: center;
}

.review-done__title {
  color: #111413;
  font-size: 18px;
  font-weight: 300;
}

.review-done__score {
  color: #16795f;
  font-size: 30px;
  font-weight: 300;
}

.review-done__hint {
  color: #8a8f8c;
  font-size: 11px;
}

.review-overview {
  display: grid;
  gap: 8px;
  margin-top: 12px;
}

.review-overview img {
  display: block;
  width: 100%;
  max-height: 52svh;
  object-fit: contain;
}

@media (max-width: 900px) {
  .review-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .review-side {
    position: static;
    grid-row: 1;
  }
}

@media (max-width: 640px) {
  .review-head {
    flex-direction: column;
  }

  .review-figures {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
