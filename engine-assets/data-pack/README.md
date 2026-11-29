# 内置虚构赛事演示数据包（`football_demo.db`）

本目录存放 **球小策 Studio 随仓附带的 100% 确定性合成虚构赛事 SQLite 演示库**，供本地开箱体验、提示词与插件联调、离线自动化回归测试及纯静态演示站构建使用。

- **零版权风险、零真实商业赛事数据**：全部联赛、球队、球员、场馆、裁判与市场参考值均由算法确定性合成，不采集或包含任何真实俱乐部、现役球员或商业机构数据。
- **零网络依赖、零点数消耗**：采用单文件 SQLite 只读挂载（`mode=ro`），无需自备外部数据库、无需联网或登录账号。
- **同源可重放清单**：
  - 数据文件：`football_demo.db`（`368,640` 字节，`sha256: 6f5a9a94973b5892161e05a7f26fcd89c1aa25298c18ec71fc0f6377a13e758b`）
  - 元信息清单：`manifest.json`（记录精确表行数、虚构赛事范围、文件字节数与 SHA-256 校验值）
  - 离线构建器：`scripts/build_demo_pack.py`（纯 Python 标准库 `sqlite3` + `json` + `hashlib` 构建）

---

## 一、虚构赛事范围与自定义指标设计

数据包内置 **2 个虚构联赛、16 支虚构球队、64 场模拟赛程**（实体 ID 在工作台与 MCP 工具中统一带 `demo:` 前缀，赛季标识 `2025/2026`，比赛日期跨度 `2025-09-06` ～ `2026-05-16`）：

| 虚构联赛 | 实体 ID | 所属地区 | 球队规模 | 轮次与赛程分布 | 联赛 `custom_fields` 示例 |
|---|---|---|---|---|---|
| **苍穹超级联赛**（`Aether Premier League`，简称「苍穹超」） | `demo:101` | `Aetherland` | 8 支（`demo:1001` ～ `demo:1008`） | 8 轮共 32 场（30 场 `FT` + 2 场 `NS`） | `tier="一级联赛"`, `tempo_index=82`, `avg_rest_days=6.5` |
| **北境冠军联赛**（`Boreal Championship`，简称「北境冠」） | `demo:102` | `Borealis` | 8 支（`demo:2001` ～ `demo:2008`） | 8 轮共 32 场（30 场 `FT` + 2 场 `NS`） | `tier="二级联赛"`, `tempo_index=74`, `avg_rest_days=5.8` |

### 16 支虚构球队一览

- **苍穹超级联赛（`demo:101`）**：`demo:1001` 蔚蓝猎鹰（`Azure Falcons`）、`demo:1002` 赤焰雄鹿（`Crimson Stags`）、`demo:1003` 翡翠流浪者（`Verdant Rovers`）、`demo:1004` 钴蓝城（`Cobalt City`）、`demo:1005` 琥珀联（`Amber United`）、`demo:1006` 黑曜竞技（`Obsidian Athletic`）、`demo:1007` 银翼狼（`Silver Wolves`）、`demo:1008` 金辉鹰（`Golden Eagles`）。
- **北境冠军联赛（`demo:102`）**：`demo:2001` 极地灰熊（`Boreal Bears`）、`demo:2002` 风暴水手（`Storm Mariners`）、`demo:2003` 花岗岩勇士（`Granite Warriors`）、`demo:2004` 极光体育（`Aurora Sporting`）、`demo:2005` 铁甲联队（`Ironclad FC`）、`demo:2006` 雪松游骑兵（`Cedar Rangers`）、`demo:2007` 彗星漫步者（`Comet Wanderers`）、`demo:2008` 峡湾动力（`Fjord Dynamos`）。

### `custom_fields` 自定义指标全链路透传

`leagues`、`teams`、`fixtures` 三张主表均内置 JSON 格式的 `custom_fields` 扩展列，用于演练与验证自定义指标透传、直出报告渲染及 0 Token 多维回测分组：

- **联赛级（`leagues.custom_fields`）**：`tier`（联赛级别）、`tempo_index`（节奏指数）、`avg_rest_days`（平均休整天数）；
- **球队级（`teams.custom_fields`）**：`tactical_style`（战术风格，如高位压迫/传控渗透/低位防反）、`youth_ratio`（青训出场占比）；
- **单场级（`fixtures.custom_fields`）**：`rivalry_index`（对抗强度指数）、`turf_type`（混合草皮 / 天然草皮）、`importance_tag`（焦点战 / 常规轮次）。

---

## 二、真实表结构与精确行数

| 表名 | 行数 | 用途说明 |
|---|---:|---|
| `leagues` | 2 | 2 个虚构联赛主数据及联赛级 `custom_fields` |
| `league_aliases` | 4 | 联赛中文全称与简称别名（每联赛 2 条） |
| `teams` | 16 | 16 支虚构球队档案（中英文对照、主场、容量、预期进失球、`custom_fields`） |
| `team_aliases` | 16 | 球队标准中文名称映射 |
| `fixtures` | 64 | 8 个比赛周末共 64 场模拟赛程（60 场已完赛 `FT` + 第 8 轮末 4 场未开赛 `NS`） |
| `h2h` | 56 | 基于已完赛场次严格聚合的两队历史交锋统计 |
| `team_squads` | 16 | 每支虚构球队 18 名合成球员阵容快照（含门将/后卫/中场/前锋与号码年龄） |
| `team_injuries` | 28 | 14 支球队各 2 条赛前伤停/停赛快照；`1008` 与 `2008` 刻意保留 0 条以验证「当前无伤停（`matched=True, count=0`）」边界 |
| `fixture_odds` | 1,728 | 全部 64 场比赛 × 3 家虚构参考值源（`HorizonMarket` / `MeridianIndex` / `VertexRef`）× 9 项市场参考值（`1x2` / `AH` / `OU` / `BTTS`） |
| `odds_movements` | 128 | 全部 64 场比赛各 2 条（初始录入 `INITIAL` 与赛前微调 `SHIFT`）参考值变动日志 |
| `external_id_map` | 16 | 虚构球队内部 ID 与伤停快照外部标识（`demo_ext`）关联表 |
| `open_standings` | 16 | 由 60 场已完赛比分严格汇算的 2 个虚构联赛积分榜（供标准数据包赛前积分快照与静态演示读取） |
| `open_player_rankings` | 32 | 2 个虚构联赛射手榜与助攻榜各前 8 名合成球员统计 |
| `pack_meta` | 6 | 数据包名称、版本、构建时间、构建脚本与虚构标识元信息 |

---

## 三、支持的 13 个演示数据工具（`builtin-demo`）

随发行版预装的 `engine-assets/plugins/builtin-demo` 插件遵循 `qxc.datasource.v1` 契约，以只读模式将本库暴露为 **13 个演示数据工具**：

1. **8 个标准必选工具**：`ds_capabilities`、`search_teams`、`get_team`、`search_leagues`、`list_fixtures`、`get_fixture`、`get_team_recent_fixtures`、`get_h2h`；
2. **5 个标准可选工具**：`get_team_injuries`、`get_team_squad`、`get_fixture_odds`、`get_odds_movements`、`get_match_pack`（自动汇总单场赛前视角标准数据包 `qxc.matchpack.v1`，内含积分榜排名、近况、交锋、伤停、阵容、市场参考值及 `custom_fields`）。

---

## 四、使用与验证方式

### 1. 在工作台界面启用（推荐）

打开「系统设置 → 数据源与账号」，启用 **「内置演示数据源（`builtin-demo`）」** 即可在「推演工作区」和「数据与情报」中零配置检索虚构联赛、查看未开赛场次并体验完整报告生成。

开发或自动化测试也可通过环境变量临时强制单源：

```bash
export QXC_DATASOURCE=demo
```

### 2. SQLite 只读命令行查询示例

```bash
# 查看 2 个虚构联赛与中文别名
sqlite3 -readonly engine-assets/data-pack/football_demo.db \
  "SELECT l.league_id, l.name, a.alias, l.custom_fields FROM leagues l JOIN league_aliases a ON a.league_id = l.league_id WHERE a.is_primary = 1;"

# 查看第 8 轮 4 场未开赛（NS）虚构对阵及自定义指标
sqlite3 -readonly engine-assets/data-pack/football_demo.db \
  "SELECT fixture_id, substr(date,1,16) AS kickoff, home_team_id, away_team_id, status_short, custom_fields FROM fixtures WHERE status_short = 'NS' ORDER BY fixture_id;"
```

### 3. 推荐工具联调样本

| 验证场景 | 工具调用示例 | 预期结果 |
|---|---|---|
| 检索虚构联赛 | `search_leagues(keyword="苍穹")` | 返回 `demo:101`（苍穹超级联赛） |
| 检索虚构球队 | `search_teams(keyword="蔚蓝猎鹰")` | 返回 `demo:1001`（`Azure Falcons`） |
| 按日期查赛程 | `list_fixtures(date="2026-05-16")` | 返回第 8 轮 8 场比赛（4 场 `FT` + 4 场 `NS`） |
| 查未开赛单场详情 | `get_fixture(fixture_id="demo:10031")` | 黑曜竞技 vs 翡翠流浪者（`status="scheduled"`，含 `custom_fields`） |
| 查历史交锋 | `get_h2h(team_a_id="demo:1001", team_b_id="demo:1008")` | 返回同赛季主客两回合交锋汇总与逐场明细 |
| 查伤停与零伤停边界 | `get_team_injuries("demo:1001")` / `get_team_injuries("demo:1008")` | 前者返回 2 条伤停，后者返回 `matched=True, count=0` |
| 组装赛前标准数据包 | `get_match_pack(fixture_id="demo:10031")` | 返回 `qxc.matchpack.v1` 完整赛前结构（含积分榜、阵容、市场参考值与扩展字段） |

### 4. 构建与清单同步

```bash
# 仅根据现有 football_demo.db 校验并刷新同目录 manifest.json（不改动 .db 二进制）
server/.venv/bin/python scripts/build_demo_pack.py --manifest-only

# 在临时目录演练完整重生成（同时输出 SQLite 与同目录 manifest.json）
server/.venv/bin/python scripts/build_demo_pack.py --out /tmp/football_demo.db
```

---

## 五、免责声明

本数据包全部内容均为程序确定性合成的 100% 虚构示例数据，与现实世界任何体育组织、俱乐部、球员及赛事无关，仅供软件功能演示、二次开发调试与离线回归测试使用，不构成任何真实赛果参考或决策建议。
