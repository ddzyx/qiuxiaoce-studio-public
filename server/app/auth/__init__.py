"""客户端授权模块：WP 账号桥接（OAuth2 授权码 + PKCE，RFC 8252 loopback）。

令牌持有者 = FastAPI 后端（data/auth/tokens.json，0600）；前端只经 /api/auth/status
获取脱敏登录态。授权端点由球小策账号服务 abv2-auth/v1 提供。
"""
from .pkce import new_verifier, challenge_from_verifier, new_state
from .loopback import LoopbackCallback
from .tokens import (
    TokenError, TokenTransientError, save_tokens, load_tokens, clear_tokens,
    exchange_code, exchange_code_web, ensure_access, revoke, fetch_me, bind_epoch_getter,
)
from .identity import load_identity, save_identity

__all__ = [
    "new_verifier", "challenge_from_verifier", "new_state",
    "LoopbackCallback", "TokenError", "TokenTransientError",
    "save_tokens", "load_tokens", "clear_tokens",
    "exchange_code", "exchange_code_web", "ensure_access", "revoke", "fetch_me", "bind_epoch_getter",
    "load_identity", "save_identity",
]
