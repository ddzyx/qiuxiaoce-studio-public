-- 球小策工作台用量账本（H07-A）
-- 数据源：dsh 会话日志 session.v*.jsonl.zstd 中 assistant/message 记录的 data.usage（供应商真实上报值）
-- 纪律：usage 以供应商返回为准；价格未核实的模型 cost 一律为 NULL 并标 price_status='unverified'，禁止估算伪装精确费用。

CREATE TABLE IF NOT EXISTS usage_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,           -- dsh 会话 ID
    seq INTEGER NOT NULL,               -- 会话内事件序号（与 session_id 构成幂等键）
    event_time INTEGER NOT NULL,        -- 事件时间（epoch ms，来自日志记录）
    turn INTEGER,                       -- 会话内轮次
    step INTEGER,                       -- 轮内步数（一次模型调用）
    provider TEXT,                      -- 供应商/路由（如 openai / deepseek）
    model TEXT,                         -- 模型名（如 gpt-4o-mini）
    request_id TEXT,                    -- 供应商 request ID（对账依据），缺失为 NULL
    input_tokens INTEGER NOT NULL DEFAULT 0,        -- 未命中缓存的输入
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,   -- 缓存命中输入（计价口径不同）
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER,               -- 供应商全量总计（可为空）
    cost_cny REAL,                      -- 估算费用（仅 price_status='verified' 时有值）
    price_status TEXT NOT NULL DEFAULT 'unverified', -- verified / unverified / no_price
    price_version TEXT,                 -- 计价所用价格表版本
    synced_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (session_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_ledger_time ON usage_ledger (event_time);
CREATE INDEX IF NOT EXISTS idx_ledger_model ON usage_ledger (model);

-- 模型价格表（单位：元 / 百万 tokens）。只有核实过的价格才允许 status='verified'。
CREATE TABLE IF NOT EXISTS model_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL,
    input_per_m REAL,                   -- 输入单价（未缓存）
    output_per_m REAL,                  -- 输出单价
    cache_read_per_m REAL,              -- 缓存读单价
    cache_write_per_m REAL,             -- 缓存写单价
    currency TEXT NOT NULL DEFAULT 'CNY',
    status TEXT NOT NULL DEFAULT 'unverified',  -- verified / unverified
    version TEXT NOT NULL,              -- 价格版本（如 2026-10-dev）
    note TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (model, version)
);

-- 采集器增量同步状态
CREATE TABLE IF NOT EXISTS sync_state (
    file_path TEXT PRIMARY KEY,         -- 会话日志文件绝对路径
    mtime REAL NOT NULL,                -- 上次处理时的文件 mtime
    max_seq INTEGER NOT NULL DEFAULT 0, -- 已入库的最大 seq
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
