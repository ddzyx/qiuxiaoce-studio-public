<!--
  推演过程事件胶囊卡组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/EventCard.vue
  主要职责：渲染单条 SSE 运行事件（工具调用、子 Agent 委派、任务拆解、进度、数据包、联网核实、候选比赛、直连完成与错误）。
-->
<template>
  <!-- 工具调用卡 -->
  <div v-if="event.type === 'tool_call'" class="evt evt-tool">
    <QxcIcon name="nav-tools" :size="14" />
    <span>调用工具 <b>{{ displayName }}</b></span>
    <button
      v-if="clickablePath"
      type="button"
      class="evt-path-btn mono"
      :title="`点击查看与导出：${clickablePath}`"
      @click="openWorkspaceFile(clickablePath, { scope: 'workspace' })"
    >
      {{ event.data.path }}
    </button>
    <span v-else-if="event.data.path" class="evt-dim mono">{{ event.data.path }}</span>
  </div>

  <!-- 子 Agent 委派 -->
  <div v-else-if="event.type === 'agent_spawn'" class="evt evt-agent">
    <QxcIcon name="studio-share" :size="14" />
    <span v-if="event.data.descriptor">委派定义 · <b>{{ event.data.label || '子 Agent' }}</b></span>
    <span v-else>委派子 Agent<b v-if="event.data.label"> · {{ event.data.label }}</b></span>
    <span v-if="event.data.mode" class="qxc-pill emerald evt-tag">{{ event.data.mode }}</span>
  </div>

  <!-- 主↔子通信 -->
  <div v-else-if="event.type === 'agent_message'" class="evt evt-msg">
    <QxcIcon name="studio-chat" :size="14" />
    <span>与子 Agent 通信回执</span>
  </div>

  <!-- 任务拆解计划 -->
  <div v-else-if="event.type === 'plan'" class="evt evt-plan">
    <QxcIcon name="studio-list" :size="14" class="evt-plan-ico" />
    <div class="plan-body">
      <span class="plan-title">任务拆解</span>
      <ul v-if="todos.length" class="plan-list">
        <li v-for="(t, i) in todos" :key="i">{{ t.content || t }}</li>
      </ul>
    </div>
  </div>

  <!-- 进度提示（运行中翠绿脉冲） -->
  <div v-else-if="event.type === 'notification'" class="evt evt-note">
    <span class="evt-pulse" aria-hidden="true"></span>
    <span>{{ event.data.text }}</span>
  </div>

  <!-- 已挂数据包（直连通路挂包成功，如菜单选比赛后） -->
  <div v-else-if="event.type === 'pack_loaded'" class="evt evt-pack">
    <QxcIcon name="studio-database" :size="14" />
    <span>已加载数据：<b>{{ event.data.title || event.data.fixture_id }}</b></span>
    <span class="evt-dim">{{ sourceLabel(event.data.source || event.data.fixture_id) }}</span>
    <span v-if="event.data.missing_count != null" class="evt-dim tabular">
      {{ missingText(event.data.missing_count) }}
    </span>
  </div>

  <!-- 联网核实（本轮直连请求是否带联网参数；未开启时允许直接点开模型配置） -->
  <button
    v-else-if="event.type === 'web_search' && !event.data?.enabled"
    type="button"
    class="evt evt-web-warn"
    title="点击打开大模型配置与切换，开启联网搜索并选择匹配的参数模板"
    @click="app.openModelSwitcher()"
  >
    <QxcIcon name="studio-alert" :size="14" />
    <span>本轮未联网核实（临场伤停/最新资讯未查证）· 去开启</span>
  </button>
  <div
    v-else-if="event.type === 'web_search'"
    class="evt evt-web"
  >
    <QxcIcon name="studio-sync" :size="14" />
    <span>{{ event.data?.channel === 'agent' ? '已开启联网核实（深度推演可调工具检索）' : (event.data?.has_extra_body === false ? '已开启联网模式（由网关/智能体托管）' : '已开启联网核实') }}</span>
  </div>

  <!-- 候选比赛：点选即挂包并重发上一条问题（卡片本身可交互，不用药丸样式） -->
  <div v-else-if="event.type === 'match_candidates'" class="evt-cands">
    <CandidateList :data="event.data" />
  </div>

  <!-- 球小策 API 点数消耗摘要 -->
  <div
    v-else-if="event.type === 'credits_usage' && event.data?.total_calls > 0"
    class="evt evt-credits"
    :class="{ zero: (event.data?.credits_charged || 0) === 0 }"
  >
    <QxcIcon name="points-coin" :size="14" />
    <span>
      请求球小策数据 <b>{{ event.data.total_calls }}</b> 次，
      实扣 <b class="tabular">{{ event.data.credits_charged || 0 }}</b> 点
      <template v-if="(event.data.credits_saved || 0) > 0">
        （缓存省 <span class="tabular">{{ event.data.credits_saved }}</span> 点）
      </template>
    </span>
    <span
      v-for="item in (event.data.items || []).slice(0, 4)"
      :key="item.id || `${item.tool_name}-${item.created_at}`"
      class="evt-credit-chip tabular"
    >
      {{ item.tool_label || item.tool_name }}
      {{ item.credits_charged > 0 ? `-${item.credits_charged}点` : (item.cache_hit ? '缓存0点' : '0点') }}
    </span>
  </div>

  <!-- 直连通路 done：用时与 tokens（引擎通路的 done 不渲染，其终帧是 text） -->
  <div v-else-if="event.type === 'done' && event.data?.channel === 'direct'" class="evt evt-done">
    <QxcIcon name="result-hit" :size="14" />
    <span>直连生成完成</span>
    <span v-if="elapsed" class="evt-dim tabular">用时 {{ elapsed }}</span>
    <span v-if="usageLine" class="evt-dim tabular">{{ usageLine }}</span>
    <span v-if="event.data.template" class="evt-dim">模板 {{ event.data.template }}</span>
  </div>

  <!-- 错误：契约 data = {message, ai_note, error:{type, fix, retryable}}，结论与处置都要显示 -->
  <div v-else-if="event.type === 'error'" class="evt evt-error">
    <QxcIcon name="studio-alert" :size="15" class="evt-err-ico" />
    <div class="evt-err-body">
      <span>{{ event.data.message }}</span>
      <span v-if="event.data.error?.fix" class="evt-err-fix">怎么处理：{{ event.data.error.fix }}</span>
    </div>
  </div>

  <!-- done / 其他原始事件：不渲染 -->
</template>

<script setup>
import { computed } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import CandidateList from './CandidateList.vue'
import { useAppStore } from '../../stores/app'
import { elapsedText, missingText, sourceLabel, usageText } from '../../utils/reportUi'
import { normalizeFileRef, openWorkspaceFile } from '../../utils/workspaceFiles'

const app = useAppStore()

/** 单条运行事件卡：工具状态/委派谱系/计划拆解/进度/数据包/联网核实/候选/错误。 */
const props = defineProps({
  event: { type: Object, required: true },
})

// MCP 工具名去前缀展示（mcp__football__team_info → team_info）
const displayName = computed(() =>
  (props.event.data.name || '').replace(/^mcp__football__/, ''),
)
const clickablePath = computed(() =>
  normalizeFileRef(props.event.data?.path || '', 'workspace'),
)

// 直连 done 的用时（store 在事件上补了 elapsed_sec）与用量
const elapsed = computed(() => elapsedText(props.event.data?.elapsed_sec))
const usageLine = computed(() => usageText(props.event.data?.usage))

const todos = computed(() => {
  const t = props.event.data?.todos
  return Array.isArray(t) ? t : []
})
</script>

<style scoped>
.evt {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  margin: 3px 0;
  border-radius: var(--r-pill);
  font-size: 12px;
  font-weight: 500;
  border: 1px solid var(--hairline);
  width: fit-content;
  max-width: 100%;
  background: var(--surface-tint);
  color: var(--ink-2);
}

.evt b {
  color: var(--ink-1);
  font-weight: 600;
}

.evt-tool {
  background: var(--blue-50);
  border-color: rgba(37, 99, 235, 0.16);
  color: var(--blue-600);
}
.evt-tool b {
  color: var(--blue-600);
}

.evt-agent,
.evt-pack,
.evt-msg {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.18);
  color: var(--pitch-800);
}
.evt-agent b,
.evt-pack b {
  color: var(--pitch-800);
}

.evt-web {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.18);
  color: var(--pitch-700);
}

.evt-web-warn {
  background: var(--gold-50, #fffbeb);
  border-color: rgba(217, 119, 6, 0.32);
  color: #b45309;
  cursor: pointer;
  transition: all var(--qxc-motion);
}
.evt-web-warn:hover {
  background: #fef3c7;
  border-color: rgba(217, 119, 6, 0.5);
  color: #92400e;
}

.evt-done {
  background: var(--surface-tint);
  border-color: var(--hairline);
  color: var(--ink-2);
}

.evt-credits {
  flex-wrap: wrap;
  background: var(--gold-50, #fffbeb);
  border-color: rgba(217, 119, 6, 0.26);
  color: var(--gold-700, #b45309);
}

.evt-credits b {
  color: var(--gold-700, #b45309);
}

.evt-credits.zero {
  background: var(--pitch-50, #ecfdf5);
  border-color: rgba(5, 150, 105, 0.22);
  color: var(--pitch-700, #047857);
}

.evt-credits.zero b {
  color: var(--pitch-700, #047857);
}

.evt-credit-chip {
  padding: 1px 7px;
  border-radius: var(--r-pill);
  background: rgba(255, 255, 255, 0.78);
  border: 1px solid rgba(15, 23, 42, 0.08);
  font-size: 11px;
  color: var(--ink-2);
}

.evt-cands {
  margin: 4px 0;
}

.evt-plan {
  align-items: flex-start;
  border-radius: var(--r-md);
  padding: 8px 12px;
  background: var(--gold-50);
  border-color: rgba(217, 119, 6, 0.22);
  color: var(--gold-700);
}
.evt-plan-ico {
  margin-top: 2px;
  flex-shrink: 0;
}
.plan-title {
  font-weight: 700;
}
.plan-list {
  margin: 4px 0 0;
  padding-left: 18px;
  color: var(--ink-2);
}

.evt-note {
  background: var(--surface-tint);
  color: var(--ink-2);
}

.evt-pulse {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--pitch-500);
  box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.18);
  flex-shrink: 0;
  animation: evt-pulse-anim 1.6s ease-in-out infinite;
}

@keyframes evt-pulse-anim {
  50% {
    opacity: 0.35;
    transform: scale(0.88);
  }
}

.evt-dot-muted {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ink-3);
  flex-shrink: 0;
}

.evt-error {
  border-radius: var(--r-md);
  padding: 8px 12px;
  background: var(--rose-50);
  border-color: rgba(225, 29, 72, 0.24);
  color: var(--rose-600);
  align-items: flex-start;
}
.evt-err-ico {
  margin-top: 2px;
  flex-shrink: 0;
}
.evt-err-body {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.evt-err-fix {
  color: var(--ink-2);
  font-size: 11.5px;
}

.evt-tag {
  height: 18px;
  padding: 0 7px;
  font-size: 10.5px;
}

.evt-dim {
  color: var(--ink-3);
  font-size: 11.5px;
}

.evt-path-btn {
  border: 1px solid rgba(37, 99, 235, 0.24);
  background: rgba(255, 255, 255, 0.8);
  color: var(--blue-600);
  border-radius: 6px;
  padding: 1px 7px;
  font-size: 11px;
  cursor: pointer;
  transition: all var(--qxc-motion);
}
.evt-path-btn:hover {
  border-color: var(--pitch-600);
  background: var(--pitch-50);
  color: var(--pitch-800);
}
</style>
