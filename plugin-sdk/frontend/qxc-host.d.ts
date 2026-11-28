/**
 * 球小策 Studio 前端插件宿主类型声明（window.QXC）
 *
 * 所属：plugin-sdk/frontend/qxc-host.d.ts
 * 用途：L3 插件的前端构建产物（frontend/dist/index.js，ES Module）在 Studio 页面内运行时，
 *       通过全局 `window.QXC` 注册面板/路由、调用插件后端接口、发通知、读主题。
 *       把本文件放进插件的 tsconfig/编辑器 include 即可获得补全；纯 JS 工程可忽略。
 *
 * 运行前提（宿主保证，插件不要自己实现）：
 * 1. Vue 由宿主提供：模块说明符 `vue` 经宿主 import map 解析到宿主的 Vue 实例，
 *    因此插件必须 `external: ['vue']` 构建，**不要**把 Vue 打进产物（否则两个 Vue 实例会出问题）。
 * 2. 插件模块被宿主 `import()` 后，自行调用 `window.QXC.registerPanel(...)` 完成注册；
 *    宿主在 import 之前已注入 window.QXC。
 * 3. 插件的后端接口统一挂在 `/api/plugins/<插件 id>/x/`（`x/` 是插件自定义端点的保留前缀，
 *    与宿主的管理端点 /settings、/secrets、/logs 分开），`api.*` 自动补前缀，**不要**自己拼完整 URL。
 *    模块求值时先 `const host = window.QXC` 捕获一次；宿主在渲染你的组件前会把 window.QXC 切回本插件，
 *    多插件共存不会串号。
 * 4. 样式遵守浅色基线，不要在插件里改写宿主全局样式；只作用于自己的根节点。
 */

import type { Component } from 'vue';

/** Studio 目前开放的插槽：侧栏入口（整页）、研究会话右侧面板、报告操作按钮、设置页分区、首页卡片。 */
export type QxcSlot =
  | 'sidebar'
  | 'session.panel'
  | 'report.actions'
  | 'settings.section'
  | 'today.card';

/** 主题信息（只读）。深色模式未启用时 scheme 恒为 'light'。 */
export interface QxcTheme {
  /** 'light' | 'dark'：当前生效的配色方案 */
  scheme: 'light' | 'dark';
  /** 主色（十六进制） */
  primary: string;
  /** 监听主题变化，返回取消订阅函数 */
  onChange(listener: (theme: QxcTheme) => void): () => void;
}

/** 接口失败时抛出的错误：type 是稳定错误码，fix 是可直接执行的处置（中文）。 */
export interface QxcApiError extends Error {
  /** 稳定错误码，如 PLUGIN_DISABLED / ENTITY_NOT_FOUND / PLUGIN_DEV_MODE_REQUIRED */
  type: string;
  /** 可直接执行的处置，例如「到设置 · 插件打开开发者模式后重试」 */
  fix: string;
  /** HTTP 状态码（网络错误时为 0） */
  status: number;
  /** 服务端附带的上下文（已脱敏，不含凭据） */
  context?: Record<string, unknown>;
}

/**
 * 插件后端接口客户端：路径写相对插件根的形式（如 `api.get('/hello')` → `GET /api/plugins/acme-ui/x/hello`）。
 * 返回的是外壳里的 data（已解包）；失败抛 QxcApiError（含 type / fix），**不要**自己解析响应体。
 */
export interface QxcApi {
  get<T = unknown>(path: string, params?: Record<string, string | number | boolean>): Promise<T>;
  post<T = unknown>(path: string, body?: unknown): Promise<T>;
  put<T = unknown>(path: string, body?: unknown): Promise<T>;
  del<T = unknown>(path: string): Promise<T>;
}

/** 通知级别：info 普通、success 成功、warning 需要注意、error 失败。 */
export type QxcNotifyLevel = 'info' | 'success' | 'warning' | 'error';

export interface QxcHost {
  /** 本插件的 id（等于 qxc-plugin.json 的 id）。 */
  readonly pluginId: string;
  /** 当前 Studio 版本，如 '0.2.0'（用于按 studio.min/max 做能力判断）。 */
  readonly version: string;

  /**
   * 注册面板到插槽。
   * @param slot 插槽名；宿主不认识的插槽会忽略并在控制台提示（不抛错）
   * @param component Vue 组件（SFC 编译产物或 defineComponent 结果）
   * @param options 可选：title 用于侧栏/设置分区的标题，order 用于排序（小的靠前）
   */
  registerPanel(
    slot: QxcSlot,
    component: Component,
    options?: { title?: string; order?: number },
  ): void;

  /**
   * 注册一个宿主内的路由页：插件整页路径是 `/p/<插件 id>/<path>`。
   * 三种写法都接受：'/report'（相对本插件）、'/p/<id>/report'、'/plugins/<id>/report'。
   * @param path 插件内页面路径
   * @param component Vue 组件
   */
  registerRoute(path: string, component: Component): void;

  /** 插件后端接口（自动带 /api/plugins/<id>/x 前缀，返回已解包的 data；失败抛 QxcApiError）。 */
  api: QxcApi;

  /** 发一条通知（右下角弹窗 + 提示音 + 历史记录）。 */
  notify(title: string, body?: string, level?: QxcNotifyLevel): void;

  /** 主题信息与订阅。 */
  theme: QxcTheme;
}

declare global {
  interface Window {
    /** 宿主注入；插件模块被 import 时一定已存在。 */
    QXC: QxcHost;
  }
}

export {};
