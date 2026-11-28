"""插件安装登记表 `data/plugins/registry.json` 的读写（进程内锁 + 原子替换）。

所属：server/app/plugins。

为什么单独一层：安装、更新、回滚、启停、卸载都是「读登记表 → 改 → 写回」的复合操作，
Web 层在多个线程里并发调用；无锁时两次并发安装会互相覆盖（旧能力商店已复现：
两个都返回成功，登记表只剩一个）。写入一律「临时文件 + os.replace」，避免半截 JSON。

登记项字段（都写进 registry.json，不含任何密钥值）：
    id / name / version / level / enabled / source(builtin|official|store|local|dev)
    installed_at / updated_at / sha256 / signed / dev_path(仅开发者模式挂载) / manifest(规范化清单)
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from ..config import PLUGINS_DIR as _CONFIG_PLUGINS_DIR

# 安装根与登记文件：测试经 _iso 直接改这两个模块级变量即可完成隔离。
PLUGINS_DIR: Path = _CONFIG_PLUGINS_DIR
REGISTRY_FILE: Path = _CONFIG_PLUGINS_DIR / "registry.json"

_LOCK = threading.RLock()


def plugins_dir() -> Path:
    """当前生效的插件安装根（每次读模块级变量，测试隔离后立即生效）。"""
    return Path(PLUGINS_DIR)


def registry_file() -> Path:
    """当前生效的登记文件路径。"""
    return Path(REGISTRY_FILE)


def plugin_root(plugin_id: str) -> Path:
    """单个插件的运行目录 `<安装根>/<id>`（数据、设置、日志、版本目录都在其下）。"""
    return plugins_dir() / plugin_id


def load() -> dict:
    """读登记表；文件缺失或损坏返回空表（新装机的正常状态）。"""
    path = registry_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"plugins": {}}
    if not isinstance(data, dict) or not isinstance(data.get("plugins"), dict):
        return {"plugins": {}}
    return data


def save(data: dict) -> None:
    """原子写登记表（tmp + os.replace）。"""
    path = registry_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def all_entries() -> dict[str, dict]:
    """全部登记项 {id: entry}（副本，调用方随便改）。"""
    with _LOCK:
        return json.loads(json.dumps(load()["plugins"], ensure_ascii=False))


def get(plugin_id: str) -> dict | None:
    """单个登记项；未安装返回 None。"""
    entry = load()["plugins"].get(plugin_id)
    return json.loads(json.dumps(entry, ensure_ascii=False)) if entry else None


def upsert(plugin_id: str, entry: dict) -> dict:
    """写入（或整体替换）一个登记项，返回落库后的副本。"""
    with _LOCK:
        data = load()
        entry = dict(entry)
        entry["id"] = plugin_id
        entry.setdefault("installed_at", int(time.time()))
        entry["updated_at"] = int(time.time())
        data["plugins"][plugin_id] = entry
        save(data)
        return json.loads(json.dumps(entry, ensure_ascii=False))


def patch(plugin_id: str, **fields) -> dict:
    """局部更新一个登记项；未安装抛 KeyError。"""
    with _LOCK:
        data = load()
        entry = data["plugins"].get(plugin_id)
        if entry is None:
            raise KeyError(plugin_id)
        entry.update(fields)
        entry["updated_at"] = int(time.time())
        save(data)
        return json.loads(json.dumps(entry, ensure_ascii=False))


def get_meta(key: str, default: Any = None) -> Any:
    """读登记表的顶层元数据（plugins 之外的键，如内置插件卸载标记）。

    Args:
        key: 元数据键名（如 builtins_uninstalled）。
        default: 键不存在时返回的默认值。
    """
    with _LOCK:
        return load().get(key, default)


def set_meta(key: str, value: Any) -> None:
    """写登记表的顶层元数据（与 plugins 同级，不影响插件条目）。"""
    with _LOCK:
        data = load()
        data[key] = value
        save(data)


def remove(plugin_id: str) -> dict | None:
    """删除一个登记项，返回被删掉的副本（未装返回 None）。"""
    with _LOCK:
        data = load()
        entry = data["plugins"].pop(plugin_id, None)
        if entry is not None:
            save(data)
        return json.loads(json.dumps(entry, ensure_ascii=False)) if entry else None
