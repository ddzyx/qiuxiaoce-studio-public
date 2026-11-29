"""系统自检、全局指标、离线指南、调度中心与事件提醒 API。

所属：球小策 Studio 后端（app/routers）。
端点：
- GET  /api/system/checks?depth=quick|deep  运行自检（deep 会探活数据服务）
- GET  /api/system/credentials-check        凭据配置自检（只含键名/类别/来源/问题，不含值）
- GET  /api/system/mode                     当前运行模式（完整模式）
- GET  /api/system/metrics                  顶栏全局核心指标（零假数字）
- GET  /api/system/ai-context               AI 接手上下文（目录/版本/非机密状态/快速排障文档索引）
- GET  /api/system/docs                     离线指南目录树
- GET  /api/system/docs/{slug}              离线指南 Markdown 正文与大纲
- GET  /api/system/scheduler                轻量调度中心任务与最近日志
- PUT  /api/system/scheduler/{job_name}     修改调度任务启停或间隔
- POST /api/system/scheduler/{job_name}/run 立即触发一次调度任务
- GET  /api/system/notices                  未读事件（自动结算新结果 / 云同步失败）
- POST /api/system/notices/{kind}/seen      标记某类提醒已读
"""
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import config
from ..config import REPO_URL
from ..contract import QxcError, QxcRoute, ok
from ..services import (
    docs_drawer_service,
    doctor_service,
    remote_config_service,
    scheduler_service,
    settings_service,
    workspace_files_service,
)
from ..services.docs_drawer_service import DocNotFoundError
from ..services.remote_config_service import RemoteDocNotFound, RemoteSyncError
from ..services.scheduler_service import SchedulerError
from ..services.workspace_files_service import WorkspaceFileError

router = APIRouter(prefix="/api/system", tags=["system"], route_class=QxcRoute)


def _clip(text: object, limit: int = 200) -> str:
    """把原始报错压成一行并截断（error.context 不放大段堆栈）。"""
    return " ".join(str(text).split())[:limit]


@router.get("/checks")
async def checks(depth: str = Query("quick", pattern="^(quick|deep)$")):
    """分层自检：领域库 / 凭据 / 模型网关 / 自动结算 / 云同步（deep 追加数据服务探活）。"""
    result = await doctor_service.checks(depth)
    issues = result.get("issues") or []
    items = result.get("items") or []
    if not issues:
        return ok(result, msg=f"自检全部通过（{len(items)} 项）")
    brief = "；".join(
        f"{i.get('title')}（level={i.get('level')}，action={i.get('action') or '无'}）" for i in issues)
    note = (f"data.issues 是本次 {len(items)} 项检查里 {len(issues)} 项非 ok 的明细：{brief}。"
            "level=error 表示该能力当前不可用（如领域库不可写、凭据文件断开），level=warn 表示可继续用但有隐患；"
            "level=idle 只是「未开启」，不算故障。按每项的 action 跳到对应页面处理后重新调用本接口复查："
            "settings→「系统设置」，data→「数据视图」，review→「复盘归档」。")
    return ok(result, msg=f"自检完成：{len(issues)} 项需要处理（汇总 {result.get('level')}）", ai_note=note)


@router.get("/credentials-check")
def credentials_check():
    """凭据配置自检：每个契约键是否已配置、来自哪类文件，以及错放类别、冲突、权限问题。

    返回不含任何凭据值；排查「改了密钥不生效」「登录后令牌去哪了」先看这里。
    """
    import qxc_credentials

    try:
        report = qxc_credentials.check()
    except (qxc_credentials.CredentialError, OSError) as e:
        # 凭据文件断开/不可读属于本机配置问题，不是程序缺陷：给出可修复的错误码
        raise QxcError("CREDENTIAL_FILE_INVALID", detail=_clip(f"{type(e).__name__}: {e}")) from e
    issues = report.get("issues") or []
    msg = f"凭据配置有 {len(issues)} 项问题" if issues else "凭据配置正常（键名、类别与权限均符合契约）"
    return ok(report, msg=msg)


@router.get("/mode")
def mode():
    """当前运行模式：本地完整读写模式。"""
    data = {
        "mode": "normal",
        "readonly": False,
        "download_url": "",
        "repo_url": REPO_URL,
    }
    return ok(data, msg="完整模式：读写功能可用")


@router.get("/metrics")
def get_metrics():
    """顶栏全局核心指标（命中率/待结算/数据源/点数/当前模型）。"""
    return doctor_service.metrics()


def _read_version() -> str:
    """从仓库根 VERSION 文件读取当前版本号（缺失时返回空串）。"""
    try:
        return (config.STUDIO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _extract_host(base_url: str) -> str:
    """从网关地址提取 host（仅域名与端口，不含路径、查询串及任何认证信息）。"""
    netloc = urlsplit((base_url or "").strip()).netloc
    return netloc.rsplit("@", 1)[-1] if "@" in netloc else netloc


def _detect_platform_brief() -> dict:
    """读取本机非机密系统与架构标识（复用 scripts/launcher_check.py）。"""
    try:
        import importlib.util

        helper_path = config.STUDIO_ROOT / "scripts" / "launcher_check.py"
        if not helper_path.is_file():
            return {}
        spec = importlib.util.spec_from_file_location("qxc_launcher_check", str(helper_path))
        if spec is None or spec.loader is None:
            return {}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        info = mod.detect_environment(config.STUDIO_ROOT)
        return {
            "os_family": info.get("os_family", ""),
            "os_label": info.get("os_label", ""),
            "arch": info.get("arch", ""),
            "is_wsl": bool(info.get("is_wsl")),
            "is_domestic_os": bool(info.get("is_domestic_os")),
            "dsh_binary_supported": bool(info.get("dsh_binary_supported", True)),
            "recommended_req_file": info.get("recommended_req_file", "server/requirements.txt"),
        }
    except Exception:  # noqa: BLE001
        return {}


@router.get("/ai-context")
async def get_ai_context():
    """AI 接手上下文：返回仓库路径、版本、系统架构、脱敏后的非机密运行状态与公共文档索引。"""
    llm_cfg = settings_service.get_llm_config()
    ds_cfg = settings_service.get_datasource()
    checks_res = await doctor_service.checks("quick")
    raw_issues = checks_res.get("issues") or []
    issues = [
        {
            "key": item.get("key") or "",
            "level": item.get("level") or "",
            "title": item.get("title") or "",
            "detail": item.get("detail") or "",
        }
        for item in raw_issues
    ]
    base_url = str(llm_cfg.get("base_url") or "").strip()
    has_key = bool(llm_cfg.get("has_key"))
    policy_meta = ds_cfg.get("runtime_policy") if isinstance(ds_cfg.get("runtime_policy"), dict) else {}
    return {
        "app_name": "球小策 Studio",
        "version": _read_version(),
        "repo_root": str(config.STUDIO_ROOT),
        "data_dir": str(config.DATA_DIR),
        "log_dir": str(Path(config.DATA_DIR) / "logs"),
        "mode": "normal",
        "platform": _detect_platform_brief(),
        "engine_configured": bool(base_url and has_key),
        "engine_model": str(llm_cfg.get("model_main") or ""),
        "llm_base_host": _extract_host(base_url),
        "llm_web_search_enabled": bool(llm_cfg.get("web_search_enabled")),
        "llm_has_extra_body": bool(llm_cfg.get("extra_body")),
        "primary_datasource": str(ds_cfg.get("primary") or ""),
        "datasource_strategy": str(ds_cfg.get("strategy") or "primary_only"),
        "runtime_policy_id": str(policy_meta.get("id") or ""),
        "runtime_policy_title": str(policy_meta.get("title") or ""),
        "issues": issues,
        "ai_docs": {
            "rules": "AGENTS.md",
            "code_map": "ai-docs/AI代码地图--功能到文件索引-20261128.md",
            "deploy": "ai-docs/部署任务书--球小策Studio本地部署-写给编码AI-20261007.md",
            "troubleshoot": "ai-docs/排障任务书--运行症状速查-写给编码AI-20261007.md",
            "api_ref": "ai-docs/参考--接口与错误码速查-写给编码AI-20261027.md",
            "env_ref": "ai-docs/参考--环境变量与凭据说明-写给编码AI-20261027.md",
        },
    }


@router.get("/docs")
def list_docs():
    """离线指南文档目录（读取本地 README / CONTRIBUTING / ai-docs）。"""
    return docs_drawer_service.list_docs()


@router.get("/docs/{slug}")
def get_doc(slug: str):
    """读取单篇离线指南 Markdown 正文与目录大纲。"""
    try:
        return docs_drawer_service.get_doc(slug)
    except DocNotFoundError as e:
        raise QxcError("SYSTEM_DOC_NOT_FOUND", slug=slug) from e


class SchedulerJobUpdate(BaseModel):
    """更新调度任务请求体。"""

    enabled: bool | None = None
    interval_minutes: int | None = None


@router.get("/scheduler")
def get_scheduler(limit: int = Query(20, ge=1, le=200)):
    """获取 4 个调度任务配置/状态与最近执行日志。"""
    return scheduler_service.list_jobs_and_logs(limit=limit)


@router.put("/scheduler/{job_name}")
def update_scheduler_job(job_name: str, body: SchedulerJobUpdate):
    """修改指定调度任务启停或周期。"""
    try:
        job = scheduler_service.update_job(
            job_name, enabled=body.enabled, interval_minutes=body.interval_minutes
        )
    except SchedulerError as e:
        if e.kind == "not_found":
            raise QxcError("SCHEDULER_JOB_NOT_FOUND", job_name=job_name) from e
        raise QxcError("SCHEDULER_INTERVAL_INVALID", detail=_clip(str(e))) from e
    return ok(job, msg=f"已更新调度任务 {job.get('title') or job_name}")


@router.post("/scheduler/{job_name}/run")
async def run_scheduler_job(job_name: str):
    """立即手动运行一次指定调度任务。"""
    try:
        res = await scheduler_service.run_job(job_name, trigger_source="manual")
    except SchedulerError as e:
        raise QxcError("SCHEDULER_JOB_NOT_FOUND", job_name=job_name) from e
    return ok(res, msg=res.get("summary") or f"已执行调度任务 {job_name}")


@router.get("/notices")
def notices():
    """未读事件清单（不联网、不写库）。"""
    result = doctor_service.notices()
    unread = result.get("unread") or 0
    return ok(result, msg=f"有 {unread} 条未读提醒" if unread else "没有未读提醒")


@router.post("/notices/{kind}/seen")
def mark_seen(kind: str):
    """标记某类提醒已读（kind: settle | sync）。"""
    try:
        result = doctor_service.mark_seen(kind)
    except ValueError as e:
        raise QxcError("SYSTEM_NOTICE_KIND_UNKNOWN", kind=kind) from e
    return ok(result, msg=f"已标记 {kind} 类提醒为已读，剩余未读 {result.get('unread') or 0} 条")


class LegalConsentBody(BaseModel):
    """首次合意协议提交请求体。"""

    version: str | None = None


@router.get("/legal-consent")
def get_legal_consent():
    """读取首次使用合意协议（使用协议/隐私声明/MIT 开源许可/使用限制）确认状态。"""
    return settings_service.get_legal_consent()


@router.post("/legal-consent")
def accept_legal_consent(body: LegalConsentBody | None = None):
    """提交并持久化同意协议状态（仅首次确认，后续不再弹窗）。"""
    ver = body.version if body else None
    result = settings_service.accept_legal_consent(ver)
    return ok(result, msg="已确认使用协议、隐私声明与 MIT 开源许可")


@router.get("/privacy-status")
def get_privacy_status():
    """返回基于本机真实配置的透明数据隐私状态与 5 项流向明细。"""
    return settings_service.get_privacy_status()


class RemoteConfigSettingsBody(BaseModel):
    """远端公告与知识库自动同步偏好请求体。"""

    auto_sync_enabled: bool


@router.get("/remote-config")
def get_remote_config():
    """获取当前已验签缓存的远端公告、云端维护开关与热更新知识库状态。"""
    return remote_config_service.get_status()


@router.post("/remote-config/sync")
async def sync_remote_config_now():
    """立即从远端拉取并 Ed25519 验签公告、云端维护开关与 AI 管家知识库。"""
    res = await remote_config_service.sync_remote_config(force_kb=True)
    if res.get("offline"):
        return ok(res, msg=f"远端配置暂不可达（保留本地缓存）：{res.get('error') or '离线'}")
    kb_ver = (res.get("remote_kb") or {}).get("kb_version", 0)
    return ok(res, msg=f"已同步远端公告与知识库（revision={res.get('revision', 0)}, kb=v{kb_ver}）")


@router.put("/remote-config/settings")
def update_remote_config_settings(body: RemoteConfigSettingsBody):
    """开启或关闭后台自动拉取远端签名公告与热更新知识库。"""
    res = remote_config_service.set_auto_sync_enabled(body.auto_sync_enabled)
    state_txt = "已开启" if body.auto_sync_enabled else "已关闭（纯离线）"
    return ok(res, msg=f"远端公告与知识库自动拉取{state_txt}")


@router.get("/remote-docs")
async def list_remote_docs(refresh: bool = Query(False)):
    """获取远端官网发布的教程与文章目录树（含置顶推荐；离线时返回 offline=true 不报错）。"""
    return await remote_config_service.fetch_remote_help_docs(force=refresh)


@router.get("/remote-docs/{slug}")
async def get_remote_doc(slug: str):
    """按 slug 拉取单篇远端官方文章正文。"""
    try:
        return await remote_config_service.fetch_remote_help_doc_detail(slug)
    except RemoteDocNotFound as e:
        raise QxcError("SYSTEM_REMOTE_DOC_NOT_FOUND", slug=slug) from e
    except RemoteSyncError as e:
        raise QxcError("UPSTREAM_UNAVAILABLE", service="球小策帮助中心", detail=_clip(str(e))) from e


def _raise_workspace_file_error(exc: WorkspaceFileError) -> None:
    """将工作区文件服务业务异常统一映射到契约错误码。"""
    if exc.kind == "forbidden":
        raise QxcError("WORKSPACE_FILE_FORBIDDEN", path=exc.path or str(exc)) from exc
    if exc.kind == "not_found":
        raise QxcError("WORKSPACE_FILE_NOT_FOUND", path=exc.path or str(exc)) from exc
    raise QxcError("WORKSPACE_FILE_INVALID_PATH", detail=_clip(str(exc))) from exc


@router.get("/workspace-files")
def list_workspace_files(
    category: str = Query("", max_length=40),
    q: str = Query("", max_length=120),
    limit: int = Query(200, ge=1, le=500),
):
    """枚举推演工作区（data/workspace）可浏览的文件清单，按修改时间倒序返回。"""
    return workspace_files_service.list_workspace_files(category=category, q=q, limit=limit)


@router.get("/workspace-files/content")
def get_workspace_file_content(
    path: str = Query(..., min_length=1, max_length=500),
    scope: str = Query("workspace", pattern="^(workspace|repo)$"),
):
    """读取工作区或项目文件的预览元数据、Markdown 大纲与安全文本正文。"""
    try:
        return workspace_files_service.read_workspace_file(path, scope=scope)
    except WorkspaceFileError as e:
        _raise_workspace_file_error(e)


@router.get("/workspace-files/download")
def download_workspace_file(
    path: str = Query(..., min_length=1, max_length=500),
    scope: str = Query("workspace", pattern="^(workspace|repo)$"),
    inline: bool = Query(False),
):
    """安全下载工作区或项目文件（FileResponse 流；仅光栅图片允许 inline）。"""
    try:
        fp, filename, media_type, use_inline = workspace_files_service.resolve_download_file(
            path, scope=scope, inline=inline
        )
    except WorkspaceFileError as e:
        _raise_workspace_file_error(e)
    disp = "inline" if use_inline else "attachment"
    quoted = quote(filename)
    return FileResponse(
        fp,
        media_type=media_type,
        headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{quoted}"},
    )
