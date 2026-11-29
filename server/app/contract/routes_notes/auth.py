"""auth 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "login": (
        "返回本次本机登录的 data.login_id、data.authorize_url（球小策授权页地址，一次性 request_uri）与 "
        "data.expires_in 秒数（超时未授权即作废）。前端必须用浏览器窗口打开 authorize_url，"
        "并轮询 GET /api/auth/status 直到 data.status 从 pending 变成 linked 才算登录完成。"
        "本接口不返回任何令牌：令牌由后端在回环回调里换取并只写本机凭据文件，authorize_url 过期后重调本接口即可。"
    ),
    "status": (
        "返回当前登录态：data.server_mode（固定为 false，表示本机工作台模式）、"
        "data.linked（布尔）与 data.status（linked 已登录 / pending 等待授权 / expired 令牌被拒需重登 / unlinked 未登录）。"
        "已登录时另带 data.display_name、data.wp_user_id、data.points_balance、data.subscription_status、"
        "data.subscription_expire_at、data.creator_tier、data.creator_credits；降级时带 data.degraded=true 与 data.message。"
        "data.degraded=true 只表示这次没取到最新权益（授权服务器网络或 5xx），登录链未失效、本机令牌仍在，"
        "不要据此清除登录态；只有 data.status=expired 才是令牌被确定拒绝、必须重新登录。本接口不含任何令牌明文。"
    ),
    "logout": (
        "退出本机登录：返回 data.unlinked=true 与 data.server_side_revoked（是否已向授权服务器撤销 refresh 令牌，"
        "false 表示当时本机根本没有令牌）。同时清空本机令牌、身份回 unlinked、并删除本机保存的开放平台数据密钥"
        "（下次登录重新领取）。撤销请求是 best effort，网络不通也照常本地退出，不需要也不应重试本接口；"
        "重新登录调 POST /api/auth/login。"
    ),
    "logout_others": (
        "退出其他设备：data.revoked 是已成功撤销的设备名列表，data.failed 是未成功撤销的列表（每项带 HTTP 状态等中文原因）。"
        "当前设备（由本机令牌识别）不会被退出，两个列表都可能为空——data.revoked 为空表示没有其他在线设备，不是故障。"
        "data.failed 非空时说明那些设备仍是登录状态，可再次调用本接口重试；设备明细用调 GET /api/auth/status 与授权服务器设备列表核对。"
    ),
    "web_jump": (
        "生成官网「充值点数 / 我的数据服务 / 数据文档」直达链接：data.url 为应打开的地址，"
        "data.sso 为 true 表示已附带一次性 60 秒免登票据，data.fallback_url 为静态兜底地址。"
        "未登录或官网免登接口暂不可用时平滑降级返回 data.sso=false 与静态 url，不会报错阻断跳转。"
        "前端应先同步打开空白窗口再写入 data.url，避免异步后被浏览器拦截弹窗；不要缓存或二次分发带票据的 url。"
    ),
}
