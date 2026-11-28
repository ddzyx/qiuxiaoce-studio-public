"""2026-10-05 全面测试后修复专项回归：云同步合并计划（撞号重映射/记忆源 mtime/
设置较新者胜/原子性/指纹/预览一致性）、认证瞬态故障保令牌、设置数值 0、
引擎 usage 累计与多工具事件展开。

纯本地测试：领域库/记忆/授权目录全部落在临时目录，不触碰真实数据与云端。
运行方式：
    cd server && ../.venv/bin/python tests/test_fix_20261005.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def _iso_env(tmp: Path) -> None:
    """把领域库/记忆/授权重定向到临时目录（在 import app.* 之前设置）。"""
    from _iso import isolate

    isolate(tmp)


def _init() -> None:
    from app.db import connect, migrate

    conn = connect()
    migrate(conn)
    conn.close()


# ---------------------------------------------------------------------------
# 1. 设置：数值 0 与白名单
# ---------------------------------------------------------------------------

def test_settings_numeric_zero() -> None:
    print("== 1. 设置数值 0 与白名单 ==")
    from app.services import settings_service as ss

    validated = ss.validate_workbench_updates({"settle_interval_minutes": 0})
    check("数值 0 被接受", validated["settle_interval_minutes"] == "0", str(validated))
    ss.set_workbench_settings({"settle_interval_minutes": 0})
    check("数值 0 落库", ss.get_workbench_settings().get("settle_interval_minutes") == "0")
    with_ts = ss.get_workbench_settings_with_ts()
    check("设置带时间戳", with_ts.get("settle_interval_minutes", {}).get("updated_at", 0) > 0)


# ---------------------------------------------------------------------------
# 2. 云同步：撞号重映射 / 记忆 mtime / 设置较新者胜 / 原子性 / 预览一致
# ---------------------------------------------------------------------------

def _push_row(conn, sql: str, args: tuple = ()) -> None:
    conn.execute(sql, args)
    conn.commit()


def _local_session(conn, sid: int, title: str, updated: int) -> None:
    _push_row(conn, "INSERT INTO wb_sessions (id, title, dsh_session_id, status, created_at, updated_at)"
                    " VALUES (?, ?, 'local-engine', 'active', ?, ?)", (sid, title, updated - 10, updated))


def test_sync_collision_remap() -> None:
    print("== 2. 跨设备整数 ID 撞号：重映射不覆盖 ==")
    from app.db import connect
    from app.services import sync_service as sync

    conn = connect()
    # 本地：会话/成果/Prompt 各占 id=1（设备 A 自有数据）
    _local_session(conn, 1, "设备A会话", 100)
    _push_row(conn, "INSERT INTO wb_reports (id, session_id, title, content_md, created_at)"
                    " VALUES (1, 1, '设备A成果', 'A正文', 100)")
    _push_row(conn, "INSERT INTO wb_prompts (id, name, content, created_at, updated_at)"
                    " VALUES (1, '设备A模板', 'A内容', 100, 100)")

    snapshot = {
        "version": 2, "created_at": 300, "device_id": "device-B",
        "sessions": [{"id": 1, "title": "设备B会话", "status": "active", "created_at": 200, "updated_at": 200}],
        "messages": [
            {"id": 1, "session_id": 1, "role": "assistant", "content": "设备B消息", "created_at": 210},
        ],
        "reports": [{"id": 1, "session_id": 1, "title": "设备B成果", "content_md": "B正文", "created_at": 220}],
        "prompts": [{"id": 1, "name": "设备B模板", "content": "B内容", "created_at": 200, "updated_at": 200}],
        "settings": [], "memory": {}, "memory_mtimes": {},
    }
    plan = sync._plan_merge(snapshot)
    check("撞号会话计划为重映射新增",
          plan["sessions"][0]["action"] == "add" and plan["sessions"][0]["remapped"],
          str(plan["sessions"][0]))
    result = sync.apply_snapshot(snapshot)

    rows = {r["id"]: r["title"] for r in conn.execute("SELECT id, title FROM wb_sessions").fetchall()}
    check("本地会话未被覆盖", rows.get(1) == "设备A会话", str(rows))
    check("远端会话以新 id 补入", "设备B会话" in rows.values(), str(rows))
    names = {r["name"] for r in conn.execute("SELECT name FROM wb_prompts").fetchall()}
    check("两个 Prompt 都在", names == {"设备A模板", "设备B模板"}, str(names))
    rtitles = {r["title"] for r in conn.execute("SELECT title FROM wb_reports").fetchall()}
    check("两个成果都在", rtitles == {"设备A成果", "设备B成果"}, str(rtitles))
    mcontent = {r["content"] for r in conn.execute("SELECT content FROM wb_messages").fetchall()}
    check("远端消息补入且挂到远端会话", mcontent == {"设备B消息"}, str(mcontent))
    msg_sid = conn.execute("SELECT session_id FROM wb_messages").fetchone()["session_id"]
    b_sid = conn.execute("SELECT id FROM wb_sessions WHERE title='设备B会话'").fetchone()["id"]
    check("远端消息挂在设备B会话下", msg_sid == b_sid, f"msg_sid={msg_sid} b_sid={b_sid}")
    # 同快照再应用一次：映射生效，不再重复补入
    again = sync.apply_snapshot(snapshot)
    check("同快照幂等", again["sessions_added"] == 0 and again["messages_added"] == 0 and again["reports_added"] == 0,
          str({k: again[k] for k in ('sessions_added', 'messages_added', 'reports_added')}))
    conn.close()


def test_sync_memory_mtime() -> None:
    print("== 3. 记忆按源 mtime 合并 ==")
    from app.services import settings_service as ss
    from app.services import sync_service as sync

    ss.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    topic = ss.MEMORY_DIR / "topic.md"
    topic.write_text("本地较新内容", encoding="utf-8")
    os.utime(topic, (200, 200))
    snapshot = {
        "version": 2, "created_at": 300, "device_id": "device-B",
        "sessions": [], "messages": [], "reports": [], "prompts": [], "settings": [],
        "memory": {"topic.md": "远端较旧内容（源 mtime=100）"},
        "memory_mtimes": {"topic.md": 100},
    }
    preview = sync.diff(snapshot)
    check("远端旧内容预览为保留本地", "topic.md" in preview["memory"]["keep_local"], str(preview["memory"]))
    result = sync.apply_snapshot(snapshot)
    check("远端旧内容不覆盖", topic.read_text(encoding="utf-8") == "本地较新内容")

    newer = {
        "version": 2, "created_at": 400, "device_id": "device-B",
        "sessions": [], "messages": [], "reports": [], "prompts": [], "settings": [],
        "memory": {"topic.md": "远端真正更新的内容"},
        "memory_mtimes": {"topic.md": 500},
    }
    sync.apply_snapshot(newer)
    check("远端较新内容覆盖本地", topic.read_text(encoding="utf-8") == "远端真正更新的内容")
    check("恢复后 mtime 还原为源值", int(topic.stat().st_mtime) == 500, str(int(topic.stat().st_mtime)))
    # 源 mtime 还原后，更旧的快照不再被误判为「本地最新阻止更新」的反向场景
    preview2 = sync.diff(newer)
    check("恢复后同快照预览为无变化", not preview2["memory"]["update"] and not preview2["memory"]["add"],
          str(preview2["memory"]))

    # 非法记忆键：预览与恢复一致拒绝，不读目录外文件
    evil = {
        "version": 2, "created_at": 600, "device_id": "device-B",
        "sessions": [], "messages": [], "reports": [], "prompts": [], "settings": [],
        "memory": {"../outside.md": "越界"},
        "memory_mtimes": {},
    }
    p3 = sync.diff(evil)
    check("越界键预览即过滤", "../outside.md" not in str(p3["memory"]), str(p3["memory"]))
    r3 = sync.apply_snapshot(evil)
    check("越界键恢复不落盘", not (ss.MEMORY_DIR.parent / "outside.md").exists())


def test_sync_settings_newer_wins_and_atomic() -> None:
    print("== 4. 设置较新者胜 + 恢复原子性 ==")
    from app.db import connect
    from app.services import settings_service as ss
    from app.services import sync_service as sync

    conn = connect()
    # 本地设置较新（ts=500），远端旧快照（ts=1）不得覆盖
    ss.set_workbench_settings({"default_model": "recent-local", "settle_interval_minutes": 0})
    with_ts = ss.get_workbench_settings_with_ts()
    local_ts = with_ts["default_model"]["updated_at"]
    old_snapshot = {
        "version": 2, "created_at": 1, "device_id": "device-B",
        "sessions": [], "messages": [], "reports": [], "prompts": [],
        "settings": [
            {"key": "default_model", "value": "old-remote", "updated_at": 1},
            {"key": "settle_interval_minutes", "value": 60, "updated_at": 1},
        ],
    }
    preview = sync.diff(old_snapshot)
    keys_changed = {s["key"] for s in preview["settings"] if not s.get("invalid")}
    check("旧快照设置不进更新列表", not keys_changed, str(preview["settings"]))
    check("旧快照被列为冲突", any(c["kind"] == "setting" for c in preview["conflicts"]), str(preview["conflicts"]))
    sync.apply_snapshot(old_snapshot)
    values = ss.get_workbench_settings()
    check("本地较新设置未被覆盖", values.get("default_model") == "recent-local"
          and values.get("settle_interval_minutes") == "0", str(values))

    # 远端较新设置（ts 大于本地）→ 覆盖生效
    new_snapshot = {
        "version": 2, "created_at": int(time.time()) + 100, "device_id": "device-B",
        "sessions": [], "messages": [], "reports": [], "prompts": [],
        "settings": [{"key": "default_model", "value": "k3-256k", "updated_at": local_ts + 10}],
    }
    sync.apply_snapshot(new_snapshot)
    check("远端较新设置生效", ss.get_workbench_settings().get("default_model") == "k3-256k")

    # 非法设置 + 新会话同快照：恢复不炸、会话照常补入（原子性不再半途而废）
    # 2026-10-07 契约：settle_interval_minutes 等消费开关不再随快照同步——
    # 远端携带也必须被整体忽略（既不落库、也不进 invalid 列表冒充已处理）
    bad_snapshot = {
        "version": 2, "created_at": int(time.time()) + 200, "device_id": "device-B",
        "sessions": [{"id": 501, "title": "先行会话", "status": "active", "created_at": 1, "updated_at": 1}],
        "messages": [], "reports": [],
        "prompts": [],
        "settings": [{"key": "default_model", "value": "非法!模型", "updated_at": 999},
                     {"key": "settle_interval_minutes", "value": "60", "updated_at": 999}],
    }
    result = sync.apply_snapshot(bad_snapshot)
    check("非法设置被标记跳过", any(i["key"] == "default_model" for i in result["settings_invalid"]),
          str(result["settings_invalid"]))
    check("消费开关不参与同步（远端携带被忽略）",
          not any(i["key"] == "settle_interval_minutes" for i in result["settings_invalid"])
          and "settle_interval_minutes" not in {s["key"] for s in result.get("settings_updated", [])},
          str(result["settings_invalid"]))
    n = conn.execute("SELECT COUNT(*) AS c FROM wb_sessions WHERE id = 501").fetchone()["c"]
    check("同快照会话照常补入", n == 1, f"n={n}")
    check("结算设置未被污染", ss.get_workbench_settings().get("settle_interval_minutes") == "0")
    conn.close()


def test_sync_preview_apply_consistency() -> None:
    print("== 5. 预览与落库口径一致（孤儿成果/指纹） ==")
    from app.db import connect
    from app.services import sync_service as sync

    conn = connect()
    orphan = {
        "version": 2, "created_at": 700, "device_id": "device-B",
        "sessions": [], "messages": [], "reports":
            [{"id": 9, "session_id": 999, "title": "孤儿成果", "content_md": "x", "created_at": 1}],
        "prompts": [], "settings": [], "memory": {}, "memory_mtimes": {},
    }
    preview = sync.diff(orphan)
    check("孤儿成果预览为跳过", preview["reports"]["add"] == 0 and preview["reports"]["skipped"] == 1,
          str(preview["reports"]))
    result = sync.apply_snapshot(orphan)
    n = conn.execute("SELECT COUNT(*) AS c FROM wb_reports WHERE id = 9").fetchone()["c"]
    check("孤儿成果落库被跳过", n == 0 and result["reports_skipped"] == 1, f"n={n} result={result['reports_skipped']}")

    sig1 = sync.local_signature()
    from app.services import settings_service as ss
    ss.set_workbench_settings({"default_model": "k3-128k"})
    sig2 = sync.local_signature()
    check("指纹覆盖设置变更", sig1 != sig2, f"{sig1} vs {sig2}")
    conn.close()


# ---------------------------------------------------------------------------
# 3. 认证：瞬态故障不清令牌
# ---------------------------------------------------------------------------

def test_auth_transient() -> None:
    print("== 6. 认证瞬态故障保令牌 ==")
    import httpx
    from app.auth import tokens as tk

    tk.AUTH_DIR.mkdir(parents=True, exist_ok=True)

    def _fake_tokens():
        tk.save_tokens({"access_token": "a", "refresh_token": "r",
                        "access_expires_at": time.time() - 10, "scope": ""})

    def _transport(status: int):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status, json={})
        return httpx.MockTransport(handler)

    for status, should_keep in ((500, True), (502, True), (429, True), (401, False), (400, False)):
        _fake_tokens()
        orig_client = httpx.AsyncClient
        try:
            transport = _transport(status)

            def _client(*a, **kw):
                kw.setdefault("transport", transport)
                return orig_client(*a, **kw)

            httpx.AsyncClient = _client
            import asyncio

            async def _call():
                try:
                    await tk.ensure_access("https://x.example", "cid")
                    return "ok"
                except tk.TokenTransientError:
                    return "transient"
                except tk.TokenError:
                    return "dead"

            outcome = asyncio.run(_call())
        finally:
            httpx.AsyncClient = orig_client
        kept = tk.load_tokens() is not None
        if should_keep:
            check(f"HTTP {status} 保留令牌且按瞬态处理", kept and outcome == "transient",
                  f"kept={kept} outcome={outcome}")
        else:
            check(f"HTTP {status} 按链失效清除令牌", (not kept) and outcome == "dead",
                  f"kept={kept} outcome={outcome}")


# ---------------------------------------------------------------------------
# 4. 引擎：usage 累计 / 多工具事件展开 / 完成边界字段
# ---------------------------------------------------------------------------

def test_engine_events() -> None:
    print("== 7. 引擎事件展开与 usage 累计 ==")
    from app.engine.dsh_runner import _extract_usage, _format_notice

    payload = {
        "event": {"type": "assistant/message", "data": {"tool_calls": [
            {"name": "mcp__football__list_fixtures"},
            {"name": "read", "args": {"path": "materials/x.md"}},
        ]}},
    }
    events = _format_notice(payload)
    names = [e.data.get("name") for e in events]
    check("多工具调用逐个展开", names == ["mcp__football__list_fixtures", "read"], str(names))

    usage_events = [
        {"event": {"type": "assistant/message", "data": {"usage": {
            "inputTokens": 100, "outputTokens": 50, "cacheReadTokens": 10, "totalTokens": 160}}}},
        {"event": {"type": "assistant/message", "data": {"usage": {
            "inputTokens": 30, "outputTokens": 20, "cacheReadTokens": 5, "totalTokens": 55}}}},
    ]
    usage = _extract_usage(usage_events)
    check("usage 跨调用累计", usage.get("inputTokens") == 130 and usage.get("outputTokens") == 70
          and usage.get("cacheReadTokens") == 15 and usage.get("totalTokens") == 215, str(usage))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="qxc-fix-") as tmp:
        _iso_env(Path(tmp))
        _init()
        test_settings_numeric_zero()
        test_sync_collision_remap()
        test_sync_memory_mtime()
        test_sync_settings_newer_wins_and_atomic()
        test_sync_preview_apply_consistency()
        test_auth_transient()
        test_engine_events()
    print(f"\n合计：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
