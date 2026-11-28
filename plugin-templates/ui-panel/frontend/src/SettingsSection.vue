<!--
  球小策 Studio L3 插件设置页分区（样例）

  所属：plugin-templates/ui-panel/frontend/src/SettingsSection.vue
  职责：在「设置」页展示本插件的非机密设置项与当前生效值，并说明密钥类配置在哪里填。
  注意：插件**不能**读写密钥值，只能引导用户去设置页填写（由 Studio 写入本机凭据文件）。
-->
<template>
  <section class="qxc-sample-settings">
    <h3 class="qxc-sample-settings-title">样例插件设置</h3>

    <dl class="qxc-sample-fields">
      <dt>问候语（greeting）</dt>
      <dd>{{ greeting }}</dd>
      <dt>后端接口</dt>
      <dd><code>GET /api/plugins/{{ pluginId }}/x/hello</code></dd>
      <dt>需要密钥</dt>
      <dd>否（本样例不声明任何密钥）</dd>
    </dl>

    <p v-if="error" class="qxc-sample-settings-error">
      读取失败（{{ error.type }}）：{{ error.fix }}
    </p>

    <p class="qxc-sample-settings-tip">
      设置项由插件的 settings.schema.json 定义，在插件详情页「设置」里修改；
      密钥类配置只由用户填写、插件只能读自己声明的那几个短名，任何情况下都不要把密钥写进插件包。
    </p>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue';

const host = window.QXC;
const pluginId = host?.pluginId || '（未注入）';
const greeting = ref('读取中…');
const error = ref(null);

/** 拉一次 /hello 展示当前生效的问候语（失败时按 {type, fix} 提示处置）。 */
async function load() {
  if (!host) {
    error.value = { type: 'HOST_MISSING', fix: '请在球小策 Studio 的设置页查看，不要在浏览器里直接打开产物' };
    greeting.value = '—';
    return;
  }
  try {
    const data = await host.api.get('/hello');
    greeting.value = data?.greeting || '（未设置，后端回退「你好」）';
  } catch (err) {
    greeting.value = '—';
    error.value = { type: err?.type || 'UNKNOWN', fix: err?.fix || err?.message || '未知错误，请查看插件日志' };
  }
}

onMounted(load);
</script>

<style scoped>
.qxc-sample-settings {
  padding: 12px 16px;
  border-radius: 12px;
  border: 1px solid var(--qxc-border, #e5e7eb);
  background: var(--qxc-bg, #ffffff);
  color: var(--qxc-text, #1f2430);
  font-size: 14px;
}
.qxc-sample-settings-title {
  margin: 0 0 8px;
  font-size: 15px;
  font-weight: 600;
}
.qxc-sample-fields {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 6px 16px;
  margin: 0;
}
.qxc-sample-fields dt {
  color: var(--qxc-muted, #6b7280);
  font-size: 13px;
}
.qxc-sample-fields dd {
  margin: 0;
}
.qxc-sample-settings-error {
  margin: 10px 0 0;
  color: var(--qxc-danger, #b91c1c);
}
.qxc-sample-settings-tip {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--qxc-muted, #6b7280);
}
</style>
