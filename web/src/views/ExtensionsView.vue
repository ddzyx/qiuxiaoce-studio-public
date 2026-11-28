<!--
  扩展与工坊工作区（ExtensionsView.vue）

  所属模块：web/src/views/ExtensionsView.vue
  主要职责：合并原「能力工坊」与「插件管理」，按 4 个独立标签页承接：
           报告模板与 Prompt、Skill/角色/规则、已装插件与商店、打包与投稿；
           路由 `/extensions?tab=prompts|assets|plugins|pack`。
-->
<template>
  <div class="ext-scroll">
    <div class="qxc-page-shell">
      <header class="qxc-page-head">
        <div class="head-brand">
          <QxcIcon name="nav-tools" mount="porcelain" size="24" />
          <div class="head-meta">
            <span class="qxc-kicker">工坊与插件 · 能力与扩展</span>
            <h2 class="qxc-page-title">工坊与插件</h2>
            <p class="qxc-page-sub">报告模板与 Prompt · Skill / Agent 角色 · 已装插件与商店 · 一键打包与投稿</p>
          </div>
        </div>
        <nav class="qxc-seg-track" role="tablist" aria-label="工坊与插件分区">
          <button
            v-for="t in TABS"
            :key="t.key"
            class="qxc-seg-btn"
            :class="{ 'is-active': activeTab === t.key }"
            type="button"
            role="tab"
            :aria-selected="activeTab === t.key"
            @click="switchTab(t.key)"
          >
            <QxcIcon :name="t.icon" size="14" />
            <span>{{ t.label }}</span>
          </button>
        </nav>
      </header>

      <ReportPromptsTab v-if="activeTab === 'prompts'" />
      <SkillsAgentsTab v-else-if="activeTab === 'assets'" />
      <PluginsStoreTab v-else-if="activeTab === 'plugins'" />
      <PackSubmitTab v-else />
    </div>
  </div>
</template>

<script setup>
/**
 * 工坊与插件工作区主视图，同步 URL query `?tab=prompts|assets|plugins|pack`。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import QxcIcon from '../components/common/QxcIcon.vue'
import ReportPromptsTab from '../components/extensions/ReportPromptsTab.vue'
import SkillsAgentsTab from '../components/extensions/SkillsAgentsTab.vue'
import PluginsStoreTab from '../components/extensions/PluginsStoreTab.vue'
import PackSubmitTab from '../components/extensions/PackSubmitTab.vue'

const TABS = [
  { key: 'prompts', label: '模板与 Prompt', icon: 'studio-file' },
  { key: 'assets', label: 'Skill 与角色', icon: 'nav-tools' },
  { key: 'plugins', label: '插件与商店', icon: 'studio-shop' },
  { key: 'pack', label: '打包与投稿', icon: 'studio-rocket' },
]
const VALID_TABS = new Set(TABS.map((t) => t.key))

const route = useRoute()
const router = useRouter()

const activeTab = computed(() => {
  const q = typeof route.query.tab === 'string' ? route.query.tab : ''
  if (VALID_TABS.has(q)) return q
  if (q === 'skills' || q === 'agents' || q === 'rules') return 'assets'
  if (q === 'report-prompts') return 'prompts'
  return 'prompts'
})

function switchTab(key) {
  if (key === activeTab.value && route.query.tab === key) return
  router.replace({ query: { ...route.query, tab: key } })
}
</script>

<style scoped>
.ext-scroll {
  height: 100%;
  overflow-y: auto;
}
.head-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}
.head-meta {
  min-width: 0;
}
</style>
