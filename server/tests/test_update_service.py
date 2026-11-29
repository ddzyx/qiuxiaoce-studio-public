"""版本检查与断联自愈回归（update_service / endpoints / /api/update 契约）。

覆盖：
1. 清单验签：签名通过、内容被篡改失败、未签名失败、换钥失败；
2. 多源择新：三个源（旧清单 / 新清单 / 验签失败清单）里采纳 issued_at 最新的合法者；
3. 全部失败：状态 offline=true、不抛异常、has_update 保持 false（断网不影响本地功能）；
4. 语义化版本比较：0.2.0-dev.20261027 < 0.2.0 < 0.2.1；
5. must_update：低于 min_supported 时为 true；
6. 端点切换：report_failure 切到下一个地址并记录，候选用尽后回绕；
7. 清单源校验：非 https 拒绝、超量拒绝、空列表拒绝；
8. API 外壳：/api/update/* 全走统一外壳，错误码取自注册表。

测试用的签名密钥在运行时现场生成（维护者私钥只在私有密钥仓，绝不入库），
并把它导出的公钥覆盖到 update_service.RELEASE_PUBLIC_KEY_B64 上做验签。

运行方式：
    cd server && .venv/bin/python tests/test_update_service.py
"""
import asyncio
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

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


TMP = Path(tempfile.mkdtemp(prefix="qxc-update-"))
from _iso import isolate  # noqa: E402

isolate(TMP)

# 清单源与更新状态都落临时目录（不得读写真实 data/ 与真实环境变量）
os.environ.pop("QXC_UPDATE_URLS", None)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from app.db import init_db  # noqa: E402
from app.services import endpoints, update_service  # noqa: E402

init_db()

# 现场生成一对测试密钥，覆盖入库公钥（真实公钥只用于校验收到的清单）
_TEST_KEY = Ed25519PrivateKey.generate()
_TEST_PUB_B64 = base64.b64encode(
    _TEST_KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
).decode("ascii")
update_service.RELEASE_PUBLIC_KEY_B64 = _TEST_PUB_B64
update_service.STATE_FILE = TMP / "config" / "update-state.json"
endpoints.ENDPOINTS_FILE = TMP / "config" / "endpoints.json"

AUTH_URL = "https://www.qiuxiaoce.com"


def sign(manifest: dict) -> dict:
    """用测试私钥按口径签名（与 scripts/release_manifest.py 一致）。"""
    signed = dict(manifest)
    signed.pop("signature", None)
    signed["signature"] = "ed25519:" + base64.b64encode(
        _TEST_KEY.sign(update_service.canonical_bytes(signed))
    ).decode("ascii")
    return signed


def manifest(latest="0.2.0", min_supported="0.1.0", issued_at="2026-11-01T00:00:00+08:00",
             cloud=None, notices=None) -> dict:
    """构造一份结构合法的清单。"""
    return {
        "schema": 1,
        "issued_at": issued_at,
        "latest": latest,
        "min_supported": min_supported,
        "releases": [{
            "version": latest,
            "date": "2026-11-01",
            "notes": "测试清单",
            "sha256": "0" * 64,
            "downloads": [f"https://studio.qiuxiaoce.com/downloads/v{latest}.zip"],
        }],
        "endpoints": {
            "cloud": cloud or ["https://studio.qiuxiaoce.com/cloud/v1"],
            "auth": [AUTH_URL],
            "open_platform": [AUTH_URL],
        },
        "notices": notices or [],
    }


def run_check(fetcher) -> dict:
    """同步跑一次 check（注入 fetcher，避免真实联网）。"""
    return asyncio.run(update_service.check(fetcher=fetcher))


def main() -> int:
    print("== 1. 清单验签 ==")
    good = sign(manifest())
    check("合法签名通过", update_service.verify_manifest(good))
    tampered = json.loads(json.dumps(good))
    tampered["latest"] = "9.9.9"
    check("篡改内容后验签失败", not update_service.verify_manifest(tampered))
    unsigned = {k: v for k, v in good.items() if k != "signature"}
    check("未签名清单被拒", not update_service.verify_manifest(unsigned))
    other_key = Ed25519PrivateKey.generate()
    other_pub = base64.b64encode(
        other_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode("ascii")
    check("换钥签的清单被拒", not update_service.verify_manifest(good, other_pub))
    check("schema 不符被拒", not update_service.verify_manifest({**good, "schema": 2}))

    print("== 2. 多源择新（只采纳验签通过、issued_at 最新） ==")
    old = sign(manifest(latest="0.2.0", issued_at="2026-11-01T00:00:00+08:00"))
    new = sign(manifest(latest="0.3.0", issued_at="2026-12-20T00:00:00+08:00"))
    bad_sig = dict(manifest(latest="9.9.9", issued_at="2027-01-01T00:00:00+08:00"))
    bad_sig["signature"] = "ed25519:AAAA"
    sources_fixture = {
        "https://a.example/releases/manifest.json": old,
        "https://b.example/releases/manifest.json": new,
        "https://c.example/releases/manifest.json": bad_sig,
    }

    async def fetch_three(url: str) -> dict:
        if url not in sources_fixture:
            raise RuntimeError("HTTP 404")
        return sources_fixture[url]

    update_service.set_sources(list(sources_fixture))
    state = run_check(fetch_three)
    check("采纳 issued_at 最新的合法清单", state["latest"] == "0.3.0", str(state.get("latest")))
    check("来源 URL 记录为 b 源", state["source_url"] == "https://b.example/releases/manifest.json",
          str(state.get("source_url")))
    check("验签失败的源记进 errors", any(e["url"].endswith("c.example/releases/manifest.json")
                                        for e in state["errors"]), str(state.get("errors")))
    check("离线标记为 false", state["offline"] is False)
    check("状态缓存已写入临时目录", update_service.STATE_FILE.is_file())

    print("== 3. 全部失败 → offline，不抛异常 ==")

    async def fetch_all_fail(url: str) -> dict:
        raise RuntimeError("网络不可达")

    offline = run_check(fetch_all_fail)
    check("全部失败时 offline=true", offline["offline"] is True)
    check("全部失败不抛异常且返回结构完整", "current_version" in offline and "sources" in offline)
    check("离线时每个源都有失败原因", len(offline["errors"]) == len(offline["sources"]))
    check("离线保留上一次已知清单（不把已有信息清空）", offline["latest"] == "0.3.0",
          str(offline.get("latest")))
    check("离线不产生 must_update 误报", offline["must_update"] is False)

    print("== 4. 语义化版本比较 ==")
    cmp = update_service.compare_versions
    check("0.2.0-dev.20261027 < 0.2.0", cmp("0.2.0-dev.20261027", "0.2.0") < 0)
    check("0.2.0 < 0.2.1", cmp("0.2.0", "0.2.1") < 0)
    check("0.2.0-dev.20261027 < 0.2.1", cmp("0.2.0-dev.20261027", "0.2.1") < 0)
    check("相等返回 0", cmp("0.2.0", "0.2.0") == 0)
    check("v 前缀可解析", cmp("v0.3.0", "0.2.0") > 0)
    check("开发版 0.0.0-dev 低于 0.1.0", cmp(update_service.DEV_VERSION, "0.1.0") < 0)
    check("预发布段按数值比较", cmp("0.2.0-dev.20261027", "0.2.0-dev.20261201") < 0)

    print("== 5. must_update / has_update ==")
    ev = update_service.evaluate("0.1.0", sign(manifest(latest="0.2.0", min_supported="0.1.0")))
    check("高于 min_supported：must_update=false、has_update=true", ev["must_update"] is False and ev["has_update"])
    ev = update_service.evaluate("0.0.9", sign(manifest(latest="0.2.0", min_supported="0.1.0")))
    check("低于 min_supported：must_update=true", ev["must_update"] is True)
    ev = update_service.evaluate("0.2.0", sign(manifest(latest="0.2.0", min_supported="0.1.0")))
    check("已是最新：has_update=false", ev["has_update"] is False)
    ev = update_service.evaluate("0.2.0", None)
    check("无清单时字段为 None 且不报需要更新", ev["latest"] is None and not ev["must_update"])
    ev = update_service.evaluate("0.1.0", sign(manifest(notices=[
        {"id": "n1", "level": "info", "text": "维护公告", "until": "2999-01-01"},
        {"id": "n2", "level": "info", "text": "过期公告", "until": "2000-01-01"},
    ])))
    check("过 until 的公告被过滤", [n["id"] for n in ev["notices"]] == ["n1"], str(ev["notices"]))

    print("== 6. 清单 endpoints 采纳与端点切换 ==")
    endpoints.ENDPOINTS_FILE.unlink(missing_ok=True)
    check("默认 cloud 地址", endpoints.get("cloud") == "https://studio.qiuxiaoce.com/cloud/v1")
    check("默认 auth 地址取 config.AUTH_ISSUER", endpoints.get("auth") == AUTH_URL)

    async def fetch_new_endpoints(url: str) -> dict:
        return sign(manifest(
            issued_at="2026-12-21T00:00:00+08:00",
            cloud=["https://cloud2.example/cloud/v1", "https://cloud3.example/cloud/v1"],
        ))

    update_service.set_sources(["https://a.example/releases/manifest.json"])
    run_check(fetch_new_endpoints)
    check("清单下发后 cloud 切到新地址", endpoints.get("cloud") == "https://cloud2.example/cloud/v1",
          endpoints.get("cloud"))
    nxt = endpoints.report_failure("cloud", "https://cloud2.example/cloud/v1")
    check("失败后切到下一个候选", nxt == "https://cloud3.example/cloud/v1" and
          endpoints.get("cloud") == "https://cloud3.example/cloud/v1", nxt)
    wrap = endpoints.report_failure("cloud")  # 省略 url = 当前首选
    check("候选用尽后回绕到第一个", wrap == "https://cloud2.example/cloud/v1", wrap)
    snap = endpoints.snapshot()
    check("失败记录写进快照", any(f["kind"] == "cloud" for f in snap["failures"]), str(snap["failures"]))
    check("端点表落盘在临时目录", endpoints.ENDPOINTS_FILE.is_file())
    check("auth 端点在清单未改动时保持不变", endpoints.get("auth") == AUTH_URL)
    try:
        endpoints.get("nope")
        check("未知端点类别抛错", False)
    except endpoints.EndpointsError:
        check("未知端点类别抛错", True)

    print("== 7. 清单源校验 ==")
    try:
        update_service.set_sources(["http://a.example/manifest.json"])
        check("非 https 源被拒", False)
    except update_service.SourceInvalid:
        check("非 https 源被拒", True)
    try:
        update_service.set_sources([f"https://a{i}.example/m.json" for i in range(7)])
        check("超过 6 个源被拒", False)
    except update_service.SourceInvalid:
        check("超过 6 个源被拒", True)
    try:
        update_service.set_sources([])
        check("空源列表被拒", False)
    except update_service.SourceInvalid:
        check("空源列表被拒", True)
    try:
        update_service.set_sources(["https://a.example/m.json", "https://a.example/m.json"])
        check("重复源被拒", False)
    except update_service.SourceInvalid:
        check("重复源被拒", True)
    saved = update_service.set_sources(["https://b.example/m.json", "https://a.example/m.json"])
    check("保存后顺序即生效顺序",
          update_service.sources() == ["https://b.example/m.json", "https://a.example/m.json"],
          str(saved))
    os.environ["QXC_UPDATE_URLS"] = "https://env.example/m.json"
    check("环境变量覆盖保存值", update_service.sources() == ["https://env.example/m.json"])
    os.environ["QXC_UPDATE_URLS"] = "http://127.0.0.1:9/manifest.json"
    check("环境变量允许 http（内网自建源，仍强制验签）",
          update_service.sources() == ["http://127.0.0.1:9/manifest.json"])
    os.environ["QXC_UPDATE_URLS"] = "https://env.example/m.json"
    check("被环境变量覆盖时 status 标 env_override", update_service.status()["env_override"] is True)
    os.environ.pop("QXC_UPDATE_URLS", None)
    bad_env = update_service.stored_sources  # noqa: F841  （保证函数存在且可调用）
    check("内置默认源是三个（官方站 + GitHub + Gitee 公开仓）", len(update_service.DEFAULT_SOURCES) == 3)

    print("== 8. 原始清单格式（方案 8.2 字段齐全） ==")
    sample = manifest(latest="0.3.0")
    check("清单含 schema/issued_at/latest/min_supported/releases/endpoints/notices",
          {"schema", "issued_at", "latest", "min_supported", "releases", "endpoints", "notices"}
          <= set(sample))
    signed_sample = sign(sample)
    check("签名格式为 ed25519:base64", signed_sample["signature"].startswith("ed25519:"))
    raw = signed_sample["signature"][len("ed25519:"):]
    check("签名是 64 字节 Ed25519", len(base64.b64decode(raw)) == 64)

    print("== 9. API 外壳与错误码 ==")
    from fastapi.testclient import TestClient

    import app.main as app_main

    client = TestClient(app_main.app, base_url="http://127.0.0.1:8620")
    keys_ok = {"code", "msg", "data", "ai_note", "request_id"}

    resp = client.get("/api/update/status")
    body = resp.json()
    check("GET status 200 外壳完整", resp.status_code == 200 and keys_ok <= set(body))
    check("status 含 current_version 与 offline", "current_version" in body["data"] and
          "offline" in body["data"])
    check("status 的 ai_note 有内容", len(body["ai_note"]) >= 40)

    resp = client.post("/api/update/check", headers={"Origin": "http://127.0.0.1:8620"})
    body = resp.json()
    # 本机测试环境不允许联网，这里只要求不抛错：离线/成功都必须是 200 + 外壳
    check("POST check 返回 200 外壳（离线不算错误）",
          resp.status_code == 200 and keys_ok <= set(body), resp.text[:200])
    check("check 返回 offline 字段", "offline" in body["data"])

    resp = client.get("/api/update/sources")
    body = resp.json()
    check("GET sources 返回 sources/defaults/max",
          resp.status_code == 200 and {"sources", "defaults", "max", "env_override"} <= set(body["data"]))

    resp = client.put("/api/update/sources", json={"urls": ["http://a.example/m.json"]},
                      headers={"Origin": "http://127.0.0.1:8620"})
    body = resp.json()
    check("PUT 非 https → 400 UPDATE_SOURCE_INVALID",
          resp.status_code == 400 and body["error"]["type"] == "UPDATE_SOURCE_INVALID", resp.text[:200])
    check("失败外壳 data 为 null 且有 fix", body["data"] is None and body["error"]["fix"])

    resp = client.put("/api/update/sources",
                      json={"urls": [f"https://a{i}.example/m.json" for i in range(7)]},
                      headers={"Origin": "http://127.0.0.1:8620"})
    check("PUT 超量 → 400 UPDATE_SOURCES_TOO_MANY",
          resp.status_code == 400 and resp.json()["error"]["type"] == "UPDATE_SOURCES_TOO_MANY",
          resp.text[:200])

    resp = client.put("/api/update/sources", json={"urls": []},
                      headers={"Origin": "http://127.0.0.1:8620"})
    check("PUT 空列表 → 400 UPDATE_SOURCES_EMPTY",
          resp.status_code == 400 and resp.json()["error"]["type"] == "UPDATE_SOURCES_EMPTY",
          resp.text[:200])

    ok_urls = ["https://a.example/m.json", "https://b.example/m.json"]
    resp = client.put("/api/update/sources", json={"urls": ok_urls},
                      headers={"Origin": "http://127.0.0.1:8620"})
    body = resp.json()
    check("PUT 合法源保存成功并回显顺序",
          resp.status_code == 200 and body["data"]["sources"] == ok_urls, resp.text[:200])

    resp = client.put("/api/update/sources", json={"urls": ok_urls},
                      headers={"Origin": "http://evil.example"})
    check("不可信 Origin 的写请求被拒（403 ORIGIN_FORBIDDEN）",
          resp.status_code == 403 and resp.json()["error"]["type"] == "ORIGIN_FORBIDDEN",
          resp.text[:200])

    print(f"\n版本检查与断联自愈：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
