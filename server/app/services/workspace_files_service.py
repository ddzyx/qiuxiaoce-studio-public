"""工作区与项目文件只读浏览、预览及安全下载服务。

所属模块：server/app/services/workspace_files_service.py
主要职责：
- 提供推演工作区（data/workspace）产出文档、情报材料、记忆等文件的安全枚举与内容预览；
- 同时支持二开工作台 / AI 管家以 repo 作用域安全预览仓库公开源码与文档；
- 严格拦截路径穿越、工作区外符号链接、凭据文件（.env / credentials.env / llm.json / *.key）
  与内部运行数据库/私有目录（.git / .dsh / .zcode / .agents / local / data/config 等）；
- 对外提供安全下载解析：仅允许光栅图片内联预览，HTML / SVG 等可执行类型强制按附件下载。
"""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from urllib.parse import quote, unquote

from .. import config as cfg
from . import docs_drawer_service

# 最大在线预览文本字节数（2 MiB），避免超大文件拖垮前后端
MAX_PREVIEW_BYTES = 2 * 1024 * 1024

# 工作区顶层分类映射
_CATEGORY_LABELS: dict[str, str] = {
    "artifacts": "研究产物",
    "materials": "情报材料",
    "memory": "长期记忆",
    "data-model": "数据字典",
    "agent-roles": "角色档案",
}

# 禁止在任意目录段出现的敏感或内部目录名（小写比对，作为白名单之外的纵深防线）
_FORBIDDEN_DIRS: set[str] = {
    ".git",
    ".zcode",
    ".dsh",
    ".agents",
    "local",
    "docs",
    "logs",
    "cloud",
    "dist-release",
    "node_modules",
    ".venv",
    ".venv-build",
    "__pycache__",
    "dsh_home",
    "dsh_ops_home",
    "dsh_dev_home",
}

# repo 作用域允许预览/下载的公开源码与文档白名单（默认拒绝所有未列出的目录和顶层文件）
_REPO_ALLOWED_TOP_DIRS: set[str] = {
    "web",
    "server",
    "mcp-football",
    "engine-assets",
    "judgments",
    "ledger",
    "scripts",
    "plugin-sdk",
    "plugin-templates",
    "ai-docs",
    "tests-plugin-sdk",
    "config",
}

_REPO_ALLOWED_ROOT_FILES: set[str] = {
    "agents.md",
    "readme.md",
    "contributing.md",
    "changelog.md",
    "upgrading.md",
    "license",
    "third_party_notices.md",
    "version",
    "qxc_credentials.py",
    "qxc_credit_log.py",
    "qxc_football_store.py",
    "rescue.html",
    "start.sh",
    "start.bat",
    "update.sh",
    "update.bat",
    ".gitignore",
}

# 禁止访问的敏感文件精确名或模式（小写比对）
_FORBIDDEN_FILENAMES: set[str] = {
    "credentials.env",
    "llm.json",
    "privacy.json",
    "endpoints.json",
    "legal-consent.json",
    "remote-config.json",
    "update-state.json",
}

_FORBIDDEN_SUFFIXES: tuple[str, ...] = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".db",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
)

# 仅允许这些光栅图片格式以 inline 方式返回，禁止 SVG/HTML/JS 同源内联执行
_INLINE_IMAGE_MIMES: set[str] = {
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
}

_CODE_EXTS: set[str] = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".vue", ".css", ".scss", ".html", ".htm",
    ".yml", ".yaml", ".sql", ".sh", ".bash", ".toml", ".xml", ".ini", ".conf",
}

# 剥离尾随行号锚点（如 #L10-L20、#L12、:42、:42:10）
_LINE_SUFFIX_RE = re.compile(r"(?:#L\d+(?:-L?\d+)?|:\d+(?::\d+)?)$", re.IGNORECASE)


class WorkspaceFileError(Exception):
    """工作区文件访问业务错误，映射到统一契约错误码。"""

    def __init__(self, kind: str, message: str, path: str = ""):
        self.kind = kind  # invalid | forbidden | not_found
        self.path = path
        super().__init__(message)


def _normalize_raw_path(raw: str) -> str:
    """规范化前端传入的文件引用路径：清理引号/反引号/file:// 前缀/行号与误粘标点。"""
    s = (raw or "").strip()
    if not s:
        return ""
    if (s.startswith("`") and s.endswith("`")) or (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        s = s[1:-1].strip()
    if s.lower().startswith("file://"):
        s = unquote(s[7:])
        # file:///C:/... 兼容
        if re.match(r"^/[A-Za-z]:/", s):
            s = s[1:]
    # 剥离尾部常见中英文句尾标点（避免正文误连带）
    s = s.rstrip(".,;。，；、)）]】》>\"'`")
    s = _LINE_SUFFIX_RE.sub("", s)
    s = s.replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    return s


def _is_forbidden_parts(parts: tuple[str, ...], scope: str) -> bool:
    """判定路径组成部分是否命中凭据、数据库或私有目录黑名单。"""
    if not parts:
        return True
    lower_parts = [p.lower() for p in parts]
    filename = lower_parts[-1]

    # 1. 敏感文件名与后缀
    if filename in _FORBIDDEN_FILENAMES:
        return True
    if filename == ".env" or (filename.startswith(".env.") and filename != ".env.example"):
        return True
    if any(filename.endswith(suf) for suf in _FORBIDDEN_SUFFIXES):
        return True

    # 2. 任意目录段命中禁用目录
    dir_parts = lower_parts[:-1]
    if any(seg in _FORBIDDEN_DIRS for seg in dir_parts):
        return True

    # 3. config 目录处理：data/config 一律禁止；repo 根 config 只放行公开契约文件（禁止包含敏感配置的其它文件）
    if "config" in dir_parts:
        if scope == "workspace":
            return True
        if not (len(lower_parts) == 2 and lower_parts[0] == "config" and filename == "env-contract.json"):
            return True

    # 4. repo 作用域实行显式公开路径白名单：仅允许受控公开代码/文档目录与公开根文件，
    #    未列出的私有目录（如 docs/、logs/、local/、cloud/、自定义数据根等）默认一律拒绝
    if scope == "repo":
        if len(lower_parts) == 1:
            if filename not in _REPO_ALLOWED_ROOT_FILES:
                return True
        elif lower_parts[0] not in _REPO_ALLOWED_TOP_DIRS:
            return True

    return False


def _resolve_safe_file(raw_path: str, scope: str = "workspace") -> tuple[Path, str, str]:
    """校验并解析目标文件的真实路径，返回 (resolved_path, rel_posix, effective_scope)。"""
    norm_scope = "repo" if scope == "repo" else "workspace"
    cleaned = _normalize_raw_path(raw_path)
    if not cleaned:
        raise WorkspaceFileError("invalid", "文件路径不能为空", raw_path)

    ws_root = Path(cfg.WORKSPACE_DIR).resolve()
    data_root = Path(cfg.DATA_DIR).resolve()
    repo_root = Path(cfg.STUDIO_ROOT).resolve()

    # 若传入绝对路径，先判断它是否落在允许作用域根内
    p_obj = Path(cleaned)
    if p_obj.is_absolute():
        try:
            cand_abs = p_obj.resolve()
        except OSError as e:
            raise WorkspaceFileError("invalid", f"无法解析路径：{e}", cleaned) from e
        if cand_abs.is_relative_to(ws_root):
            rel = cand_abs.relative_to(ws_root).as_posix()
            effective_scope = "workspace"
            root = ws_root
        elif cand_abs.is_relative_to(data_root):
            raise WorkspaceFileError("forbidden", "禁止访问工作区之外的运行数据目录", cleaned)
        elif norm_scope == "repo" and cand_abs.is_relative_to(repo_root):
            rel = cand_abs.relative_to(repo_root).as_posix()
            effective_scope = "repo"
            root = repo_root
        else:
            raise WorkspaceFileError("forbidden", "目标路径超出允许访问的工作区范围", cleaned)
    else:
        rel = cleaned.lstrip("/")
        effective_scope = norm_scope
        root = ws_root if effective_scope == "workspace" else repo_root
        if effective_scope == "workspace":
            if rel.startswith("data/workspace/"):
                rel = rel[len("data/workspace/"):]
            elif rel.startswith("workspace/"):
                rel = rel[len("workspace/"):]
        elif rel.startswith("data/workspace/"):
            # repo 作用域点到 data/workspace/... 时统一切到 workspace 根校验，与 workspace 行为一致
            sub_rel = rel[len("data/workspace/"):]
            if sub_rel:
                rel = sub_rel
                effective_scope = "workspace"
                root = ws_root

    if not rel or rel in (".", ".."):
        raise WorkspaceFileError("invalid", "文件路径不能指向根目录", cleaned)

    # 先对逻辑相对路径本身检查一次黑名单（阻断未存在的 .env / local/ 探针也明确报 forbidden）
    raw_parts = tuple(p for p in rel.split("/") if p and p != ".")
    if any(p == ".." for p in raw_parts):
        # 检查是否试图通过 .. 越出根目录或进入黑名单目录
        raw_joined = Path(root, *raw_parts)
        try:
            resolved_probe = raw_joined.resolve()
        except OSError as e:
            raise WorkspaceFileError("invalid", f"路径非法：{e}", rel) from e
        if not resolved_probe.is_relative_to(root):
            raise WorkspaceFileError("forbidden", "禁止访问工作区之外的文件", rel)
        rel = resolved_probe.relative_to(root).as_posix()
        raw_parts = tuple(p for p in rel.split("/") if p)

    if _is_forbidden_parts(raw_parts, effective_scope):
        raise WorkspaceFileError("forbidden", "该文件或目录受安全保护，不允许读取或下载", rel)

    try:
        candidate = (root / rel).resolve()
    except OSError as e:
        raise WorkspaceFileError("invalid", f"路径非法：{e}", rel) from e

    if not candidate.is_relative_to(root):
        raise WorkspaceFileError("forbidden", "禁止通过符号链接访问工作区之外的文件", rel)

    # 无论 QXC_DATA_DIR 配置在仓库内哪个自定义目录，只要落入数据根且不在 workspace 内即拒绝
    if effective_scope == "repo" and candidate.is_relative_to(data_root) and not candidate.is_relative_to(ws_root):
        raise WorkspaceFileError("forbidden", "该文件位于运行数据目录内，不允许读取或下载", rel)

    rel_resolved = candidate.relative_to(root).as_posix()
    resolved_parts = tuple(p for p in rel_resolved.split("/") if p)
    if _is_forbidden_parts(resolved_parts, effective_scope):
        raise WorkspaceFileError("forbidden", "该文件或目录受安全保护，不允许读取或下载", rel_resolved)

    if not candidate.exists():
        raise WorkspaceFileError("not_found", f"文件不存在：{rel_resolved}", rel_resolved)
    if candidate.is_dir():
        raise WorkspaceFileError("invalid", f"目标路径是目录而非文件：{rel_resolved}", rel_resolved)
    if not candidate.is_file():
        raise WorkspaceFileError("not_found", f"不可读取的文件类型：{rel_resolved}", rel_resolved)

    return candidate, rel_resolved, effective_scope


def _classify_path(rel_posix: str, scope: str) -> tuple[str, str]:
    """根据相对路径划分分类 id 与中文分类名。"""
    top = rel_posix.split("/", 1)[0] if "/" in rel_posix else ""
    if scope == "workspace":
        label = _CATEGORY_LABELS.get(top)
        if label:
            return top, label
        return "other", "其他文件"
    return (top or "root"), (top or "根目录")


def _detect_kind_and_mime(path: Path) -> tuple[str, str]:
    """识别文件预览类型（markdown/json/csv/image/code/text/binary）与 MIME。"""
    ext = path.suffix.lower()
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        if ext in (".md", ".markdown"):
            mime = "text/markdown"
        elif ext == ".json":
            mime = "application/json"
        elif ext in (".csv", ".tsv"):
            mime = "text/csv"
        elif ext == ".webp":
            mime = "image/webp"
        else:
            mime = "application/octet-stream"

    if ext in (".md", ".markdown"):
        return "markdown", "text/markdown; charset=utf-8"
    if ext == ".json":
        return "json", "application/json; charset=utf-8"
    if ext in (".csv", ".tsv"):
        return "csv", "text/csv; charset=utf-8"
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp") or mime in _INLINE_IMAGE_MIMES:
        return "image", mime
    if ext in _CODE_EXTS:
        return "code", "text/plain; charset=utf-8"
    if ext in (".txt", ".log", ".env.example") or (mime.startswith("text/") and ext != ".svg"):
        return "text", "text/plain; charset=utf-8"
    return "binary", mime


def _build_download_url(rel_path: str, scope: str, inline: bool = False) -> str:
    """构造下载接口相对地址（前端经 apiUrl() 自动拼接部署前缀）。"""
    url = f"/api/system/workspace-files/download?path={quote(rel_path)}&scope={quote(scope)}"
    if inline:
        url += "&inline=1"
    return url


def list_workspace_files(category: str = "", q: str = "", limit: int = 200) -> dict:
    """枚举工作区（data/workspace）内可浏览的文件列表，按修改时间倒序返回。

    Args:
        category: 可选分类过滤（artifacts / materials / memory / data-model / agent-roles / other）。
        q: 可选文件名或路径关键字（大小写不敏感）。
        limit: 最大返回条目数（上限 500）。
    """
    ws_root = Path(cfg.WORKSPACE_DIR).resolve()
    cat_filter = (category or "").strip().lower()
    kw = (q or "").strip().lower()
    cap = max(1, min(int(limit or 200), 500))

    items: list[dict] = []
    cat_counts: dict[str, int] = {}

    if ws_root.is_dir():
        for fp in ws_root.rglob("*"):
            if not fp.is_file():
                continue
            try:
                resolved = fp.resolve()
            except OSError:
                continue
            if not resolved.is_relative_to(ws_root):
                continue
            try:
                rel = resolved.relative_to(ws_root).as_posix()
            except ValueError:
                continue
            parts = tuple(p for p in rel.split("/") if p)
            # 跳过隐藏文件与隐藏目录
            if any(p.startswith(".") for p in parts):
                continue
            if _is_forbidden_parts(parts, "workspace"):
                continue

            cat_id, cat_label = _classify_path(rel, "workspace")
            cat_counts[cat_id] = cat_counts.get(cat_id, 0) + 1

            if cat_filter and cat_id != cat_filter:
                continue
            if kw and kw not in rel.lower() and kw not in cat_label.lower():
                continue

            try:
                st = resolved.stat()
            except OSError:
                continue
            kind, _ = _detect_kind_and_mime(resolved)
            items.append({
                "path": rel,
                "name": resolved.name,
                "category": cat_id,
                "category_label": cat_label,
                "ext": resolved.suffix.lower(),
                "kind": kind,
                "size_bytes": int(st.st_size),
                "mtime": int(st.st_mtime),
            })

    items.sort(key=lambda it: (it["mtime"], it["path"]), reverse=True)
    truncated_list = items[:cap]

    order = ["artifacts", "materials", "memory", "data-model", "agent-roles", "other"]
    categories = []
    for cid in order:
        cnt = cat_counts.get(cid, 0)
        if cnt > 0 or cid in ("artifacts", "materials", "memory"):
            categories.append({
                "id": cid,
                "label": _CATEGORY_LABELS.get(cid, "其他文件"),
                "count": cnt,
            })

    return {
        "root": "data/workspace",
        "total": len(items),
        "categories": categories,
        "items": truncated_list,
    }


def _read_text_limited(path: Path) -> tuple[str, bool]:
    """以 UTF-8 安全读取最多 MAX_PREVIEW_BYTES 字节文本，超出时按字节截断并标记。"""
    raw = b""
    truncated = False
    with path.open("rb") as f:
        chunk = f.read(MAX_PREVIEW_BYTES + 1)
    if len(chunk) > MAX_PREVIEW_BYTES:
        raw = chunk[:MAX_PREVIEW_BYTES]
        truncated = True
    else:
        raw = chunk
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return text, truncated


def read_workspace_file(raw_path: str, scope: str = "workspace") -> dict:
    """读取单个工作区或项目文件的预览元数据与安全文本内容。"""
    resolved, rel, eff_scope = _resolve_safe_file(raw_path, scope=scope)
    st = resolved.stat()
    kind, mime = _detect_kind_and_mime(resolved)
    cat_id, cat_label = _classify_path(rel, eff_scope)

    content: str | None = None
    truncated = False
    title = resolved.name
    headings: list[dict] = []

    if kind in ("markdown", "json", "csv", "code", "text"):
        # 若实际是含 NUL 字节的二进制文件，降级为 binary 避免前端渲染乱码
        with resolved.open("rb") as f:
            head = f.read(4096)
        if b"\x00" in head:
            kind = "binary"
            mime = "application/octet-stream"
        else:
            content, truncated = _read_text_limited(resolved)
            if kind == "markdown":
                title, headings = docs_drawer_service._extract_title_and_headings(content, resolved.name)

    return {
        "path": rel,
        "abs_path": str(resolved),
        "scope": eff_scope,
        "name": resolved.name,
        "category": cat_id,
        "category_label": cat_label,
        "ext": resolved.suffix.lower(),
        "kind": kind,
        "mime": mime,
        "size_bytes": int(st.st_size),
        "mtime": int(st.st_mtime),
        "title": title,
        "content": content,
        "truncated": truncated,
        "headings": headings,
        "download_url": _build_download_url(rel, eff_scope, inline=(kind == "image")),
    }


def resolve_download_file(raw_path: str, scope: str = "workspace", inline: bool = False) -> tuple[Path, str, str, bool]:
    """解析下载请求，返回 (文件路径, 文件名, media_type, 是否允许内联)。"""
    resolved, _rel, _eff_scope = _resolve_safe_file(raw_path, scope=scope)
    _kind, mime = _detect_kind_and_mime(resolved)
    base_mime = mime.split(";", 1)[0].strip().lower()
    use_inline = bool(inline and base_mime in _INLINE_IMAGE_MIMES)
    return resolved, resolved.name, mime, use_inline
