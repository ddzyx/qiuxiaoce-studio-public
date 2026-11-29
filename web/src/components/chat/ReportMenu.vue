<!--
  报告模板分析菜单组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/ReportMenu.vue
  主要职责：在直连模式下提供报告模板下拉浮层（内置预设 + 自建/插件模板），点击后按需建会话/选比赛/直连生成。
-->
<template>
  <!-- 分析菜单：报告模板下拉（模板清单来自 GET /api/report/templates；深度推演与直接问答双模可用） -->
  <div ref="rootEl" class="report-menu">
    <button
      type="button"
      class="qxc-btn qxc-btn-sm menu-btn"
      :class="{ open }"
      :disabled="disabled"
      :title="disabledTip"
      @click="toggle"
    >
      <QxcIcon name="nav-self-report" :size="15" />
      <span>报告模板</span>
      <QxcIcon name="studio-chevron-down" :size="12" class="caret-ico" :class="{ flipped: open }" />
    </button>

    <Teleport to="body">
      <div v-if="open" ref="panelEl" class="menu-panel" :style="panelStyle">
        <div class="panel-head">
          <div class="panel-head-title">
            <QxcIcon name="studio-file" :size="16" mount="tinted" />
            <div>
              <b>选择分析模板</b>
              <span>
                基于
                <em class="tabular">{{ store.packs.length ? `已挂的 ${store.packs.length} 场数据` : '会话已挂数据包' }}</em>
                {{ agentMode ? ' + 联网/数据工具 深度推演生成' : ' 直连快速生成' }}
              </span>
            </div>
          </div>
        </div>

        <p v-if="loading" class="panel-hint">模板加载中…</p>
        <p v-else-if="store.templatesError && !store.templatesErrorDetail" class="panel-hint err">
          {{ store.templatesError }}
        </p>
        <ErrorNotice
          v-else-if="store.templatesErrorDetail"
          compact
          brief
          :error="store.templatesErrorDetail"
          title="报告模板加载失败"
        />
        <p v-else-if="!store.templates.length" class="panel-hint">暂无可用模板，请检查后端版本</p>

        <template v-else>
          <div class="tpl-scroll">
            <div v-if="customTemplates.length" class="group-label">内置预设</div>
            <button
              v-for="t in presetTemplates"
              :key="t.key"
              type="button"
              class="tpl"
              :disabled="store.running"
              @click="pick(t)"
            >
              <QxcIcon name="studio-file" :size="15" class="tpl-ico" />
              <span class="tpl-main">
                <span class="tpl-title-row">
                  <b>{{ t.title || t.key }}</b>
                  <span class="qxc-pill src-tag" :class="sourcePillClass(t.source)">{{ t.source_label || sourceLabel(t) }}</span>
                </span>
                <span class="tpl-desc">{{ t.description || t.summary || '暂无模板说明' }}</span>
              </span>
              <em v-if="t.needs_pack" class="qxc-pill emerald tpl-badge">{{ packBadge(t) }}</em>
            </button>

            <template v-if="customTemplates.length">
              <div class="group-divider" role="separator"></div>
              <div class="group-label">自建与插件模板</div>
              <button
                v-for="t in customTemplates"
                :key="t.key"
                type="button"
                class="tpl"
                :disabled="store.running"
                @click="pick(t)"
              >
                <QxcIcon name="studio-file" :size="15" class="tpl-ico" />
                <span class="tpl-main">
                  <span class="tpl-title-row">
                    <b>{{ t.title || t.key }}</b>
                    <span
                      class="qxc-pill src-tag"
                      :class="sourcePillClass(t.source)"
                      :title="t.plugin_id ? `来自插件：${t.plugin_id}` : ''"
                    >
                      {{ t.source_label || sourceLabel(t) }}
                    </span>
                  </span>
                  <span class="tpl-desc">{{ t.description || t.summary || '暂无模板说明' }}</span>
                </span>
                <em v-if="t.needs_pack" class="qxc-pill emerald tpl-badge">{{ packBadge(t) }}</em>
              </button>
            </template>
          </div>
        </template>

        <p class="panel-foot">需要数据包的模板会先引导选择一场比赛，再开始生成。</p>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
/**
 * 分析菜单（web/src/components/chat）。
 *
 * 所属模块：对话输入区旁的报告模板入口。主要职责：
 * 1. 列出后端报告模板（赛前分析 / 伤停与临场 / 赛后复盘 / 通俗解读）；
 * 2. 点选后交给 chat store：没会话先建会话；模板需要数据包而会话未挂时弹「选比赛」；
 * 3. 深度研究（agent）模式下不提供该菜单——模板直连与引擎通路互斥，避免点了没反应的死按钮。
 *
 * 位置：挂在输入区工具条上——对话页的 ChatInput 与欢迎页大输入框各一份
 * （模板清单在 store 里共享）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'

const store = useChatStore()
const app = useAppStore()
const rootEl = ref(null)
const panelEl = ref(null)
const open = ref(false)
const loading = ref(false)
const panelStyle = ref({})

/** 计算浮层绝对定位，确保 >5 项或小视口时不被顶栏/.main overflow 裁切 */
function updatePosition() {
  const el = rootEl.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  const vw = window.innerWidth
  const vh = window.innerHeight
  const width = Math.min(388, vw - 24)
  const left = Math.max(12, Math.min(rect.left, vw - width - 12))
  const spaceAbove = rect.top - 68
  const spaceBelow = vh - rect.bottom - 16
  if (spaceAbove >= 260 || spaceAbove >= spaceBelow) {
    const maxH = Math.max(220, Math.min(480, spaceAbove))
    panelStyle.value = {
      position: 'fixed',
      left: `${left}px`,
      bottom: `${vh - rect.top + 8}px`,
      top: 'auto',
      width: `${width}px`,
      maxHeight: `${maxH}px`,
    }
  } else {
    const maxH = Math.max(220, Math.min(480, spaceBelow))
    panelStyle.value = {
      position: 'fixed',
      left: `${left}px`,
      top: `${rect.bottom + 8}px`,
      bottom: 'auto',
      width: `${width}px`,
      maxHeight: `${maxH}px`,
    }
  }
}

/**
 * 报告模板菜单同时服务「深度 Agent 推演」与「直接问答」双模式。
 */
const agentMode = computed(() => store.currentMode === 'agent')

const disabled = computed(() => app.readonly || store.running)
const disabledTip = computed(() => {
  if (app.readonly) return app.readonlyHint
  if (store.running) return '本轮推演进行中，完成或停止后再选模板'
  return agentMode.value
    ? '选择一份报告模板，结合数据包与联网/数据工具深度推演'
    : '选择一份报告模板，按当前数据包直连快速生成'
})

/** 模板分组：内置预设在前，用户自建与已启用插件模板在后 */
const presetTemplates = computed(() =>
  store.templates.filter((t) => t.is_preset || t.source === 'builtin'),
)
const customTemplates = computed(() =>
  store.templates.filter((t) => !t.is_preset && t.source !== 'builtin'),
)

/** 模板来源中文标签（兜底未经过 normalizeReportTemplate 的对象）。 */
function sourceLabel(t) {
  if (t.source === 'user') return '自建'
  if (t.source === 'plugin' || t.plugin_id) return '插件'
  return '内置'
}

/** 来源胶囊色系映射 */
function sourcePillClass(source) {
  if (source === 'user') return 'emerald'
  if (source === 'plugin') return 'blue'
  return ''
}

/** 模板角标：有数据包=标注数据包类型，无=提示会先挑比赛。 */
function packBadge(t) {
  const kind = { prematch: '赛前数据', intel: '伤停临场', postmatch: '赛后数据' }[t.pack_kind] || '需数据包'
  if (store.packs.length) return kind
  return `${kind} · 先选比赛`
}

async function ensureTemplates() {
  if (store.templates.length) {
    // 后台静默刷新，确保刚在工坊新建或插件页启用的模板立即同步
    store.loadTemplates(true)
    return
  }
  loading.value = true
  await store.loadTemplates()
  loading.value = false
}

async function toggle() {
  if (disabled.value) return
  open.value = !open.value
  if (open.value) {
    updatePosition()
    await nextTick()
    updatePosition()
    await ensureTemplates()
  }
}

async function pick(template) {
  if (store.running) return
  open.value = false
  await store.requestTemplate(template)
}

/** 点击菜单外区域收起（兼容 Teleport 面板）。 */
function onDocClick(e) {
  if (!open.value) return
  const inTrigger = rootEl.value && rootEl.value.contains(e.target)
  const inPanel = panelEl.value && panelEl.value.contains(e.target)
  if (!inTrigger && !inPanel) open.value = false
}
/** Esc 收起。 */
function onKey(e) {
  if (e.key === 'Escape') open.value = false
}
function onResize() {
  if (open.value) updatePosition()
}

onMounted(async () => {
  document.addEventListener('mousedown', onDocClick)
  document.addEventListener('keydown', onKey)
  window.addEventListener('resize', onResize)
  // 预取模板：菜单点开即有内容，失败也不打扰（面板内再提示）
  try {
    await store.loadTemplates()
  } catch (e) { /* 失败已在 store 记录 */ }
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocClick)
  document.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', onResize)
})
</script>

<style scoped>
.report-menu {
  position: relative;
  display: inline-flex;
}

.menu-btn {
  height: 30px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  font-size: 12px;
  font-weight: 600;
}

.menu-btn.open {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
  color: var(--pitch-700);
}

.caret-ico {
  transition: transform var(--qxc-motion);
  opacity: 0.7;
}
.caret-ico.flipped {
  transform: rotate(180deg);
}

.menu-panel {
  position: fixed;
  z-index: 320;
  width: 388px;
  max-width: calc(100vw - 24px);
  padding: 12px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-xl);
  background: var(--surface);
  color: var(--ink-1);
  box-shadow: var(--shadow-modal);
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
  box-sizing: border-box;
}

.panel-head {
  padding-bottom: 8px;
  border-bottom: 1px solid var(--hairline);
}

.panel-head-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.panel-head-title b {
  display: block;
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.panel-head-title span {
  display: block;
  font-size: 11.5px;
  color: var(--ink-3);
}

.panel-head-title em {
  font-style: normal;
  color: var(--pitch-700);
  font-weight: 600;
}

.tpl-scroll {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-right: 2px;
}

.group-divider {
  height: 1px;
  background: var(--hairline);
  margin: 4px 2px;
}

.group-label {
  font-size: 11px;
  font-weight: 700;
  color: var(--ink-3);
  padding: 2px 6px;
}

.panel-hint {
  margin: 6px 4px;
  font-size: 12px;
  color: var(--ink-3);
}

.panel-hint.err {
  color: var(--rose-600);
}

.tpl {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: var(--r-md);
  background: transparent;
  text-align: left;
  transition: all var(--qxc-motion);
}

.tpl:hover:not(:disabled) {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.22);
}

.tpl:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.tpl-ico {
  margin-top: 2px;
  flex-shrink: 0;
}

.tpl-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  flex: 1;
  min-width: 0;
}

.tpl-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.tpl-main b {
  font-size: 13px;
  color: var(--ink-1);
  font-weight: 700;
  word-break: break-word;
}

.src-tag {
  height: 18px;
  padding: 0 7px;
  font-size: 10px;
}

.tpl-desc {
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.45;
  word-break: break-word;
}

.tpl-badge {
  flex-shrink: 0;
  height: 20px;
  padding: 0 8px;
  font-style: normal;
  font-size: 10.5px;
}

.panel-foot {
  margin: 2px 4px 0;
  font-size: 11px;
  color: var(--ink-3);
  line-height: 1.5;
}
</style>
