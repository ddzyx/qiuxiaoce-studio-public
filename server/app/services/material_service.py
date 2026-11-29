"""材料情报库业务服务：上传/粘贴/预览/确认/注入 dsh 工作区。

材料生命周期：draft（已上传未确认）→ confirmed（已确认用途，副本注入 dsh 工作区）。
实体口径规则（2.2）：名称候选经球队库验证后展示给用户确认，不自动关联。
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import shutil
import time
from pathlib import Path

from ..config import DATA_DIR, WORKSPACE_DIR
from ..db import db

# 原始材料落盘目录（gitignore 随 data/ 整体排除）
MATERIALS_DIR = DATA_DIR / "materials"
# 确认后注入 dsh 工作区的目录（引擎运行时可读）
WORKSPACE_MATERIALS_DIR = WORKSPACE_DIR / "materials"

MAX_SIZE = 10 * 1024 * 1024  # 10MB
ALLOWED_EXTS = {".txt", ".csv", ".json", ".md"}
PREVIEW_LINES = 30


class MaterialError(Exception):
    """材料业务错误（超限/类型不支持/状态非法/路径越界）。"""


def _assert_within(path_str: str, allowed_root: Path) -> Path:
    """校验材料路径严格位于允许目录内且不含符号链接，返回解析后的安全路径。

    Args:
        path_str: 待校验的文件路径字符串。
        allowed_root: 允许落盘的根目录（MATERIALS_DIR 或 WORKSPACE_MATERIALS_DIR）。

    Returns:
        解析后的绝对 Path（保证严格位于 allowed_root.resolve() 之下）。

    Raises:
        MaterialError: 路径为空、含符号链接或解析后越出 allowed_root。
    """
    raw = str(path_str or "").strip()
    if not raw or "\x00" in raw:
        raise MaterialError("材料路径为空或格式非法")
    candidate = Path(raw)
    if candidate.is_symlink():
        raise MaterialError("材料路径非法（禁止符号链接）")
    try:
        root_real = allowed_root.resolve()
        target_real = candidate.resolve()
    except OSError as exc:
        raise MaterialError("材料路径解析失败") from exc
    if target_real == root_real or not target_real.is_relative_to(root_real):
        raise MaterialError("材料路径越界，已拒绝访问")
    # 逐级检查允许根目录到目标之间的所有路径段，防止父目录为符号链接
    cur = allowed_root
    try:
        rel_parts = candidate.relative_to(allowed_root).parts
    except ValueError:
        cur = root_real
        rel_parts = target_real.relative_to(root_real).parts
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink():
            raise MaterialError("材料路径父目录存在符号链接，已拒绝访问")
    return target_real


def _now() -> int:
    """当前 epoch 秒。"""
    return int(time.time())


def _row_to_dict(row) -> dict:
    """SQLite 行转 API 输出。"""
    d = dict(row)
    d["entities"] = json.loads(d.pop("entities_json") or "[]")
    return d


def save_material(name: str, content: bytes, kind: str, mime: str = "text/plain") -> dict:
    """保存新材料（draft 状态）。

    Args:
        name: 材料名（文件名或用户命名）
        content: 原始字节
        kind: file / paste
        mime: MIME 类型

    Raises:
        MaterialError: 超大小或扩展名不允许。
    """
    if len(content) > MAX_SIZE:
        raise MaterialError(f"材料超过大小限制（{MAX_SIZE // 1024 // 1024}MB）")
    ext = Path(name).suffix.lower()
    if kind == "paste" and not ext:
        name += ".txt"
        ext = ".txt"
    if ext not in ALLOWED_EXTS:
        raise MaterialError(f"不支持的文件类型 {ext or '(无扩展名)'}，仅支持 {sorted(ALLOWED_EXTS)}")

    MATERIALS_DIR.mkdir(parents=True, exist_ok=True)
    ts = _now()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_materials (name, kind, mime, size, path, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, '', ?, ?)",
            (name, kind, mime, len(content), ts, ts),
        )
        mid = cur.lastrowid
        path = MATERIALS_DIR / f"{mid}{ext}"
        path.write_bytes(content)
        conn.execute("UPDATE wb_materials SET path = ? WHERE id = ?", (str(path), mid))
        conn.commit()
    return get_material(mid)


def get_material(mid: int) -> dict | None:
    """取单个材料（含实体列表）。"""
    with db() as conn:
        row = conn.execute("SELECT * FROM wb_materials WHERE id = ?", (mid,)).fetchone()
    return _row_to_dict(row) if row else None


def list_materials(status: str | None = None) -> list[dict]:
    """材料列表（最新在前）。"""
    sql = "SELECT * FROM wb_materials"
    params: tuple = ()
    if status:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY id DESC"
    with db() as conn:
        return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


def delete_material(mid: int) -> bool:
    """删除材料（含落盘文件、工作区副本与说明文件，并重建索引）。"""
    m = get_material(mid)
    if not m:
        return False
    safe_path = _assert_within(m["path"], MATERIALS_DIR) if m.get("path") else None
    safe_ws = _assert_within(m["workspace_path"], WORKSPACE_MATERIALS_DIR) if m.get("workspace_path") else None
    safe_meta = _assert_within(str(_meta_path(safe_ws)), WORKSPACE_MATERIALS_DIR) if safe_ws else None

    if safe_path:
        safe_path.unlink(missing_ok=True)
    if safe_ws:
        safe_ws.unlink(missing_ok=True)
    if safe_meta:
        safe_meta.unlink(missing_ok=True)
    with db() as conn:
        conn.execute("DELETE FROM wb_materials WHERE id = ?", (mid,))
        conn.commit()
    rebuild_material_index()
    return True


def _read_text(m: dict) -> str:
    """读材料文本（utf-8 容错，强制校验路径在 MATERIALS_DIR 内）。"""
    safe_path = _assert_within(m.get("path") or "", MATERIALS_DIR)
    return safe_path.read_bytes().decode("utf-8", errors="replace")


def preview_material(mid: int) -> dict:
    """生成预览：行数/大小；CSV 解析列头与样例行；JSON 解析结构。

    同步部分（文件解析）；实体候选验证见 preview_material_async。
    """
    m = get_material(mid)
    if not m:
        raise MaterialError("材料不存在")
    text = _read_text(m)
    lines = text.splitlines()
    result: dict = {
        "id": mid,
        "name": m["name"],
        "size": m["size"],
        "line_count": len(lines),
        "preview_lines": lines[:PREVIEW_LINES],
        "truncated": len(lines) > PREVIEW_LINES,
    }
    ext = Path(m["name"]).suffix.lower()
    if ext == ".csv":
        reader = csv.reader(io.StringIO(text))
        rows = list(reader)
        if rows:
            result["csv"] = {
                "columns": rows[0],
                "sample_rows": rows[1:11],
                "row_count": max(len(rows) - 1, 0),
            }
    elif ext == ".json":
        try:
            data = json.loads(text)
            result["json"] = {
                "type": type(data).__name__,
                "keys": list(data.keys())[:20] if isinstance(data, dict) else None,
                "item_count": len(data) if isinstance(data, (list, dict)) else None,
            }
        except json.JSONDecodeError as e:
            result["json"] = {"error": f"JSON 解析失败：{e}"}
    result["_raw_text"] = text
    return result


async def preview_material_async(mid: int) -> dict:
    """预览（**纯本地解析，不发起任何外部数据查询**）。

    2026-10-07 消费门禁：实体候选只做本地文本提取并如实标注「未经验证」；
    经球队库验证属显式操作（verify_material_entities，POST /{mid}/verify-entities）。
    此前预览即自动并行验证至多 15 个候选（云端源下每个都是计费请求，
    且材料页宣称「不消耗接口」），已按用户确认后的显式动作收口。
    """
    result = preview_material(mid)
    text = result.pop("_raw_text")
    result["entity_candidates"] = [{"query": w} for w in extract_entity_candidates(text)]
    result["entities_verified"] = False
    return result


async def verify_material_entities(mid: int, max_verify: int = 15) -> dict:
    """显式验证材料实体候选：经球队库核实（可能调用当前数据源，云端按点数计费）。

    用户在材料确认页点击「验证实体候选」才触发；每个命中候选附建议球队
    （前端默认预选，用户可改/可不关联）。
    """
    m = get_material(mid)
    if not m:
        raise MaterialError("材料不存在")
    text = _read_text(m)
    verified = await verify_candidates(extract_entity_candidates(text), max_verify)
    return {"id": mid, "entity_candidates": verified, "entities_verified": True}


async def verify_candidates(raw: list[str], max_verify: int = 15) -> list[dict]:
    """候选词经 search_teams 验证：命中的保留并附建议球队，未命中丢弃。

    中文候选整体不命中时，逐字缩短前缀重试（≥2 字）——
    解决 "阿森纳近期状态火" 这类贪婪切分片段。
    MCP 工具返回统一结构 {data, source, coverage, ai_note}：经 mcp_client.unwrap 取 data
    （命中列表），数据服务不可达/业务拒绝时按"验证不到"跳过，不阻塞预览。
    """
    from . import mcp_client

    async def check(word: str) -> dict | None:
        """验证单个候选，返回 {query, suggestion} 或 None。"""
        trials = [word]
        if re.fullmatch(r"[一-龥]+", word) and len(word) > 3:
            trials += [word[:i] for i in range(len(word) - 1, 1, -1)]
        for w in trials:
            try:
                raw_hits = await mcp_client.call_tool("search_teams", {"keyword": w, "limit": 3})
                hits = mcp_client.unwrap(raw_hits)
            except RuntimeError:
                return None  # 数据服务不可达：不阻塞预览，跳过验证
            if hits:
                return {"query": w, "suggestion": hits[0]}
        return None

    results = await asyncio.gather(*(check(w) for w in raw[:max_verify]))
    seen: set[str] = set()
    out: list[dict] = []
    for r in results:
        if r and r["query"] not in seen:
            seen.add(r["query"])
            out.append(r)
    return out[:20]


def extract_entity_candidates(text: str) -> list[str]:
    """提取疑似球队名候选（中文名词片段+英文大写词），去重取前 20。

    仅作候选展示，关联与否由用户确认（2.2 业务规则）。
    """
    candidates: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"[一-龥]{2,8}(?:队|城|联|竞技|体育|FC)?", text):
        w = m.group(0)
        if 2 <= len(w) <= 10 and w not in seen:
            seen.add(w)
            candidates.append(w)
    for m in re.finditer(r"\b[A-Z][a-z]+(?:\s[A-Z][a-z]+){0,2}\b", text):
        w = m.group(0)
        if w not in seen:
            seen.add(w)
            candidates.append(w)
    return candidates[:20]


def _meta_path(ws_material_path: Path) -> Path:
    """工作区材料的说明文件路径（引擎可读，承载确认口径）。"""
    return ws_material_path.parent / f"{ws_material_path.stem}_材料说明.md"


def _fmt_entity_line(e: dict) -> str:
    """实体口径行：有关联 id 的写明 team_id，未关联的注明仅按文本处理。"""
    name = e.get("name") or "?"
    tid = e.get("team_id")
    return f"- {name} → team_id {tid}（用户已确认关联）" if tid else f"- {name}（未关联实体，仅按文本处理）"


def _render_meta(m: dict) -> str:
    """渲染材料说明内容（write 与 rebuild 共用，保证口径一致）。"""
    ws = Path(m["workspace_path"])
    ts_human = time.strftime("%Y-%m-%d %H:%M", time.localtime(m.get("updated_at") or _now()))
    entities = m.get("entities") or []
    lines = [
        f"# 材料说明：{m['name']}",
        "",
        f"- 材料正文：materials/{ws.name}",
        f"- 用途（用户确认）：{m.get('purpose') or '（未填写）'}",
        f"- 确认时间：{ts_human}",
        "- 实体口径（用户确认，实体一律以 ID 为准，名称仅作展示）：",
    ]
    if entities:
        lines += [_fmt_entity_line(e) for e in entities]
    else:
        lines.append("- （本材料未确认任何实体关联）")
    lines += [
        "",
        "使用约束：引用本材料时遵循上述用途与实体 ID 口径；材料中缺失的数据明示「暂无」，不得编造。",
        "",
    ]
    return "\n".join(lines)


def write_material_meta(m: dict) -> Path | None:
    """把确认口径（用途/实体映射）写成引擎可读的说明文件。

    只写说明、不触发索引重建（重建由 confirm/delete 调用方统一负责）——
    此前 write→rebuild→write 互递归，材料多时递归深度与重复遍历随规模放大。
    """
    ws_path = m.get("workspace_path")
    if not ws_path:
        return None
    ws = _assert_within(ws_path, WORKSPACE_MATERIALS_DIR)
    if not ws.exists():
        return None
    meta = _assert_within(str(_meta_path(ws)), WORKSPACE_MATERIALS_DIR)
    meta.write_text(_render_meta(m), encoding="utf-8")
    return meta


def rebuild_material_index() -> Path | None:
    """重建工作区材料索引（全部已确认材料的路径 + 口径速览），供引擎发现。

    正文副本已丢失的材料不进索引（避免引擎按索引读到悬空引用），
    仅在索引尾部如实记一笔缺失。
    """
    confirmed = [m for m in list_materials("confirmed") if m.get("workspace_path")]
    index = WORKSPACE_MATERIALS_DIR / "MATERIALS_INDEX.md"
    if not confirmed:
        if index.exists():
            index.unlink()
        return None
    WORKSPACE_MATERIALS_DIR.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 已确认材料索引",
        "",
        "以下是用户已确认用途与实体口径的材料。开始材料研究前，先读本索引与对应「材料说明」，再读材料正文。",
        "",
    ]
    missing = []
    for m in confirmed:
        try:
            ws = _assert_within(m["workspace_path"], WORKSPACE_MATERIALS_DIR)
        except MaterialError:
            missing.append(m["name"])
            continue
        if not ws.exists():
            missing.append(m["name"])
            continue  # 悬空引用不进索引
        meta = _meta_path(ws)
        if not meta.exists():
            write_material_meta(m)  # 不再回调 rebuild：无递归
        lines.append(f"## {m['name']}")
        lines.append(f"- 正文：materials/{ws.name}")
        lines.append(f"- 说明：materials/{meta.name}")
        if m.get("purpose"):
            lines.append(f"- 用途：{m['purpose']}")
        for e in m.get("entities") or []:
            lines.append(f"  {_fmt_entity_line(e)}")
        lines.append("")
    if missing:
        lines.append("## 正文副本缺失（未列入可用材料）")
        lines.extend(f"- {name}" for name in missing)
        lines.append("")
    index.write_text("\n".join(lines), encoding="utf-8")
    return index


def confirm_material(mid: int, purpose: str, entities: list[dict] | None = None) -> dict:
    """确认材料用途与实体口径：状态转 confirmed，副本注入 dsh 工作区。

    Args:
        purpose: 用户填写的用途说明（如"本场两队近期状态分析"）
        entities: 用户确认后的实体映射 [{name, team_id?}]，可为空
    """
    m = get_material(mid)
    if not m:
        raise MaterialError("材料不存在")
    if not purpose.strip():
        raise MaterialError("用途说明不能为空")
    if m["status"] == "confirmed":
        raise MaterialError("材料已确认，如需变更请删除后重新上传")

    src_path = _assert_within(m.get("path") or "", MATERIALS_DIR)
    WORKSPACE_MATERIALS_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(m["name"]).suffix.lower() or ".txt"
    if ext not in ALLOWED_EXTS:
        raise MaterialError(f"不支持的文件类型 {ext}，仅支持 {sorted(ALLOWED_EXTS)}")
    ws_path = WORKSPACE_MATERIALS_DIR / f"material_{mid}{ext}"
    _assert_within(str(ws_path), WORKSPACE_MATERIALS_DIR)
    shutil.copyfile(src_path, ws_path)

    ts = _now()
    with db() as conn:
        conn.execute(
            "UPDATE wb_materials SET status='confirmed', purpose=?, entities_json=?,"
            " workspace_path=?, updated_at=? WHERE id=?",
            (purpose.strip(), json.dumps(entities or [], ensure_ascii=False), str(ws_path), ts, mid),
        )
        conn.commit()
    fresh = get_material(mid)
    # 用途与实体映射写成引擎可读的说明文件（修复：口径此前只存业务库，引擎不可见），
    # 并重建发现索引——此前 confirm 后无索引，泛指"我的材料"时引擎找不到新增材料。
    write_material_meta(fresh)
    rebuild_material_index()
    return fresh
