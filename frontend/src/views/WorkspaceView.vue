<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { workspaceNavGroups } from '../utils/workspace.js'
import SidebarGallery from '../components/SidebarGallery.vue'

const navGroups = workspaceNavGroups

const activeNav = ref('overview')
const activeLabel = computed(() => {
  for (const group of navGroups) {
    const found = group.items.find((item) => item.key === activeNav.value)
    if (found) return found.label
  }
  return '概览'
})

const sidebarHidden = ref(false)
const compactQuery = window.matchMedia('(max-width: 900px)')
let pointerFrame = 0

function handlePointerMove(event) {
  if (compactQuery.matches) return
  if (pointerFrame) cancelAnimationFrame(pointerFrame)
  pointerFrame = requestAnimationFrame(() => {
    pointerFrame = 0
    const nextHidden = event.clientX >= window.innerWidth / 2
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
  <div class="workspace" :class="{ 'is-sidebar-hidden': sidebarHidden }">
    <aside class="workspace__sidebar" :aria-hidden="sidebarHidden">
      <div class="workspace__brand">
        <span class="workspace__brand-mark" aria-hidden="true"></span>
        <div class="workspace__brand-copy">
          <p class="workspace__brand-name">目利工坊</p>
          <p class="workspace__brand-sub">Standardization Evaluation</p>
        </div>
      </div>

      <div class="workspace__nav-scroll">
        <nav class="workspace__nav" aria-label="主导航">
          <div v-for="group in navGroups" :key="group.label" class="workspace__nav-group">
            <p class="workspace__nav-label">{{ group.label }}</p>
            <button
              v-for="item in group.items"
              :key="item.key"
              type="button"
              class="workspace__nav-item"
              :class="{ 'is-active': activeNav === item.key }"
              @click="activeNav = item.key"
            >
              <span class="workspace__nav-dot" aria-hidden="true"></span>
              <span>{{ item.label }}</span>
            </button>
          </div>
        </nav>
      </div>

      <SidebarGallery />

      <div class="workspace__sidebar-footer">
        <span class="workspace__status-dot" aria-hidden="true"></span>
        <span>后端未连接</span>
      </div>
    </aside>

    <section class="workspace__main">
      <header class="workspace__topbar">
        <div>
          <p class="workspace__eyebrow">工作台</p>
          <h1 class="workspace__title">{{ activeLabel }}</h1>
        </div>
        <span class="workspace__badge">框架预览</span>
      </header>

      <div class="workspace__content">
        <section class="workspace__placeholder">
          <p class="workspace__placeholder-kicker">Hello World</p>
          <h2 class="workspace__placeholder-title">页面内容待接入</h2>
          <p class="workspace__placeholder-text">
            左侧栏框架已经就位，点击导航只切换高亮。后续把套件库、未分配池、标注任务和检测报告挂到这里。
          </p>
        </section>
      </div>
    </section>
  </div>
</template>

<style scoped>
.workspace {
  /* 侧栏宽度只在这里定义一次，列宽和侧栏自身宽度共用。 */
  --sidebar-width: 240px;
  display: grid;
  grid-template-columns: var(--sidebar-width) minmax(0, 1fr);
  min-height: 100svh;
  overflow-x: clip;
  transition: grid-template-columns 360ms cubic-bezier(0.4, 0, 0.2, 1);
}

.workspace.is-sidebar-hidden {
  grid-template-columns: 0 minmax(0, 1fr);
}

/* 路由切换：从下往上淡入。 */
.workspace.page-enter-active {
  transition:
    opacity 520ms ease,
    transform 560ms cubic-bezier(0.22, 1, 0.36, 1);
}

.workspace.page-enter-from {
  opacity: 0;
  transform: translateY(44px);
}

.workspace.page-leave-active {
  transition: opacity 300ms ease;
}

.workspace.page-leave-to {
  opacity: 0;
}

/* 侧栏：半透明白，让 App 的网格底纹隐约透出来。 */
.workspace__sidebar {
  position: sticky;
  top: 0;
  width: var(--sidebar-width);
  min-width: var(--sidebar-width);
  height: 100svh;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto auto;
  gap: 20px;
  padding: 32px 18px 24px;
  overflow: hidden;
  border-right: 1px solid rgba(0, 0, 0, 0.08);
  background: rgba(255, 255, 255, 0.62);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
  transition:
    transform 360ms cubic-bezier(0.4, 0, 0.2, 1),
    opacity 220ms ease;
  will-change: transform, opacity;
}

.workspace.is-sidebar-hidden .workspace__sidebar {
  transform: translateX(-100%);
  opacity: 0;
  pointer-events: none;
}

.workspace__brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 8px;
}

.workspace__brand-mark {
  position: relative;
  width: 26px;
  height: 26px;
  flex: none;
  border: 1px solid #111413;
  border-radius: 50%;
}

.workspace__brand-mark::after {
  content: '';
  position: absolute;
  inset: 8px;
  border-radius: 50%;
  background: #111413;
}

.workspace__brand-copy {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.workspace__brand-name {
  color: #111413;
  font-size: 14px;
  font-weight: 300;
  letter-spacing: 0.12em;
  white-space: nowrap;
}

.workspace__brand-sub {
  color: #a0a6a2;
  font-size: 8px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  white-space: nowrap;
}

/* 选项滚动容器：选项过长时只在这里滚，不挤压下方 200×200 图片容器。 */
.workspace__nav-scroll {
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 4px;
  scrollbar-width: thin;
  scrollbar-color: rgba(0, 0, 0, 0.32) transparent;
}

.workspace__nav-scroll::-webkit-scrollbar {
  width: 4px;
}

.workspace__nav-scroll::-webkit-scrollbar-track {
  background: transparent;
}

.workspace__nav-scroll::-webkit-scrollbar-thumb {
  background: rgba(0, 0, 0, 0.32);
  border-radius: 999px;
}

.workspace__nav-scroll::-webkit-scrollbar-thumb:hover {
  background: rgba(0, 0, 0, 0.5);
}

.workspace__nav {
  display: grid;
  align-content: start;
  gap: 4px;
}

.workspace__nav-group {
  display: grid;
  gap: 2px;
}

.workspace__nav-label {
  margin: 16px 0 6px;
  padding: 0 10px;
  color: #a6aca8;
  font-size: 9px;
  font-weight: 400;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.workspace__nav-group:first-child .workspace__nav-label {
  margin-top: 0;
}

.workspace__nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #5d6561;
  font-family: inherit;
  font-size: 13px;
  font-weight: 300;
  letter-spacing: 0.08em;
  text-align: left;
  cursor: pointer;
  transition:
    background-color 140ms ease,
    color 140ms ease;
}

.workspace__nav-item:hover {
  background: rgba(0, 0, 0, 0.035);
  color: #111413;
}

.workspace__nav-item.is-active {
  background: rgba(17, 20, 19, 0.06);
  color: #111413;
}

.workspace__nav-dot {
  width: 5px;
  height: 5px;
  flex: none;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.3;
}

.workspace__nav-item.is-active .workspace__nav-dot {
  opacity: 1;
}

.workspace__sidebar-footer {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  color: #8a8f8c;
  font-size: 11px;
  letter-spacing: 0.06em;
}

.workspace__status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #c4c9c6;
}

/* 主区：顶栏 + 内容两行，内容区自己滚动。 */
.workspace__main {
  display: grid;
  grid-template-rows: auto 1fr;
  min-width: 0;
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

.workspace__placeholder {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 72px 40px;
  border: 1px dashed rgba(0, 0, 0, 0.14);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.45);
  text-align: center;
}

.workspace__placeholder-kicker {
  color: #a0a6a2;
  font-size: 10px;
  letter-spacing: 0.3em;
  text-transform: uppercase;
}

.workspace__placeholder-title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
}

.workspace__placeholder-text {
  max-width: 520px;
  color: #6f7672;
  font-size: 13px;
  font-weight: 300;
  line-height: 1.8;
}

@media (max-width: 900px) {
  .workspace,
  .workspace.is-sidebar-hidden {
    grid-template-columns: minmax(0, 1fr);
  }

  .workspace__sidebar {
    position: static;
    width: 100%;
    min-width: 0;
    height: auto;
    gap: 18px;
    border-right: 0;
    border-bottom: 1px solid rgba(0, 0, 0, 0.08);
  }

  .workspace__nav-scroll {
    max-height: 280px;
  }

  .workspace.is-sidebar-hidden .workspace__sidebar {
    transform: none;
    opacity: 1;
    pointer-events: auto;
  }

  .workspace__nav {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    column-gap: 16px;
  }

  .workspace__nav-group {
    display: contents;
  }

  .workspace__nav-label {
    grid-column: 1 / -1;
  }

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

@media (prefers-reduced-motion: reduce) {
  .workspace,
  .workspace__sidebar {
    transition: none;
  }
}
</style>
