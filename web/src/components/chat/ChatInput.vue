<!--
  对话悬浮输入坞组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/ChatInput.vue
  主要职责：承载多行草稿输入、直连问答/深度 Agent 模式分段切换、选场次快捷入口、报告模板菜单与发送/停止控制。
-->
<template>
  <div class="input-dock-wrap">
    <div class="input-dock" :class="{ disabled: disabled || app.readonly }">
      <textarea
        v-model="store.draft"
        class="dock-textarea"
        :placeholder="placeholder"
        :disabled="disabled || store.running || app.readonly"
        :title="app.readonly ? app.readonlyHint : ''"
        :maxlength="MAX_LEN"
        rows="3"
        @keydown.enter="onEnter"
      ></textarea>

      <div class="dock-actions">
        <div class="actions-left">
          <!-- V5 模式分段胶囊：直接问答 / 深度 Agent 推演 -->
          <div class="qxc-seg-track mode-seg" role="group" aria-label="推演模式">
            <button
              type="button"
              class="qxc-seg-btn mode-seg-btn"
              :class="{ 'is-active': !agentMode }"
              :disabled="!store.currentId || store.modeSaving || store.running || app.readonly"
              title="直连大模型快速分析，支持报告模板直出"
              @click="switchMode('direct')"
            >
              直接问答
            </button>
            <button
              type="button"
              class="qxc-seg-btn mode-seg-btn"
              :class="{ 'is-active': agentMode }"
              :disabled="!store.currentId || store.modeSaving || store.running || app.readonly"
              title="引擎深度研究模式：自动调用数据工具与子 Agent 协同推演"
              @click="switchMode('agent')"
            >
              深度 Agent 推演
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

          <!-- 报告模板（仅直连模式可见，agent 模式下自动隐藏并提示） -->
          <ReportMenu />
          <span v-if="agentMode" class="agent-hint">
            已启用工具与多 Agent 协同推演
          </span>
        </div>

        <div class="actions-right">
          <span v-if="store.draft.length > MAX_LEN * 0.9" class="len-hint tabular">
            {{ store.draft.length }}/{{ MAX_LEN }}
          </span>
          <button v-if="store.running" type="button" class="qxc-btn qxc-btn-danger act-btn stop" @click="store.stop()">
            <QxcIcon name="studio-stop" :size="16" />
            <span>停止</span>
          </button>
          <button
            v-else
            type="button"
            class="qxc-btn qxc-btn-primary act-btn send"
            :disabled="disabled || !store.draft.trim() || app.readonly"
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
import { computed } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'
import ReportMenu from './ReportMenu.vue'

/** 输入栏：Enter 发送 / Shift+Enter 换行 / 运行中显示停止；左侧提供模式切换、选场次与报告模板。 */
const props = defineProps({
  disabled: { type: Boolean, default: false },
})

const store = useChatStore()
const app = useAppStore()

/** 深度研究模式下分析菜单不可用（模板直连与引擎通路互斥），此处显示替代说明 */
const agentMode = computed(() => !!store.currentId && store.currentMode === 'agent')

// 只读状态下禁用输入框与发送按钮，并直接在占位文案提示原因。
const placeholder = computed(() => {
  if (app.readonly) return app.readonlyHint
  return props.disabled
    ? '请先选择或新建一个推演会话'
    : '输入研究目标，如：分析周六蔚蓝猎鹰对猩红骑士这场（Enter 发送，Shift+Enter 换行）'
})
// 与后端 MessageCreate 的 content 上限一致（schemas.py 20000）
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

/** 发送当前草稿：仅在被受理后清空，被拒（运行中/会话忙/后端异常）时保留草稿不丢失；
 *  清空前校验草稿仍是发送时那份——发送等待期间用户可能已预填新 Prompt/材料简报。 */
async function submit() {
  const content = store.draft.trim()
  if (!content || store.running) return
  const accepted = await store.send(content)
  if (accepted && store.draft.trim() === content) store.draft = ''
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
  padding: 6px 24px 16px;
  background: linear-gradient(180deg, rgba(243, 246, 244, 0) 0%, var(--canvas) 24%);
}

.input-dock {
  max-width: 860px;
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

@media (max-width: 768px) {
  .input-dock-wrap {
    padding: 4px 10px 10px;
  }
  .input-dock {
    padding: 10px 10px 8px;
    border-radius: var(--r-lg);
  }
  .agent-hint {
    display: none;
  }
}
</style>
