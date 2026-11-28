"""内置资产第二批回归：角色档案镜像 + 新 Skill 契约 + 工坊规则只读展示。

纯本地测试：工作区/领域库全部落临时目录，不触碰真实数据。
运行方式：
    cd server && ../.venv/bin/python tests/test_batch2_assets.py
"""
import os
import re
import sys
import tempfile
import time
from pathlib import Path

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


TMP = Path(tempfile.mkdtemp(prefix="qxc-batch2-"))
# 数据路径与**真实内置资产**都要隔离：本套件会在 user-agents 下创建/删除探针角色
# 并刷新宿主索引，直接跑会改写用户真实资产（审计确认）。见 tests/_iso.py。
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

from app.engine import dsh_runner as runner  # noqa: E402
from app.services import workshop_service as ws  # noqa: E402

ENGINE_ASSETS = runner.ENGINE_ASSETS
SKILLS_DIR = ENGINE_ASSETS / "skills"
KEEP = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

print("== Skill 契约（全量内置）==")
bad_name, bad_fm = [], []
for d in sorted(SKILLS_DIR.iterdir()):
    skill_md = d / "SKILL.md"
    if not d.is_dir() or not skill_md.exists():
        continue
    text = skill_md.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        bad_fm.append(f"{d.name}(无 frontmatter)")
        continue
    fm = dict(
        (ln.split(":", 1)[0].strip(), ln.split(":", 1)[1].strip())
        for ln in m.group(1).splitlines() if ":" in ln
    )
    if fm.get("name") != d.name or not KEEP.match(d.name):
        bad_name.append(f"{d.name}->{fm.get('name')}")
    if not fm.get("description"):
        bad_fm.append(f"{d.name}(缺 description)")
check("全部 Skill 的 name == 目录名且 kebab 合法", not bad_name, str(bad_name))
check("全部 Skill 均有 description", not bad_fm, str(bad_fm))

print("== 第二批新增 Skill ==")
for key in ("football-h2h-focus", "football-league-scan", "football-data-merge"):
    check(f"{key} 已装且 H1 显示名存在",
          (SKILLS_DIR / key / "SKILL.md").exists()
          and (SKILLS_DIR / key / "SKILL.md").read_text(encoding="utf-8").count("\n# ") >= 1)

merge_text = (SKILLS_DIR / "football-data-merge" / "SKILL.md").read_text(encoding="utf-8")
check("多源对齐技能引用个人数据字典", "PERSONAL_DATA_DICTIONARY" in merge_text)
check("多源对齐技能声明自然键口径", "自然键" in merge_text)

print("== 内置 Agent 角色 ==")
roles_dir = SKILLS_DIR / "football-agent-roles" / "roles"
role_files = sorted(p.name for p in roles_dir.glob("*.md")) if roles_dir.is_dir() else []
check("football-agent-roles 含 4 个角色档案",
      role_files == ["data-officer.md", "intel-verifier.md", "lead-writer.md", "market-observer.md"],
      str(role_files))
host = (SKILLS_DIR / "football-agent-roles" / "SKILL.md").read_text(encoding="utf-8")
check("宿主 Skill 列全 4 个角色且指向工作区镜像路径",
      all(f"agent-roles/football-agent-roles/{r}" in host for r in role_files))

agents = ws.list_agents()
builtin_roles = [a for a in agents if a["key"].startswith("football-agent-roles/")]
check("工坊 Agent 清单收录 4 个内置角色", len(builtin_roles) == 4, str([a["key"] for a in builtin_roles]))
check("内置角色只读（不可编辑）", all(not a["editable"] for a in builtin_roles))
check("角色显示名去掉「角色：」前缀",
      all(not a["name"].startswith("角色") for a in builtin_roles), str([a["name"] for a in builtin_roles]))

print("== 角色档案工作区镜像（修存量 multi-agent 读不到角色的 bug）==")
runner.DSH_HOME = TMP / "dsh_home"
runner.WORKSPACE_ROOT = TMP / "workspace"
runner._ensure_asset_links()
mirror = runner.WORKSPACE_ROOT / runner.AGENT_ROLES_DIRNAME
check("multi-agent 三角色已镜像",
      sorted(p.name for p in (mirror / "football-multi-agent-research").glob("*.md"))
      == ["analyst.md", "data-collector.md", "reviewer.md"])
check("内置 4 角色已镜像",
      len(list((mirror / "football-agent-roles").glob("*.md"))) == 4)
check("镜像内容与源一致",
      (mirror / "football-agent-roles" / "data-officer.md").read_text(encoding="utf-8")
      == (roles_dir / "data-officer.md").read_text(encoding="utf-8"))

mt_before = (mirror / "football-agent-roles" / "data-officer.md").stat().st_mtime
time.sleep(0.01)
runner._ensure_asset_links()
check("二次调用幂等（未重复覆盖）",
      (mirror / "football-agent-roles" / "data-officer.md").stat().st_mtime == mt_before)

ma = (SKILLS_DIR / "football-multi-agent-research" / "SKILL.md").read_text(encoding="utf-8")
check("存量 multi-agent 已改用可读镜像路径",
      "agent-roles/football-multi-agent-research/data-collector.md" in ma
      and "档案在本 skill 目录下" not in ma)

print("== 记忆种子结构化 ==")
seed = (ENGINE_ASSETS / "memory" / "MEMORY.md").read_text(encoding="utf-8")
for sec in ("用户偏好", "研判风格", "常用关注球队", "教训与纠错"):
    check(f"种子含分区「{sec}」", f"## {sec}" in seed)
mem_skill = (SKILLS_DIR / "football-memory" / "SKILL.md").read_text(encoding="utf-8")
check("记忆 Skill 已写明分区口径", "四个分区" in mem_skill or "四个分区组织" in mem_skill)

print("== 工坊内置规则只读展示 ==")
rules = ws.list_rules()
check("内置规则 7 条", len(rules) == 7, f"got {len(rules)}")
check("规则提供显示名与正文", all(r["name"] and r["body"] and r["file"].endswith(".md") for r in rules))
check("致命底线词不出现在规则正文以外的展示字段",
      all("稳胆" not in r["name"] for r in rules))
from app.routers import workshop as wr  # noqa: E402

check("工坊路由暴露 /api/workshop/rules",
      any(getattr(r, "path", "") == "/api/workshop/rules" for r in wr.router.routes))

# 响应体契约：/api/workshop 全部端点走统一外壳（成功 {code,msg,data,ai_note,request_id}，
# 失败 data=null 且带 error.type）。失败原因必须被区分，不能一律 400。
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.contract import QxcRoute, handlers as contract_handlers  # noqa: E402

_probe_app = FastAPI()
_probe_app.include_router(wr.router)
contract_handlers.install(_probe_app)
_probe = TestClient(_probe_app, base_url="http://127.0.0.1:8620")

check("工坊路由全部使用 QxcRoute",
      all(isinstance(r, QxcRoute) for r in wr.router.routes if getattr(r, "path", "").startswith("/api/")),
      str([r.path for r in wr.router.routes if not isinstance(r, QxcRoute)]))
_rules_resp = _probe.get("/api/workshop/rules")
_rules_body = _rules_resp.json()
check("/api/workshop/rules 响应体是统一外壳且 data 为规则数组",
      _rules_resp.status_code == 200
      and {"code", "msg", "data", "ai_note", "request_id"} <= set(_rules_body)
      and isinstance(_rules_body["data"], list) and len(_rules_body["data"]) == 7
      and bool(_rules_body["ai_note"]),
      _rules_resp.text[:200])
_missing = _probe.get("/api/workshop/skills/definitely-not-installed")
_missing_body = _missing.json()
check("工坊失败响应 data=null 且错误类型为 WORKSHOP_ASSET_NOT_FOUND",
      _missing.status_code == 404 and _missing_body["data"] is None
      and _missing_body["error"]["type"] == "WORKSHOP_ASSET_NOT_FOUND"
      and bool(_missing_body["error"]["fix"]),
      _missing.text[:200])
_ro = _probe.put("/api/workshop/skills/football-h2h-focus",
                 json={"name": "改名", "description": "改", "when_to_use": "", "body": "正文"})
check("改内置 Skill 的错误码是 WORKSHOP_BUILTIN_READONLY（不是笼统 400）",
      _ro.status_code == 409 and _ro.json()["error"]["type"] == "WORKSHOP_BUILTIN_READONLY",
      _ro.text[:200])

print("== 审核修复回归（2026-10-05）==")
# A1：用户自建角色的宿主索引必须指工作区镜像路径（skill 目录引擎 read 不可达）
try:
    ws.create_agent("audit-probe", "审核探针", "# 角色：审核探针\n\n回归探针用，随测随删。")
    # 用户自建资产落数据根（engine-assets 只读），宿主 Skill 由程序生成
    host_skill = ws.USER_SKILLS_DIR / "user-agents" / "SKILL.md"
    ua = host_skill.read_text(encoding="utf-8")
    check("用户角色索引指向工作区镜像路径",
          "agent-roles/user-agents/audit-probe.md" in ua and "`roles/audit-probe.md`" not in ua)
    check("宿主 Skill 写在用户数据根而非 engine-assets",
          host_skill.exists() and not (SKILLS_DIR / "user-agents" / "SKILL.md").exists())
    check("自建角色档案写在 user-assets/agents",
          (ws.USER_AGENTS_DIR / "audit-probe.md").exists())
    # 自建角色的镜像必须真的在工作区里（主 Agent 只能 read 工作区相对路径）
    runner._ensure_asset_links()
    check("自建角色已镜像到工作区 agent-roles/user-agents",
          (runner.WORKSPACE_ROOT / runner.AGENT_ROLES_DIRNAME / "user-agents" / "audit-probe.md").exists())
finally:
    ws.delete_agent("audit-probe")

# A2：老安装的单行 MEMORY.md 种子可被新模板安全替换；用户写过的索引不碰
mem_ws = runner.WORKSPACE_ROOT / "memory"
mem_ws.mkdir(parents=True, exist_ok=True)
(mem_ws / "MEMORY.md").write_text("# MEMORY\n", encoding="utf-8")
runner._ensure_asset_links()
check("老安装单行记忆索引升级为四分区模板",
      "## 用户偏好" in (mem_ws / "MEMORY.md").read_text(encoding="utf-8"))
(mem_ws / "MEMORY.md").write_text("# MEMORY\n\n## 用户偏好\n\n- [测试](x.md) — 用户写过\n", encoding="utf-8")
runner._ensure_asset_links()
check("用户已写的记忆索引不被覆盖",
      "用户写过" in (mem_ws / "MEMORY.md").read_text(encoding="utf-8"))

# C：措辞合规闸——内置资产零「盘口」残留（开源规则禁用词）
pk_hits = [str(p.relative_to(ENGINE_ASSETS)) for p in ENGINE_ASSETS.rglob("*.md")
           if "盘口" in p.read_text(encoding="utf-8")]
check("内置资产零「盘口」措辞", not pk_hits, str(pk_hits))

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
