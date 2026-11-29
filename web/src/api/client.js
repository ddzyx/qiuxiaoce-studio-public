/**
 * 球小策 Studio 前端唯一 HTTP 入口（api/client.js）。
 *
 * 所属模块：web/src/api。主要职责：
 * 1. 统一发请求、自动 JSON、按后端统一外壳解包，默认只把 `data` 交给调用方；
 * 2. 失败一律抛 ApiError（携带 status / type / msg / fix / aiNote / retryable / requestId / context / raw），
 *    页面只需渲染 ErrorNotice，不再各自解析 `{"detail": ...}`；
 * 3. 网络不通（后端未启动、代理拒绝）与「代理返回非 JSON 外壳」都归为 NETWORK_ERROR，
 *    msg 与 fix 直说「确认后端 http://127.0.0.1:8620 已启动」。
 *
 * 契约（server/app/contract）：成功 {code, msg, data, ai_note, request_id}；
 * 失败 {code, msg, data:null, ai_note, error:{type, fix, retryable, context}, request_id}。
 * 注意：SSE 流与文件下载不套外壳，不经过本模块的解包路径（见 utils/sse.js 与 api.raw）。
 */

/** 本机后端地址（开发/桌面形态），写进网络错误提示里，便于用户直接照做 */
const BACKEND_HINT = 'http://127.0.0.1:8620'

// ---------------------------------------------------------------------------
// 部署基址（子路径部署）
// ---------------------------------------------------------------------------
/**
 * Vite 的 BASE_URL：根路径部署为 '/'，子路径部署（公网只读演示实例 /demo/）为 '/demo/'。
 * 页面里的接口调用一律写 '/api/...'，由 apiUrl() 补上前缀落成 '/demo/api/...'；
 * 线上由 nginx 把 /demo/ 去掉前缀反代到后端（见 cloud/deploy/studio.qiuxiaoce.com.conf.example），
 * 因此后端路由本身不带子路径，接口文档里的路径也仍是 /api/...。
 */
const APP_BASE = (import.meta.env.BASE_URL || '/')
const BASE_PREFIX = APP_BASE.replace(/\/+$/, '')

/**
 * 给接口路径补上部署前缀（绝对 URL 与非 / 开头路径原样返回）。
 * @param {string} path 接口路径，如 '/api/sessions'
 * @returns {string} 实际请求地址，如 '/demo/api/sessions'
 */
export function apiUrl(path) {
  if (!BASE_PREFIX) return path
  if (!path || typeof path !== 'string') return path
  if (!path.startsWith('/') || path.startsWith('//')) return path
  return BASE_PREFIX + path
}

// ---------------------------------------------------------------------------
// 运行模式（只读状态兜底拦截）
// ---------------------------------------------------------------------------
/**
 * 运行模式状态：由 stores/app.js 在启动时读 GET /api/system/mode 后写入。
 * 若后端声明 readonly=true，前端提前拦截写方法，避免无效往返。
 */
const runtimeMode = {
  mode: 'normal',
  readonly: false,
  downloadUrl: '',
  repoUrl: '',
}

/**
 * 写入当前运行模式（启动时调用一次；失败保持默认的完整模式）。
 * @param {{mode?: string, readonly?: boolean, downloadUrl?: string, repoUrl?: string}} info 模式信息
 * @returns {void}
 */
export function setRuntimeMode(info = {}) {
  runtimeMode.mode = String(info.mode || 'normal')
  runtimeMode.readonly = !!info.readonly
  runtimeMode.downloadUrl = String(info.downloadUrl || '')
  runtimeMode.repoUrl = String(info.repoUrl || '')
}

/**
 * 读取当前运行模式（只读副本，避免调用方改到内部状态）。
 * @returns {{mode: string, readonly: boolean, downloadUrl: string, repoUrl: string}}
 */
export function getRuntimeMode() {
  return { ...runtimeMode }
}

/** 是否是只读状态。 */
export function isReadonly() {
  return runtimeMode.readonly
}

/**
 * 构造「只读状态拒绝写操作」错误。
 * @param {string} method 请求方法
 * @param {string} path 请求路径
 * @returns {ApiError}
 */
function readonlyError(method, path) {
  return new ApiError({
    status: 403,
    type: 'READONLY_MODE',
    msg: '当前实例处于只读状态，写操作已禁用。',
    fix: '请确认后端以正常可写模式运行后重试。',
    aiNote: '后端 /api/system/mode 返回 readonly=true 时前端提前拦截写请求。',
    retryable: false,
    method,
    path,
  })
}

/**
 * 只读状态下拦住写方法（在发请求之前就失败，避免无谓的网络往返）。
 * @param {string} method 请求方法
 * @param {string} path 请求路径
 * @returns {void}
 * @throws {ApiError} 只读状态下的写方法
 */
export function assertWritable(method, path) {
  const upper = String(method || 'GET').toUpperCase()
  if (runtimeMode.readonly && !['GET', 'HEAD', 'OPTIONS'].includes(upper)) {
    throw readonlyError(upper, path)
  }
}

/**
 * 统一接口错误。继承 Error 以便 `throw` 与 `e.message` 照常可用，
 * 额外承载后端失败外壳的全部字段，供 ErrorNotice 展示与「复制给 AI」。
 */
export class ApiError extends Error {
  /**
   * @param {object} info 错误信息
   * @param {number} [info.status] HTTP 状态码（0 表示请求未拿到响应）
   * @param {string} [info.type] 稳定机器码（如 NETWORK_ERROR、PAIR_REQUIRED）
   * @param {string} [info.msg] 中文结论（直接给用户看）
   * @param {string} [info.fix] 可直接执行的处置动作
   * @param {string} [info.aiNote] 给 AI 的说明（为什么发生、何时会空）
   * @param {boolean} [info.retryable] 是否值得重试
   * @param {string} [info.requestId] 后端 request_id，便于对日志
   * @param {object} [info.context] 后端 error.context（不含凭据）
   * @param {any} [info.raw] 完整响应体（非 JSON 时为 {text}）
   * @param {string} [info.method] 请求方法
   * @param {string} [info.path] 请求路径（不含域名）
   */
  constructor({
    status = 0,
    type = 'UNKNOWN',
    msg = '',
    fix = '',
    aiNote = '',
    retryable = false,
    requestId = '',
    context = {},
    raw = null,
    method = '',
    path = '',
  } = {}) {
    super(msg || '请求失败')
    this.name = 'ApiError'
    this.status = status
    this.type = type
    this.msg = msg || '请求失败'
    this.fix = fix
    this.aiNote = aiNote
    this.retryable = !!retryable
    this.requestId = requestId
    this.context = context && typeof context === 'object' ? context : {}
    this.raw = raw
    this.method = method
    this.path = path
  }
}

/**
 * 构造网络不可达错误（请求根本没拿到响应，或代理层返回了非外壳的 5xx）。
 * @param {string} method 请求方法
 * @param {string} path 请求路径
 * @param {any} [cause] 底层异常（只保留一行原因，不整段透传）
 * @returns {ApiError}
 */
export function networkError(method, path, cause) {
  const reason = cause?.message ? String(cause.message).slice(0, 200) : '请求未拿到响应'
  return new ApiError({
    status: 0,
    type: 'NETWORK_ERROR',
    msg: `无法连接本机后端服务（${BACKEND_HINT}）：网络请求未完成，页面数据无法加载。`,
    fix:
      `确认后端已在 ${BACKEND_HINT} 启动：在 server 目录执行 source .venv/bin/activate && python singleton.py；` +
      '启动后浏览器打开该地址能返回 JSON 即正常。前端开发服务器还需要把 /api 代理到该地址（web/vite.config.js 的 proxy）。',
    aiNote:
      '典型原因是后端进程未启动、端口被占用或改到了别的端口，也可能是反向代理把 /api 转发到了不存在的服务。' +
      '这不是前端渲染问题，无需排查页面代码。',
    retryable: true,
    raw: { cause: reason, method, path },
    method,
    path,
  })
}

/**
 * 把响应体读成 JSON 或原始文本（非 JSON 时保留文本以便诊断）。
 * @param {Response} resp fetch 响应
 * @returns {Promise<{json: any, text: string}>} json 为 undefined 表示不是 JSON
 */
async function readBody(resp) {
  let text = ''
  try {
    text = await resp.text()
  } catch {
    text = ''
  }
  if (!text) return { json: null, text: '' }
  try {
    return { json: JSON.parse(text), text }
  } catch {
    return { json: undefined, text }
  }
}

/** 判断响应体是否统一外壳：必须同时含 code 与 data 两个字段。 */
function isEnvelope(body) {
  return !!body && typeof body === 'object' && !Array.isArray(body) && 'code' in body && 'data' in body
}

/**
 * 构造「响应体不是统一外壳」的错误。
 * @param {number} status HTTP 状态码
 * @param {any} raw 原始响应体（非 JSON 时为 {status, text}）
 * @param {string} method 请求方法
 * @param {string} path 请求路径
 * @returns {ApiError}
 */
function badEnvelopeError(status, raw, method, path) {
  return new ApiError({
    status,
    type: 'BAD_RESPONSE',
    msg: `接口返回了非预期内容（HTTP ${status}），无法按统一外壳解析。`,
    fix:
      '确认后端已升级到统一外壳契约（server/app/contract）：接口应返回 ' +
      '{code, msg, data, ai_note, request_id}。若这是旧版后端，请同步更新后端或改用对应版本前端。',
    aiNote: '响应体不含 code/data 字段，说明该接口没有走 QxcRoute 外壳（或返回的是 HTML/纯文本错误页）。',
    retryable: false,
    raw,
    method,
    path,
  })
}

/**
 * 由失败响应构造 ApiError（供本模块与 sse.js 共用）。
 * @param {Response} resp 响应
 * @param {{method?: string, path?: string}} [meta] 请求方法与路径
 * @returns {Promise<ApiError>}
 */
export async function errorFromResponse(resp, meta = {}) {
  const method = meta.method || ''
  const path = meta.path || ''
  const status = resp.status
  const { json, text } = await readBody(resp)
  // 非外壳的 5xx（后端未启动时 vite/nginx 代理返回 500/502 空体或 HTML 错误页）：
  // 说明请求没走到统一外壳中间件，按「后端不可达」如实报告，而不是让用户猜「接口坏在契约上」
  if (status >= 500 && !isEnvelope(json)) {
    const err = networkError(method, path, new Error(`HTTP ${status}`))
    err.msg = `无法连接本机后端服务（${BACKEND_HINT}）：请求经代理返回 HTTP ${status}，响应不是统一外壳 JSON。`
    err.raw = { status, text: (text || '').slice(0, 2000) }
    return err
  }
  if (!isEnvelope(json)) {
    return badEnvelopeError(status, json === undefined ? { status, text: (text || '').slice(0, 2000) } : json, method, path)
  }
  const err = json.error || {}
  return new ApiError({
    status,
    type: err.type || 'UNKNOWN_ERROR',
    msg: json.msg || `请求失败（HTTP ${status}）`,
    fix: err.fix || '按 msg 修正请求内容后重发；不要原样重试。',
    aiNote: json.ai_note || '',
    retryable: !!err.retryable,
    requestId: json.request_id || '',
    context: err.context || {},
    raw: json,
    method,
    path,
  })
}

/** 把 query 对象拼到地址上（值为 undefined/null/'' 的键跳过）。 */
function withQuery(url, query) {
  if (!query) return url
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue
    qs.set(k, String(v))
  }
  const s = qs.toString()
  if (!s) return url
  return url + (url.includes('?') ? '&' : '?') + s
}

/**
 * 发请求并返回完整外壳（成功）或抛 ApiError（失败）。
 * @param {string} method HTTP 方法
 * @param {string} url 接口路径（可为相对路径，如 /api/system/metrics）
 * @param {object} [opts] 选项：body（对象/数组自动 JSON 化，FormData 原样）、headers、signal、query
 * @returns {Promise<{code: number, msg: string, data: any, ai_note: string, request_id: string}>}
 */
async function send(method, url, opts = {}) {
  const { body, headers = {}, signal, query } = opts
  const path = apiUrl(withQuery(url, query))
  assertWritable(method, path)
  const init = { method, headers: { Accept: 'application/json', ...headers }, signal }
  // 传字符串视为已序列化好的 JSON；FormData 交给浏览器自己带 boundary
  if (body instanceof FormData) {
    init.body = body
  } else if (body !== undefined && body !== null) {
    init.headers['Content-Type'] = 'application/json'
    init.body = typeof body === 'string' ? body : JSON.stringify(body)
  }

  let resp
  try {
    resp = await fetch(path, init)
  } catch (e) {
    // 用户主动中止（停止按钮）必须原样抛出，不能被翻译成网络错误
    if (e?.name === 'AbortError') throw e
    throw networkError(method, path, e)
  }
  if (!resp.ok) throw await errorFromResponse(resp, { method, path })

  const { json } = await readBody(resp)
  if (json === null) {
    throw new ApiError({
      status: resp.status,
      type: 'BAD_RESPONSE',
      msg: `接口返回空响应体（HTTP ${resp.status}），无法按统一外壳解析。`,
      fix:
        '删除类接口按契约应返回 200 + data:null。若这是刚改契约的接口，请后端确认已套外壳；' +
        '前端无需为此增加兼容分支。',
      aiNote: '响应体为空，说明端点直接返回了空 200（旧 204 语义尚未改造）。',
      retryable: false,
      raw: { status: resp.status, text: '' },
      method,
      path,
    })
  }
  if (!isEnvelope(json)) {
    throw badEnvelopeError(resp.status, json, method, path)
  }
  if (json.code >= 400) {
    // 契约要求 HTTP 状态与 code 一致；这里兜住不一致的后端，同样按失败处理
    const err = json.error || {}
    throw new ApiError({
      status: resp.status,
      type: err.type || 'UNKNOWN_ERROR',
      msg: json.msg || `请求失败（code=${json.code}）`,
      fix: err.fix || '按 msg 修正请求内容后重发。',
      aiNote: json.ai_note || '',
      retryable: !!err.retryable,
      requestId: json.request_id || '',
      context: err.context || {},
      raw: json,
      method,
      path,
    })
  }
  return json
}

/** 解包：成功时返回外壳里的 data。 */
async function data(method, url, opts) {
  const env = await send(method, url, opts)
  return env.data
}

/**
 * 非 JSON 直通：返回 Response 本体。仅用于壁纸/图片探测等「下载类」场景，
 * 不解析外壳（这些端点按契约不套壳）。网络不可达仍抛 ApiError。
 * @param {string} url 地址
 * @param {object} [opts] 透传给 fetch 的选项
 * @returns {Promise<Response>}
 */
async function raw(url, opts = {}) {
  const target = apiUrl(url)
  assertWritable(opts.method || 'GET', target)
  try {
    const resp = await fetch(target, opts)
    return resp
  } catch (e) {
    if (e?.name === 'AbortError') throw e
    throw networkError(opts.method || 'GET', target, e)
  }
}

/** 对外的唯一入口。 */
export const api = {
  /** 返回完整外壳（需要 msg / ai_note / request_id 时用） */
  request: (method, url, opts) => send(String(method || 'GET').toUpperCase(), url, opts),
  /** GET，返回 data */
  get: (url, opts) => data('GET', url, opts),
  /** POST，返回 data */
  post: (url, body, opts) => data('POST', url, { ...opts, body }),
  /** PUT，返回 data */
  put: (url, body, opts) => data('PUT', url, { ...opts, body }),
  /** PATCH，返回 data */
  patch: (url, body, opts) => data('PATCH', url, { ...opts, body }),
  /** DELETE，返回 data（契约：200 + data:null） */
  del: (url, opts) => data('DELETE', url, opts),
  /** 表单上传（multipart/form-data），返回 data */
  upload: (url, formData, opts) => data('POST', url, { ...opts, body: formData }),
  /** 非 JSON 直通（图片/文件探测），返回 Response */
  raw,
}

export default api
