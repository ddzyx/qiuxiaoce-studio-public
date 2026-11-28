#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
球小策工作台用量账本查询 CLI（H07-A）

子命令：
    summary [--days N] [--model M]   用量汇总（调用数/tokens/费用/未计价项）
    records [--days N] [--limit N]   逐次调用流水
    sessions [--days N]              按会话聚合
    set-price MODEL --in X --out Y [--cache-read Z] [--cache-write W]
        [--status verified|unverified] [--note TEXT]
                                     登记/更新当前版本价格（默认 unverified）
    prices                           列出当前版本价格表

纪律：未核实价格的模型费用显示 NULL（标注「未计价」），禁止估算伪装精确费用。

最后更新：2026-10-03
"""

import argparse
import os
import sqlite3
import sys
import time

HARNESS_HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(HARNESS_HOME, "ledger", "usage_ledger.db")
PRICE_VERSION = "2026-10-dev"


def get_db() -> sqlite3.Connection:
    """打开账本库（只读语义由调用方保证）。"""
    if not os.path.exists(DB_PATH):
        print("账本库不存在，先运行 ledger/sync.py", file=sys.stderr)
        sys.exit(1)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def since_ms(days: int) -> int:
    """N 天前的 epoch 毫秒。"""
    return int((time.time() - days * 86400) * 1000)


def cmd_summary(conn, days: int, model: str = None) -> None:
    """用量汇总：按模型分组，区分已计价/未计价。"""
    where, params = "event_time >= ?", [since_ms(days)]
    if model:
        where += " AND model = ?"
        params.append(model)
    rows = conn.execute(
        f"""SELECT model, price_status,
                   COUNT(*) AS calls,
                   SUM(input_tokens) AS in_tok,
                   SUM(output_tokens) AS out_tok,
                   SUM(cache_read_tokens) AS cr_tok,
                   SUM(cache_write_tokens) AS cw_tok,
                   SUM(cost_cny) AS cost
            FROM usage_ledger WHERE {where}
            GROUP BY model, price_status ORDER BY calls DESC""",
        params,
    ).fetchall()
    if not rows:
        print("无记录")
        return
    print(f"近 {days} 天用量汇总" + (f"（模型 {model}）" if model else ""))
    print(f"{'模型':<26}{'调用':>6}{'输入':>12}{'输出':>10}{'缓存读':>12}{'费用(元)':>12}  计价状态")
    for r in rows:
        cost = f"{r['cost']:.4f}" if r["cost"] is not None else "—"
        print(
            f"{(r['model'] or '?'):<26}{r['calls']:>6}{r['in_tok']:>12,}"
            f"{r['out_tok']:>10,}{r['cr_tok']:>12,}{cost:>12}  {r['price_status']}"
        )


def cmd_records(conn, days: int, limit: int) -> None:
    """逐次调用流水（最新在前）。"""
    rows = conn.execute(
        """SELECT event_time, session_id, turn, step, model,
                  input_tokens, output_tokens, cache_read_tokens, cost_cny, request_id
           FROM usage_ledger WHERE event_time >= ?
           ORDER BY event_time DESC LIMIT ?""",
        (since_ms(days), limit),
    ).fetchall()
    print(f"近 {days} 天调用流水（最多 {limit} 条）")
    for r in rows:
        ts = time.strftime("%m-%d %H:%M:%S", time.localtime(r["event_time"] / 1000))
        cost = f"{r['cost_cny']:.4f}" if r["cost_cny"] is not None else "未计价"
        print(
            f"{ts}  {r['session_id'][:20]}…  t{r['turn']}s{r['step']}  "
            f"{r['model']:<24} in={r['input_tokens']:>7,} out={r['output_tokens']:>6,} "
            f"cr={r['cache_read_tokens']:>9,}  {cost}  req={r['request_id'] or '—'}"
        )


def cmd_sessions(conn, days: int) -> None:
    """按会话聚合用量。"""
    rows = conn.execute(
        """SELECT session_id, COUNT(*) calls, MIN(event_time) t0, MAX(event_time) t1,
                  SUM(input_tokens + cache_read_tokens + cache_write_tokens) in_all,
                  SUM(output_tokens) out_all, SUM(cost_cny) cost
           FROM usage_ledger WHERE event_time >= ?
           GROUP BY session_id ORDER BY t1 DESC LIMIT 30""",
        (since_ms(days),),
    ).fetchall()
    print(f"近 {days} 天会话用量")
    for r in rows:
        ts = time.strftime("%m-%d %H:%M", time.localtime(r["t1"] / 1000))
        span_min = (r["t1"] - r["t0"]) / 60000
        cost = f"{r['cost']:.4f}" if r["cost"] is not None else "未计价"
        print(
            f"{r['session_id'][:26]:<28} {r['calls']:>3} 次  输入合计 {r['in_all']:>10,}  "
            f"输出 {r['out_all']:>7,}  {cost}  {ts}（{span_min:.0f} 分钟）"
        )


def cmd_set_price(conn, args) -> None:
    """登记/更新当前版本模型价格。默认 unverified，核实后才可标 verified。"""
    conn.execute(
        """INSERT INTO model_prices
             (model, input_per_m, output_per_m, cache_read_per_m, cache_write_per_m,
              status, version, note, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?, datetime('now','localtime'), datetime('now','localtime'))
           ON CONFLICT(model, version) DO UPDATE SET
             input_per_m=excluded.input_per_m, output_per_m=excluded.output_per_m,
             cache_read_per_m=excluded.cache_read_per_m,
             cache_write_per_m=excluded.cache_write_per_m,
             status=excluded.status, note=excluded.note,
             updated_at=datetime('now','localtime')""",
        (args.model, args.input, args.output, args.cache_read, args.cache_write,
         args.status, PRICE_VERSION, args.note),
    )
    conn.commit()
    print(f"已登记 {args.model} 价格（{PRICE_VERSION}，{args.status}）。"
          "重新运行 ledger/sync.py --full 后费用生效。")


def cmd_prices(conn) -> None:
    """列出当前版本价格表。"""
    rows = conn.execute(
        "SELECT * FROM model_prices WHERE version = ? ORDER BY model", (PRICE_VERSION,)
    ).fetchall()
    if not rows:
        print(f"价格表（{PRICE_VERSION}）为空——所有模型按未计价处理")
        return
    print(f"价格表（{PRICE_VERSION}），单位：元/百万 tokens")
    for r in rows:
        print(
            f"{r['model']:<26} in={r['input_per_m']} out={r['output_per_m']} "
            f"cr={r['cache_read_per_m']} cw={r['cache_write_per_m']}  "
            f"{r['status']}  {r['note'] or ''}"
        )


def main() -> int:
    """入口。"""
    p = argparse.ArgumentParser(description="球小策用量账本查询")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("summary", help="用量汇总")
    s.add_argument("--days", type=int, default=7)
    s.add_argument("--model")

    s = sub.add_parser("records", help="逐次流水")
    s.add_argument("--days", type=int, default=7)
    s.add_argument("--limit", type=int, default=50)

    s = sub.add_parser("sessions", help="按会话聚合")
    s.add_argument("--days", type=int, default=7)

    s = sub.add_parser("set-price", help="登记模型价格")
    s.add_argument("model")
    s.add_argument("--input", type=float, required=True)
    s.add_argument("--output", type=float, required=True)
    s.add_argument("--cache-read", type=float, default=None)
    s.add_argument("--cache-write", type=float, default=None)
    s.add_argument("--status", choices=["verified", "unverified"], default="unverified")
    s.add_argument("--note")

    sub.add_parser("prices", help="列出价格表")

    args = p.parse_args()
    conn = get_db()
    if args.cmd == "summary":
        cmd_summary(conn, args.days, args.model)
    elif args.cmd == "records":
        cmd_records(conn, args.days, args.limit)
    elif args.cmd == "sessions":
        cmd_sessions(conn, args.days)
    elif args.cmd == "set-price":
        cmd_set_price(conn, args)
    elif args.cmd == "prices":
        cmd_prices(conn)
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
