"""会话业务服务：wb_sessions / wb_messages 的读写与引擎编排。

并发模型：sqlite3 同步驱动 + FastAPI def 端点（自动线程池）；
每次操作独立短连接，跨请求无共享状态，天然规避多线程争用。
"""
import json
import re
import time
import uuid
from sqlite3 import Connection

from ..db import db
from ..models.schemas import MessageOut, SessionOut


SEARCH_MAX_SESSIONS = 20
SEARCH_MAX_HITS = 3
SNIPPET_RADIUS = 42

# 会话通路（wb_sessions.mode）：agent = dsh 引擎深度推演（默认主通路，支持数据工具与联网检索）；
# direct = 直连用户配置的模型快速问答 / 文本改写。
MODE_DIRECT = "direct"
MODE_AGENT = "agent"
DEFAULT_MODE = MODE_AGENT
MODES = (MODE_DIRECT, MODE_AGENT)


def _now() -> int:
    """当前 Unix 秒级时间戳。"""
    return int(time.time())


def coerce_epoch(value: object, default: int = 0) -> int:
    """把各种形态的时间转成 epoch 秒。

    数据门的 `pack_meta.built_at` 实测会给 ISO 8601 字符串（如 2026-10-28T10:12:03+08:00），
    而不是数字；直接 int() 会抛 ValueError 把整轮生成打挂（已复现）。这里统一收口：
    接受 int/float、纯数字字符串、ISO 8601 字符串，其它一律回落到 default。

    Args:
        value: 待转换的值。
        default: 无法识别时返回的默认时间戳（通常传"当前时间"）。

    Returns:
        epoch 秒（int）。
    """
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value) if int(value) > 0 else default
    text = str(value).strip()
    if text.isdigit():
        return int(text) or default
    try:
        from datetime import datetime

        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except (ValueError, TypeError):
        return default


def _row_to_session(row) -> SessionOut:
    """wb_sessions 行转响应模型（dsh_session_id 为内部字段，不外泄）。"""
    keys = row.keys()
    status = row["status"]
    return SessionOut(
        id=row["id"],
        title=row["title"],
        model_main=row["model_main"],
        status=status,
        # mode 列由 0008 迁移补上；老库未迁移或空值时按默认 agent 呈现
        mode=(row["mode"] if "mode" in keys else DEFAULT_MODE) or DEFAULT_MODE,
        pinned=bool(row["pinned"]) if "pinned" in keys else False,
        pinned_at=int(row["pinned_at"] or 0) if "pinned_at" in keys else 0,
        archived=(status == "archived"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )



def _row_to_message(row) -> MessageOut:
    """wb_messages 行转响应模型（events_json 反序列化为列表）。"""
    try:
        events = json.loads(row["events_json"]) if row["events_json"] else []
    except json.JSONDecodeError:
        events = []
    return MessageOut(
        id=row["id"],
        session_id=row["session_id"],
        role=row["role"],
        content=row["content"],
        events=events,
        created_at=row["created_at"],
    )


class SessionService:
    """会话与消息的持久化操作集合（全部类方法，无实例状态）。"""

    @staticmethod
    def create(title: str, model_main: str | None, mode: str = DEFAULT_MODE) -> SessionOut:
        """创建会话：生成内部 dsh_session_id（引擎会话关联键），显式落盘通路 mode（默认 agent）。"""
        eff_mode = (mode or DEFAULT_MODE).strip().lower()
        if eff_mode not in MODES:
            raise ValueError(f"未知会话通路：{mode}")
        ts = _now()
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO wb_sessions (title, dsh_session_id, model_main, mode, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'active', ?, ?)",
                (title, f"wb-{uuid.uuid4().hex[:12]}", model_main, eff_mode, ts, ts),
            )
            row = conn.execute("SELECT * FROM wb_sessions WHERE id = ?", (cur.lastrowid,)).fetchone()
            return _row_to_session(row)

    @staticmethod
    def list_all() -> list[SessionOut]:
        """全部未删除会话：活跃置顶在前、其余按最近活跃倒序、已归档排在末尾（前端分组展示）。"""
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM wb_sessions WHERE status != 'deleted'"
                " ORDER BY CASE WHEN status = 'archived' THEN 1 ELSE 0 END ASC,"
                " pinned DESC, pinned_at DESC, updated_at DESC"
            ).fetchall()
            return [_row_to_session(r) for r in rows]

    @staticmethod
    def get(session_id: int) -> SessionOut | None:
        """按 ID 取会话，不存在返回 None。"""
        with db() as conn:
            row = conn.execute(
                "SELECT * FROM wb_sessions WHERE id = ? AND status != 'deleted'", (session_id,)
            ).fetchone()
            return _row_to_session(row) if row else None

    @staticmethod
    def update(
        session_id: int,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> SessionOut | None:
        """更新会话元信息（重命名 / 置顶 / 归档），不改写 updated_at 以免打乱原有按天分组。

        业务约定：
        - 归档（archived=True）自动取消置顶；
        - 置顶（pinned=True）时若当前已归档则自动恢复为活跃（status='active'）；
        - 会话不存在或已删除返回 None。
        """
        with db() as conn:
            row = conn.execute(
                "SELECT * FROM wb_sessions WHERE id = ? AND status != 'deleted'", (session_id,)
            ).fetchone()
            if not row:
                return None

            fields: list[str] = []
            params: list[object] = []
            if title is not None:
                fields.append("title = ?")
                params.append(title.strip()[:200])

            if archived is True:
                fields.extend(["status = 'archived'", "pinned = 0", "pinned_at = 0"])
            elif archived is False:
                fields.append("status = 'active'")

            if pinned is not None and archived is not True:
                if pinned:
                    fields.extend(["pinned = 1", "pinned_at = ?"])
                    params.append(_now())
                    if row["status"] == "archived" and archived is None:
                        fields.append("status = 'active'")
                else:
                    fields.extend(["pinned = 0", "pinned_at = 0"])

            if fields:
                params.append(session_id)
                conn.execute(f"UPDATE wb_sessions SET {', '.join(fields)} WHERE id = ?", tuple(params))
                row = conn.execute("SELECT * FROM wb_sessions WHERE id = ?", (session_id,)).fetchone()
            return _row_to_session(row)

    @staticmethod
    def delete(session_id: int) -> bool:
        """删除会话（软删会话+硬删消息与其已挂数据包），返回是否存在。

        数据包随会话删除一并清除：会话已软删，包留在库里既无入口可读，
        也会在按 fixture 反查会话时给出已删会话（脏引用）。
        """
        with db() as conn:
            exists = conn.execute(
                "SELECT 1 FROM wb_sessions WHERE id = ? AND status != 'deleted'", (session_id,)
            ).fetchone()
            if not exists:
                return False
            conn.execute("UPDATE wb_sessions SET status = 'deleted', updated_at = ? WHERE id = ?", (_now(), session_id))
            conn.execute("DELETE FROM wb_messages WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM wb_session_packs WHERE session_id = ?", (session_id,))
            return True

    @staticmethod
    def list_messages(session_id: int) -> list[MessageOut]:
        """会话全部消息，按插入序（含事件快照）。"""
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM wb_messages WHERE session_id = ? ORDER BY id ASC", (session_id,)
            ).fetchall()
            return [_row_to_message(r) for r in rows]

    @staticmethod
    def add_message(session_id: int, role: str, content: str, events: list[dict] | None = None) -> MessageOut:
        """写入一条消息；同时把会话 touch 到最新活跃。"""
        ts = _now()
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO wb_messages (session_id, role, content, events_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, json.dumps(events or [], ensure_ascii=False), ts),
            )
            conn.execute(
                "UPDATE wb_sessions SET updated_at = ?,"
                " status = CASE WHEN status = 'archived' THEN 'active' ELSE status END"
                " WHERE id = ?",
                (ts, session_id),
            )
            row = conn.execute("SELECT * FROM wb_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
            return _row_to_message(row)

    @staticmethod
    def maybe_auto_title(session_id: int, first_content: str) -> None:
        """首轮消息自动命名：会话无标题时压缩空白并取用户输入前 24 字。"""
        with db() as conn:
            row = conn.execute("SELECT title FROM wb_sessions WHERE id = ?", (session_id,)).fetchone()
            if row and not row["title"]:
                title = " ".join(first_content.split())[:24]
                conn.execute("UPDATE wb_sessions SET title = ? WHERE id = ?", (title, session_id))

    @staticmethod
    def dsh_session_id(session_id: int) -> str | None:
        """取会话的引擎关联键（内部使用）。"""
        with db() as conn:
            row = conn.execute(
                "SELECT dsh_session_id FROM wb_sessions WHERE id = ? AND status != 'deleted'", (session_id,)
            ).fetchone()
            return row["dsh_session_id"] if row else None

    @staticmethod
    def rotate_dsh_session(session_id: int) -> str | None:
        """为该会话换一个新的引擎会话 id（原实例已回收/引擎重启、原 id 不可续时用）。

        新 id 用 `-c{n}` 后缀区分代次，便于排查；写回 wb_sessions 供后续轮次使用。
        """
        with db() as conn:
            row = conn.execute(
                "SELECT dsh_session_id FROM wb_sessions WHERE id = ? AND status != 'deleted'", (session_id,)
            ).fetchone()
            if not row:
                return None
            old = str(row["dsh_session_id"] or "")
            base = old
            gen = 0
            m = re.search(r"-c(\d+)$", old)
            if m:
                base = old[: m.start()]
                gen = int(m.group(1))
            new_id = f"{base or ('wb-' + uuid.uuid4().hex[:12])}-c{gen + 1}"
            conn.execute(
                "UPDATE wb_sessions SET dsh_session_id = ?, updated_at = ? WHERE id = ?",
                (new_id, _now(), session_id),
            )
            return new_id

    @staticmethod
    def context_digest(session_id: int, budget: int = 6000, per_msg: int = 800) -> str:
        """把会话内已有消息压成一段「前情摘要」文本（给上下文补偿用）。

        不做模型摘要（不额外耗费）：取最近若干条，按角色标注、单条截断、总长受限。
        末尾那条 user 消息通常是"本次提问"，从摘要里排除以免重复。
        """
        with db() as conn:
            rows = conn.execute(
                "SELECT role, content FROM wb_messages WHERE session_id = ? ORDER BY id DESC LIMIT 24",
                (session_id,),
            ).fetchall()
        msgs = list(reversed([dict(r) for r in rows]))
        if msgs and msgs[-1].get("role") == "user":
            msgs = msgs[:-1]
        # 预算不足时**丢弃最旧的**、保留最新：旧实现按时间从旧到新填预算，超预算即 break，
        # 结果最近的结论/纠错反而被丢掉（已复现：24 条 800 字历史里保留了历史 01、
        # 丢掉了最新的历史 23）。这里先按新→旧选取，再复原为旧→新顺序输出。
        picked: list[str] = []
        used = 0
        for m in reversed(msgs):
            text = (m.get("content") or "").strip()
            if not text:
                continue
            who = {"user": "用户", "assistant": "助手"}.get(m.get("role"), str(m.get("role")))
            chunk = f"[{who}] {text[:per_msg]}"
            if used + len(chunk) > budget:
                break
            picked.append(chunk)
            used += len(chunk)
        picked.reverse()
        return "\n".join(picked)

    # ------------------------------------------------------------------
    # 会话通路（agent dsh 引擎深度推演 / direct 直连模型快速问答）
    # ------------------------------------------------------------------

    @staticmethod
    def get_mode(session_id: int) -> str:
        """读会话通路；会话不存在或库值为空/异常时按 agent（深度推演是默认主通路）。"""
        with db() as conn:
            row = conn.execute(
                "SELECT mode FROM wb_sessions WHERE id = ? AND status != 'deleted'", (session_id,)
            ).fetchone()
        value = (row["mode"] if row and "mode" in row.keys() else "") or ""
        return value if value in MODES else DEFAULT_MODE

    @staticmethod
    def set_mode(session_id: int, mode: str) -> str | None:
        """切换会话通路，返回生效后的值；会话不存在返回 None。

        Args:
            session_id: 会话 id。
            mode: direct / agent（取值合法性由路由层按 MODES 校验后传入）。

        Raises:
            ValueError: mode 不在 MODES 内（防止脏值写库，读回时被判回 direct 而让人困惑）。
        """
        if mode not in MODES:
            raise ValueError(f"未知会话通路：{mode}")
        with db() as conn:
            row = conn.execute(
                "SELECT id FROM wb_sessions WHERE id = ? AND status != 'deleted'", (session_id,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE wb_sessions SET mode = ?, updated_at = ? WHERE id = ?",
                (mode, _now(), session_id),
            )
        return mode

    # ------------------------------------------------------------------
    # 已挂数据包（wb_session_packs）：一个会话可挂多场，重复挂同一场按覆盖处理
    # ------------------------------------------------------------------

    @staticmethod
    def list_packs(session_id: int) -> list[dict]:
        """会话已挂的全部数据包（按挂载顺序）。

        Returns:
            [{fixture_id, title, source, built_at, created_at, pack(解析后的 dict)}]
            pack_json 损坏时 pack 为 None（保留行，让前端知道"这场的包读不出来"）。
        """
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM wb_session_packs WHERE session_id = ? ORDER BY id ASC", (session_id,)
            ).fetchall()
        packs: list[dict] = []
        for row in rows:
            try:
                pack = json.loads(row["pack_json"]) if row["pack_json"] else None
            except json.JSONDecodeError:
                pack = None
            packs.append({
                "fixture_id": row["fixture_id"],
                "title": row["title"],
                "source": row["source"],
                "built_at": row["built_at"],
                "created_at": row["created_at"],
                "pack": pack,
            })
        return packs

    @staticmethod
    def has_packs(session_id: int) -> bool:
        """会话是否已挂至少一份数据包。"""
        with db() as conn:
            row = conn.execute(
                "SELECT 1 FROM wb_session_packs WHERE session_id = ? LIMIT 1", (session_id,)
            ).fetchone()
        return row is not None

    @staticmethod
    def save_pack(session_id: int, fixture_id: str, pack: dict, *,
                  title: str = "", source: str = "", built_at: int | None = None) -> dict:
        """挂载（或覆盖）一场比赛的数据包，返回挂载后的元信息（不含包体）。

        Args:
            session_id: 会话 id。
            fixture_id: 带源前缀的比赛 ID（demo:1208366）。
            pack: 标准数据包（qxc.matchpack.v1 + pack_meta）。
            title: 展示用标题（如「布莱顿 vs 纽卡斯尔」）。
            source: 数据来源标签（demo / qxc_cloud / local / 插件源 id）。
            built_at: 包的构建时间（取自 pack_meta.built_at，缺失时用当前时间）。

        Returns:
            {fixture_id, title, source, built_at, created_at} 元信息。
        """
        ts = _now()
        if not built_at:  # None 与 0 都当"没给"：改用 pack_meta.built_at，再不行用当前时间
            meta = pack.get("pack_meta") if isinstance(pack, dict) else None
            built_at = coerce_epoch((meta or {}).get("built_at"), ts)
        built_at = coerce_epoch(built_at, ts)
        with db() as conn:
            conn.execute(
                "INSERT INTO wb_session_packs"
                " (session_id, fixture_id, title, pack_json, source, built_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(session_id, fixture_id) DO UPDATE SET"
                " title = excluded.title, pack_json = excluded.pack_json,"
                " source = excluded.source, built_at = excluded.built_at",
                (session_id, fixture_id, title, json.dumps(pack, ensure_ascii=False),
                 source, int(built_at), ts),
            )
            conn.execute(
                "UPDATE wb_sessions SET updated_at = ?,"
                " status = CASE WHEN status = 'archived' THEN 'active' ELSE status END"
                " WHERE id = ?",
                (ts, session_id),
            )
        return {"fixture_id": fixture_id, "title": title, "source": source,
                "built_at": int(built_at), "created_at": ts}

    @staticmethod
    def delete_pack(session_id: int, fixture_id: str) -> bool:
        """卸下一场比赛的数据包，返回是否存在并被删除。"""
        with db() as conn:
            cur = conn.execute(
                "DELETE FROM wb_session_packs WHERE session_id = ? AND fixture_id = ?",
                (session_id, fixture_id),
            )
            exists = cur.rowcount > 0
            if exists:
                conn.execute("UPDATE wb_sessions SET updated_at = ? WHERE id = ?", (_now(), session_id))
        return exists

    @staticmethod
    def search(q: str, limit: int = SEARCH_MAX_SESSIONS) -> list[dict]:
        """跨会话全文检索：匹配消息正文与成果正文，按会话聚合命中片段。

        仅返回片段（不返回全文），侧栏点击后按会话 ID 跳转；
        命中会话按最近活跃倒序，每会话最多 SEARCH_MAX_HITS 条片段。
        """
        query = (q or "").strip()
        if not query:
            return []
        limit = max(1, min(int(limit), SEARCH_MAX_SESSIONS))
        pattern = _like_pattern(query)
        hits_by_session: dict[int, dict] = {}

        def _push(row, kind: str, source_id: int, text: str) -> None:
            """把一条命中挂到会话下（容量与条数上限在此统一收口）。"""
            sid = row["session_id"]
            bucket = hits_by_session.setdefault(
                sid,
                {
                    "session_id": sid,
                    "title": row["title"],
                    "updated_at": row["updated_at"],
                    "hits": [],
                },
            )
            if len(bucket["hits"]) >= SEARCH_MAX_HITS:
                return
            bucket["hits"].append(
                {"kind": kind, "source_id": source_id, "snippet": snippet(text, query)}
            )

        with db() as conn:
            # 消息正文（用户提问 + 助手推演全文）
            msg_rows = conn.execute(
                "SELECT m.id, m.session_id, m.role, m.content, s.title, s.updated_at"
                " FROM wb_messages m JOIN wb_sessions s ON s.id = m.session_id"
                " WHERE s.status != 'deleted' AND m.content LIKE ? ESCAPE '\\'"
                " ORDER BY s.updated_at DESC, m.id DESC LIMIT 300",
                (pattern,),
            ).fetchall()
            for row in msg_rows:
                _push(row, f"message:{row['role']}", row["id"], row["content"])

            # 成果正文（复盘归档里的 Markdown）
            rep_rows = conn.execute(
                "SELECT r.id, r.session_id, r.title AS report_title, r.content_md, s.title, s.updated_at"
                " FROM wb_reports r JOIN wb_sessions s ON s.id = r.session_id"
                " WHERE s.status != 'deleted'"
                " AND (r.content_md LIKE ? ESCAPE '\\' OR r.title LIKE ? ESCAPE '\\')"
                " ORDER BY s.updated_at DESC, r.id DESC LIMIT 100",
                (pattern, pattern),
            ).fetchall()
            for row in rep_rows:
                # 标题命中时优先给标题片段（正文里可能没有关键词）
                text = row["content_md"]
                if query.lower() not in (text or "").lower():
                    text = f"{row['report_title']}（成果标题命中）"
                _push(row, f"report:{row['report_title']}", row["id"], text)

        ordered = sorted(hits_by_session.values(), key=lambda b: b["updated_at"], reverse=True)
        return ordered[:limit]


# ---------------------------------------------------------------------------
# 跨会话全文检索（消息正文 + 成果正文）
# ---------------------------------------------------------------------------


def _like_pattern(q: str) -> str:
    """构造 LIKE 模式：转义 % _ \\ 三个通配字符（配合 ESCAPE '\\' 使用）。"""
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def snippet(text: str, q: str) -> str:
    """截取关键词周围片段（大小写不敏感），压缩空白便于侧栏单行展示。"""
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    idx = flat.lower().find(q.lower())
    if idx < 0:
        return flat[: SNIPPET_RADIUS * 2] + ("…" if len(flat) > SNIPPET_RADIUS * 2 else "")
    start = max(0, idx - SNIPPET_RADIUS)
    end = min(len(flat), idx + len(q) + SNIPPET_RADIUS)
    return ("…" if start > 0 else "") + flat[start:end] + ("…" if end < len(flat) else "")
