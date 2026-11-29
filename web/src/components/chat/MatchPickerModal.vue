<!--
  选比赛挂载数据包弹窗（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/MatchPickerModal.vue
  主要职责：支持按日期切换或按球队模糊搜索赛程，选择一场比赛并挂载其数据包到当前推演会话。
-->
<template>
  <div class="qxc-modal-mask" @click.self="close">
    <div class="qxc-modal-card picker-dialog" role="dialog" aria-modal="true" aria-label="选择比赛">
      <header class="dlg-head">
        <div class="head-left">
          <QxcIcon name="nav-matches" :size="20" mount="tinted" />
          <div class="head-text">
            <h3>选择比赛</h3>
            <p class="dlg-sub">
              {{ templateTitle ? `为「${templateTitle}」挑一场比赛` : '挑一场比赛挂到当前会话' }}：
              选中后立即生成数据包并继续。
            </p>
          </div>
        </div>
        <button type="button" class="dlg-close" aria-label="关闭" @click="close">
          <QxcIcon name="studio-close" :size="16" />
        </button>
      </header>

      <div class="tools">
        <div class="date-nav">
          <button type="button" class="qxc-btn qxc-btn-sm nav-arrow-btn" :disabled="busy" aria-label="前一天" @click="shiftDate(-1)">
            <QxcIcon name="studio-chevron-left" :size="14" />
          </button>
          <input v-model="date" type="date" class="qxc-input date-input tabular" :disabled="busy" @change="onDateChange" />
          <button type="button" class="qxc-btn qxc-btn-sm nav-arrow-btn" :disabled="busy" aria-label="后一天" @click="shiftDate(1)">
            <QxcIcon name="studio-chevron-right" :size="14" />
          </button>
          <button
            v-if="nearestDate"
            type="button"
            class="qxc-btn qxc-btn-sm"
            :disabled="busy || date === nearestDate"
            @click="useNearest"
          >
            最近比赛日
          </button>
        </div>

        <div ref="teamSearchEl" class="team-search" @keydown.esc.stop="dismissTeamDropdown">
          <QxcIcon name="ui-search" :size="15" class="ts-icon" />
          <input
            v-model="teamKw"
            class="ts-input"
            placeholder="搜球队（中/英文，如 蔚蓝猎鹰 / 苍穹超）"
            :disabled="busy"
            @input="onTeamInput"
            @keydown.enter.prevent="searchTeamsNow"
          />
          <ul v-if="teamResults.length" class="ts-opts">
            <li v-for="t in teamResults" :key="t.team_id" @mousedown.prevent="pickTeam(t)">
              <span>{{ t.name_zh || t.name }}</span>
              <em>{{ t.country || '国家暂无' }}</em>
            </li>
          </ul>
          <span v-if="team" class="qxc-pill emerald ts-chip">
            <span>{{ team.name_zh || team.name }} · 近期比赛</span>
            <button type="button" aria-label="清除球队筛选" @click="clearTeam">
              <QxcIcon name="studio-close" :size="12" />
            </button>
          </span>
          <span v-if="searching" class="ts-loading">搜索中…</span>
        </div>
      </div>

      <p v-if="dataHint" class="hint-line">{{ dataHint }}</p>
      <ErrorNotice v-if="teamErrorDetail" compact :error="teamErrorDetail" title="球队检索失败" />

      <div class="list">
        <p v-if="loading" class="list-state">赛程加载中…</p>
        <ErrorNotice v-else-if="errorDetail" compact :error="errorDetail" title="赛程加载失败" />
        <template v-else-if="rows.length">
          <button
            v-for="f in rows"
            :key="f.fixture_id"
            type="button"
            class="fx"
            :disabled="busy"
            @click="choose(f)"
          >
            <QxcIcon name="data-team-shield" :size="16" class="fx-shield" />
            <span class="fx-time tabular">{{ fixtureKickoffText(f) }}</span>
            <span class="fx-main">
              <b>{{ fixtureTitle(f) }}</b>
              <span class="fx-meta tabular">
                {{ fixtureLeagueText(f) }} · {{ fixtureStatusText(f) }}
                <template v-if="f.home_goals != null && f.away_goals != null"> · {{ fixtureScoreText(f) }}</template>
              </span>
            </span>
            <em class="qxc-pill emerald fx-src">{{ sourceLabel(f.fixture_id) }}</em>
          </button>
        </template>
        <p v-else class="list-state">
          {{ needsManualQuery ? '该数据源按点数计费，未自动查询；点「查询该日赛程」按需取数。' : emptyText }}
        </p>
      </div>

      <ErrorNotice v-if="pickErrorDetail" compact :error="pickErrorDetail" title="挂载数据失败" />

      <footer class="dlg-foot">
        <button
          v-if="needsManualQuery"
          type="button"
          class="qxc-btn qxc-btn-primary"
          :disabled="loading || busy"
          @click="loadFixtures(date)"
        >
          查询该日赛程
        </button>
        <span v-else class="foot-note">数据来自当前启用的主数据源；来源标签取实体 ID 前缀，不做跨源拼接。</span>
        <button type="button" class="qxc-btn qxc-btn-ghost" :disabled="busy" @click="close">取消</button>
      </footer>
    </div>
  </div>
</template>

<script setup>
/**
 * 选比赛弹窗（web/src/components/chat）。
 *
 * 所属模块：分析菜单的「先挂数据包」环节。主要职责：
 * 1. 日期选择（默认取主数据源最近一个有比赛的日期）+ 球队搜索（选中后看该队近期比赛）；
 * 2. 结果列表展示对阵 / 联赛 / 开球时间 / 状态 / 来源；
 * 3. 选中一场 → 调挂包接口 → 交给 store 继续原来的动作（发模板或重发用户消息）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import { useChatStore } from '../../stores/chat'
import ErrorNotice from '../common/ErrorNotice.vue'
import {
  fixtureKickoffText,
  fixtureLeagueText,
  fixtureScoreText,
  fixtureStatusText,
  fixtureTitle,
  sourceLabel,
} from '../../utils/reportUi'

const app = useAppStore()
const store = useChatStore()

const rows = ref([])
const loading = ref(false)
const busy = ref(false)
const date = ref('')
const nearestDate = ref('')
/** 数据源口径提示（演示源历史赛季 / 计费源不自动查询 / 未知） */
const dataHint = ref('')
/** 计费源：必须用户显式点按钮才查，避免自动扣点 */
const needsManualQuery = ref(false)
const errorDetail = ref(null)
const pickErrorDetail = ref(null)

const teamSearchEl = ref(null)
const teamKw = ref('')
const teamResults = ref([])
const team = ref(null)
const searching = ref(false)
const teamErrorDetail = ref(null)
let teamTimer = 0
/** 球队搜索令牌：点选/清空/Esc/外部点击或连续回车时作废旧结果 */
let teamSearchToken = 0
/** 请求令牌：连点日期/换球队时只允许最后一次结果落地 */
let reqToken = 0

const templateTitle = computed(() => store.picker?.template?.title || '')
const emptyText = computed(() =>
  team.value
    ? '这支球队在本数据源没有近期已完赛比赛（可能未收录或覆盖范围之外）。'
    : '该日期在主数据源里没有比赛；换个日期，或搜球队看近期赛程。',
)

/** 今天（本地时区）YYYY-MM-DD。 */
function todayStr() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** 日期加减天数。 */
function shiftDate(delta) {
  if (!date.value) return
  const d = new Date(`${date.value}T00:00:00`)
  if (Number.isNaN(d.getTime())) return
  d.setDate(d.getDate() + delta)
  const next = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  date.value = next
  clearTeam()
  loadFixtures(next)
}

function onDateChange() {
  clearTeam()
  loadFixtures(date.value)
}

function useNearest() {
  if (!nearestDate.value) return
  date.value = nearestDate.value
  clearTeam()
  loadFixtures(nearestDate.value)
}

/**
 * 读主数据源口径：是否演示源、是否计费源（不自动查询）。
 * 失败不阻断：退回今天，让用户自己换日期或搜球队。
 */
async function initMeta() {
  const defaultDay = app.globalMetrics?.nearestDate || todayStr()
  date.value = defaultDay
  if (app.globalMetrics?.nearestDate) {
    nearestDate.value = app.globalMetrics.nearestDate
  }
  try {
    const src = await api.get('/api/data/sources')
    const sources = Array.isArray(src?.sources) ? src.sources : []
    const primary = sources.find((s) => s.id === src?.primary) || sources[0]
    if (primary?.metered) {
      needsManualQuery.value = true
      dataHint.value = '当前主数据源按点数计费，未自动查询赛程；确认后再点下方按钮按需取数。'
      return
    }
    if (primary && (primary.id === 'builtin-demo' || primary.prefix === 'demo')) {
      dataHint.value = `当前主数据源是演示数据（${primary.name || 'builtin-demo'}）：若当前日期无赛程，可切换日期或直接搜索球队名称。`
    }
  } catch (e) {
    dataHint.value = `未能读取数据源配置（${e?.msg || '数据源接口暂不可用'}），可手动切换日期或搜索球队。`
  }
  if (!needsManualQuery.value) await loadFixtures(date.value)
}

/**
 * 按日期取赛程。
 * @param {string} day YYYY-MM-DD
 */
async function loadFixtures(day) {
  if (!day) return
  const token = ++reqToken
  loading.value = true
  errorDetail.value = null
  try {
    const list = await api.get('/api/data/fixtures', { query: { date: day, limit: 200 } })
    if (token !== reqToken) return
    const arr = Array.isArray(list) ? list : []
    // 数据源异常行：后端以 {error: 中文原因} 混在列表里（不是外壳错误）
    const bad = arr.find((x) => x && typeof x === 'object' && x.error)
    if (bad) throw { msg: String(bad.error), type: '' }
    rows.value = arr.filter((f) => f && f.fixture_id)
  } catch (e) {
    if (token !== reqToken) return
    rows.value = []
    errorDetail.value = e?.type ? e : { msg: e?.msg || '赛程加载失败', fix: '' }
  } finally {
    if (token === reqToken) loading.value = false
  }
}

/** 收起球队候选浮层并作废未落地的防抖与在途检索结果。 */
function dismissTeamDropdown() {
  clearTimeout(teamTimer)
  teamSearchToken++
  teamResults.value = []
  searching.value = false
}

/** 球队搜索防抖 300ms（与数据视图口径一致）。 */
function onTeamInput() {
  clearTimeout(teamTimer)
  teamErrorDetail.value = null
  const kw = teamKw.value.trim()
  if (!kw) {
    teamSearchToken++
    teamResults.value = []
    searching.value = false
    return
  }
  searching.value = true
  teamTimer = setTimeout(searchTeamsNow, 300)
}

async function searchTeamsNow() {
  clearTimeout(teamTimer)
  const kw = teamKw.value.trim()
  if (!kw) {
    teamSearchToken++
    teamResults.value = []
    searching.value = false
    return
  }
  const token = ++teamSearchToken
  searching.value = true
  try {
    const list = await api.get('/api/data/teams/search', { query: { keyword: kw, limit: 10 } })
    if (token !== teamSearchToken || kw !== teamKw.value.trim()) return
    teamResults.value = (Array.isArray(list) ? list : []).filter((t) => t && t.team_id)
    teamErrorDetail.value = null
  } catch (e) {
    if (token !== teamSearchToken || kw !== teamKw.value.trim()) return
    teamResults.value = []
    teamErrorDetail.value = e?.type ? e : { msg: e?.msg || '球队检索失败', fix: '' }
  } finally {
    if (token === teamSearchToken) searching.value = false
  }
}

/** 选中一支球队：先彻底收起搜索浮层，再加载近期比赛。 */
async function pickTeam(t) {
  dismissTeamDropdown()
  team.value = t
  teamKw.value = t.name_zh || t.name || ''
  const token = ++reqToken
  loading.value = true
  errorDetail.value = null
  try {
    const list = await api.get(`/api/data/teams/${encodeURIComponent(t.team_id)}/recent`, {
      query: { limit: 20 },
    })
    if (token !== reqToken) return
    rows.value = (Array.isArray(list) ? list : []).filter((f) => f && f.fixture_id)
  } catch (e) {
    if (token !== reqToken) return
    rows.value = []
    errorDetail.value = e?.type ? e : { msg: e?.msg || '该队近期比赛加载失败', fix: '' }
  } finally {
    if (token === reqToken) loading.value = false
  }
}

function clearTeam() {
  dismissTeamDropdown()
  team.value = null
  teamKw.value = ''
}

/**
 * 选定一场比赛：挂包并继续原动作（发模板 / 重发用户消息）。
 * 挂包失败时在弹窗内提示，弹窗不关闭，方便换一场。
 * @param {object} f 赛程行
 */
async function choose(f) {
  if (busy.value || !f?.fixture_id) return
  busy.value = true
  pickErrorDetail.value = null
  const res = await store.pickerPicked(f)
  busy.value = false
  if (!res?.ok) {
    pickErrorDetail.value = res?.error?.type
      ? res.error
      : { msg: res?.error?.msg || '挂载数据包失败，请换一场或稍后重试', fix: '' }
  }
}

function close() {
  if (busy.value) return
  dismissTeamDropdown()
  store.closePicker()
}

/** 点击球队检索容器外部时收起候选浮层。 */
function onDocMouseDown(e) {
  if (!teamResults.value.length && !searching.value) return
  if (teamSearchEl.value && !teamSearchEl.value.contains(e.target)) {
    dismissTeamDropdown()
  }
}

onMounted(() => {
  document.addEventListener('mousedown', onDocMouseDown)
  initMeta()
})

onBeforeUnmount(() => {
  clearTimeout(teamTimer)
  document.removeEventListener('mousedown', onDocMouseDown)
})
</script>

<style scoped>
.picker-dialog {
  max-width: 660px;
  max-height: 86vh;
  padding: 18px 20px 16px;
  gap: 12px;
}

.dlg-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--hairline);
}

.head-left {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  min-width: 0;
}

.head-text h3 {
  margin: 0 0 3px;
  font-size: 16px;
  font-weight: 800;
  color: var(--ink-1);
}

.dlg-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.5;
}

.dlg-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  padding: 4px;
  border-radius: var(--r-sm);
  opacity: 0.75;
  transition: opacity var(--qxc-motion), background-color var(--qxc-motion);
}
.dlg-close:hover {
  opacity: 1;
  background: var(--surface-2);
}

.tools {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.date-nav {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.nav-arrow-btn {
  padding: 0 8px;
}

.date-input {
  height: 28px;
  font-size: 12.5px;
  padding: 0 10px;
}

.team-search {
  position: relative;
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  padding: 5px 11px;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion), background-color var(--qxc-motion);
}

.team-search:focus-within {
  background: var(--surface);
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}

.ts-icon {
  flex-shrink: 0;
}

.ts-input {
  flex: 1;
  min-width: 140px;
  height: 24px;
  border: none;
  background: transparent;
  outline: none;
  font-size: 13px;
  color: var(--ink-1);
}

.ts-opts {
  position: absolute;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  z-index: 20;
  margin: 0;
  padding: 5px;
  list-style: none;
  max-height: 220px;
  overflow-y: auto;
  border: 1px solid var(--hairline);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-modal);
}

.ts-opts li {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 7px 10px;
  border-radius: var(--r-sm);
  cursor: pointer;
  font-size: 12.5px;
  color: var(--ink-1);
}

.ts-opts li:hover {
  background: var(--pitch-50);
}

.ts-opts em {
  font-style: normal;
  font-size: 11px;
  color: var(--ink-3);
}

.ts-chip {
  height: 22px;
  padding: 0 5px 0 9px;
}

.ts-chip button {
  display: inline-flex;
  align-items: center;
  border: none;
  background: transparent;
  padding: 1px;
}

.ts-loading {
  font-size: 11.5px;
  color: var(--ink-3);
}

.hint-line {
  margin: 0;
  padding: 8px 11px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--gold-700);
  background: var(--gold-50);
  border: 1px solid rgba(217, 119, 6, 0.22);
  border-radius: var(--r-md);
}

.list {
  flex: 1;
  min-height: 140px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.list-state {
  margin: 0;
  padding: 28px 10px;
  text-align: center;
  font-size: 12.5px;
  color: var(--ink-3);
  line-height: 1.6;
}

.fx {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface);
  text-align: left;
  transition: all var(--qxc-motion);
}

.fx:hover:not(:disabled) {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
  box-shadow: 0 3px 10px rgba(5, 150, 105, 0.08);
}

.fx:disabled {
  opacity: 0.55;
}

.fx-shield {
  flex-shrink: 0;
}

.fx-time {
  flex-shrink: 0;
  width: 72px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
}

.fx-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.fx-main b {
  font-size: 13.5px;
  color: var(--ink-1);
  font-weight: 700;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fx-meta {
  font-size: 11.5px;
  color: var(--ink-3);
}

.fx-src {
  flex-shrink: 0;
  height: 20px;
  padding: 0 8px;
  font-style: normal;
  font-size: 10.5px;
}

.dlg-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--hairline);
}

.foot-note {
  margin-right: auto;
  font-size: 11px;
  color: var(--ink-3);
}
</style>
