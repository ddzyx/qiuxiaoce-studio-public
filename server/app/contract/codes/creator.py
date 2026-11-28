"""creator 模块错误码（登记规则见 contract/errors.py 文件头）。

开放平台数据密钥（球小策云端数据源）的领取失败原因：
未登录、登录态已变（在途请求作废）、球小策账号服务拒绝或响应异常、账号密钥不可自动取回。
密钥只落本机（data/auth/creator_key.json + credentials.env），接口永远只返回掩码与点数。
"""
from ..spec import e

CODES = {
    "CREATOR_AUTH_REQUIRED": e(
        401, "{detail}",
        "开放平台数据密钥由球小策账号服务用授权令牌下发（GET /wp-json/abv2-auth/v1/creator-key），没有登录态就取不到；"
        "本机只保存密钥与掩码，前端永远拿不到明文。",
        "在「系统设置 → 数据源与账号」用球小策账号登录后重试 POST /api/creator/refresh；"
        "当前是否已有密钥看 GET /api/creator/status 的 configured 字段。"),
    "CREATOR_KEY_UNAVAILABLE": e(
        409, "{detail}",
        "球小策账号服务返回 key_available=false：这个账号的数据密钥已被重置或删除，需要账号本人在球小策官网重新生成；"
        "本机不能凭空造一把，也不会拿别人的密钥顶替。",
        "去球小策官网「我的数据服务」重置/生成数据密钥，然后回工作台点「刷新」（POST /api/creator/refresh）；"
        "不要手工往 .env 写来源不明的密钥。"),
    "CREATOR_STALE_LOGIN": e(
        409, "{detail}",
        "领取请求在途期间用户退出或换了账号（授权世代递增、本地令牌已清除）：迟到的响应属于旧账号，"
        "落盘会把旧账号密钥写进新登录态，因此整次作废、不写任何本机状态。",
        "确认当前登录账号后重新点一次「刷新」；换号场景请先完成新账号登录，再领取数据密钥。"),
    "CREATOR_REMOTE_REJECTED": e(
        502, "{detail}",
        "球小策账号服务 creator-key 接口返回非 200 或响应体不是合法 JSON：服务端升级、网关拦截、该账号未开通数据服务都可能。"
        "响应里可能带令牌与查询串，服务端只保留状态码与类型名，不复述原文。",
        "稍后重试一次；持续失败时先看登录态与 GET /api/system/credentials-check，"
        "再确认球小策官网「我的数据服务」对该账号是否可用——这类问题改本机配置无效。",
        True),
}
