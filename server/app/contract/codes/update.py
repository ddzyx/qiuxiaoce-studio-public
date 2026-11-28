"""update 模块错误码（登记规则见 contract/errors.py 文件头）。

版本检查本身几乎不会「报错」：全部清单源不可达时服务标 `offline=true` 并返回 200（离线不是故障）。
这里只登记**调用方输入不合法**这一类错误——清单源地址写错、超量或删空，属于必须当场纠正的入参问题。
"""
from ..spec import e

CODES = {
    "UPDATE_SOURCE_INVALID": e(
        400, "清单源地址不合法：{detail}",
        "清单源必须是完整的 https 地址（形如 https://example.com/releases/manifest.json），"
        "且不能重复、不能为空。http、内网地址、相对路径都会被拒绝——明文清单可被中间人改内容，"
        "即使有签名也不接受这种降级。",
        "按 data.sources 现有的合法地址改正后重新 PUT /api/update/sources；"
        "自建清单源时先按 ai-docs《参考--版本检查与断联自愈》用 scripts/release_manifest.py "
        "keygen/sign 签好清单，再填它的 https 地址。"),
    "UPDATE_SOURCES_TOO_MANY": e(
        400, "清单源最多 {limit} 个，当前提交了 {count} 个",
        "每次检查要逐个请求所有清单源（单源超时 8 秒），源过多会把一次检查拖成几十秒，"
        "也会放大被墙/被污染源的等待时间。",
        "保留最需要的几个源（建议 1~3 个：官方站 + 一个公开代码托管 raw 链接）后重新提交。"),
    "UPDATE_SOURCES_EMPTY": e(
        400, "清单源不能为空",
        "至少保留一个清单源：全部删掉等于永久放弃版本检查，界面会一直停在「无法检查更新」。"
        "接口不接受空列表，也不会把空列表当成「恢复默认」。",
        "提交至少一个 https 地址；想恢复内置默认的三个源，可用 "
        "`POST /api/update/check` 前先在界面上重新添加，或删除 update_sources 设置后回到默认值。"),
}
