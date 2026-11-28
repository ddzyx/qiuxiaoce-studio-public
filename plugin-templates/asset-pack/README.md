# 资产包样例插件（L1 模板）

L1 = **纯文本资产**：Skill、Agent 角色、Prompt、规则、数据字典。没有可执行代码，安装后由 Studio 挂载给引擎使用。

## 目录结构

```
asset-pack/
├── qxc-plugin.json            # 清单（manifest v2），组件的路径都在这里登记
├── skills/example-skill/
│   └── SKILL.md               # Skill：frontmatter 的 name 必须等于目录名 example-skill
├── agents/analyst.md          # Agent 角色档案：首行固定 # 角色：<名>
├── prompts/
│   ├── speed-overview.json    # 快捷 Prompt：一个文件一条，结构 {"name", "content"}
│   └── gap-compare.json
├── rules/wording.md           # 规则：装好后并入引擎规则，始终生效
└── dicts/fields.md            # 数据字典：镜像到工作区 plugin-dicts/<插件 id>/，作为字段口径唯一来源
```

## 改成你自己的插件（四步）

1. 复制整个目录，改 `qxc-plugin.json` 的 `id`（小写 kebab，如 `acme-pre-match`）、`name`、`version`、`description`。
2. 改 Skill 目录名与 `SKILL.md` frontmatter 的 `name`——**两者必须完全一致**，且只能用小写字母、数字、连字符（`^[a-z0-9]+(?:-[a-z0-9]+)*$`）。中文名只能写在正文 H1。
3. 替换正文内容：Skill 里引用的工具名必须真实存在（以足球数据服务实际提供的工具为准，写错不会报错，只会"用不上"）。
   规则与数据字典装好后分别并入引擎规则、镜像到工作区 `plugin-dicts/<插件 id>/`；Skill 里引用字典一律写这个镜像路径。
4. 跑校验与打包：

```bash
# 仓库根目录执行；<python> 用 server/.venv/bin/python
<python> scripts/qxc_plugin.py validate plugin-templates/asset-pack
<python> scripts/qxc_plugin.py pack plugin-templates/asset-pack --out dist/
```

校验通过后，把 zip 交给 Studio：设置 → 插件 → 从本地 zip 安装。

## 硬性要求（校验器会拦）

| 要求 | 违反后果 |
|---|---|
| `SKILL.md` 的 `name` 等于所在目录名，且是 kebab-case | 引擎**静默跳过**该 Skill（无报错，表现为"技能不生效"） |
| `skills` 只登记扫描根的直接子目录（`skills/<key>/SKILL.md`），不嵌套 | 深一层的 SKILL.md 不会被发现 |
| 规则/字典是 `.md`；Prompt 是 `.json`，一个文件一条 `{"name", "content"}` | 挂载失败或内容为空 |
| 组件路径都是相对路径，不写 `../` 或绝对路径 | 校验失败（防目录穿越） |
| 包内不得出现任何密钥（含 `"sk-" + "…"` 这类拼接生成的） | 拒装；密钥只能声明短名由用户在设置页填写 |
| `permissions.filesystem` 只允许 `plugin_dir` 或 `null` | 官方 schema 校验不过，安装被拒 |
| 文案不使用涉彩俗称 | 校验失败（禁用词表见 `ai-docs/开发规范--Skill-Prompt-Agent资产编写创建规范-20261005.md`） |

## 本地调试

```bash
<python> scripts/qxc_plugin.py dev plugin-templates/asset-pack
```

需要先在 Studio 设置里打开「开发者模式」；挂载后改文件即生效（L1 是热更新，下次引擎会话读到新内容）。
