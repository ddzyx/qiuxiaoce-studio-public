<!--
  数据与情报工作区（DataView.vue）
  所属模块：web/src/views
  主要职责：承载「赛事库 / 智能清洗导入 / 自定义字段 / 材料情报库」4 个子工作区，并同步路由 ?tab=... 参数与主数据源状态。
-->
<template>
  <div class="dataview-scroll">
    <div class="qxc-page-shell">
      <header class="qxc-page-head">
        <div class="dv-head-left">
          <div class="dv-title-row">
            <QxcIcon name="nav-stats" :size="22" mount="porcelain" />
            <div>
              <span class="qxc-kicker">数据与情报引擎</span>
              <h2 class="qxc-page-title">数据与情报</h2>
            </div>
          </div>
          <p class="qxc-page-sub">
            赛事库 · 本地标准库与缓存 · 智能清洗导入 · 自定义字段口径 · 材料情报库
          </p>
          <div class="dv-source-row">
            <span class="qxc-pill emerald">
              <QxcIcon name="studio-database" :size="12" />
              当前主数据源：<b>{{ primarySource || '暂无' }}</b>
            </span>
            <span v-if="sourcePrefixes" class="qxc-pill slate tabular">
              前缀 {{ sourcePrefixes }}
            </span>
            <a class="dv-source-link" href="#" @click.prevent="router.push('/settings?tab=datasource')">
              <QxcIcon name="studio-settings" :size="13" />
              调整数据源
            </a>
          </div>
        </div>

        <nav class="qxc-seg-track" role="tablist" aria-label="数据与情报子工作区">
          <button
            v-for="t in tabs"
            :key="t.key"
            type="button"
            role="tab"
            :aria-selected="activeTab === t.key"
            class="qxc-seg-btn"
            :class="{ 'is-active': activeTab === t.key }"
            @click="switchTab(t.key)"
          >
            <QxcIcon :name="t.icon" :size="14" />
            <span>{{ t.name }}</span>
          </button>
        </nav>
      </header>

      <div class="dv-tab-content">
        <FixturesExplorer v-if="activeTab === 'explorer'" :is-metered="isMetered" />
        <DataCachePolicyPanel v-else-if="activeTab === 'cache'" />
        <SmartImportWizard v-else-if="activeTab === 'import'" />
        <CustomFieldDefsPanel v-else-if="activeTab === 'fields'" />
        <MaterialsLibrary v-else-if="activeTab === 'materials'" />
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 数据与情报工作区（DataView.vue）。
 * 同步 4 个子 Tab（?tab=explorer|import|fields|materials），展示主数据源状态并挂载对应子面板。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api/client'
import QxcIcon from '../components/common/QxcIcon.vue'
import FixturesExplorer from '../components/data/FixturesExplorer.vue'
import DataCachePolicyPanel from '../components/data/DataCachePolicyPanel.vue'
import SmartImportWizard from '../components/data/SmartImportWizard.vue'
import CustomFieldDefsPanel from '../components/data/CustomFieldDefsPanel.vue'
import MaterialsLibrary from '../components/data/MaterialsLibrary.vue'

const route = useRoute()
const router = useRouter()

const tabs = [
  { key: 'explorer', name: '赛事库', icon: 'nav-matches' },
  { key: 'cache', name: '标准库与缓存', icon: 'studio-database' },
  { key: 'import', name: '智能清洗导入', icon: 'studio-upload' },
  { key: 'fields', name: '自定义字段', icon: 'studio-list' },
  { key: 'materials', name: '材料情报库', icon: 'studio-folder' },
]

const VALID_TABS = new Set(tabs.map((t) => t.key))

const activeTab = computed(() => {
  const q = String(route.query.tab || '').trim()
  return VALID_TABS.has(q) ? q : 'explorer'
})

function switchTab(key) {
  if (!VALID_TABS.has(key)) return
  router.replace({ path: '/data', query: { ...route.query, tab: key } })
}

const primarySource = ref('')
const sourcePrefixes = ref('')
const isMetered = ref(false)

async function loadSources() {
  try {
    const data = await api.get('/api/data/sources')
    const enabled = (data && data.enabled) || []
    const sources = (data && data.sources) || []
    const primary = sources.find((s) => s.id === (data && data.primary)) || sources[0]
    primarySource.value = primary ? (primary.name || primary.source || primary.id) : (enabled[0] || '')
    isMetered.value = Boolean(primary?.metered)
    const prefixes = sources.map((s) => s.prefix).filter(Boolean)
    sourcePrefixes.value = prefixes.join(' / ')
  } catch {
    primarySource.value = ''
    sourcePrefixes.value = ''
    isMetered.value = false
  }
}

onMounted(loadSources)
</script>

<style scoped>
.dataview-scroll {
  height: 100%;
  overflow-y: auto;
  box-sizing: border-box;
}

.dv-head-left {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dv-title-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.dv-source-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 2px;
}

.dv-source-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--pitch-700);
  text-decoration: none;
  padding: 2px 8px;
  border-radius: var(--r-pill);
  transition: background-color var(--qxc-motion), color var(--qxc-motion);
}

.dv-source-link:hover {
  background: var(--pitch-50);
  color: var(--pitch-800);
  text-decoration: none;
}

.qxc-pill.slate {
  background: var(--surface-2);
  color: var(--ink-2);
  border-color: var(--hairline);
}

.dv-tab-content {
  margin-top: 4px;
}
</style>
