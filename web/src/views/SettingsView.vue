<!--
  设置与备份工作区（SettingsView.vue）

  所属模块：web/src/views/SettingsView.vue
  主要职责：路由 `/settings?tab=llm|datasource|backup|scheduler|doctor`，
           聚合模型网关与外观、数据源与账号、离线备份与云同步、定时任务、系统自检 5 大子面板。
-->
<template>
  <div class="settings-scroll">
    <div class="qxc-page-shell">
      <header class="qxc-page-head">
        <div class="head-brand">
          <QxcIcon name="studio-settings" mount="porcelain" size="24" />
          <div class="head-meta">
            <span class="qxc-kicker">系统设置 · 网关与运维</span>
            <h2 class="qxc-page-title">设置与备份</h2>
            <p class="qxc-page-sub">模型网关与外观 · 数据源与账号 · 离线备份与云同步 · 定时任务 · 系统自检</p>
          </div>
        </div>
        <nav class="qxc-seg-track" role="tablist" aria-label="设置分区">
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

      <LlmGatewayCard v-if="activeTab === 'llm'" />
      <DatasourceAccountCard v-else-if="activeTab === 'datasource'" />
      <BackupSyncCard v-else-if="activeTab === 'backup'" />
      <SchedulerCenterCard v-else-if="activeTab === 'scheduler'" />
      <SystemDoctorCard v-else />
    </div>
  </div>
</template>

<script setup>
/**
 * 设置与备份工作区主视图，同步 URL query `?tab=llm|datasource|backup|scheduler|doctor`。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import QxcIcon from '../components/common/QxcIcon.vue'
import LlmGatewayCard from '../components/settings/LlmGatewayCard.vue'
import DatasourceAccountCard from '../components/settings/DatasourceAccountCard.vue'
import BackupSyncCard from '../components/settings/BackupSyncCard.vue'
import SchedulerCenterCard from '../components/settings/SchedulerCenterCard.vue'
import SystemDoctorCard from '../components/settings/SystemDoctorCard.vue'

const TABS = [
  { key: 'llm', label: '模型与外观', icon: 'studio-cpu' },
  { key: 'datasource', label: '数据源与账号', icon: 'studio-cloud' },
  { key: 'backup', label: '备份与同步', icon: 'studio-sync' },
  { key: 'scheduler', label: '定时任务', icon: 'studio-time' },
  { key: 'doctor', label: '系统自检', icon: 'studio-check' },
]
const VALID_TABS = new Set(TABS.map((t) => t.key))

const route = useRoute()
const router = useRouter()

const activeTab = computed(() => {
  const q = typeof route.query.tab === 'string' ? route.query.tab : ''
  return VALID_TABS.has(q) ? q : 'llm'
})

function switchTab(key) {
  if (key === activeTab.value && route.query.tab === key) return
  router.replace({ query: { ...route.query, tab: key } })
}
</script>

<style scoped>
.settings-scroll {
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
