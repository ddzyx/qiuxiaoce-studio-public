"""统一响应外壳的构造（球小策 Studio 接口契约）。

职责：生成成功/失败外壳字典；生成 request_id；提供 `ok()` 让端点覆盖 msg 与 ai_note。
"""
from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

# 当前请求的 request_id（中间件设置，异常处理与日志读取）
REQUEST_ID: ContextVar[str] = ContextVar("qxc_request_id", default="")


def new_request_id() -> str:
    """生成短 request_id（r_ + 12 位十六进制），用于把报错与后端日志对上。"""
    return "r_" + uuid.uuid4().hex[:12]


@dataclass
class Envelope:
    """端点显式指定外壳字段时的返回值（由 QxcRoute 识别后展开）。

    Attributes:
        data: 业务数据。
        msg: 简短结论；None 时用默认文案。
        ai_note: 给 AI 的说明；None 时取 notes.py 登记的路由说明。
        status_code: HTTP 状态码（如 201 新建）。
    """

    data: Any = None
    msg: str | None = None
    ai_note: str | None = None
    status_code: int = 200


def ok(data: Any = None, msg: str | None = None, ai_note: str | None = None, status_code: int = 200) -> Envelope:
    """端点返回带自定义说明的成功结果。

    Args:
        data: 业务数据（列表分页用 {"list": [...], "total": n}）。
        msg: 一句话结论，如「已返回 12 场赛程」。
        ai_note: 本次结果特有的说明（如降级、截断原因），覆盖路由默认说明。
        status_code: HTTP 状态码，新建资源用 201。
    """
    return Envelope(data=data, msg=msg, ai_note=ai_note, status_code=status_code)


def success_body(data: Any, msg: str, ai_note: str, code: int = 200) -> dict:
    """组装成功外壳。"""
    return {"code": code, "msg": msg, "data": data, "ai_note": ai_note, "request_id": REQUEST_ID.get()}


def error_body(code: int, msg: str, ai_note: str, err_type: str, fix: str,
               retryable: bool, context: dict | None = None) -> dict:
    """组装失败外壳（error.type 是稳定的机器码，fix 是可直接执行的处置）。"""
    return {
        "code": code,
        "msg": msg,
        "data": None,
        "ai_note": ai_note,
        "error": {"type": err_type, "fix": fix, "retryable": retryable, "context": context or {}},
        "request_id": REQUEST_ID.get(),
    }
