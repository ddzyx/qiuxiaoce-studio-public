import { ref, onMounted, openBlock, createElementBlock, createElementVNode, toDisplayString, unref, createTextVNode, createCommentVNode } from "vue";
// 样式内联：宿主只加载本文件，模块求值时把插件样式注入一次（不覆盖宿主全局样式）
const __qxcPluginCss = "\n.qxc-sample-panel[data-v-8ace507e] {\n  padding: 16px;\n  border-radius: 12px;\n  background: var(--qxc-bg, #ffffff);\n  color: var(--qxc-text, #1f2430);\n  border: 1px solid var(--qxc-border, #e5e7eb);\n  font-size: 14px;\n  line-height: 1.6;\n}\n.qxc-sample-header[data-v-8ace507e] {\n  display: flex;\n  align-items: center;\n  gap: 8px;\n  margin-bottom: 8px;\n}\n.qxc-sample-title[data-v-8ace507e] {\n  margin: 0;\n  font-size: 16px;\n  font-weight: 600;\n}\n.qxc-sample-badge[data-v-8ace507e] {\n  font-size: 12px;\n  padding: 2px 8px;\n  border-radius: 999px;\n  background: var(--qxc-badge-bg, #eef2ff);\n  color: var(--qxc-primary, #4f46e5);\n}\n.qxc-sample-line[data-v-8ace507e] {\n  margin: 6px 0;\n}\n.qxc-sample-error[data-v-8ace507e] {\n  margin: 8px 0;\n  padding: 8px 12px;\n  border-radius: 8px;\n  background: var(--qxc-danger-bg, #fef2f2);\n  color: var(--qxc-danger, #b91c1c);\n}\n.qxc-sample-actions[data-v-8ace507e] {\n  display: flex;\n  gap: 8px;\n  margin: 12px 0;\n}\n.qxc-sample-btn[data-v-8ace507e] {\n  padding: 6px 14px;\n  border-radius: 8px;\n  border: 1px solid var(--qxc-primary, #4f46e5);\n  background: var(--qxc-primary, #4f46e5);\n  color: #ffffff;\n  cursor: pointer;\n  font-size: 14px;\n}\n.qxc-sample-btn--ghost[data-v-8ace507e] {\n  background: transparent;\n  color: var(--qxc-primary, #4f46e5);\n}\n.qxc-sample-meta[data-v-8ace507e] {\n  margin: 4px 0;\n  font-size: 12px;\n  color: var(--qxc-muted, #6b7280);\n}\n.qxc-sample-tip[data-v-8ace507e] {\n  margin: 8px 0 0;\n  font-size: 12px;\n  color: var(--qxc-muted, #6b7280);\n}\n\n.qxc-sample-settings[data-v-51755bc9] {\n  padding: 12px 16px;\n  border-radius: 12px;\n  border: 1px solid var(--qxc-border, #e5e7eb);\n  background: var(--qxc-bg, #ffffff);\n  color: var(--qxc-text, #1f2430);\n  font-size: 14px;\n}\n.qxc-sample-settings-title[data-v-51755bc9] {\n  margin: 0 0 8px;\n  font-size: 15px;\n  font-weight: 600;\n}\n.qxc-sample-fields[data-v-51755bc9] {\n  display: grid;\n  grid-template-columns: max-content 1fr;\n  gap: 6px 16px;\n  margin: 0;\n}\n.qxc-sample-fields dt[data-v-51755bc9] {\n  color: var(--qxc-muted, #6b7280);\n  font-size: 13px;\n}\n.qxc-sample-fields dd[data-v-51755bc9] {\n  margin: 0;\n}\n.qxc-sample-settings-error[data-v-51755bc9] {\n  margin: 10px 0 0;\n  color: var(--qxc-danger, #b91c1c);\n}\n.qxc-sample-settings-tip[data-v-51755bc9] {\n  margin: 10px 0 0;\n  font-size: 12px;\n  color: var(--qxc-muted, #6b7280);\n}\n";
if (typeof document !== 'undefined') {
  const __qxcStyleId = "qxc-plugin-ui-panel-sample-styles";
  const __qxcOld = document.getElementById(__qxcStyleId);
  if (__qxcOld) __qxcOld.remove();
  const __qxcStyle = document.createElement('style');
  __qxcStyle.id = __qxcStyleId;
  __qxcStyle.textContent = __qxcPluginCss;
  document.head.appendChild(__qxcStyle);
}
const _export_sfc = (sfc, props) => {
  const target = sfc.__vccOpts || sfc;
  for (const [key, val] of props) {
    target[key] = val;
  }
  return target;
};
const _hoisted_1$1 = { class: "qxc-sample-panel" };
const _hoisted_2$1 = { class: "qxc-sample-header" };
const _hoisted_3$1 = { class: "qxc-sample-badge" };
const _hoisted_4 = { class: "qxc-sample-line" };
const _hoisted_5 = {
  key: 0,
  class: "qxc-sample-error"
};
const _hoisted_6 = { class: "qxc-sample-meta" };
const _hoisted_7 = { class: "qxc-sample-tip" };
const _sfc_main$1 = {
  __name: "Panel",
  setup(__props) {
    const host2 = window.QXC;
    const pluginId = host2?.pluginId || "（未注入）";
    const version = host2?.version || "未知";
    const greeting = ref("读取中…");
    const error = ref(null);
    const scheme = ref(host2?.theme?.scheme || "light");
    async function load() {
      error.value = null;
      greeting.value = "读取中…";
      if (!host2) {
        error.value = { type: "HOST_MISSING", fix: "请在球小策 Studio 的插件页打开本面板，不要在浏览器里直接打开 dist/index.js" };
        greeting.value = "—";
        return;
      }
      try {
        const data = await host2.api.get("/hello");
        greeting.value = data?.greeting || "（后端没有返回 greeting）";
      } catch (err) {
        greeting.value = "—";
        error.value = { type: err?.type || "UNKNOWN", fix: err?.fix || err?.message || "未知错误，请查看插件日志" };
      }
    }
    function notify() {
      host2?.notify?.("样例插件", "这是一条来自插件的通知", "success");
    }
    onMounted(() => {
      load();
      host2?.theme?.onChange?.((theme) => {
        scheme.value = theme.scheme;
      });
    });
    return (_ctx, _cache) => {
      return openBlock(), createElementBlock("section", _hoisted_1$1, [
        createElementVNode("header", _hoisted_2$1, [
          _cache[0] || (_cache[0] = createElementVNode("h2", { class: "qxc-sample-title" }, "样例插件面板", -1)),
          createElementVNode("span", _hoisted_3$1, toDisplayString(unref(pluginId)), 1)
        ]),
        createElementVNode("p", _hoisted_4, [
          _cache[1] || (_cache[1] = createTextVNode("后端问候语：", -1)),
          createElementVNode("strong", null, toDisplayString(greeting.value), 1)
        ]),
        error.value ? (openBlock(), createElementBlock("p", _hoisted_5, " 读取失败（" + toDisplayString(error.value.type) + "）：" + toDisplayString(error.value.fix), 1)) : createCommentVNode("", true),
        createElementVNode("div", { class: "qxc-sample-actions" }, [
          createElementVNode("button", {
            class: "qxc-sample-btn",
            type: "button",
            onClick: load
          }, "重新读取"),
          createElementVNode("button", {
            class: "qxc-sample-btn qxc-sample-btn--ghost",
            type: "button",
            onClick: notify
          }, "发一条通知")
        ]),
        createElementVNode("p", _hoisted_6, "主题：" + toDisplayString(scheme.value) + " ｜ Studio 版本：" + toDisplayString(unref(version)), 1),
        createElementVNode("p", _hoisted_7, " 面板数据来自本插件的后端接口（GET /api/plugins/" + toDisplayString(unref(pluginId)) + "/x/hello）； 问候语在「设置 → 插件」里改，改完点上面的按钮刷新。 ", 1)
      ]);
    };
  }
};
const SidebarPanel = /* @__PURE__ */ _export_sfc(_sfc_main$1, [["__scopeId", "data-v-8ace507e"]]);
const _hoisted_1 = { class: "qxc-sample-settings" };
const _hoisted_2 = { class: "qxc-sample-fields" };
const _hoisted_3 = {
  key: 0,
  class: "qxc-sample-settings-error"
};
const _sfc_main = {
  __name: "SettingsSection",
  setup(__props) {
    const host2 = window.QXC;
    const pluginId = host2?.pluginId || "（未注入）";
    const greeting = ref("读取中…");
    const error = ref(null);
    async function load() {
      if (!host2) {
        error.value = { type: "HOST_MISSING", fix: "请在球小策 Studio 的设置页查看，不要在浏览器里直接打开产物" };
        greeting.value = "—";
        return;
      }
      try {
        const data = await host2.api.get("/hello");
        greeting.value = data?.greeting || "（未设置，后端回退「你好」）";
      } catch (err) {
        greeting.value = "—";
        error.value = { type: err?.type || "UNKNOWN", fix: err?.fix || err?.message || "未知错误，请查看插件日志" };
      }
    }
    onMounted(load);
    return (_ctx, _cache) => {
      return openBlock(), createElementBlock("section", _hoisted_1, [
        _cache[4] || (_cache[4] = createElementVNode("h3", { class: "qxc-sample-settings-title" }, "样例插件设置", -1)),
        createElementVNode("dl", _hoisted_2, [
          _cache[0] || (_cache[0] = createElementVNode("dt", null, "问候语（greeting）", -1)),
          createElementVNode("dd", null, toDisplayString(greeting.value), 1),
          _cache[1] || (_cache[1] = createElementVNode("dt", null, "后端接口", -1)),
          createElementVNode("dd", null, [
            createElementVNode("code", null, "GET /api/plugins/" + toDisplayString(unref(pluginId)) + "/x/hello", 1)
          ]),
          _cache[2] || (_cache[2] = createElementVNode("dt", null, "需要密钥", -1)),
          _cache[3] || (_cache[3] = createElementVNode("dd", null, "否（本样例不声明任何密钥）", -1))
        ]),
        error.value ? (openBlock(), createElementBlock("p", _hoisted_3, " 读取失败（" + toDisplayString(error.value.type) + "）：" + toDisplayString(error.value.fix), 1)) : createCommentVNode("", true),
        _cache[5] || (_cache[5] = createElementVNode("p", { class: "qxc-sample-settings-tip" }, " 设置项由插件的 settings.schema.json 定义，在插件详情页「设置」里修改； 密钥类配置只由用户填写、插件只能读自己声明的那几个短名，任何情况下都不要把密钥写进插件包。 ", -1))
      ]);
    };
  }
};
const SettingsSection = /* @__PURE__ */ _export_sfc(_sfc_main, [["__scopeId", "data-v-51755bc9"]]);
const host = window.QXC;
if (host) {
  host.registerPanel("sidebar", SidebarPanel, { title: "样例面板", order: 100 });
  host.registerPanel("settings.section", SettingsSection, { title: "样例插件设置", order: 100 });
} else {
  console.warn("[ui-panel-sample] 未检测到 window.QXC：本模块只能在球小策 Studio 页面内加载。");
}
export {
  SettingsSection,
  SidebarPanel
};
