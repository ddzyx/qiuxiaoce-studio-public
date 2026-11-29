"""API 数据模型（Pydantic）：请求/响应结构定义。

与领域库表结构对应，仅暴露前端需要的字段；内部字段（如 dsh_session_id）不外泄。
"""
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------

class SessionCreate(BaseModel):
    """创建会话请求。"""

    title: str = Field(default="", max_length=200, description="会话标题，可空（首条消息自动命名）")
    model_main: str | None = Field(default=None, description="主模型标识，空则用服务端默认")
    mode: str | None = Field(
        default=None,
        max_length=16,
        description="会话通路：agent（默认，深度推演）/ direct（直接问答）",
    )


class SessionOut(BaseModel):
    """会话响应。"""

    id: int
    title: str
    model_main: str | None
    status: str
    # 会话通路：agent（dsh 引擎深度推演，默认）/ direct（直连模型快速问答）
    mode: str = "agent"
    use_calibration: bool = False
    pinned: bool = False
    pinned_at: int = 0
    archived: bool = False
    running: bool = False
    run_started_at: int | None = None
    credits_used: int = 0
    cloud_calls: int = 0
    cache_hits: int = 0
    created_at: int
    updated_at: int


class SessionUpdate(BaseModel):
    """会话局部更新请求（重命名 / 置顶 / 归档，均为可选字段）。"""

    title: str | None = Field(default=None, max_length=200, description="新的会话名称（裁剪首尾空白，不能为空白）")
    pinned: bool | None = Field(default=None, description="是否置顶（置顶已归档会话时自动恢复为活跃）")
    archived: bool | None = Field(default=None, description="是否归档（归档时自动取消置顶）")


class SessionMaterialsUpdate(BaseModel):
    """会话绑定材料更新请求（全量覆盖）。"""

    material_ids: list[int] = Field(
        default_factory=list, description="要绑定到会话的材料 ID 列表（全量覆盖）")


class SessionCalibrationUpdate(BaseModel):
    """会话个人复盘校准卡开关请求。"""

    use_calibration: bool = Field(..., description="是否开启个人复盘校准卡注入")


# ---------------------------------------------------------------------------
# 消息
# ---------------------------------------------------------------------------

class MessageCreate(BaseModel):
    """发消息请求。

    template / fixture_id 服务于「预设菜单」这条路：
    - template 是菜单模板 key（prematch / intel / postmatch / plain 或用户自建）；
      会话还没挂数据包而该模板需要数据包时，后端返回 REPORT_PACK_REQUIRED，前端据此弹选比赛；
    - fixture_id 是用户选定比赛后一并带来的带前缀 ID（如 demo:1208366），
      后端先挂包再生成，省掉一次「先挂包再发消息」的往返；
    - material_ids / use_calibration 为可选快捷参数，传入时同步更新会话绑定与校准开关。
    """

    content: str = Field(min_length=1, max_length=20000, description="用户输入文本")
    template: str | None = Field(
        default=None, max_length=64, description="报告模板 key（菜单点击时带）；空表示自由输入")
    fixture_id: str | None = Field(
        default=None, max_length=64, description="要挂载并分析的那场比赛的带前缀 ID（如 demo:1208366）")
    material_ids: list[int] | None = Field(
        default=None, description="本轮绑定的材料 ID 列表（传入时全量覆盖会话绑定）")
    use_calibration: bool | None = Field(
        default=None, description="是否注入个人复盘校准卡（传入时更新会话开关）")
    skill_key: str | None = Field(
        default=None, max_length=64, description="手动指定的 Skill key（可选，优先级高于场景默认绑定）")
    agent_key: str | None = Field(
        default=None, max_length=128, description="手动指定的 Agent 角色 key（可选，如 football-agent-roles/intel-verifier）")


class MessageInject(BaseModel):
    """会话运行中途插入补充指令请求。"""

    content: str = Field(min_length=1, max_length=20000, description="要中途注入的用户补充内容")


class MessageOut(BaseModel):
    """历史消息响应（含事件快照，刷新恢复用）。"""

    id: int
    session_id: int
    role: str
    content: str
    events: list[dict]
    created_at: int
