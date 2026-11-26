<script setup>
import { RouterLink } from 'vue-router'
import { workspaceNavGroups } from '../utils/workspace.js'
import SidebarGallery from './SidebarGallery.vue'

defineProps({
  hidden: { type: Boolean, default: false },
})

const navGroups = workspaceNavGroups
</script>

<template>
  <aside class="app-sidebar" :class="{ 'is-hidden': hidden }" :aria-hidden="hidden">
    <div class="app-sidebar__brand">
      <span class="app-sidebar__brand-mark" aria-hidden="true"></span>
      <div class="app-sidebar__brand-copy">
        <p class="app-sidebar__brand-name">目利工坊</p>
        <p class="app-sidebar__brand-sub">Standardization Evaluation</p>
      </div>
    </div>

    <div class="app-sidebar__nav-scroll">
      <nav class="app-sidebar__nav" aria-label="主导航">
        <div v-for="group in navGroups" :key="group.label" class="app-sidebar__nav-group">
          <p class="app-sidebar__nav-label">{{ group.label }}</p>
          <RouterLink
            v-for="item in group.items"
            :key="item.key"
            :to="{ name: item.route }"
            class="app-sidebar__nav-item"
            exact-active-class="is-active"
          >
            <span class="app-sidebar__nav-dot" aria-hidden="true"></span>
            <span>{{ item.label }}</span>
          </RouterLink>
        </div>
      </nav>
    </div>

    <SidebarGallery />

    <div class="app-sidebar__footer">
      <span class="app-sidebar__status-dot" aria-hidden="true"></span>
      <span>我们相信编程是可爱且有趣的，而不是总是严肃，而是能给大家带来欢乐的</span>
    </div>
  </aside>
</template>

<style scoped>
/* 全局侧栏：半透明白，让 App 的网格底纹隐约透出来。 */
.app-sidebar {
  position: sticky;
  top: 0;
  width: var(--sidebar-width, 240px);
  min-width: var(--sidebar-width, 240px);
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

.app-sidebar.is-hidden {
  transform: translateX(-100%);
  opacity: 0;
  pointer-events: none;
}

.app-sidebar__brand {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 8px;
}

.app-sidebar__brand-mark {
  position: relative;
  width: 26px;
  height: 26px;
  flex: none;
  border: 1px solid #111413;
  border-radius: 50%;
}

.app-sidebar__brand-mark::after {
  content: '';
  position: absolute;
  inset: 8px;
  border-radius: 50%;
  background: #111413;
}

.app-sidebar__brand-copy {
  display: grid;
  gap: 3px;
  min-width: 0;
}

.app-sidebar__brand-name {
  color: #111413;
  font-size: 14px;
  font-weight: 300;
  letter-spacing: 0.12em;
  white-space: nowrap;
}

.app-sidebar__brand-sub {
  color: #a0a6a2;
  font-size: 8px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  white-space: nowrap;
}

/* 选项滚动容器：选项过长时只在这里滚，不挤压下方 200×200 图片容器。 */
.app-sidebar__nav-scroll {
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 4px;
  scrollbar-width: thin;
  scrollbar-color: rgba(0, 0, 0, 0.32) transparent;
}

.app-sidebar__nav-scroll::-webkit-scrollbar {
  width: 4px;
}

.app-sidebar__nav-scroll::-webkit-scrollbar-track {
  background: transparent;
}

.app-sidebar__nav-scroll::-webkit-scrollbar-thumb {
  background: rgba(0, 0, 0, 0.32);
  border-radius: 999px;
}

.app-sidebar__nav-scroll::-webkit-scrollbar-thumb:hover {
  background: rgba(0, 0, 0, 0.5);
}

.app-sidebar__nav {
  display: grid;
  align-content: start;
  gap: 4px;
}

.app-sidebar__nav-group {
  display: grid;
  gap: 2px;
}

.app-sidebar__nav-label {
  margin: 16px 0 6px;
  padding: 0 10px;
  color: #a6aca8;
  font-size: 9px;
  font-weight: 400;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.app-sidebar__nav-group:first-child .app-sidebar__nav-label {
  margin-top: 0;
}

.app-sidebar__nav-item {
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
  text-decoration: none;
  cursor: pointer;
  transition:
    background-color 140ms ease,
    color 140ms ease;
}

.app-sidebar__nav-item:hover {
  background: rgba(0, 0, 0, 0.035);
  color: #111413;
}

.app-sidebar__nav-item.is-active {
  background: rgba(17, 20, 19, 0.06);
  color: #111413;
}

.app-sidebar__nav-dot {
  width: 5px;
  height: 5px;
  flex: none;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.3;
}

.app-sidebar__nav-item.is-active .app-sidebar__nav-dot {
  opacity: 1;
}

.app-sidebar__footer {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  color: #8a8f8c;
  font-size: 11px;
  letter-spacing: 0.06em;
}

.app-sidebar__status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #c4c9c6;
}

@media (max-width: 900px) {
  .app-sidebar {
    position: static;
    display: flex;
    width: 100%;
    min-width: 0;
    height: auto;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 12px;
    padding: 12px 16px;
    border-right: 0;
    border-bottom: 1px solid rgba(0, 0, 0, 0.08);
  }

  .app-sidebar.is-hidden {
    transform: none;
    opacity: 1;
    pointer-events: auto;
  }

  .app-sidebar__brand {
    flex: 1 1 100%;
    padding: 0 4px;
  }

  .app-sidebar__nav-scroll {
    width: 100%;
    max-height: none;
    overflow-x: auto;
    overflow-y: hidden;
    padding: 0;
  }

  .app-sidebar__nav {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .app-sidebar__nav-group {
    display: contents;
  }

  .app-sidebar__nav-label {
    display: none;
  }

  .app-sidebar__nav-item {
    flex: none;
    width: auto;
    padding: 7px 10px;
    white-space: nowrap;
  }

  .sidebar-gallery,
  .app-sidebar__footer {
    display: none;
  }
}
</style>
