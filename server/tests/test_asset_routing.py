"""Skill / Agent 角色启停开关、场景默认绑定与对话路由回归测试。

纯本地隔离测试：数据库、链接农场与工作区镜像全部落临时目录，不触碰真实数据。
运行方式：
    cd server && ../.venv/bin/python tests/test_asset_routing.py
"""
import sys
import tempfile
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


TMP = Path(tempfile.mkdtemp(prefix="qxc-routing-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

from app.contract import QxcRoute, handlers as contract_handlers  # noqa: E402
from app.engine import dsh_runner as runner  # noqa: E402
from app.plugins import mount as plugin_mount  # noqa: E402
from app.routers import workshop as workshop_router  # noqa: E402
from app.services import asset_routing_service as routing_svc  # noqa: E402
from app.services import workshop_service as ws  # noqa: E402

plugin_mount.SKILLS_FARM = TMP / "dsh_home" / "skills"
runner.DSH_HOME = TMP / "dsh_home"
runner.WORKSPACE_ROOT = TMP / "workspace"

print("== 1. 默认 8 场景与初始全启用状态 ==")
state0 = routing_svc.get_routing_state()
scene_ids = [s["id"] for s in state0["scenes"]]
check(
    "默认包含 8 个全覆盖核心场景",
    scene_ids == [
        "prematch", "intel", "postmatch", "plain",
        "market", "daily_board", "data_prep", "default_chat",
    ],
    str(scene_ids),
)
check(
    "8 个场景全部预设了非空默认 Skill 与默认专家角色",
    all(bool(s["default_skill"]) and bool(s["default_agent"]) for s in state0["scenes"]),
    str([(s["id"], s["default_skill"], s["default_agent"]) for s in state0["scenes"]]),
)
check("初始无停用 Skill 与 Agent", state0["disabled_skills"] == [] and state0["disabled_agents"] == [])
skills0 = ws.list_skills()
agents0 = ws.list_agents()
check("list_skills 附带 enabled/toggleable 字段", all("enabled" in s and "toggleable" in s for s in skills0))
check("list_agents 附带 enabled/toggleable 字段", all("enabled" in a and "toggleable" in a for a in agents0))

print("== 2. Skill / Agent 启停开关与引擎链接农场/工作区镜像同步 ==")
plugin_mount.sync_skill_farm()
runner._ensure_asset_links()
farm_link = plugin_mount.SKILLS_FARM / "football-market-shift"
role_mirror = runner.WORKSPACE_ROOT / runner.AGENT_ROLES_DIRNAME / "football-agent-roles" / "intel-verifier.md"
check("初始链接农场包含 football-market-shift", farm_link.is_symlink() or farm_link.exists())
check("初始角色镜像包含 intel-verifier.md", role_mirror.is_file())

off_skill_state = routing_svc.set_asset_enabled("skill", "football-market-shift", False)
check("停用 Skill 后记录在 disabled_skills", "football-market-shift" in off_skill_state["disabled_skills"])
check("停用 Skill 后链接农场软链被摘除", not (plugin_mount.SKILLS_FARM / "football-market-shift").exists())
skills_after_off = {s["key"]: s for s in ws.list_skills()}
check("list_skills 反映停用状态", skills_after_off["football-market-shift"]["enabled"] is False)

off_agent_state = routing_svc.set_asset_enabled("agent", "football-agent-roles/intel-verifier", False)
check("停用 Agent 角色后记录在 disabled_agents", "football-agent-roles/intel-verifier" in off_agent_state["disabled_agents"])
check("停用 Agent 角色后工作区镜像被清除", not role_mirror.exists())
check(
    "同 Skill 下未停用的其他角色镜像保留",
    (runner.WORKSPACE_ROOT / runner.AGENT_ROLES_DIRNAME / "football-agent-roles" / "data-officer.md").is_file(),
)

# 保留项禁止停用
try:
    routing_svc.set_asset_enabled("skill", ws.USER_AGENTS_SKILL, False)
    reserved_skill_blocked = False
except ws.WorkshopError as exc:
    reserved_skill_blocked = exc.kind == "reserved"
try:
    routing_svc.set_asset_enabled("agent", "orchestrator", False)
    reserved_agent_blocked = False
except ws.WorkshopError as exc:
    reserved_agent_blocked = exc.kind == "reserved"
check("保留宿主 user-agents 拒绝停用", reserved_skill_blocked)
check("保留主编排者 orchestrator 拒绝停用", reserved_agent_blocked)

# 恢复启用
routing_svc.set_asset_enabled("skill", "football-market-shift", True)
routing_svc.set_asset_enabled("agent", "football-agent-roles/intel-verifier", True)
check("重新启用 Skill 后软链恢复", (plugin_mount.SKILLS_FARM / "football-market-shift").exists())
check("重新启用 Agent 后镜像恢复", role_mirror.is_file())

print("== 3. 场景默认绑定校验、保存与重置 ==")
saved_state = routing_svc.save_scene_bindings(
    {
        "prematch": {"skill_key": "football-h2h-focus", "agent_key": "football-agent-roles/data-officer"},
        "default_chat": {"skill_key": "football-match-brief", "agent_key": ""},
    }
)
check(
    "场景绑定保存生效",
    saved_state["bindings"]["prematch"]["skill_key"] == "football-h2h-focus"
    and saved_state["bindings"]["prematch"]["agent_key"] == "football-agent-roles/data-officer"
    and saved_state["bindings"]["default_chat"]["skill_key"] == "football-match-brief",
)

# 停用状态下不允许绑定
routing_svc.set_asset_enabled("skill", "football-h2h-focus", False)
try:
    routing_svc.save_scene_bindings({"prematch": {"skill_key": "football-h2h-focus", "agent_key": ""}})
    disabled_bind_rejected = False
except ws.WorkshopError as exc:
    disabled_bind_rejected = exc.kind == "field"
check("已停用的 Skill 不允许新绑定到场景", disabled_bind_rejected)

# 恢复并测试重置
routing_svc.set_asset_enabled("skill", "football-h2h-focus", True)
reset_state = routing_svc.save_scene_bindings({}, reset=True)
check(
    "重置恢复 8 场景推荐默认绑定",
    reset_state["bindings"]["prematch"]["skill_key"] == "football-match-research"
    and reset_state["bindings"]["prematch"]["agent_key"] == "football-multi-agent-research/analyst"
    and reset_state["bindings"]["default_chat"]["skill_key"] == "football-match-research"
    and reset_state["bindings"]["default_chat"]["agent_key"] == "football-agent-roles/lead-writer",
)

print("== 4. 优先级路由与双模提示词拼装 ==")
routing_svc.save_scene_bindings(
    {
        "prematch": {"skill_key": "football-h2h-focus", "agent_key": "football-agent-roles/data-officer"},
        "default_chat": {"skill_key": "football-match-brief", "agent_key": ""},
    }
)
sel_manual = routing_svc.resolve_effective_selection(
    "football-injury-watch",
    "football-agent-roles/intel-verifier",
    template_key="prematch",
    pack_kind="prematch",
)
check(
    "手动指定优先级高于场景绑定",
    sel_manual["source"] == "manual"
    and sel_manual["skill_key"] == "football-injury-watch"
    and sel_manual["agent_key"] == "football-agent-roles/intel-verifier",
)

sel_scene = routing_svc.resolve_effective_selection(None, None, template_key="prematch", pack_kind="prematch")
check(
    "未手动指定时命中对应场景绑定",
    sel_scene["source"] == "scene"
    and sel_scene["scene_id"] == "prematch"
    and sel_scene["skill_key"] == "football-h2h-focus",
)

sel_default = routing_svc.resolve_effective_selection(None, None)
check(
    "无模板且无手选时回落 default_chat 绑定",
    sel_default["source"] == "scene"
    and sel_default["scene_id"] == "default_chat"
    and sel_default["skill_key"] == "football-match-brief",
)

# 停用被手动指定的资产会自动过滤
routing_svc.set_asset_enabled("skill", "football-injury-watch", False)
sel_filtered = routing_svc.resolve_effective_selection("football-injury-watch", None, template_key="prematch")
check(
    "手选已停用资产时自动跳过并回退有效路径",
    sel_filtered["skill_key"] != "football-injury-watch" and sel_filtered["source"] == "scene",
)
routing_svc.set_asset_enabled("skill", "football-injury-watch", True)

prompt_agent, meta_agent = routing_svc.build_selection_prompt(
    "football-match-research", "football-agent-roles/data-officer", mode="agent", source="manual"
)
prompt_direct, meta_direct = routing_svc.build_selection_prompt(
    "football-match-research", "football-agent-roles/data-officer", mode="direct", source="scene", scene_id="prematch"
)
check(
    "agent 模式提示词含工作区镜像路径与 Skill/角色正文",
    "agent-roles/football-agent-roles/data-officer.md" in prompt_agent and bool(meta_agent.get("summary")),
)
check(
    "direct 模式提示词含直接问答方法论指令",
    "直接问答" in prompt_direct and "赛前分析" in meta_direct.get("summary", ""),
)

print("== 5. FastAPI /api/workshop/routing* 契约与错误码 ==")
app = FastAPI()
app.include_router(workshop_router.router)
contract_handlers.install(app)
client = TestClient(app, base_url="http://127.0.0.1:8620")

check(
    "新增路由使用 QxcRoute",
    all(isinstance(r, QxcRoute) for r in workshop_router.router.routes if getattr(r, "path", "").startswith("/api/")),
)
r_get = client.get("/api/workshop/routing")
check("GET /api/workshop/routing 返回统一外壳且含 8 场景", r_get.status_code == 200 and len(r_get.json()["data"]["scenes"]) == 8)

r_tog = client.put("/api/workshop/routing/toggle", json={"kind": "skill", "key": "football-compare", "enabled": False})
check("PUT /api/workshop/routing/toggle 成功停用", r_tog.status_code == 200 and "football-compare" in r_tog.json()["data"]["disabled_skills"])
client.put("/api/workshop/routing/toggle", json={"kind": "skill", "key": "football-compare", "enabled": True})

r_res = client.put("/api/workshop/routing/toggle", json={"kind": "agent", "key": "orchestrator", "enabled": False})
check("停用保留项返回 409 WORKSHOP_RESERVED_ASSET", r_res.status_code == 409 and r_res.json()["error"]["type"] == "WORKSHOP_RESERVED_ASSET")

r_bind = client.put("/api/workshop/routing/bindings", json={"bindings": {}, "reset": True})
check("PUT /api/workshop/routing/bindings 重置成功", r_bind.status_code == 200)

print("== 6. 五类内置资产本地覆写与一键恢复默认闭环 ==")
from app.engine import rules_loader  # noqa: E402
from app.services import asset_override_service as ov_svc  # noqa: E402
from app.services import builtin_prompts, report_prompts_service as rp_svc  # noqa: E402

builtin_prompts.seed_builtin_prompts()
rules_loader.MERGED_PATCH = TMP / "merged-ov.patch.yml"
rules_loader._CACHE["key"] = None

# 6.1 内置 Skill 覆写 → 链接农场与 list_skills 生效 → 恢复默认
orig_skill = client.get("/api/workshop/overrides/detail", params={"kind": "skill", "key": "football-compare"}).json()["data"]
r_sv_sk = client.put("/api/workshop/overrides", json={
    "kind": "skill",
    "key": "football-compare",
    "name": "足球横向比较（自定义版）",
    "description": orig_skill["description"],
    "when_to_use": orig_skill["when_to_use"],
    "body": "自定义比较流程正文",
})
check("Skill 覆写保存成功且 customized=true", r_sv_sk.status_code == 200 and r_sv_sk.json()["data"]["customized"] is True)
check("list_skills 读到覆写名称", any(s["key"] == "football-compare" and "自定义版" in s["name"] and s["customized"] for s in ws.list_skills()))
check("engine-assets 原件未被改写", "自定义比较流程正文" not in (runner.ENGINE_ASSETS / "skills" / "football-compare" / "SKILL.md").read_text(encoding="utf-8"))
r_rst_sk = client.delete("/api/workshop/overrides", params={"kind": "skill", "key": "football-compare"})
check("Skill 恢复默认后 customized=false", r_rst_sk.status_code == 200 and r_rst_sk.json()["data"]["customized"] is False)

# 6.2 内置 Agent 角色覆写 → 工作区镜像生效 → 恢复默认
r_sv_ag = client.put("/api/workshop/overrides", json={
    "kind": "agent",
    "key": "football-agent-roles/data-officer",
    "name": "数据官（自定义）",
    "body": "自定义数据官职责说明",
})
check("Agent 覆写保存成功且工作区镜像同步", r_sv_ag.status_code == 200 and "自定义数据官职责说明" in (runner.WORKSPACE_ROOT / runner.AGENT_ROLES_DIRNAME / "football-agent-roles" / "data-officer.md").read_text(encoding="utf-8"))
client.delete("/api/workshop/overrides", params={"kind": "agent", "key": "football-agent-roles/data-officer"})
check("Agent 恢复默认后镜像还原", "自定义数据官职责说明" not in (runner.WORKSPACE_ROOT / runner.AGENT_ROLES_DIRNAME / "football-agent-roles" / "data-officer.md").read_text(encoding="utf-8"))

# 6.3 内置规则覆写 → rules_loader 生效 → 恢复默认
r_sv_rl = client.put("/api/workshop/overrides", json={
    "kind": "rule",
    "key": "01-expression",
    "name": "表达口径（自定义测试）",
    "body": "自定义规则测试条款",
})
check("规则覆写保存成功且 rules_loader 读取生效", r_sv_rl.status_code == 200 and "自定义规则测试条款" in rules_loader.load_rules_text())
client.delete("/api/workshop/overrides", params={"kind": "rule", "key": "01-expression"})
check("规则恢复默认后还原", "自定义规则测试条款" not in rules_loader.load_rules_text())

# 6.4 内置报告模板覆写 → report_prompts_service 生效 → 恢复默认
r_sv_rp = client.put("/api/workshop/overrides", json={
    "kind": "report_template",
    "key": "plain",
    "title": "通俗解读（自定义版）",
    "description": "定制通俗解读模板",
    "needs_pack": False,
    "pack_kind": "plain",
    "body": "这是一份不少于二十字的自定义通俗解读报告模板正文内容。",
})
check("报告模板覆写保存成功且 template_prompt 读取生效", r_sv_rp.status_code == 200 and rp_svc.template_prompt("plain")["title"] == "通俗解读（自定义版）" and rp_svc.template_prompt("plain")["customized"] is True)
client.delete("/api/workshop/overrides", params={"kind": "report_template", "key": "plain"})
check("报告模板恢复默认后还原", rp_svc.template_prompt("plain")["customized"] is False)

# 6.5 内置快捷 Prompt 覆写 → list_prompts 生效 → 恢复默认
r_sv_pr = client.put("/api/workshop/overrides", json={
    "kind": "prompt",
    "key": "b01",
    "name": "今晚焦点（定制）",
    "content": "定制快捷指令正文内容",
})
check("快捷 Prompt 覆写保存成功", r_sv_pr.status_code == 200 and r_sv_pr.json()["data"]["customized"] is True)
check("list_prompts 展示定制文案", any(p["builtin_key"] == "b01" and p["name"] == "今晚焦点（定制）" and p["customized"] for p in ws.list_prompts()))
client.delete("/api/workshop/overrides", params={"kind": "prompt", "key": "b01"})
check("快捷 Prompt 恢复默认后还原", any(p["builtin_key"] == "b01" and not p["customized"] for p in ws.list_prompts()))

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
