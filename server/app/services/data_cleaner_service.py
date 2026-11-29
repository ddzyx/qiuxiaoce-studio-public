"""智能数据清洗服务（3 层清洗架构：0 Token 探测与配方复用 + LLM/启发式推断 + 纯 Python 确定性执行）。

所属：server/app/services（Studio 内置后端）。
设计原则：
1. 第 0 层（0 Token）：嗅探 CSV 编码/分隔符与 XLSX Sheet，计算归一化表头签名 `header_sig`，
   自动匹配领域库 `wb_import_recipes` 已保存配方；
2. 第 1 层（受控推理）：仅把表头与前 15 行样本喂给直连模型（`DirectLLM`），只允许从白名单算子
   `ALLOWED_OPS` 中推断 `CleaningRecipe` JSON；无模型密钥或网关异常时优雅降级为高覆盖启发式规则引擎；
   **严禁 LLM 生成 Python 代码，严禁任何形式的 `eval` / `exec` / `compile`**；
3. 第 2 层（确定性执行）：纯 Python 对全量数据执行清洗算子、派生缺失实体 ID、做 L0 强校验；
   失败行不污染主库，统一进 `quarantine_rows`（附中文错因，可下载 `quarantine.csv`），
   宽表自动拆写 `leagues` / `teams` / `fixtures` / `fixture_stats` + `custom_fields` + `custom_field_defs`。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from ..contract import QxcError
from ..db import db as domain_db
from ..engine import direct_llm

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 白名单算子与字段校验契约
# ---------------------------------------------------------------------------

ALLOWED_OPS: frozenset[str] = frozenset({
    "map_alias",
    "split_matchup",
    "split_score",
    "normalize_datetime",
    "parse_float",
    "parse_percent",
    "normalize_enum",
    "declare_custom_field",
})

ALLOWED_FIELD_TYPES: frozenset[str] = frozenset({"number", "percent", "tag", "text"})
ALLOWED_CUSTOM_TABLES: frozenset[str] = frozenset({"fixtures", "fixture_stats", "teams", "leagues"})
CUSTOM_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")

# 第 1 层推理仅查看前 15 行样本（省 Token 且不暴露全量文件）
LLM_SAMPLE_LIMIT = 15
# 支持自动探测的 CSV 编码与分隔符
CSV_ENCODINGS: tuple[str, ...] = ("utf-8-sig", "utf-8", "gb18030", "gbk")
CSV_DELIMITERS: str = ",;\t|"
# 拒绝带宏的工作簿扩展名
REJECT_EXTS: frozenset[str] = frozenset({".xlsm", ".xlsb", ".xls", ".xltm"})

_BJ_TZ = timezone(timedelta(hours=8))

# 标准状态归一表（兜底与 normalize_enum 共用）
STATUS_ALIASES: dict[str, str] = {
    "finished": "FT", "ft": "FT", "完场": "FT", "已完赛": "FT", "已结束": "FT", "结束": "FT",
    "scheduled": "NS", "ns": "NS", "未开赛": "NS", "未开始": "NS", "未赛": "NS", "待开赛": "NS",
    "live": "1H", "进行中": "1H", "上半场": "1H", "下半场": "2H", "ht": "HT", "中场": "HT",
    "postponed": "PST", "pst": "PST", "延期": "PST", "推迟": "PST",
    "cancelled": "CANC", "canceled": "CANC", "canc": "CANC", "取消": "CANC", "腰斩": "ABD",
}

# 宽表/标准字段别名表（归一化键 -> 标准 target）
WIDE_FIELD_ALIASES: dict[str, str] = {
    # 联赛
    "leagueid": "leagues.league_id",
    "联赛id": "leagues.league_id",
    "联赛编号": "leagues.league_id",
    "赛事id": "leagues.league_id",
    "leaguename": "fixtures.league_name",
    "competition": "fixtures.league_name",
    "联赛": "fixtures.league_name",
    "联赛名": "fixtures.league_name",
    "联赛名称": "fixtures.league_name",
    "赛事": "fixtures.league_name",
    "赛事名称": "fixtures.league_name",
    "country": "leagues.country",
    "国家": "leagues.country",
    "地区": "leagues.country",
    # 赛程主表
    "fixtureid": "fixtures.fixture_id",
    "matchid": "fixtures.fixture_id",
    "比赛id": "fixtures.fixture_id",
    "赛事编号": "fixtures.fixture_id",
    "场次id": "fixtures.fixture_id",
    "date": "fixtures.date",
    "matchdate": "fixtures.date",
    "比赛日期": "fixtures.date",
    "开赛日期": "fixtures.date",
    "日期": "fixtures.date",
    "kickoffts": "fixtures.kickoff_ts",
    "kickoff": "fixtures.kickoff_ts",
    "开赛时间": "fixtures.kickoff_ts",
    "开赛时刻": "fixtures.kickoff_ts",
    "开球时间": "fixtures.kickoff_ts",
    "比赛时间": "fixtures.kickoff_ts",
    "season": "fixtures.season",
    "赛季": "fixtures.season",
    "round": "fixtures.round",
    "轮次": "fixtures.round",
    "hometeamid": "fixtures.home_team_id",
    "homeid": "fixtures.home_team_id",
    "主队id": "fixtures.home_team_id",
    "主队编号": "fixtures.home_team_id",
    "awayteamid": "fixtures.away_team_id",
    "awayid": "fixtures.away_team_id",
    "客队id": "fixtures.away_team_id",
    "客队编号": "fixtures.away_team_id",
    "hometeam": "fixtures.home_team",
    "homename": "fixtures.home_team",
    "主队": "fixtures.home_team",
    "主队名": "fixtures.home_team",
    "主队名称": "fixtures.home_team",
    "awayteam": "fixtures.away_team",
    "awayname": "fixtures.away_team",
    "客队": "fixtures.away_team",
    "客队名": "fixtures.away_team",
    "客队名称": "fixtures.away_team",
    "homegoals": "fixtures.home_goals",
    "homescore": "fixtures.home_goals",
    "fthg": "fixtures.home_goals",
    "主队进球": "fixtures.home_goals",
    "主队得分": "fixtures.home_goals",
    "主队比分": "fixtures.home_goals",
    "awaygoals": "fixtures.away_goals",
    "awayscore": "fixtures.away_goals",
    "ftag": "fixtures.away_goals",
    "客队进球": "fixtures.away_goals",
    "客队得分": "fixtures.away_goals",
    "客队比分": "fixtures.away_goals",
    "halftimehome": "fixtures.halftime_home",
    "hthg": "fixtures.halftime_home",
    "半场主队": "fixtures.halftime_home",
    "半场主进球": "fixtures.halftime_home",
    "halftimeaway": "fixtures.halftime_away",
    "htag": "fixtures.halftime_away",
    "半场客队": "fixtures.halftime_away",
    "半场客进球": "fixtures.halftime_away",
    "status": "fixtures.status",
    "状态": "fixtures.status",
    "比赛状态": "fixtures.status",
    "venuename": "fixtures.venue_name",
    "venue": "fixtures.venue_name",
    "场馆": "fixtures.venue_name",
    "球场": "fixtures.venue_name",
    "referee": "fixtures.referee",
    "裁判": "fixtures.referee",
    "lotterycode": "fixtures.lottery_code",
    "cnlotterycode": "fixtures.lottery_code",
    "竞彩编号": "fixtures.lottery_code",
    # 宽表内主客技术统计（拆写 fixture_stats 主/客两行）
    "homexg": "fixture_stats.home_xg",
    "主队xg": "fixture_stats.home_xg",
    "主xg": "fixture_stats.home_xg",
    "主队预期进球": "fixture_stats.home_xg",
    "awayxg": "fixture_stats.away_xg",
    "客队xg": "fixture_stats.away_xg",
    "客xg": "fixture_stats.away_xg",
    "客队预期进球": "fixture_stats.away_xg",
    "homeshots": "fixture_stats.home_shots",
    "主队射门": "fixture_stats.home_shots",
    "主射门": "fixture_stats.home_shots",
    "awayshots": "fixture_stats.away_shots",
    "客队射门": "fixture_stats.away_shots",
    "客射门": "fixture_stats.away_shots",
    "homepossession": "fixture_stats.home_possession",
    "主队控球率": "fixture_stats.home_possession",
    "主队控球": "fixture_stats.home_possession",
    "awaypossession": "fixture_stats.away_possession",
    "客队控球率": "fixture_stats.away_possession",
    "客队控球": "fixture_stats.away_possession",
}

# 复合列特征关键词（启发式识别 split_matchup / split_score / normalize_datetime）
_MATCHUP_HEADER_HINTS = ("对阵", "对阵双方", "比赛双方", "对决", "matchup", "fixture", "match", "场次")
_SCORE_HEADER_HINTS = ("比分", "全场比分", "赛果", "score", "result", "ftscore")
_DATETIME_HEADER_HINTS = ("时间", "日期", "开赛", "开球", "date", "time", "kickoff")
_STATUS_HEADER_HINTS = ("状态", "status")

# 常见中文业务词 → 规范英文自定义键映射（生成稳定可读 key，避免全靠哈希）
_CN_KEY_HINTS: tuple[tuple[str, str], ...] = (
    ("主队战意", "motivation_home"),
    ("客队战意", "motivation_away"),
    ("战意", "motivation"),
    ("天气", "weather_note"),
    ("温度", "temperature"),
    ("气温", "temperature"),
    ("湿度", "humidity"),
    ("体能", "fatigue"),
    ("伤停", "injury_note"),
    ("重要性", "importance"),
    ("热度", "market_heat"),
    ("备注", "note"),
    ("标签", "tag"),
    ("评分", "rating"),
    ("权重", "weight"),
    ("系数", "factor"),
    ("指数", "index_val"),
)

# 数值列目标（需联动 parse_float / parse_percent）
_FLOAT_TARGETS = {
    "fixtures.home_goals", "fixtures.away_goals", "fixtures.halftime_home", "fixtures.halftime_away",
    "fixture_stats.home_xg", "fixture_stats.away_xg", "fixture_stats.home_shots", "fixture_stats.away_shots",
    "fixture_stats.xg", "fixture_stats.shots", "fixture_stats.goals",
    "home_goals", "away_goals", "halftime_home", "halftime_away",
    "xg", "shots", "goals", "odd_value", "number", "age",
}
_PERCENT_TARGETS = {
    "fixture_stats.home_possession", "fixture_stats.away_possession",
    "fixture_stats.possession", "possession",
}


def norm_header(text: Any) -> str:
    """归一化列名：小写、去除空格与常见标点分隔符（用于别名/签名比对）。"""
    return re.sub(r"[\s_\-./()（）\[\]【】]+", "", str(text or "").strip().lower())


def clean_row_dict(row: dict) -> dict[str, Any]:
    """清理单行字典的键与字符串值首尾空白（保留空串以供校验）。"""
    out: dict[str, Any] = {}
    for key, value in (row or {}).items():
        name = str(key or "").strip()
        if not name or name.startswith("None"):
            continue
        if isinstance(value, str):
            out[name] = value.strip()
        else:
            out[name] = value if value is not None else ""
    return out


# ---------------------------------------------------------------------------
# 第 0 层：文件探测（编码 / 分隔符 / Sheet）与配方缓存复用（wb_import_recipes）
# ---------------------------------------------------------------------------

def reject_macros(path: Path) -> None:
    """安全校验：拒绝带宏工作簿（.xlsm 等）与内含 vbaProject.bin 的 .xlsx。"""
    suffix = path.suffix.lower()
    if suffix in REJECT_EXTS:
        raise QxcError(
            "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
            detail=f"{suffix} 是带宏/旧版工作簿格式；请另存为 .xlsx 或导出 CSV 后再导入",
        )
    if suffix == ".xlsx":
        try:
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
        except zipfile.BadZipFile as exc:
            raise QxcError("LOCAL_IMPORT_FORMAT_UNSUPPORTED", detail="文件不是合法的 xlsx（zip 结构损坏）") from exc
        if any(n.lower().endswith("vbaproject.bin") for n in names):
            raise QxcError(
                "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
                detail="该 xlsx 内含 VBA 宏（vbaProject.bin），出于安全拒绝导入",
            )


def sniff_csv(raw_bytes: bytes) -> dict[str, Any]:
    """0 Token 探测 CSV 编码与分隔符，返回 {encoding, delimiter, headers, rows, sheets, active_sheet}。"""
    text = ""
    used_encoding = ""
    for encoding in CSV_ENCODINGS:
        try:
            text = raw_bytes.decode(encoding)
            used_encoding = encoding
            break
        except UnicodeDecodeError:
            continue
    if not text:
        raise QxcError(
            "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
            detail="CSV 编码无法识别（支持 UTF-8 / GB18030 / GBK），请另存为 UTF-8 后重试",
        )
    sample = text[:4096]
    delimiter = ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=CSV_DELIMITERS)
        delimiter = dialect.delimiter
    except csv.Error:
        # Sniffer 失败时按首行出现次数最多的候选分隔符回退
        first_line = text.splitlines()[0] if text.splitlines() else ""
        best_count = 0
        for cand in (",", ";", "\t", "|"):
            cnt = first_line.count(cand)
            if cnt > best_count:
                best_count = cnt
                delimiter = cand
        dialect = csv.excel
        dialect.delimiter = delimiter  # type: ignore[misc]
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    rows = [clean_row_dict(r) for r in reader]
    raw_headers = reader.fieldnames or (text.splitlines()[0].split(delimiter) if text else [])
    headers = [str(h or "").strip() for h in raw_headers if str(h or "").strip()]
    return {
        "encoding": used_encoding,
        "delimiter": delimiter,
        "headers": headers,
        "rows": rows,
        "sheets": [],
        "active_sheet": "",
    }


def _score_sheet_headers(headers: list[str], row_count: int) -> int:
    """给 XLSX 工作表打分：优先选含真实业务表头与数据行的 Sheet（避开纯说明页）。"""
    if not headers or row_count <= 0:
        return -1
    hits = sum(1 for h in headers if norm_header(h) in WIDE_FIELD_ALIASES)
    if any(k in "".join(headers) for k in ("字段名", "类型", "说明")):
        # 说明字典页常见列组合
        if hits == 0:
            return 1
    return hits * 20 + min(row_count, 20) + len(headers)


def sniff_xlsx(path: Path, sheet: Optional[str] = None) -> dict[str, Any]:
    """只读模式探测 XLSX 的全部 Sheet，自动选中数据工作表（公式只取缓存值，不求值）。"""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover
        raise QxcError(
            "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
            detail="服务端缺 openpyxl 依赖，无法解析 xlsx；请改用 CSV 或重装依赖",
        ) from exc
    reject_macros(path)
    wb = openpyxl.load_workbook(filename=str(path), read_only=True, data_only=True)
    try:
        sheets = list(wb.sheetnames)
        if not sheets:
            raise QxcError("LOCAL_IMPORT_FORMAT_UNSUPPORTED", detail="xlsx 中没有任何工作表")
        if sheet:
            if sheet not in sheets:
                raise QxcError(
                    "LOCAL_IMPORT_FORMAT_UNSUPPORTED",
                    detail=f"工作表「{sheet}」不存在，可用工作表：{'、'.join(sheets)}",
                )
            chosen_name = sheet
        else:
            best_score = -1
            chosen_name = sheets[0]
            for sname in sheets:
                ws_cand = wb[sname]
                cand_headers: list[str] = []
                cand_rows = 0
                for idx, values in enumerate(ws_cand.iter_rows(values_only=True)):
                    cells = list(values or [])
                    if idx == 0:
                        cand_headers = [str(c).strip() for c in cells if c is not None and str(c).strip()]
                        continue
                    if any(c is not None and str(c).strip() != "" for c in cells):
                        cand_rows += 1
                    if cand_rows >= 20:
                        break
                sc = _score_sheet_headers(cand_headers, cand_rows)
                if sc > best_score:
                    best_score = sc
                    chosen_name = sname
        ws = wb[chosen_name]
        headers: list[str] = []
        rows: list[dict[str, Any]] = []
        for index, values in enumerate(ws.iter_rows(values_only=True)):
            cells = list(values or [])
            if index == 0:
                headers = [str(c).strip() for c in cells if c is not None and str(c).strip()]
                continue
            if all(c is None or str(c).strip() == "" for c in cells):
                continue
            row: dict[str, Any] = {}
            for pos, header in enumerate(headers):
                if pos >= len(cells):
                    break
                cell = cells[pos]
                row[header] = "" if cell is None else str(cell).strip()
            rows.append(row)
        return {
            "encoding": "xlsx",
            "delimiter": "",
            "headers": headers,
            "rows": rows,
            "sheets": sheets,
            "active_sheet": chosen_name,
        }
    finally:
        wb.close()


def compute_header_sig(headers: list[str]) -> str:
    """计算表头签名（去空白小写排序后取 SHA1 前 20 位，列重排仍可命中同一清洗配方）。"""
    normalized = sorted({norm_header(h) for h in (headers or []) if norm_header(h)})
    raw = "|".join(normalized)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _ensure_recipes_table(conn: Any) -> None:
    """幂等建表 wb_import_recipes（防止迁移尚未执行时读写报错）。"""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS wb_import_recipes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            header_sig TEXT NOT NULL,
            target_mode TEXT NOT NULL DEFAULT 'wide',
            recipe_json TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_wb_import_recipes_sig ON wb_import_recipes(header_sig);
        """
    )


def match_recipe(headers: list[str]) -> Optional[dict[str, Any]]:
    """第 0 层：按表头签名从 wb_import_recipes 检索最新匹配的清洗配方（0 Token 复用）。"""
    sig = compute_header_sig(headers)
    if not sig:
        return None
    with domain_db() as conn:
        _ensure_recipes_table(conn)
        row = conn.execute(
            "SELECT id, name, header_sig, target_mode, recipe_json, created_at, updated_at"
            " FROM wb_import_recipes WHERE header_sig = ? ORDER BY updated_at DESC, id DESC LIMIT 1",
            (sig,),
        ).fetchone()
    if row is None:
        return None
    try:
        recipe_obj = json.loads(row["recipe_json"])
    except (TypeError, ValueError):
        return None
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "header_sig": str(row["header_sig"]),
        "target_mode": str(row["target_mode"]),
        "recipe": recipe_obj,
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def list_recipes() -> list[dict[str, Any]]:
    """列出全部已保存的清洗配方（最近更新在前）。"""
    with domain_db() as conn:
        _ensure_recipes_table(conn)
        rows = conn.execute(
            "SELECT id, name, header_sig, target_mode, recipe_json, created_at, updated_at"
            " FROM wb_import_recipes ORDER BY updated_at DESC, id DESC"
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            recipe = json.loads(row["recipe_json"])
        except (TypeError, ValueError):
            recipe = {}
        out.append({
            "id": int(row["id"]),
            "name": str(row["name"]),
            "header_sig": str(row["header_sig"]),
            "target_mode": str(row["target_mode"]),
            "recipe": recipe,
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        })
    return out


def save_recipe(
    name: str,
    recipe: dict[str, Any],
    *,
    header_sig: str = "",
    headers: Optional[list[str]] = None,
) -> dict[str, Any]:
    """校验并保存清洗配方到 wb_import_recipes。"""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail="配方名称不能为空")
    validated = validate_recipe(recipe, headers=headers)
    sig = str(header_sig or "").strip()
    if not sig and headers:
        sig = compute_header_sig(headers)
    if not sig:
        cols = [str(a.get("col") or "") for a in validated.get("actions") or [] if a.get("col")]
        sig = compute_header_sig(cols)
    now = int(time.time())
    target_mode = str(validated.get("target_mode") or "wide")
    payload_json = json.dumps(validated, ensure_ascii=False)
    with domain_db() as conn:
        _ensure_recipes_table(conn)
        cur = conn.execute(
            "INSERT INTO wb_import_recipes (name, header_sig, target_mode, recipe_json, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (clean_name[:100], sig, target_mode, payload_json, now, now),
        )
        rid = int(cur.lastrowid or 0)
    return {
        "id": rid,
        "name": clean_name[:100],
        "header_sig": sig,
        "target_mode": target_mode,
        "recipe": validated,
        "created_at": now,
        "updated_at": now,
    }


def delete_recipe(recipe_id: int) -> dict[str, Any]:
    """按 ID 删除已保存的清洗配方；不存在返回 LOCAL_IMPORT_RECIPE_NOT_FOUND。"""
    with domain_db() as conn:
        _ensure_recipes_table(conn)
        cur = conn.execute("DELETE FROM wb_import_recipes WHERE id = ?", (int(recipe_id),))
        if (cur.rowcount or 0) == 0:
            raise QxcError("LOCAL_IMPORT_RECIPE_NOT_FOUND", recipe_id=str(recipe_id))
    return {"id": int(recipe_id), "deleted": True}


# ---------------------------------------------------------------------------
# 配方白名单校验
# ---------------------------------------------------------------------------

def validate_recipe(recipe: Any, headers: Optional[list[str]] = None) -> dict[str, Any]:
    """严格按白名单算子校验 CleaningRecipe（拒绝任意未登记算子与代码字符串）。"""
    if not isinstance(recipe, dict):
        raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail="recipe 必须是 JSON 对象")
    target_mode = str(recipe.get("target_mode") or "wide").strip().lower()
    if target_mode not in ("wide", "table"):
        raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"target_mode 只能是 wide 或 table，实际为 {target_mode}")
    target_table = str(recipe.get("target_table") or "fixtures").strip()
    actions_in = recipe.get("actions")
    if not isinstance(actions_in, list):
        raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail="recipe.actions 必须是数组")
    valid_headers = set(headers) if headers else None
    seen_custom_keys: set[str] = set()
    clean_actions: list[dict[str, Any]] = []
    for idx, act in enumerate(actions_in, start=1):
        if not isinstance(act, dict):
            raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"第 {idx} 条算子不是对象")
        op = str(act.get("op") or "").strip()
        if op not in ALLOWED_OPS:
            raise QxcError(
                "LOCAL_IMPORT_RECIPE_INVALID",
                detail=f"第 {idx} 条算子 op={op!r} 不在白名单内（允许：{', '.join(sorted(ALLOWED_OPS))}）",
            )
        col = str(act.get("col") or "").strip()
        if not col:
            raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"第 {idx} 条算子缺少 col 列名")
        if valid_headers is not None and col not in valid_headers:
            raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"第 {idx} 条算子引用了不存在的列名：{col}")
        item: dict[str, Any] = {"col": col, "op": op}
        if op == "map_alias":
            target = str(act.get("target") or "").strip()
            if not target:
                raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"map_alias（列 {col}）缺少 target")
            item["target"] = target
        elif op == "split_matchup":
            seps = act.get("separators")
            if seps is not None:
                if not isinstance(seps, list) or not all(isinstance(s, str) and s for s in seps):
                    raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"split_matchup（列 {col}）separators 须为非空字符串数组")
                item["separators"] = list(seps)
            else:
                item["separators"] = ["vs.", "vs", "VS", "Vs", "对阵", "迎战", "—", "-", "对"]
        elif op == "split_score":
            seps = act.get("separators")
            if seps is not None:
                if not isinstance(seps, list) or not all(isinstance(s, str) and s for s in seps):
                    raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"split_score（列 {col}）separators 须为非空字符串数组")
                item["separators"] = list(seps)
            else:
                item["separators"] = ["-", ":", "："]
        elif op == "normalize_datetime":
            if act.get("target_date"):
                item["target_date"] = str(act["target_date"]).strip()
            if act.get("target_ts"):
                item["target_ts"] = str(act["target_ts"]).strip()
        elif op in ("parse_float", "parse_percent"):
            if act.get("target"):
                item["target"] = str(act["target"]).strip()
        elif op == "normalize_enum":
            if act.get("target"):
                item["target"] = str(act["target"]).strip()
            if isinstance(act.get("mapping"), dict):
                item["mapping"] = {str(k): str(v) for k, v in act["mapping"].items()}
        elif op == "declare_custom_field":
            key = str(act.get("key") or "").strip()
            if not CUSTOM_KEY_RE.fullmatch(key):
                raise QxcError(
                    "LOCAL_IMPORT_CUSTOM_FIELD_INVALID",
                    detail=f"自定义字段 key={key!r} 不符合正则 ^[a-z][a-z0-9_]{{1,47}}$",
                )
            if key in seen_custom_keys:
                raise QxcError("LOCAL_IMPORT_RECIPE_INVALID", detail=f"自定义字段 key 重复：{key}")
            seen_custom_keys.add(key)
            ftype = str(act.get("field_type") or "text").strip().lower()
            if ftype not in ALLOWED_FIELD_TYPES:
                raise QxcError(
                    "LOCAL_IMPORT_CUSTOM_FIELD_INVALID",
                    detail=f"字段 {key} 的 field_type={ftype!r} 非法（允许 number/percent/tag/text）",
                )
            ttable = str(act.get("target_table") or "fixtures").strip()
            if ttable not in ALLOWED_CUSTOM_TABLES:
                raise QxcError(
                    "LOCAL_IMPORT_CUSTOM_FIELD_INVALID",
                    detail=f"字段 {key} 的 target_table={ttable!r} 非法（允许 {', '.join(sorted(ALLOWED_CUSTOM_TABLES))}）",
                )
            item.update({
                "key": key,
                "label": str(act.get("label") or col).strip()[:64] or key,
                "field_type": ftype,
                "unit": str(act.get("unit") or "").strip()[:24],
                "ai_note": str(act.get("ai_note") or "").strip()[:200],
                "target_table": ttable,
            })
        clean_actions.append(item)
    return {
        "target_mode": target_mode,
        "target_table": target_table,
        "actions": clean_actions,
    }


# ---------------------------------------------------------------------------
# 第 1 层：启发式推断 + LLM 推理（仅前 15 行，无密钥优雅降级）
# ---------------------------------------------------------------------------

def _extract_ascii_key(header: str, used: set[str]) -> str:
    """从任意列名生成稳定合法的 custom_fields 键名（匹配 ^[a-z][a-z0-9_]{1,47}$）。"""
    # 1. 若列名括号里自带英文键（如「主队战意(motivation_home)」）优先提取
    paren = re.search(r"[(\[（]([a-zA-Z][a-zA-Z0-9_]{1,47})[)\]）]", header)
    candidate = paren.group(1).lower() if paren else ""
    if not candidate:
        # 2. 列名本身已符合 ASCII 标识符
        ascii_only = re.sub(r"[^a-zA-Z0-9_]+", "_", header).strip("_").lower()
        if ascii_only and CUSTOM_KEY_RE.fullmatch(ascii_only):
            candidate = ascii_only
    if not candidate:
        # 3. 命中高频中文业务词
        for kw, mapped in _CN_KEY_HINTS:
            if kw in header:
                candidate = mapped
                break
    if not candidate or not CUSTOM_KEY_RE.fullmatch(candidate):
        digest = hashlib.sha1(header.strip().encode("utf-8")).hexdigest()[:8]
        candidate = f"cf_{digest}"
    base = candidate[:44]
    final = base
    seq = 2
    while final in used or not CUSTOM_KEY_RE.fullmatch(final):
        final = f"{base}_{seq}"
        seq += 1
    used.add(final)
    return final


def _infer_custom_type_and_unit(header: str, values: list[str]) -> tuple[str, str]:
    """根据列名与前 15 行样本值推断自定义字段的 (field_type, unit)。"""
    unit = ""
    unit_match = re.search(r"[(\[（](%|分|次|球|分钟|℃|km)[)\]）]\s*$", header)
    if unit_match:
        unit = unit_match.group(1)
    elif header.endswith("分") and "比分" not in header:
        unit = "分"
    non_empty = [v for v in values if v != ""]
    if not non_empty:
        return "text", unit
    pct_ok = sum(1 for v in non_empty if v.endswith(("%", "％")))
    if pct_ok / len(non_empty) >= 0.7:
        return "percent", unit or "%"
    num_ok = sum(1 for v in non_empty if parse_float_value(v) is not None)
    num_header_hint = any(k in header.lower() for k in ("分", "评分", "战意", "指数", "权重", "系数", "score", "rating", "index"))
    if num_ok == len(non_empty) or (num_ok / len(non_empty) >= 0.7) or (num_header_hint and num_ok >= 1):
        return "number", unit
    unique_vals = set(non_empty)
    if len(unique_vals) <= 8 and max(len(v) for v in non_empty) <= 16:
        return "tag", unit
    return "text", unit


def _looks_like_matchup(values: list[str]) -> bool:
    """判断样本值是否普遍是「主队 vs 客队」对阵串（排除纯数字比分 2-1）。"""
    non_empty = [v for v in values if v]
    if not non_empty:
        return False
    hits = 0
    for val in non_empty:
        if re.fullmatch(r"\d+\s*[-:：]\s*\d+", val):
            continue
        if any(sep in val for sep in (" vs ", " VS ", " Vs ", "vs.", "对阵", "—")):
            hits += 1
        elif re.search(r"[\u4e00-\u9fa5A-Za-z0-9]\s+-\s+[\u4e00-\u9fa5A-Za-z0-9]", val):
            hits += 1
        elif re.search(r"[\u4e00-\u9fa5A-Za-z]{2,}\s*对\s*[\u4e00-\u9fa5A-Za-z]{2,}", val):
            hits += 1
    return hits / len(non_empty) >= 0.4


def _looks_like_score(values: list[str]) -> bool:
    """判断样本值是否普遍是「2-1」「2:1」「未开赛」等比分串。"""
    non_empty = [v for v in values if v]
    if not non_empty:
        return False
    hits = 0
    for val in non_empty:
        if re.fullmatch(r"\d+\s*[-:：]\s*\d+", val) or val.lower() in STATUS_ALIASES or val in STATUS_ALIASES:
            hits += 1
    return hits / len(non_empty) >= 0.4


def _looks_like_datetime(values: list[str]) -> bool:
    """判断样本值是否普遍是日期/时间文本。"""
    non_empty = [v for v in values if v]
    if not non_empty:
        return False
    hits = sum(1 for val in non_empty if parse_datetime_value(val)[0] is not None)
    return hits / len(non_empty) >= 0.5


def _looks_like_status(values: list[str]) -> bool:
    """判断样本值是否普遍是比赛状态词。"""
    non_empty = [v for v in values if v]
    if not non_empty:
        return False
    hits = sum(1 for val in non_empty if val.lower() in STATUS_ALIASES or val in STATUS_ALIASES)
    return hits / len(non_empty) >= 0.5


def infer_recipe_heuristic(
    headers: list[str],
    sample_rows: list[dict[str, Any]],
    *,
    hint: str = "",
    table_hint: str = "",
) -> dict[str, Any]:
    """高覆盖启发式规则引擎：仅看表头与前 15 行推断 CleaningRecipe（0 Token 兜底）。"""
    rows15 = sample_rows[:LLM_SAMPLE_LIMIT]
    # 延迟导入避免循环依赖
    from . import local_import_service as lis

    detected_table, detected_score = lis.detect_table(headers)
    effective_table = table_hint or detected_table
    # 仅当明确匹配到非 fixtures 标准表（leagues/teams/injuries/squads/odds/fixture_stats）
    # 且无宽表独有对阵/主客统计特征时走单表模式；其余一律走宽表拆写模式
    has_wide_only = any(
        norm_header(h) in WIDE_FIELD_ALIASES and WIDE_FIELD_ALIASES[norm_header(h)].startswith("fixture_stats.home_")
        for h in headers
    ) or any(
        _looks_like_matchup([str(r.get(h) or "").strip() for r in rows15])
        for h in headers
    )
    if (
        effective_table in ("leagues", "teams", "injuries", "squads", "odds", "fixture_stats")
        and (table_hint == effective_table or (detected_score >= 0.45 and not has_wide_only))
    ):
        target_mode = "table"
        target_table = effective_table
    else:
        target_mode = "wide"
        target_table = "fixtures"

    actions: list[dict[str, Any]] = []
    used_custom_keys: set[str] = set()
    mapped_targets: set[str] = set()

    for col in headers:
        nh = norm_header(col)
        col_vals = [str(r.get(col) or "").strip() for r in rows15]

        # 单表模式：优先匹配该表标准列
        if target_mode == "table":
            std_cols = lis.TABLE_SPEC[target_table]["columns"]
            std_map = lis.detect_mapping([col], target_table)
            if std_map:
                field = next(iter(std_map))
                if field not in mapped_targets:
                    mapped_targets.add(field)
                    if field in ("date", "snapshot_date", "kickoff_ts"):
                        actions.append({"col": col, "op": "normalize_datetime", "target_date": field})
                    elif field in _PERCENT_TARGETS:
                        actions.append({"col": col, "op": "parse_percent", "target": field})
                    elif std_cols[field][0] in ("INTEGER", "REAL") or field in _FLOAT_TARGETS:
                        actions.append({"col": col, "op": "parse_float", "target": field})
                    elif field == "status" and target_table == "fixtures":
                        actions.append({"col": col, "op": "normalize_enum", "target": field})
                    else:
                        actions.append({"col": col, "op": "map_alias", "target": field})
                    continue
            # 单表中未命中的列：teams/leagues/fixture_stats 支持扩展 custom_fields
            if target_table in ALLOWED_CUSTOM_TABLES:
                key = _extract_ascii_key(col, used_custom_keys)
                ftype, unit = _infer_custom_type_and_unit(col, col_vals)
                actions.append({
                    "col": col,
                    "op": "declare_custom_field",
                    "key": key,
                    "label": col,
                    "field_type": ftype,
                    "unit": unit,
                    "ai_note": f"从列「{col}」自动识别的扩展字段",
                    "target_table": target_table,
                })
            continue

        # 宽表模式：先看复合列（对阵 / 比分），再看精确别名
        if any(k in col.lower() for k in _MATCHUP_HEADER_HINTS) and _looks_like_matchup(col_vals):
            actions.append({
                "col": col,
                "op": "split_matchup",
                "separators": ["vs.", "vs", "VS", "Vs", "对阵", "迎战", "—", "-", "对"],
            })
            mapped_targets.update({"fixtures.home_team", "fixtures.away_team"})
            continue

        if any(k in col.lower() for k in _SCORE_HEADER_HINTS) and _looks_like_score(col_vals):
            actions.append({"col": col, "op": "split_score", "separators": ["-", ":", "："]})
            mapped_targets.update({"fixtures.home_goals", "fixtures.away_goals"})
            continue

        alias_target = WIDE_FIELD_ALIASES.get(nh)
        if alias_target and alias_target not in mapped_targets:
            mapped_targets.add(alias_target)
            if alias_target in ("fixtures.date", "fixtures.kickoff_ts"):
                actions.append({
                    "col": col,
                    "op": "normalize_datetime",
                    "target_date": "fixtures.date",
                    "target_ts": "fixtures.kickoff_ts",
                })
            elif alias_target == "fixtures.status":
                actions.append({"col": col, "op": "normalize_enum", "target": "fixtures.status"})
            elif alias_target in _PERCENT_TARGETS:
                actions.append({"col": col, "op": "parse_percent", "target": alias_target})
            elif alias_target in _FLOAT_TARGETS:
                actions.append({"col": col, "op": "parse_float", "target": alias_target})
            else:
                actions.append({"col": col, "op": "map_alias", "target": alias_target})
            continue

        # 别名未命中时再按样本内容嗅探复合列
        if "fixtures.home_team" not in mapped_targets and _looks_like_matchup(col_vals):
            actions.append({
                "col": col,
                "op": "split_matchup",
                "separators": ["vs.", "vs", "VS", "Vs", "对阵", "迎战", "—", "-", "对"],
            })
            mapped_targets.update({"fixtures.home_team", "fixtures.away_team"})
            continue

        if "fixtures.home_goals" not in mapped_targets and _looks_like_score(col_vals):
            actions.append({"col": col, "op": "split_score", "separators": ["-", ":", "："]})
            mapped_targets.update({"fixtures.home_goals", "fixtures.away_goals"})
            continue

        if "fixtures.date" not in mapped_targets and (
            any(k in col.lower() for k in _DATETIME_HEADER_HINTS) or _looks_like_datetime(col_vals)
        ):
            actions.append({
                "col": col,
                "op": "normalize_datetime",
                "target_date": "fixtures.date",
                "target_ts": "fixtures.kickoff_ts",
            })
            mapped_targets.add("fixtures.date")
            continue

        if "fixtures.status" not in mapped_targets and (
            any(k in col.lower() for k in _STATUS_HEADER_HINTS) or _looks_like_status(col_vals)
        ):
            actions.append({"col": col, "op": "normalize_enum", "target": "fixtures.status"})
            mapped_targets.add("fixtures.status")
            continue

        # 其余未命中标准底座的列：声明为 custom_fields + custom_field_defs
        key = _extract_ascii_key(col, used_custom_keys)
        ftype, unit = _infer_custom_type_and_unit(col, col_vals)
        note_hint = f"（用户提示：{hint[:40]}）" if hint else ""
        actions.append({
            "col": col,
            "op": "declare_custom_field",
            "key": key,
            "label": col,
            "field_type": ftype,
            "unit": unit,
            "ai_note": f"从上传列「{col}」自动识别的扩展字段{note_hint}",
            "target_table": "fixtures",
        })

    return {
        "target_mode": target_mode,
        "target_table": target_table,
        "actions": actions,
    }


def is_clean_standard_single_table(headers: list[str], table: str, mapping: dict[str, str]) -> bool:
    """判断上传文件是否为干净的标准单表（所有列均为已知标准列且无明显复合列）。"""
    from . import local_import_service as lis

    if not table or table not in lis.TABLE_SPEC:
        return False
    known_norms = {norm_header(c) for c in lis.TABLE_SPEC[table]["columns"]}
    for field_aliases in lis.FIELD_ALIASES.values():
        for a in field_aliases:
            known_norms.add(norm_header(a))
    if table == "fixtures":
        for aliases in lis.NAME_FIELDS.values():
            for a in aliases:
                known_norms.add(norm_header(a))
    return all(norm_header(h) in known_norms for h in headers)


def _extract_json_object(raw_text: str) -> Optional[dict[str, Any]]:
    """从模型文本回复中提取第一个 JSON 对象（兼容 ```json 代码块）。"""
    text = str(raw_text or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start:end + 1]
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


_RECIPE_LLM_SYSTEM = """你是球小策 Studio 的足球数据清洗配方推断器。只输出一个严格合法的 JSON 对象，不要解释、不要 Markdown 代码块、不要多余文字。
你必须综合 `headers`、`sample_rows` 与 `hint` 语义，把任意中英文足球表格准确映射为白名单算子序列。

【核心规则（必须严格遵守）】
1. 严禁输出任何 Python 代码、表达式或未登记算子；每条 action 的 `col` 必须逐字等于输入 `headers` 中的原始列名。
2. 先判模式：`target_mode="wide"`（含主客对阵、比分或主客双方统计的宽表，固定 `target_table="fixtures"`）；仅当明显是纯单一标准表（如 `leagues`、`teams`、`injuries`、`squads`、`odds`、`fixture_stats`）且无宽表主客并列特征时，用 `target_mode="table"` 与对应 `target_table`。
3. 复合列优先拆解：
   - 看到「对阵/比赛双方/对决/Matchup/Fixture/Match」且样本形如「A vs B」「A — B」「A - B」「A 对 B」时，**必须**用 `split_matchup`，禁止强行 `map_alias`；
   - 看到「比分/全场比分/赛果/Score/Result/FT Score」且样本形如「2-1」「2:1」「未开赛」时，**必须**用 `split_score`（执行器会自动兼容状态词）。
4. 日期与时间归一：看到比赛日期/开球时间（中文「2026年8月15日 19:30」、斜杠「2026/08/22」、ISO 或时间戳）一律用 `normalize_datetime`（同时提供 `target_date` 与 `target_ts`）。
5. 中英文常见缩写精准识别：
   - 主客与赛事：`Div`/`League`/`Competition`/`联赛`→`fixtures.league_name`，`HomeTeam`/`主队`→`fixtures.home_team`，`AwayTeam`/`客队`→`fixtures.away_team`，`Referee`/`裁判`→`fixtures.referee`，`Venue`/`球场`→`fixtures.venue_name`，`Round`/`轮次`→`fixtures.round`，`Season`/`赛季`→`fixtures.season`，`LotteryCode`/`竞彩编号`→`fixtures.lottery_code`；
   - 比分与状态：`FTHG`/`HomeGoals`/`主队进球`→`fixtures.home_goals`（`parse_float`），`FTAG`/`AwayGoals`/`客队进球`→`fixtures.away_goals`（`parse_float`），`HTHG`/`半场主进球`→`fixtures.halftime_home`（`parse_float`），`HTAG`/`半场客进球`→`fixtures.halftime_away`（`parse_float`），`Status`/`比赛状态`→`fixtures.status`（`normalize_enum`）；
   - 宽表技术统计：`Home xG`/`主队xG`/`主队预期进球`→`fixture_stats.home_xg`，`Away xG`/`客队xG`→`fixture_stats.away_xg`，`HS`/`HomeShots`/`主队射门`→`fixture_stats.home_shots`，`AS`/`AwayShots`/`客队射门`→`fixture_stats.away_shots`（均用 `parse_float`）；`HomePossession`/`主队控球率`/`客队控球率`→`fixture_stats.home_possession` / `fixture_stats.away_possession`（均用 `parse_percent`）。
6. 扩展列口径提炼（`declare_custom_field`）：
   - 无法归入标准底座的业务列（如战意分、体能/天气标签、机构热度、主客特别指标）**必须**用 `declare_custom_field` 保留，不要静默丢弃；
   - 列名括号内若自带英文键（如 `主队战意分(motivation_home)`），直接沿用该键；否则生成语义明确的 snake_case 英文 `key`（严格匹配 `^[a-z][a-z0-9_]{1,47}$` 且不可重复）；
   - 结合 `sample_rows` 准确判定 `field_type`（`number`/`percent`/`tag`/`text`）与 `unit`（如 `分`/`%`/`℃`/`次`），并结合 `hint` 写出一句供后续足球研究 AI 直接引用的清晰 `ai_note`；
   - `label` 与 `ai_note` 禁止使用涉彩违禁俗称（市场参考列统一称「市场参考值/指数/让步/水位」）。

【白名单算子（仅允许以下 8 种）】
1. map_alias: {"col":"原始列名","op":"map_alias","target":"目标字段"}
2. split_matchup: {"col":"原始列名","op":"split_matchup","separators":["vs.","vs","VS","Vs","对阵","迎战","—","-","对"]}
3. split_score: {"col":"原始列名","op":"split_score","separators":["-",":","："]}
4. normalize_datetime: {"col":"原始列名","op":"normalize_datetime","target_date":"fixtures.date","target_ts":"fixtures.kickoff_ts"}
5. parse_float: {"col":"原始列名","op":"parse_float","target":"目标字段"}
6. parse_percent: {"col":"原始列名","op":"parse_percent","target":"目标字段"}
7. normalize_enum: {"col":"原始列名","op":"normalize_enum","target":"fixtures.status"}
8. declare_custom_field: {"col":"原始列名","op":"declare_custom_field","key":"英文snake_case","label":"中文展示名","field_type":"number|percent|tag|text","unit":"单位","ai_note":"一句话口径说明","target_table":"fixtures"}

输出格式：
{"target_mode":"wide","target_table":"fixtures","actions":[...]}"""


async def infer_recipe(
    headers: list[str],
    sample_rows: list[dict[str, Any]],
    *,
    hint: str = "",
    prefer_llm: bool = True,
    table_hint: str = "",
) -> tuple[dict[str, Any], str]:
    """第 1 层配方推断：有模型配置且 prefer_llm=True 时仅传表头+前 15 行，无密钥或失败时优雅降级启发式规则。"""
    heuristic = infer_recipe_heuristic(headers, sample_rows, hint=hint, table_hint=table_hint)
    if not prefer_llm:
        return heuristic, "heuristic"
    try:
        cfg = direct_llm.resolve_config()
    except QxcError:
        return heuristic, "heuristic"

    sample_15 = sample_rows[:LLM_SAMPLE_LIMIT]
    user_payload = {
        "headers": headers,
        "sample_rows": sample_15,
        "hint": str(hint or "").strip(),
    }
    messages = [
        {"role": "system", "content": _RECIPE_LLM_SYSTEM},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]
    try:
        llm = direct_llm.DirectLLM(cfg)
        raw_reply = await llm.complete(messages, max_tokens=1600, web_search=False)
        parsed = _extract_json_object(raw_reply)
        if parsed is None:
            return heuristic, "heuristic"
        validated = validate_recipe(parsed, headers=headers)
        if not validated.get("actions"):
            return heuristic, "heuristic"
        return validated, "llm"
    except Exception as exc:  # noqa: BLE001  模型超时/格式错时必须平滑退回启发式，不阻塞导入
        logger.warning("智能清洗模型推理降级为启发式规则：%s", type(exc).__name__)
        return heuristic, "heuristic"


# ---------------------------------------------------------------------------
# 第 2 层：纯 Python 确定性算子执行（绝对禁止 eval / exec）
# ---------------------------------------------------------------------------

def parse_float_value(value: Any) -> Optional[float]:
    """把含千分位逗号、欧洲逗号小数、常见单位后缀的文本确定性解析为浮点。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    text = re.sub(r"(?:分|次|球|场)$", "", text).strip()
    # 欧洲小数写法（如 "1,85" 且无点号）
    if "," in text and "." not in text and re.fullmatch(r"[+-]?\d+,\d{1,2}", text):
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        return float(text)
    except ValueError:
        return None


def parse_percent_value(value: Any) -> Optional[float]:
    """把百分数（'58%' / '58.3%' / '0.583'）统一解析为 0~100 浮点。"""
    if value is None or isinstance(value, bool):
        return None
    raw = str(value).strip()
    if not raw:
        return None
    has_pct = raw.endswith(("%", "％"))
    cleaned = raw.rstrip("%％").strip()
    num = parse_float_value(cleaned)
    if num is None:
        return None
    if not has_pct and 0 < num <= 1.0:
        return round(num * 100, 2)
    return round(num, 2)


def parse_datetime_value(value: Any) -> tuple[Optional[str], Optional[str]]:
    """把中文日期、斜杠日期、点分日期或 ISO 文本确定性转换为 (YYYY-MM-DD, ISO8601+08:00)。"""
    if value is None or isinstance(value, bool):
        return None, None
    text = str(value).strip()
    if not text:
        return None, None
    # 1. 带时区的 ISO8601
    if "T" in text:
        probe = text.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(probe)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_BJ_TZ)
            else:
                dt = dt.astimezone(_BJ_TZ)
            return dt.strftime("%Y-%m-%d"), dt.replace(microsecond=0).isoformat()
        except ValueError:
            pass
    # 2. 中文日期：「2026年5月17日 19:30(:00)」或「05月17日 19:30」
    cn_full = re.fullmatch(
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日(?:\s*(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?",
        text,
    )
    if cn_full:
        y, m, d = int(cn_full.group(1)), int(cn_full.group(2)), int(cn_full.group(3))
        hh, mm, ss = cn_full.group(4), cn_full.group(5), cn_full.group(6)
        try:
            if hh is not None:
                dt = datetime(y, m, d, int(hh), int(mm), int(ss or 0), tzinfo=_BJ_TZ)
                return dt.strftime("%Y-%m-%d"), dt.isoformat()
            dt = datetime(y, m, d)
            return dt.strftime("%Y-%m-%d"), None
        except ValueError:
            return None, None
    cn_short = re.fullmatch(
        r"(\d{1,2})\s*月\s*(\d{1,2})\s*日(?:\s*(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?",
        text,
    )
    if cn_short:
        y = datetime.now(_BJ_TZ).year
        m, d = int(cn_short.group(1)), int(cn_short.group(2))
        hh, mm, ss = cn_short.group(3), cn_short.group(4), cn_short.group(5)
        try:
            if hh is not None:
                dt = datetime(y, m, d, int(hh), int(mm), int(ss or 0), tzinfo=_BJ_TZ)
                return dt.strftime("%Y-%m-%d"), dt.isoformat()
            dt = datetime(y, m, d)
            return dt.strftime("%Y-%m-%d"), None
        except ValueError:
            return None, None
    # 3. 常见 YYYY[-/.]M[-/.]D [HH:MM[:SS]]
    m_ymd = re.fullmatch(
        r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?",
        text,
    )
    if m_ymd:
        y, m, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        hh, mm, ss = m_ymd.group(4), m_ymd.group(5), m_ymd.group(6)
        try:
            if hh is not None:
                dt = datetime(y, m, d, int(hh), int(mm), int(ss or 0), tzinfo=_BJ_TZ)
                return dt.strftime("%Y-%m-%d"), dt.isoformat()
            dt = datetime(y, m, d)
            return dt.strftime("%Y-%m-%d"), None
        except ValueError:
            return None, None
    return None, None


def split_matchup_value(value: Any, separators: list[str]) -> tuple[Optional[str], Optional[str]]:
    """按分隔符列表把「主队 vs 客队」确定性拆成 (home_team, away_team)。"""
    text = str(value or "").strip()
    if not text:
        return None, None
    for sep in separators:
        if sep not in text:
            continue
        # 短分隔符 "-" 优先按两侧有空白或非纯数字拆分，避免误拆球队英文连字符
        if sep == "-":
            m = re.match(r"^(.+?)\s*-\s*(.+)$", text)
            if m:
                left, right = m.group(1).strip(), m.group(2).strip()
                if left and right and not (left.isdigit() and right.isdigit()):
                    return left, right
            continue
        left, _, right = text.partition(sep)
        left, right = left.strip(), right.strip()
        if left and right:
            return left, right
    return None, None


def split_score_value(value: Any, separators: list[str]) -> tuple[Optional[int], Optional[int], Optional[str], bool]:
    """把「2-1」「2:1」「未开赛」确定性拆成 (home_goals, away_goals, inferred_status, ok)。"""
    text = str(value or "").strip()
    if not text or text in ("-", "—"):
        return None, None, None, True
    norm_stat = STATUS_ALIASES.get(text.lower(), STATUS_ALIASES.get(text))
    if norm_stat:
        return None, None, norm_stat, True
    escaped = "".join(re.escape(s) for s in separators) or "-:："
    m = re.fullmatch(rf"(\d+)\s*[{escaped}]\s*(\d+)", text)
    if m:
        return int(m.group(1)), int(m.group(2)), "FT", True
    return None, None, None, False


def _set_target(cleaned: dict[str, Any], target: str, value: Any) -> None:
    """把 target（如 'fixtures.home_goals' 或 'home_goals'）写入标准化中间行。"""
    if "." in target:
        table, field = target.split(".", 1)
        if table == "fixture_stats" and field.startswith(("home_", "away_")):
            cleaned[field] = value
            return
        if table == "leagues" and field == "name":
            cleaned["league_name"] = value
            return
        cleaned[field] = value
    else:
        cleaned[target] = value


def _derive_name_id(kind: str, name: str) -> str:
    """按实体名称派生稳定 ID（同名同 ID，不含中文避免前缀解析歧义）。"""
    key = " ".join(str(name).split()).lower()
    return f"{kind}-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


def _int_or_error(val: Any, label: str, errors: list[str]) -> Optional[int]:
    """解析整数字段；小数或非法字符串记入中文错因。"""
    if val is None or (isinstance(val, str) and not val.strip()):
        return None
    num = parse_float_value(val)
    if num is None:
        errors.append(f"字段「{label}」应为整数，实际为「{val}」")
        return None
    if float(num) != int(num):
        errors.append(f"字段「{label}」应为整数，不能带小数：「{val}」")
        return None
    return int(num)


def _float_or_error(val: Any, label: str, errors: list[str]) -> Optional[float]:
    """解析浮点字段；非法字符串记入中文错因。"""
    if val is None or (isinstance(val, str) and not val.strip()):
        return None
    num = parse_float_value(val)
    if num is None:
        errors.append(f"字段「{label}」应为数字，实际为「{val}」")
        return None
    return float(num)


def apply_recipe(
    rows: list[dict[str, Any]],
    recipe: dict[str, Any],
    *,
    headers: Optional[list[str]] = None,
) -> dict[str, Any]:
    """第 2 层：纯 Python 全量确定性执行 CleaningRecipe，输出干净行、隔离坏行与扩展字段定义。"""
    validated = validate_recipe(recipe, headers=headers)
    target_mode = validated["target_mode"]
    target_table = validated["target_table"]
    actions = validated["actions"]

    custom_defs: dict[str, dict[str, str]] = {}
    for act in actions:
        if act["op"] == "declare_custom_field":
            custom_defs[act["key"]] = {
                "key": act["key"],
                "target_table": act["target_table"],
                "label": act["label"],
                "field_type": act["field_type"],
                "unit": act["unit"],
                "ai_note": act["ai_note"],
            }

    clean_rows: list[dict[str, Any]] = []
    quarantine_rows: list[dict[str, Any]] = []
    preview_pairs: list[dict[str, Any]] = []
    seen_pks: dict[tuple[Any, ...], int] = {}

    from . import local_import_service as lis

    for row_no, raw in enumerate(rows, start=1):
        cleaned: dict[str, Any] = {}
        custom_by_table: dict[str, dict[str, Any]] = {}
        flat_custom: dict[str, Any] = {}
        errors: list[str] = []

        for act in actions:
            col = act["col"]
            op = act["op"]
            raw_val = raw.get(col)
            blank = raw_val is None or (isinstance(raw_val, str) and not raw_val.strip())

            if op == "map_alias":
                if not blank:
                    _set_target(cleaned, act["target"], str(raw_val).strip() if not isinstance(raw_val, (int, float)) else raw_val)
            elif op == "split_matchup":
                if not blank:
                    home, away = split_matchup_value(raw_val, act.get("separators") or ["vs", "VS", "—", "-"])
                    if not home or not away:
                        errors.append(f"列「{col}」无法拆出主客队：「{raw_val}」")
                    else:
                        cleaned["home_team"] = home
                        cleaned["away_team"] = away
            elif op == "split_score":
                hg, ag, st, ok = split_score_value(raw_val, act.get("separators") or ["-", ":", "："])
                if not ok:
                    errors.append(f"列「{col}」比分无法解析：「{raw_val}」")
                else:
                    if hg is not None and ag is not None:
                        cleaned["home_goals"] = hg
                        cleaned["away_goals"] = ag
                    if st and not cleaned.get("status"):
                        cleaned["status"] = st
            elif op == "normalize_datetime":
                if not blank:
                    d_str, ts_str = parse_datetime_value(raw_val)
                    if not d_str:
                        errors.append(f"列「{col}」日期无法解析：「{raw_val}」")
                    else:
                        t_date = act.get("target_date") or "date"
                        if "." in t_date:
                            t_date = t_date.split(".", 1)[1]
                        cleaned[t_date] = d_str
                        if ts_str:
                            cleaned["kickoff_ts"] = ts_str
            elif op == "parse_float":
                if not blank:
                    num = parse_float_value(raw_val)
                    if num is None:
                        errors.append(f"列「{col}」数值解析失败：「{raw_val}」")
                    else:
                        _set_target(cleaned, act.get("target") or col, num)
            elif op == "parse_percent":
                if not blank:
                    pct = parse_percent_value(raw_val)
                    if pct is None:
                        errors.append(f"列「{col}」百分比解析失败：「{raw_val}」")
                    else:
                        _set_target(cleaned, act.get("target") or col, pct)
            elif op == "normalize_enum":
                if not blank:
                    text = str(raw_val).strip()
                    mapping = act.get("mapping") or {}
                    mapped = mapping.get(text) or mapping.get(text.lower()) or STATUS_ALIASES.get(text.lower(), STATUS_ALIASES.get(text, text))
                    _set_target(cleaned, act.get("target") or "status", mapped)
            elif op == "declare_custom_field":
                if not blank:
                    key = act["key"]
                    ftype = act["field_type"]
                    ttable = act["target_table"]
                    label = act["label"]
                    val_parsed: Any = None
                    if ftype == "number":
                        val_parsed = parse_float_value(raw_val)
                        if val_parsed is None:
                            errors.append(f"扩展字段「{label}」需要数值，实际为「{raw_val}」")
                        elif float(val_parsed) == int(val_parsed) and "." not in str(raw_val):
                            val_parsed = int(val_parsed)
                    elif ftype == "percent":
                        val_parsed = parse_percent_value(raw_val)
                        if val_parsed is None:
                            errors.append(f"扩展字段「{label}」需要百分比，实际为「{raw_val}」")
                    else:
                        val_parsed = str(raw_val).strip()
                    if val_parsed is not None:
                        custom_by_table.setdefault(ttable, {})[key] = val_parsed
                        flat_custom[key] = val_parsed

        # 宽表/赛程 L0 强校验与派生 ID
        if target_mode == "wide" or target_table == "fixtures":
            date_val = str(cleaned.get("date") or "").strip()
            if not date_val or not re.match(r"^\d{4}-\d{2}-\d{2}$", date_val[:10]):
                errors.append("缺少开赛日期或日期未标准化为 YYYY-MM-DD")
            else:
                cleaned["date"] = date_val[:10]

            home_name = str(cleaned.get("home_team") or "").strip()
            away_name = str(cleaned.get("away_team") or "").strip()
            if not cleaned.get("home_team_id") and home_name:
                cleaned["home_team_id"] = _derive_name_id("team", home_name)
            if not cleaned.get("away_team_id") and away_name:
                cleaned["away_team_id"] = _derive_name_id("team", away_name)
            if not cleaned.get("league_id") and cleaned.get("league_name"):
                cleaned["league_id"] = _derive_name_id("league", str(cleaned["league_name"]))

            if not cleaned.get("home_team_id") or not cleaned.get("away_team_id"):
                errors.append("缺少主队或客队名称/编号（L0 必填）")
            elif home_name and away_name and home_name == away_name:
                errors.append(f"主队与客队不能为同一支球队：「{home_name}」")
            elif str(cleaned.get("home_team_id")) == str(cleaned.get("away_team_id")):
                errors.append("主队 ID 与客队 ID 不能相同")

            for int_field, label in (
                ("home_goals", "主队进球"),
                ("away_goals", "客队进球"),
                ("halftime_home", "半场主进球"),
                ("halftime_away", "半场客进球"),
                ("home_shots", "主队射门"),
                ("away_shots", "客队射门"),
            ):
                if int_field in cleaned:
                    parsed_int = _int_or_error(cleaned[int_field], label, errors)
                    cleaned[int_field] = parsed_int
            for flt_field, label in (
                ("home_xg", "主队xG"),
                ("away_xg", "客队xG"),
                ("home_possession", "主队控球率"),
                ("away_possession", "客队控球率"),
            ):
                if flt_field in cleaned:
                    cleaned[flt_field] = _float_or_error(cleaned[flt_field], label, errors)

            if not cleaned.get("fixture_id") and cleaned.get("date") and cleaned.get("home_team_id") and cleaned.get("away_team_id"):
                pk_seed = f"{cleaned['date']}|{cleaned['home_team_id']}|{cleaned['away_team_id']}"
                cleaned["fixture_id"] = _derive_name_id("match", pk_seed)
            if cleaned.get("status"):
                s_txt = str(cleaned["status"]).strip()
                cleaned["status"] = STATUS_ALIASES.get(s_txt.lower(), STATUS_ALIASES.get(s_txt, s_txt))
            pk_tuple: tuple[Any, ...] = (cleaned.get("fixture_id"),)
        else:
            # 单表强校验
            spec = lis.TABLE_SPEC[target_table]
            for col_name, (col_typ, required) in spec["columns"].items():
                val = cleaned.get(col_name)
                is_empty = val is None or (isinstance(val, str) and not val.strip())
                if is_empty:
                    if required:
                        errors.append(f"必填字段「{col_name}」为空")
                    cleaned[col_name] = None
                    continue
                if col_name in ("date", "snapshot_date"):
                    if not re.match(r"^\d{4}-\d{2}-\d{2}", str(val)):
                        errors.append(f"日期字段「{col_name}」格式应为 YYYY-MM-DD，实际为「{val}」")
                        continue
                    cleaned[col_name] = str(val)[:10]
                elif col_typ == "INTEGER":
                    cleaned[col_name] = _int_or_error(val, col_name, errors)
                elif col_typ == "REAL":
                    cleaned[col_name] = _float_or_error(val, col_name, errors)
                else:
                    cleaned[col_name] = str(val).strip()
            pk_tuple = tuple(cleaned.get(k) for k in spec["pk"])

        if all(p is not None and str(p).strip() != "" for p in pk_tuple):
            if pk_tuple in seen_pks:
                errors.append(f"主键 {pk_tuple} 与第 {seen_pks[pk_tuple]} 行重复")
            else:
                seen_pks[pk_tuple] = row_no

        if custom_by_table:
            cleaned["_custom_by_table"] = custom_by_table
        cleaned["_custom_fields"] = flat_custom

        if len(preview_pairs) < 50:
            preview_cleaned = {k: v for k, v in cleaned.items() if not k.startswith("_")}
            preview_pairs.append({
                "row_no": row_no,
                "raw": raw,
                "cleaned": preview_cleaned,
                "custom_fields": flat_custom,
                "errors": errors,
            })

        if errors:
            quarantine_rows.append({
                "row_no": row_no,
                "reason": "；".join(errors),
                "raw": raw,
            })
        else:
            clean_rows.append(cleaned)

    return {
        "recipe": validated,
        "clean_rows": clean_rows,
        "quarantine_rows": quarantine_rows,
        "preview_pairs": preview_pairs,
        "valid_count": len(clean_rows),
        "quarantine_count": len(quarantine_rows),
        "quarantine_preview": quarantine_rows[:20],
        "detected_custom_fields": list(custom_defs.values()),
    }


def render_quarantine_csv(headers: list[str], quarantine_rows: list[dict[str, Any]]) -> str:
    """把隔离坏行生成带中文错因的 UTF-8 CSV 文本。"""
    buf = io.StringIO()
    cols = ["row_no", "error_reason"] + [h for h in headers if h not in ("row_no", "error_reason")]
    writer = csv.writer(buf)
    writer.writerow(cols)
    for item in quarantine_rows or []:
        raw = item.get("raw") or {}
        row_cells = [item.get("row_no", ""), item.get("reason", "")]
        for h in headers:
            if h in ("row_no", "error_reason"):
                continue
            row_cells.append(raw.get(h, ""))
        writer.writerow(row_cells)
    return buf.getvalue()
