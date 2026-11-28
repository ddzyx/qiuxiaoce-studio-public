# MCP 工具插件样例（L2 tool 模板）

L2 = **独立子进程里的 MCP 服务**。`kind: tool` 的工具会由 Studio 生成一条 dsh mcp-client patch（stdio 传输），
由引擎拉起并把工具暴露给 Agent（工具名形如 `mcp__<插件>__<工具>`）。

## 目录结构

```
mcp-tool/
├── qxc-plugin.json          # 清单：components.mcp 指向 mcp/server.py 与 requirements.txt
├── mcp/
│   ├── server.py            # FastMCP 服务（stdio），两个示例工具
│   └── requirements.txt     # 依赖：**必须全部 == 钉版**，fastmcp 版本与 Studio 后端一致
└── README.md
```

## 两个示例工具在演示什么

| 工具 | 演示点 |
|---|---|
| `plugin_hello(name)` | 成功外壳 `{data, source, coverage, ai_note}` 怎么写；怎么从清单读自己的 id |
| `api_key_status()` | 密钥只能声明短名、由用户在设置页填写；未配置时返回**失败外壳**而不是空对象；永不打印密钥值 |

## 契约结构（每个工具都必须遵守）

```json
// 成功
{"data": ..., "source": "插件名", "coverage": {"status": "full|partial|empty", "reason": "非 full 必填真实原因"},
 "ai_note": "给什么：…\n何时会缺：…\n缺了改用：…"}
// 失败
{"data": null, "source": "插件名", "error": {"type": "稳定错误码", "fix": "可直接执行的处置"}, "ai_note": "三段式说明"}
```

`coverage.status=empty` 表示"这个源确实没有这条记录"，**不是故障**；错误码用大写字母+下划线，由调用方分支。

## 改成你自己的插件

1. 改 `qxc-plugin.json` 的 `id`/`name`/`version`/`description`，以及 `permissions`（要访问哪些域名、要不要密钥）。
2. 在 `mcp/server.py` 里换掉示例工具：函数名即工具名，docstring 即工具说明（**必须写清给什么 / 何时会缺 / 缺了改用**）。
3. 依赖只增不减地钉版：新依赖写成 `包名==版本`，并把 `fastmcp` 保持与 Studio `server/requirements.txt` 同版本。
4. 校验与打包：

```bash
<python> scripts/qxc_plugin.py validate plugin-templates/mcp-tool
<python> scripts/qxc_plugin.py pack plugin-templates/mcp-tool --out dist/
```

## 已知坑

1. **stdout 只能跑 JSON-RPC**：任何 `print()`、进度条、日志打到 stdout 都会破坏协议帧，表现为"插件启动失败"或"工具调不到"。日志一律 `sys.stderr.write` 或 `print(..., file=sys.stderr)`。
2. **依赖不钉版会被拒装**：`fastmcp>=2`、`fastmcp` 这种写法都不行，必须 `==`。
3. **密钥不能进包**：清单里只写短名（如 `API_KEY`），实际环境变量是 `QXC_PLUGIN_<ID 大写下划线>_<短名>`，由用户在插件设置页填；包内出现密钥（包括 `"sk-" + "…"` 这种拼接）会被安装校验拒绝。
4. **工具名要稳定**：Agent 的 Skill 里会写死工具名，改名等于破坏已有资产，只增不改。
5. **工具之间不要共享可变全局状态**：子进程随时可能被重启，需要持久化的数据放插件私有目录（`QXC_PLUGIN_DATA_DIR`）。

## 本地手工试跑

```bash
QXC_PLUGIN_DIR=$PWD/plugin-templates/mcp-tool <python> plugin-templates/mcp-tool/mcp/server.py
```

它会在 stdio 上等 JSON-RPC；直接敲回车看不到界面是正常的（stdio 服务没有交互式 UI）。
