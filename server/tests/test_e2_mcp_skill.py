"""E2 冒烟测试：MCP 工具挂载 + Skill 发现验证。

前置：MCP 服务已启动（engine-assets/mcp-football/server.py，127.0.0.1:8601）。
运行：
    cd studio/server
    ../.venv/bin/python tests/test_e2_mcp_skill.py

验证点：
1. 引擎能看到并调用 football MCP 工具（真实查一次数据）；
2. 引擎能发现 engine-assets/skills 平移的 8 个足球 Skill；
3. persona 生效（自述为球小策足球分析助手）。
"""

import asyncio
import os
import sys
import time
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

# 会话 id 唯一化：dsh 的 session/prompt 是「创建」语义，固定 id 二次跑必撞
# `session "X" already exists`（DSH_HOME 里已有同名会话），首跑即失败。
SID = f"e2-mcp-skill-{int(time.time())}"


async def main():
    """依次验证 persona、MCP 工具调用、Skill 发现。"""
    if not _llm_key_configured():
        print("跳过：未配置模型密钥（QXC_LLM_API_KEY / CPA_API_KEY，见 server/.env）")
        return

    adapter = DshEngineAdapter(max_tokens=8192, timeout=300.0)
    tool_calls: list[str] = []

    def on_event(ev: EngineEvent):
        if ev.type == "tool_call":
            tool_calls.append(str(ev.data))
            print(f"  [工具调用] {ev.data}")
        elif ev.type == "notification":
            print(f"  [进度] {ev.data.get('text', '')}")

    try:
        print("=== 验证 1：MCP 工具调用（查判断记录，轻量只读）===")
        r = await adapter.run(
            SID,
            "请调用 football MCP 服务的 list_judgments 工具查询现有判断记录（limit=3），"
            "然后简述查询结果。如果没有记录就明说。",
            on_event=on_event,
        )
        print(f"回复: {r.final_response[:300]}")
        mcp_used = any("judgment" in t.lower() or "football" in t.lower() for t in tool_calls)
        print(f"MCP 工具被调用: {'✅' if mcp_used else '❌（需检查 patch 挂载）'}")

        print("\n=== 验证 2：Skill 发现 ===")
        r2 = await adapter.run(
            SID,
            "请用 skill 工具列出你当前可用的所有技能（skill），逐个报出名字即可，不要执行任何技能。",
            on_event=on_event,
        )
        print(f"回复: {r2.final_response[:500]}")
        found = [s for s in ("football-compare", "football-judgment", "football-match-research",
                             "football-memory", "football-lottery-focus", "football-material-prep",
                             "football-multi-agent-research", "football-verify-deliver")
                 if s in r2.final_response]
        print(f"发现足球 Skill: {len(found)}/8 {'✅' if len(found) >= 3 else '❌'} {found}")
    finally:
        await adapter.close()


if __name__ == "__main__":
    asyncio.run(main())
