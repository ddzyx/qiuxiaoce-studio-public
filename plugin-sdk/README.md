# 球小策 Studio 插件开发套件（plugin-sdk）

> 读者：给球小策 Studio 写插件的开发者，以及被指派这项工作的**编码 AI**。
> 本文讲「契约长什么样、怎么自查」；完整的分步任务书在
> `ai-docs/二开任务书--插件开发-写给编码AI-20261027.md`。

## 一、这套 SDK 里有什么

```
plugin-sdk/
├── schemas/
│   ├── qxc-plugin.v2.json    # 插件清单 qxc-plugin.json 的 JSON Schema（后端插件内核维护，校验以它为准）
│   └── datasource.v1.json    # 数据源插件标准接口 qxc.datasource.v1：工具清单 + 每个工具的参数与返回结构
├── python/qxc_plugin_sdk/    # 纯标准库助手包：mcp_ok / mcp_fail / coverage / note + PluginContext 类型桩
└── frontend/qxc-host.d.ts    # L3 插件前端拿到的 window.QXC 类型声明（插槽、api、notify、theme）
```

配套的还有仓库根目录的 `plugin-templates/`（四个可直接打包安装的模板）与
`scripts/qxc_plugin.py`（命令行：new / validate / pack / sign / dev / submit）。

## 二、三分钟上手

```bash
# 1) 生成骨架（模板：asset-pack / mcp-tool / datasource / ui-panel）
server/.venv/bin/python scripts/qxc_plugin.py new asset-pack acme-pre-match --dir ../acme-pre-match

# 2) 改内容后自查（清单、命名、依赖钉版、密钥、措辞；datasource 还会真跑一遍契约自测）
server/.venv/bin/python scripts/qxc_plugin.py validate ../acme-pre-match

# 3) 开发者模式下挂载本地目录，改文件即生效（需先在 Studio 设置里打开「开发者模式」）
server/.venv/bin/python scripts/qxc_plugin.py dev ../acme-pre-match

# 4) 打包（产出 <id>-<version>.zip + sha256）
server/.venv/bin/python scripts/qxc_plugin.py pack ../acme-pre-match --out dist/

# 5) 要给普通用户装或提交商店，先签名（Ed25519）
server/.venv/bin/python scripts/qxc_plugin.py sign dist/acme-pre-match-1.0.0.zip --key <私钥.pem>
```

`validate` 的退出码：`0` 通过、`1` 有错误。**有错误就不要打包**，每条错误下面都有「修正：…」。

## 三、插件清单 `qxc-plugin.json`（manifest v2）

必填字段与校验口径以 `schemas/qxc-plugin.v2.json` 为准，这里只给速查：

| 字段 | 要点 |
|---|---|
| `manifest_version` | 必须是数字 `2`。v1（能力商店旧格式）已废弃，不做兼容 |
| `id` | 小写 kebab（`^[a-z0-9]+(?:-[a-z0-9]+)*$`），2~64 字符。装后不可改，密钥前缀与安装目录都用它 |
| `name` / `description` | 展示名（可中文）/ 一句话说明（不打广告） |
| `version` | `X.Y.Z`；更新必须升版本 |
| `author.name` | 必填；`account_id` 本地开发留 `null` |
| `license` | `type` 为 `free`/`paid`（paid 首期只识别、不可安装）；`spdx` 建议填（如 MIT） |
| `studio.min` / `max` | 兼容的 Studio 版本区间，`max` 可 `null` |
| `components` | 至少一个组件；只写用到的键（`skills`/`agents`/`prompts`/`rules`/`dicts`/`report_prompts`/`mcp`/`backend`/`frontend`；其中 `report_prompts` 为报告直出模式的 `.md` 模板资产） |
| `settings_schema` | 非机密设置的 JSON Schema（`type: object`）；密钥**不进这里** |
| `permissions` | `network_hosts`（要访问的域名，只写主机名）、`filesystem`（只能是 `plugin_dir` 或 `null`）、`secrets`（短名数组）、`notes`（给用户看的一句话） |

**等级由组件推导**，不写在清单里：有 `backend`/`frontend` → L3；有 `mcp` → L2；其余 → L1。

组件路径规则：一律相对插件根目录，禁止绝对路径与 `..`（安装器按目录穿越直接拒绝）。

## 四、数据源插件：`qxc.datasource.v1`

`components.mcp.kind = "datasource"` 时必须写 `datasource_spec: "qxc.datasource.v1"`，
并实现 8 个必选工具：

`ds_capabilities`、`search_teams`、`get_team`、`search_leagues`、`list_fixtures`、
`get_fixture`、`get_team_recent_fixtures`、`get_h2h`

可选工具（不实现就在 `ds_capabilities.unsupported_tools` 里如实声明，**不要做空实现**）：
`get_team_injuries`、`get_team_squad`、`get_fixture_odds`、`get_odds_movements`、
`get_match_pack`、`get_standings`、`get_league_topscorers`、`get_league_topassists`

每个工具的参数名、返回字段都在 `schemas/datasource.v1.json` 里写死了，几个关键口径：

- **实体 ID 是带前缀的字符串**：`<源前缀>:<源内ID>`（如 `sample:S01`、`qxc:12345`）。整数 ID 已废弃；
  名称只用于检索与展示，精确查询一律用 ID。前缀在 `ds_capabilities.data.entity_prefix` 里声明
  （未声明时门面退回用 `source_name`）——门面据此把带前缀的入参路由回你这个源。
- **空结果不是错误**：查不到就 `coverage.status = "empty"` + 真实 `reason`；`error` 只留给参数非法、
  ID 不存在、数据文件坏了这类故障。
- **未开赛的比分是 `null`，不是 `0`**：`null` 是"没发生"，`0` 是"踢了没进"。
- **参数名必须是合法 Python 标识符**（Python 插件用函数签名注册工具），所以日期区间用 `from_date`/`to_date`。
- `ds_capabilities` 要如实声明：实现了哪些工具、覆盖哪些联赛、时间范围、`realtime`、`metered`（计费源首次启用要用户确认）。

### 4.1 可选工具 `get_match_pack`：单场标准数据包

实现它，门面与后端报告通路就能一次取齐一场比赛的数据；**不实现也完全合法**——门面
（`build_match_pack`）会用 `get_fixture` + 近况 + 交锋 + 伤停 + 阵容 + 指数这些基础工具兜底组装同一套字段，
只是缺的块会更多（`pack_meta.missing` 更长、`pack_meta.notes` 会写明是兜底组装）。

实现时只做三件事，不要自造结构：

1. **data 就是数据包本身**（`qxc.matchpack.v1`），不要再套一层 `{"pack": {...}}`；
2. **实体 ID 补前缀**：`fixture_id`、`league_id`、`home_team_id`、`away_team_id`，以及
   `home_form` / `away_form` / `h2h_lastn_list` / `home_future` / `away_future` 每行的
   `fixture_id`、`opponent_id`（`league_id` 有就补）；
3. **补 `pack_meta`**：`{spec: "qxc.matchpack.v1", source, fixture_id, built_at,
   is_full_pack, missing, notes}`；`missing` 列出所有值为 `null` 的顶层字段。

三条硬口径（错了会被退回）：

| 口径 | 说明 |
|---|---|
| 缺失就是 `null` | 拿不到的字段保留键名、值为 `null` 并进 `pack_meta.missing`，**不要**填 `0` 或空串；空数组也只是「确实没有」，不能当 0 场战绩 |
| 赛前视角 | 赛前字段（近况、交锋、统计、休整、指数）只能含**开球时刻之前**的数据；本场比分只能放在 `postmatch`（`{status, home_goals, away_goals, halftime}`），供赛后复盘 |
| 不编造派生值 | 口径不明的派生指标（加权状态、泊松 λ、排名权重）留 `null` 比编一个算法好 |

字段全表（类型、含义、单位、缺失口径、各数据源提供情况、提示词怎么引用）见
`ai-docs/参考--标准数据包字段说明-写给编码AI-20261028.md`；机器可读版本是
`schemas/datasource.v1.json` 里的 `tools.get_match_pack` 与 `$defs/data/get_match_pack`。

`scripts/qxc_plugin.py validate` 会对 datasource 插件做**契约自测**：以 stdio 拉起你的服务 →
列工具 → 逐个必选工具真实调用一次 → 校验外壳、`ai_note` 三段式、实体 ID 前缀。自测不过别打包。

## 五、MCP 工具返回契约（L2 工具插件与数据源插件通用）

```json
// 成功
{"data": <业务数据>, "source": "来源标签",
 "coverage": {"status": "full|partial|empty", "reason": "非 full 时写真实原因"},
 "ai_note": "给什么：<关键字段名>\n何时会缺：<真实原因>\n缺了改用：<替代工具或如实说明暂无>"}

// 失败
{"data": null, "source": "来源标签",
 "error": {"type": "稳定错误码（大写字母+下划线）", "fix": "可直接执行的处置"},
 "ai_note": "同样的三段式说明"}
```

- `ai_note` 三段式是硬要求：调用方（Agent）只有拿到这三段才知道下一步怎么走。
- `fix` 禁止写「请稍后再试」「联系客服」「未知错误」。
- 一律在 `ai_note` 末尾带上：数据缺失时如实说明「暂无」，禁止凭训练知识补全。

写这些字段不用手搓：`plugin-sdk/python/qxc_plugin_sdk` 里有现成助手：

```python
import sys
sys.path.insert(0, "plugin-sdk/python")   # 仅开发期：插件运行时不保证有这个包路径

from qxc_plugin_sdk import mcp_fail, mcp_ok

return mcp_ok(rows, source="acme", what="候选列表 data[].team_id",
              missing="关键词未命中时为空", alternative="换更短关键词重试")
return mcp_fail("ENTITY_NOT_FOUND", "先调 search_teams 取回带前缀 team_id 再重试",
                source="acme", what="球队详情", missing="该 id 不存在",
                alternative="用 search_teams 检索")
```

**注意**：插件包内不要把 `qxc_plugin_sdk` 当硬依赖（插件目录不会被自动加上这个包路径）。模板的做法是把等价的
四十行助手复制进服务端文件，这样插件自包含、零依赖。

## 六、L3 后端：`register(ctx) -> APIRouter`

```python
def register(ctx) -> APIRouter:
    router = APIRouter()

    @router.get("/hello")     # 实际路径 = /api/plugins/<插件 id>/x/hello
    def hello() -> dict:
        return {"greeting": ctx.settings.get("greeting") or "你好"}

    return router
```

**路径定版（重要，别猜）**：插件自定义端点的对外前缀固定是 `/api/plugins/<插件 id>/x/`。
你在 `register()` 里写相对路径（`/hello`），Studio 分发到 `/api/plugins/<id>/x/hello`。
`x/` 是插件端点与管理端点（`/settings`、`/secrets`、`/logs`、`/enabled`、`/update`、`/rollback`）的分界线，
不要自己往 `/api/plugins/<id>/` 下另一套路径里塞端点——那里是宿主的管理接口。

- 端点**只返回业务数据**，Studio 自动套统一外壳 `{code, msg, data, ai_note, request_id}`；
  想自己给 msg / ai_note 就 `return ctx.ok(data, msg=..., ai_note=...)`。
- 业务错误用 `raise ctx.QxcError("错误码", **上下文)`，不要 `HTTPException`、不要裸字符串。
- `ctx` 只提供（其他能力一律没有，不要臆造）：
  | 字段 | 你能拿它做什么 |
  |---|---|
  | `plugin_id` | 本插件 id（等于清单 id） |
  | `settings` | 非机密设置（`<插件目录>/settings.json`，按文件 mtime 现读：用户改完下一次请求就是新值）。取不到就带默认值：`ctx.settings.get("greeting", "你好")` |
  | `secrets` | **只含清单 `permissions.secrets` 声明的短名**，值每次现读本机 B 类凭据文件；未声明取不到，未填写返回 None |
  | `call_tool(name, arguments)` | 经足球数据门面调 MCP 工具，返回已解包的 data；失败抛 RuntimeError（中文原因 + fix） |
  | `db` | 插件私有 SQLite：`<插件运行目录>/data/plugin.db`。`ctx.db.execute(sql, params)` / `ctx.db.query(sql, params)` / `ctx.db.conn` / `with ctx.db.transaction() as conn:`（按线程惰性建连接，可直接在同步端点里用） |
  | `logger` | 插件日志（`debug/info/warning/error`），写进插件目录 `logs/plugin.log`，用户在「插件 · 日志」里能看 |
  | `ok(...)` | 统一成功外壳（与本体同一份实现） |
  | `QxcError(...)` | 抛业务错误（自动转成统一失败外壳） |
  | `emit_notification(title, body="", level="info")` | 给界面发通知（右下角提示栈），不必自带前端 |
  完整签名见 `plugin-sdk/python/qxc_plugin_sdk/context.py`（类型桩 + 说明，运行时不 import）。
- 生命周期：启停由 Studio 管——停用后你的端点一律返回 `PLUGIN_DISABLED`（409），
  导入或 `register()` 抛错则返回 `PLUGIN_BACKEND_FAILED`（500）并在插件列表里标 `backend_status=failed`。
  这两种失败都**只影响你这个插件**，不会拖垮 Studio；`register()` 返回 `None` 表示本插件不挂任何端点（允许）。

## 七、L3 前端：`window.QXC`

类型声明见 `frontend/qxc-host.d.ts`，核心四件事：

```js
const host = window.QXC;

host.registerPanel('sidebar', MyPanel, { title: '我的面板', order: 100 }); // 插槽注册
host.registerRoute('/report', MyReport);            // 插件整页：/p/<id>/report（也接受 '/plugins/<id>/report'）
host.registerPanel('settings.section', MySettings, { title: '我的设置' });
const data = await host.api.get('/hello');           // → GET /api/plugins/<id>/x/hello，返回已解包的 data
host.notify('完成', '导出成功', 'success');           // 通知（右下角提示栈）
host.theme.scheme;                                    // 'light'（当前只有浅色基线）
```

- 宿主在 `import()` 你的模块**之前**就注入好 `window.QXC`，所以模块顶部 `const host = window.QXC` 一次捕获即可。
- 首期插槽（写错会被忽略并打印提示）：
  | 插槽 | 出现在哪 |
  |---|---|
  | `sidebar` | 左侧导航底部出现一个入口，点进去是插件整页 `/p/<id>/`（渲染你注册到 sidebar 的面板） |
  | `session.panel` | 研究会话右侧停靠面板 |
  | `report.actions` | 复盘归档里报告操作按钮旁 |
  | `settings.section` | 「我的」页「插件设置」分区 |
  | `today.card` | 今日首页右栏卡片 |
- `api` 失败抛错，错误对象带 `type`（稳定错误码）与 `fix`（可直接执行的处置），**直接把 fix 显示给用户**，
  不要自己解析响应体。
- **构建必须 `external: ['vue']`**：Vue 由宿主经 import map 提供（`import 'vue'` 解析到宿主构建产物
  `/assets/vue-host.js`，是宿主正在用的同一份实例）。把 Vue 打进产物会出现两个 Vue 实例，表现是
  响应式不更新、`provide/inject` 拿不到、事件不触发——这类故障排查起来很费时间，务必照模板配置。
- 产物是单个 ES Module（`frontend/dist/index.js`），由 `/plugins/<id>/ui/<文件名>` 静态服务；
  样式请内联（模板里有一个 20 行的 vite 插件做这件事），因为宿主只加载清单声明的 entry 一个文件。
- 面板里抛出的错误宿主会就地拦下并显示错误条（可「复制给 AI」），不会白屏、不影响主界面。

## 八、密钥与权限

- 清单 `permissions.secrets` 只写**短名**（`API_KEY` 这样的大写下划线名）。
- 实际环境变量名：`QXC_PLUGIN_<插件 ID 大写下划线>_<短名>`
  （插件 id `acme-xg-tools` + 短名 `API_KEY` → `QXC_PLUGIN_ACME_XG_TOOLS_API_KEY`）。
- 值由用户在该插件设置页填写，存进本机凭据文件（B 类），**永不进插件包、永不进日志、永不返回给前端**。
- 插件包内出现密钥（包括 `"sk-" + "…"` 这种运行时拼接）会被校验与安装直接拒绝。
- L3 后端只能用 `ctx.secrets` 读自己声明的键，不要用 `os.environ` 绕过。

## 九、校验器会拦什么（`scripts/qxc_plugin.py validate`）

| 检查 | 典型提示 |
|---|---|
| 清单结构（按 `qxc-plugin.v2.json`） | `manifest_version 应为 2` / `id=… 不合法` / 出现未知组件 |
| 组件路径 | 绝对路径、`..`、指向不存在的文件 |
| Skill 命名契约 | `frontmatter name 与目录名不一致`（引擎会静默跳过，是最常见的"技能不生效"原因） |
| 依赖钉版 | `依赖未钉版：fastmcp>=2.13.1`（必须 `==`） |
| 密钥扫描 | `疑似凭据（规则：…）` / `疑似运行时拼密钥绕过扫描` |
| 措辞合规 | `出现禁用措辞：…`（涉彩俗称，替代写法见 ai-docs 的资产写作规范第四节） |
| 数据源契约自测 | 缺必选工具 / 参数名不符 / 外壳缺字段 / `ai_note` 缺段 / 实体 ID 无前缀 |

## 十、下一步

- 照着模板改最快：`plugin-templates/` 四个模板各自 README 里写了「这类插件必须怎么写、坑在哪」。
- 分步任务书（含每步验证、必须停下来问用户的场景）：`ai-docs/二开任务书--插件开发-写给编码AI-20261027.md`。
- 资产类内容（Skill/角色/规则/字典）的写法另有硬规范：`ai-docs/开发规范--Skill-Prompt-Agent资产编写创建规范-20261005.md`。
