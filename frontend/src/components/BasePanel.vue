<script setup>
defineProps({
  /** 内边距档位：lg 适合首屏大容器，md / sm 适合内容区块，none 交给使用方控制。 */
  padding: { type: String, default: 'lg' },
  /** surface 是实心白卡，glass 是透明磨砂玻璃。 */
  variant: { type: String, default: 'surface' },
})
</script>

<template>
  <section class="base-panel" :class="[`base-panel--${padding}`, `base-panel--${variant}`]">
    <slot />
  </section>
</template>

<style scoped>
.base-panel {
  border-radius: var(--radius-lg, 32px);
}

.base-panel--surface {
  background: var(--surface, #ffffff);
  border: 1px solid rgba(13, 43, 35, 0.07);
  box-shadow:
    0 1px 2px rgba(13, 43, 35, 0.04),
    0 28px 70px -36px rgba(13, 43, 35, 0.32);
}

/* 透明磨砂玻璃：半透明白 + 背景模糊，让背后的网格线变成柔和的纹理。 */
.base-panel--glass {
  background: linear-gradient(135deg, rgba(255, 255, 255, 0.72), rgba(255, 255, 255, 0.38));
  border: 1px solid rgba(255, 255, 255, 0.8);
  box-shadow:
    0 32px 80px -44px rgba(13, 43, 35, 0.45),
    0 2px 10px rgba(13, 43, 35, 0.05),
    inset 0 1px 0 rgba(255, 255, 255, 0.9);
  backdrop-filter: blur(20px) saturate(130%);
  -webkit-backdrop-filter: blur(20px) saturate(130%);
}

@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .base-panel--glass {
    background: rgba(255, 255, 255, 0.92);
  }
}

.base-panel--lg {
  padding: 80px 64px;
}

.base-panel--md {
  padding: 32px;
}

.base-panel--sm {
  padding: 20px 24px;
}

.base-panel--none {
  padding: 0;
}

@media (max-width: 640px) {
  .base-panel--lg {
    padding: 52px 28px;
  }

  .base-panel--md {
    padding: 24px;
  }
}
</style>
