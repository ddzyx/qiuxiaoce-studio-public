/**
 * 模型「联网参数」编辑与智能匹配辅助（web/src/utils）。
 *
 * 所属模块：web/src/utils。主要职责：给「系统设置 → 模型与外观」、模型切换弹窗与新手向导
 * 提供统一的模型家族联网参数模板、按模型自动推荐、跨模型错配实时校验与 JSON 解析。
 *
 * 为什么需要：每个大模型/网关的联网搜索写法各不相同（DeepSeek 用 deepseek_web_search、
 * 智谱用 web_search、通义用 enable_search、Gemini 用 google_search、Kimi K2 用 $web_search、
 * Grok 用 search_parameters……），必须按所选厂商/模型精确匹配，绝不能把某家参数当通用默认值。
 */

/**
 * 联网参数中性默认值（空对象 `{}`；具体默认值按所选厂商或模型家族动态匹配）。
 */
export const DEFAULT_EXTRA_BODY = {}

/** 默认值的可编辑文本。 */
export const DEFAULT_EXTRA_BODY_TEXT = '{}'

/**
 * 常用厂商/模型一键联网参数模板（与后端 llm_presets.WEB_SEARCH_TEMPLATES 对齐）。
 * 当 /api/settings/llm/presets 暂不可达时作前端兜底。
 */
export const WEB_SEARCH_TEMPLATES = [
  {
    id: 'deepseek',
    label: 'DeepSeek 官方搜索',
    badge: '官方内置',
    hint: '仅适用于 DeepSeek 系列：通过 tools 传入 deepseek_web_search，模型按需主动检索实时情报。',
    extra_body: { tools: [{ type: 'deepseek_web_search', name: 'deepseek_web_search' }] },
  },
  {
    id: 'zhipu',
    label: '智谱联网搜索',
    badge: '官方内置',
    hint: '适用于智谱 GLM 系列：通过 web_search 工具开启服务端联网检索（search_pro 增强检索可能产生少量搜索计费）。',
    extra_body: { tools: [{ type: 'web_search', web_search: { enable: true, search_engine: 'search_pro', search_result: true } }] },
  },
  {
    id: 'dashscope',
    label: '阿里云百炼联网',
    badge: '官方内置',
    hint: '适用于通义千问（Qwen）兼容模式：通过 enable_search: true 开启服务端实时检索。',
    extra_body: { enable_search: true },
  },
  {
    id: 'gemini',
    label: 'Gemini 专用搜索',
    badge: 'Google 专用',
    hint: '仅适用于 Gemini 系列模型！传入 google_search 工具启用联网；切勿用于 Kimi、DeepSeek、Grok、GPT 等非 Gemini 模型。',
    extra_body: { tools: [{ google_search: {} }] },
  },
  {
    id: 'kimi',
    label: 'Kimi 按量内置搜索',
    badge: 'Moonshot 按量',
    hint: '仅适用于月之暗面按量开放平台（api.moonshot.cn/v1）；Kimi Coding 套餐（api.kimi.com/coding/v1）在 /v1/chat/completions 不支持 $web_search，请改选留空 {}。',
    extra_body: { tools: [{ type: 'builtin_function', function: { name: '$web_search' } }] },
  },
  {
    id: 'grok',
    label: 'Grok / xAI 搜索',
    badge: 'xAI 专用',
    hint: '适用于 xAI Grok Chat Completions 接口：通过 search_parameters 开启实时搜索（第三方反代若不支持可改选留空 {}）。',
    extra_body: { search_parameters: { mode: 'on' } },
  },
  {
    id: 'openrouter',
    label: 'OpenRouter 联网',
    badge: '聚合路由',
    hint: 'OpenRouter 传入 plugins:[{id:"web"}]（或直接在模型标识末尾加 :online）开启全网搜索。',
    extra_body: { plugins: [{ id: 'web' }] },
  },
  {
    id: 'openai_search',
    label: 'OpenAI 原生搜索',
    badge: '原生兼容',
    hint: 'OpenAI /chat/completions 搜索参数（需选用带 search 的模型或支持该字段的兼容网关）。',
    extra_body: { web_search_options: {} },
  },
  {
    id: 'gateway_managed',
    label: '网关内置 / 留空 {}',
    badge: 'Bot / 自管',
    hint: '适用于豆包智能体（bot-xxx）、已由代理服务端自动联网、或会拒绝非标准联网字段的模型（如 Kimi K3.1 反代 / Claude / 普通 GPT）。',
    extra_body: {},
  },
]

/**
 * 把任意 extra_body 对象或对象字符串整理成缩进 2 格的 JSON 文本。
 * 非对象/空值安全回退为 `{}`，不抛出异常。
 */
export function formatExtraBody(value) {
  if (value == null) return '{}'
  if (typeof value === 'string') {
    return value
  }
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return '{}'
  }
}

/**
 * 解析表单里的附加参数文本，返回 `{ ok, value, error }`。
 * 空字符串视作 `{}`，JSON 合法但不是对象时给出中文错误。
 */
export function parseExtraBody(raw) {
  const s = String(raw || '').trim()
  if (!s) return { ok: true, value: {}, error: '' }
  try {
    const obj = JSON.parse(s)
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
      return { ok: false, value: null, error: '附加参数必须是 JSON 对象（形如 { ... }），不能是数组、字符串或数字' }
    }
    return { ok: true, value: obj, error: '' }
  } catch (e) {
    return { ok: false, value: null, error: `附加参数 JSON 格式有误：${e?.message || e}` }
  }
}

/**
 * 判断当前 extraBody 文本是否为空对象 `{}` 或命中任意内置一键模板。
 * 只有命中已知模板时切换模型才自动覆写，手写私有 JSON 不被覆盖。
 */
export function isKnownTemplateExtraBody(extraText, templates = WEB_SEARCH_TEMPLATES) {
  const parsed = parseExtraBody(typeof extraText === 'string' ? extraText : formatExtraBody(extraText || {}))
  if (!parsed.ok) return false
  const obj = parsed.value || {}
  if (Object.keys(obj).length === 0) return true
  const raw = JSON.stringify(obj)
  const list = Array.isArray(templates) && templates.length ? templates : WEB_SEARCH_TEMPLATES
  return list.some((t) => JSON.stringify(t.extra_body || {}) === raw)
}

const PRESET_HOST_ALIASES = {
  'api.kimi.com': 'kimi',
  'api.kimi.ai': 'kimi',
  'api.moonshot.cn': 'kimi',
  'api.moonshot.ai': 'kimi',
  'coding.dashscope.aliyuncs.com': 'dashscope',
  'coding-intl.dashscope.aliyuncs.com': 'dashscope',
  'dashscope.aliyuncs.com': 'dashscope',
  'open.bigmodel.cn': 'zhipu',
  'ark.cn-beijing.volces.com': 'volcengine',
}

/**
 * 按网关 URL 匹配预设 ID（兼容各厂商 Coding 套餐域名与按量域名）。
 */
export function matchPresetIdByUrl(presets, baseUrl, defaultPresetId = 'deepseek') {
  const raw = String(baseUrl || '').trim().replace(/\/+$/, '').toLowerCase()
  if (!raw) return defaultPresetId || 'deepseek'
  const list = Array.isArray(presets) ? presets : []
  try {
    const host = new URL(raw).host.toLowerCase()
    const alias = PRESET_HOST_ALIASES[host]
    if (alias && list.some((p) => p.id === alias)) return alias
  } catch {
    // 忽略非标准 URL，走精确匹配回退
  }
  const hit = list.find((p) => p.id !== 'custom' && String(p.base_url || '').trim().replace(/\/+$/, '').toLowerCase() === raw)
  return hit ? hit.id : 'custom'
}

/**
 * 按当前预设 ID 与模型名称推导最匹配的联网参数模板。
 * @param {{presetId?: string, model?: string, templates?: Array<object>}} opts
 * @returns {{template: object|null, reason: string}}
 */
export function recommendWebSearchTemplate(opts = {}) {
  const templates = Array.isArray(opts.templates) && opts.templates.length
    ? opts.templates
    : WEB_SEARCH_TEMPLATES
  const byId = (id) => templates.find((t) => t.id === id) || null
  const p = String(opts.presetId || '').trim().toLowerCase()
  const m = String(opts.model || '').trim().toLowerCase()

  if (p === 'deepseek') return { template: byId('deepseek'), reason: 'DeepSeek 官方接口需传 deepseek_web_search 工具' }
  if (p === 'zhipu') return { template: byId('zhipu'), reason: '智谱开放平台需传 web_search 工具' }
  if (p === 'kimi') return { template: byId('gateway_managed'), reason: 'Kimi Coding 套餐接口（/coding/v1）不支持 $web_search，附加参数留空 {}' }
  if (p === 'dashscope') return { template: byId('dashscope'), reason: '阿里云百炼兼容模式使用 enable_search: true' }
  if (p === 'volcengine') return { template: byId('gateway_managed'), reason: '豆包须使用开启联网的 Bot 应用（bot-xxx），附加参数保持 {}' }
  if (p === 'siliconflow' || p === 'ollama') return { template: null, reason: '' }

  if (m.includes('gemini')) return { template: byId('gemini'), reason: 'Gemini 系列使用 google_search' }
  if (m.includes('deepseek')) return { template: byId('deepseek'), reason: 'DeepSeek 系列使用 deepseek_web_search' }
  if (m.includes('glm') || m.includes('chatglm')) return { template: byId('zhipu'), reason: 'GLM 系列使用 web_search 工具' }
  if (m.includes('qwen')) return { template: byId('dashscope'), reason: '通义千问兼容模式使用 enable_search: true' }
  if (m.includes('grok')) return { template: byId('grok'), reason: 'Grok / xAI 使用 search_parameters: {"mode":"on"}' }
  if (m.includes('kimi-k2') || m.includes('moonshot-v1')) {
    return { template: byId('kimi'), reason: 'Kimi K2 兼容接口使用 $web_search 内置函数' }
  }
  if (m.includes('kimi-k3') || m.includes('kimi')) {
    return { template: byId('gateway_managed'), reason: 'Kimi K3/K3.1 不接受 google_search 或旧版 $web_search，参数应留空 {}' }
  }
  if (m.endsWith(':online')) {
    return { template: byId('gateway_managed'), reason: '带 :online 后缀的模型由路由自动联网，附加参数留空 {}' }
  }
  if (m.includes('search') && (m.includes('gpt') || m.includes('o3') || m.includes('o4') || m.includes('openai'))) {
    return { template: byId('openai_search'), reason: 'OpenAI 搜索模型使用 web_search_options' }
  }
  return { template: byId('gateway_managed'), reason: '当前模型无统一扩展字段或由服务端托管，默认留空 {}' }
}

/**
 * 实时检查当前厂商预设、模型标识、联网开关与 JSON 参数是否匹配，返回页面提示。
 * @param {{presetId?: string, webSearchSupport?: string, model?: string, webSearchEnabled?: boolean, extraBodyText?: string}} opts
 * @returns {{level: 'error'|'warn'|'info'|'', text: string}}
 */
export function detectWebSearchWarning(opts = {}) {
  const presetId = String(opts.presetId || '').trim().toLowerCase()
  const support = String(opts.webSearchSupport || '').trim().toLowerCase()
  const rawModel = String(opts.model || '').trim()
  const model = rawModel.toLowerCase()
  const enabled = Boolean(opts.webSearchEnabled)
  const extraText = typeof opts.extraBodyText === 'string'
    ? opts.extraBodyText
    : formatExtraBody(opts.extraBodyText || {})

  if (support === 'none' || presetId === 'ollama' || presetId === 'siliconflow') {
    return {
      level: 'warn',
      text: '该厂商/本地模型无官方实时联网搜索能力，无法核实临场伤停与最新新闻；正式赛前推演建议改用 DeepSeek、智谱、百炼或支持联网的网关。',
    }
  }
  if (!enabled) {
    return {
      level: 'warn',
      text: '当前已关闭「联网搜索」：AI 将无法主动联网核实临场伤停、阵容与赛前新闻，仅依赖本地已挂载数据包与旧知识；赛前分析强烈建议开启！',
    }
  }
  const parsed = parseExtraBody(extraText)
  if (!parsed.ok) {
    return { level: 'error', text: parsed.error }
  }
  const obj = parsed.value || {}
  const serialized = JSON.stringify(obj)
  const keys = Object.keys(obj)

  if (presetId === 'volcengine' && !model.startsWith('bot-') && keys.length === 0) {
    return {
      level: 'warn',
      text: '火山方舟普通模型标识默认不会自动联网：请在方舟控制台创建开启「联网内容插件」的 Bot 应用，并把模型标识填为 bot-xxx（否则本轮不会触发检索）。',
    }
  }
  if (presetId === 'deepseek' && !serialized.includes('deepseek_web_search')) {
    return {
      level: 'warn',
      text: '当前为 DeepSeek 官方网关，但附加参数未包含 deepseek_web_search 工具；建议点击下方按钮一键填入「DeepSeek 官方搜索」。',
    }
  }
  if (presetId === 'zhipu' && !serialized.includes('web_search')) {
    return {
      level: 'warn',
      text: '当前为智谱官方网关，但附加参数未包含 web_search 工具；建议点击下方按钮一键填入「智谱联网搜索」。',
    }
  }
  if (presetId === 'dashscope' && obj.enable_search !== true) {
    return {
      level: 'warn',
      text: '当前为阿里云百炼，但未设置 enable_search: true；建议点击下方按钮一键填入「阿里云百炼联网」。',
    }
  }

  // 跨模型参数错配检测（防止把 Gemini/DeepSeek/Qwen/Kimi/Grok/OpenAI 的参数张冠李戴）
  if (serialized.includes('google_search') && model && !model.includes('gemini')) {
    return {
      level: 'warn',
      text: `当前联网参数为 Gemini 专用的 google_search，但所选模型「${rawModel}」并非 Gemini，请求极易报 HTTP 400（unknown tool type）！请点击下方按钮按当前模型一键修正。`,
    }
  }
  if (serialized.includes('deepseek_web_search') && model && !model.includes('deepseek')) {
    return {
      level: 'warn',
      text: `当前联网参数为 DeepSeek 专用的 deepseek_web_search，但所选模型「${rawModel}」并非 DeepSeek，请切换为对应模型参数或 {}。`,
    }
  }
  if ('enable_search' in obj && model && !model.includes('qwen') && presetId !== 'dashscope') {
    return {
      level: 'warn',
      text: `当前参数 enable_search 为通义千问/阿里云百炼专用，所选模型「${rawModel}」不是 Qwen，请切换为对应模板。`,
    }
  }
  if (serialized.includes('$web_search') || serialized.includes('builtin_function')) {
    if (presetId === 'kimi') {
      return {
        level: 'warn',
        text: 'Kimi Coding 套餐接口（api.kimi.com/coding/v1）在 /v1/chat/completions 不支持 $web_search，继续携带会报 HTTP 400；请点击下方按钮一键切回 {}。',
      }
    }
    if (model.includes('kimi-k3')) {
      return {
        level: 'warn',
        text: `在非按量网关上对「${rawModel}」携带 $web_search 常会报 HTTP 400；请一键切回 {}。`,
      }
    }
    if (model && !model.includes('kimi') && !model.includes('moonshot')) {
      return {
        level: 'warn',
        text: `当前参数 $web_search 为 Moonshot 按量接口专用，所选模型「${rawModel}」不适用，请切换为对应模板。`,
      }
    }
  }
  if ('search_parameters' in obj && model && !model.includes('grok')) {
    return {
      level: 'warn',
      text: `当前参数 search_parameters 为 Grok / xAI 专用，所选模型「${rawModel}」不是 Grok，请切换为对应模板。`,
    }
  }
  if ('web_search_options' in obj && model && !/(gpt|o3|o4|openai)/.test(model)) {
    return {
      level: 'warn',
      text: `当前参数 web_search_options 为 OpenAI 专用，所选模型「${rawModel}」不是 OpenAI 系列，请切换为对应模板。`,
    }
  }

  if (keys.length === 0 && (presetId === 'custom' || !presetId) && !model.endsWith(':online')) {
    return {
      level: 'info',
      text: '附加参数当前为 {}：仅当你的代理网关已在服务端托管联网，或模型支持免参数搜索时才会实际联网（若实测反代答「无法联网」，建议改用 DeepSeek 官方 / 智谱 / 阿里云百炼）。',
    }
  }
  return { level: '', text: '' }
}
