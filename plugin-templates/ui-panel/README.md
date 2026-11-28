# 界面面板样例插件（L3 模板：后端路由 + 前端面板）

L3 = **扩展**：后端代码在 Studio 进程内运行，前端面板在 Studio 页面内运行，能力等同本地代码。
因此上架商店必须人工审核 + 云签名；**本地 zip 安装的未签名 L3 只能在「开发者模式」下装**。

## 目录结构

```
ui-panel/
├── qxc-plugin.json             # 清单：components.backend + components.frontend + settings_schema
├── settings.schema.json        # 非机密设置项的 JSON Schema（设置页据此渲染表单）
├── backend/plugin.py           # register(ctx) -> APIRouter，一个 GET /hello
├── frontend/
│   ├── package.json            # 只在"要改前端"时才需要 Node
│   ├── vite.config.js          # library 模式，external: ['vue']，样式内联，产物 dist/index.js
│   ├── src/index.js            # 入口：调用 window.QXC.registerPanel 注册两个插槽
│   ├── src/Panel.vue           # 侧栏面板
│   ├── src/SettingsSection.vue # 设置页分区
│   └── dist/index.js           # **已构建好的产物，随包提交**：装插件的人不需要装 Node
└── README.md
```

## 后端怎么写

```python
def register(ctx: "PluginContext") -> APIRouter:
    router = APIRouter()

    @router.get("/hello")           # 实际路径 = /api/plugins/<插件 id>/x/hello
    def hello() -> dict:
        return {"greeting": ctx.settings.get("greeting") or "你好"}

    return router
```

- **只返回业务数据**：Studio 自动套统一外壳 `{code, msg, data, ai_note, request_id}`，不要自己拼外壳、不要 `HTTPException`。
- 业务错误用 `raise ctx.QxcError("错误码", **上下文)`（错误码需在本体注册表里登记过），`fix` 要写可直接执行的处置。
- 只用 `ctx` 给的能力：`settings` / `secrets`（只能读自己声明的短名）/ `call_tool`（经足球数据门面取数）/ `db` / `logger` / `ok` / `emit_notification`。
- **不要**在模块顶层做耗时初始化或起线程：导入失败会被隔离，但插件会被标红停用。
- **不要**把 `ctx` 存到模块级全局变量：停用/重载后拿到的是失效对象。

## 前端怎么写

1. 宿主注入全局 `window.QXC`（类型声明见 `plugin-sdk/frontend/qxc-host.d.ts`）：`registerPanel(slot, component, options)`、`registerRoute(path, component)`、`api`、`notify`、`theme`。
2. 本模板注册了两个插槽：`sidebar`（侧栏入口）与 `settings.section`（设置页分区）。
3. 调后端一律用 `window.QXC.api.get('/hello')`：它自动带 `/api/plugins/<插件 id>/x` 前缀并返回**已解包的 data**；失败抛错，错误对象带 `type` 与 `fix`，直接把 `fix` 显示给用户即可。
4. 样式只作用于自己的根节点（`scoped`），不要改写宿主全局样式；颜色用 CSS 变量兜底（`var(--qxc-primary, #4f46e5)`）。

## 改前端后必须重新构建

```bash
cd plugin-templates/ui-panel/frontend
npm install          # 只在第一次或 package.json 变更后需要
npm run build        # 产物写进 frontend/dist/index.js（覆盖掉模板里已提交的那份）
```

构建约束（`vite.config.js` 已配好，不要改坏）：

- `external: ['vue']`：Vue 由宿主提供，**打进产物会出现双 Vue 实例**（表现是面板报 "Cannot read properties of null" / 生命周期不触发）。
- 单文件产物 `dist/index.js`（ES Module）。模板自带一个内联插件把抽出来的 CSS 注入成 `<style>`，因为宿主只加载 entry 一个文件。
- 不要输出 CommonJS / UMD，宿主按 ESM `import()` 加载。

## 校验、打包、挂载调试

```bash
<python> scripts/qxc_plugin.py validate plugin-templates/ui-panel
<python> scripts/qxc_plugin.py dev plugin-templates/ui-panel      # 需先在设置里打开「开发者模式」
<python> scripts/qxc_plugin.py pack plugin-templates/ui-panel --out dist/
```

装好后：侧栏出现「样例面板」，设置页多一个「样例插件设置」分区；停用插件后面板消失、接口返回 `PLUGIN_DISABLED`。

## 已知坑

1. **未签名 L3 只能在开发者模式安装**；要让别人直接装，必须走商店审核签名。
2. **前端产物没重新构建**：改了 `src/*.vue` 但忘了 `npm run build`，装上去的还是旧面板——先看 `dist/index.js` 的修改时间。
3. **面板空白但无报错**：多半是样式/组件注册没执行，检查 `dist/index.js` 里有没有 `registerPanel` 调用、控制台有没有 import 失败。
4. **密钥不能读值**：插件只能拿到自己声明的短名对应的值，且只用于调用外部接口；**永远不要**把它写进日志、返回给前端或存进 settings.json。
5. **别在插件里改宿主用的全局状态**（路由、store、localStorage 键名要带自己插件 id 前缀）。
