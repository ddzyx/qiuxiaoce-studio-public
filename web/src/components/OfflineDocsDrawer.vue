<template>
  <Teleport to="body">
    <div v-if="open" class="drawer-mask" @click.self="emit('close')">
      <aside class="docs-drawer" role="dialog" aria-modal="true" :aria-label="mode === 'remote' ? '官网官方文章' : '离线使用指南'">
        <header class="drawer-head">
          <div class="head-title">
            <QxcIcon name="studio-book" size="18" mount="porcelain" />
            <div>
              <h3>{{ mode === 'remote' ? '官方教程与文章' : '离线使用指南' }}</h3>
              <p class="head-sub">
                {{ mode === 'remote' ? '同步球小策官网帮助中心最新已发布教程，离线自动保留本地指南' : '本地使用文档与 AI 指南，完全离线可读' }}
              </p>
            </div>
          </div>
          <div class="head-ops">
            <div class="qxc-seg-track" role="tablist" aria-label="文档来源切换">
              <button
                type="button"
                class="qxc-seg-btn"
                :class="{ 'is-active': mode === 'local' }"
                role="tab"
                :aria-selected="mode === 'local'"
                @click="switchMode('local')"
              >离线指南</button>
              <button
                type="button"
                class="qxc-seg-btn"
                :class="{ 'is-active': mode === 'remote' }"
                role="tab"
                :aria-selected="mode === 'remote'"
                @click="switchMode('remote')"
              >官方文章</button>
            </div>
            <button
              class="qxc-btn qxc-btn-sm"
              type="button"
              :disabled="currentLoadingList"
              :title="mode === 'remote' ? '从官网重新拉取最新文章目录' : '重新扫描本地指南文档'"
              @click="refreshCurrentMode"
            >
              <QxcIcon name="ui-refresh" size="13" :class="{ spin: currentLoadingList }" />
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
                :placeholder="mode === 'remote' ? '搜索官方文章…' : '筛选文档…'"
                aria-label="筛选文档"
              />
            </div>

            <template v-if="mode === 'local'">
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
            </template>

            <template v-else>
              <p v-if="remoteLoadingList && !remoteDocs.length" class="nav-hint">加载官网文章目录中…</p>
              <div v-else-if="remoteOffline && !remoteDocs.length" class="nav-offline-box">
                <p class="nav-hint">当前离线或官网帮助中心暂不可达</p>
                <div class="nav-offline-ops">
                  <button type="button" class="qxc-btn qxc-btn-sm" @click="loadRemoteList(true)">重试</button>
                  <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" @click="switchMode('local')">切回离线指南</button>
                </div>
              </div>
              <p v-else-if="!filteredRemoteGroups.length" class="nav-hint">
                {{ remoteDocs.length ? '无匹配文章' : '官网暂未发布文章' }}
              </p>
              <div v-else class="nav-list">
                <p v-if="remoteOffline" class="nav-offline-tip">当前离线，以下为本地缓存目录</p>
                <div v-for="grp in filteredRemoteGroups" :key="grp.category" class="nav-group">
                  <div v-if="grp.category" class="nav-cat">{{ grp.category }}</div>
                  <button
                    v-for="d in grp.items"
                    :key="`${grp.category}:${d.slug}`"
                    type="button"
                    class="nav-item"
                    :class="{ active: d.slug === activeRemoteSlug }"
                    @click="selectRemoteDoc(d.slug)"
                  >
                    <span class="ni-top">
                      <span class="ni-title">{{ d.title || d.slug }}</span>
                      <span v-if="d.featured" class="qxc-pill emerald ni-badge">推荐</span>
                      <span v-else-if="d.badge" class="qxc-pill ni-badge">{{ d.badge }}</span>
                    </span>
                    <span v-if="d.excerpt" class="ni-sub">{{ d.excerpt }}</span>
                  </button>
                </div>
              </div>
            </template>
          </nav>

          <!-- 右：正文阅读区 -->
          <article ref="articleEl" class="docs-article">
            <template v-if="mode === 'local'">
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
            </template>

            <template v-else>
              <div v-if="remoteLoadingDoc" class="art-state">加载文章正文中…</div>
              <ErrorNotice
                v-else-if="remoteDocError"
                compact
                :error="remoteDocError"
                title="官方文章加载失败"
              />
              <template v-else-if="currentRemoteDoc">
                <div class="art-head">
                  <div class="art-head-main">
                    <h2>{{ currentRemoteDoc.title || currentRemoteDoc.slug }}</h2>
                    <div class="art-meta-row">
                      <span v-if="currentRemoteDoc.featured" class="qxc-pill emerald">推荐阅读</span>
                      <span v-if="currentRemoteDoc.badge" class="qxc-pill">{{ currentRemoteDoc.badge }}</span>
                      <span v-if="currentRemoteDoc.read_time" class="qxc-pill">{{ currentRemoteDoc.read_time }}</span>
                      <span v-if="currentRemoteDoc.modified" class="art-time">更新于 {{ String(currentRemoteDoc.modified).slice(0, 10) }}</span>
                    </div>
                  </div>
                  <a
                    v-if="safeRemoteWebUrl"
                    class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                    :href="safeRemoteWebUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                  >在官网查看原文 ↗</a>
                </div>
                <div
                  v-if="renderedRemoteHtml"
                  class="art-md qxc-prose"
                  v-html="renderedRemoteHtml"
                  @click="onArticleClick"
                ></div>
                <p v-else class="art-state">该文章暂无正文内容</p>
              </template>
              <div v-else class="art-state">
                {{ remoteOffline && !remoteDocs.length ? '当前无法连接官网帮助中心，可切换左上角「离线指南」继续阅读本地文档。' : '请从左侧选择一篇官方文章开始阅读' }}
              </div>
            </template>
          </article>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<script setup>
/**
 * 离线使用指南与官网官方文章抽屉（OfflineDocsDrawer.vue · V5 绿茵精工版）。
 *
 * 所属模块：web/src/components。
 * 职责：
 * 1. 默认「离线指南」：调用 GET /api/system/docs 与 GET /api/system/docs/{slug} 展示仓库内置白名单 Markdown 文档，
 *    通过受控本地渲染器支持居中徽章/标题排版、本地相对图片安全映射至 /doc-assets/images/，并经 DOMPurify 严格白名单净化；
 * 2. 可选「官方文章」：仅在用户切换到该标签时按需拉取 GET /api/system/remote-docs 与 /api/system/remote-docs/{slug}，
 *    远端内容禁用 Markdown 原始 HTML 解析并经独立严格 URI 规则清洗，断网时平滑降级提示；
 * 3. 正文链接点击优先识别 HTTP/HTTPS 外链安全新窗打开，仅非外链的相对路径才匹配切换本地指南。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'
import QxcIcon from './common/QxcIcon.vue'
import { api, apiUrl } from '../api/client'
import ErrorNotice from './common/ErrorNotice.vue'
import { sanitizeHttpUrl } from '../utils/safeUrl'
import { openWorkspaceFile } from '../utils/workspaceFiles'

const props = defineProps({
  open: { type: Boolean, default: false },
  initialSlug: { type: String, default: '' },
})

const emit = defineEmits(['close'])

// 区分本地受信任内置白名单文档渲染器与远端文章渲染器（远端严格保持零原始 HTML 解析）
const mdLocal = new MarkdownIt({ html: true, linkify: false, breaks: true })
const mdRemote = new MarkdownIt({ html: false, linkify: false, breaks: true })

const mode = ref('local')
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

// 官网官方文章（按需加载）
const remoteTree = ref([])
const remoteDocs = ref([])
const remoteOffline = ref(false)
const remoteLoadingList = ref(false)
const activeRemoteSlug = ref('')
const remoteDocCache = ref({})
const currentRemoteDoc = ref(null)
const remoteLoadingDoc = ref(false)
const remoteDocError = ref(null)

const currentLoadingList = computed(() => (mode.value === 'remote' ? remoteLoadingList.value : loadingList.value))

/** 经 ^https?:// 协议白名单校验后的官方原文外链（非法协议置空并不渲染） */
const safeRemoteWebUrl = computed(() => sanitizeHttpUrl(currentRemoteDoc.value?.web_url))

/** 转义文本中的 HTML 特殊字符，防止短代码内容被当作标签解析 */
function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const DOCS_PURIFY_CONFIG = {
  ALLOWED_TAGS: [
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'br', 'hr', 'div', 'span',
    'blockquote', 'pre', 'code', 'ul', 'ol', 'li', 'dl', 'dt', 'dd',
    'strong', 'b', 'em', 'i', 'u', 's', 'del', 'mark', 'sub', 'sup',
    'a', 'img', 'figure', 'figcaption',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td',
    'details', 'summary',
  ],
  ALLOWED_ATTR: ['href', 'title', 'target', 'rel', 'src', 'alt', 'width', 'height', 'align', 'class', 'id', 'colspan', 'rowspan', 'open'],
  ALLOW_DATA_ATTR: false,
  FORBID_TAGS: ['script', 'style', 'iframe', 'object', 'embed', 'svg', 'math', 'form', 'input', 'button', 'textarea', 'select'],
  FORBID_ATTR: ['style', 'srcdoc', 'formaction'],
  ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|tel):|\/(?!\/)|#)/i,
}

const LOCAL_DOCS_PURIFY_CONFIG = {
  ...DOCS_PURIFY_CONFIG,
  ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|tel):|\/(?!\/)|#|(?:\.\/)?(?:LICENSE|rescue\.html|(?!\.\.)[A-Za-z0-9._%\u4e00-\u9fff-]+(?:\/(?!\.\.)[A-Za-z0-9._%\u4e00-\u9fff-]+)*\.md(?:#[A-Za-z0-9._%\u4e00-\u9fff-]*)?)$)/i,
}

const SAFE_DOC_IMAGE_NAME_RE = /^[a-zA-Z0-9._-]+$/

/**
 * 将标题纯文本转换为与 GitHub 风格一致的章节锚点 ID，支持文内 #标题 跳转。
 * @param {string} text 标题文本
 * @returns {string}
 */
function buildHeadingSlug(text) {
  return String(text || '')
    .trim()
    .toLowerCase()
    .replace(/[^\w\u4e00-\u9fff\s-]/g, '')
    .trim()
    .replace(/\s+/g, '-')
}

/**
 * 预处理本地白名单文档 HTML：
 * 1. 将 src="ai-docs/images/<安全文件名>"（或 ./ai-docs/images/<安全文件名>）安全重写为 /doc-assets/images/<安全文件名>；
 * 2. 为缺少 id 的章节标题自动补充锚点 id，并为 http(s) 外链补充安全新窗属性。
 * @param {string} rawHtml 初始渲染后的 HTML
 * @param {string} sourceFile 当前文档相对路径
 * @returns {string}
 */
function prepareLocalDocHtml(rawHtml, sourceFile = '') {
  const html = String(rawHtml || '')
  if (!html || typeof DOMParser === 'undefined') {
    return html.replace(
      /(<img\b[^>]*?\bsrc=["'])(?:\.\/)?ai-docs\/images\/([a-zA-Z0-9._-]+)(["'])/gi,
      (_m, p1, fileName, p3) => (fileName.includes('..') ? `${p1}${p3}` : `${p1}${apiUrl(`/doc-assets/images/${fileName}`)}${p3}`),
    )
  }
  const parser = new DOMParser()
  const doc = parser.parseFromString(`<div id="qxc-doc-local-root">${html}</div>`, 'text/html')
  const root = doc.getElementById('qxc-doc-local-root')
  if (!root) return html

  const inAiDocsDir = String(sourceFile || '').startsWith('ai-docs/')
  for (const el of root.querySelectorAll('[align="center"]')) {
    el.classList.add('doc-align-center')
  }
  for (const img of Array.from(root.querySelectorAll('img'))) {
    const rawSrc = (img.getAttribute('src') || '').trim()
    if (/^https?:\/\/img\.shields\.io\//i.test(rawSrc)) {
      const badge = doc.createElement('span')
      badge.className = 'doc-badge-pill'
      badge.textContent = (img.getAttribute('alt') || 'Badge').trim()
      img.replaceWith(badge)
      continue
    }
    const matchRoot = rawSrc.match(/^(?:\.\/)?ai-docs\/images\/([a-zA-Z0-9._-]+)$/)
    const matchSub = inAiDocsDir ? rawSrc.match(/^(?:\.\/)?images\/([a-zA-Z0-9._-]+)$/) : null
    const fileName = (matchRoot && matchRoot[1]) || (matchSub && matchSub[1]) || ''
    if (fileName && SAFE_DOC_IMAGE_NAME_RE.test(fileName) && !fileName.includes('..')) {
      img.setAttribute('src', apiUrl(`/doc-assets/images/${fileName}`))
    }
  }

  for (const a of root.querySelectorAll('a')) {
    const href = (a.getAttribute('href') || '').trim()
    if (/^https?:\/\//i.test(href)) {
      const safe = sanitizeHttpUrl(href)
      if (safe) {
        a.setAttribute('href', safe)
        a.setAttribute('target', '_blank')
        a.setAttribute('rel', 'noopener noreferrer')
      } else {
        a.removeAttribute('href')
      }
    }
  }

  const usedIds = new Set()
  for (const el of root.querySelectorAll('[id]')) {
    if (el.id) usedIds.add(el.id)
  }
  for (const hd of root.querySelectorAll('h1, h2, h3, h4')) {
    if (hd.id) continue
    const base = buildHeadingSlug(hd.textContent || '')
    if (!base) continue
    let candidate = base
    let n = 2
    while (usedIds.has(candidate)) {
      candidate = `${base}-${n}`
      n += 1
    }
    usedIds.add(candidate)
    hd.setAttribute('id', candidate)
  }

  return root.innerHTML
}

/**
 * 使用 DOMPurify 白名单安全清洗 HTML，并展开 WP [doc_prompt] 短代码。
 * @param {string} rawHtml 待清洗 HTML
 * @param {'local'|'remote'} [docScope='remote'] 文档来源类型
 * @returns {string}
 */
function sanitizeHtml(rawHtml, docScope = 'remote') {
  let html = String(rawHtml || '')
  // 先将 WP 短代码标签转为转义后的安全提示块，再统一交由 DOMPurify 白名单清洗
  html = html.replace(
    /\[doc_prompt(?:\s+label="([^"]*)")?\]([\s\S]*?)\[\/doc_prompt\]/gi,
    (_m, label, body) => {
      const title = label ? `<div class="wp-sc-label">${escapeHtml(label)}</div>` : ''
      return `<blockquote class="wp-sc-box">${title}<pre>${escapeHtml(String(body || '').trim())}</pre></blockquote>`
    },
  )
  const cfg = docScope === 'local' ? LOCAL_DOCS_PURIFY_CONFIG : DOCS_PURIFY_CONFIG
  return DOMPurify.sanitize(html, cfg)
}

/** 规范化文档列表项 */
function normalizeList(raw) {
  const arr = Array.isArray(raw) ? raw : (raw?.docs || raw?.items || [])
  if (!Array.isArray(arr)) return []
  return arr
    .filter((d) => d && (d.slug || d.id || d.name))
    .map((d) => {
      const sourceFile = String(d.source_file || d.path || d.file || '')
      return {
        slug: String(d.slug || d.id || d.name),
        title: String(d.title || d.name || d.slug || ''),
        category: String(d.category || d.group || ''),
        summary: String(d.summary || d.excerpt || ''),
        source_file: sourceFile,
        path: sourceFile,
      }
    })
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

const filteredRemoteGroups = computed(() => {
  const kw = keyword.value.toLowerCase()
  const matchDoc = (d) =>
    !kw ||
    String(d.title || '').toLowerCase().includes(kw) ||
    String(d.slug || '').toLowerCase().includes(kw) ||
    String(d.excerpt || '').toLowerCase().includes(kw)

  const groups = []
  const featuredItems = remoteDocs.value.filter((d) => d.featured && matchDoc(d))
  if (featuredItems.length) {
    groups.push({ category: '推荐必读', items: featuredItems })
  }
  const seenInTree = new Set()
  for (const cat of remoteTree.value) {
    const items = (Array.isArray(cat.docs) ? cat.docs : []).filter(matchDoc)
    for (const item of cat.docs || []) seenInTree.add(item.slug)
    if (items.length) {
      groups.push({ category: cat.name || cat.slug || '帮助文档', items })
    }
  }
  const leftovers = remoteDocs.value.filter((d) => !seenInTree.has(d.slug) && matchDoc(d))
  if (leftovers.length) {
    groups.push({ category: '全部文章', items: leftovers })
  }
  return groups
})

const renderedHtml = computed(() => {
  const d = currentDoc.value
  if (!d) return ''
  let html = ''
  if (d.content_html) {
    html = String(d.content_html)
  } else {
    const text = d.content_md ?? d.content ?? d.markdown ?? ''
    html = text ? mdLocal.render(String(text)) : ''
  }
  const sourceFile = String(d.source_file || d.path || d.file || '')
  const prepared = prepareLocalDocHtml(html, sourceFile)
  return sanitizeHtml(prepared, 'local')
})

const renderedRemoteHtml = computed(() => {
  const d = currentRemoteDoc.value
  if (!d) return ''
  let html = ''
  if (d.content_html) {
    html = String(d.content_html)
  } else {
    const text = d.content_md ?? d.content ?? d.markdown ?? ''
    html = text ? mdRemote.render(String(text)) : ''
  }
  return html ? sanitizeHtml(html, 'remote') : ''
})

function switchMode(nextMode) {
  if (mode.value === nextMode) return
  mode.value = nextMode
  keyword.value = ''
  if (nextMode === 'remote' && !remoteDocs.value.length && !remoteLoadingList.value) {
    loadRemoteList(false)
  }
}

function refreshCurrentMode() {
  if (mode.value === 'remote') {
    loadRemoteList(true)
  } else {
    loadList(true)
  }
}

async function loadList(force = false) {
  if (loadingList.value) return
  if (!force && docs.value.length) return
  loadingList.value = true
  listError.value = null
  try {
    const data = await api.get('/api/system/docs')
    docs.value = normalizeList(data)
    const wanted = String(props.initialSlug || '').trim()
    const targetSlug = wanted && docs.value.some((d) => d.slug === wanted)
      ? wanted
      : (activeSlug.value || docs.value[0]?.slug || '')
    if (targetSlug) {
      await selectDoc(targetSlug, force)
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

async function loadRemoteList(force = false) {
  if (remoteLoadingList.value) return
  remoteLoadingList.value = true
  remoteDocError.value = null
  try {
    const data = await api.get('/api/system/remote-docs', force ? { query: { refresh: true } } : undefined)
    remoteOffline.value = !!data?.offline
    remoteTree.value = Array.isArray(data?.tree) ? data.tree : []
    remoteDocs.value = Array.isArray(data?.docs) ? data.docs : []
    const firstSlug =
      activeRemoteSlug.value && remoteDocs.value.some((d) => d.slug === activeRemoteSlug.value)
        ? activeRemoteSlug.value
        : (remoteDocs.value.find((d) => d.featured)?.slug || remoteDocs.value[0]?.slug || '')
    if (firstSlug) {
      await selectRemoteDoc(firstSlug, force)
    }
  } catch (e) {
    remoteOffline.value = true
    remoteDocError.value = e?.type ? e : { msg: e?.msg || '官网文章目录加载失败', fix: '' }
  } finally {
    remoteLoadingList.value = false
  }
}

async function selectRemoteDoc(slug, force = false) {
  if (!slug) return
  activeRemoteSlug.value = slug
  remoteDocError.value = null
  if (!force && remoteDocCache.value[slug]) {
    currentRemoteDoc.value = remoteDocCache.value[slug]
    if (articleEl.value) articleEl.value.scrollTop = 0
    return
  }
  remoteLoadingDoc.value = true
  try {
    const data = await api.get(`/api/system/remote-docs/${encodeURIComponent(slug)}`)
    remoteDocCache.value = { ...remoteDocCache.value, [slug]: data }
    if (activeRemoteSlug.value === slug) {
      currentRemoteDoc.value = data
      if (articleEl.value) articleEl.value.scrollTop = 0
    }
  } catch (e) {
    if (activeRemoteSlug.value === slug) {
      currentRemoteDoc.value = null
      remoteDocError.value = e?.type ? e : { msg: e?.msg || '官方文章加载失败', fix: '' }
    }
  } finally {
    if (activeRemoteSlug.value === slug) remoteLoadingDoc.value = false
  }
}

/**
 * 按片段 ID 平滑滚动正文容器到目标章节。
 * @param {string} rawId 锚点 ID（可含 URL 编码）
 */
function scrollToAnchorId(rawId) {
  const raw = String(rawId || '').trim()
  if (!raw || !articleEl.value) return
  let decoded = raw
  try {
    decoded = decodeURIComponent(raw)
  } catch {
    decoded = raw
  }
  const target =
    articleEl.value.querySelector(`[id="${CSS.escape(decoded)}"]`) ||
    articleEl.value.querySelector(`[id="${CSS.escape(buildHeadingSlug(decoded))}"]`) ||
    articleEl.value.querySelector(`[id="${CSS.escape(raw)}"]`)
  if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

/**
 * 拦截文内链接点击：
 * 1. 第一步优先识别 http(s):// 外链，经 sanitizeHttpUrl 校验后新标签页安全打开（绝不被本地文档名匹配劫持）；
 * 2. 页内 #锚点 平滑滚动；
 * 3. 非外链的相对路径在本地模式下精确匹配 docs（slug / source_file）切换离线指南，远端模式下切换 creator-docs。
 * @param {MouseEvent} e 点击事件
 */
async function onArticleClick(e) {
  const a = e.target.closest('a')
  if (!a) return
  const href = (a.getAttribute('href') || '').trim()
  if (!href) return
  e.preventDefault()

  // 第一步：优先处理 HTTP/HTTPS 外链，防止 https://.../README.md 被误判为本地文档
  if (/^https?:\/\//i.test(href)) {
    const safe = sanitizeHttpUrl(href)
    if (safe) {
      const win = window.open(safe, '_blank', 'noopener,noreferrer')
      if (win) win.opener = null
    }
    return
  }

  // 页内锚点跳转
  if (href.startsWith('#')) {
    scrollToAnchorId(href.slice(1))
    return
  }

  // 严格拒绝协议相对 URL（//）或任意其他协议（javascript:/data:/vbscript:/vscode: 等）
  if (href.startsWith('//') || /^[a-zA-Z][a-zA-Z0-9+.-]*:/i.test(href)) {
    return
  }

  if (mode.value === 'remote') {
    const creatorMatch = href.match(/^\/?creator-docs\/([A-Za-z0-9._-]+)\/?$/)
    if (creatorMatch) {
      await selectRemoteDoc(creatorMatch[1])
      return
    }
    if (href.startsWith('/') && !href.startsWith('//')) {
      const safeSiteUrl = sanitizeHttpUrl(`https://www.qiuxiaoce.com${href}`)
      if (safeSiteUrl) {
        const win = window.open(safeSiteUrl, '_blank', 'noopener,noreferrer')
        if (win) win.opener = null
      }
    }
    return
  }

  // mode === 'local'：仅非外链的相对路径匹配本地离线文档
  const [rawPathPart, rawHashPart = ''] = href.split('#')
  let relPath = rawPathPart.trim()
  try {
    relPath = decodeURIComponent(relPath)
  } catch {
    // 保留原串
  }
  relPath = relPath.replace(/^(?:\.\/|\/)+/, '').trim()
  if (!relPath || relPath.includes('..')) return

  const curSource = String(currentDoc.value?.source_file || currentDoc.value?.path || '')
  const curDir = curSource.includes('/') ? curSource.slice(0, curSource.lastIndexOf('/')) : ''
  const candidates = [relPath]
  if (curDir && !relPath.startsWith(`${curDir}/`)) {
    candidates.unshift(`${curDir}/${relPath}`)
  }

  const lowerCandidates = candidates.map((c) => c.toLowerCase())
  const stemCandidates = lowerCandidates.map((c) => c.replace(/\.md$/i, ''))
  const hit = docs.value.find((d) => {
    const slugLower = String(d.slug || '').toLowerCase()
    const srcLower = String(d.source_file || d.path || '').toLowerCase()
    return (
      lowerCandidates.includes(slugLower) ||
      stemCandidates.includes(slugLower) ||
      (srcLower && lowerCandidates.includes(srcLower))
    )
  })
  if (hit) {
    await selectDoc(hit.slug)
    if (rawHashPart) {
      await nextTick()
      scrollToAnchorId(rawHashPart)
    }
    return
  }

  if (relPath === 'LICENSE' || relPath === 'rescue.html') {
    openWorkspaceFile(relPath, { scope: 'repo' })
  }
}

function onKeydown(e) {
  if (props.open && e.key === 'Escape') emit('close')
}

watch(
  () => [props.open, props.initialSlug],
  async ([isOpen, slug]) => {
    if (!isOpen) return
    if (!docs.value.length) {
      await loadList(false)
      return
    }
    const wanted = String(slug || '').trim()
    if (wanted && docs.value.some((d) => d.slug === wanted) && activeSlug.value !== wanted) {
      await selectDoc(wanted, false)
    }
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
.ni-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.ni-badge {
  flex-shrink: 0;
  font-size: 10px;
  padding: 1px 6px;
}
.nav-offline-box {
  padding: 12px 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: center;
}
.nav-offline-ops {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.nav-offline-tip {
  margin: 0 0 6px;
  padding: 5px 8px;
  border-radius: var(--r-md);
  background: var(--gold-50);
  color: var(--gold-700);
  font-size: 11.5px;
}
.art-head-main {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1;
  min-width: 0;
}
.art-meta-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.art-time {
  font-size: 12px;
  color: var(--ink-3);
}
.art-md :deep(.doc-align-center),
.art-md :deep([align="center"]) {
  text-align: center;
}
.art-md :deep(h1.doc-align-center),
.art-md :deep(h2.doc-align-center),
.art-md :deep(h1[align="center"]),
.art-md :deep(h2[align="center"]) {
  padding-left: 0;
  justify-content: center;
}
.art-md :deep(h1.doc-align-center::before),
.art-md :deep(h2.doc-align-center::before),
.art-md :deep(h1[align="center"]::before),
.art-md :deep(h2[align="center"]::before) {
  display: none;
}
.art-md :deep(img) {
  max-width: 100%;
  height: auto;
  border-radius: var(--r-md);
}
.art-md :deep(.doc-badge-pill) {
  display: inline-flex;
  align-items: center;
  margin: 2px 4px;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--pitch-700);
  background: var(--surface-tint);
  border: 1px solid rgba(22, 163, 74, 0.22);
  vertical-align: middle;
}
:deep(.wp-sc-box) {
  margin: 12px 0;
  padding: 12px 14px;
  border-left: 3px solid var(--pitch-600);
  background: var(--surface-tint);
  border-radius: var(--r-md);
}
:deep(.wp-sc-label) {
  font-size: 12px;
  font-weight: 700;
  color: var(--pitch-700);
  margin-bottom: 6px;
}
:deep(.wp-sc-box pre) {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12.5px;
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
