"""data 模块错误码（登记规则见 contract/errors.py 文件头）。

两类失败严格区分：数据服务进程不可达/超时（503，可重试），与查询被数据服务拒绝或执行失败
（400，只有改参数才可能成功）。混用会让调用方在服务没起时反复调参数、或在参数错时反复重试。
"""
from ..spec import e

CODES = {
    "DATA_SERVICE_UNAVAILABLE": e(
        503, "本地足球数据服务不可用",
        "本机 8601 数据服务（mcp-football）未启动、正在重启或调用超时：{detail}。"
        "它是独立进程，后端与它解耦，会话、材料、复盘归档等本地功能不受影响。",
        "启动或重启数据服务（仓库根执行 python mcp-football/server.py，端口 8601），"
        "再调 GET /api/system/checks?depth=deep 确认「数据服务」项为 ok 后重试。",
        True),
    "DATA_QUERY_FAILED": e(
        400, "数据查询失败",
        "数据服务已连通，但本次 {tool} 查询返回错误：{detail}。常见原因是参数指向不存在的数据"
        "（fixture_id/team_id 不是从检索接口取到的真实 ID）、当前数据源不含该赛季或该赛事，"
        "或请求了数据源不提供的字段。",
        "先用 GET /api/data/teams/search 与 /api/data/leagues/search 取真实 ID 再查；"
        "演示数据源仅含虚构 2025/26 赛季示例赛程（64 场比赛，日期 2025-09～2026-05），查当前赛季得到空结果属正常；参数确认无误仍报错时"
        "查看 8601 服务日志，不要原样重复重试。"),

    # ---- 数据工具（MCP）给出的稳定错误类型，原样作为接口错误码对外 ----
    "ENTITY_NOT_FOUND": e(
        404, "查询的球队/联赛/比赛不存在",
        "{tool} 按 ID 未找到对应实体：{detail}。ID 不是从检索接口拿到的，或当前数据源不收录该实体。",
        "先用 GET /api/data/teams/search 或 /api/data/leagues/search 取 canonical ID 再查；禁止凭记忆构造 ID。"),
    "INVALID_DATE": e(
        400, "日期格式不合法",
        "{tool} 需要北京时间 YYYY-MM-DD 格式的日期：{detail}。",
        "把日期改成 YYYY-MM-DD（例如 2025-05-18）后重发。"),
    "INVALID_ARGUMENT": e(
        400, "查询参数不合法",
        "{tool} 拒绝了参数：{detail}。",
        "按 msg 修正参数；参数取值范围见 ai-docs《参考--接口与错误码速查》。"),
    "CLOUD_ONLY": e(
        409, "该数据只在开放平台数据源提供",
        "{tool} 依赖开放平台数据（如单场全景数据包），当前数据源是演示数据：{detail}。",
        "如需该数据，在「系统设置 → 数据源与账号」登录并切换到开放平台（按点数计费）；否则改用基础赛程/交锋/近况接口。"),
    "CAPABILITY_UNSUPPORTED": e(
        409, "当前启用的数据源不提供该能力",
        "{tool} 依赖的数据能力不在当前启用的数据源里（例如单场全景包只有球小策云端提供、"
        "指数变动序列只有开放平台提供）：{detail}。",
        "到「系统设置 → 数据源与账号」启用支持该能力的数据源（如球小策云端）后重试；"
        "或改用基础工具组合（get_fixture + 赛程 + 近况 + 交锋）自行拼装，禁止编造缺失的区块。"),
    "DATASOURCE_NOT_ENABLED": e(
        503, "没有可用的数据源",
        "当前一个数据源都没启用，或启用的数据源插件都不可用（目录缺失/被停用/启动失败）：{detail}。",
        "到「系统设置 → 数据源与账号」启用至少一个数据源（演示数据 / 本地导入 / 球小策云端）后重试；"
        "启用后仍报错就调 GET /api/data/sources 看每个源的 state 与 reason。"),
    "DATASOURCE_SOURCE_UNKNOWN": e(
        400, "ID 前缀没有对应的数据源",
        "{tool} 的入参 ID 带着 `<前缀>:`，但没有任何启用的数据源声明这个前缀：{detail}。"
        "不同数据源的 ID 不能混用（demo:42 与 local:88 是两支不同的实体引用）。",
        "用 search_teams / list_fixtures 重新取当前数据源的带前缀 ID；跨源同一实体先到"
        "「数据视图」建关联（POST /api/data/entity-links）后再引用。"),
    "DATASOURCE_PLUGIN_FAULTED": e(
        503, "数据源插件已标记故障",
        "{tool} 所依赖的数据源插件在 1 分钟内反复崩溃超过 3 次，门面已停止自动重启：{detail}。",
        "到「系统设置 → 数据源与账号」查看该源状态与「系统设置 → 系统自检」；修好或重装该插件后重试，"
        "期间可到「系统设置 → 数据源与账号」临时改用其他源。"),
    "DATASOURCE_UNAVAILABLE": e(
        503, "数据源插件不可用",
        "{tool} 调用数据源插件失败（进程未启动、超时、协议错误或内部异常）：{detail}。",
        "稍等重试一次；仍失败就到「插件」页查看该插件日志（data/plugins/<id>/logs），"
        "或到「系统设置 → 数据源与账号」改用其他源。", True),
    "DATASOURCE_DATA_BROKEN": e(
        503, "数据源自身的数据不可读",
        "数据源插件的数据文件缺失或损坏（如内置演示数据包未打包、本地导入库被删）：{detail}。",
        "内置演示源：重新获取发行包恢复 engine-assets/data-pack/football_demo.db；"
        "本地导入源：到「数据 · 数据导入」重新导入。修复后重试，不要改用训练知识补数据。"),
    "CLOUD_KEY_MISSING": e(
        409, "未配置开放平台数据密钥",
        "当前数据源为开放平台，但本机没有数据密钥：{detail}。不会自动回退演示数据。",
        "在「系统设置 → 数据源与账号」登录球小策账号后领取密钥；或切回演示数据源。"),
    "CLOUD_KEY_INVALID": e(
        401, "开放平台数据密钥无效",
        "开放平台拒绝了本机的数据密钥（已失效或被重置）：{detail}。",
        "在「系统设置 → 数据源与账号」重新领取密钥后重试。"),
    "CLOUD_QUOTA_EXCEEDED": e(
        402, "开放平台点数不足",
        "本次查询需要消耗点数，但账号余额不足：{detail}。",
        "在球小策官网为账号充值点数，或切回演示数据源；不要循环重试。"),
    "CLOUD_RATE_LIMITED": e(
        429, "开放平台请求过于频繁",
        "开放平台对本账号限流：{detail}。",
        "降低调用频率，等待 60 秒后再查；批量研究时合并查询。", True),
    "CLOUD_UNREACHABLE": e(
        502, "开放平台不可达",
        "连接开放平台失败或超时：{detail}。",
        "检查网络后重试；离线时切回演示数据源继续研究。", True),
    "CLOUD_REJECTED": e(
        502, "开放平台拒绝了请求",
        "开放平台返回错误：{detail}。",
        "按 msg 调整参数；若持续出现，把 request_id 交给维护者。"),
    "MATCH_PACK_MISSING": e(
        404, "该场比赛暂无全景数据包",
        "开放平台尚未为这场比赛生成全景数据包：{detail}。赛前较早时间或冷门赛事常见。",
        "改用单场详情、伤停、阵容、交锋等分项接口；禁止凭训练知识补全全景数据。"),

    "FIXTURE_ALREADY_FINISHED": e(
        409, "比赛已完赛，不能冻结赛前判断",
        "冻结判断只允许在开赛前进行；对已完赛比赛冻结等于数据穿越，判断库拒绝：{detail}。",
        "只对未开赛的比赛冻结；复盘已完赛比赛请调 GET /api/review/judgments/review。"),
    "FIXTURE_KICKED_OFF": e(
        409, "比赛已开赛，不能冻结赛前判断",
        "比赛已开始，赛前判断窗口已关闭：{detail}。",
        "改为对下一场未开赛比赛冻结；本场只能在赛后复盘。"),
    "JUDGMENT_NOT_FOUND": e(
        404, "判断记录不存在",
        "按 ID 未找到判断：{detail}。",
        "先调 GET /api/review/judgments 取真实判断 ID。"),
    "JUDGMENT_NOT_ACTIVE": e(
        409, "判断不是活跃状态",
        "该判断已被修订替代、已撤回或已结算，不能再修改或撤回：{detail}。",
        "调 GET /api/review/judgments 查看版本链，对最新活跃版本操作。"),
    "JUDGMENT_ALREADY_SETTLED": e(
        409, "判断已结算，不能修改",
        "已结算的判断冻结了结论用于统计命中率，禁止修改：{detail}。",
        "对新比赛冻结新判断；已结算结果在复盘统计里查看。"),
    "NO_CHANGES": e(
        400, "没有提供任何修改字段",
        "修订判断至少要改一个字段（direction/note/line/confidence）：{detail}。",
        "在请求体里给出要修改的字段后重发。"),
    "LEDGER_DB_MISSING": e(
        404, "用量账本尚未生成",
        "本机还没有用量账本数据库，通常是还没跑过研究会话：{detail}。",
        "先完成一次研究会话，账本会在采集后自动生成；为空不是故障。"),
    "ENTITY_LINK_INVALID": e(
        400, "跨源关联参数不合法",
        "手工关联要求两侧 ID 都带 `<数据源前缀>:`（如 demo:42 与 local:88），且不能是同一个 ID：{detail}。",
        "用 search_teams 分别在各数据源取到带前缀 ID 后重新提交。"),
    "ENTITY_LINK_EXISTS": e(
        409, "该跨源关联已存在",
        "同一对实体只能有一条手工关联记录：{detail}。",
        "先调 GET /api/data/entity-links 查现有映射；要改备注就删除后重建。"),
    "ENTITY_LINK_NOT_FOUND": e(
        404, "跨源关联不存在",
        "按 id 未找到这条关联记录：{detail}。",
        "先调 GET /api/data/entity-links 取真实 id 再删除。"),

    "LEDGER_UNAVAILABLE": e(
        503, "用量账本不可用",
        "账本数据库无法读取：{detail}。",
        "确认数据目录可读写后重启后端；研究功能不受影响。", True),
    "CACHE_POLICY_INVALID": e(
        422, "缓存策略参数不合法",
        "更新本地标准库缓存频率或清理缓存时参数不合法：{detail}。",
        "先调 GET /api/data/cache/overview 查看合法 data_type，并传入 0～525600 之间的整数分钟数后重试。"),
    "PREFETCH_CONFIG_INVALID": e(
        422, "订阅预拉取配置不合法",
        "保存云端数据订阅式定时预拉取配置失败：{detail}。",
        "检查 daily_time 是否为 HH:MM、prematch_lead_hours 在 1～12、daily_credit_limit 在 0～50000 之间后重发。"),
}
