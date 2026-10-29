<script setup>
import { useAnnotate } from '../../composables/useAnnotate.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'

const {
  kits,
  kitId,
  currentImageId,
  selectedAnnotationId,
  loadingKits,
  loading,
  error,
  modelResult,
  modelResultLoading,
  modelResultError,
  imageOptions,
  currentImage,
  imageAnnotations,
  selectedAnnotation,
  isEmpty,
  loadKit,
  selectImage,
  loadModelResult,
  selectAnnotation,
  boxStyle,
} = useAnnotate()
</script>

<template>
  <section class="annotate-view">
    <header class="annotate-view__head">
      <div>
        <p class="annotate-view__eyebrow">Annotation</p>
        <h2 class="annotate-view__title">标注查看</h2>
        <p class="annotate-view__sub">只读查看后端/模型产出的标注；前端不提供人工标注与编辑。</p>
      </div>
      <div class="annotate-view__toolbar">
        <select v-model="kitId" class="annotate-view__select" :disabled="loadingKits || !kits.length">
          <option v-if="!kits.length" value="">暂无套件</option>
          <option v-for="item in kits" :key="item.id" :value="item.id">{{ item.name }}</option>
        </select>
        <button type="button" class="annotate-view__refresh" :disabled="loading" @click="loadKit">
          刷新
        </button>
      </div>
    </header>

    <AsyncState
      :loading="loading || loadingKits"
      :error="error"
      :empty="isEmpty"
      :empty-text="kits.length ? '该套件还没有图片，先去上传或分配图片。' : '还没有套件。'"
      @retry="loadKit"
    >
      <div class="annotate-view__layout">
        <div class="annotate-view__stage">
          <div v-if="imageOptions.length" class="image-tabs">
            <button
              v-for="image in imageOptions"
              :key="image.id"
              type="button"
              class="image-tab"
              :class="{ 'is-active': image.id === currentImageId }"
              @click="selectImage(image.id)"
            >
              <img
                v-if="image.relative_url"
                :src="fileUrl(image.relative_url)"
                :alt="image.original_filename || '图片'"
                loading="lazy"
              />
              <span class="image-tab__name">
                {{ image.original_filename || image.kind || '图片' }}
              </span>
            </button>
          </div>

          <div v-if="currentImage?.relative_url" class="annotate-canvas">
            <img
              :src="fileUrl(currentImage.relative_url)"
              :alt="currentImage.original_filename || '标注图'"
            />
            <button
              v-for="annotation in imageAnnotations"
              :key="annotation.id"
              type="button"
              class="bbox"
              :class="[
                `bbox--${annotation.status}`,
                { 'is-selected': annotation.id === selectedAnnotationId },
              ]"
              :style="boxStyle(annotation.bbox_norm)"
              @click="selectAnnotation(annotation.id)"
            >
              <span class="bbox__label">
                <span>{{ annotation.component_name || '未命名' }}</span>
                <span v-if="annotation.reference_designator" class="bbox__extra">
                  {{ annotation.reference_designator }}
                </span>
                <span v-if="annotation.value" class="bbox__extra">{{ annotation.value }}</span>
              </span>
            </button>
          </div>
        </div>

        <aside class="annotate-view__panel">
          <div class="annotate-view__panel-head">
            <p class="annotate-view__panel-title">标注列表</p>
            <span class="annotate-view__muted">{{ imageAnnotations.length }} 个</span>
          </div>

          <div v-if="imageAnnotations.length" class="annotation-list">
            <button
              v-for="annotation in imageAnnotations"
              :key="annotation.id"
              type="button"
              class="annotation-list__item"
              :class="{ 'is-active': annotation.id === selectedAnnotationId }"
              @click="selectAnnotation(annotation.id)"
            >
              <span class="annotation-list__name">{{ annotation.component_name || '未命名' }}</span>
              <StatusBadge :status="annotation.status" />
              <span class="annotation-list__meta">
                {{ annotation.reference_designator || '位号未知' }}
                <template v-if="annotation.value"> · {{ annotation.value }}</template>
              </span>
            </button>
          </div>
          <p v-else class="annotate-view__empty">这张图还没有标注。</p>

          <div v-if="selectedAnnotation" class="annotation-detail">
            <p class="annotate-view__panel-title">详情</p>
            <dl class="annotation-detail__kv">
              <dt>名称</dt>
              <dd>{{ selectedAnnotation.component_name || '—' }}</dd>
              <dt>位号</dt>
              <dd>{{ selectedAnnotation.reference_designator || '—' }}</dd>
              <dt>参数</dt>
              <dd>{{ selectedAnnotation.value || '—' }}</dd>
              <dt>封装</dt>
              <dd>{{ selectedAnnotation.package || '—' }}</dd>
              <dt>来源</dt>
              <dd>{{ selectedAnnotation.source || '—' }}</dd>
              <dt>置信度</dt>
              <dd>{{ selectedAnnotation.confidence ?? '—' }}</dd>
              <dt>类别</dt>
              <dd>{{ selectedAnnotation.class_id ?? '—' }}</dd>
            </dl>
            <p class="annotate-view__hint">只读展示，不支持移动、缩放或改状态。</p>
          </div>

          <div class="model-result">
            <div class="model-result__head">
              <p class="annotate-view__panel-title">模型结果图</p>
              <button
                type="button"
                class="model-result__load"
                :disabled="modelResultLoading || !currentImageId"
                @click="loadModelResult"
              >
                {{ modelResultLoading ? '加载中…' : '加载' }}
              </button>
            </div>
            <img
              v-if="modelResult?.image_url"
              class="model-result__image"
              :src="fileUrl(modelResult.image_url)"
              alt="模型处理结果图"
            />
            <p v-else-if="modelResultError" class="model-result__error">{{ modelResultError }}</p>
            <p v-else class="annotate-view__hint">
              后端实现后在这里显示模型处理好的图片：<br />
              GET /kits/{kit_id}/model-result?image_id=…
            </p>
            <p v-if="modelResult?.annotations_count != null" class="model-result__meta">
              模型框数：{{ modelResult.annotations_count }}
              <template v-if="modelResult.model?.name"> · {{ modelResult.model.name }}</template>
            </p>
          </div>
        </aside>
      </div>
    </AsyncState>
  </section>
</template>

<style scoped>
.annotate-view {
  display: grid;
  gap: 24px;
}

.annotate-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.annotate-view__eyebrow {
  margin-bottom: 8px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.annotate-view__title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.annotate-view__sub {
  margin-top: 8px;
  color: #6f7672;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.annotate-view__toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
}

.annotate-view__select {
  height: 38px;
  max-width: 240px;
  padding: 0 12px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.7);
  color: #111413;
  font-size: 12px;
  font-weight: 300;
}

.annotate-view__refresh {
  height: 38px;
  padding: 0 16px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: transparent;
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.annotate-view__refresh:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.03);
}

.annotate-view__refresh:disabled {
  opacity: 0.5;
  cursor: default;
}

.annotate-view__layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 20px;
  align-items: start;
}

.annotate-view__stage {
  display: grid;
  gap: 12px;
  min-width: 0;
}

.image-tabs {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding-bottom: 4px;
  scrollbar-width: thin;
}

.image-tab {
  display: grid;
  gap: 4px;
  flex: 0 0 auto;
  width: 88px;
  padding: 4px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.6);
  cursor: pointer;
}

.image-tab.is-active {
  border-color: rgba(22, 121, 95, 0.55);
  box-shadow: 0 0 0 2px rgba(22, 121, 95, 0.1);
}

.image-tab img {
  width: 100%;
  height: 52px;
  object-fit: contain;
  background: rgba(0, 0, 0, 0.035);
  border-radius: 6px;
}

.image-tab__name {
  overflow: hidden;
  color: #6f7672;
  font-size: 9px;
  font-weight: 300;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotate-canvas {
  position: relative;
  display: block;
  max-width: 100%;
  line-height: 0;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 14px;
  background: rgba(0, 0, 0, 0.035);
}

.annotate-canvas > img {
  display: block;
  width: 100%;
  height: auto;
  border-radius: 13px;
}

.bbox {
  position: absolute;
  box-sizing: border-box;
  padding: 0;
  border: 1.5px solid currentColor;
  background: transparent;
  cursor: pointer;
}

.bbox--confirmed {
  color: #16795f;
}

.bbox--candidate {
  color: #b45309;
}

.bbox--needs_review {
  color: #b42318;
}

.bbox--rejected {
  color: #8a8f8c;
}

.bbox.is-selected {
  border-width: 2.5px;
  box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.7);
}

.bbox__label {
  position: absolute;
  left: -1px;
  bottom: 100%;
  display: flex;
  gap: 6px;
  max-width: 220px;
  padding: 2px 6px;
  border-radius: 4px 4px 4px 0;
  background: rgba(17, 20, 19, 0.8);
  color: #fff;
  font-size: 10px;
  line-height: 1.5;
  white-space: nowrap;
  pointer-events: none;
}

.bbox__extra {
  color: rgba(255, 255, 255, 0.72);
}

.annotate-view__panel {
  display: grid;
  gap: 12px;
  align-content: start;
  padding: 16px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.annotate-view__panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.annotate-view__panel-title {
  color: #8a8f8c;
  font-size: 10px;
  letter-spacing: 0.2em;
  text-transform: uppercase;
}

.annotate-view__muted {
  color: #8a8f8c;
  font-size: 11px;
}

.annotation-list {
  display: grid;
  gap: 6px;
  max-height: 360px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(0, 0, 0, 0.3) transparent;
}

.annotation-list__item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 4px 8px;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 10px;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.annotation-list__item:hover {
  background: rgba(0, 0, 0, 0.035);
}

.annotation-list__item.is-active {
  border-color: rgba(22, 121, 95, 0.35);
  background: rgba(22, 121, 95, 0.06);
}

.annotation-list__name {
  overflow: hidden;
  color: #111413;
  font-size: 12px;
  font-weight: 400;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotation-list__meta {
  grid-column: 1 / -1;
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

.annotate-view__empty {
  padding: 24px 0;
  color: #a0a6a2;
  font-size: 12px;
  font-weight: 300;
  text-align: center;
}

.annotation-detail {
  display: grid;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
}

.annotation-detail__kv {
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr);
  gap: 7px 10px;
  margin: 0;
  font-size: 11px;
  font-weight: 300;
}

.annotation-detail__kv dt {
  color: #8a8f8c;
}

.annotation-detail__kv dd {
  margin: 0;
  color: #333b38;
  overflow-wrap: anywhere;
}

.annotate-view__hint {
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.6;
}

.model-result {
  display: grid;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
}

.model-result__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.model-result__load {
  padding: 4px 10px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 10px;
  cursor: pointer;
}

.model-result__load:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.model-result__load:disabled {
  opacity: 0.45;
  cursor: default;
}

.model-result__image {
  display: block;
  width: 100%;
  height: auto;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 10px;
  background: rgba(0, 0, 0, 0.035);
}

.model-result__error {
  color: #b42318;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.6;
}

.model-result__meta {
  color: #8a8f8c;
  font-size: 10px;
  font-weight: 300;
}

@media (max-width: 1100px) {
  .annotate-view__layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .annotate-view__panel {
    max-width: none;
  }
}

@media (max-width: 640px) {
  .annotate-view__head {
    align-items: flex-start;
    flex-direction: column;
  }

  .annotate-view__toolbar {
    width: 100%;
  }

  .annotate-view__select {
    flex: 1;
    max-width: none;
  }
}
</style>
