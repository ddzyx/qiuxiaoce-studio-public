"""插件包签名口径与校验（Ed25519，公钥内置，私钥只在云服务）。

所属：server/app/plugins。

签名文件：包内 `qxc-plugin.sig`，内容一行：`ed25519:` + base64(64 字节签名)。
签名载荷（口径固定，打包与校验必须逐字一致）：

    除 qxc-plugin.sig 外，包内全部文件按「路径（POSIX 相对路径）升序」排序，
    逐个拼接 `路径 + NUL + sha256(文件内容).hexdigest() + LF`，再整体 UTF-8 编码。

为什么这样定：路径进载荷可防「换个文件名绕过校验」，逐文件摘要可以只校验解包前
的内存字节（不必先落盘），排序保证客户端与发布工具算出同一份字节。

公钥替换点（M6）：`PLUGIN_SIGNING_PUBLIC_KEY_B64` 目前是占位值，正式商店公钥由
云服务生成 Ed25519 密钥对后，把**公钥**（原始 32 字节的 base64）替换进来；
私钥永远不进本仓、不进客户端安装包。开发期自测用运行时生成的密钥对，经
`set_public_key_b64()` 注入，不落盘、不入库。
"""
from __future__ import annotations

import base64
import hashlib

SIG_FILENAME = "qxc-plugin.sig"
SIG_PREFIX = "ed25519:"

# 正式商店公钥（Ed25519 原始 32 字节的 base64）。M6 由云服务生成后替换本常量；
# 未替换时任何签名包都校验不通过，未签名包只能在开发者模式下安装——这是有意的失败方向。
PLUGIN_SIGNING_PUBLIC_KEY_B64 = "vjz6biMqnbujwp4AG2nuzXbzNAvmMYv6kxkXO4RCK8M="

# 运行期覆盖（仅测试与开发自测用；生产不设置）
_OVERRIDE_B64: str | None = None


class SigningError(Exception):
    """签名校验失败。

    Args:
        kind: missing_key（本机没有可用公钥）/ malformed（签名文件格式不对）/
              invalid（签名与包体不符）。
    """

    def __init__(self, message: str, kind: str = "invalid"):
        super().__init__(message)
        self.kind = kind


def set_public_key_b64(value: str | None) -> None:
    """覆盖公钥（测试用：运行时生成的密钥对）。传 None 恢复内置常量。"""
    global _OVERRIDE_B64
    _OVERRIDE_B64 = value or None


def public_key_b64() -> str:
    """当前生效的公钥 base64（覆盖优先）。"""
    return (_OVERRIDE_B64 or PLUGIN_SIGNING_PUBLIC_KEY_B64 or "").strip()


def public_key_available() -> bool:
    """本机是否已配置可用的（32 字节）公钥；占位值返回 False。"""
    try:
        _decode_key(public_key_b64())
        return True
    except SigningError:
        return False


def _decode_key(text: str) -> bytes:
    """base64 → 32 字节公钥；不可用时抛 missing_key。"""
    try:
        raw = base64.b64decode(text, validate=True)
    except Exception as e:  # noqa: BLE001
        raise SigningError("本机没有可用的商店签名公钥（M6 前为占位值）", kind="missing_key") from e
    if len(raw) != 32:
        raise SigningError("本机没有可用的商店签名公钥（M6 前为占位值）", kind="missing_key")
    return raw


def payload(files: dict[str, bytes]) -> bytes:
    """计算签名载荷。

    Args:
        files: {POSIX 相对路径: 文件字节}；可含 qxc-plugin.sig（会被排除）。
    Returns:
        `路径\\0sha256\\n` 依路径升序拼接后的 UTF-8 字节。
    """
    parts: list[str] = []
    for path in sorted(p for p in files if p != SIG_FILENAME):
        parts.append(f"{path}\0{hashlib.sha256(files[path]).hexdigest()}\n")
    return "".join(parts).encode("utf-8")


def sign_payload(files: dict[str, bytes], private_key_raw: bytes) -> str:
    """用给定私钥对包内文件签名，返回 `ed25519:<base64>`（打包工具与测试共用）。

    Args:
        files: 同 payload()。
        private_key_raw: Ed25519 私钥原始 32 字节。
    """
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.from_private_bytes(private_key_raw)
    return SIG_PREFIX + base64.b64encode(key.sign(payload(files))).decode("ascii")


def verify(files: dict[str, bytes], sig_text: str) -> None:
    """校验包签名。

    Args:
        files: 包内全部文件（含签名文件也无妨，载荷会排除它）。
        sig_text: qxc-plugin.sig 的文本内容。
    Raises:
        SigningError: 公钥缺失 / 格式不对 / 签名不符。
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    key_raw = _decode_key(public_key_b64())
    text = (sig_text or "").strip()
    if not text.startswith(SIG_PREFIX):
        raise SigningError("签名文件格式不对（应为 ed25519:<base64>）", kind="malformed")
    try:
        signature = base64.b64decode(text[len(SIG_PREFIX):], validate=True)
    except Exception as e:  # noqa: BLE001
        raise SigningError("签名文件里的 base64 无法解码", kind="malformed") from e
    try:
        Ed25519PublicKey.from_public_bytes(key_raw).verify(signature, payload(files))
    except InvalidSignature as e:
        raise SigningError("签名与包体不符：包内文件在签名后被改动过", kind="invalid") from e
