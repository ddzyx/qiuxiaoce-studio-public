<!--
  对话消息渲染组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/MessageItem.vue
  主要职责：区分用户气泡（浅翠绿瓷白右对齐）与 AI 研报卡（纯瓷白卡 + .qxc-prose 排版），承载思考过程折叠、事件谱系、复制、冻结赛前判断与归档操作。
-->
<template>
  <div class="msg" :class="message.role">
    <!-- 用户消息：右对齐柔和浅翠绿瓷白气泡 -->
    <template v-if="message.role === 'user'">
      <div class="msg-head">
        <span class="msg-time tabular">{{ timeText }}</span>
        <span class="msg-role">我</span>
      </div>
      <div class="user-bubble">{{ userBubbleText }}</div>
    </template>

    <!-- 助手消息：纯瓷白长文研报卡 -->
    <template v-else>
      <article class="qxc-card assistant-card">
        <header class="card-top">
          <div class="brand-tag">
            <img class="brand-mini-logo" src="../../assets/logo-icon.png" alt="" />
            <span class="brand-name">球小策 AI 推演</span>
            <span class="msg-time tabular">{{ timeText }}</span>
            <span
              v-if="creditsUsage && creditsUsage.total_calls > 0"
              class="msg-credits-pill tabular"
              :class="{ zero: creditsUsage.credits_charged === 0 }"
              :title="creditsTooltip"
            >
              <QxcIcon name="points-coin" :size="12" />
              <span>{{ creditsLabel }}</span>
            </span>
          </div>
          <div v-if="!streaming" class="card-top-actions">
            <button
              type="button"
              class="lite-act"
              :title="copied ? '已复制到剪贴板' : '复制报告正文'"
              @click="copyReport"
            >
              <QxcIcon :name="copied ? 'result-hit' : 'social-copy'" :size="14" />
              <span>{{ copied ? '已复制' : '复制' }}</span>
            </button>
            <ChatExportMenu
              variant="lite"
              label="导出"
              title="导出本条研报为 Markdown、HTML 或打印 PDF"
              @export="onExportMessage"
            />
            <button
              v-if="freezeable"
              type="button"
              class="lite-act freeze"
              :disabled="store.freeze.busy"
              title="把这份报告的研判倾向冻结成一条赛前判断（冻结后不可覆盖，已开赛不能冻结）"
              @click="askFreeze"
            >
              <QxcIcon name="dim-direction" :size="14" />
              <span>{{ store.freeze.busy ? '读取建议…' : '冻结判断' }}</span>
            </button>
          </div>
        </header>

        <!-- 思考过程与工具谱系：单层浅灰绿精工折叠条 -->
        <details v-if="reasoning" class="process-strip">
          <summary>
            <QxcIcon name="insight-spark" :size="14" />
            <span>已深度思考（<span class="tabular">{{ reasoning.length }}</span> 字）</span>
          </summary>
          <pre class="think-body">{{ reasoning }}</pre>
        </details>

        <details v-if="cards.length" class="process-strip" :open="streaming">
          <summary>
            <QxcIcon name="nav-tools" :size="14" />
            <span>推理与工具调用（<span class="tabular">{{ cards.length }}</span>）</span>
          </summary>
          <div class="tools-list">
            <EventCard v-for="(ev, i) in cards" :key="i" :event="ev" />
          </div>
        </details>

        <!-- 报告正文：全面继承 .qxc-prose 中文研报排版，支持本地工作区文件路径点击预览 -->
        <div class="report-body qxc-prose" v-html="rendered" @click="onReportClick"></div>

        <!-- 本轮产出与关联文件卡片条（DSH / Antigravity 产物点击查看与导出体验） -->
        <div v-if="relatedFiles.length" class="produced-files">
          <div class="pf-head">
            <QxcIcon name="studio-folder" :size="13" />
            <span>本轮产出与关联文件（{{ relatedFiles.length }}）</span>
          </div>
          <div class="pf-list">
            <div v-for="f in relatedFiles" :key="f.path" class="pf-card">
              <button
                type="button"
                class="pf-main"
                :title="`点击在线查看与多格式导出：${f.path}`"
                @click="openWorkspaceFile(f.path, { scope: 'workspace' })"
              >
                <QxcIcon name="studio-file" :size="15" />
                <div class="pf-info">
                  <span class="pf-name">{{ f.name }}</span>
                  <span class="pf-path mono">{{ f.path }}</span>
                </div>
                <span class="pf-tag">{{ f.actionLabel }}</span>
              </button>
              <a
                class="pf-dl"
                :href="buildDownloadUrl(f.path, 'workspace', false)"
                :download="f.name"
                title="直接下载原文件"
                aria-label="下载原文件"
              >
                <QxcIcon name="studio-download" :size="14" />
              </a>
            </div>
          </div>
        </div>

        <!-- 候选比赛卡片：放在正文下方，紧承 AI 列表推荐，一键挂载并重发 -->
        <div v-if="inlineCards.length" class="inline-cards">
          <EventCard v-for="(ev, i) in inlineCards" :key="`cand-${i}`" :event="ev" />
        </div>

        <!-- 未挂数据包快捷引导：直接问答无包时一键选场次拉数据包，或切深度 Agent 自动遍历查数 -->
        <div v-if="showNoPackGuide" class="no-pack-guide">
          <div class="npg-text">
            <QxcIcon name="studio-database" :size="15" />
            <span>未挂载单场数据包？选一场即可一键拉取线上/本地完整数据，或切深度 Agent 自动遍历查数</span>
          </div>
          <div class="npg-actions">
            <button
              type="button"
              class="qxc-btn qxc-btn-primary qxc-btn-sm npg-btn"
              :disabled="store.running"
              @click="store.openPickerForLastQuestion()"
            >
              <QxcIcon name="nav-matches" :size="14" />
              <span>选场次 · 拉数据包</span>
            </button>
            <button
              type="button"
              class="qxc-btn qxc-btn-sm npg-btn"
              :disabled="store.running || store.modeSaving"
              @click="store.retryInAgentMode()"
            >
              <QxcIcon name="insight-spark" :size="14" />
              <span>切深度 Agent 自动查数</span>
            </button>
          </div>
        </div>

        <span v-if="streaming" class="caret" aria-hidden="true"></span>
      </article>

      <!-- 底部主操作条：冻结为赛前判断 + 存入复盘归档（流式进行中不显示） -->
      <div v-if="!streaming" class="msg-actions">
        <span v-if="!saved && (message.content || '').length > 80" class="archive-guide-hint">
          分析完成后点右侧归档，可自动提取单/多场四维预测入库复盘
        </span>
        <button
          v-if="freezeable"
          type="button"
          class="qxc-btn qxc-btn-sm act-freeze"
          :disabled="store.freeze.busy"
          title="把这份报告的研判倾向冻结成一条赛前判断（冻结后不可覆盖，已开赛不能冻结）"
          @click="askFreeze"
        >
          <QxcIcon name="dim-direction" :size="14" />
          <span>{{ store.freeze.busy ? '读取建议…' : '冻结为赛前判断' }}</span>
        </button>
        <button
          type="button"
          class="qxc-btn qxc-btn-sm act-archive"
          :disabled="saved || app.readonly"
          title="自动提取本轮涉及的场次与胜平负/比分/进球数/半全场，存入复盘归档"
          @click="openArchiveModal"
        >
          <QxcIcon :name="saved ? 'result-hit' : 'studio-book'" :size="14" />
          <span>{{ saved ? (savedPredCount > 0 ? `已归档（${savedPredCount}场）` : '已归档') : '存入复盘归档' }}</span>
        </button>
        <RouterLink v-if="saved" class="qxc-btn qxc-btn-sm act-review-link" to="/review?tab=predictions">
          <span>去复盘看板 →</span>
        </RouterLink>
        <ErrorNotice v-if="archiveError" compact :error="archiveErrorDetail || archiveError" title="归档失败" />
      </div>

      <ArchivePredictionsModal
        v-if="archiveModalOpen && archiveSessionId != null"
        :session-id="archiveSessionId"
        :message-id="archiveMessageId"
        :default-title="archiveDefaultTitle"
        :content-md="message.content || ''"
        :evidence="message.events || null"
        @close="archiveModalOpen = false"
        @saved="onArchivedSaved"
      />
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'
import QxcIcon from '../common/QxcIcon.vue'
import ChatExportMenu from '../common/ChatExportMenu.vue'
import EventCard from './EventCard.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'
import { api } from '../../api/client'
import { normalizePastedText } from '../../utils/pasteFormat'
import {
  PROSE_PURIFY_CONFIG,
  RICH_CHIP_PURIFY_CONFIG,
  buildDownloadUrl,
  exportMarkdownAsHtml,
  exportTextAsMarkdown,
  extractMessageFiles,
  handleRichContentClick,
  linkifyWorkspacePathsInHtml,
  openWorkspaceFile,
  printDocumentHtml,
} from '../../utils/workspaceFiles'
import ErrorNotice from '../common/ErrorNotice.vue'
import ArchivePredictionsModal from './ArchivePredictionsModal.vue'

/** 单条消息：用户柔和浅翠绿气泡；助手=纯瓷白研报卡 + .qxc-prose 排版 + 复制/冻结/归档操作。 */
const props = defineProps({
  message: { type: Object, required: true },
  /** 流式中：隐藏操作条、在正文末尾显示光标 */
  streaming: { type: Boolean, default: false },
})

const store = useChatStore()
const app = useAppStore()
const saved = ref(false)
const savedPredCount = ref(0)
const copied = ref(false)
const archiveError = ref('')
/** 归档失败的完整信息（ApiError），供 ErrorNotice 展示 msg + fix */
const archiveErrorDetail = ref(null)
const archiveModalOpen = ref(false)
const archiveSessionId = ref(null)

// 显式禁用 Markdown 内嵌原始 HTML，输出统一经 DOMPurify 白名单与安全协议校验
const md = new MarkdownIt({ html: false, linkify: true, breaks: true })
const rendered = computed(() => {
  const cleanMd = (props.message.content || '').replace(/<!--\s*qxc-predictions:[\s\S]*?-->/gi, '')
  const rawHtml = DOMPurify.sanitize(md.render(cleanMd), PROSE_PURIFY_CONFIG)
  return DOMPurify.sanitize(linkifyWorkspacePathsInHtml(rawHtml, 'workspace'), RICH_CHIP_PURIFY_CONFIG)
})
const relatedFiles = computed(() =>
  props.streaming ? [] : extractMessageFiles(props.message, 'workspace'),
)
const userBubbleText = computed(() => normalizePastedText(props.message.content || ''))

/** 正文点击委托：拦截非安全链接，支持工作区文件胶囊预览与 http(s) 安全外链打开 */
function onReportClick(e) {
  handleRichContentClick(e, { scope: 'workspace' })
}

/** 思考过程：单独的可折叠块，不进事件卡列表 */
const reasoning = computed(
  () => (props.message.events || []).find((e) => e.type === 'reasoning')?.data?.text || '',
)
/** 需要用户点选的卡片（候选比赛）：不进「过程」折叠，否则用户看不到也点不到 */
const inlineCards = computed(() =>
  (props.message.events || []).filter((e) => e.type === 'match_candidates'),
)
const cards = computed(() =>
  (props.message.events || []).filter(
    (e) => e.type !== 'reasoning' && e.type !== 'match_candidates',
  ),
)

/** 直连 done 事件：带本轮模板 key（赛前分析 prematch / 伤停与临场 intel / 赛后复盘 postmatch） */
const doneEvent = computed(() => (props.message.events || []).find((e) => e.type === 'done') || null)
const reportTemplate = computed(() => String(doneEvent.value?.data?.template || '').trim())
const hasPackLoaded = computed(() =>
  (props.message.events || []).some((e) => e.type === 'pack_loaded'),
)

/** 本轮球小策 API 点数消耗摘要 */
const creditsUsage = computed(() =>
  (props.message.events || []).find((e) => e.type === 'credits_usage')?.data || null,
)
const creditsLabel = computed(() => {
  const u = creditsUsage.value
  if (!u || !u.total_calls) return ''
  if (u.credits_charged > 0) return `球小策数据 -${u.credits_charged} 点`
  if (u.cache_hits > 0 && u.free_calls === 0) return '球小策数据 0 点（缓存）'
  return '球小策数据 0 点（免费/缓存）'
})
const creditsTooltip = computed(() => {
  const u = creditsUsage.value
  if (!u || !u.total_calls) return ''
  const parts = (u.items || []).map((it) => {
    const obj = it.target_label || it.target_id || ''
    const name = it.tool_label || it.tool_name
    const cost = it.credits_charged > 0 ? `-${it.credits_charged}点` : (it.cache_hit ? '缓存0点' : '免费0点')
    return obj ? `${name}（${obj}）：${cost}` : `${name}：${cost}`
  })
  const head = `本轮调用球小策数据 ${u.total_calls} 次，实扣 ${u.credits_charged} 点，缓存省 ${u.credits_saved || 0} 点`
  return parts.length ? `${head}\n${parts.join('\n')}` : head
})

/**
 * 是否给这条助手消息挂「冻结为赛前判断」。
 * 口径：未挂任何数据包不挂冻结（不能跨场无依据冻结）；非明确研判（如无法判断/暂无倾向）也不误挂。
 */
const freezeable = computed(() => {
  if (props.streaming || props.message.role !== 'assistant') return false
  if (store.packs.length === 0 && !hasPackLoaded.value) return false
  const content = String(props.message.content || '')
  const tpl = reportTemplate.value
  if (tpl === 'prematch') return true
  if (tpl === 'postmatch') return false
  if (/(?:未挂比赛数据包|目前没法判断|无法判断|研判倾向[：:]\s*暂无)/.test(content)) {
    return false
  }
  return /研判倾向|研判结论/.test(content)
})

/** 未挂数据包且处于直连问答时，在答复底部显示「选场次 · 拉数据包」与「切深度 Agent」引导条 */
const showNoPackGuide = computed(() => {
  if (props.streaming || props.message.role !== 'assistant' || app.readonly) return false
  if (store.currentMode !== 'direct') return false
  if (store.packs.length > 0 || hasPackLoaded.value) return false
  return Boolean(String(props.message.content || '').trim())
})

/** 复制报告正文到剪贴板 */
async function copyReport() {
  const text = String(props.message.content || '')
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
    setTimeout(() => {
      copied.value = false
    }, 1800)
  } catch {
    // 剪贴板不可用时静默降级
  }
}

/** 导出单条研报回复（Markdown / HTML / 打印 PDF） */
function onExportMessage(format) {
  const raw = String(props.message.content || '')
  if (!raw.trim()) return
  const h1 = raw.match(/^#{1,3}\s+(.+)$/m)?.[1]
  const title = h1 || store.current?.title || '球小策 AI 推演报告'
  const meta = {
    kicker: '球小策 Studio · 推演研报导出',
    categoryLabel: store.currentMode === 'agent' ? '深度 Agent 推演' : '直接问答',
    updatedAtText: props.message?.created_at
      ? new Date(Number(props.message.created_at) * 1000).toLocaleString('zh-CN', { hour12: false })
      : undefined,
  }
  if (format === 'md') {
    exportTextAsMarkdown(title, raw, meta)
  } else if (format === 'html') {
    exportMarkdownAsHtml(title, DOMPurify.sanitize(md.render(raw), PROSE_PURIFY_CONFIG), meta)
  } else if (format === 'pdf') {
    printDocumentHtml(title, DOMPurify.sanitize(md.render(raw), PROSE_PURIFY_CONFIG), meta)
  }
}

/** 点「冻结为赛前判断」：先取后端建议（可能为空），再由 store 打开确认框。 */
function askFreeze() {
  store.requestFreezeJudgment(props.message, reportTemplate.value)
}

const archiveMessageId = computed(() => {
  const mid = props.message?.id
  return typeof mid === 'number' && Number.isFinite(mid) ? mid : null
})

const archiveDefaultTitle = computed(() => {
  const h1 = (props.message?.content || '').match(/^#{1,3}\s+(.+)$/m)?.[1]
  return h1 || store.current?.title || `研究报告 ${new Date().toLocaleDateString('zh-CN')}`
})

/** 打开存入复盘归档确认弹窗，提取单场或多场四维预测供确认入库。 */
function openArchiveModal() {
  const owner = store.messagesSessionId
  if (owner == null || owner !== store.currentId) {
    archiveError.value = '会话正在切换或加载中，请稍候再归档'
    return
  }
  archiveError.value = ''
  archiveErrorDetail.value = null
  archiveSessionId.value = owner
  archiveModalOpen.value = true
}

function onArchivedSaved(payload) {
  saved.value = true
  savedPredCount.value = Number(payload?.predCount || 0)
  archiveModalOpen.value = false
}

const timeText = computed(() =>
  new Date(props.message.created_at * 1000).toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
  }),
)
</script>

<style scoped>
.msg {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto 22px;
}

/* 用户消息：右对齐柔和浅翠绿瓷白气泡 */
.msg.user {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}

.msg-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 5px;
}

.msg-role {
  font-size: 12px;
  font-weight: 700;
  color: var(--pitch-700);
}

.msg-time {
  font-size: 11.5px;
  color: var(--ink-3);
}

.user-bubble {
  max-width: 82%;
  padding: 12px 16px;
  border-radius: var(--r-lg);
  border-bottom-right-radius: 5px;
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.2);
  color: var(--pitch-800);
  font-size: 14px;
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  box-shadow: 0 2px 8px rgba(5, 150, 105, 0.06);
}

/* 助手研报卡：纯瓷白长文卡 */
.assistant-card {
  padding: 14px 20px 18px;
}

.card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--hairline);
  flex-wrap: wrap;
}

.brand-tag {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.brand-mini-logo {
  width: 20px;
  height: 20px;
  border-radius: 6px;
  object-fit: cover;
}

.brand-name {
  font-size: 13px;
  font-weight: 800;
  color: var(--ink-1);
}

.msg-credits-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border-radius: var(--r-pill);
  font-size: 11px;
  font-weight: 700;
  background: var(--gold-50, #fffbeb);
  border: 1px solid rgba(217, 119, 6, 0.25);
  color: var(--gold-700, #b45309);
}

.msg-credits-pill.zero {
  background: var(--pitch-50, #ecfdf5);
  border-color: rgba(5, 150, 105, 0.22);
  color: var(--pitch-700, #047857);
}

.card-top-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.lite-act {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline);
  background: var(--surface-tint);
  color: var(--ink-2);
  font-size: 11.5px;
  font-weight: 600;
  transition: all var(--qxc-motion);
}

.lite-act:hover:not(:disabled) {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.lite-act.freeze {
  color: var(--gold-700);
  background: var(--gold-50);
  border-color: rgba(217, 119, 6, 0.22);
}

.lite-act.freeze:hover:not(:disabled) {
  border-color: rgba(217, 119, 6, 0.45);
}

.lite-act:disabled {
  opacity: 0.55;
}

/* 单层浅灰绿折叠过程条 */
.process-strip {
  margin: 0 0 10px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  font-size: 12.5px;
}

.process-strip summary {
  display: flex;
  align-items: center;
  gap: 7px;
  cursor: pointer;
  padding: 7px 12px;
  color: var(--ink-2);
  font-weight: 600;
  user-select: none;
  list-style: none;
}

.process-strip summary::-webkit-details-marker {
  display: none;
}

.tools-list {
  max-height: 260px;
  overflow-y: auto;
  padding: 4px 10px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.think-body {
  margin: 0;
  padding: 4px 12px 10px;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--ink-2);
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1.65;
  max-height: 300px;
  overflow-y: auto;
}

.inline-cards {
  margin-top: 12px;
}

.no-pack-guide {
  margin-top: 12px;
  padding: 11px 14px;
  border-radius: var(--r-lg);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.22);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.npg-text {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--pitch-800);
  line-height: 1.5;
  flex: 1 1 240px;
}

.npg-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.npg-btn {
  border-radius: var(--r-pill);
}

.report-body {
  padding-top: 2px;
}

.produced-files {
  margin-top: 14px;
  padding: 10px 12px;
  border-radius: var(--r-md);
  border: 1px solid rgba(5, 150, 105, 0.2);
  background: var(--surface-tint);
}
.pf-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
  color: var(--pitch-800);
  margin-bottom: 8px;
}
.pf-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.pf-card {
  display: inline-flex;
  align-items: stretch;
  max-width: 100%;
  border-radius: var(--r-md);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  overflow: hidden;
  transition: all var(--qxc-motion);
}
.pf-card:hover {
  border-color: var(--pitch-500);
  box-shadow: 0 3px 10px rgba(5, 150, 105, 0.1);
}
.pf-main {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border: none;
  background: transparent;
  text-align: left;
  min-width: 0;
  cursor: pointer;
}
.pf-info {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.pf-name {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}
.pf-path {
  font-size: 11px;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}
.pf-tag {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  color: var(--pitch-700);
}
.pf-dl {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  border-left: 1px solid var(--hairline);
  color: var(--ink-2);
  background: transparent;
  transition: background var(--qxc-motion);
}
.pf-dl:hover {
  background: var(--pitch-50);
  color: var(--pitch-700);
}

.caret {
  display: inline-block;
  width: 7px;
  height: 1em;
  margin-top: 4px;
  border-radius: 2px;
  background: var(--pitch-600);
  vertical-align: -2px;
  animation: qxc-blink 1s steps(2, start) infinite;
}

@keyframes qxc-blink {
  to {
    visibility: hidden;
  }
}

.msg-actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  margin-top: 9px;
  flex-wrap: wrap;
}

.act-freeze {
  border-radius: var(--r-pill);
  border-color: rgba(5, 150, 105, 0.35);
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.act-archive {
  border-radius: var(--r-pill);
}

.act-review-link {
  border-radius: var(--r-pill);
  border-color: rgba(5, 150, 105, 0.35);
  color: var(--pitch-700);
  background: var(--pitch-50);
  text-decoration: none;
}

.archive-guide-hint {
  font-size: 11.5px;
  color: var(--ink-3);
  margin-right: 2px;
}

@media (max-width: 768px) {
  .assistant-card {
    padding: 12px 14px 14px;
  }
  .user-bubble {
    max-width: 88%;
  }
}
</style>
