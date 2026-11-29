"""插件 API：安装 / 开发者模式挂载 / 启停 / 更新 / 回滚 / 卸载 / 设置 / 密钥 / 日志 / 开发者开关。

全部端点走统一外壳（QxcRoute）：端点只返回业务数据，失败一律 raise QxcError；
服务层 PluginError 的 kind 在路由层映射成稳定错误码（每类拒绝原因一个码）。

引擎重载：启停、安装、更新、回滚、卸载之后都要让新建的引擎实例读到新挂载
（L2 写的是 patch、L1 改的是链接农场），这里统一调用适配器既有的实例回收入口
`engine.reset_instances()`——空闲实例立即回收，在途实例登记到 _pending_reset，
本轮结束后销毁，不打断正在跑的研究。
"""
import logging

from fastapi import APIRouter, File, Query, Request, UploadFile
from pydantic import BaseModel

from ..contract import QxcError, QxcRoute, ok
from ..plugins import installer
from ..plugins import registry as plugin_registry
from ..plugins.errors import PluginError
from ..services import store_service
from ..services.store_service import StoreError

logger = logging.getLogger("qxc.plugins")

router = APIRouter(prefix="/api/plugins", tags=["plugins"], route_class=QxcRoute)

# 服务层 PluginError.kind → 契约错误码；未知 kind 按「清单不合规」兜底：
# 宁可 422 带原因，也不能把可修的校验问题谎报成 500。
_KIND_CODES = {
    "manifest": "PLUGIN_MANIFEST_INVALID",
    "id": "PLUGIN_ID_INVALID",
    "skill_name": "PLUGIN_SKILL_NAME",
    "studio": "PLUGIN_STUDIO_VERSION_MISMATCH",
    "license": "PLUGIN_LICENSE_PAID",
    "secret_name": "PLUGIN_SECRET_NOT_DECLARED",
    "secret_undeclared": "PLUGIN_SECRET_NOT_DECLARED",
    "zip": "PLUGIN_MANIFEST_INVALID",
    "unsafe": "PLUGIN_PACKAGE_UNSAFE",
    "too_large": "PLUGIN_PACKAGE_TOO_LARGE",
    "checksum": "PLUGIN_HASH_MISMATCH",
    "unsigned": "PLUGIN_UNSIGNED",
    "signature": "PLUGIN_SIGNATURE_INVALID",
    "signing_key": "PLUGIN_SIGNING_KEY_MISSING",
    "suspected_secret": "PLUGIN_SUSPECTED_SECRET",
    "dependency": "PLUGIN_DEPENDENCY_UNPINNED",
    "dependency_install": "PLUGIN_DEPENDENCY_INSTALL_FAILED",
    "write": "PLUGIN_INSTALL_FAILED",
    "not_installed": "PLUGIN_NOT_FOUND",
    "conflict": "PLUGIN_ID_CONFLICT",
    "dev_mode": "PLUGIN_DEV_MODE_REQUIRED",
    "no_rollback": "PLUGIN_NO_ROLLBACK",
    "settings": "PLUGIN_SETTINGS_INVALID",
}


def _fail(e: PluginError) -> QxcError:
    """把插件服务层异常转成契约错误码（按 kind 区分原因，上下文只放原因文本）。"""
    code = _KIND_CODES.get(getattr(e, "kind", "") or "", "PLUGIN_MANIFEST_INVALID")
    detail = str(e).strip()[:300] or "插件操作被拒绝（服务层未给出原因）"
    if code == "PLUGIN_NOT_FOUND":
        # 该错误码的 msg 模板带 plugin_id；无 id 的调用方（安装类端点）不该出现该码，
        # 真出现时给一个明确占位，避免把 "{plugin_id}" 原样丢给调用方。
        return QxcError(code, plugin_id="(未指定)")
    return QxcError(code, detail=detail)


def plugin_failure(e: PluginError, plugin_id: str | None = None) -> QxcError:
    """服务层 PluginError → QxcError（供本模块与 store 薄壳共同使用）。

    Args:
        e: 插件服务层异常。
        plugin_id: 目标插件 id；未安装类错误用它填充 msg 占位符。
    """
    return _fail_for(plugin_id or "", e) if plugin_id else _fail(e)


def _fail_for(plugin_id: str, e: PluginError) -> QxcError:
    """带插件 id 的错误（未安装时会出现在 msg 里，便于调用方确认自己查的是哪个 id）。"""
    code = _KIND_CODES.get(getattr(e, "kind", "") or "", "PLUGIN_MANIFEST_INVALID")
    detail = str(e).strip()[:300] or "插件操作被拒绝（服务层未给出原因）"
    if code == "PLUGIN_NOT_FOUND":
        return QxcError(code, plugin_id=plugin_id)
    return QxcError(code, detail=detail)


def reset_engine(request: Request) -> bool:
    """回收引擎空闲实例，让新挂载在下次新建会话时生效；返回是否执行了回收。"""
    engine = getattr(request.app.state, "engine", None)
    reset = getattr(engine, "reset_instances", None)
    if reset is None:
        return False
    try:
        reset()
        return True
    except Exception:  # noqa: BLE001  回收失败不该让插件操作整体失败
        logger.exception("插件变更后回收引擎实例失败（重启后生效）")
        return False


def _reload_note(reset: bool) -> str:
    """引擎重载说明（成功/失败两种口径，写进 ai_note 后缀）。"""
    if reset:
        return "空闲引擎实例已回收：新建会话即按新挂载运行；在途会话结束后自然重建。"
    return "当前没有可回收的引擎实例（或回收失败），重启 Studio 后新挂载才会生效。"


class EnabledBody(BaseModel):
    """启停请求。"""

    enabled: bool


class PathBody(BaseModel):
    """开发者模式挂载请求（本地目录绝对路径）。"""

    path: str


class SecretBody(BaseModel):
    """密钥写入请求（{短名: 值}，值为空串表示删除）。"""

    secrets: dict[str, str] = {}


class DevModeBody(BaseModel):
    """开发者模式开关请求。"""

    enabled: bool


_STORE_KIND_CODES = {
    "manifest": "STORE_PACKAGE_INVALID",
    "unsafe": "STORE_PACKAGE_UNSAFE",
    "missing_dir": "STORE_SOURCE_DIR_MISSING",
    "login": "STORE_LOGIN_REQUIRED",
    "not_found": "STORE_PLUGIN_NOT_FOUND",
    "not_approved": "STORE_NOT_APPROVED",
    "conflict": "STORE_SUBMIT_CONFLICT",
    "rejected": "STORE_SUBMIT_REJECTED",
    "remote": "STORE_REMOTE_REJECTED",
    "network": "UPSTREAM_UNAVAILABLE",
}


def store_failure(e: StoreError) -> QxcError:
    """把商店服务层异常转成契约错误码（供本模块与 workshop 路由共用）。"""
    code = _STORE_KIND_CODES.get(getattr(e, "kind", "") or "", "STORE_REMOTE_REJECTED")
    detail = str(e).strip()[:300] or "商店操作被拒绝（服务层未给出原因）"
    cloud_code = str(getattr(e, "cloud_code", "") or "")
    extra = {"detail": detail}
    if cloud_code:
        extra["cloud_code"] = cloud_code
    if code == "UPSTREAM_UNAVAILABLE":
        return QxcError(code, service="Studio 云服务", **extra)
    return QxcError(code, **extra)


class StoreIdBody(BaseModel):
    """按插件 id 操作（启停、卸载）。"""

    id: str


class StoreEnabledBody(BaseModel):
    """商店侧启停请求。"""

    id: str
    enabled: bool


class StoreSlugBody(BaseModel):
    """云端包标识。"""

    slug: str
    version: str = ""


class StorePathBody(BaseModel):
    """发布侧打包的源目录路径。"""

    path: str


class StoreReviewBody(BaseModel):
    """评分请求。"""

    rating: int = 5
    comment: str = ""


@router.get("")
def list_plugins():
    """已装插件列表（含等级、来源、启用状态与权限摘要）。"""
    return installer.list_installed()


@router.get("/dev-mode")
def get_dev_mode():
    """开发者模式开关状态。"""
    return {"enabled": installer.dev_mode()}


@router.put("/dev-mode")
def put_dev_mode(body: DevModeBody):
    """开关开发者模式（允许安装未签名 L2/L3、允许挂载本地目录）。"""
    enabled = installer.set_dev_mode(bool(body.enabled))
    msg = "已打开开发者模式：可以安装未签名的 L2/L3 插件与挂载本地目录" if enabled else "已关闭开发者模式"
    return ok({"enabled": enabled}, msg=msg)


@router.post("/install", status_code=201)
async def install_plugin(request: Request, file: UploadFile = File(...)):
    """安装插件包（multipart zip；校验摘要/清单/签名/包内密钥/解包安全性）。"""
    raw = await file.read()
    if not raw:
        raise QxcError("PLUGIN_MANIFEST_INVALID", detail="上传的包是空文件")
    try:
        entry = installer.install_from_bytes(raw, source="local")
    except PluginError as e:
        raise _fail(e) from e
    reset = reset_engine(request)
    return ok(
        installer.describe(entry),
        msg=f"已安装插件 {entry['id']} {entry['version']}（L{entry['level']}）",
        ai_note=f"插件已挂载：{_reload_note(reset)}",
        status_code=201,
    )


@router.post("/dev-link", status_code=201)
def dev_link(request: Request, body: PathBody):
    """开发者模式下把本地目录挂成插件（不复制、不签名，改文件即生效）。"""
    try:
        entry = installer.install_dev_dir(body.path)
    except PluginError as e:
        raise _fail(e) from e
    reset = reset_engine(request)
    return ok(
        installer.describe(entry),
        msg=f"已挂载本地插件目录：{entry['id']}",
        ai_note=f"改本地目录里的文件后，新建会话即读到新内容；{_reload_note(reset)}",
        status_code=201,
    )


# ---------------------------------------------------------------------------
# 商店合流路由（原 /api/store/* → /api/plugins/store/*，必须位于 /{plugin_id} 之前）
# ---------------------------------------------------------------------------

@router.get("/store/installed")
def store_installed():
    """已装插件列表（与 GET /api/plugins 同源）。"""
    return installer.list_installed()


@router.get("/store/browse")
async def store_browse(q: str = Query(""), type: str = Query(""), page: int = Query(1, ge=1)):
    """浏览云端商店（已上架插件；匿名可读）。"""
    try:
        return await store_service.browse(q, type, page)
    except StoreError as e:
        raise store_failure(e) from e


@router.get("/store/detail/{slug}")
async def store_detail(slug: str):
    """云端包详情（含版本列表）。"""
    try:
        return await store_service.detail(slug)
    except StoreError as e:
        raise store_failure(e) from e


async def _do_store_install_cloud(request: Request, body: StoreSlugBody):
    try:
        entry = await store_service.install_from_cloud(body.slug, body.version)
    except StoreError as e:
        raise store_failure(e) from e
    except PluginError as e:
        raise plugin_failure(e, body.slug) from e
    reset = reset_engine(request)
    sig_note = (
        "云端包已通过摘要与签名校验并挂载"
        if entry.get("signed")
        else "云端包已在开发者模式下跳过签名校验并挂载（未签名）"
    )
    return ok(
        installer.describe(entry),
        msg=f"已安装插件 {entry['id']} {entry['version']}",
        ai_note=f"{sig_note}；{_reload_note(reset)}",
    )


@router.post("/store/install")
async def store_install(request: Request, body: StoreSlugBody):
    """从云端商店安装插件。"""
    return await _do_store_install_cloud(request, body)


@router.post("/store/install/cloud")
async def store_install_cloud(request: Request, body: StoreSlugBody):
    """从云端安装插件（/store/install 别名）。"""
    return await _do_store_install_cloud(request, body)


@router.post("/store/install/local", status_code=201)
async def store_install_local(request: Request, file: UploadFile = File(...)):
    """本地 zip 导入安装。"""
    raw = await file.read()
    if not raw:
        raise QxcError("PLUGIN_MANIFEST_INVALID", detail="上传的包是空文件")
    try:
        entry = installer.install_from_bytes(raw, source="local")
    except PluginError as e:
        raise plugin_failure(e) from e
    reset = reset_engine(request)
    return ok(
        installer.describe(entry),
        msg=f"已安装插件 {entry['id']} {entry['version']}",
        ai_note=f"本地包已安装并挂载；{_reload_note(reset)}",
        status_code=201,
    )


@router.post("/store/uninstall")
def store_uninstall(request: Request, body: StoreIdBody):
    """卸载插件（保留私有数据）。"""
    try:
        result = installer.uninstall(body.id, keep_data=True)
    except PluginError as e:
        raise plugin_failure(e, body.id) from e
    reset = reset_engine(request)
    return ok(result, msg=f"已卸载插件 {body.id}", ai_note=_reload_note(reset))


@router.put("/store/enabled")
def store_set_enabled(request: Request, body: StoreEnabledBody):
    """启用/停用插件（摘除或恢复挂载，不删文件）。"""
    try:
        result = installer.set_enabled(body.id, bool(body.enabled))
    except PluginError as e:
        raise plugin_failure(e, body.id) from e
    reset = reset_engine(request)
    return ok(
        result,
        msg=f"已{'启用' if result['enabled'] else '停用'}插件 {body.id}",
        ai_note=_reload_note(reset),
    )


@router.post("/store/pack")
def store_pack(body: StorePathBody):
    """把插件目录打包为 zip（写入 exports/store/）。"""
    try:
        zip_bytes, manifest = store_service.pack_dir(body.path)
    except StoreError as e:
        raise store_failure(e) from e
    out_dir = store_service.exports_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{manifest['id']}-{manifest['version']}.zip"
    path = out_dir / fname
    path.write_bytes(zip_bytes)
    return {
        "file": str(path),
        "filename": fname,
        "size": len(zip_bytes),
        "sha256": store_service._sha256(zip_bytes),
        "manifest": manifest,
    }


@router.post("/store/submit")
async def store_submit(body: StorePathBody):
    """发布到云端商店（需登录）。"""
    try:
        return await store_service.submit(body.path)
    except StoreError as e:
        raise store_failure(e) from e


@router.get("/store/mine")
async def store_mine():
    """我的发布：我提交过的包与各版本审核状态（需登录）。"""
    try:
        return await store_service.my_submissions()
    except StoreError as e:
        raise store_failure(e) from e


@router.get("/store/my")
async def store_my():
    """我的发布（/store/mine 别名）。"""
    try:
        return await store_service.my_submissions()
    except StoreError as e:
        raise store_failure(e) from e


@router.get("/store/reviews/{slug}")
async def store_list_reviews(slug: str):
    """某包的评分评论汇总（匿名可读）。"""
    try:
        return await store_service.list_reviews(slug)
    except StoreError as e:
        raise store_failure(e) from e


@router.post("/store/reviews/{slug}")
async def store_add_review(slug: str, body: StoreReviewBody):
    """提交/更新评分评论（需登录）。"""
    try:
        return await store_service.add_review(slug, body.rating, body.comment)
    except StoreError as e:
        raise store_failure(e) from e


@router.get("/store/source")
def store_source():
    """当前商店源站点（纯本地配置读取，不联网）。"""
    return {"base": store_service.store_base()}


@router.get("/{plugin_id}")
def plugin_detail(plugin_id: str):
    """插件详情（清单、版本、设置、已配置密钥名与内容目录）。"""
    try:
        return installer.detail(plugin_id)
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e


@router.put("/{plugin_id}/enabled")
def set_plugin_enabled(request: Request, plugin_id: str, body: EnabledBody):
    """启用/停用插件（摘除或恢复挂载，不删文件）。"""
    try:
        result = installer.set_enabled(plugin_id, bool(body.enabled))
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e
    reset = reset_engine(request)
    return ok(
        result,
        msg=f"已{'启用' if result['enabled'] else '停用'}插件 {plugin_id}",
        ai_note=_reload_note(reset),
    )


@router.post("/{plugin_id}/update")
async def update_plugin(request: Request, plugin_id: str, file: UploadFile = File(...)):
    """更新到上传包里的版本（失败自动回滚到原版本）。"""
    raw = await file.read()
    if not raw:
        raise QxcError("PLUGIN_MANIFEST_INVALID", detail="上传的包是空文件")
    try:
        entry = installer.update_from_bytes(plugin_id, raw)
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e
    reset = reset_engine(request)
    return ok(
        installer.describe(entry),
        msg=f"已更新插件 {plugin_id} 到 {entry['version']}",
        ai_note=f"更新失败会自动回滚原版本，旧版本目录仍保留；{_reload_note(reset)}",
    )


@router.post("/{plugin_id}/rollback")
def rollback_plugin(request: Request, plugin_id: str):
    """回滚到上一个已安装版本。"""
    try:
        entry = installer.rollback(plugin_id)
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e
    reset = reset_engine(request)
    return ok(
        installer.describe(entry),
        msg=f"已回滚插件 {plugin_id} 到 {entry['version']}",
        ai_note=_reload_note(reset),
    )


@router.delete("/{plugin_id}")
def uninstall_plugin(request: Request, plugin_id: str, keep_data: bool = Query(True)):
    """卸载插件（keep_data=true 保留插件私有数据）。"""
    try:
        result = installer.uninstall(plugin_id, keep_data=keep_data)
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e
    reset = reset_engine(request)
    kept = "插件私有数据已保留" if result["data_kept"] else "插件私有数据已删除"
    return ok(result, msg=f"已卸载插件 {plugin_id}（{kept}）", ai_note=_reload_note(reset))


@router.get("/{plugin_id}/settings")
def get_plugin_settings(plugin_id: str):
    """读插件非机密设置。"""
    try:
        return installer.get_settings(plugin_id)
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e


@router.put("/{plugin_id}/settings")
def put_plugin_settings(plugin_id: str, body: dict):
    """覆盖写插件非机密设置（按插件 settings schema 校验）。"""
    try:
        saved = installer.save_settings(plugin_id, body)
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e
    return ok(saved, msg=f"已保存插件 {plugin_id} 的设置（{len(saved)} 项）")


@router.put("/{plugin_id}/secrets")
def put_plugin_secrets(plugin_id: str, body: SecretBody):
    """写入插件声明的密钥（只写不读：返回已配置的键名列表，绝不回显值）。"""
    try:
        result = installer.set_secret_values(plugin_id, body.secrets)
    except PluginError as e:
        raise _fail_for(plugin_id, e) from e
    return ok(
        result,
        msg=f"已写入 {len(body.secrets)} 个密钥（当前已配置 {len(result['configured'])} 个）",
        ai_note="返回值只有已配置的键名，没有任何密钥值；密钥落本机 B 类凭据文件，"
                "L2 子进程下次启动即读到新值。",
    )


@router.get("/{plugin_id}/logs")
def plugin_logs(plugin_id: str, limit: int = Query(200, ge=1, le=1000)):
    """插件日志尾部（安装、启停、更新、密钥写入等生命周期事件）。"""
    if not plugin_registry.get(plugin_id):
        raise QxcError("PLUGIN_NOT_FOUND", plugin_id=plugin_id)
    return installer.read_logs(plugin_id, limit)
