/**
 * 模型「联网参数」编辑辅助（web/src/utils）。
 *
 * 所属模块：web/src/utils。主要职责：给「系统设置 → 模型与外观」与模型切换弹窗
 * 提供同一份默认值、同一套 JSON 校验口径。
 *
 * 为什么需要：联网搜索靠把额外请求体（extra_body）合并进 OpenAI 兼容请求，
 * 而不同模型/网关的写法不同（google_search 工具、web_search 开关、enable_search…），
 * 所以这一项交给用户按网关文档填写；前端只负责保证「是合法 JSON 对象」。
 */

/**
 * 联网参数默认值（与后端 llm.json 的默认一致）。
 * 注意：这里是展示默认值，不是兜底——后端返回空时界面显示它并不代表已生效。
 */
export const DEFAULT_EXTRA_BODY = { tools: [{ google_search: {} }] }

/** 默认值的可编辑文本（多行、缩进 2）。 */
export const DEFAULT_EXTRA_BODY_TEXT = JSON.stringify(DEFAULT_EXTRA_BODY, null, 2)

/**
 * 把后端返回的 extra_body 转成编辑框文本。
 * @param {any} value 后端 extra_body（对象 / null / 缺失）
 * @returns {string} 编辑框文本（缺失时给默认值文本）
 */
export function formatExtraBody(value) {
  if (value == null) return DEFAULT_EXTRA_BODY_TEXT
  if (typeof value === 'string') {
    // 后端若存成了字符串原文，原样回显，交由校验提示用户修正
    return value
  }
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return DEFAULT_EXTRA_BODY_TEXT
  }
}

/**
 * 校验并解析编辑框文本。
 * @param {string} text 用户输入
 * @returns {{ok: true, value: object, text: string} | {ok: false, error: string}}
 *   ok=true 时 value 为解析出的对象、text 为归一化后的文本（用于回填）；
 *   ok=false 时 error 为可直接展示的中文原因。
 */
export function parseExtraBody(text) {
  const raw = String(text ?? '').trim()
  if (!raw) {
    // 留空视为「不附加任何联网参数」，显式返回空对象，避免把空串当 JSON 解析报错
    return { ok: true, value: {}, text: '' }
  }
  let parsed
  try {
    parsed = JSON.parse(raw)
  } catch (e) {
    const reason = String(e?.message || '').slice(0, 120)
    return { ok: false, error: `联网参数不是合法 JSON：${reason || '语法有误'}（请按网关文档补全引号与逗号）` }
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { ok: false, error: '联网参数必须是 JSON 对象（形如 {"tools":[{"google_search":{}}]}），不能是数组、字符串或数字' }
  }
  return { ok: true, value: parsed, text: JSON.stringify(parsed, null, 2) }
}
