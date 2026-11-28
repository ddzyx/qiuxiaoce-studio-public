"""
球小策 Studio 插件 SDK：MCP 工具返回契约助手（纯标准库）

所属：plugin-sdk/python/qxc_plugin_sdk/
职责：
- `mcp_ok` / `mcp_fail` / `coverage` / `note`：与内置数据服务（mcp-football）同口径的返回外壳，
  让 L2 工具插件与数据源插件的返回值被引擎、门面和前端按同一结构解析；
- 措辞合规：对外文案自动替换涉彩俗称（与内置服务同一张替换表）。

约定（与根 AGENTS.md 第 5.1 节一致，改动必须同步 mcp-football/server.py）：
- 成功：{"data", "source", "coverage": {"status", "reason"}, "ai_note"}
- 失败：{"data": None, "source", "error": {"type", "fix"}, "ai_note"}
- `ai_note` 三段式：给什么 / 何时会缺 / 缺了改用（+ 可选的「本次」一行与统一的缺失声明）

用法（插件包内**不必**依赖本包，模板把等价实现复制进服务端文件；开发期想让编辑器与类型检查
直接引用时，把 plugin-sdk/python 加进 PYTHONPATH 再 import）：

    from qxc_plugin_sdk import coverage, mcp_fail, mcp_ok, note

    return mcp_ok({"rows": rows}, source="acme", what="候选列表 data[].team_id",
                  missing="关键词未命中时为空", alternative="换更短关键词重试")
"""

from __future__ import annotations

from typing import Any, Iterable, Optional, Tuple

__all__ = [
    "MISSING_POLICY",
    "coverage",
    "judge_rows",
    "mcp_fail",
    "mcp_ok",
    "note",
    "sanitize",
]

# 每个返回都要带的行为约束（写进 ai_note，避免模型自行补数）
MISSING_POLICY = "数据缺失时如实说明「暂无」，禁止凭训练知识补全。"

# 措辞合规：对外文案统一用「指数 / 市场参考值 / 研判倾向」，把底层沿用词替换掉
_VOCAB = (
    ("盘口线", "大小球线"),
    ("盘口", "大小球线"),
    ("赔率", "指数"),
    ("庄家", "机构"),
    ("水位", "指数值"),
)


def sanitize(text: Any) -> str:
    """措辞合规替换。

    Args:
        text: 任意值，按 str 处理，None 视为空串。

    Returns:
        替换涉彩俗称后的文本（不改动数据字段名，只改面向人的文案）。
    """
    out = str(text if text is not None else "")
    for bad, good in _VOCAB:
        out = out.replace(bad, good)
    return out


def note(what: str, missing: str, alternative: str, extra: str = "") -> str:
    """组装三段式 ai_note。

    Args:
        what: 本工具给什么，带关键字段名（如 data[].team_id）。
        missing: 什么时候会缺/空，以及数据源侧的真实原因。
        alternative: 缺了改用什么工具、能否降级、禁止做什么。
        extra: 本次调用的具体结论（条数/截断/错误原文），可空。

    Returns:
        多行字符串，固定以 MISSING_POLICY 收尾。
    """
    lines = [
        f"给什么：{sanitize(what)}",
        f"何时会缺：{sanitize(missing)}",
        f"缺了改用：{sanitize(alternative)}",
    ]
    if extra:
        lines.append(f"本次：{sanitize(extra)}")
    lines.append(MISSING_POLICY)
    return "\n".join(lines)


def coverage(status: str, reason: str = "") -> dict:
    """构造 coverage 段。

    Args:
        status: full | partial | empty，非法值按 full 处理。
        reason: status 非 full 时的真实原因；为空时填默认说明。

    Returns:
        {"status": ..., "reason": ...}
    """
    if status not in ("full", "partial", "empty"):
        status = "full"
    if status == "full":
        return {"status": "full", "reason": ""}
    return {"status": status, "reason": sanitize(reason) or "数据源未标注缺失原因，按缺失处理"}


def mcp_ok(data: Any, source: str, what: str, missing: str, alternative: str,
           status: str = "full", reason: str = "", extra: str = "") -> dict:
    """成功外壳：业务数据进 data，附来源、覆盖度与三段式说明。"""
    return {
        "data": data,
        "source": source,
        "coverage": coverage(status, reason),
        "ai_note": note(what, missing, alternative, extra),
    }


def mcp_fail(error_type: str, fix: str, source: str, what: str, missing: str,
             alternative: str, extra: str = "") -> dict:
    """失败外壳：data 固定为 None，附稳定错误码与可直接执行的 fix。

    Args:
        error_type: 稳定错误码（大写字母+下划线），调用方据此分支。
        fix: 可直接执行的处置动作，禁写「请稍后再试」这类空话。
        source: 来源标签。
        what/missing/alternative: 三段式说明；失败时 missing 写本次失败的真实原因。
        extra: 附加信息（错误原文摘要，注意不含凭据）。
    """
    return {
        "data": None,
        "source": source,
        "error": {"type": error_type, "fix": sanitize(fix)},
        "ai_note": note(what, missing, alternative, extra),
    }


def judge_rows(empty_reason: str, limit: Optional[int] = None,
               cap: Optional[int] = None):
    """列表型结果的覆盖度判定器工厂。

    Args:
        empty_reason: 结果为空时的真实原因（不要写「未知错误」）。
        limit: 本次调用请求的条数上限。
        cap: 数据源自身硬上限；达到 min(limit, cap) 时判 partial。

    Returns:
        judge(rows) -> (status, reason, extra)
    """
    def judge(rows: Iterable[Any]) -> Tuple[str, str, str]:
        """按条数与上限给出 coverage 三要素。"""
        rows = list(rows or [])
        if not rows:
            return "empty", empty_reason, "0 条"
        if limit is not None and cap is not None and len(rows) >= min(limit, cap):
            hit = min(limit, cap)
            return (
                "partial",
                f"本次结果达到单次上限 {hit} 条，可能还有更多数据未返回（cap={hit}）",
                f"返回 {hit} 条（已达上限）",
            )
        return "full", "", f"返回 {len(rows)} 条"

    return judge
