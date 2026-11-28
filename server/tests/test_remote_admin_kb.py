"""远端签名公告、云端维护开关、WP ⇄ Python 跨语言 Ed25519 验签与三层 AI 管家知识库热更新回归测试。"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
DATA_DIR = Path(tempfile.mkdtemp(prefix="qxc-remote-admin-kb-"))
os.environ["QXC_DATA_DIR"] = str(DATA_DIR)
sys.path[:0] = [str(ROOT), str(SERVER)]

from _iso import isolate  # noqa: E402

isolate(DATA_DIR)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import app.main as main_mod  # noqa: E402
from app.services import ops_kb_service, remote_config_service  # noqa: E402
import scripts.remote_signing_key as key_tool  # noqa: E402

_WP_SIGNER_ENV = os.environ.get("QXC_WP_SIGNER_PATH", "").strip()
WP_SIGNER = Path(_WP_SIGNER_ENV) if _WP_SIGNER_ENV else None

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def _py_sign_payload(seed_file: Path, payload: dict) -> dict:
    """使用 Ed25519 种子生成与服务端一致的 `{schema, payload_b64, signature}` 信封。"""
    raw = seed_file.read_bytes()
    cleaned = b"".join(raw.split())
    try:
        decoded = base64.b64decode(cleaned, validate=True)
    except Exception:
        decoded = b""
    seed = decoded[:32] if len(decoded) in (32, 64) else raw[:32]
    sk = Ed25519PrivateKey.from_private_bytes(seed)
    payload_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sig_bytes = sk.sign(payload_bytes)
    return {
        "schema": remote_config_service.ENVELOPE_SCHEMA,
        "payload_b64": base64.b64encode(payload_bytes).decode("ascii"),
        "signature": f"{remote_config_service.SIGNATURE_PREFIX}{base64.b64encode(sig_bytes).decode('ascii')}",
    }


def _php_sign_payload(seed_file: Path, payload: dict) -> dict:
    """调用真实 PHP libsodium + WP 插件签名器生成信封，实现真实跨语言联调校验。"""
    if WP_SIGNER is None or not WP_SIGNER.is_file():
        raise FileNotFoundError("未提供可用的 QXC_WP_SIGNER_PATH")
    php_code = r'''
    define('ABSPATH', __DIR__ . '/');
    require $argv[1];
    $payload = json_decode(file_get_contents($argv[2]), true);
    $env = ABV2_Workbench_Admin_Signer::sign_envelope($payload);
    echo json_encode($env, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    '''
    payload_file = DATA_DIR / f"php-payload-{os.getpid()}.json"
    payload_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ)
    env["ABV2_WBA_SIGNING_KEY_FILE"] = str(seed_file)
    try:
        out = subprocess.check_output(
            ["php", "-r", php_code, str(WP_SIGNER), str(payload_file)],
            env=env,
            text=True,
            encoding="utf-8",
        )
        return json.loads(out)
    finally:
        payload_file.unlink(missing_ok=True)


def test_cross_language_ed25519_signing() -> tuple[Path, str]:
    print("== 1. Ed25519 签名、跨语言联调与 fail-closed 验签 ==")
    seed_file = DATA_DIR / "tmp-remote-signing.key"
    rc = key_tool.cmd_generate(str(seed_file))
    pub_b64 = key_tool._pub_b64_from_seed_or_sk(seed_file.read_bytes())
    check("密钥工具生成 0600 种子并导出 32 字节公钥", rc == 0 and len(base64.b64decode(pub_b64)) == 32)

    sample = {
        "ok": True,
        "revision": 7,
        "kb_version": 3,
        "issued_at": "2026-11-28T03:00:00Z",
        "notices": [
            {
                "id": "n100",
                "type": "warning",
                "title": "网关适配临时公告",
                "content": "兼容详情见 https://studio.qiuxiaoce.com/guide",
                "display": ["banner", "modal", "bell"],
                "start_at": "",
                "end_at": "",
            }
        ],
        "features": {
            "cloud_data": {"enabled": True, "message": ""},
            "chat": {"enabled": False, "message": "非法越权字段应被客户端忽略"},
        },
    }
    py_env = _py_sign_payload(seed_file, sample)
    py_verified = remote_config_service.verify_signed_envelope(py_env, public_key_b64=pub_b64)
    check("Ed25519 签名信封被 Studio 验签通过且中文/URL 零漂移",
          py_verified["revision"] == 7 and py_verified["notices"][0]["content"] == sample["notices"][0]["content"],
          str(py_verified))

    # 篡改载荷必拒
    tampered = dict(py_env)
    bad_bytes = base64.b64decode(tampered["payload_b64"]) + b" "
    tampered["payload_b64"] = base64.b64encode(bad_bytes).decode("ascii")
    tamper_rejected = False
    try:
        remote_config_service.verify_signed_envelope(tampered, public_key_b64=pub_b64)
    except remote_config_service.RemoteUntrusted:
        tamper_rejected = True
    check("篡改 payload_b64 严格 fail-closed 拒收", tamper_rejected)

    # 未配置公钥必拒
    nokey_rejected = False
    try:
        remote_config_service.verify_signed_envelope(py_env, public_key_b64="")
    except remote_config_service.RemoteUntrusted:
        nokey_rejected = True
    check("未配置公钥时 fail-closed 拒收未验证内容", nokey_rejected)

    if WP_SIGNER is not None and WP_SIGNER.is_file() and shutil.which("php"):
        envelope = _php_sign_payload(seed_file, sample)
        verified = remote_config_service.verify_signed_envelope(envelope, public_key_b64=pub_b64)
        check("PHP 插件签名信封被 Studio Python 跨语言验签通过",
              verified["revision"] == 7 and verified["notices"][0]["content"] == sample["notices"][0]["content"],
              str(verified))

    return seed_file, pub_b64


def test_three_tier_kb_and_tamper_guards() -> None:
    print("== 2. 三层高优先级知识库（本机 > 云端热更 > 随包内置）与完整性校验 ==")
    # sha256 篡改拦截
    bad_hash = False
    try:
        ops_kb_service.apply_verified_remote_kb({
            "kb_version": 1,
            "files": [{
                "name": "05-新排障.md",
                "content": "# 标题\n\n正文",
                "sha256": "0" * 64,
            }],
        })
    except ValueError:
        bad_hash = True
    check("云端知识库条目 sha256 不匹配被拒收", bad_hash)

    # 路径穿越拦截
    bad_path = False
    try:
        txt = "# 越权"
        ops_kb_service.apply_verified_remote_kb({
            "kb_version": 1,
            "files": [{
                "name": "../../evil.md",
                "content": txt,
                "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(),
            }],
        })
    except ValueError:
        bad_path = True
    check("云端知识库路径穿越文件名被拒收", bad_path)

    # 合法云端知识库包落盘
    doc1 = "# 云端热更：403 与订阅排查\n\n无需升级客户端即可生效。"
    doc_idx = "# 云端热更索引\n\n- `data/remote-kb/09-最新热更排障.md`"
    fp0 = ops_kb_service.kb_fingerprint()
    meta = ops_kb_service.apply_verified_remote_kb({
        "kb_version": 2,
        "issued_at": "2026-11-28T03:05:00Z",
        "files": [
            {"name": "INDEX.md", "content": doc_idx, "sha256": hashlib.sha256(doc_idx.encode("utf-8")).hexdigest(), "updated_at": 1795830000},
            {"name": "09-最新热更排障.md", "content": doc1, "sha256": hashlib.sha256(doc1.encode("utf-8")).hexdigest(), "updated_at": 1795830000},
        ],
    }, source_url="https://example.test/support-kb")
    docs = ops_kb_service.list_kb_docs()
    check("云端知识库原子落盘且保留 official/user 字段兼容",
          meta["kb_version"] == 2 and docs["remote_count"] == 2 and docs["official_count"] >= 5,
          str(docs["remote_meta"]))
    check("kb_fingerprint() 在云端更新后自动变化以触发 dsh 重建提示词", ops_kb_service.kb_fingerprint() != fp0)

    ops_kb_service.save_user_kb_doc("00-本机覆盖.md", "# 本机最高优先条目\n\n本机笔记")
    prompt = ops_kb_service.build_priority_kb_prompt_block()
    pos_user = prompt.find("第一优先：本机补充知识库")
    pos_remote = prompt.find("第二优先：云端热更官方知识库")
    pos_official = prompt.find("第三优先：随包内置官方知识库索引")
    check("三层提示词按 user > remote > official 顺序注入", 0 <= pos_user < pos_remote < pos_official, f"{pos_user},{pos_remote},{pos_official}")

    remote_doc = ops_kb_service.read_kb_doc("remote", "09-最新热更排障.md")
    check("read_kb_doc 支持读取 remote 分区且 readonly=True", remote_doc["readonly"] is True and "无需升级客户端" in remote_doc["content"])

    # 发布新版本下线旧条目后自动清理遗留 .md
    doc2 = "# 新包仅保留此条"
    ops_kb_service.apply_verified_remote_kb({
        "kb_version": 3,
        "files": [{"name": "10-精简条目.md", "content": doc2, "sha256": hashlib.sha256(doc2.encode("utf-8")).hexdigest()}],
    })
    docs2 = ops_kb_service.list_kb_docs()
    check("新包自动清理已下线的旧云端知识库文件", docs2["remote_count"] == 1 and docs2["remote"][0]["name"] == "10-精简条目.md")
    ops_kb_service.delete_user_kb_doc("00-本机覆盖.md")


def test_sync_and_api_contract(seed_file: Path, pub_b64: str) -> None:
    print("== 3. 联动同步、权限边界白名单、离线兜底与 REST 契约 ==")
    cfg_payload = {
        "ok": True,
        "revision": 12,
        "kb_version": 5,
        "issued_at": "2026-11-28T03:10:00Z",
        "notices": [
            {
                "id": "n200",
                "type": "info",
                "title": "热更知识库已就绪",
                "content": "AI 管家已自动获得最新排障指南。",
                "display": ["banner", "bell"],
                "start_at": "",
                "end_at": "",
            }
        ],
        "features": {
            "cloud_data": {"enabled": False, "message": "云端数据扩容维护中"},
            "cloud_sync": {"enabled": True, "message": ""},
            "store": {"enabled": True, "message": ""},
            "chat": {"enabled": False, "message": "不允许锁死本地推演"},
            "custom_model": {"enabled": False, "message": "不允许锁死自带密钥"},
        },
    }
    kb_doc = "# 云端热更 v5\n\n这是远程直接热下发的排障指南。"
    kb_payload = {
        "kb_version": 5,
        "issued_at": "2026-11-28T03:10:00Z",
        "files": [{
            "name": "11-v5热更.md",
            "content": kb_doc,
            "sha256": hashlib.sha256(kb_doc.encode("utf-8")).hexdigest(),
        }],
    }
    env_cfg = _py_sign_payload(seed_file, cfg_payload)
    env_kb = _py_sign_payload(seed_file, kb_payload)

    async def _mock_fetch(path: str):
        if "support-kb" in path:
            return env_kb, "https://wp.test/support-kb"
        return env_cfg, "https://wp.test/remote-config"

    res = asyncio.run(remote_config_service.sync_remote_config(fetcher=_mock_fetch, public_key_b64=pub_b64))
    check("远端配置验签落盘且仅过滤保留 3 个云端开关（禁止锁死本地）",
          res["offline"] is False
          and res["revision"] == 12
          and set(res["features"]) == {"cloud_data", "cloud_sync", "store"}
          and res["features"]["cloud_data"]["enabled"] is False
          and res["remote_kb"]["kb_version"] == 5,
          str(res))

    # 离线降级保留旧缓存
    async def _fail_fetch(_path: str):
        raise RuntimeError("connect timeout")

    res_offline = asyncio.run(remote_config_service.sync_remote_config(fetcher=_fail_fetch, public_key_b64=pub_b64))
    check("远端离线时 offline=True 且保留上一次成功公告与开关缓存",
          res_offline["offline"] is True and res_offline["revision"] == 12 and len(res_offline["notices"]) == 1)

    with mock.patch.dict(os.environ, {"QXC_REMOTE_PUBKEY": pub_b64}), \
         mock.patch("app.services.remote_config_service._default_fetch", _mock_fetch):
        with TestClient(main_mod.app, base_url="http://127.0.0.1:8620") as client:
            r1 = client.get("/api/system/remote-config")
            check("GET /api/system/remote-config 返回统一外壳与公钥状态", r1.status_code == 200 and r1.json()["data"]["pubkey_configured"] is True)

            r2 = client.post("/api/system/remote-config/sync", json={})
            check("POST /api/system/remote-config/sync 成功触发联动同步", r2.status_code == 200 and r2.json()["data"]["kb_version"] == 5)

            r3 = client.put("/api/system/remote-config/settings", json={"auto_sync_enabled": False})
            check("PUT /api/system/remote-config/settings 可关闭自动拉取", r3.status_code == 200 and r3.json()["data"]["auto_sync_enabled"] is False)

            r4 = client.post("/api/ops/kb/sync", json={})
            check("POST /api/ops/kb/sync 成功返回云端同步状态与三层列表", r4.status_code == 200 and r4.json()["data"]["kb"]["remote_count"] == 1)

            r_priv = client.get("/api/system/privacy-status").json()["data"]
            check("隐私状态同步反映已关闭远端自动拉取且维持 5 项标准 items",
                  r_priv["remote_auto_sync"] is False and r_priv["remote_sync"]["is_cloud"] is False and len(r_priv["items"]) == 5,
                  str(r_priv))


def main() -> int:
    try:
        seed_file, pub_b64 = test_cross_language_ed25519_signing()
        test_three_tier_kb_and_tamper_guards()
        test_sync_and_api_contract(seed_file, pub_b64)
    finally:
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
