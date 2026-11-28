/**
 * 球小策 Studio L3 插件前端构建配置（Vite library 模式）
 *
 * 所属：plugin-templates/ui-panel/frontend/vite.config.js
 * 关键约束：
 * - `external: ['vue']`：Vue 由 Studio 宿主经 import map 提供，**绝不要**打进产物（双 Vue 实例会出各种怪问题）；
 * - 产物固定输出单文件 `dist/index.js`（ES Module，样式内联），清单 `components.frontend.entry` 指向它；
 * - 不压缩（minify: false）：产物可读，插件审核与用户自查都能直接看代码，体积对插件来说无所谓。
 */
import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

/**
 * 把 Vite 抽出来的 CSS 内联进 entry chunk。
 *
 * 为什么需要：L3 宿主只加载清单声明的 `frontend/dist/index.js` 一个文件，没有"再加载同目录
 * 的 .css"这一步；SFC 的 scoped 样式默认会被抽成独立文件，不内联就会静默丢失样式。
 * 做法：generateBundle 阶段把 css 资产读出来挂到 entry 代码开头，用 <style> 注入一次。
 */
function qxcInlineCssPlugin(styleId) {
  return {
    name: 'qxc-inline-css',
    enforce: 'post',
    generateBundle(_options, bundle) {
      const cssFiles = Object.keys(bundle).filter((name) => name.endsWith('.css'));
      if (!cssFiles.length) {
        return;
      }
      const css = cssFiles.map((name) => String(bundle[name].source ?? '')).join('\n');
      for (const name of cssFiles) {
        delete bundle[name];
      }
      const entry = Object.values(bundle).find((item) => item.type === 'chunk' && item.isEntry);
      if (!entry) {
        return;
      }
      const inject =
        `// 样式内联：宿主只加载本文件，模块求值时把插件样式注入一次（不覆盖宿主全局样式）\n` +
        `const __qxcPluginCss = ${JSON.stringify(css)};\n` +
        `if (typeof document !== 'undefined') {\n` +
        `  const __qxcStyleId = ${JSON.stringify(styleId)};\n` +
        `  const __qxcOld = document.getElementById(__qxcStyleId);\n` +
        `  if (__qxcOld) __qxcOld.remove();\n` +
        `  const __qxcStyle = document.createElement('style');\n` +
        `  __qxcStyle.id = __qxcStyleId;\n` +
        `  __qxcStyle.textContent = __qxcPluginCss;\n` +
        `  document.head.appendChild(__qxcStyle);\n` +
        `}\n`;
      // 插到前导 import 之后（import 必须保持在模块顶部区域，避免刀切到 import 声明中间）
      const leadingImports = entry.code.match(/^(?:import[^\n]*\n)+/);
      entry.code = leadingImports
        ? leadingImports[0] + inject + entry.code.slice(leadingImports[0].length)
        : inject + entry.code;
    },
  };
}

export default defineConfig({
  plugins: [vue(), qxcInlineCssPlugin('qxc-plugin-ui-panel-sample-styles')],
  build: {
    lib: {
      entry: 'src/index.js',
      formats: ['es'],
      fileName: () => 'index.js',
    },
    outDir: 'dist',
    emptyOutDir: true,
    target: 'es2020',
    minify: false,
    rollupOptions: {
      external: ['vue'],
    },
  },
});
