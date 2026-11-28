<h1 align="center">⚽ 球小策 Studio（Qiuxiaoce Studio）</h1>

<p align="center">
  <b>数据驱动的 AI 足球赛事分析工作台</b>——标准数据包 · 你的模型一分钟出报告 · 联网核实 · 判断留痕可复盘<br/>
  An open-source, local-first AI workbench for football (soccer) match research.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Python-3.12%20%7C%203.13-blue" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/Node.js-20.19%2B%20%7C%2022.12%2B-brightgreen" alt="Node.js">
  <img src="https://img.shields.io/badge/%E7%95%8C%E9%9D%A2-%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-red" alt="界面：简体中文">
  <a href="https://gitee.com/ddzyx/qiuxiaoce-studio-public"><img src="https://img.shields.io/badge/Gitee-qiuxiaoce--studio-orange" alt="Gitee 仓库"></a>
  <a href="https://studio.qiuxiaoce.com/demo/"><img src="https://img.shields.io/badge/%E5%9C%A8%E7%BA%BF%E6%BC%94%E7%A4%BA-studio.qiuxiaoce.com-16a34a" alt="在线演示"></a>
</p>

<p align="center"><img src="ai-docs/images/readme-chat.png" width="860" alt="球小策 Studio 推演工作区：数据包加提示词的足球赛事分析报告"/></p>

---

## 零门槛安装与启动（不用懂代码、不用懂 Git）

不用配置开发环境，也不用自己敲 `git` 或安装命令。下载任意一款**桌面 AI 工具**（**WorkBuddy / Qoder / Trae / Codex / Cursor / Claude Code** 任选其一），打开后把下面这段话完整复制发给它，它就会全程替你装好、启动并带你跑通第一场分析：

```text
请帮我在本机零门槛安装、启动并配置好「球小策 Studio」，严格按以下 5 步执行：

【第 0 步 · 先判断你自己能不能操作我的电脑（关键，不可跳过）】
- 如果你是桌面/终端 AI（如 WorkBuddy、Qoder、Trae、Codex、Cursor、Claude Code），具备本地文件读写和命令执行能力，请直接继续执行第 1～4 步；
- 如果你是网页版纯聊天 AI（如豆包、DeepSeek、通义千问、Kimi 网页版），没有操作我电脑的权限，请不要编造步骤或教我手敲几十条命令，直接诚实回复我：
  「我当前是网页对话，没法操作你的电脑。请安装 WorkBuddy / Qoder / Trae / Codex 等任意一款桌面 AI 工具，再把这段话发给它，它就会全程替你装好。」

【第 1 步 · 自动把项目下载到我电脑（不要让我自己敲 git）】
- 先检查本机是否已安装 git：
  - 若有 git：克隆 https://gitee.com/ddzyx/qiuxiaoce-studio-public.git 到纯英文、无空格目录（如 ~/qiuxiaoce-studio 或 D:\qiuxiaoce-studio）；
  - 若没有 git：直接从 Gitee 公开仓下载源码压缩包（zip）并自动解压到上述纯英文目录，不要卡在让我学 Git。

【第 2 步 · 自动识别系统环境，完成检查、安装与启动】
- 通读项目内的 AGENTS.md 与 ai-docs/部署任务书--球小策Studio本地部署-写给编码AI-20261007.md；
- 先自动检测我当前是 Windows、macOS（Intel / Apple Silicon）、WSL、标准 Linux 还是国产系统（统信 UOS / 银河麒麟 / Deepin / openEuler）：
  - 若有 Python 3.12/3.13，直接运行 python3 scripts/launcher_check.py env-detect（Windows 用 python scripts\launcher_check.py env-detect）识别系统架构与兼容模式；
  - 若缺少 Python 3.12 或 3.13，按我当前系统给出直达安装方式（M 芯片 Mac 优先 /opt/homebrew/bin，WSL/Debian/统信/麒麟提示安装 python3.13 与 python3-venv），等我装完后继续；
- 运行 ./start.sh（Windows 运行 start.bat）：脚本会自动适配 macOS Homebrew 路径、WSL 调 Windows 浏览器，遇到不支持 dsh 二进制的国产芯片（如龙芯 loongarch64 / 老 glibc）时自动降级为 server/requirements-core.txt 纯 Python 轻量模式；
- 确认 http://127.0.0.1:8620/api/health 返回 200 后，帮我在浏览器打开 http://127.0.0.1:8620。

【第 3 步 · 手把手带我配置好大模型（必须完成这一步才能开始分析）】
- 用大白话向我解释：豆包 / DeepSeek App 是官方连好了模型大脑，所以打开就能问；球小策 Studio 是装在你自己电脑里的工作台，数据不走任何第三方服务器，因此需要你接入一个自己的「AI 大脑密钥（API Key）」。
- 引导我在刚打开的网页向导（或「系统设置 → 模型网关」）里选择厂商：
  - 首推 DeepSeek 官方（知名度高、足球分析强，充 10 元能用很久）；
  - 也可先选智谱开放平台（免费尝鲜 glm-4.7-flash）或本机 Ollama。
- 陪我一步步领到 Key、粘贴进页面并点「测试连接并启用」，再带我用内置虚构演示数据试跑第一场比赛，确认真正出报告。严禁把我的密钥写入代码或发送给他人。

【第 4 步 · 交付 3 行日常使用卡片】
全部验证通过后，给我一份简明的 3 行日常使用卡片：
1. 以后怎么重新打开工作台；
2. 怎么安全关掉本地服务；
3. 遇到任何问题或想改功能时，怎么点击页面右上角「交给 AI」复制诊断信息发回给你。
```

### 唯一需要你准备的东西：一个大模型密钥

- **为什么需要自己配密钥？** 豆包、DeepSeek App 是官方在云端连好了模型大脑，打开就能问；球小策 Studio 是装在你自己电脑上的本地工作台，材料、赛程记录和判断留痕全在本地不经由第三方，因此需要你填一个自己的「AI 大脑密钥（API Key）」。
- **推荐怎么选？**
  - **首推 DeepSeek 官方**：知名度高、足球分析与推理强，充 10 元就能用很久；
  - **免费尝鲜可选智谱开放平台**：新账号可领免费额度，或选用免费模型 `glm-4.7-flash` 先跑通体验；
  - **纯离线可选本机 Ollama**：显卡或内存充裕时可完全本地运行。
- 不用提前改任何配置文件——启动后网页里的向导（或「系统设置 → 模型网关」）会带你的 AI 陪你一步步领 Key 并测通。完整白话说明见 [上手指南](ai-docs/上手指南--用AI编码助手完成部署-20261007.md)。

<details>
<summary>懂技术的开发者：手动命令、发行版 zip 与源码开发</summary>

- **极简脚本启动**（需 Python 3.12 或 3.13，只监听 `127.0.0.1:8620`）：克隆公开仓后运行 `./start.sh`（Windows 双击或运行 `start.bat`），脚本会自动创建 `server/.venv`、安装依赖并在缺少页面产物时构建前端。
- **发行版 zip（免 Node.js）**：前往 <https://studio.qiuxiaoce.com/downloads/> 或 Gitee 发布页下载含预构建页面的 `qiuxiaoce-studio-<版本>.zip`，解压后直接运行 `./start.sh` / `start.bat`。
- **源码开发、前后端热更与完整排障命令**：参见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [部署任务书](ai-docs/部署任务书--球小策Studio本地部署-写给编码AI-20261007.md)。

</details>

## 为什么做这个 & 五大工作区功能特性

市面上「AI 预测足球」的产品，大多是让模型凭训练记忆张口就来。球小策 Studio 反其道而行：**先由程序把比赛事实组装成一份标准数据包，再连同分析提示词交给你自己配置的大模型**——近况、交锋、主客场、积分、伤停、阵容、市场参考值一次给齐，缺失项明示「暂无」不编造；模型只负责研判，赛前判断可冻结、赛后可结算回测。

工作台整合为**五大高内聚工作区**与内置离线指南抽屉：

| 模块 | 能力 |
|---|---|
| 🏟️ **推演工作区**（`/chat`） | 对话出报告：说「分析 X 对 Y」或点「分析报告」菜单（赛前分析 / 伤停与临场 / 赛后复盘 / 通俗解读），程序组装标准数据包并注入会话**直挂参考材料**与可选**个人复盘校准卡**，直连模型网关流式出报告；支持按需联网核实与同会话追问；需要调工具、读大文档或多 Agent 协作时可切换「深度研究模式」（含计费数据源单轮硬熔断） |
| 📊 **数据与情报**（`/data`） | 整合「赛事库查询」「智能清洗导入」「自定义字段定义」「材料情报库」四标签：自带 CSV/XLSX/JSON/SQLite 先由代码嗅探编码与历史同表头配方（0 Token 复用），异构宽表抽样前 15 行推断白名单 Python 清洗算子（拆分比分/对战/多表），独有指标以 `L1 custom_fields`（含中文名、类型、单位与 AI 口径）全链路注入数据包与推演，坏行隔离下载纠错；并支持文本材料直挂推演 |
| 🎯 **复盘与账本**（`/review`） | 赛前冻结判断（防数据穿越）、赛后 90 分钟比分自动结算（走水不计分母）、修订版本链；**0 Token 纯 Python 四维回测**（按方法 / 联赛 / 把握度 / 自定义字段分组统计）与个人复盘校准卡（支持采纳/忽略待确认建议卡）；按模型与会话记录 Token 与点数消耗账本 |
| 🧩 **工坊与插件**（`/extensions`） | 整合报告模板（4 套内置专业模板 + 自建）、20+ 开源研究 Skill 与自定义 Agent 角色、插件管理与插件商店（安装 / 启停 / 密钥 / 验签 / 更新回滚）及「打包为插件 / 投稿商店」向导 |
| ⚙️ **设置与备份**（`/settings`） | 模型网关与默认模型切换、数据源路由排序与球小策账号、**免登录 `.qxcbackup` 离线一键备份与原子恢复**（不含密钥）及云端同步、**4 任务轻量定时中心**（自动结算 / 0 Token 回测 / 滚动 `.qxcbackup` / 默认关闭的错单 LLM 经验提炼）、系统自检与顶栏离线指南抽屉 |
| 🔄 **版本检查 & 隐私** | 多地址读取 Ed25519 签名版本清单；遥测默认关闭，所有数据存本地 SQLite，分析内容附免责声明 |

<p align="center"><img src="ai-docs/images/readme-data.png" width="860" alt="球小策 Studio 数据与情报工作区：虚构演示赛事、自定义扩展指标与智能清洗导入"/></p>

## 数据来源：不绑定球小策的数据

**这是本项目最重要的设计之一：你完全可以不用球小策的数据。** 数据源是插件，在「系统设置 → 数据源与账号」里勾选并排序，第一个启用的是主源；可选「主源没有时查下一个」，结果会标明来自哪个源。无论哪个数据源，出报告时都组装成同一份标准数据包（`ai-docs/参考--标准数据包字段说明-写给编码AI-20261028.md`），提示词因此可以通用。

| 数据源 | 说明 | 费用 |
|---|---|---|
| 📥 **本地数据导入**（你的数据） | 在「数据与情报 · 智能清洗导入」导入 CSV / XLSX / JSON / SQLite，支持代码+样本配方清洗与 `custom_fields` 扩展列，实体 ID 前缀 `local:` | 免费 |
| 📁 **自有材料** | 在「数据与情报 · 材料情报库」或推演台直接挂载 TXT、CSV、JSON、MD 材料正文，直出与深度模式均可用 | 免费 |
| 💾 **内置演示数据** | 随包分发的 100% 虚构示例 SQLite（2 个虚构联赛、16 支虚构球队、64 场模拟赛程含扩展指标），离线零配置 | 免费 |
| 📡 **球小策开放平台**（可选） | 含当前赛季数据、伤停、阵容与全景包；登录球小策账号后自动领取密钥，带单轮硬熔断保护 | 按账号点数计费 |
| 🔌 **第三方数据源插件** | 任何人按 `qxc.datasource.v1` 标准写插件接入自己的数据库或接口（见 `plugin-templates/datasource`） | 由插件作者决定 |

> 数据主权：所有数据存在你自己的电脑（SQLite）；模型调用走你自己配置的网关。

### 离线备份（`.qxcbackup`）与云同步（可选）

- **免登录离线备份（`.qxcbackup`）**：无需注册或登录任何账号，在「系统设置 → 备份与同步」一键导出本地工作台数据（含会话、材料、配方、判断、账本、记忆与自建资产，**绝不含任何密钥与 `.env`**），支持预览校验与原子恢复，也可在定时中心开启滚动保留备份。
- **云同步与插件商店（可选）**：需登录球小策账号后使用；支持云端快照恢复（差异预览、原子回滚）与插件商店浏览、评分和签名分发。不登录时本地全部核心功能完整可用。

## 面向 AI 开发的说明（点「交给 AI」随时改功能/排障）

- 根目录 **[AGENTS.md](AGENTS.md)** 是仓库级 AI 指令（WorkBuddy / Qoder / Trae / Codex / Cursor 等桌面 AI 自动加载或显式阅读）：开发纪律、凭据边界与审计规范。
- **[ai-docs/](ai-docs/README.md)** 是公开 AI 任务书目录：部署任务书、功能全景、排障速查、接口与错误码速查、二开导览、插件开发、资产编写规范——**文档写清楚的坑，AI 就不用摸索**。
- 所有后端接口统一返回 `{code, msg, data, ai_note}`，报错带 `error.type` 与可执行的 `error.fix`；界面报错卡片及页面右上角均提供**「交给 AI」**按钮，遇到任何问题或想二开改功能时，一键复制上下文发回给你的 AI 即可接续处理。

## 球小策生态

球小策官方线上服务：

| 站点 | 链接 | 说明 |
|---|---|---|
| 🏠 球小策官网 | <https://www.qiuxiaoce.com> | 产品主页、AI 足球研判内容与创作者学院 |
| 📡 开放平台数据文档 | <https://www.qiuxiaoce.com/data-docs/> | `qxc_cloud` 数据源的全部接口、字段与点数说明 |
| 📚 帮助中心 | <https://www.qiuxiaoce.com/creator-docs/> | 使用教程与常见问题（工作台顶部内置离线指南抽屉） |
| 💳 数据服务 | <https://www.qiuxiaoce.com/data-service/> | 点数充值、套餐与密钥管理 |

## 参与贡献

欢迎 Issue / PR。二次开发请先读根 [AGENTS.md](AGENTS.md)、[CONTRIBUTING.md](CONTRIBUTING.md) 与 [ai-docs/](ai-docs/README.md)：提交前有凭据审计闸门，内置资产编写有硬规范（都写在文档里，AI 会替你把关）。

## 免责声明

本软件生成的分析内容由 AI 基于公开数据生成，仅供研究参考，不构成任何投注建议；数据来源于公开渠道，可能存在延迟或误差。请遵守您所在地区的法律法规。**理性看待研判结论，风险自担。**

## 开源协议

[MIT](LICENSE)

---

**Qiuxiaoce Studio** is an open-source, local-first AI workbench for football (soccer) match analysis: it assembles a standard pre-match data pack (form, head-to-head, home/away stats, standings, injuries, squads, market reference values) from your chosen data source and sends it with an analysis prompt to the LLM you configure, producing a report in about a minute; models with web search verify late team news with cited sources. Pre-match judgments can be frozen and settled after the match. An optional deep-research mode runs a tool-using agent engine. Built with Vue 3 + FastAPI + FastMCP + the dsh agent engine. All data stays on your machine by default.

**Keywords**: AI 足球分析, 足球赛事分析报告, 赛前数据包, 多 Agent 推演, 赛事数据核查, 赛前判断复盘, 自有数据研究, 本地材料分析, football research workbench, AI agent football analysis, local-first sports analytics, bring your own data.
