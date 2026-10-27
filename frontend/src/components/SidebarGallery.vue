<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  GALLERY_FLIP_DURATION,
  GALLERY_INTERVAL,
  galleryImageAt,
  galleryImages,
  nextGalleryIndex,
} from '../utils/workspace.js'

const props = defineProps({
  /** 默认使用 assets/img 自动收集的图片池；传数组即可复用成别的图库。 */
  images: { type: Array, default: () => galleryImages },
  interval: { type: Number, default: GALLERY_INTERVAL },
  flipDuration: { type: Number, default: GALLERY_FLIP_DURATION },
})

const galleryIndex = ref(0)
const flipPhase = ref('idle')
const galleryImage = computed(() => galleryImageAt(galleryIndex.value, props.images))

let cycleTimer = null
let flipTimer = null
let settleTimer = null
let flipFrame = 0

function clearGalleryTimers() {
  if (cycleTimer) clearTimeout(cycleTimer)
  if (flipTimer) clearTimeout(flipTimer)
  if (settleTimer) clearTimeout(settleTimer)
  if (flipFrame) cancelAnimationFrame(flipFrame)
  cycleTimer = null
  flipTimer = null
  settleTimer = null
  flipFrame = 0
}

/**
 * 展示 interval → 翻出 flipDuration → 换图 → 翻入 flipDuration → 重新计时。
 * 换图发生在 rotateY(90deg)、图片几乎不可见的瞬间，看不见硬切。
 */
function startGalleryCycle() {
  clearGalleryTimers()
  if (!galleryImage.value) return

  cycleTimer = setTimeout(() => {
    flipPhase.value = 'out'
    flipTimer = setTimeout(() => {
      galleryIndex.value = nextGalleryIndex(galleryIndex.value, props.images)
      flipPhase.value = 'in'
      // 先让浏览器把 -90deg 画出来，再恢复 0deg，避免两次过渡被合并。
      flipFrame = requestAnimationFrame(() => {
        flipFrame = requestAnimationFrame(() => {
          flipPhase.value = 'idle'
          settleTimer = setTimeout(startGalleryCycle, props.flipDuration)
        })
      })
    }, props.flipDuration)
  }, props.interval)
}

onMounted(startGalleryCycle)
onBeforeUnmount(clearGalleryTimers)
</script>

<template>
  <div class="sidebar-gallery">
    <div
      v-if="galleryImage"
      class="sidebar-gallery__image"
      :class="{ 'is-flip-out': flipPhase === 'out', 'is-flip-in': flipPhase === 'in' }"
      :style="{ backgroundImage: `url(${galleryImage.url})` }"
      role="img"
      :aria-label="galleryImage.name"
    ></div>
    <p v-else class="sidebar-gallery__empty">暂无图片</p>
  </div>
</template>

<style scoped>
/* 200×200 图框：图片按原始尺寸居中，翻转阶段由 class 驱动，单程 0.3s。 */
.sidebar-gallery {
  position: relative;
  justify-self: center;
  width: 200px;
  height: 200px;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 14px;
  background: rgba(0, 0, 0, 0.04);
  perspective: 600px;
}

.sidebar-gallery__image {
  position: absolute;
  inset: -10px;
  background-position: center;
  background-size: auto;
  background-repeat: no-repeat;
  transform: rotateY(0deg);
  backface-visibility: hidden;
  transition: transform 300ms ease;
  will-change: transform;
}

.sidebar-gallery__image.is-flip-out {
  transform: rotateY(90deg);
  transition-timing-function: ease-in;
}

.sidebar-gallery__image.is-flip-in {
  transform: rotateY(-90deg);
  transition: none;
}

.sidebar-gallery__empty {
  display: grid;
  place-items: center;
  height: 100%;
  color: #a0a6a2;
  font-size: 12px;
  letter-spacing: 0.1em;
}
</style>
