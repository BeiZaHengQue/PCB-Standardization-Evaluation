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
  min-height: 100svh;
  display: grid;
  place-items: center;
  padding: 48px 24px;
  /* 背景由 App.vue 的 app-shell 统一提供。 */
}

.home-view__content {
  display: grid;
  justify-items: center;
  gap: 64px;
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
