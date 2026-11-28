"""夹具 L3 后端扩展（占位）。

所属：server/tests/fixtures/plugins/ext-backend。

职责：演示 L3 插件后端的入口形态——实现 `register(ctx)` 返回 APIRouter。
本夹具只做占位：L3 后端宿主（PluginContext 与 /api/plugins/<id>/... 动态挂载）由负责
L3 的同事实现，回归测试只验证「带 backend 组件的包被判为 L3、能装上、能卸载」。
"""


def register(ctx):  # noqa: ARG001  夹具占位：宿主实现后这里返回真正的 APIRouter
    """L3 后端注册入口（占位，返回 None 表示不挂任何路由）。"""
    return None
