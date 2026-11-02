<script setup>
import { computed } from 'vue'

const props = defineProps({
  steps: { type: Array, default: () => [] },
  current: { type: String, default: '' },
})

const currentIndex = computed(() =>
  props.steps.findIndex((step) => step.key === props.current),
)
</script>

<template>
  <ol class="flow-steps">
    <li
      v-for="(step, index) in steps"
      :key="step.key"
      class="flow-steps__item"
      :class="{
        'is-done': index < currentIndex,
        'is-active': index === currentIndex,
        'is-pending': index > currentIndex,
      }"
    >
      <span class="flow-steps__dot">
        {{ index < currentIndex ? '✓' : index + 1 }}
      </span>
      <span class="flow-steps__label">{{ step.label }}</span>
      <span v-if="index < steps.length - 1" class="flow-steps__line" aria-hidden="true"></span>
    </li>
  </ol>
</template>

<style scoped>
.flow-steps {
  display: flex;
  align-items: center;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.flow-steps__item {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  color: #a0a6a2;
  font-size: 12px;
  font-weight: 300;
}

.flow-steps__dot {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  flex: none;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.7);
  color: #8a8f8c;
  font-size: 10px;
}

.flow-steps__label {
  white-space: nowrap;
}

.flow-steps__line {
  width: 64px;
  height: 1px;
  margin: 0 12px;
  background: rgba(0, 0, 0, 0.1);
}

.flow-steps__item.is-active {
  color: #16795f;
  font-weight: 400;
}

.flow-steps__item.is-active .flow-steps__dot {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
  box-shadow: 0 0 0 4px rgba(22, 121, 95, 0.12);
}

.flow-steps__item.is-done {
  color: #16795f;
}

.flow-steps__item.is-done .flow-steps__dot {
  border-color: #16795f;
  background: rgba(22, 121, 95, 0.1);
  color: #16795f;
}

.flow-steps__item.is-done .flow-steps__line {
  background: rgba(22, 121, 95, 0.35);
}

@media (max-width: 640px) {
  .flow-steps__line {
    width: 24px;
    margin: 0 6px;
  }

  .flow-steps__label {
    font-size: 11px;
  }
}
</style>
