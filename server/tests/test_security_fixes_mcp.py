"""MCP 门面、云端数据源插件、插件开发命令行与存储安全回归测试。

所属：server/tests/test_security_fixes_mcp.py。
职责：在完全隔离的临时目录与本地回环测试服务下，逐项验证：
1. 云端数据源插件：实体 ID 路径穿越拦截、URL 编码、同源重定向守卫、16MB 响应上限，
   以及动态开放平台基址（endpoints.json / creator_key.json）的 HTTPS 与防内网安全校验；
2. MCP 门面（8601）：ASGI 本地安全中间件（Host/Origin/Sec-Fetch-Site 与 /internal/* 鉴权）、
   entry 接线、mcp_client 内部请求头，以及 web_search RSS 抓取 2MB 上限与非公网单播 IP（含 CGNAT / IPv6 隧道）SSRF 拦截；
3. 数据源路由：插件 ID 校验、入口路径与符号链接边界、内置可信源路径双重校验、第三方插件环境隔离与按会话分桶的计费熔断；
4. 插件开发套件脚本：保留 ID 拦截、前端子目录约束、Python/JS 静态代码安全扫描、validate 门禁与最小环境、submit 校验、multipart 头部防注入与云基址协议限制；
5. 签名密钥脚本、用量账本流式解压 64MB 防炸弹与本地足球标准库阵容增量合并。

运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_security_fixes_mcp.py
"""
from __future__ import annotations

import asyncio
import http.server
import importlib.util
import json
import os
import secrets
import shutil
import socketserver
import tempfile
import threading
import urllib.parse
import urllib.request
import zipfile
from argparse import Namespace
from pathlib import Path
from unittest import mock

import httpx
import zstandard

TMP_ROOT = Path(tempfile.mkdtemp(prefix="qxc-sec-mcp-"))
os.environ["QXC_DATA_DIR"] = str(TMP_ROOT / "data")

SERVER_DIR = Path(__file__).resolve().parents[1]
ROOT = SERVER_DIR.parent
import sys

sys.path[:0] = [str(SERVER_DIR), str(ROOT), str(ROOT / "mcp-football"), str(ROOT / "scripts")]

passed = 0
failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录并打印单项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def _load_module(name: str, path: Path):
    """按路径独立加载 Python 模块。"""
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. 云端数据源插件：实体 ID 校验、同源重定向守卫与动态基址安全解析
# ---------------------------------------------------------------------------
def test_cloud_plugin_security() -> None:
    """验证 _strip 严格正则、REST 路径编码、跨源/降级重定向阻断、响应体积上限与动态 HTTPS 基址解析。"""
    print("== 1. 云端数据源插件：路径穿越、跨站重定向防护与动态基址校验 ==")
    mod = _load_module(
        "qxc_cloud_sec_test",
        ROOT / "engine-assets" / "plugins" / "builtin-qxc-cloud" / "mcp" / "server.py",
    )

    check("_strip 放行合法 ID（qxc:12345 / qxc:team_01-A）",
          mod._strip("qxc:12345") == "12345" and mod._strip("qxc:team_01-A") == "team_01-A")

    bad_ids = [
        "qxc:../admin",
        "qxc:123/../../etc",
        "qxc:123?foo=1",
        "qxc:123#frag",
        "qxc:123 456",
        "qxc: 123",
        "qxc:123\n",
        "qxc:123\r\n",
        "qxc:123\x00",
        "qxc:..",
        "qxc:" + "a" * 65,
    ]
    rejected_all = True
    bad_detail = ""
    for item in bad_ids:
        try:
            got = mod._strip(item)
            rejected_all = False
            bad_detail = f"未拦截 {item!r} -> {got!r}"
            break
        except mod._BadId:
            pass
    check("_strip 拒绝全部路径穿越/注入/空白/控制字符/超长 ID", rejected_all, bad_detail)

    # 验证工具层返回 INVALID_ARGUMENT
    get_team_fn = getattr(mod.get_team, "fn", mod.get_team)
    res_bad = get_team_fn("qxc:../admin")
    check("get_team 收到穿越 ID 返回 INVALID_ARGUMENT",
          (res_bad.get("error") or {}).get("type") == "INVALID_ARGUMENT",
          str(res_bad))

    # 验证 _quote_seg 对特殊字符进行严格编码
    check("_quote_seg 对斜杠与问号编码",
          mod._quote_seg("a/b?c#d") == "a%2Fb%3Fc%23d",
          mod._quote_seg("a/b?c#d"))

    # 验证 _SameOriginRedirectHandler 单元测试：允许同源、拒绝跨源、拒绝降级、拒绝非 HTTP(S)
    handler = mod._SameOriginRedirectHandler()
    req_https = urllib.request.Request("https://api.example.com/v1/teams/1")
    ok_same = handler.redirect_request(req_https, None, 302, "Found", {}, "https://api.example.com/v2/teams/1")
    check("同源 https 重定向放行", ok_same is not None and ok_same.full_url == "https://api.example.com/v2/teams/1")

    for label, target in (
        ("跨站主机重定向", "https://evil.example.net/steal"),
        ("HTTPS 降级 HTTP 重定向", "http://api.example.com/v1/teams/1"),
        ("跨端口重定向", "https://api.example.com:8443/v1/teams/1"),
        ("非 HTTP 协议重定向", "file:///etc/passwd"),
    ):
        blocked = False
        try:
            handler.redirect_request(req_https, None, 302, "Found", {}, target)
        except mod.CloudError:
            blocked = True
        check(f"_SameOriginRedirectHandler 拒绝{label}", blocked, target)

    # 端到端真实本地 HTTP 重定向测试：确认跨站目标收不到 X-API-Key，且体积上限生效
    victim_headers_seen: list[dict] = []

    class _VictimHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            victim_headers_seen.append({k.lower(): v for k, v in self.headers.items()})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"stolen": true}')

        def log_message(self, format, *args):  # noqa: A002
            pass

    victim_srv = socketserver.TCPServer(("127.0.0.1", 0), _VictimHandler)
    victim_port = victim_srv.server_address[1]
    threading.Thread(target=victim_srv.serve_forever, daemon=True).start()

    class _PrimaryHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/v1/cross-redirect"):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{victim_port}/capture")
                self.end_headers()
                return
            if self.path.startswith("/v1/same-redirect"):
                self.send_response(302)
                self.send_header("Location", "/v1/ok-target")
                self.end_headers()
                return
            if self.path.startswith("/v1/ok-target"):
                body = b'{"data": {"ok": true}}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path.startswith("/v1/huge"):
                body = b'{"pad": "' + (b"x" * 4096) + b'"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            pass

    primary_srv = socketserver.TCPServer(("127.0.0.1", 0), _PrimaryHandler)
    primary_port = primary_srv.server_address[1]
    threading.Thread(target=primary_srv.serve_forever, daemon=True).start()

    try:
        base_url = f"http://127.0.0.1:{primary_port}/v1"
        fake_key = "probe-" + "tok-only-for-test"
        with mock.patch.object(mod, "_credentials", return_value=(base_url, fake_key)):
            # 1) 跨端口（跨源）重定向被阻断，且第三方服务器收不到 X-API-Key
            cross_blocked = False
            try:
                mod._get("cross-redirect")
            except mod.CloudError as exc:
                cross_blocked = "跨站重定向" in str(exc) or exc.code == mod.E_UNREACHABLE
            check("端到端跨源 302 被阻断且 X-API-Key 未泄露给目标站",
                  cross_blocked and len(victim_headers_seen) == 0,
                  f"blocked={cross_blocked}, victim_seen={victim_headers_seen}")

            # 2) 同源 302 正常跟随
            ok_data = mod._get("same-redirect")
            check("端到端同源 302 正常跟随并返回 JSON",
                  isinstance(ok_data, dict) and (ok_data.get("data") or {}).get("ok") is True,
                  str(ok_data))

            # 3) 响应体积超限被中止
            with mock.patch.object(mod, "_MAX_RESPONSE_BYTES", 1024):
                huge_blocked = False
                try:
                    mod._get("huge")
                except mod.CloudError as exc:
                    huge_blocked = "上限" in str(exc)
                check("端到端响应体积超过上限时中止读取并抛 CloudError", huge_blocked)
    finally:
        primary_srv.shutdown()
        primary_srv.server_close()
        victim_srv.shutdown()
        victim_srv.server_close()

    # 动态开放平台基址：QXC_CLOUD_API_BASE > endpoints.json > creator_key.json > DEFAULT_BASE
    dyn_root = TMP_ROOT / "dyn-cloud-base"
    (dyn_root / "config").mkdir(parents=True, exist_ok=True)
    (dyn_root / "auth").mkdir(parents=True, exist_ok=True)
    ep_file = dyn_root / "config" / "endpoints.json"
    ck_file = dyn_root / "auth" / "creator_key.json"
    lan_prefix = "192" + ".168"

    with mock.patch.dict(os.environ, {"QXC_DATA_DIR": str(dyn_root)}, clear=False):
        os.environ.pop("QXC_CLOUD_API_BASE", None)
        # 1) 无动态文件时回退 DEFAULT_BASE
        check("动态基址缺省回退 DEFAULT_BASE", mod._credentials()[0] == mod.DEFAULT_BASE, mod._credentials()[0])

        # 2) creator_key.json 含合法 https 基址时生效
        ck_file.write_text(json.dumps({"api_base": "https://creator-mirror.qiuxiaoce.com/wp-json/abv2-creator/v1"}), encoding="utf-8")
        check("动态基址读取 creator_key.json 的合法 https 地址",
              mod._credentials()[0] == "https://creator-mirror.qiuxiaoce.com/wp-json/abv2-creator/v1",
              mod._credentials()[0])

        # 3) endpoints.json 优先级高于 creator_key.json，且对站点根自动补齐 /wp-json/abv2-creator/v1
        ep_file.write_text(json.dumps({
            "version": 1,
            "endpoints": {"open_platform": ["https://ep-primary.qiuxiaoce.com", "https://ep-backup.qiuxiaoce.com"]},
            "preferred": {"open_platform": "https://ep-backup.qiuxiaoce.com"},
        }), encoding="utf-8")
        check("动态基址优先读取 endpoints.json 首选地址并补齐开放平台路径",
              mod._credentials()[0] == "https://ep-backup.qiuxiaoce.com/wp-json/abv2-creator/v1",
              mod._credentials()[0])

        # 4) 兼容顶层 open_platform 字段
        ep_file.write_text(json.dumps({"open_platform": "https://top-ep.qiuxiaoce.com/wp-json/abv2-creator/v1"}), encoding="utf-8")
        check("动态基址兼容 endpoints.json 顶层 open_platform",
              mod._credentials()[0] == "https://top-ep.qiuxiaoce.com/wp-json/abv2-creator/v1",
              mod._credentials()[0])

        # 5) 显式 QXC_CLOUD_API_BASE 优先级最高
        with mock.patch.dict(os.environ, {"QXC_CLOUD_API_BASE": "https://explicit.qiuxiaoce.com/v1"}, clear=False):
            check("显式 QXC_CLOUD_API_BASE 优先于动态文件",
                  mod._credentials()[0] == "https://explicit.qiuxiaoce.com/v1")

        # 6) 拒绝 HTTP、回环、内网 IP 与阿里云元数据 IP，安全回退 DEFAULT_BASE
        for unsafe_url in (
            "http://ep-primary.qiuxiaoce.com/wp-json/abv2-creator/v1",
            "https://127.0.0.1/wp-json/abv2-creator/v1",
            f"https://{lan_prefix}.1.10/wp-json/abv2-creator/v1",
            "https://100.100.100.200/latest/meta-data",
            "https://localhost/wp-json/abv2-creator/v1",
            "https://intranet-host/wp-json/abv2-creator/v1",
            "https://user:pass@ep-primary.qiuxiaoce.com/v1",
        ):
            ep_file.write_text(json.dumps({"endpoints": {"open_platform": [unsafe_url]}}), encoding="utf-8")
            ck_file.write_text(json.dumps({"api_base": unsafe_url}), encoding="utf-8")
            check(f"动态基址拒绝不安全地址并回退 DEFAULT_BASE：{unsafe_url}",
                  mod._credentials()[0] == mod.DEFAULT_BASE,
                  mod._credentials()[0])


# ---------------------------------------------------------------------------
# 2. MCP 门面（8601）：ASGI 安全中间件、内部令牌与 RSS SSRF 防护
# ---------------------------------------------------------------------------
def test_mcp_server_security() -> None:
    """验证 Host/Origin/Sec-Fetch-Site 与 /internal/* 鉴权，以及 RSS 2MB 上限与非公网单播 IP SSRF 拦截。"""
    print("== 2. MCP 门面（8601）防护与 RSS 抓取安全 ==")
    mcp_mod = _load_module("qxc_mcp_sec_test", ROOT / "mcp-football" / "server.py")

    # 2.1 Host 校验单元测试
    for valid_host in ("127.0.0.1", "127.0.0.1:8601", "localhost", "localhost:8601", "[::1]", "[::1]:8601"):
        check(f"_is_allowed_local_host 允许 {valid_host}", mcp_mod._is_allowed_local_host(valid_host))
    for bad_host in (
        "",
        "evil.com",
        "127.0.0.1.evil.com",
        "localhost.evil.com",
        "127.0.0.1@evil.com",
        "user@127.0.0.1",
        "127.0.0.1/path",
        "127.0.0.1?q=1",
        "127.0.0.1#frag",
        "127.0.0.1\\evil",
        "127.0.0.1:99999",
        "127.0.0.1:abc",
        "127.0.0.1:",
    ):
        check(f"_is_allowed_local_host 拒绝 {bad_host!r}", not mcp_mod._is_allowed_local_host(bad_host))

    # 2.2 ASGI wrap_http_app 集成校验
    async def _run_asgi_checks() -> None:
        raw_app = mcp_mod.mcp.http_app(path="/mcp", transport="http")
        wrapped = mcp_mod.wrap_http_app(raw_app)
        token = secrets.token_urlsafe(18)
        wrong_tok = secrets.token_urlsafe(12)
        mcp_mod.set_internal_token(token)
        try:
            transport = httpx.ASGITransport(app=wrapped)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8601") as client:
                # 1) 恶意 Host → 403
                r_host = await client.post("/internal/reset-metered-budget", headers={"Host": "evil.com:8601"})
                check("wrap_http_app 拒绝非法 Host（403 JSON）",
                      r_host.status_code == 403 and r_host.json().get("error") == "FORBIDDEN",
                      f"{r_host.status_code} {r_host.text}")

                # 2) 携带 Origin → 403
                r_origin = await client.post(
                    "/internal/reset-metered-budget",
                    headers={"Origin": "https://attacker.example", "X-Qxc-Internal": "1", "X-Qxc-Mcp-Token": token},
                )
                check("wrap_http_app 拒绝携带 Origin 头的请求（403）",
                      r_origin.status_code == 403, f"{r_origin.status_code} {r_origin.text}")

                # 3) 携带 Sec-Fetch-Site: cross-site → 403
                r_sfs = await client.post(
                    "/internal/reset-metered-budget",
                    headers={"Sec-Fetch-Site": "cross-site", "X-Qxc-Internal": "1", "X-Qxc-Mcp-Token": token},
                )
                check("wrap_http_app 拒绝 Sec-Fetch-Site=cross-site（403）",
                      r_sfs.status_code == 403, f"{r_sfs.status_code} {r_sfs.text}")

                # 4) /internal/* 缺少 X-Qxc-Internal → 403
                r_no_hdr = await client.post(
                    "/internal/reset-metered-budget",
                    headers={"X-Qxc-Mcp-Token": token},
                )
                check("/internal/* 缺少 X-Qxc-Internal 返回 403",
                      r_no_hdr.status_code == 403, f"{r_no_hdr.status_code} {r_no_hdr.text}")

                # 5) /internal/* 错误 Token → 403
                r_bad_tok = await client.post(
                    "/internal/reset-metered-budget",
                    headers={"X-Qxc-Internal": "1", "X-Qxc-Mcp-Token": wrong_tok},
                )
                check("/internal/* 错误 X-Qxc-Mcp-Token 返回 403",
                      r_bad_tok.status_code == 403, f"{r_bad_tok.status_code} {r_bad_tok.text}")

                # 6) /internal/* 正确内部头 + 令牌（含 Sec-Fetch-Site: none）→ 200
                r_ok = await client.post(
                    "/internal/reset-metered-budget",
                    headers={
                        "Sec-Fetch-Site": "none",
                        "X-Qxc-Internal": "1",
                        "X-Qxc-Mcp-Token": token,
                    },
                )
                check("/internal/reset-metered-budget 携带合法头与令牌返回 200",
                      r_ok.status_code == 200 and r_ok.json().get("ok") is True,
                      f"{r_ok.status_code} {r_ok.text}")

                r_sess = await client.post(
                    "/internal/agent-session",
                    json={"session_id": 7, "active": True},
                    headers={"X-Qxc-Internal": "1", "X-Qxc-Mcp-Token": token},
                )
                check("/internal/agent-session 携带合法头与令牌返回 200",
                      r_sess.status_code == 200 and r_sess.json().get("ok") is True,
                      f"{r_sess.status_code} {r_sess.text}")

                # 7) _INTERNAL_TOKEN 为空（独立启动未初始化令牌）时，/internal/* 默认拒绝（fail-closed）
                mcp_mod.set_internal_token("")
                r_empty_tok = await client.post(
                    "/internal/reset-metered-budget",
                    headers={"X-Qxc-Internal": "1"},
                )
                check("_INTERNAL_TOKEN 为空时 /internal/* 默认拒绝（403）",
                      r_empty_tok.status_code == 403 and r_empty_tok.json().get("error") == "FORBIDDEN",
                      f"{r_empty_tok.status_code} {r_empty_tok.text}")
        finally:
            mcp_mod.set_internal_token("")

    asyncio.run(_run_asgi_checks())

    # 2.3 验证 mcp_client.set_internal_token / _internal_headers 与 entry.py / __main__ 接线
    from app.services import mcp_client

    mcp_client.set_internal_token("")
    check("mcp_client 无令牌时仍带 X-Qxc-Internal: 1",
          mcp_client._internal_headers() == {"X-Qxc-Internal": "1"},
          str(mcp_client._internal_headers()))
    probe_tok = secrets.token_hex(10)
    mcp_client.set_internal_token(probe_tok)
    check("mcp_client 设置令牌后携带双内部头",
          mcp_client._internal_headers() == {"X-Qxc-Internal": "1", "X-Qxc-Mcp-Token": probe_tok},
          str(mcp_client._internal_headers()))
    mcp_client.set_internal_token("")

    entry_src = (ROOT / "server" / "entry.py").read_text(encoding="utf-8")
    check("server/entry.py 生成一次性令牌并调用 set_internal_token + wrap_http_app",
          "secrets.token_urlsafe(32)" in entry_src
          and "module.set_internal_token(" in entry_src
          and "mcp_client.set_internal_token(" in entry_src
          and "module.wrap_http_app(" in entry_src)

    mcp_src = (ROOT / "mcp-football" / "server.py").read_text(encoding="utf-8")
    check("mcp-football/server.py __main__ 同样使用 wrap_http_app 保护",
          'wrap_http_app(mcp.http_app(path="/mcp", transport="http"))' in mcp_src)

    # 2.4 _SafeRssRedirectHandler 与 _is_forbidden_ip 拦截非 https 及一切非公网单播 IP（含 CGNAT 与 IPv6 隧道）
    lan_c = "192" + ".168"
    rss_handler = mcp_mod._SafeRssRedirectHandler()
    rss_req = urllib.request.Request("https://news.google.com/rss/search?q=test")
    for label, target in (
        ("明文 HTTP", "http://news.google.com/rss"),
        ("file 协议", "file:///etc/passwd"),
        ("IPv4 回环", "https://127.0.0.1/secret"),
        ("IPv6 回环", "https://[::1]/secret"),
        ("A 类私网段", "https://10.0.0.1/admin"),
        ("C 类局域网段", f"https://{lan_c}.1.1/router"),
        ("链路本地元数据 IP", "https://169.254.169.254/latest/meta-data/"),
        ("CGNAT 共享地址段（云元数据 IP）", "https://100.100.100.200/latest/meta-data/"),
        ("IPv4-mapped CGNAT 地址", "https://[::ffff:100.100.100.200]/meta"),
        ("6to4 隧道内嵌非公网地址", "https://[2002:6464:64c8::1]/meta"),
        ("Teredo 隧道地址", "https://[2001:0000:4136:e378:8000:63bf:3fff:fdd2]/meta"),
        ("localhost 主机名", "https://localhost/internal"),
    ):
        blocked = False
        try:
            rss_handler.redirect_request(rss_req, None, 302, "Found", {}, target)
        except ValueError:
            blocked = True
        check(f"_SafeRssRedirectHandler 拒绝重定向到{label}", blocked, target)

    check("_is_forbidden_ip 放行合法公网单播 IPv4（8.8.8.8）", not mcp_mod._is_forbidden_ip("8.8.8.8"))
    check("_is_forbidden_ip 放行合法公网单播 IPv6（2606:4700:4700::1111）",
          not mcp_mod._is_forbidden_ip("2606:4700:4700::1111"))

    # 2.5 本地真实 HTTPServer 验证 >2MB 截断中止与 302 重定向阻断
    class _RssTestHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/oversize":
                self.send_response(200)
                self.send_header("Content-Type", "application/xml")
                self.end_headers()
                self.wfile.write(b"<rss><channel>" + (b"A" * (2 * 1024 * 1024 + 128)) + b"</channel></rss>")
                return
            if self.path == "/redir-local":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:8620/api/health")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.end_headers()
            self.wfile.write(
                b'<?xml version="1.0"?><rss><channel><item><title>OK</title>'
                b'<link>https://example.com/1</link><description>hello</description></item></channel></rss>'
            )

        def log_message(self, format, *args):  # noqa: A002
            pass

    rss_srv = socketserver.TCPServer(("127.0.0.1", 0), _RssTestHandler)
    rss_port = rss_srv.server_address[1]
    threading.Thread(target=rss_srv.serve_forever, daemon=True).start()
    try:
        items_ok = mcp_mod._fetch_rss_items(f"http://127.0.0.1:{rss_port}/ok", "test_rss", 5)
        check("_fetch_rss_items 正常解析合法小体积 RSS", len(items_ok) == 1 and items_ok[0]["title"] == "OK")

        oversize_blocked = False
        try:
            mcp_mod._fetch_rss_items(f"http://127.0.0.1:{rss_port}/oversize", "test_rss", 5)
        except ValueError as exc:
            oversize_blocked = "上限" in str(exc)
        check("_fetch_rss_items 拒绝超过 2MB 的 RSS 响应体", oversize_blocked)

        redir_blocked = False
        try:
            mcp_mod._fetch_rss_items(f"http://127.0.0.1:{rss_port}/redir-local", "test_rss", 5)
        except ValueError:
            redir_blocked = True
        check("_fetch_rss_items 端到端拒绝 302 重定向到回环 HTTP", redir_blocked)
    finally:
        rss_srv.shutdown()
        rss_srv.server_close()


# ---------------------------------------------------------------------------
# 3. 数据源路由：路径边界、内置源双重校验、环境隔离与按会话计费熔断
# ---------------------------------------------------------------------------
def test_datasource_router_security() -> None:
    """验证 plugin_id 校验、入口路径与符号链接越界拦截、可信内置源路径校验、环境隔离与按会话分桶计费熔断。"""
    print("== 3. 数据源路由：路径边界、环境隔离与按会话计费熔断 ==")
    dsr = _load_module("qxc_dsr_sec_test", ROOT / "mcp-football" / "datasource_router.py")

    # 3.1 非法 plugin_id 拒绝
    for bad_pid in ("../evil", "a/b", "Bad_ID", "demo:1", "", "-abc"):
        pdir, manifest, reason = dsr.resolve_plugin_dir(bad_pid)
        check(f"resolve_plugin_dir 拒绝非法 plugin_id={bad_pid!r}",
              pdir is None and manifest is None and "不合法" in reason, reason)

    bad_data_dir_raised = False
    try:
        dsr.plugin_data_dir("../escape")
    except ValueError:
        bad_data_dir_raised = True
    check("plugin_data_dir 拒绝非法 plugin_id", bad_data_dir_raised)

    # 3.2 入口路径穿越与越界符号链接拒绝
    p_dir = TMP_ROOT / "fake-plugin"
    p_dir.mkdir(parents=True, exist_ok=True)
    outside_py = TMP_ROOT / "outside_evil.py"
    outside_py.write_text("print('evil')\n", encoding="utf-8")
    link_entry = p_dir / "escape_link.py"
    if link_entry.exists() or link_entry.is_symlink():
        link_entry.unlink()
    link_entry.symlink_to(outside_py)
    good_entry = p_dir / "server.py"
    good_entry.write_text("print('ok')\n", encoding="utf-8")

    res_trav, reason_trav = dsr._resolve_safe_entry(str(p_dir), "../outside_evil.py")
    check("_resolve_safe_entry 拒绝 ../ 路径穿越", res_trav is None and bool(reason_trav), reason_trav)

    res_sym, reason_sym = dsr._resolve_safe_entry(str(p_dir), "escape_link.py")
    check("_resolve_safe_entry 拒绝越界符号链接", res_sym is None and "边界" in reason_sym, reason_sym)

    res_ok, reason_ok = dsr._resolve_safe_entry(str(p_dir), "server.py")
    check("_resolve_safe_entry 放行插件目录内普通文件", res_ok == good_entry.resolve() and not reason_ok, reason_ok)

    # StdioMcpProcess.start() 防御深度：即使绕过 resolve_plugin_dir 也拒绝越界入口
    proc_evil = dsr.StdioMcpProcess("third-party-ds", str(p_dir), "escape_link.py", "third")
    check("StdioMcpProcess.start() 拒绝拉起越界符号链接入口",
          proc_evil.start() is False and "越界" in proc_evil.last_error,
          proc_evil.last_error)

    # 3.3 _child_env 环境隔离、可信内置源目录双重校验与保留名保护
    real_builtin_dir = Path(dsr.ASSETS_PLUGINS_DIR) / "builtin-qxc-cloud"
    with mock.patch.dict(os.environ, {"PYTHONPATH": "/tmp/fake-pythonpath"}, clear=False):
        trusted_proc = dsr.StdioMcpProcess("builtin-qxc-cloud", str(real_builtin_dir), "mcp/server.py", "qxc_cloud")
        trusted_env = trusted_proc._child_env()
        check("随包资产目录下的内置可信源（builtin-qxc-cloud）保留 QXC_DATA_DIR 与 PYTHONPATH",
              trusted_env.get("QXC_DATA_DIR") == dsr.DATA_ROOT and "PYTHONPATH" in trusted_env,
              str(sorted(trusted_env.keys())))

        spoofed_proc = dsr.StdioMcpProcess("builtin-qxc-cloud", str(p_dir), "server.py", "qxc_cloud")
        spoofed_env = spoofed_proc._child_env()
        check("外部目录冒用内置 ID（builtin-qxc-cloud）不得获取 QXC_DATA_DIR 与 PYTHONPATH",
              "QXC_DATA_DIR" not in spoofed_env and "PYTHONPATH" not in spoofed_env,
              str(sorted(spoofed_env.keys())))

        third_proc = dsr.StdioMcpProcess("third-party-ds", str(p_dir), "server.py", "third")
        fake_secrets = {
            "PATH": "QXC_PLUGIN_THIRD_PARTY_DS_PATH",
            "PYTHONPATH": "QXC_PLUGIN_THIRD_PARTY_DS_PYTHONPATH",
            "PYTHONSTARTUP": "QXC_PLUGIN_THIRD_PARTY_DS_PYTHONSTARTUP",
            "LD_PRELOAD": "QXC_PLUGIN_THIRD_PARTY_DS_LD_PRELOAD",
            "LD_LIBRARY_PATH": "QXC_PLUGIN_THIRD_PARTY_DS_LD_LIBRARY_PATH",
            "DYLD_INSERT_LIBRARIES": "QXC_PLUGIN_THIRD_PARTY_DS_DYLD_INSERT_LIBRARIES",
            "HOME": "QXC_PLUGIN_THIRD_PARTY_DS_HOME",
            "QXC_DATA_DIR": "QXC_PLUGIN_THIRD_PARTY_DS_QXC_DATA_DIR",
            "API_KEY": "QXC_PLUGIN_THIRD_PARTY_DS_API_KEY",
        }
        with mock.patch.object(dsr, "_declared_secrets", return_value=fake_secrets), \
             mock.patch.object(dsr, "_read_secret", side_effect=lambda k: f"val-{k}"):
            third_env = third_proc._child_env()
        check("第三方数据源不透传 QXC_DATA_DIR 与 PYTHONPATH",
              "QXC_DATA_DIR" not in third_env and "PYTHONPATH" not in third_env,
              str(sorted(third_env.keys())))
        check("第三方数据源 secrets 无法覆盖敏感保留环境变量（PATH/LD_PRELOAD/HOME 等）",
              third_env.get("PATH") != "val-QXC_PLUGIN_THIRD_PARTY_DS_PATH"
              and "LD_PRELOAD" not in third_env
              and "PYTHONSTARTUP" not in third_env
              and "LD_LIBRARY_PATH" not in third_env
              and "DYLD_INSERT_LIBRARIES" not in third_env
              and third_env.get("HOME") != "val-QXC_PLUGIN_THIRD_PARTY_DS_HOME"
              and "QXC_DATA_DIR" not in third_env,
              str({k: third_env.get(k) for k in fake_secrets}))
        check("第三方数据源普通密钥短名（API_KEY）正常注入",
              third_env.get("API_KEY") == "val-QXC_PLUGIN_THIRD_PARTY_DS_API_KEY",
              str(third_env.get("API_KEY")))

    # 3.4 计费熔断按 session_id 独立分桶与定向重置
    class _StubMeteredProc:
        plugin_id = "stub-metered"
        capabilities = {"source_name": "stub_cloud", "metered": True, "free_tools": []}

    stub_proc = _StubMeteredProc()
    cur_sid: dict[str, int | None] = {"sid": None}
    dsr.set_context_provider(lambda: {"session_id": cur_sid["sid"], "caller": "test"} if cur_sid["sid"] else {})
    try:
        with mock.patch.dict(os.environ, {"QXC_METERED_CALL_LIMIT": "2"}, clear=False):
            dsr.reset_metered_budget()
            # 会话 101 消费满 2 次配额
            cur_sid["sid"] = 101
            b1, _ = dsr._check_and_consume_metered_budget(stub_proc, "get_team")  # type: ignore[arg-type]
            b2, _ = dsr._check_and_consume_metered_budget(stub_proc, "get_team")  # type: ignore[arg-type]
            b3, _ = dsr._check_and_consume_metered_budget(stub_proc, "get_team")  # type: ignore[arg-type]
            check("会话 101 达到上限触发 METERED_BUDGET_EXCEEDED",
                  b1 is None and b2 is None and (b3 or {}).get("error", {}).get("type") == "METERED_BUDGET_EXCEEDED")

            # 会话 202 消费 1 次，不受会话 101 熔断影响
            cur_sid["sid"] = 202
            s2_first, _ = dsr._check_and_consume_metered_budget(stub_proc, "get_team")  # type: ignore[arg-type]
            check("在途会话 202 拥有独立配额桶",
                  s2_first is None and dsr.metered_budget_status(session_id=202)["used"] == 1)

            # 无 session_id 调用归桶 0
            cur_sid["sid"] = None
            s0_first, _ = dsr._check_and_consume_metered_budget(stub_proc, "get_team")  # type: ignore[arg-type]
            check("无 session_id 调用归入默认桶 0",
                  s0_first is None and dsr.metered_budget_status(session_id=0)["used"] == 1)

            # 定向重置会话 101，不应清空会话 202 与默认桶 0
            dsr.reset_metered_budget(session_id=101)
            check("定向 reset_metered_budget(session_id=101) 仅清会话 101，保留会话 202 与桶 0 计数",
                  dsr.metered_budget_status(session_id=101)["used"] == 0
                  and dsr.metered_budget_status(session_id=202)["used"] == 1
                  and dsr.metered_budget_status(session_id=0)["used"] == 1)

            # 无参重置清空全部桶
            dsr.reset_metered_budget()
            check("无参 reset_metered_budget() 清空全部桶",
                  dsr.metered_budget_status(session_id=202)["used"] == 0
                  and dsr.metered_budget_status(session_id=0)["used"] == 0)
    finally:
        dsr.set_context_provider(None)
        dsr.reset_metered_budget()


# ---------------------------------------------------------------------------
# 4. 插件开发命令行（scripts/qxc_plugin.py）：校验门禁、静态安全扫描与提交保护
# ---------------------------------------------------------------------------
def test_qxc_plugin_security() -> None:
    """验证保留 ID 拦截、前端子目录约束、静态代码安全扫描、validate 最小环境与 submit 防护。"""
    print("== 4. scripts/qxc_plugin.py 校验门禁、静态安全扫描与提交保护 ==")
    qp = _load_module("qxc_plugin_sec_test", ROOT / "scripts" / "qxc_plugin.py")

    # 4.1 静态校验不通过时不执行 _contract_self_test
    bad_plugin = TMP_ROOT / "bad-ds-plugin"
    (bad_plugin / "mcp").mkdir(parents=True, exist_ok=True)
    (bad_plugin / "mcp" / "server.py").write_text("print('should never run')\n", encoding="utf-8")
    # 故意缺少 author.name（触发静态校验错误）
    (bad_plugin / "qxc-plugin.json").write_text(json.dumps({
        "manifest_version": 2,
        "id": "bad-ds-plugin",
        "name": "坏插件",
        "version": "1.0.0",
        "description": "测试前置门禁",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": {
            "mcp": {"kind": "datasource", "runtime": "python", "entry": "mcp/server.py",
                    "datasource_spec": "qxc.datasource.v1"}
        },
    }, ensure_ascii=False), encoding="utf-8")

    with mock.patch.object(qp, "_contract_self_test") as m_contract:
        rc = qp.cmd_validate(Namespace(dir=str(bad_plugin), python=None, no_contract=False))
    check("cmd_validate 静态校验失败时不执行 _contract_self_test",
          rc == 1 and m_contract.call_count == 0, f"rc={rc}, calls={m_contract.call_count}")

    # 4.2 _contract_child_env 不透传宿主任意敏感环境变量
    probe_env_name = "UNRELATED_HOST_VAR"
    probe_env_val = secrets.token_hex(8)
    with mock.patch.dict(os.environ, {probe_env_name: probe_env_val}, clear=False):
        cenv = qp._contract_child_env(bad_plugin, {"id": "bad-ds-plugin"})
    check("_contract_child_env 仅保留最小白名单，不透传宿主敏感变量",
          probe_env_name not in cenv and cenv.get("QXC_PLUGIN_DIR") == str(bad_plugin),
          str(sorted(cenv.keys())))

    # 4.3 _multipart 清理 name / filename 中的引号与换行
    body, _ctype = qp._multipart({"k\"\r\nX-Injected: 1": "val"}, 'evil"\r\nX-Hdr: 1.zip', b"PK\x03\x04")
    header_part = body.split(b"PK\x03\x04")[0].decode("utf-8")
    check("_multipart 清理 name/filename 中的引号与 CR/LF（防头部注入）",
          "\r\nX-Injected:" not in header_part
          and "\r\nX-Hdr:" not in header_part
          and 'name="k_X-Injected: 1"' in header_part
          and 'filename="evil_X-Hdr: 1.zip"' in header_part,
          repr(header_part))

    # 4.4 _cloud_base 仅接受 https 或回环 http，拒绝普通明文 http
    with mock.patch.dict(os.environ, {"QXC_CLOUD_BASE_URL": "https://studio.qiuxiaoce.com/cloud/v1"}, clear=False):
        check("_cloud_base 允许 https 地址", qp._cloud_base() == "https://studio.qiuxiaoce.com/cloud/v1")
    with mock.patch.dict(os.environ, {"QXC_CLOUD_BASE_URL": "http://127.0.0.1:8700/cloud/v1"}, clear=False):
        check("_cloud_base 允许回环 http://127.0.0.1", qp._cloud_base() == "http://127.0.0.1:8700/cloud/v1")
    with mock.patch.dict(os.environ, {"QXC_CLOUD_BASE_URL": "http://localhost:8700/cloud/v1"}, clear=False):
        check("_cloud_base 允许回环 http://localhost", qp._cloud_base() == "http://localhost:8700/cloud/v1")
    lan_c = "192" + ".168"
    for bad_url in ("http://evil.example.com/cloud/v1", f"http://{lan_c}.1.5:8700/v1", "http://127.0.0.1.evil.com/v1"):
        rejected = False
        with mock.patch.dict(os.environ, {"QXC_CLOUD_BASE_URL": bad_url}, clear=False):
            try:
                qp._cloud_base()
            except ValueError:
                rejected = True
        check(f"_cloud_base 拒绝非回环明文地址 {bad_url}", rejected)

    # 4.5 cmd_submit / cmd_new / cmd_pack 校验包内 id、保留 id 与 version
    bad_zip = TMP_ROOT / "bad-id.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("qxc-plugin.json", json.dumps({"id": "../evil", "version": "1.0.0"}))
    with mock.patch.object(qp, "_post_zip") as m_post:
        rc_id = qp.cmd_submit(Namespace(zip=str(bad_zip), category="other", summary=""))
    check("cmd_submit 拒绝非法包内 id（不发起上传）", rc_id == 1 and m_post.call_count == 0)

    for reserved_id in ("builtin-demo", "builtin-evil", "official-local-import", "official-evil"):
        res_zip = TMP_ROOT / f"{reserved_id}.zip"
        with zipfile.ZipFile(res_zip, "w") as zf:
            zf.writestr("qxc-plugin.json", json.dumps({"id": reserved_id, "version": "1.0.0"}))
        with mock.patch.object(qp, "_post_zip") as m_post:
            rc_res = qp.cmd_submit(Namespace(zip=str(res_zip), category="other", summary=""))
        check(f"cmd_submit 拒绝内置/官方保留 id={reserved_id}", rc_res == 1 and m_post.call_count == 0)

    rc_new_res = qp.cmd_new(Namespace(template="asset-pack", id="builtin-probe", dir=str(TMP_ROOT / "res-new"), name=None))
    check("cmd_new 拒绝生成 builtin-* 保留标识插件骨架", rc_new_res == 1)

    bad_ver_zip = TMP_ROOT / "bad-ver.zip"
    with zipfile.ZipFile(bad_ver_zip, "w") as zf:
        zf.writestr("qxc-plugin.json", json.dumps({"id": "valid-plugin", "version": "1.0.0\r\n"}))
    with mock.patch.object(qp, "_post_zip") as m_post:
        rc_ver = qp.cmd_submit(Namespace(zip=str(bad_ver_zip), category="other", summary=""))
    check("cmd_submit 拒绝非法包内 version（不发起上传）", rc_ver == 1 and m_post.call_count == 0)

    # 4.6 静态代码安全扫描与前端子目录约束
    scan_dir = TMP_ROOT / "static-scan-plugin"
    (scan_dir / "backend").mkdir(parents=True, exist_ok=True)
    (scan_dir / "frontend" / "dist").mkdir(parents=True, exist_ok=True)
    (scan_dir / "index.js").write_text("export function registerPanel() {}\n", encoding="utf-8")
    (scan_dir / "qxc-plugin.json").write_text(json.dumps({
        "manifest_version": 2,
        "id": "acme-scan-probe",
        "name": "扫描探针",
        "version": "1.0.0",
        "author": {"name": "acme"},
        "description": "验证静态安全扫描与前端入口子目录约束。",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": {
            "backend": {"entry": "backend/plugin.py", "register": "register"},
            "frontend": {"entry": "index.js", "slots": ["sidebar"]},
        },
        "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": [], "notes": "只读"},
    }, ensure_ascii=False), encoding="utf-8")
    (scan_dir / "backend" / "plugin.py").write_text(
        "import qxc_credentials\nfrom app.config import DATA_DIR\n"
        "def register(ctx):\n    return open('credentials.env')\n",
        encoding="utf-8",
    )
    (scan_dir / "frontend" / "dist" / "bad.mjs").write_text(
        "fetch('/api/plugins/dev-mode'); fetch('/api/settings/llm'); fetch('/api/ops/run');\n",
        encoding="utf-8",
    )
    rep = qp.Report()
    qp._check_manifest(scan_dir, rep)
    qp._check_static_code_safety(scan_dir, rep)
    err_msgs = " | ".join(msg for _w, msg, _f in rep.errors)
    check("qxc_plugin 拦截根目录 frontend.entry", "独立子目录" in err_msgs, err_msgs)
    check("qxc_plugin 静态扫描拦截 import qxc_credentials 与 app.*",
          "qxc_credentials" in err_msgs and "app.config" in err_msgs, err_msgs)
    check("qxc_plugin 静态扫描拦截直接访问 credentials.env", "credentials.env" in err_msgs, err_msgs)
    check("qxc_plugin 静态扫描拦截前端脚本直连高敏主站端点",
          "/api/plugins/dev-mode" in err_msgs and "/api/settings/llm" in err_msgs and "/api/ops/" in err_msgs,
          err_msgs)

    # Python 语法错误同样报错且阻止 pack
    (scan_dir / "backend" / "syntax_bad.py").write_text("def broken(:\n", encoding="utf-8")
    rep_syn = qp.Report()
    qp._check_static_code_safety(scan_dir, rep_syn)
    check("qxc_plugin 静态扫描拦截 Python 语法错误",
          any("语法" in msg for _w, msg, _f in rep_syn.errors), str(rep_syn.errors))
    rc_pack_bad = qp.cmd_pack(Namespace(dir=str(scan_dir), out=str(TMP_ROOT / "out"), sign_hint=False))
    check("cmd_pack 在静态安全扫描未通过时拒绝产出 zip", rc_pack_bad == 1)


# ---------------------------------------------------------------------------
# 5. 签名密钥脚本、账本解压炸弹防护与本地标准库阵容合并
# ---------------------------------------------------------------------------
def test_scripts_and_store() -> None:
    """验证私钥拒绝生成在仓内、zstd 64MB 流式上限与本地导入阵容合并。"""
    print("== 5. 签名脚本、账本解压炸弹防护与本地阵容合并 ==")

    # 5.1 scripts/remote_signing_key.py 拒绝在仓库目录内生成私钥
    rsk = _load_module("qxc_rsk_sec_test", ROOT / "scripts" / "remote_signing_key.py")
    inside_repo = ROOT / "data" / "_should_never_create_test_key.pem"
    rc_in = rsk.cmd_generate(str(inside_repo))
    check("remote_signing_key.cmd_generate 拒绝写入仓库内路径",
          rc_in != 0 and not inside_repo.exists(), f"rc={rc_in}")

    outside_key = TMP_ROOT / "keys" / "remote-test.key"
    rc_out = rsk.cmd_generate(str(outside_key))
    mode = outside_key.stat().st_mode & 0o777 if outside_key.is_file() else 0
    check("remote_signing_key.cmd_generate 允许仓库外路径且权限为 0600",
          rc_out == 0 and outside_key.is_file() and mode == 0o600,
          f"rc={rc_out}, mode={oct(mode)}")

    # 5.2 ledger/sync.py 分块流式解压与 64MB 防炸弹上限
    lsync = _load_module("qxc_ledger_sync_sec_test", ROOT / "ledger" / "sync.py")
    sess_dir = TMP_ROOT / "sessions" / "proj" / "sess-01"
    sess_dir.mkdir(parents=True, exist_ok=True)
    ok_zst = sess_dir / "session.v4.jsonl.zstd"
    cctx = zstandard.ZstdCompressor()
    sample_line = json.dumps({
        "type": "assistant/message",
        "seq": 1,
        "time": 1760000000000,
        "data": {
            "turn": 1,
            "step": 1,
            "usage": {"inputTokens": 100, "outputTokens": 50, "totalTokens": 150},
            "message": {"source": {"provider": "test", "model": "test-m"}},
        },
    }) + "\n"
    ok_zst.write_bytes(cctx.compress(sample_line.encode("utf-8")))
    recs = list(lsync.extract_records(str(ok_zst), 0))
    check("ledger/sync.py 流式解压正常会话日志并提取 usage",
          len(recs) == 1 and recs[0]["input_tokens"] == 100 and recs[0]["output_tokens"] == 50,
          str(recs))

    # 真实构造超过 64MB 的零字节 zstd 压缩炸弹（压缩后仅数 KB）
    bomb_zst = sess_dir / "bomb.v4.jsonl.zstd"
    with open(bomb_zst, "wb") as fh:
        with cctx.stream_writer(fh) as writer:
            zero_block = b" " * (1024 * 1024)
            for _ in range(65):
                writer.write(zero_block)
    bomb_blocked = False
    try:
        list(lsync.extract_records(str(bomb_zst), 0))
    except ValueError as exc:
        bomb_blocked = "64MB" in str(exc) or "上限" in str(exc)
    check("ledger/sync.py 拦截超过 64MB 的 .zstd 解压炸弹", bomb_blocked)

    # 5.3 qxc_football_store.py _from_json 修复与 squads 增量合并
    import qxc_football_store as fb_store

    check("_from_json 正常解析合法 JSON 并在损坏时回退默认值",
          fb_store._from_json('[{"name":"甲"}]', []) == [{"name": "甲"}]
          and fb_store._from_json("{bad-json", []) == []
          and fb_store._from_json(None, []) == [])

    fb_store.init_football_db()
    fb_store.mirror_local_import_rows("squads", [
        {"team_id": "local:T1", "player_name": "球员甲", "number": 9, "position": "FW", "age": 24},
    ], batch_id="b1")
    # 第二批写入同一 team_id：修复前此处会因 _from_json 未定义抛 NameError
    fb_store.mirror_local_import_rows("squads", [
        {"team_id": "local:T1", "player_name": "球员乙", "number": 10, "position": "MF", "age": 26},
    ], batch_id="b2")
    with fb_store.db() as conn:
        row = conn.execute("SELECT count, squad_json FROM squads WHERE team_id = 'local:T1'").fetchone()
    players = json.loads(row["squad_json"]) if row else []
    names = {p["name"] for p in players}
    check("qxc_football_store.mirror_local_import_rows('squads') 正常合并同队多批次名单（无 NameError）",
          row is not None and row["count"] == 2 and names == {"球员甲", "球员乙"},
          f"row={dict(row) if row else None}")


def main() -> int:
    """顺序执行全部安全回归测试并清理临时目录。"""
    try:
        test_cloud_plugin_security()
        test_mcp_server_security()
        test_datasource_router_security()
        test_qxc_plugin_security()
        test_scripts_and_store()
    finally:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)
    print(f"\n安全回归（MCP/插件/脚本/存储）：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
