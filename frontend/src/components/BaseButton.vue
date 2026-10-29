<script setup>
defineProps({
  /** primary 用于主操作，secondary 用于次要操作。 */
  variant: { type: String, default: 'primary' },
  /** lg 是首屏主按钮，md 是工具条按钮。 */
  size: { type: String, default: 'lg' },
  block: { type: Boolean, default: false },
})
</script>

<template>
  <button
    type="button"
    class="base-button"
    :class="[`base-button--${variant}`, `base-button--${size}`, { 'base-button--block': block }]"
  >
    <slot />
  </button>
</template>

<style scoped>
.base-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-lg, 32px);
  font-family: inherit;
  font-weight: 600;
  letter-spacing: 0.06em;
  cursor: pointer;
  transition:
    background-color 160ms ease,
    color 160ms ease,
    border-color 160ms ease,
    transform 160ms ease;
}

.base-button--lg {
  height: 64px;
  padding: 0 56px;
  font-size: 17px;
}

.base-button--md {
  height: 48px;
  padding: 0 32px;
  border-radius: 24px;
  font-size: 15px;
}

.base-button--block {
  width: 100%;
}

.base-button--primary {
  background: var(--accent, #0f6b52);
  color: #ffffff;
}

.base-button--primary:hover {
  background: #0b5541;
}

.base-button--primary:active {
  transform: translateY(1px);
}

.base-button--secondary {
  background: #f3f7f5;
  border-color: rgba(13, 43, 35, 0.1);
  color: var(--ink, #0d2b23);
}

.base-button--secondary:hover {
  background: #e9f0ec;
}

/* 无框文字按钮：极简页面的主操作，只靠字重、颜色和悬停下划线提示。 */
.base-button--ghost {
  height: auto;
  padding: 0;
  border-radius: 0;
  background: transparent;
  border-color: transparent;
  color: var(--ink-soft, #4f665e);
  font-weight: 300;
  letter-spacing: 0.2em;
}

.base-button--ghost:hover {
  background: transparent;
  color: var(--ink, #0d2b23);
  text-decoration: underline;
  text-decoration-thickness: 1px;
  text-underline-offset: 8px;
}

.base-button--ghost:active {
  transform: none;
}

.base-button:disabled {
  opacity: 0.55;
  cursor: default;
}

.base-button:focus-visible {
  outline: 3px solid rgba(15, 107, 82, 0.35);
  outline-offset: 3px;
}
</style>
