<!--
  轻量定时任务中心卡片（SchedulerCenterCard.vue）

  所属模块：web/src/components/settings/SchedulerCenterCard.vue
  主要职责：
  1. 展示 4 个内置定时任务（auto_settle / auto_backtest / auto_backup / miss_reflection）的启停开关、
     调度间隔分钟数、零 Token / 每日预算标记、上次执行状态与下次运行时间；
  2. 支持切换开关、修改间隔（PUT /api/system/scheduler/{job_name}）与立即手动执行（POST /api/system/scheduler/{job_name}/run），
     执行后调用 useAppStore().refreshMetrics() 联动顶栏；
  3. 展示近期调度执行日志表（wb_scheduler_logs）。
-->
<template>
  <div class="sc-wrap">
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-time" mount="tinted" size="18" />
        <h3>轻量定时调度中心</h3>
        <span class="qxc-pill emerald">{{ jobs.length || 5 }} 个本地周期任务</span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="loading" @click="loadScheduler">
          <QxcIcon name="ui-refresh" size="14" />
          <span>{{ loading ? '刷新中…' : '刷新状态与日志' }}</span>
        </button>
      </div>
      <p class="card-sub">
        自动结算与 0 Token 回测默认开启；滚动离线备份与错单 LLM 经验提炼默认关闭，可按需开启并支持随时手动运行。
      </p>

      <ErrorNotice v-if="errorDetail" compact :error="errorDetail" title="定时任务操作未完成" />
      <div v-else-if="okMsg" class="ok-tip">
        <QxcIcon name="studio-check" size="15" />
        <span>{{ okMsg }}</span>
      </div>

      <!-- 4 个任务卡片 -->
      <div v-if="jobs.length" class="job-grid">
        <article v-for="job in jobs" :key="job.job_name" class="job-card">
          <div class="job-head">
            <div class="job-title-wrap">
              <b>{{ job.title || job.job_name }}</b>
              <span v-if="job.metered_credits" class="qxc-pill gold">
                点数预算 · 今日 {{ job.credits_used_today ?? 0 }}/{{ job.daily_credit_limit ?? 300 }} 点
              </span>
              <span v-else-if="job.zero_token" class="qxc-pill emerald">0 Token</span>
              <span v-else class="qxc-pill gold">
                消耗 LLM · 今日 {{ job.budget_used_today ?? 0 }}/{{ job.daily_budget ?? 3 }}
              </span>
            </div>
            <button
              class="switch"
              :class="{ on: job.enabled }"
              type="button"
              role="switch"
              :aria-checked="!!job.enabled"
              :disabled="busyJob === job.job_name || app.readonly"
              @click="toggleJob(job)"
            ><i /></button>
          </div>

          <p class="job-desc">{{ job.description || '暂无说明' }}</p>

          <div class="job-ctrl">
            <label class="int-lbl">
              <span>间隔（分钟）</span>
              <input
                v-model.number="intervalDraft[job.job_name]"
                class="qxc-input int-input"
                type="number"
                min="1"
                max="10080"
                :disabled="busyJob === job.job_name || app.readonly"
              />
            </label>
            <button
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="busyJob === job.job_name || app.readonly"
              @click="saveInterval(job)"
            >保存间隔</button>
            <button
              class="qxc-btn qxc-btn-primary qxc-btn-sm"
              type="button"
              :disabled="busyJob === job.job_name || app.readonly"
              @click="runJobNow(job)"
            >{{ busyJob === job.job_name ? '执行中…' : '立即运行' }}</button>
          </div>

          <div class="job-meta">
            <span class="meta-status">
              上次：{{ job.last_run_at ? fmtTs(job.last_run_at) : '暂无' }}
              <template v-if="job.last_ok === true">
                · <QxcIcon name="result-hit" size="13" /> <em class="ok-st">成功</em>
              </template>
              <template v-else-if="job.last_ok === false">
                · <QxcIcon name="result-miss" size="13" /> <em class="err-st">失败</em>
              </template>
            </span>
            <span v-if="job.next_run_at">下次预计：{{ fmtTs(job.next_run_at) }}</span>
          </div>
          <p v-if="job.last_summary" class="job-summary">{{ job.last_summary }}</p>
          <p v-if="job.last_error" class="job-err">{{ job.last_error }}</p>
          <div v-if="job.job_name === 'cloud_prefetch'" class="job-extra-link">
            <button
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              @click="router.push('/data?tab=cache')"
            >配置订阅联赛、赛前补拉与缓存频率 →</button>
          </div>
        </article>
      </div>
      <p v-else-if="!loading && !errorDetail" class="hint">暂无调度任务配置</p>
    </section>

    <!-- 执行日志表 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-list" mount="tinted" size="18" />
        <h3>近期调度执行日志</h3>
        <span class="qxc-pill">{{ logs.length }} 条</span>
      </div>
      <div v-if="logs.length" class="table-wrap">
        <table class="qxc-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>任务</th>
              <th>触发</th>
              <th>结果</th>
              <th>耗时</th>
              <th>影响条数</th>
              <th>摘要</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="log in logs" :key="log.id">
              <td class="num">{{ fmtTs(log.created_at) }}</td>
              <td><code>{{ jobTitle(log.job_name) }}</code></td>
              <td>{{ triggerLabel(log.trigger_source) }}</td>
              <td>
                <span class="qxc-pill" :class="log.ok ? 'emerald' : 'rose'">
                  <QxcIcon :name="log.ok ? 'result-hit' : 'result-miss'" size="12" />
                  <span>{{ log.ok ? '成功' : '失败' }}</span>
                </span>
              </td>
              <td class="num">{{ log.duration_ms ?? 0 }} ms</td>
              <td class="num">{{ log.affected_count ?? 0 }}</td>
              <td>{{ log.summary || '暂无' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="empty-state compact-empty">
        <QxcIcon name="studio-time" mount="tinted" size="26" />
        <span class="es-title">暂无定时任务执行日志</span>
        <span class="es-desc">点击任意任务的「立即运行」或等待周期调度触发后，执行明细会记录在此。</span>
      </div>
    </section>
  </div>
</template>

<script setup>
/**
 * 轻量定时调度中心卡片组件，对接 /api/system/scheduler*。
 */
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'

const router = useRouter()
const app = useAppStore()
const loading = ref(false)
const busyJob = ref('')
const okMsg = ref('')
const errorDetail = ref(null)
const jobs = ref([])
const logs = ref([])
const intervalDraft = reactive({})

function syncDrafts(list) {
  for (const j of list) {
    intervalDraft[j.job_name] = Number(j.interval_minutes || 30)
  }
}

async function loadScheduler() {
  loading.value = true
  errorDetail.value = null
  try {
    const data = await api.get('/api/system/scheduler', { query: { limit: 30 } })
    jobs.value = Array.isArray(data?.jobs) ? data.jobs : []
    logs.value = Array.isArray(data?.logs) ? data.logs : []
    syncDrafts(jobs.value)
  } catch (e) {
    errorDetail.value = e
  } finally {
    loading.value = false
  }
}

async function toggleJob(job) {
  if (app.readonly) return
  busyJob.value = job.job_name
  okMsg.value = ''
  errorDetail.value = null
  try {
    const next = !job.enabled
    await api.put(`/api/system/scheduler/${encodeURIComponent(job.job_name)}`, { enabled: next })
    okMsg.value = `「${job.title || job.job_name}」已${next ? '开启' : '关闭'}`
    await loadScheduler()
    await app.refreshMetrics?.()
  } catch (e) {
    errorDetail.value = e
  } finally {
    busyJob.value = ''
  }
}

async function saveInterval(job) {
  if (app.readonly) return
  const minutes = Number(intervalDraft[job.job_name])
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 10080) {
    errorDetail.value = { type: 'SCHEDULER_INTERVAL_INVALID', msg: '调度间隔须为 1～10080 之间的整数分钟。' }
    return
  }
  busyJob.value = job.job_name
  okMsg.value = ''
  errorDetail.value = null
  try {
    await api.put(`/api/system/scheduler/${encodeURIComponent(job.job_name)}`, { interval_minutes: minutes })
    okMsg.value = `「${job.title || job.job_name}」间隔已更新为 ${minutes} 分钟`
    await loadScheduler()
  } catch (e) {
    errorDetail.value = e
  } finally {
    busyJob.value = ''
  }
}

async function runJobNow(job) {
  if (app.readonly) return
  busyJob.value = job.job_name
  okMsg.value = ''
  errorDetail.value = null
  try {
    const res = await api.post(`/api/system/scheduler/${encodeURIComponent(job.job_name)}/run`)
    okMsg.value = res?.summary || `「${job.title || job.job_name}」已执行完成`
    await loadScheduler()
    await app.refreshMetrics?.()
  } catch (e) {
    errorDetail.value = e
  } finally {
    busyJob.value = ''
  }
}

function jobTitle(name) {
  const found = jobs.value.find((j) => j.job_name === name)
  return found?.title || name
}

function triggerLabel(src) {
  if (src === 'manual') return '手动'
  if (src === 'auto' || src === 'scheduler') return '定时'
  return src || '暂无'
}

function fmtTs(ts) {
  if (!ts) return '暂无'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

onMounted(() => {
  loadScheduler()
})
</script>

<style scoped>
.sc-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.sec-card {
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
.ok-tip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 10px 14px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 13px;
  font-weight: 600;
}

.job-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
  gap: 12px;
}
.job-card {
  background: var(--surface-tint);
  border-radius: var(--r-lg);
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.job-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.job-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.job-title-wrap b {
  font-size: 14.5px;
  color: var(--ink-1);
}
.job-desc {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.55;
}

.job-ctrl {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.int-lbl {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-2);
}
.int-input {
  width: 88px;
  height: 30px;
  padding: 0 8px;
}

.job-meta {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ink-3);
}
.meta-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.ok-st {
  font-style: normal;
  color: var(--pitch-700);
  font-weight: 700;
}
.err-st {
  font-style: normal;
  color: var(--rose-600);
  font-weight: 700;
}
.job-summary {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}
.job-err {
  margin: 0;
  font-size: 12.5px;
  color: var(--rose-600);
}

.switch {
  width: 40px;
  height: 22px;
  border-radius: 11px;
  border: 1px solid var(--hairline-strong);
  background: var(--hairline-strong);
  position: relative;
  flex-shrink: 0;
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

.table-wrap {
  overflow-x: auto;
}
.compact-empty {
  padding: 28px 14px;
}
.hint {
  margin: 0;
  font-size: 13px;
  color: var(--ink-3);
}

@media (max-width: 720px) {
  .job-grid {
    grid-template-columns: 1fr;
  }
}
</style>
