---
name: football-material-prep
description: 足球赛事材料整理。从本地足球数据库（MCP 工具）拉取赛程、球队、交锋、近况、伤停与指数数据，整理成标准化材料包落盘到 materials/ 目录，供后续单场研究或比较分析使用。
whenToUse: 用户要求准备/整理某场比赛或某天的数据材料（"帮我准备 XX 的数据""把这场的数据拉出来"）时；开始任何单场研究或比较分析之前，若材料尚不存在时。
---

# 足球赛事材料整理

你的任务是把原始数据整理成**可直接被分析使用的材料包**。你是数据整理员，不做预测结论。

## 工具地图

所有足球数据通过 `mcp__football__*` 工具获取（只读，ID 驱动）：

| 工具 | 用途 |
|---|---|
| `mcp__football__search_teams` | 名称/别名 → canonical team_id（分析第一步永远是它） |
| `mcp__football__search_leagues` | 名称/别名 → league_id |
| `mcp__football__get_team` | team_id → 球队详情（中文名、国家、主场、xG/xGA） |
| `mcp__football__list_fixtures` | 日期(+联赛/球队) → 赛程列表（含竞彩编号、比分、状态） |
| `mcp__football__get_fixture` | fixture_id → 单场详情 |
| `mcp__football__get_h2h` | 两 team_id → 历史交锋汇总 |
| `mcp__football__get_team_recent_fixtures` | team_id → 最近完赛记录（近况） |
| `mcp__football__get_team_injuries` | team_id → 最新伤停快照（未匹配 = 数据缺失，非"无伤停"） |
| `mcp__football__get_team_squad` | team_id → 当前名单 |
| `mcp__football__get_fixture_odds` | fixture_id → 多机构指数快照 |
| `mcp__football__get_odds_movements` | fixture_id → 指数变动日志（INITIAL 为初值） |
| `mcp__football__build_match_pack` | fixture_id → **标准赛前数据包**（qxc.matchpack.v1：近况/交锋/主客场统计/积分/伤停/阵容/指数/天气等，所有数据源通用） |

> **单场优先用标准数据包**：`build_match_pack` 一次组装整场赛前数据，任何数据源都可用（缺失字段为 null 并列在 `pack_meta.missing`），**不要**再拆成十几次零散调用。开放平台数据源下它走一次全景包（按点数计费）。数据包里的 `postmatch` 是本场赛果，赛前分析禁止引用。需要包外字段时再用上面的细粒度工具。

## 工作流程

1. **解析目标**：确认用户要哪场比赛/哪天赛事。日期一律按北京时间；队名必须先经 `search_teams` 换成 canonical team_id，严禁用名称直接匹配数据。
2. **采集**：
   - 赛程：`list_fixtures(date)` 或按 league_id/team_id 过滤
   - 参赛双方：`get_team` × 2
   - 交锋：`get_h2h(home_id, away_id)`
   - 近况：`get_team_recent_fixtures` × 2（各取近 10 场）
3. **落盘**：写入 `materials/{date}/{home_vs_away}.md`（单场）或 `materials/{date}/schedule.md`（全天赛程），格式见下。
4. **伤停与市场面（单场包按需追加）**：单场材料包默认补 `get_team_injuries` × 2 与 `get_fixture_odds`；用户只看基础面对比时可跳过。返回"未匹配/无记录"照实写入缺口段。
5. **缺口标注**：查不到的数据（如无 xG、无交锋记录）必须在材料包中显式标注「数据缺失」，严禁留空或编造。

## 材料包格式（单场）

```markdown
# {主队中文名} vs {客队中文名} 材料包

- fixture_id / league / 开赛时间（北京时间）/ 场馆 / 竞彩编号
## 球队档案
| 项 | 主队 | 客队 |
| team_id / 中文名 / 国家 / xG / xGA |
## 历史交锋（按赛季）
## 近期战绩（主队近10 / 客队近10，含比分与对手）
## 伤停与名单（快照日期；未匹配/无快照写"数据缺失"）
## 市场面快照（胜平负/让球/大小球各方向区间与机构数；无记录写"暂无指数数据"）
## 数据缺口
```

## 反模式

- 禁止跳过 `search_teams` 直接猜 team_id
- 禁止把「0 条结果」写成「没有比赛」——先检查日期与过滤条件
- 禁止在材料包里写分析结论（那是单场研究 skill 的职责）
