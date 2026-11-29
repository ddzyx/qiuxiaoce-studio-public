<!--
  会话列表侧栏组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/SessionList.vue
  主要职责：提供新建推演入口、关键词本地/服务端全文检索、置顶/按天分组/可折叠归档列表，以及会话重命名/置顶/归档/删除交互。
-->
<template>
  <div class="sessions">
    <div class="sessions-head">
      <button
        class="qxc-btn qxc-btn-primary new-btn"
        :disabled="app.readonly"
        :title="app.readonly ? app.readonlyHint : '新建一个推演会话'"
        @click="app.readonly ? null : store.createSession()"
      >
        <QxcIcon name="studio-plus" :size="16" />
        <span>新建推演</span>
      </button>

      <div class="search-box">
        <QxcIcon name="ui-search" :size="15" class="search-icon" />
        <input v-model.trim="keyword" class="search-input" placeholder="搜索推演记录…" />
        <button
          v-if="keyword"
          type="button"
          class="search-clear"
          aria-label="清空搜索"
          @click="keyword = ''"
        >
          <QxcIcon name="studio-close" :size="13" />
        </button>
      </div>
    </div>

    <div class="list" @scroll="closeMenu">
      <!-- 关键词态：后端全文命中（消息/成果正文，带片段）+ 标题本地匹配 -->
      <template v-if="keyword">
        <div v-if="searching" class="empty">搜索中…</div>
        <template v-else>
          <!-- 全文检索失败时如实提示原因；标题匹配照常展示，不再被错误分支整体隐藏 -->
          <ErrorNotice v-if="searchError" compact brief :error="searchErrorDetail || searchError" title="全文检索失败" />
          <div v-if="hits.length" class="group">
            <div class="group-label">全文命中（<span class="tabular">{{ hits.length }}</span>）</div>
            <div
              v-for="h in hits"
              :key="`hit-${h.session_id}`"
              class="item hit"
              :class="{ active: h.session_id === store.currentId }"
              @click="store.selectSession(h.session_id)"
            >
              <div class="hit-main">
                <div class="hit-title-row">
                  <span class="item-title">{{ h.title || '未命名推演' }}</span>
                  <span v-if="isSessionRunning(sessionById(h.session_id))" class="state-chip running">
                    <i class="running-dot" aria-hidden="true" />
                    <span>推演中</span>
                  </span>
                  <span
                    v-if="(sessionById(h.session_id)?.credits_used || 0) > 0"
                    class="state-chip credits tabular"
                    :title="`该会话累计消耗 ${sessionById(h.session_id).credits_used} 点`"
                  >{{ sessionById(h.session_id).credits_used }}点</span>
                  <span v-if="sessionById(h.session_id)?.pinned" class="state-chip pinned">置顶</span>
                  <span v-else-if="isArchived(sessionById(h.session_id))" class="state-chip archived">已归档</span>
                </div>
                <span
                  v-for="(f, i) in h.hits"
                  :key="i"
                  class="hit-snippet"
                  :class="{ report: f.kind.startsWith('report:') }"
                >{{ f.kind.startsWith('report:') ? '成果' : '对话' }} · {{ f.snippet }}</span>
              </div>
            </div>
          </div>
          <div v-if="titleMatches.length" class="group">
            <div class="group-label">
              {{ searchError ? '标题匹配（降级）' : '标题匹配' }}（<span class="tabular">{{ titleMatches.length }}</span>）
            </div>
            <div
              v-for="s in titleMatches"
              :key="`title-${s.id}`"
              class="item"
              :class="{ active: s.id === store.currentId, 'menu-open': menu.session?.id === s.id }"
              @click="store.selectSession(s.id)"
            >
              <span class="item-title">{{ s.title || '未命名推演' }}</span>
              <span v-if="isSessionRunning(s)" class="state-chip running">
                <i class="running-dot" aria-hidden="true" />
                <span>推演中</span>
              </span>
              <span v-if="s.pinned" class="state-chip pinned">置顶</span>
              <span v-else-if="isArchived(s)" class="state-chip archived">已归档</span>
              <button
                v-if="!app.readonly"
                type="button"
                class="item-act act-more"
                :aria-label="`更多操作 ${s.title || '未命名推演'}`"
                title="更多操作"
                @click.stop="toggleMenu($event, s)"
              >
                <QxcIcon name="studio-more" :size="14" />
              </button>
            </div>
          </div>
          <div v-if="!hits.length && !titleMatches.length" class="empty">
            没有匹配「{{ keyword }}」的推演
          </div>
        </template>
      </template>

      <!-- 无关键词：已置顶 + 按天分组 + 可折叠已归档 -->
      <template v-else>
        <ErrorNotice v-if="store.listError" compact brief :error="store.listErrorDetail || store.listError" title="会话操作未完成" />

        <div v-for="section in listSections" :key="section.key" class="group" :class="`group-${section.kind}`">
          <button
            v-if="section.kind === 'archived'"
            type="button"
            class="archive-toggle"
            :aria-expanded="archivedOpen"
            @click="archivedOpen = !archivedOpen"
          >
            <span class="archive-toggle-left">
              <QxcIcon name="studio-archive" :size="13" />
              <span>{{ section.label }}（<span class="tabular">{{ section.items.length }}</span>）</span>
            </span>
            <QxcIcon
              name="studio-chevron-down"
              :size="13"
              class="archive-chevron"
              :class="{ open: archivedOpen }"
            />
          </button>
          <div v-else class="group-label" :class="{ 'has-icon': section.kind === 'pinned' }">
            <QxcIcon v-if="section.kind === 'pinned'" name="studio-pin" :size="12" />
            <span>{{ section.label }}</span>
            <span v-if="section.kind === 'pinned'" class="group-count tabular">{{ section.items.length }}</span>
          </div>

          <template v-if="section.kind !== 'archived' || archivedOpen">
            <div
              v-for="s in section.items"
              :key="s.id"
              class="item"
              :class="{
                active: s.id === store.currentId,
                pinned: Boolean(s.pinned),
                archived: isArchived(s),
                editing: editingId === s.id,
                'menu-open': menu.session?.id === s.id,
              }"
              @click="editingId === s.id ? null : store.selectSession(s.id)"
            >
              <!-- 行内重命名态 -->
              <div v-if="editingId === s.id" class="edit-row" @click.stop>
                <input
                  ref="editInputEl"
                  v-model="editingTitle"
                  class="edit-input"
                  maxlength="200"
                  placeholder="输入会话名称…"
                  @keydown.enter.prevent="commitRename(s)"
                  @keydown.esc.prevent="cancelRename"
                  @blur="commitRename(s)"
                />
                <button
                  type="button"
                  class="edit-btn ok"
                  title="保存名称 (Enter)"
                  aria-label="保存名称"
                  @mousedown.prevent="commitRename(s)"
                >
                  <QxcIcon name="studio-check" :size="13" />
                </button>
                <button
                  type="button"
                  class="edit-btn cancel"
                  title="取消重命名 (Esc)"
                  aria-label="取消重命名"
                  @mousedown.prevent="cancelRename"
                >
                  <QxcIcon name="studio-close" :size="13" />
                </button>
              </div>

              <!-- 常规展示态：双击标题也可直接重命名 -->
              <template v-else>
                <span
                  class="item-title"
                  :title="`${s.title || '未命名推演'}${app.readonly ? '' : '（双击可重命名）'}`"
                  @dblclick.stop="app.readonly ? null : startRename(s)"
                >
                  {{ s.title || '未命名推演' }}
                </span>

                <!-- 后台运行呼吸指示（悬停时让位给快捷操作栏） -->
                <span v-if="isSessionRunning(s)" class="state-chip running item-running-chip" title="该会话正在后台推演，点击即可重连查看实时进度">
                  <i class="running-dot" aria-hidden="true" />
                  <span>推演中</span>
                </span>

                <!-- 会话累计 API 扣点徽标（悬停时让位给快捷操作栏） -->
                <span
                  v-if="(s.credits_used || 0) > 0"
                  class="state-chip credits item-credits-chip tabular"
                  :title="`该会话共调用球小策数据 ${s.cloud_calls || 0} 次，消耗 ${s.credits_used} 点`"
                >
                  {{ s.credits_used }}点
                </span>

                <!-- 置顶空闲标记（悬停时让位给快捷操作栏） -->
                <span v-if="s.pinned" class="pin-indicator" title="已置顶">
                  <QxcIcon name="studio-pin" :size="12" />
                </span>

                <!-- 悬浮快捷操作栏：归档 / 置顶 / 更多 ⋮ -->
                <div v-if="!app.readonly" class="item-actions" @click.stop>
                  <button
                    type="button"
                    class="item-act"
                    :title="isArchived(s) ? '取消归档' : '归档会话'"
                    :aria-label="isArchived(s) ? `取消归档 ${s.title || '未命名推演'}` : `归档 ${s.title || '未命名推演'}`"
                    @click.stop="onToggleArchive(s)"
                  >
                    <QxcIcon name="studio-archive" :size="13" />
                  </button>
                  <button
                    v-if="!isArchived(s)"
                    type="button"
                    class="item-act"
                    :class="{ 'is-pinned': s.pinned }"
                    :title="s.pinned ? '取消置顶' : '置顶会话'"
                    :aria-label="s.pinned ? `取消置顶 ${s.title || '未命名推演'}` : `置顶 ${s.title || '未命名推演'}`"
                    @click.stop="onTogglePin(s)"
                  >
                    <QxcIcon name="studio-pin" :size="13" />
                  </button>
                  <button
                    type="button"
                    class="item-act act-more"
                    :class="{ open: menu.session?.id === s.id }"
                    title="更多操作（重命名 / 置顶 / 归档 / 删除）"
                    :aria-label="`更多操作 ${s.title || '未命名推演'}`"
                    @click.stop="toggleMenu($event, s)"
                  >
                    <QxcIcon name="studio-more" :size="14" />
                  </button>
                </div>
              </template>
            </div>
          </template>
        </div>

        <div v-if="!store.sessions.length" class="empty">还没有推演，点上方新建一个吧</div>
      </template>
    </div>

    <!-- ⋮ 更多操作悬浮菜单（Teleport 挂载避免被侧栏滚动容器裁剪） -->
    <Teleport to="body">
      <div
        v-if="menu.session"
        ref="menuEl"
        class="session-ctx-menu"
        :style="{ top: `${menu.top}px`, left: `${menu.left}px` }"
        role="menu"
        @click.stop
      >
        <button type="button" class="ctx-item" role="menuitem" @click="handleMenuAction('rename')">
          <QxcIcon name="studio-edit" :size="14" />
          <span>修改名称</span>
        </button>
        <button type="button" class="ctx-item" role="menuitem" @click="handleMenuAction('pin')">
          <QxcIcon name="studio-pin" :size="14" />
          <span>{{ menuPinLabel }}</span>
        </button>
        <button type="button" class="ctx-item" role="menuitem" @click="handleMenuAction('archive')">
          <QxcIcon name="studio-archive" :size="14" />
          <span>{{ isArchived(menu.session) ? '取消归档' : '归档会话' }}</span>
        </button>
        <div class="ctx-sep" />
        <button type="button" class="ctx-item danger" role="menuitem" @click="handleMenuAction('delete')">
          <QxcIcon name="studio-trash" :size="14" />
          <span>删除会话</span>
        </button>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'
import { api } from '../../api/client'
import ErrorNotice from '../common/ErrorNotice.vue'

/** 会话列表：新建入口 + 检索 + 置顶/按天/归档分组 + 行内重命名与更多菜单。 */
const store = useChatStore()
const app = useAppStore()
const keyword = ref('')
const hits = ref([])
const searching = ref(false)
const searchError = ref('')
/** 检索失败的完整信息（ApiError），供 ErrorNotice 展示 msg + fix */
const searchErrorDetail = ref(null)
let timer = null

/** 已归档折叠开关（默认折叠，点击展开） */
const archivedOpen = ref(false)

/** 行内重命名状态 */
const editingId = ref(null)
const editingTitle = ref('')
const editInputEl = ref(null)
let renameBusy = false

/** ⋮ 悬浮菜单状态 */
const menuEl = ref(null)
const menu = reactive({
  session: null,
  top: 0,
  left: 0,
})

function isArchived(session) {
  return Boolean(session && (session.archived || session.status === 'archived'))
}

function isSessionRunning(session) {
  return Boolean(session && (session.running || (store.running && store._streamSessionId === session.id)))
}

function sessionById(id) {
  return store.sessions.find((s) => s.id === id) || null
}

/** 统一拼装三段会话分组，模板无需重复渲染 */
const listSections = computed(() => {
  const sections = []
  if (store.pinnedSessions.length) {
    sections.push({
      key: 'pinned',
      label: '已置顶',
      kind: 'pinned',
      items: store.pinnedSessions,
    })
  }
  for (const g of store.groupedSessions) {
    sections.push({
      key: `day-${g.label}`,
      label: g.label,
      kind: 'day',
      items: g.items,
    })
  }
  if (store.archivedSessions.length) {
    sections.push({
      key: 'archived',
      label: '已归档',
      kind: 'archived',
      items: store.archivedSessions,
    })
  }
  return sections
})

const menuPinLabel = computed(() => {
  if (!menu.session) return '置顶会话'
  if (isArchived(menu.session)) return '取消归档并置顶'
  return menu.session.pinned ? '取消置顶' : '置顶会话'
})

/** 关键词变更：防抖 300ms 打服务端全文检索（标题匹配本地即时给）。 */
watch(keyword, (kw) => {
  closeMenu()
  clearTimeout(timer)
  searchError.value = ''
  searchErrorDetail.value = null
  if (!kw) {
    hits.value = []
    searching.value = false
    return
  }
  searching.value = true
  timer = setTimeout(runSearch, 300)
})

/** 执行服务端全文检索 */
async function runSearch() {
  const kw = keyword.value
  try {
    const rows = await api.get('/api/sessions/search', { query: { q: kw } })
    if (kw !== keyword.value) return
    hits.value = Array.isArray(rows) ? rows : []
    searchErrorDetail.value = null
  } catch (e) {
    if (kw !== keyword.value) return
    searchError.value = `全文检索不可用：${e?.msg || '请求失败'}（已退化为标题匹配）`
    searchErrorDetail.value = e?.type ? e : null
    hits.value = []
  } finally {
    if (kw === keyword.value) searching.value = false
  }
}

/** 标题本地匹配（全文命中里已有的会话不重复展示）。 */
const titleMatches = computed(() => {
  if (!keyword.value) return []
  const kw = keyword.value.toLowerCase()
  const hitIds = new Set(hits.value.map((h) => h.session_id))
  return store.sessions.filter(
    (s) => !hitIds.has(s.id) && (s.title || '未命名推演').toLowerCase().includes(kw),
  )
})

/** 进入行内重命名 */
async function startRename(session) {
  closeMenu()
  if (isArchived(session)) archivedOpen.value = true
  editingId.value = session.id
  editingTitle.value = session.title || ''
  await nextTick()
  const raw = Array.isArray(editInputEl.value) ? editInputEl.value[0] : editInputEl.value
  if (raw && typeof raw.focus === 'function') {
    raw.focus()
    raw.select()
  }
}

function cancelRename() {
  editingId.value = null
  editingTitle.value = ''
}

async function commitRename(session) {
  if (editingId.value !== session.id || renameBusy) return
  const nextTitle = editingTitle.value.trim()
  const origTitle = (session.title || '').trim()
  editingId.value = null
  editingTitle.value = ''
  if (!nextTitle || nextTitle === origTitle) return
  renameBusy = true
  try {
    await store.renameSession(session.id, nextTitle)
  } finally {
    renameBusy = false
  }
}

async function onTogglePin(session) {
  closeMenu()
  await store.togglePinSession(session.id)
}

async function onToggleArchive(session) {
  closeMenu()
  const updated = await store.toggleArchiveSession(session.id)
  if (updated && updated.archived) {
    // 归档后仍允许在需要时展开查看，此处不强制展开以免打断当前视野
  }
}

function toggleMenu(event, session) {
  if (menu.session?.id === session.id) {
    closeMenu()
    return
  }
  const rect = event.currentTarget.getBoundingClientRect()
  const menuWidth = 166
  const menuHeight = 168
  const left = Math.max(8, Math.min(rect.right - menuWidth + 4, window.innerWidth - menuWidth - 8))
  const top = Math.max(8, Math.min(rect.bottom + 4, window.innerHeight - menuHeight - 8))
  menu.session = session
  menu.top = Math.round(top)
  menu.left = Math.round(left)
}

function closeMenu() {
  menu.session = null
}

async function handleMenuAction(action) {
  const target = menu.session
  closeMenu()
  if (!target) return
  if (action === 'rename') {
    await startRename(target)
  } else if (action === 'pin') {
    await store.togglePinSession(target.id)
  } else if (action === 'archive') {
    await store.toggleArchiveSession(target.id)
  } else if (action === 'delete') {
    onDelete(target)
  }
}

/** 删除确认后执行。 */
function onDelete(session) {
  if (window.confirm(`删除推演「${session.title || '未命名推演'}」？消息记录将一并清除。`)) {
    store.deleteSession(session.id)
  }
}

function onGlobalPointerDown(e) {
  if (!menu.session) return
  if (menuEl.value && menuEl.value.contains(e.target)) return
  if (e.target && e.target.closest && e.target.closest('.act-more')) return
  closeMenu()
}

function onGlobalKeyDown(e) {
  if (e.key === 'Escape' && menu.session) {
    closeMenu()
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', onGlobalPointerDown)
  document.addEventListener('keydown', onGlobalKeyDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onGlobalPointerDown)
  document.removeEventListener('keydown', onGlobalKeyDown)
})
</script>

<style scoped>
.sessions {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: transparent;
}

.sessions-head {
  padding: 14px 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex-shrink: 0;
}

.new-btn {
  width: 100%;
  height: 38px;
  border-radius: var(--r-md);
  font-size: 13.5px;
}

.search-box {
  display: flex;
  align-items: center;
  gap: 7px;
  height: 34px;
  padding: 0 10px;
  background: rgba(255, 255, 255, 0.82);
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion), background-color var(--qxc-motion);
}

.search-box:focus-within {
  background: var(--surface);
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}

.search-icon {
  flex-shrink: 0;
}

.search-input {
  flex: 1;
  min-width: 0;
  border: none;
  background: transparent;
  color: var(--ink-1);
  font-size: 12.5px;
  outline: none;
}

.search-input::placeholder {
  color: var(--ink-3);
}

.search-clear {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  padding: 2px;
  border-radius: var(--r-pill);
  opacity: 0.7;
  transition: opacity var(--qxc-motion);
}
.search-clear:hover {
  opacity: 1;
}

.list {
  flex: 1;
  overflow-y: auto;
  padding: 2px 10px 14px;
}

.group + .group {
  margin-top: 6px;
}

.group-label {
  padding: 8px 8px 5px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.03em;
  color: var(--ink-3);
  display: flex;
  align-items: center;
  gap: 5px;
}

.group-label.has-icon {
  color: var(--pitch-700);
}

.group-count {
  margin-left: auto;
  font-size: 10.5px;
  font-weight: 600;
  color: var(--ink-3);
}

.group-archived {
  margin-top: 10px;
  padding-top: 6px;
  border-top: 1px dashed var(--hairline);
}

.archive-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 8px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-2);
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
  transition: background-color var(--qxc-motion), color var(--qxc-motion);
}

.archive-toggle:hover {
  background: rgba(255, 255, 255, 0.72);
  color: var(--ink-1);
}

.archive-toggle-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.archive-chevron {
  transition: transform 0.18s ease;
}

.archive-chevron.open {
  transform: rotate(180deg);
}

.item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 9px 11px;
  margin-bottom: 3px;
  border-radius: var(--r-md);
  border: 1px solid transparent;
  cursor: pointer;
  transition: all var(--qxc-motion);
}

.item:hover,
.item.menu-open {
  background: rgba(255, 255, 255, 0.85);
}

.item.active {
  background: var(--surface);
  border-color: var(--hairline);
  box-shadow: var(--shadow-card);
  padding-left: 14px;
}

.item.active::before {
  content: '';
  position: absolute;
  left: 4px;
  top: 8px;
  bottom: 8px;
  width: 3px;
  border-radius: var(--r-pill);
  background: linear-gradient(180deg, var(--pitch-500) 0%, var(--pitch-700) 100%);
}

.item.active .item-title {
  color: var(--pitch-800);
  font-weight: 700;
}

.item.archived .item-title {
  color: var(--ink-2);
}

.item.editing {
  padding: 5px 8px;
  background: var(--surface);
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}

.item-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-1);
}

.pin-indicator {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  opacity: 0.72;
}

.item:hover .pin-indicator,
.item.menu-open .pin-indicator,
.item:hover .item-running-chip,
.item.menu-open .item-running-chip,
.item:hover .item-credits-chip,
.item.menu-open .item-credits-chip {
  display: none;
}

.state-chip.credits {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: var(--r-pill);
  background: var(--gold-50, #fffbeb);
  border: 1px solid rgba(217, 119, 6, 0.22);
  color: var(--gold-700, #b45309);
  font-size: 10.5px;
  font-weight: 700;
  flex-shrink: 0;
}

.item-actions {
  display: none;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
  margin-left: auto;
}

.item:hover .item-actions,
.item.menu-open .item-actions {
  display: inline-flex;
}

.item-act {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  padding: 0;
  cursor: pointer;
  opacity: 0.78;
  transition: background-color var(--qxc-motion), opacity var(--qxc-motion), transform 0.12s ease;
}

.item-act:hover,
.item-act.open {
  opacity: 1;
  background: var(--pitch-50);
}

.item-act.is-pinned {
  opacity: 1;
  background: rgba(5, 150, 105, 0.12);
}

.edit-row {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
}

.edit-input {
  flex: 1;
  min-width: 0;
  border: none;
  background: transparent;
  color: var(--ink-1);
  font-size: 12.5px;
  font-weight: 600;
  outline: none;
  padding: 2px 4px;
}

.edit-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  padding: 0;
  cursor: pointer;
  flex-shrink: 0;
}

.edit-btn:hover {
  background: var(--surface-2);
}

.state-chip {
  flex-shrink: 0;
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: var(--r-pill);
  line-height: 1.5;
}

.state-chip.pinned {
  background: var(--pitch-50);
  color: var(--pitch-700);
}

.state-chip.running {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: rgba(5, 150, 105, 0.12);
  color: var(--pitch-700);
}

.running-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--pitch-600, #059669);
  animation: qxc-session-pulse 1.3s ease-in-out infinite;
}

@keyframes qxc-session-pulse {
  0%, 100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.4;
    transform: scale(0.75);
  }
}

.state-chip.archived {
  background: var(--surface-2);
  color: var(--ink-3);
}

.empty {
  padding: 32px 12px;
  text-align: center;
  font-size: 12.5px;
  color: var(--ink-3);
}

/* 全文命中项：标题 + 最多 3 条片段 */
.item.hit {
  align-items: flex-start;
}

.hit-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.hit-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.hit-snippet {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--ink-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hit-snippet.report {
  color: var(--pitch-700);
  font-weight: 500;
}

@media (hover: none), (max-width: 768px) {
  .item-actions {
    display: inline-flex;
  }
  .pin-indicator {
    display: none;
  }
}
</style>

<style>
.session-ctx-menu {
  position: fixed;
  z-index: 2600;
  width: 166px;
  padding: 5px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.98);
  border: 1px solid rgba(15, 23, 42, 0.08);
  box-shadow: 0 12px 32px rgba(11, 22, 35, 0.14), 0 2px 6px rgba(11, 22, 35, 0.06);
  backdrop-filter: blur(12px);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.session-ctx-menu .ctx-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--ink-1, #0f172a);
  font-size: 12.5px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.session-ctx-menu .ctx-item:hover {
  background: var(--pitch-50, #ecfdf5);
  color: var(--pitch-800, #065f46);
}

.session-ctx-menu .ctx-item.danger {
  color: #be123c;
}

.session-ctx-menu .ctx-item.danger:hover {
  background: #fff1f2;
  color: #9f1239;
}

.session-ctx-menu .ctx-sep {
  height: 1px;
  margin: 3px 6px;
  background: rgba(15, 23, 42, 0.07);
}
</style>
