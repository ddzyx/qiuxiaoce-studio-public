"""二次开发工作台（独立会话、多份预设/规则注入、SSE 续传与中途插话、置顶基线与一键恢复）隔离回归测试。"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
DATA_DIR = Path(tempfile.mkdtemp(prefix="qxc-dev-workbench-"))
os.environ["QXC_DATA_DIR"] = str(DATA_DIR)
sys.path[:0] = [str(ROOT), str(SERVER)]

from _iso import isolate  # noqa: E402

isolate(DATA_DIR)

from fastapi.testclient import TestClient  # noqa: E402
import app.main as main_mod  # noqa: E402
from app.db import init_db  # noqa: E402
from app.engine import dev_dsh_runner  # noqa: E402
from app.engine.events import EngineEvent  # noqa: E402
from app.services import dev_rules_service, ops_snapshot_service  # noqa: E402
import rescue_guard  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项测试断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def test_presets_and_prompt_injection() -> None:
    print("== 1. 内置/自定义多份预设与三层 Prompt 注入 ==")
    presets = dev_rules_service.list_presets()
    check("包含 4 套内置官方角色预设", len(presets["role_presets"]) >= 4)
    check("包含 5 套官方二开规则包", len(presets["rule_packs"]) == 5)

    # 创建自定义角色预设与多份自定义规则模板
    role = dev_rules_service.create_preset(
        name="比赛看板定制专家",
        kind="role",
        description="专注定制前端数据看板",
        default_mode="auto_edit",
        rule_packs=["frontend_v5", "code_map"],
        prompt_text="你必须优先保留原有 V5 瓷白卡片布局。",
    )
    rule1 = dev_rules_service.create_preset(
        name="禁止触碰模块清单",
        kind="rule",
        prompt_text="严禁修改 judgments/ 下的结算核心代码。",
    )
    rule2 = dev_rules_service.create_preset(
        name="自定义字段口径",
        kind="rule",
        prompt_text="所有新增字段必须带单位注释。",
    )
    check("新建自定义角色预设与规则模板成功", role["id"].startswith("user-") and rule1["kind"] == "rule")

    # 拒绝改写或删除内置只读预设
    readonly_blocked = False
    try:
        dev_rules_service.delete_preset("architect")
    except PermissionError:
        readonly_blocked = True
    check("内置只读预设禁止删除", readonly_blocked)

    # 验证三层拼装与指纹变更
    prompt_a = dev_rules_service.build_effective_dev_prompt(
        mode="plan_first",
        role_preset_id=role["id"],
        rule_pack_ids=["code_map"],
        custom_rule_ids=[rule1["id"], rule2["id"]],
    )
    check("注入全文含执行模式、角色与多份自定义规则", (
        "先出方案再动手" in prompt_a
        and "你必须优先保留原有 V5 瓷白卡片布局" in prompt_a
        and "严禁修改 judgments/ 下的结算核心代码" in prompt_a
        and "所有新增字段必须带单位注释" in prompt_a
    ))
    fp_a = dev_rules_service.prompt_fingerprint(
        mode="plan_first", role_preset_id=role["id"], rule_pack_ids=["code_map"], custom_rule_ids=[rule1["id"]],
    )
    fp_b = dev_rules_service.prompt_fingerprint(
        mode="plan_first", role_preset_id=role["id"], rule_pack_ids=["code_map"], custom_rule_ids=[rule1["id"], rule2["id"]],
    )
    check("增减自定义规则后 prompt 指纹自动变更", fp_a != fp_b)

    # 校验派生 patch 生成且含新规则、绝不含 {{cwd}}
    patches = dev_dsh_runner.effective_dev_patches(
        mode="plan_first",
        role_preset_id=role["id"],
        rule_pack_ids=["code_map"],
        custom_rule_ids=[rule1["id"]],
    )
    check("派生 patch 生成成功", len(patches) >= 1 and Path(patches[0]).is_file())
    patch_text = Path(patches[0]).read_text(encoding="utf-8")
    check("派生 patch 注入规则且不含 {{cwd}}", (
        "严禁修改 judgments/ 下的结算核心代码" in patch_text and "{{cwd}}" not in patch_text
    ))


def test_pinned_baseline_and_recovery() -> None:
    print("== 2. 置顶基线永不淘汰、覆盖 web/dist 与精确恢复 ==")
    # 使用临时模拟 STUDIO_ROOT 验证快照、淘汰与回滚，绝不污染真实工作区源码
    fake_root = Path(tempfile.mkdtemp(prefix="qxc-dev-root-"))
    (fake_root / "web" / "src").mkdir(parents=True)
    (fake_root / "web" / "dist" / "assets").mkdir(parents=True)
    (fake_root / "server" / "app").mkdir(parents=True)
    (fake_root / "mcp-football").mkdir(parents=True)

    app_py = fake_root / "server" / "app" / "demo_mod.py"
    dist_js = fake_root / "web" / "dist" / "assets" / "index.js"
    env_file = fake_root / "server" / ".env"
    app_py.write_text("# v1\n", encoding="utf-8")
    dist_js.write_text("console.log('v1');\n", encoding="utf-8")
    fake_secret = "-".join(["sk", "local", "secret", "999999999999"])
    env_file.write_text(f"QXC_LLM_API_KEY={fake_secret}\n", encoding="utf-8")

    try:
        with mock.patch.object(ops_snapshot_service.app_config, "STUDIO_ROOT", fake_root):
            base = ops_snapshot_service.ensure_baseline_snapshot("初始基线")
            check("自动锁定置顶基线成功", bool(base.get("pinned")) and base.get("kind") == "baseline")
            snap_dir = ops_snapshot_service.snapshots_root() / base["id"]
            manifest = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
            check("基线涵盖 web/dist 与 server/app", (
                "web/dist/assets/index.js" in manifest["hashes"]
                and "server/app/demo_mod.py" in manifest["hashes"]
            ))
            check("基线绝不备份 .env", "server/.env" not in manifest["hashes"])

            # 连续创建 22 个非置顶快照，确保超过 MAX_KEEP_SNAPSHOTS=20 后初始基线仍保留
            for i in range(22):
                ops_snapshot_service.create_snapshot(f"轮次 {i}", mode="dev_turn", kind="dev_turn")
            all_snaps = ops_snapshot_service.list_snapshots(limit=50)
            check("超过 20 轮后置顶基线依然永久保留", any(s["id"] == base["id"] for s in all_snaps))

            # 模拟改坏前端 dist 并新增一个污染文件，然后一键回滚到初始基线
            dist_js.write_text("BROKEN_BUILD();\n", encoding="utf-8")
            extra_file = fake_root / "mcp-football" / "bad_plugin.py"
            extra_file.write_text("bad", encoding="utf-8")

            res = ops_snapshot_service.rollback_snapshot(base["id"])
            check("回滚恢复 web/dist 成功并清理新增文件", (
                dist_js.read_text(encoding="utf-8") == "console.log('v1');\n"
                and not extra_file.exists()
                and res["needs_refresh"] is True
                and res["needs_restart"] is True
            ))
            check("回滚绝不触碰 server/.env", fake_secret in env_file.read_text(encoding="utf-8"))

            # rescue_guard 白名单一致性校验
            check("rescue_guard 白名单包含 web/dist 与 mcp-football", (
                "web/dist" in rescue_guard.TRACKED_SUBDIRS
                and "mcp-football" in rescue_guard.TRACKED_SUBDIRS
                and "dist" not in rescue_guard.SKIP_DIR_NAMES
            ))
    finally:
        shutil.rmtree(fake_root, ignore_errors=True)


def test_dev_routes_and_streaming() -> None:
    print("== 3. /api/dev 会话 CRUD、SSE 流、中途插话、脱敏与恢复路由 ==")
    init_db()
    fake_secret = "-".join(["sk", "dev", "secret", "1234567890abcdef"])

    class _FakeDevEngine:
        def __init__(self):
            self.injected: list[tuple[str, str]] = []

        async def run(self, session_id: str, prompt: str, *, mode: str | None = None, on_event=None, model=None):
            if on_event:
                on_event(EngineEvent(type="notification", data={"kind": "snapshot", "snapshot_id": "snap-test-001", "text": "已打快照"}))
                on_event(EngineEvent(type="tool_call", data={"name": "read_file", "path": "web/src/App.vue"}))
                on_event(EngineEvent(type="text_delta", data={"text": f"已完成方案设计，并过滤 {ops_snapshot_service._is_secret_path('server/.env')}"}))
            return {
                "final_response": f"方案如下：已过滤凭据 {fake_secret}",
                "reasoning": "先分析代码地图",
                "events": [{"type": "tool_call", "data": {"name": "read_file", "path": "web/src/App.vue"}}],
                "usage": {"total_tokens": 120},
                "model": "mock-dev-model",
                "snapshot_id": "snap-test-001",
            }

        async def inject(self, session_id: str, prompt: str) -> bool:
            self.injected.append((session_id, prompt))
            return True

        async def stop(self, session_id: str) -> None:
            return None

        async def close(self) -> None:
            return None

    client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")
    main_mod.app.state.dev_engine = _FakeDevEngine()
    headers = {"Origin": "http://127.0.0.1:8620"}

    # 状态与预设接口
    st = client.get("/api/dev/status")
    check("GET /api/dev/status 返回默认 plan_first", st.status_code == 200 and st.json()["data"]["mode"] == "plan_first")

    p_create = client.post(
        "/api/dev/presets",
        json={"name": "路由自建规则", "kind": "rule", "prompt_text": "新增接口必须带注释。"},
        headers=headers,
    )
    check("POST /api/dev/presets 创建成功(201)", p_create.status_code == 201)
    rule_id = p_create.json()["data"]["id"]

    # 创建会话
    s_create = client.post(
        "/api/dev/sessions",
        json={"title": "测试二开会话", "custom_rule_ids": [rule_id]},
        headers=headers,
    )
    check("POST /api/dev/sessions 默认模式为 plan_first", (
        s_create.status_code == 201 and s_create.json()["data"]["mode"] == "plan_first"
    ))
    sid = s_create.json()["data"]["id"]

    # 置顶 / 归档 / 恢复 / 改规则
    p_resp = client.patch(f"/api/dev/sessions/{sid}", json={"pinned": True, "mode": "auto_edit"}, headers=headers)
    check("PATCH /api/dev/sessions 置顶并切 auto_edit 成功", (
        p_resp.status_code == 200
        and p_resp.json()["data"]["pinned"] is True
        and p_resp.json()["data"]["mode"] == "auto_edit"
    ))

    # 发消息 SSE 流并验证内容落盘且对疑似密钥脱敏
    with mock.patch("app.engine.ops_dsh_runner.scrub_secrets", side_effect=lambda s: str(s).replace(fake_secret, "***")):
        sse_resp = client.post(f"/api/dev/sessions/{sid}/messages", json={"content": "新增一个统计接口"}, headers=headers)
        check("POST /api/dev/sessions/{id}/messages 返回 text/event-stream", (
            sse_resp.status_code == 200 and "text/event-stream" in sse_resp.headers.get("content-type", "")
        ))
        detail = client.get(f"/api/dev/sessions/{sid}")
        msgs = detail.json()["data"]["messages"]
        check("会话落盘 2 条消息且高置信秘钥已脱敏", (
            len(msgs) == 2 and fake_secret not in msgs[1]["content"] and "***" in msgs[1]["content"]
        ))

    # 全文检索
    sr = client.get("/api/dev/sessions/search", params={"q": "统计接口"})
    check("GET /api/dev/sessions/search 命中刚发送的会话", (
        sr.status_code == 200 and len(sr.json()["data"]) >= 1 and sr.json()["data"][0]["session_id"] == sid
    ))

    # 删除会话
    d_resp = client.delete(f"/api/dev/sessions/{sid}", headers=headers)
    check("DELETE /api/dev/sessions/{id} 删除成功", d_resp.status_code == 200 and d_resp.json()["data"]["deleted"] is True)


def main() -> int:
    try:
        test_presets_and_prompt_injection()
        test_pinned_baseline_and_recovery()
        test_dev_routes_and_streaming()
    finally:
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    print(f"\n二次开发工作台测试：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
