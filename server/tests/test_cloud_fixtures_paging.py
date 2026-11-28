"""内置云端数据源（builtin-qxc-cloud）赛程 limit<=50 自动翻页与 HTTP 400 错误映射隔离回归测试。"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import urllib.error
from pathlib import Path
from unittest import mock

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
    return mod


def _fn(tool):
    """兼容 FastMCP FunctionTool 对象或普通函数。"""
    return getattr(tool, "fn", tool)


def test_single_page_under_50() -> None:
    print("== 1. 单日 <=50 场仅请求 1 次（不多扣点）与 limit<=50 ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
        return {
            "data": [
                {"fixture_id": 1001, "date": "2026-11-28T12:00:00Z", "status": "NS",
                 "league_id": 39, "league_name": "英超", "home_team_id": 1, "away_team_id": 2}
            ],
            "total": 1,
        }

    with mock.patch.object(mod, "_get", side_effect=fake_get):
        res = _fn(mod.list_fixtures)(date="2026-11-28", limit=200)
    check("返回 1 场、coverage=full、且只发 1 次请求(limit=50)",
          len(calls) == 1 and calls[0]["limit"] == 50 and res["coverage"]["status"] == "full" and len(res["data"]) == 1,
          f"calls={calls}, res={res}")


def test_cursor_pagination_and_dedup() -> None:
    print("== 2. 超过 50 场自动按 next_cursor 翻页拉全并去重 ==")
    mod = _load_mod()
    calls: list[dict] = []

    def fake_get(path: str, **query):
        calls.append({"path": path, **query})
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
    check("自动翻 3 页、每页 limit<=50、合并去重得 120 场",
          len(calls) == 3
          and [c["limit"] for c in calls] == [50, 50, 20]
          and calls[1].get("cursor") == "c2"
          and calls[2].get("cursor") == "c3"
          and len(res["data"]) == 120,
          f"calls={calls}, len={len(res.get('data') or [])}")


def test_http_400_mapped_to_rejected() -> None:
    print("== 3. HTTP 400 映射为 CLOUD_REJECTED 并透出开放平台中文原因 ==")
    mod = _load_mod()
    err_body = json.dumps({"success": False, "message": "limit 超出上限（1-50）"}, ensure_ascii=False).encode("utf-8")
    http_err = urllib.error.HTTPError(
        url="https://www.qiuxiaoce.com/wp-json/abv2-creator/v1/fixtures",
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


def main() -> int:
    test_single_page_under_50()
    test_cursor_pagination_and_dedup()
    test_http_400_mapped_to_rejected()
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
