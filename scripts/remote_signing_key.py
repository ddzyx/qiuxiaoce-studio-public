#!/usr/bin/env python3
"""生成或导出远端管理中心与 AI 管家知识库热更新的 Ed25519 签名密钥工具。

所属：球小策 Studio 维护者工具（scripts/）。
主要职责：
1. `--generate <私钥文件路径>`：用操作系统随机熵生成 32 字节 Ed25519 种子并以 0600 权限写入文件，
   仅打印对应的 base64 公钥（绝不向标准输出打印私钥内容）；
2. `--pubkey <私钥文件路径>`：读取既有种子或 64 字节密钥文件并输出对应的 base64 公钥，
   供填入服务端核对与客户端 `REMOTE_PUBLIC_KEY_B64`。
"""
from __future__ import annotations

import argparse
import base64
import os
import secrets
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

ROOT = Path(__file__).resolve().parents[1]


def _pub_b64_from_seed_or_sk(raw: bytes) -> str:
    """从 32 字节种子或 64 字节 libsodium 私钥文本中导出 base64 编码的 32 字节 Ed25519 公钥。"""
    cleaned = b"".join(raw.split())
    try:
        decoded = base64.b64decode(cleaned, validate=True)
    except Exception:
        decoded = b""

    if len(decoded) == 32:
        seed = decoded
    elif len(decoded) == 64:
        seed = decoded[:32]
    elif len(raw) == 32:
        seed = raw
    elif len(raw) == 64:
        seed = raw[:32]
    else:
        raise ValueError("私钥文件必须是 32 字节 Ed25519 种子或 64 字节私钥（raw 或 base64 文本）")

    priv = Ed25519PrivateKey.from_private_bytes(seed)
    pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(pub).decode("ascii")


def cmd_generate(path_str: str, force: bool = False) -> int:
    """生成 0600 权限的新 Ed25519 私钥种子文件并只输出公钥（拒绝生成到仓库目录内）。"""
    target = Path(path_str).expanduser().resolve()
    if target.is_relative_to(ROOT):
        print(
            f"错误：拒绝把签名私钥生成到仓库目录内（{target}），请改用仓库外路径（如 ~/.qxc-keys/）",
            file=sys.stderr,
        )
        return 2
    if target.exists() and not force:
        print(f"错误：私钥文件已存在（{target}），如需覆盖请显式传 --force", file=sys.stderr)
        return 2
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    seed = secrets.token_bytes(32)
    b64_seed = (base64.b64encode(seed).decode("ascii") + "\n").encode("ascii")

    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, b64_seed)
    finally:
        os.close(fd)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass

    pub_b64 = _pub_b64_from_seed_or_sk(seed)
    print(f"已生成 Ed25519 私钥种子（0600）：{target}")
    print(f"对应客户端公钥（public_key_b64）：{pub_b64}")
    return 0


def cmd_pubkey(path_str: str) -> int:
    """读取已有私钥文件并只输出公钥 base64。"""
    target = Path(path_str).expanduser()
    if not target.is_file():
        print(f"错误：未找到私钥文件 {target}", file=sys.stderr)
        return 2
    pub_b64 = _pub_b64_from_seed_or_sk(target.read_bytes())
    print(f"public_key_b64: {pub_b64}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="远端公告/知识库 Ed25519 签名密钥管理工具")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--generate", metavar="KEY_PATH", help="生成新的 Ed25519 私钥文件（0600）")
    group.add_argument("--pubkey", metavar="KEY_PATH", help="从已有私钥文件导出公钥 base64")
    parser.add_argument("--force", action="store_true", help="允许覆盖已存在的私钥文件")
    args = parser.parse_args()

    if args.generate:
        return cmd_generate(args.generate, force=args.force)
    return cmd_pubkey(args.pubkey)


if __name__ == "__main__":
    raise SystemExit(main())
