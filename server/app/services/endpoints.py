"""端点表服务：云服务 / 账号 / 开放平台三类地址的「多地址按序降级」。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 维护三类端点的候选列表（清单下发 → data/config/endpoints.json；代码默认值只作兜底）：
   - cloud：Studio 云服务（云同步、能力商店等）；
   - auth：球小策账号服务（登录/令牌/账号资料）；
   - open_platform：球小策开放平台（足球数据接口）。
2. 提供 `get(kind)`：拿到「当前首选」的单个地址，调用方直接拼 URL 使用；
3. 提供 `report_failure(kind, url)`：某个地址失败时切到候选列表的下一个并记录，供下次请求直接使用；
4. 提供 `request(kind, method, path, ...)`：统一出口——按端点表取地址发请求，遇网络错误或 5xx
   调用 `report_failure` 并按下一个候选重试一次。业务代码（登录、商店、同步、数据密钥、帮助中心）
   一律走它，不自行拼域名，也不再直接引用 `config.AUTH_ISSUER`。

设计约束（为什么这么写）：
- 地址解析与降级记录集中在本文件：调用方只认 `kind`，切换端点不需要改任何业务代码；
- 地址要求 https（清单与设置都会校验）；唯一例外是回环地址的明文 http
  （`http://127.0.0.1:端口`），仅供本机联调与测试用，不会把请求带到内网其他主机；
- 状态文件是「非机密」缓存，损坏/缺失/不可写都按代码默认值回退，绝不让取地址失败拖垮功能。
"""
from __future__ import annotations

import json
import logging
import os
import time
from urllib.parse import urlsplit

import httpx

from ..config import AUTH_ISSUER, CLOUD_API_BASE_DEFAULT, ENDPOINTS_FILE as _DEFAULT_FILE

logger = logging.getLogger(__name__)

# 端点类别（固定三类，顺序即面板与清单展示顺序）
KINDS = ("cloud", "auth", "open_platform")

# 代码默认值（最后兜底）：清单未下发或状态文件损坏时用它，保证任何情况下都能取到地址。
DEFAULT_ENDPOINTS: dict[str, list[str]] = {
    "cloud": [CLOUD_API_BASE_DEFAULT],
    "auth": [AUTH_ISSUER],
    "open_platform": [AUTH_ISSUER],
}

# 状态文件（模块内别名：测试经 QXC_DATA_DIR 隔离或直接重定向此属性）
ENDPOINTS_FILE = _DEFAULT_FILE
# 每类最多保留的候选地址数（与更新清单源一样限制上限，防止误配把请求拖成几十次重试）
MAX_ENDPOINTS = 6
# 失败记录最多保留条数（面板只展示最近若干条，避免文件无限增长）
MAX_FAILURES = 50


class EndpointsError(Exception):
    """端点表操作失败（未知类别、地址不合法等）。"""


def _defaults() -> dict[str, list[str]]:
    """当前代码默认端点表（拷贝，调用方可随意改）。"""
    return {kind: list(urls) for kind, urls in DEFAULT_ENDPOINTS.items()}


def is_https(url: str) -> bool:
    """地址是否是可采纳的 https 绝对地址（必须含合法主机名，拒绝空白与凭据段）。"""
    if not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parts = urlsplit(raw)
        _ = parts.port
    except ValueError:
        return False
    return (
        parts.scheme.lower() == "https"
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
    )


def _is_loopback_http(url: str) -> bool:
    """是否为回环地址上的明文 http（仅本机联调/测试可采纳，不出本机）。"""
    if not isinstance(url, str):
        return False
    raw = url.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parts = urlsplit(raw)
        _ = parts.port
    except ValueError:
        return False
    return (
        parts.scheme.lower() == "http"
        and (parts.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
        and parts.username is None
        and parts.password is None
    )


def is_acceptable(url: str) -> bool:
    """地址是否可采纳：https，或回环地址的明文 http。"""
    return is_https(url) or _is_loopback_http(url)


def normalize(urls, limit: int = MAX_ENDPOINTS, https_only: bool = False) -> list[str]:
    """把外部给的地址列表规范化：去空白、去重、只留可采纳地址（https / 回环 http）、截断到上限。

    Args:
        urls: 任意可迭代对象（清单里的 endpoints.<kind>，或设置面板提交的列表）。
        limit: 最多保留条数。
        https_only: 只留 https（发布清单下发的端点必须如此，回环 http 只给本机联调）。
    Returns:
        规范化后的地址列表；没有合法地址时返回空列表（调用方据此决定是否采纳）。
    """
    out: list[str] = []
    if not isinstance(urls, (list, tuple)):
        return out
    for item in urls:
        text = str(item or "").strip()
        if not text or not (is_https(text) if https_only else is_acceptable(text)):
            continue
        text = text.rstrip("/") or text
        if text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _read() -> dict:
    """读状态文件；缺失/损坏/结构异常一律返回空骨架（随后由调用方叠加默认值）。"""
    try:
        raw = json.loads(ENDPOINTS_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return raw if isinstance(raw, dict) else {}


def _write(state: dict) -> None:
    """原子写状态文件（先写临时文件再 replace；失败只记日志，不影响取地址）。"""
    payload = {
        "version": 1,
        "updated_at": int(time.time()),
        "endpoints": state.get("endpoints") or _defaults(),
        "preferred": state.get("preferred") or {},
        "failures": (state.get("failures") or [])[-MAX_FAILURES:],
        "_comment": "球小策 Studio 端点表（清单下发）。非机密缓存，可随时删除，删除后回退代码默认值。",
    }
    try:
        ENDPOINTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = ENDPOINTS_FILE.with_name(ENDPOINTS_FILE.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, ENDPOINTS_FILE)
    except Exception:  # noqa: BLE001
        logger.warning("端点表写入失败（继续用内存中的值）", exc_info=True)


def table() -> dict[str, list[str]]:
    """三类端点的完整候选表（状态文件的值优先，缺失的类别回退代码默认值）。"""
    state = _read()
    stored = state.get("endpoints") if isinstance(state.get("endpoints"), dict) else {}
    out: dict[str, list[str]] = {}
    for kind in KINDS:
        urls = normalize(stored.get(kind))
        out[kind] = urls or list(DEFAULT_ENDPOINTS[kind])
    return out


def _preferred(state: dict) -> dict[str, str]:
    """状态文件里记录的当前首选地址（按类别）。"""
    pref = state.get("preferred")
    return {k: v for k, v in pref.items() if isinstance(v, str)} if isinstance(pref, dict) else {}


def get(kind: str) -> str:
    """取某类端点的当前首选地址。

    Args:
        kind: cloud / auth / open_platform。
    Returns:
        当前首选地址；首选不在候选表里（清单改版、手工删过）时回退候选表第一项。
    Raises:
        EndpointsError: 类别未知（属调用方编码错误，不做静默兜底）。
    """
    if kind not in KINDS:
        raise EndpointsError(f"未知端点类别：{kind}（可选 {'/'.join(KINDS)}）")
    urls = table()[kind]
    pref = _preferred(_read()).get(kind)
    return pref if pref in urls else urls[0]


def report_failure(kind: str, url: str | None = None) -> str:
    """记录某地址失败并切到候选表的下一个，返回切换后的首选地址。

    只做「切下一个 + 记录」：多次失败会在候选表里循环，不会把某类端点的候选清空。

    Args:
        kind: cloud / auth / open_platform。
        url: 失败的那个地址；省略时用当前首选地址。
    Returns:
        切换后的当前首选地址。
    Raises:
        EndpointsError: 类别未知。
    """
    if kind not in KINDS:
        raise EndpointsError(f"未知端点类别：{kind}（可选 {'/'.join(KINDS)}）")
    state = _read()
    urls = table()[kind]
    pref = _preferred(state)
    failed = (url or "").strip().rstrip("/") or pref.get(kind) or urls[0]
    index = urls.index(failed) if failed in urls else 0
    next_url = urls[(index + 1) % len(urls)]
    pref[kind] = next_url
    failures = list(state.get("failures") or [])
    failures.append({"kind": kind, "url": failed, "at": int(time.time())})
    state.update({"endpoints": table(), "preferred": pref, "failures": failures})
    _write(state)
    logger.info("端点降级：%s 的 %s 失败，切换到 %s", kind, failed, next_url)
    return next_url


def apply_manifest(manifest_endpoints) -> dict:
    """采纳发布清单里的 endpoints（覆盖候选列表并把首选重置为第一项）。

    Args:
        manifest_endpoints: 清单的 endpoints 字段（{cloud: [...], auth: [...], open_platform: [...]}）。
    Returns:
        {"changed": bool, "table": 采纳后的候选表, "preferred": 首选地址表}。
    """
    state = _read()
    current = table()
    changed = False
    for kind in KINDS:
        raw = manifest_endpoints.get(kind) if isinstance(manifest_endpoints, dict) else None
        urls = normalize(raw, https_only=True)
        if not urls:
            # 清单没给或给了全非法地址：保留当前值，不因一次坏清单把地址清空
            continue
        if current.get(kind) != urls:
            current[kind] = urls
            changed = True
    pref = _preferred(state)
    # 清单更新即视为「维护者重新排了顺序」，首选回到第一项
    for kind in KINDS:
        pref[kind] = current[kind][0]
    state.update({"endpoints": current, "preferred": pref})
    _write(state)
    return {"changed": changed, "table": current, "preferred": pref}


def snapshot() -> dict:
    """面板/接口用的完整端点表快照（候选列表 + 当前首选 + 最近失败记录）。"""
    state = _read()
    endpoints = table()
    pref = _preferred(state)
    return {
        "endpoints": endpoints,
        "preferred": {kind: (pref[kind] if pref.get(kind) in endpoints[kind] else endpoints[kind][0])
                      for kind in KINDS},
        "failures": (state.get("failures") or [])[-10:],
    }


# ---------------------------------------------------------------------------
# 带降级的 HTTP 出口（业务代码只用这一个入口发外部请求）
# ---------------------------------------------------------------------------

# 视为「端点本身有问题、值得切换」的状态码：只有 5xx。
# 4xx 是业务结论（令牌无效、参数不合法、包不存在），换地址也一样，不该切。
RETRY_STATUS = 500


class EndpointUnreachable(Exception):
    """本轮请求的两个候选地址都不可达（网络错误，或都返回 5xx）。

    Attributes:
        kind: 端点类别（cloud / auth / open_platform）。
        tried: 实际尝试过的地址列表（用于告警与面板，不含查询串）。
        last_error: 最后一次失败的归类原因（异常类型名或 HTTP 状态码）。
    """

    def __init__(self, kind: str, tried: list[str], last_error: str) -> None:
        super().__init__(f"{kind} 端点不可达（尝试 {len(tried)} 个地址）：{last_error}")
        self.kind = kind
        self.tried = tried
        self.last_error = last_error


def _status_of(exc: BaseException) -> str:
    """把一次失败归类成短原因（不含 URL 与凭据）。"""
    if isinstance(exc, httpx.HTTPError):
        return type(exc).__name__
    return type(exc).__name__


async def request(kind: str, method: str, path: str, *, base: str | None = None,
                  params: dict | None = None, json=None, headers: dict | None = None,
                  data=None, files=None, timeout: float = 30.0) -> httpx.Response:
    """按端点表发一次请求：网络错误或 5xx 时切下一个候选地址重试一次。

    Args:
        kind: cloud / auth / open_platform（决定用哪张候选表与失败记录）。
        method: HTTP 方法（大写）。
        path: 以 / 开头的路径（拼在基址后面；不得含查询串，参数走 params）。
        base: 显式基址（默认取端点表当前首选）；仅登录链路在「已拿到的地址」上继续时使用。
        params/json/headers/data/files: 透传给 httpx。
        timeout: 单次请求超时（秒）。
    Returns:
        最后一次尝试的响应；4xx 原样返回给调用方判业务结论，5xx 只在两次都失败时返回。
    Raises:
        EndpointUnreachable: 两个候选都网络不可达（或首选与次选都是 5xx）。
    """
    primary = (base or get(kind)).rstrip("/")
    url = f"{primary}{path}"
    verb = method.upper()
    tried: list[str] = []
    last_reason = "unknown"
    for attempt in range(2):
        tried.append(primary)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                # GET/POST 用具名方法（便于测试用 MockTransport/打桩替换同一入口），
                # 其余方法走统一的 request()。
                if verb == "GET":
                    resp = await client.get(url, params=params, headers=headers)
                elif verb == "POST":
                    resp = await client.post(url, params=params, json=json, headers=headers,
                                             data=data, files=files)
                else:
                    resp = await client.request(verb, url, params=params, json=json,
                                                headers=headers, data=data, files=files)
        except Exception as exc:  # noqa: BLE001  网络层异常统一按「地址不可达」处理
            last_reason = _status_of(exc)
            if attempt == 0:
                nxt = report_failure(kind, primary)
                if nxt.rstrip("/") != primary:
                    primary, url = nxt.rstrip("/"), f"{nxt.rstrip('/')}{path}"
                    continue
            raise EndpointUnreachable(kind, tried, last_reason) from exc
        if resp.status_code >= RETRY_STATUS and attempt == 0:
            last_reason = f"HTTP {resp.status_code}"
            nxt = report_failure(kind, primary)
            if nxt.rstrip("/") != primary:
                primary, url = nxt.rstrip("/"), f"{nxt.rstrip('/')}{path}"
                continue
        return resp
    raise EndpointUnreachable(kind, tried, last_reason)
