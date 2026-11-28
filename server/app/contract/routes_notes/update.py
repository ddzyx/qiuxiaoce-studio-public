"""update 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "get_status": (
        "返回 data：版本与更新状态——current_version（本机版本，读仓库根 VERSION，开发版为 0.0.0-dev）、"
        "latest / min_supported（采纳清单里的最新版与最低可用版）、has_update（是否有新版）、"
        "must_update（当前低于 min_supported，需尽快升级，但**不锁定功能**）、notices（清单公告）、"
        "downloads（最新版的下载地址）、source_url（采纳的是哪个清单源）、last_checked_at / last_success_at、"
        "offline（true = 本轮所有清单源都没成功）、sources（当前生效的清单源）、env_override（是否被 "
        "QXC_UPDATE_URLS 覆盖）、checking、errors（各源失败原因）。"
        "latest 为 null 且 offline=false 表示还没检查过（启动 30 秒后才会首检）；offline=true 时字段会保留上一次"
        "成功采纳的清单内容，属于正常降级、不是故障，本地功能不受影响。"
        "需要立刻刷新就 POST /api/update/check；改清单源用 PUT /api/update/sources。"
    ),
    "check_now": (
        "返回 data：与 GET /api/update/status 同构的最新状态（含 checked_at 更新后的结果与 errors 明细）。"
        "逐个请求所有清单源（单源超时 8 秒），只采纳 Ed25519 验签通过的清单，多个都通过时取 issued_at 最新的一份。"
        "全部源失败时本接口仍返回 200，只是 offline=true、errors 里给出每个源的原因（网络不通、HTTP 非 200、"
        "验签未通过、结构不合法）——离线不是错误，不要据此重试或改本地配置。"
        "采纳成功后清单里的 endpoints 会立即写入端点表，并生效于后续云服务/账号/开放平台请求。"
    ),
    "get_sources": (
        "返回 data：{sources（当前生效的清单源，按尝试顺序）, stored（界面上保存的值）, defaults（内置默认）, "
        "env_override（是否被 QXC_UPDATE_URLS 覆盖）, max（上限 6）}。"
        "env_override=true 时界面修改不会生效——先去掉部署环境里的 QXC_UPDATE_URLS 再改。"
        "stored 为空表示没保存过、当前用的是内置默认三个源，这不是异常。"
        "增删排序用 PUT /api/update/sources。"
    ),
    "put_sources": (
        "返回 data：{sources（保存后的值）, effective（下一次检查实际使用的源）, env_override}。"
        "只接受 https 绝对地址，最多 6 个、不允许重复或空列表；按数组顺序即尝试顺序（前面的优先采纳；"
        "多个源都验签通过时仍取 issued_at 最新的清单，与顺序无关）。"
        "保存后立即作用于下一次检查（POST /api/update/check 或定时任务），无需重启后端。"
        "非法地址返回 UPDATE_SOURCE_INVALID、超量返回 UPDATE_SOURCES_TOO_MANY、空列表返回 UPDATE_SOURCES_EMPTY，"
        "这三种都不会改动已保存的值。"
    ),
}
