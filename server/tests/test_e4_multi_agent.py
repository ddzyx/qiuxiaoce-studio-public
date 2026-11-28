"""E3+E4 实测：多 Agent 委派 + 多 LLM 角色路由（真实比赛研究）。

前置：MCP 服务运行中（127.0.0.1:8601）。
运行：
    cd studio/server
    ../.venv/bin/python tests/test_e4_multi_agent.py

验证点（P1 验收第 1、5 条）：
1. 主 Agent 自主加载 football-multi-agent-research skill 并委派 ≥2 个子 Agent；
2. 子 Agent 真实调用 MCP 工具取数；
3. 委派谱系事件可回溯（收集 raw 事件中的子 Agent 相关类型）；
4. 主/子 Agent 模型路由能力（modelSelectionSettings 生效）。
"""

import asyncio
import json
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


async def main():
    """跑一轮真实比赛多 Agent 研究，全程记录事件谱系。"""
    if not _llm_key_configured():
        print("跳过：未配置模型密钥（QXC_LLM_API_KEY / CPA_API_KEY，见 server/.env）")
        return

    adapter = DshEngineAdapter(max_tokens=16384, timeout=1800.0)
    # 委派计数：dsh 把子 Agent 说成 agent_spawn 事件（catalog/descriptor），
    # 不存在名为 subagent 的 tool_call——旧断言按 tool_call 名称匹配恒为 0。
    subagent_spawns: dict[str, dict] = {}
    mcp_calls: list[str] = []
    raw_types: dict[str, int] = {}
    raw_samples: list[dict] = []

    def on_event(ev: EngineEvent):
        if ev.type == "agent_spawn":
            # 只有 catalog（携带 child_id）代表"新增一个子 Agent"；
            # descriptor 是同一 child 的元信息补充，计入会翻倍。
            cid = ev.data.get("child_id")
            if not cid or ev.data.get("descriptor"):
                return
            if cid not in subagent_spawns:
                subagent_spawns[cid] = ev.data
                print(f"  [委派] {ev.data.get('label') or cid} mode={ev.data.get('mode', '')}")
        elif ev.type == "tool_call":
            name = ev.data.get("name", "")
            if name.startswith("mcp__"):
                mcp_calls.append(name)
                print(f"  [MCP] {name}")
        elif ev.type == "notification":
            print(f"  [进度] {ev.data.get('text', '')}")
        elif ev.type == "raw":
            et = ev.data.get("event_type", "?")
            raw_types[et] = raw_types.get(et, 0) + 1
            # 采样子 Agent 谱系相关事件（E4 谱系细化素材）
            if any(k in et.lower() for k in ("agent", "subagent", "spawn", "fork", "child")):
                raw_samples.append({"type": et, "data": ev.data.get("data")})

    t0 = time.time()
    try:
        print("=== E4 实测：多 Agent 真实比赛研究 ===")
        print("目标：加载 football-multi-agent-research，研究一场最近有数据的比赛\n")
        r = await adapter.run(
            # 会话 id 每跑唯一：dsh 的 session/prompt 是创建语义，固定 id 第二次跑会报
            # `already exists`（引擎实例无法在原 id 上续跑）——测试须可重复执行。
            f"e4-f2-event-survey-{int(time.time())}",
            "请加载 football-multi-agent-research 技能，按它的编排流程，用多 Agent 协作研究一场最近的足球比赛"
            "（先用 mcp__football__list_fixtures 找一场最近已完赛的比赛）。"
            "预算控制：采集员只做基础信息采集，全流程从简，最终交付一页以内的研究摘要。"
            "完成后报告：你委派了几个子 Agent、各自角色、以及子 Agent 用的模型。",
            on_event=on_event,
        )
        elapsed = time.time() - t0
        print(f"\n=== 结果（{elapsed:.0f}s）===")
        print(f"finish_reason: {r.finish_reason}")
        print(f"usage: {json.dumps(r.usage)}")
        print(f"回复（前 600 字）:\n{r.final_response[:600]}")
        print(f"\n=== E4 验证 ===")
        print(f"委派子 Agent: {len(subagent_spawns)} 个 {'✅' if len(subagent_spawns) >= 2 else '❌'}"
              f" -> {[d.get('label') for d in subagent_spawns.values()]}")
        print(f"MCP 工具调用: {len(mcp_calls)} 次 -> {sorted(set(mcp_calls))}")
        print(f"raw 事件类型分布: {json.dumps(raw_types, ensure_ascii=False)}")
        if raw_samples:
            print(f"谱系相关事件采样 {len(raw_samples)} 条，前 3 条:")
            for s in raw_samples[:3]:
                print(f"  {json.dumps(s, ensure_ascii=False)[:200]}")
        else:
            print("谱系相关事件采样: 无（子 Agent 事件可能不经根会话通知，E4 后续查会话日志）")
    finally:
        await adapter.close()


if __name__ == "__main__":
    asyncio.run(main())
