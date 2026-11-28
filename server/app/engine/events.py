"""引擎事件类型定义。

引擎运行过程产生的结构化事件，经 SSE 推送给前端渲染。
事件类型字符串约定（F2 实测定版；2026-10-05 补流式）：
- reasoning_delta 思考过程增量片段（流式渲染，界面显示为「思考过程」块）
- text_delta    助手正文的增量片段（流式渲染）；粒度=SDK 每次 assistant/message 的文本块
- reasoning     整轮思考过程（随消息落库的完整块，供历史折叠回看；不按块存以免膨胀）
- text          一轮完整响应文本（终帧；正文=各增量片段按序拼接，与实时所见一致）
- tool_call     工具调用（如 MCP 取数、写文件）
- agent_spawn   子 Agent 委派（catalog 带 childId / descriptor 带 provider / subagent 工具调用）
- agent_message 主↔子 Agent 通信（send_message 工具）
- agent_complete 子 Agent 完成（预留：SDK 0.1.5rc1 无完成通知）
- plan          主 Agent 任务拆解清单（todo/write 事件）
- notification  一般进度提示（面向用户可读的短文本）
- done          一轮运行结束（附 finish_reason/usage）
- error         运行错误

为什么是「块级」而不是 token 级（2026-10-05 用生产配置实测）：dsh 0.1.5rc1 的运行时
**不推送 token 级增量**——`assistant/message` 在每次模型调用结束时一次性给出
（`data.message.content` 含 reasoning/text/tool-call 项，`data.stream` 内含真实
text-chunks 与时间戳）。多步推演里每个步骤各来一条，因此正文会随推演推进逐步出现；
单步回答只有一片，前端再做匀速揭示保证观感连续。这是该 SDK 版本能给的最细粒度，
不是本项目伪造的分片。
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class EngineEvent:
    """引擎结构化事件：type 为事件类型字符串，data 为该类型自有载荷。"""

    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """序列化为可 JSON 传输的字典。"""
        return {"type": self.type, "data": self.data}
