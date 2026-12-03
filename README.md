<h1 align="center">⚽ 球小策 Studio（Qiuxiaoce Studio）</h1>

<p align="center">
  <b>AI 原生协作 · 本地优先的足球赛事研究工作台</b><br/>
  标准数据包先行 · 接上你的大模型 1 分钟出研报 · 联网核实 · 赛前冻结判断 · 赛后自动结算复盘<br/>
  <sub>An AI-Native, local-first open-source workbench for football (soccer) match research.</sub>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/badge/Version-v1.0.4-emerald" alt="Version: v1.0.4"></a>
  <img src="https://img.shields.io/badge/Python-3.12%20%7C%203.13-blue" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/Node.js-20.19%2B%20%7C%2022.12%2B-brightgreen" alt="Node.js">
  <img src="https://img.shields.io/badge/%E7%95%8C%E9%9D%A2-%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-red" alt="界面：简体中文">
  <a href="https://github.com/ddzyx/qiuxiaoce-studio-public"><img src="https://img.shields.io/badge/GitHub-qiuxiaoce--studio-181717?logo=github" alt="GitHub 仓库"></a>
  <a href="https://gitee.com/ddzyx/qiuxiaoce-studio-public"><img src="https://img.shields.io/badge/Gitee-qiuxiaoce--studio-orange" alt="Gitee 仓库"></a>
  <a href="https://studio.qiuxiaoce.com/demo/"><img src="https://img.shields.io/badge/%E5%9C%A8%E7%BA%BF%E6%BC%94%E7%A4%BA-studio.qiuxiaoce.com-16a34a" alt="在线演示"></a>
</p>

<p align="center">
  <a href="#关于球小策与服务形态对比">🧭 球小策简介与服务对比</a> ·
  <a href="#零门槛安装与启动">🚀 零门槛安装</a> ·
  <a href="#遇到问题怎么解决四重兜底保障">🛠️ 排障与急救</a> ·
  <a href="#球小策官网与生态导航">🌐 球小策官网与栏目</a> ·
  <a href="CHANGELOG.md">📖 更新日志（CHANGELOG）</a> ·
  <a href="UPGRADING.md">⬆️ 升级指南（UPGRADING）</a> ·
  <a href="ai-docs/README.md">🤖 AI 任务书目录</a>
</p>

<p align="center"><img src="ai-docs/images/readme-chat.png" width="860" alt="球小策 Studio 推演工作区：数据包加提示词的足球赛事分析报告"/></p>

---

## 写给用户，也原生写给你的 AI 助手

不同于传统“纯靠人工折腾配置”的开源项目，**球小策 Studio 从第一天起就按「AI 原生协作（AI-Native）」架构设计**——全套代码地图、标准化接口契约与分场景任务书都直接内置在仓库里：

- **你只管提需求，动手交给你的 AI**：WorkBuddy、Qoder、Trae、Codex、Cursor、Claude Code 等任意桌面 AI 都能直接读懂本项目。无论是初次装机、导入自有数据、排障自修，还是顺手改一个界面或新增数据源插件，都不需要你懂代码或学命令行。
- **拒绝“凭记忆瞎猜”，用完整事实驱动研判**：市面上许多“AI 预测足球”直接让模型靠训练记忆自由发挥；球小策 Studio 先由程序把**近况、历史交锋、主客战绩、积分、伤停、阵容与市场参考值**组装成标准数据包（缺失项明示「暂无」，绝不编造），再交给你自己配置的大模型产出分析，赛前可一键冻结判断，赛后按 90 分钟比分自动结算回测。
- **数据主权完全属于你**：会话记录、自有材料、判断台账、用量账本与 `.qxcbackup` 离线备份全部保存在你自己的电脑本地；遥测默认关闭，所有密钥按契约独立隔离，永不写入代码或随意上传。

---

## 关于球小策与服务形态对比

**球小策**（[www.qiuxiaoce.com](https://www.qiuxiaoce.com/)）专注足球赛事结构化数据与 AI 赛前研判，坚持「**事实数据先行、赛前固化留痕、赛后真实复盘**」——让大模型基于多维赛前客观数据而非训练记忆做分析。

面向不同的使用习惯与研究深度，球小策提供从「打开即看」到「本地深度自建」的**五种服务形态**：

| 服务形态 | 核心内容与特点 | 与其他形态的关键区别 | 适合人群 | 入口 |
|---|---|---|---|---|
| 🌐 **官网会员订阅** | 覆盖每日**全部竞彩场次及绝大多数北单赛事**，开赛前自动产出标准化赛前研报并留存复盘归档 | **全盘覆盖、全程零操作**：无需挑场、无需配置任何软件或模型，打开网页直接看统一框架下的完整结论 | 想每天省心看全盘赛前结论、不想自己挑场折腾工具的用户 | [今日前瞻](https://www.qiuxiaoce.com/sai-shi-qian-zhan/) · [每日速览](https://www.qiuxiaoce.com/mei-ri-bao-gao-su-lan/) |
| 🎯 **官网自助分析** | 在官网自选任意场次，实时调用官方分析服务独立生成**仅本人可见**的专属研报 | **赛前任意时刻随点随出、报告私密不公开**：临近开赛时也能重新触发，把**临场市场参考值异动、突发伤停、最新首发变动**等临场变数及时纳入，摆脱固定出稿时间的限制 | 有自己重点盯防的场次、格外看重**赛前临场最新数据变化**、希望独享分析报告的用户 | [比赛列表发起](https://www.qiuxiaoce.com/bi-sai-lie-biao/) |
| 🤖 **WorkBuddy 专属应用**<br/>（球小策足球研报） | 上线于 WorkBuddy 的**独立定制应用界面**，内置「**赛前研究 / 数据解读 / 内容创作**」三大模式、15 个场景胶囊、多专家协同与官方 OAuth 数据连接器（一键授权直连，支持免费查赛程/积分/榜单及按需深度取数，也可直接粘贴或上传资料） | **比普通 Skill 更完整——开箱即用的专属图形界面**：点击链接直达球小策专属首页，选模式、点胶囊即可开研，直接复用 WorkBuddy 模型额度，零配置、免本地部署 | 正在使用（或愿意使用）WorkBuddy，希望**有专属可视化界面、点一点就能完成专业研究与创作、又不想本地折腾部署**的用户 | [打开 Buddy 应用](https://www.workbuddy.cn/share/asset/buddy?extra_from=pc&resource_type=link&shareCode=ca261129aWFj8JYPLl2Cae4DkrmGwu&share_way=link&sig=UHju927bj2ZaGgiu) · [使用引导](https://www.qiuxiaoce.com/buddy/start.html) |
| 🧩 **通用 AI 技能版**<br/>（球小策 Skill） | 面向 **豆包、Cursor、Claude、Dify** 等常用 AI 工具的官方技能包，接入开放平台 Key 后在原生对话框中直接调用 200+ 维赛前数据 | **跨平台轻量外挂、不限客户端**：无独立应用界面，直接融入你手头常用的任意 AI 对话框里随手查数据、自由追问或辅助写作 | 日常习惯在豆包、Cursor、Claude 等各类 AI 工具里办公创作，不想换工具或另装软件的轻量与创作者用户 | [开放平台介绍](https://www.qiuxiaoce.com/data-intro/) · [接入教程](https://www.qiuxiaoce.com/creator-docs/) |
| 💻 **球小策 Studio**<br/>（← **本开源项目**） | 部署在你自己电脑上的全功能 AI 足球研究工作台（MIT 开源，仅监听本地回环） | **数据、模型、方法全权自主**：不绑定球小策数据，支持导入自有表格/数据库与独有扩展指标；模型与分析模板/Skill/Agent 角色均可自由定制；内置赛前判断冻结与 0 Token 多维回测，还能随时让 AI 帮你二次开发扩展功能 | 不满足于只看统一口径的标准报告，**对数据深度、自主可控与个性化研究有更高要求**——想融入自有数据与独家指标、沉淀并回测个人分析体系、或喜欢动手定制功能的进阶玩家与深度研究者 | 本仓库（见下方安装） |

**一句话快速选择：**
- **省心看全盘结论** → 选**官网会员订阅**
- **紧盯赛前临场变化、要私密单场报告** → 选**官网自助分析**
- **想在 WorkBuddy 里用现成专属界面、点一点就开研** → 选**WorkBuddy 专属应用（球小策足球研报）**
- **不想换工具、在豆包 / Cursor / Claude 等常用 AI 里随手查和聊** → 选**通用 AI 技能版（球小策 Skill）**
- **要接自有数据、定制分析框架、长期回测或二次开发** → 选**本项目（球小策 Studio）**

> 如果你只需要前四种服务，无需下载或安装本仓库，直接通过上方对应入口即可使用；准备在本地搭建专属研究工作台，请继续看下方「零门槛安装与启动」。

---

## 零门槛安装与启动

不用配环境、不用记命令。打开任意一款**桌面 AI 工具**（**WorkBuddy / Qoder / Trae / Codex / Cursor / Claude Code** 任选其一），把下面这段话直接发给它，它就会全程替你下载、部署、启动并带你跑通第一场比赛：

```text
请帮我在本机零门槛安装、启动并配置好「球小策 Studio」，严格按以下 5 步执行：

【第 0 步 · 先判断你自己能不能操作我的电脑（关键，不可跳过）】
- 如果你是桌面/终端 AI（如 WorkBuddy、Qoder、Trae、Codex、Cursor、Claude Code），具备本地文件读写和命令执行能力，请直接继续执行第 1～4 步；
- 如果你是网页版纯聊天 AI（如豆包、DeepSeek、通义千问、Kimi 网页版），没有操作我电脑的权限，请不要编造步骤或教我手敲几十条命令，直接诚实回复我：
  「我当前是网页对话，没法操作你的电脑。请安装 WorkBuddy / Qoder / Trae / Codex 等任意一款桌面 AI 工具，再把这段话发给它，它就会全程替你装好。」

【第 1 步 · 自动把项目下载到我电脑（不要让我自己敲 git）】
- 先检查本机是否已安装 git：
  - 若有 git：优先克隆 https://github.com/ddzyx/qiuxiaoce-studio-public.git（国内镜像备用：https://gitee.com/ddzyx/qiuxiaoce-studio-public.git ）到纯英文、无空格目录（如 ~/qiuxiaoce-studio 或 D:\qiuxiaoce-studio）；
  - 若没有 git：直接从 GitHub 或 Gitee 公开仓下载源码压缩包（zip）并自动解压到上述纯英文目录，不要卡在让我学 Git。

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
  - 也可先选智谱开放平台（免费尝鲜 glm-4.7-flash）。
- 陪我一步步领到 Key、粘贴进页面并点「测试连接并启用」，再带我用内置虚构演示数据试跑第一场比赛，确认真正出报告。严禁把我的密钥写入代码或发送给他人。

【第 4 步 · 交付 3 行日常使用卡片】
全部验证通过后，给我一份简明的 3 行日常使用卡片：
1. 以后怎么重新打开工作台；
2. 怎么安全关掉本地服务；
3. 遇到任何问题或想改功能时，怎么点击页面报错卡或右上角「AI 管家 / 复制给 AI」继续排查。
```

### 唯一需要你准备的东西：一个大模型密钥

- **为什么需要自己配密钥？** 豆包、DeepSeek App 是官方在云端连好了模型大脑，打开就能问；球小策 Studio 是装在你自己电脑上的本地工作台，材料、赛程和判断留痕全留在本地不经由第三方，因此只需接入一个你自己的「AI 大脑密钥（API Key）」。
- **内置 8 家主流预设 + 实时探测官网最新模型列表**：
  - **首推 DeepSeek 官方**：中文推理与足球分析能力强，充 10 元即可用很久；
  - **免费尝鲜可选智谱开放平台**：新账号有免费额度，支持 `glm-4.7-flash` 零成本试跑；
  - **纯离线可选本机 Ollama**：显卡或内存充裕时可完全断网本地推演。
- 启动工作台后，首次引导弹窗会手把手陪你领 Key 并测试连通，也可用顶栏模型胶囊一键切换。完整图文指引见 [新手上手指南](ai-docs/上手指南--用AI编码助手完成部署-20261007.md)。

<details>
<summary>手动启动、发行版 ZIP 与无损升级（给熟悉终端的开发者）</summary>

- **一键启动（仅监听 `127.0.0.1:8620`）**：克隆仓库后在根目录运行 `./start.sh`（Windows 双击或运行 `start.bat`），自动建立 `server/.venv`、安装依赖并按需构建前端页面。
- **发行版 ZIP（免 Node.js）**：前往 [GitHub Releases](https://github.com/ddzyx/qiuxiaoce-studio-public/releases) 或 [Gitee Releases](https://gitee.com/ddzyx/qiuxiaoce-studio-public/releases) 下载预构建版源码包，解压后直接运行 `./start.sh` 或 `start.bat`。
- **一键无损升级**：已部署用户运行 `./update.sh`（Windows 运行 `update.bat`），全程隔离保护 `data/`、`server/.env*`、`judgments/*.db`、`ledger/*.db`。完整说明见 [版本升级指南（UPGRADING.md）](UPGRADING.md) 与 [更新日志（CHANGELOG.md）](CHANGELOG.md)。
- **源码热更与二次开发**：参见 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [本地部署任务书](ai-docs/部署任务书--球小策Studio本地部署-写给编码AI-20261007.md)。

</details>

---

## 六大核心工作区

工作台采用 V5 绿茵精工统一设计语言，在桌面端（1280 / 1440+）与手机端（390px）均经过多视口实测，集成六大工作区与顶栏离线文档抽屉：

| 工作区 | 核心能力 |
|---|---|
| 🏟️ **推演工作区**（`/chat`） | 默认「深度 Agent 推演」（自动调工具 + 跨模型联网核实 + 多 Agent 编排，含计费数据源单轮硬熔断），也可切「直接问答」快速出报告；支持一键分析菜单、直挂材料与个人复盘校准卡；支持切会话后台续传不中断、运行中不锁框「中途插话 / 排队待发」、会话置顶/重命名/归档与表格碎行粘贴自动规整 |
| 📊 **数据与情报**（`/data`） | 整合「赛事库（未开/完场智能筛选）」「标准库与缓存（`football.db` 分类型 TTL 更新频率与订阅预拉取）」「智能清洗导入」「自定义字段定义」「材料情报库」五标签：自有数据先经 0 Token 配方复用与抽样白名单清洗，独有指标以 `custom_fields` 全链路注入数据包与推演 |
| 🎯 **复盘与账本**（`/review`） | 赛前冻结判断（防事后诸葛与数据穿越）、赛后 90 分钟比分自动结算（走水不计分母）、修订版本链；**0 Token 纯 Python 四维回测**（方法 / 联赛 / 把握度 / 自定义字段）与个人校准卡；模型 Token 与数据服务额度消费明细账本 |
| 🧩 **工坊与插件**（`/extensions`） | 4 套专业内置报告模板 + 自建快捷 Prompt、20+ 开源研究 Skill 与自定义 Agent 角色、插件安装/启停/密钥管理/Ed25519 验签/版本回滚与「打包/投稿插件商店」向导 |
| ⚡ **AI 管家**（`/ops`） | 独立自修与运维工作区（兼顶栏全局抽屉）：诊断所有接口与引擎报错、三层优先级排障知识库（本机补充 > 官方 Ed25519 签名热更 > 随包内置）、改前自动快照回滚、`dsh` 引擎沙箱预检升级，以及一键复制外部 AI 兜底任务书 |
| ⚙️ **设置与备份**（`/settings`） | 模型网关与 8 家预设实时探测（含 9 套联网参数模板）、可插拔数据源路由排序、**免登录 `.qxcbackup` 一键离线备份与原子恢复**、云端同步、5 任务轻量定时中心（自动结算 / 0 Token 回测 / 滚动备份 / 错单提炼 / 订阅预拉取含每日点数上限）、分层环境自检、凭据契约检查与「更新日志 / 升级指南」直达入口 |
| 🛠️ **二次开发指南**（`/dev-guide`） | 内置开源二次开发路线、标准数据包扩展指标与 Prompt 工程实战指南，支持一键复制发给桌面 AI 助手直接开展二开 |

<p align="center"><img src="ai-docs/images/readme-data.png" width="860" alt="球小策 Studio 数据与情报工作区：赛事库、自定义扩展指标与智能清洗导入"/></p>

---

## 数据来源：不绑定任何单一平台

**数据源完全可插拔，你完全可以不依赖球小策自有数据。** 在「系统设置 → 数据源与账号」勾选并排定优先级，首位即为主源；可选 `primary_only` 或 `fallback`（主源缺数时自动顺延查下一源并明确标注来源）。无论使用哪种数据源，出报告前都会组装为同一套标准数据包，研究提示词全源通用：

| 数据源 | 说明 | 费用 |
|---|---|---|
| 📥 **本地数据导入**（`local:`） | 在「数据与情报 · 智能清洗导入」导入自己的 CSV / XLSX / JSON / SQLite，支持清洗配方复用与 `custom_fields` 扩展列 | 免费 |
| 📁 **自有文本材料** | 在「数据与情报 · 材料情报库」或推演台直挂 TXT / CSV / JSON / MD 情报正文，直出与深度模式均可用 | 免费 |
| 💾 **内置演示数据包**（`demo:`） | 随包分发的 100% 虚构示例库（2 个虚构联赛、16 支虚构球队、64 场完整赛程与扩展指标），离线零配置即刻体验 | 免费 |
| 📡 **球小策开放平台**（`qxc:`，可选） | 当前真实赛季赛程、伤停、阵容与标准全景包；绑定球小策账号后自动领取数据密钥并带单轮硬熔断保护 | 按账号点数计费 |
| 🔌 **第三方数据源插件** | 任何人都可按 `qxc.datasource.v1` 规范编写插件接入自己的数据库或私有接口（模板见 `plugin-templates/datasource`） | 由插件作者决定 |

---

## 遇到问题怎么解决？四重兜底保障

遇到环境报错、模型网关拒绝、数据异常、依赖损坏或完全启动不了，工作台提供四重递进自愈保障：

1. **第 1 层 · 内置「AI 管家」直接自修**：任意错误卡片均提供 **「AI 管家诊断」** 按钮（或点击顶栏 **「AI 管家」** / 左侧「AI 管家」），自动带上脱敏报错与日志检索三层排障知识库，修改配置前自动创建快照并支持一键回滚。
2. **第 2 层 · 一键「复制给 AI」+ 外部桌面 AI 兜底**：如果当前本机尚未配通大模型密钥，点击报错卡 **「复制给 AI」** 或 **「AI 管家 → 外部 AI 兜底」**（自动剔除全部密钥/Token 仅保留脱敏上下文），直接粘贴给你的桌面 AI 助手即可按 [排障任务书](ai-docs/排障任务书--运行症状速查-写给编码AI-20261007.md) 接力修复。
3. **第 3 层 · 零依赖「应急救援台」（http://127.0.0.1:8629）**：即便主程序因配置损坏打不开，独立监听 `8629` 端口的零依赖救援台仍可正常访问，支持查看崩溃报错、还原配置快照、升级/回滚，以及通过 `.qxcbackup` 离线备份文件恢复本地数据。
4. **第 4 层 · 不依赖任何环境的纯静态「离线急救页」（[`rescue.html`](rescue.html)）**：**就算 Python 缺失、依赖损坏、前端白屏或任何服务都起不来，直接双击项目根目录的 `rescue.html` 照样秒开**（`start.bat` / `start.sh` 启动失败时也会自动弹出）。选好故障场景、粘入报错即可前端自动脱敏，一键复制完整求救指令粘贴给 **WorkBuddy、豆包工作台（桌面版）、千问工作台、Codex** 等外部桌面 AI 帮你彻底解决。

> 其他常用入口：[版本升级指南（UPGRADING.md）](UPGRADING.md) · [更新日志（CHANGELOG.md）](CHANGELOG.md) · [常见运行症状速查](ai-docs/排障任务书--运行症状速查-写给编码AI-20261007.md) · [GitHub Issue](https://github.com/ddzyx/qiuxiaoce-studio-public/issues) · [Gitee Issue](https://gitee.com/ddzyx/qiuxiaoce-studio-public/issues)

---

## 球小策官网与生态导航

球小策官方国内站点与在线服务（开源工作台可纯离线/自带数据运行，按需对接以下能力）：

| 栏目 | 地址 | 说明 |
|---|---|---|
| 🏠 **球小策官网** | https://www.qiuxiaoce.com/ | 球小策主页、赛事看板与 AI 足球研判内容 |
| 🌐 **Studio 在线演示** | https://studio.qiuxiaoce.com/demo/ | 免安装在线预览虚构演示数据包与五大工作区界面 |
| 📰 **每日报告速览** | https://www.qiuxiaoce.com/mei-ri-bao-gao-su-lan/ | 每日重点赛事 AI 赛前报告与复盘汇总归档 |
| 📈 **赛事数据统计** | https://www.qiuxiaoce.com/shu-ju-tong-ji/ | 多联赛基础数据、市场参考值与得失球统计看板 |
| 🔍 **赛事自助分析** | https://www.qiuxiaoce.com/bi-sai-lie-biao/ | 赛程检索与自助发起分析入口 |
| 🏆 **联赛专题** | https://www.qiuxiaoce.com/league-topic/ | 重点联赛长期趋势与专题研究 |
| 🧠 **五维分析架构** | https://www.qiuxiaoce.com/qiu-xiao-zhi-shi-ru-he-fen-xi-bi-sai-de/ | 了解球小策赛前研判逻辑与五维分析方法论 |
| 📡 **开放数据 API** | https://www.qiuxiaoce.com/data-intro/ · [接口文档](https://www.qiuxiaoce.com/data-docs/) | `qxc_cloud` 开放平台接口说明、字段定义与计费口径 |
| 💳 **数据服务与账号** | https://www.qiuxiaoce.com/data-service/ · [控制台](https://www.qiuxiaoce.com/data-account/) | 账号注册、套餐开通、点数管理与 API Key 控制台 |
| 📚 **帮助中心** | https://www.qiuxiaoce.com/creator-docs/ | 在线使用文档与常见问题（工作台内也内置纯离线文档抽屉） |

---

## 参与贡献与二次开发

欢迎 Issue、PR 与插件生态共建：

- 工程纪律、凭据隔离规范与提交审计红线见根 **[AGENTS.md](AGENTS.md)**（提交前自带 `security_audit.py` 凭据零泄露检查）；
- 架构导览、接口契约规范与开发测试命令见 **[CONTRIBUTING.md](CONTRIBUTING.md)** 与 **[ai-docs/README.md](ai-docs/README.md)**（含 [AI 代码地图](ai-docs/AI代码地图--功能到文件索引-20261128.md)、[接口与错误码速查](ai-docs/参考--接口与错误码速查-写给编码AI-20261027.md)、[插件开发任务书](ai-docs/二开任务书--插件开发-写给编码AI-20261027.md)）。

## 免责声明

本软件生成的分析内容由 AI 基于公开或用户自有数据生成，仅供足球赛事数据研究参考，不构成任何投注或财务建议；数据可能存在延迟或误差。请遵守您所在地区的法律法规，**理性看待研判结论，风险自担**。

## 开源协议

[MIT License](LICENSE)

---

**Qiuxiaoce Studio** is an AI-native, local-first open-source workbench for football (soccer) match research. Instead of asking an LLM to guess from memory, it compiles a standardized pre-match data pack (form, head-to-head, home/away splits, standings, injuries, squads, market reference values) from pluggable data sources—explicitly marking missing data rather than fabricating it—and pairs it with your configured LLM gateway, optional web verification, pre-match judgment freezing, and automated post-match settlement. Built with Vue 3 + FastAPI + FastMCP + the `dsh` agent engine, with full self-diagnostics, AI butler repair, offline `.qxcbackup` snapshots, and zero-dependency rescue console on `127.0.0.1:8629`.

**Keywords**: AI 足球分析, 球小策 Studio, AI 原生工作台, 足球赛事分析报告, 赛前数据包, 赛前判断复盘, 自有数据研究, 本地优先工作台, football research workbench, AI-native workspace, local-first sports analytics, bring your own data.
