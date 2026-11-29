<template>
  <div class="error-notice" :class="{ compact, brief }" role="alert">
    <div class="en-head">
      <QxcIcon name="studio-alert" :size="compact ? 15 : 16" class="en-icon" />
      <span class="en-title">{{ heading }}</span>
      <span v-if="badgeText" class="en-badge">{{ badgeText }}</span>
      <button
        v-if="showButlerBtn"
        class="en-butler"
        type="button"
        title="交给内置 AI 管家直接排查并自动修复"
        @click="onAskButler"
      >
        <QxcIcon name="insight-spark" size="13" />
        <span>AI 管家诊断</span>
      </button>
      <button class="en-copy" type="button" :title="copyTip" @click="onCopy">
        <QxcIcon :name="copied ? 'result-hit' : 'social-copy'" size="13" />
        <span>{{ copied ? '已复制 ✓' : '复制给 AI' }}</span>
      </button>
    </div>
    <p class="en-msg">{{ msg }}</p>
    <template v-if="!brief">
      <p v-if="fix" class="en-fix"><b>怎么处理：</b>{{ fix }}</p>
      <p v-if="aiNote" class="en-ai">后端说明：{{ aiNote }}</p>
      <p v-if="detailText" class="en-detail">详情：{{ detailText }}</p>
      <p v-if="metaText" class="en-meta">{{ metaText }}</p>
    </template>
  </div>
</template>

<script setup>
/**
 * 统一错误提示条（球小策 Studio V5 绿茵精工版）。
 *
 * 所属模块：web/src/components/common。主要职责：
 * 1. 展示后端失败外壳的三段信息：msg（结论）、fix（怎么处理）、ai_note（为什么会发生）；
 * 2. 提供「复制给 AI」按钮：复制一段中文说明 + 完整错误 JSON（含 error、ai_note、request_id、
 *    当前路由、接口方法与路径），复制前把键名含 token/key/secret/password 的值替换为 ***；
 * 3. 网络不可达（NETWORK_ERROR）信息同样走这里，页面不需要各自拼文案。
 *
 * 传入的 error 可以是 api/client.js 抛出的 ApiError、任意 {msg,fix,...} 对象，或纯字符串。
 */
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import QxcIcon from './QxcIcon.vue'
import { copyErrorReport, maskUrlQuery, normalizeError } from '../../utils/errorReport'
import { useOpsStore } from '../../stores/ops'

const props = defineProps({
  /** 错误来源：ApiError / 形如 {msg,fix,type,status,...} 的对象 / 字符串 */
  error: { type: [Object, String], default: null },
  /** 标题；省略时按错误类型给默认标题 */
  title: { type: String, default: '' },
  /** 紧凑模式：只留结论与按钮（用于列表项内的行内提示） */
  compact: { type: Boolean, default: false },
  /** 窄容器模式（如左侧会话栏）：只显示结论并截断，完整信息用「复制给 AI」拿走 */
  brief: { type: Boolean, default: false },
  /** 显式隐藏「AI 管家诊断」按钮（如在 AI 管家内部出错时防套娃） */
  hideButler: { type: Boolean, default: false },
})

const route = useRoute()
const showButlerBtn = computed(() => !props.hideButler && !String(route.path || '').startsWith('/ops'))

const e = computed(() => normalizeError(props.error))
const msg = computed(() => e.value.msg)
const fix = computed(() => e.value.fix)
const aiNote = computed(() => e.value.aiNote)
const detailText = computed(() => {
  const raw = e.value.context?.detail
  if (typeof raw !== 'string') return ''
  const trimmed = maskUrlQuery(raw.trim())
  if (!trimmed || msg.value.includes(trimmed) || aiNote.value.includes(trimmed)) return ''
  return trimmed
})
const copied = ref(false)
const copyTip = '复制一段中文说明 + 完整错误 JSON（敏感字段已脱敏），可直接粘贴给 AI 排查'

/** 标题：显式标题优先；否则按错误类型/状态给一句中文结论 */
const heading = computed(() => {
  if (props.title) return props.title
  if (e.value.type === 'NETWORK_ERROR') return '无法连接本机后端服务'
  if (e.value.status >= 500) return '服务端出错'
  if (e.value.status === 404) return '接口或数据不存在'
  if (e.value.status === 401 || e.value.status === 403) return '没有访问权限'
  return '请求未完成'
})

/** 右上角机器码徽标：类型 + HTTP 状态 */
const badgeText = computed(() => {
  const parts = []
  if (e.value.type) parts.push(e.value.type)
  if (e.value.status) parts.push(`HTTP ${e.value.status}`)
  return parts.join(' · ')
})

/** 底部元信息：request_id 与接口（便于人工对日志） */
const metaText = computed(() => {
  const parts = []
  const endpoint = [e.value.method, e.value.path].filter(Boolean).join(' ')
  if (endpoint) parts.push(`接口：${endpoint}`)
  if (e.value.requestId) parts.push(`request_id：${e.value.requestId}`)
  if (e.value.retryable) parts.push('可重试')
  return parts.join('　·　')
})

const ops = useOpsStore()

async function onCopy() {
  const ok = await copyErrorReport(props.error, { route: window.location.pathname + window.location.search })
  copied.value = ok
  if (ok) setTimeout(() => (copied.value = false), 2500)
}

function onAskButler() {
  ops.diagnoseError(props.error, { route: window.location.pathname + window.location.search })
}
</script>

<style scoped>
.error-notice {
  background: linear-gradient(135deg, var(--surface) 0%, var(--rose-50) 100%);
  border: 1px solid rgba(225, 29, 72, 0.18);
  border-left: 3.5px solid var(--rose-600);
  border-radius: var(--r-lg);
  padding: 12px 14px;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--ink-1);
  box-shadow: 0 2px 10px rgba(225, 29, 72, 0.05);
  margin: 8px 0;
}
.error-notice.compact {
  padding: 9px 12px;
  font-size: 12px;
  border-radius: var(--r-md);
  margin: 6px 0;
}
.error-notice.brief .en-head {
  flex-wrap: nowrap;
}
.error-notice.brief .en-title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 窄容器不显示机器码徽标（完整 type 请点「复制给 AI」） */
.error-notice.brief .en-badge {
  display: none;
}
.error-notice.brief .en-copy {
  margin-left: 0;
  flex-shrink: 0;
}
.error-notice.brief .en-msg {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.en-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.en-icon {
  flex-shrink: 0;
}
.en-title {
  font-weight: 700;
  color: var(--ink-1);
}
.en-badge {
  font-size: 11px;
  font-family: var(--font-mono);
  color: var(--rose-600);
  background: var(--surface);
  border: 1px solid rgba(225, 29, 72, 0.16);
  border-radius: var(--r-pill);
  padding: 1px 9px;
  font-weight: 600;
}
.en-butler {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 11px;
  font-size: 11.5px;
  font-weight: 600;
  border-radius: var(--r-pill);
  border: 1px solid rgba(5, 150, 105, 0.3);
  background: var(--pitch-600);
  color: #ffffff;
  cursor: pointer;
  transition: all var(--qxc-motion);
}
.en-butler:hover {
  opacity: 0.92;
}
.en-copy {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 11px;
  font-size: 11.5px;
  font-weight: 600;
  border-radius: var(--r-pill);
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--surface);
  color: var(--pitch-700);
  cursor: pointer;
  box-shadow: 0 1px 2px rgba(11, 22, 35, 0.04);
  transition: all var(--qxc-motion);
}
.en-copy:hover {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
}
.en-msg {
  margin: 7px 0 0;
  font-weight: 600;
  color: var(--ink-1);
}
.en-fix {
  margin: 5px 0 0;
  color: var(--ink-2);
}
.en-fix b {
  color: var(--ink-1);
  font-weight: 700;
}
.en-ai {
  margin: 4px 0 0;
  color: var(--ink-2);
}
.en-detail {
  margin: 4px 0 0;
  font-size: 11.5px;
  color: var(--ink-3);
  font-family: var(--font-mono);
  word-break: break-all;
}
.en-meta {
  margin: 6px 0 0;
  font-size: 11px;
  color: var(--ink-3);
  font-family: var(--font-mono);
  word-break: break-all;
}
</style>
