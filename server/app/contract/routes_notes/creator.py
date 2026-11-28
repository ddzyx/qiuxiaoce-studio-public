"""creator 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "get_status": (
        "返回 data：开放平台数据源状态（configured、api_key_mask 掩码、credits_remaining 点数余量、credits_expire_at 到期时间、"
        "tier、recharge_url 充值入口、portal_url 管理入口、fetched_at 领取时间）。密钥只落本机 "
        "data/auth/creator_key.json 与 credentials.env（0600），接口永远只返回掩码，拿不到明文。"
        "configured=false 表示本机还没有账号数据密钥——先登录球小策账号再 POST /api/creator/refresh 领取；"
        "点数余量只在领取时刷新，长时间没刷新时显示的数值可能偏旧，需要准确数字就刷新一次。"
    ),
    "refresh": (
        "返回 data：重新领取后的状态（与 GET /api/creator/status 同结构）。需要登录态：未登录返回 CREATOR_AUTH_REQUIRED"
        "（先在「系统设置 → 数据源与账号」登录）；球小策账号服务返回 key_available=false 时该账号密钥已被重置，返回 CREATOR_KEY_UNAVAILABLE，"
        "需去球小策官网「我的数据服务」重新生成；领取途中退出或换号会作废本次结果（CREATOR_STALE_LOGIN），避免把旧账号密钥"
        "写进新登录态。领取成功即落盘，数据源切换到本账号的点数计费。"
    ),
}
