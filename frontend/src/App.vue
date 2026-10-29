<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import AppSidebar from './components/AppSidebar.vue'

const route = useRoute()
const showSidebar = computed(() => route.meta.sidebar === true)
const sidebarHidden = ref(false)
const compactQuery = window.matchMedia('(max-width: 900px)')
let pointerFrame = 0

/** 屏幕左侧 30% 是唤出区，右侧 70% 自动收起侧栏。 */
const SIDEBAR_REVEAL_RATIO = 0.15

function handlePointerMove(event) {
  if (!showSidebar.value || compactQuery.matches) return
  // 侧栏一旦收起，鼠标左移不再自动展开；必须点击左侧中点的把手。
  if (sidebarHidden.value) return
  if (pointerFrame) cancelAnimationFrame(pointerFrame)
  pointerFrame = requestAnimationFrame(() => {
    pointerFrame = 0
    const nextHidden = event.clientX >= window.innerWidth * SIDEBAR_REVEAL_RATIO
    if (nextHidden !== sidebarHidden.value) sidebarHidden.value = nextHidden
  })
}

onMounted(() => {
  window.addEventListener('pointermove', handlePointerMove, { passive: true })
})

onBeforeUnmount(() => {
  window.removeEventListener('pointermove', handlePointerMove)
  if (pointerFrame) cancelAnimationFrame(pointerFrame)
})
</script>

<template>
  <div
    class="app-shell"
    :class="{ 'has-sidebar': showSidebar, 'is-sidebar-hidden': showSidebar && sidebarHidden }"
  >
    <button
      v-if="showSidebar && sidebarHidden"
      type="button"
      class="sidebar-handle"
      aria-label="展开侧栏"
      @click="sidebarHidden = false"
    >
      <span aria-hidden="true">›</span>
    </button>

    <Transition name="sidebar">
      <AppSidebar v-if="showSidebar" :hidden="sidebarHidden" />
    </Transition>

    <div class="app-main">
      <RouterView v-slot="{ Component }">
        <Transition name="page" mode="out-in">
          <component :is="Component" />
        </Transition>
      </RouterView>
    </div>
  </div>
</template>

<style scoped>
/* 全局底纹：白底 + 40px 黑色网格；有侧栏时切两列，无侧栏时单列。 */
.app-shell {
  --sidebar-width: 240px;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  min-height: 100svh;
  overflow-x: clip;
  background-color: #ffffff;
  background-image:
    linear-gradient(to right, rgba(0, 0, 0, 0.12) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(0, 0, 0, 0.12) 1px, transparent 1px);
  background-size: 40px 40px;
  transition: grid-template-columns 360ms cubic-bezier(0.4, 0, 0.2, 1);
}

.app-shell.has-sidebar {
  grid-template-columns: var(--sidebar-width) minmax(0, 1fr);
}

.app-shell.has-sidebar.is-sidebar-hidden {
  grid-template-columns: 0 minmax(0, 1fr);
}

.app-main {
  min-width: 0;
  display: grid;
  grid-template-rows: minmax(0, 1fr);
}

/* 侧栏收起后，屏幕左侧中点的展开把手。 */
.sidebar-handle {
  position: fixed;
  top: 50%;
  left: 0;
  z-index: 30;
  display: grid;
  place-items: center;
  width: 30px;
  height: 64px;
  padding: 0;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-left: 0;
  border-radius: 0 12px 12px 0;
  background: rgba(255, 255, 255, 0.86);
  color: #111413;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  transform: translateY(-50%);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  transition:
    background-color 160ms ease,
    width 160ms ease;
}

.sidebar-handle:hover {
  width: 34px;
  background: #fff;
}

@media (max-width: 900px) {
  .sidebar-handle {
    display: none;
  }
}

@media (max-width: 900px) {
  .app-shell,
  .app-shell.has-sidebar,
  .app-shell.has-sidebar.is-sidebar-hidden {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>

<!-- 顶层页面切换：所有路由共用，由 App.vue 统一管理。 -->
<style>
.page-enter-active {
  transition:
    opacity 520ms ease,
    transform 560ms cubic-bezier(0.22, 1, 0.36, 1);
}

.page-enter-from {
  opacity: 0;
  transform: translateY(44px);
}

.page-leave-active {
  transition: opacity 560ms ease;
}

.page-leave-to {
  opacity: 0;
}

/* 侧栏跟随页面一起淡入 / 淡出。 */
.app-sidebar.sidebar-enter-active,
.app-sidebar.sidebar-leave-active {
  transition:
    opacity 420ms ease,
    transform 360ms cubic-bezier(0.4, 0, 0.2, 1);
}

.app-sidebar.sidebar-enter-from,
.app-sidebar.sidebar-leave-to {
  opacity: 0;
}

.app-sidebar.sidebar-enter-active {
  transition-delay: 120ms;
}
</style>
