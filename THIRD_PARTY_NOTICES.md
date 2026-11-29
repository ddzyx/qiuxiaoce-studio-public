# 第三方开源组件与数据声明（THIRD_PARTY_NOTICES）

本文件说明 **球小策 Studio**（MIT License，见根目录 [LICENSE](LICENSE)）所使用或集成的第三方开源软件依赖及随仓分发的虚构演示数据包说明。

> 核对范围：`server/requirements.txt` 与运行环境、`web/package.json` 与 `web/node_modules/`、`scripts/build_demo_pack.py` 与 `engine-assets/data-pack/manifest.json`。
> 所有版本号均取自当前工程实际锁定与核验版本；传递依赖遵循对应生态包管理器清单中的各自开源许可证。

---

## 一、Python 后端与工具链依赖（`server/requirements.txt`）

| 组件 | 锁定版本 | 许可证 | 用途说明 | 项目主页 / 仓库 |
|---|---|---|---|---|
| `deepseek-harness-sdk` | `0.2.1rc2` | MIT | 智能体引擎核心 SDK | https://github.com/deepseek-ai/deepseek-harness |
| `deepseek-harness-runtime-bin` | `0.2.1rc2` | MIT | 智能体引擎配套运行时二进制（与 SDK 同版本配套） | https://github.com/deepseek-ai/deepseek-harness |
| `fastapi` | `0.142.2` | MIT | 后端 REST 与 SSE HTTP 服务框架 | https://github.com/fastapi/fastapi |
| `uvicorn` | `0.54.0` | BSD-3-Clause | ASGI 应用服务器 | https://uvicorn.dev/ |
| `pydantic` | `2.12.3` | MIT | 请求/响应数据校验与模型定义 | https://github.com/pydantic/pydantic |
| `aiosqlite` | `0.20.0` | MIT | 本地 SQLite 异步访问封装 | https://github.com/omnilib/aiosqlite |
| `httpx` | `0.28.1` | BSD-3-Clause | 异步/同步 HTTP 客户端（模型网关与云端请求） | https://github.com/encode/httpx |
| `python-dotenv` | `1.2.4` | BSD-3-Clause | 本地 `.env` 凭据与配置解析 | https://github.com/theskumar/python-dotenv |
| `zstandard` | `0.25.0` | BSD-3-Clause | 引擎会话日志 `.jsonl.zstd` 解压（账本采集） | https://github.com/indygreg/python-zstandard |
| `fastmcp` | `2.13.1` | Apache-2.0 | 本地足球数据与插件 MCP 服务框架 | https://gofastmcp.com |
| `openpyxl` | `3.1.5` | MIT | 本地数据导入解析 XLSX（只读加载，不求值公式）与生成标准参考宽表模板 | https://openpyxl.readthedocs.io |
| `cryptography` | `50.0.2` | Apache-2.0 OR BSD-3-Clause | 插件包与发布清单的 Ed25519 签名与验签 | https://github.com/pyca/cryptography |

---

## 二、Node.js 前端依赖（`web/package.json`）

以下为当前工作区实际安装的精确版本（对应 `web/package.json` 声明的语义化版本范围）：

| 组件 | 实际版本 | 许可证 | 类型 | 项目主页 / 仓库 |
|---|---|---|---|---|
| `vue` | `3.5.43` | MIT | 运行时依赖（前端框架） | https://vuejs.org/ |
| `vue-router` | `4.6.4` | MIT | 运行时依赖（前端路由） | https://router.vuejs.org |
| `pinia` | `3.0.4` | MIT | 运行时依赖（状态管理） | https://pinia.vuejs.org |
| `markdown-it` | `14.3.2` | MIT | 运行时依赖（Markdown 渲染） | https://github.com/markdown-it/markdown-it |
| `dompurify` | `3.5.0` | Apache-2.0 / MPL-2.0 | 运行时依赖（帮助文档 HTML 白名单安全清洗） | https://github.com/cure53/DOMPurify |
| `tdesign-icons-vue-next` | `0.3.7` | MIT | 运行时依赖（界面图标集） | https://github.com/Tencent/tdesign-icons |
| `vite` | `6.4.3` | MIT | 构建期依赖（前端打包工具） | https://vite.dev |
| `@vitejs/plugin-vue` | `6.0.9` | MIT | 构建期依赖（Vue 单文件组件编译） | https://github.com/vitejs/vite-plugin-vue |

---

## 三、随仓虚构演示数据包说明（`engine-assets/data-pack/football_demo.db`）

仓库 `engine-assets/data-pack/` 目录随包附带 100% 确定性合成的虚构演示 SQLite 数据包 `football_demo.db` 及元信息文件 `manifest.json`（由 `scripts/build_demo_pack.py` 生成，纯 Python `sqlite3` 离线构建）：

1. **零版权与零真实数据**：包含 2 个虚构联赛（苍穹超级联赛、北境冠军联赛）、16 支虚构球队、64 场模拟赛程及交锋/伤停/阵容/市场参考值与自定义扩展指标，不采集或再分发任何第三方真实商业赛事数据。
2. **用途定位**：仅用于球小策 Studio 开箱演练、离线自动化测试及静态站点演示回放，不代表真实比赛结果或任何实际预测依据。

---

## 四、常用开源许可证声明摘要与全文索引

本项目及上述第三方依赖涉及以下标准开源许可证（具体著作权归原作者与各自社区所有，使用或二次分发时须保留原版权与许可声明）：

1. **MIT License**
   - 适用于本项目主体代码及多数 Python/Node 依赖。允许在保留原版权声明与许可声明的前提下自由使用、复制、修改、合并、发布与分发；软件按「现状（AS IS）」提供，不附带任何明示或暗示担保。
   - 标准文本：https://opensource.org/license/mit
2. **BSD 3-Clause License（BSD-3-Clause）**
   - 适用于 `uvicorn`、`httpx`、`python-dotenv`、`zstandard`（以及 `cryptography` 双许可选项之一）。要求源码及二进制分发均须保留版权声明、条件列表与免责声明，且未经明确书面许可不得使用原作者或机构名称进行背书推广。
   - 标准文本：https://opensource.org/license/bsd-3-clause
3. **Apache License 2.0（Apache-2.0）**
   - 适用于 `fastmcp`（以及 `cryptography` 双许可选项之一）。除保留版权与许可声明外，还包含明确的专利授权条款及对修改文件标注变更说明的要求。
   - 标准文本：https://www.apache.org/licenses/LICENSE-2.0
4. **双许可说明（`Apache-2.0 OR BSD-3-Clause`）**
   - 分发或集成 `cryptography` 时，可按各自许可证条款任选其一遵守并保留相应版权声明。
