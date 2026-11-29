"""review 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "list_reports": (
        "成果归档列表（data 为数组，元素含 id/session_id/title/evidence/created_at，列表不带正文）。"
        "空数组表示还没有归档成果，属正常。看正文调 GET /api/review/reports/{id}，"
        "给用户下载 Markdown 调 GET /api/review/reports/{id}/export。"
    ),
    "create_report": (
        "把一段研究结论存入复盘归档，data 是新建成果对象（含 id/session_id/title/content_md/evidence/"
        "created_at 及可选 predictions 数组）。session_id 必须是真实会话（GET /api/sessions 可取），"
        "title 1~200 字、content_md 非空；若传入 predictions 数组则同批写入结构化预测记录。"
    ),
    "get_report": (
        "成果详情（data 含 content_md 正文与 evidence 证据 JSON）。成果不存在返回 NOT_FOUND——"
        "先 GET /api/review/reports 确认 id，不要凭记忆构造。要正文之外的文件形式请用 "
        "GET /api/review/reports/{id}/export。"
    ),
    "export_report": (
        "导出 Markdown 文件下载（Content-Disposition 附件，不走 JSON 外壳）。成果不存在返回 NOT_FOUND。"
        "这是给用户保存文件用的；AI 侧读取正文请用 GET /api/review/reports/{id}，不要解析下载流。"
    ),
    "delete_report": (
        "删除成果归档，成功返回 data=null（契约把 204 统一改成 200 + data=null）。成果不存在返回 NOT_FOUND。"
        "删除不可恢复，且只删归档不删会话消息；只想移除下载入口而保留资料时不要删。"
    ),
    "list_judgments": (
        "判断列表（data 为数组，元素含 id/fixture_id/match_label/direction/line/outcome/status/"
        "kickoff_ts、来源字段 source_session_id/source_message_id 及版本链信息，具体字段以判断库为准）。"
        "source_session_id/source_message_id 为 null 表示这条判断不是从会话报告冻结的（手工录入或早期记录）；"
        "status=active 时只返回活跃判断；空数组表示当前无符合条件的判断。修订/撤回/结算一律用 data[].id。"
    ),
    "freeze": (
        "冻结一条赛前判断，data 是判断库返回的新判断（含 id/status/版本信息）。同一 fixture 可冻结多条独立"
        "判断（方向 + 大小球）。比赛已开赛或已完赛、fixture_id 不存在时返回 JUDGMENT_FREEZE_REJECTED——"
        "这是防数据穿越的硬约束，不得绕过。冻结后不可覆盖，改结论必须走 POST /api/review/judgments/{id}/revise。"
        "从会话报告一键冻结时把 session_id 与 message_id 一起传：判断库记 source_session_id / "
        "source_message_id（GET /api/review/judgments 可见），method_name 未显式给时自动填 report:<template>"
        "（template 取自该助手消息 done 事件），data_snapshot 未显式给时自动存该场数据包的 pack_meta 与关键"
        "字段摘要；会话里没挂该场数据包时不写快照，这条判断按「探索分析」标记（默认不计入命中率）。"
        "演示数据源里的场次都已开赛，要冻结请挑未开赛场次。"
    ),
    "revise": (
        "修订活跃判断：旧版本保留为 superseded，data 是新版本判断。判断不存在、状态非 active、已结算或已开赛"
        "返回 JUDGMENT_REVISE_REJECTED。请求体必须至少含一个改动字段（direction/note/line/confidence），"
        "全空会被拒绝；修订只能在开赛前做。"
    ),
    "withdraw": (
        "撤回判断（标记 withdrawn，不删除记录、不参与命中率），data 为 {id, status}。判断不存在或已非活跃"
        "返回 JUDGMENT_WITHDRAW_REJECTED。撤回不等于改结论：换方向要用修订；撤回后无法撤回撤回，只能重新冻结。"
    ),
    "settle": (
        "批量结算：把已过开赛时间的活跃判断按 90 分钟比分自动结算，data 是结算摘要（结算条数与命中分布，"
        "字段以判断库为准）。没有到点的判断时摘要为空，属正常。数据服务不可用返回 DATA_SERVICE_UNAVAILABLE。"
        "本接口与后台自动结算共用同一记录点，会更新「上次结算」状态；不要高频手动触发。"
    ),
    "settle_status": (
        "自动结算调度状态（data 含开关、间隔分钟、上次运行时间与结果、下次运行时间）。间隔为 0 表示自动结算"
        "关闭，此时判断会长期停在 pending，只有手动 POST /api/review/judgments/settle 才结算——这是配置状态，"
        "不是故障。要开启自动结算请改设置里的结算间隔，而不是反复手动结算。"
    ),
    "review": (
        "命中率统计（data 按方法分组，含命中/走水/未中计数与命中率，分母不含走水）。统计只覆盖已结算判断，"
        "没有已结算判断时各组为空，属正常。要看具体判断明细用 GET /api/review/judgments；"
        "统计口径与自动结算一致，不要用消息里的自述命中率替代。"
    ),
    "backtest": (
        "返回 data：零 Token 纯 Python 多维聚合回测报告（total_settled、overall_hit_rate、by_method、"
        "by_league、by_confidence、by_custom_fields、snapshot_id）。refresh=0 优先读最近一次落库快照，"
        "refresh=1 强制重扫本地 judgments.db 并写入新快照；没有已结算样本时各维度为空数组且 overall_hit_rate=null。"
    ),
    "get_calibration": (
        "返回 data：{active, suggestions}：active 是当前唯一生效的个人复盘校准卡（无则为 null），"
        "suggestions 是由调度器或复盘流程生成的待确认建议列表（status=pending）。"
        "建议卡不会自动注入推演上下文，只有用户采纳后成为 active 且会话开启校准开关才参与组装。"
    ),
    "save_calibration": (
        "保存或自动生成当前生效个人复盘校准卡，返回新卡片对象（旧生效卡自动归档为 archived）。"
        "传 auto_generate=true 且 content_md 为空时基于零 Token 回测结果确定性生成 Markdown；"
        "非自动模式下 content_md 为空返回 BAD_REQUEST。"
    ),
    "apply_calibration_suggestion": (
        "采纳指定 card_id 的待确认校准建议，使其成为当前唯一生效校准卡（旧 active 自动归档）。"
        "card_id 不存在返回 NOT_FOUND，已被忽略返回 BAD_REQUEST。"
    ),
    "dismiss_calibration_suggestion": (
        "忽略指定 card_id 的待确认校准建议（标记为 dismissed，不再出现在 suggestions 列表）。"
        "card_id 不存在返回 NOT_FOUND，当前生效卡不能直接按建议忽略（返回 BAD_REQUEST）。"
    ),
    "extract_predictions": (
        "从单场或多场分析报告 Markdown 中提取标准化比赛预测清单，data 含 extractor 与 matches 数组"
        "（每场含 fixture_id/match_code/league/home_team/away_team/kickoff_text 及 prediction 字典）。"
        "提取不到比赛时 matches 可能为空数组，调用方可由用户补充或回落为纯文本归档。"
    ),
    "list_predictions": (
        "结构化赛事预测台账与四维命中率统计，data 含 items 数组与 stats（total/pending_count/settled_count/"
        "dimensions.{spf,rqspf,score,goals,bqc}）。dimensions 中未预测字段不计入分母；为空数组属正常。"
    ),
    "create_predictions": (
        "批量保存用户确认后的结构化赛事预测，data 为新建预测记录数组。"
        "每条至少需要 home_team 与 away_team，缺少则返回 PREDICTION_INVALID_PAYLOAD。"
    ),
    "delete_prediction": (
        "删除指定 id 的结构化预测记录，成功返回 data=null。记录不存在返回 NOT_FOUND。删除不可恢复。"
    ),
    "settle_predictions_local": (
        "零点数本地缓存复盘，只查 data/football.db 已完赛缓存；未命中缓存的场次直接跳过，不消耗任何云端点数。"
        "data 含 checked/settled/skipped/settled_ids。"
    ),
    "settle_prediction_manual": (
        "手录指定预测的实际全场比分（及可选半场比分）并即时判定四维命中状态，data 为更新后的预测记录。"
        "比分格式必须为 '主-客'（如 2-1），否则返回 PREDICTION_INVALID_SCORE。"
    ),
    "settle_prediction_cloud": (
        "由用户显式触发：调用足球数据源接口拉取指定场次半全场终场比分并复盘，data 为更新后的预测记录。"
        "比赛未完赛返回 PREDICTION_MATCH_NOT_FINAL，找不到场次返回 PREDICTION_RESULT_NOT_FOUND。"
    ),
    "settle_prediction_web": (
        "由用户显式触发：通过免费 web_search 检索赛果并由模型核对半全场比分及生成归因，data 为更新后的预测记录（0 数据点数）。"
        "无法确证终场比分时返回 PREDICTION_RESULT_NOT_FOUND，不编造比分。"
    ),
}
