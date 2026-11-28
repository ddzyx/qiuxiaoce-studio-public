/**
 * 宿主通知栈（插件通知与插件页操作的统一落点）
 *
 * 所属：web/src/plugin-host。
 * 职责：
 * 1. 提供 `pushNotification()`：插件通过 `window.QXC.notify(...)` 或后端
 *    `ctx.emit_notification(...)`（经 /api/plugin-host/notifications 轮询拿到）发来的提示，
 *    统一进这里排队，由 HostToastStack.vue 在右下角渲染；
 * 2. 提供 `startNotificationPolling()`：页面启动后定时拉取后端登记的插件通知。
 *
 * 为什么自建提示栈：本项目没有引入组件库的 Toast（全站零 t-* 组件），
 * 而插件的通知必须有落点是「宿主保证」的能力，且失败不能影响主界面。
 */
import { reactive } from 'vue'
import api from '../api/client'

/** 通知队列（最多同时挂 4 条，超出丢最旧的） */
export const notifications = reactive({ items: [] })

/** 单条提示的存活毫秒数 */
const TTL = 5200
/** 后端通知轮询间隔（20 秒；插件通知不是实时性业务，轮询足够且不打扰） */
const POLL_MS = 20000

let seq = 0

/**
 * 推一条提示进队列（自动在 TTL 后移除）。
 * @param {{title?: string, body?: string, level?: string, source?: string}} item 提示内容
 * @returns {number} 该提示的 id
 */
export function pushNotification(item = {}) {
  seq += 1
  const id = seq
  const level = ['info', 'success', 'warning', 'error'].includes(item.level) ? item.level : 'info'
  notifications.items.push({
    id,
    title: String(item.title || '提示').slice(0, 120),
    body: String(item.body || '').slice(0, 300),
    level,
    source: String(item.source || ''),
  })
  if (notifications.items.length > 4) notifications.items.shift()
  setTimeout(() => dismissNotification(id), TTL)
  return id
}

/**
 * 关掉一条提示。
 * @param {number} id pushNotification 返回的 id
 */
export function dismissNotification(id) {
  const index = notifications.items.findIndex((n) => n.id === id)
  if (index >= 0) notifications.items.splice(index, 1)
}

/** 轮询游标（后端每条通知带自增 seq，避免重复弹） */
let cursor = 0
let timer = null

/**
 * 拉一次后端登记的插件通知（失败静默：通知不是主流程，不该产生报错噪音）。
 */
async function pollOnce() {
  try {
    const data = await api.get('/api/plugin-host/notifications', { query: { cursor } })
    if (typeof data?.cursor === 'number') cursor = data.cursor
    for (const item of data?.items || []) {
      pushNotification({
        title: item.title,
        body: item.body,
        level: item.level,
        source: `插件 ${item.plugin_id}`,
      })
    }
  } catch {
    // 后端未启动/接口不可用时静默：插件页自身会展示接口错误
  }
}

/**
 * 启动后端插件通知轮询（重复调用无副作用）。
 */
export function startNotificationPolling() {
  if (timer) return
  timer = setInterval(pollOnce, POLL_MS)
  pollOnce()
}
