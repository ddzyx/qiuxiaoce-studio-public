/**
 * L3 插件前端宿主的接口客户端（window.QXC.api）
 *
 * 所属：web/src/plugin-host。
 * 职责：把插件里的 `/hello` 这种相对路径拼成 `/api/plugins/<插件 id>/x/hello`，
 * 复用宿主唯一的请求入口 `api/client.js`（自动解包统一外壳、失败抛 ApiError）。
 *
 * 为什么插件不自己拼 URL、不自己解析响应体：
 * 1. 前缀变了（插件自定义端点的保留前缀是 `x/`）插件不该跟着改；
 * 2. 失败外壳里的 error.type / fix 是给用户与 AI 直接照做的信息，
 *    插件重写一遍解析只会丢字段。
 */
import api from '../api/client'

/** 插件自定义端点的对外前缀（与服务端 app/routers/plugin_host.py 定版一致） */
export const PLUGIN_API_PREFIX = '/api/plugins'

/**
 * 把插件内相对路径规范成以 / 开头的路径。
 * @param {string} path 插件内路径，如 'hello' 或 '/hello'
 * @returns {string} 形如 '/hello'
 */
function normalizePath(path) {
  const text = String(path ?? '').trim()
  if (!text) return '/'
  return '/' + text.replace(/^\/+/, '')
}

/**
 * 造一个属于某个插件的接口客户端。
 * @param {string} pluginId 插件 id
 * @returns {{get: Function, post: Function, put: Function, del: Function}} 返回已解包的 data，失败抛 ApiError
 */
export function createPluginApi(pluginId) {
  const base = `${PLUGIN_API_PREFIX}/${pluginId}/x`

  /**
   * 发请求。
   * @param {'GET'|'POST'|'PUT'|'DELETE'} method 方法
   * @param {string} path 插件内路径
   * @param {any} [body] 请求体
   * @param {object} [query] 查询参数
   * @returns {Promise<any>} 外壳里的 data
   */
  function send(method, path, body, query) {
    const url = base + normalizePath(path)
    if (method === 'GET') return api.get(url, query ? { query } : undefined)
    if (method === 'PUT') return api.put(url, body ?? null)
    if (method === 'DELETE') return api.del(url)
    return api.post(url, body ?? null)
  }

  return {
    get: (path, params) => send('GET', path, undefined, params),
    post: (path, body) => send('POST', path, body),
    put: (path, body) => send('PUT', path, body),
    del: (path) => send('DELETE', path),
  }
}
