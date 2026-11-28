-- 球小策工作台：赛前判断冻结与赛后复盘（H07-C / D08）
-- 核心纪律：
--   1. 冻结后原记录不可覆盖，修改只能追加新版本（parent_id 链）或撤回标记；
--   2. 结算结果只取数据源的 FT 比分（90 分钟口径，不含加时点球），来源字段记录；
--   3. outcome 只由结构化 direction 计算，绝不从自由文本猜测玩法；
--   4. 复盘区分赛前事实快照与赛后数据，缺快照的历史记录标「探索分析」。

CREATE TABLE IF NOT EXISTS judgments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fixture_id TEXT NOT NULL,           -- 带数据源前缀的 entity ID（如 demo:1544371；ID 驱动，禁名称匹配）
    match_label TEXT NOT NULL,          -- 冗余展示名：主队 vs 客队（冻结时从库取真名）
    league_id TEXT,                     -- 带数据源前缀的联赛 ID（如 demo:39）
    kickoff_ts INTEGER,                 -- 开赛时间（UTC 秒，来自 fixtures.timestamp）

    -- 判断内容（结构化）
    direction TEXT NOT NULL,            -- home_win/draw/away_win/home_unbeaten/away_unbeaten/over/under/custom
    line REAL,                          -- over/under 的盘口线（如 2.5），其余为 NULL
    confidence TEXT,                    -- 用户自评：low/medium/high（自由表达，不参与结算）
    note TEXT,                          -- 判断理由（自由文本）
    method_name TEXT,                   -- 使用的个人方法/Skill 名
    method_version TEXT,                -- 方法版本或 hash
    data_snapshot TEXT,                 -- JSON：冻结时的关键数据快照摘要（xG/伤停等）
    snapshot_complete INTEGER NOT NULL DEFAULT 1,  -- 0=缺快照（历史补录，标探索分析）

    -- 来源关联（从会话报告一键冻结时写入；手工录入为 NULL）
    source_session_id INTEGER,          -- 来源会话 id（wb_sessions.id）
    source_message_id INTEGER,          -- 来源报告消息 id（wb_messages.id，助手消息）

    -- 版本链与生命周期
    version INTEGER NOT NULL DEFAULT 1,
    parent_id INTEGER,                  -- 上一版本 id（修改产生新版本）
    status TEXT NOT NULL DEFAULT 'active',  -- active / withdrawn（撤回不删除）
    frozen_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    -- 结算
    result_source TEXT,                 -- 结果来源：数据源标签（demo / qxc_cloud / local）/ user_entry
    result_score TEXT,                  -- 实际比分 "2-1"（90 分钟）
    settled_at TEXT,
    outcome TEXT,                       -- hit / miss / push / pending / void（延期取消）

    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 同一 fixture 的活跃判断查询；同一 fixture 允许多条独立判断链（方向/大小球等）
CREATE INDEX IF NOT EXISTS idx_judgments_fixture ON judgments (fixture_id, status);
CREATE INDEX IF NOT EXISTS idx_judgments_outcome ON judgments (outcome);
-- 版本链索引：parent_id 指向同链上一版本
CREATE INDEX IF NOT EXISTS idx_judgments_chain ON judgments (parent_id);
-- 来源索引：按会话回溯「这份报告冻结过哪些判断」
CREATE INDEX IF NOT EXISTS idx_judgments_source_session ON judgments (source_session_id);
