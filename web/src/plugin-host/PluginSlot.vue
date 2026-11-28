<!--
  插槽渲染组件：把插件注册到某个插槽的面板渲染出来

  所属：web/src/plugin-host。
  用法：宿主页面里放 `<PluginSlot name="session.panel" />` 等；插件通过
  `window.QXC.registerPanel(slot, component, { title, order })` 注册进来，
  按 order 升序渲染（同 order 按标题排）。

  注意：`sidebar` 插槽不是在这里渲染的——侧栏入口需要宿主侧栏的样式与路由链接，
  由 AppLayout 直接读取 hostState.panels.sidebar 渲染（点进去是 `/p/<id>/` 整页）。
-->
<template>
  <div v-if="items.length" class="plugin-slot" :data-slot="name">
    <PluginRuntime
      v-for="item in items"
      :key="`${item.pluginId}:${item.title}`"
      :plugin-id="item.pluginId"
      :component="item.component"
      :title="item.title"
    />
  </div>
</template>

<script setup>
/**
 * 插槽容器。
 * props.name：插槽名，必须是宿主开放的五类之一（见 plugin-host/index.js 的 SLOTS）。
 */
import { computed } from 'vue'
import PluginRuntime from './PluginRuntime.vue'
import { hostState } from './index'

const props = defineProps({
  name: { type: String, required: true },
})

/** 该插槽下已注册的面板（顺序=order 升序，注册时已排好） */
const items = computed(() => hostState.panels[props.name] || [])
</script>

<style scoped>
.plugin-slot {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
</style>
