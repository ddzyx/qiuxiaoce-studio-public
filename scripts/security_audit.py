#!/usr/bin/env python3
"""球小策 Studio 本地凭据审计（只读、无网络、仅依赖 Python 标准库）。

默认扫描 git ls-files -z --cached --others --exclude-standard 的工作树文件；
--staged 只扫描本次暂存变更的真实 Git blob；--history 扫描 --all 可达历史
中的每个唯一 blob；--tree 检查分发原文件目录，不采用 gitignore，无 Git 也可用。
--tree 目录 --source-tree 仅用于源码导出，显式跳过依赖/构建临时目录。
公开证书 PEM 经内容解析可通过；混入私钥、其他密钥容器仍禁止。
--tree 目录 --trusted-runtime 上游目录：仅同名 dsh runtime SHA256 完全一致
时，将格式特征列为待复核；精确复制仍阻断，PE 内嵌压缩内容仍未完整检查。
自动读取全部本机凭据文件作为精确值来源（支持指向私有真源的符号链接）：仓库根与 server 下
的 .env、构建期 server/.env.build、测试期 server/.env.test、运行期 data/config/credentials.env
（设 QXC_DATA_DIR 时为其下 config/.env 与 config/credentials.env）；也可用 --env-file 追加。
真实值只存在内存，不输出内容、上下文或异常正文。退出码：0 通过、1 命中、
2 未完整检查/待复核/读取失败。压缩物、安装包不解包，明确阻止通过；请先解包再 --tree。
本工具不是秘密管理系统，不保证识别所有混淆、编码、拼接或自定义凭据。
"""
from __future__ import annotations

import argparse
import ast
import base64
import bisect
import json
import hashlib
import ssl
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import warnings
from collections import defaultdict


# 仅允许已核对的精确假值，且仅适用于 server/tests/；不豁免整个测试目录。
TEST_VALUES = frozenset({
    "env-key-should-lose-1", "file-key-12345678", "a", "r", "t", "short",
})
PUBLIC_KEYS = frozenset({
    "token_type", "token_count", "token_usage", "max_tokens", "total_tokens",
    "prompt_tokens", "completion_tokens", "access_expires_at", "refresh_expires_at",
    "client_id", "qxc_auth_client_id", "grant_type", "scope", "response_type",
    "api_key_env", "apikeyenv", "has_key", "key_hint", "key_masked",
    "secret_path", "secret_file", "token_path", "token_file", "tokens_file",
})
PLACEHOLDERS = frozenset({
    "", "...", "…", "***", "****", "********", "<redacted>", "redacted",
    "your-api-key", "your_api_key", "your-key", "your_key", "your-secret",
    "your-password", "your-token", "sk-your-key-here", "sk-cpa-...",
    "change-me", "changeme", "replace-me", "placeholder", "example", "示例",
    "your-user", "your_user", "your-username", "your_username",
    "你的密钥", "填入密钥", "请填入密钥", "填写密钥", "此处填入密钥",
})
ARCHIVE_SUFFIXES = (
    ".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz",
    ".txz", ".7z", ".rar", ".gz", ".bz2", ".xz", ".zst", ".zstd",
    ".whl", ".egg", ".jar", ".war", ".apk", ".aab", ".msi", ".msix",
    ".msixbundle", ".dmg", ".pkg", ".deb", ".rpm", ".appimage", ".exe",
)
PRIVATE_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".jks", ".keystore", ".ppk"}
TOKEN_PATTERNS = (
    ("凭据格式：sk", re.compile(r"(?<![\w-])sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}(?![\w-])")),
    ("凭据格式：GitHub", re.compile(r"(?<![\w])(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{60,255})(?![\w])")),
    ("凭据格式：AWS", re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])")),
    ("凭据格式：Google", re.compile(r"(?<![\w-])AIza[A-Za-z0-9_-]{35}(?![\w-])")),
    ("凭据格式：私钥", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")),
)
JWT_PATTERN = re.compile(r"(?<![\w.-])eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{16,}(?![\w.-])")
# 引号字面赋值：覆盖 JS/TS/Vue、PowerShell、PHP，以及文档中的配置示例。
# 不扫描无上下文的长随机串；Python/JSON 另用结构化解析。
ASSIGN_PATTERN = re.compile(
    r'''(?P<key>[A-Za-z_][A-Za-z0-9_.-]*)["']?\s*(?:\]\s*)?(?:=>|:|=(?!=))\s*(?P<q>["'])(?P<value>(?:\\.|(?!(?P=q))[^\r\n])*?)(?P=q)'''
)
DOTENV_PATTERN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def normal_key(key: str) -> str:
    key = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")


def sensitive_key(key: str) -> bool:
    key = normal_key(key)
    if key in PUBLIC_KEYS or key.endswith(("_env", "_path", "_file", "_dir", "_url", "_hint", "_masked")):
        return False
    return bool(re.search(
        r"(?:^|_)(?:api_?key|apikey|password|passwd|pwd|secret|private_?key|"
        r"access_?key|access_?key_?id|access_?token|refresh_?token|id_?token|"
        r"auth_?token|bearer_?token|token|authorization|credentials|"
        r"(?:db|mysql|database)_(?:user|username))(?:$)", key
    ))


def placeholder(value: str) -> bool:
    value = value.strip()
    low = value.lower()
    if low in PLACEHOLDERS or re.fullmatch(r"\*{3,}|\.{3,}|<[^<>\r\n]+>|\{\{[^{}\r\n]+\}\}", value):
        return True
    # 必须是明确的占位/环境引用，不把 test/demo 等泛泛前缀作为豁免。
    return bool(re.fullmatch(
        r"(?:\$\{[A-Za-z_][A-Za-z0-9_]*(?::-[^}]*)?\}|\$[A-Z_][A-Z0-9_]*|"
        r"\$env:[A-Za-z_][A-Za-z0-9_]*|(?:env:|env/)[A-Z_][A-Z0-9_]*|"
        r"[A-Z][A-Z0-9_]*(?:_API_KEY|_PASSWORD|_SECRET|_TOKEN)|"
        r"(?:sk-)?(?:your[-_](?:api[-_])?(?:key|token|secret|password)[-_]here))", value
    ))


def fixture(paths: tuple[str, ...], value: str) -> bool:
    return value in TEST_VALUES and all(p.startswith("server/tests/") for p in paths)


def parse_env(text: str):
    """仅读取字面值，不加载环境、不展开变量、不执行表达式。"""
    for number, line in enumerate(text.splitlines(), 1):
        m = DOTENV_PATTERN.match(line)
        if not m:
            continue
        key, value = m.groups()
        if value[:1] in ("'", '"'):
            q = value[0]
            end = re.search(r"(?<!\\)" + re.escape(q), value[1:])
            if end is not None:
                value = value[1:end.start() + 1]
                if q == '"':
                    value = value.replace(r"\n", "\n").replace(r"\r", "\r").replace(r'\"', '"').replace(r"\\", "\\")
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        yield key, value, number


def literal(node):
    try:
        result = ast.literal_eval(node)
        return result if isinstance(result, str) else None
    except (ValueError, TypeError, SyntaxError, RecursionError):
        return None


def target_key(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return literal(node.slice)
    return None


def python_assignments(text: str):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = literal(node.value)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                key = target_key(target)
                if key is not None and value is not None:
                    yield key, value, node.value.lineno
        elif isinstance(node, ast.Dict):
            for key_node, value_node in zip(node.keys, node.values):
                key, value = literal(key_node), literal(value_node)
                if key is not None and value is not None:
                    yield key, value, value_node.lineno
        elif isinstance(node, ast.Call):
            for arg in node.keywords:
                value = literal(arg.value)
                if arg.arg and value is not None:
                    yield arg.arg, value, arg.value.lineno
            # os.getenv/os.environ.get/配置 setdefault 的字面默认值同样不能藏真密钥。
            name = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if name in {"get", "getenv", "setdefault"} and len(node.args) >= 2:
                key, value = literal(node.args[0]), literal(node.args[1])
                if key is not None and value is not None:
                    yield key, value, node.args[1].lineno


def json_assignments(text: str):
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        return
    # JSON 字符串 token 的实际位置，支持转义键和值及多行排版。
    locations = defaultdict(list)
    for m in re.finditer(r'"(?:\\.|[^"\\])*"\s*:\s*"(?:\\.|[^"\\])*"', text):
        pair = re.match(r'("(?:\\.|[^"\\])*")\s*:\s*("(?:\\.|[^"\\])*")', m.group())
        if pair:
            locations[(json.loads(pair[1]), json.loads(pair[2]))].append(text.count("\n", 0, m.start()) + 1)
    def walk(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(child, str):
                    lines = locations.get((key, child), [])
                    yield key, child, lines.pop(0) if lines else 1
                else:
                    yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)
    yield from walk(obj)


def public_certificate_pem(data: bytes) -> bool:
    """仅接受可解析的公有证书 PEM；不接受混入私钥或其他密钥容器。"""
    try:
        text = data.decode("ascii")
        pattern = r"-----BEGIN CERTIFICATE-----[\sA-Za-z0-9+/=]+-----END CERTIFICATE-----"
        blocks = re.findall(pattern, text)
        if not blocks:
            return False
        residue = re.sub(pattern, "", text)
        if any(line.strip() and not line.lstrip().startswith("#") for line in residue.splitlines()):
            return False
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata="\n".join(blocks))
        return True
    except (UnicodeError, ValueError, ssl.SSLError):
        return False


class Audit:
    def __init__(self, root: Path, env_files: list[Path], trusted_runtime: Path | None = None):
        self.root = root
        self.findings = set()
        self.incomplete = set()
        self.count = 0
        self.review = set()
        self.evidence = set()
        self.trusted_runtime = trusted_runtime
        self.trusted_hashes = {}
        self.review_context = None
        self.exact = set()
        for path in dict.fromkeys(env_files):
            try:
                if not path.exists() and not path.is_symlink():
                    continue
                # 凭据真源可以是指向本机私有仓库的符号链接：跟随链接读取目标值，
                # 精确值比对必须照常生效，不能因链接而跳过。
                target = path.resolve() if path.is_symlink() else path
                if not target.is_file():
                    self.problem(str(path), "本地环境来源不是普通文件")
                    continue
                for key, value, _ in parse_env(target.read_text(encoding="utf-8-sig")):
                    if sensitive_key(key) and not re.search(r"(?:^|_)(?:user|username)$", normal_key(key)) and value and not placeholder(value):
                        # 短值也比对，但使用标识边界避免短用户名污染普通文字。
                        for encoding in ("utf-8", "utf-16-le", "utf-16-be"):
                            self.exact.add((value.encode(encoding), len(value), encoding))
            except (OSError, UnicodeError):
                self.problem(str(path), "本地环境来源读取失败")

    def problem(self, path: str, rule: str, blob: str = ""):
        self.incomplete.add((path, blob, 0, rule))

    def hit(self, paths, line, rule, blob=""):
        for path in paths:
            # 只有显式可信来源、同名 SHA256 完全一致的依赖特征可降为待复核。
            # 本地环境精确复制、敏感文件、字面赋值仍是阻断命中。
            if self.review_context and rule.startswith("凭据格式："):
                self.review.add((path, blob, line, f"可信依赖特征待复核：{rule} SHA256={self.review_context}"))
            else:
                self.findings.add((path, blob, line, rule))

    def dependency_hash(self, paths, data):
        if self.trusted_runtime is None or len(paths) != 1:
            return None
        name = PurePosixPath(paths[0]).name
        allowed = {"deepseek-harness-sdk-runtime-win-x64.exe", "deepseek-harness-sdk-runtime-win-x64-rg.exe"}
        if name not in allowed:
            return None
        try:
            if name not in self.trusted_hashes:
                source = self.trusted_runtime / name
                if source.is_symlink() or not source.is_file():
                    self.problem(str(source), "可信依赖来源不是普通文件")
                    return None
                digest = hashlib.sha256()
                with source.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                self.trusted_hashes[name] = digest.hexdigest()
            actual = hashlib.sha256(data).hexdigest()
            if actual == self.trusted_hashes[name]:
                self.evidence.add((paths[0], actual))
                return actual
            self.problem(paths[0], "依赖与可信来源 SHA256 不一致，不予降级")
        except OSError:
            self.problem(paths[0], "可信依赖来源读取失败，不予降级")
        return None

    def paths_check(self, paths, blob="", public_pem=False):
        for path in paths:
            p = PurePosixPath(path.lower())
            name = p.name
            if ((name == ".env" or name.startswith(".env.")) and name != ".env.example"):
                self.hit((path,), 0, "禁止携带环境凭据文件", blob)
            if ("credentials" in p.parts or name.startswith("credentials.") or name in {"tokens.json", "creator_key.json", "server_secret.json"}):
                self.hit((path,), 0, "禁止携带凭据存储文件", blob)
            if (p.suffix in PRIVATE_SUFFIXES and not (p.suffix == ".pem" and public_pem)) or name in {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}:
                self.hit((path,), 0, "禁止携带私钥或密钥容器", blob)

    def scan(self, paths: tuple[str, ...], data: bytes, blob=""):
        self.count += 1
        self.review_context = None
        public_pem = any(PurePosixPath(p.lower()).suffix == ".pem" for p in paths) and public_certificate_pem(data)
        self.paths_check(paths, blob, public_pem)
        if (any(p.lower().endswith(ARCHIVE_SUFFIXES) for p in paths)
                or data.startswith((b"PK\x03\x04", b"PK\x05\x06", b"7z\xbc\xaf\x27\x1c", b"Rar!", b"\x1f\x8b", b"\xfd7zXZ\x00", b"BZh", b"\x28\xb5\x2f\xfd", b"!<arch>\n", b"MZ"))
                or data[257:262] == b"ustar"):
            for path in paths:
                rule = ("PE 可见字节已扫描，潜在嵌入/压缩内容未解包检查" if data.startswith(b"MZ")
                        else "压缩物或安装包内部未检查，请解包后使用 --tree")
                self.problem(path, rule, blob)
        newlines = [i for i, byte in enumerate(data) if byte == 10]
        for value, length, encoding in self.exact:
            start = 0
            while True:
                pos = data.find(value, start)
                if pos < 0:
                    break
                end = pos + len(value)
                # 长密钥须检查任意嵌入；短密钥仅检查词边界。
                if length >= 8 or encoding != "utf-8" or (
                    (pos == 0 or not (chr(data[pos - 1]).isalnum() or data[pos - 1] == 95))
                    and (end == len(data) or not (chr(data[end]).isalnum() or data[end] == 95))
                ):
                    self.hit(paths, bisect.bisect_left(newlines, pos) + 1, "本地 .env 精确值复制泄漏", blob)
                start = end
        self.review_context = self.dependency_hash(paths, data)
        # 二进制不跑源码赋值解析；只扫描可见格式和本地精确值。
        # UTF-16 文本有 BOM 时正常解析；无 BOM 二进制抽取可打印片段。
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            self.scan_text(paths, data.decode("utf-16", errors="replace"), blob)
        elif b"\x00" in data or data.startswith((b"MZ", b"\x7fELF")):
            for pattern in (rb"[\x20-\x7e]{20,}", rb"(?:[\x20-\x7e]\x00){20,}", rb"(?:\x00[\x20-\x7e]){20,}"):
                for match in re.finditer(pattern, data):
                    raw = match.group()
                    if b"\x00" in raw:
                        raw = raw.replace(b"\x00", b"")
                    if not any(marker in raw for marker in (b"sk-", b"gh", b"github_pat_", b"AKIA", b"ASIA", b"AIza", b"PRIVATE KEY", b"eyJ")):
                        continue
                    self.scan_text(paths, raw.decode("ascii"), blob, assignments=False,
                                   line_base=bisect.bisect_left(newlines, match.start()) + 1)
        else:
            self.scan_text(paths, data.decode("utf-8", errors="replace"), blob)

    def scan_text(self, paths, text, blob, assignments=True, line_base=1):
        for rule, pattern in TOKEN_PATTERNS:
            for m in pattern.finditer(text):
                if not placeholder(m.group()) and not fixture(paths, m.group()):
                    self.hit(paths, text.count("\n", 0, m.start()) + line_base, rule, blob)
        for m in JWT_PATTERN.finditer(text):
            try:
                parts = m.group().split(".")
                header, payload = (json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))) for p in parts[:2])
                if isinstance(header, dict) and header.get("alg") and isinstance(payload, dict):
                    self.hit(paths, text.count("\n", 0, m.start()) + line_base, "凭据格式：JWT", blob)
            except (ValueError, UnicodeError):
                pass
        if not assignments:
            return
        def check(key, value, line):
            # HTTP 认证方案名称不是凭据；带实际内容的 Bearer/Basic 仍检查。
            if normal_key(key) == "authorization" and value.strip().lower() in {"bearer", "basic"}:
                return
            if normal_key(key).endswith("credentials") and value in {"omit", "include", "same-origin"}:
                return
            if sensitive_key(key) and not placeholder(value) and not fixture(paths, value):
                self.hit(paths, line, "敏感键字面赋值", blob)
        is_python = all(p.lower().endswith((".py", ".pyw")) for p in paths)
        is_json = any(p.lower().endswith((".json", ".jsonl")) for p in paths)
        if is_python:
            for key, value, line in python_assignments(text):
                check(key, value, line)
        else:
            for m in ASSIGN_PATTERN.finditer(text):
                check(m["key"], m["value"], text.count("\n", 0, m.start()) + 1)
        if is_json:
            for key, value, line in json_assignments(text):
                check(key, value, line)
        config_text = any(PurePosixPath(p.lower()).name.startswith(".env") or p.lower().endswith((".ini", ".cfg", ".properties")) for p in paths)
        source_text = any(p.lower().endswith((".py", ".pyw", ".js", ".ts", ".vue", ".ps1", ".php")) for p in paths)
        lines = text.splitlines()
        for key, value, line in parse_env(text):
            # 文档中的非字面表达式（如 token = data.get(...)）不是 dotenv 值。
            raw = DOTENV_PATTERN.match(lines[line - 1])[2]
            if config_text or (not source_text and (raw.startswith(("'", '"')) or re.fullmatch(r"[A-Za-z0-9_./:@!+%$<>{}*-]+", raw))):
                check(key, value, line)
        for path in paths:
            if PurePosixPath(path.lower()).name == "llm.json":
                # 空/占位也属于不该分发的运行态密钥字段。
                if re.search(r'(?i)["\']api[_-]?key["\']\s*:', text) or any(normal_key(k) == "api_key" for k, _, _ in json_assignments(text)):
                    self.hit((path,), 0, "LLM 配置包含 api_key 字段", blob)

    def report(self):
        for path, digest in sorted(self.evidence):
            print(f"[依赖哈希一致] 路径={json.dumps(path, ensure_ascii=False)} SHA256={digest}")
        for label, rows in (("命中", self.findings), ("待复核", self.review), ("未完整检查", self.incomplete)):
            for path, blob, line, rule in sorted(rows):
                # JSON 转义路径，避免换行/控制字符造成报告注入；绝不打印匹配值。
                where = f"路径={json.dumps(path, ensure_ascii=False)}"
                if blob:
                    where += f" blob={blob}"
                print(f"[{label}] {where} 行={line} 规则={rule}")
        print(f"检查完成：扫描 {self.count} 个文件/唯一 blob，命中 {len(self.findings)} 项，待复核 {len(self.review)} 项，未完整检查 {len(self.incomplete)} 项。")
        return 2 if self.incomplete or self.review else (1 if self.findings else 0)


def git(root: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError("Git 读取失败")
    return result.stdout


def index_entries(root):
    entries = {}
    for item in git(root, "ls-files", "--stage", "-z").split(b"\0"):
        if item:
            info, raw_path = item.split(b"\t", 1)
            mode, oid, stage = info.decode("ascii").split()
            entries.setdefault(os.fsdecode(raw_path), []).append((mode, oid, stage))
    return entries


def scan_git(audit, staged):
    root = audit.root
    entries = index_entries(root)
    if staged:
        paths = set(os.fsdecode(p) for p in git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMRTU", "-z").split(b"\0") if p)
    else:
        paths = set(os.fsdecode(p) for p in git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0") if p)
    for path in sorted(paths):
        indexed = entries.get(path, [])
        if any(stage != "0" for _, _, stage in indexed):
            audit.problem(path, "暂存区存在未解决冲突")
            continue
        if indexed and indexed[0][0] == "160000":
            audit.problem(path, "子模块内部未检查，请单独审计")
            continue
        if staged:
            if not indexed:
                audit.problem(path, "暂存区条目不可读取")
                continue
            mode, oid, _ = indexed[0]
            if mode == "120000":
                audit.paths_check((path,), oid)
                audit.problem(path, "符号链接目标未检查", oid)
                continue
            audit.scan((path,), git(root, "cat-file", "blob", oid), oid)
        else:
            file = root / path
            try:
                if file.is_symlink():
                    audit.paths_check((path,))
                    audit.problem(path, "符号链接目标未检查")
                elif not file.exists():
                    # 已在工作树删除且尚未暂存的文件不再属于当前候选内容。
                    continue
                elif file.is_file():
                    audit.scan((path,), file.read_bytes())
                else:
                    audit.problem(path, "不是普通文件，无法读取")
            except OSError:
                audit.problem(path, "候选文件读取失败")


def scan_tree(audit, tree, source_tree=False):
    if tree.is_symlink() or not tree.is_dir():
        audit.problem(str(tree), "--tree 必须指向实际目录，不能传入安装包或符号链接")
        return
    def onerror(_):
        audit.problem(str(tree), "分发目录遍历失败")
    for directory, dirs, files in os.walk(tree, followlinks=False, onerror=onerror):
        if source_tree:
            # 仅显式源码导出模式允许跳过这些依赖/临时目录；资源模式零忽略。
            ignored = {".git", ".venv-build", "venv-build", "node_modules", "target", "build"}
            dirs[:] = [name for name in dirs if name not in ignored or (Path(directory) / name).is_symlink()]
        for name in sorted(dirs + files):
            file = Path(directory) / name
            path = file.relative_to(tree).as_posix()
            try:
                mode = file.lstat().st_mode
                if stat.S_ISLNK(mode):
                    audit.paths_check((path,))
                    audit.problem(path, "符号链接目标未检查")
                elif stat.S_ISREG(mode):
                    audit.scan((path,), file.read_bytes())
                elif stat.S_ISDIR(mode):
                    audit.paths_check((path,))
                else:
                    audit.problem(path, "分发目录含非普通文件")
            except OSError:
                audit.problem(path, "分发文件读取失败")


def scan_history(audit):
    root = audit.root
    # 遍历所有可达提交树，保留同一 blob 的全部历史路径，防止改名绕过路径规则。
    trees = set(git(root, "log", "--all", "--format=%T").splitlines())
    blobs = defaultdict(set)
    for tree in sorted(trees):
        for item in git(root, "ls-tree", "-r", "-z", tree.decode("ascii")).split(b"\0"):
            if not item:
                continue
            info, raw_path = item.split(b"\t", 1)
            mode, kind, oid = info.decode("ascii").split()
            path = os.fsdecode(raw_path)
            if mode == "120000" or kind != "blob":
                audit.paths_check((path,), oid)
                audit.problem(path, "历史符号链接或子模块内部未检查", oid)
            else:
                blobs[oid].add(path)
    # batch 协议逐个写入/读取，既避免重复扫描，又不把所有内容堆进内存。
    with subprocess.Popen(["git", "-C", str(root), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            for oid, paths in sorted(blobs.items()):
                proc.stdin.write(oid.encode("ascii") + b"\n")
                proc.stdin.flush()
                header = proc.stdout.readline().split()
                if len(header) != 3 or header[1] != b"blob":
                    raise RuntimeError("历史 blob 读取失败")
                size = int(header[2])
                data = proc.stdout.read(size)
                if len(data) != size or proc.stdout.read(1) != b"\n":
                    raise RuntimeError("历史 blob 读取不完整")
                audit.scan(tuple(sorted(paths)), data, oid)
        finally:
            proc.stdin.close()
        if proc.wait():
            raise RuntimeError("历史 blob 读取失败")
    print("历史范围：全部分支、标签及其他 --all 可达引用；不含已回收/不可达对象与远端未获取的历史。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="本地只读凭据审计，不输出密钥值；压缩安装包需先解包。")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--staged", action="store_true", help="检查本次暂存变更的 Git blob（不是工作树）")
    modes.add_argument("--tree", type=Path, metavar="目录", help="递归检查分发目录，不使用 gitignore")
    modes.add_argument("--history", action="store_true", help="按唯一 blob 检查 Git 全部可达历史")
    parser.add_argument("--env-file", type=Path, action="append", default=[], metavar="文件", help="额外本地 .env 精确值来源（可重复；缺失不失败）")
    parser.add_argument("--source-tree", action="store_true", help="仅配合 --tree：源码导出跳过 .git/venv-build/node_modules/target/build；资源扫描不要启用")
    parser.add_argument("--trusted-runtime", type=Path, metavar="目录", help="仅配合 --tree：同名上游 dsh Windows runtime 哈希一致时格式特征列待复核；不豁免精确泄漏或 PE 未解包")
    args = parser.parse_args(argv)
    if (args.source_tree or args.trusted_runtime) and not args.tree:
        parser.error("--source-tree 和 --trusted-runtime 必须与 --tree 同时使用")
    root = Path(__file__).resolve().parents[1]
    try:
        # 脚本所在仓库优先；复制脚本用于别的目录时由当前 Git 根定位。
        root = Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel")).strip())
    except (OSError, RuntimeError):
        if not args.tree:
            print("[未完整检查] 无法定位 Git 仓库。")
            return 2
    data_root = Path(os.environ["QXC_DATA_DIR"]).expanduser() if os.environ.get("QXC_DATA_DIR", "").strip() else root / "data"
    env_files = [
        root / ".env", root / "server" / ".env", root / "server" / ".env.build", root / "server" / ".env.test",
        data_root / "config" / ".env", data_root / "config" / "credentials.env", *args.env_file,
    ]
    if args.trusted_runtime and (args.trusted_runtime.is_symlink() or not args.trusted_runtime.is_dir()):
        parser.error("--trusted-runtime 必须指向实际的上游 runtime 目录")
    audit = Audit(root, env_files, args.trusted_runtime)
    try:
        if args.tree:
            scan_tree(audit, args.tree.absolute(), args.source_tree)
        elif args.history:
            scan_history(audit)
        else:
            scan_git(audit, args.staged)
    except (OSError, RuntimeError, ValueError, MemoryError, RecursionError):
        audit.problem(str(root), "检查中断，未打印异常正文以免泄漏凭据")
    return audit.report()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
