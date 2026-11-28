"""内置大模型网关预设清单与官网最新模型自动发现服务。

所属：球小策 Studio 后端（app/services）。
职责：
- 集中维护 7 个 OpenAI 协议兼容模型网关预设（DeepSeek / 智谱 / 硅基流动 /
  阿里云百炼 / 火山方舟 / 本机 Ollama / 自定义兼容网关），持续对齐官方最新主流模型；
- 提供实时模型探测（`discover_models`）与 24 小时本机缓存（`DATA_DIR/cache/llm_models_cache.json`）：
  按 `base_url` 请求 `{base_url}/models`（Ollama 优先 `/api/tags`），自动过滤非对话模型并按版本/时间排序；
- 仅保存公开网关地址、推荐模型清单与非机密模型缓存，绝不存储或透传任何 API Key。
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .. import config as app_config

DEFAULT_PRESET_ID = "deepseek"
CACHE_TTL_SECONDS = 86400  # 24 小时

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
)

_PRESETS: list[dict] = [
    {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "badge": "推荐默认",
        "badge_tone": "green",
        "tagline": "知名度高、分析强，充 10 元能分析几百场",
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
            "账户充值 10 元即可（按量计费极省），把密钥粘贴到下方输入框",
        ],
        "default_web_search": False,
        "default_extra_body": {},
    },
    {
        "id": "zhipu",
        "name": "智谱开放平台（免费尝鲜）",
        "badge": "0 元体验",
        "badge_tone": "blue",
        "tagline": "注册即送免费模型额度，零成本先跑通流程",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4.7-flash",
        "models": [
            {"id": "glm-4.7-flash", "label": "GLM-4.7-Flash（官方免费体验）"},
            {"id": "glm-5.3-flash", "label": "GLM-5.3-Flash（高速长上下文）"},
            {"id": "glm-5", "label": "GLM-5（最新旗舰智能体）"},
            {"id": "glm-4.7", "label": "GLM-4.7（主力通用模型）"},
        ],
        "requires_key": True,
        "key_placeholder": "粘贴智谱 API Key",
        "key_url": "https://open.bigmodel.cn/usercenter/apikeys",
        "key_steps": [
            "点击「去官网领 Key」登录智谱 AI 开放平台",
            "进入「API Keys」页面新建一个密钥并复制",
            "直接粘贴到下方输入框即可免费体验 glm-4.7-flash",
        ],
        "default_web_search": False,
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
        "default_web_search": False,
        "default_extra_body": {},
    },
    {
        "id": "dashscope",
        "name": "通义千问（阿里云百炼）",
        "badge": "新客有额",
        "badge_tone": "amber",
        "tagline": "阿里云百炼兼容模式，新账号有免费试用额度",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": [
            {"id": "qwen-plus", "label": "Qwen-Plus（官方滚动主力，自动指向新版）"},
            {"id": "qwen-max", "label": "Qwen-Max（官方滚动旗舰，复杂深度推演）"},
            {"id": "qwen3.8-flash", "label": "Qwen3.8-Flash（极速低成本）"},
        ],
        "requires_key": True,
        "key_placeholder": "sk-...",
        "key_url": "https://bailian.console.aliyun.com/",
        "key_steps": [
            "登录阿里云百炼控制台并开通模型服务",
            "右上角进入「API-KEY 管理」创建密钥",
            "复制 sk- 密钥粘贴到下方输入框",
        ],
        "default_web_search": False,
        "default_extra_body": {},
    },
    {
        "id": "volcengine",
        "name": "豆包（火山方舟）",
        "badge": "豆包生态",
        "badge_tone": "amber",
        "tagline": "使用字节火山方舟大模型，支持模型标识或推理接入点",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-seed-2.1-pro",
        "models": [
            {"id": "doubao-seed-2.1-pro", "label": "Doubao-Seed-2.1-Pro（最新旗舰，或填接入点）"},
            {"id": "doubao-seed-2.1-turbo", "label": "Doubao-Seed-2.1-Turbo（高速均衡）"},
            {"id": "doubao-seed-1.6", "label": "Doubao-Seed-1.6（自适应思考）"},
        ],
        "requires_key": True,
        "key_placeholder": "粘贴方舟 API Key",
        "key_url": "https://console.volcengine.com/ark",
        "key_steps": [
            "登录火山引擎方舟控制台，开通豆包大模型服务",
            "在「API Key 管理」创建密钥，在「在线推理」或「模型广场」获取模型/接入点标识",
            "粘贴密钥并确认模型标识后测试连接",
        ],
        "default_web_search": False,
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
            "展开下方自定义输入框逐项填写后测试连接",
        ],
        "default_web_search": False,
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
        return (urllib.parse.urlparse(raw).netloc or "").lower()
    except Exception:  # noqa: BLE001
        return ""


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
    """过滤非对话模型、复用内置说明标签并按最新优先级排序（上限 40 条）。"""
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
    for row in ranked[:40]:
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


def _is_ollama_target(base_url: str, preset_id: str | None) -> bool:
    """判断目标是否为本机/局域网 Ollama 服务。"""
    if (preset_id or "").strip().lower() == "ollama":
        return True
    parsed = urllib.parse.urlparse(base_url)
    return parsed.port == 11434 or ":11434" in base_url


def _probe_ollama_tags(base_url: str) -> list[dict[str, Any]]:
    """优先免密钥请求 Ollama 原生 /api/tags 获取已拉取模型清单。"""
    parsed = urllib.parse.urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    req = urllib.request.Request(f"{origin}/api/tags")
    with urllib.request.urlopen(req, timeout=4) as resp:  # noqa: S310 - 本机或显式配置服务
        payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    models = payload.get("models")
    if not isinstance(models, list):
        return []
    return [{"id": str(m.get("name") or m.get("model") or "").strip(), "created": 0} for m in models if isinstance(m, dict)]


def _probe_openai_models(base_url: str, api_key: str) -> list[dict[str, Any]]:
    """请求 OpenAI 协议兼容的 {base_url}/models 端点获取在线模型列表（自动带厂商扩展头）。"""
    from ..engine.direct_llm import provider_extra_headers
    from ..engine.dsh_runner import _llm_file_config, _llm_provider

    file_cfg = _llm_file_config()
    extra = provider_extra_headers(
        base_url,
        provider=_llm_provider(),
        custom_headers=file_cfg.get("extra_headers") if isinstance(file_cfg.get("extra_headers"), dict) else None,
    )
    headers = {"User-Agent": "QiuXiaoCe-Studio/1.0", **extra}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(f"{base_url.rstrip('/')}/models", headers=headers)
    with urllib.request.urlopen(req, timeout=6) as resp:  # noqa: S310 - 网关地址由预设或本机用户显式配置
        payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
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
    """实时探测厂商最新可用模型清单（带 24 小时本地缓存、跨主机密钥隔离与无密钥优雅降级）。"""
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

    is_ollama = _is_ollama_target(raw_base, eff_preset_id)

    # 2. 确定请求密钥：仅当未显式传入且目标主机与本机已保存网关主机完全一致时，才复用本机已保存密钥，
    #    严禁把用户本机密钥发送到其他第三方域名。
    key_to_use = (api_key or "").strip()
    if not key_to_use and not is_ollama:
        from .settings_service import _engine_api_key, get_llm_config

        saved_host = _url_host((get_llm_config() or {}).get("base_url"))
        target_host = _url_host(raw_base)
        if saved_host and target_host and saved_host == target_host:
            key_to_use = _engine_api_key()

    if not key_to_use and not is_ollama:
        return {
            "ok": False,
            "source": "builtin",
            "reason": "未提供对应网关访问密钥，当前使用内置最新推荐清单",
            "models": fallback_models,
            "recommended_model": fallback_rec,
        }

    # 3. 发起实时探测
    raw_items: list[dict[str, Any]] = []
    probe_error = ""
    if is_ollama:
        try:
            raw_items = _probe_ollama_tags(raw_base)
        except Exception as e:  # noqa: BLE001
            probe_error = f"{type(e).__name__}"
        if not raw_items:
            try:
                raw_items = _probe_openai_models(raw_base, key_to_use or "ollama")
                probe_error = ""
            except Exception as e:  # noqa: BLE001
                probe_error = f"{type(e).__name__}"
    else:
        try:
            raw_items = _probe_openai_models(raw_base, key_to_use)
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
    """返回全部内置大模型网关预设清单（深拷贝，并附带 24 小时内的本地已同步在线模型列表）。

    Returns:
        {"default_preset_id": "deepseek", "presets": [...]}，不含任何真实密钥。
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
    }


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
