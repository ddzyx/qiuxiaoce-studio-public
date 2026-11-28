"""report 模块错误码：报告模板（提示词资产）、会话数据包、会话通路。

覆盖报告直出改造新增的确定性失败：
- 模板：key 不存在、内置模板只读、用户自建模板内容非法；
- 数据包：模板需要数据包但会话还没挂（前端据此弹「选比赛」）、构建失败、要卸的包不存在；
- 通路：PUT /api/sessions/{id}/mode 传了 direct/agent 之外的值。
"""
from ..spec import e

CODES = {
    # ---- 报告模板 ----
    "REPORT_TEMPLATE_UNKNOWN": e(
        404, "报告模板不存在：{template}",
        "报告模板是可替换资产：内置 4 份在 engine-assets/report-prompts/<key>.md，"
        "用户自建的在数据根 user-assets/report-prompts/<key>.md；提交的 key 两边都不存在。",
        "先调用 GET /api/report/templates 取 data.templates[].key 与 data.menu[].key，"
        "用其中的 key 重试；不要自行拼造模板 key。"),
    "REPORT_TEMPLATE_BUILTIN_READONLY": e(
        409, "内置报告模板不可修改或删除：{template}",
        "内置模板随发行版分发（engine-assets/ 运行时只读），升级时会被整体替换；"
        "允许改写会让用户修改在下次升级时静默丢失。",
        "要自定义请用另一个 key 新建用户模板（PUT /api/report/templates/<新key>），"
        "内容可从内置模板复制后修改；用新 key 发消息即可生效。"),
    "REPORT_TEMPLATE_INVALID": e(
        400, "报告模板内容不合法：{detail}",
        "用户自建模板的要求：key 只能是小写字母、数字与连字符（如 my-prematch）；"
        "正文 20-20000 字；frontmatter 的 needs_pack 只能是 true/false，"
        "pack_kind 只能是 prematch / intel / postmatch / plain。",
        "按上述规则改好后重新提交；只做措辞调整时先 GET /api/report/templates 取原文再改。"),

    # ---- 会话数据包 ----
    "REPORT_PACK_REQUIRED": e(
        409, "这个模板需要先选择一场比赛",
        "模板 {template} 的分析输入是标准数据包（qxc.matchpack.v1），而会话 {session_id} 目前还没挂任何比赛数据包；"
        "没有数据包时按该模板出报告只能靠模型编数据，所以后端直接拒绝。",
        "前端应弹出「选比赛」（搜索框 + 日期 + 结果列表，数据来自 GET /api/data/fixtures 与 "
        "GET /api/data/teams/search），用户选定后把 fixture_id 随消息一起带过来，或先调 "
        "POST /api/sessions/{session_id}/packs 挂包再发消息。"),
    "REPORT_PACK_UNAVAILABLE": e(
        502, "这场比赛的数据包构建失败：{detail}",
        "数据包由本地数据门面（mcp-football 的 build_match_pack）按当前数据源组装，"
        "失败通常是数据服务未启动、该 fixture_id 在主源里不存在、或数据源插件故障。",
        "先确认数据服务在运行（GET /api/data/sources 的 ready 状态），再用 "
        "GET /api/data/fixtures?date=YYYY-MM-DD 确认这场比赛确实在主源里；"
        "fixture_id 必须带源前缀（如 demo:1208366），裸数字会被拒绝。",
        True),
    "REPORT_PACK_NOT_FOUND": e(
        404, "会话未挂载这场比赛的数据包：{fixture_id}",
        "DELETE 的目标包不存在：可能已被卸下，或 fixture_id 与挂载时的写法不一致"
        "（挂载用的是带源前缀的字符串，如 demo:1208366）。",
        "先调用 GET /api/sessions/{session_id}/packs 取 data[].fixture_id，用其中的值重试。"),

    # ---- 会话通路 ----
    "SESSION_MODE_INVALID": e(
        400, "未知的会话模式：{mode}",
        "会话只有两条通路：direct（直连用户配置的模型出报告，默认）与 agent（dsh 引擎深度研究，"
        "会起子进程、可使用多 Agent 编排）。其它取值一律拒绝，避免脏值写库后读回被判成 direct。",
        "传 direct 或 agent 后重试；只想快速出报告用 direct，需要多步深度研究再切 agent。"),

    # ---- 报告 → 研判建议 ----
    "JUDGMENT_SUGGESTION_UNAVAILABLE": e(
        409, "无法从报告提取研判建议：{detail}",
        "「从报告提取研判建议」要求会话已挂数据包、且目标是一条带正文的助手报告；"
        "缺任何一项都无法把建议关联到具体场次。报告本身没有明确倾向时不走这条错误——"
        "那种情况返回 data.suggestion=null 与 data.reason，属于正常结果。",
        "先按菜单出一份报告（POST /api/sessions/{session_id}/messages 带 template 与 fixture_id），"
        "或先用 POST /api/sessions/{session_id}/packs 挂包；要指定某一份报告时把它的 message_id 传进请求体"
        "（从 GET /api/sessions/{session_id}/messages 取 role=assistant 的 id，不要凭猜的 id 反复调用）。"),
}
