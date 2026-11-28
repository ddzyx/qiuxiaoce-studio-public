/**
 * 球小策 Studio 前端入口：装配 Vue / Pinia / Router（V5 绿茵精工浅色主题）。
 *
 * 启动顺序：Pinia → 读运行模式（GET /api/system/mode）→ Router → 挂载 → L3 插件宿主。
 * 视觉体系：V5 绿茵精工（Pitch Precision）设计令牌 + 自有 V2 宝石面性渐变 SVG 图标体系（零外部 CDN）。
 * 读模式失败不阻塞启动，按完整模式继续（写操作由后端正常响应）。
 */
import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import { useAppStore } from './stores/app'
import { installPluginHost } from './plugin-host/index.js'
import './styles/theme.css'

async function bootstrap() {
  const app = createApp(App)
  app.use(createPinia())

  const appStore = useAppStore()
  await appStore.loadMode()

  app.use(router)
  app.mount('#app')

  // L3 插件前端宿主：注入 window.QXC、加载已启用插件的前端产物、启动插件通知轮询。
  // 不 await：插件加载慢或失败都不能拖住首屏；失败只在「工坊与插件」页展示原因。
  if (!appStore.readonly) {
    installPluginHost().catch((e) => console.warn('[QXC] 插件宿主未启动', e))
  }
}

bootstrap()
