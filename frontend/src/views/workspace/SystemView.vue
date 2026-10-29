<script setup>
import { useSystem } from '../../composables/useSystem.js'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'

const { health, capabilities, loading, error, cards, checks, runtime, dependencies, load } =
  useSystem()
</script>

<template>
  <section class="system-view">
    <header class="system-view__head">
      <div>
        <p class="system-view__eyebrow">System</p>
        <h2 class="system-view__title">系统状态</h2>
        <p class="system-view__sub">数据来自后端真实探测；未就绪的模块不会被写成可用。</p>
      </div>
      <button type="button" class="system-view__refresh" :disabled="loading" @click="load">
        {{ loading ? '读取中…' : '刷新' }}
      </button>
    </header>

    <AsyncState :loading="loading" :error="error" @retry="load">
      <div class="system-view__grid">
        <article class="system-card">
          <p class="system-card__label">后端进程</p>
          <div class="system-card__row">
            <StatusBadge :status="health?.status" />
            <span class="system-card__muted">v{{ health?.app_version || '—' }}</span>
          </div>
          <p class="system-card__hint">
            离线模式：{{ capabilities?.offline_mode ? '是' : '否' }}
          </p>
        </article>

        <article v-for="card in cards" :key="card.key" class="system-card">
          <p class="system-card__label">{{ card.label }}</p>
          <div class="system-card__row">
            <StatusBadge :status="card.status" />
            <span v-if="card.device_count !== undefined" class="system-card__muted">
              设备数 {{ card.device_count }}
            </span>
          </div>
          <p v-if="card.message" class="system-card__hint">{{ card.message }}</p>
        </article>

        <article class="system-card">
          <p class="system-card__label">检查项</p>
          <ul class="system-card__list">
            <li v-for="check in checks" :key="check.key">
              <span>{{ check.label }}</span>
              <StatusBadge :status="check.status" />
            </li>
          </ul>
        </article>

        <article class="system-card">
          <p class="system-card__label">运行环境</p>
          <dl class="system-card__kv">
            <template v-for="row in runtime" :key="row.label">
              <dt>{{ row.label }}</dt>
              <dd>{{ row.value || '—' }}</dd>
            </template>
          </dl>
        </article>

        <article class="system-card system-card--wide">
          <div class="system-card__row system-card__row--between">
            <p class="system-card__label">依赖自检</p>
            <StatusBadge v-if="dependencies" :status="dependencies.status" />
          </div>
          <p class="system-card__muted">
            {{ dependencies?.requirements_file || 'backend/requirements.txt' }} ·
            已检查 {{ dependencies?.checked ?? 0 }} 项
          </p>
          <p v-if="dependencies?.message" class="system-card__hint">{{ dependencies.message }}</p>
          <ul v-if="dependencies?.issues?.length" class="system-card__issues">
            <li v-for="(issue, index) in dependencies.issues" :key="index">
              <code>{{ issue.package || issue.name || '未知包' }}</code>
              <span>{{ issue.code || issue.reason || '异常' }}</span>
              <span v-if="issue.expected || issue.required" class="system-card__muted">
                期望 {{ issue.expected || issue.required }}
              </span>
              <span v-if="issue.actual || issue.installed" class="system-card__muted">
                实际 {{ issue.actual || issue.installed }}
              </span>
            </li>
          </ul>
          <p v-else-if="dependencies?.status === 'ok'" class="system-card__hint">
            没有发现依赖问题。
          </p>
        </article>
      </div>
    </AsyncState>
  </section>
</template>

<style scoped>
.system-view {
  display: grid;
  gap: 28px;
}

.system-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.system-view__eyebrow {
  margin-bottom: 8px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.system-view__title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.system-view__sub {
  margin-top: 8px;
  color: #6f7672;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.system-view__refresh {
  flex: none;
  padding: 7px 18px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.6);
  color: #111413;
  font-size: 12px;
  cursor: pointer;
}

.system-view__refresh:hover:not(:disabled) {
  background: #fff;
}

.system-view__refresh:disabled {
  cursor: default;
  opacity: 0.6;
}

.system-view__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 16px;
}

.system-card {
  display: grid;
  align-content: start;
  gap: 10px;
  padding: 20px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.system-card--wide {
  grid-column: 1 / -1;
}

.system-card__label {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.2em;
  text-transform: uppercase;
}

.system-card__row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.system-card__row--between {
  justify-content: space-between;
}

.system-card__muted {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.system-card__hint {
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.7;
}

.system-card__list {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.system-card__list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: #333b38;
  font-size: 12px;
  font-weight: 300;
}

.system-card__kv {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 8px 12px;
  margin: 0;
  font-size: 12px;
  font-weight: 300;
}

.system-card__kv dt {
  color: #8a8f8c;
}

.system-card__kv dd {
  margin: 0;
  color: #333b38;
  overflow-wrap: anywhere;
}

.system-card__issues {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.system-card__issues li {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  color: #333b38;
  font-size: 12px;
  font-weight: 300;
}

.system-card__issues code {
  padding: 2px 7px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.05);
  color: #111413;
  font-family: Consolas, 'Courier New', monospace;
  font-size: 11px;
}

@media (max-width: 640px) {
  .system-view__grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .system-view__head {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
