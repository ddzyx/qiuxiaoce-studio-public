"""dsh 引擎协议路由专项回归测试（DeepSeek 官方 /anthropic 与 OpenAI 兼容网关动态补丁）。

运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_dsh_provider_routing.py

覆盖点：
1. normalize_deepseek_dsh_base_url：DeepSeek 官方 /v1 与根路径归一化为 /anthropic，其余原样保留；
2. resolve_dsh_runtime_llm：
   - DeepSeek 官方走 deepseek-official + /anthropic，不生成额外补丁；
   - 智谱 / Kimi / 硅基流动 / 通义百炼 / 火山方舟 / Ollama / 自定义网关均生成无密钥 qxc-openai 补丁
     （api: openai-completions、apiKeyEnv: DEEPSEEK_API_KEY、baseURL 与模型匹配）；
   - 显式非默认 provider（如 opencode）原样透传；
   - OpenAI 兼容网关缺 model 时抛 EngineConfigError；
3. 真实 dsh 0.2.1rc2 子进程 + 本地回环 Mock HTTP 端到端验证：
   - qxc-openai 实际请求 /v1/chat/completions 并携带 Authorization: Bearer；
   - deepseek-official 实际请求 /anthropic/v1/messages 并携带 x-api-key。
"""
from __future__ import annotations

import http.server
import json
import os
import secrets
import sys
import tempfile
import threading
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
sys.path[:0] = [str(ROOT), str(SERVER_DIR), str(SERVER_DIR / "tests")]

TMP = Path(tempfile.mkdtemp(prefix="qxc-dsh-routing-"))
from _iso import isolate  # noqa: E402

isolate(TMP)

import app.config as app_config  # noqa: E402
from app.engine import dsh_runner  # noqa: E402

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
    """写入隔离目录的 llm.json（非机密字段）。"""
    p = Path(app_config.DATA_DIR) / "config" / "llm.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")


def _test_normalize() -> None:
    """校验 DeepSeek 官方地址归一化逻辑。"""
    print("== 1. normalize_deepseek_dsh_base_url ==")
    cases = [
        ("https://api.deepseek.com/v1", "https://api.deepseek.com/anthropic"),
        ("https://api.deepseek.com/v1/", "https://api.deepseek.com/anthropic"),
        ("https://api.deepseek.com", "https://api.deepseek.com/anthropic"),
        ("https://api.deepseek.com/", "https://api.deepseek.com/anthropic"),
        ("https://api.deepseek.com/anthropic", "https://api.deepseek.com/anthropic"),
        ("https://api.deepseek.com/anthropic/v1", "https://api.deepseek.com/anthropic/v1"),
        ("https://api.siliconflow.cn/v1", "https://api.siliconflow.cn/v1"),
    ]
    for src, expected in cases:
        got = dsh_runner.normalize_deepseek_dsh_base_url(src)
        check(f"{src} -> {expected}", got == expected, f"实际={got}")


def _test_resolve() -> None:
    """校验 resolve_dsh_runtime_llm 的分流与补丁内容。"""
    print("== 2. resolve_dsh_runtime_llm 路由与补丁校验 ==")
    patches_dir = TMP / "patches"
    fake_key = "sk-test-never-write-" + secrets.token_hex(8)
    old_prov = os.environ.pop("QXC_LLM_PROVIDER", None)
    try:
        # DeepSeek 官方
        _write_llm({"base_url": "https://api.deepseek.com/v1"})
        prov, url, patch = dsh_runner.resolve_dsh_runtime_llm(
            "https://api.deepseek.com/v1",
            fake_key,
            "deepseek-flash",
            patches_dir=patches_dir,
        )
        check(
            "DeepSeek 官方路由至 deepseek-official + /anthropic 且无补丁",
            prov == "deepseek-official"
            and url == "https://api.deepseek.com/anthropic"
            and patch is None,
            f"prov={prov}, url={url}, patch={patch}",
        )

        # 各类 OpenAI 兼容预设
        openai_cases = [
            ("智谱 GLM", "https://open.bigmodel.cn/api/coding/paas/v4", "glm-4.7"),
            ("Kimi Coding", "https://api.kimi.com/coding/v1", "kimi-for-coding"),
            ("硅基流动", "https://api.siliconflow.cn/v1", "deepseek-ai/DeepSeek-V4.1-Flash"),
            ("通义百炼", "https://coding.dashscope.aliyuncs.com/v1", "qwen3.7-plus"),
            ("火山方舟", "https://ark.cn-beijing.volces.com/api/coding/v3", "ark-code-latest"),
            ("本机 Ollama", "http://127.0.0.1:11434/v1", "qwen3:8b"),
            ("自定义网关", "https://proxy.example.invalid/v1", "custom/model:latest"),
        ]
        for label, base_url, model in openai_cases:
            _write_llm({"base_url": base_url})
            prov, url, patch = dsh_runner.resolve_dsh_runtime_llm(
                base_url,
                fake_key,
                model,
                patches_dir=patches_dir,
                max_tokens=16384,
            )
            ok = prov == dsh_runner.OPENAI_COMPAT_PROVIDER and url is None and bool(patch)
            detail = f"prov={prov}, url={url}, patch={patch}"
            if ok and patch:
                raw_text = Path(patch).read_text(encoding="utf-8")
                parsed = yaml.safe_load(raw_text)
                entry = parsed[0] if isinstance(parsed, list) and parsed else {}
                spec = (
                    entry.get("config", {})
                    .get("providers", {})
                    .get(dsh_runner.OPENAI_COMPAT_PROVIDER, {})
                )
                models = spec.get("models") or []
                ok = (
                    fake_key not in raw_text
                    and spec.get("api") == "openai-completions"
                    and spec.get("apiKeyEnv") == "DEEPSEEK_API_KEY"
                    and spec.get("baseURL") == base_url.rstrip("/")
                    and len(models) == 1
                    and models[0].get("id") == model
                )
                detail = f"spec={spec}, has_key={fake_key in raw_text}"
            check(f"{label}: 动态生成无密钥 qxc-openai 补丁", ok, detail)

        # 显式非默认 provider（opencode）原样透传
        _write_llm({"provider": "opencode", "base_url": "https://opencode.ai/zen/go/v1"})
        prov, url, patch = dsh_runner.resolve_dsh_runtime_llm(
            "https://opencode.ai/zen/go/v1",
            fake_key,
            "deepseek-v4.1-flash",
            patches_dir=patches_dir,
        )
        check(
            "显式 provider=opencode 原样透传",
            prov == "opencode" and url == "https://opencode.ai/zen/go/v1" and patch is None,
            f"prov={prov}, url={url}, patch={patch}",
        )

        # 缺 model 报错
        _write_llm({"base_url": "https://api.siliconflow.cn/v1"})
        try:
            dsh_runner.resolve_dsh_runtime_llm(
                "https://api.siliconflow.cn/v1",
                fake_key,
                "",
                patches_dir=patches_dir,
            )
            check("OpenAI 兼容网关缺 model 抛 EngineConfigError", False, "未抛异常")
        except dsh_runner.EngineConfigError:
            check("OpenAI 兼容网关缺 model 抛 EngineConfigError", True)
    finally:
        if old_prov is not None:
            os.environ["QXC_LLM_PROVIDER"] = old_prov


def _test_real_dsh_e2e() -> None:
    """用真实 dsh 0.2.1rc2 子进程验证两种协议端到端请求路径与鉴权头。"""
    print("== 3. 真实 dsh 0.2.1rc2 + 回环 Mock HTTP 端到端验证 ==")
    from deepseek_harness import DeepSeekHarness

    captured: list[tuple[str, str | None, str | None]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            _ = self.rfile.read(length)
            auth = self.headers.get("Authorization") or self.headers.get("authorization")
            x_key = self.headers.get("x-api-key") or self.headers.get("X-Api-Key")
            captured.append((self.path, auth, x_key))
            if self.path.endswith("/chat/completions"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunks = [
                    {
                        "id": "c1",
                        "object": "chat.completion.chunk",
                        "created": 1,
                        "model": "mock-openai-model",
                        "choices": [{"index": 0, "delta": {"role": "assistant", "content": "OK_OPENAI"}, "finish_reason": None}],
                    },
                    {
                        "id": "c1",
                        "object": "chat.completion.chunk",
                        "created": 1,
                        "model": "mock-openai-model",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                    },
                ]
                for chunk in chunks:
                    self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
            else:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                evs = [
                    ("message_start", {"type": "message_start", "message": {"id": "m1", "type": "message", "role": "assistant", "content": [], "model": "deepseek-flash", "stop_reason": None, "usage": {"input_tokens": 5, "output_tokens": 0}}}),
                    ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                    ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "OK_ANTHROPIC"}}),
                    ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                    ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}}),
                    ("message_stop", {"type": "message_stop"}),
                ]
                for ev, data in evs:
                    self.wfile.write(f"event: {ev}\ndata: {json.dumps(data)}\n\n".encode("utf-8"))

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base_patch = ROOT / "engine-assets" / "patches" / "qiuxiaoce.patch.yml"
    old_prov = os.environ.pop("QXC_LLM_PROVIDER", None)
    try:
        # 3.1 OpenAI 兼容网关通过 resolve_dsh_runtime_llm + qiuxiaoce.patch.yml 实跑
        openai_url = f"http://127.0.0.1:{port}/v1"
        openai_key = "sk-mock-openai-" + secrets.token_hex(6)
        _write_llm({"base_url": openai_url})
        rt_prov, rt_url, rt_patch = dsh_runner.resolve_dsh_runtime_llm(
            openai_url,
            openai_key,
            "mock-openai-model",
            patches_dir=TMP / "e2e-patches",
        )
        h1_root = TMP / "e2e-openai"
        (h1_root / "home").mkdir(parents=True, exist_ok=True)
        (h1_root / "cwd").mkdir(parents=True, exist_ok=True)
        h1 = DeepSeekHarness(
            dsh_home=str(h1_root / "home"),
            cwd=str(h1_root / "cwd"),
            provider=rt_prov,
            model="mock-openai-model",
            base_url=rt_url,
            api_key=openai_key,
            patches=(str(base_patch), str(rt_patch)),
            env={"DSH_TELEMETRY_DISABLED": "1"},
        )
        try:
            r1 = h1.run("ping")
        finally:
            h1.close()
        openai_hits = [c for c in captured if c[0] == "/v1/chat/completions"]
        check(
            "真实 dsh qxc-openai 请求 /v1/chat/completions 并带 Bearer 鉴权",
            "OK_OPENAI" in (r1.final_response or "")
            and len(openai_hits) == 1
            and openai_hits[0][1] == f"Bearer {openai_key}",
            f"resp={r1.final_response!r}, hits={openai_hits}",
        )

        # 3.2 DeepSeek 官方 Anthropic Messages 实跑
        ds_key = "sk-mock-ds-" + secrets.token_hex(6)
        h2_root = TMP / "e2e-ds"
        (h2_root / "home").mkdir(parents=True, exist_ok=True)
        (h2_root / "cwd").mkdir(parents=True, exist_ok=True)
        h2 = DeepSeekHarness(
            dsh_home=str(h2_root / "home"),
            cwd=str(h2_root / "cwd"),
            provider="deepseek-official",
            model="deepseek-flash",
            base_url=f"http://127.0.0.1:{port}/anthropic",
            api_key=ds_key,
            patches=(str(base_patch),),
            env={"DSH_TELEMETRY_DISABLED": "1"},
        )
        try:
            r2 = h2.run("ping")
        finally:
            h2.close()
        ds_hits = [c for c in captured if c[0] == "/anthropic/v1/messages"]
        check(
            "真实 dsh deepseek-official 请求 /anthropic/v1/messages 并带 x-api-key",
            "OK_ANTHROPIC" in (r2.final_response or "")
            and len(ds_hits) == 1
            and ds_hits[0][2] == ds_key,
            f"resp={r2.final_response!r}, hits={ds_hits}",
        )
    finally:
        srv.shutdown()
        if old_prov is not None:
            os.environ["QXC_LLM_PROVIDER"] = old_prov


def main() -> int:
    _test_normalize()
    _test_resolve()
    _test_real_dsh_e2e()
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
