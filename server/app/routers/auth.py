"""账号授权 API：登录发起 / 状态 / 退出本机 / 退出其他设备。

登录流程（P3 详设定版）：
  POST /login → 后端起一次性 loopback 回调服务并返回 authorize_url →
  前端 window.open → 用户在球小策授权页授权 → 302 回本机 → 后端换令牌落盘 →
  前端轮询 GET /status 转 linked。
服务器模式走 Web 回调：POST /web-login → 授权页 → GET /web-callback 换令牌落盘。

接口契约：本模块用 QxcRoute 自动套统一外壳（成功说明登记在
app/contract/routes_notes/auth.py），端点只返回业务数据；失败一律
raise QxcError(注册表错误码)。例外：/web-callback 是 302 重定向（原样放行）；
/web-login 需要下发 nonce cookie，手工构造 JSONResponse(success_body(...))。

安全口径（凭据纪律）：OAuth 回调日志、错误 context 与响应体绝不出现 code /
令牌 / 完整 URL 查询串；外部服务原文一律先经 issuer_detail() 去查询串并截断。
"""
import asyncio
import logging
import os
import platform
import time
import uuid
from typing import Literal
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter
from pydantic import BaseModel

from ..auth import (
    LoopbackCallback, TokenError, TokenTransientError, bind_epoch_getter, challenge_from_verifier,
    clear_tokens, exchange_code, ensure_access, fetch_me, load_identity,
    load_tokens, new_state, new_verifier, revoke, save_identity, save_tokens,
)
from ..config import AUTH_CLIENT_ID
from ..contract import QxcError, QxcRoute, ok
from ..services import creator_service, endpoints

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"], route_class=QxcRoute)

# 绑定令牌层的世代读取器：logout 递增世代后，在途刷新/资料写回据此作废
# （auth.routers → auth.tokens 单向依赖，tokens 通过注入的 getter 取数，
#  避免 tokens import routers 造成循环引用）。
bind_epoch_getter(lambda: _auth_epoch)

# 客户端注册口径统一在 config.py；授权服务器地址走端点表（清单下发后自动切换，
# 地址失效时 endpoints.request 会把失败记进端点表并换下一个候选重试一次）。
CLIENT_ID = AUTH_CLIENT_ID
SCOPE = "profile points.read subscription.read"
PENDING_TTL = 300  # 授权等待 5 分钟

# 进行中的登录（login_id -> 会话对象）；新登录替换旧登录
_pending: dict[str, dict] = {}
# /me 资料缓存（60s），避免前端轮询高频打授权服务器。
# "token" 记录该缓存对应的 access_token：换号/刷新后令牌不同即失效，杜绝跨账号串号。
_me_cache: dict = {"data": None, "at": 0.0, "token": None}
# 授权世代：login/logout 递增。在途的登录收尾只有世代一致才允许落盘，
# 防止「登出后旧登录回调才回来」把已登出的账号又写回本地。
_auth_epoch = 0


def _bump_epoch() -> int:
    global _auth_epoch
    _auth_epoch += 1
    return _auth_epoch


def _drop_me_cache() -> None:
    _me_cache["data"], _me_cache["at"], _me_cache["token"] = None, 0.0, None


def _status_payload(**fields) -> dict:
    """状态响应统一携带 server_mode=False（本地/桌面单实例模式）。"""
    return {"server_mode": False, **fields}


def issuer() -> str:
    """当前授权的球小策账号服务基址（端点表首选；默认值来自 config.AUTH_ISSUER）。"""
    return endpoints.get("auth")


def _issuer_api(path: str) -> str:
    """拼接授权服务器接口地址（登录链路各处统一用它，不写死域名）。"""
    return f"{issuer()}/wp-json/abv2-auth/v1/{path}"


# error.context.detail 的硬上限（契约：外部服务文本去查询串后截断 200 字）
MAX_DETAIL = 200


def issuer_detail(text: object, limit: int = MAX_DETAIL) -> str:
    """把外部服务文本整理成可安全放进 error.context.detail 的片段。

    规则（凭据纪律 + 接口契约）：
    1. 压成单行：外部文本可能带换行，避免污染日志与响应；
    2. 从第一个 ? 或 # 起整段丢弃：OAuth 的 code / state / request_uri 都在查询串里，
       授权服务器报错也常回显请求 URL，一律不外带；
    3. 截断到 limit 字（默认 200）。

    Args:
        text: 原始文本（异常消息、回调 reason 等）。
        limit: 保留的最大字符数。
    Returns:
        安全的单行摘要；原文为空时返回固定中文兜底。
    """
    line = " ".join(str(text or "").split())
    if not line:
        return "外部服务未给出说明"
    cuts = [line.find(sep) for sep in ("?", "#")]
    cut = min([c for c in cuts if c != -1] or [len(line)])
    if cut < len(line):
        line = line[:cut] + "（已隐去查询串）"
    return line[:limit]


def issuer_unreachable(err: BaseException | str) -> QxcError:
    """授权服务器网络不可达 → AUTH_SERVER_UNREACHABLE（可重试，detail 已去查询串）。"""
    detail = err if isinstance(err, str) else f"{type(err).__name__}: {err}"
    return QxcError("AUTH_SERVER_UNREACHABLE", detail=issuer_detail(detail))


def issuer_rejected(status: int, detail: str) -> QxcError:
    """授权服务器返回非成功状态 → AUTH_SERVER_REJECTED（带上状态码与中文原因）。"""
    return QxcError("AUTH_SERVER_REJECTED", status=status, detail=detail)


def token_error(err: TokenError) -> QxcError:
    """令牌层错误 → 注册表错误码：确实没登录按未登录，其余按令牌失效（都保留 401）。"""
    code = "AUTH_NOT_LOGGED_IN" if str(err) == "未登录" else "AUTH_TOKEN_INVALID"
    return QxcError(code, detail=issuer_detail(err))


def _expire_pending() -> None:
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v["created_at"] > PENDING_TTL]:
        sess = _pending.pop(k)
        sess["loopback"].stop()


@router.post("/login")
async def login():
    """发起一次本机登录：返回 authorize_url 与 login_id（前端 window.open 后轮询 /status）。

    可随时重新发起：新登录替换旧会话并停掉旧回调服务（失败的授权不必等 5 分钟过期）。

    Raises:
        QxcError: AUTH_SERVER_UNREACHABLE / AUTH_SERVER_REJECTED（授权服务器不可达或拒绝预注册）。
    """
    _expire_pending()
    for v in _pending.values():
        v["loopback"].stop()
    _pending.clear()
    epoch = _bump_epoch()  # 新登录开启新世代，旧世代在途收尾作废
    verifier, state = new_verifier(), new_state()
    loopback = LoopbackCallback(state, timeout=PENDING_TTL)
    port = loopback.start()
    redirect_uri = loopback.redirect_uri
    device_name = os.environ.get("QXC_DEVICE_NAME") or platform.node() or "球小策工作台"
    # PAR（RFC 9126）：redirect_uri 含 127.0.0.1 会触发站点 WAF 的 SSRF 规则——
    # 参数经服务器对服务器 JSON 预注册，浏览器 URL 只带一次性 request_uri。
    par_payload = {
        "client_id": CLIENT_ID,
        "port": port,
        "state": state,
        "code_challenge": challenge_from_verifier(verifier),
        "code_challenge_method": "S256",
        "scope": SCOPE,
        "device_name": device_name,
    }
    try:
        resp = await endpoints.request("auth", "POST", "/wp-json/abv2-auth/v1/authorize-par",
                                       base=issuer(), json=par_payload, timeout=15)
    except endpoints.EndpointUnreachable as e:  # 端点表候选都用尽：如实报不可达
        loopback.stop()  # PAR 失败立即释放本机回调端口与处理线程（此前等 5 分钟定时器自焚）
        raise issuer_unreachable(e.last_error) from None
    if resp.status_code != 200:
        loopback.stop()
        raise issuer_rejected(resp.status_code, "授权请求预注册接口未返回成功状态，未取得 request_uri")
    try:
        request_uri = resp.json().get("request_uri", "")
    except Exception:  # noqa: BLE001 响应不是 JSON：内容不回显（可能回显一次性请求凭据）
        request_uri = ""
    if not isinstance(request_uri, str) or not request_uri:
        loopback.stop()
        raise issuer_rejected(resp.status_code, "授权请求预注册响应里缺少可用的 request_uri")
    params = urlencode({"client_id": CLIENT_ID, "request_uri": request_uri})
    login_id = uuid.uuid4().hex[:12]
    _pending[login_id] = {
        "state": state, "verifier": verifier, "port": port,
        "redirect_uri": redirect_uri, "loopback": loopback,
        "created_at": time.time(), "epoch": epoch,
    }
    save_identity(auth_status="pending")
    asyncio.create_task(_finalize_login(login_id))
    return ok(
        {
            "login_id": login_id,
            "authorize_url": f"{_issuer_api('authorize')}?{params}",
            "expires_in": PENDING_TTL,
        },
        msg="已生成登录授权地址，等待浏览器完成授权",
    )


async def _finalize_login(login_id: str) -> None:
    """后台等待回调并完成换令牌：结果只体现在 /status（linked/unlinked）。"""
    sess = _pending.get(login_id)
    if not sess:
        return
    epoch = sess.get("epoch")

    def _stale() -> bool:
        return epoch != _auth_epoch

    try:
        result = await asyncio.to_thread(sess["loopback"].wait, PENDING_TTL)
        if _stale():
            logger.info("登录收尾作废（login_id=%s，已登出/重新登录）", login_id)
            return
        if not result or result.get("error"):
            # 只记归类后的短原因（如 state_mismatch / access_denied），不记回调查询串
            reason = issuer_detail((result or {}).get("error") or "timeout", 40)
            logger.warning("授权未完成（login_id=%s）：%s", login_id, reason)
            if load_identity().get("auth_status") == "pending":
                save_identity(auth_status="unlinked")
            return
        tokens = await exchange_code(issuer(), CLIENT_ID, result["code"], sess["verifier"], sess["port"])
        if _stale():
            # 换令牌期间用户已登出/重新发起：丢弃结果，不落盘
            logger.info("登录结果丢弃（login_id=%s，世代已变更）", login_id)
            return
        save_tokens(tokens)
        _drop_me_cache()
        # 用户资料在 /status 首次拉取时回写昵称；此处先落绑定态
        save_identity(identity_type="wp_linked", auth_status="linked")
        logger.info("WP 账号授权完成（login_id=%s）", login_id)
        # 登录成功即领取账号的数据密钥（数据源直接消费账号点数）；失败不阻塞登录态
        try:
            await creator_service.fetch_key(force=True)
            logger.info("已领取球小策开放平台数据密钥（复用账号点数）")
        except Exception as e:  # noqa: BLE001
            logger.warning("领取数据密钥失败（可在「数据源」面板重试）：%s", e)
    except Exception as e:  # noqa: BLE001
        logger.exception("登录收尾失败（login_id=%s）: %s", login_id, e)
        if not _stale() and load_identity().get("auth_status") == "pending":
            save_identity(auth_status="unlinked")
    finally:
        _pending.pop(login_id, None)


@router.get("/status")
async def status():
    """登录态与权益资料（脱敏，无令牌外泄）。前端 1s 轮询 pending 态。

    恒定返回 200 + 状态数据（不抛 401）：这是轮询接口，登录失败/令牌失效本身就是要
    告知的状态，用 data.status=expired/unlinked 表达，避免前端把轮询错误当故障。

    瞬态故障（服务 5xx/限流/网络抖动）不再误判为「登录过期」：
    保持 linked 与本地身份，仅附 degraded 标记与原因（此前刷新 503 会清令牌强制重登）。
    """
    _expire_pending()
    # 世代快照：fetch_me 期间 logout/重登会让 _auth_epoch 变化，迟到资料据此作废
    epoch_at_entry = _auth_epoch
    tokens = load_tokens()
    if tokens:
        try:
            access = await ensure_access(issuer(), CLIENT_ID)
        except TokenTransientError as e:
            # 刷新暂时失败：令牌仍在、登录链未失效——如实降级展示，不清身份不删令牌
            _drop_me_cache()
            identity = load_identity()
            return _status_payload(
                linked=True, status="linked", degraded=True,
                display_name=identity.get("display_name"),
                avatar_url="",
                message=str(e),
                wp_user_id=identity.get("wp_user_id"),
            )
        except TokenError as e:
            _drop_me_cache()
            save_identity(auth_status="expired", wp_user_id=None)
            return _status_payload(linked=False, status="expired", message=str(e))
        def _stale_after_logout() -> bool:
            """fetch_me 在途期间 logout/重登 ⇒ 该响应属于旧世代，全部作废。"""
            return _auth_epoch != epoch_at_entry

        now = time.time()
        # 缓存有效性同时看令牌：令牌变更（重新登录/换号）立即失效，避免展示上一个账号资料
        if _me_cache["data"] is None or _me_cache["token"] != access or now - _me_cache["at"] > 60:
            try:
                me_fresh = await fetch_me(issuer(), access)
            except TokenTransientError as e:
                # 权益接口临时不可用：登录态照常，附上降级说明（资料用本地身份兜底）
                identity = load_identity()
                return _status_payload(
                    linked=True, status="linked", degraded=True,
                    display_name=identity.get("display_name"),
                    avatar_url=identity.get("avatar_url") or "",
                    message=str(e),
                    wp_user_id=identity.get("wp_user_id"),
                )
            except TokenError as e:
                if not _stale_after_logout():
                    _drop_me_cache()
                    save_identity(auth_status="expired", wp_user_id=None)
                return _status_payload(linked=False, status="expired", message=str(e))
            if _stale_after_logout():
                # fetch_me 返回前已 logout/重登：本次资料不缓存、不回写
                return _status_payload(linked=False, status="unlinked", message="登录状态已更新，请刷新")
            _me_cache["data"], _me_cache["token"], _me_cache["at"] = me_fresh, access, now
        me = _me_cache["data"] or {}
        # 世代复查：fetch_me 返回前用户已 logout/重新登录 ⇒ 本次资料作废，
        # 不回写身份（此前迟到响应会把刚刚退出登录的账号重新写回 linked）
        if _auth_epoch != epoch_at_entry:
            _drop_me_cache()
            return _status_payload(linked=False, status="unlinked", message="登录状态已更新，请刷新")
        identity = load_identity()
        if identity.get("wp_user_id") != me.get("wp_user_id") or identity.get("auth_status") != "linked":
            # 首次绑定/换号/状态残留：回写 WP 用户 ID 与绑定态到本地身份文件
            identity = save_identity(identity_type="wp_linked", auth_status="linked",
                                     wp_user_id=me.get("wp_user_id"))
        if me.get("creator_credits") is not None:
            from ..services import creator_service

            creator_service.sync_cached_credits(
                me.get("creator_credits"),
                tier=me.get("creator_tier"),
            )
        return _status_payload(
            linked=True,
            status="linked",
            display_name=me.get("display_name") or identity.get("display_name"),
            avatar_url=me.get("avatar_url") or "",
            points_balance=me.get("points_balance"),
            subscription_status=me.get("subscription_status") or "none",
            subscription_expire_at=me.get("subscription_expire_at"),
            creator_tier=me.get("creator_tier"),
            creator_credits=me.get("creator_credits"),
            wp_user_id=identity.get("wp_user_id"),
        )

    if _pending:
        return _status_payload(linked=False, status="pending", message="等待授权完成…")
    # pending 不持久：后端重启后内存登录会话已清空，身份文件残留的 pending 自愈回 unlinked
    ident_status = load_identity().get("auth_status", "unlinked")
    if ident_status == "pending":
        save_identity(auth_status="unlinked")
        ident_status = "unlinked"
    return _status_payload(linked=False, status=ident_status)


@router.post("/logout")
async def logout():
    """退出本机：撤销 refresh（整链）+ 清本地令牌 + 身份回未绑定。

    撤销请求是 best effort（网络不通也照常本地退出），因此本端点不会因授权服务器
    不可达而失败。data.unlinked 恒为 true，data.server_side_revoked 说明本次是否
    真的把 refresh 令牌交给了授权服务器撤销。
    """
    _bump_epoch()  # 作废所有在途登录收尾
    for v in _pending.values():
        v["loopback"].stop()
    _pending.clear()
    tokens = load_tokens()
    if tokens:
        await revoke(issuer(), tokens["refresh_token"], CLIENT_ID)
    clear_tokens()
    _drop_me_cache()
    # 退出后清除本机保存的开放平台数据密钥（下次登录重新领取）
    creator_service.clear()
    save_identity(identity_type="local_dev", display_name="本地用户",
                  wp_user_id=None, auth_status="unlinked")
    return ok(
        {"unlinked": True, "server_side_revoked": bool(tokens)},
        msg="已退出登录并清除本机令牌",
    )


@router.post("/logout-others")
async def logout_others():
    """退出其他设备：拉设备列表，逐个撤销非当前设备（当前设备由 Bearer 识别，issuer 标记）。

    Raises:
        QxcError: AUTH_NOT_LOGGED_IN / AUTH_TOKEN_INVALID（本机未登录或令牌失效）、
            AUTH_SERVER_UNREACHABLE / AUTH_SERVER_REJECTED（设备列表接口不可用）。
    """
    try:
        access = await ensure_access(issuer(), CLIENT_ID)
    except TokenTransientError as e:  # 必须先抓子类：刷新暂时失败不是「登录失效」
        raise issuer_unreachable(str(e)) from None
    except TokenError as e:
        raise token_error(e) from None
    try:
        resp = await endpoints.request("auth", "GET", "/wp-json/abv2-auth/v1/devices",
                                       base=issuer(), timeout=10,
                                       headers={"X-ABV2-Token": access})
    except endpoints.EndpointUnreachable as e:  # 网络不可达
        raise issuer_unreachable(e.last_error) from None
    if resp.status_code != 200:
        raise issuer_rejected(resp.status_code, "设备列表接口未返回成功状态")
    try:
        devices = resp.json()
    except Exception:  # noqa: BLE001 响应不是 JSON：内容不回显
        raise issuer_rejected(resp.status_code, "设备列表响应不是合法 JSON") from None
    if not isinstance(devices, list):
        raise issuer_rejected(resp.status_code, "设备列表响应结构不是数组")
    revoked = []
    failed = []
    for d in devices:
        if not isinstance(d, dict) or d.get("current"):
            continue
        name = d.get("device_name") or d.get("device_id")
        try:
            r = await endpoints.request("auth", "POST", "/wp-json/abv2-auth/v1/revoke",
                                        base=issuer(), timeout=10,
                                        json={"device_id": d.get("device_id")},
                                        headers={"X-ABV2-Token": access})
        except endpoints.EndpointUnreachable:  # 撤销请求网络异常：如实计失败，不误报已退出
            failed.append(name)
            continue
        if r.status_code == 200:
            revoked.append(name)
        else:
            # 撤销失败如实上报（此前不管远端收没收到都报成功，误导用户以为已退出）
            failed.append(f"{name}（HTTP {r.status_code}）")
    if failed:
        msg = f"已退出 {len(revoked)} 台设备，{len(failed)} 台未成功"
    elif revoked:
        msg = f"已退出 {len(revoked)} 台其他设备"
    else:
        msg = "没有其他在线设备需要退出"
    return ok({"revoked": revoked, "failed": failed}, msg=msg)


class WebJumpBody(BaseModel):
    """官网免登跳转请求体（仅允许白名单目标别名）。"""

    target: Literal["recharge", "portal", "docs"] = "recharge"


def _safe_jump_url(candidate: object, issuer_host: str, default_url: str) -> str:
    """校验跳转地址：必须满足 endpoints.is_acceptable 且与 issuer_host 同主机，否则回退默认安全地址。"""
    raw = str(candidate or "").strip()
    if not raw or not issuer_host or not endpoints.is_acceptable(raw):
        return default_url
    try:
        target_host = (urlsplit(raw).netloc or "").lower()
    except ValueError:
        return default_url
    return raw if target_host == issuer_host else default_url


@router.post("/web-jump")
async def web_jump(body: WebJumpBody | None = None):
    """生成官网充值/用户中心直达链接；已登录时优先签发一次性免登 SSO 地址，失败平滑降级静态链接。"""
    target = (body.target if body else "recharge") or "recharge"
    creator_st = creator_service.status()
    base_auth = issuer().rstrip("/")
    issuer_host = (urlsplit(base_auth).netloc or "").lower()
    fallback_map = {
        "recharge": _safe_jump_url(creator_st.get("recharge_url"), issuer_host, f"{base_auth}/data-service/"),
        "portal": _safe_jump_url(creator_st.get("portal_url"), issuer_host, f"{base_auth}/data-account/"),
        "docs": f"{base_auth}/data-docs/",
    }
    fallback_url = str(fallback_map[target])

    if not load_tokens():
        return ok(
            {
                "url": fallback_url,
                "sso": False,
                "expires_in": 0,
                "fallback_url": fallback_url,
                "reason": "not_logged_in",
            },
            msg="已返回官网直达链接",
        )

    try:
        access = await ensure_access(base_auth, CLIENT_ID)
    except TokenError:
        return ok(
            {
                "url": fallback_url,
                "sso": False,
                "expires_in": 0,
                "fallback_url": fallback_url,
                "reason": "token_unavailable",
            },
            msg="已返回官网直达链接",
        )

    try:
        resp = await endpoints.request(
            "auth",
            "POST",
            "/wp-json/abv2-auth/v1/web-ticket",
            base=base_auth,
            json={"target": target},
            headers={"X-ABV2-Token": access},
            timeout=6.0,
        )
    except endpoints.EndpointUnreachable:
        return ok(
            {
                "url": fallback_url,
                "sso": False,
                "expires_in": 0,
                "fallback_url": fallback_url,
                "reason": "upstream_unreachable",
            },
            msg="已返回官网直达链接",
        )

    if resp.status_code != 200:
        return ok(
            {
                "url": fallback_url,
                "sso": False,
                "expires_in": 0,
                "fallback_url": fallback_url,
                "reason": f"http_{resp.status_code}",
            },
            msg="已返回官网直达链接",
        )

    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        payload = {}

    login_url = str(payload.get("login_url") or "").strip() if isinstance(payload, dict) else ""
    try:
        login_parts = urlsplit(login_url) if login_url else None
    except ValueError:
        login_parts = None
    if (
        login_url
        and issuer_host
        and login_parts is not None
        and (login_parts.netloc or "").lower() == issuer_host
        and endpoints.is_acceptable(login_url)
    ):
        expires_in = int(payload.get("expires_in") or 60)
        return ok(
            {
                "url": login_url,
                "sso": True,
                "expires_in": expires_in,
                "fallback_url": fallback_url,
            },
            msg="已签发一次性免登跳转链接",
        )

    return ok(
        {
            "url": fallback_url,
            "sso": False,
            "expires_in": 0,
            "fallback_url": fallback_url,
            "reason": "invalid_login_url",
        },
        msg="已返回官网直达链接",
    )
