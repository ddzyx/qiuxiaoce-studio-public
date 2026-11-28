"""工坊 API：Skill / Agent 角色资产管理、个人 Prompt CRUD。

Skill 与自定义 Agent 写入引擎真实扫描目录（engine-assets/skills），
内置资产只读；用户自建资产带标记且目录内含 gitignore，不会进开源仓。
全部端点走统一外壳（QxcRoute）：端点只返回业务数据，失败一律 raise QxcError；
服务层 WorkshopError 的 kind 在路由层映射成稳定错误码，不再一律 400。
"""
from fastapi import APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..contract import QxcError, QxcRoute, ok
from ..services import workshop_service
from ..services.store_service import StoreError
from ..services.workshop_service import WorkshopError
from .plugins import store_failure as _store_fail

router = APIRouter(prefix="/api/workshop", tags=["workshop"], route_class=QxcRoute)

# 服务层 WorkshopError.kind → 契约错误码。kind 缺失时按「内容不合规」兜底：
# 宁可 400 带原因，也不能把可修的校验问题谎报成 500。
_KIND_CODES = {
    "name": "WORKSHOP_NAME_INVALID",        # 命名不合规（必须 kebab，且等于目录名）
    "field": "WORKSHOP_FIELD_INVALID",      # 内容字段不合规（空值/换行/超长/正文为空）
    "missing": "WORKSHOP_ASSET_NOT_FOUND",  # 目标不存在
    "exists": "WORKSHOP_ASSET_EXISTS",      # 同名资产已存在
    "builtin": "WORKSHOP_BUILTIN_READONLY", # 内置资产只读
    "reserved": "WORKSHOP_RESERVED_ASSET",  # 工作台保留目录（user-agents）
    "rejected": "WORKSHOP_PACKAGE_REJECTED",# 本地打包前合规自检驳回（敏感词/疑似凭据）
}


def _fail(e: WorkshopError) -> QxcError:
    """把工坊服务层异常转成契约错误码。

    Args:
        e: 服务层抛出的 WorkshopError（带 kind）。
    Returns:
        对应错误码的 QxcError；msg 用服务层的中文原因（截断 200 字），上下文只放原因文本。
    """
    code = _KIND_CODES.get(getattr(e, "kind", "") or "", "WORKSHOP_FIELD_INVALID")
    detail = str(e).strip()[:200] or "工坊操作被拒绝（服务层未给出原因）"
    return QxcError(code, detail=detail)


@router.get("/skills")
def list_skills():
    """已装 Skill 列表（含 user/editable 标记：只有自建的才可改写）。"""
    return workshop_service.list_skills()


@router.get("/agents")
def list_agents():
    """Agent 角色清单（内置编排者 + 各 Skill 角色档案 + 自定义角色）。"""
    return workshop_service.list_agents()


@router.get("/rules")
def list_rules():
    """内置全局规则清单（只读展示；引擎启动时拼进 system prompt）。"""
    return workshop_service.list_rules()


class SkillBody(BaseModel):
    """Skill 新建/编辑请求（正文由结构化字段拼装，保证 frontmatter 合法）。"""

    key: str = Field("", description="新建时必填：目录名/引擎侧 skill 名（小写字母数字连字符）")
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(..., min_length=1, max_length=500)
    when_to_use: str = Field("", max_length=500)
    body: str = Field(..., min_length=1)


@router.get("/skills/{key}")
def get_skill(key: str):
    """Skill 详情（含正文，编辑器回填用）。"""
    try:
        return workshop_service.get_skill(key)
    except WorkshopError as e:
        raise _fail(e) from e


@router.post("/skills", status_code=201)
def create_skill(body: SkillBody):
    """新建自定义 Skill（写入 engine-assets/skills/<key>/SKILL.md，新建推演即加载）。"""
    try:
        return workshop_service.create_skill(body.key, body.name, body.description, body.when_to_use, body.body)
    except WorkshopError as e:
        raise _fail(e) from e


@router.put("/skills/{key}")
def update_skill(key: str, body: SkillBody):
    """编辑自定义 Skill（内置 Skill 返回 WORKSHOP_BUILTIN_READONLY）。"""
    try:
        return workshop_service.update_skill(key, body.name, body.description, body.when_to_use, body.body)
    except WorkshopError as e:
        raise _fail(e) from e


@router.delete("/skills/{key}", status_code=204)
def delete_skill(key: str):
    """删除自定义 Skill（内置 Skill 返回 WORKSHOP_BUILTIN_READONLY）。"""
    try:
        workshop_service.delete_skill(key)
    except WorkshopError as e:
        raise _fail(e) from e
    return ok(None, msg="已删除该自定义 Skill（目录与标记一并移除）")


class AgentBody(BaseModel):
    """自定义 Agent 角色新建/编辑请求。"""

    key: str = Field("", description="新建时必填：角色标识（小写字母数字连字符）")
    name: str = Field(..., min_length=1, max_length=60)
    body: str = Field(..., min_length=1)


@router.get("/agents/{key}")
def get_agent(key: str):
    """自定义 Agent 详情（含角色正文）。"""
    try:
        return workshop_service.get_agent(key)
    except WorkshopError as e:
        raise _fail(e) from e


@router.post("/agents", status_code=201)
def create_agent(body: AgentBody):
    """新建自定义 Agent 角色档案（写入 user-agents Skill 的 roles/ 并刷新索引）。"""
    try:
        return workshop_service.create_agent(body.key, body.name, body.body)
    except WorkshopError as e:
        raise _fail(e) from e


@router.put("/agents/{key}")
def update_agent(key: str, body: AgentBody):
    """编辑自定义 Agent 角色档案。"""
    try:
        return workshop_service.update_agent(key, body.name, body.body)
    except WorkshopError as e:
        raise _fail(e) from e


@router.delete("/agents/{key}", status_code=204)
def delete_agent(key: str):
    """删除自定义 Agent 角色档案。"""
    try:
        workshop_service.delete_agent(key)
    except WorkshopError as e:
        raise _fail(e) from e
    return ok(None, msg="已删除该自定义角色，宿主索引与工作区镜像已同步")


class PromptBody(BaseModel):
    """Prompt 新建/更新。"""

    name: str = Field(..., min_length=1, max_length=100)
    content: str = ""


@router.get("/prompts")
def list_prompts():
    """个人 Prompt 列表。"""
    return workshop_service.list_prompts()


@router.post("/prompts", status_code=201)
def create_prompt(body: PromptBody):
    """新建 Prompt。"""
    return workshop_service.create_prompt(body.name, body.content)


@router.put("/prompts/{pid}")
def update_prompt(pid: int, body: PromptBody):
    """更新 Prompt（内置快捷指令只读）。"""
    try:
        result = workshop_service.update_prompt(pid, body.name, body.content)
    except WorkshopError as e:
        raise _fail(e) from e
    if result is None:
        raise QxcError("WORKSHOP_ASSET_NOT_FOUND", detail=f"Prompt（id {pid}）不存在")
    return result


@router.delete("/prompts/{pid}", status_code=204)
def delete_prompt(pid: int):
    """删除 Prompt（内置快捷指令只读）。"""
    try:
        removed = workshop_service.delete_prompt(pid)
    except WorkshopError as e:
        raise _fail(e) from e
    if not removed:
        raise QxcError("WORKSHOP_ASSET_NOT_FOUND", detail=f"Prompt（id {pid}）不存在")
    return ok(None, msg="已删除该 Prompt")


class PackPluginBody(BaseModel):
    """工坊资产打包为插件包请求体。"""

    id: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=64)
    version: str = Field("0.1.0", min_length=1, max_length=32)
    description: str = Field(..., min_length=1, max_length=300)
    author_name: str = Field("", max_length=64)
    license_spdx: str = Field("MIT", max_length=32)
    skills: list[str] = Field(default_factory=list)
    agents: list[str] = Field(default_factory=list)
    rules: list[str] = Field(default_factory=list)
    prompts: list[int | str] = Field(default_factory=list)
    report_prompts: list[str] = Field(default_factory=list)


class SubmitPluginBody(PackPluginBody):
    """工坊资产打包并投稿到云商店请求体。"""

    category: str = Field("other", max_length=32)
    summary: str = Field("", max_length=300)


@router.post("/pack-plugin")
def pack_plugin(body: PackPluginBody):
    """把选定本地自建资产打包为合规 L1 插件 zip，落盘至 exports/workshop 并返回下载链接。"""
    try:
        return workshop_service.pack_plugin(
            plugin_id=body.id,
            name=body.name,
            version=body.version,
            description=body.description,
            author_name=body.author_name,
            license_spdx=body.license_spdx,
            skills=body.skills,
            agents=body.agents,
            rules=body.rules,
            prompts=body.prompts,
            report_prompts=body.report_prompts,
        )
    except WorkshopError as e:
        raise _fail(e) from e
    except StoreError as e:
        raise _store_fail(e) from e


@router.get("/pack-plugin/download/{filename}")
def download_packed_plugin(filename: str):
    """下载本地已打包的插件 zip 文件（原始二进制流，不套 JSON 外壳）。"""
    try:
        path = workshop_service.packed_plugin_file(filename)
    except WorkshopError as e:
        raise _fail(e) from e
    return FileResponse(path, media_type="application/zip", filename=path.name)


@router.post("/submit-plugin")
async def submit_plugin(body: SubmitPluginBody):
    """把选定本地自建资产打包、合规自检并提交到 Studio 云商店审核。"""
    try:
        return await workshop_service.submit_plugin(
            plugin_id=body.id,
            name=body.name,
            version=body.version,
            description=body.description,
            author_name=body.author_name,
            license_spdx=body.license_spdx,
            category=body.category,
            summary=body.summary,
            skills=body.skills,
            agents=body.agents,
            rules=body.rules,
            prompts=body.prompts,
            report_prompts=body.report_prompts,
        )
    except WorkshopError as e:
        raise _fail(e) from e
    except StoreError as e:
        raise _store_fail(e) from e
