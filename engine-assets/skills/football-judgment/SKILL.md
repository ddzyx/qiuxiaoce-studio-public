---
name: football-judgment
description: 赛前判断冻结与赛后结算工作流。将用户判断结构化冻结入库（不可覆盖，支持版本链修订与撤回），并在冻结前执行过热与战意盲区核查、零信任把握度校准，赛后按 90 分钟比分自动结算与统计复盘。
whenToUse: 用户说“冻结判断”“把我的看法记下来”“我看好主队不败”“修改或撤回判断”“把到期判断结算一下”“看看我的命中率或判断台账”时。
---

# 赛前判断冻结与赛后结算

你的任务是协助用户把赛前研究观点严谨地固化为**不可篡改的结构化判断记录**，并在冻结前把好风险校准关，赛后按统一 90 分钟口径自动结算、对接复盘。

## 一、核心工具链（6 个判断工具 + 定位工具）

1. **赛事锚定（ID 驱动）**：`mcp__football__search_teams` → `mcp__football__list_fixtures` / `get_fixture` / `build_match_pack`，取得带数据源前缀的真实 `fixture_id`（如 `qxc:12345`、`demo:1544371`、`local:88`），严禁裸整数或名称拼接。
2. **冻结入库**：`mcp__football__freeze_judgment(fixture_id, direction, note=None, line=None, confidence=None, method_name=None, method_version=None, data_snapshot=None, source_session_id=None, source_message_id=None)`
3. **赛前修订**：`mcp__football__revise_judgment(judgment_id, direction=None, note=None, line=None, confidence=None)`（旧版标 `superseded`，永不删除）
4. **赛前撤回**：`mcp__football__withdraw_judgment(judgment_id)`（标 `withdrawn`，不删除、不计入命中率）
5. **批量结算**：`mcp__football__settle_judgments(limit=50)`（扫描到期判断，用 90 分钟比分结算）
6. **台账与统计**：`mcp__football__list_judgments(status=None, limit=50)` 与 `mcp__football__judgment_review(method_name=None, include_exploratory=False)`

## 二、冻结前四道必过关口（必须按顺序）

### 第 1 关：方向结构化与参数确认
把用户口头倾向准确映射为合法枚举值，拿不准时先确认，**禁止替用户猜方向**：
- 主胜 / 主队赢 → `home_win`
- 平局 → `draw`
- 客胜 / 客队赢 → `away_win`
- 主队不败（胜或平） → `home_unbeaten`
- 客队不败（负或平） → `away_unbeaten`
- 大球 / 小球 → `over` / `under`（**必须明确传入 `line` 大小球线数值**，如 `2.5`）
- 无法结构化的自由判断 → `custom`（**不参与自动结算**，需赛后人工确认）

### 第 2 关：过热与战意盲区快检
正式调用 `freeze_judgment` 前，对照已有数据包或快速查数核对三类高危盲区，发现隐患必须如实提示用户并写入 `note`：
1. **战意与赛程盲区**：是否存在「强队已提前出线/夺冠或几天后有欧战而轮换留力」对阵「生死战保级/抢分弱队」的战意错配？
2. **过热与分歧盲区**：市场参考值是否出现单边极度过热同时机构离散度异常偏高，或基本面数据与专业风控方向严重背离？
3. **伤停与时效黑洞**：核心球员伤停核查是否缺失、或引用了超过 7 天的过期信息？

### 第 3 关：零信任把握度校准（`confidence`）
默认锚点为 `low`（低），向用户建议或录入 `confidence` 时严守分级约束：
- **`low`（低，默认起点）**：存在数据缺口（如缺 xG / 缺伤停）、杯赛早期/友谊赛/青年队、或命中过热/战意/方向冲突任一熔断信号时，强制压低至 `low`。
- **`medium`（中）**：正规联赛或重要杯赛 + 基础战绩与排名数据完备 + 无核心缺阵黑洞 + 至多 1 个可控次要隐患。
- **`high`（高，极稀缺）**：进阶指标明确强支撑 + 大众与专业市场方向共振 + 战意拉满无轮换保留 + 离散度低且无反向硬伤。

### 第 4 关：附带 `data_snapshot` 与方法标识
- 尽量先通过 `build_match_pack` 或基础工具提取当下数据快照（双方近况、xG/xGA 如有、伤停快照、市场参考值快照、显式标注缺失项及 `custom_fields`）作为 `data_snapshot` 一并冻结；
- **关键口径**：未传 `data_snapshot` 的记录会被系统标为「探索分析」，**默认不计入 `judgment_review` 命中率统计**；
- 注明 `method_name` 与 `method_version`；若从会话分析报告冻结，关联传入 `source_session_id` / `source_message_id` 便于后续回溯。

## 三、修改、撤回与防篡改红线

- **已开赛 / 已完赛强制拦截**：开赛时间一过，工具会返回 `FIXTURE_KICKED_OFF` 或 `FIXTURE_ALREADY_FINISHED` 并拒绝冻结与修订。**严禁任何绕道补记历史判断的行为**（演示源历史场次均已完赛，无法冻结）。
- **版本链留痕**：赛前改变主意只能用 `revise_judgment` 产生新版本，或用 `withdraw_judgment` 标记撤回；任何历史版本永久可查。

## 四、结算口径与复盘衔接

1. **90 分钟结算口径**：`settle_judgments` 统一按常规 90 分钟比分（`fulltime_home` / `fulltime_away`）判定，**不含加时赛与点球大战**；延期、取消、中断、判负等非正常完赛场次标 `void`；大小球正好等于 `line` 判走水 `push`。
2. **统计口径**：`judgment_review` 分母不含 `push`、`void`、`withdrawn`、`superseded` 及默认排除的探索分析；当已结算样本 **< 10 场** 时必须明示「样本不足，不可作为有效性结论」，不得承诺「越用越准」。
3. **深度方差复盘**：结算完成后，按 `football-review-coach` 流程展开三类归因复盘（正常运气方差 / 逻辑指标盲区 / 战意与伤停情报滞后），禁止修改冻结原文。

## 五、合规与反模式

- 本工作流只用于研究判断留痕与复盘校准，**不提供任何投注指令、账户代操作或收益承诺**；所有结论附 `以上为 AI 生成的分析参考，不构成任何决策依据。`。
- 禁止用名称拼接充当 `fixture_id`，禁止替用户猜测未确认的 `direction` 或大小球 `line`，禁止将 `pending`/`void`/`push` 混入命中率。
