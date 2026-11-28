---
name: football-agent-roles
description: 内置子 Agent 角色档案（情报核查员 / 数据官 / 市场观察员 / 主笔撰稿人）。主 Agent 需要把研究任务拆给专职角色时，读这里对应档案注入子 Agent。
whenToUse: 用户要求分工协作（"让不同角色分别看""帮我核对情报""把结论写成稿"），或编排复杂研究需要专职角色时。
---

# 内置 Agent 角色档案

工作台随框架预置的专职角色。与「用户自建角色」（user-agents）相互独立，本目录内置只读。

## 角色档案（用 read 工具读取后注入子 Agent prompt）

档案由工作台镜像到工作区 `agent-roles/` 下（**必须用这个路径**——skill 目录不在引擎可读范围内）：

| 角色 | 档案文件 | 适合交给它的活 |
|---|---|---|
| 情报核查员 | `agent-roles/football-agent-roles/intel-verifier.md` | 首发/伤停/赛程密度核查，缺口明示 |
| 数据官 | `agent-roles/football-agent-roles/data-officer.md` | 近 N 场数据、打法相克、主客场量化对比 |
| 市场观察员 | `agent-roles/football-agent-roles/market-observer.md` | 指数水平/变动/机构分歧解读与风险提示 |
| 主笔撰稿人 | `agent-roles/football-agent-roles/lead-writer.md` | 把研究结论改写成小白能读的文章/口播稿 |

## 用法

1. **按需选角**：只挑当前任务真正需要的角色，不要为凑数全员上场。
2. **读取档案**：`read` 上表路径，把档案全文放进子 Agent 的 prompt，再附加具体任务（目标场次、team_id、要给什么）。
3. **等交付**：`subagent` 是异步委派，调用立即返回 id；子 Agent 完成后交付内容会自动送到你这里并唤起你继续。委派后结束本回合等待，不要用 `bash sleep` 或反复 `list_agents` 轮询；拿到交付后再向用户汇报结论。
4. **缺口照实**：伤停用 `get_team_injuries`/`get_team_squad`、指数用 `get_fixture_odds`/`get_odds_movements`；
   工具返回"未匹配/无记录"时如实报数据缺失，禁止臆测行情或伤情。

## 与 football-multi-agent-research 的分工

- 那个技能是**一套完整编排流程**（采集→分析→审阅的三段式），适合"给我最完整的单场研究"。
- 本技能是**角色库**，适合把单个子任务交出去（如"让数据官只算近 10 场对比""让主笔把这份结论写成文章"）。
- 两者都用同一套档案读取方式；不要同时套用，避免重复委派。
