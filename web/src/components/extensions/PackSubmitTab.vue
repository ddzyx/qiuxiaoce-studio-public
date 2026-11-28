<!--
  打包为插件与投稿商店标签页（PackSubmitTab.vue）

  所属模块：web/src/components/extensions/PackSubmitTab.vue
  主要职责：
  1. 勾选本机 5 类自建资产（Skills / Agent 角色 / Rules / 快捷 Prompt / 报告模板）；
  2. 填写 manifest v2（L1 资产包）元信息，校验格式并执行本地合规自检与打包下载 ZIP（POST /api/workshop/pack-plugin）；
  3. 结构化渲染 audit.checks 对象数组（{rule, passed, detail}），彻底消除 [object Object] 问题；
  4. 提交至商店审核（POST /api/workshop/submit-plugin）与查询我的投稿记录（GET /api/plugins/store/mine）。
-->
<template>
  <div class="pk-wrap">
    <ErrorNotice v-if="loadError" :error="loadErrorDetail || loadError" title="可导出资产加载失败" />

    <!-- 步骤 1：选择自建资产 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-file" mount="tinted" size="18" />
        <h3>1. 选择要打包的自建资产</h3>
        <span class="qxc-pill" :class="selectedAssetCount ? 'emerald' : ''">
          已选 {{ selectedAssetCount }} 项（至少 1 项）
        </span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="loadAssets">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新资产清单</span>
        </button>
      </div>
      <p class="card-sub">
        内置与系统保留资产只读不参与导出；打包过程自动执行高置信密钥扫描与合规措辞自检。
      </p>

      <div class="asset-groups">
        <!-- Skills -->
        <div class="asset-group">
          <div class="ag-head">
            <span>技能（{{ exportableSkills.length }}）</span>
            <button
              v-if="exportableSkills.length"
              class="link-btn"
              type="button"
              @click="toggleGroup('skills', exportableSkills.map((s) => s.key))"
            >{{ isGroupAllSelected('skills', exportableSkills.map((s) => s.key)) ? '取消全选' : '全选' }}</button>
          </div>
          <div v-if="exportableSkills.length" class="ag-list">
            <label v-for="s in exportableSkills" :key="s.key" class="asset-check">
              <input v-model="form.skills" type="checkbox" :value="s.key" />
              <span class="ac-name">{{ s.name }}</span>
              <code>{{ s.key }}</code>
            </label>
          </div>
          <p v-else class="ag-empty">暂无自建 Skill</p>
        </div>

        <!-- Agents -->
        <div class="asset-group">
          <div class="ag-head">
            <span>Agent 角色（{{ exportableAgents.length }}）</span>
            <button
              v-if="exportableAgents.length"
              class="link-btn"
              type="button"
              @click="toggleGroup('agents', exportableAgents.map((a) => agentExportKey(a)))"
            >{{ isGroupAllSelected('agents', exportableAgents.map((a) => agentExportKey(a))) ? '取消全选' : '全选' }}</button>
          </div>
          <div v-if="exportableAgents.length" class="ag-list">
            <label v-for="a in exportableAgents" :key="a.key" class="asset-check">
              <input v-model="form.agents" type="checkbox" :value="agentExportKey(a)" />
              <span class="ac-name">{{ a.name }}</span>
              <code>{{ agentExportKey(a) }}</code>
            </label>
          </div>
          <p v-else class="ag-empty">暂无自建 Agent 角色</p>
        </div>

        <!-- Rules -->
        <div class="asset-group">
          <div class="ag-head">
            <span>规则（{{ exportableRules.length }}）</span>
            <button
              v-if="exportableRules.length"
              class="link-btn"
              type="button"
              @click="toggleGroup('rules', exportableRules.map((r) => r.key))"
            >{{ isGroupAllSelected('rules', exportableRules.map((r) => r.key)) ? '取消全选' : '全选' }}</button>
          </div>
          <div v-if="exportableRules.length" class="ag-list">
            <label v-for="r in exportableRules" :key="r.key" class="asset-check">
              <input v-model="form.rules" type="checkbox" :value="r.key" />
              <span class="ac-name">{{ r.name }}</span>
              <code>{{ r.key }}</code>
            </label>
          </div>
          <p v-else class="ag-empty">暂无自建规则（内置规则只读；自建规则目录为 <code>user-assets/rules/*.md</code>）</p>
        </div>

        <!-- Prompts -->
        <div class="asset-group">
          <div class="ag-head">
            <span>快捷 Prompt（{{ exportablePrompts.length }}）</span>
            <button
              v-if="exportablePrompts.length"
              class="link-btn"
              type="button"
              @click="toggleGroup('prompts', exportablePrompts.map((p) => p.id))"
            >{{ isGroupAllSelected('prompts', exportablePrompts.map((p) => p.id)) ? '取消全选' : '全选' }}</button>
          </div>
          <div v-if="exportablePrompts.length" class="ag-list">
            <label v-for="p in exportablePrompts" :key="p.id" class="asset-check">
              <input v-model="form.prompts" type="checkbox" :value="p.id" />
              <span class="ac-name">{{ p.name }}</span>
              <code>#{{ p.id }}</code>
            </label>
          </div>
          <p v-else class="ag-empty">暂无自建快捷 Prompt</p>
        </div>

        <!-- Report Prompts -->
        <div class="asset-group">
          <div class="ag-head">
            <span>报告模板（{{ exportableReportPrompts.length }}）</span>
            <button
              v-if="exportableReportPrompts.length"
              class="link-btn"
              type="button"
              @click="toggleGroup('report_prompts', exportableReportPrompts.map((t) => t.key))"
            >{{ isGroupAllSelected('report_prompts', exportableReportPrompts.map((t) => t.key)) ? '取消全选' : '全选' }}</button>
          </div>
          <div v-if="exportableReportPrompts.length" class="ag-list">
            <label v-for="t in exportableReportPrompts" :key="t.key" class="asset-check">
              <input v-model="form.report_prompts" type="checkbox" :value="t.key" />
              <span class="ac-name">{{ t.title || t.key }}</span>
              <code>{{ t.key }}</code>
            </label>
          </div>
          <p v-else class="ag-empty">暂无自建报告模板（可在「模板与 Prompt」标签页新建后打包）</p>
        </div>
      </div>
    </section>

    <!-- 步骤 2：填写元信息与动作 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-rocket" mount="tinted" size="18" />
        <h3>2. 插件元信息与打包投稿</h3>
      </div>
      <div class="form-grid">
        <label class="field">
          <span class="lbl">插件 ID（2-64 位小写字母、数字、连字符）</span>
          <input v-model.trim="form.id" class="qxc-input" maxlength="64" placeholder="my-football-kit" />
          <span v-if="packIdHint" class="field-hint err">{{ packIdHint }}</span>
        </label>
        <label class="field">
          <span class="lbl">插件名称（1-64 字）</span>
          <input v-model.trim="form.name" class="qxc-input" maxlength="64" placeholder="我的赛前分析资产包" />
        </label>
      </div>
      <div class="form-grid three">
        <label class="field">
          <span class="lbl">版本号（x.y.z）</span>
          <input v-model.trim="form.version" class="qxc-input" maxlength="32" placeholder="0.1.0" />
          <span v-if="packVersionHint" class="field-hint err">{{ packVersionHint }}</span>
        </label>
        <label class="field">
          <span class="lbl">作者名称（选填）</span>
          <input v-model.trim="form.author_name" class="qxc-input" maxlength="60" placeholder="个人创作者" />
        </label>
        <label class="field">
          <span class="lbl">开源协议</span>
          <select v-model="form.license_spdx" class="qxc-select">
            <option value="MIT">MIT</option>
            <option value="Apache-2.0">Apache-2.0</option>
            <option value="BSD-3-Clause">BSD-3-Clause</option>
            <option value="GPL-3.0-only">GPL-3.0-only</option>
          </select>
        </label>
      </div>
      <label class="field">
        <span class="lbl">插件简介（1-300 字，客观说明用途）</span>
        <input
          v-model.trim="form.description"
          class="qxc-input"
          maxlength="300"
          placeholder="包含赛前结构化报告模板与辅助分析技能"
        />
      </label>
      <div class="form-grid">
        <label class="field">
          <span class="lbl">商店分类（投稿商店时使用）</span>
          <select v-model="form.category" class="qxc-select">
            <option value="prompts">提示词与模板</option>
            <option value="analysis">分析方法</option>
            <option value="tools">效率工具</option>
            <option value="data">数据扩展</option>
            <option value="other">其他</option>
          </select>
        </label>
        <label class="field">
          <span class="lbl">版本说明（选填，留空沿用简介）</span>
          <input
            v-model.trim="form.summary"
            class="qxc-input"
            maxlength="300"
            placeholder="例如：首次发布，含 2 套赛前分析模板"
          />
        </label>
      </div>

      <ErrorNotice
        v-if="packErrorDetail || packError"
        compact
        :error="packErrorDetail || packError"
        title="插件打包或投稿未完成"
      />

      <!-- 打包结果与结构化审计检查项 -->
      <div v-if="packResult" class="wizard-result">
        <div class="wr-head">
          <QxcIcon name="studio-check" size="16" />
          <b>ZIP 打包已完成</b>
          <span class="qxc-pill emerald">审计{{ packResult.audit?.passed ? '通过' : '已生成' }}</span>
          <span v-if="packResult.audit?.level != null" class="qxc-pill">L{{ packResult.audit.level }} 资产包</span>
          <span class="wr-size tabular">{{ formatBytes(packResult.size_bytes) }}</span>
        </div>
        <p class="wr-file">文件名：<code>{{ packResult.filename }}</code></p>

        <div v-if="packResult.audit" class="audit-box">
          <ul v-if="normalizedAuditChecks.length" class="audit-check-list">
            <li v-for="chk in normalizedAuditChecks" :key="chk.id" class="audit-check-item">
              <QxcIcon :name="chk.passed ? 'result-hit' : 'result-miss'" size="14" />
              <span class="qxc-pill" :class="chk.passed ? 'emerald' : 'rose'">
                {{ chk.passed ? '通过' : '未通过' }}
              </span>
              <b class="chk-rule">{{ chk.label }}</b>
              <span class="chk-detail">{{ chk.detail }}</span>
            </li>
          </ul>
          <ul v-if="(packResult.audit.warnings || []).length" class="audit-warns">
            <li v-for="(w, idx) in packResult.audit.warnings" :key="idx">{{ w }}</li>
          </ul>
        </div>

        <div class="wr-ops">
          <a
            class="qxc-btn qxc-btn-primary qxc-btn-sm"
            :href="apiUrl(packResult.download_url)"
            :download="packResult.filename"
          >
            <QxcIcon name="studio-download" size="14" />
            <span>下载 ZIP 包</span>
          </a>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="triggerZipDownload(packResult)">
            重新触发下载
          </button>
        </div>
      </div>

      <!-- 投稿成功结果 -->
      <div v-if="submitResult" class="wizard-result">
        <div class="wr-head">
          <QxcIcon name="studio-rocket" size="16" />
          <b>已提交至商店审核</b>
          <span class="qxc-pill blue">{{ submitResultStatus }}</span>
        </div>
        <p class="wr-file">
          插件 <code>{{ submitResult.manifest?.id || form.id }}</code>
          v{{ submitResult.manifest?.version || form.version }} 已上传审核队列。
          <template v-if="submitResult.review?.reason || submitResult.reason">
            说明：{{ submitResult.review?.reason || submitResult.reason }}
          </template>
        </p>
      </div>

      <div class="ops-row">
        <button
          class="qxc-btn"
          type="button"
          :disabled="packBusy || app.readonly || !selectedAssetCount"
          @click="packPlugin"
        >
          <QxcIcon name="studio-download" size="14" />
          <span>{{ packAction === 'pack' ? '打包中…' : '打包并下载 ZIP' }}</span>
        </button>
        <button
          class="qxc-btn qxc-btn-primary"
          type="button"
          :disabled="packBusy || app.readonly || !selectedAssetCount"
          @click="submitPlugin"
        >
          <QxcIcon name="studio-rocket" size="14" />
          <span>{{ packAction === 'submit' ? '提交中…' : '提交至商店审核' }}</span>
        </button>
      </div>
    </section>

    <!-- 步骤 3：我的投稿记录（/api/plugins/store/mine） -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-shop" mount="tinted" size="18" />
        <h3>我的商店投稿</h3>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="mineBusy" @click="loadMine">
          <QxcIcon name="ui-refresh" size="14" />
          <span>{{ mineBusy ? '查询中…' : '查询我的投稿' }}</span>
        </button>
      </div>
      <ErrorNotice v-if="mineErr" compact :error="mineErr" title="我的投稿查询失败" />
      <table v-else-if="mineItems.length" class="qxc-table">
        <thead>
          <tr><th>插件</th><th>版本</th><th>状态</th><th>说明</th></tr>
        </thead>
        <tbody>
          <tr v-for="m in mineItems" :key="`${m.slug || m.id}-${m.version || ''}`">
            <td><b>{{ m.name || m.slug || m.id }}</b></td>
            <td><code>{{ m.version || m.latest_version || '暂无' }}</code></td>
            <td><span class="qxc-pill blue">{{ m.status || '审核中' }}</span></td>
            <td>{{ m.review_note || m.reason || m.summary || '暂无' }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint-empty">暂无投稿记录（需登录球小策账号后点击「查询我的投稿」）</p>
    </section>
  </div>
</template>

<script setup>
/**
 * 打包与投稿子组件：承载 5 类自建资产勾选、ZIP 打包与结构化 audit.checks 展示、投稿审核。
 */
import { computed, onMounted, ref } from 'vue'
import { api, apiUrl, errorFromResponse } from '../../api/client'
import { useAppStore } from '../../stores/app'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'

const KEY_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const SEMVER_PATTERN = /^\d+\.\d+\.\d+$/
const CHECK_RULE_LABELS = {
  manifest: '清单规范',
  secrets: '凭据扫描',
  wording: '合规措辞',
  size: '体积上限',
}

const app = useAppStore()

const skills = ref([])
const agents = ref([])
const rules = ref([])
const prompts = ref([])
const reportTemplates = ref([])
const loadError = ref('')
const loadErrorDetail = ref(null)

const form = ref({
  id: '',
  name: '',
  version: '0.1.0',
  description: '',
  author_name: '',
  license_spdx: 'MIT',
  category: 'prompts',
  summary: '',
  skills: [],
  agents: [],
  rules: [],
  prompts: [],
  report_prompts: [],
})

const packBusy = ref(false)
const packAction = ref('')
const packError = ref('')
const packErrorDetail = ref(null)
const packResult = ref(null)
const submitResult = ref(null)

const mineBusy = ref(false)
const mineErr = ref(null)
const mineItems = ref([])

async function loadAssets() {
  loadError.value = ''
  loadErrorDetail.value = null
  try {
    const [skillRows, agentRows, ruleRows, promptRows, tplRes] = await Promise.all([
      api.get('/api/workshop/skills'),
      api.get('/api/workshop/agents'),
      api.get('/api/workshop/rules'),
      api.get('/api/workshop/prompts'),
      api.get('/api/report/templates'),
    ])
    skills.value = Array.isArray(skillRows) ? skillRows : []
    agents.value = Array.isArray(agentRows) ? agentRows : []
    rules.value = Array.isArray(ruleRows) ? ruleRows : []
    prompts.value = Array.isArray(promptRows) ? promptRows : []
    reportTemplates.value = Array.isArray(tplRes) ? tplRes : (Array.isArray(tplRes?.templates) ? tplRes.templates : [])
  } catch (e) {
    loadError.value = e?.msg || '资产清单加载失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

const exportableSkills = computed(() => skills.value.filter((s) => s.user && s.editable && !s.reserved))
const exportableAgents = computed(() => agents.value.filter((a) => a.editable))
const exportableRules = computed(() => rules.value.filter((r) => r.user || r.editable))
const exportablePrompts = computed(() => prompts.value.filter((p) => (p.source || 'user') === 'user'))
const exportableReportPrompts = computed(() =>
  reportTemplates.value.filter((t) => t.source === 'user' && t.editable && !t.readonly),
)

function agentExportKey(agent) {
  return String(agent?.key || '').split('/').pop()
}

const selectedAssetCount = computed(() => (
  form.value.skills.length
  + form.value.agents.length
  + form.value.rules.length
  + form.value.prompts.length
  + form.value.report_prompts.length
))

const packIdHint = computed(() => {
  const id = (form.value.id || '').trim()
  if (!id) return ''
  if (id.length < 2 || id.length > 64 || !KEY_PATTERN.test(id)) {
    return '插件 ID 需为 2-64 位小写字母、数字与单个连字符'
  }
  return ''
})

const packVersionHint = computed(() => {
  const v = (form.value.version || '').trim()
  if (!v) return ''
  if (!SEMVER_PATTERN.test(v)) return '版本号需符合 x.y.z 格式（如 0.1.0）'
  return ''
})

const submitResultStatus = computed(() => {
  const s = submitResult.value
  if (!s) return ''
  return s.status || s.version?.status || s.review?.status || '已受理'
})

/**
 * 规范化 audit.checks 数组为结构化对象列表，彻底避免对象直接 join 渲染出 [object Object]。
 */
const normalizedAuditChecks = computed(() => {
  const raw = packResult.value?.audit?.checks
  if (!Array.isArray(raw)) return []
  return raw.map((item, idx) => {
    if (typeof item === 'string') {
      return { id: `chk-${idx}`, rule: '', label: `检查项 ${idx + 1}`, passed: true, detail: item }
    }
    if (item && typeof item === 'object') {
      const rule = String(item.rule || item.name || item.key || '').trim()
      const label = CHECK_RULE_LABELS[rule] || String(item.label || item.title || rule || `检查项 ${idx + 1}`)
      const detail = String(item.detail || item.message || item.msg || item.description || '').trim() || '通过'
      const passed = item.passed !== undefined ? Boolean(item.passed) : (item.ok !== undefined ? Boolean(item.ok) : true)
      return { id: `${rule || 'chk'}-${idx}`, rule, label, passed, detail }
    }
    return { id: `chk-${idx}`, rule: '', label: `检查项 ${idx + 1}`, passed: true, detail: String(item ?? '') }
  })
})

function isGroupAllSelected(field, allKeys) {
  if (!allKeys.length) return false
  return allKeys.every((k) => form.value[field].includes(k))
}

function toggleGroup(field, allKeys) {
  form.value[field] = isGroupAllSelected(field, allKeys) ? [] : [...allKeys]
}

function buildPackPayload() {
  packError.value = ''
  packErrorDetail.value = null
  if (!selectedAssetCount.value) {
    packError.value = '请至少勾选 1 项自建资产后再打包或投稿'
    return null
  }
  const f = form.value
  const id = (f.id || '').trim()
  const name = (f.name || '').trim()
  const version = (f.version || '').trim()
  const description = (f.description || '').trim()
  if (!id || id.length < 2 || id.length > 64 || !KEY_PATTERN.test(id)) {
    packError.value = '插件 ID 需为 2-64 位小写字母、数字与单个连字符'
    return null
  }
  if (!name) {
    packError.value = '请填写插件名称'
    return null
  }
  if (!SEMVER_PATTERN.test(version)) {
    packError.value = '版本号需符合语义化版本 x.y.z'
    return null
  }
  if (!description) {
    packError.value = '请填写插件简介'
    return null
  }
  return {
    id,
    name,
    version,
    description,
    author_name: (f.author_name || '').trim(),
    license_spdx: (f.license_spdx || 'MIT').trim() || 'MIT',
    skills: [...f.skills],
    agents: [...f.agents],
    rules: [...f.rules],
    prompts: [...f.prompts],
    report_prompts: [...f.report_prompts],
  }
}

async function triggerZipDownload(res) {
  if (!res?.download_url) return
  try {
    const resp = await api.raw(res.download_url)
    if (!resp.ok) throw await errorFromResponse(resp, { method: 'GET', path: res.download_url })
    const blob = await resp.blob()
    const blobUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = blobUrl
    link.download = res.filename || 'plugin.zip'
    document.body.appendChild(link)
    link.click()
    link.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 1500)
  } catch (e) {
    packError.value = e?.msg || '插件 ZIP 下载失败'
    packErrorDetail.value = e?.type ? e : null
  }
}

async function packPlugin() {
  if (app.readonly || packBusy.value) return
  const payload = buildPackPayload()
  if (!payload) return
  packBusy.value = true
  packAction.value = 'pack'
  packResult.value = null
  submitResult.value = null
  try {
    const res = await api.post('/api/workshop/pack-plugin', payload)
    packResult.value = res
    await triggerZipDownload(res)
  } catch (e) {
    packError.value = e?.msg || '插件打包失败'
    packErrorDetail.value = e?.type ? e : null
  } finally {
    packBusy.value = false
    packAction.value = ''
  }
}

async function submitPlugin() {
  if (app.readonly || packBusy.value) return
  const base = buildPackPayload()
  if (!base) return
  packBusy.value = true
  packAction.value = 'submit'
  submitResult.value = null
  try {
    submitResult.value = await api.post('/api/workshop/submit-plugin', {
      ...base,
      category: form.value.category || 'other',
      summary: (form.value.summary || '').trim(),
    })
  } catch (e) {
    packError.value = e?.msg || '提交商店审核失败'
    packErrorDetail.value = e?.type ? e : null
  } finally {
    packBusy.value = false
    packAction.value = ''
  }
}

async function loadMine() {
  mineBusy.value = true
  mineErr.value = null
  try {
    const res = await api.get('/api/plugins/store/mine')
    mineItems.value = Array.isArray(res?.items) ? res.items : (Array.isArray(res) ? res : [])
  } catch (e) {
    mineErr.value = e
  } finally {
    mineBusy.value = false
  }
}

function formatBytes(bytes) {
  const n = Number(bytes || 0)
  if (!n || Number.isNaN(n)) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(2)} MB`
}

onMounted(() => {
  loadAssets()
})
</script>

<style scoped>
.pk-wrap {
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

.asset-groups {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 12px;
}
.asset-group {
  background: var(--surface-tint);
  border-radius: var(--r-lg);
  padding: 12px 14px;
}
.ag-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink-1);
  margin-bottom: 8px;
}
.link-btn {
  border: 0;
  background: transparent;
  padding: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--pitch-700);
}
.link-btn:hover {
  text-decoration: underline;
}
.ag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
}
.asset-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ink-1);
  cursor: pointer;
}
.asset-check code {
  font-size: 11px;
  color: var(--ink-3);
}
.ac-name {
  font-weight: 600;
}
.ag-empty {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.form-grid.three {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.lbl {
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
}
.field-hint.err {
  font-size: 11.5px;
  color: var(--rose-600);
}

.wizard-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  border-radius: var(--r-lg);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.2);
}
.wr-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.wr-size {
  font-size: 12px;
  color: var(--ink-2);
  margin-left: auto;
}
.wr-file {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}
.audit-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.audit-check-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.audit-check-item {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
}
.chk-rule {
  color: var(--ink-1);
}
.chk-detail {
  color: var(--ink-2);
}
.audit-warns {
  margin: 4px 0 0;
  padding-left: 18px;
  color: var(--gold-600);
  font-size: 12px;
}
.wr-ops,
.ops-row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
}
.hint-empty {
  margin: 0;
  font-size: 13px;
  color: var(--ink-3);
}

@media (max-width: 720px) {
  .asset-groups,
  .form-grid,
  .form-grid.three {
    grid-template-columns: 1fr;
  }
}
</style>
