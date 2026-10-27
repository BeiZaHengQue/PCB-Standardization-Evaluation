<script setup>
defineProps({
  kicker: { type: String, default: 'Workspace' },
  title: { type: String, required: true },
  description: { type: String, default: '' },
})
</script>

<template>
  <section class="page-placeholder">
    <p class="page-placeholder__kicker">{{ kicker }}</p>
    <h2 class="page-placeholder__title">{{ title }}</h2>
    <p v-if="description" class="page-placeholder__text">{{ description }}</p>
    <slot />
  </section>
</template>

<style scoped>
.page-placeholder {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 72px 40px;
  border: 1px dashed rgba(0, 0, 0, 0.14);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.45);
  text-align: center;
}

.page-placeholder__kicker {
  color: #a0a6a2;
  font-size: 10px;
  letter-spacing: 0.3em;
  text-transform: uppercase;
}

.page-placeholder__title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
}

.page-placeholder__text {
  max-width: 520px;
  color: #6f7672;
  font-size: 13px;
  font-weight: 300;
  line-height: 1.8;
}

@media (max-width: 640px) {
  .page-placeholder {
    padding: 48px 24px;
  }
}
</style>
