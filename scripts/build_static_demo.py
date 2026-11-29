#!/usr/bin/env python3
"""构建球小策 Studio 纯静态交互演示站（cloud/site/demo/）。

设计原则：
1. 零后端、零外部 CDN：输出纯静态 HTML + CSS + 原生 JS（`index.html`、`styles.css`、`data.js`、`app.js`），
   使用 `data.js` 承载 JSON 数据，既可通过 Nginx `/demo/` 访问，也可直接离线双击 `index.html` 打开；
2. 100% 虚构数据：直接从 `engine-assets/data-pack/football_demo.db` 提取 2 个虚构联赛、16 支虚构球队、
   64 场比赛、交锋、伤停、阵容、市场参考值与 `custom_fields`，不连外部 API、不含任何真实赛事；
3. 全功能静态交互：覆盖 v2.1 5 大工作区（推演台 / 数据与情报 / 复盘与账本 / 工坊与插件 / 设置与备份）
   以及 3 场景智能清洗向导（中文宽表合并列、多 Sheet 逗号小数与百分号、历史配方 0 Token 复用与隔离行下载）；
4. 晨光绿茵浅色基线：与正式客户端及官网着陆页保持一致，严禁涉彩禁用俗称与未注册商标标识。

用法：
    server/.venv/bin/python scripts/build_static_demo.py
    server/.venv/bin/python scripts/build_static_demo.py --out /tmp/demo-out
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO_ROOT / "engine-assets" / "data-pack" / "football_demo.db"
DEFAULT_OUT = REPO_ROOT / "cloud" / "site" / "demo"


def _parse_json(raw: Any, fallback: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return json.loads(raw)
        except ValueError:
            return fallback
    return fallback


def load_fictional_payload(db_path: Path) -> dict[str, Any]:
    """从虚构演示库提取静态演示所需的完整结构化数据。"""
    if not db_path.is_file():
        raise FileNotFoundError(f"演示数据包不存在：{db_path}，请先运行 python scripts/build_demo_pack.py")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        leagues = [
            {
                "league_id": f"demo:{r['league_id']}",
                "raw_id": r["league_id"],
                "name": r["name"],
                "name_zh": r["zh"] or r["name"],
                "country": r["country"],
                "custom_fields": _parse_json(r["custom_fields"], {}),
            }
            for r in conn.execute(
                """SELECT l.league_id, l.name, l.country, l.custom_fields,
                          (SELECT alias FROM league_aliases a
                           WHERE a.league_id = l.league_id AND a.language_code = 'zh'
                           ORDER BY a.is_primary DESC, a.id ASC LIMIT 1) AS zh
                   FROM leagues l ORDER BY l.league_id"""
            ).fetchall()
        ]

        teams = [
            {
                "team_id": f"demo:{r['team_id']}",
                "raw_id": r["team_id"],
                "name": r["name"],
                "name_zh": r["zh"] or r["name"],
                "code": r["code"],
                "country": r["country"],
                "venue_name": r["venue_name"],
                "venue_city": r["venue_city"],
                "xg": r["xg"],
                "xga": r["xga"],
                "custom_fields": _parse_json(r["custom_fields"], {}),
            }
            for r in conn.execute(
                """SELECT t.team_id, t.name, t.code, t.country, t.venue_name, t.venue_city,
                          t.xg, t.xga, t.custom_fields,
                          (SELECT alias FROM team_aliases a
                           WHERE a.team_id = t.team_id AND a.language_code = 'zh'
                           ORDER BY a.is_primary DESC, a.id ASC LIMIT 1) AS zh
                   FROM teams t ORDER BY t.team_id"""
            ).fetchall()
        ]
        team_map = {t["raw_id"]: t for t in teams}
        league_map = {lg["raw_id"]: lg for lg in leagues}

        fixtures = []
        for r in conn.execute(
            "SELECT * FROM fixtures ORDER BY timestamp DESC, fixture_id DESC"
        ).fetchall():
            fid = r["fixture_id"]
            odds_rows = conn.execute(
                """SELECT bookmaker_name, market, selection, odd_value
                   FROM fixture_odds
                   WHERE fixture_id = ? AND market IN ('1x2', 'OU')
                   ORDER BY market, bookmaker_name, selection""",
                (fid,),
            ).fetchall()
            h_inj = conn.execute(
                """SELECT player_name, injury_type, expected_return, is_doubtful
                   FROM team_injuries WHERE ext_team_id = ? ORDER BY player_name""",
                (90000 + r["home_team_id"],),
            ).fetchall()
            a_inj = conn.execute(
                """SELECT player_name, injury_type, expected_return, is_doubtful
                   FROM team_injuries WHERE ext_team_id = ? ORDER BY player_name""",
                (90000 + r["away_team_id"],),
            ).fetchall()

            ht = team_map.get(r["home_team_id"], {})
            at = team_map.get(r["away_team_id"], {})
            lg = league_map.get(r["league_id"], {})
            fixtures.append({
                "fixture_id": f"demo:{fid}",
                "league_id": f"demo:{r['league_id']}",
                "league_name": lg.get("name_zh", ""),
                "round": r["round"],
                "date": str(r["date"] or "")[:10],
                "kickoff": str(r["date"] or "").replace("T", " ")[:16],
                "status_short": r["status_short"],
                "venue_name": r["venue_name"],
                "referee": r["referee"],
                "cn_lottery_code": r["cn_lottery_code"],
                "home_team_id": f"demo:{r['home_team_id']}",
                "home_name": ht.get("name_zh", ""),
                "away_team_id": f"demo:{r['away_team_id']}",
                "away_name": at.get("name_zh", ""),
                "home_goals": r["home_goals"],
                "away_goals": r["away_goals"],
                "halftime": (f"{r['halftime_home']}-{r['halftime_away']}"
                             if r["halftime_home"] is not None else None),
                "weather": _parse_json(r["weather_json"], None),
                "custom_fields": _parse_json(r["custom_fields"], {}),
                "odds_1x2": [dict(x) for x in odds_rows if x["market"] == "1x2"][:6],
                "home_injuries": [dict(x) for x in h_inj],
                "away_injuries": [dict(x) for x in a_inj],
            })

        standings = [
            dict(r)
            for r in conn.execute(
                "SELECT league_id, rank, team_id, team_name, points, matches_played, wins, draws, losses, goals_for, goals_against, goals_diff FROM open_standings ORDER BY league_id, rank"
            ).fetchall()
        ]
    finally:
        conn.close()

    # 3 场景智能清洗演示数据（100% 虚构）
    cleaning_scenarios = [
        {
            "id": "scn-zh-wide",
            "title": "场景一：中文宽表与合并列（0 编程拆分 + 隔离坏行）",
            "badge": "LLM 推断白名单算子",
            "filename": "苍穹超第9轮自建笔记.csv",
            "format": "CSV (UTF-8-SIG)",
            "sheets": ["主表"],
            "active_sheet": "主表",
            "recipe": {
                "target_mode": "wide",
                "target_table": "fixtures",
                "inference_mode": "llm",
                "actions": [
                    {"col": "赛事", "op": "map_alias", "target": "fixtures.league_name"},
                    {"col": "开球时间", "op": "normalize_datetime", "target": "fixtures.kickoff_ts"},
                    {"col": "对阵双方", "op": "split_matchup", "separators": ["vs", "VS", "-"]},
                    {"col": "赛果", "op": "split_score", "targets": ["home_goals", "away_goals", "status"]},
                    {"col": "主队战意分", "op": "declare_custom_field", "key": "motivation_home",
                     "label": "主队战意分", "field_type": "number", "unit": "分",
                     "ai_note": "自评主队战意强弱（0-100），供推演与复盘分组引用"},
                ],
            },
            "rows": [
                {
                    "row_no": 1,
                    "raw": {"赛事": "苍穹超", "开球时间": "2026年05月23日 19:30", "对阵双方": "蔚蓝猎鹰 vs 赤焰雄鹿", "赛果": "2-1", "主队战意分": "88"},
                    "cleaned": {"league": "苍穹超级联赛", "date": "2026-05-23", "home_team": "蔚蓝猎鹰", "away_team": "赤焰雄鹿", "score": "2-1", "status": "FT"},
                    "custom_fields": {"motivation_home": 88},
                    "errors": [],
                },
                {
                    "row_no": 2,
                    "raw": {"赛事": "苍穹超", "开球时间": "05月23日 21:30", "对阵双方": "钴蓝城 - 翡翠流浪者", "赛果": "未开赛", "主队战意分": "92"},
                    "cleaned": {"league": "苍穹超级联赛", "date": "2026-05-23", "home_team": "钴蓝城", "away_team": "翡翠流浪者", "score": "暂无", "status": "NS"},
                    "custom_fields": {"motivation_home": 92},
                    "errors": [],
                },
                {
                    "row_no": 3,
                    "raw": {"赛事": "苍穹超", "开球时间": "2026/05/24 19:00", "对阵双方": "金辉鹰 VS 琥珀联", "赛果": "1:1", "主队战意分": "76"},
                    "cleaned": {"league": "苍穹超级联赛", "date": "2026-05-24", "home_team": "金辉鹰", "away_team": "琥珀联", "score": "1-1", "status": "FT"},
                    "custom_fields": {"motivation_home": 76},
                    "errors": [],
                },
                {
                    "row_no": 4,
                    "raw": {"赛事": "苍穹超", "开球时间": "待定时间", "对阵双方": "银翼狼", "赛果": "未开赛", "主队战意分": "65"},
                    "cleaned": None,
                    "custom_fields": {},
                    "errors": ["开球时间「待定时间」无法解析为有效日期", "对阵双方「银翼狼」缺少分隔符与客队名"],
                },
                {
                    "row_no": 5,
                    "raw": {"赛事": "北境冠", "开球时间": "2026-05-24 20:00", "对阵双方": "极地灰熊 vs 峡湾动力", "赛果": "3-0", "主队战意分": "95"},
                    "cleaned": {"league": "北境冠军联赛", "date": "2026-05-24", "home_team": "极地灰熊", "away_team": "峡湾动力", "score": "3-0", "status": "FT"},
                    "custom_fields": {"motivation_home": 95},
                    "errors": [],
                },
            ],
        },
        {
            "id": "scn-xlsx-comma",
            "title": "场景二：多 Sheet Excel 与逗号小数 / 百分号归一",
            "badge": "启发式规则自动降级（0 Token）",
            "filename": "北境联赛技术指标导出.xlsx",
            "format": "XLSX (多工作表)",
            "sheets": ["说明", "第8轮宽表", "历史备份"],
            "active_sheet": "第8轮宽表",
            "recipe": {
                "target_mode": "wide",
                "target_table": "fixtures",
                "inference_mode": "heuristic",
                "actions": [
                    {"col": "league_title", "op": "map_alias", "target": "fixtures.league_name"},
                    {"col": "kickoff_at", "op": "normalize_datetime", "target": "fixtures.kickoff_ts"},
                    {"col": "home", "op": "map_alias", "target": "fixtures.home_team"},
                    {"col": "away", "op": "map_alias", "target": "fixtures.away_team"},
                    {"col": "state", "op": "normalize_enum", "target": "fixtures.status"},
                    {"col": "home_xg_local", "op": "parse_float", "target": "custom_fields.home_xg_local"},
                    {"col": "press_rate", "op": "parse_percent", "target": "custom_fields.press_rate"},
                    {"col": "press_rate", "op": "declare_custom_field", "key": "press_rate",
                     "label": "前场压迫成功率", "field_type": "percent", "unit": "%",
                     "ai_note": "本地采集的团队前场压迫成功率"},
                ],
            },
            "rows": [
                {
                    "row_no": 1,
                    "raw": {"league_title": "北境冠军联赛", "kickoff_at": "2026/05/16 19:30", "home": "极地灰熊", "away": "峡湾动力", "state": "已完赛", "home_xg_local": "1,85", "press_rate": "61.5%"},
                    "cleaned": {"league": "北境冠军联赛", "date": "2026-05-16", "home_team": "极地灰熊", "away_team": "峡湾动力", "score": "暂无", "status": "FT"},
                    "custom_fields": {"home_xg_local": 1.85, "press_rate": 61.5},
                    "errors": [],
                },
                {
                    "row_no": 2,
                    "raw": {"league_title": "北境冠军联赛", "kickoff_at": "2026/05/16 20:00", "home": "风暴水手", "away": "极光体育", "state": "完场", "home_xg_local": "1,42", "press_rate": "54.0%"},
                    "cleaned": {"league": "北境冠军联赛", "date": "2026-05-16", "home_team": "风暴水手", "away_team": "极光体育", "score": "暂无", "status": "FT"},
                    "custom_fields": {"home_xg_local": 1.42, "press_rate": 54.0},
                    "errors": [],
                },
                {
                    "row_no": 3,
                    "raw": {"league_title": "北境冠军联赛", "kickoff_at": "2026/05/16 20:30", "home": "铁甲联队", "away": "雪松游骑兵", "state": "未开始", "home_xg_local": "1,18", "press_rate": "47.2%"},
                    "cleaned": {"league": "北境冠军联赛", "date": "2026-05-16", "home_team": "铁甲联队", "away_team": "雪松游骑兵", "score": "暂无", "status": "NS"},
                    "custom_fields": {"home_xg_local": 1.18, "press_rate": 47.2},
                    "errors": [],
                },
                {
                    "row_no": 4,
                    "raw": {"league_title": "北境冠军联赛", "kickoff_at": "2026/13/45 20:00", "home": "彗星漫步者", "away": "", "state": "取消", "home_xg_local": "0,95", "press_rate": "41%"},
                    "cleaned": None,
                    "custom_fields": {},
                    "errors": ["日期「2026/13/45 20:00」超出合法月日范围", "客队名称为空（away 不能为空）"],
                },
                {
                    "row_no": 5,
                    "raw": {"league_title": "北境冠军联赛", "kickoff_at": "2026/05/17 18:00", "home": "花岗岩勇士", "away": "极地灰熊", "state": "未开赛", "home_xg_local": "1,06", "press_rate": "49.8%"},
                    "cleaned": {"league": "北境冠军联赛", "date": "2026-05-17", "home_team": "花岗岩勇士", "away_team": "极地灰熊", "score": "暂无", "status": "NS"},
                    "custom_fields": {"home_xg_local": 1.06, "press_rate": 49.8},
                    "errors": [],
                },
            ],
        },
        {
            "id": "scn-recipe-reuse",
            "title": "场景三：历史配方 0 Token 秒级复用 + 自定义口径字典沉淀",
            "badge": "命中 wb_import_recipes 表头签名",
            "filename": "每周战意与轮换跟踪表_2026W20.csv",
            "format": "CSV (UTF-8)",
            "sheets": ["默认"],
            "active_sheet": "默认",
            "recipe": {
                "target_mode": "wide",
                "target_table": "fixtures",
                "inference_mode": "recipe_reuse",
                "matched_recipe_name": "周度战意与轮换模板 v2",
                "actions": [
                    {"col": "league_name", "op": "map_alias", "target": "fixtures.league_name"},
                    {"col": "date", "op": "normalize_datetime", "target": "fixtures.date"},
                    {"col": "home_team", "op": "map_alias", "target": "fixtures.home_team"},
                    {"col": "away_team", "op": "map_alias", "target": "fixtures.away_team"},
                    {"col": "rotation_risk", "op": "declare_custom_field", "key": "rotation_risk",
                     "label": "轮换风险等级", "field_type": "tag", "unit": "",
                     "ai_note": "赛前周中多线体能轮换风险标记（高/中/低）"},
                    {"col": "weather_tier", "op": "declare_custom_field", "key": "weather_tier",
                     "label": "场地天气等级", "field_type": "tag", "unit": "",
                     "ai_note": "用于赛后复盘统计不同天气条件下的节奏差异"},
                ],
            },
            "rows": [
                {
                    "row_no": 1,
                    "raw": {"league_name": "苍穹超级联赛", "date": "2026-05-16", "home_team": "蔚蓝猎鹰", "away_team": "金辉鹰", "rotation_risk": "低", "weather_tier": "晴朗微风"},
                    "cleaned": {"league": "苍穹超级联赛", "date": "2026-05-16", "home_team": "蔚蓝猎鹰", "away_team": "金辉鹰", "score": "暂无", "status": "NS"},
                    "custom_fields": {"rotation_risk": "低", "weather_tier": "晴朗微风"},
                    "errors": [],
                },
                {
                    "row_no": 2,
                    "raw": {"league_name": "苍穹超级联赛", "date": "2026-05-16", "home_team": "钴蓝城", "away_team": "赤焰雄鹿", "rotation_risk": "高", "weather_tier": "阵雨湿滑"},
                    "cleaned": {"league": "苍穹超级联赛", "date": "2026-05-16", "home_team": "钴蓝城", "away_team": "赤焰雄鹿", "score": "暂无", "status": "NS"},
                    "custom_fields": {"rotation_risk": "高", "weather_tier": "阵雨湿滑"},
                    "errors": [],
                },
                {
                    "row_no": 3,
                    "raw": {"league_name": "北境冠军联赛", "date": "2026-05-16", "home_team": "极地灰熊", "away_team": "峡湾动力", "rotation_risk": "中", "weather_tier": "阴天顺风"},
                    "cleaned": {"league": "北境冠军联赛", "date": "2026-05-16", "home_team": "极地灰熊", "away_team": "峡湾动力", "score": "暂无", "status": "NS"},
                    "custom_fields": {"rotation_risk": "中", "weather_tier": "阴天顺风"},
                    "errors": [],
                },
                {
                    "row_no": 4,
                    "raw": {"league_name": "北境冠军联赛", "date": "2026-05-16", "home_team": "极光体育", "away_team": "风暴水手", "rotation_risk": "低", "weather_tier": "晴朗微风"},
                    "cleaned": {"league": "北境冠军联赛", "date": "2026-05-16", "home_team": "极光体育", "away_team": "风暴水手", "score": "暂无", "status": "NS"},
                    "custom_fields": {"rotation_risk": "低", "weather_tier": "晴朗微风"},
                    "errors": [],
                },
                {
                    "row_no": 5,
                    "raw": {"league_name": "苍穹超级联赛", "date": "2026-05-16", "home_team": "翡翠流浪者", "away_team": "银翼狼", "rotation_risk": "中", "weather_tier": "晴朗微风"},
                    "cleaned": {"league": "苍穹超级联赛", "date": "2026-05-16", "home_team": "翡翠流浪者", "away_team": "银翼狼", "score": "暂无", "status": "NS"},
                    "custom_fields": {"rotation_risk": "中", "weather_tier": "晴朗微风"},
                    "errors": [],
                },
            ],
        },
    ]

    materials = [
        {
            "id": 1,
            "name": "苍穹超第8轮赛前伤停与轮换备忘.md",
            "kind": "markdown",
            "size": 1420,
            "status": "ready",
            "excerpt": "蔚蓝猎鹰主力中场累计黄牌停赛，边路快马复出合练；赤焰雄鹿周中无杯赛消耗，体能储备占优。",
        },
        {
            "id": 2,
            "name": "北境冠湿滑场地节奏观察笔记.txt",
            "kind": "text",
            "size": 980,
            "status": "ready",
            "excerpt": "北境冠第6-7轮出现阵雨场次时，长传冲吊与定位球占比明显抬升，半场节奏偏谨慎。",
        },
        {
            "id": 3,
            "name": "自建战意与场地扩展口径说明.json",
            "kind": "json",
            "size": 640,
            "status": "ready",
            "excerpt": '{"rivalry_index": "60-95 德比对抗强度", "turf_type": "草皮类型", "motivation_home": "主队战意自评分"}',
        },
    ]

    custom_field_defs = [
        {"key": "rivalry_index", "target_table": "fixtures", "label": "对抗强度指数",
         "field_type": "number", "unit": "分", "ai_note": "两队德比或排名接近程度（60-95）"},
        {"key": "turf_type", "target_table": "fixtures", "label": "球场草皮类型",
         "field_type": "tag", "unit": "", "ai_note": "混合草皮 / 天然草皮，影响传控落地节奏"},
        {"key": "importance_tag", "target_table": "fixtures", "label": "轮次重要度标签",
         "field_type": "tag", "unit": "", "ai_note": "焦点战 / 常规轮次"},
        {"key": "tactical_style", "target_table": "teams", "label": "主帅战术风格",
         "field_type": "tag", "unit": "", "ai_note": "高位压迫 / 快速反击 / 低位防反等"},
    ]

    judgments = [
        {"id": 101, "fixture_id": "demo:10025", "match_label": "蔚蓝猎鹰 vs 钴蓝城", "league": "苍穹超级联赛",
         "direction": "home_win", "direction_label": "主胜倾向", "confidence": "高", "method": "report:prematch",
         "outcome": "hit", "score": "2-1", "note": "主队高位压迫与交锋体能均占优，研判主胜倾向（仅供参考）。"},
        {"id": 102, "fixture_id": "demo:10026", "match_label": "赤焰雄鹿 vs 金辉鹰", "league": "苍穹超级联赛",
         "direction": "over", "direction_label": "总进球 > 2.5", "confidence": "中", "method": "report:intel",
         "outcome": "hit", "score": "2-1", "note": "双方防线均有伤停且节奏偏快，总分参考线倾向大 2.5。"},
        {"id": 103, "fixture_id": "demo:10027", "match_label": "翡翠流浪者 vs 琥珀联", "league": "苍穹超级联赛",
         "direction": "draw", "direction_label": "平局倾向", "confidence": "低", "method": "agent:deep",
         "outcome": "miss", "score": "2-1", "note": "中场缠斗样本接近，但主队末段定位球破门。"},
        {"id": 104, "fixture_id": "demo:10058", "match_label": "极地灰熊 vs 极光体育", "league": "北境冠军联赛",
         "direction": "home_unbeaten", "direction_label": "主不败倾向", "confidence": "高", "method": "report:prematch",
         "outcome": "hit", "score": "1-1", "note": "极地灰熊主场高空防守稳固。"},
        {"id": 105, "fixture_id": "demo:10031", "match_label": "钴蓝城 vs 赤焰雄鹿", "league": "苍穹超级联赛",
         "direction": "home_win", "direction_label": "主胜倾向", "confidence": "中", "method": "report:prematch",
         "outcome": "pending", "score": "未开赛", "note": "待开赛结算（演示冻结记录）。"},
    ]

    backtest = {
        "total_settled": 24,
        "overall_hit_rate": 62.5,
        "by_method": [
            {"key": "report:prematch", "label": "赛前分析直出", "settled": 12, "hits": 8, "hit_rate": 66.7},
            {"key": "report:intel", "label": "伤停与临场", "settled": 6, "hits": 4, "hit_rate": 66.7},
            {"key": "agent:deep", "label": "深度研究模式", "settled": 6, "hits": 3, "hit_rate": 50.0},
        ],
        "by_league": [
            {"key": "demo:101", "label": "苍穹超级联赛", "settled": 14, "hits": 9, "hit_rate": 64.3},
            {"key": "demo:102", "label": "北境冠军联赛", "settled": 10, "hits": 6, "hit_rate": 60.0},
        ],
        "by_custom_field": [
            {"key": "importance_tag=焦点战", "label": "焦点战（自定义字段）", "settled": 9, "hits": 7, "hit_rate": 77.8},
            {"key": "turf_type=混合草皮", "label": "混合草皮（自定义字段）", "settled": 14, "hits": 9, "hit_rate": 64.3},
        ],
        "active_card": {
            "id": 1,
            "title": "我的研究校准卡 v1",
            "content_md": "1. 低把握度单场谨慎下结论，优先标注「暂无」或观察；\n2. 苍穹超级联赛焦点战结合对抗强度指数与伤停完整度交叉核对；\n3. 阵雨湿滑场地避免过度高估传控队单边优势。",
        },
        "pending_suggestions": [
            {
                "id": 2,
                "title": "调度自动建议：提高「焦点战」伤停前置权重",
                "content_md": "近 9 场标注为「焦点战」的已结算判断命中率达 77.8%，建议在赛前模板中强制前置核查双方伤停与轮换风险。",
                "created_at": "2026-05-16 09:00",
            }
        ],
    }

    extensions = {
        "report_prompts": [
            {"key": "prematch", "title": "赛前分析（内置）", "source": "builtin", "readonly": True,
             "description": "六段式赛前结构化研判：基本面、近况攻防、历史交锋、伤停名单、市场参考值、研判倾向与风险提示。"},
            {"key": "intel", "title": "伤停与临场（内置）", "source": "builtin", "readonly": True,
             "description": "聚焦伤停、轮换体能、场地天气与赛前参考值变动。"},
            {"key": "postmatch", "title": "赛后复盘（内置）", "source": "builtin", "readonly": True,
             "description": "对照赛前冻结判断与 90 分钟完赛比分进行归因复盘。"},
            {"key": "plain", "title": "通俗解读（内置）", "source": "builtin", "readonly": True,
             "description": "面向快速阅读的简明要点摘要。"},
            {"key": "sample-prematch", "title": "示例插件模板（资产包）", "source": "plugin", "plugin_id": "asset-pack-sample", "readonly": True,
             "description": "通过 L1 插件 components.report_prompts 挂载的只读报告模板。"},
            {"key": "my-custom-focus", "title": "自定义字段加权模板（自建）", "source": "user", "readonly": False,
             "description": "用户自建模板：显式引用 rivalry_index 与 turf_type 自定义口径。"},
        ],
        "skills": [
            {"key": "football-match-pack", "name": "单场标准数据包研判", "source": "内置", "desc": "按 qxc.matchpack.v1 口径提取赛前事实与缺失清单"},
            {"key": "football-injury-watch", "name": "伤停与停赛核查", "source": "内置", "desc": "严格区分 matched=False 缺失与 count=0 无伤停"},
            {"key": "football-market-shift", "name": "市场参考值变动观察", "source": "内置", "desc": "只用合规参考值口径，缺失标暂无"},
            {"key": "football-agent-roles", "name": "多视角 Agent 角色包", "source": "内置", "desc": "战术/情报/市场/风控四角色协作"},
        ],
        "store_plugins": [
            {
                "slug": "asset-pack-sample",
                "name": "苍穹风格研究模板包",
                "version": "0.2.0",
                "level": 1,
                "category": "prompts",
                "installed": True,
                "signed": True,
                "description": "演示 L1 资产包插件：包含 Skill、报告模板 report_prompts 与数据口径字典。",
                "audit_checks": [
                    {"rule": "manifest_v2", "passed": True, "detail": "qxc-plugin.json 符合 v2 规范"},
                    {"rule": "wording_guard", "passed": True, "detail": "零涉彩禁用俗称"},
                    {"rule": "credential_scan", "passed": True, "detail": "未检出明文凭据特征"},
                ],
            },
            {
                "slug": "ds-csv-live-bridge",
                "name": "自建行情桥接示例（L2）",
                "version": "0.1.4",
                "level": 2,
                "category": "data",
                "installed": False,
                "signed": True,
                "description": "遵循 qxc.datasource.v1 协议的第三方只读数据源插件模板。",
                "audit_checks": [
                    {"rule": "datasource_v1", "passed": True, "detail": "13 项工具与返回外壳校验通过"},
                    {"rule": "pinned_deps", "passed": True, "detail": "requirements.txt 全部精确钉版"},
                    {"rule": "wording_guard", "passed": True, "detail": "文档与错误码合规"},
                ],
            },
        ],
    }

    settings_data = {
        "metrics": {"sessions": 4, "materials": 3, "judgments": 5, "hit_rate": 62.5, "credits": "未登录（离线模式）"},
        "datasources": [
            {"id": "builtin-demo", "name": "内置虚构演示包", "enabled": True, "prefix": "demo:", "metered": False,
             "desc": "随包分发 100% 虚构 2 联赛 / 16 队 / 64 场只读 SQLite"},
            {"id": "official-local-import", "name": "本地数据智能导入", "enabled": True, "prefix": "local:", "metered": False,
             "desc": "用户导入的 CSV/XLSX/JSON/SQLite 与自定义字段"},
            {"id": "builtin-qxc-cloud", "name": "球小策云端开放平台", "enabled": False, "prefix": "qxc:", "metered": True,
             "desc": "按需启用，免费公共赛程/榜单不计熔断，单轮默认上限 20 次（界面 1–200 可配）"},
        ],
        "scheduler_jobs": [
            {"job_name": "auto_settle", "label": "赛后自动结算判断", "enabled": True, "interval_minutes": 30,
             "desc": "按完赛比分自动核对已到期冻结判断"},
            {"job_name": "zero_token_backtest", "label": "0 Token 多维自动回测", "enabled": True, "interval_minutes": 60,
             "desc": "纯 Python 聚合方法/联赛/自定义字段命中率快照"},
            {"job_name": "rolling_backup", "label": "滚动离线备份 (.qxcbackup)", "enabled": False, "interval_minutes": 1440,
             "desc": "自动归档领域库、判断库与自定义资产（严禁含凭据）"},
            {"job_name": "llm_calibration_refine", "label": "错单 LLM 经验建议提炼", "enabled": False, "interval_minutes": 720,
             "desc": "默认关闭，受日预算上限保护，仅生成待确认建议卡片"},
            {"job_name": "cloud_cache_prefetch", "label": "云端数据定时预拉取", "enabled": False, "interval_minutes": 180,
             "desc": "默认关闭，订阅式按分类型 TTL 缓存与每日点数上限预拉取"},
        ],
        "scheduler_logs": [
            {"id": 1, "job_name": "auto_settle", "trigger_source": "startup", "ok": True, "duration_ms": 14, "affected_count": 2, "summary": "已核对 2 条演示判断"},
            {"id": 2, "job_name": "zero_token_backtest", "trigger_source": "manual", "ok": True, "duration_ms": 9, "affected_count": 24, "summary": "生成 24 条已结算多维回测快照"},
        ],
        "doctor_checks": [
            {"name": "回环监听校验", "ok": True, "detail": "仅绑定 127.0.0.1:8620（静态演示模式下无后端请求）"},
            {"name": "凭据文件隔离", "ok": True, "detail": "本地凭据落 server/.env 与 credentials.env，永不入备份与仓库"},
            {"name": "演示数据包完整", "ok": True, "detail": "2 个虚构联赛 · 16 支虚构队 · 64 场比赛"},
            {"name": "外链 CDN 审计", "ok": True, "detail": "0 个外部字体/脚本/样式引用，100% 离线可用"},
        ],
    }

    return {
        "meta": {
            "generated_from": "engine-assets/data-pack/football_demo.db",
            "leagues_count": len(leagues),
            "teams_count": len(teams),
            "fixtures_count": len(fixtures),
            "disclaimer": "100% 虚构数据 · 纯静态离线交互演示 · 仅供工具功能预览，不构成任何决策建议",
        },
        "leagues": leagues,
        "teams": teams,
        "fixtures": fixtures,
        "standings": standings,
        "cleaning_scenarios": cleaning_scenarios,
        "materials": materials,
        "custom_field_defs": custom_field_defs,
        "judgments": judgments,
        "backtest": backtest,
        "extensions": extensions,
        "settings": settings_data,
    }


DEMO_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>球小策 Studio · 纯静态离线交互演示</title>
  <link rel="icon" type="image/svg+xml" href="../logo.svg" />
  <link rel="icon" type="image/png" sizes="32x32" href="../favicon-32.png" />
  <link rel="stylesheet" href="./styles.css" />
</head>
<body>
  <div class="demo-banner">
    <div class="banner-inner">
      <div class="banner-left">
        <span class="pill-badge">纯静态零后端演示</span>
        <span>100% 虚构联赛与赛程数据（2 联赛 · 16 队 · 64 场），全部交互在浏览器本地完成</span>
      </div>
      <div class="banner-actions">
        <a class="btn btn-sm btn-ghost" href="../index.html">返回官网</a>
        <a class="btn btn-sm btn-primary" href="../index.html#quickstart">本地源码部署</a>
      </div>
    </div>
  </div>

  <div class="app-shell">
    <header class="topbar">
      <div class="brand-area">
        <img src="../logo.svg" width="26" height="26" alt="" style="border-radius:7px;display:block;" />
        <strong>球小策 Studio</strong>
        <span class="version-tag">v1.0.3 静态交互沙盒</span>
      </div>
      <nav class="main-nav" id="main-nav" aria-label="五大工作区">
        <button type="button" class="nav-tab active" data-ws="chat">1. 推演台</button>
        <button type="button" class="nav-tab" data-ws="data">2. 数据与情报</button>
        <button type="button" class="nav-tab" data-ws="review">3. 复盘与账本</button>
        <button type="button" class="nav-tab" data-ws="extensions">4. 工坊与插件</button>
        <button type="button" class="nav-tab" data-ws="settings">5. 设置与备份</button>
      </nav>
      <div class="metrics-strip" id="metrics-strip"></div>
    </header>

    <main class="workspace-root" id="workspace-root"></main>
    <footer class="demo-footer">
      <span>100% 虚构数据 · 纯静态离线交互演示</span>
      <span aria-hidden="true">·</span>
      <a href="https://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer">豫ICP备2026002056号-2</a>
    </footer>
  </div>

  <script src="./data.js"></script>
  <script src="./app.js"></script>
</body>
</html>
"""

DEMO_CSS = """:root {
  color-scheme: light;
  --brand: #16a34a;
  --brand-strong: #15803d;
  --brand-soft: #e8f6ec;
  --bg: #eef2ea;
  --bg-subtle: #f5f8f2;
  --surface: #ffffff;
  --surface-2: #fbfcfa;
  --text: #1c2b22;
  --text-sec: #506357;
  --text-muted: #73867a;
  --border: #dfe6da;
  --border-strong: #c8d3c3;
  --warn-bg: #fef3c7;
  --warn-text: #92400e;
  --err-bg: #fee2e2;
  --err-text: #991b1b;
  --radius: 12px;
  --radius-sm: 8px;
}
*, *::before, *::after { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Segoe UI", Roboto, sans-serif;
  font-size: 14px;
  line-height: 1.6;
}
.demo-banner {
  background: #18251e;
  color: #eef6f0;
  padding: 8px 18px;
  font-size: 13px;
}
.banner-inner {
  max-width: 1280px;
  margin: 0 auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.banner-left { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.banner-actions { display: flex; gap: 8px; }
.pill-badge {
  background: var(--brand);
  color: #fff;
  padding: 2px 9px;
  border-radius: 999px;
  font-weight: 600;
  font-size: 12px;
}
.app-shell { max-width: 1280px; margin: 16px auto 40px; padding: 0 16px; }
.topbar {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 12px 16px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  box-shadow: 0 1px 3px rgba(28, 43, 34, 0.05);
}
.brand-area { display: flex; align-items: center; gap: 8px; font-size: 15px; }
.brand-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--brand); }
.version-tag {
  font-size: 11px;
  background: var(--brand-soft);
  color: var(--brand-strong);
  padding: 2px 7px;
  border-radius: 999px;
  font-weight: 600;
}
.main-nav { display: flex; flex-wrap: wrap; gap: 6px; }
.nav-tab, .sub-tab {
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--text-sec);
  padding: 7px 12px;
  border-radius: var(--radius-sm);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.nav-tab.active, .sub-tab.active {
  background: var(--brand);
  color: #fff;
  border-color: var(--brand);
}
.metrics-strip { display: flex; flex-wrap: wrap; gap: 8px; font-size: 12px; color: var(--text-sec); }
.metric-chip {
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 3px 10px;
}
.workspace-root { margin-top: 14px; }
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 16px;
  margin-bottom: 14px;
}
.card h2, .card h3 { margin: 0 0 10px; font-size: 16px; }
.sub-tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  text-decoration: none;
}
.btn-sm { padding: 5px 10px; font-size: 12px; }
.btn-primary { background: var(--brand); color: #fff; border-color: var(--brand); }
.btn-primary:hover { background: var(--brand-strong); }
.btn-ghost { background: transparent; color: #eef6f0; border-color: rgba(255,255,255,0.3); }
.chip-row { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
.capsule {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--bg-subtle);
  cursor: pointer;
  font-size: 12px;
}
.capsule.selected { background: var(--brand-soft); border-color: var(--brand); color: var(--brand-strong); font-weight: 600; }
.tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  color: var(--text-sec);
}
.tag-ok { background: var(--brand-soft); color: var(--brand-strong); border-color: #bfe6cc; }
.tag-warn { background: var(--warn-bg); color: var(--warn-text); border-color: #fde68a; }
.tag-err { background: var(--err-bg); color: var(--err-text); border-color: #fecaca; }
table.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
table.data-table th, table.data-table td {
  text-align: left;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}
table.data-table th { background: var(--bg-subtle); color: var(--text-sec); font-weight: 600; }
.report-box {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 14px;
  white-space: pre-wrap;
  font-size: 13px;
  line-height: 1.7;
}
.input, select, textarea {
  width: 100%;
  padding: 7px 10px;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-sm);
  font-family: inherit;
  font-size: 13px;
  background: #fff;
  color: var(--text);
}
.muted { color: var(--text-muted); font-size: 12px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }
.switch-row { display: flex; align-items: center; gap: 8px; cursor: pointer; }
.demo-footer {
  margin-top: 22px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-muted);
}
.demo-footer a { color: var(--text-muted); text-decoration: none; }
.demo-footer a:hover { color: var(--brand-strong); text-decoration: underline; }
@media (max-width: 900px) {
  .grid-2, .grid-3 { grid-template-columns: 1fr; }
}
"""

DEMO_JS = """(function () {
  var D = window.QXC_DEMO_DATA;
  if (!D) return;

  var state = {
    ws: 'chat',
    dataTab: 'import',
    reviewTab: 'judgments',
    extTab: 'prompts',
    setTab: 'llm',
    selectedFixtureId: D.fixtures[2].fixture_id,
    selectedMaterialIds: [1],
    useCalibration: true,
    selectedTemplate: 'prematch',
    generatedReport: null,
    leagueFilter: 'all',
    selectedScenarioId: D.cleaning_scenarios[0].id,
    selectedSheet: null,
    committedImports: [],
    judgmentFilter: 'all',
    calibrationText: D.backtest.active_card.content_md,
    suggestions: D.backtest.pending_suggestions.slice(),
    schedulerJobs: D.settings.scheduler_jobs.map(function (j) { return Object.assign({}, j); }),
    schedulerLogs: D.settings.scheduler_logs.slice(),
    backupPreview: null
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function renderMetrics() {
    var m = D.settings.metrics;
    document.getElementById('metrics-strip').innerHTML = [
      '会话 ' + m.sessions,
      '材料 ' + (D.materials.length + state.committedImports.length),
      '判断 ' + m.judgments + '（命中率 ' + m.hit_rate + '%）',
      '联赛 ' + D.meta.leagues_count + ' · 球队 ' + D.meta.teams_count + ' · 赛程 ' + D.meta.fixtures_count
    ].map(function (t) { return '<span class="metric-chip">' + esc(t) + '</span>'; }).join('');
  }

  function generateReportText() {
    var fx = D.fixtures.find(function (f) { return f.fixture_id === state.selectedFixtureId; }) || D.fixtures[0];
    var mats = D.materials.filter(function (m) { return state.selectedMaterialIds.indexOf(m.id) >= 0; });
    var cf = fx.custom_fields || {};
    var tpl = state.selectedTemplate;
    var injText = function (list) {
      if (!list || !list.length) return '当前快照无伤停记录';
      return list.map(function (x) { return x.player_name + '（' + x.injury_type + '，' + x.expected_return + '）'; }).join('；');
    };
    var oddsLine = fx.odds_1x2 && fx.odds_1x2.length
      ? fx.odds_1x2.slice(0, 3).map(function (o) { return o.bookmaker_name + ' ' + o.selection + ':' + o.odd_value; }).join(' | ')
      : '暂无市场参考值';

    var lines = [
      '【' + tpl.toUpperCase() + ' 虚构演示报告】' + fx.home_name + ' vs ' + fx.away_name + '（' + fx.fixture_id + '）',
      '联赛：' + fx.league_name + '（' + fx.round + '） | 开球：' + fx.kickoff + ' | 场馆：' + fx.venue_name,
      '扩展自定义字段：对抗强度 ' + (cf.rivalry_index || '暂无') + ' · 草皮 ' + (cf.turf_type || '暂无') + ' · 标签 ' + (cf.importance_tag || '暂无'),
      '',
      '一、基础面与伤停快照',
      '- 主队伤停：' + injText(fx.home_injuries),
      '- 客队伤停：' + injText(fx.away_injuries),
      '- 市场参考值（1x2 摘录）：' + oddsLine,
      '',
      '二、已直挂会话材料（' + mats.length + ' 份）',
      mats.length ? mats.map(function (m) { return '  · [' + m.name + '] ' + m.excerpt; }).join('\\n') : '  · 未直挂材料（可在上方胶囊栏勾选）',
      '',
      '三、个人复盘校准卡注入：' + (state.useCalibration ? '已启用' : '未启用'),
      state.useCalibration ? state.calibrationText : '（未注入）',
      '',
      '四、研判倾向与合规说明',
      '- 研判倾向：双方结构化基本面接近，结合自定义字段与伤停完整性，优先关注主客体能与中场控制节奏。',
      '- 本演示为 100% 虚构数据与静态模板预览，数据缺失处均明示「暂无」，仅供参考，不构成任何决策建议。'
    ];
    state.generatedReport = lines.join('\\n');
  }

  function renderChat() {
    var fx = D.fixtures.find(function (f) { return f.fixture_id === state.selectedFixtureId; }) || D.fixtures[0];
    var cf = fx.custom_fields || {};
    var fixtureOptions = D.fixtures.slice(0, 12).map(function (f) {
      var scoreTag = f.status_short === 'FT' ? f.home_goals + '-' + f.away_goals : '未开赛';
      return '<option value="' + esc(f.fixture_id) + '"' + (f.fixture_id === fx.fixture_id ? ' selected' : '') + '>' +
        esc(f.fixture_id + ' · ' + f.league_name + ' · ' + f.home_name + ' vs ' + f.away_name + ' (' + scoreTag + ')') +
        '</option>';
    }).join('');

    var matCapsules = D.materials.map(function (m) {
      var sel = state.selectedMaterialIds.indexOf(m.id) >= 0;
      return '<button type="button" class="capsule ' + (sel ? 'selected' : '') + '" data-toggle-mat="' + m.id + '">' +
        (sel ? '✓ ' : '+ ') + esc(m.name) + '</button>';
    }).join('');

    var tplOptions = D.extensions.report_prompts.map(function (p) {
      return '<option value="' + esc(p.key) + '"' + (p.key === state.selectedTemplate ? ' selected' : '') + '>' +
        esc(p.title) + '</option>';
    }).join('');

    if (!state.generatedReport) generateReportText();

    return [
      '<div class="grid-2">',
      '  <div class="card">',
      '    <h2>推演台配置（v1.0.3 直挂材料 + 校准卡 + 自定义字段）</h2>',
      '    <label class="muted">1. 选择虚构赛程（' + D.fixtures.length + ' 场可选，展示前 12 场）：</label>',
      '    <select id="chat-fixture-select" style="margin:6px 0 12px;">' + fixtureOptions + '</select>',
      '    <div class="chip-row">',
      '      <span class="tag tag-ok">rivalry_index: ' + esc(cf.rivalry_index || '暂无') + '</span>',
      '      <span class="tag tag-ok">turf_type: ' + esc(cf.turf_type || '暂无') + '</span>',
      '      <span class="tag">' + esc(cf.importance_tag || '常规') + '</span>',
      '    </div>',
      '    <div style="margin-top:12px;">',
      '      <label class="muted">2. 直挂会话材料胶囊栏（模拟 PUT /api/sessions/{id}/materials）：</label>',
      '      <div class="chip-row">' + matCapsules + '</div>',
      '    </div>',
      '    <div style="margin-top:12px;">',
      '      <label class="switch-row">',
      '        <input type="checkbox" id="chat-cal-toggle" ' + (state.useCalibration ? 'checked' : '') + ' />',
      '        <span><strong>注入个人复盘校准卡</strong>（模拟 PUT /api/sessions/{id}/calibration）</span>',
      '      </label>',
      '    </div>',
      '    <div style="margin-top:12px;">',
      '      <label class="muted">3. 报告模板（含内置 / 插件 / 自建）：</label>',
      '      <select id="chat-tpl-select" style="margin:6px 0 12px;">' + tplOptions + '</select>',
      '      <button type="button" class="btn btn-primary" id="btn-gen-report">模拟直出结构化报告</button>',
      '    </div>',
      '  </div>',
      '  <div class="card">',
      '    <h2>研究输出预览</h2>',
      '    <div class="report-box">' + esc(state.generatedReport) + '</div>',
      '  </div>',
      '</div>'
    ].join('');
  }

  function renderCleaningScenario(scn) {
    var sheetTabs = scn.sheets.map(function (sh) {
      var active = (state.selectedSheet || scn.active_sheet) === sh;
      return '<button type="button" class="sub-tab ' + (active ? 'active' : '') + '" data-sheet="' + esc(sh) + '">' + esc(sh) + '</button>';
    }).join('');

    var actionsHtml = scn.recipe.actions.map(function (a) {
      return '<tr><td class="mono">' + esc(a.col) + '</td><td><span class="tag tag-ok">' + esc(a.op) + '</span></td><td class="mono">' +
        esc(a.target || a.key || (a.targets || []).join(', ')) + '</td><td>' + esc(a.ai_note || (a.separators ? '分隔符: ' + a.separators.join(' ') : '确定性映射')) + '</td></tr>';
    }).join('');

    var previewHtml = scn.rows.map(function (r) {
      var rawStr = Object.keys(r.raw).map(function (k) { return k + ': ' + r.raw[k]; }).join(' | ');
      var cleanStr = r.cleaned
        ? (r.cleaned.league + ' · ' + r.cleaned.date + ' · ' + r.cleaned.home_team + ' vs ' + r.cleaned.away_team + ' [' + r.cleaned.status + '] ' + r.cleaned.score)
        : '—（已进入隔离区，不污染主库）';
      var cfStr = Object.keys(r.custom_fields || {}).length ? JSON.stringify(r.custom_fields) : '{}';
      var errHtml = r.errors.length
        ? '<span class="tag tag-err">隔离</span> ' + esc(r.errors.join('；'))
        : '<span class="tag tag-ok">通过</span>';
      return '<tr><td>#' + r.row_no + '</td><td class="mono">' + esc(rawStr) + '</td><td>' + esc(cleanStr) +
        '</td><td class="mono">' + esc(cfStr) + '</td><td>' + errHtml + '</td></tr>';
    }).join('');

    var validCount = scn.rows.filter(function (r) { return !r.errors.length; }).length;
    var badCount = scn.rows.length - validCount;

    return [
      '<div class="card">',
      '  <div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px;align-items:center;">',
      '    <div><strong>' + esc(scn.filename) + '</strong> <span class="tag">' + esc(scn.format) + '</span> <span class="tag tag-ok">' + esc(scn.badge) + '</span></div>',
      '    <div style="display:flex;gap:8px;flex-wrap:wrap;">',
      '      <button type="button" class="btn btn-sm" id="btn-dl-quarantine">下载 quarantine.csv（' + badCount + ' 条坏行）</button>',
      '      <button type="button" class="btn btn-sm btn-primary" id="btn-commit-clean">模拟确定性入库（+' + validCount + ' 条）</button>',
      '    </div>',
      '  </div>',
      '  <div class="sub-tabs" style="margin-top:10px;">' + sheetTabs + '</div>',
      '  <h3>1. CleaningRecipe 白名单算子（严禁 eval/exec）</h3>',
      '  <table class="data-table"><thead><tr><th>原始列名</th><th>白名单算子</th><th>目标字段 / Key</th><th>口径说明</th></tr></thead><tbody>' + actionsHtml + '</tbody></table>',
      '  <h3 style="margin-top:14px;">2. 5 行清洗前后对比与坏行隔离预览</h3>',
      '  <table class="data-table"><thead><tr><th>行</th><th>原始输入</th><th>确定性清洗结果</th><th>L1 custom_fields</th><th>校验状态</th></tr></thead><tbody>' + previewHtml + '</tbody></table>',
      '</div>'
    ].join('');
  }

  function renderData() {
    var tabs = [
      ['import', '智能清洗导入（3 场景）'],
      ['explorer', '虚构赛事库 (' + D.fixtures.length + ')'],
      ['fields', '自定义字段口径 (' + D.custom_field_defs.length + ')'],
      ['materials', '材料实验室 (' + D.materials.length + ')']
    ].map(function (t) {
      return '<button type="button" class="sub-tab ' + (state.dataTab === t[0] ? 'active' : '') + '" data-data-tab="' + t[0] + '">' + t[1] + '</button>';
    }).join('');

    var body = '';
    if (state.dataTab === 'import') {
      var scnBtns = D.cleaning_scenarios.map(function (s) {
        return '<button type="button" class="capsule ' + (state.selectedScenarioId === s.id ? 'selected' : '') + '" data-scn="' + esc(s.id) + '">' + esc(s.title) + '</button>';
      }).join('');
      var scn = D.cleaning_scenarios.find(function (s) { return s.id === state.selectedScenarioId; }) || D.cleaning_scenarios[0];
      var commitTip = state.committedImports.length
        ? '<div class="card"><strong>已模拟提交批次：</strong>' + state.committedImports.map(function (c) { return '<span class="tag tag-ok">' + esc(c) + '</span>'; }).join(' ') + '</div>'
        : '';
      body = '<div class="card"><h3>选择 3 类典型本地数据导入场景</h3><div class="chip-row">' + scnBtns + '</div></div>' + commitTip + renderCleaningScenario(scn);
    } else if (state.dataTab === 'explorer') {
      var lgFilterHtml = ['<button type="button" class="capsule ' + (state.leagueFilter === 'all' ? 'selected' : '') + '" data-lg="all">全部联赛</button>'].concat(
        D.leagues.map(function (l) {
          return '<button type="button" class="capsule ' + (state.leagueFilter === l.league_id ? 'selected' : '') + '" data-lg="' + esc(l.league_id) + '">' + esc(l.name_zh) + '</button>';
        })
      ).join('');
      var rows = D.fixtures.filter(function (f) {
        return state.leagueFilter === 'all' || f.league_id === state.leagueFilter;
      }).slice(0, 20).map(function (f) {
        var score = f.status_short === 'FT' ? (f.home_goals + '-' + f.away_goals + ' (半 ' + f.halftime + ')') : '未开赛 (NS)';
        var cfTags = Object.keys(f.custom_fields || {}).map(function (k) {
          return '<span class="tag">' + esc(k + ':' + f.custom_fields[k]) + '</span>';
        }).join(' ');
        return '<tr><td class="mono">' + esc(f.fixture_id) + '</td><td>' + esc(f.league_name) + '</td><td>' + esc(f.kickoff) +
          '</td><td><strong>' + esc(f.home_name) + ' vs ' + esc(f.away_name) + '</strong></td><td>' + esc(score) +
          '</td><td>' + cfTags + '</td><td><button type="button" class="btn btn-sm" data-goto-chat="' + esc(f.fixture_id) + '">带去推演</button></td></tr>';
      }).join('');
      body = '<div class="card"><div class="chip-row">' + lgFilterHtml + '</div>' +
        '<table class="data-table"><thead><tr><th>ID</th><th>联赛</th><th>时间</th><th>对阵</th><th>比分</th><th>custom_fields</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
    } else if (state.dataTab === 'fields') {
      var fRows = D.custom_field_defs.map(function (d) {
        return '<tr><td class="mono">' + esc(d.key) + '</td><td>' + esc(d.target_table) + '</td><td>' + esc(d.label) +
          '</td><td><span class="tag">' + esc(d.field_type) + '</span></td><td>' + esc(d.unit || '—') + '</td><td>' + esc(d.ai_note) + '</td></tr>';
      }).join('');
      body = '<div class="card"><h3>L1 自定义字段口径字典（custom_field_defs）</h3>' +
        '<table class="data-table"><thead><tr><th>Key</th><th>目标表</th><th>中文名称</th><th>类型</th><th>单位</th><th>AI 解释口径</th></tr></thead><tbody>' + fRows + '</tbody></table></div>';
    } else {
      var mRows = D.materials.map(function (m) {
        return '<div class="card"><h3>' + esc(m.name) + ' <span class="tag">' + esc(m.kind) + '</span></h3>' +
          '<p>' + esc(m.excerpt) + '</p>' +
          '<button type="button" class="btn btn-sm btn-primary" data-pin-mat="' + m.id + '">直挂到当前推演会话</button></div>';
      }).join('');
      body = '<div class="grid-3">' + mRows + '</div>';
    }
    return '<div class="sub-tabs">' + tabs + '</div>' + body;
  }

  function renderReview() {
    var tabs = [
      ['judgments', '判断台账'],
      ['calibration', '自动回测与校准卡'],
      ['ledger', '用量账本']
    ].map(function (t) {
      return '<button type="button" class="sub-tab ' + (state.reviewTab === t[0] ? 'active' : '') + '" data-rev-tab="' + t[0] + '">' + t[1] + '</button>';
    }).join('');

    var body = '';
    if (state.reviewTab === 'judgments') {
      var fBtns = [['all', '全部'], ['hit', '命中'], ['miss', '未中'], ['pending', '待结算']].map(function (p) {
        return '<button type="button" class="capsule ' + (state.judgmentFilter === p[0] ? 'selected' : '') + '" data-jfilter="' + p[0] + '">' + p[1] + '</button>';
      }).join('');
      var jRows = D.judgments.filter(function (j) {
        return state.judgmentFilter === 'all' || j.outcome === state.judgmentFilter;
      }).map(function (j) {
        var badge = j.outcome === 'hit' ? 'tag-ok' : (j.outcome === 'miss' ? 'tag-err' : 'tag-warn');
        return '<tr><td class="mono">' + esc(j.fixture_id) + '</td><td>' + esc(j.match_label) + '</td><td>' + esc(j.direction_label) +
          '</td><td>' + esc(j.confidence) + '</td><td>' + esc(j.score) + '</td><td><span class="tag ' + badge + '">' + esc(j.outcome) +
          '</span></td><td>' + esc(j.note) + '</td></tr>';
      }).join('');
      body = '<div class="card"><h3>四维结构化预测归档与赛前冻结台账（胜平负 / 比分 / 总进球 / 半全场）</h3>' +
        '<p class="muted" style="margin:0 0 10px;">v1.0.3 支持从报告正文抽取单/多场结构化预测（未预测维度保持 null），命中本地 football.db 完赛缓存实现 0 点数即时复盘。</p>' +
        '<div class="chip-row">' + fBtns + '</div>' +
        '<table class="data-table"><thead><tr><th>场次</th><th>对阵</th><th>方向</th><th>把握度</th><th>比分</th><th>结果</th><th>冻结理由</th></tr></thead><tbody>' + jRows + '</tbody></table></div>';
    } else if (state.reviewTab === 'calibration') {
      var bt = D.backtest;
      var dimRows = bt.by_method.concat(bt.by_league).concat(bt.by_custom_field).map(function (x) {
        return '<tr><td>' + esc(x.label) + '</td><td class="mono">' + esc(x.key) + '</td><td>' + x.settled + '</td><td>' + x.hits + '</td><td><strong>' + x.hit_rate + '%</strong></td></tr>';
      }).join('');
      var sugHtml = state.suggestions.length ? state.suggestions.map(function (s) {
        return '<div class="card" style="background:var(--bg-subtle);"><strong>' + esc(s.title) + '</strong><p>' + esc(s.content_md) + '</p>' +
          '<div style="display:flex;gap:8px;"><button type="button" class="btn btn-sm btn-primary" data-apply-sug="' + s.id + '">采纳并并入校准卡</button>' +
          '<button type="button" class="btn btn-sm" data-dismiss-sug="' + s.id + '">忽略</button></div></div>';
      }).join('') : '<p class="muted">暂无待确认建议</p>';
      body = '<div class="grid-2">' +
        '<div class="card"><h3>0 Token 多维自动回测（总样本 ' + bt.total_settled + ' · 命中率 ' + bt.overall_hit_rate + '%）</h3>' +
        '<table class="data-table"><thead><tr><th>维度</th><th>Key</th><th>已结算</th><th>命中</th><th>命中率</th></tr></thead><tbody>' + dimRows + '</tbody></table></div>' +
        '<div class="card"><h3>个人复盘校准卡（推演台按开关注入）</h3>' +
        '<textarea id="cal-editor" rows="5">' + esc(state.calibrationText) + '</textarea>' +
        '<div style="margin-top:10px;"><h4>待确认校准建议</h4>' + sugHtml + '</div></div></div>';
    } else {
      body = '<div class="card"><h3>本地用量账本（虚构演示统计）</h3>' +
        '<table class="data-table"><thead><tr><th>用途</th><th>模型</th><th>调用次数</th><th>Token 消耗</th><th>说明</th></tr></thead><tbody>' +
        '<tr><td>报告直出</td><td class="mono">demo-model-pro</td><td>12</td><td>38,400</td><td>含赛前数据包与材料</td></tr>' +
        '<tr><td>智能清洗配方推断</td><td class="mono">demo-model-fast</td><td>2</td><td>1,820</td><td>仅看表头与前 15 行</td></tr>' +
        '<tr><td>全量清洗 & 多维回测</td><td class="mono">本地纯 Python</td><td>28</td><td>0</td><td>零 Token 确定性执行</td></tr>' +
        '</tbody></table></div>';
    }
    return '<div class="sub-tabs">' + tabs + '</div>' + body;
  }

  function renderExtensions() {
    var tabs = [
      ['prompts', '报告模板'],
      ['assets', 'Skill 与角色'],
      ['plugins', '插件商店 (L1/L2)'],
      ['pack', '打包导出预览']
    ].map(function (t) {
      return '<button type="button" class="sub-tab ' + (state.extTab === t[0] ? 'active' : '') + '" data-ext-tab="' + t[0] + '">' + t[1] + '</button>';
    }).join('');
    var body = '';
    if (state.extTab === 'prompts') {
      var rows = D.extensions.report_prompts.map(function (p) {
        return '<tr><td class="mono">' + esc(p.key) + '</td><td>' + esc(p.title) + '</td><td><span class="tag ' + (p.readonly ? '' : 'tag-ok') + '">' +
          (p.source === 'builtin' ? '内置只读' : p.source === 'plugin' ? '插件只读' : '用户自建') + '</span></td><td>' + esc(p.description) + '</td></tr>';
      }).join('');
      body = '<div class="card"><h3>报告模板（优先级：用户 &gt; 内置 &gt; 插件）</h3>' +
        '<table class="data-table"><thead><tr><th>Key</th><th>标题</th><th>来源权限</th><th>说明</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
    } else if (state.extTab === 'assets') {
      var sRows = D.extensions.skills.map(function (s) {
        return '<tr><td class="mono">' + esc(s.key) + '</td><td>' + esc(s.name) + '</td><td>' + esc(s.source) + '</td><td>' + esc(s.desc) + '</td></tr>';
      }).join('');
      body = '<div class="card"><h3>内置 Skill 与角色资产</h3><table class="data-table"><thead><tr><th>Key</th><th>名称</th><th>来源</th><th>能力描述</th></tr></thead><tbody>' + sRows + '</tbody></table></div>';
    } else if (state.extTab === 'plugins') {
      var cards = D.extensions.store_plugins.map(function (p) {
        var checks = p.audit_checks.map(function (c) {
          return '<li><span class="tag tag-ok">' + esc(c.rule) + '</span> ' + esc(c.detail) + '</li>';
        }).join('');
        return '<div class="card"><h3>' + esc(p.name) + ' <span class="tag">L' + p.level + '</span> <span class="tag tag-ok">' + (p.installed ? '已安装' : '可安装') + '</span></h3>' +
          '<p>' + esc(p.description) + '</p><ul style="padding-left:18px;margin:8px 0 0;">' + checks + '</ul></div>';
      }).join('');
      body = '<div class="grid-2">' + cards + '</div>';
    } else {
      body = '<div class="card"><h3>把自建资产打包为标准 L1 插件</h3>' +
        '<p class="muted">本地版可通过 POST /api/workshop/pack-plugin 一键审计并生成标准 qxc-plugin.v2.json ZIP 包。</p>' +
        '<div class="report-box">{\\n  "manifest_version": 2,\\n  "id": "my-fictional-pack",\\n  "components": {\\n    "report_prompts": ["report-prompts/my-custom-focus.md"],\\n    "skills": ["skills/my-custom-skill"]\\n  }\\n}</div></div>';
    }
    return '<div class="sub-tabs">' + tabs + '</div>' + body;
  }

  function renderSettings() {
    var tabs = [
      ['llm', '模型网关'],
      ['datasource', '数据源配置'],
      ['backup', '离线备份 .qxcbackup'],
      ['scheduler', '定时调度中心'],
      ['doctor', '系统自检']
    ].map(function (t) {
      return '<button type="button" class="sub-tab ' + (state.setTab === t[0] ? 'active' : '') + '" data-set-tab="' + t[0] + '">' + t[1] + '</button>';
    }).join('');
    var body = '';
    if (state.setTab === 'llm') {
      body = '<div class="card"><h3>模型网关（本机 server/.env 独占保存）</h3>' +
        '<p>正式本地运行模式下，API Key 与网关地址只保存在本机 <code>server/.env</code>，不入仓库、不进备份包。</p>' +
        '<table class="data-table"><tbody><tr><td>接口类型</td><td>OpenAI 兼容网关</td></tr>' +
        '<tr><td>主力模型</td><td class="mono">demo-model-pro (演示占位)</td></tr>' +
        '<tr><td>监听地址</td><td class="mono">127.0.0.1:8620（仅回环）</td></tr></tbody></table></div>';
    } else if (state.setTab === 'datasource') {
      var dsRows = D.settings.datasources.map(function (d) {
        return '<tr><td class="mono">' + esc(d.id) + '</td><td>' + esc(d.name) + '</td><td class="mono">' + esc(d.prefix) +
          '</td><td><span class="tag ' + (d.enabled ? 'tag-ok' : '') + '">' + (d.enabled ? '已启用' : '未启用') + '</span></td><td>' + esc(d.desc) + '</td></tr>';
      }).join('');
      body = '<div class="card"><h3>可插拔数据源（实体 ID 带源前缀）</h3>' +
        '<table class="data-table"><thead><tr><th>插件 ID</th><th>名称</th><th>前缀</th><th>状态</th><th>说明</th></tr></thead><tbody>' + dsRows + '</tbody></table></div>';
    } else if (state.setTab === 'backup') {
      body = '<div class="card"><h3>免登录全量离线备份（.qxcbackup）</h3>' +
        '<p>打包 <code>data/</code> 下的研究会话、材料、判断库、自建资产与清洗配方，自动通过 <code>credential_guard</code> 剥离所有凭据文件。</p>' +
        '<button type="button" class="btn btn-primary" id="btn-sim-backup">模拟生成 .qxcbackup 清单</button>' +
        (state.backupPreview ? '<div class="report-box" style="margin-top:12px;">' + esc(state.backupPreview) + '</div>' : '') + '</div>';
    } else if (state.setTab === 'scheduler') {
      var jRows = state.schedulerJobs.map(function (j, idx) {
        return '<tr><td class="mono">' + esc(j.job_name) + '</td><td>' + esc(j.label) + '</td><td>' + j.interval_minutes + ' 分钟</td>' +
          '<td><button type="button" class="btn btn-sm ' + (j.enabled ? 'btn-primary' : '') + '" data-toggle-job="' + idx + '">' + (j.enabled ? '已开启' : '已关闭') + '</button></td>' +
          '<td><button type="button" class="btn btn-sm" data-run-job="' + idx + '">立即跑一次</button></td></tr>';
      }).join('');
      var lRows = state.schedulerLogs.slice(0, 6).map(function (l) {
        return '<tr><td class="mono">' + esc(l.job_name) + '</td><td>' + esc(l.trigger_source) + '</td><td><span class="tag tag-ok">成功</span></td><td>' + esc(l.summary) + '</td></tr>';
      }).join('');
      body = '<div class="card"><h3>5 个轻量定时任务（含订阅式云端缓存预拉取）</h3><table class="data-table"><thead><tr><th>任务</th><th>名称</th><th>周期</th><th>开关</th><th>操作</th></tr></thead><tbody>' + jRows + '</tbody></table>' +
        '<h3 style="margin-top:14px;">最近调度日志</h3><table class="data-table"><thead><tr><th>任务</th><th>触发方式</th><th>状态</th><th>摘要</th></tr></thead><tbody>' + lRows + '</tbody></table></div>';
    } else {
      var docRows = D.settings.doctor_checks.map(function (c) {
        return '<tr><td>' + esc(c.name) + '</td><td><span class="tag tag-ok">通过</span></td><td>' + esc(c.detail) + '</td></tr>';
      }).join('');
      body = '<div class="card"><h3>系统自检（Doctor）</h3><table class="data-table"><thead><tr><th>检查项</th><th>状态</th><th>详情</th></tr></thead><tbody>' + docRows + '</tbody></table></div>';
    }
    return '<div class="sub-tabs">' + tabs + '</div>' + body;
  }

  function render() {
    renderMetrics();
    document.querySelectorAll('#main-nav .nav-tab').forEach(function (btn) {
      btn.classList.toggle('active', btn.getAttribute('data-ws') === state.ws);
    });
    var root = document.getElementById('workspace-root');
    if (state.ws === 'chat') root.innerHTML = renderChat();
    else if (state.ws === 'data') root.innerHTML = renderData();
    else if (state.ws === 'review') root.innerHTML = renderReview();
    else if (state.ws === 'extensions') root.innerHTML = renderExtensions();
    else root.innerHTML = renderSettings();
    bindEvents();
  }

  function bindEvents() {
    document.querySelectorAll('[data-toggle-mat]').forEach(function (b) {
      b.addEventListener('click', function () {
        var id = Number(b.getAttribute('data-toggle-mat'));
        var idx = state.selectedMaterialIds.indexOf(id);
        if (idx >= 0) state.selectedMaterialIds.splice(idx, 1);
        else state.selectedMaterialIds.push(id);
        generateReportText();
        render();
      });
    });
    var fxSel = document.getElementById('chat-fixture-select');
    if (fxSel) fxSel.addEventListener('change', function () {
      state.selectedFixtureId = fxSel.value;
      generateReportText();
      render();
    });
    var calTog = document.getElementById('chat-cal-toggle');
    if (calTog) calTog.addEventListener('change', function () {
      state.useCalibration = calTog.checked;
      generateReportText();
      render();
    });
    var tplSel = document.getElementById('chat-tpl-select');
    if (tplSel) tplSel.addEventListener('change', function () {
      state.selectedTemplate = tplSel.value;
      generateReportText();
      render();
    });
    var btnGen = document.getElementById('btn-gen-report');
    if (btnGen) btnGen.addEventListener('click', function () {
      generateReportText();
      render();
    });

    document.querySelectorAll('[data-data-tab]').forEach(function (b) {
      b.addEventListener('click', function () { state.dataTab = b.getAttribute('data-data-tab'); render(); });
    });
    document.querySelectorAll('[data-scn]').forEach(function (b) {
      b.addEventListener('click', function () {
        state.selectedScenarioId = b.getAttribute('data-scn');
        state.selectedSheet = null;
        render();
      });
    });
    document.querySelectorAll('[data-sheet]').forEach(function (b) {
      b.addEventListener('click', function () { state.selectedSheet = b.getAttribute('data-sheet'); render(); });
    });
    document.querySelectorAll('[data-lg]').forEach(function (b) {
      b.addEventListener('click', function () { state.leagueFilter = b.getAttribute('data-lg'); render(); });
    });
    document.querySelectorAll('[data-goto-chat]').forEach(function (b) {
      b.addEventListener('click', function () {
        state.selectedFixtureId = b.getAttribute('data-goto-chat');
        state.ws = 'chat';
        generateReportText();
        render();
      });
    });
    document.querySelectorAll('[data-pin-mat]').forEach(function (b) {
      b.addEventListener('click', function () {
        var id = Number(b.getAttribute('data-pin-mat'));
        if (state.selectedMaterialIds.indexOf(id) < 0) state.selectedMaterialIds.push(id);
        state.ws = 'chat';
        generateReportText();
        render();
      });
    });
    var btnQ = document.getElementById('btn-dl-quarantine');
    if (btnQ) btnQ.addEventListener('click', function () {
      var scn = D.cleaning_scenarios.find(function (s) { return s.id === state.selectedScenarioId; }) || D.cleaning_scenarios[0];
      var bad = scn.rows.filter(function (r) { return r.errors.length > 0; });
      var csv = '行号,原始数据,隔离错因\\n' + bad.map(function (r) {
        return r.row_no + ',"' + JSON.stringify(r.raw).replace(/"/g, '""') + '","' + r.errors.join('；').replace(/"/g, '""') + '"';
      }).join('\\n');
      var blob = new Blob(['\\ufeff' + csv], { type: 'text/csv;charset=utf-8;' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'quarantine_' + scn.id + '.csv';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    });
    var btnC = document.getElementById('btn-commit-clean');
    if (btnC) btnC.addEventListener('click', function () {
      var scn = D.cleaning_scenarios.find(function (s) { return s.id === state.selectedScenarioId; }) || D.cleaning_scenarios[0];
      state.committedImports.push(scn.filename + '（模拟入库成功）');
      render();
    });

    document.querySelectorAll('[data-rev-tab]').forEach(function (b) {
      b.addEventListener('click', function () { state.reviewTab = b.getAttribute('data-rev-tab'); render(); });
    });
    document.querySelectorAll('[data-jfilter]').forEach(function (b) {
      b.addEventListener('click', function () { state.judgmentFilter = b.getAttribute('data-jfilter'); render(); });
    });
    var calEd = document.getElementById('cal-editor');
    if (calEd) calEd.addEventListener('input', function () { state.calibrationText = calEd.value; });
    document.querySelectorAll('[data-apply-sug]').forEach(function (b) {
      b.addEventListener('click', function () {
        var id = Number(b.getAttribute('data-apply-sug'));
        var sug = state.suggestions.find(function (s) { return s.id === id; });
        if (sug) state.calibrationText += '\\n- ' + sug.content_md;
        state.suggestions = state.suggestions.filter(function (s) { return s.id !== id; });
        render();
      });
    });
    document.querySelectorAll('[data-dismiss-sug]').forEach(function (b) {
      b.addEventListener('click', function () {
        var id = Number(b.getAttribute('data-dismiss-sug'));
        state.suggestions = state.suggestions.filter(function (s) { return s.id !== id; });
        render();
      });
    });

    document.querySelectorAll('[data-ext-tab]').forEach(function (b) {
      b.addEventListener('click', function () { state.extTab = b.getAttribute('data-ext-tab'); render(); });
    });
    document.querySelectorAll('[data-set-tab]').forEach(function (b) {
      b.addEventListener('click', function () { state.setTab = b.getAttribute('data-set-tab'); render(); });
    });
    var btnBk = document.getElementById('btn-sim-backup');
    if (btnBk) btnBk.addEventListener('click', function () {
      state.backupPreview = 'qxc-backup-demo.qxcbackup（模拟快照清单）\\n' +
        '- workbench.db（会话/材料/校准卡/清洗配方）\\n' +
        '- judgments.db（冻结与结算台账）\\n' +
        '- user-assets/（自建 Skill / 角色 / 报告模板）\\n' +
        '- credential_guard 校验：0 个密钥或 .env 文件混入';
      render();
    });
    document.querySelectorAll('[data-toggle-job]').forEach(function (b) {
      b.addEventListener('click', function () {
        var idx = Number(b.getAttribute('data-toggle-job'));
        state.schedulerJobs[idx].enabled = !state.schedulerJobs[idx].enabled;
        render();
      });
    });
    document.querySelectorAll('[data-run-job]').forEach(function (b) {
      b.addEventListener('click', function () {
        var idx = Number(b.getAttribute('data-run-job'));
        var job = state.schedulerJobs[idx];
        state.schedulerLogs.unshift({
          id: state.schedulerLogs.length + 1,
          job_name: job.job_name,
          trigger_source: 'manual',
          ok: true,
          summary: '演示手动触发：' + job.label + ' 执行完成'
        });
        render();
      });
    });
  }

  document.querySelectorAll('#main-nav .nav-tab').forEach(function (btn) {
    btn.addEventListener('click', function () {
      state.ws = btn.getAttribute('data-ws');
      render();
    });
  });

  render();
})();
"""


def build_static_demo(db_path: Path, out_dir: Path) -> list[Path]:
    """生成纯静态离线可互动演示目录，返回输出文件路径清单。"""
    payload = load_fictional_payload(db_path)
    out_dir.mkdir(parents=True, exist_ok=True)

    data_js = out_dir / "data.js"
    html_file = out_dir / "index.html"
    css_file = out_dir / "styles.css"
    js_file = out_dir / "app.js"

    data_js.write_text(
        "window.QXC_DEMO_DATA = " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";\n",
        encoding="utf-8",
    )
    html_file.write_text(DEMO_HTML, encoding="utf-8")
    css_file.write_text(DEMO_CSS, encoding="utf-8")
    js_file.write_text(DEMO_JS, encoding="utf-8")
    return [html_file, css_file, data_js, js_file]


def main() -> int:
    ap = argparse.ArgumentParser(description="构建球小策 Studio 纯静态交互演示站")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="虚构演示数据包路径")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录（默认 cloud/site/demo）")
    args = ap.parse_args()

    files = build_static_demo(Path(args.db).resolve(), Path(args.out).resolve())
    print(f"已生成纯静态交互演示站：{Path(args.out).resolve()}")
    for f in files:
        print(f"  - {f.name} ({f.stat().st_size / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
