# 数据源插件样例（L2 datasource 模板）

L2 = **独立子进程里的 MCP 服务**。`kind: datasource` 的插件**不**注册给引擎，而是由足球数据门面
（face）以 stdio 子进程方式调用，把结果路由回来——Agent 看到的始终只有门面那一套数据工具。

本模板实现 `qxc.datasource.v1` 的**全部 8 个必选工具**，数据来自包内一个示例 CSV。
数据全部是虚构球队与虚构比赛（北岸星舰、南岭潮汐、东湖灯塔……），与任何真实俱乐部无关。

## 目录结构

```
datasource/
├── qxc-plugin.json             # 清单：components.mcp.kind=datasource、datasource_spec=qxc.datasource.v1
├── mcp/
│   ├── server.py               # stdio FastMCP 服务，实现 8 个必选工具
│   └── requirements.txt        # 依赖：必须全部 == 钉版（fastmcp 与 Studio 后端同版本）
└── data/
    └── sample_fixtures.csv     # 示例数据：10 场虚构比赛、8 支虚构球队、2 个虚构联赛
```

## 必选工具与参数（字段名固定，不许自造）

| 工具 | 参数 | 返回 data |
|---|---|---|
| `ds_capabilities` | — | `spec_version` / `tools` / `unsupported_tools` / `leagues` / `time_range` / `realtime` / `metered` |
| `search_teams` | `keyword=""`、`limit=10` | `[{team_id, name, name_zh, country, league_ids}]` |
| `get_team` | `team_id` | `{team_id, name, name_zh, country, league_ids, stats{...}}` |
| `search_leagues` | `keyword=""`、`limit=10` | `[{league_id, name, season, country}]` |
| `list_fixtures` | `date`、`league_id`、`from_date`、`to_date`、`limit=20` | `[{fixture_id, kickoff_ts, home_team_id, away_team_id, status, score_text, ...}]` |
| `get_fixture` | `fixture_id` | 单场摘要对象 |
| `get_team_recent_fixtures` | `team_id`、`limit=10`、`before` | 已完赛场次数组（时间倒序） |
| `get_h2h` | `team_a_id`、`team_b_id`、`limit=10` | `{team_a, team_b, summary{played, ...}, fixtures[]}` |

可选工具（`get_team_injuries`、`get_team_squad`、`get_fixture_odds`、`get_odds_movements`、
`get_match_pack`、`get_standings`）本样例**不实现**，在 `ds_capabilities.unsupported_tools` 里如实声明。
规范全文见 `plugin-sdk/schemas/datasource.v1.json`。

> 关于 `get_match_pack`：不实现它是**允许**的——门面的 `build_match_pack` 会用本插件的
> `get_fixture` + 近况 + 交锋这些基础工具兜底组装标准数据包（`qxc.matchpack.v1`），
> 缺的块以 `null` + `pack_meta.missing` 呈现。要自己实现就按 `plugin-sdk/README.md` 第 4.1 节
> 的三步做（data 就是包本身、实体 ID 加前缀、补 `pack_meta`），赛前字段不得含本场比分。

## CSV 换成你自己的数据

`data/sample_fixtures.csv` 的列是被契约消费的字段，**列名不要改**：

```
fixture_id,league_id,league_name,season,date,kickoff_ts,home_team_id,home_team,
away_team_id,away_team,home_goals,away_goals,status
```

- `id` 三种（比赛/联赛/球队）在 CSV 里写**短 ID**（`S01`、`SL1`、`S-M01`），服务对外统一加前缀
  `sample:`；前缀常量在 `mcp/server.py` 顶部的 `PREFIX`，换源时一起改，且必须与 `ds_capabilities`
  返回的 `source_name` 语义一致。
- 未开赛场次的 `home_goals`/`away_goals` 留空（服务返回 `null` 与 `score_text=null`），**不要写 0**：
  `null` 是"没发生"，`0` 是"踢了但没进"。
- `status` 只允许 `scheduled` / `live` / `finished` / `postponed` / `cancelled`。
- 真实数据量大时换成 SQLite（`<插件目录>/data/data.db`，只读打开），不要把几万场塞进 CSV。

## 校验、打包、安装

```bash
<python> scripts/qxc_plugin.py validate plugin-templates/datasource   # 含契约自测：拉起 stdio 服务逐个调用必选工具
<python> scripts/qxc_plugin.py pack plugin-templates/datasource --out dist/
```

`validate` 会对 `kind=datasource` 的插件做**契约自测**：列工具 → 逐个必选工具真实调用一次 →
校验返回是不是 `{data, source, coverage, ai_note}` 或 `{data:null, source, error{type,fix}, ai_note}`，
并检查实体 ID 是否带前缀。自测不过就不要打包。

## 已知坑

1. **stdout 只能是 JSON-RPC**：任何 `print()` 都会污染协议帧，表现为"服务起不来"或"工具调不到"。日志写 `sys.stderr`。
2. **依赖必须 `==` 钉版**，`fastmcp>=2` 会被安装器直接拒绝。
3. **空结果不是错误**：没有比赛就 `coverage.status=empty` + 真实原因；`error` 只留给参数非法、ID 不存在、数据文件坏了。
4. **ID 一律带前缀**：整数 ID 已废弃；跨源映射由 Studio 手工确认，插件不要自己做映射表。
5. **不实现的可选工具不要空实现**：返回"暂无"的空壳会让门面误以为能力存在，进而做出错误路由。
6. **计费与实时要如实声明**：`metered=true` 的源首次启用会弹窗让用户确认；谎报 `metered=false` 属于隐瞒。
