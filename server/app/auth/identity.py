"""本地身份文件：data/auth/identity.json（字段示例见同目录 identity.example.json）。

identity_type: local_dev（默认）/ wp_linked（已绑定球小策账号）
auth_status:   unlinked / pending / linked / expired
"""
import json
from datetime import datetime, timezone, timedelta

from ..config import DATA_DIR

IDENTITY_FILE = DATA_DIR / "auth" / "identity.json"

_TZ = timezone(timedelta(hours=8))


def _now() -> str:
    return datetime.now(_TZ).isoformat(timespec="seconds")


def load_identity() -> dict:
    """读取身份；缺失时初始化为本地开发身份。"""
    try:
        data = json.loads(IDENTITY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("identity_type"):
            return data
    except Exception:  # noqa: BLE001
        pass
    return _defaults()


def _defaults() -> dict:
    return {
        "identity_type": "local_dev",
        "display_name": "本地用户",
        "role": "owner",
        "created_at": _now(),
        "wp_user_id": None,
        "auth_status": "unlinked",
    }


def save_identity(**updates) -> dict:
    """局部更新身份字段并原子落盘（临时文件 + os.replace）。"""
    import os

    data = load_identity()
    data.update(updates)
    auth_dir = IDENTITY_FILE.parent
    auth_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = IDENTITY_FILE.with_name(IDENTITY_FILE.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, IDENTITY_FILE)
    return data
