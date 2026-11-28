# 个人足球数据标准字典 v1.0（PERSONAL_DATA_DICTIONARY）

> 本字典是球小策工作台「数据清洗 / 多源对齐」的唯一口径：**不管用户带来什么来源的数据（Excel、CSV、自己记录的情报、第三方导出、手打表格），清洗的终点都是这里定义的标准表**。
> 表结构面向个人用户做了精简与扩展设计：核心 8 表 + 进阶 2 表，便于多来源足球数据统一对齐与研判。
> 本字典随框架开源分发。

---

## 一、实体身份模型：三层结构（本字典的基石）

不同来源的数据 ID 不统一，是数据关联最难的一环。本字典用**三层身份模型**解决：

| 层 | 载体 | 规则 |
|---|---|---|
| 锚（主键） | **标准名** | 唯一能从 100% 用户数据推导出的键。teams/leagues/players 以标准名为自然键 |
| 桥（挂接） | **qxc_id（可选列）** | 球小策系统实体 ID。挂得上 → 与球小策库联查、进深研流；挂不上 → 独立可用，不影响任何功能 |
| 存（透传） | **source_ids（JSON 列）** | 数据自带的第三方 ID（如 apifootball、fotmob）原样保存，重跑清洗不丢、可复用匹配 |

### 标准名约定

- 默认用**简体中文常用译名**（如「曼联」「皇家马德里」「英超」），与球小策 MCP 展示名一致；
- 英文名、繁体、昵称（红魔）、旧译名一律进 `aliases` 别名集合，不另立标准名；
- 一个实体永远只有一个标准名；发现两个标准名指向同一实体时，合并到先建立的，另一个进 alias_map。

### 匹配阶梯（清洗时自动挂接 qxc_id，由高到低）

1. 数据自带 qxc_id（从本系统导出过的）→ 直接使用；
2. 源 ID 命中 `source_ids` 缓存 → 复用上次匹配结果；
3. 标准名直接命中 teams/leagues 表；
4. 经 `alias_map` 归一（简繁/中英/昵称）后命中，可调用 `mcp__football__search_teams` / `search_leagues` 用球小策别名资产做候选解析；
5. 全部落空 → 保留归一后的标准名、标记「未挂接」，**数据照常入库使用**。

低置信度匹配（模糊命中、多候选）必须输出**名对名确认清单**（如「曼联 → 曼联（球小策 33）对吗？」），由用户确认后写入 `confirmed=1`。禁止把未确认的模糊匹配当作确定事实使用。

### 特殊实体自然键

- **fixtures**：（match_date + home_team 标准名 + away_team 标准名 + league 标准名）；
- **players**：（player_name + team 标准名 + birth_date）——生日缺失时用「球队+姓名」弱键并标注低置信。

---

## 二、数据落点与文件形态

清洗产物全部落在工作区 `datasets/` 目录（引擎工作目录内）：

```
datasets/
├─ _INDEX.md              # 数据集总览：每张表的行数、来源、最近清洗时间、质量摘要
├─ _DISCARD_LOG.md         # 舍弃清单：原文摘要 + 舍弃原因 + 行数（可追溯，不悄悄丢）
├─ _CLEANING_LOG.md        # 清洗日志：每次清洗做了什么（识别/映射/合并/舍弃/待确认）
├─ alias_map.csv           # 跨数据集共享的别名归一映射（活文件，只增不删）
├─ teams.csv               # 标准 8 表（全库统一一份，多来源合并写入）
├─ leagues.csv
├─ fixtures.csv
├─ team_match_stats.csv
├─ odds.csv
├─ injuries.csv
├─ intelligence_notes.csv
├─ standings.csv           # 进阶（有数据才有此文件）
├─ players.csv             # 进阶
└─ player_match_stats.csv  # 进阶
```

- **文件编码一律 UTF-8（无 BOM）**；CSV 用逗号分隔、字段含逗号/换行时按 RFC 4180 加引号；
- 多来源数据**合并写入同一套标准表**（统一分析才是价值所在），不按来源分文件夹；来源差异记录在 source_ids 列与清洗日志；
- 同一自然键重复行 → 合并（更完整/更新的一方为准，被覆盖信息记入清洗日志）；
- 用户上传的**原始文件只读**，清洗永远写新产物，绝不改写原件。

---

## 三、通用约定（所有标准表适用）

| 约定 | 规则 |
|---|---|
| extra 列 | 每张标准表最后必有 `extra` 列（JSON 文本），收容用户自有字段——**自有字段永不丢弃**；同一字段出现两次以上时，在字典修订中考虑转正 |
| source_ids 列 | JSON 文本，如 `{"apifootball": 33, "fotmob": "9876"}`；没有就留空 |
| qxc_id 列 | 整数，球小策系统 ID；未挂接留空 |
| 日期 | `YYYY-MM-DD`；日期+时间用 ISO 8601（`YYYY-MM-DD HH:MM`）；**时区未知必须显式标注**（列值后缀 `?` 或在 README 声明），严禁臆测时区 |
| 枚举值 | 用本字典定义的小写英文枚举（见各表），不用中文入枚举列 |
| 缺失 | 留空（CSV 空字段）；**严禁填 0、N/A、"无"冒充真实值**——「没有数据」和「数据是零」是两回事 |
| 数字 | 赔付类保留 2-3 位小数；进球数整数；百分比存数字不带 % 号（55.3 表示 55.3%） |
| 布尔 | 1/0 |

---

## 四、核心 8 表定义

### 1. teams（球队）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| standard_name | TEXT | ✔ | 主键。简体中文常用译名 |
| aliases | TEXT |  | JSON 数组：所有已知别名（含英文名/繁体/昵称/旧译名） |
| country | TEXT |  | 国家/地区 |
| current_league | TEXT |  | 当前主要赛事的标准名（引用 leagues.standard_name） |
| founded | INT |  | 成立年份 |
| qxc_team_id | INT |  | 挂接列（球小策 team_id） |
| source_ids | TEXT |  | 透传列（JSON） |
| extra | TEXT |  | 扩展列（JSON） |

### 2. leagues（联赛/杯赛）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| standard_name | TEXT | ✔ | 主键。如「英超」「欧冠」 |
| aliases | TEXT |  | JSON 数组 |
| country | TEXT |  | 国家/地区（国际赛事填 World/UEFA 等） |
| league_type | TEXT |  | 枚举：`league` / `cup` |
| season_format | TEXT |  | 枚举：`cross_year`（跨年制，如 2025-2026）/ `calendar_year`（自然年制，如 2026） |
| qxc_league_id | INT |  | 挂接列 |
| source_ids | TEXT |  | 透传列 |
| extra | TEXT |  | 扩展列 |

### 3. fixtures（赛程赛果——核心表）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| match_date | TEXT | ✔ | 本地日期 `YYYY-MM-DD` |
| match_time | TEXT |  | `HH:MM`（24 小时制） |
| match_ts | INT |  | UTC 时间戳（精确时间可得时填，二选一） |
| timezone_known | INT |  | 1=时区明确 0=未知/未标注 |
| league_standard_name | TEXT | ✔ | 引用 leagues |
| season | TEXT |  | 如 `2025-2026` / `2026` |
| round | TEXT |  | 轮次（第 28 轮 / 半决赛） |
| home_team | TEXT | ✔ | 主队标准名 |
| away_team | TEXT | ✔ | 客队标准名 |
| status | TEXT | ✔ | 枚举：`scheduled` / `finished` / `live` / `postponed` / `canceled` / `unknown` |
| home_goals / away_goals | INT |  | 全场比分 |
| halftime_home / halftime_away | INT |  | 半场比分 |
| extratime_home / extratime_away | INT |  | 加时（淘汰赛） |
| penalty_home / penalty_away | INT |  | 点球大战 |
| cn_lottery_code | TEXT |  | 竞彩编号（如 周六001），非竞彩留空 |
| qxc_fixture_id | INT |  | 挂接列 |
| source_ids | TEXT |  | 透传列 |
| extra | TEXT |  | 扩展列（场地/裁判/天气/观众等） |

自然键：（match_date + home_team + away_team + league_standard_name）。

### 4. team_match_stats（单场球队技术统计，EAV 结构）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| match_date / home_team / away_team / league_standard_name | TEXT | ✔ | 定位比赛（fixtures 自然键） |
| team_standard_name | TEXT | ✔ | 统计归属球队 |
| stat_name | TEXT | ✔ | 指标名（口径见下） |
| stat_value | TEXT | ✔ | 指标值（数字存纯数字文本） |

`stat_name` 常用口径（与主流来源对齐，英文）：`shots`（射门）、`shots_on_goal`（射正）、`ball_possession`（控球，数字不带%）、`total_passes`、`accurate_passes`、`corners`、`offsides`、`fouls`、`yellow_cards`、`red_cards`、`xg`（预期进球）、`xga`（预期失球）、`saves`。来源原文名不同时映射到上述口径；映射不上的原样保留并记入清洗日志。

### 5. odds（指数数据）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| match_date / home_team / away_team / league_standard_name | TEXT | ✔ | 定位比赛 |
| market | TEXT | ✔ | 枚举：`1x2`（胜平负）/ `handicap`（让球，selection 写让球数如 `-0.5`）/ `over_under`（大小球，selection 写大小球线如 `2.5`）/ `btts` / `correct_score` / `cs_lottery`（竞彩胜平负）/ `cs_handicap`（竞彩让球）/ `other` |
| selection | TEXT | ✔ | 选项：`home` / `draw` / `away` / `over 2.5` / `under 2.5` / 比分串等 |
| bookmaker | TEXT |  | 机构/来源名（竞彩官方填 `official-cs`） |
| price | DECIMAL | ✔ | 赔付值 |
| stage | TEXT | ✔ | 枚举：`opening`（初值）/ `closing`（临场终值）/ `live` / `snapshot`（一般时点） |
| captured_at | TEXT |  | 采集时间（ISO 8601） |
| source_ids | TEXT |  | 透传列 |
| extra | TEXT |  | 扩展列 |

> 与球小策库市场取值的对照（查询工具用库口径，清洗落表用本字典口径）：`1x2` ↔ `1x2`；`handicap` ↔ `AH`；`over_under` ↔ `OU`；`btts` ↔ `BTTS`。两套词汇各有上下文，别混用。

### 6. injuries（伤停禁赛）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| team_standard_name | TEXT | ✔ | 所属球队 |
| player_name | TEXT | ✔ | 球员名（原文，不强制归一） |
| injury_type | TEXT |  | 类型（肌肉伤/红牌停赛/国家队征调…） |
| status | TEXT | ✔ | 枚举：`out`（确定缺席）/ `doubtful`（存疑）/ `returned` |
| reported_date | TEXT |  | 情报日期 |
| expected_return | TEXT |  | 预计回归（宽松文本，如「2 周后」「11 月初」） |
| source | TEXT |  | 情报来源 |
| source_ids | TEXT |  | 透传列 |
| extra | TEXT |  | 扩展列 |

### 7. intelligence_notes（用户情报笔记——个人工作台独有）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| note_date | TEXT | ✔ | 记录日期 |
| team_standard_name | TEXT |  | 关联球队（可空） |
| match_ref | TEXT |  | 关联比赛（`日期 主队 vs 客队`，可空） |
| category | TEXT | ✔ | 枚举：`injury`（伤停）/ `form`（状态）/ `motivation`（战意）/ `rumor`（消息）/ `note`（其他） |
| content | TEXT | ✔ | 情报内容（原文保留） |
| confidence | TEXT | ✔ | 枚举：`high` / `mid` / `low` |
| source | TEXT |  | 情报来源（自记/网络/转述） |
| extra | TEXT |  | 扩展列 |

### 8. alias_map（别名归一映射——机制核心，活文件）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| entity_type | TEXT | ✔ | 枚举：`team` / `league` / `player` |
| alias | TEXT | ✔ | 原始写法（清洗中遇到的原文，保留原样） |
| standard_name | TEXT | ✔ | 归一目标（标准名） |
| matched_by | TEXT | ✔ | 枚举：`exact` / `alias` / `fuzzy` / `mcp_search` / `manual` |
| confidence | DECIMAL |  | 0-1；`manual`/`exact` = 1.0 |
| confirmed | INT | ✔ | 1=用户已确认 0=自动匹配 |
| qxc_id | INT |  | 匹配时顺手挂接的系统 ID（可空） |
| created_at / updated_at | TEXT |  | ISO 8601 |

唯一约束：（entity_type, alias）。**只增不删**——发现写错用「新增正确行 + 清洗日志记录」纠正，历史映射是资产。

---

## 五、进阶 2 表（有则清洗，无不影响主流程）

### 9. standings（积分榜快照）

league_standard_name / season / team_standard_name / `rank` / points / played / win / draw / loss / goals_for / goals_against / snapshot_date（快照日期）/ extra。

### 10. players + player_match_stats（球员级）

- **players**：player_name / team_standard_name（当前所属，可空）/ position / nationality / birth_date / qxc_player_id / source_ids / extra；
- **player_match_stats**：比赛自然键 + player_name + team_standard_name + stat_name + stat_value（EAV，同 team_match_stats）。

---

## 六、留/舍判定（清洗第一道工序）

| 判定 | 规则 |
|---|---|
| ✅ 留 | 可映射到任一标准表——直接映射或拆分派生（如从「2-1」拆出全场/半场、从「周六001」派生竞彩编号） |
| ⚠️ 待定 | 缺关键字段但可补问（如无日期的队名清单）——会话内问一句再定，不强猜 |
| 🚫 舍 | 与足球赛事无关的内容；定位不到实体且字段不可解释的碎片。**舍弃必须落 `_DISCARD_LOG.md`**（原文摘要 ≤50 字 + 原因 + 行数），可追溯、可恢复 |

清洗报告（会话内输出 + 写入 `_CLEANING_LOG.md`）固定包含：识别了什么结构、进了哪几张表各几行、挂接成功/未挂接数、待确认清单、舍弃清单摘要。
