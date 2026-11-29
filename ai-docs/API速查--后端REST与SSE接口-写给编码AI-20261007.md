# API 速查：后端 REST 与 SSE 接口（写给编码 AI）

> 读者：二开/集成的编码 AI。基址 `http://127.0.0.1:8620`；前端 SPA 由同一端口托管。
> 本文与代码同批维护（AGENTS 9.1）；新增端点后必须同步更新本文。

## 0. 通用约定

- JSON 请求/响应，UTF-8；**统一外壳**：成功 `{code, msg, data, ai_note, request_id}`，失败多 `error: {type, fix, retryable, context}`，HTTP 状态与 `code` 一致；业务数据一律取 `data`，失败按 `error.type` 处理并照 `error.fix` 执行。逐端点说明与全部错误码见《参考--接口与错误码速查-写给编码AI-20261027.md》（由代码生成，以它为准）。
- 写请求（POST/PUT/DELETE）带 `Origin: http://127.0.0.1:8620`，否则返回 403 `ORIGIN_FORBIDDEN`；删除类接口返回 200 + `data: null`。
- **CORS/来源**：非安全方法校验 `Origin`（本机回环白名单）；仅支持本机监听 `127.0.0.1`。
- SSE 响应头带 `X-Accel-Buffering: no`；自建反代必须 `proxy_buffering off`。

## 1. 会话与研究（SSE 核心）

| 方法/路径 | 说明 |
|---|---|
| `POST /api/sessions` | 建会话（可带 title/model_main/mode，默认 `mode=agent`） |
| `GET /api/sessions` / `GET /api/sessions/{id}` | 列表 / 详情（含 `use_calibration`、`pinned`、`archived`、`running`、`run_started_at`），全文检索见 `GET /api/sessions/search?q=` |
| `PATCH /api/sessions/{id}` | 局部更新会话元信息（重命名 `title` / 置顶 `pinned` / 归档 `archived`） |
| `DELETE /api/sessions/{id}` | 删除（软删+消息级联清除） |
| `GET/PUT /api/sessions/{id}/materials` | 读取或全量覆盖当前会话直挂材料清单 `{material_ids}` |
| `PUT /api/sessions/{id}/calibration` | 开关个人复盘校准卡注入 `{use_calibration: bool}` |
| `POST /api/sessions/{id}/messages` | **发消息并 SSE 流式返回**（可附 `template`/`fixture_id`/`material_ids`/`use_calibration`） |
| `POST /api/sessions/{id}/inject` | **运行中途插话**（仅限 `agent` 模式运行中：不打断当前推理注入指令、落库并广播 `user_injected`；空闲返回 `409 SESSION_NO_ACTIVE_RUN`，`direct` 模式返回 `409 SESSION_INJECT_UNSUPPORTED`） |
| `POST /api/sessions/{id}/stop` | 停止当前运行（202） |
| `GET /api/sessions/{id}/messages` | 历史消息+事件快照（刷新恢复） |
| `GET /api/sessions/{id}/stream?last_seq=N` | 断线重连或切回后台运行会话：从 N 重放（`Last-Event-ID` 亦可） |

**SSE 帧格式**：`data: {json}\n\n`，带 seq 的事件有 `id:` 行（EventSource 自动重连带位点）；空闲 0.5s 发 `: keepalive` 注释帧保活。

**事件类型**：`text`（整段正文终帧）/ `text_delta`（增量正文，实时流不落库）/ `reasoning`（思考过程整块）/ `reasoning_delta` / `user_injected`（运行中途插话落库通知）/ `tool_call`（工具调用状态）/ `agent_spawn`（子 Agent 委派谱系，含 childId/label）/ `agent_message` / `plan` / `notification`（中性告知）/ `done`（含 usage；子任务未收尾会带告警）/ `error`。

**坑**：同一会话并发发送返回 **409 `SESSION_RUNNING`**；会话不存在 404 `NOT_FOUND`；SSE 流内 `error` 事件的 `data` 为 `{message, ai_note, error}`；引擎会话冲突时系统自动换新引擎会话并以 notification 告知（摘要续接）。

## 2. 数据查询与智能清洗导入

| 方法/路径 | 说明 |
|---|---|
| `GET /api/data/fixtures?date=YYYY-MM-DD&league_id=&team_id=&limit=` | 赛程（北京时间当日，含 `custom_fields`） |
| `GET /api/data/fixtures/{fixture_id}` | 单场详情 |
| `GET /api/data/teams/search?keyword=` / `GET /api/data/teams/{id}` / `GET /api/data/teams/{id}/recent` | 球队检索/详情/近期 |
| `GET /api/data/leagues/search?keyword=` | 联赛检索 |
| `GET /api/data/h2h?team_id_a=&team_id_b=` | 交锋 |
| `GET /api/data/cache/overview` / `PUT /api/data/cache/policy` / `POST /api/data/cache/clear` | 本地标准库（`data/football.db`）各表行数总览、分类型 TTL 缓存策略更新与按来源（`qxc`/`local`）清理 |
| `GET/PUT /api/data/prefetch/config` / `POST /api/data/prefetch/run` | 订阅式云端数据定时预拉取配置（订阅联赛/竞彩/赛前补拉/每日点数上限与预估）与立即触发预拉取 |
| `GET /api/local-import/summary` / `templates` / `templates/{table}.csv` / `templates/wide_reference.xlsx` | 本地导入统计与单表头模板 / 3 页参考工作簿下载 |
| `POST /api/local-import/batches` / `{id}/infer-recipe` / `{id}/apply-recipe` / `{id}/commit` / `{id}/revert` | 3 层智能清洗批次上传、白名单配方推断、5 行对比预览、确定性入库与撤销 |
| `GET /api/local-import/batches/{id}/quarantine.csv` / `GET|POST|DELETE /api/local-import/recipes` / `custom-fields` | 坏行隔离下载、配方复用与 L1 自定义字段口径 CRUD |

**坑**：数据源为 `qxc_cloud` 时数据查询**按点数计费**（受 `QXC_METERED_CALL_LIMIT` 单轮熔断上限保护）；数据服务未启动返回 503 `DATA_SERVICE_UNAVAILABLE`，查询被拒返回具体错误码（如 404 `ENTITY_NOT_FOUND`）；`builtin-demo` 为 100% 虚构示例数据包（2 虚构联赛 / 16 虚构队 / 64 场）。

## 3. 材料实验室

| 方法/路径 | 说明 |
|---|---|
| `POST /api/materials/upload`（multipart file）/ `POST /api/materials/paste` | 新建材料（draft；txt/csv/json/md，≤10MB） |
| `GET /api/materials?status=` / `GET /api/materials/{id}` | 列表/详情 |
| `GET /api/materials/{id}/preview` | 预览（**纯本地解析**，返回行数/CSV列头/JSON结构/本地提取的实体候选，`entities_verified=false`） |
| `POST /api/materials/{id}/verify-entities` | **显式**实体验证（经球队库；云端源下计费） |
| `POST /api/materials/{id}/confirm` | 确认用途+实体（body: `{"purpose": "...", "entities": [...]}`）→ 注入引擎工作区 |
| `DELETE /api/materials/{id}` | 删除（含工作区副本） |

## 4. 判断复盘

| 方法/路径 | 说明 |
|---|---|
| `GET /api/review/judgments?status=` / `GET /api/review/reports` / `GET /api/review/summary` | 列表/成果/统计 |
| `POST /api/review/judgments/freeze` | 冻结（需能确证未开赛；已开赛 400） |
| `POST /api/review/judgments/{jid}/revise` / `/withdraw` | 修订（出版本链）/ 撤回 |
| `POST /api/review/judgments/settle?limit=` | 手动结算（真实赛果按数据源取） |
| `GET /api/review/backtest?refresh=0\|1` | 0 Token 多维（方法/联赛/把握度/`custom_fields`）自动回测 |
| `GET/PUT /api/review/calibration` / `POST .../suggestions/{id}/{apply,dismiss}` | 个人校准卡读取编辑与待确认建议采纳/忽略 |
| `POST /api/reports/{id}/export` 等 | 成果导出 |

## 5. 设置 / 账号 / 工坊 / 插件 / 同步与备份

| 组 | 代表端点 |
|---|---|
| `/api/settings` | `GET/PUT datasource`（**即时生效**，返回 `dynamic/qxc_cloud_ready`）、`GET/PUT workbench`、`GET/PUT llm`、`POST llm/test`、`GET/PUT privacy`、`GET wallpaper/meta`、`GET/POST/DELETE wallpaper`、`GET memory`、`DELETE memory/{filename}` |
| `/api/auth` | `GET status`、`POST login`（本机 loopback）、`POST logout` / `logout-others` |
| `/api/creator` | `GET source`（数据密钥掩码/点数）、`POST refresh`（领取密钥，需登录） |
| `/api/workshop` | `GET/POST/PUT/DELETE skills|agents`、`GET/POST/PUT/DELETE prompts`、`POST pack-plugin`、`GET pack-plugin/download/{filename}`、`POST submit-plugin` |
| `/api/plugins` | 已装插件启停/设置/密钥/卸载/开发者挂载 + `/api/plugins/store/*`（`installed`/`browse`/`detail/{slug}`/`install`/`pack`/`submit`/`mine`/`reviews/{slug}`/`source`） |
| `/api/sync` | 免登录 `.qxcbackup` 离线备份（`GET backup/export`、`POST backup/inspect`、`POST backup/restore`、`GET backup/local-list`）+ 云同步 v2（`status`/`snapshots`/`push`/`preview`/`pull`/`install-missing`） |
| `/api/system` | 指标/指南/5 任务调度/自检：`GET metrics`、`GET docs`、`GET docs/{slug}`、`GET scheduler`、`PUT scheduler/{job_name}`、`POST scheduler/{job_name}/run`、`GET checks`、`GET notifications`、`GET/POST legal-consent`、`GET privacy-status` |
| `/api/ops` | 内置 AI 管家独立运维工作区（状态、自修对话 SSE、配置快照与回滚、三层排障知识库增删改查与热更新同步） |

## 6. 调用建议

1. **先探测**：`/api/health` → `/api/system/metrics` → `/api/settings/datasource`（或 `/api/data/sources`），
   判断启用了哪些数据源（`data.enabled` 与 `data.primary`）再调用业务接口；实体 ID 一律带源前缀
   （`demo:` / `local:` / `qxc:`），跨源不通用。
2. **别绕过界面写凭据**：模型密钥只经「设置 · 模型网关」或 `.env`；API 层没有也不应出现密钥明文参数。
3. **SSE 客户端**：普通 EventSource 只能 GET；发消息用 fetch + ReadStream 解析或 EventSource Polyfill，处理 `id:`/重连/409。
4. **费控**：`qxc_cloud` 下查数/实体验证/结算都可能扣点；批量脚本必须显式告知用户并获得确认，且优先用虚构 `demo` 调试。
5. 自建反代/网关：务必 `proxy_buffering off` + 不改 Host 头；不要把 8620 直接暴露公网。
