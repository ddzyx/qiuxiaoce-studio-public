<!--
  大模型网关、记忆与外观设置卡片（LlmGatewayCard.vue）

  所属模块：web/src/components/settings/LlmGatewayCard.vue
  主要职责：
  1. 大模型接入配置（/api/settings/llm/presets + /api/settings/llm + /api/settings/workbench）：
     厂商预设卡片联动 base_url、默认模型与兼容参数；API Key（只写不回显）、连通性测试与保存；
     高级参数（网关微调、输出上限 max_tokens、联网搜索开关与 extra_body JSON）折叠展示；
     保存后调用 useAppStore().refreshMetrics() 联动顶栏引擎状态；
  2. 长期记忆主题文件管理（/api/settings/memory）；
  3. 工作台自定义壁纸（/api/settings/wallpaper）与 L3 插件设置插槽（settings.section）。
-->
<template>
  <div class="lg-wrap">
    <!-- 1. 模型与网关 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-cpu" mount="tinted" size="18" />
        <h3>模型网关与默认模型</h3>
        <span class="qxc-pill emerald">{{ llm.model_main || defaultModel || '未配置' }}</span>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="openOnboarding">新手向导</button>
        <button class="qxc-btn qxc-btn-gold qxc-btn-sm" type="button" @click="openAiHelper">
          <QxcIcon name="insight-spark" size="14" />
          <span>不会配？交给 AI 指导</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="loadAll">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新</span>
        </button>
      </div>
      <p class="card-sub">
        选择厂商后自动匹配网关地址与推荐模型，密钥保存在本机 <code>{{ llm.config_file || 'server/.env' }}</code>（只写不回显，留空即不改动）。
      </p>

      <!-- 厂商预设卡片 -->
      <div class="preset-grid">
        <button
          v-for="p in presets"
          :key="p.id"
          type="button"
          class="preset-card"
          :class="{ active: selectedId === p.id }"
          :disabled="app.readonly"
          @click="selectPreset(p.id)"
        >
          <div class="pc-top">
            <span class="pc-name">{{ p.name }}</span>
            <span v-if="p.badge" class="qxc-pill" :class="badgeToneClass(p.badge_tone)">{{ p.badge }}</span>
          </div>
          <p class="pc-desc">{{ p.tagline }}</p>
        </button>
      </div>

      <!-- 领 Key 指引 -->
      <div class="guide-box">
        <div class="guide-head">
          <b>{{ selectedPreset.name }} · 获取密钥步骤</b>
          <a
            v-if="selectedPreset.key_url"
            class="key-link-btn"
            :href="selectedPreset.key_url"
            target="_blank"
            rel="noopener noreferrer"
          >
            去官网领 Key ↗
          </a>
        </div>
        <ol class="key-steps">
          <li v-for="(step, idx) in selectedPreset.key_steps" :key="idx">{{ step }}</li>
        </ol>
      </div>

      <!-- 主表单：粘贴密钥 + 选模型（custom 时额外展开网关地址） -->
      <div class="form-rows">
        <div v-if="selectedPreset.id === 'custom'" class="set-row">
          <label for="llm-base-url">网关地址</label>
          <input
            id="llm-base-url"
            v-model.trim="llmForm.base_url"
            class="qxc-input grow"
            placeholder="https://你的网关/v1"
          />
        </div>

        <div class="set-row">
          <label for="llm-api-key">访问密钥</label>
          <input
            id="llm-api-key"
            v-model.trim="llmForm.api_key"
            class="qxc-input grow"
            type="password"
            autocomplete="new-password"
            :placeholder="keyPlaceholder"
          />
          <span v-if="selectedPreset.requires_key === false" class="row-hint">
            本地模型无需真实密钥（留空自动使用本地标识）
          </span>
        </div>

        <div class="set-row">
          <label for="llm-default-model">默认模型</label>
          <select
            v-if="!manualModel && displayModels.length && selectedPreset.id !== 'custom'"
            id="llm-default-model"
            v-model="defaultModel"
            class="qxc-select grow"
          >
            <option v-for="m in displayModels" :key="m.id" :value="m.id">
              {{ m.label }}（{{ m.id }}）
            </option>
          </select>
          <input
            v-else
            id="llm-default-model"
            v-model.trim="defaultModel"
            class="qxc-input grow"
            :placeholder="llm.model_env_default || '输入模型标识，例如 deepseek-flash'"
          />
          <button
            v-if="selectedPreset.id === 'ollama' || sameBaseUrlAsSaved || llmForm.api_key.trim().length >= 8"
            type="button"
            class="sync-btn"
            :disabled="discovering || app.readonly"
            title="立即向该网关拉取官方最新可用模型列表"
            @click="runDiscover({ force: true })"
          >
            <QxcIcon name="ui-refresh" size="12" :class="{ spin: discovering }" />
            <span>{{ discovering ? '同步中…' : '刷新最新模型' }}</span>
          </button>
          <button
            v-if="displayModels.length && selectedPreset.id !== 'custom'"
            type="button"
            class="mode-toggle"
            @click="manualModel = !manualModel"
          >
            {{ manualModel ? '切回列表' : '手动输入' }}
          </button>
        </div>
        <p v-if="syncHint" class="row-hint sync-hint">{{ syncHint }}</p>
      </div>

      <!-- 折叠高级参数 -->
      <details class="adv-details">
        <summary>高级参数（一般不用动）</summary>
        <div class="adv-inner">
          <div v-if="selectedPreset.id !== 'custom'" class="set-row">
            <label for="llm-adv-base-url">网关地址</label>
            <input
              id="llm-adv-base-url"
              v-model.trim="llmForm.base_url"
              class="qxc-input grow"
              placeholder="https://你的网关/v1"
            />
          </div>
          <div class="set-row">
            <label for="llm-max-tokens">输出上限</label>
            <input
              id="llm-max-tokens"
              v-model.number="llmForm.max_tokens"
              class="qxc-input small-num"
              type="number"
              min="1024"
              max="131072"
              step="1024"
              placeholder="16384"
            />
            <span class="row-hint">单次报告生成最大 Token 数（默认 16384）</span>
          </div>
          <div class="set-row">
            <label>联网搜索</label>
            <button
              class="switch"
              :class="{ on: llmForm.web_search_enabled }"
              type="button"
              role="switch"
              :aria-checked="!!llmForm.web_search_enabled"
              :disabled="app.readonly"
              @click="toggleLlmWebSearch"
            ><i /></button>
            <span class="row-hint">
              {{ llmForm.web_search_enabled ? '已开启：直连报告会附带下方联网参数' : '关闭：仅使用数据包与会话历史' }}
            </span>
          </div>
          <div class="set-row align-top">
            <label for="llm-extra-body">联网参数</label>
            <textarea
              id="llm-extra-body"
              v-model="llmForm.extra_body"
              class="qxc-textarea json-input"
              rows="4"
              spellcheck="false"
              :disabled="app.readonly"
            ></textarea>
          </div>
          <p class="card-sub indent">
            合并进 OpenAI 兼容请求体的 JSON 对象（如 <code>{{ defaultExtraText }}</code>）；留空或 <code>{}</code> 表示不附加参数。
          </p>
        </div>
      </details>

      <div class="ops-row">
        <button
          class="qxc-btn qxc-btn-primary"
          type="button"
          :disabled="llmSaving || app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="saveLlm"
        >{{ llmSaving ? '保存中…' : '保存模型配置' }}</button>
        <button
          class="qxc-btn"
          type="button"
          :disabled="llmTesting || app.readonly"
          @click="testLlm"
        >
          <QxcIcon name="studio-sync" size="14" />
          <span>{{ llmTesting ? '测试中…' : '测试连通性' }}</span>
        </button>
        <span v-if="llmSaved" class="ok-inline">
          <QxcIcon name="studio-check" size="14" />
          <span>已保存并同步顶栏</span>
        </span>
      </div>

      <ErrorNotice v-if="llmErrorDetail" compact :error="llmErrorDetail" title="模型接入操作未完成" />
      <p v-else-if="llmMsg" class="msg-tip" :class="{ ok: llmOk }">{{ llmMsg }}</p>
    </section>

    <!-- 2. 记忆流管理 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-book" mount="tinted" size="18" />
        <h3>长期记忆文件</h3>
        <span class="qxc-pill">{{ memory.files.length }} 个文件</span>
      </div>
      <p class="card-sub">推演过程中沉淀的偏好与结论主题文件，新会话自动召回。</p>
      <ErrorNotice v-if="memoryErrorDetail" compact :error="memoryErrorDetail" title="记忆文件读取失败" />
      <ul v-else-if="memory.files.length" class="kv-list">
        <li v-for="f in memory.files" :key="f.name">
          <code class="m-name">{{ f.name }}</code>
          <div class="mem-right">
            <span class="m-meta">{{ (f.size / 1024).toFixed(1) }} KB · {{ fmtDate(f.updated_at) }}</span>
            <button class="qxc-btn qxc-btn-danger qxc-btn-sm" type="button" :disabled="app.readonly" @click="clearMemory(f.name)">
              <QxcIcon name="studio-trash" size="13" />
              <span>清除</span>
            </button>
          </div>
        </li>
      </ul>
      <p v-else class="hint">暂无记忆文件</p>
    </section>

    <!-- 3. 工作台壁纸 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-palette" mount="tinted" size="18" />
        <h3>工作台壁纸</h3>
      </div>
      <p class="card-sub">
        工作台自定义背景（支持 jpg / png / webp，不超过 8MB；未上传自定义壁纸时默认展示绿茵浅色画布）。
      </p>
      <div class="wp-row">
        <div class="wp-preview" :class="{ empty: !wallpaperUrl }">
          <img v-if="wallpaperUrl" :src="wallpaperUrl" alt="壁纸预览" />
          <div v-else class="wp-default-canvas">
            <span class="qxc-pill emerald">默认画布</span>
            <span>绿茵浅色画布</span>
          </div>
        </div>
        <div class="wp-ops">
          <label class="qxc-btn qxc-btn-sm" :class="{ disabled: app.readonly }">
            <QxcIcon name="studio-upload" size="14" />
            <span>上传壁纸</span>
            <input type="file" accept=".jpg,.jpeg,.png,.webp" hidden :disabled="app.readonly" @change="uploadWallpaper" />
          </label>
          <button
            v-if="wallpaperUrl"
            class="qxc-btn qxc-btn-ghost qxc-btn-sm"
            type="button"
            :disabled="app.readonly"
            @click="clearWallpaper"
          >恢复默认</button>
          <ErrorNotice v-if="wpErrorDetail || wpError" compact :error="wpErrorDetail || wpError" title="壁纸操作未完成" />
        </div>
      </div>
    </section>

    <!-- 4. 插件设置分区（仅当 L3 插件注册时渲染） -->
    <section v-if="hasPluginSettingsSection" class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="nav-tools" mount="tinted" size="18" />
        <h3>插件扩展设置</h3>
        <span class="spacer" />
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="router.push('/extensions?tab=plugins')">管理插件</button>
      </div>
      <PluginSlot name="settings.section" />
    </section>
  </div>
</template>

<script setup>
/**
 * 模型网关、记忆与外观设置卡片组件。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, apiUrl } from '../../api/client'
import { useAppStore } from '../../stores/app'
import { applyWallpaper } from '../../utils/wallpaper'
import { DEFAULT_EXTRA_BODY_TEXT, formatExtraBody, parseExtraBody } from '../../utils/llmExtra'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import {
  FALLBACK_LLM_PRESETS_RESPONSE,
  discoverProviderModels,
  fetchLlmPresets,
  mergePresetAndLiveModels,
} from '../common/LlmOnboardingModal.vue'
import PluginSlot from '../../plugin-host/PluginSlot.vue'
import { hostState } from '../../plugin-host/index'

const app = useAppStore()
const router = useRouter()

const hasPluginSettingsSection = computed(() => (hostState.panels['settings.section'] || []).length > 0)

// ---- LLM 网关 ----
const presets = ref(FALLBACK_LLM_PRESETS_RESPONSE.presets)
const selectedId = ref(FALLBACK_LLM_PRESETS_RESPONSE.default_preset_id)
const manualModel = ref(false)

const llm = ref({})
const defaultModel = ref(FALLBACK_LLM_PRESETS_RESPONSE.presets[0]?.default_model || 'deepseek-flash')
const llmForm = ref({
  base_url: FALLBACK_LLM_PRESETS_RESPONSE.presets[0]?.base_url || '',
  api_key: '',
  web_search_enabled: false,
  extra_body: DEFAULT_EXTRA_BODY_TEXT,
  max_tokens: 16384,
})
const defaultExtraText = DEFAULT_EXTRA_BODY_TEXT.replace(/\s*\n\s*/g, '')
const llmSaving = ref(false)
const llmTesting = ref(false)
const llmSaved = ref(false)
const llmMsg = ref('')
const llmOk = ref(false)
const llmErrorDetail = ref(null)
const discovering = ref(false)
const syncHint = ref('')
const liveModels = ref([])
let llmTimer = 0
let discoverDebounce = 0

const selectedPreset = computed(() => {
  return presets.value.find((p) => p.id === selectedId.value) || presets.value[0]
})

const displayModels = computed(() => mergePresetAndLiveModels(selectedPreset.value, liveModels.value))

function normalizeUrl(u) {
  return String(u || '').trim().replace(/\/+$/, '').toLowerCase()
}

const sameBaseUrlAsSaved = computed(() => {
  const cur = normalizeUrl(llmForm.value.base_url)
  const saved = normalizeUrl(llm.value?.base_url)
  return Boolean(cur && saved && cur === saved)
})

const keyPlaceholder = computed(() => {
  if (llm.value?.has_key && sameBaseUrlAsSaved.value) {
    return `已配置（${llm.value.api_key_masked}），留空则不修改`
  }
  return selectedPreset.value?.key_placeholder || '粘贴你的访问密钥'
})

async function runDiscover({ force = false, autoUpgradeModel = false } = {}) {
  const p = selectedPreset.value
  const baseUrl = llmForm.value.base_url.trim()
  const key = llmForm.value.api_key.trim()
  if (!baseUrl) return
  if (p?.requires_key !== false && !key && !sameBaseUrlAsSaved.value && !force) return
  discovering.value = true
  try {
    const res = await discoverProviderModels({
      base_url: baseUrl,
      api_key: key || undefined,
      preset_id: p?.id,
      force_refresh: force,
    })
    if (res?.ok && Array.isArray(res.models) && res.models.length > 0) {
      liveModels.value = res.models
      if (p?.id !== 'custom') manualModel.value = false
      if (autoUpgradeModel && res.recommended_model) {
        const exists = res.models.some((m) => m.id === defaultModel.value)
        if (!defaultModel.value || !exists) {
          defaultModel.value = res.recommended_model
        }
      }
      syncHint.value = res.source === 'cache'
        ? `已自动加载最近同步的 ${res.models.length} 个官方模型`
        : `已自动同步官网最新 ${res.models.length} 个可用模型`
    } else if (force && res?.reason) {
      syncHint.value = res.reason
    }
  } finally {
    discovering.value = false
  }
}

watch(
  () => llmForm.value.api_key,
  (val) => {
    clearTimeout(discoverDebounce)
    const trimmed = String(val || '').trim()
    if (selectedPreset.value?.requires_key !== false && trimmed.length >= 12) {
      discoverDebounce = setTimeout(() => {
        runDiscover({ autoUpgradeModel: true })
      }, 600)
    }
  },
)

function badgeToneClass(tone) {
  if (tone === 'green') return 'emerald'
  if (tone === 'amber') return 'gold'
  if (tone === 'blue') return 'blue'
  if (tone === 'red') return 'rose'
  return ''
}

function openAiHelper() {
  window.dispatchEvent(new CustomEvent('qxc:open-ai-helper', { detail: { tab: 'llm' } }))
}

function openOnboarding() {
  window.dispatchEvent(new CustomEvent('qxc:open-llm-onboarding'))
}

function selectPreset(presetId) {
  if (app.readonly) return
  const p = presets.value.find((item) => item.id === presetId) || presets.value[0]
  if (!p) return
  selectedId.value = p.id
  liveModels.value = []
  const merged = mergePresetAndLiveModels(p)
  manualModel.value = p.id === 'custom' || !merged.length
  llmForm.value.base_url = p.base_url || ''
  defaultModel.value = (p.cached_models?.[0]?.id) || p.default_model || (merged[0]?.id || '')
  llmForm.value.web_search_enabled = !!p.default_web_search
  llmForm.value.extra_body = formatExtraBody(p.default_extra_body ?? {})
  if (p.requires_key === false) {
    llmForm.value.api_key = p.id || 'local'
  } else if (llmForm.value.api_key === 'ollama' || llmForm.value.api_key === 'local') {
    llmForm.value.api_key = ''
  }
  llmMsg.value = ''
  llmErrorDetail.value = null
  syncHint.value = p.cached_models?.length ? `已自动加载最近同步的 ${p.cached_models.length} 个官方模型` : ''
  if (p.requires_key === false || sameBaseUrlAsSaved.value || llmForm.value.api_key.trim().length >= 12) {
    runDiscover({ autoUpgradeModel: true })
  }
}

function matchPresetId(baseUrl, defaultPresetId) {
  const target = normalizeUrl(baseUrl)
  if (!target) return defaultPresetId || 'deepseek'
  const hit = presets.value.find((p) => p.id !== 'custom' && normalizeUrl(p.base_url) === target)
  return hit ? hit.id : 'custom'
}

function applyLlmToForm(data) {
  llmForm.value = {
    base_url: data?.base_url || '',
    api_key: '',
    web_search_enabled: !!data?.web_search_enabled,
    extra_body: formatExtraBody(data?.extra_body),
    max_tokens: data?.max_tokens ?? 16384,
  }
}

function toggleLlmWebSearch() {
  if (app.readonly) return
  llmForm.value.web_search_enabled = !llmForm.value.web_search_enabled
}

async function loadLlmAndWorkbench() {
  try {
    const [presetRes, llmData, wbData] = await Promise.all([
      fetchLlmPresets(),
      api.get('/api/settings/llm'),
      api.get('/api/settings/workbench'),
    ])
    presets.value = presetRes.presets
    llm.value = llmData || {}

    const matched = matchPresetId(llm.value.base_url, presetRes.default_preset_id)
    selectedId.value = matched
    const p = presets.value.find((item) => item.id === matched) || presets.value[0]

    const savedModel = wbData?.default_model || llm.value?.model_main || ''
    if (llm.value.base_url) {
      applyLlmToForm(llm.value)
      defaultModel.value = savedModel || p?.default_model || ''
    } else if (p) {
      selectPreset(p.id)
      if (savedModel) defaultModel.value = savedModel
    }

    const merged = mergePresetAndLiveModels(p)
    const inList = merged.some((m) => m.id === defaultModel.value)
    manualModel.value = p?.id === 'custom' || !merged.length || (Boolean(defaultModel.value) && !inList)
    syncHint.value = p?.cached_models?.length ? `已自动加载最近同步的 ${p.cached_models.length} 个官方模型` : ''
    if (p?.requires_key === false || sameBaseUrlAsSaved.value) {
      runDiscover()
    }
    llmErrorDetail.value = null
  } catch (e) {
    llmErrorDetail.value = e?.type ? e : { msg: e?.msg || '模型配置读取失败' }
  }
}

async function saveLlm() {
  if (app.readonly) return
  llmSaving.value = true
  llmMsg.value = ''
  llmErrorDetail.value = null
  try {
    const extra = parseExtraBody(llmForm.value.extra_body)
    if (!extra.ok) throw new Error(extra.error)

    await api.put('/api/settings/workbench', {
      settings: { default_model: defaultModel.value },
    })

    let apiKey = llmForm.value.api_key.trim()
    if (selectedPreset.value?.requires_key === false && !apiKey) {
      apiKey = selectedPreset.value.id || 'local'
    }

    const body = {
      base_url: llmForm.value.base_url,
      web_search_enabled: !!llmForm.value.web_search_enabled,
      extra_body: extra.value,
      max_tokens: Number(llmForm.value.max_tokens) || 16384,
    }
    if (apiKey) body.api_key = apiKey

    llm.value = await api.put('/api/settings/llm', body)
    applyLlmToForm(llm.value)
    llmOk.value = true
    llmSaved.value = true
    clearTimeout(llmTimer)
    llmTimer = setTimeout(() => (llmSaved.value = false), 2500)
    await app.refreshMetrics?.()
    window.dispatchEvent(new CustomEvent('qxc:privacy-changed'))
  } catch (e) {
    llmOk.value = false
    llmMsg.value = e?.msg || e?.message || '保存失败'
    llmErrorDetail.value = e?.type ? e : null
  } finally {
    llmSaving.value = false
  }
}

async function testLlm() {
  if (app.readonly) return
  llmTesting.value = true
  llmMsg.value = ''
  llmErrorDetail.value = null
  try {
    const body = {}
    if (llmForm.value.base_url) body.base_url = llmForm.value.base_url
    let apiKey = llmForm.value.api_key.trim()
    if (selectedPreset.value?.requires_key === false && !apiKey) {
      apiKey = selectedPreset.value.id || 'local'
      llmForm.value.api_key = apiKey
    }
    if (apiKey) body.api_key = apiKey
    const d = await api.post('/api/settings/llm/test', body)
    llmOk.value = !!d.ok
    const sample = (d.models || []).slice(0, 4).join('、')
    llmMsg.value = d.ok
      ? `连通正常：可用模型 ${d.model_count} 个${sample ? `（${sample}${d.model_count > 4 ? '…' : ''}）` : ''}`
      : `不可用：${d.error || '网关未返回原因'}`
    if (d.ok) {
      await runDiscover({ force: true })
    }
  } catch (e) {
    llmOk.value = false
    llmMsg.value = e?.msg || '测试请求失败'
    llmErrorDetail.value = e?.type ? e : null
  } finally {
    llmTesting.value = false
  }
}

// ---- 记忆 ----
const memory = ref({ index: '', files: [] })
const memoryErrorDetail = ref(null)

async function loadMemory() {
  try {
    const data = await api.get('/api/settings/memory')
    memory.value = { index: data?.index || '', files: Array.isArray(data?.files) ? data.files : [] }
    memoryErrorDetail.value = null
  } catch (e) {
    memory.value = { index: '', files: [] }
    memoryErrorDetail.value = e?.type ? e : { msg: e?.msg || '记忆文件读取失败' }
  }
}

async function clearMemory(name) {
  if (app.readonly || !window.confirm(`清除记忆文件「${name}」？此操作不可恢复`)) return
  try {
    const data = await api.del(`/api/settings/memory/${encodeURIComponent(name)}`)
    memory.value = { index: data?.index || '', files: Array.isArray(data?.files) ? data.files : [] }
  } catch (e) {
    memoryErrorDetail.value = e?.type ? e : { msg: e?.msg || '记忆清除失败' }
  }
}

// ---- 壁纸 ----
const wallpaperUrl = ref('')
const wpError = ref('')
const wpErrorDetail = ref(null)

async function refreshWallpaper() {
  try {
    const r = await api.raw(`/api/settings/wallpaper?probe=${Date.now()}`)
    wallpaperUrl.value = r.ok ? apiUrl(`/api/settings/wallpaper?t=${Date.now()}`) : ''
  } catch {
    wallpaperUrl.value = ''
  }
}

async function uploadWallpaper(e) {
  const file = e.target.files?.[0]
  e.target.value = ''
  if (!file || app.readonly) return
  wpError.value = ''
  wpErrorDetail.value = null
  try {
    const fd = new FormData()
    fd.append('file', file)
    await api.upload('/api/settings/wallpaper', fd)
    await applyWallpaper()
    await refreshWallpaper()
  } catch (err) {
    wpError.value = err?.msg || '壁纸上传失败'
    wpErrorDetail.value = err?.type ? err : null
  }
}

async function clearWallpaper() {
  if (app.readonly) return
  wpError.value = ''
  wpErrorDetail.value = null
  try {
    await api.del('/api/settings/wallpaper')
    wallpaperUrl.value = ''
    await applyWallpaper()
  } catch (err) {
    wpError.value = err?.msg || '壁纸清除失败'
    wpErrorDetail.value = err?.type ? err : null
  }
}

function fmtDate(ts) {
  if (!ts) return '暂无'
  return new Date(ts * 1000).toLocaleDateString('zh-CN')
}

async function loadAll() {
  await Promise.all([loadLlmAndWorkbench(), loadMemory(), refreshWallpaper()])
}

onMounted(() => {
  loadAll()
})

onUnmounted(() => {
  clearTimeout(llmTimer)
  clearTimeout(discoverDebounce)
})
</script>

<style scoped>
.lg-wrap {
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
.card-sub.indent {
  padding-left: 74px;
}

/* 厂商预设网格 */
.preset-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(215px, 1fr));
  gap: 10px;
}
.preset-card {
  text-align: left;
  padding: 12px 14px;
  border-radius: var(--r-lg);
  border: 1px solid var(--hairline);
  background: var(--surface-tint);
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: all var(--qxc-motion);
}
.preset-card:hover:not(:disabled) {
  border-color: var(--pitch-500);
  background: var(--surface);
  box-shadow: 0 4px 12px rgba(5, 150, 105, 0.08);
}
.preset-card.active {
  border-color: var(--pitch-600);
  background: var(--pitch-50);
  box-shadow: 0 0 0 1px var(--pitch-600);
}
.pc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.pc-name {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}
.pc-desc {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.5;
}

/* 领 Key 指引 */
.guide-box {
  padding: 12px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
}
.guide-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
  color: var(--ink-1);
  margin-bottom: 6px;
}
.key-link-btn {
  display: inline-flex;
  align-items: center;
  height: 25px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.25);
  color: var(--pitch-700);
  font-size: 12px;
  font-weight: 700;
  text-decoration: none;
}
.key-link-btn:hover {
  background: var(--pitch-600);
  color: #ffffff;
  text-decoration: none;
}
.key-steps {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--ink-2);
}

.form-rows {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.set-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.set-row label {
  font-size: 13px;
  font-weight: 600;
  min-width: 68px;
  color: var(--ink-2);
  flex-shrink: 0;
}
.set-row .grow {
  flex: 1;
  min-width: 220px;
  max-width: 460px;
}
.small-num {
  width: 130px;
}
.row-hint {
  font-size: 12px;
  color: var(--ink-3);
}
.row-hint code {
  background: var(--surface-2);
  padding: 1px 6px;
  border-radius: 5px;
}
.sync-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 28px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 12px;
  font-weight: 600;
  transition: all var(--qxc-motion);
}
.sync-btn:hover:not(:disabled) {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
}
.sync-hint {
  color: var(--pitch-700);
  padding-left: 78px;
}
.spin {
  animation: qxc-spin 0.9s linear infinite;
}
@keyframes qxc-spin {
  to {
    transform: rotate(360deg);
  }
}
.mode-toggle {
  border: none;
  background: transparent;
  color: var(--pitch-700);
  font-size: 12.5px;
  font-weight: 600;
  padding: 0 4px;
}
.mode-toggle:hover {
  text-decoration: underline;
}
.set-row.align-top {
  align-items: flex-start;
}
.set-row.align-top label {
  padding-top: 8px;
}
.json-input {
  flex: 1;
  min-width: 240px;
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.55;
  resize: vertical;
}

.adv-details {
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  padding: 10px 14px;
}
.adv-details summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink-2);
  user-select: none;
}
.adv-inner {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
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

.ops-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 4px;
}
.ok-inline {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  color: var(--pitch-700);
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

.m-name {
  color: var(--ink-1);
}
.mem-right {
  display: inline-flex;
  align-items: center;
  gap: 12px;
}
.m-meta {
  font-size: 12px;
  color: var(--ink-3);
}
.hint {
  margin: 0;
  font-size: 13px;
  color: var(--ink-3);
}

.wp-row {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  flex-wrap: wrap;
}
.wp-preview {
  width: 240px;
  height: 132px;
  border-radius: var(--r-lg);
  overflow: hidden;
  border: 1px solid var(--hairline);
  background-color: var(--canvas);
  background-image:
    radial-gradient(ellipse 80% 90px at 18% 0%, rgba(16, 185, 129, 0.14) 0%, rgba(16, 185, 129, 0) 72%),
    radial-gradient(ellipse 70% 80px at 88% 10%, rgba(245, 158, 11, 0.08) 0%, rgba(245, 158, 11, 0) 68%);
  display: flex;
  align-items: center;
  justify-content: center;
}
.wp-preview img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.wp-default-canvas {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 12px;
  text-align: center;
  font-size: 12px;
  color: var(--ink-2);
}
.wp-ops {
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-start;
}
.wp-ops .qxc-btn.disabled {
  opacity: 0.5;
  pointer-events: none;
}

@media (max-width: 720px) {
  .card-sub.indent,
  .sync-hint {
    padding-left: 0;
  }
}
</style>
