<script setup>
defineProps({
  loading: { type: Boolean, default: false },
  error: { type: [Object, String], default: null },
  empty: { type: Boolean, default: false },
  emptyText: { type: String, default: '暂无数据' },
})

defineEmits(['retry'])
</script>

<template>
  <div v-if="loading" class="async-state">
    <span class="async-state__spinner" aria-hidden="true"></span>
    <p>正在读取后端数据…</p>
  </div>

  <div v-else-if="error" class="async-state async-state--error">
    <p class="async-state__title">
      {{ typeof error === 'string' ? error : error.message || '请求失败' }}
    </p>
    <p v-if="typeof error === 'object' && (error.code || error.requestId)" class="async-state__meta">
      <template v-if="error.code">错误码：{{ error.code }}</template>
      <template v-if="error.requestId"> · request_id：{{ error.requestId }}</template>
    </p>
    <button type="button" class="async-state__retry" @click="$emit('retry')">重试</button>
  </div>

  <div v-else-if="empty" class="async-state">
    <p>{{ emptyText }}</p>
  </div>

  <slot v-else />
</template>

<style scoped>
.async-state {
  display: grid;
  justify-items: center;
  gap: 10px;
  padding: 48px 24px;
  color: #6f7672;
  font-size: 13px;
  font-weight: 300;
  text-align: center;
}

.async-state__spinner {
  width: 18px;
  height: 18px;
  border: 2px solid rgba(0, 0, 0, 0.12);
  border-top-color: #16795f;
  border-radius: 50%;
  animation: async-spin 800ms linear infinite;
}

.async-state--error {
  color: #b42318;
}

.async-state__title {
  color: #111413;
  font-size: 14px;
}

.async-state__meta {
  color: #8a8f8c;
  font-size: 11px;
  letter-spacing: 0.04em;
}

.async-state__retry {
  margin-top: 6px;
  padding: 6px 16px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  background: transparent;
  color: #111413;
  font-size: 12px;
  cursor: pointer;
}

.async-state__retry:hover {
  background: rgba(0, 0, 0, 0.04);
}

@keyframes async-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
