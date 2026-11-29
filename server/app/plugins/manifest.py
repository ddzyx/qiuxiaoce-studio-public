"""插件清单 `qxc-plugin.json`（manifest v2）：解析、校验、等级推导、密钥键名映射。

所属：server/app/plugins。
职责：
- validate()：把清单校验并规范化成内部结构；不合规一律抛 PluginError / ManifestError（kind 表达原因），
  不做「缺字段就默认值」的兜底——清单错了就是包错了，静默兜底只会让用户装上一个永不生效的插件；
  默认拒绝外部插件使用 `builtin-*` / `official-*` 内置与官方保留 ID。
- level()：等级由组件推导（L2 = 有 mcp，L3 = 有 backend/frontend，其余 L1），
  等于「组件里的最高等级」，不信任清单自称的 level。
- secret_keys()：清单只写密钥短名（如 API_KEY），实际键名统一加前缀
  `QXC_PLUGIN_<ID大写下划线>_<短名>`，落 B 类凭据文件，只注入给声明它的插件。
- server_name()：L2 patch 的 serverName，dsh 要求 `[A-Za-z0-9_-]{1,32}`，插件 id 转下划线即可。

v1（skill/mcp/agent_pack/prompt_pack 的 store-manifest）已废弃，本模块不读取旧格式：
manifest_version 必须是 2，其余一律拒绝并说明怎么改。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..config import STUDIO_ROOT
from .errors import PluginError

MANIFEST_FILENAME = "qxc-plugin.json"
# 插件 id：小写 kebab（与引擎 skill 目录名同一套命名，避免装上永远不生效）
ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# 内置与官方保留标识：仅供随发行版分发的内置/官方插件自身使用，外部插件一律禁止冒用
RESERVED_ID_PREFIXES = ("builtin-", "official-")
RESERVED_IDS = frozenset({"builtin-demo", "builtin-qxc-cloud", "official-local-import"})
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
# 密钥短名（插件侧读的环境变量名）
SECRET_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# dsh mcp-client 的 serverName 约束
SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_LEVEL_NAMES = {1: "L1 资产", 2: "L2 MCP", 3: "L3 扩展"}
_LIST_COMPONENTS = ("skills", "agents", "prompts", "rules", "dicts", "report_prompts")
_KNOWN_COMPONENTS = _LIST_COMPONENTS + ("mcp", "backend", "frontend")
_DATASOURCE_SPEC = "qxc.datasource.v1"
_MCP_KINDS = ("tool", "datasource")


class ManifestError(PluginError):
    """清单结构或保留标识校验异常（继承 PluginError，路由层按 kind 映射稳定错误码）。"""

    def __init__(self, message: str, kind: str = "id"):
        super().__init__(message, kind=kind)


def is_reserved_id(plugin_id: Any) -> bool:
    """判断插件 id 是否命中内置或官方保留前缀与保留集合。"""
    clean = str(plugin_id or "").strip().lower()
    return bool(clean) and (clean in RESERVED_IDS or clean.startswith(RESERVED_ID_PREFIXES))


def current_studio_version() -> tuple[int, int, int]:
    """当前 Studio 版本号（VERSION 文件前三位数字）；读不到按 0.0.0 处理。"""
    try:
        text = (STUDIO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return (0, 0, 0)
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def current_studio_version_text() -> str:
    """当前 Studio 版本号文本（报错文案用）。"""
    return ".".join(str(x) for x in current_studio_version())


def _semver(value: Any, field: str) -> tuple[int, int, int]:
    """把 X.Y.Z 解析成三元组；格式不对抛 manifest 类错误。"""
    text = str(value or "").strip()
    if not VERSION_RE.match(text):
        raise PluginError(f"{field} 必须是 x.y.z 形式（当前：{text or '空'}）", kind="manifest")
    return tuple(int(x) for x in text.split("."))  # type: ignore[return-value]


def _need_str(value: Any, field: str, *, allow_empty: bool = False) -> str:
    """取必填字符串字段；缺失或为空抛 manifest 类错误。"""
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise PluginError(f"清单缺字段或类型不对：{field}", kind="manifest")
    return value.strip()


def _rel_path(value: Any, field: str) -> str:
    """校验一个包内相对路径：不得绝对、不得含 ..、不得用反斜杠。"""
    text = _need_str(value, field)
    norm = text.replace("\\", "/").strip("/")
    if text.startswith("/") or "\\" in text or ".." in norm.split("/") or not norm:
        raise PluginError(f"{field} 必须是包内相对路径（不得含 .. 或绝对路径）：{text}", kind="manifest")
    return norm


def validate(manifest: Any, *, allow_reserved_id: bool = False) -> dict:
    """校验并规范化清单。

    Args:
        manifest: 已解析的 JSON 对象。
        allow_reserved_id: 是否允许内置/官方保留 id（仅随发行版分发的内置扫描入口传 True）。
    Returns:
        规范化后的清单字典（组件路径已统一成 POSIX 相对路径）。
    Raises:
        ManifestError / PluginError: kind=manifest / id / skill_name / studio / license / secret_name。
    """
    if not isinstance(manifest, dict):
        raise PluginError(f"{MANIFEST_FILENAME} 不是 JSON 对象", kind="manifest")
    try:
        version_field = int(manifest.get("manifest_version") or 0)
    except (TypeError, ValueError) as e:
        raise PluginError("manifest_version 必须是整数 2", kind="manifest") from e
    if version_field != 2:
        raise PluginError(
            f"manifest_version 必须为 2（当前 {version_field or '空'}）；"
            "旧的 store-manifest v1（skill/mcp/agent_pack/prompt_pack）已废弃，需按 qxc-plugin.v2 重新打包",
            kind="manifest",
        )

    plugin_id = str(manifest.get("id") or "").strip()
    if not (2 <= len(plugin_id) <= 64) or not ID_RE.match(plugin_id):
        raise PluginError(
            f"插件 id 不合法：{plugin_id or '空'}（2-64 位小写字母数字，单个连字符分隔）",
            kind="id",
        )
    if not allow_reserved_id and is_reserved_id(plugin_id):
        raise ManifestError(
            f"插件 id {plugin_id!r} 为内置/官方保留标识（builtin-* / official-*），不可用于外部插件",
            kind="id",
        )
    version = _need_str(manifest.get("version"), "version")
    _semver(version, "version")

    out: dict[str, Any] = {
        "manifest_version": 2,
        "id": plugin_id,
        "version": version,
        "name": _need_str(manifest.get("name"), "name"),
        "description": _need_str(manifest.get("description"), "description"),
    }

    author = manifest.get("author") or {}
    if not isinstance(author, dict):
        raise PluginError("author 必须是对象（{name, account_id}）", kind="manifest")
    out["author"] = {
        "name": _need_str(author.get("name"), "author.name"),
        "account_id": author.get("account_id") or None,
    }

    license_ = manifest.get("license") or {}
    if not isinstance(license_, dict):
        raise PluginError("license 必须是对象（{type, spdx, price}）", kind="manifest")
    ltype = str(license_.get("type") or "").strip()
    if ltype not in ("free", "paid"):
        raise PluginError(f"license.type 只能是 free / paid（当前：{ltype or '空'}）", kind="license")
    out["license"] = {
        "type": ltype,
        "spdx": str(license_.get("spdx") or "").strip() or None,
        "price": license_.get("price"),
    }

    studio = manifest.get("studio") or {}
    if not isinstance(studio, dict):
        raise PluginError("studio 必须是对象（{min, max}）", kind="manifest")
    cur = current_studio_version()
    studio_min = studio.get("min")
    studio_max = studio.get("max")
    if studio_min is not None:
        if _semver(studio_min, "studio.min") > cur:
            raise PluginError(
                f"该插件要求 Studio ≥ {studio_min}，当前为 {current_studio_version_text()}",
                kind="studio",
            )
    if studio_max is not None and _semver(studio_max, "studio.max") < cur:
        raise PluginError(
            f"该插件只支持 Studio ≤ {studio_max}，当前为 {current_studio_version_text()}",
            kind="studio",
        )
    out["studio"] = {"min": str(studio_min or "") or None, "max": str(studio_max or "") or None}

    raw_components = manifest.get("components") or {}
    if not isinstance(raw_components, dict):
        raise PluginError("components 必须是对象", kind="manifest")
    unknown = sorted(set(raw_components) - set(_KNOWN_COMPONENTS))
    if unknown:
        raise PluginError(f"components 含未知组件：{'、'.join(unknown)}", kind="manifest")
    components: dict[str, Any] = {}
    for key in _LIST_COMPONENTS:
        items = raw_components.get(key) or []
        if not isinstance(items, list):
            raise PluginError(f"components.{key} 必须是数组", kind="manifest")
        paths = [_rel_path(item, f"components.{key}[]") for item in items]
        if key == "report_prompts":
            for p in paths:
                suffix = Path(p).suffix.lower()
                if suffix and suffix not in (".md", ".markdown"):
                    raise PluginError(
                        f"components.report_prompts[] 只允许目录或 .md 文件：{p}",
                        kind="manifest",
                    )
        if paths:
            components[key] = paths

    mcp = raw_components.get("mcp")
    if mcp is not None:
        if not isinstance(mcp, dict):
            raise PluginError("components.mcp 必须是对象", kind="manifest")
        kind = str(mcp.get("kind") or "").strip()
        if kind not in _MCP_KINDS:
            raise PluginError(f"components.mcp.kind 只能是 tool / datasource（当前：{kind or '空'}）", kind="manifest")
        runtime = str(mcp.get("runtime") or "python").strip()
        if runtime != "python":
            raise PluginError(f"components.mcp.runtime 目前只支持 python（当前：{runtime}）", kind="manifest")
        spec = mcp.get("datasource_spec")
        if kind == "datasource" and str(spec or "").strip() != _DATASOURCE_SPEC:
            raise PluginError(
                f"数据源插件必须在 components.mcp.datasource_spec 声明 {_DATASOURCE_SPEC}",
                kind="manifest",
            )
        if kind == "tool" and spec:
            raise PluginError("工具插件（kind=tool）不应声明 datasource_spec", kind="manifest")
        components["mcp"] = {
            "kind": kind,
            "runtime": runtime,
            "entry": _rel_path(mcp.get("entry"), "components.mcp.entry"),
            "requirements": _rel_path(mcp["requirements"], "components.mcp.requirements")
            if mcp.get("requirements") else None,
            "datasource_spec": str(spec).strip() if spec else None,
        }

    backend = raw_components.get("backend")
    if backend is not None:
        if not isinstance(backend, dict):
            raise PluginError("components.backend 必须是对象", kind="manifest")
        components["backend"] = {
            "entry": _rel_path(backend.get("entry"), "components.backend.entry"),
            "register": _need_str(backend.get("register") or "register", "components.backend.register"),
        }

    frontend = raw_components.get("frontend")
    if frontend is not None:
        if not isinstance(frontend, dict):
            raise PluginError("components.frontend 必须是对象", kind="manifest")
        slots = frontend.get("slots") or []
        if not isinstance(slots, list) or not all(isinstance(s, str) and s.strip() for s in slots):
            raise PluginError("components.frontend.slots 必须是非空字符串数组", kind="manifest")
        raw_entry = _rel_path(frontend.get("entry"), "components.frontend.entry")
        # 剔除 ./ 等冗余段后规范化，强制要求入口位于独立子目录（如 frontend/dist/index.js），
        # 防止 ui_root() 退化为插件根目录从而暴露 qxc-plugin.json 或 backend.py。
        entry_parts = [p for p in raw_entry.split("/") if p not in ("", ".")]
        fe_entry = "/".join(entry_parts)
        if "/" not in fe_entry:
            raise PluginError(
                f"components.frontend.entry 必须位于独立子目录（如 frontend/dist/index.js），"
                f"不得直接放在插件根目录：{raw_entry}",
                kind="manifest",
            )
        components["frontend"] = {
            "entry": fe_entry,
            "slots": [s.strip() for s in slots],
        }

    if not components:
        raise PluginError("清单没有声明任何组件（skills/agents/prompts/rules/dicts/report_prompts/mcp/backend/frontend）", kind="manifest")
    out["components"] = components

    schema = manifest.get("settings_schema")
    out["settings_schema"] = _rel_path(schema, "settings_schema") if schema else None

    permissions = manifest.get("permissions") or {}
    if not isinstance(permissions, dict):
        raise PluginError("permissions 必须是对象", kind="manifest")
    hosts = permissions.get("network_hosts") or []
    if not isinstance(hosts, list) or not all(isinstance(h, str) and h.strip() for h in hosts):
        raise PluginError("permissions.network_hosts 必须是字符串数组（无网络访问时留空数组）", kind="manifest")
    filesystem = permissions.get("filesystem")
    if filesystem not in (None, "", "plugin_dir"):
        raise PluginError("permissions.filesystem 目前只支持 plugin_dir（插件私有目录）", kind="manifest")
    secrets_ = permissions.get("secrets") or []
    if not isinstance(secrets_, list):
        raise PluginError("permissions.secrets 必须是字符串数组（写密钥短名，如 API_KEY）", kind="manifest")
    clean_secrets: list[str] = []
    for item in secrets_:
        short = str(item or "").strip()
        if not SECRET_NAME_RE.match(short):
            raise PluginError(
                f"permissions.secrets 只能是密钥短名（大写字母数字下划线，如 API_KEY）：{short or '空'}",
                kind="secret_name",
            )
        if short in clean_secrets:
            raise PluginError(f"permissions.secrets 里 {short} 重复声明", kind="secret_name")
        clean_secrets.append(short)
    out["permissions"] = {
        "network_hosts": [h.strip().lower() for h in hosts],
        "filesystem": filesystem or None,
        "secrets": clean_secrets,
        "notes": str(permissions.get("notes") or "").strip(),
    }
    return out


def parse(text: str, *, allow_reserved_id: bool = False) -> dict:
    """解析并校验清单文本（allow_reserved_id 仅内置插件扫描入口置 True）。"""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise PluginError(f"{MANIFEST_FILENAME} 不是合法 JSON：第 {e.lineno} 行 {e.msg}", kind="manifest") from e
    return validate(raw, allow_reserved_id=allow_reserved_id)


def level(manifest: dict) -> int:
    """按组件推导插件等级（1/2/3），取组件最高等级。"""
    components = manifest.get("components") or {}
    if components.get("backend") or components.get("frontend"):
        return 3
    if components.get("mcp"):
        return 2
    return 1


def level_name(value: int) -> str:
    """等级的中文名（界面与报错文案用）。"""
    return _LEVEL_NAMES.get(int(value), f"未知等级 {value}")


def secret_key(plugin_id: str, short: str) -> str:
    """密钥短名 → 实际环境变量键名（B 类凭据文件里的键）。"""
    return f"QXC_PLUGIN_{plugin_id.upper().replace('-', '_')}_{short}"


def secret_keys(manifest: dict) -> dict[str, str]:
    """清单声明的全部密钥：{短名: 实际键名}。"""
    out: dict[str, str] = {}
    for short in (manifest.get("permissions") or {}).get("secrets") or []:
        out[short] = secret_key(manifest["id"], short)
    return out


def server_name(plugin_id: str) -> str:
    """L2 patch 的 serverName：插件 id 转下划线，压到 32 字符以内且保持唯一。

    dsh 要求 `[A-Za-z0-9_-]{1,32}`；id 最长 64，超长时保留前 24 位再拼 id 摘要前 7 位，
    保证「不同 id 不会映射成同一个 serverName」（否则两个插件的工具会互相覆盖命名空间）。
    """
    base = plugin_id.replace("-", "_")
    if len(base) <= 32:
        name = base
    else:
        import hashlib

        name = f"{base[:24]}_{hashlib.sha256(plugin_id.encode('utf-8')).hexdigest()[:7]}"
    name = re.sub(r"[^A-Za-z0-9_-]", "_", name)[:32]
    if not SERVER_NAME_RE.match(name):
        raise PluginError(f"插件 id 无法转成合法的 MCP serverName：{plugin_id}", kind="id")
    return name


def component_paths(manifest: dict) -> list[tuple[str, str]]:
    """清单声明的全部组件文件路径：[(组件名, 相对路径)]，供解包后存在性校验。"""
    out: list[tuple[str, str]] = []
    components = manifest.get("components") or {}
    for key in _LIST_COMPONENTS:
        for path in components.get(key) or []:
            out.append((key, path))
    for key in ("mcp", "backend", "frontend"):
        item = components.get(key)
        if not item:
            continue
        out.append((key, item["entry"]))
        if item.get("requirements"):
            out.append((key, item["requirements"]))
    if manifest.get("settings_schema"):
        out.append(("settings_schema", manifest["settings_schema"]))
    return out


def component_dir(path: str) -> Path:
    """组件相对路径 → Path（不做存在性判断）。"""
    return Path(*path.split("/"))
