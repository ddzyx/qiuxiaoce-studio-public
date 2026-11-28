#!/usr/bin/env python3
"""发布清单（update manifest）签名与校验工具。

所属：球小策 Studio 构建与发布工具（`scripts/`）。
主要职责：
1. `keygen <输出私钥路径>`：生成 Ed25519 维护者签名私钥（权限 0600），拒绝写到仓库内；
2. `sign <清单.json> --key <私钥路径>`：给清单补 `signature` 字段（原地写回并自校验）；
3. `verify <清单.json>`：用入库公钥校验清单签名与结构。

签名口径（客户端 `server/app/services/update_service.py` 必须完全一致）：
    取清单对象 → 去掉 `signature` 字段 → `json.dumps(sort_keys=True,
    separators=(",", ":"), ensure_ascii=False)` → UTF-8 字节 → Ed25519 签名 →
    `"signature": "ed25519:" + base64(签名)`。

安全底线：
- 私钥只允许落在仓库之外（本机私有密钥仓），0600、不打印内容、不进日志、不入库；
- 公钥是唯一入库的一份，写在 `server/app/services/update_service.py` 的
  `RELEASE_PUBLIC_KEY_B64`；本脚本用 AST 读它，避免两处拷贝漂移（不重复定义）。

用法示例：
    python scripts/release_manifest.py keygen ~/.qxc-keys/release-signing.key
    python scripts/release_manifest.py sign releases/manifest.json --key ~/.qxc-keys/release-signing.key
    python scripts/release_manifest.py verify releases/manifest.json
"""
from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[1]
UPDATE_SERVICE = ROOT / "server" / "app" / "services" / "update_service.py"
SIGNATURE_PREFIX = "ed25519:"
SCHEMA = 1
ENDPOINT_KINDS = ("cloud", "auth", "open_platform")


class ManifestError(Exception):
    """清单结构或签名不合法。"""


# ---------------------------------------------------------------------------
# 签名口径（与 update_service.py 一致）
# ---------------------------------------------------------------------------

def canonical_bytes(manifest: dict) -> bytes:
    """签名/验签用的字节：去掉 signature 字段、键排序、紧凑分隔符、不转义中文。

    Args:
        manifest: 清单对象（signature 字段存在时会被忽略）。
    Returns:
        UTF-8 字节串。
    """
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def sign_manifest(manifest: dict, private_key: Ed25519PrivateKey) -> str:
    """返回 `ed25519:<base64>` 形式的签名字符串（不修改入参）。"""
    return SIGNATURE_PREFIX + base64.b64encode(
        private_key.sign(canonical_bytes(manifest))
    ).decode("ascii")


def verify_manifest(manifest: dict, public_key_b64: str | None = None) -> bool:
    """校验清单签名。

    Args:
        manifest: 清单对象，须带 `signature`。
        public_key_b64: 公钥（raw 32 字节的 base64）；省略时读取入库公钥。
    Returns:
        True 表示签名与内容一致；任何异常（缺字段、格式错、验签失败）返回 False。
    """
    signature = manifest.get("signature")
    if not isinstance(signature, str) or not signature.startswith(SIGNATURE_PREFIX):
        return False
    raw_b64 = public_key_b64 or baked_public_key_b64()
    try:
        public_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(raw_b64, validate=True))
        public_key.verify(base64.b64decode(signature[len(SIGNATURE_PREFIX):], validate=True),
                          canonical_bytes(manifest))
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def public_key_b64(private_key: Ed25519PrivateKey) -> str:
    """由私钥导出可入库的公钥（raw 32 字节的 base64）。"""
    return base64.b64encode(
        private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode("ascii")


def public_key_fingerprint(pub_b64: str) -> str:
    """公钥指纹（sha256 前 16 位十六进制），便于人工核对入库公钥与私钥是否配对。"""
    return hashlib.sha256(base64.b64decode(pub_b64)).hexdigest()[:16]


def baked_public_key_b64() -> str:
    """读取入库公钥（`update_service.RELEASE_PUBLIC_KEY_B64`），只解析源码不导入模块。

    用 AST 取值而不是 import：避免为了读一个常量把后端配置/凭据加载链跑一遍。

    Raises:
        ManifestError: 常量缺失或不是字符串字面量。
    """
    try:
        tree = ast.parse(UPDATE_SERVICE.read_text(encoding="utf-8"))
    except OSError as e:
        raise ManifestError(f"读不到 update_service.py：{e}") from e
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        for target in targets:
            if isinstance(target, ast.Name) and target.id == "RELEASE_PUBLIC_KEY_B64":
                try:
                    return ast.literal_eval(value)
                except (ValueError, SyntaxError) as e:
                    raise ManifestError("RELEASE_PUBLIC_KEY_B64 不是字符串字面量") from e
    raise ManifestError("update_service.py 缺少 RELEASE_PUBLIC_KEY_B64")


# ---------------------------------------------------------------------------
# 清单结构校验
# ---------------------------------------------------------------------------

def validate_manifest(manifest: dict) -> None:
    """校验清单结构与关键字段（不校验签名）。

    Raises:
        ManifestError: 结构不合法，消息说明具体字段。
    """
    if not isinstance(manifest, dict):
        raise ManifestError("清单必须是 JSON 对象")
    if manifest.get("schema") != SCHEMA:
        raise ManifestError(f"schema 必须为 {SCHEMA}")
    issued = manifest.get("issued_at")
    if not isinstance(issued, str) or not issued.strip():
        raise ManifestError("issued_at 必须是非空的 ISO 时间字符串")
    try:
        datetime.fromisoformat(issued.replace("Z", "+00:00"))
    except ValueError as e:
        raise ManifestError("issued_at 不是合法的 ISO 时间（例 2026-11-01T00:00:00+08:00）") from e
    for key in ("latest", "min_supported"):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            raise ManifestError(f"{key} 必须是非空版本号字符串")
    releases = manifest.get("releases")
    if not isinstance(releases, list) or not releases:
        raise ManifestError("releases 必须是非空数组")
    for item in releases:
        if not isinstance(item, dict) or not isinstance(item.get("version"), str) or not item["version"].strip():
            raise ManifestError("releases[] 每项都必须是带 version 字段的对象")
    mapping = manifest.get("endpoints")
    if not isinstance(mapping, dict):
        raise ManifestError("endpoints 必须是对象")
    for kind in ENDPOINT_KINDS:
        urls = mapping.get(kind)
        if not isinstance(urls, list) or not urls:
            raise ManifestError(f"endpoints.{kind} 必须是非空数组")
        for url in urls:
            if not isinstance(url, str) or not url.startswith("https://"):
                raise ManifestError(f"endpoints.{kind} 里的地址必须是 https")
    notices = manifest.get("notices")
    if not isinstance(notices, list):
        raise ManifestError("notices 必须是数组（无公告时给空数组）")
    for item in notices:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("text"), str):
            raise ManifestError("notices[] 每项都必须是含 id 与 text 的对象")


# ---------------------------------------------------------------------------
# CLI 子命令
# ---------------------------------------------------------------------------

def cmd_keygen(out_path: str) -> int:
    """生成 Ed25519 私钥到给定路径（0600，拒绝写入仓库内，不覆盖已有文件）。"""
    target = Path(out_path).expanduser().resolve()
    try:
        target.relative_to(ROOT)
    except ValueError:
        pass
    else:
        print(f"拒绝把签名私钥写进仓库：{target}", file=sys.stderr)
        return 1
    if target.exists():
        print(f"目标已存在，拒绝覆盖：{target}", file=sys.stderr)
        return 1

    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_key = Ed25519PrivateKey.generate()
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    # 创建即 0600（不留「先写后收权限」的窗口）
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, pem)
    finally:
        os.close(fd)
    os.chmod(target, 0o600)

    pub_b64 = public_key_b64(private_key)
    print(f"已生成签名私钥：{target}（0600，内容不打印、不入库）")
    print("把下面这行公钥写入 server/app/services/update_service.py 的 RELEASE_PUBLIC_KEY_B64：")
    print(f'RELEASE_PUBLIC_KEY_B64 = "{pub_b64}"')
    print(f"公钥指纹（sha256/16）：{public_key_fingerprint(pub_b64)}")
    return 0


def _load_key(path: str) -> Ed25519PrivateKey:
    """读取 PEM 私钥（PKCS8 明文），供 sign 使用。"""
    data = Path(path).expanduser().read_bytes()
    key = serialization.load_pem_private_key(data, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ManifestError("该私钥不是 Ed25519（请用本脚本 keygen 重新生成）")
    return key


def cmd_sign(manifest_path: str, key_path: str) -> int:
    """给清单补签名并写回（写完立即自校验；校验不过不落盘覆盖）。"""
    path = Path(manifest_path).expanduser()
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        validate_manifest(manifest)
        private_key = _load_key(key_path)
    except (OSError, json.JSONDecodeError, ManifestError) as e:
        print(f"签名失败：{e}", file=sys.stderr)
        return 1

    expected_pub = public_key_b64(private_key)
    baked = baked_public_key_b64()
    if expected_pub != baked:
        print(
            "警告：私钥与入库公钥不配对（客户端将拒收该清单）："
            f"私钥对应指纹 {public_key_fingerprint(expected_pub)}，入库指纹 {public_key_fingerprint(baked)}",
            file=sys.stderr,
        )

    signed = dict(manifest)
    signed["signature"] = sign_manifest(manifest, private_key)
    if not verify_manifest(signed, expected_pub):
        print("签名后自校验失败，未写回清单。", file=sys.stderr)
        return 1
    path.write_text(json.dumps(signed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已签名：{path}（公钥指纹 {public_key_fingerprint(expected_pub)}）")
    return 0


def cmd_verify(manifest_path: str) -> int:
    """校验清单结构与签名，打印结论。"""
    path = Path(manifest_path).expanduser()
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"读取清单失败：{e}", file=sys.stderr)
        return 1
    try:
        validate_manifest(manifest)
    except ManifestError as e:
        print(f"清单结构不合法：{e}", file=sys.stderr)
        return 1
    if not verify_manifest(manifest):
        print("验签失败：签名与内容不一致，或公钥不匹配（客户端会拒收该清单）。", file=sys.stderr)
        return 1
    baked = baked_public_key_b64()
    print(f"验签通过：{path}")
    print(f"latest={manifest['latest']} min_supported={manifest['min_supported']} issued_at={manifest['issued_at']}")
    print(f"入库公钥指纹：{public_key_fingerprint(baked)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """命令行入口：keygen / sign / verify。"""
    parser = argparse.ArgumentParser(description="发布清单签名与校验（Ed25519）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_keygen = sub.add_parser("keygen", help="生成签名私钥（0600，拒绝写入仓库内）")
    p_keygen.add_argument("out", help="私钥输出路径（仓库之外，如 ~/.qxc-keys/release-signing.key）")
    p_sign = sub.add_parser("sign", help="给清单补签名并写回")
    p_sign.add_argument("manifest", help="清单 JSON 路径")
    p_sign.add_argument("--key", required=True, help="签名私钥路径")
    p_verify = sub.add_parser("verify", help="校验清单结构 + 签名")
    p_verify.add_argument("manifest", help="清单 JSON 路径")
    args = parser.parse_args(argv)

    if args.cmd == "keygen":
        return cmd_keygen(args.out)
    if args.cmd == "sign":
        return cmd_sign(args.manifest, args.key)
    return cmd_verify(args.manifest)


if __name__ == "__main__":
    sys.exit(main())
