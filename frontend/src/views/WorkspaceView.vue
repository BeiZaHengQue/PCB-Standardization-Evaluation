<script setup>
import { computed } from 'vue'
import { RouterView, useRoute } from 'vue-router'

const route = useRoute()
const pageTitle = computed(() => route.meta.title || '概览')
</script>

<template>
  <section class="workspace">
    <header class="workspace__topbar">
      <div>
        <p class="workspace__eyebrow">工作台</p>
        <h1 class="workspace__title">{{ pageTitle }}</h1>
      </div>
      <span class="workspace__badge">工作台</span>
    </header>

    <div class="workspace__content">
      <RouterView v-slot="{ Component }">
        <KeepAlive include="DetectionView">
          <component :is="Component" />
        </KeepAlive>
      </RouterView>
    </div>
  </section>
</template>

<style scoped>
.workspace {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-height: 100svh;
}

.workspace__topbar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  padding: 40px 48px 22px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.06);
}

.workspace__eyebrow {
  margin-bottom: 8px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.workspace__title {
  color: #111413;
  font-size: 28px;
  font-weight: 200;
  letter-spacing: 0.08em;
  line-height: 1.1;
}

.workspace__badge {
  padding: 5px 11px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 999px;
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.14em;
  white-space: nowrap;
}

.workspace__content {
  display: grid;
  align-content: start;
  padding: 48px;
}

@media (max-width: 900px) {
  .workspace__topbar,
  .workspace__content {
    padding-right: 24px;
    padding-left: 24px;
  }

  .workspace__topbar {
    padding-top: 28px;
  }

  .workspace__content {
    padding-top: 28px;
  }
}
</style>
