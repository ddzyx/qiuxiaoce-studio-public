/**
 * 球小策 Studio L3 插件前端入口（构建产物 dist/index.js 由本文件打包而来）
 *
 * 所属：plugin-templates/ui-panel/frontend/src/index.js
 * 约定：模块被 Studio 宿主 `import()` 后，自行调用 `window.QXC.registerPanel(slot, component, options)`
 * 完成注册；宿主在 import 之前已注入 window.QXC。插槽名不在宿主清单里的会被忽略并打印提示。
 */
import SidebarPanel from './Panel.vue';
import SettingsSection from './SettingsSection.vue';

const host = window.QXC;

if (host) {
  // 侧栏入口：点开是本插件的整页
  host.registerPanel('sidebar', SidebarPanel, { title: '样例面板', order: 100 });
  // 设置页分区：用户在这里看到本插件的非机密设置
  host.registerPanel('settings.section', SettingsSection, { title: '样例插件设置', order: 100 });
} else {
  // 只在开发者直接在浏览器打开产物时才会走到这里，不是错误
  console.warn('[ui-panel-sample] 未检测到 window.QXC：本模块只能在球小策 Studio 页面内加载。');
}

export { SidebarPanel, SettingsSection };
