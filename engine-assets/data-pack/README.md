# 自带演示数据包（football_demo.db）

球小策 AI 工作台随包分发的**只读历史数据**，用于开箱测试/调试足球数据能力，
无需自备 MySQL、无需联网、不碰生产数据库。

- 文件：`football_demo.db`（SQLite，只读，5.37 MB）
- 元信息：`manifest.json`（版本 / 来源 / 范围 / 各表行数 / sha256 / 免责）
- 生成器：`scripts/build_data_pack.py`（可重放，凭据只从 `server/.env` 读）

---

## 两条边界（2026-10-05 定版）

1. **不含当前主流赛季，上赛季及更早可收录。**
   ABV2 的 `season_year` 是赛季「起始年」：`2025` = 25-26 赛季（= 上赛季，收录）、
   `2026` = 26-27 赛季（= 当前主流赛季，**不提供**）。本包含 **2020~2025 赛季**（即 2020/21～2025/26 赛季，比赛日期 2020-08～2026-05）。
2. **不含主项目内部算法产出的高阶指标**（`team_advanced_metrics`）。

---

## 为什么用 SQLite 而不是 JSON

| 维度 | SQLite（本方案） | JSON |
|---|---|---|
| 与现有查询复用 | 引擎侧 11 个数据工具的 SQL 只需换连接 + 表名映射，**零重写** | 需把每条 SQL 改写成 Python 过滤/JOIN |
| 数据规模 | 万级行，索引/JOIN 原生支持 | 全量载入内存，无索引，多表关联退化为手写 |
| 分发 | 单文件，可校验 sha256，天然只读（`mode=ro`） | 多个文件，需自行维护一致性 |
| 项目一致性 | 已有 `workbench.db` / `judgments.db` / `usage_ledger.db`，工具链一致 | 仅用于小配置 |

结论：**表格型赛事数据用 SQLite，元信息用 JSON**，demo Provider 即此设计的随包实现
（只读 SQLite、体积受控、字段脱敏，不含实时/付费数据）。

---

## 数据范围

表名遵循开放 schema（无 `abv2_` 前缀）；字段名与原库一致。

### 有数据

| 表 | 行数 | 内容 |
|---|---|---|
| `teams` | 3,191 | 球队主数据（中英文名、国家、主场、xG/xGA、logo） |
| `team_aliases` | 4,174 | 球队中文别名 |
| `leagues` / `league_aliases` | 90 / 191 | 联赛与别名 |
| `fixtures` | **11,011** | 精选联赛 × 2020~2025 赛季的赛程赛果 |
| `h2h` | **5,774** | 历史交锋汇总（2020~2025 赛季） |
| `fixture_odds` | **9,189** | 单场指数（上赛季有指数记录的 67 场，仅 1x2/AH/OU/BTTS） |
| `external_id_map` | 2,924 | team 维度跨源 ID 映射 |
| `team_squads` | 263 | 精选联赛球队名单快照 |
| `open_standings` | 132 | 开放平台免费接口积分榜（上赛季） |
| `open_player_rankings` | 240 | 开放平台免费接口射手/助攻榜（上赛季） |

精选联赛 = 英超 / 西甲 / 德甲 / 意甲 / 法甲 / 欧冠。fixtures 覆盖 2020-08 ~ 2026-05。

### 空表（保留结构，不提供数据）

| 表 | 为空的原因 |
|---|---|
| `team_injuries` | 数据源只保留最近几天的每日快照，**全部属当前时点**（当前赛季） |
| `odds_movements` | 变动日志只有近期记录，历史赛季（含上赛季）无数据 |
| `team_advanced_metrics` | 主项目内部算法产出的高阶指标，按边界不给 |

> **保留空表而非删表**：这样 11 个引擎工具的 SQL 都能正常执行、返回「无数据」，
> 而不是报 `no such table`。

### 关于 `fixture_odds` 只有 67 场

指数快照在数据源里几乎只覆盖近期；按「排除当前赛季」过滤后，仅**上赛季（2025）**有
67 场留有指数记录（9,189 行，含 10Bet / Bet365 / Marathonbet 等机构），已全部收录。
更早的历史赛季无指数数据。

### 不提供

- `fixtures.raw_json` / `fixtures.weather_json`（内部字段；列保留、值为空）
- 所有 `created_at` / `updated_at` / `details_refresh_*` 运维字段
- 指数衍生市场（Exact Score / Player Shots / Corners 等）
- 当前赛季（26-27）与非精选联赛、非收录赛季的全量历史

---

## 怎么用

### 1. 引擎 / MCP（推荐）

默认读本数据包；要当前赛季数据需切到「球小策云端」（开放平台，账号点数）。也可显式指定：

```bash
export QXC_DATASOURCE=demo        # 强制走本演示数据包（历史赛季，免费）
export QXC_DATASOURCE=qxc_cloud   # 强制走球小策开放平台（含当前赛季，按账号点数计费）
```

生效后 `mcp-football` 即读取所选数据源；**改动数据源后必须重启 mcp-football(8601)** 才生效。
「系统设置 → 数据源与账号」面板可切换（推荐，无需改环境变量）。

### 2. 直接查 SQLite

```bash
sqlite3 -readonly engine-assets/data-pack/football_demo.db \
  "SELECT team_id, name FROM teams WHERE name LIKE '%Liverpool%';"
```

### 3. 重新生成

```bash
source server/.venv/bin/activate
python scripts/build_data_pack.py              # 完整生成（含开放平台抓取，约 3 分钟）
python scripts/build_data_pack.py --skip-open  # 离线：只做 ABV2 切片
```

> 生成脚本对生产 RDS 执行只读 SELECT（限量、走索引），对开放平台免费接口按 30 次/分节流。

---

## 推荐测试样本

| 场景 | 输入 | 预期 |
|---|---|---|
| 球队检索 | `search_teams("皇马")` | `team_id=541` |
| 联赛检索 | `search_leagues("英超")` | `league_id=39` |
| 按日赛程 | `list_fixtures("2026-05-31")` | 上赛季末赛程 |
| 单场详情 | `get_fixture(1544371)` | 上赛季比赛 |
| 历史交锋 | `get_h2h(40, 50)` | 利物浦 vs 曼城 |
| 近期战绩 | `get_team_recent_fixtures(541)` | 皇马历史比赛 |
| 球队名单 | `get_team_squad(33)` | 曼联名单 |
| 单场指数 | `get_fixture_odds(1379330)` | 155 行多机构指数 |
| 伤停 / 指数变动 | — | **空**（见「空表」说明） |

---

## 免责

演示与调试用种子数据，**非全量、非实时、不含当前赛季**；ID 口径以 API-Football 为主；
缺失一律为空，不代表真实赛果与市场结论。
