<!--
  赛事与球队库（FixturesExplorer.vue）
  所属模块：web/src/components/data
  主要职责：经 /api/data 取数，支持按日期/联赛查赛程、检索球队、展示 L1 custom_fields 扩展指标，并一键挂载数据包跳转推演工作区。
-->
<template>
  <div class="explorer">
    <!-- 顶部 V5 瓷白筛选工具条 -->
    <div class="qxc-card exp-bar">
      <div class="qxc-seg-track" role="tablist" aria-label="浏览模式">
        <button
          type="button"
          role="tab"
          :aria-selected="subTab === 'fixtures'"
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'fixtures' }"
          @click="subTab = 'fixtures'"
        >
          <QxcIcon name="nav-matches" :size="14" />
          <span>赛程与自定义字段</span>
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="subTab === 'teams'"
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'teams' }"
          @click="subTab = 'teams'"
        >
          <QxcIcon name="data-team-shield" :size="14" />
          <span>球队档案与近期赛程</span>
        </button>
      </div>

      <!-- 赛程筛选工具条 -->
      <div v-if="subTab === 'fixtures'" class="tools">
        <div class="date-capsule">
          <button
            type="button"
            class="date-step-btn"
            aria-label="前一天"
            @click="shiftDate(-1)"
          >
            <QxcIcon name="studio-chevron-left" :size="15" />
          </button>
          <input v-model="date" type="date" class="date-input tabular" @change="loadFixtures" />
          <button
            type="button"
            class="date-step-btn"
            aria-label="后一天"
            @click="shiftDate(1)"
          >
            <QxcIcon name="studio-chevron-right" :size="15" />
          </button>
          <button v-if="!isToday" type="button" class="qxc-btn qxc-btn-sm qxc-btn-pill today-btn" @click="goToday">
            今天
          </button>
        </div>

        <div ref="leagueBoxEl" class="league-filter" @keydown.esc.stop="dismissLeagueDropdown">
          <div class="search-wrap">
            <QxcIcon name="ui-search" :size="14" class="search-ico" />
            <input
              v-model="leagueKw"
              class="qxc-input kw-input"
              placeholder="筛选联赛（中/英文）"
              @input="onLeagueInput"
            />
          </div>
          <ul v-if="leagueOpts.length" class="opts">
            <li v-for="l in leagueOpts" :key="l.league_id" @mousedown.prevent="pickLeague(l)">
              <span>{{ l.name_zh || l.name }}</span>
              <em>{{ l.country }}</em>
            </li>
          </ul>
          <span v-if="league" class="qxc-pill emerald">
            <QxcIcon name="nav-leagues" :size="12" />
            {{ league.name_zh || league.name }}
            <button type="button" class="chip-x" aria-label="清除联赛" @click="clearLeague">×</button>
          </span>
        </div>

        <button
          type="button"
          class="qxc-btn qxc-btn-sm qxc-btn-pill"
          :class="{ 'qxc-btn-primary': isMetered }"
          :disabled="loading"
          @click="loadFixtures"
        >
          <QxcIcon name="ui-refresh" :size="13" />
          <span>{{ loading ? '查询中…' : (isMetered ? '按需查询赛程' : '刷新') }}</span>
        </button>
      </div>

      <!-- 球队搜索工具条 -->
      <div v-else class="tools">
        <div class="search-wrap">
          <QxcIcon name="ui-search" :size="14" class="search-ico" />
          <input
            v-model="teamKw"
            class="qxc-input kw-input wide"
            placeholder="搜索球队（中/英文，如 蔚蓝猎鹰 / 苍穹超）"
            @input="onTeamInput"
          />
        </div>
      </div>
    </div>

    <!-- 计费源提示 -->
    <div v-if="isMetered && subTab === 'fixtures' && !queriedOnce" class="metered-tip">
      <QxcIcon name="points-coin" :size="16" mount="tinted" tone="gold" />
      <span>当前主数据源按点数计费，未自动查询；请选好日期后点击「按需查询赛程」。</span>
    </div>

    <!-- ============ 赛程列表 ============ -->
    <section v-if="subTab === 'fixtures'" class="exp-body">
      <div v-if="loading" class="qxc-card state-hint">
        <QxcIcon name="ui-refresh" :size="20" mount="tinted" tone="gold" />
        <span>赛程加载中…</span>
      </div>
      <ErrorNotice v-else-if="errorDetail || error" :error="errorDetail || error" title="赛程加载失败" />
      <div v-else-if="!fixtures.length" class="qxc-card empty-state">
        <QxcIcon name="nav-matches" :size="26" mount="tinted" tone="emerald" />
        <span class="es-title">当日暂无赛事数据</span>
        <span class="es-desc">
          {{ isMetered ? '计费数据源需点击「按需查询赛程」触发；' : '' }}可切换日期，或前往「智能清洗导入」导入本地赛程数据。
        </span>
      </div>

      <template v-else>
        <!-- 状态筛选条 -->
        <div class="fx-status-bar">
          <div class="qxc-seg-track" role="tablist" aria-label="比赛状态筛选">
            <button
              type="button"
              role="tab"
              :aria-selected="statusFilter === 'upcoming'"
              class="qxc-seg-btn tabular"
              :class="{ 'is-active': statusFilter === 'upcoming' }"
              @click="statusFilter = 'upcoming'"
            >
              未开/进行中 ({{ fixtureCounts.upcoming }})
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="statusFilter === 'all'"
              class="qxc-seg-btn tabular"
              :class="{ 'is-active': statusFilter === 'all' }"
              @click="statusFilter = 'all'"
            >
              全部 ({{ fixtureCounts.all }})
            </button>
            <button
              type="button"
              role="tab"
              :aria-selected="statusFilter === 'finished'"
              class="qxc-seg-btn tabular"
              :class="{ 'is-active': statusFilter === 'finished' }"
              @click="statusFilter = 'finished'"
            >
              已完场 ({{ fixtureCounts.finished }})
            </button>
          </div>
          <div v-if="statusFilter === 'upcoming' && fixtureCounts.finished > 0" class="fx-hidden-hint">
            <span>已隐藏 {{ fixtureCounts.finished }} 场已完场/结束比赛</span>
            <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm qxc-btn-pill" @click="statusFilter = 'all'">
              查看全部
            </button>
          </div>
        </div>

        <div v-if="!fixtureGroups.length" class="qxc-card empty-state">
          <QxcIcon name="nav-matches" :size="24" mount="tinted" tone="slate" />
          <span class="es-title">当前状态筛选下暂无比赛</span>
          <span class="es-desc">当日共有 {{ fixtureCounts.all }} 场赛事记录，可切换状态查看已完场或全部赛程。</span>
          <button type="button" class="qxc-btn qxc-btn-sm qxc-btn-pill" @click="statusFilter = 'all'">
            查看全部（{{ fixtureCounts.all }} 场）
          </button>
        </div>

        <article v-for="g in fixtureGroups" v-else :key="g.leagueId" class="qxc-card group-card">
        <header class="g-head">
          <div class="g-title-wrap">
            <QxcIcon name="nav-leagues" :size="16" mount="tinted" tone="gold" />
            <h3 class="g-title">{{ g.leagueZh || g.leagueName }}</h3>
            <span v-if="g.round" class="qxc-pill slate">{{ g.round }}</span>
          </div>
          <span class="g-count tabular">{{ g.items.length }} 场</span>
        </header>

        <ul class="fx-list">
          <li
            v-for="f in g.items"
            :key="f.fixture_id"
            class="fx-item"
            :class="{ 'is-finished': isEnded(f) }"
          >
            <div class="fx-row">
              <div class="fx-time-col">
                <span class="fx-time tabular">{{ fmtTime(f.kickoff_ts || f.date) }}</span>
                <span class="qxc-pill fx-status-pill" :class="statusPillClass(f)">{{ statusText(f) }}</span>
              </div>

              <div class="fx-matchup">
                <span class="fx-team fx-home">{{ f.home_zh || f.home_name }}</span>
                <span class="fx-score tabular" :class="{ live: isLive(f), finished: isFinished(f) }">
                  {{ scoreText(f) }}
                </span>
                <span class="fx-team fx-away">{{ f.away_zh || f.away_name }}</span>
              </div>

              <div class="fx-actions">
                <span v-if="f.cn_lottery_code" class="qxc-pill emerald tabular">
                  {{ f.lottery_type }}{{ f.cn_lottery_code }}
                </span>
                <span class="qxc-pill" :class="sourcePillClass(f.fixture_id)">
                  {{ sourceBadgeText(f.fixture_id) }}
                </span>
                <button
                  type="button"
                  class="qxc-btn qxc-btn-sm qxc-btn-pill"
                  :class="isFinished(f) ? 'qxc-btn-ghost fx-review-btn' : 'qxc-btn-primary'"
                  :disabled="app.readonly || startingId === f.fixture_id"
                  :title="isFinished(f) ? '在推演工作区挂载此完场比赛数据包并开展赛后复盘' : '在推演工作区挂载此比赛数据包并开展研究'"
                  @click="goAnalyzeFixture(f)"
                >
                  <QxcIcon name="nav-matches" :size="13" />
                  <span>{{ startingId === f.fixture_id ? '挂载中…' : (isFinished(f) ? '去复盘' : '去推演') }}</span>
                </button>
              </div>
            </div>

            <!-- L1 custom_fields 自定义扩展指标 -->
            <div v-if="customEntries(f).length" class="fx-cf-row">
              <span class="cf-prefix">
                <QxcIcon name="data-xg" :size="12" />
                扩展指标
              </span>
              <span
                v-for="cf in customEntries(f)"
                :key="cf.key"
                class="qxc-pill blue tabular"
                :title="cf.aiNote || cf.key"
              >
                <span class="cf-k">{{ cf.label }}</span>
                <b class="cf-v">{{ cf.valueText }}</b>
              </span>
            </div>
          </li>
        </ul>
        </article>
      </template>
    </section>

    <!-- ============ 球队档案 ============ -->
    <section v-else class="exp-body">
      <ErrorNotice v-if="teamErrDetail || teamErr" :error="teamErrDetail || teamErr" title="球队数据加载失败" />

      <div v-if="teamResults.length && !team" class="qxc-card team-list-card">
        <ul class="team-list">
          <li v-for="t in teamResults" :key="t.team_id" class="team-item" @click="loadTeam(t.team_id)">
            <QxcIcon name="data-team-shield" :size="18" mount="tinted" tone="violet" />
            <span class="t-name">{{ t.name_zh || t.name }}</span>
            <span class="t-en">{{ t.name }}</span>
            <span class="qxc-pill" :class="sourcePillClass(t.team_id)">{{ sourceBadgeText(t.team_id) }}</span>
            <span class="t-country">{{ t.country || '国家暂无' }}</span>
            <QxcIcon name="studio-chevron-right" :size="14" />
          </li>
        </ul>
      </div>

      <div v-if="team" class="team-detail">
        <button type="button" class="qxc-btn qxc-btn-sm qxc-btn-pill back-btn" @click="team = null">
          <QxcIcon name="studio-chevron-left" :size="14" />
          <span>返回球队列表</span>
        </button>

        <div class="qxc-card t-card">
          <div class="t-card-head">
            <QxcIcon name="data-team-shield" :size="24" mount="porcelain" />
            <div>
              <h2>{{ team.name_zh || team.name }} <em>{{ team.name }}</em></h2>
              <p class="t-meta">
                {{ team.country || '国家暂无' }}
                <template v-if="team.venue_name"> · {{ team.venue_name }}</template>
              </p>
            </div>
            <span class="qxc-pill" :class="sourcePillClass(team.team_id)">{{ sourceBadgeText(team.team_id) }}</span>
          </div>

          <div v-if="team.xg != null" class="xg-strip">
            <div class="xg-chip">
              <QxcIcon name="data-xg" :size="16" mount="tinted" tone="emerald" />
              <div>
                <b class="tabular">{{ team.xg }}</b>
                <span>进攻期望 xG</span>
              </div>
            </div>
            <div class="xg-chip">
              <QxcIcon name="dim-direction" :size="16" mount="tinted" tone="gold" />
              <div>
                <b class="tabular">{{ team.xga ?? '暂无' }}</b>
                <span>失球期望 xGA</span>
              </div>
            </div>
          </div>

          <div v-if="customEntries(team).length" class="fx-cf-row team-cf">
            <span class="cf-prefix">
              <QxcIcon name="data-xg" :size="12" />
              扩展指标
            </span>
            <span
              v-for="cf in customEntries(team)"
              :key="cf.key"
              class="qxc-pill blue tabular"
              :title="cf.aiNote || cf.key"
            >
              <span class="cf-k">{{ cf.label }}</span>
              <b class="cf-v">{{ cf.valueText }}</b>
            </span>
          </div>
        </div>

        <div class="qxc-card group-card">
          <header class="g-head">
            <div class="g-title-wrap">
              <QxcIcon name="studio-time" :size="16" mount="tinted" tone="gold" />
              <h3 class="g-title">近期比赛</h3>
            </div>
            <span class="g-count tabular">{{ teamRecent.length }} 场</span>
          </header>
          <p v-if="!teamRecent.length" class="state-hint-inline">暂无近期比赛记录</p>
          <ul v-else class="fx-list">
            <li v-for="f in teamRecent" :key="f.fixture_id" class="fx-item">
              <div class="fx-row recent-fx">
                <span class="fx-time wide tabular">{{ f.date?.slice(0, 10) || '—' }}</span>
                <span class="r-league">{{ f.league_zh || f.league_name || '—' }}</span>
                <div class="fx-matchup">
                  <span class="fx-team fx-home">{{ f.home_zh || f.home_name }}</span>
                  <span class="fx-score tabular">{{ scoreText(f) }}</span>
                  <span class="fx-team fx-away">{{ f.away_zh || f.away_name }}</span>
                </div>
              </div>
              <div v-if="customEntries(f).length" class="fx-cf-row">
                <span class="cf-prefix">扩展指标</span>
                <span v-for="cf in customEntries(f)" :key="cf.key" class="qxc-pill blue tabular" :title="cf.aiNote || cf.key">
                  <span class="cf-k">{{ cf.label }}</span>
                  <b class="cf-v">{{ cf.valueText }}</b>
                </span>
              </div>
            </li>
          </ul>
        </div>
      </div>

      <div v-if="teamKw && !teamResults.length && !team && !teamErr" class="qxc-card empty-state">
        <QxcIcon name="ui-search" :size="24" mount="tinted" tone="emerald" />
        <span class="es-title">未找到匹配的球队</span>
        <span class="es-desc">换个中英文关键词试试，或确认当前启用数据源包含该球队。</span>
      </div>
      <div v-if="!teamKw && !team" class="qxc-card empty-state">
        <QxcIcon name="data-team-shield" :size="26" mount="tinted" tone="violet" />
        <span class="es-title">输入球队中英文名开始检索</span>
        <span class="es-desc">支持按当前启用的主数据源搜索球队详情、近期战绩与 L1 自定义扩展字段。</span>
      </div>
    </section>
  </div>
</template>

<script setup>
/**
 * 赛事与球队库（FixturesExplorer.vue）：
 * 所属模块：web/src/components/data
 * 主要职责：经 /api/data 取数，支持按日期/联赛查赛程、检索球队，完整展示 L1 custom_fields 扩展指标与一键挂载推演。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import { useChatStore } from '../../stores/chat'
import { sourceLabel } from '../../utils/reportUi'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const props = defineProps({
  isMetered: { type: Boolean, default: false },
})

const router = useRouter()
const app = useAppStore()
const chat = useChatStore()

const API = '/api/data'
const subTab = ref('fixtures')

// 自定义字段字典缓存（用于把 custom_fields 的英文 key 翻译为中文 label + unit）
const fieldDefsMap = ref({})

async function loadFieldDefs() {
  try {
    const rows = await api.get('/api/local-import/custom-fields')
    const map = {}
    for (const r of Array.isArray(rows) ? rows : []) {
      if (r?.key) map[r.key] = r
    }
    fieldDefsMap.value = map
  } catch {
    // 非必须：缺省时直接回退显示原始 key
  }
}

function customEntries(row) {
  const cf = row?.custom_fields
  if (!cf || typeof cf !== 'object' || Array.isArray(cf)) return []
  const list = []
  for (const [k, raw] of Object.entries(cf)) {
    if (raw === null || raw === undefined || raw === '') continue
    const def = fieldDefsMap.value[k] || {}
    const label = String(def.label || k)
    const unit = String(def.unit || '').trim()
    let valStr = typeof raw === 'object' ? JSON.stringify(raw) : String(raw)
    if (def.field_type === 'percent' && !valStr.endsWith('%') && !unit) {
      valStr = `${valStr}%`
    }
    list.push({
      key: k,
      label,
      valueText: unit ? `${valStr} ${unit}` : valStr,
      aiNote: String(def.ai_note || ''),
    })
  }
  return list
}

function sourcePrefix(id) {
  const raw = String(id || '').trim()
  return raw.includes(':') ? raw.slice(0, raw.indexOf(':')) : raw
}

function sourcePillClass(id) {
  const p = sourcePrefix(id)
  if (p === 'demo') return 'violet'
  if (p === 'local') return 'blue'
  if (p === 'qxc' || p === 'qxc_cloud') return 'emerald'
  return 'slate'
}

function sourceBadgeText(id) {
  const p = sourcePrefix(id)
  const zh = sourceLabel(id)
  return p && zh !== p ? `${p} · ${zh}` : zh
}

// ---- 赛程 ----
const today = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
const date = ref(today())
const fixtures = ref([])
const loading = ref(false)
const queriedOnce = ref(false)
const error = ref('')
const errorDetail = ref(null)
const leagueBoxEl = ref(null)
const league = ref(null)
const leagueKw = ref('')
const leagueOpts = ref([])
const startingId = ref('')
const statusFilter = ref('upcoming')
let leagueTimer = 0

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/
const isToday = computed(() => date.value === today())
const isPastDate = computed(() => DATE_RE.test(date.value) && date.value < today())

const isLive = (f) => !['FT', 'AET', 'PEN', 'NS', 'TBD', 'PST', 'CANC', 'ABD', 'AWD', 'WO'].includes(f.status_short)
const isFinished = (f) => ['FT', 'AET', 'PEN'].includes(f.status_short)
const isEnded = (f) => ['FT', 'AET', 'PEN', 'PST', 'CANC', 'ABD', 'AWD', 'WO'].includes(f.status_short)

function statusRank(f) {
  if (isLive(f)) return 0
  if (!isEnded(f)) return 1
  if (isFinished(f)) return 2
  return 3
}

const fixtureCounts = computed(() => {
  const all = fixtures.value.length
  let upcoming = 0
  let finished = 0
  for (const f of fixtures.value) {
    if (isEnded(f)) finished += 1
    else upcoming += 1
  }
  return { all, upcoming, finished }
})

function applyDefaultStatusFilter() {
  if (isPastDate.value || fixtureCounts.value.upcoming === 0) {
    statusFilter.value = 'all'
  } else {
    statusFilter.value = 'upcoming'
  }
}

const fixtureGroups = computed(() => {
  const filtered = fixtures.value.filter((f) => {
    if (statusFilter.value === 'upcoming') return !isEnded(f)
    if (statusFilter.value === 'finished') return isEnded(f)
    return true
  })
  const map = new Map()
  for (const f of filtered) {
    if (!map.has(f.league_id)) {
      map.set(f.league_id, {
        leagueId: f.league_id,
        leagueName: f.league_name,
        leagueZh: f.league_zh,
        round: f.round,
        items: [],
      })
    }
    map.get(f.league_id).items.push(f)
  }
  const groups = [...map.values()]
  for (const g of groups) {
    g.items.sort((a, b) => {
      const dr = statusRank(a) - statusRank(b)
      if (dr !== 0) return dr
      return String(a.kickoff_ts || a.date || '').localeCompare(String(b.kickoff_ts || b.date || ''))
    })
  }
  groups.sort((a, b) => {
    const ra = a.items.reduce((min, f) => Math.min(min, statusRank(f)), 9)
    const rb = b.items.reduce((min, f) => Math.min(min, statusRank(f)), 9)
    return ra - rb
  })
  return groups
})

let fixtureReq = 0
let lastInflightKey = ''
async function loadFixtures() {
  const day = String(date.value || '').trim()
  if (!DATE_RE.test(day) || Number.isNaN(new Date(`${day}T00:00:00`).getTime())) {
    fixtureReq += 1
    lastInflightKey = ''
    loading.value = false
    error.value = ''
    errorDetail.value = null
    fixtures.value = []
    return
  }
  const query = { date: day, limit: 200 }
  if (league.value) query.league_id = league.value.league_id
  const reqKey = JSON.stringify(query)
  if (loading.value && reqKey === lastInflightKey) return
  lastInflightKey = reqKey
  const req = ++fixtureReq
  queriedOnce.value = true
  loading.value = true
  error.value = ''
  errorDetail.value = null
  try {
    const rows = await api.get(`${API}/fixtures`, { query })
    if (req !== fixtureReq) return
    fixtures.value = Array.isArray(rows) ? rows : []
    applyDefaultStatusFilter()
  } catch (e) {
    if (req !== fixtureReq) return
    error.value = e?.msg || '加载失败'
    errorDetail.value = e?.type ? e : null
    fixtures.value = []
  } finally {
    if (req === fixtureReq) {
      loading.value = false
      lastInflightKey = ''
    }
  }
}

function shiftDate(delta) {
  const raw = String(date.value || '').trim()
  const baseStr = DATE_RE.test(raw) ? raw : today()
  let d = new Date(`${baseStr}T00:00:00`)
  if (Number.isNaN(d.getTime())) d = new Date(`${today()}T00:00:00`)
  d.setDate(d.getDate() + delta)
  date.value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  loadFixtures()
}

function goToday() {
  date.value = today()
  loadFixtures()
}

let leagueReq = 0
/** 收起联赛候选浮层并作废未落地的防抖与在途检索结果。 */
function dismissLeagueDropdown() {
  clearTimeout(leagueTimer)
  leagueReq++
  leagueOpts.value = []
}

function onLeagueInput() {
  clearTimeout(leagueTimer)
  if (!leagueKw.value.trim()) {
    leagueReq++
    leagueOpts.value = []
    return
  }
  const req = ++leagueReq
  const kw = leagueKw.value
  leagueTimer = setTimeout(async () => {
    try {
      const rows = await api.get(`${API}/leagues/search`, { query: { keyword: kw } })
      if (req === leagueReq && kw.trim() === leagueKw.value.trim()) {
        leagueOpts.value = Array.isArray(rows) ? rows : []
      }
    } catch {
      if (req === leagueReq) leagueOpts.value = []
    }
  }, 300)
}

function pickLeague(l) {
  dismissLeagueDropdown()
  league.value = l
  leagueKw.value = ''
  loadFixtures()
}

function clearLeague() {
  dismissLeagueDropdown()
  league.value = null
  loadFixtures()
}

async function goAnalyzeFixture(f) {
  if (!f?.fixture_id || app.readonly) return
  startingId.value = f.fixture_id
  try {
    if (!chat.currentId) await chat.createSession({ mode: 'agent' })
    else if (!chat.running && chat.currentMode !== 'agent') await chat.setMode('agent')
    if (chat.currentId) {
      await chat.attachPack(f.fixture_id)
    }
    const home = f.home_zh || f.home_name || '主队'
    const away = f.away_zh || f.away_name || '客队'
    const draft = isFinished(f)
      ? `请结合已加载数据包（含赛果比分与自定义扩展字段），为我做赛后复盘：${home} ${scoreText(f)} ${away}（${f.date || ''}），拆解结果成因、关键数据与赛前预期偏差。`
      : `请结合已加载数据包（含自定义扩展字段），为我分析 ${home} vs ${away}（${f.date || ''}）。`
    chat.setDraft(draft)
    await router.push('/chat')
  } finally {
    startingId.value = ''
  }
}

const fmtTime = (iso) => {
  if (!iso) return '--:--'
  if (String(iso).length <= 10) return String(iso)
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
const scoreText = (f) => (f.status_short === 'NS' || f.home_goals == null ? 'VS' : `${f.home_goals} : ${f.away_goals}`)
const statusText = (f) => ({ FT: '完场', NS: '未开', HT: '中场', AET: '加时', PEN: '点球', PST: '延期', CANC: '取消' }[f.status_short] ?? (f.status_short || '—'))
const statusPillClass = (f) => {
  if (isLive(f)) return 'rose'
  if (isFinished(f)) return 'slate'
  if (f.status_short === 'NS') return 'emerald'
  return 'gold'
}

// ---- 球队 ----
const teamKw = ref('')
const teamResults = ref([])
const teamErr = ref('')
const teamErrDetail = ref(null)
const team = ref(null)
const teamRecent = ref([])
let teamTimer = 0
let teamReq = 0
let teamDetailReq = 0

function onTeamInput() {
  clearTimeout(teamTimer)
  team.value = null
  teamDetailReq += 1
  if (!teamKw.value.trim()) {
    teamResults.value = []
    return
  }
  const req = ++teamReq
  const kw = teamKw.value
  teamTimer = setTimeout(async () => {
    try {
      const rows = await api.get(`${API}/teams/search`, { query: { keyword: kw } })
      if (req === teamReq) teamResults.value = Array.isArray(rows) ? rows : []
    } catch {
      if (req === teamReq) teamResults.value = []
    }
  }, 300)
}

async function loadTeam(id) {
  const req = ++teamDetailReq
  teamErr.value = ''
  teamErrDetail.value = null
  try {
    const [detail, rec] = await Promise.all([
      api.get(`${API}/teams/${encodeURIComponent(id)}`),
      api.get(`${API}/teams/${encodeURIComponent(id)}/recent`, { query: { limit: 8 } }).catch(() => []),
    ])
    if (req !== teamDetailReq) return
    team.value = detail
    teamRecent.value = Array.isArray(rec) ? rec : []
  } catch (e) {
    if (req !== teamDetailReq) return
    team.value = null
    teamRecent.value = []
    teamErr.value = e?.msg || '球队详情加载失败'
    teamErrDetail.value = e?.type ? e : null
  }
}

/** 点击联赛筛选容器外部时收起候选浮层。 */
function onDocMouseDown(e) {
  if (!leagueOpts.value.length) return
  if (leagueBoxEl.value && !leagueBoxEl.value.contains(e.target)) {
    dismissLeagueDropdown()
  }
}

onMounted(() => {
  document.addEventListener('mousedown', onDocMouseDown)
  loadFieldDefs()
  if (!props.isMetered) loadFixtures()
})

onUnmounted(() => {
  clearTimeout(leagueTimer)
  clearTimeout(teamTimer)
  document.removeEventListener('mousedown', onDocMouseDown)
})
</script>

<style scoped>
.explorer {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.exp-bar {
  padding: 12px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.date-capsule {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 6px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  border: 1px solid var(--hairline-strong);
}

.date-step-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: none;
  background: transparent;
  border-radius: var(--r-pill);
  transition: background-color var(--qxc-motion);
}

.date-step-btn:hover {
  background: rgba(11, 22, 35, 0.06);
}

.date-input {
  height: 28px;
  border: none;
  background: transparent;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-1);
  outline: none;
  color-scheme: light;
}

.today-btn {
  color: var(--pitch-700);
  border-color: rgba(5, 150, 105, 0.25);
  background: var(--pitch-50);
}

.league-filter {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.search-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.search-ico {
  position: absolute;
  left: 11px;
  pointer-events: none;
}

.kw-input {
  height: 34px;
  min-width: 210px;
  padding-left: 32px;
  border-radius: var(--r-pill);
  font-size: 13px;
}

.kw-input.wide {
  min-width: 300px;
}

.opts {
  position: absolute;
  top: 40px;
  left: 0;
  min-width: 240px;
  z-index: 30;
  margin: 0;
  padding: 6px;
  list-style: none;
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-lg);
  box-shadow: var(--shadow-hover);
}

.opts li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 10px;
  border-radius: var(--r-sm);
  cursor: pointer;
  font-size: 13px;
}

.opts li:hover {
  background: var(--pitch-50);
  color: var(--pitch-800);
}

.opts em {
  color: var(--ink-3);
  font-style: normal;
  font-size: 11.5px;
}

.chip-x {
  border: none;
  background: none;
  color: inherit;
  padding: 0 2px;
  font-size: 14px;
  line-height: 1;
}

.metered-tip {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: var(--r-lg);
  background: var(--gold-50);
  border: 1px solid rgba(217, 119, 6, 0.22);
  color: var(--gold-700);
  font-size: 13px;
  font-weight: 500;
}

.state-hint {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 32px 16px;
  color: var(--ink-2);
  font-size: 13.5px;
}

.state-hint-inline {
  padding: 20px 0;
  text-align: center;
  color: var(--ink-3);
  font-size: 13px;
  margin: 0;
}

.group-card {
  padding: 14px 18px;
  margin-bottom: 14px;
}

.g-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--hairline);
}

.g-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.g-title {
  margin: 0;
  font-size: 14.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.g-count {
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-3);
}

.fx-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.fx-item {
  padding: 12px 6px;
  border-radius: var(--r-md);
  transition: background-color var(--qxc-motion);
}

.fx-item + .fx-item {
  border-top: 1px solid var(--hairline);
}

.fx-item:hover {
  background: var(--surface-tint);
}

.fx-row {
  display: grid;
  grid-template-columns: 112px minmax(0, 1fr) auto;
  gap: 14px;
  align-items: center;
}

.recent-fx {
  grid-template-columns: 92px 110px minmax(0, 1fr);
}

.fx-time-col {
  display: flex;
  align-items: center;
  gap: 6px;
}

.fx-time {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-2);
}

.fx-status-pill {
  height: 20px;
  padding: 0 7px;
  font-size: 11px;
}

.fx-matchup {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.fx-team {
  font-size: 14px;
  font-weight: 700;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fx-home {
  text-align: right;
}

.fx-away {
  text-align: left;
}

.fx-score {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 56px;
  height: 26px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 12.5px;
  font-weight: 800;
}

.fx-status-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.fx-hidden-hint {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-3);
}

.fx-item.is-finished {
  background: rgba(241, 245, 249, 0.55);
}

.fx-item.is-finished:hover {
  background: rgba(241, 245, 249, 0.85);
}

.fx-item.is-finished .fx-team,
.fx-item.is-finished .fx-time {
  color: var(--ink-2);
}

.fx-review-btn {
  border-color: var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-2);
}

.fx-review-btn:hover:not(:disabled) {
  background: var(--surface-2);
  border-color: var(--hairline-strong);
  color: var(--ink-1);
}

.fx-score.finished {
  background: var(--surface-2);
  color: var(--ink-2);
  border: 1px solid var(--hairline);
}

.fx-score.live {
  background: var(--rose-50);
  color: var(--rose-600);
}

.fx-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.fx-cf-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 8px;
  padding-left: 126px;
}

.team-cf {
  padding-left: 0;
  margin-top: 14px;
}

.cf-prefix {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink-3);
}

.cf-k {
  color: var(--ink-2);
  font-weight: 500;
}

.cf-v {
  color: var(--blue-600);
  font-weight: 700;
}

.qxc-pill.slate {
  background: var(--surface-2);
  color: var(--ink-2);
  border-color: var(--hairline);
}

.team-list-card {
  padding: 8px;
}

.team-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.team-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 12px;
  border-radius: var(--r-md);
  cursor: pointer;
  transition: background-color var(--qxc-motion);
}

.team-item + .team-item {
  border-top: 1px solid var(--hairline);
}

.team-item:hover {
  background: var(--surface-tint);
}

.t-name {
  font-weight: 700;
  color: var(--ink-1);
}

.t-en {
  font-size: 12.5px;
  color: var(--ink-2);
}

.t-country {
  margin-left: auto;
  font-size: 12px;
  color: var(--ink-3);
}

.back-btn {
  margin-bottom: 12px;
}

.t-card {
  padding: 18px 20px;
  margin-bottom: 14px;
}

.t-card-head {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.t-card-head h2 {
  margin: 0 0 2px;
  font-size: 19px;
  font-weight: 800;
  color: var(--ink-1);
}

.t-card-head h2 em {
  font-style: normal;
  font-size: 13.5px;
  color: var(--ink-2);
  font-weight: 500;
  margin-left: 8px;
}

.t-meta {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
}

.t-card-head .qxc-pill {
  margin-left: auto;
}

.xg-strip {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  margin-top: 14px;
}

.xg-chip {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
}

.xg-chip b {
  display: block;
  font-size: 19px;
  font-weight: 800;
  color: var(--pitch-700);
  line-height: 1.2;
}

.xg-chip span {
  font-size: 11.5px;
  color: var(--ink-3);
}

.r-league {
  font-size: 12px;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 820px) {
  .fx-row {
    grid-template-columns: 1fr;
    gap: 8px;
  }
  .recent-fx {
    grid-template-columns: 1fr;
  }
  .fx-actions {
    justify-content: flex-end;
  }
  .fx-cf-row {
    padding-left: 0;
  }
  .kw-input.wide {
    min-width: 220px;
  }
}

@media (max-width: 640px) {
  .team-item {
    flex-wrap: wrap;
    gap: 4px 8px;
  }
  .t-name {
    min-width: 0;
  }
  .t-en {
    flex: 1 1 100%;
    padding-left: 26px;
  }
  .t-country {
    margin-left: 26px;
  }
}
</style>
