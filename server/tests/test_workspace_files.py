"""工作区与项目文件浏览、预览、安全下载及边界拦截测试。

所属模块：server/tests/test_workspace_files.py
主要职责：在临时隔离数据目录（QXC_DATA_DIR）下验证：
1. /api/system/workspace-files 枚举与分类/搜索/倒序排序；
2. /api/system/workspace-files/content 预览 Markdown 大纲、JSON/CSV、路径容错（data/workspace/、file://、#L1-L5）；
3. /api/system/workspace-files/download UTF-8 附件下载、图片 inline、HTML/SVG 强制 attachment 防 XSS；
4. 路径穿越、工作区外软链接、凭据与私有目录拦截（403/404/400）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
sys.path[:0] = [str(ROOT), str(SERVER)]

TMP_ROOT = Path(tempfile.mkdtemp(prefix="qxc-wsfiles-"))
os.environ["QXC_DATA_DIR"] = str(TMP_ROOT)

from _iso import isolate  # noqa: E402

isolate(TMP_ROOT)

import app.main as main_mod  # noqa: E402
from app.db import init_db  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单条断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def main() -> int:
    init_db()
    ws = TMP_ROOT / "workspace"
    (ws / "artifacts" / "2026-11-28").mkdir(parents=True, exist_ok=True)
    (ws / "materials" / "2026-11-28").mkdir(parents=True, exist_ok=True)
    (ws / "memory").mkdir(parents=True, exist_ok=True)
    (TMP_ROOT / "config").mkdir(parents=True, exist_ok=True)

    # 造一组测试文件（含中文文件名与不同时间序）
    f_old = ws / "memory" / "notes.md"
    f_old.write_text("# 长期记忆\n\n## 规则\n正文\n", encoding="utf-8")
    os.utime(f_old, (time.time() - 300, time.time() - 300))

    f_mat = ws / "materials" / "2026-11-28" / "情报.txt"
    f_mat.write_text("主队主力前锋伤停\n", encoding="utf-8")
    os.utime(f_mat, (time.time() - 120, time.time() - 120))

    f_art = ws / "artifacts" / "2026-11-28" / "测试研报.md"
    f_art.write_text("# 深度研报\n\n## 基本面\n对比数据\n\n### 伤停情况\n暂无\n", encoding="utf-8")

    f_json = ws / "artifacts" / "2026-11-28" / "summary.json"
    f_json.write_text('{"match": "测试队 vs 客队", "confidence": "high"}', encoding="utf-8")

    f_csv = ws / "artifacts" / "2026-11-28" / "table.csv"
    f_csv.write_text("team,xg\nHome,1.52\nAway,1.10\n", encoding="utf-8")

    f_html = ws / "artifacts" / "2026-11-28" / "xss.html"
    f_html.write_text("<script>alert(1)</script>", encoding="utf-8")

    f_png = ws / "artifacts" / "2026-11-28" / "chart.png"
    f_png.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

    # 敏感文件与越界软链接夹具
    (ws / ".env").write_text("SECRET=fake\n", encoding="utf-8")
    (ws / "credentials.env").write_text("TOKEN=fake\n", encoding="utf-8")
    (TMP_ROOT / "config" / "llm.json").write_text('{"api_key":"fake"}', encoding="utf-8")
    outside = TMP_ROOT / "outside_secret.txt"
    outside.write_text("outside", encoding="utf-8")
    try:
        os.symlink(outside, ws / "artifacts" / "leak_link.md")
        has_symlink = True
    except OSError:
        has_symlink = False

    client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")

    print("== 1. 列表与排序/筛选 ==")
    r_list = client.get("/api/system/workspace-files")
    b_list = r_list.json()
    items = (b_list.get("data") or {}).get("items") or []
    paths = [it["path"] for it in items]
    check("列表接口 200 且含测试产物", r_list.status_code == 200 and "artifacts/2026-11-28/测试研报.md" in paths)
    check("敏感 .env / credentials.env 不出现在列表", ".env" not in paths and "credentials.env" not in paths)
    if has_symlink:
        check("工作区外软链接不出现在列表", "artifacts/leak_link.md" not in paths)
    check("按修改时间倒序，老文件排后", paths.index("artifacts/2026-11-28/测试研报.md") < paths.index("memory/notes.md"))

    r_cat = client.get("/api/system/workspace-files", params={"category": "materials", "q": "情报"})
    cat_items = (r_cat.json().get("data") or {}).get("items") or []
    check("分类与关键字联合筛选生效", len(cat_items) == 1 and cat_items[0]["name"] == "情报.txt")

    print("== 2. 内容预览与路径容错 ==")
    r_md = client.get("/api/system/workspace-files/content", params={"path": "artifacts/2026-11-28/测试研报.md"})
    md_data = r_md.json().get("data") or {}
    check("Markdown 预览提取标题与大纲",
          r_md.status_code == 200 and md_data.get("title") == "深度研报" and len(md_data.get("headings") or []) == 2)

    r_prefix = client.get("/api/system/workspace-files/content", params={
        "path": "file://data/workspace/artifacts/2026-11-28/测试研报.md#L1-L5",
    })
    check("兼容 file://、data/workspace/ 前缀与 #L1-L5 后缀",
          r_prefix.status_code == 200 and (r_prefix.json().get("data") or {}).get("path") == "artifacts/2026-11-28/测试研报.md")

    r_json = client.get("/api/system/workspace-files/content", params={"path": "artifacts/2026-11-28/summary.json"})
    r_csv = client.get("/api/system/workspace-files/content", params={"path": "artifacts/2026-11-28/table.csv"})
    check("JSON 与 CSV kind 识别准确",
          (r_json.json().get("data") or {}).get("kind") == "json"
          and (r_csv.json().get("data") or {}).get("kind") == "csv")

    r_repo = client.get("/api/system/workspace-files/content", params={"path": "README.md#L1-L10", "scope": "repo"})
    check("repo 作用域可读公开 README.md", r_repo.status_code == 200 and bool((r_repo.json().get("data") or {}).get("content")))

    print("== 3. 下载与防 XSS 响应头 ==")
    r_dl = client.get("/api/system/workspace-files/download", params={"path": "artifacts/2026-11-28/测试研报.md"})
    cd_dl = r_dl.headers.get("content-disposition", "")
    check("中文文件名下载 200 且带 UTF-8 attachment",
          r_dl.status_code == 200 and "attachment;" in cd_dl and "UTF-8''" in cd_dl and "深度研报" in r_dl.text,
          f"status={r_dl.status_code} cd={cd_dl!r}")

    r_img = client.get("/api/system/workspace-files/download", params={
        "path": "artifacts/2026-11-28/chart.png", "inline": "1",
    })
    check("光栅图片 inline=1 允许内联返回",
          r_img.status_code == 200 and "inline;" in r_img.headers.get("content-disposition", ""))

    r_html_dl = client.get("/api/system/workspace-files/download", params={
        "path": "artifacts/2026-11-28/xss.html", "inline": "1",
    })
    check("HTML 即使传 inline=1 也强制 attachment 下载",
          r_html_dl.status_code == 200 and "attachment;" in r_html_dl.headers.get("content-disposition", ""))

    print("== 4. 安全边界与异常码 ==")
    forbidden_cases = [
        ("路径穿越 ../../server/.env", {"path": "../../server/.env"}),
        ("工作区 .env", {"path": ".env"}),
        ("工作区 credentials.env", {"path": "credentials.env"}),
        ("repo 作用域读 server/.env", {"path": "server/.env", "scope": "repo"}),
        ("repo 作用域读 local/ 私有文档", {"path": "local/rules/AGENTS-私有补充.md", "scope": "repo"}),
        ("repo 作用域读 docs/ 私有开发文档", {"path": "docs/INDEX.md", "scope": "repo"}),
        ("repo 作用域读 logs/ 日志目录", {"path": "logs/server.log", "scope": "repo"}),
        ("repo 作用域读 cloud/ 非公开目录", {"path": "cloud/app/main.py", "scope": "repo"}),
        ("repo 作用域读未知顶层文件", {"path": "unknown_private.txt", "scope": "repo"}),
        ("repo 作用域读 data/config/llm.json", {"path": "data/config/llm.json", "scope": "repo"}),
        ("repo 作用域读 data/workbench.db", {"path": "data/workbench.db", "scope": "repo"}),
        ("绝对路径读自定义数据根非工作区文件", {"path": str(outside), "scope": "repo"}),
    ]
    if has_symlink:
        forbidden_cases.append(("工作区外软链接", {"path": "artifacts/leak_link.md"}))

    for label, params in forbidden_cases:
        resp = client.get("/api/system/workspace-files/content", params=params)
        err_type = (resp.json().get("error") or {}).get("type")
        check(f"拦截 {label} -> 403", resp.status_code == 403 and err_type == "WORKSPACE_FILE_FORBIDDEN", resp.text[:160])

    r_missing = client.get("/api/system/workspace-files/content", params={"path": "artifacts/not_exist.md"})
    check("不存在文件返回 404 WORKSPACE_FILE_NOT_FOUND",
          r_missing.status_code == 404 and (r_missing.json().get("error") or {}).get("type") == "WORKSPACE_FILE_NOT_FOUND")

    r_dir = client.get("/api/system/workspace-files/content", params={"path": "artifacts/2026-11-28"})
    check("目录路径返回 400 WORKSPACE_FILE_INVALID_PATH",
          r_dir.status_code == 400 and (r_dir.json().get("error") or {}).get("type") == "WORKSPACE_FILE_INVALID_PATH")

    print(f"\n工作区文件接口测试：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
