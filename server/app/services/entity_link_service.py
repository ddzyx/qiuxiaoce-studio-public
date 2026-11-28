"""跨源实体关联（wb_entity_links）：同一个实体在不同数据源里各有一个带前缀 ID。

所属：server/app/services。
职责：读写 `wb_entity_links` 表，记录用户**手工确认**的跨源映射
（如 demo:42「阿森纳」↔ qxc:57）。首期只做手工关联：不做模糊匹配、不做自动推断——
两个数据源的 ID 体系不同，猜错一次就会把 A 队的战绩挂到 B 队头上，代价远大于手工确认。

为什么需要：启用多个数据源后，同一支球队在 demo / local / qxc 里是三个 ID；
研究结论、材料、判断与报告引用实体时只认带前缀 ID，跨源对照就只能靠这张表。

约定：
- 两侧 ID 都必须带 `<源前缀>:`（正则校验），且不能相同；
- 同一对（无序）只能有一条记录（表上有唯一索引，重复提交返回 ENTITY_LINK_EXISTS）；
- entity_type 首期支持 team / league / fixture，默认 team。
"""
from __future__ import annotations

import re
import time
from typing import Any, Optional

from ..contract import QxcError
from ..db import db

# 带源前缀的实体 ID：<前缀>:<源内ID>（与 plugin-sdk/schemas/datasource.v1.json 一致）
ENTITY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*:[A-Za-z0-9._:-]+$")
ALLOWED_TYPES = ("team", "league", "fixture", "player")


def _check_id(value: Any, label: str) -> str:
    """校验一个带前缀的实体 ID（不合法抛 ENTITY_LINK_INVALID）。"""
    text = str(value or "").strip()
    if not ENTITY_ID_RE.match(text):
        raise QxcError("ENTITY_LINK_INVALID",
                       detail=f"{label} {text or '(空)'} 必须是带数据源前缀的字符串，如 demo:42")
    return text


def _pair(a: str, b: str) -> tuple[str, str]:
    """无序对（保证同一对实体只有一条记录，与用户先填哪一侧无关）。"""
    return (a, b) if a <= b else (b, a)


def list_links(entity_type: Optional[str] = None, entity_id: Optional[str] = None,
               limit: int = 200) -> list[dict]:
    """列出跨源关联（可按实体类型或任一侧 ID 过滤），按创建时间倒序。"""
    sql = "SELECT id, entity_type, entity_a_id, entity_b_id, note, created_at FROM wb_entity_links"
    where: list[str] = []
    params: list[Any] = []
    if entity_type:
        where.append("entity_type = ?")
        params.append(str(entity_type).strip())
    if entity_id:
        where.append("(entity_a_id = ? OR entity_b_id = ?)")
        params += [str(entity_id).strip(), str(entity_id).strip()]
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 200), 500)))
    with db() as conn:
        return [dict(row) for row in conn.execute(sql, tuple(params)).fetchall()]


def create_link(entity_type: str, entity_a_id: str, entity_b_id: str,
                note: Optional[str] = None) -> dict:
    """新建一条跨源关联，返回落库后的记录。

    Raises:
        QxcError: ENTITY_LINK_INVALID（参数不合法）/ ENTITY_LINK_EXISTS（该对已存在）。
    """
    kind = str(entity_type or "team").strip().lower()
    if kind not in ALLOWED_TYPES:
        raise QxcError("ENTITY_LINK_INVALID",
                       detail=f"entity_type 只能是 {'、'.join(ALLOWED_TYPES)}（收到 {kind or '(空)'}）")
    a = _check_id(entity_a_id, "entity_a_id")
    b = _check_id(entity_b_id, "entity_b_id")
    if a == b:
        raise QxcError("ENTITY_LINK_INVALID", detail="两侧 ID 相同，不需要建关联")
    left, right = _pair(a, b)
    with db() as conn:
        exists = conn.execute(
            "SELECT id FROM wb_entity_links WHERE entity_type = ? AND entity_a_id = ? AND entity_b_id = ?",
            (kind, left, right)).fetchone()
        if exists:
            raise QxcError("ENTITY_LINK_EXISTS",
                           detail=f"{left} ↔ {right} 已在关联表里（id={exists['id']}）")
        cur = conn.execute(
            "INSERT INTO wb_entity_links (entity_type, entity_a_id, entity_b_id, note, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (kind, left, right, (str(note or "").strip() or None), int(time.time())))
        new_id = cur.lastrowid
        row = conn.execute(
            "SELECT id, entity_type, entity_a_id, entity_b_id, note, created_at"
            " FROM wb_entity_links WHERE id = ?", (new_id,)).fetchone()
    return dict(row)


def delete_link(link_id: int) -> None:
    """删除一条关联（手工映射可随时撤销）。

    Raises:
        QxcError: ENTITY_LINK_NOT_FOUND（id 不存在）。
    """
    with db() as conn:
        cur = conn.execute("DELETE FROM wb_entity_links WHERE id = ?", (int(link_id),))
        if not cur.rowcount:
            raise QxcError("ENTITY_LINK_NOT_FOUND", detail=f"关联 id={link_id} 不存在")


def linked_ids(entity_id: str) -> list[str]:
    """取与某个实体关联的**另一侧** ID 列表（研究流程里换算实体时用）。"""
    text = str(entity_id or "").strip()
    if not text:
        return []
    out: list[str] = []
    for row in list_links(entity_id=text, limit=500):
        other = row["entity_b_id"] if row["entity_a_id"] == text else row["entity_a_id"]
        if other and other not in out:
            out.append(other)
    return out
