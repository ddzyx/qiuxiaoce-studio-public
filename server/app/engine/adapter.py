"""引擎适配层抽象接口。

业务层（routers/services）只依赖本模块定义的接口与数据类型。
未来 dsh 大版本升级或替换引擎时，只需新增一个 EngineAdapter 实现。
"""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .events import EngineEvent

# 事件回调：在引擎工作线程中被同步调用，调用方须自行保证线程安全
EventCallback = Callable[[EngineEvent], None] | None


@dataclass
class EngineResult:
    """一轮运行的最终结果。"""

    session_id: str
    final_response: str
    finish_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    events: list[EngineEvent] = field(default_factory=list)


class EngineAdapter(ABC):
    """引擎适配器接口：会话内多轮运行、中止与生命周期管理。"""

    @abstractmethod
    async def run(
        self,
        session_id: str,
        prompt: str,
        *,
        on_event: EventCallback = None,
        model: str | None = None,
    ) -> EngineResult:
        """在指定会话中执行一轮提示词，返回最终结果。

        同一 session_id 的多次调用延续对话上下文——前提是引擎实例仍在
        （实例因停止/异常/超上限回收而重建后，SDK 不支持跨进程恢复，
        只能从领域库历史消息回放；业务层应据此提示用户）。
        model：会话级模型覆盖；实例已存在时不热切换，重建后生效。
        on_event 回调在引擎工作线程中同步触发，用于流式进度推送。
        注意：done 只代表本轮主回合结束；后台子任务可能仍在执行（事件流
        中的 notification 与 done.children_spawned 字段如实呈现该边界）。
        """

    @abstractmethod
    async def stop(self, session_id: str) -> None:
        """中止指定会话的当前运行（无则忽略）。"""

    async def inject(self, session_id: str, prompt: str) -> bool:
        """向正在运行中的会话中途注入一条用户补充指令。

        返回值：True 表示已送入进行中的引擎回合；False 表示当前无活跃运行或引擎不支持中途注入。
        """
        return False

    @abstractmethod
    async def close(self) -> None:
        """关闭适配器，释放全部引擎子进程。"""
