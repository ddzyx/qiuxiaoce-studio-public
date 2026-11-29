"""版本探测与断联自愈服务（方案第八章 8.3 客户端逻辑）。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 定时（启动 30 秒后一次，之后每 12 小时）与手动拉取「发布清单」，多源竞争、**只采纳验签通过的**，
   多个都通过时取 `issued_at` 最新的那份；
2. 用内置 Ed25519 公钥验签（私钥只在维护者本机私有密钥仓，永不入库）；
3. 按清单算出当前版本状态：`has_update` / `must_update`（低于 `min_supported`）、公告、下载地址；
4. 把采纳结果缓存到 `data/config/update-state.json`（非机密），供界面与接口读取；
5. 把清单里的 `endpoints` 交给 endpoints 服务接管（云服务/账号/开放平台地址自动切换）。

失败语义（很重要）：**全部清单源都失败不是错误**——状态标 `offline=true`，不抛异常、不弹窗，
本地功能零影响。只有「用户手动提交了不合法设置」这类调用方错误才抛异常。

版本号来源：仓库根 `VERSION` 文件（发版脚本写入）；开发环境没有该文件时用 `0.0.0-dev`。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from datetime import date, datetime

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ..config import STUDIO_ROOT, UPDATE_STATE_FILE
from . import endpoints as endpoints_service
from . import settings_service

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 常量：公钥、清单源、周期、路径
# ---------------------------------------------------------------------------

# 发布清单验签公钥（Ed25519 raw 32 字节的 base64，入库）。
# 对应的私钥只保存在维护者离线/私有密钥目录，永不入库，
# 由 scripts/release_manifest.py keygen 生成、sign 使用；换钥必须同步改这里并重新发版。
RELEASE_PUBLIC_KEY_B64 = "ghH/amlfCq0eTwhLwwy9muK+OdrAtE8jVwmhEHP6Q30="
SIGNATURE_PREFIX = "ed25519:"
MANIFEST_SCHEMA = 1

# 默认清单源（设置里可增删排序；环境变量 QXC_UPDATE_URLS 优先于设置，逗号分隔）
DEFAULT_SOURCES = (
    "https://studio.qiuxiaoce.com/releases/manifest.json",
    "https://raw.githubusercontent.com/ddzyx/qiuxiaoce-studio-public/main/releases/manifest.json",
    "https://gitee.com/ddzyx/qiuxiaoce-studio-public/raw/main/releases/manifest.json",
)
MAX_SOURCES = 6
# 单源超时（秒）
SOURCE_TIMEOUT = 8.0
# 清单体积上限：正常清单几十 KB，超过 1MB 说明源被换成了别的东西，直接拒收
MAX_MANIFEST_BYTES = 1024 * 1024

# 启动后首次检查延迟（错开启动初始化）、周期（12 小时）
FIRST_DELAY_SECONDS = 30
CHECK_INTERVAL_SECONDS = 12 * 3600

# 版本文件与开发版号
VERSION_FILE = STUDIO_ROOT / "VERSION"
DEV_VERSION = "0.0.0-dev"

# 状态缓存（模块内别名：测试可重定向）
STATE_FILE = UPDATE_STATE_FILE
# 清单源列表存在 wb_settings（非机密；不进凭据文件、不进环境变量契约的机密段）
SETTINGS_KEY = "update_sources"
# 清单源环境变量名（A 类非机密，登记在 config/env-contract.json）
ENV_SOURCES_KEY = "QXC_UPDATE_URLS"

USER_AGENT = "qiuxiaoce-studio-updater/1"

# 只警告一次「环境变量里有 http 来源」：sources() 每次状态查询都会调用，重复刷日志没有信息量
_http_source_warned = False

# 调度任务句柄（进程内单例）
_task: asyncio.Task | None = None
_next_check_at: int | None = None
_checking = False


class UpdateError(Exception):
    """清单结构或来源配置不合法。"""


class ManifestUntrusted(UpdateError):
    """清单验签未通过（内容被改过、不是本项目的清单、或换了签名密钥）。"""


class SourceInvalid(UpdateError):
    """清单源地址不合法（非 https、超量、为空）。"""


# ---------------------------------------------------------------------------
# 版本号：语义化版本 + -pre 预发布段
# ---------------------------------------------------------------------------

def current_version() -> str:
    """当前版本：读仓库根 VERSION；缺失/为空返回 `0.0.0-dev`（开发版，永远低于正式版）。"""
    try:
        text = VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return DEV_VERSION
    return text.splitlines()[0].strip() if text else DEV_VERSION


def parse_version(text: str) -> tuple[list[int], list[str] | None]:
    """拆解语义化版本。

    Args:
        text: 形如 `0.2.0`、`0.2.0-dev.20261027`、`v0.2.1` 的版本号。
    Returns:
        (数字段列表, 预发布标识列表或 None)。`0.2.0` → ([0,2,0], None)；
        `0.2.0-dev.20261027` → ([0,2,0], ["dev","20261027"])。
    """
    raw = str(text or "").strip()
    if raw[:1] in ("v", "V"):
        raw = raw[1:]
    core, _, pre = raw.partition("-")
    numbers: list[int] = []
    for part in core.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        numbers.append(int(digits) if digits else 0)
    ids = [p for p in pre.split(".") if p] if pre else None
    return numbers, ids


def compare_versions(a: str, b: str) -> int:
    """语义化版本比较。

    Returns:
        a<b 返回 -1，a==b 返回 0，a>b 返回 1。

    规则（semver）：先比数字段（缺位按 0）；数字段相同时，**有预发布段的小于没有的**
    （`0.2.0-dev.20261027 < 0.2.0`）；两段都有时按标识逐段比，纯数字按数值比、其余按字典序，
    前缀相同时短的更小。
    """
    na, pa = parse_version(a)
    nb, pb = parse_version(b)
    width = max(len(na), len(nb))
    for i in range(width):
        va = na[i] if i < len(na) else 0
        vb = nb[i] if i < len(nb) else 0
        if va != vb:
            return 1 if va > vb else -1
    if pa is None and pb is None:
        return 0
    if pa is None:
        return 1
    if pb is None:
        return -1
    for i in range(max(len(pa), len(pb))):
        if i >= len(pa):
            return -1
        if i >= len(pb):
            return 1
        x, y = pa[i], pb[i]
        if x == y:
            continue
        x_digit, y_digit = x.isdigit(), y.isdigit()
        if x_digit and y_digit:
            return 1 if int(x) > int(y) else -1
        if x_digit != y_digit:
            # 数字标识优先级低于字母标识（semver 规定）
            return -1 if x_digit else 1
        return 1 if x > y else -1
    return 0


# ---------------------------------------------------------------------------
# 验签
# ---------------------------------------------------------------------------

def canonical_bytes(manifest: dict) -> bytes:
    """签名口径：去掉 signature、键排序、紧凑分隔符、不转义中文后取 UTF-8 字节。

    必须与 `scripts/release_manifest.py` 完全一致，否则客户端会拒收维护者签好的清单。
    """
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def verify_manifest(manifest: dict, public_key_b64: str | None = None) -> bool:
    """校验清单签名与基本结构。

    Args:
        manifest: 清单对象，必须带 `signature: "ed25519:<base64>"`。
        public_key_b64: 覆盖公钥（测试用）；省略时用入库公钥。
    Returns:
        True 表示结构合法且签名与内容一致；任何不满足都返回 False（绝不降级采纳）。
    """
    if not isinstance(manifest, dict):
        return False
    if manifest.get("schema") != MANIFEST_SCHEMA:
        return False
    signature = manifest.get("signature")
    if not isinstance(signature, str) or not signature.startswith(SIGNATURE_PREFIX):
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(public_key_b64 or RELEASE_PUBLIC_KEY_B64, validate=True)
        )
        key.verify(base64.b64decode(signature[len(SIGNATURE_PREFIX):], validate=True),
                   canonical_bytes(manifest))
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def _issued_at(manifest: dict) -> datetime | None:
    """解析 issued_at；不可解析时返回 None（这类清单不参与「取最新」比较）。"""
    raw = manifest.get("issued_at")
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)


# ---------------------------------------------------------------------------
# 清单源（设置 / 环境变量 / 默认值）
# ---------------------------------------------------------------------------

def validate_sources(urls, allow_http: bool = False) -> list[str]:
    """校验并规范化清单源列表。

    Args:
        urls: 地址数组。
        allow_http: 是否允许 http:// 地址。只对**部署方经 QXC_UPDATE_URLS 指定**的来源放开
            （本机/内网自建清单源常见是 http，且验签仍是硬门槛、内容改不了）；
            界面保存的清单源一律强制 https。默认 False。
    Raises:
        SourceInvalid: 为空、超过上限、含非法协议地址或重复项。
    """
    if not isinstance(urls, (list, tuple)):
        raise SourceInvalid("清单源必须是地址数组")
    schemes = ("https://", "http://") if allow_http else ("https://",)
    cleaned: list[str] = []
    for item in urls:
        text = str(item or "").strip()
        if not text:
            raise SourceInvalid("清单源地址不能为空")
        if not text.lower().startswith(schemes):
            raise SourceInvalid(
                f"清单源必须是 {'/'.join(x.rstrip('/') for x in schemes)} 地址：{text}")
        if text in cleaned:
            raise SourceInvalid(f"清单源重复：{text}")
        cleaned.append(text)
    if not cleaned:
        raise SourceInvalid("至少保留一个清单源")
    if len(cleaned) > MAX_SOURCES:
        raise SourceInvalid(f"清单源最多 {MAX_SOURCES} 个，当前 {len(cleaned)} 个")
    return cleaned


def env_sources() -> list[str]:
    """环境变量 QXC_UPDATE_URLS 指定的源（逗号分隔）；未设置返回空列表。

    环境变量优先于界面设置：便于部署方在不改数据库的情况下强制指定清单源。
    """
    raw = (os.environ.get(ENV_SOURCES_KEY) or "").strip()
    if not raw:
        return []
    items = [part.strip() for part in raw.split(",") if part.strip()]
    try:
        # 环境变量由部署方自己掌握，允许 http（内网自建源常见）；验收签仍是硬门槛。
        cleaned = validate_sources(items, allow_http=True)
        global _http_source_warned
        if not _http_source_warned and any(u.lower().startswith("http://") for u in cleaned):
            _http_source_warned = True
            logger.warning("%s 含 http:// 来源：清单内容仍强制验签，但传输不加密", ENV_SOURCES_KEY)
        return cleaned
    except SourceInvalid as e:
        logger.warning("环境变量 %s 不合法，已忽略并使用设置/默认值：%s", ENV_SOURCES_KEY, e)
        return []


def stored_sources() -> list[str]:
    """wb_settings 里保存的源（用户可增删排序）；缺失/损坏返回空列表。"""
    raw = (settings_service.get_workbench_settings().get(SETTINGS_KEY) or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return validate_sources(data)
    except (json.JSONDecodeError, SourceInvalid, TypeError) as e:
        logger.warning("已保存的清单源不合法，回退默认值：%s", e)
        return []


def sources() -> list[str]:
    """生效的清单源：环境变量 > 界面设置 > 内置默认。"""
    return env_sources() or stored_sources() or list(DEFAULT_SOURCES)


def set_sources(urls) -> dict:
    """保存清单源（写入 wb_settings，非机密）。

    Raises:
        SourceInvalid: 地址不合法。
    """
    cleaned = validate_sources(urls)
    settings_service.set_internal_settings({SETTINGS_KEY: json.dumps(cleaned, ensure_ascii=False)})
    return {
        "sources": cleaned,
        "env_override": bool(env_sources()),
        "effective": sources(),
    }


# ---------------------------------------------------------------------------
# 清单抓取与采纳
# ---------------------------------------------------------------------------

def _clip(text: object, limit: int = 160) -> str:
    """把外部报错压成一行并截断（不进日志与状态文件的全文堆栈）。"""
    return " ".join(str(text).split())[:limit]


async def _fetch_manifest(url: str) -> dict:
    """抓取并验签单个源的清单（关闭自动重定向并流式限制体积上限）。

    Raises:
        UpdateError: 网络失败、重定向拒绝、体积超限、内容不是 JSON 对象、结构不合法或验签未通过。
    """
    chunks: list[bytes] = []
    total_bytes = 0
    async with httpx.AsyncClient(timeout=SOURCE_TIMEOUT, follow_redirects=False) as http:
        async with http.stream(
            "GET",
            url,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        ) as resp:
            if resp.status_code != 200:
                raise UpdateError(f"HTTP {resp.status_code}")
            async for chunk in resp.aiter_bytes(chunk_size=65536):
                total_bytes += len(chunk)
                if total_bytes > MAX_MANIFEST_BYTES:
                    raise UpdateError("清单体积异常（超过 1MB）")
                chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    try:
        manifest = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as e:
        raise UpdateError("清单不是合法 JSON") from e
    if not isinstance(manifest, dict):
        raise UpdateError("清单不是 JSON 对象")
    if not verify_manifest(manifest):
        raise ManifestUntrusted("验签未通过（内容被篡改、不是本项目清单或签名密钥已更换）")
    if _issued_at(manifest) is None:
        raise UpdateError("issued_at 不是合法时间")
    return manifest


def _read_state() -> dict:
    """读状态缓存；缺失/损坏返回空骨架。"""
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_state(state: dict) -> None:
    """原子写状态缓存（失败只记日志：缓存写不进去不影响本次结果）。"""
    payload = {
        "version": 1,
        "updated_at": int(time.time()),
        "_comment": "球小策 Studio 更新状态缓存（非机密，可随时删除；删除后按未检查处理）。",
        **state,
    }
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except Exception:  # noqa: BLE001
        logger.warning("更新状态写入失败（继续用本次结果）", exc_info=True)


def _active_notices(manifest: dict | None) -> list[dict]:
    """清单公告：过滤掉已过 until 的，规整成 {id, level, text, until}。"""
    if not isinstance(manifest, dict):
        return []
    today = date.today().isoformat()
    out: list[dict] = []
    for item in manifest.get("notices") or []:
        if not isinstance(item, dict) or not item.get("text"):
            continue
        until = str(item.get("until") or "").strip()
        if until and until < today:
            continue
        out.append({
            "id": str(item.get("id") or ""),
            "level": str(item.get("level") or "info"),
            "text": str(item.get("text")),
            "until": until or None,
        })
    return out


def _sanitize_downloads(raw_downloads: object) -> list[str]:
    """过滤发布下载链接列表，仅保留合法的 https:// URL（剔除 javascript:/http:/空串与畸形地址）。"""
    if not isinstance(raw_downloads, list):
        return []
    out: list[str] = []
    for item in raw_downloads:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if cleaned and endpoints_service.is_https(cleaned):
            out.append(cleaned)
    return out


def _sanitize_manifest_downloads(manifest: dict | None) -> dict | None:
    """返回过滤掉非法下载链接后的清单副本（用于验签通过后的状态落盘与读取）。"""
    if not isinstance(manifest, dict):
        return None
    out = dict(manifest)
    if "downloads" in out:
        out["downloads"] = _sanitize_downloads(out.get("downloads"))
    raw_releases = out.get("releases")
    if isinstance(raw_releases, list):
        clean_releases: list = []
        for item in raw_releases:
            if isinstance(item, dict):
                clean_releases.append({
                    **item,
                    "downloads": _sanitize_downloads(item.get("downloads")),
                })
            else:
                clean_releases.append(item)
        out["releases"] = clean_releases
    return out


def _latest_release(manifest: dict | None) -> dict | None:
    """清单里对应 latest 版本的发布条目（含已过滤的安全 https 下载地址与 sha256），找不到返回 None。"""
    if not isinstance(manifest, dict):
        return None
    latest = str(manifest.get("latest") or "").strip()
    for item in manifest.get("releases") or []:
        if isinstance(item, dict) and str(item.get("version") or "").strip() == latest:
            return {
                **item,
                "downloads": _sanitize_downloads(item.get("downloads")),
            }
    return None


def evaluate(current: str, manifest: dict | None) -> dict:
    """按当前版本与清单算出状态（纯函数，便于测试）。

    Args:
        current: 当前版本号。
        manifest: 已采纳的清单；None 表示还没有任何清单。
    Returns:
        {current_version, latest, min_supported, has_update, must_update, issued_at,
         notices, downloads, release}
    """
    if not isinstance(manifest, dict):
        return {
            "current_version": current,
            "latest": None,
            "min_supported": None,
            "has_update": False,
            "must_update": False,
            "issued_at": None,
            "notices": [],
            "downloads": [],
            "release": None,
        }
    latest = str(manifest.get("latest") or "").strip() or None
    min_supported = str(manifest.get("min_supported") or "").strip() or None
    release = _latest_release(manifest)
    clean_downloads = _sanitize_downloads((release or {}).get("downloads"))
    return {
        "current_version": current,
        "latest": latest,
        "min_supported": min_supported,
        "has_update": bool(latest) and compare_versions(current, latest) < 0,
        "must_update": bool(min_supported) and compare_versions(current, min_supported) < 0,
        "issued_at": manifest.get("issued_at"),
        "notices": _active_notices(manifest),
        "downloads": clean_downloads,
        "release": release,
    }


async def check(fetcher=None) -> dict:
    """立即检查一次（手动或定时调用），返回与 `status()` 同构的状态。

    多源逐个请求（单源超时 8 秒），只采纳验签通过的，多个通过时取 issued_at 最新。
    全部失败：状态 offline=true 且保留上一次采纳的清单（不报错、不清空已有提示）。

    Args:
        fetcher: 抓取函数（url -> manifest），测试注入用；省略走真实 HTTP。
    """
    global _checking, _next_check_at
    fetch = fetcher or _fetch_manifest
    urls = sources()
    state = _read_state()
    cached_manifest = state.get("manifest") if isinstance(state.get("manifest"), dict) else None
    cached_issued = _issued_at(cached_manifest) if cached_manifest else None

    _checking = True
    adopted: tuple[str, dict] | None = None
    failures: list[dict] = []
    try:
        for url in urls:
            try:
                manifest = await fetch(url)
            except Exception as e:  # noqa: BLE001  （网络/验签/结构错误一律按该源失败处理）
                failures.append({"url": url, "reason": _clip(e)})
                logger.info("清单源不可用：%s（%s）", url, _clip(e, 120))
                continue
            if not isinstance(manifest, dict) or not verify_manifest(manifest):
                failures.append({"url": url, "reason": "验签未通过"})
                continue
            issued = _issued_at(manifest)
            if issued is None:
                failures.append({"url": url, "reason": "issued_at 不是合法时间"})
                continue
            if cached_issued is not None and issued < cached_issued:
                failures.append({"url": url, "reason": "清单 issued_at 早于本地已采纳版本，拒绝回滚"})
                logger.warning("拒绝回滚发布清单：%s（issued_at=%s）", url, manifest.get("issued_at"))
                continue
            if adopted is None:
                adopted = (url, manifest)
                continue
            current_issued = _issued_at(adopted[1])
            if current_issued is None or issued > current_issued:
                adopted = (url, manifest)
    finally:
        _checking = False

    now = int(time.time())
    if adopted:
        source_url, manifest = adopted
        clean_manifest = _sanitize_manifest_downloads(manifest) or manifest
        endpoints_service.apply_manifest(clean_manifest.get("endpoints") or {})
        state.update({
            "offline": False,
            "source_url": source_url,
            "manifest": clean_manifest,
            "checked_at": now,
            "last_success_at": now,
            "errors": failures,
        })
    else:
        state.update({
            "offline": True,
            "checked_at": now,
            "errors": failures,
        })
    state.pop("updated_at", None)
    _write_state(state)
    _next_check_at = now + CHECK_INTERVAL_SECONDS
    return status(state=state)


def status(state: dict | None = None) -> dict:
    """当前更新状态（供接口与前端展示）。

    Returns:
        {current_version, latest, min_supported, has_update, must_update, issued_at,
         notices, downloads, source_url, last_checked_at, last_success_at, offline,
         sources, env_override, checking, next_check_at, errors}
    """
    state = _read_state() if state is None else state
    data = evaluate(current_version(), state.get("manifest"))
    data.update({
        "source_url": state.get("source_url"),
        "last_checked_at": state.get("checked_at"),
        "last_success_at": state.get("last_success_at"),
        "offline": bool(state.get("offline")),
        "sources": sources(),
        "env_override": bool(env_sources()),
        "checking": _checking,
        "next_check_at": _next_check_at,
        "errors": state.get("errors") or [],
    })
    return data


# ---------------------------------------------------------------------------
# 调度：启动 30 秒后一次，之后每 12 小时
# ---------------------------------------------------------------------------

def running() -> bool:
    """定时检查是否在跑（进程内单例）。"""
    return bool(_task and not _task.done())


async def _loop() -> None:
    """定时检查循环：先等 30 秒（错开启动），之后每 12 小时一次；任何异常都不外抛。"""
    global _next_check_at
    try:
        await asyncio.sleep(FIRST_DELAY_SECONDS)
        while True:
            _next_check_at = int(time.time())
            try:
                await check()
            except Exception:  # noqa: BLE001  调度不得因单次失败退出
                logger.exception("定时检查更新失败（不影响本地功能）")
            _next_check_at = int(time.time()) + CHECK_INTERVAL_SECONDS
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        raise


def start() -> None:
    """启动定时检查（幂等；没有事件循环时静默跳过，由调用方决定是否需要）。"""
    global _task
    if running():
        return
    try:
        _task = asyncio.create_task(_loop())
    except RuntimeError:  # 无事件循环（脚本/同步上下文）：手动检查仍可用
        logger.info("无事件循环，跳过更新定时任务")


async def stop() -> None:
    """停止定时检查（取消并等待任务收尾）。"""
    global _task
    task, _task = _task, None
    if task and not task.done():
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
