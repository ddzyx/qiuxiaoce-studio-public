"""离线指南文档抽屉服务：纯本地读取 README / CONTRIBUTING / CHANGELOG / UPGRADING / ai-docs Markdown 文档。

所属：球小策 Studio 后端（app/services）。
职责：
- 本地读取离线使用指南，不联网；
- 按安全目录白名单枚举仓库内 README.md、CHANGELOG.md、UPGRADING.md、CONTRIBUTING.md 与 ai-docs/*.md；
- 提供目录树（list_docs）与单篇 Markdown 正文及标题大纲（get_doc）。
"""
from __future__ import annotations

import re
from pathlib import Path

from .. import config as cfg

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")


class DocNotFoundError(Exception):
    """请求的手册 slug 不在本地白名单目录中。"""


def _extract_title_and_headings(text: str, fallback: str) -> tuple[str, list[dict]]:
    """提取第一条一级标题与各级目录大纲（跳过代码块内的 # 注释）。"""
    title = fallback
    headings: list[dict] = []
    in_fence = False
    seen_ids: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(stripped)
        if not m:
            continue
        level = len(m.group(1))
        raw_text = re.sub(r"`([^`]+)`", r"\1", m.group(2)).strip()
        if level == 1 and title == fallback:
            title = raw_text
        if level in (2, 3):
            base = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", raw_text).strip("-")[:48] or f"h{level}"
            anchor = base
            idx = 2
            while anchor in seen_ids:
                anchor = f"{base}-{idx}"
                idx += 1
            seen_ids.add(anchor)
            headings.append({"level": level, "text": raw_text, "id": anchor})
    return title, headings


def _category_from_stem(stem: str) -> str:
    """从 ai-docs 文件名提取分类前缀（如「上手指南」「部署任务书」「参考」）。"""
    if stem == "README":
        return "文档索引"
    if "--" in stem:
        return stem.split("--", 1)[0].strip() or "专题文档"
    return "专题文档"


def _catalog() -> list[dict]:
    """枚举本机可阅读的公开文档清单（限定为 README / CHANGELOG / UPGRADING / CONTRIBUTING / ai-docs/*.md）。"""
    root = Path(cfg.STUDIO_ROOT)
    items: list[dict] = []

    def _add(slug: str, category: str, path: Path, fallback_title: str) -> None:
        if not path.is_file() or path.is_symlink():
            return
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return
        title, _ = _extract_title_and_headings(text, fallback_title)
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = path.name
        items.append({
            "slug": slug,
            "title": title,
            "category": category,
            "source_file": rel,
            "size_bytes": len(text.encode("utf-8")),
            "_path": path,
        })

    _add("readme", "入门指南", root / "README.md", "球小策 Studio 简介（README）")
    _add("changelog", "版本与升级", root / "CHANGELOG.md", "更新日志（CHANGELOG）")
    _add("upgrading", "版本与升级", root / "UPGRADING.md", "版本升级指南（UPGRADING）")
    _add("contributing", "开发参考", root / "CONTRIBUTING.md", "球小策 Studio 二次开发指南")

    ai_dir = root / "ai-docs"
    if ai_dir.is_dir():
        index_md = ai_dir / "README.md"
        _add("ai-docs-index", "文档索引", index_md, "ai-docs 文档索引")
        for md in sorted(ai_dir.glob("*.md")):
            if md.name == "README.md":
                continue
            stem = md.stem
            _add(stem, _category_from_stem(stem), md, stem)

    return items


def list_docs() -> dict:
    """返回离线文档目录与分组树（不联网）。"""
    raw = _catalog()
    items = [{k: v for k, v in it.items() if k != "_path"} for it in raw]
    tree_map: dict[str, list[dict]] = {}
    for it in items:
        tree_map.setdefault(it["category"], []).append(it)
    tree = [{"category": cat, "items": lst} for cat, lst in tree_map.items()]
    return {
        "items": items,
        "tree": tree,
        "total": len(items),
    }


def get_doc(slug: str) -> dict:
    """按白名单 slug 读取单篇 Markdown 文档正文与标题大纲。

    Raises:
        DocNotFoundError: slug 不在本地白名单目录中。
    """
    target_slug = (slug or "").strip()
    by_slug = {it["slug"]: it for it in _catalog()}
    entry = by_slug.get(target_slug)
    if not entry:
        raise DocNotFoundError(target_slug)
    path: Path = entry["_path"]
    content_md = path.read_text(encoding="utf-8")
    title, headings = _extract_title_and_headings(content_md, entry["title"])
    return {
        "slug": entry["slug"],
        "title": title,
        "category": entry["category"],
        "source_file": entry["source_file"],
        "size_bytes": entry["size_bytes"],
        "content_md": content_md,
        "headings": headings,
    }
