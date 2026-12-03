"""球小策 Studio 凭据与环境配置的唯一入口（后端、MCP、构建脚本、测试共用）。

职责：
- 按 config/env-contract.json 契约把每个键归入 A/B/C/D/ENV 类，各类落到固定文件：
  A 本机配置与开发者凭据  → server/.env（设 QXC_DATA_DIR 时为 QXC_DATA_DIR/config/.env）
  B 运行期用户凭据        → <数据根>/config/credentials.env（程序自管，不进任何凭据仓）
  C 构建期凭据            → server/.env.build
  D 测试与联调凭据        → server/.env.test
  ENV 只能由真实环境变量提供（决定 .env 位置本身的键）
- load_into_environ()：进程启动时把 A 类**非机密**配置载入环境，不覆盖已显式设置的环境变量；
  机密键一律经 get_credential() 按需读文件，保证界面修改后无需重启即生效。
- write_credentials()：按类别写入 A 或 B 文件；C/D/ENV 类与未登记的键拒绝写入。
- check()：只返回键名、类别、来源与问题，不返回任何值。

文件允许是符号链接（凭据集中到本机私有真源时使用）：读取跟随链接；写入以 0600 临时文件
原子替换**目标文件**，保留链接本身。
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values

_LOCK = threading.RLock()
_ROOT = Path(__file__).resolve().parent
CONTRACT_FILE = _ROOT / "config" / "env-contract.json"
WRITABLE_CLASSES = ("A", "B")
# 启动时载入进程环境的冲突记录：键名 → 说明（不含值），供 check() 报告
_LOAD_CONFLICTS: dict[str, str] = {}


class CredentialError(RuntimeError):
    """凭据文件不可用（断链、非普通文件、契约缺失）。错误文本不含任何凭据值。"""


@lru_cache(maxsize=1)
def contract() -> dict:
    """读取并缓存凭据契约。

    Returns:
        {"keys": {键名: 属性}, "patterns": [前缀规则], "classes": {...}}

    Raises:
        CredentialError: 契约文件缺失或格式错误（属于安装不完整，必须明确失败）。
    """
    try:
        raw = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CredentialError(f"凭据契约文件缺失或损坏：{CONTRACT_FILE}") from exc
    return {
        "keys": {item["key"]: item for item in raw["keys"]},
        "patterns": raw.get("patterns", []),
        "classes": raw.get("classes", {}),
    }


def spec(name: str) -> dict | None:
    """返回键的契约属性（含前缀规则匹配）；未登记返回 None。"""
    data = contract()
    if name in data["keys"]:
        return data["keys"][name]
    for rule in data["patterns"]:
        if name.startswith(rule["prefix"]) and len(name) > len(rule["prefix"]):
            return {"key": name, **{k: v for k, v in rule.items() if k != "prefix"}}
    return None


def key_class(name: str) -> str | None:
    """键所属类别 A/B/C/D/ENV；未登记返回 None。"""
    item = spec(name)
    return item["class"] if item else None


def _data_root() -> Path:
    root = (os.environ.get("QXC_DATA_DIR") or "").strip()
    return Path(root).expanduser() if root else _ROOT / "data"


def credential_file(cls: str = "A") -> Path:
    """某一类凭据的文件路径（不保证存在）。

    Args:
        cls: A/B/C/D。
    """
    root = (os.environ.get("QXC_DATA_DIR") or "").strip()
    if cls == "A":
        return Path(root).expanduser() / "config" / ".env" if root else _ROOT / "server" / ".env"
    if cls == "B":
        return _data_root() / "config" / "credentials.env"
    if cls == "C":
        return _ROOT / "server" / ".env.build"
    if cls == "D":
        return _ROOT / "server" / ".env.test"
    raise ValueError(f"类别 {cls} 没有对应的凭据文件")


def _resolve(path: Path) -> Path:
    """符号链接跟随到目标，普通文件原样返回；断链或目标不是普通文件时报错。"""
    if not path.is_symlink():
        return path
    target = path.resolve()
    if not target.exists():
        raise CredentialError(f"凭据符号链接指向的文件不存在：{path}，请修复链接或私有真源")
    if not target.is_file():
        raise CredentialError(f"凭据符号链接必须指向普通文件：{path}")
    return target


def read_file(path: Path) -> dict[str, str]:
    """读取一个 .env 文件为字典（不存在返回空字典，不做变量插值）。"""
    target = _resolve(path)
    if not target.exists():
        return {}
    return {k: v for k, v in dotenv_values(target, encoding="utf-8", interpolate=False).items() if v is not None}


def read_credentials() -> dict[str, str]:
    """运行时可见的 A + B 两个文件合并结果（同名时以键所属类别的文件为准）。"""
    merged = read_file(credential_file("A"))
    for name, value in read_file(credential_file("B")).items():
        if key_class(name) == "B" or name not in merged:
            merged[name] = value
    return merged


def read_all_files() -> dict[str, str]:
    """A/B/C/D 四个文件里全部的键值（供上传前凭据拦截做精确值比对，不对外返回）。"""
    values: dict[str, str] = {}
    for cls in ("A", "B", "C", "D"):
        try:
            values.update({f"{cls}:{k}": v for k, v in read_file(credential_file(cls)).items()})
        except CredentialError:
            continue
    return values


def get_credential(name: str, default: str = "") -> str:
    """读取一个键：先读其类别对应的文件（每次读盘，界面修改即时生效），再回退真实环境变量。

    未登记的键只读环境变量。文件里的值优先于环境变量，是因为界面保存只写文件；
    环境变量口径保留给容器与测试注入。
    """
    cls = key_class(name)
    if cls in ("A", "B", "C", "D"):
        stored = read_file(credential_file(cls))
        if stored.get(name):
            return stored[name]
    return os.environ.get(name) or default


def load_into_environ() -> list[str]:
    """进程启动时调用：把 A 类非机密配置载入 os.environ（必须在导入 app.config 之前）。

    - 不覆盖已显式设置的环境变量；值不同或显式值为空串时记为冲突（只记键名）。
    - 机密键、B/C/D/ENV 类键与未登记键都不载入。

    Returns:
        实际载入的键名列表。

    Raises:
        CredentialError: A 类文件是断开的符号链接等不可用状态。
    """
    loaded: list[str] = []
    for name, value in read_file(credential_file("A")).items():
        item = spec(name)
        if not item or item["class"] != "A" or item.get("secret"):
            continue
        current = os.environ.get(name)
        if current is None:
            os.environ[name] = value
            loaded.append(name)
        elif current != value:
            _LOAD_CONFLICTS[name] = "显式环境变量为空串，文件值未生效" if current == "" else "显式环境变量与 .env 值不同，以环境变量为准"
    return loaded


def injected_env(process: str) -> dict[str, str]:
    """需要注入给某类子进程的机密（契约 inject 字段），值每次现读。

    Args:
        process: 子进程类别，如 "engine"。
    """
    out: dict[str, str] = {}
    for name, item in contract()["keys"].items():
        if process in (item.get("inject") or []):
            value = get_credential(name)
            if value:
                out[name] = value
    return out


def write_credentials(updates: dict[str, str | None]) -> None:
    """写入 A 或 B 类键；空串或 None 表示删除该键。

    唯一临时文件以 0600 创建；整文件原子替换，保留无关配置和注释；文件是符号链接时替换目标。

    Raises:
        ValueError: 键名不合法、未在契约登记、类别不可由程序写入，或值含换行。
    """
    groups: dict[str, dict[str, str | None]] = {}
    for name, value in updates.items():
        if not name.isidentifier() or not name.isupper():
            raise ValueError("环境变量名不合法")
        cls = key_class(name)
        if cls is None:
            raise ValueError(f"{name} 未在凭据契约 config/env-contract.json 登记，拒绝写入")
        if cls not in WRITABLE_CLASSES:
            raise ValueError(f"{name} 属于 {cls} 类，只能手工维护，程序不得写入")
        if value is not None and (not isinstance(value, str) or any(c in value for c in "\r\n\x00")):
            raise ValueError("凭据值必须是无换行字符串")
        groups.setdefault(cls, {})[name] = value or None
    with _LOCK:
        for cls, items in groups.items():
            _write_file(credential_file(cls), items)


def _write_file(path: Path, updates: dict[str, str | None]) -> None:
    """原子改写一个 .env 文件：删除被更新的旧行，追加非空新值。"""
    target = _resolve(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lines = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    out = []
    for line in lines:
        raw = line.strip()
        if raw.startswith("export "):
            raw = raw[7:].lstrip()
        name = raw.split("=", 1)[0].strip() if "=" in raw and not raw.startswith("#") else None
        if name in updates:
            continue
        out.append(line)
    for name, value in updates.items():
        if value is not None:
            encoded = value.replace("\\", "\\\\").replace("'", "\\'")
            out.append(f"{name}='{encoded}'")
    fd, tmp = tempfile.mkstemp(prefix=".env.", dir=target.parent)
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(out) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def check() -> dict:
    """凭据自检：键名、类别、是否已配置、来源与问题清单。**不返回任何值。**

    Returns:
        {"files": [...], "keys": [...], "issues": [...]}；issues 每项 {key?, file?, problem, fix}。
    """
    issues: list[dict] = []
    files = []
    present: dict[str, set[str]] = {}
    for cls in ("A", "B"):
        path = credential_file(cls)
        info = {"class": cls, "path": str(path), "exists": False, "symlink": path.is_symlink(), "mode": None}
        try:
            target = _resolve(path)
            if target.exists():
                info["exists"] = True
                info["mode"] = oct(stat.S_IMODE(target.stat().st_mode))
                # Windows(NTFS)无 Unix 权限位，st_mode 恒为 0o666，检查必然误报，故仅在 POSIX 系统检查
                if os.name == "posix" and stat.S_IMODE(target.stat().st_mode) & 0o077:
                    issues.append({"file": str(path), "problem": "文件权限过宽（其他用户可读）",
                                   "fix": f"执行 chmod 600 {target}"})
                for name, value in read_file(path).items():
                    if value:
                        present.setdefault(name, set()).add(cls)
        except CredentialError as exc:
            issues.append({"file": str(path), "problem": str(exc), "fix": "修复符号链接目标，或删除链接后在界面重新配置"})
        files.append(info)
    keys = []
    for name, item in contract()["keys"].items():
        sources = sorted(present.get(name, set()))
        if os.environ.get(name) and item["class"] in ("A", "ENV") and not item.get("secret"):
            sources.append("环境变量")
        keys.append({"key": name, "class": item["class"], "secret": bool(item.get("secret")),
                     "configured": bool(sources), "sources": sources})
    for name, classes in present.items():
        cls = key_class(name)
        if cls is None:
            issues.append({"key": name, "problem": "文件中存在未在凭据契约登记的键",
                           "fix": "确认用途后登记到 config/env-contract.json，或从文件中删除"})
        elif cls == "ENV":
            issues.append({"key": name, "problem": "该键只能由真实环境变量设置，写在 .env 里不生效",
                           "fix": "从 .env 删除，改在启动命令或进程管理器里设置"})
        elif cls in ("C", "D"):
            issues.append({"key": name, "problem": f"{cls} 类凭据不应出现在运行时文件中",
                           "fix": f"移到 {credential_file(cls)}"})
        elif cls not in classes:
            issues.append({"key": name, "problem": f"该键属于 {cls} 类，却写在 {'/'.join(sorted(classes))} 类文件里，不会被读取",
                           "fix": f"移到 {credential_file(cls)}"})
    for name, problem in _LOAD_CONFLICTS.items():
        issues.append({"key": name, "problem": problem, "fix": "删除多余的一处，保证只有一个来源"})
    return {"files": files, "keys": keys, "issues": issues}
