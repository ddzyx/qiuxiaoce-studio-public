"""令牌存取与刷新轮换：access/refresh 只落本机 .env（0600）。

前端浏览器永不接触令牌——所有资源调用（/me、数据源 Provider）都在后端带 Bearer 完成。
refresh 轮换制：每次刷新旧 refresh 立即作废；检测到重放（刷新 4xx）按整链撤销处理。

地址来源：授权服务器地址由调用方传入（业务侧一律用 `endpoints.get("auth")`），
请求本身经 `endpoints.request("auth", ...)` 发出——网络错误或 5xx 会自动把该地址
记进端点表并切到下一个候选重试一次，本模块只负责令牌语义与落盘。
"""
import asyncio
import json
import logging
import os
import time
from pathlib import Path

import httpx

from ..config import DATA_DIR
from ..services import endpoints

logger = logging.getLogger(__name__)

AUTH_DIR = DATA_DIR / "auth"

# access 有效期余量低于该值即触发刷新
REFRESH_MARGIN = 300
# 刷新串行锁：多个并发请求同时发现 access 过期时，只允许一个真正去刷新，
# 其余等锁后复用刚写入的新令牌（防 refresh 轮换被并发重复消费导致整链撤销）。
_refresh_lock = asyncio.Lock()


class TokenError(Exception):
    """令牌不可用（未登录/刷新失败/已撤销）。"""


class TokenTransientError(TokenError):
    """临时性令牌故障（服务 5xx/限流/网络异常）：登录链未失效，不清本地令牌。

    此前任何非 200 刷新响应都删令牌——服务器抖一下就把用户登出，属过度处置。
    只有确定性拒绝（400/401/403）才视为链失效并清库。
    """


# 刷新接口的确定性拒绝码：refresh 不合法/已撤销/客户端无效，整链撤销
_DEFINITIVE_REFRESH_FAILURE = {400, 401, 403}


def save_tokens(payload: dict) -> None:
    """账号令牌仅持久化到本机 .env。"""
    from qxc_credentials import write_credentials

    write_credentials({"QXC_AUTH_TOKENS": json.dumps(payload, ensure_ascii=False)})


def load_tokens() -> dict | None:
    from qxc_credentials import get_credential

    raw = get_credential("QXC_AUTH_TOKENS")
    if not raw:
        return None
    try:
        record = json.loads(raw)
        return record if isinstance(record, dict) else None
    except (ValueError, TypeError):
        raise TokenError("本地 .env 中的账号令牌格式损坏，请重新登录") from None


def clear_tokens() -> None:
    from qxc_credentials import write_credentials

    write_credentials({"QXC_AUTH_TOKENS": ""})
    os.environ.pop("QXC_AUTH_TOKENS", None)


def access_valid(tokens: dict) -> bool:
    """access_token 未过期（含余量）。"""
    return time.time() < float(tokens.get("access_expires_at", 0)) - REFRESH_MARGIN


TOKEN_PATH = "/wp-json/abv2-auth/v1/token"
ME_PATH = "/wp-json/abv2-auth/v1/me"
REVOKE_PATH = "/wp-json/abv2-auth/v1/revoke"


async def _call(issuer: str, method: str, path: str, **kwargs) -> httpx.Response:
    """经端点表发一次授权服务器请求（网络错误/5xx 会自动切换候选地址重试一次）。

    Args:
        issuer: 本次使用的授权服务器基址（业务侧传 endpoints.get("auth")）。
        method: HTTP 方法。
        path: 以 / 开头的接口路径。
        **kwargs: 透传给 endpoints.request（json / headers / timeout）。
    Returns:
        HTTP 响应（4xx/5xx 原样返回，由调用方判令牌语义）。
    Raises:
        TokenTransientError: 端点表里的候选地址都不可达（网络层失败）。
    """
    try:
        return await endpoints.request("auth", method, path, base=issuer, **kwargs)
    except endpoints.EndpointUnreachable as exc:
        raise TokenTransientError(
            f"授权服务器暂时不可达（网络异常：{exc.last_error}），登录未失效，请稍后重试"
        ) from exc


async def exchange_code(issuer: str, client_id: str, code: str, verifier: str, port: int) -> dict:
    """授权码换令牌（PKCE）：POST {issuer}/token。

    回调地址以端口形式参与服务端绑定校验（127.0.0.1 字符串不上网络，规避 WAF SSRF 规则）。
    """
    resp = await _call(issuer, "POST", TOKEN_PATH, timeout=15,
                       json={"grant_type": "authorization_code", "code": code,
                             "code_verifier": verifier, "client_id": client_id,
                             "port": int(port)})
    if resp.status_code != 200:
        raise TokenError(f"换令牌失败（HTTP {resp.status_code}）")
    data = resp.json()
    return {
        "access_token": data["access_token"],
        "refresh_token": data["refresh_token"],
        "access_expires_at": time.time() + float(data.get("expires_in", 7200)),
        "scope": data.get("scope", ""),
    }


async def exchange_code_web(issuer: str, client_id: str, code: str, verifier: str, redirect_uri: str) -> dict:
    """授权码换令牌（远程接入 R2，Web 回调形态）：redirect_uri 替代 port 参与绑定校验。

    服务端（abv2-workbench-auth）需为工作台 client 放行该 web 回调地址；
    与 loopback 形态共用同一 client 与 scope，仅回调承载方式不同。
    """
    resp = await _call(issuer, "POST", TOKEN_PATH, timeout=15,
                       json={"grant_type": "authorization_code", "code": code,
                             "code_verifier": verifier, "client_id": client_id,
                             "redirect_uri": redirect_uri})
    if resp.status_code != 200:
        raise TokenError(f"换令牌失败（HTTP {resp.status_code}）")
    data = resp.json()
    return {
        "access_token": data["access_token"],
        "refresh_token": data["refresh_token"],
        "access_expires_at": time.time() + float(data.get("expires_in", 7200)),
        "scope": data.get("scope", ""),
    }


async def refresh(issuer: str, client_id: str, tokens: dict) -> dict:
    """刷新令牌（轮换制）：旧 refresh 作废。
    400/401/403 = 确定性拒绝（refresh 不合法/已撤销），按整链失效处理：清本地令牌。
    5xx/429/其他 = 服务端临时故障或限流：登录链未失效，保留令牌并抛瞬态错误，
    下次请求会再次尝试刷新（修复「服务器抖一下就被登出」）。
    """
    try:
        resp = await _call(issuer, "POST", TOKEN_PATH, timeout=15,
                           json={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                 "client_id": client_id})
    except TokenTransientError as e:
        raise TokenTransientError(f"刷新暂时失败（{e}），登录未失效，请稍后重试") from e
    if resp.status_code in _DEFINITIVE_REFRESH_FAILURE:
        clear_tokens()
        raise TokenError("刷新令牌被拒绝，登录链已失效，请重新登录")
    if resp.status_code != 200:
        raise TokenTransientError(
            f"刷新暂时失败（HTTP {resp.status_code}），登录未失效，请稍后重试"
        )
    data = resp.json()
    fresh = {
        "access_token": data["access_token"],
        "refresh_token": data["refresh_token"],
        "access_expires_at": time.time() + float(data.get("expires_in", 7200)),
        "scope": tokens.get("scope", ""),
    }
    save_tokens(fresh)
    return fresh


def _auth_gen() -> int:
    """当前授权世代：logout 时 +1。世代不匹配的在途刷新/写回必须作废。

    世代函数由 routers.auth 注入（auth 因果方向是 routers → tokens，
    tokens 不 import routers，避免循环依赖）。
    """
    getter = globals().get("_auth_epoch_getter")
    if getter is None:
        return 0
    try:
        return int(getter())
    except Exception:  # noqa: BLE001
        return 0


def bind_epoch_getter(getter) -> None:
    """routers.auth 启动时绑定世代读取器。"""
    globals()["_auth_epoch_getter"] = getter


def auth_epoch() -> int:
    """当前授权世代（logout/重登递增）。

    供凭据领取等「网络返回后写本机敏感状态」的链路做在途作废判定：
    请求前记世代，返回后世代已变即不得落盘。
    """
    return _auth_gen()


async def ensure_access(issuer: str, client_id: str) -> str:
    """取可用 access_token：过期则先刷新。未登录/不可用抛 TokenError。

    刷新走进程内串行锁 + 双重检查：并发请求只会有一次真实刷新，其余复用新令牌。
    """
    tokens = load_tokens()
    if not tokens:
        raise TokenError("未登录")
    if access_valid(tokens):
        return tokens["access_token"]
    gen_at_entry = _auth_gen()
    async with _refresh_lock:
        # 等锁期间可能已被其他协程刷新完成，重新读取并复查
        tokens = load_tokens()
        if not tokens:
            raise TokenError("未登录")
        if access_valid(tokens):
            return tokens["access_token"]
        try:
            tokens = await refresh(issuer, client_id, tokens)
        except TokenError:
            raise
        except Exception as e:  # noqa: BLE001
            # 刷新过程本身的意外异常（编码/协议等）也按瞬态处理：不清令牌
            raise TokenTransientError(f"刷新暂时失败（{type(e).__name__}），登录未失效") from e
        finally:
            if _auth_gen() != gen_at_entry:
                # 刷新返回前用户已 logout：作废弃途结果，映照本地已清空的令牌。
                if load_tokens() is not None:
                    clear_tokens()
                raise TokenError("登录已退出，刷新结果作废")
    return tokens["access_token"]


async def revoke(issuer: str, token: str, client_id: str) -> bool:
    """撤销令牌（本设备退出 / 退出其他设备共用，best effort）。"""
    try:
        resp = await endpoints.request("auth", "POST", REVOKE_PATH, base=issuer, timeout=10,
                                       json={"token": token, "client_id": client_id})
        return resp.status_code == 200
    except Exception as e:  # noqa: BLE001  撤销是 best effort：端点不可达也照常本地退出
        logger.warning("撤销令牌失败（忽略）: %s", type(e).__name__)
        return False


async def fetch_me(issuer: str, access_token: str) -> dict:
    """拉取用户权益资料（昵称/头像/点数/订阅）。

    令牌走自定义头 X-ABV2-Token：球小策官网 JWT 插件会抢占 Authorization: Bearer 并 403。
    401/403 = 令牌被确定拒绝（过期/无效），调用方应标记过期；
    5xx/429/网络异常 = 服务端临时故障，抛瞬态错误——权益拿不到不代表登录失效，
    此前 503 也被当成「已过期」误导用户重新扫码，已修。
    """
    try:
        resp = await endpoints.request("auth", "GET", ME_PATH, base=issuer, timeout=10,
                                       headers={"X-ABV2-Token": access_token})
    except endpoints.EndpointUnreachable as e:
        raise TokenTransientError(f"权益资料暂时获取失败（网络异常：{e.last_error}）") from e
    if resp.status_code in (401, 403):
        raise TokenError(f"令牌已被拒绝（HTTP {resp.status_code}），请重新登录")
    if resp.status_code != 200:
        raise TokenTransientError(f"权益资料暂时获取失败（HTTP {resp.status_code}）")
    return resp.json()
