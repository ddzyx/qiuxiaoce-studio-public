<!--
  备份与云同步卡片（BackupSyncCard.vue）

  所属模块：web/src/components/settings/BackupSyncCard.vue
  主要职责：
  1. 免登录 .qxcbackup 本地离线备份/预览/原子恢复（/api/sync/backup/*）：无需账号即可导出整包、
     选择备份文件先校验预览（不落盘）、确认后原子替换恢复（含 SQLite 完整性校验与凭据零触碰）；
  2. 隐私四开关（/api/settings/privacy）；
  3. 云端同步（/api/sync/*）：需绑定账号且开启隐私「云端同步」，支持自动上传间隔、上传、差异预览、历史版本恢复与补装插件。
-->
<template>
  <div class="bs-wrap">
    <!-- ============ 1. 免登录 .qxcbackup 本地离线备份 ============ -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-download" mount="tinted" size="18" />
        <h3>离线整包备份与恢复（.qxcbackup）</h3>
        <span class="qxc-pill emerald">免登录 · 零凭据</span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="bakBusy" @click="loadLocalBackups">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新本机备份</span>
        </button>
      </div>
      <p class="card-sub">
        导出或恢复本地足球研究数据（推演会话、成果、判断库、账本、Prompt、材料、校准卡、用户资产、本地标准足球库与插件清单）；
        <b>不含二开工作台会话（<code>data/dev-sessions/</code>）、AI 管家排障会话（<code>data/ops-sessions/</code>）及两者独立引擎运行记忆</b>（刻意保留在本机），
        <b>绝不打包或覆盖任何 API Key 与登录凭据</b>。恢复前会先在内存做 SHA256 与凭据特征校验，并在暂存区完成 SQLite 完整性检查后原子替换。
      </p>

      <div class="ops-row">
        <button
          class="qxc-btn qxc-btn-primary"
          type="button"
          :disabled="bakBusy || app.readonly"
          @click="exportLocalBackup"
        >
          <QxcIcon name="studio-download" size="15" />
          <span>{{ bakBusy === 'export' ? '打包中…' : '导出 .qxcbackup 备份' }}</span>
        </button>
        <label
          class="qxc-btn"
          :class="{ disabled: bakBusy || app.readonly }"
          :title="app.readonly ? app.readonlyHint : '选择 .qxcbackup 文件，先校验预览再决定是否恢复'"
        >
          <QxcIcon name="studio-upload" size="15" />
          <span>{{ bakBusy === 'inspect' ? '校验中…' : '选择备份文件预览并恢复…' }}</span>
          <input
            type="file"
            accept=".qxcbackup,.zip"
            hidden
            :disabled="bakBusy || app.readonly"
            @change="onPickBackupFile"
          />
        </label>
      </div>

      <ErrorNotice v-if="bakErrorDetail" compact :error="bakErrorDetail" title="离线备份操作未完成" />
      <div v-else-if="bakMsg" class="ok-tip">
        <QxcIcon name="studio-check" size="15" />
        <span>{{ bakMsg }}</span>
      </div>

      <!-- 预览结果面板 -->
      <div v-if="bakInspect" class="inspect-box">
        <div class="card-head-row">
          <QxcIcon name="studio-check" size="16" />
          <b>待恢复备份校验通过：{{ pickedBackupFile?.name }}</b>
          <span class="qxc-pill emerald">{{ bakInspect.valid ? '格式与校验和有效' : '待确认' }}</span>
          <span class="spacer" />
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="bakBusy === 'restore'" @click="clearInspect">
            取消
          </button>
        </div>
        <ul class="kv-list">
          <li><span>创建时间</span><code>{{ fmtTs(bakInspect.created_at) }}</code></li>
          <li><span>文件总数</span><code>{{ bakInspect.file_count ?? 0 }} 个（{{ formatBytes(bakInspect.total_bytes) }}）</code></li>
          <li><span>校验和</span><code class="mono-clip">{{ bakInspect.sha256 || '暂无' }}</code></li>
          <li v-if="bakCountsText"><span>数据摘要</span><code>{{ bakCountsText }}</code></li>
        </ul>
        <div v-if="(bakInspect.entries || []).length" class="entries-preview">
          <span class="ep-title">包含文件预览（前 {{ Math.min(bakInspect.entries.length, 10) }} 项）：</span>
          <ul class="ep-list">
            <li v-for="e in bakInspect.entries.slice(0, 10)" :key="e.path">
              <code>{{ e.path }}</code>
              <span>{{ formatBytes(e.size) }}</span>
            </li>
          </ul>
        </div>
        <div class="ops-row">
          <button
            class="qxc-btn qxc-btn-primary"
            type="button"
            :disabled="bakBusy === 'restore' || app.readonly"
            @click="confirmLocalRestore"
          >{{ bakBusy === 'restore' ? '原子恢复中…' : '确认原子恢复到本地' }}</button>
        </div>
      </div>

      <!-- 本机滚动备份清单 -->
      <div class="sub-block">
        <h4>本机滚动备份文件（data/backups）</h4>
        <div v-if="localBackups.length" class="table-wrap">
          <table class="qxc-table">
            <thead>
              <tr><th>文件名</th><th>大小</th><th>创建时间</th><th>摘要</th></tr>
            </thead>
            <tbody>
              <tr v-for="b in localBackups" :key="b.filename">
                <td><code>{{ b.filename }}</code></td>
                <td class="num">{{ formatBytes(b.size) }}</td>
                <td class="num">{{ fmtTs(b.created_at) }}</td>
                <td>{{ formatCounts(b.counts) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="hint">暂无本机自动备份文件（可在「定时任务」标签页开启定期滚动备份）</p>
      </div>
    </section>

    <!-- ============ 2. 隐私开关 ============ -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="access-lock" mount="tinted" size="18" />
        <h3>隐私开关</h3>
      </div>
      <p class="card-sub">全部默认关闭；任何云端上报或同步均需显式开启。</p>
      <ul class="switch-list">
        <li v-for="p in PRIVACY_ITEMS" :key="p.key" class="switch-row">
          <div class="sw-text">
            <b>{{ p.name }}</b>
            <span>{{ p.desc }}</span>
          </div>
          <button
            class="switch"
            :class="{ on: privacy[p.key] }"
            type="button"
            role="switch"
            :aria-checked="!!privacy[p.key]"
            :disabled="app.readonly"
            @click="togglePrivacy(p.key)"
          ><i /></button>
        </li>
      </ul>
      <div v-if="privacySaved" class="ok-tip">
        <QxcIcon name="studio-check" size="15" />
        <span>{{ privacyNote }}</span>
      </div>
      <ErrorNotice v-if="privacyErrorDetail" compact :error="privacyErrorDetail" title="隐私设置操作失败" />
    </section>

    <!-- ============ 3. 云端同步 ============ -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-sync" mount="tinted" size="18" />
        <h3>云端同步</h3>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="loadSync">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新状态</span>
        </button>
      </div>
      <p class="card-sub">
        将文本研究数据、自建资产与已装插件清单同步至球小策账号；二进制材料、壁纸与凭据永不上传。
      </p>

      <ul class="kv-list">
        <li><span>同步开关</span><code>{{ sync.enabled ? '已开启' : '已关闭（请在上方「隐私开关」打开）' }}</code></li>
        <li><span>账号状态</span><code>{{ sync.linked ? '已绑定球小策账号' : '未绑定（需先在「数据源与账号」登录）' }}</code></li>
        <li><span>端到端加密</span><code>{{ sync.e2ee_enabled ? '已开启（仅本机持有加密口令）' : '未开启（可选）' }}</code></li>
        <li><span>设备标识</span><code>{{ sync.device_id || '暂无' }}</code></li>
        <li><span>本机数据</span><code>{{ countsText }}</code></li>
        <li><span>云端版本</span><code>{{ sync.remote_seen ? `第 ${sync.remote_seen} 版` : '暂无' }}</code></li>
        <li><span>上次上传</span><code>{{ fmtTs(sync.last_push_at) }}</code></li>
        <li><span>上次恢复</span><code>{{ fmtTs(sync.last_pull_at) }}</code></li>
      </ul>

      <div class="e2ee-box">
        <div class="set-row">
          <label class="row-lbl" for="sync-e2ee">加密口令</label>
          <input
            id="sync-e2ee"
            v-model="e2eePassphrase"
            class="qxc-input e2ee-input"
            type="password"
            autocomplete="new-password"
            :placeholder="sync.e2ee_enabled ? '输入新口令可更换（至少 6 位）' : '可选，至少 6 位字符'"
            :disabled="!!syncBusy || app.readonly"
          />
          <button
            class="qxc-btn qxc-btn-sm"
            type="button"
            :disabled="!!syncBusy || app.readonly || !e2eePassphrase.trim()"
            @click="savePassphrase(e2eePassphrase)"
          >
            {{ syncBusy === 'e2ee' ? '保存中…' : (sync.e2ee_enabled ? '更换口令' : '开启加密') }}
          </button>
          <button
            v-if="sync.e2ee_enabled"
            class="qxc-btn qxc-btn-ghost qxc-btn-sm"
            type="button"
            :disabled="!!syncBusy || app.readonly"
            @click="clearPassphrase"
          >
            关闭加密
          </button>
        </div>
        <p class="hint">
          开启后，上传到云端的备份内容会先在本机加密，跨设备恢复时需输入同一口令；口令仅保存在当前设备，请妥善保管，忘记口令将无法恢复历史加密备份。
        </p>
      </div>

      <div class="set-row">
        <label class="row-lbl" for="sync-auto">自动上传</label>
        <select
          id="sync-auto"
          v-model.number="autoInterval"
          class="qxc-select"
          :disabled="!!syncBusy || app.readonly"
          @change="saveAuto"
        >
          <option v-for="c in autoChoices" :key="c.value" :value="c.value">{{ c.label }}</option>
        </select>
        <span v-if="auto.next_run_at" class="hint">下次：{{ fmtTs(auto.next_run_at) }}</span>
      </div>

      <div class="ops-row">
        <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="!!syncBusy || app.readonly" @click="doPush">
          <QxcIcon name="studio-upload" size="14" />
          <span>{{ syncBusy === 'push' ? '上传中…' : '立即上传到云端' }}</span>
        </button>
        <button class="qxc-btn qxc-btn-sm" type="button" :disabled="!!syncBusy || app.readonly" @click="doPreview(null)">
          <QxcIcon name="studio-download" size="14" />
          <span>{{ syncBusy === 'preview' ? '比对中…' : '从云端恢复（先看差异）' }}</span>
        </button>
      </div>

      <ErrorNotice v-if="syncErrorDetail" compact :error="syncErrorDetail" title="云同步操作未完成" />
      <p v-else-if="syncMsg" class="msg-tip" :class="{ ok: syncOk }">{{ syncMsg }}</p>

      <!-- 云端历史版本 -->
      <div class="sub-block">
        <div class="sub-head-row">
          <h4>云端历史版本</h4>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="!!syncBusy" @click="loadSnapshots">
            <QxcIcon name="ui-refresh" size="13" />
            <span>刷新列表</span>
          </button>
        </div>
        <ul v-if="syncSnapshots.length" class="kv-list">
          <li v-for="s in syncSnapshots" :key="s.rev">
            <span>第 {{ s.rev }} 版</span>
            <div class="snap-right">
              <code>{{ fmtTs(s.created_at) }} · {{ snapCounts(s) }}</code>
              <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="!!syncBusy || app.readonly" @click="doPreview(s.rev)">
                用这一版恢复
              </button>
            </div>
          </li>
        </ul>
        <p v-else class="hint">{{ snapshotsHint }}</p>
      </div>

      <!-- 快照缺失插件补装 -->
      <div class="sub-block">
        <div class="sub-head-row">
          <h4>快照里的缺失插件</h4>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="!!syncBusy" @click="loadMissing">检查缺失</button>
        </div>
        <ul v-if="syncMissing.length" class="kv-list">
          <li v-for="p in syncMissing" :key="p.id">
            <span>{{ p.name || p.id }}</span>
            <div class="snap-right">
              <code>v{{ p.version || '?' }} · L{{ p.level }}{{ p.needs_confirmation ? ' · 需确认权限' : '' }}</code>
              <button class="qxc-btn qxc-btn-sm" type="button" :disabled="!!syncBusy || app.readonly" @click="installMissing(p)">
                补装
              </button>
            </div>
          </li>
        </ul>
        <p v-else class="hint">{{ missingHint }}</p>
      </div>
    </section>

    <!-- 云端差异预览弹窗 -->
    <div v-if="preview" class="qxc-modal-mask" @click.self="preview = null">
      <div class="qxc-modal-card modal-md">
        <div class="modal-head">
          <div class="modal-title-row">
            <QxcIcon name="studio-sync" mount="tinted" size="18" />
            <h3>云端恢复差异预览（第 {{ preview.revision }} 版）</h3>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="preview = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="modal-body">
          <p class="card-sub">快照时间 {{ fmtTs(preview.snapshot_at) }}；确认后按较新者合并写入本机。</p>
          <div class="diff-sum">
            <span class="qxc-pill emerald">新增 {{ preview.summary?.added ?? 0 }}</span>
            <span class="qxc-pill blue">更新 {{ preview.summary?.updated ?? 0 }}</span>
            <span class="qxc-pill">保留本地 {{ preview.summary?.keep_local ?? 0 }}</span>
            <span class="qxc-pill gold">冲突 {{ preview.summary?.conflicts ?? 0 }}</span>
          </div>
          <ul class="kv-list">
            <li v-if="preview.sessions?.add?.length">
              <span>新增会话</span>
              <code>{{ preview.sessions.add.map((s) => s.title).slice(0, 5).join('、') }}</code>
            </li>
            <li v-if="preview.messages?.add"><span>补入消息</span><code>{{ preview.messages.add }} 条</code></li>
            <li v-if="preview.reports?.add"><span>补入成果</span><code>{{ preview.reports.add }} 篇</code></li>
            <li v-if="preview.user_assets && (preview.user_assets.add.length || preview.user_assets.update.length)">
              <span>自建资产</span>
              <code>新增 {{ preview.user_assets.add.length }}，更新 {{ preview.user_assets.update.length }}</code>
            </li>
          </ul>
          <ErrorNotice v-if="pullErrDetail" compact :error="pullErrDetail" title="云端恢复失败" />
        </div>
        <div class="modal-foot">
          <button class="qxc-btn qxc-btn-ghost" type="button" @click="preview = null">取消</button>
          <button class="qxc-btn qxc-btn-primary" type="button" :disabled="!!syncBusy" @click="doPull">
            {{ syncBusy === 'pull' ? '恢复中…' : '确认恢复' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 离线备份（.qxcbackup）、隐私四开关与云端同步卡片组件。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, errorFromResponse } from '../../api/client'
import { useAppStore } from '../../stores/app'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'

const PRIVACY_ITEMS = [
  { key: 'telemetry_enabled', name: '问题反馈诊断', desc: '仅在你主动提交反馈时附带诊断信息；日常不采集内容' },
  { key: 'sync_enabled', name: '云端同步', desc: '会话、成果、Prompt、记忆与自建资产同步到球小策账号' },
  { key: 'training_consent', name: '训练改进（暂未接入）', desc: '保留项：当前开启也不会把对话用于训练' },
  { key: 'attachment_sync_enabled', name: '附件同步（暂未接入）', desc: '保留项：仅文本材料随云端同步上传，二进制材料与壁纸不上传' },
]

const AUTO_LABELS = {
  0: '关闭（仅手动）', 30: '每 30 分钟', 60: '每 1 小时',
  180: '每 3 小时', 360: '每 6 小时', 720: '每 12 小时', 1440: '每天',
}

const app = useAppStore()

// ---- 本地 .qxcbackup 备份 ----
const bakBusy = ref('')
const bakMsg = ref('')
const bakErrorDetail = ref(null)
const pickedBackupFile = ref(null)
const bakInspect = ref(null)
const localBackups = ref([])

function formatBytes(bytes) {
  const n = Number(bytes || 0)
  if (!n || Number.isNaN(n)) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(2)} MB`
}

function formatCounts(c) {
  if (!c || typeof c !== 'object') return '暂无'
  const parts = []
  if (c.sessions != null) parts.push(`会话 ${c.sessions}`)
  if (c.reports != null) parts.push(`成果 ${c.reports}`)
  if (c.judgments != null) parts.push(`判断 ${c.judgments}`)
  if (c.materials != null) parts.push(`材料 ${c.materials}`)
  if (c.user_assets != null) parts.push(`资产 ${c.user_assets}`)
  return parts.join(' · ') || '暂无'
}

const bakCountsText = computed(() => formatCounts(bakInspect.value?.counts))

async function loadLocalBackups() {
  try {
    const res = await api.get('/api/sync/backup/local-list')
    localBackups.value = Array.isArray(res?.items) ? res.items : (Array.isArray(res) ? res : [])
  } catch {
    localBackups.value = []
  }
}

async function exportLocalBackup() {
  if (app.readonly || bakBusy.value) return
  bakBusy.value = 'export'
  bakMsg.value = ''
  bakErrorDetail.value = null
  try {
    const resp = await api.raw('/api/sync/backup/export')
    if (!resp.ok) throw await errorFromResponse(resp, { method: 'GET', path: '/api/sync/backup/export' })
    const blob = await resp.blob()
    const disp = resp.headers.get('Content-Disposition') || ''
    const m = disp.match(/filename\*?=(?:UTF-8'')?"?([^";]+)"?/i)
    const fname = m ? decodeURIComponent(m[1]) : `qxc-backup-${new Date().toISOString().slice(0, 10)}.qxcbackup`
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = fname
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1500)
    bakMsg.value = `已导出离线备份：${fname}（${formatBytes(blob.size)}）`
  } catch (e) {
    bakErrorDetail.value = e
  } finally {
    bakBusy.value = ''
  }
}

async function onPickBackupFile(ev) {
  const file = ev.target.files?.[0]
  ev.target.value = ''
  if (!file || app.readonly) return
  bakBusy.value = 'inspect'
  bakMsg.value = ''
  bakErrorDetail.value = null
  bakInspect.value = null
  pickedBackupFile.value = file
  try {
    const fd = new FormData()
    fd.append('file', file)
    bakInspect.value = await api.upload('/api/sync/backup/inspect', fd)
  } catch (e) {
    pickedBackupFile.value = null
    bakErrorDetail.value = e
  } finally {
    bakBusy.value = ''
  }
}

function clearInspect() {
  bakInspect.value = null
  pickedBackupFile.value = null
}

async function confirmLocalRestore() {
  if (!pickedBackupFile.value || app.readonly) return
  if (!window.confirm('确认使用该备份文件原子恢复本地数据？（凭据与环境变量不会被覆盖）')) return
  bakBusy.value = 'restore'
  bakMsg.value = ''
  bakErrorDetail.value = null
  try {
    const fd = new FormData()
    fd.append('file', pickedBackupFile.value)
    const res = await api.upload('/api/sync/backup/restore', fd)
    bakInspect.value = null
    pickedBackupFile.value = null
    bakMsg.value = `离线恢复完成：共替换 ${res?.restored_files ?? 0} 个文件`
    await Promise.all([loadLocalBackups(), loadSync()])
    await app.refreshMetrics?.()
  } catch (e) {
    bakErrorDetail.value = e
  } finally {
    bakBusy.value = ''
  }
}

// ---- 隐私开关 ----
const privacy = ref({})
const privacySaved = ref(false)
const privacyNote = ref('')
const privacyErrorDetail = ref(null)
let privacyTimer = 0

async function loadPrivacy() {
  try {
    privacy.value = await api.get('/api/settings/privacy')
    privacyErrorDetail.value = null
  } catch (e) {
    privacyErrorDetail.value = e
  }
}

async function togglePrivacy(key) {
  if (app.readonly) return
  const next = !privacy.value[key]
  privacy.value = { ...privacy.value, [key]: next }
  try {
    privacy.value = await api.put('/api/settings/privacy', { [key]: next })
    window.dispatchEvent(new CustomEvent('qxc:privacy-changed'))
    privacySaved.value = true
    privacyNote.value = key === 'sync_enabled' ? '已保存，云端同步开关即时生效' : '已保存'
    clearTimeout(privacyTimer)
    privacyTimer = setTimeout(() => (privacySaved.value = false), 2200)
    if (key === 'sync_enabled') await loadSync()
  } catch (e) {
    privacy.value = { ...privacy.value, [key]: !next }
    privacyErrorDetail.value = e
  }
}

// ---- 云同步 ----
const sync = ref({})
const syncBusy = ref('')
const syncMsg = ref('')
const syncOk = ref(false)
const syncErrorDetail = ref(null)
const autoInterval = ref(0)
const autoSavedInterval = ref(0)
const autoChoices = ref([{ value: 0, label: AUTO_LABELS[0] }])
const auto = ref({})
const e2eePassphrase = ref('')
const syncSnapshots = ref([])
const snapshotsHint = ref('暂无云端历史快照')
const syncMissing = ref([])
const missingHint = ref('点「检查缺失」比对云端快照与本机插件')
const preview = ref(null)
const previewRev = ref(null)
const pullErrDetail = ref(null)

const countsText = computed(() => {
  const c = sync.value?.counts
  if (!c) return '暂无'
  return `会话 ${c.sessions ?? 0} · 消息 ${c.messages ?? 0} · 成果 ${c.reports ?? 0} · Prompt ${c.prompts ?? 0} · 记忆 ${c.memory_files ?? 0}`
})

function snapCounts(s) {
  const c = s?.counts || {}
  const parts = []
  if (c.sessions !== undefined) parts.push(`会话 ${c.sessions}`)
  if (c.user_assets !== undefined) parts.push(`资产 ${c.user_assets}`)
  if (c.plugins !== undefined) parts.push(`插件 ${c.plugins}`)
  parts.push(`${((s?.bytes || 0) / 1024).toFixed(1)} KB`)
  return parts.join(' · ')
}

async function loadSync() {
  try {
    sync.value = await api.get('/api/sync/status')
    autoInterval.value = sync.value.auto_interval_minutes ?? 0
    autoSavedInterval.value = autoInterval.value
    autoChoices.value = (sync.value.auto_interval_choices || [0]).map((v) => ({
      value: v,
      label: AUTO_LABELS[v] || `每 ${v} 分钟`,
    }))
    auto.value = await api.get('/api/sync/auto')
    syncErrorDetail.value = null
    await loadSnapshots()
  } catch (e) {
    syncErrorDetail.value = e
  }
}

async function saveAuto() {
  if (app.readonly) return
  try {
    await api.put('/api/sync/auto', { interval_minutes: autoInterval.value })
    auto.value = await api.get('/api/sync/auto')
    autoSavedInterval.value = autoInterval.value
    syncOk.value = true
    syncMsg.value = autoInterval.value === 0 ? '已关闭自动上传' : `已设为每 ${autoInterval.value} 分钟自动上传`
  } catch (e) {
    autoInterval.value = autoSavedInterval.value
    syncOk.value = false
    syncErrorDetail.value = e
  }
}

async function savePassphrase(value) {
  if (app.readonly) return
  syncBusy.value = 'e2ee'
  syncMsg.value = ''
  syncErrorDetail.value = null
  try {
    const res = await api.put('/api/sync/passphrase', { passphrase: value })
    e2eePassphrase.value = ''
    sync.value = { ...sync.value, e2ee_enabled: !!res?.e2ee_enabled }
    syncOk.value = true
    syncMsg.value = res?.e2ee_enabled ? '已开启云端同步加密，后续上传将先在本机加密' : '已关闭云端同步加密'
  } catch (e) {
    syncOk.value = false
    syncErrorDetail.value = e
  } finally {
    syncBusy.value = ''
  }
}

async function clearPassphrase() {
  if (app.readonly) return
  if (!window.confirm('关闭后本机将清除加密口令，此后恢复历史加密备份时需重新输入原口令。确定关闭？')) return
  await savePassphrase('')
}

async function doPush() {
  if (app.readonly) return
  syncBusy.value = 'push'
  syncMsg.value = ''
  syncErrorDetail.value = null
  try {
    const r = await api.post('/api/sync/push')
    syncOk.value = true
    syncMsg.value = `已上传到云端（第 ${r.revision} 版，${(r.bytes / 1024).toFixed(1)} KB）`
    await loadSync()
  } catch (e) {
    syncOk.value = false
    syncErrorDetail.value = e
  } finally {
    syncBusy.value = ''
  }
}

async function doPreview(rev = null) {
  if (app.readonly) return
  syncBusy.value = 'preview'
  syncMsg.value = ''
  syncErrorDetail.value = null
  pullErrDetail.value = null
  previewRev.value = rev
  try {
    preview.value = await api.post('/api/sync/preview', null, { query: rev ? { rev } : undefined })
  } catch (e) {
    syncErrorDetail.value = e
  } finally {
    syncBusy.value = ''
  }
}

async function doPull() {
  if (app.readonly) return
  syncBusy.value = 'pull'
  pullErrDetail.value = null
  try {
    const r = await api.post('/api/sync/pull', {
      restore: true,
      expect_revision: preview.value?.revision ?? null,
      expect_state: preview.value?.local_state ?? null,
      rev: previewRev.value ?? null,
    })
    const a = r.applied || {}
    preview.value = null
    previewRev.value = null
    syncOk.value = true
    syncMsg.value = `已恢复：新增会话 ${a.sessions_added ?? 0}、消息 ${a.messages_added ?? 0}、成果 ${a.reports_added ?? 0}`
    await Promise.all([loadSync(), loadMissing()])
    await app.refreshMetrics?.()
  } catch (e) {
    pullErrDetail.value = e
  } finally {
    syncBusy.value = ''
  }
}

async function loadSnapshots() {
  if (!sync.value?.enabled || !sync.value?.linked) {
    syncSnapshots.value = []
    snapshotsHint.value = !sync.value?.enabled ? '开启「云端同步」开关后可查看云端快照。' : '绑定账号后可查看云端快照。'
    return
  }
  try {
    const r = await api.get('/api/sync/snapshots')
    syncSnapshots.value = r?.list || []
    snapshotsHint.value = syncSnapshots.value.length ? '' : '暂无云端快照'
  } catch (e) {
    syncSnapshots.value = []
    snapshotsHint.value = e?.msg || '云端快照读取失败'
  }
}

async function loadMissing() {
  try {
    const r = await api.get('/api/sync/missing-plugins')
    syncMissing.value = r?.missing || []
    missingHint.value = syncMissing.value.length ? '' : '快照里的插件本机都已安装（或无插件清单）'
  } catch (e) {
    syncMissing.value = []
    missingHint.value = e?.msg || '缺失插件比对失败'
  }
}

async function installMissing(item, forceConfirm = false) {
  if (app.readonly) return
  const needsConfirm = forceConfirm || !!item.needs_confirmation
  if (needsConfirm && !window.confirm(
    `「${item.name || item.id}」包含本机扩展能力（L${item.level}），确认安装并授权吗？\n\n请仅安装你信任的扩展。`,
  )) return
  syncBusy.value = 'install'
  syncErrorDetail.value = null
  try {
    const r = await api.post('/api/sync/install-missing', {
      ids: [item.id],
      confirm: needsConfirm ? [item.id] : [],
    })
    const pendingList = r?.needs_confirmation || []
    if (pendingList.length && !needsConfirm) {
      const pending = pendingList[0]
      syncBusy.value = ''
      await installMissing({ ...item, level: pending.level || item.level, needs_confirmation: true }, true)
      return
    }
    syncOk.value = true
    syncMsg.value = (r?.installed || []).length ? `已补装：${r.installed.map((x) => x.id).join('、')}` : '补装请求已处理'
    await Promise.all([loadMissing(), loadSync()])
  } catch (e) {
    syncErrorDetail.value = e
  } finally {
    syncBusy.value = ''
  }
}

function fmtTs(ts) {
  if (!ts) return '暂无'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

onMounted(() => {
  loadLocalBackups()
  loadPrivacy()
  loadSync()
})

onUnmounted(() => {
  clearTimeout(privacyTimer)
})
</script>

<style scoped>
.bs-wrap {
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
.ops-row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
}
.ops-row .qxc-btn.disabled {
  opacity: 0.5;
  pointer-events: none;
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

.inspect-box {
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.2);
  border-radius: var(--r-lg);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.mono-clip {
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.entries-preview {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12px;
}
.ep-title {
  color: var(--ink-2);
  font-weight: 700;
}
.ep-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ep-list li {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  color: var(--ink-2);
}

.sub-block {
  padding-top: 12px;
  border-top: 1px dashed var(--hairline-strong);
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow-x: auto;
}
.sub-block h4 {
  margin: 0;
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}
.sub-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.snap-right {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.switch-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.switch-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
}
.sw-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.sw-text b {
  font-size: 13.5px;
  color: var(--ink-1);
}
.sw-text span {
  font-size: 12px;
  color: var(--ink-2);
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

.set-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.e2ee-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
}
.e2ee-input {
  min-width: 210px;
  max-width: 280px;
}
.row-lbl {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-2);
  min-width: 68px;
}

.modal-md { max-width: 580px; }
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--hairline);
}
.modal-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.modal-head h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
  color: var(--ink-1);
}
.modal-body {
  padding: 18px 20px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 14px 20px;
  background: var(--surface-tint);
  border-top: 1px solid var(--hairline);
}
.diff-sum {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
