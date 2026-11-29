/**
 * SSE 客户端工具：fetch 流式读取（POST 场景 EventSource 不可用，手动解析帧）。
 * 帧格式：可选 `id: <seq>` 行 + `data: <json>` 行，空行收尾；`:` 开头为心跳注释。
 *
 * 契约：SSE 流本身不套统一外壳；但「建流失败」（404/409/422/5xx）仍返回统一失败外壳，
 * 这里按外壳解析成 ApiError 抛出（保留 status，供调用方区分「被拒」与「断线」）。
 */
import { ApiError, apiUrl, assertWritable, errorFromResponse, networkError } from '../api/client'

/**
 * 建流失败时构造 ApiError：优先解析后端失败外壳；空流按响应异常处理。
 * @param {Response} resp 响应
 * @param {string} method 请求方法
 * @param {string} url 请求地址
 * @returns {Promise<ApiError>}
 */
async function streamError(resp, method, url) {
  if (resp && !resp.body) {
    return new ApiError({
      status: resp.status,
      type: 'STREAM_UNAVAILABLE',
      msg: `流式响应体为空（HTTP ${resp.status}），无法建立事件流。`,
      fix: '确认该端点返回 text/event-stream；若它不是流式端点，请改用普通 JSON 请求。',
      retryable: true,
      raw: { status: resp.status },
      method,
      path: url,
    })
  }
  return errorFromResponse(resp, { method, path: url })
}

/**
 * POST 发起 SSE 流并逐事件回调。
 * @param {string} url 请求地址
 * @param {object} body JSON 请求体
 * @param {(seq: number|null, payload: object) => void} onEvent 事件回调（payload 为 data JSON）
 * @param {AbortSignal} [signal] 中止信号（停止按钮）
 * @returns {Promise<void>} 流结束（含中止）时 resolve
 */
export async function postSse(url, body, onEvent, signal) {
  const target = apiUrl(url)
  // 只读状态兜底：建流本身是写操作，提前拦下（与 api/client.js 同一口径，错误码同为 READONLY_MODE）
  assertWritable('POST', target)
  let resp
  try {
    resp = await fetch(target, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(body),
      signal,
    })
  } catch (e) {
    if (e?.name === 'AbortError') throw e
    throw networkError('POST', target, e)
  }
  if (!resp.ok || !resp.body) {
    // 带上状态码：调用方据 409/422 等区分「被拒」（不续传）与「断线」（续传）
    throw await streamError(resp, 'POST', target)
  }
  await parseSseStream(resp.body.getReader(), onEvent)
}

/**
 * GET 续传 SSE 流（断线重连，带 last_seq）。
 * @param {string} url 含 last_seq 参数的地址
 * @param {(seq: number|null, payload: object) => void} onEvent 事件回调
 * @param {AbortSignal} [signal] 中止信号
 * @returns {Promise<void>}
 */
export async function getSse(url, onEvent, signal) {
  const target = apiUrl(url)
  let resp
  try {
    resp = await fetch(target, { headers: { Accept: 'text/event-stream' }, signal })
  } catch (e) {
    if (e?.name === 'AbortError') throw e
    throw networkError('GET', target, e)
  }
  if (!resp.ok || !resp.body) {
    throw await streamError(resp, 'GET', target)
  }
  await parseSseStream(resp.body.getReader(), onEvent)
}

/**
 * 逐帧解析 SSE 字节流。
 * @param {ReadableStreamDefaultReader<Uint8Array>} reader 流读取器
 * @param {(seq: number|null, payload: object) => void} onEvent 事件回调
 */
async function parseSseStream(reader, onEvent) {
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    buffer = normalizeNewlines(buffer)
    const frames = buffer.split('\n\n')
    buffer = frames.pop() ?? ''
    for (const frame of frames) {
      const parsed = parseFrame(frame)
      if (parsed) onEvent(parsed.seq, parsed.payload)
    }
  }
  // 冲刷解码器残余字节，避免流尾多字节字符被截断
  buffer += decoder.decode()
  buffer = normalizeNewlines(buffer)
  // 流尾残余（理论上服务端每帧都以空行结尾，兜底处理）
  const tail = parseFrame(buffer)
  if (tail) onEvent(tail.seq, tail.payload)
}

/**
 * 统一换行符为 \n。关键约束：结尾悬挂的 CR 不能立即替换——
 * 它可能与下一块的 LF 组成 CRLF（跨块边界），提前替换会把
 * `id: 10\r` 与 `\ndata: ...` 拆成两截，导致 seq 丢失。
 */
function normalizeNewlines(text) {
  let tail = ''
  if (text.endsWith('\r')) {
    tail = '\r'
    text = text.slice(0, -1)
  }
  text = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  return text + tail
}

/**
 * 解析单帧文本为 { seq, payload }；心跳/空帧返回 null。
 * SSE 规范允许字段名后直接跟冒号（`data:x`）或「冒号+空格」（`data: x`），
 * 且一行只有 data 时才累积；这里两种写法都接受。
 * @param {string} frame 帧原文
 */
function parseFrame(frame) {
  let seq = null
  let eventType = ''
  const dataLines = []
  for (const rawLine of frame.split('\n')) {
    const line = rawLine.replace(/\r$/, '')
    if (!line || line.startsWith(':')) continue // 心跳注释/空行
    const colon = line.indexOf(':')
    if (colon === -1) continue
    const field = line.slice(0, colon)
    let value = line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'id') {
      const n = Number.parseInt(value, 10)
      seq = Number.isNaN(n) ? null : n
    } else if (field === 'event') {
      eventType = value
    } else if (field === 'data') {
      dataLines.push(value)
    }
  }
  if (dataLines.length === 0) return null
  try {
    const parsed = JSON.parse(dataLines.join('\n'))
    if (eventType && parsed && typeof parsed === 'object' && !parsed.event_type && !parsed.type) {
      return { seq, payload: { event_type: eventType, ...parsed } }
    }
    return { seq, payload: parsed }
  } catch {
    return null
  }
}
