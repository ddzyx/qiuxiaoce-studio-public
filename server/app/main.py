"""球小策 AI 工作台业务后端 FastAPI 入口。

职责（F0 骨架阶段）：应用装配、CORS、领域库初始化、健康检查。
F1 起陆续挂载会话/事件流/成果/判断/账本/隐私/材料等路由。
"""
import logging
from urllib.parse import urlsplit
from contextlib import asynccontextmanager
import sys
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

# 配置兜底加载（启动器已加载过则幂等；防绕开启动器直接 uvicorn 启动丢配置）。
# 源码布局下仓库根进 sys.path 才能导入唯一凭据入口；冻结布局里该模块已随包打入。
if not getattr(sys, "frozen", False):
    _REPO_ROOT = str(Path(__file__).resolve().parents[2])
    if _REPO_ROOT not in sys.path:
        sys.path.insert(0, _REPO_ROOT)
import qxc_credentials  # noqa: E402

qxc_credentials.load_into_environ()

from .contract import QxcError, QxcRoute, handlers as contract_handlers
from .contract.handlers import error_response
from .config import DOMAIN_DB_PATH, PORT, STUDIO_ROOT, WEB_DIST_DIR
from .db import init_db
from .engine.dsh_runner import DshEngineAdapter
from .engine.ops_dsh_runner import OpsDshAdapter
from .engine.dev_dsh_runner import DevDshAdapter
from .plugins import backend_host
from .routers import auth, creator, data, dev, local_import, materials, ops, plugin_host, plugins, report, review, sessions, settings, sync, system, update, workshop
from .services import remote_config_service, scheduler_service, settings_service, sync_scheduler, update_service
from .services.builtin_prompts import seed_builtin_prompts
from .services.material_service import rebuild_material_index

logger = logging.getLogger("qxc.startup")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动时初始化领域库、标准足球库与引擎适配器；关闭时释放引擎子进程。"""
    init_db()
    try:
        import qxc_football_store

        qxc_football_store.init_football_db()
    except Exception:  # noqa: BLE001
        logger.exception("标准足球库初始化失败（不阻塞启动）")
    # 用户自建资产落数据根：旧布局（engine-assets 内带 .qxc-user 的目录）启动即一次性迁移
    from .services import workshop_service

    workshop_service.ensure_user_assets_ready()
    # 云同步恢复残留自愈：上次恢复中途崩溃时续完文件替换或整批回滚（幂等）
    from .services import sync_service as _sync_service

    _sync_service.recover_on_startup()
    # 内置/官方插件登记（幂等）：随发行版分发的数据源插件要有登记项，
    # 「插件」页与「设置 · 数据源」才能列出它们并显示启停状态。
    try:
        from .plugins import builtin as builtin_plugins

        registered = builtin_plugins.sync_builtins()
        if registered["registered"] or registered["updated"]:
            logger.info("内置插件登记完成：新增 %s，更新 %s",
                        registered["registered"], registered["updated"])
    except Exception:  # noqa: BLE001  登记失败不阻塞启动（门面仍能按 engine-assets 目录取数）
        logger.exception("内置插件登记失败（不阻塞启动）")
    # 内置快捷指令种子（幂等，只补不删；内置资产方案 4.4 节）
    seeded = seed_builtin_prompts()
    if seeded:
        logger.info("内置快捷指令种子完成：新增 %d 条", seeded)
    # 旧状态可能已有确认材料但无索引（confirm 曾漏调重建）：启动兜底一次，无副作用。
    try:
        if rebuild_material_index():
            logger.info("材料索引兜底重建完成")
    except Exception:  # noqa: BLE001
        logger.exception("材料索引兜底重建失败（不阻塞启动）")
    # 引擎实例按会话惰性拉起；options_provider 每次建实例时读取工作台「默认模型」，
    # 使用户在设置面板保存的 default_model 真正作用于引擎（未设置则回退环境变量默认）。
    app.state.engine = DshEngineAdapter(
        options_provider=lambda: {"model": settings_service.effective_model()},
    )
    # 内置 AI 管家独立适配器（与足球推演引擎隔离，失败不阻塞主工作台启动）
    try:
        app.state.ops_engine = OpsDshAdapter(
            options_provider=lambda: {"model": settings_service.effective_model()},
        )
    except Exception:  # noqa: BLE001
        logger.exception("AI 管家适配器初始化失败（降级为仅应急救援页可用）")
        app.state.ops_engine = None
    # 二次开发工作台独立适配器（cwd=STUDIO_ROOT，不挂 mcp-football）
    try:
        app.state.dev_engine = DevDshAdapter(
            options_provider=lambda: {"model": settings_service.effective_model()},
        )
    except Exception:  # noqa: BLE001
        logger.exception("二开工作台适配器初始化失败（不影响主工作台使用）")
        app.state.dev_engine = None
    # 轻量定时调度中心（默认开自动结算 + 0 Token 多维回测；可选滚动备份与错单 LLM 提炼）
    scheduler_service.start()
    # 云同步定时自动上传（默认关闭；用户显式设定间隔后才启用）
    sync_scheduler.start()
    # 版本检查（启动 30 秒后一次，之后每 12 小时；全部清单源失败只标离线，不影响本地功能）
    update_service.start()
    # 远端签名公告与 AI 管家知识库热更新检查（启动 35 秒后首检，之后每 12 小时；可关闭且离线零影响）
    remote_config_service.start()
    # L3 插件后端：只加载已启用插件的 register() 端点；导入/注册失败隔离在该插件内，
    # 记插件日志并在插件列表里标 backend_status=failed，绝不阻塞 Studio 启动。
    backend_host.load_all()
    yield
    await remote_config_service.stop()
    await update_service.stop()
    await sync_scheduler.stop()
    await scheduler_service.stop()
    if getattr(app.state, "dev_engine", None) is not None:
        await app.state.dev_engine.close()
    if getattr(app.state, "ops_engine", None) is not None:
        await app.state.ops_engine.close()
    if app.state.engine is not None:
        await app.state.engine.close()


app = FastAPI(
    title="球小策 AI 工作台",
    version=update_service.current_version(),
    lifespan=lifespan,
)

def _build_allowed_origins(web_dist_dir: Path, port: int) -> list[str]:
    """按运行模式组装允许的 Origin 白名单。

    - 始终放行本机单端口同源（8620 以及自定义 QXC_PORT 端口）；
    - 仅在开发期（web/dist/index.html 不存在，未启用单端口静态托管）放行 Vite 5173；
      生产单端口静态托管模式下不再放行 5173，缩小跨域攻击面。
    """
    origins: list[str] = []
    if not (web_dist_dir / "index.html").is_file():
        origins += ["http://localhost:5173", "http://127.0.0.1:5173"]
    origins += ["http://localhost:8620", "http://127.0.0.1:8620"]
    if port != 8620:
        origins += [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
    return origins


# 同时作为 CORS 与写操作来源校验的白名单（见下方 guard_local_origin）——两处必须一致，
# 否则要么前端被 CORS 拒、要么来源校验形同虚设。
ALLOWED_ORIGINS = _build_allowed_origins(WEB_DIST_DIR, PORT)
# Host 白名单：本服务只监听回环，但 Host 头由请求方提供。校验 Host 堵住 DNS 重绑定路径。
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _host_allowed(host_header: str) -> bool:
    """严格解析 authority，拒绝缺失或歧义 Host；不信任转发头。"""
    if not host_header or any(c.isspace() for c in host_header):
        return False
    try:
        parsed = urlsplit(f"//{host_header}")
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or parsed.path or parsed.query or parsed.fragment or "\\" in host_header
                or host_header.endswith(":") or (parsed.port is not None and not 1 <= parsed.port <= 65535)):
            return False
        return parsed.hostname.lower() in ALLOWED_HOSTS
    except ValueError:
        return False


def _extract_http_origin(raw_url: str) -> str | None:
    """从 HTTP(S) URL（如 Referer）安全提取规范 Origin 字符串；格式异常或含凭据段时返回 None。"""
    text = (raw_url or "").strip()
    if not text or any(c.isspace() for c in text):
        return None
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    host_fmt = f"[{host}]" if ":" in host else host
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host_fmt}"
    return f"{scheme}://{host_fmt}:{port}"


async def guard_local_origin(request, call_next):
    """Host 对所有响应生效；拦截跨站 /api/* 与 /plugins/* 请求，并对写请求校验 Origin 与 Referer。"""
    if not _host_allowed(request.headers.get("host", "")):
        return error_response(QxcError("HOST_FORBIDDEN"))
    path = request.url.path
    fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    is_protected_scope = (
        path == "/api"
        or path.startswith("/api/")
        or path == "/plugins"
        or path.startswith("/plugins/")
    )
    if is_protected_scope and path not in ("/api/health", "/api/auth/callback"):
        if fetch_site == "cross-site":
            return error_response(QxcError("ORIGIN_FORBIDDEN"))
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if fetch_site and fetch_site not in ("same-origin", "none"):
            return error_response(QxcError("ORIGIN_FORBIDDEN"))
        origin = (request.headers.get("origin") or "").strip()
        if origin:
            if origin not in ALLOWED_ORIGINS:
                return error_response(QxcError("ORIGIN_FORBIDDEN"))
        else:
            referer = (request.headers.get("referer") or "").strip()
            if referer:
                ref_origin = _extract_http_origin(referer)
                if not ref_origin or ref_origin not in ALLOWED_ORIGINS:
                    return error_response(QxcError("ORIGIN_FORBIDDEN"))
            else:
                content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                if content_type in ("text/plain", "application/x-www-form-urlencoded"):
                    return error_response(QxcError("ORIGIN_FORBIDDEN"))
    return await call_next(request)


# Starlette 最后注册的中间件最先执行，健康简版也必须经过来源与 Host 校验。
app.middleware("http")(guard_local_origin)
# 契约：异常处理器 + request_id 中间件（最后注册 = 最外层，门禁响应也带 request_id）
contract_handlers.install(app)
_main_router = APIRouter(route_class=QxcRoute)

app.include_router(sessions.router)
# 报告直出：模板资产 / 会话数据包 / 会话模式（路径挂在 /api/report 与 /api/sessions/{id}/... 下）
app.include_router(report.router)
app.include_router(data.router)
app.include_router(local_import.router)
app.include_router(materials.router)
app.include_router(review.router)
app.include_router(settings.router)
app.include_router(workshop.router)
app.include_router(auth.router)
app.include_router(creator.router)
# 插件运行时入口必须在插件管理路由之前注册：catch-all 的 /api/plugins/{id}/x/<path>
# 与 /api/plugins/{id} 的形状不同不会互相遮蔽，但先注册能保证未来新增管理端点不会被吃掉
app.include_router(plugin_host.router)
app.include_router(plugins.router)
app.include_router(sync.router)
app.include_router(system.router)
app.include_router(update.router)
app.include_router(ops.router)
app.include_router(dev.router)


@_main_router.get("/api/health")
async def health() -> dict:
    """健康检查（分层）：进程存活即 200，各依赖项单独标注状态。

    此前恒返回 ok=True，只能证明进程活着、无法暴露领域库不可写/引擎凭据缺失。
    现区分 checks：db（领域库可读写）、engine_config（LLM 凭据已配置）。
    ok 仍表示服务进程可用；依赖项失败由 checks 明细呈现，不误判进程为不可用。
    """
    checks: dict = {}

    # 领域库：建连接并跑一次轻读
    try:
        from .db import db

        with db() as conn:
            conn.execute("SELECT 1 FROM wb_settings LIMIT 1")
        checks["db"] = {"ok": True, "path": str(DOMAIN_DB_PATH)}
    except Exception as e:  # noqa: BLE001
        checks["db"] = {"ok": False, "path": str(DOMAIN_DB_PATH), "error": str(e)}

    # 引擎配置：LLM 凭据是否就位（缺凭据则引擎无法运行，但服务进程本身可用）
    try:
        from .engine.dsh_runner import _load_llm_config

        _, _, model = _load_llm_config(settings_service.effective_model())
        checks["engine_config"] = {"ok": True, "model": model}
    except Exception as e:  # noqa: BLE001
        checks["engine_config"] = {"ok": False, "error": str(e)}

    return {
        "ok": True,
        "service": "qiuxiaoce-studio-server",
        "version": app.version,
        "domain_db": str(DOMAIN_DB_PATH),
        "checks": checks,
    }


app.include_router(_main_router)


# ---------------------------------------------------------------------------
# 单端口静态托管（存在 web/dist 才生效；必须挂在全部 /api 路由之后，
# Starlette 按注册顺序匹配，catch-all 不得遮蔽任何 API 路由）
# ---------------------------------------------------------------------------
from fastapi.staticfiles import StaticFiles  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

# 插件前端产物：/plugins/<id>/ui/<path>（必须在下方 SPA 兜底路由之前注册，否则被 index.html 吃掉）
backend_host.register_ui_static(app)

# 公开文档配图只读静态目录：供前端离线指南抽屉安全渲染 README.md 等文档内的配图
_doc_images_dir = STUDIO_ROOT / "ai-docs" / "images"
if _doc_images_dir.is_dir():
    app.mount("/doc-assets/images", StaticFiles(directory=_doc_images_dir), name="doc-assets-images")


def _mount_web_dist() -> None:
    """页面与 API 同端口（桌面壳/局域网/服务器部署的共同前置，原 R1-1）。

    - /assets：Vite 指纹产物，StaticFiles 直接服务；
    - 其余非 /api 的 GET：先精确命中 dist 内文件（logo/favicon 等），
      未命中回退 index.html（前端 History 路由）；
    - 文件命中前强制 resolve 后必须仍在 dist 内（防 .. 路径穿越读任意文件）；
    - /api 前缀不走 SPA fallback（未知的 API 路径返回 404 JSON 而非页面）。
    """
    if not (WEB_DIST_DIR / "index.html").is_file():
        logger.info("未发现 web/dist 构建产物，跳过静态托管（开发期走 Vite 5173）")
        return
    assets = WEB_DIST_DIR / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")
    dist_root = WEB_DIST_DIR.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise QxcError("API_NOT_FOUND")
        if full_path:
            candidate = (WEB_DIST_DIR / full_path).resolve()
            try:
                candidate.relative_to(dist_root)
            except ValueError:
                raise QxcError("NOT_FOUND", resource="文件")
            if candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(dist_root / "index.html")


_mount_web_dist()
