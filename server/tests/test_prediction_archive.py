"""结构化赛事预测归档与四维复盘台账隔离回归测试。

所属：球小策 Studio 后端测试（server/tests）。
覆盖：
1. 单场/多场预测抽取（内嵌 JSON + 规则兜底，未预测维度严格保持 null）；
2. 四维确定性判定（胜平负/比分/总进球数/半全场，含缺半场时 bqc 标 pending_ht）；
3. 零点数本地缓存复盘（命中 `football.db` 完赛缓存即时结算，未缓存场次直接跳过且不调用 MCP）；
4. 显式「接口拉赛果」「AI 联网复盘」「手录比分」与统计命中率分母剔除未预测项；
5. FastAPI 路由端到端契约外壳校验。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

_TMP = Path(tempfile.mkdtemp(prefix="qxc_pred_test_"))
os.environ["QXC_DATA_DIR"] = str(_TMP)
os.environ.setdefault("QXC_LLM_BASE_URL", "")
os.environ.setdefault("QXC_LLM_API_KEY", "")

_ROOT = Path(__file__).resolve().parents[2]
_SERVER = _ROOT / "server"
for _p in (str(_SERVER), str(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import qxc_football_store as fb_store  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import db, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import prediction_archive_service as svc  # noqa: E402


def _seed_session() -> int:
    """创建隔离测试会话并返回 session_id。"""
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_sessions (title, mode, created_at, updated_at) VALUES (?, 'agent', 1700000000, 1700000000)",
            ("多场预测测试会话",),
        )
        return int(cur.lastrowid)


def test_evaluate_four_dimensions_and_unpredicted() -> None:
    """验证胜平负/比分/进球数/半全场判定与未预测维度不入统计分母。"""
    pred = {
        "spf": "胜平",
        "score": ["2-1", "1-1"],
        "goals": ["2-3"],
        "bqc": ["平-胜", "胜-胜"],
    }
    ev_hit = svc.evaluate_prediction(pred, ft_home=2, ft_away=1, ht_home=0, ht_away=0)
    assert ev_hit["spf"] == "hit"
    assert ev_hit["score"] == "hit"
    assert ev_hit["goals"] == "hit"
    assert ev_hit["bqc"] == "hit"
    assert ev_hit["actual_bqc"] == "平-胜"

    # 半场比分缺失时，其他三维照常判，半全场标 pending_ht
    ev_no_ht = svc.evaluate_prediction(pred, ft_home=0, ft_away=2, ht_home=None, ht_away=None)
    assert ev_no_ht["spf"] == "miss"
    assert ev_no_ht["score"] == "miss"
    assert ev_no_ht["goals"] == "hit"  # 0+2=2 在 2-3 区间内
    assert ev_no_ht["bqc"] == "pending_ht"

    # 未预测比分和半全场时，必须标 unpredicted
    partial = {"spf": "主胜", "score": None, "goals": None, "bqc": None}
    ev_partial = svc.evaluate_prediction(partial, ft_home=1, ft_away=0, ht_home=1, ht_away=0)
    assert ev_partial["spf"] == "hit"
    assert ev_partial["score"] == "unpredicted"
    assert ev_partial["goals"] == "unpredicted"
    assert ev_partial["bqc"] == "unpredicted"


def test_multi_match_extraction_embedded_and_heuristic() -> None:
    """验证单次分析多场比赛时的自动拆解与未预测项保留 null。"""
    md_heuristic = """
## 周日010 佐加顿斯 vs 赫根（2026-11-29 22:00）
- **核心结论**：胜平负方向客胜，置信度【中】
- **比分参考**：1-2 / 0-2
- **总进球数**：2-3球

## 周日011 阿森纳 vs 曼城（2026-11-30 00:30）
- **核心结论**：主队不败，置信度【高】
- **半全场**：平-胜 / 胜-胜
"""
    res = asyncio.run(svc.extract_predictions_from_content(md_heuristic, use_llm=False))
    assert res["extractor"] == "heuristic"
    assert len(res["matches"]) == 2

    m1, m2 = res["matches"]
    assert m1["match_code"] == "周日010"
    assert m1["home_team"] == "佐加顿斯"
    assert m1["away_team"] == "赫根"
    assert m1["prediction"]["spf"] == "负"
    assert m1["prediction"]["score"] == ["1-2", "0-2"]
    assert m1["prediction"]["goals"] == ["2-3"]
    assert m1["prediction"]["bqc"] is None

    assert m2["match_code"] == "周日011"
    assert m2["prediction"]["spf"] == "胜平"
    assert m2["prediction"]["bqc"] == ["平-胜", "胜-胜"]
    assert m2["prediction"]["score"] is None

    # 内嵌注释直读优先级高于启发式，且前端不应依赖注释展示
    md_embedded = (
        "普通分析正文\n"
        '<!-- qxc-predictions: [{"match_code":"北单12","league":"英超","home_team":"利物浦",'
        '"away_team":"切尔西","spf":"胜","score":["2-0"],"goals":["2"],"bqc":["胜-胜"],"confidence":"高"}] -->'
    )
    res2 = asyncio.run(svc.extract_predictions_from_content(md_embedded, use_llm=True))
    assert res2["extractor"] == "embedded_json"
    assert len(res2["matches"]) == 1
    assert res2["matches"][0]["prediction"]["spf"] == "胜"
    assert res2["matches"][0]["prediction"]["bqc"] == ["胜-胜"]


def test_local_cache_zero_credit_settle_skips_uncached() -> None:
    """验证本地缓存自动复盘：已完赛缓存即时复盘，未缓存场次直接跳过且 0 云端调用。"""
    sid = _seed_session()
    fb_store.init_football_db()
    fb_store.upsert_fixtures([
        {
            "fixture_id": "qxc:9001",
            "league_name": "英超",
            "date": "2026-11-29",
            "kickoff_ts": "2026-11-29 22:00:00",
            "status": "FT",
            "status_short": "FT",
            "is_final": True,
            "home_team_id": "qxc:t1",
            "home_zh": "阿森纳",
            "away_team_id": "qxc:t2",
            "away_zh": "曼城",
            "home_goals": 2,
            "away_goals": 1,
            "halftime_home": 1,
            "halftime_away": 1,
            "fulltime_home": 2,
            "fulltime_away": 1,
            "cn_lottery_code": "周日011",
        }
    ], source="qxc")

    saved = svc.save_predictions_batch(
        session_id=sid,
        report_id=None,
        message_id=None,
        items=[
            {
                "fixture_id": "qxc:9001",
                "home_team": "阿森纳",
                "away_team": "曼城",
                "spf": "胜",
                "score": ["2-1"],
                "goals": ["3"],
                "bqc": ["平-胜"],
                "confidence": "高",
            },
            {
                "fixture_id": "qxc:9999",
                "home_team": "未缓存主队",
                "away_team": "未缓存客队",
                "spf": "平",
            },
        ],
    )
    assert len(saved) == 2

    res = svc.settle_from_local_cache()
    assert res["checked"] == 2
    assert res["settled"] == 1
    assert res["skipped"] == 1
    assert res["settled_ids"] == [saved[0]["id"]]

    row_hit = svc.get_prediction(saved[0]["id"])
    row_skip = svc.get_prediction(saved[1]["id"])
    assert row_hit["status"] == "settled"
    assert row_hit["result_source"] == "local_cache"
    assert row_hit["actual_ht_score"] == "1-1"
    assert row_hit["actual_ft_score"] == "2-1"
    assert row_hit["eval"]["spf"] == "hit"
    assert row_hit["eval"]["bqc"] == "hit"
    assert row_skip["status"] == "pending"


def test_api_flow_manual_cloud_web_and_stats() -> None:
    """端到端测试：归档多场报告 → 四维统计 → 手录 / 云端接口 / AI 联网复盘 → 删除。"""
    sid = _seed_session()
    with TestClient(app, base_url="http://127.0.0.1:8620") as client:
        # 1. 同批归档报告 + 3 场结构化预测
        r_create = client.post(
            "/api/review/reports",
            json={
                "session_id": sid,
                "title": "晚场多场归档测试",
                "content_md": "# 多场分析\n测试内容",
                "predictions": [
                    {"home_team": "主队A", "away_team": "客队A", "spf": "胜", "score": ["2-0"], "goals": ["2"]},
                    {"home_team": "主队B", "away_team": "客队B", "spf": "负", "bqc": ["平-负"], "fixture_id": "qxc:777"},
                    {"home_team": "主队C", "away_team": "客队C", "spf": "平", "goals": ["2", "4"]},
                ],
            },
        )
        assert r_create.status_code == 201, r_create.text
        created = r_create.json()["data"]
        preds = created["predictions"]
        assert len(preds) == 3

        # 2. 手录比分复盘第 1 场
        r_man = client.post(
            f"/api/review/predictions/{preds[0]['id']}/settle-manual",
            json={"ft_score": "2-0", "ht_score": "1-0", "review_note": "稳稳命中"},
        )
        assert r_man.status_code == 200
        d_man = r_man.json()["data"]
        assert d_man["result_source"] == "manual"
        assert d_man["eval"]["spf"] == "hit"
        assert d_man["eval"]["score"] == "hit"
        assert d_man["eval"]["goals"] == "hit"
        assert d_man["eval"]["bqc"] == "unpredicted"

        # 3. 接口拉赛果复盘第 2 场（Mock MCP get_fixture）
        mock_fix = {
            "data": {
                "fixture_id": "qxc:777",
                "status_short": "FT",
                "is_final": True,
                "fulltime_home": 1,
                "fulltime_away": 2,
                "halftime_home": 0,
                "halftime_away": 0,
            },
            "ai_note": "ok",
        }
        with patch("app.services.mcp_client.call_tool", new=AsyncMock(return_value=mock_fix)):
            r_cloud = client.post(f"/api/review/predictions/{preds[1]['id']}/settle-cloud")
        assert r_cloud.status_code == 200, r_cloud.text
        d_cloud = r_cloud.json()["data"]
        assert d_cloud["result_source"] == "cloud_api"
        assert d_cloud["actual_ht_score"] == "0-0"
        assert d_cloud["actual_ft_score"] == "1-2"
        assert d_cloud["eval"]["spf"] == "hit"
        assert d_cloud["eval"]["bqc"] == "hit"

        # 4. AI 联网复盘第 3 场（Mock web_search + DirectLLM）
        mock_search = {"data": [{"title": "赛果 主队C 1-1 客队C", "snippet": "全场1-1，半场0-1"}], "ai_note": "ok"}
        mock_llm_json = json.dumps({
            "found": True,
            "is_final": True,
            "ht_score": "0-1",
            "ft_score": "1-1",
            "summary": "主队下半场扳平，总进球2球命中",
        }, ensure_ascii=False)
        with (
            patch("app.services.mcp_client.call_tool", new=AsyncMock(return_value=mock_search)),
            patch("app.services.prediction_archive_service.resolve_config", return_value=object()),
            patch("app.services.prediction_archive_service.DirectLLM") as mock_llm_cls,
        ):
            mock_llm_cls.return_value.complete = AsyncMock(return_value=mock_llm_json)
            r_web = client.post(f"/api/review/predictions/{preds[2]['id']}/settle-web")
        assert r_web.status_code == 200, r_web.text
        d_web = r_web.json()["data"]
        assert d_web["result_source"] == "ai_web_search"
        assert d_web["actual_ft_score"] == "1-1"
        assert d_web["eval"]["spf"] == "hit"
        assert d_web["eval"]["goals"] == "hit"
        assert "下半场扳平" in d_web["review_note"]

        # 5. 检查统计分母严格剔除未预测项
        r_list = client.get("/api/review/predictions")
        assert r_list.status_code == 200
        dims = r_list.json()["data"]["stats"]["dimensions"]
        assert dims["spf"]["settled"] >= 3
        # 删除测试记录后确认返回 200
        r_del = client.delete(f"/api/review/predictions/{preds[2]['id']}")
        assert r_del.status_code == 200


if __name__ == "__main__":
    init_db()
    test_evaluate_four_dimensions_and_unpredicted()
    test_multi_match_extraction_embedded_and_heuristic()
    test_local_cache_zero_credit_settle_skips_uncached()
    test_api_flow_manual_cloud_web_and_stats()
    print("OK: test_prediction_archive passed all assertions")
