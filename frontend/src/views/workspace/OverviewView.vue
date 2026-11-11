<script setup>
import { onMounted } from 'vue'
import { RouterLink } from 'vue-router'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { useOverview } from '../../composables/useOverview.js'
import { formatDate } from '../../utils/format.js'

const { kits, stats, recentKits, recentJobs, loading, error, load } = useOverview()

const JOB_TYPE = {
  processing: '板面处理',
  detection: '检测',
  auto_annotation: '自动标注',
  stitching: '图像拼接',
}

function jobTypeText(type) {
  return JOB_TYPE[type] || type || '任务'
}

function kitName(kitId) {
  return kits.value.find((kit) => kit.id === kitId)?.name || '未知套件'
}

onMounted(load)
</script>

<template>
  <section class="overview-view">
    <header class="overview-view__head">
      <div>
        <p class="overview-view__eyebrow">Overview</p>
        <h2 class="overview-view__title">概览</h2>
        <p class="overview-view__sub">套件、任务和检测入口的状态汇总。</p>
      </div>
      <div class="overview-view__actions">
        <RouterLink class="overview-view__action" to="/workspace/kits">套件库</RouterLink>
        <RouterLink class="overview-view__action is-primary" to="/workspace/detection">
          开始检测
        </RouterLink>
      </div>
    </header>

    <AsyncState :loading="loading" :error="error" @retry="load">
      <div class="overview-stats">
        <article class="overview-stat">
          <p class="overview-stat__label">套件总数</p>
          <p class="overview-stat__value">{{ stats.kits }}</p>
          <p class="overview-stat__hint">当前工作区全部套件</p>
        </article>
        <article class="overview-stat">
          <p class="overview-stat__label">已上线</p>
          <p class="overview-stat__value">{{ stats.ready }}</p>
          <p class="overview-stat__hint">可在检测页使用</p>
        </article>
        <article class="overview-stat">
          <p class="overview-stat__label">标注中</p>
          <p class="overview-stat__value">{{ stats.annotating + stats.draft }}</p>
          <p class="overview-stat__hint">待处理 / 待发布</p>
        </article>
        <article class="overview-stat">
          <p class="overview-stat__label">运行中任务</p>
          <p class="overview-stat__value">{{ stats.running }}</p>
          <p class="overview-stat__hint">共 {{ stats.jobs }} 个任务</p>
        </article>
      </div>

      <div class="overview-grid">
        <section class="overview-panel">
          <header class="overview-panel__head">
            <div>
              <p class="overview-panel__title">最近套件</p>
              <p class="overview-panel__sub">按更新时间排序</p>
            </div>
            <RouterLink class="overview-panel__link" to="/workspace/kits">全部</RouterLink>
          </header>

          <div v-if="recentKits.length" class="overview-list">
            <RouterLink
              v-for="kit in recentKits"
              :key="kit.id"
              class="overview-kit"
              :to="{ name: 'workspace-kit-detail', params: { kitId: kit.id } }"
            >
              <span class="overview-kit__name">{{ kit.name }}</span>
              <StatusBadge :status="kit.status" />
              <span class="overview-kit__time">{{ formatDate(kit.updated_at) }}</span>
            </RouterLink>
          </div>
          <p v-else class="overview-panel__empty">还没有套件，先去套件库新建一个。</p>
        </section>

        <section class="overview-panel">
          <header class="overview-panel__head">
            <div>
              <p class="overview-panel__title">最近任务</p>
              <p class="overview-panel__sub">处理、标注与检测任务</p>
            </div>
          </header>

          <div v-if="recentJobs.length" class="overview-list">
            <RouterLink
              v-for="job in recentJobs"
              :key="job.id"
              class="overview-job"
              :to="{ name: 'workspace-kit-detail', params: { kitId: job.kit_id } }"
            >
              <span class="overview-job__type">{{ jobTypeText(job.type) }}</span>
              <span class="overview-job__kit">{{ kitName(job.kit_id) }}</span>
              <StatusBadge :status="job.status" />
              <span class="overview-job__time">{{ formatDate(job.updated_at || job.created_at) }}</span>
            </RouterLink>
          </div>
          <p v-else class="overview-panel__empty">还没有任务记录。</p>
        </section>
      </div>
    </AsyncState>
  </section>
</template>

<style scoped>
.overview-view {
  display: grid;
  gap: 24px;
}

.overview-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.overview-view__eyebrow {
  margin-bottom: 7px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.overview-view__title {
  color: #111413;
  font-size: 28px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.overview-view__sub {
  margin-top: 8px;
  color: #8a8f8c;
  font-size: 12px;
  font-weight: 300;
}

.overview-view__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.overview-view__action {
  padding: 8px 14px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  color: #5d6561;
  font-size: 11px;
  text-decoration: none;
}

.overview-view__action.is-primary {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.overview-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px;
}

.overview-stat {
  display: grid;
  gap: 4px;
  padding: 16px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.68);
}

.overview-stat__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.12em;
}

.overview-stat__value {
  color: #111413;
  font-size: 30px;
  font-weight: 200;
  line-height: 1.1;
}

.overview-stat__hint {
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.overview-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 14px;
}

.overview-panel {
  display: grid;
  gap: 10px;
  padding: 16px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.62);
}

.overview-panel__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.overview-panel__title {
  color: #111413;
  font-size: 13px;
  font-weight: 400;
}

.overview-panel__sub {
  margin-top: 3px;
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.overview-panel__link {
  color: #16795f;
  font-size: 11px;
  text-decoration: none;
}

.overview-list {
  display: grid;
  gap: 6px;
}

.overview-kit,
.overview-job {
  display: grid;
  align-items: center;
  gap: 8px;
  padding: 9px 10px;
  border-radius: 9px;
  color: inherit;
  text-decoration: none;
}

.overview-kit {
  grid-template-columns: minmax(0, 1fr) auto auto;
}

.overview-kit:hover,
.overview-job:hover {
  background: rgba(0, 0, 0, 0.03);
}

.overview-kit__name,
.overview-job__kit {
  overflow: hidden;
  color: #333b38;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.overview-kit__time,
.overview-job__time {
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.overview-job {
  grid-template-columns: auto minmax(0, 1fr) auto auto;
}

.overview-job__type {
  color: #16795f;
  font-size: 10px;
}

.overview-panel__empty {
  padding: 18px 0;
  color: #a0a6a2;
  font-size: 11px;
  font-weight: 300;
}

@media (max-width: 700px) {
  .overview-view__head {
    align-items: flex-start;
    flex-direction: column;
  }

  .overview-kit,
  .overview-job {
    grid-template-columns: 1fr auto;
  }

  .overview-kit__time,
  .overview-job__time {
    display: none;
  }
}
</style>
