<!--
  宿主提示栈（右下角，V5 绿茵精工版）

  所属：web/src/plugin-host。
  职责：渲染 `notifications.js` 里的队列——插件 `window.QXC.notify(...)` 与插件后端
  `ctx.emit_notification(...)`（轮询 `/api/plugin-host/notifications` 取到）都落到这里。
  挂在 AppLayout 一次即可，任何页面都能看到；不阻塞交互（pointer-events 只开在卡片上）。
-->
<template>
  <div class="toast-stack" aria-live="polite">
    <div v-for="n in notifications.items" :key="n.id" class="toast" :class="n.level">
      <div class="t-row">
        <QxcIcon
          :name="iconForLevel(n.level)"
          size="15"
          mount="tinted"
          :tone="toneForLevel(n.level)"
        />
        <div class="t-content">
          <div class="t-head">
            <b class="t-title">{{ n.title }}</b>
            <button class="t-close" type="button" aria-label="关闭提示" @click="dismissNotification(n.id)">
              <QxcIcon name="studio-close" size="14" />
            </button>
          </div>
          <p v-if="n.body" class="t-body">{{ n.body }}</p>
          <p v-if="n.source" class="t-src">{{ n.source }}</p>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 提示栈容器（无 props：内容全在共享队列里）。
 */
import QxcIcon from '../components/common/QxcIcon.vue'
import { notifications, dismissNotification } from './notifications'

function iconForLevel(level) {
  if (level === 'success') return 'result-hit'
  if (level === 'warning' || level === 'error') return 'studio-alert'
  return 'studio-info'
}

function toneForLevel(level) {
  if (level === 'success') return 'emerald'
  if (level === 'warning') return 'gold'
  if (level === 'error') return 'rose'
  return 'blue'
}
</script>

<style scoped>
.toast-stack {
  position: fixed;
  right: 18px;
  bottom: 18px;
  z-index: 400;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: min(370px, 86vw);
  pointer-events: none;
}
.toast {
  pointer-events: auto;
  padding: 12px 14px;
  border-radius: var(--r-xl);
  border: 1px solid var(--hairline);
  border-left: 3.5px solid var(--pitch-600);
  background: rgba(255, 255, 255, 0.96);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  box-shadow: var(--shadow-modal);
  animation: toast-in 0.2s cubic-bezier(0.22, 1, 0.36, 1);
}
.toast.success { border-left-color: var(--pitch-600); }
.toast.warning { border-left-color: var(--gold-500); }
.toast.error { border-left-color: var(--rose-600); }
.toast.info { border-left-color: var(--blue-600); }
@keyframes toast-in {
  from { opacity: 0; transform: translateY(10px) scale(0.98); }
  to { opacity: 1; transform: none; }
}
.t-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}
.t-content {
  flex: 1;
  min-width: 0;
}
.t-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.t-title {
  flex: 1;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink-1);
  line-height: 1.4;
}
.t-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: none;
  border-radius: var(--r-pill);
  background: transparent;
  color: var(--ink-3);
  cursor: pointer;
  flex-shrink: 0;
  transition: background var(--qxc-motion);
}
.t-close:hover {
  background: rgba(11, 22, 35, 0.06);
}
.t-body {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.55;
  word-break: break-word;
}
.t-src {
  margin: 5px 0 0;
  font-size: 11px;
  color: var(--ink-3);
}
</style>
