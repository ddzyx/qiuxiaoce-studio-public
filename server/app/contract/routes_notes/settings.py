"""settings 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "get_privacy": (
        "data 是隐私四开关的当前值（telemetry_enabled、sync_enabled、training_consent、"
        "attachment_sync_enabled）与 updated_at。文件缺失或损坏时服务按全关（false）回退，"
        "所以拿到四项全 false 通常说明「从没设置过」，不是接口出错；updated_at 为 null 同理。"
        "要改开关用 PUT /api/settings/privacy 只提交要改的键。"
    ),
    "put_privacy": (
        "data 是更新后的完整四开关与 updated_at；msg 说明实际改动了哪些键。"
        "只提交的键生效，未提交的键保持原值；提交的键与当前值一致时 msg 会写明未发生变化，"
        "这不是失败。遥测开关变化会销毁空闲引擎实例（在途会话不回收），"
        "下次运行才按新开关生效——不要据此认为开关没生效。"
    ),
    "get_datasource": (
        "data.sources 是启用的数据源条目（[{id, enabled}]，顺序即路由顺序，第一个是主源），"
        "data.strategy 是回退策略（primary_only 默认 / fallback），data.primary 是当前主源 id；"
        "data.options 按 id 给出每个源的 name/kind/available/ready/reason/metered/restarts/prefix/tools。"
        "ready 为 false 时 data.options[id].reason 写清真实原因（缺密钥、插件被停用、目录缺失、运行故障）。"
        "data.cloud 是开放平台账号状态（api_key_mask 与 credits_remaining，不含密钥原文）；"
        "data.metered_call_limit / metered_call_limit_effective / metered_call_limit_env_forced 给出单轮云端计费调用硬熔断上限（1-200，默认 20）；"
        "data.runtime_policy 给出当前自动匹配的 AI 取数策略预设（id/title/badge/summary/web_search_enabled），已同步注入会话 Prompt；"
        "data.env_forced 非空表示实际生效的源被环境变量 QXC_DATASOURCE 覆盖，界面配置此时不生效。"
        "当前赛季数据只有 builtin-qxc-cloud 能提供，演示包只含 2020/21～2025/26 赛季（比赛日期 2020-08～2026-05）。"
    ),
    "put_datasource": (
        "提交 {sources:[{id, enabled}], strategy, metered_call_limit} 保存数据源设置（三个字段都可单独提交）；"
        "顺序即路由顺序，第一个启用的是主源；metered_call_limit 范围 1-200（默认 20）。"
        "data 是保存后的完整配置（结构同 GET，含更新后的 runtime_policy 预设摘要与单轮调用上限）。"
        "启用计费源 builtin-qxc-cloud 前要求本机已有账号数据密钥，缺密钥返回 "
        "SETTINGS_DATASOURCE_CLOUD_NOT_READY（409），不会偷偷回退演示数据；"
        "一个源都不启用返回 SETTINGS_DATASOURCE_EMPTY（400）。保存后无需重启，门面每次调用即时读取。"
    ),
    "ledger_summary": (
        "data 是按模型分组的用量汇总列表，每项含 model、price_status、calls、各类 tokens 与 cost_cny。"
        "cost_cny 为 null 且 price_status 非 ok 表示该模型没有核实价格（未计价），不是漏算；"
        "窗口内没有调用记录时 data 是空列表。数据由本地 MCP 账本服务提供，"
        "服务不可达返回 SETTINGS_LEDGER_UNAVAILABLE(503)，不要改用其他来源估算费用。"
    ),
    "ledger_records": (
        "data 是逐次调用流水（最新在前），每项含 event_time、session_id、turn、step、provider、model、"
        "token 明细、cost_cny、price_status 与供应商 request_id（对账依据）。"
        "只返回最近 days 天、最多 limit 条；被截断时用更小的 days 或更大的 limit 再查，"
        "不要据此断言「没有更多调用」。cost_cny 为 null 表示该次调用未计价。"
    ),
    "ledger_by_session": (
        "data 是按会话聚合的用量列表，每项含 session_id、calls、first_call、last_call、"
        "input_all、output_all 与 cost_cny。按最后调用时间倒序、最多 limit 个会话；"
        "时间戳是 epoch 毫秒。需要单次调用明细时改调 GET /api/settings/ledger/records。"
    ),
    "credits_summary": (
        "data 返回球小策开放平台 API 点数消耗统计：today（今日实扣 credits_charged、缓存省点 credits_saved、总调用 total_calls、扣点次数 paid_calls、缓存命中 cache_hits、涉及会话 session_count）、"
        "range（所选周期汇总）、by_session（按会话与非会话调用来源聚合排行）、by_tool（按接口统计）与 daily_trend（日趋势）。"
        "纯本地读取 workbench.db wb_credit_logs，不产生外部联网消费；窗口内无调用记录时各计数值为 0、数组为空列表。"
        "要查看逐次接口调用流水请调 GET /api/settings/credits/logs，查看单个会话明细请调 GET /api/sessions/{session_id}/credits。"
    ),
    "credits_logs": (
        "data 返回 {list, total} 分页结构，每条流水含 id、created_at、day_cn、session_id、session_title、caller、caller_label、"
        "tool_name、tool_label、endpoint、target_id、target_label、credits_charged、credits_saved、cache_hit、dedup_hit、refunded、exact、billing_rule、billing_rule_label。"
        "支持按 days / today_only / session_id / caller / paid_only / limit / offset 过滤；没有命中记录时 list 为空数组、total=0，属正常空态。"
        "所有记录来自本机门面真实取数落库，绝不含 API Key 等凭据；需聚合排行改调 GET /api/settings/credits/summary。"
    ),
    "get_workbench": (
        "data 是工作台键值设置（键 -> 字符串值），用户可写的是 default_model 与 settle_interval_minutes，"
        "wallpaper_path 等内部键也会出现但不可经接口写入。"
        "键缺失表示从未设置（引擎回退环境变量默认），settle_interval_minutes 为 0 表示自动结算关闭；"
        "bool/数字都以字符串形式存储，读取方需自行转换。"
    ),
    "put_workbench": (
        "data 是写入后的完整工作台设置。只接受 default_model（如 org/model-1）与 "
        "settle_interval_minutes（0-1440 整数分钟，0 = 关闭自动结算）；"
        "未知键返回 SETTINGS_WORKBENCH_KEY_UNKNOWN，格式错返回对应的 SETTINGS_WORKBENCH_* 错误码。"
        "default_model 对下一个新建的引擎实例生效，在途会话不会换模型。"
    ),
    "upload_wallpaper": (
        "data 是保存后的工作台设置（含 wallpaper_path 与 updated_at）。只接受 jpg/jpeg/png/webp 且 ≤8MB，"
        "超类型返回 SETTINGS_WALLPAPER_TYPE_UNSUPPORTED(415)、超大小返回 SETTINGS_WALLPAPER_TOO_LARGE(413)。"
        "同名旧壁纸会被新文件替换，其他扩展名的历史壁纸会被清理；上传成功后用 GET /api/settings/wallpaper 取图。"
    ),
    "get_wallpaper_meta": (
        "data 固定返回 {exists, url}（HTTP 200）：exists 表示本机是否存在有效壁纸文件，"
        "可用时 url 为 /api/settings/wallpaper，不可用时为 null。前端初始化背景或设置卡探测状态应调本接口，"
        "仅在 exists=true 时再请求 /api/settings/wallpaper，禁止直接 GET /wallpaper 触发无意义 404。"
    ),
    "get_wallpaper": (
        "成功时直接返回图片字节流（Content-Type 为图片类型），不走 JSON 外壳，也不含 ai_note。"
        "没有可用壁纸时返回 NOT_FOUND（resource=壁纸）：未设置、文件已被删除，或记录的路径不在壁纸目录内。"
        "前端在 404 时应显示默认背景，不要弹出错误提示；要设置壁纸用 POST /api/settings/wallpaper。"
    ),
    "delete_wallpaper": (
        "data 是清除后的工作台设置（不再含 wallpaper_path）。本来就未设置壁纸时同样返回成功，"
        "这是幂等设计、不是漏报；壁纸文件只在确认位于壁纸目录内时才删除，越界路径不会被误删。"
        "需要重新设置请重新上传图片。"
    ),
    "get_memory": (
        "data.index 是记忆索引 MEMORY.md 的全文，data.files 是主题文件清单（name、size、updated_at）。"
        "两个字段都可能为空：引擎还没运行过或没写过记忆时目录不存在，属于正常空态，不是故障。"
        "删除某个主题用 DELETE /api/settings/memory/{filename}，索引行会同步移除。"
    ),
    "delete_memory": (
        "data 是删除后的记忆清单（同 GET /api/settings/memory）。只允许删除记忆目录下的单个主题 .md 文件，"
        "MEMORY.md 与带目录分隔符的名字会被拒绝（SETTINGS_MEMORY_FILE_FORBIDDEN）；"
        "文件名不存在返回 NOT_FOUND。删除不可恢复，删除前先读 data.files 确认对象。"
    ),
    "get_llm": (
        "data 含 base_url、model_main、model_env_default、api_key_masked（脱敏）、has_key、config_file、"
        "web_search_enabled、extra_body、max_tokens 与 settle_interval_minutes。密钥永不回传原文："
        "has_key=false 表示本机还没有可用密钥，api_key_masked 显示「未配置」；web_search_enabled 默认开启，"
        "若显式置为 false 表示提问不会主动联网核实临场伤停。模型标识来源是工作台默认模型优先、环境变量兜底。"
        "要修改用 PUT /api/settings/llm，连通性用 POST /api/settings/llm/test。"
    ),
    "get_llm_presets": (
        "data 含 default_preset_id（推荐默认 deepseek）、presets 数组（8 个 OpenAI 兼容模型网关预设，"
        "含名称、base_url、推荐最新模型列表、领 Key 引导步骤、联网能力分级 web_search_support/badge/hint、"
        "默认联网参数及 24h 内本机已缓存的在线模型 cached_models）与 web_search_templates（9 个按模型/厂商区分的一键联网参数模板），"
        "不含任何真实密钥。本接口不泄露凭据，始终有返回。选定预设后可调 POST /api/settings/llm/discover-models 拉取官网最新模型，"
        "再用 PUT /api/settings/llm 与 PUT /api/settings/workbench 写入配置并调 POST /api/settings/llm/test 验证。"
    ),
    "discover_llm_models": (
        "data 含 ok、source（live / cache / builtin）、models（已过滤掉向量/语音/生图等非对话模型并按版本排序的列表，最多 40 项）"
        "与 recommended_model（首选推荐模型标识）。未提供密钥或非同源网关时不会透传本机其他密钥，而是优雅降级返回 builtin 预设清单并附 reason，"
        "始终返回 200（仅作前端模型下拉实时更新与缓存同步用，不代替保存配置）。"
    ),
    "put_llm": (
        "data 是保存后的配置（结构同 GET /api/settings/llm）。密钥只写入本机凭据文件、不写入 JSON，"
        "也不回传原文；api_key 留空表示「不修改」而不是清空。地址格式错返回 "
        "SETTINGS_LLM_BASE_URL_INVALID、密钥格式错返回 SETTINGS_LLM_KEY_INVALID。"
        "保存后新会话才生效，建议紧接着调用 POST /api/settings/llm/test 验证连通性。"
    ),
    "test_llm": (
        "data 是自检结果：ok、status、model_count 与 models（最多前 20 个模型标识）。"
        "成功只说明网关地址与密钥可用，不代表模型额度充足或该模型已开通；"
        "失败会按原因返回不同错误码（地址非法 400、密钥缺失 409、密钥被拒 400、网关不可达 502），"
        "按 error.fix 处理后重测，不要拿同一把失效密钥反复重试。"
    ),
}
