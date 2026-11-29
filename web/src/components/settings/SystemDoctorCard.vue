<!--
  系统自检、凭据核查与版本更新卡片（SystemDoctorCard.vue）

  所属模块：web/src/components/settings/SystemDoctorCard.vue
  主要职责：
  1. 分层自检（GET /api/system/checks?depth=quick|deep）：领域库 / 凭据 / 模型网关 / 自动结算 / 云同步 / 数据源 / MCP；
  2. 凭据契约自检（GET /api/system/credentials-check）：只展示键名、类别、来源与合规问题，绝不输出值；
  3. 关于与版本更新（/api/update/*）：当前版本、在线检查、离线降级说明、清单源编辑。
-->
<template>
  <div class="sd-wrap">
    <!-- 1. 运行自检 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-check" mount="tinted" size="18" />
        <h3>运行环境自检</h3>
        <span v-if="checksReport" class="qxc-pill" :class="levelPill(checksReport.level)">
          {{ levelLabel(checksReport.level) }}
        </span>
        <span v-if="checksReport?.depth" class="qxc-pill">
          {{ checksReport.depth === 'deep' ? '深度探活' : '快速自检' }}
        </span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="checksBusy" @click="runChecks('quick')">
          快速自检
        </button>
        <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="checksBusy" @click="runChecks('deep')">
          <QxcIcon name="studio-sync" size="14" />
          <span>{{ checksBusy ? '检查中…' : '深度探活（含 MCP）' }}</span>
        </button>
      </div>
      <p class="card-sub">
        快速自检只查本机状态（不联网）；深度探活额外检测 MCP 足球数据服务连通性。
      </p>

      <ErrorNotice v-if="checksErr" compact :error="checksErr" title="系统自检失败" />

      <ul v-else-if="checksReport?.items?.length" class="check-list">
        <li v-for="item in checksReport.items" :key="item.key" class="check-row">
          <QxcIcon :name="levelIcon(item.level)" size="16" />
          <span class="qxc-pill" :class="levelPill(item.level)">{{ levelLabel(item.level) }}</span>
          <div class="chk-main">
            <b>{{ item.title }}</b>
            <span>{{ item.detail || '暂无明细' }}</span>
          </div>
          <button
            v-if="item.action"
            class="qxc-btn qxc-btn-ghost qxc-btn-sm"
            type="button"
            @click="jumpAction(item)"
          >去处理</button>
        </li>
      </ul>
      <p v-else class="hint">暂无自检结果</p>
    </section>

    <!-- 2. 凭据契约自检 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-key" mount="tinted" size="18" />
        <h3>凭据契约自检</h3>
        <span v-if="credReport" class="qxc-pill" :class="(credReport.issues || []).length ? 'gold' : 'emerald'">
          {{ (credReport.issues || []).length ? `${credReport.issues.length} 项问题` : '符合契约' }}
        </span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="credBusy" @click="loadCredCheck">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新</span>
        </button>
      </div>
      <p class="card-sub">
        依据 <code>config/env-contract.json</code> 核查本机凭据键名、类别归属与文件权限，只汇报键名与状态，绝不展示任何密钥值。
      </p>

      <ErrorNotice v-if="credErr" compact :error="credErr" title="凭据自检失败" />

      <template v-else-if="credReport">
        <div v-if="(credReport.issues || []).length" class="issues-box">
          <div v-for="(iss, idx) in credReport.issues" :key="idx" class="issue-item">
            <QxcIcon name="studio-alert" size="15" />
            <div>
              <b>{{ iss.key || iss.file || '配置项' }}</b>：{{ iss.problem }}
              <span v-if="iss.fix" class="issue-fix">建议：{{ iss.fix }}</span>
            </div>
          </div>
        </div>
        <div v-if="credKeys.length" class="table-scroll">
          <table class="qxc-table">
            <thead>
              <tr><th>键名</th><th>类别</th><th>状态</th><th>来源</th></tr>
            </thead>
            <tbody>
              <tr v-for="k in credKeys" :key="k.key">
                <td><code>{{ k.key }}</code></td>
                <td>{{ k.class || '暂无' }}</td>
                <td>
                  <span class="qxc-pill" :class="k.configured ? 'emerald' : ''">{{ k.configured ? '已配置' : '未配置' }}</span>
                </td>
                <td><code>{{ Array.isArray(k.sources) && k.sources.length ? k.sources.join('、') : (k.source || '未配置') }}</code></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="hint">暂无凭据键明细</p>
      </template>
    </section>

    <!-- 3. 关于与版本更新 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-info" mount="tinted" size="18" />
        <h3>关于与版本更新</h3>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="updBusy" @click="checkUpdate">
          <QxcIcon name="ui-refresh" size="14" />
          <span>{{ updBusy ? '检查中…' : '检查更新' }}</span>
        </button>
      </div>
      <p class="card-sub">
        版本信息来自发布清单（Ed25519 验签）；离线或所有清单源不可达时，本地研究与数据源功能不受影响。
      </p>
      <ul class="kv-list">
        <li><span>当前版本</span><code>{{ upd.current_version || '暂无' }}</code></li>
        <li><span>开源协议</span><code>MIT License</code></li>
        <li><span>最新版本</span><code>{{ upd.latest || '暂无' }}</code></li>
        <li><span>最低可用</span><code>{{ upd.min_supported || '暂无' }}</code></li>
        <li><span>上次检查</span><code>{{ upd.last_checked_at ? fmtTs(upd.last_checked_at) : '暂无' }}</code></li>
        <li><span>生效来源</span><code>{{ upd.source_url || '暂无' }}</code></li>
      </ul>

      <p v-if="upd.offline" class="hint">
        当前处于离线状态或清单源暂不可达（仅影响在线版本检查，本地功能照常运行）。
      </p>
      <div v-else-if="upd.has_update" class="ok-tip">
        <QxcIcon name="studio-check" size="15" />
        <span>发现新版本 {{ upd.latest }}（当前 {{ upd.current_version }}）。</span>
      </div>

      <div class="ops-row">
        <button
          class="qxc-btn qxc-btn-sm"
          :class="upd.has_update ? 'qxc-btn-primary' : 'qxc-btn-ghost'"
          type="button"
          title="复制含二开保护分支与冲突合并规则的升级指令给桌面 AI"
          @click="copyUpgradeInstruction"
        >
          <QxcIcon name="social-copy" size="14" />
          <span>{{ copiedUpgradeAi ? '已复制 ✓' : '复制升级指令给 AI' }}</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="openDoc('changelog')">
          <QxcIcon name="studio-list" size="14" />
          <span>更新日志</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="openDoc('upgrading')">
          <QxcIcon name="studio-book" size="14" />
          <span>升级指南</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="openLegalModal">
          <QxcIcon name="social-open-audit" size="14" />
          <span>查看使用协议与隐私声明</span>
        </button>
        <a v-if="safeDownloadUrl" class="qxc-btn qxc-btn-primary qxc-btn-sm" :href="safeDownloadUrl" target="_blank" rel="noopener noreferrer">
          <QxcIcon name="studio-download" size="14" />
          <span>下载 {{ upd.latest }}</span>
        </a>
      </div>

      <div class="sub-block">
        <h4>更新清单来源（https，最多 6 个）</h4>
        <p v-if="upd.env_override" class="hint">
          当前由环境变量 <code>QXC_UPDATE_URLS</code> 覆盖，界面保存不会取代环境变量设置。
        </p>
        <ul v-if="srcDraft.length" class="src-list">
          <li v-for="(u, i) in srcDraft" :key="u" class="src-row">
            <code class="src-url">{{ u }}</code>
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="i === 0" @click="moveSrc(i, -1)">↑</button>
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="i === srcDraft.length - 1" @click="moveSrc(i, 1)">↓</button>
            <button class="qxc-btn qxc-btn-danger qxc-btn-sm" type="button" @click="removeSrc(i)">
              <QxcIcon name="studio-trash" size="13" />
              <span>删除</span>
            </button>
          </li>
        </ul>
        <p v-else class="hint">暂无清单源</p>
        <div class="ops-row">
          <input v-model.trim="newSrc" class="qxc-input src-input" placeholder="https://你的域名/releases/manifest.json" />
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="!newSrc" @click="addSrc">添加</button>
          <button
            class="qxc-btn qxc-btn-primary qxc-btn-sm"
            type="button"
            :disabled="srcBusy || !srcDirty || !srcDraft.length || app.readonly"
            @click="saveSrc"
          >{{ srcBusy ? '保存中…' : '保存来源' }}</button>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="srcBusy || !srcDirty" @click="resetSrc">撤销</button>
        </div>
      </div>

      <ErrorNotice v-if="updErrorDetail" compact :error="updErrorDetail" title="更新操作未完成" />
      <p v-else-if="updMsg" class="msg-tip" :class="{ ok: updMsgOk }">{{ updMsg }}</p>

      <!-- 3.5 远端签名公告与 AI 管家知识库热更新 -->
      <div class="sub-block">
        <div class="card-head-row">
          <h4>远端公告与 AI 管家知识库热更新</h4>
          <span class="qxc-pill" :class="rc.offline ? '' : 'emerald'">
            {{ rc.offline ? '离线降级' : (rc.pubkey_configured ? 'Ed25519 已验签' : '公钥未配置') }}
          </span>
          <span class="spacer" />
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="rcBusy" @click="syncRemoteNow">
            <QxcIcon name="ui-refresh" size="14" />
            <span>{{ rcBusy ? '同步中…' : '立即同步公告与知识库' }}</span>
          </button>
        </div>
        <p class="card-sub">
          无需升级 Studio 客户端，可按需只读拉取并验证 Ed25519 签名的官方通知与 AI 管家最新排障知识库；绝不上传本机数据或私钥。
        </p>
        <ul class="kv-list">
          <li><span>配置 revision</span><code>{{ rc.revision ?? 0 }}</code></li>
          <li><span>云端知识库</span><code>{{ rc.remote_kb?.kb_version ? `v${rc.remote_kb.kb_version}（${rc.remote_kb.file_count || 0} 篇）` : '暂无云端包' }}</code></li>
          <li><span>生效公告数</span><code>{{ (rc.notices || []).length }} 条</code></li>
          <li v-if="rc.version?.latest"><span>后台版本提示</span><code>{{ rc.version.latest }}</code></li>
          <li>
            <span>云端服务状态</span>
            <span class="rc-features">
              <span
                v-for="item in rcFeatureRows"
                :key="item.key"
                class="qxc-pill"
                :class="item.enabled ? 'emerald' : 'gold'"
                :title="item.message || (item.enabled ? '正常运行' : '维护中')"
              >{{ item.label }}：{{ item.enabled ? '正常' : '维护中' }}</span>
            </span>
          </li>
          <li><span>上次同步</span><code>{{ rc.last_checked_at ? fmtTs(rc.last_checked_at) : '暂无' }}</code></li>
        </ul>
        <div class="ops-row">
          <label class="rc-switch">
            <input type="checkbox" :checked="rc.auto_sync_enabled !== false" @change="toggleRcAuto($event.target.checked)" />
            <span>允许后台定期只读拉取（每 12 小时）</span>
          </label>
        </div>
        <p v-if="rcMsg" class="msg-tip" :class="{ ok: rcMsgOk }">{{ rcMsg }}</p>
      </div>
    </section>
  </div>
</template>

<script setup>
/**
 * 系统自检、凭据契约核查与版本更新组件。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import { sanitizeHttpUrl } from '../../utils/safeUrl'
import { copyUpgradePrompt } from '../../utils/upgradePrompt'

const app = useAppStore()
const router = useRouter()

// ---- 运行自检 ----
const checksBusy = ref(false)
const checksErr = ref(null)
const checksReport = ref(null)

async function runChecks(depth = 'quick') {
  checksBusy.value = true
  checksErr.value = null
  try {
    checksReport.value = await api.get('/api/system/checks', { query: { depth } })
  } catch (e) {
    checksErr.value = e
  } finally {
    checksBusy.value = false
  }
}

function levelPill(lvl) {
  if (lvl === 'ok') return 'emerald'
  if (lvl === 'warn') return 'gold'
  if (lvl === 'error') return 'rose'
  return ''
}

function levelIcon(lvl) {
  if (lvl === 'ok') return 'result-hit'
  if (lvl === 'warn') return 'studio-alert'
  if (lvl === 'error') return 'result-miss'
  return 'studio-info'
}

function levelLabel(lvl) {
  return { ok: '正常', warn: '警告', error: '异常', idle: '未启用' }[lvl] || lvl || '未知'
}

function jumpAction(item) {
  const action = typeof item === 'string' ? item : item?.action
  const key = typeof item === 'object' ? item?.key : ''
  if (action === 'data' || key === 'mcp') router.push('/data')
  else if (action === 'review' || key === 'settle') router.push('/review?tab=judgments')
  else if (key === 'datasources') router.push('/settings?tab=datasource')
  else if (key === 'sync') router.push('/settings?tab=backup')
  else if (key === 'credentials') router.push('/settings?tab=doctor')
  else if (action === 'settings') router.push('/settings?tab=llm')
}

function openLegalModal() {
  window.dispatchEvent(new CustomEvent('qxc:open-legal-modal'))
}

const copiedUpgradeAi = ref(false)

async function copyUpgradeInstruction() {
  const ok = await copyUpgradePrompt({
    currentVersion: upd.value.current_version,
    latestVersion: upd.value.latest,
    mustUpdate: !!upd.value.must_update,
  })
  if (ok) {
    copiedUpgradeAi.value = true
    setTimeout(() => { copiedUpgradeAi.value = false }, 2400)
  }
}

function openDoc(slug) {
  window.dispatchEvent(new CustomEvent('qxc:open-offline-docs', { detail: { slug } }))
}

// ---- 凭据自检 ----
const credBusy = ref(false)
const credErr = ref(null)
const credReport = ref(null)

const credKeys = computed(() => {
  const r = credReport.value
  if (!r) return []
  if (Array.isArray(r.keys)) return r.keys
  if (r.keys && typeof r.keys === 'object') {
    return Object.entries(r.keys).map(([key, info]) => ({ key, ...(typeof info === 'object' && info ? info : {}) }))
  }
  return Array.isArray(r.items) ? r.items : []
})

async function loadCredCheck() {
  credBusy.value = true
  credErr.value = null
  try {
    credReport.value = await api.get('/api/system/credentials-check')
  } catch (e) {
    credErr.value = e
  } finally {
    credBusy.value = false
  }
}

// ---- 版本更新 ----
const upd = ref({})
const safeDownloadUrl = computed(() => sanitizeHttpUrl((upd.value?.downloads || [])[0]))
const updBusy = ref(false)
const updMsg = ref('')
const updMsgOk = ref(true)
const updErrorDetail = ref(null)
const srcDraft = ref([])
const srcSaved = ref([])
const newSrc = ref('')
const srcBusy = ref(false)
const srcDirty = computed(() => JSON.stringify(srcDraft.value) !== JSON.stringify(srcSaved.value))

async function loadUpdate() {
  try {
    const [status, sources] = await Promise.all([
      api.get('/api/update/status'),
      api.get('/api/update/sources'),
    ])
    upd.value = status || {}
    const shown = sources?.stored?.length ? sources.stored : (sources?.sources || [])
    srcSaved.value = [...shown]
    srcDraft.value = [...shown]
    upd.value.env_override = !!sources?.env_override
    updErrorDetail.value = null
  } catch (e) {
    updErrorDetail.value = e
  }
}

async function checkUpdate() {
  updBusy.value = true
  updMsg.value = ''
  updErrorDetail.value = null
  try {
    const status = await api.post('/api/update/check')
    upd.value = status || {}
    updMsgOk.value = !status?.offline
    updMsg.value = status?.offline
      ? '所有清单源均不可达：已保持离线模式，本地功能不受影响。'
      : status?.has_update
        ? `发现新版本 ${status.latest}`
        : '检查完成：当前已是最新版本。'
  } catch (e) {
    updMsgOk.value = false
    updErrorDetail.value = e
  } finally {
    updBusy.value = false
  }
}

function addSrc() {
  const url = String(newSrc.value || '').trim()
  if (!url) return
  if (!url.toLowerCase().startsWith('https://')) {
    updMsg.value = '清单源必须是 https 地址'
    updMsgOk.value = false
    return
  }
  if (srcDraft.value.includes(url)) {
    updMsg.value = '该清单源已在列表中'
    updMsgOk.value = false
    return
  }
  if (srcDraft.value.length >= 6) {
    updMsg.value = '清单源最多 6 个'
    updMsgOk.value = false
    return
  }
  srcDraft.value = [...srcDraft.value, url]
  newSrc.value = ''
  updMsg.value = ''
}

function removeSrc(index) {
  srcDraft.value = srcDraft.value.filter((_, i) => i !== index)
}

function moveSrc(index, delta) {
  const target = index + delta
  if (target < 0 || target >= srcDraft.value.length) return
  const list = [...srcDraft.value]
  const [item] = list.splice(index, 1)
  list.splice(target, 0, item)
  srcDraft.value = list
}

function resetSrc() {
  srcDraft.value = [...srcSaved.value]
  updMsg.value = ''
}

async function saveSrc() {
  if (app.readonly) return
  srcBusy.value = true
  updMsg.value = ''
  updErrorDetail.value = null
  try {
    const saved = await api.put('/api/update/sources', { urls: srcDraft.value })
    srcSaved.value = [...(saved?.sources || [])]
    srcDraft.value = [...srcSaved.value]
    updMsgOk.value = true
    updMsg.value = `已保存 ${srcSaved.value.length} 个清单源`
  } catch (e) {
    updErrorDetail.value = e
  } finally {
    srcBusy.value = false
  }
}

function fmtTs(ts) {
  if (!ts) return '暂无'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

// ---- 远端签名公告与知识库热更新 ----
const RC_FEATURE_LABELS = {
  cloud_data: '云端数据',
  cloud_sync: '云同步',
  store: '能力商店',
}
const rc = ref({ auto_sync_enabled: true, notices: [], features: {}, version: {}, remote_kb: {} })
const rcBusy = ref(false)
const rcMsg = ref('')
const rcMsgOk = ref(true)
const rcFeatureRows = computed(() => {
  const feats = rc.value?.features || {}
  return Object.entries(RC_FEATURE_LABELS).map(([key, label]) => {
    const row = feats[key] || {}
    return {
      key,
      label,
      enabled: row.enabled !== false,
      message: String(row.message || '').trim(),
    }
  })
})

async function loadRemoteConfig() {
  try {
    const data = await api.get('/api/system/remote-config')
    if (data && typeof data === 'object') rc.value = data
  } catch {
    // 静默
  }
}

async function syncRemoteNow() {
  rcBusy.value = true
  rcMsg.value = ''
  try {
    const res = await api.post('/api/system/remote-config/sync', {})
    rc.value = res || rc.value
    rcMsgOk.value = !res?.offline
    rcMsg.value = res?.offline
      ? `远端暂不可达（已保留本地缓存）：${res?.error || '离线'}`
      : `同步完成：配置 revision=${res?.revision || 0}，云端知识库 v${res?.remote_kb?.kb_version || 0}。`
    window.dispatchEvent(new CustomEvent('qxc:remote-config-updated'))
  } catch (e) {
    rcMsgOk.value = false
    rcMsg.value = e?.msg || '同步失败'
  } finally {
    rcBusy.value = false
  }
}

async function toggleRcAuto(checked) {
  try {
    const res = await api.put('/api/system/remote-config/settings', { auto_sync_enabled: !!checked })
    rc.value = res || rc.value
    rcMsgOk.value = true
    rcMsg.value = checked ? '已开启定期自动拉取远端公告与知识库。' : '已关闭后台自动拉取（仅纯离线运行）。'
    window.dispatchEvent(new CustomEvent('qxc:privacy-changed'))
  } catch (e) {
    rcMsgOk.value = false
    rcMsg.value = e?.msg || '保存失败'
  }
}

onMounted(() => {
  runChecks('quick')
  loadCredCheck()
  loadUpdate()
  loadRemoteConfig()
})
</script>

<style scoped>
.sd-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.sec-card {
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.card-sub {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.65;
}
.hint {
  margin: 0;
  font-size: 13px;
  color: var(--ink-3);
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
.msg-tip {
  margin: 0;
  font-size: 13px;
  color: var(--rose-600);
}
.msg-tip.ok {
  color: var(--pitch-700);
  font-weight: 600;
}

.check-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.check-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 11px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
}
.chk-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-width: 200px;
}
.chk-main b {
  font-size: 13.5px;
  color: var(--ink-1);
}
.chk-main span {
  font-size: 12.5px;
  color: var(--ink-2);
}

.issues-box {
  padding: 12px 14px;
  border-radius: var(--r-lg);
  background: var(--gold-50);
  border: 1px solid rgba(217, 119, 6, 0.25);
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12.5px;
}
.rc-features {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
}
.issue-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.issue-fix {
  display: block;
  color: var(--ink-2);
  font-size: 12px;
  margin-top: 2px;
}

.sub-block {
  padding-top: 12px;
  border-top: 1px dashed var(--hairline-strong);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.sub-block h4 {
  margin: 0;
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}
.src-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.src-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.src-url {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  padding: 6px 10px;
  border-radius: var(--r-sm);
  background: var(--surface-tint);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.src-input {
  flex: 1;
  min-width: 220px;
  max-width: 440px;
}
.ops-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
.rc-switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ink-2);
  cursor: pointer;
}
.table-scroll {
  width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}
.sub-block :deep(.card-head-row),
.sec-card > .card-head-row {
  flex-wrap: wrap;
}
.sub-block .card-head-row h4 {
  flex-shrink: 0;
}
@media (max-width: 680px) {
  .sec-card {
    padding: 16px 14px;
  }
  .sub-block .card-head-row .spacer {
    display: none;
  }
  .sub-block .card-head-row h4 {
    flex-basis: 100%;
  }
}
</style>
