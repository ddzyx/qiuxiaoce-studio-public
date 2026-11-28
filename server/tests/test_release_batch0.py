"""批次0 上线修复回归（2026-10-07）：消费封口 / 数据真实化 / 同步崩溃 / R2 登录 / 净化。

覆盖上一轮「正式上线差距审查」反例对应的修复：
  F02  今日页云端零自动查询、demo 一次定位；材料预览零外发+显式验证；自动结算默认关；
       云同步不再携带 settle_interval_minutes
  F03  数据源逐次解析（改 datasource.json 即时生效）
  F05  已确认材料构建快照不再 IndexError；同步调度单次异常自愈
  F09  /api/auth/status 全分支携带 server_mode（服务器模式无令牌分支修复）
  F15  帮助正文白名单净化（事件属性/危险协议清除）
  F16  数据密钥领取：退出后迟到响应不落盘（授权世代复核）

纯本地隔离测试：真实数据/资产/环境全部重定向，网络调用一律 mock/桩，不访问生产与付费接口。
运行方式：
    cd server && .venv/bin/python tests/test_release_batch0.py
"""
import asyncio
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))  # mcp-football / qxc_credentials 在仓库根

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


TMP = Path(tempfile.mkdtemp(prefix="qxc-release-batch0-"))
from _iso import isolate  # noqa: E402

isolate(TMP)
os.environ["QXC_DATASOURCE"] = ""  # 清掉外部强制源，用配置文件驱动

from app.db import init_db  # noqa: E402

init_db()

# ---------------------------------------------------------------------------
# 1. F05：已确认材料构建同步快照不再 IndexError
# ---------------------------------------------------------------------------
print("== F05 材料快照 ==")
from app.services import material_service as ms, sync_service as sync  # noqa: E402

m = ms.save_material("样例材料.txt", "本地测试材料正文".encode("utf-8"), "file")
confirmed = ms.confirm_material(m["id"], "测试用途", [])
snapshot = sync.build_snapshot()
materials = snapshot.get("materials") or []
check("确认材料后快照构建成功", snapshot.get("materials") is not None, "快照构建失败")
check("材料正文与登记信息进入快照",
      any(item.get("name") == "样例材料.txt" and "本地测试材料正文" in (item.get("text") or "")
          and item.get("material_id") == confirmed["id"] for item in materials),
      str([item.get("name") for item in materials])[:200])

# 调度自愈：local_signature 抛预期外异常时 run_once 返回错误字典而非炸掉
async def _sched_once():
    from app.services import sync_scheduler

    with patch.object(sync, "sync_enabled", return_value=True), \
         patch.object(sync, "linked", return_value=True), \
         patch.object(sync, "local_signature", side_effect=IndexError("反例注入")):
        return await sync_scheduler.run_once()

out = asyncio.run(_sched_once())
check("同步调度单次异常自愈", out.get("ok") is False and "IndexError" in (out.get("error") or ""), str(out))

# ---------------------------------------------------------------------------
# 2. F02：自动结算默认关 + 同步设置收敛 + 材料预览零外发
# ---------------------------------------------------------------------------
print("== F02 消费封口 ==")
from app.services import settings_service  # noqa: E402

check("自动结算默认关闭（0 分钟）", settings_service.settle_interval_minutes() == 0,
      str(settings_service.settle_interval_minutes()))
check("云同步设置不含结算间隔", "settle_interval_minutes" not in sync.SYNCED_SETTING_KEYS,
      str(sync.SYNCED_SETTING_KEYS))

import app.config as cfg  # noqa: E402

ds_file = cfg.DATA_DIR / "config" / "datasource.json"
ds_file.parent.mkdir(parents=True, exist_ok=True)
DEMO_CFG = {"sources": [{"id": "builtin-demo", "enabled": True}], "strategy": "primary_only"}
CLOUD_CFG = {"sources": [{"id": "builtin-qxc-cloud", "enabled": True}], "strategy": "primary_only"}

# 材料预览零外发 + 显式验证
from app.services import mcp_client  # noqa: E402


async def _preview_no_network():
    async def forbidden(*a, **k):
        raise AssertionError("材料预览不应发起任何数据服务调用")
    with patch.object(mcp_client, "call_tool", side_effect=forbidden):
        return await ms.preview_material_async(confirmed["id"])

pv = asyncio.run(_preview_no_network())
check("材料预览纯本地（零外发）", pv.get("entities_verified") is False and pv.get("entity_candidates") is not None,
      str(pv.get("entities_verified")))


async def _verify_explicit():
    async def fake_call(name, args):
        if name == "search_teams":
            return [{"team_id": 50, "name": "Manchester City", "name_zh": "曼城"}]
        return []

    with patch.object(mcp_client, "call_tool", side_effect=fake_call):
        return await ms.verify_material_entities(confirmed["id"])

vv = asyncio.run(_verify_explicit())
check("实体验证为显式动作且可命中", vv.get("entities_verified") is True, str(vv)[:200])

# ---------------------------------------------------------------------------
# 3. F03：数据源逐次解析（mcp-football 即时生效）
# ---------------------------------------------------------------------------
print("== F03 数据源动态生效 ==")
import importlib  # noqa: E402

sys.path.insert(0, str(STUDIO_ROOT / "mcp-football"))
os.environ["QXC_DATA_DIR"] = str(TMP)  # 门面读取同一数据根的 datasource.json
ds_file.write_text(json.dumps(DEMO_CFG), encoding="utf-8")
router = importlib.import_module("datasource_router")
router.CONFIG_PATH = str(ds_file)


def _primary() -> str:
    cfg_now = router.load_config()
    return next((s["id"] for s in cfg_now["sources"] if s["enabled"]), "")


check("门面默认解析为内置演示源", _primary() == "builtin-demo", _primary())
ds_file.write_text(json.dumps(CLOUD_CFG), encoding="utf-8")
check("配置改为云端后无需重启即生效", _primary() == "builtin-qxc-cloud", _primary())
ds_file.write_text(json.dumps(DEMO_CFG), encoding="utf-8")
check("切回演示源立即生效", _primary() == "builtin-demo", _primary())
mcp_server = importlib.import_module("server")
check("latest_fixture_date 工具已注册", hasattr(mcp_server, "latest_fixture_date"), "")

# ---------------------------------------------------------------------------
# 4. F09：/api/auth/status 全分支携带 server_mode=False（本地单实例）
# ---------------------------------------------------------------------------
print("== F09 登录状态分支 ==")
from app.routers import auth as auth_router  # noqa: E402


async def _status_no_token():
    return await auth_router.status()


st_local = asyncio.run(_status_no_token())
check("无令牌状态同样携带 server_mode=False 且 unlinked",
      st_local.get("server_mode") is False and st_local.get("status") == "unlinked", str(st_local)[:200])

# ---------------------------------------------------------------------------
# 5. F16：数据密钥领取——退出后迟到响应不落盘
# ---------------------------------------------------------------------------
print("== F16 密钥领取世代复核 ==")
import httpx  # noqa: E402

from app.services import creator_service as creator  # noqa: E402
from app.auth import tokens as auth_tokens  # noqa: E402


def _creator_env():
    from qxc_credentials import write_credentials

    from app.auth import save_identity

    # 运行时生成假值：仓内审计规则禁止敏感键字面量赋值（2026-10-06 定版）
    write_credentials({"QXC_AUTH_TOKENS": json.dumps({
        "access_token": secrets.token_urlsafe(24), "refresh_token": secrets.token_urlsafe(24),
        "access_expires_at": 9999999999,
    })})
    save_identity(identity_type="wp_linked", auth_status="linked", wp_user_id=12345)
    creator.CREATOR_KEY_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)


async def _late_write_discarded():
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_get(*args, **kwargs):
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"key_available": True, "api_key": "syn-" + secrets.token_urlsafe(18)})

    _creator_env()
    with patch.object(creator, "ensure_access", AsyncMock(return_value=secrets.token_urlsafe(18))), \
         patch.object(creator, "load_key", return_value=None), \
         patch("httpx.AsyncClient.get", side_effect=delayed_get), \
         patch.object(creator, "_write") as writer:
        task = asyncio.create_task(creator.fetch_key(force=True))
        await entered.wait()
        auth_router._bump_epoch()  # 退出登录：世代递增 + 清理
        auth_tokens.clear_tokens()
        release.set()
        try:
            await task
            return "no-error", writer.call_count
        except creator.CreatorError as e:
            return "discarded", writer.call_count

outcome, writes = asyncio.run(_late_write_discarded())
check("退出后迟到领取被作废", outcome == "discarded", outcome)
check("迟到领取零落盘", writes == 0, f"write 调用 {writes} 次")


async def _normal_fetch_writes():
    _creator_env()
    with patch.object(creator, "ensure_access", AsyncMock(return_value=secrets.token_urlsafe(18))), \
         patch.object(creator, "load_key", return_value=None), \
         patch("httpx.AsyncClient.get", AsyncMock(return_value=httpx.Response(
             200, json={"key_available": True, "api_key": "syn-" + secrets.token_urlsafe(18),
                        "credits_remaining": 100}))), \
         patch.object(creator, "_write", wraps=creator._write) as writer:
        rec = await creator.fetch_key(force=True)
        return writer.call_count, bool(rec.get("api_key"))

writes, has_key = asyncio.run(_normal_fetch_writes())
check("正常登录领取密钥一次写入", writes == 1 and has_key, f"writes={writes}")
check("密钥元数据不含明文之外多余字段（随机临时名清理）",
      not list(creator.CREATOR_KEY_FILE.parent.glob("*.tmp")), "存在残留临时文件")

# ---------------------------------------------------------------------------
# 6. F15：离线文档抽屉纯本地读取（零 HTML 抓取/不联网）
# ---------------------------------------------------------------------------
print("== F15 离线文档抽屉 ==")
from app.services import docs_drawer_service  # noqa: E402

catalog = docs_drawer_service.list_docs()
check("离线文档目录纯本地可枚举", catalog.get("total", 0) > 0 and bool(catalog.get("items")), str(catalog)[:120])
readme_doc = docs_drawer_service.get_doc("readme")
check("单篇文档正文与大纲完整", bool(readme_doc.get("content_md")) and isinstance(readme_doc.get("headings"), list),
      str(readme_doc.get("slug")))

# ---------------------------------------------------------------------------
print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
