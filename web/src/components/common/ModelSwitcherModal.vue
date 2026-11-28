<!--
  全局大模型快速切换与网关配置弹窗（ModelSwitcherModal.vue · V5 绿茵精工版）

  所属模块：web/src/components/common。
  职责：
  1. 动态拉取 /api/settings/llm/presets（含静态兜底），提供厂商卡片一键联动 base_url、默认模型与兼容参数；
  2. 提供简洁主流程（选厂商卡片 → 领 Key 指引 → 粘贴密钥 → 选模型 → 测试并保存），
     并将输出上限与联网参数折叠至「高级参数」；
  3. 提供「不会配？交给 AI 指导」与「新手向导」入口，保存后同步刷新顶栏引擎状态。
-->
<template>
  <Teleport to="body">
    <div v-if="app.showModelSwitcher" class="qxc-modal-mask modal-mask" @click.self="close">
      <div class="qxc-modal-card modal-dialog" role="dialog" aria-modal="true" aria-label="模型与网关配置">
        <!-- 弹窗头 -->
        <header class="modal-head">
          <div class="head-title">
            <QxcIcon name="studio-cpu" size="19" mount="porcelain" />
            <div>
              <h3>大模型配置与切换</h3>
              <p class="head-sub">选择厂商后自动匹配网关地址与推荐模型，密钥仅保存在本机</p>
            </div>
          </div>
          <div class="head-actions">
            <button type="button" class="qxc-btn qxc-btn-sm" @click="openOnboarding">
              新手向导
            </button>
            <button type="button" class="qxc-btn qxc-btn-sm qxc-btn-gold" @click="openAiHelper">
              <QxcIcon name="insight-spark" size="13" />
              <span>不会配？交给 AI 指导</span>
            </button>
            <button class="close-btn" type="button" aria-label="关闭" @click="close">
              <QxcIcon name="studio-close" size="16" />
            </button>
          </div>
        </header>

        <!-- 主内容区 -->
        <div class="modal-body">
          <!-- 1. 选择厂商卡片 -->
          <section class="sec-block">
            <div class="sec-title">
              <span>1. 选择大模型厂商</span>
              <span v-if="currentModel" class="qxc-pill emerald">当前模型：{{ currentModel }}</span>
            </div>
            <div class="preset-grid">
              <button
                v-for="p in presets"
                :key="p.id"
                type="button"
                class="preset-card"
                :class="{ active: selectedId === p.id }"
                @click="selectPreset(p.id)"
              >
                <div class="pc-top">
                  <span class="pc-name">{{ p.name }}</span>
                  <span v-if="p.badge" class="qxc-pill" :class="badgeToneClass(p)">{{ p.badge }}</span>
                </div>
                <p class="pc-desc">{{ p.tagline }}</p>
              </button>
            </div>
          </section>

          <!-- 2. 领 Key 指引 -->
          <section class="sec-block guide-box">
            <div class="sec-title">
              <span>2. 获取访问密钥指引</span>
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
          </section>

          <!-- 3. 粘贴密钥与选择模型 -->
          <section class="sec-block form-grid">
            <div v-if="selectedPreset.id === 'custom'" class="form-item">
              <label for="ms-base-url">网关接口地址</label>
              <input
                id="ms-base-url"
                v-model.trim="form.base_url"
                class="qxc-input"
                placeholder="例如：https://api.deepseek.com/v1"
              />
            </div>

            <div class="form-item">
              <label for="ms-api-key">访问密钥</label>
              <input
                id="ms-api-key"
                v-model.trim="form.api_key"
                type="password"
                autocomplete="new-password"
                class="qxc-input"
                :placeholder="keyInputPlaceholder"
              />
              <p v-if="selectedPreset.requires_key === false" class="field-hint green">
                本地离线模型无需真实密钥，留空即可自动使用本地占位标识。
              </p>
            </div>

            <div class="form-item">
              <div class="label-row">
                <label for="ms-model">推演模型</label>
                <div class="label-actions">
                  <button
                    v-if="selectedPreset.id === 'ollama' || sameBaseUrlAsSaved || form.api_key.trim().length >= 8"
                    type="button"
                    class="sync-btn"
                    :disabled="discovering"
                    title="立即向该网关拉取官方最新可用模型列表"
                    @click="runDiscover({ force: true })"
                  >
                    <QxcIcon name="ui-refresh" size="12" :class="{ spin: discovering }" />
                    <span>{{ discovering ? '同步中…' : '刷新最新模型' }}</span>
                  </button>
                  <div
                    v-if="displayModels.length && selectedPreset.id !== 'custom'"
                    class="qxc-seg-track ms-mode-seg"
                    role="tablist"
                    aria-label="模型选择方式"
                  >
                    <button
                      type="button"
                      class="qxc-seg-btn ms-seg-btn"
                      :class="{ 'is-active': !manualModel }"
                      @click="manualModel = false"
                    >
                      推荐列表
                    </button>
                    <button
                      type="button"
                      class="qxc-seg-btn ms-seg-btn"
                      :class="{ 'is-active': manualModel }"
                      @click="manualModel = true"
                    >
                      手动输入
                    </button>
                  </div>
                </div>
              </div>
              <select
                v-if="!manualModel && displayModels.length && selectedPreset.id !== 'custom'"
                id="ms-model"
                v-model="form.model"
                class="qxc-select"
              >
                <option v-for="m in displayModels" :key="m.id" :value="m.id">
                  {{ m.label }}（{{ m.id }}）
                </option>
              </select>
              <input
                v-else
                id="ms-model"
                v-model.trim="form.model"
                class="qxc-input"
                placeholder="例如：deepseek-flash"
              />
              <p v-if="syncHint" class="field-hint green">{{ syncHint }}</p>
            </div>
          </section>

          <!-- 高级参数（可折叠） -->
          <details class="adv-details">
            <summary>高级参数（一般不用动）</summary>
            <div class="adv-inner">
              <div v-if="selectedPreset.id !== 'custom'" class="form-item">
                <label for="ms-adv-base-url">网关接口地址</label>
                <input
                  id="ms-adv-base-url"
                  v-model.trim="form.base_url"
                  class="qxc-input"
                  placeholder="https://api.deepseek.com/v1"
                />
              </div>

              <div class="form-item">
                <label for="ms-max-tokens">单次输出上限</label>
                <input
                  id="ms-max-tokens"
                  v-model.number="form.max_tokens"
                  type="number"
                  min="1024"
                  max="131072"
                  step="1024"
                  class="qxc-input small-num"
                  placeholder="16384"
                />
              </div>

              <div class="form-item">
                <div class="label-row">
                  <label>联网搜索</label>
                  <button
                    type="button"
                    class="switch"
                    :class="{ on: form.web_search_enabled }"
                    role="switch"
                    :aria-checked="!!form.web_search_enabled"
                    @click="form.web_search_enabled = !form.web_search_enabled"
                  ><i /></button>
                </div>
                <p class="field-hint">
                  开启后生成报告时会把下方的联网参数合并进请求体，用于核实伤停与临场信息。
                </p>
              </div>

              <div class="form-item">
                <label for="ms-extra-body">联网参数（JSON）</label>
                <textarea
                  id="ms-extra-body"
                  v-model="form.extra_body"
                  class="qxc-textarea json-input"
                  rows="3"
                  spellcheck="false"
                ></textarea>
                <p class="field-hint">
                  示例：<code>{{ defaultExtraText }}</code>；留空或 <code>{}</code> 表示不附加参数。
                </p>
              </div>
            </div>
          </details>

          <!-- 操作按钮 -->
          <div class="form-ops">
            <button
              type="button"
              class="qxc-btn"
              :disabled="testing || saving || app.readonly"
              @click="testConnection"
            >
              <QxcIcon v-if="testing" name="ui-refresh" class="spin" size="14" />
              <span>{{ testing ? '正在测试…' : '测试连通性' }}</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-primary qxc-btn-pill"
              :disabled="saving || testing || app.readonly"
              @click="saveConfig"
            >
              <span>{{ saving ? '正在保存…' : '保存并立即生效' }}</span>
            </button>
          </div>

          <!-- 测试/保存反馈 -->
          <div v-if="testResult" class="test-feedback" :class="testResult.ok ? 'ok' : 'err'">
            <div class="fb-title">
              <QxcIcon :name="testResult.ok ? 'result-hit' : 'studio-alert'" size="15" />
              <span>{{ testResult.ok ? '连通性测试通过' : '连通性测试未通过' }}</span>
            </div>
            <div class="fb-detail">{{ testResult.detail }}</div>
            <ErrorNotice v-if="testResult.error" compact :error="testResult.error" title="连通性测试失败" />
          </div>

          <p v-if="statusMsg" class="status-tip" :class="{ err: statusErr }">{{ statusMsg }}</p>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'
import { useAppStore } from '../../stores/app'
import { api } from '../../api/client'
import ErrorNotice from './ErrorNotice.vue'
import { DEFAULT_EXTRA_BODY_TEXT, formatExtraBody, parseExtraBody } from '../../utils/llmExtra'
import {
  FALLBACK_LLM_PRESETS_RESPONSE,
  discoverProviderModels,
  fetchLlmPresets,
  mergePresetAndLiveModels,
} from './LlmOnboardingModal.vue'

const emit = defineEmits(['model-changed'])

const app = useAppStore()
const presets = ref(FALLBACK_LLM_PRESETS_RESPONSE.presets)
const selectedId = ref(FALLBACK_LLM_PRESETS_RESPONSE.default_preset_id)
const manualModel = ref(false)

const llmMeta = ref({ has_key: false, api_key_masked: '', base_url: '' })
const currentModel = ref('')

const form = ref({
  base_url: '',
  api_key: '',
  model: '',
  max_tokens: 16384,
  web_search_enabled: false,
  extra_body: DEFAULT_EXTRA_BODY_TEXT,
})

const defaultExtraText = DEFAULT_EXTRA_BODY_TEXT.replace(/\s*\n\s*/g, '')
const testing = ref(false)
const testResult = ref(null)
const saving = ref(false)
const statusMsg = ref('')
const statusErr = ref(false)
const discovering = ref(false)
const syncHint = ref('')
const liveModels = ref([])
let discoverDebounce = 0

const selectedPreset = computed(() => {
  return presets.value.find((p) => p.id === selectedId.value) || presets.value[0]
})

const displayModels = computed(() => mergePresetAndLiveModels(selectedPreset.value, liveModels.value))

const sameBaseUrlAsSaved = computed(() => {
  const cur = normalizeUrl(form.value.base_url)
  const saved = normalizeUrl(llmMeta.value.base_url)
  return Boolean(cur && saved && cur === saved)
})

const keyInputPlaceholder = computed(() => {
  if (llmMeta.value.has_key && sameBaseUrlAsSaved.value) {
    return `已配置（${llmMeta.value.api_key_masked || '****'}），留空则保持不变`
  }
  return selectedPreset.value?.key_placeholder || '粘贴你的访问密钥'
})

async function runDiscover({ force = false, autoUpgradeModel = false } = {}) {
  const p = selectedPreset.value
  const baseUrl = form.value.base_url.trim()
  const key = form.value.api_key.trim()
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
        const exists = res.models.some((m) => m.id === form.value.model)
        if (!form.value.model || !exists) {
          form.value.model = res.recommended_model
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

function normalizeUrl(u) {
  return String(u || '').trim().replace(/\/+$/, '').toLowerCase()
}

/** DeepSeek 推荐默认标签使用香槟金徽章，其余按语义映射 */
function badgeToneClass(preset) {
  if (preset?.id === 'deepseek' || preset?.badge === '推荐默认') return 'gold'
  const tone = preset?.badge_tone
  if (tone === 'green') return 'emerald'
  if (tone === 'amber') return 'gold'
  if (tone === 'blue') return 'blue'
  if (tone === 'red') return 'rose'
  return ''
}

function close() {
  app.closeModelSwitcher()
  statusMsg.value = ''
  testResult.value = null
}

function openAiHelper() {
  window.dispatchEvent(new CustomEvent('qxc:open-ai-helper', { detail: { tab: 'llm' } }))
}

function openOnboarding() {
  window.dispatchEvent(new CustomEvent('qxc:open-llm-onboarding'))
}

function selectPreset(presetId) {
  const p = presets.value.find((item) => item.id === presetId) || presets.value[0]
  if (!p) return
  selectedId.value = p.id
  liveModels.value = []
  const merged = mergePresetAndLiveModels(p)
  manualModel.value = p.id === 'custom' || !merged.length
  form.value.base_url = p.base_url || ''
  form.value.model = (p.cached_models?.[0]?.id) || p.default_model || (merged[0]?.id || '')
  form.value.web_search_enabled = !!p.default_web_search
  form.value.extra_body = formatExtraBody(p.default_extra_body ?? {})
  if (p.requires_key === false) {
    form.value.api_key = p.id || 'local'
  } else if (form.value.api_key === 'ollama' || form.value.api_key === 'local') {
    form.value.api_key = ''
  }
  testResult.value = null
  statusMsg.value = ''
  syncHint.value = p.cached_models?.length ? `已自动加载最近同步的 ${p.cached_models.length} 个官方模型` : ''
  if (p.requires_key === false || sameBaseUrlAsSaved.value || form.value.api_key.trim().length >= 12) {
    runDiscover({ autoUpgradeModel: true })
  }
}

function matchPresetId(baseUrl, defaultPresetId) {
  const target = normalizeUrl(baseUrl)
  if (!target) return defaultPresetId || 'deepseek'
  const hit = presets.value.find((p) => p.id !== 'custom' && normalizeUrl(p.base_url) === target)
  return hit ? hit.id : 'custom'
}

async function testConnection() {
  if (app.readonly) return
  testing.value = true
  testResult.value = null
  statusMsg.value = ''
  try {
    let apiKey = form.value.api_key.trim()
    if (selectedPreset.value?.requires_key === false && !apiKey) {
      apiKey = selectedPreset.value.id || 'local'
      form.value.api_key = apiKey
    }
    const data = await api.post('/api/settings/llm/test', {
      base_url: form.value.base_url.trim() || undefined,
      api_key: apiKey || undefined,
    })
    const sample = (data?.models || []).slice(0, 4).join('、')
    testResult.value = {
      ok: Boolean(data?.ok),
      detail: data?.ok
        ? `网关通信正常${data?.model_count ? `，可用模型 ${data.model_count} 个${sample ? `（${sample}${data.model_count > 4 ? '…' : ''}）` : ''}` : ''}`
        : (data?.error || data?.detail || '通信失败'),
      error: null,
    }
    if (data?.ok) {
      await runDiscover({ force: true })
    }
  } catch (e) {
    testResult.value = {
      ok: false,
      detail: `请求失败：${e?.msg || '请求未完成'}`,
      error: e?.type ? e : null,
    }
  } finally {
    testing.value = false
  }
}

async function saveConfig() {
  if (app.readonly) return
  saving.value = true
  statusMsg.value = ''
  statusErr.value = false
  try {
    const extra = parseExtraBody(form.value.extra_body)
    if (!extra.ok) throw new Error(extra.error)

    let apiKey = form.value.api_key.trim()
    if (selectedPreset.value?.requires_key === false && !apiKey) {
      apiKey = selectedPreset.value.id || 'local'
    }

    const body = {
      base_url: form.value.base_url.trim() || undefined,
      web_search_enabled: !!form.value.web_search_enabled,
      extra_body: extra.value,
      max_tokens: Number(form.value.max_tokens) || 16384,
    }
    if (apiKey) body.api_key = apiKey

    await api.put('/api/settings/llm', body)

    const modelToSet = form.value.model.trim()
    if (modelToSet) {
      await api.put('/api/settings/workbench', { settings: { default_model: modelToSet } })
      currentModel.value = modelToSet
      emit('model-changed', modelToSet)
    } else {
      emit('model-changed', '')
    }

    statusMsg.value = '✓ 配置已保存并立即生效！'
    setTimeout(() => {
      if (app.showModelSwitcher) close()
    }, 1000)
  } catch (e) {
    statusErr.value = true
    statusMsg.value = `保存失败：${e?.msg || e?.message || '请求未完成'}`
  } finally {
    saving.value = false
  }
}

async function loadCurrent() {
  const [presetRes, wb, llm] = await Promise.all([
    fetchLlmPresets(),
    api.get('/api/settings/workbench').catch(() => null),
    api.get('/api/settings/llm').catch(() => null),
  ])
  presets.value = presetRes.presets
  llmMeta.value = {
    has_key: !!llm?.has_key,
    api_key_masked: llm?.api_key_masked || '',
    base_url: llm?.base_url || '',
  }

  const matched = matchPresetId(llm?.base_url, presetRes.default_preset_id)
  selectedId.value = matched
  const p = presets.value.find((item) => item.id === matched) || presets.value[0]

  const savedModel = wb?.default_model || llm?.model_main || ''
  currentModel.value = savedModel

  if (llm?.base_url) {
    form.value.base_url = llm.base_url
    form.value.model = savedModel || p?.default_model || ''
    form.value.web_search_enabled = !!llm?.web_search_enabled
    form.value.extra_body = formatExtraBody(llm?.extra_body ?? p?.default_extra_body ?? {})
    form.value.max_tokens = llm?.max_tokens ?? 16384
    form.value.api_key = ''
  } else if (p) {
    selectPreset(p.id)
    if (savedModel) form.value.model = savedModel
  }

  const merged = mergePresetAndLiveModels(p)
  const inPresetList = merged.some((m) => m.id === form.value.model)
  manualModel.value = p?.id === 'custom' || !merged.length || (Boolean(form.value.model) && !inPresetList)
  syncHint.value = p?.cached_models?.length ? `已自动加载最近同步的 ${p.cached_models.length} 个官方模型` : ''
  if (p?.requires_key === false || sameBaseUrlAsSaved.value) {
    runDiscover()
  }
}

watch(
  () => form.value.api_key,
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

onBeforeUnmount(() => {
  clearTimeout(discoverDebounce)
})

watch(
  () => app.showModelSwitcher,
  (open) => {
    if (open) {
      statusMsg.value = ''
      testResult.value = null
      loadCurrent()
    }
  },
)
</script>

<style scoped>
.modal-mask {
  z-index: 9999;
}

.modal-dialog {
  max-width: 740px;
  max-height: 90vh;
  animation: modal-up 0.2s cubic-bezier(0.22, 1, 0.36, 1);
}

@keyframes modal-up {
  from {
    opacity: 0;
    transform: translateY(12px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

.modal-head {
  padding: 16px 22px;
  border-bottom: 1px solid var(--hairline);
  background: linear-gradient(135deg, var(--pitch-50) 0%, var(--surface) 66%);
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-shrink: 0;
}

.head-title {
  display: flex;
  align-items: flex-start;
  gap: 11px;
}

.head-title h3 {
  margin: 0 0 2px;
  font-size: 16.5px;
  font-weight: 800;
  color: var(--ink-1);
  letter-spacing: -0.015em;
}

.head-sub {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  flex-wrap: wrap;
}

.close-btn {
  border: none;
  background: transparent;
  color: var(--ink-3);
  width: 30px;
  height: 30px;
  border-radius: var(--r-pill);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: all var(--qxc-motion);
}

.close-btn:hover {
  background: rgba(11, 22, 35, 0.06);
}

.modal-body {
  padding: 18px 22px 22px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 15px;
}

.sec-block {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.sec-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.preset-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 9px;
}

@media (max-width: 600px) {
  .preset-grid {
    grid-template-columns: 1fr;
  }
}

.preset-card {
  text-align: left;
  padding: 11px 13px;
  border-radius: var(--r-lg);
  border: 1px solid var(--hairline);
  background: var(--surface-tint);
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: all var(--qxc-motion);
}

.preset-card:hover {
  border-color: rgba(5, 150, 105, 0.4);
  background: var(--surface);
  box-shadow: 0 4px 12px rgba(11, 22, 35, 0.05);
}

.preset-card.active {
  border-color: var(--pitch-600);
  background: var(--pitch-50);
  box-shadow: 0 0 0 1px var(--pitch-500), 0 4px 12px rgba(5, 150, 105, 0.08);
}

.pc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.pc-name {
  font-size: 13px;
  font-weight: 800;
  color: var(--ink-1);
}

.pc-desc {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.48;
}

.guide-box {
  padding: 11px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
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
  font-size: 11.5px;
  font-weight: 700;
  text-decoration: none;
  transition: all var(--qxc-motion);
}

.key-link-btn:hover {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
  text-decoration: none;
}

.key-steps {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.65;
  color: var(--ink-2);
}

.form-grid {
  gap: 11px;
}

.form-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.form-item label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-1);
}

.form-item .qxc-input,
.form-item .qxc-select,
.form-item .qxc-textarea {
  width: 100%;
}

.small-num {
  max-width: 150px;
}

.label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.label-actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.sync-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  border-radius: var(--r-pill);
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 11.5px;
  font-weight: 600;
  transition: all var(--qxc-motion);
}

.sync-btn:hover:not(:disabled) {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
}

.ms-mode-seg {
  padding: 3px;
}

.ms-seg-btn {
  height: 24px;
  padding: 0 10px;
  font-size: 11.5px;
}

.field-hint {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.52;
  color: var(--ink-3);
}

.field-hint.green {
  color: var(--pitch-700);
}

.field-hint code {
  background: var(--surface-2);
  padding: 1px 6px;
  border-radius: 5px;
}

.adv-details {
  border: 1px solid var(--hairline);
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  padding: 10px 14px;
}

.adv-details summary {
  cursor: pointer;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-2);
  user-select: none;
}

.adv-inner {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.switch {
  width: 42px;
  height: 23px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface-2);
  position: relative;
  flex-shrink: 0;
  transition: background var(--qxc-motion), border-color var(--qxc-motion);
}

.switch i {
  position: absolute;
  top: 2.5px;
  left: 2.5px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  box-shadow: 0 1px 3px rgba(11, 22, 35, 0.2);
  transition: left var(--qxc-motion);
}

.switch.on {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
}

.switch.on i {
  left: 21px;
}

.json-input {
  min-height: 78px;
  resize: vertical;
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.55;
}

.form-ops {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
}

.test-feedback {
  padding: 11px 14px;
  border-radius: var(--r-lg);
  font-size: 12.5px;
}

.test-feedback.ok {
  background: var(--pitch-50);
  color: var(--pitch-700);
  border: 1px solid rgba(5, 150, 105, 0.25);
}

.test-feedback.err {
  background: var(--rose-50);
  color: var(--rose-600);
  border: 1px solid rgba(225, 29, 72, 0.22);
}

.fb-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-weight: 700;
  margin-bottom: 3px;
}

.fb-detail {
  font-size: 12px;
  opacity: 0.94;
}

.status-tip {
  margin: 0;
  font-size: 13px;
  color: var(--pitch-700);
  text-align: center;
  font-weight: 700;
}

.status-tip.err {
  color: var(--rose-600);
}

.spin {
  animation: qxc-spin 1s linear infinite;
}

@keyframes qxc-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
