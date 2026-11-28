"""E1 冒烟测试：dsh 引擎适配层真实 LLM 端到端验证。

运行方式（密钥从 server/.env 经 qxc_credentials 读取）：
    cd studio/server
    ../.venv/bin/python tests/test_engine_smoke.py

验证点：
1. 引擎子进程可启动并完成一轮真实 LLM 调用；
2. 同一 session_id 追问可延续上下文（记忆会话内连贯）；
3. 事件回调收到结构化事件；
4. usage 可用于账本记账。
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import qxc_credentials  # noqa: E402

# 与后端同一口径：先载入 A 类非机密配置（网关地址、模型），密钥由引擎层按需现读
qxc_credentials.load_into_environ()


def _llm_key_configured() -> bool:
    """模型密钥是否已配置（经唯一凭据入口读取，不依赖进程环境）。"""
    return bool(qxc_credentials.get_credential("QXC_LLM_API_KEY") or qxc_credentials.get_credential("CPA_API_KEY"))


from app.engine import DshEngineAdapter, EngineEvent  # noqa: E402


async def main():
    """执行两轮会话冒烟：首轮自我介绍，次轮追问验证上下文延续。"""
    if not _llm_key_configured():
        print("跳过：未配置模型密钥（QXC_LLM_API_KEY / CPA_API_KEY，见 server/.env）")
        return

    adapter = DshEngineAdapter(max_tokens=4096, timeout=180.0)
    events: list[EngineEvent] = []

    def on_event(ev: EngineEvent):
        events.append(ev)
        if ev.type != "raw":
            print(f"  [事件] {ev.type}: {str(ev.data)[:100]}")

    try:
        print("=== 第 1 轮 ===")
        r1 = await adapter.run("smoke-001", "用一句话介绍你自己，并记住数字 42。", on_event=on_event)
        print(f"回复: {r1.final_response[:200]}")
        print(f"finish_reason: {r1.finish_reason}")
        print(f"usage: {r1.usage}")

        print("\n=== 第 2 轮（同会话追问，验证上下文延续）===")
        r2 = await adapter.run("smoke-001", "我刚才让你记住的数字是什么？", on_event=on_event)
        print(f"回复: {r2.final_response[:200]}")

        ok = "42" in r2.final_response
        print(f"\n上下文延续验证: {'✅ 通过' if ok else '❌ 未召回数字 42'}")
        print(f"事件总数: {len(events)}（含 raw 透传 {sum(1 for e in events if e.type == 'raw')} 条）")
    finally:
        await adapter.close()


if __name__ == "__main__":
    asyncio.run(main())
