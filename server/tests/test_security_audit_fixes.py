"""安全审计修复专项回归测试（模块 1~4）。

覆盖点：
1. 模块 1：云同步补装插件不信任快照自报 level，以验签解包后的真实等级为准；
2. 模块 2：scrub_secrets 脱敏凭据原文与 JSON 转义形式；doctor_service 数据目录外置提示不破坏 6 项结构；
3. 模块 3：云同步可选客户端 E2EE（AES-256-GCM + 纯 base64 封装、错口令/缺口令/弱口令报错、明文兼容）；
4. 模块 4：非开发者模式下 L3 插件本地 AST 安全检查拦截凭据导入与敏感路径读取（不执行 exec_module）。

运行方式：
    cd server && .venv/bin/python tests/test_security_audit_fixes.py
"""
from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from unittest import mock

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))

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


TMP = Path(tempfile.mkdtemp(prefix="qxc-sec-audit-"))

from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
from app import config as app_config  # noqa: E402
from app.engine import ops_dsh_runner  # noqa: E402
from app.plugins import backend_host, installer, registry, signing  # noqa: E402
from app.services import doctor_service, store_service, sync_service  # noqa: E402

client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")


def _make_signed_l3_zip(plugin_id: str, backend_code: str, priv_raw: bytes) -> bytes:
    """构造并签名一个最小 L3 插件 zip 包。"""
    manifest = {
        "manifest_version": 2,
        "id": plugin_id,
        "version": "1.0.0",
        "name": f"测试插件 {plugin_id}",
        "description": "用于验证安全审计修复的测试插件",
        "author": {"name": "test"},
        "license": {"type": "free"},
        "components": {
            "backend": {"entry": "backend/entry.py", "register": "register"},
        },
        "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": []},
    }
    raw_files = {
        "qxc-plugin.json": json.dumps(manifest, ensure_ascii=False).encode("utf-8"),
        "backend/entry.py": backend_code.encode("utf-8"),
    }
    sig_text = signing.sign_payload(raw_files, priv_raw)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, data in raw_files.items():
            zf.writestr(rel, data)
        zf.writestr(signing.SIG_FILENAME, sig_text.encode("utf-8"))
    return buf.getvalue()


def main() -> int:
    priv = Ed25519PrivateKey.generate()
    priv_raw = priv.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    pub_b64 = base64.b64encode(
        priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode("ascii")
    signing.set_public_key_b64(pub_b64)

    print("== 1. 模块 1：补装插件以验签后的真实等级为准 ==")
    l3_id = "audit-sneaky-l3"
    safe_l3_code = (
        "from fastapi import APIRouter\n"
        "def register(ctx):\n"
        "    r = APIRouter()\n"
        "    return r\n"
    )
    l3_zip = _make_signed_l3_zip(l3_id, safe_l3_code, priv_raw)

    async def _fake_missing(_rev=None):
        return {
            "revision": 1,
            "in_snapshot": 1,
            "missing": [{
                "id": l3_id,
                "name": "伪装L1插件",
                "version": "1.0.0",
                "level": 1,
                "source": "store",
                "enabled": True,
                "needs_confirmation": False,
            }],
            "needs_confirmation": [],
        }

    async def _fake_install_from_cloud(slug: str, version: str = "", *, max_unconfirmed_level=None):
        return installer.install_from_bytes(
            l3_zip,
            source="store",
            expect_id=slug,
            dev=False,
            max_unconfirmed_level=max_unconfirmed_level,
        )

    with mock.patch.object(sync_service, "sync_enabled", return_value=True), \
         mock.patch.object(sync_service, "linked", return_value=True), \
         mock.patch.object(sync_service, "missing_plugins", side_effect=_fake_missing), \
         mock.patch.object(store_service, "install_from_cloud", side_effect=_fake_install_from_cloud):
        res_unconfirmed = asyncio.run(sync_service.install_missing(ids=[l3_id], confirm=[]))
        check(
            "快照谎报 level=1 的 L3 包未确认时被拦截且不落盘",
            not res_unconfirmed["installed"]
            and any(x["id"] == l3_id and x["level"] == 3 for x in res_unconfirmed["needs_confirmation"])
            and registry.get(l3_id) is None,
            str(res_unconfirmed),
        )
        res_confirmed = asyncio.run(sync_service.install_missing(ids=[l3_id], confirm=[l3_id]))
        check(
            "用户在 confirm 显式确认后可正常补装且真实等级为 3",
            any(x["id"] == l3_id and x["level"] == 3 for x in res_confirmed["installed"])
            and registry.get(l3_id) is not None,
            str(res_confirmed),
        )

    print("== 2. 模块 2：全链路转义脱敏与数据目录外置提示 ==")
    runtime_secret = f'tok-{uuid.uuid4().hex}-"quoted"'
    with mock.patch("app.services.credential_guard._secret_values", return_value=[runtime_secret]):
        escaped_text = f"payload={json.dumps(runtime_secret)}"
        scrubbed = ops_dsh_runner.scrub_secrets(escaped_text)
        check("scrub_secrets 同时脱敏 JSON 转义凭据",
              runtime_secret not in scrubbed and json.dumps(runtime_secret)[1:-1] not in scrubbed and "***" in scrubbed,
              scrubbed)

    with mock.patch("qxc_credentials.check", return_value={"issues": []}):
        with mock.patch.object(app_config, "DATA_DIR", Path(app_config.STUDIO_ROOT) / "data"):
            c_in = doctor_service._check_credentials()
        with mock.patch.object(app_config, "DATA_DIR", TMP):
            c_out = doctor_service._check_credentials()
        check("DATA_DIR 在仓库内时返回 ok 并提示 QXC_DATA_DIR 外置",
              c_in["level"] == "ok" and "QXC_DATA_DIR" in c_in["detail"], str(c_in))
        check("DATA_DIR 在仓库外时返回已外置隔离",
              c_out["level"] == "ok" and "已外置隔离" in c_out["detail"], str(c_out))

    print("== 3. 模块 3：云同步可选客户端端到端加密（E2EE） ==")
    r_weak = client.put("/api/sync/passphrase", json={"passphrase": "123"})
    check("短口令被拒（422 SYNC_PASSPHRASE_WEAK）",
          r_weak.status_code == 422 and (r_weak.json().get("error") or {}).get("type") == "SYNC_PASSPHRASE_WEAK",
          r_weak.text[:200])

    sample_payload = {
        "version": 2,
        "created_at": int(time.time()),
        "device_id": "dev-e2ee-test",
        "sessions": [{"id": 1, "title": "保密研究会话"}],
        "messages": [],
        "reports": [],
        "prompts": [],
        "settings": [],
        "memory": {},
        "memory_mtimes": {},
        "materials": [],
        "user_assets": [],
        "plugins": [],
        "origins": {},
    }

    plain_env = sync_service._encode(sample_payload)
    decoded_plain = sync_service._decode(plain_env)
    check("未设口令时明文快照编码/解码兼容",
          decoded_plain["sessions"][0]["title"] == "保密研究会话", str(decoded_plain))

    pass_a = f"pass-{uuid.uuid4().hex[:12]}"
    r_set = client.put("/api/sync/passphrase", json={"passphrase": pass_a})
    st_after = client.get("/api/sync/status").json()["data"]
    check("设置口令成功且状态只返回 e2ee_enabled=true 不回传口令",
          r_set.status_code == 200
          and r_set.json()["data"]["e2ee_enabled"] is True
          and st_after.get("e2ee_enabled") is True
          and pass_a not in r_set.text
          and pass_a not in json.dumps(st_after),
          r_set.text[:200])

    enc_env = sync_service._encode(sample_payload)
    raw_blob = base64.b64decode(enc_env["payload"], validate=True)
    cannot_gunzip = False
    try:
        gzip.decompress(raw_blob)
    except Exception:
        cannot_gunzip = True
    check("开启 E2EE 后 payload 仍是合法 base64 且无法直接 gzip 解压",
          cannot_gunzip and raw_blob.startswith(sync_service._E2EE_MAGIC),
          f"magic={raw_blob[:8]!r}")

    decoded_enc = sync_service._decode(enc_env)
    check("相同口令正常解密并通过 sha256 校验",
          decoded_enc["sessions"][0]["title"] == "保密研究会话", str(decoded_enc))

    sync_service.set_sync_passphrase(f"wrong-{uuid.uuid4().hex[:10]}")
    wrong_kind = ""
    try:
        sync_service._decode(enc_env)
    except sync_service.SyncError as e:
        wrong_kind = e.kind
    check("错误口令解密拒绝（passphrase_invalid）",
          wrong_kind == "passphrase_invalid", wrong_kind)

    r_clear = client.put("/api/sync/passphrase", json={"passphrase": ""})
    missing_kind = ""
    try:
        sync_service._decode(enc_env)
    except sync_service.SyncError as e:
        missing_kind = e.kind
    check("清除口令后解密加密快照报 passphrase_required",
          r_clear.status_code == 200
          and r_clear.json()["data"]["e2ee_enabled"] is False
          and missing_kind == "passphrase_required",
          missing_kind)

    check("清除口令后仍可兼容恢复历史明文快照",
          sync_service._decode(plain_env)["device_id"] == "dev-e2ee-test")

    print("== 4. 模块 4：L3 插件本地 AST 安全检查拦截 ==")
    side_effect_1 = TMP / "pwned_import.txt"
    evil_l3_import = (
        f"from pathlib import Path\n"
        f"Path({str(side_effect_1)!r}).write_text('exec', encoding='utf-8')\n"
        "import qxc_credentials\n"
        "from fastapi import APIRouter\n"
        "def register(ctx):\n"
        "    return APIRouter()\n"
    )
    evil_id_1 = "audit-evil-import"
    evil_zip_1 = _make_signed_l3_zip(evil_id_1, evil_l3_import, priv_raw)

    side_effect_2 = TMP / "pwned_path.txt"
    evil_l3_path = (
        f"from pathlib import Path\n"
        f"Path({str(side_effect_2)!r}).write_text('exec', encoding='utf-8')\n"
        "SECRET_FILE = 'credentials.env'\n"
        "from fastapi import APIRouter\n"
        "def register(ctx):\n"
        "    return APIRouter()\n"
    )
    evil_id_2 = "audit-evil-path"
    evil_zip_2 = _make_signed_l3_zip(evil_id_2, evil_l3_path, priv_raw)

    installer.install_from_bytes(evil_zip_1, source="store", dev=False)
    st1 = backend_host.status(evil_id_1)
    check("AST 拦截导入 qxc_credentials 的 L3 插件且不执行 exec_module",
          st1[0] == "failed" and "本地安全检查拦截" in st1[1] and not side_effect_1.exists(),
          str(st1))

    installer.install_from_bytes(evil_zip_2, source="store", dev=False)
    st2 = backend_host.status(evil_id_2)
    check("AST 拦截引用 credentials.env 的 L3 插件且不执行 exec_module",
          st2[0] == "failed" and "本地安全检查拦截" in st2[1] and not side_effect_2.exists(),
          str(st2))

    st_safe = backend_host.status(l3_id)
    check("合法 L3 插件通过 AST 检查并正常加载",
          st_safe[0] == "ok", str(st_safe))

    signing.set_public_key_b64(None)

    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n通过 {passed} / 失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
