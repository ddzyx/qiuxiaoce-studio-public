"""离线 .qxcbackup、商店合流、4 任务调度中心与系统指标/文档抽屉回归测试。

纯本地隔离测试（QXC_DATA_DIR / QXC_ASSETS_DIR 全部指向临时目录）：
- 不修改真实 data/、engine-assets/、server/.env；
- 校验删除旧模块与依赖瘦身；
- 校验 .qxcbackup 导出/凭据拦截/预览/损坏拒绝/原子回滚恢复/滚动保留；
- 校验 /api/plugins/store/* 合流接口；
- 校验 4 任务调度中心（含错单 LLM 日预算熔断）、/api/review/backtest、/calibration*；
- 校验 /api/system/metrics 与 /api/system/docs*。

运行方式：
    cd server && .venv/bin/python tests/test_backup_and_scheduler.py
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import sys
import tempfile
import zipfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


TMP = Path(tempfile.mkdtemp(prefix="qxc-backup-sched-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

from fastapi.testclient import TestClient  # noqa: E402

import app.config as cfg  # noqa: E402
import app.main as app_main  # noqa: E402
from app.services import (  # noqa: E402
    backup_service,
    calibration_service,
    endpoints,
    mcp_client,
    scheduler_service,
    settings_service,
    store_service,
    workshop_service,
)
from app.services.builtin_prompts import seed_builtin_prompts  # noqa: E402

seed_builtin_prompts()
store_service.STUDIO_ROOT = TMP / "studio-root"
_saved_endpoints_get = endpoints.get
_saved_endpoints_table = endpoints.table
endpoints.get = lambda kind: "http://127.0.0.1:9"
endpoints.table = lambda: {k: ["http://127.0.0.1:9"] for k in endpoints.KINDS}

client = TestClient(app_main.app, base_url="http://127.0.0.1:8620")


def _ok(resp, status: int = 200) -> tuple[bool, dict]:
    body = resp.json()
    good = (
        resp.status_code == status
        and body.get("code") == status
        and bool(body.get("request_id"))
        and len(body.get("ai_note") or "") >= 20
        and "error" not in body
    )
    return good, body


def _err(resp, status: int, err_type: str) -> tuple[bool, dict]:
    body = resp.json()
    err = body.get("error") or {}
    good = (
        resp.status_code == status
        and body.get("code") == status
        and body.get("data") is None
        and err.get("type") == err_type
        and bool(err.get("fix"))
    )
    return good, body


def test_pruned_legacy() -> None:
    print("== 1. 拆除旧模块与依赖瘦身 ==")
    req_txt = (SERVER_DIR / "requirements.txt").read_text(encoding="utf-8")
    for pkg in ("beautifulsoup4", "nh3", "pymysql"):
        check(f"requirements.txt 已移除 {pkg}", pkg not in req_txt)
    check("config.py 已移除 SHOWCASE", not hasattr(cfg, "SHOWCASE"))
    check("config.py 已移除 SERVER_MODE", not hasattr(cfg, "SERVER_MODE"))
    check("main.py 已移除 tauri.localhost", "tauri.localhost" not in (SERVER_DIR / "app" / "main.py").read_text(encoding="utf-8"))

    for dead_path in ("/api/pair/status", "/api/remote/status", "/api/today", "/api/help/docs", "/api/store/browse"):
        r = client.get(dead_path)
        good, _ = _err(r, 404, "API_NOT_FOUND")
        check(f"旧端点 {dead_path} 返回 404 API_NOT_FOUND", good, r.text[:160])


def test_store_merged() -> None:
    print("== 2. /api/plugins/store/* 商店合流 ==")
    r = client.get("/api/plugins/store/installed")
    good, body = _ok(r)
    check("GET /api/plugins/store/installed → 200", good and isinstance(body.get("data"), list), r.text[:160])

    r = client.get("/api/plugins/store/source")
    good, body = _ok(r)
    check("GET /api/plugins/store/source → 200", good and "base" in (body.get("data") or {}), r.text[:160])

    r = client.get("/api/plugins/store/browse")
    good, _ = _err(r, 502, "UPSTREAM_UNAVAILABLE")
    check("离线 GET /api/plugins/store/browse → 502 UPSTREAM_UNAVAILABLE", good, r.text[:160])

    r = client.get("/api/plugins/store/mine")
    good, _ = _err(r, 401, "STORE_LOGIN_REQUIRED")
    check("未登录 GET /api/plugins/store/mine → 401 STORE_LOGIN_REQUIRED", good, r.text[:160])

    pkg_dir = TMP / "sample-plugin"
    (pkg_dir / "skills" / "probe-skill").mkdir(parents=True, exist_ok=True)
    (pkg_dir / "qxc-plugin.json").write_text(json.dumps({
        "manifest_version": 2,
        "id": "probe-store-merge",
        "name": "商店合流探针",
        "version": "1.0.0",
        "description": "测试商店并入 plugins 路由",
        "author": {"name": "tester"},
        "license": {"type": "free", "spdx": "MIT"},
        "components": {"skills": ["skills/probe-skill"]},
    }, ensure_ascii=False), encoding="utf-8")
    (pkg_dir / "skills" / "probe-skill" / "SKILL.md").write_text(
        "---\nname: probe-skill\ndescription: probe\n---\n\n正文\n", encoding="utf-8"
    )
    r = client.post("/api/plugins/store/pack", json={"path": str(pkg_dir)})
    good, body = _ok(r)
    check("POST /api/plugins/store/pack → 200", good and (body.get("data") or {}).get("filename") == "probe-store-merge-1.0.0.zip", r.text[:200])

    zip_path = Path(body["data"]["file"])
    r = client.post("/api/plugins/store/install/local", files={"file": ("probe.zip", zip_path.read_bytes(), "application/zip")})
    good, body = _ok(r, 201)
    check("POST /api/plugins/store/install/local → 201", good and (body.get("data") or {}).get("id") == "probe-store-merge", r.text[:200])

    r = client.put("/api/plugins/store/enabled", json={"id": "probe-store-merge", "enabled": False})
    good, body = _ok(r)
    check("PUT /api/plugins/store/enabled → 200", good and body["data"]["enabled"] is False, r.text[:160])

    r = client.post("/api/plugins/store/uninstall", json={"id": "probe-store-merge"})
    good, _ = _ok(r)
    check("POST /api/plugins/store/uninstall → 200", good, r.text[:160])


def test_backup_flow() -> None:
    print("== 3. 免登录 .qxcbackup 导出 / 校验 / 凭据拦截 / 原子恢复 ==")
    # 写入真实隔离凭据（绝不允许被导出）
    import qxc_credentials

    fake_secret = "tok_" + secrets.token_urlsafe(18)
    qxc_credentials.write_credentials({"QXC_LLM_API_KEY": fake_secret})
    env_secret_file = TMP / "config" / ".env"

    # 造业务数据：会话 + 记忆 + 自建 Prompt
    from app.services.session_service import SessionService

    sess = SessionService.create(title="离线备份测试会话", model_main="mock-model")
    mem_file = settings_service.MEMORY_DIR / "notes.md"
    mem_file.parent.mkdir(parents=True, exist_ok=True)
    mem_file.write_text("# 备份记忆\n核心内容", encoding="utf-8")
    p_clean = workshop_service.create_prompt("备份正常指令", "正常分析提示词")

    # 含高置信凭据时导出必须整包拒绝
    fake_sk = "sk-" + "ab12" * 7
    p_secret = workshop_service.create_prompt("含密钥测试", f"请使用 {fake_sk}")
    r = client.get("/api/sync/backup/export")
    good, _ = _err(r, 422, "SYNC_BACKUP_HAS_SECRET")
    check("正文含疑似凭据时导出被拦截 → 422 SYNC_BACKUP_HAS_SECRET", good, r.text[:200])
    workshop_service.delete_prompt(p_secret["id"])

    # 正常导出 .qxcbackup
    r = client.get("/api/sync/backup/export")
    check("GET /api/sync/backup/export → 200 二进制 ZIP", r.status_code == 200 and len(r.content) > 100)
    backup_bytes = r.content
    with zipfile.ZipFile(io.BytesIO(backup_bytes), "r") as zf:
        names = set(zf.namelist())
        check("归档含 manifest.json 与 workbench.db", "manifest.json" in names and "workbench.db" in names, str(names))
        check("归档绝不含 .env/credentials.env/auth", not any(".env" in n or "credentials" in n or n.startswith("auth/") for n in names), str(names))
        check("归档含记忆文件", "workspace/memory/notes.md" in names, str(names))

    # 只读预览 inspect
    r = client.post("/api/sync/backup/inspect", files={"file": ("test.qxcbackup", backup_bytes, "application/zip")})
    good, body = _ok(r)
    check("POST /api/sync/backup/inspect → 200 且 valid=true",
          good and (body.get("data") or {}).get("valid") is True and body["data"]["counts"]["sessions"] >= 1,
          r.text[:200])

    # 安全校验：zip-slip 路径穿越拒绝
    slip_buf = io.BytesIO()
    with zipfile.ZipFile(slip_buf, "w") as zf:
        zf.writestr("../../evil.txt", "oops")
    r = client.post("/api/sync/backup/inspect", files={"file": ("slip.qxcbackup", slip_buf.getvalue(), "application/zip")})
    good, _ = _err(r, 422, "SYNC_BACKUP_UNSAFE")
    check("zip-slip 路径穿越 → 422 SYNC_BACKUP_UNSAFE", good, r.text[:160])

    # 安全校验：损坏的数据库文件拒绝且不破坏现有库
    bad_db_buf = io.BytesIO()
    bad_db_bytes = b"not a sqlite database"
    manifest = {
        "format": "qxcbackup",
        "version": 1,
        "created_at": 1700000000,
        "device_id": "d1",
        "counts": {},
        "files": [{"path": "workbench.db", "size": len(bad_db_bytes), "sha256": hashlib.sha256(bad_db_bytes).hexdigest()}],
    }
    with zipfile.ZipFile(bad_db_buf, "w") as zf:
        zf.writestr("workbench.db", bad_db_bytes)
        zf.writestr("manifest.json", json.dumps(manifest))
    r = client.post("/api/sync/backup/restore", files={"file": ("bad.qxcbackup", bad_db_buf.getvalue(), "application/zip")})
    good, _ = _err(r, 422, "SYNC_BACKUP_INVALID")
    check("损坏 SQLite 恢复被拒 → 422 SYNC_BACKUP_INVALID", good, r.text[:200])
    check("失败恢复未破坏原会话", SessionService.get(sess.id) is not None)

    # 破坏本地数据后恢复
    mem_file.unlink()
    workshop_service.delete_prompt(p_clean["id"])
    SessionService.delete(sess.id)
    check("恢复前原记忆已删除", not mem_file.exists())

    r = client.post("/api/sync/backup/restore", files={"file": ("ok.qxcbackup", backup_bytes, "application/zip")})
    good, body = _ok(r)
    check("POST /api/sync/backup/restore → 200", good and (body.get("data") or {}).get("ok") is True, r.text[:200])
    check("恢复后记忆文件还原", mem_file.is_file() and "核心内容" in mem_file.read_text(encoding="utf-8"))
    check("恢复后会话还原", SessionService.get(sess.id) is not None)
    check("恢复后本机凭据文件未被覆盖", fake_secret in env_secret_file.read_text(encoding="utf-8"))

    # 滚动本地备份保留数量
    for _ in range(3):
        backup_service.create_rolling_backup(keep=2)
    r = client.get("/api/sync/backup/local-list")
    good, body = _ok(r)
    items = (body.get("data") or {}).get("items") or []
    check("滚动备份只保留最新 2 份且 local-list 可见", good and len(items) == 2, str(items))


def test_scheduler_and_calibration() -> None:
    print("== 4. 轻量调度中心（5任务）与回测/校准接口 ==")
    r = client.get("/api/system/scheduler")
    good, body = _ok(r)
    jobs = {j["job_name"]: j for j in (body.get("data") or {}).get("jobs", [])}
    check("调度中心含 5 个任务", set(jobs) == {"auto_settle", "auto_backtest", "auto_backup", "miss_reflection", "cloud_prefetch"}, str(jobs.keys()))
    check("默认开 auto_settle + auto_backtest（0 Token）",
          jobs["auto_settle"]["enabled"] is True and jobs["auto_backtest"]["enabled"] is True and jobs["auto_backtest"]["zero_token"] is True)
    check("默认关 auto_backup + miss_reflection + cloud_prefetch",
          jobs["auto_backup"]["enabled"] is False and jobs["miss_reflection"]["enabled"] is False
          and jobs["cloud_prefetch"]["enabled"] is False and jobs["miss_reflection"]["daily_budget"] == 3)

    # 更新任务参数 & 校验
    r = client.put("/api/system/scheduler/auto_backup", json={"enabled": True, "interval_minutes": 120})
    good, body = _ok(r)
    check("PUT /api/system/scheduler/auto_backup → 200", good and body["data"]["interval_minutes"] == 120, r.text[:160])

    r = client.put("/api/system/scheduler/unknown_job", json={"enabled": True})
    good, _ = _err(r, 404, "SCHEDULER_JOB_NOT_FOUND")
    check("未知任务 → 404 SCHEDULER_JOB_NOT_FOUND", good, r.text[:160])

    r = client.put("/api/system/scheduler/auto_backup", json={"interval_minutes": 99999})
    good, _ = _err(r, 422, "SCHEDULER_INTERVAL_INVALID")
    check("非法间隔 → 422 SCHEDULER_INTERVAL_INVALID", good, r.text[:160])

    # 在 judgments.db 写入 1 条命中 + 1 条未命中（已结算）用于回测与错单提炼
    from judgments import store as judgment_store

    jconn = judgment_store.get_db()
    with jconn:
        jconn.execute(
            "INSERT INTO judgments (fixture_id, match_label, league_id, kickoff_ts, direction, confidence,"
            " note, method_name, snapshot_complete, status, outcome, result_score)"
            " VALUES ('demo:1', '甲队 vs 乙队', 'demo:10', 1700000000, 'home_win', 'high',"
            " '主队主场强势', 'report:prematch', 1, 'active', 'hit', '2-0')"
        )
        jconn.execute(
            "INSERT INTO judgments (fixture_id, match_label, league_id, kickoff_ts, direction, confidence,"
            " note, method_name, snapshot_complete, status, outcome, result_score)"
            " VALUES ('demo:2', '丙队 vs 丁队', 'demo:10', 1700000100, 'away_win', 'low',"
            " '客队反击强但忽略红牌风险', 'report:prematch', 1, 'active', 'miss', '1-1')"
        )
    jconn.close()

    # 手动运行 0 Token 回测
    r = client.post("/api/system/scheduler/auto_backtest/run")
    good, body = _ok(r)
    check("手动触发 auto_backtest → 200 且记录 2 条样本",
          good and body["data"]["ok"] is True and body["data"]["affected_count"] == 2, r.text[:200])

    # 手动运行 auto_settle（mock mcp_client）
    saved_call = mcp_client.call_tool

    async def _fake_settle(name: str, args: dict):
        return {"data": {"settled": 1, "detail": []}, "source": "demo", "coverage": {"status": "full"}, "ai_note": "ok"}

    mcp_client.call_tool = _fake_settle
    r = client.post("/api/system/scheduler/auto_settle/run")
    mcp_client.call_tool = saved_call
    good, body = _ok(r)
    check("手动触发 auto_settle → 200 且结算 1 条",
          good and body["data"]["ok"] is True and body["data"]["affected_count"] == 1, r.text[:200])

    # 手动运行 miss_reflection（mock DirectLLM.complete）并验证日预算上限
    import qxc_credentials
    from app.engine import direct_llm

    qxc_credentials.write_credentials({"QXC_LLM_API_KEY": "sk-test-" + secrets.token_hex(12)})
    os.environ["QXC_LLM_BASE_URL"] = "https://example.invalid/v1"
    os.environ["QXC_LLM_MODEL_MAIN"] = "mock-model"
    saved_complete = direct_llm.DirectLLM.complete

    async def _fake_complete(self, messages, *, max_tokens=300, web_search=False):
        return "1. 注意核实客场轮换与纪律风险；\n2. 低把握度场次降低权重。"

    direct_llm.DirectLLM.complete = _fake_complete
    try:
        r = client.post("/api/system/scheduler/miss_reflection/run")
        good, body = _ok(r)
        check("手动触发 miss_reflection → 200 并生成待确认建议卡",
              good and body["data"]["ok"] is True and body["data"]["affected_count"] == 1, r.text[:240])

        # 验证日预算达到上限时不再调用 LLM
        settings_service.set_internal_settings({scheduler_service.KEY_MISS_BUDGET_USED: scheduler_service.DAILY_MISS_LLM_BUDGET})
        r = client.post("/api/system/scheduler/miss_reflection/run")
        good, body = _ok(r)
        check("错单提炼达日预算上限时安全跳过",
              good and "已用尽" in (body["data"].get("summary") or "") and body["data"]["affected_count"] == 0,
              r.text[:200])
    finally:
        direct_llm.DirectLLM.complete = saved_complete
        os.environ.pop("QXC_LLM_BASE_URL", None)
        os.environ.pop("QXC_LLM_MODEL_MAIN", None)

    # /api/review/backtest & /api/review/calibration*
    r = client.get("/api/review/backtest", params={"refresh": 1})
    good, body = _ok(r)
    check("GET /api/review/backtest?refresh=1 → 200",
          good and body["data"]["total_settled"] == 2 and body["data"]["overall_hit_rate"] == 0.5, r.text[:200])

    r = client.get("/api/review/calibration")
    good, body = _ok(r)
    suggestions = (body.get("data") or {}).get("suggestions") or []
    check("GET /api/review/calibration 看到调度生成的建议卡", good and len(suggestions) >= 1, r.text[:200])

    card_id = suggestions[0]["id"]
    r = client.post(f"/api/review/calibration/suggestions/{card_id}/apply")
    good, body = _ok(r)
    check("POST /api/review/calibration/suggestions/{id}/apply → 200 且变为 active",
          good and body["data"]["status"] == "active", r.text[:200])

    pending2 = calibration_service.record_pending_suggestion("待忽略建议", "测试忽略")
    r = client.post(f"/api/review/calibration/suggestions/{pending2['id']}/dismiss")
    good, body = _ok(r)
    check("POST /api/review/calibration/suggestions/{id}/dismiss → 200",
          good and body["data"]["status"] == "dismissed", r.text[:200])

    r = client.put("/api/review/calibration", json={"auto_generate": True})
    good, body = _ok(r)
    check("PUT /api/review/calibration auto_generate=true → 200",
          good and body["data"]["status"] == "active", r.text[:200])


def test_metrics_and_docs() -> None:
    print("== 5. /api/system/metrics 与 /api/system/docs* ==")
    r = client.get("/api/system/metrics")
    good, body = _ok(r)
    d = body.get("data") or {}
    check("GET /api/system/metrics → 200 且含契约字段",
          good and d.get("accuracy") == "50.0%" and d.get("pending_count") == 0 and "provider_label" in d,
          r.text[:200])

    r = client.get("/api/system/docs")
    good, body = _ok(r)
    items = (body.get("data") or {}).get("items") or []
    slugs = {i["slug"] for i in items}
    check("GET /api/system/docs → 200 且含 readme 与 contributing",
          good and {"readme", "contributing"} <= slugs, str(slugs))

    r = client.get("/api/system/docs/readme")
    good, body = _ok(r)
    check("GET /api/system/docs/readme → 200 且含 content_md",
          good and len((body.get("data") or {}).get("content_md") or "") > 100, r.text[:200])

    r = client.get("/api/system/docs/no-such-doc-xyz")
    good, _ = _err(r, 404, "SYSTEM_DOC_NOT_FOUND")
    check("未知文档 → 404 SYSTEM_DOC_NOT_FOUND", good, r.text[:160])

    r = client.get("/api/system/mode")
    good, body = _ok(r)
    check("GET /api/system/mode → normal & readonly=false",
          good and body["data"]["mode"] == "normal" and body["data"]["readonly"] is False, r.text[:160])


test_pruned_legacy()
test_store_merged()
test_backup_flow()
test_scheduler_and_calibration()
test_metrics_and_docs()

endpoints.get = _saved_endpoints_get
endpoints.table = _saved_endpoints_table

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
