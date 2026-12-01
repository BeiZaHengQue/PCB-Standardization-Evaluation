<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAnnotate } from '../../composables/useAnnotate.js'
import { fileUrl } from '../../api/client.js'
import AsyncState from '../../components/AsyncState.vue'
import StatusBadge from '../../components/StatusBadge.vue'

const {
  kits,
  kitId,
  kit,
  currentImageId,
  selectedAnnotationId,
  loadingKits,
  loading,
  error,
  modelResult,
  modelResultLoading,
  modelResultError,
  actionLoading,
  actionError,
  actionMessage,
  imageOptions,
  currentImage,
  imageAnnotations,
  selectedAnnotation,
  isEmpty,
  loadKits,
  loadKit,
  selectImage,
  loadModelResult,
  selectAnnotation,
  boxStyle,
  createAnnotation,
  updateAnnotation,
  deleteAnnotation,
  reviewAnnotations,
  confirmAllAnnotations,
  autoAnnotate,
} = useAnnotate()

const imageRef = ref(null)
const route = useRoute()
const router = useRouter()
const drawMode = ref(false)
const drawing = ref(false)
const creating = ref(false)
const draft = ref(null)
const startPoint = ref(null)
const moving = ref(null)
const panelView = ref('list')

const editor = reactive({
  component_name: '',
  reference_designator: '',
  value: '',
  package: '',
  status: 'confirmed',
  bbox: { x: 0, y: 0, width: 0, height: 0 },
})

const draftBox = computed(() => (creating.value ? editor.bbox : draft.value))
const annotationLocked = computed(() => kit.value?.status === 'ready')
const bboxLocked = computed(
  () => annotationLocked.value || selectedAnnotation.value?.status === 'confirmed',
)

const drawingHint = computed(() => {
  if (drawing.value) return '松开鼠标完成画框'
  if (creating.value) return '框选完成，可调整数值后保存'
  return '在图片上按住鼠标拖出矩形'
})

const panelTitle = computed(() =>
  creating.value || (drawMode.value && !selectedAnnotation.value)
    ? '新增标注'
    : '编辑标注',
)

function clamp(value, min = 0, max = 1) {
  return Math.min(max, Math.max(min, value))
}

function eventToNorm(event) {
  const rect = imageRef.value?.getBoundingClientRect()
  if (!rect || !rect.width || !rect.height) return null
  return {
    x: clamp((event.clientX - rect.left) / rect.width),
    y: clamp((event.clientY - rect.top) / rect.height),
  }
}

function normalizedBbox(bbox) {
  if (!bbox) return null
  const x = clamp(Number(bbox.x) || 0, 0, 0.999)
  const y = clamp(Number(bbox.y) || 0, 0, 0.999)
  const width = clamp(Number(bbox.width) || 0, 0.001, 1 - x)
  const height = clamp(Number(bbox.height) || 0, 0.001, 1 - y)
  if (width <= 0 || height <= 0) return null
  return { x, y, width, height }
}

function syncEditor(annotation) {
  editor.component_name = annotation.component_name || ''
  editor.reference_designator = annotation.reference_designator || ''
  editor.value = annotation.value || ''
  editor.package = annotation.package || ''
  editor.status = annotation.status || 'candidate'
  editor.bbox = { ...annotation.bbox_norm }
}

watch(
  () => selectedAnnotation.value,
  (annotation) => {
    if (annotation) syncEditor(annotation)
  },
  { immediate: true },
)

watch(currentImageId, () => {
  cancelInteraction()
  panelView.value = 'list'
})

function chooseKit(id) {
  if (!id || id === kitId.value) return
  cancelInteraction()
  kitId.value = id
  router.replace({ name: 'workspace-annotate', query: { kit: id } })
}

function backToPicker() {
  cancelInteraction()
  kitId.value = ''
  router.replace({ name: 'workspace-annotate' })
}

function chooseAnnotation(annotationId) {
  creating.value = false
  draft.value = null
  drawMode.value = false
  selectAnnotation(annotationId)
  panelView.value = 'editor'
}

function toggleDraw() {
  if (annotationLocked.value) return
  if (drawMode.value || creating.value) {
    cancelDraft()
    return
  }
  creating.value = false
  draft.value = null
  selectAnnotation('')
  panelView.value = 'editor'
  drawMode.value = true
}

function backToPanelList() {
  if (drawMode.value || creating.value) cancelDraft()
  panelView.value = 'list'
}

function beginDraw(event) {
  if (annotationLocked.value || !drawMode.value || event.button !== 0) return
  const point = eventToNorm(event)
  if (!point) return
  event.preventDefault()
  drawing.value = true
  startPoint.value = point
  draft.value = { x: point.x, y: point.y, width: 0, height: 0 }
  window.addEventListener('mousemove', onDrawMove)
  window.addEventListener('mouseup', endDraw)
}

function onDrawMove(event) {
  if (!drawing.value || !startPoint.value) return
  const point = eventToNorm(event)
  if (!point) return
  draft.value = {
    x: Math.min(startPoint.value.x, point.x),
    y: Math.min(startPoint.value.y, point.y),
    width: Math.abs(point.x - startPoint.value.x),
    height: Math.abs(point.y - startPoint.value.y),
  }
}

function endDraw() {
  if (!drawing.value) return
  drawing.value = false
  window.removeEventListener('mousemove', onDrawMove)
  window.removeEventListener('mouseup', endDraw)
  if (draft.value && draft.value.width > 0.005 && draft.value.height > 0.005) {
    openNewForm()
  } else {
    draft.value = null
    drawMode.value = false
  }
}

function openNewForm() {
  creating.value = true
  drawMode.value = false
  selectAnnotation('')
  editor.component_name = ''
  editor.reference_designator = ''
  editor.value = ''
  editor.package = ''
  editor.status = 'confirmed'
  editor.bbox = { ...draft.value }
}

function cancelDraft() {
  creating.value = false
  draft.value = null
  drawMode.value = false
  panelView.value = 'list'
}

function beginMove(annotation, event) {
  if (annotation.status === 'confirmed') {
    actionError.value = '已确认标注的位置已冻结，请先改为候选并保存后再移动。'
    return
  }
  if (annotationLocked.value || drawMode.value || event.button !== 0) return
  event.preventDefault()
  event.stopPropagation()
  chooseAnnotation(annotation.id)
  const point = eventToNorm(event)
  if (!point) return
  moving.value = {
    id: annotation.id,
    start: point,
    origin: { ...annotation.bbox_norm },
    current: { ...annotation.bbox_norm },
  }
  window.addEventListener('mousemove', onMoveMove)
  window.addEventListener('mouseup', endMove)
}

function onMoveMove(event) {
  if (!moving.value) return
  const point = eventToNorm(event)
  if (!point) return
  const dx = point.x - moving.value.start.x
  const dy = point.y - moving.value.start.y
  const origin = moving.value.origin
  moving.value.current = {
    ...origin,
    x: clamp(origin.x + dx, 0, 1 - origin.width),
    y: clamp(origin.y + dy, 0, 1 - origin.height),
  }
}

async function endMove() {
  if (!moving.value) return
  const moved = moving.value
  window.removeEventListener('mousemove', onMoveMove)
  window.removeEventListener('mouseup', endMove)
  const changed =
    Math.abs(moved.current.x - moved.origin.x) > 0.002 ||
    Math.abs(moved.current.y - moved.origin.y) > 0.002
  if (!changed) {
    moving.value = null
    return
  }
  // 保持拖动后的显示位置，等 PATCH 完成、store 刷新到新坐标后再释放。
  await updateAnnotation(moved.id, { bbox_norm: moved.current })
  if (moving.value === moved) moving.value = null
}

function displayBox(annotation) {
  if (moving.value?.id === annotation.id) return moving.value.current
  return annotation.bbox_norm
}

function cancelInteraction() {
  drawing.value = false
  creating.value = false
  draft.value = null
  drawMode.value = false
  moving.value = null
  window.removeEventListener('mousemove', onDrawMove)
  window.removeEventListener('mouseup', endDraw)
  window.removeEventListener('mousemove', onMoveMove)
  window.removeEventListener('mouseup', endMove)
}

async function saveNew() {
  if (annotationLocked.value || !creating.value || !draftBox.value) return
  const bbox = normalizedBbox(editor.bbox)
  if (!bbox) {
    actionError.value = '框太小或无效，请重新拖框'
    return
  }
  const success = await createAnnotation({
    component_name: editor.component_name.trim() || '未命名',
    reference_designator: editor.reference_designator.trim() || null,
    value: editor.value.trim() || null,
    package: editor.package.trim() || null,
    bbox_norm: bbox,
    status: editor.status,
  })
  if (success) {
    creating.value = false
    draft.value = null
    drawMode.value = false
    panelView.value = 'list'
  }
}

async function saveEdit() {
  if (annotationLocked.value || !selectedAnnotation.value) return
  const isConfirmed = selectedAnnotation.value.status === 'confirmed'
  const bbox = isConfirmed ? null : normalizedBbox(editor.bbox)
  if (!isConfirmed && !bbox) {
    actionError.value = '框太小或无效，请检查数值'
    return
  }
  const payload = {
    component_name: editor.component_name.trim() || '未命名',
    reference_designator: editor.reference_designator.trim() || null,
    value: editor.value.trim() || null,
    package: editor.package.trim() || null,
    status: editor.status,
  }
  if (bbox) payload.bbox_norm = bbox
  await updateAnnotation(selectedAnnotation.value.id, payload)
}

async function removeSelected() {
  if (annotationLocked.value || !selectedAnnotation.value) return
  const removed = await deleteAnnotation(selectedAnnotation.value.id)
  if (removed) panelView.value = 'list'
}

function onDeleteKey(event) {
  if (event.key !== 'Delete' || event.repeat) return
  if (panelView.value !== 'editor') return
  if (
    creating.value
    || drawMode.value
    || annotationLocked.value
    || actionLoading.value
    || !selectedAnnotation.value
  ) {
    return
  }

  const target = event.target
  if (
    target instanceof HTMLElement
    && (
      target.isContentEditable
      || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)
    )
  ) {
    return
  }

  event.preventDefault()
  removeSelected()
}

function onEnterKey(event) {
  if (event.key !== 'Enter' || event.repeat || event.isComposing) return
  if (panelView.value !== 'editor') return
  if (annotationLocked.value || actionLoading.value || drawMode.value) return

  const target = event.target
  if (
    target instanceof HTMLElement
    && (target.isContentEditable || ['BUTTON', 'A'].includes(target.tagName))
  ) {
    return
  }

  if (creating.value) {
    if (!draftBox.value) return
    event.preventDefault()
    saveNew()
    return
  }

  if (selectedAnnotation.value) {
    event.preventDefault()
    saveEdit()
  }
}

function confirmSelected() {
  if (!annotationLocked.value && selectedAnnotation.value) {
    reviewAnnotations([selectedAnnotation.value.id], 'confirm')
  }
}

function rejectSelected() {
  if (!annotationLocked.value && selectedAnnotation.value) {
    reviewAnnotations([selectedAnnotation.value.id], 'reject')
  }
}

function runAuto() {
  if (!annotationLocked.value) autoAnnotate()
}

function backToDetail() {
  if (!kitId.value) return
  router.push({
    name: 'workspace-kit-detail',
    params: { kitId: kitId.value },
  })
}

async function retryAll() {
  await loadKits()
}

onMounted(() => {
  window.addEventListener('keydown', onDeleteKey)
  window.addEventListener('keydown', onEnterKey)
})
onBeforeUnmount(() => {
  cancelInteraction()
  window.removeEventListener('keydown', onDeleteKey)
  window.removeEventListener('keydown', onEnterKey)
})
</script>

<template>
  <section class="annotate-view">
        <header class="annotate-view__head">
      <div>
        <p class="annotate-view__eyebrow">Annotation</p>
        <p class="annotate-view__sub">
          {{ kitId ? '可增框、改框、删框并确认；未确认的框不参与发布检查。' : '选择一个套件，查看并编辑该套件的标注。' }}
        </p>
      </div>
      <div v-if="kitId" class="annotate-view__toolbar">
        <button
          type="button"
          class="annotate-view__back-to-picker"
          title="返回套件缩略图列表"
          @click="backToPicker"
        >
          ← 选择套件
        </button>
        <span class="annotate-view__current">
          当前套件：{{ kit?.name || '加载中…' }}
        </span>
        <button type="button" class="annotate-view__refresh" :disabled="loading" @click="loadKit">
          刷新
        </button>
      </div>
      <div v-else class="annotate-view__toolbar">
        <button type="button" class="annotate-view__refresh" :disabled="loadingKits" @click="loadKits">
          刷新套件
        </button>
      </div>
    </header>

    <section v-if="!kitId" class="annotate-picker">
      <div class="annotate-picker__head">
        <div>
          <p class="annotate-picker__title">选择套件</p>
          <p class="annotate-picker__hint">点击缩略图进入该套件的标注页</p>
        </div>
        <span class="annotate-picker__count">{{ kits.length }} 个套件</span>
      </div>

      <p v-if="loadingKits" class="annotate-picker__state">正在加载套件…</p>
      <p v-else-if="error" class="annotate-picker__state is-error">
        {{ error.message || error }}
      </p>
      <div v-else-if="kits.length" class="annotate-picker__grid">
        <button
          v-for="item in kits"
          :key="item.id"
          type="button"
          class="annotate-kit annotate-kit--card"
          :title="`查看「${item.name}」的标注`"
          @click="chooseKit(item.id)"
        >
          <span class="annotate-kit__thumb">
            <img
              v-if="item.standard_image?.relative_url"
              :src="fileUrl(item.standard_image.relative_url)"
              :alt="item.name"
              loading="lazy"
            />
            <span v-else>无图</span>
          </span>
          <span class="annotate-kit__body">
            <span class="annotate-kit__name">{{ item.name }}</span>
            <span class="annotate-kit__meta">
              {{ item.annotation_summary?.total ?? 0 }} 个标注
            </span>
          </span>
        </button>
      </div>
      <p v-else class="annotate-picker__state">还没有套件，先去套件库创建。</p>
    </section>

    <template v-else>
      <p v-if="annotationLocked" class="annotate-view__locked">
        套件已发布，标注只读；先下线才能增、改、删或确认标注。
      </p>
<AsyncState
      :loading="loading || loadingKits"
      :error="error"
      :empty="isEmpty"
      :empty-text="kits.length ? '该套件还没有图片，先去上传或分配图片。' : '还没有套件。'"
      @retry="retryAll"
    >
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

      <div class="annotate-view__layout">
        <div class="annotate-view__stage">
          <div
            v-if="currentImage?.relative_url"
            class="annotate-canvas"
            :class="{ 'is-drawing': drawMode }"
            @mousedown="beginDraw"
          >
            <img
              ref="imageRef"
              :src="fileUrl(currentImage.relative_url)"
              :alt="currentImage.original_filename || '标注图'"
              draggable="false"
            />
            <button
              v-for="annotation in imageAnnotations"
              :key="annotation.id"
              type="button"
              class="bbox"
              :class="[
                `bbox--${annotation.status}`,
                {
                  'is-selected': annotation.id === selectedAnnotationId,
                  'is-moving': moving?.id === annotation.id,
                },
              ]"
              :style="boxStyle(displayBox(annotation))"
              @mousedown.stop="beginMove(annotation, $event)"
              @click.stop="chooseAnnotation(annotation.id)"
            >
              <span class="bbox__label">
                <span>{{ annotation.component_name || '未命名' }}</span>
                <span v-if="annotation.reference_designator" class="bbox__extra">
                  {{ annotation.reference_designator }}
                </span>
                <span v-if="annotation.value" class="bbox__extra">{{ annotation.value }}</span>
              </span>
            </button>
            <div
              v-if="draftBox"
              class="bbox bbox--draft"
              :class="{
                'bbox--drawing': drawing,
                'bbox--defining': creating,
              }"
              :style="boxStyle(draftBox)"
            />
            <p v-if="drawMode || creating" class="annotate-canvas__hint">{{ drawingHint }}</p>
          </div>
        </div>

                <aside class="annotate-view__panel">
          <section class="annotate-view__action-card">
            <div class="annotate-view__panel-head">
              <div>
                <p class="annotate-view__panel-title">标注操作</p>
                <p class="annotate-view__panel-sub">新增、自动识别与批量确认</p>
              </div>
            </div>
            <div class="annotate-view__action-grid">
              <button
                type="button"
                class="annotate-view__tool"
                :class="{ 'is-active': drawMode || creating }"
                :disabled="annotationLocked"
                title="在图上拖框新增一个标注"
                @click="toggleDraw"
              >
                {{ drawMode || creating ? '取消画框' : '新增标注' }}
              </button>
              <button
                type="button"
                class="annotate-view__tool"
                :disabled="actionLoading || !currentImageId || annotationLocked"
                title="运行模型生成候选框，结果仍需要人工确认"
                @click="runAuto"
              >
                {{ actionLoading ? '处理中…' : '自动标注' }}
              </button>
              <button
                type="button"
                class="annotate-view__tool is-confirm"
                :disabled="
                  actionLoading ||
                  annotationLocked ||
                  !imageAnnotations.some((annotation) => annotation.status !== 'confirmed')
                "
                title="将所有候选框标记为已确认，确认后位置会被冻结"
                @click="confirmAllAnnotations"
              >
                {{ actionLoading ? '处理中…' : '一键确认' }}
              </button>
            </div>
          </section>

          <Transition name="panel-switch" mode="out-in">
            <section v-if="panelView === 'list'" key="list" class="panel-card">
              <div class="annotate-view__panel-head">
                <div>
                  <p class="annotate-view__panel-title">标注列表</p>
                  <p class="annotate-view__panel-sub">选择一项进入编辑</p>
                </div>
                <span class="annotate-view__muted">{{ imageAnnotations.length }} 个</span>
              </div>

              <div v-if="imageAnnotations.length" class="annotation-list">
                <button
                  v-for="annotation in imageAnnotations"
                  :key="annotation.id"
                  type="button"
                  class="annotation-list__item"
                  :class="{ 'is-active': annotation.id === selectedAnnotationId }"
                  @click="chooseAnnotation(annotation.id)"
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

              <p class="annotate-view__hint">
                点击框或列表项进入编辑；或点「新增标注」拖框。
              </p>
            </section>

            <section v-else key="editor" class="panel-card panel-card--editor">
              <div class="annotate-view__panel-head">
                <div>
                  <p class="annotate-view__panel-title">{{ panelTitle }}</p>
                  <p class="annotate-view__panel-sub">
                    {{ creating || drawMode ? '在左侧图上拖出矩形' : '修改后保存' }}
                  </p>
                </div>
                <span class="annotate-view__muted">
                  {{ creating || drawMode ? '新框' : '已选' }}
                </span>
              </div>

              <div v-if="drawMode && !creating" class="annotation-editor__draw">
                <p>在左侧图片上按住鼠标拖出矩形框。</p>
                <p class="annotate-view__hint">松开鼠标后填写名称并保存。</p>
                <button type="button" class="annotation-editor__cancel" @click="cancelDraft">
                  取消画框
                </button>
              </div>

              <div v-else-if="creating || selectedAnnotation" class="annotation-editor">
                <label class="annotation-editor__field">
                  <span>名称</span>
                  <input v-model="editor.component_name" maxlength="100" placeholder="例如：色环电阻" />
                </label>
                <label class="annotation-editor__field">
                  <span>位号</span>
                  <input v-model="editor.reference_designator" maxlength="50" placeholder="例如：R1" />
                </label>
                <div class="annotation-editor__row">
                  <label class="annotation-editor__field">
                    <span>参数</span>
                    <input v-model="editor.value" />
                  </label>
                  <label class="annotation-editor__field">
                    <span>封装</span>
                    <input v-model="editor.package" />
                  </label>
                </div>
                <label class="annotation-editor__field">
                  <span>状态</span>
                  <select v-model="editor.status">
                    <option value="candidate">候选</option>
                    <option value="needs_review">需复核</option>
                    <option value="confirmed">已确认</option>
                    <option value="rejected">已拒绝</option>
                  </select>
                </label>

                <div class="annotation-editor__bbox">
                  <label class="annotation-editor__field">
                    <span>X</span>
                    <input
                      v-model.number="editor.bbox.x"
                      type="number"
                      step="0.001"
                      min="0"
                      max="1"
                      :disabled="bboxLocked"
                    />
                  </label>
                  <label class="annotation-editor__field">
                    <span>Y</span>
                    <input
                      v-model.number="editor.bbox.y"
                      type="number"
                      step="0.001"
                      min="0"
                      max="1"
                      :disabled="bboxLocked"
                    />
                  </label>
                  <label class="annotation-editor__field">
                    <span>宽</span>
                    <input
                      v-model.number="editor.bbox.width"
                      type="number"
                      step="0.001"
                      min="0.001"
                      max="1"
                      :disabled="bboxLocked"
                    />
                  </label>
                  <label class="annotation-editor__field">
                    <span>高</span>
                    <input
                      v-model.number="editor.bbox.height"
                      type="number"
                      step="0.001"
                      min="0.001"
                      max="1"
                      :disabled="bboxLocked"
                    />
                  </label>
                </div>
                <p v-if="selectedAnnotation?.status === 'confirmed'" class="annotation-editor__hint">
                  已确认框位置已冻结，先改为候选并保存后再移动。
                </p>

                <div class="annotation-editor__actions">
                  <template v-if="creating">
                    <button type="button" @click="cancelDraft">取消</button>
                    <button
                      type="button"
                      class="is-primary"
                      :disabled="actionLoading || annotationLocked || !draftBox"
                      title="保存当前新框"
                      @click="saveNew"
                    >
                      保存新增
                    </button>
                  </template>
                  <template v-else>
                    <button
                      type="button"
                      class="is-danger"
                      :disabled="actionLoading || annotationLocked"
                      title="删除当前标注框"
                      @click="removeSelected"
                    >
                      删除
                    </button>
                    <button
                      type="button"
                      class="is-primary"
                      :disabled="actionLoading || annotationLocked"
                      title="保存当前框的修改"
                      @click="saveEdit"
                    >
                      保存修改
                    </button>
                  </template>
                </div>
                <p class="annotate-view__hint">
                  拖框内部可移动；改宽高可直接改数值；Enter 快捷确认，Delete 快捷删除。
                </p>
              </div>

              <p v-else class="annotate-view__hint">
                点击左侧框或列表项选择标注。
              </p>

              <button
                type="button"
                class="annotate-view__panel-arrow"
                aria-label="返回标注列表"
                title="返回标注列表"
                @click="backToPanelList"
              >
                ←
              </button>
            </section>
          </Transition>

          <p v-if="actionMessage" class="annotate-view__feedback is-success">
            {{ actionMessage }}
          </p>
          <p v-if="actionError" class="annotate-view__feedback is-error">
            {{ actionError.message || actionError }}
          </p>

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
              运行一次自动标注后，这里显示模型原始框的只读快照。
            </p>
            <p v-if="modelResult?.annotations_count != null" class="model-result__meta">
              模型框数：{{ modelResult.annotations_count }}
              <template v-if="modelResult.model?.name"> · {{ modelResult.model.name }}</template>
            </p>
          </div>
        </aside>
      </div>
    </AsyncState>

    <button
      v-if="kit"
      type="button"
      class="annotate-view__back"
      @click="backToDetail"
    >
      完成标注，返回详情
    </button>
    </template>
  </section>
</template>

<style scoped>
.annotate-view {
  display: grid;
  gap: 24px;
}

.annotate-view__head {
  display: flex;
  width: min(90%, 1400px);
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  margin-inline: auto;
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
  flex-wrap: wrap;
}

.annotate-view__current {
  max-width: 220px;
  overflow: hidden;
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotate-view__back-to-picker {
  padding: 0;
  border: 0;
  background: transparent;
  color: #16795f;
  font-size: 11px;
  cursor: pointer;
}

.annotate-view__back-to-picker:hover {
  text-decoration: underline;
  text-underline-offset: 4px;
}

.annotate-view__tool {
  height: 38px;
  padding: 0 14px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.7);
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.annotate-view__tool:hover:not(:disabled) {
  background: #fff;
}

.annotate-view__tool.is-active {
  border-color: rgba(22, 121, 95, 0.5);
  background: rgba(22, 121, 95, 0.08);
  color: #16795f;
}

.annotate-view__tool.is-confirm {
  margin-left: auto;
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.annotate-view__tool.is-confirm:hover:not(:disabled) {
  background: #12654f;
}

.annotate-view__tool:disabled {
  opacity: 0.45;
  cursor: default;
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

.annotate-picker {
  display: grid;
  width: min(90%, 1400px);
  gap: 14px;
  margin-inline: auto;
}

.annotate-picker__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.07);
}

.annotate-picker__title {
  color: #111413;
  font-size: 14px;
  font-weight: 400;
}

.annotate-picker__hint,
.annotate-picker__state {
  margin-top: 4px;
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.annotate-picker__state {
  padding: 20px 0;
}

.annotate-picker__state.is-error {
  color: #b42318;
}

.annotate-picker__count {
  color: #a0a6a2;
  font-family: 'IBM Plex Mono', 'Cascadia Mono', Consolas, monospace;
  font-size: 9px;
}

.annotate-picker__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}

.annotate-kit--card {
  width: 100%;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: 16px;
  padding: 10px;
}

.annotate-kit--card .annotate-kit__thumb {
  width: 76px;
  height: 56px;
}

.annotate-view__layout {
  display: grid;
  width: min(90%, 1400px);
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 20px;
  align-items: start;
  margin-inline: auto;
}

.annotate-kit {
  display: flex;
  flex: 0 0 200px;
  align-items: center;
  gap: 12px;
  padding: 7px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 11px;
  background: rgba(255, 255, 255, 0.6);
  color: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    border-color 140ms ease,
    background-color 140ms ease,
    box-shadow 140ms ease;
}

.annotate-kit:hover {
  border-color: rgba(22, 121, 95, 0.35);
  background: rgba(255, 255, 255, 0.9);
}

.annotate-kit.is-active {
  border-color: rgba(22, 121, 95, 0.65);
  background: rgba(22, 121, 95, 0.06);
  box-shadow: 0 0 0 2px rgba(22, 121, 95, 0.1);
}

.annotate-kit__thumb {
  display: grid;
  flex: none;
  width: 54px;
  height: 42px;
  overflow: hidden;
  place-items: center;
  border-radius: 7px;
  background: rgba(0, 0, 0, 0.04);
  color: #a0a6a2;
  font-size: 8px;
}

.annotate-kit__thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.annotate-kit__body {
  display: grid;
  flex: 1;
  gap: 3px;
  min-width: 0;
  direction: ltr;
  text-align: right;
}

.annotate-kit__name {
  overflow: hidden;
  color: #333b38;
  font-size: 11px;
  text-align: right;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.annotate-kit__meta {
  color: #a0a6a2;
  font-size: 9px;
  font-weight: 300;
  text-align: right;
}

.annotate-view__stage {
  display: grid;
  gap: 12px;
  min-width: 0;
}

.image-tabs {
  display: flex;
  width: min(90%, 1400px);
  gap: 8px;
  overflow-x: auto;
  margin-inline: auto;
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

.annotate-canvas.is-drawing {
  cursor: crosshair;
}

.annotate-canvas__hint {
  position: absolute;
  left: 12px;
  bottom: 12px;
  padding: 5px 10px;
  border-radius: 999px;
  background: rgba(17, 20, 19, 0.72);
  color: #fff;
  font-size: 10px;
  line-height: 1.5;
  pointer-events: none;
}

.bbox {
  position: absolute;
  box-sizing: border-box;
  padding: 0;
  border: 1.5px solid currentColor;
  background: transparent;
  cursor: pointer;
  touch-action: none;
}

.bbox--confirmed {
  color: #e8791e;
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

.bbox--draft {
  border-width: 3px;
  border-style: dashed;
  background: transparent;
  pointer-events: none;
}

.bbox--drawing {
  border-color: #fff;
  background: rgba(255, 255, 255, 0.08);
  box-shadow:
    0 0 0 1px rgba(0, 0, 0, 0.35),
    inset 0 0 0 1px rgba(0, 0, 0, 0.25);
}

.bbox--defining {
  border-color: #f2b705;
  background: rgba(242, 183, 5, 0.14);
  box-shadow: 0 0 0 1px rgba(242, 183, 5, 0.35);
}

.bbox.is-moving {
  opacity: 0.75;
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
  position: sticky;
  top: 30px;
  display: grid;
  align-self: start;
  gap: 12px;
  align-content: start;
  padding: 16px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
}

.panel-card {
  display: grid;
  gap: 12px;
}

.annotate-view__action-card {
  position: sticky;
  top: 0;
  z-index: 3;
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 6px 16px rgba(0, 0, 0, 0.04);
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
}

.annotate-view__action-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}

.annotate-view__action-grid .annotate-view__tool {
  height: 34px;
  padding: 0 5px;
  border-radius: 8px;
  font-size: 10px;
}

.annotate-view__action-grid .annotate-view__tool.is-confirm {
  margin-left: 0;
}

.panel-card--editor {
  position: relative;
}

.annotate-view__panel-sub {
  margin-top: 3px;
  color: #a0a6a2;
  font-size: 10px;
  font-weight: 300;
}

.panel-switch-enter-active,
.panel-switch-leave-active {
  transition: opacity 0.18s ease, transform 0.2s ease;
}

.panel-switch-enter-from {
  opacity: 0;
  transform: translateX(10px);
}

.panel-switch-leave-to {
  opacity: 0;
  transform: translateX(-10px);
}

.annotate-view__panel-arrow {
  position: absolute;
  top: 50%;
  right: -27px;
  z-index: 2;
  display: grid;
  width: 22px;
  height: 46px;
  place-items: center;
  border: 1px solid #16795f;
  border-right: 0;
  border-radius: 999px 0 0 999px;
  background: #16795f;
  box-shadow: -2px 0 8px rgba(22, 121, 95, 0.2);
  color: #fff;
  font-size: 14px;
  cursor: pointer;
  transform: translateY(-50%);
}

.annotate-view__panel-arrow:hover {
  background: #12654f;
  color: #fff;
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

.annotate-view__feedback {
  padding: 7px 10px;
  border-radius: 8px;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.6;
}

.annotate-view__feedback.is-success {
  background: rgba(22, 121, 95, 0.08);
  color: #16795f;
}

.annotate-view__feedback.is-error {
  background: rgba(180, 35, 24, 0.06);
  color: #b42318;
}

.annotate-view__locked {
  padding: 10px 14px;
  border: 1px solid rgba(180, 83, 9, 0.2);
  border-radius: 10px;
  background: rgba(251, 191, 36, 0.08);
  color: #8a5a12;
  font-size: 12px;
  font-weight: 300;
}

.annotation-editor {
  display: grid;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid rgba(0, 0, 0, 0.06);
}

.panel-card--editor .annotation-editor {
  padding-top: 0;
  border-top: 0;
}

.annotation-editor__draw {
  display: grid;
  gap: 8px;
  padding: 14px;
  border: 1px dashed rgba(22, 121, 95, 0.28);
  border-radius: 10px;
  background: rgba(22, 121, 95, 0.04);
  color: #5d6561;
  font-size: 11px;
  font-weight: 300;
}

.annotation-editor__cancel {
  justify-self: start;
  padding: 5px 10px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 10px;
  cursor: pointer;
}

.annotation-editor__field {
  display: grid;
  gap: 4px;
  color: #8a8f8c;
  font-size: 10px;
}

.annotation-editor__field input,
.annotation-editor__field select {
  height: 30px;
  padding: 0 8px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 7px;
  background: #fff;
  color: #111413;
  font-size: 11px;
}

.annotation-editor__row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 8px;
}

.annotation-editor__bbox {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.annotation-editor__hint {
  color: #8a5a17;
  font-size: 10px;
  font-weight: 300;
  line-height: 1.6;
}

.annotation-editor__actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 6px;
}

.annotation-editor__actions button {
  padding: 5px 10px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 10px;
  cursor: pointer;
}

.annotation-editor__actions button.is-primary {
  border-color: #16795f;
  background: #16795f;
  color: #fff;
}

.annotation-editor__actions button.is-danger {
  border-color: rgba(180, 35, 24, 0.25);
  color: #b42318;
}

.annotation-editor__actions button:disabled {
  opacity: 0.45;
  cursor: default;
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

.annotate-view__back {
  position: fixed;
  right: 28px;
  bottom: calc(24px + env(safe-area-inset-bottom));
  z-index: 20;
  padding: 12px 20px;
  border: 0;
  border-radius: 999px;
  background: #16795f;
  color: #fff;
  font-size: 12px;
  box-shadow: 0 10px 24px rgba(22, 121, 95, 0.22);
  cursor: pointer;
}

.annotate-view__back:hover {
  background: #12624d;
}

@media (max-width: 1100px) {
  .annotate-view__head,
  .annotate-picker,
  .image-tabs,
  .annotate-view__layout {
    width: 100%;
  }

  .annotate-view__layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .annotate-view__panel {
    position: static;
    max-width: none;
  }

  .annotate-view__action-card {
    position: static;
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
}
@media (max-width: 640px) {
  .annotate-picker__grid {
    display: flex;
    flex-direction: column;
  }

  .annotate-kit--card {
    width: 100%;
  }
}</style>
