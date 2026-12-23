"""sync 模块错误码（登记规则见 contract/errors.py 文件头）。

云同步的失败分成三层：
1. 前置条件（隐私开关未开、未登录）——调用方能自己修，401/409；
2. 载荷与快照（含凭据被拦、体积超限、快照损坏/版本不支持）——内容问题，4xx/502；
3. 远端与落库（云端拒绝、恢复冲突、恢复中止/部分完成）——502/409/500。
同步范围固定：会话、消息、成果、Prompt、工作台设置（仅默认模型）、记忆主题与文本材料包；
不含凭据、壁纸、二进制材料与引擎库。
"""
from ..spec import e

CODES = {
    "SYNC_CLOUD_DISABLED": e(
        409, "{detail}",
        "云同步是显式行为：只有「系统设置 → 备份与同步」里的「云端同步」开关打开（sync_enabled=true）才允许上传与恢复，"
        "默认关闭；关闭状态下后端不会向云端发送任何内容。自动上传默认也是关的，只有用户显式选定间隔后才启用。",
        "在「系统设置 → 备份与同步」打开「云端同步」开关后重试；不确定当前状态时先看 GET /api/sync/status 的 "
        "enabled 与 GET /api/sync/auto 的 interval_minutes（0 = 自动上传关闭）。"),
    "SYNC_AUTH_REQUIRED": e(
        401, "同步需要先登录球小策账号：{detail}",
        "云端快照按账号隔离保存，上传与恢复都要带工作台授权令牌（X-ABV2-Token）。未登录、退出登录或刷新令牌被拒"
        "（auth_status 不是 linked）都不满足前置条件；本机只保留可刷新的令牌，不留密码。",
        "在「系统设置 → 数据源与账号」用球小策账号登录后重试；GET /api/sync/status 的 linked 字段可确认登录态，"
        "令牌损坏时按 msg 重新登录（不要手改令牌文件）。"),
    "SYNC_PAYLOAD_HAS_SECRET": e(
        422, "{detail}",
        "上传前对整包快照做两道扫描：高置信密钥特征（sk- / ghp_ / AKIA / 私钥头 / JWT），以及本机 A/B/C/D "
        "四类凭据文件里的真实值。命中即整包拒绝，且不会自动脱敏后继续上传——脱敏后仍可能残留的片段一旦"
        "进了云端就收不回来。同步范围本身不含凭据文件，命中说明凭据被粘贴进了会同步的正文。",
        "在本机移除敏感内容后再上传：检查会话与消息正文、成果、Prompt、记忆文件、工作区 materials/ 下的文本，"
        "把密钥/令牌/连接串删掉或换成占位符。凭据只应放在 server/.env 或 config/credentials.env，"
        "不要贴在会同步的文本里；也不要为此关掉同步或绕过检查。"),
    "SYNC_PAYLOAD_TOO_LARGE": e(
        413, "{detail}",
        "快照体积上限：原始 JSON 6MB、编码（gzip+base64）后 8MB；分项上限：单篇记忆 256KB、记忆合计 1MB、"
        "单篇文本材料 256KB、材料合计 2MB。超限的记忆与材料会被跳过并在结果里计数，整体超限则直接拒绝上传。",
        "先清理会话或精简记忆/材料再上传；跳过的文件明细见 push 返回的 counts 与本地记忆目录，"
        "不要靠删库或截断内容凑体积。"),
    "SYNC_SNAPSHOT_INVALID": e(
        502, "{detail}",
        "云端那份快照解不开或不可信：base64/gzip 解码失败、解压后超过 6MB、sha256 与信封不符、"
        "快照版本不在 1~2；或恢复前的结构校验没过——用户资产相对路径越界（含 ..、绝对路径、盘符、"
        "非 skills/agents 前缀）、单篇超 256KB、合计超 5MB、条目结构不对。"
        "校验和与体积/路径防线用来挡传输截断、压缩炸弹与构造过的恶意快照，不会降级放行。",
        "先重跑 POST /api/sync/preview 确认是否偶发；持续失败说明这份快照本身有问题，"
        "在源设备重新 POST /api/sync/push 覆盖它，本地无法修好远端数据。"
        "不要为了恢复成功手工改 payload 或放宽检查。",
        True),
    "SYNC_REMOTE_EMPTY": e(
        404, "{detail}",
        "云同步按账号存快照，当前账号在云端一条都没有（首次使用，或云端已清理），因此没有可恢复的内容。",
        "先在任意一台设备打开云同步并 POST /api/sync/push 上传一次，再回来 preview / pull。"),
    "SYNC_REMOTE_REJECTED": e(
        502, "{detail}",
        "云同步服务端接口返回了非 200：插件未部署、网关白名单未放行该账号、"
        "令牌被判无效或云端拒收体积。远端错误正文不可信，服务端只回状态码、不复述响应体。",
        "确认网络可达且已登录后重试一次；若持续 404/403，属于云端插件未部署或账号未放行这类服务端配置问题，"
        "改本机配置没有用。",
        True),
    "SYNC_RESTORE_CONFLICT": e(
        409, "{detail}",
        "恢复要带预览时返回的 expect_revision（云端版本号）与 expect_state（本地数据指纹），"
        "两者任一与当前不符就拒绝落库——避免「看到的是 A 版、写进去的是 B 版」，也避免把预览后本地新产生的数据覆盖掉。",
        "重新调 POST /api/sync/preview 比对差异，确认后带着新的 revision 与 local_state 调 "
        "POST /api/sync/pull；不要手工拼这两个值。"),
    "SYNC_RESTORE_ABORTED": e(
        422, "{detail}",
        "落库前先做写前预检（记忆、材料、用户资产三项都在内）：目标路径是软链接、越出各自的根目录、"
        "文件或目录不可写、材料包非文本/超限/越界，任一命中就整体放弃——暂存区与现场一个字节都不改（all-or-nothing）。"
        "内置资产与内置 Prompt 不参与覆盖：用户资产只写 data/user-assets，内置 Prompt 行撞号即跳过。",
        "按 msg 修掉本机文件问题（软链接、权限、同名越界文件）后重新恢复；"
        "不要手工往 workspace/memory、workspace/materials 或 user-assets 里塞文件绕过预检。"),
    "SYNC_RESTORE_PARTIAL": e(
        500, "{detail}",
        "领域库那笔事务已提交，但把暂存文件替换到最终位置时中断（磁盘满、文件被占用、进程被杀）："
        "库里是恢复后的新数据，部分文件还没落位，属于部分完成状态。恢复 journal（data/.restore-journal.json）"
        "会保留下来，启动时由 recover_on_startup 依据 sync_restore_id 续完剩余替换；库未提交的残留则整批回滚。",
        "重启 Studio（触发启动自愈）或重试一次 POST /api/sync/pull 即可补齐；"
        "重复失败把 request_id 交给维护者，不要手工删 data/.restore-journal.json 或改库。",
        True),
    "SYNC_AUTO_INTERVAL_INVALID": e(
        422, "{detail}",
        "自动上传间隔只接受候选值 0 / 30 / 60 / 180 / 360 / 720 / 1440 分钟（0 = 关闭），"
        "其它取值会让实际行为与用户预期不符，因此直接拒绝。自动上传默认关闭，是隐私开关之外的独立可选项。",
        "用候选值之一重发 PUT /api/sync/auto；要关闭自动上传传 interval_minutes=0。"),
    "SYNC_TRIGGER_FAILED": e(
        502, "手动触发自动上传失败：{detail}",
        "POST /api/sync/auto/run 复用自动上传流程（不做数据指纹跳过），失败原因来自整条上传链：未开启同步、"
        "未登录、载荷含凭据或云端拒绝；调度层把原因收敛成一句话返回，因此这里拿不到细分类型。",
        "改调 POST /api/sync/push，它会返回细分错误码（SYNC_CLOUD_DISABLED / SYNC_AUTH_REQUIRED / "
        "SYNC_PAYLOAD_HAS_SECRET / SYNC_PAYLOAD_TOO_LARGE / SYNC_REMOTE_REJECTED），按那个错误的 fix 处理。",
        True),
    "SYNC_BACKUP_HAS_SECRET": e(
        422, "{detail}",
        "离线备份导出或校验阶段命中了高置信凭据特征或本机 A/B/C/D 凭据值，或备份包内含 .env / credentials.env / auth 目录。"
        ".qxcbackup 严禁携带任何密钥与登录令牌，系统已整包拦截。",
        "移除会话/材料/提示词/自建资产中的密钥明文后重新导出，或换用不包含敏感文件的合法 .qxcbackup。"),
    "SYNC_BACKUP_TOO_LARGE": e(
        413, "{detail}",
        "上传的 .qxcbackup 压缩体积（上限 100MB）、解压体积（上限 256MB）或条目数（上限 5000）超出安全边界。",
        "精简工作区材料或确认上传文件确实是由球小策 Studio 导出的 .qxcbackup 后重试。"),
    "SYNC_BACKUP_UNSAFE": e(
        422, "{detail}",
        "备份包内包含符号链接、.. 路径穿越、绝对路径、盘符或目标位置存在软链接，属于高危压缩包特征，已拒绝。",
        "只恢复由本程序导出的原始 .qxcbackup 文件，不要手工修改或重打包归档内的路径。"),
    "SYNC_BACKUP_INVALID": e(
        422, "{detail}",
        "上传文件为空、ZIP 损坏、缺少 manifest.json、版本不匹配、文件 SHA256 校验不符或内含损坏的 SQLite 数据库。",
        "重新调用 GET /api/sync/backup/export 生成完整备份，或换用另一份完好的 .qxcbackup 后先调 inspect 校验。"),
    "SYNC_BACKUP_RESTORE_FAILED": e(
        500, "{detail}",
        "原子落位阶段发生文件系统错误，系统已自动回滚到恢复前的文件状态。",
        "检查数据目录磁盘空间与文件占用（关闭外部打开的数据库工具）后重试 POST /api/sync/backup/restore。",
        True),
    "SYNC_PASSPHRASE_REQUIRED": e(
        422, "{detail}",
        "该云端快照启用了客户端端到端加密（AES-256-GCM），加密口令只存本机 B 类凭据文件，云端与账号均不保存口令。"
        "当前本机未填写加密口令，因此无法解密预览或恢复这份快照。",
        "先在「系统设置 → 备份与同步」填写同一端到端加密口令（或调 PUT /api/sync/passphrase），再重新 preview / pull。"),
    "SYNC_PASSPHRASE_INVALID": e(
        422, "{detail}",
        "本机当前设置的端到端加密口令与这份云端快照加密时使用的口令不一致，AES-GCM 认证标签校验失败。",
        "在「系统设置 → 备份与同步」核对并填入加密时使用的原口令（PUT /api/sync/passphrase）后重试。"),
    "SYNC_PASSPHRASE_WEAK": e(
        422, "{detail}",
        "端到端加密口令用于派生 AES-256-GCM 密钥，非空时至少需要 6 位字符；传空串表示清除口令并关闭加密。",
        "传入至少 6 位的口令后重发 PUT /api/sync/passphrase，或传空串关闭端到端加密。"),
}
