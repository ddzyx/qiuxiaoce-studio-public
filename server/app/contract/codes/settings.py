"""settings 模块错误码（登记规则见 contract/errors.py 文件头）。"""
from ..spec import e

CODES = {
    # ---- 通用入参 ----
    "SETTINGS_NO_UPDATE": e(
        400, "没有可更新的配置项",
        "请求体里没有任何需要改动的字段：隐私开关全为 null、模型接入的网关地址与密钥都为空，"
        "或工作台设置传了空对象。接口不会把空请求当成「重置为默认」。",
        "至少提交一个要改的字段：隐私开关只提交要改的键（未提交的键保持原值），"
        "模型密钥留空表示「不修改」而不是清空。"),

    # ---- 隐私四开关 ----
    "SETTINGS_PRIVACY_KEY_UNKNOWN": e(
        400, "隐私设置含不支持的键：{keys}",
        "隐私只有四个开关：telemetry_enabled（引擎遥测）、sync_enabled（云同步）、"
        "training_consent（训练授权）、attachment_sync_enabled（附件同步）；其他键直接拒绝，不静默忽略。",
        "去掉多余键后重发；键名以 GET /api/settings/privacy 返回的 data 字段为准。"),

    # ---- 数据源设置（数据源插件） ----
    "SETTINGS_DATASOURCE_UNKNOWN": e(
        400, "未知数据源：{provider}",
        "数据源是可插拔的插件（内置演示 builtin-demo、官方本地导入 official-local-import、"
        "球小策云端 builtin-qxc-cloud，以及商店/本地安装的第三方数据源插件）；"
        "提交的 id 不在已安装清单里。",
        "用 GET /api/settings/datasource 返回的 data.options 里的 id 重新提交；"
        "要用别的源先到「插件」页安装。"),
    "SETTINGS_DATASOURCE_EMPTY": e(
        400, "至少要启用一个数据源",
        "数据源列表允许保留多个条目，但必须至少启用一个——一个都不启用时取数工具无法工作，"
        "门面会全部返回 DATASOURCE_NOT_ENABLED。",
        "至少把一个条目的 enabled 设为 true（想离线用就启用 builtin-demo）后重新提交。"),
    "SETTINGS_DATASOURCE_CLOUD_NOT_READY": e(
        409, "球小策云端数据源尚未就绪：本机没有账号数据密钥",
        "builtin-qxc-cloud 用的是球小策账号登录后自动领取的数据密钥（复用账号点数），本机当前没有这把密钥。"
        "此时若启用该源，取数会失败——工作台不会偷偷回退演示数据，"
        "因为那等于拿历史演示数据冒充当前赛季数据。",
        "先登录球小策账号（登录后会自动下发数据密钥），再回「系统设置 → 数据源与账号」启用球小策云端；"
        "只想离线试用就别启用它。保存后不需要重启，门面每次调用即时读取配置。"),
    "SETTINGS_DATASOURCE_METERED_LIMIT_INVALID": e(
        400, "单轮云端调用上限不合法：{detail}",
        "单轮云端调用上限用于限制 Agent 单回合最多调用几次计费数据源，必须是 {min}-{max} 之间的整数；"
        "设太小容易在中途被熔断，设太大可能导致单轮消耗过多账号点数。",
        "改成 {min}-{max} 的整数后重新提交（默认 {default} 次）。"),

    # ---- 模型接入（LLM 网关） ----
    "SETTINGS_LLM_BASE_URL_INVALID": e(
        400, "模型网关地址不合法：{detail}",
        "网关地址必须是 http:// 或 https:// 开头的完整 URL（可带端口与 /v1 这类路径）；"
        "只写域名、写 ftp:// 或留空以外的畸形值都会被拒绝，避免把坏地址存进本机配置。",
        "改成形如 https://网关域名/v1 的地址后重新保存，再用 POST /api/settings/llm/test 验证连通性。"),
    "SETTINGS_LLM_KEY_INVALID": e(
        400, "模型网关访问密钥格式不合法：{detail}",
        "访问密钥须为 8-512 个字符且不含换行；过短通常是粘贴时丢了字符，含换行说明复制了整段文件。",
        "把完整密钥重新粘贴到「系统设置 → 模型网关」后保存；接口只回显脱敏值，原文不会回传。"),
    "SETTINGS_LLM_UNREACHABLE": e(
        502, "模型网关连接失败：{detail}",
        "连通性自检请求了 {base_url}/models（OpenAI 兼容探测端点）但没有得到正常响应："
        "域名解析失败、网络不通，或网关返回了非 200 且非鉴权类状态码。",
        "确认 {base_url}/models 可访问（浏览器或 curl 直接打一次）；若是自建反代，确认服务已启动且放行 /models 路径。",
        True),
    "SETTINGS_LLM_KEY_REJECTED": e(
        400, "模型网关拒绝了这个访问密钥（HTTP {status}）",
        "网关能连通，但用当前密钥请求 {base_url}/models 被拒（401/403）：密钥无效、已过期，"
        "或这把密钥没有该网关的权限。",
        "在「系统设置 → 模型网关」改填有效密钥并保存，再调用 POST /api/settings/llm/test 复查；"
        "不要用同一把失效密钥反复重试。"),

    "SETTINGS_LLM_EXTRA_BODY_INVALID": e(
        400, "模型附加参数不合法：{detail}",
        "附加参数（extra_body）是给「不同网关的联网/透传字段写法不同」留的注入点：必须是 JSON 对象，"
        "且不能包含 model / messages / stream / max_tokens / temperature 等协议基础键——"
        "这些键由程序按 OpenAI 兼容协议生成，被用户覆盖会直接弄坏调用（例如 stream 被改成 false 就收不到增量）。",
        "改成只含网关自有字段的 JSON 对象（如 {\"tools\":[{\"google_search\":{}}]}）后重新保存；"
        "字段写法查你的网关文档。"),
    "SETTINGS_LLM_MAX_TOKENS_INVALID": e(
        400, "输出上限 max_tokens 不合法：{detail}",
        "max_tokens 是单次生成的输出 token 上限，必须是 {min}-{max} 的整数；"
        "设得太小会让报告被截断，设得超过模型上限会被网关拒绝。",
        "改成 {min}-{max} 的整数后重新保存（默认 16384）。"),

    # ---- 工作台设置 ----
    "SETTINGS_WORKBENCH_KEY_UNKNOWN": e(
        400, "工作台设置含不支持的键：{keys}",
        "用户可写的工作台设置只有 default_model（默认模型）与 settle_interval_minutes（自动结算间隔）；"
        "wallpaper_path 等内部键禁止经本接口写入，否则可把任意路径写进壁纸配置再被读取。",
        "去掉多余键后重发；壁纸请走 POST /api/settings/wallpaper，隐私开关走 PUT /api/settings/privacy。"),
    "SETTINGS_WORKBENCH_MODEL_INVALID": e(
        400, "默认模型标识格式不合法：{detail}",
        "模型标识只允许字母、数字与 . _ : / - 组成（如 org/model-1），不能以斜杠开头、不能含 ..，"
        "以免畸形值透传到引擎命令行。",
        "按 org/model 的形式填写后重发；不确定可用标识时先调用 POST /api/settings/llm/test 取网关返回的模型清单。"),
    "SETTINGS_WORKBENCH_SETTLE_INVALID": e(
        400, "自动结算间隔不合法：{detail}",
        "间隔必须是 0-{max} 之间的整数分钟：0 表示关闭自动结算（默认值），N 表示每 N 分钟结算一次；"
        "云端数据源下每次结算可能对缺失赛果逐场消费账号点数。",
        "改成 0-{max} 的整数后重发。"),

    # ---- 壁纸 ----
    "SETTINGS_WALLPAPER_TYPE_UNSUPPORTED": e(
        415, "不支持的壁纸类型：{ext}",
        "壁纸只接受 jpg / jpeg / png / webp 图片，其它扩展名（含无扩展名）一律拒绝——"
        "壁纸文件会被当作静态图片直出，非图片格式既不显示也不安全。",
        "把图片另存为 {allowed} 之一后重新上传到「系统设置 → 模型网关」。"),
    "SETTINGS_WALLPAPER_TOO_LARGE": e(
        413, "壁纸超过大小限制：{size_mb}MB（上限 {max_mb}MB）",
        "壁纸按原始字节整份落盘，不做压缩；超过上限直接拒绝，避免大图拖慢启动与同步。",
        "把图片压缩或缩放到 {max_mb}MB 以内后重新上传。"),

    # ---- 记忆文件 ----
    "SETTINGS_MEMORY_FILE_FORBIDDEN": e(
        400, "不允许清除这个记忆文件：{filename}",
        "记忆面板只允许删除记忆目录下的单个主题 .md 文件；MEMORY.md 是索引、"
        "带目录分隔符的名字可能越界到记忆目录之外，一并拒绝。",
        "只删除 data/workspace/memory 下的主题文件（如 球队偏好.md）；索引由程序在删除时自动同步。"),

    # ---- 用量账本（MCP 代理） ----
    "SETTINGS_LEDGER_UNAVAILABLE": e(
        503, "账本数据服务（本地 MCP 8601）不可达：{detail}",
        "用量账本由本地足球数据 MCP 服务（127.0.0.1:8601）提供，工作台通过短会话调用它；"
        "连接失败通常是该服务未启动、正在重启或端口被占用。工作台其他功能不依赖它。",
        "确认 8601 服务在运行（GET /api/system/checks?depth=deep 的 mcp 项会暴露同一问题）；"
        "服务恢复后重试。",
        True),
    "SETTINGS_LEDGER_QUERY_FAILED": e(
        502, "账本查询失败：{detail}",
        "数据服务可达，但账本查询本身报错；最常见原因是本地账本库还没建（不存在 usage_ledger 库）"
        "或表结构与查询不匹配。",
        "按 detail 处理：账本库不存在时在宿主环境先跑一次 ledger/sync.py 建库并同步，再重试；"
        "其余情况把 detail 与 request_id 一并交给维护者。"),
}
