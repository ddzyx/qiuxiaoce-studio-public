"""ops（内置 AI 管家）模块错误码（登记规则见 contract/errors.py 文件头）。"""
from ..spec import e

CODES = {
    "OPS_ENGINE_UNAVAILABLE": e(
        503, "AI 管家引擎暂不可用：{detail}",
        "AI 管家底层 dsh 适配器尚未就绪，或模型网关地址与密钥尚未配置。",
        "先完成大模型配置并检查 GET /api/ops/status；若主程序异常，可访问独立应急救援页 http://127.0.0.1:8629。",
        True),
    "OPS_SESSION_NOT_FOUND": e(
        404, "AI 管家会话不存在：{session_id}",
        "按 session_id 查找的本地运维会话文件不存在或已被删除。",
        "先调用 GET /api/ops/sessions 获取现有会话列表，或调用 POST /api/ops/sessions 新建一条会话。"),
    "OPS_KB_INVALID": e(
        400, "{detail}",
        "知识库操作请求不合法（如路径含非法字符、或尝试改写只读的官方内置知识库）。",
        "仅对 user 分区的 .md 文档执行新建/修改/删除；合法文件列表见 GET /api/ops/kb。"),
    "OPS_KB_NOT_FOUND": e(
        404, "知识库文档不存在：{detail}",
        "请求读取的知识库 Markdown 文件在指定分区（user/remote/official）中不存在。",
        "先调用 GET /api/ops/kb 获取全部可用文件名与分区后再读取。"),
    "OPS_SNAPSHOT_NOT_FOUND": e(
        404, "源码快照不存在：{snapshot_id}",
        "指定的快照 ID 在 DATA_DIR/ops-backups 下找不到对应的 manifest.json。",
        "调用 GET /api/ops/snapshots 获取真实可用的快照 ID 列表后重试。"),
    "OPS_DSH_UPGRADE_BLOCKED": e(
        409, "{detail}",
        "目标版本的 deepseek-harness 在隔离沙箱兼容门禁中未通过，为保护主运行环境已主动拦截升级。",
        "保持当前钉死稳定版运行，把门禁返回的 errors 明细交给维护者适配新版本后再升级。"),
}
