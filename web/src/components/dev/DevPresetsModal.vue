<!--
  二次开发角色预设、规则模板管理与注入预览弹窗（DevPresetsModal.vue）。

  所属模块：web/src/components/dev。
  主要职责：
  1. 管理主角色预设（内置 4 套只读 + 一键复制扩展 + 用户自定义多份角色预设增删改）；
  2. 管理规则模板（5 套官方专题规则包查看 + 用户自定义多份规则模板增删改）；
  3. 实时调用 /api/dev/prompt-preview 展示当前会话最终注入系统 Prompt 的全文。
-->
<template>
  <Teleport to="body">
    <div v-if="dev.presetsModalOpen" class="qxc-modal-mask" @click.self="closeModal">
      <div class="qxc-modal-card dp-modal" role="dialog" aria-modal="true" aria-label="规则与预设管理">
        <header class="dp-head">
          <div class="dp-head-title">
            <QxcIcon name="studio-palette" :size="20" mount="tinted" tone="violet" />
            <div>
              <h3>二开角色预设与规则模板</h3>
              <p>所有自定义预设保存在 data/user-assets/，升级软件永久保留；每个会话可自由搭配「1 个角色 + 多份规则」。</p>
            </div>
          </div>
          <button type="button" class="dp-close" aria-label="关闭" @click="closeModal">
            <QxcIcon name="studio-close" :size="16" />
          </button>
        </header>

        <nav class="qxc-seg-track dp-tabs">
          <button
            type="button"
            class="qxc-seg-btn"
            :class="{ 'is-active': tab === 'roles' }"
            @click="switchTab('roles')"
          >角色预设（{{ dev.presets.role_presets.length }}）</button>
          <button
            type="button"
            class="qxc-seg-btn"
            :class="{ 'is-active': tab === 'rules' }"
            @click="switchTab('rules')"
          >规则包与自定义规则（{{ dev.presets.rule_packs.length + dev.presets.rule_templates.length }}）</button>
          <button
            type="button"
            class="qxc-seg-btn"
            :class="{ 'is-active': tab === 'preview' }"
            @click="switchTab('preview')"
          >当前会话注入预览</button>
        </nav>

        <ErrorNotice v-if="formError" :error="formError" compact />

        <!-- Tab 1: 角色预设 -->
        <div v-if="tab === 'roles'" class="dp-body dp-split">
          <div class="dp-list-col">
            <div class="dp-col-head">
              <b>全部角色预设（单选生效）</b>
              <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="startCreate('role')">
                <QxcIcon name="studio-plus" :size="13" />
                <span>新建角色预设</span>
              </button>
            </div>
            <div class="dp-item-list">
              <div
                v-for="r in dev.presets.role_presets"
                :key="r.id"
                class="dp-item"
                :class="{ active: selectedRole?.id === r.id, current: dev.currentRolePresetId === r.id }"
                @click="selectItem('role', r)"
              >
                <div class="dp-item-top">
                  <span class="qxc-pill" :class="r.source === 'builtin' ? 'blue' : 'emerald'">
                    {{ r.source === 'builtin' ? '内置' : '自定义' }}
                  </span>
                  <span v-if="dev.currentRolePresetId === r.id" class="qxc-pill gold">当前使用</span>
                </div>
                <b>{{ r.name }}</b>
                <p>{{ r.description || '无说明' }}</p>
              </div>
            </div>
          </div>

          <div class="dp-editor-col">
            <template v-if="editingMode === 'create' || (selectedRole && !selectedRole.readonly)">
              <div class="dp-col-head">
                <b>{{ editingMode === 'create' ? '新建自定义角色预设' : `编辑角色：${form.name}` }}</b>
                <div class="dp-ed-acts">
                  <button
                    v-if="editingMode === 'edit' && selectedRole && !selectedRole.readonly"
                    type="button"
                    class="qxc-btn qxc-btn-sm dp-danger"
                    :disabled="saving"
                    @click="removePreset(selectedRole.id)"
                  >删除</button>
                  <button
                    type="button"
                    class="qxc-btn qxc-btn-primary qxc-btn-sm"
                    :disabled="saving"
                    @click="saveForm"
                  >{{ saving ? '保存中…' : '保存预设' }}</button>
                </div>
              </div>
              <div class="dp-form">
                <label class="dp-field">
                  <span>预设名称 *</span>
                  <input v-model="form.name" class="qxc-input" maxlength="60" placeholder="例如：比赛看板定制专家" />
                </label>
                <label class="dp-field">
                  <span>简短说明</span>
                  <input v-model="form.description" class="qxc-input" maxlength="200" placeholder="适用场景说明" />
                </label>
                <div class="dp-row-2">
                  <label class="dp-field">
                    <span>默认执行模式</span>
                    <select v-model="form.default_mode" class="qxc-input">
                      <option value="plan_first">先出方案再动手（推荐）</option>
                      <option value="auto_edit">直接开发（改前自动快照）</option>
                    </select>
                  </label>
                  <div class="dp-field">
                    <span>默认附带内置规则包</span>
                    <div class="dp-checks">
                      <label v-for="pk in dev.presets.rule_packs" :key="pk.id" class="dp-chk">
                        <input
                          type="checkbox"
                          :checked="form.rule_packs.includes(pk.id)"
                          @change="toggleFormPack(pk.id)"
                        />
                        <span>{{ pk.name }}</span>
                      </label>
                    </div>
                  </div>
                </div>
                <label class="dp-field">
                  <span>注入到 System Prompt 的角色提示词 *</span>
                  <textarea
                    v-model="form.prompt_text"
                    class="qxc-input dp-ta"
                    rows="8"
                    placeholder="定义该角色的身份、工作原则、必须遵守的边界与输出格式要求…"
                  />
                </label>
              </div>
            </template>

            <template v-else-if="selectedRole">
              <div class="dp-col-head">
                <b>{{ selectedRole.name }}（官方内置只读）</b>
                <div class="dp-ed-acts">
                  <button type="button" class="qxc-btn qxc-btn-sm" @click="duplicateRole(selectedRole)">
                    <QxcIcon name="social-copy" :size="13" />
                    <span>复制为我的预设</span>
                  </button>
                  <button
                    type="button"
                    class="qxc-btn qxc-btn-primary qxc-btn-sm"
                    @click="useRole(selectedRole.id)"
                  >应用到当前会话</button>
                </div>
              </div>
              <p class="dp-ro-desc">{{ selectedRole.description }}</p>
              <div class="dp-ro-meta">
                <span>默认模式：<b>{{ selectedRole.default_mode === 'auto_edit' ? '直接开发' : '先出方案' }}</b></span>
                <span>关联规则包：<b>{{ (selectedRole.rule_packs || []).join('、') || '无' }}</b></span>
              </div>
              <pre class="dp-ro-pre">{{ selectedRole.prompt_text }}</pre>
            </template>
          </div>
        </div>

        <!-- Tab 2: 规则包 + 多份自定义规则模板 -->
        <div v-else-if="tab === 'rules'" class="dp-body dp-split">
          <div class="dp-list-col">
            <div class="dp-col-head">
              <b>规则注入库（支持多选叠加）</b>
              <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="startCreate('rule')">
                <QxcIcon name="studio-plus" :size="13" />
                <span>新建规则模板</span>
              </button>
            </div>
            <div class="dp-item-list">
              <div class="dp-sub-lbl">我的自定义规则模板（{{ dev.presets.rule_templates.length }}）</div>
              <div v-if="!dev.presets.rule_templates.length" class="dp-sub-empty">
                暂无自定义规则，点右上角可创建多份个人编码规范或业务口径规则
              </div>
              <div
                v-for="rt in dev.presets.rule_templates"
                :key="rt.id"
                class="dp-item"
                :class="{ active: selectedRule?.id === rt.id }"
                @click="selectItem('rule', rt)"
              >
                <div class="dp-item-top">
                  <span class="qxc-pill emerald">自定义规则</span>
                  <label class="dp-use-toggle" @click.stop>
                    <input
                      type="checkbox"
                      :checked="dev.currentCustomRuleIds.includes(rt.id)"
                      @change="dev.toggleCustomRule(rt.id)"
                    />
                    <span>本会话注入</span>
                  </label>
                </div>
                <b>{{ rt.name }}</b>
                <p>{{ rt.description || '点击右侧编辑规则正文' }}</p>
              </div>

              <div class="dp-sub-lbl">官方专题规则包（5 套只读）</div>
              <div
                v-for="pk in dev.presets.rule_packs"
                :key="pk.id"
                class="dp-item"
                :class="{ active: selectedRule?.id === pk.id }"
                @click="selectItem('pack', pk)"
              >
                <div class="dp-item-top">
                  <span class="qxc-pill blue">{{ pk.tag }}</span>
                  <label class="dp-use-toggle" @click.stop>
                    <input
                      type="checkbox"
                      :checked="dev.currentRulePackIds.includes(pk.id)"
                      @change="dev.toggleRulePack(pk.id)"
                    />
                    <span>本会话注入</span>
                  </label>
                </div>
                <b>{{ pk.name }}</b>
                <p>{{ pk.summary }}</p>
              </div>
            </div>
          </div>

          <div class="dp-editor-col">
            <template v-if="editingMode === 'create' || (selectedRule && selectedRule.source === 'user')">
              <div class="dp-col-head">
                <b>{{ editingMode === 'create' ? '新建自定义规则模板' : `编辑规则：${form.name}` }}</b>
                <div class="dp-ed-acts">
                  <button
                    v-if="editingMode === 'edit' && selectedRule"
                    type="button"
                    class="qxc-btn qxc-btn-sm dp-danger"
                    :disabled="saving"
                    @click="removePreset(selectedRule.id)"
                  >删除</button>
                  <button
                    type="button"
                    class="qxc-btn qxc-btn-primary qxc-btn-sm"
                    :disabled="saving"
                    @click="saveForm"
                  >{{ saving ? '保存中…' : '保存规则' }}</button>
                </div>
              </div>
              <div class="dp-form">
                <label class="dp-field">
                  <span>规则名称 *</span>
                  <input v-model="form.name" class="qxc-input" maxlength="60" placeholder="例如：禁止触碰的自定义模块规范" />
                </label>
                <label class="dp-field">
                  <span>说明</span>
                  <input v-model="form.description" class="qxc-input" maxlength="200" placeholder="一句话说明适用范围" />
                </label>
                <label class="dp-field">
                  <span>规则正文（注入到会话 Prompt）*</span>
                  <textarea
                    v-model="form.prompt_text"
                    class="qxc-input dp-ta"
                    rows="10"
                    placeholder="填写希望 AI 在该会话严格遵守的自定义编码规则、目录约定、命名要求或业务口径…"
                  />
                </label>
              </div>
            </template>

            <template v-else-if="selectedRule">
              <div class="dp-col-head">
                <b>{{ selectedRule.name }}（内置规则包）</b>
                <button
                  type="button"
                  class="qxc-btn qxc-btn-sm"
                  @click="duplicateRulePack(selectedRule)"
                >
                  <QxcIcon name="social-copy" :size="13" />
                  <span>复制改写为我的规则</span>
                </button>
              </div>
              <p class="dp-ro-desc">{{ selectedRule.summary }}</p>
              <pre class="dp-ro-pre">{{ selectedRule.content }}</pre>
            </template>
          </div>
        </div>

        <!-- Tab 3: 当前会话最终注入预览 -->
        <div v-else class="dp-body dp-preview-body">
          <div class="dp-preview-bar">
            <span>
              当前模式：<b>{{ dev.currentMode === 'auto_edit' ? '直接开发' : '先出方案再动手' }}</b>
              · 指纹 <code class="dp-code">{{ previewData.fingerprint || '-' }}</code>
              · 共 <b class="tabular">{{ previewData.char_count || 0 }}</b> 字
            </span>
            <button type="button" class="qxc-btn qxc-btn-sm" :disabled="previewLoading" @click="loadPreview">
              <QxcIcon name="ui-refresh" :size="13" />
              <span>{{ previewLoading ? '刷新中…' : '刷新预览' }}</span>
            </button>
          </div>
          <pre class="dp-preview-pre">{{ previewData.text || '正在加载当前会话的系统注入全文…' }}</pre>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import { useDevStore } from '../../stores/dev'

const dev = useDevStore()
const tab = computed({
  get: () => dev.presetsModalTab || 'roles',
  set: (v) => { dev.presetsModalTab = v },
})

const selectedRole = ref(null)
const selectedRule = ref(null)
const editingMode = ref('view') // view | create | edit
const saving = ref(false)
const formError = ref(null)

const previewLoading = ref(false)
const previewData = ref({ text: '', char_count: 0, fingerprint: '' })

const form = reactive({
  kind: 'role',
  name: '',
  description: '',
  default_mode: 'plan_first',
  rule_packs: ['code_map'],
  prompt_text: '',
})

watch(() => dev.presetsModalOpen, (open) => {
  if (!open) return
  formError.value = null
  const roles = dev.presets.role_presets
  if (roles.length) {
    const cur = roles.find((r) => r.id === dev.currentRolePresetId) || roles[0]
    selectItem('role', cur)
  }
  const rules = dev.presets.rule_templates
  const packs = dev.presets.rule_packs
  if (rules.length) selectItem('rule', rules[0])
  else if (packs.length) selectItem('pack', packs[0])
  if (tab.value === 'preview') loadPreview()
})

function switchTab(next) {
  tab.value = next
  formError.value = null
  if (next === 'preview') {
    loadPreview()
  } else if (next === 'roles' && !selectedRole.value && dev.presets.role_presets.length) {
    selectItem('role', dev.presets.role_presets[0])
  } else if (next === 'rules' && !selectedRule.value) {
    if (dev.presets.rule_templates.length) selectItem('rule', dev.presets.rule_templates[0])
    else if (dev.presets.rule_packs.length) selectItem('pack', dev.presets.rule_packs[0])
  }
}

function selectItem(type, item) {
  formError.value = null
  if (type === 'role') {
    selectedRole.value = item
    if (!item.readonly) {
      editingMode.value = 'edit'
      Object.assign(form, {
        kind: 'role',
        name: item.name || '',
        description: item.description || '',
        default_mode: item.default_mode || 'plan_first',
        rule_packs: [...(item.rule_packs || [])],
        prompt_text: item.prompt_text || '',
      })
    } else {
      editingMode.value = 'view'
    }
  } else if (type === 'rule') {
    selectedRule.value = item
    editingMode.value = 'edit'
    Object.assign(form, {
      kind: 'rule',
      name: item.name || '',
      description: item.description || '',
      default_mode: 'plan_first',
      rule_packs: [],
      prompt_text: item.prompt_text || '',
    })
  } else {
    selectedRule.value = item
    editingMode.value = 'view'
  }
}

function startCreate(kind) {
  formError.value = null
  editingMode.value = 'create'
  if (kind === 'role') selectedRole.value = null
  else selectedRule.value = null
  Object.assign(form, {
    kind,
    name: '',
    description: '',
    default_mode: 'plan_first',
    rule_packs: kind === 'role' ? ['code_map'] : [],
    prompt_text: '',
  })
}

function duplicateRole(role) {
  startCreate('role')
  form.name = `${role.name}（自定义版）`
  form.description = role.description || ''
  form.default_mode = role.default_mode || 'plan_first'
  form.rule_packs = [...(role.rule_packs || [])]
  form.prompt_text = role.prompt_text || ''
}

function duplicateRulePack(pk) {
  startCreate('rule')
  form.name = `${pk.name}（扩展）`
  form.description = pk.summary || ''
  form.prompt_text = pk.content || ''
}

function toggleFormPack(packId) {
  const idx = form.rule_packs.indexOf(packId)
  if (idx >= 0) form.rule_packs.splice(idx, 1)
  else form.rule_packs.push(packId)
}

async function saveForm() {
  saving.value = true
  formError.value = null
  try {
    if (editingMode.value === 'create') {
      const created = await dev.createPreset({
        name: form.name,
        kind: form.kind,
        description: form.description,
        default_mode: form.default_mode,
        rule_packs: form.rule_packs,
        prompt_text: form.prompt_text,
      })
      if (created.kind === 'role') {
        selectItem('role', created)
        dev.applyRolePresetSelection(created.id)
      } else {
        selectItem('rule', created)
        if (!dev.currentCustomRuleIds.includes(created.id)) {
          dev.toggleCustomRule(created.id)
        }
      }
    } else if (form.kind === 'role' && selectedRole.value) {
      const updated = await dev.updatePreset(selectedRole.value.id, {
        name: form.name,
        description: form.description,
        default_mode: form.default_mode,
        rule_packs: form.rule_packs,
        prompt_text: form.prompt_text,
      })
      selectItem('role', updated)
    } else if (form.kind === 'rule' && selectedRule.value) {
      const updated = await dev.updatePreset(selectedRule.value.id, {
        name: form.name,
        description: form.description,
        prompt_text: form.prompt_text,
      })
      selectItem('rule', updated)
    }
  } catch (e) {
    formError.value = e
  } finally {
    saving.value = false
  }
}

async function removePreset(id) {
  if (!window.confirm('确定删除这条自定义预设吗？')) return
  saving.value = true
  formError.value = null
  try {
    await dev.deletePreset(id)
    editingMode.value = 'view'
    if (tab.value === 'roles') {
      const first = dev.presets.role_presets[0]
      if (first) selectItem('role', first)
    } else {
      const first = dev.presets.rule_templates[0] || dev.presets.rule_packs[0]
      if (first) selectItem(dev.presets.rule_templates.length ? 'rule' : 'pack', first)
    }
  } catch (e) {
    formError.value = e
  } finally {
    saving.value = false
  }
}

function useRole(roleId) {
  dev.applyRolePresetSelection(roleId)
  closeModal()
}

async function loadPreview() {
  previewLoading.value = true
  try {
    previewData.value = await dev.previewPrompt()
  } catch (e) {
    formError.value = e
  } finally {
    previewLoading.value = false
  }
}

function closeModal() {
  dev.presetsModalOpen = false
}
</script>

<style scoped>
.dp-modal {
  width: min(980px, 94vw);
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px 22px;
}

.dp-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.dp-head-title {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.dp-head-title h3 {
  margin: 0 0 3px;
  font-size: 16.5px;
  font-weight: 700;
}

.dp-head-title p {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.dp-close {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 4px;
}

.dp-tabs {
  align-self: flex-start;
}

.dp-body {
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
}

.dp-split {
  display: grid;
  grid-template-columns: 300px 1fr;
  gap: 14px;
  min-height: 430px;
}

.dp-list-col,
.dp-editor-col {
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  overflow-y: auto;
}

.dp-col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13px;
}

.dp-ed-acts {
  display: flex;
  align-items: center;
  gap: 6px;
}

.dp-item-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dp-sub-lbl {
  font-size: 11px;
  font-weight: 700;
  color: var(--ink-3);
  margin-top: 4px;
}

.dp-sub-empty {
  font-size: 12px;
  color: var(--ink-3);
  padding: 8px;
  border: 1px dashed var(--hairline);
  border-radius: var(--r-sm);
}

.dp-item {
  padding: 10px;
  border-radius: var(--r-md);
  background: var(--surface);
  border: 1px solid var(--hairline);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.dp-item.active {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
}

.dp-item b {
  font-size: 13px;
}

.dp-item p {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.45;
}

.dp-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.dp-use-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
}

.dp-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dp-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
}

.dp-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.dp-checks {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 8px;
  border-radius: var(--r-sm);
  background: var(--surface);
  border: 1px solid var(--hairline);
}

.dp-chk {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 500;
}

.dp-ta {
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.55;
  resize: vertical;
}

.dp-ro-desc {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.dp-ro-meta {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ink-2);
}

.dp-ro-pre,
.dp-preview-pre {
  margin: 0;
  padding: 12px;
  border-radius: var(--r-md);
  background: var(--surface);
  border: 1px solid var(--hairline);
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-y: auto;
  flex: 1 1 auto;
}

.dp-preview-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 430px;
}

.dp-preview-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12.5px;
  color: var(--ink-2);
}

.dp-code {
  font-family: var(--font-mono);
  padding: 1px 6px;
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.dp-danger {
  color: var(--rose-600);
}

@media (max-width: 768px) {
  .dp-split {
    grid-template-columns: 1fr;
  }
  .dp-row-2 {
    grid-template-columns: 1fr;
  }
}
</style>
