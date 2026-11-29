"""dev（二次开发工作台）路由模块各端点的成功说明（键=端点函数名；文案三段式）。"""

NOTES = {
    "get_dev_status": (
        "返回二次开发工作台总览状态：mode（默认 plan_first 先出方案，可选 auto_edit）、auto_snapshot、engine_configured、"
        "engine_model、git_branch（当前 Git 分支名，非 Git 目录为空串）、rescue_url、baseline（初始置顶基线）、snapshot_count 与 running_session_ids。"
        "模型未配置时 engine_configured=false；此时应引导先配置大模型密钥或使用指南页外部 AI 指令。"
    ),
    "update_dev_settings": (
        "更新二开工作台全局默认配置：mode 支持 plan_first（先出方案再动手）与 auto_edit（直接开发），"
        "auto_snapshot 控制是否自动保存初始基线与轮次前源码快照。不合法参数返回 VALIDATION_FAILED 或 BAD_REQUEST。"
    ),
    "list_dev_presets": (
        "列出全部二次开发预设与规则注入选项，包含 role_presets（内置 4 套+用户自定义角色预设）、rule_templates（用户自定义多份规则模板）"
        "与 rule_packs（5 套官方内置专题规则包）。首次未自建时 rule_templates 为空列表，可调用 POST /api/dev/presets 新增。"
    ),
    "create_dev_preset": (
        "新建一条用户自定义角色预设（kind=role）或自定义规则模板（kind=rule），持久落盘到 DATA_DIR/user-assets/dev-presets.json（软件升级不覆盖）。"
        "缺少名称或正文时返回 DEV_PRESET_INVALID(400)；创建成功后可在任意二开会话直接勾选注入。"
    ),
    "update_dev_preset": (
        "修改指定 ID 的用户自定义角色预设或规则模板，返回最新对象。内置官方预设为只读，尝试修改会返回 DEV_PRESET_READONLY(400)；"
        "预设不存在返回 DEV_PRESET_NOT_FOUND(404)。修改后已关联会话将在下一轮自动刷新注入。"
    ),
    "delete_dev_preset": (
        "删除指定 ID 的用户自定义角色预设或规则模板，返回 deleted=true。内置官方预设不可删除（返回 DEV_PRESET_READONLY）；"
        "预设不存在返回 DEV_PRESET_NOT_FOUND(404)。"
    ),
    "preview_dev_prompt": (
        "按传入的 mode、role_preset_id、rule_pack_ids 与 custom_rule_ids 实时拼装系统注入全文，返回 text、char_count 与 fingerprint。"
        "用于在发送前透明核对最终注入到引擎 system prompt 的完整内容；不修改任何会话文件。"
    ),
    "list_dev_sessions": (
        "列出所有二次开发独立会话（置顶优先，其后按更新时间倒序），每条附带 running（是否正在后台运行）、mode、role_preset_id、"
        "rule_pack_ids、custom_rule_ids、pinned 与 archived 字段。数据存储在 DATA_DIR/dev-sessions/，与足球推演数据库完全隔离。"
    ),
    "search_dev_sessions": (
        "按关键词 q 检索二开会话标题与消息正文，返回命中的 session_id、title 与上下文片段 hits。"
        "关键词为空时返回空列表；不会触发大模型或消耗任何额度。"
    ),
    "create_dev_session": (
        "创建一条新的二开独立会话（默认模式为 plan_first 先出方案再动手，默认角色为 architect），支持同时指定初始角色预设与规则包。"
        "创建时只保存会话元数据，不立即拉起 dsh 子进程；发送消息时才按需拉起。"
    ),
    "get_dev_session": (
        "读取指定二开会话的完整消息记录（含思考过程、工具调用轨迹与改前快照 ID）以及实时运行状态 running。"
        "会话不存在时返回 DEV_SESSION_NOT_FOUND(404)；若 running=true，前端可接着调用 /stream 续传实时进度。"
    ),
    "patch_dev_session": (
        "更新二开会话的标题、置顶（pinned）、归档（archived）、执行模式（mode）、主角色预设（role_preset_id）或勾选的规则包/自定义规则。"
        "会话不存在返回 DEV_SESSION_NOT_FOUND(404)；修改规则或模式后，二开引擎会在下一轮自动应用新注入内容。"
    ),
    "remove_dev_session": (
        "删除指定二开会话及其消息记录；若该会话正在运行会先请求中止底层引擎，返回 deleted=true。"
        "删除会话不会回滚或影响已经修改的项目源码文件。"
    ),
    "send_dev_message": (
        "向指定二开会话发送消息并返回 text/event-stream 流式事件（带自增 seq，支持断线与切会话后 via /stream 续传），"
        "后台任务与 HTTP 连接解耦；若同会话已有未结束运行返回 DEV_SESSION_BUSY(409)。流内自动完成源码快照锁定与凭据脱敏。"
    ),
    "stream_dev_session": (
        "二开会话断线重连端点：按 last_seq 或 Last-Event-ID 重放当前运行中的全部增量与事件并续传实时 SSE 流。"
        "若当前会话已结束或服务重启过，返回 DEV_NO_ACTIVE_RUN(409)，前端应回退 GET /api/dev/sessions/{session_id} 读取历史。"
    ),
    "inject_dev_message": (
        "向正在运行中的二开会话中途插入一条补充指令，不打断当前引擎推理与代码修改，同时落盘用户消息并广播 user_injected 事件。"
        "仅当会话处于 running=true 状态时可用，空闲会话调用返回 DEV_NO_ACTIVE_RUN(409)。"
    ),
    "stop_dev_session": (
        "立即中止指定二开会话正在运行的底层 dsh 引擎子进程，返回 stopped=true。"
        "对已空闲的会话调用也会幂等返回成功，不会影响推演区或 AI 管家会话。"
    ),
    "list_recovery_snapshots": (
        "获取二次开发可用的源码恢复快照清单，并自动锁定返回永久置顶的初始源码基线（baseline）、最近一次轮次快照（latest_turn）、"
        "全部时间轴快照列表 snapshots 及应急救援台地址 rescue_url。所有快照均自动排除 .env* 与 data/ 用户数据目录。"
    ),
    "create_recovery_baseline": (
        "立即将当前受控源码树与构建产物保存为一份永久置顶的安全基线快照（pinned=true），不会受普通快照数量上限淘汰。"
        "建议每次改好一个阶段性功能后手动打一份基线，方便后续放心继续试错。"
    ),
    "rollback_recovery": (
        "执行一键恢复：可传精确 snapshot_id，或传 target='latest'（撤销最近一次改动）/ target='baseline'（回到初始安全基线）。"
        "回滚前会自动创建保护现场快照，恢复后返回 affected_scopes、needs_refresh（需刷新页面）与 needs_restart（需重启后端服务），绝不触碰 data/ 与密钥。"
    ),
    "restart_server_after_recovery": (
        "当一键恢复涉及后端 Python 或 MCP 文件时，拉起独立进程重新启动主服务 entry.py 以加载回滚后的后端代码。"
        "拉起后当前连接会短暂断开重连，前端应在 2~3 秒后轮询 /api/health 并自动刷新页面。"
    ),
}
