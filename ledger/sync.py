#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
球小策工作台用量账本采集器（H07-A）

从 dsh 会话日志（session.v*.jsonl.zstd）提取每次模型调用的供应商真实 usage，
幂等写入本地 SQLite 账本（ledger/usage_ledger.db）。

设计要点：
- 幂等：唯一键 (session_id, seq)，重复执行不产生重复记录；
- 增量：sync_state 记录每文件已处理 mtime + max_seq，未变更文件跳过；
- 诚实计价：仅 model_prices.status='verified' 的模型计算 cost_cny，
  其余标 price_status='unverified' / 'no_price'，cost 为 NULL；
- 只读：采集器只读会话日志，不回写任何 dsh 文件。

用法：
    python ledger/sync.py            # 增量同步全部会话
    python ledger/sync.py --full     # 忽略 sync_state 全量重建（幂等，不丢数据）

最后更新：2026-10-03
"""

import argparse
import codecs
import glob
import hashlib
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

import zstandard

# 单会话日志解压体积上限（64MB），防本地恶意/损坏 .zstd 解压炸弹耗尽内存
MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024
_DECOMPRESS_CHUNK_SIZE = 64 * 1024

HARNESS_HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 会话日志默认来源（两种目录布局都要覆盖）：
# - data/dsh_home/sessions/<project>/<session>/ : 工作台内 dsh 引擎的实际布局；
# - sessions/<project>/<session>/               : 主仓 harness 布局（合并来源时常见）。
# 文件名用 v* 通配：SDK 版本演进过 v3→v4，写死 v4 会导致一条都扫不到、用量面板恒空。
# 显式 QXC_DATA_DIR 时（冻结打包/测试隔离）：库与会话日志整体随数据目录迁移，
# 且只扫数据目录一份——避免冻结环境误扫安装目录、隔离环境误扫真实 data/。
_DATA_ROOT = (os.environ.get("QXC_DATA_DIR") or "").strip()
if _DATA_ROOT:
    DB_PATH = os.path.join(_DATA_ROOT, "ledger", "usage_ledger.db")
    SESSIONS_GLOBS = (
        os.path.join(_DATA_ROOT, "dsh_home", "sessions", "*", "*", "session.v*.jsonl.zstd"),
    )
else:
    DB_PATH = os.path.join(HARNESS_HOME, "ledger", "usage_ledger.db")
    SESSIONS_GLOBS = (
        os.path.join(HARNESS_HOME, "data", "dsh_home", "sessions", "*", "*", "session.v*.jsonl.zstd"),
        os.path.join(HARNESS_HOME, "sessions", "*", "*", "session.v*.jsonl.zstd"),
    )
SCHEMA_PATH = os.path.join(HARNESS_HOME, "ledger", "schema.sql")

# 当前生效价格表版本
PRICE_VERSION = "2026-10-dev"


def _is_safe_session_file(path_str: str) -> bool:
    """校验候选会话日志路径本身非符号链接且为真实普通文件（跳过软链、管道、设备与目录）。"""
    p = Path(path_str)
    try:
        if p.is_symlink():
            return False
        return stat.S_ISREG(p.lstat().st_mode)
    except OSError:
        return False


def session_files() -> list[str]:
    """全部会话日志文件：harness 默认目录 + 环境变量 QXC_LEDGER_EXTRA_GLOBS
    追加的来源（冒号分隔，如工作台 studio/data/dsh_home/sessions 的 glob）。
    工作台与 harness 共用一本账，用量面板才能看到全量；扫描时跳过符号链接与非普通文件。
    """
    files: list[str] = []
    for g in SESSIONS_GLOBS:
        for matched in glob.glob(g):
            if _is_safe_session_file(matched):
                files.append(matched)
    extra = os.environ.get("QXC_LEDGER_EXTRA_GLOBS", "")
    for g in (item.strip() for item in extra.split(":") if item.strip()):
        for matched in glob.glob(g):
            if _is_safe_session_file(matched):
                files.append(matched)
    return sorted(set(files))


def get_db() -> sqlite3.Connection:
    """打开账本库并按 schema 初始化（幂等）。"""
    parent = os.path.dirname(DB_PATH)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA trusted_schema = OFF")
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    return conn


def load_prices(conn: sqlite3.Connection) -> dict:
    """加载当前版本的 verified 价格，返回 {model: row}。"""
    rows = conn.execute(
        "SELECT model, input_per_m, output_per_m, cache_read_per_m, cache_write_per_m "
        "FROM model_prices WHERE version = ? AND status = 'verified'",
        (PRICE_VERSION,),
    ).fetchall()
    return {r[0]: r for r in rows}


def compute_cost(usage: dict, price: tuple) -> float:
    """按价格表计算单次调用费用（元）。"""
    _, in_p, out_p, cr_p, cw_p = price
    return round(
        usage.get("inputTokens", 0) * (in_p or 0) / 1e6
        + usage.get("outputTokens", 0) * (out_p or 0) / 1e6
        + usage.get("cacheReadTokens", 0) * (cr_p or 0) / 1e6
        + usage.get("cacheWriteTokens", 0) * (cw_p or 0) / 1e6,
        6,
    )


def _source_tag(path: str) -> str:
    """多来源会话目录的稳定短标签（同一来源根得到相同标签）。

    账本唯一键是 (session_id, seq)，而 session_id 只取会话目录名：两个项目若有
    同名会话目录且各写了同一 seq，第二条会被 INSERT OR IGNORE 静默丢弃
    （已复现：100/200 tokens 两条日志只入账 100）。本项目自身来源（HARNESS_HOME 下）
    不加后缀，界面上的会话 id 保持干净；额外来源（QXC_LEDGER_EXTRA_GLOBS）带
    @<tag> 后缀，既不互相覆盖、也能在用量面板上分辨来源。
    """
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path))))
    if os.path.abspath(root).startswith(os.path.abspath(HARNESS_HOME) + os.sep):
        return ""
    return hashlib.sha1(os.path.abspath(root).encode("utf-8")).hexdigest()[:8]


def _iter_decompressed_lines(path: str, max_bytes: int = MAX_DECOMPRESSED_BYTES):
    """分块流式解压 .zstd 会话日志并逐行产出，解压总字节超过 max_bytes 立即中止。"""
    dctx = zstandard.ZstdDecompressor()
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    total_bytes = 0
    pending = ""
    with open(path, "rb") as fh, dctx.stream_reader(fh) as reader:
        while True:
            chunk = reader.read(_DECOMPRESS_CHUNK_SIZE)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise ValueError(
                    f"会话日志解压体积超过上限（{max_bytes // (1024 * 1024)}MB），已中止读取"
                )
            pending += decoder.decode(chunk, final=False)
            while "\n" in pending:
                line, pending = pending.split("\n", 1)
                stripped = line.strip()
                if stripped:
                    yield stripped
    pending += decoder.decode(b"", final=True)
    if pending.strip():
        yield pending.strip()


def extract_records(path: str, after_seq: int):
    """流式解压一个会话日志，产出 seq > after_seq 的 usage 记录。"""
    session_id = os.path.basename(os.path.dirname(path))
    tag = _source_tag(path)
    if tag:
        session_id = f"{session_id}@{tag}"
    for line in _iter_decompressed_lines(path):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("type") != "assistant/message":
            continue
        seq = rec.get("seq", 0)
        if seq <= after_seq:
            continue
        data = rec.get("data", {})
        usage = data.get("usage")
        if usage is None:
            # 流式记录：取 stream 末尾的 usage chunk
            stream = data.get("stream") or []
            for chunk in reversed(stream):
                if chunk.get("type") == "usage":
                    usage = chunk.get("usage")
                    break
        if not usage:
            continue
        source = (data.get("message") or {}).get("source") or {}
        request_id = (
            ((source.get("replayState") or {}).get("response") or {}).get("responseId")
            or None
        )
        yield {
            "session_id": session_id,
            "seq": seq,
            "event_time": rec.get("time", 0),
            "turn": data.get("turn"),
            "step": data.get("step"),
            "provider": source.get("provider"),
            "model": source.get("model"),
            "request_id": request_id,
            "input_tokens": usage.get("inputTokens", 0),
            "output_tokens": usage.get("outputTokens", 0),
            "cache_read_tokens": usage.get("cacheReadTokens", 0) or 0,
            "cache_write_tokens": usage.get("cacheWriteTokens", 0) or 0,
            "total_tokens": usage.get("totalTokens"),
        }


def sync_file(conn: sqlite3.Connection, path: str, prices: dict, full: bool) -> int:
    """同步单个会话文件，返回新增记录数。"""
    mtime = os.path.getmtime(path)
    state = conn.execute(
        "SELECT mtime, max_seq FROM sync_state WHERE file_path = ?", (path,)
    ).fetchone()
    after_seq = 0
    if state and not full:
        if state[0] == mtime:
            return 0  # 文件未变更
        after_seq = state[1]

    inserted = 0
    max_seq = after_seq
    for rec in extract_records(path, after_seq):
        model = rec["model"] or ""
        if model in prices:
            cost = compute_cost(
                {
                    "inputTokens": rec["input_tokens"],
                    "outputTokens": rec["output_tokens"],
                    "cacheReadTokens": rec["cache_read_tokens"],
                    "cacheWriteTokens": rec["cache_write_tokens"],
                },
                prices[model],
            )
            price_status, price_version = "verified", PRICE_VERSION
        else:
            cost, price_status, price_version = None, "no_price", None
        # full 模式用 upsert 覆盖：价格表更新后 --full 需重新计价，
        # INSERT OR IGNORE 会保留旧 cost/price_status，导致重新计价形同虚设。
        if full:
            stmt = """INSERT INTO usage_ledger
               (session_id, seq, event_time, turn, step, provider, model, request_id,
                input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                total_tokens, cost_cny, price_status, price_version)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(session_id, seq) DO UPDATE SET
                 event_time=excluded.event_time, turn=excluded.turn, step=excluded.step,
                 provider=excluded.provider, model=excluded.model, request_id=excluded.request_id,
                 input_tokens=excluded.input_tokens, output_tokens=excluded.output_tokens,
                 cache_read_tokens=excluded.cache_read_tokens,
                 cache_write_tokens=excluded.cache_write_tokens,
                 total_tokens=excluded.total_tokens, cost_cny=excluded.cost_cny,
                 price_status=excluded.price_status, price_version=excluded.price_version"""
        else:
            stmt = """INSERT OR IGNORE INTO usage_ledger
               (session_id, seq, event_time, turn, step, provider, model, request_id,
                input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                total_tokens, cost_cny, price_status, price_version)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
        cur = conn.execute(
            stmt,
            (
                rec["session_id"], rec["seq"], rec["event_time"], rec["turn"],
                rec["step"], rec["provider"], rec["model"], rec["request_id"],
                rec["input_tokens"], rec["output_tokens"], rec["cache_read_tokens"],
                rec["cache_write_tokens"], rec["total_tokens"], cost,
                price_status, price_version,
            ),
        )
        inserted += max(cur.rowcount, 0)  # 增量模式：未冲突为 1、冲突为 0；full 模式：写入/更新为 1
        max_seq = max(max_seq, rec["seq"])

    conn.execute(
        """INSERT INTO sync_state (file_path, mtime, max_seq, updated_at)
           VALUES (?,?,?, datetime('now','localtime'))
           ON CONFLICT(file_path) DO UPDATE SET mtime=excluded.mtime,
             max_seq=excluded.max_seq, updated_at=excluded.updated_at""",
        (path, mtime, max_seq),
    )
    return inserted


def main() -> int:
    """入口：增量同步全部会话日志。"""
    parser = argparse.ArgumentParser(description="球小策用量账本采集器")
    parser.add_argument("--full", action="store_true", help="全量重建（幂等）")
    args = parser.parse_args()

    files = session_files()
    if not files:
        print("未发现会话日志", file=sys.stderr)
        return 1

    conn = get_db()
    prices = load_prices(conn)
    total_new = 0
    with conn:
        for path in files:
            total_new += sync_file(conn, path, prices, args.full)

    rows = conn.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0]
    print(f"同步完成：扫描 {len(files)} 个会话文件，新增 {total_new} 条，账本累计 {rows} 条")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
