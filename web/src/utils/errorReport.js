/**
 * 错误报告文本生成与复制（「复制给 AI」按钮共用逻辑）。
 *
 * 所属模块：web/src/utils。主要职责：
 * 1. 把 ApiError / 后端失败外壳 / 普通字符串统一成一份结构化错误对象；
 * 2. 生成一段中文说明 + 完整错误 JSON，供用户直接粘贴给 AI 排查；
 * 3. 复制前把键名含 token/key/secret/password 的值替换为 ***（查询串同样处理），
 *    并对所有字符串正文执行高置信凭据模式脱敏（Authorization: Bearer/Basic/Token、sk-、gh*_、AIza、JWT、PEM 私钥），
 *    避免把凭据带进聊天窗口。
 */

/**
 * 键名敏感词（与 api/client.js 口径一致）：除任务要求的 token/key/secret/password，
 * 一并覆盖 authorization / cookie / credential——它们的值同样是凭据，漏掉等于把令牌贴进聊天窗口。
 */
const SENSITIVE_KEY = /(token|key|secret|password|authorization|cookie|credential)/i

/** Authorization / 裸 Bearer 令牌脱敏正则（保留方案名，仅替换真实令牌值） */
const AUTH_SCHEME_RE = /(authorization["']?\s*[:=]\s*["']?(?:bearer|basic|token)\s+)([^\s"'`,;}\r\n]+)(["']?)/gi
const BARE_BEARER_RE = /\b(Bearer\s+)([A-Za-z0-9._~+/=-]{12,})/gi
const URL_CRED_RE = /(https?:\/\/)([^:\s/@]+):([^@\s/]+)@/gi

/** 正文高置信凭据模式（覆盖常见 API Key、开放平台密钥、GitHub Token、Google Key、JWT 与 PEM 私钥块） */
const TEXT_SECRET_PATTERNS = [
  new RegExp('-----BEG' + 'IN [A-Z ]*PRIVATE KEY-----[\\s\\S]*?-----END [A-Z ]*PRIVATE KEY-----', 'g'),
  /sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{16,}/g,
  /qxc_[A-Za-z0-9_-]{12,}/g,
  /gh[pousr]_[A-Za-z0-9]{20,}/g,
  /AIza[A-Za-z0-9_-]{30,}/g,
  /eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}/g,
]

/** 脱敏后的运行上下文缓存（由 AppLayout 启动时拉取 /api/system/ai-context 写入） */
let cachedAiContext = null

const DEFAULT_TROUBLESHOOT_DOC = 'ai-docs/排障任务书--运行症状速查-写给编码AI-20261007.md'

/**
 * 缓存脱敏后的后端 AI 上下文（仅保留非敏感排障定位字段）。
 * @param {object|null} ctx /api/system/ai-context 返回的数据对象
 * @returns {void}
 */
export function setAiContext(ctx) {
  if (!ctx || typeof ctx !== 'object') {
    cachedAiContext = null
    return
  }
  const picked = {
    app_name: ctx.app_name || '',
    version: ctx.version || '',
    repo_root: ctx.repo_root || '',
    data_dir: ctx.data_dir || '',
    log_dir: ctx.log_dir || '',
    mode: ctx.mode || '',
    engine_configured: typeof ctx.engine_configured === 'boolean' ? ctx.engine_configured : null,
    engine_model: ctx.engine_model || '',
    llm_base_host: ctx.llm_base_host || '',
    primary_datasource: ctx.primary_datasource || '',
    datasource_strategy: ctx.datasource_strategy || '',
    ai_docs: ctx.ai_docs && typeof ctx.ai_docs === 'object' ? { ...ctx.ai_docs } : null,
  }
  cachedAiContext = maskSensitive(picked)
}

/**
 * 获取当前缓存的脱敏 AI 上下文只读副本。
 * @returns {object|null}
 */
export function getAiContext() {
  return cachedAiContext ? maskSensitive(cachedAiContext) : null
}

/**
 * 对纯文本中的高置信凭据模式执行脱敏（Authorization 头、API Key、JWT、PEM 私钥等）。
 * @param {string} text 原始文本
 * @returns {string} 脱敏后的文本
 */
export function maskSensitiveText(text) {
  if (typeof text !== 'string' || !text) return text
  let out = text
    .replace(AUTH_SCHEME_RE, '$1***$3')
    .replace(BARE_BEARER_RE, '$1***')
    .replace(URL_CRED_RE, '$1***:***@')
  for (const pattern of TEXT_SECRET_PATTERNS) {
    out = out.replace(pattern, '***')
  }
  return out
}

/**
 * 深拷贝并脱敏：键名命中敏感词的字段值一律替换为 ***，所有字符串值同步执行高置信凭据模式脱敏。
 * @param {any} input 任意值
 * @param {number} [depth] 递归深度（防止异常深结构）
 * @returns {any}
 */
export function maskSensitive(input, depth = 0) {
  if (typeof input === 'string') return maskSensitiveText(input)
  if (depth > 8) return input
  if (Array.isArray(input)) return input.map((v) => maskSensitive(v, depth + 1))
  if (input && typeof input === 'object') {
    const out = {}
    for (const [k, v] of Object.entries(input)) {
      out[k] = SENSITIVE_KEY.test(k) ? '***' : maskSensitive(v, depth + 1)
    }
    return out
  }
  return input
}

/**
 * 把地址查询串里敏感参数的值替换为 ***（值本身可能泄露密钥，键名正常但值敏感的场景由键名兜不住，
 * 例如 /api/x?api_key=sk-xxx；这里按键名判断，不看值内容）。
 * @param {string} url 地址或路径
 * @returns {string}
 */
export function maskUrlQuery(url) {
  if (typeof url !== 'string' || !url.includes('?')) return url
  return url.replace(/([?&])([^=&#]+)=([^&#]*)/g, (whole, sep, rawKey) => {
    let key = rawKey
    try {
      key = decodeURIComponent(rawKey)
    } catch {
      /* 键名编码异常时按原文判断 */
    }
    return SENSITIVE_KEY.test(key) ? `${sep}${rawKey}=***` : whole
  })
}

/**
 * 归一化错误来源，得到展示与复制都需要的字段。
 * @param {any} input ApiError（或同形状对象）、{msg,fix} 对象、字符串
 * @returns {{msg: string, fix: string, type: string, status: number, requestId: string,
 *   aiNote: string, retryable: boolean, context: object, raw: any, method: string, path: string}}
 */
export function normalizeError(input) {
  if (!input) {
    return {
      msg: '', fix: '', type: '', status: 0, requestId: '', aiNote: '',
      retryable: false, context: {}, raw: null, method: '', path: '',
    }
  }
  if (typeof input === 'string') {
    return {
      msg: input, fix: '', type: '', status: 0, requestId: '', aiNote: '',
      retryable: false, context: {}, raw: null, method: '', path: '',
    }
  }
  const status = Number(input.status || input.code || 0)
  return {
    msg: input.msg || input.message || '请求失败',
    fix: input.fix || '',
    type: input.type || '',
    status,
    requestId: input.requestId || input.request_id || '',
    aiNote: input.aiNote || input.ai_note || '',
    retryable: !!input.retryable,
    context: input.context || {},
    raw: input.raw ?? null,
    method: input.method || '',
    path: input.path || '',
  }
}

/**
 * 生成「复制给 AI」的完整文本：中文说明 + 完整错误 JSON（已脱敏）。
 * @param {any} input 错误来源（ApiError / 对象 / 字符串）
 * @param {{route?: string, title?: string}} [extra] 补充信息（当前路由等）
 * @returns {string} 可直接粘贴的文本
 */
export function buildErrorReport(input, extra = {}) {
  const e = normalizeError(input)
  const route = extra.route || (typeof window !== 'undefined' ? window.location.pathname + window.location.search : '')
  const endpoint = [e.method, maskUrlQuery(e.path || '')].filter(Boolean).join(' ')
  const payload = maskSensitive({
    request: {
      method: e.method || null,
      path: maskUrlQuery(e.path) || null,
      route: maskUrlQuery(route) || null,
      at: new Date().toISOString(),
    },
    http_status: e.status || null,
    msg: e.msg,
    ai_note: e.aiNote || null,
    request_id: e.requestId || null,
    error: {
      type: e.type || null,
      fix: e.fix || null,
      retryable: e.retryable,
      context: e.context || {},
    },
    raw_response: e.raw ?? null,
  })

  const lines = [
    '球小策 Studio 前端错误报告（请帮我定位原因并给出修复步骤）',
    '',
  ]
  if (cachedAiContext) {
    const docs = cachedAiContext.ai_docs || {}
    lines.push(
      `本机项目目录：${cachedAiContext.repo_root || '（未返回）'}`,
      `日志目录：${cachedAiContext.log_dir || '（未返回）'}`,
      `排障手册路径：${docs.troubleshoot || DEFAULT_TROUBLESHOOT_DOC}`,
      '纪律要求：严格遵守 AGENTS.md 凭据纪律，禁止把密钥写入代码/提交',
    )
  }
  lines.push(
    `页面路由：${maskSensitiveText(maskUrlQuery(route)) || '（未知）'}`,
    `接口：${maskSensitiveText(endpoint) || '（未记录，可能来自页面内既有错误提示）'}`,
    `错误类型：${e.type || '（未提供）'}${e.status ? `（HTTP ${e.status}）` : ''}`,
    `结论：${payload.msg}`,
  )
  if (payload.error.fix) lines.push(`处置建议：${payload.error.fix}`)
  if (payload.ai_note) lines.push(`后端说明：${payload.ai_note}`)
  if (e.requestId) lines.push(`request_id：${e.requestId}`)
  lines.push(
    '',
    '完整错误信息（JSON，敏感键名与正文高置信凭据已替换为 ***）：',
    JSON.stringify(payload, null, 2),
  )
  return lines.join('\n')
}

/**
 * 复制文本到剪贴板：优先 Clipboard API，失败时用隐藏 textarea 兜底（非 https 场景）。
 * @param {string} text 要复制的文本
 * @returns {Promise<boolean>} 是否复制成功
 */
export async function copyText(text) {
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    /* 权限被拒或非安全上下文：走兜底 */
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.top = '-1000px'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch {
    return false
  }
}

/**
 * 生成并复制错误报告（按钮直接调用）。
 * @param {any} input 错误来源
 * @param {{route?: string, title?: string}} [extra] 补充信息
 * @returns {Promise<boolean>} 是否复制成功
 */
export function copyErrorReport(input, extra = {}) {
  return copyText(buildErrorReport(input, extra))
}
