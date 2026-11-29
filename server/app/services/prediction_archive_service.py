"""结构化赛事预测归档与四维复盘结算服务。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 从推演分析正文（单场或多场）抽取标准化比赛预测 JSON（胜平负方向、让步方向、比分、进球数、半全场、置信度与摘要），
   并自动关联会话数据包与本地标准库 `fixtures` 获取 `fixture_id`、开赛时间与赛事编号；
2. 将每场预测独立存入 `workbench.db` 的 `wb_predictions` 表，关联 `report_id` / `session_id` / `message_id`；
3. 赛后提供四条复盘结算通路与零 Token 四维命中率聚合统计：
   - 本地缓存自动复盘（0 点数：仅查 `data/football.db` 已完赛缓存，未命中则跳过）；
   - AI 联网复盘（0 点数：调用免费 `web_search` 查证赛果与大模型核对比分 + 生成归因摘要）；
   - 接口拉赛果（用户显式触发：调 MCP `get_fixture` / `list_fixtures` 拉取半全场比分）；
   - 手录比分复盘（0 点数 0 Token：用户输入半全场或全场比分即时结算）。
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from qxc_football_store import football_db_path

from ..contract import QxcError
from ..db import db
from ..engine.direct_llm import DirectLLM, resolve_config
from . import mcp_client

_CN_TZ = timezone(timedelta(hours=8))
_FINAL_STATUSES = frozenset({"FT", "AET", "PEN"})

_SCORE_PAIR_RE = re.compile(r"^\s*(\d{1,2})\s*[-:：]\s*(\d{1,2})\s*$")
_MATCH_CODE_RE = re.compile(r"(周[一二三四五六日]\s*\d{3}|北单\s*\d{1,4})")
_VS_LINE_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*|\*\*|【|\d+[.)、]\s*)*"
    r"(?:(?:周[一二三四五六日]\s*\d{3}|北单\s*\d{1,4})[：:\s]*)?"
    r"([\u4e00-\u9fa5A-Za-z0-9·.\-]{2,24}?)\s*"
    r"(?:\(主\)|（主）)?\s*(?:vs\.?|VS\.?|Vs\.?|对阵|—)\s*"
    r"([\u4e00-\u9fa5A-Za-z0-9·.\-]{2,24}?)"
    r"(?:\(客\)|（客）)?(?:\s*[（(][^()\n]{1,40}[）)]|\*\*|\n|$)"
)
_QXC_PRED_COMMENT_RE = re.compile(
    r"<!--\s*qxc-predictions\s*:\s*(\[[\s\S]*?\]|\{[\s\S]*?\})\s*-->",
    re.IGNORECASE,
)
_FENCED_JSON_RE = re.compile(r"```json\s*([\s\S]*?)\s*```", re.IGNORECASE)

_EXTRACT_SYSTEM_PROMPT = """你是一个严谨的足球预测结构化提取器。
任务：从输入的赛前分析报告中，提取报告里明确分析预测的所有比赛（可能是 1 场，也可能是多场），输出严格 JSON：
{
  "matches": [
    {
      "fixture_id": "",
      "match_code": "周日010 或空串",
      "league": "联赛名或空串",
      "home_team": "主队名",
      "away_team": "客队名",
      "kickoff_text": "开球时间如 2026-11-30 00:30 或空串",
      "spf": "胜 | 平 | 负 | 胜平 | 平负 | 胜负 | null（若主队不败填 胜平，客队不败填 平负）",
      "rqspf": "让胜 | 让平 | 让负 | 让胜平 | 让平负 | 让胜负 | null",
      "handicap": -1,
      "score": ["1-1", "1-2"],
      "goals": ["2", "3"],
      "bqc": ["平-平", "胜-平"],
      "confidence": "高 | 中 | 低 | null",
      "summary": "1-2句核心研判摘要"
    }
  ]
}
硬规则：
1. 必须只输出合法 JSON 对象，不要输出任何 markdown 解释或代码块外文字。
2. 报告里没有明确给出预测的维度，必须填 null（例如未预测半全场，bqc 必须为 null；未预测让球方向，rqspf 和 handicap 为 null；未预测比分，score 为 null；未预测进球数，goals 为 null）。严禁自行补全或编造报告没写出的预测。
3. 多场比赛（例如竞彩早盘扫描、多场推荐）必须拆成 matches 数组里的多个元素，每场独立一条。
4. 比分统一用 "主-客" 格式（如 "2-1"）；半全场统一用 "半场结果-全场结果" 格式（如 "胜-胜"、"平-胜"、"负-平"）；进球数统一为字符串数组（如 ["2", "3"] 或 ["2-3"] 或 ["大2.5"]）。"""

_WEB_RESULT_SYSTEM_PROMPT = """你是足球赛果核验助手。请仅根据提供的联网搜索摘要，判断目标比赛是否已经完场，并提取半场与全场最终比分。
输出严格 JSON：
{
  "found": true,
  "is_final": true,
  "ht_score": "1-0 或 null（若摘要未提及半场比分必须填 null）",
  "ft_score": "2-1（格式必须为主队进球-客队进球，严格按主队在前、客队在后）",
  "summary": "一句话赛果与复盘归因摘要（中文，如主队下半场连入两球逆转）",
  "evidence": "引用的来源片段"
}
硬规则：
1. 如果搜索摘要里没有明确且无歧义的完场比分，或只是赛前预测新闻，必须返回 {"found": false, "is_final": false, "reason": "未从搜索结果中核实到明确完场比分"}。
2. 严禁猜测比分或颠倒主客队比分顺序；只输出 JSON。"""


def _now() -> int:
    """返回当前 Unix 秒级时间戳。"""
    return int(time.time())


def _clean_team_name(name: Any) -> str:
    """清洗队名中的主客标记与多余符号，便于展示和匹配。"""
    text = str(name or "").strip()
    text = re.sub(r"[（(](?:主|客|中立)[)）]", "", text)
    text = re.sub(r"^[\d.)、#*\s]+", "", text)
    text = re.sub(r"[*`]+$", "", text)
    return text.strip(" ：:｜|-")


def normalize_score_str(raw: Any) -> str | None:
    """把 '2:1' / '2 - 1' 归一化为标准 '2-1'；特殊值保留 '胜其他'/'平其他'/'负其他'。"""
    text = str(raw or "").strip()
    if not text:
        return None
    if text in ("胜其他", "平其他", "负其他"):
        return text
    m = _SCORE_PAIR_RE.match(text)
    if not m:
        return None
    return f"{int(m.group(1))}-{int(m.group(2))}"


def parse_score_pair(raw: Any) -> tuple[int, int] | None:
    """解析 '2-1' / '2:1' 为 (home_goals, away_goals)；非法返回 None。"""
    norm = normalize_score_str(raw)
    if not norm or "-" not in norm:
        return None
    left, right = norm.split("-", 1)
    return int(left), int(right)


def normalize_spf(raw: Any) -> str | None:
    """把胜平负文字表达归一化为标准码（胜/平/负/胜平/平负/胜负）。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in ("null", "none", "暂无", "未知", "-"):
        return None
    # 剥离字段标签与置信度标注，避免「胜平负方向」本身干扰字符抽取
    cleaned = re.sub(r"\*+", "", text)
    cleaned = re.sub(r"(?:核心结论|胜平负方向|胜平负|研判倾向|推荐方向|预测方向|方向)[：:\s]*", "", cleaned)
    cleaned = re.sub(r"[|｜]?置信度.*$", "", cleaned)
    cleaned = re.sub(r"【[高中低]】", "", cleaned).strip()
    compact = re.sub(r"[\s/,，、|+`：:]+", "", cleaned)
    direct_map = {
        "主胜": "胜",
        "平局": "平",
        "客胜": "负",
        "胜": "胜",
        "平": "平",
        "负": "负",
        "主不败": "胜平",
        "主队不败": "胜平",
        "不败": "胜平",
        "胜平": "胜平",
        "平胜": "胜平",
        "客不败": "平负",
        "客队不败": "平负",
        "平负": "平负",
        "负平": "平负",
        "双平": "平",
        "分胜负": "胜负",
        "胜负": "胜负",
        "负胜": "胜负",
    }
    if compact in direct_map:
        return direct_map[compact]
    # 先匹配明确词组（避免「客胜」被当成「胜」）
    if "主队不败" in cleaned or "主不败" in cleaned:
        return "胜平"
    if "客队不败" in cleaned or "客不败" in cleaned:
        return "平负"
    if "分胜负" in cleaned:
        return "胜负"
    tokens: list[str] = []
    scan = cleaned
    if "主胜" in scan:
        tokens.append("胜")
        scan = scan.replace("主胜", "")
    if "客胜" in scan:
        tokens.append("负")
        scan = scan.replace("客胜", "")
    if "平局" in scan or "平" in scan:
        tokens.append("平")
    if "胜" in scan:
        tokens.append("胜")
    if "负" in scan:
        tokens.append("负")
    ordered = "".join(ch for ch in ("胜", "平", "负") if ch in tokens)
    if ordered in ("胜", "平", "负", "胜平", "平负", "胜负"):
        return ordered
    return None


def normalize_rqspf(raw: Any) -> str | None:
    """归一化让步胜平负方向（让胜/让平/让负/让胜平/让平负/让胜负）。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in ("null", "none", "暂无", "-"):
        return None
    compact = re.sub(r"[\s/,，、|+]+", "", text)
    if compact in ("让胜", "让平", "让负", "让胜平", "让平负", "让胜负"):
        return compact
    stripped = compact.replace("让球", "").replace("让分", "").replace("让", "")
    base = normalize_spf(stripped)
    if not base:
        return None
    return "让" + base


def normalize_bqc(raw: Any) -> list[str] | None:
    """把半全场预测（字符串或列表）归一化为 ['胜-胜', '平-胜']。"""
    if raw is None:
        return None
    if isinstance(raw, list):
        items = raw
    else:
        cleaned = re.sub(r"[*`：:｜|【】（）()]+", " ", str(raw))
        items = re.split(r"[,，、/\s]+", cleaned.strip())
    out: list[str] = []
    for item in items:
        s = str(item or "").strip()
        if not s or s.lower() in ("null", "none", "暂无", "-"):
            continue
        compact = re.sub(r"[\s\-—~/:：*`]+", "", s)
        if len(compact) == 2 and all(ch in ("胜", "平", "负") for ch in compact):
            val = f"{compact[0]}-{compact[1]}"
            if val not in out:
                out.append(val)
    return out or None


def normalize_scores(raw: Any) -> list[str] | None:
    """把比分预测归一化为标准字符串列表。"""
    if raw is None:
        return None
    items = raw if isinstance(raw, list) else re.split(r"[,，、/\s]+", str(raw).strip())
    out: list[str] = []
    for item in items:
        norm = normalize_score_str(item)
        if norm and norm not in out:
            out.append(norm)
    return out or None


def normalize_goals(raw: Any) -> list[str] | None:
    """把进球数预测归一化为非空字符串列表（保留 2 / 3 / 2-3 / 7+ / 大2.5 / 小2.5）。"""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return [str(int(raw))]
    items = raw if isinstance(raw, list) else re.split(r"[,，、/\s]+", str(raw).strip())
    out: list[str] = []
    for item in items:
        s = str(item or "").strip()
        if not s or s.lower() in ("null", "none", "暂无", "-"):
            continue
        s = s.replace("球", "").replace("总进球", "").strip()
        if s and s not in out:
            out.append(s)
    return out or None


def normalize_confidence(raw: Any) -> str | None:
    """归一化置信度为 高 / 中 / 低。"""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s in ("high", "高"):
        return "高"
    if s in ("medium", "mid", "中"):
        return "中"
    if s in ("low", "低"):
        return "低"
    return None


def normalize_prediction_payload(raw: dict[str, Any] | None) -> dict[str, Any]:
    """把外部/提取传入的预测载荷归一化为标准结构，缺失维度统一置 None。"""
    src = dict(raw or {})
    handicap_val: float | None = None
    if src.get("handicap") not in (None, "", "null"):
        try:
            handicap_val = float(src["handicap"])
        except (TypeError, ValueError):
            handicap_val = None
    return {
        "spf": normalize_spf(src.get("spf")),
        "rqspf": normalize_rqspf(src.get("rqspf")),
        "handicap": handicap_val,
        "score": normalize_scores(src.get("score")),
        "goals": normalize_goals(src.get("goals")),
        "bqc": normalize_bqc(src.get("bqc")),
        "confidence": normalize_confidence(src.get("confidence")),
        "summary": str(src.get("summary") or "").strip()[:500],
    }


def _goal_token_matches(token: str, total_goals: int) -> bool | None:
    """判断单个进球数表达是否命中总进球数；无法解析返回 None。"""
    t = str(token or "").strip()
    if not t:
        return None
    if re.fullmatch(r"\d{1,2}", t):
        return total_goals == int(t)
    m_plus = re.fullmatch(r"(\d{1,2})\+", t)
    if m_plus:
        return total_goals >= int(m_plus.group(1))
    m_range = re.fullmatch(r"(\d{1,2})\s*[-~至]\s*(\d{1,2})", t)
    if m_range:
        lo, hi = int(m_range.group(1)), int(m_range.group(2))
        return min(lo, hi) <= total_goals <= max(lo, hi)
    m_over = re.fullmatch(r"(?:大|大于|over)\s*(\d+(?:\.\d+)?)", t, re.IGNORECASE)
    if m_over:
        return total_goals > float(m_over.group(1))
    m_under = re.fullmatch(r"(?:小|小于|under)\s*(\d+(?:\.\d+)?)", t, re.IGNORECASE)
    if m_under:
        return total_goals < float(m_under.group(1))
    return None


def _score_token_matches(token: str, ft_home: int, ft_away: int) -> bool:
    """判断单个比分预测是否命中全场比分（含胜/平/负其他口径）。"""
    exact = f"{ft_home}-{ft_away}"
    if token == exact:
        return True
    if token == "胜其他" and ft_home > ft_away:
        return ft_home > 5 or ft_away > 2 or (ft_home == 4 and ft_away == 2) is False and ft_home >= 4 and ft_away >= 3
    if token == "平其他" and ft_home == ft_away:
        return ft_home >= 4
    if token == "负其他" and ft_away > ft_home:
        return ft_away > 5 or ft_home > 2
    return False


def evaluate_prediction(
    prediction: dict[str, Any],
    ft_home: int,
    ft_away: int,
    ht_home: int | None = None,
    ht_away: int | None = None,
) -> dict[str, Any]:
    """按实际半场/全场比分做确定性四维复盘评估（胜平负/让步/比分/进球数/半全场）。

    Returns:
        {"spf", "rqspf", "score", "goals", "bqc", "actual_spf", "actual_bqc", "total_goals"}
    """
    pred = normalize_prediction_payload(prediction)
    actual_spf = "胜" if ft_home > ft_away else ("平" if ft_home == ft_away else "负")
    total_goals = int(ft_home) + int(ft_away)
    actual_bqc: str | None = None
    if ht_home is not None and ht_away is not None:
        ht_res = "胜" if ht_home > ht_away else ("平" if ht_home == ht_away else "负")
        actual_bqc = f"{ht_res}-{actual_spf}"

    # 1. 胜平负方向
    if pred["spf"]:
        spf_status = "hit" if actual_spf in pred["spf"] else "miss"
    else:
        spf_status = "unpredicted"

    # 2. 让步胜平负（需有明确 handicap 数值才评估，不猜让球数）
    if pred["rqspf"] and pred["handicap"] is not None:
        diff = (float(ft_home) + float(pred["handicap"])) - float(ft_away)
        if abs(diff) < 1e-9:
            actual_rq = "平"
        elif diff > 0:
            actual_rq = "胜"
        else:
            actual_rq = "负"
        rq_allowed = pred["rqspf"].replace("让", "")
        rqspf_status = "hit" if actual_rq in rq_allowed else "miss"
    else:
        rqspf_status = "unpredicted"

    # 3. 精确比分
    if pred["score"]:
        hit_score = any(_score_token_matches(tok, ft_home, ft_away) for tok in pred["score"])
        score_status = "hit" if hit_score else "miss"
    else:
        score_status = "unpredicted"

    # 4. 总进球数
    if pred["goals"]:
        checks = [_goal_token_matches(tok, total_goals) for tok in pred["goals"]]
        valid_checks = [c for c in checks if c is not None]
        if valid_checks:
            goals_status = "hit" if any(valid_checks) else "miss"
        else:
            goals_status = "unpredicted"
    else:
        goals_status = "unpredicted"

    # 5. 半全场
    if pred["bqc"]:
        if actual_bqc is None:
            bqc_status = "pending_ht"
        else:
            bqc_status = "hit" if actual_bqc in pred["bqc"] else "miss"
    else:
        bqc_status = "unpredicted"

    return {
        "spf": spf_status,
        "rqspf": rqspf_status,
        "score": score_status,
        "goals": goals_status,
        "bqc": bqc_status,
        "actual_spf": actual_spf,
        "actual_bqc": actual_bqc,
        "total_goals": total_goals,
    }


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    """把 wb_predictions 数据库行转换为接口响应结构。"""
    try:
        pred = json.loads(row["prediction_json"] or "{}")
    except json.JSONDecodeError:
        pred = {}
    eval_obj = None
    if row["eval_json"]:
        try:
            eval_obj = json.loads(row["eval_json"])
        except json.JSONDecodeError:
            eval_obj = None
    return {
        "id": int(row["id"]),
        "report_id": int(row["report_id"]) if row["report_id"] is not None else None,
        "session_id": int(row["session_id"]),
        "message_id": int(row["message_id"]) if row["message_id"] is not None else None,
        "fixture_id": str(row["fixture_id"] or ""),
        "match_code": str(row["match_code"] or ""),
        "league": str(row["league"] or ""),
        "home_team": str(row["home_team"] or ""),
        "away_team": str(row["away_team"] or ""),
        "kickoff_ts": int(row["kickoff_ts"]) if row["kickoff_ts"] is not None else None,
        "kickoff_text": str(row["kickoff_text"] or ""),
        "prediction": normalize_prediction_payload(pred),
        "status": str(row["status"] or "pending"),
        "actual_ht_score": row["actual_ht_score"],
        "actual_ft_score": row["actual_ft_score"],
        "result_source": str(row["result_source"] or ""),
        "eval": eval_obj,
        "review_note": str(row["review_note"] or ""),
        "settled_at": int(row["settled_at"]) if row["settled_at"] is not None else None,
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
    }


def _session_packs_context(session_id: int | None) -> list[dict[str, Any]]:
    """读取会话已挂载的数据包摘要，用于自动匹配 fixture_id、联赛和开球时间。"""
    if not session_id:
        return []
    with db() as conn:
        rows = conn.execute(
            "SELECT fixture_id, title, pack_json FROM wb_session_packs WHERE session_id = ? ORDER BY id DESC",
            (int(session_id),),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item: dict[str, Any] = {"fixture_id": str(r["fixture_id"] or ""), "title": str(r["title"] or "")}
        if r["pack_json"]:
            try:
                pack = json.loads(r["pack_json"])
                fix = pack.get("fixture") if isinstance(pack, dict) else None
                if isinstance(fix, dict):
                    item.update({
                        "league": str(fix.get("league_name") or fix.get("league") or ""),
                        "home_team": str(fix.get("home_zh") or fix.get("home_team_name") or fix.get("home") or ""),
                        "away_team": str(fix.get("away_zh") or fix.get("away_team_name") or fix.get("away") or ""),
                        "kickoff_ts": fix.get("kickoff_ts"),
                        "match_code": str(fix.get("cn_lottery_code") or fix.get("cn_lottery_code_beidan") or ""),
                    })
            except json.JSONDecodeError:
                pass
        out.append(item)
    return out


def _parse_kickoff_ts(raw: Any) -> int | None:
    """把 Unix 时间戳或 ISO/YYYY-MM-DD HH:MM 字符串转为秒级时间戳。"""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        v = int(raw)
        return v // 1000 if v > 10_000_000_000 else v
    s = str(raw).strip()
    if s.isdigit():
        v = int(s)
        return v // 1000 if v > 10_000_000_000 else v
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s[:19], fmt).replace(tzinfo=_CN_TZ)
            return int(dt.timestamp())
        except ValueError:
            continue
    return None


def _fmt_kickoff_text(ts_val: Any) -> str:
    """把时间戳或时间文本格式化为北京时间 YYYY-MM-DD HH:MM。"""
    ts = _parse_kickoff_ts(ts_val)
    if ts:
        return datetime.fromtimestamp(ts, tz=_CN_TZ).strftime("%Y-%m-%d %H:%M")
    return str(ts_val or "").strip()


def _connect_football_ro() -> sqlite3.Connection | None:
    """只读连接 data/football.db（不存在时返回 None，绝不主动建空库）。"""
    path = Path(football_db_path())
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _lookup_local_fixture(
    fb_conn: sqlite3.Connection | None,
    *,
    fixture_id: str = "",
    match_code: str = "",
    home_team: str = "",
    away_team: str = "",
    only_final: bool = False,
) -> sqlite3.Row | None:
    """按 fixture_id → 编号 → 主客队名在本地 football.db 精确或模糊查找赛程行。"""
    if fb_conn is None:
        return None
    final_sql = " AND (is_final = 1 OR status_short IN ('FT','AET','PEN'))" if only_final else ""
    if fixture_id:
        row = fb_conn.execute(
            f"SELECT * FROM fixtures WHERE fixture_id = ?{final_sql} LIMIT 1",
            (fixture_id.strip(),),
        ).fetchone()
        if row:
            return row
    code_clean = re.sub(r"\s+", "", str(match_code or ""))
    if code_clean:
        row = fb_conn.execute(
            f"SELECT * FROM fixtures WHERE (REPLACE(cn_lottery_code, ' ', '') = ? "
            f"OR REPLACE(cn_lottery_code_beidan, ' ', '') = ?){final_sql} "
            f"ORDER BY date DESC LIMIT 1",
            (code_clean, code_clean),
        ).fetchone()
        if row:
            return row
    h = _clean_team_name(home_team)
    a = _clean_team_name(away_team)
    if h and a:
        row = fb_conn.execute(
            f"SELECT * FROM fixtures WHERE ("
            f"(home_zh = ? OR home_team_name = ? OR home_zh LIKE ?) AND "
            f"(away_zh = ? OR away_team_name = ? OR away_zh LIKE ?)"
            f"){final_sql} ORDER BY date DESC LIMIT 1",
            (h, h, f"%{h}%", a, a, f"%{a}%"),
        ).fetchone()
        if row:
            return row
    return None


def _enrich_match_item(
    raw: dict[str, Any],
    packs: list[dict[str, Any]],
    fb_conn: sqlite3.Connection | None,
) -> dict[str, Any] | None:
    """补全抽取出的单场预测元数据（fixture_id / league / kickoff / normalized prediction）。"""
    home = _clean_team_name(raw.get("home_team"))
    away = _clean_team_name(raw.get("away_team"))
    if not home or not away:
        return None
    fixture_id = str(raw.get("fixture_id") or "").strip()
    match_code = re.sub(r"\s+", "", str(raw.get("match_code") or ""))
    league = str(raw.get("league") or "").strip()
    kickoff_text = str(raw.get("kickoff_text") or "").strip()
    kickoff_ts = _parse_kickoff_ts(raw.get("kickoff_ts") or kickoff_text)

    # 先匹配会话已挂数据包
    for p in packs:
        ph = _clean_team_name(p.get("home_team"))
        pa = _clean_team_name(p.get("away_team"))
        if (fixture_id and fixture_id == p.get("fixture_id")) or (
            ph and pa and (home in ph or ph in home) and (away in pa or pa in away)
        ):
            fixture_id = fixture_id or str(p.get("fixture_id") or "")
            league = league or str(p.get("league") or "")
            match_code = match_code or str(p.get("match_code") or "")
            if not kickoff_ts and p.get("kickoff_ts"):
                kickoff_ts = _parse_kickoff_ts(p.get("kickoff_ts"))
            if not kickoff_text and p.get("kickoff_ts"):
                kickoff_text = _fmt_kickoff_text(p.get("kickoff_ts"))
            break

    # 再匹配本地 football.db 补全缺失 ID/时间/联赛
    fb_row = _lookup_local_fixture(
        fb_conn,
        fixture_id=fixture_id,
        match_code=match_code,
        home_team=home,
        away_team=away,
        only_final=False,
    )
    if fb_row is not None:
        fixture_id = fixture_id or str(fb_row["fixture_id"] or "")
        league = league or str(fb_row["league_name"] or "")
        match_code = match_code or str(fb_row["cn_lottery_code"] or fb_row["cn_lottery_code_beidan"] or "")
        if not kickoff_ts and fb_row["kickoff_ts"]:
            kickoff_ts = _parse_kickoff_ts(fb_row["kickoff_ts"])
        if not kickoff_text and (kickoff_ts or fb_row["date"]):
            kickoff_text = _fmt_kickoff_text(kickoff_ts) if kickoff_ts else str(fb_row["date"] or "")

    pred = normalize_prediction_payload(raw)
    return {
        "fixture_id": fixture_id,
        "match_code": match_code,
        "league": league,
        "home_team": home,
        "away_team": away,
        "kickoff_ts": kickoff_ts,
        "kickoff_text": kickoff_text or (_fmt_kickoff_text(kickoff_ts) if kickoff_ts else ""),
        "prediction": pred,
    }


def _extract_from_embedded_json(content_md: str) -> list[dict[str, Any]]:
    """优先提取报告内嵌的结构化预测 JSON 注释或代码块。"""
    candidates: list[str] = []
    for m in _QXC_PRED_COMMENT_RE.finditer(content_md):
        candidates.append(m.group(1))
    for m in _FENCED_JSON_RE.finditer(content_md):
        candidates.append(m.group(1))

    for raw in candidates:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items: list[dict[str, Any]] = []
        if isinstance(obj, list):
            items = [x for x in obj if isinstance(x, dict)]
        elif isinstance(obj, dict):
            if isinstance(obj.get("matches"), list):
                items = [x for x in obj["matches"] if isinstance(x, dict)]
            elif isinstance(obj.get("predictions"), list):
                items = [x for x in obj["predictions"] if isinstance(x, dict)]
            elif obj.get("home_team") and obj.get("away_team"):
                items = [obj]
        valid = [x for x in items if x.get("home_team") and x.get("away_team")]
        if valid:
            return valid
    return []


def _parse_json_object_from_text(text: str) -> dict[str, Any] | None:
    """容错解析模型回复中的 JSON 对象（剥离可选代码块围栏）。"""
    s = str(text or "").strip()
    if not s:
        return None
    fenced = _FENCED_JSON_RE.search(s)
    if fenced:
        s = fenced.group(1).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start >= 0 and end > start:
        s = s[start:end + 1]
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _heuristic_extract_matches(content_md: str) -> list[dict[str, Any]]:
    """纯规则 Markdown 多场/单场预测兜底解析（不依赖大模型，零成本）。"""
    clean_md = _QXC_PRED_COMMENT_RE.sub("", content_md or "")
    hits = list(_VS_LINE_RE.finditer(clean_md))
    if not hits:
        return []

    matches: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for idx, m in enumerate(hits):
        home = _clean_team_name(m.group(1))
        away = _clean_team_name(m.group(2))
        if not home or not away or len(home) > 20 or len(away) > 20:
            continue
        if (home, away) in seen_pairs:
            continue
        seen_pairs.add((home, away))

        sec_start = m.start()
        sec_end = hits[idx + 1].start() if idx + 1 < len(hits) else len(clean_md)
        chunk = clean_md[sec_start:sec_end]

        code_m = _MATCH_CODE_RE.search(chunk[:160])
        match_code = re.sub(r"\s+", "", code_m.group(1)) if code_m else ""

        ko_m = re.search(r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}|\d{2}:\d{2})", chunk[:240])
        kickoff_text = ko_m.group(1) if ko_m else ""

        fid_m = re.search(r"fixture_id[\s`：:]*([a-z]+:[A-Za-z0-9_-]+)", chunk[:400])
        fixture_id = fid_m.group(1) if fid_m else ""

        spf = None
        for line in chunk.splitlines():
            if any(k in line for k in ("核心结论", "胜平负", "方向", "研判倾向", "推荐方向")):
                spf = normalize_spf(line)
                if spf:
                    break
        if not spf:
            if re.search(r"主队?不败", chunk):
                spf = "胜平"
            elif re.search(r"客队?不败", chunk):
                spf = "平负"

        scores: list[str] | None = None
        for line in chunk.splitlines():
            if "比分" in line:
                found = [f"{a}-{b}" for a, b in re.findall(r"(\d)\s*[-:]\s*(\d)", line)]
                if found:
                    scores = list(dict.fromkeys(found))
                    break

        goals: list[str] | None = None
        for line in chunk.splitlines():
            if "进球数" in line or "总进球" in line:
                g_tokens = re.findall(r"(\d+\s*[-~]\s*\d+|\d+\+?|[大小]\s*\d+(?:\.\d+)?)", line)
                if g_tokens:
                    goals = list(dict.fromkeys(tok.replace(" ", "") for tok in g_tokens))
                    break

        bqc: list[str] | None = None
        for line in chunk.splitlines():
            if "半全场" in line:
                bqc = normalize_bqc(line.split("半全场", 1)[-1])
                if bqc:
                    break

        conf = None
        conf_m = re.search(r"置信度[^高中低\n]{0,8}([高中低])|【([高中低])】", chunk)
        if conf_m:
            conf = conf_m.group(1) or conf_m.group(2)

        summary = ""
        sum_m = re.search(r"(?:核心结论|研判摘要|结论)[：:\s*]*([^\n]{6,180})", chunk)
        if sum_m:
            summary = re.sub(r"[*`]+", "", sum_m.group(1)).strip()

        matches.append({
            "fixture_id": fixture_id,
            "match_code": match_code,
            "league": "",
            "home_team": home,
            "away_team": away,
            "kickoff_text": kickoff_text,
            "spf": spf,
            "rqspf": None,
            "handicap": None,
            "score": scores,
            "goals": goals,
            "bqc": bqc,
            "confidence": conf,
            "summary": summary,
        })
    return matches


async def extract_predictions_from_content(
    content_md: str,
    *,
    session_id: int | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """从单场或多场分析报告抽取结构化预测清单，供用户预览确认后入库。

    优先级：内嵌结构化 JSON 注释/代码块 → DirectLLM 结构化抽取 → Markdown 规则兜底。
    """
    text = str(content_md or "").strip()
    if not text:
        return {"extractor": "empty", "matches": []}

    packs = _session_packs_context(session_id)
    extractor = "embedded_json"
    raw_items = _extract_from_embedded_json(text)

    if not raw_items and use_llm:
        try:
            llm_cfg = resolve_config()
            packs_hint = json.dumps(packs, ensure_ascii=False) if packs else "[]"
            clipped = _QXC_PRED_COMMENT_RE.sub("", text)[:14000]
            user_prompt = (
                f"当前会话已挂数据包参考（可辅助补全 fixture_id 与对阵，若报告分析的是其他场次请以报告为准）：\n"
                f"{packs_hint}\n\n"
                f"需要提取结构化预测的分析报告正文如下：\n{clipped}"
            )
            reply = await DirectLLM(llm_cfg).complete(
                [
                    {"role": "system", "content": _EXTRACT_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=2200,
                web_search=False,
            )
            parsed = _parse_json_object_from_text(reply)
            if parsed and isinstance(parsed.get("matches"), list):
                raw_items = [x for x in parsed["matches"] if isinstance(x, dict)]
                extractor = "llm"
        except Exception:  # noqa: BLE001
            raw_items = []

    if not raw_items:
        raw_items = _heuristic_extract_matches(text)
        extractor = "heuristic"

    # 若正文只是一份纯对阵解析不出但会话恰好只挂了 1 场数据包，保留一个空预测模板方便用户填写
    if not raw_items and len(packs) == 1 and packs[0].get("home_team") and packs[0].get("away_team"):
        raw_items = [{
            "fixture_id": packs[0].get("fixture_id", ""),
            "match_code": packs[0].get("match_code", ""),
            "league": packs[0].get("league", ""),
            "home_team": packs[0].get("home_team", ""),
            "away_team": packs[0].get("away_team", ""),
            "kickoff_text": _fmt_kickoff_text(packs[0].get("kickoff_ts")),
        }]
        extractor = "pack_template"

    fb_conn = _connect_football_ro()
    try:
        enriched: list[dict[str, Any]] = []
        for item in raw_items:
            one = _enrich_match_item(item, packs, fb_conn)
            if one:
                enriched.append(one)
    finally:
        if fb_conn is not None:
            fb_conn.close()

    return {"extractor": extractor, "matches": enriched}


def save_predictions_batch(
    *,
    session_id: int,
    report_id: int | None,
    message_id: int | None,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """批量将用户确认后的 1..N 场结构化预测写入 `wb_predictions`。"""
    if not items:
        return []
    now = _now()
    packs = _session_packs_context(session_id)
    fb_conn = _connect_football_ro()
    prepared: list[dict[str, Any]] = []
    try:
        for raw in items:
            merged = dict(raw or {})
            if isinstance(merged.get("prediction"), dict):
                pred_part = merged.pop("prediction")
                merged = {**merged, **pred_part}
            enriched = _enrich_match_item(merged, packs, fb_conn)
            if enriched is None:
                raise QxcError("PREDICTION_INVALID_PAYLOAD", detail="每条比赛预测都必须包含主队与客队名称")
            prepared.append(enriched)
    finally:
        if fb_conn is not None:
            fb_conn.close()

    inserted_ids: list[int] = []
    with db() as conn:
        for item in prepared:
            cur = conn.execute(
                "INSERT INTO wb_predictions "
                "(report_id, session_id, message_id, fixture_id, match_code, league, "
                "home_team, away_team, kickoff_ts, kickoff_text, prediction_json, "
                "status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (
                    report_id,
                    int(session_id),
                    message_id,
                    item["fixture_id"],
                    item["match_code"],
                    item["league"],
                    item["home_team"],
                    item["away_team"],
                    item["kickoff_ts"],
                    item["kickoff_text"],
                    json.dumps(item["prediction"], ensure_ascii=False),
                    now,
                    now,
                ),
            )
            inserted_ids.append(int(cur.lastrowid))
        placeholders = ",".join("?" for _ in inserted_ids)
        rows = conn.execute(
            f"SELECT * FROM wb_predictions WHERE id IN ({placeholders}) ORDER BY id ASC",
            inserted_ids,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_prediction(prediction_id: int) -> dict[str, Any]:
    """按 ID 读取单条预测记录，不存在抛 NOT_FOUND。"""
    with db() as conn:
        row = conn.execute("SELECT * FROM wb_predictions WHERE id = ?", (int(prediction_id),)).fetchone()
    if not row:
        raise QxcError("NOT_FOUND", resource="赛事预测记录", id=prediction_id)
    return _row_to_dict(row)


def compute_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """基于已入库预测列表计算四维命中率（胜平负/比分/进球数/半全场，均不含未预测项）。"""
    dims = {
        "spf": {"label": "胜平负方向", "predicted": 0, "settled": 0, "hit": 0, "miss": 0, "hit_rate": None},
        "rqspf": {"label": "让步方向", "predicted": 0, "settled": 0, "hit": 0, "miss": 0, "hit_rate": None},
        "score": {"label": "比分预测", "predicted": 0, "settled": 0, "hit": 0, "miss": 0, "hit_rate": None},
        "goals": {"label": "总进球数", "predicted": 0, "settled": 0, "hit": 0, "miss": 0, "hit_rate": None},
        "bqc": {"label": "半全场", "predicted": 0, "settled": 0, "hit": 0, "miss": 0, "hit_rate": None},
    }
    pending_count = 0
    settled_count = 0

    for item in rows:
        if item["status"] == "pending":
            pending_count += 1
        elif item["status"] == "settled":
            settled_count += 1
        pred = item.get("prediction") or {}
        ev = item.get("eval") or {}
        for key, bucket in dims.items():
            has_pred = bool(pred.get(key)) and (key != "rqspf" or pred.get("handicap") is not None)
            if has_pred:
                bucket["predicted"] += 1
            if item["status"] == "settled":
                res = ev.get(key)
                if res == "hit":
                    bucket["settled"] += 1
                    bucket["hit"] += 1
                elif res == "miss":
                    bucket["settled"] += 1
                    bucket["miss"] += 1

    for bucket in dims.values():
        if bucket["settled"] > 0:
            bucket["hit_rate"] = round(bucket["hit"] / bucket["settled"], 4)

    return {
        "total": len(rows),
        "pending_count": pending_count,
        "settled_count": settled_count,
        "dimensions": dims,
    }


def list_predictions(
    *,
    status: str | None = None,
    session_id: int | None = None,
    report_id: int | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """列出结构化赛事预测并返回四维命中率统计。"""
    where: list[str] = []
    params: list[Any] = []
    if status and status in ("pending", "settled", "void"):
        where.append("status = ?")
        params.append(status)
    if session_id is not None:
        where.append("session_id = ?")
        params.append(int(session_id))
    if report_id is not None:
        where.append("report_id = ?")
        params.append(int(report_id))

    sql = "SELECT * FROM wb_predictions"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit), 500)))

    with db() as conn:
        rows = conn.execute(sql, params).fetchall()
        all_rows = conn.execute(
            "SELECT status, prediction_json, eval_json FROM wb_predictions ORDER BY id DESC"
        ).fetchall()

    items = [_row_to_dict(r) for r in rows]
    stats_input = [
        {
            "status": r["status"],
            "prediction": json.loads(r["prediction_json"] or "{}") if r["prediction_json"] else {},
            "eval": json.loads(r["eval_json"] or "{}") if r["eval_json"] else {},
        }
        for r in all_rows
    ]
    stats = compute_stats(stats_input)
    return {"items": items, "stats": stats}


def delete_prediction(prediction_id: int) -> None:
    """删除单条预测记录。"""
    with db() as conn:
        cur = conn.execute("DELETE FROM wb_predictions WHERE id = ?", (int(prediction_id),))
        if cur.rowcount == 0:
            raise QxcError("NOT_FOUND", resource="赛事预测记录", id=prediction_id)


def _apply_settlement(
    prediction_id: int,
    *,
    ft_home: int,
    ft_away: int,
    ht_home: int | None,
    ht_away: int | None,
    result_source: str,
    review_note: str = "",
) -> dict[str, Any]:
    """把确定的比赛结果写入 `wb_predictions` 并落库四维判定 JSON。"""
    rec = get_prediction(prediction_id)
    ev = evaluate_prediction(
        rec["prediction"],
        ft_home=ft_home,
        ft_away=ft_away,
        ht_home=ht_home,
        ht_away=ht_away,
    )
    ft_str = f"{int(ft_home)}-{int(ft_away)}"
    ht_str = f"{int(ht_home)}-{int(ht_away)}" if (ht_home is not None and ht_away is not None) else None
    now = _now()
    note = str(review_note or "").strip()[:500] or rec.get("review_note") or ""
    with db() as conn:
        conn.execute(
            "UPDATE wb_predictions SET status = 'settled', actual_ht_score = ?, "
            "actual_ft_score = ?, result_source = ?, eval_json = ?, review_note = ?, "
            "settled_at = ?, updated_at = ? WHERE id = ?",
            (
                ht_str,
                ft_str,
                result_source,
                json.dumps(ev, ensure_ascii=False),
                note,
                now,
                now,
                int(prediction_id),
            ),
        )
    return get_prediction(prediction_id)


def settle_manual(
    prediction_id: int,
    *,
    ft_score: str,
    ht_score: str | None = None,
    review_note: str = "",
) -> dict[str, Any]:
    """手录比分并立即完成四维复盘判定（0 点数 0 Token）。"""
    ft_pair = parse_score_pair(ft_score)
    if ft_pair is None:
        raise QxcError("PREDICTION_INVALID_SCORE", score=ft_score, detail="全场比分格式应为 '主-客'（如 2-1）")
    ht_pair: tuple[int, int] | None = None
    if ht_score is not None and str(ht_score).strip():
        ht_pair = parse_score_pair(ht_score)
        if ht_pair is None:
            raise QxcError("PREDICTION_INVALID_SCORE", score=ht_score, detail="半场比分格式应为 '主-客'（如 1-0）")
    return _apply_settlement(
        prediction_id,
        ft_home=ft_pair[0],
        ft_away=ft_pair[1],
        ht_home=ht_pair[0] if ht_pair else None,
        ht_away=ht_pair[1] if ht_pair else None,
        result_source="manual",
        review_note=review_note,
    )


def _scores_from_fixture_dict(fix: dict[str, Any]) -> tuple[int, int, int | None, int | None] | None:
    """从标准赛程字典抽取已完场的 (ft_home, ft_away, ht_home, ht_away)。"""
    status_short = str(fix.get("status_short") or fix.get("status") or "").upper()
    is_final = bool(fix.get("is_final")) or status_short in _FINAL_STATUSES
    ft_h = fix.get("fulltime_home")
    ft_a = fix.get("fulltime_away")
    if ft_h is None or ft_a is None:
        ft_h = fix.get("home_goals")
        ft_a = fix.get("away_goals")
    if not is_final or ft_h is None or ft_a is None:
        return None
    ht_h = fix.get("halftime_home")
    ht_a = fix.get("halftime_away")
    return (
        int(ft_h),
        int(ft_a),
        int(ht_h) if ht_h is not None else None,
        int(ht_a) if ht_a is not None else None,
    )


def settle_from_local_cache(limit: int = 50) -> dict[str, Any]:
    """零点数自动复盘：只读取本地 `data/football.db` 已完赛缓存；未缓存场次直接跳过。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM wb_predictions WHERE status = 'pending' ORDER BY id ASC LIMIT ?",
            (max(1, min(int(limit), 200)),),
        ).fetchall()
    pending = [_row_to_dict(r) for r in rows]
    if not pending:
        return {"checked": 0, "settled": 0, "skipped": 0, "settled_ids": []}

    fb_conn = _connect_football_ro()
    if fb_conn is None:
        return {"checked": len(pending), "settled": 0, "skipped": len(pending), "settled_ids": []}

    settled_ids: list[int] = []
    try:
        for item in pending:
            fb_row = _lookup_local_fixture(
                fb_conn,
                fixture_id=item["fixture_id"],
                match_code=item["match_code"],
                home_team=item["home_team"],
                away_team=item["away_team"],
                only_final=True,
            )
            if fb_row is None:
                continue
            parsed = _scores_from_fixture_dict(dict(fb_row))
            if parsed is None:
                continue
            ft_h, ft_a, ht_h, ht_a = parsed
            _apply_settlement(
                item["id"],
                ft_home=ft_h,
                ft_away=ft_a,
                ht_home=ht_h,
                ht_away=ht_a,
                result_source="local_cache",
            )
            settled_ids.append(item["id"])
    finally:
        fb_conn.close()

    return {
        "checked": len(pending),
        "settled": len(settled_ids),
        "skipped": len(pending) - len(settled_ids),
        "settled_ids": settled_ids,
    }


async def settle_via_cloud_api(prediction_id: int) -> dict[str, Any]:
    """用户显式点击「接口拉赛果」：通过 MCP 数据源拉取半全场比分并复盘。"""
    item = get_prediction(prediction_id)
    fix_dict: dict[str, Any] | None = None

    with mcp_client.call_context(session_id=item["session_id"], caller="prediction_review"):
        if item["fixture_id"]:
            try:
                raw = await mcp_client.call_tool("get_fixture", {"fixture_id": item["fixture_id"]})
                data = mcp_client.unwrap(raw)
                if isinstance(data, dict):
                    fix_dict = data.get("fixture") if isinstance(data.get("fixture"), dict) else data
            except RuntimeError as exc:
                raise QxcError("PREDICTION_RESULT_FETCH_FAILED", detail=str(exc)) from exc
        else:
            date_str = ""
            if item["kickoff_text"] and len(item["kickoff_text"]) >= 10 and item["kickoff_text"][:4].isdigit():
                date_str = item["kickoff_text"][:10]
            elif item["kickoff_ts"]:
                date_str = datetime.fromtimestamp(item["kickoff_ts"], tz=_CN_TZ).strftime("%Y-%m-%d")
            else:
                date_str = datetime.fromtimestamp(item["created_at"], tz=_CN_TZ).strftime("%Y-%m-%d")
            try:
                raw = await mcp_client.call_tool("list_fixtures", {"date": date_str, "limit": 500})
                fixtures = mcp_client.unwrap(raw)
            except RuntimeError as exc:
                raise QxcError("PREDICTION_RESULT_FETCH_FAILED", detail=str(exc)) from exc
            if isinstance(fixtures, list):
                h = _clean_team_name(item["home_team"])
                a = _clean_team_name(item["away_team"])
                code_clean = re.sub(r"\s+", "", item["match_code"])
                for f in fixtures:
                    if not isinstance(f, dict):
                        continue
                    fc = re.sub(r"\s+", "", str(f.get("cn_lottery_code") or f.get("cn_lottery_code_beidan") or ""))
                    fh = _clean_team_name(f.get("home_zh") or f.get("home_team_name"))
                    fa = _clean_team_name(f.get("away_zh") or f.get("away_team_name"))
                    teams_match = bool(h and a and fh and fa) and (
                        (h in fh and a in fa) or (fh in h and fa in a)
                    )
                    if (code_clean and fc == code_clean) or teams_match:
                        fix_dict = f
                        break

    if not isinstance(fix_dict, dict):
        raise QxcError(
            "PREDICTION_RESULT_NOT_FOUND",
            home_team=item["home_team"],
            away_team=item["away_team"],
            detail="数据源未找到对应场次",
        )

    parsed = _scores_from_fixture_dict(fix_dict)
    if parsed is None:
        status_txt = str(fix_dict.get("status_short") or fix_dict.get("status") or "未完赛")
        raise QxcError(
            "PREDICTION_MATCH_NOT_FINAL",
            home_team=item["home_team"],
            away_team=item["away_team"],
            status=status_txt,
        )

    ft_h, ft_a, ht_h, ht_a = parsed
    fid = str(fix_dict.get("fixture_id") or item["fixture_id"] or "")
    if fid and not item["fixture_id"]:
        with db() as conn:
            conn.execute("UPDATE wb_predictions SET fixture_id = ? WHERE id = ?", (fid, int(prediction_id)))
    return _apply_settlement(
        prediction_id,
        ft_home=ft_h,
        ft_away=ft_a,
        ht_home=ht_h,
        ht_away=ht_a,
        result_source="cloud_api",
    )


async def settle_via_ai_web_search(prediction_id: int) -> dict[str, Any]:
    """用户显式点击「AI 联网复盘」：0 点数调用免费 web_search + 模型核对赛果并生成归因。"""
    item = get_prediction(prediction_id)
    date_hint = ""
    if item["kickoff_text"] and len(item["kickoff_text"]) >= 10 and item["kickoff_text"][:4].isdigit():
        date_hint = item["kickoff_text"][:10]
    elif item["kickoff_ts"]:
        date_hint = datetime.fromtimestamp(item["kickoff_ts"], tz=_CN_TZ).strftime("%Y-%m-%d")
    query = f"{item['home_team']} vs {item['away_team']} {date_hint} 比分 赛果".strip()

    try:
        with mcp_client.call_context(session_id=item["session_id"], caller="prediction_web_review"):
            raw = await mcp_client.call_tool("web_search", {"query": query, "max_results": 8})
        search_data = mcp_client.unwrap(raw)
    except RuntimeError as exc:
        raise QxcError("PREDICTION_WEB_REVIEW_FAILED", detail=str(exc)) from exc

    snippets_text = json.dumps(search_data, ensure_ascii=False)[:10000]
    if not search_data or snippets_text in ("[]", "{}"):
        raise QxcError(
            "PREDICTION_RESULT_NOT_FOUND",
            home_team=item["home_team"],
            away_team=item["away_team"],
            detail="联网搜索未返回可用赛果摘要",
        )

    try:
        llm_cfg = resolve_config()
    except QxcError as exc:
        raise QxcError("PREDICTION_WEB_REVIEW_FAILED", detail=f"需要配置模型网关才能解析联网搜索结果：{exc.msg}") from exc

    user_prompt = (
        f"目标比赛：{item['match_code']} {item['league']} {item['home_team']}（主） vs {item['away_team']}（客）\n"
        f"开球时间参考：{item['kickoff_text'] or '未知'}\n"
        f"赛前预测摘要：{json.dumps(item['prediction'], ensure_ascii=False)}\n\n"
        f"联网搜索结果如下：\n{snippets_text}"
    )
    reply = await DirectLLM(llm_cfg).complete(
        [
            {"role": "system", "content": _WEB_RESULT_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        max_tokens=600,
        web_search=False,
    )
    parsed = _parse_json_object_from_text(reply)
    if not parsed or not parsed.get("found") or not parsed.get("is_final"):
        reason = str((parsed or {}).get("reason") or "搜索结果暂未确认该场已完场或比分存在歧义")
        raise QxcError(
            "PREDICTION_RESULT_NOT_FOUND",
            home_team=item["home_team"],
            away_team=item["away_team"],
            detail=reason,
        )

    ft_pair = parse_score_pair(parsed.get("ft_score"))
    if ft_pair is None:
        raise QxcError(
            "PREDICTION_RESULT_NOT_FOUND",
            home_team=item["home_team"],
            away_team=item["away_team"],
            detail=f"联网解析出的全场比分格式无效：{parsed.get('ft_score')}",
        )
    ht_pair = parse_score_pair(parsed.get("ht_score")) if parsed.get("ht_score") else None
    note = str(parsed.get("summary") or "").strip()

    return _apply_settlement(
        prediction_id,
        ft_home=ft_pair[0],
        ft_away=ft_pair[1],
        ht_home=ht_pair[0] if ht_pair else None,
        ht_away=ht_pair[1] if ht_pair else None,
        result_source="ai_web_search",
        review_note=note,
    )
