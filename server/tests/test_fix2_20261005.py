"""2026-10-05 第二轮边界回归：d679397 复验报告 9 类同步缺口的修复验证。

覆盖：同设备快照恢复不复制、来源链转存不重复、自增预分配不抢占、
v1 记忆只补缺、软链越界读写拒绝、记忆失败整体放弃/如实上抛、
设置规范化落库、预览绑定校验、解压体积上限。

纯本地测试（临时目录隔离），运行方式：
    cd server && ../.venv/bin/python tests/test_fix2_20261005.py
"""
import gzip
import json
import os
import sys
import tempfile
import time
import zlib
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))

import base64  # noqa: E402
import hashlib  # noqa: E402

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
    """领域库/记忆/授权/隐私/材料重定向到临时目录。

    旧实现漏了 settings_service.PRIVACY_FILE：本套件会写同步隐私开关，
    直接跑会把真实 engine-assets/privacy/settings.json 改掉（审计实录确认）。
    """
    from _iso import isolate

    isolate(tmp)


def _init() -> None:
    from app.db import connect, migrate

    conn = connect()
    migrate(conn)
    conn.close()


def _snapshot(device: str, created_at: int, **kw) -> dict:
    base = {
        "version": 2, "created_at": created_at, "device_id": device,
        "sessions": [], "messages": [], "reports": [], "prompts": [],
        "settings": [], "memory": {}, "memory_mtimes": {},
    }
    base.update(kw)
    return base


def test_self_restore_no_duplicate() -> None:
    print("== 1. 本机快照回灌不复制 ==")
    from app.db import connect
    from app.services import sync_service as sync

    conn = connect()
    conn.execute("INSERT INTO wb_sessions (id, title, dsh_session_id, status, created_at, updated_at)"
                 " VALUES (1, '本机会话', 'wb-x', 'active', 10, 100)")
    conn.commit()

    snap = _snapshot(sync.device_id(), 300, sessions=[
        {"id": 1, "title": "本机会话", "status": "active", "created_at": 10, "updated_at": 100}])
    plan = sync._plan_merge(snap)
    check("本机快照同 id 行不被重映射", plan["sessions"][0]["remapped"] is False, str(plan["sessions"][0]))
    sync.apply_snapshot(snap)
    n = conn.execute("SELECT COUNT(*) AS c FROM wb_sessions").fetchone()["c"]
    check("回灌后会话数仍为 1", n == 1, f"n={n}")

    # push 登记后跨实例恢复自身快照（模拟上传过的设备重新恢复）
    sync._register_self_origins()
    again = sync.apply_snapshot(snap)
    check("登记后恢复仍幂等", again["sessions_added"] == 0 and again["sessions_updated"] == 0, str(again))
    conn.close()


def test_origin_chain_roundtrip() -> None:
    print("== 2. 来源链转存（A 导入 B，经 C 回 A 不重复） ==")
    from app.db import connect
    from app.services import sync_service as sync

    # 本机 = A：已有 B 来源的行（map: (B, 7) → 本地 20）
    conn = connect()
    conn.execute("INSERT INTO wb_sessions (id, title, dsh_session_id, status, created_at, updated_at)"
                 " VALUES (20, 'B来源会话', 'wb-y', 'active', 10, 200)")
    conn.execute("INSERT INTO wb_sync_map (table_name, device_id, remote_id, local_id)"
                 " VALUES ('sessions', 'device-B', 7, 20)")
    conn.commit()

    # C 的快照：device=C，行 id=50，origins 声明它源自 device-B 的 id=7
    snap_c = _snapshot("device-C", 400, sessions=[
        {"id": 50, "title": "B来源会话", "status": "active", "created_at": 10, "updated_at": 300}],
        origins={"sessions": {"50": ["device-B", 7]}})
    plan = sync._plan_merge(snap_c)
    check("来源链命中本地既有行（update/keep 而非 add）",
          plan["sessions"][0]["action"] in ("update", "keep"), str(plan["sessions"][0]))
    result = sync.apply_snapshot(snap_c)
    n = conn.execute("SELECT COUNT(*) AS c FROM wb_sessions WHERE title='B来源会话'").fetchone()["c"]
    check("转存回灌后该来源会话仍只有一份", n == 1, f"n={n}")
    check("来源键映射被登记", conn.execute(
        "SELECT 1 FROM wb_sync_map WHERE table_name='sessions' AND device_id='device-B' AND remote_id=7"
    ).fetchone() is not None)
    conn.close()


def test_prealloc_no_unique_conflict() -> None:
    print("== 3. 重映射 id 预分配（显式 id 与预分配共存不冲突） ==")
    from app.db import connect
    from app.services import sync_service as sync

    conn = connect()
    conn.execute("INSERT INTO wb_sessions (id, title, dsh_session_id, status, created_at, updated_at)"
                 " VALUES (30, '本地会话', 'wb-z', 'active', 10, 100)")
    conn.commit()
    # 远端 30 与本地撞号 → 预分配新行；远端 31 空闲 → 显式插入。
    # 此前自增分配会抢占 31，随后显式插入 31 报 UNIQUE（复验反例3）。
    snap = _snapshot("device-B", 500, sessions=[
        {"id": 30, "title": "远端会话一", "status": "active", "created_at": 20, "updated_at": 200},
        {"id": 31, "title": "远端会话二", "status": "active", "created_at": 21, "updated_at": 210},
    ])
    result = sync.apply_snapshot(snap)
    dup = conn.execute("SELECT COUNT(*) AS c FROM wb_sessions WHERE title='远端会话一'").fetchone()["c"]
    titles = set(r["title"] for r in conn.execute("SELECT title FROM wb_sessions").fetchall())
    check("远端两行齐备（含撞号重映射）且无唯一冲突",
          {"远端会话一", "远端会话二"} <= titles and dup == 1,
          f"dup={dup} titles={titles}")
    conn.close()


def test_v1_memory_fill_only() -> None:
    print("== 4. v1 未知源 mtime 记忆只补缺 ==")
    from app.services import settings_service as ss
    from app.services import sync_service as sync

    ss.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    topic = ss.MEMORY_DIR / "topic.md"
    topic.write_text("本地较新内容", encoding="utf-8")
    os.utime(topic, (500, 500))
    v1 = {
        "version": 1, "created_at": 1000, "device_id": "device-B",
        "sessions": [], "messages": [], "reports": [], "prompts": [],
        "settings": {"default_model": "k3-256k"},
        "memory": {"topic.md": "远端旧内容（无源时间）"},
    }
    plan = sync._plan_merge(v1)
    check("v1 已有文件计划为保留本地", plan["memory"][0]["action"] == "keep_local", str(plan["memory"]))
    sync.apply_snapshot(v1)
    check("v1 不覆盖本地新记忆", topic.read_text(encoding="utf-8") == "本地较新内容")
    # 缺失文件仍补入
    v1b = dict(v1)
    v1b["memory"] = {"new-topic.md": "新主题"}
    sync.apply_snapshot(v1b)
    check("v1 缺失文件照常补入", (ss.MEMORY_DIR / "new-topic.md").exists())


def test_memory_symlink_guard() -> None:
    print("== 5. 记忆软链越界读写拒绝 ==")
    from app.services import settings_service as ss
    from app.services import sync_service as sync

    ss.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    outside = ss.MEMORY_DIR.parent / "outside-secret.md"
    outside.write_text("外部机密", encoding="utf-8")
    link = ss.MEMORY_DIR / "link.md"
    try:
        link.symlink_to(outside)
    except OSError:
        print("  [跳过] 文件系统不支持软链接")
        return

    # 读侧：build_snapshot 不得读出目录外内容
    files, mtimes, skipped = sync._read_memory()
    check("读侧跳过软链", "link.md" not in files and "link.md" in skipped, f"{files.keys()} {skipped}")

    # 写侧：对软链的恢复更新被预检拒绝，整体放弃且数据库未写入
    conn_path = sync.db
    snap = _snapshot("device-B", 600, sessions=[
        {"id": 9, "title": "不该存在的会话", "status": "active", "created_at": 1, "updated_at": 1}],
        memory={"link.md": "越界覆盖"},
        memory_mtimes={"link.md": int(time.time()) + 100000})
    raised = False
    from app.services.sync_service import SyncError
    try:
        sync.apply_snapshot(snap)
    except SyncError as e:
        raised = True
        check("预检错误可读", "越界" in str(e) or "软链" in str(e), str(e))
    check("软链恢复整体放弃", raised)
    n = 0
    from app.db import connect
    conn = connect()
    n = conn.execute("SELECT COUNT(*) AS c FROM wb_sessions WHERE title='不该存在的会话'").fetchone()["c"]
    conn.close()
    check("放弃恢复时库未写入", n == 0, f"n={n}")
    check("目录外文件未被改写", outside.read_text(encoding="utf-8") == "外部机密")


def test_memory_preflight_fail_aborts() -> None:
    print("== 6. 记忆不可写：整体放弃不落库 ==")
    from app.db import connect
    from app.services import settings_service as ss
    from app.services import sync_service as sync
    from app.services.sync_service import SyncError

    ss.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    locked = ss.MEMORY_DIR / "locked.md"
    locked.mkdir()  # 同名目录：任何写入必然失败（root 下 chmod 只读不可探测）
    try:
        snap = _snapshot("device-B", 700, sessions=[
            {"id": 11, "title": "半成功反例会话", "status": "active", "created_at": 1, "updated_at": 1}],
            memory={"locked.md": "新内容"}, memory_mtimes={"locked.md": int(time.time()) + 100000})
        raised = False
        try:
            sync.apply_snapshot(snap)
        except SyncError as e:
            raised = True
            check("预检报不可写", "不可写" in str(e), str(e))
        check("不可写时整体放弃", raised)
        conn = connect()
        n = conn.execute("SELECT COUNT(*) AS c FROM wb_sessions WHERE title='半成功反例会话'").fetchone()["c"]
        conn.close()
        check("放弃时库未写入（不再半成功）", n == 0, f"n={n}")
    finally:
        locked.rmdir()


def test_settings_canonical_value() -> None:
    print("== 7. 设置规范化值落库 ==")
    from app.services import settings_service as ss
    from app.services import sync_service as sync

    snap = _snapshot("device-B", 800, settings=[
        {"key": "default_model", "value": "  k3-256k  ", "updated_at": int(time.time()) + 50},
        # 2026-10-07 契约：settle_interval_minutes 等消费开关不再随快照同步
        {"key": "settle_interval_minutes", "value": " 010 ", "updated_at": int(time.time()) + 50},
    ])
    sync.apply_snapshot(snap)
    values = ss.get_workbench_settings()
    check("模型值去空白落库", values.get("default_model") == "k3-256k", str(values.get("default_model")))
    check("消费开关不随快照恢复", values.get("settle_interval_minutes") in (None, ""),
          str(values.get("settle_interval_minutes")))


def test_pull_binding() -> None:
    print("== 8. 确认恢复绑定预览版本与本地状态 ==")
    import asyncio
    from app.services import sync_service as sync
    from app.services.sync_service import SyncError

    env_rev = {"revision": 2}
    payload = _snapshot("device-C", 900)

    async def _fake_fetch(rev=None):  # 支持指定历史版本（rev 省略取最新）
        return {"revision": env_rev["revision"], "payload": "x", "sha256": ""}, payload

    orig_fetch = sync._fetch_latest
    sync._fetch_latest = _fake_fetch
    try:
        # 先做一次真实 preview 路径（同样经 _fetch_latest 桩）：拿 local_state
        import app.auth.tokens as tk
        tk.save_tokens({"access_token": "a", "refresh_token": "r",
                        "access_expires_at": time.time() + 9999, "scope": ""})
        from app.services import settings_service as ss
        ss.set_privacy({"sync_enabled": True})
        preview_data = asyncio.run(sync.preview())
        state_at_preview = preview_data["local_state"]
        check("preview 返回 local_state", bool(state_at_preview))

        # revision 变化 → 拒绝
        env_rev["revision"] = 3
        try:
            asyncio.run(sync.pull(restore=True, expect_revision=1))
            check("revision 变化被拒", False, "竟然成功")
        except SyncError as e:
            check("revision 变化被拒", "第 1 版" in str(e) and "第 3 版" in str(e), str(e))
        # 本地状态变化 → 拒绝
        env_rev["revision"] = 2
        ss.set_workbench_settings({"default_model": "k3-128k"})
        try:
            asyncio.run(sync.pull(restore=True, expect_revision=2, expect_state=state_at_preview))
            check("本地状态变化被拒", False, "竟然成功")
        except SyncError as e:
            check("本地状态变化被拒", "已发生变化" in str(e), str(e))
        # 匹配 → 通过绑定校验（restore 走 apply；本快照为空载荷，成功）
        r = asyncio.run(sync.pull(restore=True, expect_revision=2, expect_state=sync.local_signature()))
        check("匹配时正常恢复", r.get("ok") is True, str(r)[:120])
    finally:
        sync._fetch_latest = orig_fetch
        tk.clear_tokens()
        ss.set_privacy({"sync_enabled": False})


def test_decode_limits() -> None:
    print("== 9. 解码体积上限 ==")
    from app.services import sync_service as sync
    from app.services.sync_service import SyncError

    def _envelope(raw: bytes, sha: str = "") -> dict:
        return {"payload": base64.b64encode(gzip.compress(raw, 6)).decode("ascii"),
                "sha256": sha or hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}

    # 正常小快照：解码成功
    ok_raw = json.dumps(_snapshot("device-B", 1)).encode()
    p = sync._decode(_envelope(ok_raw))
    check("正常快照解码成功", p["version"] == 2)
    # 超 6MiB 上限 1 字节：被拒（复验反例9）
    big = b'{"pad":"' + b"a" * (sync.MAX_JSON_BYTES + 1 - 10) + b'"}'
    try:
        sync._decode(_envelope(big))
        check("超上限载荷被拒", False, "竟然解码成功")
    except SyncError as e:
        check("超上限载荷被拒", "超过" in str(e) or "上限" in str(e), str(e))
    # gzip 炸弹（压缩后极小、解压超上限）：被拒且不炸内存
    bomb = zlib.compress(b"0" * (sync.MAX_JSON_BYTES * 2), 9)
    bomb_b64 = base64.b64encode(bomb).decode()
    bomb_gz = gzip.compress(b"0" * (sync.MAX_JSON_BYTES * 2), 9)
    env = {"payload": base64.b64encode(bomb_gz).decode("ascii"), "sha256": "", "bytes": len(bomb_gz)}
    try:
        sync._decode(env)
        check("gzip 炸弹被拒", False, "竟然解码成功")
    except SyncError as e:
        check("gzip 炸弹被拒", "超过" in str(e) or "上限" in str(e), str(e))
    # 校验和不符被拒
    try:
        sync._decode(_envelope(ok_raw, sha="0" * 64))
        check("校验和不符被拒", False)
    except SyncError:
        check("校验和不符被拒", True)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="qxc-fix2-") as tmp:
        _iso_env(Path(tmp))
        _init()
        test_self_restore_no_duplicate()
        test_origin_chain_roundtrip()
        test_prealloc_no_unique_conflict()
        test_v1_memory_fill_only()
        test_memory_symlink_guard()
        test_memory_preflight_fail_aborts()
        test_settings_canonical_value()
        test_pull_binding()
        test_decode_limits()
    print(f"\n合计：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
