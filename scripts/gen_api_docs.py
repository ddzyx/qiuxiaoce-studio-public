#!/usr/bin/env python3
"""从后端路由、错误码注册表与成功说明注册表生成《参考--接口与错误码速查》。

所属：球小策 Studio 构建与文档工具。
职责：接口文档与代码同源——端点清单取自 FastAPI 路由，说明取自 contract/routes_notes，
错误码取自 contract/errors.py 汇总结果；不手写，避免文档与代码漂移。

用法：
    server/.venv/bin/python scripts/gen_api_docs.py           # 重新生成
    server/.venv/bin/python scripts/gen_api_docs.py --check   # 只校验是否一致（不一致退出码 1）
"""
from __future__ import annotations

import argparse
import importlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ai-docs" / "参考--接口与错误码速查-写给编码AI-20261027.md"
ROUTER_MODULES = (
    "sessions", "report", "data", "local_import", "materials", "review", "settings", "workshop",
    "auth", "creator", "plugins", "plugin_host", "sync", "system", "update", "ops", "dev",
)


def _load_app():
    """在隔离数据目录下导入后端，返回 (路由列表, 错误码表)。导入不触发生命周期，不写真实数据。"""
    os.environ.setdefault("QXC_DATA_DIR", tempfile.mkdtemp(prefix="qxc-apidocs-"))
    sys.path[:0] = [str(ROOT), str(ROOT / "server")]
    import app.main  # noqa: F401  确保 main 路由注册
    from fastapi.routing import APIRoute

    from app.contract.errors import ERRORS
    from app.contract.notes import note_for

    routes = []
    modules = [("main", app.main._main_router)] + [
        (name, importlib.import_module(f"app.routers.{name}").router) for name in ROUTER_MODULES
    ]
    for name, router in modules:
        for r in router.routes:
            if not isinstance(r, APIRoute):
                continue
            endpoint = getattr(r, "original_endpoint", r.endpoint)
            doc = (endpoint.__doc__ or "").strip().splitlines()
            routes.append({
                "module": name,
                "methods": ",".join(sorted(m for m in r.methods if m != "HEAD")),
                "path": r.path,
                "summary": doc[0] if doc else "",
                "note": note_for(endpoint),
            })
    return routes, ERRORS


def _cell(text: str) -> str:
    """表格单元格转义（竖线与换行）。"""
    return (text or "").replace("|", "\\|").replace("\n", " ")


def render() -> str:
    """生成完整 Markdown 文本。"""
    routes, errors = _load_app()
    out = [
        "# 参考：后端接口与错误码速查（写给编码 AI）",
        "",
        "> 本文由 `scripts/gen_api_docs.py` 从代码生成，勿手改；改接口说明改 `server/app/contract/routes_notes/`，改错误码改 `server/app/contract/errors.py` 与 `codes/`，然后重新生成。",
        "",
        "## 一、统一响应外壳",
        "",
        "所有 JSON 接口（SSE 流、文件下载、重定向除外）返回：",
        "",
        "```json",
        '{"code": 200, "msg": "一句话结论", "data": {}, "ai_note": "给 AI 的说明", "request_id": "r_xxxxxxxxxxxx"}',
        "```",
        "",
        "失败时 HTTP 状态码与 `code` 一致，`data` 为 null，并多一个 `error`：",
        "",
        "```json",
        '{"code": 409, "msg": "...", "data": null, "ai_note": "为什么会这样", "error": {"type": "稳定错误码", "fix": "下一步怎么做", "retryable": false, "context": {}}, "request_id": "r_..."}',
        "```",
        "",
        "读取规则：",
        "",
        "1. 先看 HTTP 状态 / `code`；成功取 `data`，列表接口的 `data` 是数组或 `{list, total}`。",
        "2. 失败按 `error.type` 分支处理，照 `error.fix` 执行；`retryable=false` 时不要原样重试。",
        "3. `ai_note` 说明了数据为什么为空、缺什么、该改调哪个接口——为空不等于故障，先读 `ai_note`。",
        "4. 把报错交给维护者时附上 `request_id`（响应头 `X-Request-Id` 相同）。",
        "5. 写请求（POST/PUT/DELETE）必须带 `Origin: http://127.0.0.1:8620`，否则返回 `ORIGIN_FORBIDDEN`。",
        "6. SSE 流（`POST /api/sessions/{id}/messages` 等）不套外壳；流内 `error` 事件的 `data` 为 `{message, ai_note, error}`。",
        "",
        "## 二、接口清单",
        "",
    ]
    current = None
    for r in routes:
        if r["module"] != current:
            current = r["module"]
            out += [f"### {current}", "", "| 方法 | 路径 | 用途 | 说明（ai_note） |", "|---|---|---|---|"]
        out.append(f"| {r['methods']} | `{r['path']}` | {_cell(r['summary'])} | {_cell(r['note'])} |")
        nxt = routes.index(r) + 1
        if nxt == len(routes) or routes[nxt]["module"] != current:
            out.append("")
    out += ["## 三、错误码", "", "| 错误码 | HTTP | 可重试 | 结论 | 原因（ai_note） | 处置（fix） |", "|---|---|---|---|---|---|"]
    for name in sorted(errors):
        spec = errors[name]
        out.append(f"| `{name}` | {spec.http} | {'是' if spec.retryable else '否'} | {_cell(spec.msg)} | {_cell(spec.ai_note)} | {_cell(spec.fix)} |")
    out.append("")
    return "\n".join(out)


def main() -> int:
    """生成或校验，返回退出码。"""
    ap = argparse.ArgumentParser(description="生成接口与错误码速查")
    ap.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = ap.parse_args()
    text = render()
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            print(f"与代码不一致，请运行 python scripts/gen_api_docs.py：{OUT.relative_to(ROOT)}")
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"已生成：{OUT.relative_to(ROOT)}（{text.count(chr(10))} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
