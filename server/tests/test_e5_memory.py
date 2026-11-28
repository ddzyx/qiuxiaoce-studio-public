"""E5 实测：长期记忆跨进程召回与写回（P1 验收第 2 条）。

运行：
    cd studio/server
    ../.venv/bin/python tests/test_e5_memory.py

验证流程：
1. 会话 A（进程 1）：告知分析偏好并要求写回记忆；
2. 关闭适配器（杀引擎子进程，模拟软件重启）；
3. 会话 B（进程 2，全新适配器实例）：询问偏好，验证召回；
4. 检查 memory/ 目录真实写回。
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


from app.engine import DshEngineAdapter  # noqa: E402

MEMORY_DIR = Path(__file__).resolve().parents[2] / "engine-assets" / "memory"


async def main():
    """两进程记忆召回验证。"""
    if not _llm_key_configured():
        print("跳过：未配置模型密钥（QXC_LLM_API_KEY / CPA_API_KEY，见 server/.env）")
        return

    before = set(p.name for p in MEMORY_DIR.glob("*.md")) if MEMORY_DIR.exists() else set()

    print("=== 会话 A（进程 1）：写入偏好 ===")
    adapter_a = DshEngineAdapter(max_tokens=8192, timeout=300.0)
    ra = await adapter_a.run(
        "e5-mem-a3",
        "请记住我的分析偏好：我研究比赛时最看重 xG 对比和伤停名单，不喜欢看控球率这类虚指标。"
        "请用 football-memory 技能把这个偏好写回长期记忆。完成后告诉我写了什么。",
    )
    print(f"回复: {ra.final_response[:300]}")
    await adapter_a.close()
    print("（进程 1 已关闭，引擎子进程已销毁）\n")

    after = set(p.name for p in MEMORY_DIR.glob("*.md"))
    new_files = after - before
    print(f"memory/ 新增文件: {sorted(new_files) if new_files else '无'}")
    if (MEMORY_DIR / "MEMORY.md").exists():
        idx = (MEMORY_DIR / "MEMORY.md").read_text(encoding="utf-8")
        print(f"MEMORY.md 索引（尾部）: ...{idx[-200:]}")

    print("\n=== 会话 B（进程 2）：跨进程召回 ===")
    adapter_b = DshEngineAdapter(max_tokens=8192, timeout=300.0)
    rb = await adapter_b.run(
        "e5-mem-b3",
        "请用 football-memory 技能召回长期记忆，然后告诉我：我研究比赛时最看重什么、不喜欢什么指标？",
    )
    print(f"回复: {rb.final_response[:400]}")
    await adapter_b.close()

    recalled = ("xG" in rb.final_response or "xg" in rb.final_response.lower()) and "伤停" in rb.final_response
    print(f"\n跨进程记忆召回: {'✅ 通过' if recalled else '❌ 未召回'}")


if __name__ == "__main__":
    asyncio.run(main())
