"""AI 管家受控源码快照与回滚服务（纯文件级基线 + 增量精准恢复，不依赖 Git）。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 在 AI 管家动手修改代码或配置前，对受控源码白名单树建立轻量化快照
   （`DATA_DIR/ops-backups/<snapshot_id>/`）；
2. 绝对安全边界：永不备份、读取或覆盖 `.env*`、`data/`、`.venv/`、`node_modules/`、`web/dist/`；
3. 支持一键精准回滚：恢复被修改/删除的源码文件，并删除快照后新增的源码文件；
4. 同时兼容独立零依赖 `rescue_guard.py` 直接读取 `DATA_DIR/ops-backups/` 执行紧急回滚。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import config as app_config

# 受控源码目录与单文件白名单（仅追踪文本代码与内置资产，绝不触碰凭据与数据目录）
TRACKED_SUBDIRS = (
    "server/app",
    "web/src",
    "engine-assets/support-kb",
    "engine-assets/patches",
    "engine-assets/rules",
    "ai-docs",
)
TRACKED_FILES = (
    "server/entry.py",
    "server/singleton.py",
    "server/requirements.txt",
    "AGENTS.md",
)
SKIP_DIR_NAMES = {"__pycache__", ".pytest_cache", "node_modules", ".venv", ".git", "dist"}
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_KEEP_SNAPSHOTS = 20


def snapshots_root() -> Path:
    """快照存放根目录（DATA_DIR/ops-backups）。"""
    return Path(app_config.DATA_DIR) / "ops-backups"


def _is_secret_path(rel_posix: str) -> bool:
    """硬拦截凭据及敏感文件，绝不允许进入快照或被回滚覆盖。"""
    low = rel_posix.lower()
    name = low.rsplit("/", 1)[-1]
    if name.startswith(".env") and name != ".env.example":
        return True
    if "credentials" in low and low.endswith(".env"):
        return True
    return False


def _iter_tracked_files(studio_root: Path) -> list[tuple[str, Path]]:
    """枚举受控源码白名单内的所有文件（返回 (相对 POSIX 路径, 绝对 Path)）。"""
    found: dict[str, Path] = {}
    for rel_file in TRACKED_FILES:
        if _is_secret_path(rel_file):
            continue
        p = (studio_root / rel_file).resolve()
        if p.is_file() and p.stat().st_size <= MAX_FILE_BYTES:
            found[rel_file] = p

    for sub in TRACKED_SUBDIRS:
        base = studio_root / sub
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIR_NAMES]
            for fn in sorted(files):
                if fn.endswith((".pyc", ".pyo", ".db", ".sqlite", ".sqlite3")):
                    continue
                fp = Path(root) / fn
                if not fp.is_file() or fp.is_symlink():
                    continue
                try:
                    if fp.stat().st_size > MAX_FILE_BYTES:
                        continue
                    rel = fp.resolve().relative_to(studio_root.resolve()).as_posix()
                except Exception:  # noqa: BLE001
                    continue
                if _is_secret_path(rel):
                    continue
                found[rel] = fp
    return sorted(found.items(), key=lambda kv: kv[0])


def _sha256_file(path: Path) -> str:
    """计算单个文件的 SHA-256 十六进制摘要。"""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_snapshot(reason: str = "AI 管家修改前自动备份", mode: str = "auto_fix", session_id: str = "") -> dict[str, Any]:
    """创建受控源码目录快照，并自动清理超出保留上限的旧快照。"""
    studio_root = Path(app_config.STUDIO_ROOT).resolve()
    root = snapshots_root()
    root.mkdir(parents=True, exist_ok=True)

    now = time.time()
    stamp = datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
    snap_id = f"snap-{stamp}-{int((now % 1) * 1000):03d}"
    snap_dir = root / snap_id
    while snap_dir.exists():
        snap_id = f"{snap_id}-1"
        snap_dir = root / snap_id
    files_dir = snap_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    hashes: dict[str, str] = {}
    tracked = _iter_tracked_files(studio_root)
    for rel, src in tracked:
        hashes[rel] = _sha256_file(src)
        dst = files_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    manifest = {
        "id": snap_id,
        "created_at": int(now),
        "reason": str(reason or "自动快照").strip()[:160],
        "mode": str(mode or "auto_fix"),
        "session_id": str(session_id or ""),
        "studio_root": str(studio_root),
        "file_count": len(hashes),
        "hashes": hashes,
    }
    (snap_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    prune_old_snapshots(MAX_KEEP_SNAPSHOTS)
    return {k: v for k, v in manifest.items() if k != "hashes"}


def list_snapshots(limit: int = 20) -> list[dict[str, Any]]:
    """列出可用快照（最新在前，不返回冗余哈希明细）。"""
    root = snapshots_root()
    if not root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for d in sorted(root.iterdir(), key=lambda p: p.name, reverse=True):
        if not d.is_dir():
            continue
        mf = d / "manifest.json"
        if not mf.is_file():
            continue
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict) or not data.get("id"):
            continue
        rows.append({
            "id": data["id"],
            "created_at": int(data.get("created_at") or 0),
            "reason": str(data.get("reason") or ""),
            "mode": str(data.get("mode") or "auto_fix"),
            "session_id": str(data.get("session_id") or ""),
            "file_count": int(data.get("file_count") or 0),
        })
        if len(rows) >= limit:
            break
    return rows


def prune_old_snapshots(keep: int = MAX_KEEP_SNAPSHOTS) -> int:
    """清理过旧的快照目录，只保留最近 keep 份。"""
    root = snapshots_root()
    if not root.is_dir():
        return 0
    dirs = [d for d in sorted(root.iterdir(), key=lambda p: p.name, reverse=True) if d.is_dir() and (d / "manifest.json").is_file()]
    removed = 0
    for old in dirs[max(1, keep):]:
        try:
            shutil.rmtree(old)
            removed += 1
        except OSError:
            pass
    return removed


def rollback_snapshot(snapshot_id: str) -> dict[str, Any]:
    """将受控源码树精准回滚到指定快照（自动先做一次回滚前保护快照）。"""
    sid = str(snapshot_id or "").strip()
    if not sid or "/" in sid or "\\" in sid or ".." in sid:
        raise ValueError("快照 ID 不合法")
    snap_dir = (snapshots_root() / sid).resolve()
    mf = snap_dir / "manifest.json"
    if not mf.is_file():
        raise FileNotFoundError(f"快照不存在：{sid}")

    manifest = json.loads(mf.read_text(encoding="utf-8"))
    expected_hashes: dict[str, str] = manifest.get("hashes") or {}
    files_dir = snap_dir / "files"
    studio_root = Path(app_config.STUDIO_ROOT).resolve()

    # 先保底创建回滚前状态，防止用户点错后悔
    pre_rollback = create_snapshot(reason=f"回滚到 {sid} 前自动保存现场", mode="pre_rollback")

    restored = 0
    deleted = 0
    # 1. 恢复被修改或误删的文件
    for rel, old_hash in expected_hashes.items():
        if _is_secret_path(rel):
            continue
        backup_file = (files_dir / rel).resolve()
        target_file = (studio_root / rel).resolve()
        try:
            target_file.relative_to(studio_root)
        except ValueError:
            continue
        if not backup_file.is_file():
            continue
        need_copy = not target_file.is_file() or _sha256_file(target_file) != old_hash
        if need_copy:
            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_file, target_file)
            restored += 1

    # 2. 移除快照之后新增的受控文件
    for rel, live_path in _iter_tracked_files(studio_root):
        if rel not in expected_hashes and not _is_secret_path(rel):
            try:
                live_path.unlink()
                deleted += 1
            except OSError:
                pass

    return {
        "ok": True,
        "snapshot_id": sid,
        "restored_files": restored,
        "deleted_files": deleted,
        "pre_rollback_snapshot_id": pre_rollback["id"],
    }
