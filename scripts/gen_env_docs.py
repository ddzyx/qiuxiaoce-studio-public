#!/usr/bin/env python3
"""从凭据契约 config/env-contract.json 生成 server/.env.example 与 ai-docs 凭据说明。

所属：球小策 Studio 构建与文档工具。
职责：契约是唯一事实来源，键名清单与说明文档不再手写；只输出键名、占位值与说明，永不读取任何真实值。

用法：
    python scripts/gen_env_docs.py           # 重新生成两个文件
    python scripts/gen_env_docs.py --check   # 只校验是否与契约一致（不一致退出码 1）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "config" / "env-contract.json"
ENV_EXAMPLE = ROOT / "server" / ".env.example"
AI_DOC = ROOT / "ai-docs" / "参考--环境变量与凭据说明-写给编码AI-20261027.md"
ORDER = ("A", "B", "C", "D", "ENV")


def _load() -> dict:
    """读取契约 JSON。"""
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def render_env_example(data: dict) -> str:
    """生成 .env.example 文本：按类别分段，机密键与运行期键一律空值。"""
    lines = [
        "# 球小策 Studio 环境变量键名清单（由 scripts/gen_env_docs.py 从 config/env-contract.json 生成，勿手改）",
        "# 本文件入库，只有键名与占位值；真实值永不入库。",
        "# 用法：复制为 server/.env 后只填你需要的 A 类键；其余类别见各段说明。",
        "",
    ]
    for cls in ORDER:
        meta = data["classes"][cls]
        items = [k for k in data["keys"] if k["class"] == cls]
        lines.append(f"# ==== {cls} 类：{meta['name']} ====")
        lines.append(f"# 存放：{meta['file']}")
        lines.append(f"# 维护：{meta['managed_by']}。{meta['note']}")
        for item in items:
            lines.append(f"# {item['ai_note']}")
            # 只有 A 类且契约给了 example 的键写成未注释的占位行，其余一律注释掉、留空值
            value = item.get("example", "") if cls == "A" else ""
            prefix = "" if cls == "A" and "example" in item else "# "
            lines.append(f"{prefix}{item['key']}={value}")
        for rule in data.get("patterns", []):
            if rule["class"] == cls:
                lines.append(f"# {rule['ai_note']}")
                lines.append(f"# {rule['prefix']}<插件ID>_<名称>=")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_ai_doc(data: dict) -> str:
    """生成写给编码 AI 的环境变量与凭据参考文档。"""
    out = [
        "# 参考：环境变量与凭据说明（写给编码 AI）",
        "",
        "> 本文由 `scripts/gen_env_docs.py` 从 `config/env-contract.json` 生成，勿手改；改契约后重新生成。",
        "",
        "## 一、先读这几条",
        "",
        "1. 凭据只能放在下表规定的文件里，经仓库根 `qxc_credentials.py` 读写；不要写进 JSON、SQLite、YAML、日志、代码默认值或提交信息。",
        "2. 绝大多数用户**不需要手写任何 .env**：模型密钥在「我的 · 模型接入」填写，登录令牌和开放平台密钥由程序自动写入。",
        "3. 机密键不会载入进程环境，程序每次现读文件，所以界面里改完立即生效，无需重启。",
        "4. 排查配置问题先调 `GET /api/system/credentials-check`：只返回键名、类别、是否已配置、来源与问题清单，不返回任何值。",
        "5. 新增环境变量必须先登记进 `config/env-contract.json`，再运行 `python scripts/gen_env_docs.py`；未登记的键程序拒绝写入，测试也会失败。",
        "",
        "## 二、五类配置与存放位置",
        "",
        "| 类别 | 名称 | 存放 | 谁维护 |",
        "|---|---|---|---|",
    ]
    for cls in ORDER:
        meta = data["classes"][cls]
        out.append(f"| {cls} | {meta['name']} | {meta['file']} | {meta['managed_by']} |")
    out.append("")
    for cls in ORDER:
        meta = data["classes"][cls]
        out += [f"## {cls} 类：{meta['name']}", "", meta["note"], "", "| 键 | 机密 | 说明 |", "|---|---|---|"]
        for item in (k for k in data["keys"] if k["class"] == cls):
            out.append(f"| `{item['key']}` | {'是' if item.get('secret') else '否'} | {item['ai_note']} |")
        for rule in data.get("patterns", []):
            if rule["class"] == cls:
                out.append(f"| `{rule['prefix']}<插件ID>_<名称>` | 是 | {rule['ai_note']} |")
        out.append("")
    out += [
        "## 已知坑",
        "",
        "- `QXC_DATA_DIR`、`QXC_ASSETS_DIR` 写进 .env 不生效：它们决定 .env 自身的位置，只能在启动命令里设置。",
        "- 设置了 `QXC_DATA_DIR` 后，A 类文件变成 `QXC_DATA_DIR/config/.env`，原来的 `server/.env` 不再被读取。",
        "- 同一个键既在 .env 又在显式环境变量里时，以环境变量为准，自检接口会报“冲突”；删掉多余的一处即可。",
        "- 把登录令牌或开放平台密钥手动写进 `server/.env` 不会被读取（它们属于 B 类），自检接口会报“错放类别”。",
        "- `server/.env` 可以是符号链接；链接断开时后端拒绝启动并报出文件路径，修复链接即可。",
        "",
    ]
    return "\n".join(out)


def main() -> int:
    """生成或校验；返回退出码。"""
    ap = argparse.ArgumentParser(description="从凭据契约生成 .env.example 与 ai-docs 说明")
    ap.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = ap.parse_args()
    data = _load()
    targets = {ENV_EXAMPLE: render_env_example(data), AI_DOC: render_ai_doc(data)}
    stale = [p for p, text in targets.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if args.check:
        for path in stale:
            print(f"与契约不一致，请运行 python scripts/gen_env_docs.py：{path.relative_to(ROOT)}")
        return 1 if stale else 0
    for path, text in targets.items():
        path.write_text(text, encoding="utf-8")
        print(f"已生成：{path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
