<!--
  结构化赛事预测四维复盘看板（PredictionReviewPanel.vue）
  所属模块：web/src/components/review
  主要职责：
  1. 展示四维命中率总览卡片（胜平负方向 / 精确比分 / 总进球数 / 半全场 + 待复盘数）；
  2. 提供「刷新本地缓存赛果 (0点)」按钮，仅查本地缓存并跳过未缓存场次；
  3. 逐场展示赛前预测与实际半全场比分、命中状态标签、原报告查看，以及「AI 联网复盘 (0点)」「接口拉赛果」「手录比分」动作。
-->
<template>
  <div class="pr-wrap">
    <!-- 顶部操作条与说明 -->
    <div class="pr-bar qxc-card">
      <div class="pr-bar-left">
        <div class="qxc-seg-track" role="tablist" aria-label="预测状态筛选">
          <button
            v-for="f in STATUS_FILTERS"
            :key="f.key"
            type="button"
            class="qxc-seg-btn"
            :class="{ 'is-active': statusFilter === f.key }"
            @click="statusFilter = f.key"
          >{{ f.label }}</button>
        </div>
        <span class="pr-policy-tip">
          自动复盘仅读取本地缓存（0 点数），未缓存场次将跳过并保留给您按需选择核验方式
        </span>
      </div>
      <div class="pr-bar-ops">
        <button
          type="button"
          class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill"
          :disabled="settlingLocal || app.readonly"
          title="仅核验本地 data/football.db 已完赛缓存，0 点数消耗；未缓存场次跳过"
          @click="doSettleLocal"
        >
          <QxcIcon name="studio-sync" :size="13" />
          <span>{{ settlingLocal ? '核验中…' : '刷新本地赛果 (0点)' }}</span>
        </button>
        <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" @click="loadPredictions">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>刷新</span>
        </button>
      </div>
    </div>

    <p v-if="okBanner" class="qxc-banner-ok">
      <QxcIcon name="result-hit" :size="14" />
      <span>{{ okBanner }}</span>
    </p>
    <ErrorNotice v-if="errBanner" :error="errDetail || errBanner" title="预测复盘操作未完成" />

    <!-- 四维命中率 KPI 卡片 + 待复盘 -->
    <div class="kpi-grid">
      <div v-for="dim in dimCards" :key="dim.key" class="qxc-card kpi-card">
        <div class="kpi-top">
          <QxcIcon :name="dim.icon" :size="18" mount="tinted" :tone="dim.tone" />
          <span class="kpi-label">{{ dim.label }}</span>
        </div>
        <p class="kpi-num tabular" :class="dim.tone">{{ fmtRate(dim.data.hit_rate) }}</p>
        <p class="kpi-sub tabular">
          {{ dim.data.hit }} 中 / {{ dim.data.miss }} 失 · 已结算 {{ dim.data.settled }} 场（共预测 {{ dim.data.predicted }} 场）
        </p>
      </div>

      <div class="qxc-card kpi-card">
        <div class="kpi-top">
          <QxcIcon name="studio-time" :size="18" mount="tinted" tone="gold" />
          <span class="kpi-label">待复盘 / 总归档</span>
        </div>
        <p class="kpi-num gold tabular">{{ stats.pending_count ?? 0 }} / {{ stats.total ?? 0 }}</p>
        <p class="kpi-sub tabular">已复盘 {{ stats.settled_count ?? 0 }} 场</p>
      </div>
    </div>

    <!-- 预测复盘卡片列表 -->
    <div v-if="filteredItems.length" class="pred-list">
      <article v-for="p in filteredItems" :key="p.id" class="qxc-card pred-card">
        <header class="pc-head">
          <div class="pc-title-wrap">
            <span v-if="p.match_code" class="qxc-pill emerald mono">{{ p.match_code }}</span>
            <span v-if="p.league" class="qxc-pill slate">{{ p.league }}</span>
            <h4 class="pc-match">{{ p.home_team }} <span class="vs">vs</span> {{ p.away_team }}</h4>
            <span v-if="p.kickoff_text" class="pc-time tabular">{{ p.kickoff_text }}</span>
            <span v-if="p.prediction?.confidence" class="qxc-pill slate">
              置信度：{{ p.prediction.confidence }}
            </span>
          </div>

          <div class="pc-status-wrap">
            <template v-if="p.status === 'settled'">
              <span class="score-badge tabular">
                终场 {{ p.actual_ft_score || '暂无' }}
                <em v-if="p.actual_ht_score" class="ht-tag">半场 {{ p.actual_ht_score }}</em>
              </span>
              <span class="qxc-pill blue">{{ sourceLabel(p.result_source) }}</span>
            </template>
            <span v-else class="qxc-pill gold">待复盘</span>
          </div>
        </header>

        <!-- 四维预测 vs 赛果对比网格 -->
        <div class="dims-grid">
          <div class="dim-box" :class="dimBoxClass(p, 'spf')">
            <span class="db-lbl">胜平负方向</span>
            <strong class="db-val">{{ p.prediction?.spf || '未预测' }}</strong>
            <span class="db-badge">{{ dimResultText(p, 'spf') }}</span>
          </div>
          <div class="dim-box" :class="dimBoxClass(p, 'score')">
            <span class="db-lbl">比分参考</span>
            <strong class="db-val tabular">{{ fmtArray(p.prediction?.score) }}</strong>
            <span class="db-badge">{{ dimResultText(p, 'score') }}</span>
          </div>
          <div class="dim-box" :class="dimBoxClass(p, 'goals')">
            <span class="db-lbl">总进球数</span>
            <strong class="db-val tabular">{{ fmtArray(p.prediction?.goals, '球') }}</strong>
            <span class="db-badge">{{ dimResultText(p, 'goals') }}</span>
          </div>
          <div class="dim-box" :class="dimBoxClass(p, 'bqc')">
            <span class="db-lbl">半全场</span>
            <strong class="db-val">{{ fmtArray(p.prediction?.bqc) }}</strong>
            <span class="db-badge">{{ dimResultText(p, 'bqc') }}</span>
          </div>
        </div>

        <p v-if="p.prediction?.summary" class="pc-summary">
          <b>赛前逻辑：</b>{{ p.prediction.summary }}
        </p>
        <p v-if="p.review_note" class="pc-review-note">
          <b>赛后归因：</b>{{ p.review_note }}
        </p>

        <footer class="pc-foot">
          <div class="pc-meta">
            <span class="tabular">归档于 {{ fmtTime(p.created_at) }}</span>
            <span v-if="p.fixture_id" class="mono">· {{ p.fixture_id }}</span>
          </div>
          <div class="pc-actions">
            <button
              v-if="p.report_id"
              type="button"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              @click="openReportPreview(p.report_id)"
            >
              <QxcIcon name="studio-file" :size="13" />
              <span>查看原报告</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-sm act-web"
              :disabled="busyId === p.id || app.readonly"
              title="0 数据点数：调用免费联网搜索核查终场/半场比分并生成复盘归因"
              @click="doSettleWeb(p)"
            >
              <QxcIcon name="insight-spark" :size="13" />
              <span>{{ busyAction === `web-${p.id}` ? '联网核查中…' : 'AI 联网复盘 (0点)' }}</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-sm"
              :disabled="busyId === p.id || app.readonly"
              title="按数据源接口拉取本场半全场赛果并结算（可能按接口计费规则耗点）"
              @click="doSettleCloud(p)"
            >
              <QxcIcon name="studio-sync" :size="13" />
              <span>{{ busyAction === `cloud-${p.id}` ? '拉取中…' : '接口拉赛果' }}</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              :disabled="busyId === p.id || app.readonly"
              @click="openManualModal(p)"
            >
              <QxcIcon name="studio-edit" :size="13" />
              <span>手录比分</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-danger qxc-btn-sm"
              :disabled="busyId === p.id || app.readonly"
              @click="doDelete(p)"
            >删除</button>
          </div>
        </footer>
      </article>
    </div>

    <div v-else class="qxc-card empty-state">
      <QxcIcon name="studio-book" :size="28" mount="tinted" tone="emerald" />
      <span class="es-title">暂无结构化预测归档</span>
      <span class="es-desc">
        在「推演工作区」完成比赛分析后，点击回复底部的「存入复盘归档」即可自动拆解单场或多场预测卡片并在此追踪命中率。
      </span>
    </div>

    <!-- 手录比分弹窗 -->
    <div v-if="manualTarget" class="qxc-modal-mask" @click.self="manualTarget = null">
      <div class="qxc-modal-card manual-dialog">
        <h3>手录赛果：{{ manualTarget.home_team }} vs {{ manualTarget.away_team }}</h3>
        <p class="md-sub">按「主队进球-客队进球」格式填写（如 2-1），提交后立即判定四维命中状态（0 点数 0 Token）。</p>
        <div class="md-grid">
          <label class="md-field">
            <span>全场比分（必填）</span>
            <input v-model.trim="manualForm.ft_score" class="qxc-input" placeholder="如 2-1" />
          </label>
          <label class="md-field">
            <span>半场比分（预测了半全场时建议填）</span>
            <input v-model.trim="manualForm.ht_score" class="qxc-input" placeholder="如 1-0（可留空）" />
          </label>
        </div>
        <label class="md-field">
          <span>复盘备注（可选）</span>
          <textarea v-model.trim="manualForm.review_note" class="qxc-textarea" rows="2" placeholder="记录命中或偏差原因"></textarea>
        </label>
        <ErrorNotice v-if="manualErr" compact :error="manualErrDetail || manualErr" title="手录复盘失败" />
        <div class="md-ops">
          <button type="button" class="qxc-btn qxc-btn-ghost" @click="manualTarget = null">取消</button>
          <button type="button" class="qxc-btn qxc-btn-primary" :disabled="manualSaving || !manualForm.ft_score" @click="submitManual">
            {{ manualSaving ? '结算中…' : '确认复盘' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 原报告预览弹窗 -->
    <div v-if="reportModal" class="qxc-modal-mask" @click.self="reportModal = null">
      <div class="qxc-modal-card report-dialog">
        <header class="rd-head">
          <h3>{{ reportModal.title }}</h3>
          <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" @click="reportModal = null">关闭</button>
        </header>
        <pre class="rd-body">{{ reportModal.content_md }}</pre>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 结构化赛事预测四维复盘看板组件（PredictionReviewPanel.vue）。
 * 所属模块：web/src/components/review
 * 主要职责：对接 GET/POST/DELETE /api/review/predictions* 完成四维命中率统计与三通道复盘结算。
 */
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const API = '/api/review'
const app = useAppStore()

const items = ref([])
const stats = ref({ total: 0, pending_count: 0, settled_count: 0, dimensions: {} })
const statusFilter = ref('all')
const settlingLocal = ref(false)
const busyId = ref(null)
const busyAction = ref('')
const okBanner = ref('')
const errBanner = ref('')
const errDetail = ref(null)

const manualTarget = ref(null)
const manualSaving = ref(false)
const manualErr = ref('')
const manualErrDetail = ref(null)
const manualForm = ref({ ft_score: '', ht_score: '', review_note: '' })

const reportModal = ref(null)

const STATUS_FILTERS = [
  { key: 'all', label: '全部场次' },
  { key: 'pending', label: '待复盘' },
  { key: 'settled', label: '已复盘' },
]

const dimCards = computed(() => {
  const d = stats.value?.dimensions || {}
  const empty = { hit: 0, miss: 0, settled: 0, predicted: 0, hit_rate: null }
  return [
    { key: 'spf', label: '胜平负方向命中率', icon: 'dim-direction', tone: 'emerald', data: d.spf || empty },
    { key: 'score', label: '比分参考命中率', icon: 'studio-target', tone: 'blue', data: d.score || empty },
    { key: 'goals', label: '总进球数命中率', icon: 'data-backtest', tone: 'violet', data: d.goals || empty },
    { key: 'bqc', label: '半全场命中率', icon: 'result-perfect', tone: 'gold', data: d.bqc || empty },
  ]
})

const filteredItems = computed(() => {
  if (statusFilter.value === 'all') return items.value
  return items.value.filter((x) => x.status === statusFilter.value)
})

async function loadPredictions() {
  try {
    const res = await api.get(`${API}/predictions`, { query: { limit: 200 } })
    items.value = Array.isArray(res?.items) ? res.items : []
    stats.value = res?.stats || { total: 0, pending_count: 0, settled_count: 0, dimensions: {} }
    errBanner.value = ''
    errDetail.value = null
  } catch (e) {
    errBanner.value = e?.msg || '预测归档加载失败'
    errDetail.value = e?.type ? e : null
  }
}

async function doSettleLocal() {
  if (app.readonly || settlingLocal.value) return
  settlingLocal.value = true
  okBanner.value = ''
  errBanner.value = ''
  errDetail.value = null
  try {
    const res = await api.post(`${API}/predictions/settle-local`)
    okBanner.value = `本地缓存核验完成：复盘 ${res?.settled ?? 0} 场，跳过未缓存 ${res?.skipped ?? 0} 场（消耗 0 点数）`
    await loadPredictions()
  } catch (e) {
    errBanner.value = e?.msg || '本地缓存复盘失败'
    errDetail.value = e?.type ? e : null
  } finally {
    settlingLocal.value = false
  }
}

async function doSettleWeb(p) {
  if (app.readonly || busyId.value) return
  busyId.value = p.id
  busyAction.value = `web-${p.id}`
  okBanner.value = ''
  errBanner.value = ''
  errDetail.value = null
  try {
    const updated = await api.post(`${API}/predictions/${p.id}/settle-web`)
    okBanner.value = `AI 联网复盘完成：${p.home_team} vs ${p.away_team} 全场 ${updated?.actual_ft_score}`
    await loadPredictions()
  } catch (e) {
    errBanner.value = e?.msg || 'AI 联网复盘未完成'
    errDetail.value = e?.type ? e : null
  } finally {
    busyId.value = null
    busyAction.value = ''
  }
}

async function doSettleCloud(p) {
  if (app.readonly || busyId.value) return
  busyId.value = p.id
  busyAction.value = `cloud-${p.id}`
  okBanner.value = ''
  errBanner.value = ''
  errDetail.value = null
  try {
    const updated = await api.post(`${API}/predictions/${p.id}/settle-cloud`)
    okBanner.value = `数据源赛果已复盘：${p.home_team} vs ${p.away_team} 全场 ${updated?.actual_ft_score}`
    await loadPredictions()
  } catch (e) {
    errBanner.value = e?.msg || '数据源拉取赛果失败'
    errDetail.value = e?.type ? e : null
  } finally {
    busyId.value = null
    busyAction.value = ''
  }
}

function openManualModal(p) {
  manualTarget.value = p
  manualErr.value = ''
  manualErrDetail.value = null
  manualForm.value = {
    ft_score: p.actual_ft_score || '',
    ht_score: p.actual_ht_score || '',
    review_note: p.review_note || '',
  }
}

async function submitManual() {
  if (!manualTarget.value || manualSaving.value) return
  manualSaving.value = true
  manualErr.value = ''
  manualErrDetail.value = null
  try {
    await api.post(`${API}/predictions/${manualTarget.value.id}/settle-manual`, {
      ft_score: manualForm.value.ft_score,
      ht_score: manualForm.value.ht_score || null,
      review_note: manualForm.value.review_note || '',
    })
    okBanner.value = `已手录比分完成复盘：${manualTarget.value.home_team} vs ${manualTarget.value.away_team}`
    manualTarget.value = null
    await loadPredictions()
  } catch (e) {
    manualErr.value = e?.msg || '手录复盘失败'
    manualErrDetail.value = e?.type ? e : null
  } finally {
    manualSaving.value = false
  }
}

async function doDelete(p) {
  if (app.readonly || busyId.value) return
  if (!window.confirm(`删除「${p.home_team} vs ${p.away_team}」的预测记录？`)) return
  busyId.value = p.id
  try {
    await api.del(`${API}/predictions/${p.id}`)
    await loadPredictions()
  } catch (e) {
    errBanner.value = e?.msg || '删除失败'
    errDetail.value = e?.type ? e : null
  } finally {
    busyId.value = null
  }
}

async function openReportPreview(reportId) {
  try {
    reportModal.value = await api.get(`${API}/reports/${reportId}`)
  } catch (e) {
    errBanner.value = e?.msg || '原报告加载失败'
    errDetail.value = e?.type ? e : null
  }
}

function sourceLabel(src) {
  const map = {
    local_cache: '本地缓存 (0点)',
    ai_web_search: 'AI 联网 (0点)',
    cloud_api: '数据接口',
    manual: '手工录入',
  }
  return map[src] || src || '已复盘'
}

function dimBoxClass(p, key) {
  if (p.status !== 'settled') {
    return p.prediction?.[key]?.length ? 'is-pending' : 'is-empty'
  }
  const res = p.eval?.[key]
  if (res === 'hit') return 'is-hit'
  if (res === 'miss') return 'is-miss'
  if (res === 'pending_ht') return 'is-pending'
  return 'is-empty'
}

function dimResultText(p, key) {
  const hasPred = Boolean(p.prediction?.[key]?.length)
  if (!hasPred) return '未预测'
  if (p.status !== 'settled') return '待开赛/核验'
  const res = p.eval?.[key]
  if (res === 'hit') return '命中'
  if (res === 'miss') return '未中'
  if (res === 'pending_ht') return '缺半场比分'
  return '未判定'
}

function fmtArray(arr, suffix = '') {
  if (!Array.isArray(arr) || !arr.length) return '未预测'
  return arr.map((x) => `${x}${suffix && !String(x).includes(suffix) ? suffix : ''}`).join(' / ')
}

function fmtRate(r) {
  return r == null ? '暂无' : `${(Number(r) * 100).toFixed(1)}%`
}

function fmtTime(ts) {
  if (!ts) return '暂无'
  const d = new Date(Number(ts) * 1000)
  if (Number.isNaN(d.getTime())) return '暂无'
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

onMounted(() => {
  loadPredictions()
})
</script>

<style scoped>
.pr-wrap {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.pr-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  flex-wrap: wrap;
}

.pr-bar-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.pr-policy-tip {
  font-size: 12px;
  color: var(--ink-3);
}

.pr-bar-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
}

.kpi-card {
  padding: 14px 16px;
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
  margin: 0;
  font-size: 24px;
  font-weight: 800;
  color: var(--ink-1);
}
.kpi-num.emerald { color: var(--pitch-700); }
.kpi-num.blue { color: var(--blue-700, #1d4ed8); }
.kpi-num.violet { color: var(--violet-700, #6d28d9); }
.kpi-num.gold { color: var(--gold-700, #b45309); }

.kpi-sub {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-3);
}

.pred-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pred-card {
  padding: 14px 18px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.pc-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pc-match {
  margin: 0;
  font-size: 15px;
  font-weight: 800;
  color: var(--ink-1);
}

.pc-match .vs {
  font-weight: 500;
  color: var(--ink-3);
  margin: 0 3px;
}

.pc-time {
  font-size: 12px;
  color: var(--ink-3);
}

.pc-status-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.score-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.25);
  color: var(--pitch-800);
  font-size: 13px;
  font-weight: 800;
}

.ht-tag {
  font-style: normal;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink-2);
}

.dims-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.dim-box {
  padding: 9px 11px;
  border-radius: var(--r-md);
  border: 1px solid var(--hairline);
  background: var(--surface-tint);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.dim-box.is-hit {
  background: rgba(5, 150, 105, 0.08);
  border-color: rgba(5, 150, 105, 0.35);
}
.dim-box.is-miss {
  background: rgba(225, 29, 72, 0.06);
  border-color: rgba(225, 29, 72, 0.3);
}
.dim-box.is-empty {
  opacity: 0.65;
}

.db-lbl {
  font-size: 11px;
  font-weight: 700;
  color: var(--ink-3);
}

.db-val {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.db-badge {
  font-size: 11px;
  font-weight: 700;
}
.dim-box.is-hit .db-badge { color: var(--pitch-700); }
.dim-box.is-miss .db-badge { color: var(--rose-700, #be123c); }
.dim-box.is-pending .db-badge { color: var(--gold-700, #b45309); }
.dim-box.is-empty .db-badge { color: var(--ink-3); }

.pc-summary,
.pc-review-note {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--ink-2);
}

.pc-review-note {
  padding: 7px 10px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border-left: 3px solid var(--pitch-500);
}

.pc-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 6px;
  border-top: 1px solid var(--hairline);
  flex-wrap: wrap;
}

.pc-meta {
  font-size: 11.5px;
  color: var(--ink-3);
}

.pc-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.act-web {
  border-color: rgba(5, 150, 105, 0.35);
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.manual-dialog {
  width: min(480px, 100%);
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.manual-dialog h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
}

.md-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.md-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.md-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
}

.md-ops {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.report-dialog {
  width: min(760px, 100%);
  max-height: 86vh;
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rd-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-bottom: 1px solid var(--hairline);
  padding-bottom: 8px;
}

.rd-head h3 {
  margin: 0;
  font-size: 15px;
}

.rd-body {
  margin: 0;
  overflow-y: auto;
  white-space: pre-wrap;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-1);
}

@media (max-width: 1024px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .dims-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
