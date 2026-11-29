/**
 * L3 插件前端宿主（window.QXC 注入、插件模块加载、插槽与路由登记）
 *
 * 所属：web/src/plugin-host。
 * 职责：
 * 1. 启动后拉 `GET /api/plugins`，对每个「已启用且声明了 frontend」的插件，
 *    先把 `window.QXC` 注入成该插件专属的宿主对象，再 `import()` 它的前端产物
 *    （`/plugins/<id>/ui/index.js`）——插件模块在求值时自己调用 registerPanel/registerRoute；
 * 2. 收集各插槽面板与插件内路由，供 `<PluginSlot name="..."/>` 与 `/p/<id>/<path>` 页面渲染；
 * 3. 单个插件加载失败只记录在 `hostState.errors`（插件页展示），**不影响主界面**。
 *
 * 关键约定（插件作者必读）：
 * - `window.QXC` 在 import 之前就已注入；模块里可以 `const host = window.QXC` 一次捕获；
 * - 面板组件在 setup 里也会读 `window.QXC`，所以宿主在渲染每个插件组件前会把
 *   `window.QXC` 切回该插件的宿主对象（见 PluginRuntime.vue），多插件共存不会串号；
 * - Vue 由宿主经 import map 提供（`import 'vue'` 解析到宿主的同一份 Vue 实例），
 *   插件构建必须 `external: ['vue']`。
 */
import { reactive } from 'vue'
import api from '../api/client'
import { createPluginApi } from './api'
import { pushNotification, startNotificationPolling } from './notifications'

/** 开放给 L3 插件挂载的前端插槽列表 */
export const SLOTS = ['sidebar', 'session.panel', 'report.actions', 'settings.section']

/** 插槽的中文名（插件页与报错文案用） */
export const SLOT_LABELS = {
  sidebar: '侧栏入口',
  'session.panel': '会话右侧面板',
  'report.actions': '报告操作',
  'settings.section': '设置页分区',
}

/** 当前 Studio 版本（vite define 注入；开发期缺失时按 0.0.0 处理） */
const APP_VERSION = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '0.0.0'

/**
 * 宿主共享状态（响应式，供布局与插件页读取）。
 * - loaded：已成功加载前端的插件摘要 [{id, name, version, slots, entry}]
 * - errors：pluginId -> {type, msg, fix}（前端加载失败的插件，只在插件页展示）
 * - routes：'/p/<id>/<path>' -> {pluginId, component}（registerRoute 登记）
 * - panels：插槽 -> [{pluginId, title, order, component}]
 */
export const hostState = reactive({
  ready: false,
  loading: false,
  loaded: [],
  errors: {},
  routes: {},
  panels: Object.fromEntries(SLOTS.map((slot) => [slot, []])),
})

/** 每个插件一个宿主对象（window.QXC 的具体值） */
const hosts = new Map()

/**
 * 把插件给的 pages 路径规范成宿主内的插件页面路径，并强制锁定在 `/p/<本插件 id>/...` 命名空间内。
 *
 * 允许三种写法（插件的构建产物里常见三种混用，统一在这里收口）：
 * - '/plugins/<本插件 id>/report' → '/p/<本插件 id>/report'
 * - '/p/<本插件 id>/report'       → '/p/<本插件 id>/report'
 * - 'report'                      → '/p/<本插件 id>/report'
 *
 * 安全约束：
 * 1. 禁止插件通过 '/p/<otherId>/...' 或 '/plugins/<otherId>/...' 劫持其他插件的路由；
 * 2. 禁止包含 `..` 路径段、反斜杠或 `%2e` 编码穿越。
 *
 * @param {string} pluginId 插件 id
 * @param {string} path 插件声明的路径
 * @returns {string} 形如 '/p/<pluginId>/report' 的宿主路由
 */
export function normalizePluginRoute(pluginId, path) {
  const ownId = String(pluginId ?? '').trim()
  if (!ownId || ownId.includes('/') || ownId.includes('\\') || ownId === '..') {
    throw new Error(`插件 ID 非法，无法注册路由：${pluginId}`)
  }
  const rawText = String(path ?? '').trim()
  const pathPart = rawText.split(/[?#]/)[0]
  if (pathPart.includes('\\') || /%2e/i.test(pathPart) || /%5c/i.test(pathPart)) {
    throw new Error(`插件 ${ownId} 注册的路由包含非法字符（反斜杠或编码点号），已拒绝：${path}`)
  }
  const text = pathPart.replace(/^\/+/, '')
  let sub = text
  const viaPlugins = text.match(/^plugins\/([^/]+)\/?(.*)$/)
  const viaP = text.match(/^p\/([^/]+)\/?(.*)$/)
  if (viaPlugins) {
    if (viaPlugins[1] !== ownId) {
      throw new Error(`插件 ${ownId} 禁止注册其他插件（${viaPlugins[1]}）的路由，路由必须位于 /p/${ownId}/ 命名空间内`)
    }
    sub = viaPlugins[2] || ''
  } else if (viaP) {
    if (viaP[1] !== ownId) {
      throw new Error(`插件 ${ownId} 禁止注册其他插件（${viaP[1]}）的路由，路由必须位于 /p/${ownId}/ 命名空间内`)
    }
    sub = viaP[2] || ''
  }
  const segments = sub.split('/')
  if (segments.some((seg) => seg === '..')) {
    throw new Error(`插件 ${ownId} 注册的路由禁止包含上级目录穿越段（..），已拒绝：${path}`)
  }
  let decoded = sub
  for (let i = 0; i < 2; i += 1) {
    try {
      const next = decodeURIComponent(decoded)
      if (next === decoded) break
      decoded = next
    } catch {
      throw new Error(`插件 ${ownId} 注册的路由包含非法 URL 编码，已拒绝：${path}`)
    }
    if (decoded.includes('\\') || decoded.split('/').some((seg) => seg === '..')) {
      throw new Error(`插件 ${ownId} 注册的路由解码后包含非法穿越段，已拒绝：${path}`)
    }
  }
  const normalized = `/p/${ownId}/${sub.replace(/^\/+/, '')}`
  if (!normalized.startsWith(`/p/${ownId}/`)) {
    throw new Error(`插件 ${ownId} 注册的路由超出自身命名空间，已拒绝：${path}`)
  }
  return normalized
}

/**
 * 取（或首次创建）某个插件的宿主对象。
 * @param {string} pluginId 插件 id
 * @returns {object} window.QXC 的内容
 */
export function hostFor(pluginId) {
  const cached = hosts.get(pluginId)
  if (cached) return cached

  const host = {
    pluginId,
    version: APP_VERSION,

    /**
     * 把面板注册到插槽。
     * @param {string} slot 插槽名（写错会被忽略并在控制台提示）
     * @param {object} component Vue 组件
     * @param {{title?: string, order?: number}} [options] 标题与排序（小的靠前）
     */
    registerPanel(slot, component, options = {}) {
      if (!SLOTS.includes(slot)) {
        console.warn(`[QXC] 插件 ${pluginId} 注册了未知插槽「${slot}」，已忽略。可用插槽：${SLOTS.join('、')}`)
        return
      }
      if (!component) {
        console.warn(`[QXC] 插件 ${pluginId} 往「${slot}」注册了空组件，已忽略。`)
        return
      }
      const list = hostState.panels[slot]
      list.push({
        pluginId,
        title: String(options?.title || pluginId),
        order: Number.isFinite(options?.order) ? Number(options.order) : 100,
        component,
      })
      list.sort((a, b) => a.order - b.order || a.title.localeCompare(b.title, 'zh-CN'))
    },

    /**
     * 注册插件内路由页（`/p/<id>/<path>`）。
     * @param {string} path 插件内的页面路径（见 normalizePluginRoute 支持的三种写法）
     * @param {object} component Vue 组件
     */
    registerRoute(path, component) {
      if (!component) {
        console.warn(`[QXC] 插件 ${pluginId} 注册了空的路由组件，已忽略。`)
        return
      }
      const target = normalizePluginRoute(pluginId, path)
      hostState.routes[target] = { pluginId, component }
    },

    /** 插件后端接口（自动带 /api/plugins/<id>/x 前缀，返回已解包的 data） */
    api: createPluginApi(pluginId),

    /**
     * 发一条通知（右下角提示栈）。
     * @param {string} title 标题
     * @param {string} [body] 补充说明
     * @param {'info'|'success'|'warning'|'error'} [level] 级别
     */
    notify(title, body = '', level = 'info') {
      pushNotification({ title, body, level, source: `插件 ${pluginId}` })
    },

    /**
     * 主题信息。当前只有浅色基线，订阅即回调一次。
     * @type {{scheme: string, primary: string, onChange: Function}}
     */
    theme: {
      scheme: 'light',
      primary: '#16a34a',
      /**
       * 订阅主题变化（浅色为唯一方案，立即回调一次并发回空取消函数）。
       * @param {(theme: object) => void} listener 监听器
       * @returns {() => void} 取消订阅
       */
      onChange(listener) {
        if (typeof listener === 'function') listener({ scheme: 'light', primary: '#16a34a' })
        return () => {}
      },
    },
  }
  hosts.set(pluginId, host)
  return host
}

/**
 * 清空全部登记（重新加载插件前调用）。
 */
function resetRegistry() {
  hostState.loaded = []
  hostState.errors = {}
  hostState.routes = {}
  for (const slot of SLOTS) hostState.panels[slot] = []
}

/**
 * 加载单个插件的前端产物。
 * @param {object} meta 插件摘要（GET /api/plugins 的数组项）
 */
async function loadPlugin(meta) {
  const pluginId = meta.id
  // 注入必须在 import 之前：插件模块在求值阶段就会读 window.QXC
  window.QXC = hostFor(pluginId)
  try {
    await import(/* @vite-ignore */ meta.frontend_entry)
    hostState.loaded.push({
      id: pluginId,
      name: meta.name || pluginId,
      version: meta.version || '',
      slots: meta.slots || [],
      entry: meta.frontend_entry,
    })
  } catch (e) {
    hostState.errors[pluginId] = {
      type: 'PLUGIN_FRONTEND_FAILED',
      msg: `插件 ${meta.name || pluginId} 的前端模块加载失败：${e?.message || e}`,
      fix:
        '确认插件已构建（frontend/dist/index.js 存在且是 ES Module）、构建时 external 了 vue，' +
        '并到「插件 · 日志」看后端记录；控制台会有浏览器给出的具体模块错误。修好后点插件页的「重新加载插件」。',
    }
    console.warn(`[QXC] 插件 ${pluginId} 的前端加载失败`, e)
  }
}

/**
 * 重新读取已装插件并重建全部前端挂载（启动时与插件变更后调用）。
 * @returns {Promise<void>}
 */
export async function reloadPlugins() {
  hostState.loading = true
  try {
    const list = await api.get('/api/plugins')
    resetRegistry()
    const targets = (list || []).filter((p) => p.enabled && p.frontend_entry)
    for (const meta of targets) await loadPlugin(meta)
  } catch (e) {
    // 插件列表拉不到（后端未启动等）：主界面照常工作，插件页自己展示错误
    hostState.errors = { ...hostState.errors }
    console.warn('[QXC] 读取插件列表失败', e)
  } finally {
    hostState.loading = false
    hostState.ready = true
  }
}

/**
 * 安装插件宿主（main.js 在 app.mount 之后调用；不阻塞首屏）。
 * @returns {Promise<void>}
 */
export async function installPluginHost() {
  startNotificationPolling()
  await reloadPlugins()
}
