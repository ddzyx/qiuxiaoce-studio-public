/**
 * 会话产出与工作区文件识别、抽屉唤起及多格式导出工具（workspaceFiles.js）。
 *
 * 所属模块：web/src/utils/workspaceFiles.js
 * 主要职责：
 * 1. 识别 Markdown 正文 / 工具轨迹中出现的工作区路径（artifacts/、materials/、memory/ 等）
 *    与二开/运维场景的仓库源码路径，转换为可点击文件胶囊；
 * 2. 通过全局自定义事件唤起 WorkspaceFileDrawer 抽屉进行在线预览、复制与下载；
 * 3. 从单条消息汇总去重生成「本轮产出与关联文件」卡片列表；
 * 4. 提供 Markdown 转独立亮色 HTML 下载、DOMPurify 清洗后的安全打印（另存为 PDF）及富文本链接安全拦截能力。
 */
import DOMPurify from 'dompurify'
import { apiUrl } from '../api/client'
import { sanitizeHttpUrl } from './safeUrl'

export const WORKSPACE_FILE_EVENT = 'qxc:open-workspace-file'

/** 标准富文本白名单清洗配置：禁止原始危险标签与伪协议/协议相对 URI */
export const PROSE_PURIFY_CONFIG = {
  ALLOWED_TAGS: [
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'br', 'hr', 'div', 'span',
    'blockquote', 'pre', 'code', 'ul', 'ol', 'li', 'dl', 'dt', 'dd',
    'strong', 'b', 'em', 'i', 'u', 's', 'del', 'mark', 'sub', 'sup',
    'a', 'img', 'figure', 'figcaption',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td',
    'details', 'summary', 'section',
  ],
  ALLOWED_ATTR: [
    'href', 'title', 'target', 'rel', 'src', 'alt', 'width', 'height',
    'align', 'class', 'id', 'colspan', 'rowspan', 'open',
  ],
  ALLOW_DATA_ATTR: false,
  FORBID_TAGS: [
    'script', 'style', 'iframe', 'object', 'embed', 'svg', 'math',
    'form', 'input', 'button', 'textarea', 'select',
  ],
  FORBID_ATTR: ['style', 'srcdoc', 'formaction'],
  ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|tel):|\/(?!\/)|#|(?![a-zA-Z][a-zA-Z0-9+.-]*:|\/\/)[^\u0000-\u001f\u007f]+)$/i,
}

/** 受控文件胶囊二次白名单清洗配置：仅放行经内部构造的本地文件胶囊属性与安全 http(s)/锚点/相对文件引用 */
export const RICH_CHIP_PURIFY_CONFIG = {
  ...PROSE_PURIFY_CONFIG,
  ALLOWED_TAGS: [...PROSE_PURIFY_CONFIG.ALLOWED_TAGS, 'button', 'svg', 'path'],
  FORBID_TAGS: [
    'script', 'style', 'iframe', 'object', 'embed', 'math',
    'form', 'input', 'textarea', 'select',
  ],
  ALLOWED_ATTR: [
    ...PROSE_PURIFY_CONFIG.ALLOWED_ATTR,
    'type', 'viewbox', 'viewBox', 'd', 'fill', 'fill-opacity',
    'stroke', 'stroke-width', 'aria-hidden', 'data-qxc-file', 'data-qxc-scope',
  ],
  ALLOWED_URI_REGEXP: /^(?:https?:|\/(?!\/)|#|(?![a-zA-Z][a-zA-Z0-9+.-]*:|\/\/)[^\u0000-\u001f\u007f]+)$/i,
}

/**
 * 执行 DOMPurify 白名单净化（兼容非浏览器导入环境）。
 * @param {string} rawHtml 待清洗 HTML 字符串
 * @param {object} [config=PROSE_PURIFY_CONFIG] DOMPurify 配置项
 * @returns {string}
 */
export function sanitizeProseHtml(rawHtml, config = PROSE_PURIFY_CONFIG) {
  const str = String(rawHtml || '')
  if (!str) return ''
  if (typeof DOMPurify?.sanitize === 'function') {
    return DOMPurify.sanitize(str, config)
  }
  return str
}

const WORKSPACE_PREFIXES = ['artifacts', 'materials', 'memory', 'data-model', 'agent-roles']
const REPO_PREFIXES = [
  'web', 'server', 'mcp-football', 'engine-assets', 'scripts',
  'ai-docs', 'config', 'judgments', 'ledger', 'cloud', 'plugin-sdk',
]
const REPO_ROOT_FILES = new Set([
  'README.md', 'AGENTS.md', 'CHANGELOG.md', 'UPGRADING.md',
  'CONTRIBUTING.md', 'qxc_credentials.py', 'qxc_football_store.py', 'rescue.html',
])

const FILE_EXT_RE = /\.(md|markdown|txt|log|json|csv|tsv|html|htm|pdf|png|jpg|jpeg|gif|webp|yml|yaml|py|js|ts|jsx|tsx|vue|css|scss|sql|sh|toml|xml)$/i
const LINE_SUFFIX_RE = /(?:#L\d+(?:-L?\d+)?|:\d+(?::\d+)?)$/i

// 文本节点裸路径匹配正则（只匹配显式带目录前缀的相对路径，避免误伤普通英文单词或比值）
const BARE_WORKSPACE_PATH_RE = /(?:(?:data\/)?workspace\/)?(?:artifacts|materials|memory|data-model|agent-roles)\/[^\s<>"'`()（）【】[\]，。；,;：:!?！？]+/g
const BARE_REPO_PATH_RE = /(?:(?:data\/)?workspace\/(?:artifacts|materials|memory|data-model|agent-roles)|(?:web|server|mcp-football|engine-assets|scripts|ai-docs|config|judgments|ledger|cloud|plugin-sdk))\/[^\s<>"'`()（）【】[\]，。；,;：:!?！？]+/g

const SVG_NS = 'http://www.w3.org/2000/svg'

/**
 * 清理并规范化路径引用：去除引号、file:// 前缀、末尾行号与误粘中英文标点。
 * @param {string} raw 原始路径文本
 * @returns {string} 规范化后的 POSIX 相对路径；空字符串表示无效
 */
export function cleanFileRef(raw) {
  let s = String(raw || '').trim()
  if (!s) return ''
  if ((s.startsWith('`') && s.endsWith('`')) || (s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    s = s.slice(1, -1).trim()
  }
  if (/^file:\/\//i.test(s)) {
    try {
      s = decodeURIComponent(s.slice(7))
    } catch {
      s = s.slice(7)
    }
    if (/^\/[A-Za-z]:\//.test(s)) s = s.slice(1)
  }
  s = s.replace(/[.,;。，；、)）\]】》>"'`]+$/g, '')
  s = s.replace(LINE_SUFFIX_RE, '')
  s = s.replace(/\\/g, '/').trim()
  while (s.startsWith('./')) s = s.slice(2)
  return s
}

/**
 * 校验并标准化本地文件引用；非受支持文件路径返回空串。
 * @param {string} raw 原始路径或链接
 * @param {'workspace'|'repo'} [scope='workspace'] 作用域
 * @returns {string} 标准化路径；不符合条件返回空串
 */
export function normalizeFileRef(raw, scope = 'workspace') {
  const s = cleanFileRef(raw)
  if (!s || s.length > 360) return ''
  if (/^(https?:|mailto:|tel:|javascript:|data:|#)/i.test(s)) return ''
  if (/[\r\n\t]/.test(s)) return ''
  // 排除命令行或带多个空格的句子（显式目录前缀除外）
  const hasExplicitWsPrefix = /^(?:(?:data\/)?workspace\/)?(?:artifacts|materials|memory|data-model|agent-roles)\//.test(s)
  const hasExplicitRepoPrefix = /^(?:web|server|mcp-football|engine-assets|scripts|ai-docs|config|judgments|ledger|cloud|plugin-sdk)\//.test(s)
  if (/\s/.test(s) && !hasExplicitWsPrefix && !hasExplicitRepoPrefix) return ''

  // 统一剥离 workspace 前缀
  let rel = s
  if (scope === 'workspace') {
    if (rel.startsWith('data/workspace/')) rel = rel.slice('data/workspace/'.length)
    else if (rel.startsWith('workspace/')) rel = rel.slice('workspace/'.length)
    if (!rel || rel.startsWith('..') || rel.startsWith('/')) return ''
    if (rel.startsWith('api/')) return ''
    const top = rel.split('/')[0]
    if (WORKSPACE_PREFIXES.includes(top) && rel.length > top.length + 1) {
      return rel
    }
    if (rel.includes('/') && FILE_EXT_RE.test(rel)) {
      return rel
    }
    return ''
  }

  // repo 作用域
  if (rel.startsWith('/')) {
    // 绝对路径交由后端做根内判定，前端只放行含项目目录或文件后缀的绝对路径
    if (rel.includes('/artifacts/') || rel.includes('/materials/') || FILE_EXT_RE.test(rel)) {
      return rel
    }
    return ''
  }
  if (rel.startsWith('..')) return ''
  if (REPO_ROOT_FILES.has(rel)) return rel
  if (hasExplicitWsPrefix) return rel.startsWith('data/') || rel.startsWith('workspace/') ? rel : `data/workspace/${rel}`
  if (hasExplicitRepoPrefix && (FILE_EXT_RE.test(rel) || rel.split('/').length >= 2)) return rel
  if (rel.includes('/') && FILE_EXT_RE.test(rel) && !rel.startsWith('api/')) return rel
  return ''
}

/**
 * 构造工作区文件下载 / 图片内联 URL。
 * @param {string} path 文件路径
 * @param {'workspace'|'repo'} [scope='workspace'] 作用域
 * @param {boolean} [inline=false] 是否请求内联（仅光栅图片有效）
 * @returns {string}
 */
export function buildDownloadUrl(path, scope = 'workspace', inline = false) {
  const qs = new URLSearchParams({
    path: String(path || ''),
    scope: scope === 'repo' ? 'repo' : 'workspace',
  })
  if (inline) qs.set('inline', '1')
  return apiUrl(`/api/system/workspace-files/download?${qs.toString()}`)
}

/**
 * 全局唤起右侧抽屉并打开指定文件。
 * @param {string} path 文件路径
 * @param {object} [options] 选项：{ scope, showBrowser, title }
 */
export function openWorkspaceFile(path, options = {}) {
  const cleaned = cleanFileRef(path)
  if (!cleaned) return
  window.dispatchEvent(new CustomEvent(WORKSPACE_FILE_EVENT, {
    detail: {
      path: cleaned,
      scope: options.scope === 'repo' ? 'repo' : 'workspace',
      showBrowser: options.showBrowser,
      title: options.title || '',
    },
  }))
}

/**
 * 仅打开工作区文件浏览器抽屉（不指定具体文件时默认选中最新文件）。
 * @param {object} [options] 选项：{ scope, category }
 */
export function openWorkspaceFilesDrawer(options = {}) {
  window.dispatchEvent(new CustomEvent(WORKSPACE_FILE_EVENT, {
    detail: {
      path: '',
      scope: options.scope === 'repo' ? 'repo' : 'workspace',
      showBrowser: true,
      category: options.category || '',
    },
  }))
}

/**
 * 使用纯 DOM API 创建可点击的文件胶囊 button 元素（零 innerHTML）。
 * @param {Document} doc 文档对象
 * @param {string} filePath 标准化路径
 * @param {string} labelText 展示文字
 * @param {'workspace'|'repo'} scope 作用域
 * @returns {HTMLButtonElement}
 */
function createFileChipButton(doc, filePath, labelText, scope) {
  const btn = doc.createElement('button')
  btn.type = 'button'
  btn.className = 'qxc-file-chip'
  btn.dataset.qxcFile = filePath
  btn.dataset.qxcScope = scope
  btn.title = `点击查看与导出：${filePath}`

  const svg = doc.createElementNS(SVG_NS, 'svg')
  svg.setAttribute('class', 'qxc-file-chip-ico')
  svg.setAttribute('viewBox', '0 0 16 16')
  svg.setAttribute('width', '13')
  svg.setAttribute('height', '13')
  svg.setAttribute('aria-hidden', 'true')
  const p1 = doc.createElementNS(SVG_NS, 'path')
  p1.setAttribute('d', 'M3.5 1.8A1.3 1.3 0 0 1 4.8.5h4.8L13 3.9v10.3a1.3 1.3 0 0 1-1.3 1.3H4.8a1.3 1.3 0 0 1-1.3-1.3V1.8z')
  p1.setAttribute('fill', 'currentColor')
  p1.setAttribute('fill-opacity', '0.16')
  p1.setAttribute('stroke', 'currentColor')
  p1.setAttribute('stroke-width', '1.25')
  const p2 = doc.createElementNS(SVG_NS, 'path')
  p2.setAttribute('d', 'M9.4.8v3.3h3.3')
  p2.setAttribute('fill', 'none')
  p2.setAttribute('stroke', 'currentColor')
  p2.setAttribute('stroke-width', '1.2')
  svg.appendChild(p1)
  svg.appendChild(p2)
  btn.appendChild(svg)

  const span = doc.createElement('span')
  span.className = 'qxc-file-chip-label'
  span.textContent = labelText
  btn.appendChild(span)
  return btn
}

/**
 * 将渲染后的 Markdown HTML 先经 DOMPurify 严格净化，再将本地文件路径替换为可点击文件胶囊，
 * 跳过 <pre> 代码块，并对所有外链执行协议白名单校验。
 * @param {string} html markdown-it 输出的 HTML 字符串
 * @param {'workspace'|'repo'} [scope='workspace'] 作用域
 * @returns {string} 净化并转换胶囊后的安全 HTML
 */
export function linkifyWorkspacePathsInHtml(html, scope = 'workspace') {
  const safeInput = sanitizeProseHtml(html, PROSE_PURIFY_CONFIG)
  if (!safeInput || typeof window === 'undefined' || typeof DOMParser === 'undefined') {
    return safeInput
  }
  const parser = new DOMParser()
  const doc = parser.parseFromString(`<div id="qxc-linkify-root">${safeInput}</div>`, 'text/html')
  const root = doc.getElementById('qxc-linkify-root')
  if (!root) return safeInput

  // 1. 转换行内 <code>（跳过 <pre> 内的代码块）
  const codes = Array.from(root.querySelectorAll('code'))
  for (const codeEl of codes) {
    if (codeEl.closest('pre') || codeEl.closest('a') || codeEl.closest('button')) continue
    const text = (codeEl.textContent || '').trim()
    const norm = normalizeFileRef(text, scope)
    if (!norm) continue
    const btn = createFileChipButton(doc, norm, text, scope)
    codeEl.replaceWith(btn)
  }

  // 2. 处理 <a> 链接：仅允许 http(s) 安全外链、页内锚点或受控工作区路径，剥离 // 与非安全协议
  const links = Array.from(root.querySelectorAll('a'))
  for (const a of links) {
    const href = (a.getAttribute('href') || '').trim()
    if (!href) continue
    if (href.startsWith('#')) continue
    if (href.startsWith('//') || /^[a-zA-Z][a-zA-Z0-9+.-]*:/i.test(href)) {
      const safeExternal = sanitizeHttpUrl(href)
      if (safeExternal) {
        a.setAttribute('href', safeExternal)
        a.setAttribute('target', '_blank')
        a.setAttribute('rel', 'noopener noreferrer')
      } else {
        a.removeAttribute('href')
      }
      continue
    }
    const norm = normalizeFileRef(href, scope)
    if (norm) {
      a.classList.add('qxc-file-chip', 'is-link')
      a.dataset.qxcFile = norm
      a.dataset.qxcScope = scope
      a.setAttribute('title', `点击查看与导出：${norm}`)
    }
  }

  // 3. 处理纯文本节点里裸写的显式路径（如 artifacts/2026-11-28/xxx.md）
  const pathRegex = scope === 'repo' ? BARE_REPO_PATH_RE : BARE_WORKSPACE_PATH_RE
  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  const textNodes = []
  let cur = walker.nextNode()
  while (cur) {
    const parent = cur.parentElement
    if (parent && !parent.closest('pre, code, a, button, script, style')) {
      textNodes.push(cur)
    }
    cur = walker.nextNode()
  }

  for (const tn of textNodes) {
    const val = tn.nodeValue || ''
    pathRegex.lastIndex = 0
    if (!pathRegex.test(val)) continue
    pathRegex.lastIndex = 0
    const frag = doc.createDocumentFragment()
    let lastIdx = 0
    let m
    while ((m = pathRegex.exec(val)) !== null) {
      const rawMatch = m[0]
      const cleanedDisplay = rawMatch.replace(/[.,;。，；、)）\]】》>]+$/g, '')
      const norm = normalizeFileRef(cleanedDisplay, scope)
      if (!norm) continue
      if (m.index > lastIdx) {
        frag.appendChild(doc.createTextNode(val.slice(lastIdx, m.index)))
      }
      frag.appendChild(createFileChipButton(doc, norm, cleanedDisplay, scope))
      // 保留被剥掉的尾标点
      const tail = rawMatch.slice(cleanedDisplay.length)
      if (tail) frag.appendChild(doc.createTextNode(tail))
      lastIdx = m.index + rawMatch.length
    }
    if (lastIdx > 0) {
      if (lastIdx < val.length) {
        frag.appendChild(doc.createTextNode(val.slice(lastIdx)))
      }
      tn.replaceWith(frag)
    }
  }

  return sanitizeProseHtml(root.innerHTML, RICH_CHIP_PURIFY_CONFIG)
}

/**
 * 统一拦截富文本容器内的点击事件：
 * 1. 命中 [data-qxc-file] 文件胶囊时在右侧抽屉打开预览；
 * 2. 命中页内 #锚点 时在容器内平滑定位；
 * 3. 对所有非页内锚点、非合法工作区路径的 <a href> 一律先 event.preventDefault()，
 *    仅允许通过 sanitizeHttpUrl(href) 的 http(s):// 外链在新标签页安全打开，
 *    彻底阻断 //example.com 协议相对原窗跳走及 vscode:/smb:/javascript: 等系统伪协议唤起。
 *
 * @param {MouseEvent} event 点击事件对象
 * @param {{scope?: 'workspace'|'repo', currentFilePath?: string, containerEl?: HTMLElement|null, onOpenFile?: Function|null}} [options]
 */
export function handleRichContentClick(event, options = {}) {
  const target = event?.target
  if (!target || typeof target.closest !== 'function') return
  const scope = options.scope === 'repo' ? 'repo' : 'workspace'
  const openFn = typeof options.onOpenFile === 'function'
    ? options.onOpenFile
    : (filePath, fileScope) => openWorkspaceFile(filePath, { scope: fileScope })

  const chip = target.closest('[data-qxc-file]')
  if (chip) {
    event.preventDefault()
    const filePath = chip.getAttribute('data-qxc-file')
    const chipScope = chip.getAttribute('data-qxc-scope') || scope
    if (filePath) openFn(filePath, chipScope)
    return
  }

  const anchor = target.closest('a')
  if (!anchor) return
  const rawHref = String(anchor.getAttribute('href') || '').trim()
  if (!rawHref) {
    event.preventDefault()
    return
  }

  if (rawHref.startsWith('#')) {
    event.preventDefault()
    const rawId = rawHref.slice(1)
    if (!rawId) return
    let decodedId = rawId
    try {
      decodedId = decodeURIComponent(rawId)
    } catch {
      decodedId = rawId
    }
    const root = options.containerEl || anchor.closest('.qxc-prose') || document
    if (root && typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
      const targetEl =
        root.querySelector(`[id="${CSS.escape(decodedId)}"]`) ||
        root.querySelector(`[id="${CSS.escape(rawId)}"]`)
      if (targetEl && typeof targetEl.scrollIntoView === 'function') {
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }
    }
    return
  }

  // 所有非页内锚点链接一律先阻止浏览器默认导航
  event.preventDefault()

  // 拦截协议相对地址（如 //example.com）
  if (rawHref.startsWith('//')) {
    return
  }

  // 带协议头的链接仅放行经 sanitizeHttpUrl 验证的 http/https 外链新标签打开
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/i.test(rawHref)) {
    const safeExternal = sanitizeHttpUrl(rawHref)
    if (safeExternal) {
      const win = window.open(safeExternal, '_blank', 'noopener,noreferrer')
      if (win) win.opener = null
    }
    return
  }

  // 相对路径：仅允许解析后属于合法工作区/仓库白名单范围的文件在抽屉内打开
  let candidate = rawHref.split(/[?#]/)[0].trim()
  try {
    candidate = decodeURIComponent(candidate)
  } catch {
    // 保留原值
  }
  if (!candidate || candidate.startsWith('..')) return

  const curFile = String(options.currentFilePath || '').trim()
  if (curFile && !candidate.startsWith('/')) {
    const curDir = curFile.includes('/') ? curFile.slice(0, curFile.lastIndexOf('/')) : ''
    const rel = candidate.startsWith('./') ? candidate.slice(2) : candidate
    if (curDir && rel && !rel.startsWith('..')) {
      const combined = `${curDir}/${rel}`
      const normCombined = normalizeFileRef(combined, scope)
      if (normCombined) {
        openFn(normCombined, scope)
        return
      }
    }
  }

  const norm = normalizeFileRef(candidate, scope)
  if (norm) {
    openFn(norm, scope)
  }
}

const ACTION_WEIGHT = { write: 4, edit: 3, ref: 2, read: 1 }
const ACTION_LABELS = {
  write: '已生成',
  edit: '已更新',
  ref: '产出文档',
  read: '已读取',
}

/**
 * 判断工具调用名对应的文件动作类型。
 * @param {string} toolName 工具名
 * @returns {'write'|'edit'|'read'}
 */
function inferToolAction(toolName) {
  const n = String(toolName || '').toLowerCase()
  if (/write|create|save|export/.test(n)) return 'write'
  if (/edit|patch|replace|modify|update/.test(n)) return 'edit'
  return 'read'
}

/**
 * 从单条助手消息（事件轨迹 + 正文引用）汇总并去重关联文件列表。
 * @param {object} message 消息对象 { content, events }
 * @param {'workspace'|'repo'} [scope='workspace'] 作用域
 * @returns {Array<{path: string, name: string, dir: string, action: string, actionLabel: string}>}
 */
export function extractMessageFiles(message, scope = 'workspace') {
  if (!message || message.role !== 'assistant') return []
  const map = new Map()

  const upsert = (rawPath, action) => {
    const norm = normalizeFileRef(rawPath, scope)
    if (!norm) return
    const prev = map.get(norm)
    if (!prev || ACTION_WEIGHT[action] > ACTION_WEIGHT[prev.action]) {
      const idx = norm.lastIndexOf('/')
      const name = idx >= 0 ? norm.slice(idx + 1) : norm
      const dir = idx >= 0 ? norm.slice(0, idx) : ''
      map.set(norm, {
        path: norm,
        name,
        dir,
        action,
        actionLabel: ACTION_LABELS[action] || '相关文件',
      })
    }
  }

  // 1. 扫描工具调用事件里的路径
  const events = Array.isArray(message.events) ? message.events : []
  for (const ev of events) {
    if (!ev || ev.type !== 'tool_call') continue
    const p = ev.data?.path
    if (p) upsert(p, inferToolAction(ev.data?.name))
  }

  // 2. 扫描正文中的反引号路径、Markdown 链接及显式工作区路径
  const content = String(message.content || '')
  if (content) {
    const inlineCodeRe = /`([^`\n]{3,280})`/g
    let m
    while ((m = inlineCodeRe.exec(content)) !== null) {
      upsert(m[1], 'ref')
    }
    const mdLinkRe = /\[[^\]]+\]\(([^)\s]+)\)/g
    while ((m = mdLinkRe.exec(content)) !== null) {
      upsert(m[1], 'ref')
    }
    const bareRe = scope === 'repo' ? BARE_REPO_PATH_RE : BARE_WORKSPACE_PATH_RE
    bareRe.lastIndex = 0
    while ((m = bareRe.exec(content)) !== null) {
      upsert(m[0], 'ref')
    }
  }

  // workspace 模式下过滤掉非实质产出的内部角色/字典读取记录，优先突出研究产物与正文提及文件
  const list = Array.from(map.values()).filter((it) => {
    if (scope === 'workspace' && it.action === 'read' && (it.path.startsWith('agent-roles/') || it.path.startsWith('data-model/'))) {
      return false
    }
    return true
  })

  list.sort((a, b) => ACTION_WEIGHT[b.action] - ACTION_WEIGHT[a.action])
  return list
}

/**
 * 格式化文件字节数。
 * @param {number} bytes 字节数
 * @returns {string}
 */
export function formatFileSize(bytes) {
  const n = Number(bytes || 0)
  if (!Number.isFinite(n) || n < 0) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(2)} MB`
}

/**
 * 清理安全导出文件名。
 * @param {string} title 原始标题
 * @param {string} ext 目标后缀（如 .html）
 * @returns {string}
 */
export function buildSafeFilename(title, ext = '.html') {
  const stem = String(title || '球小策研究文档')
    .replace(/\.[^.]+$/, '')
    .replace(/[\\/:*?"<>|]/g, '_')
    .trim()
    .slice(0, 80) || '球小策研究文档'
  return `${stem}${ext}`
}

function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

/**
 * 生成独立的亮色 V5 绿茵精工排版 HTML 字符串（适合离线查看或打印/另存 PDF）。
 * @param {string} title 文档标题
 * @param {string} bodyHtml 渲染后的正文 HTML
 * @param {object} [meta] 元数据 { path, categoryLabel, updatedAtText }
 * @returns {string}
 */
export function buildStandaloneHtmlDocument(title, bodyHtml, meta = {}) {
  const safeTitle = escapeHtml(title || '球小策 Studio 文档')
  const safeBodyHtml = sanitizeProseHtml(bodyHtml, RICH_CHIP_PURIFY_CONFIG)
  const kickerText = escapeHtml(meta.kicker || '球小策 Studio · 研究文档导出')
  const metaItems = []
  if (meta.categoryLabel) metaItems.push(`<span>分类：${escapeHtml(meta.categoryLabel)}</span>`)
  if (meta.path) metaItems.push(`<span>路径：<code>${escapeHtml(meta.path)}</code></span>`)
  if (meta.updatedAtText) metaItems.push(`<span>更新时间：${escapeHtml(meta.updatedAtText)}</span>`)
  metaItems.push('<span>来源：球小策 Studio</span>')

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${safeTitle}</title>
  <style>
    :root {
      color-scheme: light;
      --ink-1: #0b1623;
      --ink-2: #475569;
      --ink-3: #64748b;
      --pitch-600: #059669;
      --pitch-700: #047857;
      --pitch-900: #064e3b;
      --surface: #ffffff;
      --tint: #f7faf8;
      --hairline: rgba(15, 23, 42, 0.1);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 32px 18px 48px;
      background: #f4f6f2;
      color: var(--ink-1);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      line-height: 1.75;
      font-size: 15px;
    }
    .doc-shell {
      max-width: 860px;
      margin: 0 auto;
      background: var(--surface);
      border: 1px solid var(--hairline);
      border-radius: 16px;
      padding: 28px 36px 40px;
      box-shadow: 0 12px 32px rgba(11, 22, 35, 0.06);
    }
    .doc-header {
      border-bottom: 1px solid var(--hairline);
      padding-bottom: 16px;
      margin-bottom: 22px;
    }
    .doc-kicker {
      display: inline-block;
      padding: 2px 10px;
      border-radius: 999px;
      background: #ecfdf5;
      color: var(--pitch-700);
      font-size: 12px;
      font-weight: 700;
      margin-bottom: 8px;
    }
    .doc-header h1 {
      margin: 0 0 10px;
      font-size: 24px;
      line-height: 1.3;
      color: var(--ink-1);
    }
    .doc-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 10px 18px;
      font-size: 12.5px;
      color: var(--ink-3);
    }
    .doc-body h1, .doc-body h2, .doc-body h3 {
      color: var(--ink-1);
      margin-top: 22px;
      margin-bottom: 10px;
      line-height: 1.35;
    }
    .doc-body h2 {
      font-size: 18px;
      padding-left: 10px;
      border-left: 3.5px solid var(--pitch-600);
    }
    .doc-body h3 { font-size: 15.5px; }
    .doc-body p { margin: 8px 0; color: #1e293b; }
    .doc-body ul, .doc-body ol {
      margin: 8px 0 14px;
      padding: 12px 16px 12px 26px;
      border-radius: 10px;
      background: var(--tint);
      border: 1px solid var(--hairline);
    }
    .doc-body blockquote {
      margin: 12px 0;
      padding: 10px 14px;
      border-radius: 8px;
      background: #fffbeb;
      border: 1px solid rgba(217, 119, 6, 0.22);
      border-left: 3.5px solid #d97706;
      color: #5c3a0d;
      font-size: 14px;
    }
    .doc-body code {
      padding: 2px 6px;
      border-radius: 5px;
      background: #f1f5f9;
      color: var(--pitch-900);
      font-size: 0.9em;
    }
    .doc-body pre {
      padding: 13px 15px;
      border-radius: 10px;
      background: #0b1623;
      color: #e2e8f0;
      overflow-x: auto;
      font-size: 13px;
      line-height: 1.6;
    }
    .doc-body pre code {
      padding: 0;
      background: transparent;
      color: inherit;
    }
    .doc-body table {
      width: 100%;
      border-collapse: collapse;
      margin: 12px 0;
      font-size: 13.5px;
    }
    .doc-body th {
      background: var(--tint);
      text-align: left;
      padding: 8px 11px;
      border: 1px solid var(--hairline);
    }
    .doc-body td {
      padding: 8px 11px;
      border: 1px solid var(--hairline);
    }
    .qxc-file-chip {
      border: 1px solid rgba(5, 150, 105, 0.25);
      background: #ecfdf5;
      color: var(--pitch-700);
      border-radius: 6px;
      padding: 1px 6px;
      font-size: 0.9em;
    }
    .conv-turn {
      margin-bottom: 18px;
      padding: 14px 16px;
      border: 1px solid var(--hairline);
      border-radius: 12px;
      background: #ffffff;
      break-inside: avoid-page;
    }
    .conv-turn.is-user {
      background: #f4fbf8;
      border-color: rgba(5, 150, 105, 0.22);
    }
    .conv-turn-head {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 8px;
      padding-bottom: 6px;
      border-bottom: 1px solid var(--hairline);
    }
    .conv-turn-role {
      display: inline-block;
      padding: 1px 8px;
      border-radius: 999px;
      background: #ecfdf5;
      color: var(--pitch-700);
      font-size: 12px;
      font-weight: 700;
    }
    .conv-turn-role.is-user {
      background: #e2e8f0;
      color: var(--ink-1);
    }
    .conv-turn-meta {
      font-size: 12px;
      color: var(--ink-3);
    }
    .conv-turn-user {
      white-space: pre-wrap;
      word-break: break-word;
      color: var(--ink-1);
    }
    @media print {
      body { background: #ffffff; padding: 0; }
      .doc-shell { box-shadow: none; border: none; padding: 0; max-width: 100%; }
    }
  </style>
</head>
<body>
  <main class="doc-shell">
    <header class="doc-header">
      <div class="doc-kicker">${kickerText}</div>
      <h1>${safeTitle}</h1>
      <div class="doc-meta">${metaItems.join('')}</div>
    </header>
    <article class="doc-body">${safeBodyHtml}</article>
  </main>
</body>
</html>`
}

/**
 * 导出独立 HTML 文件并触发浏览器下载。
 * @param {string} title 标题
 * @param {string} bodyHtml 正文 HTML
 * @param {object} [meta] 元数据
 */
export function exportMarkdownAsHtml(title, bodyHtml, meta = {}) {
  const html = buildStandaloneHtmlDocument(title, bodyHtml, meta)
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = buildSafeFilename(title || meta.path, '.html')
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1500)
}

/**
 * 在隐藏 iframe 中排版并唤起浏览器打印 / 另存为 PDF（写入前经 DOMPurify 严格净化正文）。
 * @param {string} title 标题
 * @param {string} bodyHtml 正文 HTML
 * @param {object} [meta] 元数据
 */
export function printDocumentHtml(title, bodyHtml, meta = {}) {
  const sanitizedBody = DOMPurify.sanitize(String(bodyHtml || ''), PROSE_PURIFY_CONFIG)
  const html = buildStandaloneHtmlDocument(title, sanitizedBody, meta)
  const iframe = document.createElement('iframe')
  iframe.style.position = 'fixed'
  iframe.style.right = '0'
  iframe.style.bottom = '0'
  iframe.style.width = '0'
  iframe.style.height = '0'
  iframe.style.border = '0'
  iframe.setAttribute('aria-hidden', 'true')
  document.body.appendChild(iframe)

  const cleanup = () => {
    setTimeout(() => {
      if (iframe.parentNode) iframe.parentNode.removeChild(iframe)
    }, 1000)
  }

  const doc = iframe.contentDocument || iframe.contentWindow?.document
  if (!doc) {
    cleanup()
    return
  }
  doc.open()
  doc.write(html)
  doc.close()

  setTimeout(() => {
    try {
      iframe.contentWindow?.focus()
      iframe.contentWindow?.print()
    } finally {
      cleanup()
    }
  }, 120)
}

function formatExportTime(ts) {
  if (!ts) return ''
  const num = Number(ts)
  const d = Number.isFinite(num) && num > 0 ? new Date(num > 1e12 ? num : num * 1000) : new Date(ts)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleString('zh-CN', { hour12: false })
}

/**
 * 导出纯 Markdown 文本文件并触发浏览器下载。
 * @param {string} title 文件标题
 * @param {string} markdownText Markdown 正文内容
 * @param {object} [meta] 元数据 { path }
 */
export function exportTextAsMarkdown(title, markdownText, meta = {}) {
  const text = String(markdownText || '')
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = buildSafeFilename(title || meta.path, '.md')
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1500)
}

/**
 * 将会话消息列表拼装为结构化 Markdown 字符串。
 * @param {string} title 会话标题
 * @param {Array<object>} messages 消息列表
 * @param {object} [meta] 元数据 { kicker, assistantLabel }
 * @returns {string}
 */
export function formatConversationMarkdown(title, messages, meta = {}) {
  const list = Array.isArray(messages) ? messages : []
  const assistantLabel = meta.assistantLabel || 'AI 助手'
  const lines = [
    `# ${title || '会话记录'}`,
    '',
    `- 场景：${meta.kicker || '球小策 Studio · 会话导出'}`,
    `- 导出时间：${new Date().toLocaleString('zh-CN', { hour12: false })}`,
    `- 消息数：${list.length} 条`,
    '',
    '---',
    '',
  ]

  list.forEach((m, idx) => {
    const isUser = m?.role === 'user'
    const roleLabel = isUser ? '我' : assistantLabel
    const metaParts = []
    const timeText = formatExportTime(m?.created_at)
    if (timeText) metaParts.push(`时间：${timeText}`)
    if (!isUser && m?.snapshot_id) metaParts.push(`改前快照：${m.snapshot_id}`)
    lines.push(`## 第 ${idx + 1} 轮 · ${roleLabel}`)
    if (metaParts.length) {
      lines.push('')
      lines.push(`> ${metaParts.join(' · ')}`)
    }
    lines.push('')
    lines.push(String(m?.content || '').trim() || '（空消息）')
    lines.push('')
  })

  return lines.join('\n')
}

/**
 * 将会话消息列表构建为独立 HTML 导出正文（按轮次分块，复用 .conv-turn 样式）。
 * @param {Array<object>} messages 消息列表
 * @param {(content: string) => string} renderMarkdownFn 助手消息 Markdown 转 HTML 函数
 * @param {object} [meta] 元数据 { assistantLabel }
 * @returns {string}
 */
export function buildConversationHtmlBody(messages, renderMarkdownFn, meta = {}) {
  const list = Array.isArray(messages) ? messages : []
  const assistantLabel = meta.assistantLabel || 'AI 助手'
  const renderFn = typeof renderMarkdownFn === 'function' ? renderMarkdownFn : (s) => `<pre>${escapeHtml(s)}</pre>`

  return list
    .map((m, idx) => {
      const isUser = m?.role === 'user'
      const roleLabel = isUser ? '我' : assistantLabel
      const metaParts = [`第 ${idx + 1} 轮`]
      const timeText = formatExportTime(m?.created_at)
      if (timeText) metaParts.push(timeText)
      if (!isUser && m?.snapshot_id) metaParts.push(`改前快照 ${m.snapshot_id}`)
      const rawContent = String(m?.content || '')
      const body = isUser
        ? `<div class="conv-turn-user">${escapeHtml(rawContent)}</div>`
        : renderFn(rawContent)

      return `<section class="conv-turn${isUser ? ' is-user' : ''}">
        <div class="conv-turn-head">
          <span class="conv-turn-role${isUser ? ' is-user' : ''}">${escapeHtml(roleLabel)}</span>
          <span class="conv-turn-meta">${escapeHtml(metaParts.join(' · '))}</span>
        </div>
        <div class="conv-turn-body">${body}</div>
      </section>`
    })
    .join('\n')
}

/**
 * 导出整段会话为 Markdown (.md) 文件。
 * @param {string} title 会话标题
 * @param {Array<object>} messages 消息列表
 * @param {object} [meta] 元数据 { kicker, assistantLabel }
 */
export function exportConversationAsMarkdown(title, messages, meta = {}) {
  const mdText = formatConversationMarkdown(title, messages, meta)
  exportTextAsMarkdown(title || '会话记录', mdText, meta)
}

/**
 * 导出整段会话为独立排版 HTML 文件。
 * @param {string} title 会话标题
 * @param {Array<object>} messages 消息列表
 * @param {(content: string) => string} renderMarkdownFn Markdown 渲染函数
 * @param {object} [meta] 元数据 { kicker, assistantLabel, categoryLabel, updatedAtText }
 */
export function exportConversationAsHtml(title, messages, renderMarkdownFn, meta = {}) {
  const bodyHtml = buildConversationHtmlBody(messages, renderMarkdownFn, meta)
  exportMarkdownAsHtml(title || '会话记录', bodyHtml, {
    ...meta,
    updatedAtText: meta.updatedAtText || new Date().toLocaleString('zh-CN', { hour12: false }),
  })
}

/**
 * 将整段会话排版并唤起浏览器打印 / 另存 PDF。
 * @param {string} title 会话标题
 * @param {Array<object>} messages 消息列表
 * @param {(content: string) => string} renderMarkdownFn Markdown 渲染函数
 * @param {object} [meta] 元数据 { kicker, assistantLabel, categoryLabel, updatedAtText }
 */
export function printConversationHtml(title, messages, renderMarkdownFn, meta = {}) {
  const bodyHtml = buildConversationHtmlBody(messages, renderMarkdownFn, meta)
  printDocumentHtml(title || '会话记录', bodyHtml, {
    ...meta,
    updatedAtText: meta.updatedAtText || new Date().toLocaleString('zh-CN', { hour12: false }),
  })
}
