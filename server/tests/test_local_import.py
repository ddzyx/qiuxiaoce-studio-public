"""本地数据导入服务回归：五步流程、各类校验失败、整批撤销、XLSX 公式不执行。

覆盖：
1. 五步流程（选文件 → 识别表与映射 → 预览校验 → 确认导入 → 报告/撤销）；
2. 校验四类失败：必填缺失、日期格式、比分（数字）非数字、重复主键（文件内 + 库内跳过）；
3. 整批撤销只删本批写入的行，不影响其他批次；
4. 安全边界：XLSX 公式不求值、带宏工作簿拒绝、>50MB 拒绝、扩展名白名单、批次 id 目录穿越；
5. JSON / SQLite 两种格式可导入，模板 CSV 可生成。

运行方式：
    cd server && .venv/bin/python tests/test_local_import.py
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(SERVER_DIR / "tests"))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


TMP = Path(tempfile.mkdtemp(prefix="qxc-local-import-"))
from _iso import isolate  # noqa: E402

isolate(TMP)

from app.contract import QxcError  # noqa: E402
from app.db import init_db  # noqa: E402
from app.services import local_import_service as svc  # noqa: E402

init_db()

FIXTURES_CSV = """fixture_id,date,league_id,season,kickoff_ts,home_team_id,away_team_id,home_goals,away_goals,status
F2001,2026-06-01,L9,2026,2026-06-01T19:30:00+08:00,U01,U02,3,0,finished
F2002,2026-06-01,L9,2026,2026-06-01T21:45:00+08:00,U03,U04,1,1,finished
F2003,2026-06-08,L9,2026,2026-06-08T19:30:00+08:00,U01,U03,,,scheduled
"""
TEAMS_CSV = """team_id,name,name_zh,country,league_id
U01,银河矿工,银河矿工,虚构国,L9
U02,极地猎手,极地猎手,虚构国,L9
U03,赤沙骑兵,赤沙骑兵,虚构国,L9
U04,深蓝信天翁,深蓝信天翁,虚构国,L9
"""


def expect_error(code: str, fn, *args, **kwargs) -> None:
    """断言某次调用抛出指定错误码。"""
    try:
        fn(*args, **kwargs)
    except QxcError as exc:
        check(f"{code} 被正确抛出", exc.err_type == code, f"实际 {exc.err_type}: {exc}")
        return
    check(f"{code} 被正确抛出", False, "没有抛异常")


# ---------------------------------------------------------------------------
print("== 1. 五步流程 ==")
# ---------------------------------------------------------------------------
view = svc.upload("teams.csv", TEAMS_CSV.encode("utf-8"))
check("第 1-2 步：识别出 teams 表", view["table"] == "teams", str(view["table"]))
check("第 2 步：自动建立字段映射（team_id/name/league_id）",
      {"team_id", "name", "league_id"} <= set(view["mapping"]), str(view["mapping"]))
check("第 3 步：预览只给前 50 行且带校验结果",
      len(view["preview"]) <= 50 and view["validation"]["ok"], json.dumps(view["validation"])[:200])
check("校验通过时 importable 等于总行数", view["importable"] == view["total_rows"] == 4,
      f'{view["importable"]}/{view["total_rows"]}')

# 手改映射：把 name_zh 也接上（示例：用户觉得自动识别不满意）
changed = svc.set_mapping(view["batch_id"], mapping=dict(view["mapping"], name_zh="name"))
check("第 3 步（手改）：映射更新后重新校验通过",
      changed["mapping"].get("name_zh") == "name" and changed["validation"]["ok"], str(changed)[:200])
expect_error("LOCAL_IMPORT_MAPPING_INVALID", svc.set_mapping, view["batch_id"],
             mapping={"不存在的字段": "name"})

report = svc.commit(view["batch_id"])
check("第 4 步：导入 4 行且无跳过", report["inserted"] == 4 and report["skipped"] == 0, str(report)[:200])
check("第 4 步：报告里带表类型与撤销提示",
      report["table"] == "teams" and "revert" in report["revert_hint"], str(report)[:200])

summary = svc.summary()
check("第 5 步：概览里 teams 表有 4 行", summary["tables"]["teams"]["rows"] == 4, str(summary["tables"])[:200])
check("第 5 步：最近批次可查", (summary.get("last_batch") or {}).get("status") == "committed",
      str(summary.get("last_batch"))[:160])

expect_error("LOCAL_IMPORT_BATCH_COMMITTED", svc.commit, view["batch_id"])

fixtures_view = svc.upload("fixtures.csv", FIXTURES_CSV.encode("utf-8"))
check("赛程表识别成功", fixtures_view["table"] == "fixtures", str(fixtures_view["table"]))
fixtures_report = svc.commit(fixtures_view["batch_id"])
check("赛程导入 3 行", fixtures_report["inserted"] == 3, str(fixtures_report)[:200])

reverted = svc.revert(fixtures_view["batch_id"])
check("撤销赛程批次：删掉 3 行", reverted["removed"] == 3 and reverted["status"] == "reverted",
      str(reverted)[:160])
check("撤销只影响本批（球队 4 行仍在）", svc.summary()["tables"]["teams"]["rows"] == 4,
      str(svc.summary()["tables"])[:200])
check("撤销后赛程表清空", svc.summary()["tables"]["fixtures"]["rows"] == 0,
      str(svc.summary()["tables"])[:200])
expect_error("LOCAL_IMPORT_BATCH_NOT_COMMITTED", svc.revert, fixtures_view["batch_id"])

# ---------------------------------------------------------------------------
print("== 2. 校验失败：必填缺失 / 日期格式 / 数字 / 重复主键 ==")
# ---------------------------------------------------------------------------
missing_required = """fixture_id,date,home_team_id,away_team_id
F3001,,U01,U02
"""
view = svc.upload("bad_required.csv", missing_required.encode("utf-8"))
types = {i["type"] for i in view["validation"]["issues"]}
check("必填缺失 → REQUIRED_MISSING", "REQUIRED_MISSING" in types, str(view["validation"])[:200])
check("校验不通过时 importable=0", view["importable"] == 0, str(view["importable"]))
expect_error("LOCAL_IMPORT_VALIDATION_FAILED", svc.commit, view["batch_id"])

bad_date = """fixture_id,date,home_team_id,away_team_id
F3002,2026/06/01,U01,U02
"""
view = svc.upload("bad_date.csv", bad_date.encode("utf-8"))
check("日期格式错 → INVALID_DATE",
      any(i["type"] == "INVALID_DATE" for i in view["validation"]["issues"]),
      str(view["validation"])[:200])

bad_number = """fixture_id,date,home_team_id,away_team_id,home_goals,away_goals
F3003,2026-06-01,U01,U02,胜,负
"""
view = svc.upload("bad_number.csv", bad_number.encode("utf-8"))
check("比分非数字 → INVALID_NUMBER",
      any(i["type"] == "INVALID_NUMBER" for i in view["validation"]["issues"]),
      str(view["validation"])[:200])

dup_in_file = """fixture_id,date,home_team_id,away_team_id
F3004,2026-06-01,U01,U02
F3004,2026-06-02,U03,U04
"""
view = svc.upload("dup_in_file.csv", dup_in_file.encode("utf-8"))
check("文件内主键重复 → DUPLICATE_KEY",
      any(i["type"] == "DUPLICATE_KEY" for i in view["validation"]["issues"]),
      str(view["validation"])[:200])
check("重复主键时只保留一行可导入", view["importable"] == 1, str(view["importable"]))

# 与库内已有主键重复 → 导入时跳过并记原因（不覆盖旧数据）
view = svc.upload("fixtures_again.csv", FIXTURES_CSV.encode("utf-8"))
first = svc.commit(view["batch_id"])
view2 = svc.upload("fixtures_again2.csv", FIXTURES_CSV.encode("utf-8"))
second = svc.commit(view2["batch_id"])
check("库内主键已存在时第二轮全部跳过",
      second["inserted"] == 0 and second["skipped"] == 3, str(second)[:200])
check("跳过原因写清「主键已存在（跳过，不覆盖已有数据）」",
      second["skipped_detail"] and "主键已存在" in second["skipped_detail"][0]["reason"],
      str(second["skipped_detail"])[:200])
check("第一轮正常写入 3 行（旧数据未被覆盖）",
      first["inserted"] == 3 and svc.summary()["tables"]["fixtures"]["rows"] == 3,
      str(svc.summary()["tables"])[:160])

# ---------------------------------------------------------------------------
print("== 3. XLSX / JSON / SQLite / 模板 ==")
# ---------------------------------------------------------------------------
import openpyxl  # noqa: E402

xlsx_path = TMP / "injuries.xlsx"
wb = openpyxl.Workbook()
ws = wb.active
ws.append(["team_id", "player_name", "snapshot_date", "injury_type", "status"])
ws.append(["U01", "测试球员甲", "2026-06-01", "肌肉", "out"])
# 公式单元格：openpyxl 不保存缓存值，导入侧 data_only=True 只能读到 None —— 绝不能被求值
ws.append(["U02", "=1+1", "2026-06-01", "未知", "out"])
wb.save(xlsx_path)
wb.close()

view = svc.upload("injuries.xlsx", xlsx_path.read_bytes())
check("XLSX 识别为 injuries 表", view["table"] == "injuries", str(view["table"]))
check("XLSX 公式不被求值（公式格读成空 → 必填缺失）",
      any(i["type"] == "REQUIRED_MISSING" and i["field"] == "player_name"
          for i in view["validation"]["issues"]),
      str(view["validation"])[:240])
check("XLSX 里没有出现公式计算结果（不会把 =1+1 变成 2）",
      not any(str(row.get("player_name")) == "2" for row in view["preview"]),
      str(view["preview"])[:200])
xlsx_report = svc.commit(view["batch_id"])
check("XLSX 只导入合法行（1 行）", xlsx_report["inserted"] == 1, str(xlsx_report)[:200])

# 带宏工作簿直接拒绝
macro_path = TMP / "macro.xlsm"
wb2 = openpyxl.Workbook()
wb2.active.append(["team_id", "player_name"])
wb2.save(macro_path)
wb2.close()
expect_error("LOCAL_IMPORT_FORMAT_UNSUPPORTED", svc.upload, "macro.xlsm", macro_path.read_bytes())

json_payload = json.dumps({"leagues": [{"league_id": "L9", "name": "虚构联赛",
                                       "name_zh": "虚构联赛", "season": "2026"}]},
                          ensure_ascii=False).encode("utf-8")
view = svc.upload("leagues.json", json_payload)
check("JSON 识别为 leagues 表且校验通过",
      view["table"] == "leagues" and view["validation"]["ok"], str(view)[:220])
check("JSON 导入 1 行联赛", svc.commit(view["batch_id"])["inserted"] == 1, "")

sqlite_path = TMP / "external.sqlite"
conn = sqlite3.connect(sqlite_path)
conn.execute("CREATE TABLE squads (team_id TEXT, player_name TEXT, number INTEGER, position TEXT)")
conn.execute("INSERT INTO squads VALUES ('U01', '球员乙', 9, 'FW')")
conn.commit()
conn.close()
view = svc.upload("external.sqlite", sqlite_path.read_bytes())
check("SQLite 识别为 squads 表且校验通过",
      view["table"] == "squads" and view["validation"]["ok"], str(view)[:220])
check("SQLite 导入 1 行名单", svc.commit(view["batch_id"])["inserted"] == 1, "")

filename, content = svc.template_csv("fixtures")
check("模板 CSV 文件名与表名一致", filename == "fixtures.csv", filename)
check("模板 CSV 仅第 1 行为干净表头（取消第 2 行中文说明）",
      len(content.splitlines()) == 1 and content.splitlines()[0].startswith("fixture_id,date"),
      repr(content.splitlines()))
_fn2, sample_content = svc.template_csv("fixtures", sample=True)
check("模板 CSV ?sample=1 带 2 行纯虚构示范数据",
      len(sample_content.splitlines()) == 3 and "F_SIM_101" in sample_content,
      repr(sample_content.splitlines()))
xlsx_name, xlsx_bytes = svc.template_wide_reference_xlsx()
check("wide_reference.xlsx 可生成且为合法 xlsx",
      xlsx_name == "wide_reference.xlsx" and len(xlsx_bytes) > 1000, str(len(xlsx_bytes)))
expect_error("LOCAL_IMPORT_TABLE_UNKNOWN", svc.template_csv, "not_a_table")
tpl_info = svc.templates()
check("模板清单覆盖七张标准表且含单表头与扩展指南",
      len(tpl_info.get("tables") or []) == 7 and tpl_info.get("single_header") is True
      and "extension_guide" in tpl_info and "wide_reference" in tpl_info,
      str(tpl_info)[:200])

# ---------------------------------------------------------------------------
print("== 4. 安全边界：大小 / 格式 / 路径 ==")
# ---------------------------------------------------------------------------
original_limit = svc.MAX_FILE_BYTES
svc.MAX_FILE_BYTES = 1024
try:
    expect_error("LOCAL_IMPORT_FILE_TOO_LARGE", svc.upload, "big.csv", b"a" * 2048)
finally:
    svc.MAX_FILE_BYTES = original_limit
expect_error("LOCAL_IMPORT_FORMAT_UNSUPPORTED", svc.upload, "notes.txt", b"a,b\n1,2\n")
expect_error("LOCAL_IMPORT_BATCH_NOT_FOUND", svc.batch_view, "../../etc/passwd")
expect_error("LOCAL_IMPORT_BATCH_NOT_FOUND", svc.batch_view, "00000000000000ff")
check("上传文件全部落在插件私有目录内",
      all(str(p).startswith(str(svc._plugin_data_dir())) for p in svc._uploads_dir().iterdir()),
      str(svc._uploads_dir()))

# ---------------------------------------------------------------------------
print("== 5. 只有球队名/联赛名的赛程表 ==")
# ---------------------------------------------------------------------------
names_csv = ("比赛日期,联赛名称,主队,客队,主队进球,客队进球,状态\n"
             "2026-09-12,测试名称联赛,名称甲队,名称乙队,2,1,完场\n"
             "2026-09-19,测试名称联赛,名称乙队,名称甲队,0,0,完场\n").encode("utf-8")
view = svc.upload("names.csv", names_csv)
check("无 ID 列的赛程可识别且全部可导入",
      view["table"] == "fixtures" and view["importable"] == 2 and not view["validation"]["issues"],
      str(view["validation"])[:300])
check("界面标明由名称派生的列", set(view.get("derived_from_names") or []) == {"主队", "客队", "联赛名称"},
      str(view.get("derived_from_names")))
result = svc.commit(view["batch_id"])
conn = sqlite3.connect(svc.db_path())
teams = dict(conn.execute("SELECT name, team_id FROM teams WHERE name IN ('名称甲队','名称乙队')").fetchall())
check("按名称自动补建球队", len(teams) == 2 and all(v.startswith("team-") for v in teams.values()), str(teams))
check("同名同 ID（两场比赛指向同一球队）",
      conn.execute("SELECT COUNT(DISTINCT home_team_id) FROM fixtures WHERE import_batch_id = ?",
                   (view["batch_id"],)).fetchone()[0] == 2)
again = svc.commit(svc.upload("names.csv", names_csv)["batch_id"])
check("同一份表重复导入按派生比赛 ID 跳过", again["inserted"] == 0 and again["skipped"] == 2, str(again)[:200])
svc.revert(view["batch_id"])
check("撤销同时删除本批补建的球队",
      conn.execute("SELECT COUNT(*) FROM teams WHERE name IN ('名称甲队','名称乙队')").fetchone()[0] == 0)
conn.close()

batches = svc.list_batches(50)
check("批次报告可列出（含状态与成功数）",
      batches and all({"batch_id", "status", "inserted", "skipped"} <= set(b) for b in batches),
      str(batches[:1])[:200])

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n本地数据导入：通过 {passed}，失败 {failed}")
sys.exit(1 if failed else 0)
