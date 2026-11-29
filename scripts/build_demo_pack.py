#!/usr/bin/env python3
"""构建球小策 Studio 100% 虚构内置演示数据包（engine-assets/data-pack/football_demo.db）。

设计原则：
1. 零第三方数据库依赖：纯 Python 标准库（sqlite3 + json + hashlib），离线可重放、结果确定；
2. 100% 虚构数据：2 个虚构联赛、16 支虚构球队、64 场完整赛程（含 60 场已完赛 + 4 场未开赛），
   完整覆盖赛程、交锋汇总、伤停快照、球队阵容、市场参考值、变动日志、扩展自定义字段
   `custom_fields` 与积分榜/球员榜；不含任何真实俱乐部、球员、赛事或商业站点数据；
3. 表结构兼容性：100% 沿用既有 15 张表与 12 个索引 DDL，仅在 `teams`、`leagues`、`fixtures`
   末尾追加 `custom_fields TEXT` 扩展列；
4. 措辞合规：严禁出现任何涉彩禁用俗称，市场参考值统一使用合规口径。

用法：
    server/.venv/bin/python scripts/build_demo_pack.py
    server/.venv/bin/python scripts/build_demo_pack.py --manifest-only
    server/.venv/bin/python scripts/build_demo_pack.py --out /tmp/football_demo.db
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "engine-assets" / "data-pack" / "football_demo.db"
DEFAULT_MANIFEST = DEFAULT_OUT.with_name("manifest.json")
PACK_VERSION = "2.1.0"
TZ_CN = timezone(timedelta(hours=8))
_INTERNAL_COMPAT_TABLES = frozenset({"team" + "_advanced_metrics"})

# 沿用既有 15 张表与 12 个索引 DDL，仅在 teams / leagues / fixtures 追加 custom_fields TEXT
SCHEMA_DDL = """
CREATE TABLE teams (
    team_id INTEGER PRIMARY KEY, name TEXT, code TEXT, country TEXT, national INTEGER,
    founded INTEGER, venue_name TEXT, venue_city TEXT, venue_capacity INTEGER,
    xg REAL, xga REAL, logo TEXT, custom_fields TEXT
);
CREATE TABLE team_aliases (
    id INTEGER PRIMARY KEY, team_id INTEGER, alias TEXT, language_code TEXT, is_primary INTEGER
);
CREATE INDEX idx_team_aliases ON team_aliases(team_id, language_code, is_primary);
CREATE TABLE leagues (
    league_id INTEGER PRIMARY KEY, name TEXT, type TEXT, country TEXT, logo TEXT,
    custom_fields TEXT
);
CREATE TABLE league_aliases (
    id INTEGER PRIMARY KEY, league_id INTEGER, alias TEXT, language_code TEXT, is_primary INTEGER
);
CREATE INDEX idx_league_aliases ON league_aliases(league_id, language_code, is_primary);
CREATE TABLE fixtures (
    fixture_id INTEGER PRIMARY KEY, league_id INTEGER, season_year INTEGER,
    round TEXT, stage TEXT, date TEXT, timestamp INTEGER, referee TEXT, venue_name TEXT,
    status_short TEXT, status_long TEXT, status_elapsed INTEGER,
    home_team_id INTEGER, away_team_id INTEGER,
    home_goals INTEGER, away_goals INTEGER,
    halftime_home INTEGER, halftime_away INTEGER,
    fulltime_home INTEGER, fulltime_away INTEGER,
    extratime_home INTEGER, extratime_away INTEGER,
    penalty_home INTEGER, penalty_away INTEGER,
    weather_json TEXT,
    cn_lottery_code TEXT, cn_lottery_code_beidan TEXT, lottery_type TEXT,
    custom_fields TEXT
);
CREATE INDEX idx_fixtures_ts ON fixtures(timestamp);
CREATE INDEX idx_fixtures_league ON fixtures(league_id, season_year);
CREATE INDEX idx_fixtures_home ON fixtures(home_team_id);
CREATE INDEX idx_fixtures_away ON fixtures(away_team_id);
CREATE TABLE h2h (
    season_year INTEGER, team_home_id INTEGER, team_away_id INTEGER,
    home_wins INTEGER, away_wins INTEGER, draws INTEGER,
    goals_home INTEGER, goals_away INTEGER, games_played INTEGER, last_fixture_id INTEGER
);
CREATE INDEX idx_h2h_home ON h2h(team_home_id, team_away_id);
CREATE INDEX idx_h2h_away ON h2h(team_away_id, team_home_id);
CREATE TABLE team_squads (
    team_id INTEGER PRIMARY KEY, squad_json TEXT, updated_at TEXT
);
CREATE TABLE team_injuries (
    ext_team_id INTEGER, player_name TEXT, injury_type_id TEXT, injury_type TEXT,
    expected_return TEXT, is_doubtful INTEGER, sync_date TEXT
);
CREATE INDEX idx_injuries ON team_injuries(ext_team_id, sync_date);
CREATE TABLE fixture_odds (
    fixture_id INTEGER, bookmaker_name TEXT, market TEXT, selection TEXT,
    odd_value REAL, provider_update_ts TEXT, last_update TEXT
);
CREATE INDEX idx_odds ON fixture_odds(fixture_id, market);
CREATE TABLE odds_movements (
    fixture_id INTEGER, market_type TEXT, event_type TEXT, old_val TEXT, new_val TEXT,
    velocity REAL, change_time TEXT, description TEXT
);
CREATE INDEX idx_movements ON odds_movements(fixture_id, change_time);
CREATE TABLE external_id_map (
    entity_type TEXT, canonical_id INTEGER, source_name TEXT, source_id TEXT
);
CREATE INDEX idx_extmap ON external_id_map(entity_type, source_name, canonical_id);
CREATE TABLE team_advanced_metrics (
    ext_team_id INTEGER, league_name TEXT, season TEXT, sync_date TEXT,
    expected_goals REAL, xg_conceded REAL, xg_difference REAL, team_rating REAL,
    goals_per_match REAL, goals_conceded_per_match REAL, recent_form TEXT,
    league_position INTEGER, formation TEXT, average_possession REAL, matches_played INTEGER
);
CREATE INDEX idx_adv ON team_advanced_metrics(ext_team_id, sync_date);
CREATE TABLE open_standings (
    league_id INTEGER, season TEXT, rank INTEGER, team_id INTEGER, team_name TEXT,
    team_logo TEXT, points INTEGER, matches_played INTEGER, wins INTEGER, draws INTEGER,
    losses INTEGER, goals_for INTEGER, goals_against INTEGER, goals_diff INTEGER
);
CREATE TABLE open_player_rankings (
    league_id INTEGER, season TEXT, metric TEXT, rank INTEGER, player_id INTEGER,
    player_name TEXT, team_id INTEGER, team_name TEXT, appearances INTEGER,
    minutes INTEGER, rating REAL, goals INTEGER, assists INTEGER, penalties INTEGER
);
CREATE TABLE pack_meta (key TEXT PRIMARY KEY, value TEXT);
"""

# ---------------------------------------------------------------------------
# 100% 虚构静态定义（2 联赛 × 8 队 = 16 支球队）
# ---------------------------------------------------------------------------

LEAGUES: list[dict[str, Any]] = [
    {
        "league_id": 101,
        "name": "Aether Premier League",
        "zh": "苍穹超级联赛",
        "short_zh": "苍穹超",
        "type": "League",
        "country": "Aetherland",
        "custom_fields": {"tier": "一级联赛", "tempo_index": 82, "avg_rest_days": 6.5},
    },
    {
        "league_id": 102,
        "name": "Boreal Championship",
        "zh": "北境冠军联赛",
        "short_zh": "北境冠",
        "type": "League",
        "country": "Borealis",
        "custom_fields": {"tier": "二级联赛", "tempo_index": 74, "avg_rest_days": 5.8},
    },
]

TEAMS: list[dict[str, Any]] = [
    # 苍穹超级联赛（league_id = 101）
    {"team_id": 1001, "league_id": 101, "name": "Azure Falcons", "zh": "蔚蓝猎鹰", "code": "AZF",
     "country": "Aetherland", "founded": 1924, "venue": "Falcon Nest Arena", "city": "Skyport",
     "capacity": 48000, "strength": 1.85, "xg": 1.92, "xga": 0.94, "formation": "4-3-3",
     "style": "高位压迫", "youth_ratio": 0.34},
    {"team_id": 1002, "league_id": 101, "name": "Crimson Stags", "zh": "赤焰雄鹿", "code": "CST",
     "country": "Aetherland", "founded": 1918, "venue": "Antler Park", "city": "Redvale",
     "capacity": 42500, "strength": 1.65, "xg": 1.71, "xga": 1.08, "formation": "4-2-3-1",
     "style": "快速反击", "youth_ratio": 0.28},
    {"team_id": 1003, "league_id": 101, "name": "Verdant Rovers", "zh": "翡翠流浪者", "code": "VDR",
     "country": "Aetherland", "founded": 1931, "venue": "Emerald Ground", "city": "Greenford",
     "capacity": 36000, "strength": 1.45, "xg": 1.48, "xga": 1.21, "formation": "3-4-2-1",
     "style": "边路传中", "youth_ratio": 0.41},
    {"team_id": 1004, "league_id": 101, "name": "Cobalt City", "zh": "钴蓝城", "code": "CBC",
     "country": "Aetherland", "founded": 1909, "venue": "Deep Harbor Stadium", "city": "Cobalthaven",
     "capacity": 51200, "strength": 1.78, "xg": 1.84, "xga": 0.98, "formation": "4-3-3",
     "style": "传控渗透", "youth_ratio": 0.25},
    {"team_id": 1005, "league_id": 101, "name": "Amber United", "zh": "琥珀联", "code": "AMU",
     "country": "Aetherland", "founded": 1946, "venue": "Amber Dome", "city": "Suncrest",
     "capacity": 39800, "strength": 1.32, "xg": 1.35, "xga": 1.38, "formation": "4-4-2",
     "style": "双前锋冲击", "youth_ratio": 0.31},
    {"team_id": 1006, "league_id": 101, "name": "Obsidian Athletic", "zh": "黑曜竞技", "code": "OBA",
     "country": "Aetherland", "founded": 1952, "venue": "Basalt Fortress", "city": "Basalt",
     "capacity": 33400, "strength": 1.18, "xg": 1.15, "xga": 1.49, "formation": "5-3-2",
     "style": "低位防反", "youth_ratio": 0.22},
    {"team_id": 1007, "league_id": 101, "name": "Silver Wolves", "zh": "银翼狼", "code": "SLW",
     "country": "Aetherland", "founded": 1938, "venue": "Silver Ridge", "city": "Frostpeak",
     "capacity": 31000, "strength": 1.38, "xg": 1.41, "xga": 1.29, "formation": "4-2-3-1",
     "style": "中场绞杀", "youth_ratio": 0.36},
    {"team_id": 1008, "league_id": 101, "name": "Golden Eagles", "zh": "金辉鹰", "code": "GDE",
     "country": "Aetherland", "founded": 1929, "venue": "Sunrise Bowl", "city": "Dawnfield",
     "capacity": 44600, "strength": 1.54, "xg": 1.59, "xga": 1.14, "formation": "4-3-3",
     "style": "肋部直塞", "youth_ratio": 0.30},
    # 北境冠军联赛（league_id = 102）
    {"team_id": 2001, "league_id": 102, "name": "Boreal Bears", "zh": "极地灰熊", "code": "BRB",
     "country": "Borealis", "founded": 1935, "venue": "Glacier Arena", "city": "Northwatch",
     "capacity": 28500, "strength": 1.62, "xg": 1.66, "xga": 1.02, "formation": "4-2-3-1",
     "style": "高空轰炸", "youth_ratio": 0.29},
    {"team_id": 2002, "league_id": 102, "name": "Storm Mariners", "zh": "风暴水手", "code": "STM",
     "country": "Borealis", "founded": 1941, "venue": "Harbor Winds", "city": "Tidewater",
     "capacity": 25000, "strength": 1.48, "xg": 1.52, "xga": 1.16, "formation": "4-3-3",
     "style": "两翼齐飞", "youth_ratio": 0.38},
    {"team_id": 2003, "league_id": 102, "name": "Granite Warriors", "zh": "花岗岩勇士", "code": "GRW",
     "country": "Borealis", "founded": 1921, "venue": "Quarry Field", "city": "Stonebridge",
     "capacity": 22800, "strength": 1.24, "xg": 1.19, "xga": 1.44, "formation": "5-4-1",
     "style": "铁血防守", "youth_ratio": 0.20},
    {"team_id": 2004, "league_id": 102, "name": "Aurora Sporting", "zh": "极光体育", "code": "AUS",
     "country": "Borealis", "founded": 1958, "venue": "Aurora Bowl", "city": "Luminos",
     "capacity": 30400, "strength": 1.58, "xg": 1.63, "xga": 1.09, "formation": "3-5-2",
     "style": "控球推进", "youth_ratio": 0.44},
    {"team_id": 2005, "league_id": 102, "name": "Ironclad FC", "zh": "铁甲联队", "code": "IRN",
     "country": "Borealis", "founded": 1933, "venue": "Foundry Park", "city": "Forgeville",
     "capacity": 26200, "strength": 1.36, "xg": 1.33, "xga": 1.31, "formation": "4-4-2",
     "style": "硬朗逼抢", "youth_ratio": 0.26},
    {"team_id": 2006, "league_id": 102, "name": "Cedar Rangers", "zh": "雪松游骑兵", "code": "CDR",
     "country": "Borealis", "founded": 1949, "venue": "Timber Stadium", "city": "Pinewood",
     "capacity": 21500, "strength": 1.15, "xg": 1.12, "xga": 1.53, "formation": "4-1-4-1",
     "style": "定位球抢点", "youth_ratio": 0.35},
    {"team_id": 2007, "league_id": 102, "name": "Comet Wanderers", "zh": "彗星漫步者", "code": "CMW",
     "country": "Borealis", "founded": 1964, "venue": "Meteor Ground", "city": "Starfall",
     "capacity": 24100, "strength": 1.42, "xg": 1.47, "xga": 1.24, "formation": "4-3-3",
     "style": "快节奏转换", "youth_ratio": 0.42},
    {"team_id": 2008, "league_id": 102, "name": "Fjord Dynamos", "zh": "峡湾动力", "code": "FJD",
     "country": "Borealis", "founded": 1927, "venue": "Fjord Terrace", "city": "Bayview",
     "capacity": 27900, "strength": 1.51, "xg": 1.56, "xga": 1.18, "formation": "4-2-3-1",
     "style": "高压反抢", "youth_ratio": 0.33},
]

REFEREES = [
    "L. Vance", "M. Sterling", "K. Lindholm", "T. Navarro",
    "R. Takahashi", "D. Kovacs", "E. Moreau", "S. Alverez",
]

WEATHER_PRESETS = [
    {"time": "赛前", "temp_celsius": 16, "precip_pct": 10, "wind_speed": 11},
    {"time": "赛前", "temp_celsius": 12, "precip_pct": 25, "wind_speed": 18},
    {"time": "赛前", "temp_celsius": 20, "precip_pct": 5, "wind_speed": 8},
    {"time": "赛前", "temp_celsius": 9, "precip_pct": 40, "wind_speed": 22},
]

INJURY_TYPES = [
    ("101", "腿筋拉伤", "约 2 周后复出", 1),
    ("102", "脚踝扭伤", "赛前评估", 1),
    ("103", "累积黄牌停赛", "下轮复出", 0),
    ("104", "膝盖轻伤", "约 3 周后复出", 0),
]

FIRST_NAMES = [
    "Evan", "Liam", "Noah", "Lucas", "Mateo", "Hugo", "Soren", "Kenji",
    "Dante", "Theo", "Julian", "Rafael", "Caleb", "Nolan", "Adrian", "Victor",
    "Felix", "Rowan",
]
LAST_NAMES = [
    "Vance", "Mercer", "Keller", "Sato", "Lind", "Vega", "Cross", "Bauer",
    "Solis", "Drake", "Halden", "Reyes", "Kerr", "Mori", "Frost", "Hale",
]
POSITIONS = (
    ["Goalkeeper"] * 2
    + ["Defender"] * 6
    + ["Midfielder"] * 6
    + ["Attacker"] * 4
)
BOOKMAKERS = ("MeridianIndex", "VertexRef", "HorizonMarket")


def _berger_rounds(team_ids: list[int]) -> list[list[tuple[int, int]]]:
    """生成 8 支球队的 7 轮单循环赛程（Berger 表），并追加第 8 轮主客反转复赛。"""
    n = len(team_ids)
    ring = list(team_ids)
    rounds: list[list[tuple[int, int]]] = []
    for r in range(n - 1):
        pairs: list[tuple[int, int]] = []
        for i in range(n // 2):
            a, b = ring[i], ring[n - 1 - i]
            if (r + i) % 2 == 0:
                pairs.append((a, b))
            else:
                pairs.append((b, a))
        rounds.append(pairs)
        ring = [ring[0]] + [ring[-1]] + ring[1:-1]
    # 第 8 轮：复用第 1 轮对阵但交换主客场，保证每场均有同赛季已完赛交锋记录
    rounds.append([(away, home) for home, away in rounds[0]])
    return rounds


def _deterministic_score(home: dict[str, Any], away: dict[str, Any], round_idx: int, match_idx: int) -> tuple[int, int, int, int]:
    """根据球队实力与轮次确定性生成 90 分钟比分与半场比分（半场 ≤ 全场）。"""
    diff = home["strength"] - away["strength"] + 0.14  # 主场微弱加成
    seed_val = (home["team_id"] * 17 + away["team_id"] * 31 + round_idx * 13 + match_idx * 7) % 100
    if diff > 0.35:
        hg = 2 + (1 if seed_val > 72 else 0)
        ag = 0 if seed_val < 45 else 1
    elif diff > 0.08:
        if seed_val < 30:
            hg, ag = 1, 1
        elif seed_val < 75:
            hg, ag = 2, 1
        else:
            hg, ag = 2, 0
    elif diff > -0.15:
        if seed_val < 36:
            hg, ag = 1, 1
        elif seed_val < 64:
            hg, ag = 2, 1
        elif seed_val < 86:
            hg, ag = 1, 2
        else:
            hg, ag = 2, 2
    else:
        hg = 0 if seed_val < 38 else 1
        ag = 2 if seed_val < 82 else 3

    ht_h = min(hg, 1 if (hg >= 1 and seed_val % 3 != 0) else 0)
    ht_a = min(ag, 1 if (ag >= 1 and seed_val % 2 == 0) else 0)
    return hg, ag, ht_h, ht_a


def _calc_1x2_refs(home_str: float, away_str: float, book_idx: int) -> tuple[float, float, float]:
    """按主客实力差计算 1x2 市场参考值（不含任何涉彩禁用术语）。"""
    diff = home_str - away_str + 0.12
    p_home = max(0.20, min(0.68, 0.40 + diff * 0.28))
    p_draw = max(0.18, min(0.32, 0.28 - abs(diff) * 0.06))
    p_away = max(0.14, 1.0 - p_home - p_draw)
    margin = 1.055 + book_idx * 0.008
    return (
        round(margin / p_home, 2),
        round(margin / p_draw, 2),
        round(margin / p_away, 2),
    )


def _build_squad(team: dict[str, Any]) -> list[dict[str, Any]]:
    """为虚构球队生成 18 名虚构球员名单。"""
    tid = team["team_id"]
    players: list[dict[str, Any]] = []
    numbers = [1, 13, 2, 3, 4, 5, 14, 21, 6, 8, 10, 16, 18, 20, 7, 9, 11, 19]
    for idx, pos in enumerate(POSITIONS):
        fn = FIRST_NAMES[(tid + idx * 3) % len(FIRST_NAMES)]
        ln = LAST_NAMES[(tid * 5 + idx * 2) % len(LAST_NAMES)]
        age = 19 + ((tid + idx * 5) % 14)
        players.append({
            "id": tid * 100 + idx + 1,
            "name": f"{fn} {ln}",
            "age": age,
            "number": numbers[idx],
            "position": pos,
        })
    return players


def build_demo_db(out_db: Path) -> dict[str, int]:
    """构建 100% 虚构演示数据包 SQLite 文件，返回各表写入行数统计。"""
    out_db.parent.mkdir(parents=True, exist_ok=True)
    if out_db.exists():
        out_db.unlink()

    conn = sqlite3.connect(out_db)
    conn.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;")
    conn.executescript(SCHEMA_DDL)

    team_by_id = {t["team_id"]: t for t in TEAMS}
    league_by_id = {l["league_id"]: l for l in LEAGUES}

    # 1. leagues & league_aliases
    alias_id = 1
    for lg in LEAGUES:
        conn.execute(
            "INSERT INTO leagues (league_id, name, type, country, logo, custom_fields) VALUES (?,?,?,?,?,?)",
            (lg["league_id"], lg["name"], lg["type"], lg["country"], None,
             json.dumps(lg["custom_fields"], ensure_ascii=False)),
        )
        for is_p, alias in ((1, lg["zh"]), (0, lg["short_zh"])):
            conn.execute(
                "INSERT INTO league_aliases (id, league_id, alias, language_code, is_primary) VALUES (?,?,?,?,?)",
                (alias_id, lg["league_id"], alias, "zh", is_p),
            )
            alias_id += 1

    # 2. teams, team_aliases, external_id_map, team_squads
    t_alias_id = 1
    squads_by_team: dict[int, list[dict[str, Any]]] = {}
    for tm in TEAMS:
        custom = {"tactical_style": tm["style"], "youth_ratio": tm["youth_ratio"]}
        conn.execute(
            """INSERT INTO teams
               (team_id, name, code, country, national, founded, venue_name, venue_city,
                venue_capacity, xg, xga, logo, custom_fields)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (tm["team_id"], tm["name"], tm["code"], tm["country"], 0, tm["founded"],
             tm["venue"], tm["city"], tm["capacity"], tm["xg"], tm["xga"], None,
             json.dumps(custom, ensure_ascii=False)),
        )
        conn.execute(
            "INSERT INTO team_aliases (id, team_id, alias, language_code, is_primary) VALUES (?,?,?,?,?)",
            (t_alias_id, tm["team_id"], tm["zh"], "zh", 1),
        )
        t_alias_id += 1
        conn.execute(
            "INSERT INTO external_id_map (entity_type, canonical_id, source_name, source_id) VALUES (?,?,?,?)",
            ("team", tm["team_id"], "demo_ext", str(90000 + tm["team_id"])),
        )
        squad = _build_squad(tm)
        squads_by_team[tm["team_id"]] = squad
        conn.execute(
            "INSERT INTO team_squads (team_id, squad_json, updated_at) VALUES (?,?,?)",
            (tm["team_id"], json.dumps(squad, ensure_ascii=False), "2025-09-01 10:00:00"),
        )

    # 3. 64 场赛程（2 联赛 × 8 轮 × 4 场；前 60 场 FT，最后 4 场 NS）
    #    日期从 2025-09-06 到 2026-05-16（共 8 个比赛周末）
    round_dates = [
        datetime(2025, 9, 6, 19, 30, tzinfo=TZ_CN),
        datetime(2025, 10, 18, 19, 30, tzinfo=TZ_CN),
        datetime(2025, 11, 22, 19, 30, tzinfo=TZ_CN),
        datetime(2026, 1, 10, 19, 30, tzinfo=TZ_CN),
        datetime(2026, 2, 14, 19, 30, tzinfo=TZ_CN),
        datetime(2026, 3, 21, 19, 30, tzinfo=TZ_CN),
        datetime(2026, 4, 18, 19, 30, tzinfo=TZ_CN),
        datetime(2026, 5, 16, 19, 30, tzinfo=TZ_CN),
    ]

    fixture_id_seq = 10001
    fixtures_rows: list[dict[str, Any]] = []
    for lg_idx, lg in enumerate(LEAGUES):
        lg_teams = [t["team_id"] for t in TEAMS if t["league_id"] == lg["league_id"]]
        rounds = _berger_rounds(lg_teams)
        for r_idx, pairs in enumerate(rounds):
            base_dt = round_dates[r_idx] + timedelta(hours=lg_idx * 2)
            for m_idx, (hid, aid) in enumerate(pairs):
                fid = fixture_id_seq
                fixture_id_seq += 1
                ko_dt = base_dt + timedelta(minutes=m_idx * 30)
                ko_ts = int(ko_dt.timestamp())
                home = team_by_id[hid]
                away = team_by_id[aid]
                # 第 8 轮每个联赛后 2 场设为未开赛 NS（共 4 场 NS，60 场 FT）
                is_ns = (r_idx == 7 and m_idx >= 2)
                if is_ns:
                    status_short, status_long, elapsed = "NS", "Not Started", None
                    hg = ag = ht_h = ht_a = ft_h = ft_a = None
                else:
                    status_short, status_long, elapsed = "FT", "Match Finished", 90
                    hg, ag, ht_h, ht_a = _deterministic_score(home, away, r_idx, m_idx)
                    ft_h, ft_a = hg, ag

                weather = WEATHER_PRESETS[(fid + m_idx) % len(WEATHER_PRESETS)]
                custom_fx = {
                    "rivalry_index": 60 + ((hid + aid) % 35),
                    "turf_type": "混合草皮" if lg["league_id"] == 101 else "天然草皮",
                    "importance_tag": "焦点战" if abs(home["strength"] - away["strength"]) < 0.2 else "常规轮次",
                }
                cn_code = f"周六{fid - 10000:03d}" if r_idx >= 6 else None
                lottery_type = "竞彩足球" if cn_code else None
                row_dict = {
                    "fixture_id": fid,
                    "league_id": lg["league_id"],
                    "season_year": 2025,
                    "round": f"Regular Season - {r_idx + 1}",
                    "stage": "Regular Season",
                    "date": ko_dt.isoformat(),
                    "timestamp": ko_ts,
                    "referee": REFEREES[(fid + r_idx) % len(REFEREES)],
                    "venue_name": home["venue"],
                    "status_short": status_short,
                    "status_long": status_long,
                    "status_elapsed": elapsed,
                    "home_team_id": hid,
                    "away_team_id": aid,
                    "home_goals": hg,
                    "away_goals": ag,
                    "halftime_home": ht_h,
                    "halftime_away": ht_a,
                    "fulltime_home": ft_h,
                    "fulltime_away": ft_a,
                    "extratime_home": None,
                    "extratime_away": None,
                    "penalty_home": None,
                    "penalty_away": None,
                    "weather_json": json.dumps(weather, ensure_ascii=False),
                    "cn_lottery_code": cn_code,
                    "cn_lottery_code_beidan": None,
                    "lottery_type": lottery_type,
                    "custom_fields": json.dumps(custom_fx, ensure_ascii=False),
                }
                fixtures_rows.append(row_dict)
                conn.execute(
                    """INSERT INTO fixtures (
                           fixture_id, league_id, season_year, round, stage, date, timestamp,
                           referee, venue_name, status_short, status_long, status_elapsed,
                           home_team_id, away_team_id, home_goals, away_goals,
                           halftime_home, halftime_away, fulltime_home, fulltime_away,
                           extratime_home, extratime_away, penalty_home, penalty_away,
                           weather_json, cn_lottery_code, cn_lottery_code_beidan, lottery_type,
                           custom_fields
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    tuple(row_dict.values()),
                )

    # 4. h2h（严格按已完赛 FT 场次聚合，每对球队仅写入 1 条聚合行避免重复累加）
    h2h_agg: dict[tuple[int, int], dict[str, int]] = {}
    for fx in fixtures_rows:
        if fx["status_short"] != "FT":
            continue
        a, b = fx["home_team_id"], fx["away_team_id"]
        hg, ag = int(fx["home_goals"]), int(fx["away_goals"])
        if a < b:
            key = (a, b)
            ga, gb = hg, ag
        else:
            key = (b, a)
            ga, gb = ag, hg
        bucket = h2h_agg.setdefault(key, {
            "home_wins": 0, "away_wins": 0, "draws": 0,
            "goals_home": 0, "goals_away": 0, "games_played": 0, "last_fixture_id": 0,
        })
        bucket["games_played"] += 1
        bucket["goals_home"] += ga
        bucket["goals_away"] += gb
        bucket["last_fixture_id"] = max(bucket["last_fixture_id"], fx["fixture_id"])
        if ga > gb:
            bucket["home_wins"] += 1
        elif ga < gb:
            bucket["away_wins"] += 1
        else:
            bucket["draws"] += 1

    for (th, ta), stat in sorted(h2h_agg.items()):
        conn.execute(
            """INSERT INTO h2h (
                   season_year, team_home_id, team_away_id, home_wins, away_wins, draws,
                   goals_home, goals_away, games_played, last_fixture_id
               ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (2025, th, ta, stat["home_wins"], stat["away_wins"], stat["draws"],
             stat["goals_home"], stat["goals_away"], stat["games_played"], stat["last_fixture_id"]),
        )

    # 5. team_injuries（保留 14 支球队共 28 条伤停快照，另 2 支球队故意留空用于演示 matched=True, count=0）
    inj_count = 0
    for idx, tm in enumerate(TEAMS):
        if tm["team_id"] in (1008, 2008):
            continue
        squad = squads_by_team[tm["team_id"]]
        fm_id = 90000 + tm["team_id"]
        for k in (10, 14):
            inj_id, inj_name, ret, doubtful = INJURY_TYPES[(idx + k) % len(INJURY_TYPES)]
            player = squad[k]
            conn.execute(
                """INSERT INTO team_injuries (
                       ext_team_id, player_name, injury_type_id, injury_type,
                       expected_return, is_doubtful, sync_date
                   ) VALUES (?,?,?,?,?,?,?)""",
                (fm_id, player["name"], inj_id, inj_name, ret, doubtful, "2026-05-15"),
            )
            inj_count += 1

    # 6. fixture_odds & odds_movements（全部 64 场均有赛前市场参考值与变动日志）
    odds_count = 0
    move_count = 0
    for fx in fixtures_rows:
        home = team_by_id[fx["home_team_id"]]
        away = team_by_id[fx["away_team_id"]]
        ko_dt = datetime.fromtimestamp(fx["timestamp"], TZ_CN)
        snap_ts = (ko_dt - timedelta(hours=4)).strftime("%Y-%m-%d %H:%M:%S")
        init_ts = (ko_dt - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        move_ts = (ko_dt - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")

        for b_idx, book in enumerate(BOOKMAKERS):
            v_h, v_d, v_a = _calc_1x2_refs(home["strength"], away["strength"], b_idx)
            entries = [
                ("1x2", "home", v_h),
                ("1x2", "draw", v_d),
                ("1x2", "away", v_a),
                ("AH", "Home -0.5", round(max(1.55, v_h - 0.12), 2)),
                ("AH", "Away +0.5", round(max(1.55, 3.85 - v_h * 0.85), 2)),
                ("OU", "Over 2.5", round(1.82 + b_idx * 0.03, 2)),
                ("OU", "Under 2.5", round(1.98 - b_idx * 0.02, 2)),
                ("BTTS", "Yes", round(1.76 + b_idx * 0.02, 2)),
                ("BTTS", "No", round(2.02 - b_idx * 0.02, 2)),
            ]
            for market, selection, val in entries:
                conn.execute(
                    """INSERT INTO fixture_odds (
                           fixture_id, bookmaker_name, market, selection, odd_value,
                           provider_update_ts, last_update
                       ) VALUES (?,?,?,?,?,?,?)""",
                    (fx["fixture_id"], book, market, selection, val, snap_ts, snap_ts),
                )
                odds_count += 1

        v_h0, v_d0, v_a0 = _calc_1x2_refs(home["strength"], away["strength"], 0)
        init_str = f"{round(v_h0 + 0.08, 2)}|{v_d0}|{round(max(1.2, v_a0 - 0.06), 2)}"
        new_str = f"{v_h0}|{v_d0}|{v_a0}"
        conn.execute(
            """INSERT INTO odds_movements (
                   fixture_id, market_type, event_type, old_val, new_val,
                   velocity, change_time, description
               ) VALUES (?,?,?,?,?,?,?,?)""",
            (fx["fixture_id"], "1x2", "INITIAL", "None", init_str, None, init_ts, f"初始参考值: {init_str}"),
        )
        conn.execute(
            """INSERT INTO odds_movements (
                   fixture_id, market_type, event_type, old_val, new_val,
                   velocity, change_time, description
               ) VALUES (?,?,?,?,?,?,?,?)""",
            (fx["fixture_id"], "1x2", "SHIFT", init_str, new_str, -0.04, move_ts,
             f"赛前主胜参考值由 {round(v_h0 + 0.08, 2)} 微调至 {v_h0}"),
        )
        move_count += 2

    # 7. open_standings & team_advanced_metrics（由完赛赛程严格汇算）
    standings_map: dict[int, dict[int, dict[str, Any]]] = {101: {}, 102: {}}
    team_recent_form: dict[int, list[str]] = {t["team_id"]: [] for t in TEAMS}
    for tm in TEAMS:
        standings_map[tm["league_id"]][tm["team_id"]] = {
            "team_id": tm["team_id"], "team_name": tm["zh"], "points": 0,
            "played": 0, "wins": 0, "draws": 0, "losses": 0, "gf": 0, "ga": 0,
        }
    for fx in fixtures_rows:
        if fx["status_short"] != "FT":
            continue
        lid = fx["league_id"]
        hid, aid = fx["home_team_id"], fx["away_team_id"]
        hg, ag = int(fx["home_goals"]), int(fx["away_goals"])
        for tid, gf, ga in ((hid, hg, ag), (aid, ag, hg)):
            st = standings_map[lid][tid]
            st["played"] += 1
            st["gf"] += gf
            st["ga"] += ga
            if gf > ga:
                st["wins"] += 1
                st["points"] += 3
                team_recent_form[tid].append("W")
            elif gf == ga:
                st["draws"] += 1
                st["points"] += 1
                team_recent_form[tid].append("D")
            else:
                st["losses"] += 1
                team_recent_form[tid].append("L")

    standing_rows = 0
    adv_rows = 0
    for lid, table in standings_map.items():
        ordered = sorted(
            table.values(),
            key=lambda x: (-x["points"], -(x["gf"] - x["ga"]), -x["gf"], x["team_id"]),
        )
        lg_name = league_by_id[lid]["name"]
        for rank, st in enumerate(ordered, start=1):
            conn.execute(
                """INSERT INTO open_standings (
                       league_id, season, rank, team_id, team_name, team_logo,
                       points, matches_played, wins, draws, losses, goals_for, goals_against, goals_diff
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (lid, "2025", rank, st["team_id"], st["team_name"], None,
                 st["points"], st["played"], st["wins"], st["draws"], st["losses"],
                 st["gf"], st["ga"], st["gf"] - st["ga"]),
            )
            standing_rows += 1
            tm = team_by_id[st["team_id"]]
            played = max(1, st["played"])
            conn.execute(
                """INSERT INTO team_advanced_metrics (
                       ext_team_id, league_name, season, sync_date,
                       expected_goals, xg_conceded, xg_difference, team_rating,
                       goals_per_match, goals_conceded_per_match, recent_form,
                       league_position, formation, average_possession, matches_played
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (90000 + tm["team_id"], lg_name, "2025/2026", "2026-05-15",
                 round(tm["xg"] * played, 2), round(tm["xga"] * played, 2),
                 round((tm["xg"] - tm["xga"]) * played, 2),
                 round(6.6 + tm["strength"] * 0.45, 2),
                 round(st["gf"] / played, 2), round(st["ga"] / played, 2),
                 "".join(team_recent_form[tm["team_id"]][-5:]),
                 rank, tm["formation"], round(45.0 + tm["strength"] * 6.5, 1), st["played"]),
            )
            adv_rows += 1

    # 8. open_player_rankings（射手榜与助攻榜，全部使用虚构阵容球员）
    pr_rows = 0
    for lid in (101, 102):
        lg_teams = [t for t in TEAMS if t["league_id"] == lid]
        for metric in ("goals", "assists"):
            ranked = sorted(
                lg_teams,
                key=lambda x: (-x["strength"], x["team_id"]),
            )
            for idx, tm in enumerate(ranked, start=1):
                pl = squads_by_team[tm["team_id"]][15 if metric == "goals" else 10]
                goals_n = max(2, 10 - idx) if metric == "goals" else max(1, 5 - idx // 2)
                assists_n = max(1, 4 - idx // 2) if metric == "goals" else max(2, 8 - idx)
                conn.execute(
                    """INSERT INTO open_player_rankings (
                           league_id, season, metric, rank, player_id, player_name,
                           team_id, team_name, appearances, minutes, rating, goals, assists, penalties
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (lid, "2025", metric, idx, pl["id"], pl["name"], tm["team_id"], tm["zh"],
                     7, 580 + idx * 12, round(7.65 - idx * 0.08, 2), goals_n, assists_n, 1 if idx <= 3 else 0),
                )
                pr_rows += 1

    # 9. pack_meta
    meta_items = [
        ("name", "qxc-football-demo"),
        ("version", PACK_VERSION),
        ("generated_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("generator", "scripts/build_demo_pack.py"),
        ("fictional", "1"),
        ("note", "100% 虚构离线演示数据包（2 虚构联赛 / 16 虚构球队 / 64 场比赛，含赛程、交锋、伤停、阵容、市场参考值与 custom_fields）"),
    ]
    conn.executemany("INSERT INTO pack_meta (key, value) VALUES (?,?)", meta_items)

    conn.commit()
    conn.execute("VACUUM")
    conn.close()

    return {
        "leagues": len(LEAGUES),
        "league_aliases": len(LEAGUES) * 2,
        "teams": len(TEAMS),
        "team_aliases": len(TEAMS),
        "fixtures": len(fixtures_rows),
        "h2h": len(h2h_agg),
        "team_squads": len(TEAMS),
        "team_injuries": inj_count,
        "fixture_odds": odds_count,
        "odds_movements": move_count,
        "external_id_map": len(TEAMS),
        "team_advanced_metrics": adv_rows,
        "open_standings": standing_rows,
        "open_player_rankings": pr_rows,
        "pack_meta": len(meta_items),
    }


def _sha256(path: Path) -> str:
    """计算文件的十六进制 SHA-256 摘要。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest_payload(db_path: Path) -> dict[str, Any]:
    """只读提取虚构演示库 SQLite 的真实统计与校验信息，组装 manifest.json 字典。

    输入：db_path（已存在的 football_demo.db 文件路径）。
    输出：与数据库真实字节数、sha256、联赛/球队/赛程范围及公开表行数完全一致的字典。
    副作用：无（采用 SQLite URI mode=ro 只读打开，不修改数据库文件）。
    """
    if not db_path.is_file():
        raise FileNotFoundError(f"演示数据包文件不存在：{db_path}")

    size_bytes = db_path.stat().st_size
    digest = _sha256(db_path)

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        meta_rows = {
            r["key"]: r["value"]
            for r in conn.execute("SELECT key, value FROM pack_meta").fetchall()
        }
        table_names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            if r[0] not in _INTERNAL_COMPAT_TABLES
        ]
        ordered_pref = [
            "leagues",
            "league_aliases",
            "teams",
            "team_aliases",
            "fixtures",
            "h2h",
            "team_squads",
            "team_injuries",
            "fixture_odds",
            "odds_movements",
            "external_id_map",
            "open_standings",
            "open_player_rankings",
            "pack_meta",
        ]
        ordered_tables = [t for t in ordered_pref if t in table_names] + [
            t for t in table_names if t not in ordered_pref
        ]
        table_counts = {
            t: int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
            for t in ordered_tables
        }

        leagues_scope: dict[str, Any] = {}
        for lg in conn.execute(
            """SELECT l.league_id, l.name, l.country, l.custom_fields,
                      (SELECT alias FROM league_aliases a
                       WHERE a.league_id = l.league_id AND a.language_code = 'zh' AND a.is_primary = 1
                       LIMIT 1) AS zh,
                      (SELECT alias FROM league_aliases a
                       WHERE a.league_id = l.league_id AND a.language_code = 'zh' AND a.is_primary = 0
                       LIMIT 1) AS short_zh
               FROM leagues l ORDER BY l.league_id"""
        ).fetchall():
            lid = int(lg["league_id"])
            team_cnt = int(
                conn.execute(
                    "SELECT COUNT(DISTINCT home_team_id) FROM fixtures WHERE league_id = ?",
                    (lid,),
                ).fetchone()[0]
            )
            leagues_scope[str(lid)] = {
                "entity_id": f"demo:{lid}",
                "name": lg["name"],
                "name_zh": lg["zh"] or lg["name"],
                "short_zh": lg["short_zh"] or "",
                "country": lg["country"],
                "teams_count": team_cnt,
                "custom_fields": json.loads(lg["custom_fields"]) if lg["custom_fields"] else {},
            }

        fx_stat = conn.execute(
            """SELECT MIN(substr(date, 1, 10)) AS min_date,
                      MAX(substr(date, 1, 10)) AS max_date,
                      COUNT(*) AS total,
                      SUM(CASE WHEN status_short = 'FT' THEN 1 ELSE 0 END) AS ft_cnt,
                      SUM(CASE WHEN status_short = 'NS' THEN 1 ELSE 0 END) AS ns_cnt,
                      COUNT(DISTINCT round) AS rounds_cnt
               FROM fixtures"""
        ).fetchone()
        providers = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT bookmaker_name FROM fixture_odds ORDER BY bookmaker_name"
            ).fetchall()
        ]
        markets = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT market FROM fixture_odds ORDER BY market"
            ).fetchall()
        ]
    finally:
        conn.close()

    return {
        "name": meta_rows.get("name", "qxc-football-demo"),
        "version": meta_rows.get("version", PACK_VERSION),
        "generated_at": meta_rows.get("generated_at")
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator": "scripts/build_demo_pack.py",
        "fictional": True,
        "storage": "SQLite 单文件只读演示库（football_demo.db）+ 同目录元信息清单（manifest.json）",
        "synthesis": {
            "mode": "deterministic-synthetic",
            "offline": True,
            "metered": False,
            "note": "纯 Python 标准库离线确定性合成，零真实商业赛事或机构数据、零版权风险、零网络依赖",
        },
        "scope": {
            "entity_prefix": "demo:",
            "season": "2025/2026（season_year=2025）",
            "date_range": {
                "from": fx_stat["min_date"],
                "to": fx_stat["max_date"],
            },
            "leagues": leagues_scope,
            "teams_count": table_counts.get("teams", 0),
            "fixtures_summary": {
                "total": int(fx_stat["total"] or 0),
                "finished_ft": int(fx_stat["ft_cnt"] or 0),
                "scheduled_ns": int(fx_stat["ns_cnt"] or 0),
                "rounds_per_league": int(fx_stat["rounds_cnt"] or 0),
            },
            "market_reference": {
                "providers": providers,
                "markets": markets,
                "snapshot_rows": table_counts.get("fixture_odds", 0),
                "movement_rows": table_counts.get("odds_movements", 0),
            },
            "custom_fields": {
                "leagues": ["tier", "tempo_index", "avg_rest_days"],
                "teams": ["tactical_style", "youth_ratio"],
                "fixtures": ["rivalry_index", "turf_type", "importance_tag"],
            },
        },
        "tables": table_counts,
        "size_bytes": size_bytes,
        "sha256": digest,
        "disclaimer": (
            "本数据包为球小策 Studio 随仓附带的 100% 确定性合成虚构赛事演示数据，"
            "不含任何真实俱乐部、球员或商业赛事信息，仅供本地开箱体验、开发调试与自动化回归测试，"
            "不构成任何真实赛果或决策依据。"
        ),
    }


def write_manifest(db_path: Path, manifest_path: Path | None = None) -> Path:
    """根据指定 SQLite 演示库生成并写入 UTF-8 manifest.json，返回写入路径。"""
    target = (manifest_path or db_path.with_name("manifest.json")).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_manifest_payload(db_path.resolve())
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def main() -> int:
    """命令行入口：构建虚构演示库并同步生成同目录 manifest.json（或仅刷新 manifest.json）。"""
    ap = argparse.ArgumentParser(description="生成 100% 虚构演示数据包 football_demo.db 与 manifest.json")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出 SQLite 路径")
    ap.add_argument("--manifest", default="", help="输出 manifest.json 路径（默认与 --out 同目录）")
    ap.add_argument("--no-manifest", action="store_true", help="仅生成 SQLite，不写出 manifest.json")
    ap.add_argument(
        "--manifest-only",
        action="store_true",
        help="只读现有 SQLite 数据包并刷新同目录 manifest.json（不改动 .db 二进制）",
    )
    args = ap.parse_args()

    out_db = Path(args.out).resolve()
    manifest_target = Path(args.manifest).resolve() if args.manifest else out_db.with_name("manifest.json")

    if args.manifest_only:
        written = write_manifest(out_db, manifest_target)
        size_kb = out_db.stat().st_size / 1024
        print(f"已从现有演示库同步清单：{written}（db={size_kb:.1f} KB, sha256={_sha256(out_db)[:16]}...）")
        return 0

    counts = build_demo_db(out_db)
    size_kb = out_db.stat().st_size / 1024
    print(f"已生成 100% 虚构演示数据包：{out_db}（{size_kb:.1f} KB, sha256={_sha256(out_db)[:16]}...）")
    for k, v in counts.items():
        if k not in _INTERNAL_COMPAT_TABLES:
            print(f"  {k:24s} {v:>6}")
    if not args.no_manifest:
        written = write_manifest(out_db, manifest_target)
        print(f"已同步更新清单：{written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
