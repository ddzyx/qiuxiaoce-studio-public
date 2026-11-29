<!--
  技能 / 专家角色一键选择菜单组件（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/SkillAgentMenu.vue
  主要职责：
  1. 展示当前已启用的 Skill 技能与 Agent 角色清单（自动过滤停用项与系统保留项）；
  2. 支持在输入框旁一键选定/取消本轮使用的 Skill 和/或专家角色（优先级高于场景默认绑定）；
  3. 提供直达「工坊 · 默认绑定与开关」配置页的快捷入口。
-->
<template>
  <div ref="rootEl" class="sa-menu">
    <div class="trigger-group">
      <button
        type="button"
        class="qxc-btn qxc-btn-sm menu-btn"
        :class="{ open, active: hasSelection }"
        :disabled="disabled"
        :title="buttonTip"
        @click="toggle"
      >
        <QxcIcon name="nav-tools" :size="15" />
        <span class="btn-label">{{ buttonLabel }}</span>
        <QxcIcon name="studio-chevron-down" :size="12" class="caret-ico" :class="{ flipped: open }" />
      </button>
      <button
        v-if="hasSelection && !disabled"
        type="button"
        class="clear-chip-btn"
        title="清除手动选择，恢复场景默认绑定 / AI 自动匹配"
        aria-label="清除手动指定的技能或角色"
        @click.stop="clearAll"
      >
        ×
      </button>
    </div>

    <Teleport to="body">
      <div v-if="open" ref="panelEl" class="menu-panel" :style="panelStyle">
        <div class="panel-head">
          <div class="panel-head-title">
            <QxcIcon name="nav-tools" :size="16" mount="tinted" />
            <div>
              <b>选择本轮 Skill / 专家角色</b>
              <span>
                {{ hasSelection ? '已手动指定，优先级高于场景默认绑定' : '未指定时将按场景默认绑定或由 AI 自动匹配' }}
              </span>
            </div>
          </div>
          <button
            v-if="hasSelection"
            type="button"
            class="qxc-btn qxc-btn-ghost qxc-btn-sm reset-btn"
            @click="clearAll"
          >
            恢复自动
          </button>
        </div>

        <div class="panel-tools">
          <div class="qxc-seg-track tab-seg" role="tablist" aria-label="切换技能或角色列表">
            <button
              type="button"
              class="qxc-seg-btn"
              :class="{ 'is-active': activeTab === 'skills' }"
              @click="activeTab = 'skills'"
            >
              <span>Skill 技能 ({{ enabledSkills.length }})</span>
            </button>
            <button
              type="button"
              class="qxc-seg-btn"
              :class="{ 'is-active': activeTab === 'agents' }"
              @click="activeTab = 'agents'"
            >
              <span>专家角色 ({{ enabledAgents.length }})</span>
            </button>
          </div>
          <input
            v-model.trim="keyword"
            type="search"
            class="qxc-input search-input"
            :placeholder="activeTab === 'skills' ? '搜 Skill 名称或用途…' : '搜角色名称或专长…'"
          />
        </div>

        <div v-if="hasSelection" class="selected-bar">
          <span v-if="selectedSkillObj" class="sel-pill">
            <span>技能：{{ selectedSkillObj.name }}</span>
            <button type="button" @click="store.setSelectedSkill('')">×</button>
          </span>
          <span v-if="selectedAgentObj" class="sel-pill role">
            <span>角色：{{ selectedAgentObj.name }}</span>
            <button type="button" @click="store.setSelectedAgent('')">×</button>
          </span>
        </div>

        <p v-if="loading" class="panel-hint">资产加载中…</p>

        <div v-else class="tpl-scroll">
          <template v-if="activeTab === 'skills'">
            <button
              v-for="s in filteredSkills"
              :key="s.key"
              type="button"
              class="tpl"
              :class="{ picked: store.selectedSkillKey === s.key }"
              @click="pickSkill(s.key)"
            >
              <QxcIcon name="nav-tools" :size="15" class="tpl-ico" />
              <span class="tpl-main">
                <span class="tpl-title-row">
                  <b>{{ s.name }}</b>
                  <span class="qxc-pill src-tag" :class="s.user ? 'gold' : 'emerald'">
                    {{ s.user ? '自建' : '内置' }}
                  </span>
                </span>
                <span class="tpl-desc">{{ s.description || '暂无说明' }}</span>
              </span>
              <em v-if="store.selectedSkillKey === s.key" class="qxc-pill emerald tpl-badge">已选</em>
            </button>
            <p v-if="!filteredSkills.length" class="panel-hint">没有匹配的已启用 Skill</p>
          </template>

          <template v-else>
            <button
              v-for="a in filteredAgents"
              :key="a.key"
              type="button"
              class="tpl"
              :class="{ picked: store.selectedAgentKey === a.key }"
              @click="pickAgent(a.key)"
            >
              <QxcIcon name="studio-cpu" :size="15" class="tpl-ico" />
              <span class="tpl-main">
                <span class="tpl-title-row">
                  <b>{{ a.name }}</b>
                  <span class="qxc-pill src-tag" :class="a.editable ? 'gold' : 'emerald'">
                    {{ a.editable ? '自建' : '内置' }}
                  </span>
                </span>
                <span class="tpl-desc">{{ a.desc || a.source || '专业研究角色' }}</span>
              </span>
              <em v-if="store.selectedAgentKey === a.key" class="qxc-pill emerald tpl-badge">已选</em>
            </button>
            <p v-if="!filteredAgents.length" class="panel-hint">没有匹配的已启用角色</p>
          </template>
        </div>

        <div class="panel-foot-row">
          <span class="panel-foot">可同时选定一个 Skill 与一个角色，或只选其一。</span>
          <button type="button" class="link-btn" @click="goManage">管理开关与默认绑定 →</button>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'

const router = useRouter()
const store = useChatStore()
const app = useAppStore()

const rootEl = ref(null)
const panelEl = ref(null)
const open = ref(false)
const loading = ref(false)
const activeTab = ref('skills')
const keyword = ref('')
const panelStyle = ref({})

const disabled = computed(() => app.readonly || store.running)
const enabledSkills = computed(() =>
  (store.skills || []).filter((s) => s.enabled !== false && !s.reserved),
)
const enabledAgents = computed(() =>
  (store.agents || []).filter((a) => a.enabled !== false && a.key !== 'orchestrator'),
)

const selectedSkillObj = computed(() =>
  enabledSkills.value.find((s) => s.key === store.selectedSkillKey) || null,
)
const selectedAgentObj = computed(() =>
  enabledAgents.value.find((a) => a.key === store.selectedAgentKey) || null,
)
const hasSelection = computed(() => Boolean(selectedSkillObj.value || selectedAgentObj.value))

const buttonLabel = computed(() => {
  if (selectedSkillObj.value && selectedAgentObj.value) {
    return `${selectedSkillObj.value.name} · ${selectedAgentObj.value.name}`
  }
  if (selectedSkillObj.value) return selectedSkillObj.value.name
  if (selectedAgentObj.value) return selectedAgentObj.value.name
  return '技能 / 角色'
})

const buttonTip = computed(() => {
  if (app.readonly) return app.readonlyHint
  if (store.running) return '本轮生成中，完成后可重新选择技能或角色'
  if (hasSelection.value) return `当前已选：${buttonLabel.value}（点击修改）`
  return '一键指定本轮优先使用的 Skill 技能或专家角色（未选则按场景默认绑定 / 自动匹配）'
})

const filteredSkills = computed(() => {
  const q = keyword.value.toLowerCase()
  if (!q) return enabledSkills.value
  return enabledSkills.value.filter((s) =>
    `${s.name} ${s.key} ${s.description || ''}`.toLowerCase().includes(q),
  )
})

const filteredAgents = computed(() => {
  const q = keyword.value.toLowerCase()
  if (!q) return enabledAgents.value
  return enabledAgents.value.filter((a) =>
    `${a.name} ${a.key} ${a.desc || ''}`.toLowerCase().includes(q),
  )
})

function updatePosition() {
  const el = rootEl.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  const vw = window.innerWidth
  const vh = window.innerHeight
  const width = Math.min(410, vw - 24)
  const left = Math.max(12, Math.min(rect.left, vw - width - 12))
  const spaceAbove = rect.top - 68
  const spaceBelow = vh - rect.bottom - 16
  if (spaceAbove >= 280 || spaceAbove >= spaceBelow) {
    const maxH = Math.max(240, Math.min(500, spaceAbove))
    panelStyle.value = {
      position: 'fixed',
      left: `${left}px`,
      bottom: `${vh - rect.top + 8}px`,
      top: 'auto',
      width: `${width}px`,
      maxHeight: `${maxH}px`,
    }
  } else {
    const maxH = Math.max(240, Math.min(500, spaceBelow))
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

async function ensureAssets() {
  if (store.assetsLoaded) {
    store.loadWorkshopAssets(true)
    return
  }
  loading.value = true
  await store.loadWorkshopAssets()
  loading.value = false
}

async function toggle() {
  if (disabled.value) return
  open.value = !open.value
  if (open.value) {
    updatePosition()
    await nextTick()
    updatePosition()
    await ensureAssets()
  }
}

function pickSkill(key) {
  store.setSelectedSkill(store.selectedSkillKey === key ? '' : key)
}

function pickAgent(key) {
  store.setSelectedAgent(store.selectedAgentKey === key ? '' : key)
}

function clearAll() {
  store.clearAssetSelection()
}

function goManage() {
  open.value = false
  router.push('/extensions?tab=assets&sub=bindings')
}

function onDocClick(e) {
  if (!open.value) return
  const inTrigger = rootEl.value && rootEl.value.contains(e.target)
  const inPanel = panelEl.value && panelEl.value.contains(e.target)
  if (!inTrigger && !inPanel) open.value = false
}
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
  try {
    await store.loadWorkshopAssets()
  } catch (e) { /* 静默预取 */ }
})

onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocClick)
  document.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', onResize)
})
</script>

<style scoped>
.sa-menu {
  position: relative;
  display: inline-flex;
}

.trigger-group {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.menu-btn {
  height: 30px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  font-size: 12px;
  font-weight: 600;
  max-width: 210px;
}

.btn-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.menu-btn.open,
.menu-btn.active {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
  color: var(--pitch-700);
}

.clear-chip-btn {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 13px;
  line-height: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.clear-chip-btn:hover {
  background: var(--pitch-100);
}

.caret-ico {
  transition: transform var(--qxc-motion);
  opacity: 0.7;
  flex-shrink: 0;
}
.caret-ico.flipped {
  transform: rotate(180deg);
}

.menu-panel {
  position: fixed;
  z-index: 320;
  width: 410px;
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
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--hairline);
}

.panel-head-title {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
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

.reset-btn {
  flex-shrink: 0;
}

.panel-tools {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.tab-seg {
  align-self: flex-start;
}

.search-input {
  height: 30px;
  font-size: 12px;
}

.selected-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sel-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.25);
  color: var(--pitch-700);
  font-size: 11.5px;
  font-weight: 600;
}
.sel-pill.role {
  background: var(--gold-50);
  border-color: rgba(217, 119, 6, 0.28);
  color: var(--gold-700);
}
.sel-pill button {
  border: none;
  background: transparent;
  color: inherit;
  cursor: pointer;
  padding: 0 2px;
  font-size: 13px;
  line-height: 1;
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

.panel-hint {
  margin: 6px 4px;
  font-size: 12px;
  color: var(--ink-3);
}

.tpl {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: var(--r-md);
  background: transparent;
  text-align: left;
  transition: all var(--qxc-motion);
}

.tpl:hover {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.22);
}

.tpl.picked {
  background: var(--pitch-50);
  border-color: var(--pitch-500);
}

.tpl-ico {
  margin-top: 2px;
  flex-shrink: 0;
}

.tpl-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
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
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.tpl-badge {
  flex-shrink: 0;
  height: 20px;
  padding: 0 8px;
  font-style: normal;
  font-size: 10.5px;
}

.panel-foot-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 4px;
  border-top: 1px solid var(--hairline);
}

.panel-foot {
  font-size: 11px;
  color: var(--ink-3);
}

.link-btn {
  border: none;
  background: transparent;
  color: var(--pitch-700);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.link-btn:hover {
  text-decoration: underline;
}
</style>
