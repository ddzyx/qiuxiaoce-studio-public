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

/** 合法插件 ID 正则（小写字母、数字与单连字符分段） */
const PLUGIN_ID_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/

/**
 * 把插件内相对路径规范成以 / 开头的安全路径，并在返回前剥离 #fragment。
 *
 * 严格拒绝包含 `..` 路径段、反斜杠 `\` 或 URL 编码 `%2e`/`%5c`（含多重编码）的路径，
 * 防止绕过 `/api/plugins/<pluginId>/x` 前缀访问宿主或其他插件接口，
 * 同时剥离 `#fragment` 避免后续拼接查询参数时被浏览器截断到锚点之后。
 *
 * @param {string} path 插件内路径，如 'hello' 或 '/hello'
 * @returns {string} 形如 '/hello'
 */
export function normalizePath(path) {
  const text = String(path ?? '').trim()
  if (!text) return '/'
  const withoutHash = text.split('#')[0].trim()
  if (!withoutHash) return '/'
  const pathPart = withoutHash.split('?')[0]
  if (pathPart.includes('\\') || /%2e/i.test(pathPart) || /%5c/i.test(pathPart)) {
    throw new Error(`插件接口路径包含非法字符（反斜杠或编码点号），已拒绝：${path}`)
  }
  if (pathPart.split('/').some((seg) => seg === '..')) {
    throw new Error(`插件接口路径禁止包含上级目录穿越段（..），已拒绝：${path}`)
  }
  // 二次解码兜底，拦截 %252e%252e 等多重编码穿越
  let decoded = pathPart
  for (let i = 0; i < 2; i += 1) {
    try {
      const next = decodeURIComponent(decoded)
      if (next === decoded) break
      decoded = next
    } catch {
      throw new Error(`插件接口路径包含非法 URL 编码，已拒绝：${path}`)
    }
    if (decoded.includes('\\') || decoded.split('/').some((seg) => seg === '..')) {
      throw new Error(`插件接口路径解码后包含非法穿越段，已拒绝：${path}`)
    }
  }
  const normalizedSub = withoutHash.replace(/^\/+/, '')
  return '/' + normalizedSub
}

/**
 * 造一个属于某个插件的接口客户端（校验 pluginId 格式合法性）。
 * @param {string} pluginId 插件 id
 * @returns {{get: Function, post: Function, put: Function, del: Function}} 返回已解包的 data，失败抛 ApiError
 */
export function createPluginApi(pluginId) {
  const id = String(pluginId ?? '').trim()
  if (!PLUGIN_ID_RE.test(id)) {
    throw new Error(`插件 ID 非法（须匹配 ^[a-z0-9]+(?:-[a-z0-9]+)*$）：${pluginId}`)
  }
  const base = `${PLUGIN_API_PREFIX}/${id}/x`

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
