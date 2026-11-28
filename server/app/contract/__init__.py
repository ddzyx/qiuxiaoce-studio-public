"""AI 可读接口契约（球小策 Studio 后端，客户端与 cloud/ 云服务共用）。

所有 JSON 接口统一外壳：
    成功 {"code": 200, "msg": 简短结论, "data": 业务数据, "ai_note": 给 AI 的说明, "request_id": ...}
    失败 {"code": HTTP 状态, "msg": 简短结论, "data": null, "ai_note": 说明,
          "error": {"type": 稳定错误码, "fix": 可执行处置, "retryable": bool, "context": {...}},
          "request_id": ...}

使用方式：
- 路由模块用 `APIRouter(route_class=QxcRoute)`，端点直接返回业务数据即可，外壳由路由类套上；
- 要自定义 msg / ai_note 时返回 `ok(data, msg=..., ai_note=...)`；
- 业务错误一律 `raise QxcError("错误码", **上下文)`，错误码在 errors.py 注册；
- 每个端点的成功说明在 notes.py 按「模块.函数名」登记，缺失时契约测试失败。
"""
from .envelope import Envelope, ok
from .errors import ERRORS, QxcError
from .route import QxcRoute

__all__ = ["ERRORS", "Envelope", "QxcError", "QxcRoute", "ok"]
