<!--
  Skill、Agent 角色与内置规则管理标签页（SkillsAgentsTab.vue）

  所属模块：web/src/components/extensions/SkillsAgentsTab.vue
  主要职责：
  1. 已装 Skill（/api/workshop/skills）：内置与保留项只读，自建 Skill 可新建/编辑/删除；
  2. Agent 角色（/api/workshop/agents）：展示内置编排者与角色，自建角色可新建/编辑/删除；
  3. 内置规则（/api/workshop/rules）：展示引擎注入状态与只读行为规则全文。
-->
<template>
  <div class="sa-wrap">
    <div class="sub-bar">
      <div class="qxc-seg-track" role="tablist" aria-label="工坊资产分类">
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'skills' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'skills'"
          @click="subTab = 'skills'"
        >
          <QxcIcon name="nav-tools" size="14" />
          <span>Skill 技能 ({{ skills.length }})</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'agents' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'agents'"
          @click="subTab = 'agents'"
        >
          <QxcIcon name="studio-cpu" size="14" />
          <span>Agent 角色 ({{ agents.length }})</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'rules' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'rules'"
          @click="subTab = 'rules'"
        >
          <QxcIcon name="studio-book" size="14" />
          <span>内置规则 ({{ rules.length }})</span>
        </button>
      </div>
      <div class="sub-ops">
        <button
          v-if="subTab === 'skills'"
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          type="button"
          :disabled="app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="openSkill(null)"
        >
          <QxcIcon name="studio-plus" size="14" />
          <span>新建 Skill</span>
        </button>
        <button
          v-else-if="subTab === 'agents'"
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          type="button"
          :disabled="app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="openAgent(null)"
        >
          <QxcIcon name="studio-plus" size="14" />
          <span>新建角色</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="loadAll">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新</span>
        </button>
      </div>
    </div>

    <ErrorNotice v-if="loadError" :error="loadErrorDetail || loadError" title="工坊资产加载失败" />

    <!-- ============ Skills ============ -->
    <section v-if="subTab === 'skills'" class="sec-body">
      <p class="tip">
        引擎扫描内置与用户数据目录（<code>user-assets/skills</code>）；新建推演时加载。自建 Skill 仅存本机。
      </p>
      <div v-if="skills.length" class="grid">
        <article v-for="s in skills" :key="s.key" class="qxc-card asset-card">
          <div class="c-head">
            <QxcIcon name="nav-tools" mount="tinted" size="16" />
            <h3>{{ s.name }}</h3>
            <span class="qxc-pill" :class="s.reserved ? '' : s.user ? 'gold' : 'emerald'">
              {{ s.reserved ? '保留' : s.user ? '用户自建' : '内置' }}
            </span>
          </div>
          <code class="c-key">{{ s.key }}</code>
          <p class="desc">{{ s.description || '暂无描述' }}</p>
          <p v-if="s.when_to_use" class="when"><b>何时用：</b>{{ s.when_to_use }}</p>
          <p v-if="s.roles" class="when">含角色档案 {{ s.roles }} 个</p>
          <div v-if="s.editable" class="c-ops">
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="app.readonly" @click="openSkill(s)">
              <QxcIcon name="studio-edit" size="13" />
              <span>编辑</span>
            </button>
            <button class="qxc-btn qxc-btn-danger qxc-btn-sm" type="button" :disabled="app.readonly" @click="removeSkill(s)">
              <QxcIcon name="studio-trash" size="13" />
              <span>删除</span>
            </button>
          </div>
        </article>
      </div>
      <div v-else-if="!loadError" class="qxc-card empty-state">
        <QxcIcon name="nav-tools" mount="tinted" size="28" />
        <span class="es-title">暂无 Skill 技能</span>
        <span class="es-desc">点击右上角「新建 Skill」创建你的第一个技能。</span>
      </div>
    </section>

    <!-- ============ Agents ============ -->
    <section v-else-if="subTab === 'agents'" class="sec-body">
      <p class="tip">
        主编排者与内置角色为只读；自建角色写入 <code>user-assets/agents</code>，新建推演会话后由主 Agent 按需调用。
      </p>
      <div v-if="agents.length" class="grid">
        <article v-for="a in agents" :key="a.key" class="qxc-card asset-card">
          <div class="c-head">
            <QxcIcon name="studio-cpu" mount="tinted" size="16" />
            <h3>{{ a.name }}</h3>
            <span class="qxc-pill" :class="a.editable ? 'gold' : (a.source === '插件' ? 'blue' : 'emerald')">
              {{ a.editable ? '用户自建' : (a.source || '内置') }}
            </span>
          </div>
          <code class="c-key">{{ a.key }}</code>
          <p class="desc">{{ a.desc || '暂无简介' }}</p>
          <div v-if="a.editable" class="c-ops">
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="app.readonly" @click="openAgent(a)">
              <QxcIcon name="studio-edit" size="13" />
              <span>编辑</span>
            </button>
            <button class="qxc-btn qxc-btn-danger qxc-btn-sm" type="button" :disabled="app.readonly" @click="removeAgent(a)">
              <QxcIcon name="studio-trash" size="13" />
              <span>删除</span>
            </button>
          </div>
        </article>
      </div>
      <div v-else-if="!loadError" class="qxc-card empty-state">
        <QxcIcon name="studio-cpu" mount="tinted" size="28" />
        <span class="es-title">暂无 Agent 角色</span>
        <span class="es-desc">点击右上角「新建角色」定义新的分析协作角色。</span>
      </div>
    </section>

    <!-- ============ Rules ============ -->
    <section v-else class="sec-body">
      <p class="tip">
        内置规则在新建推演时自动注入 AI 系统约束（表达规范、数据纪律、隐私边界），此处只读展示。
      </p>
      <div v-if="rules.length" class="rules-state" :class="{ ok: rulesInjection.injected }">
        <QxcIcon :name="rulesInjection.injected ? 'studio-check' : 'studio-alert'" size="16" />
        <span>
          {{ rulesInjection.injected
            ? '规则状态：已合并进引擎配置，新建推演会话使用'
            : `规则状态：未生效 —— ${rulesInjection.reason}` }}
        </span>
      </div>
      <div v-if="rules.length" class="rule-list">
        <article v-for="r in rules" :key="r.key" class="qxc-card rule-card">
          <div class="c-head">
            <QxcIcon name="studio-book" mount="tinted" size="16" />
            <h3>{{ r.name }}</h3>
            <span class="qxc-pill emerald">内置</span>
            <code class="c-key">{{ r.file }}</code>
          </div>
          <pre class="r-body">{{ r.body }}</pre>
        </article>
      </div>
      <div v-else-if="!loadError" class="qxc-card empty-state">
        <QxcIcon name="studio-book" mount="tinted" size="28" />
        <span class="es-title">暂无内置规则</span>
        <span class="es-desc">未扫描到内置规则文件。</span>
      </div>
    </section>

    <!-- Skill 编辑弹窗 -->
    <div v-if="skillForm" class="qxc-modal-mask" @click.self="skillForm = null">
      <div class="qxc-modal-card modal-lg">
        <div class="modal-head">
          <div class="modal-title-row">
            <QxcIcon name="nav-tools" mount="tinted" size="18" />
            <h3>{{ skillForm.editing ? `编辑 Skill：${skillForm.key}` : '新建自定义 Skill' }}</h3>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="skillForm = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="modal-body">
          <label class="field">
            <span class="lbl">Skill 标识（小写字母数字连字符）</span>
            <input v-model.trim="skillForm.key" class="qxc-input" :disabled="skillForm.editing" placeholder="my-research" />
          </label>
          <label class="field">
            <span class="lbl">显示名称</span>
            <input v-model.trim="skillForm.name" class="qxc-input" placeholder="我的研究法" />
          </label>
          <label class="field">
            <span class="lbl">触发说明（引擎据此判断何时加载）</span>
            <input v-model.trim="skillForm.description" class="qxc-input" placeholder="用于按固定流程做赛前研究" />
          </label>
          <label class="field">
            <span class="lbl">何时使用（可选）</span>
            <input v-model.trim="skillForm.when_to_use" class="qxc-input" placeholder="用户要求我的研究法时" />
          </label>
          <label class="field">
            <span class="lbl">正文（引擎加载的指令内容）</span>
            <textarea v-model="skillForm.body" class="qxc-textarea" rows="10" placeholder="第一步：…"></textarea>
          </label>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="操作未完成" />
        </div>
        <div class="modal-foot">
          <button class="qxc-btn qxc-btn-ghost" type="button" @click="skillForm = null">取消</button>
          <button class="qxc-btn qxc-btn-primary" type="button" :disabled="saving" @click="saveSkill">
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- Agent 编辑弹窗 -->
    <div v-if="agentForm" class="qxc-modal-mask" @click.self="agentForm = null">
      <div class="qxc-modal-card modal-lg">
        <div class="modal-head">
          <div class="modal-title-row">
            <QxcIcon name="studio-cpu" mount="tinted" size="18" />
            <h3>{{ agentForm.editing ? `编辑角色：${agentForm.key}` : '新建自定义 Agent 角色' }}</h3>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="agentForm = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="modal-body">
          <label class="field">
            <span class="lbl">角色标识（小写字母数字连字符）</span>
            <input v-model.trim="agentForm.key" class="qxc-input" :disabled="agentForm.editing" placeholder="risk-auditor" />
          </label>
          <label class="field">
            <span class="lbl">角色显示名</span>
            <input v-model.trim="agentForm.name" class="qxc-input" placeholder="风险审计员" />
          </label>
          <label class="field">
            <span class="lbl">角色档案（注入子 Agent 的分工说明）</span>
            <textarea
              v-model="agentForm.body"
              class="qxc-textarea"
              rows="10"
              placeholder="你负责对研判结论找反例，输出风险清单。"
            ></textarea>
          </label>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="操作未完成" />
        </div>
        <div class="modal-foot">
          <button class="qxc-btn qxc-btn-ghost" type="button" @click="agentForm = null">取消</button>
          <button class="qxc-btn qxc-btn-primary" type="button" :disabled="saving" @click="saveAgent">
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * Skill、Agent 角色与内置规则管理子组件。
 */
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'

const app = useAppStore()

const subTab = ref('skills')
const skills = ref([])
const agents = ref([])
const rules = ref([])
const rulesInjection = computed(() => rules.value[0]?.injection || { injected: false, reason: '暂无注入状态' })

const loadError = ref('')
const loadErrorDetail = ref(null)
const formError = ref('')
const formErrorDetail = ref(null)
const saving = ref(false)
const skillForm = ref(null)
const agentForm = ref(null)

async function loadAll() {
  loadError.value = ''
  loadErrorDetail.value = null
  try {
    const [skillRows, agentRows, ruleRows] = await Promise.all([
      api.get('/api/workshop/skills'),
      api.get('/api/workshop/agents'),
      api.get('/api/workshop/rules'),
    ])
    skills.value = Array.isArray(skillRows) ? skillRows : []
    agents.value = Array.isArray(agentRows) ? agentRows : []
    rules.value = Array.isArray(ruleRows) ? ruleRows : []
  } catch (e) {
    loadError.value = e?.msg || '工坊资产加载失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

// ---- Skill ----
function openSkill(skill) {
  formError.value = ''
  formErrorDetail.value = null
  skillForm.value = skill
    ? {
        editing: true, key: skill.key, name: skill.name,
        description: skill.description, when_to_use: skill.when_to_use, body: '',
      }
    : { editing: false, key: '', name: '', description: '', when_to_use: '', body: '' }
  if (skill) {
    api.get(`/api/workshop/skills/${encodeURIComponent(skill.key)}`)
      .then((full) => { if (skillForm.value?.key === skill.key) skillForm.value.body = full.body || '' })
      .catch((e) => {
        formError.value = `正文读取失败：${e?.msg || '请求失败'}`
        formErrorDetail.value = e?.type ? e : null
      })
  }
}

async function saveSkill() {
  const f = skillForm.value
  if (!f || !f.key || !f.name || !f.description || !f.body.trim()) {
    formError.value = '标识、显示名称、触发说明、正文都不能为空'
    return
  }
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  const body = { key: f.key, name: f.name, description: f.description, when_to_use: f.when_to_use, body: f.body }
  try {
    if (f.editing) await api.put(`/api/workshop/skills/${encodeURIComponent(f.key)}`, body)
    else await api.post('/api/workshop/skills', body)
    skillForm.value = null
    await loadAll()
  } catch (e) {
    formError.value = e?.msg || '保存 Skill 失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function removeSkill(skill) {
  if (app.readonly || !window.confirm(`删除自定义 Skill「${skill.name}」？文件将从数据目录移除。`)) return
  try {
    await api.del(`/api/workshop/skills/${encodeURIComponent(skill.key)}`)
    await loadAll()
  } catch (e) {
    loadError.value = e?.msg || '删除 Skill 失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

// ---- Agent ----
function openAgent(agent) {
  formError.value = ''
  formErrorDetail.value = null
  if (agent) {
    const shortKey = String(agent.key || '').split('/').pop()
    agentForm.value = { editing: true, key: shortKey, name: agent.name, body: '' }
    api.get(`/api/workshop/agents/${encodeURIComponent(shortKey)}`)
      .then((full) => {
        if (agentForm.value?.key === full.key) {
          agentForm.value.name = full.name
          agentForm.value.body = full.body || ''
        }
      })
      .catch((e) => {
        formError.value = `角色档案读取失败：${e?.msg || '请求失败'}`
        formErrorDetail.value = e?.type ? e : null
      })
  } else {
    agentForm.value = { editing: false, key: '', name: '', body: '' }
  }
}

async function saveAgent() {
  const f = agentForm.value
  if (!f || !f.key || !f.name || !f.body.trim()) {
    formError.value = '标识、显示名、角色档案都不能为空'
    return
  }
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  const body = { key: f.key, name: f.name, body: f.body }
  try {
    if (f.editing) await api.put(`/api/workshop/agents/${encodeURIComponent(f.key)}`, body)
    else await api.post('/api/workshop/agents', body)
    agentForm.value = null
    await loadAll()
  } catch (e) {
    formError.value = e?.msg || '保存 Agent 角色失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function removeAgent(agent) {
  const key = String(agent.key || '').split('/').pop()
  if (app.readonly || !window.confirm(`删除自定义角色「${agent.name}」？`)) return
  try {
    await api.del(`/api/workshop/agents/${encodeURIComponent(key)}`)
    await loadAll()
  } catch (e) {
    loadError.value = e?.msg || '删除角色失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

onMounted(() => {
  loadAll()
})
</script>

<style scoped>
.sa-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.sub-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.sub-ops {
  display: flex;
  gap: 8px;
  align-items: center;
}
.tip {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.65;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 14px;
}
.asset-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: box-shadow var(--qxc-motion);
}
.asset-card:hover {
  box-shadow: var(--shadow-hover);
}
.c-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.c-head h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 800;
  color: var(--ink-1);
}
.c-key {
  font-size: 11.5px;
  color: var(--ink-3);
}
.desc {
  margin: 2px 0 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.6;
}
.when {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}
.c-ops {
  display: flex;
  gap: 8px;
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px dashed var(--hairline);
}

.rules-state {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  margin: 0 0 14px;
  padding: 10px 14px;
  border-radius: var(--r-md);
  color: var(--gold-700);
  background: var(--gold-50);
  border: 1px solid rgba(217, 119, 6, 0.22);
}
.rules-state.ok {
  color: var(--pitch-700);
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.2);
}
.rule-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.rule-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.r-body {
  margin: 0;
  padding: 12px 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.7;
  white-space: pre-wrap;
  font-family: inherit;
}

.modal-lg { max-width: 660px; }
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

@media (max-width: 720px) {
  .grid {
    grid-template-columns: 1fr;
  }
}
</style>
