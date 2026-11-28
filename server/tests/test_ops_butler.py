"""内置 AI 管家、高优先级知识库、保活救援守护、dsh 升级门禁与直出 HTTP 400 修复回归测试。"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
DATA_DIR = Path(tempfile.mkdtemp(prefix="qxc-ops-butler-"))
os.environ["QXC_DATA_DIR"] = str(DATA_DIR)
sys.path[:0] = [str(ROOT), str(SERVER)]

from _iso import isolate  # noqa: E402

isolate(DATA_DIR)

from fastapi.testclient import TestClient  # noqa: E402
import app.main as main_mod  # noqa: E402
from app.engine import direct_llm, ops_dsh_runner  # noqa: E402
from app.services import dsh_upgrade_service, ops_kb_service, ops_snapshot_service  # noqa: E402
import rescue_guard  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def test_direct_llm_compat() -> None:
    print("== 1. 直出模式 opencode.ai 请求头与 400 重试 ==")
    h1 = direct_llm.provider_extra_headers("https://opencode.ai/zen/go/v1", provider="opencode")
    check("opencode.ai 自动注入 x-opencode-session", h1.get("x-opencode-session") == "default", str(h1))

    h2 = direct_llm.provider_extra_headers("https://api.deepseek.com/v1", provider="deepseek-official")
    check("DeepSeek 官方不额外注入多余头", "x-opencode-session" not in h2, str(h2))

    # 验证 stream() 在首次 400 (unknown stream_options) 时自动剥离 stream_options 重试
    seen_bodies: list[dict] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: bytes):
            self.status_code = status_code
            self._payload = payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def aread(self):
            return self._payload

        async def aiter_lines(self):
            for ln in self._payload.decode("utf-8").splitlines():
                yield ln

    class _FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def stream(self, _method, _url, json=None, **_kwargs):
            seen_bodies.append(dict(json or {}))
            if len(seen_bodies) == 1:
                return _FakeResp(400, b'{"error":"unknown field stream_options"}')
            return _FakeResp(200, b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n')

    async def _run_stream():
        fake_key = "-".join(["sk", "test", "retry"])
        cfg = direct_llm.DirectConfig(
            base_url="https://opencode.ai/zen/go/v1",
            api_key=fake_key,
            model="deepseek-v4.1-flash",
            provider="opencode",
            extra_headers={"x-opencode-session": "default"},
        )
        llm = direct_llm.DirectLLM(cfg)
        chunks = []
        with mock.patch("app.engine.direct_llm.httpx.AsyncClient", _FakeClient):
            async for ev in llm.stream([{"role": "user", "content": "hi"}]):
                chunks.append(ev)
        return chunks

    chunks = asyncio.run(_run_stream())
    check("HTTP 400 unknown stream_options 自动重试一次成功", len(seen_bodies) == 2 and "stream_options" not in seen_bodies[1] and any(c.get("type") == "text_delta" for c in chunks), str(seen_bodies))


def test_kb_and_priority_prompt() -> None:
    print("== 2. 高优先级内置与本机知识库 ==")
    docs = ops_kb_service.list_kb_docs()
    check("内置知识库含 INDEX.md 与排障专题", docs["official_count"] >= 5, str(docs))

    saved = ops_kb_service.save_user_kb_doc("01-自定义网关笔记.md", "# 自定义笔记\n\n内容正文")
    check("新增本机用户知识库成功", saved["scope"] == "user" and saved["readonly"] is False)

    prompt_block = ops_kb_service.build_priority_kb_prompt_block()
    check("最高优先级提示词注入 INDEX 与本机补充清单", "INDEX.md" in prompt_block and "01-自定义网关笔记.md" in prompt_block)

    bad_caught = False
    try:
        ops_kb_service.read_kb_doc("official", "../secret.md")
    except ValueError:
        bad_caught = True
    check("路径穿越被拦截", bad_caught)

    check("删除本机用户知识库成功", ops_kb_service.delete_user_kb_doc("01-自定义网关笔记.md") is True)


def test_snapshot_and_isolation() -> None:
    print("== 3. 源码快照与精准回滚 ==")
    target = ROOT / "engine-assets" / "support-kb" / "01-模型配置与网关报错.md"
    orig_text = target.read_text(encoding="utf-8")
    temp_new = ROOT / "engine-assets" / "support-kb" / "_tmp_snapshot_probe.md"
    snap = ops_snapshot_service.create_snapshot(reason="单测验证快照", mode="auto_fix")
    check("创建快照成功且记录文件数 > 10", snap["file_count"] > 10, str(snap))

    # 检查绝对不包含 .env
    snap_files_dir = DATA_DIR / "ops-backups" / snap["id"] / "files"
    check("快照绝不含 server/.env", not (snap_files_dir / "server" / ".env").exists())

    try:
        target.write_text("# 临时改坏", encoding="utf-8")
        temp_new.write_text("# 临时新增文件", encoding="utf-8")
        rb = ops_snapshot_service.rollback_snapshot(snap["id"])
        check(
            "回滚精准恢复被改文件并删除新增文件",
            rb["restored_files"] >= 1 and rb["deleted_files"] >= 1
            and target.read_text(encoding="utf-8") == orig_text
            and not temp_new.exists(),
            str(rb),
        )
    finally:
        if target.read_text(encoding="utf-8") != orig_text:
            target.write_text(orig_text, encoding="utf-8")
        temp_new.unlink(missing_ok=True)


def test_dsh_upgrade_gate() -> None:
    print("== 4. dsh 版本检测与防破坏性更新门禁 ==")
    status = dsh_upgrade_service.get_dsh_status(check_pypi=False)
    check("读取当前与 requirements 钉死版本", bool(status["installed_sdk"]) and bool(status["pinned_sdk"]), str(status))

    with mock.patch("app.services.dsh_upgrade_service.subprocess.run") as m_run, \
         mock.patch("app.services.dsh_upgrade_service._pip_install", return_value=(True, "ok")), \
         mock.patch("app.services.dsh_upgrade_service.run_compatibility_gate", return_value={"ok": False, "errors": ["DeepSeekHarnessConfig 缺少必需字段: patches"], "details": {}}):
        m_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        res = dsh_upgrade_service.upgrade_dsh(target_version="9.9.9", dry_run=False)
        check("破坏性更新被门禁拦截（blocked=True，主环境不变）", res["ok"] is False and res["blocked"] is True and res["stage"] == "compat_gate", str(res))


def test_rescue_guard_server() -> None:
    print("== 5. 独立应急救援控制台与安全门禁 ==")
    srv = rescue_guard.create_server(host="127.0.0.1", port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as resp:
            html_body = resp.read().decode("utf-8")
        check("救援台首页返回纯静态中文 HTML", resp.status == 200 and "球小策 Studio 应急救援台" in html_body)

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/rescue/api/status", timeout=3) as resp:
            st = json.loads(resp.read().decode("utf-8"))
        check("救援台状态接口可用且返回快照清单", st.get("ok") is True and isinstance(st.get("snapshots"), list), str(st))

        # Host 头校验防 DNS 重绑定
        req_bad = urllib.request.Request(f"http://127.0.0.1:{port}/rescue/api/status", headers={"Host": "evil.example.com"})
        bad_code = 0
        try:
            urllib.request.urlopen(req_bad, timeout=3)
        except urllib.error.HTTPError as e:
            bad_code = e.code
        check("非回环 Host 头返回 403", bad_code == 403, str(bad_code))
    finally:
        srv.shutdown()
        srv.server_close()


def test_ops_api_contract() -> None:
    print("== 6. /api/ops 路由统一契约与会话读写 ==")
    with TestClient(main_mod.app, base_url="http://127.0.0.1:8620") as client:
        r = client.get("/api/ops/status")
        j = r.json()
        check("GET /api/ops/status 返回统一外壳与默认 auto_fix 模式", r.status_code == 200 and j["data"]["mode"] == "auto_fix" and "request_id" in j, str(j))

        r_sess = client.post("/api/ops/sessions", json={"title": "测试排障"})
        sid = r_sess.json()["data"]["id"]
        check("POST /api/ops/sessions 创建独立运维会话", r_sess.status_code == 201 and sid.startswith("ops-"))

        r_kb = client.get("/api/ops/kb/official/INDEX.md")
        check("GET /api/ops/kb/official/INDEX.md 读取成功", r_kb.status_code == 200 and "最高优先级" in r_kb.json()["data"]["content"])

        r_bad_kb = client.get("/api/ops/kb/official/missing.md")
        check("不存在知识库返回 OPS_KB_NOT_FOUND(404)", r_bad_kb.status_code == 404 and r_bad_kb.json()["error"]["type"] == "OPS_KB_NOT_FOUND")

        r_del = client.delete(f"/api/ops/sessions/{sid}")
        check("DELETE /api/ops/sessions 删除成功", r_del.status_code == 200 and r_del.json()["data"]["deleted"] is True)


def main() -> int:
    try:
        test_direct_llm_compat()
        test_kb_and_priority_prompt()
        test_snapshot_and_isolation()
        test_dsh_upgrade_gate()
        test_rescue_guard_server()
        test_ops_api_contract()
    finally:
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
