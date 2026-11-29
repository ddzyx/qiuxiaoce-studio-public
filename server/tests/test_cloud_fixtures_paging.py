"""内置云端数据源（builtin-qxc-cloud）免费公共赛程优先、游标翻页、HTTP 400 映射与免费榜单工具回归测试。"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import tempfile
import urllib.error
from pathlib import Path
from unittest import mock

_TEST_DATA_DIR = tempfile.mkdtemp(prefix="qxc-cloud-paging-")
os.environ["QXC_DATA_DIR"] = _TEST_DATA_DIR

ROOT = Path(__file__).resolve().parents[2]
MOD_PATH = ROOT / "engine-assets" / "plugins" / "builtin-qxc-cloud" / "mcp" / "server.py"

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


def _load_mod():
    spec = importlib.util.spec_from_file_location("qxc_cloud_mcp_test", str(MOD_PATH))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    if getattr(mod, "_fb_store", None) is not None:
        mod._fb_store.clear_cache()
    return mod


def _fn(tool):
    """兼容 FastMCP FunctionTool 对象或普通函数。"""
    return getattr(tool, "fn", tool)


def test_single_day_free_public_endpoint() -> None:
    print("== 1. 单日 <=60 场走免费 public/today-fixtures（0 点数，不触发计费 /fixtures） ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
        return {
            "data": [
                {
                    "fixture_id": 1001,
                    "date": "2026-11-28T12:00:00+08:00",
                    "status": "NS",
                    "league_id": 39,
                    "league_name": "英超",
                    "home_team_id": 1,
                    "away_team_id": 2,
                    "home_team_name": "阿森纳",
                    "away_team_name": "切尔西",
                    "home_team_en": "Arsenal",
                    "away_team_en": "Chelsea",
                }
            ],
            "total": 1,
        }

    with mock.patch.object(mod, "_get", side_effect=fake_get):
        res = _fn(mod.list_fixtures)(date="2026-11-28", limit=200)
    check(
        "命中 public/today-fixtures(limit=60)、未调计费 fixtures、返回 1 场且 full",
        len(calls) == 1
        and calls[0]["path"] == "public/today-fixtures"
        and calls[0]["limit"] == 60
        and res["coverage"]["status"] == "full"
        and len(res["data"]) == 1
        and res["data"][0]["fixture_id"] == "qxc:1001",
        f"calls={calls}, res={res}",
    )


def test_limit_under_60_stays_free_even_when_total_over_60() -> None:
    print("== 2. 当日 120 场但请求 limit=20 → 仅调免费 public/today-fixtures 且标 partial ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
        rows = [
            {"fixture_id": 3000 + i, "date": "2026-11-28T12:00:00+08:00", "status": "NS"}
            for i in range(20)
        ]
        return {"data": rows, "total": 120}

    with mock.patch.object(mod, "_get", side_effect=fake_get):
        res = _fn(mod.list_fixtures)(date="2026-11-28", limit=20)
    check(
        "只请求 1 次 public/today-fixtures(limit=20) 且 coverage=partial 写明 120 场",
        len(calls) == 1
        and calls[0]["path"] == "public/today-fixtures"
        and calls[0]["limit"] == 20
        and len(res["data"]) == 20
        and res["coverage"]["status"] == "partial"
        and "120" in res["coverage"]["reason"],
        f"calls={calls}, cov={res.get('coverage')}",
    )


def test_cursor_pagination_and_dedup_over_60() -> None:
    print("== 3. 当日 120 场且请求 limit=120 → 探测超 60 场后自动按 next_cursor 翻页拉全并去重 ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
        if path == "public/today-fixtures":
            rows = [{"fixture_id": 2000 + i, "date": "2026-11-28T10:00:00Z", "status": "NS"} for i in range(60)]
            return {"data": rows, "total": 120}
        cur = query.get("cursor")
        if cur is None:
            rows = [{"fixture_id": 2000 + i, "date": "2026-11-28T10:00:00Z", "status": "NS"} for i in range(50)]
            return {"data": rows, "total": 120, "next_cursor": "c2"}
        if cur == "c2":
            rows = [{"fixture_id": 2050 + i, "date": "2026-11-28T12:00:00Z", "status": "NS"} for i in range(50)]
            return {"data": rows, "pagination": {"next_cursor": "c3", "total": 120}}
        if cur == "c3":
            # 故意包含 1 条重复 ID 验证去重
            rows = [{"fixture_id": 2099}] + [{"fixture_id": 2100 + i, "date": "2026-11-28T14:00:00Z", "status": "NS"} for i in range(20)]
            return {"data": rows, "next_cursor": ""}
        return {"data": []}

    with mock.patch.object(mod, "_get", side_effect=fake_get):
        res = _fn(mod.list_fixtures)(date="2026-11-28", limit=120)
    fixture_calls = [c for c in calls if c["path"] == "fixtures"]
    check(
        "先探测 public/today-fixtures 再翻 3 页 fixtures（limit=[50,50,20]）、去重得 120 场",
        len(calls) == 4
        and calls[0]["path"] == "public/today-fixtures"
        and [c["limit"] for c in fixture_calls] == [50, 50, 20]
        and fixture_calls[1].get("cursor") == "c2"
        and fixture_calls[2].get("cursor") == "c3"
        and len(res["data"]) == 120,
        f"calls={calls}, len={len(res.get('data') or [])}",
    )


def test_http_400_mapped_to_rejected() -> None:
    print("== 4. HTTP 400 映射为 CLOUD_REJECTED 并透出开放平台中文原因 ==")
    mod = _load_mod()
    err_body = json.dumps({"success": False, "message": "limit 超出上限（1-60）"}, ensure_ascii=False).encode("utf-8")
    http_err = urllib.error.HTTPError(
        url="https://www.qiuxiaoce.com/wp-json/abv2-creator/v1/public/today-fixtures",
        code=400,
        msg="Bad Request",
        hdrs=None,
        fp=io.BytesIO(err_body),
    )

    with mock.patch.object(mod, "_credentials", return_value=("https://example.invalid/v1", "-".join(["dummy", "probe"]))), \
         mock.patch("urllib.request.urlopen", side_effect=http_err):
        res = _fn(mod.list_fixtures)(date="2026-11-28", limit=20)
    err = res.get("error") or {}
    check("返回 CLOUD_REJECTED 而非 CLOUD_UNREACHABLE 且含 HTTP 400 提示",
          err.get("type") == "CLOUD_REJECTED" and "HTTP 400" in res.get("ai_note", "") and "limit 超出上限" in res.get("ai_note", ""),
          str(res))


def test_free_standings_and_top_players() -> None:
    print("== 5. 免费积分榜 / 射手榜 / 助攻榜：前缀规范化、空态与参数校验 ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
        if path == "standings":
            if query.get("season") == "1999":
                return {"league": {"name_zh": "英超"}, "season": "1999", "data": [], "note": "该赛季暂无积分榜"}
            return {
                "league": {"league_id": 39, "name_zh": "英超", "name_en": "Premier League"},
                "season": "2026",
                "data": [
                    {"rank": 1, "team_id": 42, "team_name": "阿森纳", "points": 30,
                     "matches_played": 12, "wins": 9, "draws": 3, "losses": 0,
                     "goals_for": 26, "goals_against": 8, "goals_diff": 18}
                ],
            }
        if path == "leagues/39/topscorers":
            return {
                "league": {"name_zh": "英超"},
                "season": "2026",
                "metric": "goals",
                "data": [
                    {"rank": 1, "player_id": 1100, "player_name": "哈兰德",
                     "team_id": 50, "team_name": "曼城", "appearances": 12,
                     "minutes": 1020, "rating": 7.9, "goals": 14, "assists": 2, "penalties": 2}
                ],
            }
        if path == "leagues/39/topassists":
            return {
                "league": {"name_zh": "英超"},
                "season": "2026",
                "metric": "assists",
                "data": [],
                "note": "该赛季暂无助攻榜球员统计",
            }
        return {"data": []}

    with mock.patch.object(mod, "_get", side_effect=fake_get):
        st = _fn(mod.get_standings)("qxc:39")
        st_empty = _fn(mod.get_standings)("qxc:39", season="1999")
        st_bad = _fn(mod.get_standings)("39")
        sc = _fn(mod.get_league_topscorers)("qxc:39", limit=99)
        sa = _fn(mod.get_league_topassists)("qxc:39", limit=10)

    check("get_standings 正常返回带 qxc: 前缀的 league_id/team_id",
          st["coverage"]["status"] == "full"
          and st["data"]["league_id"] == "qxc:39"
          and st["data"]["standings"][0]["team_id"] == "qxc:42"
          and st["data"]["league_name"] == "英超",
          str(st))
    check("get_standings 空榜返回 coverage=empty + 真实原因",
          st_empty["coverage"]["status"] == "empty" and "暂无积分榜" in st_empty["coverage"]["reason"],
          str(st_empty))
    check("get_standings 裸整数返回 INVALID_ARGUMENT",
          (st_bad.get("error") or {}).get("type") == "INVALID_ARGUMENT",
          str(st_bad))
    check("get_league_topscorers 校验 limit 截断 50 且 player_id/team_id 带 qxc: 前缀",
          calls[2]["limit"] == 50
          and sc["coverage"]["status"] == "full"
          and sc["data"]["players"][0]["player_id"] == "qxc:1100"
          and sc["data"]["players"][0]["team_id"] == "qxc:50",
          f"calls={calls}, sc={sc}")
    check("get_league_topassists 空态返回 coverage=empty + 真实原因",
          sa["coverage"]["status"] == "empty" and "暂无助攻榜" in sa["coverage"]["reason"],
          str(sa))


def test_capabilities_declares_free_and_optional_tools() -> None:
    print("== 6. ds_capabilities 如实声明 3 个新工具与 free_tools ==")
    mod = _load_mod()
    with mock.patch.object(mod, "_credentials", return_value=("https://example.invalid/v1", "")):
        caps = _fn(mod.ds_capabilities)()
    data = caps.get("data") or {}
    tools = set(data.get("tools") or [])
    free_tools = set(data.get("free_tools") or [])
    check("tools 包含 get_standings / get_league_topscorers / get_league_topassists",
          {"get_standings", "get_league_topscorers", "get_league_topassists"} <= tools,
          str(sorted(tools)))
    check("unsupported_tools 为空", data.get("unsupported_tools") == [], str(data.get("unsupported_tools")))
    check("free_tools 覆盖 6 个 0 点数工具且不含 list_fixtures/get_match_pack",
          free_tools == {"ds_capabilities", "search_teams", "search_leagues",
                         "get_standings", "get_league_topscorers", "get_league_topassists"},
          str(sorted(free_tools)))


def test_league_and_team_filter_bypass_public_limit() -> None:
    print("== 7. 按 league_id 或 team_id 过滤时跳过 public/today-fixtures，直接走 /fixtures SQL 过滤 ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
        return {
            "data": [
                {
                    "fixture_id": 1575235,
                    "date": "2026-11-28T14:30:00+00:00",
                    "status": "NS",
                    "league_id": 78,
                    "league_name": "德甲",
                    "home_team_id": 175,
                    "away_team_id": 157,
                    "home_team_name": "汉堡",
                    "away_team_name": "拜仁",
                }
            ],
            "total": 1,
        }

    with mock.patch.object(mod, "_get", side_effect=fake_get):
        by_league = _fn(mod.list_fixtures)(date="2026-11-28", league_id="qxc:78", limit=50)
        by_team = _fn(mod.list_fixtures)(date="2026-11-28", team_id="qxc:175", limit=50)
        bad_team = _fn(mod.list_fixtures)(date="2026-11-28", team_id="175", limit=50)

    check(
        "传 league_id=qxc:78 跳过 public/today-fixtures 并请求 fixtures?league=78",
        len(calls) >= 1
        and calls[0]["path"] == "fixtures"
        and calls[0].get("league") == "78"
        and calls[0].get("team") is None
        and len(by_league["data"]) == 1
        and by_league["data"][0]["fixture_id"] == "qxc:1575235",
        f"calls={calls}, by_league={by_league}",
    )
    check(
        "传 team_id=qxc:175 跳过 public/today-fixtures 并请求 fixtures?team=175",
        len(calls) >= 2
        and calls[1]["path"] == "fixtures"
        and calls[1].get("team") == "175"
        and len(by_team["data"]) == 1
        and by_team["data"][0]["fixture_id"] == "qxc:1575235",
        f"calls={calls}, by_team={by_team}",
    )
    check(
        "team_id 传裸整数返回 INVALID_ARGUMENT",
        (bad_team.get("error") or {}).get("type") == "INVALID_ARGUMENT",
        str(bad_team),
    )


def test_over_200_fixtures_paging_up_to_500() -> None:
    print("== 8. 周末 365 场大日请求 limit=500 → 自动翻 8 页拉全（不再在 200 场截断） ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
        if path == "public/today-fixtures":
            rows = [{"fixture_id": 5000 + i, "date": "2026-11-29T00:00:00Z", "status": "NS"} for i in range(60)]
            return {"data": rows, "total": 365}
        cur = query.get("cursor")
        page = int(cur.split("_")[1]) if cur else 0
        start = page * 50
        end = min(start + int(query.get("limit") or 50), 365)
        rows = [
            {
                "fixture_id": 5000 + i,
                "date": "2026-11-29T14:00:00Z",
                "status": "NS",
                "lottery_code": "20261129010" if i == 320 else None,
            }
            for i in range(start, end)
        ]
        next_cur = f"p_{page + 1}" if end < 365 else ""
        return {"data": rows, "total": 365, "next_cursor": next_cur}

    with mock.patch.object(mod, "_get", side_effect=fake_get):
        res = _fn(mod.list_fixtures)(date="2026-11-29", limit=500)
    fixture_calls = [c for c in calls if c["path"] == "fixtures"]
    lot_hits = [r for r in (res.get("data") or []) if r.get("cn_lottery_code") == "20261129010"]
    check(
        "365 场日翻 8 页拉全、coverage=full 且保留第 320 场的竞彩编号 20261129010",
        len(fixture_calls) == 8
        and len(res.get("data") or []) == 365
        and (res.get("coverage") or {}).get("status") == "full"
        and len(lot_hits) == 1,
        f"pages={len(fixture_calls)}, total={len(res.get('data') or [])}, cov={res.get('coverage')}",
    )


def main() -> int:
    test_single_day_free_public_endpoint()
    test_limit_under_60_stays_free_even_when_total_over_60()
    test_cursor_pagination_and_dedup_over_60()
    test_http_400_mapped_to_rejected()
    test_free_standings_and_top_players()
    test_capabilities_declares_free_and_optional_tools()
    test_league_and_team_filter_bypass_public_limit()
    test_over_200_fixtures_paging_up_to_500()
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
