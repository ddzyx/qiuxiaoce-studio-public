"""云存储与云同步：本地快照上传 / 从云端恢复。

远端：Studio 云服务 `{cloud}/sync/snapshots`（POST 上传、GET 列表、GET latest、
GET {rev}、DELETE {rev}），地址取端点表 cloud 类别，登录用球小策账号令牌（X-ABV2-Token）。

同步范围（文档 10.4）：
- 会话、消息、成果、Prompt（不含内置）、工作台设置（仅默认模型）、记忆主题；
- 工作区文本材料包（materials/ 下 md/txt/csv/json，单篇≤256KB、合计≤2MB）；
- **用户自建资产**（data/user-assets/ 下文本文件，单篇≤256KB、合计≤5MB，带相对路径与 mtime）；
- **已装插件清单**（id/版本/启停/来源/等级/非机密设置；不含包体、私有数据与密钥）。
**永不同步**：`.env`、任何 B/C/D 类凭据、LLM 配置里的密钥、插件 secrets、dsh_home 家目录、
二进制/超大材料、壁纸、judgments.db/ledger.db（引擎库）。

合并语义（v2，2026-10-05 重构）：
- 合并计划统一由 _plan_merge 计算，diff（预览）与 apply_snapshot（落库）执行同一份计划，
  杜绝「预览说会更新、实际却跳过」的口径漂移；
- 跨设备自增 id 撞号：按 (设备, 远端id) 映射表（wb_sync_map）恢复归属；
  无映射且本地同 id 已被占用时，远端行重映射为本地新行，两边数据都保留，绝不覆盖串写；
- 设置与记忆按「源修改时间」较新者胜：快照携带每个设置键的 updated_at 与每个记忆文件的
  源 mtime；恢复写回把文件 mtime 还原为源值，不会把「刚恢复」误判成「本地最新」；
- 落库单事务原子完成（设置先校验后写，非法值在计划阶段标记跳过而非中途炸掉）。

远端：球小策云端同步服务（复用工作台授权令牌）。
隐私开关：只有「系统设置 → 备份与同步」里 sync_enabled 打开才允许上传/恢复（D10 默认关闭）。
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import os
import re
import time
import uuid
import zlib
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from ..auth import TokenError, ensure_access
from ..config import (AUTH_CLIENT_ID, DATA_DIR, USER_ASSETS_DIR, WORKSPACE_DIR)
from ..db import db
from . import backup_service, endpoints, settings_service

logger = logging.getLogger(__name__)

SNAPSHOT_VERSION = 2
# 兼容历史：v1 快照（设置是纯 {key: value}、记忆无源 mtime）仍可恢复
_SUPPORTED_VERSIONS = (1, 2)
# 原始 JSON 上限与编码（base64+gzip）后上限：远端插件按 8MB 收，留出余量
MAX_JSON_BYTES = 6 * 1024 * 1024
MAX_ENCODED_BYTES = 8 * 1024 * 1024
# 可选客户端端到端加密（AES-256-GCM + PBKDF2-SHA256）：纯二进制魔数封装后整体 base64，兼容外层纯 base64 校验
_E2EE_MAGIC = b"QXCE2EE1"
_E2EE_SALT_LEN = 16
_E2EE_NONCE_LEN = 12
_E2EE_PBKDF2_ITER = 200_000
_E2EE_MIN_LEN = 6
# 记忆文件单篇/合计上限（超限跳过并在结果里计数，不截断内容）
MEMORY_MAX_FILE = 256 * 1024
MEMORY_MAX_TOTAL = 1024 * 1024
# 材料包（工作区 materials/，仅文本类）随快照同步：单篇/合计上限，超限跳过并计数
WORKSPACE_MATERIALS = WORKSPACE_DIR / "materials"
MATERIAL_TEXT_EXT = (".md", ".txt", ".csv", ".json")
MATERIAL_MAX_FILE = 256 * 1024
MATERIAL_MAX_TOTAL = 2 * 1024 * 1024

# 用户自建资产（data/user-assets/）：随快照同步的只有白名单内的文本文件与 .qxc-user 标记；
# 导出、预览、恢复严格共用同一份白名单，防止导得出来却恢复失败。
# 单篇 256KB、合计 5MB（文档 10.4 定版）。二进制资产（图片等）不参与同步。
USER_ASSET_TEXT_EXT = (".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".toml", ".ini")
USER_ASSET_SYNC_DIRS = ("skills", "agents", "report-prompts", "overrides", "support-kb")
USER_ASSET_SYNC_FILES = ("dev-presets.json",)
USER_ASSET_MARKER = ".qxc-user"
USER_ASSET_MAX_FILE = 256 * 1024
USER_ASSET_MAX_TOTAL = 5 * 1024 * 1024

# 恢复原子性：暂存目录与 journal（都在数据根下，与被替换的目标同盘，rename 才是原子的）
RESTORE_STAGE_DIR = DATA_DIR / ".restore-stage"
RESTORE_JOURNAL = DATA_DIR / ".restore-journal.json"
# 库内记录「本次恢复已提交」的 internal 键（启动恢复据此判续完还是回滚）
KEY_RESTORE_ID = "sync_restore_id"

# 记忆里「待确认」的文本标记：命中即在恢复结果里列出来，恢复绝不替用户确认或执行任何动作。
# 现网 football-memory 约定（engine-assets/skills/football-memory）只有索引与四个分区，
# 没有机器可读的待确认标记，因此按文本标记检测——不做「自动执行」，只如实提示。
MEMORY_PENDING_MARKERS = ("待确认", "待核实", "pending-confirm", "status: pending")

# 插件清单里不同步的键名特征（宁可少同步一个设置项，也不把密钥带到云端）
_PLUGIN_SECRET_KEY = re.compile(
    r"(secret|token|passw|passwd|credential|api_?key|apikey|private)", re.IGNORECASE)

# 允许随快照同步的工作台设置键：default_model（模型偏好）。
# 不含 settle_interval_minutes 等后台消费/调度开关——恢复不得替用户激活任何
# 可能产生计费的后台行为（2026-10-07 消费门禁定版）。
SYNCED_SETTING_KEYS = ("default_model",)

KEY_DEVICE_ID = "sync_device_id"
KEY_LAST_PUSH_AT = "sync_last_push_at"
KEY_LAST_PULL_AT = "sync_last_pull_at"
KEY_LAST_ERROR = "sync_last_error"
KEY_LAST_ERROR_AT = "sync_last_error_at"
KEY_LOCAL_REVISION = "sync_local_revision"
KEY_REMOTE_SEEN = "sync_remote_seen"
KEY_AUTO_INTERVAL = "sync_auto_interval_minutes"
KEY_AUTO_SIGNATURE = "sync_auto_signature"

# 自动上传间隔（分钟）候选值；0 = 关闭（默认关，用户显式开启后才联网）
AUTO_INTERVAL_CHOICES = (0, 30, 60, 180, 360, 720, 1440)

# 远端命名空间：Studio 云服务 /cloud/v1/sync（上传 / 列表 / latest / {rev} / 删除）
REMOTE_PATH = "/sync"


def remote_base() -> str:
    """云同步基址：端点表 cloud 首选 + /sync（地址失效时由 endpoints.request 切换重试）。"""
    return f"{endpoints.get('cloud').rstrip('/')}{REMOTE_PATH}"


class SyncError(Exception):
    """云同步业务错误（未登录/未开启同步/远端拒绝/体积超限）。

    Attributes:
        kind: 失败类别，供路由层映射稳定错误码（不改判定逻辑）：
            disabled / login / secret / too_large / snapshot_invalid / remote_empty /
            remote / network / restore_conflict / restore_aborted / restore_partial /
            auto_interval。
    """

    def __init__(self, message: str, kind: str = "remote"):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# 设备标识与状态记录
# ---------------------------------------------------------------------------

def device_id() -> str:
    """本机设备标识（首次调用生成并落到 wb_settings；换机恢复时用远端快照的设备号）。"""
    settings = settings_service.get_workbench_settings()
    existing = (settings.get(KEY_DEVICE_ID) or "").strip()
    if existing:
        return existing
    fresh = uuid.uuid4().hex[:16]
    settings_service.set_internal_settings({KEY_DEVICE_ID: fresh})
    return fresh


def _status_keys() -> dict:
    """同步状态记录键（内部键，不经用户白名单写入）。"""
    return settings_service.get_workbench_settings()


def _record(**updates) -> None:
    """写入同步状态记录（失败/成功时间与错误原因）。"""
    settings_service.set_internal_settings(updates)


def _record_error(message: str) -> None:
    """记录失败原因与发生时间（未读提示据此判断「有没有新失败」）。"""
    _record(**{KEY_LAST_ERROR: message, KEY_LAST_ERROR_AT: int(time.time())})


def _clear_error() -> None:
    """成功后清空错误（保留 error_at，仅清除原因，避免误报未读）。"""
    _record(**{KEY_LAST_ERROR: ""})


def auto_interval_minutes() -> int:
    """生效的自动上传间隔（分钟，0 = 关闭）。"""
    raw = (settings_service.get_workbench_settings().get(KEY_AUTO_INTERVAL) or "").strip()
    value = int(raw) if raw.isdigit() else 0
    return value if value in AUTO_INTERVAL_CHOICES else 0


def set_auto_interval(minutes: int) -> int:
    """设置自动上传间隔（仅接受候选值，非法值归零即关闭）。

    Raises:
        SyncError: 非法取值（避免写入后行为与用户预期不符）。
    """
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        raise SyncError("自动上传间隔必须是整数分钟", kind="auto_interval") from None
    if value not in AUTO_INTERVAL_CHOICES:
        raise SyncError(f"不支持的间隔：{value}（可选 {', '.join(str(c) for c in AUTO_INTERVAL_CHOICES)}）", kind="auto_interval")
    settings_service.set_internal_settings({KEY_AUTO_INTERVAL: value})
    return value


def _int_or_none(raw) -> int | None:
    """宽松取整：内部状态以字符串落库，远端 JSON 里是数字，两种都接受。"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.strip().lstrip("-").isdigit():
        return int(raw.strip())
    return None


def sync_enabled() -> bool:
    """隐私开关 sync_enabled 是否打开（D10：默认关闭）。"""
    return bool(settings_service.get_privacy().get("sync_enabled"))


def linked() -> bool:
    """是否已绑定球小策账号（云同步的前提）。

    判据 = 令牌在手 且 身份为 linked。只看令牌会让「身份已回 unlinked/expired
    但令牌文件有残留」误报已绑定（登出时令牌清理失败即此态）；只看身份则在
    令牌丢失时无从判断可刷新性。expired 表示刷新已被授权服务器拒绝，判未绑定
    更诚实——前端会提示需重新登录，而不是放行一次注定失败的同步。
    """
    try:
        from ..auth import load_identity, load_tokens

        if not load_tokens():
            return False
        return (load_identity().get("auth_status") or "") == "linked"
    except Exception:  # noqa: BLE001
        return False


def local_counts() -> dict:
    """本地可同步数据的条目数（状态卡展示用）。"""
    with db() as conn:
        sessions = conn.execute("SELECT COUNT(*) AS n FROM wb_sessions WHERE status != 'deleted'").fetchone()["n"]
        messages = conn.execute("SELECT COUNT(*) AS n FROM wb_messages").fetchone()["n"]
        reports = conn.execute("SELECT COUNT(*) AS n FROM wb_reports").fetchone()["n"]
        prompts = conn.execute("SELECT COUNT(*) AS n FROM wb_prompts").fetchone()["n"]
    memory = settings_service.list_memory()
    user_assets, _ = _collect_user_assets()
    return {
        "sessions": sessions,
        "messages": messages,
        "reports": reports,
        "prompts": prompts,
        "memory_files": len(memory["files"]) + (1 if memory["index"].strip() else 0),
        "user_assets": len(user_assets),
        "materials": len(_collect_materials()),
        "plugins": len(_collect_plugin_inventory()),
    }


def _materials_signature() -> str:
    """工作区文本材料的变更指纹（条目数 + 总体积 + 最新 mtime + 路径哈希）。

    材料此前不进指纹：只改材料正文（新增/编辑/删除）时自动上传会误判「无变化」
    而长期不传（2026-10-05 复现）。哈希含每个文件的相对路径、体积与 mtime。
    """
    if not WORKSPACE_MATERIALS.is_dir():
        return "0-0-0-0"
    try:
        base = WORKSPACE_MATERIALS.resolve()
    except OSError:
        return "0-0-0-0"
    count = total = 0
    latest = 0
    digest = hashlib.sha256()
    for p in sorted(WORKSPACE_MATERIALS.rglob("*")):
        if p.is_symlink() or not p.is_file() or p.suffix.lower() not in MATERIAL_TEXT_EXT:
            continue
        if p.name == "MATERIALS_INDEX.md" or p.name.endswith("_材料说明.md"):
            continue
        try:
            real = p.resolve()
            if real != base and base not in real.parents:
                continue
            st = p.stat()
        except OSError:
            continue
        count += 1
        total += st.st_size
        latest = max(latest, int(st.st_mtime))
        digest.update(
            f"{p.relative_to(WORKSPACE_MATERIALS).as_posix()}:{st.st_size}:{int(st.st_mtime)}".encode("utf-8")
        )
    return f"{count}-{total}-{latest}-{digest.hexdigest()[:12]}"


def local_signature() -> str:
    """本地数据变更指纹（条目数 + 最大更新时间 + 设置值 + 记忆最新 mtime + 材料）。"""
    with db() as conn:
        s = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(MAX(updated_at), 0) AS m"
            " FROM wb_sessions WHERE status != 'deleted'"
        ).fetchone()
        p = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(MAX(updated_at), 0) AS m FROM wb_prompts"
        ).fetchone()
        msg = conn.execute(
            "SELECT COUNT(*) AS c FROM wb_messages m JOIN wb_sessions s ON s.id = m.session_id"
            " WHERE s.status != 'deleted'"
        ).fetchone()
        rep = conn.execute("SELECT COUNT(*) AS c FROM wb_reports").fetchone()
        # 占位符按键数生成：SYNCED_SETTING_KEYS 收敛为 1 个键后固定 (?, ?) 会绑定失败
        st = conn.execute(
            "SELECT key, value FROM wb_settings WHERE key IN ("
            + ",".join("?" * len(SYNCED_SETTING_KEYS)) + ")",
            tuple(SYNCED_SETTING_KEYS),
        ).fetchall()
    mem = 0.0
    if settings_service.MEMORY_DIR.is_dir():
        mem = max((f.stat().st_mtime for f in settings_service.MEMORY_DIR.glob("*.md")), default=0.0)
    settings_part = "-".join(
        f"{r['key']}={r['value'] or ''}" for r in sorted(st, key=lambda r: r["key"])
    )
    return (
        f"{s['c']}-{s['m']}-{msg['c']}-{rep['c']}-{p['c']}-{p['m']}-{int(mem)}"
        f"-{settings_part}-{_materials_signature()}"
        f"-{_user_assets_signature()}-{_plugin_inventory_signature()}"
    )


def _get_sync_passphrase() -> str:
    """读取本机云同步端到端加密口令（未设置返回空串，绝不上传或打印）。"""
    from qxc_credentials import get_credential

    return (get_credential("QXC_SYNC_PASSPHRASE") or "").strip()


def _derive_e2ee_key(passphrase: str, salt: bytes) -> bytes:
    """用 PBKDF2-SHA256 从用户口令派生 256-bit AES-GCM 密钥。"""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_E2EE_PBKDF2_ITER,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def set_sync_passphrase(passphrase: str) -> dict:
    """设置或清除本机云同步端到端加密口令（存 B 类 credentials.env）。

    Args:
        passphrase: 新口令；传空串表示清除口令并关闭后续快照加密。
    Returns:
        {"e2ee_enabled": bool}（绝不回传口令原文）。
    Raises:
        SyncError: 口令过短（passphrase_weak）。
    """
    from qxc_credentials import write_credentials

    clean = str(passphrase or "").strip()
    if clean and len(clean) < _E2EE_MIN_LEN:
        raise SyncError(f"加密口令至少需要 {_E2EE_MIN_LEN} 位字符", kind="passphrase_weak")
    write_credentials({"QXC_SYNC_PASSPHRASE": clean})
    return {"e2ee_enabled": bool(clean)}


def status() -> dict:
    """云同步状态（纯本地读取，不触碰网络；远端信息来自上次上传/恢复的记录）。"""
    keys = _status_keys()
    return {
        "linked": linked(),
        "enabled": sync_enabled(),
        "e2ee_enabled": bool(_get_sync_passphrase()),
        "device_id": device_id(),
        "issuer": endpoints.get("auth"),
        "remote_endpoint": remote_base(),
        "counts": local_counts(),
        "local_revision": _int_or_none(keys.get(KEY_LOCAL_REVISION)),
        "remote_seen": _int_or_none(keys.get(KEY_REMOTE_SEEN)),
        "last_push_at": _int_or_none(keys.get(KEY_LAST_PUSH_AT)),
        "last_pull_at": _int_or_none(keys.get(KEY_LAST_PULL_AT)),
        "last_error": keys.get(KEY_LAST_ERROR) or None,
        "last_error_at": _int_or_none(keys.get(KEY_LAST_ERROR_AT)),
        "auto_interval_minutes": auto_interval_minutes(),
        "auto_interval_choices": list(AUTO_INTERVAL_CHOICES),
        "scope": ["sessions", "messages", "reports", "prompts", "settings", "memory", "materials",
                  "user_assets", "plugins"],
        "excluded": ["二进制/超大材料文件", "壁纸文件", "判断库与账本库", "凭据与令牌",
                     "插件包体与插件私有数据", "插件 secrets", "引擎家目录 dsh_home"],
    }


# ---------------------------------------------------------------------------
# 快照构建 / 应用
# ---------------------------------------------------------------------------

def _memory_key_ok(name) -> bool:
    """记忆文件键合法性：纯文件名、.md 结尾；拒绝路径分隔符/点名（防目录越界）。

    diff 与 apply 共用本函数，杜绝「预览读得到、恢复写不了」的判定分叉。
    """
    return (
        isinstance(name, str)
        and bool(name)
        and "/" not in name
        and "\\" not in name
        and name not in (".", "..")
        and not name.startswith(".")
        and name.endswith(".md")
    )


def _read_memory() -> tuple[dict, dict, list[str]]:
    """读取记忆文件，返回 (文件名->内容, 文件名->源mtime, 超限跳过名单)。"""
    files: dict[str, str] = {}
    mtimes: dict[str, int] = {}
    skipped: list[str] = []
    total = 0
    index = settings_service.MEMORY_INDEX
    # 索引文件此前直接读取，绕过主题文件那套软链接/越界/体积防线——
    # 本机索引若是一条越界软链，会把目录外文本当 MEMORY.md 上传（2026-10-05 复现）。
    if index.exists():
        if index.is_symlink() or not _within_memory_dir(index):
            skipped.append("MEMORY.md")
        else:
            raw = index.read_bytes()
            if len(raw) > MEMORY_MAX_FILE or total + len(raw) > MEMORY_MAX_TOTAL:
                skipped.append("MEMORY.md")
            else:
                total += len(raw)
                files["MEMORY.md"] = raw.decode("utf-8", "replace")
                mtimes["MEMORY.md"] = int(index.stat().st_mtime)
    for f in sorted(settings_service.MEMORY_DIR.glob("*.md")):
        if f.name == "MEMORY.md":
            continue
        # 软链接一律跳过（防目录越界读写）：真实文件 realpath 必须仍在记忆目录内
        if f.is_symlink() or not _within_memory_dir(f):
            skipped.append(f.name)
            continue
        raw = f.read_bytes()
        if len(raw) > MEMORY_MAX_FILE or total + len(raw) > MEMORY_MAX_TOTAL:
            skipped.append(f.name)
            continue
        total += len(raw)
        files[f.name] = raw.decode("utf-8", "replace")
        mtimes[f.name] = int(f.stat().st_mtime)
    return files, mtimes, skipped


def _scan_memory_pending(memory: dict) -> list[dict]:
    """找出记忆中标记为「待确认」的条目（只提示，不执行）。

    Args:
        memory: 快照里的记忆文件 {文件名: 正文}。
    Returns:
        [{file, line, text}]，text 截断 120 字；没有命中返回空列表。
        恢复后这些条目仍需要用户本人确认，系统不会替用户落实，也不会据此自动发起任何操作。
    """
    out: list[dict] = []
    for name, content in (memory or {}).items():
        if not isinstance(content, str):
            continue
        for index, line in enumerate(content.splitlines(), start=1):
            lowered = line.lower()
            if any(marker in line or marker in lowered for marker in MEMORY_PENDING_MARKERS):
                out.append({"file": name, "line": index, "text": line.strip()[:120]})
                if len(out) >= 20:
                    return out
    return out


def _within_memory_dir(path) -> bool:
    """校验路径真实落点在记忆目录内（防 symlink/.. 越界读写）。"""
    try:
        root = settings_service.MEMORY_DIR.resolve()
        return root in path.resolve().parents or path.resolve() == root
    except OSError:
        return False


def _probe_writable(path) -> None:
    """真实写入探测（写 0 字节，不改内容/mtime）：os.access 在 root 下恒真不可靠。

    Raises:
        OSError: 文件/目录不可写（含只读文件系统、权限、类型错误）。
    """
    if path.is_dir():
        # 目标名被目录占用：写入必然失败
        raise IsADirectoryError(f"{path} 是目录")
    if path.exists():
        with open(path, "ab"):
            pass  # append 打开即探测；不写入任何字节
    else:
        fd = os.open(path, os.O_CREAT | os.O_WRONLY)
        os.close(fd)
        os.unlink(path)


def _safe_memory_target(name: str):
    """记忆写侧防护：返回目标 Path；符号链接/越界/无法解析返回 None（调用方跳过）。"""
    target = settings_service.MEMORY_DIR / name
    try:
        if target.is_symlink() or not _within_memory_dir(target):
            return None
    except OSError:
        return None
    return target


def _collect_materials() -> list[dict]:
    """收集工作区材料包（仅文本类）随快照同步。

    材料原本不同步（v1 排除），导致换机后引用落空；现随快照带上文本类材料包，
    单篇超 MATERIAL_MAX_FILE、合计超 MATERIAL_MAX_TOTAL 的跳过（不截断）。

    2026-10-05 加固：① 软链接与真实落点出界的文件一律跳过（原先只判后缀，
    软链可把目录外私密文本带进快照）；② 带上材料业务身份（编号/名称/用途/实体口径），
    否则跨设备同号材料只能按文件名合并，远端正文会套用本地已确认的口径（串写）。
    """
    out: list[dict] = []
    if not WORKSPACE_MATERIALS.is_dir():
        return out
    try:
        base = WORKSPACE_MATERIALS.resolve()
    except OSError:
        return out
    with db() as conn:
        rows = {
            str(r["workspace_path"]): dict(r)
            for r in conn.execute(
                "SELECT id, name, kind, mime, status, purpose, entities_json,"
                " workspace_path, created_at, updated_at"
                " FROM wb_materials WHERE workspace_path IS NOT NULL AND workspace_path != ''"
            )
        }
    total = 0
    for p in sorted(WORKSPACE_MATERIALS.rglob("*")):
        if p.is_symlink() or not p.is_file() or p.suffix.lower() not in MATERIAL_TEXT_EXT:
            continue
        # 派生文件不进快照：索引与材料说明由本机按确认状态重建，带上远端旧版只会打架
        if p.name == "MATERIALS_INDEX.md" or p.name.endswith("_材料说明.md"):
            continue
        try:
            real = p.resolve()
            if real != base and base not in real.parents:
                continue  # 越界（含软链接解出的目录外真实路径）
            size = p.stat().st_size
        except OSError:
            continue
        if size > MATERIAL_MAX_FILE or total + size > MATERIAL_MAX_TOTAL:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        meta = rows.get(str(p), {})
        out.append({
            "path": p.relative_to(WORKSPACE_MATERIALS).as_posix(),
            "text": text,
            "mtime": int(p.stat().st_mtime),
            "material_id": meta.get("id"),
            "name": meta.get("name") or p.name,
            "kind": meta.get("kind") or "file",
            "mime": meta.get("mime") or "text/plain",
            "status": meta.get("status") or "confirmed",
            "purpose": meta.get("purpose") or "",
            "entities_json": meta.get("entities_json") or "[]",
            "created_at": int(meta.get("created_at") or 0),
            "updated_at": int(meta.get("updated_at") or 0),
        })
        total += size
    return out


def _relative_text_files(root, *, limit_file: int, limit_total: int,
                         exts: tuple[str, ...], extra_names: tuple[str, ...] = (),
                         skip_names: tuple[str, ...] = ()) -> tuple[list[dict], list[str], bool]:
    """收集 root 下的文本文件（跟材料/用户资产共用的一套防越界读逻辑）。

    Args:
        root: 扫描根目录。
        limit_file: 单篇字节上限。
        limit_total: 合计字节上限。
        exts: 参与收集的扩展名（小写，含点）。
        extra_names: 额外按文件名收集的文件（如 .qxc-user 标记）。
        skip_names: 直接跳过的文件名。
    Returns:
        (条目列表[{path, text, mtime}], 跳过名单, 是否因合计上限提前停止)。
        条目 path 一律是相对 root 的 POSIX 路径；软链接、真实落点出界、非 UTF-8 一律跳过。
    """
    out: list[dict] = []
    skipped: list[str] = []
    truncated = False
    base = Path(root)
    if not base.is_dir():
        return out, skipped, truncated
    try:
        base_real = base.resolve()
    except OSError:
        return out, skipped, truncated
    total = 0
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base).as_posix()
        if path.name in skip_names:
            continue
        if path.is_symlink() or not path.is_file():
            if path.is_symlink():
                skipped.append(rel)
            continue
        is_extra = path.name in extra_names
        if not is_extra and path.suffix.lower() not in exts:
            continue
        try:
            real = path.resolve()
            if real != base_real and base_real not in real.parents:
                skipped.append(rel)  # 越界（含软链接解出的目录外真实路径）
                continue
            size = path.stat().st_size
        except OSError:
            skipped.append(rel)
            continue
        if size > limit_file:
            skipped.append(rel)
            continue
        if total + size > limit_total:
            truncated = True
            skipped.append(rel)
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            skipped.append(rel)
            continue
        out.append({"path": rel, "text": text, "mtime": int(path.stat().st_mtime)})
        total += size
    return out, skipped, truncated


def _collect_user_assets() -> tuple[list[dict], list[str]]:
    """收集用户自建资产（data/user-assets/ 下白名单内文本文件 + .qxc-user 标记）。

    导出端与恢复端共用 `_asset_rel_ok()` 白名单（skills/、agents/、report-prompts/、
    overrides/、support-kb/ 及 dev-presets.json），白名单外文件一律跳过不进快照，
    避免出现能导出却在预览/恢复阶段整包被拒的问题。
    """
    raw_items, skipped, _ = _relative_text_files(
        USER_ASSETS_DIR,
        limit_file=USER_ASSET_MAX_FILE,
        limit_total=USER_ASSET_MAX_TOTAL,
        exts=USER_ASSET_TEXT_EXT,
        extra_names=(USER_ASSET_MARKER,),
        skip_names=(".env",),
    )
    items: list[dict] = []
    for item in raw_items:
        rel = item.get("path") or ""
        if _asset_rel_ok(rel):
            items.append(item)
        else:
            skipped.append(rel)
    return items, skipped


def _settings_without_secrets(raw: dict) -> dict:
    """插件设置里只保留非机密标量项（键名像密钥、值不是标量的一律丢弃）。"""
    out: dict = {}
    for key, value in (raw or {}).items():
        name = str(key)
        if _PLUGIN_SECRET_KEY.search(name):
            continue
        if isinstance(value, (dict, list)):
            continue
        if value is not None and not isinstance(value, (str, int, float, bool)):
            continue
        if isinstance(value, str) and len(value) > 500:
            continue
        out[name] = value
    return out


def _collect_plugin_inventory() -> list[dict]:
    """已装插件清单（id / version / enabled / source / level / 非机密 settings）。

    只同步「装了什么」，不同步包体、插件私有数据与密钥；恢复端据此算出
    「快照里有、本机没装」的清单（GET /api/sync/missing-plugins）再去商店补装。
    """
    from ..plugins import installer as plugin_installer
    from ..plugins import registry

    out: list[dict] = []
    for plugin_id in sorted(registry.all_entries()):
        entry = registry.get(plugin_id) or {}
        settings: dict = {}
        try:
            settings = _settings_without_secrets(plugin_installer.get_settings(plugin_id))
        except Exception:  # noqa: BLE001  设置读不出来不能拖垮整包快照
            settings = {}
        out.append({
            "id": plugin_id,
            "name": entry.get("name") or plugin_id,
            "version": entry.get("version") or "",
            "enabled": bool(entry.get("enabled")),
            "source": entry.get("source") or "local",
            "level": int(entry.get("level") or 1),
            "signed": bool(entry.get("signed")),
            "settings": settings,
        })
    return out


def _user_assets_signature() -> str:
    """用户资产变更指纹（路径 + 体积 + mtime），供自动上传判断是否真有变化。"""
    items, _ = _collect_user_assets()
    digest = hashlib.sha256()
    for item in items:
        digest.update(f"{item['path']}:{len(item['text'].encode('utf-8'))}:{item['mtime']}".encode("utf-8"))
    return f"{len(items)}-{digest.hexdigest()[:12]}"


def _plugin_inventory_signature() -> str:
    """插件清单变更指纹（id/版本/启停/设置哈希）。"""
    digest = hashlib.sha256()
    for item in _collect_plugin_inventory():
        settings = json.dumps(item.get("settings") or {}, ensure_ascii=False, sort_keys=True)
        digest.update(f"{item['id']}:{item['version']}:{int(item['enabled'])}:{settings}".encode("utf-8"))
    return digest.hexdigest()[:12]


def build_snapshot() -> dict:
    """汇总本地可同步数据为快照载荷（不含凭据、壁纸、二进制材料）。

    Raises:
        SyncError: 载荷超过体积上限（提示用户先清理会话或记忆）。
    """
    with db() as conn:
        sessions = [dict(r) for r in conn.execute(
            "SELECT id, title, model_main, status, created_at, updated_at"
            " FROM wb_sessions WHERE status != 'deleted'"
        )]
        # 消息只同步未被级联删除会话的可见内容；events_json 含推演过程，保留
        messages = [dict(r) for r in conn.execute(
            "SELECT m.id, m.session_id, m.role, m.content, m.events_json, m.created_at"
            " FROM wb_messages m JOIN wb_sessions s ON s.id = m.session_id"
            " WHERE s.status != 'deleted'"
        )]
        reports = [dict(r) for r in conn.execute(
            "SELECT id, session_id, title, content_md, evidence_json, created_at FROM wb_reports"
        )]
        # 内置快捷指令不随快照上传：每台安装各自种子，同步只会制造重复（内置资产方案 4.4 定版）
        prompts = [dict(r) for r in conn.execute(
            "SELECT id, name, content, source, created_at, updated_at FROM wb_prompts"
            " WHERE COALESCE(source, 'user') != 'builtin'"
        )]
    with_ts = settings_service.get_workbench_settings_with_ts()
    settings = [
        {"key": k, "value": with_ts.get(k, {}).get("value"),
         "updated_at": with_ts.get(k, {}).get("updated_at", 0)}
        for k in SYNCED_SETTING_KEYS
    ]
    memory, memory_mtimes, memory_skipped = _read_memory()
    user_assets, user_assets_skipped = _collect_user_assets()
    payload = {
        "version": SNAPSHOT_VERSION,
        "created_at": int(time.time()),
        "device_id": device_id(),
        "sessions": sessions,
        "messages": messages,
        "reports": reports,
        "prompts": prompts,
        "settings": [s for s in settings if s["value"] is not None],
        "memory": memory,
        "memory_mtimes": memory_mtimes,
        "skipped_memory": memory_skipped,
        # 材料包（文本类）本体：换机后材料引用不再落空；二进制/超大文件仍不同步
        "materials": _collect_materials(),
        # 用户自建资产（文本）+ 已装插件清单：换设备后新设备也能拿到自己的 Skill/角色与插件清单
        "user_assets": user_assets,
        "skipped_user_assets": user_assets_skipped,
        "plugins": _collect_plugin_inventory(),
        # 行来源链（v3 语义，v2 载荷上的附加字段）：本地行最初来自哪台设备的哪个远端 id。
        # 多设备转存（A→C→A）时据此找回原始身份，不再重复补入。
        "origins": _export_origins(sessions, messages, reports, prompts),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_JSON_BYTES:
        raise SyncError(
            f"本地数据超过云同步上限（{len(raw) // 1024 // 1024}MB / {MAX_JSON_BYTES // 1024 // 1024}MB），"
            "请先清理会话或记忆再上传",
            kind="too_large",
        )
    return payload


def _export_origins(sessions: list, messages: list, reports: list, prompts: list) -> dict:
    """从 wb_sync_map 导出每行的来源 (device_id, remote_id)。

    同一行可能有多条映射（先后从两台设备收到）：优先非本机来源，其次任意一条，
    保证导出确定且转存链路不断。
    """
    own = device_id()
    with db() as conn:
        rows = conn.execute(
            "SELECT table_name, device_id, remote_id, local_id FROM wb_sync_map"
        ).fetchall()
    by_local: dict[tuple, list] = {}
    for r in rows:
        by_local.setdefault((r["table_name"], r["local_id"]), []).append(r)

    def _origin(table: str, local_id: int):
        entries = by_local.get((table, local_id)) or []
        if not entries:
            return None
        non_self = [e for e in entries if e["device_id"] != own]
        pick = (non_self or entries)[0]
        return [pick["device_id"], int(pick["remote_id"])]

    out: dict = {}
    for table, items, key in (
        ("sessions", sessions, "id"),
        ("messages", messages, "id"),
        ("reports", reports, "id"),
        ("prompts", prompts, "id"),
    ):
        table_origins = {}
        for item in items:
            origin = _origin(table, int(item[key]))
            if origin:
                table_origins[str(item[key])] = origin
        if table_origins:
            out[table] = table_origins
    return out


def _encode(payload: dict) -> dict:
    """载荷编码：JSON → gzip → （可选 AES-256-GCM 加密）→ base64（远端按文本入库）。

    Raises:
        SyncError: 编码后超过体积上限。
    """
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(raw, 6)
    passphrase = _get_sync_passphrase()
    if passphrase:
        salt = os.urandom(_E2EE_SALT_LEN)
        nonce = os.urandom(_E2EE_NONCE_LEN)
        key = _derive_e2ee_key(passphrase, salt)
        ct = AESGCM(key).encrypt(nonce, gz, _E2EE_MAGIC)
        packed = base64.b64encode(_E2EE_MAGIC + salt + nonce + ct).decode("ascii")
    else:
        packed = base64.b64encode(gz).decode("ascii")
    if len(packed) > MAX_ENCODED_BYTES:
        raise SyncError(f"编码后超过上限（{len(packed) // 1024 // 1024}MB）", kind="too_large")
    return {
        "version": SNAPSHOT_VERSION,
        "device_id": payload.get("device_id"),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "counts": {
            "sessions": len(payload.get("sessions") or []),
            "messages": len(payload.get("messages") or []),
            "reports": len(payload.get("reports") or []),
            "prompts": len(payload.get("prompts") or []),
            "memory_files": len(payload.get("memory") or {}),
            "user_assets": len(payload.get("user_assets") or []),
            "plugins": len(payload.get("plugins") or []),
        },
        "payload": packed,
    }


def _decode(envelope: dict) -> dict:
    """解码远端快照（兼容明文 gzip 与客户端 E2EE 密文），校验 sha256（防传输截断/串包）。

    体积防线（2026-10-05 复验补齐）：编码长度、解压输出均设上限——
    高压缩比载荷（gzip 炸弹）此前可被无界解压。

    Raises:
        SyncError: 结构不合法、缺少或错误加密口令、解码失败、校验和不符或超限。
    """
    packed = envelope.get("payload")
    if not isinstance(packed, str) or not packed:
        raise SyncError("远端快照为空或结构不合法", kind="snapshot_invalid")
    if len(packed) > MAX_ENCODED_BYTES:
        raise SyncError(f"远端快照超过体积上限（{len(packed) // 1024 // 1024}MB / {MAX_ENCODED_BYTES // 1024 // 1024}MB）", kind="snapshot_invalid")
    try:
        blob = base64.b64decode(packed, validate=True)
    except Exception as e:  # noqa: BLE001
        raise SyncError(f"远端快照解码失败：{type(e).__name__}", kind="snapshot_invalid") from e
    if blob.startswith(_E2EE_MAGIC):
        min_len = len(_E2EE_MAGIC) + _E2EE_SALT_LEN + _E2EE_NONCE_LEN + 16
        if len(blob) < min_len:
            raise SyncError("远端加密快照结构不完整", kind="snapshot_invalid")
        passphrase = _get_sync_passphrase()
        if not passphrase:
            raise SyncError(
                "该云端快照已启用端到端加密，请先在本机填写加密口令后再预览或恢复",
                kind="passphrase_required",
            )
        offset = len(_E2EE_MAGIC)
        salt = blob[offset:offset + _E2EE_SALT_LEN]
        offset += _E2EE_SALT_LEN
        nonce = blob[offset:offset + _E2EE_NONCE_LEN]
        ct = blob[offset + _E2EE_NONCE_LEN:]
        key = _derive_e2ee_key(passphrase, salt)
        try:
            blob = AESGCM(key).decrypt(nonce, ct, _E2EE_MAGIC)
        except InvalidTag as e:
            raise SyncError("端到端加密口令不正确，无法解密该云端快照", kind="passphrase_invalid") from e
    # gzip 流式解压，输出超限立即中止（上限与构建侧原始 JSON 上限严格一致——
    # 此前留余量导致 6MiB+1 载荷漏网，复验反例9）
    cap = MAX_JSON_BYTES
    chunks: list[bytes] = []
    total = 0
    try:
        decomp = zlib.decompressobj(31)  # gzip（wbits=16+MAX_WBITS）
        out = decomp.decompress(blob, cap + 1)
        total += len(out)
        chunks.append(out)
        while not decomp.eof and decomp.unconsumed_tail:
            out = decomp.decompress(decomp.unconsumed_tail, cap + 1)
            total += len(out)
            chunks.append(out)
            if total > cap:
                break
        if not decomp.eof:
            chunks.append(decomp.flush())
            total = sum(len(c) for c in chunks)
    except SyncError:
        raise
    except Exception as e:  # noqa: BLE001
        raise SyncError(f"远端快照解码失败：{type(e).__name__}", kind="snapshot_invalid") from e
    if total > cap:
        raise SyncError(
            f"远端快照解压后超过上限（{total // 1024 // 1024}MB / {cap // 1024 // 1024}MB），已放弃恢复",
            kind="snapshot_invalid",
        )
    raw = b"".join(chunks)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise SyncError(f"远端快照解码失败：{type(e).__name__}", kind="snapshot_invalid") from e
    expect = (envelope.get("sha256") or "").strip().lower()
    if expect and hashlib.sha256(raw).hexdigest() != expect:
        raise SyncError("远端快照校验和不符，已放弃恢复（疑似传输损坏）", kind="snapshot_invalid")
    if not isinstance(payload, dict) or payload.get("version") not in _SUPPORTED_VERSIONS:
        ver = payload.get("version") if isinstance(payload, dict) else "?"
        raise SyncError(f"不支持的快照版本：{ver}", kind="snapshot_invalid")
    return payload


# ---------------------------------------------------------------------------
# 统一合并计划：diff（预览）与 apply（落库）共用，保证两边口径永远一致
# ---------------------------------------------------------------------------

def _asset_rel_ok(rel: str) -> bool:
    """用户资产相对路径是否可信（导出、预览、恢复共用同一份白名单）。

    允许：
    - user-assets 顶层单文件：USER_ASSET_SYNC_FILES（当前为 dev-presets.json）；
    - user-assets 子目录：USER_ASSET_SYNC_DIRS（skills/、agents/、report-prompts/、
      overrides/、support-kb/）下任意层级的非隐藏文件（唯一隐藏例外为 `.qxc-user` 标记）。

    拒绝：绝对路径、盘符、反斜杠、空段、`.`/`..` 段、上级目录、白名单外路径与其他隐藏段。
    """
    if not isinstance(rel, str) or not rel or len(rel) > 300:
        return False
    if rel.startswith(("/", "\\")) or "\\" in rel or ":" in rel:
        return False
    parts = rel.split("/")
    for index, part in enumerate(parts):
        if part in ("", ".", ".."):
            return False
        if part.startswith(".") and not (part == USER_ASSET_MARKER and index == len(parts) - 1):
            return False
    if len(parts) == 1:
        return parts[0] in USER_ASSET_SYNC_FILES
    return parts[0] in USER_ASSET_SYNC_DIRS


def _norm_user_assets(raw) -> list[dict]:
    """校验快照里的用户资产（结构 / 路径 / 体积），任何一项不合法即整包拒绝。

    Raises:
        SyncError: kind=snapshot_invalid（路径越界、绝对路径、单篇或合计超限、结构不对）。
    """
    out: list[dict] = []
    if raw in (None, []):
        return out
    if not isinstance(raw, list):
        raise SyncError("快照里的 user_assets 结构不对（应为数组），已拒绝恢复", kind="snapshot_invalid")
    total = 0
    for item in raw:
        if not isinstance(item, dict):
            raise SyncError("快照里的用户资产条目结构不对（应为对象），已拒绝恢复", kind="snapshot_invalid")
        rel = item.get("path")
        text = item.get("text")
        if not isinstance(text, str):
            raise SyncError(f"用户资产 {rel!r} 缺少文本正文，已拒绝恢复", kind="snapshot_invalid")
        if not _asset_rel_ok(rel):
            allowed_desc = "、".join(f"{d}/" for d in USER_ASSET_SYNC_DIRS) + "、" + "、".join(USER_ASSET_SYNC_FILES)
            raise SyncError(
                f"用户资产路径不可信：{rel!r}（只允许 user-assets 内 {allowed_desc} 下的相对路径，"
                "不得含 ..、绝对路径或盘符），已拒绝恢复",
                kind="snapshot_invalid",
            )
        size = len(text.encode("utf-8"))
        if size > USER_ASSET_MAX_FILE:
            raise SyncError(
                f"用户资产 {rel} 单篇 {size // 1024}KB 超过上限 {USER_ASSET_MAX_FILE // 1024}KB，已拒绝恢复",
                kind="snapshot_invalid",
            )
        if total + size > USER_ASSET_MAX_TOTAL:
            raise SyncError(
                f"用户资产合计超过上限 {USER_ASSET_MAX_TOTAL // 1024 // 1024}MB，已拒绝恢复",
                kind="snapshot_invalid",
            )
        total += size
        mtime = item.get("mtime")
        out.append({
            "path": rel,
            "text": text,
            "mtime": int(mtime) if isinstance(mtime, (int, float)) and not isinstance(mtime, bool) else 0,
        })
    return out


def _norm_plugin_inventory(raw) -> list[dict]:
    """校验快照里的插件清单（只做结构清洗，不装任何东西）。

    清单只用于「快照里有、本机没装」的比对与面板展示：恢复时绝不加载或执行其中的内容，
    设置值只保留非机密标量（同上传侧口径，防止有人手工塞密钥进快照）。
    """
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        plugin_id = str(item.get("id") or "").strip()
        if not plugin_id or len(plugin_id) > 64 or "/" in plugin_id or "\\" in plugin_id:
            continue
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", plugin_id):
            continue
        source = str(item.get("source") or "local")
        if source not in ("builtin", "official", "store", "local", "dev"):
            source = "local"
        try:
            level = int(item.get("level") or 1)
        except (TypeError, ValueError):
            level = 1
        out.append({
            "id": plugin_id,
            "name": str(item.get("name") or plugin_id)[:120],
            "version": str(item.get("version") or "")[:32],
            "enabled": bool(item.get("enabled")),
            "source": source,
            "level": level if 1 <= level <= 3 else 1,
            "settings": _settings_without_secrets(item.get("settings") or {}),
        })
    return out


def _normalize_payload(payload: dict) -> dict:
    """把 v1/v2 快照归一化为统一结构，并过滤非法记忆键。"""
    version = int(payload.get("version") or 1)
    snapshot_at = int(payload.get("created_at") or 0)
    device = str(payload.get("device_id") or "unknown-device")

    def _rows(key: str, need_session: bool = False) -> list[dict]:
        out = []
        for r in payload.get(key) or []:
            if not isinstance(r, dict) or not isinstance(r.get("id"), int):
                continue
            if need_session and not isinstance(r.get("session_id"), int):
                continue
            out.append(r)
        return out

    if version >= 2:
        setting_entries = []
        for s in payload.get("settings") or []:
            if (isinstance(s, dict) and s.get("key") in SYNCED_SETTING_KEYS
                    and s.get("value") is not None):
                setting_entries.append({
                    "key": s["key"], "value": s["value"],
                    "updated_at": int(s.get("updated_at") or 0),
                })
    else:
        # v1：设置是 {key: value}，无时间戳 → 以快照时间代替
        setting_entries = [
            {"key": k, "value": v, "updated_at": snapshot_at}
            for k, v in (payload.get("settings") or {}).items()
            if k in SYNCED_SETTING_KEYS and v is not None
        ]

    memory = {
        name: content for name, content in (payload.get("memory") or {}).items()
        if _memory_key_ok(name)
    }
    memory_mtimes = {}
    for name, m in (payload.get("memory_mtimes") or {}).items():
        if _memory_key_ok(name) and isinstance(m, (int, float)) and not isinstance(m, bool):
            memory_mtimes[name] = int(m)

    # 行来源链：{表: {发送方本地id字符串: [来源设备, 来源远端id]}}（旧快照缺省为空）
    origins: dict = {}
    for table, m in (payload.get("origins") or {}).items():
        if table not in ("sessions", "messages", "reports", "prompts") or not isinstance(m, dict):
            continue
        clean = {}
        for local_key, origin in m.items():
            if (isinstance(origin, (list, tuple)) and len(origin) == 2
                    and isinstance(origin[0], str) and isinstance(origin[1], int)
                    and not isinstance(origin[1], bool)):
                clean[str(local_key)] = [origin[0], int(origin[1])]
        if clean:
            origins[table] = clean

    return {
        "version": version,
        "snapshot_at": snapshot_at,
        "device_id": device,
        "sessions": _rows("sessions"),
        "messages": _rows("messages", need_session=True),
        "reports": _rows("reports", need_session=True),
        "prompts": _rows("prompts"),
        "settings": setting_entries,
        "memory": memory,
        "memory_mtimes": memory_mtimes,
        "skipped_memory": payload.get("skipped_memory") or [],
        "materials": payload.get("materials") or [],
        "user_assets": _norm_user_assets(payload.get("user_assets")),
        "plugins": _norm_plugin_inventory(payload.get("plugins")),
        "origins": origins,
    }


def _plan_materials(data: dict) -> tuple[list[dict], dict[int, int], list[str]]:
    """材料落位计划（只读，不写文件/库）。

    返回 (写入计划, 远端材料编号→本地材料编号, 校验问题)。

    跨设备同编号材料在本地已被**不同内容**占用时，另分配新编号与新文件名，
    绝不覆盖本地文件——否则远端正文会被套用本地已确认的用途/实体口径（复现反例）。
    校验（后缀/单篇/合计/路径）全部前置到这里，落库前就拒绝，不再出现
    「库已提交、材料才报错」的半恢复状态。
    """
    items: list[dict] = []
    id_map: dict[int, int] = {}
    problems: list[str] = []
    with db() as conn:
        local = {int(r["id"]): dict(r) for r in conn.execute(
            "SELECT id, name, workspace_path FROM wb_materials"
        )}
    try:
        base = WORKSPACE_MATERIALS.resolve()
    except OSError:
        base = WORKSPACE_MATERIALS
    used_ids = set(local)
    nxt = (max(used_ids) + 1) if used_ids else 1
    total = 0

    for raw in data.get("materials") or []:
        if not isinstance(raw, dict):
            continue
        rel = str(raw.get("path") or "").strip()
        text = raw.get("text")
        if not rel or not isinstance(text, str):
            problems.append(f"{rel or '(未命名材料)'}（缺少正文或路径）")
            continue
        if "/" in rel or "\\" in rel or rel in (".", ".."):
            problems.append(f"{rel}（路径不合法，材料只允许材料目录内的文件名）")
            continue
        ext = Path(rel).suffix.lower()
        if ext not in MATERIAL_TEXT_EXT:
            problems.append(f"{rel}（非文本类材料，不参与同步）")
            continue
        size = len(text.encode("utf-8"))
        if size > MATERIAL_MAX_FILE:
            problems.append(f"{rel}（单篇超过 {MATERIAL_MAX_FILE // 1024}KB）")
            continue
        if total + size > MATERIAL_MAX_TOTAL:
            problems.append(f"{rel}（合计超过 {MATERIAL_MAX_TOTAL // 1024 // 1024}MB）")
            continue
        total += size

        remote_mid = raw.get("material_id")
        if isinstance(remote_mid, bool) or not isinstance(remote_mid, int):
            m = re.match(r"^material_(\d+)\.", rel, re.IGNORECASE)
            remote_mid = int(m.group(1)) if m else None

        action = "add"
        local_id = remote_mid if (remote_mid is not None and remote_mid not in used_ids) else None
        if remote_mid is not None and remote_mid in used_ids:
            row = local[remote_mid]
            local_text = None
            try:
                candidate = Path(row["workspace_path"]) if row.get("workspace_path") else None
                if candidate and candidate.is_file():
                    local_text = candidate.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                local_text = None
            if local_text == text:
                action, local_id = "keep", remote_mid
            else:
                action = "remap"
        if local_id is None:
            local_id = nxt
            nxt += 1
            used_ids.add(local_id)
            if action != "keep":
                action = "remap"
        item = {
            "action": action,
            "rel": rel,
            "text": text,
            "mtime": int(raw.get("mtime") or 0),
            "remote_material_id": remote_mid,
            "local_material_id": local_id,
            "name": raw.get("name") or rel,
            "kind": raw.get("kind") or "file",
            "mime": raw.get("mime") or "text/plain",
            "status": raw.get("status") or "confirmed",
            "purpose": raw.get("purpose") or "",
            "entities_json": raw.get("entities_json") or "[]",
            "created_at": int(raw.get("created_at") or 0),
            "updated_at": int(raw.get("updated_at") or 0),
            "target_rel": f"material_{local_id}{ext or '.txt'}",
        }
        items.append(item)
        if remote_mid is not None:
            id_map[remote_mid] = local_id

    # 目标文件名校验：落点必须在材料目录内且不与「内容不同的既有文件」相撞
    for item in items:
        target = base / item["target_rel"]
        try:
            real = target.resolve()
            if real != base and base not in real.parents:
                problems.append(f"{item['rel']}（目标越界）")
                continue
        except OSError:
            pass
        if item["action"] != "keep" and target.exists() and target.is_file():
            try:
                if target.read_text(encoding="utf-8") != item["text"]:
                    # 已存在的同名文件是别的内容：另起编号，绝不覆盖
                    item["local_material_id"] = nxt
                    item["target_rel"] = f"material_{nxt}{Path(item['target_rel']).suffix}"
                    if item["remote_material_id"] is not None:
                        id_map[item["remote_material_id"]] = nxt
                    nxt += 1
            except (OSError, UnicodeDecodeError):
                pass
    return items, id_map, problems


def _remap_material_refs(text: str | None, id_map: dict[int, int]) -> str:
    """按落位映射改写正文里的材料引用（materials/material_<id>.<ext>）。"""
    value = text or ""
    if not id_map:
        return value

    def _sub(m: re.Match) -> str:
        try:
            rid = int(m.group(1))
        except ValueError:
            return m.group(0)
        local = id_map.get(rid)
        return f"material_{local}.{m.group(2)}" if local is not None else m.group(0)

    return re.sub(r"material_(\d+)\.(txt|csv|json|md)", _sub, value, flags=re.IGNORECASE)


def _plan_merge(payload: dict) -> dict:
    """计算合并计划（只读，不写任何数据）。

    计划条目里的 action：
    - sessions/prompts: add（含 remapped 标记=本地同 id 已被别的数据占用，远端行重映射）
                        / update（远端较新）/ keep（本地较新或相同）
    - messages/reports: add / skip（所属会话不存在）
    - settings:         update / keep（本地较新）/ invalid（远端值不合法，恢复时跳过）
    - memory:           add / update / keep_local / invalid
    """
    data = _normalize_payload(payload)
    snapshot_at = data["snapshot_at"]
    device = data["device_id"]
    plan: dict = {
        "snapshot_at": snapshot_at,
        "device_id": device,
        "sessions": [],
        "messages": [],
        "reports": [],
        "prompts": [],
        "settings": [],
        "memory": [],
        # 材料落位计划（文本类）：跨设备撞号重映射 + 校验前置 + 引用改写映射
        "material_plan": [],
        "material_id_map": {},
        "material_problems": [],
        # 用户自建资产落位计划 + 问题清单（问题非空 => 整次恢复被拒）
        "user_assets": [],
        "user_asset_problems": [],
        # 快照里的插件清单（只用于比对「本机缺哪些」，恢复不装不执行）
        "snapshot_plugins": data["plugins"],
        # 远端 session id -> 本地落位 id；重映射新增的会话落库时才分配新 id，
        # 计划阶段用 "pending" 占位，消息/成果在落库阶段再解析真实落位。
        "session_map": {},
    }

    own = device_id()
    self_restore = (device == own)  # 本机快照回灌：同 id 即同一行，绝不重映射复制

    with db() as conn:
        def _lookup(table: str, key_device: str, key_remote: int):
            """查映射表落位行；映射指向已删行视为未映射。"""
            row = conn.execute(
                "SELECT local_id FROM wb_sync_map WHERE table_name = ? AND device_id = ? AND remote_id = ?",
                (table, key_device, key_remote),
            ).fetchone()
            if not row:
                return None, None
            local = conn.execute(
                f"SELECT * FROM wb_{table} WHERE id = ?", (row["local_id"],)
            ).fetchone()
            return (row["local_id"], local) if local else (None, None)

        def _resolve(table: str, rid: int):
            """行落位三级解析：(发送设备, rid) 映射 → 来源链映射 → 本地同 id。

            返回 (local_id, local_row, remapped)。remapped=True 表示本地同 id 是
            无关数据（跨设备撞号），须另起新行补入；本机快照永不重映射（复验反例1）。
            来源链若指向本机自身（A 的数据经 B 转存又回到 A），等同于本机快照
            回灌——本地同 id 即同一行，不再判撞号（复验反例3：A 未 push 过时
            wb_sync_map 没有 (own,rid) 映射，来源链里 (own, rid) 是唯一线索）。
            """
            local_id, local = _lookup(table, device, rid)
            if local is not None:
                return local_id, local, False
            origin = (data["origins"].get(table) or {}).get(str(rid))
            if origin:
                local_id, local = _lookup(table, origin[0], origin[1])
                if local is not None:
                    return local_id, local, False
            local = conn.execute(f"SELECT * FROM wb_{table} WHERE id = ?", (rid,)).fetchone()
            if local is not None:
                # 来源链回环到本机（origin=(own, rid)）：与 self_restore 同口径，
                # 本地同 id 就是这行本身，重映射会把它复制一份。
                # 此时必须回传 local["id"] 作为落位目标——曾返回 None，
                # 导致「update」拿到 target_id=None，行看起来更新成功其实一行没动（复现反例）。
                origin_self = bool(origin) and origin[0] == own and int(origin[1]) == rid
                return local["id"], local, not (self_restore or origin_self)
            return None, None, False

        def _origin_of(table: str, rid: int):
            return (data["origins"].get(table) or {}).get(str(rid))

        # 会话：落位解析后按较新者胜
        for s in data["sessions"]:
            rid = s["id"]
            local_id, local, remapped = _resolve("sessions", rid)
            remote_updated = int(s.get("updated_at") or 0)
            if remapped:
                action, target = "add", None
            elif local is None:
                action, target = "add", rid
            else:
                target = local_id
                action = "update" if remote_updated > int(local["updated_at"] or 0) else "keep"
            plan["sessions"].append({
                "remote_id": rid, "action": action, "remapped": remapped,
                "target_id": target, "title": s.get("title") or "",
                "remote_updated": remote_updated, "row": s,
                "origin": _origin_of("sessions", rid),
            })
            # 会话映射：add+remapped 落库时才分配新 id，计划阶段用 "pending" 占位
            if action == "add" and remapped:
                plan["session_map"][rid] = "pending"
            elif local is not None:
                plan["session_map"][rid] = local["id"]
            else:
                plan["session_map"][rid] = rid

        # 消息：所属会话无法落位即跳过（与预览同口径，不再外键炸掉）
        for m in data["messages"]:
            mid = m["id"]
            _, local, remapped = _resolve("messages", mid)
            if local is not None and not remapped:
                plan["messages"].append({"remote_id": mid, "action": "skip", "reason": "already_synced",
                                         "origin": _origin_of("messages", mid), "local_id": local["id"]})
                continue
            session_known = plan["session_map"].get(m["session_id"]) is not None
            if not session_known:
                plan["messages"].append({"remote_id": mid, "action": "skip", "reason": "session_missing"})
                continue
            plan["messages"].append({
                "remote_id": mid, "action": "add", "remapped": remapped,
                "target_id": None if remapped else mid, "remote_sid": m["session_id"],
                "row": m, "origin": _origin_of("messages", mid),
            })

        # 成果：同消息口径；所属会话缺失一律跳过（修复孤儿成果外键异常）
        for r in data["reports"]:
            rid = r["id"]
            _, local, remapped = _resolve("reports", rid)
            if local is not None and not remapped:
                plan["reports"].append({"remote_id": rid, "action": "skip", "reason": "already_synced",
                                        "origin": _origin_of("reports", rid), "local_id": local["id"]})
                continue
            session_known = plan["session_map"].get(r["session_id"]) is not None
            if not session_known:
                plan["reports"].append({"remote_id": rid, "action": "skip", "reason": "session_missing"})
                continue
            plan["reports"].append({
                "remote_id": rid, "action": "add", "remapped": remapped,
                "target_id": None if remapped else rid, "remote_sid": r["session_id"],
                "row": r, "origin": _origin_of("reports", rid),
            })

        # Prompt：与会话同口径；内置行防御性跳过（旧版本客户端快照可能携带过内置行）
        for p in data["prompts"]:
            pid = p["id"]
            if (p.get("source") or "user") == "builtin":
                plan["prompts"].append({"remote_id": pid, "action": "skip", "name": p.get("name") or "", "row": p})
                continue
            local_id, local, remapped = _resolve("prompts", pid)
            if local is not None and (local["source"] or "user") == "builtin":
                # 内置快捷指令（本机种子）永远不被快照覆盖：同 id 撞上内置行即跳过，
                # 否则一份构造过的快照就能改写内置 Prompt 的正文（不可信快照防线）。
                plan["prompts"].append({"remote_id": pid, "action": "skip", "reason": "builtin_local",
                                        "name": p.get("name") or "", "row": p})
                continue
            remote_updated = int(p.get("updated_at") or 0)
            if remapped:
                action, target = "add", None
            elif local is None:
                action, target = "add", pid
            else:
                target = local_id
                action = "update" if remote_updated > int(local["updated_at"] or 0) else "keep"
            plan["prompts"].append({
                "remote_id": pid, "action": action, "remapped": remapped,
                "target_id": target, "name": p.get("name") or "",
                "remote_updated": remote_updated, "row": p,
                "origin": _origin_of("prompts", pid),
            })

        # 设置：较新者胜；远端值不合法 → 标记 invalid；落库使用规范化后的值（复验反例7）
        with_ts = settings_service.get_workbench_settings_with_ts()
        for s in data["settings"]:
            key = s["key"]
            remote_ts = int(s.get("updated_at") or 0)
            local_info = with_ts.get(key) or {}
            local_value = str(local_info.get("value") or "")
            local_ts = int(local_info.get("updated_at") or 0)
            try:
                validated = settings_service.validate_workbench_updates({key: s["value"]})
            except settings_service.SettingsError as e:
                plan["settings"].append({"key": key, "action": "invalid", "value": str(s["value"]),
                                         "local_value": local_value, "error": str(e)})
                continue
            canonical = str(validated[key])
            if canonical == local_value:
                plan["settings"].append({"key": key, "action": "keep", "value": canonical,
                                         "local_value": local_value, "remote_ts": remote_ts})
                continue
            if remote_ts > local_ts or not local_value:
                plan["settings"].append({"key": key, "action": "update", "value": canonical,
                                         "local_value": local_value, "remote_ts": remote_ts})
            else:
                plan["settings"].append({"key": key, "action": "keep", "value": canonical,
                                         "local_value": local_value, "remote_ts": remote_ts})

    # 材料落位计划（只读；跨设备撞号重映射 + 校验全部前置，落库前即拒绝非法材料）
    mp, mid_map, mprob = _plan_materials(data)
    plan["material_plan"] = mp
    plan["material_id_map"] = mid_map
    plan["material_problems"] = mprob

    # 记忆：源 mtime 较新者胜；无源时间（v1/未记录）只补缺不覆盖（复验反例4——
    # 快照创建时间不代表内容源修改时间，不能拿来覆盖本地新文件）
    root = settings_service.MEMORY_DIR
    for name, content in data["memory"].items():
        target = root / name
        remote_mtime = data["memory_mtimes"].get(name)
        if not target.exists():
            plan["memory"].append({"name": name, "action": "add", "content": content,
                                   "mtime": remote_mtime or snapshot_at})
        elif remote_mtime is None:
            plan["memory"].append({"name": name, "action": "keep_local", "content": content,
                                   "mtime": None})
        elif remote_mtime > int(target.stat().st_mtime):
            plan["memory"].append({"name": name, "action": "update", "content": content,
                                   "mtime": remote_mtime})
        else:
            plan["memory"].append({"name": name, "action": "keep_local", "content": content,
                                   "mtime": remote_mtime})

    # 用户自建资产：目标必须仍落在 data/user-assets 内；源 mtime 较新者胜，内容相同即保留
    assets, asset_problems = _plan_user_assets(data["user_assets"])
    plan["user_assets"] = assets
    plan["user_asset_problems"] = asset_problems
    plan["memory_content"] = dict(data["memory"])
    return plan


def _safe_user_asset_target(rel: str):
    """用户资产写侧防护：返回目标 Path；越界、父目录是软链、解析失败返回 None。"""
    try:
        root = USER_ASSETS_DIR.resolve()
        target = USER_ASSETS_DIR
        parts = rel.split("/")
        for part in parts:
            target = target / part
            if target.is_symlink():  # 任一段是软链：可能把写入引到目录外
                return None
        resolved = target.resolve()
    except OSError:
        return None
    if resolved != root and root not in resolved.parents:
        return None
    return target


def _plan_user_assets(assets: list[dict]) -> tuple[list[dict], list[str]]:
    """用户资产落位计划（只读）：返回 (条目计划, 问题清单)。

    判定顺序：目标不可信（越界/软链）→ 问题；不存在 → add；内容相同 → keep；
    源 mtime 更新 → update；否则 keep_local（本地更新，不覆盖）。
    重复恢复同一快照时第二次全部落到 keep/keep_local，文件内容不变（幂等）。
    """
    items: list[dict] = []
    problems: list[str] = []
    for asset in assets:
        rel = asset["path"]
        target = _safe_user_asset_target(rel)
        if target is None:
            problems.append(f"{rel}（目标路径越界或父目录是软链接，拒绝写入）")
            continue
        text = asset["text"]
        mtime = int(asset.get("mtime") or 0)
        if not target.exists():
            action = "add"
        else:
            try:
                local_text = target.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                local_text = None
            if local_text == text:
                action = "keep"
            elif mtime > int(target.stat().st_mtime):
                action = "update"
            else:
                action = "keep_local"
        items.append({"path": rel, "text": text, "mtime": mtime,
                      "action": action, "target": target})
    return items, problems

def _remove_tree(path: Path) -> None:
    """删除目录树或单文件（委托 backup_service）。"""
    backup_service.remove_tree(path)


def _write_journal(journal: dict) -> None:
    """原子写恢复 journal（委托 backup_service）。"""
    backup_service.write_journal(RESTORE_JOURNAL, journal)


def _read_journal() -> dict | None:
    """读恢复 journal（委托 backup_service）。"""
    return backup_service.read_journal(RESTORE_JOURNAL)


def _clear_restore_state() -> None:
    """删除 journal 与暂存目录（委托 backup_service）。"""
    backup_service.clear_restore_state(RESTORE_JOURNAL, RESTORE_STAGE_DIR)


def _stage_files(tasks: list[dict]) -> list[dict]:
    """把待写文件写到 .restore-stage/ 下（委托 backup_service）。"""
    return backup_service.stage_text_tasks(RESTORE_STAGE_DIR, tasks)


def _apply_staged_files(journal: dict) -> int:
    """按 journal 逐项把暂存文件 os.replace 到目标位置（委托 backup_service）。"""
    return backup_service.apply_staged_text_tasks(RESTORE_STAGE_DIR, RESTORE_JOURNAL, journal)


def recover_on_startup() -> dict:
    """启动自愈：发现残留恢复 journal 时，续完替换或整批回滚。

    判据是「库内 sync_restore_id 是否等于 journal 的 restore_id」：
    - 一致 ⇒ 领域库那笔事务已提交，只需要把剩余的暂存文件替换到位（续完）；
    - 不一致（或读不到）⇒ 事务没提交，现场未被改动，丢弃暂存与 journal 即可（回滚）。
    两种情况都幂等：恢复过程再被打断，下次启动继续按同一判据处理。

    Returns:
        {"action": "none"|"resumed"|"rolled_back", "moved": int, "restore_id": str|None}
    """
    journal = _read_journal()
    if not journal:
        _remove_tree(RESTORE_STAGE_DIR)
        return {"action": "none", "moved": 0, "restore_id": None}
    restore_id = str(journal.get("restore_id") or "")
    committed = (settings_service.get_workbench_settings().get(KEY_RESTORE_ID) or "").strip()
    if not restore_id or committed != restore_id:
        logger.warning("发现未提交的恢复残留（restore_id 不匹配），已回滚：%s", journal.get("phase"))
        _clear_restore_state()
        return {"action": "rolled_back", "moved": 0, "restore_id": restore_id or None}
    moved = _apply_staged_files(journal)
    _clear_restore_state()
    logger.info("恢复残留已续完：替换 %d 个文件（restore_id=%s）", moved, restore_id[:8])
    return {"action": "resumed", "moved": moved, "restore_id": restore_id}


def _restore_targets(plan: dict) -> tuple[list[dict], list[str]]:
    """汇总本次恢复要写的文件（记忆 / 材料 / 用户资产），并做写前预检。

    Returns:
        (任务列表[{kind,target,text,mtime}], 问题清单)。
        问题清单非空 => 整次恢复被拒（未写入任何数据）。
    """
    tasks: list[dict] = []
    problems: list[str] = []

    for item in plan["memory"]:
        if item["action"] not in ("add", "update"):
            continue
        target = _safe_memory_target(item["name"])
        if target is None:
            problems.append(f"{item['name']}（软链接或越界，拒绝写入）")
            continue
        try:
            _probe_writable(target)
        except OSError as e:
            problems.append(f"{item['name']}（不可写：{e}）")
            continue
        tasks.append({"kind": "memory", "target": target, "text": item["content"],
                      "mtime": item["mtime"] if isinstance(item["mtime"], int) else 0})

    for item in plan["material_plan"]:
        if item["action"] == "keep":
            continue
        tasks.append({"kind": "material", "target": WORKSPACE_MATERIALS / item["target_rel"],
                      "text": item["text"], "mtime": item["mtime"]})

    for item in plan["user_assets"]:
        if item["action"] not in ("add", "update"):
            continue
        tasks.append({"kind": "user-asset", "target": item["target"], "text": item["text"],
                      "mtime": item["mtime"]})
    return tasks, problems


def apply_snapshot(payload: dict, restore_id: str | None = None) -> dict:
    """把远端快照合并进本地库（原子替换版）。

    执行顺序（文档 10.4 第 4 条「恢复原子性」）：
        1. 内存计划：`_plan_merge`（预览与落库同一份计划）；
        2. 写前预检 + 落暂存：全部待写文件先写进 <数据根>/.restore-stage/，现场未动；
        3. 写 journal：记录 stash→目标 与每份 sha256，phase=staged；
        4. phase 改 committing 后再开事务：领域库改动单事务提交，同事务写 sync_restore_id；
        5. 逐项 os.replace 落位（phase=files-pending，每步重写 journal）；
        6. 全部完成才删 journal 与暂存目录。
    中途失败/崩机：见 recover_on_startup()——库已提交就续完替换，未提交就整批回滚。

    Args:
        payload: 解码后的快照载荷。
        restore_id: 本次恢复标识（测试可显式传入；省略时随机生成）。

    Returns:
        合并明细（新增/更新/保留/重映射计数 + 用户资产 + 插件清单比对）。

    Raises:
        SyncError: snapshot_invalid（快照不可信）/ restore_aborted（写前预检失败，未写入任何数据）/
            restore_partial（文件替换阶段失败，重启后由 recover_on_startup 续完）。
    """
    plan = _plan_merge(payload)
    snapshot_at = plan["snapshot_at"]
    device = plan["device_id"]
    now = int(time.time())
    restore_id = restore_id or uuid.uuid4().hex
    result = {
        "sessions_added": 0, "sessions_updated": 0, "sessions_kept": 0, "sessions_remapped": 0,
        "messages_added": 0, "messages_skipped": 0,
        "reports_added": 0, "reports_skipped": 0,
        "prompts_added": 0, "prompts_updated": 0, "prompts_kept": 0, "prompts_remapped": 0,
        "prompts_builtin_skipped": 0,
        "settings_updated": [], "settings_kept": [], "settings_invalid": [],
        "memory": {}, "skipped_memory": plan.get("skipped_memory") or [],
        "materials_added": 0,
        "user_assets": {"added": [], "updated": [], "kept": []},
        "plugins": {"in_snapshot": len(plan.get("snapshot_plugins") or []), "missing": []},
        "restore_id": restore_id,
    }

    # —— 写前预检（记忆/材料/用户资产）：问题一律整体放弃，现场零改动 ——
    if plan["material_problems"]:
        raise SyncError(
            "恢复已放弃（未写入任何数据）——快照中的材料包存在问题："
            + "；".join(plan["material_problems"]),
            kind="restore_aborted",
        )
    if plan["user_asset_problems"]:
        raise SyncError(
            "恢复已放弃（未写入任何数据）——快照中的用户资产存在问题："
            + "；".join(plan["user_asset_problems"]),
            kind="restore_aborted",
        )
    # 目标目录先建好，写前预检才判断得出「可写」而不是「父目录不存在」
    for directory in (settings_service.MEMORY_DIR, WORKSPACE_MATERIALS, USER_ASSETS_DIR):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise SyncError(f"恢复已放弃（未写入任何数据）——目标目录不可建：{directory}（{e}）",
                            kind="restore_aborted") from e
    tasks, problems = _restore_targets(plan)
    if problems:
        raise SyncError("恢复已放弃（未写入任何数据）——待写入文件存在问题：" + "；".join(problems),
                        kind="restore_aborted")

    # —— 2) 落暂存 + 3) 写 journal ——
    journal = {
        "version": 1,
        "restore_id": restore_id,
        "phase": "staged",
        "started_at": now,
        "snapshot_at": snapshot_at,
        "device_id": device,
        "files": [],
    }
    try:
        journal["files"] = _stage_files(tasks)
    except OSError as e:
        _clear_restore_state()
        raise SyncError(f"恢复已放弃（未写入任何数据）——暂存文件写入失败：{e}",
                        kind="restore_aborted") from e
    _write_journal(journal)
    journal["phase"] = "committing"
    _write_journal(journal)

    # —— 4) 领域库单事务提交（材料业务登记也在同一事务里）——
    mat_rows = [{"item": item, "path": str(WORKSPACE_MATERIALS / item["target_rel"])}
                for item in plan["material_plan"] if item["action"] != "keep"]

    try:
        with db() as conn:
            def _prealloc(table: str, items: list) -> None:
                existing = {r["id"] for r in conn.execute(f"SELECT id FROM wb_{table}")}
                explicit = {it["target_id"] for it in items
                            if it["action"] == "add" and not it["remapped"]
                            and isinstance(it.get("target_id"), int)}
                used = existing | explicit
                nxt = (max(used) + 1) if used else 1
                for it in items:
                    if it["action"] == "add" and it["remapped"]:
                        it["alloc_id"] = nxt
                        used.add(nxt)
                        nxt += 1

            _prealloc("sessions", plan["sessions"])
            _prealloc("messages", plan["messages"])
            _prealloc("reports", plan["reports"])
            _prealloc("prompts", plan["prompts"])

            def _reg(table: str, key_device: str, key_remote: int, local_id: int, replace: bool) -> None:
                """登记映射：add 用 REPLACE（落位可能刚分配），其余 IGNORE 不劫持既有来源。"""
                verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
                conn.execute(
                    f"{verb} INTO wb_sync_map (table_name, device_id, remote_id, local_id)"
                    " VALUES (?, ?, ?, ?)",
                    (table, key_device, key_remote, local_id),
                )

            def _reg_item(table: str, item: dict, local_id: int, replace: bool) -> None:
                _reg(table, device, item["remote_id"], local_id, replace)
                origin = item.get("origin")
                if origin:
                    _reg(table, origin[0], int(origin[1]), local_id, False)

            # —— 会话 ——
            for item in plan["sessions"]:
                s, action = item["row"], item["action"]
                if action == "add":
                    # 引擎会话句柄是本机的，恢复时新发一个，避免指向不存在的引擎历史
                    new_id = item.get("alloc_id") or item["target_id"]
                    conn.execute(
                        "INSERT INTO wb_sessions (id, title, dsh_session_id, model_main, status, created_at, updated_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (new_id, item["title"], f"wb-{uuid.uuid4().hex[:12]}", s.get("model_main"),
                         s.get("status") or "active", int(s.get("created_at") or snapshot_at),
                         int(s.get("updated_at") or snapshot_at)),
                    )
                    if item["remapped"]:
                        result["sessions_remapped"] += 1
                    _reg_item("sessions", item, new_id, replace=True)
                    plan["session_map"][item["remote_id"]] = new_id
                    result["sessions_added"] += 1
                elif action == "update":
                    conn.execute(
                        "UPDATE wb_sessions SET title = ?, model_main = ?, status = ?, updated_at = ? WHERE id = ?",
                        (item["title"], s.get("model_main"), s.get("status") or "active",
                         int(s.get("updated_at") or snapshot_at), item["target_id"]),
                    )
                    _reg_item("sessions", item, item["target_id"], replace=False)
                    result["sessions_updated"] += 1
                else:
                    _reg_item("sessions", item, item["target_id"], replace=False)
                    result["sessions_kept"] += 1

            # —— 消息（会话已全部落位，remote_sid 此时解析出真实落位 id）——
            for item in plan["messages"]:
                if item["action"] != "add":
                    result["messages_skipped"] += 1
                    continue
                target_sid = plan["session_map"].get(item["remote_sid"])
                if not isinstance(target_sid, int):
                    result["messages_skipped"] += 1
                    continue
                m = item["row"]
                new_mid = item.get("alloc_id") or item["target_id"]
                conn.execute(
                    "INSERT INTO wb_messages (id, session_id, role, content, events_json, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (new_mid, target_sid, m.get("role") or "assistant",
                     _remap_material_refs(m.get("content"), plan["material_id_map"]),
                     m.get("events_json"), int(m.get("created_at") or snapshot_at)),
                )
                _reg_item("messages", item, new_mid, replace=True)
                result["messages_added"] += 1

            # —— 成果（会话落位同消息口径）——
            for item in plan["reports"]:
                if item["action"] != "add":
                    result["reports_skipped"] += 1
                    continue
                target_sid = plan["session_map"].get(item["remote_sid"])
                if not isinstance(target_sid, int):
                    result["reports_skipped"] += 1
                    continue
                r = item["row"]
                new_rid = item.get("alloc_id") or item["target_id"]
                conn.execute(
                    "INSERT INTO wb_reports (id, session_id, title, content_md, evidence_json, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (new_rid, target_sid, r.get("title") or "",
                     _remap_material_refs(r.get("content_md"), plan["material_id_map"]),
                     r.get("evidence_json"), int(r.get("created_at") or snapshot_at)),
                )
                _reg_item("reports", item, new_rid, replace=True)
                result["reports_added"] += 1

            # —— Prompt ——
            for item in plan["prompts"]:
                p, action = item["row"], item["action"]
                if action == "skip":
                    # 内置快捷指令：本地各自种子，快照既不带也不能覆盖（计入跳过数供面板说明）
                    result["prompts_builtin_skipped"] += 1
                    continue
                if action == "add":
                    new_pid = item.get("alloc_id") or item["target_id"]
                    conn.execute(
                        "INSERT INTO wb_prompts (id, name, content, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                        (new_pid, item["name"], p.get("content") or "",
                         int(p.get("created_at") or snapshot_at), int(p.get("updated_at") or snapshot_at)),
                    )
                    if item["remapped"]:
                        result["prompts_remapped"] += 1
                    _reg_item("prompts", item, new_pid, replace=True)
                    result["prompts_added"] += 1
                elif action == "update":
                    conn.execute(
                        "UPDATE wb_prompts SET name = ?, content = ?, updated_at = ? WHERE id = ?",
                        (item["name"], p.get("content") or "", int(p.get("updated_at") or snapshot_at),
                         item["target_id"]),
                    )
                    _reg_item("prompts", item, item["target_id"], replace=False)
                    result["prompts_updated"] += 1
                else:
                    _reg_item("prompts", item, item["target_id"], replace=False)
                    result["prompts_kept"] += 1

            # —— 材料业务登记（文件已在事务前落盘）：恢复后在材料面板可见，
            #    且重建索引时不会丢条目（旧实现只写文件不登记，重建即抹掉）——
            for row in mat_rows:
                item, path_text = row["item"], row["path"]
                conn.execute(
                    "INSERT INTO wb_materials (id, name, kind, mime, size, path, workspace_path,"
                    " status, purpose, entities_json, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT(id) DO UPDATE SET name = excluded.name, mime = excluded.mime,"
                    " path = excluded.path, workspace_path = excluded.workspace_path,"
                    " status = excluded.status, purpose = excluded.purpose,"
                    " entities_json = excluded.entities_json, updated_at = excluded.updated_at",
                    (item["local_material_id"], item["name"], item["kind"], item["mime"],
                     len(item["text"].encode("utf-8")), path_text, path_text,
                     item["status"], item["purpose"], item["entities_json"],
                     item["created_at"] or snapshot_at, item["updated_at"] or snapshot_at),
                )
                result["materials_added"] += 1

            # —— 设置（计划阶段已校验并规范化，这里直接写；较新者胜）——
            for item in plan["settings"]:
                if item["action"] == "update":
                    conn.execute(
                        "INSERT INTO wb_settings (key, value, updated_at) VALUES (?, ?, ?)"
                        " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                        (item["key"], item["value"], item["remote_ts"] or now),
                    )
                    result["settings_updated"].append(item["key"])
                elif item["action"] == "invalid":
                    result["settings_invalid"].append({"key": item["key"], "error": item.get("error")})
                else:
                    result["settings_kept"].append(item["key"])
            # with db() 退出时统一提交：以上任何一步失败全部回滚，不再留半恢复状态

            # 本次恢复的提交标记：启动自愈据此判断「库已提交 → 续完替换」
            conn.execute(
                "INSERT INTO wb_settings (key, value, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (KEY_RESTORE_ID, restore_id, now),
            )
            # with db() 退出时统一提交：以上任何一步失败全部回滚（现场文件也未替换）

        # —— 5) 一次性替换：暂存 → 目标（同盘 rename）——
        journal["phase"] = "files-pending"
        _write_journal(journal)
        _apply_staged_files(journal)
    except SyncError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.exception("恢复落位失败（journal 已保留，重启后自动续完或回滚）")
        raise SyncError(
            f"恢复中断：{type(e).__name__}。已提交的部分不会回滚，残留 journal 会在下次启动时自动续完"
            "（也可重试一次恢复）",
            kind="restore_partial",
        ) from e

    # —— 6) 收尾：删 journal 与暂存，汇总结果 ——
    _clear_restore_state()

    written = [item["name"] for item in plan["memory"] if item["action"] in ("add", "update")]
    result["memory"] = {"written": written,
                        "skipped": [item["name"] for item in plan["memory"]
                                    if item["action"] not in ("add", "update")],
                        "failed": [],
                        # 记忆里的「待确认」条目：恢复后不自动执行，需用户本人确认
                        "pending_review": _scan_memory_pending(plan.get("memory_content") or {})}
    mat_written = [item["target_rel"] for item in plan["material_plan"] if item["action"] != "keep"]
    result["materials"] = {
        "written": mat_written,
        "kept": [item["rel"] for item in plan["material_plan"] if item["action"] == "keep"],
        "remapped": [f"{item['rel']} → {item['target_rel']}" for item in plan["material_plan"]
                     if item["action"] == "remap"],
        "failed": [],
    }
    for item in plan["user_assets"]:
        if item["action"] == "add":
            result["user_assets"]["added"].append(item["path"])
        elif item["action"] == "update":
            result["user_assets"]["updated"].append(item["path"])
        else:
            result["user_assets"]["kept"].append(item["path"])
    result["plugins"]["missing"] = _missing_from_inventory(plan.get("snapshot_plugins") or [])

    try:
        from .material_service import rebuild_material_index

        rebuild_material_index()
    except Exception:  # noqa: BLE001
        logger.exception("恢复后重建材料索引失败（材料已落盘，可稍后重试）")
    try:
        from . import workshop_service

        workshop_service.ensure_user_assets_ready()
    except Exception:  # noqa: BLE001
        logger.exception("恢复后刷新用户资产目录失败（文件已落盘，可稍后重试）")
    return result


def _missing_from_inventory(inventory: list[dict]) -> list[dict]:
    """快照里有、本机没装的插件清单（按 id 比对 registry，不联网、不安装）。"""
    from ..plugins import registry

    local = registry.all_entries()
    out: list[dict] = []
    for item in inventory or []:
        plugin_id = str(item.get("id") or "")
        if not plugin_id or plugin_id in local:
            continue
        out.append({
            "id": plugin_id,
            "name": item.get("name") or plugin_id,
            "version": item.get("version") or "",
            "level": int(item.get("level") or 1),
            "source": item.get("source") or "local",
            "enabled": bool(item.get("enabled")),
            # L2/L3 需要用户逐个确认权限后才会安装（不自动装）
            "needs_confirmation": int(item.get("level") or 1) >= 2,
        })
    return out


# ---------------------------------------------------------------------------
# 恢复前差异预览（只读，不写库）
# ---------------------------------------------------------------------------

def diff(payload: dict) -> dict:
    """格式化统一合并计划为恢复预览：与 apply_snapshot 执行同一份 _plan_merge。

    只读本地库与记忆目录，不落任何写入；把「本地较新、不会被覆盖」的行单独列为
    conflicts，让用户在恢复前看清会发生什么（预览与落库口径永远一致）。
    """
    plan = _plan_merge(payload)
    out: dict = {
        "snapshot_at": plan["snapshot_at"],
        "device_id": plan["device_id"],
        "sessions": {"add": [], "update": [], "keep_local": []},
        "messages": {"add": 0, "skipped": 0},
        "reports": {"add": 0, "skipped": 0},
        "prompts": {"add": [], "update": [], "keep_local": []},
        "settings": [],
        "memory": {"add": [], "update": [], "keep_local": [], "invalid": [], "pending_review": []},
        "materials": {"add": [], "keep": [], "remapped": [], "invalid": []},
        "user_assets": {"add": [], "update": [], "keep_local": []},
        "plugins": {"in_snapshot": [], "missing": []},
        "conflicts": [],
    }

    for item in plan["sessions"]:
        if item["action"] == "add":
            entry = {"id": item["remote_id"], "title": item["title"] or "未命名推演"}
            if item["remapped"]:
                entry["remapped"] = True
                out["conflicts"].append({
                    "kind": "session", "id": item["remote_id"], "title": entry["title"],
                    "detail": "云端与本地存在同编号的不同数据：恢复后会作为新会话补入，不会覆盖本地",
                })
            out["sessions"]["add"].append(entry)
        elif item["action"] == "update":
            out["sessions"]["update"].append({"id": item["remote_id"], "title": item["title"] or "未命名推演"})
        else:
            title = item["row"].get("title") or ""
            out["sessions"]["keep_local"].append({"id": item["remote_id"], "title": item["title"] or title})
            if title != (item["title"] or ""):
                out["conflicts"].append({
                    "kind": "session", "id": item["remote_id"], "title": item["title"] or title,
                    "detail": "本地版本较新，恢复不会覆盖（本地标题与云端不同）",
                })

    for item in plan["messages"]:
        if item["action"] == "add":
            out["messages"]["add"] += 1
        elif item.get("reason") == "session_missing":
            out["messages"]["skipped"] += 1

    for item in plan["reports"]:
        if item["action"] == "add":
            out["reports"]["add"] += 1
        elif item.get("reason") == "session_missing":
            out["reports"]["skipped"] += 1

    for item in plan["prompts"]:
        if item["action"] == "skip":
            continue  # 内置行不进预览（恢复也不会写入）
        if item["action"] == "add":
            entry = {"id": item["remote_id"], "name": item["name"] or "未命名"}
            if item["remapped"]:
                entry["remapped"] = True
                out["conflicts"].append({
                    "kind": "prompt", "id": item["remote_id"], "title": entry["name"],
                    "detail": "云端与本地存在同编号的不同 Prompt：恢复后会作为新 Prompt 补入，不会覆盖本地",
                })
            out["prompts"]["add"].append(entry)
        elif item["action"] == "update":
            out["prompts"]["update"].append({"id": item["remote_id"], "name": item["name"] or "未命名"})
        else:
            out["prompts"]["keep_local"].append({"id": item["remote_id"], "name": item["name"] or "未命名"})
            if (item["row"].get("name") or "") != (item["name"] or ""):
                out["conflicts"].append({
                    "kind": "prompt", "id": item["remote_id"], "title": item["name"] or "未命名",
                    "detail": "本地版本较新，恢复不会覆盖",
                })

    for item in plan["settings"]:
        if item["action"] == "update":
            out["settings"].append({"key": item["key"], "from": item["local_value"] or "（未设置）", "to": item["value"]})
        elif item["action"] == "invalid":
            out["settings"].append({"key": item["key"], "from": item["local_value"] or "（未设置）", "to": item["value"], "invalid": True})
            out["conflicts"].append({
                "kind": "setting", "id": item["key"], "title": item["key"],
                "detail": f"云端该设置不合法，恢复时将跳过：{item.get('error')}",
            })
        elif item["local_value"] and item["local_value"] != item["value"]:
            out["conflicts"].append({
                "kind": "setting", "id": item["key"], "title": item["key"],
                "detail": f"本地设置较新，恢复不会覆盖（保持 {item['local_value']}）",
            })

    for item in plan["memory"]:
        if item["action"] == "add":
            out["memory"]["add"].append(item["name"])
        elif item["action"] == "update":
            out["memory"]["update"].append(item["name"])
        else:
            out["memory"]["keep_local"].append(item["name"])
            try:
                differs = (settings_service.MEMORY_DIR / item["name"]).read_text(encoding="utf-8").strip() != item["content"].strip()
            except OSError:
                differs = False
            if differs:
                out["conflicts"].append({
                    "kind": "memory", "id": item["name"], "title": item["name"],
                    "detail": "本地文件较新，恢复不会覆盖",
                })

    # 材料包：与 apply 同一份落位计划——预览看得见的（含撞号重映射）就是恢复会做的
    for item in plan["material_plan"]:
        if item["action"] == "keep":
            out["materials"]["keep"].append(item["rel"])
        elif item["action"] == "remap":
            out["materials"]["remapped"].append({"from": item["rel"], "to": item["target_rel"]})
            out["conflicts"].append({
                "kind": "material", "id": item["rel"], "title": item["name"],
                "detail": "本地同编号材料内容不同：恢复后会作为新材料补入，不会覆盖本地文件",
            })
        else:
            out["materials"]["add"].append(item["rel"])
    for problem in plan["material_problems"]:
        out["materials"]["invalid"].append(problem)
        out["conflicts"].append({
            "kind": "material", "id": problem, "title": "材料包校验",
            "detail": f"该校验问题会导致整次恢复被拒绝：{problem}",
        })

    # 用户自建资产：与 apply 同一份落位计划（源 mtime 较新者胜，内容相同即保留）
    for item in plan["user_assets"]:
        if item["action"] == "add":
            out["user_assets"]["add"].append(item["path"])
        elif item["action"] == "update":
            out["user_assets"]["update"].append(item["path"])
        else:
            out["user_assets"]["keep_local"].append(item["path"])
            if item["action"] == "keep_local":
                out["conflicts"].append({
                    "kind": "user_asset", "id": item["path"], "title": item["path"],
                    "detail": "本地这份资产较新或内容不同，恢复不会覆盖",
                })
    for problem in plan["user_asset_problems"]:
        out["conflicts"].append({
            "kind": "user_asset", "id": problem, "title": "用户资产校验",
            "detail": f"该校验问题会导致整次恢复被拒绝：{problem}",
        })

    # 记忆里的「待确认」条目：恢复后不自动执行，预览时先让用户知道
    pending_memory = _scan_memory_pending(plan.get("memory_content") or {})
    if pending_memory:
        out["conflicts"].append({
            "kind": "memory_pending", "id": "pending", "title": "记忆里的待确认项",
            "detail": f"快照中有 {len(pending_memory)} 处标着「待确认」的记忆条目，"
                      "恢复后不会自动执行或落实，仍需用户本人逐条确认",
        })
    out["memory"]["pending_review"] = pending_memory

    # 插件清单：快照里有、本机没装的会列出来（恢复不自动安装，L2/L3 还要逐个确认权限）
    inventory = plan.get("snapshot_plugins") or []
    out["plugins"]["in_snapshot"] = [{"id": i["id"], "version": i.get("version"),
                                      "level": i.get("level")} for i in inventory]
    out["plugins"]["missing"] = _missing_from_inventory(inventory)
    if out["plugins"]["missing"]:
        out["conflicts"].append({
            "kind": "plugin", "id": "missing", "title": "插件清单",
            "detail": f"快照里有 {len(out['plugins']['missing'])} 个插件本机没装，"
                      "恢复后可到「工坊 · 插件」按需补装（不会自动安装）",
        })

    out["summary"] = {
        "added": len(out["sessions"]["add"]) + len(out["prompts"]["add"])
        + out["messages"]["add"] + out["reports"]["add"] + len(out["memory"]["add"])
        + len(out["materials"]["add"]) + len(out["materials"]["remapped"])
        + len(out["user_assets"]["add"]),
        "updated": len(out["sessions"]["update"]) + len(out["prompts"]["update"])
        + len(out["memory"]["update"]) + len(out["user_assets"]["update"])
        + len([s for s in out["settings"] if not s.get("invalid")]),
        "keep_local": len(out["sessions"]["keep_local"]) + len(out["prompts"]["keep_local"])
        + len(out["memory"]["keep_local"]) + len(out["materials"]["keep"])
        + len(out["user_assets"]["keep_local"]),
        "conflicts": len(out["conflicts"]),
    }
    return out


# ---------------------------------------------------------------------------
# 远端交互（上传 / 拉取）
# ---------------------------------------------------------------------------

async def _token() -> str:
    """取可用工作台令牌（自动刷新；授权服务器地址取端点表 auth）；未登录抛 SyncError。"""
    try:
        return await ensure_access(endpoints.get("auth"), AUTH_CLIENT_ID)
    except TokenError as e:
        raise SyncError(str(e), kind="login") from e


async def _cloud_call(method: str, path: str, *, payload=None, timeout: float = 60.0) -> dict:
    """调云服务 /sync 接口并解出 data（网络不可达 => kind=network，非 200 => kind=remote）。

    Args:
        method: HTTP 方法。
        path: /sync 下的子路径（如 /snapshots/latest）。
        payload: POST 的 JSON 体。
        timeout: 单次超时秒数（快照可能几 MB）。
    Returns:
        云服务外壳里的 data（dict）；结构不对时按 remote 处理。
    Raises:
        SyncError: 未登录（login）/ 云端不可达（network）/ 云端拒绝（remote）。
    """
    token = await _token()
    try:
        resp = await endpoints.request(
            "cloud", method, f"{REMOTE_PATH}{path}", base=endpoints.get("cloud"),
            headers={"X-ABV2-Token": token}, json=payload, timeout=timeout,
        )
    except endpoints.EndpointUnreachable as e:
        _record_error(f"{method} 云端失败：{e.last_error}")
        raise SyncError(f"连接 Studio 云服务失败：{e.last_error}", kind="network") from e
    try:
        body = resp.json()
    except Exception as e:  # noqa: BLE001
        raise SyncError(f"Studio 云服务返回异常（HTTP {resp.status_code}）", kind="remote") from e
    if resp.status_code == 404:
        raise SyncError("云端还没有该账号的快照，请先在当前或另一台设备上传", kind="remote_empty")
    if resp.status_code >= 400 or (isinstance(body, dict) and body.get("error")):
        err = body.get("error") if isinstance(body.get("error"), dict) else {}
        code = str(err.get("type") or "")
        msg = str(body.get("msg") or "").strip()
        detail = f"{code} {msg}".strip() or f"HTTP {resp.status_code}"
        _record_error(f"HTTP {resp.status_code}：{detail}")
        raise SyncError(f"Studio 云服务拒绝（HTTP {resp.status_code}）：{detail[:160]}", kind="remote")
    _clear_error()
    data = body.get("data") if isinstance(body, dict) else None
    return data if isinstance(data, dict) else {}


def _guard() -> None:
    """上传/恢复前置校验。"""
    if not sync_enabled():
        raise SyncError("云同步已关闭——请先在「系统设置 → 备份与同步」打开「云端同步」开关", kind="disabled")
    if not linked():
        raise SyncError("尚未绑定球小策账号——请先在「系统设置 → 数据源与账号」登录后再同步", kind="login")


async def push() -> dict:
    """上传本地快照到云端（新增一个版本，云端每账号保留最近 10 个）。

    载荷范围见模块头；上传前仍过 credential_guard（命中 B/C/D 类凭据或高置信密钥特征
    即整包拒绝，不脱敏继续传）。

    Raises:
        SyncError: 未满足前置条件/体积超限/载荷含凭据/远端拒绝。
    """
    _guard()
    payload = build_snapshot()
    from .credential_guard import assert_safe_payload

    try:
        assert_safe_payload(payload)
    except ValueError as exc:
        raise SyncError(str(exc), kind="secret") from None
    # 指纹必须在构建快照之前抓取：旧实现在上传成功后（可能等待数十秒）才计算指纹，
    # 等待期间新增的会话会被算进「已上传」指纹，下次调度误判无变化而漏传（复现反例）。
    signature = local_signature()
    envelope = _encode(payload)
    data = await _cloud_call("POST", "/snapshots", payload=envelope)
    revision = _int_or_none(data.get("rev")) or _int_or_none(data.get("revision")) or 0
    now = int(time.time())
    _record(**{
        KEY_LAST_PUSH_AT: now,
        KEY_LOCAL_REVISION: revision,
        KEY_REMOTE_SEEN: revision,
        KEY_AUTO_SIGNATURE: signature,
    })
    _clear_error()
    # 上传成功后登记「本机行 = (本机设备, 行id)」来源映射：
    # 恢复自己的快照按映射命中 update/keep，不再把自身数据复制一份（复验反例1）；
    # 多设备转存时来源链随 origins 导出，不再断链重复（复验反例2）。
    _register_self_origins()
    return {
        "ok": True,
        "at": now,
        "revision": revision,
        "bytes": envelope["bytes"],
        "counts": envelope["counts"],
        # 云端每个账号保留最近 10 个版本（kept 是保留数，与客户端无关）
        "retention": data.get("kept"),
    }


def _register_self_origins() -> None:
    """把本地全部可同步行登记为「本机来源」映射（幂等，已登记的不覆盖他源记录）。"""
    own = device_id()
    with db() as conn:
        for table, sql in (
            ("sessions", "SELECT id FROM wb_sessions WHERE status != 'deleted'"),
            ("messages", "SELECT id FROM wb_messages"),
            ("reports", "SELECT id FROM wb_reports"),
            ("prompts", "SELECT id FROM wb_prompts"),
        ):
            for row in conn.execute(sql):
                conn.execute(
                    "INSERT INTO wb_sync_map (table_name, device_id, remote_id, local_id)"
                    " SELECT ?, ?, ?, ?"
                    " WHERE NOT EXISTS (SELECT 1 FROM wb_sync_map"
                    "                   WHERE table_name = ? AND device_id = ? AND remote_id = ?)",
                    (table, own, row["id"], row["id"], table, own, row["id"]),
                )
        conn.commit()


async def _fetch_latest(rev: int | None = None) -> tuple[dict, dict]:
    """拉取并解码云端快照（默认最新，可指定 rev），返回 (信封, 载荷)。

    云端信封字段与客户端 `_encode` 一致（version/device_id/sha256/bytes/counts/payload），
    另外多一个 rev（服务端版本号）。

    Args:
        rev: 指定版本号；省略取 latest。

    Raises:
        SyncError: 网络不可达、远端拒绝、无快照或解码失败。
    """
    _guard()
    path = f"/snapshots/{int(rev)}" if rev is not None else "/snapshots/latest"
    data = await _cloud_call("GET", path)
    if not data.get("payload"):
        raise SyncError("云端快照为空或结构不合法（缺 payload）", kind="snapshot_invalid")
    envelope = {**data, "revision": _int_or_none(data.get("rev")) or 0}
    return envelope, _decode(envelope)


async def snapshots() -> dict:
    """云端快照历史（不含 payload）：[{rev, device_id, sha256, bytes, counts, created_at}]。

    Raises:
        SyncError: 未登录/未开启同步/云端不可达。
    """
    _guard()
    data = await _cloud_call("GET", "/snapshots")
    return {"list": data.get("list") or [], "total": int(data.get("total") or 0),
            "endpoint": remote_base()}


async def missing_plugins(rev: int | None = None) -> dict:
    """「快照里有、本机未装」的插件清单（不联网安装，仅比对本机登记表）。

    Args:
        rev: 指定快照版本；省略取云端最新。

    Raises:
        SyncError: 前置条件不满足 / 云端无快照 / 快照不可信。
    """
    envelope, payload = await _fetch_latest(rev)
    inventory = _norm_plugin_inventory(payload.get("plugins"))
    missing = _missing_from_inventory(inventory)
    return {
        "revision": _int_or_none(envelope.get("revision")) or 0,
        "in_snapshot": len(inventory),
        "missing": missing,
        "needs_confirmation": [item["id"] for item in missing if item["needs_confirmation"]],
    }


async def install_missing(ids: list[str] | None = None, confirm: list[str] | None = None) -> dict:
    """从商店逐个补装快照里缺的插件（L2/L3 必须逐个确认，不自动装）。

    Args:
        ids: 要补装的插件 id（省略 = 只处理 L1）。
        confirm: 用户已逐个确认权限的 id（L2/L3 必须出现在这里才会安装）。

    Returns:
        {"installed": [...], "needs_confirmation": [...], "failed": [...]}。
    """
    from ..plugins.errors import PluginError
    from . import store_service

    _guard()
    wanted = {str(i).strip() for i in (ids or []) if str(i).strip()}
    confirmed = {str(i).strip() for i in (confirm or []) if str(i).strip()}
    state = await missing_plugins()
    candidates = [i for i in state["missing"] if not wanted or i["id"] in wanted]
    installed: list[dict] = []
    pending: list[dict] = []
    failed: list[dict] = []
    for item in candidates:
        is_confirmed = item["id"] in confirmed
        if item["needs_confirmation"] and not is_confirmed:
            pending.append({"id": item["id"], "level": item["level"],
                            "reason": "L2/L3 插件需要用户逐个确认权限后才安装"})
            continue
        try:
            # 即使快照自报 level=1，未在 confirm 里显式确认的包一律限制最高免确认等级为 L1，
            # 必须由安装器在验签并解出清单后按真实 level 二次判定。
            entry = await store_service.install_from_cloud(
                item["id"],
                item["version"],
                max_unconfirmed_level=None if is_confirmed else 1,
            )
        except PluginError as e:
            if e.kind == "needs_confirmation":
                real_level = getattr(e, "level", None) or item["level"]
                pending.append({
                    "id": item["id"],
                    "level": real_level,
                    "reason": f"验签后实际为 L{real_level} 插件，需要用户逐个确认权限后才安装",
                })
                continue
            failed.append({"id": item["id"], "reason": f"{type(e).__name__}: {e}"[:200]})
            continue
        except Exception as e:  # noqa: BLE001  单个失败不影响其它插件
            failed.append({"id": item["id"], "reason": f"{type(e).__name__}: {e}"[:200]})
            continue
        installed.append({"id": entry.get("id"), "version": entry.get("version"),
                          "level": entry.get("level")})
    return {"installed": installed, "needs_confirmation": pending, "failed": failed}


# 材料引用形态：materials/material_<id>.<ext>（material_service 生成的工作区副本名）
_MATERIAL_REF_RE = re.compile(r"materials/[A-Za-z0-9_.\-]+\.(?:txt|csv|json|md)", re.IGNORECASE)


def _scan_material_refs(payload: dict) -> dict | None:
    """扫描快照文本里对材料文件的引用（二进制/超大材料不同步，文本材料包已随快照带上）。

    恢复后这些引用在本机没有对应文件；若本机恰有同号材料，还可能指向无关文件。
    预览时如实提示，避免用户以为恢复后材料研究即可用。无引用返回 None。
    """
    seen: list[str] = []
    total = 0
    for table, fields in (
        ("messages", ("content",)),
        ("reports", ("content_md", "title")),
        ("prompts", ("content",)),
        ("sessions", ("title",)),
    ):
        for row in payload.get(table) or []:
            if not isinstance(row, dict):
                continue
            text = " ".join(str(row.get(f) or "") for f in fields)
            for ref in _MATERIAL_REF_RE.findall(text):
                total += 1
                if ref not in seen and len(seen) < 3:
                    seen.append(ref)
    if not total:
        return None
    return {
        "count": total,
        "samples": seen,
        "message": (
            f"快照中有 {total} 处材料文件引用（如 {', '.join(seen)}）。"
            "其中文本类材料包会随快照一并恢复；若引用的是二进制或超大材料（不参与同步），"
            "恢复后本机没有对应文件，需要继续该研究时请在新设备重新上传。"
        ),
    }


async def preview(rev: int | None = None) -> dict:
    """恢复前预览：拉取云端快照并计算差异，不写入本地任何数据。

    Args:
        rev: 要预览的云端版本号；省略取最新（历史版本可用 GET /api/sync/snapshots 查）。

    Raises:
        SyncError: 未满足前置条件/远端无快照/解码失败/快照不可信（路径越界、超限）。
    """
    envelope, payload = await _fetch_latest(rev)
    data = diff(payload)
    data.update({
        "ok": True,
        "revision": _int_or_none(envelope.get("revision")) or 0,
        "counts": envelope.get("counts") or {},
        # 材料引用提示：文本材料包会随快照恢复；二进制/超大件不同步，引用可能落空
        "material_refs": _scan_material_refs(payload),
        # 绑定锚点：确认恢复时回传，防止「预览的是 A 版/当时本地态，落库的是 B 版/新本地态」
        "local_state": local_signature(),
    })
    return data


async def pull(restore: bool = True, expect_revision: int | None = None,
               expect_state: str | None = None, rev: int | None = None) -> dict:
    """拉取云端快照并（可选）合并进本地库；restore=False 时只回预览信息。

    Args:
        restore: True 落库，False 只返回信息。
        expect_revision/expect_state: 预览返回的云端版本号与本地状态指纹；
            确认恢复时回传，云端或本地任一已变化即拒绝执行（复验反例8）。
        rev: 指定要恢复的历史版本号；省略取最新。

    Raises:
        SyncError: 未满足前置条件/远端无快照/解码失败/快照或本地状态已变化。
    """
    envelope, payload = await _fetch_latest(rev if rev is None else int(rev))
    revision = _int_or_none(envelope.get("revision")) or 0
    if restore and expect_revision is not None and revision != int(expect_revision):
        raise SyncError(
            f"云端快照已更新（预览为第 {expect_revision} 版，当前为第 {revision} 版），"
            "请重新比对差异后再恢复",
            kind="restore_conflict",
        )
    if restore and expect_state is not None and local_signature() != expect_state:
        raise SyncError("本地数据自预览后已发生变化，请重新比对差异后再恢复", kind="restore_conflict")
    now = int(time.time())
    result: dict = {
        "ok": True,
        "at": now,
        "revision": revision,
        "device_id": payload.get("device_id"),
        "snapshot_at": payload.get("created_at"),
        "counts": envelope.get("counts") or {},
        "applied": None,
    }
    if restore:
        result["applied"] = apply_snapshot(payload)
        result["local_counts"] = local_counts()
    _record(**{KEY_LAST_PULL_AT: now, KEY_REMOTE_SEEN: revision})
    _clear_error()
    return result
