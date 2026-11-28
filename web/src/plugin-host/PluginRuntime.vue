<!--
  插件组件运行时包装（window.QXC 切换 + 错误边界）

  所属：web/src/plugin-host。
  职责：
  1. 渲染插件面板/页面前把 window.QXC 切回**该插件**的宿主对象——插件的 SFC 在 setup 里
     会读 window.QXC（`const host = window.QXC`），多插件共存时不能串号；
  2. 插件组件抛错时只在本区域显示错误提示（ErrorNotice 可「复制给 AI」），
     绝不冒泡影响宿主主界面。
-->
<template>
  <div class="plugin-runtime">
    <ErrorNotice
      v-if="failure"
      compact
      :error="failure"
      :title="`插件「${title || pluginId}」的面板出错了`"
    />
    <component :is="renderer" v-else />
  </div>
</template>

<script setup>
/**
 * 单块插件组件的运行时容器。
 * props:
 * - pluginId：插件 id（决定注入哪个宿主对象、错误提示归属）
 * - component：Vue 组件（插件的 SFC 编译产物）
 * - title：展示名（错误提示里用）
 */
import { defineComponent, h, onErrorCaptured, ref } from 'vue'
import ErrorNotice from '../components/common/ErrorNotice.vue'
import { hostFor } from './index'

const props = defineProps({
  pluginId: { type: String, default: '' },
  component: { type: [Object, Function], default: null },
  title: { type: String, default: '' },
})

/** 插件组件抛出的错误（有值时只显示提示，不再渲染插件） */
const failure = ref(null)

onErrorCaptured((err) => {
  failure.value = {
    type: 'PLUGIN_PANEL_FAILED',
    msg: `插件「${props.title || props.pluginId}」的面板渲染失败：${err?.message || err}`,
    fix:
      '该插件的前端代码有缺陷（宿主已隔离，其它页面不受影响）。到「插件」页卸载或更新该插件版本；' +
      '开发者可打开浏览器控制台看堆栈、并检查是否把 Vue 打进了产物（必须 external：vue 由宿主经 import map 提供）。',
  }
  console.warn(`[QXC] 插件 ${props.pluginId} 的面板渲染失败`, err)
  return false
})

/**
 * 真正的渲染器：每帧渲染前切回该插件的 window.QXC，再渲染插件组件。
 */
const renderer = defineComponent({
  name: 'QxcPluginPanelRenderer',
  setup() {
    // 渲染函数里赋值：紧接着的 patch 会同步执行插件组件的 setup，读到的是这份宿主对象
    return () => {
      window.QXC = hostFor(props.pluginId)
      return props.component ? h(props.component) : null
    }
  },
})
</script>

<style scoped>
.plugin-runtime {
  display: block;
  min-width: 0;
}
</style>
