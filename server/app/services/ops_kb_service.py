"""AI 管家高优先级三层知识库服务（本机补充 > 云端签名热更 > 随包内置兜底）。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 管理三层排障/运维知识库：
   - user（最高优先）：本机用户可编辑补充库（DATA_DIR/user-assets/support-kb/）；
   - remote（次高优先）：云端 Ed25519 验签后落盘的热更新官方知识库（DATA_DIR/remote-kb/）；
   - official（离线兜底）：随包内置只读库（engine-assets/support-kb/）；
2. 提供严格防路径穿越、文件数与单篇体积校验的读写及原子落盘接口；
3. 生成最高优先级提示词注入块与 mtime/meta 指纹，让运维 dsh 在每轮排查前按优先级检索最新知识库。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .. import config as app_config

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9\u4e00-\u9fff._-]{1,80}\.md$")
REMOTE_KB_MAX_FILES = 50
REMOTE_KB_MAX_BYTES = 256 * 1024
_VALID_SCOPES = ("official", "remote", "user")


def official_kb_dir() -> Path:
    """官方内置只读知识库目录（随 ASSETS_DIR 推导，兼容测试覆盖）。"""
    return Path(app_config.ASSETS_DIR) / "support-kb"


def remote_kb_dir() -> Path:
    """云端热更新知识库目录（随 DATA_DIR 推导，仅接收 Ed25519 验签通过的纯 Markdown 包）。"""
    return Path(app_config.DATA_DIR) / "remote-kb"


def user_kb_dir() -> Path:
    """本机用户补充知识库目录（随 DATA_DIR 迁移，升级软件不被覆盖）。"""
    return Path(app_config.DATA_DIR) / "user-assets" / "support-kb"


def _dir_for_scope(scope: str) -> Path:
    """按分区返回对应目录（调用方需先校验 scope）。"""
    if scope == "official":
        return official_kb_dir()
    if scope == "remote":
        return remote_kb_dir()
    if scope == "user":
        return user_kb_dir()
    raise ValueError("知识库分区只支持 user / remote / official")


def _validate_name(name: str) -> str:
    """校验并返回安全的 `.md` 文件名；非法或含路径分隔符时抛出 ValueError。"""
    raw = str(name or "").strip()
    if raw and not raw.lower().endswith(".md"):
        raw = f"{raw}.md"
    if not raw or "/" in raw or "\\" in raw or ".." in raw or not _SAFE_NAME_RE.match(raw):
        raise ValueError("知识库文件名不合法：只允许字母、数字、中文、点、下划线与短横线（以 .md 结尾）")
    return raw


def _extract_title(text: str, fallback: str) -> str:
    """从 Markdown 正文首行 `# 标题` 提取标题；找不到时回退去后缀文件名。"""
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("#"):
            title = s.lstrip("#").strip()
            if title:
                return title
    return fallback.removesuffix(".md")


def _scan_dir(base_dir: Path, scope: str) -> list[dict[str, Any]]:
    """扫描单个知识库目录内的 `.md` 文档并整理元数据。"""
    if not base_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(base_dir.glob("*.md"), key=lambda p: (0 if p.name == "INDEX.md" else 1, p.name)):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
            stat = path.stat()
        except OSError:
            continue
        items.append({
            "scope": scope,
            "name": path.name,
            "title": _extract_title(text, path.name),
            "readonly": scope != "user",
            "size_bytes": stat.st_size,
            "updated_at": int(stat.st_mtime),
            "preview": " ".join(text.splitlines()[:4])[:140],
        })
    return items


def remote_kb_meta() -> dict[str, Any]:
    """读取云端热更新知识库本地元数据（缺失或损坏时返回默认值）。"""
    meta_file = remote_kb_dir() / "_meta.json"
    default = {
        "kb_version": 0,
        "issued_at": None,
        "updated_at": None,
        "source_url": "",
        "file_count": 0,
    }
    if not meta_file.is_file():
        return default
    try:
        raw = json.loads(meta_file.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "kb_version": int(raw.get("kb_version") or 0),
                "issued_at": raw.get("issued_at") or None,
                "updated_at": int(raw["updated_at"]) if raw.get("updated_at") else None,
                "source_url": str(raw.get("source_url") or ""),
                "file_count": int(raw.get("file_count") or 0),
            }
    except Exception:  # noqa: BLE001
        pass
    return default


def apply_verified_remote_kb(bundle: dict[str, Any], source_url: str = "") -> dict[str, Any]:
    """将已通过 Ed25519 验签的云端知识库包原子落盘到 DATA_DIR/remote-kb/。

    Args:
        bundle: 验签后解析出的载荷（含 kb_version / issued_at / files[]）。
        source_url: 实际拉取来源地址（非机密）。
    Raises:
        ValueError: 包结构非法、文件超限、文件名越权或 sha256 不匹配。
    """
    if not isinstance(bundle, dict):
        raise ValueError("知识库包载荷必须是 JSON 对象")
    kb_version = int(bundle.get("kb_version") or 0)
    local_kb_version = int(remote_kb_meta().get("kb_version") or 0)
    if local_kb_version > 0 and kb_version < local_kb_version:
        raise ValueError(f"云端知识库版本回滚（本地 v{local_kb_version}，收到 v{kb_version}），已拒绝应用")
    files = bundle.get("files")
    if not isinstance(files, list):
        raise ValueError("知识库包缺少 files 数组")
    if len(files) > REMOTE_KB_MAX_FILES:
        raise ValueError(f"云端知识库文件数超限（最多 {REMOTE_KB_MAX_FILES} 篇）")

    validated: list[tuple[str, str, int]] = []
    seen_names: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            raise ValueError("知识库包内存在非法条目")
        safe_name = _validate_name(str(item.get("name") or ""))
        if safe_name in seen_names:
            raise ValueError(f"知识库包内文件名重复：{safe_name}")
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError(f"知识库条目 {safe_name} 正文为空或类型非法")
        raw_bytes = content.encode("utf-8")
        if len(raw_bytes) > REMOTE_KB_MAX_BYTES:
            raise ValueError(f"知识库条目 {safe_name} 超过 256KB 上限")
        expected_sha = str(item.get("sha256") or "").strip().lower()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not expected_sha or expected_sha != actual_sha:
            raise ValueError(f"知识库条目 {safe_name} 的 sha256 校验失败")
        updated_at = int(item.get("updated_at") or 0)
        seen_names.add(safe_name)
        validated.append((safe_name, content.rstrip() + "\n", updated_at))

    target_dir = remote_kb_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = target_dir.parent / f".remote-kb-stage.{os.getpid()}"
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    try:
        for fname, text, mtime in validated:
            fp = stage_dir / fname
            fp.write_text(text, encoding="utf-8")
            if mtime > 0:
                try:
                    os.utime(fp, (mtime, mtime))
                except OSError:
                    pass

        meta_payload = {
            "kb_version": kb_version,
            "issued_at": bundle.get("issued_at") or None,
            "updated_at": int(time.time()),
            "source_url": str(source_url or ""),
            "file_count": len(validated),
        }
        (stage_dir / "_meta.json").write_text(
            json.dumps(meta_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # 删除远端已移除的旧 .md 文件，再把暂存文件逐个原子替换进目标目录
        for old in target_dir.glob("*.md"):
            if old.name not in seen_names:
                old.unlink(missing_ok=True)
        for staged in stage_dir.iterdir():
            os.replace(staged, target_dir / staged.name)
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    return remote_kb_meta()


def list_kb_docs(query: str = "") -> dict[str, Any]:
    """列出本机补充、云端热更与官方内置三层知识库文档（支持关键词模糊过滤）。"""
    q = (query or "").strip().lower()
    official = _scan_dir(official_kb_dir(), "official")
    remote = _scan_dir(remote_kb_dir(), "remote")
    user = _scan_dir(user_kb_dir(), "user")

    def _match(item: dict[str, Any], directory: Path) -> bool:
        if not q:
            return True
        hay = f"{item['name']} {item['title']} {item['preview']}".lower()
        if q in hay:
            return True
        try:
            content = (directory / item["name"]).read_text(encoding="utf-8").lower()
            return q in content
        except OSError:
            return False

    official_filtered = [it for it in official if _match(it, official_kb_dir())]
    remote_filtered = [it for it in remote if _match(it, remote_kb_dir())]
    user_filtered = [it for it in user if _match(it, user_kb_dir())]
    return {
        "official": official_filtered,
        "remote": remote_filtered,
        "user": user_filtered,
        "official_count": len(official),
        "remote_count": len(remote),
        "user_count": len(user),
        "remote_meta": remote_kb_meta(),
    }


def read_kb_doc(scope: str, name: str) -> dict[str, Any]:
    """读取单篇知识库文档全文；不存在或越权时抛出 FileNotFoundError / ValueError。"""
    sc = (scope or "").strip().lower()
    if sc not in _VALID_SCOPES:
        raise ValueError("知识库分区只支持 user、remote 或 official")
    safe_name = _validate_name(name)
    base_dir = _dir_for_scope(sc).resolve()
    target = (base_dir / safe_name).resolve()
    try:
        target.relative_to(base_dir)
    except ValueError as exc:
        raise ValueError("禁止读取知识库目录以外的文件") from exc
    if not target.is_file():
        raise FileNotFoundError(f"未找到知识库文档：{sc}/{safe_name}")
    text = target.read_text(encoding="utf-8")
    stat = target.stat()
    return {
        "scope": sc,
        "name": safe_name,
        "title": _extract_title(text, safe_name),
        "readonly": sc != "user",
        "size_bytes": stat.st_size,
        "updated_at": int(stat.st_mtime),
        "content": text,
    }


def save_user_kb_doc(name: str, content: str) -> dict[str, Any]:
    """新建或更新本机补充知识库文档（官方内置与云端热更只读库永不改写）。"""
    safe_name = _validate_name(name)
    text = str(content or "")
    if not text.strip():
        raise ValueError("知识库正文不能为空")
    base_dir = user_kb_dir()
    base_dir.mkdir(parents=True, exist_ok=True)
    target = base_dir / safe_name
    tmp = base_dir / f".{safe_name}.{os.getpid()}.tmp"
    tmp.write_text(text.rstrip() + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return read_kb_doc("user", safe_name)


def delete_user_kb_doc(name: str) -> bool:
    """删除本机补充知识库文档（官方库与云端库禁止通过本接口删除）。"""
    safe_name = _validate_name(name)
    target = user_kb_dir() / safe_name
    if not target.is_file():
        return False
    target.unlink()
    return True


def kb_fingerprint() -> tuple:
    """返回三层知识库全部 `.md` 与云端 `_meta.json` 的修改时间指纹，用于派生 patch 失效判定。"""
    rows: list[tuple[str, str, float]] = []
    for scope, d in (
        ("user", user_kb_dir()),
        ("remote", remote_kb_dir()),
        ("official", official_kb_dir()),
    ):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.md")):
            try:
                rows.append((scope, p.name, p.stat().st_mtime))
            except OSError:
                continue
    meta_fp = remote_kb_dir() / "_meta.json"
    if meta_fp.is_file():
        try:
            rows.append(("remote", "_meta.json", meta_fp.stat().st_mtime))
        except OSError:
            pass
    return tuple(rows)


def build_priority_kb_prompt_block() -> str:
    """组装供运维 AI 管家使用的三层最高优先级知识库规则与索引段。"""
    lines: list[str] = [
        "## 一、最高优先级：三层排障知识库强制检索纪律",
        "1. 收到任何报错、使用咨询或排障请求时，**第一步必须对照下方索引定位知识库文档，并使用读取工具先读正文**，严格按知识库结论作答或修复。",
        "2. 命中知识库已有方案时，必须优先按知识库标准步骤解决，不得跳过知识库凭训练记忆或猜测乱改代码。",
        "3. 三层优先级固定为：**本机用户补充（`data/user-assets/support-kb/`） > 云端热更官方知识库（`data/remote-kb/`） > 随包内置兜底知识库（`engine-assets/support-kb/`）**；同名文档一律以高优先级版本为准。",
    ]

    user_items = _scan_dir(user_kb_dir(), "user")
    if user_items:
        lines.append("\n### 第一优先：本机补充知识库（`data/user-assets/support-kb/`）")
        for item in user_items:
            lines.append(f"- `data/user-assets/support-kb/{item['name']}`：{item['title']}")

    remote_items = _scan_dir(remote_kb_dir(), "remote")
    if remote_items:
        meta = remote_kb_meta()
        ver_text = f"v{meta['kb_version']}" if meta.get("kb_version") else "已签名"
        lines.append(f"\n### 第二优先：云端热更官方知识库（`data/remote-kb/`，{ver_text}，优先覆盖随包同名旧条目）")
        remote_index = remote_kb_dir() / "INDEX.md"
        if remote_index.is_file():
            try:
                r_idx = remote_index.read_text(encoding="utf-8").strip()
                if r_idx:
                    lines.append("（云端热更索引 `data/remote-kb/INDEX.md`）\n" + r_idx)
            except OSError:
                pass
        for item in remote_items:
            lines.append(f"- `data/remote-kb/{item['name']}`：{item['title']}")

    index_file = official_kb_dir() / "INDEX.md"
    if index_file.is_file():
        try:
            idx_text = index_file.read_text(encoding="utf-8").strip()
            if idx_text:
                lines.append("\n### 第三优先：随包内置官方知识库索引（`engine-assets/support-kb/INDEX.md`）\n" + idx_text)
        except OSError:
            pass

    return "\n".join(lines).strip()
