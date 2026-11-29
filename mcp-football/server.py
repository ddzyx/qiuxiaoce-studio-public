"""
球小策 Studio：football-data 门面 MCP Server（Agent 唯一看到的一套数据工具）。

所属：mcp-football/server.py。
职责：Agent 只看到一套数据工具（避免多套同名工具让模型困惑），门面负责路由、打来源标签、
统一外壳。数据来自「数据源插件」（qxc.datasource.v1 标准接口），路由与子进程监管在
`datasource_router.py`：

    Agent ── football-data 门面 ──┬── 判断库 / 用量账本工具（门面自带，本地 SQLite）
                                  └── 数据源路由 ──► 数据源插件 A（主源）
                                                  └► 数据源插件 B（补充源）

数据源（`data/config/datasource.json`：`{sources:[{id,enabled}], strategy}`）：
- 内置插件 `builtin-demo`（演示数据包，2020/21～2025/26 赛季（比赛日期 2020-08～2026-05），只读、不联网、不计费）；
- 内置插件 `builtin-qxc-cloud`（球小策开放平台，按账号点数计费，登录后自动领取密钥）；
- 官方插件 `official-local-import`（用户自己导入的本地数据，见「数据 · 数据导入」）；
- 第三方数据源插件（按 qxc.datasource.v1 实现，商店/本地安装）。
第一个启用的源是主源；策略 primary_only（默认）或 fallback（主源 coverage=empty 或 error 时查下一个源，
结果在 source 与 ai_note 里写明来自补充源）。**任何源都不会被静默替换**，演示源也不会被当兜底。

实体 ID 一律字符串 `<源前缀>:<源内ID>`（demo:42 / qxc:12345 / local:88）。入参带前缀即按前缀路由到
对应源；判断库、材料与报告里引用实体也一律存带前缀字符串。

**统一返回结构（Agent 直接读，不要绕开它猜字段）**：
- 成功：`{"data": 原业务数据, "source": demo|qxc_cloud|local|ledger|judgments,
  "coverage": {"status": "full|partial|empty", "reason": 为空/部分时的真实原因},
  "ai_note": 三段式说明（给什么 / 何时会缺及原因 / 缺了改用哪个工具）}`；
- 失败：`{"data": null, "source": ..., "error": {"type": 稳定错误码, "fix": 可执行处置},
  "ai_note": 三段式说明}`。
- 一律先看 `coverage`：`empty` 不是故障，而是该数据源确实没有这条记录；
  非 full 时 `reason` 写明真实原因，`ai_note` 写明可以改用什么工具。
- **数据缺失时如实说明「暂无」，禁止凭训练知识补全缺失的比分/伤停/指数/阵容**。

设计原则：
- ID 驱动：所有精确查询使用带前缀的 canonical ID，名称仅用于检索入口
- 只读：数据源插件全部只读；写操作仅限本地 judgments.db（判断冻结）
- 诚实计价：未核实价格的模型费用返回 NULL，标注 no_price
- 数据缺失 ≠ 数值为零：查不到一律显式标注，不编造（伤停/指数类工具尤为关键）
- 措辞合规：对外只用「指数 / 市场参考值 / 研判倾向」，不使用博彩俗称

工具清单（27 个）：数据工具 17（其中 latest_fixture_date 为门面便利工具、build_match_pack 为
标准数据包统一组装入口）+ 联网检索 1（web_search）+ 用量账本 3 + 判断冻结 6。

最后更新：2026-11-28
"""
import hmac
import html
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastmcp import FastMCP

# 门面与路由模块同目录（datasource_router 负责数据源插件进程与路由）
_MCP_DIR = os.path.dirname(os.path.abspath(__file__))
if _MCP_DIR not in sys.path:
    sys.path.insert(0, _MCP_DIR)

HARNESS_HOME = os.path.dirname(_MCP_DIR)
sys.path.insert(0, HARNESS_HOME)
# 运行可写路径随 QXC_DATA_DIR 迁移（冻结打包/测试隔离）；未设置维持仓库布局。
_DATA_ROOT = (os.environ.get("QXC_DATA_DIR") or "").strip()
LEDGER_DB = (
    os.path.join(_DATA_ROOT, "ledger", "usage_ledger.db")
    if _DATA_ROOT
    else os.path.join(HARNESS_HOME, "ledger", "usage_ledger.db")
)

# 唯一凭据入口：载入 A 类非机密配置（与后端同一口径，随 QXC_DATA_DIR 迁移）；
# 云端密钥等机密由数据源插件按需读取，不进门面进程环境
import qxc_credentials  # noqa: E402

qxc_credentials.load_into_environ()

import datasource_router as dsr  # noqa: E402  （与本文件同目录）
import matchpack as mp  # noqa: E402  （标准数据包组装助手，与本文件同目录）

def _serialize_tool_result(data: Any) -> str:
    """序列化工具返回值：超过 4KB 改用双空格缩进换行且保留中文，便于引擎溢盘后 read/grep 分段读取。"""
    compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(compact) <= 4096:
        return compact
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


mcp = FastMCP("football-data", tool_serializer=_serialize_tool_result)

_HTTP_CTX_CACHE: dict[str, dict[str, Any]] = {}


def _resolve_http_call_context() -> dict[str, Any]:
    """从当前 FastMCP HTTP 请求头/查询参数解析工作台会话 ID 与调用来源，并按 mcp-session-id 缓存。"""
    try:
        from fastmcp.server.dependencies import get_http_request

        req = get_http_request()
    except Exception:  # noqa: BLE001
        return {}

    headers = req.headers
    params = req.query_params
    sid_raw = headers.get("x-qxc-session-id") or params.get("qxc_session_id") or ""
    caller = str(headers.get("x-qxc-caller") or params.get("qxc_caller") or "").strip()
    mcp_sid = str(headers.get("mcp-session-id") or "").strip()

    sid: Optional[int] = None
    if str(sid_raw).strip():
        try:
            val = int(str(sid_raw).strip())
            if val > 0:
                sid = val
        except (ValueError, TypeError):
            sid = None

    if (sid is not None or caller) and mcp_sid:
        if len(_HTTP_CTX_CACHE) >= 256:
            _HTTP_CTX_CACHE.clear()
        _HTTP_CTX_CACHE[mcp_sid] = {"session_id": sid, "caller": caller}
    elif mcp_sid and mcp_sid in _HTTP_CTX_CACHE:
        cached = _HTTP_CTX_CACHE[mcp_sid]
        sid = cached.get("session_id")
        caller = str(cached.get("caller") or "")

    out: dict[str, Any] = {}
    if sid is not None:
        out["session_id"] = sid
    if caller:
        out["caller"] = caller
    return out


dsr.set_context_provider(_resolve_http_call_context)


# ---------------------------------------------------------------------------
# 统一返回外壳（门面自己产出的部分：账本、判断库、门面便利工具）
#
# 成功：{"data", "source", "coverage": {"status", "reason"}, "ai_note"}
# 失败：{"data": None, "source", "error": {"type", "fix"}, "ai_note"}
#
# 为什么要有这一层：Agent 只拿得到工具返回，报错只有「team_id xxx 不存在」这类一句话时，
# 它会自己编数据、或把「该源没有这条记录」误判成故障。因此每个返回都带：数据本身 +
# 数据来源 + 覆盖度（空/部分必须给真实原因）+ 三段式说明（给什么、何时会缺、
# 缺了改用哪个工具）；失败时给稳定错误码 + 可执行处置。
# ---------------------------------------------------------------------------

SOURCE_DEMO = "demo"
SOURCE_CLOUD = "qxc_cloud"
SOURCE_LOCAL = "local"
SOURCE_LEDGER = "ledger"
SOURCE_JUDGMENTS = "judgments"
SOURCE_WEB = "web_search"

# 门面侧稳定错误码（调用方据此分支，不解析自由文本）。
# 数据源插件给出的错误码（ENTITY_NOT_FOUND / CLOUD_KEY_MISSING / CAPABILITY_UNSUPPORTED /
# DATASOURCE_UNAVAILABLE / DATASOURCE_PLUGIN_FAULTED …）由路由层原样透传，不在这里重复登记。
E_NOT_FOUND = "ENTITY_NOT_FOUND"           # 实体 id 在当前数据源不存在
E_INVALID_ARGUMENT = "INVALID_ARGUMENT"    # 参数取值不合法
E_WEB_SEARCH_DISABLED = "WEB_SEARCH_DISABLED"        # 联网核实开关已关闭
E_WEB_SEARCH_UNAVAILABLE = "WEB_SEARCH_UNAVAILABLE"  # 联网检索端点当前不可达
E_LEDGER_MISSING = "LEDGER_DB_MISSING"     # 账本库尚未创建
E_LEDGER_UNAVAILABLE = "LEDGER_UNAVAILABLE"  # 账本同步/读取失败
E_JUDGMENT_NOT_FOUND = "JUDGMENT_NOT_FOUND"  # 判断 id 不存在
E_JUDGMENT_NOT_ACTIVE = "JUDGMENT_NOT_ACTIVE"  # 判断已被修订或撤回
E_JUDGMENT_SETTLED = "JUDGMENT_ALREADY_SETTLED"  # 已结算，不可再改
E_FIXTURE_FINISHED = "FIXTURE_ALREADY_FINISHED"  # 已完赛，禁止赛后补记判断
E_FIXTURE_KICKED_OFF = "FIXTURE_KICKED_OFF"  # 已开赛，禁止冻结/修订
E_NO_CHANGES = "NO_CHANGES"                # 未提供任何要修改的字段
E_JUDGMENT_REJECTED = "JUDGMENT_REJECTED"  # 判断存储层的其他业务拒绝

# 措辞合规：对外文案统一用「指数 / 市场参考值 / 研判倾向」，把底层沿用词替换掉
_VOCAB = (("盘口线", "大小球线"), ("盘口", "大小球线"), ("赔率", "指数"),
          ("庄家", "机构"), ("水位", "指数值"))
# 每个返回都要带的行为约束（写进 docstring 与 ai_note，避免 Agent 自行补数）
_MISSING_POLICY = "数据缺失时如实说明「暂无」，禁止凭训练知识补全。"


def _sanitize(text: Any) -> str:
    """措辞合规：把底层模块文案里的博彩俗称换成合规口径。"""
    out = str(text if text is not None else "")
    for bad, good in _VOCAB:
        out = out.replace(bad, good)
    return out


def _note(what: str, missing: str, alternative: str, extra: str = "") -> str:
    """组装三段式 ai_note：给什么 / 何时会缺及原因 / 缺了改用哪个工具（+ 本次情况）。

    Args:
        what: 本工具给什么，带关键字段名（如 data[].fixture_id）
        missing: 什么时候会缺/空，以及数据源侧的真实原因
        alternative: 缺了改用什么工具、能否降级、禁止做什么
        extra: 本次调用的具体结论（条数/截断/错误原文，可选）
    """
    lines = [
        f"给什么：{_sanitize(what)}",
        f"何时会缺：{_sanitize(missing)}",
        f"缺了改用：{_sanitize(alternative)}",
    ]
    if extra:
        lines.append(f"本次：{_sanitize(extra)}")
    lines.append(_MISSING_POLICY)
    return "\n".join(lines)


def _coverage(status: str, reason: str = "") -> dict:
    """coverage 段：status 只允许 full|partial|empty；非 full 必须带真实原因。"""
    if status not in ("full", "partial", "empty"):
        status = "full"
    if status == "full":
        return {"status": "full", "reason": ""}
    return {"status": status, "reason": _sanitize(reason) or "数据源未标注缺失原因，按缺失处理"}


def _ok(data: Any, source: str, what: str, missing: str, alternative: str,
        status: str = "full", reason: str = "", extra: str = "") -> dict:
    """成功外壳：原业务数据放 data，附来源、覆盖度与三段式说明。"""
    return {
        "data": data,
        "source": source,
        "coverage": _coverage(status, reason),
        "ai_note": _note(what, missing, alternative, extra),
    }


def _fail(error_type: str, fix: str, source: str, what: str, missing: str,
          alternative: str, extra: str = "") -> dict:
    """失败外壳：data=null + 稳定错误码 + 可执行处置；禁止只返回一句话。

    Args:
        error_type: 稳定错误码（门面 E_* 常量或数据源插件给出的类型），调用方据此分支
        fix: 可直接执行的处置动作（改调哪个工具、去哪个界面、切哪个数据源）
        what/missing/alternative: 三段式说明；失败时 missing 写本次失败的真实原因
    """
    return {
        "data": None,
        "source": source,
        "error": {"type": error_type, "fix": _sanitize(fix)},
        "ai_note": _note(what, missing, alternative, extra),
    }


def _judge_rows(empty_reason: str, limit: Optional[int] = None, cap: Optional[int] = None):
    """列表型结果的覆盖度判定器：空 → empty（带真实原因）；达到单次上限 → partial。

    Returns:
        judge(rows) -> (status, reason, extra)
    """
    def judge(rows: Any) -> tuple[str, str, str]:
        """按条数与上限给出 coverage 三要素。"""
        rows = list(rows or [])
        if not rows:
            return "empty", empty_reason, "0 条"
        if limit is not None and cap is not None and len(rows) >= min(limit, cap):
            hit = min(limit, cap)
            return (
                "partial",
                f"本次结果达到单次上限 {hit} 条，可能还有更多数据未返回（cap={hit}）",
                f"返回 {hit} 条（已达上限）",
            )
        return "full", "", f"返回 {len(rows)} 条"
    return judge


# ---------------------------------------------------------------------------
# 数据源路由的薄封装：把插件信封整理成门面口径
#
# 插件按 qxc.datasource.v1 返回 {data, source, coverage, ai_note}；门面负责：
# 1. 失败外壳整形（插件 error 里的 type/fix 原样透传，键集与门面一致）；
# 2. 赛程类数据的字段归一（第三方源只给 status / *_team_name 时补 status_short / *_zh），
#    这样 Agent 与前端脚本不必为每个源写分支；
# 3. limit / market / team_id 这类「门面口径参数」在门面本地处理——qxc.datasource.v1 的
#    参数表是固定的，插件不接收这些额外参数。
# ---------------------------------------------------------------------------

_STATUS_SHORT = {"scheduled": "NS", "finished": "FT", "postponed": "PST",
                 "cancelled": "CANC", "live": "1H"}


def _parse_unix_ts(val: Any) -> Optional[int]:
    """把 int/float/数字串/ISO8601 字符串统一转为 Unix 秒级整数，无法解析返回 None。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    text = str(val).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    try:
        iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return None


def _normalize_fixture(row: Any) -> Any:
    """把一行赛程补齐到门面口径（只补缺的字段，不改已有值）。"""
    if not isinstance(row, dict):
        return row
    out = dict(row)
    status = str(out.get("status") or "").strip().lower()
    if not out.get("status_short") and status:
        out["status_short"] = _STATUS_SHORT.get(status, "NS")
    for side in ("home", "away"):
        if not out.get(f"{side}_zh") and out.get(f"{side}_team_name"):
            out[f"{side}_zh"] = out[f"{side}_team_name"]
    if not out.get("league_zh") and out.get("league_name"):
        out["league_zh"] = out["league_name"]
    parsed_ts = _parse_unix_ts(out.get("timestamp"))
    if parsed_ts is not None:
        out["timestamp"] = parsed_ts
    elif out.get("timestamp") is None:
        kickoff_parsed = _parse_unix_ts(out.get("kickoff_ts"))
        if kickoff_parsed is not None:
            out["timestamp"] = kickoff_parsed
    if not out.get("date") and isinstance(out.get("kickoff_ts"), str) and len(out.get("kickoff_ts")) >= 10:
        out["date"] = out["kickoff_ts"][:10]
    return out


def _normalize_rows(data: Any) -> Any:
    """列表型赛程数据逐行归一（非列表原样返回；含 fixtures 的对象同样处理）。"""
    if isinstance(data, list):
        return [_normalize_fixture(row) for row in data]
    if isinstance(data, dict) and isinstance(data.get("fixtures"), list):
        out = dict(data)
        out["fixtures"] = [_normalize_fixture(row) for row in data["fixtures"]]
        return out
    return data


def _route(tool: str, args: dict, rows: bool = False) -> dict:
    """调用数据源路由并把结果整理成门面信封。

    Args:
        tool: qxc.datasource.v1 工具名。
        args: 参数（值为 None 的键不传，避免插件把 None 当"清空"）。
        rows: 结果是否赛程类数据（需要字段归一）。
    """
    clean: dict[str, Any] = {}
    for key, value in (args or {}).items():
        if value is None:
            continue
        # 实体 ID 是带前缀的字符串：统一转成 str，避免把整数 id 送进插件被参数校验直接拒绝
        clean[key] = str(value) if key.endswith("_id") else value
    payload = dsr.call_tool(tool, clean)
    if not isinstance(payload, dict):
        return _fail("DATASOURCE_UNAVAILABLE",
                     "数据源插件返回了无法解析的内容；到「插件」页查看该插件日志，或换用其他数据源",
                     "datasource", "数据源返回", "插件返回不是 JSON 对象",
                     "重试一次；仍失败就到「插件」页重装该插件")
    if payload.get("error"):
        err = payload.get("error") or {}
        return _fail(str(err.get("type") or "DATASOURCE_UNAVAILABLE"),
                     str(err.get("fix") or "按 ai_note 的说明处置后重试"),
                     str(payload.get("source") or "datasource"),
                     "数据源返回", "本次查询被数据源拒绝或执行失败",
                     "按 fix 调整后重试，禁止用训练知识补数据",
                     extra=str(payload.get("ai_note") or "").splitlines()[0][:120])
    out = {
        "data": _normalize_rows(payload.get("data")) if rows else payload.get("data"),
        "source": str(payload.get("source") or "datasource"),
        "coverage": payload.get("coverage") or _coverage("full"),
        "ai_note": str(payload.get("ai_note") or ""),
    }
    if not out["ai_note"]:
        out["ai_note"] = _note("数据源返回的数据", "数据源未说明缺失条件",
                               "缺数据时如实说明「暂无」", extra=f"来源 {out['source']}")
    return out


def _limit_list(items: Any, limit: Optional[int]) -> Any:
    """按 limit 截断列表（None 或非列表原样返回）。"""
    if isinstance(items, list) and limit:
        return items[: int(limit)]
    return items


# ---------------------------------------------------------------------------
# 数据工具（17 个）：基础数据工具全部经数据源路由；build_match_pack 在下方单独实现
# ---------------------------------------------------------------------------

@mcp.tool
def latest_fixture_date() -> dict[str, Any]:
    """当前主数据源覆盖范围内最近一个有比赛的日期（本地查询，免费、无外部调用）。

    给什么：`data.date`（YYYY-MM-DD）、`data.total`（该比赛日返回的场次数）与 `data.source`
    （数据源标签，如 demo / local / qxc_cloud）。
    何时会缺：主数据源没有可用赛程时 `data.date` 为空串、`data.total=0`——这是数据源问题
    （演示源只含 2020/21～2025/26 赛季（比赛日期 2020-08～2026-05）；本地导入源要先导入 fixtures），不是"今天没有比赛"。
    缺了改用：要查某一天的赛程直接调 list_fixtures(date=...)；要查当前赛季需启用球小策云端数据源；
    禁止把历史日期当成今天的比赛日。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    caps = dsr.capabilities()
    if not caps:
        return _fail("DATASOURCE_NOT_ENABLED",
                     "到「系统设置 → 数据源与账号」启用至少一个数据源（演示数据 / 本地导入 / 球小策云端）后重试",
                     "datasource", "最近比赛日与当日场次（data.date / data.total）",
                     "当前没有可用的数据源，无法给出最近比赛日",
                     "启用数据源后重试；或直接用 list_fixtures(date=...) 按日期查")
    span = caps.get("time_range") or {}
    date = str(span.get("to") or "")[:10]
    label = str(caps.get("source_name") or "datasource")
    if not date and caps.get("realtime"):
        # 实时数据源（如 qxc_cloud）不预设固定止期，改按北京时间当日/次日实时探测最近比赛日
        today_cn = datetime.now(timezone(timedelta(hours=8))).date()
        for offset in (0, 1):
            cand = (today_cn + timedelta(days=offset)).isoformat()
            payload = dsr.call_tool("list_fixtures", {"date": cand, "limit": 100})
            rows = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(rows, list) and len(rows) > 0:
                total = len(rows)
                return _ok(
                    {"date": cand, "total": total, "source": label},
                    label,
                    "最近比赛日 data.date（YYYY-MM-DD）与当日场次 data.total",
                    "实时数据源今日与明日均无赛程时 total=0",
                    "改用 list_fixtures(date=...) 查其他日期；单场请用 search_teams + list_fixtures",
                    status="full",
                    extra=f"{cand} 返回 {total} 场",
                )
        date = today_cn.isoformat()
    if not date:
        return _ok({"date": "", "total": 0, "source": label}, label,
                   "最近比赛日 data.date（YYYY-MM-DD）与当日场次 data.total",
                   "本数据源没有声明时间范围（例如还没导入任何赛程）",
                   "改用 list_fixtures(date=...) 按日期查；或到「数据 · 数据导入」导入赛程",
                   status="empty",
                   reason="该数据源没有可用的赛程范围（未导入数据或数据包缺失）")
    payload = dsr.call_tool("list_fixtures", {"date": date, "limit": 100})
    rows = payload.get("data") if isinstance(payload, dict) else None
    total = len(rows) if isinstance(rows, list) else 0
    return _ok({"date": date, "total": total, "source": label}, label,
               "最近比赛日 data.date（YYYY-MM-DD）与当日场次 data.total",
               "该日期在数据源里没有赛程时 total=0；这通常说明数据源覆盖范围已到期末",
               "改用 list_fixtures(date=...) 逐步确认；要当前赛季请启用球小策云端数据源",
               status="full" if total else "empty",
               reason="" if total else f"{date} 在数据源里没有赛程记录",
               extra=f"{date} 返回 {total} 场")


@mcp.tool
def search_teams(keyword: str = "", limit: int = 10) -> dict[str, Any]:
    """按名称关键词检索球队（中英文），返回带源前缀的 team_id 供后续精确查询。

    给什么：`data[].team_id`（如 demo:42 / local:88 / qxc:12345，后续精确查询都用它）、
    `data[].name`、`data[].name_zh`、`data[].country`、`data[].xg` / `data[].xga`（云端多为空）。
    何时会缺：关键词无命中时返回空列表（coverage=empty）；keyword 传空串表示列出前 limit 条
    （首次探索或契约自测可用）；各数据源覆盖范围不同（演示源只含 2020/21～2025/26 赛季 历史球队；
    本地导入源只有你自己导入的队）。
    缺了改用：换英文名或更短关键词重试；仍无命中就如实说明「该数据源未收录该球队」，
    禁止用名称自行编造 team_id 或球队数据；要别的库时到「系统设置 → 数据源与账号」调整启用顺序。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    return _route("search_teams", {"keyword": keyword or "", "limit": eff})


@mcp.tool
def get_team(team_id: str) -> dict[str, Any]:
    """按带源前缀的 team_id（demo:42）获取球队详情（中文名、国家、主场、xG/xGA）。

    给什么：`data` 里的 team_id、name、name_zh、code、country、founded、national、
    venue_name / venue_city / venue_capacity、xg / xga、logo（字段随数据源；缺失的键不出现）。
    何时会缺：team_id 不存在返回 `ENTITY_NOT_FOUND`；裸整数返回 `INVALID_ARGUMENT`；
    前缀不属于任何已启用数据源返回 `DATASOURCE_SOURCE_UNKNOWN`；演示源不含内部高阶指标，
    xg/xga 多为空；球小策云端球队详情接口也不返回 xg/xga（仅 get_match_pack 含赛季 xG）。
    缺了改用：先用 search_teams 拿到带前缀 team_id 再重试；云端要取真实 xG 改用 get_match_pack，
    或用 get_team_recent_fixtures（比分/近况）与 get_h2h 描述状态，并注明"该源无 xG"。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    return _route("get_team", {"team_id": team_id})


@mcp.tool
def search_leagues(keyword: str = "", limit: int = 10) -> dict[str, Any]:
    """按名称关键词检索联赛/杯赛（中英文），返回带源前缀的 league_id 供赛程查询。

    给什么：`data[].league_id`、`data[].name`、`data[].name_zh`、`data[].type`、`data[].country`。
    何时会缺：关键词无命中时返回空列表；keyword 传空串表示列出前 limit 条；各源覆盖联赛不同
    （本地导入源只有你导入过的联赛）。
    缺了改用：换英文名或更短关键词重试；仍为空就如实说明「该联赛未收录」，
    直接按日期用 list_fixtures 也可以（结果里带联赛名）。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    return _route("search_leagues", {"keyword": keyword or "", "limit": eff})


@mcp.tool
def list_fixtures(date: str, league_id: Optional[str] = None,
                  team_id: Optional[str] = None, limit: int = 50,
                  force_refresh: bool = False) -> dict[str, Any]:
    """按日期查询赛程（北京时间当日 00:00-24:00），可按联赛或球队过滤。

    给什么：`data[]` 每场含 fixture_id（带前缀）、date、status / status_short、
    league_id / league_name / league_zh、主客队带前缀 id 与中英文名（home_team_id / home_name /
    home_zh、away_*）、比分、场馆、竞彩编号。球小策云端未带过滤且单日 <=60 场走 0 点数公共赛程接口。
    何时会缺：`date` 必须是 YYYY-MM-DD，格式不对返回 `INVALID_DATE`；当天没有比赛返回空列表
    （正常空态，不是故障）；演示源只覆盖 2020/21～2025/26 赛季（比赛日期 2020-08～2026-05），查今天/本赛季一定为空；
    本地导入源只有你导入的那几天有数据。云端源按 `team_id`/`league_id` 走服务端精确过滤；非云端源的 `team_id` 过滤在门面本地完成。
    缺了改用：要当前赛季请启用球小策云端数据源；要知道源里哪天有球用 latest_fixture_date；
    空结果改用 get_team_recent_fixtures / get_h2h 看历史；禁止凭训练知识列出"今天应该有的比赛"。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 500
    eff = max(1, min(int(limit or 50), cap))
    args: dict[str, Any] = {"date": date, "league_id": league_id,
                            "limit": cap if team_id else eff}
    if team_id:
        args["team_id"] = team_id
    if force_refresh:
        args["force_refresh"] = True
    payload = _route("list_fixtures", args, rows=True)
    if team_id and isinstance(payload.get("data"), list):
        wanted = str(team_id)
        filtered = [row for row in payload["data"]
                    if isinstance(row, dict)
                    and wanted in (str(row.get("home_team_id")), str(row.get("away_team_id")))]
        payload = dict(payload)
        payload["data"] = filtered[:eff]
        if not filtered and (payload.get("coverage") or {}).get("status") == "full":
            payload["coverage"] = _coverage("empty", f"{date} 没有 team_id={wanted} 的比赛")
    return payload


@mcp.tool
def get_fixture(fixture_id: str, force_refresh: bool = False) -> dict[str, Any]:
    """按带源前缀的 fixture_id（demo:1544371）获取单场比赛详情。

    给什么：`data` 的 status / status_short、比分（home_goals / away_goals）、半场与加时点球分段
    （halftime_* / extratime_* / penalty_*）、venue_name、referee、cn_lottery_code、weather_json。
    何时会缺：fixture_id 不存在返回 `ENTITY_NOT_FOUND`；裸整数返回 `INVALID_ARGUMENT`；
    weather_json 仅少量场次有值（部分源不提供天气快照），为空即数据缺失；云端不含竞彩编号。
    缺了改用：用 list_fixtures(date) 或 get_team_recent_fixtures(team_id) 取真实 fixture_id；
    天气缺失如实写"暂无天气数据"；要一次取齐赛前全景改用 get_match_pack（仅球小策云端）。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    args: dict[str, Any] = {"fixture_id": fixture_id}
    if force_refresh:
        args["force_refresh"] = True
    return _route("get_fixture", args)


@mcp.tool
def get_h2h(team_id_a: str, team_id_b: str, limit: int = 10) -> dict[str, Any]:
    """查询两队历史交锋（汇总 + 逐场；本源另有按赛季聚合明细时一并返回）。

    给什么：`data.summary`（played / team_a_wins / draws / team_b_wins / goals_a / goals_b）、
    `data.fixtures[]`（逐场摘要）、`data.seasons[]`（本源按赛季聚合时出现），以及双方
    `data.team_a` / `data.team_b`（带前缀 id 与名称）。
    何时会缺：两队近年没有交手、或数据源未收录该对阵时 `summary.played=0` 且 coverage=empty；
    两个 ID 必须属于同一个数据源（跨源 id 不能混用，先到「数据视图 · 关联」建立映射）。
    缺了改用：空结果改用 get_team_recent_fixtures 看双方近况、list_fixtures 按队过滤查具体场次；
    禁止凭"历史交锋惯常"编造比分。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    return _route("get_h2h", {"team_a_id": team_id_a, "team_b_id": team_id_b, "limit": eff},
                  rows=True)


@mcp.tool
def get_team_recent_fixtures(team_id: str, limit: int = 10) -> dict[str, Any]:
    """查询球队最近已完赛的比赛（按时间倒序），用于近期状态分析。

    给什么：`data[]` 每场含 fixture_id（带前缀）、date、league_id / league_name / league_zh、
    主客队带前缀 id 与中英文名、home_goals / away_goals（按时间倒序）。
    何时会缺：只返回已完赛场次，未开赛/取消的场次不出现；演示源不含当前赛季，近期比赛可能为空；
    单次最多 50 条。
    缺了改用：需要更多历史用 list_fixtures 按日期查、get_h2h 看与特定对手的交锋；
    禁止用"球队近况常识"补齐源里没有的场次。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    return _route("get_team_recent_fixtures", {"team_id": team_id, "limit": eff}, rows=True)


@mcp.tool
def get_team_injuries(team_id: str, limit: int = 30, force_refresh: bool = False) -> dict[str, Any]:
    """查询球队最新快照的伤停/停赛名单。

    给什么：`data.matched`（是否关联到伤停源）、`data.sync_date`（快照日期）、`data.count`、
    `data.injuries[]`（player_name / injury_type_id / injury_type / expected_return / is_doubtful）。
    何时会缺：`matched=False` 表示该队没有可关联的伤停映射（数据缺失，**不是"无伤停"**）；
    `matched=True` 且 `injuries` 为空才是最新快照没有记录；演示源不含伤停快照；本地导入源要有
    injuries 表；云端伤停要到赛前 24–48 小时才逐步公布，早查常为空；`injury_type_id` 是原始分类编号，
    源侧没给伤名时不要自行翻译成具体伤名。
    缺了改用：云端可改用 get_match_pack 的伤停/预测首发块；都没有就如实写"伤停暂无"，
    禁止凭印象补某球员伤停。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    eff = max(1, min(int(limit or 30), 100))
    args: dict[str, Any] = {"team_id": team_id}
    if force_refresh:
        args["force_refresh"] = True
    payload = _route("get_team_injuries", args)
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("injuries"), list):
        data = dict(data)
        data["injuries"] = _limit_list(data["injuries"], eff)
        payload["data"] = data
    return payload


@mcp.tool
def get_team_squad(team_id: str, limit: int = 60) -> dict[str, Any]:
    """查询球队当前名单。

    给什么：`data.found`、`data.updated_at`、`data.count`、`data.players[]`
    （id / name / age / number / position）。
    何时会缺：`found=False` 表示该队没有名单快照（数据缺失，不等于"没有球员"）；
    名单≠首发，官方首发要到赛前约 1 小时才公布；本地导入源要有 squads 表。
    缺了改用：需要首发/阵容改用 get_match_pack（仅球小策云端）的预测首发与阵容区块；
    名单缺失如实写"暂无名单"，不要自行罗列球员。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    eff = max(1, min(int(limit or 60), 200))
    payload = _route("get_team_squad", {"team_id": team_id})
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("players"), list):
        data = dict(data)
        data["players"] = _limit_list(data["players"], eff)
        payload["data"] = data
    return payload


@mcp.tool
def get_fixture_odds(fixture_id: str, market: Optional[str] = None,
                     limit: int = 60) -> dict[str, Any]:
    """查询单场比赛的当前指数快照（多机构）。

    给什么：`data.count`、`data.odds[]`（bookmaker_name / market / selection / odd_value /
    provider_update_ts / last_update）、`data.last_update`。
    何时会缺：`data.count=0` 表示该场在当前数据源没有指数记录（数据缺失，不能读成"指数不动"）；
    演示源只收录部分历史场次；云端市场成交额低于约 2 万时数值不可用于判断；本地导入源要有 odds 表；
    指定 market 而该市场没有记录时返回 0 条（market 过滤在门面本地完成）。
    缺了改用：先看 get_odds_movements 有没有变动记录；两者都空就写"暂无市场参考值"，
    禁止编造指数；研判只写"研判倾向"，不得使用博彩俗称或宣称一定能中。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 300
    eff = max(1, min(int(limit or 60), cap))
    payload = _route("get_fixture_odds", {"fixture_id": fixture_id})
    data = payload.get("data")
    if isinstance(data, dict):
        data = dict(data)
        odds = data.get("odds") if isinstance(data.get("odds"), list) else []
        if (market or "").strip():
            odds = [row for row in odds
                    if str((row or {}).get("market") or "").lower() == str(market).strip().lower()]
        data["odds"] = odds[:eff]
        data["count"] = len(data["odds"])
        data["market"] = market or data.get("market") or "全部"
        if not data["odds"] and (payload.get("coverage") or {}).get("status") == "full":
            payload["coverage"] = _coverage(
                "empty", f"该场在{'该市场' if market else '当前数据源'}没有指数记录")
        payload["data"] = data
    return payload


@mcp.tool
def get_odds_movements(fixture_id: str, market_type: Optional[str] = None,
                       limit: int = 60) -> dict[str, Any]:
    """查询单场比赛的指数变动记录（按时间倒序）。

    给什么：`data.count`、`data.movements[]`（market_type / event_type / old_val / new_val /
    velocity / change_time / description）。
    何时会缺：`data.count=0` 只说明该场没有变动记录，**不能推断指数没有变化**；`old_val='None'`
    表示无前值，`velocity=None` 只表示没有速率数值；演示源不含变动日志；本地导入源不提供该能力
    （返回 `CAPABILITY_UNSUPPORTED`）。
    缺了改用：用 get_fixture_odds 取当前快照交叉看；两者都空就如实说明"无记录"，
    禁止用"指数异动"编故事。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 300
    eff = max(1, min(int(limit or 60), cap))
    payload = _route("get_odds_movements", {"fixture_id": fixture_id})
    data = payload.get("data")
    if isinstance(data, dict):
        data = dict(data)
        moves = data.get("movements") if isinstance(data.get("movements"), list) else []
        if (market_type or "").strip():
            moves = [row for row in moves
                     if str((row or {}).get("market_type") or "").lower()
                     == str(market_type).strip().lower()]
        data["movements"] = moves[:eff]
        data["count"] = len(data["movements"])
        data["market_type"] = market_type or data.get("market_type") or "全部"
        if not data["movements"] and (payload.get("coverage") or {}).get("status") == "full":
            payload["coverage"] = _coverage("empty", "该场没有指数变动记录（无记录 ≠ 指数未变化）")
        payload["data"] = data
    return payload


@mcp.tool
def get_standings(league_id: str, season: Optional[str] = None,
                  force_refresh: bool = False) -> dict[str, Any]:
    """查询联赛积分榜（球小策云端为 0 点数免费接口，不触发计费熔断）。

    给什么：`data.league_id`（带源前缀）、`data.league_name`、`data.season`、`data.count` 与
    `data.standings[]`（rank / team_id / team_name / points / matches_played / wins / draws /
    losses / goals_for / goals_against / goals_diff），team_id 带数据源前缀。
    何时会缺：仅有实现了该能力的源支持（当前为球小策云端；演示源与本地导入源不提供，返回
    `CAPABILITY_UNSUPPORTED`）；杯赛或尚未开榜的赛季返回 empty；league_id 不存在返回 `ENTITY_NOT_FOUND`；
    未配云端密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：若只需单场主客队排名可看 get_match_pack 的 home_standings / away_standings；
    当前源不支持或暂无数据时如实写「暂无积分榜」，禁止凭训练知识补充排名。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    args: dict[str, Any] = {"league_id": league_id, "season": season}
    if force_refresh:
        args["force_refresh"] = True
    return _route("get_standings", args)


@mcp.tool
def get_league_topscorers(league_id: str, season: Optional[str] = None,
                          limit: int = 20) -> dict[str, Any]:
    """查询联赛射手榜前 N 名球员（球小策云端为 0 点数免费接口，不触发计费熔断）。

    给什么：`data.league_id`、`data.league_name`、`data.season`、`data.metric=goals`、`data.count`
    与 `data.players[]`（rank / player_id / player_name / team_id / team_name / appearances /
    minutes / rating / goals / assists / penalties），player_id 与 team_id 均带数据源前缀。
    何时会缺：当前仅球小策云端实现（演示源与本地导入源返回 `CAPABILITY_UNSUPPORTED`）；
    低级别联赛或部分杯赛无球员统计时返回 empty；单次最多 50 条。
    缺了改用：先用 search_leagues 确认带前缀 league_id，或改看球队近况与伤停名单评估锋线；
    缺失如实写「暂无射手榜」，禁止凭记忆编造球员进球数。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    eff = max(1, min(int(limit or 20), 50))
    return _route("get_league_topscorers", {"league_id": league_id, "season": season, "limit": eff})


@mcp.tool
def get_league_topassists(league_id: str, season: Optional[str] = None,
                          limit: int = 20) -> dict[str, Any]:
    """查询联赛助攻榜前 N 名球员（球小策云端为 0 点数免费接口，不触发计费熔断）。

    给什么：`data.league_id`、`data.league_name`、`data.season`、`data.metric=assists`、`data.count`
    与 `data.players[]`（rank / player_id / player_name / team_id / team_name / appearances /
    minutes / rating / goals / assists / penalties），player_id 与 team_id 均带数据源前缀。
    何时会缺：当前仅球小策云端实现（演示源与本地导入源返回 `CAPABILITY_UNSUPPORTED`）；
    低级别联赛或部分杯赛无球员统计时返回 empty；单次最多 50 条。
    缺了改用：先用 search_leagues 确认带前缀 league_id，或结合 get_team_squad / 伤停判断核心组织者缺阵；
    缺失如实写「暂无助攻榜」，禁止凭记忆编造助攻数据。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    eff = max(1, min(int(limit or 20), 50))
    return _route("get_league_topassists", {"league_id": league_id, "season": season, "limit": eff})


@mcp.tool
def get_match_pack(fixture_id: str, force_refresh: bool = False) -> dict[str, Any]:
    """单场全景数据包（数据源直供版）：把数据源自己实现的单场包原样取回，不做兜底组装。

    给什么：`data` 即标准数据包 `qxc.matchpack.v1`（`pack_meta.spec` 可核对），关键块为
    title / fixture_id / kickoff / home_form / away_form / h2h* / home_stats / odds_opening_list /
    weather / postmatch 等；缺失字段为 null 且列在 `pack_meta.missing`。
    何时会缺：**只有实现了该能力的数据源才提供**（球小策云端按场计价、内置演示源从演示包组装、
    本地导入源从导入库组装都提供；未实现的第三方源在 ds_capabilities.unsupported_tools 里如实声明，
    门面返回 `CLOUD_ONLY`）；云端包未生成返回 `MATCH_PACK_MISSING`；云端单次 50 点（会扣账号点数）；
    包内分块可能部分为空——身价仅部分球队有值、部分联赛不提供单场 xG、伤停赛前 24–48 小时公布、
    官方首发赛前约 1 小时公布。
    缺了改用：当前数据源不支持时改用 build_match_pack（门面会用基础工具兜底组装同一套字段）；
    只想解释某个数据块时用 get_fixture + get_team_recent_fixtures + get_h2h + get_fixture_odds；
    缺块如实标注"源侧未提供"，禁止凭训练知识补全。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    args: dict[str, Any] = {"fixture_id": fixture_id}
    if force_refresh:
        args["force_refresh"] = True
    payload = _route("get_match_pack", args)
    # 该能力只有部分数据源提供：启用源都不支持时按 CLOUD_ONLY 明确引导下一个动作，
    # 而不是让 Agent 误以为「这场没有数据」（当前数据源确实不含该能力）。
    if str(((payload.get("error") or {}) if isinstance(payload, dict) else {}).get("type") or "") \
            == "CAPABILITY_UNSUPPORTED":
        return _fail(
            "CLOUD_ONLY",
            "改用 build_match_pack(fixture_id)（门面会用基础工具兜底组装同一套字段），"
            "或到「系统设置 → 数据源与账号」启用「球小策云端」（该接口 50 点/次，需先登录领取密钥）",
            str(payload.get("source") or "datasource"),
            "单场数据包 data（标准数据包 qxc.matchpack.v1：xG、近况、交锋、赛季统计、伤停、阵容、"
            "积分榜、天气、教练、裁判、休整赛程、市场参考值、赛后块）",
            "当前启用的数据源都没有实现 get_match_pack（该能力由球小策云端、内置演示源与本地导入源提供）",
            "改用 build_match_pack（门面兜底组装）或启用球小策云端；禁止凭训练知识补全包内数据",
            extra="当前数据源不实现该能力，不是故障")
    return payload


# ---------------------------------------------------------------------------
# 标准数据包（qxc.matchpack.v1）：门面统一组装入口
#
# 与上面的 get_match_pack 的区别：
# - get_match_pack 只把数据源自己实现的单场包取回来，数据源不实现就没有；
# - build_match_pack 是**后端直连通路唯一入口**（`mcp_client.call_tool("build_match_pack", ...)`）：
#   数据源实现了 get_match_pack 就用它，没实现就由门面用基础工具兜底组装；
#   两条路都统一补齐字段、补实体前缀、统计缺失并给 coverage。
# ---------------------------------------------------------------------------

# 兜底组装时允许出现的错误码（其余透传数据源自己的错误码）
_PACK_WHAT = ("标准数据包 data（pack_meta.spec=qxc.matchpack.v1；关键块 title / fixture_id / kickoff / "
              "home_form / away_form / h2h / h2h_lastn / home_stats / away_stats / odds_opening_list / "
              "weather / rest_analysis / home_team_squad / home_injuries / postmatch）")


@mcp.tool
def build_match_pack(fixture_id: str) -> dict[str, Any]:
    """按数据源组装一份标准数据包（`qxc.matchpack.v1`），供报告直出通路一次取齐一场比赛的赛前数据。

    给什么：`data` 是标准数据包——顶层字段固定（以主项目数据包为准，另加 `pack_meta` 与 `postmatch`），
    拿不到的字段保留键名、值为 null 并列入 `pack_meta.missing`；`pack_meta` 含 spec / source /
    source_plugin / fixture_id / built_at / is_full_pack / missing / notes；实体 ID（fixture_id、
    home_team_id、away_team_id、league_id、各列表的 fixture_id/opponent_id）一律带数据源前缀字符串。
    **赛前字段只含开球时刻之前可得的数据**；本场比分只出现在 `postmatch`（赛后复盘用）。
    何时会缺：fixture_id 不存在返回 `ENTITY_NOT_FOUND`；裸整数或不带前缀返回 `INVALID_ARGUMENT`；
    前缀不属于已启用数据源返回 `DATASOURCE_SOURCE_UNKNOWN`；当前没有任何可用数据源返回
    `DATASOURCE_NOT_ENABLED`；数据源不实现 get_match_pack 时门面会用基础工具兜底组装，此时
    积分榜/前瞻赛程/教练/预测首发等字段为 null（原因写进 `pack_meta.notes`）；演示源只含
    2020/21～2025/26 赛季历史场次，且不含 xG 高级指标与伤停快照。
    缺了改用：换个 fixture_id（用 list_fixtures / get_team_recent_fixtures 取真实带前缀 ID）；
    某个数据块为空时用对应细粒度工具核一遍（get_fixture_odds / get_team_squad / get_h2h）；
    报告里缺失内容一律写「暂无」，禁止凭训练知识补全，禁止把 null 写成 0。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    fid = str(fixture_id or "").strip()
    if not fid:
        return _fail(E_INVALID_ARGUMENT,
                     "传带数据源前缀的 fixture_id（如 demo:1208366）；可用 list_fixtures(date=...) "
                     "或 get_team_recent_fixtures(team_id=...) 取回真实 ID",
                     "datasource", _PACK_WHAT, "fixture_id 为空", "先取回带前缀 fixture_id 再重试")
    prefix = fid.split(":", 1)[0].strip().lower() if ":" in fid else ""
    if not prefix:
        return _fail(E_INVALID_ARGUMENT,
                     f"fixture_id 必须是带源前缀的字符串（如 demo:1208366），收到裸 ID {fid}；"
                     "先用 list_fixtures(date=...) 取回带前缀 ID",
                     "datasource", _PACK_WHAT, "fixture_id 缺少数据源前缀",
                     "改用带前缀 ID 重试；禁止自己拼前缀或跨源借用 ID")

    info = dsr.source_by_prefix(prefix)
    payload = dsr.call_tool("get_match_pack", {"fixture_id": fid})
    err = (payload.get("error") or {}) if isinstance(payload, dict) else {}

    if not err:
        raw = payload.get("data") if isinstance(payload, dict) else None
        source = str(payload.get("source") or (info or {}).get("source") or prefix)
        notes: list[str] = []
        if not isinstance(raw, dict):
            return _fail("DATASOURCE_UNAVAILABLE",
                         "数据源返回的单场包不是 JSON 对象；到「插件」页查看该插件日志，"
                         "或改用细粒度工具拼装"
                         "（get_fixture + get_team_recent_fixtures + get_h2h + get_fixture_odds）",
                         source, _PACK_WHAT, "数据源返回结构异常，无法整理成标准数据包",
                         "换用细粒度工具，禁止自行编造数据包内容")
        is_full = raw.get("pack_meta", {}).get("is_full_pack") if isinstance(raw.get("pack_meta"), dict) else None
        pack = mp.normalize_pack(raw, source=source,
                                 source_plugin=(info or {}).get("plugin_id"),
                                 fixture_id=fid, prefix=prefix, is_full_pack=is_full,
                                 notes=notes)
        return _pack_ok(pack, source, extra=_pack_summary(pack))

    # 数据源没实现该能力 → 门面用基础工具兜底组装（能取就取，取不到就 null）
    if str(err.get("type") or "") == "CAPABILITY_UNSUPPORTED":
        if not info:
            return _fail(str(err.get("type") or "CAPABILITY_UNSUPPORTED"),
                         str(err.get("fix") or "到「系统设置 → 数据源与账号」启用至少一个数据源后重试"),
                         str(payload.get("source") or "datasource"), _PACK_WHAT,
                         "该 fixture_id 的前缀没有对应的已启用数据源",
                         "启用对应数据源或换用本源 fixture_id；禁止跨源借用 ID")
        source = str(info.get("source") or info.get("plugin_id") or prefix)
        try:
            pack = mp.assemble_with_basic_tools(
                dsr.call_tool, fid, source=source, source_plugin=info.get("plugin_id"),
                prefix=prefix,
                notes=[f"数据源 {info.get('plugin_id')} 未实现 get_match_pack，"
                       "本包由门面用基础工具兜底组装（缺失字段为 null，原因见本列表）"])
        except mp.PackAssemblyError as exc:
            return _fail(exc.error_type, exc.fix, source, _PACK_WHAT,
                         f"兜底组装无法继续：{exc}",
                         "先确认该数据源能取到本场详情（get_fixture），或换用其他数据源")
        return _pack_ok(pack, source, extra=_pack_summary(pack))

    # 其余错误（ENTITY_NOT_FOUND / CLOUD_KEY_MISSING / DATASOURCE_PLUGIN_FAULTED …）原样透传
    return _fail(str(err.get("type") or "DATASOURCE_UNAVAILABLE"),
                 str(err.get("fix") or "按 ai_note 的说明处置后重试"),
                 str(payload.get("source") or "datasource"), _PACK_WHAT,
                 f"数据源拒绝了本次组装（{err.get('type') or '未给出错误码'}）",
                 "按 fix 处置后重试；缺数据时如实说明「暂无」，禁止凭训练知识补全")


def _pack_summary(pack: dict) -> str:
    """一句话汇总本次数据包（字段覆盖数、缺失数、来源、是否完整包），写进 ai_note 的「本次」。"""
    meta = pack.get("pack_meta") or {}
    total = len(mp.PACK_FIELDS)
    missing = meta.get("missing") or []
    return (f"{meta.get('source')} 组装完成：字段 {total - len(missing)}/{total} 有值，"
            f"缺失 {len(missing)} 项；is_full_pack={meta.get('is_full_pack')}")


def _pack_ok(pack: dict, source: str, extra: str = "") -> dict:
    """标准数据包成功外壳：coverage 按缺失比例给 full/partial/empty 与原因。"""
    missing = (pack.get("pack_meta") or {}).get("missing") or []
    status, reason = mp.coverage_by_missing(missing, len(mp.PACK_FIELDS))
    return _ok(pack, source,
               _PACK_WHAT,
               "缺失字段保留键名、值为 null（列在 pack_meta.missing）：xG 高级指标、技术统计明细、"
               "教练与裁判档案、预测首发与官方首发、伤停快照、积分榜、赛程前瞻等按数据源能力决定；"
               "演示源只含 2020/21～2025/26 赛季历史数据，云端包需按场计费",
               "报告里缺失内容一律写「暂无」；要核对某个块就用对应的细粒度工具"
               "（get_fixture / get_team_recent_fixtures / get_h2h / get_fixture_odds / get_team_squad）；"
               "禁止凭训练知识补全、禁止把 null 当 0",
               status=status, reason=reason, extra=extra)


# ---------------------------------------------------------------------------
# 用量账本工具（H07-A）：本地 SQLite，查询前自动增量同步会话日志
# ---------------------------------------------------------------------------

class _LedgerUnavailable(RuntimeError):
    """账本库不可用（未创建/不可读/同步失败）。"""


def _ledger_sync() -> None:
    """查询前执行一次轻量增量同步（幂等，未变更文件自动跳过）。"""
    from ledger import sync as ledger_sync

    conn = ledger_sync.get_db()
    try:
        prices = ledger_sync.load_prices(conn)
        with conn:
            for path in ledger_sync.session_files():
                ledger_sync.sync_file(conn, path, prices, full=False)
    finally:
        conn.close()


def _ledger_rows(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    """只读查询账本库；库不存在抛 `_LedgerUnavailable`（由工具转成失败外壳）。"""
    if not os.path.exists(LEDGER_DB):
        raise _LedgerUnavailable(f"账本库不存在：{LEDGER_DB}")
    conn = sqlite3.connect(LEDGER_DB)
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _ledger_call(sql: str, params: tuple, what: str, missing: str, alternative: str,
                 judge: Optional[Any] = None) -> dict:
    """账本工具统一外壳：同步 + 查询 + 失败映射（缺库与读取失败给不同错误码）。"""
    try:
        _ledger_sync()
        rows = _ledger_rows(sql, params)
    except _LedgerUnavailable as e:
        return _fail(
            E_LEDGER_MISSING,
            "在宿主环境运行 python ledger/sync.py 生成账本库，或启动工作台等账本同步任务写入后再查",
            SOURCE_LEDGER, what, missing, alternative, extra=str(e))
    except Exception as e:  # noqa: BLE001  读取/同步失败一律如实暴露，不静默返回空
        return _fail(
            E_LEDGER_UNAVAILABLE,
            "检查 ledger/usage_ledger.db 是否可读（权限/磁盘），或运行 python ledger/sync.py --full 重建",
            SOURCE_LEDGER, what, missing, alternative, extra=f"{type(e).__name__}: {e}")
    status, reason, extra = judge(rows) if judge else ("full", "", "")
    return _ok(rows, SOURCE_LEDGER, what, missing, alternative,
               status=status, reason=reason, extra=extra)


def _since_ms(days: int) -> int:
    """N 天前的 epoch 毫秒。"""
    return int((time.time() - days * 86400) * 1000)


@mcp.tool
def get_usage_summary(days: int = 7, model: Optional[str] = None) -> dict[str, Any]:
    """查询工作台模型调用用量汇总（按模型分组：调用数、各档 tokens、费用、计价状态）。

    给什么：`data[]` 每行 model、price_status、calls、input_tokens / output_tokens /
    cache_read_tokens / cache_write_tokens、cost_cny。
    何时会缺：最近 N 天没有调用记录时返回空列表；`cost_cny` 为 NULL 表示该模型价格未核实
    （price_status=no_price），**不是 0 元**；账本库未生成时返回 `LEDGER_DB_MISSING`。
    缺了改用：用 list_usage_records 看逐次流水、get_usage_by_session 看会话聚合；
    未核价的费用如实写"未核价"，禁止按训练知识报价。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    where, params = "event_time >= ?", [_since_ms(days)]
    if model:
        where += " AND model = ?"
        params.append(model)
    return _ledger_call(
        f"""SELECT model, price_status, COUNT(*) AS calls,
                   SUM(input_tokens) AS input_tokens,
                   SUM(output_tokens) AS output_tokens,
                   SUM(cache_read_tokens) AS cache_read_tokens,
                   SUM(cache_write_tokens) AS cache_write_tokens,
                   SUM(cost_cny) AS cost_cny
            FROM usage_ledger WHERE {where}
            GROUP BY model, price_status ORDER BY calls DESC""",
        tuple(params),
        "按模型分组的用量 data[]（model / price_status / calls / input_tokens / output_tokens / "
        "cache_*_tokens / cost_cny）",
        "最近 N 天没有调用记录时为空列表；cost_cny 为 NULL 表示价格未核实（不是 0 元）；"
        "账本库未生成返回 LEDGER_DB_MISSING",
        "用 list_usage_records 看逐次流水、get_usage_by_session 看会话聚合；未核价如实写「未核价」",
        judge=_judge_rows(f"最近 {days} 天没有模型调用记录（未运行引擎，或调用已超出统计窗口）"))


@mcp.tool
def list_usage_records(days: int = 1, limit: int = 20) -> dict[str, Any]:
    """查询逐次模型调用流水（最新在前），含供应商 request_id（对账依据）。

    给什么：`data[]` 每行 event_time、session_id、turn、step、provider、model、
    input_tokens / output_tokens / cache_*_tokens / total_tokens、cost_cny、price_status、request_id。
    何时会缺：最近 N 天没有调用时为空列表；单次最多 200 条（超出只返回最新部分）；
    `cost_cny` 为 NULL 表示价格未核实，不是 0 元。
    缺了改用：用 get_usage_summary 看按模型汇总、get_usage_by_session 看会话聚合；
    缺 request_id 的记录无法对账，如实说明即可，不要编造。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 200
    eff = max(1, min(int(limit or 20), cap))
    return _ledger_call(
        """SELECT event_time, session_id, turn, step, provider, model,
                  input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                  total_tokens, cost_cny, price_status, request_id
           FROM usage_ledger WHERE event_time >= ?
           ORDER BY event_time DESC LIMIT ?""",
        (_since_ms(days), eff),
        "逐次调用流水 data[]（event_time / session_id / provider / model / *_tokens / "
        "cost_cny / price_status / request_id）",
        f"最近 {days} 天没有调用记录时为空列表；单次最多 {cap} 条；"
        "cost_cny 为 NULL 表示未核价（不是 0 元）",
        "用 get_usage_summary 看按模型汇总、get_usage_by_session 看会话聚合",
        judge=_judge_rows(f"最近 {days} 天没有模型调用记录（未运行引擎或已超出统计窗口）",
                          limit=eff, cap=cap))


@mcp.tool
def get_usage_by_session(days: int = 7, limit: int = 20) -> dict[str, Any]:
    """按会话聚合用量（每个会话的调用次数、输入/输出总量、费用、起止时间）。

    给什么：`data[]` 每行 session_id、calls、first_call / last_call、input_all、output_all、cost_cny。
    何时会缺：最近 N 天没有调用记录时为空列表；单次最多 100 条；`cost_cny` 为 NULL 表示未核价。
    缺了改用：需要单次明细用 list_usage_records，需要按模型看用 get_usage_summary；
    未核价费用如实写"未核价"，禁止估算。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 100
    eff = max(1, min(int(limit or 20), cap))
    return _ledger_call(
        """SELECT session_id, COUNT(*) AS calls,
                  MIN(event_time) AS first_call, MAX(event_time) AS last_call,
                  SUM(input_tokens + cache_read_tokens + cache_write_tokens) AS input_all,
                  SUM(output_tokens) AS output_all,
                  SUM(cost_cny) AS cost_cny
           FROM usage_ledger WHERE event_time >= ?
           GROUP BY session_id ORDER BY last_call DESC LIMIT ?""",
        (_since_ms(days), eff),
        "按会话聚合的用量 data[]（session_id / calls / first_call / last_call / input_all / "
        "output_all / cost_cny）",
        f"最近 {days} 天没有调用记录时为空列表；单次最多 {cap} 条；cost_cny 为 NULL 表示未核价",
        "单次明细用 list_usage_records、按模型看用 get_usage_summary",
        judge=_judge_rows(f"最近 {days} 天没有可聚合的调用记录（未运行引擎或已超出统计窗口）",
                          limit=eff, cap=cap))


# ---------------------------------------------------------------------------
# 赛前判断冻结与赛后复盘工具（H07-C / D08）：本地 judgments.db
# 纪律：冻结取 fixture 真名（ID 驱动）；结算只按 90 分钟 FT 比分；撤回不删除。
# 实体 ID：fixture_id / league_id 一律存带源前缀的字符串（demo:1544371），
# 与门面对外口径一致；跨源同一实体的映射由 Studio 的 wb_entity_links 手工确认。
# ---------------------------------------------------------------------------

def _load_judgment_store():
    """加载判断存储模块（延迟导入，避免影响纯查询场景）。"""
    from judgments import store
    return store


# 判断存储层以 {"error": 中文} 表示业务拒绝：映射成稳定错误码 + 可执行处置
_STORE_ERROR_MAP = (
    ("已非活跃", E_JUDGMENT_NOT_ACTIVE),
    ("不存在", E_JUDGMENT_NOT_FOUND),
    ("已结算", E_JUDGMENT_SETTLED),
    ("开赛", E_FIXTURE_KICKED_OFF),
    ("状态为", E_JUDGMENT_NOT_ACTIVE),
)
_STORE_FIXES = {
    E_JUDGMENT_NOT_FOUND:
        "用 list_judgments 查真实判断 id（freeze/revise 返回的 data.id）后重试，不要凭猜的 id 反复调用",
    E_JUDGMENT_SETTLED:
        "已结算判断不可修订；如需新观点对同一场次重新 freeze_judgment，或到「复盘归档」查看结算结果",
    E_FIXTURE_KICKED_OFF:
        "冻结/修订必须早于开赛；该场已开跑，改为处理下一场，或用 judgment_review 复盘已结算记录",
    E_JUDGMENT_NOT_ACTIVE:
        "该判断已被修订或撤回（非活跃）；改对其最新版本 id 操作，历史版本只供查阅",
    E_INVALID_ARGUMENT:
        "按 direction 允许值传参（home_win / draw / away_win / home_unbeaten / away_unbeaten / "
        "over / under / custom）；over/under 必须同时给 line（大小球线）",
    E_JUDGMENT_REJECTED:
        "按存储层给出的中文原因调整参数后重试；也可用 list_judgments 确认现有记录与状态",
}


def _store_fail(message: Any, what: str, missing: str, alternative: str,
                default_type: str = E_JUDGMENT_REJECTED) -> dict:
    """判断存储层业务拒绝 → 统一失败外壳（稳定错误码 + 明确处置）。"""
    text = _sanitize(message)
    code = default_type
    for kw, mapped in _STORE_ERROR_MAP:
        if kw in text:
            code = mapped
            break
    fix = _STORE_FIXES.get(code) or _STORE_FIXES[E_JUDGMENT_REJECTED]
    return _fail(code, fix, SOURCE_JUDGMENTS, what, missing, alternative, extra=text)


def _fixture_brief(fixture_id: str) -> Optional[dict[str, Any]]:
    """取冻结判断所需的最小场次事实（名称/联赛/开赛时间戳/状态）：经数据源路由查本源真值。

    Returns:
        {fixture_id, league_id, timestamp, home_name, away_name, status_short}；查不到返回 None。
    """
    payload = dsr.call_tool("get_fixture", {"fixture_id": fixture_id})
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    row = payload.get("data")
    if not isinstance(row, dict) or not row.get("fixture_id"):
        return None
    row = _normalize_fixture(row)
    return {
        "fixture_id": str(row.get("fixture_id") or fixture_id),
        "league_id": row.get("league_id"),
        "timestamp": _parse_unix_ts(row.get("timestamp")) or _parse_unix_ts(row.get("kickoff_ts")),
        "home_name": row.get("home_team_name"),
        "away_name": row.get("away_team_name"),
        "status_short": row.get("status_short"),
    }


@mcp.tool
def freeze_judgment(
    fixture_id: str,
    direction: str,
    note: Optional[str] = None,
    line: Optional[float] = None,
    confidence: Optional[str] = None,
    method_name: Optional[str] = None,
    method_version: Optional[str] = None,
    data_snapshot: Optional[dict] = None,
    source_session_id: Optional[int] = None,
    source_message_id: Optional[int] = None,
) -> dict[str, Any]:
    """冻结一条赛前判断。冻结后不可覆盖，修改须用 revise_judgment 产生新版本。

    给什么：`data` 为新判断 id 与版本（id / fixture_id / version / parent_id / status=active）；
    冻结时自动从数据源取 fixture 真名/联赛/开赛时间，防止用名称拼接充当 ID；
    `data.fixture_id` 是带源前缀的字符串（如 demo:1544371），与数据源口径一致。
    `source_session_id` / `source_message_id` 是来源关联（从某个会话的某份报告冻出来的），
    传了就写进判断库、list_judgments 可见；手工冻结不必传。
    何时会缺：fixture_id 不存在返回 `ENTITY_NOT_FOUND`；裸整数返回 `INVALID_ARGUMENT`；
    前缀不属于任何已启用源返回 `DATASOURCE_SOURCE_UNKNOWN`；该场已完赛（FT/AET/PEN）返回
    `FIXTURE_ALREADY_FINISHED`（赛后冻结等于数据穿越，业务拒绝）；已过开赛时间返回
    `FIXTURE_KICKED_OFF`；direction 非法或 over/under 缺 line 返回 `INVALID_ARGUMENT`。
    缺了改用：已完赛改用 settle_judgments 结算既有判断、judgment_review 复盘；
    演示源里的历史赛季场次都已开赛（不能补记判断），要冻结就用当前未开赛场次。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("新冻结的判断 data（id / fixture_id / version / parent_id / status=active），"
            "同一场次可并存多条独立判断（方向 + 大小球）")
    missing = ("fixture_id 不存在 → ENTITY_NOT_FOUND；已完赛 → FIXTURE_ALREADY_FINISHED；"
               "已过开赛时间 → FIXTURE_KICKED_OFF；direction 非法或缺 line → INVALID_ARGUMENT")
    alternative = ("已完赛改用 settle_judgments 结算、judgment_review 复盘；"
                   "赛前才可冻结，不能用分析结果补记历史判断")
    fx = _fixture_brief(fixture_id)
    if not fx:
        return _fail(E_NOT_FOUND,
                     "先用 list_fixtures(date=比赛日期) 或 get_match_pack 拿到带前缀的 fixture_id"
                     "（ID 来自数据源）",
                     "datasource", what,
                     f"当前启用的数据源里没有 fixture_id={fixture_id} 的比赛，无法取真名冻结判断",
                     alternative)
    if fx["status_short"] in ("FT", "AET", "PEN"):
        return _fail(
            E_FIXTURE_FINISHED,
            "改用 settle_judgments 结算该场已有判断、judgment_review 复盘；"
            "冻结必须早于开赛，禁止赛后补记（会构成数据穿越）",
            "datasource", what,
            f"该场状态为 {fx['status_short']}（已完赛），业务拒绝冻结赛前判断",
            alternative)
    match_label = f"{fx['home_name']} vs {fx['away_name']}"
    store = _load_judgment_store()
    try:
        created = store.freeze(
            fixture_id=str(fx["fixture_id"]), direction=direction,
            match_label=match_label, league_id=fx["league_id"],
            kickoff_ts=fx["timestamp"], line=line, confidence=confidence,
            note=note, method_name=method_name, method_version=method_version,
            data_snapshot=data_snapshot,
            source_session_id=source_session_id, source_message_id=source_message_id,
        )
    except ValueError as e:
        return _store_fail(e, what, f"冻结被拒绝：{e}", alternative,
                           default_type=E_INVALID_ARGUMENT)
    if isinstance(created, dict) and created.get("error"):
        return _store_fail(created["error"], what, "冻结被判断存储层拒绝", alternative)
    snapshot_note = ("" if data_snapshot else
                     "；未提供 data_snapshot，本条按「探索分析」标记，默认不计入命中率统计")
    source_note = (f"；来源会话 {source_session_id}"
                   + (f" / 消息 {source_message_id}" if source_message_id else "")
                   if source_session_id else "")
    return _ok(created, SOURCE_JUDGMENTS, what, missing, alternative,
               extra=f"已冻结 {match_label}（{direction}）{source_note}{snapshot_note}")


@mcp.tool
def revise_judgment(judgment_id: int, direction: Optional[str] = None,
                    note: Optional[str] = None, line: Optional[float] = None,
                    confidence: Optional[str] = None) -> dict[str, Any]:
    """修订活跃判断：旧版本保留为 superseded，产生新版本。已结算判断拒绝修订。

    给什么：`data` 为新版本 id / version / parent_id / status=active（旧版本置 superseded 仍可查）。
    何时会缺：判断 id 不存在返回 `JUDGMENT_NOT_FOUND`；非活跃（已修订或撤回）返回
    `JUDGMENT_NOT_ACTIVE`；已结算返回 `JUDGMENT_ALREADY_SETTLED`；已过开赛时间返回
    `FIXTURE_KICKED_OFF`；一个字段都没传返回 `NO_CHANGES`。
    缺了改用：先用 list_judgments(status='active') 查真实 id 与状态；已结算/已开赛不能改，
    改为对下一场 freeze_judgment，或到「复盘归档」查看历史版本。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "修订后的新版本 data（id / version / parent_id / status=active；旧版本保留为 superseded）"
    missing = ("判断不存在 → JUDGMENT_NOT_FOUND；非活跃 → JUDGMENT_NOT_ACTIVE；"
               "已结算 → JUDGMENT_ALREADY_SETTLED；已开赛 → FIXTURE_KICKED_OFF；"
               "未传任何字段 → NO_CHANGES")
    alternative = ("先 list_judgments(status='active') 查真实 id；"
                   "已结算/已开赛不能修订，改为处理下一场或复盘")
    store = _load_judgment_store()
    changes = {k: v for k, v in {
        "direction": direction, "note": note, "line": line,
        "confidence": confidence,
    }.items() if v is not None}
    if not changes:
        return _fail(E_NO_CHANGES,
                     "至少传一个要改的字段（direction / note / line / confidence）；"
                     "只想看当前内容用 list_judgments",
                     SOURCE_JUDGMENTS, what, "本次调用没有提供任何修改字段，修订未执行", alternative)
    revised = store.revise(judgment_id, **changes)
    if isinstance(revised, dict) and revised.get("error"):
        return _store_fail(revised["error"], what, "修订被判断存储层拒绝", alternative)
    return _ok(revised, SOURCE_JUDGMENTS, what, missing, alternative,
               extra=f"已生成第 {revised.get('version')} 版（parent={revised.get('parent_id')}）")


@mcp.tool
def withdraw_judgment(judgment_id: int) -> dict[str, Any]:
    """撤回判断（标记 withdrawn，不删除，不参与命中率统计）。

    给什么：`data` 为 id 与 status=withdrawn（记录保留，版本链仍可查）。
    何时会缺：判断 id 不存在、或已非活跃（已撤回/已被修订取代）返回 `JUDGMENT_NOT_FOUND`
    或 `JUDGMENT_NOT_ACTIVE`，此时不做任何改动。
    缺了改用：先 list_judgments(status='active') 查真实 id；已被取代的旧版本无需撤回，
    直接对最新版本操作。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "撤回结果 data（id / status=withdrawn；记录保留可查，不参与命中率统计）"
    missing = "判断 id 不存在或已非活跃时返回 JUDGMENT_NOT_FOUND / JUDGMENT_NOT_ACTIVE，本次无改动"
    alternative = "先 list_judgments(status='active') 查真实 id；旧版本无需撤回，对最新版本操作"
    result = _load_judgment_store().withdraw(judgment_id)
    if isinstance(result, dict) and result.get("error"):
        return _store_fail(result["error"], what, "撤回被判断存储层拒绝", alternative)
    return _ok(result, SOURCE_JUDGMENTS, what, missing, alternative,
               extra=f"判断 {judgment_id} 已标记 withdrawn")


def _fixture_settle_map(fixture_ids: list) -> dict[str, dict[str, Any]]:
    """取结算所需的赛果字段（status_short + 90 分钟比分），经数据源路由按前缀查本源真值。

    结算口径固定为 90 分钟（fulltime），因此优先用源给的 fulltime_*；
    源没有 fulltime_* 时退回 home_goals/away_goals（对 FT 场次等价，AET/PEN 需源标注 fulltime）。
    """
    out: dict[str, dict[str, Any]] = {}
    for fid in fixture_ids:
        payload = dsr.call_tool("get_fixture", {"fixture_id": fid})
        if not isinstance(payload, dict) or payload.get("error"):
            continue
        row = payload.get("data")
        if not isinstance(row, dict) or not row.get("fixture_id"):
            continue
        row = _normalize_fixture(row)
        out[str(fid)] = {
            "fixture_id": str(row.get("fixture_id") or fid),
            "status_short": row.get("status_short"),
            "home_goals": row.get("home_goals"),
            "away_goals": row.get("away_goals"),
            "fulltime_home": row.get("fulltime_home", row.get("home_goals")),
            "fulltime_away": row.get("fulltime_away", row.get("away_goals")),
        }
    return out


@mcp.tool
def settle_judgments(limit: int = 50) -> dict[str, Any]:
    """批量结算：扫描已过开赛时间的未结算活跃判断，用 90 分钟比分自动结算。

    FT/AET/PEN 统一取 90 分钟（fulltime）比分；AWD/WO/延期/取消等标 void；
    custom 类型保持 pending 需人工确认。

    给什么：`data.settled`（本次结算条数）、`data.detail[]`（id / outcome / score / note，
    outcome ∈ hit/miss/push/void/pending）。
    何时会缺：没有到期的未结算判断时 `data.settled=0`（正常空跑，不是故障）；该 fixture_id
    所属数据源被停用/卸载、或比赛未完赛时查不到赛果，保持 pending；custom 类型永远等人工标记。
    缺了改用：缺赛果的场次先用 get_fixture 确认比赛状态与数据源是否启用；
    仍缺就如实说明保持 pending，禁止手工填写比分结算。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "批量结算结果 data（settled 条数 + detail[] 的 id / outcome / score / note）"
    missing = ("没有到期的未结算判断时 settled=0（正常空跑）；该 fixture_id 所属数据源被停用或"
               "比赛未完赛时查不到赛果，保持 pending；custom 类型需人工标记")
    alternative = "缺赛果先用 get_fixture 确认状态与数据源是否启用；禁止手工填写比分结算"
    store = _load_judgment_store()
    now_ts = int(time.time())
    # 直接查"已到期未结算"并按开赛时间升序：旧的 list_judgments(active,500) 会被
    # 存储层钳到 200 且按 id DESC，未来场次占满配额后老判断永远扫不到（已复现）
    todo = store.list_due_unsettled(now_ts, limit=min(limit, 200))
    if not todo:
        return _ok({"settled": 0, "detail": []}, SOURCE_JUDGMENTS, what, missing, alternative,
                   status="empty",
                   reason="没有已过开赛时间且未结算的活跃判断（正常空跑，不代表结算功能异常）")
    fixtures = _fixture_settle_map([str(j["fixture_id"]) for j in todo])
    # 非正常完赛（判负/弃权/延期/取消/中断）→ void；FT/AET/PEN 统一按 90 分钟比分结算
    void_statuses = {"PST", "CANC", "ABD", "SUSP", "INT", "AWD", "WO"}
    regulation_done = {"FT", "AET", "PEN"}
    results = []
    for j in todo:
        fx = fixtures.get(str(j["fixture_id"]))
        if not fx:
            results.append({"id": j["id"], "outcome": "pending", "note": "数据源里查不到该场比赛"})
            continue
        status = fx["status_short"]
        if status in void_statuses:
            r = store.mark_void(j["id"], "datasource", f"比赛状态 {status}")
            results.append({"id": j["id"], **r})
        elif status in regulation_done:
            # 90 分钟口径：AET/PEN 的 home_goals 含加时/点球，必须取 fulltime_*
            home, away = fx["fulltime_home"], fx["fulltime_away"]
            if home is None or away is None:
                results.append({"id": j["id"], "outcome": "pending",
                                "note": f"缺 90 分钟比分（{status}，fulltime 为空）"})
                continue
            r = store.settle_with_result(j["id"], home, away, "datasource")
            results.append({"id": j["id"], **r})
        else:
            results.append({"id": j["id"], "outcome": "pending",
                            "note": f"比赛未完赛（{status}）"})
    settled = sum(1 for r in results if r.get("outcome") in ("hit", "miss", "push", "void"))
    pending = len(results) - settled
    data = {"settled": settled, "detail": results}
    if pending:
        return _ok(data, SOURCE_JUDGMENTS, what, missing, alternative,
                   status="partial",
                   reason=f"{pending} 条仍为 pending：数据源里查不到赛果或比赛未完赛",
                   extra=f"本次结算 {settled} 条，待赛果/待人工 {pending} 条")
    return _ok(data, SOURCE_JUDGMENTS, what, missing, alternative,
               extra=f"本次结算 {settled} 条，无遗留")


@mcp.tool
def judgment_review(method_name: Optional[str] = None,
                    include_exploratory: bool = False) -> dict[str, Any]:
    """复盘统计：按方法分组的命中率（分母不含走水；撤回/被取代版本不计）。

    给什么：`data.by_method[]`（method_name / settled / hits / misses / pushes / hit_rate）、
    `data.pending_count`、`data.note`（统计口径）。
    何时会缺：还没有已结算（hit/miss/push）判断时 `by_method` 为空；缺数据快照的探索分析
    默认不参与统计；`hit_rate` 为 null 表示该组只有走水、没有可判定样本。
    缺了改用：用 list_judgments 看全部记录与状态、settle_judgments 推进未结算记录；
    样本不足时如实说明"样本太少"，禁止据此宣称方法有效。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("复盘统计 data（by_method[] 的 method_name / settled / hits / misses / pushes / "
            "hit_rate，以及 pending_count 与统计口径 note）")
    missing = "还没有已结算判断时 by_method 为空；缺数据快照的探索分析默认排除；hit_rate=null 表示只有走水"
    alternative = "用 list_judgments 看记录与状态、settle_judgments 推进结算；样本少就如实说明样本不足"
    data = _load_judgment_store().review(method_name, include_exploratory)
    by_method = data.get("by_method") if isinstance(data, dict) else None
    pending = (data.get("pending_count") or 0) if isinstance(data, dict) else 0
    if not by_method:
        return _ok(data, SOURCE_JUDGMENTS, what, missing, alternative,
                   status="empty",
                   reason="还没有已结算的判断记录（或该方法的记录都缺数据快照、被默认排除）；"
                          f"当前待结算 {pending} 条")
    return _ok(data, SOURCE_JUDGMENTS, what, missing, alternative,
               extra=f"{len(by_method)} 个方法有结算样本，待结算 {pending} 条")


@mcp.tool
def list_judgments(status: Optional[str] = None, limit: int = 50) -> dict[str, Any]:
    """列出判断记录（含版本链历史：superseded/withdrawn 均可见，冻结后永不删除）。

    给什么：`data[]` 每行 id、fixture_id（带源前缀字符串）、match_label、league_id、kickoff_ts、
    direction、line、confidence、status、outcome、result_score、version、parent_id、method_name、
    settled_at，以及来源关联 source_session_id / source_message_id（从会话报告冻结时才有，手工录入为 null）。
    何时会缺：该状态下没有记录时返回空列表；单次最多 200 条（默认 50）；
    `outcome` 为 null/pending 表示尚未结算。
    缺了改用：status 过滤太严时传 None 查全部，或提高 limit；
    要统计命中率用 judgment_review，要推进结算用 settle_judgments。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 200
    eff = max(1, min(int(limit or 20), cap))
    what = ("判断记录 data[]（id / fixture_id / match_label / kickoff_ts / direction / line / "
            "status / outcome / result_score / version / parent_id / source_session_id / source_message_id）")
    missing = (f"该状态没有记录时为空列表；单次最多 {cap} 条（默认 50）；"
               "outcome 为 null/pending 表示未结算")
    alternative = ("status 过滤过严时传 None 查全部或提高 limit；"
                   "统计用 judgment_review、结算用 settle_judgments")
    rows = _load_judgment_store().list_judgments(status, eff)
    if rows:
        reason = ""
    elif status:
        reason = f"没有 status={status} 的判断记录（确认 status 过滤与 limit 是否过严）"
    else:
        reason = "判断库里还没有任何记录（尚未冻结过判断）"
    return _ok(rows, SOURCE_JUDGMENTS, what, missing, alternative,
               status="full" if rows else "empty", reason=reason,
               extra=f"{len(rows)} 条")


# ---------------------------------------------------------------------------
# 跨模型通用联网新闻/情报检索（供所有兼容网关共享，不依赖特定大模型厂商私有搜索接口）
# ---------------------------------------------------------------------------

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_MAX_RSS_BYTES = 2 * 1024 * 1024


def _is_forbidden_ip(ip_str: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """判断 IP 地址是否属于非公网单播地址（拦截 CGNAT 100.64.0.0/10 并递归拆解 IPv6 映射/6to4/Teredo）。"""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None and _is_forbidden_ip(addr.ipv4_mapped):
            return True
        if addr.sixtofour is not None and _is_forbidden_ip(addr.sixtofour):
            return True
        if addr.teredo is not None:
            server_ip, client_ip = addr.teredo
            if _is_forbidden_ip(server_ip) or _is_forbidden_ip(client_ip):
                return True
    return not addr.is_global or addr.is_multicast


def _validate_rss_redirect_url(target_url: str) -> None:
    """校验 RSS 重定向目标：仅允许 https，且主机不得指向回环/私网/链路本地等内网地址。"""
    parsed = urllib.parse.urlsplit(target_url)
    if (parsed.scheme or "").lower() != "https":
        raise ValueError(f"RSS 拒绝重定向到非 https 协议：{parsed.scheme or '(空)'}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("RSS 拒绝重定向到含认证凭据的 URL")
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("RSS 重定向目标缺少主机名")
    low_host = host.lower().rstrip(".")
    if low_host in ("localhost", "localhost.localdomain") or low_host.endswith(".localhost"):
        raise ValueError(f"RSS 拒绝重定向到本机主机名：{host}")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        port = parsed.port or 443
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"RSS 重定向目标域名解析失败：{host}") from exc
        if not infos:
            raise ValueError(f"RSS 重定向目标域名无有效解析：{host}")
        for info in infos:
            sockaddr = info[4]
            if sockaddr and _is_forbidden_ip(str(sockaddr[0])):
                raise ValueError(f"RSS 拒绝重定向到内网/回环地址：{host}")
    else:
        if _is_forbidden_ip(host):
            raise ValueError(f"RSS 拒绝重定向到内网/回环 IP：{host}")


class _SafeRssRedirectHandler(urllib.request.HTTPRedirectHandler):
    """RSS 抓取重定向守卫：禁止重定向到非 https 或回环/私网/链路本地目标，防 SSRF。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """校验 30x 跳转目标安全性后再继续请求。"""
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_rss_redirect_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _web_search_enabled() -> bool:
    """读取工作台「系统设置 → 模型网关」的 web_search_enabled 开关（缺省或损坏时默认 True）。"""
    data_root = (os.environ.get("QXC_DATA_DIR") or "").strip() or os.path.join(HARNESS_HOME, "data")
    cfg_path = os.path.join(data_root, "config", "llm.json")
    try:
        if os.path.isfile(cfg_path):
            with open(cfg_path, encoding="utf-8") as stream:
                obj = json.load(stream)
            if isinstance(obj, dict) and "web_search_enabled" in obj:
                return bool(obj.get("web_search_enabled"))
    except Exception:  # noqa: BLE001
        pass
    return True


def _clean_html_text(raw: Any) -> str:
    """剥离 RSS 摘要中的 HTML 标签并压平空白。"""
    text = html.unescape(str(raw or ""))
    text = _HTML_TAG_RE.sub(" ", text)
    return " ".join(text.split())[:300]


def _fetch_rss_items(url: str, engine: str, limit: int, timeout: float = 8.0) -> list[dict[str, Any]]:
    """抓取并解析标准 RSS XML 列表为统一搜索结果结构（限制 2MB 上限并拦截不安全重定向）。"""
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme or "").lower() not in ("http", "https"):
        raise ValueError(f"RSS 仅支持 http/https 协议，拒绝：{parsed.scheme or '(空)'}")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; QiuXiaoCe-Studio/1.0)",
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    opener = urllib.request.build_opener(_SafeRssRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:  # noqa: S310 带重定向 SSRF 守卫与体积上限
        raw = resp.read(_MAX_RSS_BYTES + 1)
    if len(raw) > _MAX_RSS_BYTES:
        raise ValueError(f"RSS 响应体积超过上限（{_MAX_RSS_BYTES // (1024 * 1024)}MB），已中止解析")
    body = raw.decode("utf-8", errors="replace")
    root = ET.fromstring(body)
    rows: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = _clean_html_text(item.findtext("title"))
        link = str(item.findtext("link") or "").strip()
        if not title or not link:
            continue
        link_scheme = (urllib.parse.urlsplit(link).scheme or "").lower()
        if link_scheme not in ("http", "https"):
            continue
        source_el = item.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None and source_el.text else ""
        rows.append({
            "title": title,
            "url": link,
            "source_name": source_name or engine,
            "published_at": str(item.findtext("pubDate") or "").strip() or None,
            "snippet": _clean_html_text(item.findtext("description")) or title,
            "engine": engine,
        })
        if len(rows) >= limit:
            break
    return rows


@mcp.tool
def web_search(query: str, max_results: int = 8) -> dict[str, Any]:
    """联网检索公开网页与足球赛前新闻（伤停动态、记者消息、临场动态等）。

    给什么：`data.query` 与 `data.results[]`（每条含 title、url、source_name、published_at、snippet、engine）。
    何时会缺：已在「系统设置 → 模型网关」关闭联网开关时返回 `WEB_SEARCH_DISABLED`；
    检索源网络不可达时返回 `WEB_SEARCH_UNAVAILABLE`；关键词无命中时返回空数组（coverage=empty）。
    缺了改用：缩短或改用球队中文名/英文名重搜；要查详细赛程、积分榜与伤停库仍以球小策数据工具为准。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    q = " ".join(str(query or "").split()).strip()
    eff = max(1, min(int(max_results or 8), 15))
    what = "公开联网检索结果 data.results[]（title / url / source_name / published_at / snippet）"
    missing = "关闭联网开关返回 WEB_SEARCH_DISABLED；检索源不可达返回 WEB_SEARCH_UNAVAILABLE；无命中返回 empty"
    alternative = "精简关键词或换中英文队名重试；客观赛程与伤停仍优先调用数据工具核对"

    if not q:
        return _fail(E_INVALID_ARGUMENT,
                     "请传入非空的 query 搜索关键词（如球队名 + 伤停/新闻）",
                     SOURCE_WEB,
                     what, "query 为空，无法发起检索", alternative)
    if not _web_search_enabled():
        return _fail(E_WEB_SEARCH_DISABLED,
                     "到「系统设置 → 模型网关」开启「联网搜索与核实」后再使用联网检索，或改用已挂载的本地/云端数据工具",
                     SOURCE_WEB,
                     what, "当前在工作台设置中关闭了联网搜索开关", alternative)

    encoded = urllib.parse.quote(q)
    if _HAS_CJK_RE.search(q):
        primary_url = f"https://news.google.com/rss/search?q={encoded}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    else:
        primary_url = f"https://news.google.com/rss/search?q={encoded}&hl=en-US&gl=US&ceid=US:en"
    secondary_url = f"https://cn.bing.com/search?q={encoded}&format=rss"

    sources_plan = [("google_news_rss", primary_url), ("bing_rss", secondary_url)]
    results: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    ok_fetches = 0
    errors: list[str] = []

    for engine, url in sources_plan:
        if len(results) >= eff:
            break
        try:
            items = _fetch_rss_items(url, engine, eff)
            ok_fetches += 1
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{engine}: {type(exc).__name__}")
            continue
        for row in items:
            dedup = str(row.get("url") or row.get("title") or "").strip()
            if dedup and dedup in seen_keys:
                continue
            if dedup:
                seen_keys.add(dedup)
            results.append(row)
            if len(results) >= eff:
                break

    if ok_fetches == 0:
        detail = "；".join(errors) or "全部检索源请求失败"
        return _fail(E_WEB_SEARCH_UNAVAILABLE,
                     "检查本机网络或代理连通性后重试，或仅依据球小策数据工具返回的客观数据进行分析",
                     SOURCE_WEB,
                     what, f"公开检索端点当前均不可达（{detail}）", alternative)

    data = {"query": q, "results": results}
    if not results:
        return _ok(data, SOURCE_WEB, what, missing, alternative,
                   status="empty", reason=f"公开检索未命中「{q}」相关结果", extra="0 条")
    return _ok(data, SOURCE_WEB, what, missing, alternative, extra=f"返回 {len(results)} 条")


@mcp.custom_route("/internal/reset-metered-budget", methods=["POST"])
async def internal_reset_metered_budget(request):
    """内部回合重置端点：每轮对话开始由后端调用，按可选 session_id 清空计费数据源计数（不暴露为 Agent MCP 工具）。"""
    from starlette.responses import JSONResponse

    sid: Optional[int] = None
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = None
    raw_sid = (
        (body.get("session_id") if isinstance(body, dict) else None)
        or request.headers.get("x-qxc-session-id")
        or request.query_params.get("session_id")
    )
    if raw_sid is not None and str(raw_sid).strip() != "":
        try:
            sid = int(str(raw_sid).strip())
        except (ValueError, TypeError):
            sid = None
    dsr.reset_metered_budget(session_id=sid)
    return JSONResponse({"ok": True, **dsr.metered_budget_status(session_id=sid)})


@mcp.custom_route("/internal/agent-session", methods=["POST"])
async def internal_agent_session(request):
    """内部活跃深度推演会话登记端点：为无查询参数的引擎调用提供单会话兜底归因。"""
    from starlette.responses import JSONResponse

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    sid = body.get("session_id") if isinstance(body, dict) else None
    active = bool(body.get("active")) if isinstance(body, dict) else False
    if sid is not None:
        dsr.set_active_agent_session(sid, active)
    return JSONResponse({"ok": True})


_INTERNAL_TOKEN: str = ""
_ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def set_internal_token(token: str) -> None:
    """设置本机 8601 内部管理端点（/internal/*）的一次性校验令牌。"""
    global _INTERNAL_TOKEN
    _INTERNAL_TOKEN = str(token or "").strip()


def _is_allowed_local_host(host_header: str) -> bool:
    """严格校验 HTTP Host 头仅指向本机回环（防 DNS Rebinding 与异常 Host 绕过）。"""
    if not host_header or host_header.endswith(":"):
        return False
    if any(ch in host_header for ch in ("/", "\\", "?", "#", "@", " ", "\t", "\r", "\n")):
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in host_header):
        return False
    try:
        parts = urllib.parse.urlsplit(f"http://{host_header}")
        port = parts.port
    except ValueError:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if parts.path or parts.query or parts.fragment:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    hostname = (parts.hostname or "").lower()
    return hostname in _ALLOWED_LOCAL_HOSTS


async def _send_forbidden_json(send, detail: str) -> None:
    """发送 403 JSON 拒绝响应（纯 ASGI，不依赖外层框架）。"""
    body = json.dumps(
        {"ok": False, "error": "FORBIDDEN", "detail": detail},
        ensure_ascii=False,
    ).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": 403,
        "headers": [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
    })
    await send({
        "type": "http.response.body",
        "body": body,
        "more_body": False,
    })


def wrap_http_app(app):
    """用严格本地安全中间件包装 FastMCP ASGI 应用（防 CSRF / DNS Rebinding 并保护 /internal/*）。"""
    async def _guarded_app(scope, receive, send):
        scope_type = scope.get("type")
        if scope_type not in ("http", "websocket"):
            return await app(scope, receive, send)

        raw_headers = scope.get("headers") or ()
        hosts = [v.decode("latin-1") for k, v in raw_headers if k.lower() == b"host"]
        origins = [v.decode("latin-1") for k, v in raw_headers if k.lower() == b"origin"]
        sec_fetch_sites = [
            v.decode("latin-1").strip().lower()
            for k, v in raw_headers
            if k.lower() == b"sec-fetch-site"
        ]

        reject_reason = ""
        if len(hosts) != 1 or not _is_allowed_local_host(hosts[0]):
            reject_reason = "非法或缺失 Host 请求头，仅允许本机回环访问"
        elif origins:
            reject_reason = "拒绝携带 Origin 头的浏览器跨域请求"
        elif any(val != "none" for val in sec_fetch_sites):
            reject_reason = "拒绝非直连的浏览器上下文请求（Sec-Fetch-Site）"
        else:
            path = str(scope.get("path") or "")
            if path == "/internal" or path.startswith("/internal/"):
                internal_flags = [
                    v.decode("latin-1").strip()
                    for k, v in raw_headers
                    if k.lower() == b"x-qxc-internal"
                ]
                if len(internal_flags) != 1 or internal_flags[0] != "1":
                    reject_reason = "内部端点缺少有效的 X-Qxc-Internal 请求头"
                elif not _INTERNAL_TOKEN:
                    reject_reason = "内部端点校验令牌未初始化，拒绝访问"
                else:
                    tokens = [
                        v.decode("latin-1").strip()
                        for k, v in raw_headers
                        if k.lower() == b"x-qxc-mcp-token"
                    ]
                    if len(tokens) != 1 or not hmac.compare_digest(tokens[0], _INTERNAL_TOKEN):
                        reject_reason = "内部端点校验令牌无效或缺失"

        if reject_reason:
            if scope_type == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return None
            await _send_forbidden_json(send, reject_reason)
            return None

        return await app(scope, receive, send)

    return _guarded_app


if __name__ == "__main__":
    # streamable-http 传输，供 Harness mcp-client 接入；数据源插件由本门面以 stdio 子进程调用
    import uvicorn

    try:
        uvicorn.run(
            wrap_http_app(mcp.http_app(path="/mcp", transport="http")),
            host="127.0.0.1",
            port=8601,
        )
    finally:
        dsr.shutdown()
