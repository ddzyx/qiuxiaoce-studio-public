# 球小策 Studio 二次开发指南

本文件给开发者阅读；让 AI 研究或修改项目时，先让它读取根目录 `AGENTS.md`。这份公开入口随代码分发，不要求任何私人文件或指定 IDE。

## 1. 克隆后的完整性

公开源码包括前端、后端、足球 MCP、判断/账本模块和产品内置资产。依赖需按 `README.md` 安装，真实凭据由使用者在本机 `.env` 配置。

没有维护者的 `.zcode/`、`local/`、运行数据库或个人账号，不代表缺少产品代码：这些是私人开发环境和运行数据，不是产品依赖。请自行选择 ZCode 或其他开发工具；需要辅助 MCP/Skill 时自行配置，不需要复制维护者机器上的工具环境。

## 2. 给 AI 的读取顺序

1. 根 `AGENTS.md`：架构、安全、测试和文件归类要求。
2. `ai-docs/AI代码地图--功能到文件索引-20261128.md`：按「想改什么 → 改哪几个文件 → 跑什么验证」直接定位落点。
3. 本文件与 `README.md`：源码职责、手动安装与前后端热更启动步骤。
4. 如果本机存在 `local/rules/AGENTS-私有补充.md`，修改前按公开入口要求读取；没有就继续。工具不一定自动注入该文件，不能把“写了路径”说成“全文自动加载”。
5. 与当前改动相关的代码和公开 `ai-docs/` 任务书。私人补充不得放宽安全要求。

根 `AGENTS.md` 是开发 AI 的规则，不是客户端足球 AI 的规则。两者的读者和调用链不同。

### 开发环境：手动安装与前后端热更启动

日常二次开发推荐前后端分离热更（前端 5173 + 后端 8620 + 足球数据 MCP 8601）：

```bash
# 1. 安装后端依赖（Python 3.12 / 3.13）
cd server
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. 启动足球数据 MCP（端口 8601，按需独立启动；改数据源插件或 mcp-football 后重启）
cd ..
server/.venv/bin/python mcp-football/server.py

# 3. 启动后端（端口 8620，另一个终端）
cd server && source .venv/bin/activate
python singleton.py

# 4. 安装并启动前端热更服务（端口 5173，第三个终端）
cd web
npm ci && npm run dev
```

如只需验证生产托管产物（单命令同时托管 `web/dist` 与内嵌 MCP 8601）：

```bash
cd web && npm run build
cd ../server && .venv/bin/python entry.py
```

访问 <http://127.0.0.1:8620>（生产托管）或 <http://127.0.0.1:5173>（开发热更）。如前端样式异常，先执行 `rm -rf web/node_modules/.vite` 清缓存再构建。

### 面向 AI 开发：改代码必同步 AI 说明书

本项目将仓库代码、契约与 `ai-docs/` 统一作为给 AI 阅读的执行说明书。每次修改代码、路由、前端组件、配置项或文件结构时，必须同批同步以下 4 件事（只改代码不同步视为交付不完整）：

1. **代码地图**：核对并更新 [ai-docs/AI代码地图--功能到文件索引-20261128.md](ai-docs/AI代码地图--功能到文件索引-20261128.md) 中的反查表或文件职责清单。
2. **公开任务书**：若使用方式、部署、排障口径或插件规范发生变化，同步更新对应 `ai-docs/` 文档并在 `ai-docs/README.md` 登记索引。
3. **自动生成速查**：改了后端路由/错误码/`ai_note` 后跑 `server/.venv/bin/python scripts/gen_api_docs.py`；改了 `config/env-contract.json` 后跑 `server/.venv/bin/python scripts/gen_env_docs.py`。
4. **中文头注释与函数注释**：确保新建或修改的文件具备中文文件头注释（用途/所属模块/职责）及函数/类中文说明（输入/输出/副作用）。

同步完成后按需运行校验命令：

```bash
server/.venv/bin/python scripts/gen_api_docs.py --check
server/.venv/bin/python scripts/gen_env_docs.py --check
cd server && .venv/bin/python tests/test_ai_contract.py
cd server && .venv/bin/python tests/test_credentials_contract.py
cd server && .venv/bin/python tests/test_repository_rules.py
```

## 3. 产品内置 Skill、规则与 Prompt 如何被使用

### Skill：由客户端引擎发现，模型按任务选择

内置技能源文件在 `engine-assets/skills/<技能名>/SKILL.md`，frontmatter 定义名称、能力描述和适用场景。

后端准备引擎实例时，由 `server/app/engine/dsh_runner.py` 和 `server/app/services/store_service.py` 把内置技能及已启用商店技能挂到 `data/dsh_home/skills/`。引擎从扫描根的直接子项发现技能，向模型提供可用能力；模型按研究任务加载相应技能正文，并调用实际提供的工具。发现技能不代表每次研究一定会调用它，技能也不是可执行代码本身。

例如用户要求研究一场比赛，模型可以选择单场研究或材料准备技能，按其说明查询足球 MCP、整理材料并生成报告。数据由真实工具返回，不能因技能里写了工具名就认定工具存在。

角色档案与数据字典按需镜像到 `data/workspace/agent-roles/`、`data/workspace/data-model/`，因为引擎的文件读取受工作区路径约束。

### 规则：由业务适配层注入，不靠模型选择 Skill

源文件位于 `engine-assets/rules/`，由 `server/app/engine/rules_loader.py` 组织进引擎配置。应核查实际注入状态，不把文件存在等同于已经生效。根 `AGENTS.md` 和 `.zcode/` 不参与客户端业务规则加载。

### Prompt：快捷输入与个人模板

内置快捷指令定义在 `server/app/services/builtin_prompts.py`，启动时写入本机 `data/workbench.db` 的 `wb_prompts` 表。个人 Prompt 也保存在用户自己的运行库。界面使用模板预填研究内容；发送后才进入正常推演链路，不代表强制调用某个 Skill。

### 开发工具的 Skill：不要与产品 Skill 混淆

`.zcode/skills/` 的技能用于辅助开发者写代码、测试和设计，本仓默认不提交维护者的私人工具配置。需要公开通用开发技能时先审查内容、许可和凭据，再制作明确的共享副本或模板；不要解除整个私人目录的忽略。

## 4. 新规则与资产怎样存放

- 通用开发约束写根 `AGENTS.md`；面向最终用户/编码 AI 的任务书写 `ai-docs/`（随功能同步维护）；较长的开发说明写本文件。
- 客户端必需的业务能力写 `engine-assets/`，不得依赖 `local/` 或 `.zcode/`。
- 个人环境、内部约定写本机忽略目录。用户自建资产按现有标记与忽略规则存放，不能并入内置资产发布。
- 所有真实凭据只存本机 `.env`；示例只给变量名或占位值。
- 修改后核对 Git 跟踪状态、凭据扫描及公开文档一致性。私人文件从跟踪中移除只影响后续版本，不会抹去旧历史。

## 5. 提交与检查

在仓库根启用提交检查：

```bash
git config core.hooksPath .githooks
server/.venv/bin/python scripts/security_audit.py
```

Windows 使用 `server/.venv/Scripts/python.exe`。提交钩子检查实际暂存内容并拒绝私人目录；没有 `.zcode/` 的新克隆也能正常执行。存在本机 `.zcode/` 时，另检查其凭据内容，检查结果不包含密钥原文。

改动后按任务运行隔离回归和前端构建，UI 改动需截图核查；发布前检查历史与解包资源，不以源码扫描替代安装包内部审计。不要发布带本机凭据或个人资产的压缩包。
