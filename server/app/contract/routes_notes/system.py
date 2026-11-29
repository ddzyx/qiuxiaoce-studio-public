"""system 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "checks": (
        "data.items 是逐项自检结果，每项含 key、level、title、detail、action（action 为空表示该项无跳转页面）；"
        "data.level 是汇总级别，data.issues 只列 level 为 warn/error 的项，data.depth 回显本次深度。"
        "level 含义：ok=正常；warn=可继续用但有隐患；error=该项能力不可用（如领域库不可写、凭据文件断开）；"
        "idle=功能未开启（不算故障，如自动结算关闭、云同步未开）。"
        "quick 只查本地、不联网；deep 额外探活数据服务（8601），耗时更长。"
        "按每项 action 跳对应页面处理后重新调用本接口复查：settings→「系统设置」，"
        "data→「数据视图」，review→「复盘归档」。不要凭某一项 level=ok 断定整机健康。"
    ),
    "credentials_check": (
        "data 是凭据契约自检报告：每个键是否已配置、属于哪类文件（A/B/C/D）、来源路径，"
        "以及 issues 里的错放类别、冲突、权限过宽、符号链接断开等问题。"
        "只报键名、类别、来源与问题，任何字段都不含凭据原文。"
        "issues 为空表示存放位置、权限与类别都符合契约；有 issues 时按每条的 fix 处理，"
        "处理完再调本接口确认归零。凭据文件整体不可读时返回 CREDENTIAL_FILE_INVALID(500)。"
    ),
    "mode": (
        "data 含 mode（固定 normal）、readonly（固定 false）与 repo_url（公开源码仓库）。"
        "本接口恒有返回、不会为空，供前端启动时同步运行状态；本地桌面与自托管实例全部读写功能可用。"
    ),
    "notices": (
        "data.items 是未读提醒（最新在前），每项含 kind（settle=自动结算出了新结果、sync=云同步失败）、"
        "at（epoch 秒）、title、detail、action（跳转页面锚点）；data.unread 与 items 长度一致。"
        "items 为空有两种原因：确实没有新事件，或用户已把该类型的已读位点推到最新——两者都正常。"
        "本接口不联网、不写库；读完用 POST /api/system/notices/{kind}/seen 标记已读。"
    ),
    "mark_seen": (
        "data 是标记后的未读清单（结构同 GET /api/system/notices），msg 说明剩余未读数。"
        "kind 只接受 settle 与 sync，其它取值返回 SYSTEM_NOTICE_KIND_UNKNOWN(404)；"
        "标记后该类型的未读项会从 items 里消失，即使事件仍在。"
        "这里已读的是整类提醒，不能只标记其中一条。"
    ),
    "get_metrics": (
        "返回顶栏全局核心指标（纯本地读取，零假数字）：accuracy、hit_rate、settled_count、hits_count、"
        "pending_count、provider_id、provider_label、is_cloud、metered、credits_remaining、credits_text、"
        "today_credits_used、today_credits_saved、today_cloud_calls、engine_model、engine_configured 与 scheduler_running。"
        "无已结算样本时 accuracy 与 hit_rate 为 null；今日无云端取数时 today_credits_used 为 0。"
    ),
    "get_ai_context": (
        "data 返回供编码 AI 快速接手的非机密运行上下文：app_name、version、repo_root、data_dir、log_dir、"
        "mode、platform（os_family/os_label/arch/is_wsl/is_domestic_os/dsh_binary_supported/recommended_req_file）、"
        "engine_configured、engine_model、llm_base_host（仅域名无路径无密钥）、llm_web_search_enabled、"
        "llm_has_extra_body、primary_datasource、datasource_strategy、runtime_policy_id、runtime_policy_title、"
        "issues（仅 key/level/title/detail）与 ai_docs（公共文档相对路径索引）。接口永不返回任何密钥、令牌或查询串；issues 为空表示本地快速自检全部正常。"
        "编码 AI 排查或二次开发前应先读取 ai_docs.rules 与 ai_docs.code_map，按 platform 与 issues 处理配置后再复查。"
    ),
    "list_docs": (
        "返回离线指南文档目录：data.items 为扁平列表（slug/title/category/source_file/size_bytes），"
        "data.tree 按分类分组，data.total 为总篇数。纯本地读取 README / CHANGELOG / UPGRADING / CONTRIBUTING / ai-docs，不联网。"
    ),
    "get_doc": (
        "返回指定离线指南的 Markdown 正文与标题大纲：data 含 slug、title、category、source_file、"
        "size_bytes、content_md 与 headings（[{level, text, id}]）。slug 不在白名单内返回 SYSTEM_DOC_NOT_FOUND(404)。"
    ),
    "get_scheduler": (
        "返回轻量定时调度中心 5 个任务的配置/运行状态（data.jobs）与最近执行日志（data.logs）。"
        "默认开启 auto_settle 与 auto_backtest（0 Token），默认关闭 auto_backup、miss_reflection（LLM 设日预算上限）与 cloud_prefetch（云端预拉取设每日点数上限）。"
    ),
    "update_scheduler_job": (
        "更新指定调度任务的 enabled 开关或 interval_minutes 间隔，返回更新后的任务卡片。"
        "任务名非法返回 SCHEDULER_JOB_NOT_FOUND(404)，间隔超出 1～10080 分钟返回 SCHEDULER_INTERVAL_INVALID(422)。"
    ),
    "run_scheduler_job": (
        "立即手动触发一次指定调度任务，并把结果与耗时记入 wb_scheduler_logs。"
        "任务名非法返回 SCHEDULER_JOB_NOT_FOUND(404)；任务执行异常会在 data.ok=false 与 data.error 中如实呈现。"
    ),
    "get_legal_consent": (
        "返回首次使用合意协议状态：data 含 accepted（布尔）、current_version、accepted_version、accepted_at 与 license（MIT）。"
        "未确认过时 accepted=false，前端据此仅弹出一次使用协议/隐私声明弹窗；不联网、不含凭据。"
    ),
    "accept_legal_consent": (
        "记录用户已阅读并同意使用协议、隐私声明、MIT 开源许可及使用限制，写入 DATA_DIR/config/legal-consent.json 并返回最新状态。"
        "幂等可重复调用，写入后后续启动不再自动弹窗。"
    ),
    "get_privacy_status": (
        "返回基于本机真实隐私四开关、数据源配置与模型网关计算的数据隐私模式（pure_local / local_with_cloud_data / cloud_sync）、"
        "label、tone、summary、5 项流向明细 items 与远端知识库只读拉取状态 remote_sync。绝不返回任何密钥原文；供顶栏实时标识运行状态。"
    ),
    "get_remote_config": (
        "返回当前已验签缓存的远端运营配置状态：auto_sync_enabled、pubkey_configured、offline、revision、"
        "kb_version、last_checked_at、last_success_at、notices（生效中公告）、features（仅限云端模块）、"
        "version（后台版本提示）、help（推荐文档 slug 列表）与 remote_kb 元数据。"
        "离线或未配置公钥时正常返回状态且本地功能不受影响，不会报错阻断。"
    ),
    "sync_remote_config_now": (
        "立即向球小策站点请求远端公告/开关/版本并做 Ed25519 验签，若云端知识库版本高于本地或显式强制，则联动同步至 data/remote-kb/。"
        "网络不可达或验签未通过时 fail-closed 保留旧缓存并标 data.offline=true，绝不写入未经签名的内容。"
    ),
    "update_remote_config_settings": (
        "切换后台是否自动只读拉取远端签名公告与热更新知识库（写入 wb_settings.remote_auto_sync）。"
        "关闭后定时任务跳过远端配置与知识库拉取，不影响手动点「立即同步」。"
    ),
    "list_remote_docs": (
        "返回官网远程管理中心发布的官方教程与文章目录：data.offline（离线标记）、data.tree（分类目录树）、"
        "data.docs（扁平文章列表，含 featured 置顶标志）、data.featured_slugs 与 data.total。"
        "传 refresh=true 可绕过 5 分钟内存缓存强制刷新；离线或官网不可达时平滑返回 data.offline=true 与空列表/旧缓存，不阻断离线指南。"
    ),
    "get_remote_doc": (
        "按 slug 拉取单篇官网已发布的官方文章详情：data 含 slug、title、badge、read_time、modified、"
        "featured、content_html 与 web_url（官网原文地址）。slug 不存在或非法返回 SYSTEM_REMOTE_DOC_NOT_FOUND(404)，"
        "官网不可达返回 UPSTREAM_UNAVAILABLE(502)；前端渲染 content_html 前应剥离脚本与内联事件。"
    ),
    "list_workspace_files": (
        "返回推演工作区（data/workspace）中可安全浏览的文件列表（按修改时间倒序）：data.root、data.total、"
        "data.categories（按研究产物/情报材料/长期记忆等汇总计数）与 data.items（path/name/category/kind/size_bytes/mtime）。"
        "自动过滤隐藏目录、凭据与工作区外软链接。若需预览正文或下载，用返回的 path 调 GET /api/system/workspace-files/content 或 /download。"
    ),
    "get_workspace_file_content": (
        "读取指定工作区或项目文件的预览数据：data 含 path、abs_path、scope、name、category、kind、"
        "size_bytes、mtime、title、content（文本类最多 2MB，超长设 truncated=true）、headings（Markdown 大纲）与 download_url。"
        "凭据与私有目录返回 WORKSPACE_FILE_FORBIDDEN(403)，目录路径返回 WORKSPACE_FILE_INVALID_PATH(400)，缺失返回 WORKSPACE_FILE_NOT_FOUND(404)。"
    ),
    "download_workspace_file": (
        "下载指定工作区或项目文件（FileResponse 流，不套 JSON 外壳）；默认以 attachment 附件下载，"
        "仅当 inline=1 且为 PNG/JPEG/GIF/WEBP 光栅图片时内联返回，HTML/SVG/脚本等一律强制附件下载以防 XSS。"
        "失败时按统一外壳返回 WORKSPACE_FILE_FORBIDDEN(403) / WORKSPACE_FILE_INVALID_PATH(400) / WORKSPACE_FILE_NOT_FOUND(404)。"
    ),
}
