<!--
  冻结修订结算台账（JudgmentsLedger.vue）
  所属模块：web/src/components/review
  主要职责：
  1. 判断台账：按方法命中率 KPI 卡片 + 手动结算 + 冻结新判断（开赛前校验）+ 活跃判断修订（版本链）/撤回；
  2. 归档成果：查看在推演工作区存入的 Markdown 成果、导出下载或删除（含 report.actions 插件插槽）。
-->
<template>
  <div class="jl-wrap">
    <!-- 二级视图切换：判断台账 / 归档成果 -->
    <div class="sub-bar">
      <div class="qxc-seg-track" role="tablist" aria-label="台账子视图">
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'judgments' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'judgments'"
          @click="subTab = 'judgments'"
        >
          <QxcIcon name="studio-target" :size="14" />
          <span>冻结判断台账</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'reports' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'reports'"
          @click="subTab = 'reports'"
        >
          <QxcIcon name="studio-file" :size="14" />
          <span>已归档成果 ({{ reports.length }})</span>
        </button>
      </div>
      <div class="sub-ops">
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="refreshAll">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>刷新</span>
        </button>
      </div>
    </div>

    <!-- ============ 判断台账 ============ -->
    <template v-if="subTab === 'judgments'">
      <!-- 顶部 3~4 列瓷白 KPI 汇总卡 + 手动结算动作卡 -->
      <div class="kpi-grid">
        <div
          v-for="m in review.by_method || []"
          :key="m.method_name"
          class="qxc-card kpi-card"
        >
          <div class="kpi-top">
            <QxcIcon name="result-hit" :size="18" mount="tinted" tone="emerald" />
            <span class="kpi-label">{{ m.method_name || '未分组方法' }}</span>
          </div>
          <p class="kpi-num emerald tabular">{{ fmtRate(m.hit_rate) }}</p>
          <p class="kpi-sub tabular">
            {{ m.hits ?? 0 }} 中 / {{ m.misses ?? 0 }} 失 / {{ m.pushes ?? 0 }} 走 · 共 {{ m.settled ?? 0 }} 场
          </p>
        </div>

        <div class="qxc-card kpi-card">
          <div class="kpi-top">
            <QxcIcon name="studio-time" :size="18" mount="tinted" tone="gold" />
            <span class="kpi-label">待结算判断</span>
          </div>
          <p class="kpi-num gold tabular">{{ review.pending_count ?? 0 }}</p>
          <p class="kpi-sub">未结算的活跃赛前判断</p>
        </div>

        <div class="qxc-card kpi-card settle-card">
          <div class="kpi-top">
            <QxcIcon name="result-perfect" :size="18" mount="tinted" tone="gold" />
            <span class="kpi-label">结算引擎状态</span>
          </div>
          <div class="settle-btn-row">
            <button
              class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill"
              type="button"
              :disabled="settling || app.readonly"
              :title="app.readonly ? app.readonlyHint : '拉取已完赛比分并结算待结算判断'"
              @click="doSettle"
            >
              <QxcIcon name="studio-sync" :size="13" />
              <span>{{ settling ? '结算中…' : '立即手动结算' }}</span>
            </button>
          </div>
          <p class="kpi-sub settle-status">
            <span v-if="settle.interval_minutes > 0">自动：每 {{ settle.interval_minutes }} 分钟</span>
            <span v-else>自动：已关闭（「设置 · 定时任务」可开）</span>
            <template v-if="settle.last_run_at">
              <span> · {{ fmtTime(settle.last_run_at) }}</span>
              <span v-if="settle.last_source === 'manual'">（手动）</span>
              <span v-if="settle.last_result?.settled != null">，结算 {{ settle.last_result.settled }} 条</span>
            </template>
            <span v-else> · 尚未执行</span>
            <span v-if="settle.last_error" class="s-err"> · 上次失败：{{ settle.last_error }}</span>
          </p>
        </div>
      </div>

      <ErrorNotice v-if="listErr" :error="listErrDetail || listErr" title="判断数据操作未完成" />
      <p v-if="okMsg" class="ok-tip">{{ okMsg }}</p>
      <p v-if="review.note" class="note-tip">{{ review.note }}</p>

      <!-- 工具栏：冻结新判断 + 状态筛选 -->
      <div class="toolbar">
        <button
          class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill"
          type="button"
          :disabled="app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="freezeOpen = !freezeOpen"
        >
          <QxcIcon name="studio-plus" :size="14" />
          <span>{{ freezeOpen ? '收起冻结表单' : '冻结赛前判断' }}</span>
        </button>

        <div class="qxc-seg-track filter-track" role="tablist" aria-label="判断状态筛选">
          <button
            v-for="f in STATUS_FILTERS"
            :key="f.key"
            class="qxc-seg-btn"
            :class="{ 'is-active': statusFilter === f.key }"
            type="button"
            @click="statusFilter = f.key"
          >{{ f.label }}</button>
        </div>
      </div>

      <!-- 冻结新判断表单 -->
      <div v-if="freezeOpen" class="qxc-card freeze-form">
        <div class="f-row">
          <input
            v-model.trim="freezeForm.fixture_id"
            class="qxc-input small-id"
            type="text"
            placeholder="赛事 ID（如 demo:10001）"
          />
          <button class="qxc-btn qxc-btn-sm" type="button" :disabled="!freezeForm.fixture_id" @click="lookupFixture">
            <QxcIcon name="ui-search" :size="13" />
            <span>核对比赛</span>
          </button>
          <span v-if="fixtureInfo" class="f-match">
            {{ fixtureInfo.home_zh || fixtureInfo.home_name }} vs {{ fixtureInfo.away_zh || fixtureInfo.away_name }}
            <span class="qxc-pill slate">{{ fixtureInfo.status_short || '未开赛' }}</span>
          </span>
          <ErrorNotice
            v-else-if="fixtureErr"
            class="f-notice"
            compact
            :error="fixtureErrDetail || fixtureErr"
            title="比赛核对失败"
          />
          <span v-if="freezeHint" class="f-err">{{ freezeHint }}</span>
        </div>

        <div class="f-row">
          <select v-model="freezeForm.direction" class="qxc-select">
            <option value="home_win">主胜</option>
            <option value="draw">平局</option>
            <option value="away_win">客胜</option>
            <option value="home_unbeaten">主队不败</option>
            <option value="away_unbeaten">客队不败</option>
            <option value="over">大球</option>
            <option value="under">小球</option>
          </select>
          <input
            v-if="freezeForm.direction === 'over' || freezeForm.direction === 'under'"
            v-model.number="freezeForm.line"
            class="qxc-input small-num"
            type="number"
            step="0.25"
            placeholder="分界值 如 2.5"
          />
          <select v-model="freezeForm.confidence" class="qxc-select">
            <option value="low">把握度：低</option>
            <option value="medium">把握度：中</option>
            <option value="high">把握度：高</option>
          </select>
          <input v-model.trim="freezeForm.method_name" class="qxc-input" placeholder="方法名（可选）" />
        </div>

        <textarea
          v-model="freezeForm.note"
          class="qxc-textarea f-textarea"
          rows="2"
          placeholder="判断依据（关键数据与研判理由）"
        ></textarea>

        <div class="f-row">
          <button
            class="qxc-btn qxc-btn-primary"
            type="button"
            :disabled="!canFreeze || freezing || app.readonly"
            @click="doFreeze"
          >
            <QxcIcon name="studio-check" :size="14" />
            <span>{{ freezing ? '冻结中…' : '确认冻结（不可覆盖）' }}</span>
          </button>
          <ErrorNotice
            v-if="freezeErr"
            class="f-notice"
            compact
            :error="freezeErrDetail || freezeErr"
            title="冻结失败"
          />
        </div>
      </div>

      <!-- 判断台账列表 -->
      <div v-if="filteredJudgments.length" class="qxc-card table-card">
        <div class="table-wrap">
          <table class="qxc-table">
            <thead>
              <tr>
                <th>比赛</th>
                <th>方向 / 把握度</th>
                <th>方法</th>
                <th>状态 / 结果</th>
                <th>版本与时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <template v-for="j in filteredJudgments" :key="j.id">
                <tr>
                  <td>
                    <div class="j-match-cell">
                      <b>{{ j.match_label || j.fixture_id || '暂无名称' }}</b>
                      <code v-if="j.fixture_id" class="j-fid">{{ j.fixture_id }}</code>
                    </div>
                  </td>
                  <td>
                    <div class="j-dir-wrap">
                      <span class="qxc-pill emerald">{{ dirText(j) }}</span>
                      <span v-if="j.confidence" class="qxc-pill slate">{{ confText(j.confidence) }}</span>
                    </div>
                  </td>
                  <td>{{ j.method_name || '暂无' }}</td>
                  <td>
                    <span class="qxc-pill" :class="outcomePillClass(j)">
                      <QxcIcon v-if="j.outcome === 'hit'" name="result-hit" :size="12" />
                      <QxcIcon v-else-if="j.outcome === 'miss'" name="result-miss" :size="12" />
                      <span>{{ outcomeText(j) }}</span>
                    </span>
                  </td>
                  <td class="num">
                    <span class="j-ver">v{{ j.version || 1 }}</span>
                    <span class="j-time">{{ fmtTime(j.created_at) }}</span>
                  </td>
                  <td>
                    <div class="j-ops">
                      <button
                        v-if="j.status === 'active' && !j.outcome"
                        class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                        type="button"
                        :disabled="app.readonly"
                        @click="openRevise(j)"
                      >
                        <QxcIcon name="studio-edit" :size="13" />
                        <span>修订</span>
                      </button>
                      <button
                        v-if="j.status === 'active' && !j.outcome"
                        class="qxc-btn qxc-btn-danger qxc-btn-sm"
                        type="button"
                        :disabled="app.readonly"
                        @click="withdraw(j)"
                      >撤回</button>
                      <span v-else class="j-locked">已留痕</span>
                    </div>
                  </td>
                </tr>
                <tr v-if="j.note" class="note-row">
                  <td colspan="6">
                    <p class="j-note">依据：{{ j.note }}</p>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
      </div>

      <div v-else class="qxc-card empty-state">
        <QxcIcon name="data-backtest" :size="26" mount="tinted" tone="violet" />
        <span class="es-title">暂无判断记录</span>
        <span class="es-desc">在推演工作区生成报告后可一键冻结赛前判断，或点击上方「冻结赛前判断」记录。</span>
      </div>
    </template>

    <!-- ============ 归档成果 ============ -->
    <template v-else>
      <ErrorNotice v-if="reportErr" :error="reportErrDetail || reportErr" title="成果归档读取失败" />
      <ul v-if="reports.length" class="report-list">
        <li v-for="r in reports" :key="r.id" class="qxc-card report-item">
          <div class="item-main" @click="toggleReport(r)">
            <QxcIcon name="studio-file" :size="18" mount="tinted" tone="blue" />
            <span class="r-title">{{ r.title }}</span>
            <span class="r-meta tabular">{{ fmtTime(r.created_at) }}</span>
            <span v-if="r.exported_at" class="qxc-pill emerald">已导出</span>
            <QxcIcon :name="openReport?.id === r.id ? 'studio-chevron-down' : 'studio-chevron-right'" :size="14" />
          </div>
          <div v-if="openReport?.id === r.id" class="detail">
            <pre class="md">{{ openReport.content_md }}</pre>
            <div class="actions">
              <a class="qxc-btn qxc-btn-sm" :href="apiUrl(`/api/review/reports/${r.id}/export`)" download>
                <QxcIcon name="studio-download" :size="13" />
                <span>导出 MD</span>
              </a>
              <button
                class="qxc-btn qxc-btn-danger qxc-btn-sm"
                type="button"
                :disabled="app.readonly"
                @click="deleteReport(r)"
              >
                <QxcIcon name="studio-trash" :size="13" />
                <span>删除</span>
              </button>
              <PluginSlot name="report.actions" />
            </div>
          </div>
        </li>
      </ul>
      <div v-else-if="!reportErr" class="qxc-card empty-state">
        <QxcIcon name="studio-file" :size="26" mount="tinted" tone="blue" />
        <span class="es-title">暂无归档成果</span>
        <span class="es-desc">在推演工作区的研究报告操作栏点击「存入复盘归档」，即可沉淀至此处。</span>
      </div>
    </template>

    <!-- 修订判断弹窗 -->
    <div v-if="reviseTarget" class="qxc-modal-mask" @click.self="reviseTarget = null">
      <div class="qxc-modal-card dialog">
        <div class="dialog-head">
          <QxcIcon name="studio-edit" :size="18" mount="tinted" tone="blue" />
          <div>
            <h3>修订判断：{{ reviseTarget.match_label || reviseTarget.fixture_id }}</h3>
            <p class="dialog-sub">
              原版本（v{{ reviseTarget.version || 1 }}）将标记为「已被修订」并保留历史链路，同时生成新活跃版本。
            </p>
          </div>
        </div>
        <div class="f-row">
          <label class="f-col">
            <span>研判方向</span>
            <select v-model="reviseForm.direction" class="qxc-select">
              <option value="home_win">主胜</option>
              <option value="draw">平局</option>
              <option value="away_win">客胜</option>
              <option value="home_unbeaten">主队不败</option>
              <option value="away_unbeaten">客队不败</option>
              <option value="over">大球</option>
              <option value="under">小球</option>
            </select>
          </label>
          <label v-if="reviseForm.direction === 'over' || reviseForm.direction === 'under'" class="f-col">
            <span>分界值</span>
            <input v-model.number="reviseForm.line" class="qxc-input" type="number" step="0.25" placeholder="2.5" />
          </label>
          <label class="f-col">
            <span>把握度</span>
            <select v-model="reviseForm.confidence" class="qxc-select">
              <option value="low">低</option>
              <option value="medium">中</option>
              <option value="high">高</option>
            </select>
          </label>
        </div>
        <label class="f-col">
          <span>修订理由 / 新依据</span>
          <textarea v-model="reviseForm.note" class="qxc-textarea f-textarea" rows="3" placeholder="说明本次修订原因"></textarea>
        </label>
        <ErrorNotice v-if="reviseErr" compact :error="reviseErrDetail || reviseErr" title="修订失败" />
        <div class="d-ops">
          <button class="qxc-btn qxc-btn-ghost" type="button" @click="reviseTarget = null">取消</button>
          <button class="qxc-btn qxc-btn-primary" type="button" :disabled="revising" @click="doRevise">
            <QxcIcon name="studio-check" :size="14" />
            <span>{{ revising ? '提交中…' : '确认生成新版本' }}</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 冻结修订结算台账组件（JudgmentsLedger.vue）：
 * 所属模块：web/src/components/review
 * 主要职责：承载判断冻结、版本修订、撤回、手动结算与已归档成果管理。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { api, apiUrl } from '../../api/client'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'
import PluginSlot from '../../plugin-host/PluginSlot.vue'

const API = '/api/review'
const app = useAppStore()

const subTab = ref('judgments')
const okMsg = ref('')

// ---- 判断台账 ----
const judgments = ref([])
const review = ref({})
const settle = ref({})
const settling = ref(false)
const listErr = ref('')
const listErrDetail = ref(null)
const statusFilter = ref('all')

const STATUS_FILTERS = [
  { key: 'all', label: '全部' },
  { key: 'active', label: '待结算' },
  { key: 'settled', label: '已结算' },
  { key: 'superseded', label: '已被修订' },
  { key: 'withdrawn', label: '已撤回' },
]

const filteredJudgments = computed(() => {
  const list = judgments.value
  if (statusFilter.value === 'all') return list
  if (statusFilter.value === 'active') return list.filter((j) => j.status === 'active' && !j.outcome)
  if (statusFilter.value === 'settled') return list.filter((j) => !!j.outcome)
  return list.filter((j) => j.status === statusFilter.value)
})

async function loadJudgments() {
  try {
    const [rows, stat] = await Promise.all([
      api.get(`${API}/judgments`, { query: { limit: 100 } }),
      api.get(`${API}/judgments/review`).catch(() => ({})),
    ])
    judgments.value = Array.isArray(rows) ? rows : []
    review.value = stat || {}
    listErr.value = ''
    listErrDetail.value = null
  } catch (e) {
    judgments.value = []
    review.value = {}
    listErr.value = e?.msg || '判断数据加载失败'
    listErrDetail.value = e?.type ? e : null
  }
}

async function loadSettleStatus() {
  try {
    settle.value = await api.get(`${API}/judgments/settle/status`)
  } catch {
    settle.value = {}
  }
}

async function doSettle() {
  if (app.readonly) return
  settling.value = true
  okMsg.value = ''
  listErr.value = ''
  listErrDetail.value = null
  try {
    const d = await api.post(`${API}/judgments/settle`, null, { query: { limit: 100 } })
    okMsg.value = d?.settled > 0 ? `结算完成：共结算 ${d.settled} 条判断` : '结算检查完成，暂无需要新结算的场次'
    await Promise.all([loadJudgments(), loadSettleStatus()])
    await app.refreshMetrics?.()
  } catch (e) {
    listErr.value = e?.msg || '结算失败'
    listErrDetail.value = e?.type ? e : null
  } finally {
    settling.value = false
  }
}

async function withdraw(j) {
  if (app.readonly) return
  if (!window.confirm(`撤回「${j.match_label || j.fixture_id}」的 ${dirText(j)} 判断？（保留记录但不计入命中率）`)) return
  okMsg.value = ''
  try {
    await api.post(`${API}/judgments/${j.id}/withdraw`)
    okMsg.value = '已撤回该条判断'
    await loadJudgments()
    await app.refreshMetrics?.()
  } catch (e) {
    listErr.value = e?.msg || '撤回失败'
    listErrDetail.value = e?.type ? e : null
  }
}

// ---- 冻结判断 ----
const freezeOpen = ref(false)
const freezing = ref(false)
const freezeErr = ref('')
const freezeErrDetail = ref(null)
const freezeForm = ref({
  fixture_id: '',
  direction: 'home_win',
  line: null,
  confidence: 'medium',
  method_name: '',
  note: '',
})
const fixtureInfo = ref(null)
const fixtureErr = ref('')
const fixtureErrDetail = ref(null)
const checkedFixtureId = ref(null)

watch(() => freezeForm.value.fixture_id, (v) => {
  if (checkedFixtureId.value !== null && String(v || '').trim() !== String(checkedFixtureId.value)) {
    fixtureInfo.value = null
    fixtureErr.value = ''
    fixtureErrDetail.value = null
  }
})

const canFreeze = computed(() => {
  const f = fixtureInfo.value
  if (!f) return false
  if (['FT', 'AET', 'PEN'].includes(f.status_short)) return false
  const ts = f.timestamp ?? (f.date ? Math.floor(new Date(f.date).getTime() / 1000) : null)
  if (ts && ts <= Math.floor(Date.now() / 1000)) return false
  return true
})

const freezeHint = computed(() => {
  const f = fixtureInfo.value
  if (!f || canFreeze.value) return ''
  if (['FT', 'AET', 'PEN'].includes(f.status_short)) return '该场比赛已完赛，不能补记赛前判断'
  return '该场比赛已开赛，冻结必须在开赛前完成'
})

async function lookupFixture() {
  fixtureErr.value = ''
  fixtureErrDetail.value = null
  fixtureInfo.value = null
  checkedFixtureId.value = null
  const wanted = String(freezeForm.value.fixture_id || '').trim()
  if (!wanted) return
  try {
    const detail = await api.get(`/api/data/fixtures/${encodeURIComponent(wanted)}`)
    if (String(freezeForm.value.fixture_id || '').trim() !== wanted) return
    fixtureInfo.value = detail
    checkedFixtureId.value = wanted
  } catch (e) {
    if (String(freezeForm.value.fixture_id || '').trim() !== wanted) return
    fixtureErr.value = e?.msg || '比赛核对失败'
    fixtureErrDetail.value = e?.type ? e : null
  }
}

async function doFreeze() {
  if (app.readonly) return
  if (checkedFixtureId.value === null || String(freezeForm.value.fixture_id || '').trim() !== String(checkedFixtureId.value)) {
    freezeErr.value = '请先点击「核对比赛」确认对手与开赛状态，再冻结'
    return
  }
  freezing.value = true
  freezeErr.value = ''
  freezeErrDetail.value = null
  okMsg.value = ''
  try {
    const body = { ...freezeForm.value }
    if (!body.method_name) delete body.method_name
    if (body.line == null || body.line === '') delete body.line
    await api.post(`${API}/judgments/freeze`, body)
    freezeOpen.value = false
    freezeForm.value = { fixture_id: '', direction: 'home_win', line: null, confidence: 'medium', method_name: '', note: '' }
    fixtureInfo.value = null
    checkedFixtureId.value = null
    okMsg.value = '赛前判断已冻结留痕'
    await loadJudgments()
    await app.refreshMetrics?.()
  } catch (e) {
    freezeErr.value = e?.msg || '冻结失败'
    freezeErrDetail.value = e?.type ? e : null
  } finally {
    freezing.value = false
  }
}

// ---- 修订判断 ----
const reviseTarget = ref(null)
const revising = ref(false)
const reviseErr = ref('')
const reviseErrDetail = ref(null)
const reviseForm = ref({ direction: 'home_win', line: null, confidence: 'medium', note: '' })

function openRevise(j) {
  reviseTarget.value = j
  reviseErr.value = ''
  reviseErrDetail.value = null
  reviseForm.value = {
    direction: j.direction || 'home_win',
    line: j.line ?? null,
    confidence: j.confidence || 'medium',
    note: j.note || '',
  }
}

async function doRevise() {
  if (!reviseTarget.value || app.readonly) return
  revising.value = true
  reviseErr.value = ''
  reviseErrDetail.value = null
  okMsg.value = ''
  try {
    const body = { ...reviseForm.value }
    if (body.direction !== 'over' && body.direction !== 'under') body.line = null
    await api.post(`${API}/judgments/${reviseTarget.value.id}/revise`, body)
    reviseTarget.value = null
    okMsg.value = '已生成新版本判断，旧版本已保留为「已被修订」'
    await loadJudgments()
    await app.refreshMetrics?.()
  } catch (e) {
    reviseErr.value = e?.msg || '修订失败'
    reviseErrDetail.value = e?.type ? e : null
  } finally {
    revising.value = false
  }
}

// ---- 归档成果 ----
const reports = ref([])
const openReport = ref(null)
const reportErr = ref('')
const reportErrDetail = ref(null)

async function loadReports() {
  try {
    const rows = await api.get(`${API}/reports`)
    reports.value = Array.isArray(rows) ? rows : []
    reportErr.value = ''
    reportErrDetail.value = null
  } catch (e) {
    reports.value = []
    reportErr.value = e?.msg || '成果列表加载失败'
    reportErrDetail.value = e?.type ? e : null
  }
}

async function toggleReport(r) {
  if (openReport.value?.id === r.id) {
    openReport.value = null
    return
  }
  try {
    openReport.value = await api.get(`${API}/reports/${r.id}`)
    reportErr.value = ''
    reportErrDetail.value = null
  } catch (e) {
    openReport.value = null
    reportErr.value = e?.msg || '成果详情加载失败'
    reportErrDetail.value = e?.type ? e : null
  }
}

async function deleteReport(r) {
  if (app.readonly) return
  if (!window.confirm(`删除归档成果「${r.title}」？`)) return
  try {
    await api.del(`${API}/reports/${r.id}`)
    openReport.value = null
    await loadReports()
  } catch (e) {
    reportErr.value = e?.msg || '成果删除失败'
    reportErrDetail.value = e?.type ? e : null
  }
}

async function refreshAll() {
  await Promise.all([loadJudgments(), loadSettleStatus(), loadReports()])
}

// ---- 格式化 ----
const DIR_TEXT = {
  home_win: '主胜',
  draw: '平局',
  away_win: '客胜',
  home_unbeaten: '主不败',
  away_unbeaten: '客不败',
  over: '大球',
  under: '小球',
  custom: '自定义',
}
const CONF_TEXT = { low: '低把握', medium: '中把握', high: '高把握' }
const dirText = (j) => `${DIR_TEXT[j.direction] || j.direction}${j.line != null ? ` ${j.line}` : ''}`
const confText = (c) => CONF_TEXT[c] || c

function outcomeText(j) {
  if (j.outcome === 'hit') return '命中'
  if (j.outcome === 'miss') return '未中'
  if (j.outcome === 'push') return '走水'
  if (j.outcome === 'void') return '作废'
  if (j.status === 'withdrawn') return '已撤回'
  if (j.status === 'superseded') return '已被修订'
  return '待结算'
}

function outcomePillClass(j) {
  if (j.outcome === 'hit') return 'emerald'
  if (j.outcome === 'miss') return 'rose'
  if (j.outcome === 'push' || j.outcome === 'void') return 'blue'
  if (j.status === 'superseded' || j.status === 'withdrawn') return 'slate'
  return 'gold'
}

function fmtTime(ts) {
  if (!ts) return '暂无'
  const d = new Date(typeof ts === 'number' ? ts * 1000 : ts)
  if (Number.isNaN(d.getTime())) return '暂无'
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function fmtRate(r) {
  return r == null ? '暂无' : `${(Number(r) * 100).toFixed(1)}%`
}

onMounted(() => {
  refreshAll()
})
</script>

<style scoped>
.jl-wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sub-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px;
}

.kpi-card {
  padding: 15px 18px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.kpi-top {
  display: flex;
  align-items: center;
  gap: 8px;
}

.kpi-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-2);
}

.kpi-num {
  margin: 2px 0 0;
  font-size: 26px;
  font-weight: 800;
  color: var(--ink-1);
  line-height: 1.15;
}

.kpi-num.emerald {
  color: var(--pitch-700);
}

.kpi-num.gold {
  color: var(--gold-600);
}

.kpi-sub {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}

.settle-btn-row {
  margin-top: 2px;
}

.settle-status {
  line-height: 1.5;
}

.s-err {
  color: var(--rose-600);
}

.note-tip {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}

.ok-tip {
  margin: 0;
  padding: 9px 14px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 13px;
  font-weight: 600;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.filter-track .qxc-seg-btn {
  height: 28px;
  padding: 0 12px;
  font-size: 12px;
}

.freeze-form {
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.f-row {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.small-id {
  width: 200px;
}

.small-num {
  width: 130px;
}

.f-textarea {
  width: 100%;
  resize: vertical;
}

.f-match {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 700;
  color: var(--ink-1);
}

.f-err {
  color: var(--rose-600);
  font-size: 12.5px;
}

.f-notice {
  flex: 1 1 100%;
  margin: 2px 0 0;
}

.table-card {
  padding: 6px 14px;
}

.table-wrap {
  overflow-x: auto;
}

.j-match-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.j-fid {
  font-size: 11px;
  color: var(--ink-3);
}

.j-dir-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.qxc-pill.slate {
  background: var(--surface-2);
  color: var(--ink-2);
  border-color: var(--hairline);
}

.j-ver {
  font-weight: 700;
  margin-right: 6px;
}

.j-time {
  font-size: 12px;
  color: var(--ink-2);
}

.j-ops {
  display: flex;
  gap: 6px;
  align-items: center;
}

.j-locked {
  font-size: 12px;
  color: var(--ink-3);
}

.note-row td {
  padding-top: 4px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--hairline);
  background: var(--surface-tint);
}

.j-note {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
}

.report-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.report-item {
  overflow: hidden;
}

.item-main {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 13px 16px;
  cursor: pointer;
  transition: background-color var(--qxc-motion);
}

.item-main:hover {
  background: var(--surface-tint);
}

.r-title {
  font-weight: 700;
  color: var(--ink-1);
  flex: 1;
}

.r-meta {
  font-size: 12px;
  color: var(--ink-3);
}

.detail {
  border-top: 1px solid var(--hairline);
  padding: 14px 16px;
  background: var(--surface-tint);
}

.md {
  background: var(--surface);
  border-radius: var(--r-md);
  padding: 12px 14px;
  max-height: 360px;
  overflow: auto;
  white-space: pre-wrap;
  font-size: 13px;
  margin: 0 0 12px;
}

.actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  flex-wrap: wrap;
}

.dialog {
  width: 540px;
  max-width: 100%;
  padding: 20px 22px;
  gap: 14px;
}

.dialog-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.dialog-head h3 {
  margin: 0 0 3px;
  font-size: 16px;
  font-weight: 800;
}

.dialog-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.f-col {
  display: flex;
  flex-direction: column;
  gap: 5px;
  flex: 1;
  min-width: 120px;
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
}

.d-ops {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}
</style>
