"""auth 模块错误码（登记规则见 contract/errors.py 文件头）。

覆盖账号授权链路的失败形态：授权服务器不可达 / 拒绝请求、运行模式用错端点、
未登录与令牌失效。所有文案只描述原因与处置，不回显服务器原文、查询串或令牌。
"""
from ..spec import e

CODES = {
    "AUTH_SERVER_UNREACHABLE": e(
        502, "球小策授权服务不可达",
        "本机后端向球小策账号服务（QXC_AUTH_BASE_URL 指向的地址）发起授权请求预注册或令牌交换时网络不通："
        "{detail}。这是外部服务或本机网络问题，不是请求参数错误；登录态、本机令牌与本地数据都未受影响。",
        "先用 curl 或浏览器确认 QXC_AUTH_BASE_URL 的域名可从本机访问，再重新调 POST /api/auth/login "
        "发起一次新登录；本地功能（演示数据、已建会话）不受影响，不要为等登录而反复重试本接口。", True),
    "AUTH_SERVER_REJECTED": e(
        502, "球小策授权服务拒绝了本次请求（HTTP {status}）",
        "授权服务器可达，但对授权请求预注册返回了非成功状态或缺少 request_uri：{detail}。"
        "常见原因是站点维护或限流，或本实例的 client_id、回调地址与该环境注册的信息不一致。"
        "接口有意不回显服务器返回原文，避免把一次性请求凭据带进响应与日志。",
        "重新调 POST /api/auth/login 发起新登录（每次都会重新预注册一次性 request_uri）；"
        "若连续失败，核对 QXC_AUTH_BASE_URL 与 client_id 是否指向正确环境，"
        "并把 error.context.status 与响应里的 request_id 交给维护者。"),
    "AUTH_NOT_LOGGED_IN": e(
        401, "未登录：本机没有账号令牌",
        "本机凭据文件里没有账号令牌（从未登录，或已退出登录），因此拿不到访问令牌，需要账号身份的接口无法执行。",
        "先完成登录：调 POST /api/auth/login 打开授权页，之后用 GET /api/auth/status 确认 data.status 变为 linked。"),
    "AUTH_TOKEN_INVALID": e(
        401, "登录令牌已失效：需要重新登录",
        "本地令牌存在但被授权服务器确定拒绝（refresh_token 无效/过期、账号在别处退出、设备被撤销）：{detail}。"
        "这不是网络抖动，原样重试不会成功，当前令牌已不可用。",
        "在「系统设置 → 数据源与账号」退出后重新登录（POST /api/auth/login）。"),
}
