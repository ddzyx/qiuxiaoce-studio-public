<!--
  Token 与点数账本面板（UsageLedgerPanel.vue）
  所属模块：web/src/components/review
  主要职责：
  1. 从 MCP 账本聚合近 7/30/90 天模型 Token 消耗、估算费用与计价状态；
  2. 展示按会话消耗排行与逐次调用流水（按需展开）；
  3. 展示开放平台账户点数余额与套餐状态（按点数计费，不自动查询外部数据源，提供显式刷新按钮）。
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
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="creditsBusy" @click="refreshCredits">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>{{ creditsBusy ? '查询中…' : '刷新点数余额' }}</span>
        </button>
      </div>
      <p class="card-sub">
        云端数据源按账号点数计费（1 元 = 100 点，单场全景包 50 点/场，基础查询 1~5 点/次），不自动查询外部计费接口。
      </p>

      <!-- 4 列瓷白数据卡 -->
      <div class="kpi-grid">
        <div class="qxc-card-soft kpi-card">
          <div class="kpi-top">
            <QxcIcon name="points-coin" :size="17" mount="tinted" tone="gold" />
            <span class="kpi-label">账号点数余额</span>
          </div>
          <b class="kpi-val gold tabular">
            {{ auth.linked && auth.profile.points_balance != null ? auth.profile.points_balance : '暂无' }}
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

        <!-- 逐次调用流水（按需展开） -->
        <div class="sub-section">
          <div class="sub-head-row">
            <h4>最近调用流水</h4>
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="recordsBusy" @click="toggleRecords">
              <QxcIcon :name="recordsOpen ? 'studio-chevron-down' : 'studio-list'" :size="13" />
              <span>{{ recordsOpen ? '收起流水' : (recordsBusy ? '加载中…' : '查看最近流水') }}</span>
            </button>
          </div>
          <div v-if="recordsOpen">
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
                  <td class="num">{{ fmtTime(r.created_at || r.ts) }}</td>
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
import { api } from '../../api/client'
import { useAuthStore } from '../../stores/auth'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const auth = useAuthStore()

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
  if (!ts) return '暂无'
  const d = new Date(typeof ts === 'number' ? ts * 1000 : ts)
  if (Number.isNaN(d.getTime())) return '暂无'
  return d.toLocaleString('zh-CN', { hour12: false })
}

onMounted(() => {
  loadLedger()
  refreshCredits()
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
  margin-bottom: 10px;
}

.sub-head-row h4 {
  margin: 0;
}
</style>
