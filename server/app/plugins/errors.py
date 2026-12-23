"""插件体系的服务层异常（带失败类别，供路由层映射成稳定错误码）。

所属：server/app/plugins。
职责：安装器与挂载层向上抛 PluginError，kind 表示「谁的问题」：
    manifest / id / skill_name / studio / license / secret_name / zip / unsafe /
    too_large / checksum / signature / unsigned / signing_key / suspected_secret /
    dependency / dependency_install / write / exists / conflict / not_installed /
    dev_mode / settings / no_rollback / needs_confirmation
路由层按 kind 选 contract/codes/plugins.py 里的错误码（每类原因一个码）。
"""
from __future__ import annotations


class PluginError(Exception):
    """插件操作失败。

    Args:
        message: 面向前端与 AI 的中文原因（不含凭据、不含堆栈）。
        kind: 失败类别，取值见模块头；未知类别在路由层按「包不合规」兜底。
        level: 可选的插件真实等级（needs_confirmation 时携带验签后的真实等级）。
    """

    def __init__(self, message: str, kind: str = "manifest", level: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.level = level
