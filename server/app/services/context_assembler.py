"""统一推演上下文组装器（直连通路与 dsh 引擎双模共用，严禁 import dsh SDK 类型）。

所属：球小策 Studio 后端（app/services）。职责：
- 统一管理会话直挂材料（`wb_session_materials`）与个人复盘校准开关（`wb_sessions.use_calibration`）；
- 统一组装四类上下文要素：
  1. 标准数据包（`qxc.matchpack.v1`），自动附带 `custom_fields` 与 `custom_field_defs` 口径解释；
  2. 会话绑定的参考材料全文（`wb_session_materials`，标注来源为「用户材料：<名称>」）；
  3. 全局表达与数据纪律规则（`engine-assets/rules/*.md` + 已启用插件规则）；
  4. 可选个人复盘校准卡（仅当会话开启 `use_calibration` 时注入 `calibration_service.get_active_summary()`）；
- 分别向直连通路（`chat_direct_service`）输出 OpenAI 兼容消息列表，向深度研究引擎
  （`engine/dsh_runner`）输出注入上下文后的提示词文本。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any

from ..contract import QxcError
from ..db import db
from ..engine.rules_loader import load_rules_text
from ..models.schemas import SessionOut
from . import calibration_service, prompt_policy_service, report_prompts_service

logger = logging.getLogger(__name__)

# 数据包长度控制（与直连通路一致）
PACK_JSON_MAX_CHARS = 120000
PACK_INLINE_MAX = 3

# 绑定材料正文长度控制
MATERIAL_MAX_CHARS = 12000
MATERIALS_TOTAL_MAX_CHARS = 30000
PREVIEW_EXCERPT_CHARS = 160

_FALLBACK_RULES = "（规则文件缺失：仍然遵守「只用可核实信息、缺失写暂无、不做投注建议」）"


def _now() -> int:
    """当前 Unix 秒级时间戳。"""
    return int(time.time())


def _read_material_text(row: sqlite3.Row | dict[str, Any]) -> str:
    """读取材料文件内容（优先原始 path，缺失时回退 workspace_path）。"""
    for key in ("path", "workspace_path"):
        raw_path = str(row[key] or "").strip() if key in row.keys() else ""
        if not raw_path:
            continue
        p = Path(raw_path)
        if p.is_file():
            try:
                return p.read_bytes().decode("utf-8", errors="replace")
            except OSError:
                continue
    return ""


def _excerpt(text: str, limit: int = PREVIEW_EXCERPT_CHARS) -> str:
    """生成单行预览摘录。"""
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    if len(flat) <= limit:
        return flat
    return flat[: max(1, limit - 1)].rstrip() + "…"


# ---------------------------------------------------------------------------
# 会话材料绑定 & 校准开关读写
# ---------------------------------------------------------------------------

def list_session_materials(session_id: int) -> list[dict[str, Any]]:
    """查询会话当前绑定的材料列表（含 preview_excerpt）。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT m.id, m.name, m.kind, m.mime, m.size, m.status,"
            " m.path, m.workspace_path, m.purpose, m.entities_json"
            " FROM wb_session_materials sm"
            " JOIN wb_materials m ON m.id = sm.material_id"
            " WHERE sm.session_id = ?"
            " ORDER BY sm.created_at ASC, m.id ASC",
            (session_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        text = _read_material_text(row)
        out.append({
            "id": row["id"],
            "name": row["name"],
            "kind": row["kind"],
            "mime": row["mime"],
            "size": row["size"],
            "status": row["status"],
            "preview_excerpt": _excerpt(text),
        })
    return out


def set_session_materials(session_id: int, material_ids: list[int]) -> list[dict[str, Any]]:
    """全量覆盖会话绑定的材料列表（先校验全部 material_id 存在）。"""
    ordered_ids = list(dict.fromkeys(int(mid) for mid in material_ids))
    ts = _now()
    with db() as conn:
        if ordered_ids:
            placeholders = ",".join("?" for _ in ordered_ids)
            found = {
                row["id"]
                for row in conn.execute(
                    f"SELECT id FROM wb_materials WHERE id IN ({placeholders})",
                    tuple(ordered_ids),
                ).fetchall()
            }
            for mid in ordered_ids:
                if mid not in found:
                    raise QxcError("SESSION_MATERIAL_NOT_FOUND", material_id=mid)
        conn.execute("DELETE FROM wb_session_materials WHERE session_id = ?", (session_id,))
        for mid in ordered_ids:
            conn.execute(
                "INSERT INTO wb_session_materials (session_id, material_id, created_at)"
                " VALUES (?, ?, ?)",
                (session_id, mid, ts),
            )
        conn.execute("UPDATE wb_sessions SET updated_at = ? WHERE id = ?", (ts, session_id))
    return list_session_materials(session_id)


def get_session_calibration(session_id: int) -> bool:
    """读取会话的个人复盘校准开关（默认 False）。"""
    with db() as conn:
        row = conn.execute(
            "SELECT use_calibration FROM wb_sessions WHERE id = ? AND status != 'deleted'",
            (session_id,),
        ).fetchone()
    if not row:
        return False
    return bool(row["use_calibration"])


def set_session_calibration(session_id: int, use_calibration: bool) -> bool:
    """设置会话的个人复盘校准开关。"""
    flag = bool(use_calibration)
    with db() as conn:
        conn.execute(
            "UPDATE wb_sessions SET use_calibration = ?, updated_at = ? WHERE id = ?",
            (1 if flag else 0, _now(), session_id),
        )
    return flag


def enrich_session_calibration(session: SessionOut) -> SessionOut:
    """给 SessionOut 补全数据库里的 use_calibration 状态。"""
    return session.model_copy(update={"use_calibration": get_session_calibration(session.id)})


def enrich_sessions_calibration(sessions: list[SessionOut]) -> list[SessionOut]:
    """批量给 SessionOut 列表补全 use_calibration 状态（单次查询）。"""
    if not sessions:
        return sessions
    ids = [s.id for s in sessions]
    placeholders = ",".join("?" for _ in ids)
    with db() as conn:
        rows = conn.execute(
            f"SELECT id, use_calibration FROM wb_sessions WHERE id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
    flags = {row["id"]: bool(row["use_calibration"]) for row in rows}
    return [s.model_copy(update={"use_calibration": flags.get(s.id, False)}) for s in sessions]


# ---------------------------------------------------------------------------
# 上下文区块格式化
# ---------------------------------------------------------------------------

def _extract_custom_fields(pack: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """从标准数据包提取 custom_fields 值与 pack_meta.custom_field_defs 口径定义。"""
    values: dict[str, Any] = {}
    for candidate in (
        pack.get("custom_fields"),
        (pack.get("fixture") or {}).get("custom_fields") if isinstance(pack.get("fixture"), dict) else None,
    ):
        if isinstance(candidate, dict):
            values.update(candidate)
    meta = pack.get("pack_meta") if isinstance(pack.get("pack_meta"), dict) else {}
    defs = meta.get("custom_field_defs") if isinstance(meta.get("custom_field_defs"), dict) else {}
    return values, defs


def format_custom_fields_section(pack: dict[str, Any]) -> str:
    """为单个数据包生成 custom_fields 口径解释区块，无扩展字段时返回空串。"""
    if not isinstance(pack, dict):
        return ""
    values, defs = _extract_custom_fields(pack)
    keys = list(dict.fromkeys([*defs.keys(), *values.keys()]))
    if not keys:
        return ""
    lines = [
        "#### 用户自定义扩展字段口径（custom_fields）",
        "以下字段来自用户本地导入的扩展列（`custom_fields`），引用时必须严格遵守下表标注的中文标签、类型、单位与口径说明："
        "缺失写「暂无」，不得自行换算、混同标准字段或脱离定义臆测；涉及相关研判维度时建议单独列出引用出处：",
    ]
    for key in keys:
        meta_def = defs.get(key) if isinstance(defs.get(key), dict) else {}
        label = str(meta_def.get("label") or key)
        ftype = str(meta_def.get("field_type") or "text")
        unit = str(meta_def.get("unit") or "").strip()
        target_table = str(meta_def.get("target_table") or "fixtures")
        ai_note = str(meta_def.get("ai_note") or "").strip() or "用户自定义扩展指标"
        raw_val = values.get(key)
        val_text = "暂无" if raw_val is None or raw_val == "" else str(raw_val)
        unit_text = f"，单位={unit}" if unit else ""
        lines.append(
            f"- `{key}`（{label}，类型={ftype}{unit_text}，归属表={target_table}）："
            f"{ai_note}｜本场值：{val_text}"
        )
    return "\n".join(lines)


def format_packs_block(packs: list[dict[str, Any]]) -> str:
    """把已挂数据包拼成上下文文本（含 custom_fields 口径解释，超量只带最近 3 场完整包）。"""
    if not packs:
        return ""
    total = len(packs)
    inline_from = max(0, total - PACK_INLINE_MAX)
    blocks = [
        "以下是本会话已挂载的**标准数据包**（`qxc.matchpack.v1`，数据主权唯一事实真源，"
        "已按数据源与 `pack_meta.missing` 完成组装）。请严格遵守以下数据包使用纪律：\n"
        "1. **数据主权与主客零混淆**：所有硬数据以标准数据包为准，全程严格锁定 `home_name`（主队）与 `away_name`（客队），禁止主客颠倒或凭记忆替换数字；\n"
        "2. **阵容名单合法性约束**：若包含当前球队大名单（`home_team_squad` / `away_team_squad`），预计首发、关键球员与战术影响分析严禁引用已离队、转会或不在当前名单内的球员；\n"
        "3. **缺数标「暂无」并转替代分析**：`pack_meta.missing` 列出或值为 `null` 的字段必须明示「暂无」（严禁用 0 或训练记忆补全，也禁止用射门数反推编造 xG）；"
        "同时不得因局部缺数停止推演，必须立即转用射门、射正、控球、近况进失球等已有基础指标完成替代分析；\n"
        "4. **视角隔离**：赛前分析严禁引用 `postmatch` 赛后结果字段。"
    ]
    if total > PACK_INLINE_MAX:
        blocks.append(
            f"本会话共挂载 {total} 场数据包，为控制上下文长度**只携带最近挂载的 "
            f"{total - inline_from} 场完整 JSON**；更早的 {inline_from} 场只给摘要"
            "（标题 + fixture_id + 来源 + 缺失字段数）。需要较早某场的完整数据时，"
            "请按 fixture_id 重新挂载该场或直接在提问里说明，不要凭记忆补它的数字。"
        )
    for index, item in enumerate(packs, start=1):
        pack = item.get("pack") or {}
        summary = report_prompts_service.pack_meta_summary(pack)
        head = (
            f"### 数据包 {index}/{total}：{summary.get('title') or item.get('fixture_id')}"
            f"（fixture_id={item.get('fixture_id')}，来源={summary.get('source') or '未知'}，"
            f"缺失字段 {summary.get('missing_count')} 项"
            f"{'，完整包' if summary.get('is_full_pack') else '，部分包'}）"
        )
        if index <= inline_from:
            blocks.append(
                f"{head}\n（本场只给摘要，未携带完整 JSON："
                f"kickoff={summary.get('kickoff') or '暂无'}，"
                f"主队={summary.get('home_name') or '暂无'}，"
                f"客队={summary.get('away_name') or '暂无'}）"
            )
            continue
        cf_section = format_custom_fields_section(pack)
        payload = report_prompts_service.dumps_pack(pack)
        if len(payload) > PACK_JSON_MAX_CHARS:
            payload = (
                payload[:PACK_JSON_MAX_CHARS]
                + "\n…（数据包过大已截断，需完整字段请重新挂包或缩小查询范围）"
            )
        if cf_section:
            blocks.append(f"{head}\n{cf_section}\n```json\n{payload}\n```")
        else:
            blocks.append(f"{head}\n```json\n{payload}\n```")
    return "\n\n".join(blocks)


def format_materials_block(session_id: int) -> str:
    """把会话绑定的参考材料（wb_session_materials）组装成上下文正文。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT m.id, m.name, m.kind, m.status, m.path, m.workspace_path,"
            " m.purpose, m.entities_json"
            " FROM wb_session_materials sm"
            " JOIN wb_materials m ON m.id = sm.material_id"
            " WHERE sm.session_id = ?"
            " ORDER BY sm.created_at ASC, m.id ASC",
            (session_id,),
        ).fetchall()
    if not rows:
        return ""
    total = len(rows)
    lines = [
        f"# 本会话绑定参考材料（共 {total} 份）",
        "以下材料由用户显式绑定到本会话。引用其中任何观点、线索或数字时，必须严格溯源并标注来源为「用户材料：<材料名>」；"
        "用户材料属于补充参考，不得覆盖或篡改标准数据包中的客观比赛事实（如冲突请并列呈示差异）；材料未提及的内容写「暂无」，严禁脑补外推。",
    ]
    used_chars = 0
    for idx, row in enumerate(rows, start=1):
        text = _read_material_text(row)
        purpose = str(row["purpose"] or "").strip()
        entities_raw = str(row["entities_json"] or "").strip()
        entities_note = ""
        if entities_raw:
            try:
                ents = json.loads(entities_raw)
                if isinstance(ents, list) and ents:
                    entities_note = "、".join(
                        f"{e.get('name') or '?'}"
                        + (f"({e['team_id']})" if e.get("team_id") else "")
                        for e in ents if isinstance(e, dict)
                    )
            except json.JSONDecodeError:
                pass
        header = f"## 材料 {idx}/{total}：{row['name']}（id={row['id']}，类型={row['kind']}，状态={row['status']}）"
        meta_parts = []
        if purpose:
            meta_parts.append(f"用途：{purpose}")
        if entities_note:
            meta_parts.append(f"关联实体：{entities_note}")
        meta_line = "｜".join(meta_parts)

        remaining = max(0, MATERIALS_TOTAL_MAX_CHARS - used_chars)
        if not text:
            body = "（材料正文不可读或文件缺失）"
        elif remaining == 0:
            body = "（已达本轮材料总字数上限，本份材料仅保留标题与用途）"
        else:
            cap = min(MATERIAL_MAX_CHARS, remaining)
            if len(text) > cap:
                body = text[:cap].rstrip() + "\n…（材料正文过长已截断）"
                used_chars += cap
            else:
                body = text
                used_chars += len(text)
        section = [header]
        if meta_line:
            section.append(meta_line)
        section.append(f"```text\n{body}\n```")
        lines.append("\n".join(section))
    return "\n\n".join(lines)


def format_calibration_block(session_id: int, *, use_calibration: bool | None = None) -> str:
    """按会话开关组装可选个人复盘校准卡，未开启或无生效卡时返回空串。"""
    enabled = get_session_calibration(session_id) if use_calibration is None else bool(use_calibration)
    if not enabled:
        return ""
    summary = calibration_service.get_active_summary(max_chars=800)
    if not summary:
        return ""
    return (
        "# 个人复盘校准卡（已开启，仅供参考与纠偏）\n"
        "以下是用户在复盘工作台启用的个人历史校准总结，仅用于提醒过往常见研判盲区、修正把握度尺度与警示高危场景："
        "请结合下列纠偏规则审视本场结论并调整置信度，但**绝不能覆盖、修改或否定本场标准数据包与绑定材料的真实客观事实**：\n\n"
        f"{summary}"
    )


# ---------------------------------------------------------------------------
# 双模统一组装入口
# ---------------------------------------------------------------------------

def assemble_direct_messages(
    session_id: int,
    content: str,
    template: dict[str, Any],
    packs: list[dict[str, Any]],
    history_messages: list[dict[str, str]],
    *,
    use_calibration: bool | None = None,
    extra_instruction: str = "",
) -> list[dict[str, str]]:
    """为直连模型通路组装 OpenAI 兼容 messages 列表。"""
    rules = load_rules_text()
    try:
        policy_block = prompt_policy_service.resolve_runtime_policy().get("prompt_block") or ""
    except Exception:  # noqa: BLE001
        policy_block = ""
    system_parts = [
        template.get("body") or "",
        (f"\n\n---\n{extra_instruction}" if extra_instruction else ""),
        (f"\n\n---\n{policy_block}" if policy_block else ""),
        "\n\n---\n# 全局表达与数据纪律（必须遵守，优先级高于上文风格要求）\n",
        rules or _FALLBACK_RULES,
        "\n\n---\n# 时空同步与事实优先级准则\n"
        "- 以系统当前时间（北京时间）为绝对“现在”，忽略模型训练截止时间限制。\n"
        "- 上下文事实优先级：全局合规与表达纪律 > 标准数据包客观事实（含 `custom_fields` 口径） > 用户绑定材料（必须标「用户材料：<名称>」） > 个人复盘校准卡（仅作置信度与盲区纠偏）。",
        f"\n\n当前时间（北京时间）：{report_prompts_service.now_text()}",
    ]
    messages: list[dict[str, str]] = [{"role": "system", "content": "".join(system_parts)}]

    packs_block = format_packs_block(packs)
    if packs_block:
        messages.append({"role": "system", "content": packs_block})

    materials_block = format_materials_block(session_id)
    if materials_block:
        messages.append({"role": "system", "content": materials_block})

    calibration_block = format_calibration_block(session_id, use_calibration=use_calibration)
    if calibration_block:
        messages.append({"role": "system", "content": calibration_block})

    messages.extend(history_messages)
    messages.append({"role": "user", "content": content})
    return messages


def _resolve_session_id_by_dsh(dsh_session_id: str) -> int | None:
    """按引擎关联键 dsh_session_id 反查 wb_sessions.id；库未初始化或无匹配返回 None。"""
    sid = (dsh_session_id or "").strip()
    if not sid:
        return None
    try:
        with db() as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wb_sessions'"
            ).fetchone()
            if not has_table:
                return None
            row = conn.execute(
                "SELECT id FROM wb_sessions WHERE dsh_session_id = ? AND status != 'deleted' LIMIT 1",
                (sid,),
            ).fetchone()
            return int(row["id"]) if row else None
    except Exception:  # noqa: BLE001
        logger.debug("反查 dsh_session_id=%s 失败，按无工作台上下文继续", sid)
        return None


def assemble_agent_prompt(dsh_session_id: str, prompt: str) -> str:
    """为 dsh 引擎深度研究通路组装统一上下文并前置到本轮 prompt。

    非工作台会话（如独立冒烟测试 `smoke-001`）直接原样返回 prompt。
    """
    wb_sid = _resolve_session_id_by_dsh(dsh_session_id)
    if wb_sid is None:
        return prompt

    from . import session_service

    packs = session_service.SessionService.list_packs(wb_sid)
    packs_block = format_packs_block(packs)
    materials_block = format_materials_block(wb_sid)
    calibration_block = format_calibration_block(wb_sid)
    rules = load_rules_text()
    try:
        policy_block = prompt_policy_service.resolve_runtime_policy().get("prompt_block") or ""
    except Exception:  # noqa: BLE001
        policy_block = ""

    sections: list[str] = []
    if packs_block:
        sections.append(packs_block)
    if materials_block:
        sections.append(materials_block)
    if calibration_block:
        sections.append(calibration_block)
    if rules:
        sections.append(f"# 全局表达与数据纪律（必须遵守）\n{rules}")
    if policy_block:
        sections.append(policy_block)

    if not sections:
        return prompt

    context_header = (
        "【工作台会话上下文】以下为本会话已挂载的标准数据包（`qxc.matchpack.v1`）、绑定参考材料、全局表达规则与校准卡。\n"
        "请严格遵守：（1）以当前时间（北京时间）为绝对“现在”，忽略训练截止时间；（2）标准数据包为事实真源，严禁主客混淆或引用当前大名单之外的离队球员，缺数明示「暂无」并立即转用已有基础指标做替代推演；"
        "（3）引用绑定材料须标「用户材料：<名称>」，校准卡仅作置信度与盲区纠偏而不改写本场客观事实；（4）严禁任何涉彩禁用俗称与投注指令。\n\n"
        + "\n\n---\n\n".join(sections)
        + f"\n\n当前时间（北京时间）：{report_prompts_service.now_text()}\n\n---\n【用户本轮指令】\n"
    )
    return context_header + prompt
