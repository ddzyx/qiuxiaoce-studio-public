<!--
  外部 AI 协同任务书内联组件（AiHelperInline.vue · 供 AiButlerDrawer 与弹窗共用）
-->
<template>
  <div class="ahi-root">
    <nav class="qxc-seg-track ahi-seg" aria-label="AI 协同场景">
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

    <div class="ahi-code-shell">
      <div class="ahi-code-bar">
        <span>外部协同指令 · {{ activeTabMeta.label }}</span>
        <div class="ahi-ops">
          <button type="button" class="qxc-btn qxc-btn-sm" :disabled="loading" @click="loadContext">刷新状态</button>
          <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="onCopy">
            {{ copied ? '已复制全文 ✓' : '复制全文' }}
          </button>
        </div>
      </div>
      <pre class="ahi-code"><code>{{ promptText }}</code></pre>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'
import { api } from '../../api/client'
import { copyText, maskSensitive, setAiContext } from '../../utils/errorReport'

const props = defineProps({
  initialTab: { type: String, default: 'troubleshoot' },
})

const TABS = [
  { id: 'llm', label: '配模型', icon: 'studio-cpu' },
  { id: 'troubleshoot', label: '修问题', icon: 'nav-tools' },
  { id: 'develop', label: '改功能', icon: 'studio-code' },
  { id: 'upgrade', label: '升级与备份', icon: 'studio-rocket' },
]

const activeTab = ref(TABS.some((t) => t.id === props.initialTab) ? props.initialTab : 'troubleshoot')
const loading = ref(false)
const copied = ref(false)
const ctx = ref({ app_name: '球小策 Studio', repo_root: '', data_dir: '', log_dir: '', engine_configured: false, engine_model: '', llm_base_host: '', issues: [] })

watch(() => props.initialTab, (v) => {
  if (TABS.some((t) => t.id === v)) activeTab.value = v
})

const activeTabMeta = computed(() => TABS.find((t) => t.id === activeTab.value) || TABS[0])

async function loadContext() {
  loading.value = true
  try {
    const data = await api.get('/api/system/ai-context')
    if (data) {
      ctx.value = maskSensitive(data)
      setAiContext(data)
    }
  } catch {
    // 离线降级保留静态指引
  } finally {
    loading.value = false
  }
}

const promptText = computed(() => {
  const c = ctx.value
  const repo = c.repo_root || '（球小策 Studio 仓库根目录）'
  if (activeTab.value === 'llm') {
    return [
      '请帮我完成「球小策 Studio」的大模型接入配置：',
      `- 项目目录：${repo}`,
      '- 推荐默认：DeepSeek 官方（https://api.deepseek.com/v1，模型 deepseek-flash）',
      '- 免费尝鲜：智谱开放平台（https://open.bigmodel.cn/api/paas/v4，模型 glm-4.7-flash）',
      '- 本机离线：Ollama（http://127.0.0.1:11434/v1）',
      '安全红线：禁止把明文密钥写进代码、JSON 或 Git 提交。',
    ].join('\n')
  }
  if (activeTab.value === 'develop') {
    return [
      '请按规范为「球小策 Studio」排查或开发新功能：',
      `- 项目目录：${repo}`,
      '- 必读规范：AGENTS.md、ai-docs/AI代码地图--功能到文件索引-20261128.md、ai-docs/参考--接口与错误码速查-写给编码AI-20261027.md',
      '- 完成后需同步 ai-docs/ 并通过 scripts/security_audit.py 与测试契约检查。',
    ].join('\n')
  }
  if (activeTab.value === 'upgrade') {
    return [
      '请协助我备份并安全升级「球小策 Studio」：',
      `- 项目目录：${repo}`,
      `- 数据目录：${c.data_dir || 'data/'}`,
      '- 说明：先导出 .qxcbackup 备份再执行升级，保留 data/ 与 server/.env 凭据不丢失。',
    ].join('\n')
  }
  const issues = (c.issues || []).map((i) => `  - [${i.level}] ${i.key || ''}: ${i.title} — ${i.detail}`)
  return [
    '请帮我排查并修复「球小策 Studio」的运行故障：',
    `- 项目目录：${repo}`,
    `- 数据目录：${c.data_dir || 'data/'}`,
    `- 日志目录：${c.log_dir || 'data/logs/'}`,
    `- 知识库索引：engine-assets/support-kb/INDEX.md`,
    '- 当前自检异常：',
    ...(issues.length ? issues : ['  - 暂无自动检出项（请结合我贴出的报错继续排查）']),
  ].join('\n')
})

async function onCopy() {
  const ok = await copyText(promptText.value)
  copied.value = ok
  if (ok) setTimeout(() => (copied.value = false), 2500)
}

onMounted(loadContext)
</script>

<style scoped>
.ahi-root { display: flex; flex-direction: column; gap: 10px; }
.ahi-seg { display: flex; flex-wrap: wrap; gap: 4px; }
.ahi-code-shell { border: 1px solid #1e293b; border-radius: 12px; overflow: hidden; background: #0f172a; color: #e2e8f0; }
.ahi-code-bar { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; background: #1e293b; font-size: 12px; }
.ahi-ops { display: flex; gap: 6px; }
.ahi-code { margin: 0; padding: 12px; font-size: 12px; line-height: 1.65; white-space: pre-wrap; max-height: 360px; overflow: auto; }
</style>
