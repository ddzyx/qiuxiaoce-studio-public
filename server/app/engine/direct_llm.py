"""直连模型通路：OpenAI 兼容 `/chat/completions` 的流式调用（报告直出用）。

所属：球小策 Studio 后端（app/engine）。职责：
- 按「系统设置 → 模型网关」的生效配置（llm.json 优先、环境变量兜底；密钥只经
  `qxc_credentials.get_credential` 现读）直连用户自己的 OpenAI 兼容模型网关；
- 流式解析 SSE：`choices[0].delta.content` → 正文增量，`delta.reasoning_content` → 思考增量，
  `usage` → 用量；可选按 `web_search_enabled` 深合并 `extra_body`（各模型/网关联网参数写法各不相同，
  由预设或按模型家族推导，用户可在界面一键切换）；
- 把 HTTP/网关错误统一转成中文 QxcError（错误原文只截断进 context.detail，不透传英文原文）；
- 「无输出超时」：连续 N 秒没有任何增量即判卡死（默认 180 秒，可用
  QXC_DIRECT_IDLE_TIMEOUT_SECONDS 调整），并支持外部取消（stop 接口置位）。

与其他通路的边界：dsh 引擎（深度研究）走 dsh_runner，不经过本模块；本模块不落库、不组装
业务提示词（那是 chat_direct_service 的事），只做「一次模型调用」。
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from ..contract import QxcError

# 连续无增量即判卡死的秒数（QXC_DIRECT_IDLE_TIMEOUT_SECONDS 未设置时用它）
IDLE_TIMEOUT_SECONDS = 180.0
# 建立连接的超时（网关地址写错时不要挂 3 分钟）
CONNECT_TIMEOUT = 15.0
# 单次生成的最大输出 token 数（可在「系统设置 → 模型网关」改 max_tokens 覆盖）
DEFAULT_MAX_TOKENS = 16384
# 意图识别等"短调用"的输出上限
SHORT_MAX_TOKENS = 300
# 内置服务端工具（如 Moonshot Kimi $web_search）最多自动续轮次数，防无限循环
MAX_BUILTIN_SEARCH_ROUNDS = 5
# 联网参数的兜底默认（保持中立空对象 {}，各模型由 llm_presets.recommend_extra_body_for_model 按模型推导）
DEFAULT_EXTRA_BODY: dict = {}


class StreamCancelled(Exception):
    """本轮被外部取消（用户点了停止）。

    不是错误：调用方据此把已有增量收尾成"部分正文 + done(stopped=True)"，
    不给前端抛错误码（用户主动停止不该看到报错）。
    """


# 网关返回 400/422 时，若响应包含以下字段优先判定为联网附加参数（extra_body）格式不匹配
_WEB_SEARCH_ERR_KEYWORDS = (
    "tool",
    "google_search",
    "deepseek_web_search",
    "enable_search",
    "web_search",
    "web_search_options",
    "search_parameters",
    "builtin_function",
    "$web_search",
    "plugins",
    "extra_body",
)

_IPV6_UNREACHABLE_SIGNS = (
    "network is unreachable",
    "errno 101",
    "enetunreach",
    "ehostunreach",
    "cannot assign requested address",
)


def _is_ipv6_connect_error(exc: Exception, base_url: str) -> bool:
    """判断连接异常是否因双栈域名解析出 IPv6 且本机 IPv6 网络不可达所致。

    Args:
        exc: httpx 抛出的连接或传输异常。
        base_url: 目标网关地址；IPv6 字面量地址不做 IPv4 回退。

    Returns:
        命中 IPv6 不可达特征且目标不是 IPv6 字面量时返回 True。
    """
    host = (urlsplit(base_url or "").hostname or "").strip()
    if ":" in host:
        return False
    seen: set[int] = set()
    cur: BaseException | None = exc
    has_connect_err = False
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, (httpx.ConnectError, OSError)):
            has_connect_err = True
        low = f"{type(cur).__name__}: {cur}".lower()
        if any(sig in low for sig in _IPV6_UNREACHABLE_SIGNS) and (has_connect_err or isinstance(exc, httpx.ConnectError)):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


# 禁止通过自定义请求头覆盖的协议/鉴权头（小写匹配）
_PROTECTED_HEADERS = {"authorization", "content-type", "content-length", "host"}


def provider_extra_headers(
    base_url: str,
    provider: str = "",
    custom_headers: dict | None = None,
) -> dict[str, str]:
    """生成厂商/网关所需的额外 HTTP 请求头（绝不含凭据）。

    规则：
    1. 合并可选 custom_headers（忽略空值与受保护头 authorization/content-type）；
    2. 对 OpenCode Go 网关（provider=='opencode' 或域名属于 opencode.ai），
       按其网关要求自动补齐 `x-opencode-session: default`（否则会报 HTTP 400 MissingSessionID）。
    """
    headers: dict[str, str] = {}
    if isinstance(custom_headers, dict):
        for k, v in custom_headers.items():
            key = str(k or "").strip()
            val = str(v or "").strip()
            if key and val and key.lower() not in _PROTECTED_HEADERS:
                headers[key] = val

    prov = (provider or "").strip().lower()
    host = ""
    try:
        host = (urlsplit((base_url or "").strip()).hostname or "").lower()
    except ValueError:
        host = ""
    is_opencode = prov == "opencode" or host == "opencode.ai" or host.endswith(".opencode.ai")
    if is_opencode and not any(k.lower() == "x-opencode-session" for k in headers):
        headers["x-opencode-session"] = "default"
    return headers


@dataclass
class DirectConfig:
    """一次直连调用需要的全部配置（密钥只在内存里，不落日志、不进返回值）。"""

    base_url: str
    api_key: str
    model: str
    provider: str = ""
    extra_headers: dict[str, str] = field(default_factory=dict)
    web_search_enabled: bool = False
    extra_body: dict = field(default_factory=dict)
    max_tokens: int = DEFAULT_MAX_TOKENS


def idle_timeout_seconds() -> float:
    """无输出超时秒数：QXC_DIRECT_IDLE_TIMEOUT_SECONDS 优先，缺失/非法时用模块常量。

    与深度研究模式的整轮上限（QXC_ROUND_TIMEOUT_SECONDS）分开配置：两者含义不同，
    调大深度研究上限不应连带放宽直连通路的卡死判定。
    """
    raw = (os.environ.get("QXC_DIRECT_IDLE_TIMEOUT_SECONDS") or "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return IDLE_TIMEOUT_SECONDS


def resolve_config(model_override: str | None = None) -> DirectConfig:
    """读生效的模型接入配置。

    优先级与引擎同源（llm.json → 环境变量），密钥经 get_credential 现读，两条通路不会各读一份：
    用户改了密钥，直连与深度研究同时生效。

    Args:
        model_override: 会话级模型覆盖（wb_sessions.model_main）。

    Raises:
        QxcError: LLM_NOT_CONFIGURED（缺网关地址或密钥）。
    """
    from ..services import settings_service
    from . import dsh_runner

    file_cfg = dsh_runner._llm_file_config()
    # 与 _load_llm_config / get_llm_config 同一套回退：llm.json（界面保存）→ 环境变量（.env / 测试注入）
    base_url = (str(file_cfg.get("base_url") or "").strip()
                or (os.environ.get("QXC_LLM_BASE_URL") or "").strip()).rstrip("/")
    api_key = str(file_cfg.get("api_key") or "").strip()
    # 模型名优先级与会话/界面一致：会话覆盖 → 工作台「默认模型」→ 环境变量 → 配置文件
    model = (str(model_override or "").strip()
             or (settings_service.effective_model() or "")
             or (os.environ.get("QXC_LLM_MODEL_MAIN") or "").strip()
             or str(file_cfg.get("model") or "").strip())
    if not base_url:
        raise QxcError("LLM_NOT_CONFIGURED", detail="缺少网关地址（QXC_LLM_BASE_URL）")
    if not api_key:
        raise QxcError("LLM_NOT_CONFIGURED", detail="缺少模型网关访问密钥（QXC_LLM_API_KEY）")
    if not model:
        raise QxcError("LLM_NOT_CONFIGURED", detail="缺少模型名（QXC_LLM_MODEL_MAIN）")
    raw_max = file_cfg.get("max_tokens")
    try:
        max_tokens = int(raw_max) if raw_max else DEFAULT_MAX_TOKENS
    except (TypeError, ValueError):
        max_tokens = DEFAULT_MAX_TOKENS
    extra_body = file_cfg.get("extra_body")
    if not isinstance(extra_body, dict):
        from ..services import llm_presets

        extra_body = llm_presets.recommend_extra_body_for_model(base_url, model)
    provider = (
        str(file_cfg.get("provider") or "").strip()
        or (os.environ.get("QXC_LLM_PROVIDER") or "").strip()
    )
    custom_headers = file_cfg.get("extra_headers") if isinstance(file_cfg.get("extra_headers"), dict) else None
    extra_headers = provider_extra_headers(base_url, provider=provider, custom_headers=custom_headers)
    return DirectConfig(
        base_url=base_url,
        api_key=api_key,
        model=model,
        provider=provider,
        extra_headers=extra_headers,
        web_search_enabled=bool(file_cfg.get("web_search_enabled", True)),
        extra_body=extra_body,
        max_tokens=max_tokens,
    )


def deep_merge(base: dict, extra: dict) -> dict:
    """把 extra 深合并进 base（就地修改并返回 base）。

    规则：dict 递归合并；list 与标量整体替换（联网参数常写成 `tools: [...]`，
    合并列表容易造出两边都沾一半的畸形参数；整体替换语义更可预期）。
    """
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def build_body(cfg: DirectConfig, messages: list[dict], *,
               stream: bool, max_tokens: int | None = None,
               web_search: bool | None = None) -> dict:
    """组装请求体：基础键固定，联网参数按开关深合并进去。

    Args:
        cfg: 生效配置。
        messages: [{role, content}]。
        stream: 是否流式。
        max_tokens: 输出上限；None 用配置值。
        web_search: 是否带附加参数；None 用配置里的 web_search_enabled。

    Returns:
        请求体 dict（不含任何凭据）。
    """
    body: dict = {
        "model": cfg.model,
        "messages": messages,
        "stream": bool(stream),
        "max_tokens": int(max_tokens or cfg.max_tokens),
    }
    if stream:
        # 不带 include_usage 时多数网关不在流里给 usage，用量账本会一直空
        body["stream_options"] = {"include_usage": True}
    use_extra = cfg.web_search_enabled if web_search is None else bool(web_search)
    if use_extra and cfg.extra_body:
        deep_merge(body, cfg.extra_body)
    return body


class DirectLLM:
    """一次直连模型调用的执行器（流式与短调用两种用法）。

    Attributes:
        cfg: 生效配置。
        session_id: 会话 id（只进错误上下文，便于按会话排查）。
        usage: 最近一次调用拿到的 usage（网关未上报时为 {}）。
        finish_reason: 最近一次调用的结束原因（网关未给时为 None）。
    """

    def __init__(self, cfg: DirectConfig, session_id: int | str | None = None):
        self.cfg = cfg
        self.session_id = str(session_id) if session_id is not None else ""
        self.usage: dict = {}
        self.finish_reason: str | None = None

    # -- 内部：错误与请求 ------------------------------------------------

    def _http_error(self, status: int, text: str) -> QxcError:
        """把网关 HTTP 状态转成注册表错误码（原文只截断进 detail，不透传英文原文）。"""
        detail = _clip_gateway_text(text)
        context = {"status": status, "base_url": self.cfg.base_url, "model": self.cfg.model}
        if status in (401, 403):
            return QxcError("LLM_GATEWAY_AUTH", **context, detail=detail)
        if status == 404:
            return QxcError("LLM_GATEWAY_MODEL_MISSING", **context, detail=detail)
        if 300 <= status < 400:
            # 网关被反代到登录页/跳转：本质是地址配错，按网关错误报，明细说清是跳转
            return QxcError("LLM_GATEWAY_ERROR", **context,
                            detail=_clip_gateway_text(f"网关返回了跳转（HTTP {status}）：{text}"))
        return QxcError("LLM_GATEWAY_ERROR", **context, detail=detail)

    def _transport_error(self, exc: Exception) -> QxcError:
        """连接失败/超时 → LLM_GATEWAY_ERROR（带中文说明，detail 留类型名便于排查）。"""
        reason = _clip_gateway_text(f"{type(exc).__name__}: {exc}", 140)
        return QxcError(
            "LLM_GATEWAY_ERROR", status=0, base_url=self.cfg.base_url, model=self.cfg.model,
            detail=_clip_gateway_text(f"{type(exc).__name__}: {exc}"),
            ai_note=("直连模型网关不可达：域名解析失败、端口不通、证书错误或被网络策略拦截，"
                     f"请求没有送达 {self.cfg.base_url}/chat/completions（原因：{reason}）。"),
            fix=("确认「系统设置 → 模型网关」里的网关地址能在浏览器/curl 打开（形如 https://网关域名/v1），"
                 "并先用 POST /api/settings/llm/test 自检连通性；地址正确后再重发。"),
        )

    def _web_search_param_error(self, status: int, err_text: str) -> QxcError:
        """联网附加参数（extra_body）与网关/模型不兼容 → 明确报错与模板切换指引。"""
        clipped = _clip_gateway_text(err_text, 160)
        return QxcError(
            "LLM_GATEWAY_ERROR",
            status=status,
            base_url=self.cfg.base_url,
            model=self.cfg.model,
            detail=_clip_gateway_text(err_text),
            ai_note=(
                f"当前请求携带了联网附加参数（{list(self.cfg.extra_body.keys())}），"
                f"网关 {self.cfg.base_url} 对模型 {self.cfg.model} 返回 HTTP {status} 拒绝了参数格式"
                f"（详情：{clipped}）。"
            ),
            fix=(
                "请点击对话顶栏模型标签打开「大模型配置与切换」，在「联网搜索与附加参数」中按当前网关/模型"
                "点选匹配的一键模板（例如 Gemini/CPA、DeepSeek 官方搜索、阿里云百炼或 留空 {}），"
                "若网关已在服务端自动联网或该代理模型不接受扩展 tools，请选择「网关内置 / 留空 {}」后重试。"
            ),
        )

    def _timeout_error(self) -> QxcError:
        """无输出超时错误（把实际秒数写进文案，让用户知道可以调哪个配置）。"""
        seconds = max(1, int(round(idle_timeout_seconds())))
        return QxcError("LLM_NO_OUTPUT_TIMEOUT", seconds=seconds, session_id=self.session_id or "（当前会话）")

    def _headers(self, stream: bool = True) -> dict:
        """请求头：Bearer 鉴权 + 厂商兼容扩展头（密钥不出现在日志与错误里）。

        Args:
            stream: True 时声明接受事件流（部分网关据此切到流式输出）。
        """
        headers = {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        if self.cfg.extra_headers:
            for k, v in self.cfg.extra_headers.items():
                if k and v and k.lower() not in {"authorization", "content-type", "accept"}:
                    headers[k] = v
        return headers

    def _url(self) -> str:
        """拼 /chat/completions（base_url 已是 .../v1 形态，末尾斜杠已剥掉）。"""
        return f"{self.cfg.base_url}/chat/completions"

    def _absorb_chunk(self, obj: dict, round_state: dict | None = None) -> list[dict]:
        """把一条 SSE JSON 转成内部事件列表，并记录 usage / finish_reason / 内置工具调用。

        Args:
            obj: 一条 SSE 的 JSON 载荷。
            round_state: 可选单轮缓存字典（收集 tool_calls / content / reasoning 供 $web_search 续轮）。

        Returns:
            [{"type": "text_delta"|"reasoning_delta"|"usage", "data": {...}}]
        """
        events: list[dict] = []
        if isinstance(obj.get("usage"), dict):
            self.usage = obj["usage"]
            events.append({"type": "usage", "data": obj["usage"]})
        for choice in obj.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") or {}
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                if round_state is not None:
                    round_state["reasoning"].append(reasoning)
                events.append({"type": "reasoning_delta", "data": {"text": reasoning}})
            content = delta.get("content")
            if isinstance(content, str) and content:
                if round_state is not None:
                    round_state["content"].append(content)
                events.append({"type": "text_delta", "data": {"text": content}})
            if round_state is not None and isinstance(delta.get("tool_calls"), list):
                tc_map = round_state["tool_calls"]
                for tc in delta["tool_calls"]:
                    if not isinstance(tc, dict):
                        continue
                    idx = tc.get("index", 0)
                    entry = tc_map.setdefault(
                        idx,
                        {"id": "", "type": "builtin_function", "function": {"name": "", "arguments": ""}},
                    )
                    if tc.get("id"):
                        entry["id"] = str(tc["id"])
                    if tc.get("type"):
                        entry["type"] = str(tc["type"])
                    fn = tc.get("function") or {}
                    if isinstance(fn, dict):
                        if fn.get("name"):
                            entry["function"]["name"] = str(fn["name"])
                        if isinstance(fn.get("arguments"), str):
                            entry["function"]["arguments"] += fn["arguments"]
            if choice.get("finish_reason"):
                self.finish_reason = str(choice["finish_reason"])
        return events

    # -- 对外：流式 ------------------------------------------------------

    async def stream(self, messages: list[dict], *, max_tokens: int | None = None,
                     web_search: bool | None = None,
                     stop_event: threading.Event | None = None) -> AsyncIterator[dict]:
        """流式调用并产出增量事件（支持 Moonshot `$web_search` 两轮 tool_calls 自动闭环）。

        Args:
            messages: 对话消息。
            max_tokens: 输出上限（None 用配置值）。
            web_search: 是否带附加（联网）参数；None 用配置开关。
            stop_event: 取消信号（置位后尽快结束，抛 StreamCancelled）。

        Yields:
            {"type": "text_delta"|"reasoning_delta"|"usage", "data": {...}}

        Raises:
            QxcError: LLM_GATEWAY_AUTH / LLM_GATEWAY_MODEL_MISSING / LLM_GATEWAY_ERROR /
                LLM_NO_OUTPUT_TIMEOUT。
            StreamCancelled: stop_event 被置位。
        """
        conv_messages = [dict(m) for m in messages]
        use_extra = self.cfg.web_search_enabled if web_search is None else bool(web_search)
        # 读超时交给"无增量超时"自己管（见 _iter_sse）：httpx 的 read timeout 是"两次收到字节之间"，
        # 与用户能理解的"模型多久没吐字"不是同一件事，两套一起设会互相抢先、报出错误的错误码。
        timeout = httpx.Timeout(None, connect=CONNECT_TIMEOUT)
        yielded_any = False
        try:
            for _round_idx in range(MAX_BUILTIN_SEARCH_ROUNDS):
                body = build_body(
                    self.cfg,
                    conv_messages,
                    stream=True,
                    max_tokens=max_tokens,
                    web_search=web_search,
                )
                self.finish_reason = None
                round_state: dict = {"tool_calls": {}, "content": [], "reasoning": []}
                for force_ipv4 in (False, True):
                    client_kw: dict = {"timeout": timeout}
                    if force_ipv4:
                        client_kw["transport"] = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
                    try:
                        async with httpx.AsyncClient(**client_kw) as client:
                            req_body = body
                            for attempt in range(2):
                                async with client.stream("POST", self._url(), json=req_body, headers=self._headers()) as resp:
                                    if resp.status_code >= 400:
                                        raw = await resp.aread()
                                        err_text = raw.decode("utf-8", "replace")
                                        low = err_text.lower()
                                        # 优先诊断联网参数（extra_body）格式不匹配，避免白浪费一次 stream_options 重试
                                        if (
                                            resp.status_code in (400, 422)
                                            and use_extra
                                            and self.cfg.extra_body
                                            and any(k in low for k in _WEB_SEARCH_ERR_KEYWORDS)
                                        ):
                                            raise self._web_search_param_error(resp.status_code, err_text)
                                        # 兼容兜底：部分 OpenAI 兼容网关拒绝 stream_options（HTTP 400），
                                        # 仅在首次携带 stream_options 且错误提示参数不识别时自动剔除后重试一次。
                                        if (
                                            attempt == 0
                                            and resp.status_code == 400
                                            and "stream_options" in req_body
                                            and any(k in low for k in ("stream_options", "unrecognized", "unknown", "invalid"))
                                        ):
                                            req_body = {k: v for k, v in req_body.items() if k != "stream_options"}
                                            continue
                                        if (
                                            resp.status_code in (400, 422)
                                            and use_extra
                                            and self.cfg.extra_body
                                            and any(k in low for k in ("unrecognized", "unknown", "unsupported", "invalid"))
                                        ):
                                            raise self._web_search_param_error(resp.status_code, err_text)
                                        raise self._http_error(resp.status_code, err_text)
                                    async for event in self._iter_sse(resp, stop_event, round_state=round_state):
                                        yielded_any = True
                                        yield event
                                    break
                        break
                    except httpx.ConnectError as exc:
                        if not force_ipv4 and not yielded_any and _is_ipv6_connect_error(exc, self.cfg.base_url):
                            continue
                        raise

                tc_map = round_state["tool_calls"]
                ordered_tcs = [tc_map[k] for k in sorted(tc_map)]
                if (
                    self.finish_reason == "tool_calls"
                    and ordered_tcs
                    and all((tc.get("function") or {}).get("name") == "$web_search" for tc in ordered_tcs)
                ):
                    assistant_msg: dict = {
                        "role": "assistant",
                        "content": "".join(round_state["content"]),
                        "tool_calls": ordered_tcs,
                    }
                    if round_state["reasoning"]:
                        assistant_msg["reasoning_content"] = "".join(round_state["reasoning"])
                    conv_messages.append(assistant_msg)
                    for tc in ordered_tcs:
                        conv_messages.append({
                            "role": "tool",
                            "tool_call_id": tc.get("id") or "",
                            "name": "$web_search",
                            "content": (tc.get("function") or {}).get("arguments") or "{}",
                        })
                    continue
                return
        except QxcError:
            raise
        except (StreamCancelled, asyncio.CancelledError):
            raise
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from exc

    async def _iter_sse(self, resp: httpx.Response,
                        stop_event: threading.Event | None,
                        *, round_state: dict | None = None) -> AsyncIterator[dict]:
        """逐行解析 SSE，并用「无增量超时」守住卡死场景。

        Args:
            resp: 已建立的成功响应（status < 400）。
            stop_event: 取消信号。
            round_state: 可选单轮工具调用累积器。

        Yields:
            同 stream()。
        """
        iterator = resp.aiter_lines().__aiter__()
        while True:
            if stop_event is not None and stop_event.is_set():
                raise StreamCancelled()
            try:
                line = await asyncio.wait_for(iterator.__anext__(), timeout=idle_timeout_seconds())
            except StopAsyncIteration:
                return
            except asyncio.TimeoutError as exc:
                raise self._timeout_error() from exc
            text = (line or "").strip()
            if not text or text.startswith(":") or not text.startswith("data:"):
                continue  # 心跳/注释/event: 行：SSE 里没有载荷，跳过
            payload = text[5:].strip()
            if payload in ("[DONE]", "DONE"):
                return
            try:
                obj = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("error"):
                # 网关用 200 + error 载荷报错（常见于限流/额度不足），按状态码缺失处理
                err = obj["error"]
                detail = err.get("message") if isinstance(err, dict) else str(err)
                raise self._http_error(502, str(detail or err))
            for event in self._absorb_chunk(obj, round_state=round_state):
                yield event

    # -- 对外：短调用 ----------------------------------------------------

    async def complete(self, messages: list[dict], *, max_tokens: int = SHORT_MAX_TOKENS,
                       web_search: bool | None = False) -> str:
        """非流式短调用（意图识别、结构化抽取用），返回模型正文文本。

        Args:
            messages: 对话消息。
            max_tokens: 输出上限（默认 300，足够返回一个 JSON）。
            web_search: 是否带附加参数；默认 False——意图识别不该触发联网检索。

        Raises:
            QxcError: 网关类错误（同 stream）。
        """
        body = build_body(self.cfg, messages, stream=False, max_tokens=max_tokens,
                          web_search=web_search)
        timeout = httpx.Timeout(None, connect=CONNECT_TIMEOUT)
        try:
            resp = None
            for force_ipv4 in (False, True):
                client_kw: dict = {"timeout": timeout}
                if force_ipv4:
                    client_kw["transport"] = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
                try:
                    async with httpx.AsyncClient(**client_kw) as client:
                        resp = await asyncio.wait_for(
                            client.post(self._url(), json=body, headers=self._headers(stream=False)),
                            timeout=idle_timeout_seconds(),
                        )
                    break
                except httpx.ConnectError as exc:
                    if not force_ipv4 and _is_ipv6_connect_error(exc, self.cfg.base_url):
                        continue
                    raise
        except asyncio.TimeoutError as exc:
            # 非流式没有增量可数，"一直没响应"就是超时：同样报 LLM_NO_OUTPUT_TIMEOUT
            raise self._timeout_error() from exc
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from exc
        if resp.status_code >= 400:
            raise self._http_error(resp.status_code, resp.text)
        try:
            payload = resp.json()
        except ValueError as exc:
            raise QxcError("LLM_GATEWAY_ERROR", status=resp.status_code, base_url=self.cfg.base_url,
                           model=self.cfg.model,
                           detail=_clip_gateway_text(f"网关返回的不是 JSON：{resp.text[:200]}")) from exc
        if isinstance(payload.get("usage"), dict):
            self.usage = payload["usage"]
        choices = payload.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise QxcError("LLM_GATEWAY_ERROR", status=resp.status_code, base_url=self.cfg.base_url,
                           model=self.cfg.model,
                           detail=_clip_gateway_text(f"网关响应里没有 choices：{resp.text[:200]}"))
        choice = choices[0]
        if choice.get("finish_reason"):
            self.finish_reason = str(choice["finish_reason"])
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            # 少数网关把正文拆成块数组：拼成纯文本
            content = "".join(str(part.get("text") or "") for part in content
                              if isinstance(part, dict))
        return str(content or "")


def _clip_gateway_text(text: object, limit: int = 200) -> str:
    """把网关原文压成一行并截断（进 error.context.detail，不进 msg）。"""
    flat = " ".join(str(text or "").split())
    return flat[:limit] or "网关未返回可读的错误内容"
