<!--
  本地标准足球库、缓存更新频率与订阅式定时预拉取面板（DataCachePolicyPanel.vue）

  所属模块：web/src/components/data
  主要职责：
  1. 展示统一本地标准库（data/football.db）体积、12 张表按 qxc 云端 / local 本地导入拆分条数与缓存命中节流统计；
  2. 支持修改 12 类数据的本地缓存有效时长（分钟/小时/天/永久）及一键清理过期/云端缓存（绝不误删本地导入数据）；
  3. 配置「云端数据订阅式定时预拉取」（默认关闭，关注联赛 + 竞彩场次 + 每日定点 + 赛前 N 小时临场补拉 + 每日点数上限），
     实时展示明码点数估算并支持立即触发一次预拉取。
-->
<template>
  <div class="dcp-wrap">
    <ErrorNotice v-if="errorDetail" compact :error="errorDetail" title="缓存或预拉取操作未完成" />
    <div v-else-if="okMsg" class="ok-banner">
      <QxcIcon name="studio-check" :size="15" />
      <span>{{ okMsg }}</span>
    </div>

    <!-- 1. 标准库总览与安全清理 -->
    <section class="qxc-card dcp-card">
      <div class="card-head-row">
        <QxcIcon name="studio-database" mount="tinted" size="18" />
        <h3>统一本地标准足球库（{{ overview.db_name || 'football.db' }}）</h3>
        <span class="qxc-pill emerald">SQLite WAL</span>
        <span class="qxc-pill slate tabular">{{ fmtSize(overview.db_size_bytes) }}</span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy" @click="loadAll">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>刷新统计</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy" @click="doClear(true)">
          清理过期索引
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm danger-btn" type="button" :disabled="busy" @click="doClear(false)">
          清空云端缓存
        </button>
      </div>
      <p class="card-sub">
        所有从球小策云端拉取的数据与本地导入清洗数据统一按标准表落入本地 SQLite，按 <code>source</code>（<code>qxc</code> / <code>local</code>）隔离存储；清空云端缓存不会影响你自行导入的 <code>local:</code> 数据。
      </p>

      <div class="stat-grid">
        <div class="stat-box">
          <span class="stat-lbl">本地标准库体积</span>
          <b class="stat-val tabular">{{ fmtSize(overview.db_size_bytes) }}</b>
        </div>
        <div class="stat-box">
          <span class="stat-lbl">缓存索引条目</span>
          <b class="stat-val tabular">{{ summary.total_entries ?? 0 }}</b>
          <span class="stat-hint">永久 {{ summary.permanent_entries ?? 0 }} · 过期 {{ summary.expired_entries ?? 0 }}</span>
        </div>
        <div class="stat-box">
          <span class="stat-lbl">累计命中本地缓存</span>
          <b class="stat-val tabular">{{ summary.total_hits ?? 0 }} 次</b>
          <span class="stat-hint">命中走本地，0 点数消耗</span>
        </div>
        <div class="stat-box accent">
          <span class="stat-lbl">累计估算节省点数</span>
          <b class="stat-val tabular">{{ summary.estimated_credits_saved ?? 0 }} 点</b>
          <span class="stat-hint">按开放平台公开单价累计</span>
        </div>
      </div>

      <div class="tbl-grid">
        <div v-for="t in overview.tables || []" :key="t.table" class="tbl-item">
          <div class="tbl-top">
            <span class="tbl-name">{{ t.label }}</span>
            <code class="tbl-code">{{ t.table }}</code>
          </div>
          <div class="tbl-nums tabular">
            <b>{{ t.total }}</b>
            <span class="src-tag">云端 {{ t.qxc }} · 本地 {{ t.local }}</span>
          </div>
        </div>
      </div>
    </section>

    <!-- 2. 分类型缓存更新频率（TTL 设置） -->
    <section class="qxc-card dcp-card">
      <div class="card-head-row">
        <QxcIcon name="studio-time" mount="tinted" size="18" />
        <h3>数据缓存更新频率（TTL 设置）</h3>
        <span class="qxc-pill">支持按分 / 小时 / 天 / 永久单独配置</span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy" @click="resetDefaultTtls">
          恢复默认频率
        </button>
        <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="busy" @click="saveTtls">
          <QxcIcon name="studio-check" :size="13" />
          <span>保存更新频率</span>
        </button>
      </div>
      <p class="card-sub">
        已过期的缓存会在下次查询时自动重拉并覆盖落库；未过期则直接命中本地（0 点数）。保存后既有云端缓存立即按新时长重算有效期。
      </p>

      <div class="table-wrap">
        <table class="qxc-table">
          <thead>
            <tr>
              <th>数据类型</th>
              <th>参考点数</th>
              <th>当前缓存 / 命中</th>
              <th>更新频率</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in overview.types || []" :key="item.key">
              <td>
                <div class="type-name">{{ item.label }}</div>
                <div class="type-desc">{{ item.description }}</div>
              </td>
              <td class="cost-cell">{{ item.cost_note }}</td>
              <td class="tabular">
                <span class="qxc-pill slate">{{ item.entries }} 条</span>
                <span class="hit-sub">命中 {{ item.hits }} 次</span>
              </td>
              <td>
                <div class="ttl-ctrl">
                  <select
                    v-if="ttlDraft[item.key]"
                    v-model="ttlDraft[item.key].unit"
                    class="qxc-input ttl-unit"
                    :aria-label="`${item.label}缓存单位`"
                  >
                    <option value="perm">永久（手动强刷）</option>
                    <option value="day">天</option>
                    <option value="hour">小时</option>
                    <option value="min">分钟</option>
                  </select>
                  <input
                    v-if="ttlDraft[item.key] && ttlDraft[item.key].unit !== 'perm'"
                    v-model.number="ttlDraft[item.key].value"
                    type="number"
                    min="1"
                    :max="maxForUnit(ttlDraft[item.key].unit)"
                    class="qxc-input ttl-num"
                    :aria-label="`${item.label}缓存时长`"
                  />
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 3. 订阅式定时预拉取 + 明码算账 -->
    <section class="qxc-card dcp-card">
      <div class="card-head-row">
        <QxcIcon name="studio-cloud" mount="tinted" size="18" />
        <h3>云端数据订阅式定时预拉取</h3>
        <span class="qxc-pill" :class="prefetchForm.enabled ? 'emerald' : 'gold'">
          {{ prefetchForm.enabled ? '已开启定时预拉' : '默认关闭（防误扣点）' }}
        </span>
        <span class="spacer" />
        <button
          class="switch"
          :class="{ on: prefetchForm.enabled }"
          type="button"
          role="switch"
          :aria-checked="prefetchForm.enabled"
          aria-label="开关云端数据定时预拉取"
          :disabled="busy"
          @click="prefetchForm.enabled = !prefetchForm.enabled"
        ><i /></button>
      </div>
      <p class="card-sub">
        只预拉你订阅的联赛与当日竞彩场次，按每日点数上限硬封顶；开启后定时调度中心每 30 分钟检查到点任务与临场补拉窗口。
      </p>

      <div class="pre-grid">
        <div class="pre-block">
          <h4>1. 拉取节奏与临场补拉</h4>
          <div class="form-row">
            <label class="field-lbl">
              <span>每日预拉时间（北京时间）</span>
              <input v-model="prefetchForm.daily_time" type="time" class="qxc-input sm-input" />
            </label>
            <label class="field-lbl">
              <span>防惊群抖动（分钟）</span>
              <input v-model.number="prefetchForm.jitter_minutes" type="number" min="0" max="60" class="qxc-input num-input" />
            </label>
          </div>
          <div class="form-row">
            <label class="chk-row">
              <input v-model="prefetchForm.prematch_refresh_enabled" type="checkbox" />
              <span>开启赛前临场补拉（按同日复拉半价 25 点计）</span>
            </label>
            <label v-if="prefetchForm.prematch_refresh_enabled" class="field-lbl inline">
              <span>开赛前</span>
              <select v-model.number="prefetchForm.prematch_lead_hours" class="qxc-input sm-select">
                <option :value="1">1 小时</option>
                <option :value="2">2 小时</option>
                <option :value="3">3 小时</option>
                <option :value="4">4 小时</option>
              </select>
              <span>重拉一次</span>
            </label>
          </div>
          <div class="form-row">
            <label class="chk-row">
              <input v-model="prefetchForm.fetch_standings" type="checkbox" />
              <span>同步订阅联赛积分榜（0 点免费）</span>
            </label>
          </div>
          <div class="form-row">
            <label class="chk-row">
              <input v-model="prefetchForm.fetch_match_packs" type="checkbox" />
              <span>预拉单场全景数据包（50 点/场，已含伤停/交锋/指数）</span>
            </label>
          </div>
          <div class="form-row">
            <label class="chk-row" :class="{ muted: prefetchForm.fetch_match_packs }">
              <input v-model="prefetchForm.fetch_injuries" type="checkbox" :disabled="prefetchForm.fetch_match_packs" />
              <span>仅拉取主客队伤停名单（10 点/场，未勾数据包时生效）</span>
            </label>
          </div>
        </div>

        <div class="pre-block">
          <h4>2. 订阅范围（关注联赛与竞彩）</h4>
          <div class="form-row">
            <label class="chk-row">
              <input v-model="prefetchForm.include_lottery" type="checkbox" />
              <span>包含当日竞彩 / 北单场次</span>
            </label>
          </div>

          <div ref="leagueSearchEl" class="league-search-box" @keydown.esc.stop="dismissLeagueDrop">
            <div class="league-input-row">
              <input
                v-model="leagueKw"
                class="qxc-input"
                placeholder="搜联赛添加到订阅（需启用球小策云端或本地数据源）"
                @input="onLeagueInput"
                @keydown.enter.prevent="searchLeaguesNow"
              />
              <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="searchLeaguesNow">
                搜联赛
              </button>
            </div>
            <ul v-if="leagueDrop.length" class="league-drop">
              <li v-for="l in leagueDrop" :key="l.league_id" @mousedown.prevent="addLeague(l)">
                <span>{{ l.name_zh || l.name }}</span>
                <em>{{ l.country || '' }} · {{ l.league_id }}</em>
              </li>
            </ul>
          </div>

          <div class="quick-leagues">
            <span class="ql-lbl">快查常用：</span>
            <button
              v-for="kw in ['英超', '西甲', '德甲', '意甲', '法甲', '欧冠']"
              :key="kw"
              type="button"
              class="qxc-pill quick-btn"
              @click="quickSearchLeague(kw)"
            >+ {{ kw }}</button>
          </div>

          <div v-if="prefetchForm.league_ids.length" class="chip-list">
            <span v-for="lid in prefetchForm.league_ids" :key="lid" class="qxc-pill emerald">
              <span>{{ prefetchForm.league_labels[lid] || lid }}（{{ lid }}）</span>
              <button type="button" class="chip-x" aria-label="移除订阅联赛" @click="removeLeague(lid)">×</button>
            </span>
          </div>
          <p v-else class="hint">尚未添加关注联赛，当前按勾选的竞彩范围预拉取。</p>
        </div>
      </div>

      <!-- 实时点数估算与每日上限 -->
      <div class="budget-panel">
        <div class="budget-main">
          <div class="budget-headline">
            <b>明码点数预算：</b>
            按当前勾选范围，预计每日拉取约 <b class="tabular">{{ localEstimate.estFixtures }}</b> 场 ·
            预计消耗约 <b class="tabular">{{ localEstimate.dailyRaw }}</b> 点/天
            （上限封顶后约 <b class="tabular">{{ localEstimate.effectiveDaily }}</b> 点/天 · 月均约 <b class="tabular">{{ localEstimate.monthly }}</b> 点）
          </div>
          <div class="budget-sub tabular">
            今日已消耗：<b>{{ prefetchMeta.today_credits_used ?? 0 }}</b> / 每日上限 <b>{{ prefetchForm.daily_credit_limit }}</b> 点（超额自动停止当日本地预拉）
          </div>
        </div>
        <div class="budget-inputs">
          <label class="field-lbl">
            <span>单次上限（场）</span>
            <input v-model.number="prefetchForm.max_fixtures_per_run" type="number" min="1" max="60" class="qxc-input num-input" />
          </label>
          <label class="field-lbl">
            <span>每日点数上限</span>
            <input v-model.number="prefetchForm.daily_credit_limit" type="number" min="0" max="50000" step="50" class="qxc-input num-input" />
          </label>
        </div>
      </div>

      <ul v-if="prefetchMeta.estimate?.billing_notes?.length" class="billing-notes">
        <li v-for="(n, idx) in prefetchMeta.estimate.billing_notes" :key="idx">{{ n }}</li>
      </ul>

      <div class="pre-actions">
        <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="busy" @click="savePrefetch">
          <QxcIcon name="studio-check" :size="14" />
          <span>保存预拉取订阅配置</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy" @click="runPrefetchNow">
          <QxcIcon name="ui-refresh" :size="14" />
          <span>{{ runningNow ? '预拉取执行中…' : '立即预拉一次' }}</span>
        </button>
      </div>
    </section>
  </div>
</template>

<script setup>
/**
 * 本地标准足球库（data/football.db）缓存策略与云端订阅式定时预拉取面板。
 */
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { api } from '../../api/client'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'

const busy = ref(false)
const runningNow = ref(false)
const okMsg = ref('')
const errorDetail = ref(null)

const overview = ref({ db_name: 'football.db', db_size_bytes: 0, tables: [], cache_summary: {}, types: [], ttl_minutes: {} })
const summary = computed(() => overview.value.cache_summary || {})
const ttlDraft = reactive({})

const prefetchMeta = ref({ estimate: {}, today_credits_used: 0 })
const prefetchForm = reactive({
  enabled: false,
  daily_time: '09:00',
  jitter_minutes: 10,
  include_lottery: true,
  league_ids: [],
  league_labels: {},
  fetch_standings: true,
  fetch_injuries: true,
  fetch_match_packs: true,
  prematch_refresh_enabled: false,
  prematch_lead_hours: 2,
  daily_credit_limit: 300,
  max_fixtures_per_run: 15,
})

// 联赛搜索下拉与防残留控制
const leagueSearchEl = ref(null)
const leagueKw = ref('')
const leagueDrop = ref([])
let leagueTimer = 0
let leagueToken = 0

function dismissLeagueDrop() {
  clearTimeout(leagueTimer)
  leagueToken++
  leagueDrop.value = []
}

function onLeagueInput() {
  clearTimeout(leagueTimer)
  const kw = leagueKw.value.trim()
  if (!kw) {
    leagueToken++
    leagueDrop.value = []
    return
  }
  leagueTimer = setTimeout(searchLeaguesNow, 280)
}

async function searchLeaguesNow() {
  clearTimeout(leagueTimer)
  const kw = leagueKw.value.trim()
  if (!kw) {
    leagueToken++
    leagueDrop.value = []
    return
  }
  const tk = ++leagueToken
  try {
    const rows = await api.get('/api/data/leagues/search', { query: { keyword: kw, limit: 10 } })
    if (tk !== leagueToken || kw !== leagueKw.value.trim()) return
    leagueDrop.value = Array.isArray(rows) ? rows.filter((x) => x && x.league_id) : []
  } catch {
    if (tk === leagueToken) leagueDrop.value = []
  }
}

function quickSearchLeague(kw) {
  leagueKw.value = kw
  searchLeaguesNow()
}

function addLeague(l) {
  dismissLeagueDrop()
  const lid = String(l.league_id || '').trim()
  if (!lid) return
  if (!prefetchForm.league_ids.includes(lid)) {
    prefetchForm.league_ids.push(lid)
  }
  prefetchForm.league_labels[lid] = l.name_zh || l.name || lid
  leagueKw.value = ''
}

function removeLeague(lid) {
  prefetchForm.league_ids = prefetchForm.league_ids.filter((x) => x !== lid)
}

function onDocMouseDown(e) {
  if (!leagueDrop.value.length) return
  if (leagueSearchEl.value && !leagueSearchEl.value.contains(e.target)) {
    dismissLeagueDrop()
  }
}

function minutesToDraft(minutes) {
  const m = Number(minutes || 0)
  if (!Number.isFinite(m) || m <= 0) return { unit: 'perm', value: 1 }
  if (m % 1440 === 0) return { unit: 'day', value: m / 1440 }
  if (m % 60 === 0) return { unit: 'hour', value: m / 60 }
  return { unit: 'min', value: m }
}

function draftToMinutes(entry) {
  if (!entry || entry.unit === 'perm') return 0
  const val = Math.max(1, Math.round(Number(entry.value || 1)))
  if (entry.unit === 'day') return Math.min(525600, val * 1440)
  if (entry.unit === 'hour') return Math.min(525600, val * 60)
  return Math.min(525600, val)
}

function maxForUnit(unit) {
  if (unit === 'day') return 365
  if (unit === 'hour') return 8760
  return 525600
}

function syncTtlDrafts(types) {
  for (const item of types || []) {
    ttlDraft[item.key] = minutesToDraft(item.ttl_minutes)
  }
}

function syncPrefetchForm(data) {
  const cfg = data?.config || {}
  prefetchForm.enabled = Boolean(cfg.enabled)
  prefetchForm.daily_time = String(cfg.daily_time || '09:00')
  prefetchForm.jitter_minutes = Number(cfg.jitter_minutes ?? 10)
  prefetchForm.include_lottery = cfg.include_lottery !== false
  prefetchForm.league_ids = Array.isArray(cfg.league_ids) ? [...cfg.league_ids] : []
  prefetchForm.league_labels = cfg.league_labels && typeof cfg.league_labels === 'object' ? { ...cfg.league_labels } : {}
  prefetchForm.fetch_standings = cfg.fetch_standings !== false
  prefetchForm.fetch_injuries = cfg.fetch_injuries !== false
  prefetchForm.fetch_match_packs = cfg.fetch_match_packs !== false
  prefetchForm.prematch_refresh_enabled = Boolean(cfg.prematch_refresh_enabled)
  prefetchForm.prematch_lead_hours = Number(cfg.prematch_lead_hours ?? 2)
  prefetchForm.daily_credit_limit = Number(cfg.daily_credit_limit ?? 300)
  prefetchForm.max_fixtures_per_run = Number(cfg.max_fixtures_per_run ?? 15)
  prefetchMeta.value = data || { estimate: {}, today_credits_used: 0 }
}

const localEstimate = computed(() => {
  const estFixtures = (prefetchForm.include_lottery || prefetchForm.league_ids.length)
    ? Math.min(
        Math.max(1, Number(prefetchForm.max_fixtures_per_run || 15)),
        (prefetchForm.include_lottery ? 8 : 0) + prefetchForm.league_ids.length * 3,
      )
    : 0
  let initPer = 0
  let prePer = 0
  if (prefetchForm.fetch_match_packs) {
    initPer = 50
    prePer = prefetchForm.prematch_refresh_enabled ? 25 : 0
  } else if (prefetchForm.fetch_injuries) {
    initPer = 10
    prePer = prefetchForm.prematch_refresh_enabled ? 15 : 0
  }
  const dailyRaw = estFixtures * (initPer + prePer)
  const cap = Math.max(0, Number(prefetchForm.daily_credit_limit || 0))
  const effectiveDaily = Math.min(dailyRaw, cap)
  return {
    estFixtures,
    dailyRaw,
    effectiveDaily,
    monthly: effectiveDaily * 30,
  }
})

function fmtSize(bytes) {
  const n = Number(bytes || 0)
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(2)} MB`
}

async function loadAll() {
  busy.value = true
  errorDetail.value = null
  try {
    const [ov, pf] = await Promise.all([
      api.get('/api/data/cache/overview'),
      api.get('/api/data/prefetch/config'),
    ])
    overview.value = ov || {}
    syncTtlDrafts(ov?.types)
    syncPrefetchForm(pf)
  } catch (e) {
    errorDetail.value = e
  } finally {
    busy.value = false
  }
}

function resetDefaultTtls() {
  syncTtlDrafts((overview.value.types || []).map((t) => ({ ...t, ttl_minutes: t.default_minutes })))
  okMsg.value = '已填入系统默认更新频率，请点击「保存更新频率」使之生效'
}

async function saveTtls() {
  busy.value = true
  okMsg.value = ''
  errorDetail.value = null
  try {
    const payload = {}
    for (const t of overview.value.types || []) {
      payload[t.key] = draftToMinutes(ttlDraft[t.key])
    }
    const res = await api.put('/api/data/cache/policy', { ttl_minutes: payload })
    overview.value = res || overview.value
    syncTtlDrafts(overview.value.types)
    okMsg.value = '已保存各类型缓存更新频率，并同步更新现有缓存有效期'
  } catch (e) {
    errorDetail.value = e
  } finally {
    busy.value = false
  }
}

async function doClear(expiredOnly) {
  if (!expiredOnly && !window.confirm('确认清空全部云端缓存数据？（不会删除你本地导入的数据）')) return
  busy.value = true
  okMsg.value = ''
  errorDetail.value = null
  try {
    const res = await api.post('/api/data/cache/clear', { expired_only: expiredOnly })
    if (res?.overview) {
      overview.value = res.overview
      syncTtlDrafts(overview.value.types)
    }
    okMsg.value = `已清理 ${res?.removed_cache_entries ?? 0} 条缓存索引、${res?.removed_data_rows ?? 0} 条云端数据行`
  } catch (e) {
    errorDetail.value = e
  } finally {
    busy.value = false
  }
}

async function savePrefetch() {
  busy.value = true
  okMsg.value = ''
  errorDetail.value = null
  try {
    const res = await api.put('/api/data/prefetch/config', {
      enabled: prefetchForm.enabled,
      daily_time: prefetchForm.daily_time,
      jitter_minutes: Number(prefetchForm.jitter_minutes ?? 10),
      include_lottery: prefetchForm.include_lottery,
      league_ids: prefetchForm.league_ids,
      league_labels: prefetchForm.league_labels,
      fetch_standings: prefetchForm.fetch_standings,
      fetch_injuries: prefetchForm.fetch_injuries,
      fetch_match_packs: prefetchForm.fetch_match_packs,
      prematch_refresh_enabled: prefetchForm.prematch_refresh_enabled,
      prematch_lead_hours: Number(prefetchForm.prematch_lead_hours ?? 2),
      daily_credit_limit: Number(prefetchForm.daily_credit_limit ?? 300),
      max_fixtures_per_run: Number(prefetchForm.max_fixtures_per_run ?? 15),
    })
    syncPrefetchForm(res)
    okMsg.value = '已保存云端订阅定时预拉取配置（同步至轻量调度中心）'
  } catch (e) {
    errorDetail.value = e
  } finally {
    busy.value = false
  }
}

async function runPrefetchNow() {
  busy.value = true
  runningNow.value = true
  okMsg.value = ''
  errorDetail.value = null
  try {
    const res = await api.post('/api/data/prefetch/run')
    if (res?.ok === false) {
      errorDetail.value = { type: 'PREFETCH_RUN_FAILED', msg: res.error || res.summary || '预拉取未完成' }
    } else {
      okMsg.value = res?.summary || '云端预拉取执行完成'
    }
    await loadAll()
  } catch (e) {
    errorDetail.value = e
  } finally {
    busy.value = false
    runningNow.value = false
  }
}

onMounted(() => {
  document.addEventListener('mousedown', onDocMouseDown)
  loadAll()
})

onBeforeUnmount(() => {
  clearTimeout(leagueTimer)
  document.removeEventListener('mousedown', onDocMouseDown)
})
</script>

<style scoped>
.dcp-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.dcp-card {
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.card-sub {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.65;
}

.ok-banner {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 13px;
  font-weight: 600;
}

.danger-btn:hover {
  color: var(--rose-600, #c2410c);
}

.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px;
}

.stat-box {
  background: var(--surface-tint);
  border-radius: var(--r-md);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.stat-box.accent {
  background: var(--pitch-50);
}

.stat-lbl {
  font-size: 12px;
  color: var(--ink-2);
}

.stat-val {
  font-size: 20px;
  color: var(--ink-1);
}

.stat-hint {
  font-size: 11.5px;
  color: var(--ink-3);
}

.tbl-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 8px;
}

.tbl-item {
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  background: var(--surface-1);
}

.tbl-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.tbl-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink-1);
}

.tbl-code {
  font-size: 11px;
  color: var(--ink-3);
}

.tbl-nums {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 13px;
}

.src-tag {
  font-size: 11.5px;
  color: var(--ink-2);
}

.table-wrap {
  overflow-x: auto;
}

.type-name {
  font-weight: 600;
  color: var(--ink-1);
}

.type-desc {
  font-size: 12px;
  color: var(--ink-3);
  margin-top: 2px;
}

.cost-cell {
  font-size: 12px;
  color: var(--ink-2);
  white-space: nowrap;
}

.hit-sub {
  margin-left: 6px;
  font-size: 12px;
  color: var(--ink-2);
}

.ttl-ctrl {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.ttl-unit {
  width: 140px;
  padding: 5px 8px;
  font-size: 12.5px;
}

.ttl-num {
  width: 78px;
  padding: 5px 8px;
  font-size: 12.5px;
}

.pre-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 14px;
}

.pre-block {
  background: var(--surface-tint);
  border-radius: var(--r-lg);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pre-block h4 {
  margin: 0;
  font-size: 13.5px;
  color: var(--ink-1);
}

.form-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.field-lbl {
  display: inline-flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--ink-2);
}

.field-lbl.inline {
  flex-direction: row;
  align-items: center;
  gap: 6px;
}

.sm-input {
  width: 116px;
  padding: 5px 8px;
}

.sm-select {
  width: 96px;
  padding: 5px 8px;
}

.num-input {
  width: 96px;
  padding: 5px 8px;
}

.chk-row {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ink-1);
  cursor: pointer;
}

.chk-row.muted {
  opacity: 0.55;
  cursor: not-allowed;
}

.league-search-box {
  position: relative;
}

.league-input-row {
  display: flex;
  gap: 8px;
}

.league-drop {
  position: absolute;
  left: 0;
  right: 0;
  top: calc(100% + 4px);
  z-index: 30;
  margin: 0;
  padding: 4px;
  list-style: none;
  background: var(--surface-1);
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  box-shadow: 0 10px 26px rgba(15, 23, 42, 0.12);
  max-height: 220px;
  overflow-y: auto;
}

.league-drop li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 10px;
  border-radius: var(--r-sm);
  cursor: pointer;
  font-size: 13px;
}

.league-drop li:hover {
  background: var(--pitch-50);
}

.league-drop em {
  font-style: normal;
  font-size: 11.5px;
  color: var(--ink-3);
}

.quick-leagues {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.ql-lbl {
  font-size: 12px;
  color: var(--ink-3);
}

.quick-btn {
  cursor: pointer;
  border: 1px solid var(--hairline);
  background: var(--surface-1);
}

.chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip-x {
  border: none;
  background: transparent;
  color: inherit;
  cursor: pointer;
  margin-left: 4px;
  padding: 0 2px;
  font-size: 14px;
  line-height: 1;
}

.hint {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}

.budget-panel {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding: 12px 16px;
  border-radius: var(--r-lg);
  background: var(--pitch-50);
  border: 1px solid color-mix(in srgb, var(--pitch-600) 20%, transparent);
}

.budget-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.budget-headline {
  font-size: 13.5px;
  color: var(--ink-1);
}

.budget-sub {
  font-size: 12px;
  color: var(--ink-2);
}

.budget-inputs {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.billing-notes {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.6;
}

.pre-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.switch {
  width: 40px;
  height: 22px;
  border-radius: 11px;
  border: 1px solid var(--hairline-strong);
  background: var(--hairline-strong);
  position: relative;
  flex-shrink: 0;
  cursor: pointer;
  transition: background var(--qxc-motion);
}
.switch i {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  transition: left var(--qxc-motion);
}
.switch.on {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
}
.switch.on i {
  left: 20px;
}
</style>
