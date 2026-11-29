<!--
  联网搜索与附加参数复用配置块（WebSearchConfigBox.vue）

  所属模块：web/src/components/common/WebSearchConfigBox.vue
  主要职责：
  1. 显式展示「联网搜索（赛前核实必备）」开关与厂商联网能力徽标（不再藏进高级折叠区）；
  2. 提供 9 大厂商/模型的一键参数模板胶囊，点击即填入并自动开启联网；
  3. 实时检测厂商/模型与 JSON 参数是否失配或关闭联网，并给出按当前模型一键匹配的纠偏按钮。
-->
<template>
  <div class="ws-box" :class="{ compact, disabled }">
    <div class="ws-head">
      <div class="ws-title-wrap">
        <QxcIcon name="studio-sync" :size="15" />
        <span class="ws-title">联网搜索与核实参数</span>
        <span class="qxc-pill" :class="supportBadgeClass">{{ supportBadgeText }}</span>
      </div>
      <label class="ws-toggle" :title="enabled ? '点击关闭直连联网参数注入' : '点击开启联网搜索核实'">
        <button
          type="button"
          class="switch"
          :class="{ on: enabled }"
          role="switch"
          :aria-checked="enabled"
          aria-label="联网搜索开关"
          :disabled="disabled"
          @click="toggleEnabled"
        >
          <i />
        </button>
        <span class="ws-state">{{ enabled ? '已开启' : '已关闭' }}</span>
      </label>
    </div>

    <p v-if="preset?.web_search_hint" class="ws-vendor-hint">
      {{ preset.web_search_hint }}
    </p>

    <div v-if="warning.text" class="ws-alert" :class="warning.level" role="status">
      <QxcIcon name="studio-alert" :size="14" class="ws-alert-ico" />
      <div class="ws-alert-body">
        <span>{{ warning.text }}</span>
        <button
          v-if="showAutoFixBtn"
          type="button"
          class="ws-autofix-btn"
          :disabled="disabled"
          @click="applyTemplate(recommended.template)"
        >
          按当前模型一键匹配（{{ recommended.template.label }}）
        </button>
      </div>
    </div>

    <div v-if="showTemplates" class="ws-tpl-block">
      <div class="ws-tpl-hd">
        <span class="ws-tpl-label">一键填入厂商联网参数模板</span>
        <span class="ws-tpl-sub">点击下方模板自动填入并开启联网</span>
      </div>
      <div class="ws-tpl-grid">
        <button
          v-for="tpl in activeTemplates"
          :key="tpl.id"
          type="button"
          class="ws-tpl-btn"
          :class="{ active: isTemplateActive(tpl) }"
          :title="tpl.hint"
          :disabled="disabled"
          @click="applyTemplate(tpl)"
        >
          <span class="ws-tpl-name">{{ tpl.label }}</span>
          <span v-if="tpl.badge" class="ws-tpl-badge">{{ tpl.badge }}</span>
        </button>
      </div>
      <p v-if="activeTemplateHint" class="ws-tpl-active-hint">{{ activeTemplateHint }}</p>
    </div>

    <details class="ws-json-details" :open="jsonOpen" @toggle="jsonOpen = $event.target.open">
      <summary>
        <span>附加参数 JSON</span>
        <code class="ws-json-preview">{{ compactPreview }}</code>
      </summary>
      <div class="ws-json-body">
        <textarea
          :value="extraBody"
          class="qxc-textarea ws-json-input"
          rows="4"
          :disabled="disabled"
          placeholder='{}（留空或点击上方对应模型模板填入）'
          @input="emit('update:extraBody', $event.target.value)"
        />
        <p class="ws-json-foot">
          仅当上方联网开关开启时生效；<code>{}</code> 表示不额外追加参数（由服务端或 Bot 自动处理），不可覆盖 <code>model</code> / <code>messages</code> / <code>stream</code>。
        </p>
      </div>
    </details>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import QxcIcon from './QxcIcon.vue'
import {
  WEB_SEARCH_TEMPLATES,
  detectWebSearchWarning,
  formatExtraBody,
  parseExtraBody,
  recommendWebSearchTemplate,
} from '../../utils/llmExtra'

const props = defineProps({
  enabled: { type: Boolean, default: true },
  extraBody: { type: String, default: '{}' },
  preset: { type: Object, default: null },
  model: { type: String, default: '' },
  templates: { type: Array, default: () => [] },
  disabled: { type: Boolean, default: false },
  compact: { type: Boolean, default: false },
})

const emit = defineEmits(['update:enabled', 'update:extraBody'])

const jsonOpen = ref(false)

const activeTemplates = computed(() => {
  return Array.isArray(props.templates) && props.templates.length
    ? props.templates
    : WEB_SEARCH_TEMPLATES
})

const showTemplates = computed(() => props.preset?.web_search_support !== 'none')

const supportBadgeText = computed(() => {
  return props.preset?.web_search_badge || '需核对参数'
})

const supportBadgeClass = computed(() => {
  const sup = props.preset?.web_search_support
  if (sup === 'none') return 'rose'
  if (sup === 'auto_param') return 'emerald'
  if (sup === 'bot_required' || sup === 'manual') return 'gold'
  return ''
})

const parsedCurrent = computed(() => parseExtraBody(props.extraBody))

const compactPreview = computed(() => {
  if (!parsedCurrent.value.ok) return 'JSON 格式待修正'
  const raw = JSON.stringify(parsedCurrent.value.value || {})
  return raw.length > 56 ? `${raw.slice(0, 56)}…` : raw
})

const activeTemplateHint = computed(() => {
  if (!parsedCurrent.value.ok) return ''
  const curJson = JSON.stringify(parsedCurrent.value.value || {})
  const hit = activeTemplates.value.find((t) => JSON.stringify(t.extra_body || {}) === curJson)
  return hit?.hint || ''
})

const warning = computed(() => detectWebSearchWarning({
  presetId: props.preset?.id,
  webSearchSupport: props.preset?.web_search_support,
  model: props.model,
  webSearchEnabled: props.enabled,
  extraBodyText: props.extraBody,
}))

const recommended = computed(() => recommendWebSearchTemplate({
  presetId: props.preset?.id,
  model: props.model,
  templates: activeTemplates.value,
}))

const showAutoFixBtn = computed(() => {
  const tpl = recommended.value?.template
  if (!tpl || !props.enabled) return false
  if (!parsedCurrent.value.ok) return true
  return JSON.stringify(parsedCurrent.value.value || {}) !== JSON.stringify(tpl.extra_body || {})
})

function isTemplateActive(tpl) {
  if (!parsedCurrent.value.ok) return false
  return JSON.stringify(parsedCurrent.value.value || {}) === JSON.stringify(tpl.extra_body || {})
}

function toggleEnabled() {
  if (props.disabled) return
  emit('update:enabled', !props.enabled)
}

function applyTemplate(tpl) {
  if (props.disabled || !tpl) return
  emit('update:extraBody', formatExtraBody(tpl.extra_body || {}))
  if (!props.enabled && props.preset?.web_search_support !== 'none') {
    emit('update:enabled', true)
  }
}
</script>

<style scoped>
.ws-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 13px 15px;
  border-radius: var(--r-lg);
  border: 1px solid rgba(5, 150, 105, 0.24);
  background: linear-gradient(135deg, rgba(16, 185, 129, 0.045) 0%, var(--surface-tint) 100%);
}

.ws-box.compact {
  padding: 11px 13px;
  gap: 8px;
}

.ws-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.ws-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--ink-1);
}

.ws-title {
  font-size: 13.5px;
  font-weight: 800;
}

.ws-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  user-select: none;
}

.ws-state {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-2);
}

.switch {
  width: 40px;
  height: 22px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface-2);
  position: relative;
  flex-shrink: 0;
  transition: background var(--qxc-motion), border-color var(--qxc-motion);
}

.switch i {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  box-shadow: 0 1px 3px rgba(11, 22, 35, 0.2);
  transition: left var(--qxc-motion);
}

.switch.on {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
}

.switch.on i {
  left: 20px;
}

.ws-vendor-hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--ink-2);
}

.ws-alert {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 11px;
  border-radius: var(--r-md);
  font-size: 12px;
  line-height: 1.5;
}

.ws-alert-ico {
  margin-top: 2px;
  flex-shrink: 0;
}

.ws-alert-body {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

.ws-autofix-btn {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  border: 1px solid rgba(217, 119, 6, 0.36);
  background: #ffffff;
  color: #92400e;
  font-size: 11.5px;
  font-weight: 700;
  cursor: pointer;
  transition: all var(--qxc-motion);
}

.ws-autofix-btn:hover:not(:disabled) {
  background: #fef3c7;
  border-color: rgba(217, 119, 6, 0.55);
}

.ws-alert.warn {
  background: var(--gold-50, #fffbeb);
  border: 1px solid rgba(217, 119, 6, 0.28);
  color: #92400e;
}

.ws-alert.error {
  background: var(--rose-50);
  border: 1px solid rgba(225, 29, 72, 0.26);
  color: var(--rose-600);
}

.ws-alert.info {
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  color: var(--ink-2);
}

.ws-tpl-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ws-tpl-hd {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.ws-tpl-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-1);
}

.ws-tpl-sub {
  font-size: 11px;
  color: var(--ink-3);
}

.ws-tpl-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ws-tpl-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 10px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-2);
  font-size: 11.5px;
  font-weight: 600;
  transition: all var(--qxc-motion);
}

.ws-tpl-btn:hover:not(:disabled) {
  border-color: var(--pitch-600);
  color: var(--pitch-700);
}

.ws-tpl-btn.active {
  border-color: var(--pitch-600);
  background: var(--pitch-50);
  color: var(--pitch-800);
  box-shadow: 0 0 0 1px rgba(5, 150, 105, 0.2);
}

.ws-tpl-badge {
  font-size: 10px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: var(--r-pill);
  background: rgba(11, 22, 35, 0.06);
  color: var(--ink-3);
}

.ws-tpl-btn.active .ws-tpl-badge {
  background: rgba(5, 150, 105, 0.14);
  color: var(--pitch-800);
}

.ws-tpl-active-hint {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.45;
  color: var(--pitch-800);
}

.ws-json-details {
  border-radius: var(--r-md);
  border: 1px solid var(--hairline);
  background: var(--surface);
  padding: 7px 11px;
}

.ws-json-details summary {
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
  user-select: none;
}

.ws-json-preview {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 500;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ws-json-body {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.ws-json-input {
  min-height: 76px;
  resize: vertical;
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.5;
}

.ws-json-foot {
  margin: 0;
  font-size: 11px;
  line-height: 1.45;
  color: var(--ink-3);
}
</style>
