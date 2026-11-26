<script setup>
import { onMounted } from 'vue'
import { RouterLink } from 'vue-router'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { useReports } from '../../composables/useReports.js'
import { fileUrl } from '../../api/client.js'
import { formatDate } from '../../utils/format.js'

const { groups, stats, loading, error, load, isExpanded, toggleGroup } = useReports()

function evaluationText(record) {
  const evaluation = record?.evaluation
  if (!evaluation) return '未输出元件结论'
  if (evaluation.status === 'available') {
    const parts = Object.entries(evaluation.summary || {}).map(([key, value]) => `${key} ${value}`)
    return parts.join(' · ') || '已输出元件结论'
  }
  return evaluation.message || evaluation.reason || '未输出元件结论'
}

onMounted(load)
</script>

<template>
  <section class="reports-view">
    <header class="reports-view__head">
      <div>
        <p class="reports-view__eyebrow">Reports</p>
        <p class="reports-view__sub">已上线套件及其全部检测记录。</p>
      </div>
      <RouterLink class="reports-view__action" to="/workspace/detection">开始检测</RouterLink>
    </header>

    <AsyncState :loading="loading" :error="error" @retry="load">
      <div class="reports-stats">
        <article class="reports-stat">
          <p class="reports-stat__label">上线套件</p>
          <p class="reports-stat__value">{{ stats.kits }}</p>
        </article>
        <article class="reports-stat">
          <p class="reports-stat__label">检测记录</p>
          <p class="reports-stat__value">{{ stats.records }}</p>
        </article>
        <article class="reports-stat">
          <p class="reports-stat__label">成功</p>
          <p class="reports-stat__value is-success">{{ stats.succeeded }}</p>
        </article>
        <article class="reports-stat">
          <p class="reports-stat__label">失败</p>
          <p class="reports-stat__value is-danger">{{ stats.failed }}</p>
        </article>
      </div>
      <p class="reports-stats__note">
        检测记录为各套件总数；成功 / 失败统计全部记录。每个套件默认显示最近 3 条，可展开查看全部。
      </p>

      <div v-if="groups.length" class="reports-groups">
        <section v-for="group in groups" :key="group.kit.id" class="reports-group">
          <header class="reports-group__head">
            <div>
              <div class="reports-group__title-row">
                <h3 class="reports-group__title">{{ group.kit.name }}</h3>
                <StatusBadge :status="group.kit.status" />
              </div>
              <p class="reports-group__meta">
                共 {{ group.total }} 条记录 · 更新 {{ formatDate(group.kit.updated_at) }}
              </p>
            </div>
            <RouterLink
              class="reports-group__link"
              :to="{ name: 'workspace-kit-detail', params: { kitId: group.kit.id } }"
            >
              查看套件
            </RouterLink>
          </header>

          <p v-if="group.error" class="reports-group__error">
            {{ group.error.message || '记录加载失败' }}
          </p>
          <div
            v-else-if="group.records.length"
            class="reports-records"
            :class="{ 'is-expanded': isExpanded(group.kit.id) }"
          >
            <article
              v-for="record in group.records"
              :key="record.id"
              class="reports-record"
            >
              <StatusBadge :status="record.status" />
              <span class="reports-record__time">{{ formatDate(record.finished_at) }}</span>
              <span class="reports-record__evaluation">{{ evaluationText(record) }}</span>
              <RouterLink
                v-if="record.status === 'succeeded'"
                class="reports-record__link"
                :to="{
                  name: 'workspace-detection-report',
                  params: { kitId: group.kit.id, recordId: record.id },
                }"
              >
                查看报告
              </RouterLink>
              <a
                v-if="record.report_url"
                class="reports-record__link"
                :href="fileUrl(record.report_url)"
                target="_blank"
                rel="noreferrer"
              >
                报告 JSON
              </a>
              <span v-else class="reports-record__muted">无报告文件</span>
            </article>
          </div>
          <button
            v-if="group.records.length > 3"
            type="button"
            class="reports-records__toggle"
            :aria-expanded="isExpanded(group.kit.id)"
            @click="toggleGroup(group.kit.id)"
          >
            {{ isExpanded(group.kit.id) ? '收起记录' : `展开全部 ${group.records.length} 条` }}
          </button>
          <p v-else class="reports-group__empty">还没有检测记录，去检测页上传待测图。</p>
        </section>
      </div>

      <div v-else class="reports-empty">
        <p>还没有已上线套件。</p>
        <p>
          先到 <RouterLink to="/workspace/kits">套件库</RouterLink> 完成标准图、标注和发布。
        </p>
      </div>
    </AsyncState>
  </section>
</template>

<style scoped>
.reports-view {
  display: grid;
  gap: 24px;
}

.reports-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.reports-view__eyebrow {
  margin-bottom: 7px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.reports-view__title {
  color: #111413;
  font-size: 28px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.reports-view__sub {
  margin-top: 8px;
  color: #8a8f8c;
  font-size: 12px;
  font-weight: 300;
}

.reports-view__action {
  padding: 8px 14px;
  border: 1px solid #16795f;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 11px;
  text-decoration: none;
}

.reports-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: 12px;
}

.reports-stat {
  display: grid;
  gap: 4px;
  padding: 14px 16px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.68);
}

.reports-stat__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.12em;
}

.reports-stat__value {
  color: #111413;
  font-size: 26px;
  font-weight: 200;
  line-height: 1.1;
}

.reports-stat__value.is-success {
  color: #16795f;
}

.reports-stat__value.is-danger {
  color: #b42318;
}

.reports-stats__note {
  margin-top: -14px;
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.reports-groups {
  display: grid;
  gap: 12px;
}

.reports-group {
  display: grid;
  gap: 10px;
  padding: 16px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.62);
}

.reports-group__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.reports-group__title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.reports-group__title {
  color: #111413;
  font-size: 14px;
  font-weight: 400;
}

.reports-group__meta {
  margin-top: 4px;
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.reports-group__link {
  flex: none;
  color: #16795f;
  font-size: 11px;
  text-decoration: none;
}

.reports-records {
  display: grid;
  gap: 4px;
  max-height: 138px;
  padding-top: 6px;
  padding-right: 4px;
  overflow-y: auto;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
  overscroll-behavior: contain;
  scrollbar-color: rgba(22, 121, 95, 0.35) transparent;
  scrollbar-width: thin;
}

.reports-records::-webkit-scrollbar {
  width: 6px;
}

.reports-records::-webkit-scrollbar-track {
  background: transparent;
}

.reports-records::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: rgba(22, 121, 95, 0.28);
}

.reports-records::-webkit-scrollbar-thumb:hover {
  background: rgba(22, 121, 95, 0.46);
}

.reports-records.is-expanded {
  max-height: none;
  padding-right: 0;
  overflow: visible;
}

.reports-records__toggle {
  justify-self: end;
  padding: 5px 10px;
  border: 1px solid rgba(22, 121, 95, 0.22);
  border-radius: 999px;
  background: transparent;
  color: #16795f;
  font-size: 10px;
  cursor: pointer;
  transition:
    background-color 120ms ease,
    border-color 120ms ease;
}

.reports-records__toggle:hover {
  border-color: rgba(22, 121, 95, 0.4);
  background: rgba(22, 121, 95, 0.06);
}

.reports-record {
  display: grid;
  grid-template-columns: auto 120px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 10px;
  padding: 7px 8px;
  border-radius: 8px;
}

.reports-record:hover {
  background: rgba(0, 0, 0, 0.025);
}

.reports-record__time {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.reports-record__evaluation {
  overflow: hidden;
  color: #5d6561;
  font-size: 11px;
  font-weight: 300;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reports-record__link {
  color: #16795f;
  font-size: 10px;
  text-decoration: none;
}

.reports-record__muted {
  color: #a0a6a2;
  font-size: 10px;
}

.reports-group__empty,
.reports-group__error {
  padding: 12px 0;
  color: #a0a6a2;
  font-size: 11px;
  font-weight: 300;
}

.reports-group__error {
  color: #b42318;
}

.reports-empty {
  display: grid;
  gap: 6px;
  padding: 28px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  color: #6f7672;
  font-size: 12px;
  font-weight: 300;
  text-align: center;
}

.reports-empty a {
  color: #16795f;
}

@media (max-width: 700px) {
  .reports-view__head {
    align-items: flex-start;
    flex-direction: column;
  }

  .reports-record {
    grid-template-columns: auto minmax(0, 1fr) auto;
  }

  .reports-record__time {
    display: none;
  }
}
</style>
