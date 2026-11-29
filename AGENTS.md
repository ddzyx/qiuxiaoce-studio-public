# 球小策 Studio 开发准则（仓库级）

> 本文件是**仓库工作区指令**：ZCode / Codex / DSH / Antigravity 等工具打开本项目时会自动加载根目录的 `AGENTS.md`
> （工作区指令文件名是固定的，放在 `.zcode/`、`.dsh/` 或 `.agents/` 里不会被加载；它们只放 MCP、技能、记忆、命令等扩展资源）。
> 这里只写**所有贡献者都适用**的规则；个人偏好、内部约定与业务边界见文末「私有补充」。

球小策 Studio 是**本地优先**的足球研究工作台（Vue3 + FastAPI + dsh 引擎 + 足球 MCP，本地源码部署）。**本项目实行面向 AI 开发**：仓库代码、接口说明与 `ai-docs/` 均作为 AI 可执行说明书维护。

## 0. AI 接手入口（每个新会话先执行）

1. 本文件是公开、受 Git 跟踪的项目级 AI 入口，必须保留在根目录；不要把它改成私人规则、移入隐藏目录或加入 `.gitignore`。
2. 若本机存在 `local/rules/AGENTS-私有补充.md`，开展代码、资产或配置修改前必须读取；不存在则正常继续，不将缺失视为代码不完整。本机若还有 `.dsh/`（开发期资源，不入库）：先读 `.dsh/README.md` 与 `.dsh/memory/MEMORY.md`，命中主题时按需读取 `.dsh/rules/`（`rules-backend`/`rules-frontend`/`rules-engine-assets`/`rules-data-source`/`rules-security`/`rules-release`/`rules-docs`）及 `.dsh/references/*.md`；不存在同样继续。
3. 私有补充只能收紧约束或补充个人环境，不能削弱本文件的凭据、安全、数据隔离和发布检查。出现冲突先说明，不默默覆盖安全要求。
4. 给人看的安装说明在 `README.md`，二次开发与产品资产调用说明在 `CONTRIBUTING.md`；公开 AI 任务书统一放 `ai-docs/`（见 9.1），代码定位首选 `ai-docs/AI代码地图--功能到文件索引-20261128.md`；产品运行规则不是本文件，而是 `engine-assets/rules/` 等资产。
5. **接到"部署/安装本项目"类任务时**，先完整阅读 `ai-docs/部署任务书--球小策Studio本地部署-写给编码AI-20261007.md` 再动手：含安全底线（只监听回环、凭据不入库、付费与登录交还用户）、环境自检、部署步骤与踩坑清单。
6. **接到"版本升级/拉取上游合并"任务时**，先读 `UPGRADING.md` 与 `engine-assets/support-kb/05-版本升级与二开代码合并.md`（先备份与建保护分支，严禁 `git reset --hard` 丢弃用户二开改动）。

## 1. 目录与入库边界

| 目录 | 作用 | 是否入库 |
|---|---|---|
| `web/` | 前端（Vue3 + Vite）；`dist/` 为构建产物 | 源码入库 |
| `server/` | 后端（FastAPI + SQLite）；`server/.env`、`.env.build`、`.env.test` 为本地凭据 | 源码入库，`.env*` 永不入库（`.env.example` 除外） |
| `config/` | 入库的契约文件（`env-contract.json` 凭据契约，只有键名） | 入库 |
| `engine-assets/` | 内置资产：技能、规则、数据字典、演示数据包、引擎补丁 | 入库 |
| `mcp-football/` | 本地足球数据 MCP 服务 | 入库 |
| `judgments/`、`ledger/` | 判断库与用量账本模块 | 只入库代码与建表脚本，`*.db` 忽略 |
| `scripts/` | 虚构演示包、静态演示站、发行包构建与安全审计 | 入库 |
| `docs/` | 维护者本地开发文档（技术方案、内部部署手册等） | **永不入库**（本机开发用） |
| `ai-docs/` | 公开 AI 任务书：部署任务书、上手指南、二开规范等 | **必须入库**，随功能开发同步维护（见 9.1） |
| `data/` | 运行时数据（领域库、工作区、材料、凭据、引擎家目录） | **永不入库** |
| `local/` | 私有文档（计划、开发日志、知识库、个人规则） | **永不入库** |
| `.zcode/` | 开发期工具（MCP 配置、开发技能、小助手） | 不入库（本机开发用） |
| `.dsh/` | DSH 开发期资源（规则细则、项目记忆、接手索引、开发技能） | 不入库（本机开发用） |
| `.agents/` | Antigravity 本机桥接配置（单向挂载 `.dsh/skills` 与命令软连接） | 不入库（本机开发用） |

## 2. 编码与语言规范

1. **全中文**：回复、解释、产出文档一律简体中文；技术术语可留英文但需中文语境解释。
2. **编码强制 UTF-8（无 BOM）**：读写显式 `encoding="utf-8"`；写完含中文的文档必须回读确认无乱码；严禁批量转码，发现乱码走单点手工修复。
3. **命名与文案**：产品名统一「球小策 Studio」（中英文间一个空格）；商标与软著未完成前不得标注已注册或使用 ®。

## 3. 凭据纪律（最高优先级，无例外）

1. **凭据只能持久化到本机凭据文件，按契约分类落点**：唯一事实来源是 `config/env-contract.json`，唯一读写入口是根目录 `qxc_credentials.py`。
   | 类别 | 内容 | 文件 |
   |---|---|---|
   | A | 本机配置与开发者凭据（模型密钥、网关地址等） | `server/.env`；设 `QXC_DATA_DIR` 时为 `QXC_DATA_DIR/config/.env` |
   | B | 运行期用户凭据（登录令牌、开放平台密钥、会话签名、插件密钥） | `<数据根>/config/credentials.env`，程序自管，**不得放进任何凭据仓、不同步、不分发** |
   | C | 构建期与脚本凭据（仅本地构建脚本） | `server/.env.build` |
   | D | 测试与联调凭据 | `server/.env.test` |
   | ENV | 只能由真实环境变量提供（`QXC_DATA_DIR`、`QXC_ASSETS_DIR`） | 不写进任何 .env |
   - **禁止**写入 JSON、SQLite、YAML、资产目录、日志、测试夹具或代码默认值——"已 gitignore" 或 "0600" 都不是例外理由。
   - 程序只能写 A、B 两类；C/D/ENV 与未登记的键由 `write_credentials` 直接拒绝。
2. **唯一加载入口**：进程入口在导入 `app.config` 之前调用 `qxc_credentials.load_into_environ()`（只载入 A 类非机密配置、不覆盖显式环境变量）；**禁止**再自行 `load_dotenv`。机密键一律经 `get_credential()` 现读，**禁止** `os.environ` / `os.getenv` 直读机密；需要给引擎子进程的机密在契约里标 `inject` 并经 `injected_env()` 注入。
3. **明文凭据严禁出现在被 git 跟踪的文件中**（代码/脚本/文档/注释/测试/示例/提交信息/日志输出）。第三方配置需引用密钥时只允许环境变量名（如 `apiKeyEnv: CPA_API_KEY`），且该键必须在契约登记。
4. **新增环境变量的固定步骤**：登记进 `config/env-contract.json`（类别、是否机密、读取方、`ai_note`）→ `python scripts/gen_env_docs.py` 重新生成 `server/.env.example` 与 `ai-docs/参考--环境变量与凭据说明-*.md` → `tests/test_credentials_contract.py` 必须通过。`.env.example` 不再手改。
5. **自检**：`GET /api/system/credentials-check` 与界面自检项「凭据配置」只报键名、类别、来源与问题，不返回值；排查配置问题先看这里。
6. **安全写入**：写密钥的临时文件在创建时即 0600（不是写完再收紧），随机临时名 + 原子替换 + 并发锁；`.env` 可为本机私有真源的符号链接，原子替换必须作用于链接目标并保留链接（`qxc_credentials.py` 已实现）。
7. **禁止原文取证**：扫描与报错只输出路径、行号、规则，不输出匹配值；OAuth 回调、SSE、日志不得记录 `code`/`token`/查询串。
8. **同步与上传白名单**：只同步明确业务字段，不同步配置目录、认证目录或凭据文件；材料/成果命中本机 A/B/C/D 任一类凭据或高置信密钥特征时必须拒绝上传（见 `server/app/services/credential_guard.py`）。

### 3.1 每次提交前的数据泄露自检（硬约束，人与 AI 同责，开源前尤其）

项目即将开源，任何一次提交都可能被公开——**每次 commit 前必须自检是否把本地开发密钥/数据库账号密码/运行数据打了进去**，钩子只是兜底，自检责任在提交者：

1. **暂存区审计零命中才可提交**：`server/.venv/bin/python scripts/security_audit.py --staged`（检查暂存区真实 blob，不是工作树替身）；常规巡检另跑不加参数的工作树审计。**禁止用 `--no-verify` 跳过提交钩子**；绕过钩子造成的泄露由提交者负责。
2. **逐项核对提交清单**：`git diff --cached --name-status` 里不得出现本机 `.env`/`.env.*`（`.env.example` 除外）、任何 `*.db`/`*.sqlite*`/数据库 dump/备份文件、`data/`、`local/`、`.zcode/`、`.dsh/`、`.agents/`、日志、安装包/构建产物、`.qxc-user` 用户自建资产，以及含真实连接串/密钥的配置示例或注释。
3. **内容复核**：提交的代码、测试夹具、文档、提交信息里不得出现真实主机/内网地址、数据库账号密码、API key、令牌——测试一律用运行时生成的假值（见 `server/tests/test_credential_security.py` 的写法）。
4. `server/.env.example` 由契约生成，只有键名与占位值；`python scripts/gen_env_docs.py --check` 必须通过。
5. **命中或疑似命中：立即停止提交**，不删证据、不二次外发，报告后处置——轮换被涉凭据；历史清除/重写必须单独授权。**不得通过修改审计规则、收窄扫描范围或拆分提交把命中"洗"进去。**
6. **开源/公开前追加**：`--history`（全部可达历史）与 `--tree <解包后的分发目录>` 审计；存在未处置的历史命中不得公开。本仓历史曾公开过，重新开源前另按私有补充的开源审查清单逐项复核。
7. `.githooks/pre-commit` 已实现同样检查（本机通过 `git config core.hooksPath .githooks` 启用；新克隆无 `.zcode/` 也放行）；构建脚本 `scripts/build_release_zip.py` 在打包前后各校验一次。
8. 审计只报路径/行号/规则，不输出匹配值；压缩包与 PE 内嵌内容不解包时必须如实报告"不完整"，**不得通过收窄扫描范围凑通过**。

## 4. 本地启动与端口

| 服务 | 端口 | 启动 |
|---|---|---|
| web 前端 | 5173 | `cd web && npm run dev` |
| server 后端 | 8620 | `cd server && source .venv/bin/activate && python singleton.py`（或 `server/entry.py`，后者内嵌 mcp） |
| mcp-football | 8601 | `python mcp-football/server.py`（数据源逐次解析，改动即时生效） |

- 执行 `python`/`pip`/`uvicorn` 前先激活 `server/.venv`，或用 `server/.venv/bin/python` 绝对路径。
- 依赖钉死在 `server/requirements.txt`；改动钉版必须跑一遍隔离回归。
- 前端样式排查先清缓存：`rm -rf web/node_modules/.vite`。
- **数据源是可插拔插件，运行时不直连数据库**：Agent 只看到 `football-data` 门面那一套工具，
  门面按 `data/config/datasource.json`（`{sources:[{id,enabled}], strategy}`）把数据工具路由到数据源插件；
  第一个启用的源是主源，策略 `primary_only`（默认）或 `fallback`（主源空/出错时查下一个源并标注来源）。
  - 内置 `builtin-demo`：100% 虚构只读演示包 `engine-assets/data-pack/football_demo.db`（2 个虚构联赛、16 支虚构球队、64 场完整赛程/交锋/伤停/阵容/市场参考值与 `custom_fields`，由 `scripts/build_demo_pack.py` 生成；只显式启用，**不作为任何默认兜底**）；
  - 内置 `builtin-qxc-cloud`：走开放平台接口（按账号点数计费，登录后自动领取密钥）；
  - 官方 `official-local-import`：用户自己导入的本地数据（`数据 · 数据导入` 页，实体 ID 前缀 `local:`），
    随发行版预装、可卸载；
  - 第三方数据源插件按 `qxc.datasource.v1`（`plugin-sdk/schemas/datasource.v1.json`）实现，由门面 stdio 拉起。
  - **实体 ID 一律带源前缀字符串**（`demo:42` / `local:88` / `qxc:12345`）：数据工具入参、判断库 `fixture_id`、
    材料与报告引用都存带前缀 ID；跨源同一实体的映射由 `wb_entity_links` 手工确认（`/api/data/entity-links`）。
  - 开发/测试可用 `QXC_DATASOURCE=demo|qxc_cloud|local` 强制单源（覆盖配置文件，仅调试用）。
- 本项目采用本地源码部署（仅监听本机回环 `127.0.0.1`）与纯静态 `/demo/` 虚构演示；R2 远程模式、Tauri 桌面壳与 `QXC_MODE=showcase` 已移除，不得在公开文档中重新引入或承诺远程服务端部署。

## 5. 硬约束（违反即返工）

1. **功能必须 GUI 交付**：用户功能一律做成界面面板，CLI 只是实现与验证手段，不计为交付。
2. **UI 改动必须浏览器截图自查**后才能交付（浏览器不可用时如实说明并留待人工确认，不得声称已截图）。
3. **数据缺失明示"暂无"，不编造**；实体（球队/联赛）必须 ID 驱动，名称只用于展示与候选。
4. **解耦三铁律**（dsh 引擎）：只用 PyPI 钉版本依赖；不 fork 不改内核（只走官方扩展点）；业务层不 import SDK 类型（只依赖 `server/app/engine/adapter.py` 接口）。
5. **用后即焚**：临时代码（`debug_*`、一次性脚本）验证后立即删除。
6. **开发期不做向后兼容**：不保留废弃字段、不写迁移兜底、不做双格式解析；以最新实现为唯一事实。

## 5.1 AI 可读接口契约（硬约束）

调用本项目接口与工具的主要是 AI（研究中的 Agent、部署/二开的编码 AI），返回值与报错必须让 AI 不看代码就能判断下一步：

1. **后端 JSON 接口统一外壳**：成功 `{code, msg, data, ai_note, request_id}`；失败多 `error: {type, fix, retryable, context}`、`data` 为 null，HTTP 状态与 `code` 一致。实现在 `server/app/contract/`，路由一律 `APIRouter(..., route_class=QxcRoute)`，端点直接返回业务数据或 `ok(data, msg=, ai_note=)`；SSE、文件下载、重定向不套外壳。
2. **错误只用注册表错误码**：`raise QxcError("错误码", **上下文)`；通用码在 `contract/errors.py`，模块码在 `contract/codes/<模块>.py`，全局唯一。**禁止** `HTTPException`、裸字符串报错、把英文 SDK 原始报错直接透给调用方；上下文不得含凭据、令牌、URL 查询串。
3. **每个端点必须登记 ai_note**：`contract/routes_notes/<路由模块>.py`，键为端点函数名，三段式——给什么（关键字段名）/ 何时会空或缺及真实原因 / 下一步怎么做、禁止做什么。`fix` 写可直接执行的动作，禁写「请稍后再试」「联系客服」「未知错误」。
4. **MCP 工具同口径**：返回 `{data, source, coverage:{status, reason}, ai_note}` 或 `{data: null, error:{type, fix}, ai_note}`；工具说明写清给什么、何时会缺、缺了改用哪个工具，并写明禁止凭训练知识补全。
5. **前端只走 `web/src/api/client.js`**：失败统一 `ErrorNotice`（含「复制给 AI」，复制前脱敏）；不得自行解析响应体或读 `detail`。
6. **文档与代码同源**：改接口后运行 `python scripts/gen_api_docs.py` 重新生成 `ai-docs/参考--接口与错误码速查-*.md`；`tests/test_ai_contract.py`（外壳、说明、错误码、文档一致）与 `tests/test_mcp_contract.py` 必须通过。

## 6. 引擎资产写入规则（Skill / Agent 角色，实测契约）

dsh 对 Skill 的发现与命名有硬校验，写错会**静默跳过**（无报错、无诊断，只表现为"技能不生效"）：

- **只认扫描根的直接子项**：`<root>/<name>/SKILL.md` 或 `<root>/<name>.md`，嵌套 `**/SKILL.md` 不发现。内置技能一律放 `engine-assets/skills/<key>/SKILL.md`。
- **frontmatter `name` 必须等于目录名**，且匹配 `^[a-z0-9]+(?:-[a-z0-9]+)*$`；中文名会被丢弃。显示名只能放正文。
- 必填 `name` + `description`；可选 `whenToUse` / `metadata` / `disable-model-invocation` / `user-invocable`。
- **用户自建资产全部落数据根 `data/user-assets/`**（随 `QXC_DATA_DIR` 迁移，永不入库、不随安装包分发），`engine-assets/` 运行时只读、任何代码不得往里写文件：
  - Skill：`data/user-assets/skills/<key>/SKILL.md`，目录内写 `.qxc-user` 标记（"这是用户资产"的机器标识；无标记即视为内置只读）；
  - 自定义 Agent 角色：`data/user-assets/agents/<key>.md`，宿主 Skill `data/user-assets/skills/user-agents/SKILL.md` 由程序生成（Skill 面板禁止改写/删除，其角色在「Agent 角色」页维护）。
  - 引擎经 `DSH_HOME/skills` 链接农场逐项软链发现三来源：内置 `engine-assets/skills/*`、用户 `data/user-assets/skills/*`、商店已装；**同名冲突时内置优先**，用户同名资产不覆盖内置（工坊列表标注 `conflict: true`，需改名另建）。
  - 旧布局（`engine-assets/skills/` 下带 `.qxc-user` 的目录与 `user-agents/roles/*.md`）由启动时的迁移函数一次性搬到数据根并删除原位置，不做兼容读取。
- 引擎的 `read` 只解析工作区（`data/workspace`）相对路径，所以角色档案与数据字典会镜像到工作区后才能被读到。
- 完整编写规范见 `ai-docs/开发规范--Skill-Prompt-Agent资产编写创建规范-20261005.md`。

## 7. 命令与提交规范

- 终端命令直接执行，无需逐条确认；删除用 `rm -f`/`rm -rf`；不可逆操作（强推、重写历史、删非本任务文件、触碰生产数据源）执行前一句话说明。
- 提交信息用简体中文，格式如 `fix(数据视图): 修复xx`，不使用反引号；**只 add 本次任务相关文件，禁止 `git add -A`**。
- **任务完成后不自动提交**，等用户示意。
- **「提交」与「发版」是两件事，不得混用**：
  - 用户说「提交 / 推送」= 提交并推送到**本项目仓库**（私有 `origin`），按本节规范执行；
  - 用户说「发版 / 发布版本 / 推公开仓」= 发布到**开源公开仓**，走维护者发版流程（本机 `.dsh/` 资源），不是一次普通提交；
  - 不得把日常提交直接推到公开仓；也不得把发版简化成普通提交。

## 8. 交付前自检

```bash
server/.venv/bin/python scripts/security_audit.py            # 工作树（含未跟踪）凭据零命中
git diff --check                                            # 无空白/格式问题
server/.venv/bin/python scripts/gen_env_docs.py --check      # .env.example / 凭据说明与契约一致
server/.venv/bin/python scripts/gen_api_docs.py --check      # 接口与错误码速查与代码一致
cd server && .venv/bin/python tests/test_credentials_contract.py   # 凭据契约与代码一致
cd server && .venv/bin/python tests/test_ai_contract.py      # AI 可读接口契约
cd server && .venv/bin/python tests/test_mcp_contract.py     # MCP 工具返回契约
cd server && .venv/bin/python tests/test_foundation.py      # 地基回归（另有 7 套单元 + 活体 F1/F2/P5）
```

**提交前按 3.1 完成数据泄露自检**（暂存区审计 + 提交清单逐项核对 + 内容复核），并对本次改动做一次 diff 复核，确认没有夹带运行数据、凭据或无关文件。

## 9. 以后新增或修改规则、Skill、Prompt、配置时的归类要求

先判断“谁读取、是否必需、是否含个人信息”，再选择落点；禁止直接把所有开发资料公开，也禁止把产品必需资产藏进私人目录。

| 内容 | 落点 | Git 策略 |
|---|---|---|
| 所有贡献者及其 AI 都适用的开发规则 | 根 `AGENTS.md`；详细解释放 `CONTRIBUTING.md` / `ai-docs/` | 必须入库 |
| 客户端 AI 使用的业务规则、内置 Skill、角色、记忆种子、数据字典 | `engine-assets/`；内置快捷指令定义在 `server/app/services/builtin_prompts.py` | 必须入库，禁止依赖私有开发文件 |
| 本人 IDE 配置、私人开发 Skill、小助手、内部环境与业务约定 | `.zcode/`、`.dsh/`、`.agents/`、`local/`；跨项目偏好可放用户级指令文件 | 不入库，文件留本机正常使用 |
| 值得共享的通用开发 Skill / MCP 配置示例 | 审核后显式存于公开文档或独立共享模板路径 | 仅审核后的共享副本入库，不解除整个 `.zcode/` 的忽略 |
| 用户自建 Skill、Prompt、角色和运行记忆 | 现有个人资产/运行数据落点 | 不入库、不随安装包分发 |
| 最终用户及其编码 AI 使用的任务书（部署/使用/二开指南） | `ai-docs/` | 必须入库，随功能开发同步维护（见 9.1） |
| 维护者本地开发文档（内部技术方案、部署手册等） | `docs/` | **永不入库**；公开文档不得引用其中的文件 |
| 真实密钥、令牌、签名 secret | 本机 `.env` | 永不入库、同步或分发 |

### 9.1 公开 AI 文档（ai-docs/）维护要求（硬约束）

`ai-docs/` 是给最终用户编码 AI 与二开 AI 看的产品资产，维护要求如下：

1. **改代码必同步 AI 说明书（硬约束）**：每次修改代码、路由、前端组件、配置项或文件结构时，必须同批检查并同步更新对应的 AI 说明书——`ai-docs/AI代码地图--功能到文件索引-20261128.md`、受影响的 `ai-docs/` 任务书、`scripts/gen_api_docs.py` / `scripts/gen_env_docs.py` 生成的速查文档，以及新改文件的中文文件头与函数注释；只改代码不同步 AI 说明书视为交付不完整。
2. **读者定位**：默认读者 AI 没有任何内部上下文，文档必须自包含，不引用 `docs/`、`local/`、`.zcode/`、`.dsh/`、`.agents/` 或任何不入库文件与内部系统信息。
3. **两个目录不得混放**：维护者本地开发文档只放 `docs/`（不入库）；发现 `ai-docs/` 出现内部信息或引用私有文档，按返工处理。
4. **任务书文体**：目标与验收标准 → 安全底线 → 分步操作（含验证）→ 已知坑清单 → 必须停下来问用户的操作（登录/付费/凭据/公网暴露）→ 收尾汇报。
5. **索引与命名**：新增文档登记进 `ai-docs/README.md`；命名 `主题--标题-YYYYMMDD.md`；一篇覆盖一个场景。
6. **提交自检适用**：`ai-docs/` 属于被跟踪文件，提交前同样过 3.1 数据泄露自检。

每次规则变更必须检查：

- 公开 `AGENTS.md` 与开发说明保持一致；本机私有补充存在时同步更新，缺失时不自动创建私人内容。
- 公开规范不得依赖个人绝对路径、私有仓库、私人 Skill 或某个专用 IDE 才能理解和运行；缺少 `.zcode/`、`.dsh/`、`.agents/` 不影响构建、测试、提交检查与产品运行。
- 修改忽略策略前检查文件是否已跟踪；停止跟踪保留本机文件。`.gitignore` 不是强制安全边界，提交钩子必须拒绝强制暂存的私人目录和真实凭据。
- 检查待提交范围、执行凭据审计；从公开文件生成的安装/发布资源不包含私人目录。停止跟踪不等于清除历史，未经授权不得重写或强推历史。

个人偏好与内部约定由本机用户级指令及 `local/rules/AGENTS-私有补充.md` 承载。公开入口只引用这个可选相对路径，不复制其私有内容。
