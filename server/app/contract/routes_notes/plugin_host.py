"""plugin_host 路由模块的成功说明（键=端点函数名；三段式：给什么 / 何时会空或缺及原因 / 下一步）。

plugin_host 是 L3 插件的运行时入口：把 `/api/plugins/<id>/x/...` 分发给插件自己的子应用，
并提供插件通知轮询。插件端点的具体字段由插件自己决定，所以这里的说明只讲「外壳与故障口径」。
"""

NOTES = {
    "dispatch_plugin_route": (
        "返回 data：目标插件自己的端点数据（字段含义见该插件文档），外壳与本体一致："
        "{code, msg, data, ai_note, request_id}；插件路径是 /api/plugins/<插件 id>/x/<插件内相对路径>。"
        "何时会缺：插件未安装 PLUGIN_NOT_FOUND、已停用 PLUGIN_DISABLED、后端导入或注册失败 "
        "PLUGIN_BACKEND_FAILED、插件没声明这个路径 API_NOT_FOUND、方法不支持 METHOD_NOT_ALLOWED——"
        "这些情况 data 一律为 null，不是「插件返回了空结果」。"
        "下一步：先用 GET /api/plugins 看该插件的 backend_status（ok/disabled/failed）与 backend_error，"
        "failed 读 GET /api/plugins/<id>/logs；不要在插件更新后缓存端点结构，字段可能随版本变化，"
        "也不要直接访问 /api/plugins/<id>/x/ 之外的自造路径。"
    ),
    "plugin_notifications": (
        "返回 data：{items: [{seq, plugin_id, title, body, level, at}], cursor}——"
        "插件后端通过 ctx.emit_notification() 发出的通知，界面轮询后弹提示；cursor 是当前最大 seq。"
        "何时会缺：items 为空表示这段时间没有插件发过通知，这是正常状态；通知只存在进程内存，"
        "Studio 重启即清空（历史仍留在插件日志的 notify 行）。"
        "下一步：把返回的 cursor 存下来，下次以 ?cursor=<它> 轮询，避免重复弹出；"
        "要看安装/启停/报错等完整生命周期日志请用 GET /api/plugins/<id>/logs。"
    ),
}
