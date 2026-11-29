<!--
  二次开发会话列表侧栏组件（DevSessionList.vue · 对齐推演区 SessionList 交互）。

  所属模块：web/src/components/dev。
  主要职责：
  1. 新建二开会话、关键词检索（标题 + 正文）、置顶/按天分组/可折叠归档列表；
  2. 支持行内重命名、置顶、归档、删除及运行中呼吸灯徽标；
  3. 底部提供常驻切换卡，一键在「开发会话」与「二开指南与文档」之间切换。
-->
<template>
  <div class="sessions">
    <div class="sessions-head">
      <button
        type="button"
        class="qxc-btn qxc-btn-primary new-btn"
        title="新建一个二次开发会话（默认先出方案再动手）"
        @click="dev.startBlankNewSession()"
      >
        <QxcIcon name="studio-plus" :size="16" />
        <span>新建二开会话</span>
      </button>

      <div class="search-box">
        <QxcIcon name="ui-search" :size="15" class="search-icon" />
        <input v-model.trim="keyword" class="search-input" placeholder="搜索二开会话…" />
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
      <!-- 搜索结果态 -->
      <template v-if="keyword">
        <div v-if="searching" class="empty">搜索中…</div>
        <template v-else>
          <ErrorNotice v-if="searchError" compact brief :error="searchError" title="检索失败" />
          <div v-if="hits.length" class="group">
            <div class="group-label">检索命中（<span class="tabular">{{ hits.length }}</span>）</div>
            <div
              v-for="h in hits"
              :key="`hit-${h.session_id}`"
              class="item hit"
              :class="{ active: dev.viewMode === 'chat' && h.session_id === dev.currentId }"
              @click="dev.selectSession(h.session_id)"
            >
              <div class="hit-main">
                <div class="hit-title-row">
                  <span class="item-title">{{ h.title || '未命名二开' }}</span>
                </div>
                <span v-for="(f, i) in h.hits" :key="i" class="hit-snippet">
                  {{ f.snippet }}
                </span>
              </div>
            </div>
          </div>
          <div v-if="!hits.length && !searchError" class="empty">
            没有匹配「{{ keyword }}」的二开会话
          </div>
        </template>
      </template>

      <!-- 默认列表态：置顶 + 按天分组 + 可折叠归档 -->
      <template v-else>
        <ErrorNotice v-if="dev.listError" compact brief :error="dev.listError" title="会话加载失败" />

        <div v-for="section in listSections" :key="section.key" class="group">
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
                active: dev.viewMode === 'chat' && s.id === dev.currentId,
                pinned: Boolean(s.pinned),
                archived: isArchived(s),
                editing: editingId === s.id,
                'menu-open': menu.session?.id === s.id,
              }"
              @click="editingId === s.id ? null : dev.selectSession(s.id)"
            >
              <div v-if="editingId === s.id" class="edit-row" @click.stop>
                <input
                  ref="editInputEl"
                  v-model="editingTitle"
                  class="edit-input"
                  maxlength="80"
                  placeholder="输入会话名称…"
                  @keydown.enter.prevent="commitRename(s)"
                  @keydown.esc.prevent="cancelRename"
                  @blur="commitRename(s)"
                />
                <button
                  type="button"
                  class="edit-btn ok"
                  title="保存"
                  @mousedown.prevent="commitRename(s)"
                >
                  <QxcIcon name="studio-check" :size="13" />
                </button>
              </div>

              <template v-else>
                <div class="item-main">
                  <span
                    class="item-title"
                    :title="`${s.title || '新建二开会话'}（双击重命名）`"
                    @dblclick.stop="startRename(s)"
                  >{{ s.title || '新建二开会话' }}</span>
                  <span class="item-sub-row">
                    <span class="mode-dot" :class="s.mode === 'auto_edit' ? 'auto' : 'plan'">
                      {{ s.mode === 'auto_edit' ? '直接改' : '先方案' }}
                    </span>
                    <span v-if="s.message_count" class="msg-cnt tabular">{{ s.message_count }} 条</span>
                  </span>
                </div>

                <span v-if="isSessionRunning(s)" class="state-chip running" title="正在后台执行二开任务">
                  <i class="running-dot" aria-hidden="true" />
                  <span>开发中</span>
                </span>
                <span v-else-if="s.pinned" class="pin-indicator" title="已置顶">
                  <QxcIcon name="studio-pin" :size="12" />
                </span>

                <div class="item-actions" @click.stop>
                  <button
                    type="button"
                    class="item-act act-more"
                    title="更多操作（重命名 / 置顶 / 归档 / 删除）"
                    @click.stop="toggleMenu($event, s)"
                  >
                    <QxcIcon name="studio-more" :size="14" />
                  </button>
                </div>
              </template>
            </div>
          </template>
        </div>

        <div v-if="!dev.sessions.length" class="empty">
          还没有二开会话，右侧选个场景或输入需求即可开始
        </div>
      </template>
    </div>

    <!-- 底部常驻：一键切看二开指南与文档 -->
    <div class="sessions-foot">
      <button
        type="button"
        class="guide-switch-btn"
        :class="{ active: dev.viewMode === 'guide' }"
        @click="dev.setViewMode(dev.viewMode === 'guide' ? 'chat' : 'guide')"
      >
        <QxcIcon name="studio-book" :size="15" />
        <div class="gs-copy">
          <b>{{ dev.viewMode === 'guide' ? '返回二开会话工作台' : '二开指南与文档' }}</b>
          <span>{{ dev.viewMode === 'guide' ? '切回对话与规则注入' : '路线 · 指标 · Prompt · 避坑' }}</span>
        </div>
      </button>
    </div>

    <!-- ⋮ 上下文菜单 -->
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
          <span>{{ menu.session.pinned ? '取消置顶' : '置顶会话' }}</span>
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
import ErrorNotice from '../common/ErrorNotice.vue'
import { api } from '../../api/client'
import { useDevStore } from '../../stores/dev'

const dev = useDevStore()
const keyword = ref('')
const hits = ref([])
const searching = ref(false)
const searchError = ref(null)
const archivedOpen = ref(false)
let searchTimer = null

const editingId = ref('')
const editingTitle = ref('')
const editInputEl = ref(null)

const menuEl = ref(null)
const menu = reactive({ session: null, top: 0, left: 0 })

function isArchived(s) {
  return Boolean(s && (s.archived || s.status === 'archived'))
}

function isSessionRunning(s) {
  return Boolean(s && (s.running || (dev.running && dev._streamSessionId === s.id)))
}

const listSections = computed(() => {
  const sections = []
  if (dev.pinnedSessions.length) {
    sections.push({ key: 'pinned', label: '已置顶', kind: 'pinned', items: dev.pinnedSessions })
  }
  for (const g of dev.groupedSessions) {
    sections.push({ key: `day-${g.label}`, label: g.label, kind: 'day', items: g.items })
  }
  if (dev.archivedSessions.length) {
    sections.push({ key: 'archived', label: '已归档', kind: 'archived', items: dev.archivedSessions })
  }
  return sections
})

watch(keyword, (kw) => {
  closeMenu()
  clearTimeout(searchTimer)
  searchError.value = null
  if (!kw) {
    hits.value = []
    searching.value = false
    return
  }
  searching.value = true
  searchTimer = setTimeout(async () => {
    try {
      const rows = await api.get('/api/dev/sessions/search', { query: { q: kw } })
      if (kw === keyword.value) {
        hits.value = Array.isArray(rows) ? rows : []
      }
    } catch (e) {
      if (kw === keyword.value) {
        searchError.value = e
        hits.value = []
      }
    } finally {
      if (kw === keyword.value) searching.value = false
    }
  }, 260)
})

async function startRename(session) {
  closeMenu()
  editingId.value = session.id
  editingTitle.value = session.title || ''
  await nextTick()
  const raw = Array.isArray(editInputEl.value) ? editInputEl.value[0] : editInputEl.value
  raw?.focus?.()
  raw?.select?.()
}

function cancelRename() {
  editingId.value = ''
  editingTitle.value = ''
}

async function commitRename(session) {
  const sid = session.id
  if (editingId.value !== sid) return
  const nextTitle = editingTitle.value.trim()
  cancelRename()
  if (nextTitle && nextTitle !== session.title) {
    await dev.renameSession(sid, nextTitle)
  }
}

function toggleMenu(e, session) {
  if (menu.session?.id === session.id) {
    closeMenu()
    return
  }
  const rect = e.currentTarget.getBoundingClientRect()
  menu.session = session
  menu.top = Math.min(window.innerHeight - 170, rect.bottom + 4)
  menu.left = Math.min(window.innerWidth - 165, Math.max(8, rect.right - 150))
}

function closeMenu() {
  menu.session = null
}

async function handleMenuAction(act) {
  const s = menu.session
  closeMenu()
  if (!s) return
  if (act === 'rename') {
    await startRename(s)
  } else if (act === 'pin') {
    await dev.togglePinSession(s.id)
  } else if (act === 'archive') {
    await dev.toggleArchiveSession(s.id)
  } else if (act === 'delete') {
    if (window.confirm(`确定删除二开会话「${s.title || '新建二开会话'}」吗？（只删对话记录，不会动源码）`)) {
      await dev.removeSession(s.id)
    }
  }
}

function onGlobalClick(e) {
  if (menu.session && menuEl.value && !menuEl.value.contains(e.target)) {
    closeMenu()
  }
}

onMounted(() => window.addEventListener('click', onGlobalClick))
onBeforeUnmount(() => window.removeEventListener('click', onGlobalClick))
</script>

<style scoped>
.sessions {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: rgba(255, 255, 255, 0.62);
  border-right: 1px solid var(--hairline);
}

.sessions-head {
  padding: 14px 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  border-bottom: 1px solid var(--hairline);
}

.new-btn {
  width: 100%;
  justify-content: center;
  height: 38px;
}

.search-box {
  position: relative;
  display: flex;
  align-items: center;
}

.search-icon {
  position: absolute;
  left: 10px;
  pointer-events: none;
}

.search-input {
  width: 100%;
  height: 34px;
  padding: 0 28px 0 32px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-pill);
  background: var(--surface);
  font-size: 12.5px;
  color: var(--ink-1);
  outline: none;
}

.search-input:focus {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}

.search-clear {
  position: absolute;
  right: 8px;
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 2px;
  display: flex;
}

.list {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 8px 8px 12px;
}

.group {
  margin-bottom: 10px;
}

.group-label {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 4px 8px;
  font-size: 11px;
  font-weight: 700;
  color: var(--ink-3);
}

.group-count {
  margin-left: auto;
}

.archive-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 8px;
  border: none;
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  border-radius: var(--r-sm);
}

.archive-toggle:hover {
  background: rgba(15, 23, 42, 0.04);
}

.archive-toggle-left {
  display: flex;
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
  justify-content: space-between;
  gap: 6px;
  padding: 8px 10px;
  margin-bottom: 3px;
  border-radius: var(--r-md);
  cursor: pointer;
  border: 1px solid transparent;
  transition: background 0.14s ease, border-color 0.14s ease;
}

.item:hover {
  background: rgba(5, 150, 105, 0.05);
}

.item.active {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.25);
}

.item.archived {
  opacity: 0.72;
}

.item-main {
  min-width: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.item-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.item-sub-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--ink-3);
}

.mode-dot {
  padding: 0 5px;
  border-radius: var(--r-sm);
  font-size: 10.5px;
  font-weight: 600;
}

.mode-dot.plan {
  background: var(--blue-50);
  color: var(--blue-600);
}

.mode-dot.auto {
  background: var(--gold-50);
  color: var(--gold-700);
}

.state-chip.running {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: var(--r-pill);
  background: var(--pitch-100);
  color: var(--pitch-800);
  font-size: 10.5px;
  font-weight: 700;
  flex-shrink: 0;
}

.running-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--pitch-600);
  animation: devPulse 1.2s ease-in-out infinite;
}

@keyframes devPulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.45; transform: scale(0.8); }
}

.pin-indicator {
  display: inline-flex;
  flex-shrink: 0;
  opacity: 0.75;
}

.item-actions {
  display: none;
  flex-shrink: 0;
}

.item:hover .item-actions,
.item.menu-open .item-actions {
  display: flex;
}

.item:hover .pin-indicator {
  display: none;
}

.item-act {
  width: 24px;
  height: 24px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.item-act:hover {
  background: rgba(15, 23, 42, 0.08);
}

.edit-row {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 100%;
}

.edit-input {
  flex: 1 1 auto;
  min-width: 0;
  height: 28px;
  padding: 0 8px;
  border: 1px solid var(--pitch-500);
  border-radius: var(--r-sm);
  font-size: 12.5px;
  outline: none;
}

.edit-btn {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 2px;
}

.hit {
  flex-direction: column;
  align-items: stretch;
}

.hit-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.hit-snippet {
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.empty {
  padding: 24px 12px;
  text-align: center;
  font-size: 12.5px;
  color: var(--ink-3);
  line-height: 1.6;
}

.sessions-foot {
  padding: 10px 10px 12px;
  border-top: 1px solid var(--hairline);
}

.guide-switch-btn {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 11px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  transition: all 0.16s ease;
}

.guide-switch-btn:hover {
  border-color: rgba(5, 150, 105, 0.3);
  background: var(--pitch-50);
}

.guide-switch-btn.active {
  border-color: var(--pitch-500);
  background: linear-gradient(135deg, #ecfdf5 0%, #eff6ff 100%);
}

.gs-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.gs-copy b {
  font-size: 12.5px;
  color: var(--ink-1);
}

.gs-copy span {
  font-size: 11px;
  color: var(--ink-3);
}

.session-ctx-menu {
  position: fixed;
  z-index: 3000;
  width: 154px;
  padding: 5px;
  border-radius: var(--r-md);
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-modal);
}

.ctx-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border: none;
  background: transparent;
  border-radius: var(--r-sm);
  font-size: 12.5px;
  color: var(--ink-1);
  cursor: pointer;
  text-align: left;
}

.ctx-item:hover {
  background: var(--surface-tint);
}

.ctx-item.danger {
  color: var(--rose-600);
}

.ctx-sep {
  height: 1px;
  margin: 4px 0;
  background: var(--hairline);
}
</style>
