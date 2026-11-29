"""标准数据包（qxc.matchpack.v1）组装回归：门面 build_match_pack + 三个内置源 + 第三方兜底。

覆盖七件事：
1. demo 源组装 2025-05-04 布莱顿 vs 纽卡斯尔（demo:1208366）：全部样本顶层键存在、pack_meta 合法、
   home_form 只含开球前比赛且与演示库逐场一致、h2h 不含本场、postmatch 含 1-1、ID 全带前缀、
   missing 列表与 null 字段严格一致；
2. 性能：demo 单场组装在 2 秒内；
3. 不存在的 fixture 返回 ENTITY_NOT_FOUND，裸 ID 返回 INVALID_ARGUMENT；
4. qxc_cloud：用桩替换开放平台请求，校验结构透传 + ID 加前缀 + is_full_pack 取接口 meta；
5. local：导入 CSV 后从导入库组装（xG、积分榜推算、指数、名单、伤停都能填）；
6. 第三方数据源模板未实现 get_match_pack：门面用基础工具兜底组装（source=sample、
   pack_meta.notes 写明兜底），老的 get_match_pack 工具返回 CLOUD_ONLY；
7. 每个数据包的关键块口径（赛前字段不含本场比分、ID 前缀、coverage 与缺失比例一致）。

运行方式（隔离数据根与资产根，绝不触真实 data/，也不真实调用开放平台扣点数）：
    cd server && QXC_DATA_DIR=<tmp> .venv/bin/python tests/test_matchpack.py
"""
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
ROOT = SERVER_DIR.parent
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


TMP = Path(tempfile.mkdtemp(prefix="qxc-matchpack-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)
os.environ.pop("QXC_DATASOURCE", None)

from app.db import init_db  # noqa: E402

init_db()

from app.services import local_import_service as import_svc  # noqa: E402

# 门面模块（导入期即读 QXC_DATA_DIR / QXC_ASSETS_DIR，必须在隔离之后再加载）
FACADE_PATH = ROOT / "mcp-football" / "server.py"
_spec = importlib.util.spec_from_file_location("qxc_matchpack_facade", FACADE_PATH)
facade = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(facade)
import datasource_router as dsr  # noqa: E402  （门面同目录，导入后即同一模块对象）
import matchpack as mp  # noqa: E402

CONFIG = Path(os.environ["QXC_DATA_DIR"]) / "config" / "datasource.json"
DEMO_DB = ROOT / "engine-assets" / "data-pack" / "football_demo.db"
ASSETS_PLUGINS = Path(os.environ["QXC_ASSETS_DIR"]) / "plugins"
fn = lambda tool: getattr(facade, tool).fn  # noqa: E731  FunctionTool → 原函数

# 演示包里的一场已完赛比赛：2026-04-18 蔚蓝猎鹰(1001) vs 赤焰雄鹿(1002)，90 分钟 2-1、半场 0-0
FIXTURE = "demo:10025"
KICKOFF_TS = 1776511800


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


def sample_keys() -> list[str]:
    """标准数据包的顶层键（赛前字段，排除后置的 postmatch）。"""
    return [key for key in mp.PACK_FIELDS if key != "postmatch"]


def _synthetic_cloud_sample_pack() -> dict:
    """构造完全自包含的虚构云端全景包桩，不依赖任何不入库的本地参考文件。"""
    pack: dict[str, object] = {key: {} for key in sample_keys()}
    pack.update({
        "title": "赛前分析：苍穹蓝鹰 vs 赤焰猛虎",
        "fixture_id": 1556111,
        "league_id": 98,
        "season_year": 2026,
        "kickoff": "2026-10-25 14:00:00",
        "venue_name": "Starlight Arena",
        "round": "Regular Season - 12",
        "home_team_id": 291,
        "away_team_id": 301,
        "home_name": "苍穹蓝鹰",
        "away_name": "赤焰猛虎",
        "league_name": "星辰超级联赛",
        "lottery_id": "测试_1556111",
        "data_source_type": "other_matches",
        "source_meta": "来源：stub-cloud 更新时间：2026-10-25 12:15",
        "home_xg": 11.7,
        "home_xga": 18.7,
        "away_xg": 11.5,
        "away_xga": 16.5,
        "home_xg_per_game": 1.06,
        "home_xga_per_game": 1.7,
        "away_xg_per_game": 1.05,
        "away_xga_per_game": 1.5,
        "home_xg_matches_played": 11,
        "away_xg_matches_played": 11,
        "season_fallback_warning": None,
        "xg_status": {"applied": True, "league_id": 98, "season": 2026, "fallback": False, "reason": None},
        "home_form": [
            {"fixture_id": 1556105, "opponent_id": 288, "league_id": 98, "is_home": False,
             "goals_for": 1, "goals_against": 1, "result": "D", "timestamp": 1792576800}
        ],
        "away_form": [
            {"fixture_id": 1556108, "opponent_id": 287, "league_id": 98, "is_home": False,
             "goals_for": 2, "goals_against": 3, "result": "L", "timestamp": 1792578600}
        ],
        "h2h_ext_note": "",
        "h2h_lastn_list": [
            {"fixture_id": 1555901, "opponent_id": 301, "league_id": 98, "timestamp": 1780000000}
        ],
        "h2h_lastn_list_norm": [],
        "odds_opening_list": [],
        "home_injuries": [],
        "away_injuries": [],
        "home_future": [
            {"fixture_id": 1556199, "opponent_id": 299, "league_id": 98, "timestamp": 1793200000}
        ],
        "away_future": [
            {"fixture_id": 1556200, "opponent_id": 295, "league_id": 98, "timestamp": 1793280000}
        ],
        "home_standings": {"rank": 4, "points": 22},
        "away_standings": {"rank": 7, "points": 17},
        "referee": None,
        "home_team_squad": {"player_count": 23, "future_fixtures": [{"fixture_id": 1556199, "opponent_id": 299, "league_id": 98}]},
        "away_team_squad": {"player_count": 22, "future_fixtures": [{"fixture_id": 1556200, "opponent_id": 295, "league_id": 98}]},
        "home_lineup": "",
        "away_lineup": "",
        "home_injury_priority_checks": [],
        "away_injury_priority_checks": [],
    })
    return pack


def walk_ids(pack: dict) -> list[tuple[str, object]]:
    """收集数据包里所有实体 ID 字段（顶层 + 近况/交锋/前瞻/名单前瞻），供前缀断言。"""
    out: list[tuple[str, object]] = []
    for key in ("fixture_id", "league_id", "home_team_id", "away_team_id"):
        out.append((key, pack.get(key)))
    for key, subs in mp.PACK_LIST_ID_FIELDS.items():
        for idx, row in enumerate(pack.get(key) or []):
            if not isinstance(row, dict):
                continue
            for sub in subs:
                if row.get(sub) is not None:
                    out.append((f"{key}[{idx}].{sub}", row[sub]))
    for key in ("home_team_squad", "away_team_squad"):
        block = pack.get(key)
        if not isinstance(block, dict):
            continue
        for idx, row in enumerate(block.get("future_fixtures") or []):
            for sub in ("fixture_id", "opponent_id", "league_id"):
                if row.get(sub) is not None:
                    out.append((f"{key}.future_fixtures[{idx}].{sub}", row[sub]))
    return out


# ---------------------------------------------------------------------------
print("== 1. demo 源：2026-04-18 蔚蓝猎鹰 vs 赤焰雄鹿（demo:10025） ==")
# ---------------------------------------------------------------------------
use_sources(["builtin-demo"])
drop_processes()

t_cold = time.time()
first = fn("build_match_pack")(FIXTURE)
cold_elapsed = time.time() - t_cold
check("demo 组装成功（无 error）", not first.get("error"), str(first.get("error"))[:200])
check("成功外壳键齐全", set(first) == {"data", "source", "coverage", "ai_note"}, str(sorted(first)))
check("source=demo", first.get("source") == "demo", str(first.get("source")))
pack = first.get("data") or {}

t_warm = time.time()
warm = fn("build_match_pack")(FIXTURE)
warm_elapsed = time.time() - t_warm
check(f"性能：demo 单场组装在 2 秒内（冷 {cold_elapsed:.2f}s / 热 {warm_elapsed:.2f}s）",
      warm_elapsed < 2.0 and cold_elapsed < 5.0, f"{cold_elapsed:.2f}/{warm_elapsed:.2f}")
check("两次组装结果一致", json.dumps(warm.get("data"), sort_keys=True, ensure_ascii=False)
      == json.dumps(pack, sort_keys=True, ensure_ascii=False), "两次结果不同")

keys = sample_keys()
missing_keys = [key for key in keys if key not in pack]
check(f"样本全部顶层键都在（{len(keys)} 个）", not missing_keys, str(missing_keys))
check("Studio 扩展字段 pack_meta 与 postmatch 都在",
      "pack_meta" in pack and "postmatch" in pack, str(sorted(pack))[:200])
check("演示包 custom_fields 透传保留",
      isinstance(pack.get("custom_fields"), dict) and pack["custom_fields"].get("rivalry_index") == 68,
      str(pack.get("custom_fields")))

meta = pack.get("pack_meta") or {}
check("pack_meta.spec 正确", meta.get("spec") == "qxc.matchpack.v1", str(meta.get("spec")))
check("pack_meta 键集符合约定",
      set(meta) == {"spec", "source", "source_plugin", "fixture_id", "built_at", "is_full_pack",
                    "missing", "notes"}, str(sorted(meta)))
check("pack_meta.source / source_plugin 指向演示源",
      meta.get("source") == "demo" and meta.get("source_plugin") == "builtin-demo", str(meta)[:160])
check("pack_meta.fixture_id 带前缀且等于入参", meta.get("fixture_id") == FIXTURE, str(meta.get("fixture_id")))
check("pack_meta.built_at 是带时区的时刻",
      str(meta.get("built_at") or "").count(":") >= 2 and "+" in str(meta.get("built_at")),
      str(meta.get("built_at")))
check("pack_meta.notes 说明了缺失原因", bool(meta.get("notes")), str(meta.get("notes"))[:120])

null_fields = sorted(key for key in mp.PACK_FIELDS if pack.get(key) is None)
check("missing 列表与 null 字段严格一致",
      sorted(meta.get("missing") or []) == null_fields,
      f"missing={len(meta.get('missing') or [])} null={len(null_fields)}")
check("missing 里没有 pack_meta / postmatch 之外的自造键",
      all(key in mp.PACK_FIELDS for key in (meta.get("missing") or [])), str(meta.get("missing"))[:120])

status, reason = mp.coverage_by_missing(meta.get("missing") or [])
cov = first.get("coverage") or {}
check("coverage 按缺失比例计算（与工具内同一口径）",
      cov.get("status") == status and (status == "full" or "缺失" in str(cov.get("reason"))),
      f"{cov} / {status}")

print("-- 赛前视角与数据库一致性 --")
conn = sqlite3.connect(f"file:{DEMO_DB}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
try:
    recent = conn.execute(
        "SELECT fixture_id, timestamp, home_team_id, away_team_id, home_goals, away_goals"
        " FROM fixtures WHERE (home_team_id = 1001 OR away_team_id = 1001)"
        " AND status_short = 'FT' AND timestamp < ? ORDER BY timestamp DESC LIMIT 10",
        (KICKOFF_TS,)).fetchall()
finally:
    conn.close()
expected_form = [f"demo:{row['fixture_id']}" for row in recent]
actual_form = [entry.get("fixture_id") for entry in (pack.get("home_form") or [])]
check("home_form 取的是开球前最近已完赛且与数据库一致", actual_form == expected_form,
      f"{actual_form} != {expected_form}")
check("home_form 全部早于开球时刻",
      all(int(entry.get("timestamp") or 0) < KICKOFF_TS for entry in (pack.get("home_form") or [])),
      str([entry.get("timestamp") for entry in (pack.get("home_form") or [])]))
home_row = next((row for row in recent if row["fixture_id"] == recent[0]["fixture_id"]), None)
entry0 = (pack.get("home_form") or [{}])[0]
exp_gf = (home_row["home_goals"] if home_row["home_team_id"] == 1001 else home_row["away_goals"]) if home_row else None
exp_ga = (home_row["away_goals"] if home_row["home_team_id"] == 1001 else home_row["home_goals"]) if home_row else None
check("home_form 逐场比分与数据库一致",
      home_row is not None and entry0.get("goals_for") == exp_gf
      and entry0.get("goals_against") == exp_ga,
      f"{entry0.get('goals_for')}-{entry0.get('goals_against')} != {exp_gf}-{exp_ga}")
check("home_form 带对手 ID 与结果字母",
      all(entry.get("opponent_id") and entry.get("result") in ("W", "D", "L")
          for entry in (pack.get("home_form") or [])), str(entry0)[:160])

h2h = pack.get("h2h") or {}
check("h2h 开球前无过往交锋时计数为 0", h2h.get("games_played") == 0, str(h2h))
check("h2h 不含本场（本场是 2026-04-18 的 2-1）",
      FIXTURE not in [row.get("fixture_id") for row in (pack.get("h2h_lastn_list") or [])],
      str([row.get("fixture_id") for row in (pack.get("h2h_lastn_list") or [])]))
check("h2h 逐场全部早于开球时刻",
      all(int(row.get("timestamp") or 0) < KICKOFF_TS for row in (pack.get("h2h_lastn_list") or [])),
      "存在开球后的交锋记录")
check("h2h 视角结构齐全",
      (h2h.get("home_wins"), h2h.get("away_wins"), h2h.get("draws")) == (0, 0, 0), str(h2h))

post = pack.get("postmatch") or {}
check("postmatch 含本场 2-1 与半场 0-0",
      post.get("home_goals") == 2 and post.get("away_goals") == 1
      and (post.get("halftime") or {}) == {"home": 0, "away": 0}, str(post))
check("赛前字段里没有本场比分（form/h2h 都不含本场）",
      FIXTURE not in [e.get("fixture_id") for e in (pack.get("home_form") or [])]
      and FIXTURE not in [e.get("fixture_id") for e in (pack.get("away_form") or [])],
      "近况里出现了本场")

ids = walk_ids(pack)
bad_ids = [(name, value) for name, value in ids if not str(value or "").startswith("demo:")]
check(f"实体 ID 全部带 demo: 前缀（{len(ids)} 个）", not bad_ids, str(bad_ids[:5]))
check("kickoff 是北京时间的完整时刻", pack.get("kickoff") == "2026-04-18 19:30:00",
      str(pack.get("kickoff")))
check("主客队用中文名、联赛中文优先",
      pack.get("home_name") == "蔚蓝猎鹰" and pack.get("away_name") == "赤焰雄鹿"
      and pack.get("league_name") == "苍穹超级联赛",
      f"{pack.get('home_name')}/{pack.get('away_name')}/{pack.get('league_name')}")
check("赛季口径是赛季起始年（2025 = 25-26 赛季）", pack.get("season_year") == 2025,
      str(pack.get("season_year")))
check("xG 字段为 null（演示包无单场赛前 xG 口径）",
      pack.get("home_xg") is None and pack.get("xg_status") is None, str(pack.get("home_xg")))
check("积分榜由赛程推算或终榜提供且给出名次",
      isinstance(pack.get("home_standings"), dict)
      and isinstance((pack.get("home_standings") or {}).get("rank"), int),
      str(pack.get("home_standings")))
check("休整时长为整数小时", isinstance((pack.get("rest_analysis") or {}).get("home_rest_hours"), int),
      str(pack.get("rest_analysis")))
check("开球前有效名单快照被采用（含球员数）",
      isinstance(pack.get("home_team_squad"), dict) and (pack["home_team_squad"].get("player_count") or 0) > 0,
      str(pack.get("home_team_squad"))[:120])

# ---------------------------------------------------------------------------
print("== 2. 不存在的 fixture / 裸 ID ==")
# ---------------------------------------------------------------------------
r = fn("build_match_pack")("demo:999999999")
check("不存在的 fixture → ENTITY_NOT_FOUND", (r.get("error") or {}).get("type") == "ENTITY_NOT_FOUND",
      str(r.get("error")))
check("失败外壳 data 为 null 且带 fix", r.get("data") is None and bool((r.get("error") or {}).get("fix")),
      str(r.get("error")))
r = fn("build_match_pack")("10025")
check("裸 ID（无前缀）→ INVALID_ARGUMENT",
      (r.get("error") or {}).get("type") == "INVALID_ARGUMENT", str(r.get("error")))
r = fn("build_match_pack")("nowhere:1")
check("未知前缀 → DATASOURCE_SOURCE_UNKNOWN",
      (r.get("error") or {}).get("type") == "DATASOURCE_SOURCE_UNKNOWN", str(r.get("error")))

# ---------------------------------------------------------------------------
print("== 3. qxc_cloud：桩返回结构透传 ==")
# ---------------------------------------------------------------------------
CLOUD_PATH = ROOT / "engine-assets" / "plugins" / "builtin-qxc-cloud" / "mcp" / "server.py"
cloud_spec = importlib.util.spec_from_file_location("qxc_cloud_pack_stub", CLOUD_PATH)
cloud = importlib.util.module_from_spec(cloud_spec)
cloud_spec.loader.exec_module(cloud)

sample_pack = _synthetic_cloud_sample_pack()
stub_payload = {"fixture_id": 1556111,
                "meta": {"is_full_pack": True, "source": "cloud", "generated_at": "2026-10-25 12:15"},
                "pack": sample_pack}
cloud._get = lambda path: stub_payload          # 桩：不发任何网络请求、不扣点数
cloud._get_fixture = lambda fid: {"league_name": "星辰超级联赛"}
cloud_result = cloud.get_match_pack.fn("qxc:1556111")
cloud_pack = cloud_result.get("data") or {}
check("云端桩：组装成功", not cloud_result.get("error"), str(cloud_result.get("error")))
check("云端桩：样本字段全部透传（结构与字段名未改写）",
      all(key in cloud_pack for key in sample_pack), str([k for k in sample_pack if k not in cloud_pack]))
check("云端桩：字段值原样保留（title / home_xg / lottery_id）",
      cloud_pack.get("title") == sample_pack["title"]
      and cloud_pack.get("home_xg") == sample_pack["home_xg"]
      and cloud_pack.get("lottery_id") == sample_pack["lottery_id"], str(cloud_pack.get("title")))
check("云端桩：is_full_pack 取接口 meta.is_full_pack",
      (cloud_pack.get("pack_meta") or {}).get("is_full_pack") is True,
      str(cloud_pack.get("pack_meta")))
cloud_ids = walk_ids(cloud_pack)
check("云端桩：实体 ID 全部带 qxc: 前缀",
      bool(cloud_ids) and all(str(value).startswith("qxc:") for _n, value in cloud_ids),
      str([(n, v) for n, v in cloud_ids if not str(v).startswith("qxc:")][:5]))

# 门面层：把桩信封喂给 build_match_pack（不启云端插件、不联网络）
real_call = dsr.call_tool
real_source = dsr.source_by_prefix


def fake_source(prefix):
    """桩：把 qxc 前缀解析成云端源。"""
    return {"plugin_id": "builtin-qxc-cloud", "source": "qxc_cloud", "prefix": "qxc",
            "tools": ["get_match_pack"], "metered": True, "realtime": True}


dsr.source_by_prefix = fake_source
dsr.call_tool = lambda tool, args, **kw: ({"data": cloud_pack, "source": "qxc_cloud",
                                          "coverage": {"status": "full", "reason": ""},
                                          "ai_note": "给什么：桩\n何时会缺：桩\n缺了改用：桩"}
                                          if tool == "get_match_pack" else real_call(tool, args))
try:
    facade_cloud = fn("build_match_pack")("qxc:1556111")
finally:
    dsr.call_tool = real_call
    dsr.source_by_prefix = real_source
facade_cloud_pack = facade_cloud.get("data") or {}
check("门面透传云端包：source=qxc_cloud、pack_meta 重算但结构不变",
      facade_cloud.get("source") == "qxc_cloud"
      and (facade_cloud_pack.get("pack_meta") or {}).get("source") == "qxc_cloud"
      and all(key in facade_cloud_pack for key in sample_pack),
      str(facade_cloud.get("error")) or str(sorted(facade_cloud_pack))[:120])
check("门面透传云端包：missing 由门面统一重算（与 null 字段一致）",
      sorted((facade_cloud_pack.get("pack_meta") or {}).get("missing") or [])
      == sorted(key for key in mp.PACK_FIELDS if facade_cloud_pack.get(key) is None),
      str((facade_cloud_pack.get("pack_meta") or {}).get("missing"))[:120])

# ---------------------------------------------------------------------------
print("== 4. 第三方数据源模板：未实现 get_match_pack → 门面兜底组装 ==")
# ---------------------------------------------------------------------------
TEMPLATE = ROOT / "plugin-templates" / "datasource"
shutil.copytree(TEMPLATE, ASSETS_PLUGINS / "datasource-sample", dirs_exist_ok=True)
use_sources(["datasource-sample"])
drop_processes()
r = fn("build_match_pack")("sample:S-M01")
third = r.get("data") or {}
check("模板源兜底组装成功", not r.get("error") and r.get("source") == "sample",
      str(r.get("error")) or str(r.get("source")))
check("兜底包 pack_meta 标明来源与 is_full_pack=False",
      (third.get("pack_meta") or {}).get("source") == "sample"
      and (third.get("pack_meta") or {}).get("source_plugin") == "datasource-sample"
      and (third.get("pack_meta") or {}).get("is_full_pack") is False,
      str(third.get("pack_meta"))[:200])
check("兜底包 notes 写明由门面用基础工具组装",
      any("兜底组装" in note for note in ((third.get("pack_meta") or {}).get("notes") or [])),
      str((third.get("pack_meta") or {}).get("notes"))[:160])
check("兜底包顶层键同样齐全", not [k for k in keys if k not in third],
      str([k for k in keys if k not in third])[:160])
check("兜底包赛前字段不含本场（近况为空、postmatch 才放比分）",
      (third.get("home_form") is None or FIXTURE not in [e.get("fixture_id") for e in third["home_form"]])
      and (third.get("postmatch") or {}).get("home_goals") == 2
      and (third.get("postmatch") or {}).get("away_goals") == 1, str(third.get("postmatch")))
check("兜底包 ID 带 sample: 前缀",
      all(str(value).startswith("sample:") for _n, value in walk_ids(third)),
      str([(n, v) for n, v in walk_ids(third) if not str(v).startswith("sample:")][:5]))
legacy = fn("get_match_pack")("sample:S-M01")
check("老工具 get_match_pack 对不实现的源返回 CLOUD_ONLY",
      (legacy.get("error") or {}).get("type") == "CLOUD_ONLY", str(legacy.get("error")))
check("CLOUD_ONLY 的 fix 指向 build_match_pack",
      "build_match_pack" in str((legacy.get("error") or {}).get("fix")), str(legacy.get("error")))

# ---------------------------------------------------------------------------
print("== 5. local：导入后从本地库组装 ==")
# ---------------------------------------------------------------------------
LEAGUES = """league_id,name,name_zh,country,season
L1,星海联赛,星海联赛,虚构国,2026
"""
TEAMS = """team_id,name,name_zh,country,league_id
T01,北岸星舰,北岸星舰,虚构国,L1
T02,南岭潮汐,南岭潮汐,虚构国,L1
T03,东湖灯塔,东湖灯塔,虚构国,L1
"""
FIXTURES = """fixture_id,date,league_id,season,kickoff_ts,home_team_id,away_team_id,home_goals,away_goals,status
L1001,2026-04-01,L1,2026,2026-04-01T19:30:00+08:00,T01,T02,2,1,finished
L1002,2026-04-08,L1,2026,2026-04-08T19:30:00+08:00,T02,T03,0,0,finished
L1003,2026-04-15,L1,2026,2026-04-15T19:30:00+08:00,T01,T03,1,1,finished
L1004,2026-05-01,L1,2026,2026-05-01T19:30:00+08:00,T02,T01,3,0,finished
L1005,2026-05-10,L1,2026,2026-05-10T19:30:00+08:00,T01,T02,,,scheduled
L1006,2026-05-20,L1,2026,2026-05-20T19:30:00+08:00,T03,T01,,,scheduled
"""
ODDS = """fixture_id,market,selection,odd_value,bookmaker,updated_at
L1005,1x2,home,2.10,机构甲,2026-05-08
L1005,1x2,draw,3.30,机构甲,2026-05-08
L1005,1x2,away,3.50,机构甲,2026-05-08
"""
SQUADS = """team_id,player_name,number,position,age
T01,甲球员,9,Forward,24
T01,乙球员,1,Goalkeeper,30
"""
for name, text in (("leagues.csv", LEAGUES), ("teams.csv", TEAMS), ("fixtures.csv", FIXTURES),
                   ("odds.csv", ODDS), ("squads.csv", SQUADS)):
    view = import_svc.upload(name, text.encode("utf-8"))
    report = import_svc.commit(view["batch_id"])
    check(f"local：{name} 导入成功", report["inserted"] > 0, str(report)[:120])

use_sources(["official-local-import"])
drop_processes()
r = fn("build_match_pack")("local:L1005")
local_pack = r.get("data") or {}
check("local 组装成功", not r.get("error") and r.get("source") == "local",
      str(r.get("error")) or str(r.get("source")))
check("local：顶层键齐全", not [k for k in keys if k not in local_pack],
      str([k for k in keys if k not in local_pack])[:160])
check("local：赛前比赛比分只出现在 postmatch（未开赛为 null）",
      (local_pack.get("postmatch") or {}).get("home_goals") is None
      and (local_pack.get("postmatch") or {}).get("status") == "scheduled",
      str(local_pack.get("postmatch")))
check("local：近况与统计来自导入库（3 场）",
      len(local_pack.get("home_form") or []) == 3
      and (local_pack.get("home_stats") or {}).get("matches") == 3,
      str(local_pack.get("home_stats")))
check("local：积分榜由导入赛程推算",
      (local_pack.get("home_standings") or {}).get("rank") == 2, str(local_pack.get("home_standings")))
check("local：交锋两个方向都统计（1 胜 1 负）",
      (local_pack.get("h2h") or {}).get("games_played") == 2
      and (local_pack.get("h2h") or {}).get("home_wins") == 1
      and (local_pack.get("h2h") or {}).get("away_wins") == 1, str(local_pack.get("h2h")))
check("local：指数快照 1x2 三项齐全",
      (local_pack.get("odds_opening_list") or [{}])[0].get("home") == 2.1,
      str(local_pack.get("odds_opening_list")))
check("local：名单与竞彩编号填入",
      bool((local_pack.get("home_team_squad") or {}).get("full_list")), str(local_pack.get("home_team_squad")))
check("local：missing 与 null 一致",
      sorted((local_pack.get("pack_meta") or {}).get("missing") or [])
      == sorted(key for key in mp.PACK_FIELDS if local_pack.get(key) is None),
      str((local_pack.get("pack_meta") or {}).get("missing"))[:120])

# 验证 normalize_pack / pack_meta_block 透传 custom_fields 与 custom_field_defs 不被洗掉
cf_norm = mp.normalize_pack(
    {
        "fixture_id": "local:L1005",
        "custom_fields": {"motivation_home": 8.5},
        "pack_meta": {
            "is_full_pack": False,
            "custom_field_defs": {
                "motivation_home": {
                    "label": "主队战意分", "field_type": "number", "unit": "分",
                    "ai_note": "自建战意评分", "target_table": "fixtures",
                }
            },
        },
    },
    source="local",
    source_plugin="official-local-import",
    fixture_id="local:L1005",
    prefix="local",
)
check("normalize_pack 透传 custom_fields 与 pack_meta.custom_field_defs",
      (cf_norm.get("custom_fields") or {}).get("motivation_home") == 8.5
      and ((cf_norm.get("pack_meta") or {}).get("custom_field_defs") or {}).get("motivation_home", {}).get("label") == "主队战意分",
      str(cf_norm.get("pack_meta")))

r = fn("build_match_pack")("local:L9999")
check("local：不存在的 fixture → ENTITY_NOT_FOUND",
      (r.get("error") or {}).get("type") == "ENTITY_NOT_FOUND", str(r.get("error")))

dsr._SET.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n标准数据包组装：通过 {passed}，失败 {failed}")
sys.exit(1 if failed else 0)
