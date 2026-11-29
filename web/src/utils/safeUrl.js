/**
 * 外链与跳转地址协议白名单校验工具。
 *
 * 所属模块：web/src/utils/safeUrl.js
 * 主要职责：
 * 1. sanitizeHttpUrl：校验普通文档外链仅允许 http:// 或 https:// 协议，防止 javascript:/data: 等伪协议 XSS；
 * 2. sanitizeAuthRedirectUrl：校验授权登录与账号跳转 URL 仅允许 https:// 或本机回环 http://127.0.0.1 / http://localhost，
 *    拒绝非安全协议及主机名伪装（如 http://localhost.evil.com）。
 */

const HTTP_SCHEME_RE = /^https?:\/\//i
const CONTROL_CHAR_RE = /[\u0000-\u001f\u007f]/

/**
 * 校验普通外链 URL 是否为合法的 http/https 地址。
 *
 * @param {any} raw 原始链接文本
 * @returns {string} 合法则返回规范化后的 URL 字符串，否则返回空字符串
 */
export function sanitizeHttpUrl(raw) {
  const text = String(raw ?? '').trim()
  if (!text || CONTROL_CHAR_RE.test(text) || !HTTP_SCHEME_RE.test(text)) {
    return ''
  }
  try {
    const parsed = new URL(text)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return ''
    }
    return parsed.href
  } catch {
    return ''
  }
}

/**
 * 校验授权登录与账号跳转 URL 是否为受信任协议：
 * 仅允许 https://，或本机回环 http://127.0.0.1[:port] / http://localhost[:port]。
 *
 * @param {any} raw 原始跳转链接
 * @returns {string} 合法则返回规范化后的 URL 字符串，否则返回空字符串
 */
export function sanitizeAuthRedirectUrl(raw) {
  const text = String(raw ?? '').trim()
  if (!text || CONTROL_CHAR_RE.test(text)) {
    return ''
  }
  const lower = text.toLowerCase()
  const allowedPrefix =
    lower.startsWith('https://') ||
    lower.startsWith('http://127.0.0.1') ||
    lower.startsWith('http://localhost')
  if (!allowedPrefix) {
    return ''
  }
  try {
    const parsed = new URL(text)
    if (parsed.protocol === 'https:') {
      return parsed.href
    }
    if (
      parsed.protocol === 'http:' &&
      (parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost')
    ) {
      return parsed.href
    }
    return ''
  } catch {
    return ''
  }
}
