"""v1.0.1 发版前审查修复专项隔离回归测试。

所属模块：server/tests/test_v101_review_fixes.py
主要职责：在完全隔离的临时 QXC_DATA_DIR 环境下验证本次发版阻断与回归修复：
1. 云同步用户资产白名单：overrides / support-kb / dev-presets.json 导出→预览→恢复闭环，白名单外文件跳过；
2. 本地导入撤销与同队分批导入：odds 与 squads 批次追踪、同队多批合并/撤销重建及旧候选无批次残留清理；
3. 模型连接测试安全：改网关留空密钥拒绝复用旧密钥/自定义头、跨源 302 重定向阻断自动带凭据跳转；
4. 救援台安全门禁：静态页面移除 innerHTML 与内联 onclick，写请求校验同端口 Origin 与 JSON Content-Type；
5. 二开工作台停止竞态：创建快照期间点击停止能立即阻断后续引擎启动；
6. 主程序与救援台受控源码回滚清单一致性与核心模块覆盖校验。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
sys.path[:0] = [str(ROOT), str(SERVER)]

TMP_ROOT = Path(tempfile.mkdtemp(prefix="qxc-v101-fixes-"))
os.environ["QXC_DATA_DIR"] = str(TMP_ROOT)

from _iso import isolate  # noqa: E402

isolate(TMP_ROOT)

import qxc_football_store as fb_store  # noqa: E402
import rescue_guard  # noqa: E402
from app import config as app_config  # noqa: E402
from app.db import init_db  # noqa: E402
from app.engine.dev_dsh_runner import DevDshAdapter  # noqa: E402
from app.services import (  # noqa: E402
    dev_rules_service,
    local_import_service,
    ops_snapshot_service,
    settings_service,
    sync_service,
)

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录并打印单条回归断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def test_sync_user_assets_roundtrip() -> None:
    """1. 云同步快照导出→预览→恢复共用同一白名单，支持 overrides / support-kb / dev-presets.json。"""
    print("== 1. 云同步用户资产白名单与导出→恢复闭环 ==")
    ua = Path(app_config.USER_ASSETS_DIR)
    (ua / "overrides" / "rules").mkdir(parents=True, exist_ok=True)
    (ua / "support-kb").mkdir(parents=True, exist_ok=True)
    (ua / "stray").mkdir(parents=True, exist_ok=True)

    (ua / "overrides" / "rules" / "01-expression.md").write_text("# 自定义覆写规则\n", encoding="utf-8")
    (ua / "support-kb" / "local-note.md").write_text("# 本机补充排障\n", encoding="utf-8")
    (ua / "dev-presets.json").write_text(json.dumps([{"id": "p1", "name": "定制架构师"}], ensure_ascii=False), encoding="utf-8")
    (ua / "stray" / "ignored.txt").write_text("不应上云的杂项文件", encoding="utf-8")

    payload = sync_service.build_snapshot()
    exported_paths = {item["path"] for item in payload.get("user_assets") or []}
    skipped = set(payload.get("skipped_user_assets") or [])
    check(
        "导出收录 overrides / support-kb / dev-presets.json",
        {
            "overrides/rules/01-expression.md",
            "support-kb/local-note.md",
            "dev-presets.json",
        } <= exported_paths,
        f"exported={exported_paths}",
    )
    check("白名单外杂项目录被导出端自动跳过", "stray/ignored.txt" in skipped and "stray/ignored.txt" not in exported_paths)

    # 清空本地 user-assets 后执行预览与恢复
    shutil.rmtree(ua)
    preview = sync_service.diff(payload)
    add_paths = set(((preview.get("user_assets") or {}).get("add")) or [])
    check(
        "预览接口接纳全部白名单资产不报错",
        {
            "overrides/rules/01-expression.md",
            "support-kb/local-note.md",
            "dev-presets.json",
        } <= add_paths,
        f"add={add_paths}",
    )

    applied = sync_service.apply_snapshot(payload)
    added = set(((applied.get("user_assets") or {}).get("added")) or [])
    check("恢复接口成功落盘全部白名单资产", len(added) >= 3, str(applied.get("user_assets")))
    check("overrides 文件已恢复", (ua / "overrides" / "rules" / "01-expression.md").is_file())
    check("support-kb 文件已恢复", (ua / "support-kb" / "local-note.md").is_file())
    check("dev-presets.json 已恢复", (ua / "dev-presets.json").is_file())
    check("白名单外杂项未被恢复", not (ua / "stray" / "ignored.txt").exists())


def _import_csv_table(filename: str, csv_text: str, table: str, mapping: dict[str, str]) -> str:
    """辅助函数：走真实 upload -> preview -> commit 链路导入一份 CSV 并返回 batch_id。"""
    up = local_import_service.upload(filename, csv_text.encode("utf-8"))
    bid = up["batch_id"]
    local_import_service.set_mapping(bid, table, mapping)
    local_import_service.commit(bid)
    return bid


def test_local_import_revert_and_squad_batches() -> None:
    """2. 本地导入撤销后标准库彻底同步、同队分批导入合并与撤销重建、旧候选无批次残留清理。"""
    print("== 2. 本地导入撤销、同队分批名单与旧残留清理 ==")
    fb_store.init_football_db()

    # 先写入 1 条云端 qxc 数据，验证撤销本地批次绝不误删云端数据
    fb_store.upsert_odds("qxc:999", [{"bookmaker_name": "CloudBM", "market": "1X2", "selection": "Home", "odd_value": 1.85}], source="qxc")
    # 再人工植入旧候选逻辑留下的无 import_batch_id 残留（odds 与 squads）
    with fb_store.db() as conn:
        conn.execute(
            "INSERT INTO odds (fixture_id, bookmaker_name, market, selection, source, odd_value, import_batch_id, fetched_at, updated_at) "
            "VALUES ('local:stale_fx', 'StaleBM', '1X2', 'Draw', 'local', 3.20, NULL, 1, 1)"
        )
        conn.execute(
            "INSERT INTO squads (team_id, source, found, count, squad_json, import_batch_id, fetched_at, updated_at) "
            "VALUES ('local:stale_team', 'local', 1, 1, '[{\"name\":\"旧残留球员\"}]', NULL, 1, 1)"
        )

    # 导入 2 条本地指数
    odds_csv = "fixture_id,market,selection,odd_value,bookmaker\nfx100,1X2,Home,2.10,BM1\nfx100,1X2,Away,3.40,BM1\n"
    bid_odds = _import_csv_table(
        "odds.csv",
        odds_csv,
        "odds",
        {"fixture_id": "fixture_id", "market": "market", "selection": "selection", "odd_value": "odd_value", "bookmaker": "bookmaker"},
    )

    # 同队分两批导入名单（第 1 批 2 人，第 2 批 2 人）
    sq_map = {"team_id": "team_id", "player_name": "player_name", "number": "number", "position": "position", "age": "age"}
    bid_sq1 = _import_csv_table(
        "squad_part1.csv",
        "team_id,player_name,number,position,age\ntm1,张一,9,FW,25\ntm1,李二,10,MF,26\n",
        "squads",
        sq_map,
    )
    bid_sq2 = _import_csv_table(
        "squad_part2.csv",
        "team_id,player_name,number,position,age\ntm1,王三,4,DF,27\ntm1,赵四,1,GK,29\n",
        "squads",
        sq_map,
    )

    with fb_store.db() as conn:
        row_sq = conn.execute("SELECT count, squad_json FROM squads WHERE team_id = 'tm1' AND source = 'local'").fetchone()
    players_after_2 = json.loads(row_sq["squad_json"]) if row_sq else []
    check(
        "同队分两批导入后标准库合并保留全部 4 人（不互相覆盖）",
        row_sq is not None and row_sq["count"] == 4 and len(players_after_2) == 4,
        str(players_after_2),
    )

    # 撤销第 2 批名单 -> 标准库精准重建为第 1 批的 2 人，且旧残留队已被清理
    local_import_service.revert(bid_sq2)
    with fb_store.db() as conn:
        row_sq_after_rev2 = conn.execute("SELECT count, squad_json FROM squads WHERE team_id = 'tm1' AND source = 'local'").fetchone()
        stale_team = conn.execute("SELECT 1 FROM squads WHERE team_id = 'local:stale_team'").fetchone()
    names_after_rev2 = {p["name"] for p in (json.loads(row_sq_after_rev2["squad_json"]) if row_sq_after_rev2 else [])}
    check(
        "撤销第 2 批后标准库精准回退为第 1 批 2 人",
        names_after_rev2 == {"张一", "李二"},
        str(names_after_rev2),
    )
    check("撤销时同步清除了旧候选逻辑遗留的 local 名单残留", stale_team is None)

    # 再撤销第 1 批名单与指数批次 -> 标准库 local 指数与名单全部清零，qxc 云端数据完好
    local_import_service.revert(bid_sq1)
    local_import_service.revert(bid_odds)
    with fb_store.db() as conn:
        local_odds_cnt = conn.execute("SELECT COUNT(*) FROM odds WHERE source = 'local'").fetchone()[0]
        local_squads_cnt = conn.execute("SELECT COUNT(*) FROM squads WHERE source = 'local'").fetchone()[0]
        qxc_odds_cnt = conn.execute("SELECT COUNT(*) FROM odds WHERE source = 'qxc'").fetchone()[0]
    check("全部撤销后标准库 local 指数清零（含旧无批次残留）", local_odds_cnt == 0, f"cnt={local_odds_cnt}")
    check("全部撤销后标准库 local 名单清零", local_squads_cnt == 0, f"cnt={local_squads_cnt}")
    check("云端 qxc 数据不受本地撤销影响", qxc_odds_cnt == 1, f"cnt={qxc_odds_cnt}")


def test_llm_test_connection_security() -> None:
    """3. 测试模型连接：仅同源复用旧密钥与自定义头，且拒绝带凭据跨源 302 跳转。"""
    print("== 3. 模型连接测试凭据同源隔离与跨源重定向阻断 ==")
    hits_a: list[dict] = []
    hits_b: list[dict] = []

    class HandlerB(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):  # noqa: N802
            hits_b.append({"path": self.path, "auth": self.headers.get("Authorization"), "x_custom": self.headers.get("X-Saved-Hdr")})
            body = json.dumps({"data": [{"id": "model-b"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv_b = HTTPServer(("127.0.0.1", 0), HandlerB)
    port_b = srv_b.server_address[1]
    t_b = threading.Thread(target=srv_b.serve_forever, daemon=True)
    t_b.start()

    class HandlerA(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):  # noqa: N802
            hits_a.append({"path": self.path, "auth": self.headers.get("Authorization"), "x_custom": self.headers.get("X-Saved-Hdr")})
            if self.path.startswith("/redir/"):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{port_b}/v1/models")
                self.end_headers()
                return
            body = json.dumps({"data": [{"id": "model-a"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv_a = HTTPServer(("127.0.0.1", 0), HandlerA)
    port_a = srv_a.server_address[1]
    t_a = threading.Thread(target=srv_a.serve_forever, daemon=True)
    t_a.start()

    try:
        # 构造运行时假凭据写入隔离环境（不写死真实密钥）
        fake_key = "probe-" + "key-" + str(int(time.time()))
        settings_service.save_llm_config(base_url=f"http://127.0.0.1:{port_a}/v1", api_key=fake_key)
        cfg_file = Path(app_config.DATA_DIR) / "config" / "llm.json"
        cfg_obj = json.loads(cfg_file.read_text(encoding="utf-8"))
        cfg_obj["extra_headers"] = {"X-Saved-Hdr": "secret-hdr"}
        cfg_file.write_text(json.dumps(cfg_obj, ensure_ascii=False), encoding="utf-8")

        # 3.1 改网关为 B、留空 api_key -> 必须拒绝复用且 B 收到 0 请求
        r_cross = settings_service.test_llm_config(base_url=f"http://127.0.0.1:{port_b}/v1", api_key="")
        check("切换不同源网关且留空密钥时拒绝复用", r_cross.get("ok") is False and len(hits_b) == 0, str(r_cross))

        # 3.2 改网关为 B、显式填新密钥 -> 允许测试，但不得附带 A 的 extra_headers
        explicit_key = "-".join(("explicit", "probe", str(port_b)))
        r_explicit = settings_service.test_llm_config(base_url=f"http://127.0.0.1:{port_b}/v1", api_key=explicit_key)
        check(
            "跨源测试显式新密钥时不泄漏旧网关 extra_headers",
            r_explicit.get("ok") is True and len(hits_b) == 1 and hits_b[0]["x_custom"] is None,
            str(hits_b),
        )
        hits_b.clear()

        # 3.3 同源 A 留空密钥 -> 允许复用旧密钥与 extra_headers
        r_same = settings_service.test_llm_config(base_url=f"http://127.0.0.1:{port_a}/v1", api_key="")
        check(
            "同源网关留空密钥允许正常复用并探测成功",
            r_same.get("ok") is True and len(hits_a) == 1 and hits_a[0]["x_custom"] == "secret-hdr",
            str(r_same),
        )

        # 3.4 A 的 /redir 端点 302 跳往不同源 B -> 必须阻断且 B 收到 0 请求
        r_redir = settings_service.test_llm_config(base_url=f"http://127.0.0.1:{port_a}/redir", api_key="")
        check(
            "跨源 302 重定向被拦截且目标源未收到密钥",
            r_redir.get("ok") is False and "跨源重定向" in str(r_redir.get("error")) and len(hits_b) == 0,
            f"res={r_redir} hits_b={hits_b}",
        )
    finally:
        srv_a.shutdown()
        srv_a.server_close()
        srv_b.shutdown()
        srv_b.server_close()


def test_rescue_guard_hardening() -> None:
    """4. 救援台 XSS 防护与严格同端口 Origin / JSON 写门禁。"""
    print("== 4. 救援台无 XSS 拼接与严格写请求门禁 ==")
    check("救援台静态页不再使用 innerHTML 拼接状态或快照", ".innerHTML" not in rescue_guard.RESCUE_HTML)
    check("救援台静态页不再拼接内联 onclick=rollbackById", "onclick=\"rollbackById" not in rescue_guard.RESCUE_HTML)

    srv = rescue_guard.create_server(host="127.0.0.1", port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        def _post(path: str, data: bytes, headers: dict[str, str]) -> int:
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=3) as resp:
                    return resp.status
            except urllib.error.HTTPError as e:
                return e.code

        c_no_origin = _post("/rescue/api/rollback", b'{"snapshot_id":"none"}', {"Content-Type": "application/json"})
        check("写请求缺少 Origin 返回 403", c_no_origin == 403, str(c_no_origin))

        c_wrong_port = _post(
            "/rescue/api/rollback",
            b'{"snapshot_id":"none"}',
            {"Origin": f"http://127.0.0.1:{port + 1}", "Content-Type": "application/json"},
        )
        check("本机不同端口 Origin 返回 403", c_wrong_port == 403, str(c_wrong_port))

        c_bad_ct = _post(
            "/rescue/api/rollback",
            b'{"snapshot_id":"none"}',
            {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "text/plain"},
        )
        check("非 application/json 请求返回 415", c_bad_ct == 415, str(c_bad_ct))

        c_bad_json = _post(
            "/rescue/api/rollback",
            b"{invalid-json",
            {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
        )
        check("非法 JSON 体返回 400", c_bad_json == 400, str(c_bad_json))

        c_ok_gate = _post(
            "/rescue/api/rollback",
            b'{"snapshot_id":"not-exist"}',
            {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json; charset=utf-8"},
        )
        check("同端口 Origin + JSON 通过门禁（进入业务校验返回 400）", c_ok_gate == 400, str(c_ok_gate))
    finally:
        srv.shutdown()
        srv.server_close()


def test_dev_stop_during_snapshot_and_rollback_manifest() -> None:
    """5. 二开工作台在快照期间点击停止可阻断引擎启动；两套回滚清单完整且一致。"""
    print("== 5. 二开快照期停止竞态与回滚核心文件清单 ==")
    sess = dev_rules_service.create_dev_session(title="停止竞态验证", mode="auto_edit")
    sid = sess["id"]

    adapter = DevDshAdapter()
    snap_started = threading.Event()
    allow_snap_finish = threading.Event()
    holder_called = {"flag": False}

    orig_ensure = ops_snapshot_service.ensure_baseline_snapshot
    orig_create = ops_snapshot_service.create_snapshot
    orig_holder_for = adapter._holder_for

    def fake_ensure(_reason=""):
        return {"id": "base-fake"}

    def fake_create(*_args, **_kwargs):
        snap_started.set()
        allow_snap_finish.wait(timeout=3.0)
        return {"id": "snap-fake"}

    def fake_holder_for(*_args, **_kwargs):
        holder_called["flag"] = True
        raise AssertionError("停止后绝不应调用 _holder_for 启动引擎")

    ops_snapshot_service.ensure_baseline_snapshot = fake_ensure
    ops_snapshot_service.create_snapshot = fake_create
    adapter._holder_for = fake_holder_for  # type: ignore[method-assign]

    async def _scenario() -> bool:
        task = asyncio.create_task(adapter.run(sid, "请改代码", mode="auto_edit"))
        await asyncio.to_thread(snap_started.wait, 2.0)
        await adapter.stop(sid)
        allow_snap_finish.set()
        try:
            await task
            return False
        except asyncio.CancelledError:
            return True

    try:
        cancelled = asyncio.run(_scenario())
    finally:
        ops_snapshot_service.ensure_baseline_snapshot = orig_ensure
        ops_snapshot_service.create_snapshot = orig_create
        adapter._holder_for = orig_holder_for  # type: ignore[method-assign]

    check("快照期间调用 stop() 抛出 CancelledError 中止任务", cancelled)
    check("快照结束后未再拉起引擎子进程", holder_called["flag"] is False)

    # 回滚清单核验
    check(
        "主程序与救援台 TRACKED_FILES 完全一致且含凭据与点数流水模块",
        ops_snapshot_service.TRACKED_FILES == rescue_guard.TRACKED_FILES
        and {"qxc_credentials.py", "qxc_credit_log.py", "server/rescue_guard.py", "server/requirements-core.txt"}
        <= set(ops_snapshot_service.TRACKED_FILES),
        str(ops_snapshot_service.TRACKED_FILES),
    )
    check(
        "主程序与救援台 TRACKED_SUBDIRS 完全一致且含 judgments / ledger / config",
        ops_snapshot_service.TRACKED_SUBDIRS == rescue_guard.TRACKED_SUBDIRS
        and {"judgments", "ledger", "config"} <= set(ops_snapshot_service.TRACKED_SUBDIRS),
        str(ops_snapshot_service.TRACKED_SUBDIRS),
    )


def main() -> int:
    init_db()
    try:
        test_sync_user_assets_roundtrip()
        test_local_import_revert_and_squad_batches()
        test_llm_test_connection_security()
        test_rescue_guard_hardening()
        test_dev_stop_during_snapshot_and_rollback_manifest()
    finally:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)
    print(f"\nv1.0.1 审查修复专项回归：通过 {passed} / 失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
