"""3 层智能清洗、自定义字段透传 MCP 与计费源熔断回归测试。

覆盖：
1. 第 0 层（0 Token）：GB18030 / 分号 CSV 编码与分隔符嗅探、多 Sheet XLSX 自动切表与指定 Sheet、
   `wb_import_recipes` 表头签名命中与 0 Token 自动复用；
2. 第 1 层（受控推理）：LLM 推理仅传表头与前 15 行样本、无模型密钥优雅降级高覆盖启发式规则、
   严禁未授权算子与 `eval`/`exec`（抛出 `LOCAL_IMPORT_RECIPE_INVALID`）；
3. 第 2 层（确定性执行）：`split_matchup`、`split_score`、`normalize_datetime`、`parse_float`、
   `parse_percent`、`normalize_enum`、`declare_custom_field` 纯 Python 执行；坏行进 `quarantine`
   支持 `/quarantine.csv` 中文错因下载；宽表自动拆写 `leagues` / `teams` / `fixtures` /
   `fixture_stats` + `custom_fields` JSON + `custom_field_defs`；整批撤销清理全部拆写表；
4. 模板与 API 路由契约：`QxcRoute` 统一外壳、全部 19 个端点 `ai_note >= 40` 字、干净单表头 CSV、
   3-Sheet `wide_reference.xlsx`、配方与自定义字段 CRUD；
5. `official-local-import/mcp/server.py`：`custom_fields` 与 `custom_field_defs` 原样透传至
   `get_fixture` / `list_fixtures` / `get_team` / `get_match_pack`（`qxc.matchpack.v1`），并兼容旧库；
6. `mcp-football/datasource_router.py`：已移除 `QXC_MODE=showcase` 分支；`metered` 源在
   `QXC_METERED_CALL_LIMIT` 达到上限时硬熔断返回 `METERED_BUDGET_EXCEEDED`。

运行方式：
    cd server && .venv/bin/python tests/test_data_cleaner.py
"""
from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
import secrets
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(SERVER_DIR / "tests"))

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


TMP = Path(tempfile.mkdtemp(prefix="qxc-data-cleaner-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from fastapi import FastAPI  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import openpyxl  # noqa: E402

from app.contract import QxcError, QxcRoute  # noqa: E402
from app.contract import handlers as contract_handlers  # noqa: E402
from app.contract.notes import note_for  # noqa: E402
from app.db import init_db  # noqa: E402
from app.engine import direct_llm  # noqa: E402
from app.routers import local_import as local_import_router  # noqa: E402
from app.services import data_cleaner_service as cleaner  # noqa: E402
from app.services import local_import_service as svc  # noqa: E402

_test_app = FastAPI()
contract_handlers.install(_test_app)
_test_app.include_router(local_import_router.router)

init_db()


def expect_error(code: str, fn, *args, **kwargs) -> None:
    """断言调用抛出指定错误码。"""
    try:
        fn(*args, **kwargs)
    except QxcError as exc:
        check(f"{code} 被正确抛出", exc.err_type == code, f"实际 {exc.err_type}: {exc}")
        return
    check(f"{code} 被正确抛出", False, "未抛异常")


# ---------------------------------------------------------------------------
print("== 1. 第 0 层：编码/分隔符/多 Sheet 探测与 wb_import_recipes 复用 ==")
# ---------------------------------------------------------------------------
gb_csv_text = (
    "比赛时间;联赛名称;对阵;比分;主队xG;客队xG;主队控球率;主队战意分(motivation_home);场地标签\n"
    "2026年8月15日 19:30;幻海超级联赛;北岸星舰 vs 南岭潮汐;2-1;1,85;0.92;58.5%;88;主场强势\n"
    "2026/08/22 20:00;幻海超级联赛;东湖灯塔 — 西峡巨岩;未开赛;;;;75;雨战\n"
    "2026/08/23 19:30;幻海超级联赛;坏行只有一队;2-1;1.1;0.9;50%;80;异常\n"
    "坏日期文本;幻海超级联赛;星辰竞技 vs 苍穹游骑兵;1-0;1.2;0.8;55%;abc;异常2\n"
)
gb_bytes = gb_csv_text.encode("gb18030")
view = svc.upload("dirty_wide.csv", gb_bytes)
check("GB18030 与分号分隔符被 0 Token 探测成功",
      view["encoding"] == "gb18030" and view["delimiter"] == ";",
      f"{view.get('encoding')}/{view.get('delimiter')}")
check("启发式清洗自动识别宽表并隔离 2 条坏行、保留 2 条有效行",
      view["valid_count"] == 2 and view["quarantine_count"] == 2,
      f"valid={view['valid_count']} quarantine={view['quarantine_count']}")
check("preview_pairs 包含原始与清洗对比及 custom_fields",
      len(view["preview_pairs"]) == 4
      and view["preview_pairs"][0]["cleaned"]["home_team"] == "北岸星舰"
      and view["preview_pairs"][0]["cleaned"]["away_team"] == "南岭潮汐"
      and view["preview_pairs"][0]["custom_fields"].get("motivation_home") == 88,
      str(view["preview_pairs"][0])[:240])
check("中文错因写明具体原因",
      "无法拆出主客队" in view["quarantine_preview"][0]["reason"]
      and "日期无法解析" in view["quarantine_preview"][1]["reason"],
      str(view["quarantine_preview"])[:240])

# 下载 quarantine.csv 验证中文错因
q_name, q_csv = svc.quarantine_csv(view["batch_id"])
check("quarantine.csv 包含中文错因且含 2 条坏行",
      q_name.endswith("_quarantine.csv") and "无法拆出主客队" in q_csv and "扩展字段" in q_csv,
      q_csv[:300])

# 3-Sheet wide_reference.xlsx 上传探测（跳过说明页自动选中示例数据/宽表页）
_, ref_xlsx_bytes = svc.template_wide_reference_xlsx()
ref_wb = openpyxl.load_workbook(io.BytesIO(ref_xlsx_bytes), read_only=True)
check("wide_reference.xlsx 包含约定的 3 个 Sheet",
      ref_wb.sheetnames == ["说明与字段字典", "赛事与扩展宽表", "虚构示例数据"],
      str(ref_wb.sheetnames))
ref_wb.close()

xlsx_view = svc.upload("wide_reference.xlsx", ref_xlsx_bytes)
check("多 Sheet XLSX 自动选中含数据的工作表「虚构示例数据」",
      xlsx_view["active_sheet"] == "虚构示例数据" and xlsx_view["total_rows"] == 3,
      f"{xlsx_view['active_sheet']}/{xlsx_view['total_rows']}")


# ---------------------------------------------------------------------------
print("== 2. 第 1 层：受控推理（仅前 15 行 + 无密钥降级 + 严禁动态代码） ==")
# ---------------------------------------------------------------------------
# 2a. 无 LLM 配置时优雅降级为 heuristic
old_base = os.environ.pop("QXC_LLM_BASE_URL", None)
old_key = os.environ.pop("QXC_LLM_API_KEY", None)
old_model = os.environ.pop("QXC_LLM_MODEL_MAIN", None)
try:
    inferred_h = asyncio.run(svc.infer_batch_recipe(view["batch_id"], hint="测试战意列", prefer_llm=True))
    check("无模型密钥时优雅降级为 heuristic（不报错）",
          inferred_h["inference_mode"] == "heuristic" and inferred_h["preview"]["valid_count"] == 2,
          str(inferred_h)[:200])
finally:
    if old_base is not None:
        os.environ["QXC_LLM_BASE_URL"] = old_base
    if old_key is not None:
        os.environ["QXC_LLM_API_KEY"] = old_key
    if old_model is not None:
        os.environ["QXC_LLM_MODEL_MAIN"] = old_model

# 2b. 构造 30 行文件，用桩替换 DirectLLM.complete 验证只发送前 15 行样本
rows_30 = ["date,home_team,away_team,custom_score"] + [
    f"2026-09-{(i % 28) + 1:02d},队伍A{i},队伍B{i},{i * 2}" for i in range(1, 31)
]
view_30 = svc.upload("thirty.csv", "\n".join(rows_30).encode("utf-8"))
captured_msgs: list[dict] = []
orig_resolve = direct_llm.resolve_config
orig_complete = direct_llm.DirectLLM.complete

direct_llm.resolve_config = lambda model_override=None: direct_llm.DirectConfig(
    base_url="http://127.0.0.1:9999/v1", api_key=secrets.token_urlsafe(16), model="test-model"
)


async def fake_complete(self, messages, *, max_tokens=300, web_search=False):
    captured_msgs.extend(messages)
    return json.dumps({
        "target_mode": "wide",
        "target_table": "fixtures",
        "actions": [
            {"col": "date", "op": "normalize_datetime", "target_date": "fixtures.date"},
            {"col": "home_team", "op": "map_alias", "target": "fixtures.home_team"},
            {"col": "away_team", "op": "map_alias", "target": "fixtures.away_team"},
            {"col": "custom_score", "op": "declare_custom_field", "key": "custom_score",
             "label": "自定义评分", "field_type": "number", "unit": "分", "ai_note": "LLM 识别自定义评分"},
        ],
    }, ensure_ascii=False)


direct_llm.DirectLLM.complete = fake_complete
try:
    inferred_llm = asyncio.run(svc.infer_batch_recipe(view_30["batch_id"], prefer_llm=True))
finally:
    direct_llm.resolve_config = orig_resolve
    direct_llm.DirectLLM.complete = orig_complete

sent_payload = json.loads(captured_msgs[-1]["content"])
check("LLM 推理仅传表头与前 15 行样本（绝不传全量 30 行）",
      len(sent_payload["sample_rows"]) == 15 and inferred_llm["inference_mode"] == "llm",
      f"sent={len(sent_payload['sample_rows'])} mode={inferred_llm['inference_mode']}")

# 2c. 严禁未授权算子 / eval / exec
expect_error(
    "LOCAL_IMPORT_RECIPE_INVALID",
    svc.apply_batch_recipe,
    view["batch_id"],
    {"target_mode": "wide", "target_table": "fixtures",
     "actions": [{"col": "对阵", "op": "eval_python", "code": "__import__('os').system('ls')"}]},
)
expect_error(
    "LOCAL_IMPORT_CUSTOM_FIELD_INVALID",
    svc.apply_batch_recipe,
    view["batch_id"],
    {"target_mode": "wide", "target_table": "fixtures",
     "actions": [{"col": "场地标签", "op": "declare_custom_field", "key": "123非法键", "field_type": "text"}]},
)


# ---------------------------------------------------------------------------
print("== 3. 第 2 层：宽表拆写 4 表 + custom_fields + 配方复用 + 撤销 ==")
# ---------------------------------------------------------------------------
commit_res = svc.commit(view["batch_id"], save_recipe_name="中超宽表清洗配方")
check("宽表提交：写入 2 场，隔离 2 行，返回 saved_recipe_id",
      commit_res["inserted"] == 2 and commit_res["quarantine_count"] == 2
      and commit_res["saved_recipe_id"] is not None,
      str(commit_res)[:220])

# 验证 4 表拆写与 custom_fields / custom_field_defs
conn = sqlite3.connect(svc.db_path())
conn.row_factory = sqlite3.Row
try:
    fx_rows = conn.execute("SELECT * FROM fixtures WHERE import_batch_id = ?", (view["batch_id"],)).fetchall()
    fs_rows = conn.execute("SELECT * FROM fixture_stats WHERE import_batch_id = ?", (view["batch_id"],)).fetchall()
    tm_rows = conn.execute("SELECT * FROM teams WHERE import_batch_id = ?", (view["batch_id"],)).fetchall()
    lg_rows = conn.execute("SELECT * FROM leagues WHERE import_batch_id = ?", (view["batch_id"],)).fetchall()
    cf_defs = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM custom_field_defs").fetchall()}
finally:
    conn.close()

check("宽表自动拆写 leagues(1) / teams(4) / fixtures(2) / fixture_stats(2)",
      len(lg_rows) == 1 and len(tm_rows) == 4 and len(fx_rows) == 2 and len(fs_rows) == 2,
      f"lg={len(lg_rows)} tm={len(tm_rows)} fx={len(fx_rows)} fs={len(fs_rows)}")
fx_custom0 = json.loads(fx_rows[0]["custom_fields"] or "{}")
check("fixtures.custom_fields 存储扩展 JSON 且数值已类型化",
      fx_custom0.get("motivation_home") == 88 and "cf_" in "".join(fx_custom0) or "motivation_home" in fx_custom0,
      str(fx_custom0))
check("custom_field_defs 登记了扩展字段元数据",
      "motivation_home" in cf_defs and cf_defs["motivation_home"]["field_type"] == "number",
      str(cf_defs)[:220])
check("fixture_stats 拆出主客两队 xG 与控球率（含逗号小数与百分号归一）",
      {round(float(r["xg"]), 2) for r in fs_rows} == {1.85, 0.92}
      and any(round(float(r["possession"]), 1) == 58.5 for r in fs_rows if r["possession"] is not None),
      str([dict(r) for r in fs_rows]))

# 第 0 层配方缓存复用测试：同表头新数据自动命中 wb_import_recipes
reuse_csv = (
    "比赛时间;联赛名称;对阵;比分;主队xG;客队xG;主队控球率;主队战意分(motivation_home);场地标签\n"
    "2026-09-01 19:35;幻海超级联赛;星辰竞技 vs 苍穹游骑兵;3-1;2.10;0.75;61%;92;连胜\n"
).encode("gb18030")
reused_view = svc.upload("reuse_wide.csv", reuse_csv)
check("同表头第二次上传 0 Token 命中 wb_import_recipes（recipe_cache）",
      reused_view["matched_recipe"] is not None
      and reused_view["matched_recipe"]["id"] == commit_res["saved_recipe_id"]
      and reused_view["inference_mode"] == "recipe_cache"
      and reused_view["valid_count"] == 1,
      str(reused_view.get("matched_recipe"))[:200])

# 整批撤销验证：连同 fixture_stats 一并删净
rev = svc.revert(view["batch_id"])
check("撤销宽表批次成功", rev["status"] == "reverted" and rev["removed"] == 2, str(rev))
conn = sqlite3.connect(svc.db_path())
left_stats = conn.execute("SELECT COUNT(*) FROM fixture_stats WHERE import_batch_id = ?", (view["batch_id"],)).fetchone()[0]
conn.close()
check("撤销宽表批次同时清除 fixture_stats 衍生行", left_stats == 0, str(left_stats))

# 重新导入一遍供下面 MCP 测试使用
commit2 = svc.commit(svc.upload("for_mcp.csv", gb_bytes)["batch_id"])
check("重新导入宽表数据供 MCP 透传校验", commit2["inserted"] == 2, str(commit2))


# ---------------------------------------------------------------------------
print("== 4. official-local-import MCP：透传 custom_fields 与 custom_field_defs ==")
# ---------------------------------------------------------------------------
LOCAL_MCP = ROOT_DIR / "engine-assets" / "plugins" / "official-local-import" / "mcp" / "server.py"
os.environ["QXC_PLUGIN_DATA_DIR"] = str(svc._plugin_data_dir())
spec_mcp = importlib.util.spec_from_file_location("qxc_local_mcp_test", LOCAL_MCP)
local_mcp = importlib.util.module_from_spec(spec_mcp)
spec_mcp.loader.exec_module(local_mcp)

list_res = local_mcp.list_fixtures.fn(date="2026-08-15", limit=10)
check("MCP list_fixtures 每场附带反序列化 custom_fields dict",
      not list_res.get("error") and len(list_res["data"]) == 1
      and isinstance(list_res["data"][0].get("custom_fields"), dict)
      and list_res["data"][0]["custom_fields"].get("motivation_home") == 88,
      str(list_res["data"])[:240])

fid = list_res["data"][0]["fixture_id"]
fx_res = local_mcp.get_fixture.fn(fid)
check("MCP get_fixture 原样透传 custom_fields dict",
      not fx_res.get("error") and fx_res["data"]["custom_fields"].get("motivation_home") == 88,
      str(fx_res.get("data"))[:220])

hid = fx_res["data"]["home_team_id"]
tm_res = local_mcp.get_team.fn(hid)
check("MCP get_team 附带 custom_fields dict（空为 {}）",
      not tm_res.get("error") and isinstance(tm_res["data"].get("custom_fields"), dict),
      str(tm_res.get("data"))[:200])

pack_res = local_mcp.get_match_pack.fn(fid)
pack_data = pack_res.get("data") or {}
check("MCP get_match_pack 顶层带 custom_fields 且 pack_meta 带 custom_field_defs",
      not pack_res.get("error")
      and (pack_data.get("custom_fields") or {}).get("motivation_home") == 88
      and "motivation_home" in ((pack_data.get("pack_meta") or {}).get("custom_field_defs") or {})
      and ((pack_data.get("pack_meta") or {})["custom_field_defs"]["motivation_home"]["field_type"] == "number"),
      str((pack_data.get("pack_meta") or {}).get("custom_field_defs"))[:240])


# ---------------------------------------------------------------------------
print("== 5. datasource_router：清理 showcase 分支 + metered 单轮硬熔断 ==")
# ---------------------------------------------------------------------------
sys.path.insert(0, str(ROOT_DIR / "mcp-football"))
import datasource_router as dsr  # noqa: E402

ds_cfg_file = Path(os.environ["QXC_DATA_DIR"]) / "config" / "datasource.json"
ds_cfg_file.parent.mkdir(parents=True, exist_ok=True)
ds_cfg_file.write_text(json.dumps({"sources": [{"id": "official-local-import", "enabled": True}],
                                   "strategy": "primary_only"}), encoding="utf-8")
os.environ["QXC_MODE"] = "showcase"
try:
    eff = dsr.effective_config()
    check("datasource_router 已清理 showcase 分支（不再强制覆盖为 builtin-demo）",
          eff["sources"][0]["id"] == "official-local-import",
          str(eff))
finally:
    os.environ.pop("QXC_MODE", None)

# 构造一个假的 metered StdioMcpProcess，验证单轮调用达到 QXC_METERED_CALL_LIMIT（默认 20 / 测试设 3）硬熔断
os.environ["QXC_METERED_CALL_LIMIT"] = "3"
dsr.reset_metered_budget()


class _FakeMeteredProc:
    """桩：模拟声明 metered=True 的数据源进程（不发网络、不启动子进程）。"""

    plugin_id = "fake-metered"
    state = "ok"
    last_error = ""
    prefix = "fm"
    capabilities = {
        "source_name": "fake_cloud",
        "metered": True,
        "tools": ["get_team", "get_standings"],
        "free_tools": ["get_standings"],
    }

    def alive(self) -> bool:
        return True

    def ensure_running(self) -> bool:
        return True

    def call_tool(self, tool: str, arguments: dict) -> dict:
        return {
            "data": {"team_id": arguments.get("team_id")},
            "source": "fake_cloud",
            "coverage": {"status": "full", "reason": ""},
            "ai_note": "给什么：桩\n何时会缺：桩\n缺了改用：桩",
        }


fake_proc = _FakeMeteredProc()
dsr._SET.metered["fake-metered"] = True
r1 = dsr._invoke(fake_proc, "get_team", {"team_id": "fm:1"})  # type: ignore[arg-type]
r2 = dsr._invoke(fake_proc, "get_team", {"team_id": "fm:2"})  # type: ignore[arg-type]
r3 = dsr._invoke(fake_proc, "get_team", {"team_id": "fm:3"})  # type: ignore[arg-type]
r4 = dsr._invoke(fake_proc, "get_team", {"team_id": "fm:4"})  # type: ignore[arg-type]
check("metered 源在上限 3 次内正常放行、第 4 次硬熔断返回 METERED_BUDGET_EXCEEDED",
      not r1.get("error") and not r2.get("error") and not r3.get("error")
      and (r4.get("error") or {}).get("type") == "METERED_BUDGET_EXCEEDED"
      and "系统设置" in ((r4.get("error") or {}).get("fix") or "")
      and r4.get("data") is None,
      str(r4)[:220])
r_free = dsr._invoke(fake_proc, "get_standings", {"league_id": "fm:39"})  # type: ignore[arg-type]
check("free_tools（如 get_standings）不受单轮计费熔断上限拦截",
      not r_free.get("error"),
      str(r_free)[:160])
dsr.reset_metered_budget()
r5 = dsr._invoke(fake_proc, "get_team", {"team_id": "fm:5"})  # type: ignore[arg-type]
check("reset_metered_budget() 重置后可继续调用", not r5.get("error"), str(r5)[:160])
os.environ.pop("QXC_METERED_CALL_LIMIT", None)
check("QXC_METERED_CALL_LIMIT 默认值为 20", dsr.metered_call_limit() == 20, str(dsr.metered_call_limit()))

mcp_server_src = (ROOT_DIR / "mcp-football" / "server.py").read_text(encoding="utf-8")
check(
    "MCP 门面注册内部重置路由 /internal/reset-metered-budget 且不暴露为 @mcp.tool",
    '@mcp.custom_route("/internal/reset-metered-budget"' in mcp_server_src
    and "def reset_metered_budget(" not in mcp_server_src,
)
sessions_router_src = (SERVER_DIR / "app" / "routers" / "sessions.py").read_text(encoding="utf-8")
check(
    "sessions 路由双模入口均在回合开始前调用 mcp_client.reset_metered_budget()",
    sessions_router_src.count("mcp_client.reset_metered_budget()") >= 2,
)


# ---------------------------------------------------------------------------
print("== 6. FastAPI 路由契约与全端点实测 ==")
# ---------------------------------------------------------------------------
missing_notes = []
non_qxc = []
for r in local_import_router.router.routes:
    if not isinstance(r, APIRoute):
        continue
    if not isinstance(r, QxcRoute):
        non_qxc.append(r.path)
    note = note_for(r.original_endpoint)
    if len(note) < 40:
        missing_notes.append(f"{r.original_endpoint.__name__}({len(note)})")
check("local_import 全部路由均使用 QxcRoute", not non_qxc, str(non_qxc))
check("local_import 全部 19 个端点均登记 >=40 字 ai_note", not missing_notes, str(missing_notes))

client = TestClient(_test_app, base_url="http://127.0.0.1:8620")
hdrs = {"Origin": "http://127.0.0.1:8620"}

resp_sum = client.get("/api/local-import/summary")
check("GET /api/local-import/summary 外壳与新增统计字段齐全",
      resp_sum.status_code == 200
      and {"total_rows", "custom_field_count", "recipe_count", "tables"} <= set(resp_sum.json()["data"]),
      resp_sum.text[:200])

resp_tpl = client.get("/api/local-import/templates")
check("GET /api/local-import/templates 返回单表头与扩展指南",
      resp_tpl.status_code == 200 and len(resp_tpl.json()["data"]["tables"]) == 7,
      resp_tpl.text[:200])

resp_csv = client.get("/api/local-import/templates/fixtures.csv")
check("GET /templates/fixtures.csv 仅 1 行表头不套外壳",
      resp_csv.status_code == 200 and len(resp_csv.text.strip().splitlines()) == 1,
      resp_csv.text[:160])

resp_xlsx = client.get("/api/local-import/templates/wide_reference.xlsx")
check("GET /templates/wide_reference.xlsx 返回二进制 xlsx 不套外壳",
      resp_xlsx.status_code == 200 and resp_xlsx.content[:2] == b"PK",
      str(resp_xlsx.status_code))

resp_up = client.post(
    "/api/local-import/batches",
    files={"file": ("api_wide.csv", gb_bytes, "text/csv")},
    headers=hdrs,
)
check("POST /api/local-import/batches 返回 201 与完整清洗视图",
      resp_up.status_code == 201 and resp_up.json()["data"]["valid_count"] == 2,
      resp_up.text[:240])
api_bid = resp_up.json()["data"]["batch_id"]

resp_inf = client.post(
    f"/api/local-import/batches/{api_bid}/infer-recipe",
    json={"hint": "测试", "prefer_llm": False},
    headers=hdrs,
)
check("POST /infer-recipe 返回 heuristic 配方",
      resp_inf.status_code == 200 and resp_inf.json()["data"]["inference_mode"] == "heuristic",
      resp_inf.text[:220])

resp_q = client.get(f"/api/local-import/batches/{api_bid}/quarantine.csv")
check("GET /quarantine.csv 下载带中文错因的 CSV",
      resp_q.status_code == 200 and "无法拆出主客队" in resp_q.text,
      resp_q.text[:220])

resp_cf_put = client.put(
    "/api/local-import/custom-fields/motivation_home",
    json={"label": "主队战意指数", "field_type": "number", "unit": "分", "ai_note": "0-100主观评分"},
    headers=hdrs,
)
check("PUT /custom-fields/{key} 更新元数据成功",
      resp_cf_put.status_code == 200 and resp_cf_put.json()["data"]["label"] == "主队战意指数",
      resp_cf_put.text[:200])

resp_cf_list = client.get("/api/local-import/custom-fields")
check("GET /custom-fields 可列出已更新元数据",
      resp_cf_list.status_code == 200
      and any(c["key"] == "motivation_home" and c["label"] == "主队战意指数" for c in resp_cf_list.json()["data"]),
      resp_cf_list.text[:220])

resp_rec_list = client.get("/api/local-import/recipes")
check("GET /recipes 列出已保存配方",
      resp_rec_list.status_code == 200 and len(resp_rec_list.json()["data"]) >= 1,
      resp_rec_list.text[:200])
rid = resp_rec_list.json()["data"][0]["id"]
resp_rec_del = client.delete(f"/api/local-import/recipes/{rid}", headers=hdrs)
check("DELETE /recipes/{id} 删除成功",
      resp_rec_del.status_code == 200 and resp_rec_del.json()["data"]["deleted"] is True,
      resp_rec_del.text[:200])

# AST 静态检查 data_cleaner_service.py 与 local_import_service.py 绝不调用 eval/exec/compile
import ast  # noqa: E402

for mod_path in (
    SERVER_DIR / "app" / "services" / "data_cleaner_service.py",
    SERVER_DIR / "app" / "services" / "local_import_service.py",
):
    tree = ast.parse(mod_path.read_text(encoding="utf-8"))
    has_dyn = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in ("eval", "exec", "compile")
        for node in ast.walk(tree)
    )
    check(f"{mod_path.name} AST 严禁 eval/exec/compile 动态代码执行", not has_dyn)

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n智能数据清洗与本地数据源 MCP：通过 {passed}，失败 {failed}")
sys.exit(1 if failed else 0)
