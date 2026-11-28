/**
 * 报告直出流程的展示辅助函数（web/src/utils）。
 *
 * 所属模块：web/src/utils。主要职责：把报告直出改造新增的几类数据
 * （数据源前缀、比赛行、数据包、done 事件用量）统一翻译成中文展示文案，
 * 供分析菜单、选比赛弹窗、已加载数据卡片、候选卡片与事件卡共用，
 * 避免每个组件各写一份口径不一致的映射。
 *
 * 纪律：只做「翻译」，不补默认假值——字段缺失一律返回「暂无」，不编造。
 */

/**
 * 数据源标签 → 中文来源名。
 *
 * 入参既可能是数据包/候选里的 source（demo / local / qxc_cloud / 插件 id），
 * 也可能是实体 ID 的源前缀（demo:1208366 → demo）。未知来源原样返回，不猜测。
 * @param {string} source 来源标签或带前缀 ID
 * @returns {string} 中文来源名
 */
export function sourceLabel(source) {
  const raw = String(source || '').trim()
  if (!raw) return '来源未知'
  // 带前缀 ID（demo:42）取冒号前的源标识
  const key = raw.includes(':') ? raw.slice(0, raw.indexOf(':')) : raw
  const map = {
    demo: '演示数据',
    local: '本地导入',
    qxc: '球小策云端',
    qxc_cloud: '球小策云端',
    ledger: '本地账本',
    judgments: '判断库',
  }
  return map[key] || raw
}

/** 已完赛/进行中判定（status_short 口径与数据视图一致）。 */
export function isFixtureLive(f) {
  const s = String(f?.status_short || '')
  return !!s && !['FT', 'AET', 'PEN', 'NS', 'PST', 'CANC'].includes(s)
}

/**
 * 比赛状态中文化。
 * @param {object} f 赛程行（list_fixtures 返回结构）
 * @returns {string} 中文状态
 */
export function fixtureStatusText(f) {
  const s = String(f?.status_short || '')
  const map = { NS: '未开赛', FT: '已完赛', AET: '加时结束', PEN: '点球结束', PST: '延期', CANC: '取消' }
  if (map[s]) return map[s]
  if (s) return String(f?.status_long || s)
  return String(f?.status_long || '暂无状态')
}

/**
 * 开球时间文案：有 kickoff_ts 显示「MM-DD HH:mm」，只有日期时显示日期。
 * @param {object} f 赛程行
 * @returns {string} 时间文案（缺失为「时间暂无」）
 */
export function fixtureKickoffText(f) {
  const ts = f?.kickoff_ts
  const stamp = ts || f?.date
  if (!stamp) return '时间暂无'
  const d = new Date(String(stamp).length <= 10 ? `${String(stamp).slice(0, 10)}T00:00:00` : stamp)
  if (Number.isNaN(d.getTime())) return String(stamp).slice(0, 10)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  if (!ts) return `${mm}-${dd}`
  return `${mm}-${dd} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

/** 对阵标题（主队 vs 客队），队名缺失时如实写「球队未知」。 */
export function fixtureTitle(f) {
  const home = f?.home_zh || f?.home_name || '球队未知'
  const away = f?.away_zh || f?.away_name || '球队未知'
  return `${home} vs ${away}`
}

/** 联赛名（中英文回退），缺失为「联赛暂无」。 */
export function fixtureLeagueText(f) {
  return f?.league_zh || f?.league_name || '联赛暂无'
}

/** 比分文案：未完赛显示 VS，完赛显示 x:y（缺失显示暂无）。 */
export function fixtureScoreText(f) {
  if (f?.home_goals == null || f?.away_goals == null) return 'VS'
  return `${f.home_goals}:${f.away_goals}`
}

/**
 * 数据包缺失字段数 → 中文短语。
 * @param {number|null|undefined} count 缺失字段数
 * @returns {string} 「字段齐全」/「缺失 N 项」/「缺失数未知」
 */
export function missingText(count) {
  if (count == null) return '缺失数未知'
  const n = Number(count)
  if (!Number.isFinite(n)) return '缺失数未知'
  return n > 0 ? `缺失 ${n} 项` : '字段齐全'
}

/**
 * done 事件的 usage → 「输入 1.2k / 输出 860 tokens」；无用量返回空串。
 * @param {object|null} usage {prompt_tokens, completion_tokens, ...}
 * @returns {string}
 */
export function usageText(usage) {
  if (!usage || typeof usage !== 'object') return ''
  const parts = []
  if (usage.prompt_tokens != null) parts.push(`输入 ${thousands(usage.prompt_tokens)}`)
  if (usage.completion_tokens != null) parts.push(`输出 ${thousands(usage.completion_tokens)}`)
  if (!parts.length) return ''
  return `${parts.join(' / ')} tokens`
}

/** 用时秒数 → 「1 分 23 秒」；未知或不足 1 秒返回空串（避免「用时 0 秒」这种噪音）。 */
export function elapsedText(sec) {
  if (sec == null || !Number.isFinite(Number(sec))) return ''
  const total = Math.max(0, Math.round(Number(sec)))
  if (total < 1) return ''
  if (total < 60) return `${total} 秒`
  const m = Math.floor(total / 60)
  const s = total % 60
  return s ? `${m} 分 ${s} 秒` : `${m} 分`
}

/** 大于一千的数字压成 1.2k（仅展示用）。 */
function thousands(n) {
  const v = Number(n)
  if (!Number.isFinite(v)) return String(n)
  return v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(v)
}
