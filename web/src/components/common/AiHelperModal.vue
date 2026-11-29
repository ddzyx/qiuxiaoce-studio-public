<!--
  「交给 AI」4 场景任务书弹窗（AiHelperModal.vue · V5 绿茵精工版）

  所属模块：web/src/components/common。
  职责：
  1. 拉取 GET /api/system/ai-context，生成自包含、不含任何真实凭据的中文任务书；
  2. 提供 4 个场景 Tab（配模型 / 修问题 / 改功能 / 升级与备份），一键复制到剪贴板；
  3. 让用户把任务书直接粘贴给外部编码 AI（WorkBuddy、Qoder、Codex、Trae 等）协同解决。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="qxc-modal-mask ah-mask" @click.self="emit('close')">
      <div class="qxc-modal-card ah-dialog" role="dialog" aria-modal="true" aria-label="交给 AI 助手">
        <!-- 头部卡片 -->
        <header class="ah-head">
          <div class="ah-head-main">
            <div class="ah-badge-row">
              <span class="qxc-pill forest">
                <QxcIcon name="insight-spark" size="13" />
                <span>AI 协同任务书</span>
              </span>
              <span v-if="loading" class="ah-meta">正在读取本机环境…</span>
              <span v-else-if="ctx.version" class="ah-meta">
                {{ ctx.app_name || '球小策 Studio' }} v{{ ctx.version }}
              </span>
            </div>
            <h3>不知道怎么配、报错了、想改功能？复制交给你的 AI</h3>
            <p class="ah-sub">
              复制后直接发给你的 AI（WorkBuddy、Qoder、Codex、Trae 等），已自动附带本机路径与排障文档入口，且不含任何真实密钥。
            </p>
          </div>
          <button class="ah-close" type="button" aria-label="关闭" @click="emit('close')">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </header>

        <!-- 4 个场景分段胶囊 Tab -->
        <div class="ah-tabs-bar">
          <nav class="qxc-seg-track ah-seg" aria-label="AI 协同场景">
            <button
              v-for="tab in TABS"
              :key="tab.id"
              type="button"
              class="qxc-seg-btn"
              :class="{ 'is-active': activeTab === tab.id }"
              @click="activeTab = tab.id"
            >
              <QxcIcon :name="tab.icon" size="14" />
              <span>{{ tab.label }}</span>
            </button>
          </nav>
        </div>

        <!-- 深色精工指令复制代码框预览 -->
        <div class="ah-body">
          <div class="ah-scene-bar">
            <span class="scene-desc">{{ activeTabMeta.desc }}</span>
            <button type="button" class="qxc-btn qxc-btn-sm" :disabled="loading" @click="loadContext">
              <QxcIcon name="ui-refresh" size="13" :class="{ spin: loading }" />
              <span>刷新状态</span>
            </button>
          </div>

          <div class="ah-code-shell">
            <div class="ah-code-bar">
              <div class="ah-code-dots" aria-hidden="true">
                <span class="dot r" />
                <span class="dot y" />
                <span class="dot g" />
              </div>
              <span class="ah-code-title">协同指令 · {{ activeTabMeta.label }}</span>
              <button type="button" class="ah-inline-copy" @click="onCopy">
                <QxcIcon :name="copied ? 'result-hit' : 'social-copy'" size="13" />
                <span>{{ copied ? '已复制' : '复制指令' }}</span>
              </button>
            </div>
            <pre class="ah-code"><code><span
              v-for="(line, idx) in highlightedLines"
              :key="idx"
              class="code-line"
              :class="line.kind"
            ><template v-if="line.prefix"><span class="tok-key">{{ line.prefix }}</span><span class="tok-rest">{{ line.rest }}</span></template><template v-else>{{ line.text }}</template>{{ '\n' }}</span></code></pre>
          </div>
        </div>

        <!-- 底部大号绿色复制按钮 -->
        <footer class="ah-foot">
          <span class="ah-foot-tip">
            复制后直接发给你的 AI（WorkBuddy、Qoder、Codex、Trae 等）
          </span>
          <button type="button" class="qxc-btn qxc-btn-primary ah-copy-btn" @click="onCopy">
            <QxcIcon :name="copied ? 'result-hit' : 'social-copy'" size="15" />
            <span>{{ copied ? '已复制全文 ✓' : '复制全文' }}</span>
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'
import { api } from '../../api/client'
import { copyText, maskSensitive, setAiContext } from '../../utils/errorReport'

const props = defineProps({
  open: { type: Boolean, default: false },
  initialTab: { type: String, default: 'troubleshoot' },
})

const emit = defineEmits(['close'])

const TABS = [
  {
    id: 'llm',
    label: '配模型',
    icon: 'studio-cpu',
    desc: '手把手带你在工作台接入 DeepSeek 官方或智谱免费大模型，不索要真实密钥',
  },
  {
    id: 'troubleshoot',
    label: '修问题',
    icon: 'nav-tools',
    desc: '携带项目目录、日志路径、自检问题与排障手册，让 AI 精准定位修复',
  },
  {
    id: 'develop',
    label: '改功能',
    icon: 'studio-code',
    desc: '附带架构导览与开发纪律，让外部 AI 按规范二开并自检构建',
  },
  {
    id: 'upgrade',
    label: '升级与备份',
    icon: 'studio-rocket',
    desc: '指导安全导出 .qxcbackup 备份并按官方脚本升级版本',
  },
]

const DEFAULT_DOCS = {
  rules: 'AGENTS.md',
  code_map: 'ai-docs/二开任务书--架构导览与代码修改落点-写给编码AI-20261007.md',
  deploy: 'ai-docs/部署任务书--球小策Studio本地部署-写给编码AI-20261007.md',
  troubleshoot: 'ai-docs/排障任务书--运行症状速查-写给编码AI-20261007.md',
  api_ref: 'ai-docs/参考--接口与错误码速查-写给编码AI-20261027.md',
  env_ref: 'ai-docs/参考--环境变量与凭据说明-写给编码AI-20261027.md',
}

const activeTab = ref('troubleshoot')
const loading = ref(false)
const copied = ref(false)
let copyTimer = 0

const ctx = ref({
  app_name: '球小策 Studio',
  version: '',
  repo_root: '',
  data_dir: '',
  log_dir: '',
  mode: 'normal',
  engine_configured: false,
  engine_model: '',
  llm_base_host: '',
  primary_datasource: '',
  datasource_strategy: '',
  issues: [],
  ai_docs: { ...DEFAULT_DOCS },
})

const activeTabMeta = computed(() => TABS.find((t) => t.id === activeTab.value) || TABS[0])

function normalizeTab(tab) {
  return TABS.some((t) => t.id === tab) ? tab : 'troubleshoot'
}

async function loadContext() {
  loading.value = true
  try {
    const data = await api.get('/api/system/ai-context')
    if (data && typeof data === 'object') {
      const safe = maskSensitive({
        app_name: data.app_name || '球小策 Studio',
        version: data.version || '',
        repo_root: data.repo_root || '',
        data_dir: data.data_dir || '',
        log_dir: data.log_dir || '',
        mode: data.mode || 'normal',
        engine_configured: !!data.engine_configured,
        engine_model: data.engine_model || '',
        llm_base_host: data.llm_base_host || '',
        primary_datasource: data.primary_datasource || '',
        datasource_strategy: data.datasource_strategy || '',
        issues: Array.isArray(data.issues)
          ? data.issues.map((i) => ({
            issue_id: i?.key || '',
            level: i?.level || 'warn',
            title: i?.title || '',
            detail: i?.detail || '',
          }))
          : [],
        ai_docs: { ...DEFAULT_DOCS, ...(data.ai_docs || {}) },
      })
      ctx.value = safe
      setAiContext(data)
    }
  } catch {
    // 后端未连接或接口未就绪时仍提供可用的自包含模板
  } finally {
    loading.value = false
  }
}

const promptText = computed(() => {
  const c = ctx.value
  const docs = c.ai_docs || DEFAULT_DOCS
  const repo = c.repo_root || '（未获取到本机目录，请进入球小策 Studio 仓库根目录）'
  const dataDir = c.data_dir || 'data/'
  const logDir = c.log_dir || 'logs/ 或 data/logs/'
  const modelStatus = c.engine_configured
    ? `已配置（模型：${c.engine_model || '默认'} @ 网关主机：${c.llm_base_host || '已配置'}）`
    : '未配置大模型密钥或默认模型'
  const dsText = c.primary_datasource
    ? `${c.primary_datasource}${c.datasource_strategy ? `（策略：${c.datasource_strategy}）` : ''}`
    : '未知'

  if (activeTab.value === 'llm') {
    const webSearchStatus = !c.engine_configured
      ? '尚未配置模型（联网状态未知）'
      : (c.llm_web_search_enabled
        ? (c.llm_has_extra_body ? '已开启联网搜索且已配置附加参数' : '已开启联网开关（附加参数为 {}：依赖网关或 Bot 自动联网）')
        : '⚠ 已关闭联网搜索（当前无法核实临场伤停与最新新闻，赛前分析强烈建议开启）')
    return [
      '请帮我完成「球小策 Studio」的大模型接入与联网搜索配置：',
      '',
      '【当前环境】',
      `- 项目目录：${repo}`,
      `- 当前模型状态：${modelStatus}`,
      `- 当前联网核实状态：${webSearchStatus}`,
      `- 凭据与环境变量说明：${docs.env_ref || DEFAULT_DOCS.env_ref}`,
      `- 仓库规则文件：${docs.rules || DEFAULT_DOCS.rules}`,
      '',
      '【各厂商联网搜索配置要点（供你帮我核对）】',
      '- DeepSeek 官方（推荐默认）：Base URL https://api.deepseek.com/v1，模型 deepseek-flash，extra_body={"tools":[{"type":"deepseek_web_search","name":"deepseek_web_search"}]}',
      '- 智谱开放平台：Base URL https://open.bigmodel.cn/api/paas/v4，模型 glm-4.7-flash，extra_body={"tools":[{"type":"web_search","web_search":{"enable":true,"search_engine":"search_pro","search_result":true}}]}',
      '- 阿里云百炼：Base URL https://dashscope.aliyuncs.com/compatible-mode/v1，模型 qwen-plus，extra_body={"enable_search":true}',
      '- 豆包（火山方舟）：普通模型不自动联网，需在方舟控制台建开启「联网内容插件」的 Bot 应用并将模型填为 bot-xxx，extra_body={}',
      '- Gemini 专用：{"tools":[{"google_search":{}}]}；Kimi K2 旧版：{"tools":[{"type":"builtin_function","function":{"name":"$web_search"}}]}（K3.1 已下线该参数，仅可填 {}）；Grok：{"search_parameters":{"mode":"on"}}；OpenRouter：{"plugins":[{"id":"web"}]}',
      '- 硅基流动 / 本机 Ollama：不支持实时联网搜索（正式赛前分析不建议使用）',
      '',
      '【请你这样帮我】',
      '1. 先用大白话跟我解释为什么本地运行需要自己配置 API Key，以及为什么必须开启联网搜索来核实临场伤停与最新新闻。',
      '2. 若我使用上述官方厂商，带我在「模型配置与切换」或「新手向导」选好厂商并粘贴密钥；若我使用自定义兼容网关（如反代），请根据我实际选用的上游模型帮我核对 `web_search_enabled=true` 与匹配的 `extra_body` 参数模板。',
      '3. 引导我在界面「系统设置 → 模型与外观」或「大模型配置与切换」中测试连接并保存生效。',
      '',
      '【安全底线（必须遵守）】',
      '- 不要让我把明文 API Key 发进聊天框，也绝不要把真实密钥写入任何代码、JSON 或 Git 提交。',
      '- 如需要写配置，只能通过界面或本机 server/.env（由 qxc_credentials.py 管理）。',
    ].join('\n')
  }

  if (activeTab.value === 'troubleshoot') {
    const webLine = !c.engine_configured
      ? '未配置模型'
      : (c.llm_web_search_enabled
        ? `已开启（${c.llm_has_extra_body ? '已配置 extra_body 参数' : 'extra_body 为 {}'}）`
        : '⚠ 已关闭（会导致“未联网核实”，临场伤停与最新新闻无法查证）')
    const issueLines = c.issues?.length
      ? c.issues.map((i) => `  - [${i.level}] ${i.issue_id}: ${i.title} — ${i.detail}`)
      : ['  - 当前未发现显著阻塞项（请结合我补充的具体现象继续排查）']
    return [
      '请帮我排查并修复「球小策 Studio」的运行问题：',
      '',
      '【本机上下文】',
      `- 项目目录：${repo}`,
      `- 数据目录：${dataDir}`,
      `- 日志目录：${logDir}`,
      `- 当前主数据源：${dsText}`,
      `- 模型状态：${modelStatus}`,
      `- 联网核实状态：${webLine}`,
      `- 排障手册：${docs.troubleshoot || DEFAULT_DOCS.troubleshoot}`,
      `- 规则文件：${docs.rules || DEFAULT_DOCS.rules}`,
      '',
      '【当前自检问题清单】',
      ...issueLines,
      '',
      '【请你这样排查】',
      '1. 先阅读排障手册与项目规则，不要猜测原因。',
      '2. 若提示「未联网核实」或联网参数报 HTTP 400/422，请核查 `GET /api/settings/llm` 中的 `web_search_enabled` 与 `extra_body` 是否与当前上游模型严格匹配（DeepSeek 用 `deepseek_web_search`、智谱用 `web_search`、通义用 `enable_search:true`、Gemini 用 `google_search`、Kimi K2 用 `$web_search`、Grok 用 `search_parameters`、代理托管或 Kimi K3.1 用 `{}`）。',
      '3. 检查日志目录中的最新错误日志，并调用只读自检接口核对状态：',
      '   - GET /api/system/checks?depth=deep',
      '   - GET /api/system/credentials-check（只返回键名状态，不输出密钥值）',
      '4. 定位根本原因后再动手修复；若需改后端或前端代码，改完请运行对应测试与前端构建（cd web && npm run build）。',
      '5. 严格遵守 AGENTS.md 凭据纪律，禁止把密钥写入代码或提交。',
      '',
      '【我遇到的具体现象】',
      '[在这里补充你看到的报错或异常现象]',
    ].join('\n')
  }

  if (activeTab.value === 'develop') {
    return [
      '请帮我为「球小策 Studio」修改或新增功能：',
      '',
      '【项目入口】',
      `- 项目目录：${repo}`,
      `- 必读规则：${docs.rules || DEFAULT_DOCS.rules}`,
      `- 架构导览与修改落点：${docs.code_map || DEFAULT_DOCS.code_map}`,
      `- 接口与错误码速查：${docs.api_ref || DEFAULT_DOCS.api_ref}`,
      '',
      '【面向 AI 开发纪律（必须全部执行）】',
      '1. 先读 AGENTS.md 与架构导览，确认模块落点、统一外壳契约（QxcRoute + QxcError + routes_notes）及凭据红线。',
      '2. 改动后必须同步更新对应的 ai-docs/ 公开文档；若修改了后端接口或错误码，必须运行 python scripts/gen_api_docs.py。',
      '3. 改动完成后必须执行构建与回归验证：',
      '   - 前端改动：cd web && npm run build',
      '   - 后端/契约改动：运行 server/.venv/bin/python tests/test_ai_contract.py 等对应测试与 scripts/security_audit.py',
      '4. 收尾时向我逐项汇报修改的文件、验证命令及结果；未让我提交前不要自动 git commit/push。',
      '',
      '【我想做的改动】',
      '[在这里写下你想让 AI 改什么或加什么功能]',
    ].join('\n')
  }

  // upgrade
  return [
    '请帮我安全升级或备份「球小策 Studio」：',
    '',
    '【当前版本与路径】',
    `- 项目目录：${repo}`,
    `- 当前版本：${c.version || '未知'}（运行模式：${c.mode || 'normal'}）`,
    `- 数据目录：${dataDir}`,
    `- 部署与升级说明：${docs.deploy || DEFAULT_DOCS.deploy}`,
    '',
    '【请你这样帮我】',
    '1. **升级前先做离线备份**：引导我在工作台「系统设置 -> 备份与恢复」导出一份 `.qxcbackup` 离线备份文件（包含领域库、判断账本与用户自建资产，不含明文密钥）。',
    '2. **按本机系统执行官方升级脚本**：',
    '   - macOS / Linux：在项目根目录运行 `./update.sh`',
    '   - Windows：在项目根目录运行 `update.bat`',
    '3. 若升级过程中遇到依赖变更、端口占用或前端静态资源未更新，带我检查并重新构建 `web/dist` 与后端依赖（`server/requirements.txt`）。',
    '4. 提醒：本地模型密钥保存在 `server/.env`（或 `QXC_DATA_DIR/config/.env`），升级时请勿覆盖或提交进 Git。',
  ].join('\n')
})

/** 对任务书做轻量只读语法着色拆分（不改变复制原文 promptText） */
const highlightedLines = computed(() => {
  return promptText.value.split('\n').map((raw) => {
    if (/^【.+】$/.test(raw)) {
      return { kind: 'tok-heading', text: raw }
    }
    const kvMatch = raw.match(/^(\s*-\s*[^：:]+[：:])(.*)$/)
    if (kvMatch) {
      return { kind: 'tok-item', prefix: kvMatch[1], rest: kvMatch[2] }
    }
    if (/^\s*-\s+(GET|POST|PUT|DELETE|cd |python |server\/)/.test(raw)) {
      return { kind: 'tok-cmd', text: raw }
    }
    if (/^\d+\.\s/.test(raw)) {
      return { kind: 'tok-step', text: raw }
    }
    if (/^\[.*\]$/.test(raw)) {
      return { kind: 'tok-placeholder', text: raw }
    }
    return { kind: 'tok-plain', text: raw }
  })
})

async function onCopy() {
  const ok = await copyText(promptText.value)
  copied.value = ok
  if (ok) {
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copied.value = false
    }, 2500)
  }
}

function onKeydown(e) {
  if (props.open && e.key === 'Escape') emit('close')
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      activeTab.value = normalizeTab(props.initialTab)
      copied.value = false
      loadContext()
    }
  },
)

watch(
  () => props.initialTab,
  (tab) => {
    if (props.open && tab) {
      activeTab.value = normalizeTab(tab)
    }
  },
)

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  clearTimeout(copyTimer)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.ah-mask {
  z-index: 9999;
}

.ah-dialog {
  max-width: 790px;
  max-height: 92vh;
  animation: ah-pop 0.2s cubic-bezier(0.22, 1, 0.36, 1);
}

@keyframes ah-pop {
  from {
    opacity: 0;
    transform: translateY(12px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

/* 瓷白精工头 */
.ah-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding: 18px 22px 16px;
  border-bottom: 1px solid var(--hairline);
  background: linear-gradient(135deg, var(--pitch-50) 0%, var(--surface) 64%);
  flex-shrink: 0;
}

.ah-head-main {
  min-width: 0;
}

.ah-badge-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 7px;
}

.ah-meta {
  font-size: 11.5px;
  color: var(--pitch-700);
  font-weight: 600;
}

.ah-head-main h3 {
  margin: 0 0 4px;
  font-size: 17px;
  font-weight: 800;
  color: var(--ink-1);
  letter-spacing: -0.015em;
}

.ah-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.55;
}

.ah-close {
  border: none;
  background: transparent;
  color: var(--ink-3);
  width: 32px;
  height: 32px;
  border-radius: var(--r-pill);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: all var(--qxc-motion);
}

.ah-close:hover {
  background: rgba(11, 22, 35, 0.06);
}

/* 4 场景分段胶囊 Tab */
.ah-tabs-bar {
  padding: 12px 22px;
  background: var(--surface-tint);
  border-bottom: 1px solid var(--hairline);
  overflow-x: auto;
  flex-shrink: 0;
}

.ah-seg {
  max-width: 100%;
}

/* 预览体 */
.ah-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 16px 22px;
  gap: 12px;
  overflow: hidden;
  background: var(--surface);
}

.ah-scene-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-shrink: 0;
}

.scene-desc {
  font-size: 12.5px;
  color: var(--ink-2);
}

.ah-code-shell {
  flex: 1;
  min-height: 250px;
  display: flex;
  flex-direction: column;
  border-radius: var(--r-lg);
  background: #0b1623;
  border: 1px solid rgba(255, 255, 255, 0.08);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 8px 24px -10px rgba(4, 36, 26, 0.35);
  overflow: hidden;
}

.ah-code-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 14px;
  background: rgba(255, 255, 255, 0.04);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  flex-shrink: 0;
}

.ah-code-dots {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.ah-code-dots .dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
}

.ah-code-dots .dot.r { background: #fb7185; }
.ah-code-dots .dot.y { background: #fbbf24; }
.ah-code-dots .dot.g { background: #34d399; }

.ah-code-title {
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: #94a3b8;
  letter-spacing: 0.02em;
}

.ah-inline-copy {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  border: 1px solid rgba(253, 230, 138, 0.3);
  background: rgba(6, 78, 59, 0.55);
  color: var(--gold-200);
  font-size: 11.5px;
  font-weight: 600;
  transition: all var(--qxc-motion);
}

.ah-inline-copy:hover {
  background: var(--pitch-700);
  border-color: var(--pitch-500);
  color: #ffffff;
}

.ah-code {
  flex: 1;
  min-height: 0;
  margin: 0;
  padding: 14px 16px;
  background: transparent;
  color: #dbe4ef;
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.68;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

.ah-code code {
  font-family: inherit;
}

.code-line.tok-heading {
  color: #fde68a;
  font-weight: 700;
}

.code-line.tok-step {
  color: #f1f5f9;
}

.code-line.tok-cmd {
  color: #7dd3fc;
}

.code-line.tok-placeholder {
  color: #94a3b8;
  font-style: italic;
}

.tok-key {
  color: #34d399;
}

.tok-rest {
  color: #cbd5e1;
}

/* 底部复制区 */
.ah-foot {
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

.ah-foot-tip {
  font-size: 12px;
  color: var(--ink-2);
}

.ah-copy-btn {
  height: 36px;
  padding: 0 20px;
  font-size: 13.5px;
  font-weight: 700;
  border-radius: var(--r-pill);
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
