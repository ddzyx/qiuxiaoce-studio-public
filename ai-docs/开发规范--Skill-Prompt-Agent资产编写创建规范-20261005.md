# 开发规范：Skill / Prompt / Agent 资产编写创建规范（2026-10-05）

> 适用范围：`engine-assets/` 下的内置资产（规则 / Skill / Agent 角色 / 记忆种子 / 数据字典）、`builtin_prompts.py` 内置快捷指令、以及用户经工坊自建资产所依赖的服务端机制。
> 本文是「怎么写才对」的定版规范，随仓库公开；二次开发与新增内置资产前必须通读。
> 背景：2026-10-05 三批内置资产落地后做了全量审核（11 处修复），本规范把审核中沉淀的硬规则固化为可复用标准。

---

## 一、资产类型与落点总表

| 资产 | 位置 | 生效机制 | 关键约束 |
|---|---|---|---|
| 全局规则 | `engine-assets/rules/NN-xxx.md` | rules_loader 文本级拼进 personaPrefix，生成派生 patch `data/dsh_home/patches/qxc-rules-merged.patch.yml` | 始终生效；改动下次引擎会话生效；文件名数字前缀决定顺序 |
| 内置 Skill | `engine-assets/skills/<kebab-key>/SKILL.md` | dsh skill-filesystem 扫描（软链 DSH_HOME/skills） | **只认扫描根直接子项**；frontmatter `name` 必须等于目录名且 kebab（`^[a-z0-9]+(?:-[a-z0-9]+)*$`），中文名会被静默丢弃；中文显示名放正文 H1 |
| 内置 Agent 角色 | `engine-assets/skills/<skill>/roles/<role>.md` | 主 Agent 用 read 工具读档案注入子 Agent prompt | **必须经工作区镜像引用**（见第二节）；格式 `# 角色：<名>` + 行为准则 + 输出 |
| 用户自建 Skill | 工坊写入 `<数据根>/user-assets/skills/<kebab-key>/SKILL.md`（默认 `data/user-assets/`，随 `QXC_DATA_DIR` 迁移） | 引擎经 `DSH_HOME/skills` 链接农场逐项软链发现（与内置同一套扫描根） | 目录内必须有 `.qxc-user` 标记（「这是用户资产」的机器标识）：无标记即视为内置只读。**`engine-assets/` 运行时只读，任何代码不得往里写**；与内置同名时内置优先，自建同名不生效（工坊列表 `conflict: true`） |
| 用户自建 Agent 角色 | `<数据根>/user-assets/agents/<kebab-key>.md`；宿主 Skill `<数据根>/user-assets/skills/user-agents/SKILL.md` 由程序生成 | 角色档案镜像到工作区 `agent-roles/user-agents/`，主 Agent 用 read 取 | key 必须 kebab（文件名即角色 key）；不要手改宿主 SKILL.md（每次角色增删改都会重写）；宿主目录禁止在 Skill 面板改写/删除 |
| 内置快捷指令 | `server/app/services/builtin_prompts.py` 的 `BUILTIN_PROMPTS` | 启动幂等种子进 `wb_prompts`（source=builtin） | `builtin_key` 全局唯一、只补不删、文案按 key 覆盖（内置行用户不可编辑）；云同步不同步内置行 |
| 记忆种子 | `engine-assets/memory/MEMORY.md` | 种子到工作区 `memory/`（四分区：用户偏好/研判风格/常用关注球队/教训与纠错） | 单行旧模板会被新模板安全替换；用户写过的索引不覆盖 |
| 数据字典 | `engine-assets/data-model/PERSONAL_DATA_DICTIONARY.md` | 清洗/对齐 Skill 的唯一口径；镜像进工作区 | 改字典 = 改口径，必须同步检查引用它的所有 Skill |

## 二、引擎可达性铁律（最容易踩的坑）

1. **引擎 read 工具只解析工作区（`data/workspace`）相对路径；`engine-assets/` 原件读不到**——2026-10-05 探针实锤：SKILL.md 里写 `roles/xxx.md` 这种相对 skill 目录的路径会静默失败（无报错，角色 prompt 丢失，研究质量骤降）。
2. 凡是要让模型 read 的文件，必须落在镜像区：
   - 角色档案 → `dsh_runner._ensure_asset_links()` 自动镜像到 `agent-roles/<skill>/<file>.md`（mtime 幂等）；
   - 数据字典 → 镜像到 `data-model/`；记忆种子 → `memory/`；材料 → `materials/`；产出 → `artifacts/`；数据集 → `datasets/`。
3. **SKILL.md / 角色档案里引用文件一律写工作区镜像路径**（如 `agent-roles/football-agent-roles/intel-verifier.md`），并附降级条款（读不到时口头复述职责，不得中断）。
4. 新增一类需要被 read 的资产时，必须同步在 `_ensure_asset_links()` 加镜像逻辑——不加就是静默不可用。
5. 服务端动态生成的资产索引（如 `_refresh_user_agents_index`）同样必须写镜像路径——2026-10-05 审核发现此处曾漏改。

## 三、工具口径（防幻觉）

1. Skill/角色里引用的工具名必须真实存在：当前 27 个 MCP 工具（`mcp__football__*`，数据 17 + 联网检索 1 + 判断 6 + 账本 3），以 `mcp-football/server.py` 的 `@mcp.tool` 为准。**写之前先核对签名与返回字段**，禁止凭印象写参数名。
2. 新工具上线后必须回填：全局 grep 所有声称「暂无工具 / 工具未覆盖」的旧表述（2026-10-05 第三批上线时回填了 6 处）。
3. 工具语义陷阱要在 Skill 里写死「返回 X ≠ 推断 Y」：`matched=False` ≠ 无伤停、`found=False` ≠ 无球员、`count=0` ≠ 指数未动、`velocity=None` ≠ 无变化、「没有数据」≠「数据为零」。
4. 委派类工具的硬口径：`subagent` 是异步委派，调用立即返回子 Agent id；子 Agent 完成后，其交付以「Agent <id> sent a message」「subagent <id> finished」消息自动送回主 Agent 并唤起新回合，工作台会等所有子 Agent 交付、主 Agent 汇总完毕才结束本轮。因此 Skill 里要写「委派后结束本回合等交付」，**不要**写 `run_in_background` 参数（该工具没有此参数），也不要让模型用 `bash sleep` 或反复 `list_agents` 轮询。并行委派 = 同一条消息里发多个 `subagent` 调用；`send_message` 可继续同一子 Agent（回执循环）。

## 四、表达合规（开源红线，去涉彩化）

| 规则 | 内容 |
|---|---|
| 禁用词 | 稳胆 / 必中 / 包赚 / 百分百命中 / 盘口 / 赔率 / 庄家（替代：研判倾向 / 大小球线 / 让球线 / 市场参考值 / 机构） |
| 允许的行业词 | 指数、赔付、让步、水位、凯利、离散度、机构态度（2026-10-05 用户定版的中间尺度） |
| 「竞彩」 | 官方产品名，可作客观字段引用（cn_lottery_code），但不得衍生投注指引 |
| 结论形态 | 一律「研判倾向 + 置信度」，严禁投注指令（买什么/跟单/重注/仓位） |
| 免责行（两版合法文本） | 对话内：`以上为 AI 生成的分析参考，不构成任何决策依据。`；发布成稿：`本文由 AI 辅助生成，仅供研究参考，不构成任何决策依据。`（R1 显式放行） |

提交前必跑：`grep -rn "盘口\|赔率\|稳胆\|庄家" engine-assets/`（回归里有「零盘口」闸）；红线五词自检按 AGENTS.md 5.1 节。

## 五、结构与质量基线（新 Skill  checklist）

- frontmatter：`name`（==目录名，kebab）+ `description`（是什么 + 何时用，给触发匹配用）+ `whenToUse`（用用户口语写触发场景）。
- 正文骨架：H1 中文显示名 → 角色定位一句 → 工具链（真实工具名 + 用途）→ 关键口径（返回值的坑）→ 工作流程 → 输出格式（Markdown 模板）→ 反模式（禁止清单）。
- 小白友好（全局 R3）：结论先行、术语跟白话解释、多对比少堆数。
- 数据缺口必须显式标注「暂无」并说明对置信度的影响；严禁编造。
- 落盘路径按 R5：研究/比较/复盘 → `artifacts/{date}/`；清洗产物 → `datasets/`（口径以数据字典为准）。
- 角色档案骨架：`# 角色：<名>` → 职责 → 工具与边界 → 输出模板 → 「不下结论」类边界声明（采集/核查类角色尤其要写）。

## 六、改动流程（改资产的标准动作）

1. 改资产文件 → 2. 判断是否需要镜像/种子机制配合（第二节）→ 3. 核对工具名与参数（第三节）→ 4. 禁词与红线 grep → 5. 跑隔离回归测试并补充断言 → 6. 生效验证：后端 uvicorn --reload 自动加载，MCP 改 docstring 需重启 8601；派生 patch 与镜像在下次引擎会话自动重建 → 7. 若涉对外口径或资产编写约定变化，同步更新 `ai-docs/` 文档。
- UI 联动（快捷指令进欢迎页 chips 等）需浏览器核查渲染。
- 提交规范按 AGENTS.md 第 7 节；等用户示意再提交。
