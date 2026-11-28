"""个人复盘校准与零 Token 纯 Python 多维聚合回测服务。

所属：球小策 Studio 后端（app/services）。职责：
- 从本地判断库（judgments.db）读取已结算判断记录，纯 Python 零 Token 按
  方法（method_name）、联赛（league_id）、把握度（confidence）、自定义扩展字段
  （custom_fields）四个维度聚合命中率与样本数，并将快照落库 `wb_backtest_snapshots`；
- 管理个人复盘校准卡（`wb_calibration_cards`）：当前生效卡（active）、
  待确认建议（pending）、已忽略（dismissed）与历史归档（archived）；
- 向 `context_assembler` 提供 `get_active_summary(max_chars)` 摘要，仅在会话开启
  `use_calibration` 时注入提示词。

所有回测与自动摘要生成均为确定性纯 Python 计算，不消耗任何模型 Token。
"""
from __future__ import annotations

import json
import os
import sqlite3
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from .. import config as cfg
from ..contract import QxcError
from ..db import db

CONFIDENCE_ALIASES = {
    "high": "高", "h": "高", "高": "高", "强": "高",
    "medium": "中", "mid": "中", "m": "中", "中": "中", "中等": "中",
    "low": "低", "l": "低", "低": "低", "弱": "低",
}
_NUMERIC_DIRECT_BUCKET_LIMIT = 4


def _now() -> int:
    """当前 Unix 秒级时间戳。"""
    return int(time.time())


def judgments_db_path() -> Path:
    """判断库路径：跟随 DATA_DIR / QXC_DATA_DIR 隔离迁移。"""
    data_root = str(getattr(cfg, "DATA_DIR", "") or "").strip()
    if data_root:
        return Path(data_root) / "judgments" / "judgments.db"
    env_root = (os.environ.get("QXC_DATA_DIR") or "").strip()
    if env_root:
        return Path(env_root) / "judgments" / "judgments.db"
    return Path(cfg.STUDIO_ROOT) / "judgments" / "judgments.db"


def _row_to_card(row: sqlite3.Row) -> dict[str, Any]:
    """把 wb_calibration_cards 行转为字典。"""
    stats = None
    raw_stats = row["stats_json"]
    if raw_stats:
        try:
            stats = json.loads(raw_stats)
        except json.JSONDecodeError:
            stats = None
    return {
        "id": row["id"],
        "status": row["status"],
        "title": row["title"],
        "content_md": row["content_md"],
        "stats": stats,
        "source": row["source"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _normalize_confidence(raw: object) -> str:
    """把自由文本置信度归一到 高 / 中 / 低 / (未指定)。"""
    text = str(raw or "").strip().lower()
    if not text:
        return "(未指定)"
    return CONFIDENCE_ALIASES.get(text, str(raw or "").strip())


def _parse_snapshot(raw: object) -> dict[str, Any]:
    """容错解析 data_snapshot JSON。"""
    if isinstance(raw, dict):
        return raw
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _extract_snapshot_custom_fields(snap: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """从快照中提取 custom_fields 键值对及 custom_field_defs 元信息。"""
    cf: dict[str, Any] = {}
    for candidate in (
        snap.get("custom_fields"),
        (snap.get("fields") or {}).get("custom_fields") if isinstance(snap.get("fields"), dict) else None,
        (snap.get("fixture") or {}).get("custom_fields") if isinstance(snap.get("fixture"), dict) else None,
    ):
        if isinstance(candidate, dict):
            cf.update(candidate)
    meta = snap.get("pack_meta") if isinstance(snap.get("pack_meta"), dict) else {}
    defs = meta.get("custom_field_defs") if isinstance(meta.get("custom_field_defs"), dict) else {}
    return cf, defs


def _new_bucket(key: str, label: str = "") -> dict[str, Any]:
    """初始化单个统计桶。"""
    return {
        "key": key,
        "label": label or key,
        "settled": 0,
        "hits": 0,
        "misses": 0,
        "pushes": 0,
    }


def _tally_bucket(bucket: dict[str, Any], outcome: str) -> None:
    """累加一条已结算判断到统计桶。"""
    bucket["settled"] += 1
    if outcome == "hit":
        bucket["hits"] += 1
    elif outcome == "miss":
        bucket["misses"] += 1
    elif outcome == "push":
        bucket["pushes"] += 1


def _finalize_buckets(buckets: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """计算命中率并按样本数倒序、key 升序输出。"""
    out: list[dict[str, Any]] = []
    for item in buckets.values():
        decisive = item["hits"] + item["misses"]
        item["hit_rate"] = round(item["hits"] / decisive, 4) if decisive else None
        out.append(item)
    out.sort(key=lambda x: (-x["settled"], str(x["key"])))
    return out


def _bucket_custom_field_samples(
    samples_by_field: dict[str, list[tuple[Any, str]]],
    field_labels: dict[str, str],
) -> list[dict[str, Any]]:
    """按 custom_fields 字段与取值分桶聚合命中率。

    连续数值字段超过 4 个不同取值时按中位数分为「高 (≥中位)」与「低 (<中位)」，
    其余（标签/布尔/离散少值）按实际取值分桶。
    """
    out: list[dict[str, Any]] = []
    for cf_key in sorted(samples_by_field):
        samples = samples_by_field[cf_key]
        label = field_labels.get(cf_key) or cf_key
        numeric_vals = [
            float(v) for v, _ in samples
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
        use_median_bins = (
            len(numeric_vals) == len(samples)
            and len(set(numeric_vals)) > _NUMERIC_DIRECT_BUCKET_LIMIT
        )
        median_val = statistics.median(numeric_vals) if use_median_bins else None
        grouped: dict[str, dict[str, Any]] = {}
        for val, outcome in samples:
            if isinstance(val, bool):
                bucket_name = "是" if val else "否"
            elif use_median_bins and median_val is not None:
                fval = float(val)
                bucket_name = f"高 (≥{median_val:g})" if fval >= median_val else f"低 (<{median_val:g})"
            else:
                bucket_name = str(val)
            bkey = f"{cf_key}:{bucket_name}"
            if bkey not in grouped:
                grouped[bkey] = {
                    "key": bkey,
                    "field_key": cf_key,
                    "field_label": label,
                    "bucket": bucket_name,
                    "label": f"{label} = {bucket_name}",
                    "settled": 0,
                    "hits": 0,
                    "misses": 0,
                    "pushes": 0,
                }
            _tally_bucket(grouped[bkey], outcome)
        out.extend(_finalize_buckets(grouped))
    out.sort(key=lambda x: (-x["settled"], str(x["field_key"]), str(x["bucket"])))
    return out


def _read_judgment_rows() -> tuple[list[dict[str, Any]], int, int]:
    """从判断库只读拉取已结算活跃记录及待结算/作废计数。"""
    db_path = judgments_db_path()
    if not db_path.is_file():
        return [], 0, 0
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='judgments'"
        ).fetchone()
        if not has_table:
            return [], 0, 0
        settled = [
            dict(r) for r in conn.execute(
                "SELECT id, fixture_id, match_label, league_id, direction, line, confidence,"
                " method_name, data_snapshot, snapshot_complete, outcome"
                " FROM judgments WHERE status = 'active' AND outcome IN ('hit', 'miss', 'push')"
            ).fetchall()
        ]
        pending = conn.execute(
            "SELECT COUNT(*) FROM judgments WHERE status = 'active'"
            " AND (outcome IS NULL OR outcome = '' OR outcome = 'pending')"
        ).fetchone()[0]
        void_cnt = conn.execute(
            "SELECT COUNT(*) FROM judgments WHERE status = 'active' AND outcome = 'void'"
        ).fetchone()[0]
        return settled, int(pending or 0), int(void_cnt or 0)
    finally:
        conn.close()


def _aggregate_backtest(trigger_source: str) -> dict[str, Any]:
    """执行零 Token 纯 Python 多维聚合回测并生成报告字典。"""
    rows, pending_count, void_count = _read_judgment_rows()
    by_method: dict[str, dict[str, Any]] = {}
    by_league: dict[str, dict[str, Any]] = {}
    by_confidence: dict[str, dict[str, Any]] = {}
    cf_samples: dict[str, list[tuple[Any, str]]] = defaultdict(list)
    cf_labels: dict[str, str] = {}

    total_hits = total_misses = total_pushes = exploratory_count = 0
    for row in rows:
        outcome = str(row.get("outcome") or "")
        if outcome == "hit":
            total_hits += 1
        elif outcome == "miss":
            total_misses += 1
        elif outcome == "push":
            total_pushes += 1
        if not row.get("snapshot_complete"):
            exploratory_count += 1

        snap = _parse_snapshot(row.get("data_snapshot"))
        fields_meta = snap.get("fields") if isinstance(snap.get("fields"), dict) else {}

        method_key = str(row.get("method_name") or "").strip() or "(未指定)"
        if method_key not in by_method:
            by_method[method_key] = _new_bucket(method_key)
        _tally_bucket(by_method[method_key], outcome)

        league_id = str(row.get("league_id") or "").strip() or "(未指定)"
        league_name = str(fields_meta.get("league_name") or "").strip()
        if league_id not in by_league:
            by_league[league_id] = _new_bucket(league_id, league_name or league_id)
        elif league_name and by_league[league_id]["label"] == league_id:
            by_league[league_id]["label"] = league_name
        _tally_bucket(by_league[league_id], outcome)

        conf_key = _normalize_confidence(row.get("confidence"))
        if conf_key not in by_confidence:
            by_confidence[conf_key] = _new_bucket(conf_key)
        _tally_bucket(by_confidence[conf_key], outcome)

        cf_dict, cf_defs = _extract_snapshot_custom_fields(snap)
        for k, d in cf_defs.items():
            if isinstance(d, dict) and d.get("label"):
                cf_labels.setdefault(str(k), str(d["label"]))
        for k, val in cf_dict.items():
            if val is None or val == "":
                continue
            cf_samples[str(k)].append((val, outcome))

    total_settled = len(rows)
    total_decisive = total_hits + total_misses
    overall_hit_rate = round(total_hits / total_decisive, 4) if total_decisive else None
    ts = _now()
    return {
        "trigger_source": trigger_source,
        "total_settled": total_settled,
        "total_decisive": total_decisive,
        "hits": total_hits,
        "misses": total_misses,
        "pushes": total_pushes,
        "pending_count": pending_count,
        "void_count": void_count,
        "exploratory_count": exploratory_count,
        "overall_hit_rate": overall_hit_rate,
        "by_method": _finalize_buckets(by_method),
        "by_league": _finalize_buckets(by_league),
        "by_confidence": _finalize_buckets(by_confidence),
        "by_custom_fields": _bucket_custom_field_samples(cf_samples, cf_labels),
        "note": "零 Token 纯 Python 聚合回测；命中率分母不含走水（push）；撤回与被取代版本不计。",
        "created_at": ts,
    }


def compute_backtest_report(refresh: bool = False, trigger_source: str = "manual") -> dict:
    """计算或读取最新多维聚合回测报告（零 Token 纯 Python 实现）。

    Args:
        refresh: True 时强制重扫 judgments.db 并写入新快照；False 时优先返回最近一次快照。
        trigger_source: 触发来源（manual / scheduler / calibration_auto）。

    Returns:
        含总计指标与 by_method / by_league / by_confidence / by_custom_fields 的回测字典。
    """
    if not refresh:
        with db() as conn:
            row = conn.execute(
                "SELECT * FROM wb_backtest_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is not None:
            try:
                cached = json.loads(row["summary_json"])
                if isinstance(cached, dict):
                    cached.setdefault("snapshot_id", row["id"])
                    cached.setdefault("trigger_source", row["trigger_source"])
                    cached.setdefault("created_at", row["created_at"])
                    return cached
            except json.JSONDecodeError:
                pass

    report = _aggregate_backtest(trigger_source)
    summary_json = json.dumps(report, ensure_ascii=False)
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_backtest_snapshots"
            " (trigger_source, total_settled, overall_hit_rate, summary_json, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                trigger_source,
                report["total_settled"],
                report["overall_hit_rate"],
                summary_json,
                report["created_at"],
            ),
        )
        report["snapshot_id"] = cur.lastrowid
    return report


def _render_auto_calibration_md(report: dict[str, Any]) -> str:
    """基于纯 Python 回测统计确定性生成复盘校准卡 Markdown（零 Token）。"""
    total = int(report.get("total_settled") or 0)
    rate = report.get("overall_hit_rate")
    rate_text = f"{rate * 100:.1f}%" if isinstance(rate, (int, float)) else "暂无"
    lines = [
        f"- 历史已结算样本：{total} 场（决胜 {report.get('total_decisive', 0)} 场，总体命中率 {rate_text}）。",
    ]
    for dim_label, key in (
        ("方法维度", "by_method"),
        ("联赛维度", "by_league"),
        ("把握度维度", "by_confidence"),
        ("扩展字段维度", "by_custom_fields"),
    ):
        items = [x for x in (report.get(key) or []) if x.get("hit_rate") is not None]
        if not items:
            continue
        best = max(items, key=lambda x: (x["hit_rate"], x["settled"]))
        worst = min(items, key=lambda x: (x["hit_rate"], -x["settled"]))
        lines.append(
            f"- {dim_label}：较高「{best['label']}」({best['hit_rate']*100:.1f}%, {best['settled']} 场)；"
            f"较低「{worst['label']}」({worst['hit_rate']*100:.1f}%, {worst['settled']} 场)。"
        )
    if total == 0:
        lines.append("- 暂无已结算样本，现阶段请保持保守置信度并优先核实数据包缺口。")
    else:
        lines.append("- 校准提示：对历史命中率偏低的分类主动降低一档把握度，并在风险提示中列明样本与数据缺口。")
    return "\n".join(lines)


def get_calibration_bundle() -> dict:
    """读取个人复盘校准卡总览：当前生效卡与待确认建议列表。"""
    with db() as conn:
        active_row = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE status = 'active' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        pending_rows = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE status = 'pending' ORDER BY id DESC LIMIT 50"
        ).fetchall()
    return {
        "active": _row_to_card(active_row) if active_row else None,
        "suggestions": [_row_to_card(r) for r in pending_rows],
    }


def get_active_summary(max_chars: int = 800) -> str:
    """获取当前生效个人校准卡的裁剪摘要文本，无生效卡时返回空串。"""
    with db() as conn:
        row = conn.execute(
            "SELECT title, content_md FROM wb_calibration_cards"
            " WHERE status = 'active' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return ""
    body = (row["content_md"] or "").strip()
    if not body:
        return ""
    title = (row["title"] or "").strip()
    text = f"【{title}】\n{body}" if title else body
    limit = max(60, int(max_chars))
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def save_active_calibration(title: str = "", content_md: str = "", auto_generate: bool = False) -> dict:
    """保存或自动生成当前生效的个人复盘校准卡（覆盖旧 active 为 archived）。"""
    stats: dict[str, Any] | None = None
    body = (content_md or "").strip()
    resolved_title = (title or "").strip()
    source = "manual"
    if auto_generate:
        source = "auto"
        report = compute_backtest_report(refresh=True, trigger_source="calibration_auto")
        stats = {
            "snapshot_id": report.get("snapshot_id"),
            "total_settled": report.get("total_settled"),
            "overall_hit_rate": report.get("overall_hit_rate"),
        }
        if not body:
            body = _render_auto_calibration_md(report)
        if not resolved_title:
            resolved_title = "个人复盘校准卡（自动汇总）"
    if not body:
        raise QxcError("BAD_REQUEST", detail="校准卡正文不能为空")
    if not resolved_title:
        resolved_title = "个人复盘校准卡"

    ts = _now()
    stats_json = json.dumps(stats, ensure_ascii=False) if stats is not None else None
    with db() as conn:
        conn.execute(
            "UPDATE wb_calibration_cards SET status = 'archived', updated_at = ? WHERE status = 'active'",
            (ts,),
        )
        cur = conn.execute(
            "INSERT INTO wb_calibration_cards"
            " (status, title, content_md, stats_json, source, created_at, updated_at)"
            " VALUES ('active', ?, ?, ?, ?, ?, ?)",
            (resolved_title, body, stats_json, source, ts, ts),
        )
        row = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return _row_to_card(row)


def record_pending_suggestion(title: str, content_md: str, stats: dict | None = None) -> dict:
    """记录一条待用户确认的复盘校准建议（status=pending）。"""
    body = (content_md or "").strip()
    if not body:
        raise QxcError("BAD_REQUEST", detail="校准建议正文不能为空")
    resolved_title = (title or "").strip() or "复盘校准建议"
    ts = _now()
    stats_json = json.dumps(stats, ensure_ascii=False) if stats is not None else None
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_calibration_cards"
            " (status, title, content_md, stats_json, source, created_at, updated_at)"
            " VALUES ('pending', ?, ?, ?, 'scheduler', ?, ?)",
            (resolved_title, body, stats_json, ts, ts),
        )
        row = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return _row_to_card(row)


def apply_suggestion(card_id: int) -> dict:
    """采纳一条待确认校准建议，使其成为当前唯一生效校准卡。"""
    ts = _now()
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE id = ?", (card_id,)
        ).fetchone()
        if not row:
            raise QxcError("NOT_FOUND", resource="校准建议")
        if row["status"] == "dismissed":
            raise QxcError("BAD_REQUEST", detail="该校准建议已被忽略，无法采纳")
        if row["status"] == "active":
            return _row_to_card(row)
        conn.execute(
            "UPDATE wb_calibration_cards SET status = 'archived', updated_at = ?"
            " WHERE status = 'active' AND id != ?",
            (ts, card_id),
        )
        conn.execute(
            "UPDATE wb_calibration_cards SET status = 'active', updated_at = ? WHERE id = ?",
            (ts, card_id),
        )
        updated = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE id = ?", (card_id,)
        ).fetchone()
    return _row_to_card(updated)


def dismiss_suggestion(card_id: int) -> dict:
    """忽略一条待确认校准建议（标记为 dismissed）。"""
    ts = _now()
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE id = ?", (card_id,)
        ).fetchone()
        if not row:
            raise QxcError("NOT_FOUND", resource="校准建议")
        if row["status"] == "active":
            raise QxcError("BAD_REQUEST", detail="当前生效的校准卡不能直接按建议忽略")
        conn.execute(
            "UPDATE wb_calibration_cards SET status = 'dismissed', updated_at = ? WHERE id = ?",
            (ts, card_id),
        )
        updated = conn.execute(
            "SELECT * FROM wb_calibration_cards WHERE id = ?", (card_id,)
        ).fetchone()
    return _row_to_card(updated)
