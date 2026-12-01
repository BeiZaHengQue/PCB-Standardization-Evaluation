<script setup>
import { computed, ref } from 'vue'
import { fileUrl } from '../api/client.js'

const props = defineProps({
  src: { type: String, default: '' },
  bbox: { type: Object, default: null },
  alt: { type: String, default: '元件裁剪' },
})

const natural = ref({ width: 0, height: 0 })
const failed = ref(false)

const cropStyle = computed(() => {
  const bbox = props.bbox
  const { width: imageWidth, height: imageHeight } = natural.value
  if (!bbox || !imageWidth || !imageHeight) {
    return { width: '120px', height: '84px' }
  }

  const cropHeight = bbox.height * imageHeight
  if (!cropHeight) return { width: '120px', height: '84px' }
  const scale = 84 / cropHeight
  const displayWidth = Math.max(64, Math.min(170, bbox.width * imageWidth * scale))

  return {
    width: `${displayWidth}px`,
    height: '84px',
    '--crop-image-width': `${imageWidth * scale}px`,
    '--crop-image-height': `${imageHeight * scale}px`,
    '--crop-left': `${-bbox.x * imageWidth * scale}px`,
    '--crop-top': `${-bbox.y * imageHeight * scale}px`,
  }
})

function onLoad(event) {
  natural.value = {
    width: event.target.naturalWidth || 0,
    height: event.target.naturalHeight || 0,
  }
}
</script>

<template>
  <div class="review-crop" :style="cropStyle">
    <img
      v-if="src && !failed"
      class="review-crop__image"
      :src="fileUrl(src)"
      :alt="alt"
      @load="onLoad"
      @error="failed = true"
    />
    <span v-else class="review-crop__empty">无图</span>
  </div>
</template>

<style scoped>
.review-crop {
  position: relative;
  flex: none;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.04);
}

.review-crop__image {
  position: absolute;
  top: var(--crop-top, 0);
  left: var(--crop-left, 0);
  width: var(--crop-image-width, 120px);
  height: var(--crop-image-height, 84px);
  max-width: none;
  max-height: none;
  object-fit: fill;
  user-select: none;
}

.review-crop__empty {
  display: grid;
  width: 100%;
  height: 100%;
  place-items: center;
  color: #a0a6a2;
  font-size: 10px;
}
</style>
