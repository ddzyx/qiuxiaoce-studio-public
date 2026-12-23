"""插件安装器：校验、解包、签名、依赖安装、版本切换、回滚、启停、卸载、开发者模式挂载。

所属：server/app/plugins。

安装顺序（每一步都可能拒绝，且都带各自的失败类别）：
    体积上限 → 摘要校验 → 清单 v2 校验（含 studio.min/max）→ 付费拦截 →
    签名校验（L2/L3 必须已签名，除非开发者模式）→ 包内疑似密钥扫描 →
    安全解包（zip-slip / 链接条目 / 条目数 / 展开体积）→ 组件可达性校验 →
    依赖钉版校验与安装（L2）→ 原子切换 current → 挂载 → 写登记

「失败不毁旧版本」靠两点保证：
1. 先解到插件目录下的暂存目录，全部校验通过才 os.replace 成 versions/<ver>；
2. current 是软链，只有新版本就位后才切换；切换后挂载失败则切回旧版本并回滚登记。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
import zlib
from pathlib import Path
from typing import Any

import qxc_credentials

from ..config import PLUGIN_PIP_INDEX
from ..services import credential_guard
from . import manifest as manifest_mod
from . import mount, registry, signing
from .errors import PluginError

# 包体上限：压缩后 20MB（与「商店包 8MB」口径不同——插件可以带依赖清单与前端产物）
MAX_PAYLOAD = 20 * 1024 * 1024
# 解压边界：极小压缩比可撑爆磁盘；条目数防「海量小文件」拖死解包
MAX_UNCOMPRESSED = 80 * 1024 * 1024
MAX_ENTRIES = 2000
# 流式解压分块大小：64KB，按真实解压字节数累加校验上限，不信任可伪造的 zip 头部 file_size
_READ_CHUNK_SIZE = 64 * 1024
# 保留的旧版本目录数（当前版本之外）
MAX_OLD_VERSIONS = 2
# requirements 行：包名[额外依赖]==版本（必须完全钉死；不收 -r/-e/目录/git 直装）
_REQ_LINE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?==[0-9][^\s;]*$")
# 开发者模式开关（wb_settings，非机密）
DEV_MODE_KEY = "plugins_dev_mode"
# 生命周期日志（每个插件自己一份，随插件目录一起卸载）
LOG_NAME = "plugin.log"

SCAN_TEXT_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".ts", ".json", ".md", ".txt", ".yml", ".yaml",
                      ".toml", ".ini", ".cfg", ".env", ".sh", ".ps1")


# ---------------------------------------------------------------------------
# 开发者模式开关（wb_settings，非机密，可随时开关）
# ---------------------------------------------------------------------------

def dev_mode() -> bool:
    """开发者模式是否开启（未设置 = 关闭）。"""
    from ..services import settings_service

    try:
        value = (settings_service.get_workbench_settings().get(DEV_MODE_KEY) or "").strip().lower()
    except Exception:  # noqa: BLE001  领域库尚未初始化时按关闭处理
        return False
    return value in ("1", "true", "yes", "on")


def set_dev_mode(enabled: bool) -> bool:
    """开关开发者模式；返回开关后的状态。"""
    from ..services import settings_service

    settings_service.set_internal_settings({DEV_MODE_KEY: "1" if enabled else "0"})
    return bool(enabled)


# ---------------------------------------------------------------------------
# 生命周期日志
# ---------------------------------------------------------------------------

def log_path(plugin_id: str) -> Path:
    """插件生命周期日志文件路径。"""
    return registry.plugin_root(plugin_id) / "logs" / LOG_NAME


def append_log(plugin_id: str, event: str, detail: str = "") -> None:
    """追加一行生命周期日志（只写事件与路径，**不写任何密钥值**）。"""
    try:
        path = log_path(plugin_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp}\t{event}\t{detail}".rstrip()
        with path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
    except OSError:
        pass


def read_logs(plugin_id: str, limit: int = 200) -> dict:
    """读插件日志尾部。

    Args:
        plugin_id: 插件 id。
        limit: 最多返回行数（默认 200，上限 1000）。
    Returns:
        {"id", "log_file", "lines": [...], "truncated": bool}
    """
    limit = max(1, min(int(limit or 200), 1000))
    path = log_path(plugin_id)
    if not path.is_file():
        return {"id": plugin_id, "log_file": str(path), "lines": [], "truncated": False}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"id": plugin_id, "log_file": str(path), "lines": [], "truncated": False}
    lines = text.splitlines()
    return {
        "id": plugin_id,
        "log_file": str(path),
        "lines": lines[-limit:],
        "truncated": len(lines) > limit,
    }


# ---------------------------------------------------------------------------
# 包体读取与校验
# ---------------------------------------------------------------------------

def _sha256(data: bytes) -> str:
    """字节摘要。"""
    return hashlib.sha256(data).hexdigest()


def _read_files(zip_bytes: bytes) -> dict[str, bytes]:
    """把 zip 读成 {相对路径: 内容}，流式按真实解压字节校验上限并拒绝越界路径、空段/. 段、重复条目与链接条目。

    Raises:
        PluginError: kind=zip（不是 zip 或压缩数据损坏）/ unsafe（路径越界、重复条目、链接条目、条目数或体积超限）。
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as e:
        raise PluginError("包体不是合法的 zip 文件（应为打包工具产出的 .zip）", kind="zip") from e
    files: dict[str, bytes] = {}
    total = 0
    try:
        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_ENTRIES:
                raise PluginError(f"包内文件数超上限（{len(infos)} / {MAX_ENTRIES}）", kind="unsafe")
            for info in infos:
                name = info.filename
                if "\x00" in name or "\\" in name or name.startswith("/"):
                    raise PluginError(f"包内含非法路径：{name}", kind="unsafe")
                if info.is_dir() or name.endswith("/"):
                    trimmed = name[:-1] if name.endswith("/") else name
                    if trimmed:
                        dir_parts = trimmed.split("/")
                        if any(p in ("", ".", "..") or ":" in p for p in dir_parts):
                            raise PluginError(f"包内含非法目录路径：{name}", kind="unsafe")
                    continue
                parts = name.split("/")
                if not parts or any(p in ("", ".", "..") for p in parts):
                    raise PluginError(f"包内含非法或不规范路径（不得含空段、. 或 ..）：{name}", kind="unsafe")
                # Windows 盘符绝对路径（C:/x）同样会写到目标目录之外
                if ":" in parts[0]:
                    raise PluginError(f"包内含绝对路径：{name}", kind="unsafe")
                # 链接（unix 符号链接 / Windows 重解析点）一律拒绝：解出来会指向包外
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise PluginError(f"包内含符号链接条目：{name}（链接会把包外文件带进安装目录）", kind="unsafe")
                clean_name = "/".join(parts)
                if clean_name in files:
                    raise PluginError(f"包内存在重复的文件条目：{clean_name}", kind="unsafe")
                chunks: list[bytes] = []
                with zf.open(info, "r") as stream:
                    while True:
                        chunk = stream.read(_READ_CHUNK_SIZE)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_UNCOMPRESSED:
                            raise PluginError(
                                f"包展开后超过 {MAX_UNCOMPRESSED // 1024 // 1024}MB 上限（小压缩比不等于小体积）",
                                kind="unsafe",
                            )
                        chunks.append(chunk)
                files[clean_name] = b"".join(chunks)
    except (zipfile.BadZipFile, zlib.error, EOFError) as e:
        raise PluginError("包体压缩数据损坏，无法安全解压", kind="zip") from e
    if not files:
        raise PluginError("包是空的（没有任何文件）", kind="zip")
    return files


def _find_manifest(files: dict[str, bytes]) -> str:
    """定位包内清单，返回其相对路径（顶层或唯一一层子目录内均可）。"""
    if manifest_mod.MANIFEST_FILENAME in files:
        return manifest_mod.MANIFEST_FILENAME
    candidates = [p for p in files
                  if p.endswith("/" + manifest_mod.MANIFEST_FILENAME) and p.count("/") == 1]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise PluginError(f"包内没有 {manifest_mod.MANIFEST_FILENAME}（插件清单 v2）", kind="manifest")
    raise PluginError(f"包内有多份 {manifest_mod.MANIFEST_FILENAME}，无法判断哪份是清单", kind="manifest")


def _scan_secrets(files: dict[str, bytes]) -> None:
    """扫描包内文本文件的疑似凭据（复用 credential_guard 的高置信特征），命中即拒装。

    只报路径，不回显匹配内容：报错本身不能变成泄漏渠道。
    """
    for path, data in files.items():
        if not path.lower().endswith(SCAN_TEXT_SUFFIXES):
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in credential_guard._PATTERNS:  # 与上传前检查同一份特征，避免两处漂移
            if pattern.search(text):
                raise PluginError(
                    f"包内文件疑似含真实密钥：{path}（插件不得打包任何凭据，密钥应由用户填写）",
                    kind="suspected_secret",
                )


def _check_signature(
    files: dict[str, bytes],
    level: int,
    dev: bool,
    *,
    source: str = "local",
    manifest_path: str = "",
) -> bool:
    """校验签名；返回是否已签名（支持顶层或唯一一层包装子目录内的 qxc-plugin.sig）。

    规则：
    - 来自商店（source == "store"）且非开发者模式：所有等级（含 L1）都必须含合法的
      `qxc-plugin.sig` 并通过 Ed25519 验签，防止供应链投毒或包篡改；
    - 本地导入（source == "local"）：L2/L3 非开发者模式必须签名，L1 允许未签名；
    - 只要包内带了 `qxc-plugin.sig`，无论来源和等级都强制验签。

    Raises:
        PluginError: kind=unsigned / signature / signing_key。
    """
    base = Path(manifest_path).parent.as_posix() if manifest_path else ""
    has_base = base not in ("", ".")
    base_prefix = f"{base}/" if has_base else ""

    sig_raw = files.get(signing.SIG_FILENAME)
    verify_files = files
    if sig_raw is None and has_base:
        nested_sig = f"{base_prefix}{signing.SIG_FILENAME}"
        if nested_sig in files:
            sig_raw = files[nested_sig]
            # 1 层目录插件剥离目录前缀后再计算签名载荷，保证与根打包结构一致
            verify_files = {
                k[len(base_prefix):]: v
                for k, v in files.items()
                if k.startswith(base_prefix)
            }
    if sig_raw is None:
        if source == "store" and not dev:
            raise PluginError(
                f"来自商店的插件（L{level}）缺少签名文件 {signing.SIG_FILENAME}；"
                "所有商店插件必须通过 Ed25519 验签，未签名包只能在开发者模式下安装",
                kind="unsigned",
            )
        if level >= 2 and not dev:
            raise PluginError(
                f"该插件含 L{level} 组件但包里没有签名文件 {signing.SIG_FILENAME}；"
                "未签名的 L2/L3 插件会执行本机代码，只能在开发者模式下安装",
                kind="unsigned",
            )
        return False
    try:
        sig_text = sig_raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise PluginError(f"{signing.SIG_FILENAME} 不是 UTF-8 文本", kind="signature") from e
    try:
        signing.verify(verify_files, sig_text)
    except signing.SigningError as e:
        raise PluginError(str(e), kind="signing_key" if e.kind == "missing_key" else "signature") from e
    return True


def _resolve_inside_root(root_resolved: Path, root: Path, rel: str, label: str) -> Path:
    """解析组件路径并校验不通过符号链接逃逸插件根目录。"""
    target = root / manifest_mod.component_dir(rel)
    try:
        resolved = target.resolve()
        resolved.relative_to(root_resolved)
    except (OSError, ValueError) as exc:
        raise PluginError(f"{label} 路径越界：{rel}", kind="manifest") from exc
    return resolved


def _verify_components(root: Path, manifest: dict) -> None:
    """校验组件文件确实存在、不越界且命名合规（在切换 current 之前执行）。

    Skill 目录必须含 SKILL.md，且 frontmatter 的 name 等于目录名并满足 dsh 的 kebab 契约——
    不合规的包装上去引擎会静默跳过，用户以为生效了其实永远不生效。
    dsh 只发现 `<root>/<name>/SKILL.md`，不接受嵌套。
    """
    root_resolved = root.resolve()
    components = manifest.get("components") or {}
    for rel in components.get("skills") or []:
        skill_dir = _resolve_inside_root(root_resolved, root, rel, "skills")
        if not skill_dir.is_dir() or not (skill_dir / "SKILL.md").is_file():
            raise PluginError(f"Skill 组件缺少 SKILL.md：{rel}", kind="manifest")
        if not manifest_mod.ID_RE.match(skill_dir.name):
            raise PluginError(
                f"Skill 目录名 {skill_dir.name} 不符合引擎 kebab 契约（小写字母数字，单个连字符分隔）",
                kind="skill_name",
            )
        text = (skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="replace")
        m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.S)
        if not m:
            raise PluginError(f"Skill 缺少 YAML frontmatter：{rel}/SKILL.md", kind="manifest")
        name = ""
        description = ""
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip()
            if key == "name":
                name = value.strip().strip('"').strip("'")
            elif key == "description":
                description = value.strip().strip('"').strip("'")
        if name != skill_dir.name:
            raise PluginError(
                f"Skill 的 frontmatter name（{name or '空'}）必须等于目录名（{skill_dir.name}）："
                "dsh 只发现 name 与目录名一致的 Skill，不一致会被静默跳过",
                kind="skill_name",
            )
        if not description:
            raise PluginError(f"Skill 缺少 description：{rel}/SKILL.md", kind="manifest")
    for key in ("agents", "prompts", "rules", "dicts"):
        for rel in components.get(key) or []:
            resolved = _resolve_inside_root(root_resolved, root, rel, key)
            if not resolved.is_file():
                raise PluginError(f"{key} 组件文件不存在：{rel}", kind="manifest")
    for rel in components.get("report_prompts") or []:
        resolved = _resolve_inside_root(root_resolved, root, rel, "report_prompts")
        if resolved.is_file():
            if resolved.suffix.lower() not in (".md", ".markdown"):
                raise PluginError(f"report_prompts 只允许 .md 文件或目录：{rel}", kind="manifest")
        elif resolved.is_dir():
            files = [f for f in resolved.iterdir() if f.is_file() and not f.name.startswith(".")]
            md_files = [f for f in files if f.suffix.lower() in (".md", ".markdown")]
            if not md_files:
                raise PluginError(f"report_prompts 目录为空（缺少 .md 文件）：{rel}", kind="manifest")
            bad = [f.name for f in files if f.suffix.lower() not in (".md", ".markdown")]
            if bad:
                raise PluginError(f"report_prompts 目录只允许 .md 文件，发现：{bad[0]}", kind="manifest")
        else:
            raise PluginError(f"report_prompts 组件路径不存在：{rel}", kind="manifest")
    for key in ("mcp", "backend", "frontend"):
        item = components.get(key)
        if not item:
            continue
        entry_resolved = _resolve_inside_root(root_resolved, root, item["entry"], key)
        if not entry_resolved.is_file():
            raise PluginError(f"{key} 入口文件不存在：{item['entry']}", kind="manifest")
        req = item.get("requirements")
        if req:
            req_resolved = _resolve_inside_root(root_resolved, root, req, f"{key}.requirements")
            if not req_resolved.is_file():
                raise PluginError(f"{key} 依赖清单不存在：{req}", kind="manifest")
    if manifest.get("settings_schema"):
        path = _resolve_inside_root(root_resolved, root, manifest["settings_schema"], "settings_schema")
        if not path.is_file():
            raise PluginError(f"settings_schema 文件不存在：{manifest['settings_schema']}", kind="manifest")


def _check_requirements(path: Path) -> list[str]:
    """校验依赖清单全部 `==` 钉版，返回规范化后的行。

    Raises:
        PluginError: kind=dependency（有未钉版行或用了不允许的安装方式）。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise PluginError(f"依赖清单不可读：{e}", kind="dependency") from e
    out: list[str] = []
    bad: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if _REQ_LINE.match(line):
            out.append(line)
        else:
            bad.append(line)
    if bad:
        raise PluginError(
            "requirements 必须全部钉死版本（形如 package==1.2.3）；以下行不合规："
            + "、".join(bad[:5]),
            kind="dependency",
        )
    return out


def _install_deps(plugin_id: str, requirements: Path) -> str:
    """在 `<插件目录>/.venv` 里安装钉版依赖，返回解释器路径。

    无 requirements 时直接返回当前解释器（省一次 venv 创建）。索引源由
    QXC_PLUGIN_PIP_INDEX 覆盖（内网镜像 / 离线 wheel 目录）。
    """
    lines = _check_requirements(requirements)
    root = registry.plugin_root(plugin_id)
    venv_dir = root / ".venv"
    py = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    try:
        if not py.exists():
            subprocess.run([sys.executable, "-m", "venv", str(venv_dir)],
                           check=True, capture_output=True, timeout=180)
        if lines:
            cmd = [str(py), "-m", "pip", "install", "--disable-pip-version-check",
                   "-r", str(requirements)]
            if PLUGIN_PIP_INDEX:
                cmd += ["--index-url", PLUGIN_PIP_INDEX]
            proc = subprocess.run(cmd, capture_output=True, timeout=600, text=True)
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
                raise PluginError(
                    "依赖安装失败：" + (" | ".join(tail) or f"pip 退出码 {proc.returncode}"),
                    kind="dependency_install",
                )
    except PluginError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PluginError(f"依赖安装失败：{type(e).__name__}", kind="dependency_install") from e
    return str(py)


# ---------------------------------------------------------------------------
# 版本目录与 current 软链
# ---------------------------------------------------------------------------

def _versions_dir(plugin_id: str) -> Path:
    """`<插件目录>/versions`。"""
    return registry.plugin_root(plugin_id) / "versions"


def _current_link(plugin_id: str) -> Path:
    """`<插件目录>/current` 软链（Windows 目录联接）。"""
    return registry.plugin_root(plugin_id) / "current"


def _switch_current(plugin_id: str, version: str) -> None:
    """把 current 指向 versions/<version>（原子：先删旧链再建新链）。"""
    link = _current_link(plugin_id)
    if _is_link(link):
        mount._remove_dir_link(link)
    elif link.exists():
        raise PluginError(f"current 不是链接，拒绝覆盖：{link}", kind="write")
    root = registry.plugin_root(plugin_id)
    root.mkdir(parents=True, exist_ok=True)
    mount._link_dir(link, str(_versions_dir(plugin_id) / version))


def _is_link(path: Path) -> bool:
    """是否目录链接（含 Windows junction）。"""
    return mount._is_dir_link(path)


def _prune_versions(plugin_id: str, current: str, history: list[str] | None = None) -> None:
    """只保留当前版本与最多 MAX_OLD_VERSIONS 个旧版本目录。

    Args:
        current: 当前生效版本目录名。
        history: 版本历史（越靠前越新）；缺省时按目录修改时间兜底。
    """
    vdir = _versions_dir(plugin_id)
    if not vdir.is_dir():
        return
    keep = {current, *(history or [])[:MAX_OLD_VERSIONS]}
    dirs = [d for d in vdir.iterdir() if d.is_dir() and d.name not in keep]
    dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    for stale in dirs:
        shutil.rmtree(stale, ignore_errors=True)


def version_dirs(plugin_id: str) -> list[str]:
    """已安装的版本目录名（按修改时间倒序）。"""
    vdir = _versions_dir(plugin_id)
    if not vdir.is_dir():
        return []
    dirs = [d for d in vdir.iterdir() if d.is_dir()]
    dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    return [d.name for d in dirs]


# ---------------------------------------------------------------------------
# 安装 / 更新 / 回滚
# ---------------------------------------------------------------------------

def _is_protected_builtin(plugin_id: str, entry: dict | None = None) -> bool:
    """判断插件 ID 或既有登记项是否属于受保护的内置/官方源。"""
    if manifest_mod.is_reserved_id(plugin_id):
        return True
    if not isinstance(entry, dict) or not entry:
        return False
    return bool(entry.get("source") in ("builtin", "official") or entry.get("builtin_dir"))


def install_from_bytes(zip_bytes: bytes, source: str = "local", expect_sha256: str = "",
                       expect_id: str | None = None, dev: bool | None = None,
                       max_unconfirmed_level: int | None = None) -> dict:
    """校验并安装一个插件包；返回落库后的登记项。

    Args:
        zip_bytes: 包体。
        source: local（本机 zip 导入）/ store（商店下载）。
        expect_sha256: 云端下发的摘要（非空时必须与包体一致）。
        expect_id: 更新场景下必须等于包内 id（防「更新 A 却装了 B」）。
        dev: 开发者模式状态；None 时现读（测试可显式传值）。
        max_unconfirmed_level: 允许免确认安装的最高等级；验签并推导真实等级后若超出，
            直接拒绝并抛 kind="needs_confirmation"（防快照自报等级伪造）。
    Returns:
        登记项副本（不含任何密钥值）。
    Raises:
        PluginError: 各类拒绝原因（kind 见模块头）。
    """
    dev = dev_mode() if dev is None else dev
    if source in ("builtin", "official"):
        raise PluginError("内置/官方插件随发行版只读分发，禁止通过包体覆盖安装", kind="conflict")
    if expect_id and _is_protected_builtin(expect_id, registry.get(expect_id)):
        raise PluginError(f"插件 {expect_id} 为内置/官方插件，禁止通过外部包覆盖", kind="conflict")
    if len(zip_bytes) > MAX_PAYLOAD:
        raise PluginError(
            f"包体超过上限（{len(zip_bytes) // 1024 // 1024}MB / {MAX_PAYLOAD // 1024 // 1024}MB）",
            kind="too_large",
        )
    if expect_sha256:
        actual = _sha256(zip_bytes)
        if actual != expect_sha256.strip().lower():
            raise PluginError("包体摘要与云端下发值不一致（可能下载被截断或包被改写）", kind="checksum")

    files = _read_files(zip_bytes)
    manifest_path = _find_manifest(files)
    try:
        manifest = manifest_mod.parse(files[manifest_path].decode("utf-8"), allow_reserved_id=False)
    except UnicodeDecodeError as e:
        raise PluginError(f"{manifest_path} 不是 UTF-8 文本", kind="manifest") from e
    plugin_id = manifest["id"]
    version = manifest["version"]
    level = manifest_mod.level(manifest)

    if expect_id and plugin_id != expect_id:
        raise PluginError(f"包内插件 id 是 {plugin_id}，与目标插件 {expect_id} 不一致", kind="conflict")
    previous = registry.get(plugin_id) or {}
    if _is_protected_builtin(plugin_id, previous):
        raise PluginError(f"插件 {plugin_id} 为内置/官方插件，禁止通过外部包覆盖", kind="conflict")
    if previous.get("source") == "store":
        source = "store"
    if manifest["license"]["type"] == "paid":
        raise PluginError(
            "这是付费插件：本期只识别付费标记，不支持购买与安装（付费流程在后续版本开放）",
            kind="license",
        )
    signed = _check_signature(files, level, dev, source=source, manifest_path=manifest_path)
    _scan_secrets(files)
    if max_unconfirmed_level is not None and level > max_unconfirmed_level:
        raise PluginError(
            f"插件 {plugin_id} 验签后的真实等级为 L{level}，需要用户逐个确认权限后才可安装",
            kind="needs_confirmation",
            level=level,
        )

    plugin_root = registry.plugin_root(plugin_id)
    plugin_root.mkdir(parents=True, exist_ok=True)
    staging = plugin_root / f".incoming-{uuid.uuid4().hex[:8]}"
    backup_prev_dir: Path | None = None
    dest: Path | None = None
    try:
        staging.mkdir(parents=True, exist_ok=True)
        staging_resolved = staging.resolve()
        base = Path(manifest_path).parent
        base_str = base.as_posix()
        has_base = base_str not in ("", ".")
        base_prefix = f"{base_str}/" if has_base else ""
        for rel, data in files.items():
            if rel == signing.SIG_FILENAME or (has_base and rel == f"{base_prefix}{signing.SIG_FILENAME}"):
                target = plugin_root / signing.SIG_FILENAME
                target.write_text(data.decode("utf-8", errors="replace"), encoding="utf-8")
                continue
            if has_base:
                if not rel.startswith(base_prefix):
                    raise PluginError(
                        f"包内文件超出清单所在目录 {base_prefix}：{rel}",
                        kind="unsafe",
                    )
                inner = rel[len(base_prefix):]
            else:
                inner = rel
            if not inner:
                continue
            inner_norm = inner.replace("\\", "/")
            inner_parts = [p for p in inner_norm.split("/") if p not in ("", ".")]
            if (
                inner.startswith(("/", "\\"))
                or not inner_parts
                or ".." in inner_parts
                or ":" in inner_norm
            ):
                raise PluginError(f"包内含非法解包路径：{rel}", kind="unsafe")
            dst = staging / Path(*inner_parts)
            if not dst.resolve().is_relative_to(staging_resolved):
                raise PluginError(f"包内路径解包越界：{rel}", kind="unsafe")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        _verify_components(staging, manifest)
        if manifest["components"].get("mcp") and manifest["components"]["mcp"].get("requirements"):
            _install_deps(plugin_id, staging / manifest_mod.component_dir(
                manifest["components"]["mcp"]["requirements"]))

        versions = _versions_dir(plugin_id)
        versions.mkdir(parents=True, exist_ok=True)
        dest = versions / version
        if dest.exists():
            backup_prev_dir = versions / f".prev-{version}-{uuid.uuid4().hex[:8]}"
            os.replace(dest, backup_prev_dir)
        os.replace(staging, dest)
    except PluginError:
        if backup_prev_dir is not None and backup_prev_dir.exists() and dest is not None and not dest.exists():
            os.replace(backup_prev_dir, dest)
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except OSError as e:
        if backup_prev_dir is not None and backup_prev_dir.exists() and dest is not None and not dest.exists():
            os.replace(backup_prev_dir, dest)
        shutil.rmtree(staging, ignore_errors=True)
        raise PluginError(f"写入插件目录失败（旧版本未受影响）：{e}", kind="write") from e

    _switch_current(plugin_id, version)
    # 版本历史只记真正装成功过的版本：失败尝试留下的版本目录不会被 rollback 选中
    history = [v for v in [previous.get("version")] + list(previous.get("history") or [])
               if v and v != version]
    entry = {
        "id": plugin_id,
        "name": manifest["name"],
        "description": manifest["description"],
        "version": version,
        "level": level,
        "enabled": True,
        "source": source,
        "sha256": _sha256(zip_bytes),
        "signed": signed,
        "installed_at": previous.get("installed_at") or int(time.time()),
        "dev_path": None,
        "history": history[:MAX_OLD_VERSIONS],
        "manifest": manifest,
    }
    try:
        entry = registry.upsert(plugin_id, entry)
        mount.mount_all()
    except Exception as e:  # noqa: BLE001
        # 切换后失败（挂载抛错等）：先还原同版本备份（若有），再把 current 与登记项回滚到原版本
        if backup_prev_dir is not None and backup_prev_dir.exists() and dest is not None:
            shutil.rmtree(dest, ignore_errors=True)
            os.replace(backup_prev_dir, dest)
        _restore(plugin_id, previous)
        if isinstance(e, PluginError):
            raise
        raise PluginError(
            f"新版本已就位但挂载失败，已回滚到原版本：{type(e).__name__}", kind="write") from e
    if backup_prev_dir is not None and backup_prev_dir.exists():
        shutil.rmtree(backup_prev_dir, ignore_errors=True)
    _prune_versions(plugin_id, version, entry.get("history") or [])
    append_log(plugin_id, "install" if not previous else "update", f"version={version} source={source}")
    return entry


def update_from_bytes(plugin_id: str, zip_bytes: bytes, dev: bool | None = None) -> dict:
    """更新到包内版本；保护内置/官方源并继承商店签名校验要求，任何一步失败自动回滚到原版本。"""
    previous = registry.get(plugin_id) or {}
    if _is_protected_builtin(plugin_id, previous):
        raise PluginError(f"插件 {plugin_id} 为内置/官方插件，禁止通过外部包覆盖更新", kind="conflict")
    eff_source = "store" if previous.get("source") == "store" else "local"
    return install_from_bytes(zip_bytes, source=eff_source, expect_id=plugin_id, dev=dev)


def _restore(plugin_id: str, previous: dict) -> None:
    """把 current 与登记项恢复到指定状态（失败不抛，避免掩盖原始错误）。"""
    try:
        if previous.get("version"):
            _switch_current(plugin_id, previous["version"])
            registry.upsert(plugin_id, previous)
        else:
            link = _current_link(plugin_id)
            if _is_link(link):
                mount._remove_dir_link(link)
            registry.remove(plugin_id)
    except Exception:  # noqa: BLE001
        append_log(plugin_id, "rollback_failed", "自动回滚失败，需人工检查安装目录")
    try:
        mount.mount_all()
    except Exception:  # noqa: BLE001
        append_log(plugin_id, "mount_failed", "回滚后重新挂载失败")


def rollback(plugin_id: str) -> dict:
    """回滚到上一个已安装版本（保留的旧版本目录）。

    Raises:
        PluginError: kind=not_installed（未安装）/ no_rollback（没有可回滚的旧版本）。
    """
    entry = registry.get(plugin_id)
    if not entry:
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    if _is_protected_builtin(plugin_id, entry):
        raise PluginError(f"插件 {plugin_id} 为内置/官方插件，无外部版本历史可回滚", kind="no_rollback")
    if entry.get("source") == "dev":
        raise PluginError("开发者模式挂载的插件没有版本历史，直接改本地目录即可", kind="no_rollback")
    current = str(entry.get("version") or "")
    history = [v for v in entry.get("history") or [] if v != current]
    candidates = [v for v in history if (_versions_dir(plugin_id) / v).is_dir()]
    if not candidates:
        candidates = [v for v in version_dirs(plugin_id) if v != current]
    if not candidates:
        raise PluginError(f"插件 {plugin_id} 没有可回滚的旧版本（只装过 {current}）", kind="no_rollback")
    target = candidates[0]
    manifest_file = _versions_dir(plugin_id) / target / manifest_mod.MANIFEST_FILENAME
    try:
        manifest = manifest_mod.parse(manifest_file.read_text(encoding="utf-8"))
    except (OSError, PluginError) as e:
        raise PluginError(f"旧版本 {target} 的清单不可用（{e}），无法回滚", kind="no_rollback") from e
    _switch_current(plugin_id, target)
    updated = registry.patch(
        plugin_id,
        version=target,
        manifest=manifest,
        level=manifest_mod.level(manifest),
        name=manifest.get("name") or entry.get("name"),
        # 版本历史随回滚翻转：刚离开的版本排在历史最前，可再切回去
        history=([current] + [v for v in history if v != target])[:MAX_OLD_VERSIONS],
    )
    mount.mount_all()
    append_log(plugin_id, "rollback", f"{current} -> {target}")
    return updated


# ---------------------------------------------------------------------------
# 开发者模式：挂载本地目录
# ---------------------------------------------------------------------------

def install_dev_dir(path: str | Path) -> dict:
    """开发者模式下把本地目录挂成插件（改文件即生效，不复制、不签名）。

    Raises:
        PluginError: kind=dev_mode / manifest / id / write。
    """
    if not dev_mode():
        raise PluginError(
            "挂载本地目录只在开发者模式下可用（本地目录是未签名的可执行代码）",
            kind="dev_mode",
        )
    root = Path(str(path)).expanduser().resolve()
    if not root.is_dir():
        raise PluginError(f"目录不存在：{root}", kind="manifest")
    mf = root / manifest_mod.MANIFEST_FILENAME
    if not mf.is_file():
        raise PluginError(f"目录内没有 {manifest_mod.MANIFEST_FILENAME}", kind="manifest")
    manifest = manifest_mod.parse(mf.read_text(encoding="utf-8"), allow_reserved_id=False)
    plugin_id = manifest["id"]
    level = manifest_mod.level(manifest)
    _verify_components(root, manifest)
    previous = registry.get(plugin_id) or {}
    if _is_protected_builtin(plugin_id, previous):
        raise PluginError(
            f"插件 {plugin_id} 为内置/官方插件，禁止以本地目录覆盖挂载",
            kind="conflict",
        )
    if previous and previous.get("source") != "dev":
        raise PluginError(
            f"插件 {plugin_id} 已从包安装（{previous.get('version')}），先卸载再挂本地目录",
            kind="conflict",
        )
    entry = {
        "id": plugin_id,
        "name": manifest["name"],
        "description": manifest["description"],
        "version": manifest["version"],
        "level": level,
        "enabled": True,
        "source": "dev",
        "sha256": "",
        "signed": False,
        "installed_at": previous.get("installed_at") or int(time.time()),
        "dev_path": str(root),
        "manifest": manifest,
    }
    entry = registry.upsert(plugin_id, entry)
    mount.mount_all()
    append_log(plugin_id, "dev_link", str(root))
    return entry


# ---------------------------------------------------------------------------
# 启停 / 卸载
# ---------------------------------------------------------------------------

def set_enabled(plugin_id: str, enabled: bool) -> dict:
    """启用/停用（不删文件）：停用即摘挂载，启用即重建挂载。

    Raises:
        PluginError: kind=not_installed。
    """
    entry = registry.get(plugin_id)
    if not entry:
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    updated = registry.patch(plugin_id, enabled=bool(enabled))
    mount.mount_all()
    append_log(plugin_id, "enable" if enabled else "disable")
    return {"id": plugin_id, "enabled": updated["enabled"]}


def uninstall(plugin_id: str, keep_data: bool = True) -> dict:
    """卸载：摘挂载、删版本目录与 .venv；保护内置/官方源不被删除，keep_data=True 时保留 `data/`。

    Raises:
        PluginError: kind=not_installed / conflict。
    """
    entry = registry.get(plugin_id)
    if _is_protected_builtin(plugin_id, entry):
        raise PluginError(
            f"插件 {plugin_id} 为内置/官方插件，禁止卸载删除（如需停用请在插件页关闭启用开关）",
            kind="conflict",
        )
    if not entry:
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    registry.remove(plugin_id)
    # 只删本程序的运行目录 data/plugins/<id>；开发者模式挂载的本地目录（dev_path）
    # 是用户自己的代码目录，任何情况下都不删。
    root = registry.plugin_root(plugin_id)
    preserved: Path | None = None
    if root.exists():
        data_dir = root / "data"
        if keep_data and data_dir.is_dir():
            preserved = root.with_name(f".keep-{plugin_id}-{uuid.uuid4().hex[:6]}")
            shutil.copytree(data_dir, preserved / "data")
        shutil.rmtree(root, ignore_errors=True)
    # 开发者模式挂载的插件：农场里的软链指向用户自己的目录，必须显式交给清理逻辑
    extra_roots = [entry["dev_path"]] if entry.get("dev_path") else []
    if preserved is not None:
        root.mkdir(parents=True, exist_ok=True)
        shutil.move(str(preserved / "data"), str(root / "data"))
        shutil.rmtree(preserved, ignore_errors=True)
    mount.mount_all(extra_roots=extra_roots)
    return {"id": plugin_id, "removed": True, "data_kept": bool(preserved)}


# ---------------------------------------------------------------------------
# 设置与密钥
# ---------------------------------------------------------------------------

def _settings_file(plugin_id: str) -> Path:
    """插件非机密设置文件路径。"""
    return registry.plugin_root(plugin_id) / "settings.json"


def get_settings(plugin_id: str) -> dict:
    """读插件设置（非机密，JSON 对象；文件缺失返回空对象）。"""
    if not registry.get(plugin_id):
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    path = _settings_file(plugin_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(plugin_id: str, updates: dict) -> dict:
    """覆盖写插件设置（非机密）；有 settings_schema 时按 schema 的属性与类型校验。

    Raises:
        PluginError: kind=settings（键不在 schema 声明内或类型不对）/ not_installed。
    """
    entry = registry.get(plugin_id)
    if not entry:
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    if not isinstance(updates, dict):
        raise PluginError("settings 必须是 JSON 对象", kind="settings")
    schema = _load_settings_schema(entry)
    if schema:
        _validate_settings(updates, schema)
    path = _settings_file(plugin_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(updates, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    append_log(plugin_id, "settings", f"keys={sorted(updates)}")
    return updates


def _load_settings_schema(entry: dict) -> dict:
    """读插件自带的 settings.schema.json（缺失或不可解析返回空字典，不做兜底猜类型）。"""
    rel = (entry.get("manifest") or {}).get("settings_schema")
    if not rel:
        return {}
    root = mount.entry_dir(entry)
    if root is None:
        return {}
    path = root / manifest_mod.component_dir(rel)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _validate_settings(updates: dict, schema: dict) -> None:
    """按 schema 的属性与类型校验设置（只覆盖类型与未知键两类硬错误）。"""
    props = schema.get("properties")
    if isinstance(props, dict) and props:
        unknown = sorted(set(updates) - set(props))
        if unknown:
            raise PluginError(
                "设置项未在插件 settings schema 中声明：" + "、".join(unknown),
                kind="settings",
            )
        type_map = {
            "string": str, "boolean": bool, "number": (int, float), "integer": int,
            "object": dict, "array": list,
        }
        for key, value in updates.items():
            expected = (props.get(key) or {}).get("type")
            py_type = type_map.get(str(expected)) if expected else None
            if py_type and not isinstance(value, py_type):
                raise PluginError(f"设置项 {key} 的类型应为 {expected}", kind="settings")


def configured_secret_names(plugin_id: str) -> list[str]:
    """该插件已配置的密钥短名清单（只返回有没有，绝不返回值）。"""
    entry = registry.get(plugin_id)
    if not entry:
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    values = qxc_credentials.read_credentials()
    return sorted(short for short, key in manifest_mod.secret_keys(entry.get("manifest") or {"id": plugin_id,
                                                                                            "permissions": {}}).items()
                  if values.get(key))


def set_secret_values(plugin_id: str, values: dict) -> dict:
    """写入插件声明的密钥（空串 = 删除），返回已配置的短名清单（不回显值）。

    Raises:
        PluginError: kind=secret_undeclared（键未在清单 permissions.secrets 声明）/
                     not_installed / settings（值不合法）。
    """
    entry = registry.get(plugin_id)
    if not entry:
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    declared = manifest_mod.secret_keys(entry.get("manifest") or {"id": plugin_id, "permissions": {}})
    if not isinstance(values, dict):
        raise PluginError("secrets 必须是 {短名: 值} 对象", kind="settings")
    updates: dict[str, str | None] = {}
    for short, value in values.items():
        name = str(short or "").strip()
        if name not in declared:
            raise PluginError(
                f"密钥 {name or '(空)'} 未在插件 permissions.secrets 中声明；"
                f"该插件声明的密钥只有：{'、'.join(sorted(declared)) or '（无）'}",
                kind="secret_undeclared",
            )
        if value is not None and not isinstance(value, str):
            raise PluginError(f"密钥 {name} 的值必须是字符串", kind="settings")
        updates[declared[name]] = (value or None)
    if not updates:
        raise PluginError("没有要写入的密钥（secrets 为空）", kind="settings")
    try:
        qxc_credentials.write_credentials(updates)
    except ValueError as e:
        raise PluginError(str(e), kind="settings") from e
    append_log(plugin_id, "secrets", f"updated={sorted(values)}")
    return {"id": plugin_id, "configured": configured_secret_names(plugin_id)}


# ---------------------------------------------------------------------------
# 列表与详情
# ---------------------------------------------------------------------------

def _permissions_summary(manifest: dict) -> dict:
    """权限摘要（给界面与 AI 看的一眼信息，不含任何值）。"""
    perms = manifest.get("permissions") or {}
    components = manifest.get("components") or {}
    return {
        "network_hosts": list(perms.get("network_hosts") or []),
        "filesystem": perms.get("filesystem"),
        "secrets": list(perms.get("secrets") or []),
        "notes": perms.get("notes") or "",
        "components": {key: (len(value) if isinstance(value, list) else 1)
                       for key, value in components.items()},
    }


def describe(entry: dict) -> dict:
    """登记项 → 接口返回的插件摘要（列表与详情共用）。

    除登记表字段外，另带两类「运行时才有」的信息：
    - `frontend_entry` / `slots`：L3 前端的入口 URL（`/plugins/<id>/ui/index.js`）与声明的插槽，
      界面据此 import 插件模块并把面板放进对应插槽；
    - `backend_status`（ok/disabled/failed，非 L3 后端插件为空串）/ `backend_error`：
      L3 后端加载结果，failed 时界面标红并展示中文原因（不影响 Studio 启动）。
    """
    from . import backend_host  # 延迟导入：backend_host 依赖本模块的 append_log，顶层互引会成环

    manifest = entry.get("manifest") or {}
    plugin_id = str(entry.get("id") or "")
    frontend = (manifest.get("components") or {}).get("frontend") or {}
    backend_status, backend_error = backend_host.status(plugin_id)
    return {
        "id": entry.get("id"),
        "name": entry.get("name") or manifest.get("name"),
        "description": entry.get("description") or manifest.get("description"),
        "version": entry.get("version"),
        "level": entry.get("level"),
        "level_name": manifest_mod.level_name(int(entry.get("level") or 1)),
        "enabled": bool(entry.get("enabled")),
        "source": entry.get("source"),
        "signed": bool(entry.get("signed")),
        "installed_at": entry.get("installed_at"),
        "updated_at": entry.get("updated_at"),
        "dev_path": entry.get("dev_path"),
        "conflicts": mount.skill_conflicts(str(entry.get("id"))) if entry.get("id") else [],
        "permissions": _permissions_summary(manifest),
        # L3：前端入口 URL 与插槽；L3 后端加载状态（非 L3 后端插件为空串）
        "slots": [str(s) for s in (frontend.get("slots") or [])],
        "frontend_entry": backend_host.frontend_entry_url(plugin_id, manifest) if frontend else None,
        "backend_status": backend_status,
        "backend_error": backend_error,
        "can_rollback": bool(plugin_id and entry.get("source") != "dev" and len(version_dirs(plugin_id)) > 1),
    }


def list_installed() -> list[dict]:
    """已装插件摘要列表（按 id 排序）。"""
    out = []
    for pid in sorted(registry.all_entries()):
        entry = registry.get(pid) or {}
        item = describe(entry)
        item["secrets_configured"] = configured_secret_names(pid)
        out.append(item)
    return out


def detail(plugin_id: str) -> dict:
    """插件详情：摘要 + 清单原文 + 可用版本 + 设置与密钥配置情况。

    Raises:
        PluginError: kind=not_installed。
    """
    from . import backend_host  # 与 describe() 同样延迟导入（避免与 backend_host 顶层互引成环）

    entry = registry.get(plugin_id)
    if not entry:
        raise PluginError(f"插件 {plugin_id} 未安装", kind="not_installed")
    out = describe(entry)
    out.update({
        "manifest": entry.get("manifest") or {},
        "versions": version_dirs(plugin_id) if entry.get("source") != "dev" else [],
        "settings": get_settings(plugin_id),
        "settings_schema": _load_settings_schema(entry),
        "secrets_configured": configured_secret_names(plugin_id),
        "log_file": str(log_path(plugin_id)),
        "content_dir": str(mount.entry_dir(entry) or ""),
        # L3 后端已注册的端点数（0 = 没有后端组件，或 register() 没返回路由）
        "backend_routes": backend_host.route_count(plugin_id),
    })
    return out
