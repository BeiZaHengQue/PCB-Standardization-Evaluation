<script setup>
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { fileUrl } from '../api/client.js'
import { useComputerCamera } from '../composables/useComputerCamera.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  kitId: { type: String, default: '' },
  kitName: { type: String, default: '' },
  role: { type: String, default: 'detection' },
})

const emit = defineEmits(['close', 'imported'])

const kitId = computed(() => props.kitId)
const role = computed(() => props.role)

const {
  devices,
  selectedIndex,
  session,
  previewSrc,
  capture,
  loadingDevices,
  opening,
  capturing,
  importing,
  error,
  notice,
  humanError,
  loadDevices,
  openSession,
  capturePhoto,
  discardCapture,
  importCapture,
  closeSession,
} = useComputerCamera({ kitId, role })

const roleLabel = computed(() => (props.role === 'standard' ? '标准图' : '待测图'))
const busy = computed(
  () => loadingDevices.value || opening.value || capturing.value || importing.value,
)

function deviceLabel(device) {
  return device.name || `摄像头 ${device.index}`
}

async function confirmImport() {
  const data = await importCapture()
  if (!data) return
  emit('imported', { role: props.role, data })
  emit('close')
}

async function close() {
  if (importing.value) return
  await closeSession()
  emit('close')
}

async function discard() {
  await discardCapture()
}

function onKeydown(event) {
  if (!props.open) return
  if (event.key === 'Escape') {
    event.preventDefault()
    close()
    return
  }
  if (event.key === 'Enter') {
    event.preventDefault()
    if (capture.value) confirmImport()
    else if (session.value) capturePhoto()
    return
  }
  if ((event.key === 'Delete' || event.key === 'Backspace') && capture.value) {
    event.preventDefault()
    discard()
  }
}

watch(
  () => props.open,
  async (open) => {
    if (open) {
      await loadDevices()
    } else {
      await closeSession()
    }
  },
  { immediate: true },
)

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="camera-backdrop" @click.self="close">
      <section class="camera-dialog" role="dialog" aria-modal="true" aria-label="电脑摄像头拍照">
        <header class="camera-dialog__head">
          <div>
            <p class="camera-dialog__kicker">COMPUTER CAMERA</p>
            <h2 class="camera-dialog__title">电脑摄像头</h2>
            <p class="camera-dialog__sub">
              {{ kitName || '当前套件' }} · {{ roleLabel }}
            </p>
          </div>
          <button type="button" class="camera-dialog__close" @click="close">关闭</button>
        </header>

        <div v-if="!session" class="camera-picker">
          <p class="camera-picker__hint">
            选择一个摄像头，打开后按 Enter 拍照，Esc 退出。
          </p>
          <div class="camera-picker__row">
            <select v-model="selectedIndex" :disabled="loadingDevices || !devices.length">
              <option v-if="!devices.length" :value="null">没有可用摄像头</option>
              <option v-for="device in devices" :key="device.index" :value="device.index">
                {{ deviceLabel(device) }}
              </option>
            </select>
            <button
              type="button"
              class="camera-btn is-primary"
              :disabled="busy || selectedIndex === null"
              @click="openSession"
            >
              {{ opening ? '打开中…' : '打开摄像头' }}
            </button>
          </div>
          <button type="button" class="camera-link" :disabled="loadingDevices" @click="loadDevices">
            刷新设备
          </button>
        </div>

        <div v-else class="camera-stage">
          <img
            v-if="capture"
            class="camera-stage__image"
            :src="fileUrl(capture.image.relative_url)"
            :alt="`${roleLabel}拍照预览`"
          />
          <img
            v-else-if="previewSrc"
            class="camera-stage__image"
            :src="previewSrc"
            alt="摄像头实时预览"
          />
          <div v-else class="camera-stage__empty">正在读取摄像头画面…</div>

          <div class="camera-stage__status">
            <span class="camera-stage__dot" :class="{ 'is-captured': capture }"></span>
            {{ capture ? '照片已定格，确认后导入' : '实时预览' }}
          </div>
        </div>

        <div class="camera-dialog__actions">
          <template v-if="capture">
            <button type="button" class="camera-btn" :disabled="busy" @click="discard">
              丢弃重拍
            </button>
            <button
              type="button"
              class="camera-btn is-primary"
              :disabled="busy"
              @click="confirmImport"
            >
              {{ importing ? '导入中…' : '确认导入' }}
            </button>
          </template>
          <button
            v-else
            type="button"
            class="camera-btn is-primary"
            :disabled="busy || !session"
            @click="capturePhoto"
          >
            {{ capturing ? '拍照中…' : '拍照' }}
          </button>
          <button type="button" class="camera-btn" :disabled="busy" @click="close">取消</button>
        </div>

        <p v-if="error" class="camera-dialog__message is-error">
          {{ humanError(error) }}
        </p>
        <p v-if="notice" class="camera-dialog__message is-success">{{ notice }}</p>
        <p class="camera-dialog__keys">
          Enter 拍照 / 确认　Delete 丢弃　Esc 退出
        </p>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.camera-backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(10, 14, 12, 0.62);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}

.camera-dialog {
  display: grid;
  width: min(860px, 100%);
  max-height: calc(100svh - 48px);
  gap: 14px;
  padding: 20px;
  overflow-y: auto;
  border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 18px;
  background: #f7f8f6;
  box-shadow: 0 24px 80px rgba(0, 0, 0, 0.28);
}

.camera-dialog__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 18px;
}

.camera-dialog__kicker {
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
  letter-spacing: 0.2em;
}

.camera-dialog__title {
  margin-top: 4px;
  color: #111413;
  font-size: 22px;
  font-weight: 300;
  letter-spacing: 0.08em;
}

.camera-dialog__sub {
  margin-top: 3px;
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.camera-dialog__close {
  padding: 6px 12px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 11px;
  cursor: pointer;
}

.camera-picker {
  display: grid;
  gap: 12px;
  padding: 22px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: #fff;
}

.camera-picker__hint {
  color: #8a8f8c;
  font-size: 12px;
  font-weight: 300;
}

.camera-picker__row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.camera-picker select {
  min-width: 220px;
  height: 38px;
  padding: 0 12px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 10px;
  background: #fff;
  color: #111413;
  font-size: 12px;
}

.camera-link {
  justify-self: start;
  padding: 0;
  border: 0;
  background: transparent;
  color: #16795f;
  font-size: 11px;
  cursor: pointer;
}

.camera-stage {
  position: relative;
  display: grid;
  min-height: 320px;
  overflow: hidden;
  place-items: center;
  border-radius: 14px;
  background: #111413;
}

.camera-stage__image {
  display: block;
  width: 100%;
  max-height: 56svh;
  object-fit: contain;
}

.camera-stage__empty {
  color: #c4c9c6;
  font-size: 12px;
}

.camera-stage__status {
  position: absolute;
  top: 12px;
  left: 12px;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 9px;
  border-radius: 999px;
  background: rgba(17, 20, 19, 0.72);
  color: #fff;
  font-size: 10px;
}

.camera-stage__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #e5483f;
}

.camera-stage__dot.is-captured {
  background: #f5b942;
}

.camera-dialog__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.camera-btn {
  min-height: 38px;
  padding: 0 16px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  background: transparent;
  color: #333b38;
  font-size: 12px;
  cursor: pointer;
}

.camera-btn.is-primary {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.camera-btn:disabled,
.camera-link:disabled,
.camera-dialog__close:disabled {
  opacity: 0.45;
  cursor: default;
}

.camera-dialog__message {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
}

.camera-dialog__message.is-error {
  color: #b42318;
}

.camera-dialog__message.is-success {
  color: #16795f;
}

.camera-dialog__keys {
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
  text-align: right;
}

@media (max-width: 640px) {
  .camera-backdrop {
    padding: 0;
  }

  .camera-dialog {
    width: 100%;
    max-height: 100svh;
    min-height: 100svh;
    border-radius: 0;
    padding: 16px;
  }

  .camera-picker__row {
    align-items: stretch;
    flex-direction: column;
  }

  .camera-picker select {
    width: 100%;
  }

  .camera-stage {
    min-height: 240px;
  }
}
</style>
