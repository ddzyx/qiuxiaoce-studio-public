"""领域库（SQLite）连接与迁移。

领域库只存业务层自有数据（会话/消息/成果/设置）；
判断库 judgments.db、账本库 ledger.db 复用 engine-assets 既有实现，不重复建表。

迁移方式：轻量版本表 schema_migrations，按序执行 0001/0002... 迁移函数。
"""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .config import DOMAIN_DB_PATH, DATA_DIR

# ---------------------------------------------------------------------------
# 迁移定义：每个迁移一个函数，版本号即文件名语义（0001 起递增）
# ---------------------------------------------------------------------------

_MIGRATION_0001 = """
CREATE TABLE IF NOT EXISTS wb_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    dsh_session_id TEXT,
    model_main TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS wb_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES wb_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    events_json TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_messages_session ON wb_messages(session_id, id);

CREATE TABLE IF NOT EXISTS wb_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES wb_sessions(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    content_md TEXT NOT NULL DEFAULT '',
    evidence_json TEXT,
    exported_at INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_reports_session ON wb_reports(session_id, id);

CREATE TABLE IF NOT EXISTS wb_settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_MIGRATION_0002 = """
CREATE TABLE IF NOT EXISTS wb_materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'file',
    mime TEXT NOT NULL DEFAULT 'text/plain',
    size INTEGER NOT NULL DEFAULT 0,
    path TEXT NOT NULL DEFAULT '',
    purpose TEXT NOT NULL DEFAULT '',
    entities_json TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    workspace_path TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_materials_status ON wb_materials(status, id);
"""

_MIGRATION_0003 = """
CREATE TABLE IF NOT EXISTS wb_prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
"""

# 云同步 v2：设置键带更新时间（恢复时较新者胜，不再无条件被旧快照覆盖）；
# 同步映射表记录「云端 (设备, 远端id) → 本地行id」，跨设备自增 id 撞号时
# 重映射为新行而不是互相覆盖（修复会话串写/静默丢数据）。
_MIGRATION_0004 = """
ALTER TABLE wb_settings ADD COLUMN updated_at INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS wb_sync_map (
    table_name TEXT NOT NULL,
    device_id TEXT NOT NULL,
    remote_id INTEGER NOT NULL,
    local_id INTEGER NOT NULL,
    PRIMARY KEY (table_name, device_id, remote_id)
);
"""

# 内置快捷指令（2026-10-05 内置资产批次）：source 区分 builtin/user；
# builtin_key 全局唯一（部分索引），种子启动时只补不删；
# 云同步只同步用户行（内置内容每台安装各自种子，同步只会制造重复）。
_MIGRATION_0005 = """
ALTER TABLE wb_prompts ADD COLUMN source TEXT NOT NULL DEFAULT 'user';
ALTER TABLE wb_prompts ADD COLUMN builtin_key TEXT;
CREATE UNIQUE INDEX ux_wb_prompts_builtin_key ON wb_prompts(builtin_key) WHERE builtin_key IS NOT NULL;
"""

# 远程接入 R2（服务器模式）：访客设备表。cookie 记设备 id，吊销即删行——
# 中间件按行存在性校验，删除后旧 cookie 立刻失效（无需黑名单）。
_MIGRATION_0006 = """
CREATE TABLE IF NOT EXISTS wb_devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    wp_user_id INTEGER,
    created_at INTEGER NOT NULL,
    last_active INTEGER NOT NULL DEFAULT 0,
    revoked_at INTEGER
);
"""


_MIGRATION_0007 = """
-- 跨源实体关联：同一实体在不同数据源里的带前缀 ID 的手工映射（首期只支持手工确认）。
-- entity_a_id / entity_b_id 一律「源前缀:源内ID」（如 demo:42 与 qxc:57）；
-- 无序对唯一，保证同一对实体只有一条记录（与用户先填哪一侧无关）。
CREATE TABLE IF NOT EXISTS wb_entity_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL DEFAULT 'team',
    entity_a_id TEXT NOT NULL,
    entity_b_id TEXT NOT NULL,
    note TEXT,
    created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wb_entity_links_pair
    ON wb_entity_links(entity_type, entity_a_id, entity_b_id);
CREATE INDEX IF NOT EXISTS idx_wb_entity_links_a ON wb_entity_links(entity_a_id);
CREATE INDEX IF NOT EXISTS idx_wb_entity_links_b ON wb_entity_links(entity_b_id);
"""

# 报告直出改造：会话分「直连模型出报告」与「深度研究（dsh 引擎）」两条通路。
# - wb_sessions.mode：direct（默认，直连用户配置的模型出报告）/ agent（原引擎深度研究）；
#   默认 direct——报告直出是最常用的主场景，深度研究由用户显式打开。
# - wb_session_packs：一个会话可挂多场标准数据包（qxc.matchpack.v1）快照。
#   同一会话同一场只留一份（unique 索引），重复挂包按覆盖处理：重新构建的数据包比旧的准。
_MIGRATION_0008 = """
ALTER TABLE wb_sessions ADD COLUMN mode TEXT NOT NULL DEFAULT 'direct';

CREATE TABLE IF NOT EXISTS wb_session_packs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES wb_sessions(id) ON DELETE CASCADE,
    fixture_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    pack_json TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    built_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_wb_session_packs ON wb_session_packs(session_id, fixture_id);
"""

# v2.1 重构：会话直挂材料、复盘校准开关/校准卡/回测快照、智能清洗配方、定时调度日志
_MIGRATION_0009 = """
ALTER TABLE wb_sessions ADD COLUMN use_calibration INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS wb_session_materials (
    session_id INTEGER NOT NULL REFERENCES wb_sessions(id) ON DELETE CASCADE,
    material_id INTEGER NOT NULL REFERENCES wb_materials(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (session_id, material_id)
);
CREATE INDEX IF NOT EXISTS idx_wb_session_materials_mat ON wb_session_materials(material_id);

CREATE TABLE IF NOT EXISTS wb_import_recipes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    header_sig TEXT NOT NULL,
    target_mode TEXT NOT NULL DEFAULT 'wide',
    recipe_json TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_import_recipes_sig ON wb_import_recipes(header_sig);

CREATE TABLE IF NOT EXISTS wb_calibration_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL DEFAULT 'active',
    title TEXT NOT NULL DEFAULT '',
    content_md TEXT NOT NULL DEFAULT '',
    stats_json TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_cal_status ON wb_calibration_cards(status, id DESC);

CREATE TABLE IF NOT EXISTS wb_backtest_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_source TEXT NOT NULL DEFAULT 'manual',
    total_settled INTEGER NOT NULL DEFAULT 0,
    overall_hit_rate REAL,
    summary_json TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS wb_scheduler_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_name TEXT NOT NULL,
    trigger_source TEXT NOT NULL,
    ok INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    affected_count INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_sched_logs_job ON wb_scheduler_logs(job_name, id DESC);
"""

# 会话管理增强：支持置顶（pinned / pinned_at）与归档（复用 status='archived'）
_MIGRATION_0010 = """
ALTER TABLE wb_sessions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;
ALTER TABLE wb_sessions ADD COLUMN pinned_at INTEGER NOT NULL DEFAULT 0;
"""

# 球小策 API 点数消耗日志：记录每次云端取数的实扣点数、缓存省点、归属会话与调用来源
_MIGRATION_0011 = """
CREATE TABLE IF NOT EXISTS wb_credit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,
    day_cn TEXT NOT NULL,
    session_id INTEGER,
    caller TEXT NOT NULL DEFAULT 'unknown',
    source TEXT NOT NULL DEFAULT 'qxc_cloud',
    tool_name TEXT NOT NULL DEFAULT '',
    endpoint TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    target_label TEXT NOT NULL DEFAULT '',
    credits_charged INTEGER NOT NULL DEFAULT 0,
    credits_saved INTEGER NOT NULL DEFAULT 0,
    cache_hit INTEGER NOT NULL DEFAULT 0,
    dedup_hit INTEGER NOT NULL DEFAULT 0,
    refunded INTEGER NOT NULL DEFAULT 0,
    exact INTEGER NOT NULL DEFAULT 1,
    billing_rule TEXT NOT NULL DEFAULT '',
    http_calls INTEGER NOT NULL DEFAULT 0,
    success INTEGER NOT NULL DEFAULT 1,
    error_type TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wb_credit_logs_day ON wb_credit_logs(day_cn, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wb_credit_logs_session ON wb_credit_logs(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wb_credit_logs_created ON wb_credit_logs(created_at DESC);
"""

# 结构化赛事预测归档与四维复盘台账：每场分析拆为独立记录，支持赛后本地/联网/接口/手录结算与命中统计
_MIGRATION_0012 = """
CREATE TABLE IF NOT EXISTS wb_predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER REFERENCES wb_reports(id) ON DELETE SET NULL,
    session_id INTEGER NOT NULL REFERENCES wb_sessions(id) ON DELETE CASCADE,
    message_id INTEGER,
    fixture_id TEXT NOT NULL DEFAULT '',
    match_code TEXT NOT NULL DEFAULT '',
    league TEXT NOT NULL DEFAULT '',
    home_team TEXT NOT NULL,
    away_team TEXT NOT NULL,
    kickoff_ts INTEGER,
    kickoff_text TEXT NOT NULL DEFAULT '',
    prediction_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    actual_ht_score TEXT,
    actual_ft_score TEXT,
    result_source TEXT NOT NULL DEFAULT '',
    eval_json TEXT,
    review_note TEXT NOT NULL DEFAULT '',
    settled_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wb_predictions_status ON wb_predictions(status, kickoff_ts);
CREATE INDEX IF NOT EXISTS idx_wb_predictions_session ON wb_predictions(session_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_wb_predictions_report ON wb_predictions(report_id, id);
CREATE INDEX IF NOT EXISTS idx_wb_predictions_fixture ON wb_predictions(fixture_id);
"""

MIGRATIONS = [
    (1, "init_domain_tables", _MIGRATION_0001),
    (2, "wb_materials", _MIGRATION_0002),
    (3, "wb_prompts", _MIGRATION_0003),
    (4, "sync_settings_ts_and_sync_map", _MIGRATION_0004),
    (5, "wb_prompts_builtin_source", _MIGRATION_0005),
    (6, "wb_devices", _MIGRATION_0006),
    (7, "wb_entity_links", _MIGRATION_0007),
    (8, "session_mode_and_packs", _MIGRATION_0008),
    (9, "v21_cleaning_materials_calibration_scheduler", _MIGRATION_0009),
    (10, "session_pin_and_archive", _MIGRATION_0010),
    (11, "wb_credit_logs", _MIGRATION_0011),
    (12, "wb_predictions_archive", _MIGRATION_0012),
]


def connect(db_path: Path = DOMAIN_DB_PATH) -> sqlite3.Connection:
    """建立领域库连接（关闭信任 schema + WAL + busy_timeout + 外键约束开启，行工厂为 sqlite3.Row）。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db(db_path: Path = DOMAIN_DB_PATH):
    """领域库短连接上下文：退出时提交并关闭。

    sqlite3.Connection 的 with 语义只提交/回滚事务、并不关闭连接；
    直接用 `with connect() as conn` 会每次请求泄漏一个文件描述符与连接对象，
    长跑后必然耗尽。业务代码统一用 `with db() as conn`。
    """
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate(conn: sqlite3.Connection) -> None:
    """按序执行未应用的迁移，幂等可重复调用。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at INTEGER NOT NULL)"
    )
    applied = {
        row["version"] for row in conn.execute("SELECT version FROM schema_migrations")
    }
    for version, name, sql in MIGRATIONS:
        if version in applied:
            continue
        conn.executescript(sql)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, int(time.time())),
        )
    conn.commit()


def init_db() -> None:
    """初始化领域库：建目录、连库、跑迁移。服务启动时调用一次。"""
    with db() as conn:
        migrate(conn)
