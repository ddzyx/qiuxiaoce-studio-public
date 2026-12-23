"""云同步 API：状态 / 上传本机快照 / 版本历史 / 恢复前预览 / 从云端恢复 / 补装插件 / 定时自动上传。

远端为 Studio 云服务 `{cloud}/sync/snapshots`（端点表 cloud 类别），令牌复用工作台授权
（X-ABV2-Token）。隐私开关 sync_enabled 关闭时一律拒绝——同步是显式行为，不做后台静默上传；
自动上传是用户在「系统设置 → 备份与同步」显式选定间隔后才启用的可选项（默认关闭）。
云服务失联时统一报 UPSTREAM_UNAVAILABLE（service=Studio 云服务），本地功能不受影响。
统一外壳（QxcRoute）：服务层 SyncError 的 kind 在路由层映射成稳定错误码——
同步未开启、未登录、载荷含凭据、体积超限、快照损坏/不可信、云端拒绝、恢复冲突各不相同。
"""
import time
from urllib.parse import quote

from fastapi import APIRouter, File, Query, Response, UploadFile
from pydantic import BaseModel, Field

from ..contract import QxcError, QxcRoute, ok
from ..services import backup_service, sync_scheduler, sync_service
from ..services.backup_service import BackupError
from ..services.sync_service import SyncError

router = APIRouter(prefix="/api/sync", tags=["sync"], route_class=QxcRoute)

# 服务层 SyncError.kind → 契约错误码。network 归入通用 UPSTREAM_UNAVAILABLE（带 service 名）。
_KIND_CODES = {
    "disabled": "SYNC_CLOUD_DISABLED",          # 隐私开关未打开
    "login": "SYNC_AUTH_REQUIRED",              # 未登录/令牌失效
    "secret": "SYNC_PAYLOAD_HAS_SECRET",        # 载荷命中凭据特征（拦下，不脱敏）
    "too_large": "SYNC_PAYLOAD_TOO_LARGE",      # 载荷超过体积上限
    "snapshot_invalid": "SYNC_SNAPSHOT_INVALID",  # 远端快照解码/校验和/版本异常
    "remote_empty": "SYNC_REMOTE_EMPTY",        # 云端还没有该账号的快照
    "remote": "SYNC_REMOTE_REJECTED",           # 云端返回非 200
    "network": "UPSTREAM_UNAVAILABLE",          # 云端不可达
    "restore_conflict": "SYNC_RESTORE_CONFLICT",  # 预览后云端版本或本地数据已变
    "restore_aborted": "SYNC_RESTORE_ABORTED",  # 写前预检失败，整体放弃
    "restore_partial": "SYNC_RESTORE_PARTIAL",  # 库已提交、暂存文件替换中断（启动自愈续完）
    "auto_interval": "SYNC_AUTO_INTERVAL_INVALID",  # 自动上传间隔不在候选值内
    "passphrase_required": "SYNC_PASSPHRASE_REQUIRED",  # 加密快照缺口令
    "passphrase_invalid": "SYNC_PASSPHRASE_INVALID",    # 加密口令不匹配
    "passphrase_weak": "SYNC_PASSPHRASE_WEAK",          # 口令过短
}


def _fail(e: SyncError) -> QxcError:
    """把云同步服务层异常转成契约错误码。

    Args:
        e: 服务层抛出的 SyncError（带 kind）。
    Returns:
        对应错误码的 QxcError；服务层中文原因截断 200 字后放进 msg 与 error.context.detail。
    """
    code = _KIND_CODES.get(getattr(e, "kind", "") or "", "SYNC_REMOTE_REJECTED")
    detail = str(e).strip()[:200] or "云同步请求被拒绝（服务层未给出原因）"
    if code == "UPSTREAM_UNAVAILABLE":
        # 云服务失联：本地功能（研究、已装插件、演示源）不受影响，只有同步/商店不可用
        return QxcError(code, service="Studio 云服务", detail=detail)
    return QxcError(code, detail=detail)


@router.get("/status")
def get_status():
    """云同步状态：登录态、开关、设备号、本地条目数、上次上传/恢复时间。"""
    return sync_service.status()


class PullBody(BaseModel):
    """恢复请求：restore=False 时只预览云端快照信息，不落本地库。

    expect_revision/expect_state：预览返回的云端版本号与本地状态指纹；
    确认恢复时回传，云端或本地任一已变化即拒绝（防止落库内容与所见预览不符）。
    rev：指定历史版本（省略取云端最新），版本号来自 GET /api/sync/snapshots。
    """

    restore: bool = True
    expect_revision: int | None = None
    expect_state: str | None = None
    rev: int | None = None


class PluginPickBody(BaseModel):
    """补装插件请求：ids 省略 = 只补 L1；confirm 里列出用户已逐个确认权限的 L2/L3。"""

    ids: list[str] = Field(default_factory=list)
    confirm: list[str] = Field(default_factory=list)


@router.post("/push")
async def push():
    """上传本机快照到云端（会话/消息/成果/Prompt/设置/记忆/文本材料/用户自建资产/插件清单；不含凭据）。"""
    try:
        return await sync_service.push()
    except SyncError as e:
        raise _fail(e) from e


@router.post("/pull")
async def pull(body: PullBody | None = None):
    """从云端恢复：默认合并进本地库；合并规则为较新者胜（见服务层说明）。"""
    b = body or PullBody()
    try:
        return await sync_service.pull(b.restore, b.expect_revision, b.expect_state, b.rev)
    except SyncError as e:
        raise _fail(e) from e


@router.post("/preview")
async def preview(rev: int | None = Query(None, description="要预览的云端版本号，省略取最新")):
    """恢复前差异预览：拉取云端快照并算出将新增/更新/保留/冲突的条目，不写本地库。"""
    try:
        return await sync_service.preview(rev)
    except SyncError as e:
        raise _fail(e) from e


@router.get("/snapshots")
async def snapshots():
    """云端快照历史（不含 payload）：每项的 rev 可直接传给 pull/preview。"""
    try:
        return await sync_service.snapshots()
    except SyncError as e:
        raise _fail(e) from e


@router.get("/missing-plugins")
async def missing_plugins(rev: int | None = Query(None, description="指定快照版本，省略取最新")):
    """快照里有、本机没装的插件清单（恢复后补装入口；只比对不安装）。"""
    try:
        return await sync_service.missing_plugins(rev)
    except SyncError as e:
        raise _fail(e) from e


@router.post("/install-missing")
async def install_missing(body: PluginPickBody | None = None):
    """从商店补装快照里的插件：L1 直接装，L2/L3 需在 confirm 里逐个确认。"""
    b = body or PluginPickBody()
    try:
        return await sync_service.install_missing(b.ids, b.confirm)
    except SyncError as e:
        raise _fail(e) from e


class AutoBody(BaseModel):
    """自动上传间隔设置（分钟；0 = 关闭，仅接受候选值）。"""

    interval_minutes: int


class PassphraseBody(BaseModel):
    """客户端端到端加密口令设置（传空串表示清除并关闭加密）。"""

    passphrase: str = ""


@router.put("/passphrase")
def put_passphrase(body: PassphraseBody):
    """设置或清除云同步端到端加密口令（只存本机凭据文件，绝不上传或回传口令）。"""
    try:
        res = sync_service.set_sync_passphrase(body.passphrase)
    except SyncError as e:
        raise _fail(e) from e
    msg = "已开启云同步端到端加密" if res["e2ee_enabled"] else "已清除端到端加密口令"
    return ok(res, msg=msg)


@router.get("/auto")
def get_auto():
    """自动上传调度状态（开关/间隔/下次运行/上次跳过原因/是否具备条件）。"""
    return sync_scheduler.status()


@router.put("/auto")
def put_auto(body: AutoBody):
    """设置自动上传间隔（写入后 ≤30s 生效，无需重启后端）。"""
    try:
        interval = sync_service.set_auto_interval(body.interval_minutes)
    except SyncError as e:
        raise _fail(e) from e
    return {**sync_scheduler.status(), "interval_minutes": interval}


@router.post("/auto/run")
async def run_auto():
    """立即执行一次自动上传流程（忽略本地数据指纹比对，用于验证配置是否可用）。"""
    result = await sync_scheduler.run_once(force=True)
    # 调度层把上传失败收敛成 {"ok": False, "error": "..."} 字典；路由层按契约转成失败外壳，
    # 避免「HTTP 200 + ok:false」这种调用方无法判定成败的响应。
    if not result.get("ok"):
        detail = str(result.get("error") or "").strip()[:200] or "自动上传未完成（调度层未给出原因）"
        raise QxcError("SYNC_TRIGGER_FAILED", detail=detail)
    return result


# ---------------------------------------------------------------------------
# 免登录离线备份（.qxcbackup）：导出 / 校验预览 / 原子恢复 / 本地列表
# ---------------------------------------------------------------------------

_BACKUP_KIND_CODES = {
    "secret": "SYNC_BACKUP_HAS_SECRET",
    "too_large": "SYNC_BACKUP_TOO_LARGE",
    "unsafe": "SYNC_BACKUP_UNSAFE",
    "invalid": "SYNC_BACKUP_INVALID",
    "restore_failed": "SYNC_BACKUP_RESTORE_FAILED",
}


def _backup_fail(e: BackupError) -> QxcError:
    """把离线备份异常转成契约错误码。"""
    code = _BACKUP_KIND_CODES.get(getattr(e, "kind", "") or "", "SYNC_BACKUP_INVALID")
    detail = str(e).strip()[:200] or "离线备份操作失败"
    return QxcError(code, detail=detail)


@router.get("/backup/export")
def backup_export():
    """免登录导出 .qxcbackup 压缩流（不含凭据，Response 子类不套外壳）。"""
    try:
        zip_bytes, _ = backup_service.export_backup_bytes()
    except BackupError as e:
        raise _backup_fail(e) from e
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    filename = f"qxc-studio-{stamp}.qxcbackup"
    return Response(
        content=zip_bytes,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/backup/inspect")
async def backup_inspect(file: UploadFile = File(...)):
    """只读校验上传的 .qxcbackup 并返回结构预览（不写入本机）。"""
    raw = await file.read()
    try:
        return backup_service.inspect_backup(raw)
    except BackupError as e:
        raise _backup_fail(e) from e


@router.post("/backup/restore")
async def backup_restore(file: UploadFile = File(...)):
    """从上传的 .qxcbackup 原子恢复本地数据（不覆盖凭据文件）。"""
    raw = await file.read()
    try:
        res = backup_service.restore_backup(raw)
    except BackupError as e:
        raise _backup_fail(e) from e
    return ok(res, msg=f"已完成离线备份恢复（共恢复 {res.get('restored_files', 0)} 个文件）")


@router.get("/backup/local-list")
def backup_local_list(limit: int = Query(30, ge=1, le=100)):
    """列出本机 data/backups 下的滚动 .qxcbackup 文件。"""
    return {"items": backup_service.list_local_backups(limit=limit)}
