<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useKits } from '../../composables/useKits.js'
import { fileUrl } from '../../api/client.js'
import { annotationSummaryText } from '../../utils/display.js'
import AsyncState from '../../components/AsyncState.vue'
import BaseButton from '../../components/BaseButton.vue'
import ConfirmDialog from '../../components/ConfirmDialog.vue'
import StatusBadge from '../../components/StatusBadge.vue'
import { formatDate } from '../../utils/format.js'

const {
  kits,
  meta,
  filters,
  loading,
  error,
  creating,
  createError,
  createForm,
  draftKits,
  checkingDrafts,
  page,
  pageCount,
  isEmpty,
  load,
  applyFilters,
  goPage,
  resetCreate,
  checkDrafts,
  create,
  deleteTarget,
  deleteInfo,
  deleteLoading,
  deleteBusy,
  deleteError,
  prepareDelete,
  confirmDelete,
  cancelDelete,
} = useKits()

const showCreate = ref(false)
const showDraftWarning = ref(false)
const router = useRouter()

function openKit(kit) {
  router.push({ name: 'workspace-kit-detail', params: { kitId: kit.id } })
}

function continueKit(kit) {
  if (kit.status === 'draft') {
    router.push({
      name: 'workspace-kit-setup',
      params: { kitId: kit.id, step: 'upload' },
    })
    return
  }
  openKit(kit)
}

function resumeDraft(draft) {
  showDraftWarning.value = false
  continueKit(draft)
}

async function openCreate() {
  resetCreate()
  showDraftWarning.value = false
  await checkDrafts()
  if (draftKits.value.length) {
    showDraftWarning.value = true
    return
  }
  showCreate.value = true
}

function continueCreate() {
  showDraftWarning.value = false
  showCreate.value = true
}

async function submitCreate() {
  const created = await create()
  if (!created) return
  showCreate.value = false
  if (created?.id) {
    router.push({
      name: 'workspace-kit-setup',
      params: { kitId: created.id, step: 'upload' },
    })
  } else {
    router.push({ name: 'workspace-kits' })
  }
}

onMounted(load)
</script>

<template>
  <section class="kits-view">
    <header class="kits-view__head">
      <div>
        <p class="kits-view__eyebrow">Kits</p>
        <h2 class="kits-view__title">套件库</h2>
        <p class="kits-view__sub">共 {{ meta.total }} 个套件</p>
      </div>
      <BaseButton
        variant="secondary"
        size="md"
        :disabled="checkingDrafts"
        @click="openCreate"
      >
        {{ checkingDrafts ? '检查草稿…' : '新建套件' }}
      </BaseButton>
    </header>

    <div class="kits-view__toolbar">
      <input
        v-model="filters.q"
        class="kits-view__search"
        type="search"
        placeholder="搜索套件名称"
        @keyup.enter="applyFilters"
      />
      <select v-model="filters.status" class="kits-view__select" @change="applyFilters">
        <option value="">全部状态</option>
        <option value="draft">草稿</option>
        <option value="annotating">标注中</option>
        <option value="ready">已发布</option>
        <option value="archived">已归档</option>
      </select>
      <button type="button" class="kits-view__refresh" :disabled="loading" @click="applyFilters">
        刷新
      </button>
    </div>

    <AsyncState
      :loading="loading"
      :error="error"
      :empty="isEmpty"
      empty-text="还没有套件，先新建一个吧。"
      @retry="load"
    >
      <div class="kits-grid">
        <article
          v-for="kit in kits"
          :key="kit.id"
          class="kit-card"
          @click="openKit(kit)"
        >
          <div class="kit-card__thumb">
            <img
              v-if="kit.standard_image?.relative_url"
              :src="fileUrl(kit.standard_image.relative_url)"
              :alt="kit.name"
              loading="lazy"
            />
            <span v-else class="kit-card__thumb-empty">无标准图</span>
          </div>
          <div class="kit-card__body">
            <div class="kit-card__row">
              <h3 class="kit-card__name">{{ kit.name }}</h3>
              <StatusBadge :status="kit.status" />
            </div>
            <p v-if="kit.description" class="kit-card__desc">{{ kit.description }}</p>
            <p class="kit-card__meta">标注：{{ annotationSummaryText(kit.annotation_summary) }}</p>
            <p class="kit-card__meta">更新：{{ formatDate(kit.updated_at) }}</p>
            <div class="kit-card__actions">
              <button
                v-if="kit.status !== 'ready'"
                type="button"
                class="kit-card__continue"
                @click.stop="continueKit(kit)"
              >
                {{ kit.status === 'draft' ? '继续创建' : '继续完成' }}
              </button>
              <button type="button" class="kit-card__delete" @click.stop="prepareDelete(kit)">
                删除套件
              </button>
            </div>
          </div>
        </article>
      </div>
    </AsyncState>

    <footer v-if="meta.total > 0" class="kits-view__pager">
      <button type="button" :disabled="filters.offset <= 0" @click="goPage(-1)">上一页</button>
      <span>{{ page }} / {{ pageCount }}</span>
      <button
        type="button"
        :disabled="filters.offset + meta.limit >= meta.total"
        @click="goPage(1)"
      >
        下一页
      </button>
    </footer>

    <div v-if="showDraftWarning" class="modal-backdrop" @click.self="showDraftWarning = false">
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="draft-warning-title">
        <h3 id="draft-warning-title" class="modal__title">还有未完成的草稿</h3>
        <p class="draft-warning__text">检测到 {{ draftKits.length }} 个草稿套件：</p>
        <ul class="draft-warning__list">
          <li v-for="draft in draftKits" :key="draft.id">
            <span>{{ draft.name }}</span>
            <button type="button" class="draft-warning__resume" @click="resumeDraft(draft)">
              继续
            </button>
          </li>
        </ul>
        <p class="draft-warning__text">继续新建会保留这些草稿，之后可以分别进入完成。</p>
        <div class="modal__actions">
          <button type="button" class="modal__cancel" @click="showDraftWarning = false">
            取消
          </button>
          <BaseButton size="md" @click="continueCreate">继续新建</BaseButton>
        </div>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" @click.self="showCreate = false">
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="create-kit-title">
        <h3 id="create-kit-title" class="modal__title">新建套件</h3>
        <label class="modal__field">
          <span>名称</span>
          <input
            v-model="createForm.name"
            maxlength="100"
            placeholder="例如：八路抢答器"
            @keyup.enter="submitCreate"
          />
        </label>
        <label class="modal__field">
          <span>描述（可选）</span>
          <textarea v-model="createForm.description" rows="3" placeholder="用途、班级等备注" />
        </label>
        <p v-if="createError" class="modal__error">
          {{ createError.message || createError }}
        </p>
        <div class="modal__actions">
          <button type="button" class="modal__cancel" @click="showCreate = false">取消</button>
          <BaseButton size="md" :disabled="creating" @click="submitCreate">
            {{ creating ? '创建中…' : '创建' }}
          </BaseButton>
        </div>
      </div>
    </div>

    <ConfirmDialog
      :open="!!deleteTarget"
      title="删除套件"
      :message="
        deleteTarget
          ? `确定删除「${deleteTarget.name}」？图片、标注、检测记录会一起物理删除，不可恢复。`
          : ''
      "
      confirm-text="确认删除"
      :cooldown-ms="5000"
      danger
      :busy="deleteBusy"
      @confirm="confirmDelete"
      @cancel="cancelDelete"
    >
      <div class="delete-summary">
        <p v-if="deleteLoading">正在统计将删除的数据…</p>
        <template v-else-if="deleteInfo">
          <p>图片：{{ deleteInfo.images }} 张</p>
          <p>标注：{{ deleteInfo.annotations }} 个</p>
          <p>检测记录：{{ deleteInfo.records }} 条</p>
        </template>
        <p v-if="deleteError" class="delete-summary__error">
          {{ deleteError.message || deleteError }}
        </p>
      </div>
    </ConfirmDialog>

    <aside class="kits-hint">
      创建好的套件请打开左侧栏点击套件检测上传套件完成检测
    </aside>
  </section>
</template>

<style scoped>
.kits-view {
  display: grid;
  gap: 24px;
}

.kits-view__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
}

.kits-view__eyebrow {
  margin-bottom: 8px;
  color: #a0a6a2;
  font-size: 9px;
  letter-spacing: 0.24em;
  text-transform: uppercase;
}

.kits-view__title {
  color: #111413;
  font-size: 24px;
  font-weight: 200;
  letter-spacing: 0.1em;
  line-height: 1.1;
}

.kits-view__sub {
  margin-top: 8px;
  color: #8a8f8c;
  font-size: 12px;
  font-weight: 300;
}

.kits-view__toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.kits-view__search,
.kits-view__select {
  height: 38px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.7);
  color: #111413;
  font-size: 12px;
  font-weight: 300;
  padding: 0 12px;
}

.kits-view__search {
  width: min(280px, 100%);
}

.kits-view__search:focus,
.kits-view__select:focus {
  outline: none;
  border-color: rgba(22, 121, 95, 0.45);
  box-shadow: 0 0 0 3px rgba(22, 121, 95, 0.08);
}

.kits-view__refresh {
  height: 38px;
  padding: 0 16px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 10px;
  background: transparent;
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.kits-view__refresh:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.03);
}

.kits-view__refresh:disabled {
  opacity: 0.5;
  cursor: default;
}

.kits-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 16px;
}

.kit-card {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid rgba(0, 0, 0, 0.07);
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.68);
  cursor: pointer;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.kit-card:hover {
  border-color: rgba(0, 0, 0, 0.14);
  box-shadow: 0 18px 40px -30px rgba(0, 0, 0, 0.4);
}

.kit-card__thumb {
  display: grid;
  place-items: center;
  aspect-ratio: 16 / 10;
  background: rgba(0, 0, 0, 0.035);
  border-bottom: 1px solid rgba(0, 0, 0, 0.05);
  overflow: hidden;
}

.kit-card__thumb img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.kit-card__thumb-empty {
  color: #a0a6a2;
  font-size: 11px;
  letter-spacing: 0.12em;
}

.kit-card__body {
  display: grid;
  gap: 7px;
  padding: 14px 16px 16px;
}

.kit-card__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.kit-card__name {
  min-width: 0;
  overflow: hidden;
  color: #111413;
  font-size: 14px;
  font-weight: 400;
  letter-spacing: 0.04em;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kit-card__desc {
  display: -webkit-box;
  overflow: hidden;
  color: #6f7672;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.6;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.kit-card__meta {
  color: #8a8f8c;
  font-size: 11px;
  font-weight: 300;
}

.kit-card__actions {
  display: flex;
  justify-content: flex-end;
  gap: 6px;
  margin-top: 2px;
}

.kit-card__continue {
  padding: 3px 10px;
  border: 1px solid rgba(22, 121, 95, 0.2);
  border-radius: 999px;
  background: transparent;
  color: #16795f;
  font-size: 10px;
  cursor: pointer;
}

.kit-card__continue:hover {
  background: rgba(22, 121, 95, 0.06);
}

.kit-card__delete {
  padding: 3px 10px;
  border: 1px solid rgba(180, 35, 24, 0.18);
  border-radius: 999px;
  background: transparent;
  color: #b42318;
  font-size: 10px;
  cursor: pointer;
}

.kit-card__delete:hover {
  background: rgba(180, 35, 24, 0.06);
}

.delete-summary {
  display: grid;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  border-radius: 10px;
  background: rgba(0, 0, 0, 0.02);
  color: #5d6561;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.delete-summary__error {
  color: #b42318;
}

.kits-hint {
  position: fixed;
  right: 24px;
  bottom: 24px;
  z-index: 20;
  width: 280px;
  padding: 12px 14px;
  border: 1px solid rgba(22, 121, 95, 0.18);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.92);
  color: #5d6561;
  font-size: 11px;
  font-weight: 300;
  line-height: 1.7;
  box-shadow: 0 18px 50px -30px rgba(0, 0, 0, 0.4);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}

.draft-warning__text {
  color: #5d6561;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.7;
}

.draft-warning__list {
  max-height: 120px;
  overflow-y: auto;
  margin: 0;
  padding-left: 18px;
  color: #333b38;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.8;
}

.draft-warning__list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.draft-warning__resume {
  padding: 2px 9px;
  border: 1px solid rgba(22, 121, 95, 0.2);
  border-radius: 999px;
  background: transparent;
  color: #16795f;
  font-size: 10px;
  cursor: pointer;
}

@media (max-width: 900px) {
  .kits-hint {
    position: static;
    width: auto;
  }
}

.kits-view__pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 16px;
  color: #8a8f8c;
  font-size: 12px;
}

.kits-view__pager button {
  padding: 6px 14px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #333b38;
  font-size: 12px;
  cursor: pointer;
}

.kits-view__pager button:hover:not(:disabled) {
  background: rgba(0, 0, 0, 0.04);
}

.kits-view__pager button:disabled {
  opacity: 0.4;
  cursor: default;
}

.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 50;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(17, 20, 19, 0.28);
  backdrop-filter: blur(4px);
}

.modal {
  width: min(440px, 100%);
  display: grid;
  gap: 16px;
  padding: 28px;
  border: 1px solid rgba(255, 255, 255, 0.7);
  border-radius: 20px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 30px 80px -40px rgba(0, 0, 0, 0.5);
}

.modal__title {
  color: #111413;
  font-size: 18px;
  font-weight: 300;
  letter-spacing: 0.08em;
}

.modal__field {
  display: grid;
  gap: 6px;
  color: #6f7672;
  font-size: 11px;
  font-weight: 300;
}

.modal__field input,
.modal__field textarea {
  width: 100%;
  padding: 9px 12px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 10px;
  background: #fff;
  color: #111413;
  font-size: 13px;
  font-weight: 300;
  resize: vertical;
}

.modal__field input:focus,
.modal__field textarea:focus {
  outline: none;
  border-color: rgba(22, 121, 95, 0.45);
  box-shadow: 0 0 0 3px rgba(22, 121, 95, 0.08);
}

.modal__error {
  color: #b42318;
  font-size: 12px;
  font-weight: 300;
  line-height: 1.6;
}

.modal__actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.modal__cancel {
  padding: 0 18px;
  border: 1px solid rgba(0, 0, 0, 0.1);
  border-radius: 999px;
  background: transparent;
  color: #5d6561;
  font-size: 12px;
  cursor: pointer;
}

.modal__cancel:hover {
  background: rgba(0, 0, 0, 0.04);
}

@media (max-width: 640px) {
  .kits-view__head {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
