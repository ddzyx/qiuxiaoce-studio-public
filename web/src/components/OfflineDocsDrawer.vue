<template>
  <Teleport to="body">
    <div v-if="open" class="drawer-mask" @click.self="emit('close')">
      <aside class="docs-drawer" role="dialog" aria-modal="true" aria-label="离线使用指南">
        <header class="drawer-head">
          <div class="head-title">
            <QxcIcon name="studio-book" size="18" mount="porcelain" />
            <div>
              <h3>离线使用指南</h3>
              <p class="head-sub">本地使用文档与 AI 指南，完全离线可读</p>
            </div>
          </div>
          <div class="head-ops">
            <button
              class="qxc-btn qxc-btn-sm"
              type="button"
              :disabled="loadingList"
              title="重新扫描本地指南文档"
              @click="loadList(true)"
            >
              <QxcIcon name="ui-refresh" size="13" :class="{ spin: loadingList }" />
              <span>刷新</span>
            </button>
            <button class="close-btn" type="button" aria-label="关闭指南" @click="emit('close')">
              <QxcIcon name="studio-close" size="16" />
            </button>
          </div>
        </header>

        <div class="drawer-body">
          <!-- 左：文档目录 -->
          <nav class="docs-nav" aria-label="文档目录">
            <div class="nav-search">
              <QxcIcon name="ui-search" size="14" class="ns-ico" />
              <input
                v-model.trim="keyword"
                class="ns-input"
                placeholder="筛选文档…"
                aria-label="筛选离线指南"
              />
            </div>

            <p v-if="loadingList && !docs.length" class="nav-hint">读取目录中…</p>
            <ErrorNotice
              v-else-if="listError"
              compact
              brief
              :error="listError"
              title="指南目录读取失败"
            />
            <p v-else-if="!filteredDocs.length" class="nav-hint">
              {{ docs.length ? '无匹配文档' : '暂无离线文档' }}
            </p>
            <div v-else class="nav-list">
              <div v-for="grp in groupedDocs" :key="grp.category" class="nav-group">
                <div v-if="grp.category" class="nav-cat">{{ grp.category }}</div>
                <button
                  v-for="d in grp.items"
                  :key="d.slug"
                  type="button"
                  class="nav-item"
                  :class="{ active: d.slug === activeSlug }"
                  @click="selectDoc(d.slug)"
                >
                  <span class="ni-title">{{ d.title || d.slug }}</span>
                  <span v-if="d.summary" class="ni-sub">{{ d.summary }}</span>
                </button>
              </div>
            </div>
          </nav>

          <!-- 右：正文阅读区 -->
          <article ref="articleEl" class="docs-article">
            <div v-if="loadingDoc" class="art-state">加载文档中…</div>
            <ErrorNotice
              v-else-if="docError"
              compact
              :error="docError"
              title="文档加载失败"
            />
            <template v-else-if="currentDoc">
              <div class="art-head">
                <h2>{{ currentDoc.title || currentDoc.slug }}</h2>
                <span v-if="currentDoc.source_file || currentDoc.path || currentDoc.file" class="qxc-pill">
                  {{ currentDoc.source_file || currentDoc.path || currentDoc.file }}
                </span>
              </div>
              <div
                v-if="renderedHtml"
                class="art-md qxc-prose"
                v-html="renderedHtml"
                @click="onArticleClick"
              ></div>
              <p v-else class="art-state">该文档暂无正文内容</p>
            </template>
            <div v-else class="art-state">请从左侧选择一篇离线指南开始阅读</div>
          </article>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<script setup>
/**
 * 离线使用指南抽屉（OfflineDocsDrawer.vue · V5 绿茵精工版）。
 *
 * 所属模块：web/src/components。
 * 职责：调用 GET /api/system/docs 与 GET /api/system/docs/{slug} 展示本地内置文档，
 * 不依赖外网与外部链接；正文采用 V5 `.qxc-prose` 中文研报排版系统。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import QxcIcon from './common/QxcIcon.vue'
import { api } from '../api/client'
import ErrorNotice from './common/ErrorNotice.vue'

const props = defineProps({
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close'])

const md = new MarkdownIt({ linkify: false, breaks: true })

const docs = ref([])
const loadingList = ref(false)
const listError = ref(null)
const keyword = ref('')

const activeSlug = ref('')
const docCache = ref({})
const currentDoc = ref(null)
const loadingDoc = ref(false)
const docError = ref(null)
const articleEl = ref(null)

/** 规范化文档列表项 */
function normalizeList(raw) {
  const arr = Array.isArray(raw) ? raw : (raw?.docs || raw?.items || [])
  if (!Array.isArray(arr)) return []
  return arr
    .filter((d) => d && (d.slug || d.id || d.name))
    .map((d) => ({
      slug: String(d.slug || d.id || d.name),
      title: String(d.title || d.name || d.slug || ''),
      category: String(d.category || d.group || ''),
      summary: String(d.summary || d.excerpt || ''),
      path: String(d.source_file || d.path || d.file || ''),
    }))
}

const filteredDocs = computed(() => {
  const kw = keyword.value.toLowerCase()
  if (!kw) return docs.value
  return docs.value.filter(
    (d) =>
      d.title.toLowerCase().includes(kw) ||
      d.slug.toLowerCase().includes(kw) ||
      d.category.toLowerCase().includes(kw) ||
      d.summary.toLowerCase().includes(kw),
  )
})

const groupedDocs = computed(() => {
  const map = new Map()
  for (const d of filteredDocs.value) {
    const cat = d.category || ''
    if (!map.has(cat)) map.set(cat, [])
    map.get(cat).push(d)
  }
  return [...map.entries()].map(([category, items]) => ({ category, items }))
})

const renderedHtml = computed(() => {
  const d = currentDoc.value
  if (!d) return ''
  if (d.content_html) return String(d.content_html)
  const text = d.content_md ?? d.content ?? d.markdown ?? ''
  return text ? md.render(String(text)) : ''
})

async function loadList(force = false) {
  if (loadingList.value) return
  if (!force && docs.value.length) return
  loadingList.value = true
  listError.value = null
  try {
    const data = await api.get('/api/system/docs')
    docs.value = normalizeList(data)
    if (docs.value.length && !activeSlug.value) {
      await selectDoc(docs.value[0].slug, force)
    } else if (force && activeSlug.value) {
      await selectDoc(activeSlug.value, true)
    }
  } catch (e) {
    listError.value = e?.type ? e : { msg: e?.msg || '离线指南目录加载失败', fix: '' }
  } finally {
    loadingList.value = false
  }
}

async function selectDoc(slug, force = false) {
  if (!slug) return
  activeSlug.value = slug
  docError.value = null
  if (!force && docCache.value[slug]) {
    currentDoc.value = docCache.value[slug]
    if (articleEl.value) articleEl.value.scrollTop = 0
    return
  }
  loadingDoc.value = true
  try {
    const data = await api.get(`/api/system/docs/${encodeURIComponent(slug)}`)
    const normalized = data && typeof data === 'object' ? data : { slug, title: slug, content_md: String(data || '') }
    docCache.value = { ...docCache.value, [slug]: normalized }
    if (activeSlug.value === slug) {
      currentDoc.value = normalized
      if (articleEl.value) articleEl.value.scrollTop = 0
    }
  } catch (e) {
    if (activeSlug.value === slug) {
      currentDoc.value = null
      docError.value = e?.type ? e : { msg: e?.msg || '文档读取失败', fix: '' }
    }
  } finally {
    if (activeSlug.value === slug) loadingDoc.value = false
  }
}

/** 拦截文内锚点与本地文档交叉引用，不触发外部跳转 */
function onArticleClick(e) {
  const a = e.target.closest('a')
  if (!a) return
  const href = a.getAttribute('href') || ''
  if (!href) return
  e.preventDefault()
  if (href.startsWith('#')) {
    const id = href.slice(1)
    const target = articleEl.value?.querySelector(`[id="${CSS.escape(id)}"]`)
    if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' })
    return
  }
  const hit = docs.value.find((d) => href.endsWith(d.slug) || (d.path && href.endsWith(d.path)))
  if (hit) selectDoc(hit.slug)
}

function onKeydown(e) {
  if (props.open && e.key === 'Escape') emit('close')
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) loadList(false)
  },
  { immediate: true },
)

onMounted(() => document.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))
</script>

<style scoped>
.drawer-mask {
  position: fixed;
  inset: 0;
  z-index: 260;
  background: rgba(4, 36, 26, 0.36);
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
  display: flex;
  justify-content: flex-end;
}
.docs-drawer {
  width: min(940px, 94vw);
  height: 100%;
  background: var(--surface);
  border-left: 1px solid var(--hairline);
  box-shadow: var(--shadow-modal);
  display: flex;
  flex-direction: column;
  animation: drawer-in 0.22s cubic-bezier(0.22, 1, 0.36, 1);
}
@keyframes drawer-in {
  from { transform: translateX(28px); opacity: 0.72; }
  to { transform: none; opacity: 1; }
}
.drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 15px 20px;
  border-bottom: 1px solid var(--hairline);
  background: linear-gradient(135deg, var(--pitch-50) 0%, var(--surface) 65%);
  flex-shrink: 0;
}
.head-title {
  display: flex;
  align-items: center;
  gap: 11px;
}
.head-title h3 {
  margin: 0;
  font-size: 16.5px;
  font-weight: 800;
  color: var(--ink-1);
  letter-spacing: -0.01em;
}
.head-sub {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--ink-2);
}
.head-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}
.close-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: none;
  border-radius: var(--r-pill);
  background: transparent;
  color: var(--ink-3);
  transition: all var(--qxc-motion);
}
.close-btn:hover {
  background: rgba(11, 22, 35, 0.06);
}

.drawer-body {
  flex: 1;
  min-height: 0;
  display: flex;
}
.docs-nav {
  width: 268px;
  flex-shrink: 0;
  border-right: 1px solid var(--hairline);
  background: var(--surface-tint);
  display: flex;
  flex-direction: column;
  padding: 14px 12px;
  gap: 12px;
}
.nav-search {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 11px;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
  background: var(--surface);
  box-shadow: 0 1px 2px rgba(11, 22, 35, 0.03);
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion);
}
.nav-search:focus-within {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}
.ns-ico {
  flex-shrink: 0;
}
.ns-input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-size: 13px;
  color: var(--ink-1);
}
.nav-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.nav-group {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.nav-cat {
  font-size: 11px;
  font-weight: 800;
  color: var(--ink-3);
  padding: 2px 9px;
  letter-spacing: 0.02em;
}
.nav-item {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 11px;
  border-radius: var(--r-md);
  border: 1px solid transparent;
  background: transparent;
  text-align: left;
  transition: all var(--qxc-motion);
}
.nav-item:hover {
  background: var(--surface);
  border-color: var(--hairline);
  box-shadow: 0 2px 6px rgba(11, 22, 35, 0.04);
}
.nav-item.active {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.22);
}
.nav-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 3px;
  border-radius: 2px;
  background: linear-gradient(180deg, var(--pitch-500), var(--pitch-700));
}
.ni-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-1);
  word-break: break-word;
}
.nav-item.active .ni-title {
  color: var(--pitch-700);
  font-weight: 700;
}
.ni-sub {
  font-size: 11.5px;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nav-hint {
  margin: 14px 6px;
  font-size: 12.5px;
  color: var(--ink-3);
  text-align: center;
}

.docs-article {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 24px 28px 36px;
  background: var(--surface);
}
.art-state {
  padding: 48px 14px;
  text-align: center;
  font-size: 13.5px;
  color: var(--ink-3);
}
.art-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 14px;
  margin-bottom: 18px;
  border-bottom: 1px solid var(--hairline);
}
.art-head h2 {
  margin: 0;
  font-size: 20px;
  font-weight: 800;
  color: var(--ink-1);
  letter-spacing: -0.02em;
}

.spin {
  animation: qxc-spin 0.8s linear infinite;
}
@keyframes qxc-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 768px) {
  .drawer-body {
    flex-direction: column;
  }
  .docs-nav {
    width: 100%;
    max-height: 210px;
    border-right: none;
    border-bottom: 1px solid var(--hairline);
  }
  .docs-article {
    padding: 16px 16px 28px;
  }
}
</style>
