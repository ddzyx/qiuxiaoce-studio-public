<!--
  内置 AI 管家全局抽屉（AiButlerDrawer.vue · V5 绿茵精工版）

  所属模块：web/src/components/common。
  职责：在任意页面随时滑出快捷排障抽屉，并支持一键在左侧「AI 管家」整页中打开。
-->
<template>
  <Teleport to="body">
    <div v-if="ops.drawerOpen" class="butler-mask" @click.self="ops.closeDrawer()">
      <aside class="butler-drawer" role="dialog" aria-modal="true" aria-label="AI 管家">
        <AiButlerWorkspace
          layout="drawer"
          @close="ops.closeDrawer()"
          @open-full-page="openFullPage"
        />
      </aside>
    </div>
  </Teleport>
</template>

<script setup>
import { useRouter } from 'vue-router'
import AiButlerWorkspace from '../ops/AiButlerWorkspace.vue'
import { useOpsStore } from '../../stores/ops'

const ops = useOpsStore()
const router = useRouter()

function openFullPage() {
  const tab = ops.activeTab || 'chat'
  ops.closeDrawer()
  router.push({ path: '/ops', query: { tab } })
}
</script>

<style scoped>
.butler-mask {
  position: fixed;
  inset: 0;
  z-index: 1200;
  background: rgba(11, 22, 35, 0.36);
  backdrop-filter: blur(4px);
  display: flex;
  justify-content: flex-end;
}
.butler-drawer {
  width: min(760px, 100vw);
  height: 100%;
  border-left: 1px solid var(--hairline);
  box-shadow: -14px 0 42px rgba(11, 22, 35, 0.16);
  overflow: hidden;
}
</style>
