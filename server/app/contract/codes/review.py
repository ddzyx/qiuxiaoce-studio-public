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
}
