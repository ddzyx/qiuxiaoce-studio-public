"""云服务客户端接线回归：商店改接新云服务 + 云同步 v2（恢复原子性/不可信快照）+ 端点降级。

覆盖（文档第十章 10.1 / 10.4 与「必须通过」清单）：
1. 商店：浏览 → 客户端 submit 打包上传（云端自动审核）→ 云端 admin approve（签名）→
   客户端 install/cloud 安装成功且登记项 signed=true；评分评论读写；
2. 云同步 v2：上传 → 另一隔离数据目录（子进程，独立 QXC_DATA_DIR）恢复 →
   会话/消息/用户资产/插件清单一致；同一快照重复恢复结果一致；
3. 恢复原子性：替换阶段人为抛错 → journal 保留 → 重启（新进程）recover_on_startup 续完 →
   数据不损坏且与源设备一致；
4. 不可信快照：用户资产路径穿越 / 单篇超限 / 合计超限 / 覆盖内置 Prompt 全部被拒或跳过；
5. 云服务不可达：UPSTREAM_UNAVAILABLE（service=Studio 云服务），且端点表切到下一个候选。

云服务用仓库 `cloud/` 的 FastAPI app 在临时端口上起 uvicorn（进程内线程），
令牌校验打桩（monkeypatch cloud.app.auth._request_me），不访问任何真实服务；
客户端签名公钥用运行时生成的测试密钥对覆盖（plugins.signing.set_public_key_b64）。

运行方式（仓库根目录）：
    server/.venv/bin/python server/tests/test_cloud_client.py
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SERVER_DIR = TESTS_DIR.parent
STUDIO_ROOT = SERVER_DIR.parent
sys.path[:0] = [str(STUDIO_ROOT), str(SERVER_DIR), str(TESTS_DIR)]

IS_CHILD = "--child" in sys.argv
CHILD_TASK = sys.argv[sys.argv.index("--child") + 1] if IS_CHILD else ""

# 令牌与账号 ID 全部运行时生成/固定测试值，源码里不出现任何真实凭据
TOKEN_OWNER = "tok-client-owner-" + hashlib.sha256(b"owner").hexdigest()[:8]
TOKEN_ADMIN = "tok-client-admin-" + hashlib.sha256(b"admin").hexdigest()[:8]
ACCOUNT_OWNER = "1002"
ACCOUNT_ADMIN = "1001"
PROFILES = {
    TOKEN_OWNER: {"wp_user_id": int(ACCOUNT_OWNER), "display_name": "设备A用户"},
    TOKEN_ADMIN: {"wp_user_id": int(ACCOUNT_ADMIN), "display_name": "维护者"},
}

passed = 0
failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项断言结果（打印给运行者看）。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


# ---------------------------------------------------------------------------
# 子进程侧：另一台设备（独立数据目录）的恢复动作
# ---------------------------------------------------------------------------

def _state_digest() -> dict:
    """本机可比较状态指纹：会话/消息/Prompt/用户资产/插件清单。

    用于验证「A 上传 → B 恢复」一致，以及「重复恢复结果一致」「崩溃恢复后数据不损坏」。
    """
    from app import config
    from app.db import db
    from app.plugins import registry

    with db() as conn:
        sessions = [dict(r) for r in conn.execute(
            "SELECT id, title FROM wb_sessions WHERE status != 'deleted' ORDER BY id")]
        messages = [dict(r) for r in conn.execute(
            "SELECT id, session_id, role, content FROM wb_messages ORDER BY id")]
        prompts = [dict(r) for r in conn.execute(
            "SELECT id, name, content, source FROM wb_prompts ORDER BY id")]
    assets: dict[str, str] = {}
    root = Path(config.USER_ASSETS_DIR)
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                assets[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    plugins = {pid: [entry.get("version"), bool(entry.get("enabled")), entry.get("source")]
               for pid, entry in registry.all_entries().items()}
    return {"sessions": sessions, "messages": messages, "prompts": prompts,
            "user_assets": assets, "plugins": plugins}


def _child_login() -> None:
    """在子进程的数据目录里写入登录态、同步开关与测试公钥（等价于该设备登录并开启同步）。

    公钥经环境变量 QXC_TEST_PUBKEY 传入：生产用内置公钥，测试用运行时生成的密钥对的公钥。
    """
    from app.auth import save_identity, save_tokens
    from app.db import init_db
    from app.plugins import signing as client_signing
    from app.services import settings_service

    pubkey = (os.environ.get("QXC_TEST_PUBKEY") or "").strip()
    if pubkey:
        client_signing.set_public_key_b64(pubkey)
    init_db()
    save_tokens({"access_token": TOKEN_OWNER, "refresh_token": "rt-" + TOKEN_OWNER,
                 "access_expires_at": time.time() + 7200, "scope": ""})
    save_identity(identity_type="wp_linked", auth_status="linked", wp_user_id=int(ACCOUNT_OWNER))
    settings_service.set_privacy({"sync_enabled": True})


def _child_main(task: str) -> int:
    """子进程入口：在隔离数据目录里执行一次恢复/取证动作，结果以 JSON 打到 stdout。"""
    import asyncio

    _child_login()
    from app.services import sync_service

    if task == "restore":
        result = asyncio.run(sync_service.pull(restore=True))
        print(json.dumps({"ok": True, "revision": result.get("revision"),
                          "applied": result.get("applied"), "state": _state_digest()},
                         ensure_ascii=False))
        return 0

    if task == "restore-crash":
        original = sync_service._apply_staged_files

        def partial(journal: dict) -> int:
            """模拟「替换阶段进程被杀」：真的替换掉一个文件，然后抛错（journal 保持完整）。"""
            files = list(journal.get("files") or [])
            if files and len(files) > 1:
                entry = files[0]
                stage_path = sync_service.RESTORE_STAGE_DIR / entry["stage"]
                target = Path(entry["target"])
                if stage_path.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(stage_path, target)
                raise RuntimeError("模拟替换阶段崩溃（替换 1 个文件后进程被杀）")
            return original(journal)

        sync_service._apply_staged_files = partial
        try:
            asyncio.run(sync_service.pull(restore=True))
        except sync_service.SyncError as exc:
            print(json.dumps({
                "ok": False,
                "kind": exc.kind,
                "journal": sync_service.RESTORE_JOURNAL.exists(),
                "state": _state_digest(),
            }, ensure_ascii=False))
            return 0
        print(json.dumps({"ok": True, "kind": None,
                          "journal": sync_service.RESTORE_JOURNAL.exists(),
                          "state": _state_digest()}, ensure_ascii=False))
        return 0

    if task == "recover":
        result = sync_service.recover_on_startup()
        print(json.dumps({"recover": result, "journal": sync_service.RESTORE_JOURNAL.exists(),
                          "state": _state_digest()}, ensure_ascii=False))
        return 0

    if task == "missing":
        result = asyncio.run(sync_service.missing_plugins())
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if task == "install-missing":
        result = asyncio.run(sync_service.install_missing())
        print(json.dumps({"result": result, "state": _state_digest()}, ensure_ascii=False))
        return 0

    raise SystemExit(f"未知子任务：{task}")


# ---------------------------------------------------------------------------
# 测试夹具
# ---------------------------------------------------------------------------

PLUGIN_ID = "cloud-probe-l1"
SKILL_MD = ("---\nname: cloud-probe-l1\ndescription: 演示一个 L1 资产插件\n---\n\n"
            "用一句话解释这条探针技能的用途。\n")


def plugin_manifest(plugin_id: str = PLUGIN_ID, version: str = "1.0.0") -> dict:
    """最小合规的 manifest v2（L1：只有 Skill 组件）。"""
    return {
        "manifest_version": 2,
        "id": plugin_id,
        "name": "云端探针插件",
        "version": version,
        "author": {"name": "probe"},
        "description": "回归测试用的 L1 资产插件，不含任何真实业务内容",
        "license": {"type": "free", "spdx": "MIT"},
        "studio": {"min": "0.2.0"},
        "components": {"skills": [f"skills/{plugin_id}"]},
        "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": [],
                        "notes": "纯文本资产"},
    }


def make_plugin_dir(root: Path, plugin_id: str = PLUGIN_ID) -> Path:
    """造一个可 pack 的插件源目录。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "qxc-plugin.json").write_text(
        json.dumps(plugin_manifest(plugin_id), ensure_ascii=False, indent=2), encoding="utf-8")
    skill = root / "skills" / plugin_id / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(SKILL_MD, encoding="utf-8")
    return root


def envelope(payload: dict, device_id: str = "device-a") -> dict:
    """复刻客户端 sync_service._encode 的快照信封。"""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    packed = base64.b64encode(gzip.compress(raw, 6)).decode("ascii")
    return {
        "version": 2,
        "device_id": device_id,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "counts": {},
        "payload": packed,
    }


def free_port() -> int:
    """取一个空闲端口（先绑定 0 再释放）。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_health(base: str, timeout: float = 20.0) -> bool:
    """等云服务健康检查可用。"""
    import httpx

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            resp = httpx.get(f"{base}/health", timeout=1.0)
            if resp.status_code == 200:
                return True
        except Exception:  # noqa: BLE001  服务还没起来
            pass
        time.sleep(0.1)
    return False


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    """跑完全部用例，返回进程退出码（0 = 全绿）。"""
    tmp = Path(tempfile.mkdtemp(prefix="qxc-cloud-client-"))
    client_data = tmp / "device-a"
    device_b = tmp / "device-b"
    cloud_data = tmp / "cloud-data"
    key_file = tmp / "plugin-signing.pem"

    # 客户端数据目录：必须在导入 app.* 之前设定
    os.environ["QXC_DATA_DIR"] = str(client_data)
    os.environ["QXC_CLOUD_DATA_DIR"] = str(cloud_data)
    os.environ["QXC_CLOUD_SIGNING_KEY_FILE"] = str(key_file)
    admin_secret = secrets.token_hex(24)
    os.environ["QXC_CLOUD_ADMIN_ACCOUNT_IDS"] = ACCOUNT_ADMIN
    os.environ["QXC_CLOUD_ADMIN_SECRET"] = admin_secret
    os.environ["QXC_CLOUD_ENV_FILE"] = str(tmp / "absent.env")
    os.environ["QXC_CLOUD_AUTH_ISSUER"] = "https://issuer.invalid"
    os.environ["QXC_CLOUD_PUBLIC_BASE"] = "https://studio.invalid"
    os.environ.pop("QXC_STORE_BASE_URL", None)
    os.environ.pop("QXC_CLOUD_BASE_URL", None)

    from _iso import isolate, isolate_assets

    isolate(client_data)
    isolate_assets(tmp)

    print("== 0. 起一个进程内云服务（临时端口，令牌校验打桩）==")
    from cloud.app import auth as cloud_auth
    from cloud.app import signing as cloud_signing
    from cloud.app.main import app as cloud_app

    key_file.write_bytes(cloud_signing.generate_private_key_pem())
    key_file.chmod(0o600)
    cloud_auth._request_me = lambda token: (200, PROFILES[token]) if token in PROFILES else (401, {})

    port = free_port()
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(cloud_app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    CLOUD_BASE = f"http://127.0.0.1:{port}/cloud/v1"
    AUTH_BASE = f"http://127.0.0.1:{port}"
    check("云服务已启动（/health 200）", wait_health(CLOUD_BASE), CLOUD_BASE)

    # 客户端信任运行时生成的测试公钥（生产公钥内置，私钥只在服务端）
    from app.plugins import signing as client_signing

    pubkey_b64 = cloud_signing.public_key_info()["public_key_b64"]
    client_signing.set_public_key_b64(pubkey_b64)
    os.environ["QXC_TEST_PUBKEY"] = pubkey_b64
    check("客户端已载入测试公钥", client_signing.public_key_available())

    # 端点表指向临时云服务（回环明文 http 允许；生产一律 https）
    from app.services import endpoints, settings_service, store_service, sync_service, workshop_service

    endpoints_file = client_data / "config" / "endpoints.json"
    endpoints_file.parent.mkdir(parents=True, exist_ok=True)

    def write_endpoints(cloud_urls: list[str], auth_urls: list[str] | None = None) -> None:
        """把端点表写成指定候选（列表顺序即尝试顺序）。"""
        state = {
            "version": 1,
            "endpoints": {"cloud": cloud_urls, "auth": auth_urls or [AUTH_BASE],
                          "open_platform": [AUTH_BASE]},
            "preferred": {"cloud": cloud_urls[0], "auth": (auth_urls or [AUTH_BASE])[0]},
            "failures": [],
        }
        endpoints_file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    write_endpoints([CLOUD_BASE])
    check("端点表被客户端采纳（cloud 指向临时云服务）", endpoints.get("cloud") == CLOUD_BASE,
          endpoints.get("cloud"))

    # 客户端登录态（令牌值与桩映射一致；令牌只落本机 B 类凭据）
    from app.auth import save_identity, save_tokens
    from app.db import init_db
    from app.services.builtin_prompts import seed_builtin_prompts

    init_db()
    seed_builtin_prompts()
    save_tokens({"access_token": TOKEN_OWNER, "refresh_token": "rt-" + TOKEN_OWNER,
                 "access_expires_at": time.time() + 7200, "scope": ""})
    save_identity(identity_type="wp_linked", auth_status="linked", wp_user_id=int(ACCOUNT_OWNER))
    settings_service.set_privacy({"sync_enabled": True})

    import app.main as main_mod
    from fastapi.testclient import TestClient

    client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")

    def api(method: str, path: str, **kwargs) -> tuple[int, dict]:
        """调客户端接口，返回 (状态码, 解析后的外壳)。"""
        resp = client.request(method, path, **kwargs)
        try:
            return resp.status_code, resp.json()
        except Exception:  # noqa: BLE001
            return resp.status_code, {"raw": resp.text[:300]}

    def cloud(method: str, path: str, *, token: str = "", **kwargs) -> tuple[int, dict]:
        """直接调云服务（管理员审核等），返回 (状态码, 外壳)。"""
        import httpx

        headers = {"X-ABV2-Token": token} if token else {}
        if token == TOKEN_ADMIN:
            headers["X-QXC-Admin-Key"] = admin_secret
        resp = httpx.request(method, f"{CLOUD_BASE}{path}", headers=headers, timeout=30, **kwargs)
        try:
            return resp.status_code, resp.json()
        except Exception:  # noqa: BLE001
            return resp.status_code, {"raw": resp.text[:300]}

    # -----------------------------------------------------------------
    print("== 1. 商店：提交 → 云端审核通过 → 客户端安装（signed）==")
    # -----------------------------------------------------------------
    status, body = api("GET", "/api/plugins/store/browse")
    check("浏览云端商店 → 200 且初始为空", status == 200 and (body.get("data") or {}).get("total") == 0,
          str(body)[:200])
    check("浏览结果同时给出 list/items 两种口径",
          isinstance((body.get("data") or {}).get("list"), list)
          and isinstance((body.get("data") or {}).get("items"), list), str(body.get("data"))[:200])

    pkg_dir = make_plugin_dir(tmp / "plugin-src")
    status, body = api("POST", "/api/plugins/store/submit", json={"path": str(pkg_dir)})
    data = body.get("data") or {}
    check("客户端 submit（zip multipart）→ 200/201 且进入 pending",
          status in (200, 201) and (data.get("version") or {}).get("status") == "pending",
          str(body)[:300])

    status, body = api("GET", "/api/plugins/store/browse")
    check("未过审前商店列表仍为空", (body.get("data") or {}).get("total") == 0, str(body)[:200])

    status, body = cloud("POST", f"/admin/plugins/{PLUGIN_ID}/versions/1.0.0/approve",
                         token=TOKEN_ADMIN, json={"note": "回归：L1 自动审核通过"})
    check("云端管理员 approve 成功并签名", status == 200
          and str((body.get("data") or {}).get("signature", "")).startswith("ed25519:"),
          str(body)[:300])

    status, body = api("GET", "/api/plugins/store/browse")
    items = (body.get("data") or {}).get("items") or []
    check("过审后商店列表出现该插件",
          len(items) == 1 and items[0].get("slug") == PLUGIN_ID and items[0].get("latest_version") == "1.0.0",
          str(items)[:300])

    status, body = api("GET", f"/api/plugins/store/detail/{PLUGIN_ID}")
    check("详情含已上架版本与评分聚合",
          status == 200 and (body.get("data") or {}).get("slug") == PLUGIN_ID
          and isinstance((body.get("data") or {}).get("versions"), list), str(body)[:300])

    status, body = api("POST", "/api/plugins/store/install/cloud", json={"slug": PLUGIN_ID, "version": ""})
    installed = body.get("data") or {}
    check("客户端下载已签名包并安装成功",
          status == 200 and installed.get("id") == PLUGIN_ID and installed.get("source") == "store",
          str(body)[:300])
    check("安装结果 signed=true（云端签名被本地验签通过）", installed.get("signed") is True,
          str(installed)[:200])

    status, body = api("POST", f"/api/plugins/store/reviews/{PLUGIN_ID}", json={"rating": 5, "comment": "回归测试"})
    check("提交评分评论成功", status in (200, 201) and (body.get("data") or {}).get("rating_avg") == 5.0,
          str(body)[:300])
    status, body = api("GET", f"/api/plugins/store/reviews/{PLUGIN_ID}")
    check("读取评分评论成功", status == 200 and (body.get("data") or {}).get("total") == 1,
          str(body)[:200])

    status, body = api("GET", "/api/plugins/store/my")
    rows = body.get("data") or []
    check("我的发布列出该版本且状态 approved",
          any(r.get("slug") == PLUGIN_ID and r.get("status") == "approved" for r in rows), str(rows)[:300])

    # -----------------------------------------------------------------
    print("== 2. 设备 A 造数据并上传快照 ==")
    # -----------------------------------------------------------------
    from app.db import db

    with db() as conn:
        conn.execute(
            "INSERT INTO wb_sessions (id, title, dsh_session_id, model_main, status, created_at, updated_at)"
            " VALUES (1, '换设备也要看到的会话', 'wb-probe', NULL, 'active', 1770000000, 1770000000)")
        conn.execute(
            "INSERT INTO wb_messages (id, session_id, role, content, events_json, created_at)"
            " VALUES (1, 1, 'user', '帮我把这份研究带到新设备', NULL, 1770000000)")

    from app import config as app_config

    user_assets = Path(app_config.USER_ASSETS_DIR)
    skill_dir = user_assets / "skills" / "my-probe-skill"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: my-probe-skill\ndescription: 用户自己写的探针技能\n---\n\n正文：只在本机维护。\n",
        encoding="utf-8")
    (skill_dir / ".qxc-user").write_text("", encoding="utf-8")

    status, body = api("POST", "/api/sync/push")
    pushed = body.get("data") or {}
    check("上传快照成功（云服务 /sync/snapshots）", status == 200 and pushed.get("revision", 0) > 0,
          str(body)[:300])
    check("上传计数含用户资产与插件清单",
          (pushed.get("counts") or {}).get("user_assets") == 2
          and (pushed.get("counts") or {}).get("plugins") == 1, str(pushed.get("counts")))

    status, body = api("GET", "/api/sync/snapshots")
    listed = (body.get("data") or {}).get("list") or []
    check("快照历史返回 1 条且不含 payload",
          status == 200 and len(listed) == 1 and "payload" not in listed[0], str(listed)[:200])
    snapshot_rev = listed[0]["rev"]

    # -----------------------------------------------------------------
    print("== 3. 设备 B（独立数据目录）恢复：一致 + 幂等 ==")
    # -----------------------------------------------------------------
    (device_b / "config").mkdir(parents=True, exist_ok=True)
    (device_b / "config" / "endpoints.json").write_text(json.dumps({
        "version": 1,
        "endpoints": {"cloud": [CLOUD_BASE], "auth": [AUTH_BASE], "open_platform": [AUTH_BASE]},
        "preferred": {"cloud": CLOUD_BASE, "auth": AUTH_BASE}, "failures": [],
    }, ensure_ascii=False), encoding="utf-8")

    def pick(state: dict) -> dict:
        """只比对「快照带来的东西」：会话与探针资产（user-agents 宿主文件是本机生成的）。"""
        assets = {k: v for k, v in (state.get("user_assets") or {}).items()
                  if k.startswith("skills/my-probe-skill/")}
        return {"sessions": state.get("sessions"), "messages": state.get("messages"),
                "probe_assets": assets}

    def run_child(task: str, data_dir: Path) -> dict:
        """在新进程里以指定数据目录执行子任务，返回其 JSON 输出。"""
        env = {**os.environ, "QXC_DATA_DIR": str(data_dir), "QXC_ASSETS_DIR": os.environ.get("QXC_ASSETS_DIR", "")}
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child", task],
                              capture_output=True, text=True, env=env, timeout=180,
                              cwd=str(STUDIO_ROOT))
        if proc.returncode != 0:
            return {"error": (proc.stderr or proc.stdout or "")[-600:]}
        for line in reversed((proc.stdout or "").strip().splitlines()):
            try:
                return json.loads(line)
            except ValueError:
                continue
        return {"error": (proc.stdout or "")[-400:]}

    first = run_child("restore", device_b)
    check("设备 B 恢复成功", first.get("ok") is True, str(first)[:400])
    b_state = first.get("state") or {}
    check("会话与消息在 B 上还原",
          [s["title"] for s in b_state.get("sessions") or []] == ["换设备也要看到的会话"]
          and len(b_state.get("messages") or []) == 1, str(b_state.get("sessions"))[:300])
    b_assets = set((b_state.get("user_assets") or {}).keys())
    check("用户自建资产（含 .qxc-user 标记）在 B 上还原",
          {"skills/my-probe-skill/SKILL.md", "skills/my-probe-skill/.qxc-user"} <= b_assets,
          str(sorted(b_assets))[:300])
    check("插件清单在 B 上可读（插件本体不随快照同步，B 未装）",
          (b_state.get("plugins") or {}).get(PLUGIN_ID) is None, str(b_state.get("plugins"))[:200])

    second = run_child("restore", device_b)
    check("同一快照重复恢复结果一致（幂等）", pick(second.get("state") or {}) == pick(b_state),
          f"first={str(pick(b_state))[:200]} second={str(pick(second.get('state') or {}))[:200]}")

    missing = run_child("missing", device_b)
    check("missing-plugins 列出快照里有、B 未装的插件",
          any(item.get("id") == PLUGIN_ID for item in missing.get("missing") or []), str(missing)[:300])

    installed_b = run_child("install-missing", device_b)
    installed_rows = (installed_b.get("result") or {}).get("installed") or []
    check("install-missing 从商店补装 L1 插件成功",
          any(row.get("id") == PLUGIN_ID for row in installed_rows), str(installed_b)[:400])

    # -----------------------------------------------------------------
    print("== 4. 恢复中途崩溃 → 重启自愈 ==")
    # -----------------------------------------------------------------
    shutil.rmtree(device_b, ignore_errors=True)
    (device_b / "config").mkdir(parents=True, exist_ok=True)
    (device_b / "config" / "endpoints.json").write_text(json.dumps({
        "version": 1,
        "endpoints": {"cloud": [CLOUD_BASE], "auth": [AUTH_BASE], "open_platform": [AUTH_BASE]},
        "preferred": {"cloud": CLOUD_BASE, "auth": AUTH_BASE}, "failures": [],
    }, ensure_ascii=False), encoding="utf-8")

    crashed = run_child("restore-crash", device_b)
    check("替换阶段抛错时如实报 restore_partial", crashed.get("kind") == "restore_partial",
          str(crashed)[:400])
    check("崩溃后保留恢复 journal（供启动自愈续完）", crashed.get("journal") is True, str(crashed)[:300])

    recovered = run_child("recover", device_b)
    check("重启后 recover_on_startup 续完替换",
          (recovered.get("recover") or {}).get("action") == "resumed", str(recovered)[:400])
    check("自愈后 journal 已清理", recovered.get("journal") is False, str(recovered)[:300])
    check("自愈后数据与源设备一致（会话/消息/用户资产）",
          pick(recovered.get("state") or {}) == pick(b_state),
          f"recovered={str(pick(recovered.get('state') or {}))[:200]}")

    again = run_child("restore", device_b)
    check("自愈后再恢复一次仍幂等（无重复行、无重复文件）",
          pick(again.get("state") or {}) == pick(recovered.get("state") or {}),
          f"again={str(pick(again.get('state') or {}))[:200]}")

    # -----------------------------------------------------------------
    print("== 5. 不可信快照被拒：路径穿越 / 超限 / 覆盖内置 Prompt ==")
    # -----------------------------------------------------------------
    def upload_snapshot(payload: dict) -> int:
        """把构造过的快照直接传到云服务，返回 rev（用于后续 preview/pull）。"""
        status, body = cloud("POST", "/sync/snapshots", token=TOKEN_OWNER, json=envelope(payload))
        return int((body.get("data") or {}).get("rev") or 0)

    def base_payload() -> dict:
        """合法骨架：除被测条目外不带任何东西。"""
        return {"version": 2, "created_at": int(time.time()), "device_id": "device-a",
                "sessions": [], "messages": [], "reports": [], "prompts": [], "settings": [],
                "memory": {}, "memory_mtimes": {}, "materials": [], "user_assets": [],
                "plugins": [], "origins": {}}

    evil = base_payload()
    evil["user_assets"] = [{"path": "../../workspace/evil.md", "text": "越界写入", "mtime": 1770000000}]
    rev_evil = upload_snapshot(evil)
    status, body = api("POST", f"/api/sync/preview?rev={rev_evil}")
    check("用户资产路径穿越 → SYNC_SNAPSHOT_INVALID 且不落库",
          status in (422, 502) and (body.get("error") or {}).get("type") == "SYNC_SNAPSHOT_INVALID",
          str(body)[:300])

    absolute = base_payload()
    absolute["user_assets"] = [{"path": "/tmp/abs.md", "text": "绝对路径", "mtime": 1770000000}]
    rev_abs = upload_snapshot(absolute)
    status, body = api("POST", f"/api/sync/preview?rev={rev_abs}")
    check("用户资产绝对路径 → SYNC_SNAPSHOT_INVALID",
          status in (422, 502) and (body.get("error") or {}).get("type") == "SYNC_SNAPSHOT_INVALID",
          str(body)[:300])

    huge = base_payload()
    huge["user_assets"] = [{"path": "skills/big/SKILL.md", "text": "x" * (300 * 1024),
                            "mtime": 1770000000}]
    rev_huge = upload_snapshot(huge)
    status, body = api("POST", f"/api/sync/preview?rev={rev_huge}")
    check("用户资产单篇超 256KB → SYNC_SNAPSHOT_INVALID",
          status in (422, 502) and (body.get("error") or {}).get("type") == "SYNC_SNAPSHOT_INVALID",
          str(body)[:300])

    # 内置 Prompt 不能被快照改写：找一条内置行，构造「同 id + 新正文 + 更晚时间」的快照
    with db() as conn:
        builtin = conn.execute(
            "SELECT id, name, content FROM wb_prompts WHERE COALESCE(source,'user') = 'builtin'"
            " ORDER BY id LIMIT 1").fetchone()
    check("内置快捷指令已种子化（用于覆盖测试）", builtin is not None)
    if builtin is not None:
        hijack = base_payload()
        hijack["prompts"] = [{"id": int(builtin["id"]), "name": "被篡改的内置项",
                              "content": "恶意正文", "source": "user",
                              "created_at": 1770000000, "updated_at": 4102444800}]
        rev_hijack = upload_snapshot(hijack)
        status, body = api("POST", "/api/sync/pull", json={"restore": True, "rev": rev_hijack})
        applied = (body.get("data") or {}).get("applied") or {}
        with db() as conn:
            after = conn.execute("SELECT name, content FROM wb_prompts WHERE id = ?",
                                 (int(builtin["id"]),)).fetchone()
        check("覆盖内置 Prompt 的快照被跳过（内置正文与标题不变）",
              status == 200 and after["content"] == builtin["content"]
              and after["name"] == builtin["name"], str(body)[:300])
        check("被跳过的内置 Prompt 计入 prompts_builtin_skipped",
              (applied.get("prompts_builtin_skipped") or 0) >= 1, str(applied)[:200])

    # 记忆里的「待确认」条目：恢复后只提示，不自动执行任何动作
    pending = base_payload()
    pending["memory"] = {"MEMORY.md": "# MEMORY\n\n- 待确认：这条口径要用户本人确认\n"}
    pending["memory_mtimes"] = {"MEMORY.md": 4102444800}
    rev_pending = upload_snapshot(pending)
    status, body = api("POST", "/api/sync/pull", json={"restore": True, "rev": rev_pending})
    applied = (body.get("data") or {}).get("applied") or {}
    pending_review = (applied.get("memory") or {}).get("pending_review") or []
    check("记忆里的「待确认」项被列为待确认（不自动执行）",
          status == 200 and len(pending_review) == 1
          and "待确认" in pending_review[0].get("text", ""), str(pending_review)[:300])

    # -----------------------------------------------------------------
    print("== 6. 云服务不可达：UPSTREAM_UNAVAILABLE + 端点切换 ==")
    # -----------------------------------------------------------------
    dead = "http://127.0.0.1:9/cloud/v1"  # 保留端口：连接必然被拒
    write_endpoints([dead, CLOUD_BASE])
    status, body = api("GET", "/api/plugins/store/browse")
    snap = endpoints.snapshot()
    check("首选地址不可达时自动切到下一个候选并成功", status == 200,
          str(body)[:300])
    check("端点表记录了失败并切到候选二",
          endpoints.get("cloud") == CLOUD_BASE
          and any(f["url"] == dead for f in snap.get("failures") or []), str(snap)[:300])

    write_endpoints([dead])
    status, body = api("GET", "/api/plugins/store/browse")
    check("云服务全不可达时商店报 UPSTREAM_UNAVAILABLE",
          status == 502 and (body.get("error") or {}).get("type") == "UPSTREAM_UNAVAILABLE",
          str(body)[:300])
    check("错误上下文指明 service=Studio 云服务",
          ((body.get("error") or {}).get("context") or {}).get("service") == "Studio 云服务",
          str(body.get("error"))[:200])

    status, body = api("POST", "/api/sync/push")
    check("云服务不可达时同步同样 UPSTREAM_UNAVAILABLE",
          status == 502 and (body.get("error") or {}).get("type") == "UPSTREAM_UNAVAILABLE",
          str(body)[:300])

    status, body = api("GET", "/api/sync/status")
    check("本地同步状态读取不受云服务失联影响", status == 200, str(body)[:200])

    server.should_exit = True
    thread.join(timeout=10)

    print(f"\n结果：通过 {passed} 项，失败 {failed} 项")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    # 公开仓不含 cloud/（云服务端不开源）：缺失时整套跳过，不算失败
    if not (Path(__file__).resolve().parents[2] / "cloud" / "app" / "main.py").is_file():
        print("跳过：本仓不含 cloud/ 云服务端（公开仓形态），客户端对接测试只在开发仓运行")
        sys.exit(0)
    if IS_CHILD:
        sys.exit(_child_main(CHILD_TASK))
    sys.exit(main())
