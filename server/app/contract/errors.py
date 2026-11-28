"""错误码注册表（球小策 Studio 接口契约的唯一事实来源）。

每个错误码登记：HTTP 状态、msg 模板、ai_note（为什么会发生）、fix（下一步怎么做）、是否可重试。
msg / ai_note / fix 可用 {变量} 占位，取自 QxcError 的关键字参数（只放不含凭据的上下文）。

写给 AI 读的文案要求：陈述句、讲事实、讲原因、讲下一步；不写「请稍后再试」「联系客服」这类空话。
通用与跨模块错误码在本文件；各业务模块的错误码放 codes/<模块>.py 的 CODES 字典，本文件统一汇总，
错误码全局唯一（重名在导入时直接报错）。新增后运行 `python scripts/gen_api_docs.py` 更新 ai-docs 速查。
"""
from __future__ import annotations

from .spec import ErrorSpec
from .spec import e as _e

ERRORS: dict[str, ErrorSpec] = {
    # ---- 通用 ----
    "VALIDATION_FAILED": _e(
        422, "请求参数不合法",
        "请求体或查询参数不符合接口要求，error.context.fields 列出了每个出错字段、原因与期望格式。",
        "按 error.context.fields 修正参数后重发；字段格式见 ai-docs《API速查》对应端点。"),
    "BAD_REQUEST": _e(
        400, "{detail}",
        "请求内容在业务上不成立（参数格式正确，但取值或组合不被允许），msg 是具体原因。",
        "按 msg 修改请求内容后重发；不要原样重试。"),
    "NOT_FOUND": _e(
        404, "{resource}不存在",
        "按 ID 查找的对象不存在或已被删除（软删除的对象同样返回本错误）。",
        "先调用对应的列表接口确认 ID；不要凭记忆构造 ID。"),
    "API_NOT_FOUND": _e(
        404, "接口不存在",
        "请求路径不对应任何接口。",
        "核对路径与方法；全部接口见 ai-docs《参考--接口与错误码速查》或 /openapi.json。"),
    "METHOD_NOT_ALLOWED": _e(
        405, "该接口不支持此请求方法",
        "路径存在，但不接受当前 HTTP 方法。",
        "按接口文档使用正确的方法（GET/POST/PUT/DELETE）。"),
    "CONFLICT": _e(
        409, "{detail}",
        "请求与资源当前状态冲突，msg 是具体原因。",
        "先读取资源最新状态，再决定是否重发。", True),
    "INTERNAL_ERROR": _e(
        500, "服务内部错误",
        "这是程序缺陷，不是调用方的问题；服务端已记录日志，响应里不暴露堆栈。",
        "把 request_id 和本段完整报错交给维护者；可以重试一次，若仍失败不要继续重试。", True),
    "UPSTREAM_UNAVAILABLE": _e(
        502, "{service}暂不可用",
        "本机后端依赖的外部服务（球小策账号服务、开放平台、商店或云同步）不可达或返回异常：{detail}",
        "检查网络连通；外部服务恢复后重试。本地功能（演示数据、本地研究、已装插件）不受影响。", True),

    # ---- 访问控制（中间件） ----
    "HOST_FORBIDDEN": _e(
        403, "拒绝非本地地址访问本机服务",
        "请求的 Host 头不在白名单内。本机服务只接受 127.0.0.1 / localhost 访问，以防 DNS 重绑定读取本地数据。",
        "用 http://127.0.0.1:8620 访问。"),
    "ORIGIN_FORBIDDEN": _e(
        403, "拒绝来自非可信前端的写请求",
        "写请求（POST/PUT/DELETE）的 Origin 不在可信列表。用于防止跨站请求伪造。",
        "从本程序自己的页面发起写操作；脚本调用写接口时设置 Origin 头为 http://127.0.0.1:8620。"),

    # ---- 凭据与配置 ----
    "CREDENTIAL_FILE_INVALID": _e(
        500, "凭据文件不可用",
        "本机凭据文件不可读：{detail}",
        "按 msg 修复（常见是 server/.env 符号链接断开）；修复后调用 GET /api/system/credentials-check 确认无问题。"),
    "LLM_NOT_CONFIGURED": _e(
        409, "模型网关未配置",
        "引擎调用大模型需要网关地址与访问密钥，当前缺失：{detail}",
        "在「系统设置 → 模型网关」填写网关地址与密钥并保存（立即生效，无需重启）；或写入 server/.env 的 QXC_LLM_BASE_URL 与 QXC_LLM_API_KEY。"),
}


def _merge_module_codes() -> None:
    """汇总 codes/ 下各模块的错误码；重名视为契约缺陷，导入即失败。"""
    import importlib
    import pkgutil

    from . import codes

    for info in pkgutil.iter_modules(codes.__path__):
        module = importlib.import_module(f"{codes.__name__}.{info.name}")
        for name, spec in getattr(module, "CODES", {}).items():
            if name in ERRORS:
                raise RuntimeError(f"错误码重复登记：{name}（codes/{info.name}.py）")
            ERRORS[name] = spec


_merge_module_codes()


class QxcError(Exception):
    """业务错误：带注册表错误码与上下文；由全局异常处理转换为统一失败外壳。

    Args:
        err_type: errors.ERRORS 中登记的错误码。
        **context: 填充文案占位符并原样放进 error.context（不得包含凭据）。
            特殊键 ai_note / fix 可覆盖注册表文案（用于本次错误特有的说明）。
    """

    def __init__(self, err_type: str, **context):
        if err_type not in ERRORS:
            raise KeyError(f"未登记的错误码：{err_type}")
        self.err_type = err_type
        self.spec = ERRORS[err_type]
        self.ai_note_override = context.pop("ai_note", None)
        self.fix_override = context.pop("fix", None)
        self.context = context
        super().__init__(self.render("msg"))

    def render(self, field: str) -> str:
        """按上下文填充文案；缺变量时保留原占位，不抛错。"""
        template = getattr(self.spec, field)
        try:
            return template.format(**self.context)
        except (KeyError, IndexError, ValueError):
            return template

    @property
    def http(self) -> int:
        return self.spec.http

    @property
    def ai_note(self) -> str:
        return self.ai_note_override or self.render("ai_note")

    @property
    def fix(self) -> str:
        return self.fix_override or self.render("fix")
