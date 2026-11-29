"""远端运营配置（签名公告/云端维护开关）与 AI 管家知识库热更新同步服务。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 从球小策站点（经 endpoints.request("auth", ...)）拉取 WP 远程管理中心签发的
   `/wp-json/abv2-auth/v1/workbench/remote-config` 与 `/workbench/support-kb`；
2. 用 Ed25519 公钥（内置 REMOTE_PUBLIC_KEY_B64 或 QXC_REMOTE_PUBKEY）严格验签
   `payload_b64` 原始字节（fail-closed：未配公钥或验签失败一律拒绝采纳，保留旧缓存）；
3. 合规边界：features 白名单仅采纳云端依赖模块（cloud_data / cloud_sync / store），
   绝不采纳或允许远程锁定本地推演与自带模型；
4. 支持定时（启动 35 秒后首检、每 12 小时）与手动同步，支持通过设置开关关闭自动联网。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .. import config as app_config
from . import endpoints as endpoints_service
from . import ops_kb_service, settings_service, update_service

logger = logging.getLogger(__name__)

# 远端管理中心 Ed25519 公钥（raw 32 字节标准 base64）。
# 维护者使用 scripts/remote_signing_key.py --generate 生成私钥至服务端受保护密钥目录后，
# 把输出的公钥 base64 填入此处即可随客户端生效；运行期也可用环境变量 QXC_REMOTE_PUBKEY 覆盖。
REMOTE_PUBLIC_KEY_B64 = "M8dzX7QrEIz1/ulqc/K195wRy38wYoQu+R3Ufyn1NQE="
ENV_PUBKEY_KEY = "QXC_REMOTE_PUBKEY"
SIGNATURE_PREFIX = "ed25519:"
ENVELOPE_SCHEMA = 1
MAX_ENVELOPE_JSON_BYTES = 4 * 1024 * 1024

# 合规白名单：仅允许云端依赖模块进入维护提示态
CLOUD_FEATURE_KEYS = ("cloud_data", "cloud_sync", "store")

REMOTE_CONFIG_PATH = "/wp-json/abv2-auth/v1/workbench/remote-config"
REMOTE_KB_PATH = "/wp-json/abv2-auth/v1/workbench/support-kb"
REMOTE_HELP_DOCS_PATH = "/wp-json/abv2-auth/v1/workbench/help-docs"
SETTINGS_KEY_AUTO_SYNC = "remote_auto_sync"

FIRST_DELAY_SECONDS = 35
CHECK_INTERVAL_SECONDS = 12 * 3600
HELP_CACHE_TTL_SECONDS = 300
HELP_DOC_CACHE_MAX = 50

_task: asyncio.Task | None = None
_checking = False
_next_check_at: int | None = None
_help_tree_cache: dict[str, Any] = {"data": None, "at": 0.0, "source": ""}
_help_doc_cache: dict[str, dict[str, Any]] = {}


class RemoteSyncError(Exception):
    """远端配置或知识库同步异常。"""


class RemoteUntrusted(RemoteSyncError):
    """未配置公钥、信封结构非法或 Ed25519 验签未通过。"""


class RemoteDocNotFound(RemoteSyncError):
    """远端帮助中心文章不存在或 slug 非法。"""


def _state_file() -> Path:
    """缓存文件路径（随 app_config.DATA_DIR 隔离）。"""
    return Path(app_config.DATA_DIR) / "config" / "remote-config.json"


def active_public_key_b64(override: str | None = None) -> str:
    """解析生效的 Ed25519 公钥 base64：显式入参 > QXC_REMOTE_PUBKEY 环境变量 > 内置常量。"""
    if override is not None:
        return str(override).strip()
    env_val = (os.environ.get(ENV_PUBKEY_KEY) or "").strip()
    if env_val:
        return env_val
    return REMOTE_PUBLIC_KEY_B64.strip()


def verify_signed_envelope(envelope: dict[str, Any], public_key_b64: str | None = None) -> dict[str, Any]:
    """校验服务端 `{schema, payload_b64, signature}` 信封的 Ed25519 签名并返回解析后的载荷。

    Raises:
        RemoteUntrusted: 公钥未配置、结构损坏、大小超限或签名无效。
    """
    pub_b64 = active_public_key_b64(public_key_b64)
    if not pub_b64:
        raise RemoteUntrusted("尚未配置远端管理中心 Ed25519 公钥（REMOTE_PUBLIC_KEY_B64 / QXC_REMOTE_PUBKEY）")
    if not isinstance(envelope, dict):
        raise RemoteUntrusted("远端响应不是 JSON 对象")
    if envelope.get("schema") != ENVELOPE_SCHEMA:
        raise RemoteUntrusted("不支持的签名信封 schema 版本")
    payload_b64 = envelope.get("payload_b64")
    signature = envelope.get("signature")
    if not isinstance(payload_b64, str) or not payload_b64.strip():
        raise RemoteUntrusted("签名信封缺少 payload_b64")
    if not isinstance(signature, str) or not signature.startswith(SIGNATURE_PREFIX):
        raise RemoteUntrusted("签名信封缺少 ed25519 签名字段")

    try:
        pub_raw = base64.b64decode(pub_b64, validate=True)
        if len(pub_raw) != 32:
            raise RemoteUntrusted("公钥长度必须是 32 字节")
        key = Ed25519PublicKey.from_public_bytes(pub_raw)
        raw_bytes = base64.b64decode(payload_b64, validate=True)
        if len(raw_bytes) > MAX_ENVELOPE_JSON_BYTES:
            raise RemoteUntrusted("签名载荷体积超出 4MB 安全上限")
        sig_bytes = base64.b64decode(signature[len(SIGNATURE_PREFIX):], validate=True)
        key.verify(sig_bytes, raw_bytes)
    except RemoteUntrusted:
        raise
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise RemoteUntrusted("Ed25519 验签未通过（内容可能被篡改或公钥不匹配）") from exc

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise RemoteUntrusted("签名载荷不是合法 UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise RemoteUntrusted("签名载荷顶层必须是 JSON 对象")
    return payload


def is_auto_sync_enabled() -> bool:
    """是否允许后台定期只读拉取签名公告与热更新知识库（默认开启，用户可显式关闭）。"""
    try:
        raw = settings_service.get_workbench_settings().get(SETTINGS_KEY_AUTO_SYNC)
    except Exception:  # noqa: BLE001
        return True
    if raw is None or str(raw).strip() == "":
        return True
    return str(raw).strip() not in ("0", "false", "False", "no")


def set_auto_sync_enabled(enabled: bool) -> dict[str, Any]:
    """保存远端公告与知识库自动拉取开关并立即返回最新状态。"""
    settings_service.set_internal_settings({SETTINGS_KEY_AUTO_SYNC: "1" if enabled else "0"})
    return get_status()


def _read_cache() -> dict[str, Any]:
    """读取本地远端配置缓存；缺失或损坏返回空字典。"""
    fp = _state_file()
    try:
        if fp.is_file():
            raw = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception:  # noqa: BLE001
        pass
    return {}


def _write_cache(state: dict[str, Any]) -> None:
    """原子写远端配置缓存（非机密）。"""
    fp = _state_file()
    payload = {
        "version": 1,
        "updated_at": int(time.time()),
        "_comment": "球小策 Studio 远端运营配置缓存（Ed25519 验签通过后落盘，非机密）。",
        **state,
    }
    try:
        fp.parent.mkdir(parents=True, exist_ok=True)
        tmp = fp.with_name(f"{fp.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, fp)
    except Exception:  # noqa: BLE001
        logger.warning("写入 remote-config 缓存失败", exc_info=True)


def _filter_features(raw_features: Any) -> dict[str, dict[str, Any]]:
    """严格按 CLOUD_FEATURE_KEYS 白名单过滤功能开关，确保永不锁死本地功能。"""
    out: dict[str, dict[str, Any]] = {}
    src = raw_features if isinstance(raw_features, dict) else {}
    for key in CLOUD_FEATURE_KEYS:
        row = src.get(key)
        if isinstance(row, dict):
            out[key] = {
                "enabled": bool(row.get("enabled", True)),
                "message": str(row.get("message") or "").strip()[:300],
            }
        else:
            out[key] = {"enabled": True, "message": ""}
    return out


def _parse_notice_ts(raw: str) -> int | None:
    """解析 WP 后台存储的时间戳（`YYYY-MM-DD HH:MM:SS` 按本地时区，或 ISO 时间）。"""
    txt = str(raw or "").strip()
    if not txt:
        return None
    try:
        if "T" in txt or txt.endswith("Z"):
            dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        else:
            dt = datetime.strptime(txt[:19], "%Y-%m-%d %H:%M:%S")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return int(dt.timestamp())
    except ValueError:
        return None


def _active_notices(cfg_payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """筛选当前时间窗内有效公告并合并 manifest.json 中的有效公告（按 id 去重）。"""
    now_ts = int(time.time())
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if isinstance(cfg_payload, dict):
        for item in cfg_payload.get("notices") or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or "").strip()
            if not title and not content:
                continue
            start_ts = _parse_notice_ts(str(item.get("start_at") or ""))
            end_ts = _parse_notice_ts(str(item.get("end_at") or ""))
            if start_ts is not None and now_ts < start_ts:
                continue
            if end_ts is not None and now_ts > end_ts:
                continue
            nid = str(item.get("id") or f"wp-{len(out)}")
            ntype = str(item.get("type") or "info")
            if ntype not in ("info", "warning", "critical"):
                ntype = "info"
            displays = [d for d in (item.get("display") or ["bell"]) if d in ("banner", "modal", "bell")]
            if not displays:
                displays = ["bell"]
            seen_ids.add(nid)
            out.append({
                "id": nid,
                "type": ntype,
                "title": title or "系统通知",
                "content": content,
                "display": displays,
                "start_at": str(item.get("start_at") or ""),
                "end_at": str(item.get("end_at") or ""),
                "source": "wp_admin",
            })

    # 兼容合并 manifest.json 里的 notices（Ed25519 已在 update_service 验签）
    try:
        upd_status = update_service.status()
        for item in upd_status.get("notices") or []:
            if not isinstance(item, dict) or not item.get("text"):
                continue
            nid = str(item.get("id") or "").strip() or f"manifest-{len(out)}"
            if nid in seen_ids:
                continue
            lvl = str(item.get("level") or "info").lower()
            ntype = "critical" if lvl == "critical" else ("warning" if lvl in ("warn", "warning") else "info")
            seen_ids.add(nid)
            out.append({
                "id": nid,
                "type": ntype,
                "title": "版本与公告通知",
                "content": str(item.get("text")),
                "display": ["banner", "bell"],
                "start_at": "",
                "end_at": str(item.get("until") or ""),
                "source": "manifest",
            })
    except Exception:  # noqa: BLE001
        pass

    weight = {"critical": 0, "warning": 1, "info": 2}
    out.sort(key=lambda n: weight.get(n.get("type", "info"), 2))
    return out


async def _default_fetch(path: str) -> tuple[dict[str, Any], str]:
    """默认经 endpoints('auth') 请求 WP 远程管理中心只读端点。"""
    base = endpoints_service.get("auth")
    resp = await endpoints_service.request("auth", "GET", path, timeout=8.0)
    if resp.status_code != 200:
        raise RemoteSyncError(f"远端接口返回 HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise RemoteSyncError("远端响应不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise RemoteSyncError("远端响应格式非法")
    return data, f"{base}{path}"


def _clip(text: object, limit: int = 180) -> str:
    return " ".join(str(text).split())[:limit]


async def sync_remote_kb(
    fetcher=None,
    public_key_b64: str | None = None,
) -> dict[str, Any]:
    """拉取并验签云端 AI 管家排障知识库包，原子更新 DATA_DIR/remote-kb/。

    Returns:
        {"ok": bool, "meta": dict, "error": str}
    """
    fetch = fetcher or _default_fetch
    try:
        envelope, source_url = await fetch(REMOTE_KB_PATH)
        bundle = verify_signed_envelope(envelope, public_key_b64=public_key_b64)
        meta = ops_kb_service.apply_verified_remote_kb(bundle, source_url=source_url)
        return {"ok": True, "meta": meta, "error": ""}
    except Exception as exc:  # noqa: BLE001
        msg = _clip(exc)
        logger.info("云端知识库同步未完成（保留本地缓存）：%s", msg)
        return {"ok": False, "meta": ops_kb_service.remote_kb_meta(), "error": msg}


async def sync_remote_config(
    fetcher=None,
    kb_fetcher=None,
    force_kb: bool = False,
    public_key_b64: str | None = None,
) -> dict[str, Any]:
    """拉取并验签远端运营配置；若云端 kb_version 更高或 force_kb=True 则联动更新知识库。"""
    global _checking, _next_check_at
    fetch = fetcher or _default_fetch
    _checking = True
    cache = _read_cache()
    now_ts = int(time.time())
    kb_sync_res: dict[str, Any] | None = None

    try:
        envelope, source_url = await fetch(REMOTE_CONFIG_PATH)
        payload = verify_signed_envelope(envelope, public_key_b64=public_key_b64)
        new_revision = int(payload.get("revision") or 0)
        cached_payload = cache.get("payload") if isinstance(cache.get("payload"), dict) else {}
        cached_revision = int(cached_payload.get("revision") or 0)
        if cached_revision > 0 and new_revision < cached_revision:
            raise RemoteUntrusted(
                f"远端配置 revision 回滚（本地 r{cached_revision}，收到 r{new_revision}），已拒绝采纳"
            )
        filtered = {
            "revision": new_revision,
            "kb_version": int(payload.get("kb_version") or 0),
            "issued_at": payload.get("issued_at") or None,
            "notices": payload.get("notices") if isinstance(payload.get("notices"), list) else [],
            "features": _filter_features(payload.get("features")),
            "version": payload.get("version") if isinstance(payload.get("version"), dict) else {},
            "help": payload.get("help") if isinstance(payload.get("help"), dict) else {},
        }
        cache.update({
            "offline": False,
            "source_url": source_url,
            "payload": filtered,
            "checked_at": now_ts,
            "last_success_at": now_ts,
            "error": "",
        })
        cache.pop("updated_at", None)
        _write_cache(cache)

        local_kb_ver = ops_kb_service.remote_kb_meta().get("kb_version", 0)
        remote_kb_ver = filtered["kb_version"]
        if force_kb or (remote_kb_ver > 0 and remote_kb_ver > int(local_kb_ver or 0)):
            kb_sync_res = await sync_remote_kb(fetcher=kb_fetcher or fetch, public_key_b64=public_key_b64)
    except Exception as exc:  # noqa: BLE001
        err_msg = _clip(exc)
        logger.info("远端运营配置同步未完成（降级保留旧缓存）：%s", err_msg)
        cache.update({
            "offline": True,
            "checked_at": now_ts,
            "error": err_msg,
        })
        cache.pop("updated_at", None)
        _write_cache(cache)
    finally:
        _checking = False
        _next_check_at = now_ts + CHECK_INTERVAL_SECONDS

    res = get_status(cache=cache)
    if kb_sync_res is not None:
        res["kb_sync"] = kb_sync_res
    return res


def get_status(cache: dict[str, Any] | None = None) -> dict[str, Any]:
    """返回当前生效的远端公告、云端维护开关、公钥状态与热更新知识库版本摘要。"""
    state = _read_cache() if cache is None else cache
    payload = state.get("payload") if isinstance(state.get("payload"), dict) else {}
    kb_meta = ops_kb_service.remote_kb_meta()
    pub_b64 = active_public_key_b64()
    return {
        "auto_sync_enabled": is_auto_sync_enabled(),
        "pubkey_configured": bool(pub_b64),
        "offline": bool(state.get("offline")),
        "checking": _checking,
        "revision": int(payload.get("revision") or 0),
        "kb_version": int(payload.get("kb_version") or 0),
        "issued_at": payload.get("issued_at") or None,
        "last_checked_at": state.get("checked_at"),
        "last_success_at": state.get("last_success_at"),
        "next_check_at": _next_check_at,
        "source_url": str(state.get("source_url") or ""),
        "error": str(state.get("error") or ""),
        "notices": _active_notices(payload),
        "features": _filter_features(payload.get("features")),
        "version": payload.get("version") if isinstance(payload.get("version"), dict) else {},
        "help": payload.get("help") if isinstance(payload.get("help"), dict) else {},
        "remote_kb": kb_meta,
    }


def _valid_help_slug(slug: str) -> str:
    """校验远端文章 slug：非空、≤120 字、不含路径穿越与控制字符。"""
    s = str(slug or "").strip()
    if not s or len(s) > 120:
        raise RemoteDocNotFound("文章标识不能为空且长度不能超过 120 字符")
    if any(bad in s for bad in ("/", "\\", "..", "?", "#")) or any(ord(ch) <= 32 for ch in s):
        raise RemoteDocNotFound("文章标识包含非法字符")
    return s


async def _fetch_help_docs(slug: str | None = None) -> tuple[int, dict[str, Any], str]:
    """经 endpoints('auth') 请求 WP 帮助中心文章列表或单篇详情。"""
    base = endpoints_service.get("auth").rstrip("/")
    params = {"slug": slug} if slug else None
    resp = await endpoints_service.request("auth", "GET", REMOTE_HELP_DOCS_PATH, params=params, timeout=8.0)
    try:
        data = resp.json()
    except ValueError:
        data = {}
    return resp.status_code, (data if isinstance(data, dict) else {}), f"{base}{REMOTE_HELP_DOCS_PATH}"


def _merge_featured_slugs(remote_help: Any) -> list[str]:
    """合并已验签 remote-config 与 help-docs 返回的推荐置顶 slug 列表并去重。"""
    seen: list[str] = []
    sources = []
    if isinstance(remote_help, dict):
        sources.append(remote_help.get("featured_slugs"))
    cached_payload = (_read_cache().get("payload") or {})
    if isinstance(cached_payload, dict) and isinstance(cached_payload.get("help"), dict):
        sources.append(cached_payload["help"].get("featured_slugs"))
    for raw_list in sources:
        if not isinstance(raw_list, list):
            continue
        for item in raw_list:
            slug = str(item or "").strip()
            if slug and slug not in seen:
                seen.append(slug)
    return seen


def _mark_featured_docs(docs: list[dict[str, Any]], featured_set: set[str]) -> list[dict[str, Any]]:
    """为文章列表同步 featured 标记。"""
    out: list[dict[str, Any]] = []
    for item in docs:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or "").strip()
        if not slug:
            continue
        out.append({**item, "featured": bool(item.get("featured")) or (slug in featured_set)})
    return out


async def fetch_remote_help_docs(force: bool = False) -> dict[str, Any]:
    """按需拉取远端 WP 发布的文章目录（5 分钟缓存，离线或不可达时返回离线标记不抛异常）。"""
    base = endpoints_service.get("auth").rstrip("/")
    source_url = f"{base}{REMOTE_HELP_DOCS_PATH}"
    now = time.time()
    cached = _help_tree_cache.get("data")
    if (
        not force
        and isinstance(cached, dict)
        and _help_tree_cache.get("source") == base
        and (now - float(_help_tree_cache.get("at") or 0)) < HELP_CACHE_TTL_SECONDS
    ):
        return cached

    try:
        status_code, data, full_url = await _fetch_help_docs(None)
        if status_code != 200 or not data.get("ok"):
            raise RemoteSyncError(f"官方文章接口返回 HTTP {status_code}")
        featured_slugs = _merge_featured_slugs(data.get("help"))
        featured_set = set(featured_slugs)
        raw_docs = data.get("docs") if isinstance(data.get("docs"), list) else []
        docs = _mark_featured_docs(raw_docs, featured_set)
        raw_tree = data.get("tree") if isinstance(data.get("tree"), list) else []
        tree = []
        for cat in raw_tree:
            if not isinstance(cat, dict):
                continue
            cat_docs = _mark_featured_docs(cat.get("docs") if isinstance(cat.get("docs"), list) else [], featured_set)
            tree.append({**cat, "docs": cat_docs})
        result = {
            "offline": False,
            "source_url": full_url,
            "tree": tree,
            "docs": docs,
            "featured_slugs": featured_slugs,
            "total": len(docs),
            "fetched_at": int(now),
            "error": "",
        }
        _help_tree_cache["data"] = result
        _help_tree_cache["at"] = now
        _help_tree_cache["source"] = base
        return result
    except Exception as exc:  # noqa: BLE001
        err_msg = _clip(exc)
        logger.info("远端官方文章目录拉取未完成（降级离线）：%s", err_msg)
        if isinstance(cached, dict):
            return {**cached, "offline": True, "error": err_msg}
        return {
            "offline": True,
            "source_url": source_url,
            "tree": [],
            "docs": [],
            "featured_slugs": _merge_featured_slugs(None),
            "total": 0,
            "fetched_at": None,
            "error": err_msg,
        }


async def fetch_remote_help_doc_detail(slug: str, force: bool = False) -> dict[str, Any]:
    """按 slug 拉取远端官方文章详情（5 分钟内存缓存；缺失抛 RemoteDocNotFound，离线抛 RemoteSyncError）。"""
    safe_slug = _valid_help_slug(slug)
    base = endpoints_service.get("auth").rstrip("/")
    cache_key = f"{base}:{safe_slug}"
    now = time.time()
    cached = _help_doc_cache.get(cache_key)
    if not force and isinstance(cached, dict) and (now - float(cached.get("at") or 0)) < HELP_CACHE_TTL_SECONDS:
        return dict(cached["doc"])

    try:
        status_code, data, full_url = await _fetch_help_docs(safe_slug)
    except Exception as exc:  # noqa: BLE001
        raise RemoteSyncError(_clip(exc)) from exc

    if status_code == 404:
        raise RemoteDocNotFound(f"未找到官方文章：{safe_slug}")
    if status_code != 200 or not isinstance(data.get("doc"), dict):
        raise RemoteSyncError(f"官方文章接口返回 HTTP {status_code}")

    doc = dict(data["doc"])
    featured_set = set(_merge_featured_slugs(None))
    doc["featured"] = bool(doc.get("featured")) or (safe_slug in featured_set)
    doc["source_url"] = f"{full_url}?slug={safe_slug}"
    doc["web_url"] = f"{base}/creator-docs/{safe_slug}/"

    if len(_help_doc_cache) >= HELP_DOC_CACHE_MAX:
        oldest_key = next(iter(_help_doc_cache), None)
        if oldest_key:
            _help_doc_cache.pop(oldest_key, None)
    _help_doc_cache[cache_key] = {"at": now, "doc": dict(doc)}
    return doc


def running() -> bool:
    """定时检查是否在跑（进程内单例）。"""
    return bool(_task and not _task.done())


async def _loop() -> None:
    """启动 35 秒后首检，之后每 12 小时一轮；关闭自动拉取时静默跳过。"""
    global _next_check_at
    try:
        await asyncio.sleep(FIRST_DELAY_SECONDS)
        while True:
            if is_auto_sync_enabled() and active_public_key_b64():
                try:
                    await sync_remote_config()
                except Exception:  # noqa: BLE001
                    logger.exception("远端配置定时检查异常（不影响本地功能）")
            _next_check_at = int(time.time()) + CHECK_INTERVAL_SECONDS
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        raise


def start() -> None:
    """启动远端运营配置与知识库热更新后台定时任务。"""
    global _task
    if running():
        return
    try:
        _task = asyncio.create_task(_loop())
    except RuntimeError:
        logger.info("无事件循环，跳过远端配置定时任务")


async def stop() -> None:
    """停止定时任务。"""
    global _task
    task, _task = _task, None
    if task and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
