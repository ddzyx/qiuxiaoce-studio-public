"""内置大模型网关预设清单与官网最新模型自动发现服务。

所属：球小策 Studio 后端（app/services）。
职责：
- 集中维护 8 个 OpenAI 协议兼容模型网关预设（DeepSeek / 智谱 / Kimi 官方 / 硅基流动 /
  阿里云百炼 / 火山方舟 / 本机 Ollama / 自定义兼容网关），持续对齐官方最新主流模型；
- 提供实时模型探测（`discover_models`）与 24 小时本机缓存（`DATA_DIR/cache/llm_models_cache.json`）：
  按 `base_url` 请求 `{base_url}/models`（Ollama 优先 `/api/tags`），自动过滤非对话模型并按版本/时间排序；
- 仅保存公开网关地址、推荐模型清单与非机密模型缓存，绝不存储或透传任何 API Key。
"""
from __future__ import annotations

import copy
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .. import config as app_config

DEFAULT_PRESET_ID = "deepseek"
CACHE_TTL_SECONDS = 86400  # 24 小时
MAX_PROBE_RESPONSE_BYTES = 2 * 1024 * 1024  # 模型探测响应上限 2MB
_BLOCKED_METADATA_HOSTS = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
    "instance-data.ec2.internal",
})
_CLOUD_METADATA_IPS = frozenset({
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_FORBIDDEN_LOCAL_PORTS = frozenset({22, 3306, 5432, 6379, 8620, 8601, 8629, 9222, 9223})

_NON_CHAT_KEYWORDS = (
    "embed",
    "rerank",
    "tts",
    "whisper",
    "asr",
    "audio",
    "speech",
    "moderation",
    "dall-e",
    "flux",
    "sdxl",
    "stable-diffusion",
    "cogview",
    "wanx",
    "video",
    "ocr",
    "bge-",
    "bce-",
    "realtime",
    "transcribe",
    "gpt-image",
    "-image",
    "imagine",
    "imagen",
    "midjourney",
    "sora",
    "veo",
    "kling",
)

WEB_SEARCH_TEMPLATES: list[dict] = [
    {
        "id": "deepseek",
        "label": "DeepSeek 官方搜索",
        "badge": "官方内置",
        "hint": "仅适用于 DeepSeek 系列：通过 tools 传入 deepseek_web_search，模型按需主动检索实时情报。",
        "extra_body": {"tools": [{"type": "deepseek_web_search", "name": "deepseek_web_search"}]},
    },
    {
        "id": "zhipu",
        "label": "智谱联网搜索",
        "badge": "官方内置",
        "hint": "适用于智谱 GLM 系列：通过 web_search 工具开启服务端联网检索（search_pro 增强检索可能产生少量搜索计费）。",
        "extra_body": {"tools": [{"type": "web_search", "web_search": {"enable": True, "search_engine": "search_pro", "search_result": True}}]},
    },
    {
        "id": "dashscope",
        "label": "阿里云百炼联网",
        "badge": "官方内置",
        "hint": "适用于通义千问（Qwen）兼容模式：通过 enable_search: true 开启服务端实时检索。",
        "extra_body": {"enable_search": True},
    },
    {
        "id": "gemini",
        "label": "Gemini 专用搜索",
        "badge": "Google 专用",
        "hint": "仅适用于 Gemini 系列模型！传入 google_search 工具启用联网；切勿用于 Kimi、DeepSeek、Grok、GPT 等非 Gemini 模型。",
        "extra_body": {"tools": [{"google_search": {}}]},
    },
    {
        "id": "kimi",
        "label": "Kimi 官方内置搜索",
        "badge": "Moonshot 官方",
        "hint": "适用于 Moonshot 官方（api.moonshot.cn/v1）：使用 builtin_function $web_search，本工作台已内置两轮搜索自动回传；若在第三方反代遇到 400 请改选留空 {}。",
        "extra_body": {"tools": [{"type": "builtin_function", "function": {"name": "$web_search"}}]},
    },
    {
        "id": "grok",
        "label": "Grok / xAI 搜索",
        "badge": "xAI 专用",
        "hint": "适用于 xAI Grok Chat Completions 接口：通过 search_parameters 开启实时搜索（第三方反代若不支持可改选留空 {}）。",
        "extra_body": {"search_parameters": {"mode": "on"}},
    },
    {
        "id": "openrouter",
        "label": "OpenRouter 联网",
        "badge": "聚合路由",
        "hint": "OpenRouter 传入 plugins:[{id:'web'}]（或直接在模型标识末尾加 :online）开启全网搜索。",
        "extra_body": {"plugins": [{"id": "web"}]},
    },
    {
        "id": "openai_search",
        "label": "OpenAI 原生搜索",
        "badge": "原生兼容",
        "hint": "OpenAI /chat/completions 搜索参数（需选用带 search 的模型或支持该字段的兼容网关）。",
        "extra_body": {"web_search_options": {}},
    },
    {
        "id": "gateway_managed",
        "label": "网关内置 / 留空 {}",
        "badge": "Bot / 自管",
        "hint": "适用于豆包智能体（bot-xxx）、已由代理服务端自动联网、或会拒绝非标准联网字段的模型（如 Kimi K3.1 反代 / Claude / 普通 GPT）。",
        "extra_body": {},
    },
]

_PRESETS: list[dict] = [
    {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "badge": "按量付费",
        "badge_tone": "green",
        "tagline": "仅支持按量付费（无 Coding 套餐），充 10 元能分析几百场，官方内置联网",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-flash",
        "models": [
            {"id": "deepseek-flash", "label": "DeepSeek-V4.1-Flash（日常推荐，快且稳）"},
            {"id": "deepseek-v4-pro", "label": "DeepSeek-V4-Pro（旗舰深度推演）"},
        ],
        "requires_key": True,
        "key_placeholder": "sk-...",
        "key_url": "https://platform.deepseek.com/api_keys",
        "key_steps": [
            "点击「去官网领 Key」用手机号登录 DeepSeek 开放平台",
            "左侧点「API keys」→「创建 API key」，复制 sk- 开头的密钥",
            "DeepSeek 仅支持按量付费，账户充值 10 元即可用很久，粘贴密钥即可自动启用",
        ],
        "web_search_support": "auto_param",
        "web_search_badge": "官方联网",
        "web_search_hint": "已预填 DeepSeek 官方内置搜索工具（deepseek_web_search），模型会按需联网检索实时信息，无需本地另装插件。",
        "default_web_search": True,
        "default_extra_body": {"tools": [{"type": "deepseek_web_search", "name": "deepseek_web_search"}]},
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM（Coding 套餐）",
        "badge": "包月套餐",
        "badge_tone": "blue",
        "tagline": "GLM Coding Plan 包月套餐（按量 API 较贵），也兼容免费尝鲜模型",
        "base_url": "https://open.bigmodel.cn/api/coding/paas/v4",
        "default_model": "glm-4.7",
        "models": [
            {"id": "glm-4.7", "label": "GLM-4.7（Coding 套餐主力模型）"},
            {"id": "glm-5", "label": "GLM-5（最新旗舰智能体）"},
            {"id": "glm-5.3-flash", "label": "GLM-5.3-Flash（高速长上下文）"},
            {"id": "glm-4.7-flash", "label": "GLM-4.7-Flash（免费尝鲜模型）"},
        ],
        "requires_key": True,
        "key_placeholder": "粘贴智谱 API Key",
        "key_url": "https://bigmodel.cn/glm-coding",
        "key_steps": [
            "点击「去官网领 Key」前往智谱 GLM Coding Plan 套餐页并登录",
            "开通套餐或领取体验后，进入控制台「API Keys」新建并复制密钥",
            "本预设已默认填入 Coding Plan 专属地址（/api/coding/paas/v4），粘贴密钥即可",
        ],
        "web_search_support": "auto_param",
        "web_search_badge": "官方联网",
        "web_search_hint": "已预填智谱官方 web_search 参数（search_pro）；模型可主动检索最新战报与伤停，注意搜索调用可能单独计费。",
        "default_web_search": True,
        "default_extra_body": {"tools": [{"type": "web_search", "web_search": {"enable": True, "search_engine": "search_pro", "search_result": True}}]},
    },
    {
        "id": "kimi",
        "name": "Kimi（Coding 套餐）",
        "badge": "包月套餐",
        "badge_tone": "blue",
        "tagline": "Kimi Code 会员包月套餐（sk-kimi- 密钥），1M 长上下文与深度推理",
        "base_url": "https://api.kimi.com/coding/v1",
        "default_model": "kimi-for-coding",
        "models": [
            {"id": "kimi-for-coding", "label": "Kimi-For-Coding（Coding 套餐主力）"},
            {"id": "k3.1-pro", "label": "K3.1-Pro（多模态旗舰，视套餐开通）"},
            {"id": "k3.1-pro-highspeed", "label": "K3.1-Pro-Highspeed（极速版）"},
        ],
        "requires_key": True,
        "key_placeholder": "sk-kimi-...",
        "key_url": "https://www.kimi.com/code/console",
        "key_steps": [
            "点击「去官网领 Key」登录 Kimi Code 控制台（需开通会员或试用）",
            "进入 API Key 管理页新建并复制 sk-kimi- 开头的专属密钥",
            "粘贴密钥后会自动匹配套餐可用模型，直接测试连接即可",
        ],
        "web_search_support": "manual",
        "web_search_badge": "套餐接口",
        "web_search_hint": "Kimi Code 套餐接口（https://api.kimi.com/coding/v1）在 /v1/chat/completions 不支持旧版 $web_search，附加参数默认留空 {}；若需模型自带实时联网搜索，建议切换 DeepSeek / 智谱 / 百炼。",
        "default_web_search": True,
        "default_extra_body": {},
    },
    {
        "id": "siliconflow",
        "name": "硅基流动",
        "badge": "多模型聚合",
        "badge_tone": "blue",
        "tagline": "新号常送体验额度，一个密钥切换多家开源大模型",
        "base_url": "https://api.siliconflow.cn/v1",
        "default_model": "deepseek-ai/DeepSeek-V4.1-Flash",
        "models": [
            {"id": "deepseek-ai/DeepSeek-V4.1-Flash", "label": "DeepSeek-V4.1-Flash（主力推荐）"},
            {"id": "deepseek-ai/DeepSeek-V4-Pro", "label": "DeepSeek-V4-Pro（旗舰深度推演）"},
            {"id": "Qwen/Qwen3-235B-A22B", "label": "Qwen3-235B（通义开源旗舰）"},
            {"id": "Qwen/Qwen3-32B", "label": "Qwen3-32B（高性价比推理）"},
        ],
        "requires_key": True,
        "key_placeholder": "sk-...",
        "key_url": "https://cloud.siliconflow.cn/account/ak",
        "key_steps": [
            "注册并登录硅基流动控制台",
            "打开「API 密钥」→「新建 API 密钥」",
            "复制密钥粘贴到下方输入框",
        ],
        "web_search_support": "none",
        "web_search_badge": "不支持联网",
        "web_search_hint": "硅基流动标准推理接口暂不提供官方联网搜索能力，无法核实临场伤停与最新新闻；正式赛前分析建议改用 DeepSeek、智谱、百炼或支持联网的网关。",
        "default_web_search": False,
        "default_extra_body": {},
    },
    {
        "id": "dashscope",
        "name": "通义千问（百炼 Coding 套餐）",
        "badge": "包月套餐",
        "badge_tone": "amber",
        "tagline": "阿里云百炼 Coding Plan 包月套餐（sk-sp- 专属 Key），集成通义/GLM/Kimi 等模型",
        "base_url": "https://coding.dashscope.aliyuncs.com/v1",
        "default_model": "qwen3.7-plus",
        "models": [
            {"id": "qwen3.7-plus", "label": "Qwen3.7-Plus（Coding 套餐主力）"},
            {"id": "qwen3.6-plus", "label": "Qwen3.6-Plus（通用均衡）"},
            {"id": "qwen3-coder", "label": "Qwen3-Coder（推理编程）"},
            {"id": "glm-5", "label": "GLM-5（百炼套餐兼容）"},
            {"id": "kimi-k2.5", "label": "Kimi-K2.5（百炼套餐兼容）"},
        ],
        "requires_key": True,
        "key_placeholder": "sk-sp-...",
        "key_url": "https://bailian.console.aliyun.com/",
        "key_steps": [
            "点击「去官网领 Key」登录阿里云百炼控制台并开通 Coding Plan 包月套餐",
            "在控制台创建 Coding Plan 专属 API Key（以 sk-sp- 开头，勿与按量 Key 混用）",
            "粘贴 sk-sp- 密钥到下方即可直连百炼套餐通道",
        ],
        "web_search_support": "auto_param",
        "web_search_badge": "官方联网",
        "web_search_hint": "已预填阿里云百炼兼容模式联网开关（enable_search: true），可直接联网核实赛前新闻与阵容动态。",
        "default_web_search": True,
        "default_extra_body": {"enable_search": True},
    },
    {
        "id": "volcengine",
        "name": "豆包（火山方舟 Coding 套餐）",
        "badge": "包月套餐",
        "badge_tone": "amber",
        "tagline": "火山方舟 Coding Plan 编程包月套餐，独立额度不与按量混扣",
        "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
        "default_model": "ark-code-latest",
        "models": [
            {"id": "ark-code-latest", "label": "Ark-Code-Latest（方舟 Coding 套餐默认模型）"},
            {"id": "doubao-seed-2.1-pro", "label": "Doubao-Seed-2.1-Pro（最新旗舰）"},
            {"id": "doubao-seed-2.1-turbo", "label": "Doubao-Seed-2.1-Turbo（高速均衡）"},
        ],
        "requires_key": True,
        "key_placeholder": "粘贴方舟 Coding Plan API Key",
        "key_url": "https://console.volcengine.com/ark",
        "key_steps": [
            "点击「去官网领 Key」登录火山引擎方舟控制台，开通 Coding Plan 包月套餐",
            "在「API Key 管理」创建套餐专用密钥（勿与按量通用端点 /api/v3 混扣）",
            "如使用按量 Bot 联网应用，可切回 /api/v3 并在模型标识填 bot-xxx",
        ],
        "web_search_support": "bot_required",
        "web_search_badge": "需建 Bot 应用",
        "web_search_hint": "火山方舟基础模型在 /chat/completions 默认不联网：如需联网核实，请在方舟控制台创建开启「联网内容插件」的 Bot 应用，并将模型标识填为 bot-xxx（附加参数保持 {}）。",
        "default_web_search": True,
        "default_extra_body": {},
    },
    {
        "id": "ollama",
        "name": "本机 Ollama（完全离线免费）",
        "badge": "零费用",
        "badge_tone": "green",
        "tagline": "利用本机显卡离线运行，无需密钥、零接口费用",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen3:8b",
        "models": [
            {"id": "qwen3:8b", "label": "Qwen3 8B（本机日常推荐）"},
            {"id": "qwen3:32b", "label": "Qwen3 32B（高配显存进阶）"},
            {"id": "deepseek-r1:8b", "label": "DeepSeek-R1 8B（本机推理）"},
        ],
        "requires_key": False,
        "key_placeholder": "本机无需真实密钥（留空即可）",
        "key_url": "https://ollama.com/",
        "key_steps": [
            "本机安装并启动 Ollama，运行 ollama pull qwen3:8b",
            "无需申请任何网络 API Key",
            "直接点击「测试连接并启用」即可",
        ],
        "web_search_support": "none",
        "web_search_badge": "纯离线无联网",
        "web_search_hint": "本机 Ollama 为完全离线推理，无任何实时联网搜索能力；仅适合基于本地已挂载数据包做离线研究或隐私测试。",
        "default_web_search": False,
        "default_extra_body": {},
    },
    {
        "id": "custom",
        "name": "自定义兼容网关（高级）",
        "badge": "自由接入",
        "badge_tone": "neutral",
        "tagline": "填入任意开放兼容网关地址（自建代理或企业内网等）",
        "base_url": "",
        "default_model": "",
        "models": [],
        "requires_key": True,
        "key_placeholder": "sk-...",
        "key_url": "",
        "key_steps": [
            "向你的模型服务商获取兼容 /v1 接口的网关地址、访问密钥与模型标识",
            "选好具体模型后，系统会按所选模型自动匹配对应的联网搜索参数（绝不混用其他模型参数），也可手动切换一键模板",
        ],
        "web_search_support": "manual",
        "web_search_badge": "需配联网参数",
        "web_search_hint": "自定义网关不同模型的联网写法各自不同（如 Gemini 用 google_search、DeepSeek 用 deepseek_web_search、通义用 enable_search）；切换模型后会自动按模型匹配，若反代不支持或已服务端托管请留空 {}。",
        "default_web_search": True,
        "default_extra_body": {},
    },
]

_BASE_URL_RE = re.compile(r"^https?://[^\s/]+(:\d+)?(/[^\s]*)?$")


def _normalize_url(url: str | None) -> str:
    """规范化网关地址用于缓存键与同源判断。"""
    return str(url or "").strip().rstrip("/").lower()


def _url_host(url: str | None) -> str:
    """提取 URL 主机（含端口，小写），解析失败返回空串。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        return (urllib.parse.urlsplit(raw).netloc or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def _url_origin(url: str | None) -> tuple[str, str, int] | None:
    """提取 HTTP(S) URL 的规范同源三元组 (scheme, hostname, port)，拒绝含凭据段或非法端口。"""
    raw = str(url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    try:
        parsed = urllib.parse.urlsplit(raw)
        port = parsed.port
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, int(port))


def _iter_unwrapped_ips(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """递归拆解 IPv6 的 ipv4_mapped、sixtofour、teredo 内嵌地址，返回含自身在内的全部待检地址。"""
    out: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [addr]
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            out.extend(_iter_unwrapped_ips(addr.ipv4_mapped))
        if addr.sixtofour is not None:
            out.extend(_iter_unwrapped_ips(addr.sixtofour))
        if addr.teredo is not None:
            server_ip, client_ip = addr.teredo
            out.extend(_iter_unwrapped_ips(server_ip))
            out.extend(_iter_unwrapped_ips(client_ip))
    return out


def _is_pure_loopback(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """判断地址是否为纯本机环回地址（127.0.0.0/8、::1 或 ::ffff:127.0.0.0/104）。"""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, *, is_ollama: bool) -> bool:
    """判断解析出的 IP 是否命中 SSRF 阻断策略。

    - 本机 Ollama 目标仅豁免纯本机环回地址，阻断私网、链路本地与云元数据；
    - 非本机 Ollama 目标统一用 not addr.is_global 判定并排除多播/保留/未指定等一切非公网单播 IP，
      同时递归拆解 IPv6 的 ipv4_mapped、sixtofour、teredo 内嵌地址。
    """
    if is_ollama and _is_pure_loopback(ip_obj):
        return False
    for addr in _iter_unwrapped_ips(ip_obj):
        if str(addr).lower() in _CLOUD_METADATA_IPS:
            return True
        if (
            not addr.is_global
            or addr.is_multicast
            or addr.is_link_local
            or addr.is_loopback
            or addr.is_private
            or addr.is_reserved
            or addr.is_unspecified
        ):
            return True
    return False


def _validate_probe_target_static(base_url: str, *, is_ollama: bool) -> str | None:
    """静态校验模型探测目标地址（阻断云元数据/链路本地，以及非 Ollama 的回环/私网地址）。"""
    origin = _url_origin(base_url)
    if origin is None:
        return "网关地址格式不合法或包含不允许的认证段"
    _scheme, host, _port = origin
    if host in _BLOCKED_METADATA_HOSTS or host.endswith(".metadata.google.internal"):
        return "出于安全策略已阻断对云元数据地址的模型探测"
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        if not is_ollama and (host in ("localhost", "localhost.localdomain") or host.endswith(".localhost")):
            return "出于安全策略已阻断非 Ollama 预设对本机回环地址的模型探测"
        return None
    if _is_blocked_ip(ip_obj, is_ollama=is_ollama):
        return "出于安全策略已阻断对云元数据、链路本地或内网地址的模型探测"
    return None


def _validate_probe_target_dns(base_url: str, *, is_ollama: bool) -> str | None:
    """对域名目标做 DNS 解析复核，阻断解析至云元数据或禁止内网网段的 SSRF。"""
    origin = _url_origin(base_url)
    if origin is None:
        return "网关地址格式不合法"
    _scheme, host, port = origin
    try:
        ipaddress.ip_address(host)
        return None  # IP 字面量已在静态校验覆盖
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        # 离线或域名暂不可解析时不误报 SSRF，交由常规网络连接失败降级处理
        return None
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        try:
            ip_obj = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if _is_blocked_ip(ip_obj, is_ollama=is_ollama):
            return "目标域名解析至云元数据或受限内网地址，出于安全策略已阻断探测"
    return None


class _CrossOriginRedirectBlocked(Exception):
    """模型探测请求遇跨 (scheme, netloc) 重定向，禁止携带凭据自动跳转。"""


def _open_same_origin_json(req: urllib.request.Request, target_origin: tuple[str, str, int], *, timeout: int) -> dict[str, Any]:
    """仅允许同源重定向并限制 2MB 响应体上限的 JSON 请求执行器。"""
    class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req_obj, fp, code, msg, headers, newurl):
            if _url_origin(newurl) != target_origin:
                raise _CrossOriginRedirectBlocked("跨源重定向已阻断")
            return super().redirect_request(req_obj, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(_SameOriginRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:  # noqa: S310 - 网关地址已通过同源与 SSRF 校验
        raw = resp.read(MAX_PROBE_RESPONSE_BYTES + 1)
        if len(raw) > MAX_PROBE_RESPONSE_BYTES:
            raise ValueError("模型探测响应体积超过 2MB 上限")
    payload = json.loads(raw.decode("utf-8", "replace") or "{}")
    return payload if isinstance(payload, dict) else {}


def _cache_file() -> Path:
    """动态读取 DATA_DIR 下的模型缓存文件路径（兼容隔离测试 QXC_DATA_DIR）。"""
    return Path(app_config.DATA_DIR) / "cache" / "llm_models_cache.json"


def _read_cache() -> dict[str, Any]:
    """读取本机模型发现缓存；文件不存在或损坏时返回空 dict。"""
    path = _cache_file()
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_cache(cache_data: dict[str, Any]) -> None:
    """以 0600 权限原子写入模型发现缓存（绝不含任何 API Key）。"""
    path = _cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(cache_data, fh, ensure_ascii=False, indent=2)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            raise
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        # 缓存写入失败不阻塞主流程
        pass


def _is_chat_model(model_id: str) -> bool:
    """判断模型标识是否为对话/推演模型（自动排除向量、语音、生图、OCR、重排等非对话模型）。"""
    mid = str(model_id or "").strip().lower()
    if not mid:
        return False
    return not any(kw in mid for kw in _NON_CHAT_KEYWORDS)


def _version_weight(model_id: str) -> tuple[int, int]:
    """按最新官方世代关键词与数值版本号生成排序权重（越大越靠前）。"""
    low = model_id.lower()
    tier = 0
    if any(k in low for k in ("v4.1", "glm-5.4", "glm-5.3", "glm-5", "qwen4", "seed-2.1", "seed-2")):
        tier = 40
    elif any(k in low for k in ("deepseek-flash", "deepseek-v4", "glm-4.7", "qwen3.8", "qwen-plus", "qwen-max")):
        tier = 30
    elif any(k in low for k in ("qwen3", "seed-1.6", "deepseek-r1")):
        tier = 20
    elif any(k in low for k in ("flash", "pro", "plus", "max")):
        tier = 10

    nums = [int(n) for n in re.findall(r"(\d+)", low)[:3]]
    ver_num = sum(n * (100 ** (2 - idx)) for idx, n in enumerate(nums)) if nums else 0
    return (tier, ver_num)


def _rank_discovered_models(raw_items: list[dict[str, Any]], preset_id: str | None = None) -> list[dict]:
    """过滤非对话模型、复用内置说明标签并按最新优先级排序（上限 200 条）。"""
    preset = find_preset(preset_id) if preset_id else None
    builtin_labels: dict[str, tuple[int, str]] = {}
    if preset:
        for idx, m in enumerate(preset.get("models") or []):
            mid = str(m.get("id") or "").strip()
            if mid:
                builtin_labels[mid] = (idx, str(m.get("label") or mid))

    dedup: dict[str, dict[str, Any]] = {}
    for item in raw_items or []:
        if isinstance(item, str):
            mid = item.strip()
            created = 0
        elif isinstance(item, dict):
            mid = str(item.get("id") or item.get("name") or item.get("model") or "").strip()
            try:
                created = int(item.get("created") or 0)
            except (TypeError, ValueError):
                created = 0
        else:
            continue
        if not mid or not _is_chat_model(mid):
            continue
        prev = dedup.get(mid)
        if prev is None or created > prev["created"]:
            dedup[mid] = {"id": mid, "created": created}

    def _sort_key(row: dict[str, Any]) -> tuple:
        mid = row["id"]
        if mid in builtin_labels:
            # 内置已确认的新一代主流推荐优先排在最前面
            return (1, -builtin_labels[mid][0], row["created"], (99, 9999), mid)
        tier, ver_num = _version_weight(mid)
        return (0, 0, row["created"], (tier, ver_num), mid)

    ranked = sorted(dedup.values(), key=_sort_key, reverse=True)
    result: list[dict] = []
    for row in ranked[:200]:
        mid = row["id"]
        label = builtin_labels[mid][1] if mid in builtin_labels else f"{mid}（官方在线同步）"
        result.append({"id": mid, "label": label, "source": "live"})
    return result


def _match_preset_by_base(base_url: str | None) -> dict | None:
    """根据 base_url 查找对应的内置预设（custom 除外）。"""
    norm = _normalize_url(base_url)
    if not norm:
        return None
    for item in _PRESETS:
        if item["id"] != "custom" and _normalize_url(item.get("base_url")) == norm:
            return item
    return None


def record_discovered_models(base_url: str, raw_items: list[dict[str, Any]], *, preset_id: str | None = None) -> list[dict]:
    """将成功探测到的官方模型列表过滤排序后写入 24 小时本地缓存，返回整理后的列表。"""
    norm = _normalize_url(base_url)
    if not norm or not raw_items:
        return []
    matched = find_preset(preset_id) if preset_id else _match_preset_by_base(norm)
    ranked = _rank_discovered_models(raw_items, matched["id"] if matched else preset_id)
    if not ranked:
        return []
    cache = _read_cache()
    cache[norm] = {
        "updated_at": int(time.time()),
        "models": ranked,
    }
    _write_cache(cache)
    return ranked


def _is_allowed_local_loopback_gateway(base_url: str) -> bool:
    """判断地址是否为显式填写的本机环回本地模型网关（且未命中本机敏感保护端口）。

    仅接受字面量 127.0.0.1 / localhost / ::1，用于放行用户在本机部署的 Ollama、LM Studio、
    vLLM、llama.cpp 或本地网关连接自检；绝不放行任何局域网私网 IP、云元数据 IP 或本机敏感服务端口。
    """
    raw = str(base_url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
        port = parsed.port
    except ValueError:
        return False
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or host not in _LOOPBACK_HOSTS:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    eff_port = int(port) if port is not None else (443 if scheme == "https" else 80)
    blocked_ports = _FORBIDDEN_LOCAL_PORTS | {int(getattr(app_config, "PORT", 8620) or 8620)}
    return eff_port not in blocked_ports


def _is_ollama_target(base_url: str, preset_id: str | None = None) -> bool:
    """判断目标是否为受允许的本机环回 Ollama 服务。

    仅当地址通过 _is_allowed_local_loopback_gateway 严格环回与端口黑名单校验，
    且满足 preset_id == "ollama" 或 port == 11434 时才豁免免密钥环回探测。
    严禁凭子串匹配或 preset_id="ollama" 访问局域网私网 IP 或云元数据 IP。
    """
    if not _is_allowed_local_loopback_gateway(base_url):
        return False
    parsed = urllib.parse.urlparse(str(base_url or "").strip())
    eff_port = int(parsed.port) if parsed.port is not None else (443 if parsed.scheme.lower() == "https" else 80)
    is_preset_ollama = (preset_id or "").strip().lower() == "ollama"
    return is_preset_ollama or eff_port == 11434


def _probe_ollama_tags(base_url: str) -> list[dict[str, Any]]:
    """优先免密钥请求 Ollama 原生 /api/tags 获取已拉取模型清单（禁止跨源重定向且限 2MB）。"""
    target_origin = _url_origin(base_url)
    if target_origin is None:
        raise ValueError("Ollama 地址格式不合法")
    parsed = urllib.parse.urlsplit(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    req = urllib.request.Request(f"{origin}/api/tags")
    payload = _open_same_origin_json(req, target_origin, timeout=4)
    models = payload.get("models")
    if not isinstance(models, list):
        return []
    return [{"id": str(m.get("name") or m.get("model") or "").strip(), "created": 0} for m in models if isinstance(m, dict)]


def _probe_openai_models(base_url: str, api_key: str) -> list[dict[str, Any]]:
    """请求 OpenAI 协议兼容的 {base_url}/models 端点获取在线模型列表（同源才附带扩展头，禁止跨源重定向）。"""
    from ..engine.direct_llm import provider_extra_headers
    from ..engine.dsh_runner import DEFAULT_LLM_BASE_URL, _llm_file_config, _llm_provider

    target_origin = _url_origin(base_url)
    if target_origin is None:
        raise ValueError("网关地址格式不合法")

    file_cfg = _llm_file_config()
    saved_base = (
        str(file_cfg.get("base_url") or "")
        or os.environ.get("QXC_LLM_BASE_URL")
        or DEFAULT_LLM_BASE_URL
    ).strip().rstrip("/")
    saved_origin = _url_origin(saved_base)
    same_origin = bool(saved_origin is not None and target_origin == saved_origin)

    extra = provider_extra_headers(
        base_url,
        provider=_llm_provider() if same_origin else "",
        custom_headers=(
            file_cfg.get("extra_headers")
            if same_origin and isinstance(file_cfg.get("extra_headers"), dict)
            else None
        ),
    )
    headers = {"User-Agent": "QiuXiaoCe-Studio/1.0", **extra}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(f"{base_url.rstrip('/')}/models", headers=headers)
    payload = _open_same_origin_json(req, target_origin, timeout=6)
    items = payload.get("data")
    if not isinstance(items, list):
        items = payload.get("models")
    return items if isinstance(items, list) else []


def discover_models(
    base_url: str | None = None,
    api_key: str | None = None,
    *,
    preset_id: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """实时探测厂商最新可用模型清单（带 24 小时本地缓存、完整同源密钥隔离、SSRF 阻断与无密钥优雅降级）。"""
    matched_preset = find_preset(preset_id) if preset_id else None
    raw_base = (base_url or (matched_preset or {}).get("base_url") or "").strip().rstrip("/")
    if not raw_base or not _BASE_URL_RE.match(raw_base):
        fallback_models = copy.deepcopy((matched_preset or {}).get("models") or [])
        return {
            "ok": False,
            "source": "builtin",
            "reason": "网关地址为空或格式不合法",
            "models": fallback_models,
            "recommended_model": (matched_preset or {}).get("default_model") or (fallback_models[0]["id"] if fallback_models else ""),
        }

    if matched_preset is None:
        matched_preset = _match_preset_by_base(raw_base)
    eff_preset_id = matched_preset["id"] if matched_preset else (preset_id or None)
    norm_base = _normalize_url(raw_base)
    fallback_models = copy.deepcopy((matched_preset or {}).get("models") or [])
    fallback_rec = (matched_preset or {}).get("default_model") or (fallback_models[0]["id"] if fallback_models else "")
    is_ollama = _is_ollama_target(raw_base, eff_preset_id)

    # 0. 静态 SSRF / 云元数据阻断（先于缓存与任何网络探测）
    ssrf_err = _validate_probe_target_static(raw_base, is_ollama=is_ollama)
    if ssrf_err:
        return {
            "ok": False,
            "source": "builtin",
            "reason": ssrf_err,
            "models": fallback_models,
            "recommended_model": fallback_rec,
        }

    # 1. 优先命中 24 小时本机缓存（force_refresh=True 时跳过）
    now_ts = int(time.time())
    if not force_refresh:
        cached_entry = _read_cache().get(norm_base)
        if isinstance(cached_entry, dict):
            updated_at = int(cached_entry.get("updated_at") or 0)
            cached_models = cached_entry.get("models")
            if updated_at > 0 and (now_ts - updated_at) < CACHE_TTL_SECONDS and isinstance(cached_models, list) and cached_models:
                return {
                    "ok": True,
                    "source": "cache",
                    "cached_at": updated_at,
                    "models": copy.deepcopy(cached_models),
                    "recommended_model": cached_models[0].get("id") or fallback_rec,
                }

    # 2. 确定请求密钥：仅当未显式传入且完整 (scheme, hostname, port) 与本机已保存网关完全一致时，
    #    才复用本机已保存密钥，严禁 https→http 协议降级或跨源外泄密钥。
    key_to_use = (api_key or "").strip()
    if not key_to_use and not is_ollama:
        from .settings_service import _engine_api_key, get_llm_config

        saved_origin = _url_origin((get_llm_config() or {}).get("base_url"))
        target_origin = _url_origin(raw_base)
        if saved_origin is not None and target_origin is not None and saved_origin == target_origin:
            key_to_use = _engine_api_key()

    if not key_to_use and not is_ollama:
        return {
            "ok": False,
            "source": "builtin",
            "reason": "未提供对应网关访问密钥，当前使用内置最新推荐清单",
            "models": fallback_models,
            "recommended_model": fallback_rec,
        }

    # 2.5 真实联网探测前再做 DNS 解析复核，阻断域名指向云元数据或禁止内网地址
    dns_err = _validate_probe_target_dns(raw_base, is_ollama=is_ollama)
    if dns_err:
        return {
            "ok": False,
            "source": "builtin",
            "reason": dns_err,
            "models": fallback_models,
            "recommended_model": fallback_rec,
        }

    # 3. 发起实时探测
    raw_items: list[dict[str, Any]] = []
    probe_error = ""
    if is_ollama:
        try:
            raw_items = _probe_ollama_tags(raw_base)
        except _CrossOriginRedirectBlocked:
            probe_error = "目标网关返回跨源重定向，出于安全策略已阻断"
        except Exception as e:  # noqa: BLE001
            probe_error = f"{type(e).__name__}"
        if not raw_items and "跨源重定向" not in probe_error:
            try:
                raw_items = _probe_openai_models(raw_base, key_to_use or "ollama")
                probe_error = ""
            except _CrossOriginRedirectBlocked:
                probe_error = "目标网关返回跨源重定向，出于安全策略已阻断"
            except Exception as e:  # noqa: BLE001
                probe_error = f"{type(e).__name__}"
    else:
        try:
            raw_items = _probe_openai_models(raw_base, key_to_use)
        except _CrossOriginRedirectBlocked:
            probe_error = "目标网关返回跨源重定向，出于安全策略已拒绝携带密钥跳转"
        except urllib.error.HTTPError as e:
            probe_error = f"网关返回 HTTP {e.code}"
        except Exception as e:  # noqa: BLE001
            probe_error = f"连接失败：{type(e).__name__}"

    if probe_error or not raw_items:
        return {
            "ok": False,
            "source": "builtin",
            "reason": probe_error or "网关未返回可用模型列表",
            "models": fallback_models,
            "recommended_model": fallback_rec,
        }

    ranked = record_discovered_models(raw_base, raw_items, preset_id=eff_preset_id)
    if not ranked:
        return {
            "ok": False,
            "source": "builtin",
            "reason": "网关返回模型经筛选后为空",
            "models": fallback_models,
            "recommended_model": fallback_rec,
        }

    return {
        "ok": True,
        "source": "live",
        "fetched_at": int(time.time()),
        "total_raw": len(raw_items),
        "models": ranked,
        "recommended_model": ranked[0]["id"],
    }


def list_presets() -> dict:
    """返回全部内置大模型网关预设清单（深拷贝，并附带 24 小时内的本地已同步在线模型列表与联网模板）。

    Returns:
        {"default_preset_id": "deepseek", "presets": [...], "web_search_templates": [...]}，不含任何真实密钥。
    """
    presets = copy.deepcopy(_PRESETS)
    cache = _read_cache()
    now_ts = int(time.time())
    for item in presets:
        norm = _normalize_url(item.get("base_url"))
        entry = cache.get(norm) if norm else None
        if isinstance(entry, dict):
            updated_at = int(entry.get("updated_at") or 0)
            cached_models = entry.get("models")
            if updated_at > 0 and (now_ts - updated_at) < CACHE_TTL_SECONDS and isinstance(cached_models, list) and cached_models:
                item["cached_models"] = copy.deepcopy(cached_models)
                item["models_synced_at"] = updated_at
    return {
        "default_preset_id": DEFAULT_PRESET_ID,
        "presets": presets,
        "web_search_templates": copy.deepcopy(WEB_SEARCH_TEMPLATES),
    }


_HOST_ALIASES: dict[str, str] = {
    "api.kimi.com": "kimi",
    "api.kimi.ai": "kimi",
    "api.moonshot.cn": "kimi",
    "api.moonshot.ai": "kimi",
    "coding.dashscope.aliyuncs.com": "dashscope",
    "coding-intl.dashscope.aliyuncs.com": "dashscope",
    "dashscope.aliyuncs.com": "dashscope",
    "open.bigmodel.cn": "zhipu",
    "ark.cn-beijing.volces.com": "volcengine",
}


def match_preset_by_url(base_url: str | None) -> dict | None:
    """按网关地址匹配内置厂商预设（兼容各家 Coding 套餐域名与按量域名，未命中非空地址回退 custom）。

    Args:
        base_url: 网关兼容接口地址。

    Returns:
        深拷贝的匹配预设；地址为空时返回 None。
    """
    norm = _normalize_url(base_url)
    if not norm:
        return None
    host = _url_host(norm)
    alias_id = _HOST_ALIASES.get(host)
    if alias_id:
        return find_preset(alias_id)
    for item in _PRESETS:
        if item["id"] == "custom":
            continue
        p_host = _url_host(item.get("base_url"))
        if p_host and host == p_host:
            return copy.deepcopy(item)
    return find_preset("custom")


def recommend_extra_body_for_model(base_url: str | None, model: str | None) -> dict:
    """按网关预设与模型家族推导最合适的默认联网 extra_body（绝不把某家参数强加给所有模型）。

    Args:
        base_url: 网关地址。
        model: 模型标识。

    Returns:
        匹配的联网参数字典（深拷贝）；无对应原生参数时返回 `{}`。
    """
    host = _url_host(base_url)
    if host.startswith("api.moonshot."):
        return {"tools": [{"type": "builtin_function", "function": {"name": "$web_search"}}]}
    if host.startswith("api.kimi."):
        return {}
    matched = match_preset_by_url(base_url)
    if matched and matched.get("id") != "custom":
        return copy.deepcopy(matched.get("default_extra_body") or {})
    m = (model or "").strip().lower()
    if not m:
        return {}
    if "gemini" in m:
        return {"tools": [{"google_search": {}}]}
    if "deepseek" in m:
        return {"tools": [{"type": "deepseek_web_search", "name": "deepseek_web_search"}]}
    if "glm" in m or "chatglm" in m:
        return {"tools": [{"type": "web_search", "web_search": {"enable": True, "search_engine": "search_pro", "search_result": True}}]}
    if "qwen" in m:
        return {"enable_search": True}
    if "grok" in m:
        return {"search_parameters": {"mode": "on"}}
    if "kimi-k2" in m or "moonshot-v1" in m:
        return {"tools": [{"type": "builtin_function", "function": {"name": "$web_search"}}]}
    if "search" in m and any(k in m for k in ("gpt", "o3", "o4", "openai")):
        return {"web_search_options": {}}
    return {}


def find_preset(preset_id: str) -> dict | None:
    """按预设 ID 查找单个大模型网关预设（深拷贝）。

    Args:
        preset_id: 预设标识（如 deepseek / zhipu / ollama）。

    Returns:
        匹配的预设字典；未找到时返回 None。
    """
    target = (preset_id or "").strip().lower()
    if not target:
        return None
    for item in _PRESETS:
        if item["id"] == target:
            return copy.deepcopy(item)
    return None
