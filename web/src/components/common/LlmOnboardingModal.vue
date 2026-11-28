<!--
  纯小白 3 步大模型配置引导弹窗（LlmOnboardingModal.vue · V5 绿茵精工版）

  所属模块：web/src/components/common。
  职责：
  1. 向首次使用或未配置大模型的用户解释为什么本地应用需要自备 API Key；
  2. 提供 6 家预设厂商 + 自定义网关的 3 步引导（选厂商 → 看领 Key 步骤并打开官网 → 粘贴 Key 选模型并测试启用）；
  3. 导出 FALLBACK_LLM_PRESETS_RESPONSE 与 fetchLlmPresets 供 ModelSwitcherModal / LlmGatewayCard 复用。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="qxc-modal-mask ob-mask" @click.self="emit('close')">
      <div class="qxc-modal-card ob-dialog" role="dialog" aria-modal="true" aria-label="大模型接入向导">
        <!-- 弹窗头 -->
        <header class="ob-head">
          <div class="ob-head-title">
            <QxcIcon name="studio-cpu" size="20" mount="porcelain" />
            <div>
              <h3>3 步接好 AI 大脑，开始足球推演</h3>
              <p class="ob-head-sub">配置只保存在你的电脑本机，不经过任何第三方中转</p>
            </div>
          </div>
          <button class="ob-close" type="button" aria-label="关闭" @click="emit('close')">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </header>

        <div class="ob-body">
          <!-- 顶部大白话科普卡 -->
          <div class="why-card">
            <div class="why-title">
              <QxcIcon name="insight-spark" size="15" mount="tinted" tone="gold" />
              <b>为什么这里必须配置大模型？</b>
            </div>
            <p class="why-text">
              豆包 / DeepSeek App 是官方连好大脑；球小策 Studio 运行在你自己电脑上、数据不传第三方服务器，所以需要给它接一个你自己的 AI 大脑密钥（API Key）。
            </p>
          </div>

          <!-- 第 1 步 · 选择厂商 -->
          <section class="step-sec">
            <div class="step-hd">
              <span class="step-num">1</span>
              <h4>第 1 步 · 选择大模型厂商</h4>
              <span class="step-tip">拿不准就选第 1 个 DeepSeek 或第 2 个智谱免费体验</span>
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

          <!-- 第 2 步 · 30 秒拿到密钥 -->
          <section class="step-sec">
            <div class="step-hd">
              <span class="step-num">2</span>
              <h4>第 2 步 · 30 秒拿到密钥</h4>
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
              <li v-for="(step, idx) in selectedPreset.key_steps" :key="idx">
                {{ step }}
              </li>
            </ol>
          </section>

          <!-- 第 3 步 · 粘贴密钥并启用 -->
          <section class="step-sec">
            <div class="step-hd">
              <span class="step-num">3</span>
              <h4>第 3 步 · 粘贴密钥并启用</h4>
            </div>

            <div class="step-form">
              <div v-if="selectedPreset.id === 'custom'" class="f-row">
                <label for="ob-base-url">网关接口地址</label>
                <input
                  id="ob-base-url"
                  v-model.trim="form.base_url"
                  class="qxc-input"
                  placeholder="例如：https://api.deepseek.com/v1"
                />
              </div>

              <div class="f-row">
                <label for="ob-api-key">访问密钥</label>
                <input
                  id="ob-api-key"
                  v-model.trim="form.api_key"
                  type="password"
                  autocomplete="new-password"
                  class="qxc-input"
                  :placeholder="selectedPreset.key_placeholder || '粘贴你的访问密钥'"
                />
                <p v-if="selectedPreset.requires_key === false" class="f-hint green">
                  当前本地模型无需真实密钥，默认自动填充本地标识，直接测试启用即可。
                </p>
              </div>

              <div class="f-row">
                <div class="f-label-bar">
                  <label for="ob-model">推演模型</label>
                  <div class="f-label-actions">
                    <button
                      v-if="selectedPreset.id === 'ollama' || form.api_key.trim().length >= 8"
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
                      class="qxc-seg-track ob-mode-seg"
                      role="tablist"
                      aria-label="模型选择方式"
                    >
                      <button
                        type="button"
                        class="qxc-seg-btn ob-seg-btn"
                        :class="{ 'is-active': !manualModel }"
                        @click="manualModel = false"
                      >
                        推荐列表
                      </button>
                      <button
                        type="button"
                        class="qxc-seg-btn ob-seg-btn"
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
                  id="ob-model"
                  v-model="form.model"
                  class="qxc-select"
                >
                  <option v-for="m in displayModels" :key="m.id" :value="m.id">
                    {{ m.label }}（{{ m.id }}）
                  </option>
                </select>
                <input
                  v-else
                  id="ob-model"
                  v-model.trim="form.model"
                  class="qxc-input"
                  placeholder="输入模型标识，例如 deepseek-flash"
                />
                <p v-if="syncHint" class="f-hint green">{{ syncHint }}</p>
              </div>
            </div>

            <!-- 测试并启用结果 -->
            <div v-if="successMsg" class="ob-ok">
              <QxcIcon name="result-hit" size="16" />
              <span>{{ successMsg }}</span>
            </div>

            <div v-if="failState" class="ob-fail">
              <ErrorNotice
                v-if="failState.error"
                compact
                :error="failState.error"
                title="连通性测试或保存未通过"
              />
              <p v-else class="fail-plain">{{ failState.message }}</p>
              <div class="fail-tips">
                <b>常见排查方向：</b>
                <ul>
                  <li>检查 API Key 是否完整复制（前后不要多出空格，也不要只复制了前半截）。</li>
                  <li>确认对应平台账号已完成实名/开通接口，且账户有可用额度或免费体验量。</li>
                  <li v-if="selectedPreset.id === 'ollama'">如果选 Ollama 本地模型，请先在本机启动 Ollama 并确认已拉取模型。</li>
                </ul>
                <button type="button" class="qxc-btn qxc-btn-sm qxc-btn-gold" @click="emit('open-ai-helper')">
                  <QxcIcon name="insight-spark" size="13" />
                  <span>还是不会配？点这里交给你的 AI 帮我配</span>
                </button>
              </div>
            </div>
          </section>
        </div>

        <!-- 底部操作栏 -->
        <footer class="ob-foot">
          <button type="button" class="skip-btn" @click="skipForNow">
            先用虚拟演示数据逛逛，稍后再配
          </button>
          <div class="foot-actions">
            <button type="button" class="qxc-btn qxc-btn-ghost" @click="emit('open-ai-helper')">
              <QxcIcon name="insight-spark" size="14" />
              <span>不会配？交给 AI</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-primary qxc-btn-pill"
              :disabled="submitting || app.readonly"
              @click="testAndEnable"
            >
              <QxcIcon v-if="submitting" name="ui-refresh" class="spin" size="14" />
              <span>{{ submitting ? '正在测试并保存…' : '测试连接并启用' }}</span>
            </button>
          </div>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<script>
import { api } from '../../api/client'

/** 离线/异常兜底的大模型厂商预设列表（与 GET /api/settings/llm/presets 契约一致） */
export const FALLBACK_LLM_PRESETS_RESPONSE = {
  default_preset_id: 'deepseek',
  presets: [
    {
      id: 'deepseek',
      name: 'DeepSeek 官方',
      badge: '推荐默认',
      badge_tone: 'green',
      tagline: '知名度高、分析强，充 10 元能分析几百场',
      base_url: 'https://api.deepseek.com/v1',
      default_model: 'deepseek-flash',
      models: [
        { id: 'deepseek-flash', label: 'DeepSeek-V4.1-Flash（日常推荐，快且稳）' },
        { id: 'deepseek-v4-pro', label: 'DeepSeek-V4-Pro（旗舰深度推演）' },
      ],
      requires_key: true,
      key_placeholder: 'sk-...',
      key_url: 'https://platform.deepseek.com/api_keys',
      key_steps: [
        '点击右上角「去官网领 Key ↗」，使用微信或手机号注册登录 DeepSeek 开放平台',
        '进入左侧「API keys」，点「创建 API key」并立即复制保存生成的 sk-... 密钥',
        '账户充值 10 元即可长期使用，粘贴密钥后会自动同步官网最新可用模型',
      ],
      default_web_search: false,
      default_extra_body: {},
    },
    {
      id: 'zhipu',
      name: '智谱开放平台（免费尝鲜）',
      badge: '0 元体验',
      badge_tone: 'blue',
      tagline: '注册即送免费模型额度，零成本先跑通流程',
      base_url: 'https://open.bigmodel.cn/api/paas/v4',
      default_model: 'glm-4.7-flash',
      models: [
        { id: 'glm-4.7-flash', label: 'GLM-4.7-Flash（官方免费体验）' },
        { id: 'glm-5.3-flash', label: 'GLM-5.3-Flash（高速长上下文）' },
        { id: 'glm-5', label: 'GLM-5（最新旗舰智能体）' },
        { id: 'glm-4.7', label: 'GLM-4.7（主力通用模型）' },
      ],
      requires_key: true,
      key_placeholder: '粘贴智谱密钥',
      key_url: 'https://open.bigmodel.cn/usercenter/apikeys',
      key_steps: [
        '点击「去官网领 Key ↗」前往智谱 AI 开放平台并登录账号',
        '在控制台密钥管理页面点击创建密钥并复制',
        '保持默认选中的 glm-4.7-flash 模型即可 0 元免费调用',
      ],
      default_web_search: false,
      default_extra_body: {},
    },
    {
      id: 'siliconflow',
      name: '硅基流动',
      badge: '多模型聚合',
      badge_tone: 'blue',
      tagline: '国内高速聚合平台，一个密钥切换多家最新开源模型',
      base_url: 'https://api.siliconflow.cn/v1',
      default_model: 'deepseek-ai/DeepSeek-V4.1-Flash',
      models: [
        { id: 'deepseek-ai/DeepSeek-V4.1-Flash', label: 'DeepSeek-V4.1-Flash（主力推荐）' },
        { id: 'deepseek-ai/DeepSeek-V4-Pro', label: 'DeepSeek-V4-Pro（旗舰深度推演）' },
        { id: 'Qwen/Qwen3-235B-A22B', label: 'Qwen3-235B（通义开源旗舰）' },
        { id: 'Qwen/Qwen3-32B', label: 'Qwen3-32B（高性价比推理）' },
      ],
      requires_key: true,
      key_placeholder: 'sk-...',
      key_url: 'https://cloud.siliconflow.cn/account/ak',
      key_steps: [
        '打开硅基流动控制台并登录（新用户通常获赠体验余额）',
        '在「API 密钥」页面新建并复制 sk-... 密钥',
        '回到本页粘贴密钥，会自动同步官网最新模型清单',
      ],
      default_web_search: false,
      default_extra_body: {},
    },
    {
      id: 'dashscope',
      name: '通义千问（阿里云百炼）',
      badge: '新客有额',
      badge_tone: 'amber',
      tagline: '阿里云官方兼容通道，国内直连低延迟，主力自动升级',
      base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
      default_model: 'qwen-plus',
      models: [
        { id: 'qwen-plus', label: 'Qwen-Plus（官方滚动主力，自动指向新版）' },
        { id: 'qwen-max', label: 'Qwen-Max（官方滚动旗舰，复杂深度推演）' },
        { id: 'qwen3.8-flash', label: 'Qwen3.8-Flash（极速低成本）' },
      ],
      requires_key: true,
      key_placeholder: 'sk-...',
      key_url: 'https://bailian.console.aliyun.com/?apiKey=1#/api-key',
      key_steps: [
        '使用支付宝或阿里云账号登录阿里云百炼控制台',
        '在密钥管理中创建并复制 sk-... 密钥',
        '首次开通通常赠送免费体验额度，可直接用于测试',
      ],
      default_web_search: false,
      default_extra_body: {},
    },
    {
      id: 'volcengine',
      name: '豆包（火山方舟）',
      badge: '豆包生态',
      badge_tone: 'amber',
      tagline: '字节跳动火山引擎，国内高并发稳定可用',
      base_url: 'https://ark.cn-beijing.volces.com/api/v3',
      default_model: 'doubao-seed-2.1-pro',
      models: [
        { id: 'doubao-seed-2.1-pro', label: 'Doubao-Seed-2.1-Pro（最新旗舰，或填接入点）' },
        { id: 'doubao-seed-2.1-turbo', label: 'Doubao-Seed-2.1-Turbo（高速均衡）' },
        { id: 'doubao-seed-1.6', label: 'Doubao-Seed-1.6（自适应思考）' },
      ],
      requires_key: true,
      key_placeholder: '粘贴方舟访问密钥',
      key_url: 'https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey',
      key_steps: [
        '登录火山引擎方舟控制台，在模型广场开通所需模型服务',
        '进入密钥管理创建并复制访问密钥',
        '如需使用自定义推理接入点，可切到「手动输入」填写接入点标识',
      ],
      default_web_search: false,
      default_extra_body: {},
    },
    {
      id: 'ollama',
      name: '本机 Ollama（完全离线免费）',
      badge: '零费用',
      badge_tone: 'green',
      tagline: '利用本机显卡离线运行，无需密钥、零接口费用',
      base_url: 'http://127.0.0.1:11434/v1',
      default_model: 'qwen3:8b',
      models: [
        { id: 'qwen3:8b', label: 'Qwen3 8B（本机日常推荐）' },
        { id: 'qwen3:32b', label: 'Qwen3 32B（高配显存进阶）' },
        { id: 'deepseek-r1:8b', label: 'DeepSeek-R1 8B（本机推理）' },
      ],
      requires_key: false,
      key_placeholder: '无需真实密钥（留空自动使用本地标识）',
      key_url: 'https://ollama.com/download',
      key_steps: [
        '在本机安装并启动 Ollama（默认监听 11434 端口）',
        '在终端提前拉取模型，例如执行：ollama pull qwen3:8b',
        '无需真实密钥，系统会自动探测本机已拉取的最新模型',
      ],
      default_web_search: false,
      default_extra_body: {},
    },
    {
      id: 'custom',
      name: '自定义兼容网关（高级）',
      badge: '自由接入',
      badge_tone: 'muted',
      tagline: '填入任意开放兼容网关地址（自建代理或企业内网等）',
      base_url: '',
      default_model: '',
      models: [],
      requires_key: true,
      key_placeholder: '粘贴网关提供的访问密钥',
      key_url: '',
      key_steps: [
        '确认你的网关提供方给出的完整接口地址（通常以 /v1 结尾）',
        '准备好网关对应的访问密钥与可用模型标识',
        '在下方手动填入网关地址、密钥和模型标识后点击测试',
      ],
      default_web_search: false,
      default_extra_body: {},
    },
  ],
}

/**
 * 合并预设内置列表与在线/缓存模型清单，按最新可用优先级去重输出。
 * @param {object} preset 单个厂商预设对象
 * @param {Array<object>} liveList 实时探测到的模型列表
 * @returns {Array<{id: string, label: string, source?: string}>}
 */
export function mergePresetAndLiveModels(preset, liveList = []) {
  const out = []
  const seen = new Set()
  const addAll = (arr) => {
    if (!Array.isArray(arr)) return
    for (const item of arr) {
      if (!item || !item.id || seen.has(item.id)) continue
      seen.add(item.id)
      out.push({ id: item.id, label: item.label || item.id, source: item.source || 'builtin' })
    }
  }
  addAll(liveList)
  addAll(preset?.cached_models)
  addAll(preset?.models)
  return out
}

/**
 * 调用后端自动探测厂商官网最新可用模型列表；失败时静默返回 null，不打扰主流程。
 * @param {{base_url?: string, api_key?: string, preset_id?: string, force_refresh?: boolean}} payload
 */
export async function discoverProviderModels(payload = {}) {
  try {
    const data = await api.post('/api/settings/llm/discover-models', payload)
    return data && typeof data === 'object' ? data : null
  } catch {
    return null
  }
}

/**
 * 拉取厂商预设列表；接口不可达或异常时静默回退到本地兜底预设。
 * @returns {Promise<{default_preset_id: string, presets: Array<object>}>}
 */
export async function fetchLlmPresets() {
  try {
    const data = await api.get('/api/settings/llm/presets')
    if (data && Array.isArray(data.presets) && data.presets.length > 0) {
      return {
        default_preset_id: data.default_preset_id || data.presets[0].id || 'deepseek',
        presets: data.presets,
      }
    }
  } catch {
    // 后端未升级或离线时使用静态兜底预设
  }
  return {
    default_preset_id: FALLBACK_LLM_PRESETS_RESPONSE.default_preset_id,
    presets: FALLBACK_LLM_PRESETS_RESPONSE.presets.map((p) => ({
      ...p,
      models: Array.isArray(p.models) ? p.models.map((m) => ({ ...m })) : [],
      key_steps: Array.isArray(p.key_steps) ? [...p.key_steps] : [],
      default_extra_body: p.default_extra_body ? { ...p.default_extra_body } : {},
    })),
  }
}
</script>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import ErrorNotice from './ErrorNotice.vue'

const props = defineProps({
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['close', 'configured', 'open-ai-helper'])

const app = useAppStore()

const presets = ref(FALLBACK_LLM_PRESETS_RESPONSE.presets)
const selectedId = ref(FALLBACK_LLM_PRESETS_RESPONSE.default_preset_id)
const manualModel = ref(false)
const submitting = ref(false)
const discovering = ref(false)
const syncHint = ref('')
const liveModels = ref([])
const successMsg = ref('')
const failState = ref(null)
let discoverDebounce = 0

const form = ref({
  base_url: 'https://api.deepseek.com/v1',
  api_key: '',
  model: 'deepseek-flash',
  web_search_enabled: false,
  extra_body: {},
})

const selectedPreset = computed(() => {
  return presets.value.find((p) => p.id === selectedId.value) || presets.value[0]
})

const displayModels = computed(() => mergePresetAndLiveModels(selectedPreset.value, liveModels.value))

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

async function runDiscover({ force = false } = {}) {
  const p = selectedPreset.value
  const baseUrl = form.value.base_url.trim()
  const key = form.value.api_key.trim()
  if (!baseUrl) return
  if (p?.requires_key !== false && !key && !force) return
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
      const exists = res.models.some((m) => m.id === form.value.model)
      if (!exists && res.recommended_model) {
        form.value.model = res.recommended_model
      }
      syncHint.value = res.source === 'cache'
        ? `已自动加载最近同步的 ${res.models.length} 个官方模型`
        : `已自动同步官网最新 ${res.models.length} 个可用模型`
    } else if (force && res?.reason) {
      syncHint.value = `${res.reason}`
    }
  } finally {
    discovering.value = false
  }
}

function applyPreset(presetId) {
  const p = presets.value.find((item) => item.id === presetId) || presets.value[0]
  if (!p) return
  selectedId.value = p.id
  liveModels.value = []
  const merged = mergePresetAndLiveModels(p)
  manualModel.value = p.id === 'custom' || !merged.length
  form.value.base_url = p.base_url || ''
  form.value.model = (p.cached_models?.[0]?.id) || p.default_model || (merged[0]?.id || '')
  form.value.web_search_enabled = !!p.default_web_search
  form.value.extra_body = p.default_extra_body && typeof p.default_extra_body === 'object' ? { ...p.default_extra_body } : {}
  if (p.requires_key === false) {
    form.value.api_key = p.id || 'ollama'
    syncHint.value = ''
    runDiscover()
  } else {
    if (form.value.api_key === 'ollama' || form.value.api_key === 'local') {
      form.value.api_key = ''
    }
    syncHint.value = p.cached_models?.length ? `已自动加载最近同步的 ${p.cached_models.length} 个官方模型` : ''
    if (form.value.api_key.trim().length >= 12) {
      runDiscover()
    }
  }
  successMsg.value = ''
  failState.value = null
}

watch(
  () => form.value.api_key,
  (val) => {
    clearTimeout(discoverDebounce)
    const trimmed = String(val || '').trim()
    if (selectedPreset.value?.requires_key !== false && trimmed.length >= 12) {
      discoverDebounce = setTimeout(() => {
        runDiscover()
      }, 600)
    }
  },
)

function selectPreset(presetId) {
  applyPreset(presetId)
}

function skipForNow() {
  try {
    sessionStorage.setItem('qxc_llm_onboarding_skipped', '1')
  } catch {
    // 隐私模式可能禁用 sessionStorage
  }
  emit('close')
}

async function testAndEnable() {
  if (app.readonly || submitting.value) return
  const preset = selectedPreset.value
  const baseUrl = form.value.base_url.trim()
  let apiKey = form.value.api_key.trim()
  if (preset?.requires_key === false && !apiKey) {
    apiKey = preset.id || 'local'
    form.value.api_key = apiKey
  }
  const modelId = form.value.model.trim()

  successMsg.value = ''
  failState.value = null

  if (!baseUrl) {
    failState.value = { message: '请先填写网关接口地址（Base URL），通常以 /v1 结尾。' }
    return
  }
  if (preset?.requires_key !== false && !apiKey) {
    failState.value = { message: '请先粘贴你的 API Key，再点击「测试连接并启用」。' }
    return
  }
  if (!modelId) {
    failState.value = { message: '请选择或填写一个推演模型标识（Model ID）。' }
    return
  }

  submitting.value = true
  try {
    // 1. 测试连接
    const testRes = await api.post('/api/settings/llm/test', {
      base_url: baseUrl,
      api_key: apiKey,
    })
    if (!testRes?.ok) {
      failState.value = {
        message: `连接测试未通过：${testRes?.error || testRes?.detail || '网关未返回成功状态，请核对密钥或模型服务状态。'}`,
      }
      return
    }

    // 2. 保存网关与密钥
    await api.put('/api/settings/llm', {
      base_url: baseUrl,
      api_key: apiKey,
      web_search_enabled: !!form.value.web_search_enabled,
      extra_body: form.value.extra_body || {},
    })

    // 3. 保存默认模型
    await api.put('/api/settings/workbench', {
      settings: { default_model: modelId },
    })

    try {
      sessionStorage.removeItem('qxc_llm_onboarding_skipped')
    } catch {
      // 忽略
    }
    successMsg.value = `连接成功！已启用 ${preset.name}（${modelId}），正在进入工作台…`
    emit('configured', { presetId: preset.id, model: modelId })
  } catch (e) {
    failState.value = e?.type
      ? { error: e }
      : { message: e?.msg || e?.message || '请求未完成，请确认后端服务已启动并检查密钥。' }
  } finally {
    submitting.value = false
  }
}

async function initPresets() {
  const res = await fetchLlmPresets()
  presets.value = res.presets
  const targetId = res.presets.some((p) => p.id === selectedId.value)
    ? selectedId.value
    : (res.default_preset_id || res.presets[0]?.id || 'deepseek')
  applyPreset(targetId)
}

function onKeydown(e) {
  if (props.open && e.key === 'Escape') emit('close')
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      successMsg.value = ''
      failState.value = null
      initPresets()
    }
  },
)

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  clearTimeout(discoverDebounce)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.ob-mask {
  z-index: 9998;
}

.ob-dialog {
  max-width: 770px;
  max-height: 92vh;
  animation: ob-pop 0.2s cubic-bezier(0.22, 1, 0.36, 1);
}

@keyframes ob-pop {
  from {
    opacity: 0;
    transform: translateY(12px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

.ob-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 22px 16px;
  border-bottom: 1px solid var(--hairline);
  background: linear-gradient(135deg, var(--pitch-50) 0%, var(--surface) 68%);
  flex-shrink: 0;
}

.ob-head-title {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.ob-head-title h3 {
  margin: 0 0 3px;
  font-size: 17px;
  font-weight: 800;
  color: var(--ink-1);
  letter-spacing: -0.015em;
}

.ob-head-sub {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
}

.ob-close {
  border: none;
  background: transparent;
  color: var(--ink-3);
  width: 32px;
  height: 32px;
  border-radius: var(--r-pill);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: all var(--qxc-motion);
}

.ob-close:hover {
  background: rgba(11, 22, 35, 0.06);
}

.ob-body {
  flex: 1;
  overflow-y: auto;
  padding: 18px 22px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

/* 顶部科普卡 */
.why-card {
  padding: 13px 15px;
  border-radius: var(--r-lg);
  border: 1px solid rgba(5, 150, 105, 0.18);
  background: linear-gradient(135deg, var(--pitch-50) 0%, var(--surface-tint) 100%);
}

.why-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  color: var(--pitch-800);
  margin-bottom: 5px;
}

.why-text {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.62;
  color: var(--ink-2);
}

/* 步骤区块 */
.step-sec {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.step-hd {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.step-num {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: linear-gradient(135deg, var(--pitch-600), var(--pitch-800));
  color: #ffffff;
  font-size: 12px;
  font-weight: 800;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow: 0 2px 6px rgba(5, 150, 105, 0.25);
}

.step-hd h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 800;
  color: var(--ink-1);
}

.step-tip {
  font-size: 12px;
  color: var(--ink-3);
}

.key-link-btn {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 12px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.26);
  color: var(--pitch-700);
  font-size: 12px;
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

/* 厂商网格 */
.preset-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
}

@media (max-width: 640px) {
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
  box-shadow: 0 4px 14px rgba(11, 22, 35, 0.05);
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
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.pc-desc {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.48;
}

/* 领 Key 步骤 */
.key-steps {
  margin: 0;
  padding: 11px 15px 11px 32px;
  border-radius: var(--r-lg);
  border: 1px solid var(--hairline);
  background: var(--surface-tint);
  font-size: 12.5px;
  line-height: 1.68;
  color: var(--ink-2);
}

.key-steps li + li {
  margin-top: 3px;
}

/* 表单 */
.step-form {
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.f-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.f-row label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-1);
}

.f-label-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.f-label-actions {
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

.ob-mode-seg {
  padding: 3px;
}

.ob-seg-btn {
  height: 24px;
  padding: 0 10px;
  font-size: 11.5px;
}

.f-hint {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
}

.f-hint.green {
  color: var(--pitch-700);
}

.f-hint code {
  background: var(--surface-2);
  padding: 1px 6px;
  border-radius: 5px;
}

/* 成功与失败反馈 */
.ob-ok {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 11px 13px;
  border-radius: var(--r-lg);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.25);
  color: var(--pitch-700);
  font-size: 13px;
  font-weight: 700;
}

.ob-fail {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.fail-plain {
  margin: 0;
  padding: 10px 13px;
  border-radius: var(--r-md);
  background: var(--rose-50);
  border-left: 3.5px solid var(--rose-600);
  color: var(--rose-600);
  font-size: 12.5px;
  font-weight: 600;
}

.fail-tips {
  padding: 11px 13px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  font-size: 12px;
  color: var(--ink-2);
}

.fail-tips b {
  color: var(--ink-1);
}

.fail-tips ul {
  margin: 5px 0 9px;
  padding-left: 18px;
  line-height: 1.62;
}

/* 底部操作栏 */
.ob-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 13px 22px;
  border-top: 1px solid var(--hairline);
  background: var(--surface-tint);
  flex-shrink: 0;
}

.skip-btn {
  border: none;
  background: transparent;
  color: var(--ink-2);
  font-size: 12.5px;
  padding: 4px 2px;
}

.skip-btn:hover {
  color: var(--ink-1);
  text-decoration: underline;
}

.foot-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

.spin {
  animation: qxc-spin 0.9s linear infinite;
}

@keyframes qxc-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
