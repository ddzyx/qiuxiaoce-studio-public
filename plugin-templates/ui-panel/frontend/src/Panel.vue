<!--
  球小策 Studio L3 插件侧栏面板（样例）

  所属：plugin-templates/ui-panel/frontend/src/Panel.vue
  职责：通过 window.QXC.api（自动带 /api/plugins/<id>/x 前缀）读后端 /hello，展示问候语。
  样式只作用于本组件根节点（scoped），遵守宿主浅色基线，颜色全部用 CSS 变量兜底，不覆盖宿主全局样式。
-->
<template>
  <section class="qxc-sample-panel">
    <header class="qxc-sample-header">
      <h2 class="qxc-sample-title">样例插件面板</h2>
      <span class="qxc-sample-badge">{{ pluginId }}</span>
    </header>

    <p class="qxc-sample-line">后端问候语：<strong>{{ greeting }}</strong></p>

    <p v-if="error" class="qxc-sample-error">
      读取失败（{{ error.type }}）：{{ error.fix }}
    </p>

    <div class="qxc-sample-actions">
      <button class="qxc-sample-btn" type="button" @click="load">重新读取</button>
      <button class="qxc-sample-btn qxc-sample-btn--ghost" type="button" @click="notify">发一条通知</button>
    </div>

    <p class="qxc-sample-meta">主题：{{ scheme }} ｜ Studio 版本：{{ version }}</p>
    <p class="qxc-sample-tip">
      面板数据来自本插件的后端接口（GET /api/plugins/{{ pluginId }}/x/hello）；
      问候语在「设置 → 插件」里改，改完点上面的按钮刷新。
    </p>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue';

// 宿主注入的全局对象；缺失时给出可读提示而不是白屏崩溃
const host = window.QXC;
const pluginId = host?.pluginId || '（未注入）';
const version = host?.version || '未知';
const greeting = ref('读取中…');
const error = ref(null);
const scheme = ref(host?.theme?.scheme || 'light');

/** 读后端 /hello：成功取 data.greeting，失败按 {type, fix} 展示给用户（不要自己解析响应体）。 */
async function load() {
  error.value = null;
  greeting.value = '读取中…';
  if (!host) {
    error.value = { type: 'HOST_MISSING', fix: '请在球小策 Studio 的插件页打开本面板，不要在浏览器里直接打开 dist/index.js' };
    greeting.value = '—';
    return;
  }
  try {
    const data = await host.api.get('/hello');
    greeting.value = data?.greeting || '（后端没有返回 greeting）';
  } catch (err) {
    greeting.value = '—';
    error.value = { type: err?.type || 'UNKNOWN', fix: err?.fix || err?.message || '未知错误，请查看插件日志' };
  }
}

/** 演示宿主通知能力（右下角弹窗 + 提示音）。 */
function notify() {
  host?.notify?.('样例插件', '这是一条来自插件的通知', 'success');
}

onMounted(() => {
  load();
  // 主题变化时同步展示（取消订阅由宿主在卸载时统一处理）
  host?.theme?.onChange?.((theme) => {
    scheme.value = theme.scheme;
  });
});
</script>

<style scoped>
.qxc-sample-panel {
  padding: 16px;
  border-radius: 12px;
  background: var(--qxc-bg, #ffffff);
  color: var(--qxc-text, #1f2430);
  border: 1px solid var(--qxc-border, #e5e7eb);
  font-size: 14px;
  line-height: 1.6;
}
.qxc-sample-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.qxc-sample-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}
.qxc-sample-badge {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--qxc-badge-bg, #eef2ff);
  color: var(--qxc-primary, #4f46e5);
}
.qxc-sample-line {
  margin: 6px 0;
}
.qxc-sample-error {
  margin: 8px 0;
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--qxc-danger-bg, #fef2f2);
  color: var(--qxc-danger, #b91c1c);
}
.qxc-sample-actions {
  display: flex;
  gap: 8px;
  margin: 12px 0;
}
.qxc-sample-btn {
  padding: 6px 14px;
  border-radius: 8px;
  border: 1px solid var(--qxc-primary, #4f46e5);
  background: var(--qxc-primary, #4f46e5);
  color: #ffffff;
  cursor: pointer;
  font-size: 14px;
}
.qxc-sample-btn--ghost {
  background: transparent;
  color: var(--qxc-primary, #4f46e5);
}
.qxc-sample-meta {
  margin: 4px 0;
  font-size: 12px;
  color: var(--qxc-muted, #6b7280);
}
.qxc-sample-tip {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--qxc-muted, #6b7280);
}
</style>
