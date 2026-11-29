"""开放平台数据密钥服务：登录后自动领取球小策账号的数据密钥（复用账号点数）。

业务流：
- 工作台登录 = 球小策账号授权；账号注册即自动获得一把数据密钥 + 注册礼点数。
- 本项目用球小策数据，直接走账号这把密钥消费账号点数——密钥由球小策账号服务
  `GET /wp-json/abv2-auth/v1/creator-key` 用授权令牌下发。
- 密钥落本机 `.env`，数据源元数据单独存 JSON，前端只见掩码。

安全：本模块只在「已登录」时取用；密钥不回传给前端（仅掩码/点数/到期）。
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from ..auth import TokenError, ensure_access, load_identity, tokens as auth_tokens
from ..config import AUTH_CLIENT_ID, DATA_DIR
from . import endpoints

CREATOR_KEY_FILE: Path = DATA_DIR / "auth" / "creator_key.json"
# 开放平台数据接口根（响应里也会自带，此处仅作兜底）：开放平台端点表首选，默认值来自 config.AUTH_ISSUER
DEFAULT_API_BASE_SUFFIX = "/wp-json/abv2-creator/v1"
# 密钥缓存有效期：账号换 Key/充值后由前端「刷新」或下次过期重取
CACHE_TTL_SECONDS = 30 * 60


class CreatorError(Exception):
    """开放平台数据密钥业务错误（前端直接展示 detail 文案）。

    Attributes:
        kind: 失败类别，供路由层映射稳定错误码（不改判定逻辑）：
            login（未登录）/ network（球小策账号服务不可达）/ stale（登录态已变）/
            remote（球小策账号服务拒绝或响应异常）/ key_unavailable（账号密钥取不回）。
    """

    def __init__(self, message: str, kind: str = "remote"):
        super().__init__(message)
        self.kind = kind


def default_api_base() -> str:
    """开放平台数据接口根（兜底用；正式值以领取响应里的 api_base 为准）。"""
    return f"{endpoints.get('open_platform')}{DEFAULT_API_BASE_SUFFIX}"


def _endpoint_path() -> str:
    """账号密钥领取接口路径（拼在 auth 端点后面）。"""
    return "/wp-json/abv2-auth/v1/creator-key"


def _write(payload: dict) -> None:
    CREATOR_KEY_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # 随机临时名：并发写不互相踩同一个固定 .tmp（写完即原子替换）
    tmp = CREATOR_KEY_FILE.with_name(f"{CREATOR_KEY_FILE.name}.{os.urandom(4).hex()}.tmp")
    from qxc_credentials import write_credentials

    write_credentials({"QXC_CLOUD_API_KEY": str(payload.get("api_key") or "")})
    metadata = {k: v for k, v in payload.items() if k != "api_key"}
    tmp.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, CREATOR_KEY_FILE)


def load_key() -> dict | None:
    """读取已落盘的密钥记录（无则 None）。"""
    try:
        from qxc_credentials import get_credential

        record = json.loads(CREATOR_KEY_FILE.read_text(encoding="utf-8"))
        key = get_credential("QXC_CLOUD_API_KEY")
        return {**record, "api_key": key} if key else None
    except Exception:  # noqa: BLE001
        return None


def _safe_issuer_url(url: object, issuer_base: str | None = None) -> str | None:
    """校验跳转链接是否可采纳且与当前账号服务同主机（防恶意 recharge_url / portal_url 钓鱼跳转）。"""
    raw = str(url or "").strip()
    if not raw or not endpoints.is_acceptable(raw):
        return None
    base = (issuer_base or endpoints.get("auth") or "").strip()
    try:
        issuer_host = (urlsplit(base).netloc or "").lower()
        target_host = (urlsplit(raw).netloc or "").lower()
    except ValueError:
        return None
    if not issuer_host or target_host != issuer_host:
        return None
    return raw


def _mask(prefix: str, key: str = "") -> str:
    if prefix:
        return f"{prefix}****"
    if key:
        return f"{key[:8]}****"
    return "****"


# 领取串行锁：并发触发（登录收尾 + 面板刷新）合并为一次真实请求；后到者复用刚写入的缓存
_fetch_lock = asyncio.Lock()


async def fetch_key(force: bool = False) -> dict:
    """向球小策账号服务换取账号数据密钥并落盘。

    授权世代复核：HTTP 在途期间用户退出/换号（世代递增、本地令牌清除）⇒
    迟到响应属于旧账号，作废不落盘（否则「已退出」承诺被在途请求反向打破，
    2026-10-07 反例复现后修复）。

    Args:
        force: True 时忽略缓存强制重取。
    Raises:
        CreatorError: 未登录 / 球小策账号服务拒绝 / 账号密钥不可自动取回 / 世代已变更。
    """
    async with _fetch_lock:
        cached = load_key()
        if cached and not force and (time.time() - float(cached.get("fetched_at") or 0)) < CACHE_TTL_SECONDS:
            return cached

        try:
            token = await ensure_access(endpoints.get("auth"), AUTH_CLIENT_ID)
        except TokenError as e:
            raise CreatorError("尚未登录球小策账号——请先在「系统设置 → 数据源与账号」登录", kind="login") from e
        epoch_at_entry = auth_tokens.auth_epoch()

        try:
            resp = await endpoints.request("auth", "GET", _endpoint_path(), timeout=30,
                                           headers={"X-ABV2-Token": token})
        except endpoints.EndpointUnreachable as e:  # 候选地址都不可达
            raise CreatorError(f"连接球小策账号服务失败：{e.last_error}", kind="network") from e

        # 世代复核：等待服务端响应期间退出/换号 ⇒ 本次结果作废，不写任何本机状态
        if auth_tokens.auth_epoch() != epoch_at_entry or load_tokens_if_any() is None:
            raise CreatorError("登录状态已更新，本次数据密钥领取已作废，请重新登录后再试", kind="stale")
        identity = load_identity()
        if identity.get("auth_status") != "linked":
            raise CreatorError("登录状态已更新，本次数据密钥领取已作废，请重新登录后再试", kind="stale")

        try:
            payload = resp.json()
        except Exception as e:  # noqa: BLE001
            raise CreatorError(f"球小策账号服务返回异常（HTTP {resp.status_code}）", kind="remote") from e

        if resp.status_code != 200:
            msg = f"HTTP {resp.status_code}"
            raise CreatorError(f"获取数据密钥失败：{msg}", kind="remote")

        if not payload.get("key_available"):
            raise CreatorError(
                payload.get("hint")
                or "账号数据密钥无法自动取回，请前往「我的数据服务」重置密钥后重试",
                kind="key_unavailable",
            )

        api_key = payload.get("api_key") or ""
        if not api_key:
            raise CreatorError("球小策账号服务未返回有效密钥", kind="key_unavailable")

        issuer_base = endpoints.get("auth")
        record = {
            "api_key": api_key,
            "api_key_prefix": payload.get("api_key_prefix") or api_key[:8],
            "api_base": payload.get("api_base") or default_api_base(),
            "tier": payload.get("tier") or "free",
            "credits_remaining": payload.get("credits_remaining"),
            "credits_expire_at": payload.get("credits_expire_at"),
            "recharge_url": _safe_issuer_url(payload.get("recharge_url"), issuer_base),
            "portal_url": _safe_issuer_url(payload.get("portal_url"), issuer_base),
            "fetched_at": time.time(),
        }
        _write(record)
        return record


def load_tokens_if_any() -> dict | None:
    """本机是否仍有账号令牌（退出后为 None；仅供领取作废判定）。"""
    from ..auth import load_tokens

    try:
        return load_tokens()
    except TokenError:
        return None


def sync_cached_credits(
    credits_remaining: Any,
    *,
    tier: Optional[str] = None,
    credits_expire_at: Any = None,
) -> bool:
    """用账号资料接口返回的新鲜额度同步本地 creator_key.json 缓存（不修改密钥）。

    仅在本地已存在 creator_key.json 且 credits_remaining 非空时原子更新，
    避免顶栏、数据源面板与账号资料卡之间展示过期残留余额。
    """
    if credits_remaining is None:
        return False
    rec = load_key()
    if not rec:
        return False
    updated = dict(rec)
    updated["credits_remaining"] = credits_remaining
    if tier:
        updated["tier"] = str(tier)
    if credits_expire_at is not None:
        updated["credits_expire_at"] = credits_expire_at
    updated["fetched_at"] = time.time()
    _write(updated)
    return True


def status() -> dict:
    """数据源（云端）状态：是否已有密钥、掩码、点数余量与到期、充值入口。"""
    rec = load_key()
    if not rec:
        return {
            "configured": False,
            "api_key_mask": None,
            "credits_remaining": None,
            "credits_expire_at": None,
            "tier": None,
            "recharge_url": None,
            "portal_url": None,
            "fetched_at": None,
        }
    issuer_base = endpoints.get("auth")
    return {
        "configured": True,
        "api_key_mask": _mask(rec.get("api_key_prefix") or "", rec.get("api_key") or ""),
        "credits_remaining": rec.get("credits_remaining"),
        "credits_expire_at": rec.get("credits_expire_at"),
        "tier": rec.get("tier"),
        "recharge_url": _safe_issuer_url(rec.get("recharge_url"), issuer_base),
        "portal_url": _safe_issuer_url(rec.get("portal_url"), issuer_base),
        "fetched_at": rec.get("fetched_at"),
    }


def clear() -> None:
    """退出登录时清除本机保存的数据密钥。"""
    from qxc_credentials import write_credentials

    write_credentials({"QXC_CLOUD_API_KEY": ""})
    os.environ.pop("QXC_CLOUD_API_KEY", None)
    try:
        CREATOR_KEY_FILE.unlink()
    except FileNotFoundError:
        pass
