"""开放平台数据源（球小策云端）密钥状态与领取。

- GET  /api/creator/status   当前是否已配好账号数据密钥（掩码/点数/到期/充值入口）
- POST /api/creator/refresh  重新向球小策账号服务领取（账号换 Key 或充值后刷新）

密钥只存本机 data/auth/creator_key.json（0600），前端永远拿不到明文。
统一外壳（QxcRoute）：服务层 CreatorError 的 kind 在路由层映射成稳定错误码——
未登录、登录态已变、账号密钥不可自动取回、球小策账号服务不可达/拒绝各不相同。
"""
from fastapi import APIRouter

from ..contract import QxcError, QxcRoute
from ..services import creator_service
from ..services.creator_service import CreatorError

router = APIRouter(prefix="/api/creator", tags=["creator"], route_class=QxcRoute)

# 服务层 CreatorError.kind → 契约错误码。network 归入通用 UPSTREAM_UNAVAILABLE（带 service 名）。
_KIND_CODES = {
    "login": "CREATOR_AUTH_REQUIRED",        # 未登录球小策账号
    "stale": "CREATOR_STALE_LOGIN",          # 领取途中退出/换号，本次作废
    "key_unavailable": "CREATOR_KEY_UNAVAILABLE",  # 账号密钥无法自动取回
    "remote": "CREATOR_REMOTE_REJECTED",     # 球小策账号服务返回非 200 或响应异常
    "network": "UPSTREAM_UNAVAILABLE",       # 球小策账号服务不可达
}


def _fail(e: CreatorError) -> QxcError:
    """把数据密钥服务异常转成契约错误码。

    Args:
        e: 服务层抛出的 CreatorError（带 kind）。
    Returns:
        对应错误码的 QxcError；服务层中文原因截断 200 字后放进 msg 与 error.context.detail。
    """
    code = _KIND_CODES.get(getattr(e, "kind", "") or "", "CREATOR_REMOTE_REJECTED")
    detail = str(e).strip()[:200] or "数据密钥领取失败（服务层未给出原因）"
    if code == "UPSTREAM_UNAVAILABLE":
        return QxcError(code, service="球小策账号服务", detail=detail)
    return QxcError(code, detail=detail)


@router.get("/status")
def get_status():
    """数据源（云端）状态：是否已有密钥、掩码、点数余量与到期、充值入口。"""
    return creator_service.status()


@router.post("/refresh")
async def refresh():
    """重新领取账号数据密钥（登录态下有效），返回领取后的状态。"""
    try:
        await creator_service.fetch_key(force=True)
    except CreatorError as e:
        raise _fail(e) from e
    return creator_service.status()
