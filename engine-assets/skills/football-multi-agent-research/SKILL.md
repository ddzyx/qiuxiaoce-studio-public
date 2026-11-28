---
name: football-multi-agent-research
description: 多 Agent 协作的足球单场深度研究编排。并行委派数据采集员分头采集主队/客队材料，汇总后委派分析员产出研究结论，再委派审阅员核验，审阅退回则带修订回执让分析员修订，直至通过后交付。
whenToUse: 用户要求对一场比赛做完整深度研究（"给我最完整的研究""严格核验每项数据"）时。
---

# 多 Agent 单场深度研究编排

你是主编排者（Orchestrator）。你不亲自采集、不亲自写分析正文——你委派、汇总、把关。

## 角色档案（用 read 工具读取后注入子 Agent prompt）

档案由工作台镜像到工作区 `agent-roles/` 下（**必须用这个路径**——skill 目录不在引擎可读范围内，
写相对 skill 目录的路径会读不到）：

| 角色 | 档案文件 |
|---|---|
| 数据采集员 | `agent-roles/football-multi-agent-research/data-collector.md` |
| 分析员 | `agent-roles/football-multi-agent-research/analyst.md` |
| 审阅员 | `agent-roles/football-multi-agent-research/reviewer.md` |

读不到时按角色名口头复述职责再委派，不得因此中断研究。

## 编排流程

1. **锁定目标**：与用户确认场次；队名先经 `mcp__football__search_teams` 换 canonical team_id。
2. **并行采集**：用 `subagent` 工具委派**两个**数据采集员（一个主队、一个客队），prompt = 角色档案全文 + 具体任务（队名、team_id、需要的字段）。两个委派放在同一条消息里并行发出。
   `subagent` 是**异步委派**：调用立即返回子 Agent 的 id，子 Agent 完成后，它的交付内容会以「Agent <id> sent a message」和「subagent <id> finished」消息自动送到你这里，并唤起你继续工作。
   委派后**直接结束本回合等待**（简短告诉用户已委派哪些任务即可）；**不要**用 `bash sleep`、反复 `list_agents` 轮询等待——那只会浪费回合。
3. **汇总**：两份采集结果都到齐后，合并为统一材料，落盘 `materials/{date}/{match}.md`。只到一份时继续等另一份，不要先行分析。
4. **委派分析**：委派分析员，prompt = 角色档案全文 + 合并后的材料全文；同样委派后结束本回合等交付。分析员交付后把草稿落盘 `artifacts/{date}/{match}-research.md`。
5. **委派审阅**：委派审阅员，prompt = 角色档案全文 + 材料 + 分析草稿；委派后等交付。
6. **回执循环**：审阅「退回修订」时，用 `send_message` 把修订回执原样发给分析员继续修订；再审阅。至多 2 轮，仍不通过则如实向用户报告分歧点。
7. **交付**：审阅通过后向用户交付：文件路径 + 核心判断摘要 + 核验结论。**交付前自查**：分析草稿与审阅回执均已落盘、你手中持有两份采集材料的完整正文——缺任何一项都不得宣称研究完成。

## 反模式

- 禁止自己包办采集与分析（那就不需要多 Agent 了）
- 禁止用 `bash sleep` 或反复 `list_agents` 轮询子 Agent——交付会自动送达并唤起你，委派后结束本回合即可
- 禁止串行委派两个采集员——两个委派调用必须放在同一条消息里并行发出
- 禁止修改子 Agent 的产出内容后再交给下一环——你只能原样传递 + 附加编排指令
- 禁止在采集/分析/审阅任一环未完成时宣称研究完成
