<!--
  对话悬浮输入坞组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/ChatInput.vue
  主要职责：承载多行草稿输入、直连问答/深度 Agent 模式分段切换、选场次快捷入口、报告模板菜单与发送/停止控制。
-->
<template>
  <div class="input-dock-wrap">
    <!-- 运行中/待发送队列条：按当前会话展示，支持立即插话/停并发、编辑回草稿与移除 -->
    <div v-if="store.currentQueue.length" class="queue-strip" aria-label="待发消息队列">
      <div class="queue-head">
        <span class="queue-title">
          <span class="queue-dot" />
          待发队列（{{ store.currentQueue.length }} 条）
        </span>
        <span class="queue-sub">本轮结束后按顺序自动发送</span>
      </div>
      <div class="queue-list">
        <div v-for="(item, idx) in store.currentQueue" :key="item.id" class="queue-item">
          <span class="queue-idx tabular">#{{ idx + 1 }}</span>
          <span class="queue-text" :title="item.content">{{ item.content }}</span>
          <div class="queue-item-acts">
            <button
              type="button"
              class="q-act q-act-primary"
              :disabled="store.injecting || app.readonly"
              @click="store.sendQueuedNow(item.id)"
            >
              {{ store.running ? (agentMode ? '立即插话' : '停并发送') : '立即发送' }}
            </button>
            <button
              type="button"
              class="q-act"
              :disabled="app.readonly"
              @click="store.popQueuedToDraft(item.id)"
            >
              编辑
            </button>
            <button
              type="button"
              class="q-act q-act-del"
              title="从待发队列移除"
              aria-label="移除该条待发"
              @click="store.removeQueuedMessage(item.id)"
            >
              ×
            </button>
          </div>
        </div>
      </div>
    </div>

    <div class="input-dock" :class="{ disabled: disabled || app.readonly }">
      <textarea
        v-model="store.draft"
        class="dock-textarea"
        :placeholder="placeholder"
        :disabled="disabled || app.readonly"
        :title="app.readonly ? app.readonlyHint : ''"
        :maxlength="MAX_LEN"
        rows="3"
        @keydown.enter="onEnter"
        @paste="onPaste"
      ></textarea>

      <div class="dock-actions">
        <div class="actions-left">
          <!-- V5 模式分段胶囊：默认深度 Agent 推演 / 可切换直接问答 -->
          <div class="qxc-seg-track mode-seg" role="group" aria-label="推演模式">
            <button
              type="button"
              class="qxc-seg-btn mode-seg-btn"
              :class="{ 'is-active': agentMode }"
              :disabled="!store.currentId || store.modeSaving || store.running || app.readonly"
              title="默认推荐：自动调用数据工具、联网核实与多 Agent 深度推演"
              @click="switchMode('agent')"
            >
              深度 Agent 推演
            </button>
            <button
              type="button"
              class="qxc-seg-btn mode-seg-btn"
              :class="{ 'is-active': !agentMode }"
              :disabled="!store.currentId || store.modeSaving || store.running || app.readonly"
              title="直连大模型快速回答与轻文本改写，支持联网参数"
              @click="switchMode('direct')"
            >
              直接问答
            </button>
          </div>

          <!-- 选场次工具按钮 -->
          <button
            type="button"
            class="qxc-btn qxc-btn-sm tool-chip"
            :disabled="disabled || store.running || app.readonly || !store.currentId"
            title="选择一场比赛挂载数据包到当前会话"
            @click="openMatchPicker"
          >
            <QxcIcon name="nav-matches" :size="15" />
            <span>选场次</span>
          </button>

          <!-- 报告模板（深度推演与直接问答双模可用） -->
          <ReportMenu />

          <!-- 技能 / 专家角色一键选择 -->
          <SkillAgentMenu />
        </div>

        <div class="actions-right">
          <span v-if="store.draft.length > MAX_LEN * 0.9" class="len-hint tabular">
            {{ store.draft.length }}/{{ MAX_LEN }}
          </span>
          <button
            type="button"
            class="qxc-btn qxc-btn-sm engine-badge"
            :disabled="store.running || app.readonly"
            title="点击快速切换模型或配置私有大模型"
            @click="app.openModelSwitcher()"
          >
            <QxcIcon name="studio-cpu" :size="14" />
            <span>{{ app.globalMetrics?.engineModel || '配置模型' }}</span>
          </button>
          <template v-if="store.running">
            <button type="button" class="qxc-btn qxc-btn-danger act-btn stop" @click="store.stop()">
              <QxcIcon name="studio-stop" :size="16" />
              <span>停止</span>
            </button>
            <button
              v-if="agentMode"
              type="button"
              class="qxc-btn act-btn queue-btn"
              :disabled="disabled || !hasDraft || app.readonly"
              title="加入本会话待发队列，本轮结束后自动继续下一轮"
              @click="enqueueDraft"
            >
              <span>排下一轮</span>
            </button>
            <button
              v-if="agentMode"
              type="button"
              class="qxc-btn qxc-btn-primary act-btn send"
              :disabled="disabled || !hasDraft || store.injecting || app.readonly"
              title="不打断当前推演，直接插入补充指令 (Enter)"
              @click="submit"
            >
              <QxcIcon name="studio-send" :size="15" />
              <span>{{ store.injecting ? '插入中...' : '中途插话' }}</span>
            </button>
            <button
              v-else
              type="button"
              class="qxc-btn qxc-btn-primary act-btn send"
              :disabled="disabled || !hasDraft || app.readonly"
              title="加入待发队列，本轮结束后自动发送 (Enter)"
              @click="enqueueDraft"
            >
              <QxcIcon name="studio-send" :size="15" />
              <span>排入待发</span>
            </button>
          </template>
          <button
            v-else
            type="button"
            class="qxc-btn qxc-btn-primary act-btn send"
            :disabled="disabled || !hasDraft || app.readonly"
            :title="app.readonly ? app.readonlyHint : '发送消息 (Enter)'"
            @click="submit"
          >
            <QxcIcon name="studio-send" :size="15" />
            <span>发送</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'
import { handleNormalizedPaste } from '../../utils/pasteFormat'
import ReportMenu from './ReportMenu.vue'
import SkillAgentMenu from './SkillAgentMenu.vue'

/** 输入栏：Enter 发送/运行中按模式插话或排入待发，Shift+Enter 换行；支持独立待发队列管理。 */
const props = defineProps({
  disabled: { type: Boolean, default: false },
})

const store = useChatStore()
const app = useAppStore()

/** 当前是否处于深度 Agent 推演模式 */
const agentMode = computed(() => !store.currentId || store.currentMode === 'agent')
/** 是否有有效非空草稿 */
const hasDraft = computed(() => Boolean((store.draft || '').trim()))

// 只读/运行中按模式展示对应的快捷键与行为提示。
const placeholder = computed(() => {
  if (app.readonly) return app.readonlyHint
  if (props.disabled) return '请先选择或新建一个推演会话'
  if (store.running) {
    return agentMode.value
      ? '推演进行中：可直接输入补充要求（Enter 中途插话，Shift+Enter 换行），或点击「排下一轮」'
      : '回答生成中：可提前写下一条追问（Enter 排入待发队列，本轮结束后自动发送）'
  }
  return '输入研究目标，如：分析周六蔚蓝猎鹰对猩红骑士这场（Enter 发送，Shift+Enter 换行）'
})
// 与后端 MessageCreate / MessageInject 的 content 上限一致（schemas.py 20000）
const MAX_LEN = 20000

/** 切换推演模式（direct / agent） */
async function switchMode(mode) {
  if (!store.currentId || store.modeSaving || store.running || app.readonly) return
  if (store.currentMode === mode) return
  await store.setMode(mode)
}

/** 打开选比赛弹窗以挂载数据包 */
function openMatchPicker() {
  if (props.disabled || store.running || app.readonly || !store.currentId) return
  store.picker = { open: true, template: null, resend: null }
}

/** 粘贴时折叠从网页表格复制的多余制表符与碎行换行，保持光标定位。 */
function onPaste(e) {
  handleNormalizedPaste(e, store.draft, (v) => { store.draft = v }, nextTick)
}

/** 将当前草稿加入待发队列并立即清空输入框。 */
function enqueueDraft() {
  const content = store.draft.trim()
  if (!content || props.disabled || app.readonly || !store.currentId) return
  store.draft = ''
  store.enqueueMessage(content)
}

/** 提交当前草稿：运行中按模式走中途插话/排入待发；空闲走正常发送。 */
async function submit() {
  const content = store.draft.trim()
  if (!content || props.disabled || app.readonly) return
  if (store.running) {
    if (!agentMode.value) {
      enqueueDraft()
      return
    }
    if (store.injecting) return
    store.draft = ''
    const res = await store.injectMessage(content)
    if (!res?.ok && !store.draft.trim()) {
      store.draft = content
    }
    return
  }
  store.draft = ''
  const accepted = await store.send(content)
  if (!accepted && store.errorDetail && !store.draft.trim()) {
    store.draft = content
  }
}

/**
 * 回车发送：输入法组词/选词的回车（isComposing 或 keyCode 229）不发送也不拦截；
 * Shift+Enter 与组合修饰键回车交给默认换行，纯 Enter 才发送。
 */
function onEnter(e) {
  if (e.isComposing || e.keyCode === 229) return
  if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return
  e.preventDefault()
  submit()
}
</script>

<style scoped>
.input-dock-wrap {
  flex-shrink: 0;
  padding: 8px 20px 16px;
  background: linear-gradient(180deg, rgba(243, 246, 244, 0) 0%, var(--canvas) 24%);
}

.input-dock {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto;
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-xl);
  box-shadow: var(--shadow-dock);
  padding: 12px 14px 10px;
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion);
}

.input-dock:focus-within {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring), var(--shadow-dock);
}

.input-dock.disabled {
  background: var(--surface-tint);
}

.dock-textarea {
  width: 100%;
  display: block;
  resize: none;
  border: none;
  outline: none;
  background: transparent;
  color: var(--ink-1);
  padding: 2px 4px 6px;
  font: inherit;
  font-size: 14px;
  line-height: 1.65;
  min-height: 62px;
  max-height: 180px;
}

.dock-textarea:disabled {
  opacity: 0.55;
}

.dock-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--hairline);
  flex-wrap: wrap;
}

.actions-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
  flex: 1;
}

.mode-seg {
  padding: 3px;
}

.mode-seg-btn {
  height: 26px;
  padding: 0 11px;
  font-size: 12px;
}

.tool-chip {
  height: 30px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  font-size: 12px;
}

.agent-hint {
  font-size: 11.5px;
  color: var(--pitch-700);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.actions-right {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-left: auto;
}

.len-hint {
  font-size: 12px;
  color: var(--ink-3);
}

.engine-badge {
  height: 30px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  font-weight: 600;
  color: var(--ink-1);
}

.act-btn {
  height: 34px;
  padding: 0 16px;
  border-radius: var(--r-pill);
  font-size: 13px;
}

.act-btn.stop {
  background: var(--rose-50);
  border-color: rgba(225, 29, 72, 0.3);
  color: var(--rose-600);
  font-weight: 700;
}

.queue-btn {
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  color: var(--ink-1);
  font-weight: 600;
}

.queue-strip {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto 8px;
  padding: 8px 12px;
  border-radius: var(--r-lg);
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
}

.queue-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.queue-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
  color: var(--pitch-700);
}

.queue-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--pitch-500);
}

.queue-sub {
  font-size: 11px;
  color: var(--ink-3);
}

.queue-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 116px;
  overflow-y: auto;
}

.queue-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  min-width: 0;
}

.queue-idx {
  font-size: 11px;
  font-weight: 700;
  color: var(--pitch-700);
  flex-shrink: 0;
}

.queue-text {
  flex: 1;
  min-width: 0;
  font-size: 12.5px;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.queue-item-acts {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.q-act {
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-2);
  border-radius: var(--r-pill);
  padding: 2px 8px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  line-height: 1.4;
}

.q-act:hover:not(:disabled) {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
}

.q-act-primary {
  background: rgba(5, 150, 105, 0.1);
  border-color: rgba(5, 150, 105, 0.28);
  color: var(--pitch-700);
}

.q-act-del {
  padding: 2px 6px;
}

@media (max-width: 768px) {
  .input-dock-wrap {
    padding: 4px 10px 10px;
  }
  .queue-strip {
    padding: 7px 10px;
  }
  .queue-sub {
    display: none;
  }
  .input-dock {
    padding: 10px 10px 8px;
    border-radius: var(--r-lg);
  }
  .actions-right {
    flex-wrap: wrap;
    gap: 6px;
  }
  .act-btn {
    padding: 0 12px;
    font-size: 12px;
  }
  .agent-hint {
    display: none;
  }
}
</style>
