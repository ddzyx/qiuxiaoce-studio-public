"""P5 可用性批次回归：全文检索 / 运行自检 / 事件提醒 / 工坊资产 / 云同步自动化。

前置：singleton.py 已在 8620 运行（uvicorn --reload 会自动加载最新代码）。

用法：
    cd studio/server
    ../.venv/bin/python tests/test_p5_usability.py

测试会在本机领域库与 data/user-assets/（用户自建 Skill / 角色）里造临时数据并自行清理；
不触碰生产数据源，不发任何外网请求（云同步用例只验证前置校验与本地计算）。
engine-assets/ 是运行时只读的内置资产目录，本套件只做「无残留改动」校验，不往里写。
"""
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

# 基址与数据/资产路径均可覆盖：未显式提供 QXC_TEST_BASE_URL 时自动在隔离临时目录
# 上拉起一个进程内回环 uvicorn，绝不触碰 8620 正在运行的服务或真实 data/。
SERVER_DIR = Path(__file__).resolve().parents[1]
ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_EXPLICIT_BASE = (os.environ.get("QXC_TEST_BASE_URL") or "").strip()
_AUTO_TMP: Path | None = None
if _EXPLICIT_BASE:
    BASE = _EXPLICIT_BASE
    _DATA = Path(os.environ["QXC_DATA_DIR"]) if os.environ.get("QXC_DATA_DIR") else ROOT / "data"
else:
    _AUTO_TMP = Path(os.environ["QXC_DATA_DIR"]) if os.environ.get("QXC_DATA_DIR") else Path(
        tempfile.mkdtemp(prefix="qxc-p5-usability-")
    )
    from _iso import isolate, isolate_assets

    isolate(_AUTO_TMP)
    isolate_assets(_AUTO_TMP)
    _DATA = _AUTO_TMP
    BASE = ""

DOMAIN_DB = _DATA / "workbench.db"
# 用户自建资产落数据根（2026-10-27 起；旧落点 engine-assets/skills 已不再写入）
USER_ASSETS_DIR = _DATA / "user-assets"
SKILLS_DIR = Path(os.environ.get("QXC_TEST_USER_SKILLS_DIR") or (USER_ASSETS_DIR / "skills"))
AGENTS_DIR = Path(os.environ.get("QXC_TEST_USER_AGENTS_DIR") or (USER_ASSETS_DIR / "agents"))

passed = failed = 0
STAMP = str(int(time.time()))[-6:]


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一条断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def test_search() -> None:
    """跨会话全文检索：消息与成果正文、片段、转义、软删过滤。"""
    print("== 1. 跨会话全文检索 ==")
    token = f"探针{STAMP}关键词"
    r = httpx.post(f"{BASE}/api/sessions", json={"title": f"检索用例{STAMP}"}, timeout=10)
    check("建会话 201", r.status_code == 201, r.text)
    sid = r.json()["data"]["id"]
    now = int(time.time())
    conn = sqlite3.connect(str(DOMAIN_DB))
    conn.execute(
        "INSERT INTO wb_messages (session_id, role, content, events_json, created_at) VALUES (?,?,?,?,?)",
        (sid, "user", f"请分析 {token} 的防守数据，压制率 100%", "[]", now),
    )
    conn.execute(
        "INSERT INTO wb_reports (session_id, title, content_md, created_at) VALUES (?,?,?,?)",
        (sid, f"成果{STAMP}", f"结论：{token} 的结论写在成果正文里。", now),
    )
    conn.commit()
    conn.close()

    r = httpx.get(f"{BASE}/api/sessions/search", params={"q": token}, timeout=10)
    check("检索 200", r.status_code == 200, r.text)
    data = r.json()["data"]
    check("命中该会话", any(h["session_id"] == sid for h in data), json.dumps(data, ensure_ascii=False)[:200])
    target = next((h for h in data if h["session_id"] == sid), None)
    kinds = {f["kind"].split(":")[0] for f in (target or {}).get("hits", [])}
    check("消息与成果都可命中", kinds == {"message", "report"}, str(kinds))
    check("片段含关键词", target and all(token in f["snippet"] for f in target["hits"]), str(target))

    r = httpx.get(f"{BASE}/api/sessions/search", params={"q": "100%"}, timeout=10)
    check("百分号被转义（能命中字面 100%）", any(h["session_id"] == sid for h in r.json()["data"]))
    r = httpx.get(f"{BASE}/api/sessions/search", params={"q": "探针_试"}, timeout=10)
    check("下划线不通配", not any(h["session_id"] == sid for h in r.json()["data"]))
    r = httpx.get(f"{BASE}/api/sessions/search", params={"q": ""}, timeout=10)
    check("空关键词返回空", r.status_code == 200 and r.json()["data"] == [])
    r = httpx.get(f"{BASE}/api/sessions/search", params={"q": token, "limit": 0}, timeout=10)
    check("limit 越界被拒", r.status_code == 422, str(r.status_code))

    httpx.delete(f"{BASE}/api/sessions/{sid}", timeout=10)
    r = httpx.get(f"{BASE}/api/sessions/search", params={"q": token}, timeout=10)
    check("软删会话不再命中", not any(h["session_id"] == sid for h in r.json()["data"]))


def test_checks_and_notices() -> None:
    """运行自检与事件提醒（统一外壳：业务数据在 body["data"]）。"""
    print("== 2. 运行自检 ==")
    r = httpx.get(f"{BASE}/api/system/checks", timeout=15)
    check("quick 自检 200", r.status_code == 200, r.text)
    body = r.json()
    check("外壳字段齐全且 ai_note 非空",
          {"code", "msg", "data", "ai_note", "request_id"} <= set(body) and len(body["ai_note"]) > 40, r.text[:200])
    data = body["data"]
    keys = [i["key"] for i in data["items"]]
    check("含六项本地检查（含凭据配置与数据源）", keys == ["db", "credentials", "engine_config", "settle", "sync", "datasources"], str(keys))
    check("汇总级别合法", data["level"] in ("ok", "warn", "error"), data["level"])
    check("issues 与 warn/error 一致", len(data["issues"]) == len([i for i in data["items"] if i["level"] in ("warn", "error")]))
    check("每项都有用户可读的 title/detail", all(i.get("title") and i.get("detail") for i in data["items"]))

    r = httpx.get(f"{BASE}/api/system/checks", params={"depth": "deep"}, timeout=30)
    check("deep 自检 200", r.status_code == 200, r.text)
    deep = {i["key"]: i for i in r.json()["data"]["items"]}
    check("deep 含数据服务探活", "mcp" in deep, str(list(deep)))
    check("数据服务探活有结论", deep.get("mcp", {}).get("level") in ("ok", "warn"), str(deep.get("mcp")))
    r = httpx.get(f"{BASE}/api/system/checks", params={"depth": "wrong"}, timeout=10)
    check("非法 depth 被拒", r.status_code == 422)
    check("非法 depth 错误码为 VALIDATION_FAILED", r.json()["error"]["type"] == "VALIDATION_FAILED", r.text[:200])

    print("== 3. 事件提醒 ==")
    r = httpx.get(f"{BASE}/api/system/notices", timeout=10)
    check("提醒 200", r.status_code == 200, r.text)
    n = r.json()["data"]
    check("结构与未读数一致", n["unread"] == len(n["items"]))
    for kind in ("settle", "sync"):
        rr = httpx.post(f"{BASE}/api/system/notices/{kind}/seen", timeout=10)
        check(f"标记 {kind} 已读 200", rr.status_code == 200, rr.text)
        check(f"标记后 {kind} 未读清零", not any(i["kind"] == kind for i in rr.json()["data"]["items"]))
    rr = httpx.post(f"{BASE}/api/system/notices/nonexistent/seen", timeout=10)
    check("未知提醒类型 404", rr.status_code == 404, str(rr.status_code))
    check("未知提醒类型错误码", rr.json()["error"]["type"] == "SYSTEM_NOTICE_KIND_UNKNOWN", rr.text[:200])


def test_workshop_assets() -> None:
    """工坊 Skill / 自定义 Agent 资产：增删改查 + 内置保护 + 开源仓安全。"""
    print("== 4. 工坊 Skill 资产 ==")

    def _assets_porcelain() -> str:
        return subprocess.run(
            ["git", "status", "--porcelain", "engine-assets"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=20,
        ).stdout

    # 基线：开发期工作树本就可能有未提交改动，残留判定必须与测试前基线比对，
    # 而不是要求整棵 engine-assets 绝对干净（否则在带改动的树上必然误报）。
    before_assets = _assets_porcelain()
    key = f"zz-probe-skill-{STAMP}"
    body = {
        "key": key, "name": "探针Skill", "description": "回归测试用",
        "when_to_use": "仅测试", "body": "第一步：核对数据源。",
    }
    r = httpx.post(f"{BASE}/api/workshop/skills", json=body, timeout=10)
    check("新建 Skill 201", r.status_code == 201, r.text)
    created = r.json()["data"]
    check("返回自建标记与显示名", created["user"] is True and created["name"] == "探针Skill", str(created))
    target = SKILLS_DIR / key
    md = (target / "SKILL.md").read_text(encoding="utf-8")
    check("frontmatter name = 目录名（引擎硬要求）", f"\nname: {key}\n" in md.split("---")[1], md[:120])
    check("frontmatter 合法 kebab", __import__("re").match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", key) is not None)
    check("写入私有标记", (target / ".qxc-user").exists())
    check("写入本地 gitignore(*) ", (target / ".gitignore").read_text(encoding="utf-8").rstrip().endswith("*"))
    check("出现在列表且可编辑", any(s["key"] == key and s["editable"] for s in httpx.get(f"{BASE}/api/workshop/skills", timeout=10).json()["data"]))

    r = httpx.get(f"{BASE}/api/workshop/skills/{key}", timeout=10)
    check("详情回填正文", r.status_code == 200 and r.json()["data"]["body"].startswith("第一步"), r.text)
    r = httpx.put(
        f"{BASE}/api/workshop/skills/{key}",
        json={**body, "name": "探针Skill改", "body": "改后的正文"},
        timeout=10,
    )
    check("编辑 200 且生效", r.status_code == 200 and r.json()["data"]["name"] == "探针Skill改", r.text)

    r = httpx.put(
        f"{BASE}/api/workshop/skills/football-judgment",
        json={"key": "football-judgment", "name": "改内置", "description": "x", "body": "y"},
        timeout=10,
    )
    check("内置 Skill 拒绝编辑 409 WORKSHOP_BUILTIN_READONLY", r.status_code == 409 and r.json()["error"]["type"] == "WORKSHOP_BUILTIN_READONLY", r.text)
    r = httpx.delete(f"{BASE}/api/workshop/skills/football-judgment", timeout=10)
    check("内置 Skill 拒绝删除 409", r.status_code == 409 and r.json()["error"]["type"] == "WORKSHOP_BUILTIN_READONLY", r.text)
    r = httpx.post(f"{BASE}/api/workshop/skills", json={**body, "key": "../evil"}, timeout=10)
    check("路径穿越被拒 400", r.status_code == 400 and r.json()["error"]["type"] == "WORKSHOP_NAME_INVALID", r.text[:200])
    r = httpx.post(f"{BASE}/api/workshop/skills", json={**body, "key": "Bad_Name"}, timeout=10)
    check("非法 kebab 被拒 400", r.status_code == 400 and r.json()["error"]["type"] == "WORKSHOP_NAME_INVALID", r.text[:200])
    r = httpx.post(f"{BASE}/api/workshop/skills", json={**body, "key": "user-agents"}, timeout=10)
    check("保留目录被拒 409", r.status_code == 409 and r.json()["error"]["type"] == "WORKSHOP_RESERVED_ASSET", r.text)

    # 内置资产只读：自建 Skill 只写数据根，engine-assets 一个文件都不新增（也不再依赖 .gitignore）
    out = subprocess.run(
        ["git", "status", "--porcelain", "engine-assets/skills"],
        cwd=str(ROOT), capture_output=True, text=True, timeout=20,
    ).stdout
    check("自建 Skill 未写进 engine-assets（内置只读）", key not in out and not (ROOT / "engine-assets" / "skills" / key).exists(),
          out.strip()[:200])
    check("自建 Skill 落在数据根 user-assets/skills", (SKILLS_DIR / key).is_dir(), str(SKILLS_DIR / key))

    print("== 5. 工坊自定义 Agent ==")
    akey = f"zz-probe-role-{STAMP}"
    r = httpx.post(
        f"{BASE}/api/workshop/agents",
        json={"key": akey, "name": "探针角色", "body": "你负责挑刺，逐条找反例。"},
        timeout=10,
    )
    check("新建角色 201", r.status_code == 201, r.text)
    host_md = (SKILLS_DIR / "user-agents" / "SKILL.md").read_text(encoding="utf-8")
    check("宿主 SKILL.md 刷新出角色索引", f"agent-roles/user-agents/{akey}.md" in host_md and "探针角色" in host_md)
    check("宿主 SKILL.md 名合规", "\nname: user-agents\n" in host_md.split("---")[1], host_md[:100])
    agents = httpx.get(f"{BASE}/api/workshop/agents", timeout=10).json()["data"]
    check("角色清单含自建且可编辑", any(a["key"] == f"user-agents/{akey}" and a["editable"] for a in agents))
    check("内置编排者不可编辑", next(a for a in agents if a["key"] == "orchestrator")["editable"] is False)
    check("内置角色档案不可编辑", all(not a["editable"] for a in agents if a["key"].startswith("football-")))

    r = httpx.put(f"{BASE}/api/workshop/agents/{akey}", json={"key": akey, "name": "探针角色改", "body": "新分工"}, timeout=10)
    check("角色编辑生效", r.status_code == 200 and r.json()["data"]["name"] == "探针角色改", r.text)
    r = httpx.delete(f"{BASE}/api/workshop/agents/{akey}", timeout=10)
    check("角色删除 200（data 为 null）", r.status_code == 200 and r.json()["data"] is None, r.text)
    host_md = (SKILLS_DIR / "user-agents" / "SKILL.md").read_text(encoding="utf-8")
    check("删除后索引同步清理", f"agent-roles/user-agents/{akey}.md" not in host_md and akey not in host_md)
    check("角色档案落在数据根 user-assets/agents", not (AGENTS_DIR / f"{akey}.md").exists())
    check("宿主 Skill 保留", (SKILLS_DIR / "user-agents" / "SKILL.md").exists())

    # 清理探针 Skill
    r = httpx.delete(f"{BASE}/api/workshop/skills/{key}", timeout=10)
    check("Skill 删除 200（data 为 null）", r.status_code == 200 and r.json()["data"] is None, r.text)
    check("目录已移除", not target.exists())
    out = _assets_porcelain()
    new_lines = [l for l in out.splitlines() if l not in before_assets.splitlines()]
    check("清理后 engine-assets 无残留改动", out == before_assets, f"本次新增差异: {new_lines}"[:200])


def test_sync_automation() -> None:
    """云同步自动化：间隔设置、状态字段、未登录时的前置拒绝、预览需登录。"""
    print("== 6. 云同步自动化 ==")
    r = httpx.get(f"{BASE}/api/sync/status", timeout=10)
    check("状态 200", r.status_code == 200, r.text)
    st = r.json()["data"]
    check("状态含自动上传字段", "auto_interval_minutes" in st and "auto_interval_choices" in st, str(list(st)))
    check("状态含失败时间字段", "last_error_at" in st, str(list(st)))
    check("默认自动上传关闭", st["auto_interval_minutes"] == 0, str(st["auto_interval_minutes"]))

    r = httpx.get(f"{BASE}/api/sync/auto", timeout=10)
    check("自动上传状态 200", r.status_code == 200, r.text)
    check("状态含 eligible/next_run_at", {"eligible", "next_run_at", "interval_minutes"} <= set(r.json()["data"]))

    r = httpx.put(f"{BASE}/api/sync/auto", json={"interval_minutes": 999}, timeout=10)
    check("非法间隔被拒 422 SYNC_AUTO_INTERVAL_INVALID", r.status_code == 422 and r.json()["error"]["type"] == "SYNC_AUTO_INTERVAL_INVALID", r.text)
    r = httpx.put(f"{BASE}/api/sync/auto", json={"interval_minutes": 60}, timeout=10)
    check("设置 60 分钟 200", r.status_code == 200 and r.json()["data"]["interval_minutes"] == 60, r.text)
    check("状态已反映 60", httpx.get(f"{BASE}/api/sync/status", timeout=10).json()["data"]["auto_interval_minutes"] == 60)
    r = httpx.put(f"{BASE}/api/sync/auto", json={"interval_minutes": 0}, timeout=10)
    check("恢复关闭 200", r.status_code == 200 and r.json()["data"]["enabled"] is False, r.text)

    # 「未满足条件时如实跳过」需要"条件不满足"这个前置：本机可能已登录且开着同步，
    # 那样会真的上传（行为正确但断言不适用）。故临时关掉同步开关造出前置，测完还原。
    prev = httpx.get(f"{BASE}/api/settings/privacy", timeout=10).json()["data"].get("sync_enabled")
    if prev:
        httpx.put(f"{BASE}/api/settings/privacy", json={"sync_enabled": False}, timeout=10)
    try:
        r = httpx.post(f"{BASE}/api/sync/auto/run", timeout=20)
        check("立即跑一次自动上传 200", r.status_code == 200, r.text)
        body = r.json()["data"]
        check("未满足条件时如实跳过（不静默）", body["ok"] is True and body["skipped"], json.dumps(body, ensure_ascii=False))

        r = httpx.post(f"{BASE}/api/sync/preview", timeout=20)
        check("关闭同步时预览被拒且有错误码与处置",
              r.status_code in (401, 409) and r.json()["error"]["type"] in ("SYNC_CLOUD_DISABLED", "SYNC_AUTH_REQUIRED")
              and len(r.json()["error"]["fix"]) > 4, r.text)
    finally:
        if prev:
            httpx.put(f"{BASE}/api/settings/privacy", json={"sync_enabled": True}, timeout=10)


def _start_isolated_server() -> tuple[object, threading.Thread, str]:
    """在空闲回环端口启动隔离后端（仅当未传 QXC_TEST_BASE_URL 时使用）。"""
    import uvicorn

    from app.db import init_db
    import app.main as app_main

    init_db()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    srv = uvicorn.Server(uvicorn.Config(app_main.app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            r = httpx.get(f"{url}/api/system/mode", timeout=1.0)
            if r.status_code == 200:
                return srv, th, url
        except Exception:  # noqa: BLE001
            time.sleep(0.1)
    raise RuntimeError(f"隔离测试服务启动超时：{url}")


def main() -> None:
    """执行全部用例。"""
    global BASE
    srv = None
    th = None
    if not _EXPLICIT_BASE:
        srv, th, BASE = _start_isolated_server()
    try:
        test_search()
        test_checks_and_notices()
        test_workshop_assets()
        test_sync_automation()
    finally:
        if srv is not None:
            srv.should_exit = True
            if th is not None:
                th.join(timeout=5)
        if _AUTO_TMP is not None and not os.environ.get("QXC_DATA_DIR"):
            shutil.rmtree(_AUTO_TMP, ignore_errors=True)
    print(f"\n结果：通过 {passed} / 失败 {failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
