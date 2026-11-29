# 球小策 Studio 内置排障与运维知识库（最高优先级索引）

> **强制检索纪律**：本知识库为官方权威排障方案库（本机补充条目优先级更高，其次为本目录）。收到问题或报错时，**第一步必须对照下表读取对应文档正文并优先执行其标准方案**；不得跳过知识库直接凭猜测修改代码。

| 症状 / 报错关键词 | 对应文档 | 一句话速判 |
|---|---|---|
| 模型未配置 / `LLM_NOT_CONFIGURED` / 401 / 403 / 404 / `LLM_GATEWAY_ERROR` / HTTP 400 / `MissingSessionID` / `stream_options` / 模型列表过旧 / 超时 | `engine-assets/support-kb/01-模型配置与网关报错.md` | 核对网关地址、模型 ID、`extra_headers`（如 `opencode.ai` 的 `x-opencode-session`）与刷新模型缓存 |
| 登录授权失败 / 未登录 / 数据源为空 / 演示数据与云端切换 / `mcp-football` 8601 不通 / 实体 ID 缺前缀 | `engine-assets/support-kb/02-账号登录与数据源.md` | 检查 `data/config/datasource.json`、`8601` 数据服务与授权状态 |
| Excel/CSV 导入报错 / 自定义字段不生效 / 判断无法结算 / 账本无用量 / Skill 或角色不生效 / `engine-assets` 只读 | `engine-assets/support-kb/03-数据导入与复盘归档.md` | 用户资产写 `data/user-assets/`，导入字段映射与自动结算开关核对 |
| 改坏代码服务起不来 / 白屏 / 回滚快照 / 应急救援页 `8629` / `dsh` 引擎升级与破坏性更新拦截 / `.qxcbackup` 备份 | `engine-assets/support-kb/04-保活快照回滚与引擎升级.md` | 用快照回滚或打开独立救援页，升级 `dsh` 必须先过沙箱兼容门禁 |
| 版本升级 / 拉取最新代码 / `update.sh` / `update.bat` / `git pull --ff-only` 失败 / 历史分叉 / 二次开发合并 / 代码冲突 | `engine-assets/support-kb/05-版本升级与二开代码合并.md` | 严禁 `reset --hard`，先建保护分支再 `fetch + merge --no-ff` 并过安全审计与构建 |

## 常用本机位置（只写相对定位规则，真实目录按运行期 config 推导）

- `AGENTS.md`：仓库开发红线、凭据纪律、提交自检
- `UPGRADING.md`：版本无损升级、源码二开合并与升级后验证指南
- `ai-docs/AI代码地图--功能到文件索引-20261128.md`：功能到前后端源码文件快速定位
- `ai-docs/参考--接口与错误码速查-写给编码AI-20261027.md`：全部后端接口与错误码契约
- `data/user-assets/support-kb/`：本机用户/维护者补充知识库（可自由增删改，升级软件不覆盖）
