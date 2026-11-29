<!--
  插件整页容器（路由 /p/<插件 id>/<插件内路径>）

  所属模块：web/src/views/PluginPageView.vue
  主要职责：渲染 L3 插件注册的整页——侧栏入口点进来就是 `/p/<id>/`（渲染该插件注册到 sidebar
           插槽的面板），插件也可以用 `window.QXC.registerRoute('/report', C)` 声明 `'/p/<id>/report'`。
           出错只在本页显示：插件前端加载失败 → 提示条；路径不存在 → 空态。
-->
<template>
  <div class="plugin-scroll">
    <div class="qxc-page-shell">
      <header class="qxc-page-head">
        <div class="head-brand">
          <QxcIcon name="studio-shop" mount="porcelain" size="24" />
          <div class="head-meta">
            <span class="qxc-kicker">插件扩展页面</span>
            <h2 class="qxc-page-title">{{ title }}</h2>
            <p class="qxc-page-sub">插件页面 · <code>{{ pluginId }}</code> · L3 界面扩展与主工作台同源运行、拥有完整工作台接口权限，请仅对受信任插件启用</p>
          </div>
        </div>
        <button class="qxc-btn qxc-btn-ghost" type="button" @click="router.push('/extensions?tab=plugins')">
          <QxcIcon name="nav-tools" size="15" />
          <span>插件管理</span>
        </button>
      </header>

      <ErrorNotice
        v-if="loadError"
        :error="loadError"
        title="该插件的前端没有加载成功"
      />

      <section v-else-if="target" class="qxc-card plugin-host-card">
        <PluginRuntime :plugin-id="pluginId" :component="target.component" :title="title" />
      </section>

      <div v-else class="qxc-card empty-state">
        <QxcIcon name="studio-shop" mount="tinted" size="28" />
        <span class="es-title">{{ registered.length ? '该插件没有这个页面' : '插件没有提供页面' }}</span>
        <span class="es-desc">
          {{ registered.length
            ? `已注册的页面：${registered.join('、')}`
            : '该插件只提供插槽面板，没有注册整页；侧栏入口会显示它注册到 sidebar 的面板。' }}
        </span>
        <button class="qxc-btn qxc-btn-primary es-act" type="button" @click="router.push('/extensions?tab=plugins')">
          <QxcIcon name="nav-tools" size="14" />
          <span>回插件页</span>
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 插件整页视图：解析 `/p/:pluginId/:subpath?`，挑出要渲染的组件。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import QxcIcon from '../components/common/QxcIcon.vue'
import ErrorNotice from '../components/common/ErrorNotice.vue'
import PluginRuntime from '../plugin-host/PluginRuntime.vue'
import { hostState } from '../plugin-host/index'

const route = useRoute()
const router = useRouter()

/** 插件 id（路由参数） */
const pluginId = computed(() => String(route.params.pluginId || ''))
/** 插件内的子路径（可能为空：表示侧栏面板整页） */
const subPath = computed(() => {
  const raw = route.params.subpath
  const text = Array.isArray(raw) ? raw.join('/') : String(raw || '')
  return text.replace(/^\/+|\/+$/g, '')
})
/** 当前路径对应已注册的路由/面板 */
const target = computed(() => {
  const key = subPath.value ? `/p/${pluginId.value}/${subPath.value}` : `/p/${pluginId.value}/`
  return hostState.routes[key] || hostState.routes[key.replace(/\/$/, '')] || sidebarPanel.value
})
/** 该插件注册到 sidebar 的面板（整页的默认内容） */
const sidebarPanel = computed(() => {
  const list = hostState.panels.sidebar || []
  const hit = list.find((item) => item.pluginId === pluginId.value)
  return hit ? { component: hit.component, title: hit.title } : null
})
/** 该插件的前端加载错误（有值时不再渲染插件内容） */
const loadError = computed(() => hostState.errors[pluginId.value] || null)
/** 标题：面板标题优先，其次插件 id */
const title = computed(() => target.value?.title || pluginId.value || '插件页面')
/** 该插件已注册的整页路径（空态提示里列出） */
const registered = computed(() =>
  Object.keys(hostState.routes).filter((p) => p.startsWith(`/p/${pluginId.value}/`)),
)
</script>

<style scoped>
.plugin-scroll {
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
.plugin-host-card {
  padding: 20px;
}
.empty-state {
  margin-top: 8px;
}
</style>
