<!--
  工作区与项目文件预览导出抽屉（WorkspaceFileDrawer.vue · V5 绿茵精工风格）。
  所属模块：web/src/components/common/WorkspaceFileDrawer.vue
  主要职责：响应全局 qxc:open-workspace-file 事件滑出右侧面板，提供工作区产出物枚举筛选、
  Markdown 排版/源码切换、JSON 美化、CSV 表格、代码高亮底板、图片内联预览、下载原文件、
  导出 HTML、打印/PDF、复制全文与一键存入复盘归档功能。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="ws-mask" @click.self="closeDrawer">
      <aside
        class="ws-drawer"
        :class="{ 'hide-browser': !showBrowser }"
        role="dialog"
        aria-modal="true"
        :aria-label="scope === 'repo' ? '项目文件预览与导出' : '工作区文件与产出'"
      >
        <!-- 顶栏 -->
        <header class="ws-head">
          <div class="ws-title-box">
            <QxcIcon name="studio-folder" :size="18" mount="porcelain" />
            <div>
              <h3>{{ scope === 'repo' ? '项目文件预览' : '工作区文件与产出' }}</h3>
              <p class="ws-sub">
                {{ scope === 'repo' ? '只读查看仓库公开源码、规则与文档，支持复制与导出' : '查看并导出推演生成的研报、情报材料与长期记忆' }}
              </p>
            </div>
          </div>

          <div class="ws-head-ops">
            <button
              v-if="scope === 'workspace'"
              type="button"
              class="qxc-btn qxc-btn-sm"
              :title="showBrowser ? '收起左侧文件列表，专注阅读' : '展开左侧文件列表'"
              @click="toggleBrowser"
            >
              <QxcIcon :name="showBrowser ? 'studio-chevron-left' : 'studio-list'" :size="13" />
              <span>{{ showBrowser ? '收起目录' : '文件目录' }}</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-sm"
              :disabled="loadingList || loadingFile"
              title="刷新列表与当前文件"
              @click="refreshAll"
            >
              <QxcIcon name="ui-refresh" :size="13" :class="{ spin: loadingList || loadingFile }" />
              <span>刷新</span>
            </button>
            <button type="button" class="close-btn" aria-label="关闭文件抽屉" @click="closeDrawer">
              <QxcIcon name="studio-close" :size="16" />
            </button>
          </div>
        </header>

        <div class="ws-body">
          <!-- 左栏：工作区文件浏览器 -->
          <aside v-if="scope === 'workspace' && showBrowser" class="ws-nav" aria-label="工作区文件列表">
            <div class="nav-search">
              <QxcIcon name="ui-search" :size="14" />
              <input
                v-model.trim="keyword"
                class="ns-input"
                placeholder="筛选文件名或目录…"
                aria-label="筛选工作区文件"
              />
            </div>

            <div class="cat-pills">
              <button
                type="button"
                class="cat-pill"
                :class="{ active: activeCategory === '' }"
                @click="activeCategory = ''"
              >
                <span>全部</span>
                <em class="tabular">{{ files.length }}</em>
              </button>
              <button
                v-for="c in categories"
                :key="c.id"
                type="button"
                class="cat-pill"
                :class="{ active: activeCategory === c.id }"
                @click="activeCategory = c.id"
              >
                <span>{{ c.label }}</span>
                <em class="tabular">{{ c.count }}</em>
              </button>
            </div>

            <p v-if="loadingList && !files.length" class="nav-hint">扫描工作区文件中…</p>
            <ErrorNotice
              v-else-if="listError"
              compact
              brief
              :error="listError"
              title="工作区列表读取失败"
            />
            <p v-else-if="!filteredFiles.length" class="nav-hint">
              {{ files.length ? '没有匹配的文件' : '工作区暂无产出文件' }}
            </p>
            <div v-else class="file-list">
              <button
                v-for="item in filteredFiles"
                :key="item.path"
                type="button"
                class="file-item"
                :class="{ active: currentPath === item.path && scope === 'workspace' }"
                @click="loadFile(item.path, 'workspace')"
              >
                <div class="fi-top">
                  <span class="fi-name">{{ item.name }}</span>
                  <span class="fi-cat">{{ item.category_label }}</span>
                </div>
                <div class="fi-meta">
                  <span class="fi-path">{{ item.path }}</span>
                  <span class="tabular">{{ formatFileSize(item.size_bytes) }} · {{ formatTime(item.mtime) }}</span>
                </div>
              </button>
            </div>
          </aside>

          <!-- 右栏：文件预览与多格式导出 -->
          <section ref="viewerEl" class="ws-viewer">
            <div v-if="loadingFile" class="viewer-state">正在读取文件内容…</div>
            <ErrorNotice
              v-else-if="fileError"
              compact
              :error="fileError"
              title="无法打开该文件"
            />
            <template v-else-if="fileData">
              <!-- 文件头信息 -->
              <div class="file-header">
                <div class="fh-main">
                  <div class="fh-title-row">
                    <span class="qxc-pill emerald">{{ fileData.category_label || '文件' }}</span>
                    <h2>{{ fileData.title || fileData.name }}</h2>
                  </div>
                  <div class="fh-meta">
                    <button
                      type="button"
                      class="path-pill"
                      :title="`本机路径：${fileData.abs_path}\n点击复制相对路径`"
                      @click="copyPath"
                    >
                      <QxcIcon name="studio-link" :size="12" />
                      <span class="mono">{{ fileData.path }}</span>
                      <span class="copy-tag">{{ copiedPath ? '已复制' : '复制路径' }}</span>
                    </button>
                    <span class="tabular meta-dim">{{ formatFileSize(fileData.size_bytes) }}</span>
                    <span class="tabular meta-dim">更新于 {{ formatTimeFull(fileData.mtime) }}</span>
                  </div>
                </div>
              </div>

              <!-- 操作工具栏 -->
              <div class="toolbar">
                <!-- 视图模式切换 -->
                <div v-if="fileData.kind === 'markdown'" class="qxc-seg-track">
                  <button
                    type="button"
                    class="qxc-seg-btn"
                    :class="{ 'is-active': viewMode === 'preview' }"
                    @click="viewMode = 'preview'"
                  >排版阅读</button>
                  <button
                    type="button"
                    class="qxc-seg-btn"
                    :class="{ 'is-active': viewMode === 'raw' }"
                    @click="viewMode = 'raw'"
                  >源码</button>
                </div>

                <div v-else-if="fileData.kind === 'csv'" class="qxc-seg-track">
                  <button
                    type="button"
                    class="qxc-seg-btn"
                    :class="{ 'is-active': viewMode === 'preview' }"
                    @click="viewMode = 'preview'"
                  >表格预览</button>
                  <button
                    type="button"
                    class="qxc-seg-btn"
                    :class="{ 'is-active': viewMode === 'raw' }"
                    @click="viewMode = 'raw'"
                  >原文</button>
                </div>

                <div v-else-if="fileData.kind === 'json'" class="qxc-seg-track">
                  <button
                    type="button"
                    class="qxc-seg-btn"
                    :class="{ 'is-active': viewMode === 'preview' }"
                    @click="viewMode = 'preview'"
                  >格式化</button>
                  <button
                    type="button"
                    class="qxc-seg-btn"
                    :class="{ 'is-active': viewMode === 'raw' }"
                    @click="viewMode = 'raw'"
                  >原文</button>
                </div>

                <div class="tb-actions">
                  <a
                    class="qxc-btn qxc-btn-primary qxc-btn-sm"
                    :href="downloadHref"
                    :download="fileData.name"
                  >
                    <QxcIcon name="studio-download" :size="13" />
                    <span>下载原文件</span>
                  </a>

                  <button
                    v-if="canExportHtml"
                    type="button"
                    class="qxc-btn qxc-btn-sm"
                    @click="onExportHtml"
                  >
                    <QxcIcon name="studio-file" :size="13" />
                    <span>导出 HTML</span>
                  </button>

                  <button
                    v-if="canPrintPdf"
                    type="button"
                    class="qxc-btn qxc-btn-sm"
                    @click="onPrintPdf"
                  >
                    <QxcIcon name="studio-book" :size="13" />
                    <span>打印 / PDF</span>
                  </button>

                  <button
                    v-if="fileData.content != null"
                    type="button"
                    class="qxc-btn qxc-btn-sm"
                    @click="copyContent"
                  >
                    <QxcIcon :name="copiedText ? 'result-hit' : 'social-copy'" :size="13" />
                    <span>{{ copiedText ? '已复制' : '复制全文' }}</span>
                  </button>

                  <button
                    v-if="canArchiveToReview"
                    type="button"
                    class="qxc-btn qxc-btn-sm"
                    :disabled="archiving || archived"
                    title="把当前文档内容同步存入「复盘归档」"
                    @click="archiveToReview"
                  >
                    <QxcIcon :name="archived ? 'result-hit' : 'studio-archive'" :size="13" />
                    <span>{{ archived ? '已存复盘' : archiving ? '存入中…' : '存入复盘归档' }}</span>
                  </button>
                </div>
              </div>

              <ErrorNotice v-if="archiveError" compact :error="archiveError" title="存入复盘失败" />

              <div v-if="fileData.truncated" class="warn-strip">
                文件较大，仅展示前 2 MB 内容。完整内容请点击上方「下载原文件」。
              </div>

              <!-- Markdown 大纲快捷条 -->
              <details v-if="fileData.kind === 'markdown' && viewMode === 'preview' && fileData.headings?.length >= 2" class="outline-box">
                <summary>文档大纲（{{ fileData.headings.length }} 节）</summary>
                <div class="outline-list">
                  <button
                    v-for="h in fileData.headings"
                    :key="h.id"
                    type="button"
                    class="ol-item"
                    :class="`lv-${h.level}`"
                    @click="scrollToHeading(h)"
                  >{{ h.text }}</button>
                </div>
              </details>

              <!-- 1. Markdown 排版视图 -->
              <div
                v-if="fileData.kind === 'markdown' && viewMode === 'preview'"
                ref="proseEl"
                class="qxc-prose viewer-prose"
                v-html="renderedMdHtml"
                @click="onProseClick"
              ></div>

              <!-- 2. CSV 表格视图 -->
              <div v-else-if="fileData.kind === 'csv' && viewMode === 'preview'" class="csv-wrap">
                <p v-if="parsedCsv.truncatedRows > 0" class="csv-tip">
                  表格共 {{ parsedCsv.totalRows }} 行，当前预览前 {{ parsedCsv.rows.length }} 行，完整数据请下载原文件。
                </p>
                <div class="csv-scroll">
                  <table class="csv-table">
                    <thead v-if="parsedCsv.headers.length">
                      <tr>
                        <th v-for="(h, i) in parsedCsv.headers" :key="i">{{ h }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(row, rIdx) in parsedCsv.rows" :key="rIdx">
                        <td v-for="(cell, cIdx) in row" :key="cIdx">{{ cell }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <!-- 3. 图片内联预览 -->
              <div v-else-if="fileData.kind === 'image'" class="img-preview">
                <img :src="inlineImageHref" :alt="fileData.name" />
              </div>

              <!-- 4. 二进制提示 -->
              <div v-else-if="fileData.kind === 'binary'" class="binary-box">
                <QxcIcon name="studio-file" :size="28" mount="porcelain" />
                <p>当前文件类型（{{ fileData.ext || '二进制' }}）不支持在线文本预览。</p>
                <a class="qxc-btn qxc-btn-primary" :href="downloadHref" :download="fileData.name">
                  <QxcIcon name="studio-download" :size="14" />
                  <span>下载到本地打开</span>
                </a>
              </div>

              <!-- 5. 源码 / JSON 美化 / 纯文本 -->
              <div v-else class="code-viewer">
                <pre class="code-pre"><code>{{ formattedCodeText }}</code></pre>
              </div>
            </template>

            <div v-else class="viewer-state">
              {{ scope === 'workspace' ? '请从左侧选择一个工作区文件查看或导出' : '未指定预览文件' }}
            </div>
          </section>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'
import QxcIcon from './QxcIcon.vue'
import ErrorNotice from './ErrorNotice.vue'
import { api } from '../../api/client'
import { useChatStore } from '../../stores/chat'
import {
  PROSE_PURIFY_CONFIG,
  RICH_CHIP_PURIFY_CONFIG,
  WORKSPACE_FILE_EVENT,
  buildDownloadUrl,
  exportMarkdownAsHtml,
  formatFileSize,
  handleRichContentClick,
  linkifyWorkspacePathsInHtml,
  printDocumentHtml,
} from '../../utils/workspaceFiles'

const chatStore = useChatStore()
const md = new MarkdownIt({ html: false, linkify: true, breaks: true })

const open = ref(false)
const scope = ref('workspace')
const showBrowser = ref(true)

const files = ref([])
const categories = ref([])
const loadingList = ref(false)
const listError = ref(null)
const keyword = ref('')
const activeCategory = ref('')

const currentPath = ref('')
const fileData = ref(null)
const loadingFile = ref(false)
const fileError = ref(null)
const viewMode = ref('preview')

const copiedText = ref(false)
const copiedPath = ref(false)
const archiving = ref(false)
const archived = ref(false)
const archiveError = ref(null)

const viewerEl = ref(null)
const proseEl = ref(null)

const filteredFiles = computed(() => {
  const kw = keyword.value.toLowerCase()
  const cat = activeCategory.value
  return files.value.filter((it) => {
    if (cat && it.category !== cat) return false
    if (!kw) return true
    return (
      it.name.toLowerCase().includes(kw) ||
      it.path.toLowerCase().includes(kw) ||
      (it.category_label || '').toLowerCase().includes(kw)
    )
  })
})

const downloadHref = computed(() =>
  fileData.value ? buildDownloadUrl(fileData.value.path, fileData.value.scope, false) : '#',
)

const inlineImageHref = computed(() =>
  fileData.value ? buildDownloadUrl(fileData.value.path, fileData.value.scope, true) : '',
)

const canExportHtml = computed(() =>
  fileData.value && ['markdown', 'text', 'code', 'json', 'csv'].includes(fileData.value.kind),
)

const canPrintPdf = computed(() =>
  fileData.value && ['markdown', 'text'].includes(fileData.value.kind),
)

const canArchiveToReview = computed(() =>
  Boolean(
    fileData.value &&
    fileData.value.scope === 'workspace' &&
    fileData.value.kind === 'markdown' &&
    chatStore.currentId,
  ),
)

const renderedMdHtml = computed(() => {
  if (!fileData.value || fileData.value.kind !== 'markdown') return ''
  const raw = DOMPurify.sanitize(md.render(String(fileData.value.content || '')), PROSE_PURIFY_CONFIG)
  return DOMPurify.sanitize(
    linkifyWorkspacePathsInHtml(raw, fileData.value.scope || 'workspace'),
    RICH_CHIP_PURIFY_CONFIG,
  )
})

const formattedCodeText = computed(() => {
  if (!fileData.value) return ''
  const raw = String(fileData.value.content || '')
  if (fileData.value.kind === 'json' && viewMode.value === 'preview') {
    try {
      return JSON.stringify(JSON.parse(raw), null, 2)
    } catch {
      return raw
    }
  }
  return raw
})

/** 解析 CSV / TSV 文本为表格结构（最多预览 500 行） */
const parsedCsv = computed(() => {
  if (!fileData.value || fileData.value.kind !== 'csv') {
    return { headers: [], rows: [], totalRows: 0, truncatedRows: 0 }
  }
  const sep = fileData.value.ext === '.tsv' ? '\t' : ','
  const lines = String(fileData.value.content || '').split(/\r?\n/).filter((l) => l.length > 0)
  if (!lines.length) return { headers: [], rows: [], totalRows: 0, truncatedRows: 0 }

  const parseLine = (line) => {
    if (sep === '\t') return line.split('\t')
    const out = []
    let cur = ''
    let inQuote = false
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i]
      if (ch === '"') {
        if (inQuote && line[i + 1] === '"') {
          cur += '"'
          i += 1
        } else {
          inQuote = !inQuote
        }
      } else if (ch === sep && !inQuote) {
        out.push(cur)
        cur = ''
      } else {
        cur += ch
      }
    }
    out.push(cur)
    return out
  }

  const headers = parseLine(lines[0])
  const maxRows = 500
  const bodyLines = lines.slice(1)
  const rows = bodyLines.slice(0, maxRows).map(parseLine)
  return {
    headers,
    rows,
    totalRows: bodyLines.length,
    truncatedRows: Math.max(0, bodyLines.length - rows.length),
  }
})

function formatTime(ts) {
  if (!ts) return ''
  return new Date(ts * 1000).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatTimeFull(ts) {
  if (!ts) return '未知'
  return new Date(ts * 1000).toLocaleString('zh-CN')
}

async function loadList() {
  if (loadingList.value) return
  loadingList.value = true
  listError.value = null
  try {
    const data = await api.get('/api/system/workspace-files', { query: { limit: 300 } })
    files.value = Array.isArray(data?.items) ? data.items : []
    categories.value = Array.isArray(data?.categories) ? data.categories : []
  } catch (e) {
    listError.value = e?.type ? e : { msg: e?.msg || '读取工作区文件列表失败', fix: '' }
  } finally {
    loadingList.value = false
  }
}

async function loadFile(path, targetScope = 'workspace') {
  if (!path) return
  currentPath.value = path
  scope.value = targetScope === 'repo' ? 'repo' : 'workspace'
  loadingFile.value = true
  fileError.value = null
  archived.value = false
  archiveError.value = null
  viewMode.value = 'preview'
  try {
    const data = await api.get('/api/system/workspace-files/content', {
      query: { path, scope: scope.value },
    })
    fileData.value = data
    currentPath.value = data?.path || path
    if (data?.scope) scope.value = data.scope
    if (viewerEl.value) viewerEl.value.scrollTop = 0
  } catch (e) {
    fileData.value = null
    fileError.value = e?.type ? e : { msg: e?.msg || '读取文件失败', fix: '' }
  } finally {
    loadingFile.value = false
  }
}

async function refreshAll() {
  if (scope.value === 'workspace') {
    await loadList()
  }
  if (currentPath.value) {
    await loadFile(currentPath.value, scope.value)
  }
}

function toggleBrowser() {
  showBrowser.value = !showBrowser.value
  if (showBrowser.value && scope.value === 'workspace' && !files.value.length) {
    loadList()
  }
}

function closeDrawer() {
  open.value = false
}

async function copyContent() {
  const txt = String(fileData.value?.content || '')
  if (!txt) return
  try {
    await navigator.clipboard.writeText(txt)
    copiedText.value = true
    setTimeout(() => { copiedText.value = false }, 1800)
  } catch {
    // 忽略剪贴板权限限制
  }
}

async function copyPath() {
  const p = String(fileData.value?.path || '')
  if (!p) return
  try {
    await navigator.clipboard.writeText(p)
    copiedPath.value = true
    setTimeout(() => { copiedPath.value = false }, 1800)
  } catch {
    // 忽略剪贴板权限限制
  }
}

function exportBodyHtml() {
  if (!fileData.value) return ''
  if (fileData.value.kind === 'markdown') {
    return DOMPurify.sanitize(md.render(String(fileData.value.content || '')), PROSE_PURIFY_CONFIG)
  }
  const escaped = String(formattedCodeText.value || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
  return `<pre><code>${escaped}</code></pre>`
}

function onExportHtml() {
  if (!fileData.value) return
  exportMarkdownAsHtml(
    fileData.value.title || fileData.value.name,
    exportBodyHtml(),
    {
      path: fileData.value.path,
      categoryLabel: fileData.value.category_label,
      updatedAtText: formatTimeFull(fileData.value.mtime),
    },
  )
}

function onPrintPdf() {
  if (!fileData.value) return
  printDocumentHtml(
    fileData.value.title || fileData.value.name,
    exportBodyHtml(),
    {
      path: fileData.value.path,
      categoryLabel: fileData.value.category_label,
      updatedAtText: formatTimeFull(fileData.value.mtime),
    },
  )
}

async function archiveToReview() {
  if (!canArchiveToReview.value || archiving.value || archived.value) return
  archiving.value = true
  archiveError.value = null
  try {
    await api.post('/api/review/reports', {
      session_id: chatStore.currentId,
      title: fileData.value.title || fileData.value.name,
      content_md: String(fileData.value.content || ''),
      evidence: { source_file: fileData.value.path },
    })
    archived.value = true
  } catch (e) {
    archiveError.value = e?.type ? e : { msg: e?.msg || '存入复盘归档失败', fix: '' }
  } finally {
    archiving.value = false
  }
}

function scrollToHeading(h) {
  const root = proseEl.value
  if (!root || !h?.text) return
  const nodes = root.querySelectorAll('h1, h2, h3, h4')
  for (const el of nodes) {
    if ((el.textContent || '').trim() === h.text.trim()) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' })
      return
    }
  }
}

/** 处理文内文件胶囊、安全外链或合法相对文件链接跳转 */
function onProseClick(e) {
  handleRichContentClick(e, {
    scope: scope.value,
    currentFilePath: fileData.value?.path || '',
    containerEl: proseEl.value,
    onOpenFile: (targetPath, targetScope) => loadFile(targetPath, targetScope || scope.value),
  })
}

async function onOpenEvent(e) {
  const d = e?.detail || {}
  const targetScope = d.scope === 'repo' ? 'repo' : 'workspace'
  const targetPath = String(d.path || '').trim()
  scope.value = targetScope
  if (typeof d.showBrowser === 'boolean') {
    showBrowser.value = d.showBrowser
  } else {
    showBrowser.value = targetScope === 'workspace' && !targetPath
  }
  if (d.category) activeCategory.value = String(d.category)
  open.value = true

  if (targetScope === 'workspace') {
    const listTask = loadList()
    if (targetPath) {
      await loadFile(targetPath, 'workspace')
      await listTask
    } else {
      await listTask
      const first = filteredFiles.value[0] || files.value[0]
      if (first) await loadFile(first.path, 'workspace')
      else {
        fileData.value = null
        currentPath.value = ''
      }
    }
  } else if (targetPath) {
    await loadFile(targetPath, 'repo')
  }
}

function onKeydown(e) {
  if (open.value && e.key === 'Escape') closeDrawer()
}

onMounted(() => {
  window.addEventListener(WORKSPACE_FILE_EVENT, onOpenEvent)
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener(WORKSPACE_FILE_EVENT, onOpenEvent)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.ws-mask {
  position: fixed;
  inset: 0;
  z-index: 270;
  background: rgba(4, 36, 26, 0.36);
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
  display: flex;
  justify-content: flex-end;
}

.ws-drawer {
  width: min(1060px, 95vw);
  height: 100%;
  background: var(--surface);
  border-left: 1px solid var(--hairline);
  box-shadow: var(--shadow-modal);
  display: flex;
  flex-direction: column;
  animation: ws-drawer-in 0.22s cubic-bezier(0.22, 1, 0.36, 1);
}

.ws-drawer.hide-browser {
  width: min(900px, 94vw);
}

@keyframes ws-drawer-in {
  from { transform: translateX(28px); opacity: 0.72; }
  to { transform: none; opacity: 1; }
}

.ws-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 20px;
  border-bottom: 1px solid var(--hairline);
  background: linear-gradient(135deg, var(--pitch-50) 0%, var(--surface) 65%);
  flex-shrink: 0;
}

.ws-title-box {
  display: flex;
  align-items: center;
  gap: 11px;
}

.ws-title-box h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
  color: var(--ink-1);
}

.ws-sub {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--ink-2);
}

.ws-head-ops {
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
  transition: background var(--qxc-motion);
}
.close-btn:hover {
  background: rgba(11, 22, 35, 0.06);
}

.ws-body {
  flex: 1;
  min-height: 0;
  display: flex;
}

.ws-nav {
  width: 288px;
  flex-shrink: 0;
  border-right: 1px solid var(--hairline);
  background: var(--surface-tint);
  display: flex;
  flex-direction: column;
  padding: 12px;
  gap: 10px;
}

.nav-search {
  display: flex;
  align-items: center;
  gap: 7px;
  height: 34px;
  padding: 0 10px;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
  background: var(--surface);
}
.nav-search:focus-within {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}
.ns-input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-size: 12.5px;
  color: var(--ink-1);
}

.cat-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.cat-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline);
  background: var(--surface);
  color: var(--ink-2);
  font-size: 11.5px;
  font-weight: 600;
  transition: all var(--qxc-motion);
}
.cat-pill em {
  font-style: normal;
  color: var(--ink-3);
  font-size: 11px;
}
.cat-pill.active {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.35);
  color: var(--pitch-700);
}
.cat-pill.active em {
  color: var(--pitch-700);
}

.file-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.file-item {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 9px 10px;
  border-radius: var(--r-md);
  border: 1px solid transparent;
  background: transparent;
  text-align: left;
  transition: all var(--qxc-motion);
}
.file-item:hover {
  background: var(--surface);
  border-color: var(--hairline);
}
.file-item.active {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.28);
}

.fi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.fi-name {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-item.active .fi-name {
  color: var(--pitch-700);
}
.fi-cat {
  flex-shrink: 0;
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: var(--r-pill);
  background: rgba(15, 23, 42, 0.05);
  color: var(--ink-3);
}
.fi-meta {
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: 11px;
  color: var(--ink-3);
}
.fi-path {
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

.ws-viewer {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 20px 26px 36px;
  background: var(--surface);
}

.viewer-state {
  padding: 56px 16px;
  text-align: center;
  color: var(--ink-3);
  font-size: 13.5px;
}

.file-header {
  padding-bottom: 14px;
  border-bottom: 1px solid var(--hairline);
  margin-bottom: 12px;
}

.fh-title-row {
  display: flex;
  align-items: center;
  gap: 9px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.fh-title-row h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 800;
  color: var(--ink-1);
  word-break: break-word;
}

.fh-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.path-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline);
  background: var(--surface-tint);
  color: var(--ink-2);
  font-size: 11.5px;
  max-width: 100%;
  transition: all var(--qxc-motion);
}
.path-pill:hover {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
  color: var(--pitch-700);
}
.path-pill .mono {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.copy-tag {
  color: var(--pitch-700);
  font-weight: 600;
  flex-shrink: 0;
}
.meta-dim {
  font-size: 12px;
  color: var(--ink-3);
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.tb-actions {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.warn-strip {
  margin-bottom: 12px;
  padding: 8px 12px;
  border-radius: var(--r-md);
  background: var(--gold-50);
  border: 1px solid rgba(217, 119, 6, 0.25);
  color: var(--gold-700);
  font-size: 12.5px;
}

.outline-box {
  margin-bottom: 14px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  font-size: 12.5px;
}
.outline-box summary {
  cursor: pointer;
  padding: 7px 12px;
  font-weight: 700;
  color: var(--ink-2);
}
.outline-list {
  display: flex;
  flex-wrap: wrap;
  gap: 5px 8px;
  padding: 4px 12px 10px;
}
.ol-item {
  border: 1px solid var(--hairline);
  background: var(--surface);
  color: var(--ink-2);
  border-radius: var(--r-pill);
  padding: 2px 9px;
  font-size: 11.5px;
}
.ol-item.lv-3 {
  opacity: 0.85;
}
.ol-item:hover {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
}

.viewer-prose {
  padding-top: 4px;
}

.csv-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.csv-tip {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}
.csv-scroll {
  overflow: auto;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
}
.csv-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}
.csv-table th {
  background: var(--surface-tint);
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid var(--hairline-strong);
  font-weight: 700;
  white-space: nowrap;
}
.csv-table td {
  padding: 7px 10px;
  border-bottom: 1px solid var(--hairline);
  font-variant-numeric: tabular-nums;
}
.csv-table tr:nth-child(even) td {
  background: rgba(15, 23, 42, 0.015);
}

.img-preview {
  display: flex;
  justify-content: center;
  padding: 16px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-lg);
  background: var(--surface-tint);
}
.img-preview img {
  max-width: 100%;
  max-height: 70vh;
  border-radius: var(--r-md);
}

.binary-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 48px 18px;
  border: 1px dashed var(--hairline-strong);
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  color: var(--ink-2);
  font-size: 13.5px;
}

.code-viewer {
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  overflow: auto;
}
.code-pre {
  margin: 0;
  padding: 14px 16px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--ink-1);
  white-space: pre-wrap;
  word-break: break-word;
}

.spin {
  animation: qxc-spin 0.8s linear infinite;
}
@keyframes qxc-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 768px) {
  .ws-body {
    flex-direction: column;
  }
  .ws-nav {
    width: 100%;
    max-height: 220px;
    border-right: none;
    border-bottom: 1px solid var(--hairline);
  }
  .ws-viewer {
    padding: 14px 14px 28px;
  }
}
</style>
