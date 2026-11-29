"""球小策 Studio 统一本地标准足球库与云端缓存策略核心模块。

所属：仓库根公共模块（供后端服务、football-data 门面与内置数据源插件共用）。
职责：
1. 统一标准 SQLite（data/football.db，WAL 模式）15 张表结构与幂等初始化；
2. 统一读写 data/config/cache_policy.json（分数据类型 TTL 缓存更新频率 + 订阅预拉取配置）；
3. 提供 Read-Through 缓存读写、标准表幂等 UPSERT（含 full match_pack 拆解落库）与预留批量增量同步接口；
4. 提供缓存统计概览与按类型安全清理（qxc 云端缓存与 local 本地导入严格按 source 隔离，绝不误删用户导入）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

_ROOT = Path(__file__).resolve().parent
_CN_TZ = timezone(timedelta(hours=8))
_FINAL_STATUSES = frozenset({"FT", "AET", "PEN"})
_VALID_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

# 12 类标准化数据缓存配置与开放平台公开点数参考（用于界面展示、默认 TTL 与预算估算）
CACHE_TYPE_SPECS: list[dict[str, Any]] = [
    {
        "key": "finished_fixtures",
        "label": "已完赛赛程与赛果",
        "description": "终场后比分与基础状态基本不变，建议设为永久，仅在必要时手动强刷。",
        "default_minutes": 0,
        "credit_cost": 2,
        "cost_note": "公共日赛程 0 点；单场详情 2 点",
        "tables": ("fixtures",),
    },
    {
        "key": "teams",
        "label": "球队档案与检索",
        "description": "球队中英文名称、所属国家与主场基础档案。",
        "default_minutes": 43200,
        "credit_cost": 2,
        "cost_note": "搜索 0 点（免费）；单队详情 2 点",
        "tables": ("teams",),
    },
    {
        "key": "leagues",
        "label": "联赛档案与检索",
        "description": "联赛/杯赛中英文名与国家归属列表。",
        "default_minutes": 43200,
        "credit_cost": 0,
        "cost_note": "0 点（免费接口）",
        "tables": ("leagues",),
    },
    {
        "key": "standings",
        "label": "联赛积分榜",
        "description": "各联赛当季积分排名与净胜球统计（如可按需改为 5 天）。",
        "default_minutes": 10080,
        "credit_cost": 0,
        "cost_note": "0 点（免费接口）",
        "tables": ("standings",),
    },
    {
        "key": "player_rankings",
        "label": "射手榜与助攻榜",
        "description": "联赛球员进球与助攻榜单。",
        "default_minutes": 10080,
        "credit_cost": 0,
        "cost_note": "0 点（免费接口）",
        "tables": ("player_rankings",),
    },
    {
        "key": "h2h",
        "label": "两队历史交锋",
        "description": "两支球队历史交手汇总与逐场记录。",
        "default_minutes": 10080,
        "credit_cost": 5,
        "cost_note": "5 点/次",
        "tables": ("h2h",),
    },
    {
        "key": "squads",
        "label": "球队大名单",
        "description": "球队当季注册球员阵容快照。",
        "default_minutes": 10080,
        "credit_cost": 3,
        "cost_note": "3 点/队",
        "tables": ("squads",),
    },
    {
        "key": "team_recent",
        "label": "球队近期战绩",
        "description": "球队近 N 场完赛形态与进失球。",
        "default_minutes": 720,
        "credit_cost": 5,
        "cost_note": "5 点/次",
        "tables": (),
    },
    {
        "key": "injuries",
        "label": "球队伤停名单",
        "description": "伤病、停赛与出战存疑快照（通常赛前 24-48 小时更新）。",
        "default_minutes": 720,
        "credit_cost": 5,
        "cost_note": "5 点/队",
        "tables": ("injuries",),
    },
    {
        "key": "upcoming_fixtures",
        "label": "未开赛赛程列表",
        "description": "当日与未来几天的开赛时间与状态列表。",
        "default_minutes": 360,
        "credit_cost": 0,
        "cost_note": "单日 <=60 场 0 点；翻页 2 点",
        "tables": (),
    },
    {
        "key": "match_packs",
        "label": "单场全景数据包",
        "description": "含 xG、伤停、交锋、阵容、市场参考值等赛前完整数据包（完整包才缓存）。",
        "default_minutes": 120,
        "credit_cost": 50,
        "cost_note": "首拉 50 点/场，同日复拉 25 点",
        "tables": ("match_packs",),
    },
    {
        "key": "odds",
        "label": "市场参考值与变动",
        "description": "多机构即时参考值快照与时间序列（临场波动较快）。",
        "default_minutes": 30,
        "credit_cost": 5,
        "cost_note": "5 点/次",
        "tables": ("odds", "odds_movements"),
    },
]

CACHE_TYPE_MAP: dict[str, dict[str, Any]] = {item["key"]: item for item in CACHE_TYPE_SPECS}
DEFAULT_TTL_MINUTES: dict[str, int] = {item["key"]: int(item["default_minutes"]) for item in CACHE_TYPE_SPECS}

# 开放平台公开单价口径（与官网开放平台文档保持一致）
OPEN_PLATFORM_UNIT_PRICES: dict[str, int] = {
    "list_fixtures_public": 0,
    "list_fixtures_paged": 2,
    "get_fixture": 2,
    "search_teams": 0,
    "get_team": 2,
    "search_leagues": 0,
    "get_standings": 0,
    "get_league_topscorers": 0,
    "get_league_topassists": 0,
    "get_team_recent_fixtures": 5,
    "get_h2h": 5,
    "get_team_injuries": 5,
    "get_team_squad": 3,
    "get_fixture_odds": 5,
    "get_odds_movements": 5,
    "get_match_pack_first": 50,
    "get_match_pack_repeat": 25,
    "get_match_pack_daily_cap": 150,
}

# 订阅式定时预拉取默认配置（消费门禁：默认必须关闭）
DEFAULT_PREFETCH_CONFIG: dict[str, Any] = {
    "enabled": False,
    "daily_time": "09:00",
    "jitter_minutes": 10,
    "include_lottery": True,
    "league_ids": [],
    "league_labels": {},
    "fetch_standings": True,
    "fetch_injuries": True,
    "fetch_match_packs": True,
    "prematch_refresh_enabled": False,
    "prematch_lead_hours": 2,
    "daily_credit_limit": 300,
    "max_fixtures_per_run": 15,
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS leagues (
    league_id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'qxc',
    name TEXT,
    name_zh TEXT,
    type TEXT,
    country TEXT,
    season TEXT,
    logo TEXT,
    custom_fields TEXT,
    import_batch_id TEXT,
    fetched_at INTEGER,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS teams (
    team_id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'qxc',
    name TEXT,
    name_zh TEXT,
    code TEXT,
    country TEXT,
    national INTEGER,
    founded INTEGER,
    league_id TEXT,
    venue_name TEXT,
    venue_city TEXT,
    venue_capacity INTEGER,
    xg REAL,
    xga REAL,
    logo TEXT,
    aliases_json TEXT,
    custom_fields TEXT,
    import_batch_id TEXT,
    fetched_at INTEGER,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS fixtures (
    fixture_id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'qxc',
    league_id TEXT,
    league_name TEXT,
    season TEXT,
    round TEXT,
    stage TEXT,
    date TEXT,
    kickoff_ts TEXT,
    referee TEXT,
    venue_name TEXT,
    status TEXT,
    status_short TEXT,
    status_long TEXT,
    status_elapsed INTEGER,
    is_final INTEGER NOT NULL DEFAULT 0,
    home_team_id TEXT,
    home_team_name TEXT,
    home_zh TEXT,
    away_team_id TEXT,
    away_team_name TEXT,
    away_zh TEXT,
    home_goals INTEGER,
    away_goals INTEGER,
    halftime_home INTEGER,
    halftime_away INTEGER,
    fulltime_home INTEGER,
    fulltime_away INTEGER,
    extratime_home INTEGER,
    extratime_away INTEGER,
    penalty_home INTEGER,
    penalty_away INTEGER,
    weather_json TEXT,
    cn_lottery_code TEXT,
    cn_lottery_code_beidan TEXT,
    lottery_type TEXT,
    custom_fields TEXT,
    import_batch_id TEXT,
    fetched_at INTEGER,
    updated_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_fb_fixtures_source_date ON fixtures(source, date);
CREATE INDEX IF NOT EXISTS idx_fb_fixtures_league ON fixtures(league_id, date);
CREATE INDEX IF NOT EXISTS idx_fb_fixtures_teams ON fixtures(home_team_id, away_team_id);

CREATE TABLE IF NOT EXISTS fixture_stats (
    fixture_id TEXT NOT NULL,
    team_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'qxc',
    goals INTEGER,
    xg REAL,
    shots INTEGER,
    possession REAL,
    stats_json TEXT,
    custom_fields TEXT,
    import_batch_id TEXT,
    fetched_at INTEGER,
    updated_at INTEGER,
    PRIMARY KEY (fixture_id, team_id)
);

CREATE TABLE IF NOT EXISTS h2h (
    pair_key TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'qxc',
    team_a_id TEXT NOT NULL,
    team_b_id TEXT NOT NULL,
    summary_json TEXT,
    fixtures_json TEXT,
    seasons_json TEXT,
    fetched_at INTEGER,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS standings (
    league_id TEXT NOT NULL,
    season TEXT NOT NULL DEFAULT '',
    rank INTEGER NOT NULL DEFAULT 0,
    team_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'qxc',
    league_name TEXT,
    team_name TEXT,
    team_logo TEXT,
    points INTEGER,
    matches_played INTEGER,
    wins INTEGER,
    draws INTEGER,
    losses INTEGER,
    goals_for INTEGER,
    goals_against INTEGER,
    goals_diff INTEGER,
    fetched_at INTEGER,
    updated_at INTEGER,
    PRIMARY KEY (league_id, season, team_id)
);
CREATE INDEX IF NOT EXISTS idx_fb_standings_league ON standings(league_id, season);

CREATE TABLE IF NOT EXISTS player_rankings (
    league_id TEXT NOT NULL,
    season TEXT NOT NULL DEFAULT '',
    metric TEXT NOT NULL,
    rank INTEGER NOT NULL DEFAULT 0,
    player_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'qxc',
    league_name TEXT,
    player_name TEXT,
    team_id TEXT,
    team_name TEXT,
    appearances INTEGER,
    minutes INTEGER,
    rating REAL,
    goals INTEGER,
    assists INTEGER,
    penalties INTEGER,
    fetched_at INTEGER,
    updated_at INTEGER,
    PRIMARY KEY (league_id, season, metric, player_id)
);

CREATE TABLE IF NOT EXISTS squads (
    team_id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'qxc',
    found INTEGER NOT NULL DEFAULT 0,
    count INTEGER NOT NULL DEFAULT 0,
    squad_json TEXT,
    note TEXT,
    import_batch_id TEXT,
    fetched_at INTEGER,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS injuries (
    team_id TEXT NOT NULL,
    player_name TEXT NOT NULL,
    snapshot_date TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'qxc',
    injury_type_id TEXT,
    injury_type TEXT,
    expected_return TEXT,
    is_doubtful INTEGER,
    matched INTEGER NOT NULL DEFAULT 1,
    import_batch_id TEXT,
    fetched_at INTEGER,
    updated_at INTEGER,
    PRIMARY KEY (team_id, player_name, snapshot_date)
);

CREATE TABLE IF NOT EXISTS odds (
    fixture_id TEXT NOT NULL,
    bookmaker_name TEXT NOT NULL DEFAULT '',
    market TEXT NOT NULL,
    selection TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'qxc',
    odd_value REAL,
    provider_update_ts TEXT,
    last_update TEXT,
    import_batch_id TEXT,
    fetched_at INTEGER,
    updated_at INTEGER,
    PRIMARY KEY (fixture_id, bookmaker_name, market, selection)
);

CREATE TABLE IF NOT EXISTS odds_movements (
    fixture_id TEXT NOT NULL,
    market_type TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL DEFAULT '',
    change_time TEXT NOT NULL DEFAULT '',
    old_val TEXT,
    new_val TEXT,
    velocity REAL,
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'qxc',
    fetched_at INTEGER,
    updated_at INTEGER,
    PRIMARY KEY (fixture_id, market_type, event_type, change_time, description)
);

CREATE TABLE IF NOT EXISTS match_packs (
    fixture_id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'qxc',
    spec TEXT NOT NULL DEFAULT 'qxc.matchpack.v1',
    is_full_pack INTEGER NOT NULL DEFAULT 0,
    quality TEXT,
    built_at TEXT,
    pack_json TEXT NOT NULL,
    fetched_at INTEGER,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS custom_field_defs (
    key TEXT PRIMARY KEY,
    target_table TEXT NOT NULL DEFAULT 'fixtures',
    label TEXT NOT NULL,
    field_type TEXT NOT NULL DEFAULT 'text',
    unit TEXT NOT NULL DEFAULT '',
    ai_note TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cache_entries (
    cache_key TEXT PRIMARY KEY,
    data_type TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'qxc',
    payload_json TEXT NOT NULL,
    fetched_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL DEFAULT 0,
    is_permanent INTEGER NOT NULL DEFAULT 0,
    hit_count INTEGER NOT NULL DEFAULT 0,
    last_hit_at INTEGER,
    credit_cost INTEGER NOT NULL DEFAULT 0,
    sync_cursor TEXT
);
CREATE INDEX IF NOT EXISTS idx_fb_cache_type_exp ON cache_entries(data_type, expires_at);

CREATE TABLE IF NOT EXISTS import_batches (
    batch_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    format TEXT NOT NULL,
    table_type TEXT,
    size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    inserted INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    skipped_detail TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
"""

_DATA_TABLES = (
    ("leagues", "联赛档案"),
    ("teams", "球队档案"),
    ("fixtures", "赛程与赛果"),
    ("fixture_stats", "单场技术统计"),
    ("h2h", "历史交锋"),
    ("standings", "联赛积分榜"),
    ("player_rankings", "球员榜（射手/助攻）"),
    ("squads", "球队大名单"),
    ("injuries", "伤停名单"),
    ("odds", "市场参考值快照"),
    ("odds_movements", "市场参考值走势"),
    ("match_packs", "单场全景数据包"),
)


def data_root() -> Path:
    """返回当前生效的数据根目录（优先读 QXC_DATA_DIR，否则回退仓库 data/）。"""
    override = (os.environ.get("QXC_DATA_DIR") or "").strip()
    return Path(override).expanduser() if override else (_ROOT / "data")


def football_db_path() -> Path:
    """统一标准足球库路径：`<数据根>/football.db`。"""
    return data_root() / "football.db"


def cache_policy_path() -> Path:
    """缓存更新频率与订阅预拉取配置文件路径：`<数据根>/config/cache_policy.json`。"""
    return data_root() / "config" / "cache_policy.json"


def _now() -> int:
    """当前 Unix 秒级时间戳。"""
    return int(time.time())


def _connect() -> sqlite3.Connection:
    """打开统一标准足球库连接（关闭信任 schema + WAL + busy_timeout）。"""
    db_file = football_db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """统一标准足球库事务上下文（自动提交/回滚并关闭连接）。"""
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_migrations(conn: sqlite3.Connection) -> None:
    """幂等补齐增量列（兼容旧版候选库中 squads 缺少 import_batch_id 列）。"""
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(squads)").fetchall()}
    if cols and "import_batch_id" not in cols:
        conn.execute("ALTER TABLE squads ADD COLUMN import_batch_id TEXT")


def init_football_db() -> Path:
    """幂等初始化统一标准足球库 15 张表与索引，返回库文件路径。"""
    with db() as conn:
        conn.executescript(_SCHEMA_SQL)
        _ensure_migrations(conn)
    return football_db_path()


def _ensure_ready(conn: sqlite3.Connection) -> None:
    """轻量检查核心表存在性；缺失时自动补全并执行列迁移。"""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cache_entries'"
    ).fetchone()
    if row is None:
        conn.executescript(_SCHEMA_SQL)
    _ensure_migrations(conn)


def load_policy() -> dict[str, Any]:
    """读取并规范化缓存更新频率与订阅预拉取配置（缺失/损坏安全回退默认值）。"""
    ttls = dict(DEFAULT_TTL_MINUTES)
    prefetch = dict(DEFAULT_PREFETCH_CONFIG)
    prefetch["league_ids"] = []
    prefetch["league_labels"] = {}
    path = cache_policy_path()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if isinstance(raw, dict):
            raw_ttls = raw.get("ttl_minutes")
            if isinstance(raw_ttls, dict):
                for key, default_val in DEFAULT_TTL_MINUTES.items():
                    val = raw_ttls.get(key)
                    if isinstance(val, int) and not isinstance(val, bool) and 0 <= val <= 525600:
                        ttls[key] = val
                    else:
                        ttls[key] = default_val
            raw_pre = raw.get("prefetch")
            if isinstance(raw_pre, dict):
                if "enabled" in raw_pre:
                    prefetch["enabled"] = bool(raw_pre["enabled"])
                dt = str(raw_pre.get("daily_time") or "").strip()
                if _VALID_TIME_RE.fullmatch(dt):
                    prefetch["daily_time"] = dt
                if isinstance(raw_pre.get("jitter_minutes"), int) and not isinstance(raw_pre.get("jitter_minutes"), bool):
                    prefetch["jitter_minutes"] = max(0, min(int(raw_pre["jitter_minutes"]), 60))
                if "include_lottery" in raw_pre:
                    prefetch["include_lottery"] = bool(raw_pre["include_lottery"])
                if isinstance(raw_pre.get("league_ids"), list):
                    cleaned = [str(x).strip() for x in raw_pre["league_ids"] if str(x or "").strip()]
                    prefetch["league_ids"] = list(dict.fromkeys(cleaned))[:50]
                if isinstance(raw_pre.get("league_labels"), dict):
                    prefetch["league_labels"] = {
                        str(k).strip(): str(v).strip()
                        for k, v in raw_pre["league_labels"].items()
                        if str(k or "").strip() and str(v or "").strip()
                    }
                for bkey in ("fetch_standings", "fetch_injuries", "fetch_match_packs", "prematch_refresh_enabled"):
                    if bkey in raw_pre:
                        prefetch[bkey] = bool(raw_pre[bkey])
                if isinstance(raw_pre.get("prematch_lead_hours"), int) and not isinstance(raw_pre.get("prematch_lead_hours"), bool):
                    prefetch["prematch_lead_hours"] = max(1, min(int(raw_pre["prematch_lead_hours"]), 12))
                if isinstance(raw_pre.get("daily_credit_limit"), int) and not isinstance(raw_pre.get("daily_credit_limit"), bool):
                    prefetch["daily_credit_limit"] = max(0, min(int(raw_pre["daily_credit_limit"]), 50000))
                if isinstance(raw_pre.get("max_fixtures_per_run"), int) and not isinstance(raw_pre.get("max_fixtures_per_run"), bool):
                    prefetch["max_fixtures_per_run"] = max(1, min(int(raw_pre["max_fixtures_per_run"]), 60))
    return {
        "ttl_minutes": ttls,
        "prefetch": prefetch,
    }


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """原子写入 JSON 配置文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_policy(
    *,
    ttl_minutes: dict[str, Any] | None = None,
    prefetch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """校验并保存缓存更新频率与订阅预拉取配置；修改 TTL 时同步重算既有缓存过期时间。"""
    current = load_policy()
    ttls = dict(current["ttl_minutes"])
    pre = dict(current["prefetch"])
    changed_types: list[str] = []

    if ttl_minutes is not None:
        if not isinstance(ttl_minutes, dict):
            raise ValueError("ttl_minutes 必须是字典")
        for key, raw_val in ttl_minutes.items():
            if key not in CACHE_TYPE_MAP:
                raise ValueError(f"未知数据类型：{key}")
            if isinstance(raw_val, bool) or not isinstance(raw_val, int):
                raise ValueError(f"{CACHE_TYPE_MAP[key]['label']} 的缓存分钟数必须是整数")
            if raw_val < 0 or raw_val > 525600:
                raise ValueError(f"{CACHE_TYPE_MAP[key]['label']} 的缓存时间必须在 0～525600 分钟之间")
            if ttls.get(key) != raw_val:
                changed_types.append(key)
            ttls[key] = int(raw_val)

    if prefetch is not None:
        if not isinstance(prefetch, dict):
            raise ValueError("prefetch 必须是字典")
        if "enabled" in prefetch:
            pre["enabled"] = bool(prefetch["enabled"])
        if "daily_time" in prefetch:
            dt = str(prefetch["daily_time"] or "").strip()
            if not _VALID_TIME_RE.fullmatch(dt):
                raise ValueError("每日预拉取时间必须为 HH:MM（例如 09:00）")
            pre["daily_time"] = dt
        if "jitter_minutes" in prefetch:
            jv = prefetch["jitter_minutes"]
            if isinstance(jv, bool) or not isinstance(jv, int) or not (0 <= jv <= 60):
                raise ValueError("防惊群抖动分钟数必须在 0～60 之间")
            pre["jitter_minutes"] = int(jv)
        if "include_lottery" in prefetch:
            pre["include_lottery"] = bool(prefetch["include_lottery"])
        if "league_ids" in prefetch:
            lids = prefetch["league_ids"]
            if not isinstance(lids, list):
                raise ValueError("league_ids 必须是数组")
            cleaned = [str(x).strip() for x in lids if str(x or "").strip()]
            pre["league_ids"] = list(dict.fromkeys(cleaned))[:50]
        if "league_labels" in prefetch and isinstance(prefetch["league_labels"], dict):
            pre["league_labels"] = {
                str(k).strip(): str(v).strip()
                for k, v in prefetch["league_labels"].items()
                if str(k or "").strip() and str(v or "").strip()
            }
        for bkey in ("fetch_standings", "fetch_injuries", "fetch_match_packs", "prematch_refresh_enabled"):
            if bkey in prefetch:
                pre[bkey] = bool(prefetch[bkey])
        if "prematch_lead_hours" in prefetch:
            lh = prefetch["prematch_lead_hours"]
            if isinstance(lh, bool) or not isinstance(lh, int) or not (1 <= lh <= 12):
                raise ValueError("赛前临场补拉提前小时数必须在 1～12 之间")
            pre["prematch_lead_hours"] = int(lh)
        if "daily_credit_limit" in prefetch:
            lim = prefetch["daily_credit_limit"]
            if isinstance(lim, bool) or not isinstance(lim, int) or not (0 <= lim <= 50000):
                raise ValueError("每日点数上限必须在 0～50000 之间")
            pre["daily_credit_limit"] = int(lim)
        if "max_fixtures_per_run" in prefetch:
            mx = prefetch["max_fixtures_per_run"]
            if isinstance(mx, bool) or not isinstance(mx, int) or not (1 <= mx <= 60):
                raise ValueError("单次最多预拉取场次必须在 1～60 之间")
            pre["max_fixtures_per_run"] = int(mx)

    merged = {"ttl_minutes": ttls, "prefetch": pre}
    _atomic_write_json(cache_policy_path(), merged)

    if changed_types:
        with db() as conn:
            _ensure_ready(conn)
            for dtype in changed_types:
                minutes = ttls[dtype]
                if minutes <= 0:
                    conn.execute(
                        "UPDATE cache_entries SET is_permanent = 1, expires_at = 0 WHERE data_type = ?",
                        (dtype,),
                    )
                else:
                    sec = minutes * 60
                    conn.execute(
                        "UPDATE cache_entries SET is_permanent = 0, expires_at = fetched_at + ?"
                        " WHERE data_type = ?",
                        (sec, dtype),
                    )
    return merged


def ttl_seconds_for(data_type: str) -> int:
    """返回指定数据类型当前生效的缓存秒数（0 表示永久有效）。"""
    policy = load_policy()
    minutes = int((policy.get("ttl_minutes") or {}).get(data_type, DEFAULT_TTL_MINUTES.get(data_type, 60)))
    return max(0, minutes) * 60


def get_cache(cache_key: str, now_ts: int | None = None) -> dict[str, Any] | None:
    """从 cache_entries 命中有效缓存并自增 hit_count；过期或不存在返回 None。"""
    now = _now() if now_ts is None else int(now_ts)
    with db() as conn:
        _ensure_ready(conn)
        row = conn.execute(
            "SELECT cache_key, data_type, source, payload_json, fetched_at, expires_at,"
            " is_permanent, hit_count, credit_cost, sync_cursor"
            " FROM cache_entries WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if row is None:
            return None
        is_perm = bool(row["is_permanent"])
        exp = int(row["expires_at"] or 0)
        if not is_perm and exp <= now:
            return None
        try:
            payload = json.loads(row["payload_json"])
        except (ValueError, TypeError):
            return None
        new_hits = int(row["hit_count"] or 0) + 1
        conn.execute(
            "UPDATE cache_entries SET hit_count = ?, last_hit_at = ? WHERE cache_key = ?",
            (new_hits, now, cache_key),
        )
        return {
            "cache_key": row["cache_key"],
            "data_type": row["data_type"],
            "source": row["source"],
            "payload": payload,
            "fetched_at": int(row["fetched_at"] or 0),
            "expires_at": exp,
            "is_permanent": is_perm,
            "hit_count": new_hits,
            "credit_cost": int(row["credit_cost"] or 0),
            "sync_cursor": row["sync_cursor"],
        }


def set_cache(
    cache_key: str,
    data_type: str,
    source: str,
    payload: Any,
    *,
    credit_cost: int = 0,
    force_permanent: bool = False,
    sync_cursor: str | None = None,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """将请求结果写入 cache_entries（按配置 TTL 计算 expires_at）。"""
    now = _now() if now_ts is None else int(now_ts)
    ttl_sec = 0 if force_permanent else ttl_seconds_for(data_type)
    is_perm = 1 if ttl_sec <= 0 else 0
    expires_at = 0 if is_perm else (now + ttl_sec)
    raw = json.dumps(payload, ensure_ascii=False)
    with db() as conn:
        _ensure_ready(conn)
        conn.execute(
            """
            INSERT INTO cache_entries (
                cache_key, data_type, source, payload_json, fetched_at,
                expires_at, is_permanent, hit_count, last_hit_at, credit_cost, sync_cursor
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                data_type = excluded.data_type,
                source = excluded.source,
                payload_json = excluded.payload_json,
                fetched_at = excluded.fetched_at,
                expires_at = excluded.expires_at,
                is_permanent = excluded.is_permanent,
                credit_cost = excluded.credit_cost,
                sync_cursor = COALESCE(excluded.sync_cursor, cache_entries.sync_cursor)
            """,
            (cache_key, data_type, source, raw, now, expires_at, is_perm, int(credit_cost or 0), sync_cursor),
        )
    return {
        "cache_key": cache_key,
        "data_type": data_type,
        "fetched_at": now,
        "expires_at": expires_at,
        "is_permanent": bool(is_perm),
    }


def _to_text(val: Any) -> str | None:
    if val is None:
        return None
    text = str(val).strip()
    return text or None


def _to_json(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False)


def _from_json(raw: Any, default: Any = None) -> Any:
    """安全解析 JSON 文本（空值、非字符串或格式损坏时返回 default）。"""
    if raw is None:
        return default
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def _upsert_teams_conn(conn: sqlite3.Connection, rows: list[dict[str, Any]], source: str, now: int) -> int:
    count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        tid = _to_text(row.get("team_id"))
        if not tid:
            continue
        aliases = row.get("aliases") if "aliases" in row else row.get("aliases_json")
        conn.execute(
            """
            INSERT INTO teams (
                team_id, source, name, name_zh, code, country, national, founded, league_id,
                venue_name, venue_city, venue_capacity, xg, xga, logo, aliases_json, custom_fields,
                fetched_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(team_id) DO UPDATE SET
                name = COALESCE(excluded.name, teams.name),
                name_zh = COALESCE(excluded.name_zh, teams.name_zh),
                code = COALESCE(excluded.code, teams.code),
                country = COALESCE(excluded.country, teams.country),
                national = COALESCE(excluded.national, teams.national),
                founded = COALESCE(excluded.founded, teams.founded),
                league_id = COALESCE(excluded.league_id, teams.league_id),
                venue_name = COALESCE(excluded.venue_name, teams.venue_name),
                venue_city = COALESCE(excluded.venue_city, teams.venue_city),
                venue_capacity = COALESCE(excluded.venue_capacity, teams.venue_capacity),
                xg = COALESCE(excluded.xg, teams.xg),
                xga = COALESCE(excluded.xga, teams.xga),
                logo = COALESCE(excluded.logo, teams.logo),
                aliases_json = COALESCE(excluded.aliases_json, teams.aliases_json),
                custom_fields = COALESCE(excluded.custom_fields, teams.custom_fields),
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE teams.source = excluded.source
            """,
            (
                tid,
                source,
                row.get("name"),
                row.get("name_zh"),
                row.get("code"),
                row.get("country"),
                int(bool(row["national"])) if row.get("national") is not None else None,
                row.get("founded"),
                _to_text(row.get("league_id")),
                row.get("venue_name"),
                row.get("venue_city"),
                row.get("venue_capacity"),
                row.get("xg"),
                row.get("xga"),
                row.get("logo"),
                _to_json(aliases),
                _to_json(row.get("custom_fields")),
                now,
                now,
            ),
        )
        count += 1
    return count


def upsert_teams(rows: list[dict[str, Any]], source: str = "qxc") -> int:
    """幂等写入球队标准表（只更新同 source 记录）。"""
    if not rows:
        return 0
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        return _upsert_teams_conn(conn, rows, source, now)


def _upsert_leagues_conn(conn: sqlite3.Connection, rows: list[dict[str, Any]], source: str, now: int) -> int:
    count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        lid = _to_text(row.get("league_id"))
        if not lid:
            continue
        conn.execute(
            """
            INSERT INTO leagues (
                league_id, source, name, name_zh, type, country, season, logo, custom_fields,
                fetched_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(league_id) DO UPDATE SET
                name = COALESCE(excluded.name, leagues.name),
                name_zh = COALESCE(excluded.name_zh, leagues.name_zh),
                type = COALESCE(excluded.type, leagues.type),
                country = COALESCE(excluded.country, leagues.country),
                season = COALESCE(excluded.season, leagues.season),
                logo = COALESCE(excluded.logo, leagues.logo),
                custom_fields = COALESCE(excluded.custom_fields, leagues.custom_fields),
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE leagues.source = excluded.source
            """,
            (
                lid,
                source,
                row.get("name"),
                row.get("name_zh"),
                row.get("type"),
                row.get("country"),
                _to_text(row.get("season")),
                row.get("logo"),
                _to_json(row.get("custom_fields")),
                now,
                now,
            ),
        )
        count += 1
    return count


def upsert_leagues(rows: list[dict[str, Any]], source: str = "qxc") -> int:
    """幂等写入联赛标准表（只更新同 source 记录）。"""
    if not rows:
        return 0
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        return _upsert_leagues_conn(conn, rows, source, now)


def _upsert_fixtures_conn(conn: sqlite3.Connection, rows: list[dict[str, Any]], source: str, now: int) -> int:
    count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        fid = _to_text(row.get("fixture_id"))
        if not fid:
            continue
        status_short = str(row.get("status_short") or "").strip().upper() or None
        status = row.get("status")
        is_final = 1 if (status_short in _FINAL_STATUSES or str(status or "").lower() == "finished") else 0
        raw_date = _to_text(row.get("date"))
        date_day = raw_date[:10] if raw_date and len(raw_date) >= 10 else raw_date
        kickoff_ts = _to_text(row.get("kickoff_ts") or raw_date)
        conn.execute(
            """
            INSERT INTO fixtures (
                fixture_id, source, league_id, league_name, season, round, stage, date, kickoff_ts,
                referee, venue_name, status, status_short, status_long, status_elapsed, is_final,
                home_team_id, home_team_name, home_zh, away_team_id, away_team_name, away_zh,
                home_goals, away_goals, halftime_home, halftime_away, fulltime_home, fulltime_away,
                extratime_home, extratime_away, penalty_home, penalty_away,
                weather_json, cn_lottery_code, cn_lottery_code_beidan, lottery_type, custom_fields,
                fetched_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fixture_id) DO UPDATE SET
                league_id = COALESCE(excluded.league_id, fixtures.league_id),
                league_name = COALESCE(excluded.league_name, fixtures.league_name),
                season = COALESCE(excluded.season, fixtures.season),
                round = COALESCE(excluded.round, fixtures.round),
                stage = COALESCE(excluded.stage, fixtures.stage),
                date = COALESCE(excluded.date, fixtures.date),
                kickoff_ts = COALESCE(excluded.kickoff_ts, fixtures.kickoff_ts),
                referee = COALESCE(excluded.referee, fixtures.referee),
                venue_name = COALESCE(excluded.venue_name, fixtures.venue_name),
                status = COALESCE(excluded.status, fixtures.status),
                status_short = COALESCE(excluded.status_short, fixtures.status_short),
                status_long = COALESCE(excluded.status_long, fixtures.status_long),
                status_elapsed = COALESCE(excluded.status_elapsed, fixtures.status_elapsed),
                is_final = MAX(fixtures.is_final, excluded.is_final),
                home_team_id = COALESCE(excluded.home_team_id, fixtures.home_team_id),
                home_team_name = COALESCE(excluded.home_team_name, fixtures.home_team_name),
                home_zh = COALESCE(excluded.home_zh, fixtures.home_zh),
                away_team_id = COALESCE(excluded.away_team_id, fixtures.away_team_id),
                away_team_name = COALESCE(excluded.away_team_name, fixtures.away_team_name),
                away_zh = COALESCE(excluded.away_zh, fixtures.away_zh),
                home_goals = COALESCE(excluded.home_goals, fixtures.home_goals),
                away_goals = COALESCE(excluded.away_goals, fixtures.away_goals),
                halftime_home = COALESCE(excluded.halftime_home, fixtures.halftime_home),
                halftime_away = COALESCE(excluded.halftime_away, fixtures.halftime_away),
                fulltime_home = COALESCE(excluded.fulltime_home, fixtures.fulltime_home),
                fulltime_away = COALESCE(excluded.fulltime_away, fixtures.fulltime_away),
                extratime_home = COALESCE(excluded.extratime_home, fixtures.extratime_home),
                extratime_away = COALESCE(excluded.extratime_away, fixtures.extratime_away),
                penalty_home = COALESCE(excluded.penalty_home, fixtures.penalty_home),
                penalty_away = COALESCE(excluded.penalty_away, fixtures.penalty_away),
                weather_json = COALESCE(excluded.weather_json, fixtures.weather_json),
                cn_lottery_code = COALESCE(excluded.cn_lottery_code, fixtures.cn_lottery_code),
                cn_lottery_code_beidan = COALESCE(excluded.cn_lottery_code_beidan, fixtures.cn_lottery_code_beidan),
                lottery_type = COALESCE(excluded.lottery_type, fixtures.lottery_type),
                custom_fields = COALESCE(excluded.custom_fields, fixtures.custom_fields),
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE fixtures.source = excluded.source
            """,
            (
                fid,
                source,
                _to_text(row.get("league_id")),
                row.get("league_name") or row.get("league_zh"),
                _to_text(row.get("season")),
                _to_text(row.get("round")),
                _to_text(row.get("stage")),
                date_day,
                kickoff_ts,
                row.get("referee"),
                row.get("venue_name"),
                status,
                status_short,
                row.get("status_long"),
                row.get("status_elapsed"),
                is_final,
                _to_text(row.get("home_team_id")),
                row.get("home_team_name") or row.get("home_name"),
                row.get("home_zh"),
                _to_text(row.get("away_team_id")),
                row.get("away_team_name") or row.get("away_name"),
                row.get("away_zh"),
                row.get("home_goals"),
                row.get("away_goals"),
                row.get("halftime_home"),
                row.get("halftime_away"),
                row.get("fulltime_home"),
                row.get("fulltime_away"),
                row.get("extratime_home"),
                row.get("extratime_away"),
                row.get("penalty_home"),
                row.get("penalty_away"),
                _to_json(row.get("weather_json")),
                row.get("cn_lottery_code"),
                row.get("cn_lottery_code_beidan"),
                row.get("lottery_type"),
                _to_json(row.get("custom_fields")),
                now,
                now,
            ),
        )
        count += 1
    return count


def upsert_fixtures(rows: list[dict[str, Any]], source: str = "qxc") -> int:
    """幂等写入赛程标准表（只更新同 source 记录）。"""
    if not rows:
        return 0
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        return _upsert_fixtures_conn(conn, rows, source, now)


def upsert_standings(
    league_id: str,
    season: str | None,
    league_name: str | None,
    rows: list[dict[str, Any]],
    source: str = "qxc",
) -> int:
    """幂等写入联赛积分榜（整赛季覆盖刷新同 league_id/season/source）。"""
    lid = _to_text(league_id)
    if not lid or not rows:
        return 0
    season_key = str(season or "").strip()
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        conn.execute(
            "DELETE FROM standings WHERE league_id = ? AND season = ? AND source = ?",
            (lid, season_key, source),
        )
        count = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            tid = _to_text(row.get("team_id"))
            if not tid:
                continue
            conn.execute(
                """
                INSERT INTO standings (
                    league_id, season, rank, team_id, source, league_name, team_name, team_logo,
                    points, matches_played, wins, draws, losses, goals_for, goals_against, goals_diff,
                    fetched_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(league_id, season, team_id) DO UPDATE SET
                    rank = excluded.rank,
                    league_name = excluded.league_name,
                    team_name = excluded.team_name,
                    team_logo = excluded.team_logo,
                    points = excluded.points,
                    matches_played = excluded.matches_played,
                    wins = excluded.wins,
                    draws = excluded.draws,
                    losses = excluded.losses,
                    goals_for = excluded.goals_for,
                    goals_against = excluded.goals_against,
                    goals_diff = excluded.goals_diff,
                    fetched_at = excluded.fetched_at,
                    updated_at = excluded.updated_at
                WHERE standings.source = excluded.source
                """,
                (
                    lid,
                    season_key,
                    int(row.get("rank") or 0),
                    tid,
                    source,
                    league_name,
                    row.get("team_name"),
                    row.get("team_logo"),
                    row.get("points"),
                    row.get("matches_played"),
                    row.get("wins"),
                    row.get("draws"),
                    row.get("losses"),
                    row.get("goals_for"),
                    row.get("goals_against"),
                    row.get("goals_diff"),
                    now,
                    now,
                ),
            )
            count += 1
        return count


def upsert_player_rankings(
    league_id: str,
    season: str | None,
    metric: str,
    league_name: str | None,
    rows: list[dict[str, Any]],
    source: str = "qxc",
) -> int:
    """幂等写入射手榜/助攻榜标准表。"""
    lid = _to_text(league_id)
    if not lid or not rows:
        return 0
    season_key = str(season or "").strip()
    metric_key = str(metric or "goals").strip()
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        conn.execute(
            "DELETE FROM player_rankings WHERE league_id = ? AND season = ? AND metric = ? AND source = ?",
            (lid, season_key, metric_key, source),
        )
        count = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            pid = _to_text(row.get("player_id")) or f"rank:{row.get('rank') or count}"
            conn.execute(
                """
                INSERT INTO player_rankings (
                    league_id, season, metric, rank, player_id, source, league_name,
                    player_name, team_id, team_name, appearances, minutes, rating,
                    goals, assists, penalties, fetched_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(league_id, season, metric, player_id) DO UPDATE SET
                    rank = excluded.rank,
                    league_name = excluded.league_name,
                    player_name = excluded.player_name,
                    team_id = excluded.team_id,
                    team_name = excluded.team_name,
                    appearances = excluded.appearances,
                    minutes = excluded.minutes,
                    rating = excluded.rating,
                    goals = excluded.goals,
                    assists = excluded.assists,
                    penalties = excluded.penalties,
                    fetched_at = excluded.fetched_at,
                    updated_at = excluded.updated_at
                WHERE player_rankings.source = excluded.source
                """,
                (
                    lid,
                    season_key,
                    metric_key,
                    int(row.get("rank") or 0),
                    pid,
                    source,
                    league_name,
                    row.get("player_name"),
                    _to_text(row.get("team_id")),
                    row.get("team_name"),
                    row.get("appearances"),
                    row.get("minutes"),
                    row.get("rating"),
                    row.get("goals"),
                    row.get("assists"),
                    row.get("penalties"),
                    now,
                    now,
                ),
            )
            count += 1
        return count


def upsert_h2h(team_a_id: str, team_b_id: str, payload: dict[str, Any], source: str = "qxc") -> int:
    """幂等写入两队历史交锋记录。"""
    a = _to_text(team_a_id)
    b = _to_text(team_b_id)
    if not a or not b or not isinstance(payload, dict):
        return 0
    lo, hi = (a, b) if a <= b else (b, a)
    pair_key = f"{source}:{lo}:{hi}"
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        conn.execute(
            """
            INSERT INTO h2h (pair_key, source, team_a_id, team_b_id, summary_json, fixtures_json, seasons_json, fetched_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(pair_key) DO UPDATE SET
                summary_json = excluded.summary_json,
                fixtures_json = excluded.fixtures_json,
                seasons_json = excluded.seasons_json,
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE h2h.source = excluded.source
            """,
            (
                pair_key,
                source,
                a,
                b,
                _to_json(payload.get("summary")),
                _to_json(payload.get("fixtures")),
                _to_json(payload.get("seasons")),
                now,
                now,
            ),
        )
        if isinstance(payload.get("fixtures"), list):
            _upsert_fixtures_conn(conn, payload["fixtures"], source, now)
    return 1


def upsert_squad(
    team_id: str,
    payload: dict[str, Any],
    source: str = "qxc",
    import_batch_id: str | None = None,
) -> int:
    """幂等写入球队阵容大名单。"""
    tid = _to_text(team_id)
    if not tid or not isinstance(payload, dict):
        return 0
    now = _now()
    bid = str(import_batch_id).strip() if import_batch_id is not None and str(import_batch_id).strip() else None
    with db() as conn:
        _ensure_ready(conn)
        conn.execute(
            """
            INSERT INTO squads (team_id, source, found, count, squad_json, note, import_batch_id, fetched_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(team_id) DO UPDATE SET
                found = excluded.found,
                count = excluded.count,
                squad_json = excluded.squad_json,
                note = excluded.note,
                import_batch_id = COALESCE(excluded.import_batch_id, squads.import_batch_id),
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE squads.source = excluded.source
            """,
            (
                tid,
                source,
                1 if payload.get("found") else 0,
                int(payload.get("count") or 0),
                _to_json(payload.get("players") or []),
                payload.get("note"),
                bid,
                now,
                now,
            ),
        )
    return 1


def _upsert_injuries_conn(
    conn: sqlite3.Connection,
    team_id: str,
    payload: dict[str, Any],
    source: str,
    now: int,
) -> int:
    tid = _to_text(team_id)
    if not tid or not isinstance(payload, dict):
        return 0
    sync_date = str(payload.get("sync_date") or datetime.now(_CN_TZ).strftime("%Y-%m-%d")).strip()
    rows = payload.get("injuries") or []
    conn.execute(
        "DELETE FROM injuries WHERE team_id = ? AND snapshot_date = ? AND source = ?",
        (tid, sync_date, source),
    )
    count = 0
    matched = 1 if payload.get("matched", True) else 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        pname = _to_text(row.get("player_name"))
        if not pname:
            continue
        conn.execute(
            """
            INSERT INTO injuries (
                team_id, player_name, snapshot_date, source, injury_type_id, injury_type,
                expected_return, is_doubtful, matched, fetched_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(team_id, player_name, snapshot_date) DO UPDATE SET
                injury_type_id = excluded.injury_type_id,
                injury_type = excluded.injury_type,
                expected_return = excluded.expected_return,
                is_doubtful = excluded.is_doubtful,
                matched = excluded.matched,
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE injuries.source = excluded.source
            """,
            (
                tid,
                pname,
                sync_date,
                source,
                _to_text(row.get("injury_type_id")),
                _to_text(row.get("injury_type")),
                _to_text(row.get("expected_return")),
                int(bool(row["is_doubtful"])) if row.get("is_doubtful") is not None else None,
                matched,
                now,
                now,
            ),
        )
        count += 1
    return count


def upsert_injuries(team_id: str, payload: dict[str, Any], source: str = "qxc") -> int:
    """幂等写入球队伤停名单快照。"""
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        return _upsert_injuries_conn(conn, team_id, payload, source, now)


def _upsert_odds_conn(
    conn: sqlite3.Connection,
    fixture_id: str,
    rows: list[dict[str, Any]],
    source: str,
    now: int,
    import_batch_id: str | None = None,
) -> int:
    fid = _to_text(fixture_id)
    if not fid or not rows:
        return 0
    bid = str(import_batch_id).strip() if import_batch_id is not None and str(import_batch_id).strip() else None
    count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        market = _to_text(row.get("market") or row.get("group"))
        selection = _to_text(row.get("selection") or row.get("option"))
        val = row.get("odd_value") if "odd_value" in row else row.get("value")
        if not market or not selection:
            continue
        bookmaker = str(row.get("bookmaker_name") or row.get("bookmaker") or "").strip()
        conn.execute(
            """
            INSERT INTO odds (
                fixture_id, bookmaker_name, market, selection, source, odd_value,
                provider_update_ts, last_update, import_batch_id, fetched_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fixture_id, bookmaker_name, market, selection) DO UPDATE SET
                odd_value = excluded.odd_value,
                provider_update_ts = COALESCE(excluded.provider_update_ts, odds.provider_update_ts),
                last_update = COALESCE(excluded.last_update, odds.last_update),
                import_batch_id = COALESCE(excluded.import_batch_id, odds.import_batch_id),
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE odds.source = excluded.source
            """,
            (
                fid,
                bookmaker,
                market,
                selection,
                source,
                float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None,
                _to_text(row.get("provider_update_ts") or row.get("updated")),
                _to_text(row.get("last_update") or row.get("updated")),
                bid,
                now,
                now,
            ),
        )
        count += 1
    return count


def upsert_odds(fixture_id: str, rows: list[dict[str, Any]], source: str = "qxc") -> int:
    """幂等写入单场市场参考值快照。"""
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        return _upsert_odds_conn(conn, fixture_id, rows, source, now)


def _upsert_odds_movements_conn(
    conn: sqlite3.Connection,
    fixture_id: str,
    rows: list[dict[str, Any]],
    source: str,
    now: int,
) -> int:
    fid = _to_text(fixture_id)
    if not fid or not rows:
        return 0
    count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        mtype = str(row.get("market_type") or "").strip()
        etype = str(row.get("event_type") or "").strip()
        ctime = str(row.get("change_time") or "").strip()
        desc = str(row.get("description") or "").strip()
        conn.execute(
            """
            INSERT INTO odds_movements (
                fixture_id, market_type, event_type, change_time, old_val, new_val,
                velocity, description, source, fetched_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fixture_id, market_type, event_type, change_time, description) DO UPDATE SET
                old_val = excluded.old_val,
                new_val = excluded.new_val,
                velocity = excluded.velocity,
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE odds_movements.source = excluded.source
            """,
            (
                fid,
                mtype,
                etype,
                ctime,
                _to_text(row.get("old_val") if "old_val" in row else row.get("old_value")),
                _to_text(row.get("new_val") if "new_val" in row else row.get("new_value")),
                row.get("velocity"),
                desc,
                source,
                now,
                now,
            ),
        )
        count += 1
    return count


def upsert_odds_movements(fixture_id: str, rows: list[dict[str, Any]], source: str = "qxc") -> int:
    """幂等写入单场市场参考值变动序列。"""
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        return _upsert_odds_movements_conn(conn, fixture_id, rows, source, now)


def upsert_match_pack(fixture_id: str, pack: dict[str, Any], source: str = "qxc") -> int:
    """幂等写入单场全景数据包；仅在 is_full_pack=True 时同时拆解赛程、伤停与指数进标准表。"""
    fid = _to_text(fixture_id or (pack or {}).get("fixture_id"))
    if not fid or not isinstance(pack, dict):
        return 0
    pmeta = pack.get("pack_meta") or {}
    is_full = bool(pmeta.get("is_full_pack"))
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        conn.execute(
            """
            INSERT INTO match_packs (
                fixture_id, source, spec, is_full_pack, quality, built_at, pack_json, fetched_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fixture_id) DO UPDATE SET
                spec = excluded.spec,
                is_full_pack = excluded.is_full_pack,
                quality = excluded.quality,
                built_at = excluded.built_at,
                pack_json = excluded.pack_json,
                fetched_at = excluded.fetched_at,
                updated_at = excluded.updated_at
            WHERE match_packs.source = excluded.source
            """,
            (
                fid,
                source,
                str(pmeta.get("spec") or "qxc.matchpack.v1"),
                1 if is_full else 0,
                "complete" if is_full else "degraded",
                _to_text(pmeta.get("built_at")),
                json.dumps(pack, ensure_ascii=False),
                now,
                now,
            ),
        )
        if is_full:
            # 顺带拆解赛程、主客队基础信息、伤停与市场参考值进标准表
            kickoff = _to_text(pack.get("kickoff"))
            _upsert_fixtures_conn(
                conn,
                [
                    {
                        "fixture_id": fid,
                        "league_id": pack.get("league_id"),
                        "league_name": pack.get("league_name"),
                        "season": pack.get("season_year"),
                        "round": pack.get("round"),
                        "date": kickoff,
                        "kickoff_ts": kickoff,
                        "venue_name": pack.get("venue_name"),
                        "referee": pack.get("referee"),
                        "home_team_id": pack.get("home_team_id"),
                        "home_team_name": pack.get("home_name"),
                        "away_team_id": pack.get("away_team_id"),
                        "away_team_name": pack.get("away_name"),
                        "cn_lottery_code": pack.get("lottery_id"),
                    }
                ],
                source,
                now,
            )
            for side_id, side_inj in (
                (pack.get("home_team_id"), pack.get("home_injuries")),
                (pack.get("away_team_id"), pack.get("away_injuries")),
            ):
                if side_id and isinstance(side_inj, list):
                    _upsert_injuries_conn(
                        conn,
                        str(side_id),
                        {"matched": True, "injuries": side_inj},
                        source,
                        now,
                    )
            mf = pack.get("market_fluctuation")
            if isinstance(mf, dict):
                ref_rows = mf.get("reference")
                if isinstance(ref_rows, list) and ref_rows:
                    _upsert_odds_conn(conn, fid, ref_rows, source, now)
                mv_rows = mf.get("movements")
                if isinstance(mv_rows, list) and mv_rows:
                    _upsert_odds_movements_conn(conn, fid, mv_rows, source, now)
    return 1


def bulk_upsert_sync_bundle(bundle: dict[str, Any], source: str = "qxc") -> dict[str, Any]:
    """预留接口：承接未来开放平台全量/增量打包同步下发的数据包并原子落库。"""
    if not isinstance(bundle, dict):
        return {"cursor": None, "counts": {}}
    now = _now()
    counts: dict[str, int] = {}
    with db() as conn:
        _ensure_ready(conn)
        if isinstance(bundle.get("leagues"), list):
            counts["leagues"] = _upsert_leagues_conn(conn, bundle["leagues"], source, now)
        if isinstance(bundle.get("teams"), list):
            counts["teams"] = _upsert_teams_conn(conn, bundle["teams"], source, now)
        if isinstance(bundle.get("fixtures"), list):
            counts["fixtures"] = _upsert_fixtures_conn(conn, bundle["fixtures"], source, now)
    return {"cursor": bundle.get("sync_cursor"), "counts": counts}


# ---------------------------------------------------------------------------
# 本地导入镜像（保持 source='local' 与 qxc 严格隔离）
# ---------------------------------------------------------------------------

def mirror_local_import_rows(table: str, rows: list[dict[str, Any]], batch_id: str) -> int:
    """将本地导入提交的标准表行同步镜像至 data/football.db（source='local'）。"""
    if not rows:
        return 0
    now = _now()
    bid = str(batch_id or "").strip()
    count = 0
    with db() as conn:
        _ensure_ready(conn)
        if table == "leagues":
            count = _upsert_leagues_conn(conn, rows, "local", now)
            conn.executemany(
                "UPDATE leagues SET import_batch_id = ? WHERE league_id = ? AND source = 'local'",
                [(bid, _to_text(r.get("league_id"))) for r in rows if _to_text(r.get("league_id"))],
            )
        elif table == "teams":
            count = _upsert_teams_conn(conn, rows, "local", now)
            conn.executemany(
                "UPDATE teams SET import_batch_id = ? WHERE team_id = ? AND source = 'local'",
                [(bid, _to_text(r.get("team_id"))) for r in rows if _to_text(r.get("team_id"))],
            )
        elif table == "fixtures":
            count = _upsert_fixtures_conn(conn, rows, "local", now)
            conn.executemany(
                "UPDATE fixtures SET import_batch_id = ? WHERE fixture_id = ? AND source = 'local'",
                [(bid, _to_text(r.get("fixture_id"))) for r in rows if _to_text(r.get("fixture_id"))],
            )
        elif table == "fixture_stats":
            for r in rows:
                fid, tid = _to_text(r.get("fixture_id")), _to_text(r.get("team_id"))
                if not fid or not tid:
                    continue
                conn.execute(
                    """
                    INSERT INTO fixture_stats (
                        fixture_id, team_id, source, goals, xg, shots, possession,
                        custom_fields, import_batch_id, fetched_at, updated_at
                    ) VALUES (?, ?, 'local', ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(fixture_id, team_id) DO UPDATE SET
                        goals = excluded.goals,
                        xg = excluded.xg,
                        shots = excluded.shots,
                        possession = excluded.possession,
                        custom_fields = excluded.custom_fields,
                        import_batch_id = excluded.import_batch_id,
                        updated_at = excluded.updated_at
                    WHERE fixture_stats.source = 'local'
                    """,
                    (
                        fid, tid, r.get("goals"), r.get("xg"), r.get("shots"),
                        r.get("possession"), _to_json(r.get("custom_fields")), bid, now, now,
                    ),
                )
                count += 1
        elif table == "injuries":
            by_team: dict[str, list[dict[str, Any]]] = {}
            for r in rows:
                tid = _to_text(r.get("team_id"))
                if tid:
                    by_team.setdefault(tid, []).append(r)
            for tid, items in by_team.items():
                for it in items:
                    pname = _to_text(it.get("player_name"))
                    if not pname:
                        continue
                    sdate = str(it.get("snapshot_date") or "").strip()
                    conn.execute(
                        """
                        INSERT INTO injuries (
                            team_id, player_name, snapshot_date, source, injury_type,
                            expected_return, matched, import_batch_id, fetched_at, updated_at
                        ) VALUES (?, ?, ?, 'local', ?, ?, 1, ?, ?, ?)
                        ON CONFLICT(team_id, player_name, snapshot_date) DO UPDATE SET
                            injury_type = excluded.injury_type,
                            expected_return = excluded.expected_return,
                            import_batch_id = excluded.import_batch_id,
                            updated_at = excluded.updated_at
                        WHERE injuries.source = 'local'
                        """,
                        (tid, pname, sdate, it.get("injury_type"), it.get("expected_return"), bid, now, now),
                    )
                    count += 1
        elif table == "squads":
            by_team_s: dict[str, list[dict[str, Any]]] = {}
            for r in rows:
                tid = _to_text(r.get("team_id"))
                if tid:
                    by_team_s.setdefault(tid, []).append({
                        "name": r.get("player_name") or r.get("name"),
                        "number": r.get("number"),
                        "position": r.get("position"),
                        "age": r.get("age"),
                    })
            for tid, new_players in by_team_s.items():
                # 若标准库已有该队 source='local' 名单，按球员名合并而非直接覆盖前序批次
                existing = conn.execute(
                    "SELECT squad_json FROM squads WHERE team_id = ? AND source = 'local'",
                    (tid,),
                ).fetchone()
                merged_map: dict[str, dict[str, Any]] = {}
                if existing and existing["squad_json"]:
                    prev_list = _from_json(existing["squad_json"], [])
                    if isinstance(prev_list, list):
                        for p in prev_list:
                            if isinstance(p, dict) and p.get("name"):
                                merged_map[str(p["name"])] = p
                for p in new_players:
                    if p.get("name"):
                        merged_map[str(p["name"])] = p
                merged_players = list(merged_map.values())
                conn.execute(
                    """
                    INSERT INTO squads (team_id, source, found, count, squad_json, note, import_batch_id, fetched_at, updated_at)
                    VALUES (?, 'local', 1, ?, ?, NULL, ?, ?, ?)
                    ON CONFLICT(team_id) DO UPDATE SET
                        found = excluded.found,
                        count = excluded.count,
                        squad_json = excluded.squad_json,
                        import_batch_id = COALESCE(excluded.import_batch_id, squads.import_batch_id),
                        fetched_at = excluded.fetched_at,
                        updated_at = excluded.updated_at
                    WHERE squads.source = 'local'
                    """,
                    (tid, len(merged_players), _to_json(merged_players), bid or None, now, now),
                )
                count += len(new_players)
        elif table == "odds":
            by_fix: dict[str, list[dict[str, Any]]] = {}
            for r in rows:
                fid = _to_text(r.get("fixture_id"))
                if fid:
                    by_fix.setdefault(fid, []).append(r)
            for fid, olist in by_fix.items():
                count += _upsert_odds_conn(conn, fid, olist, "local", now, import_batch_id=bid or None)
    return count


def sync_local_squads(
    team_players: dict[str, list[dict[str, Any]]],
    *,
    replace_all_local: bool = False,
    batch_id: str | None = None,
) -> int:
    """按插件库当前真实有效球员集合重建标准库 squads（source='local'）。

    - 对每个有球员的球队覆盖写入最新完整名单（彻底避免同队分批导入互相覆盖）；
    - 对球员列表为空的球队删除标准库中对应的 source='local' 行；
    - 当 replace_all_local=True 时，同步清理不在 team_players 内的全部 source='local' 残留行
      （一并清除旧候选逻辑遗留的无 import_batch_id 名单残留）。
    """
    now = _now()
    bid = str(batch_id).strip() if batch_id is not None and str(batch_id).strip() else None
    normalized: dict[str, list[dict[str, Any]]] = {}
    for raw_tid, plist in (team_players or {}).items():
        tid = _to_text(raw_tid)
        if not tid:
            continue
        cleaned = [
            {
                "name": p.get("player_name") or p.get("name"),
                "number": p.get("number"),
                "position": p.get("position"),
                "age": p.get("age"),
            }
            for p in (plist or [])
            if isinstance(p, dict) and (p.get("player_name") or p.get("name"))
        ]
        normalized[tid] = cleaned

    touched = 0
    with db() as conn:
        _ensure_ready(conn)
        if replace_all_local:
            existing_rows = conn.execute(
                "SELECT team_id FROM squads WHERE source = 'local'"
            ).fetchall()
            for row in existing_rows:
                etid = str(row["team_id"])
                if etid not in normalized or not normalized[etid]:
                    conn.execute(
                        "DELETE FROM squads WHERE source = 'local' AND team_id = ?",
                        (etid,),
                    )
                    touched += 1
        for tid, players in normalized.items():
            if not players:
                cur = conn.execute(
                    "DELETE FROM squads WHERE source = 'local' AND team_id = ?",
                    (tid,),
                )
                touched += cur.rowcount or 0
                continue
            conn.execute(
                """
                INSERT INTO squads (team_id, source, found, count, squad_json, note, import_batch_id, fetched_at, updated_at)
                VALUES (?, 'local', 1, ?, ?, NULL, ?, ?, ?)
                ON CONFLICT(team_id) DO UPDATE SET
                    found = excluded.found,
                    count = excluded.count,
                    squad_json = excluded.squad_json,
                    import_batch_id = COALESCE(excluded.import_batch_id, squads.import_batch_id),
                    fetched_at = excluded.fetched_at,
                    updated_at = excluded.updated_at
                WHERE squads.source = 'local'
                """,
                (tid, len(players), _to_json(players), bid, now, now),
            )
            touched += 1
    return touched


def delete_local_import_batch(
    batch_id: str,
    *,
    active_local_odds_keys: set[tuple[str, str, str, str]] | None = None,
    active_local_squads: dict[str, list[dict[str, Any]]] | None = None,
) -> int:
    """整批撤销本地导入时，同步清理标准库镜像行（只删 source='local'）。

    1. 按 import_batch_id 删除各表对应批次记录（含 odds 与 squads）；
    2. 若提供插件库当前活跃的 active_local_odds_keys，同步清理标准库中已失效的
       source='local' 指数行（同时清除旧候选逻辑留下的 import_batch_id 为空残留）；
    3. 若提供插件库当前活跃的 active_local_squads，全量重建保留球队名单并清理
       已撤销球队及旧候选残留名单。
    """
    bid = str(batch_id or "").strip()
    if not bid:
        return 0
    removed = 0
    with db() as conn:
        _ensure_ready(conn)
        for tbl in ("fixtures", "fixture_stats", "teams", "leagues", "injuries", "odds", "squads"):
            cur = conn.execute(
                f"DELETE FROM {tbl} WHERE source = 'local' AND import_batch_id = ?",
                (bid,),
            )
            removed += cur.rowcount or 0
        if active_local_odds_keys is not None:
            local_odds = conn.execute(
                "SELECT fixture_id, bookmaker_name, market, selection FROM odds WHERE source = 'local'"
            ).fetchall()
            for row in local_odds:
                key = (
                    str(row["fixture_id"] or ""),
                    str(row["bookmaker_name"] or ""),
                    str(row["market"] or ""),
                    str(row["selection"] or ""),
                )
                if key not in active_local_odds_keys:
                    cur = conn.execute(
                        "DELETE FROM odds WHERE source = 'local' AND fixture_id = ? "
                        "AND bookmaker_name = ? AND market = ? AND selection = ?",
                        key,
                    )
                    removed += cur.rowcount or 0
    if active_local_squads is not None:
        removed += sync_local_squads(active_local_squads, replace_all_local=True)
    return removed


def sync_local_custom_field_defs(defs: list[dict[str, Any]]) -> None:
    """同步自定义字段字典到 data/football.db。"""
    now = _now()
    with db() as conn:
        _ensure_ready(conn)
        for item in defs:
            key = _to_text(item.get("key"))
            if not key:
                continue
            conn.execute(
                """
                INSERT INTO custom_field_defs (key, target_table, label, field_type, unit, ai_note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    target_table = excluded.target_table,
                    label = excluded.label,
                    field_type = excluded.field_type,
                    unit = excluded.unit,
                    ai_note = excluded.ai_note,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    item.get("target_table") or "fixtures",
                    item.get("label") or key,
                    item.get("field_type") or "text",
                    item.get("unit") or "",
                    item.get("ai_note") or "",
                    int(item.get("updated_at") or now),
                ),
            )


def delete_local_custom_field_def(key: str) -> None:
    """从 data/football.db 删除指定自定义字段定义。"""
    clean = _to_text(key)
    if not clean:
        return
    with db() as conn:
        _ensure_ready(conn)
        conn.execute("DELETE FROM custom_field_defs WHERE key = ?", (clean,))


# ---------------------------------------------------------------------------
# 概览统计与安全清理
# ---------------------------------------------------------------------------

def get_overview(now_ts: int | None = None) -> dict[str, Any]:
    """返回统一标准库体积、12 张表按 source 拆分行数与缓存命中/节流统计。"""
    now = _now() if now_ts is None else int(now_ts)
    db_file = init_football_db()
    size_bytes = db_file.stat().st_size if db_file.is_file() else 0
    table_stats: list[dict[str, Any]] = []
    cache_by_type: dict[str, dict[str, int]] = {
        spec["key"]: {"entries": 0, "expired": 0, "permanent": 0, "hits": 0, "credits_saved": 0}
        for spec in CACHE_TYPE_SPECS
    }
    total_entries = expired_entries = permanent_entries = total_hits = saved_credits = 0

    with db() as conn:
        for tbl, label in _DATA_TABLES:
            rows = conn.execute(
                f"SELECT source, COUNT(*) AS cnt FROM {tbl} GROUP BY source"
            ).fetchall()
            by_src = {str(r["source"] or "qxc"): int(r["cnt"] or 0) for r in rows}
            table_stats.append({
                "table": tbl,
                "label": label,
                "total": sum(by_src.values()),
                "qxc": by_src.get("qxc", 0),
                "local": by_src.get("local", 0),
            })

        crows = conn.execute(
            "SELECT data_type, is_permanent, expires_at, hit_count, credit_cost FROM cache_entries"
        ).fetchall()
        for cr in crows:
            dtype = str(cr["data_type"] or "")
            is_perm = bool(cr["is_permanent"])
            exp = int(cr["expires_at"] or 0)
            hits = int(cr["hit_count"] or 0)
            cost = int(cr["credit_cost"] or 0)
            is_exp = (not is_perm) and (exp <= now)
            total_entries += 1
            if is_perm:
                permanent_entries += 1
            if is_exp:
                expired_entries += 1
            total_hits += hits
            saved_credits += hits * cost
            bucket = cache_by_type.setdefault(
                dtype, {"entries": 0, "expired": 0, "permanent": 0, "hits": 0, "credits_saved": 0}
            )
            bucket["entries"] += 1
            if is_perm:
                bucket["permanent"] += 1
            if is_exp:
                bucket["expired"] += 1
            bucket["hits"] += hits
            bucket["credits_saved"] += hits * cost

    policy = load_policy()
    return {
        "db_name": "football.db",
        "db_size_bytes": size_bytes,
        "tables": table_stats,
        "cache_summary": {
            "total_entries": total_entries,
            "expired_entries": expired_entries,
            "permanent_entries": permanent_entries,
            "total_hits": total_hits,
            "estimated_credits_saved": saved_credits,
        },
        "cache_by_type": cache_by_type,
        "policy": policy,
    }


def clear_cache(
    *,
    data_type: str | None = None,
    expired_only: bool = False,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """安全清理云端缓存与对应的 qxc 标准表数据（硬红线：绝不触碰 source='local' 数据）。"""
    now = _now() if now_ts is None else int(now_ts)
    if data_type and data_type not in CACHE_TYPE_MAP:
        raise ValueError(f"未知数据类型：{data_type}")
    removed_cache = 0
    removed_rows = 0
    with db() as conn:
        _ensure_ready(conn)
        if expired_only:
            if data_type:
                cur = conn.execute(
                    "DELETE FROM cache_entries WHERE source = 'qxc' AND data_type = ?"
                    " AND is_permanent = 0 AND expires_at <= ?",
                    (data_type, now),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM cache_entries WHERE source = 'qxc'"
                    " AND is_permanent = 0 AND expires_at <= ?",
                    (now,),
                )
            removed_cache = cur.rowcount or 0
        elif data_type:
            cur = conn.execute(
                "DELETE FROM cache_entries WHERE source = 'qxc' AND data_type = ?",
                (data_type,),
            )
            removed_cache = cur.rowcount or 0
            for tbl in CACHE_TYPE_MAP[data_type].get("tables") or ():
                if data_type == "finished_fixtures":
                    rcur = conn.execute("DELETE FROM fixtures WHERE source = 'qxc' AND is_final = 1")
                else:
                    rcur = conn.execute(f"DELETE FROM {tbl} WHERE source = 'qxc'")
                removed_rows += rcur.rowcount or 0
        else:
            cur = conn.execute("DELETE FROM cache_entries WHERE source = 'qxc'")
            removed_cache = cur.rowcount or 0
            for tbl, _label in _DATA_TABLES:
                rcur = conn.execute(f"DELETE FROM {tbl} WHERE source = 'qxc'")
                removed_rows += rcur.rowcount or 0
    return {
        "removed_cache_entries": removed_cache,
        "removed_data_rows": removed_rows,
        "data_type": data_type,
        "expired_only": expired_only,
    }


def list_today_local_fixtures(date_str: str, source: str = "qxc") -> list[dict[str, Any]]:
    """按日期读取本地标准库赛程，用于赛前临场补拉窗口扫描（0 网络、0 点数）。"""
    day = str(date_str or "").strip()[:10]
    if not day:
        return []
    with db() as conn:
        _ensure_ready(conn)
        rows = conn.execute(
            "SELECT fixture_id, league_id, league_name, date, kickoff_ts, status_short, is_final,"
            " home_team_id, away_team_id, cn_lottery_code, cn_lottery_code_beidan, fetched_at"
            " FROM fixtures WHERE source = ? AND date = ? ORDER BY kickoff_ts ASC",
            (source, day),
        ).fetchall()
        return [dict(r) for r in rows]
