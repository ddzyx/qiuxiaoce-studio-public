"""引擎适配层：业务层唯一入口。

解耦铁律：业务层只允许通过 EngineAdapter 接口与 EngineEvent/EngineResult
数据类型交互，严禁直接 import deepseek_harness SDK 类型。
"""

from .adapter import EngineAdapter, EngineResult
from .events import EngineEvent
from .dsh_runner import DshEngineAdapter

__all__ = ["EngineAdapter", "EngineResult", "EngineEvent", "DshEngineAdapter"]
