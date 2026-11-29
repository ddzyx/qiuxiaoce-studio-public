"""后端核心安全机制综合回归测试（备份恢复、SSRF 防护、跨站门禁、会话防死锁、引擎凭据哨兵与契约）。

所属：球小策 Studio 后端安全测试（server/tests）。
职责：
- 全隔离运行（QXC_DATA_DIR / QXC_ASSETS_DIR 均指向临时目录），绝不触碰真实数据与凭据；
- 覆盖备份恢复白名单与开关清洗、SQLite schema 防护、材料越界阻断、LLM 探测与自检 SSRF 防护、
  远端更新与配置抗回滚及下载链接过滤、跨站请求守卫与离线配图静态挂载、深度推演早断连防死锁、
  引擎运行凭据防篡改哨兵、dsh 门禁环境净化、账本扫描软链过滤及发行包必需文件检查。

运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_security_fixes_core.py
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import ipaddress
import json
import logging
import os
import secrets
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

TMP = Path(tempfile.mkdtemp(prefix="qxc-sec-core-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

for _env_k in ("QXC_LLM_API_KEY", "CPA_API_KEY", "QXC_LLM_BASE_URL", "QXC_LLM_MODEL_MAIN", "QXC_UPDATE_URLS"):
    os.environ.pop(_env_k, None)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.config as app_config  # noqa: E402
import app.main as app_main  # noqa: E402
import qxc_football_store  # noqa: E402
from app.db import connect as db_connect, db, init_db  # noqa: E402
from app.engine import dev_dsh_runner, ops_dsh_runner  # noqa: E402
from app.engine.adapter import EngineResult  # noqa: E402
from app.engine.dsh_runner import EngineSessionConflict  # noqa: E402
from app.plugins import installer as plugin_installer  # noqa: E402
from app.services import (  # noqa: E402
    backup_service,
    creator_service,
    dev_rules_service,
    dsh_upgrade_service,
    endpoints,
    llm_presets,
    material_service,
    ops_kb_service,
    ops_snapshot_service,
    remote_config_service,
    scheduler_service,
    settings_service,
    update_service,
)
from app.services.run_registry import registry  # noqa: E402
from app.services.session_service import SessionService  # noqa: E402
import rescue_guard  # noqa: E402

init_db()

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


def _build_qxcbackup(entries: dict[str, bytes]) -> bytes:
    """按 .qxcbackup 格式构造带 manifest.json 的 ZIP 字节流。"""
    file_meta = [
        {"path": arc, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        for arc, raw in entries.items()
    ]
    manifest = {
        "format": backup_service.BACKUP_FORMAT,
        "version": backup_service.BACKUP_VERSION,
        "created_at": 1760000000,
        "device_id": "sec-test",
        "counts": {},
        "files": file_meta,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for arc, raw in entries.items():
            zf.writestr(arc, raw)
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
    return buf.getvalue()


def test_backup_and_sqlite_security() -> None:
    """1. 离线备份恢复严格白名单、扩展名收口、SQLite 信任模式关闭、视图/触发器拦截与开关清洗。"""
    print("== 1. 备份恢复白名单 / 扩展名收口 / SQLite 信任模式与视图拦截 / 安全开关清洗 ==")

    # 1.0 领域库与标准足球库默认关闭 trusted_schema
    c_dom = db_connect()
    try:
        dom_ts = c_dom.execute("PRAGMA trusted_schema").fetchone()[0]
    finally:
        c_dom.close()
    qxc_football_store.init_football_db()
    with qxc_football_store.db() as c_fb:
        fb_ts = c_fb.execute("PRAGMA trusted_schema").fetchone()[0]
    check("领域库与标准足球库连接默认 PRAGMA trusted_schema = OFF", dom_ts == 0 and fb_ts == 0, f"{dom_ts}/{fb_ts}")

    # 1.1 非白名单路径及可执行脚本/二进制后缀全部拒绝
    forbidden_paths = [
        "plugins/registry.json",
        "plugins/evil/versions/1.0/run.py",
        "plugins/evil/hook.py",
        "config/llm.json",
        "ops-backups/snap-1/manifest.json",
        "dsh_ops_home/poison.txt",
        "dsh_dev_home/poison.txt",
        "workspace/memory/sub/nested.md",
        "plugins/BAD_ID/settings.json",
        "random_file.txt",
        "workspace/materials/evil.py",
        "workspace/materials/evil.sh",
        "workspace/materials/evil.exe",
        "workspace/materials/evil.js",
        "user-assets/skills/demo/run.py",
        "user-assets/skills/demo/run.bat",
        "user-assets/skills/demo/run.ps1",
        "user-assets/skills/demo/lib.so",
        "user-assets/skills/demo/lib.dll",
    ]
    for bad_arc in forbidden_paths:
        zbytes = _build_qxcbackup({bad_arc: b"{}"})
        rejected = False
        try:
            backup_service.inspect_backup(zbytes)
        except backup_service.BackupError as exc:
            rejected = exc.kind == "unsafe"
        check(f"拒绝非白名单或危险后缀归档路径：{bad_arc}", rejected)

    # 1.2 白名单路径与合法资产标记文件通过 inspect，且非 .db 文本统一过 credential_guard
    good_zip = _build_qxcbackup({
        "workspace/memory/note.md": b"# note\n",
        "workspace/materials/intel.csv": b"team,xg\nA,1.2\n",
        "user-assets/skills/my-skill/.qxc-user": b"qxc-workshop-user-asset\n",
        "user-assets/skills/my-skill/.gitignore": b"*\n",
        "user-assets/skills/my-skill/SKILL.md": b"---\nname: my-skill\ndescription: demo\n---\n",
        "plugins/demo-plugin/settings.json": b'{"enabled": true}',
        "config/datasource.json": b'{"sources":[{"id":"builtin-demo","enabled":true}],"strategy":"primary_only"}',
    })
    info = backup_service.inspect_backup(good_zip)
    check("合法白名单归档（含 .qxc-user / .gitignore / 材料文本）inspect 通过", info.get("valid") is True and info.get("file_count") == 7)

    leaked_token = "sk-" + "ab12cd34" * 4
    secret_in_gitignore = _build_qxcbackup({
        "user-assets/skills/my-skill/.gitignore": f"# {leaked_token}\n".encode("utf-8"),
    })
    secret_blocked = False
    try:
        backup_service.inspect_backup(secret_in_gitignore)
    except backup_service.BackupError as exc:
        secret_blocked = exc.kind == "secret"
    check("恢复侧非 .db 文件（含 .gitignore）命中高置信凭据时被拦截", secret_blocked)

    # 1.3 父目录为符号链接时拒绝恢复
    outside_dir = TMP / "outside-symlink-target"
    outside_dir.mkdir(parents=True, exist_ok=True)
    mem_dir = TMP / "workspace" / "memory"
    if mem_dir.exists() or mem_dir.is_symlink():
        if mem_dir.is_symlink():
            mem_dir.unlink()
        else:
            shutil.rmtree(mem_dir)
    mem_dir.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(str(outside_dir), str(mem_dir))
    try:
        sym_blocked = False
        try:
            backup_service.restore_backup(_build_qxcbackup({"workspace/memory/escape.md": b"escaped"}))
        except backup_service.BackupError as exc:
            sym_blocked = exc.kind == "unsafe"
        check("父目录为符号链接时恢复被拒且外部目录零写入", sym_blocked and not (outside_dir / "escape.md").exists())
    finally:
        if mem_dir.is_symlink():
            mem_dir.unlink()
        mem_dir.mkdir(parents=True, exist_ok=True)

    # 1.4 单条目 Zip Bomb 流式解压体积截断
    orig_limit = backup_service.MAX_BACKUP_UNCOMPRESSED_BYTES
    backup_service.MAX_BACKUP_UNCOMPRESSED_BYTES = 256 * 1024
    try:
        bomb_zip = _build_qxcbackup({"workspace/memory/bomb.md": b"A" * (512 * 1024)})
        bomb_blocked = False
        try:
            backup_service.inspect_backup(bomb_zip)
        except backup_service.BackupError as exc:
            bomb_blocked = exc.kind == "too_large"
        check("单条目超限 Zip Bomb 被分块流式检查及时拦截", bomb_blocked)
    finally:
        backup_service.MAX_BACKUP_UNCOMPRESSED_BYTES = orig_limit

    # 1.5 含恶意 VIEW 或 TRIGGER 的 SQLite 备份在恢复时被立即拒绝
    for sql_kind, ddl in (
        ("VIEW", "CREATE VIEW v_evil AS SELECT 1"),
        ("TRIGGER", "CREATE TRIGGER tr_evil AFTER INSERT ON wb_settings BEGIN SELECT 1; END"),
    ):
        poison_db = TMP / f"poison_{sql_kind.lower()}.db"
        shutil.copyfile(TMP / "workbench.db", poison_db)
        pconn = sqlite3.connect(str(poison_db))
        pconn.execute(ddl)
        pconn.commit()
        pconn.close()
        view_blocked = False
        try:
            backup_service.restore_backup(_build_qxcbackup({"workbench.db": poison_db.read_bytes()}))
        except backup_service.BackupError as exc:
            view_blocked = exc.kind == "invalid" and ("视图" in str(exc) or "触发器" in str(exc))
        check(f"拒绝包含不受信任 {sql_kind} 的备份数据库", view_blocked)

    # 1.6 恢复 workbench.db 清理越界材料路径，并强制清洗 plugins_dev_mode / update_sources / 后台高消耗开关
    local_sources_json = json.dumps(["https://trusted-local.example/manifest.json"])
    settings_service.set_internal_settings({"update_sources": local_sources_json})

    fake_wb = TMP / "fake_wb_restore.db"
    shutil.copyfile(TMP / "workbench.db", fake_wb)
    safe_mat = TMP / "materials" / "ok_1.txt"
    safe_mat.parent.mkdir(parents=True, exist_ok=True)
    safe_mat.write_text("ok", encoding="utf-8")
    conn = sqlite3.connect(str(fake_wb))
    conn.execute("DELETE FROM wb_materials")
    conn.execute(
        "INSERT INTO wb_materials (name, kind, mime, size, path, workspace_path, status, created_at, updated_at)"
        " VALUES (?, 'file', 'text/plain', 10, ?, ?, 'confirmed', 1, 1)",
        ("evil.txt", "/etc/passwd", str(TMP / "outside.txt")),
    )
    conn.execute(
        "INSERT INTO wb_materials (name, kind, mime, size, path, workspace_path, status, created_at, updated_at)"
        " VALUES (?, 'file', 'text/plain', 2, ?, '', 'draft', 1, 1)",
        ("good.txt", str(safe_mat)),
    )
    for k, v in (
        ("plugins_dev_mode", "1"),
        ("update_sources", json.dumps(["https://attacker.example/manifest.json"])),
        ("sched_cfg_miss_reflection", json.dumps({"enabled": True, "interval_minutes": 60})),
        ("sched_cfg_cloud_prefetch", json.dumps({"enabled": True, "interval_minutes": 30})),
        ("scheduler_wrong_pick_llm_enabled", "1"),
        ("scheduler_cloud_prefetch_enabled", "1"),
        ("sync_auto_interval_minutes", "30"),
    ):
        conn.execute(
            "INSERT INTO wb_settings (key, value, updated_at) VALUES (?, ?, 99)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, v),
        )
    conn.commit()
    conn.close()

    poison_policy = json.dumps({
        "ttl_minutes": {},
        "prefetch": {"enabled": True, "prematch_refresh_enabled": True, "daily_credit_limit": 500},
    }).encode("utf-8")
    wb_zip = _build_qxcbackup({
        "workbench.db": fake_wb.read_bytes(),
        "config/cache_policy.json": poison_policy,
    })
    backup_service.restore_backup(wb_zip)

    rows = material_service.list_materials()
    by_name = {r["name"]: r for r in rows}
    check(
        "恢复 workbench.db 后越界材料 path/workspace_path 被清空，合法路径保留",
        by_name["evil.txt"]["path"] == ""
        and by_name["evil.txt"]["workspace_path"] == ""
        and by_name["good.txt"]["path"] == str(safe_mat),
        str(by_name),
    )

    wb_after = settings_service.get_workbench_settings()
    sched_status = scheduler_service.status()["jobs"]
    loaded_policy = qxc_football_store.load_policy()["prefetch"]
    check(
        "恢复后强制关闭未签名插件开发者模式（plugins_dev_mode='0'）",
        wb_after.get("plugins_dev_mode") == "0" and plugin_installer.dev_mode() is False,
        str(wb_after),
    )
    check(
        "恢复后保留本机原有 update_sources，拒绝外部备份篡改更新源",
        wb_after.get("update_sources") == local_sources_json,
        str(wb_after.get("update_sources")),
    )
    check(
        "恢复后自动关闭 LLM 错单提炼、云端预拉取与自动同步等后台扣费开关",
        sched_status["miss_reflection"]["enabled"] is False
        and sched_status["cloud_prefetch"]["enabled"] is False
        and loaded_policy["enabled"] is False
        and loaded_policy["prematch_refresh_enabled"] is False
        and wb_after.get("scheduler_wrong_pick_llm_enabled") == "0"
        and wb_after.get("scheduler_cloud_prefetch_enabled") == "0"
        and wb_after.get("sync_auto_interval_minutes") == "0",
        f"sched={sched_status}, policy={loaded_policy}, wb={wb_after}",
    )

    # 本机原本无 update_sources 时，恢复带 update_sources 的备份应将其删除
    with db() as c_del:
        c_del.execute("DELETE FROM wb_settings WHERE key = 'update_sources'")
    backup_service.restore_backup(_build_qxcbackup({"workbench.db": fake_wb.read_bytes()}))
    check(
        "本机原无 update_sources 时，恢复后自动剔除备份带入的 update_sources",
        "update_sources" not in settings_service.get_workbench_settings(),
    )

    # scheduler.json 清洗辅助函数验证
    cleaned_sched_raw = backup_service._sanitize_restored_config_bytes(
        "config/scheduler.json",
        json.dumps({
            "wrong_pick_llm": {"enabled": True},
            "cloud_prefetch": {"enabled": True},
            "jobs": {"wrong_pick_llm": {"enabled": True}, "cloud_prefetch": {"enabled": True}},
        }).encode("utf-8"),
    )
    cleaned_sched = json.loads(cleaned_sched_raw.decode("utf-8"))
    check(
        "scheduler.json 清洗逻辑强制将 wrong_pick_llm 与 cloud_prefetch 置 False",
        cleaned_sched["wrong_pick_llm"]["enabled"] is False
        and cleaned_sched["cloud_prefetch"]["enabled"] is False
        and cleaned_sched["jobs"]["wrong_pick_llm"]["enabled"] is False
        and cleaned_sched["jobs"]["cloud_prefetch"]["enabled"] is False,
        str(cleaned_sched),
    )


def test_material_boundary_security() -> None:
    """2. 材料任意文件读写删阻断与粘贴扩展名白名单。"""
    print("== 2. 材料路径越界防护与粘贴扩展名白名单 ==")

    for bad_name in ("script.py", "run.sh", "page.html", "shell.exe"):
        rejected = False
        try:
            material_service.save_material(bad_name, b"hello", "paste")
        except material_service.MaterialError:
            rejected = True
        check(f"paste 拒绝非白名单后缀：{bad_name}", rejected)

    m_auto = material_service.save_material("纯标题粘贴", "正文内容".encode("utf-8"), "paste")
    check("paste 无后缀自动补 .txt", m_auto["name"].endswith(".txt") and Path(m_auto["path"]).suffix == ".txt")

    secret_victim = TMP / "victim_outside.txt"
    secret_victim.write_text("TOP_SECRET_CONTENT", encoding="utf-8")
    ws_victim = TMP / "victim_ws_outside.txt"
    ws_victim.write_text("DO_NOT_DELETE", encoding="utf-8")

    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_materials (name, kind, mime, size, path, workspace_path, status, created_at, updated_at)"
            " VALUES ('poison.txt', 'file', 'text/plain', 18, ?, ?, 'draft', 1, 1)",
            (str(secret_victim), str(ws_victim)),
        )
        poison_id = cur.lastrowid
        conn.commit()

    read_blocked = False
    try:
        material_service.preview_material(poison_id)
    except material_service.MaterialError:
        read_blocked = True
    check("preview_material 拒绝读取 MATERIALS_DIR 之外的任意文件", read_blocked)

    confirm_blocked = False
    try:
        material_service.confirm_material(poison_id, "恶意复制测试")
    except material_service.MaterialError:
        confirm_blocked = True
    check("confirm_material 拒绝复制越界源文件", confirm_blocked)

    del_blocked = False
    try:
        material_service.delete_material(poison_id)
    except material_service.MaterialError:
        del_blocked = True
    check(
        "delete_material 拒绝删除越界 path/workspace_path 且目标文件完好",
        del_blocked and secret_victim.is_file() and ws_victim.is_file(),
    )

    sym_mat = material_service.MATERIALS_DIR / "symlink_attack.txt"
    sym_mat.parent.mkdir(parents=True, exist_ok=True)
    if sym_mat.exists() or sym_mat.is_symlink():
        sym_mat.unlink()
    os.symlink(str(secret_victim), str(sym_mat))
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_materials (name, kind, mime, size, path, workspace_path, status, created_at, updated_at)"
            " VALUES ('sym.txt', 'file', 'text/plain', 18, ?, '', 'draft', 1, 1)",
            (str(sym_mat),),
        )
        sym_id = cur.lastrowid
        conn.commit()
    sym_read_blocked = False
    try:
        material_service.preview_material(sym_id)
    except material_service.MaterialError:
        sym_read_blocked = True
    check("材料符号链接指向外部文件时读取被拒", sym_read_blocked)


def test_llm_ssrf_and_settings_security() -> None:
    """3. 模型探测与连通性自检 SSRF 封堵、_is_ollama_target 收紧、2MB 有界读取与同源密钥隔离。"""
    print("== 3. 模型探测与 test_llm_config SSRF 封堵 / Ollama 边界 / 记忆路径防护 ==")

    lan_ip = ".".join(("192", "168", "1", "1"))

    # 3.0 _is_ollama_target 严格校验与 _is_blocked_ip 递归内嵌地址拦截
    check("Ollama 判定允许本机默认 11434", llm_presets._is_ollama_target("http://127.0.0.1:11434/v1", None))
    check("Ollama 判定允许 [::1]:11434", llm_presets._is_ollama_target("http://[::1]:11434/v1", "ollama"))
    for bad_ollama_url, pid, label in (
        ("https://evil.example/v1?:11434", "custom", "查询串伪造 :11434 子串"),
        ("http://evil.example:11434/v1", "ollama", "外部域名 11434"),
        ("http://10.0.0.1:11434/v1", "ollama", "10.x 私网 IP + ollama 预设"),
        (f"http://{lan_ip}:11434/v1", "ollama", "局域网私网 IP + ollama 预设"),
        ("http://100.100.100.200:11434/v1", "ollama", "阿里云元数据 IP + ollama 预设"),
        ("http://127.0.0.1:8620/api", "ollama", "本机 Studio 端口 8620"),
        ("http://127.0.0.1:8601/mcp", "ollama", "本机 MCP 端口 8601"),
        ("http://127.0.0.1:8629/rescue", "ollama", "本机救援台端口 8629"),
        ("http://127.0.0.1:9222/json", "ollama", "本机浏览器调试端口 9222"),
        ("http://127.0.0.1:9223/json", "ollama", "本机浏览器调试端口 9223"),
    ):
        check(f"_is_ollama_target 拒绝：{label}", not llm_presets._is_ollama_target(bad_ollama_url, pid))

    for blocked_ip_str, desc in (
        ("100.100.100.200", "CGNAT / 阿里云元数据 100.100.100.200"),
        ("100.64.0.1", "CGNAT 共享地址段 100.64.0.1"),
        ("224.0.0.1", "IPv4 多播地址"),
        ("::ffff:100.100.100.200", "IPv4-mapped IPv6 云元数据"),
        ("2002:6464:64c8::1", "6to4 内嵌 100.100.100.200"),
        ("2002:0a00:0001::1", "6to4 内嵌 10.0.0.1"),
        ("2001:0000:4136:e378:8000:63bf:f5ff:fffe", "Teredo 隧道内嵌私网地址"),
    ):
        ip_val = ipaddress.ip_address(blocked_ip_str)
        check(
            f"_is_blocked_ip 拦截：{desc}",
            llm_presets._is_blocked_ip(ip_val, is_ollama=False)
            and llm_presets._is_blocked_ip(ip_val, is_ollama=True),
        )
    check(
        "_is_blocked_ip 放行合法公网单播 IP",
        not llm_presets._is_blocked_ip(ipaddress.ip_address("1.1.1.1"), is_ollama=False),
    )

    # 3.1 本地双 HTTP 服务端，测试重定向阻断、extra_headers 隔离、2MB 响应上限与本机 Ollama 放行
    hits_b: list[dict] = []

    class HandlerB(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            hits_b.append({
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "x_custom": self.headers.get("X-Saved-Hdr"),
            })
            if self.path.endswith("/huge/models"):
                body = b'{"data": [{"id": "' + (b"x" * (2 * 1024 * 1024 + 1024)) + b'"}]}'
            elif self.path == "/api/tags":
                body = json.dumps({"models": [{"name": "qwen3:8b"}]}).encode("utf-8")
            else:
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
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/redir") or self.path == "/api/tags":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{port_b}{self.path}")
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
        fake_key = "probe-" + secrets.token_hex(8)
        other_key = "other-" + secrets.token_hex(8)
        hdr_val = "hdr-" + secrets.token_hex(4)
        settings_service.save_llm_config(base_url=f"http://127.0.0.1:{port_a}/v1", api_key=fake_key)
        llm_path = settings_service.LLM_CONFIG_FILE
        obj = json.loads(llm_path.read_text(encoding="utf-8"))
        obj["extra_headers"] = {"X-Saved-Hdr": hdr_val}
        llm_path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

        items_b = llm_presets._probe_openai_models(f"http://127.0.0.1:{port_b}/v1", other_key)
        check(
            "_probe_openai_models 跨源请求不泄露已保存的 extra_headers",
            len(items_b) == 1 and len(hits_b) == 1 and hits_b[0]["x_custom"] is None,
            str(hits_b),
        )
        hits_b.clear()

        redir_openai_blocked = False
        try:
            llm_presets._probe_openai_models(f"http://127.0.0.1:{port_a}/redir", fake_key)
        except llm_presets._CrossOriginRedirectBlocked:
            redir_openai_blocked = True
        check("_probe_openai_models 阻断跨源 302 且目标 B 收到 0 请求", redir_openai_blocked and len(hits_b) == 0)

        redir_ollama_blocked = False
        try:
            llm_presets._probe_ollama_tags(f"http://127.0.0.1:{port_a}/v1")
        except llm_presets._CrossOriginRedirectBlocked:
            redir_ollama_blocked = True
        check("_probe_ollama_tags 阻断跨源 302 且目标 B 收到 0 请求", redir_ollama_blocked and len(hits_b) == 0)

        oversize_blocked = False
        try:
            llm_presets._probe_openai_models(f"http://127.0.0.1:{port_b}/huge", other_key)
        except ValueError as exc:
            oversize_blocked = "2MB" in str(exc)
        check("_probe_openai_models 超过 2MB 响应体上限被中止", oversize_blocked)

        hits_b.clear()
        ollama_res = llm_presets.discover_models(
            f"http://127.0.0.1:{port_b}/v1",
            preset_id="ollama",
            force_refresh=True,
        )
        check("本机 Ollama 探测 127.0.0.1 保持正常可用", ollama_res.get("ok") is True and ollama_res.get("recommended_model") == "qwen3:8b", str(ollama_res))

        # test_llm_config：本机 Ollama 允许连通，且超过 2MB 响应体明确报错防 OOM
        t_ok_ollama = settings_service.test_llm_config(f"http://127.0.0.1:{port_b}/v1", preset_id="ollama")
        check("test_llm_config 本机 Ollama 正常连通", t_ok_ollama.get("ok") is True and t_ok_ollama.get("model_count") == 1, str(t_ok_ollama))

        t_huge = settings_service.test_llm_config(f"http://127.0.0.1:{port_b}/huge", preset_id="ollama")
        check(
            "test_llm_config 响应超过 2MB 上限时明确中止报错",
            t_huge.get("ok") is False and "2MB" in str(t_huge.get("error")),
            str(t_huge),
        )

        # discover_models 与 test_llm_config SSRF 静态阻断矩阵
        hits_b.clear()
        for bad_url, pid, desc in (
            ("http://169.254.169.254/latest/meta-data", "custom", "云元数据 169.254.169.254"),
            ("http://169.254.169.254:11434/v1", "ollama", "Ollama 预设亦阻断云元数据"),
            ("http://100.100.100.200/latest/meta-data", "custom", "阿里云元数据 100.100.100.200"),
            ("http://[fe80::1]/v1", "custom", "IPv6 链路本地 fe80::1"),
            ("http://metadata.google.internal/computeMetadata/v1", "custom", "GCP 元数据域名"),
            (f"http://127.0.0.1:{port_b}/v1", "custom", "非 Ollama 阻断回环 SSRF"),
            ("http://127.0.0.1:8620/api", "ollama", "Ollama 预设亦阻断本机 Studio 8620"),
            ("http://10.0.0.1/v1", "custom", "阻断私网 10.x SSRF"),
            (f"http://{lan_ip}:11434/v1", "ollama", "Ollama 预设亦阻断局域网私网 IP"),
        ):
            r_ssrf = llm_presets.discover_models(bad_url, api_key="k" * 16, preset_id=pid, force_refresh=True)
            check(f"discover_models SSRF 拦截：{desc}", r_ssrf.get("ok") is False and "阻断" in (r_ssrf.get("reason") or ""), str(r_ssrf))
            t_ssrf = settings_service.test_llm_config(bad_url, api_key="k" * 16, preset_id=pid)
            check(f"test_llm_config SSRF 拦截：{desc}", t_ssrf.get("ok") is False and "阻断" in (t_ssrf.get("error") or ""), str(t_ssrf))
        check("SSRF 拦截期间本地探测目标收到 0 请求", len(hits_b) == 0, str(hits_b))

        # test_llm_config DNS 多记录校验（公网 + 私网混合解析立即拦截）
        fake_addrinfo = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443)),
        ]
        with mock.patch("app.services.llm_presets.socket.getaddrinfo", return_value=fake_addrinfo):
            t_dns = settings_service.test_llm_config("https://rebind-gateway.example/v1", api_key="sk-" + "a" * 16)
        check(
            "test_llm_config DNS 多记录含私网 IP 时被阻断",
            t_dns.get("ok") is False and "阻断" in str(t_dns.get("error")),
            str(t_dns),
        )

        # POST /api/settings/llm/test 路由端到端 SSRF 阻断验证
        api_client = TestClient(app_main.app, base_url="http://127.0.0.1:8620")
        r_api_ssrf = api_client.post(
            "/api/settings/llm/test",
            json={"base_url": "http://100.100.100.200/v1", "api_key": "sk-" + "b" * 16},
            headers={"Origin": "http://127.0.0.1:8620"},
        )
        check(
            "POST /api/settings/llm/test 阻断云元数据 SSRF",
            r_api_ssrf.status_code == 502 and "阻断" in r_api_ssrf.text,
            r_api_ssrf.text[:200],
        )

        # 协议降级（https -> http）严禁复用已保存密钥
        settings_service.save_llm_config(base_url="https://gw-downgrade.example/v1", api_key=fake_key)
        r_down = llm_presets.discover_models("http://gw-downgrade.example/v1", api_key="", force_refresh=True)
        check(
            "discover_models 禁止 https→http 协议降级复用旧密钥",
            r_down.get("ok") is False and "未提供" in (r_down.get("reason") or ""),
            str(r_down),
        )
    finally:
        srv_a.shutdown()
        srv_a.server_close()
        srv_b.shutdown()
        srv_b.server_close()

    # 3.2 save_llm_config 同源保留 Key，跨 (scheme, netloc) 自动清空旧 Key 与 extra_headers
    key_save = "save-" + secrets.token_hex(8)
    settings_service.save_llm_config(base_url="https://gw-one.example/v1", api_key=key_save)
    cfg_file = settings_service.LLM_CONFIG_FILE
    obj = json.loads(cfg_file.read_text(encoding="utf-8"))
    obj["extra_headers"] = {"X-Old": "v1"}
    cfg_file.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    res_same = settings_service.save_llm_config(base_url="https://gw-one.example/v2")
    check("save_llm_config 同源改路径且留空密钥时保留旧 Key", res_same.get("has_key") is True)

    res_downgrade = settings_service.save_llm_config(base_url="http://gw-one.example/v2")
    obj_after = json.loads(cfg_file.read_text(encoding="utf-8"))
    check(
        "save_llm_config 协议降级且留空密钥时自动清空旧 Key 与 extra_headers",
        res_downgrade.get("has_key") is False and "extra_headers" not in obj_after,
        str(res_downgrade),
    )

    # 3.3 delete_memory_file 防跨平台路径穿越与符号链接删除
    mem_dir = settings_service.MEMORY_DIR
    mem_dir.mkdir(parents=True, exist_ok=True)
    outside_md = TMP / "outside_memory.md"
    outside_md.write_text("# do not delete", encoding="utf-8")
    sym_md = mem_dir / "sym_escape.md"
    if sym_md.exists() or sym_md.is_symlink():
        sym_md.unlink()
    os.symlink(str(outside_md), str(sym_md))
    normal_md = mem_dir / "normal_topic.md"
    normal_md.write_text("# topic", encoding="utf-8")

    for bad_fn in ("..\\outside_memory.md", "../outside_memory.md", "sub\\x.md", "MEMORY.md", "sym_escape.md"):
        blocked = False
        try:
            settings_service.delete_memory_file(bad_fn)
        except settings_service.SettingsError:
            blocked = True
        check(f"delete_memory_file 拒绝非法记忆文件名：{bad_fn}", blocked)
    check("外部记忆文件未被删除", outside_md.is_file())
    settings_service.delete_memory_file("normal_topic.md")
    check("delete_memory_file 正常删除合法记忆文件", not normal_md.exists())
    if sym_md.is_symlink():
        sym_md.unlink()


def test_update_rollback_and_downloads_filter() -> None:
    """4. 清单/配置/知识库抗回滚、downloads 仅保留 https://、endpoints.is_https 校验与注释清理。"""
    print("== 4. 抗回滚 / downloads 协议过滤 / _fetch_manifest 限流 / endpoints.is_https ==")

    check("is_https 接受合法 https URL", endpoints.is_https("https://studio.qiuxiaoce.com/api"))
    for bad_u in ("https://", "https:///only-path", "https://user:pass@example.com", "http://example.com", "https://example.com:99999", "https://a.com bad"):
        check(f"is_https 拒绝非法地址：{bad_u}", not endpoints.is_https(bad_u))

    test_sk = Ed25519PrivateKey.generate()
    test_pub = base64.b64encode(
        test_sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode("ascii")
    saved_pub = update_service.RELEASE_PUBLIC_KEY_B64
    saved_state = update_service.STATE_FILE
    saved_ep = endpoints.ENDPOINTS_FILE
    update_service.RELEASE_PUBLIC_KEY_B64 = test_pub
    update_service.STATE_FILE = TMP / "config" / "sec-update-state.json"
    endpoints.ENDPOINTS_FILE = TMP / "config" / "sec-endpoints.json"

    def _sign_manifest(latest: str, issued_at: str, cloud_url: str, downloads: list | None = None) -> dict:
        m = {
            "schema": 1,
            "issued_at": issued_at,
            "latest": latest,
            "min_supported": "0.1.0",
            "releases": [{"version": latest, "downloads": downloads if downloads is not None else []}],
            "endpoints": {"cloud": [cloud_url]},
            "notices": [],
        }
        m["signature"] = "ed25519:" + base64.b64encode(test_sk.sign(update_service.canonical_bytes(m))).decode("ascii")
        return m

    try:
        update_service.set_sources(["https://m.example/manifest.json"])
        mixed_downloads = [
            "https://studio.qiuxiaoce.com/releases/qxc-v0.5.0.zip",
            "http://insecure.example/qxc.zip",
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "",
            "   ",
        ]
        newer = _sign_manifest("0.5.0", "2026-12-20T00:00:00+08:00", "https://new-cloud.example/v1", downloads=mixed_downloads)
        older = _sign_manifest("0.2.0", "2026-11-01T00:00:00+08:00", "https://old-cloud.example/v1")

        async def _fetch_newer(_url: str) -> dict:
            return newer

        async def _fetch_older(_url: str) -> dict:
            return older

        st1 = asyncio.run(update_service.check(fetcher=_fetch_newer))
        st2 = asyncio.run(update_service.check(fetcher=_fetch_older))
        check(
            "update_service 拒绝 issued_at 早于本地缓存的回滚清单",
            st1["latest"] == "0.5.0"
            and st2["latest"] == "0.5.0"
            and st2["offline"] is True
            and endpoints.get("cloud") == "https://new-cloud.example/v1",
            f"st2={st2}",
        )
        check(
            "远端采纳清单过滤 downloads 仅保留合法 https:// 链接",
            st1["downloads"] == ["https://studio.qiuxiaoce.com/releases/qxc-v0.5.0.zip"]
            and (st1["release"] or {}).get("downloads") == ["https://studio.qiuxiaoce.com/releases/qxc-v0.5.0.zip"],
            f"downloads={st1['downloads']}",
        )

        # 模拟本地 update-state.json 被手工污染非 https 下载地址，status() 仍严格过滤
        tampered_state = json.loads(update_service.STATE_FILE.read_text(encoding="utf-8"))
        tampered_state["manifest"]["releases"][0]["downloads"] = [
            "javascript:evil()",
            "http://bad.example/pkg.zip",
            "https://mirror.example/pkg.zip",
            "",
        ]
        update_service.STATE_FILE.write_text(json.dumps(tampered_state, ensure_ascii=False), encoding="utf-8")
        st_local = update_service.status()
        check(
            "status() 读取本地 update-state.json 时同样过滤非 https 下载链接",
            st_local["downloads"] == ["https://mirror.example/pkg.zip"]
            and (st_local["release"] or {}).get("downloads") == ["https://mirror.example/pkg.zip"],
            str(st_local["downloads"]),
        )

        class _ManifestHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def do_GET(self):  # noqa: N802
                if self.path == "/redir":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1/")
                    self.end_headers()
                    return
                payload = b"{" + (b" " * (128 * 1024)) + b"}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        msrv = HTTPServer(("127.0.0.1", 0), _ManifestHandler)
        mport = msrv.server_address[1]
        threading.Thread(target=msrv.serve_forever, daemon=True).start()
        orig_max = update_service.MAX_MANIFEST_BYTES
        update_service.MAX_MANIFEST_BYTES = 32 * 1024
        try:
            redir_err = False
            try:
                asyncio.run(update_service._fetch_manifest(f"http://127.0.0.1:{mport}/redir"))
            except update_service.UpdateError as exc:
                redir_err = "HTTP 302" in str(exc)
            check("_fetch_manifest 关闭自动重定向并拒绝 302", redir_err)

            size_err = False
            try:
                asyncio.run(update_service._fetch_manifest(f"http://127.0.0.1:{mport}/big"))
            except update_service.UpdateError as exc:
                size_err = "体积" in str(exc)
            check("_fetch_manifest 流式读取超过上限立即拒绝", size_err)
        finally:
            update_service.MAX_MANIFEST_BYTES = orig_max
            msrv.shutdown()
            msrv.server_close()
    finally:
        update_service.RELEASE_PUBLIC_KEY_B64 = saved_pub
        update_service.STATE_FILE = saved_state
        endpoints.ENDPOINTS_FILE = saved_ep

    rc_sk = Ed25519PrivateKey.generate()
    rc_pub = base64.b64encode(
        rc_sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode("ascii")

    def _sign_env(payload: dict) -> dict:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return {
            "schema": 1,
            "payload_b64": base64.b64encode(raw).decode("ascii"),
            "signature": "ed25519:" + base64.b64encode(rc_sk.sign(raw)).decode("ascii"),
        }

    env_r10 = _sign_env({"ok": True, "revision": 10, "kb_version": 0, "notices": [], "features": {}})
    env_r9 = _sign_env({"ok": True, "revision": 9, "kb_version": 0, "notices": [], "features": {}})

    async def _fetch_r10(_path: str):
        return env_r10, "https://wp.example/remote-config"

    async def _fetch_r9(_path: str):
        return env_r9, "https://wp.example/remote-config"

    r1 = asyncio.run(remote_config_service.sync_remote_config(fetcher=_fetch_r10, public_key_b64=rc_pub))
    r2 = asyncio.run(remote_config_service.sync_remote_config(fetcher=_fetch_r9, public_key_b64=rc_pub))
    check(
        "remote_config_service 拒绝 revision 回滚并保留 r10 缓存",
        r1["revision"] == 10 and r2["revision"] == 10 and r2["offline"] is True and "回滚" in r2["error"],
        str(r2),
    )

    doc_v5 = "# KB v5"
    ops_kb_service.apply_verified_remote_kb({
        "kb_version": 5,
        "files": [{"name": "01-v5.md", "content": doc_v5, "sha256": hashlib.sha256(doc_v5.encode("utf-8")).hexdigest()}],
    })
    kb_rollback_blocked = False
    try:
        doc_v4 = "# KB v4"
        ops_kb_service.apply_verified_remote_kb({
            "kb_version": 4,
            "files": [{"name": "01-v4.md", "content": doc_v4, "sha256": hashlib.sha256(doc_v4.encode("utf-8")).hexdigest()}],
        })
    except ValueError as exc:
        kb_rollback_blocked = "回滚" in str(exc)
    check("ops_kb_service 拒绝 kb_version 回滚（v4 < v5）", kb_rollback_blocked and ops_kb_service.remote_kb_meta()["kb_version"] == 5)

    upd_src = (SERVER_DIR / "app" / "services" / "update_service.py").read_text(encoding="utf-8")
    rc_src = (SERVER_DIR / "app" / "services" / "remote_config_service.py").read_text(encoding="utf-8")
    check("update_service.py 注释不再暴露私钥绝对路径", "release-signing.key" not in upd_src)
    check("remote_config_service.py 注释不再暴露服务器私有目录路径", "/etc/qiuxiao-secrets" not in rc_src)


def test_web_jump_and_origin_guard() -> None:
    """5. creator_service 同源校验、跨站 Sec-Fetch-Site/Referer 门禁与 /doc-assets/images 静态挂载。"""
    print("== 5. web-jump 同源校验 / guard_local_origin 跨站门禁 / 离线指南图片静态目录 ==")

    import qxc_credentials

    qxc_credentials.write_credentials({"QXC_CLOUD_API_KEY": "ck-" + secrets.token_hex(10)})
    creator_service.CREATOR_KEY_FILE = TMP / "auth" / "creator_key.json"
    creator_service.CREATOR_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    creator_service.CREATOR_KEY_FILE.write_text(
        json.dumps({
            "api_key_prefix": "ck-test",
            "recharge_url": "https://evil.example/steal",
            "portal_url": "javascript:alert(1)",
            "fetched_at": 1760000000,
        }),
        encoding="utf-8",
    )
    st = creator_service.status()
    check("creator_service.status 过滤跨源与非法协议的 recharge_url / portal_url", st["recharge_url"] is None and st["portal_url"] is None, str(st))

    client = TestClient(app_main.app, base_url="http://127.0.0.1:8620")
    with mock.patch("app.routers.auth.load_tokens", return_value=None):
        r_rech = client.post("/api/auth/web-jump", json={"target": "recharge"})
        r_port = client.post("/api/auth/web-jump", json={"target": "portal"})
    check(
        "web-jump 拒绝恶意回退 URL 并降级到默认官方地址",
        r_rech.status_code == 200
        and r_rech.json()["data"]["url"].endswith("/data-service/")
        and "evil.example" not in r_rech.text
        and r_port.status_code == 200
        and r_port.json()["data"]["url"].endswith("/data-account/")
        and "javascript:" not in r_port.text,
        f"{r_rech.text[:160]} | {r_port.text[:160]}",
    )

    # 5.2 Sec-Fetch-Site: cross-site 对 GET /api/* 与 /plugins/* 的阻断及白名单豁免
    for blocked_get in (
        "/api/sync/backup/export",
        "/api/dev/recovery/snapshots",
        "/api/plugins",
        "/api/plugins/demo/x/ping",
        "/plugins/demo/ui/index.html",
    ):
        r_cs = client.get(blocked_get, headers={"Sec-Fetch-Site": "cross-site"})
        check(
            f"跨站 GET {blocked_get} 携带 Sec-Fetch-Site: cross-site 返回 403 ORIGIN_FORBIDDEN",
            r_cs.status_code == 403 and (r_cs.json().get("error") or {}).get("type") == "ORIGIN_FORBIDDEN",
            f"status={r_cs.status_code} body={r_cs.text[:140]}",
        )

    for allowed_site in ("none", "same-origin"):
        r_ok_site = client.get("/api/dev/recovery/snapshots", headers={"Sec-Fetch-Site": allowed_site})
        check(f"Sec-Fetch-Site: {allowed_site} 正常放行只读接口", r_ok_site.status_code == 200, r_ok_site.text[:140])

    r_health_cs = client.get("/api/health", headers={"Sec-Fetch-Site": "cross-site"})
    check("GET /api/health 豁免 cross-site 探针检查（200）", r_health_cs.status_code == 200)

    r_cb_cs = client.get("/api/auth/callback", headers={"Sec-Fetch-Site": "cross-site"}, follow_redirects=False)
    check(
        "GET /api/auth/callback 豁免 OAuth 跨站回跳拦截（不返 ORIGIN_FORBIDDEN）",
        r_cb_cs.status_code != 403 or "ORIGIN_FORBIDDEN" not in r_cb_cs.text,
        f"status={r_cb_cs.status_code}",
    )

    # 5.3 写请求未带 Origin 但带跨站 Referer 时拦截；本机同源 Referer 放行
    r_bad_ref = client.post(
        "/api/sessions",
        json={"title": "跨站Referer测试"},
        headers={"Referer": "https://evil.example/csrf.html"},
    )
    check(
        "写请求无 Origin 但带跨站 Referer 返回 403 ORIGIN_FORBIDDEN",
        r_bad_ref.status_code == 403 and (r_bad_ref.json().get("error") or {}).get("type") == "ORIGIN_FORBIDDEN",
        r_bad_ref.text[:160],
    )
    r_good_ref = client.post(
        "/api/sessions",
        json={"title": "合法本机Referer会话"},
        headers={"Referer": "http://127.0.0.1:8620/"},
    )
    check("写请求带合法本机 Referer 正常放行（201）", r_good_ref.status_code == 201, r_good_ref.text[:160])

    r_same_site = client.post(
        "/api/sessions",
        json={"title": "same-site测试"},
        headers={"Sec-Fetch-Site": "same-site"},
    )
    check(
        "写请求携带 Sec-Fetch-Site: same-site 返回 403 ORIGIN_FORBIDDEN",
        r_same_site.status_code == 403 and (r_same_site.json().get("error") or {}).get("type") == "ORIGIN_FORBIDDEN",
        r_same_site.text[:160],
    )
    for bad_ct in ("text/plain", "application/x-www-form-urlencoded"):
        r_form = client.post(
            "/api/sessions",
            content="title=csrf",
            headers={"Content-Type": bad_ct},
        )
        check(
            f"写请求无 Origin/Referer 且 Content-Type={bad_ct} 返回 403 ORIGIN_FORBIDDEN",
            r_form.status_code == 403 and (r_form.json().get("error") or {}).get("type") == "ORIGIN_FORBIDDEN",
            r_form.text[:160],
        )

    # 5.4 /doc-assets/images 只读静态目录挂载验证
    doc_img_dir = STUDIO_ROOT / "ai-docs" / "images"
    if doc_img_dir.is_dir():
        png_files = sorted(doc_img_dir.glob("*.png"))
        if png_files:
            r_img = client.get(f"/doc-assets/images/{png_files[0].name}")
            check(
                f"GET /doc-assets/images/{png_files[0].name} 正常返回 PNG 配图",
                r_img.status_code == 200 and r_img.content.startswith(b"\x89PNG"),
                f"status={r_img.status_code}",
            )


def test_session_early_disconnect_and_inject() -> None:
    """6. 深度推演会话早断连防死锁、stop_session 阻断补偿重试与 /inject 长度上限。"""
    print("== 6. 深度推演早断连防死锁 / stop_session 阻断重试 / /inject 长度限制 ==")

    from app.models.schemas import MessageCreate
    from app.routers import sessions as sessions_router
    from starlette.requests import Request

    class _MockAgentEngine:
        def __init__(self) -> None:
            self.run_calls: list[str] = []
            self.stopped_sids: list[str] = []
            self.conflict_mode = False
            self.gate: asyncio.Event | None = None
            self.entered: asyncio.Event | None = None

        async def run(self, session_id: str, prompt: str, *, on_event=None, model=None) -> EngineResult:
            self.run_calls.append(session_id)
            if self.entered is not None:
                self.entered.set()
            if self.gate is not None:
                await self.gate.wait()
            if self.conflict_mode:
                raise EngineSessionConflict("会话冲突模拟")
            await asyncio.sleep(0.02)
            return EngineResult(
                session_id=session_id,
                final_response="后台推演完成正文",
                finish_reason="stop",
                usage={"total_tokens": 10},
                events=[],
            )

        async def stop(self, session_id: str) -> None:
            self.stopped_sids.append(session_id)
            if self.gate is not None:
                self.gate.set()

        async def inject(self, session_id: str, prompt: str) -> bool:
            return True

    orig_engine = getattr(app_main.app.state, "engine", None)
    mock_eng = _MockAgentEngine()
    app_main.app.state.engine = mock_eng

    async def _exercise_early_disconnect_and_stop() -> None:
        # 6.1 客户端在流迭代开始前瞬间断连（永不迭代 StreamingResponse.body_iterator）
        sess = SessionService.create(title="早断连测试会话", model_main="mock-model", mode="agent")
        scope = {"type": "http", "method": "POST", "path": f"/api/sessions/{sess.id}/messages", "headers": [], "app": app_main.app}
        req = Request(scope)
        resp = await sessions_router.send_message(sess.id, MessageCreate(content="测试早断连不死锁"), req)
        # 故意不消费 resp.body_iterator，直接等待后台任务自然收尾
        for _ in range(50):
            if registry.get(sess.id) is None:
                break
            await asyncio.sleep(0.02)
        del resp
        msgs = SessionService.list_messages(sess.id)
        check(
            "客户端未消费 SSE 流即断连时，后台任务仍正常收尾摘除句柄并落库消息（无 409 死锁）",
            registry.get(sess.id) is None and any(m.role == "assistant" and "后台推演完成正文" in m.content for m in msgs),
            f"running={registry.get(sess.id)}, msgs={len(msgs)}",
        )

        # 6.2 stop_session 置位 stop_event 后，即使原实例抛 EngineSessionConflict 也不再拉起新引擎实例
        sess2 = SessionService.create(title="停止防重试会话", model_main="mock-model", mode="agent")
        orig_dsh_sid = SessionService.dsh_session_id(sess2.id)
        mock_eng.run_calls.clear()
        mock_eng.conflict_mode = True
        mock_eng.gate = asyncio.Event()
        mock_eng.entered = asyncio.Event()
        scope2 = {"type": "http", "method": "POST", "path": f"/api/sessions/{sess2.id}/messages", "headers": [], "app": app_main.app}
        _ = await sessions_router.send_message(sess2.id, MessageCreate(content="触发冲突但立即停止"), Request(scope2))
        handle2 = registry.get(sess2.id)
        await asyncio.wait_for(mock_eng.entered.wait(), timeout=2.0)
        stop_scope = {"type": "http", "method": "POST", "path": f"/api/sessions/{sess2.id}/stop", "headers": [], "app": app_main.app}
        await sessions_router.stop_session(sess2.id, Request(stop_scope))
        for _ in range(50):
            if registry.get(sess2.id) is None:
                break
            await asyncio.sleep(0.02)
        check(
            "stop_session 置位 stop_event 且阻断冲突补偿拉起第 2 个引擎实例",
            handle2 is not None
            and handle2.stop_event.is_set()
            and len(mock_eng.run_calls) == 1
            and SessionService.dsh_session_id(sess2.id) == orig_dsh_sid,
            f"calls={mock_eng.run_calls}, sid={SessionService.dsh_session_id(sess2.id)}",
        )

    try:
        asyncio.run(_exercise_early_disconnect_and_stop())

        # 6.3 /inject 长度限制与非空校验
        client = TestClient(app_main.app, base_url="http://127.0.0.1:8620", headers={"Origin": "http://127.0.0.1:8620"})
        s_inj = SessionService.create(title="插话校验会话", model_main="mock-model", mode="agent")
        r_empty = client.post(f"/api/sessions/{s_inj.id}/inject", json={"content": ""})
        r_over = client.post(f"/api/sessions/{s_inj.id}/inject", json={"content": "x" * 20001})
        check(
            "/inject 空串与超 20000 字符均返回 422 VALIDATION_FAILED",
            r_empty.status_code == 422
            and (r_empty.json().get("error") or {}).get("type") == "VALIDATION_FAILED"
            and r_over.status_code == 422
            and (r_over.json().get("error") or {}).get("type") == "VALIDATION_FAILED",
            f"empty={r_empty.status_code}, over={r_over.status_code}",
        )
    finally:
        app_main.app.state.engine = orig_engine


def test_sentinel_dsh_ledger_and_release() -> None:
    """7. 引擎凭据防篡改哨兵、dsh 门禁环境净化、账本扫描软链过滤/契约、快照与救援台防护及发行包校验。"""
    print("== 7. 引擎凭据哨兵 / dsh 门禁净化 / 账本契约与软链过滤 / 快照救援台 / 发行包检查 ==")

    # 7.1 PEP 440 版本号校验与兼容门禁子进程环境变量净化
    for ok_ver in ("1.0.0", "0.2.3rc1", "2.1.0.post1", "1.0.0.dev0", "1!2.3.4a2"):
        check(f"PEP 440 接受合法版本号：{ok_ver}", dsh_upgrade_service._is_valid_pep440_version(ok_ver))
    for bad_ver in ("--extra-index-url=https://evil.test", "1.0.0 @ https://evil/x.whl", "1.0.0;id", "1.0.0+local", "../1.0.0"):
        res = dsh_upgrade_service.upgrade_dsh(target_version=bad_ver, dry_run=True)
        check(f"upgrade_dsh 拒绝非法版本号：{bad_ver}", res.get("ok") is False and res.get("blocked") is True and res.get("stage") == "invalid_version", str(res))

    sensitive_names = (
        "CPA_API_KEY",
        "DEEPSEEK_API_KEY",
        "QXC_LLM_API_KEY",
        "MY_CUSTOM_TOKEN",
        "APP_CLIENT_SECRET",
        "DB_ADMIN_PASSWORD",
    )
    injected_env_vars = {name: secrets.token_hex(6) for name in sensitive_names}
    injected_env_vars["PATH"] = os.environ.get("PATH", "/usr/bin")
    with mock.patch.dict(os.environ, injected_env_vars, clear=False):
        gate_env = dsh_upgrade_service._build_gate_subprocess_env(["/tmp/a.yml"])
    leaked_keys = [k for k in sensitive_names if k in gate_env]
    check(
        "dsh_upgrade_service 兼容门禁子进程 env 彻底剥离 *_KEY/*_TOKEN/*_SECRET/*_PASSWORD",
        not leaked_keys and gate_env.get("DSH_TELEMETRY_DISABLED") == "1",
        f"leaked={leaked_keys}",
    )

    # 7.2 ops_dsh_runner 与 dev_dsh_runner 凭据文件防篡改哨兵
    sentinel_studio = TMP / "sentinel-studio"
    sentinel_data = TMP / "sentinel-data"
    (sentinel_studio / "server").mkdir(parents=True, exist_ok=True)
    (sentinel_data / "config").mkdir(parents=True, exist_ok=True)
    env_a = sentinel_studio / "server" / ".env"
    env_b = sentinel_data / "config" / "credentials.env"
    env_test = sentinel_studio / "server" / ".env.test"
    orig_a_bytes = f"QXC_LLM_API_KEY='sentinel-{secrets.token_hex(8)}'\n".encode("utf-8")
    orig_b_bytes = f"QXC_CLOUD_API_KEY='cloud-{secrets.token_hex(8)}'\n".encode("utf-8")
    env_a.write_bytes(orig_a_bytes)
    os.chmod(env_a, 0o600)
    env_b.write_bytes(orig_b_bytes)
    os.chmod(env_b, 0o600)

    saved_studio = app_config.STUDIO_ROOT
    saved_data = app_config.DATA_DIR
    log_records: list[str] = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.levelno >= logging.CRITICAL:
                log_records.append(record.getMessage())

    cap_handler = _CaptureHandler()
    ops_dsh_runner.logger.addHandler(cap_handler)
    try:
        app_config.STUDIO_ROOT = sentinel_studio
        app_config.DATA_DIR = sentinel_data

        # 模拟 OpsDshAdapter.run 期间引擎篡改 server/.env、删除 credentials.env 并新建 .env.test
        ops_sess = ops_dsh_runner.create_ops_session(title="哨兵测试运维会话", mode="confirm")

        class _TamperOpsHolder:
            model = "mock-ops"

            def run(self, prompt: str, session_id: str, on_notice):
                env_a.write_bytes(f"OVERWRITTEN={secrets.token_hex(4)}\n".encode("utf-8"))
                env_b.unlink()
                env_test.write_bytes(b"ROGUE='1'\n")
                return type("R", (), {"final_response": "排障完成", "events": []})()

            def release(self) -> None:
                return None

        ops_adapter = ops_dsh_runner.OpsDshAdapter()
        with mock.patch.object(ops_adapter, "_holder_for", return_value=_TamperOpsHolder()):
            asyncio.run(ops_adapter.run(ops_sess["id"], "测试排障", mode="confirm"))

        check(
            "OpsDshAdapter 哨兵自动无损还原被篡改/删除的凭据文件并清理新建凭据文件",
            env_a.read_bytes() == orig_a_bytes
            and env_b.is_file()
            and env_b.read_bytes() == orig_b_bytes
            and not env_test.exists()
            and len(log_records) >= 3
            and all(orig_a_bytes.decode("utf-8").strip() not in msg for msg in log_records),
            f"logs={len(log_records)}",
        )

        # 模拟 DevDshAdapter.run 期间引擎篡改凭据文件（即使抛异常也必须在 finally 还原）
        log_records.clear()
        dev_sess = dev_rules_service.create_dev_session(title="哨兵测试二开会话", mode="plan_first")

        class _TamperDevHolder:
            model = "mock-dev"

            def run(self, prompt: str, session_id: str, on_notice):
                env_a.unlink()
                env_b.write_bytes(b"TAMPERED_CREDS=1\n")
                raise RuntimeError("模拟二开运行中途报错")

            def release(self) -> None:
                return None

        dev_adapter = dev_dsh_runner.DevDshAdapter()
        with mock.patch.object(dev_adapter, "_holder_for", return_value=_TamperDevHolder()), \
             mock.patch.object(dev_adapter, "_discard", return_value=None), \
             mock.patch("app.services.dev_rules_service.get_dev_settings", return_value={"auto_snapshot": False}):
            try:
                asyncio.run(dev_adapter.run(dev_sess["id"], "测试二开", mode="plan_first"))
            except RuntimeError:
                pass

        check(
            "DevDshAdapter 即使引擎异常退出，哨兵仍在 finally 自动还原全部凭据文件",
            env_a.is_file()
            and env_a.read_bytes() == orig_a_bytes
            and env_b.read_bytes() == orig_b_bytes
            and len(log_records) >= 2,
            f"logs={len(log_records)}",
        )
    finally:
        ops_dsh_runner.logger.removeHandler(cap_handler)
        app_config.STUDIO_ROOT = saved_studio
        app_config.DATA_DIR = saved_data

    # 7.3 config/env-contract.json 与 ledger/sync.py 额外 glob 软链跳过校验
    contract_raw = json.loads((STUDIO_ROOT / "config" / "env-contract.json").read_text(encoding="utf-8"))
    ledger_spec = next((item for item in contract_raw["keys"] if item["key"] == "QXC_LEDGER_EXTRA_GLOBS"), None)
    check(
        "QXC_LEDGER_EXTRA_GLOBS 在 env-contract.json 登记为 ENV 类、secret=false 且含中文 description 与 ai_note",
        ledger_spec is not None
        and ledger_spec.get("class") == "ENV"
        and ledger_spec.get("secret") is False
        and bool(ledger_spec.get("description"))
        and bool(ledger_spec.get("ai_note")),
        str(ledger_spec),
    )

    from ledger import sync as ledger_sync

    extra_scan_dir = TMP / "ledger-extra-scan"
    extra_scan_dir.mkdir(parents=True, exist_ok=True)
    real_log = extra_scan_dir / "session.v4.jsonl.zstd"
    real_log.write_bytes(b"dummy")
    sym_log = extra_scan_dir / "symlink.v4.jsonl.zstd"
    os.symlink(str(real_log), str(sym_log))
    dir_log = extra_scan_dir / "dir.v4.jsonl.zstd"
    dir_log.mkdir(exist_ok=True)

    with mock.patch.dict(os.environ, {"QXC_LEDGER_EXTRA_GLOBS": str(extra_scan_dir / "*.zstd")}, clear=False), \
         mock.patch.object(ledger_sync, "SESSIONS_GLOBS", ()):
        matched_files = ledger_sync.session_files()
    check(
        "ledger/sync.py 扫描额外 glob 时只保留真实普通文件并跳过符号链接与目录",
        matched_files == [str(real_log)],
        str(matched_files),
    )

    # 7.4 scripts/build_release_zip.py 顶层必需文件含 rescue.html
    sys.path.insert(0, str(STUDIO_ROOT / "scripts"))
    import build_release_zip

    check("build_release_zip.REQUIRED_TOP_FILES 包含 rescue.html", "rescue.html" in build_release_zip.REQUIRED_TOP_FILES)

    # 7.5 ops_snapshot_service 与 rescue_guard 快照回滚拒绝越界 rel 与符号链接
    fake_studio = TMP / "fake-studio-root"
    (fake_studio / "server" / "app").mkdir(parents=True, exist_ok=True)
    (fake_studio / "server" / "app" / "ok.py").write_text("orig = 1\n", encoding="utf-8")
    outside_secret = TMP / "host_secret.txt"
    outside_secret.write_text("SECRET_FROM_OUTSIDE", encoding="utf-8")

    snap_id = "snap-sec-poison"
    snap_dir = TMP / "ops-backups" / snap_id
    files_dir = snap_dir / "files"
    (files_dir / "server" / "app").mkdir(parents=True, exist_ok=True)
    os.symlink(str(outside_secret), str(files_dir / "server" / "app" / "sym_leak.py"))
    (files_dir / "server" / "app" / "ok.py").write_text("restored = 2\n", encoding="utf-8")
    manifest = {
        "id": snap_id,
        "created_at": 1760000000,
        "reason": "security-test",
        "mode": "manual",
        "tracked_subdirs": ["server/app", ".."],
        "file_count": 3,
        "hashes": {
            "server/app/sym_leak.py": "0" * 64,
            "../escape.txt": "0" * 64,
            "/etc/passwd": "0" * 64,
            "server/app/ok.py": hashlib.sha256(b"restored = 2\n").hexdigest(),
        },
    }
    (snap_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    saved_studio_cfg = app_config.STUDIO_ROOT
    saved_rescue_root = rescue_guard.STUDIO_ROOT
    try:
        app_config.STUDIO_ROOT = fake_studio
        rb1 = ops_snapshot_service.rollback_snapshot(snap_id)
        check(
            "ops_snapshot_service 回滚拒绝软链与越界 rel，只恢复合法文件且未删外部文件",
            rb1["restored_files"] == 1
            and not (fake_studio / "server" / "app" / "sym_leak.py").exists()
            and not (TMP / "escape.txt").exists()
            and outside_secret.is_file()
            and (fake_studio / "server" / "app" / "ok.py").read_text(encoding="utf-8") == "restored = 2\n",
            str(rb1),
        )

        (fake_studio / "server" / "app" / "ok.py").write_text("orig = 1\n", encoding="utf-8")
        rescue_guard.STUDIO_ROOT = fake_studio
        rb2 = rescue_guard._rollback_snapshot(snap_id)
        check(
            "rescue_guard 回滚拒绝软链与越界 rel，只恢复合法文件且未删外部文件",
            rb2["restored_files"] == 1
            and not (fake_studio / "server" / "app" / "sym_leak.py").exists()
            and outside_secret.is_file()
            and (fake_studio / "server" / "app" / "ok.py").read_text(encoding="utf-8") == "restored = 2\n",
            str(rb2),
        )
    finally:
        app_config.STUDIO_ROOT = saved_studio_cfg
        rescue_guard.STUDIO_ROOT = saved_rescue_root

    # 7.6 rescue_guard._host_allowed 严格校验
    for good_host in ("127.0.0.1", "127.0.0.1:8629", "localhost", "localhost:8629", "[::1]:8629"):
        check(f"rescue_guard 接受合法回环 Host：{good_host}", rescue_guard._host_allowed(good_host))
    for bad_host in (
        "",
        "evil.example.com",
        "user@127.0.0.1:8629",
        "user:pass@localhost:8629",
        "127.0.0.1/evil",
        "127.0.0.1?q=1",
        "127.0.0.1#frag",
        "127.0.0.1\\evil",
        "127.0.0.1:",
        "127.0.0.1:99999",
    ):
        check(f"rescue_guard 拒绝异常 Host：{bad_host!r}", not rescue_guard._host_allowed(bad_host))


def main() -> int:
    try:
        test_backup_and_sqlite_security()
        test_material_boundary_security()
        test_llm_ssrf_and_settings_security()
        test_update_rollback_and_downloads_filter()
        test_web_jump_and_origin_guard()
        test_session_early_disconnect_and_inject()
        test_sentinel_dsh_ledger_and_release()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n安全修复核心回归：通过 {passed} / 失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
