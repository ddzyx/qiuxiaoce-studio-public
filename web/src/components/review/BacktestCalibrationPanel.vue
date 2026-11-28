<!--
  零 Token 自动回测与个人校准卡面板（BacktestCalibrationPanel.vue）
  所属模块：web/src/components/review
  主要职责：
  1. 展示零 Token 纯 Python 多维回测报告（总览 KPI + 按方法 / 按联赛 / 按把握度 / 按自定义字段 custom_fields）；
  2. 编辑并保存个人复盘校准卡（支持零 Token 自动生成草案），推演工作区勾选「注入复盘校准卡」后按本卡生效；
  3. 审阅待确认校准建议（来自定时错单提炼），支持一键「采纳」或「忽略」。
-->
<template>
  <div class="bc-wrap">
    <!-- ============ 1. 零 Token 自动回测 ============ -->
    <section class="qxc-card panel-card">
      <div class="card-head-row">
        <QxcIcon name="data-backtest" :size="18" mount="tinted" tone="violet" />
        <h3>零 Token 多维自动回测</h3>
        <span class="qxc-pill emerald">本地统计聚合 · 零模型消耗</span>
        <span class="spacer" />
        <button
          class="qxc-btn qxc-btn-sm"
          type="button"
          :disabled="btBusy"
          @click="loadBacktest(true)"
        >
          <QxcIcon name="ui-refresh" :size="13" />
          <span>{{ btBusy ? '重算中…' : '立即重算回测' }}</span>
        </button>
      </div>
      <p class="card-sub">
        基于已结算的赛前判断快照，在本地按方法、联赛、把握度与自定义字段做零 Token 统计聚合。
      </p>

      <ErrorNotice v-if="btErr" compact :error="btErr" title="回测报告读取失败" />

      <template v-else>
        <!-- 4 列瓷白总览 KPI 卡 -->
        <div class="kpi-grid">
          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="data-backtest" :size="17" mount="tinted" tone="violet" />
              <span class="kpi-label">已结算样本</span>
            </div>
            <b class="kpi-val tabular">{{ btSummary.total_settled != null ? `${btSummary.total_settled} 场` : '暂无' }}</b>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="result-perfect" :size="17" mount="tinted" tone="gold" />
              <span class="kpi-label">综合命中率</span>
            </div>
            <b class="kpi-val emerald tabular">{{ fmtRate(btSummary.overall_hit_rate) }}</b>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="studio-time" :size="17" mount="tinted" tone="gold" />
              <span class="kpi-label">最近统计时间</span>
            </div>
            <b class="kpi-val sm-val tabular">{{ fmtTime(btSummary.created_at || btSummary.computed_at) }}</b>
          </div>

          <div class="qxc-card-soft kpi-card">
            <div class="kpi-top">
              <QxcIcon name="insight-spark" :size="17" mount="tinted" tone="emerald" />
              <span class="kpi-label">触发方式</span>
            </div>
            <b class="kpi-val sm-val">{{ triggerLabel(btSummary.trigger_source) }}</b>
          </div>
        </div>

        <div v-if="!hasBacktestData" class="empty-state compact-empty">
          <QxcIcon name="data-backtest" :size="26" mount="tinted" tone="violet" />
          <span class="es-title">暂无已结算回测数据</span>
          <span class="es-desc">当判断台账中出现已结算判断后，系统将自动聚合多维命中率。</span>
        </div>

        <div v-else class="dim-grid">
          <!-- 按方法 -->
          <div class="dim-block">
            <div class="dim-head">
              <QxcIcon name="studio-target" :size="15" />
              <h4>按研究方法</h4>
            </div>
            <table v-if="methodRows.length" class="qxc-table">
              <thead>
                <tr><th>方法</th><th>已结算</th><th>中 / 失 / 走</th><th>命中率与校准条</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in methodRows" :key="r.key">
                  <td>{{ r.label }}</td>
                  <td class="num">{{ r.settled }}</td>
                  <td class="num">{{ r.hits }} / {{ r.misses }} / {{ r.pushes }}</td>
                  <td class="num">
                    <div class="rate-cell">
                      <b>{{ fmtRate(r.hit_rate) }}</b>
                      <div class="cal-bar-track"><span class="cal-bar-fill" :style="{ width: barWidth(r.hit_rate) }" /></div>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
            <p v-else class="dim-empty">暂无方法维度统计</p>
          </div>

          <!-- 按联赛 -->
          <div class="dim-block">
            <div class="dim-head">
              <QxcIcon name="nav-leagues" :size="15" />
              <h4>按赛事联赛</h4>
            </div>
            <table v-if="leagueRows.length" class="qxc-table">
              <thead>
                <tr><th>联赛</th><th>已结算</th><th>中 / 失 / 走</th><th>命中率与校准条</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in leagueRows" :key="r.key">
                  <td>{{ r.label }}</td>
                  <td class="num">{{ r.settled }}</td>
                  <td class="num">{{ r.hits }} / {{ r.misses }} / {{ r.pushes }}</td>
                  <td class="num">
                    <div class="rate-cell">
                      <b>{{ fmtRate(r.hit_rate) }}</b>
                      <div class="cal-bar-track"><span class="cal-bar-fill" :style="{ width: barWidth(r.hit_rate) }" /></div>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
            <p v-else class="dim-empty">暂无联赛维度统计</p>
          </div>

          <!-- 按把握度 -->
          <div class="dim-block">
            <div class="dim-head">
              <QxcIcon name="dim-direction" :size="15" />
              <h4>按把握度</h4>
            </div>
            <table v-if="confidenceRows.length" class="qxc-table">
              <thead>
                <tr><th>把握度</th><th>已结算</th><th>中 / 失 / 走</th><th>命中率与校准条</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in confidenceRows" :key="r.key">
                  <td>{{ confLabel(r.label) }}</td>
                  <td class="num">{{ r.settled }}</td>
                  <td class="num">{{ r.hits }} / {{ r.misses }} / {{ r.pushes }}</td>
                  <td class="num">
                    <div class="rate-cell">
                      <b>{{ fmtRate(r.hit_rate) }}</b>
                      <div class="cal-bar-track"><span class="cal-bar-fill" :style="{ width: barWidth(r.hit_rate) }" /></div>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
            <p v-else class="dim-empty">暂无把握度维度统计</p>
          </div>

          <!-- 按自定义字段 custom_fields -->
          <div class="dim-block">
            <div class="dim-head">
              <QxcIcon name="data-xg" :size="15" />
              <h4>按自定义字段（custom_fields）</h4>
            </div>
            <table v-if="customFieldRows.length" class="qxc-table">
              <thead>
                <tr><th>字段与分桶</th><th>已结算</th><th>中 / 失 / 走</th><th>命中率与校准条</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in customFieldRows" :key="r.key">
                  <td>
                    <span class="cf-label">{{ r.fieldLabel }}</span>
                    <span class="qxc-pill blue">{{ r.bucketLabel }}</span>
                  </td>
                  <td class="num">{{ r.settled }}</td>
                  <td class="num">{{ r.hits }} / {{ r.misses }} / {{ r.pushes }}</td>
                  <td class="num">
                    <div class="rate-cell">
                      <b>{{ fmtRate(r.hit_rate) }}</b>
                      <div class="cal-bar-track"><span class="cal-bar-fill" :style="{ width: barWidth(r.hit_rate) }" /></div>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
            <p v-else class="dim-empty">暂无自定义字段命中统计（导入含扩展列的数据并在冻结判断时带入快照即可统计）</p>
          </div>
        </div>
      </template>
    </section>

    <!-- ============ 2. 个人校准卡编辑 ============ -->
    <section class="qxc-card panel-card">
      <div class="card-head-row">
        <QxcIcon name="insight-spark" :size="18" mount="tinted" tone="gold" />
        <h3>个人复盘校准卡</h3>
        <span v-if="activeCard" class="qxc-pill emerald">已启用</span>
        <span v-else class="qxc-pill slate">暂无</span>
        <span class="spacer" />
        <button
          class="qxc-btn qxc-btn-gold qxc-btn-sm qxc-btn-pill"
          type="button"
          :disabled="calBusy || app.readonly"
          :title="app.readonly ? app.readonlyHint : '基于本地回测统计自动生成校准草案（零 Token）'"
          @click="saveCalibration(true)"
        >
          <QxcIcon name="insight-spark" :size="13" />
          <span>零 Token 自动生成</span>
        </button>
      </div>
      <p class="card-sub">
        推演工作区开启「注入复盘校准卡」开关后，本卡正文将自动注入系统上下文，用于提醒边界与纠正偏好。
      </p>

      <ErrorNotice v-if="calErr" compact :error="calErr" title="校准卡操作未完成" />
      <p v-if="calMsg" class="ok-tip">{{ calMsg }}</p>

      <div class="cal-form">
        <label class="f-col">
          <span>校准卡标题</span>
          <input
            v-model.trim="cardForm.title"
            class="qxc-input"
            maxlength="80"
            :disabled="app.readonly"
            placeholder="例如：我的赛前风控与校准准则"
          />
        </label>
        <label class="f-col">
          <span>校准规则正文（Markdown）</span>
          <textarea
            v-model="cardForm.content_md"
            class="qxc-textarea cal-textarea"
            rows="6"
            :disabled="app.readonly"
            placeholder="暂无个人校准卡内容——可直接手写纪律条文，或点右上角「零 Token 自动生成」生成统计校准草案。"
          ></textarea>
        </label>
        <div class="cal-ops">
          <span v-if="activeCard?.updated_at" class="cal-meta">
            上次更新：{{ fmtTime(activeCard.updated_at) }} · 来源：{{ sourceLabel(activeCard.source) }}
          </span>
          <span v-else class="cal-meta">暂无已保存的校准卡</span>
          <button
            class="qxc-btn qxc-btn-primary"
            type="button"
            :disabled="calBusy || app.readonly"
            @click="saveCalibration(false)"
          >
            <QxcIcon name="studio-check" :size="14" />
            <span>{{ calBusy ? '保存中…' : '保存个人校准卡' }}</span>
          </button>
        </div>
      </div>
    </section>

    <!-- ============ 3. 待确认校准建议 ============ -->
    <section class="qxc-card panel-card">
      <div class="card-head-row">
        <QxcIcon name="studio-list" :size="18" mount="tinted" tone="blue" />
        <h3>待确认校准建议</h3>
        <span v-if="suggestions.length" class="qxc-pill gold tabular">{{ suggestions.length }} 条待确认</span>
        <span v-else class="qxc-pill slate">暂无</span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="calBusy" @click="loadCalibration">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>刷新</span>
        </button>
      </div>
      <p class="card-sub">
        定时错单分析任务（需在「设置 · 定时任务」显式开启）提炼的经验建议需经你确认后才会合并进个人校准卡。
      </p>

      <div v-if="suggestions.length" class="sug-list">
        <article v-for="s in suggestions" :key="s.id" class="qxc-card-soft sug-item">
          <div class="sug-head">
            <b>{{ s.title || `建议 #${s.id}` }}</b>
            <span class="qxc-pill blue">{{ sourceLabel(s.source) }}</span>
            <span class="sug-time tabular">{{ fmtTime(s.created_at) }}</span>
          </div>
          <pre class="sug-body">{{ s.content_md || '暂无正文' }}</pre>
          <div class="sug-ops">
            <button
              class="qxc-btn qxc-btn-primary qxc-btn-sm"
              type="button"
              :disabled="calBusy || app.readonly"
              @click="handleSuggestion(s, 'apply')"
            >
              <QxcIcon name="studio-check" :size="13" />
              <span>采纳并写入校准卡</span>
            </button>
            <button
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="calBusy || app.readonly"
              @click="handleSuggestion(s, 'dismiss')"
            >忽略</button>
          </div>
        </article>
      </div>
      <div v-else class="empty-state compact-empty">
        <QxcIcon name="insight-spark" :size="24" mount="tinted" tone="gold" />
        <span class="es-title">暂无待确认校准建议</span>
        <span class="es-desc">当前没有未处理的模型复盘建议；你也可以随时手动编辑上方的个人校准卡。</span>
      </div>
    </section>
  </div>
</template>

<script setup>
/**
 * 零 Token 自动回测与个人校准卡面板（BacktestCalibrationPanel.vue）。
 * 所属模块：web/src/components/review
 * 主要职责：对接 GET /api/review/backtest 与 /api/review/calibration* 端点。
 */
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const app = useAppStore()

// ---- 回测 ----
const btBusy = ref(false)
const btErr = ref(null)
const backtest = ref(null)

const btSummary = computed(() => {
  const b = backtest.value || {}
  const inner = (b.summary && typeof b.summary === 'object') ? b.summary : b
  return {
    total_settled: b.total_settled ?? inner.total_settled ?? null,
    overall_hit_rate: b.overall_hit_rate ?? inner.overall_hit_rate ?? null,
    created_at: b.created_at ?? inner.created_at ?? null,
    computed_at: b.computed_at ?? inner.computed_at ?? null,
    trigger_source: b.trigger_source ?? inner.trigger_source ?? '',
    dimensions: b.dimensions || inner.dimensions || inner,
  }
})

const hasBacktestData = computed(() => {
  const total = btSummary.value.total_settled
  return (total != null && total > 0)
    || methodRows.value.length > 0
    || leagueRows.value.length > 0
    || confidenceRows.value.length > 0
    || customFieldRows.value.length > 0
})

/** 将数组或字典格式的维度统计归一为统一行数组。 */
function normalizeDimRows(raw) {
  if (!raw) return []
  const list = Array.isArray(raw)
    ? raw
    : typeof raw === 'object'
      ? Object.entries(raw).map(([k, v]) => ({ name: k, ...(typeof v === 'object' && v ? v : {}) }))
      : []
  return list.map((item, idx) => {
    const label = String(item.label ?? item.name ?? item.key ?? item.method_name ?? item.league ?? item.confidence ?? `项 ${idx + 1}`)
    const hits = Number(item.hits ?? 0)
    const misses = Number(item.misses ?? 0)
    const pushes = Number(item.pushes ?? 0)
    const settled = Number(item.settled ?? item.total ?? (hits + misses + pushes))
    return {
      key: `${label}-${idx}`,
      label,
      settled,
      hits,
      misses,
      pushes,
      hit_rate: item.hit_rate ?? null,
    }
  })
}

const methodRows = computed(() => {
  const d = btSummary.value.dimensions || {}
  return normalizeDimRows(d.by_method || backtest.value?.by_method)
})

const leagueRows = computed(() => {
  const d = btSummary.value.dimensions || {}
  return normalizeDimRows(d.by_league || backtest.value?.by_league)
})

const confidenceRows = computed(() => {
  const d = btSummary.value.dimensions || {}
  return normalizeDimRows(d.by_confidence || backtest.value?.by_confidence)
})

const customFieldRows = computed(() => {
  const d = btSummary.value.dimensions || {}
  const raw = d.by_custom_fields || backtest.value?.by_custom_fields || d.custom_fields || backtest.value?.custom_fields
  if (!raw) return []
  const rows = []
  if (Array.isArray(raw)) {
    raw.forEach((item, idx) => {
      const hits = Number(item.hits ?? 0)
      const misses = Number(item.misses ?? 0)
      const pushes = Number(item.pushes ?? 0)
      rows.push({
        key: `cf-${idx}`,
        fieldLabel: String(item.field_label || item.label || item.field_key || item.key || '自定义字段'),
        bucketLabel: String(item.bucket || item.value || item.group || '全部'),
        settled: Number(item.settled ?? item.total ?? (hits + misses + pushes)),
        hits,
        misses,
        pushes,
        hit_rate: item.hit_rate ?? null,
      })
    })
  } else if (typeof raw === 'object') {
    for (const [fieldKey, group] of Object.entries(raw)) {
      if (Array.isArray(group)) {
        group.forEach((item, idx) => {
          const hits = Number(item.hits ?? 0)
          const misses = Number(item.misses ?? 0)
          const pushes = Number(item.pushes ?? 0)
          rows.push({
            key: `${fieldKey}-${idx}`,
            fieldLabel: String(item.field_label || item.label || fieldKey),
            bucketLabel: String(item.bucket || item.value || item.name || '分桶'),
            settled: Number(item.settled ?? item.total ?? (hits + misses + pushes)),
            hits,
            misses,
            pushes,
            hit_rate: item.hit_rate ?? null,
          })
        })
      } else if (group && typeof group === 'object') {
        const buckets = Array.isArray(group.buckets) ? group.buckets : Object.entries(group).map(([bk, bv]) => ({ bucket: bk, ...(typeof bv === 'object' && bv ? bv : {}) }))
        buckets.forEach((item, idx) => {
          const hits = Number(item.hits ?? 0)
          const misses = Number(item.misses ?? 0)
          const pushes = Number(item.pushes ?? 0)
          rows.push({
            key: `${fieldKey}-${idx}`,
            fieldLabel: String(group.label || fieldKey),
            bucketLabel: String(item.bucket || item.value || item.name || '分桶'),
            settled: Number(item.settled ?? item.total ?? (hits + misses + pushes)),
            hits,
            misses,
            pushes,
            hit_rate: item.hit_rate ?? null,
          })
        })
      }
    }
  }
  return rows
})

async function loadBacktest(refresh = false) {
  btBusy.value = true
  btErr.value = null
  try {
    backtest.value = await api.get('/api/review/backtest', { query: { refresh: refresh ? 1 : 0 } })
  } catch (e) {
    btErr.value = e
  } finally {
    btBusy.value = false
  }
}

// ---- 校准卡与建议 ----
const calBusy = ref(false)
const calErr = ref(null)
const calMsg = ref('')
const activeCard = ref(null)
const suggestions = ref([])
const cardForm = ref({ title: '', content_md: '' })

async function loadCalibration() {
  calErr.value = null
  try {
    const bundle = await api.get('/api/review/calibration')
    activeCard.value = bundle?.active || null
    suggestions.value = Array.isArray(bundle?.suggestions) ? bundle.suggestions : []
    cardForm.value = {
      title: activeCard.value?.title || '',
      content_md: activeCard.value?.content_md || '',
    }
  } catch (e) {
    calErr.value = e
  }
}

async function saveCalibration(autoGenerate = false) {
  if (app.readonly) return
  if (autoGenerate && (cardForm.value.content_md || '').trim()) {
    if (!window.confirm('将根据最新零 Token 回测统计重新生成校准草案并覆盖当前正文，是否继续？')) return
  }
  calBusy.value = true
  calErr.value = null
  calMsg.value = ''
  try {
    const saved = await api.put('/api/review/calibration', {
      title: autoGenerate ? '' : cardForm.value.title,
      content_md: autoGenerate ? '' : cardForm.value.content_md,
      auto_generate: autoGenerate,
    })
    if (saved && typeof saved === 'object') {
      activeCard.value = saved.active ?? saved
      cardForm.value = {
        title: activeCard.value?.title || cardForm.value.title,
        content_md: activeCard.value?.content_md || cardForm.value.content_md,
      }
    }
    await loadCalibration()
    calMsg.value = autoGenerate ? '已基于回测统计生成并保存校准卡' : '个人复盘校准卡已保存'
  } catch (e) {
    calErr.value = e
  } finally {
    calBusy.value = false
  }
}

async function handleSuggestion(item, action) {
  if (app.readonly || !item?.id) return
  calBusy.value = true
  calErr.value = null
  calMsg.value = ''
  try {
    await api.post(`/api/review/calibration/suggestions/${item.id}/${action}`)
    await loadCalibration()
    calMsg.value = action === 'apply' ? '已采纳该条建议并合并进个人校准卡' : '已忽略该条建议'
  } catch (e) {
    calErr.value = e
  } finally {
    calBusy.value = false
  }
}

// ---- 格式化 ----
function fmtRate(r) {
  return r == null ? '暂无' : `${(Number(r) * 100).toFixed(1)}%`
}

function barWidth(r) {
  if (r == null) return '0%'
  const pct = Math.max(0, Math.min(100, Number(r) * 100))
  return `${pct.toFixed(1)}%`
}

function fmtTime(ts) {
  if (!ts) return '暂无'
  const d = new Date(typeof ts === 'number' ? ts * 1000 : ts)
  if (Number.isNaN(d.getTime())) return '暂无'
  return d.toLocaleString('zh-CN', { hour12: false })
}

function triggerLabel(src) {
  if (!src) return '暂无'
  if (src === 'manual') return '手动重算'
  if (src === 'scheduler') return '定时自动'
  if (src === 'calibration_auto') return '自动汇总'
  return src
}

function sourceLabel(src) {
  if (src === 'manual') return '手动编辑'
  if (src === 'auto' || src === 'backtest') return '回测生成'
  if (src === 'llm' || src === 'scheduler') return '错单提炼'
  return src || '系统'
}

function confLabel(c) {
  return { low: '低把握', medium: '中把握', high: '高把握' }[c] || c
}

onMounted(() => {
  loadBacktest(false)
  loadCalibration()
})
</script>

<style scoped>
.bc-wrap {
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

.card-sub code {
  background: var(--surface-2);
  padding: 1px 6px;
  border-radius: 5px;
  color: var(--pitch-900);
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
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
  font-size: 23px;
  font-weight: 800;
  color: var(--ink-1);
  line-height: 1.15;
}

.kpi-val.emerald {
  color: var(--pitch-700);
}

.kpi-val.sm-val {
  font-size: 14px;
  font-weight: 700;
}

.compact-empty {
  padding: 28px 12px;
}

.dim-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 16px;
}

.dim-block {
  border-radius: var(--r-lg);
  padding: 14px 16px;
  background: var(--surface-tint);
  overflow-x: auto;
}

.dim-head {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 10px;
}

.dim-head h4 {
  margin: 0;
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.dim-empty {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--ink-3);
}

.cf-label {
  font-weight: 600;
  margin-right: 6px;
}

.rate-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.cal-bar-track {
  width: 56px;
  height: 6px;
  border-radius: var(--r-pill);
  background: rgba(11, 22, 35, 0.08);
  overflow: hidden;
}

.cal-bar-fill {
  display: block;
  height: 100%;
  border-radius: var(--r-pill);
  background: linear-gradient(90deg, var(--pitch-500), var(--pitch-600));
  transition: width 240ms ease;
}

.qxc-pill.slate {
  background: var(--surface-2);
  color: var(--ink-2);
  border-color: var(--hairline);
}

.ok-tip {
  margin: 0 0 12px;
  padding: 9px 14px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 13px;
  font-weight: 600;
}

.cal-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.f-col {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-2);
}

.cal-textarea {
  resize: vertical;
  line-height: 1.6;
}

.cal-ops {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.cal-meta {
  font-size: 12px;
  color: var(--ink-3);
}

.sug-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sug-item {
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sug-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sug-time {
  margin-left: auto;
  font-size: 12px;
  color: var(--ink-3);
}

.sug-body {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--r-md);
  background: var(--surface);
  font-size: 12.5px;
  white-space: pre-wrap;
  font-family: inherit;
}

.sug-ops {
  display: flex;
  gap: 8px;
}
</style>
