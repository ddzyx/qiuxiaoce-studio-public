"""dsh 引擎跨模型联网工具覆写补丁测试（防非 DeepSeek 密钥误打 DeepSeek 端点报 401）。

运行方式：
    cd server && .venv/bin/python tests/test_agent_web_search_patch.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(SERVER_DIR / "tests"))

TMP = Path(tempfile.mkdtemp(prefix="qxc-web-patch-"))
from _iso import isolate  # noqa: E402

isolate(TMP)

import app.config as app_config  # noqa: E402
from app.engine import ops_dsh_runner, rules_loader  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def _write_llm(cfg: dict) -> None:
    """写入隔离目录的 llm.json 并清规则缓存。"""
    p = Path(app_config.DATA_DIR) / "config" / "llm.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    rules_loader._CACHE["key"] = None
    rules_loader._CACHE["patches"] = None


def main() -> int:
    print("== 1. 非 DeepSeek 官方网关或关闭联网开关 → 生成禁用原生 web_search 补丁 ==")
    for label, cfg in (
        ("Kimi Coding", {"base_url": "https://api.kimi.com/coding/v1", "web_search_enabled": True}),
        ("智谱清言", {"base_url": "https://open.bigmodel.cn/api/paas/v4", "web_search_enabled": True}),
        ("自定义网关", {"base_url": "https://proxy.example.invalid/v1", "web_search_enabled": True}),
        ("DeepSeek 但关闭联网", {"base_url": "https://api.deepseek.com/v1", "web_search_enabled": False}),
    ):
        _write_llm(cfg)
        enabled = rules_loader.should_enable_dsh_builtin_web_search()
        patches = rules_loader.effective_patches()
        ops_patches = ops_dsh_runner.effective_ops_patches()
        web_patch = Path(rules_loader.MERGED_PATCH).parent / rules_loader.WEB_TOOL_PATCH.name
        ops_web_patch = ops_dsh_runner.ops_home_dir() / "patches" / rules_loader.WEB_TOOL_PATCH.name
        patch_text = web_patch.read_text(encoding="utf-8") if web_patch.is_file() else ""
        check(
            f"{label}: 禁用 dsh 原生 web_search 并挂入研究+管家双补丁",
            enabled is False
            and str(web_patch) in [str(p) for p in patches]
            and str(ops_web_patch) in [str(p) for p in ops_patches]
            and "id: tool-web" in patch_text
            and "search: false" in patch_text,
            f"enabled={enabled}, patches={patches}, ops={ops_patches}",
        )

    print("== 2. DeepSeek 官方网关且开启联网 → 保留原生 web_search（不生成禁用补丁） ==")
    _write_llm({"base_url": "https://api.deepseek.com/v1", "web_search_enabled": True})
    old_prov = os.environ.pop("QXC_LLM_PROVIDER", None)
    try:
        enabled = rules_loader.should_enable_dsh_builtin_web_search()
        patches = rules_loader.effective_patches()
        ops_patches = ops_dsh_runner.effective_ops_patches()
        check(
            "DeepSeek 官方保持原生 web_search，且不追加 tool-web 禁用补丁",
            enabled is True
            and all(rules_loader.WEB_TOOL_PATCH.name not in str(p) for p in patches)
            and all(rules_loader.WEB_TOOL_PATCH.name not in str(p) for p in ops_patches),
            f"enabled={enabled}, patches={patches}, ops={ops_patches}",
        )
    finally:
        if old_prov is not None:
            os.environ["QXC_LLM_PROVIDER"] = old_prov

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
