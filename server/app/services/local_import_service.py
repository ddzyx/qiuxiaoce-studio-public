"""本地数据导入服务：3 层智能清洗 + 宽表拆写 + 自定义字段 + 批次可撤销。

所属：server/app/services（Studio 内置后端，路由见 app/routers/local_import.py）。
数据落点：`<数据根>/plugins/official-local-import/data/data.db`（插件私有数据目录）——
查询由官方数据源插件 `official-local-import` 以只读方式提供，本模块负责嗅探、清洗、校验与写入。

核心链路：
1. 上传嗅探：`upload()` 0 Token 探测 CSV 编码/分隔符与 XLSX Sheet，按 `header_sig` 匹配 `wb_import_recipes`；
2. 推理清洗：`infer_batch_recipe()` 仅取表头 + 前 15 行交由模型（无密钥时优雅降级启发式规则）生成白名单算子 `CleaningRecipe`；
3. 预览隔离：`apply_batch_recipe()` 纯 Python 确定性执行（严禁 eval/exec），坏行进 quarantine 支持 `quarantine.csv` 中文错因下载；
4. 确认拆写：`commit()` 宽表自动拆写 `leagues` / `teams` / `fixtures` / `fixture_stats` + `custom_fields` JSON + `custom_field_defs`；
5. 整批撤销：`revert()` 按 `import_batch_id` 清理本批次写入的各表记录。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from ..contract import QxcError
from ..plugins import builtin as builtin_mod
from . import data_cleaner_service as cleaner

logger = logging.getLogger(__name__)

# 单文件上限 50MB
MAX_FILE_BYTES = 50 * 1024 * 1024
# 预览行数
PREVIEW_ROWS = 50
# 允许的扩展名 → 解析格式
FORMATS = {
    ".csv": "csv", ".xlsx": "xlsx", ".json": "json",
    ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db": "sqlite",
}

# 标准表结构：字段 → (类型, 是否必填)
TABLE_SPEC: dict[str, dict] = {
    "leagues": {
        "label": "联赛",
        "columns": {
            "league_id": ("TEXT", True), "name": ("TEXT", True),
            "name_zh": ("TEXT", False), "season": ("TEXT", False),
            "country": ("TEXT", False),
        },
        "pk": ("league_id",),
    },
    "teams": {
        "label": "球队",
        "columns": {
            "team_id": ("TEXT", True), "name": ("TEXT", True),
            "name_zh": ("TEXT", False), "country": ("TEXT", False),
            "league_id": ("TEXT", False),
        },
        "pk": ("team_id",),
    },
    "fixtures": {
        "label": "赛程",
        "columns": {
            "fixture_id": ("TEXT", True), "date": ("TEXT", True),
            "league_id": ("TEXT", False), "season": ("TEXT", False),
            "kickoff_ts": ("TEXT", False), "round": ("TEXT", False),
            "home_team_id": ("TEXT", True), "away_team_id": ("TEXT", True),
            "home_goals": ("INTEGER", False), "away_goals": ("INTEGER", False),
            "halftime_home": ("INTEGER", False), "halftime_away": ("INTEGER", False),
            "status": ("TEXT", False), "venue_name": ("TEXT", False),
            "referee": ("TEXT", False), "lottery_code": ("TEXT", False),
        },
        "pk": ("fixture_id",),
    },
    "fixture_stats": {
        "label": "单场技术统计",
        "columns": {
            "fixture_id": ("TEXT", True), "team_id": ("TEXT", True),
            "goals": ("INTEGER", False), "xg": ("REAL", False),
            "shots": ("INTEGER", False), "possession": ("REAL", False),
        },
        "pk": ("fixture_id", "team_id"),
    },
    "injuries": {
        "label": "伤停",
        "columns": {
            "team_id": ("TEXT", True), "player_name": ("TEXT", True),
            "snapshot_date": ("TEXT", False), "injury_type": ("TEXT", False),
            "status": ("TEXT", False), "expected_return": ("TEXT", False),
        },
        "pk": ("team_id", "player_name", "snapshot_date"),
    },
    "squads": {
        "label": "名单",
        "columns": {
            "team_id": ("TEXT", True), "player_name": ("TEXT", True),
            "number": ("INTEGER", False), "position": ("TEXT", False),
            "age": ("INTEGER", False),
        },
        "pk": ("team_id", "player_name"),
    },
    "odds": {
        "label": "市场参考值（指数）",
        "columns": {
            "fixture_id": ("TEXT", True), "market": ("TEXT", True),
            "selection": ("TEXT", True), "odd_value": ("REAL", True),
            "bookmaker": ("TEXT", False), "updated_at": ("TEXT", False),
        },
        "pk": ("fixture_id", "market", "selection"),
    },
}

# 支持 custom_fields 扩展 JSON 列的表
CUSTOM_FIELDS_TABLES: tuple[str, ...] = ("leagues", "teams", "fixtures", "fixture_stats")

# 字段别名（单表自动识别与标准映射使用）
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "league_id": ("league_id", "league", "leagueid", "联赛id", "联赛编号", "赛事id"),
    "name": ("name", "名称", "联赛", "联赛名", "名称中文", "球队", "球队名"),
    "name_zh": ("name_zh", "中文名", "中文名称", "中文"),
    "country": ("country", "国家", "地区"),
    "season": ("season", "赛季"),
    "team_id": ("team_id", "team", "teamid", "球队id", "球队编号", "队伍id"),
    "fixture_id": ("fixture_id", "match_id", "fixture", "match", "比赛id", "赛事编号", "场次id"),
    "date": ("date", "match_date", "比赛日期", "日期", "开赛日期"),
    "kickoff_ts": ("kickoff_ts", "kickoff", "开赛时间", "开赛时刻"),
    "round": ("round", "轮次"),
    "home_team_id": ("home_team_id", "home_id", "home", "主队id", "主队编号"),
    "away_team_id": ("away_team_id", "away_id", "away", "客队id", "客队编号"),
    "home_goals": ("home_goals", "home_score", "fthg", "主队进球", "主队得分", "主队比分"),
    "away_goals": ("away_goals", "away_score", "ftag", "客队进球", "客队得分", "客队比分"),
    "halftime_home": ("halftime_home", "hthg", "半场主队"),
    "halftime_away": ("halftime_away", "htag", "半场客队"),
    "status": ("status", "状态", "比赛状态"),
    "venue_name": ("venue_name", "venue", "场馆", "球场"),
    "referee": ("referee", "裁判"),
    "lottery_code": ("lottery_code", "cn_lottery_code", "竞彩编号"),
    "goals": ("goals", "进球", "进球数"),
    "xg": ("xg", "预期进球"),
    "shots": ("shots", "射门", "射门数"),
    "possession": ("possession", "控球率", "控球"),
    "player_name": ("player_name", "player", "球员", "球员姓名", "姓名"),
    "snapshot_date": ("snapshot_date", "sync_date", "快照日期", "更新日期"),
    "injury_type": ("injury_type", "伤情", "伤病类型"),
    "expected_return": ("expected_return", "预计回归", "回归时间"),
    "number": ("number", "号码", "球衣号码"),
    "position": ("position", "位置"),
    "age": ("age", "年龄"),
    "market": ("market", "市场", "玩法"),
    "selection": ("selection", "选项", "赛果"),
    "odd_value": ("odd_value", "odds", "指数值", "数值"),
    "bookmaker": ("bookmaker", "bookmaker_name", "机构"),
    "updated_at": ("updated_at", "update_time", "更新时间"),
}

NAME_FIELDS: dict[str, tuple[str, ...]] = {
    "home_team_name": ("home_team", "home_name", "hometeam", "主队", "主队名", "主队名称"),
    "away_team_name": ("away_team", "away_name", "awayteam", "客队", "客队名", "客队名称"),
    "league_name": ("league_name", "competition", "联赛名称", "联赛名", "赛事", "赛事名称"),
}
_NAME_TO_ID = {"home_team_name": "home_team_id", "away_team_name": "away_team_id", "league_name": "league_id"}

_REQUIRED_WEIGHT = 3
_OPTIONAL_WEIGHT = 1

# 各标准表的纯虚构 2 行示范数据（仅用于 ?sample=1 与参考模板）
_FICTIONAL_SAMPLES: dict[str, list[dict[str, Any]]] = {
    "leagues": [
        {"league_id": "L_SIM_1", "name": "幻海超级联赛", "name_zh": "幻海超级联赛", "season": "2026", "country": "虚构国"},
        {"league_id": "L_SIM_2", "name": "星云甲级联赛", "name_zh": "星云甲级联赛", "season": "2026", "country": "虚构国"},
    ],
    "teams": [
        {"team_id": "T_SIM_1", "name": "北岸星舰", "name_zh": "北岸星舰", "country": "虚构国", "league_id": "L_SIM_1"},
        {"team_id": "T_SIM_2", "name": "南岭潮汐", "name_zh": "南岭潮汐", "country": "虚构国", "league_id": "L_SIM_1"},
    ],
    "fixtures": [
        {
            "fixture_id": "F_SIM_101", "date": "2026-08-15", "league_id": "L_SIM_1", "season": "2026",
            "kickoff_ts": "2026-08-15T19:30:00+08:00", "round": "第1轮", "home_team_id": "T_SIM_1",
            "away_team_id": "T_SIM_2", "home_goals": 2, "away_goals": 1, "halftime_home": 1,
            "halftime_away": 0, "status": "FT", "venue_name": "星舰体育场", "referee": "林判", "lottery_code": "",
        },
        {
            "fixture_id": "F_SIM_102", "date": "2026-08-22", "league_id": "L_SIM_1", "season": "2026",
            "kickoff_ts": "2026-08-22T20:00:00+08:00", "round": "第2轮", "home_team_id": "T_SIM_2",
            "away_team_id": "T_SIM_1", "home_goals": "", "away_goals": "", "halftime_home": "",
            "halftime_away": "", "status": "NS", "venue_name": "潮汐竞技场", "referee": "陈判", "lottery_code": "",
        },
    ],
    "fixture_stats": [
        {"fixture_id": "F_SIM_101", "team_id": "T_SIM_1", "goals": 2, "xg": 1.85, "shots": 14, "possession": 56.5},
        {"fixture_id": "F_SIM_101", "team_id": "T_SIM_2", "goals": 1, "xg": 0.92, "shots": 9, "possession": 43.5},
    ],
    "injuries": [
        {"team_id": "T_SIM_1", "player_name": "示例前锋甲", "snapshot_date": "2026-08-14",
         "injury_type": "腿筋拉伤", "status": "out", "expected_return": "2026-08-28"},
        {"team_id": "T_SIM_2", "player_name": "示例中场乙", "snapshot_date": "2026-08-14",
         "injury_type": "停赛", "status": "suspended", "expected_return": "2026-08-22"},
    ],
    "squads": [
        {"team_id": "T_SIM_1", "player_name": "示例前锋甲", "number": 9, "position": "FW", "age": 24},
        {"team_id": "T_SIM_1", "player_name": "示例门将丙", "number": 1, "position": "GK", "age": 29},
    ],
    "odds": [
        {"fixture_id": "F_SIM_102", "market": "1x2", "selection": "home", "odd_value": 2.15,
         "bookmaker": "示例机构A", "updated_at": "2026-08-20T10:00:00+08:00"},
        {"fixture_id": "F_SIM_102", "market": "1x2", "selection": "draw", "odd_value": 3.30,
         "bookmaker": "示例机构A", "updated_at": "2026-08-20T10:00:00+08:00"},
    ],
}


# ---------------------------------------------------------------------------
# 基础辅助与路径
# ---------------------------------------------------------------------------

def _name_id(kind: str, name: str) -> str:
    """按名称派生稳定 ID：去空白后取 sha1 前 10 位（同名同 ID）。"""
    key = " ".join(str(name).split()).lower()
    return f"{kind}-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def _norm(text: Any) -> str:
    """归一化字段名。"""
    return cleaner.norm_header(text)


def _is_blank(value: Any) -> bool:
    """空值判断。"""
    return value is None or (isinstance(value, str) and not value.strip())


def _detect_names(headers: list[str]) -> dict[str, str]:
    """识别赛程文件里的名称列（返回 名称字段 -> 源列名）。"""
    norm = {_norm(h): h for h in headers}
    out: dict[str, str] = {}
    for field, names in NAME_FIELDS.items():
        for alias in names:
            if _norm(alias) in norm:
                out[field] = norm[_norm(alias)]
                break
    return out


def _fill_ids_from_names(rows: list[dict], raw_rows: list[dict], names: dict) -> None:
    """ID 列缺失但有名称列时，按名称派生 ID 写回映射后的行。"""
    for item, raw in zip(rows, raw_rows):
        for name_field, column in names.items():
            id_field = _NAME_TO_ID[name_field]
            name = raw.get(column)
            if _is_blank(item.get(id_field)) and not _is_blank(name):
                kind = "league" if id_field == "league_id" else "team"
                item[id_field] = _name_id(kind, name)
                item[name_field] = str(name).strip()


def _mapped_rows(payload: dict, table: str, mapping: dict) -> tuple[list[dict], dict]:
    """按标准映射转换源行（单表/传统模式）。"""
    rows = _apply_mapping(payload["rows"], mapping)
    if table != "fixtures":
        return rows, {}
    names = {
        f: c for f, c in _detect_names(payload["headers"]).items()
        if _NAME_TO_ID[f] not in mapping or mapping.get(_NAME_TO_ID[f]) == c
    }
    if names:
        _fill_ids_from_names(rows, payload["rows"], names)
    if "fixture_id" not in mapping:
        for item in rows:
            if _is_blank(item.get("fixture_id")) and item.get("date") and item.get("home_team_id") and item.get("away_team_id"):
                key = f"{str(item['date'])[:10]}|{item['home_team_id']}|{item['away_team_id']}"
                item["fixture_id"] = _name_id("match", key)
    return rows, names


def _derived_required(table: str, names: dict) -> set[str]:
    """因名称列可派生而无需映射的必填字段。"""
    if table != "fixtures":
        return set()
    derived = {_NAME_TO_ID[f] for f in names}
    if {"home_team_id", "away_team_id"} <= derived or names:
        derived.add("fixture_id")
    return derived


def _plugin_data_dir() -> Path:
    """本地导入插件的私有数据目录 `<数据根>/plugins/official-local-import/data`。"""
    path = builtin_mod.local_import_db().parent
    path.mkdir(parents=True, exist_ok=True)
    return path


def _uploads_dir() -> Path:
    """用户上传原始文件目录。"""
    path = _plugin_data_dir() / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _staging_dir() -> Path:
    """解析后暂存 JSON 目录。"""
    path = _plugin_data_dir() / "staging"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    """标准表数据库路径。"""
    return builtin_mod.local_import_db()


def _ensure_custom_schema(conn: sqlite3.Connection) -> None:
    """幂等升级 data.db：为 4 张核心表补 custom_fields 列并建 custom_field_defs 表。"""
    for tbl in CUSTOM_FIELDS_TABLES:
        cols = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "custom_fields" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN custom_fields TEXT")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS custom_field_defs (
            key TEXT PRIMARY KEY,
            target_table TEXT NOT NULL DEFAULT 'fixtures',
            label TEXT NOT NULL,
            field_type TEXT NOT NULL DEFAULT 'text',
            unit TEXT NOT NULL DEFAULT '',
            ai_note TEXT NOT NULL DEFAULT '',
            updated_at INTEGER NOT NULL
        );
        """
    )


def _db() -> sqlite3.Connection:
    """打开数据源库并确保标准表、扩展字段表与批次表存在（幂等）。"""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    for name, spec in TABLE_SPEC.items():
        cols = ", ".join(f"{col} {typ}" for col, (typ, _req) in spec["columns"].items())
        pk = ", ".join(spec["pk"])
        conn.executescript(
            f"CREATE TABLE IF NOT EXISTS {name} (\n"
            f"    {cols},\n"
            f"    import_batch_id TEXT,\n"
            f"    PRIMARY KEY ({pk})\n"
            f");"
        )
    _ensure_custom_schema(conn)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS import_batches (
            batch_id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            format TEXT NOT NULL,
            table_type TEXT,
            size INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            inserted INTEGER NOT NULL DEFAULT 0,
            skipped INTEGER NOT NULL DEFAULT 0,
            skipped_detail TEXT,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );
        """
    )
    conn.commit()
    return conn


def _batch_file(batch_id: str, suffix: str = "") -> Path:
    """批次相关文件绝对路径（只允许十六进制，防目录穿越）。"""
    if not re.fullmatch(r"[0-9a-f]{8,32}", batch_id or ""):
        raise QxcError("LOCAL_IMPORT_BATCH_NOT_FOUND", batch_id=str(batch_id or "(空)"))
    return _uploads_dir() / f"{batch_id}{suffix}"


# ---------------------------------------------------------------------------
# 文件解析（JSON / SQLite；CSV / XLSX 由 cleaner 嗅探）
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> tuple[list[str], list[dict]]:
    """读 JSON：支持数组、{表名: [...]}、{table, rows}。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise QxcError("LOCAL_IMPORT_FORMAT_UNSUPPORTED", detail=f"JSON 解析失败：{type(exc).__name__}") from exc
    rows: Any = None
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("rows"), list):
            rows = payload["rows"]
        else:
            for key in TABLE_SPEC:
                if isinstance(payload.get(key), list):
                    rows = payload[key]
                    break
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise QxcError(
            "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
            detail="JSON 必须是对象数组，或 {\"fixtures\": [...]} 这类按表名分组的对象",
        )
    cleaned = [cleaner.clean_row_dict(r) for r in rows]
    headers: list[str] = []
    for row in cleaned[:15]:
        for key in row:
            if key not in headers:
                headers.append(key)
    return headers, cleaned


def _read_sqlite(path: Path) -> tuple[list[str], list[dict], str]:
    """读 SQLite：取第一张与标准表同名的表。"""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.execute("PRAGMA cell_size_check = ON")
    except sqlite3.Error as exc:
        raise QxcError("LOCAL_IMPORT_FORMAT_UNSUPPORTED", detail=f"SQLite 文件打不开：{type(exc).__name__}") from exc
    conn.row_factory = sqlite3.Row
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()]
        hit = next((n for n in names if n in TABLE_SPEC), None)
        if hit is None:
            raise QxcError(
                "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
                detail=f"SQLite 里没有标准表（当前表：{'、'.join(names[:8]) or '无'}；标准表：{'、'.join(TABLE_SPEC)}）",
            )
        rows = [cleaner.clean_row_dict(dict(r)) for r in conn.execute(f'SELECT * FROM "{hit}"').fetchall()]
    finally:
        conn.close()
    headers: list[str] = []
    for row in rows[:15]:
        for key in row:
            if key not in headers and key != "import_batch_id":
                headers.append(key)
    return headers, rows, hit


# ---------------------------------------------------------------------------
# 表类型与字段映射识别（标准模式）
# ---------------------------------------------------------------------------

def detect_mapping(headers: list[str], table: Optional[str] = None) -> dict:
    """按表头自动推断「目标字段 -> 源列」。"""
    alias_index: dict[str, str] = {}
    for field, names in FIELD_ALIASES.items():
        for name in names:
            alias_index.setdefault(_norm(name), field)
    mapping: dict[str, str] = {}
    targets = TABLE_SPEC.get(table or "", {}).get("columns") or {}
    for header in headers:
        field = alias_index.get(_norm(header))
        if not field:
            continue
        if table and field not in targets:
            continue
        mapping.setdefault(field, header)
    return mapping


def detect_table(headers: list[str]) -> tuple[str, float]:
    """按表头为每张标准表打分，返回（最像的表, 得分）。"""
    alias_index: dict[str, str] = {}
    for field, names in FIELD_ALIASES.items():
        for name in names:
            alias_index.setdefault(_norm(name), field)
    fields = {alias_index.get(_norm(h)) for h in headers}
    best, best_score = "", 0.0
    for name, spec in TABLE_SPEC.items():
        hit = need = 0
        for field, (_typ, required) in spec["columns"].items():
            weight = _REQUIRED_WEIGHT if required else _OPTIONAL_WEIGHT
            need += weight
            if field in fields:
                hit += weight
        score = (hit / need) if need else 0.0
        if hit == 0:
            continue
        if score > best_score:
            best, best_score = name, round(score, 3)
    return best, best_score


def _apply_mapping(rows: list[dict], mapping: dict) -> list[dict]:
    """按映射把源行转换成标准字段行。"""
    out: list[dict] = []
    for row in rows:
        item: dict[str, Any] = {}
        for field, column in (mapping or {}).items():
            if column in row:
                item[field] = row[column]
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# 标准表逐行校验
# ---------------------------------------------------------------------------

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_DATE_FIELDS = ("date", "snapshot_date")
_STATUS_ALIASES = cleaner.STATUS_ALIASES


def _to_number(value: Any) -> Optional[float]:
    """把文本转成数字；失败返回 None。"""
    try:
        text = str(value).strip().replace(",", "")
        return float(text)
    except (TypeError, ValueError):
        return None


def _norm_status(value: Any) -> Optional[str]:
    """状态归一化。"""
    if _is_blank(value):
        return None
    text = str(value).strip()
    return _STATUS_ALIASES.get(text.lower(), _STATUS_ALIASES.get(text, text))


def _validate_rows(rows: list[dict], table: str) -> tuple[list[dict], list[dict]]:
    """逐行校验，返回（规范化后的行, 问题列表）。"""
    spec = TABLE_SPEC[table]
    columns: dict[str, tuple[str, bool]] = spec["columns"]
    pk = spec["pk"]
    issues: list[dict] = []
    clean: list[dict] = []
    seen: dict[tuple, int] = {}
    for index, row in enumerate(rows, start=1):
        item: dict[str, Any] = {}
        bad = False
        for field, (typ, required) in columns.items():
            value = row.get(field)
            if _is_blank(value):
                if required:
                    issues.append({
                        "row": index, "field": field, "type": "REQUIRED_MISSING",
                        "message": f"必填字段 {field} 为空",
                    })
                    bad = True
                item[field] = None
                continue
            text = str(value).strip() if not isinstance(value, (int, float)) else value
            if field in _DATE_FIELDS and not _DATE_RE.match(str(text)):
                issues.append({
                    "row": index, "field": field, "type": "INVALID_DATE",
                    "message": f"{field} 应为 YYYY-MM-DD，实际是 {text}",
                })
                bad = True
                continue
            if typ in ("INTEGER", "REAL"):
                number = _to_number(text)
                if number is None:
                    issues.append({
                        "row": index, "field": field, "type": "INVALID_NUMBER",
                        "message": f"{field} 应为数字，实际是 {text}",
                    })
                    bad = True
                    continue
                if typ == "INTEGER" and float(number) != int(number):
                    issues.append({
                        "row": index, "field": field, "type": "INVALID_NUMBER",
                        "message": f"{field} 应为整数，实际是 {text}",
                    })
                    bad = True
                    continue
                item[field] = int(number) if typ == "INTEGER" else float(number)
                continue
            item[field] = str(text)[:10] if field in _DATE_FIELDS else str(text)
        if table == "fixtures" and item.get("date"):
            item["status"] = _norm_status(item.get("status"))
        key = tuple(item.get(field) for field in pk)
        if all(not _is_blank(part) for part in key):
            if key in seen:
                issues.append({
                    "row": index, "field": ",".join(pk), "type": "DUPLICATE_KEY",
                    "message": f"主键 {key} 与第 {seen[key]} 行重复",
                })
                bad = True
            else:
                seen[key] = index
        if not bad:
            clean.append(item)
    return clean, issues


# ---------------------------------------------------------------------------
# 批次暂存读写
# ---------------------------------------------------------------------------

def _staging_path(batch_id: str) -> Path:
    """暂存文件路径。"""
    if not re.fullmatch(r"[0-9a-f]{8,32}", batch_id or ""):
        raise QxcError("LOCAL_IMPORT_BATCH_NOT_FOUND", batch_id=str(batch_id or "(空)"))
    return _staging_dir() / f"{batch_id}.json"


def _load_staging(batch_id: str) -> dict:
    """读批次暂存数据。"""
    path = _staging_path(batch_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise QxcError("LOCAL_IMPORT_BATCH_NOT_FOUND", batch_id=batch_id) from exc


def _save_staging(batch_id: str, payload: dict) -> None:
    """原子写入批次暂存数据。"""
    path = _staging_path(batch_id)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _batch_record(batch_id: str) -> dict:
    """读批次记录行。"""
    conn = _db()
    try:
        row = conn.execute("SELECT * FROM import_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise QxcError("LOCAL_IMPORT_BATCH_NOT_FOUND", batch_id=batch_id)
    return dict(row)


# ---------------------------------------------------------------------------
# 模板接口（干净单表头 CSV + 3 页 wide_reference.xlsx）
# ---------------------------------------------------------------------------

def templates() -> dict[str, Any]:
    """标准模板描述清单（含单表头说明、参考工作簿与自定义字段扩展指南）。"""
    tables = []
    for name, spec in TABLE_SPEC.items():
        tables.append({
            "table": name,
            "label": spec["label"],
            "columns": [
                {"field": field, "type": typ, "required": required}
                for field, (typ, required) in spec["columns"].items()
            ],
            "primary_key": list(spec["pk"]),
            "single_header": True,
            "download": f"/api/local-import/templates/{name}.csv",
            "sample_download": f"/api/local-import/templates/{name}.csv?sample=1",
        })
    return {
        "tables": tables,
        "single_header": True,
        "single_header_note": "所有 CSV 模板仅第 1 行为机器可读表头（已取消第 2 行中文说明，无需手工删除），填数后即可直接上传；追加 ?sample=1 可下载带 2 行纯虚构示范数据的版本。",
        "wide_reference": {
            "filename": "wide_reference.xlsx",
            "download": "/api/local-import/templates/wide_reference.xlsx",
            "sheets": ["说明与字段字典", "赛事与扩展宽表", "虚构示例数据"],
        },
        "extension_guide": {
            "summary": "除标准字段外，任意业务列（如主队战意分、天气备注、阵型标签等）均可直接在清洗向导声明为 custom_fields，自动注册到 custom_field_defs 并透传至推演数据包。",
            "allowed_field_types": sorted(cleaner.ALLOWED_FIELD_TYPES),
            "key_pattern": "^[a-z][a-z0-9_]{1,47}$",
            "target_tables": list(CUSTOM_FIELDS_TABLES),
        },
    }


def template_csv(table: str, sample: bool = False) -> tuple[str, str]:
    """生成干净单表头 CSV 模板（仅第 1 行为字段名，可选 ?sample=1 带 2 行纯虚构示范数据）。"""
    if table not in TABLE_SPEC:
        raise QxcError("LOCAL_IMPORT_TABLE_UNKNOWN", table=str(table or "(空)"))
    spec = TABLE_SPEC[table]
    headers = list(spec["columns"])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    if sample:
        for row in _FICTIONAL_SAMPLES.get(table, [])[:2]:
            writer.writerow([row.get(h, "") for h in headers])
    return f"{table}.csv", buf.getvalue()


def template_wide_reference_xlsx() -> tuple[str, bytes]:
    """生成 3-Sheet 宽表参考工作簿（说明与字段字典 / 赛事与扩展宽表 / 虚构示例数据）。"""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover
        raise QxcError("LOCAL_IMPORT_FORMAT_UNSUPPORTED", detail="服务端缺 openpyxl 依赖，无法生成参考工作簿") from exc

    wb = openpyxl.Workbook()
    # Sheet 1：说明与字段字典
    ws_dict = wb.active
    ws_dict.title = "说明与字段字典"
    ws_dict.append(["字段名", "类型", "是否L0必填", "归属表", "说明与清洗规则"])
    dict_rows = [
        ["date", "TEXT", "是", "fixtures", "比赛日期，支持 YYYY-MM-DD / YYYY/MM/DD / 中文日期（normalize_datetime 自动归一）"],
        ["league_name", "TEXT", "建议", "leagues", "联赛名称；无 league_id 时按名称自动派生并写入 leagues 表"],
        ["home_team", "TEXT", "是", "teams", "主队名称；支持在「对阵」列用「主队 vs 客队」由 split_matchup 自动拆分"],
        ["away_team", "TEXT", "是", "teams", "客队名称；与主队不同且不可为空"],
        ["home_goals", "INTEGER", "否", "fixtures", "主队全场进球；未开赛留空，支持从「比分 2-1」由 split_score 自动拆出"],
        ["away_goals", "INTEGER", "否", "fixtures", "客队全场进球；未开赛留空"],
        ["status", "TEXT", "否", "fixtures", "比赛状态（FT/NS/1H/PST/CANC）；中文「完场/未开赛」由 normalize_enum 自动归一"],
        ["home_xg / away_xg", "REAL", "否", "fixture_stats", "主客队预期进球（宽表自动拆写两行入 fixture_stats）"],
        ["home_shots / away_shots", "INTEGER", "否", "fixture_stats", "主客队射门数（宽表自动拆写两行入 fixture_stats）"],
        ["home_possession / away_possession", "REAL", "否", "fixture_stats", "主客队控球率（支持 58% / 58.3% / 0.58，parse_percent 归一）"],
        ["motivation_home", "number", "扩展", "custom_fields", "自定义扩展列示例：主队战意分（key 须匹配 ^[a-z][a-z0-9_]{1,47}$）"],
        ["weather_note", "text", "扩展", "custom_fields", "自定义扩展列示例：场地/天气简记（type 支持 number|percent|tag|text）"],
    ]
    for r in dict_rows:
        ws_dict.append(r)

    wide_headers = [
        "date", "league_name", "home_team", "away_team", "home_goals", "away_goals",
        "status", "home_xg", "away_xg", "home_shots", "away_shots",
        "home_possession", "away_possession", "round", "venue_name",
        "motivation_home", "weather_note",
    ]
    # Sheet 2：赛事与扩展宽表（干净单表头，直接填数）
    ws_wide = wb.create_sheet("赛事与扩展宽表")
    ws_wide.append(wide_headers)

    # Sheet 3：虚构示例数据（纯虚构球队与联赛）
    ws_sample = wb.create_sheet("虚构示例数据")
    ws_sample.append(wide_headers)
    sample_rows = [
        ["2026-08-15", "幻海超级联赛", "北岸星舰", "南岭潮汐", 2, 1, "FT", 1.88, 0.94, 14, 9, "57%", "43%", "第1轮", "星舰体育场", 85, "晴朗微风"],
        ["2026-08-16", "幻海超级联赛", "东湖灯塔", "西峡巨岩", 0, 0, "FT", 0.76, 0.81, 8, 10, "49%", "51%", "第1轮", "灯塔公园", 72, "傍晚小雨"],
        ["2026-08-22", "幻海超级联赛", "星辰竞技", "苍穹游骑兵", "", "", "NS", "", "", "", "", "", "", "第2轮", "星辰主场", 90, "场地状况良好"],
    ]
    for r in sample_rows:
        ws_sample.append(r)

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return "wide_reference.xlsx", buf.getvalue()


# ---------------------------------------------------------------------------
# 第 1-3 步：上传嗅探 / 配方推理 / 应用预览 / 坏行隔离下载
# ---------------------------------------------------------------------------

def _build_standard_map_recipe(table: str, mapping: dict[str, str]) -> dict[str, Any]:
    """把标准单表映射转换为透明只读的 CleaningRecipe 结构（供前端统一展示）。"""
    actions = [
        {"col": src_col, "op": "map_alias", "target": f"{table}.{field}"}
        for field, src_col in mapping.items()
        if src_col
    ]
    return {"target_mode": "table", "target_table": table, "actions": actions}


def upload(filename: str, content: bytes, sheet: Optional[str] = None) -> dict[str, Any]:
    """第 0 层探测：落盘 → 嗅探编码/分隔符/Sheet → 匹配 wb_import_recipes → 预览校验。"""
    if len(content) > MAX_FILE_BYTES:
        raise QxcError(
            "LOCAL_IMPORT_FILE_TOO_LARGE",
            detail=f"文件 {len(content) // 1024 // 1024}MB，超过 50MB 上限；请拆分后再导入",
        )
    suffix = Path(str(filename or "")).suffix.lower()
    fmt = FORMATS.get(suffix)
    if fmt is None:
        raise QxcError(
            "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
            detail=f"不支持的格式 {suffix or '(无扩展名)'}；支持 {'、'.join(sorted(set(FORMATS)))}",
        )
    batch_id = uuid.uuid4().hex[:16]
    raw_path = _batch_file(batch_id, suffix)
    raw_path.write_bytes(content)

    encoding = "utf-8"
    delimiter = ""
    sheets: list[str] = []
    active_sheet = ""
    table_hint = ""

    if fmt == "csv":
        sniffed = cleaner.sniff_csv(content)
        encoding = sniffed["encoding"]
        delimiter = sniffed["delimiter"]
        headers = sniffed["headers"]
        rows = sniffed["rows"]
    elif fmt == "xlsx":
        sniffed = cleaner.sniff_xlsx(raw_path, sheet=sheet)
        encoding = sniffed["encoding"]
        headers = sniffed["headers"]
        rows = sniffed["rows"]
        sheets = sniffed["sheets"]
        active_sheet = sniffed["active_sheet"]
    elif fmt == "json":
        headers, rows = _read_json(raw_path)
    else:
        headers, rows, table_hint = _read_sqlite(raw_path)

    if not headers or not rows:
        raise QxcError(
            "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
            detail="文件里没有可导入的数据行（第一行必须是表头，且至少有一行数据）",
        )

    detected, score = detect_table(headers)
    table = table_hint or detected
    mapping = detect_mapping(headers, table or None)

    # 第 0 层：按表头签名匹配历史清洗配方
    matched_recipe = cleaner.match_recipe(headers)
    use_recipe = False
    inference_mode = "standard"
    quarantine_rows: list[dict[str, Any]] = []

    if matched_recipe is not None:
        recipe = matched_recipe["recipe"]
        use_recipe = True
        inference_mode = "recipe_cache"
        table = recipe.get("target_table") or table or "fixtures"
        applied = cleaner.apply_recipe(rows, recipe, headers=headers)
        quarantine_rows = applied["quarantine_rows"]
    elif cleaner.is_clean_standard_single_table(headers, table, mapping):
        recipe = _build_standard_map_recipe(table, mapping)
        use_recipe = False
        inference_mode = "standard"
    else:
        recipe = cleaner.infer_recipe_heuristic(headers, rows[:cleaner.LLM_SAMPLE_LIMIT], table_hint=table_hint)
        use_recipe = True
        inference_mode = "heuristic"
        table = recipe.get("target_table") or "fixtures"
        applied = cleaner.apply_recipe(rows, recipe, headers=headers)
        quarantine_rows = applied["quarantine_rows"]

    now = int(time.time())
    payload = {
        "batch_id": batch_id,
        "filename": str(filename or "")[:200],
        "format": fmt,
        "suffix": suffix,
        "size": len(content),
        "encoding": encoding,
        "delimiter": delimiter,
        "sheets": sheets,
        "active_sheet": active_sheet,
        "headers": headers,
        "rows": rows,
        "table": table,
        "table_hint": table_hint,
        "table_score": score,
        "mapping": mapping,
        "matched_recipe": matched_recipe,
        "recipe": recipe,
        "inference_mode": inference_mode,
        "use_recipe": use_recipe,
        "quarantine_rows": quarantine_rows,
        "created_at": now,
    }
    _save_staging(batch_id, payload)
    conn = _db()
    try:
        with conn:
            conn.execute(
                "INSERT INTO import_batches (batch_id, filename, format, table_type, size, status,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?)",
                (batch_id, payload["filename"], fmt, table or None, len(content), now, now),
            )
    finally:
        conn.close()
    return batch_view(batch_id)


async def infer_batch_recipe(
    batch_id: str,
    *,
    hint: str = "",
    prefer_llm: bool = True,
) -> dict[str, Any]:
    """第 1 层：仅传表头 + 前 15 行推断 CleaningRecipe（无模型密钥时优雅降级启发式），并生成对比预览。"""
    payload = _load_staging(batch_id)
    _batch_record(batch_id)
    headers = payload["headers"]
    rows = payload["rows"]
    recipe, mode = await cleaner.infer_recipe(
        headers,
        rows[:cleaner.LLM_SAMPLE_LIMIT],
        hint=hint,
        prefer_llm=prefer_llm,
        table_hint=payload.get("table_hint") or "",
    )
    applied = cleaner.apply_recipe(rows, recipe, headers=headers)
    payload["recipe"] = applied["recipe"]
    payload["inference_mode"] = mode
    payload["use_recipe"] = True
    payload["table"] = applied["recipe"].get("target_table") or "fixtures"
    payload["quarantine_rows"] = applied["quarantine_rows"]
    _save_staging(batch_id, payload)
    _touch_batch_table(batch_id, payload["table"])

    preview_block = {
        "preview_pairs": applied["preview_pairs"],
        "valid_count": applied["valid_count"],
        "quarantine_count": applied["quarantine_count"],
        "quarantine_preview": applied["quarantine_preview"],
        "detected_custom_fields": applied["detected_custom_fields"],
        "total_rows": len(rows),
    }
    return {
        "batch_id": batch_id,
        "recipe": applied["recipe"],
        "inference_mode": mode,
        "preview": preview_block,
    }


def apply_batch_recipe(batch_id: str, recipe: dict[str, Any]) -> dict[str, Any]:
    """第 2 层（试算预览）：对当前批次全量数据确定性执行白名单算子并返回对比与隔离预览。"""
    payload = _load_staging(batch_id)
    _batch_record(batch_id)
    applied = cleaner.apply_recipe(payload["rows"], recipe, headers=payload["headers"])
    payload["recipe"] = applied["recipe"]
    payload["inference_mode"] = "manual"
    payload["use_recipe"] = True
    payload["table"] = applied["recipe"].get("target_table") or "fixtures"
    payload["quarantine_rows"] = applied["quarantine_rows"]
    _save_staging(batch_id, payload)
    _touch_batch_table(batch_id, payload["table"])
    return {
        "batch_id": batch_id,
        "recipe": applied["recipe"],
        "preview_pairs": applied["preview_pairs"],
        "valid_count": applied["valid_count"],
        "quarantine_count": applied["quarantine_count"],
        "quarantine_preview": applied["quarantine_preview"],
        "quarantine_download_url": f"/api/local-import/batches/{batch_id}/quarantine.csv",
        "detected_custom_fields": applied["detected_custom_fields"],
    }


def _touch_batch_table(batch_id: str, table: Optional[str]) -> None:
    """更新批次记录的 table_type 与更新时间。"""
    conn = _db()
    try:
        with conn:
            conn.execute(
                "UPDATE import_batches SET table_type = ?, updated_at = ? WHERE batch_id = ?",
                (table or None, int(time.time()), batch_id),
            )
    finally:
        conn.close()


def set_mapping(batch_id: str, table: Optional[str] = None, mapping: Optional[dict] = None) -> dict[str, Any]:
    """手改标准表类型或字段映射（单表传统模式兼容入口）。"""
    payload = _load_staging(batch_id)
    if table:
        if table not in TABLE_SPEC:
            raise QxcError("LOCAL_IMPORT_TABLE_UNKNOWN", table=str(table))
        payload["table"] = table
        if mapping is None:
            payload["mapping"] = detect_mapping(payload["headers"], table)
    if mapping is not None:
        if not isinstance(mapping, dict):
            raise QxcError("LOCAL_IMPORT_MAPPING_INVALID", detail="mapping 必须是 {目标字段: 源列名} 对象")
        unknown = [
            k for k in mapping
            if k not in (TABLE_SPEC.get(payload.get("table") or "", {}).get("columns") or {})
        ]
        if unknown:
            raise QxcError(
                "LOCAL_IMPORT_MAPPING_INVALID",
                detail=f"映射里的目标字段不在该表结构内：{'、'.join(sorted(unknown))}",
            )
        payload["mapping"] = {str(k): str(v) for k, v in mapping.items() if v}
    payload["use_recipe"] = False
    if payload.get("table") in TABLE_SPEC:
        payload["recipe"] = _build_standard_map_recipe(payload["table"], payload.get("mapping") or {})
    _save_staging(batch_id, payload)
    _touch_batch_table(batch_id, payload.get("table"))
    return batch_view(batch_id)


def _issues_to_quarantine(rows: list[dict[str, Any]], issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把标准单表校验 issues 按行聚合成隔离列表（供 quarantine.csv 统一下载）。"""
    by_row: dict[int, list[str]] = {}
    for iss in issues:
        rno = int(iss.get("row") or 0)
        if rno <= 0:
            continue
        by_row.setdefault(rno, []).append(str(iss.get("message") or iss.get("type") or "校验失败"))
    out: list[dict[str, Any]] = []
    for rno in sorted(by_row):
        raw = rows[rno - 1] if 1 <= rno <= len(rows) else {}
        out.append({"row_no": rno, "reason": "；".join(by_row[rno]), "raw": raw})
    return out


def batch_view(batch_id: str) -> dict[str, Any]:
    """批次完整视图（兼容标准五步视图 + 3 层智能清洗视图）。"""
    payload = _load_staging(batch_id)
    record = _batch_record(batch_id)
    headers = payload["headers"]
    rows = payload["rows"]
    table = payload.get("table") or ""
    mapping = payload.get("mapping") or {}
    use_recipe = bool(payload.get("use_recipe"))
    recipe = payload.get("recipe") or {}

    base = {
        "batch_id": batch_id,
        "filename": payload["filename"],
        "format": payload["format"],
        "size": payload["size"],
        "encoding": payload.get("encoding", "utf-8"),
        "delimiter": payload.get("delimiter", ""),
        "sheets": payload.get("sheets") or [],
        "active_sheet": payload.get("active_sheet") or "",
        "status": record["status"],
        "headers": headers,
        "sample_rows": rows[:cleaner.LLM_SAMPLE_LIMIT],
        "matched_recipe": payload.get("matched_recipe"),
        "recipe": recipe,
        "inference_mode": payload.get("inference_mode") or "standard",
        "table_candidates": _table_candidates(headers),
        "total_rows": len(rows),
        "preview_truncated": len(rows) > PREVIEW_ROWS,
        "quarantine_download_url": f"/api/local-import/batches/{batch_id}/quarantine.csv",
    }

    if use_recipe and recipe:
        applied = cleaner.apply_recipe(rows, recipe, headers=headers)
        target_tbl = applied["recipe"].get("target_table") or "fixtures"
        issues_compat = [
            {"row": q["row_no"], "field": "", "type": "CLEANING_QUARANTINED", "message": q["reason"]}
            for q in applied["quarantine_rows"][:200]
        ]
        preview_clean = [
            {k: v for k, v in item.items() if not k.startswith("_")}
            for item in applied["clean_rows"][:PREVIEW_ROWS]
        ]
        return {
            **base,
            "table": target_tbl if target_tbl in TABLE_SPEC else "fixtures",
            "table_label": TABLE_SPEC.get(target_tbl, TABLE_SPEC["fixtures"])["label"],
            "table_score": payload.get("table_score"),
            "mapping": mapping,
            "columns": [
                {"field": field, "type": typ, "required": required, "mapped_to": mapping.get(field)}
                for field, (typ, required) in TABLE_SPEC.get(target_tbl, TABLE_SPEC["fixtures"])["columns"].items()
            ],
            "preview": preview_clean or [p["cleaned"] for p in applied["preview_pairs"][:PREVIEW_ROWS]],
            "preview_pairs": applied["preview_pairs"],
            "valid_count": applied["valid_count"],
            "quarantine_count": applied["quarantine_count"],
            "quarantine_preview": applied["quarantine_preview"],
            "detected_custom_fields": applied["detected_custom_fields"],
            "derived_from_names": [],
            "importable": applied["valid_count"],
            "validation": {
                "ok": applied["quarantine_count"] == 0 and applied["valid_count"] > 0,
                "issues": issues_compat,
                "issue_count": applied["quarantine_count"],
            },
        }

    if not table or table not in TABLE_SPEC:
        return {
            **base,
            "table": None,
            "table_label": None,
            "table_score": payload.get("table_score"),
            "mapping": mapping,
            "columns": [],
            "preview": [],
            "preview_pairs": [],
            "valid_count": 0,
            "quarantine_count": len(rows),
            "quarantine_preview": [],
            "detected_custom_fields": [],
            "derived_from_names": [],
            "importable": 0,
            "validation": {
                "ok": False,
                "issues": [{"row": 0, "field": "", "type": "TABLE_UNKNOWN", "message": "没能识别出表类型，请手动选择或使用智能清洗推理"}],
                "issue_count": 1,
            },
            "note": "自动识别失败：请手动选择表类型或调用智能清洗推理",
        }

    mapped, names = _mapped_rows(payload, table, mapping)
    clean, issues = _validate_rows(mapped, table)
    derived = _derived_required(table, names)
    missing_required = [
        f for f, (_t, req) in TABLE_SPEC[table]["columns"].items()
        if req and f not in mapping and f not in derived
    ]
    for field in missing_required:
        issues.insert(0, {
            "row": 0, "field": field, "type": "MAPPING_MISSING",
            "message": f"必填字段 {field} 没有对应的源列（请在映射里指定）",
        })
    quarantined = _issues_to_quarantine(rows, issues)
    preview_rows = clean[:PREVIEW_ROWS] or mapped[:PREVIEW_ROWS]
    preview_pairs = [
        {
            "row_no": idx,
            "raw": rows[idx - 1] if idx - 1 < len(rows) else {},
            "cleaned": mapped[idx - 1] if idx - 1 < len(mapped) else {},
            "custom_fields": {},
            "errors": [i["message"] for i in issues if i.get("row") == idx],
        }
        for idx in range(1, min(len(rows), PREVIEW_ROWS) + 1)
    ]
    return {
        **base,
        "table": table,
        "table_label": TABLE_SPEC[table]["label"],
        "table_score": payload.get("table_score"),
        "mapping": mapping,
        "columns": [
            {"field": field, "type": typ, "required": required, "mapped_to": mapping.get(field)}
            for field, (typ, required) in TABLE_SPEC[table]["columns"].items()
        ],
        "preview": preview_rows,
        "preview_pairs": preview_pairs,
        "valid_count": len(clean),
        "quarantine_count": len(quarantined),
        "quarantine_preview": quarantined[:20],
        "detected_custom_fields": [],
        "derived_from_names": sorted(names.values()),
        "importable": len(clean),
        "validation": {
            "ok": not issues and bool(clean),
            "issues": issues[:200],
            "issue_count": len(issues),
        },
    }


def quarantine_csv(batch_id: str) -> tuple[str, str]:
    """生成该批次隔离坏行及中文错因的 CSV 下载内容。"""
    payload = _load_staging(batch_id)
    _batch_record(batch_id)
    headers = payload["headers"]
    rows = payload["rows"]
    if payload.get("use_recipe") and payload.get("recipe"):
        applied = cleaner.apply_recipe(rows, payload["recipe"], headers=headers)
        q_rows = applied["quarantine_rows"]
    elif payload.get("quarantine_rows"):
        q_rows = payload["quarantine_rows"]
    else:
        table = payload.get("table") or ""
        if table in TABLE_SPEC:
            mapped, _names = _mapped_rows(payload, table, payload.get("mapping") or {})
            _clean, issues = _validate_rows(mapped, table)
            q_rows = _issues_to_quarantine(rows, issues)
        else:
            q_rows = [{"row_no": i, "reason": "未识别表类型", "raw": r} for i, r in enumerate(rows, start=1)]
    return f"{batch_id}_quarantine.csv", cleaner.render_quarantine_csv(headers, q_rows)


def _table_candidates(headers: list[str]) -> list[dict]:
    """候选表类型（按匹配度排序）。"""
    alias_index: dict[str, str] = {}
    for field, names in FIELD_ALIASES.items():
        for name in names:
            alias_index.setdefault(_norm(name), field)
    fields = {alias_index.get(_norm(h)) for h in headers}
    out = []
    for name, spec in TABLE_SPEC.items():
        hit = [f for f in spec["columns"] if f in fields]
        out.append({"table": name, "label": spec["label"], "matched": len(hit), "fields": hit})
    out.sort(key=lambda x: x["matched"], reverse=True)
    return out


# ---------------------------------------------------------------------------
# 第 4-5 步：全量确定性入库（宽表自动拆写 + custom_fields）与整批撤销
# ---------------------------------------------------------------------------

def _upsert_custom_field_defs(conn: sqlite3.Connection, defs: list[dict[str, Any]], now: int) -> None:
    """将配方声明的扩展字段定义幂等写入 custom_field_defs。"""
    for item in defs:
        conn.execute(
            """
            INSERT INTO custom_field_defs (key, target_table, label, field_type, unit, ai_note, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                target_table = excluded.target_table,
                label = excluded.label,
                field_type = excluded.field_type,
                unit = excluded.unit,
                ai_note = excluded.ai_note,
                updated_at = excluded.updated_at
            """,
            (
                item["key"],
                item.get("target_table") or "fixtures",
                item.get("label") or item["key"],
                item.get("field_type") or "text",
                item.get("unit") or "",
                item.get("ai_note") or "",
                now,
            ),
        )


def _commit_recipe_mode(
    conn: sqlite3.Connection,
    batch_id: str,
    payload: dict[str, Any],
    now: int,
) -> tuple[str, int, list[dict], int, list[dict]]:
    """按 CleaningRecipe 执行全量拆写（wide 自动拆写 4 表 + custom_fields；table 模式写入指定表）。"""
    applied = cleaner.apply_recipe(payload["rows"], payload["recipe"], headers=payload["headers"])
    clean_rows = applied["clean_rows"]
    quarantine_rows = applied["quarantine_rows"]
    target_mode = applied["recipe"]["target_mode"]
    target_table = applied["recipe"]["target_table"]
    if target_mode == "wide" or target_table not in TABLE_SPEC:
        target_table = "fixtures"

    if not clean_rows:
        raise QxcError(
            "LOCAL_IMPORT_VALIDATION_FAILED",
            detail=f"没有任何一行通过校验（共 {len(payload['rows'])} 行，隔离 {len(quarantine_rows)} 行）",
            batch_id=batch_id,
        )

    skipped: list[dict] = []
    inserted = 0

    # 先登记自定义字段定义
    _upsert_custom_field_defs(conn, applied["detected_custom_fields"], now)

    if target_mode == "wide" or target_table == "fixtures":
        seen_leagues: dict[str, dict[str, Any]] = {}
        seen_teams: dict[str, dict[str, Any]] = {}
        fx_cols = list(TABLE_SPEC["fixtures"]["columns"]) + ["custom_fields", "import_batch_id"]
        fx_marks = ", ".join("?" for _ in fx_cols)
        fs_cols = list(TABLE_SPEC["fixture_stats"]["columns"]) + ["custom_fields", "import_batch_id"]
        fs_marks = ", ".join("?" for _ in fs_cols)

        for index, item in enumerate(clean_rows, start=1):
            fid = item.get("fixture_id")
            if conn.execute("SELECT 1 FROM fixtures WHERE fixture_id = ?", (fid,)).fetchone():
                skipped.append({"row": index, "reason": "主键已存在（跳过，不覆盖已有数据）"})
                continue
            by_tbl = item.get("_custom_by_table") or {}
            fx_custom = json.dumps(by_tbl["fixtures"], ensure_ascii=False) if by_tbl.get("fixtures") else None

            if item.get("league_id") and item.get("league_name"):
                seen_leagues.setdefault(
                    str(item["league_id"]),
                    {
                        "league_id": item["league_id"],
                        "name": item["league_name"],
                        "name_zh": item["league_name"],
                        "season": item.get("season"),
                        "country": item.get("country"),
                        "custom_fields": json.dumps(by_tbl["leagues"], ensure_ascii=False) if by_tbl.get("leagues") else None,
                    },
                )
            for side in ("home", "away"):
                tid = item.get(f"{side}_team_id")
                tname = item.get(f"{side}_team") or tid
                if tid:
                    seen_teams.setdefault(
                        str(tid),
                        {
                            "team_id": tid,
                            "name": tname,
                            "name_zh": tname,
                            "country": item.get("country"),
                            "league_id": item.get("league_id"),
                            "custom_fields": json.dumps(by_tbl["teams"], ensure_ascii=False) if by_tbl.get("teams") else None,
                        },
                    )

            fx_vals = tuple(item.get(c) for c in TABLE_SPEC["fixtures"]["columns"]) + (fx_custom, batch_id)
            conn.execute(f"INSERT INTO fixtures ({', '.join(fx_cols)}) VALUES ({fx_marks})", fx_vals)
            inserted += 1

            # 拆写主客队技术统计（只要存在任一 xG/射门/控球或 fixture_stats 自定义字段即写入）
            stats_custom = json.dumps(by_tbl["fixture_stats"], ensure_ascii=False) if by_tbl.get("fixture_stats") else None
            for side in ("home", "away"):
                tid = item.get(f"{side}_team_id")
                goals = item.get(f"{side}_goals")
                xg = item.get(f"{side}_xg")
                shots = item.get(f"{side}_shots")
                poss = item.get(f"{side}_possession")
                if not tid or (xg is None and shots is None and poss is None and stats_custom is None):
                    continue
                if conn.execute(
                    "SELECT 1 FROM fixture_stats WHERE fixture_id = ? AND team_id = ?",
                    (fid, tid),
                ).fetchone():
                    continue
                conn.execute(
                    f"INSERT INTO fixture_stats ({', '.join(fs_cols)}) VALUES ({fs_marks})",
                    (fid, tid, goals, xg, shots, poss, stats_custom, batch_id),
                )

        # 补建联赛与球队（已存在跳过，不覆盖）
        lg_cols = list(TABLE_SPEC["leagues"]["columns"]) + ["custom_fields", "import_batch_id"]
        lg_marks = ", ".join("?" for _ in lg_cols)
        for lg in seen_leagues.values():
            if conn.execute("SELECT 1 FROM leagues WHERE league_id = ?", (lg["league_id"],)).fetchone():
                continue
            conn.execute(
                f"INSERT INTO leagues ({', '.join(lg_cols)}) VALUES ({lg_marks})",
                tuple(lg.get(c) for c in TABLE_SPEC["leagues"]["columns"]) + (lg["custom_fields"], batch_id),
            )
        tm_cols = list(TABLE_SPEC["teams"]["columns"]) + ["custom_fields", "import_batch_id"]
        tm_marks = ", ".join("?" for _ in tm_cols)
        for tm in seen_teams.values():
            if conn.execute("SELECT 1 FROM teams WHERE team_id = ?", (tm["team_id"],)).fetchone():
                continue
            conn.execute(
                f"INSERT INTO teams ({', '.join(tm_cols)}) VALUES ({tm_marks})",
                tuple(tm.get(c) for c in TABLE_SPEC["teams"]["columns"]) + (tm["custom_fields"], batch_id),
            )
    else:
        spec = TABLE_SPEC[target_table]
        fields = list(spec["columns"])
        pk = list(spec["pk"])
        has_custom = target_table in CUSTOM_FIELDS_TABLES
        cols = fields + (["custom_fields"] if has_custom else []) + ["import_batch_id"]
        marks = ", ".join("?" for _ in cols)
        for index, item in enumerate(clean_rows, start=1):
            where = " AND ".join(f"{f} IS ?" for f in pk)
            if conn.execute(f"SELECT 1 FROM {target_table} WHERE {where}", tuple(item.get(f) for f in pk)).fetchone():
                skipped.append({"row": index, "reason": "主键已存在（跳过，不覆盖已有数据）"})
                continue
            vals = [item.get(f) for f in fields]
            if has_custom:
                by_tbl = (item.get("_custom_by_table") or {}).get(target_table) or {}
                vals.append(json.dumps(by_tbl, ensure_ascii=False) if by_tbl else None)
            vals.append(batch_id)
            conn.execute(f"INSERT INTO {target_table} ({', '.join(cols)}) VALUES ({marks})", tuple(vals))
            inserted += 1

    issues = [
        {"row": q["row_no"], "field": "", "type": "CLEANING_QUARANTINED", "message": q["reason"]}
        for q in quarantine_rows
    ]
    return target_table, inserted, skipped, len(quarantine_rows), issues


def commit(batch_id: str, *, save_recipe_name: Optional[str] = None) -> dict[str, Any]:
    """第 4 步：确认导入（全量确定性拆写 + 可选保存清洗配方），返回结果报告。"""
    payload = _load_staging(batch_id)
    record = _batch_record(batch_id)
    if record["status"] == "committed":
        raise QxcError("LOCAL_IMPORT_BATCH_COMMITTED", batch_id=batch_id, detail="该批次已提交导入")
    if record["status"] == "reverted":
        raise QxcError(
            "LOCAL_IMPORT_BATCH_COMMITTED",
            batch_id=batch_id,
            detail="该批次已被撤销，请重新上传后再导入",
        )

    now = int(time.time())
    saved_recipe_id: Optional[int] = None
    conn = _db()
    try:
        with conn:
            if payload.get("use_recipe") and payload.get("recipe"):
                table, inserted, skipped, q_count, issues = _commit_recipe_mode(conn, batch_id, payload, now)
            else:
                table = payload.get("table") or ""
                if table not in TABLE_SPEC:
                    raise QxcError("LOCAL_IMPORT_MAPPING_INVALID", detail="还没确定表类型，请先在上一步选择表类型与字段映射")
                mapped, _names = _mapped_rows(payload, table, payload.get("mapping") or {})
                clean, issues = _validate_rows(mapped, table)
                derived_rows: dict[str, dict[str, dict]] = {"teams": {}, "leagues": {}}
                for raw in mapped:
                    for side in ("home", "away"):
                        tid, tname = raw.get(f"{side}_team_id"), raw.get(f"{side}_team_name")
                        if tid and tname:
                            derived_rows["teams"].setdefault(
                                tid, {"team_id": tid, "name": tname, "name_zh": tname, "league_id": raw.get("league_id")}
                            )
                    if raw.get("league_id") and raw.get("league_name"):
                        derived_rows["leagues"].setdefault(
                            raw["league_id"], {"league_id": raw["league_id"], "name": raw["league_name"], "name_zh": raw["league_name"]}
                        )
                if not clean:
                    raise QxcError(
                        "LOCAL_IMPORT_VALIDATION_FAILED",
                        detail=f"没有任何一行通过校验（共 {len(payload['rows'])} 行，问题 {len(issues)} 条）",
                        batch_id=batch_id,
                    )
                spec = TABLE_SPEC[table]
                fields = list(spec["columns"])
                pk = list(spec["pk"])
                skipped = []
                inserted = 0
                for index, item in enumerate(clean, start=1):
                    where = " AND ".join(f"{field} IS ?" for field in pk)
                    exists = conn.execute(
                        f"SELECT 1 FROM {table} WHERE {where}",
                        tuple(item.get(f) for f in pk),
                    ).fetchone()
                    if exists:
                        skipped.append({"row": index, "reason": "主键已存在（跳过，不覆盖已有数据）"})
                        continue
                    cols = fields + ["import_batch_id"]
                    marks = ", ".join("?" for _ in cols)
                    conn.execute(
                        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks})",
                        tuple(item.get(f) for f in fields) + (batch_id,),
                    )
                    inserted += 1
                for ref_table, items in derived_rows.items():
                    cols = list(TABLE_SPEC[ref_table]["columns"])
                    for item in items.values():
                        pk_field = TABLE_SPEC[ref_table]["pk"][0]
                        if conn.execute(f"SELECT 1 FROM {ref_table} WHERE {pk_field} = ?", (item[pk_field],)).fetchone():
                            continue
                        conn.execute(
                            f"INSERT INTO {ref_table} ({', '.join(cols)}, import_batch_id)"
                            f" VALUES ({', '.join('?' for _ in cols)}, ?)",
                            tuple(item.get(c) for c in cols) + (batch_id,),
                        )
                q_count = len({i["row"] for i in issues if int(i.get("row") or 0) > 0})

            total_skipped = len(skipped) + q_count
            conn.execute(
                "UPDATE import_batches SET table_type = ?, status = 'committed', inserted = ?, skipped = ?,"
                " skipped_detail = ?, updated_at = ? WHERE batch_id = ?",
                (
                    table,
                    inserted,
                    total_skipped,
                    json.dumps(skipped[:200], ensure_ascii=False),
                    now,
                    batch_id,
                ),
            )
            # 收集本批写入的标准行以便镜像到统一标准足球库 data/football.db
            mirror_snapshot: dict[str, list[dict[str, Any]]] = {}
            mirror_squads_full: dict[str, list[dict[str, Any]]] = {}
            mirror_defs: list[dict[str, Any]] = []
            for tbl_name in ("leagues", "teams", "fixtures", "fixture_stats", "injuries", "squads", "odds"):
                mrows = conn.execute(
                    f"SELECT * FROM {tbl_name} WHERE import_batch_id = ?",
                    (batch_id,),
                ).fetchall()
                if mrows:
                    mirror_snapshot[tbl_name] = [dict(mr) for mr in mrows]
            # 名单按球队维度全量从插件库重建，避免同队分批导入互相覆盖
            if "squads" in mirror_snapshot:
                affected_teams = sorted({
                    str(r.get("team_id") or "").strip()
                    for r in mirror_snapshot["squads"]
                    if str(r.get("team_id") or "").strip()
                })
                for tid in affected_teams:
                    t_rows = conn.execute(
                        "SELECT team_id, player_name, number, position, age FROM squads "
                        "WHERE team_id = ? ORDER BY COALESCE(number, 9999), player_name",
                        (tid,),
                    ).fetchall()
                    mirror_squads_full[tid] = [dict(tr) for tr in t_rows]
            def_rows = conn.execute(
                "SELECT key, target_table, label, field_type, unit, ai_note, updated_at FROM custom_field_defs"
            ).fetchall()
            mirror_defs = [dict(dr) for dr in def_rows]
    finally:
        conn.close()

    try:
        import qxc_football_store

        for m_tbl, m_list in mirror_snapshot.items():
            if m_tbl == "squads":
                continue
            qxc_football_store.mirror_local_import_rows(m_tbl, m_list, batch_id)
        if mirror_squads_full:
            qxc_football_store.sync_local_squads(mirror_squads_full, batch_id=batch_id)
        if mirror_defs:
            qxc_football_store.sync_local_custom_field_defs(mirror_defs)
    except Exception:  # noqa: BLE001
        logger.warning("本地导入批次 %s 同步镜像至标准库 football.db 失败", batch_id, exc_info=True)

    if save_recipe_name and str(save_recipe_name).strip() and payload.get("recipe"):
        saved = cleaner.save_recipe(
            str(save_recipe_name).strip(),
            payload["recipe"],
            headers=payload["headers"],
        )
        saved_recipe_id = saved["id"]

    return {
        "batch_id": batch_id,
        "table": table,
        "table_label": TABLE_SPEC[table]["label"],
        "inserted": inserted,
        "updated": 0,
        "skipped": total_skipped,
        "skipped_detail": skipped[:200],
        "invalid_rows": q_count,
        "quarantine_count": q_count,
        "quarantine_download_url": f"/api/local-import/batches/{batch_id}/quarantine.csv",
        "saved_recipe_id": saved_recipe_id,
        "issues": issues[:50],
        "data_source": "official-local-import",
        "revert_hint": "如需整批撤销：POST /api/local-import/batches/{batch_id}/revert",
    }


def revert(batch_id: str) -> dict[str, Any]:
    """第 5 步：整批撤销——按 import_batch_id 删除本批写入的全部表记录。"""
    record = _batch_record(batch_id)
    if record["status"] != "committed":
        raise QxcError(
            "LOCAL_IMPORT_BATCH_NOT_COMMITTED",
            batch_id=batch_id,
            detail=f"该批次状态是 {record['status']}，只有已导入的批次才能撤销",
        )
    table = record.get("table_type") or ""
    if table not in TABLE_SPEC:
        raise QxcError("LOCAL_IMPORT_BATCH_NOT_FOUND", batch_id=batch_id)
    conn = _db()
    active_odds_keys: set[tuple[str, str, str, str]] = set()
    active_squads: dict[str, list[dict[str, Any]]] = {}
    try:
        with conn:
            cur = conn.execute(f"DELETE FROM {table} WHERE import_batch_id = ?", (batch_id,))
            removed = cur.rowcount or 0
            for ref_table in ("fixture_stats", "teams", "leagues"):
                if ref_table != table:
                    conn.execute(f"DELETE FROM {ref_table} WHERE import_batch_id = ?", (batch_id,))
            conn.execute(
                "UPDATE import_batches SET status = 'reverted', updated_at = ? WHERE batch_id = ?",
                (int(time.time()), batch_id),
            )
        # 在插件库删除提交后，读取剩余活跃指数键与球队名单，用于精确重建标准库镜像并清理旧残留
        odds_rows = conn.execute(
            "SELECT fixture_id, bookmaker, market, selection FROM odds"
        ).fetchall()
        for orow in odds_rows:
            active_odds_keys.add((
                str(orow["fixture_id"] or "").strip(),
                str(orow["bookmaker"] or "").strip(),
                str(orow["market"] or "").strip(),
                str(orow["selection"] or "").strip(),
            ))
        squad_rows = conn.execute(
            "SELECT team_id, player_name, number, position, age FROM squads "
            "ORDER BY team_id, COALESCE(number, 9999), player_name"
        ).fetchall()
        for srow in squad_rows:
            tid = str(srow["team_id"] or "").strip()
            if tid:
                active_squads.setdefault(tid, []).append(dict(srow))
    finally:
        conn.close()
    try:
        import qxc_football_store

        qxc_football_store.delete_local_import_batch(
            batch_id,
            active_local_odds_keys=active_odds_keys,
            active_local_squads=active_squads,
        )
    except Exception:  # noqa: BLE001
        logger.warning("撤销本地导入批次 %s 时清理标准库镜像失败", batch_id, exc_info=True)
    return {"batch_id": batch_id, "table": table, "removed": removed, "status": "reverted"}


def list_batches(limit: int = 50) -> list[dict]:
    """批次报告列表（最新在前）。"""
    conn = _db()
    try:
        rows = conn.execute(
            "SELECT batch_id, filename, format, table_type, size, status, inserted, skipped,"
            " created_at, updated_at FROM import_batches ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit or 50), 200)),),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        item = dict(row)
        item["table_label"] = TABLE_SPEC.get(item.get("table_type") or "", {}).get("label")
        out.append(item)
    return out


def summary() -> dict[str, Any]:
    """本地导入数据概览：每张标准表行数、总数、扩展字段数与配方数。"""
    conn = _db()
    try:
        tables = {}
        total_rows = 0
        for name in TABLE_SPEC:
            count = int(conn.execute(f"SELECT COUNT(*) AS c FROM {name}").fetchone()["c"] or 0)
            tables[name] = {"label": TABLE_SPEC[name]["label"], "rows": count}
            total_rows += count
        last = conn.execute(
            "SELECT batch_id, filename, table_type, status, inserted, skipped, created_at"
            " FROM import_batches ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        custom_field_count = int(conn.execute("SELECT COUNT(*) AS c FROM custom_field_defs").fetchone()["c"] or 0)
    finally:
        conn.close()
    recipe_count = len(cleaner.list_recipes())
    last_dict = dict(last) if last else None
    return {
        "db_path": str(db_path()),
        "tables": tables,
        "total_rows": total_rows,
        "last_import": last_dict,
        "last_batch": last_dict,
        "custom_field_count": custom_field_count,
        "recipe_count": recipe_count,
        "data_source_id": "official-local-import",
        "entity_prefix": "local",
    }


# ---------------------------------------------------------------------------
# 自定义字段字典管理（custom_field_defs）
# ---------------------------------------------------------------------------

def list_custom_fields() -> list[dict[str, Any]]:
    """列出全部已注册的自定义字段定义。"""
    conn = _db()
    try:
        rows = conn.execute(
            "SELECT key, target_table, label, field_type, unit, ai_note, updated_at"
            " FROM custom_field_defs ORDER BY key ASC"
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def upsert_custom_field(
    key: str,
    *,
    label: str,
    field_type: str = "text",
    unit: str = "",
    ai_note: str = "",
    target_table: str = "fixtures",
) -> dict[str, Any]:
    """新增或更新一条自定义字段定义。"""
    clean_key = str(key or "").strip()
    if not cleaner.CUSTOM_KEY_RE.fullmatch(clean_key):
        raise QxcError("LOCAL_IMPORT_CUSTOM_FIELD_INVALID", detail=f"key={clean_key!r} 不符合 ^[a-z][a-z0-9_]{{1,47}}$")
    clean_type = str(field_type or "text").strip().lower()
    if clean_type not in cleaner.ALLOWED_FIELD_TYPES:
        raise QxcError("LOCAL_IMPORT_CUSTOM_FIELD_INVALID", detail=f"field_type={clean_type!r} 非法")
    clean_table = str(target_table or "fixtures").strip()
    if clean_table not in cleaner.ALLOWED_CUSTOM_TABLES:
        raise QxcError("LOCAL_IMPORT_CUSTOM_FIELD_INVALID", detail=f"target_table={clean_table!r} 非法")
    clean_label = str(label or "").strip()[:64] or clean_key
    clean_unit = str(unit or "").strip()[:24]
    clean_note = str(ai_note or "").strip()[:200]
    now = int(time.time())
    item = {
        "key": clean_key,
        "target_table": clean_table,
        "label": clean_label,
        "field_type": clean_type,
        "unit": clean_unit,
        "ai_note": clean_note,
        "updated_at": now,
    }
    conn = _db()
    try:
        with conn:
            _upsert_custom_field_defs(conn, [item], now)
    finally:
        conn.close()
    try:
        import qxc_football_store

        qxc_football_store.sync_local_custom_field_defs([item])
    except Exception:  # noqa: BLE001
        pass
    return item


def delete_custom_field(key: str) -> dict[str, Any]:
    """删除指定 key 的自定义字段定义；不存在返回 LOCAL_IMPORT_CUSTOM_FIELD_NOT_FOUND。"""
    clean_key = str(key or "").strip()
    conn = _db()
    try:
        with conn:
            cur = conn.execute("DELETE FROM custom_field_defs WHERE key = ?", (clean_key,))
            if (cur.rowcount or 0) == 0:
                raise QxcError("LOCAL_IMPORT_CUSTOM_FIELD_NOT_FOUND", key=clean_key)
    finally:
        conn.close()
    try:
        import qxc_football_store

        qxc_football_store.delete_local_custom_field_def(clean_key)
    except Exception:  # noqa: BLE001
        pass
    return {"key": clean_key, "deleted": True}
