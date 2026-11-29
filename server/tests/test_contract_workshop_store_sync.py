"""四模块接口契约回归：/api/workshop、/api/plugins/store、/api/sync、/api/creator。

覆盖点：
1. 成功响应一律是统一外壳 {code,msg,data,ai_note,request_id}，ai_note 非空；
2. 失败响应带 error{type,fix,retryable,context}、data=null，且**错误原因被区分**
   （命名不合规 / 内容不合规 / 不存在 / 内置只读 / 保留目录 / 包校验失败 / 超限 /
   解包不安全 / 校验和不符 / 未安装 / 未登录 / 同步未开启 / 载荷含凭据 / 恢复冲突）；
3. 离线（云端不可达）时云端端点返回明确的 UPSTREAM_UNAVAILABLE 外壳，不返回空数据；
4. 删除类端点的 204 在契约层变成 200 + data=null，不是空 body。

隔离：数据与资产全部落临时目录（tests/_iso.py），不触碰真实 data/ 与 engine-assets/。
云端基址被改指到保留端口 127.0.0.1:9（必然连接失败），因此本套件不需要网络。
运行方式：
    cd server && .venv/bin/python tests/test_contract_workshop_store_sync.py
"""
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))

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


def has_cjk(text: str) -> bool:
    """文案里是否有中文（防止把英文原始报错直接透给用户）。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


TMP = Path(tempfile.mkdtemp(prefix="qxc-contract-wss-"))

from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

import app.main as main_mod  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.plugins import installer as plugin_installer  # noqa: E402
from app.services import endpoints, settings_service, store_service, sync_service  # noqa: E402
from app.services import workshop_service  # noqa: E402
from app.services.builtin_prompts import seed_builtin_prompts  # noqa: E402

seed_builtin_prompts()

# pack 产物写到临时目录（真实仓库的 exports/store 不被写入）
store_service.STUDIO_ROOT = TMP / "studio-root"
OFFLINE = "http://127.0.0.1:9"  # 保留端口：连接必然被拒，等价于离线
# 端点表整体指向必失败地址：商店与同步都经 endpoints.get(kind) 取基址，一处打完两边都离线
_saved_endpoints_get = endpoints.get
_saved_endpoints_table = endpoints.table
endpoints.get = lambda kind: OFFLINE
endpoints.table = lambda: {k: [OFFLINE] for k in endpoints.KINDS}

client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")

ENVELOPE_KEYS = {"code", "msg", "data", "ai_note", "request_id"}


def envelope(resp, status: int, err: str | None = None) -> tuple[bool, dict]:
    """校验外壳形态：成功不带 error，失败 data=null 且 error 三段齐全。"""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return False, {}
    ok = (
        resp.status_code == status
        and ENVELOPE_KEYS <= set(body)
        and body.get("code") == status
        and bool(body.get("request_id"))
        and bool((body.get("ai_note") or "").strip())
        and has_cjk(body.get("msg") or "")
        and has_cjk(body.get("ai_note") or "")
    )
    if err:
        error = body.get("error") or {}
        ok = ok and body.get("data") is None and error.get("type") == err
        ok = ok and bool((error.get("fix") or "").strip()) and has_cjk(error.get("fix") or "")
        ok = ok and isinstance(error.get("retryable"), bool) and isinstance(error.get("context"), dict)
    else:
        ok = ok and "error" not in body
    return ok, body


def call(method: str, path: str, **kwargs):
    """发请求（统一超时保护：本套件全部在回环内，不会真的等远端）。"""
    return client.request(method, path, **kwargs)


def make_zip(entries: dict) -> bytes:
    """把 {路径: 内容} 打成 zip 字节（内容可为 str 或 bytes）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


def plugin_manifest(plugin_id: str = "probe-asset", version: str = "1.0.0", **extra) -> dict:
    """构造一份最小可用的插件清单 v2（L1：一个 Skill 组件）。"""
    data = {
        "manifest_version": 2,
        "id": plugin_id,
        "name": "契约回归探针插件",
        "version": version,
        "author": {"name": "contract-probe", "account_id": None},
        "description": "接口契约回归用的探针插件，测试结束即卸载。",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": {"skills": [f"skills/{plugin_id}"]},
        "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": [], "notes": "只读资产。"},
    }
    data.update(extra)
    return data


# 夹具 Skill 正文（frontmatter name 必须等于目录名，否则引擎静默跳过）
SKILL_MD = "---\nname: probe-asset\ndescription: 契约回归探针技能\n---\n\n# 探针技能\n\n只用于回归测试。\n"

# ---------------------------------------------------------------------------
print("== 工坊 /api/workshop：成功路径 ==")
# ---------------------------------------------------------------------------
r = call("GET", "/api/workshop/skills")
ok, body = envelope(r, 200)
skills = body.get("data") or []
check("GET /skills → 200 外壳", ok, r.text[:200])
check("GET /skills 返回数组且含 editable 字段",
      isinstance(skills, list) and bool(skills) and all("editable" in s for s in skills), str(skills)[:200])
check("GET /skills 超过 40 字的 ai_note", len((body.get("ai_note") or "")) >= 40)

r = call("GET", "/api/workshop/agents")
ok, body = envelope(r, 200)
agents = body.get("data") or []
check("GET /agents → 200 外壳", ok, r.text[:200])
check("GET /agents 首项为内置主编排者",
      bool(agents) and agents[0].get("key") == "orchestrator", str(agents)[:200])

r = call("GET", "/api/workshop/rules")
ok, body = envelope(r, 200)
rules = body.get("data") or []
check("GET /rules → 200 外壳", ok, r.text[:200])
check("GET /rules 规则只读并带注入状态",
      bool(rules) and all({"key", "name", "body", "injection"} <= set(x) for x in rules), str(rules)[:200])

# ---------------------------------------------------------------------------
print("== 工坊 /api/workshop：失败原因区分 ==")
# ---------------------------------------------------------------------------
r = call("GET", "/api/workshop/skills/definitely-not-here")
ok, body = envelope(r, 404, "WORKSHOP_ASSET_NOT_FOUND")
check("Skill 不存在 → 404 WORKSHOP_ASSET_NOT_FOUND", ok, r.text[:300])

r = call("GET", "/api/workshop/skills/Bad_Name")
ok, body = envelope(r, 400, "WORKSHOP_NAME_INVALID")
check("Skill 名含大写与下划线 → 400 WORKSHOP_NAME_INVALID", ok, r.text[:300])

r = call("PUT", "/api/workshop/skills/football-h2h-focus",
         json={"key": "", "name": "改名", "description": "改", "when_to_use": "", "body": "正文"})
ok, body = envelope(r, 409, "WORKSHOP_BUILTIN_READONLY")
check("改内置 Skill → 409 WORKSHOP_BUILTIN_READONLY", ok, r.text[:300])

r = call("PUT", "/api/workshop/skills/user-agents",
         json={"key": "", "name": "改名", "description": "改", "when_to_use": "", "body": "正文"})
ok, body = envelope(r, 409, "WORKSHOP_RESERVED_ASSET")
check("改保留目录 user-agents → 409 WORKSHOP_RESERVED_ASSET", ok, r.text[:300])
check("保留目录的 fix 指向 Agent 角色接口",
      "workshop/agents" in ((body.get("error") or {}).get("fix") or ""), str(body.get("error"))[:200])

r = call("POST", "/api/workshop/skills",
         json={"key": "我的技能", "name": "中文键", "description": "说明", "when_to_use": "", "body": "正文"})
ok, body = envelope(r, 400, "WORKSHOP_NAME_INVALID")
check("新建 Skill 用中文 key → 400 WORKSHOP_NAME_INVALID", ok, r.text[:300])

r = call("POST", "/api/workshop/skills",
         json={"key": "probe-newline", "name": "换行探针", "description": "第一行\n第二行",
               "when_to_use": "", "body": "正文"})
ok, body = envelope(r, 400, "WORKSHOP_FIELD_INVALID")
check("触发说明含换行 → 400 WORKSHOP_FIELD_INVALID", ok, r.text[:300])

# ---------------------------------------------------------------------------
print("== 工坊 /api/workshop：Skill / 角色 / Prompt 增删改 ==")
# ---------------------------------------------------------------------------
r = call("POST", "/api/workshop/skills",
         json={"key": "contract-probe-skill", "name": "契约探针技能", "description": "契约回归用，测完即删",
               "when_to_use": "仅在契约回归时", "body": "# 契约探针技能\n\n只用于回归测试。"})
ok, body = envelope(r, 201)
check("新建自建 Skill → 201", ok and (body.get("data") or {}).get("key") == "contract-probe-skill", r.text[:300])
check("新建 Skill 的 editable=true", (body.get("data") or {}).get("editable") is True, str(body.get("data"))[:200])

r = call("PUT", "/api/workshop/skills/contract-probe-skill",
         json={"key": "", "name": "契约探针技能2", "description": "改过的说明", "when_to_use": "", "body": "改过的正文"})
ok, body = envelope(r, 200)
check("编辑自建 Skill → 200 且名称已更新",
      ok and (body.get("data") or {}).get("name") == "契约探针技能2", r.text[:300])

r = call("DELETE", "/api/workshop/skills/contract-probe-skill")
ok, body = envelope(r, 200)
check("删除自建 Skill → 200 + data=null（204 已改回 200）", ok and body.get("data") is None, r.text[:300])

r = call("DELETE", "/api/workshop/skills/contract-probe-skill")
ok, body = envelope(r, 404, "WORKSHOP_ASSET_NOT_FOUND")
check("重复删除 → 404 WORKSHOP_ASSET_NOT_FOUND", ok, r.text[:300])

r = call("POST", "/api/workshop/agents",
         json={"key": "contract-probe-role", "name": "契约探针角色", "body": "只用于回归测试的角色分工。"})
ok, body = envelope(r, 201)
check("新建自建角色 → 201", ok and (body.get("data") or {}).get("key") == "contract-probe-role", r.text[:300])

r = call("PUT", "/api/workshop/agents/contract-probe-role",
         json={"key": "", "name": "契约探针角色2", "body": "改过的角色分工。"})
ok, body = envelope(r, 200)
check("编辑自建角色 → 200", ok and (body.get("data") or {}).get("name") == "契约探针角色2", r.text[:300])

r = call("DELETE", "/api/workshop/agents/contract-probe-role")
ok, body = envelope(r, 200)
check("删除自建角色 → 200 + data=null", ok and body.get("data") is None, r.text[:300])

r = call("GET", "/api/workshop/prompts")
ok, body = envelope(r, 200)
prompts = body.get("data") or []
check("GET /prompts → 200 外壳", ok, r.text[:200])
builtin_prompt = next((p for p in prompts if p.get("source") == "builtin"), None)
check("内置快捷指令已种子化且只读", builtin_prompt is not None and builtin_prompt.get("editable") is False,
      str(prompts)[:200])

r = call("POST", "/api/workshop/prompts", json={"name": "契约探针 Prompt", "content": "探针内容"})
ok, body = envelope(r, 201)
probe_pid = (body.get("data") or {}).get("id")
check("新建 Prompt → 201 且带自增 id", ok and isinstance(probe_pid, int), r.text[:300])

r = call("PUT", f"/api/workshop/prompts/{probe_pid}", json={"name": "契约探针 Prompt2", "content": "改过"})
ok, body = envelope(r, 200)
check("更新 Prompt → 200", ok and (body.get("data") or {}).get("name") == "契约探针 Prompt2", r.text[:300])

if builtin_prompt:
    r = call("PUT", f"/api/workshop/prompts/{builtin_prompt['id']}",
             json={"name": "改内置", "content": "改内置"})
    ok, body = envelope(r, 409, "WORKSHOP_BUILTIN_READONLY")
    check("改内置 Prompt → 409 WORKSHOP_BUILTIN_READONLY", ok, r.text[:300])

r = call("DELETE", f"/api/workshop/prompts/{probe_pid}")
ok, body = envelope(r, 200)
check("删除 Prompt → 200 + data=null", ok and body.get("data") is None, r.text[:300])

r = call("DELETE", "/api/workshop/prompts/999999")
ok, body = envelope(r, 404, "WORKSHOP_ASSET_NOT_FOUND")
check("删除不存在的 Prompt → 404 WORKSHOP_ASSET_NOT_FOUND", ok, r.text[:300])

r = call("POST", "/api/workshop/pack-plugin", json={
    "id": "contract-empty-pack",
    "name": "空组件测试包",
    "version": "0.1.0",
    "description": "契约校验：未选任何资产时拒绝打包",
})
ok, body = envelope(r, 400, "WORKSHOP_FIELD_INVALID")
check("POST /pack-plugin 未选资产 → 400 WORKSHOP_FIELD_INVALID", ok, r.text[:300])

r = call("GET", "/api/workshop/pack-plugin/download/bad..name")
ok, body = envelope(r, 400, "WORKSHOP_NAME_INVALID")
check("GET /pack-plugin/download 非法文件名 → 400 WORKSHOP_NAME_INVALID", ok, r.text[:300])

# ---------------------------------------------------------------------------
print("== 能力商店 /api/plugins/store：本地导入改走插件安装器（清单 v2）==")
# ---------------------------------------------------------------------------
r = call("GET", "/api/plugins/store/installed")
ok, body = envelope(r, 200)
check("GET /installed → 200 且初始为空数组", ok and body.get("data") == [], r.text[:300])

r = call("GET", "/api/plugins/store/source")
ok, body = envelope(r, 200)
check("GET /source → 200 且含 base", ok and "base" in (body.get("data") or {}), r.text[:300])

r = call("GET", "/api/plugins/store/browse")
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 GET /browse → 502 UPSTREAM_UNAVAILABLE（不是空列表）", ok, r.text[:300])
check("UPSTREAM_UNAVAILABLE 带 service 名",
      (body.get("error") or {}).get("context", {}).get("service") == "Studio 云服务",
      str(body.get("error"))[:200])

r = call("GET", "/api/plugins/store/detail/probe-asset")
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 GET /detail → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])

r = call("POST", "/api/plugins/store/install/local", files={"file": ("broken.zip", b"not a zip", "application/zip")})
ok, body = envelope(r, 422, "PLUGIN_MANIFEST_INVALID")
check("非 zip 包 → 422 PLUGIN_MANIFEST_INVALID", ok, r.text[:300])

slip = make_zip({
    "qxc-plugin.json": json.dumps(plugin_manifest("probe-asset"), ensure_ascii=False),
    "skills/probe-asset/SKILL.md": SKILL_MD,
    "../escape.txt": "越界内容",
})
r = call("POST", "/api/plugins/store/install/local", files={"file": ("slip.zip", slip, "application/zip")})
ok, body = envelope(r, 422, "PLUGIN_PACKAGE_UNSAFE")
check("含 ../ 越界路径的包 → 422 PLUGIN_PACKAGE_UNSAFE", ok, r.text[:300])

bad_name = make_zip({
    "qxc-plugin.json": json.dumps(plugin_manifest("probe-bad-name"), ensure_ascii=False),
    "skills/probe-bad-name/SKILL.md": (
        "---\nname: other-name\ndescription: 名字对不上\n---\n\n# 名不副实\n\n正文。\n"),
})
r = call("POST", "/api/plugins/store/install/local", files={"file": ("bad-name.zip", bad_name, "application/zip")})
ok, body = envelope(r, 422, "PLUGIN_SKILL_NAME")
check("Skill 的 name 与目录名不一致 → 422 PLUGIN_SKILL_NAME", ok, r.text[:300])

good_zip = make_zip({
    "qxc-plugin.json": json.dumps(plugin_manifest("probe-asset"), ensure_ascii=False),
    "skills/probe-asset/SKILL.md": SKILL_MD,
})
saved_max = plugin_installer.MAX_PAYLOAD
plugin_installer.MAX_PAYLOAD = 16
r = call("POST", "/api/plugins/store/install/local", files={"file": ("big.zip", good_zip, "application/zip")})
plugin_installer.MAX_PAYLOAD = saved_max
ok, body = envelope(r, 413, "PLUGIN_PACKAGE_TOO_LARGE")
check("包体超 20MB 上限 → 413 PLUGIN_PACKAGE_TOO_LARGE", ok, r.text[:300])

r = call("POST", "/api/plugins/store/install/local", files={"file": ("probe-asset.zip", good_zip, "application/zip")})
ok, body = envelope(r, 201)
check("合法插件包本地导入 → 201", ok and (body.get("data") or {}).get("id") == "probe-asset", r.text[:300])
check("导入后 source=local 且 enabled=true、level=1",
      (body.get("data") or {}).get("source") == "local"
      and (body.get("data") or {}).get("enabled") is True
      and (body.get("data") or {}).get("level") == 1,
      str(body.get("data"))[:200])

r = call("GET", "/api/plugins/store/installed")
ok, body = envelope(r, 200)
check("安装后 /installed 含 probe-asset（与 /api/plugins 同源）",
      ok and any(p.get("id") == "probe-asset" for p in body.get("data") or []), r.text[:300])

r = call("PUT", "/api/plugins/store/enabled", json={"id": "probe-asset", "enabled": False})
ok, body = envelope(r, 200)
check("停用已装插件 → 200 且 enabled=false", ok and (body.get("data") or {}).get("enabled") is False, r.text[:300])

r = call("PUT", "/api/plugins/store/enabled", json={"id": "no-such-plugin", "enabled": False})
ok, body = envelope(r, 404, "PLUGIN_NOT_FOUND")
check("停用未安装插件 → 404 PLUGIN_NOT_FOUND", ok, r.text[:300])

r = call("POST", "/api/plugins/store/uninstall", json={"id": "probe-asset"})
ok, body = envelope(r, 200)
check("卸载已装插件 → 200", ok and (body.get("data") or {}).get("removed") is True, r.text[:300])

r = call("POST", "/api/plugins/store/uninstall", json={"id": "probe-asset"})
ok, body = envelope(r, 404, "PLUGIN_NOT_FOUND")
check("重复卸载 → 404 PLUGIN_NOT_FOUND", ok, r.text[:300])

# 打包（发布者工具，清单已改为 qxc-plugin v2）
pkg_dir = TMP / "pack-src"
(pkg_dir / "skills" / "probe-pack").mkdir(parents=True, exist_ok=True)
(pkg_dir / "qxc-plugin.json").write_text(
    json.dumps(plugin_manifest("probe-pack"), ensure_ascii=False), encoding="utf-8")
(pkg_dir / "skills" / "probe-pack" / "SKILL.md").write_text(
    SKILL_MD.replace("probe-asset", "probe-pack"), encoding="utf-8")
r = call("POST", "/api/plugins/store/pack", json={"path": str(pkg_dir)})
ok, body = envelope(r, 200)
check("打包合法目录 → 200 且返回 sha256",
      ok and (body.get("data") or {}).get("sha256") and str((body.get("data") or {}).get("file")).startswith(str(TMP)),
      r.text[:300])

r = call("POST", "/api/plugins/store/pack", json={"path": str(TMP / "no-such-dir")})
ok, body = envelope(r, 404, "STORE_SOURCE_DIR_MISSING")
check("打包不存在目录 → 404 STORE_SOURCE_DIR_MISSING", ok, r.text[:300])

# 需登录的云端动作（本机无令牌 → 401，且不联网）
r = call("POST", "/api/plugins/store/submit", json={"path": str(pkg_dir)})
ok, body = envelope(r, 401, "STORE_LOGIN_REQUIRED")
check("未登录提交 → 401 STORE_LOGIN_REQUIRED", ok, r.text[:300])
check("未登录的 fix 指向「系统设置 → 数据源与账号」登录",
      "系统设置 → 数据源与账号" in ((body.get("error") or {}).get("fix") or ""), str(body.get("error"))[:200])

r = call("GET", "/api/plugins/store/my")
ok, body = envelope(r, 401, "STORE_LOGIN_REQUIRED")
check("未登录看我的发布 → 401 STORE_LOGIN_REQUIRED", ok, r.text[:300])

r = call("POST", "/api/plugins/store/reviews/probe-asset", json={"rating": 5, "comment": "好"})
ok, body = envelope(r, 401, "STORE_LOGIN_REQUIRED")
check("未登录评分 → 401 STORE_LOGIN_REQUIRED", ok, r.text[:300])

r = call("GET", "/api/plugins/store/reviews/probe-asset")
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下读评分 → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])

# 云端安装：新云服务直接回 zip 流 + X-QXC-Sha256 头；摘要不符必须被安装器拦下
class _FakeCloudResponse:
    """伪造云服务响应（detail JSON / 包体流两种形态）。"""

    def __init__(self, status: int, payload: dict | None = None, body: bytes = b"",
                 headers: dict | None = None, media: str = "application/json") -> None:
        self.status_code = status
        self._payload = payload or {}
        self.content = body
        self.headers = headers or {}
        self._media = media

    def json(self) -> dict:
        return self._payload


async def _fake_cloud_http(method, path, *, params=None, json=None, files=None, data=None,
                          need_token=False, timeout=30.0):
    """伪造云服务 /plugins：详情回清单，下载回包体（摘要故意写成错的）。"""
    if "/download/" in path:
        return _FakeCloudResponse(200, body=good_zip, media="application/zip",
                                  headers={"x-qxc-sha256": "0" * 64})
    return _FakeCloudResponse(200, payload={
        "code": 200, "msg": "ok", "data": {"id": "probe-asset", "name": "探针", "summary": "",
                                           "latest_version": "1.0.0", "versions": []},
        "ai_note": "x", "request_id": "r",
    })


saved_http = store_service._http
store_service._http = _fake_cloud_http
r = call("POST", "/api/plugins/store/install/cloud", json={"slug": "probe-asset", "version": ""})
store_service._http = saved_http
ok, body = envelope(r, 422, "PLUGIN_HASH_MISMATCH")
check("云端 sha256 不符 → 422 PLUGIN_HASH_MISMATCH", ok, r.text[:300])

# ---------------------------------------------------------------------------
print("== 云同步 /api/sync：前置条件与载荷 ==")
# ---------------------------------------------------------------------------
r = call("GET", "/api/sync/status")
ok, body = envelope(r, 200)
check("GET /status → 200 且默认未开启同步",
      ok and (body.get("data") or {}).get("enabled") is False, r.text[:300])

r = call("POST", "/api/sync/push")
ok, body = envelope(r, 409, "SYNC_CLOUD_DISABLED")
check("同步开关关闭时 push → 409 SYNC_CLOUD_DISABLED", ok, r.text[:300])

r = call("POST", "/api/sync/preview")
ok, body = envelope(r, 409, "SYNC_CLOUD_DISABLED")
check("同步开关关闭时 preview → 409 SYNC_CLOUD_DISABLED", ok, r.text[:300])

settings_service.set_privacy({"sync_enabled": True})

r = call("POST", "/api/sync/push")
ok, body = envelope(r, 401, "SYNC_AUTH_REQUIRED")
check("已开同步但未登录 push → 401 SYNC_AUTH_REQUIRED", ok, r.text[:300])
check("未登录的 fix 指向「系统设置 → 数据源与账号」登录",
      "系统设置 → 数据源与账号" in ((body.get("error") or {}).get("fix") or ""), str(body.get("error"))[:200])

saved_linked = sync_service.linked
sync_service.linked = lambda: True


async def _fake_token() -> str:
    """伪造可用令牌（不联网、不写令牌文件）。"""
    return "probe-token"


saved_token = sync_service._token
sync_service._token = _fake_token

# 假凭据在运行时拼出来（源码里不留任何「像真密钥」的字面量，避免触发凭据审计误报）
fake_key_like = "sk-" + "probe" * 6
fake_token_like = "ghp_" + "Q" * 40
secret_prompt = workshop_service.create_prompt("凭据探针", fake_key_like)
r = call("POST", "/api/sync/push")
ok, body = envelope(r, 422, "SYNC_PAYLOAD_HAS_SECRET")
check("载荷含凭据时 push → 422 SYNC_PAYLOAD_HAS_SECRET", ok, r.text[:300])
check("凭据拦截的 fix 要求在本机移除敏感内容",
      "本机移除" in ((body.get("error") or {}).get("fix") or ""), str(body.get("error"))[:200])
check("凭据拦截说明不会自动脱敏",
      "脱敏" in (body.get("ai_note") or ""), (body.get("ai_note") or "")[:200])

workshop_service.delete_prompt(secret_prompt["id"])

r = call("POST", "/api/sync/push")
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 push → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])
check("云同步的 UPSTREAM service=Studio 云服务",
      (body.get("error") or {}).get("context", {}).get("service") == "Studio 云服务",
      str(body.get("error"))[:200])

r = call("POST", "/api/sync/preview")
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 preview → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])

r = call("POST", "/api/sync/pull", json={"restore": False})
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 pull → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])

# 恢复冲突：伪造云端快照版本号，确认回传的 expect_revision 与云端不符即拒绝
async def _fake_fetch_latest(rev=None):
    """伪造云端快照：只有版本号与空载荷（这两条只验证冲突判定，不落库）。"""
    payload = {"version": 2, "created_at": 0, "device_id": "probe-device"}
    return {"revision": 7, "counts": {}}, payload


saved_fetch = sync_service._fetch_latest
sync_service._fetch_latest = _fake_fetch_latest
r = call("POST", "/api/sync/pull", json={"restore": True, "expect_revision": 3})
ok, body = envelope(r, 409, "SYNC_RESTORE_CONFLICT")
check("云端版本已变 → 409 SYNC_RESTORE_CONFLICT", ok, r.text[:300])
r = call("POST", "/api/sync/pull", json={"restore": True, "expect_state": "stale-state"})
ok, body = envelope(r, 409, "SYNC_RESTORE_CONFLICT")
check("本地数据已变 → 409 SYNC_RESTORE_CONFLICT", ok, r.text[:300])
sync_service._fetch_latest = saved_fetch

# 自动上传间隔
r = call("PUT", "/api/sync/auto", json={"interval_minutes": 45})
ok, body = envelope(r, 422, "SYNC_AUTO_INTERVAL_INVALID")
check("自动上传间隔非候选值 → 422 SYNC_AUTO_INTERVAL_INVALID", ok, r.text[:300])

r = call("PUT", "/api/sync/auto", json={"interval_minutes": 0})
ok, body = envelope(r, 200)
check("关闭自动上传 → 200 interval_minutes=0",
      ok and (body.get("data") or {}).get("interval_minutes") == 0, r.text[:300])

r = call("GET", "/api/sync/auto")
ok, body = envelope(r, 200)
check("GET /auto → 200 且默认关闭", ok and (body.get("data") or {}).get("enabled") is False, r.text[:300])

r = call("GET", "/api/sync/auto")
check("自动上传说明写明默认关闭", "默认关闭" in (body.get("ai_note") or ""), (body.get("ai_note") or "")[:200])

settings_service.set_privacy({"sync_enabled": False})
r = call("POST", "/api/sync/auto/run")
ok, body = envelope(r, 200)
check("开关关闭时立即上传 → 200 且 skipped 说明原因",
      ok and bool((body.get("data") or {}).get("skipped")), r.text[:300])

# 手动触发失败：开关打开 + 已登录 + 载荷含凭据 → 调度层收敛为 SYNC_TRIGGER_FAILED
settings_service.set_privacy({"sync_enabled": True})
secret2 = workshop_service.create_prompt("凭据探针2", fake_token_like)
r = call("POST", "/api/sync/auto/run")
ok, body = envelope(r, 502, "SYNC_TRIGGER_FAILED")
check("立即上传失败 → 502 SYNC_TRIGGER_FAILED（不是 200+ok:false）", ok, r.text[:300])
check("失败 fix 指向 POST /api/sync/push 取细分错误码",
      "/api/sync/push" in ((body.get("error") or {}).get("fix") or ""), str(body.get("error"))[:200])
workshop_service.delete_prompt(secret2["id"])

r = call("GET", "/api/sync/status")
ok, body = envelope(r, 200)
check("恢复后 GET /status → 200（状态未被测试弄坏）", ok, r.text[:300])

# 快照历史与补装插件：云服务不可达时一律 UPSTREAM_UNAVAILABLE（不是空列表/静默成功）
r = call("GET", "/api/sync/snapshots")
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 GET /snapshots → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])

r = call("GET", "/api/sync/missing-plugins")
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 GET /missing-plugins → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])

r = call("POST", "/api/sync/install-missing", json={"ids": [], "confirm": []})
ok, body = envelope(r, 502, "UPSTREAM_UNAVAILABLE")
check("离线下 POST /install-missing → 502 UPSTREAM_UNAVAILABLE", ok, r.text[:300])

sync_service._token = saved_token
sync_service.linked = saved_linked
settings_service.set_privacy({"sync_enabled": False})

# ---------------------------------------------------------------------------
print("== 数据源 /api/creator ==")
# ---------------------------------------------------------------------------
r = call("GET", "/api/creator/status")
ok, body = envelope(r, 200)
data = body.get("data") or {}
check("GET /status → 200 且 configured=false", ok and data.get("configured") is False, r.text[:300])
check("status 只给掩码字段，不含明文密钥",
      "api_key" not in data and "api_key_mask" in data, str(data)[:200])

r = call("POST", "/api/creator/refresh")
ok, body = envelope(r, 401, "CREATOR_AUTH_REQUIRED")
check("未登录领取数据密钥 → 401 CREATOR_AUTH_REQUIRED", ok, r.text[:300])
check("未登录的 fix 指向「系统设置 → 数据源与账号」登录",
      "系统设置 → 数据源与账号" in ((body.get("error") or {}).get("fix") or ""), str(body.get("error"))[:200])

# ---------------------------------------------------------------------------
print("== 路由层卫生 ==")
# ---------------------------------------------------------------------------
leftovers = [
    name for name in ("workshop", "sync", "creator", "plugins")
    if "HTTPException" in (SERVER_DIR / "app" / "routers" / f"{name}.py").read_text(encoding="utf-8")
]
check("四个路由文件不再出现 HTTPException", not leftovers, str(leftovers))

from app.contract.errors import ERRORS  # noqa: E402
from app.contract.notes import NOTES  # noqa: E402

own_prefixes = ("WORKSHOP_", "STORE_", "SYNC_", "CREATOR_", "PLUGIN_")
own_codes = [k for k in ERRORS if k.startswith(own_prefixes)]
check("五类错误码登记齐全", len(own_codes) >= 30, f"{len(own_codes)}")
check("错误码文案不含空话",
      not [k for k in own_codes if any(v in ERRORS[k].fix for v in ("稍后再试", "联系客服", "未知错误"))],
      str(own_codes))
own_notes = {k: v for k, v in NOTES.items()
             if k.split(".")[0] in ("workshop", "sync", "creator", "plugins")}
check("四模块全部端点均已登记 ≥40 字 ai_note",
      len(own_notes) >= 69 and all(len(v) >= 40 for v in own_notes.values()),
      f"{len(own_notes)} 条")

endpoints.get = _saved_endpoints_get
endpoints.table = _saved_endpoints_table

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
