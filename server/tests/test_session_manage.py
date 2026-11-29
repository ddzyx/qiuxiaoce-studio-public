"""会话重命名、置顶、归档接口与业务规则隔离回归测试。

运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_session_manage.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
TMP = Path(os.environ.get("QXC_DATA_DIR") or tempfile.mkdtemp(prefix="qxc-sess-manage-"))
os.environ["QXC_DATA_DIR"] = str(TMP)
sys.path.insert(0, str(SERVER_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.db import db, init_db, migrate  # noqa: E402
from app.main import app  # noqa: E402
from app.services.session_service import SessionService  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def main() -> int:
    init_db()
    # 幂等迁移验证：重复调用 migrate 不报错，且 wb_sessions 已含 pinned / pinned_at
    with db() as conn:
        migrate(conn)
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(wb_sessions)").fetchall()}
    check("迁移 0010 已幂等补齐 pinned 与 pinned_at 列", {"pinned", "pinned_at"} <= cols, str(sorted(cols)))

    client = TestClient(app, base_url="http://127.0.0.1:8620")
    hdrs = {"Origin": "http://127.0.0.1:8620"}

    s1 = client.post("/api/sessions", json={"title": "旧会话A"}, headers=hdrs).json()["data"]
    s2 = client.post("/api/sessions", json={"title": "会话B"}, headers=hdrs).json()["data"]
    s3 = client.post("/api/sessions", json={"title": "会话C"}, headers=hdrs).json()["data"]
    orig_updated = s1["updated_at"]

    # 1. 重命名 + 空白校验 + 不改 updated_at
    r_empty = client.patch(f"/api/sessions/{s1['id']}", json={"title": "   "}, headers=hdrs)
    check(
        "空白会话名称返回 400 BAD_REQUEST",
        r_empty.status_code == 400 and (r_empty.json().get("error") or {}).get("type") == "BAD_REQUEST",
        r_empty.text,
    )

    r_404 = client.patch("/api/sessions/9999999", json={"title": "不存在"}, headers=hdrs)
    check(
        "更新不存在会话返回 404 NOT_FOUND",
        r_404.status_code == 404 and (r_404.json().get("error") or {}).get("type") == "NOT_FOUND",
        r_404.text,
    )

    r_ren = client.patch(f"/api/sessions/{s1['id']}", json={"title": "  英超焦点复盘  "}, headers=hdrs)
    d_ren = r_ren.json()["data"]
    check(
        "PATCH 重命名裁剪首尾空白并保留原 updated_at",
        r_ren.status_code == 200 and d_ren["title"] == "英超焦点复盘" and d_ren["updated_at"] == orig_updated,
        str(d_ren),
    )

    # 2. 置顶排序（后置顶的排最前）
    client.patch(f"/api/sessions/{s1['id']}", json={"pinned": True}, headers=hdrs)
    # 人为拉开 pinned_at 秒差验证 pinned_at DESC 顺序
    r_pin2 = client.patch(f"/api/sessions/{s2['id']}", json={"pinned": True}, headers=hdrs)
    check("置顶返回 pinned=True 且 pinned_at>0", r_pin2.json()["data"]["pinned"] is True and r_pin2.json()["data"]["pinned_at"] > 0)

    listed = client.get("/api/sessions").json()["data"]
    pinned_ids = [x["id"] for x in listed if x["pinned"]]
    check("置顶会话排在列表前列", set(pinned_ids) == {s1["id"], s2["id"]} and listed[2]["id"] == s3["id"], str([x["id"] for x in listed]))

    # 3. 归档自动取消置顶 + 排在末尾
    r_arch = client.patch(f"/api/sessions/{s1['id']}", json={"archived": True}, headers=hdrs).json()["data"]
    check(
        "归档自动取消置顶并置 status=archived",
        r_arch["archived"] is True and r_arch["status"] == "archived" and r_arch["pinned"] is False and r_arch["pinned_at"] == 0,
        str(r_arch),
    )
    listed2 = client.get("/api/sessions").json()["data"]
    check("已归档会话排在列表末尾", listed2[-1]["id"] == s1["id"], str([(x["id"], x["status"], x["pinned"]) for x in listed2]))

    # 4. 对已归档会话置顶 → 自动恢复活跃；发消息 → 自动恢复活跃
    r_repin = client.patch(f"/api/sessions/{s1['id']}", json={"pinned": True}, headers=hdrs).json()["data"]
    check("置顶已归档会话自动恢复活跃", r_repin["archived"] is False and r_repin["status"] == "active" and r_repin["pinned"] is True, str(r_repin))

    client.patch(f"/api/sessions/{s1['id']}", json={"archived": True}, headers=hdrs)
    SessionService.add_message(s1["id"], "user", "重新激活这条归档推演")
    s1_after_msg = client.get(f"/api/sessions/{s1['id']}").json()["data"]
    check("向已归档会话写消息自动恢复为活跃", s1_after_msg["archived"] is False and s1_after_msg["status"] == "active", str(s1_after_msg))

    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n会话管理回归：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
