"""AI 管家专用独立 dsh 引擎适配器（与足球推演 dsh 完全隔离）。

所属：球小策 Studio 后端（app/engine）。
主要职责：
1. 使用独立的 `DSH_OPS_HOME = DATA_DIR / "dsh_ops_home"`、`cwd = STUDIO_ROOT` 与
   运维记忆目录 `DATA_DIR / "ops-memory"`，不挂载 `mcp-football`，不污染足球研究数据；
2. 通过官方扩展点派生 `studio-ops-merged.patch.yml`，把高优先级内置知识库、
   操作模式（默认 `auto_fix` 自动修复，可切换 `confirm`）、保活禁区与硬性凭据红线
   直接注入 `personaPrefix`；
3. 自管理 JSON 会话落盘（`DATA_DIR/ops-sessions/`），即使领域库异常仍可正常运行；
4. 所有发往前端与落盘的文本经过凭据脱敏器 `scrub_secrets()`，严禁泄密。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .. import config as app_config
from . import dsh_runner
from .adapter import EngineEvent
from ..services import ops_kb_service, ops_snapshot_service

logger = logging.getLogger(__name__)

_SECRET_PATTERNS = (
    re.compile(r"sk-(?!your-key-here)[A-Za-z0-9_-]{16,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}"),
)

_MODES = ("auto_fix", "confirm")


def ops_home_dir() -> Path:
    """AI 管家专属 dsh_home（运行时推导，隔离测试可用 QXC_DATA_DIR）。"""
    return Path(app_config.DATA_DIR) / "dsh_ops_home"


def ops_sessions_dir() -> Path:
    """AI 管家独立会话文件目录（不依赖 SQLite workbench.db）。"""
    return Path(app_config.DATA_DIR) / "ops-sessions"


def ops_memory_dir() -> Path:
    """AI 管家独立运维记忆目录（与足球研究 memory 彻底隔离）。"""
    return Path(app_config.DATA_DIR) / "ops-memory"


def ops_settings_file() -> Path:
    """AI 管家模式配置文件（non-secret，存 mode 等运行偏好）。"""
    return Path(app_config.DATA_DIR) / "config" / "ops_butler.json"


def _base_patch_path() -> Path:
    return Path(app_config.ASSETS_DIR) / "patches" / "studio-ops.patch.yml"


def _merged_patch_path(mode: str) -> Path:
    safe_mode = "confirm" if mode == "confirm" else "auto_fix"
    return ops_home_dir() / "patches" / f"studio-ops-{safe_mode}.patch.yml"


def scrub_secrets(text: str) -> str:
    """脱敏输出文本：替换高置信密钥特征与本机机密凭据精确值（含 JSON 转义形式）。"""
    out = str(text or "")
    if not out:
        return out
    for pat in _SECRET_PATTERNS:
        out = pat.sub("***", out)
    try:
        from ..services.credential_guard import _secret_values

        for val in _secret_values():
            if len(val) < 8:
                continue
            if val in out:
                out = out.replace(val, "***")
            escaped = json.dumps(val, ensure_ascii=False)[1:-1]
            if len(escaped) >= 8 and escaped != val and escaped in out:
                out = out.replace(escaped, "***")
    except Exception:  # noqa: BLE001
        pass
    return out


def scrub_obj(value: Any) -> Any:
    """递归脱敏任意结构化对象（str / dict / list / tuple），防止嵌套事件或参数泄漏密钥。"""
    if isinstance(value, str):
        return scrub_secrets(value)
    if isinstance(value, dict):
        return {
            (scrub_secrets(k) if isinstance(k, str) else k): scrub_obj(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [scrub_obj(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub_obj(item) for item in value)
    return value


def _credential_sentinel_paths() -> list[Path]:
    """返回引擎会话运行前后需守护的本机凭据文件路径列表（随配置动态推导）。"""
    studio_root = Path(app_config.STUDIO_ROOT)
    data_root = Path(app_config.DATA_DIR)
    candidates = (
        studio_root / "server" / ".env",
        studio_root / "server" / ".env.build",
        studio_root / "server" / ".env.test",
        data_root / "config" / ".env",
        data_root / "config" / "credentials.env",
    )
    seen: set[str] = set()
    out: list[Path] = []
    for p in candidates:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def snapshot_credential_files() -> list[dict[str, Any]]:
    """在启动引擎会话运行前对本机凭据文件的存在性、哈希与原始字节做只读内存快照（绝不打印或外传）。"""
    snapshots: list[dict[str, Any]] = []
    for path in _credential_sentinel_paths():
        entry: dict[str, Any] = {
            "path": path,
            "is_symlink": False,
            "link_target": "",
            "exists": False,
            "sha256": "",
            "raw_bytes": None,
        }
        try:
            if path.is_symlink():
                entry["is_symlink"] = True
                entry["link_target"] = os.readlink(path)
                resolved = path.resolve()
                if resolved.is_file():
                    raw = resolved.read_bytes()
                    entry["exists"] = True
                    entry["sha256"] = hashlib.sha256(raw).hexdigest()
                    entry["raw_bytes"] = raw
            elif path.is_file():
                raw = path.read_bytes()
                entry["exists"] = True
                entry["sha256"] = hashlib.sha256(raw).hexdigest()
                entry["raw_bytes"] = raw
        except OSError:
            logger.warning("读取凭据文件防篡改基线状态失败：%s", path)
        snapshots.append(entry)
    return snapshots


def _atomic_restore_secret_bytes(target: Path, raw_bytes: bytes) -> None:
    """以 0600 临时文件原子写回凭据原字节（先剥离任何异常软链或目录，防跟随越界）。"""
    if target.is_symlink():
        target.unlink(missing_ok=True)
    elif target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".cred_sentinel_", dir=str(target.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def verify_and_restore_credential_files(
    snapshots: list[dict[str, Any]],
    *,
    caller: str = "engine",
) -> list[str]:
    """核验引擎会话运行后的凭据文件完整性；若被意外修改、删除或新建，立即自动还原并记严重告警。"""
    restored: list[str] = []
    for item in snapshots:
        path: Path = item["path"]
        was_symlink: bool = bool(item["is_symlink"])
        link_target: str = str(item["link_target"] or "")
        existed: bool = bool(item["exists"])
        expect_sha: str = str(item["sha256"] or "")
        raw_bytes: bytes | None = item["raw_bytes"]

        try:
            if was_symlink:
                tampered = False
                if not path.is_symlink() or os.readlink(path) != link_target:
                    if path.is_symlink() or path.is_file():
                        path.unlink(missing_ok=True)
                    elif path.is_dir():
                        shutil.rmtree(path, ignore_errors=True)
                    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    os.symlink(link_target, path)
                    tampered = True
                if existed and raw_bytes is not None:
                    raw_link = Path(link_target)
                    resolved = raw_link.resolve() if raw_link.is_absolute() else (path.parent / raw_link).resolve()
                    cur_ok = (
                        not resolved.is_symlink()
                        and resolved.is_file()
                        and hashlib.sha256(resolved.read_bytes()).hexdigest() == expect_sha
                    )
                    if not cur_ok:
                        _atomic_restore_secret_bytes(resolved, raw_bytes)
                        tampered = True
                if tampered:
                    restored.append(str(path))
                    logger.critical(
                        "安全哨兵严重告警（%s）：检测到凭据文件或其链接在引擎运行期间被篡改或删除，已自动还原：%s",
                        caller,
                        path,
                    )
            elif existed and raw_bytes is not None:
                cur_ok = (
                    not path.is_symlink()
                    and path.is_file()
                    and stat.S_ISREG(path.lstat().st_mode)
                    and hashlib.sha256(path.read_bytes()).hexdigest() == expect_sha
                )
                if not cur_ok:
                    _atomic_restore_secret_bytes(path, raw_bytes)
                    restored.append(str(path))
                    logger.critical(
                        "安全哨兵严重告警（%s）：检测到凭据文件在引擎运行期间被修改或删除，已自动还原：%s",
                        caller,
                        path,
                    )
            else:
                if path.is_symlink() or path.exists():
                    if path.is_dir() and not path.is_symlink():
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        path.unlink(missing_ok=True)
                    restored.append(str(path))
                    logger.critical(
                        "安全哨兵严重告警（%s）：检测到引擎运行期间意外新建凭据文件，已自动清理：%s",
                        caller,
                        path,
                    )
        except OSError:
            logger.exception("安全哨兵自动还原凭据文件失败：%s", path)
    return restored


def get_ops_settings() -> dict[str, Any]:
    """读取 AI 管家配置（默认模式 auto_fix：定位后直接自动修复，每次改前自动打快照）。"""
    fp = ops_settings_file()
    mode = "auto_fix"
    auto_snapshot = True
    try:
        if fp.is_file():
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if data.get("mode") in _MODES:
                    mode = str(data["mode"])
                if "auto_snapshot" in data:
                    auto_snapshot = bool(data["auto_snapshot"])
    except Exception:  # noqa: BLE001
        pass
    return {"mode": mode, "auto_snapshot": auto_snapshot}


def save_ops_settings(*, mode: str | None = None, auto_snapshot: bool | None = None) -> dict[str, Any]:
    """保存 AI 管家模式偏好（0600 非机密配置）。"""
    cur = get_ops_settings()
    if mode is not None:
        if mode not in _MODES:
            raise ValueError("AI 管家模式只支持 auto_fix 或 confirm")
        cur["mode"] = mode
    if auto_snapshot is not None:
        cur["auto_snapshot"] = bool(auto_snapshot)
    fp = ops_settings_file()
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return cur


def _ensure_ops_memory_seed() -> None:
    """初始化 AI 管家独立运维记忆目录（首次为空时写入种子文件）。"""
    mem_dir = ops_memory_dir()
    mem_dir.mkdir(parents=True, exist_ok=True)
    idx = mem_dir / "MEMORY.md"
    if not idx.exists():
        idx.write_text(
            "# 球小策 Studio 运维记忆（AI 管家专用）\n\n"
            "- 本目录记录系统排障、网关适配、环境配置与历史修复结论，与足球研究记忆完全隔离。\n"
            "- 排查前务必先按优先级查阅 `data/user-assets/support-kb/`、`data/remote-kb/` 与 `engine-assets/support-kb/`。\n"
            "- 记录结论时只写文件路径、错误码、现象与已验证根因，严禁写入任何密钥、令牌或凭据原文。\n",
            encoding="utf-8",
        )


def _build_ops_rules_text(mode: str) -> str:
    """构建注入 AI 管家 system prompt 的最高优先级规则与上下文。"""
    kb_block = ops_kb_service.build_priority_kb_prompt_block()
    workflow_block = (
        "## 二、标准化排障工作流（先定位证据，再决定动作）\n"
        "1. **知识库优先**：先读 `INDEX.md` 并定位专题文档正文，优先套用已有标准方案，不凭记忆猜原因。\n"
        "2. **状态与日志取证**：核查 `/api/system/checks`、`/api/system/credentials-check`（仅看键名/来源/报错，不探原值）与最近日志，定位精确报错码与触发路径。\n"
        "3. **代码与契约定位**：通过 `AGENTS.md`、`ai-docs/AI代码地图--功能到文件索引-20261128.md`、`ai-docs/参考--接口与错误码速查-写给编码AI-20261027.md` 锁定受影响模块与调用链，遵守 `QxcRoute` + `QxcError` + `ai_note` 契约。\n"
        "4. **实事求是汇报**：未亲手读过的文件内容、未实际运行通过的命令或测试，严禁声称「已确认」或「已通过」。"
    )
    mode_block = (
        "## 三、当前执行授权模式：直接自动修复（默认已授权）\n"
        "- 用户已授权你在完成取证并确认根因后，**直接做最小化修改并运行必要验证**（如 Python 语法/隔离单测/`npm run build`/`security_audit.py`）。\n"
        "- 修改代码前系统已为你自动创建源码快照（如用户需要，可随时在界面一键回滚）。\n"
        "- 若问题仅属于使用操作、网关参数或数据源设置，按知识库给出清晰步骤即可，禁止无谓改动源码。\n"
        "- 修复收尾用简体中文列出清晰清单：**根因定位 → 修改文件与要点 → 实跑验证命令与结果 → 是否需要重启服务/刷新页面**。"
        if mode == "auto_fix"
        else "## 三、当前执行授权模式：仅排查与给方案（待用户确认再改）\n"
        "- 收到问题后严格只做只读诊断（读知识库、查代码、查日志、跑只读检查），**严禁修改任何源码、配置文件或数据库**。\n"
        "- 输出结构固定为：**已核实证据与日志 → 根因定位 → 分步修改方案与影响范围 → 建议验证命令**，等待用户在下一条消息确认后再动手。"
    )
    safety_block = (
        "## 四、硬性安全红线与工作区定位（绝对不可违背）\n"
        "1. **凭据零接触**：严禁读取、打印、拼接或外发 `server/.env`、`server/.env.build`、`server/.env.test`、`QXC_DATA_DIR/config/.env`、`credentials.env` 或任何密钥/令牌原文；需要修改模型网关密钥或账号配置时，引导用户在界面安全保存。\n"
        "2. **保活与数据禁区**：`server/rescue_guard.py`、`qxc_credentials.py`、`config/env-contract.json` 是系统应急保活与凭据契约核心，除非用户明确指令要求修改它们，否则只读不改；严禁随意删除或覆盖用户的 `workbench.db`、`judgments.db`、材料与研究记忆。\n"
        "3. **项目文件定位**：核心索引读 `ai-docs/AI代码地图--功能到文件索引-20261128.md`、`AGENTS.md` 与 `ai-docs/参考--接口与错误码速查-写给编码AI-20261027.md`；运维长期记忆读/写 `data/ops-memory/MEMORY.md`（若设 `QXC_DATA_DIR` 则在该数据目录下）。\n"
        "4. **改代码必同步与自检**：修改接口/结构后同步更新受影响的 `ai-docs/` 文档（跑 `gen_api_docs.py` / `gen_env_docs.py` 如涉及契约），并执行基础校验（`security_audit.py` / 相关隔离单测 / 前端改动则 `npm run build`）。"
    )
    return "\n\n".join([kb_block, workflow_block, mode_block, safety_block])


def effective_ops_patches(mode: str = "auto_fix") -> tuple[str, ...]:
    """生成并缓存 AI 管家专用派生 patch（随知识库、模式或网关联网配置变更自动重编）。"""
    from .rules_loader import _build_merged_text, web_tool_override_patch

    base = _base_patch_path()
    out: list[str] = []
    if base.is_file():
        safe_mode = "confirm" if mode == "confirm" else "auto_fix"
        merged_file = _merged_patch_path(safe_mode)
        rules_text = _build_ops_rules_text(safe_mode)
        merged = _build_merged_text(base.read_text(encoding="utf-8"), rules_text)
        if merged is None:
            out.append(str(base))
        else:
            merged_file.parent.mkdir(parents=True, exist_ok=True)
            # 仅在内容确实变化时落盘，避免频繁改 mtime
            if not merged_file.is_file() or merged_file.read_text(encoding="utf-8") != merged:
                merged_file.write_text(merged, encoding="utf-8")
            out.append(str(merged_file))
    web_patch = web_tool_override_patch(ops_home_dir() / "patches")
    if web_patch:
        out.append(web_patch)
    return tuple(out)


# ---------------------------------------------------------------------------
# 独立运维会话文件存储（不走 workbench.db，数据库损坏也能修）
# ---------------------------------------------------------------------------

def _session_path(session_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(session_id or ""))
    if not safe_id:
        raise ValueError("会话 ID 不合法")
    return ops_sessions_dir() / f"{safe_id}.json"


def list_ops_sessions(limit: int = 30) -> list[dict[str, Any]]:
    """列出 AI 管家历史会话（最新在前）。"""
    d = ops_sessions_dir()
    if not d.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for p in d.glob("*.json"):
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(obj, dict) or not obj.get("id"):
            continue
        msgs = obj.get("messages") or []
        rows.append({
            "id": obj["id"],
            "title": obj.get("title") or "未命名排障对话",
            "mode": obj.get("mode") or "auto_fix",
            "created_at": int(obj.get("created_at") or 0),
            "updated_at": int(obj.get("updated_at") or 0),
            "message_count": len(msgs),
        })
    rows.sort(key=lambda r: r["updated_at"], reverse=True)
    return rows[:limit]


def create_ops_session(title: str = "", mode: str | None = None) -> dict[str, Any]:
    """新建一条 AI 管家独立会话。"""
    now = int(time.time())
    sid = f"ops-{now}-{uuid.uuid4().hex[:6]}"
    eff_mode = mode if mode in _MODES else get_ops_settings()["mode"]
    session = {
        "id": sid,
        "title": (title or "").strip()[:80] or "新建排障对话",
        "mode": eff_mode,
        "created_at": now,
        "updated_at": now,
        "engine_session_id": sid,
        "messages": [],
    }
    p = _session_path(sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
    return session


def get_ops_session(session_id: str) -> dict[str, Any]:
    """读取单条 AI 管家会话及完整消息记录。"""
    p = _session_path(session_id)
    if not p.is_file():
        raise FileNotFoundError(f"未找到 AI 管家会话：{session_id}")
    return json.loads(p.read_text(encoding="utf-8"))


def save_ops_session(session: dict[str, Any]) -> dict[str, Any]:
    """保存 AI 管家会话到 JSON 文件。"""
    p = _session_path(session["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    session["updated_at"] = int(time.time())
    p.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
    return session


def delete_ops_session(session_id: str) -> bool:
    """删除一条 AI 管家会话文件。"""
    p = _session_path(session_id)
    if not p.is_file():
        return False
    p.unlink()
    return True


def append_ops_message(
    session_id: str,
    *,
    role: str,
    content: str,
    reasoning: str = "",
    events: list[dict] | None = None,
    snapshot_id: str = "",
) -> dict[str, Any]:
    """向 AI 管家会话追加一条已脱敏的消息记录，并在首条用户消息时自动更新标题。"""
    session = get_ops_session(session_id)
    clean_content = scrub_secrets(content)
    clean_reasoning = scrub_secrets(reasoning)
    msg = {
        "id": f"m-{uuid.uuid4().hex[:8]}",
        "role": role,
        "content": clean_content,
        "reasoning": clean_reasoning,
        "events": scrub_obj(events or []),
        "snapshot_id": snapshot_id,
        "created_at": int(time.time()),
    }
    msgs = session.setdefault("messages", [])
    msgs.append(msg)
    if role == "user" and (session.get("title") in ("", "新建排障对话") or len(msgs) == 1):
        first_line = clean_content.strip().splitlines()[0] if clean_content.strip() else "排障对话"
        session["title"] = first_line[:36]
    save_ops_session(session)
    return msg


# ---------------------------------------------------------------------------
# OpsDshAdapter：运维专用 DeepSeekHarness 子进程池
# ---------------------------------------------------------------------------

class _OpsHarnessHolder:
    """AI 管家专用 DeepSeekHarness 持有器（cwd=STUDIO_ROOT，dsh_home=dsh_ops_home）。"""

    def __init__(self, *, mode: str = "auto_fix", max_tokens: int = 32768, timeout: float = 600.0, model_override: str | None = None):
        from deepseek_harness import DeepSeekHarness

        base_url, api_key, model = dsh_runner._load_llm_config(model_override)
        _ensure_ops_memory_seed()
        ops_home = ops_home_dir()
        ops_home.mkdir(parents=True, exist_ok=True)
        studio_root = Path(app_config.STUDIO_ROOT).resolve()
        rt_provider, rt_base_url, provider_patch = dsh_runner.resolve_dsh_runtime_llm(
            base_url,
            api_key,
            model,
            patches_dir=ops_home / "patches",
            max_tokens=max_tokens,
        )
        base_patches = effective_ops_patches(mode)
        patches = (*base_patches, provider_patch) if provider_patch else base_patches

        self._lock = threading.Lock()
        self.model = model
        self.mode = mode
        self.kb_fp = ops_kb_service.kb_fingerprint()
        self.busy = False
        self._reserved = 0
        self.closed = False
        self._resumed: set[str] = set()

        self.harness = DeepSeekHarness(
            dsh_home=str(ops_home),
            cwd=str(studio_root),
            provider=rt_provider,
            model=model,
            base_url=rt_base_url,
            api_key=api_key,
            max_tokens=max_tokens,
            request_timeout_seconds=timeout,
            patches=patches,
            env=dsh_runner._engine_env(),
        )
        self.harness.start()

    @property
    def in_use(self) -> bool:
        return self.busy or self._reserved > 0

    def reserve(self) -> None:
        self._reserved += 1

    def release(self) -> None:
        self._reserved = max(0, self._reserved - 1)

    def run(self, prompt: str, session_id: str, on_notice):
        """在锁保护下同步运行一轮运维 dsh 会话（含凭据防篡改哨兵与崩溃后 resume_session 续接）。"""
        with self._lock:
            if self.closed:
                raise dsh_runner.EngineStopped("AI 管家本次运行已被停止，请重新发送。")
            self.busy = True
            cred_snap = snapshot_credential_files()
            try:
                try:
                    return self._run_settled(prompt, session_id, on_notice)
                except Exception as e:  # noqa: BLE001
                    if "already exists" not in str(e) or session_id in self._resumed:
                        raise
                    self.harness.resume_session(session_id)
                    self._resumed.add(session_id)
                    return self._run_settled(prompt, session_id, on_notice)
            finally:
                verify_and_restore_credential_files(cred_snap, caller="ops_harness")
                self.busy = False

    def _run_settled(self, prompt: str, session_id: str, on_notice):
        # 复用 dsh_runner 已经实测验证过的完整通知树收尾逻辑
        dummy_runner_self = self
        return dsh_runner._HarnessHolder._run_settled(dummy_runner_self, prompt, session_id, on_notice)

    def close(self) -> None:
        self.closed = True
        try:
            self.harness.close()
        except Exception:  # noqa: BLE001
            logger.exception("ops dsh harness close 失败")


class OpsDshAdapter:
    """AI 管家专用引擎适配器（支持热切换模式/知识库刷新/LRU 回收/中止）。"""

    def __init__(self, max_tokens: int = 32768, timeout: float = 600.0, options_provider=None):
        self._max_tokens = max_tokens
        self._timeout = timeout
        self._options_provider = options_provider
        self._holders: dict[str, _OpsHarnessHolder] = {}
        self._last_used: dict[str, float] = {}
        self._guard = threading.Lock()

    def _holder_for(self, engine_sid: str, *, mode: str, model_override: str | None = None) -> _OpsHarnessHolder:
        kb_fp = ops_kb_service.kb_fingerprint()
        opts = self._options_provider() if self._options_provider else {}
        eff_model_arg = (model_override or "").strip() or (opts or {}).get("model")
        _, _, target_model = dsh_runner._load_llm_config(eff_model_arg)
        stale_holder: _OpsHarnessHolder | None = None
        with self._guard:
            holder = self._holders.get(engine_sid)
            if holder is not None and not holder.in_use:
                # 若模式、知识库或当前生效模型改动过，安全重建空闲实例以立刻生效
                if holder.mode != mode or holder.kb_fp != kb_fp or holder.model != target_model:
                    stale_holder = self._holders.pop(engine_sid, None)
                    holder = None
        if stale_holder is not None:
            stale_holder.close()

        with self._guard:
            holder = self._holders.get(engine_sid)
            if holder is None:
                holder = _OpsHarnessHolder(
                    mode=mode,
                    max_tokens=self._max_tokens,
                    timeout=self._timeout,
                    model_override=eff_model_arg,
                )
                self._holders[engine_sid] = holder
            self._last_used[engine_sid] = time.time()
            holder.reserve()
        return holder

    def _discard(self, key: str) -> None:
        with self._guard:
            holder = self._holders.pop(key, None)
            self._last_used.pop(key, None)
        if holder is not None:
            holder.close()

    def reset_instances(self) -> int:
        with self._guard:
            idle = [sid for sid, h in self._holders.items() if not h.in_use]
            victims = [self._holders.pop(sid) for sid in idle]
            for sid in idle:
                self._last_used.pop(sid, None)
        for h in victims:
            h.close()
        return len(victims)

    async def run(
        self,
        session_id: str,
        prompt: str,
        *,
        mode: str = "auto_fix",
        on_event=None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """执行一轮 AI 管家对话（返回 final_response/reasoning/events/usage/snapshot_id）。"""
        session = get_ops_session(session_id)
        engine_sid = session.get("engine_session_id") or session_id
        snapshot_id = ""
        if mode == "auto_fix" and get_ops_settings().get("auto_snapshot", True):
            try:
                snap = await asyncio.to_thread(
                    ops_snapshot_service.create_snapshot,
                    f"AI 管家对话轮次（{session.get('title') or session_id}）前自动快照",
                    mode,
                    session_id,
                )
                snapshot_id = snap["id"]
                if on_event:
                    on_event(EngineEvent(type="notification", data={
                        "kind": "snapshot",
                        "snapshot_id": snapshot_id,
                        "text": f"已创建改前源码快照 {snapshot_id}（可随时回滚）",
                    }))
            except Exception:  # noqa: BLE001
                logger.exception("创建改前快照失败（不阻塞排查）")

        holder = await asyncio.to_thread(self._holder_for, engine_sid, mode=mode, model_override=model)

        run_state: dict = {
            "text_blocks": [],
            "reasoning_blocks": [],
            "tool_events": [],
            "notice_usage": {},
            "seen_msgs": set(),
        }

        def _emit(ev: EngineEvent) -> None:
            if not on_event:
                return
            on_event(ev)

        def _on_notice(n) -> None:
            try:
                payload = getattr(n, "payload", None)
                if not isinstance(payload, dict):
                    return
                ev = payload.get("event", payload)
                if isinstance(ev, dict) and ev.get("type") == "assistant/message":
                    seq = ev.get("seq")
                    sid_of = payload.get("sessionId")
                    if seq is not None and (sid_of, seq) in run_state["seen_msgs"]:
                        return
                    if seq is not None:
                        run_state["seen_msgs"].add((sid_of, seq))
                    is_root = not sid_of or sid_of == engine_sid
                    usage = (ev.get("data") or {}).get("usage")
                    if isinstance(usage, dict):
                        for k, v in usage.items():
                            if not isinstance(v, bool) and isinstance(v, (int, float)):
                                run_state["notice_usage"][k] = run_state["notice_usage"].get(k, 0) + v
                    reason_parts, text_parts = dsh_runner._assistant_blocks(ev)
                    if is_root:
                        for part in reason_parts:
                            clean_part = scrub_secrets(part)
                            run_state["reasoning_blocks"].append(clean_part)
                            _emit(EngineEvent(type="reasoning_delta", data={"text": clean_part}))
                        for block in text_parts:
                            clean_block = scrub_secrets(block)
                            run_state["text_blocks"].append(clean_block)
                            _emit(EngineEvent(type="text_delta", data={"text": clean_block}))
                for formatted in dsh_runner._format_notice(payload):
                    if formatted.type == "tool_call":
                        clean_data = scrub_obj(formatted.data or {})
                        run_state["tool_events"].append({"type": "tool_call", "data": clean_data})
                        _emit(EngineEvent(type="tool_call", data=clean_data))
                    elif formatted.type == "notification":
                        clean_data = scrub_obj(formatted.data or {})
                        _emit(EngineEvent(type="notification", data=clean_data))
            except Exception:  # noqa: BLE001
                logger.exception("ops 事件回调失败")

        cred_snap = snapshot_credential_files()
        round_timeout = dsh_runner._round_timeout(self._timeout)
        run_thread = asyncio.create_task(asyncio.to_thread(holder.run, prompt, engine_sid, _on_notice))
        try:
            try:
                result = await asyncio.wait_for(asyncio.shield(run_thread), timeout=round_timeout)
            except asyncio.TimeoutError as exc:
                self._discard(engine_sid)
                run_thread.add_done_callback(dsh_runner._swallow_task_exc)
                raise RuntimeError(f"AI 管家本轮运行超过 {int(round_timeout)} 秒未结束，已中止。") from exc
            except Exception as exc:  # noqa: BLE001
                self._discard(engine_sid)
                if "already exists" in str(exc):
                    new_esid = f"{session_id}-r{int(time.time())}"
                    session = get_ops_session(session_id)
                    session["engine_session_id"] = new_esid
                    save_ops_session(session)
                    raise dsh_runner.EngineSessionConflict("AI 管家引擎已重置，已切换到新底层会话") from exc
                raise RuntimeError(scrub_secrets(f"AI 管家引擎运行失败：{exc}")) from exc
        finally:
            holder.release()
            restored_creds = verify_and_restore_credential_files(cred_snap, caller="ops_dsh_runner")
            if restored_creds:
                _emit(EngineEvent(type="notification", data={
                    "kind": "security_alert",
                    "text": "安全哨兵检测到本机凭据文件被意外触碰，已自动无损还原。",
                }))

        blocks = [b.strip() for b in run_state["text_blocks"] if b and b.strip()]
        unique: list[str] = []
        for b in blocks:
            if b not in unique:
                unique.append(b)
        final = "\n\n".join(unique).strip() or scrub_secrets((getattr(result, "final_response", "") or "").strip())
        if not final:
            raise RuntimeError("AI 管家未返回有效正文，请重试或查看网关配置")

        reasoning_text = "\n\n".join(p.strip() for p in run_state["reasoning_blocks"] if p and p.strip()).strip()
        root_usage = dsh_runner._extract_usage(getattr(result, "events", []))
        usage = dict(root_usage)
        for k, v in run_state["notice_usage"].items():
            usage[k] = max(usage.get(k, 0), v)

        return {
            "final_response": final,
            "reasoning": reasoning_text,
            "events": run_state["tool_events"],
            "usage": usage,
            "model": holder.model,
            "snapshot_id": snapshot_id,
        }

    async def stop(self, session_id: str) -> None:
        """中止指定 AI 管家会话正在执行的引擎进程。"""
        try:
            session = get_ops_session(session_id)
            esid = session.get("engine_session_id") or session_id
        except FileNotFoundError:
            esid = session_id
        await asyncio.to_thread(self._discard, esid)

    async def close(self) -> None:
        """关闭全部 AI 管家引擎子进程。"""
        with self._guard:
            holders = list(self._holders.values())
            self._holders.clear()
            self._last_used.clear()
        for h in holders:
            h.close()
