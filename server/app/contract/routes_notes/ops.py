"""ops（内置 AI 管家）路由模块各端点的成功说明（键=端点函数名；文案三段式）。"""

NOTES = {
    "get_ops_status": (
        "返回内置 AI 管家的总览状态：mode（auto_fix 或 confirm）、auto_snapshot、engine_configured、engine_model、"
        "rescue_url（独立应急救援页地址）、kb（内置与本机知识库篇数）、snapshot_count 与 dsh 版本概要。"
        "模型未配置时 engine_configured=false；此时界面应提示先配置密钥或改用「外部 AI 兜底」。"
    ),
    "update_ops_settings": (
        "更新 AI 管家执行模式偏好：mode 支持 auto_fix（默认直接自动修复）与 confirm（仅排查先给方案），"
        "auto_snapshot 控制发消息前是否自动创建源码快照。不合法取值返回 VALIDATION_FAILED 或 BAD_REQUEST。"
    ),
    "list_sessions": (
        "列出 AI 管家独立运维会话（最新在前，含 id/title/mode/message_count/updated_at），"
        "存储在 DATA_DIR/ops-sessions/ 下，不依赖领域库 workbench.db；首次使用为空列表。"
    ),
    "create_session": (
        "创建一条新的 AI 管家运维会话，返回完整会话对象（含 id 与 mode）。"
        "创建时只落元数据文件，不立即拉起 dsh 子进程；发消息时才按需拉起。"
    ),
    "get_session": (
        "获取指定 AI 管家会话的完整消息记录（含思考过程、工具调用时间线与关联改前快照 ID）。"
        "会话 ID 不存在时返回 OPS_SESSION_NOT_FOUND(404)。"
    ),
    "remove_session": (
        "删除一条 AI 管家历史会话文件，返回 deleted=true。会话不存在时返回 OPS_SESSION_NOT_FOUND(404)；"
        "删除仅清理本条对话记录，不会回滚或影响已经修改的项目代码。"
    ),
    "stop_session": (
        "立即中止指定 AI 管家会话当前正在运行的 dsh 子进程，返回 stopped=true。"
        "即使当前会话已空闲也会幂等返回成功，不会影响足球推演区会话或其余运维会话。"
    ),
    "send_message": (
        "向指定 AI 管家会话发送指令并返回 text/event-stream 流式事件（依次推送 notification 改前快照、"
        "reasoning_delta 思考过程、tool_call 工具调用、text_delta 正文与 done 汇总；异常返回 SSE error 帧）。"
        "默认按 auto_fix 自动修复模式执行（改前自动打快照），也可传 mode='confirm' 仅做只读排查与给方案。"
    ),
    "list_kb": (
        "列出本机补充（data/user-assets/support-kb/，可编辑）、云端签名热更（data/remote-kb/，只读）与官方内置（engine-assets/support-kb/，只读）"
        "三层排障知识库（支持按关键词 q 过滤）及 remote_meta 版本摘要；AI 管家每轮启动按 user > remote > official 优先级加载。"
    ),
    "sync_remote_kb": (
        "手动立即从球小策远端拉取并用 Ed25519 验签更新 AI 管家排障知识库包到 DATA_DIR/remote-kb/，返回 sync 结果与最新三层 kb 列表。"
        "断网、503 或验签未通过时自动保留本地已有知识库不覆写，不报错阻断界面。"
    ),
    "read_kb": (
        "按分区（user、remote 或 official）与安全文件名读取单篇排障知识库 Markdown 全文。"
        "路径含越权字符返回 OPS_KB_INVALID(400)，文档不存在返回 OPS_KB_NOT_FOUND(404)。"
    ),
    "save_user_kb": (
        "新建或覆盖本机补充知识库文档（仅允许写入 user 分区 .md 文件，官方内置只读库不可改写）。"
        "保存后返回文档最新内容，AI 管家将在下一轮对话自动加载最新知识库。"
    ),
    "delete_user_kb": (
        "删除指定的本机补充知识库文档（仅限 user 分区），返回 deleted=true。"
        "文档不存在返回 OPS_KB_NOT_FOUND(404)；禁止删除 official 分区内置知识库。"
    ),
    "list_snapshots": (
        "列出 DATA_DIR/ops-backups/ 下保存的受控源码快照（最新在前，不含 .env 与用户数据目录）。"
        "每次 AI 管家自动修复前均会自动生成一条快照，方便随时一键还原。"
    ),
    "create_snapshot_endpoint": (
        "立即手动为受控源码目录创建一份恢复快照，返回新快照元数据（含 id 与 file_count）。"
        "快照永远跳过 .env*、credentials.env、data/ 与 node_modules，不含任何密钥。"
    ),
    "rollback_snapshot_endpoint": (
        "将受控源码树精准回滚到指定快照（自动先做一次回滚前保护快照，还原修改/删除文件并清理新增源码文件）。"
        "快照不存在返回 OPS_SNAPSHOT_NOT_FOUND(404)；绝不修改或覆盖任何 .env 凭据文件。"
    ),
    "get_dsh_version": (
        "返回当前已安装的 deepseek-harness 版本、requirements.txt 钉死稳定版及 PyPI 官方最新可用版本状态。"
        "传 check_pypi=true 或 force=true 可联网实时刷新（离线或超时会降级标注 pypi_offline，不报错）。"
    ),
    "upgrade_dsh_endpoint": (
        "对目标 dsh 版本执行「隔离沙箱预检（E6 兼容门禁）+ 可选实际升级 + 失败自动回滚」。"
        "若 dry_run=true 仅做沙箱兼容评估不改动主环境；若门禁拦截到破坏性更新返回结果 blocked=true 且主环境零修改。"
    ),
    "rollback_dsh_endpoint": (
        "把主运行环境里的 deepseek-harness-sdk 与 runtime-bin 一键恢复到 server/requirements.txt 钉死的稳定版本，"
        "并在恢复后自动跑一次兼容门禁校验，返回 ok 与最新版本号。"
    ),
}
