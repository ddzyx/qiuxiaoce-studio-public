<!--
  通用会话与单条回复导出下拉菜单组件（ChatExportMenu.vue · V5 绿茵精工风格）。

  所属模块：web/src/components/common。
  主要职责：在推演工作区、AI 管家与二次开发工作台提供统一的 Markdown / HTML / 打印 PDF 导出交互。
-->
<template>
  <div ref="wrapEl" class="qxc-export-wrap" :class="`align-${align}`">
    <button
      type="button"
      :class="triggerClass"
      :disabled="disabled"
      :title="title"
      :aria-expanded="open"
      aria-haspopup="menu"
      @click.stop="toggle"
    >
      <QxcIcon name="studio-download" :size="variant === 'lite' ? 13 : 14" />
      <span>{{ label }}</span>
      <QxcIcon
        name="studio-chevron-down"
        :size="variant === 'lite' ? 11 : 12"
        class="exp-chevron"
        :class="{ open }"
      />
    </button>

    <div
      v-if="open"
      class="exp-menu"
      :class="`align-${align}`"
      role="menu"
      :aria-label="title"
      @click.stop
    >
      <button type="button" class="exp-item" role="menuitem" @click="choose('md')">
        <QxcIcon name="studio-file" :size="14" />
        <span>导出 Markdown (.md)</span>
      </button>
      <button type="button" class="exp-item" role="menuitem" @click="choose('html')">
        <QxcIcon name="studio-download" :size="14" />
        <span>导出独立网页 (.html)</span>
      </button>
      <button type="button" class="exp-item" role="menuitem" @click="choose('pdf')">
        <QxcIcon name="studio-book" :size="14" />
        <span>打印 / 另存 PDF</span>
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'

const props = defineProps({
  /** 按钮外观：button 适配顶栏按钮，lite 适配消息卡片轻量操作按钮 */
  variant: { type: String, default: 'button' },
  /** 触发按钮文字 */
  label: { type: String, default: '导出' },
  /** 按钮悬停提示与无障碍标签 */
  title: { type: String, default: '导出为 Markdown、独立 HTML 或打印 PDF' },
  /** 是否禁用 */
  disabled: { type: Boolean, default: false },
  /** 菜单水平对齐方向 */
  align: { type: String, default: 'right' },
})

const emit = defineEmits(['export'])

const open = ref(false)
const wrapEl = ref(null)

const triggerClass = computed(() => (
  props.variant === 'lite'
    ? 'exp-trigger-lite'
    : 'qxc-btn qxc-btn-sm exp-trigger-btn'
))

watch(() => props.disabled, (val) => {
  if (val) open.value = false
})

function toggle() {
  if (props.disabled) return
  open.value = !open.value
}

function choose(format) {
  open.value = false
  emit('export', format)
}

function onOutsideClick(e) {
  if (!open.value) return
  if (wrapEl.value && wrapEl.value.contains(e.target)) return
  open.value = false
}

function onKeyDown(e) {
  if (e.key === 'Escape' && open.value) {
    open.value = false
  }
}

onMounted(() => {
  document.addEventListener('click', onOutsideClick)
  document.addEventListener('keydown', onKeyDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onOutsideClick)
  document.removeEventListener('keydown', onKeyDown)
})
</script>

<style scoped>
.qxc-export-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.exp-trigger-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.exp-trigger-lite {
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
  cursor: pointer;
  white-space: nowrap;
  transition: all var(--qxc-motion);
}

.exp-trigger-lite:hover:not(:disabled) {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.exp-trigger-lite:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.exp-chevron {
  transition: transform 0.15s ease;
}

.exp-chevron.open {
  transform: rotate(180deg);
}

.exp-menu {
  position: absolute;
  top: calc(100% + 6px);
  z-index: 45;
  min-width: 176px;
  padding: 5px;
  border-radius: var(--r-md);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  box-shadow: 0 12px 28px rgba(11, 22, 35, 0.14);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.exp-menu.align-right {
  right: 0;
}

.exp-menu.align-left {
  left: 0;
}

.exp-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-1);
  font-size: 12.5px;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
  white-space: nowrap;
  transition: background var(--qxc-motion), color var(--qxc-motion);
}

.exp-item:hover {
  background: var(--pitch-50);
  color: var(--pitch-700);
}
</style>
