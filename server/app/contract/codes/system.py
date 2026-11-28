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
    "SCHEDULER_JOB_NOT_FOUND": e(
        404, "调度任务不存在：{job_name}",
        "轻量调度中心只登记了 4 个任务：auto_settle、auto_backtest、auto_backup、miss_reflection。",
        "先调用 GET /api/system/scheduler 查看 data.jobs[].job_name 后再操作。"),
    "SCHEDULER_INTERVAL_INVALID": e(
        422, "{detail}",
        "调度任务间隔必须在 1～10080 分钟之间（传入 0 且未显式开启时视为停用该任务）。",
        "将 interval_minutes 调整为合法范围后重发 PUT /api/system/scheduler/{job_name}。"),
}
