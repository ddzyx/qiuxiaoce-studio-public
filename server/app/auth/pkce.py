"""PKCE（RFC 7636）与 state 生成：授权码交换的证明材料。

verifier 只存在于后端内存（pending 状态），challenge 随 authorize URL 发给授权服务器。
"""
import base64
import hashlib
import secrets


def new_verifier() -> str:
    """43+ 字符随机 code_verifier（RFC 7636 规定的 unreserved 字符集）。"""
    return secrets.token_urlsafe(48)[:64]


def challenge_from_verifier(verifier: str) -> str:
    """code_challenge = BASE64URL(SHA256(verifier))，无填充（S256 方法）。"""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def new_state() -> str:
    """随机 state：回调时比对，防 CSRF/回调劫持。"""
    return secrets.token_urlsafe(24)
