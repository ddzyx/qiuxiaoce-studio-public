<!--
  候选比赛选择卡片组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/CandidateList.vue
  主要职责：渲染 SSE match_candidates 事件返回的多场候选比赛列表，支持点选后挂载数据包并以原问题重新发起推演。
-->
<template>
  <div class="cands">
    <p class="cands-reason">
      <QxcIcon name="nav-matches" :size="15" />
      <span>{{ data?.reason || '找到多场可能的比赛，请点选一场继续：' }}</span>
    </p>
    <div class="cands-list">
      <button
        v-for="c in candidates"
        :key="c.fixture_id"
        type="button"
        class="cand"
        :disabled="disabled"
        :title="disabled ? disabledTip : '挂载这场比赛的数据并继续'"
        @click="pick(c)"
      >
        <QxcIcon name="data-team-shield" :size="16" class="cand-shield" />
        <span class="cand-main">
          <b>{{ c.title || c.fixture_id }}</b>
          <span class="cand-meta tabular">
            <template v-if="c.date">{{ c.date }}</template>
            <template v-if="c.league"> · {{ c.league }}</template>
            <template v-if="!c.date && !c.league">比赛信息暂无</template>
          </span>
        </span>
        <em class="qxc-pill cand-src">{{ sourceLabel(c.source || c.fixture_id) }}</em>
        <span class="cand-go">
          <QxcIcon name="result-hit" :size="13" />
          <span>选这场</span>
        </span>
      </button>
      <p v-if="!candidates.length" class="cand-empty">候选列表为空（后端未返回可选比赛）。</p>
    </div>
    <p v-if="pickErrorDetail" class="cand-err">{{ pickErrorDetail }}</p>
  </div>
</template>

<script setup>
/**
 * 候选选择卡片（web/src/components/chat）。
 *
 * 所属模块：SSE match_candidates 事件的渲染。主要职责：
 * 1. 把后端识别出的「可能指的是哪几场」渲染成可点选列表（对阵/日期/联赛/来源）；
 * 2. 点选后由 chat store 挂载该场数据包，并以上一条用户消息重新请求（带 fixture_id）；
 * 3. 生成进行中时禁用点选，避免在一条流里再压一条流。
 *
 * 禁用点：候选可能来自历史消息快照（已选过），历史里点了同样有意义（换一场重问），
 * 因此只在「正在运行 / 没有会话」时禁用。
 */
import { computed, ref } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { sourceLabel } from '../../utils/reportUi'

const props = defineProps({
  /** match_candidates 的 data：{candidates:[{fixture_id,title,date,league,source}], reason} */
  data: { type: Object, default: () => ({}) },
})

const store = useChatStore()
const pickErrorDetail = ref(null)

const candidates = computed(() =>
  (Array.isArray(props.data?.candidates) ? props.data.candidates : []).filter(
    (c) => c && c.fixture_id,
  ),
)
const disabled = computed(() => store.running || !store.currentId)
const disabledTip = computed(() =>
  store.running ? '本轮生成中，完成或停止后再选' : '请先选择或新建一个推演会话',
)

/**
 * 点选一场候选：挂包 + 以原问题重发。
 * @param {{fixture_id: string}} candidate 候选比赛
 */
async function pick(candidate) {
  if (disabled.value) return
  pickErrorDetail.value = null
  const ok = await store.pickCandidate(candidate)
  if (!ok) {
    // store 已把 ApiError 记进 errorDetail 并在对话区展示；这里再补一行就地提示
    pickErrorDetail.value = store.error || '挂载候选比赛失败，请稍后重试'
  }
}
</script>

<style scoped>
.cands {
  border: 1px solid rgba(5, 150, 105, 0.22);
  border-radius: var(--r-lg);
  background: var(--pitch-50);
  padding: 11px 12px;
  margin: 6px 0;
  max-width: 100%;
}

.cands-reason {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 0 0 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--pitch-800);
  line-height: 1.5;
}

.cands-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface);
  text-align: left;
  transition: all var(--qxc-motion);
}

.cand:hover:not(:disabled) {
  border-color: var(--pitch-500);
  box-shadow: 0 3px 10px rgba(5, 150, 105, 0.09);
  transform: translateY(-1px);
}

.cand:disabled {
  opacity: 0.6;
}

.cand-shield {
  flex-shrink: 0;
}

.cand-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.cand-main b {
  font-size: 13px;
  color: var(--ink-1);
  font-weight: 700;
}

.cand-meta {
  font-size: 11.5px;
  color: var(--ink-3);
}

.cand-src {
  flex-shrink: 0;
  height: 20px;
  padding: 0 8px;
  font-style: normal;
  font-size: 10.5px;
}

.cand-go {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 700;
  color: var(--pitch-700);
}

.cand-empty {
  margin: 2px 0;
  font-size: 12px;
  color: var(--ink-3);
}

.cand-err {
  margin: 7px 0 0;
  font-size: 11.5px;
  color: var(--rose-600);
}
</style>
