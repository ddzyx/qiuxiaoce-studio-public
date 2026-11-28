"""sessions 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "create_session": (
        "新建会话，data 是会话对象（data.id / data.title / data.model_main / data.status / data.mode / "
        "data.use_calibration / data.created_at / data.updated_at），内部引擎会话键不外泄。data.mode 默认 direct（直连模型出报告）；"
        "要深度研究用 PUT /api/sessions/{id}/mode 切到 agent。title 允许为空串：首条消息发出后由系统取"
        "提问前 24 字自动命名，因此此刻 title 为空不是错误。下一步用返回的 data.id 调 "
        "POST /api/sessions/{id}/messages 开始生成，不要自行拼造会话 id。"
    ),
    "list_sessions": (
        "返回全部未删除会话，按最近活跃倒序（data 为数组，元素含 id/title/model_main/status/mode/"
        "use_calibration/created_at/updated_at）。没有任何会话时 data 是空数组——首次使用或全部删除后的正常状态，"
        "不是故障。要看对话内容再调 GET /api/sessions/{id}/messages；检索正文请用 "
        "GET /api/sessions/search?q=。"
    ),
    "search_sessions": (
        "跨会话全文检索：data 为命中会话数组，每项含 session_id/title/updated_at 与 hits[]"
        "（hits[].kind 形如 message:user、message:assistant、report:成果标题，hits[].source_id 是消息或成果 id，"
        "hits[].snippet 是命中片段，不返回全文）。q 为空或没有命中时 data 为空数组；本接口只检索已落库的"
        "会话消息与成果正文，不检索材料文件。命中后按 data[].session_id 调 GET /api/sessions/{id}/messages 看全文。"
    ),
    "get_session": (
        "返回单个会话（data.id / data.title / data.model_main / data.status / data.mode / "
        "data.use_calibration / data.created_at / data.updated_at）。会话不存在或已软删返回 NOT_FOUND。"
        "本接口只给元数据，要看对话内容请改调 GET /api/sessions/{id}/messages。"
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
        "direct（默认）：事件含 web_search{enabled}（是否联网）、pack_loaded{fixture_id,title,source,missing_count}"
        "（本轮新挂的包）、match_candidates{candidates[]}（多候选，需用户选一场后带 fixture_id 重发）、"
        "text_delta/reasoning_delta（增量）、usage、text（最终正文）、done{channel=direct, template, usage, stopped}；"
        "body 可带 template（菜单 key）、fixture_id（要挂并分析的比赛）、material_ids（本轮绑定的材料 ID 列表，传入即覆盖会话绑定）"
        "与 use_calibration（是否注入个人复盘校准卡，传入即更新会话开关）。agent（深度研究）：text / tool_call / "
        "agent_spawn / agent_message / plan / notification / done / error。"
        "error 事件 data 为 {message, ai_note, error:{type, fix, retryable}}，按 error.type 处置"
        "（缺模型配置 LLM_NOT_CONFIGURED；网关鉴权 LLM_GATEWAY_AUTH；无输出超时 LLM_NO_OUTPUT_TIMEOUT）。"
        "direct 模式下「带 template 但会话没挂包」会先返回 409 REPORT_PACK_REQUIRED（此时消息不落库）："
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
}
