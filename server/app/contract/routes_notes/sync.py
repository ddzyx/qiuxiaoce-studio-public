"""sync 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "get_status": (
        "返回 data：云同步状态（enabled 隐私开关、e2ee_enabled 是否已设置端到端加密口令、linked 登录态、device_id、本机条目数 counts、"
        "remote_endpoint 云端地址、上次上传/恢复时间与上次错误、自动上传间隔）。"
        "同步范围（scope）：会话、消息、成果、Prompt（不含内置）、工作台设置（仅 default_model）、记忆主题、"
        "工作区文本材料包、用户自建资产（data/user-assets 下文本）、已装插件清单（不含包体与密钥）。"
        "**永不同步**：.env、任何凭据、LLM 配置里的密钥、插件 secrets、引擎家目录 dsh_home（见 excluded）。"
        "enabled=false 表示隐私开关未打开，此时不会向云端发送任何内容——这是默认状态，不是故障。"
        "enabled=true 且 linked=false 时上传/恢复都会被拒，先在「系统设置 → 数据源与账号」登录球小策账号。"
    ),
    "push": (
        "返回 data：{ok, at, revision, bytes, counts, retention}——云端版本号（revision）、载荷字节数与各表条数"
        "（counts 里的 user_assets / plugins 是本批新增范围），retention 是云端保留的版本数。"
        "上传范围：会话 / 消息 / 成果 / Prompt（不含内置）/ 设置（仅默认模型）/ 记忆主题 / 文本材料包 / "
        "用户自建资产 / 已装插件清单；不含任何凭据、壁纸、二进制材料、插件包体与引擎库。"
        "两道前置：sync_enabled 打开（否则 SYNC_CLOUD_DISABLED）、账号已登录（否则 SYNC_AUTH_REQUIRED）；"
        "载荷命中凭据特征会整包拦截（SYNC_PAYLOAD_HAS_SECRET，后端不会自动脱敏后继续上传），原始 6MB / 编码后 8MB 超限返回 "
        "SYNC_PAYLOAD_TOO_LARGE。自动上传默认关闭，本端点只在你显式调用时执行。"
    ),
    "pull": (
        "返回 data：{ok, at, revision, device_id, snapshot_at, counts, applied, local_counts}，applied 是合并明细"
        "（新增/更新/保留/重映射计数，含 user_assets 与 plugins.missing）。restore=false 时只回预览信息、不落库；"
        "rev 指定历史版本（来自 GET /api/sync/snapshots），省略取云端最新。"
        "恢复是原子的：先落 .restore-stage 暂存 → 写 journal → 领域库单事务提交 → 一次性 rename 替换 → 删 journal；"
        "中途中断由启动时的 recover_on_startup 续完或整批回滚。"
        "快照越界/超限会被拒（SYNC_SNAPSHOT_INVALID），内置 Prompt 与内置资产不会被覆盖，"
        "记忆里标着「待确认」的条目在 applied.memory.pending_review 里列出但不会自动执行。"
        "正确顺序是先 POST /api/sync/preview 拿到 revision 与 local_state，确认恢复时回传 expect_revision / expect_state："
        "云端版本或本地数据在预览后变化会返回 SYNC_RESTORE_CONFLICT 且不落库。记忆/材料写前预检失败整体放弃"
        "（SYNC_RESTORE_ABORTED，未写入任何数据）；库已提交但记忆写失败属部分完成（SYNC_RESTORE_PARTIAL）。"
    ),
    "preview": (
        "返回 data：差异预览（sessions/messages/reports/prompts/settings/memory/materials/user_assets/plugins "
        "各组的新增-更新-保留-冲突明细、云端 revision、counts、material_refs 材料引用提示、local_state 本地指纹），"
        "**不写本地任何数据**。user_assets 显示用户资产会新增/更新哪些文件；plugins.missing 列出快照里有、本机没装的插件"
        "（恢复不会自动安装）。确认无误后用返回的 revision 与 local_state 调 POST /api/sync/pull；"
        "云端无快照返回 SYNC_REMOTE_EMPTY；快照不可信（路径越界、超限、结构异常）返回 SYNC_SNAPSHOT_INVALID 且不落库。"
    ),
    "snapshots": (
        "返回 data：{list, total, endpoint}，每项含 rev、device_id、sha256、bytes、counts、created_at，**不含 payload**。"
        "这是云端快照历史（每账号保留最近 10 个，更老的已清理），按 rev 倒序。"
        "要恢复某个历史版本时把 rev 传给 POST /api/sync/pull 或 /api/sync/preview（不传则用最新版）。"
        "列表为空表示当前账号还没上传过快照；云端不可达返回 UPSTREAM_UNAVAILABLE，不是空列表。"
    ),
    "missing_plugins": (
        "返回 data：{revision, in_snapshot, missing, needs_confirmation}——快照里有、本机没装的插件；"
        "每项含 id/name/version/level/source/enabled/needs_confirmation，needs_confirmation=true 表示 L2/L3 "
        "需要用户先确认权限。只比对快照清单与本机登记表，**不安装任何东西、不执行包里代码**。"
        "missing 为空表示本机已装齐（或该快照没带插件清单）；补装用 POST /api/sync/install-missing。"
    ),
    "install_missing": (
        "返回 data：{installed, needs_confirmation, failed}。L1 插件直接补装；L2/L3 只有出现在请求体 confirm 里"
        "（用户逐个确认过权限）才会安装，否则进 needs_confirmation 等确认——不会自动装。"
        "每个插件从商店下载已签名包，安装前仍走摘要与签名校验；单个失败只进 failed 不影响其它插件。"
        "failed 里的原因通常是云端不可达或该插件已下架，不要反复重试。"
    ),
    "get_auto": (
        "返回 data：自动上传调度状态（enabled、interval_minutes、running、next_run_at、last_auto_at、last_skip、eligible）。"
        "自动上传默认关闭（interval_minutes=0）：只有用户在「系统设置 → 备份与同步」显式选定间隔后才启用，届时仍走 push 的同一套校验。"
        "eligible 要求隐私开关打开且账号已登录，任一不满足就空转等待、不联网；本地数据无变化时按指纹跳过并写进 last_skip，"
        "这类跳过不是故障。"
    ),
    "put_auto": (
        "返回 data：调度状态 + 生效的 interval_minutes（写入后 ≤30 秒生效，无需重启后端）。"
        "只接受候选值 0 / 30 / 60 / 180 / 360 / 720 / 1440 分钟，其它值返回 SYNC_AUTO_INTERVAL_INVALID；传 0 即关闭自动上传。"
        "开启后每次自动上传仍会做前置检查与凭据扫描：未开启同步、未登录或载荷含凭据都会失败并记进 last_error，不会静默成功。"
    ),
    "put_passphrase": (
        "返回 data：{e2ee_enabled}（只返回布尔开关状态，绝不回传或记录口令原文）。"
        "设置非空口令（≥6 位）后后续云端上传自动使用 AES-256-GCM 加密，其他设备恢复需填同一口令；传空串可清除并关闭加密。"
        "口令只写本机 B 类凭据文件且不上云，若忘记口令将无法解密历史加密快照。"
    ),
    "run_auto": (
        "返回 data：{ok, skipped, revision, error}——立即执行一次自动上传流程（忽略数据指纹比对，用于验证配置是否可用）。"
        "skipped 非空表示前置条件没满足被跳过（云同步开关未打开 / 未登录），这类跳过不算失败、data 里会有跳过原因。"
        "上传失败时本端点返回 SYNC_TRIGGER_FAILED（detail 是调度层收敛后的原因）；要细分错误码请改调 POST /api/sync/push。"
    ),
    "backup_export": (
        "免登录离线导出 .qxcbackup 压缩流（非 JSON 外壳，Content-Disposition 附件下载），含领域库、判断库、账本库、"
        "本地导入库、本地标准足球库、记忆、材料、用户自建资产与非机密配置；"
        "不含二开工作台会话（data/dev-sessions/）、AI 管家排障会话（data/ops-sessions/）及两者的独立引擎记忆，"
        "严禁带入 .env/credentials.env/auth 等凭据。"
        "导出前经 credential_guard 全量扫描，若文本中命中凭据会返回 SYNC_BACKUP_HAS_SECRET。"
    ),
    "backup_inspect": (
        "上传 .qxcbackup 文件进行只读校验与内容预览，不修改本机任何文件；返回 data 含 valid、version、created_at、"
        "device_id、file_count、total_bytes、sha256、counts 与 entries 清单。"
        "压缩包损坏/清单不符返回 SYNC_BACKUP_INVALID，路径穿越/软链返回 SYNC_BACKUP_UNSAFE，含凭据返回 SYNC_BACKUP_HAS_SECRET。"
    ),
    "backup_restore": (
        "上传 .qxcbackup 执行原子恢复：先校验完整性与凭据，再暂存做 SQLite PRAGMA integrity_check 并保留回滚备份，"
        "全部通过后逐项 os.replace 落位（不覆盖本机凭据文件）。返回 restored_files、counts 与 restored_at。"
        "建议先调 POST /api/sync/backup/inspect 预览后再调本接口；落位异常会自动回滚并返回 SYNC_BACKUP_RESTORE_FAILED。"
    ),
    "backup_local_list": (
        "列出本机 data/backups 目录下由调度器或导出保留的本地滚动 .qxcbackup 文件列表（按时间倒序），"
        "data.items 每项含 filename、size、created_at、device_id 与 counts。从未开启滚动备份时 items 为空数组，属正常。"
    ),
}
