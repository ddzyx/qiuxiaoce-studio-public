"""AI-Native 新手引导与运行上下文接口回归测试。

纯本地隔离测试（QXC_DATA_DIR / QXC_ASSETS_DIR 全部指向临时目录）：
- 校验 GET /api/settings/llm/presets 返回 200、7 个预设、deepseek 为默认且首位、zhipu 为第二位，绝不含真密钥；
- 校验 llm_presets.list_presets / find_preset 行为；
- 校验 GET /api/system/ai-context 返回 200、路径与 ai_docs 索引齐全，即使设置假密钥也不泄露；
- 校验 contract/、doctor_service.py、mcp-football/ 中已清零旧菜单路标（我的 · / 材料实验室 / 系统 · 运行症状速查）。

运行方式：
    QXC_DATA_DIR=$(mktemp -d) server/.venv/bin/python server/tests/test_ai_native_onboarding.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


TMP = Path(tempfile.mkdtemp(prefix="qxc-ai-native-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

for _k in ("QXC_DATASOURCE", "QXC_LLM_API_KEY", "CPA_API_KEY", "QXC_LLM_BASE_URL", "QXC_LLM_MODEL_MAIN"):
    os.environ.pop(_k, None)

from app.db import init_db  # noqa: E402

init_db()

from fastapi.testclient import TestClient  # noqa: E402

import app.main as app_main  # noqa: E402
from app.services import llm_presets  # noqa: E402

client = TestClient(app_main.app, base_url="http://127.0.0.1:8620")


def _ok(resp, status: int = 200) -> tuple[bool, dict]:
    """校验 AI 接口统一成功外壳。"""
    body = resp.json()
    good = (
        resp.status_code == status
        and body.get("code") == status
        and bool(body.get("request_id"))
        and len(body.get("ai_note") or "") >= 40
        and "error" not in body
    )
    return good, body


def test_llm_presets() -> None:
    """校验内置网关预设服务与 GET /api/settings/llm/presets 端点。"""
    print("== 1. 模型网关预设清单 ==")
    r = client.get("/api/settings/llm/presets")
    good, body = _ok(r)
    check("GET /api/settings/llm/presets 返回 200 + 统一外壳", good, r.text[:240])

    data = body.get("data") or {}
    presets = data.get("presets") or []
    ids = [p.get("id") for p in presets]
    expected_ids = ["deepseek", "zhipu", "siliconflow", "dashscope", "volcengine", "ollama", "custom"]
    check("default_preset_id 为 deepseek", data.get("default_preset_id") == "deepseek", str(data.get("default_preset_id")))
    check("返回 7 个预设且顺序一致", ids == expected_ids, str(ids))
    check("首位为 deepseek，第二位为 zhipu", len(ids) >= 2 and ids[0] == "deepseek" and ids[1] == "zhipu", str(ids[:2]))

    # 绝不含真密钥（也不保留易触发审计误报的 *_api_key 字面值）
    raw_dump = json.dumps(presets, ensure_ascii=False)
    has_real_key = any(
        "api_key" in p or "default_api_key" in p
        for p in presets
    )
    ollama = next((p for p in presets if p.get("id") == "ollama"), None)
    check("预设清单不含真实 API Key 字段且 ollama requires_key=False",
          not has_real_key and "sk-test" not in raw_dump and ollama is not None and ollama.get("requires_key") is False,
          raw_dump[:200])

    # find_preset 辅助函数与深拷贝隔离
    ds = llm_presets.find_preset("deepseek")
    check("find_preset('deepseek') 命中且默认最新模型为 deepseek-flash", ds is not None and ds["default_model"] == "deepseek-flash", str(ds))
    if ds is not None:
        ds["base_url"] = "https://mutated.invalid"
    check("find_preset 返回深拷贝不污染常量", (llm_presets.find_preset("deepseek") or {}).get("base_url") == "https://api.deepseek.com/v1")
    check("find_preset('nonexistent') 返回 None", llm_presets.find_preset("nonexistent") is None)

    # 非对话模型过滤、24h 本机缓存及跨主机密钥隔离校验
    check("非对话模型（embedding/tts/whisper/ocr）会被自动过滤",
          not llm_presets._is_chat_model("text-embedding-3-large")
          and not llm_presets._is_chat_model("FunAudioLLM/CosyVoice2-0.5B-tts")
          and not llm_presets._is_chat_model("deepseek-ai/DeepSeek-OCR")
          and llm_presets._is_chat_model("deepseek-flash"))

    recorded = llm_presets.record_discovered_models(
        "https://api.deepseek.com/v1",
        [
            {"id": "text-embedding-3-small", "created": 9999999},
            {"id": "deepseek-v4-pro", "created": 1790000000},
            {"id": "deepseek-flash", "created": 1791000000},
        ],
        preset_id="deepseek",
    )
    check("record_discovered_models 过滤非对话模型并优先保留官方推荐",
          [m["id"] for m in recorded] == ["deepseek-flash", "deepseek-v4-pro"],
          str(recorded))

    r_hit = client.post("/api/settings/llm/discover-models", json={
        "base_url": "https://api.deepseek.com/v1",
        "preset_id": "deepseek",
    })
    good_disc, body_disc = _ok(r_hit)
    d_disc = body_disc.get("data") or {}
    check("POST /api/settings/llm/discover-models 命中缓存返回 200 + 统一外壳",
          good_disc and d_disc.get("ok") is True and d_disc.get("source") == "cache",
          r_hit.text[:240])

    # 未传 key 且切换到异源域名时：不得透传本机 key，且优雅降级返回 builtin 预设
    secret_cross = "-".join(["sk", "cross", "host", "guard"])
    os.environ["QXC_LLM_API_KEY"] = secret_cross
    os.environ["QXC_LLM_BASE_URL"] = "https://api.deepseek.com/v1"
    try:
        r_cross = client.post("/api/settings/llm/discover-models", json={
            "base_url": "https://open.bigmodel.cn/api/paas/v4",
            "preset_id": "zhipu",
            "force_refresh": True,
        })
    finally:
        os.environ.pop("QXC_LLM_API_KEY", None)
        os.environ.pop("QXC_LLM_BASE_URL", None)
    good_cross, body_cross = _ok(r_cross)
    d_cross = body_cross.get("data") or {}
    check("跨厂商未提供密钥时降级 builtin 且绝不外泄本地密钥",
          good_cross and d_cross.get("ok") is False and d_cross.get("source") == "builtin"
          and d_cross.get("recommended_model") == "glm-4.7-flash"
          and secret_cross not in r_cross.text,
          r_cross.text[:240])


def test_ai_context() -> None:
    """校验 GET /api/system/ai-context 返回字段齐全且绝不泄露密钥。"""
    print("== 2. AI 接手上下文（脱敏与索引） ==")
    secret_key = "sk-test-secret-123456"
    os.environ["QXC_LLM_API_KEY"] = secret_key
    os.environ["QXC_LLM_BASE_URL"] = "https://user:secretpass@api.deepseek.com/v1?token=leak123"
    os.environ["QXC_LLM_MODEL_MAIN"] = "deepseek-chat"
    try:
        r = client.get("/api/system/ai-context")
    finally:
        for k in ("QXC_LLM_API_KEY", "QXC_LLM_BASE_URL", "QXC_LLM_MODEL_MAIN"):
            os.environ.pop(k, None)

    good, body = _ok(r)
    check("GET /api/system/ai-context 返回 200 + 统一外壳", good, r.text[:240])
    data = body.get("data") or {}
    check("app_name 为球小策 Studio", data.get("app_name") == "球小策 Studio", str(data.get("app_name")))
    check("mode 为 normal 且 version 非空", data.get("mode") == "normal" and bool(data.get("version")), str(data.get("version")))
    check("repo_root / data_dir / log_dir 齐全",
          bool(data.get("repo_root")) and bool(data.get("data_dir")) and data.get("log_dir") == str(Path(data["data_dir"]) / "logs"),
          str({k: data.get(k) for k in ("repo_root", "data_dir", "log_dir")}))
    check("engine_configured=True 且 llm_base_host 仅保留域名",
          data.get("engine_configured") is True and data.get("llm_base_host") == "api.deepseek.com",
          str({k: data.get(k) for k in ("engine_configured", "llm_base_host", "engine_model")}))
    check("primary_datasource 与 datasource_strategy 存在",
          "primary_datasource" in data and data.get("datasource_strategy") in ("primary_only", "fallback"),
          str(data.get("datasource_strategy")))

    ai_docs = data.get("ai_docs") or {}
    expected_doc_keys = {"rules", "code_map", "deploy", "troubleshoot", "api_ref", "env_ref"}
    check("ai_docs 六个关键索引键齐全", expected_doc_keys <= set(ai_docs), str(sorted(ai_docs)))

    issues = data.get("issues")
    check("issues 为列表且每项仅含 key/level/title/detail",
          isinstance(issues, list) and all(set(i) == {"key", "level", "title", "detail"} for i in issues),
          str(issues))

    raw_text = r.text
    check("响应正文绝不含假密钥、认证用户信息或查询串",
          secret_key not in raw_text and "secretpass" not in raw_text and "leak123" not in raw_text,
          raw_text[:300])


def test_legacy_ui_strings_cleaned() -> None:
    """校验 contract/、doctor_service.py、mcp-football/ 已清除旧菜单路标。"""
    print("== 3. 旧菜单路标清洗校验 ==")
    banned = ("我的 ·", "材料实验室", "系统 · 运行症状速查")
    targets: list[Path] = []
    targets.extend(sorted((SERVER_DIR / "app" / "contract").rglob("*.py")))
    targets.append(SERVER_DIR / "app" / "services" / "doctor_service.py")
    targets.append(SERVER_DIR / "app" / "engine" / "direct_llm.py")
    targets.append(SERVER_DIR / "app" / "engine" / "dsh_runner.py")
    targets.extend(sorted((STUDIO_ROOT / "mcp-football").glob("*.py")))

    hits: list[str] = []
    for path in targets:
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            for kw in banned:
                if kw in line:
                    hits.append(f"{path.relative_to(STUDIO_ROOT)}:{lineno}:{kw}")
    check("目标契约/诊断/引擎/MCP 文件不再包含旧菜单路标", not hits, str(hits))


def main() -> int:
    """执行全部回归测试。"""
    test_llm_presets()
    test_ai_context()
    test_legacy_ui_strings_cleaned()
    print(f"\nAI-Native 新手引导与上下文回归：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
