"""
球小策 Studio 内置数据源插件：球小策云端（qxc_cloud，开放平台，按账号点数计费）。

所属：engine-assets/plugins/builtin-qxc-cloud/mcp/server.py（随发行版分发的内置插件）。
职责：按 qxc.datasource.v1 标准接口，把球小策开放平台 API（www.qiuxiaoce.com/wp-json/abv2-creator/v1）
归一化成 13 个数据工具（含单场标准数据包 get_match_pack），供 football-data 门面路由调用。

要点：
- 传输 stdio：由门面以子进程方式拉起；stdout 只跑 JSON-RPC，日志一律 stderr；
- 鉴权：`X-API-Key`（账号数据密钥，由工作台「系统设置 → 数据源与账号」登录后自动领取，落 B 类凭据文件）；
  本插件不单独存密钥，只读同一份运行期凭据（QXC_CLOUD_API_KEY）；
- 计费：按接口点数扣减账号点数（本插件不额外计费，口径以服务端为准）；
- 实体 ID 一律带源前缀字符串（qxc:12345），名称只用于检索与展示；
- 未配置密钥时如实返回 `CLOUD_KEY_MISSING`，**绝不回退演示数据**（静默回退会让用户以为在看当前赛季）。

字段口径：接口未返回的字段如实置 None，不编造；被源侧截断时如实说明。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastmcp import FastMCP

SOURCE = "qxc_cloud"
PREFIX = "qxc:"
SPEC_VERSION = "qxc.datasource.v1"

DEFAULT_BASE = "https://www.qiuxiaoce.com/wp-json/abv2-creator/v1"
_TIMEOUT = 60
_UA = "qxc-workbench/1.0"

mcp = FastMCP("qxc-datasource-qxc-cloud")

REQUIRED_TOOLS = [
    "ds_capabilities", "search_teams", "get_team", "search_leagues", "list_fixtures",
    "get_fixture", "get_team_recent_fixtures", "get_h2h",
]
OPTIONAL_TOOLS = ["get_team_injuries", "get_team_squad", "get_fixture_odds",
                  "get_odds_movements", "get_match_pack"]
UNSUPPORTED_TOOLS = ["get_standings"]

# 稳定错误码（调用方据此分支）
E_NOT_FOUND = "ENTITY_NOT_FOUND"
E_INVALID_ARGUMENT = "INVALID_ARGUMENT"
E_INVALID_DATE = "INVALID_DATE"
E_KEY_MISSING = "CLOUD_KEY_MISSING"
E_KEY_INVALID = "CLOUD_KEY_INVALID"
E_QUOTA = "CLOUD_QUOTA_EXCEEDED"
E_RATE = "CLOUD_RATE_LIMITED"
E_UNREACHABLE = "CLOUD_UNREACHABLE"
E_REJECTED = "CLOUD_REJECTED"
E_PACK_MISSING = "MATCH_PACK_MISSING"

_VOCAB = (("盘口线", "大小球线"), ("盘口", "大小球线"), ("赔率", "指数"),
          ("庄家", "机构"), ("水位", "指数值"))
_MISSING_POLICY = "数据缺失时如实说明「暂无」，禁止凭训练知识补全。"


# --- 契约助手（与 plugin-sdk/python/qxc_plugin_sdk/envelope.py 等价，插件自包含） -----------
def _sanitize(text: Any) -> str:
    """措辞合规替换（只改面向人的文案，不改字段名）。"""
    out = str(text if text is not None else "")
    for bad, good in _VOCAB:
        out = out.replace(bad, good)
    return out


def _note(what: str, missing: str, alternative: str, extra: str = "") -> str:
    """组装三段式 ai_note（给什么 / 何时会缺 / 缺了改用）。"""
    lines = [f"给什么：{_sanitize(what)}", f"何时会缺：{_sanitize(missing)}",
             f"缺了改用：{_sanitize(alternative)}"]
    if extra:
        lines.append(f"本次：{_sanitize(extra)}")
    lines.append(_MISSING_POLICY)
    return "\n".join(lines)


def _cov(status: str, reason: str = "") -> dict:
    """coverage 段：只允许 full|partial|empty；非 full 必须给真实原因。"""
    if status not in ("full", "partial", "empty"):
        status = "full"
    if status == "full":
        return {"status": "full", "reason": ""}
    return {"status": status,
            "reason": _sanitize(reason) or "数据源未标注缺失原因，按缺失处理"}


def _ok(data: Any, what: str, missing: str, alternative: str,
        status: str = "full", reason: str = "", extra: str = "") -> dict:
    """成功外壳：数据 + 来源 + 覆盖度 + 三段式说明。"""
    return {"data": data, "source": SOURCE, "coverage": _cov(status, reason),
            "ai_note": _note(what, missing, alternative, extra)}


def _fail(error_type: str, fix: str, what: str, missing: str,
          alternative: str, extra: str = "") -> dict:
    """失败外壳：data 固定为 null + 稳定错误码 + 可直接执行的处置。"""
    return {"data": None, "source": SOURCE,
            "error": {"type": error_type, "fix": _sanitize(fix)},
            "ai_note": _note(what, missing, alternative, extra)}


def _judge(rows: Any, empty_reason: str, limit: Optional[int] = None,
           cap: Optional[int] = None) -> tuple[str, str, str]:
    """列表型覆盖度：空 → empty（带真实原因）；达到单次上限 → partial。"""
    items = list(rows or [])
    if not items:
        return "empty", empty_reason, "0 条"
    if limit is not None and cap is not None and len(items) >= min(limit, cap):
        hit = min(limit, cap)
        return ("partial", f"本次结果达到单次上限 {hit} 条，可能还有更多数据未返回（cap={hit}）",
                f"返回 {hit} 条（已达上限）")
    return "full", "", f"返回 {len(items)} 条"


# --- 实体 ID ---------------------------------------------------------------------
class _BadId(Exception):
    """ID 前缀不合法（内部异常，转成失败外壳）。"""


def _strip(entity_id: Any, kind: str = "实体") -> str:
    """把带前缀的实体 ID 还原成开放平台的裸 ID（只接受 qxc: 前缀）。"""
    raw = str(entity_id or "").strip()
    if not raw:
        raise _BadId(f"{kind} ID 不能为空")
    if ":" not in raw:
        raise _BadId(f"{kind} ID 必须是带前缀的字符串（如 {PREFIX}12345），收到的是裸 ID {raw}")
    prefix, _, rest = raw.partition(":")
    if prefix.strip().lower() != "qxc":
        raise _BadId(f"{kind} ID 的前缀应为 {PREFIX}，实际是 {prefix}:")
    rest = rest.strip()
    if not rest:
        raise _BadId(f"{kind} ID 缺少数值部分")
    return rest


def _pub(short_id: Any) -> Optional[str]:
    """裸 ID → 对外带前缀 ID（空值保持 None）。"""
    if short_id is None or str(short_id).strip() == "":
        return None
    text = str(short_id).strip()
    return text if text.startswith(PREFIX) else f"{PREFIX}{text}"


# --- 凭据（只读 B 类凭据文件，不写不缓存） -------------------------------------------
def _credential_file() -> str:
    """运行期凭据文件路径：`<QXC_DATA_DIR>/config/credentials.env`。"""
    root = (os.environ.get("QXC_DATA_DIR") or "").strip()
    if root:
        return os.path.join(root, "config", "credentials.env")
    return ""


def _read_credential(key: str) -> str:
    """从进程环境或凭据文件读取一个键（值不回显、不落日志）。"""
    value = (os.environ.get(key) or "").strip()
    if value:
        return value
    path = _credential_file()
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8") as stream:
            for line in stream:
                raw = line.strip()
                if raw.startswith("export "):
                    raw = raw[7:].lstrip()
                if not raw or raw.startswith("#") or "=" not in raw:
                    continue
                name, val = raw.split("=", 1)
                if name.strip() != key:
                    continue
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
                    quote, val = val[0], val[1:-1]
                    if quote == "'":
                        val = val.replace("\\'", "'").replace("\\\\", "\\")
                return val
    except OSError:
        return ""
    return ""


def _credentials() -> tuple[str, str]:
    """开放平台基址与账号数据密钥（密钥来自工作台登录后领取的运行期凭据）。"""
    return (_read_credential("QXC_CLOUD_API_BASE") or DEFAULT_BASE,
            _read_credential("QXC_CLOUD_API_KEY"))


class CloudError(RuntimeError):
    """云端错误（缺密钥 / 球小策开放平台拒绝 / 网络异常 / 实体不存在），带稳定错误码与处置。"""

    def __init__(self, message: str, code: str = E_UNREACHABLE, fix: str = "") -> None:
        """记录中文结论、稳定错误码与处置建议。"""
        super().__init__(message)
        self.code = code
        self.fix = fix or ("到「系统设置 → 系统自检」查看开放平台连通性，"
                           "或到「系统设置 → 数据源与账号」改用其他数据源继续研究")


def _get(path: str, **query: Any) -> Any:
    """GET 开放平台接口，返回解析后的 JSON（失败抛 CloudError）。"""
    base, key = _credentials()
    if not key:
        raise CloudError(
            "未配置账号数据密钥——请先在「系统设置 → 数据源与账号」登录（登录后自动领取）",
            code=E_KEY_MISSING,
            fix="到「系统设置 → 数据源与账号」登录（登录后自动领取数据密钥）或刷新密钥；"
                "暂不用云端时到「系统设置 → 数据源与账号」改用其他数据源（不会自动回退演示数据）",
        )
    url = f"{base.rstrip('/')}/{path.lstrip('/')}"
    if query:
        url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
    req = urllib.request.Request(url, headers={
        "X-API-Key": key, "Accept": "application/json", "User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:  # noqa: S310 固定球小策开放平台域名
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise CloudError("数据密钥无效或已重置——请在「系统设置 → 数据源与账号」刷新密钥",
                             code=E_KEY_INVALID,
                             fix="到「系统设置 → 数据源与账号」刷新数据密钥（或重新登录领取）后重试") from exc
        if exc.code == 402:
            raise CloudError("账号点数不足——请前往「系统设置 → 数据源与账号」充值后重试", code=E_QUOTA,
                             fix="到「系统设置 → 数据源与账号」充值点数，或改用其他数据源继续研究") from exc
        if exc.code == 429:
            raise CloudError("请求过于频繁（限流 30 次/分）", code=E_RATE,
                             fix="降低调用频率（限流 30 次/分），间隔 60 秒后重试；"
                                 "批量取数改用 get_match_pack 一次取齐") from exc
        if exc.code in (400, 422):
            detail = ""
            try:
                raw_body = exc.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw_body) if raw_body.startswith("{") else None
                if isinstance(parsed, dict):
                    detail = str(parsed.get("message") or parsed.get("error") or parsed.get("detail") or "").strip()
                elif raw_body:
                    detail = raw_body
            except Exception:  # noqa: BLE001
                detail = ""
            detail = " ".join(detail.split())[:200] or f"HTTP {exc.code}"
            raise CloudError(
                f"球小策开放平台拒绝请求（HTTP {exc.code}）：{detail}",
                code=E_REJECTED,
                fix="请按开放平台返回的提示修正查询参数（如 limit 1-50、日期 YYYY-MM-DD、带前缀数字 ID）后重试",
            ) from exc
        raise CloudError(f"球小策开放平台返回 HTTP {exc.code}", code=E_UNREACHABLE,
                         fix="到「系统设置 → 系统自检」查看开放平台连通性，或改用其他数据源") from exc
    except Exception as exc:  # noqa: BLE001
        raise CloudError(f"连接开放平台失败：{type(exc).__name__}", code=E_UNREACHABLE,
                         fix="检查本机网络/代理后重试；无法连通时改用其他数据源继续研究") from exc
    if isinstance(data, dict) and data.get("success") is False:
        raise CloudError(str(data.get("message") or data.get("error") or "接口返回失败"),
                         code=E_REJECTED,
                         fix="按返回的中文原因调整查询条件后重试；持续被拒时到「系统设置 → 系统自检」"
                             "查看开放平台状态")
    return data


def _data(payload: Any) -> Any:
    """取统一包裹里的 data（无则原样返回）。"""
    if isinstance(payload, dict) and "data" in payload:
        return payload["data"]
    return payload


def _not_found(message: str) -> CloudError:
    """实体不存在（开放平台没有该 id）。"""
    return CloudError(message, code=E_NOT_FOUND,
                      fix="用 search_teams / search_leagues 检索带前缀 ID 后重试；"
                          "ID 来自数据源，不要用名称当 id")


def _cloud_guard(what: str, missing: str, alternative: str, fn, judge=None) -> dict:
    """云端调用统一包装：CloudError → 失败外壳；成功时按 judge 计算覆盖度。"""
    try:
        data = fn()
    except CloudError as exc:
        return _fail(exc.code, exc.fix, what, missing, alternative, extra=f"云端返回：{exc}")
    status, reason, extra = judge(data) if judge else ("full", "", "")
    return _ok(data, what, missing, alternative, status=status, reason=reason, extra=extra)


# --- 底层工具映射（字段对齐本源口径；接口没给的置 None，不编造） ----------------------
def _search_teams(keyword: str, limit: int) -> list[dict[str, Any]]:
    """球队关键词检索。"""
    payload = _get("teams", q=keyword)
    rows = payload.get("data") or payload.get("teams") or []
    out = []
    for row in rows:
        out.append({
            "team_id": _pub(row.get("team_id") or row.get("id")),
            "name": row.get("name_en") or row.get("name"),
            "name_zh": row.get("name_zh_primary") or row.get("name_zh"),
            "country": row.get("country"),
            "national": row.get("national"),
            "xg": None, "xga": None,
            "match_type": row.get("match_type"),
            "aliases": row.get("aliases"),
        })
    return out[: min(limit, 50)]


def _get_team(team_id: str) -> dict[str, Any]:
    """球队详情；id 不存在抛 CloudError(ENTITY_NOT_FOUND)。"""
    payload = _data(_get(f"teams/{team_id}"))
    if not isinstance(payload, dict):
        raise _not_found(f"team_id {PREFIX}{team_id} 不存在")
    return {
        "team_id": _pub(payload.get("team_id", team_id)),
        "name": payload.get("name_en") or payload.get("name"),
        "name_zh": payload.get("name_zh"),
        "code": payload.get("code"),
        "country": payload.get("country"),
        "founded": payload.get("founded"),
        "national": payload.get("national"),
        "venue_name": payload.get("venue_name"),
        "venue_city": payload.get("venue_city"),
        "venue_capacity": payload.get("venue_capacity"),
        "logo": payload.get("logo_url"),
        "xg": None, "xga": None,
    }


def _search_leagues(keyword: str, limit: int) -> list[dict[str, Any]]:
    """联赛关键词检索。"""
    payload = _get("leagues", q=keyword)
    rows = payload.get("data") or payload.get("leagues") or []
    return [{
        "league_id": _pub(row.get("league_id") or row.get("id")),
        "name": row.get("name_en") or row.get("name"),
        "name_zh": row.get("name_zh"),
        "type": row.get("type"),
        "country": row.get("country"),
        "season": None,
    } for row in rows][: min(limit, 50)]


def _fixture_summary(row: dict[str, Any]) -> dict[str, Any]:
    """开放平台赛程行 → 约定字段（未开赛比分是 null；被截断的行由调用方单独处理）。"""
    status_short = row.get("status")
    return {
        "fixture_id": _pub(row.get("fixture_id")),
        "date": row.get("date"),
        "kickoff_ts": row.get("date"),
        "status": _spec_status(status_short),
        "status_short": status_short,
        "status_long": row.get("status_zh"),
        "league_id": _pub(row.get("league_id")),
        "league_name": row.get("league_name"),
        "league_zh": row.get("league_name"),
        "season": row.get("season"),
        "round": row.get("round"),
        "home_team_id": _pub(row.get("home_team_id")),
        "home_team_name": row.get("home_team_en"),
        "home_zh": row.get("home_team_name"),
        "away_team_id": _pub(row.get("away_team_id")),
        "away_team_name": row.get("away_team_en"),
        "away_zh": row.get("away_team_name"),
        "home_goals": row.get("home_goals"),
        "away_goals": row.get("away_goals"),
        "score_text": (f"{row.get('home_goals')}-{row.get('away_goals')}"
                       if row.get("home_goals") is not None and row.get("away_goals") is not None
                       else None),
        "halftime_home": row.get("ht_home"),
        "halftime_away": row.get("ht_away"),
        "venue_name": None,
        "cn_lottery_code": row.get("lottery_code"),
        "lottery_type": None,
    }


_SPEC_STATUS = {"FT": "finished", "AET": "finished", "PEN": "finished",
                "NS": "scheduled", "TBD": "scheduled",
                "PST": "postponed", "CANC": "cancelled"}


def _spec_status(short: Any) -> str:
    """开放平台状态 → 契约状态（scheduled/live/finished/postponed/cancelled）。"""
    text = str(short or "").strip().upper()
    if not text:
        return "scheduled"
    return _SPEC_STATUS.get(text, "live")


def _list_fixtures(date: Optional[str], league_id: Optional[str],
                   limit: int) -> tuple[list[dict[str, Any]], Optional[int]]:
    """按日期查赛程，单页严格遵守开放平台 limit<=50，超出时按 next_cursor 自动翻页。"""
    want = max(1, min(int(limit), 200))
    page_cap = 50
    max_pages = 4
    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_cursors: set[str] = set()
    cursor: Optional[str] = None
    total: Optional[int] = None

    for _ in range(max_pages):
        remaining = want - len(collected)
        if remaining <= 0:
            break
        page_limit = min(remaining, page_cap)
        query: dict[str, Any] = {"date": date, "league": league_id, "limit": page_limit}
        if cursor:
            query["cursor"] = cursor
        payload = _get("fixtures", **query)
        rows = payload.get("data") or []
        if total is None:
            raw_total = payload.get("total")
            if raw_total is None and isinstance(payload.get("pagination"), dict):
                raw_total = payload["pagination"].get("total")
            if isinstance(raw_total, int):
                total = raw_total
        for row in rows:
            item = _fixture_summary(row)
            fid = str(item.get("fixture_id") or "")
            if fid and fid in seen_ids:
                continue
            if fid:
                seen_ids.add(fid)
            collected.append(item)
            if len(collected) >= want:
                break
        if not rows or len(collected) >= want:
            break
        raw_next = payload.get("next_cursor")
        if not raw_next and isinstance(payload.get("pagination"), dict):
            raw_next = payload["pagination"].get("next_cursor")
        next_cursor = str(raw_next or "").strip()
        if not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    return collected[:want], total


def _get_fixture(fixture_id: str) -> dict[str, Any]:
    """单场详情；id 不存在抛 CloudError(ENTITY_NOT_FOUND)。"""
    payload = _data(_get(f"fixtures/{fixture_id}"))
    if not isinstance(payload, dict) or not payload.get("fixture_id"):
        raise _not_found(f"fixture_id {PREFIX}{fixture_id} 不存在")
    goals = payload.get("goals") or {}

    def part(name: str, side: str) -> Optional[int]:
        """取比分子块里的某一侧（缺失返回 None，不填 0）。"""
        block = goals.get(name) or {}
        return block.get(side)

    return {
        "fixture_id": _pub(payload.get("fixture_id")),
        "date": payload.get("date"),
        "kickoff_ts": payload.get("date"),
        "status": _spec_status(payload.get("status")),
        "status_short": payload.get("status"),
        "status_long": payload.get("status_zh"),
        "status_elapsed": None,
        "league_id": _pub(payload.get("league_id")),
        "league_name": payload.get("league_name"),
        "league_zh": payload.get("league_name"),
        "season": payload.get("season"),
        "round": payload.get("round"),
        "referee": payload.get("referee"),
        "home_team_id": _pub(payload.get("home_team_id")),
        "home_team_name": payload.get("home_team"),
        "home_zh": payload.get("home_team"),
        "away_team_id": _pub(payload.get("away_team_id")),
        "away_team_name": payload.get("away_team"),
        "away_zh": payload.get("away_team"),
        "home_goals": part("fulltime", "home"),
        "away_goals": part("fulltime", "away"),
        "fulltime_home": part("fulltime", "home"),
        "fulltime_away": part("fulltime", "away"),
        "halftime_home": part("halftime", "home"),
        "halftime_away": part("halftime", "away"),
        "extratime_home": part("extratime", "home"),
        "extratime_away": part("extratime", "away"),
        "penalty_home": part("penalty", "home"),
        "penalty_away": part("penalty", "away"),
        "venue_name": payload.get("venue_name"),
        "weather_json": None,
        "cn_lottery_code": None,
        "lottery_type": None,
    }


def _recent_fixtures(team_id: str, limit: int) -> list[dict[str, Any]]:
    """球队近 N 场（形态对齐本源：双方 ID / 比分分段）。"""
    payload = _get(f"teams/{team_id}/form", last=min(limit, 20))
    team = payload.get("team") or {}
    tname = team.get("name_en") or team.get("name")
    tzh = team.get("name_zh")
    matches = (payload.get("data") or {}).get("matches") or []
    out: list[dict[str, Any]] = []
    for row in matches:
        is_home = bool(row.get("is_home"))
        opp = row.get("opponent")
        gf, ga = row.get("goals_for"), row.get("goals_against")
        out.append({
            "fixture_id": _pub(row.get("fixture_id")),
            "date": row.get("date"),
            "kickoff_ts": row.get("date"),
            "status": "finished",
            "status_short": "FT",
            "league_id": None,
            "league_name": row.get("league_name"),
            "league_zh": row.get("league_name"),
            "home_team_id": _pub(team_id) if is_home else None,
            "home_team_name": tname if is_home else opp,
            "home_zh": tzh if is_home else opp,
            "away_team_id": None if is_home else _pub(team_id),
            "away_team_name": opp if is_home else tname,
            "away_zh": opp if is_home else tzh,
            "home_goals": gf if is_home else ga,
            "away_goals": ga if is_home else gf,
        })
    return out


def _h2h(team_a: str, team_b: str, limit: int) -> dict[str, Any]:
    """两队交锋汇总（开放平台只给汇总 + 逐场）。"""
    payload = _get("h2h", home_id=team_a, away_id=team_b)
    home = payload.get("home") or {}
    away = payload.get("away") or {}
    body = payload.get("data") or {}
    summary = body.get("summary") or {}
    matches = body.get("matches") or []
    fixtures = []
    for row in matches[: max(1, min(limit, 50))]:
        fixtures.append({
            "fixture_id": _pub(row.get("fixture_id")),
            "date": row.get("date"),
            "kickoff_ts": row.get("date"),
            "status": "finished",
            "status_short": "FT",
            "league_id": _pub(row.get("league_id")),
            "league_name": row.get("league_name"),
            "league_zh": row.get("league_name"),
            "home_team_id": _pub(row.get("home_team_id")),
            "home_team_name": row.get("home_team"),
            "away_team_id": _pub(row.get("away_team_id")),
            "away_team_name": row.get("away_team"),
            "home_goals": row.get("home_goals"),
            "away_goals": row.get("away_goals"),
        })
    return {
        "team_a": {"team_id": _pub(home.get("team_id") or team_a),
                   "name": home.get("name_en") or home.get("name"),
                   "name_zh": home.get("name_zh")},
        "team_b": {"team_id": _pub(away.get("team_id") or team_b),
                   "name": away.get("name_en") or away.get("name"),
                   "name_zh": away.get("name_zh")},
        "summary": {
            "played": summary.get("games"),
            "team_a_wins": summary.get("home_wins"),
            "draws": summary.get("draws"),
            "team_b_wins": summary.get("away_wins"),
            "goals_a": summary.get("goals_home"),
            "goals_b": summary.get("goals_away"),
            "avg_goals": summary.get("avg_goals"),
            "btts_count": summary.get("btts_count"),
            "over25_count": summary.get("over25_count"),
            "under25_count": summary.get("under25_count"),
        },
        "fixtures": fixtures,
    }


def _injuries(team_id: str, limit: int) -> dict[str, Any]:
    """球队伤停快照。"""
    payload = _get(f"teams/{team_id}/injuries")
    body = payload.get("data") or {}
    rows = body.get("injuries") or []
    injuries = [{"player_name": r.get("player_name"), "injury_type_id": None,
                 "injury_type": r.get("injury_type"), "expected_return": r.get("expected_return"),
                 "is_doubtful": r.get("is_doubtful")} for r in rows]
    return {"team_id": _pub(team_id), "matched": True, "sync_date": body.get("sync_date"),
            "count": len(injuries), "injuries": injuries[: min(limit, 100)],
            "source": "球小策开放平台"}


def _squad(team_id: str, limit: int) -> dict[str, Any]:
    """球队名单；data=null 表示该队暂无阵容数据（不是 0 名球员）。"""
    payload = _get(f"teams/{team_id}/squad")
    if not isinstance(payload, dict) or payload.get("data") is None:
        return {"team_id": _pub(team_id), "found": False, "count": 0, "players": [],
                "note": _note_of(payload) or "该球队暂无阵容数据（缺失，不等于名单为空）",
                "source": "球小策开放平台"}
    rows = _data(payload) or []
    players = [{"id": p.get("id") or p.get("player_id"), "name": p.get("name"),
                "age": p.get("age"), "number": p.get("number"),
                "position": p.get("position")}
               for p in rows if isinstance(p, dict)]
    return {"team_id": _pub(team_id), "found": True, "count": len(players),
            "players": players[: min(limit, 200)], "source": "球小策开放平台",
            "note": _note_of(payload)}


def _note_of(payload: Any) -> str:
    """取开放平台响应里的说明字段（缺失原因），无则空串。"""
    if isinstance(payload, dict):
        for key in ("note", "message", "note_zh"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


_MARKET_TO_GROUP = {"1x2": "result", "ah": "spread", "ou": "totals"}


def _fixture_odds(fixture_id: str, market: Optional[str], limit: int) -> dict[str, Any]:
    """单场市场参考值快照。"""
    group = _MARKET_TO_GROUP.get((market or "").lower()) if market else None
    payload = _get(f"fixtures/{fixture_id}/quotes", group=group)
    quotes = payload.get("quotes") or {}
    items = quotes.get("items") or []
    bookmaker = quotes.get("bookmaker")
    odds = [{"bookmaker_name": bookmaker, "market": it.get("group"),
             "selection": it.get("option"), "odd_value": it.get("value"),
             "provider_update_ts": it.get("updated"), "last_update": it.get("updated")}
            for it in items]
    return {"fixture_id": _pub(fixture_id), "market": market or "全部", "count": len(odds),
            "odds": odds[: min(limit, 300)],
            "last_update": (odds[0]["last_update"] if odds else None),
            "official": payload.get("official"), "source": "球小策开放平台"}


def _odds_movements(fixture_id: str, market_type: Optional[str], limit: int) -> dict[str, Any]:
    """市场参考值时间序列（OPEN/CLOSE 标初值/临场终值，非变动事件日志）。"""
    group = _MARKET_TO_GROUP.get((market_type or "").lower()) if market_type else None
    payload = _get(f"fixtures/{fixture_id}/quotes/history", group=group)
    rows = _data(payload) or []
    moves = [{"market_type": r.get("group"),
              "event_type": "OPEN" if r.get("is_open") else ("CLOSE" if r.get("is_close") else None),
              "old_val": None, "new_val": r.get("value"), "velocity": None,
              "change_time": r.get("at"),
              "description": f"{r.get('label') or ''} {r.get('option') or ''}".strip() or None}
             for r in rows]
    return {"fixture_id": _pub(fixture_id), "market_type": market_type or "全部",
            "count": len(moves), "movements": moves[: min(limit, 300)],
            "note": "开放平台口径为市场参考值时间序列（非变动事件日志）", "source": "球小策开放平台"}


# 标准数据包字段集合（与门面 mcp-football/matchpack.py 同一份口径；插件自包含，故此处重复声明）
PACK_SPEC = "qxc.matchpack.v1"
PACK_FIELDS = (
    "title", "fixture_id", "league_id", "season_year", "kickoff", "venue_name", "round",
    "home_team_id", "away_team_id", "home_name", "away_name", "league_name",
    "lottery_id", "data_source_type", "source_meta",
    "home_xg", "home_xga", "away_xg", "away_xga",
    "home_xg_per_game", "home_xga_per_game", "away_xg_per_game", "away_xga_per_game",
    "home_xg_matches_played", "away_xg_matches_played",
    "season_fallback_warning", "xg_status",
    "home_form", "away_form", "home_form_weighted", "away_form_weighted",
    "h2h", "h2h_multi", "h2h_ext", "h2h_ext_note", "h2h_lastn", "h2h_lastn_list",
    "h2h_lastn_list_norm", "h2h_lastn_ctx",
    "home_stats", "away_stats", "home_stats_all", "away_stats_all",
    "home_stats_detailed", "away_stats_detailed",
    "home_stats_detailed_all", "away_stats_detailed_all",
    "odds", "odds_opening_list", "weather",
    "home_coach", "away_coach", "home_injuries", "away_injuries",
    "home_future", "away_future", "home_standings", "away_standings", "referee",
    "home_team_squad", "away_team_squad", "home_lineup", "away_lineup",
    "home_injury_priority_checks", "away_injury_priority_checks", "injury_status_meta",
    "rest_analysis", "coach_analysis", "calculated_metrics",
    "odds_analysis", "market_insights", "ou_insights", "lottery_info",
    "postmatch",
)
_PACK_LIST_ID_FIELDS = {
    "home_form": ("fixture_id", "opponent_id", "league_id"),
    "away_form": ("fixture_id", "opponent_id", "league_id"),
    "h2h_lastn_list": ("fixture_id", "opponent_id", "league_id"),
    "h2h_lastn_list_norm": ("fixture_id", "opponent_id", "league_id"),
    "home_future": ("fixture_id", "opponent_id", "league_id"),
    "away_future": ("fixture_id", "opponent_id", "league_id"),
}


def _prefix_pack_ids(pack: dict) -> dict:
    """把包里的实体 ID 统一补成 qxc: 前缀（字段名不改，只改值）。

    顶层 fixture_id / league_id / home_team_id / away_team_id，以及近况、交锋、赛程前瞻、
    球队名单前瞻里的 fixture_id / opponent_id / league_id。
    """
    for key in ("fixture_id", "league_id", "home_team_id", "away_team_id"):
        if key in pack:
            pack[key] = _pub(pack[key])
    for key, sub_fields in _PACK_LIST_ID_FIELDS.items():
        rows = pack.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict):
                for sub in sub_fields:
                    if sub in row:
                        row[sub] = _pub(row[sub])
    for key in ("home_team_squad", "away_team_squad"):
        block = pack.get(key)
        if not isinstance(block, dict):
            continue
        for row in (block.get("future_fixtures") or []):
            if isinstance(row, dict):
                for sub in ("fixture_id", "opponent_id", "league_id"):
                    if sub in row:
                        row[sub] = _pub(row[sub])
    return pack


def _match_pack(fixture_id: str) -> dict[str, Any]:
    """单场标准数据包（qxc.matchpack.v1，单次 50 点）。

    只做三件事：取开放平台的 `pack`、把实体 ID 补前缀、补 `pack_meta`
    （`is_full_pack` 取接口 `meta.is_full_pack`）。字段结构不改写、不重命名，
    接口没给的字段保持原样（门面统一补齐为 null 并列进 missing）。
    """
    payload = _get(f"match-pack/{fixture_id}")
    if not isinstance(payload, dict) or not payload.get("pack"):
        raise CloudError("该场暂无标准数据包（可能尚未生成）", code=E_PACK_MISSING,
                         fix="改用 get_fixture + get_team_recent_fixtures + get_h2h 组合取数，"
                             "或等该场数据包生成后再调本工具")
    meta = payload.get("meta") or {}
    pack = dict(payload.get("pack") or {})
    if str(pack.get("league_name") or "").strip().upper() in ("", "N/A"):
        try:
            detail = _get_fixture(str(payload.get("fixture_id") or fixture_id))
            if detail.get("league_name"):
                pack["league_name"] = detail["league_name"]
        except CloudError:
            pass  # 补不到就保持原样，不编造联赛名
    pack["fixture_id"] = _pub(payload.get("fixture_id", fixture_id))
    _prefix_pack_ids(pack)
    missing = [key for key in PACK_FIELDS if pack.get(key) is None]
    pack["pack_meta"] = {
        "spec": PACK_SPEC,
        "source": SOURCE,
        "source_plugin": "builtin-qxc-cloud",
        "fixture_id": pack["fixture_id"],
        "built_at": str(meta.get("generated_at") or "").strip()
        or datetime.now(timezone(timedelta(hours=8))).replace(microsecond=0).isoformat(),
        "is_full_pack": bool(meta.get("is_full_pack")),
        "missing": missing,
        "notes": [f"开放平台单场数据包（meta.source={meta.get('source') or '未标注'}）；"
                  "原文结构与字段名未改写，仅补实体前缀与 pack_meta"],
    }
    return pack


# --- 必选工具 1：能力声明 -----------------------------------------------------------
@mcp.tool
def ds_capabilities() -> dict:
    """声明本数据源实现了哪些工具、覆盖范围、是否实时、是否计费。

    给什么：`data.tools`、`data.unsupported_tools`、`data.entity_prefix`（qxc）、`data.metered`（true，按点数计费）、
    `data.realtime`、`data.time_range`、`data.leagues`（空数组表示按接口实时检索）。
    何时会缺：未配置数据密钥时仍可调用本工具（不扣点数），但其余工具会返回 `CLOUD_KEY_MISSING`。
    缺了改用：先看 `data.metered`——计费源每次取数都扣账号点数；缺密钥就按提示登录领取。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    _, key = _credentials()
    return _ok(
        {
            "spec_version": SPEC_VERSION,
            "source_name": SOURCE,
            "entity_prefix": "qxc",
            "tools": REQUIRED_TOOLS + OPTIONAL_TOOLS,
            "unsupported_tools": UNSUPPORTED_TOOLS,
            "leagues": [],
            "time_range": {"from": None, "to": None},
            "realtime": True,
            "metered": True,
            "timezone": "Asia/Shanghai",
            "notes": "球小策开放平台：含当前赛季与单场全景包，按账号点数计费；"
                     "league/time_range 由接口按查询实时返回，故本声明留空。",
        },
        "能力声明 data.tools / data.entity_prefix / data.metered / data.realtime",
        "未配置密钥时本工具仍可用，其余工具返回 CLOUD_KEY_MISSING",
        "计费源：启用前确认账号点数；缺密钥到「系统设置 → 数据源与账号」登录领取",
        extra="已配置数据密钥" if key else "未配置数据密钥（其余工具会报 CLOUD_KEY_MISSING）",
    )


# --- 必选工具 2/3/4：球队与联赛 -----------------------------------------------------
@mcp.tool
def search_teams(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索球队，返回带前缀的 team_id（qxc:12345）供后续精确查询。

    给什么：`data[].team_id`、`data[].name`、`data[].name_zh`、`data[].country`、`data[].aliases`。
    何时会缺：关键词无命中时为空数组（coverage=empty）；keyword 传空串表示列出前 limit 支球队；
    开放平台按关键字匹配，生僻别名可能查不到；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：换英文名或更短关键词重试；仍为空就如实说明未收录，禁止编造 team_id。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    what = "球队候选 data[].team_id / name / name_zh / country"
    missing = "关键词无命中时为空数组；开放平台按关键字匹配，生僻别名可能查不到"
    alternative = "换英文名或更短关键词重试；仍为空就如实说明未收录，禁止编造 team_id"
    return _cloud_guard(what, missing, alternative,
                        lambda: _search_teams(keyword, eff),
                        judge=lambda data: _judge(
                            data, f"开放平台按关键词「{keyword}」没有匹配到球队（别名未收录或不在覆盖范围）",
                            limit=eff, cap=cap))


@mcp.tool
def get_team(team_id: str) -> dict:
    """按带前缀的 team_id（qxc:12345）取球队详情。

    给什么：`data` 的 team_id / name / name_zh / code / country / founded / venue_* / logo。
    何时会缺：id 不存在返回 `ENTITY_NOT_FOUND`；裸整数或别的源前缀返回 `INVALID_ARGUMENT`；
    部分联赛（如 J2 League、K League 2）不提供单场 xG，xg/xga 为空。
    缺了改用：先用 search_teams 拿到带前缀 ID；xG 缺失改用 get_team_recent_fixtures 与 get_h2h。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "球队详情 data（team_id / name / name_zh / country / founded / venue_*）"
    missing = "team_id 不存在返回 ENTITY_NOT_FOUND；部分联赛不提供单场 xG，xg/xga 为空"
    alternative = "先用 search_teams 拿 ID；xG 缺失改用 get_team_recent_fixtures 与 get_h2h"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)

    def judge(payload: dict) -> tuple[str, str, str]:
        """xG/xGA 为空时标 partial（开放平台部分联赛不提供单场 xG）。"""
        if isinstance(payload, dict) and not payload.get("xg") and not payload.get("xga"):
            return ("partial", "该队 xG/xGA 为空：开放平台部分联赛不提供单场 xG", "球队详情已返回")
        return "full", "", ""

    return _cloud_guard(what, missing, alternative, lambda: _get_team(short), judge=judge)


@mcp.tool
def search_leagues(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索联赛/赛事，返回带前缀的 league_id。

    给什么：`data[].league_id`、`data[].name`、`data[].name_zh`、`data[].type`、`data[].country`。
    何时会缺：关键词无命中时为空数组；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：换英文名或更短关键词重试；仍为空就如实说明未收录。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    what = "联赛候选 data[].league_id / name / name_zh / type / country"
    missing = "关键词无命中时为空数组；开放平台按关键字匹配"
    alternative = "换英文名或更短关键词重试；仍为空就如实说明未收录"
    return _cloud_guard(what, missing, alternative,
                        lambda: _search_leagues(keyword, eff),
                        judge=lambda data: _judge(
                            data, f"开放平台按关键词「{keyword}」没有匹配到联赛", limit=eff, cap=cap))


# --- 必选工具 5/6/7/8：赛程、单场、近况、交锋 ---------------------------------------
@mcp.tool
def list_fixtures(date: Optional[str] = None, league_id: Optional[str] = None,
                  from_date: Optional[str] = None, to_date: Optional[str] = None,
                  limit: int = 20) -> dict:
    """按日期查赛程（可按联赛过滤）。

    给什么：`data[]` 每场含 fixture_id、date、kickoff_ts、status / status_short、联赛与双方队 ID 与名称、比分。
    何时会缺：`date` 必须是 YYYY-MM-DD（否则 `INVALID_DATE`）；该日期没有比赛为空数组（正常空态）；
    结果被源侧截断时 coverage=partial 并在 ai_note 写清总数；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：改用 get_team_recent_fixtures / get_h2h 看历史；禁止凭训练知识列出"今天应该有的比赛"。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 200
    eff = max(1, min(int(limit or 20), cap))
    what = ("赛程 data[]（fixture_id / date / kickoff_ts / status / league_id / 双方 ID 与名称 / 比分）")
    missing = "该日期没有赛程时为空数组（正常空态）；源侧截断时标 partial；缺密钥返回 CLOUD_KEY_MISSING"
    alternative = "空结果改用 get_team_recent_fixtures / get_h2h"
    target = (date or "").strip() or (from_date or "").strip()
    if not target:
        # 云端不猜日期：没有 date 时直接告诉调用方要传什么（回退 for/from 区间在云端无意义）
        return _fail(E_INVALID_DATE,
                     "云端数据源必须传 date（YYYY-MM-DD）；要知道哪天有球请先按用户给的日期查，"
                     "或用 get_team_recent_fixtures / list_fixtures(date=...) 逐个日期确认",
                     what, "本次没有传 date，云端接口按日期查询，不能凭猜的日期假设当天有比赛",
                     alternative)
    try:
        if len(target) >= 10:
            datetime_guard = target[:10]
            __import__("time").strptime(datetime_guard, "%Y-%m-%d")
    except ValueError:
        return _fail(E_INVALID_DATE, "按 YYYY-MM-DD 传 date（北京时间，例如 2025-05-20）",
                     what, f"date 参数「{target}」不是 YYYY-MM-DD 格式，查询未执行", alternative)
    try:
        league_short = _strip(league_id, "联赛") if (league_id or "").strip() else None
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"league_id 需为带前缀的字符串，如 {PREFIX}39；{exc}",
                     what, "参数不合法", "先用 search_leagues 取回带前缀联赛 ID 再重试")

    holder: dict = {"total": None}

    def fetch() -> list[dict[str, Any]]:
        """取赛程并把源侧总数记到 holder（覆盖度判定要用）。"""
        rows, total = _list_fixtures(target[:10], league_short, eff)
        holder["total"] = total
        return rows

    def judge(rows: list) -> tuple[str, str, str]:
        """截断 → partial；空 → empty。"""
        items = list(rows or [])
        total = holder.get("total")
        if isinstance(total, int) and total > len(items):
            return ("partial",
                    f"源侧该查询共 {total} 场，本次只返回 {len(items)} 场（已达单次上限）",
                    f"返回 {len(items)} 场（已截断）")
        if not items:
            return "empty", f"{target} 在开放平台没有赛程记录（当天可能没有比赛）", "0 场"
        return "full", "", f"返回 {len(items)} 场"

    return _cloud_guard(what, missing, alternative, fetch, judge=judge)


@mcp.tool
def get_fixture(fixture_id: str) -> dict:
    """按带前缀的 fixture_id（qxc:12345）取单场详情。

    给什么：`data` 的 status / status_short、比分（home_goals / away_goals / fulltime_*）、
    半场与加时点球分段、场馆、裁判。
    何时会缺：id 不存在返回 `ENTITY_NOT_FOUND`；天气快照与竞彩编号本源不提供（恒为空）；
    缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：用 list_fixtures(date) 或 get_team_recent_fixtures 取真实 fixture_id；
    要一次取齐赛前全景改用 get_match_pack（50 点/次）。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("单场详情 data（status / status_short / 比分 / fulltime_* / halftime_* / "
            "extratime_* / penalty_* / venue_name / referee）")
    missing = "fixture_id 不存在返回 ENTITY_NOT_FOUND；本源不提供天气快照与竞彩编号（恒为空）"
    alternative = "用 list_fixtures / get_team_recent_fixtures 拿真实 ID；全景改用 get_match_pack"
    try:
        short = _strip(fixture_id, "比赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)

    def judge(payload: dict) -> tuple[str, str, str]:
        """天气/竞彩编号缺失时标 partial。"""
        if isinstance(payload, dict) and not payload.get("weather_json"):
            return ("partial", "weather_json 为空：开放平台不提供天气快照与竞彩编号", "单场基本字段已返回")
        return "full", "", ""

    return _cloud_guard(what, missing, alternative, lambda: _get_fixture(short), judge=judge)


@mcp.tool
def get_team_recent_fixtures(team_id: str, limit: int = 10,
                             before: Optional[str] = None) -> dict:
    """取某队最近若干场已完赛比赛（时间倒序）。

    给什么：`data[]` 每场含 fixture_id、date、对手与主客身份、本方与对手进球。
    何时会缺：该队没有已完赛记录时为空数组；开放平台只给近 20 场；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：list_fixtures 按日期查、get_h2h 看交锋。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 20
    eff = max(1, min(int(limit or 10), cap))
    what = "近期已完赛场次 data[]（fixture_id / date / 双方 / 比分，时间倒序）"
    missing = f"该队没有已完赛记录时为空数组；开放平台只给近 {cap} 场"
    alternative = "list_fixtures 按日期查、get_h2h 看交锋"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)
    return _cloud_guard(what, missing, alternative,
                        lambda: _recent_fixtures(short, eff),
                        judge=lambda data: _judge(
                            data, "开放平台未返回该队近期已完赛场次（可能赛季未开始或无数据）",
                            limit=eff, cap=cap))


@mcp.tool
def get_h2h(team_a_id: str, team_b_id: str, limit: int = 10) -> dict:
    """取两支球队的历史交锋（汇总 + 逐场）。

    给什么：`data.summary`（played / team_a_wins / draws / team_b_wins / goals_a / goals_b）
    与 `data.fixtures[]`（逐场，时间倒序）。
    何时会缺：两队近年没有交手时 `summary.played` 为 0 或空；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：改用 get_team_recent_fixtures 看双方近况；禁止编造交锋比分。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    what = "交锋汇总 data.summary（played / 胜负 / 进球）与逐场 data.fixtures[]"
    missing = "两队没有交手记录或源侧未收录时为空；样本很少时不要写趋势"
    alternative = "改用 get_team_recent_fixtures 看各自近况，并如实说明交锋样本不足"
    try:
        short_a = _strip(team_a_id, "球队 A")
        short_b = _strip(team_b_id, "球队 B")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"两个 team_id 都要带前缀，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", "先用 search_teams 取回带前缀 ID 再重试")
    if short_a == short_b:
        return _fail(E_INVALID_ARGUMENT, "传两支不同的球队 ID（同一支球队没有交锋记录）",
                     what, "两参数是同一支球队", alternative)

    def judge(payload: dict) -> tuple[str, str, str]:
        """交锋为 0 场时标 empty。"""
        played = ((payload or {}).get("summary") or {}).get("played") or 0
        if not played:
            return "empty", "开放平台未返回这两队的交锋记录（可能近年未交手）", "0 场"
        return "full", "", f"交锋 {played} 场"

    return _cloud_guard(what, missing, alternative,
                        lambda: _h2h(short_a, short_b, eff), judge=judge)


# --- 可选工具：伤停 / 名单 / 指数 / 变动 / 全景包 ------------------------------------
@mcp.tool
def get_team_injuries(team_id: str) -> dict:
    """球队伤停快照（开放平台；赛前 24–48 小时才逐步公布）。

    给什么：`data.matched`、`data.sync_date`、`data.count`、`data.injuries[]`。
    何时会缺：早查常为空（伤停赛前 24–48 小时才公布）；`matched=False` 是数据缺失而不是"无伤停"；
    缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：改用 get_match_pack 的伤停与预测首发块；都没有就如实写「伤停暂无」。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "最新快照伤停名单 data（matched / sync_date / count / injuries[]）"
    missing = "早查常为空（伤停赛前 24–48 小时才逐步公布）；matched=False 是数据缺失"
    alternative = "改用 get_match_pack 的伤停块；都没有就如实写「伤停暂无」"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)
    return _cloud_guard(what, missing, alternative, lambda: _injuries(short, 30),
                        judge=lambda data: ("empty",
                                            "开放平台最新快照里没有该队伤停记录"
                                            "（伤停赛前 24–48 小时才逐步公布）", "0 条")
                        if not (data or {}).get("injuries") else ("full", "", ""))


@mcp.tool
def get_team_squad(team_id: str) -> dict:
    """球队名单（开放平台）。

    给什么：`data.found`、`data.count`、`data.players[]`（id / name / age / number / position）。
    何时会缺：`found=False` 表示该队暂无阵容数据（缺失 ≠ 名单为空）；名单≠首发；
    缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：改用 get_match_pack 的预测首发与阵容区块；缺失如实写「暂无名单」。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "球队名单 data（found / count / players[]）"
    missing = "found=False 表示暂无阵容数据（缺失 ≠ 名单为空）；名单≠首发"
    alternative = "改用 get_match_pack 的阵容区块；缺失如实写「暂无名单」"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)
    return _cloud_guard(what, missing, alternative, lambda: _squad(short, 60),
                        judge=lambda data: ("empty", str((data or {}).get("note") or
                                                          "开放平台没有该队名单快照"), "0 名球员")
                        if not (data or {}).get("found") else ("full", "", ""))


@mcp.tool
def get_fixture_odds(fixture_id: str, market: Optional[str] = None, limit: int = 60) -> dict:
    """单场市场参考值快照（多机构）。

    给什么：`data.count`、`data.odds[]`（bookmaker_name / market / selection / odd_value）、`data.last_update`。
    何时会缺：`count=0` 表示该场暂无指数记录（缺失 ≠ 指数未动）；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：先看 get_odds_movements；都为空就写「暂无市场参考值」，禁止编造指数。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 300
    eff = max(1, min(int(limit or 60), cap))
    what = "单场指数快照 data（count / odds[] / last_update）"
    missing = "count=0 表示暂无指数记录（缺失 ≠ 指数未动）"
    alternative = "先看 get_odds_movements；都为空就写「暂无市场参考值」，禁止编造指数"
    try:
        short = _strip(fixture_id, "比赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)
    return _cloud_guard(what, missing, alternative, lambda: _fixture_odds(short, market, eff),
                        judge=lambda data: ("empty", "开放平台该场暂无指数记录（未开盘或未收录）", "0 条")
                        if not (data or {}).get("count") else ("full", "", f"{data.get('count')} 条"))


@mcp.tool
def get_odds_movements(fixture_id: str, market_type: Optional[str] = None,
                       limit: int = 60) -> dict:
    """单场市场参考值时间序列（OPEN/CLOSE 标初值/临场终值，不是变动事件日志）。

    给什么：`data.count`、`data.movements[]`（market_type / event_type / old_val / new_val /
    velocity / change_time / description）。
    何时会缺：`count=0` 只表示无记录，不能推断指数没有变化；`velocity=None` 不是 0；
    缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：用 get_fixture_odds 取当前快照交叉看；两者都空就如实说明「无记录」。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 300
    eff = max(1, min(int(limit or 60), cap))
    what = "指数变动数据（count / movements[]）"
    missing = "count=0 只表示无记录，不能推断指数未变化；velocity=None 不是 0"
    alternative = "用 get_fixture_odds 交叉看；都空就如实说明「无记录」"
    try:
        short = _strip(fixture_id, "比赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)
    return _cloud_guard(what, missing, alternative, lambda: _odds_movements(short, market_type, eff),
                        judge=lambda data: ("empty", "开放平台没有该场的市场参考值时间序列记录", "0 条")
                        if not (data or {}).get("count") else ("full", "", f"{data.get('count')} 条"))


@mcp.tool
def get_match_pack(fixture_id: str) -> dict:
    """单场全景数据包（一次取齐赛前全景；单次 50 点，会扣账号点数）。

    给什么：`data` 即标准数据包（`pack_meta.spec=qxc.matchpack.v1`；双方 xG/xGA、近况、交锋、
    赛季统计、伤停、预测首发、阵容、积分榜、身价、天气、教练、裁判、休整赛程、市场参考值、
    赛后块 postmatch），实体 ID 带 qxc: 前缀，缺失字段列在 `pack_meta.missing`。
    何时会缺：包未生成时返回 `MATCH_PACK_MISSING`；缺密钥返回 `CLOUD_KEY_MISSING`；
    包内分块可能部分为空（身价仅部分球队有值、部分联赛不提供单场 xG、伤停赛前才公布）。
    缺了改用：改用 get_fixture + list_fixtures + get_team_recent_fixtures + get_h2h 拼装；
    缺块如实标注「源侧未提供」，禁止凭训练知识补全。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("标准数据包 data（pack_meta.spec=qxc.matchpack.v1；xG/xGA、近况、交锋、赛季统计、伤停、"
            "预测首发、阵容、积分榜、身价、天气、教练、裁判、休整赛程、市场参考值、postmatch）")
    missing = ("包未生成返回 MATCH_PACK_MISSING；单次 50 点会扣点数；包内分块可能部分为空"
               "（身价仅部分球队有值、部分联赛不提供单场 xG、伤停赛前 24–48 小时公布）")
    alternative = ("改用 get_fixture + list_fixtures + get_team_recent_fixtures + get_h2h 拼装，"
                   "或让门面用 build_match_pack 兜底组装")
    try:
        short = _strip(fixture_id, "比赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)
    return _cloud_guard(what, missing, alternative, lambda: _match_pack(short),
                        judge=lambda data: ("full", "", "") if isinstance(data, dict)
                        else ("empty", "开放平台返回的数据包为空（该场可能尚未生成）", ""))


if __name__ == "__main__":
    sys.stderr.write(f"[{SOURCE}] 数据源插件启动，基址 {_credentials()[0]}\n")
    sys.stderr.flush()
    mcp.run(transport="stdio")
