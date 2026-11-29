"""sessions 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "create_session": (
        "新建会话，data 是会话对象（data.id / data.title / data.model_main / data.status / data.mode / "
        "data.use_calibration / data.pinned / data.pinned_at / data.archived / data.created_at / data.updated_at），"
        "内部引擎会话键不外泄。请求体可传可选 mode（agent 默认深度推演，direct 直接问答）；"
        "缺省默认 mode=agent，要切直接问答可在创建时传 mode=direct 或调 PUT /api/sessions/{id}/mode。"
        "title 允许为空串：首条消息发出后由系统取提问前 24 字自动命名，因此此刻 title 为空不是错误。"
        "下一步用返回的 data.id 调 POST /api/sessions/{id}/messages 开始生成，不要自行拼造会话 id。"
    ),
    "list_sessions": (
        "返回全部未删除会话，活跃且已置顶在前、其余按最近活跃倒序、已归档在末尾（data 为数组，元素含 id/title/model_main/"
        "status/mode/use_calibration/pinned/pinned_at/archived/running/run_started_at/credits_used/cloud_calls/cache_hits/created_at/updated_at）。"
        "running=true 表示该会话当前仍在后台推演，切回时可再重连 GET /api/sessions/{id}/stream?last_seq=0；credits_used 为该会话累计实扣球小策点数。"
        "没有任何会话时 data 是空数组——首次使用或全部删除后的正常状态，不是故障。要看对话内容再调 "
        "GET /api/sessions/{id}/messages；要看点数明细调 GET /api/sessions/{id}/credits。"
    ),
    "search_sessions": (
        "跨会话全文检索：data 为命中会话数组，每项含 session_id/title/updated_at 与 hits[]"
        "（hits[].kind 形如 message:user、message:assistant、report:成果标题，hits[].source_id 是消息或成果 id，"
        "hits[].snippet 是命中片段，不返回全文）。q 为空或没有命中时 data 为空数组；本接口只检索已落库的"
        "会话消息与成果正文，不检索材料文件。命中后按 data[].session_id 调 GET /api/sessions/{id}/messages 看全文。"
    ),
    "get_session": (
        "返回单个会话（data.id / data.title / data.model_main / data.status / data.mode / "
        "data.use_calibration / data.pinned / data.pinned_at / data.archived / data.running / data.run_started_at / "
        "data.credits_used / data.cloud_calls / data.cache_hits / data.created_at / data.updated_at）。"
        "当 running=true 时代表后台仍有未结束运行，切回会话应重连 GET /api/sessions/{id}/stream?last_seq=0 恢复实时输出。"
        "会话不存在或已软删返回 NOT_FOUND。本接口只给元数据，要看对话内容请改调 GET /api/sessions/{id}/messages，查看点数明细调 GET /api/sessions/{id}/credits。"
    ),
    "get_session_credits": (
        "返回指定推演会话的球小策 API 点数消耗汇总与逐次明细：data 含 session_id、credits_charged（累计实扣点数）、"
        "credits_saved（缓存省点）、total_calls、paid_calls、cache_hits、free_calls 与 records[]（按时间倒序的接口调用列表）。"
        "该会话若从未使用球小策云端数据（如使用演示源或纯对话），各计数值为 0、records 为空数组，属正常空态。"
        "会话不存在或已删除返回 NOT_FOUND；查看全工作台今日汇总与跨会话排行请调 GET /api/settings/credits/summary。"
    ),
    "update_session": (
        "局部更新会话元信息（请求体可选传 title / pinned / archived），data 返回更新后的完整会话对象"
        "（含 id/title/status/mode/use_calibration/pinned/pinned_at/archived/created_at/updated_at）。"
        "传空白 title 返回 400 BAD_REQUEST；会话不存在或已删除返回 404 NOT_FOUND；归档时自动取消置顶，"
        "置顶已归档会话时自动恢复为活跃，且不改动 updated_at 以保持原有按天分组。修改后无需重启，前端直接刷新列表项即可。"
    ),
    "get_session_materials": (
        "返回会话当前绑定的参考材料列表，data 为数组，每项含 id/name/kind/mime/size/status/preview_excerpt。"
        "未绑定任何材料时返回空数组，属于正常空态；绑定后的材料正文会在直连报告与深度研究两套通路中自动注入上下文。"
        "会话不存在返回 NOT_FOUND；要新增或变更绑定请调用 PUT /api/sessions/{id}/materials。"
    ),
    "put_session_materials": (
        "全量覆盖绑定到会话的参考材料（请求体 {material_ids: number[]}），data 返回更新后的材料列表"
        "（含 id/name/kind/mime/size/status/preview_excerpt）。传空数组即清空当前会话的材料绑定；"
        "若 material_ids 中包含不存在或已删除的材料 ID 返回 404 SESSION_MATERIAL_NOT_FOUND，会话不存在返回 NOT_FOUND。"
        "更新后立即在下一轮 POST /api/sessions/{id}/messages 生效。"
    ),
    "put_session_calibration": (
        "切换会话的个人复盘校准卡注入开关（请求体 {use_calibration: boolean}），data 返回 {session_id, use_calibration}。"
        "开启后，系统在下一轮直连报告与深度研究生成时会自动读取当前激活的个人复盘校准卡摘要并注入提示词（无生效校准卡时安全忽略）；"
        "关闭后不再注入。会话不存在返回 NOT_FOUND。"
    ),
    "delete_session": (
        "删除会话：软删会话记录并硬删其全部消息，成功返回 data=null（接口契约把 204 统一改成 200 + "
        "data=null，便于调用方确认结果）。会话不存在或已删除返回 NOT_FOUND。删除不可恢复；只想结束当前运行"
        "请用 POST /api/sessions/{id}/stop，不要用删除代替停止。"
    ),
    "list_messages": (
        "返回会话全部消息，按写入序（data 为数组，元素含 id/session_id/role/content/events/created_at）；"
        "events 是该轮事件的落库快照，增量碎片（text_delta/reasoning_delta）不入快照，最终正文在 content。"
        "新会话为 (data=[]) 属正常。会话不存在返回 NOT_FOUND。刷新恢复与断线后回退都用本接口，不要反复重连 "
        "/stream。"
    ),
    "send_message": (
        "以 SSE 流返回本轮过程（不套 JSON 外壳，帧带 id: <seq> 供断线重连），按会话 mode 分流。"
        "agent（默认深度推演）：自动调取足球数据工具、可用联网核实与多 Agent 协同，事件含 web_search{enabled, channel=agent}、"
        "pack_loaded（传入 fixture_id 时）、tool_call / agent_spawn / agent_message / plan / text_delta / "
        "reasoning_delta / credits_usage（本轮调用了球小策数据接口时附加实扣与明细）/ text / done{channel=agent, template} / notification / error；同样支持带 template 与 fixture_id "
        "按报告模板推演（缺包返回 409 REPORT_PACK_REQUIRED）。direct（直接问答）：事件含 web_search{enabled}、pack_loaded、"
        "match_candidates{candidates[]}、text_delta/reasoning_delta、usage、text、done{channel=direct, template, usage, stopped}；"
        "body 可带 template（菜单 key）、fixture_id（要挂并分析的比赛）、material_ids（本轮绑定的材料 ID 列表，传入即覆盖会话绑定）"
        "与 use_calibration（是否注入个人复盘校准卡，传入即更新会话开关）。"
        "error 事件 data 为 {message, ai_note, error:{type, fix, retryable}}，按 error.type 处置"
        "（缺模型配置 LLM_NOT_CONFIGURED；网关鉴权 LLM_GATEWAY_AUTH；无输出超时 LLM_NO_OUTPUT_TIMEOUT）。"
        "带需包 template 但会话没挂包会先返回 409 REPORT_PACK_REQUIRED（此时消息不落库）："
        "前端应弹「选比赛」，选定后把 fixture_id 一起带来重发。material_ids 含无效 ID 返回 404 SESSION_MATERIAL_NOT_FOUND；"
        "会话不存在 404；同会话已有运行中返回 409 SESSION_RUNNING。断线后用 GET /api/sessions/{id}/stream?last_seq=<最后收到的 seq> 续传。"
    ),
    "resume_stream": (
        "断线重连续传：从 last_seq（或 Last-Event-ID 头）起重放进行中运行的事件并继续推送实时事件，"
        "运行结束后流自然关闭，同样不套 JSON 外壳。当前没有进行中运行返回 409 SESSION_NO_ACTIVE_RUN——"
        "这表示运行已结束、缓冲已摘除，应改调 GET /api/sessions/{id}/messages 取历史与事件快照，不要反复重试本接口。"
    ),
    "stop_session": (
        "请求中止会话当前运行，data 为 {session_id, was_running, status, mode}：was_running=false 表示请求前没有"
        "进行中的运行（停止是空操作，不是错误）。direct 模式置取消信号后本轮以「已有正文 + done(stopped=true)」"
        "收尾，不再继续消耗网关额度；agent 模式销毁引擎实例（杀子进程）。会话不存在返回 NOT_FOUND。"
        "停止后本轮可能只剩部分正文，要完整回答请重新发送；要删除会话请用 DELETE /api/sessions/{id}。"
    ),
    "inject_message": (
        "向正在运行中的深度推演会话（mode=agent）中途注入一条用户补充指令，不打断当前推理与子 Agent 协同。"
        "data 返回 {session_id, message_id, injected, content, created_at}。"
        "若当前会话没有进行中的运行返回 409 SESSION_NO_ACTIVE_RUN；若会话为 direct 直接问答模式返回 "
        "409 SESSION_INJECT_UNSUPPORTED；会话不存在返回 404 NOT_FOUND；引擎关联缺失返回 500 SESSION_ENGINE_LINK_MISSING。"
        "注入成功后消息已实时落库并通过当前 SSE 流推送 user_injected 与 notification 事件，调用方无需重复调 "
        "POST /api/sessions/{id}/messages；若返回 SESSION_NO_ACTIVE_RUN 说明本轮刚好结束，改用 POST /messages 发送即可。"
    ),
}
