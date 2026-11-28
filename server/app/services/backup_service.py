"""离线备份与原子恢复服务（免登录 .qxcbackup）。

所属：球小策 Studio 后端（app/services）。
职责：
- 导出免登录 .qxcbackup（ZIP 归档），覆盖领域库、判断库、账本库、本地导入库、记忆、材料、
  用户自建资产与非机密插件/工作台配置；
- 强制复用 credential_guard 扫描全部文本与库表载荷，绝不带入 .env / credentials.env /
  auth / dsh_home 或任何高置信凭据；
- inspect_backup 只读校验（ZIP 炸弹、zip-slip、符号链接、manifest sha256、凭据拦截）与预览；
- restore_backup 先暂存再做 SQLite PRAGMA integrity_check 与回滚快照，最后原子 os.replace 落位；
- 提供通用暂存/journal 原子替换原语供云同步 sync_service 复用，避免两套实现漂移。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from .. import config as cfg
from .credential_guard import assert_safe_payload

logger = logging.getLogger(__name__)

BACKUP_FORMAT = "qxcbackup"
BACKUP_VERSION = 1

MAX_BACKUP_ZIP_BYTES = 100 * 1024 * 1024       # 上传 .qxcbackup 压缩包上限 100MB
MAX_BACKUP_UNCOMPRESSED_BYTES = 256 * 1024 * 1024  # 解压后总上限 256MB（防 ZIP 炸弹）
MAX_BACKUP_ENTRIES = 5000

_FORBIDDEN_NAME_RE = re.compile(r"(?:^|/)(?:\.env(?:\.[^/]*)?|credentials\.env|auth|dsh_home|backups|logs|\.venv)(?:/|$)", re.IGNORECASE)
_SECRET_KEY_RE = re.compile(r"(secret|token|passw|passwd|credential|api_?key|apikey|private)", re.IGNORECASE)
_TEXT_EXTS = frozenset({".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".toml", ".ini"})


class BackupError(Exception):
    """离线备份业务错误（路由层据此映射错误码）。

    Attributes:
        kind: invalid / unsafe / too_large / secret / restore_failed。
    """

    def __init__(self, message: str, kind: str = "invalid"):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# 路径解析（动态读取 cfg.DATA_DIR / QXC_DATA_DIR，保证测试隔离即时生效）
# ---------------------------------------------------------------------------

def data_dir() -> Path:
    """当前数据根目录。"""
    return Path(cfg.DATA_DIR)


def backups_dir() -> Path:
    """本地滚动备份落点（data/backups）。"""
    return data_dir() / "backups"


def judgments_db_path() -> Path:
    """判断库路径（与 judgments/store.py 同口径）。"""
    override = (os.environ.get("QXC_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser() / "judgments" / "judgments.db"
    candidate = data_dir() / "judgments" / "judgments.db"
    if candidate.exists():
        return candidate
    return Path(cfg.STUDIO_ROOT) / "judgments" / "judgments.db"


def ledger_db_path() -> Path:
    """用量账本库路径（与 chat_direct_service / ledger 同口径）。"""
    override = (os.environ.get("QXC_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser() / "ledger" / "usage_ledger.db"
    candidate = data_dir() / "ledger" / "usage_ledger.db"
    if candidate.exists():
        return candidate
    return Path(cfg.STUDIO_ROOT) / "ledger" / "usage_ledger.db"


def _local_import_db_path() -> Path:
    """官方本地导入数据源插件库路径。"""
    return data_dir() / "plugins" / "official-local-import" / "data" / "data.db"


def _strip_secret_keys(obj):
    """递归剥离配置字典中的疑似密钥键（只用于非机密配置文件兜底净化）。"""
    if isinstance(obj, dict):
        return {
            k: _strip_secret_keys(v)
            for k, v in obj.items()
            if not _SECRET_KEY_RE.search(str(k))
        }
    if isinstance(obj, list):
        return [_strip_secret_keys(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# 通用原子暂存与 journal 原语（backup_service 与 sync_service 共用）
# ---------------------------------------------------------------------------

def remove_tree(path: Path) -> None:
    """删除目录树或单文件（失败只记日志，不阻塞主流程）。"""
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink()
    except OSError:
        logger.warning("暂存目录清理失败：%s", path, exc_info=True)


def write_journal(journal_path: Path, journal: dict) -> None:
    """原子写恢复 journal（tmp + os.replace）。"""
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = journal_path.with_name(f"{journal_path.name}.{os.urandom(4).hex()}.tmp")
    tmp.write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, journal_path)


def read_journal(journal_path: Path) -> dict | None:
    """读取恢复 journal；缺失或损坏返回 None。"""
    try:
        data = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clear_restore_state(journal_path: Path, stage_dir: Path) -> None:
    """清理恢复 journal 与暂存目录。"""
    try:
        journal_path.unlink(missing_ok=True)
    except OSError:
        logger.warning("删除恢复 journal 失败：%s", journal_path, exc_info=True)
    remove_tree(stage_dir)


def stage_text_tasks(stage_dir: Path, tasks: list[dict]) -> list[dict]:
    """把待写文本任务落入暂存区（现场文件未改动），返回含摘要的清单。"""
    remove_tree(stage_dir)
    stage_root = stage_dir / "files"
    stage_root.mkdir(parents=True, exist_ok=True)
    staged: list[dict] = []
    for index, task in enumerate(tasks):
        rel = f"{task['kind']}-{index:04d}"
        path = stage_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        data = task["text"].encode("utf-8")
        path.write_bytes(data)
        staged.append({
            "kind": task["kind"],
            "stage": f"files/{rel}",
            "target": str(task["target"]),
            "mtime": int(task.get("mtime") or 0),
            "sha256": hashlib.sha256(data).hexdigest(),
            "applied": False,
        })
    return staged


def apply_staged_text_tasks(stage_dir: Path, journal_path: Path, journal: dict) -> int:
    """按 journal 逐项把暂存文件 os.replace 到目标位置（同盘原子替换）。"""
    moved = 0
    for entry in journal.get("files") or []:
        if entry.get("applied"):
            continue
        stage_path = stage_dir / entry["stage"]
        target = Path(entry["target"])
        if not stage_path.exists():
            entry["applied"] = True
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage_path, target)
        mtime = int(entry.get("mtime") or 0)
        if mtime:
            try:
                os.utime(target, (mtime, mtime))
            except OSError:
                logger.warning("恢复后还原 mtime 失败：%s", target)
        entry["applied"] = True
        moved += 1
        write_journal(journal_path, journal)
    return moved


# ---------------------------------------------------------------------------
# 导出：安全收集 + credential_guard 检查 + 打包 .qxcbackup
# ---------------------------------------------------------------------------

def _sqlite_snapshot_bytes(db_path: Path) -> bytes | None:
    """用 SQLite 在线备份 API 安全拷贝数据库字节，避免 WAL 脏读。"""
    if not db_path.is_file():
        return None
    with tempfile.NamedTemporaryFile(prefix="qxc_bak_", suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        dst = sqlite3.connect(str(tmp_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


def _scan_sqlite_text_rows(db_bytes: bytes, queries: tuple[tuple[str, str], ...]) -> dict:
    """抽取库表文本用于 credential_guard 扫描（只读临时副本）。"""
    samples: dict[str, list] = {}
    with tempfile.NamedTemporaryFile(prefix="qxc_scan_", suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        tmp_path.write_bytes(db_bytes)
        conn = sqlite3.connect(str(tmp_path))
        conn.row_factory = sqlite3.Row
        try:
            for name, sql in queries:
                try:
                    rows = [dict(r) for r in conn.execute(sql).fetchall()]
                    if rows:
                        samples[name] = rows
                except sqlite3.OperationalError:
                    continue
        finally:
            conn.close()
    finally:
        tmp_path.unlink(missing_ok=True)
    return samples


def _collect_safe_dir(root: Path, arc_prefix: str, *, allowed_exts: frozenset[str] | None = None,
                      allow_marker: bool = False) -> list[tuple[str, bytes]]:
    """安全收集目录下普通文件（跳过符号链接与敏感名）。"""
    out: list[tuple[str, bytes]] = []
    if not root.is_dir():
        return out
    try:
        real_root = root.resolve()
    except OSError:
        return out
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        try:
            real_p = p.resolve()
            if real_p != real_root and real_root not in real_p.parents:
                continue
        except OSError:
            continue
        rel = p.relative_to(root).as_posix()
        arc = f"{arc_prefix}/{rel}".strip("/")
        if _FORBIDDEN_NAME_RE.search(arc):
            continue
        if allowed_exts is not None:
            is_marker = allow_marker and p.name == ".qxc-user"
            if not is_marker and p.suffix.lower() not in allowed_exts:
                continue
        out.append((arc, p.read_bytes()))
    return out


def _collect_backup_entries() -> tuple[list[tuple[str, bytes]], dict]:
    """收集可导出的备份条目与计数，并对所有文本/库内容执行凭据拦截。"""
    root = data_dir()
    entries: list[tuple[str, bytes]] = []
    counts = {
        "sessions": 0,
        "messages": 0,
        "reports": 0,
        "prompts": 0,
        "materials": 0,
        "memory_files": 0,
        "user_assets": 0,
        "judgments": 0,
        "ledger_records": 0,
    }
    guard_payload: dict = {"files": {}, "tables": {}}

    # 1. SQLite 数据库
    wb_path = root / "workbench.db"
    wb_bytes = _sqlite_snapshot_bytes(wb_path)
    if wb_bytes is not None:
        entries.append(("workbench.db", wb_bytes))
        tables = _scan_sqlite_text_rows(
            wb_bytes,
            (
                ("wb_sessions", "SELECT id, title, model_main, status FROM wb_sessions WHERE status != 'deleted'"),
                ("wb_messages", "SELECT id, session_id, role, content, events_json FROM wb_messages"),
                ("wb_reports", "SELECT id, session_id, title, content_md, evidence_json FROM wb_reports"),
                ("wb_prompts", "SELECT id, name, content, source FROM wb_prompts"),
                ("wb_materials", "SELECT id, name, kind, purpose, entities_json FROM wb_materials"),
                ("wb_settings", "SELECT key, value FROM wb_settings"),
                ("wb_calibration_cards", "SELECT id, status, title, content_md FROM wb_calibration_cards"),
            ),
        )
        guard_payload["tables"].update(tables)
        counts["sessions"] = len(tables.get("wb_sessions") or [])
        counts["messages"] = len(tables.get("wb_messages") or [])
        counts["reports"] = len(tables.get("wb_reports") or [])
        counts["prompts"] = len(tables.get("wb_prompts") or [])
        counts["materials"] = len(tables.get("wb_materials") or [])

    j_bytes = _sqlite_snapshot_bytes(judgments_db_path())
    if j_bytes is not None:
        entries.append(("judgments/judgments.db", j_bytes))
        j_tables = _scan_sqlite_text_rows(
            j_bytes,
            (("judgments", "SELECT id, fixture_id, match_label, note, method_name FROM judgments"),),
        )
        guard_payload["tables"].update(j_tables)
        counts["judgments"] = len(j_tables.get("judgments") or [])

    l_bytes = _sqlite_snapshot_bytes(ledger_db_path())
    if l_bytes is not None:
        entries.append(("ledger/usage_ledger.db", l_bytes))
        l_tables = _scan_sqlite_text_rows(
            l_bytes,
            (("usage_ledger", "SELECT COUNT(*) AS n FROM usage_ledger"),),
        )
        if l_tables.get("usage_ledger"):
            counts["ledger_records"] = int(l_tables["usage_ledger"][0].get("n") or 0)

    li_bytes = _sqlite_snapshot_bytes(_local_import_db_path())
    if li_bytes is not None:
        entries.append(("plugins/official-local-import/data/data.db", li_bytes))

    # 2. 记忆、材料、用户自建资产
    mem_entries = _collect_safe_dir(root / "workspace" / "memory", "workspace/memory", allowed_exts=frozenset({".md"}))
    counts["memory_files"] = len(mem_entries)
    entries.extend(mem_entries)

    mat_entries = _collect_safe_dir(root / "workspace" / "materials", "workspace/materials")
    entries.extend(mat_entries)

    ua_entries = _collect_safe_dir(
        root / "user-assets", "user-assets", allowed_exts=_TEXT_EXTS, allow_marker=True
    )
    counts["user_assets"] = len(ua_entries)
    entries.extend(ua_entries)

    # 3. 非机密配置（绝不读 .env / credentials.env / auth/）
    for cfg_name in ("datasource.json", "privacy.json", "llm.json"):
        cfg_file = root / "config" / cfg_name
        if cfg_file.is_file() and not cfg_file.is_symlink():
            raw_text = cfg_file.read_text(encoding="utf-8", errors="replace")
            if cfg_name == "llm.json":
                try:
                    parsed = json.loads(raw_text)
                    raw_text = json.dumps(_strip_secret_keys(parsed), ensure_ascii=False, indent=2)
                except ValueError:
                    continue
            entries.append((f"config/{cfg_name}", raw_text.encode("utf-8")))

    # 4. 插件登记表与插件非机密设置（不含 .venv 与密钥）
    plugins_root = root / "plugins"
    reg_file = plugins_root / "registry.json"
    if reg_file.is_file() and not reg_file.is_symlink():
        entries.append(("plugins/registry.json", reg_file.read_bytes()))
    if plugins_root.is_dir():
        for child in sorted(plugins_root.iterdir()):
            if not child.is_dir() or child.is_symlink():
                continue
            settings_file = child / "settings.json"
            if settings_file.is_file() and not settings_file.is_symlink():
                try:
                    parsed = json.loads(settings_file.read_text(encoding="utf-8"))
                    cleaned = json.dumps(_strip_secret_keys(parsed), ensure_ascii=False, indent=2).encode("utf-8")
                    entries.append((f"plugins/{child.name}/settings.json", cleaned))
                except (OSError, ValueError):
                    continue

    # 5. 对所有文本条目执行 credential_guard 检查
    for arc, raw in entries:
        if _FORBIDDEN_NAME_RE.search(arc):
            raise BackupError(f"检测到禁止备份的敏感路径：{arc}", kind="secret")
        if Path(arc).suffix.lower() in _TEXT_EXTS or arc.endswith(".qxc-user"):
            guard_payload["files"][arc] = raw.decode("utf-8", errors="replace")

    try:
        assert_safe_payload(guard_payload)
    except ValueError as exc:
        raise BackupError(str(exc), kind="secret") from None

    return entries, counts


def export_backup_bytes() -> tuple[bytes, dict]:
    """构建免登录离线备份 .qxcbackup 字节流与清单字典。

    Raises:
        BackupError: 命中本地凭据或高置信密钥特征时整包拒绝（绝不带入凭据）。
    """
    from . import sync_service

    entries, counts = _collect_backup_entries()
    now = int(time.time())
    file_meta = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for arc, raw in entries:
            zf.writestr(arc, raw)
            file_meta.append({
                "path": arc,
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        manifest = {
            "format": BACKUP_FORMAT,
            "version": BACKUP_VERSION,
            "created_at": now,
            "device_id": sync_service.device_id(),
            "counts": counts,
            "files": file_meta,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    zip_bytes = buf.getvalue()
    manifest["zip_sha256"] = hashlib.sha256(zip_bytes).hexdigest()
    manifest["zip_size"] = len(zip_bytes)
    return zip_bytes, manifest


# ---------------------------------------------------------------------------
# 校验与预览：inspect_backup
# ---------------------------------------------------------------------------

def _safe_arc_path(name: str) -> str | None:
    """校验 ZIP 条目相对路径合法性（防 zip-slip / 绝对路径 / 盘符 / 敏感路径）。"""
    if not name or len(name) > 300 or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return None
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    if _FORBIDDEN_NAME_RE.search(name):
        return None
    return name


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    """判断 ZIP 条目是否为符号链接（POSIX mode 0120000）。"""
    mode = (info.external_attr >> 16) & 0o170000
    return mode == 0o120000


def _validate_and_unpack_in_memory(zip_bytes: bytes) -> tuple[dict, dict[str, bytes]]:
    """只读校验 .qxcbackup 归档并返回 (manifest, {arc_path: bytes})。"""
    if not zip_bytes:
        raise BackupError("上传的备份文件为空", kind="invalid")
    if len(zip_bytes) > MAX_BACKUP_ZIP_BYTES:
        raise BackupError(
            f"备份文件过大（超过 {MAX_BACKUP_ZIP_BYTES // 1024 // 1024}MB 上限）",
            kind="too_large",
        )
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise BackupError("备份文件不是合法的 .qxcbackup（ZIP 格式损坏）", kind="invalid") from exc

    files_map: dict[str, bytes] = {}
    total_uncompressed = 0
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_BACKUP_ENTRIES:
            raise BackupError(f"备份条目数过多（超过 {MAX_BACKUP_ENTRIES} 项）", kind="too_large")
        for info in infos:
            if info.is_dir():
                continue
            if _is_zip_symlink(info):
                raise BackupError(f"备份包包含符号链接，已拒绝：{info.filename}", kind="unsafe")
            safe_name = _safe_arc_path(info.filename)
            if not safe_name:
                raise BackupError(f"备份包包含非法或敏感路径，已拒绝：{info.filename}", kind="unsafe")
            raw = zf.read(info)
            total_uncompressed += len(raw)
            if total_uncompressed > MAX_BACKUP_UNCOMPRESSED_BYTES:
                raise BackupError(
                    f"备份解压体积超过 {MAX_BACKUP_UNCOMPRESSED_BYTES // 1024 // 1024}MB 上限",
                    kind="too_large",
                )
            files_map[safe_name] = raw

    raw_manifest = files_map.pop("manifest.json", None)
    if raw_manifest is None:
        raise BackupError("备份包缺少 manifest.json", kind="invalid")
    try:
        manifest = json.loads(raw_manifest.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupError("备份清单 manifest.json 格式损坏", kind="invalid") from exc

    if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
        raise BackupError("不是有效的球小策离线备份格式（format 不匹配）", kind="invalid")
    if manifest.get("version") != BACKUP_VERSION:
        raise BackupError(f"不支持的备份版本：{manifest.get('version')}", kind="invalid")

    declared = manifest.get("files")
    if not isinstance(declared, list):
        raise BackupError("备份清单缺少 files 列表", kind="invalid")

    declared_paths: set[str] = set()
    guard_texts: dict[str, str] = {}
    for item in declared:
        if not isinstance(item, dict):
            raise BackupError("备份清单 files 条目结构错误", kind="invalid")
        path = item.get("path")
        expect_sha = str(item.get("sha256") or "").lower()
        if not isinstance(path, str) or path not in files_map:
            raise BackupError(f"备份清单声明的文件缺失：{path}", kind="invalid")
        actual_sha = hashlib.sha256(files_map[path]).hexdigest()
        if expect_sha and actual_sha != expect_sha:
            raise BackupError(f"备份文件校验和不符（可能已损坏）：{path}", kind="invalid")
        declared_paths.add(path)
        if Path(path).suffix.lower() in _TEXT_EXTS or path.endswith(".qxc-user"):
            guard_texts[path] = files_map[path].decode("utf-8", errors="replace")

    extra = sorted(set(files_map) - declared_paths)
    if extra:
        raise BackupError(f"备份包包含清单外未登记文件：{extra[0]}", kind="invalid")

    try:
        assert_safe_payload({"files": guard_texts})
    except ValueError as exc:
        raise BackupError(f"备份包内容命中凭据规则，已拒绝：{exc}", kind="secret") from None

    return manifest, files_map


def inspect_backup(zip_bytes: bytes) -> dict:
    """只读校验 .qxcbackup 并返回预览摘要（不写入本机任何文件）。"""
    manifest, files_map = _validate_and_unpack_in_memory(zip_bytes)
    entries = [{"path": k, "size": len(v)} for k, v in sorted(files_map.items())]
    return {
        "valid": True,
        "format": manifest.get("format"),
        "version": manifest.get("version"),
        "created_at": int(manifest.get("created_at") or 0),
        "device_id": manifest.get("device_id") or "",
        "file_count": len(entries),
        "total_bytes": sum(e["size"] for e in entries),
        "sha256": hashlib.sha256(zip_bytes).hexdigest(),
        "counts": manifest.get("counts") or {},
        "entries": entries,
        "warnings": [],
    }


# ---------------------------------------------------------------------------
# 原子恢复：暂存 → SQLite PRAGMA integrity_check → 回滚保护 → os.replace
# ---------------------------------------------------------------------------

def _resolve_target_path(arc_path: str) -> Path:
    """把归档内相对路径映射回本机安全目标路径。"""
    if arc_path == "judgments/judgments.db":
        return judgments_db_path()
    if arc_path == "ledger/usage_ledger.db":
        return ledger_db_path()
    root = data_dir().resolve()
    target = (root / arc_path).resolve()
    if target != root and root not in target.parents:
        raise BackupError(f"目标路径越界：{arc_path}", kind="unsafe")
    return target


def _check_sqlite_integrity(db_file: Path) -> None:
    """对暂存区的 SQLite 文件执行完整性自检。"""
    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        if not row or str(row[0]).lower() != "ok":
            raise BackupError(f"数据库完整性校验失败：{db_file.name}", kind="invalid")
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"数据库文件损坏（{db_file.name}）：{exc}", kind="invalid") from exc
    finally:
        conn.close()


def restore_backup(zip_bytes: bytes) -> dict:
    """从 .qxcbackup 原子恢复本地数据（不触碰凭据文件）。

    步骤：
    1. 只读校验 ZIP、清单、sha256 与凭据防线；
    2. 写入 data/.backup-restore-stage，并对所有 .db 执行 PRAGMA integrity_check；
    3. 备份即将覆盖的旧文件到 _rollback/；
    4. 逐个 os.replace 落位（失败时从 _rollback/ 回滚）；
    5. 清理暂存与 journal，重建材料索引与用户资产目录。
    """
    manifest, files_map = _validate_and_unpack_in_memory(zip_bytes)
    root = data_dir()
    root.mkdir(parents=True, exist_ok=True)
    stage_dir = root / ".backup-restore-stage"
    journal_path = root / ".backup-restore-journal.json"
    remove_tree(stage_dir)
    stage_files_dir = stage_dir / "files"
    rollback_dir = stage_dir / "_rollback"
    stage_files_dir.mkdir(parents=True, exist_ok=True)
    rollback_dir.mkdir(parents=True, exist_ok=True)

    staged_pairs: list[tuple[Path, Path, str]] = []
    try:
        # 1) 落暂存并检查目标路径非软链
        for arc_path, raw in sorted(files_map.items()):
            target = _resolve_target_path(arc_path)
            if target.is_symlink():
                raise BackupError(f"目标位置存在符号链接，拒绝写入：{arc_path}", kind="unsafe")
            staged = stage_files_dir / arc_path
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(raw)
            if arc_path.endswith(".db"):
                _check_sqlite_integrity(staged)
            staged_pairs.append((staged, target, arc_path))

        # 2) 记录 journal + 保留将被覆盖的旧文件用于回滚
        replaced_records: list[tuple[Path, Path | None, bool]] = []
        write_journal(journal_path, {
            "restore_id": uuid.uuid4().hex,
            "started_at": int(time.time()),
            "file_count": len(staged_pairs),
        })

        for idx, (staged, target, arc_path) in enumerate(staged_pairs):
            target.parent.mkdir(parents=True, exist_ok=True)
            backup_copy: Path | None = None
            had_existing = target.exists()
            if had_existing:
                backup_copy = rollback_dir / f"bak-{idx:04d}-{target.name}"
                shutil.copy2(target, backup_copy)
            # 清理可能残留的 SQLite WAL/SHM 旁路文件，避免替换主库后 WAL 错配
            if arc_path.endswith(".db"):
                for suffix in ("-wal", "-shm"):
                    Path(f"{target}{suffix}").unlink(missing_ok=True)
            os.replace(staged, target)
            replaced_records.append((target, backup_copy, had_existing))
    except BackupError:
        clear_restore_state(journal_path, stage_dir)
        raise
    except Exception as exc:  # noqa: BLE001
        # 回滚已替换文件
        for target, backup_copy, had_existing in reversed(locals().get("replaced_records", [])):
            try:
                if had_existing and backup_copy and backup_copy.exists():
                    os.replace(backup_copy, target)
                elif not had_existing and target.exists():
                    target.unlink()
            except OSError:
                logger.exception("恢复失败回滚文件出错：%s", target)
        clear_restore_state(journal_path, stage_dir)
        raise BackupError(f"原子恢复失败（已回滚到恢复前状态）：{exc}", kind="restore_failed") from exc

    clear_restore_state(journal_path, stage_dir)

    # 重建材料索引与用户自建资产软链（幂等兜底）
    try:
        from .material_service import rebuild_material_index
        rebuild_material_index()
    except Exception:  # noqa: BLE001
        logger.warning("备份恢复后重建材料索引失败", exc_info=True)
    try:
        from . import workshop_service
        workshop_service.ensure_user_assets_ready()
    except Exception:  # noqa: BLE001
        logger.warning("备份恢复后刷新用户资产失败", exc_info=True)

    return {
        "ok": True,
        "restored_at": int(time.time()),
        "restored_files": len(staged_pairs),
        "counts": manifest.get("counts") or {},
        "device_id": manifest.get("device_id") or "",
        "snapshot_created_at": int(manifest.get("created_at") or 0),
    }


# ---------------------------------------------------------------------------
# 本机滚动备份（data/backups/*.qxcbackup）
# ---------------------------------------------------------------------------

def create_rolling_backup(keep: int = 5) -> dict:
    """生成一份本机 .qxcbackup 并保留最新 keep 份，原子落盘。"""
    zip_bytes, manifest = export_backup_bytes()
    bdir = backups_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(manifest["created_at"]))
    fname = f"qxc-backup-{stamp}-{uuid.uuid4().hex[:6]}.qxcbackup"
    target = bdir / fname
    tmp = bdir / f".{fname}.{os.urandom(4).hex()}.tmp"
    tmp.write_bytes(zip_bytes)
    os.replace(tmp, target)

    all_files = sorted(bdir.glob("*.qxcbackup"), key=lambda p: p.stat().st_mtime, reverse=True)
    pruned = 0
    for old in all_files[max(1, int(keep)):]:
        try:
            old.unlink()
            pruned += 1
        except OSError:
            pass

    return {
        "filename": fname,
        "size": len(zip_bytes),
        "sha256": manifest["zip_sha256"],
        "created_at": manifest["created_at"],
        "counts": manifest["counts"],
        "pruned": pruned,
    }


def list_local_backups(limit: int = 30) -> list[dict]:
    """列出本机 data/backups 下的 .qxcbackup 文件（最新在前）。"""
    bdir = backups_dir()
    if not bdir.is_dir():
        return []
    files = sorted(bdir.glob("*.qxcbackup"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    items: list[dict] = []
    for path in files:
        if path.is_symlink() or not path.is_file():
            continue
        st = path.stat()
        counts = {}
        created_at = int(st.st_mtime)
        device_id = ""
        try:
            with zipfile.ZipFile(path, "r") as zf:
                m = json.loads(zf.read("manifest.json").decode("utf-8"))
                if isinstance(m, dict):
                    counts = m.get("counts") or {}
                    created_at = int(m.get("created_at") or created_at)
                    device_id = str(m.get("device_id") or "")
        except Exception:  # noqa: BLE001
            pass
        items.append({
            "filename": path.name,
            "size": st.st_size,
            "created_at": created_at,
            "device_id": device_id,
            "counts": counts,
        })
    return items
