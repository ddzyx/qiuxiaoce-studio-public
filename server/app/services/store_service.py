"""能力商店客户端服务：云端浏览 / 下载 / 打包提交 / 评分评论。

所属：server/app/services。

职责边界：
- 本文件只保留**云端交互**部分：浏览、详情、下载安装、打包提交、我的发布、评分评论，
  以及商店源地址解析。云端是 Studio 云服务（`{cloud}/plugins...`，端点表 cloud 类别），
  接口返回客户端同一套统一外壳；下载得到的包交给 plugins.installer（验签、摘要、解包安全同一套）。
- 本地安装、启停、卸载、登记表与引擎挂载**在 app/plugins/**（manifest v2）：
  旧的 store-manifest v1 与 data/store/ 布局一并废弃，不做兼容读取。
- 发布侧打包（pack_dir）仍在这里：它只读取目录并产出 zip，不写任何安装状态；
  清单校验已改用插件清单 v2（qxc-plugin.json），产物直接作为 multipart 上传给云服务。
"""
from __future__ import annotations

import fnmatch
import hashlib
import io
import os
import zipfile
from pathlib import Path

import httpx

from ..auth import TokenError, ensure_access
from ..config import AUTH_CLIENT_ID, STUDIO_ROOT
from ..plugins import installer as plugin_installer
from ..plugins import manifest as plugin_manifest
from ..plugins.errors import PluginError
from . import credential_guard, endpoints

# 发布侧打包的体积上限（与插件安装上限同口径，避免「本地能打包、装上被拒」）
MAX_PAYLOAD = plugin_installer.MAX_PAYLOAD
# 本地打包自动跳过的开发目录与敏感文件（防止 .env / 本地库 / 密钥材料误打进发布包）
_PACK_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv"}
_PACK_SENSITIVE_FILES = {".env", "credentials.env"}
_PACK_SENSITIVE_SUFFIXES = (".db", ".key", ".pem")


class StoreError(Exception):
    """商店业务错误（路由层据此选错误码；不改判定逻辑）。

    Attributes:
        kind: 失败类别——manifest（清单不合规或包体超限）/ unsafe（目录含链接）/
            missing_dir（打包源目录不存在）/ login（未登录）/ not_found（云端没有该插件或版本）/
            not_approved（版本还没通过审核）/ conflict（id 被占用、版本不递增、非作者）/
            rejected（云端自动审核驳回）/ remote（云端其它 4xx）/ network（云服务不可达或 5xx）。
        cloud_code: 云端业务错误码（CLOUD_*，可能为空），写进 error.context 供 AI 判下一步。
        cloud_status: 云端 HTTP 状态码（可能为空）。
    """

    def __init__(self, message: str, kind: str = "manifest"):
        super().__init__(message)
        self.kind = kind
        self.cloud_code = ""
        self.cloud_status = 0


def _sha256(b: bytes) -> str:
    """字节摘要（十六进制）。"""
    return hashlib.sha256(b).hexdigest()


def _should_skip_pack_path(rel: Path) -> bool:
    """判断打包时应跳过的敏感文件或开发目录（`.env.example` 显式放行）。"""
    parts = rel.parts
    if not parts:
        return False
    if any(part in _PACK_SKIP_DIRS for part in parts[:-1]):
        return True
    name = parts[-1]
    lower = name.lower()
    if lower in _PACK_SKIP_DIRS:
        return True
    if lower == ".env.example":
        return False
    if lower in _PACK_SENSITIVE_FILES or lower.startswith(".env."):
        return True
    if lower.endswith(_PACK_SENSITIVE_SUFFIXES) or fnmatch.fnmatch(lower, "*.sqlite*"):
        return True
    return False


def _validate_slug(slug: str) -> str:
    """校验商店插件 slug（与插件清单 id 同一正则），防止 URL 路径穿越或参数注入。"""
    clean = str(slug or "").strip()
    if not (2 <= len(clean) <= 64) or not plugin_manifest.ID_RE.match(clean):
        raise StoreError(
            f"插件标识不合法：{clean or '空'}（只允许 2-64 位小写字母、数字与单个连字符）",
            kind="manifest",
        )
    return clean


def _validate_version(version: str) -> str:
    """校验商店插件版本号（严格 x.y.z），防止 URL 路径穿越或参数注入。"""
    clean = str(version or "").strip()
    if not plugin_manifest.VERSION_RE.match(clean):
        raise StoreError(
            f"插件版本号不合法：{clean or '空'}（必须为 x.y.z 形式）",
            kind="manifest",
        )
    return clean


# ---------------------------------------------------------------------------
# 打包（发布者工具）
# ---------------------------------------------------------------------------

def pack_dir(path: str | Path) -> tuple[bytes, dict]:
    """把一个插件目录打包成可提交的 zip，返回 (zip_bytes, 规范化清单)。

    顺序有意为「先查链接、再验清单、再逐文件凭据扫描」：
    - 自动跳过敏感文件与开发目录（.env / .env.*（.env.example 除外）/ credentials.env /
      *.db / *.sqlite* / *.key / *.pem / .git / __pycache__ / node_modules / .venv）；
    - 目录里出现符号链接/junction 时直接中止——链接会把目录外的私密文件一起打进发布包；
    - 对全部打入包的文本文件执行 credential_guard.assert_safe_payload()，命中即阻止打包。

    Raises:
        StoreError: missing_dir（目录不存在）/ unsafe（含链接或疑似凭据）/ manifest（清单不合规或超限）。
    """
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise StoreError(f"目录不存在：{root}", kind="missing_dir")
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if _should_skip_pack_path(rel):
            continue
        if p.is_symlink() or (os.name == "nt" and p.is_junction()):
            raise StoreError(
                f"目录内存在链接，已中止打包：{rel.as_posix()}", kind="unsafe")
    manifest_file = root / plugin_manifest.MANIFEST_FILENAME
    if not manifest_file.is_file():
        raise StoreError(
            f"目录内缺 {plugin_manifest.MANIFEST_FILENAME}（插件清单 v2；旧的 manifest.json 已废弃）",
            kind="manifest",
        )
    try:
        manifest = plugin_manifest.parse(manifest_file.read_text(encoding="utf-8"))
    except PluginError as e:
        raise StoreError(str(e), kind="manifest") from e
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root)
            if _should_skip_pack_path(rel) or not p.is_file():
                continue
            rel_posix = rel.as_posix()
            raw = p.read_bytes()
            if b"\x00" not in raw:
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    text = None
                if text is not None:
                    try:
                        credential_guard.assert_safe_payload({"file": rel_posix, "content": text})
                    except ValueError as e:
                        raise StoreError(
                            f"文件 {rel_posix} 命中凭据安全检查，已阻止打包（请移除敏感内容后再打包提交）",
                            kind="unsafe",
                        ) from e
            zf.writestr(rel_posix, raw)
    data = buf.getvalue()
    if len(data) > MAX_PAYLOAD:
        raise StoreError(
            f"打包后超过 {MAX_PAYLOAD // 1024 // 1024}MB 上限（当前 {len(data) // 1024 // 1024}MB）",
            kind="manifest",
        )
    return data, manifest


def exports_dir() -> Path:
    """发布产物落点（exports/store；运行时数据，gitignore）。"""
    return Path(STUDIO_ROOT) / "exports" / "store"
# ---------------------------------------------------------------------------
# 云端交互（Studio 云服务 /cloud/v1，端点表 cloud 类别）
# ---------------------------------------------------------------------------
#
# 云服务返回统一外壳 {code, msg, data, ai_note, request_id}，失败时 code 与 HTTP 状态一致、
# 另有 error{type,fix,retryable,context}。本模块只做「解外壳 + 把错误类型翻成本地 kind」，
# 业务码（CLOUD_*）通过 StoreError.cloud_code 保留给路由层写进 error.context。

def _cloud_base() -> str:
    """云服务基址：环境变量 QXC_STORE_BASE_URL 优先（私有源），否则取端点表 cloud 首选。"""
    override = os.environ.get("QXC_STORE_BASE_URL", "").strip().rstrip("/")
    return override or endpoints.get("cloud").rstrip("/")


def store_base() -> str:
    """当前商店源地址（界面展示与排障用；纯本地读取，不联网）。"""
    return _cloud_base()


def _kind_for(status: int, code: str) -> str:
    """把云端状态码 + 业务码翻成本地失败类别（路由层据此选错误码）。

    Args:
        status: HTTP 状态码。
        code: 云端业务错误码（CLOUD_PLUGIN_NOT_FOUND 等，可能为空）。
    Returns:
        manifest / unsafe / missing_dir / login / not_found / not_approved /
        conflict / rejected / remote / network 之一。
    """
    if status >= 500:
        return "network"           # 云服务自身故障：按上游不可用上报（不是用户操作问题）
    if status == 401:
        return "login"
    if code in ("CLOUD_PLUGIN_NOT_FOUND", "CLOUD_VERSION_NOT_FOUND"):
        return "not_found"
    if code in ("CLOUD_NOT_APPROVED",):
        return "not_approved"
    if status == 409 or code in ("CLOUD_PLUGIN_TAKEN", "CLOUD_PLUGIN_EXISTS",
                                 "CLOUD_VERSION_NOT_INCREASING", "CLOUD_NOT_AUTHOR"):
        return "conflict"
    if status == 422:
        return "rejected"          # 自动审核驳回（清单/密钥/措辞/L2 声明/版本号…）
    return "remote"


def _payload_error(status: int, payload: dict) -> StoreError:
    """把云端失败外壳转成 StoreError（错误码与处置动作一并带上，不复制原始响应体）。"""
    err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
    code = str(err.get("type") or "")
    msg = str(payload.get("msg") or "").strip()
    fix = str(err.get("fix") or "").strip()
    detail = msg or f"云服务返回 HTTP {status}"
    if fix:
        detail = f"{detail}（处置：{fix}）"
    kind = _kind_for(status, code)
    exc = StoreError(detail[:300], kind=kind)
    exc.cloud_code = code
    exc.cloud_status = status
    return exc


async def _http(method: str, path: str, *, params: dict | None = None, json=None,
                files=None, data=None, need_token: bool = False,
                timeout: float = 30.0) -> httpx.Response:
    """云服务唯一出口：拼地址、带令牌、按端点表降级（网络错误/5xx 换下一个候选重试一次）。

    Args:
        method: HTTP 方法。
        path: 以 / 开头的云服务路径（如 /plugins）。
        params/json/files/data: 透传给 httpx。
        need_token: 是否带工作台令牌（X-ABV2-Token）；未登录抛 kind=login。
        timeout: 单次超时秒数（上传/下载包体用大值）。
    Returns:
        原始响应（调用方按状态码判业务结论；zip 下载直接用 resp.content）。
    Raises:
        StoreError: kind=login（未登录）/ kind=network（两个候选都不可达）。
    """
    headers = {}
    if need_token:
        try:
            headers["X-ABV2-Token"] = await ensure_access(endpoints.get("auth"), AUTH_CLIENT_ID)
        except TokenError as e:
            raise StoreError("该操作需先在「系统设置 → 数据源与账号」登录球小策账号", kind="login") from e
    try:
        return await endpoints.request("cloud", method, path, base=_cloud_base(), params=params,
                                       json=json, files=files, data=data, headers=headers,
                                       timeout=timeout)
    except endpoints.EndpointUnreachable as e:
        raise StoreError(f"Studio 云服务不可达（{e.last_error}）", kind="network") from e


async def _json_of(resp: httpx.Response) -> dict:
    """解析云服务响应体；非 JSON 视为协议异常（不复制响应正文，避免回显敏感内容）。"""
    try:
        payload = resp.json()
    except Exception as e:  # noqa: BLE001
        raise StoreError(f"云服务返回异常（HTTP {resp.status_code}，响应不是 JSON）", kind="remote") from e
    if not isinstance(payload, dict):
        raise StoreError(f"云服务返回异常（HTTP {resp.status_code}，外壳结构不对）", kind="remote")
    return payload


async def _data(method: str, path: str, **kwargs) -> dict:
    """发请求并解出 data；非 2xx 或外壳异常一律抛 StoreError。"""
    resp = await _http(method, path, **kwargs)
    payload = await _json_of(resp)
    if resp.status_code >= 400 or payload.get("error"):
        raise _payload_error(resp.status_code, payload)
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def _normalize_plugin(item: dict) -> dict:
    """云端插件项 → 界面/接口通用字段（云端原生字段保留，另补旧字段别名）。

    为什么要别名：界面（工坊「商店」卡片）读 slug / description / type / author / rating_avg，
    云端字段是 id / summary / category / author{name} / rating{average,count}。
    两边都保留，避免界面与 AI 读到两套不一致的数据。
    """
    author = item.get("author") or {}
    author_name = author.get("name") if isinstance(author, dict) else str(author or "")
    rating = item.get("rating") or {}
    return {
        **item,
        "slug": item.get("id"),
        "description": item.get("summary"),
        "type": item.get("category"),
        "author": author_name or "",
        "rating_avg": rating.get("average"),
        "review_count": rating.get("count") or 0,
    }


async def browse(q: str = "", ptype: str = "", page: int = 1, page_size: int = 20) -> dict:
    """浏览云端商店（已上架插件；匿名可读）。

    Args:
        q: 关键词（匹配 id/名称/简介）。
        ptype: 分类（对应云端 category；空表示全部）。
        page: 页码，从 1 起。
        page_size: 每页条数（云端上限 100）。
    Returns:
        {list, items, total, page, page_size}：list 与 items 是同一份数据（前者云端口径，后者旧字段别名）。
    """
    data = await _data("GET", "/plugins", params={
        "q": q or "", "category": ptype or "", "page": max(1, int(page or 1)),
        "page_size": max(1, min(100, int(page_size or 20))),
    })
    items = [_normalize_plugin(p) for p in (data.get("list") or []) if isinstance(p, dict)]
    return {
        "list": items,
        "items": items,
        "total": int(data.get("total") or len(items)),
        "page": max(1, int(page or 1)),
        "page_size": max(1, min(100, int(page_size or 20))),
    }


async def detail(slug: str) -> dict:
    """云端插件详情（含已上架版本与评分聚合）。"""
    clean_slug = _validate_slug(slug)
    data = await _data("GET", f"/plugins/{clean_slug}")
    return _normalize_plugin(data)


async def _latest_version(slug: str) -> str:
    """取云端该插件最新已上架版本号；没有已上架版本时抛 kind=not_found。"""
    clean_slug = _validate_slug(slug)
    data = await _data("GET", f"/plugins/{clean_slug}")
    version = str(data.get("latest_version") or "").strip()
    if not version:
        raise StoreError(
            "该插件还没有通过审核的版本，暂时无法安装（作者提交后需管理员通过才上架）",
            kind="not_approved",
        )
    return _validate_version(version)


async def install_from_cloud(
    slug: str,
    version: str = "",
    *,
    max_unconfirmed_level: int | None = None,
) -> dict:
    """下载已签名包并交给插件安装器（摘要、签名、解包安全由安装器统一负责）。

    Args:
        slug: 云端插件 id。
        version: 目标版本；留空取云端 latest_version（只取已上架版本）。
        max_unconfirmed_level: 透传给安装器，限制免确认安装的最高真实等级。
    Returns:
        安装后的登记项（installer.install_from_bytes 的返回值）。
    Raises:
        StoreError: 云端拒绝 / 不可达 / 包体异常。
        PluginError: 安装器的各类拒绝（路由层映射成 PLUGIN_* 错误码）。
    """
    clean_slug = _validate_slug(slug)
    target = _validate_version(version) if (version or "").strip() else await _latest_version(clean_slug)
    resp = await _http("GET", f"/plugins/{clean_slug}/download/{target}", timeout=120)
    if resp.status_code >= 400:
        raise _payload_error(resp.status_code, await _json_of(resp))
    raw = resp.content or b""
    if not raw:
        raise StoreError("云服务返回的包体为空（下载可能被截断，请重试）", kind="remote")
    expect = (resp.headers.get("x-qxc-sha256") or "").strip().lower()
    return plugin_installer.install_from_bytes(
        raw,
        source="store",
        expect_sha256=expect,
        expect_id=clean_slug,
        max_unconfirmed_level=max_unconfirmed_level,
    )


async def submit(dir_path: str, category: str = "other", summary: str = "") -> dict:
    """打包目录并提交到云服务（新插件 POST /plugins；已有同 id 则追加版本）。

    云端会跑自动审核（清单/解包安全/密钥扫描/措辞/L2 声明），通过后进入 pending 等管理员签名。
    自动审核驳回时抛 kind=rejected（原地返工，不要绕过）。

    Raises:
        StoreError: 本地打包失败 / 未登录 / 云端不可达 / 自动审核驳回。
    """
    zip_bytes, manifest = pack_dir(dir_path)
    plugin_id = str(manifest.get("id") or "")
    files = {"file": (f"{plugin_id}-{manifest.get('version')}.zip", zip_bytes, "application/zip")}
    form = {"category": (category or "other").strip() or "other", "summary": (summary or "").strip()}
    resp = await _http("POST", "/plugins", files=files, data=form, need_token=True, timeout=120)
    payload = await _json_of(resp)
    if resp.status_code < 400 and not payload.get("error"):
        return payload.get("data") or {}
    err = _payload_error(resp.status_code, payload)
    if err.cloud_code == "CLOUD_PLUGIN_EXISTS":
        # 自己已经提交过同 id：改调追加版本，避免让发布者手工换 id
        resp = await _http("POST", f"/plugins/{plugin_id}/versions", files=files, data=form,
                           need_token=True, timeout=120)
        payload = await _json_of(resp)
        if resp.status_code >= 400 or payload.get("error"):
            raise _payload_error(resp.status_code, payload)
        return payload.get("data") or {}
    raise err


async def my_submissions() -> list[dict]:
    """我的发布：我提交过的插件与各版本审核状态（每个版本一行，按提交时间倒序）。"""
    data = await _data("GET", "/me/plugins", need_token=True)
    rows: list[dict] = []
    for plugin in data.get("list") or []:
        if not isinstance(plugin, dict):
            continue
        base = _normalize_plugin(plugin)
        versions = plugin.get("versions") or []
        if not versions:
            rows.append({**base, "version": None, "status": "unsubmitted",
                         "created_at": plugin.get("updated_at"), "review_note": ""})
            continue
        for version in versions:
            if not isinstance(version, dict):
                continue
            rows.append({
                **base,
                "version": version.get("version"),
                "level": version.get("level", base.get("level")),
                "status": version.get("status"),
                "requires_manual": version.get("requires_manual"),
                "failed_rules": version.get("failed_rules") or [],
                "review_note": version.get("reason") or "",
                "created_at": version.get("submitted_at"),
                "approved_at": version.get("approved_at"),
            })
    return rows


async def list_reviews(slug: str, page: int = 1, page_size: int = 20) -> dict:
    """某插件的评分评论（匿名可读）。"""
    clean_slug = _validate_slug(slug)
    data = await _data("GET", f"/plugins/{clean_slug}/reviews",
                       params={"page": max(1, int(page or 1)),
                               "page_size": max(1, min(100, int(page_size or 20)))})
    rating = data.get("rating") or {}
    return {
        "list": data.get("list") or [],
        "reviews": data.get("list") or [],
        "total": int(data.get("total") or 0),
        "rating": rating,
        "rating_avg": rating.get("average"),
        "review_count": rating.get("count") or 0,
    }


async def add_review(slug: str, rating: int, comment: str = "") -> dict:
    """提交/更新评分评论（需登录；同一账号一人一条）。"""
    clean_slug = _validate_slug(slug)
    data = await _data("POST", f"/plugins/{clean_slug}/reviews",
                       json={"rating": int(rating), "content": (comment or "").strip()},
                       need_token=True)
    agg = data.get("rating") or {}
    return {**data, "rating_avg": agg.get("average"), "review_count": agg.get("count") or 0}
