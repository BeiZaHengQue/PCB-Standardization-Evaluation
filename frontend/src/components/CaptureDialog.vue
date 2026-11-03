<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { captureViewApi } from '../api/captureview_api.js'
import { fileUrl } from '../api/client.js'
import { formatDate } from '../utils/format.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  kitId: { type: String, default: '' },
  kitName: { type: String, default: '' },
  role: { type: String, default: 'detection' },
})

const emit = defineEmits(['close', 'uploaded'])

const session = ref(null)
const loading = ref(false)
const error = ref(null)
const revoking = ref(false)
let timer = null
let lastCount = 0

const roleLabel = computed(() => (props.role === 'standard' ? '标准图' : '待测图'))
const statusLabel = computed(
  () =>
    ({
      active: '等待手机上传',
      consumed: '已收到，本次上传完成',
      revoked: '二维码已作废',
      expired: '二维码已过期',
    })[session.value?.status] || '',
)

function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function startPolling() {
  stopPolling()
  timer = setInterval(async () => {
    if (!session.value?.token) return
    try {
      const payload = await captureViewApi.get(session.value.token)
      const next = payload?.data
      if (!next) return
      session.value = { ...session.value, ...next }
      if (next.upload_count > lastCount) {
        lastCount = next.upload_count
        emit('uploaded', { role: props.role, session: session.value })
      }
      if (next.status !== 'active') stopPolling()
    } catch (err) {
      error.value = err
      stopPolling()
    }
  }, 1500)
}

async function createSession() {
  stopPolling()
  session.value = null
  error.value = null
  lastCount = 0
  if (!props.kitId) {
    error.value = new Error('缺少套件')
    return
  }
  loading.value = true
  try {
    const payload = await captureViewApi.create(props.kitId, props.role)
    session.value = payload?.data || null
    lastCount = session.value?.upload_count || 0
    if (session.value?.status === 'active') startPolling()
  } catch (err) {
    error.value = err
  } finally {
    loading.value = false
  }
}

function close() {
  stopPolling()
  emit('close')
}

async function revoke() {
  if (!session.value?.token) return
  revoking.value = true
  try {
    await captureViewApi.revoke(session.value.token)
    stopPolling()
    session.value = { ...session.value, status: 'revoked' }
  } catch (err) {
    error.value = err
  } finally {
    revoking.value = false
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) createSession()
    else {
      stopPolling()
      session.value = null
    }
  },
  { immediate: true },
)

onBeforeUnmount(stopPolling)
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="capture-backdrop" @click.self="close">
      <div class="capture-dialog" role="dialog" aria-modal="true">
        <header class="capture-dialog__head">
          <div>
            <p class="capture-dialog__eyebrow">扫码直传</p>
            <h3 class="capture-dialog__title">
              {{ kitName || '当前套件' }} · {{ roleLabel }}
            </h3>
          </div>
          <button type="button" class="capture-dialog__close" @click="close">×</button>
        </header>

        <p v-if="loading" class="capture-dialog__hint">正在生成二维码…</p>
        <p v-else-if="error" class="capture-dialog__error">
          {{ error.message || error }}
          <button type="button" class="capture-link" @click="createSession">重试</button>
        </p>

        <template v-else-if="session">
          <div class="capture-dialog__qr">
            <img :src="fileUrl(session.qr_png_url)" alt="手机上传二维码" />
          </div>
          <p class="capture-dialog__hint">
            手机扫码后打开上传页；同一套件同用途请扫描同一个码。
          </p>
          <p class="capture-dialog__url">
            <a :href="session.url" target="_blank" rel="noopener">{{ session.url }}</a>
          </p>
          <p v-if="session.network" class="capture-dialog__network">
            当前网络：{{ session.network.ssid || '未知 Wi-Fi' }}（{{ session.network.ip }}）
          </p>

          <div class="capture-dialog__status">
            <span :class="`is-${session.status}`">{{ statusLabel }}</span>
            <span>已收到 {{ session.upload_count }} 张<template v-if="session.limit"> / {{ session.limit }}</template></span>
            <span>有效期至 {{ formatDate(session.expires_at) }}</span>
          </div>

          <div class="capture-dialog__actions">
            <button
              v-if="session.status === 'active'"
              type="button"
              class="capture-btn is-danger"
              :disabled="revoking"
              @click="revoke"
            >
              {{ revoking ? '作废中…' : '作废二维码' }}
            </button>
            <button type="button" class="capture-btn is-primary" @click="close">关闭</button>
          </div>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.capture-backdrop {
  position: fixed;
  inset: 0;
  z-index: 120;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(17, 20, 19, 0.4);
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}

.capture-dialog {
  width: min(440px, 100%);
  display: grid;
  gap: 12px;
  padding: 24px;
  border: 1px solid rgba(255, 255, 255, 0.7);
  border-radius: 18px;
  background: #fff;
  box-shadow: 0 30px 80px -40px rgba(0, 0, 0, 0.5);
}

.capture-dialog__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.capture-dialog__eyebrow {
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.capture-dialog__title {
  margin-top: 4px;
  color: #111413;
  font-size: 17px;
  font-weight: 400;
}

.capture-dialog__close {
  width: 28px;
  height: 28px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 50%;
  background: transparent;
  color: #5d6561;
  font-size: 16px;
  cursor: pointer;
}

.capture-dialog__qr {
  display: grid;
  place-items: center;
  padding: 10px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 14px;
  background: rgba(0, 0, 0, 0.02);
}

.capture-dialog__qr img {
  width: 220px;
  height: 220px;
  object-fit: contain;
}

.capture-dialog__hint {
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.7;
}

.capture-dialog__url {
  overflow-wrap: anywhere;
  color: #16795f;
  font-size: 11px;
}

.capture-dialog__url a {
  color: inherit;
}

.capture-dialog__network {
  color: #8a5a12;
  font-size: 11px;
  font-weight: 300;
}

.capture-dialog__status {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.capture-dialog__status .is-active {
  color: #16795f;
}

.capture-dialog__status .is-consumed {
  color: #16795f;
}

.capture-dialog__status .is-revoked,
.capture-dialog__status .is-expired {
  color: #b42318;
}

.capture-dialog__error {
  padding: 9px 12px;
  border-radius: 8px;
  background: rgba(180, 35, 24, 0.06);
  color: #b42318;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.7;
}

.capture-link {
  margin-left: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #b42318;
  font-size: 11px;
  text-decoration: underline;
  cursor: pointer;
}

.capture-dialog__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}

.capture-btn {
  height: 32px;
  padding: 0 14px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.capture-btn.is-primary {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.capture-btn.is-danger {
  border-color: rgba(180, 35, 24, 0.25);
  color: #b42318;
}

.capture-btn:disabled {
  opacity: 0.45;
  cursor: default;
}
</style>
