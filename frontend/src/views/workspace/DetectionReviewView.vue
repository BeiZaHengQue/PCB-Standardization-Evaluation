<script setup>
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AsyncState from '../../components/AsyncState.vue'
import ReviewCrop from '../../components/ReviewCrop.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { useDetectionReview } from '../../composables/useDetectionReview.js'

const route = useRoute()
const router = useRouter()
const kitId = computed(() => String(route.params.kitId || ''))
const recordId = computed(() => String(route.params.recordId || ''))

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

function choose(item, result, defectType = '') {
  if (!item) return
  decide(item.annotation_id, result, defectType)
}

function decisionOf(item) {
  return decisions.value[item.annotation_id] || null
}

function isActive(item, result, defectType = '') {
  const decision = decisionOf(item)
  if (!decision) return false
  if (result === 'pass') return decision.result === 'pass'
  return decision.result === 'defect' && decision.defect_type === defectType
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

onMounted(load)
</script>

<template>
  <section class="review-view">
    <header class="review-head">
      <div>
        <p class="review-head__eyebrow">HUMAN REVIEW</p>
        <h2 class="review-head__title">人工审核</h2>
        <p class="review-head__meta">
          {{ record?.id ? `记录 ${record.id.slice(0, 8)}` : '' }}
          <span v-if="pending">· 待审核 {{ items.length }} 项</span>
        </p>
      </div>
      <div class="review-head__actions">
        <span class="review-progress">已审核 {{ progressText }}</span>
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
        <p class="review-done__title">
          {{ review?.status === 'not_required' ? '环境不可靠，建议重拍' : '暂不需要逐项审核' }}
        </p>
        <p class="review-done__hint">
          当前记录没有待审核项，或待审比例过高，不进入逐项审核。
        </p>
      </div>

      <div v-else class="review-list-view">
        <div class="review-items">
          <article
            v-for="(item, index) in items"
            :key="item.annotation_id"
            class="review-item"
            :class="{ 'is-done': Boolean(decisionOf(item)) }"
          >
            <div class="review-item__crops">
              <figure class="review-crop-pair">
                <ReviewCrop
                  :src="standardImageUrl || ''"
                  :bbox="item.bbox_norm"
                  :alt="`${item.component_name || '元件'}标准图裁剪`"
                />
                <figcaption>标准</figcaption>
              </figure>
              <figure class="review-crop-pair">
                <ReviewCrop
                  :src="testImageUrl || ''"
                  :bbox="item.bbox_norm"
                  :alt="`${item.component_name || '元件'}待测图裁剪`"
                />
                <figcaption>待测</figcaption>
              </figure>
            </div>

            <div class="review-item__info">
              <p class="review-item__name">
                <span class="review-item__index">{{ index + 1 }}</span>
                {{ item.component_name || '未命名元件' }}
                <span v-if="item.reference_designator">
                  （{{ item.reference_designator }}）
                </span>
              </p>
              <p class="review-item__meta">
                状态 {{ item.status }}
                <span v-if="item.wrong_as">· 疑似装成 {{ item.wrong_as }}</span>
                <span v-if="item.score != null">· 0° {{ Number(item.score).toFixed(2) }}</span>
                <span v-if="item.detail_ratio != null">· detail {{ Number(item.detail_ratio).toFixed(2) }}</span>
              </p>
            </div>

            <div class="review-item__actions">
              <button
                type="button"
                class="review-action is-pass"
                :class="{ 'is-active': isActive(item, 'pass') }"
                @click="choose(item, 'pass')"
              >
                通过
              </button>
              <button
                v-for="choice in defectChoices"
                :key="choice.type"
                type="button"
                class="review-action is-defect"
                :class="{ 'is-active': isActive(item, 'defect', choice.type) }"
                @click="choose(item, 'defect', choice.type)"
              >
                {{ choice.label }}
              </button>
            </div>
          </article>
        </div>

        <div class="review-submit-bar">
          <p>
            已审核 <strong>{{ progressText }}</strong>
            <span v-if="!allDecided">· 还有 {{ items.length - decidedCount }} 项待处理</span>
          </p>
          <button
            type="button"
            class="review-submit"
            :disabled="!allDecided || submitting"
            @click="submitAll"
          >
            {{ submitting ? '提交中…' : '提交审核结果' }}
          </button>
        </div>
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
  flex-wrap: wrap;
  justify-content: flex-end;
}

.review-progress {
  padding: 5px 10px;
  border-radius: 999px;
  background: rgba(22, 121, 95, 0.08);
  color: #16795f;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 10px;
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

.review-items {
  display: grid;
  gap: 10px;
}

.review-item {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) 300px;
  align-items: center;
  gap: 14px;
  padding: 12px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.72);
}

.review-item.is-done {
  border-color: rgba(22, 121, 95, 0.22);
  background: rgba(22, 121, 95, 0.035);
}

.review-item__crops {
  display: flex;
  align-items: flex-start;
  gap: 6px;
}

.review-crop-pair {
  display: grid;
  gap: 3px;
  margin: 0;
}

.review-crop-pair figcaption {
  color: #a0a6a2;
  font-size: 9px;
  text-align: center;
}

.review-item__info {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.review-item__name {
  overflow: hidden;
  color: #333b38;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.review-item__index {
  display: inline-grid;
  width: 18px;
  height: 18px;
  margin-right: 4px;
  place-items: center;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.05);
  color: #8a8f8c;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
}

.review-item__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.6;
}

.review-item__actions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 5px;
}

.review-action,
.review-submit {
  min-height: 30px;
  padding: 0 7px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 7px;
  background: transparent;
  color: #5d6561;
  font-size: 10px;
  cursor: pointer;
}

.review-action.is-pass {
  border-color: rgba(22, 121, 95, 0.35);
  color: #16795f;
}

.review-action.is-defect {
  text-align: left;
}

.review-action.is-active {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.review-action.is-defect.is-active {
  border-color: #b45309;
  background: #b45309;
}

.review-submit-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 14px 2px 0;
  color: #8a8f8c;
  font-size: 11px;
}

.review-submit-bar strong {
  color: #16795f;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
}

.review-submit {
  min-width: 150px;
  border-color: #16795f;
  background: #16795f;
  color: #fff;
  font-size: 11px;
}

.review-submit:disabled {
  opacity: 0.4;
  cursor: default;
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

@media (max-width: 1050px) {
  .review-item {
    grid-template-columns: auto minmax(0, 1fr);
  }

  .review-item__actions {
    grid-column: 1 / -1;
    grid-template-columns: repeat(6, minmax(0, 1fr));
  }
}

@media (max-width: 700px) {
  .review-head {
    flex-direction: column;
  }

  .review-head__actions {
    justify-content: flex-start;
  }

  .review-item {
    grid-template-columns: minmax(0, 1fr);
  }

  .review-item__actions {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .review-submit-bar {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
