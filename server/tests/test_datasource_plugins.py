"""数据源插件与门面路由回归（方案第六章：数据源插件取代三模式）。

覆盖七件事：
1. 只启用「本地导入」：先导入一份 CSV（虚构球队），门面工具返回 source=local，
   全程不依赖网络（本地导入插件在清单里声明 network_hosts 为空）；
2. fallback 策略：主源（本地导入）没有该日赛程时查补充源（演示包），
   结果 source=demo 且 ai_note 首行写明「来自补充数据源」；
3. 只启用「球小策云端」且无密钥：返回 CLOUD_KEY_MISSING，不回退演示数据；
4. 第三方数据源模板（plugin-templates/datasource）安装后通过 qxc.datasource.v1
   契约自测，并可被门面调用（source=sample）；
5. ID 前缀路由：demo: / local: / sample: 各回本源，未知前缀给 DATASOURCE_SOURCE_UNKNOWN；
6. 判断冻结用带前缀的字符串 fixture_id（库里存 TEXT，不存整数）；
7. 数据源插件反复崩溃 4 次（窗口内超过 3 次）后标记故障，健康文件与自检都体现。

运行方式（隔离数据根，绝不触真实 data/，也不真实调用开放平台）：
    cd server && .venv/bin/python tests/test_datasource_plugins.py
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
ROOT = SERVER_DIR.parent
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


TMP = Path(tempfile.mkdtemp(prefix="qxc-ds-plugins-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)
# 本套件用配置文件控制启用的源；清掉可能存在的强制单源环境变量
os.environ.pop("QXC_DATASOURCE", None)

from app.db import init_db  # noqa: E402

init_db()

from app.plugins import installer  # noqa: E402
from app.services import local_import_service as import_svc  # noqa: E402

# 门面模块（导入期读 QXC_DATA_DIR / QXC_ASSETS_DIR，必须在隔离之后再加载）
FACADE = ROOT / "mcp-football" / "server.py"
spec = importlib.util.spec_from_file_location("qxc_ds_facade", FACADE)
facade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(facade)
import datasource_router as dsr  # noqa: E402  （门面同目录，导入后即同一模块对象）

CONFIG = Path(os.environ["QXC_DATA_DIR"]) / "config" / "datasource.json"
HEALTH = Path(os.environ["QXC_DATA_DIR"]) / "config" / "datasource-health.json"
fn = lambda tool: getattr(facade, tool).fn  # FunctionTool → 原函数


def use_sources(ids, strategy="primary_only"):
    """写数据源配置（顺序即路由顺序，第一个是主源）。"""
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({"sources": [{"id": i, "enabled": True} for i in ids],
                                  "strategy": strategy}, ensure_ascii=False), encoding="utf-8")


def drop_processes():
    """清掉常驻子进程（切换数据源组合时让门面重新解析）。"""
    dsr._SET.shutdown()
    dsr._SET.order = []
    dsr._SET.reasons.clear()


# ---------------------------------------------------------------------------
print("== 0. 内置/官方插件登记 ==")
# ---------------------------------------------------------------------------
from app.plugins import builtin as builtin_mod  # noqa: E402

registered = builtin_mod.sync_builtins()
ids = {item["id"] for item in builtin_mod.datasource_plugins()}
check("内置演示/云端/本地导入三个数据源插件均被识别",
      {"builtin-demo", "builtin-qxc-cloud", "official-local-import"} <= ids, str(sorted(ids)))
check("随包插件以 builtin/official 来源登记",
      registered.get("registered") is not None and
      all((builtin_mod.registry.get(i) or {}).get("source") in ("builtin", "official")
          for i in ("builtin-demo", "builtin-qxc-cloud", "official-local-import")
          if builtin_mod.registry.get(i)),
      str(builtin_mod.registry.all_entries().keys()))
check("清单均为 kind=datasource 且声明 qxc.datasource.v1",
      all(((m.get("components") or {}).get("mcp") or {}).get("datasource_spec") == "qxc.datasource.v1"
          for m in ((builtin_mod.registry.get(i) or {}).get("manifest") or {}
                    for i in ("builtin-demo", "builtin-qxc-cloud", "official-local-import"))),
      "清单声明不符")

# ---------------------------------------------------------------------------
print("== 1. 只启用本地导入：导入 CSV 后门面返回 source=local（不依赖网络） ==")
# ---------------------------------------------------------------------------
CSV = """league_id,name,name_zh,country,season
L1,幻海超级联赛,幻海超级联赛,虚构国,2026

"""
FIXTURES_CSV = """fixture_id,date,league_id,season,kickoff_ts,home_team_id,away_team_id,home_goals,away_goals,status
F1001,2026-05-17,L1,2026,2026-05-17T19:30:00+08:00,T01,T02,2,1,finished
F1002,2026-05-17,L1,2026,2026-05-17T21:45:00+08:00,T03,T04,0,0,finished
F1003,2026-05-24,L1,2026,2026-05-24T19:30:00+08:00,T01,T03,,,scheduled
"""
TEAMS_CSV = """team_id,name,name_zh,country,league_id
T01,北岸星舰,北岸星舰,虚构国,L1
T02,南岭潮汐,南岭潮汐,虚构国,L1
T03,东湖灯塔,东湖灯塔,虚构国,L1
T04,西峡巨岩,西峡巨岩,虚构国,L1
"""

for name, text in (("leagues.csv", CSV), ("fixtures.csv", FIXTURES_CSV), ("teams.csv", TEAMS_CSV)):
    view = import_svc.upload(name, text.encode("utf-8"))
    check(f"{name} 自动识别为 {('leagues' if name.startswith('leagues') else 'fixtures' if name.startswith('fixtures') else 'teams')}",
          view["table"] == ("leagues" if name.startswith("leagues") else
                            "fixtures" if name.startswith("fixtures") else "teams"),
          f'{view["table"]} score={view["table_score"]}')
    check(f"{name} 校验通过", view["validation"]["ok"], str(view["validation"])[:200])
    report = import_svc.commit(view["batch_id"])
    check(f"{name} 导入成功且无跳过", report["inserted"] > 0 and report["skipped"] == 0, str(report)[:160])

use_sources(["official-local-import"], "primary_only")
drop_processes()
rows = fn("list_fixtures")("2026-05-17", limit=10)
check("本地导入源：赛程返回 source=local", rows["source"] == "local", str(rows)[:200])
check("本地导入源：返回两场虚构比赛",
      isinstance(rows["data"], list) and len(rows["data"]) == 2, str(rows["data"])[:200])
check("本地导入源：比分正确（2-1 / 0-0）",
      [f"{r['home_goals']}-{r['away_goals']}" for r in rows["data"]] == ["2-1", "0-0"],
      str(rows["data"])[:200])
check("本地导入源：实体 ID 带 local: 前缀",
      all(str(r["fixture_id"]).startswith("local:") for r in rows["data"]), str(rows["data"])[:200])
teams = fn("search_teams")("北岸", 5)
check("本地导入源：球队检索命中且带前缀",
      teams["source"] == "local" and teams["data"] and teams["data"][0]["team_id"] == "local:T01",
      str(teams)[:200])
manifest = (builtin_mod.registry.get("official-local-import") or {}).get("manifest") or {}
check("本地导入插件声明不联网（network_hosts 为空）",
      (manifest.get("permissions") or {}).get("network_hosts") == [],
      str((manifest.get("permissions") or {}).get("network_hosts")))

# ---------------------------------------------------------------------------
print("== 2. fallback：主源空时从补充源取并标注来源 ==")
# ---------------------------------------------------------------------------
use_sources(["official-local-import", "builtin-demo"], "primary_only")
drop_processes()
primary_only = fn("list_fixtures")("2026-05-16", limit=5)
check("primary_only：主源没有该日数据 → empty 且 source=local",
      primary_only["coverage"]["status"] == "empty" and primary_only["source"] == "local",
      str(primary_only)[:220])

use_sources(["official-local-import", "builtin-demo"], "fallback")
drop_processes()
fallback = fn("list_fixtures")("2026-05-16", limit=5)
check("fallback：改由补充源返回（source=demo）", fallback["source"] == "demo", str(fallback)[:220])
check("fallback：ai_note 首行写明来自补充数据源",
      fallback["ai_note"].startswith("来源说明") and "补充数据源" in fallback["ai_note"].splitlines()[0],
      fallback["ai_note"][:160])
check("fallback：确实取到了演示包的赛程", bool(fallback["data"]), str(fallback["data"])[:160])
check("fallback：补充源结果标出了主源名",
      "official-local-import" in fallback["ai_note"].splitlines()[0]
      or "local" in fallback["ai_note"].splitlines()[0], fallback["ai_note"][:160])

# ---------------------------------------------------------------------------
print("== 3. 只启用球小策云端且无密钥 → CLOUD_KEY_MISSING，不回退演示 ==")
# ---------------------------------------------------------------------------
use_sources(["builtin-qxc-cloud"], "primary_only")
drop_processes()
cloud = fn("search_teams")("Azure", 3)
check("无密钥走云端 → CLOUD_KEY_MISSING", (cloud.get("error") or {}).get("type") == "CLOUD_KEY_MISSING",
      str(cloud)[:220])
check("不回退演示数据（没有返回任何 demo 数据）",
      cloud.get("data") is None and cloud.get("source") != "demo", str(cloud)[:200])
check("失败时给出可执行处置（登录领取密钥）",
      "登录" in (cloud.get("error") or {}).get("fix", ""), str(cloud.get("error"))[:160])

# ---------------------------------------------------------------------------
print("== 4. 第三方数据源模板：安装 → 契约自测 → 门面可调用 ==")
# ---------------------------------------------------------------------------
TEMPLATE = ROOT / "plugin-templates" / "datasource"
check("模板目录存在且带 qxc-plugin.json", (TEMPLATE / "qxc-plugin.json").is_file(), str(TEMPLATE))
validate = subprocess.run(
    [str(Path(sys.executable)), str(ROOT / "scripts" / "qxc_plugin.py"), "validate", str(TEMPLATE)],
    capture_output=True, text=True, timeout=300, cwd=str(ROOT))
check("模板通过 qxc.datasource.v1 契约自测（validate 退出码 0）",
      validate.returncode == 0, (validate.stdout or validate.stderr)[-600:])

zip_buffer = TMP / "datasource-sample.zip"
with zipfile.ZipFile(zip_buffer, "w") as zf:
    for path in sorted(TEMPLATE.rglob("*")):
        if path.is_file():
            zf.write(path, path.relative_to(TEMPLATE).as_posix())
entry = installer.install_from_bytes(zip_buffer.read_bytes(), source="local", dev=True)
check("模板插件安装成功且登记为 L2", entry.get("id") == "datasource-sample" and entry.get("level") == 2,
      str(entry)[:160])

use_sources(["datasource-sample"], "primary_only")
drop_processes()
sample = fn("search_teams")("", 5)
check("门面可调用第三方数据源（source=sample）", sample["source"] == "sample", str(sample)[:220])
check("第三方数据源返回带 sample: 前缀的 ID",
      bool(sample["data"]) and str(sample["data"][0]["team_id"]).startswith("sample:"),
      str(sample["data"])[:200])

# ---------------------------------------------------------------------------
print("== 5. ID 前缀路由 ==")
# ---------------------------------------------------------------------------
use_sources(["builtin-demo", "official-local-import", "datasource-sample"], "primary_only")
drop_processes()
by_demo = fn("get_team")("demo:1001")
check("demo:1001 路由到演示源", by_demo["source"] == "demo" and by_demo["data"]["name"] == "Azure Falcons",
      str(by_demo)[:200])
by_local = fn("get_team")("local:T01")
check("local:T01 路由到本地导入源", by_local["source"] == "local", str(by_local)[:200])
# 无前缀检索走主源（演示包），所以这里直接用模板包自带的示例 ID 验证前缀路由
r_sample = fn("get_team")("sample:S01")
check("sample: 前缀路由到第三方源", r_sample["source"] == "sample", str(r_sample)[:200])
check("sample: 前缀取到模板包的虚构球队",
      bool(r_sample.get("data")) and "星舰" in str(r_sample["data"].get("name")), str(r_sample)[:200])
unknown = fn("get_team")("nowhere:1")
check("未知前缀 → DATASOURCE_SOURCE_UNKNOWN",
      (unknown.get("error") or {}).get("type") == "DATASOURCE_SOURCE_UNKNOWN", str(unknown)[:220])
naked = fn("get_team")("42")
check("裸整数 ID 被拒绝（INVALID_ARGUMENT，提示带前缀）",
      (naked.get("error") or {}).get("type") in ("INVALID_ARGUMENT", "DATASOURCE_SOURCE_UNKNOWN"),
      str(naked)[:200])
local_missing = fn("get_team")("local:T99")
check("本源不存在的 ID → ENTITY_NOT_FOUND 且仍标 local",
      (local_missing.get("error") or {}).get("type") == "ENTITY_NOT_FOUND"
      and local_missing["source"] == "local", str(local_missing)[:200])

# ---------------------------------------------------------------------------
print("== 6. 判断冻结用带前缀的字符串 fixture_id ==")
# ---------------------------------------------------------------------------
from judgments import store  # noqa: E402

use_sources(["builtin-demo"], "primary_only")
drop_processes()
original_brief = facade._fixture_brief
facade._fixture_brief = lambda fid: {
    "fixture_id": str(fid), "league_id": "demo:101",
    "timestamp": int(time.time()) + 86400,
    "home_name": "Azure Falcons", "away_name": "Crimson Stags", "status_short": "NS",
}
try:
    frozen = fn("freeze_judgment")("demo:999888", "home_win", data_snapshot={"xg": 1.2})
finally:
    facade._fixture_brief = original_brief
check("冻结成功并回填带前缀 fixture_id",
      isinstance(frozen.get("data"), dict) and frozen["data"].get("fixture_id") == "demo:999888",
      str(frozen)[:220])
conn = sqlite3.connect(store.DB_PATH)
try:
    row = conn.execute("SELECT fixture_id, typeof(fixture_id), league_id FROM judgments"
                       " ORDER BY id DESC LIMIT 1").fetchone()
finally:
    conn.close()
check("判断库把 fixture_id 存成 TEXT（不存整数）", row and row[1] == "text" and row[0] == "demo:999888",
      str(row))
check("判断库同时保留带前缀 league_id", row and row[2] == "demo:101", str(row))
listed = fn("list_judgments")(None, 5)
check("判断列表里 fixture_id 为字符串",
      listed["data"] and isinstance(listed["data"][0]["fixture_id"], str), str(listed["data"])[:200])
try:
    store.freeze(fixture_id=123456, direction="draw", match_label="x")
    check("判断库拒绝裸整数 fixture_id", False, "未抛异常")
except ValueError as e:
    check("判断库拒绝裸整数 fixture_id", "带数据源前缀" in str(e), str(e))

# ---------------------------------------------------------------------------
print("== 7. 数据源插件反复崩溃 → 标记故障（健康文件 + 自检） ==")
# ---------------------------------------------------------------------------
use_sources(["builtin-demo"], "primary_only")
drop_processes()
ok_first = fn("search_teams")("Azure", 1)
check("故障用例前置：演示源可用", ok_first["source"] == "demo", str(ok_first)[:160])
proc = dsr._SET.by_id("builtin-demo")
check("门面持有常驻子进程", proc is not None and proc.alive(), str(proc))
crash_result = None
for _ in range(4):
    if proc is not None:
        proc.stop()                    # 模拟插件崩溃
        crash_result = fn("search_teams")("Azure", 1)
check("重启 3 次内仍可用（第 3 次重启成功取数）",
      crash_result is not None and crash_result.get("source") == "demo", str(crash_result)[:200])
if proc is not None:
    proc.stop()
crash_result = fn("search_teams")("Azure", 1)
check("窗口内第 4 次崩溃 → DATASOURCE_PLUGIN_FAULTED",
      (crash_result.get("error") or {}).get("type") == "DATASOURCE_PLUGIN_FAULTED",
      str(crash_result)[:240])
check("故障后不再自动重启（进程保持停止）",
      proc is not None and not proc.alive() and proc.state == "faulted", str(proc and proc.state))
health = json.loads(HEALTH.read_text(encoding="utf-8")) if HEALTH.exists() else {}
check("健康文件把该源标成 faulted", (health.get("sources") or {}).get("builtin-demo", {}).get("state") == "faulted",
      json.dumps(health, ensure_ascii=False)[:240])

from app.services import doctor_service  # noqa: E402

item = doctor_service._check_datasources()
check("系统自检体现数据源故障（level=warn 且点名该源）",
      item["level"] == "warn" and ("内置演示数据源" in item["detail"] or "builtin-demo" in item["detail"]),
      json.dumps(item, ensure_ascii=False)[:240])

# 恢复：重新勾选该源（配置变化 → 进程重建）
use_sources(["builtin-demo"], "primary_only")
drop_processes()
recovered = fn("search_teams")("Azure", 1)
check("重新勾选数据源后恢复可用", recovered.get("source") == "demo", str(recovered)[:200])

dsr._SET.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n数据源插件与路由：通过 {passed}，失败 {failed}")
sys.exit(1 if failed else 0)
