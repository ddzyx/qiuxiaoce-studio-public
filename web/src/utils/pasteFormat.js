/**
 * 对话输入与历史消息的粘贴/表格碎行文本规范化工具。
 * 所属模块：web/src/utils/pasteFormat.js
 * 主要职责：
 * 1. 把从赛程/榜单网页表格复制出的碎行文本（大量 \t 与短行 \n）合并为单空格分隔的自然文本，
 *    避免在输入框与用户气泡里裂成十余行竖排；
 * 2. 保留用户有意分段的多行自然段、Markdown 列表/标题与代码块，只压缩 \t 与连续空行。
 */

const MARKDOWN_STRUCT_RE = /^(?:[-*+]\s|\d+[.)]\s|#{1,6}\s|```)/

/**
 * 规范化粘贴或历史消息中的碎行文本。
 * @param {string} raw 原始文本
 * @returns {string} 规范化后的文本
 */
export function normalizePastedText(raw) {
  const source = String(raw ?? '')
  if (!source) return ''
  const unified = source.replace(/\r\n?/g, '\n')
  if (!unified.includes('\n') && !unified.includes('\t')) return unified

  const lines = unified.split('\n')
  const nonEmpty = lines.map((line) => line.trim()).filter(Boolean)
  const hasMarkdownStruct = nonEmpty.some((line) => MARKDOWN_STRUCT_RE.test(line))
  const hasTab = unified.includes('\t')
  const shortLineRatio = nonEmpty.length
    ? nonEmpty.filter((line) => line.length <= 14).length / nonEmpty.length
    : 0

  const isTableFragment =
    !hasMarkdownStruct
    && ((lines.length >= 3 && hasTab) || (nonEmpty.length >= 3 && shortLineRatio >= 0.6))

  if (isTableFragment) {
    return unified
      .replace(/[\t\n]+/g, ' ')
      .replace(/[ ]{2,}/g, ' ')
      .trim()
  }

  return unified
    .replace(/\t+/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
}

/**
 * 在 textarea 粘贴事件中规范化插入纯文本并保持光标位置（仅当内容被规范化改写时接管默认粘贴）。
 * @param {ClipboardEvent} event 原生 paste 事件
 * @param {string} currentValue 当前模型绑定的文本值
 * @param {(nextValue: string) => void} setValue 更新模型文本的回调
 * @param {(cb: () => void) => void} scheduleNextTick Vue nextTick 调度器
 * @returns {boolean} 是否已接管并改写默认粘贴
 */
export function handleNormalizedPaste(event, currentValue, setValue, scheduleNextTick) {
  const plain = event?.clipboardData?.getData('text/plain')
  if (!plain) return false
  const normalized = normalizePastedText(plain)
  if (normalized === plain) return false

  event.preventDefault()
  const el = event.target
  const text = String(currentValue ?? '')
  const start = typeof el?.selectionStart === 'number' ? el.selectionStart : text.length
  const end = typeof el?.selectionEnd === 'number' ? el.selectionEnd : start
  const nextValue = `${text.slice(0, start)}${normalized}${text.slice(end)}`
  setValue(nextValue)

  const nextCursor = start + normalized.length
  if (typeof scheduleNextTick === 'function') {
    scheduleNextTick(() => {
      if (el && typeof el.setSelectionRange === 'function') {
        el.setSelectionRange(nextCursor, nextCursor)
      }
    })
  }
  return true
}
