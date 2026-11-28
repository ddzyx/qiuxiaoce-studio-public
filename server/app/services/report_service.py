"""复盘归档（研究成果）业务服务：wb_reports 的 CRUD 与导出。

成果来源：对话视图研究报告"存入复盘归档"动作写入；导出为 Markdown 文件下载。
"""
from __future__ import annotations

import json
import time

from ..db import db


def _now() -> int:
    """当前 epoch 秒。"""
    return int(time.time())


def _row_to_dict(row) -> dict:
    """SQLite 行转 API 输出。"""
    d = dict(row)
    d["evidence"] = json.loads(d.pop("evidence_json") or "null")
    return d


def save_report(session_id: int, title: str, content_md: str,
                evidence: list | dict | None = None) -> dict:
    """存入一条成果归档。"""
    ts = _now()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_reports (session_id, title, content_md, evidence_json, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (session_id, title, content_md,
             json.dumps(evidence, ensure_ascii=False) if evidence is not None else None, ts),
        )
        conn.commit()
        rid = cur.lastrowid
    return get_report(rid)


def get_report(rid: int) -> dict | None:
    """取单条成果。"""
    with db() as conn:
        row = conn.execute("SELECT * FROM wb_reports WHERE id = ?", (rid,)).fetchone()
    return _row_to_dict(row) if row else None


def list_reports(limit: int = 100) -> list[dict]:
    """成果列表（最新在前；列表不带正文，减载体积）。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT id, session_id, title, evidence_json, exported_at, created_at"
            " FROM wb_reports ORDER BY id DESC LIMIT ?",
            (min(limit, 500),),
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def delete_report(rid: int) -> bool:
    """删除成果。"""
    with db() as conn:
        cur = conn.execute("DELETE FROM wb_reports WHERE id = ?", (rid,))
        conn.commit()
        return cur.rowcount > 0


def export_markdown(rid: int) -> tuple[str, str] | None:
    """导出 Markdown：返回 (文件名, 内容)。"""
    r = get_report(rid)
    if not r:
        return None
    ts = _now()
    with db() as conn:
        conn.execute("UPDATE wb_reports SET exported_at = ? WHERE id = ?", (ts, rid))
        conn.commit()
    safe_title = "".join(c if c not in r'\/:*?"<>|' else "_" for c in r["title"])[:60] or f"report-{rid}"
    header = f"# {r['title']}\n\n> 球小策 AI 工作台导出 · 归档于 {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['created_at']))}\n\n---\n\n"
    return f"{safe_title}.md", header + r["content_md"]
