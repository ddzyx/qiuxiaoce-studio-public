"""data 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "list_fixtures": (
        "按北京时间日期查赛程，data 为赛程数组（元素含 fixture_id/league_id/联赛与球队名/"
        "kickoff_ts/timestamp/status/status_short/比分等，具体字段以当前数据源为准）。"
        "fixture_id、league_id、team_id 一律是带数据源前缀的字符串（如 demo:1378226 / demo:135 / "
        "demo:895），跨源 ID 不通用。空数组表示该日期在当前数据源没有比赛——演示源只含 2020/21～2025/26 赛季 "
        "赛季，查当前日期必然为空，这不是故障。后续一切查询与判断都以 data[].fixture_id 为键，"
        "名称只用于展示。"
    ),
    "get_fixture": (
        "单场详情（data 含 fixture_id/status/status_short/比分/半场/场馆/竞彩编号等，字段以数据源为准）。"
        "fixture_id 必须是带数据源前缀的字符串（如 demo:1544371），裸整数或别的源前缀会返回 "
        "INVALID_ARGUMENT / DATASOURCE_SOURCE_UNKNOWN；不存在返回 ENTITY_NOT_FOUND。"
        "正确 ID 来自 GET /api/data/fixtures 或 /api/data/teams/{id}/recent。"
        "未开赛或数据源缺该场时比分为空，禁止用训练知识补全比分。"
    ),
    "search_teams": (
        "按中英文关键词检索球队，data 为候选数组（含带数据源前缀的 team_id 与中文名，字段以数据源为准）。"
        "关键词无命中返回空数组——换球队常用译名或先查 GET /api/data/leagues/search 确认联赛再试。"
        "后续取详情、近况、交锋必须使用 data[].team_id，禁止拿名称当 ID。"
    ),
    "get_team": (
        "球队详情（data 含带前缀 team_id/中文名/国家/主场/xG/xGA 等，字段以数据源为准）。team_id 必须是检索接口"
        "返回的真实 ID，否则返回 DATA_QUERY_FAILED。演示数据源不提供内部高阶指标时对应字段为空，"
        "属数据源边界而不是故障，不要在报告里补造数值。"
    ),
    "team_recent": (
        "球队近期已完赛比赛（data 为数组，按时间倒序，fixture_id 带数据源前缀）。空数组表示当前数据源内该队没有已完赛记录或 limit 内"
        "没有比赛，属数据源边界而非故障。判断近期状态时配合 GET /api/data/h2h 一起看；缺失比分不要推测。"
    ),
    "search_leagues": (
        "按中英文关键词检索联赛/杯赛，data 为候选数组（含带数据源前缀的 league_id 与名称）。无命中返回空数组，"
        "换赛事常用译名或上级赛事名再试。后续按联赛过滤一律用 data[].league_id 作为 league_id 参数，"
        "不要用名称字符串。"
    ),
    "h2h": (
        "两队历史交锋（data 通常是 {summary, fixtures[], team_a, team_b, seasons?}，字段以数据源为准；"
        "summary 含 played/team_a_wins/draws/team_b_wins/goals_a/goals_b）。空结果表示当前数据源内两队"
        "没有交锋记录。team_id_a/team_id_b 必须是同一数据源的带前缀 ID（跨源混用会返回 "
        "DATASOURCE_SOURCE_UNKNOWN，先在 /api/data/entity-links 建关联）；参数顺序决定主客口径。"
    ),
    "list_sources": (
        "data.sources 是已启用的数据源（按路由顺序，第一个是主源），每项含 id/name/source（来源标签，"
        "与工具返回的 source 字段一致）/prefix（实体 ID 前缀）/state（ok|degraded|unavailable）/"
        "reason/metered/tools；data.strategy 是回退策略（primary_only / fallback）。"
        "state 非 ok 时 reason 写清真实原因（缺密钥、插件停用、运行故障）。"
        "本端点不调用 MCP，数据服务未起也能回答「配置了什么」；要区分某个查询的数据来自哪个源，"
        "看该响应 ai_note 首行的【数据来源】。"
    ),
    "list_entity_links": (
        "data 是跨源实体关联数组（id/entity_type/entity_a_id/entity_b_id/note/created_at），"
        "两侧 ID 都是带数据源前缀的字符串。空数组表示还没建过映射——那不代表两个源里的"
        "同一支球队不存在，只是没人工确认过。可用 entity_type 或 entity_id 过滤。"
    ),
    "create_entity_link": (
        "新建手工关联，data 是落库后的记录。两侧 ID 必须带 `<源前缀>:`（如 demo:42 与 local:88）"
        "且不相同；同一对重复提交返回 ENTITY_LINK_EXISTS（409），参数不合法返回 "
        "ENTITY_LINK_INVALID（400）。关联只影响你自己的对照与报告引用，不改变任何数据源的内容。"
    ),
    "delete_entity_link": (
        "删除一条手工关联，data 为 {id, deleted:true}。id 不存在返回 ENTITY_LINK_NOT_FOUND（404）。"
        "删除后引用该对实体的跨源对照关系消失，已冻结的判断与成果记录不受影响。"
    ),
}
