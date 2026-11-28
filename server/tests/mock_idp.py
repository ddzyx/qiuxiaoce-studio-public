#!/usr/bin/env python3
"""本地桩授权服务器（专用开发夹具，模拟球小策账号服务授权端点）。

模拟契约的五端点（authorize/token/revoke/devices/me），内存态、重启即清。
仅用于客户端闭环联调与回归测试。

扩展：workbench 远程管理桩（remote-config / help-docs）——
abv2-workbench-admin 插件部署前，供客户端联调；
help-docs 动态代理球小策官网公开的 creator_doc REST（内容本就公开发布），
mock 数据即真实数据。remote-config 为写死样例。

启动：server/.venv/bin/python server/tests/mock_idp.py   # 127.0.0.1:8622
联调：server/.env 设 QXC_AUTH_BASE_URL=http://127.0.0.1:8622 后重启后端
"""
import hashlib
import os
import secrets
import sys
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

app = FastAPI(title="球小策工作台 mock IdP（P3-1 桩）")

# 内存态
_CODES: dict[str, dict] = {}      # code -> {client_id, redirect_uri, challenge, expires_at, device_name}
_PARS: dict[str, dict] = {}       # request_uri -> {client_id, redirect_uri, state, challenge, expires_at, device_name}
_TOKENS: dict[str, dict] = {}     # token_hash -> {type, device, expires_at, revoked, user}
_DEVICE_SEQ = 0

PROFILE = {
    "wp_user_id": 12345,
    "display_name": "大地主",
    "avatar_url": "",
    "points_balance": 666,
    "subscription_status": "active",
    "subscription_expire_at": "2027-10-04",
}


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _pkce_challenge(verifier: str) -> str:
    """与客户端 pkce.py 同口径：BASE64URL(SHA256(verifier)) 无填充。"""
    import base64
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


@app.post("/wp-json/abv2-auth/v1/authorize-par")
async def authorize_par(req: Request):
    """PAR：redirect_uri 等服务器对服务器预注册，返回一次性 request_uri。"""
    body = await req.json()
    if body.get("client_id") != "qiuxiaoce-workbench":
        return JSONResponse({"error": "invalid_client"}, status_code=401)
    # 远程接入 R2：允许直接给绝对 redirect_uri（独立域名回调，替代 loopback 端口）
    web_redirect = str(body.get("redirect_uri") or "").strip()
    if web_redirect:
        if not web_redirect.startswith(("http://", "https://")):
            return JSONResponse({"error": "invalid_redirect_uri"}, status_code=400)
        redirect_uri = web_redirect
    else:
        port = int(body.get("port", 0))
        if not (1024 <= port <= 65535):
            return JSONResponse({"error": "invalid_port"}, status_code=400)
        redirect_uri = f"http://127.0.0.1:{port}/callback"
    request_uri = "par-" + secrets.token_urlsafe(24)
    _PARS[request_uri] = {
        "client_id": body["client_id"], "redirect_uri": redirect_uri,
        "state": body.get("state", ""), "challenge": body.get("code_challenge", ""),
        "device_name": body.get("device_name", "Mock 设备"), "expires_at": time.time() + 300,
    }
    return {"request_uri": request_uri, "expires_in": 300}


@app.get("/wp-json/abv2-auth/v1/authorize")
async def authorize(client_id: str, request_uri: str = ""):
    """授权确认页：凭 request_uri 取 PAR 参数（GET 渲染 / POST 消费）。"""
    par = _PARS.get(request_uri)
    if not par or par["expires_at"] < time.time():
        return HTMLResponse("<meta charset='utf-8'><h2>授权请求已过期，请从工作台重新发起</h2>", status_code=400)
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>模拟授权确认页</title></head>
<body style="font-family:sans-serif;max-width:420px;margin:80px auto;text-align:center">
<h2>球小策工作台 请求授权（本地桩）</h2>
<p>客户端：<code>{par['client_id']}</code></p>
<p>设备：<code>{par['device_name']}</code></p>
<form method="post" action="/wp-json/abv2-auth/v1/authorize" style="display:flex;gap:12px;justify-content:center">
<input type="hidden" name="client_id" value="{par['client_id']}">
<input type="hidden" name="request_uri" value="{request_uri}">
<button name="user_action" value="confirm" style="padding:10px 28px;font-size:15px">同意</button>
<button name="user_action" value="deny" style="padding:10px 28px;font-size:15px">拒绝</button>
</form></body></html>"""
    return HTMLResponse(html)


@app.post("/wp-json/abv2-auth/v1/authorize")
async def authorize_confirm(client_id: str = Form(""), request_uri: str = Form(""), user_action: str = Form("")):
    par = _PARS.get(request_uri)
    if not par or par["expires_at"] < time.time():
        return HTMLResponse("<meta charset='utf-8'><h2>授权请求已过期</h2>", status_code=400)
    del _PARS[request_uri]  # 一次性
    sep = "&" if "?" in par["redirect_uri"] else "?"
    if user_action != "confirm":
        return RedirectResponse(f"{par['redirect_uri']}{sep}state={par['state']}&error=access_denied", status_code=302)
    code = secrets.token_urlsafe(24)
    _CODES[code] = {
        "client_id": par["client_id"], "redirect_uri": par["redirect_uri"],
        "challenge": par["challenge"], "expires_at": time.time() + 60,
        "device_name": par["device_name"],
    }
    return RedirectResponse(f"{par['redirect_uri']}{sep}code={code}&state={par['state']}", status_code=302)


@app.post("/wp-json/abv2-auth/v1/token")
async def token(req: Request):
    body = await req.json()
    if body.get("grant_type") == "authorization_code":
        rec = _CODES.get(body.get("code", ""))
        if not rec or rec["expires_at"] < time.time():
            return JSONResponse({"error": "invalid_code"}, status_code=400)
        if _pkce_challenge(body.get("code_verifier", "")) != rec["challenge"]:
            return JSONResponse({"error": "pkce_mismatch"}, status_code=400)
        # web redirect_uri 形态（R2）：与 PAR 注册的回调地址必须完全一致
        if "redirect_uri" in body or "port" in body:
            want = body.get("redirect_uri") or f"http://127.0.0.1:{int(body.get('port', 0))}/callback"
            if want != rec["redirect_uri"]:
                return JSONResponse({"error": "redirect_uri_mismatch"}, status_code=400)
        del _CODES[body["code"]]  # 一次性
        return _issue(rec["client_id"], rec["device_name"])
    if body.get("grant_type") == "refresh_token":
        th = _h(body.get("refresh_token", ""))
        rec = _TOKENS.get(th)
        if not rec or rec["type"] != "refresh" or rec["revoked"] or rec["expires_at"] < time.time():
            return JSONResponse({"error": "invalid_refresh_token"}, status_code=400)
        rec["revoked"] = True  # 轮换：旧 refresh 立即作废
        return _issue(rec["client_id"], rec["device"])
    return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)


def _issue(client_id: str, device: str) -> dict:
    global _DEVICE_SEQ
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    now = time.time()
    _TOKENS[_h(access)] = {"type": "access", "client_id": client_id, "device": device,
                           "expires_at": now + 7200, "revoked": False}
    _TOKENS[_h(refresh)] = {"type": "refresh", "client_id": client_id, "device": device,
                            "expires_at": now + 30 * 86400, "revoked": False, "seq": _DEVICE_SEQ}
    _DEVICE_SEQ += 1
    return {"access_token": access, "refresh_token": refresh,
            "expires_in": 7200, "scope": "profile points.read subscription.read"}


@app.get("/wp-json/abv2-auth/v1/me")
async def me(request: Request):
    th = _h(request.headers.get("x-abv2-token") or request.headers.get("authorization", "Bearer ").replace("Bearer ", ""))
    rec = _TOKENS.get(th)
    if not rec or rec["type"] != "access" or rec["revoked"] or rec["expires_at"] < time.time():
        return JSONResponse({"error": "invalid_token"}, status_code=401)
    return PROFILE


@app.get("/wp-json/abv2-auth/v1/devices")
async def devices(request: Request):
    th = _h(request.headers.get("x-abv2-token") or request.headers.get("authorization", "Bearer ").replace("Bearer ", ""))
    rec = _TOKENS.get(th)
    if not rec or rec["type"] != "access" or rec["revoked"]:
        return JSONResponse({"error": "invalid_token"}, status_code=401)
    out, seen = [], {}
    for t, r in _TOKENS.items():
        if r["type"] != "refresh" or r["revoked"] or r["expires_at"] < time.time():
            continue
        key = r["device"]
        if key in seen:
            continue
        seen[key] = True
        out.append({"device_id": f"dev-{r['seq']}", "device_name": key,
                    "current": key == rec["device"]})
    return out


@app.post("/wp-json/abv2-auth/v1/revoke")
async def revoke(req: Request):
    body = await req.json()
    if body.get("device_id") is not None:
        want = body["device_id"]
        for r in _TOKENS.values():
            if r.get("seq") is not None and f"dev-{r['seq']}" == want:
                r["revoked"] = True
        return {"ok": True}
    th = _h(body.get("token", ""))
    if th in _TOKENS:
        _TOKENS[th]["revoked"] = True
    return {"ok": True}


# ---------------------------------------------------------------------------
# workbench 远程管理桩（2026-10-06 帮助中心/公告/熔断联调）
# ---------------------------------------------------------------------------

# 球小策官网公开读接口的网关密钥：creator_doc 内容本就公开发布，此处仅用于绕过网关匿名拦截。
# 凭据纪律：不硬编码——联调前在 D 类测试凭据文件 server/.env.test 配 QXC_MOCK_PROD_SECRET。

_PROD = "https://www.qiuxiaoce.com"


def _prod_secret() -> str:
    """现读测试凭据（经唯一凭据入口，D 类文件优先、环境变量兜底）。"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from qxc_credentials import get_credential

    return get_credential("QXC_MOCK_PROD_SECRET")
_WB_CACHE: dict[str, tuple[float, object]] = {}


def _prod_get(path: str, params: dict | None = None) -> object:
    """带 60s 内存缓存地拉生产 wp/v2 公开数据；失败抛异常（客户端走降级）。"""
    secret = _prod_secret()
    if not secret:
        raise RuntimeError("mock 桩未配置 QXC_MOCK_PROD_SECRET，无法代理生产数据（写入 server/.env.test，见 .env.example）")
    key = f"{path}?{params or ''}"
    hit = _WB_CACHE.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    resp = httpx.get(
        f"{_PROD}/wp-json/wp/v2/{path}", params=params,
        headers={"X-App-Secret": secret}, timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    _WB_CACHE[key] = (time.time() + 60, data)
    return data


def _doc_item(p: dict) -> dict:
    return {
        "id": p["id"], "slug": p["slug"], "title": p["title"]["rendered"],
        "order": 0, "badge": "", "read_time": "",
        "excerpt": (p.get("excerpt") or {}).get("rendered", ""),
        "modified": p["modified"], "featured": False,
    }


@app.get("/wp-json/abv2-auth/v1/workbench/remote-config")
async def wb_remote_config():
    """写死样例：公告两种类型 + 展示位组合；功能全开；版本样例；推荐两篇。"""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "ok": True,
        "revision": 1,
        "server_time": int(time.time()),
        "notices": [
            {
                "id": "mock-welcome",
                "type": "info",
                "title": "帮助中心上线",
                "content": "离线指南已内置创作者学院 65+ 篇文档，从「认知破局」到「智能体实战」一站式阅读。入口在顶栏离线指南。",
                "display": ["banner", "modal", "bell"],
                "start_at": "", "end_at": "",
            },
            {
                "id": "mock-maint",
                "type": "warning",
                "title": "云端数据源例行维护",
                "content": "本周六 02:00-04:00 云端数据源例行维护，期间请切换「本地演示包」浏览演示数据。",
                "display": ["banner"],
                "start_at": "", "end_at": "",
            },
        ],
        "features": {
            "chat": {"enabled": True, "message": ""},
            "cloud_data": {"enabled": True, "message": ""},
            "materials": {"enabled": True, "message": ""},
            "store": {"enabled": True, "message": ""},
            "cloud_sync": {"enabled": True, "message": ""},
            "custom_model": {"enabled": True, "message": ""},
        },
        "version": {
            "latest": "0.2.0",
            "min_required": "0.1.0",
            "notes_md": "### 帮助文档\n- 新增离线指南，接入创作者学院文档\n- 支持公告下发与功能远程开关",
            "download_url": f"{_PROD}/creator-docs/",
        },
        "help": {"featured_slugs": ["why-ai-football-prediction-is-fake"]},
        "fetched_at": now,
    }


@app.get("/wp-json/abv2-auth/v1/workbench/help-docs")
async def wb_help_docs(request: Request):
    """列表（章节树 + 平铺）/ 单篇（content_html）。动态代理生产 creator_doc。"""
    slug = request.query_params.get("slug", "")
    try:
        if slug:
            rows = _prod_get("creator_doc", {
                "slug": slug, "_fields": "id,slug,title,content,modified,excerpt",
            })
            if not rows:
                return JSONResponse({"code": "not_found", "message": "文档不存在"}, status_code=404)
            p = rows[0]
            item = _doc_item(p)
            item["content_html"] = p["content"]["rendered"]
            return {"ok": True, "doc": item}
        cats = _prod_get("creator_doc_cat", {
            "per_page": 50, "_fields": "id,name,slug,description",
        })
        # 自定义分类法在 wp/v2 的字段名就是 taxonomy 名（creator_doc_cat），不是 categories
        posts = _prod_get("creator_doc", {
            "per_page": 100, "orderby": "menu_order", "order": "asc",
            "_fields": "id,slug,title,modified,excerpt,creator_doc_cat",
        })
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"code": "upstream_error", "message": str(e)}, status_code=502)

    by_id = {p["id"]: _doc_item(p) for p in posts}
    cat_of = {c["id"]: c for c in cats}
    tree = []
    flat = []
    seen: set[int] = set()
    for c in sorted(cats, key=lambda x: int(x.get("description") or 99)):
        docs = []
        for p in posts:
            if c["id"] in p.get("creator_doc_cat", []):
                docs.append(by_id[p["id"]])
                seen.add(p["id"])
        tree.append({
            "id": c["id"], "name": c["name"], "slug": c["slug"],
            "order": int(c.get("description") or 99), "docs": docs,
        })
    for p in posts:
        if p["id"] not in seen:
            flat.append(by_id[p["id"]])
    return {
        "ok": True, "tree": tree,
        "docs": [d for d in by_id.values()],
        "help": {"featured_slugs": ["why-ai-football-prediction-is-fake"]},
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8622, log_level="warning")
