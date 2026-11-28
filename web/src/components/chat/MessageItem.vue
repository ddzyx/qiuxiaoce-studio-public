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
      <div class="user-bubble">{{ message.content }}</div>
    </template>

    <!-- 助手消息：纯瓷白长文研报卡 -->
    <template v-else>
      <article class="qxc-card assistant-card">
        <header class="card-top">
          <div class="brand-tag">
            <img class="brand-mini-logo" src="../../assets/logo-icon.png" alt="" />
            <span class="brand-name">球小策 AI 推演</span>
            <span class="msg-time tabular">{{ timeText }}</span>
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

        <!-- 候选比赛卡片：必须始终可见，否则用户看不到也点不到 -->
        <div v-if="inlineCards.length" class="inline-cards">
          <EventCard v-for="(ev, i) in inlineCards" :key="`cand-${i}`" :event="ev" />
        </div>

        <!-- 报告正文：全面继承 .qxc-prose 中文研报排版 -->
        <div class="report-body qxc-prose" v-html="rendered"></div>
        <span v-if="streaming" class="caret" aria-hidden="true"></span>
      </article>

      <!-- 底部主操作条：冻结为赛前判断 + 存入复盘归档（流式进行中不显示） -->
      <div v-if="!streaming" class="msg-actions">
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
          :disabled="saving || saved"
          @click="archive"
        >
          <QxcIcon :name="saved ? 'result-hit' : 'studio-book'" :size="14" />
          <span>{{ saved ? '已归档' : saving ? '归档中…' : '存入复盘归档' }}</span>
        </button>
        <ErrorNotice v-if="archiveError" compact :error="archiveErrorDetail || archiveError" title="归档失败" />
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import MarkdownIt from 'markdown-it'
import QxcIcon from '../common/QxcIcon.vue'
import EventCard from './EventCard.vue'
import { useChatStore } from '../../stores/chat'
import { api } from '../../api/client'
import ErrorNotice from '../common/ErrorNotice.vue'

/** 单条消息：用户柔和浅翠绿气泡；助手=纯瓷白研报卡 + .qxc-prose 排版 + 复制/冻结/归档操作。 */
const props = defineProps({
  message: { type: Object, required: true },
  /** 流式中：隐藏操作条、在正文末尾显示光标 */
  streaming: { type: Boolean, default: false },
})

const store = useChatStore()
const saving = ref(false)
const saved = ref(false)
const copied = ref(false)
const archiveError = ref('')
/** 归档失败的完整信息（ApiError），供 ErrorNotice 展示 msg + fix */
const archiveErrorDetail = ref(null)

const md = new MarkdownIt({ linkify: true, breaks: true })
const rendered = computed(() => md.render(props.message.content || ''))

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

/**
 * 是否给这条助手消息挂「冻结为赛前判断」。
 * 口径：模板是 prematch 一律可冻结；其余直连报告只有正文里明确给出了研判倾向才挂。
 */
const freezeable = computed(() => {
  if (props.streaming || props.message.role !== 'assistant') return false
  const content = String(props.message.content || '')
  const tpl = reportTemplate.value
  if (tpl === 'prematch') return true
  if (tpl === 'postmatch') return false
  if (doneEvent.value && !tpl) return /研判倾向|研判结论/.test(content)
  return /研判倾向|研判结论/.test(content)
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

/** 点「冻结为赛前判断」：先取后端建议（可能为空），再由 store 打开确认框。 */
function askFreeze() {
  store.requestFreezeJudgment(props.message, reportTemplate.value)
}

/** 存入复盘归档：标题取正文首个标题或会话标题；失败如实提示。 */
async function archive() {
  const owner = store.messagesSessionId
  if (owner == null || owner !== store.currentId) {
    archiveError.value = '会话正在切换或加载中，请稍候再归档'
    return
  }
  saving.value = true
  archiveError.value = ''
  archiveErrorDetail.value = null
  try {
    const h1 = props.message.content.match(/^#{1,3}\s+(.+)$/m)?.[1]
    const title = h1 || store.current?.title || `研究报告 ${new Date().toLocaleDateString('zh-CN')}`
    await api.post('/api/review/reports', {
      session_id: owner,
      title,
      content_md: props.message.content,
      evidence: props.message.events || null,
    })
    saved.value = true
  } catch (e) {
    archiveError.value = `归档失败：${e?.msg || '请求未完成'}`
    archiveErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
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
  max-width: 860px;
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
  max-width: 78%;
  padding: 12px 16px;
  border-radius: var(--r-lg);
  border-bottom-right-radius: 5px;
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.2);
  color: var(--pitch-800);
  font-size: 14px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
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
  margin-bottom: 10px;
}

.report-body {
  padding-top: 2px;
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

@media (max-width: 768px) {
  .assistant-card {
    padding: 12px 14px 14px;
  }
  .user-bubble {
    max-width: 88%;
  }
}
</style>
