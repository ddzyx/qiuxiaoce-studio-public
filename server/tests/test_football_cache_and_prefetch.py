"""统一标准足球库、云端自动落库缓存、TTL 策略与订阅式定时预拉取回归测试。

运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_football_cache_and_prefetch.py
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(SERVER_DIR / "tests"))

TMP = Path(tempfile.mkdtemp(prefix="qxc-fb-cache-"))
from _iso import isolate  # noqa: E402

isolate(TMP)

from fastapi.testclient import TestClient  # noqa: E402
import qxc_football_store as fb_store  # noqa: E402
from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import football_cache_service, scheduler_service, settings_service  # noqa: E402

init_db()
fb_store.init_football_db()
client = TestClient(app, base_url="http://127.0.0.1:8620", headers={"Origin": "http://127.0.0.1:8620"})

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def _fn(tool):
    return getattr(tool, "fn", tool)


def test_schema_and_policy_recalc() -> None:
    print("== 1. 标准库 15 张表初始化、WAL 模式与 TTL 重算 ==")
    db_file = fb_store.football_db_path()
    check("football.db 在隔离目录创建", db_file.is_file(), str(db_file))
    with fb_store.db() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        tables = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    check("WAL 模式已开启", str(mode).lower() == "wal", str(mode))
    expected_tables = {
        "leagues", "teams", "fixtures", "fixture_stats", "h2h", "standings",
        "player_rankings", "squads", "injuries", "odds", "odds_movements",
        "match_packs", "custom_field_defs", "cache_entries", "import_batches",
    }
    check("15 张标准表全部建齐", expected_tables <= tables, str(sorted(expected_tables - tables)))

    # 写入一条 standings 缓存并把 TTL 从 7 天改为 5 天，验证 expires_at 重算
    now = int(time.time())
    fb_store.set_cache("standings:39:", "standings", "qxc", {"standings": [{"team_id": "qxc:42"}]}, now_ts=now)
    fb_store.save_policy(ttl_minutes={"standings": 5 * 1440})
    with fb_store.db() as conn:
        row = conn.execute("SELECT expires_at, is_permanent FROM cache_entries WHERE cache_key = 'standings:39:'").fetchone()
    check("积分榜 TTL 改 5 天后 expires_at 重算正确",
          row is not None and int(row["expires_at"]) == now + 5 * 1440 * 60 and int(row["is_permanent"]) == 0,
          str(dict(row) if row else None))
    # 恢复默认 7 天并清理用例 1 缓存以免影响用例 2
    fb_store.save_policy(ttl_minutes={"standings": 7 * 1440})
    fb_store.clear_cache()


def test_cloud_plugin_read_through_cache() -> None:
    print("== 2. builtin-qxc-cloud Read-Through 缓存、完整包拆解与降级包拒缓 ==")
    cloud_path = ROOT / "engine-assets" / "plugins" / "builtin-qxc-cloud" / "mcp" / "server.py"
    spec = importlib.util.spec_from_file_location("qxc_cloud_cache_test", str(cloud_path))
    cloud = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(cloud)

    calls: list[str] = []

    def fake_get(path: str, **query):
        calls.append(path)
        if path == "standings":
            return {
                "league": {"league_id": 39, "name_zh": "英超"},
                "season": "2026",
                "data": [
                    {
                        "rank": 1, "team_id": 42, "team_name": "阿森纳", "points": 31,
                        "matches_played": 12, "wins": 10, "draws": 1, "losses": 1,
                        "goals_for": 28, "goals_against": 9, "goals_diff": 19,
                    }
                ],
            }
        if path == "fixtures/9001":
            return {
                "data": {
                    "fixture_id": 9001, "date": "2026-11-20T20:00:00+08:00",
                    "status": "FT", "status_zh": "已完赛",
                    "league_id": 39, "league_name": "英超",
                    "home_team_id": 42, "home_team": "阿森纳",
                    "away_team_id": 50, "away_team": "曼城",
                    "goals": {"fulltime": {"home": 2, "away": 1}, "halftime": {"home": 1, "away": 0}},
                }
            }
        if path == "match-pack/9002":
            return {
                "fixture_id": 9002,
                "meta": {"is_full_pack": False, "quality": "degraded", "generated_at": "2026-11-28 12:00"},
                "pack": {"fixture_id": 9002, "league_name": "英超", "title": "降级预览"},
            }
        if path == "match-pack/9003":
            return {
                "fixture_id": 9003,
                "meta": {"is_full_pack": True, "quality": "complete", "generated_at": "2026-11-28 12:05"},
                "pack": {
                    "fixture_id": 9003, "league_id": 39, "league_name": "英超",
                    "home_team_id": 42, "home_name": "阿森纳",
                    "away_team_id": 33, "away_name": "曼联",
                    "kickoff": "2026-11-28T23:00:00+08:00",
                    "home_injuries": [{"player_name": "球员甲", "injury_type": "injury"}],
                    "market_fluctuation": {
                        "reference": [{"group": "result", "option": "主胜", "value": 1.85, "updated": "2026-11-28"}],
                        "movements": [{"market_type": "1x2", "is_open": True, "value": 1.85, "at": "2026-11-28"}],
                    },
                },
            }
        return {"data": []}

    with mock.patch.object(cloud, "_get", side_effect=fake_get):
        r1 = _fn(cloud.get_standings)("qxc:39")
        r2 = _fn(cloud.get_standings)("qxc:39")
        r3 = _fn(cloud.get_standings)("qxc:39", force_refresh=True)
        fx1 = _fn(cloud.get_fixture)("qxc:9001")
        fx2 = _fn(cloud.get_fixture)("qxc:9001")
        deg = _fn(cloud.get_match_pack)("qxc:9002")
        full_pk = _fn(cloud.get_match_pack)("qxc:9003")
        full_pk2 = _fn(cloud.get_match_pack)("qxc:9003")

    check("首次走云端，二次命中缓存(不调 _get)，force_refresh 再次重拉",
          calls.count("standings") == 2
          and (r1.get("_cache") or {}).get("hit") is False
          and (r2.get("_cache") or {}).get("hit") is True
          and (r3.get("_cache") or {}).get("hit") is False,
          f"calls={calls}, r2={r2.get('_cache')}")
    check("已完赛 get_fixture 自动永久缓存",
          calls.count("fixtures/9001") == 1
          and (fx1.get("_cache") or {}).get("data_type") == "finished_fixtures"
          and (fx2.get("_cache") or {}).get("hit") is True
          and (fx2.get("_cache") or {}).get("is_permanent") is True,
          str(fx2.get("_cache")))
    check("降级 match-pack 不写缓存，完整包写入且命中缓存并拆解进标准表",
          (deg.get("_cache") or {}).get("cached") is False
          and calls.count("match-pack/9003") == 1
          and (full_pk2.get("_cache") or {}).get("hit") is True
          and bool(full_pk.get("data")),
          f"deg={deg.get('_cache')}, calls={calls}")

    # 验证标准表落库与 local 数据隔离清理
    fb_store.mirror_local_import_rows("teams", [{"team_id": "local:101", "name": "自导球队"}], "abcd1234")
    with fb_store.db() as conn:
        st_cnt = conn.execute("SELECT COUNT(*) FROM standings WHERE source = 'qxc'").fetchone()[0]
        inj_cnt = conn.execute("SELECT COUNT(*) FROM injuries WHERE source = 'qxc' AND team_id = 'qxc:42'").fetchone()[0]
        odds_cnt = conn.execute("SELECT COUNT(*) FROM odds WHERE source = 'qxc' AND fixture_id = 'qxc:9003'").fetchone()[0]
    check("完整数据包顺带拆解落库 standings/injuries/odds",
          st_cnt >= 1 and inj_cnt >= 1 and odds_cnt >= 1,
          f"st={st_cnt}, inj={inj_cnt}, odds={odds_cnt}")

    cleared = fb_store.clear_cache(expired_only=False)
    with fb_store.db() as conn:
        local_left = conn.execute("SELECT COUNT(*) FROM teams WHERE source = 'local'").fetchone()[0]
        qxc_left = conn.execute("SELECT COUNT(*) FROM standings WHERE source = 'qxc'").fetchone()[0]
    check("清空云端缓存后 qxc 清零且 local 用户导入完整保留",
          cleared["removed_cache_entries"] >= 2 and qxc_left == 0 and local_left == 1,
          f"cleared={cleared}, qxc_left={qxc_left}, local_left={local_left}")


def test_router_cache_hit_exempt_from_budget() -> None:
    print("== 3. 门面 datasource_router 缓存命中退回单轮计费熔断计数 ==")
    sys.path.insert(0, str(ROOT / "mcp-football"))
    import datasource_router as dsr

    dsr.reset_metered_budget()
    old_limit = os.environ.get(dsr.ENV_METERED_LIMIT)
    os.environ[dsr.ENV_METERED_LIMIT] = "1"
    try:
        fake_proc = mock.MagicMock()
        fake_proc.plugin_id = "builtin-qxc-cloud"
        fake_proc.state = "ok"
        fake_proc.alive.return_value = True
        fake_proc.capabilities = {"source_name": "qxc_cloud", "metered": True, "free_tools": []}
        fake_proc.call_tool.return_value = {
            "data": {"fixture_id": "qxc:1"},
            "source": "qxc_cloud",
            "coverage": {"status": "full", "reason": ""},
            "ai_note": "给什么：详情\n何时会缺：无\n缺了改用：无\n本次：命中本地标准库缓存（0 点数）",
            "_cache": {"hit": True},
        }
        with mock.patch.object(dsr._SET, "_write_health"):
            r1 = dsr._invoke(fake_proc, "get_fixture", {"fixture_id": "qxc:1"})
            r2 = dsr._invoke(fake_proc, "get_fixture", {"fixture_id": "qxc:1"})
        check("连续 2 次命中缓存未触发 limit=1 熔断，且外壳已剥离 _cache",
              not r1.get("error") and not r2.get("error") and "_cache" not in r1,
              f"r1={r1}, r2={r2}")

        dsr.reset_metered_budget()
        fake_proc.call_tool.side_effect = [
            {
                "data": [{"fixture_id": "qxc:10"}],
                "source": "qxc_cloud",
                "coverage": {"status": "full", "reason": ""},
                "ai_note": "ok",
                "_billing": {"billing_rule": "free_endpoint", "credits_charged": 0},
            },
            {
                "data": {"fixture_id": "qxc:10"},
                "source": "qxc_cloud",
                "coverage": {"status": "full", "reason": ""},
                "ai_note": "ok",
                "_billing": {"billing_rule": "standard_price", "credits_charged": 2},
            },
        ]
        with mock.patch.object(dsr._SET, "_write_health"):
            rf1 = dsr._invoke(fake_proc, "list_fixtures", {"date": "2026-11-29", "limit": 50})
            rf2 = dsr._invoke(fake_proc, "get_fixture", {"fixture_id": "qxc:10"})
        check("free_endpoint 免费接口不占用 limit=1 计费熔断名额",
              not rf1.get("error") and not rf2.get("error"),
              f"rf1={rf1}, rf2={rf2}")
    finally:
        dsr.reset_metered_budget()
        if old_limit is None:
            os.environ.pop(dsr.ENV_METERED_LIMIT, None)
        else:
            os.environ[dsr.ENV_METERED_LIMIT] = old_limit


def test_api_routes_and_prefetch_budget() -> None:
    print("== 4. 后端 REST 接口与订阅预拉取点数预算保护 ==")
    r = client.get("/api/data/cache/overview")
    check("GET /api/data/cache/overview -> 200", r.status_code == 200 and r.json()["data"]["db_name"] == "football.db", r.text[:200])

    r = client.put("/api/data/cache/policy", json={"ttl_minutes": {"standings": 7200}})
    check("PUT /api/data/cache/policy 改 5 天 -> 200",
          r.status_code == 200 and r.json()["data"]["ttl_minutes"]["standings"] == 7200, r.text[:200])

    r_bad = client.put("/api/data/cache/policy", json={"ttl_minutes": {"unknown_key": 60}})
    check("非法数据类型 -> 422 CACHE_POLICY_INVALID",
          r_bad.status_code == 422 and r_bad.json()["error"]["type"] == "CACHE_POLICY_INVALID", r_bad.text[:200])

    r_pre = client.put(
        "/api/data/prefetch/config",
        json={
            "enabled": True,
            "daily_time": "08:30",
            "include_lottery": True,
            "league_ids": ["qxc:39"],
            "league_labels": {"qxc:39": "英超"},
            "fetch_match_packs": True,
            "prematch_refresh_enabled": True,
            "prematch_lead_hours": 2,
            "daily_credit_limit": 75,
        },
    )
    check("PUT /api/data/prefetch/config -> 200 且联动开启 cloud_prefetch",
          r_pre.status_code == 200
          and r_pre.json()["data"]["config"]["enabled"] is True
          and scheduler_service.status()["jobs"]["cloud_prefetch"]["enabled"] is True,
          r_pre.text[:200])

    r_bad_pre = client.put("/api/data/prefetch/config", json={"daily_time": "99:99"})
    check("非法时间格式 -> 422 PREFETCH_CONFIG_INVALID",
          r_bad_pre.status_code == 422 and r_bad_pre.json()["error"]["type"] == "PREFETCH_CONFIG_INVALID",
          r_bad_pre.text[:200])

    # 模拟云端源已启用 + 就绪，测试每日点数上限 75 点只允许拉 1 场(50点)即停手（第 2 场需 50 -> 超 75）
    fake_ds = {
        "enabled": ["builtin-qxc-cloud"],
        "options": {"builtin-qxc-cloud": {"ready": True}},
    }
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S+08:00", time.localtime(time.time() + 5 * 3600))
    day_str = football_cache_service._today_cn_str()
    mcp_calls: list[tuple[str, dict]] = []

    async def fake_mcp_call(tool: str, args: dict):
        mcp_calls.append((tool, dict(args)))
        if tool == "list_fixtures":
            return {
                "data": [
                    {
                        "fixture_id": "qxc:801", "league_id": "qxc:39",
                        "date": day_str, "kickoff_ts": now_iso, "status_short": "NS",
                        "cn_lottery_code": "周六001", "home_team_id": "qxc:1", "away_team_id": "qxc:2",
                    },
                    {
                        "fixture_id": "qxc:802", "league_id": "qxc:39",
                        "date": day_str, "kickoff_ts": now_iso, "status_short": "NS",
                        "cn_lottery_code": "周六002", "home_team_id": "qxc:3", "away_team_id": "qxc:4",
                    },
                ],
                "source": "qxc_cloud",
                "coverage": {"status": "full", "reason": ""},
                "ai_note": "ok",
            }
        if tool == "get_standings":
            return {"data": {"standings": []}, "source": "qxc_cloud", "coverage": {"status": "empty", "reason": "none"}, "ai_note": "ok"}
        if tool == "get_match_pack":
            return {"data": {"fixture_id": args["fixture_id"]}, "source": "qxc_cloud", "coverage": {"status": "full", "reason": ""}, "ai_note": "ok"}
        return {"data": None, "source": "qxc_cloud", "coverage": {"status": "empty", "reason": "none"}, "ai_note": "ok"}

    settings_service.set_internal_settings({
        football_cache_service.KEY_PREFETCH_USED: 0,
        football_cache_service.KEY_PREFETCH_DATE: day_str,
    })
    with mock.patch.object(settings_service, "get_datasource", return_value=fake_ds), \
         mock.patch.object(football_cache_service.mcp_client, "call_tool", side_effect=fake_mcp_call):
        res = asyncio.run(scheduler_service.run_job("cloud_prefetch", trigger_source="manual"))

    pack_calls = [c for c in mcp_calls if c[0] == "get_match_pack"]
    check("每日点数上限 75 点时拉满 1 场(50点)自动停手防超支",
          res["ok"] is True and len(pack_calls) == 1 and res["result"]["budget_stopped"] is True
          and res["result"]["credits_used_today"] == 50,
          f"res={res}, pack_calls={pack_calls}")


def test_cloud_plugin_subprocess_imports_football_store() -> None:
    print("== 5. 独立子进程加载 builtin-qxc-cloud 时 _REPO_ROOT 与 _fb_store 必须就绪 ==")
    cloud_path = ROOT / "engine-assets" / "plugins" / "builtin-qxc-cloud" / "mcp" / "server.py"
    code = (
        "import importlib.util, json; "
        f"spec = importlib.util.spec_from_file_location('cloud_sub', {str(cloud_path)!r}); "
        "mod = importlib.util.module_from_spec(spec); "
        "spec.loader.exec_module(mod); "
        "print(json.dumps({'repo_root': mod._REPO_ROOT, 'has_store': mod._fb_store is not None}))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(TMP),
        env={**os.environ, "QXC_DATA_DIR": str(TMP)},
        capture_output=True,
        text=True,
        timeout=20,
    )
    info = {}
    if proc.returncode == 0 and proc.stdout.strip():
        info = json.loads(proc.stdout.strip().splitlines()[-1])
    check(
        "独立子进程 _REPO_ROOT 指向仓库根且 _fb_store 不为 None",
        proc.returncode == 0
        and info.get("repo_root") == str(ROOT)
        and info.get("has_store") is True,
        f"rc={proc.returncode}, out={proc.stdout!r}, err={proc.stderr!r}",
    )


def main() -> int:
    test_schema_and_policy_recalc()
    test_cloud_plugin_read_through_cache()
    test_router_cache_hit_exempt_from_budget()
    test_api_routes_and_prefetch_budget()
    test_cloud_plugin_subprocess_imports_football_store()
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
