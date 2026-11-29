"""system 模块错误码（登记规则见 contract/errors.py 文件头）。"""
from ..spec import e

CODES = {
    "SYSTEM_NOTICE_KIND_UNKNOWN": e(
        404, "未知提醒类型：{kind}",
        "事件提醒只有两类：settle（自动结算出了新结果）与 sync（云同步失败）；"
        "已读位点按这两类分别记录，其它取值没有对应的位点可写。",
        "用 settle 或 sync 之一重发：POST /api/system/notices/settle/seen 或 "
        "/api/system/notices/sync/seen；当前未读清单见 GET /api/system/notices 的 data.items[].kind。"),
    "SYSTEM_DOC_NOT_FOUND": e(
        404, "离线指南文档不存在：{slug}",
        "本地公开文档目录（README / CONTRIBUTING / ai-docs）中找不到该 slug，或该路径不在白名单内。",
        "先调用 GET /api/system/docs 获取合法的 data.items[].slug 后重试，不要自行拼接文件路径。"),
    "SYSTEM_REMOTE_DOC_NOT_FOUND": e(
        404, "官方文章不存在或尚未发布：{slug}",
        "远端帮助中心中找不到该 slug 对应的已发布文章，或传入的 slug 包含非法字符。",
        "先调用 GET /api/system/remote-docs 获取合法的 data.docs[].slug 后重试。"),
    "SCHEDULER_JOB_NOT_FOUND": e(
        404, "调度任务不存在：{job_name}",
        "轻量调度中心只登记了 4 个任务：auto_settle、auto_backtest、auto_backup、miss_reflection。",
        "先调用 GET /api/system/scheduler 查看 data.jobs[].job_name 后再操作。"),
    "SCHEDULER_INTERVAL_INVALID": e(
        422, "{detail}",
        "调度任务间隔必须在 1～10080 分钟之间（传入 0 且未显式开启时视为停用该任务）。",
        "将 interval_minutes 调整为合法范围后重发 PUT /api/system/scheduler/{job_name}。"),
    "WORKSPACE_FILE_NOT_FOUND": e(
        404, "工作区文件不存在：{path}",
        "在允许的工作区或项目目录中未找到对应文件，可能已被删除或路径拼写有误。",
        "先调用 GET /api/system/workspace-files 确认当前可用文件列表后再预览或下载。"),
    "WORKSPACE_FILE_FORBIDDEN": e(
        403, "拒绝访问受保护路径：{path}",
        "目标路径超出允许范围，或命中凭据文件（.env / credentials.env / llm.json / *.key）、数据库文件及内部私有目录。",
        "仅访问 data/workspace 下的产出文档、情报材料与公开项目文件，不要尝试读取凭据或私有目录。"),
    "WORKSPACE_FILE_INVALID_PATH": e(
        400, "文件路径无效：{detail}",
        "传入的路径为空或指向目录而非具体文件。",
        "传入完整的文件相对路径（例如 artifacts/2026-11-28/研报.md）后重发请求。"),
}
