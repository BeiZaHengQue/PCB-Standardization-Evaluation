<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, default: '确认操作' },
  message: { type: String, default: '' },
  confirmText: { type: String, default: '确认' },
  cancelText: { type: String, default: '取消' },
  /** 打开后需要等待的毫秒数，用于高风险删除。 */
  cooldownMs: { type: Number, default: 0 },
  danger: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
})

const emit = defineEmits(['confirm', 'cancel'])

const remaining = ref(0)
let timer = null

function clearTimer() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function startCooldown() {
  clearTimer()
  const seconds = Math.ceil(props.cooldownMs / 1000)
  remaining.value = seconds > 0 ? seconds : 0
  if (!remaining.value) return
  timer = setInterval(() => {
    remaining.value -= 1
    if (remaining.value <= 0) clearTimer()
  }, 1000)
}

watch(
  () => props.open,
  (open) => {
    if (open) startCooldown()
    else {
      clearTimer()
      remaining.value = 0
    }
  },
  { immediate: true },
)

const canConfirm = computed(() => remaining.value <= 0 && !props.busy)
const confirmLabel = computed(() =>
  remaining.value > 0 ? `${props.confirmText}（${remaining.value}s）` : props.confirmText,
)

function confirm() {
  if (canConfirm.value) emit('confirm')
}

function cancel() {
  if (!props.busy) emit('cancel')
}

onBeforeUnmount(clearTimer)
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="confirm-backdrop" @click.self="cancel">
      <div class="confirm-dialog" role="dialog" aria-modal="true" :aria-label="title">
        <h3 class="confirm-dialog__title">{{ title }}</h3>
        <p v-if="message" class="confirm-dialog__message">{{ message }}</p>
        <p v-if="cooldownMs > 0 && remaining > 0" class="confirm-dialog__hint">
          为防止误删，请等待 {{ remaining }} 秒后再确认。
        </p>
        <slot />
        <div class="confirm-dialog__actions">
          <button
            type="button"
            class="confirm-dialog__cancel"
            :disabled="busy"
            @click="cancel"
          >
            {{ cancelText }}
          </button>
          <button
            type="button"
            class="confirm-dialog__confirm"
            :class="{ 'is-danger': danger }"
            :disabled="!canConfirm"
            @click="confirm"
          >
            {{ busy ? '处理中…' : confirmLabel }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.confirm-backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(17, 20, 19, 0.32);
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}

.confirm-dialog {
  width: min(460px, 100%);
  display: grid;
  gap: 14px;
  padding: 26px;
  border: 1px solid rgba(255, 255, 255, 0.7);
  border-radius: 18px;
  background: #ffffff;
  box-shadow: 0 30px 80px -40px rgba(0, 0, 0, 0.5);
}

.confirm-dialog__title {
  color: #111413;
  font-size: 17px;
  font-weight: 400;
  letter-spacing: 0.06em;
}

.confirm-dialog__message {
  color: #5d6561;
  font-size: 13px;
  font-weight: 300;
  line-height: 1.8;
}

.confirm-dialog__hint {
  color: #b45309;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.confirm-dialog__actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 4px;
}

.confirm-dialog__cancel {
  padding: 8px 18px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.confirm-dialog__cancel:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.confirm-dialog__confirm {
  padding: 8px 20px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

.confirm-dialog__confirm.is-danger {
  background: #b42318;
}

.confirm-dialog__confirm:hover:not(:disabled) {
  filter: brightness(0.92);
}

.confirm-dialog__confirm:disabled,
.confirm-dialog__cancel:disabled {
  opacity: 0.45;
  cursor: default;
}
</style>
