<!--
  会话列表侧栏组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/SessionList.vue
  主要职责：提供新建推演入口、关键词本地/服务端全文检索、按天分组的会话切换与删除操作。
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

    <div class="list">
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
                <span class="item-title">{{ h.title || '未命名推演' }}</span>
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
              :class="{ active: s.id === store.currentId }"
              @click="store.selectSession(s.id)"
            >
              <span class="item-title">{{ s.title || '未命名推演' }}</span>
            </div>
          </div>
          <div v-if="!hits.length && !titleMatches.length" class="empty">
            没有匹配「{{ keyword }}」的推演
          </div>
        </template>
      </template>

      <!-- 无关键词：常规按天分组 -->
      <template v-else>
        <ErrorNotice v-if="store.listError" compact brief :error="store.listErrorDetail || store.listError" title="会话操作未完成" />
        <div v-for="group in store.groupedSessions" :key="group.label" class="group">
          <div class="group-label">{{ group.label }}</div>
          <div
            v-for="s in group.items"
            :key="s.id"
            class="item"
            :class="{ active: s.id === store.currentId }"
            @click="store.selectSession(s.id)"
          >
            <span class="item-title">{{ s.title || '未命名推演' }}</span>
            <button
              class="item-del"
              :aria-label="`删除会话 ${s.title}`"
              :disabled="app.readonly"
              :title="app.readonly ? app.readonlyHint : '删除这个会话'"
              @click.stop="app.readonly ? null : onDelete(s)"
            >
              <QxcIcon name="studio-trash" :size="14" />
            </button>
          </div>
        </div>
        <div v-if="!store.sessions.length" class="empty">还没有推演，点上方新建一个吧</div>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'
import { api } from '../../api/client'
import ErrorNotice from '../common/ErrorNotice.vue'

/** 会话列表：新建入口 + 检索（标题本地即时 + 正文服务端全文）+ 按天分组 + 删除。 */
const store = useChatStore()
// 只读演示：新建与删除都是写操作，按钮直接禁用并给出原因（点击不再发请求）
const app = useAppStore()
const keyword = ref('')
const hits = ref([])
const searching = ref(false)
const searchError = ref('')
/** 检索失败的完整信息（ApiError），供 ErrorNotice 展示 msg + fix */
const searchErrorDetail = ref(null)
let timer = null

/** 关键词变更：防抖 300ms 打服务端全文检索（标题匹配本地即时给）。 */
watch(keyword, (kw) => {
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
    if (kw !== keyword.value) return // 结果已过期（用户又改了词）
    hits.value = Array.isArray(rows) ? rows : []
    searchErrorDetail.value = null
  } catch (e) {
    if (kw !== keyword.value) return // 过期响应（含失败）不得污染新关键词的错误态
    // 不静默失败：明确告知已退化为标题匹配；标题结果在下方照常展示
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

/** 删除确认后执行。 */
function onDelete(session) {
  if (window.confirm(`删除推演「${session.title || '未命名推演'}」？消息记录将一并清除。`)) {
    store.deleteSession(session.id)
  }
}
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

.item:hover {
  background: rgba(255, 255, 255, 0.72);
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

.item-del {
  display: none;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  padding: 3px;
  border-radius: var(--r-sm);
  opacity: 0.75;
  transition: background-color var(--qxc-motion), opacity var(--qxc-motion);
}

.item:hover .item-del,
.item.active .item-del {
  display: inline-flex;
}

.item-del:hover:not(:disabled) {
  opacity: 1;
  background: var(--rose-50);
}

.item-del:disabled {
  opacity: 0.35;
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
</style>
