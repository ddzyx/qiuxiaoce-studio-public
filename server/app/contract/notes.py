"""成功说明注册表：每个 JSON 端点的默认 ai_note（键 = 「路由模块.端点函数名」）。

文案三段式（硬要求，契约测试会校验非空）：
1. 这个接口给什么（带关键字段名）；
2. 什么情况会空或缺、真实原因；
3. 调用方下一步怎么做、改调哪个接口、禁止做什么。

各模块在 routes_notes/<模块>.py 的 NOTES 中按端点函数名登记，本文件统一汇总。
"""
from __future__ import annotations

import importlib
import pkgutil

from . import routes_notes as _pkg

NOTES: dict[str, str] = {}


def _merge() -> None:
    """汇总 notes/ 下各模块说明，键加模块前缀。"""
    for info in pkgutil.iter_modules(_pkg.__path__):
        module = importlib.import_module(f"{_pkg.__name__}.{info.name}")
        for name, text in getattr(module, "NOTES", {}).items():
            NOTES[f"{info.name}.{name}"] = text


_merge()


def note_for(endpoint) -> str:
    """取端点函数的默认说明；未登记返回空串（契约测试会把空说明判为失败）。"""
    module = endpoint.__module__.rsplit(".", 1)[-1]
    return NOTES.get(f"{module}.{endpoint.__name__}", "")
