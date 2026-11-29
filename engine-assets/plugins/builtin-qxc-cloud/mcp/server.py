"""
球小策 Studio 内置数据源插件：球小策云端（qxc_cloud，开放平台，按账号点数计费）。

所属：engine-assets/plugins/builtin-qxc-cloud/mcp/server.py（随发行版分发的内置插件）。
职责：按 qxc.datasource.v1 标准接口，把球小策开放平台 API（www.qiuxiaoce.com/wp-json/abv2-creator/v1）
归一化成 16 个数据工具（含单场标准数据包 get_match_pack 与 0 点数免费的积分榜/射手榜/助攻榜；
单日 <=60 场赛程优先走免费 public/today-fixtures 接口），供 football-data 门面路由调用。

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

import ipaddress
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastmcp import FastMCP

_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_PLUGIN_DIR)))
if _REPO_ROOT and os.path.isfile(os.path.join(_REPO_ROOT, "qxc_football_store.py")) and _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
try:
    import qxc_football_store as _fb_store
except Exception:  # noqa: BLE001
    _fb_store = None

SOURCE = "qxc_cloud"
PREFIX = "qxc:"
SPEC_VERSION = "qxc.datasource.v1"

DEFAULT_BASE = "https://www.qiuxiaoce.com/wp-json/abv2-creator/v1"
_API_BASE_SUFFIX = "/wp-json/abv2-creator/v1"
_HOST_LABEL_RE = re.compile(r"\A(?!-)[a-z0-9-]{1,63}(?<!-)\Z")
_TIMEOUT = 60
_UA = "qxc-workbench/1.0"
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_ENTITY_REST_RE = re.compile(r"\A[A-Za-z0-9_-]{1,64}\Z")
_STDLIB_URLOPEN = urllib.request.urlopen

mcp = FastMCP("qxc-datasource-qxc-cloud")

REQUIRED_TOOLS = [
    "ds_capabilities", "search_teams", "get_team", "search_leagues", "list_fixtures",
    "get_fixture", "get_team_recent_fixtures", "get_h2h",
]
OPTIONAL_TOOLS = [
    "get_team_injuries", "get_team_squad", "get_fixture_odds",
    "get_odds_movements", "get_match_pack",
    "get_standings", "get_league_topscorers", "get_league_topassists",
]
UNSUPPORTED_TOOLS: list[str] = []
# 开放平台 FREE_ROUTES（0 点数消费）：供门面单轮计费熔断器豁免，避免免费查榜误耗配额
FREE_TOOLS = [
    "ds_capabilities", "search_teams", "search_leagues",
    "get_standings", "get_league_topscorers", "get_league_topassists",
]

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


def _quote_seg(value: Any) -> str:
    """对 REST 路径段做严格 URL 编码，防止路径穿越或参数注入。"""
    return urllib.parse.quote(str(value), safe="")


def _strip(entity_id: Any, kind: str = "实体") -> str:
    """把带前缀的实体 ID 还原成开放平台的裸 ID（只接受 qxc: 前缀且裸 ID 严格匹配 [A-Za-z0-9_-]{1,64}）。"""
    text = str(entity_id or "")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise _BadId(f"{kind} ID 包含非法控制字符")
    raw = text.strip()
    if not raw:
        raise _BadId(f"{kind} ID 不能为空")
    if ":" not in raw:
        raise _BadId(f"{kind} ID 必须是带前缀的字符串（如 {PREFIX}12345），收到的是裸 ID {raw}")
    prefix, _, rest = raw.partition(":")
    if prefix.strip().lower() != "qxc":
        raise _BadId(f"{kind} ID 的前缀应为 {PREFIX}，实际是 {prefix}:")
    if not rest:
        raise _BadId(f"{kind} ID 缺少数值部分")
    if not _ENTITY_REST_RE.fullmatch(rest):
        raise _BadId(f"{kind} ID 仅允许 1-64 位字母、数字、下划线或连字符，已拒绝非法值")
    return rest


def _pub(short_id: Any) -> Optional[str]:
    """裸 ID → 对外带前缀 ID（空值保持 None）。"""
    if short_id is None or str(short_id).strip() == "":
        return None
    text = str(short_id).strip()
    return text if text.startswith(PREFIX) else f"{PREFIX}{text}"


# --- 凭据（只读 B 类凭据文件，不写不缓存） -------------------------------------------
def _data_root() -> str:
    """运行期数据根路径（由可信宿主环境显式传入 QXC_DATA_DIR）。"""
    return (os.environ.get("QXC_DATA_DIR") or "").strip()


def _credential_file() -> str:
    """运行期凭据文件路径：`<QXC_DATA_DIR>/config/credentials.env`。"""
    root = _data_root()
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


def _validate_trusted_https_base(raw_url: Any, *, ensure_api_suffix: bool = False) -> str:
    """校验并规范化开放平台动态基址：仅接受合法公网域名 https:// 地址，拦截 HTTP、内网主机与裸 IP。"""
    if not isinstance(raw_url, str):
        return ""
    cleaned = raw_url.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return ""
    try:
        parts = urllib.parse.urlsplit(cleaned)
        port = parts.port
    except ValueError:
        return ""
    if (parts.scheme or "").lower() != "https":
        return ""
    if parts.username is not None or parts.password is not None:
        return ""
    if parts.query or parts.fragment:
        return ""
    if port is not None and not (1 <= port <= 65535):
        return ""
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        return ""
    if host in ("localhost", "localhost.localdomain") or host.endswith(
        (".localhost", ".local", ".internal", ".lan", ".home.arpa")
    ):
        return ""
    # 拒绝任何 IPv4 / IPv6 字面量（开放平台正式与灾备域名均使用公网域名，彻底阻断内网/CGNAT/回环 IP）
    try:
        ipaddress.ip_address(host)
        return ""
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2 or not all(_HOST_LABEL_RE.fullmatch(lbl) for lbl in labels):
        return ""
    netloc = f"{host}:{port}" if port is not None else host
    path = (parts.path or "").rstrip("/")
    if ensure_api_suffix and not path:
        path = _API_BASE_SUFFIX
    return urllib.parse.urlunsplit(("https", netloc, path, "", ""))


def _extract_open_platform_candidates(state: Any) -> list[str]:
    """从 endpoints.json 解析 open_platform 候选列表（兼容 preferred、endpoints.open_platform 与顶层 open_platform）。"""
    if not isinstance(state, dict):
        return []
    candidates: list[str] = []
    endpoints_map = state.get("endpoints")
    raw_block = endpoints_map.get("open_platform") if isinstance(endpoints_map, dict) else None
    top_block = state.get("open_platform")

    pool: list[str] = []
    for block in (raw_block, top_block):
        if isinstance(block, str) and block.strip():
            pool.append(block.strip())
        elif isinstance(block, list):
            for item in block:
                if isinstance(item, str) and item.strip():
                    pool.append(item.strip())

    pref_map = state.get("preferred")
    pref = pref_map.get("open_platform") if isinstance(pref_map, dict) else None
    if isinstance(pref, str) and pref.strip():
        pref_clean = pref.strip()
        if not pool or pref_clean in pool or pref_clean.rstrip("/") in {u.rstrip("/") for u in pool}:
            candidates.append(pref_clean)
    for item in pool:
        if item not in candidates:
            candidates.append(item)
    return candidates


def _dynamic_api_base() -> str:
    """按优先级解析动态开放平台基址：endpoints.json -> creator_key.json -> DEFAULT_BASE。"""
    root = _data_root()
    if not root:
        return DEFAULT_BASE

    endpoints_path = os.path.join(root, "config", "endpoints.json")
    if os.path.isfile(endpoints_path):
        try:
            with open(endpoints_path, encoding="utf-8") as stream:
                ep_state = json.load(stream)
        except (OSError, ValueError):
            ep_state = None
        for cand in _extract_open_platform_candidates(ep_state):
            valid = _validate_trusted_https_base(cand, ensure_api_suffix=True)
            if valid:
                return valid

    creator_path = os.path.join(root, "auth", "creator_key.json")
    if os.path.isfile(creator_path):
        try:
            with open(creator_path, encoding="utf-8") as stream:
                ck_state = json.load(stream)
        except (OSError, ValueError):
            ck_state = None
        if isinstance(ck_state, dict):
            valid = _validate_trusted_https_base(ck_state.get("api_base"), ensure_api_suffix=True)
            if valid:
                return valid

    return DEFAULT_BASE


def _credentials() -> tuple[str, str]:
    """开放平台基址与账号数据密钥（显式合法 https QXC_CLOUD_API_BASE 优先，否则按受信任动态基址回退）。"""
    explicit_raw = _read_credential("QXC_CLOUD_API_BASE")
    explicit_valid = _validate_trusted_https_base(explicit_raw, ensure_api_suffix=False) if explicit_raw else ""
    base = explicit_valid or _dynamic_api_base()
    return base, _read_credential("QXC_CLOUD_API_KEY")


class CloudError(RuntimeError):
    """云端错误（缺密钥 / 球小策开放平台拒绝 / 网络异常 / 实体不存在），带稳定错误码与处置。"""

    def __init__(self, message: str, code: str = E_UNREACHABLE, fix: str = "") -> None:
        """记录中文结论、稳定错误码与处置建议。"""
        super().__init__(message)
        self.code = code
        self.fix = fix or ("到「系统设置 → 系统自检」查看开放平台连通性，"
                           "或到「系统设置 → 数据源与账号」改用其他数据源继续研究")


_BILLING_LOCAL = threading.local()


def _endpoint_unit_price(path: str) -> int:
    """按开放平台公开价目表推导端点基础单价（无响应头/billing 字段时兜底核算）。"""
    clean = "/" + path.lstrip("/").split("?", 1)[0]
    if clean in ("/public/today-fixtures", "/teams", "/leagues", "/standings", "/quota", "/me", "/balance"):
        return 0
    if clean.endswith("/topscorers") or clean.endswith("/topassists"):
        return 0
    if clean == "/fixtures" or (clean.startswith("/fixtures/") and clean.count("/") == 2):
        return 2
    if clean.startswith("/teams/") and clean.count("/") == 2:
        return 2
    if clean.endswith("/squad"):
        return 3
    if clean.startswith("/match-pack/"):
        return 50
    if any(clean.endswith(sfx) for sfx in ("/form", "/injuries", "/quotes", "/quotes/history")) or clean == "/h2h":
        return 5
    return 2


def _parse_int_header(headers: Any, name: str) -> Optional[int]:
    """安全解析 HTTP 响应头中的整数点数，不存在或非数字返回 None。"""
    if headers is None:
        return None
    try:
        raw = headers.get(name)
    except Exception:  # noqa: BLE001
        raw = None
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return max(0, int(float(str(raw).strip())))
    except (ValueError, TypeError):
        return None


def _record_http_billing(entry: dict[str, Any]) -> None:
    """把单次开放平台 HTTP 请求的计费信息追加到当前工具调用的线程局部列表。"""
    calls = getattr(_BILLING_LOCAL, "calls", None)
    if isinstance(calls, list):
        calls.append(entry)


def _extract_http_billing(path: str, headers: Any, payload: Any) -> dict[str, Any]:
    """从开放平台响应头与 JSON billing 字段提取本次 HTTP 请求的真实点数与口径。"""
    clean_ep = path.lstrip("/").split("?", 1)[0]
    base_price = _endpoint_unit_price(clean_ep)
    hdr_charged = _parse_int_header(headers, "X-Credits-Charged")
    hdr_refunded = _parse_int_header(headers, "X-Credits-Refunded")
    hdr_dedup = str((headers.get("X-Dedup-Hit") if headers else "") or "").strip() in ("1", "true", "True")
    hdr_waived = str((headers.get("X-Credits-Waived") if headers else "") or "").strip()

    billing_obj: dict[str, Any] = {}
    if isinstance(payload, dict):
        meta = payload.get("meta")
        if isinstance(meta, dict) and isinstance(meta.get("billing"), dict):
            billing_obj = meta["billing"]
        elif isinstance(payload.get("billing"), dict):
            billing_obj = payload["billing"]

    body_charged = billing_obj.get("charged")
    body_rule = str(billing_obj.get("rule") or "").strip()
    body_refunded = isinstance(payload, dict) and bool(payload.get("credits_refunded"))

    if hdr_refunded is not None or body_refunded:
        return {
            "endpoint": clean_ep,
            "credits_charged": 0,
            "dedup_hit": hdr_dedup,
            "refunded": True,
            "exact": True,
            "billing_rule": "refunded",
        }
    if hdr_charged is not None:
        if hdr_dedup and hdr_charged == 0:
            rule = "server_dedup"
        elif hdr_waived and hdr_charged == 0:
            rule = "bulk_purchased"
        else:
            rule = body_rule or (
                "free_endpoint" if hdr_charged == 0 and base_price == 0 else (
                    "repeat_half" if clean_ep.startswith("match-pack/") and 0 < hdr_charged < 50 else (
                        "daily_cap" if clean_ep.startswith("match-pack/") and hdr_charged == 0 else (
                            "first_fetch" if clean_ep.startswith("match-pack/") and hdr_charged == 50 else "server_reported"
                        )
                    )
                )
            )
        return {
            "endpoint": clean_ep,
            "credits_charged": hdr_charged,
            "dedup_hit": hdr_dedup,
            "refunded": False,
            "exact": True,
            "billing_rule": rule,
        }
    if body_charged is not None and not isinstance(body_charged, bool):
        try:
            charged_val = max(0, int(body_charged))
            return {
                "endpoint": clean_ep,
                "credits_charged": charged_val,
                "dedup_hit": hdr_dedup,
                "refunded": False,
                "exact": True,
                "billing_rule": body_rule or "server_reported",
            }
        except (ValueError, TypeError):
            pass
    if hdr_dedup:
        return {
            "endpoint": clean_ep,
            "credits_charged": 0,
            "dedup_hit": True,
            "refunded": False,
            "exact": True,
            "billing_rule": "server_dedup",
        }
    if hdr_waived:
        return {
            "endpoint": clean_ep,
            "credits_charged": 0,
            "dedup_hit": False,
            "refunded": False,
            "exact": True,
            "billing_rule": "bulk_purchased",
        }
    if base_price == 0:
        return {
            "endpoint": clean_ep,
            "credits_charged": 0,
            "dedup_hit": False,
            "refunded": False,
            "exact": True,
            "billing_rule": "free_endpoint",
        }
    return {
        "endpoint": clean_ep,
        "credits_charged": base_price,
        "dedup_hit": False,
        "refunded": False,
        "exact": False,
        "billing_rule": "standard_price",
    }


def _aggregate_http_billing(calls: list[dict[str, Any]], fallback_endpoint: str) -> dict[str, Any]:
    """汇总一次工具调用期间产生的多次开放平台 HTTP 请求计费明细。"""
    if not calls:
        return {
            "endpoint": fallback_endpoint,
            "credits_charged": 0,
            "credits_saved": 0,
            "cache_hit": False,
            "dedup_hit": False,
            "refunded": False,
            "exact": True,
            "billing_rule": "http_error",
            "http_calls": 0,
        }
    total_charged = sum(int(c.get("credits_charged") or 0) for c in calls)
    any_dedup = any(bool(c.get("dedup_hit")) for c in calls)
    all_refunded = all(bool(c.get("refunded")) for c in calls)
    exact = all(bool(c.get("exact", True)) for c in calls)
    endpoints = []
    for c in calls:
        ep = str(c.get("endpoint") or "")
        if ep and ep not in endpoints:
            endpoints.append(ep)
    primary = max(calls, key=lambda c: int(c.get("credits_charged") or 0))
    return {
        "endpoint": ",".join(endpoints) or fallback_endpoint,
        "credits_charged": total_charged,
        "credits_saved": 0,
        "cache_hit": False,
        "dedup_hit": any_dedup and total_charged == 0,
        "refunded": all_refunded and total_charged == 0,
        "exact": exact,
        "billing_rule": str(primary.get("billing_rule") or "standard_price"),
        "http_calls": len(calls),
    }


def _origin_key(parts: urllib.parse.SplitResult) -> tuple[str, str, int]:
    """提取 URL 的规范同源三元组 (scheme, hostname, port)。"""
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    if port is None:
        port = 443 if scheme == "https" else (80 if scheme == "http" else -1)
    return (scheme, host, port)


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """同源重定向守卫：拒绝跨 (scheme, netloc) 重定向与 https→http 降级，防止 X-API-Key 外泄。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """校验重定向目标与原请求严格同源且不降级后才放行。"""
        orig = urllib.parse.urlsplit(req.full_url)
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        target = urllib.parse.urlsplit(resolved)
        orig_scheme = (orig.scheme or "").lower()
        target_scheme = (target.scheme or "").lower()
        if target_scheme not in ("http", "https"):
            raise CloudError("开放平台重定向到非 HTTP(S) 协议，已拒绝继续请求", code=E_UNREACHABLE)
        if orig_scheme == "https" and target_scheme != "https":
            raise CloudError("开放平台尝试从 HTTPS 降级重定向到 HTTP，已拒绝转发认证头", code=E_UNREACHABLE)
        if target.username is not None or target.password is not None:
            raise CloudError("开放平台重定向目标含认证凭据，已拒绝继续请求", code=E_UNREACHABLE)
        if not (target.hostname or "").strip():
            raise CloudError("开放平台重定向目标缺少主机名，已拒绝继续请求", code=E_UNREACHABLE)
        if (orig_scheme, (orig.netloc or "").lower()) != (target_scheme, (target.netloc or "").lower()):
            if _origin_key(orig) != _origin_key(target):
                raise CloudError("开放平台尝试跨站重定向，已拒绝转发 X-API-Key", code=E_UNREACHABLE)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


_CLOUD_OPENER = urllib.request.build_opener(_SameOriginRedirectHandler())


def _read_bounded(resp: Any, limit: int) -> bytes:
    """带体积上限读取 HTTP 响应体（兼容无参测试替身对象，超限统一抛 CloudError）。"""
    try:
        raw = resp.read(limit + 1)
    except TypeError:
        raw = resp.read()
    if len(raw) > limit:
        raise CloudError(
            f"开放平台响应体积超过上限（{max(1, limit // (1024 * 1024))}MB），已中止读取",
            code=E_UNREACHABLE,
        )
    return raw


def _get(path: str, **query: Any) -> Any:
    """GET 开放平台接口，返回解析后的 JSON（失败抛 CloudError），并记录本次请求的计费事实。"""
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
    # 默认使用带同源重定向守卫的专用 opener；若单元测试显式 mock 了 urllib.request.urlopen 则兼容该替身
    open_fn = _CLOUD_OPENER.open if urllib.request.urlopen is _STDLIB_URLOPEN else urllib.request.urlopen
    try:
        with open_fn(req, timeout=_TIMEOUT) as resp:  # noqa: S310 固定球小策开放平台域名 + 同源重定向守卫
            raw_bytes = _read_bounded(resp, _MAX_RESPONSE_BYTES)
            data = json.loads(raw_bytes.decode("utf-8"))
            resp_headers = resp.headers
    except urllib.error.HTTPError as exc:
        refunded = _parse_int_header(getattr(exc, "headers", None), "X-Credits-Refunded") is not None
        _record_http_billing({
            "endpoint": path.lstrip("/").split("?", 1)[0],
            "credits_charged": 0,
            "dedup_hit": False,
            "refunded": refunded,
            "exact": True,
            "billing_rule": "refunded" if refunded else "http_error",
        })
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
                raw_body = exc.read(65536).decode("utf-8", errors="replace").strip()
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
    except CloudError:
        _record_http_billing({
            "endpoint": path.lstrip("/").split("?", 1)[0],
            "credits_charged": 0,
            "dedup_hit": False,
            "refunded": False,
            "exact": True,
            "billing_rule": "http_error",
        })
        raise
    except Exception as exc:  # noqa: BLE001
        _record_http_billing({
            "endpoint": path.lstrip("/").split("?", 1)[0],
            "credits_charged": 0,
            "dedup_hit": False,
            "refunded": False,
            "exact": True,
            "billing_rule": "http_error",
        })
        raise CloudError(f"连接开放平台失败：{type(exc).__name__}", code=E_UNREACHABLE,
                         fix="检查本机网络/代理后重试；无法连通时改用其他数据源继续研究") from exc
    if isinstance(data, dict) and data.get("success") is False:
        _record_http_billing({
            "endpoint": path.lstrip("/").split("?", 1)[0],
            "credits_charged": 0,
            "dedup_hit": False,
            "refunded": bool(data.get("credits_refunded")),
            "exact": True,
            "billing_rule": "refunded" if data.get("credits_refunded") else "http_error",
        })
        raise CloudError(str(data.get("message") or data.get("error") or "接口返回失败"),
                         code=E_REJECTED,
                         fix="按返回的中文原因调整查询条件后重试；持续被拒时到「系统设置 → 系统自检」"
                             "查看开放平台状态")
    _record_http_billing(_extract_http_billing(path, resp_headers, data))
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


def _cache_active() -> bool:
    """仅当标准库模块可用且运行环境显式声明数据根 QXC_DATA_DIR 时启用 Read-Through 缓存。"""
    return _fb_store is not None and bool((os.environ.get("QXC_DATA_DIR") or "").strip())


def _cloud_guard(what: str, missing: str, alternative: str, fn, judge=None) -> dict:
    """云端调用统一包装：CloudError → 失败外壳；成功时按 judge 计算覆盖度。"""
    try:
        data = fn()
    except CloudError as exc:
        return _fail(exc.code, exc.fix, what, missing, alternative, extra=f"云端返回：{exc}")
    status, reason, extra = judge(data) if judge else ("full", "", "")
    return _ok(data, what, missing, alternative, status=status, reason=reason, extra=extra)


def _cached_guard(
    cache_key: str,
    data_type: Any,
    what: str,
    missing: str,
    alternative: str,
    fn,
    *,
    judge=None,
    force_refresh: bool = False,
    credit_cost: int = 0,
    persist_fn=None,
    should_cache=None,
    view_fn=None,
) -> dict:
    """带本地标准库 Read-Through 缓存的云端调用包装，并附加内部 _billing 计费元数据供门面落账。"""
    active = _cache_active()
    ep_hint = cache_key.split(":", 1)[0]
    if active and not force_refresh:
        try:
            hit = _fb_store.get_cache(cache_key)
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"[{SOURCE}] 读取本地缓存异常（回退实时接口）：{exc}\n")
            hit = None
        if hit is not None:
            raw_data = hit["payload"]
            data = view_fn(raw_data) if view_fn is not None else raw_data
            status, reason, extra = judge(raw_data) if judge else ("full", "", "")
            ts_text = datetime.fromtimestamp(int(hit["fetched_at"]), timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
            cache_note = f"命中本地标准库缓存（0 点数，抓取于 {ts_text}）"
            merged_extra = f"{extra}；{cache_note}" if extra else cache_note
            env = _ok(data, what, missing, alternative, status=status, reason=reason, extra=merged_extra)
            env["_cache"] = {
                "hit": True,
                "data_type": hit["data_type"],
                "fetched_at": hit["fetched_at"],
                "is_permanent": hit["is_permanent"],
            }
            env["_billing"] = {
                "endpoint": ep_hint,
                "credits_charged": 0,
                "credits_saved": max(0, int(credit_cost or 0)),
                "cache_hit": True,
                "dedup_hit": False,
                "refunded": False,
                "exact": True,
                "billing_rule": "cache_hit",
                "http_calls": 0,
            }
            return env

    prev_calls = getattr(_BILLING_LOCAL, "calls", None)
    cur_calls: list[dict[str, Any]] = []
    _BILLING_LOCAL.calls = cur_calls
    try:
        try:
            raw_data = fn()
        except CloudError as exc:
            env = _fail(exc.code, exc.fix, what, missing, alternative, extra=f"云端返回：{exc}")
            env["_billing"] = _aggregate_http_billing(cur_calls, ep_hint)
            return env
    finally:
        _BILLING_LOCAL.calls = prev_calls

    billing_info = _aggregate_http_billing(cur_calls, ep_hint)
    dtype = str(data_type(raw_data) if callable(data_type) else data_type)
    allow_cache = True if should_cache is None else bool(should_cache(raw_data))
    cached_ok = False
    if active and allow_cache:
        try:
            _fb_store.set_cache(cache_key, dtype, "qxc", raw_data, credit_cost=credit_cost)
            if persist_fn is not None:
                persist_fn(raw_data)
            cached_ok = True
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"[{SOURCE}] 写入本地标准库异常（不影响返回）：{exc}\n")

    data = view_fn(raw_data) if view_fn is not None else raw_data
    status, reason, extra = judge(raw_data) if judge else ("full", "", "")
    env = _ok(data, what, missing, alternative, status=status, reason=reason, extra=extra)
    if active:
        env["_cache"] = {"hit": False, "data_type": dtype, "cached": cached_ok}
    env["_billing"] = billing_info
    return env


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
    payload = _data(_get(f"teams/{_quote_seg(team_id)}"))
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
        "home_team_name": row.get("home_team_en") or row.get("home_team_name"),
        "home_zh": row.get("home_team_name"),
        "away_team_id": _pub(row.get("away_team_id")),
        "away_team_name": row.get("away_team_en") or row.get("away_team_name"),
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
                   limit: int, team_id: Optional[str] = None) -> tuple[list[dict[str, Any]], Optional[int]]:
    """按日期查赛程：未按联赛/球队过滤且单日 <=60 场走免费 public/today-fixtures；带过滤或超 60 场走服务端 SQL 过滤的计费 /fixtures。"""
    want = max(1, min(int(limit), 500))
    collected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    total: Optional[int] = None

    # 1. 未按联赛/球队过滤时优先走免费公共赛程接口（limit 1-60，服务端 0 点数计费）；
    #    带 league_id/team_id 时跳过 public/today-fixtures，改走服务端 SQL WHERE 先过滤再分页的 /fixtures，
    #    防止高并发比赛日（>200 场）在公共接口 LIMIT 200 截断后才做联赛过滤而漏掉晚场赛事。
    if date and not league_id and not team_id:
        pub_limit = min(want, 60)
        try:
            pub_payload = _get("public/today-fixtures", date=date, league=league_id, limit=pub_limit)
        except CloudError as exc:
            # 仅兼容未升级旧镜像尚未部署 /public/today-fixtures 的 404 场景；鉴权/限流/参数错直接上抛
            if "HTTP 404" not in str(exc):
                raise
        else:
            raw_total = pub_payload.get("total")
            if isinstance(raw_total, int):
                total = raw_total
            for row in (pub_payload.get("data") or []):
                item = _fixture_summary(row)
                fid = str(item.get("fixture_id") or "")
                if fid and fid in seen_ids:
                    continue
                if fid:
                    seen_ids.add(fid)
                collected.append(item)
                if len(collected) >= want:
                    break
            # 请求量 <=60、或已知当日总数已取全（<=60），直接走免费通道返回，绝不触发计费 /fixtures
            if (
                want <= 60
                or (isinstance(total, int) and total <= len(collected))
                or (total is None and len(collected) < 60)
            ):
                return collected[:want], total
            # 需要且确认当日超过 60 场：清空并用游标接口从头分页，避免缺少 next_cursor 造成偏移错乱
            collected = []
            seen_ids = set()
            total = None

    # 2. 超 60 场或公共接口 404 时：按 next_cursor 自动翻页计费 /fixtures（每页严格 <=50，最多 10 页覆盖 500 场）
    page_cap = 50
    max_pages = 10
    seen_cursors: set[str] = set()
    cursor: Optional[str] = None

    for _ in range(max_pages):
        remaining = want - len(collected)
        if remaining <= 0:
            break
        page_limit = min(remaining, page_cap)
        query: dict[str, Any] = {"date": date, "league": league_id, "team": team_id, "limit": page_limit}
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
    payload = _data(_get(f"fixtures/{_quote_seg(fixture_id)}"))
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
    payload = _get(f"teams/{_quote_seg(team_id)}/form", last=min(limit, 20))
    team = payload.get("team") or {}
    tname = team.get("name_en") or team.get("name")
    tzh = team.get("name_zh")
    matches = (payload.get("data") or {}).get("matches") or []
    out: list[dict[str, Any]] = []
    for row in matches:
        is_home = bool(row.get("is_home"))
        opp = row.get("opponent")
        opp_id = row.get("opponent_id") or row.get("opponent_team_id")
        gf, ga = row.get("goals_for"), row.get("goals_against")
        out.append({
            "fixture_id": _pub(row.get("fixture_id")),
            "date": row.get("date"),
            "kickoff_ts": row.get("date"),
            "status": "finished",
            "status_short": "FT",
            "league_id": _pub(row.get("league_id")) if row.get("league_id") is not None else None,
            "league_name": row.get("league_name"),
            "league_zh": row.get("league_name"),
            "home_team_id": _pub(team_id) if is_home else (_pub(opp_id) if opp_id is not None else None),
            "home_team_name": tname if is_home else opp,
            "home_zh": tzh if is_home else opp,
            "away_team_id": (_pub(opp_id) if opp_id is not None else None) if is_home else _pub(team_id),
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
    team_a_id_raw = str(home.get("team_id") or team_a)
    team_a_names = {str(n).strip().lower() for n in (home.get("name"), home.get("name_en"), home.get("name_zh")) if n}
    calc_games = calc_a_wins = calc_draws = calc_b_wins = calc_ga = calc_gb = 0
    calc_btts = calc_over25 = calc_under25 = 0
    for row in matches:
        hg, ag = row.get("home_goals"), row.get("away_goals")
        if not isinstance(hg, int) or isinstance(hg, bool) or not isinstance(ag, int) or isinstance(ag, bool):
            continue
        row_hid = str(row.get("home_team_id")) if row.get("home_team_id") is not None else ""
        row_aid = str(row.get("away_team_id")) if row.get("away_team_id") is not None else ""
        row_hname = str(row.get("home_team") or "").strip().lower()
        row_aname = str(row.get("away_team") or "").strip().lower()
        if row_hid == team_a_id_raw or (not row_hid and row_hname in team_a_names):
            ga_m, gb_m = hg, ag
        elif row_aid == team_a_id_raw or (not row_aid and row_aname in team_a_names):
            ga_m, gb_m = ag, hg
        else:
            continue
        calc_games += 1
        calc_ga += ga_m
        calc_gb += gb_m
        if ga_m > gb_m:
            calc_a_wins += 1
        elif ga_m == gb_m:
            calc_draws += 1
        else:
            calc_b_wins += 1
        if ga_m > 0 and gb_m > 0:
            calc_btts += 1
        if (ga_m + gb_m) > 2:
            calc_over25 += 1
        else:
            calc_under25 += 1

    up_games = summary.get("games")
    up_w, up_d, up_l = summary.get("home_wins"), summary.get("draws"), summary.get("away_wins")
    up_ga, up_gb = summary.get("goals_home"), summary.get("goals_away")
    # 上游 summary 与逐场 matches 明显自相矛盾时，由 matches 重算自洽汇总
    contradictory = calc_games > 0 and (
        up_games != calc_games
        or (up_ga in (None, 0) and up_gb in (None, 0) and (calc_ga + calc_gb) > 0)
        or any(x is None for x in (up_w, up_d, up_l, up_ga, up_gb))
        or (int(up_w or 0) + int(up_d or 0) + int(up_l or 0) != calc_games)
    )
    summary_out = {
        "played": calc_games if contradictory else up_games,
        "team_a_wins": calc_a_wins if contradictory else up_w,
        "draws": calc_draws if contradictory else up_d,
        "team_b_wins": calc_b_wins if contradictory else up_l,
        "goals_a": calc_ga if contradictory else up_ga,
        "goals_b": calc_gb if contradictory else up_gb,
        "avg_goals": round((calc_ga + calc_gb) / calc_games, 2) if contradictory and calc_games else summary.get("avg_goals"),
        "btts_count": calc_btts if contradictory else summary.get("btts_count"),
        "over25_count": calc_over25 if contradictory else summary.get("over25_count"),
        "under25_count": calc_under25 if contradictory else summary.get("under25_count"),
    }

    return {
        "team_a": {"team_id": _pub(home.get("team_id") or team_a),
                   "name": home.get("name_en") or home.get("name"),
                   "name_zh": home.get("name_zh")},
        "team_b": {"team_id": _pub(away.get("team_id") or team_b),
                   "name": away.get("name_en") or away.get("name"),
                   "name_zh": away.get("name_zh")},
        "summary": summary_out,
        "fixtures": fixtures,
    }


def _injuries(team_id: str, limit: int) -> dict[str, Any]:
    """球队伤停快照。"""
    payload = _get(f"teams/{_quote_seg(team_id)}/injuries")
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
    payload = _get(f"teams/{_quote_seg(team_id)}/squad")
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
    payload = _get(f"fixtures/{_quote_seg(fixture_id)}/quotes", group=group)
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
    payload = _get(f"fixtures/{_quote_seg(fixture_id)}/quotes/history", group=group)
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


def _league_label(league_obj: Any) -> Optional[str]:
    """提取开放平台 league 字段里的可读联赛名（兼容对象与纯字符串）。"""
    if isinstance(league_obj, dict):
        for key in ("name_zh", "name", "name_en", "league_name"):
            val = league_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None
    if isinstance(league_obj, str) and league_obj.strip():
        return league_obj.strip()
    return None


def _standings(league_id: str, season: Optional[str]) -> dict[str, Any]:
    """联赛积分榜（开放平台 0 点数免费接口 GET /standings）。"""
    season_arg = (str(season).strip() or None) if season is not None else None
    try:
        payload = _get("standings", league=league_id, season=season_arg)
    except CloudError as exc:
        if "HTTP 404" in str(exc):
            raise _not_found(f"league_id {PREFIX}{league_id} 不存在") from exc
        raise
    raw_rows = payload.get("data") or []
    rows = []
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        rows.append({
            "rank": row.get("rank"),
            "team_id": _pub(row.get("team_id")),
            "team_name": row.get("team_name"),
            "team_logo": row.get("team_logo"),
            "points": row.get("points"),
            "matches_played": row.get("matches_played"),
            "wins": row.get("wins"),
            "draws": row.get("draws"),
            "losses": row.get("losses"),
            "goals_for": row.get("goals_for"),
            "goals_against": row.get("goals_against"),
            "goals_diff": row.get("goals_diff"),
        })
    resolved_season = payload.get("season")
    season_text = str(resolved_season).strip() if resolved_season not in (None, "") else season_arg
    return {
        "league_id": _pub(league_id),
        "league_name": _league_label(payload.get("league")),
        "season": season_text or None,
        "count": len(rows),
        "standings": rows,
        "note": _note_of(payload),
        "source": "球小策开放平台",
    }


def _league_top_players(league_id: str, metric: str,
                        season: Optional[str], limit: int) -> dict[str, Any]:
    """联赛射手榜 / 助攻榜（开放平台 0 点数免费接口 GET /leagues/{id}/topscorers|topassists）。"""
    endpoint = "topscorers" if metric == "goals" else "topassists"
    season_arg = (str(season).strip() or None) if season is not None else None
    eff = max(1, min(int(limit or 20), 50))
    try:
        payload = _get(f"leagues/{_quote_seg(league_id)}/{endpoint}", season=season_arg, limit=eff)
    except CloudError as exc:
        if "HTTP 404" in str(exc):
            raise _not_found(f"league_id {PREFIX}{league_id} 不存在") from exc
        raise
    raw_rows = payload.get("data") or []
    players = []
    for row in raw_rows[:eff]:
        if not isinstance(row, dict):
            continue
        players.append({
            "rank": row.get("rank"),
            "player_id": _pub(row.get("player_id")),
            "player_name": row.get("player_name"),
            "team_id": _pub(row.get("team_id")),
            "team_name": row.get("team_name"),
            "appearances": row.get("appearances"),
            "minutes": row.get("minutes"),
            "rating": row.get("rating"),
            "goals": row.get("goals"),
            "assists": row.get("assists"),
            "penalties": row.get("penalties"),
        })
    resolved_season = payload.get("season")
    season_text = str(resolved_season).strip() if resolved_season not in (None, "") else season_arg
    return {
        "league_id": _pub(league_id),
        "league_name": _league_label(payload.get("league")),
        "season": season_text or None,
        "metric": str(payload.get("metric") or metric),
        "count": len(players),
        "players": players,
        "note": _note_of(payload),
        "source": "球小策开放平台",
    }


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
    payload = _get(f"match-pack/{_quote_seg(fixture_id)}")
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
        "quality": str(meta.get("quality") or "").strip() or None,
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
            "free_tools": FREE_TOOLS,
            "leagues": [],
            "time_range": {"from": None, "to": None},
            "realtime": True,
            "metered": True,
            "timezone": "Asia/Shanghai",
            "notes": "球小策开放平台：含当前赛季与单场全景包，核心赛情/包按账号点数计费；"
                     "其中 search_teams / search_leagues / get_standings / get_league_topscorers / "
                     "get_league_topassists 以及单日 <=60 场 list_fixtures 优先走 0 点数免费接口；"
                     "league/time_range 由接口按查询实时返回，故本声明留空。",
        },
        "能力声明 data.tools / data.entity_prefix / data.metered / data.realtime / data.free_tools",
        "未配置密钥时本工具仍可用，其余工具返回 CLOUD_KEY_MISSING",
        "计费源：启用前确认账号点数；缺密钥到「系统设置 → 数据源与账号」登录领取",
        extra="已配置数据密钥" if key else "未配置数据密钥（其余工具会报 CLOUD_KEY_MISSING）",
    )


# --- 必选工具 2/3/4：球队与联赛 -----------------------------------------------------
@mcp.tool
def search_teams(keyword: str = "", limit: int = 10, force_refresh: bool = False) -> dict:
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
    kw_key = (keyword or "").strip().lower()
    return _cached_guard(
        f"search_teams:{kw_key}:{eff}",
        "teams",
        what,
        missing,
        alternative,
        lambda: _search_teams(keyword, eff),
        judge=lambda data: _judge(
            data, f"开放平台按关键词「{keyword}」没有匹配到球队（别名未收录或不在覆盖范围）",
            limit=eff, cap=cap),
        force_refresh=force_refresh,
        credit_cost=0,
        persist_fn=lambda rows: _fb_store.upsert_teams(rows, "qxc"),
    )


@mcp.tool
def get_team(team_id: str, force_refresh: bool = False) -> dict:
    """按带前缀的 team_id（qxc:12345）取球队详情。

    给什么：`data` 的 team_id / name / name_zh / code / country / founded / venue_* / logo。
    何时会缺：id 不存在返回 `ENTITY_NOT_FOUND`；裸整数或别的源前缀返回 `INVALID_ARGUMENT`；
    球小策开放平台球队详情接口不返回赛季 xG，xg/xga 恒为空。
    缺了改用：先用 search_teams 拿到带前缀 ID；要取真实 xG 改用 get_match_pack(fixture_id)，否则用 get_team_recent_fixtures 与 get_h2h。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "球队详情 data（team_id / name / name_zh / country / founded / venue_*）"
    missing = "team_id 不存在返回 ENTITY_NOT_FOUND；开放平台球队详情接口不返回 xG，xg/xga 恒为空"
    alternative = "先用 search_teams 拿 ID；要取真实 xG 改用 get_match_pack(fixture_id)，或改用 get_team_recent_fixtures 与 get_h2h"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}12345；{exc}",
                     what, "参数不合法", alternative)

    def judge(payload: dict) -> tuple[str, str, str]:
        """xG/xGA 为空时标 partial（开放平台球队详情不提供 xG，须走 get_match_pack）。"""
        if isinstance(payload, dict) and not payload.get("xg") and not payload.get("xga"):
            return ("partial", "开放平台球队详情不返回 xg/xga；要取真实 xG 请改用 get_match_pack(fixture_id)", "球队详情已返回")
        return "full", "", ""

    return _cached_guard(
        f"get_team:{short}",
        "teams",
        what,
        missing,
        alternative,
        lambda: _get_team(short),
        judge=judge,
        force_refresh=force_refresh,
        credit_cost=2,
        persist_fn=lambda row: _fb_store.upsert_teams([row], "qxc"),
    )


@mcp.tool
def search_leagues(keyword: str = "", limit: int = 10, force_refresh: bool = False) -> dict:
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
    kw_key = (keyword or "").strip().lower()
    return _cached_guard(
        f"search_leagues:{kw_key}:{eff}",
        "leagues",
        what,
        missing,
        alternative,
        lambda: _search_leagues(keyword, eff),
        judge=lambda data: _judge(
            data, f"开放平台按关键词「{keyword}」没有匹配到联赛", limit=eff, cap=cap),
        force_refresh=force_refresh,
        credit_cost=0,
        persist_fn=lambda rows: _fb_store.upsert_leagues(rows, "qxc"),
    )


# --- 必选工具 5/6/7/8：赛程、单场、近况、交锋 ---------------------------------------
@mcp.tool
def list_fixtures(date: Optional[str] = None, league_id: Optional[str] = None,
                  team_id: Optional[str] = None,
                  from_date: Optional[str] = None, to_date: Optional[str] = None,
                  limit: int = 20, force_refresh: bool = False) -> dict:
    """按日期查赛程（可按联赛或球队过滤；未过滤且单日 <=60 场优先走 0 点数免费公共赛程接口，带过滤走服务端精确过滤 /fixtures 并缓存到本地标准库）。

    给什么：`data[]` 每场含 fixture_id、date、kickoff_ts、status / status_short、联赛与双方队 ID 与名称、比分。
    何时会缺：`date` 必须是 YYYY-MM-DD（否则 `INVALID_DATE`）；该日期没有比赛为空数组（正常空态）；
    结果被源侧截断时 coverage=partial 并在 ai_note 写清总数；缺密钥返回 `CLOUD_KEY_MISSING`；
    带 league_id/team_id 过滤或单日超过 60 场且请求 limit>60 时会走计费 /fixtures 游标接口（按次计费并写入本地标准库缓存）。
    缺了改用：改用 get_team_recent_fixtures / get_h2h 看历史；禁止凭训练知识列出"今天应该有的比赛"。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 500
    eff = max(1, min(int(limit or 20), cap))
    what = ("赛程 data[]（fixture_id / date / kickoff_ts / status / league_id / 双方 ID 与名称 / 比分）")
    missing = "该日期没有赛程时为空数组（正常空态）；源侧截断时标 partial；缺密钥返回 CLOUD_KEY_MISSING"
    alternative = "空结果改用 get_team_recent_fixtures / get_h2h"
    target = (date or "").strip() or (from_date or "").strip()
    if not target:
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
    try:
        team_short = _strip(team_id, "球队") if (team_id or "").strip() else None
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}175；{exc}",
                     what, "参数不合法", "先用 search_teams 取回带前缀球队 ID 再重试")

    target_day = target[:10]

    def fetch() -> dict[str, Any]:
        """取赛程并保留源侧 total（供缓存复用与覆盖度判定）。"""
        rows, total = _list_fixtures(target_day, league_short, eff, team_id=team_short)
        return {"rows": rows, "total": total}

    def dtype_of(box: dict[str, Any]) -> str:
        """历史日期且场次均已完赛时归入 finished_fixtures，否则归入 upcoming_fixtures。"""
        today_cn = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        rows = list((box or {}).get("rows") or [])
        if target_day < today_cn and rows and all(
            str((r or {}).get("status_short") or "").upper() in ("FT", "AET", "PEN")
            for r in rows
        ):
            return "finished_fixtures"
        return "upcoming_fixtures"

    def judge(box: dict[str, Any]) -> tuple[str, str, str]:
        """截断 → partial；空 → empty。"""
        items = list((box or {}).get("rows") or [])
        total = (box or {}).get("total")
        if isinstance(total, int) and total > len(items):
            return ("partial",
                    f"源侧该查询共 {total} 场，本次只返回 {len(items)} 场（已达单次上限）",
                    f"返回 {len(items)} 场（已截断）")
        if not items:
            return "empty", f"{target} 在开放平台没有赛程记录（当天可能没有比赛）", "0 场"
        return "full", "", f"返回 {len(items)} 场"

    return _cached_guard(
        f"list_fixtures:{target_day}:{league_short or ''}:{team_short or ''}:{eff}",
        dtype_of,
        what,
        missing,
        alternative,
        fetch,
        judge=judge,
        force_refresh=force_refresh,
        credit_cost=0 if (eff <= 60 and not league_short and not team_short) else 2,
        persist_fn=lambda box: _fb_store.upsert_fixtures((box or {}).get("rows") or [], "qxc"),
        view_fn=lambda box: list((box or {}).get("rows") or []),
    )


@mcp.tool
def get_fixture(fixture_id: str, force_refresh: bool = False) -> dict:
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

    return _cached_guard(
        f"get_fixture:{short}",
        lambda row: (
            "finished_fixtures"
            if str((row or {}).get("status_short") or "").upper() in ("FT", "AET", "PEN")
            else "upcoming_fixtures"
        ),
        what,
        missing,
        alternative,
        lambda: _get_fixture(short),
        judge=judge,
        force_refresh=force_refresh,
        credit_cost=2,
        persist_fn=lambda row: _fb_store.upsert_fixtures([row], "qxc"),
    )


@mcp.tool
def get_team_recent_fixtures(team_id: str, limit: int = 10,
                             before: Optional[str] = None, force_refresh: bool = False) -> dict:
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
    before_clean = (before or "").strip()
    if before_clean:
        try:
            _parse_date(before_clean)
        except ValueError:
            return _fail(E_INVALID_DATE, "before 需为 YYYY-MM-DD 格式的日期",
                         what, "参数不合法", alternative)
        before_prefix = before_clean[:10]
    else:
        before_prefix = ""

    def _fetch_recent() -> list[dict[str, Any]]:
        rows = _recent_fixtures(short, cap if before_prefix else eff)
        if before_prefix:
            rows = [r for r in rows if str(r.get("date") or "")[:10] < before_prefix]
        return rows[:eff]

    return _cached_guard(
        f"team_recent:{short}:{eff}:{before_prefix}",
        "team_recent",
        what,
        missing,
        alternative,
        _fetch_recent,
        judge=lambda data: _judge(
            data, "开放平台未返回该队近期已完赛场次（可能赛季未开始或无数据）",
            limit=eff, cap=cap),
        force_refresh=force_refresh,
        credit_cost=5,
        persist_fn=lambda rows: _fb_store.upsert_fixtures(rows, "qxc"),
    )


@mcp.tool
def get_h2h(team_a_id: str, team_b_id: str, limit: int = 10, force_refresh: bool = False) -> dict:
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

    return _cached_guard(
        f"h2h:{short_a}:{short_b}:{eff}",
        "h2h",
        what,
        missing,
        alternative,
        lambda: _h2h(short_a, short_b, eff),
        judge=judge,
        force_refresh=force_refresh,
        credit_cost=5,
        persist_fn=lambda payload: _fb_store.upsert_h2h(f"{PREFIX}{short_a}", f"{PREFIX}{short_b}", payload, "qxc"),
    )


# --- 可选工具：伤停 / 名单 / 指数 / 变动 / 全景包 ------------------------------------
@mcp.tool
def get_team_injuries(team_id: str, force_refresh: bool = False) -> dict:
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
    return _cached_guard(
        f"injuries:{short}",
        "injuries",
        what,
        missing,
        alternative,
        lambda: _injuries(short, 30),
        judge=lambda data: ("empty",
                            "开放平台最新快照里没有该队伤停记录"
                            "（伤停赛前 24–48 小时才逐步公布）", "0 条")
        if not (data or {}).get("injuries") else ("full", "", ""),
        force_refresh=force_refresh,
        credit_cost=5,
        persist_fn=lambda payload: _fb_store.upsert_injuries(f"{PREFIX}{short}", payload, "qxc"),
    )


@mcp.tool
def get_team_squad(team_id: str, force_refresh: bool = False) -> dict:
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
    return _cached_guard(
        f"squad:{short}",
        "squads",
        what,
        missing,
        alternative,
        lambda: _squad(short, 60),
        judge=lambda data: ("empty", str((data or {}).get("note") or
                                          "开放平台没有该队名单快照"), "0 名球员")
        if not (data or {}).get("found") else ("full", "", ""),
        force_refresh=force_refresh,
        credit_cost=3,
        persist_fn=lambda payload: _fb_store.upsert_squad(f"{PREFIX}{short}", payload, "qxc"),
    )


@mcp.tool
def get_fixture_odds(fixture_id: str, market: Optional[str] = None,
                     limit: int = 60, force_refresh: bool = False) -> dict:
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
    return _cached_guard(
        f"odds:{short}:{str(market or '').strip().lower()}:{eff}",
        "odds",
        what,
        missing,
        alternative,
        lambda: _fixture_odds(short, market, eff),
        judge=lambda data: ("empty", "开放平台该场暂无指数记录（未开盘或未收录）", "0 条")
        if not (data or {}).get("count") else ("full", "", f"{data.get('count')} 条"),
        force_refresh=force_refresh,
        credit_cost=5,
        persist_fn=lambda payload: _fb_store.upsert_odds(f"{PREFIX}{short}", (payload or {}).get("odds") or [], "qxc"),
    )


@mcp.tool
def get_odds_movements(fixture_id: str, market_type: Optional[str] = None,
                       limit: int = 60, force_refresh: bool = False) -> dict:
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
    return _cached_guard(
        f"odds_mv:{short}:{str(market_type or '').strip().lower()}:{eff}",
        "odds",
        what,
        missing,
        alternative,
        lambda: _odds_movements(short, market_type, eff),
        judge=lambda data: ("empty", "开放平台没有该场的市场参考值时间序列记录", "0 条")
        if not (data or {}).get("count") else ("full", "", f"{data.get('count')} 条"),
        force_refresh=force_refresh,
        credit_cost=5,
        persist_fn=lambda payload: _fb_store.upsert_odds_movements(
            f"{PREFIX}{short}", (payload or {}).get("movements") or [], "qxc"
        ),
    )


@mcp.tool
def get_standings(league_id: str, season: Optional[str] = None, force_refresh: bool = False) -> dict:
    """联赛积分榜（开放平台 0 点数免费接口，不扣点数；可指定赛季）。

    给什么：`data.league_id` / `data.league_name` / `data.season` / `data.count` 与
    `data.standings[]`（rank / team_id / team_name / points / matches_played /
    wins / draws / losses / goals_for / goals_against / goals_diff），team_id 带 qxc: 前缀。
    何时会缺：league_id 不存在返回 `ENTITY_NOT_FOUND`；杯赛、未收录联赛或该赛季尚未开榜时
    `data.standings` 为空（coverage=empty）；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：先用 search_leagues 确认带前缀联赛 ID，或省去 season 让接口自动取最新赛季；
    仍为空则如实说明「暂无积分榜」，禁止凭训练知识补排名。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "联赛积分榜 data（league_id / league_name / season / count / standings[]）"
    missing = "league_id 不存在返回 ENTITY_NOT_FOUND；杯赛或未开榜赛季 standings 为空"
    alternative = "用 search_leagues 拿带前缀联赛 ID 重试，或省略 season 取最新赛季；禁止编造排名"
    try:
        short = _strip(league_id, "联赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"league_id 需为带前缀的字符串，如 {PREFIX}39；{exc}",
                     what, "参数不合法", alternative)

    def judge(data: dict) -> tuple[str, str, str]:
        """空积分榜 → empty + 真实原因；非空 → full。"""
        rows = (data or {}).get("standings") or []
        if not rows:
            reason = str((data or {}).get("note") or "该联赛该赛季暂无积分榜（杯赛或新赛季初期属正常）")
            return "empty", reason, "0 支球队"
        return "full", "", f"共 {len(rows)} 支球队（{data.get('season') or '当前'} 赛季）"

    return _cached_guard(
        f"standings:{short}:{str(season or '').strip()}",
        "standings",
        what,
        missing,
        alternative,
        lambda: _standings(short, season),
        judge=judge,
        force_refresh=force_refresh,
        credit_cost=0,
        persist_fn=lambda payload: _fb_store.upsert_standings(
            f"{PREFIX}{short}", (payload or {}).get("season"), (payload or {}).get("league_name"),
            (payload or {}).get("standings") or [], "qxc"
        ),
    )


@mcp.tool
def get_league_topscorers(league_id: str, season: Optional[str] = None,
                          limit: int = 20, force_refresh: bool = False) -> dict:
    """联赛射手榜（开放平台 0 点数免费接口，不扣点数；最多前 50 名）。

    给什么：`data.league_id` / `data.league_name` / `data.season` / `data.metric=goals` / `data.count`
    与 `data.players[]`（rank / player_id / player_name / team_id / team_name / appearances /
    minutes / rating / goals / assists / penalties），player_id 与 team_id 均带 qxc: 前缀。
    何时会缺：league_id 不存在返回 `ENTITY_NOT_FOUND`；低级别或部分杯赛无球员统计时返回空数组
    （coverage=empty）；单次最多 50 条；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：先用 search_leagues 确认联赛 ID，或省略 season 取最新有统计的赛季；
    缺失则如实写「暂无射手榜数据」，禁止凭印象补全进球数。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 20), cap))
    what = "联赛射手榜 data（league_id / league_name / season / count / players[] 的 rank / player_id / goals / assists）"
    missing = f"league_id 不存在返回 ENTITY_NOT_FOUND；未收录球员统计的赛事为空数组；单次最多 {cap} 名"
    alternative = "用 search_leagues 拿带前缀联赛 ID 重试；无数据时如实写「暂无」"
    try:
        short = _strip(league_id, "联赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"league_id 需为带前缀的字符串，如 {PREFIX}39；{exc}",
                     what, "参数不合法", alternative)

    def judge(data: dict) -> tuple[str, str, str]:
        """空榜单 → empty + 真实原因；触顶 → partial。"""
        players = (data or {}).get("players") or []
        if not players:
            reason = str((data or {}).get("note") or "该联赛该赛季暂无射手榜球员统计")
            return "empty", reason, "0 名球员"
        return _judge(players, "该联赛该赛季暂无射手榜球员统计", limit=eff, cap=cap)

    return _cached_guard(
        f"topscorers:{short}:{str(season or '').strip()}:{eff}",
        "player_rankings",
        what,
        missing,
        alternative,
        lambda: _league_top_players(short, "goals", season, eff),
        judge=judge,
        force_refresh=force_refresh,
        credit_cost=0,
        persist_fn=lambda payload: _fb_store.upsert_player_rankings(
            f"{PREFIX}{short}", (payload or {}).get("season"), "goals",
            (payload or {}).get("league_name"), (payload or {}).get("players") or [], "qxc"
        ),
    )


@mcp.tool
def get_league_topassists(league_id: str, season: Optional[str] = None,
                          limit: int = 20, force_refresh: bool = False) -> dict:
    """联赛助攻榜（开放平台 0 点数免费接口，不扣点数；最多前 50 名）。

    给什么：`data.league_id` / `data.league_name` / `data.season` / `data.metric=assists` / `data.count`
    与 `data.players[]`（rank / player_id / player_name / team_id / team_name / appearances /
    minutes / rating / goals / assists / penalties），player_id 与 team_id 均带 qxc: 前缀。
    何时会缺：league_id 不存在返回 `ENTITY_NOT_FOUND`；低级别或部分杯赛无球员统计时返回空数组
    （coverage=empty）；单次最多 50 条；缺密钥返回 `CLOUD_KEY_MISSING`。
    缺了改用：先用 search_leagues 确认联赛 ID，或省略 season 取最新有统计的赛季；
    缺失则如实写「暂无助攻榜数据」，禁止凭印象补全助攻数。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 20), cap))
    what = "联赛助攻榜 data（league_id / league_name / season / count / players[] 的 rank / player_id / assists / goals）"
    missing = f"league_id 不存在返回 ENTITY_NOT_FOUND；未收录球员统计的赛事为空数组；单次最多 {cap} 名"
    alternative = "用 search_leagues 拿带前缀联赛 ID 重试；无数据时如实写「暂无」"
    try:
        short = _strip(league_id, "联赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"league_id 需为带前缀的字符串，如 {PREFIX}39；{exc}",
                     what, "参数不合法", alternative)

    def judge(data: dict) -> tuple[str, str, str]:
        """空榜单 → empty + 真实原因；触顶 → partial。"""
        players = (data or {}).get("players") or []
        if not players:
            reason = str((data or {}).get("note") or "该联赛该赛季暂无助攻榜球员统计")
            return "empty", reason, "0 名球员"
        return _judge(players, "该联赛该赛季暂无助攻榜球员统计", limit=eff, cap=cap)

    return _cached_guard(
        f"topassists:{short}:{str(season or '').strip()}:{eff}",
        "player_rankings",
        what,
        missing,
        alternative,
        lambda: _league_top_players(short, "assists", season, eff),
        judge=judge,
        force_refresh=force_refresh,
        credit_cost=0,
        persist_fn=lambda payload: _fb_store.upsert_player_rankings(
            f"{PREFIX}{short}", (payload or {}).get("season"), "assists",
            (payload or {}).get("league_name"), (payload or {}).get("players") or [], "qxc"
        ),
    )


@mcp.tool
def get_match_pack(fixture_id: str, force_refresh: bool = False) -> dict:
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

    def _is_full_pack_ready(pack: dict) -> bool:
        """降级/生成中的数据包绝不写入缓存，防止 1 小时内阻塞完整包获取。"""
        if not isinstance(pack, dict):
            return False
        pm = pack.get("pack_meta") or {}
        if not bool(pm.get("is_full_pack")):
            return False
        if str(pm.get("quality") or "").strip().lower() == "degraded":
            return False
        return True

    return _cached_guard(
        f"match_pack:{short}",
        "match_packs",
        what,
        missing,
        alternative,
        lambda: _match_pack(short),
        judge=lambda data: ("full", "", "") if isinstance(data, dict)
        else ("empty", "开放平台返回的数据包为空（该场可能尚未生成）", ""),
        force_refresh=force_refresh,
        credit_cost=50,
        should_cache=_is_full_pack_ready,
        persist_fn=lambda pack: _fb_store.upsert_match_pack(f"{PREFIX}{short}", pack, "qxc"),
    )


if __name__ == "__main__":
    sys.stderr.write(f"[{SOURCE}] 数据源插件启动，基址 {_credentials()[0]}\n")
    sys.stderr.flush()
    mcp.run(transport="stdio")
