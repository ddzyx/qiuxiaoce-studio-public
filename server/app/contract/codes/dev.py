"""dev（二次开发工作台）模块错误码（登记规则见 contract/errors.py 文件头）。"""
from ..spec import e

CODES = {
    "DEV_ENGINE_UNAVAILABLE": e(
        503, "二开助手引擎暂不可用：{detail}",
        "二次开发工作台底层 dsh 适配器尚未就绪，或模型网关地址与密钥尚未配置。",
        "先在「系统设置 → 模型网关」配置密钥与默认模型，再检查 GET /api/dev/status；若主程序异常，可访问应急救援台 http://127.0.0.1:8629。",
        True),
    "DEV_SESSION_NOT_FOUND": e(
        404, "二开会话不存在：{session_id}",
        "按 session_id 查找的二开独立会话文件在 DATA_DIR/dev-sessions 下不存在或已被删除。",
        "先调用 GET /api/dev/sessions 获取现有会话列表，或调用 POST /api/dev/sessions 新建一条二开会话。"),
    "DEV_SESSION_BUSY": e(
        409, "该二开会话正在运行中：{session_id}",
        "同一条二开会话同一时间只允许执行一轮请求，当前上一轮尚未结束。",
        "等待本轮执行完成，或调用 POST /api/dev/sessions/{session_id}/inject 中途插话，或调用 POST /api/dev/sessions/{session_id}/stop 中止后重发。",
        True),
    "DEV_NO_ACTIVE_RUN": e(
        409, "当前二开会话没有进行中的运行：{session_id}",
        "断线重连 GET /api/dev/sessions/{session_id}/stream 时该会话未在执行中（可能已结束或服务已重启）。",
        "改调 GET /api/dev/sessions/{session_id} 读取已落盘的完整历史消息，若需中途插话请仅在会话 running=true 时调用。"),
    "DEV_PRESET_NOT_FOUND": e(
        404, "二开预设不存在：{preset_id}",
        "按 preset_id 查找的用户自定义角色预设或规则模板在 dev-presets.json 中不存在。",
        "调用 GET /api/dev/presets 获取所有内置与用户预设列表后再读取或更新。"),
    "DEV_PRESET_READONLY": e(
        400, "{detail}",
        "内置官方角色预设与规则包为只读资产，不支持直接修改或删除。",
        "请在前端点击「复制为我的预设」或调用 POST /api/dev/presets 创建新的自定义预设后再编辑。"),
    "DEV_PRESET_INVALID": e(
        400, "{detail}",
        "提交的预设字段不符合要求（如名称为空、类型不是 role/rule、或规则正文为空）。",
        "核对 name、kind（role 或 rule）、default_mode（plan_first 或 auto_edit）与 prompt_text 后重新提交。"),
    "DEV_SNAPSHOT_NOT_FOUND": e(
        404, "恢复快照不存在：{snapshot_id}",
        "指定的快照 ID 在 DATA_DIR/ops-backups 下找不到对应的 manifest.json。",
        "调用 GET /api/dev/recovery/snapshots 获取真实可用的快照与基线列表后再执行恢复。"),
}
