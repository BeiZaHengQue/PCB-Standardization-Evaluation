<script setup>
import { computed } from 'vue'

const props = defineProps({
  status: { type: String, default: '' },
  label: { type: String, default: '' },
  /** 需要覆盖自动配色时传 success / warning / danger / neutral。 */
  tone: { type: String, default: '' },
})

const TONE = {
  available: 'success',
  ok: 'success',
  succeeded: 'success',
  pass: 'success',
  ready: 'success',
  confirmed: 'success',
  not_ready: 'warning',
  queued: 'warning',
  running: 'warning',
  candidate: 'warning',
  needs_review: 'warning',
  shifted: 'warning',
  annotating: 'warning',
  failed: 'danger',
  error: 'danger',
  changed: 'danger',
  rejected: 'danger',
  mismatch: 'danger',
  disabled: 'neutral',
  archived: 'neutral',
  draft: 'neutral',
  cancelled: 'neutral',
  unavailable: 'neutral',
  unknown: 'neutral',
}

const LABEL = {
  available: '可用',
  not_ready: '未就绪',
  failed: '异常',
  disabled: '已停用',
  ok: '正常',
  mismatch: '不一致',
  unavailable: '不可用',
  draft: '草稿',
  annotating: '标注中',
  ready: '已发布',
  archived: '已归档',
  queued: '排队中',
  running: '运行中',
  succeeded: '已完成',
  cancelled: '已取消',
  pass: '通过',
  shifted: '位移',
  changed: '变化',
  unknown: '未知',
  candidate: '候选',
  confirmed: '已确认',
  needs_review: '待复核',
  rejected: '已拒绝',
}

const resolvedTone = computed(() => props.tone || TONE[props.status] || 'neutral')
const resolvedLabel = computed(() => props.label || LABEL[props.status] || props.status || '未知')
</script>

<template>
  <span class="status-badge" :class="`status-badge--${resolvedTone}`">
    <span class="status-badge__dot" aria-hidden="true"></span>
    {{ resolvedLabel }}
  </span>
</template>

<style scoped>
.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border: 1px solid transparent;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 400;
  letter-spacing: 0.06em;
  white-space: nowrap;
}

.status-badge__dot {
  width: 5px;
  height: 5px;
  flex: none;
  border-radius: 50%;
  background: currentColor;
}

.status-badge--success {
  background: rgba(22, 121, 95, 0.08);
  border-color: rgba(22, 121, 95, 0.22);
  color: #16795f;
}

.status-badge--warning {
  background: rgba(180, 83, 9, 0.08);
  border-color: rgba(180, 83, 9, 0.22);
  color: #b45309;
}

.status-badge--danger {
  background: rgba(180, 35, 24, 0.08);
  border-color: rgba(180, 35, 24, 0.22);
  color: #b42318;
}

.status-badge--neutral {
  background: rgba(0, 0, 0, 0.04);
  border-color: rgba(0, 0, 0, 0.1);
  color: #6f7672;
}
</style>
