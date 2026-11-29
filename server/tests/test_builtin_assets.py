"""内置资产第一批回归：内置快捷指令种子/只读/云同步排除 + 全局规则 patch 注入。

纯本地测试：领域库与派生 patch 全部落临时目录，不触碰真实数据。
运行方式：
    cd server && ../.venv/bin/python tests/test_builtin_assets.py
"""
import os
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


# 领域库/隐私/材料/记忆全部重定向到临时目录（在 import app.* 之前设置）
TMP = Path(tempfile.mkdtemp(prefix="qxc-builtin-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

# 云同步/材料/记忆路径一并重定向（build_snapshot/apply_snapshot 会读这些目录）
import app.db as dbm  # noqa: E402
import app.services.settings_service as _ss  # noqa: E402

_ss.MEMORY_DIR = TMP / "workspace" / "memory"
_ss.MEMORY_INDEX = _ss.MEMORY_DIR / "MEMORY.md"
import app.services.material_service as _ms  # noqa: E402

_ms.MATERIALS_DIR = TMP / "materials"
_ms.WORKSPACE_MATERIALS_DIR = TMP / "workspace" / "materials"

from app.db import init_db  # noqa: E402

init_db()

print("== 迁移 0005：source/builtin_key ==")
with dbm.db() as conn:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(wb_prompts)")}
    conn.execute(
        "INSERT INTO wb_prompts (name, content, source, builtin_key, created_at, updated_at)"
        " VALUES ('样例', '内容', 'user', 'test-dup', 1, 1)"
    )
    try:
        conn.execute(
            "INSERT INTO wb_prompts (name, content, source, builtin_key, created_at, updated_at)"
            " VALUES ('重复', '内容', 'user', 'test-dup', 2, 2)"
        )
        dup_rejected = False
    except Exception:  # noqa: BLE001
        dup_rejected = True
check("source/builtin_key 列已存在", {"source", "builtin_key"} <= cols)
check("builtin_key 唯一索引拦截重复", dup_rejected)

print("== 内置种子 ==")
from app.services.builtin_prompts import BUILTIN_PROMPTS, seed_builtin_prompts  # noqa: E402

n1 = seed_builtin_prompts()
n2 = seed_builtin_prompts()
check(f"首次种子写入 {len(BUILTIN_PROMPTS)} 条", n1 == len(BUILTIN_PROMPTS), f"got {n1}")
check("重复执行种子零新增", n2 == 0, f"got {n2}")

print("== 工坊服务：内置只读 ==")
from app.services import workshop_service as ws  # noqa: E402
from app.services.workshop_service import WorkshopError  # noqa: E402

prompts = ws.list_prompts()
builtin = [p for p in prompts if p["source"] == "builtin"]
user_row = ws.create_prompt("我的问法", "自定义内容")
prompts_after = ws.list_prompts()
sources_seq = [p["source"] == "builtin" for p in prompts_after]
first_user_idx = next((i for i, v in enumerate(sources_seq) if not v), len(sources_seq))
no_interleave = not any(sources_seq[first_user_idx:])
first_user = prompts_after[first_user_idx] if first_user_idx < len(prompts_after) else None
check("内置全部在列且不可编辑", len(builtin) == len(BUILTIN_PROMPTS) and all(not p["editable"] for p in builtin))
check("内置在前、自建在后且自建最新在前", no_interleave and first_user and first_user["id"] == user_row["id"])
try:
    ws.update_prompt(builtin[0]["id"], "改", "改")
    ro_update = False
except WorkshopError:
    ro_update = True
try:
    ws.delete_prompt(builtin[0]["id"])
    ro_delete = False
except WorkshopError:
    ro_delete = True
check("内置行编辑被拒", ro_update)
check("内置行删除被拒", ro_delete)
check("用户行可正常编辑", ws.update_prompt(user_row["id"], "我的问法改", "改")["source"] == "user")

print("== 云同步：内置行不出快照、不入恢复 ==")
from app.services import sync_service as sync  # noqa: E402

snap = sync.build_snapshot()
check("快照不含内置 Prompt", all(p.get("source") != "builtin" for p in snap["prompts"]))
check("快照保留用户 Prompt", any(p["id"] == user_row["id"] for p in snap["prompts"]))

payload = {
    "version": 2,
    "created_at": int(time.time()),
    "device_id": "t1",
    "prompts": [
        {"id": 9001, "name": "远端内置样例", "content": "x", "source": "builtin",
         "created_at": 1, "updated_at": 1},
        {"id": 9002, "name": "远端用户 Prompt", "content": "y",
         "created_at": 1, "updated_at": 1},
    ],
}
plan = sync._plan_merge(payload)
actions = {i["remote_id"]: i["action"] for i in plan["prompts"]}
check("合并计划跳过远端内置行", actions.get(9001) == "skip", str(actions))
check("合并计划正常收录远端用户行", actions.get(9002) == "add")
diff_out = sync.diff(payload)
diff_ids = {e["id"] for e in diff_out["prompts"]["add"] + diff_out["prompts"]["keep_local"]}
check("预览不展示内置行", 9001 not in diff_ids and 9002 in diff_ids, str(diff_ids))
apply_out = sync.apply_snapshot(payload)
check("恢复零写入内置行", apply_out["prompts_added"] == 1
      and len([r for r in ws.list_prompts() if r["source"] == "builtin"]) == len(BUILTIN_PROMPTS))

print("== 规则注入：patch 文本级合并 ==")
import yaml  # noqa: E402  （仅测试校验用；生产合并为文本级，不新增依赖）

import app.engine.rules_loader as rl  # noqa: E402

merged_text = rl._build_merged_text(
    rl.BASE_PATCH.read_text(encoding="utf-8"),
    "测试规则甲：所有输出用简体中文。\n\n测试规则乙：缺数明示暂无。",
)
parsed = yaml.safe_load(merged_text)
sp = [e for e in parsed if isinstance(e, dict) and e.get("id") == "system-prompt"][0]
pp = sp["config"]["personaPrefix"]
check("合并产物是合法 YAML 且条目数不变", isinstance(parsed, list) and len(parsed) == 3, f"条目 {len(parsed)}")
check("personaPrefix 保留原文与 {{model}} 占位符", "{{model}}" in pp and "球小策 AI 工作台" in pp)
check("两条规则文本均已并入", "测试规则甲" in pp and "测试规则乙" in pp)
check("MCP insert 条目原样保留", any(isinstance(e, dict) and "insert" in e for e in parsed))

rl.MERGED_PATCH = TMP / "merged.patch.yml"
rl.WEB_TOOL_PATCH = TMP / "qxc-web-tool.patch.yml"
rl._CACHE["key"] = None
patches = rl.effective_patches()
expect_web_patch = not rl.should_enable_dsh_builtin_web_search()
check(
    "effective_patches 产出派生 patch（含非 DeepSeek 网关联网兼容补丁）",
    len(patches) == (2 if expect_web_patch else 1)
    and patches[0].endswith("merged.patch.yml")
    and (not expect_web_patch or patches[1].endswith("qxc-web-tool.patch.yml")),
    str(patches),
)
check("派生文件包含规则、基础文件未被污染",
      "稳胆" not in rl.BASE_PATCH.read_text(encoding="utf-8")
      and "研判倾向" in Path(patches[0]).read_text(encoding="utf-8"))
orig_loader = rl.load_rules_text
rl.load_rules_text = lambda: ""
rl._CACHE["key"] = None
fallback_patches = rl.effective_patches()
expected_fallback = (
    rl.DEFAULT_PATCHES + (str(rl.WEB_TOOL_PATCH),)
    if expect_web_patch
    else rl.DEFAULT_PATCHES
)
check("无规则时基础项回退默认 patch（保留联网兼容补丁契约）", fallback_patches == expected_fallback, str(fallback_patches))
rl.load_rules_text = orig_loader
rl._CACHE["key"] = None

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
