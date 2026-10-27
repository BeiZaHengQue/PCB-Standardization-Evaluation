<script setup>
import { useRouter } from 'vue-router'
import BaseButton from '../components/BaseButton.vue'

const router = useRouter()

function startDetection() {
  router.push({ name: 'workspace' })
}
</script>

<template>
  <main class="home-view">
    <div class="home-view__content">
      <h1 class="home-view__title">目利工坊</h1>
      <BaseButton class="home-view__action" variant="ghost" @click="startDetection">
        开始检测
      </BaseButton>
    </div>
  </main>
</template>

<style scoped>
.home-view {
  position: relative;
  isolation: isolate;
  min-height: 100svh;
  display: grid;
  place-items: center;
  padding: 48px 24px;
  /* 常驻背景由 App.vue 的 app-shell 提供，这里只放切换用的线条层。 */
}

.home-view__content {
  position: relative;
  z-index: 1;
  display: grid;
  justify-items: center;
  gap: 64px;
}

/* 只在离场时出现的线条层：40px 网格放大、发散、淡出。 */
.home-view::before {
  content: '';
  position: absolute;
  inset: -40px;
  z-index: 0;
  opacity: 0;
  pointer-events: none;
  background-image:
    linear-gradient(to right, rgba(0, 0, 0, 0.18) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(0, 0, 0, 0.18) 1px, transparent 1px);
  background-size: 40px 40px;
}

.home-view.page-leave-active {
  transition: opacity 560ms ease;
}

.home-view.page-leave-active::before {
  animation: home-grid-out 520ms ease forwards;
}

.home-view.page-leave-active .home-view__content {
  opacity: 0;
  transform: translateY(-24px);
  transition:
    opacity 380ms ease,
    transform 520ms cubic-bezier(0.4, 0, 0.2, 1);
}

@keyframes home-grid-out {
  0% {
    opacity: 0;
    transform: scale(1);
  }
  25% {
    opacity: 1;
  }
  100% {
    opacity: 0;
    transform: scale(1.18);
  }
}

.home-view__title {
  margin: 0;
  color: #111413;
  font-family:
    'Segoe UI Light',
    'Segoe UI',
    'Microsoft YaHei Light',
    'Microsoft YaHei',
    'PingFang SC',
    'Hiragino Sans GB',
    sans-serif;
  font-size: clamp(44px, 10vw, 96px);
  font-weight: 200;
  letter-spacing: 0.14em;
  line-height: 1.08;
  text-align: center;
}

.home-view__action {
  font-family:
    'Segoe UI Light',
    'Segoe UI',
    'Microsoft YaHei Light',
    'Microsoft YaHei',
    'PingFang SC',
    'Hiragino Sans GB',
    sans-serif;
  font-size: 13px;
  font-weight: 200;
  letter-spacing: 0.32em;
  color: #8a8f8c;
}

.home-view__action:hover {
  color: #111413;
}

@media (max-width: 640px) {
  .home-view {
    padding: 24px 16px;
  }

  .home-view__content {
    gap: 48px;
  }
}
</style>
