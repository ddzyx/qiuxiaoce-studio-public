<!--
  Token 与点数账本面板（UsageLedgerPanel.vue）
  所属模块：web/src/components/review
  主要职责：
  1. 展示开放平台账户点数余额与套餐状态（显式刷新，不自动外发）；
  2. 展示「球小策 API 点数消耗日志」（今日消耗、缓存省点、按会话/来源排行、逐次接口流水与跳转会话）；
  3. 从 MCP 账本聚合近 7/30/90 天模型 Token 消耗、估算费用与计价状态。
-->
<template>
  <div class="ul-wrap">
    <!-- 点数与账户余额卡 -->
    <section class="qxc-card panel-card">
      <div class="card-head-row">
        <QxcIcon name="points-coin" :size="18" mount="tinted" tone="gold" />
        <h3>点数与数据源额度</h3>
        <span class="qxc-pill" :class="auth.linked ? 'emerald' : 'slate'">
          {{ auth.linked ? '已绑定球小策账号' : '未登录' }}
        </span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="router.push('/settings?tab=datasource')">
          <span>数据源设置</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="creditsBusy" @click="refreshCredits">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>{{ creditsBusy ? '查询中…' : '刷新点数余额' }}</span>
        </button>
      </div>
      <p class="card-sub">
        云端数据源按账号点数计费（1 元 = 100 点，单场全景包首拉 50 点/场，基础查询 2~5 点/次，命中本地标准库缓存或免费接口 0 点），不自动查询外部计费接口。
      </p>

      <!-- 4 列瓷白数据卡 -->
      <div class="kpi-grid">
        <div class="qxc-card-soft kpi-card">
          <div class="kpi-top">
            <QxcIcon name="points-coin" :size="17" mount="tinted" tone="gold" />
            <span class="kpi-label">账号点数余额</span>
          </div>
          <b class="kpi-val gold tabular">
            {{ auth.linked && auth.profile.creator_credits != null ? auth.profile.creator_credits : (cloudInfo?.credits_remaining ?? '暂无') }}
          </b>
        </div>

        <div class="qxc-card-soft kpi-card">
          <div class="kpi-top">
            <QxcIcon name="studio-cloud" :size="17" mount="tinted" tone="blue" />
            <span class="kpi-label">数据服务剩余额度</span>
          </div>
          <b class="kpi-val tabular">
            {{ cloudInfo?.credits_remaining != null ? cloudInfo.credits_remaining : '暂无' }}
          </b>
        </div>

        <div class="qxc-card-soft kpi-card">
          <div class="kpi-top">
            <QxcIcon name="studio-key" :size="17" mount="tinted" tone="gold" />
            <span class="kpi-label">数据密钥</span>
          </div>
          <b class="kpi-val sm-val mono">{{ cloudInfo?.api_key_mask || '暂无' }}</b>
        </div>

        <div class="qxc-card-soft kpi-card">
          <div class="kpi-top">
            <QxcIcon name="studio-time" :size="17" mount="tinted" tone="emerald" />
            <span class="kpi-label">额度有效期</span>
          </div>
          <b class="kpi-val sm-val tabular">{{ cloudInfo?.credits_expire_at || '暂无' }}</b>
        </div>
      </div>
    </section>

    <!-- 球小策 API 点数消耗日志（按天 / 按会话 / 逐次接口流水） -->
    <section class="qxc-card panel-card">
      <div class="card-head-row">
        <QxcIcon name="studio-database" :size="18" mount="tinted" tone="gold" />
        <h3>球小策 API 点数消耗日志</h3>
        <span v-if="creditSummary?.today_cn" class="qxc-pill slate tabular">{{ creditSummary.today_cn }}</span>
        <span class="spacer" />
        <div class="qxc-seg-track range-track" role="tablist" aria-label="点数日志统计周期">
          <button
            v-for="opt in CREDIT_RANGES"
            :key="opt.key"
            class="qxc-seg-btn"
            :class="{ 'is-active': creditRange === opt.key }"
            type="button"
            @click="changeCreditRange(opt.key)"
          >{{ opt.label }}</button>
        </div>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="creditLoading" @click="loadCredits()">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>刷新</span>
        </button>
      </div>
      <p class="card-sub">
        记录本地每次调用球小策云端数据接口的实扣点数、归属推演会话及本地缓存省点（纯本地读取，不消耗额外额度）。
      </p>

      <ErrorNotice v-if="creditError" compact :error="creditErrorDetail || creditError" title="点数日志读取失败" />

      <template v-else>
        <!-- 4 列瓷白点数 KPI 卡 -->
        <div class="kpi-grid">
          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="points-coin" :size="17" mount="tinted" tone="gold" />
              <span class="kpi-label">今日消耗点数</span>
            </div>
            <b class="kpi-val gold tabular">{{ creditToday.credits_charged ?? 0 }} 点</b>
            <span class="kpi-sub tabular">实扣 {{ creditToday.paid_calls ?? 0 }} 次 · 共 {{ creditToday.total_calls ?? 0 }} 次调用</span>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="result-hit" :size="17" mount="tinted" tone="emerald" />
              <span class="kpi-label">今日缓存省点</span>
            </div>
            <b class="kpi-val emerald tabular">{{ creditToday.credits_saved ?? 0 }} 点</b>
            <span class="kpi-sub tabular">缓存命中 {{ creditToday.cache_hits ?? 0 }} 次 · 免费 {{ creditToday.free_calls ?? 0 }} 次</span>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="studio-chat" :size="17" mount="tinted" tone="blue" />
              <span class="kpi-label">今日涉及会话</span>
            </div>
            <b class="kpi-val tabular">{{ creditToday.session_count ?? 0 }} 个</b>
            <span class="kpi-sub tabular">周期内非会话调用源 {{ creditRangeSummary.non_session_sources ?? 0 }} 类</span>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="studio-time" :size="17" mount="tinted" tone="violet" />
              <span class="kpi-label">{{ currentCreditRangeLabel }}累计消耗</span>
            </div>
            <b class="kpi-val tabular">{{ creditRangeSummary.credits_charged ?? 0 }} 点</b>
            <span class="kpi-sub tabular">省 {{ creditRangeSummary.credits_saved ?? 0 }} 点 · 共 {{ creditRangeSummary.total_calls ?? 0 }} 次</span>
          </div>
        </div>

        <p v-if="creditLoading && !creditSummary" class="hint">正在加载 API 点数消耗日志…</p>

        <!-- 按会话 / 来源消耗统计 -->
        <div v-else-if="creditBySession.length" class="sub-section first-sub">
          <div class="sub-head-row">
            <h4>按会话 / 来源消耗排行（{{ currentCreditRangeLabel }}）</h4>
            <span class="hint-inline">点击「筛看明细」可定位到该会话的逐次接口流水</span>
          </div>
          <div class="table-wrap">
            <table class="qxc-table">
              <thead>
                <tr>
                  <th>归属会话 / 来源</th>
                  <th>消耗点数</th>
                  <th>缓存省点</th>
                  <th>调用次数（扣点/缓存/总）</th>
                  <th>最近调用</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(row, idx) in creditBySession"
                  :key="row.session_id ? `s-${row.session_id}` : `c-${row.caller || idx}`"
                  :class="{ 'row-selected': isRowSelected(row) }"
                >
                  <td>
                    <div class="sess-cell">
                      <span class="sess-title">{{ row.session_title }}</span>
                      <span class="qxc-pill" :class="row.session_id ? 'emerald' : 'slate'">
                        {{ row.caller_label }}
                      </span>
                    </div>
                  </td>
                  <td class="num">
                    <span class="cost-badge tabular" :class="{ paid: row.credits_charged > 0 }">
                      {{ row.credits_charged > 0 ? `-${row.credits_charged} 点` : '0 点' }}
                    </span>
                  </td>
                  <td class="num emerald tabular">{{ row.credits_saved > 0 ? `+${row.credits_saved} 点` : '0 点' }}</td>
                  <td class="num tabular">{{ row.paid_calls }} / {{ row.cache_hits }} / {{ row.total_calls }}</td>
                  <td class="num tabular">{{ fmtTime(row.last_call_at) }}</td>
                  <td>
                    <div class="row-acts">
                      <button
                        type="button"
                        class="qxc-btn qxc-btn-ghost qxc-btn-xs"
                        @click="filterBySessionRow(row)"
                      >
                        {{ isRowSelected(row) ? '取消筛选' : '筛看明细' }}
                      </button>
                      <button
                        v-if="row.session_id && row.session_status !== 'deleted'"
                        type="button"
                        class="qxc-btn qxc-btn-ghost qxc-btn-xs"
                        @click="openSession(row.session_id)"
                      >
                        打开会话
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div v-else class="empty-state compact-empty">
          <QxcIcon name="points-coin" :size="26" mount="tinted" tone="gold" />
          <span class="es-title">{{ currentCreditRangeLabel }}暂无球小策 API 点数记录</span>
          <span class="es-desc">启用「球小策云端」数据源并在推演工作区查赛程或挂载单场数据包后，每次扣点与缓存省点都会记录于此。</span>
        </div>

        <!-- 逐次 API 点数消耗流水 -->
        <div class="sub-section">
          <div class="sub-head-row">
            <div class="sub-title-group">
              <h4>逐次 API 点数消耗流水（<span class="tabular">{{ creditLogsTotal }}</span>）</h4>
              <span v-if="selectedFilterLabel" class="qxc-pill emerald filter-tag">
                <span>筛选：{{ selectedFilterLabel }}</span>
                <button type="button" class="filter-clear" aria-label="清除筛选" @click="clearSessionFilter">×</button>
              </span>
            </div>
            <div class="log-controls">
              <label class="paid-only-toggle">
                <input v-model="paidOnly" type="checkbox" @change="reloadCreditLogs(true)" />
                <span>仅看扣点记录</span>
              </label>
            </div>
          </div>

          <div v-if="creditLogs.length" class="table-wrap">
            <table class="qxc-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>归属会话 / 来源</th>
                  <th>接口</th>
                  <th>查询对象</th>
                  <th>点数变动</th>
                  <th>计费口径</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="log in creditLogs" :key="log.id">
                  <td class="num tabular">{{ fmtTime(log.created_at) }}</td>
                  <td>
                    <button
                      v-if="log.session_id"
                      type="button"
                      class="link-btn"
                      title="打开对应推演会话"
                      @click="openSession(log.session_id)"
                    >
                      {{ log.session_title || `推演会话 #${log.session_id}` }}
                    </button>
                    <span v-else class="caller-txt">{{ log.caller_label }}</span>
                  </td>
                  <td>
                    <span class="tool-name">{{ log.tool_label }}</span>
                    <code v-if="log.tool_name" class="tool-code">{{ log.tool_name }}</code>
                  </td>
                  <td>{{ log.target_label || log.target_id || '—' }}</td>
                  <td class="num">
                    <span
                      class="cost-badge tabular"
                      :class="{ paid: log.credits_charged > 0, cache: log.cache_hit }"
                    >
                      <template v-if="log.credits_charged > 0">-{{ log.credits_charged }} 点</template>
                      <template v-else-if="log.cache_hit">
                        0 点（省 {{ log.credits_saved }}）
                      </template>
                      <template v-else>0 点</template>
                    </span>
                  </td>
                  <td>
                    <span class="rule-txt">{{ log.billing_rule_label }}</span>
                  </td>
                </tr>
              </tbody>
            </table>

            <div v-if="creditLogs.length < creditLogsTotal" class="load-more-row">
              <button
                type="button"
                class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                :disabled="creditLogsBusy"
                @click="loadMoreCreditLogs"
              >
                {{ creditLogsBusy ? '加载中…' : `加载更多（已显示 ${creditLogs.length}/${creditLogsTotal}）` }}
              </button>
            </div>
          </div>
          <p v-else class="hint">当前筛选条件下暂无接口调用流水</p>
        </div>
      </template>
    </section>

    <!-- Token 用量账本卡 -->
    <section class="qxc-card panel-card">
      <div class="card-head-row">
        <QxcIcon name="studio-cpu" :size="18" mount="tinted" tone="emerald" />
        <h3>模型 Token 用量账本</h3>
        <span class="spacer" />
        <div class="qxc-seg-track range-track" role="tablist" aria-label="账本统计周期">
          <button
            v-for="d in [7, 30, 90]"
            :key="d"
            class="qxc-seg-btn"
            :class="{ 'is-active': days === d }"
            type="button"
            @click="changeDays(d)"
          >近 {{ d }} 天</button>
        </div>
      </div>

      <ErrorNotice v-if="ledgerError" compact :error="ledgerErrorDetail || ledgerError" title="用量账本读取失败" />

      <template v-else>
        <!-- 4 列瓷白 Token 汇总指标 -->
        <div class="kpi-grid">
          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="studio-cpu" :size="17" mount="tinted" tone="emerald" />
              <span class="kpi-label">累计调用</span>
            </div>
            <b class="kpi-val tabular">{{ summary.length ? `${totals.calls} 次` : '暂无' }}</b>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="studio-arrow-up" :size="17" mount="tinted" tone="blue" />
              <span class="kpi-label">输入 Token</span>
            </div>
            <b class="kpi-val tabular">{{ summary.length ? fmtNum(totals.input) : '暂无' }}</b>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="studio-send" :size="17" mount="tinted" tone="violet" />
              <span class="kpi-label">输出 Token</span>
            </div>
            <b class="kpi-val tabular">{{ summary.length ? fmtNum(totals.output) : '暂无' }}</b>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="points-coin" :size="17" mount="tinted" tone="gold" />
              <span class="kpi-label">估算费用</span>
            </div>
            <b class="kpi-val emerald tabular">{{ totals.hasCost ? `¥${totals.cost.toFixed(3)}` : '暂无' }}</b>
          </div>
        </div>

        <p v-if="ledgerLoading" class="hint">正在统计账本数据…</p>

        <!-- 按模型汇总表 -->
        <div v-else-if="summary.length" class="table-wrap">
          <table class="qxc-table">
            <thead>
              <tr>
                <th>模型</th>
                <th>调用次数</th>
                <th>输入</th>
                <th>输出</th>
                <th>缓存读取</th>
                <th>估算费用</th>
                <th>计价状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="s in summary" :key="s.model">
                <td><code>{{ s.model || '未知模型' }}</code></td>
                <td class="num">{{ s.calls ?? 0 }}</td>
                <td class="num">{{ fmtNum(s.input_tokens) }}</td>
                <td class="num">{{ fmtNum(s.output_tokens) }}</td>
                <td class="num">{{ fmtNum(s.cache_read_tokens) }}</td>
                <td class="num">{{ s.cost_cny != null ? `¥${Number(s.cost_cny).toFixed(3)}` : '暂无' }}</td>
                <td>
                  <span class="qxc-pill" :class="s.price_status === 'verified' ? 'emerald' : 'gold'">
                    {{ s.price_status === 'verified' ? '已计价' : '无价目' }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty-state compact-empty">
          <QxcIcon name="points-coin" :size="26" mount="tinted" tone="gold" />
          <span class="es-title">该时段暂无调用记录</span>
          <span class="es-desc">在推演工作区发起分析后，模型 Token 消耗与成本会汇总在此。</span>
        </div>

        <!-- 按会话聚合 -->
        <div v-if="bySession.length" class="sub-section">
          <h4>按会话消耗排行（前 {{ bySession.length }} 名）</h4>
          <div class="table-wrap">
            <table class="qxc-table">
              <thead>
                <tr>
                  <th>会话标识</th>
                  <th>调用次数</th>
                  <th>总输入</th>
                  <th>总输出</th>
                  <th>费用</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="s in bySession" :key="s.session_id">
                  <td><code>{{ s.session_id }}</code></td>
                  <td class="num">{{ s.calls ?? 0 }}</td>
                  <td class="num">{{ fmtNum(s.input_all) }}</td>
                  <td class="num">{{ fmtNum(s.output_all) }}</td>
                  <td class="num">{{ s.cost_cny != null ? `¥${Number(s.cost_cny).toFixed(3)}` : '暂无' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- 逐次调用流水（按需展开） -->
        <div class="sub-section">
          <div class="sub-head-row">
            <h4>最近调用流水</h4>
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="recordsBusy" @click="toggleRecords">
              <QxcIcon :name="recordsOpen ? 'studio-chevron-down' : 'studio-list'" :size="13" />
              <span>{{ recordsOpen ? '收起流水' : (recordsBusy ? '加载中…' : '查看最近流水') }}</span>
            </button>
          </div>
          <div v-if="recordsOpen" class="table-wrap">
            <table v-if="records.length" class="qxc-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>模型</th>
                  <th>输入 / 输出</th>
                  <th>费用</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(r, idx) in records" :key="r.id || idx">
                  <td class="num">{{ fmtTime(r.event_time ?? r.created_at ?? r.ts) }}</td>
                  <td><code>{{ r.model || '暂无' }}</code></td>
                  <td class="num">{{ fmtNum(r.input_tokens) }} / {{ fmtNum(r.output_tokens) }}</td>
                  <td class="num">{{ r.cost_cny != null ? `¥${Number(r.cost_cny).toFixed(4)}` : '暂无' }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="hint">暂无逐次流水记录</p>
          </div>
        </div>
      </template>
    </section>
  </div>
</template>

<script setup>
/**
 * Token 与点数账本面板（UsageLedgerPanel.vue）：
 * 所属模块：web/src/components/review
 * 主要职责：复用 /api/settings/ledger/* 与 /api/settings/datasource 聚合展示点数额度与模型 Token 消耗。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api/client'
import { useAuthStore } from '../../stores/auth'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const router = useRouter()
const auth = useAuthStore()
const app = useAppStore()

const CREDIT_RANGES = [
  { key: 'today', label: '今天', days: 1, todayOnly: true },
  { key: '7d', label: '近 7 天', days: 7, todayOnly: false },
  { key: '30d', label: '近 30 天', days: 30, todayOnly: false },
  { key: '90d', label: '近 90 天', days: 90, todayOnly: false },
]

const creditRange = ref('today')
const creditSummary = ref(null)
const creditLogs = ref([])
const creditLogsTotal = ref(0)
const creditLoading = ref(false)
const creditLogsBusy = ref(false)
const creditError = ref('')
const creditErrorDetail = ref(null)
const paidOnly = ref(false)
const filterSessionId = ref(null)
const filterCaller = ref('')
const filterLabel = ref('')

const activeCreditRangeOpt = computed(
  () => CREDIT_RANGES.find((r) => r.key === creditRange.value) || CREDIT_RANGES[0],
)
const currentCreditRangeLabel = computed(() => activeCreditRangeOpt.value.label)
const creditToday = computed(() => creditSummary.value?.today || {})
const creditRangeSummary = computed(() => creditSummary.value?.range || {})
const creditBySession = computed(() => creditSummary.value?.by_session || [])
const selectedFilterLabel = computed(() => filterLabel.value)

function isRowSelected(row) {
  if (row.session_id) return filterSessionId.value === row.session_id
  return !filterSessionId.value && Boolean(filterCaller.value) && filterCaller.value === row.caller
}

async function loadCredits() {
  creditLoading.value = true
  creditError.value = ''
  creditErrorDetail.value = null
  const opt = activeCreditRangeOpt.value
  try {
    const [sumData, logsData] = await Promise.all([
      api.get('/api/settings/credits/summary', {
        query: { days: opt.days, today_only: opt.todayOnly },
      }),
      api.get('/api/settings/credits/logs', {
        query: {
          days: opt.days,
          today_only: opt.todayOnly,
          session_id: filterSessionId.value || undefined,
          caller: !filterSessionId.value && filterCaller.value ? filterCaller.value : undefined,
          paid_only: paidOnly.value,
          limit: 50,
          offset: 0,
        },
      }),
    ])
    creditSummary.value = sumData || null
    creditLogs.value = Array.isArray(logsData?.list) ? logsData.list : []
    creditLogsTotal.value = Number(logsData?.total || 0)
  } catch (e) {
    creditError.value = e?.msg || '点数消耗日志读取失败'
    creditErrorDetail.value = e?.type ? e : null
  } finally {
    creditLoading.value = false
  }
}

async function reloadCreditLogs(reset = true) {
  creditLogsBusy.value = true
  const opt = activeCreditRangeOpt.value
  const offset = reset ? 0 : creditLogs.value.length
  try {
    const logsData = await api.get('/api/settings/credits/logs', {
      query: {
        days: opt.days,
        today_only: opt.todayOnly,
        session_id: filterSessionId.value || undefined,
        caller: !filterSessionId.value && filterCaller.value ? filterCaller.value : undefined,
        paid_only: paidOnly.value,
        limit: 50,
        offset,
      },
    })
    const list = Array.isArray(logsData?.list) ? logsData.list : []
    creditLogs.value = reset ? list : [...creditLogs.value, ...list]
    creditLogsTotal.value = Number(logsData?.total || 0)
  } finally {
    creditLogsBusy.value = false
  }
}

async function loadMoreCreditLogs() {
  if (creditLogsBusy.value) return
  await reloadCreditLogs(false)
}

async function changeCreditRange(key) {
  creditRange.value = key
  await loadCredits()
}

async function filterBySessionRow(row) {
  if (isRowSelected(row)) {
    await clearSessionFilter()
    return
  }
  if (row.session_id) {
    filterSessionId.value = row.session_id
    filterCaller.value = ''
    filterLabel.value = row.session_title || `推演会话 #${row.session_id}`
  } else {
    filterSessionId.value = null
    filterCaller.value = row.caller || ''
    filterLabel.value = row.session_title || row.caller_label || '其他调用'
  }
  await reloadCreditLogs(true)
}

async function clearSessionFilter() {
  filterSessionId.value = null
  filterCaller.value = ''
  filterLabel.value = ''
  await reloadCreditLogs(true)
}

function openSession(sessionId) {
  if (!sessionId) return
  router.push({ path: '/chat', query: { session: String(sessionId) } })
}

const days = ref(30)
const summary = ref([])
const bySession = ref([])
const ledgerLoading = ref(false)
const ledgerError = ref('')
const ledgerErrorDetail = ref(null)

const recordsOpen = ref(false)
const recordsBusy = ref(false)
const records = ref([])

const cloudInfo = ref(null)
const creditsBusy = ref(false)

const totals = computed(() => {
  let calls = 0
  let input = 0
  let output = 0
  let cost = 0
  let hasCost = false
  for (const s of summary.value) {
    calls += Number(s.calls || 0)
    input += Number(s.input_tokens || 0)
    output += Number(s.output_tokens || 0)
    if (s.cost_cny != null) {
      cost += Number(s.cost_cny)
      hasCost = true
    }
  }
  return { calls, input, output, cost, hasCost }
})

async function loadLedger() {
  ledgerLoading.value = true
  ledgerError.value = ''
  ledgerErrorDetail.value = null
  try {
    const [s, b] = await Promise.all([
      api.get('/api/settings/ledger/summary', { query: { days: days.value } }),
      api.get('/api/settings/ledger/by-session', { query: { days: days.value, limit: 10 } }),
    ])
    summary.value = Array.isArray(s) ? s : []
    bySession.value = Array.isArray(b) ? b : []
  } catch (e) {
    ledgerError.value = e?.msg || '账本读取失败'
    ledgerErrorDetail.value = e?.type ? e : null
  } finally {
    ledgerLoading.value = false
  }
}

async function changeDays(d) {
  days.value = d
  await loadLedger()
  if (recordsOpen.value) await loadRecords()
}

async function loadRecords() {
  recordsBusy.value = true
  try {
    const rows = await api.get('/api/settings/ledger/records', { query: { days: days.value, limit: 50 } })
    records.value = Array.isArray(rows) ? rows : []
  } catch {
    records.value = []
  } finally {
    recordsBusy.value = false
  }
}

async function toggleRecords() {
  if (recordsOpen.value) {
    recordsOpen.value = false
    return
  }
  recordsOpen.value = true
  await loadRecords()
}

async function refreshCredits() {
  creditsBusy.value = true
  try {
    const [dsRes] = await Promise.all([
      api.get('/api/settings/datasource').catch(() => null),
      auth.loadStatus().catch(() => null),
    ])
    cloudInfo.value = dsRes?.cloud || null
  } finally {
    creditsBusy.value = false
  }
}

function fmtNum(n) {
  if (n == null) return '0'
  const num = Number(n)
  if (Number.isNaN(num)) return '0'
  return num >= 10000 ? `${(num / 10000).toFixed(1)}w` : String(num)
}

function fmtTime(ts) {
  if (ts === null || ts === undefined || ts === '') return '暂无'
  const num = Number(ts)
  // ledger event_time 为 13 位毫秒级时间戳；其余可能是秒级时间戳或 ISO 字符串
  const d = Number.isFinite(num) && num > 0
    ? new Date(num > 1e12 ? num : num * 1000)
    : new Date(ts)
  if (Number.isNaN(d.getTime())) return '暂无'
  return d.toLocaleString('zh-CN', { hour12: false })
}

onMounted(() => {
  loadCredits()
  loadLedger()
  refreshCredits()
  app.refreshMetrics().catch(() => {})
})
</script>

<style scoped>
.ul-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.panel-card {
  padding: 18px 20px;
}

.card-sub {
  margin: 0 0 14px;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.6;
}

.range-track .qxc-seg-btn {
  height: 28px;
  padding: 0 12px;
  font-size: 12px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.kpi-card {
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.kpi-top {
  display: flex;
  align-items: center;
  gap: 8px;
}

.kpi-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
}

.kpi-val {
  font-size: 22px;
  font-weight: 800;
  color: var(--ink-1);
  line-height: 1.15;
}

.kpi-val.emerald {
  color: var(--pitch-700);
}

.kpi-val.gold {
  color: var(--gold-600);
}

.kpi-val.sm-val {
  font-size: 13.5px;
  font-weight: 700;
  word-break: break-all;
}

.qxc-pill.slate {
  background: var(--surface-2);
  color: var(--ink-2);
  border-color: var(--hairline);
}

.table-wrap {
  overflow-x: auto;
}

.compact-empty {
  padding: 28px 12px;
}

.hint {
  margin: 8px 0;
  font-size: 12.5px;
  color: var(--ink-3);
}

.sub-section {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--hairline);
  overflow-x: auto;
}

.sub-section h4 {
  margin: 0 0 10px;
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.sub-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.sub-head-row h4 {
  margin: 0;
}

.first-sub {
  margin-top: 6px;
}

.kpi-sub {
  font-size: 11px;
  color: var(--ink-3);
}

.hint-inline {
  font-size: 11.5px;
  color: var(--ink-3);
}

.sub-title-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.filter-tag {
  gap: 6px;
}

.filter-clear {
  border: none;
  background: transparent;
  color: inherit;
  font-size: 13px;
  font-weight: 800;
  line-height: 1;
  padding: 0 2px;
  cursor: pointer;
}

.paid-only-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
  cursor: pointer;
}

.sess-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sess-title {
  font-weight: 700;
  color: var(--ink-1);
}

.row-selected {
  background: rgba(5, 150, 105, 0.06);
}

.row-acts {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.qxc-btn-xs {
  height: 24px;
  padding: 0 8px;
  font-size: 11.5px;
}

.cost-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: var(--r-pill);
  font-size: 11.5px;
  font-weight: 700;
  background: var(--surface-2);
  color: var(--ink-2);
}

.cost-badge.paid {
  background: var(--gold-50, #fffbeb);
  color: var(--gold-700, #b45309);
  border: 1px solid rgba(217, 119, 6, 0.24);
}

.cost-badge.cache {
  background: var(--pitch-50, #ecfdf5);
  color: var(--pitch-700, #047857);
  border: 1px solid rgba(5, 150, 105, 0.22);
}

.num.emerald {
  color: var(--pitch-700, #047857);
  font-weight: 700;
}

.link-btn {
  border: none;
  background: transparent;
  padding: 0;
  color: var(--pitch-700, #047857);
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
  text-align: left;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.link-btn:hover {
  color: var(--pitch-800, #065f46);
}

.caller-txt {
  font-size: 12px;
  color: var(--ink-2);
  font-weight: 600;
}

.tool-name {
  font-weight: 600;
  color: var(--ink-1);
  margin-right: 6px;
}

.tool-code {
  font-size: 11px;
  color: var(--ink-3);
}

.rule-txt {
  font-size: 12px;
  color: var(--ink-2);
}

.load-more-row {
  display: flex;
  justify-content: center;
  padding-top: 12px;
}
</style>
