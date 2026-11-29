"""review 模块错误码（登记规则见 contract/errors.py 文件头）。

判断库的写入被拒（冻结/修订/撤回）各有不同的处置路径，因此分三个码登记，
便于调用方按 error.type 直接定位是「不能赛前冻结」「不能修订」还是「撤回无效」。
"""
from ..spec import e

CODES = {
    "JUDGMENT_FREEZE_REJECTED": e(
        400, "冻结判断被拒绝",
        "判断库拒绝本次冻结：{detail}。可能原因：该场比赛已开赛或已完赛（赛后冻结等于数据穿越，"
        "被明确禁止）、fixture_id 在当前数据源中不存在、direction 或 line 取值不合法。",
        "fixture_id 必须取自 GET /api/data/fixtures 的真实 ID，且比赛未开赛；"
        "direction 取 home_win/draw/away_win/home_unbeaten/away_unbeaten/over/under/custom；"
        "选 over/under 必须同时给 line（大小球分界值）。"),
    "JUDGMENT_REVISE_REJECTED": e(
        400, "修订判断被拒绝",
        "判断库拒绝本次修订：{detail}。可能原因：判断 {judgment_id} 不存在、状态不是 active"
        "（已撤回或已被新版本取代）、已出结算结果，或比赛已开赛。",
        "用 GET /api/review/judgments?status=active 取当前活跃判断的 id；"
        "修订只能在开赛前、结算前做；已结算的判断不能改，确需新结论请冻结一条新判断。"),
    "JUDGMENT_WITHDRAW_REJECTED": e(
        400, "撤回判断失败",
        "撤回没有生效：{detail}。撤回只对 status=active 的判断有效，不存在、已撤回或已结算的 id 都会被拒绝"
        "（撤回不删除记录，只标记 withdrawn 且不参与命中率统计）。",
        "用 GET /api/review/judgments 确认该判断当前 status；已是 withdrawn 就不必再撤回；"
        "要换结论请用修订（开赛前）或重新冻结。"),
    "PREDICTION_INVALID_PAYLOAD": e(
        400, "结构化预测参数不完整",
        "无法保存结构化预测：{detail}。",
        "每场比赛记录必须提供 home_team 与 away_team；可先调用 POST /api/review/predictions/extract 自动识别后再提交。"),
    "PREDICTION_INVALID_SCORE": e(
        400, "比分格式无效",
        "输入比分不合法：{detail}（收到 {score}）。",
        "比分请严格使用 '主队进球-客队进球'（如 2-1 或 0-0），切勿填文字或小数。"),
    "PREDICTION_RESULT_FETCH_FAILED": e(
        502, "数据源拉取赛果失败",
        "从足球数据源查询赛果时失败：{detail}。",
        "可改用 POST /api/review/predictions/{id}/settle-web（AI 联网核查，0 点数）或手录比分完成复盘。"),
    "PREDICTION_RESULT_NOT_FOUND": e(
        404, "未查到明确完场赛果",
        "{home_team} vs {away_team} 暂未查到明确完场比分：{detail}。",
        "确认比赛已结束并进入完场状态后重试；或直接手录半全场比分完成复盘。"),
    "PREDICTION_MATCH_NOT_FINAL": e(
        400, "比赛尚未完场",
        "{home_team} vs {away_team} 当前状态为「{status}」，尚未产生终场比分，暂不能复盘结算。",
        "请等待比赛完场后再点击复盘，或确认后手录最终比分。"),
    "PREDICTION_WEB_REVIEW_FAILED": e(
        502, "AI 联网复盘未完成",
        "AI 联网检索赛果失败：{detail}。",
        "请确认模型网关与联网搜索已配置；若本场在数据源有记录，也可点「接口拉赛果」或手录比分。"),
}
