"""L3 插件后端宿主回归：ui-panel 模板真实安装 → /x/ 分发 → 停用/坏插件/静态与穿越。

所属：server/tests（球小策 Studio 后端回归套件）。

覆盖点（M3-L3 宿主验收夹具就是 plugin-templates/ui-panel，宿主约定与模板不一致时改宿主）：
1. 复制 `plugin-templates/ui-panel` → 打包 → 用运行时生成的 Ed25519 测试密钥签名 → 安装；
2. `GET /api/plugins/ui-panel-sample/x/hello` 返回统一外壳，`data.greeting` 是模板预期内容，
   `data.plugin_id` 等于清单 id（证明宿主真的按清单 components.backend 加载并挂载了它）；
3. `ctx.settings` 现读 `<插件目录>/settings.json`：接口改设置后下一次请求即拿到新值；
4. 停用 → 该插件端点返回 409 PLUGIN_DISABLED（专用错误码，不是 500/404），重新启用后恢复；
5. 后端在导入阶段抛错的坏插件：安装成功但 `backend_status=failed` + 中文 `backend_error`，
   它自己的端点返回 500 PLUGIN_BACKEND_FAILED，**其他插件与 Studio 其他接口不受影响**；
6. 静态：`/plugins/<id>/ui/index.js` 返回 200 与 JS 内容；`../` 路径穿越返回 404；
7. 通知：插件在 register 阶段调用 ctx.emit_notification 后，`/api/plugin-host/notifications` 能取到。

隔离：数据、资产、插件安装根全部落临时目录（tests/_iso.py），不触碰真实 data/ 与 engine-assets/。
签名用运行时生成的密钥对（不落盘、不入库），公钥经 signing.set_public_key_b64 注入。
运行方式：
    cd server && .venv/bin/python tests/test_plugins_l3.py
"""
import base64
import io
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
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
    """文案里是否有中文（避免英文堆栈直接进界面）。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


TMP = Path(tempfile.mkdtemp(prefix="qxc-plugins-l3-"))

from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

import app.main as main_mod  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.plugins import registry, signing  # noqa: E402

client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")
ENVELOPE_KEYS = {"code", "msg", "data", "ai_note", "request_id"}
PLUGIN_ID = "ui-panel-sample"
BROKEN_ID = "broken-backend"
NOTIFIER_ID = "notifier-sample"

# ---------------------------------------------------------------------------
# 测试密钥（运行时生成，公钥注入签名模块；私钥不落盘、不入库）
# ---------------------------------------------------------------------------
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

_DEV_KEY = Ed25519PrivateKey.generate()
signing.set_public_key_b64(base64.b64encode(_DEV_KEY.public_key().public_bytes_raw()).decode())


def envelope(resp, status: int = 200, err_type: str | None = None) -> tuple[bool, dict]:
    """校验统一外壳：状态码、五个字段、code 与 status 一致，失败时校验 error.type。"""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return False, {}
    ok = resp.status_code == status and ENVELOPE_KEYS <= set(body) and body.get("code") == status
    ok = ok and isinstance(body.get("error"), dict) and isinstance(body["error"].get("retryable"), bool) \
        if status >= 400 else ok
    if err_type:
        ok = ok and (body.get("error") or {}).get("type") == err_type
    return bool(ok), body


def zip_dir(root: Path, sign: bool = True) -> bytes:
    """把目录打成安装包；sign=True 时附 Ed25519 签名（口径与 scripts/qxc_plugin.py pack 一致）。"""
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    sig = signing.sign_payload(files, _DEV_KEY.private_bytes_raw()) if sign else None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        if sig:
            zf.writestr(signing.SIG_FILENAME, sig)
    return buf.getvalue()


def upload(url: str, zip_bytes: bytes) -> object:
    """以 multipart 上传一个 zip 到插件接口。"""
    return client.post(url, files={"file": ("plugin.zip", zip_bytes, "application/zip")})


def stage_template(name: str) -> Path:
    """把模板目录复制到临时工作区（安装器只读包体，复制是为了可以安全改夹具）。"""
    src = STUDIO_ROOT / "plugin-templates" / name
    dst = TMP / "src" / name
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    return dst


def text_file(path: Path, content: str) -> None:
    """写一个 UTF-8 文本文件（自动建父目录）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


print("== 1. ui-panel 模板：打包 → 签名 → 安装 ==")
src = stage_template("ui-panel")
manifest = json.loads((src / "qxc-plugin.json").read_text(encoding="utf-8"))
check("模板清单 id 与断言常量一致", manifest["id"] == PLUGIN_ID, manifest["id"])
check("模板后端入口存在", (src / "backend" / "plugin.py").is_file())
check("模板前端产物存在", (src / "frontend" / "dist" / "index.js").is_file())

check("尚未装插件时 /api/plugins 为空数组",
      client.get("/api/plugins").json().get("data") == [])

r = upload("/api/plugins/install", zip_dir(src))
ok, body = envelope(r, 201)
installed = body.get("data") or {}
check("ui-panel 安装 → 201 且等级 3", ok and installed.get("level") == 3, r.text[:400])
check("安装响应带 frontend_entry（/plugins/<id>/ui/index.js）",
      installed.get("frontend_entry") == f"/plugins/{PLUGIN_ID}/ui/index.js", str(installed.get("frontend_entry")))
check("安装响应带插槽数组（sidebar / settings.section）",
      installed.get("slots") == ["sidebar", "settings.section"], str(installed.get("slots")))
check("后端状态 ok 且已注册端点", installed.get("backend_status") == "ok"
      and (installed.get("backend_error") or "") == "", str(installed)[:300])

print("== 2. 插件端点：/api/plugins/<id>/x/hello 统一外壳 ==")
r = client.get(f"/api/plugins/{PLUGIN_ID}/x/hello")
ok, body = envelope(r, 200)
data = body.get("data") or {}
check("GET /x/hello → 200 且外壳字段齐全", ok, r.text[:400])
check("data.greeting 是模板预期内容（默认回退「你好」）", data.get("greeting") == "你好", str(data))
check("data.plugin_id 等于清单 id（宿主按清单加载了该插件）", data.get("plugin_id") == PLUGIN_ID, str(data))
check("ai_note 非空且有中文（宿主补的说明）",
      len(body.get("ai_note") or "") >= 40 and has_cjk(body.get("ai_note") or ""), str(body.get("ai_note"))[:120])

print("== 3. ctx.settings 现读：改设置后下一次请求即生效 ==")
r = client.put(f"/api/plugins/{PLUGIN_ID}/settings", json={"greeting": "你好，插件世界"})
ok, _ = envelope(r, 200)
check("保存插件设置 → 200", ok, r.text[:300])
r = client.get(f"/api/plugins/{PLUGIN_ID}/x/hello")
ok, body = envelope(r, 200)
check("插件端点读到新设置（不是加载时的快照）",
      (body.get("data") or {}).get("greeting") == "你好，插件世界", str(body.get("data")))

print("== 4. 路径与方法的错误口径 ==")
r = client.get(f"/api/plugins/{PLUGIN_ID}/x/definitely-not-declared")
ok, _ = envelope(r, 404, "API_NOT_FOUND")
check("插件没声明的路径 → 404 API_NOT_FOUND（不是纯文本 404）", ok, r.text[:300])
r = client.post(f"/api/plugins/{PLUGIN_ID}/x/hello")
ok, _ = envelope(r, 405, "METHOD_NOT_ALLOWED")
check("方法不支持 → 405 METHOD_NOT_ALLOWED", ok, r.text[:300])
r = client.get("/api/plugins/not-installed-plugin/x/hello")
ok, _ = envelope(r, 404, "PLUGIN_NOT_FOUND")
check("访问未装插件的端点 → 404 PLUGIN_NOT_FOUND", ok, r.text[:300])
r = client.get("/api/plugins")
ok, body = envelope(r, 200)
check("管理端点（/api/plugins/{id}）未被 x/ 分发遮蔽",
      client.get(f"/api/plugins/{PLUGIN_ID}").status_code == 200, r.text[:200])

print("== 5. 前端静态产物与路径穿越 ==")
r = client.get(f"/plugins/{PLUGIN_ID}/ui/index.js")
check("静态 /plugins/<id>/ui/index.js → 200", r.status_code == 200, str(r.status_code))
check("静态产物是 JS 且含 registerPanel（模板真实内容）",
      "javascript" in (r.headers.get("content-type") or "") and "registerPanel" in r.text,
      r.text[:120])
r = client.get(f"/plugins/{PLUGIN_ID}/ui/%2e%2e/%2e%2e/qxc-plugin.json")
check("路径穿越（%2e%2e/）→ 404", r.status_code == 404, r.text[:200])
r = client.get(f"/plugins/{PLUGIN_ID}/ui/..%2f..%2fbackend%2fplugin.py")
check("路径穿越（..%2f）→ 404 且不返回后端源码",
      r.status_code == 404 and "register" not in r.text, r.text[:200])
r = client.get("/plugins/not-installed-plugin/ui/index.js")
check("未装插件的前端产物 → 404 PLUGIN_NOT_FOUND",
      r.status_code == 404 and (r.json().get("error") or {}).get("type") == "PLUGIN_NOT_FOUND", r.text[:200])

print("== 6. 坏插件隔离：导入抛错不影响 Studio 与其他插件 ==")
broken_src = TMP / "src" / BROKEN_ID
shutil.copytree(src, broken_src) if not broken_src.exists() else None
broken_manifest = dict(manifest)
broken_manifest["id"] = BROKEN_ID
broken_manifest["name"] = "坏后端夹具"
text_file(broken_src / "qxc-plugin.json", json.dumps(broken_manifest, ensure_ascii=False, indent=2))
text_file(broken_src / "backend" / "plugin.py",
          '"""夹具：模块导入阶段就抛错，验证宿主把它隔离成 backend_status=failed。"""\n'
          'raise RuntimeError("故意在导入阶段失败（夹具）")\n')
r = upload("/api/plugins/install", zip_dir(broken_src))
ok, body = envelope(r, 201)
check("坏插件仍然安装成功（失败隔离在插件内，不影响 Studio）", ok, r.text[:300])
broken_detail = (client.get(f"/api/plugins/{BROKEN_ID}").json().get("data") or {})
check("坏插件 backend_status=failed", broken_detail.get("backend_status") == "failed", str(broken_detail)[:300])
check("backend_error 是中文截断原因（含异常类型，不含堆栈）",
      has_cjk(broken_detail.get("backend_error") or "")
      and "RuntimeError" in (broken_detail.get("backend_error") or "")
      and "Traceback" not in (broken_detail.get("backend_error") or ""),
      str(broken_detail.get("backend_error")))
check("坏插件 backend_routes=0", broken_detail.get("backend_routes") == 0, str(broken_detail)[:200])
r = client.get(f"/api/plugins/{BROKEN_ID}/x/hello")
ok, _ = envelope(r, 500, "PLUGIN_BACKEND_FAILED")
check("坏插件端点 → 500 PLUGIN_BACKEND_FAILED", ok, r.text[:300])
r = client.get(f"/api/plugins/{PLUGIN_ID}/x/hello")
check("同一时刻正常插件的端点仍然可用", r.status_code == 200, r.text[:200])
check("Studio 自身接口不受影响（/api/health 200）", client.get("/api/health").status_code == 200)
logs = (client.get(f"/api/plugins/{BROKEN_ID}/logs").json().get("data") or {}).get("lines") or []
check("失败原因写进插件日志（l3.failed）",
      any("l3.failed" in line and "RuntimeError" in line for line in logs), str(logs[-3:]))

print("== 7. 停用 / 启用：PLUGIN_DISABLED 与恢复 ==")
r = client.put(f"/api/plugins/{PLUGIN_ID}/enabled", json={"enabled": False})
ok, _ = envelope(r, 200)
check("停用插件 → 200", ok, r.text[:200])
r = client.get(f"/api/plugins/{PLUGIN_ID}/x/hello")
ok, body = envelope(r, 409, "PLUGIN_DISABLED")
check("停用后插件端点 → 409 PLUGIN_DISABLED（专用错误码）", ok, r.text[:300])
check("PLUGIN_DISABLED 的 msg 指明插件 id 与停用状态",
      PLUGIN_ID in (body.get("msg") or "") and "停用" in (body.get("msg") or ""), str(body.get("msg")))
listed = {p["id"]: p for p in client.get("/api/plugins").json().get("data") or []}
check("列表里 backend_status=disabled", listed[PLUGIN_ID].get("backend_status") == "disabled",
      str(listed[PLUGIN_ID])[:200])
r = client.get(f"/plugins/{PLUGIN_ID}/ui/index.js")
ok_ui, _ = envelope(r, 409, "PLUGIN_DISABLED")
check("停用后前端产物禁止访问 → 409 PLUGIN_DISABLED（防止停用插件脚本继续被同源加载）",
      ok_ui, f"{r.status_code} {r.text[:200]}")
r = client.put(f"/api/plugins/{PLUGIN_ID}/enabled", json={"enabled": True})
ok, _ = envelope(r, 200)
r = client.get(f"/api/plugins/{PLUGIN_ID}/x/hello")
ok2, body = envelope(r, 200)
check("重新启用后插件端点恢复 200", ok and ok2, r.text[:300])

print("== 8. PluginContext.emit_notification → /api/plugin-host/notifications ==")
notifier_src = TMP / "src" / NOTIFIER_ID
if not notifier_src.exists():
    shutil.copytree(src, notifier_src)
notifier_manifest = dict(manifest)
notifier_manifest["id"] = NOTIFIER_ID
notifier_manifest["name"] = "通知夹具"
text_file(notifier_src / "qxc-plugin.json", json.dumps(notifier_manifest, ensure_ascii=False, indent=2))
text_file(notifier_src / "backend" / "plugin.py", '''"""夹具：注册时发一条通知，验证 ctx.emit_notification 落进宿主通知队列。"""

from fastapi import APIRouter


def register(ctx):
    """注册一个最小端点，并在注册阶段发通知。"""
    router = APIRouter()
    ctx.emit_notification("插件已就绪", "通知夹具在 register 阶段发出了这条通知", "info")

    @router.get("/ping")
    def ping() -> dict:
        """返回插件 id（验证宿主分发到了本插件）。"""
        return {"pong": ctx.plugin_id}

    return router
''')
r = upload("/api/plugins/install", zip_dir(notifier_src))
ok, _ = envelope(r, 201)
r = client.get("/api/plugin-host/notifications", params={"cursor": 0})
ok2, body = envelope(r, 200)
items = (body.get("data") or {}).get("items") or []
check("通知端点可用且返回外壳", ok and ok2, r.text[:300])
check("register 阶段的 emit_notification 进了队列",
      any(item.get("plugin_id") == NOTIFIER_ID and "插件已就绪" == item.get("title") for item in items),
      str(items)[:300])
check("通知项含 level 与时间戳",
      all({"seq", "plugin_id", "title", "body", "level", "at"} <= set(x) for x in items), str(items)[:200])
head = (body.get("data") or {}).get("cursor") or 0
r = client.get("/api/plugin-host/notifications", params={"cursor": head})
check("游标之后没有重复通知",
      ((r.json().get("data") or {}).get("items") or []) == [], r.text[:200])
r = client.get(f"/api/plugins/{NOTIFIER_ID}/x/ping")
ok, body = envelope(r, 200)
check("第二个 L3 插件的端点也能被分发到",
      ok and (body.get("data") or {}).get("pong") == NOTIFIER_ID, r.text[:300])

print("== 9. 卸载：登记、静态产物与端点一起消失 ==")
for pid in (BROKEN_ID, NOTIFIER_ID, PLUGIN_ID):
    r = client.delete(f"/api/plugins/{pid}")
    ok, _ = envelope(r, 200)
    check(f"卸载 {pid} → 200", ok, r.text[:200])
check("卸载后登记表为空", registry.all_entries() == {}, str(registry.all_entries())[:200])
r = client.get(f"/api/plugins/{PLUGIN_ID}/x/hello")
check("卸载后端点 → 404 PLUGIN_NOT_FOUND",
      (r.json().get("error") or {}).get("type") == "PLUGIN_NOT_FOUND", r.text[:200])
r = client.get(f"/plugins/{PLUGIN_ID}/ui/index.js")
check("卸载后前端产物 → 404", r.status_code == 404, r.text[:200])

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
