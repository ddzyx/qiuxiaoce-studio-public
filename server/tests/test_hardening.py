"""本轮加固专项回归：设置白名单、壁纸越界、DB 短连接、令牌原子写、授权世代、
MCP 客户端参数、账本扫描路径、判断赛前校验。

纯本地单元测试（不依赖运行中的服务），可随时执行：
    cd server && ../.venv/bin/python tests/test_hardening.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))


passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一条断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def _iso_env(tmp: Path) -> None:
    """把领域库/记忆/壁纸/令牌重定向到临时目录（在 import app.* 之前设置）。

    本套件的 test_settings_whitelist 会写 wb_settings（default_model / wallpaper_path），
    没有隔离就会污染真实库——2026-10-05 实测：复跑本套件把用户设置的默认模型
    覆盖成了 k3-256k，并连带让「引擎 provider 与默认模型不匹配」在生产链路上暴露。
    """
    os.environ["QXC_DATA_DIR"] = str(tmp)
    from _iso import isolate

    isolate(tmp)
    import app.services.settings_service as ss

    ss.WALLPAPER_DIR = tmp / "wallpapers"


def test_settings_whitelist() -> None:
    """工作台设置白名单：内部键（wallpaper_path）不可写，模型标识拒绝畸形值。"""
    print("== 1. 设置白名单与壁纸越界 ==")
    from app.services import settings_service as ss

    try:
        ss.set_workbench_settings({"wallpaper_path": "/etc/passwd"})
        check("wallpaper_path 被拒", False, "竟然写入成功")
    except ss.SettingsError as e:
        check("wallpaper_path 被拒", "wallpaper_path" in str(e), str(e))

    try:
        ss.set_workbench_settings({"evil": "1"})
        check("未知键被拒", False)
    except ss.SettingsError:
        check("未知键被拒", True)

    for bad in ("../../etc/passwd", "/abs/path", "a b"):
        try:
            ss.set_workbench_settings({"default_model": bad})
            check(f"畸形模型被拒 {bad!r}", False)
        except ss.SettingsError:
            check(f"畸形模型被拒 {bad!r}", True)

    # 合法值（含 org/model 形式）应通过
    ok = ss.set_workbench_settings({"default_model": "k3-256k"})
    check("合法模型写入", ok.get("default_model") == "k3-256k")

    # 越界路径不被当作壁纸文件解析
    ss._write_workbench({"wallpaper_path": "/etc/passwd"})
    check("越界路径不解析为壁纸", ss.wallpaper_file() is None)
    ss._write_workbench({"wallpaper_path": str(ss.WALLPAPER_DIR / "nope.jpg")})
    check("目录内但不存在 → None", ss.wallpaper_file() is None)


def test_db_short_connection() -> None:
    """db() 上下文退出后连接必须关闭（sqlite3 的 with 只提交不关闭，会泄漏 fd）。"""
    print("== 2. 领域库短连接 ==")
    from app.db import db, migrate

    with db() as conn:
        migrate(conn)
        conn.execute("SELECT 1")
        captured = conn
    try:
        captured.execute("SELECT 1")
        check("退出后连接已关闭", False, "连接仍可用")
    except Exception:
        check("退出后连接已关闭", True)


def test_token_atomic_write() -> None:
    """令牌原子写：写入后可读，且不残留 .tmp。"""
    print("== 3. 令牌原子写 ==")
    from app.auth import tokens

    with tempfile.TemporaryDirectory() as tmp:
        tokens.AUTH_DIR = Path(tmp)
        tokens.TOKENS_FILE = Path(tmp) / "tokens.json"
        tokens.save_tokens({"access_token": "a", "refresh_token": "r", "access_expires_at": time.time() + 999})
        loaded = tokens.load_tokens()
        check("写入后可读", loaded and loaded["access_token"] == "a")
        tmp_files = list(Path(tmp).glob("*.tmp"))
        check("无 .tmp 残留", not tmp_files, str(tmp_files))
        from qxc_credentials import credential_file
        mode = oct(credential_file("B").stat().st_mode & 0o777)
        check("文件权限 0600", mode == "0o600", mode)


def test_identity_atomic_write() -> None:
    """身份文件局部更新原子落盘，且保留既有字段。"""
    print("== 4. 身份文件原子写 ==")
    from app.auth import identity

    with tempfile.TemporaryDirectory() as tmp:
        identity.IDENTITY_FILE = Path(tmp) / "identity.json"
        d1 = identity.save_identity(auth_status="pending", display_name="张三")
        check("首次写入", d1["auth_status"] == "pending" and d1["display_name"] == "张三")
        d2 = identity.save_identity(auth_status="linked", wp_user_id=42)
        check("保留既有字段", d2["display_name"] == "张三" and d2["wp_user_id"] == 42)
        check("无 .tmp 残留", not list(Path(tmp).glob("*.tmp")))


def test_auth_epoch() -> None:
    """授权世代：登出/重新登录后，在途登录收尾必须作废。"""
    print("== 5. 授权世代 ==")
    from app.routers import auth as auth_router

    start = auth_router._auth_epoch
    e1 = auth_router._bump_epoch()
    e2 = auth_router._bump_epoch()
    check("世代递增", e2 == e1 + 1 == start + 2)

    auth_router._me_cache.update({"data": {"x": 1}, "at": 123.0, "token": "t"})
    auth_router._drop_me_cache()
    check("缓存已清", auth_router._me_cache["data"] is None and auth_router._me_cache["token"] is None)


def test_mcp_client_signature() -> None:
    """MCP 客户端参数名必须被当前 mcp 版本接受（写错会让数据面板整体不可用）。"""
    print("== 6. MCP 客户端参数 ==")
    import inspect
    from mcp import ClientSession

    params = set(inspect.signature(ClientSession.__init__).parameters)
    check("read_timeout_seconds 受支持", "read_timeout_seconds" in params, str(sorted(params)))
    check("不使用已废弃的 read_timeout", "read_timeout" not in params, str(sorted(params)))

    from app.services import mcp_client

    src = inspect.getsource(mcp_client.call_tool)
    # 注意排除 sse_read_timeout=（streamablehttp_client 的合法参数，含子串 read_timeout=）
    import re

    bad = re.search(r"(?<!sse_)read_timeout\s*=", src)
    check("调用点使用正确参数名", "read_timeout_seconds=" in src and bad is None,
          bad.group(0) if bad else "")


def test_ledger_scan() -> None:
    """账本扫描：glob 布局/版本通配正确，且能命中自建样本（不依赖真实历史日志）。"""
    print("== 7. 账本扫描路径 ==")
    import ledger.sync as ls

    globs = ls.SESSIONS_GLOBS
    check("覆盖 dsh_home 布局", any("dsh_home" in g for g in globs), str(globs))
    check("版本号通配 v*", all(g.endswith("session.v*.jsonl.zstd") for g in globs), str(globs))

    import zstandard  # noqa: F401
    check("zstandard 可用", True)

    # 隔离数据目录里自建一份样本会话日志（把 glob 的 * 占位换成样本名），
    # 此前直接断言扫到真实日志，隐式依赖开发机历史数据，隔离环境下必空。
    sample = Path(ls.SESSIONS_GLOBS[0].replace("*", "probe"))
    sample.parent.mkdir(parents=True, exist_ok=True)
    sample.write_bytes(zstandard.ZstdCompressor().compress(b'{"probe": true}\n'))
    files = ls.session_files()
    check("能扫到会话日志", str(sample) in files, f"命中 {len(files)} 个")


def test_judgment_guard() -> None:
    """判断赛前校验：开赛/完赛后禁止冻结与修订；无快照标探索分析。"""
    print("== 8. 判断赛前校验与结算口径 ==")
    import judgments.store as store

    with tempfile.TemporaryDirectory() as tmp:
        store.DB_PATH = os.path.join(tmp, "j.db")
        store.SCHEMA_PATH = str(STUDIO_ROOT / "judgments" / "schema.sql")
        now = int(time.time())

        try:
            store.freeze("demo:1", "home_win", "A vs B", kickoff_ts=now - 10)
            check("已开赛禁止冻结", False)
        except ValueError:
            check("已开赛禁止冻结", True)

        r = store.freeze("demo:1", "home_win", "A vs B", kickoff_ts=now + 3600)
        check("未开赛可冻结", r["status"] == "active")
        check("无快照标探索分析", store.list_judgments()[0]["snapshot_complete"] == 0)

        # 模拟开赛后修订 → 拒绝
        db = store.get_db()
        with db:
            db.execute("UPDATE judgments SET kickoff_ts=? WHERE id=?", (now - 10, r["id"]))
        db.close()
        out = store.revise(r["id"], note="改")
        check("已开赛禁止修订", "error" in out, str(out))

        # 结算口径：走水 push；void 标记
        check("大球走水判 push", store.calc_outcome("over", 1, 1, 2.0) == "push")
        check("加时 0-0 主胜口径 miss", store.calc_outcome("home_win", 0, 0, None) == "miss")

        # 老库补列：schema.sql 里的索引引用了后加的 source_* 列，补列必须先于执行 schema
        # （顺序反了在老库上直接 no such column: source_session_id，已复现）
        import sqlite3

        legacy = os.path.join(tmp, "legacy.db")
        conn = sqlite3.connect(legacy)
        conn.executescript(
            "CREATE TABLE judgments ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, fixture_id TEXT NOT NULL,"
            " match_label TEXT NOT NULL, league_id TEXT, kickoff_ts INTEGER,"
            " direction TEXT NOT NULL, line REAL, confidence TEXT, note TEXT,"
            " method_name TEXT, method_version TEXT, data_snapshot TEXT,"
            " snapshot_complete INTEGER NOT NULL DEFAULT 1,"
            " version INTEGER NOT NULL DEFAULT 1, parent_id INTEGER,"
            " status TEXT NOT NULL DEFAULT 'active',"
            " frozen_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),"
            " result_source TEXT, result_score TEXT, settled_at TEXT, outcome TEXT,"
            " created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),"
            " updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));"
        )
        conn.close()
        old_db = store.DB_PATH
        store.DB_PATH = legacy
        try:
            legacy_conn = store.get_db()
            legacy_cols = [r[1] for r in legacy_conn.execute("PRAGMA table_info(judgments)")]
            legacy_conn.close()
            store.get_db().close()  # 再开一次验证幂等
            check("老判断库幂等补出 source_session_id/source_message_id",
                  "source_session_id" in legacy_cols and "source_message_id" in legacy_cols,
                  str(legacy_cols[-3:]))
        finally:
            store.DB_PATH = old_db


def main() -> int:
    """串行执行并汇总（先隔离到临时目录，再 import 依赖）。"""
    with tempfile.TemporaryDirectory(prefix="qxc-hardening-") as tmp:
        _iso_env(Path(tmp))
        from app.db import connect, migrate

        conn = connect()
        migrate(conn)
        conn.close()

        test_settings_whitelist()
        test_db_short_connection()
        test_token_atomic_write()
        test_identity_atomic_write()
        test_auth_epoch()
        test_mcp_client_signature()
        test_ledger_scan()
        test_judgment_guard()
    print(f"\n结果: {passed} 通过 / {failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
