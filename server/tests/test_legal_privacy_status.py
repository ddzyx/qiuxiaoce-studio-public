"""首次合意协议（只弹一次）与实时数据隐私态势接口回归测试。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
DATA_DIR = Path(tempfile.mkdtemp(prefix="qxc-legal-privacy-"))
os.environ["QXC_DATA_DIR"] = str(DATA_DIR)
sys.path[:0] = [str(ROOT), str(SERVER)]

from _iso import isolate  # noqa: E402

isolate(DATA_DIR)

from fastapi.testclient import TestClient  # noqa: E402
import app.main as main_mod  # noqa: E402
from app.services import settings_service  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def main() -> int:
    try:
        with TestClient(main_mod.app, base_url="http://127.0.0.1:8620") as client:
            print("== 1. 首次使用合意协议接口（只弹一次） ==")
            r1 = client.get("/api/system/legal-consent")
            d1 = r1.json()["data"]
            check("初始未确认时 accepted=false 且带 MIT", r1.status_code == 200 and d1["accepted"] is False and d1["license"] == "MIT", str(d1))

            r2 = client.post("/api/system/legal-consent", json={"version": d1["current_version"]})
            d2 = r2.json()["data"]
            check("提交确认后 accepted=true 且记录版本号", r2.status_code == 200 and d2["accepted"] is True and d2["accepted_version"] == d1["current_version"], str(d2))

            r3 = client.get("/api/system/legal-consent")
            check("再次读取保持 accepted=true（不再弹窗）", r3.json()["data"]["accepted"] is True)

            print("== 2. 实时数据隐私与流向态势接口 ==")
            p1 = client.get("/api/system/privacy-status").json()["data"]
            check("默认关闭遥测/同步/云数据源时返回 pure_local（纯本地运行）", p1["mode"] == "pure_local" and p1["label"] == "纯本地运行" and len(p1["items"]) == 5, str(p1))

            settings_service.set_datasource([{"id": "builtin-qxc-cloud", "enabled": True}], "primary_only")
            p2 = client.get("/api/system/privacy-status").json()["data"]
            check("启用云端数据源时切为 local_with_cloud_data（本地保存 · 云端取数）", p2["mode"] == "local_with_cloud_data" and p2["cloud_datasource_enabled"] is True, str(p2))

            settings_service.set_privacy({"sync_enabled": True})
            p3 = client.get("/api/system/privacy-status").json()["data"]
            check("开启云同步时切为 cloud_sync（已开启云端同步）", p3["mode"] == "cloud_sync" and p3["sync_enabled"] is True, str(p3))
    finally:
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
