"""版本检查与断联自愈 API（方案第八章）：状态查询、立即检查、清单源增删排序。

所属：球小策 Studio 后端（app/routers）。
职责：把 update_service 的清单采纳结果与状态缓存暴露为统一外壳接口。
端点：
- GET  /api/update/status    当前版本、最新版、是否需升级、公告、来源与离线状态
- POST /api/update/check     立即检查一次（多源、验签、取 issued_at 最新）
- GET  /api/update/sources   生效的清单源与内置默认值
- PUT  /api/update/sources   保存清单源（https、最多 6 个、按提交顺序尝试）

离线不是错误：全部清单源不可达时 check 仍返回 200，只是 data.offline=true。
只有清单源入参不合法才走注册表错误码（UPDATE_SOURCE_*/UPDATE_SOURCES_*）。
"""
from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..contract import QxcError, QxcRoute, ok
from ..services import update_service

router = APIRouter(prefix="/api/update", tags=["update"], route_class=QxcRoute)


class SourcesIn(BaseModel):
    """清单源提交体：按数组顺序即尝试顺序。"""

    urls: list[str] = Field(default_factory=list, description="https 清单源地址数组，最多 6 个")


def _clip(text: object, limit: int = 160) -> str:
    """把服务层报错压成一行并截断（不进 error.context 的全文）。"""
    return " ".join(str(text).split())[:limit]


@router.get("/status")
async def get_status():
    """版本与更新状态：当前版本 / 最新版 / must_update / 公告 / 来源 / 离线标记。"""
    data = update_service.status()
    if data["offline"]:
        msg = "尚未成功检查更新（离线）：沿用上一次已知结果" if data.get("latest") else "尚未成功检查更新（离线）"
    elif data.get("latest") is None:
        msg = "还没有可用的发布清单（尚未检查或清单未下发 latest）"
    elif data.get("must_update"):
        msg = f"当前版本 {data['current_version']} 低于最低支持版本 {data['min_supported']}，需要升级"
    elif data.get("has_update"):
        msg = f"发现新版本 {data['latest']}（当前 {data['current_version']}）"
    else:
        msg = f"当前已是最新版本 {data['current_version']}"
    return ok(data, msg=msg)


@router.post("/check")
async def check_now():
    """立即检查一次更新（逐个请求清单源 + 验签，采纳 issued_at 最新的一份）。"""
    data = await update_service.check()
    if data["offline"]:
        return ok(
            data,
            msg="所有清单源均不可达：已标记离线，本地功能不受影响",
            ai_note=(
                "本轮检查没有任何清单源给出可用结果，data.offline=true、data.errors 里是每个源的原因"
                "（网络不可达 / HTTP 非 200 / 验签未通过 / 结构不合法）。这是断网与墙外不可达的正常降级，"
                "本地研究、演示数据源、已装插件完全不受影响。若 data.latest 仍非空，那是上一次成功采纳的清单，"
                "不要把它当成刚拉到的结果。下一步：确认网络后再次 POST /api/update/check；"
                "长期不可达就检查 PUT /api/update/sources 里的源是否还有效（官方站 + 公开仓 raw 链接），"
                "不要通过关闭验签或改本地状态文件来'修复'。"
            ),
        )
    if data.get("must_update"):
        msg = f"检查完成：当前 {data['current_version']} 低于最低支持版本，需要升级到 {data['latest']}"
    elif data.get("has_update"):
        msg = f"检查完成：发现新版本 {data['latest']}（当前 {data['current_version']}）"
    else:
        msg = f"检查完成：当前已是最新版本 {data['current_version']}"
    return ok(data, msg=msg)


@router.get("/sources")
async def get_sources():
    """当前生效的清单源、界面保存值与内置默认值。"""
    data = {
        "sources": update_service.sources(),
        "stored": update_service.stored_sources(),
        "defaults": list(update_service.DEFAULT_SOURCES),
        "env_override": bool(update_service.env_sources()),
        "max": update_service.MAX_SOURCES,
    }
    return ok(data, msg=f"当前生效 {len(data['sources'])} 个清单源")


@router.put("/sources")
async def put_sources(payload: SourcesIn):
    """保存清单源（https、最多 6 个、按提交顺序尝试；立即作用于下一次检查）。"""
    urls = [str(u or "").strip() for u in payload.urls]
    if not urls:
        raise QxcError("UPDATE_SOURCES_EMPTY")
    if len(urls) > update_service.MAX_SOURCES:
        raise QxcError(
            "UPDATE_SOURCES_TOO_MANY",
            limit=update_service.MAX_SOURCES,
            count=len(urls),
        )
    try:
        result = update_service.set_sources(urls)
    except update_service.SourceInvalid as e:
        raise QxcError("UPDATE_SOURCE_INVALID", detail=_clip(e)) from e
    if result["env_override"]:
        return ok(
            result,
            msg=f"已保存 {len(result['sources'])} 个清单源，但当前被环境变量覆盖",
            ai_note=(
                "已写入设置，但部署环境里设置了 QXC_UPDATE_URLS，实际检查用的是环境变量里的源"
                "（data.effective 是真正生效的列表）。要按界面设置走，需去掉该环境变量后重启后端；"
                "这不是保存失败，也不要反复重复保存。"
            ),
        )
    return ok(result, msg=f"已保存 {len(result['sources'])} 个清单源")
