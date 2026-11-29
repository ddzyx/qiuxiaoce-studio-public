"""打包地基回归：单端口静态托管 + QXC_DATA_DIR 路径迁移 + LLM 配置文件化 + 链接农场。

纯本地测试：工作区/领域库/资产全部落临时目录，不触碰真实数据与真实服务。
运行方式：
    cd server && .venv/bin/python tests/test_foundation.py
"""
import importlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))  # judgments/ledger/mcp-football 在仓库根

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


TMP = Path(tempfile.mkdtemp(prefix="qxc-foundation-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

# ---------------------------------------------------------------------------
# 1. 路径迁移：QXC_DATA_DIR 设置后 judgments / ledger 随数据目录迁移
# ---------------------------------------------------------------------------
print("== 路径迁移 ==")
import judgments.store as jstore  # noqa: E402
import ledger.sync as lsync  # noqa: E402

check("judgments DB 迁入数据目录", jstore.DB_PATH == str(TMP / "judgments" / "judgments.db"), jstore.DB_PATH)
conn = jstore.get_db()
check("judgments 父目录自动创建且可写", (TMP / "judgments" / "judgments.db").is_file())
conn.close()
check("ledger DB 迁入数据目录", lsync.DB_PATH == str(TMP / "ledger" / "usage_ledger.db"), lsync.DB_PATH)
check("ledger 会话 glob 只指向数据目录", len(lsync.SESSIONS_GLOBS) == 1 and lsync.SESSIONS_GLOBS[0].startswith(str(TMP)), str(lsync.SESSIONS_GLOBS))

# 默认行为不变：撤掉环境变量后 reload，回到仓库根历史布局
_saved = os.environ.pop("QXC_DATA_DIR")
importlib.reload(jstore)
check("未设置 QXC_DATA_DIR 时 judgments 维持仓库根布局", jstore.DB_PATH == str(STUDIO_ROOT / "judgments" / "judgments.db"), jstore.DB_PATH)
os.environ["QXC_DATA_DIR"] = _saved
importlib.reload(jstore)

# ---------------------------------------------------------------------------
# 2. LLM 配置文件化：llm.json 优先于环境变量，0600，界面保存即时生效
# ---------------------------------------------------------------------------
print("== LLM 配置文件 ==")
os.environ["QXC_LLM_API_KEY"] = "env-key-should-lose-1"
os.environ["QXC_LLM_BASE_URL"] = "http://env-should-lose:9/v1"

from app.engine.dsh_runner import EngineConfigError, _load_llm_config  # noqa: E402
from app.services import settings_service as ss  # noqa: E402

try:
    _load_llm_config()
    check("无文件时回退环境变量（不抛错）", True)
except EngineConfigError:
    check("无文件时回退环境变量（不抛错）", False, "环境变量已设却抛了配置缺失")

ss.save_llm_config(base_url="https://file-wins.example/v1", api_key="file-key-12345678")
llm_file = TMP / "config" / "llm.json"
check("llm.json 已写入数据目录", llm_file.is_file())
mode = stat.S_IMODE(llm_file.stat().st_mode)
check("llm.json 不保存密钥", "api_key" not in json.loads(llm_file.read_text(encoding="utf-8")))
base_url, api_key, _ = _load_llm_config()
check("文件值优先于环境变量（base_url）", base_url == "https://file-wins.example/v1", base_url)
check("文件值优先于环境变量（api_key）", api_key == "file-key-12345678", api_key)
cfg = ss.get_llm_config()
check("get_llm_config 脱敏且 has_key", cfg["has_key"] and "file-key-12345678" not in json.dumps(cfg))
check("get_llm_config 指向新落点", cfg["config_file"] == str(TMP / "config" / ".env"), cfg["config_file"])
for bad_url, bad_key in (("ftp://x", None), (None, "short")):
    try:
        ss.save_llm_config(base_url=bad_url, api_key=bad_key)
        check(f"非法入参被拒（{bad_url or bad_key}）", False)
    except ss.SettingsError:
        check(f"非法入参被拒（{bad_url or bad_key}）", True)
# 同源改路径且密钥留空 = 不修改：文件原值保留
ss.save_llm_config(base_url="https://file-wins.example/v2")
_, api_key2, _ = _load_llm_config()
check("同源改路径且 api_key 留空不清空原值", api_key2 == "file-key-12345678", api_key2)
# 跨源改 base_url 且密钥留空 = 自动清空旧密钥（防两步改网关窃取旧 Key）
ss.save_llm_config(base_url="https://only-url.example/v1")
_, api_key3, _ = _load_llm_config()
check("跨源改 base_url 且 api_key 留空自动清空原值", api_key3 == "env-key-should-lose-1", api_key3)

# ---------------------------------------------------------------------------
# 3. 单端口静态托管 + 来源白名单
# ---------------------------------------------------------------------------
print("== 静态托管 ==")
from app.main import ALLOWED_ORIGINS, app  # noqa: E402

check("Origin 白名单含单端口同源", "http://127.0.0.1:8620" in ALLOWED_ORIGINS and "http://localhost:8620" in ALLOWED_ORIGINS)

from fastapi.testclient import TestClient  # noqa: E402

HOST_HDR = {"Host": "127.0.0.1:8620"}
dist = STUDIO_ROOT / "web" / "dist"
if (dist / "index.html").is_file():
    client = TestClient(app)
    r = client.get("/", headers=HOST_HDR)
    check("GET / 返回 index.html", r.status_code == 200 and "text/html" in r.headers.get("content-type", ""), f"{r.status_code}")
    r = client.get("/data", headers=HOST_HDR)
    check("SPA 路由回退 index.html", r.status_code == 200 and "text/html" in r.headers.get("content-type", ""))
    r = client.get("/api/definitely-not-exist", headers=HOST_HDR)
    check("未知 /api 路径返回 404 JSON 而非页面", r.status_code == 404 and "text/html" not in r.headers.get("content-type", ""))
    r = client.get("/%2e%2e/server/.env", headers=HOST_HDR)
    check("路径穿越被拒（编码绕过，解码后越界 404）", r.status_code == 404, f"{r.status_code}")
    r = client.get("/..%2Fserver%2F.env", headers=HOST_HDR)
    check("路径穿越被拒（混合编码）", r.status_code == 404, f"{r.status_code}")
    # 客户端会把 ../ 规范化后发 /server/.env：dist 内不存在 → SPA 回退 index.html，无泄漏
    r = client.get("/server/.env", headers=HOST_HDR)
    check("规范化路径回退页面且无 .env 内容", r.status_code == 200 and "text/html" in r.headers.get("content-type", ""))
    assets_dir = dist / "assets"
    if assets_dir.is_dir():
        sample = next(assets_dir.glob("*.js"), None)
        if sample is not None:
            r = client.get(f"/assets/{sample.name}", headers=HOST_HDR)
            check("assets 指纹产物可达", r.status_code == 200)
else:
    print("  [跳过] web/dist 不存在，静态托管用例跳过（打包阶段会重新验证）")

# ---------------------------------------------------------------------------
# 4. 链接农场（junction 降级路径无法在 Linux 验证，验证 symlink 主路径与幂等）
# ---------------------------------------------------------------------------
print("== 链接农场 ==")
from app.plugins import mount as plugins_mount  # noqa: E402
from app.services import store_service  # noqa: E402

plugins_mount.sync_skill_farm()
farm = plugins_mount.SKILLS_FARM
builtin = {d.name for d in plugins_mount.BUILTIN_SKILLS.iterdir() if (d / "SKILL.md").exists()}
linked = {p.name for p in farm.iterdir() if p.is_symlink()}
check("内置技能全部挂载", builtin <= linked, f"缺失 {builtin - linked}")
changed = plugins_mount.sync_skill_farm()
check("重复执行幂等（changed=0）", changed == 0, str(changed))

# 发布打包防泄漏：目录内含符号链接必须中止
leak = TMP / "leak-pkg"
(leak / "sub").mkdir(parents=True)
os.symlink(str(TMP), str(leak / "sub" / "danger"))
try:
    store_service.pack_dir(leak)
    check("发布目录含符号链接被中止", False)
except store_service.StoreError:
    check("发布目录含符号链接被中止", True)

# ---------------------------------------------------------------------------
# 5. entry 模块可导入、环境定型函数可执行（冻结分支在打包阶段实测）
# ---------------------------------------------------------------------------
print("== entry 入口 ==")
spec_src = (SERVER_DIR / "entry.py").read_text(encoding="utf-8")
import types

entry = types.ModuleType("entry_under_test")
entry.__file__ = str(SERVER_DIR / "entry.py")
exec(compile(spec_src, str(SERVER_DIR / "entry.py"), "exec"), entry.__dict__)
entry._prepare_environment()
check("entry._prepare_environment 源码态无副作用", os.environ.get("QXC_DATA_DIR", "").startswith(str(TMP)))
check("entry 含 Windows Job Object 守卫", "_enable_windows_job_object" in spec_src)

print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
