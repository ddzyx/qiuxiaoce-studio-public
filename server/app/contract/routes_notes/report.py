"""report 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。

覆盖：报告模板（提示词资产）的读写、会话数据包的挂载与查询、会话通路切换。
"""

NOTES = {
    "list_report_templates": (
        "返回报告模板清单与预设菜单：data.templates[] 每项含 key/title/description/needs_pack/"
        "pack_kind/source（user=用户自建，builtin=内置只读，plugin=已启用 L1 插件挂载只读）/plugin_id/"
        "readonly/editable/body（提示词正文），同名合并优先级为「用户 > 内置 > 插件」；"
        "data.menu[] 严格保持输入框旁固定 4 项（prematch/intel/postmatch/plain，不混入插件或用户模板），data.default 是默认模板 key。"
        "templates 为空只会发生在 engine-assets/report-prompts 被整体删除且无用户/插件模板的安装损坏场景——"
        "此时直连生成会退化成没有模板的兜底提示词，应提示用户重装或修复资产目录。"
        "用户自建模板路径见 data.user_dir；插件模板随 L1 插件启停自动增减且只读；写模板请用 PUT /api/report/templates/{key}。"
    ),
    "get_report_template": (
        "返回单份模板（data.key/title/description/needs_pack/pack_kind/source/plugin_id/readonly/editable/body），"
        "按「用户 > 内置 > 插件」优先级查找，也兼容传 plugin:<plugin_id>:<key> 精确读取被高优先级覆盖的插件模板。"
        "key 不存在返回 REPORT_TEMPLATE_UNKNOWN——内置 4 份是 prematch/intel/postmatch/plain，"
        "要确切清单请先调 GET /api/report/templates。"
        "本接口只读；内置与插件模板均为 readonly=true，自定义修改请换 key 新建用户模板（PUT /api/report/templates/{key}）。"
    ),
    "save_report_template": (
        "保存一份用户自建模板（新建或覆盖），data 是保存后的模板对象（含正文与 source=user），"
        "写入位置是数据根 user-assets/report-prompts/<key>.md（永不入库、随数据目录迁移）。"
        "key 撞上内置模板返回 REPORT_TEMPLATE_BUILTIN_READONLY（内置随版本替换，改写会在升级时丢失）；"
        "key 命名不合法、正文过短或 pack_kind 非法返回 REPORT_TEMPLATE_INVALID，error.context.detail 说明具体原因。"
        "保存后即可用该 key 发消息：POST /api/sessions/{id}/messages 的 template 字段。"
    ),
    "delete_report_template": (
        "删除一份用户自建模板，data 为 {key, deleted}。只删数据根下的用户模板目录，"
        "内置模板一律拒绝（REPORT_TEMPLATE_BUILTIN_READONLY）；用户模板不存在返回 REPORT_TEMPLATE_UNKNOWN。"
        "删除不影响已经生成过的报告正文（那些内容已落库在消息里）；要恢复只能重新保存一份。"
    ),
    "attach_session_pack": (
        "把一场比赛的数据包挂到会话上，data 为 {session_id, pack:{fixture_id,title,source,missing_count,"
        "built_at,is_full_pack,home_name,away_name,kickoff}, packs_total}。"
        "数据包由数据门面按当前主数据源组装：数据服务不可达、fixture_id 不在主源里、或该源不支持整套字段时"
        "返回 REPORT_PACK_UNAVAILABLE（error.context.detail 是门面原话）。"
        "缺字段不是失败：拿不到的字段值为 null 并计入 pack.missing_count，报告里应写「暂无」。"
        "挂好后用 POST /api/sessions/{id}/messages 带 template 生成；同一场重复挂载按覆盖处理，不会产生两条。"
    ),
    "list_session_packs": (
        "返回会话已挂的数据包：data.packs[] 每项含 fixture_id/title/source/built_at/created_at/"
        "pack（完整数据包 JSON，可展开给用户看）/summary（同挂包接口的摘要字段）。"
        "刚建的会话 data.total=0 是正常空态（还没挂任何比赛），不是故障。"
        "要挂包用 POST /api/sessions/{id}/packs；要卸下用 DELETE /api/sessions/{id}/packs/{fixture_id}。"
    ),
    "remove_session_pack": (
        "卸下会话里的某场比赛数据包，data 为 {session_id, fixture_id, packs_total}。"
        "fixture_id 必须与挂载时完全一致（带源前缀，如 demo:1208366），否则返回 REPORT_PACK_NOT_FOUND，"
        "此时先 GET 会话的 packs 清单核对写法。"
        "卸包不会删除已生成的报告正文；后续追问若需要该场数据，要重新挂包。"
    ),
    "set_session_mode": (
        "切换会话通路，data 为 {session_id, mode}（direct 直连模型出报告 / agent 深度研究）。"
        "direct 是默认值：按「模板 + 数据包 + 会话历史」一次直连生成，快且省；"
        "agent 沿用 dsh 引擎（会起子进程、可多 Agent 编排），耗时与费用明显更高，只在用户明确要求深度研究时切。"
        "mode 取值不合法返回 SESSION_MODE_INVALID，会话不存在返回 NOT_FOUND。"
        "切换只影响之后发送的消息，不改动已落库的历史；不要用本接口代替停止运行（POST /api/sessions/{id}/stop）。"
    ),
    "judgment_suggestion": (
        "从会话里的一份报告提取「可冻结」的研判建议，data 为 {session_id, message_id, template, "
        "fixture_id, suggestion, reason}：suggestion 命中时含 fixture_id / fixture_title / home_name / "
        "away_name / kickoff / direction（home_win/draw/away_win/home_unbeaten/away_unbeaten/over/under）/ "
        "direction_label（如「大 2.5 球」）/ line（大小球分界值，其它方向为 null）/ confidence（高/中/低）/ note（≤80 字依据）。"
        "suggestion 为 null 且 reason 非空是完全正常的结果：报告没有明确倾向、模型输出不可解析、"
        "模型给的 fixture_id 不在会话已挂包里、方向或置信度不在允许值内——此时不要冻结，"
        "改让用户自己填方向，或换一份有明确倾向的报告重试。"
        "会话没挂包、没有助手报告、指定消息不是助手报告返回 JUDGMENT_SUGGESTION_UNAVAILABLE（409）；"
        "message_id 不存在返回 NOT_FOUND；网关异常返回 LLM_* 错误码（按 retryable 判断能否重发）。"
        "本接口只做建议、不写判断库：确认后要调 POST /api/review/judgments/freeze，"
        "并把 session_id 与 message_id 一起带上，冻结记录才会关联回这份报告与它的数据包快照。"
    ),
}
