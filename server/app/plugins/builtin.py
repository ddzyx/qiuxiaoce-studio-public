"""内置插件登记：把随发行版分发的插件（engine-assets/plugins/）登记进安装登记表。

所属：server/app/plugins。
职责：
- `discover()`：扫描 `engine-assets/plugins/<id>/qxc-plugin.json`，按目录前缀判断来来源
  （`builtin-*` → source=builtin 内置；`official-*` → source=official 官方预装）；
- `sync_builtins()`：把发现的内置/官方插件**登记**进 `data/plugins/registry.json`（幂等）：
  首次启动补齐、版本变化时更新清单；用户已在「插件」页卸载过的（记在
  registry.json 的 `builtins_uninstalled`）不再复活；
- `content_dir(plugin_id)`：内置插件的实际内容目录（Studio 侧读插件资源用，如导入模板/表结构）；
- `mark_uninstalled()/restore()`：卸载与恢复（「插件」页与本地导入页用）。

为什么要有这一层：内置插件与商店插件在功能上同构（同样有清单、等级、启停、日志），
区别只是"内容随包分发、不进 data/plugins 的 versions 目录"。统一登记后，
插件页、门面路由与设置页都用同一份登记表判断"这个源装了没、启用了没"。

约定（最小改动）：installer / mount 的行为完全不变；本模块只新增「登记」入口，
卸载内置插件仍走 installer.uninstall()，只是额外记一条 `builtins_uninstalled`，
避免下次启动被 sync_builtins 又装回来。
"""
from __future__ import annotations

from pathlib import Path

from . import manifest as manifest_mod
from . import registry
from .errors import PluginError


# 目录前缀 → 登记来源（source）：内置 / 官方预装
SOURCE_PREFIX = (("builtin-", "builtin"), ("official-", "official"))
# registry.json 里记录「用户已卸载的内置插件」的键（避免卸载后又被装回来）
UNINSTALLED_KEY = "builtins_uninstalled"


def plugins_root() -> Path:
    """内置插件根（engine-assets 运行时只读，任何代码不得往里写）。

    每次读 app.config.ASSETS_DIR：测试经 tests/_iso.py 重定向资产目录后立即生效。
    """
    from ..config import ASSETS_DIR

    return Path(ASSETS_DIR) / "plugins"


def _source_of(plugin_dir_name: str) -> str:
    """按目录名前缀判断内置插件的登记来源。"""
    for prefix, source in SOURCE_PREFIX:
        if plugin_dir_name.startswith(prefix):
            return source
    return "builtin"


def discover() -> list[dict]:
    """扫描内置插件目录，返回 [{id, dir, manifest, source}]（清单不合规或越界目录跳过）。"""
    out: list[dict] = []
    root = plugins_root()
    if not root.is_dir():
        return out
    try:
        root_resolved = root.resolve()
    except OSError:
        return out
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        try:
            if not child.resolve().is_relative_to(root_resolved):
                continue
        except OSError:
            continue
        manifest_file = child / manifest_mod.MANIFEST_FILENAME
        if not manifest_file.is_file():
            continue
        try:
            manifest = manifest_mod.parse(
                manifest_file.read_text(encoding="utf-8"),
                allow_reserved_id=True,
            )
        except (OSError, PluginError):
            continue
        if manifest["id"] != child.name:
            continue
        out.append({"id": manifest["id"], "dir": child, "manifest": manifest,
                    "source": _source_of(child.name)})
    return out


def uninstalled_ids() -> list[str]:
    """用户已卸载的内置插件 id（registry.json 的 builtins_uninstalled）。"""
    value = registry.get_meta(UNINSTALLED_KEY) or []
    return [str(x) for x in value if str(x or "").strip()] if isinstance(value, list) else []


def mark_uninstalled(plugin_id: str) -> None:
    """记下「用户卸载了哪个内置插件」，下次启动不再自动登记。"""
    ids = sorted({*uninstalled_ids(), plugin_id})
    registry.set_meta(UNINSTALLED_KEY, ids)


def restore(plugin_id: str) -> None:
    """清除卸载标记（重新启用/重装内置插件时调用）。"""
    registry.set_meta(UNINSTALLED_KEY, [x for x in uninstalled_ids() if x != plugin_id])


def local_import_db() -> Path:
    """本地导入插件的私有数据库路径：`<数据根>/plugins/official-local-import/data/data.db`。

    导入服务写它、本地导入数据源插件只读它——两边必须是同一个路径，
    否则「导入成功但查不到」（历史上路径漂移过一次，故集中在这里）。
    """
    return registry.plugin_root("official-local-import") / "data" / "data.db"


def content_dir(plugin_id: str) -> Path | None:
    """内置插件的实际内容目录；不是内置插件或目录不存在时返回 None。"""
    for item in discover():
        if item["id"] == plugin_id:
            return Path(item["dir"])
    return None


def datasource_plugins() -> list[dict]:
    """全部可当数据源的插件（内置 + 官方 + 已安装的第三方），按 id 排序。

    Returns:
        [{id, name, source, level, enabled, manifest, dir}]；`dir` 为 None 表示内容目录缺失。
    """
    from . import mount

    items: dict[str, dict] = {}
    for item in discover():
        if item["id"] in uninstalled_ids():
            continue
        entry = registry.get(item["id"]) or {}
        items[item["id"]] = {
            "id": item["id"], "name": item["manifest"].get("name") or item["id"],
            "source": entry.get("source") or item["source"],
            "level": entry.get("level") or manifest_mod.level(item["manifest"]),
            "enabled": bool(entry.get("enabled", True)),
            "manifest": item["manifest"], "dir": item["dir"],
            "installed": bool(entry),
        }
    for pid, entry in registry.all_entries().items():
        if pid in items:
            continue
        items[pid] = {
            "id": pid, "name": entry.get("name") or pid, "source": entry.get("source"),
            "level": entry.get("level"), "enabled": bool(entry.get("enabled")),
            "manifest": entry.get("manifest") or {}, "dir": mount.entry_dir(entry),
            "installed": True,
        }
    out = []
    for pid in sorted(items):
        spec = ((items[pid]["manifest"] or {}).get("components") or {}).get("mcp") or {}
        if str(spec.get("kind") or "") != "datasource":
            continue
        out.append(items[pid])
    return out


def sync_builtins() -> dict:
    """把内置/官方插件登记进登记表（幂等；用户卸载过的不复活）。

    Returns:
        {"registered": [id...], "updated": [id...], "skipped": [id...]}
    """
    result: dict[str, list[str]] = {"registered": [], "updated": [], "skipped": []}
    gone = set(uninstalled_ids())
    for item in discover():
        pid = item["id"]
        if pid in gone:
            result["skipped"].append(pid)
            continue
        entry = registry.get(pid)
        level = manifest_mod.level(item["manifest"])
        if entry is None:
            registry.upsert(pid, {
                "id": pid,
                "name": item["manifest"].get("name") or pid,
                "description": item["manifest"].get("description") or "",
                "version": item["manifest"].get("version"),
                "level": level,
                "enabled": True,
                "source": item["source"],
                "sha256": "",
                "signed": True,          # 随发行版分发，等价于已签名（不来自网络）
                "dev_path": None,
                "history": [],
                "manifest": item["manifest"],
                "builtin_dir": str(item["dir"]),
            })
            result["registered"].append(pid)
        elif (entry.get("version") != item["manifest"].get("version")
              or entry.get("builtin_dir") != str(item["dir"])):
            registry.patch(pid, version=item["manifest"].get("version"),
                           manifest=item["manifest"], level=level,
                           name=item["manifest"].get("name") or pid,
                           builtin_dir=str(item["dir"]))
            result["updated"].append(pid)
    return result
