"""用户自建资产落点回归：迁移 / 新落点写入 / 三源链接农场与冲突标注 / 引擎可发现。

覆盖点（对应「用户资产迁出 engine-assets」改造）：
1. 首次启动迁移：engine-assets/skills 下带 .qxc-user 的 Skill 与 user-agents 下的自制角色
   一次性移到数据根 user-assets/，原位置删除；重复执行幂等（不重复搬、不覆盖）。
2. 新建 Skill / 角色只写 data/user-assets/，engine-assets 一个文件都不新增。
3. 链接农场三来源（内置 / 用户 / 已装插件）+ 同名冲突：内置优先，用户同名资产不覆盖内置，
   工坊列表用 conflict=true 如实标注。
4. 引擎可发现：DSH_HOME/skills 下的软链目标指向新落点，宿主 Skill 与角色工作区镜像就位。

隔离：数据与资产全部落临时目录（tests/_iso.py），不触碰真实 data/ 与 engine-assets/。
运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_user_assets_root.py
"""
import json
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))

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


TMP = Path(tempfile.mkdtemp(prefix="qxc-user-assets-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

from app.engine import dsh_runner as runner  # noqa: E402
from app.plugins import mount as plugins_mount  # noqa: E402
from app.plugins import registry as plugin_registry  # noqa: E402
from app.services import workshop_service as ws  # noqa: E402

BUILTIN_SKILLS = ws.BUILTIN_SKILLS_DIR
USER_SKILLS = ws.USER_SKILLS_DIR
USER_AGENTS = ws.USER_AGENTS_DIR
ASSETS_ROOT = runner.ENGINE_ASSETS


def snapshot(root: Path) -> set[str]:
    """目录下全部文件的相对路径集合（用于「一个文件都没新增」这类断言）。"""
    if not root.is_dir():
        return set()
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() or p.is_symlink()}


def skill_md(key: str, desc: str = "回归探针技能") -> str:
    """拼一份 frontmatter 合法的 SKILL.md（name 必须等于目录名）。"""
    return f"---\nname: {key}\ndescription: {desc}\n---\n\n# {key}\n\n只用于回归测试。\n"


# ---------------------------------------------------------------------------
# 1. 旧布局迁移（造旧布局 → 迁移 → 新位置在、旧位置没了 → 幂等）
# ---------------------------------------------------------------------------
print("== 1. 首次启动迁移（旧布局 → 数据根）==")

legacy_skill = BUILTIN_SKILLS / "zz-legacy-skill"
legacy_skill.mkdir(parents=True)
(legacy_skill / "SKILL.md").write_text(skill_md("zz-legacy-skill"), encoding="utf-8")
(legacy_skill / ws.MARKER_NAME).write_text("qxc-workshop-user-asset\n", encoding="utf-8")

legacy_host = BUILTIN_SKILLS / ws.USER_AGENTS_SKILL
(legacy_host / ws.ROLES_DIRNAME).mkdir(parents=True)
(legacy_host / "SKILL.md").write_text(skill_md(ws.USER_AGENTS_SKILL), encoding="utf-8")
(legacy_host / ws.MARKER_NAME).write_text("qxc-workshop-user-asset\n", encoding="utf-8")
(legacy_host / ws.ROLES_DIRNAME / "zz-legacy-role.md").write_text(
    "# 角色：旧布局探针角色\n\n迁移前写在 engine-assets 下的自制角色。\n", encoding="utf-8")

result = ws.migrate_legacy_user_assets()
check("迁移返回被搬的 Skill 与角色清单",
      result["skills"] == ["zz-legacy-skill"] and result["agents"] == ["zz-legacy-role"],
      str(result))
check("注意：宿主目录结果字段存在", "host_removed" in result, str(result))
check("Skill 已落到 user-assets/skills 且保留 .qxc-user 标记",
      (USER_SKILLS / "zz-legacy-skill" / "SKILL.md").is_file()
      and (USER_SKILLS / "zz-legacy-skill" / ws.MARKER_NAME).is_file())
check("角色已落到 user-assets/agents/<key>.md",
      (USER_AGENTS / "zz-legacy-role.md").is_file())
check("旧 Skill 目录已从 engine-assets 删除", not legacy_skill.exists())
check("旧 user-agents 宿主目录已从 engine-assets 删除", not legacy_host.exists())
check("宿主 Skill 按新落点重建",
      (USER_SKILLS / ws.USER_AGENTS_SKILL / "SKILL.md").is_file())
host_text = (USER_SKILLS / ws.USER_AGENTS_SKILL / "SKILL.md").read_text(encoding="utf-8")
check("宿主索引指向工作区镜像路径",
      "agent-roles/user-agents/zz-legacy-role.md" in host_text, host_text[:200])

before_second = (snapshot(USER_SKILLS), snapshot(USER_AGENTS))
second = ws.migrate_legacy_user_assets()
check("重复执行幂等：无新增搬运",
      second["skills"] == [] and second["agents"] == [] and second["host_removed"] is False,
      str(second))
check("重复执行后目录内容未变化",
      (snapshot(USER_SKILLS), snapshot(USER_AGENTS)) == before_second)

migrated = ws.get_skill("zz-legacy-skill")
check("迁移后的 Skill 视为用户自建（可编辑）", migrated["user"] is True and migrated["editable"] is True,
      str(migrated))
check("迁移后的角色出现在角色清单且可编辑",
      any(a["key"] == "user-agents/zz-legacy-role" and a["editable"] for a in ws.list_agents()))

# ---------------------------------------------------------------------------
# 2. 新建只写数据根：engine-assets 零新增文件
# ---------------------------------------------------------------------------
print("== 2. 新建 Skill / 角色只写数据根（engine-assets 只读）==")
assets_before = snapshot(ASSETS_ROOT)

created = ws.create_skill("zz-new-skill", "新落点探针", "回归测试用", "仅测试", "第一步：核对数据源。")
check("新建 Skill 返回自建详情", created["key"] == "zz-new-skill" and created["user"] is True, str(created))
check("SKILL.md 写在 user-assets/skills/<key>/",
      (USER_SKILLS / "zz-new-skill" / "SKILL.md").is_file())
check("新目录带 .qxc-user 标记与 .gitignore",
      (USER_SKILLS / "zz-new-skill" / ws.MARKER_NAME).is_file()
      and (USER_SKILLS / "zz-new-skill" / ws.GITIGNORE_NAME).is_file())
check("frontmatter name == 目录名（引擎硬要求）",
      "\nname: zz-new-skill\n" in
      (USER_SKILLS / "zz-new-skill" / "SKILL.md").read_text(encoding="utf-8").split("---")[1])
check("engine-assets 下没有被写入任何同名 Skill", not (BUILTIN_SKILLS / "zz-new-skill").exists())

ws.create_agent("zz-new-role", "新落点探针角色", "你负责挑刺，逐条找反例。")
check("角色档案写在 user-assets/agents/<key>.md", (USER_AGENTS / "zz-new-role.md").is_file())
check("编辑与删除都作用于新落点",
      ws.update_agent("zz-new-role", "改名", "新分工")["name"] == "改名")
check("engine-assets 在新建/编辑期间零新增文件",
      snapshot(ASSETS_ROOT) == assets_before,
      str(sorted(snapshot(ASSETS_ROOT) - assets_before))[:300])

# ---------------------------------------------------------------------------
# 3. 链接农场三来源 + 同名冲突（内置优先）
# ---------------------------------------------------------------------------
print("== 3. 链接农场：内置 / 用户 / 商店三来源与冲突标注 ==")
# 已装插件来源：造一份插件安装目录（versions/<ver> + current 软链）+ 登记项，
# 链接农场应当把它的 skills 组件挂上来（与旧「商店安装」同一优先级：可覆盖同名内置）。
plugin_root = plugin_registry.plugin_root("zz-plugin-skill")
store_skill = plugin_root / "versions" / "1.0.0" / "skills" / "zz-store-skill"
store_skill.mkdir(parents=True)
(store_skill / "SKILL.md").write_text(skill_md("zz-store-skill", "插件探针技能"), encoding="utf-8")
(store_skill.parent.parent / "qxc-plugin.json").write_text(
    json.dumps({"manifest_version": 2, "id": "zz-plugin-skill"}, ensure_ascii=False), encoding="utf-8")
(plugin_root / "current").symlink_to(plugin_root / "versions" / "1.0.0", target_is_directory=True)
plugin_registry.upsert("zz-plugin-skill", {
    "name": "插件来源探针", "version": "1.0.0", "level": 1, "enabled": True, "source": "local",
    "sha256": "", "signed": False, "manifest": {
        "manifest_version": 2, "id": "zz-plugin-skill",
        "components": {"skills": ["skills/zz-store-skill"]},
        "permissions": {"secrets": [], "network_hosts": []},
    },
})

# 同名冲突：用户手工造一个与内置同名的 Skill（工坊新建会拒绝同名，这里直接造盘验证挂载优先级）
shadow = USER_SKILLS / "football-memory"
shadow.mkdir(parents=True, exist_ok=True)
(shadow / "SKILL.md").write_text(skill_md("football-memory", "与内置同名的用户探针"), encoding="utf-8")
(shadow / ws.MARKER_NAME).write_text("qxc-workshop-user-asset\n", encoding="utf-8")

changed = plugins_mount.sync_skill_farm()
farm = plugins_mount.SKILLS_FARM
check("农场重建有变更", changed > 0, str(changed))

builtin_keys = {d.name for d in BUILTIN_SKILLS.iterdir() if (d / "SKILL.md").exists()}
missing = {k for k in builtin_keys if not (farm / k).exists()}
check("内置来源全部挂载", not missing, str(missing))
check("用户来源已挂载（目标指向数据根）",
      (farm / "zz-new-skill").is_symlink()
      and (farm / "zz-new-skill").resolve() == (USER_SKILLS / "zz-new-skill").resolve(),
      str((farm / "zz-new-skill").resolve() if (farm / "zz-new-skill").exists() else "缺失"))
check("插件来源已挂载（目标指向 data/plugins/<id>/current）",
      (farm / "zz-store-skill").is_symlink()
      and (farm / "zz-store-skill").resolve() == store_skill.resolve(),
      str((farm / "zz-store-skill").resolve() if (farm / "zz-store-skill").exists() else "缺失"))
check("宿主 Skill（程序生成）也在农场里",
      (farm / ws.USER_AGENTS_SKILL).resolve() == (USER_SKILLS / ws.USER_AGENTS_SKILL).resolve())
check("同名冲突时内置优先（用户同名资产不覆盖）",
      (farm / "football-memory").resolve() == (BUILTIN_SKILLS / "football-memory").resolve())

rows = ws.list_skills()
by_key: dict[str, list[dict]] = {}
for row in rows:
    by_key.setdefault(row["key"], []).append(row)
check("同名冲突在列表里如实标注 conflict=true",
      len(by_key.get("football-memory", [])) == 2
      and all(r["conflict"] is True for r in by_key["football-memory"]),
      str(by_key.get("football-memory")))
mem_rows = by_key.get("football-memory", [])
check("冲突的两行分别是一内置一自建（内置只读、自建可编辑）",
      sorted(r["user"] for r in mem_rows) == [False, True]
      and [r["editable"] for r in mem_rows if r["user"]] == [True],
      str(mem_rows))
try:
    ws.create_skill("football-memory", "重名", "重名探针", "", "正文")
    dup_rejected = False
except ws.WorkshopError as e:
    dup_rejected = e.kind == "exists"
check("新建与内置同名的 Skill 被拒（kind=exists）", dup_rejected)
check("无冲突的项 conflict=false",
      all(r["conflict"] is False for r in rows if r["key"] != "football-memory"))

# ---------------------------------------------------------------------------
# 4. 引擎可发现（DSH_HOME/skills 软链目标 + 角色工作区镜像）
# ---------------------------------------------------------------------------
print("== 4. 引擎可发现 ==")
runner._ensure_asset_links()
farm = runner.DSH_HOME / "skills"
check("引擎扫描根是真实目录（链接农场）", farm.is_dir() and not farm.is_symlink())
check("用户 Skill 在引擎扫描根下且目标是数据根",
      (farm / "zz-new-skill").is_symlink()
      and (farm / "zz-new-skill").resolve() == (USER_SKILLS / "zz-new-skill").resolve())
check("迁移来的 Skill 同样可被发现",
      (farm / "zz-legacy-skill").resolve() == (USER_SKILLS / "zz-legacy-skill").resolve())
check("引擎侧没有任何指向 engine-assets 的用户 Skill",
      not any(p.resolve() == (BUILTIN_SKILLS / "zz-new-skill") for p in farm.iterdir() if p.exists()))
mirror = runner.WORKSPACE_ROOT / runner.AGENT_ROLES_DIRNAME / ws.USER_AGENTS_SKILL
check("自制角色已镜像到工作区（主 Agent 可 read）",
      (mirror / "zz-new-role.md").is_file() and (mirror / "zz-legacy-role.md").is_file(),
      str(sorted(p.name for p in mirror.glob("*.md")) if mirror.is_dir() else []))

ws.delete_agent("zz-new-role")
runner._ensure_asset_links()
check("删除角色后镜像同步清理", not (mirror / "zz-new-role.md").exists())

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
