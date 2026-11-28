<!--
  独立「AI 管家」工作区页（/ops · 左侧主导航直达）。
-->
<template>
  <div class="ops-view">
    <AiButlerWorkspace layout="page" :tab="routeTab" @tab-change="onTabChange" />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AiButlerWorkspace from '../components/ops/AiButlerWorkspace.vue'

const route = useRoute()
const router = useRouter()

const VALID_TABS = new Set(['chat', 'kb', 'keepalive', 'external'])
const routeTab = computed(() => {
  const t = String(route.query?.tab || '').trim()
  return VALID_TABS.has(t) ? t : ''
})

function onTabChange(tabId) {
  if (tabId && VALID_TABS.has(tabId)) {
    router.replace({ path: '/ops', query: { tab: tabId } })
  }
}
</script>

<style scoped>
.ops-view {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
</style>
