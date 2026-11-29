/**
 * 路由表：核心工作区 + 二次开发指南 + 插件整页 + 旧路径兼容重定向。
 */
import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/', redirect: '/chat' },
  {
    path: '/chat',
    name: 'chat',
    component: () => import('../views/ChatView.vue'),
    meta: { title: '推演工作区' },
  },
  {
    path: '/data',
    name: 'data',
    component: () => import('../views/DataView.vue'),
    meta: { title: '数据与情报' },
  },
  {
    path: '/review',
    name: 'review',
    component: () => import('../views/ReviewView.vue'),
    meta: { title: '复盘与账本' },
  },
  {
    path: '/extensions',
    name: 'extensions',
    component: () => import('../views/ExtensionsView.vue'),
    meta: { title: '工坊与插件' },
  },
  {
    path: '/ops',
    name: 'ops',
    component: () => import('../views/OpsView.vue'),
    meta: { title: 'AI 管家' },
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('../views/SettingsView.vue'),
    meta: { title: '系统设置' },
  },
  {
    path: '/dev-guide',
    name: 'dev-guide',
    component: () => import('../views/DevGuideView.vue'),
    meta: { title: '二次开发' },
  },
  { path: '/dev', redirect: '/dev-guide' },
  {
    // L3 插件整页：/p/<插件 id>/<插件内路径>（空路径 = 该插件注册到 sidebar 的面板）
    path: '/p/:pluginId/:subpath(.*)*',
    name: 'plugin-page',
    component: () => import('../views/PluginPageView.vue'),
    meta: { title: '插件页面' },
  },

  // ---- 兼容重定向（保留历史入口与旧书签可达） ----
  { path: '/data/import', redirect: '/data?tab=import' },
  { path: '/materials', redirect: '/data?tab=materials' },
  { path: '/workshop', redirect: '/extensions?tab=prompts' },
  { path: '/plugins', redirect: '/extensions?tab=plugins' },
  { path: '/today', redirect: '/chat' },
  { path: '/dashboard', redirect: '/data' },
  { path: '/help', redirect: '/chat' },
  { path: '/pair', redirect: '/chat' },

  // 兜底：未知路径回推演工作区
  { path: '/:pathMatch(.*)*', redirect: '/chat' },
]

// 路由基址跟随 Vite 的 BASE_URL
const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL || '/'),
  routes,
})

// 文档标题联动：视图名 — 球小策 Studio
router.afterEach((to) => {
  document.title = to.meta?.title
    ? `${to.meta.title} — 球小策 Studio`
    : '球小策 Studio'
})

export default router
