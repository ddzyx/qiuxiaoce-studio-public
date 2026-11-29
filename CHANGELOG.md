# 更新日志（CHANGELOG）

本文档记录「球小策 Studio」各发行版本的重要变更，按版本由新到旧排列。升级方法见 [版本升级指南（UPGRADING.md）](UPGRADING.md)。

---

## v1.0.3（2026-11-29）

### 安全与稳定性修复
- **本机跨站与 MCP 内部端点加固**：`guard_local_origin` 写请求拦截非同源 `Sec-Fetch-Site`（含 `same-site`）与无来源头简单表单提交；`mcp-football/server.py` 独立启动且未初始化 `_INTERNAL_TOKEN` 时对 `/internal/*` 默认拒绝（fail-closed），`list_usage_records` / `get_usage_by_session` / `list_judgments` 补齐 `limit` 下界钳位，RSS `<link>` 过滤非 `http/https` 协议。
- **插件验签、回滚与组件路径隔离**：`installer.py` 支持单层包装目录内的 `qxc-plugin.sig` 验签，同版本覆盖安装前暂存旧目录并在挂载失败时完整还原；`installer.py` 与 `mount.py` 对全部组件路径统一校验不通过符号链接逃逸插件根目录；`scripts/qxc_plugin.py` 上传插件携带 `X-ABV2-Token` 时禁止跟随重定向。
- **SQLite 信任边界与数据源校验**：`local_import_service.py`、`judgments/store.py`、`mcp-football/server.py` 与 `official-local-import` 打开数据库连接启用 `PRAGMA trusted_schema = OFF`；`datasource_router.py` 补全保留环境变量黑名单并适配 Windows 插件 `.venv/Scripts/python.exe`；`builtin-qxc-cloud` 校验显式 `QXC_CLOUD_API_BASE` 并落实 `get_team_recent_fixtures` 的 `before` 日期截断。
- **预测复盘与资产稳健性**：`prediction_archive_service.py` 禁止空队名子串误匹配并改为全表轻量统计（取消 1000 条截断）；报告模板 YAML frontmatter 过滤换行符；前端 `errorReport.js` 同步补齐 `Bearer`、`qxc_` 与 URL 凭据脱敏规则；清理公开 `ai-docs/` 与代码注释中的非公开路径引用。
- **CI 离线回归稳定性修复**：修正 `test_security_fixes_core.py` 会话停止防重试测试中的 10ms 时序竞态，改用 `asyncio.Event` 确定性同步，消除公开仓 GitHub Actions 偶发失败。

### 品牌标识与展示优化
- **全新矢量品牌 Logo**：更换为绿茵翡翠盾标与几何 Q 足球鎏金尾翼矢量标识，同步更新应用顶栏、欢迎页、Favicon 及纯静态演示站图标。

---

## v1.0.2（2026-11-29）

### 核心功能升级
- **结构化赛事预测归档与四维复盘台账**：新增 `prediction_archive_service.py` 及前端归档/复盘面板（`ArchivePredictionsModal.vue`、`PredictionReviewPanel.vue`），支持从对话研判结果抽取结构化预测（未预测维度严格保持 `null`），按胜平负、比分、总进球数、半全场四维确定性结算（缺失半场时半全场自动标 `pending_ht`），并优先命中本地 `football.db` 完赛缓存实现 0 点数即时复盘。
- **账号授权与首次隐私引导**：授权回环窗口支持自动关闭与回跳工作台；新增首次点击登录前非必须提醒与使用隐私协议引导弹窗（`LoginConsentModal.vue`），清晰告知本地优先与离线免登录边界。
- **数据源单轮熔断可配与工具优化**：`QXC_METERED_CALL_LIMIT` 默认上限由 12 提升至 20，并支持在「系统设置 → 数据源与账号」按 `1–200` 范围调整（环境变量优先）；`mcp-football` 免费端点不再误计入熔断次数、`list_fixtures` 单日返回上限扩至 500 场、超过 4KB 的工具结果自动采用双空格缩进换行便于引擎分段读取，并同步校对研究 Skill 与数据纪律规则。
- **GitHub + Gitee 双公开仓与版本检查同步**：正式启用 GitHub 公开仓作为主分发源（保留 Gitee 镜像），将 `update_service.py` 内置默认清单源扩展为官方站、GitHub raw 与 Gitee raw 三源并发择新，同步更新 `README.md`、`UPGRADING.md`、官网静态页及部署/升级任务书。

### 关键修复
- **公开仓离线 CI 与测试自包含修复**：移除 `test_matchpack.py` 云端桩测试对非入库参考文件的依赖，改为自包含虚构样本；`test_workshop_pack_and_report_plugins.py` 在缺少不开源目录 `cloud/` 时显式跳过云端审核子进程用例，并在开发仓模式下按契约注入临时 `QXC_CLOUD_ADMIN_SECRET`，确保公开仓 GitHub Actions CI 可全绿通过。

---

## v1.0.1（2026-11-28）

### 核心功能升级
- **统一本地标准足球库与缓存预拉取**：引入 `qxc_football_store.py`（`data/football.db` 15 张表统一 Schema）与 `football_cache_service.py`，新增 `/data?tab=cache`「标准库与缓存」面板（分类型 TTL 更新频率设置、`qxc`/`local` 隔离清理）、云端取数 Read-Through 自动缓存与本地导入镜像；调度中心扩展为 5 项任务，新增默认关闭的订阅式「云端数据定时预拉取」（支持赛前临场补拉、每日点数预估与超额自动停）。
- **推演工作区交互与稳定性升级**：默认切换为「深度 Agent 推演」模式并内置 8 套运行时取数策略预设（`prompt_policy_service.py`）；支持会话重命名、置顶与归档（`PATCH /api/sessions/{id}`）；修复切会话中断后台推演的问题（后台继续运行、侧栏展示「推演中」、切回自动经 `/stream` 续传）；新增网页表格碎行粘贴自动规整（`pasteFormat.js`）与用户气泡横排优化；运行中不再锁定输入框，深度 Agent 模式支持原生「中途插话（`POST /api/sessions/{id}/inject`）」，双模式支持按会话独立的「排队待发」队列（支持立即插话/停并发、编辑回填与本轮结束后自动续发）。
- **跨模型联网检索与云端查数增强**：在非 DeepSeek 官方网关下自动通过 `qxc-web-tool.patch.yml` 禁用会返回 401 的引擎内置 `web_search`，并在 `mcp-football` 新增跨模型通用 `web_search`（共 27 工具）；`builtin-qxc-cloud` 接入单日 `<=60` 场免费公共赛程优先、0 点数积分榜/射手榜/助攻榜，以及联赛/球队筛选直通 `/fixtures` 下推；新增 Kimi 官方预设（共 8 家）、`WebSearchConfigBox` 9 套联网参数模板、Kimi `$web_search` 两轮闭环与 IPv6 自动回退 IPv4。
- **二开指南与纯静态离线急救页**：新增 `/dev-guide`「二次开发指南」工作区、`ai-docs/二开指南--数据指标与提示词工程实战-20261128.md` 与根目录零依赖静态急救页 `rescue.html`。

### 关键修复
- **赛前判断冻结（`qxc:` 云端赛程）**：门面与判断库统一解析 `int` / 数字串 / ISO8601 字符串开赛时间（`_parse_unix_ts` / `_coerce_unix_ts`），彻底修复云端赛程冻结判断触发 HTTP 500 `TypeError` 的问题。
- **AI 管家自定义网关适配**：修正 `dsh_runner._llm_provider()` 在配置非 `opencode.ai` 兼容网关时被环境变量 `QXC_LLM_PROVIDER=opencode` 锁死模型清单的问题，确保 `/ops` 对话与自修可正常调度任意已配模型。
- **云端交锋（H2H）与近期战绩一致性**：当开放平台返回的交锋汇总与逐场比分自相矛盾时，自动按逐场比分重算 `played / wins / draws / goals / avg_goals / btts_count / over25_count / under25_count`；同时保留近期赛程返回的 `opponent_id` 与 `league_id`。
- **账号通用积分与数据服务额度同步与区分**：登录资料接口 `GET /api/auth/status` 获取实时 `creator_credits` 后同步写入本地缓存，使顶栏与设置页余额一致；设置页卡片明确区分「账号通用积分（站内）」与「数据服务剩余额度」。
- **未启用数据源元数据展示**：`GET /api/settings/datasource` 为内置演示、球小策云端、本地导入数据源补充静态兜底元数据，未启用源同样正常展示来源标签、ID 前缀与工具数量。
- **插件列表回滚标识**：`installer.describe()` 补充 `can_rollback` 字段，与前端商店回滚操作状态对齐。
- **AI 管家前端交互与报错去套娃**：修复 `AiButlerWorkspace.vue` 与 `ops.js` 中 `api.delete`、`api.get` 查询参数传参错误；本机补充知识库分组标题在空态下保持可见；`/ops` 内部报错自动隐藏「AI 管家诊断」按钮。
- **账本与凭据自检显示修正**：用量账本正确读取 `event_time` 并兼容 13 位毫秒级时间戳；系统自检卡片修正凭据契约表字段（`class` / `configured` / `sources`）并展示当前自检深度徽标。
- **壁纸探测去 404 与推演异常态清理**：新增 `GET /api/settings/wallpaper/meta`（恒返回 200 `{exists, url}`），消除页面加载时的 `/api/settings/wallpaper` 404 探测报错；推演流式报错后自动清理残留「正在推演思考」实时卡片；开启云同步时清理过期跳过提示；模型自动探测接口无入参时回退当前生效 `base_url`。

### 安全与合规加固
- **本机防跨站鉴权与全链路凭据保护**：本机服务严格校验 `Host` / `Origin` / `Sec-Fetch-Site` 防跨站调用，并为 `8601` 足球数据 MCP 启用进程内随机内部令牌鉴权；研究/运维/二开引擎与 `8629` 应急救援台统一执行全链路凭据脱敏及凭据文件防篡改保护。
- **插件体系隔离与防劫持审查**：拦截保留插件 ID（`builtin-*` / `official-*`）覆盖安装与劫持；L2 工具/数据源插件子进程实行最小化环境变量与独立凭据隔离；插件安装与投稿接入流式防压缩炸弹解压、静态安全规则审查及商店插件 Ed25519 验签防降级校验。
- **离线备份恢复与 SQLite 安全防护**：`.qxcbackup` 离线备份恢复流程强制清洗高风险运行开关，并在 SQLite 连接层启用 `trusted_schema=OFF` 防护恶意触发器/视图注入。
- **出站请求 SSRF 纵深拦截**：模型网关探测、远端公告拉取与跨模型联网检索统一实施内网/回环/元数据地址纵深拦截、同源重定向守卫与响应体字节数硬上限。
- **前端渲染净化与随仓资产对齐**：引入外链协议白名单（`safeUrl.js`）与 Markdown `DOMPurify` 白名单净化；完善离线指南对本地 `README.md` 排版及仓库内相对路径配图的安全展示，优化 `rescue.html` 在本地 `file://` 直接打开时的探活体验，并完成随仓 100% 虚构演示数据包清单与元数据同源对齐。

### 界面与文档体验
- **全局顶栏与多视口响应式优化**：修复 `1280×800`、`1440×900` 顶栏核心胶囊被裁切的问题；支持点击空白自动关闭隐私/提醒浮层与按 `Escape` 关闭模型切换弹窗；优化 `390×844` 手机端卡片头、账本/设置表格与 `/data` 球队列表排版；离线指南安全支持 `README.md` HTML 居中排版标签。
- **版本与升级体验**：新增根目录 `CHANGELOG.md` 与 `UPGRADING.md`，并在「系统设置 → 系统自检 → 关于与版本更新」及「离线指南」抽屉内置「更新日志」与「升级指南」直达入口。

---

## v1.0.0（2026-11-28）

首个开源发行版，提供本地优先的 AI 足球赛事研究工作台完整能力：
- **五大核心工作区 + AI 管家**：推演工作区（`/chat`）、数据与情报（`/data`）、复盘与账本（`/review`）、工坊与插件（`/extensions`）、AI 管家自修与三层知识库（`/ops`）及系统设置（`/settings`）。
- **可插拔数据源架构（`qxc.datasource.v1`）**：内置纯虚构演示数据包 `builtin-demo`（带 `demo:` 前缀）、球小策云端开放平台 `builtin-qxc-cloud`（`qxc:`）、官方本地导入 `official-local-import`（`local:`），支持主源与 `fallback` 策略路由。
- **双模式研报引擎**：支持「直出报告」低门槛快速分析与「深度研究」多工具 Agent 引擎，支持外挂自定义文本材料、复盘校准卡与自建提示词模板。
- **赛前留痕与自动结算**：赛前冻结判断（防事后诸葛）、版本修订链、90 分钟比分自动结算与命中率复盘。
- **数据主权与凭据隔离**：所有会话、材料、判断、账本与 `.qxcbackup` 离线备份仅存本机；按 `config/env-contract.json` 分类隔离密钥并配备提交前凭据审计闸门。
