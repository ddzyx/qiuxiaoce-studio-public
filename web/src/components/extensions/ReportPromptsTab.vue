<!--
  报告模板与快捷 Prompt 管理标签页（ReportPromptsTab.vue）

  所属模块：web/src/components/extensions/ReportPromptsTab.vue
  主要职责：
  1. 报告模板（/api/report/templates）：区分自建 / 插件 / 内置预设，支持新建/编辑/删除/复制为自建，
     变更后同步刷新 useChatStore().loadTemplates(true)；
  2. 个人快捷 Prompt（/api/workshop/prompts）：支持一键带入推演工作区使用，以及自建项增删改。
-->
<template>
  <div class="rp-wrap">
    <!-- 二级切换与新建操作 -->
    <div class="sub-bar">
      <div class="qxc-seg-track" role="tablist" aria-label="模板与指令切换">
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'report-prompts' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'report-prompts'"
          @click="subTab = 'report-prompts'"
        >
          <QxcIcon name="studio-file" size="14" />
          <span>报告模板 ({{ reportTemplates.length }})</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'quick-prompts' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'quick-prompts'"
          @click="subTab = 'quick-prompts'"
        >
          <QxcIcon name="insight-spark" size="14" />
          <span>快捷 Prompt ({{ prompts.length }})</span>
        </button>
      </div>
      <div class="sub-ops">
        <button
          v-if="subTab === 'report-prompts'"
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          type="button"
          :disabled="app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="openReportTemplate(null)"
        >
          <QxcIcon name="studio-plus" size="14" />
          <span>新建报告模板</span>
        </button>
        <button
          v-else
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          type="button"
          :disabled="app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="openPrompt(null)"
        >
          <QxcIcon name="studio-plus" size="14" />
          <span>新建 Prompt</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="loadAll">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新</span>
        </button>
      </div>
    </div>

    <ErrorNotice v-if="loadError" :error="loadErrorDetail || loadError" title="模板数据加载失败" />

    <!-- ============ 报告模板 ============ -->
    <section v-if="subTab === 'report-prompts'" class="sec-body">
      <p class="tip">
        对话页「分析报告」菜单的模板来源。内置预设支持直接点击「编辑」进行本地覆盖修改并随时恢复默认，也可「复制为自建」；插件模板只读可复制为自建；变更立即同步对话菜单。
      </p>
      <div v-if="!reportTemplates.length && !loadError" class="qxc-card empty-state">
        <QxcIcon name="studio-file" mount="tinted" size="28" />
        <span class="es-title">暂无报告模板</span>
        <span class="es-desc">点击右上角「新建报告模板」创建你的专属分析结构。</span>
      </div>
      <div v-else class="rp-grid">
        <article
          v-for="t in reportTemplates"
          :key="`${t.source}-${t.plugin_id || ''}-${t.key}`"
          class="qxc-card item-card"
        >
          <div class="item-main">
            <div class="item-head">
              <QxcIcon name="studio-file" mount="tinted" size="16" />
              <b>{{ t.title || t.key }}</b>
              <span v-if="t.source === 'user'" class="qxc-pill gold">用户自建</span>
              <span v-else-if="t.source === 'plugin'" class="qxc-pill blue">插件</span>
              <span v-else class="qxc-pill emerald">内置预设</span>
              <span v-if="t.customized" class="qxc-pill gold">已自定义</span>
              <span v-if="t.plugin_id" class="qxc-pill blue">来源：{{ t.plugin_id }}</span>
              <span class="qxc-pill">{{ packKindLabel(t.pack_kind) }}</span>
              <span class="qxc-pill">{{ t.needs_pack ? '需数据包' : '免数据包' }}</span>
            </div>
            <code class="key-code">{{ t.key }}</code>
            <p class="item-desc">{{ t.description || '暂无适用场景说明' }}</p>
            <pre v-if="t.body" class="rp-preview">{{ t.body }}</pre>
          </div>
          <div class="item-ops">
            <template v-if="t.editable && !t.readonly && t.source === 'user'">
              <button
                class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                type="button"
                :disabled="app.readonly"
                @click="openReportTemplate(t)"
              >
                <QxcIcon name="studio-edit" size="13" />
                <span>编辑</span>
              </button>
              <button
                class="qxc-btn qxc-btn-danger qxc-btn-sm"
                type="button"
                :disabled="app.readonly"
                @click="askRemoveReportTemplate(t)"
              >
                <QxcIcon name="studio-trash" size="13" />
                <span>删除</span>
              </button>
            </template>
            <template v-else-if="t.source === 'plugin'">
              <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="openReportTemplate(t)">
                <span>查看</span>
              </button>
              <button
                class="qxc-btn qxc-btn-sm"
                type="button"
                :disabled="app.readonly"
                @click="cloneReportTemplate(t)"
              >
                <QxcIcon name="social-copy" size="13" />
                <span>复制为自建</span>
              </button>
            </template>
            <template v-else>
              <button
                class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                type="button"
                :disabled="app.readonly"
                @click="openReportTemplate(t)"
              >
                <QxcIcon name="studio-edit" size="13" />
                <span>编辑</span>
              </button>
              <button
                class="qxc-btn qxc-btn-sm"
                type="button"
                :disabled="app.readonly"
                @click="cloneReportTemplate(t)"
              >
                <QxcIcon name="social-copy" size="13" />
                <span>复制为自建</span>
              </button>
            </template>
          </div>
        </article>
      </div>
    </section>

    <!-- ============ 快捷 Prompt ============ -->
    <section v-else class="sec-body">
      <p class="tip">
        内置快捷指令支持直接点击「编辑」做本地覆盖修改（不改原件，随时可恢复内置默认）；自建 Prompt 存在本机数据目录，点「使用」可直接预填到推演输入框。
      </p>
      <div v-if="!prompts.length && !loadError" class="qxc-card empty-state">
        <QxcIcon name="insight-spark" mount="tinted" size="28" />
        <span class="es-title">暂无快捷 Prompt</span>
        <span class="es-desc">点击右上角「新建 Prompt」创建你的常用推演指令。</span>
      </div>
      <div v-else class="rp-grid">
        <article v-for="p in prompts" :key="p.id" class="qxc-card item-card">
          <div class="item-main">
            <div class="item-head">
              <QxcIcon name="insight-spark" mount="tinted" size="16" />
              <b>{{ p.name }}</b>
              <span v-if="p.source === 'builtin'" class="qxc-pill emerald">内置</span>
              <span v-else class="qxc-pill gold">用户自建</span>
              <span v-if="p.customized" class="qxc-pill gold">已自定义</span>
              <span class="p-time">更新于 {{ fmtTime(p.updated_at) }}</span>
            </div>
            <p class="p-content">{{ p.content || '暂无内容' }}</p>
          </div>
          <div class="item-ops">
            <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" @click="usePrompt(p)">
              <QxcIcon name="studio-rocket" size="13" />
              <span>使用</span>
            </button>
            <button
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="app.readonly"
              @click="openPrompt(p)"
            >
              <QxcIcon name="studio-edit" size="13" />
              <span>编辑</span>
            </button>
            <button
              v-if="p.source !== 'builtin'"
              class="qxc-btn qxc-btn-danger qxc-btn-sm"
              type="button"
              :disabled="app.readonly"
              @click="removePrompt(p)"
            >
              <QxcIcon name="studio-trash" size="13" />
              <span>删除</span>
            </button>
          </div>
        </article>
      </div>
    </section>

    <!-- Prompt 编辑弹窗 -->
    <div v-if="editingPrompt" class="qxc-modal-mask" @click.self="editingPrompt = null">
      <div class="qxc-modal-card modal-editor modal-editor-md">
        <div class="modal-head editor-head">
          <div class="editor-head-meta">
            <div class="editor-icon-badge">
              <QxcIcon name="insight-spark" mount="tinted" size="18" />
            </div>
            <div class="editor-title-block">
              <div class="editor-title-row">
                <h3>
                  {{ editingPrompt.is_builtin
                    ? `编辑内置快捷指令：${editingPrompt.name || editingPrompt.key}`
                    : (editingPrompt.id ? '编辑 Prompt' : '新建 Prompt') }}
                </h3>
                <span v-if="editingPrompt.is_builtin" class="qxc-pill emerald">内置预设</span>
                <span v-else class="qxc-pill gold">用户自建</span>
                <span v-if="editingPrompt.customized" class="qxc-pill gold">已自定义</span>
              </div>
              <p class="editor-sub">
                {{ editingPrompt.is_builtin
                  ? `指令键 ${editingPrompt.key} · 保存至用户本地覆盖层，随时可恢复内置默认`
                  : '保存后立即可在推演工作区一键引用' }}
              </p>
            </div>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="editingPrompt = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="modal-body editor-body">
          <div v-if="editingPrompt.loading" class="editor-loading">正在读取完整指令内容…</div>
          <template v-else>
            <div v-if="editingPrompt.is_builtin" class="override-banner">
              <span>对内置快捷指令的修改仅写入本地覆盖配置，不改动只读内置库，可随时一键恢复默认。</span>
            </div>
            <label class="field">
              <span class="lbl">名称</span>
              <input v-model.trim="editingPrompt.name" class="qxc-input" placeholder="如：赛前速览" />
            </label>
            <div class="editor-codearea-wrap">
              <div class="codearea-bar">
                <span class="lbl">Prompt 提示词正文</span>
                <span class="codearea-stats">{{ textStats(editingPrompt.content) }}</span>
              </div>
              <textarea
                v-model="editingPrompt.content"
                class="qxc-textarea editor-codearea"
                rows="10"
                placeholder="推演时可直接引用的提示词"
              ></textarea>
            </div>
          </template>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="操作未完成" />
        </div>
        <div class="modal-foot editor-foot">
          <div class="editor-foot-left">
            <button
              v-if="editingPrompt.is_builtin && editingPrompt.customized"
              class="qxc-btn qxc-btn-ghost"
              type="button"
              :disabled="saving || editingPrompt.loading || app.readonly"
              @click="resetPromptOverride"
            >
              恢复内置默认
            </button>
          </div>
          <div class="editor-foot-actions">
            <button class="qxc-btn qxc-btn-ghost" type="button" @click="editingPrompt = null">取消</button>
            <button
              class="qxc-btn qxc-btn-primary"
              type="button"
              :disabled="!editingPrompt.name || !editingPrompt.content || saving || editingPrompt.loading || app.readonly"
              @click="savePrompt"
            >
              {{ saving ? '保存中…' : '保存并生效' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 报告模板弹窗 -->
    <div v-if="reportForm" class="qxc-modal-mask" @click.self="reportForm = null">
      <div class="qxc-modal-card modal-editor modal-editor-lg">
        <div class="modal-head editor-head">
          <div class="editor-head-meta">
            <div class="editor-icon-badge">
              <QxcIcon name="studio-file" mount="tinted" size="18" />
            </div>
            <div class="editor-title-block">
              <div class="editor-title-row">
                <h3>
                  {{ reportForm.readonly
                    ? `查看报告模板：${reportForm.title || reportForm.key}`
                    : (reportForm.is_builtin
                      ? `编辑内置模板：${reportForm.title || reportForm.key}`
                      : (reportForm.editing ? `编辑报告模板：${reportForm.key}` : '新建报告模板')) }}
                </h3>
                <span v-if="reportForm.source === 'user'" class="qxc-pill gold">用户自建</span>
                <span v-else-if="reportForm.source === 'plugin'" class="qxc-pill blue">插件</span>
                <span v-else class="qxc-pill emerald">内置预设</span>
                <span v-if="reportForm.customized" class="qxc-pill gold">已自定义</span>
              </div>
              <p class="editor-sub">
                {{ reportForm.key ? `模板标识 ${reportForm.key}` : '新建报告模板' }}
                <template v-if="reportForm.is_builtin"> · 修改写入本地覆盖层，直出报告立即生效</template>
              </p>
            </div>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="reportForm = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="modal-body editor-body">
          <div v-if="reportForm.loading" class="editor-loading">正在读取模板完整内容…</div>
          <template v-else>
            <div v-if="reportForm.readonly" class="readonly-banner">
              <span>
                该模板为插件{{ reportForm.plugin_id ? `（${reportForm.plugin_id}）` : '' }}挂载模板，运行时只读。
              </span>
              <button v-if="!app.readonly" class="qxc-btn qxc-btn-sm" type="button" @click="cloneReportTemplate(reportForm)">
                <QxcIcon name="social-copy" size="13" />
                <span>复制为自建模板</span>
              </button>
            </div>
            <div v-else-if="reportForm.is_builtin" class="override-banner">
              <span>内置模板采用本地覆盖机制保存（user-assets/overrides），不改动只读安装包，支持随时恢复默认。</span>
            </div>
            <div class="form-grid">
              <label class="field">
                <span class="lbl">模板标识 key（1-64 位小写字母、数字与连字符）</span>
                <input
                  v-model.trim="reportForm.key"
                  class="qxc-input"
                  :disabled="reportForm.editing || reportForm.readonly || reportForm.is_builtin"
                  placeholder="my-prematch"
                />
                <span v-if="!reportForm.editing && !reportForm.readonly && reportKeyHint" class="field-hint err">
                  {{ reportKeyHint }}
                </span>
              </label>
              <label class="field">
                <span class="lbl">模板名称</span>
                <input
                  v-model.trim="reportForm.title"
                  class="qxc-input"
                  :disabled="reportForm.readonly"
                  maxlength="60"
                  placeholder="我的赛前重点分析"
                />
              </label>
            </div>
            <div class="form-grid">
              <label class="field">
                <span class="lbl">适用场景 / 视角分类</span>
                <select
                  v-model="reportForm.pack_kind"
                  class="qxc-select"
                  :disabled="reportForm.readonly"
                  @change="onPackKindChange"
                >
                  <option value="prematch">赛前分析（prematch）</option>
                  <option value="intel">伤停与临场（intel）</option>
                  <option value="postmatch">赛后复盘（postmatch）</option>
                  <option value="plain">通俗解读（plain）</option>
                </select>
              </label>
              <label class="field check-field">
                <span class="lbl">数据包要求</span>
                <label class="check-row">
                  <input v-model="reportForm.needs_pack" type="checkbox" :disabled="reportForm.readonly" />
                  <span>生成前需要先挂载比赛数据包</span>
                </label>
              </label>
            </div>
            <label class="field">
              <span class="lbl">适用场景简述（选填，最多 200 字）</span>
              <input
                v-model.trim="reportForm.description"
                class="qxc-input"
                :disabled="reportForm.readonly"
                maxlength="200"
                placeholder="例如：侧重近 5 场预期进球与伤停对照的赛前报告"
              />
            </label>
            <div class="editor-codearea-wrap">
              <div class="codearea-bar">
                <span class="lbl">Markdown 提示词正文（20-20000 字）</span>
                <span class="codearea-stats">{{ textStats(reportForm.body) }}</span>
              </div>
              <textarea
                v-model="reportForm.body"
                class="qxc-textarea editor-codearea"
                rows="12"
                :disabled="reportForm.readonly"
                placeholder="请按以下结构输出本场比赛报告…"
              ></textarea>
            </div>
          </template>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="操作未完成" />
        </div>
        <div class="modal-foot editor-foot">
          <template v-if="reportForm.readonly">
            <div class="editor-foot-left"></div>
            <div class="editor-foot-actions">
              <button v-if="!app.readonly" class="qxc-btn" type="button" @click="cloneReportTemplate(reportForm)">
                <QxcIcon name="social-copy" size="14" />
                <span>复制为自建模板</span>
              </button>
              <button class="qxc-btn qxc-btn-ghost" type="button" @click="reportForm = null">关闭</button>
            </div>
          </template>
          <template v-else>
            <div class="editor-foot-left">
              <button
                v-if="reportForm.is_builtin && reportForm.customized"
                class="qxc-btn qxc-btn-ghost"
                type="button"
                :disabled="saving || reportForm.loading || app.readonly"
                @click="resetReportTemplateOverride"
              >
                恢复内置默认
              </button>
            </div>
            <div class="editor-foot-actions">
              <button class="qxc-btn qxc-btn-ghost" type="button" @click="reportForm = null">取消</button>
              <button
                class="qxc-btn qxc-btn-primary"
                type="button"
                :disabled="saving || reportForm.loading || app.readonly"
                @click="saveReportTemplate"
              >{{ saving ? '保存中…' : '保存并生效' }}</button>
            </div>
          </template>
        </div>
      </div>
    </div>

    <!-- 删除报告模板确认弹层 -->
    <div v-if="reportDeleteTarget" class="qxc-modal-mask" @click.self="reportDeleteTarget = null">
      <div class="qxc-modal-card modal-sm">
        <div class="modal-head">
          <div class="modal-title-row">
            <QxcIcon name="studio-trash" mount="tinted" size="18" />
            <h3>删除自建报告模板</h3>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="reportDeleteTarget = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="modal-body">
          <p class="confirm-text">
            确认删除「{{ reportDeleteTarget.title || reportDeleteTarget.key }}」（<code>{{ reportDeleteTarget.key }}</code>）？
            删除后将同步从对话页「分析报告」菜单撤下。
          </p>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="删除失败" />
        </div>
        <div class="modal-foot">
          <button class="qxc-btn qxc-btn-ghost" type="button" @click="reportDeleteTarget = null">取消</button>
          <button
            class="qxc-btn qxc-btn-danger"
            type="button"
            :disabled="saving || app.readonly"
            @click="confirmRemoveReportTemplate"
          >{{ saving ? '删除中…' : '确认删除' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 报告模板与快捷 Prompt 管理子组件。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import { useChatStore } from '../../stores/chat'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'

const KEY_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const PACK_KIND_LABELS = {
  prematch: '赛前分析',
  intel: '伤停与临场',
  postmatch: '赛后复盘',
  plain: '通俗解读',
}

const router = useRouter()
const app = useAppStore()
const chat = useChatStore()

const subTab = ref('report-prompts')
const reportTemplates = ref([])
const prompts = ref([])
const loadError = ref('')
const loadErrorDetail = ref(null)
const formError = ref('')
const formErrorDetail = ref(null)
const saving = ref(false)

const editingPrompt = ref(null)
const reportForm = ref(null)
const reportDeleteTarget = ref(null)

function extractReportTemplates(res) {
  if (Array.isArray(res)) return res
  return Array.isArray(res?.templates) ? res.templates : []
}

async function loadAll() {
  loadError.value = ''
  loadErrorDetail.value = null
  try {
    const [tplRes, promptRows] = await Promise.all([
      api.get('/api/report/templates'),
      api.get('/api/workshop/prompts'),
    ])
    reportTemplates.value = extractReportTemplates(tplRes)
    prompts.value = Array.isArray(promptRows) ? promptRows : []
  } catch (e) {
    loadError.value = e?.msg || '模板与 Prompt 数据加载失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

async function loadReportTemplates(syncChat = false) {
  const res = await api.get('/api/report/templates')
  reportTemplates.value = extractReportTemplates(res)
  if (syncChat) await chat.loadTemplates(true)
}

// ---- 报告模板 ----
const packKindLabel = (kind) => PACK_KIND_LABELS[kind] || kind || '赛前分析'

const reportKeyHint = computed(() => {
  const f = reportForm.value
  if (!f || f.editing || f.readonly) return ''
  const k = (f.key || '').trim()
  if (!k) return ''
  if (k.length > 64 || !KEY_PATTERN.test(k)) {
    return '格式不合法：仅支持 1-64 位小写字母、数字与单个连字符（如 my-prematch）'
  }
  return ''
})

function textStats(text) {
  const s = String(text || '')
  const lines = s ? s.split(/\r?\n/).length : 0
  return `${s.trim().length} 字 · ${lines} 行`
}

async function openReportTemplate(tpl) {
  formError.value = ''
  formErrorDetail.value = null
  if (!tpl) {
    reportForm.value = {
      editing: false, readonly: false, is_builtin: false, customized: false, loading: false,
      source: 'user', plugin_id: '', key: '', title: '', pack_kind: 'prematch', needs_pack: true,
      description: '', body: '',
    }
    return
  }
  const source = tpl.source || 'builtin'
  if (source === 'plugin') {
    reportForm.value = {
      editing: true,
      readonly: true,
      is_builtin: false,
      customized: false,
      loading: false,
      source: 'plugin',
      plugin_id: tpl.plugin_id || '',
      key: tpl.key || '',
      title: tpl.title || tpl.key || '',
      pack_kind: PACK_KIND_LABELS[tpl.pack_kind] ? tpl.pack_kind : 'prematch',
      needs_pack: tpl.needs_pack !== undefined ? Boolean(tpl.needs_pack) : true,
      description: tpl.description || '',
      body: tpl.body || '',
    }
    return
  }
  const isBuiltin = source === 'builtin'
  reportForm.value = {
    editing: true,
    readonly: isBuiltin ? false : Boolean(tpl.readonly || !tpl.editable),
    is_builtin: isBuiltin,
    customized: Boolean(tpl.customized),
    loading: isBuiltin,
    source,
    plugin_id: tpl.plugin_id || '',
    key: tpl.key || '',
    title: tpl.title || tpl.key || '',
    pack_kind: PACK_KIND_LABELS[tpl.pack_kind] ? tpl.pack_kind : 'prematch',
    needs_pack: tpl.needs_pack !== undefined ? Boolean(tpl.needs_pack) : true,
    description: tpl.description || '',
    body: tpl.body || '',
  }
  if (!isBuiltin) return
  try {
    const detail = await api.get(`/api/workshop/overrides/detail?kind=report_template&key=${encodeURIComponent(tpl.key)}`)
    if (!reportForm.value || reportForm.value.key !== tpl.key) return
    reportForm.value = {
      ...reportForm.value,
      loading: false,
      customized: Boolean(detail?.customized),
      title: detail?.title ?? reportForm.value.title,
      pack_kind: PACK_KIND_LABELS[detail?.pack_kind] ? detail.pack_kind : reportForm.value.pack_kind,
      needs_pack: detail?.needs_pack !== undefined ? Boolean(detail.needs_pack) : reportForm.value.needs_pack,
      description: detail?.description ?? reportForm.value.description,
      body: detail?.body ?? reportForm.value.body,
    }
  } catch (e) {
    if (!reportForm.value || reportForm.value.key !== tpl.key) return
    reportForm.value.loading = false
    formError.value = e?.msg || '读取报告模板详情失败'
    formErrorDetail.value = e?.type ? e : null
  }
}

function cloneReportTemplate(tpl) {
  if (app.readonly || !tpl) return
  formError.value = ''
  formErrorDetail.value = null
  const baseKey = String(tpl.key || 'custom').replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '') || 'custom'
  reportForm.value = {
    editing: false,
    readonly: false,
    is_builtin: false,
    customized: false,
    loading: false,
    source: 'user',
    plugin_id: '',
    key: `${baseKey}-custom`.slice(0, 64),
    title: `${tpl.title || tpl.key}（自建）`.slice(0, 60),
    pack_kind: PACK_KIND_LABELS[tpl.pack_kind] ? tpl.pack_kind : 'prematch',
    needs_pack: tpl.needs_pack !== undefined ? Boolean(tpl.needs_pack) : true,
    description: tpl.description || '',
    body: tpl.body || '',
  }
}

function onPackKindChange() {
  const f = reportForm.value
  if (!f || f.editing || f.readonly) return
  f.needs_pack = f.pack_kind !== 'plain'
}

async function saveReportTemplate() {
  const f = reportForm.value
  if (!f || f.readonly || app.readonly) return
  const key = (f.key || '').trim()
  const title = (f.title || '').trim()
  const body = (f.body || '').trim()
  formError.value = ''
  formErrorDetail.value = null

  if (!key || key.length > 64 || !KEY_PATTERN.test(key)) {
    formError.value = '模板 key 只能是 1-64 位小写字母、数字与连字符'
    return
  }
  if (!title) {
    formError.value = '请填写模板名称'
    return
  }
  if (body.length < 20 || body.length > 20000) {
    formError.value = `Markdown 提示词正文需为 20-20000 字（当前 ${body.length} 字）`
    return
  }
  saving.value = true
  try {
    if (f.is_builtin) {
      await api.put('/api/workshop/overrides', {
        kind: 'report_template',
        key,
        title,
        description: (f.description || '').trim(),
        needs_pack: Boolean(f.needs_pack),
        pack_kind: f.pack_kind || 'prematch',
        body,
      })
    } else {
      await api.put(`/api/report/templates/${encodeURIComponent(key)}`, {
        title,
        description: (f.description || '').trim(),
        needs_pack: Boolean(f.needs_pack),
        pack_kind: f.pack_kind || 'prematch',
        body,
      })
    }
    reportForm.value = null
    await loadReportTemplates(true)
  } catch (e) {
    formError.value = e?.msg || '保存报告模板失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function resetReportTemplateOverride() {
  const f = reportForm.value
  if (!f || !f.is_builtin || app.readonly) return
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    const res = await api.del(`/api/workshop/overrides?kind=report_template&key=${encodeURIComponent(f.key)}`)
    reportForm.value = {
      ...f,
      customized: false,
      title: res?.title ?? f.title,
      pack_kind: PACK_KIND_LABELS[res?.pack_kind] ? res.pack_kind : f.pack_kind,
      needs_pack: res?.needs_pack !== undefined ? Boolean(res.needs_pack) : f.needs_pack,
      description: res?.description ?? f.description,
      body: res?.body ?? f.body,
    }
    await loadReportTemplates(true)
  } catch (e) {
    formError.value = e?.msg || '恢复内置默认失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

function askRemoveReportTemplate(tpl) {
  if (app.readonly || !tpl || tpl.readonly || tpl.source !== 'user') return
  formError.value = ''
  formErrorDetail.value = null
  reportDeleteTarget.value = tpl
}

async function confirmRemoveReportTemplate() {
  const tpl = reportDeleteTarget.value
  if (!tpl || app.readonly) return
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    await api.del(`/api/report/templates/${encodeURIComponent(tpl.key)}`)
    reportDeleteTarget.value = null
    await loadReportTemplates(true)
  } catch (e) {
    formError.value = e?.msg || '删除报告模板失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

// ---- 快捷 Prompt ----
async function openPrompt(p) {
  formError.value = ''
  formErrorDetail.value = null
  if (!p) {
    editingPrompt.value = {
      id: null,
      key: '',
      is_builtin: false,
      customized: false,
      loading: false,
      name: '',
      content: '',
    }
    return
  }
  const isBuiltin = p.source === 'builtin' && Boolean(p.builtin_key)
  const key = p.builtin_key || String(p.id || '')
  editingPrompt.value = {
    id: p.id,
    key,
    is_builtin: isBuiltin,
    customized: Boolean(p.customized),
    loading: isBuiltin,
    name: p.name || '',
    content: p.content || '',
  }
  if (!isBuiltin) return
  try {
    const detail = await api.get(`/api/workshop/overrides/detail?kind=prompt&key=${encodeURIComponent(key)}`)
    if (!editingPrompt.value || editingPrompt.value.key !== key) return
    editingPrompt.value = {
      ...editingPrompt.value,
      loading: false,
      customized: Boolean(detail?.customized),
      name: detail?.name ?? editingPrompt.value.name,
      content: detail?.content ?? editingPrompt.value.content,
    }
  } catch (err) {
    if (!editingPrompt.value || editingPrompt.value.key !== key) return
    editingPrompt.value.loading = false
    formError.value = err?.msg || '读取快捷指令详情失败'
    formErrorDetail.value = err?.type ? err : null
  }
}

async function usePrompt(p) {
  chat.setDraft((p.content || '').trim())
  await router.push('/chat')
  if (!chat.currentId) await chat.createSession({ mode: 'agent' })
}

async function savePrompt() {
  const e = editingPrompt.value
  if (!e || app.readonly) return
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    if (e.is_builtin) {
      await api.put('/api/workshop/overrides', {
        kind: 'prompt',
        key: e.key,
        name: e.name,
        content: e.content,
      })
    } else {
      const body = { name: e.name, content: e.content }
      if (e.id) await api.put(`/api/workshop/prompts/${e.id}`, body)
      else await api.post('/api/workshop/prompts', body)
    }
    editingPrompt.value = null
    const rows = await api.get('/api/workshop/prompts')
    prompts.value = Array.isArray(rows) ? rows : []
  } catch (err) {
    formError.value = err?.msg || '保存 Prompt 失败'
    formErrorDetail.value = err?.type ? err : null
  } finally {
    saving.value = false
  }
}

async function resetPromptOverride() {
  const e = editingPrompt.value
  if (!e || !e.is_builtin || app.readonly) return
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    const res = await api.del(`/api/workshop/overrides?kind=prompt&key=${encodeURIComponent(e.key)}`)
    editingPrompt.value = {
      ...e,
      customized: false,
      name: res?.name ?? e.name,
      content: res?.content ?? e.content,
    }
    const rows = await api.get('/api/workshop/prompts')
    prompts.value = Array.isArray(rows) ? rows : []
  } catch (err) {
    formError.value = err?.msg || '恢复内置默认失败'
    formErrorDetail.value = err?.type ? err : null
  } finally {
    saving.value = false
  }
}

async function removePrompt(p) {
  if (app.readonly || !window.confirm(`删除 Prompt「${p.name}」？`)) return
  try {
    await api.del(`/api/workshop/prompts/${p.id}`)
    const rows = await api.get('/api/workshop/prompts')
    prompts.value = Array.isArray(rows) ? rows : []
  } catch (err) {
    loadError.value = err?.msg || '删除 Prompt 失败'
    loadErrorDetail.value = err?.type ? err : null
  }
}

function fmtTime(ts) {
  if (!ts) return '暂无'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

onMounted(() => {
  loadAll()
})
</script>

<style scoped>
.rp-wrap {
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

.rp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 14px;
}
.item-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 14px;
  transition: box-shadow var(--qxc-motion), transform var(--qxc-motion);
}
.item-card:hover {
  box-shadow: var(--shadow-hover);
}
.item-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.item-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.item-head b {
  font-size: 15px;
  font-weight: 800;
  color: var(--ink-1);
}
.key-code {
  font-size: 11.5px;
  color: var(--ink-3);
}
.item-desc {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.6;
}
.rp-preview {
  margin: 2px 0 0;
  padding: 10px 12px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.6;
  white-space: pre-wrap;
  font-family: inherit;
  max-height: 96px;
  overflow: hidden;
}
.p-content {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.65;
  white-space: pre-wrap;
}
.p-time {
  margin-left: auto;
  font-size: 11.5px;
  color: var(--ink-3);
}
.item-ops {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  padding-top: 10px;
  border-top: 1px dashed var(--hairline);
}

/* 弹窗内部布局与高颜值编辑器 */
.modal-sm { max-width: 460px; }
.modal-md { max-width: 560px; }
.modal-lg { max-width: 700px; }
.modal-editor {
  border-radius: 16px;
  overflow: hidden;
  box-shadow: 0 24px 64px rgba(15, 23, 42, 0.2);
}
.modal-editor-md { max-width: 720px; }
.modal-editor-lg { max-width: 840px; }
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--hairline);
}
.editor-head {
  background: linear-gradient(135deg, rgba(16, 185, 129, 0.08) 0%, rgba(59, 130, 246, 0.05) 100%);
  padding: 16px 22px;
}
.editor-head-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.editor-icon-badge {
  width: 38px;
  height: 38px;
  border-radius: 10px;
  background: var(--surface, #fff);
  border: 1px solid rgba(16, 185, 129, 0.22);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow: 0 2px 8px rgba(16, 185, 129, 0.08);
}
.editor-title-block {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.editor-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.editor-sub {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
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
.editor-body {
  padding: 18px 22px;
}
.editor-loading {
  padding: 36px 0;
  text-align: center;
  font-size: 13px;
  color: var(--ink-3);
}
.override-banner {
  padding: 10px 14px;
  border-radius: var(--r-md);
  background: rgba(16, 185, 129, 0.08);
  border: 1px solid rgba(16, 185, 129, 0.22);
  color: var(--emerald-700, #047857);
  font-size: 12.5px;
  line-height: 1.55;
}
.editor-codearea-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.codearea-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.codearea-stats {
  font-size: 11.5px;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}
.editor-codearea {
  font-family: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.65;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  transition: border-color 0.15s ease, background 0.15s ease;
}
.editor-codearea:focus {
  background: var(--surface, #fff);
  border-color: var(--emerald-500, #10b981);
}
.modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 14px 20px;
  background: var(--surface-tint);
  border-top: 1px solid var(--hairline);
}
.editor-foot {
  justify-content: space-between;
  align-items: center;
  padding: 14px 22px;
}
.editor-foot-left,
.editor-foot-actions {
  display: flex;
  align-items: center;
  gap: 8px;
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
.readonly-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-radius: var(--r-md);
  background: var(--blue-50);
  color: var(--blue-600);
  font-size: 12.5px;
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.check-field {
  justify-content: flex-end;
}
.check-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  font-size: 13px;
  color: var(--ink-1);
  cursor: pointer;
}
.field-hint.err {
  font-size: 11.5px;
  color: var(--rose-600);
}
.confirm-text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--ink-2);
}

@media (max-width: 720px) {
  .rp-grid {
    grid-template-columns: 1fr;
  }
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
