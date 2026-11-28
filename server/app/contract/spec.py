"""错误码定义的数据结构（被 errors.py 与各模块 codes/*.py 共用，避免循环导入）。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorSpec:
    """一个错误码的完整定义。

    Attributes:
        http: HTTP 状态码。
        msg: 一句话结论模板（可含 {变量}）。
        ai_note: 为什么会发生（真实原因，写给 AI 读）。
        fix: 下一步可直接执行的处置（去哪个界面、调哪个接口、改哪个配置、禁止做什么）。
        retryable: 原样重试是否可能成功。
    """

    http: int
    msg: str
    ai_note: str
    fix: str
    retryable: bool = False


def e(http: int, msg: str, ai_note: str, fix: str, retryable: bool = False) -> ErrorSpec:
    """简写构造器。"""
    return ErrorSpec(http, msg, ai_note, fix, retryable)
