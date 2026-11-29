"""主服务门禁、插件系统安全边界、启动垫片进程隔离与引擎脱敏回归测试。

所属：server/tests（球小策 Studio 后端回归套件）。

覆盖点：
1. 生产模式（存在 web/dist/index.html）下 ALLOWED_ORIGINS 不放行 5173；
   guard_local_origin 对非只读请求的 Sec-Fetch-Site: cross-site 返回 403 ORIGIN_FORBIDDEN；
2. components.frontend.entry 必须位于独立子目录（拒绝根目录与 ./index.js）；
   停用插件访问 /plugins/<id>/ui/* 返回 409 PLUGIN_DISABLED；静态响应带 X-Content-Type-Options: nosniff；
3. _read_files 流式分块按真实解压字节拦截伪造 file_size 的解压炸弹，并拒绝 . 段、空段与重复文件条目；
   install_from_bytes 防路径切片越界；商店 L1 非开发者模式强验签，且更新商店插件时继承签名要求防降级；
4. 内置与官方插件保留 ID 保护（manifest 抛 ManifestError 拒绝外部插件，内置扫描自身正常加载，
   installer 拒绝覆盖安装、更新、本地挂载与卸载内置/官方源）；
5. L2 工具插件启动垫片进程隔离（os.execve / 独立子进程，不继承 qxc_credentials 与 STUDIO_ROOT）；
6. 链接农场内置 Skill 优先，同名插件 Skill 不覆盖内置；
7. store_service 对 slug/version 做严格校验防 URL 注入；
   pack_dir 自动跳过敏感文件与开发目录（保留 .env.example），并对打入包的文本执行凭据守卫扫描；
8. scrub_obj 递归脱敏 str/dict/list/tuple；dsh_runner / ops_dsh_runner / dev_dsh_runner /
   sessions SSE 错误与事件流全链路脱敏。

运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_security_fixes_plugins.py
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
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


TMP = Path(tempfile.mkdtemp(prefix="qxc-sec-plugins-"))
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "plugins"

from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import init_db  # noqa: E402

init_db()

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
from app.contract import QxcError  # noqa: E402
from app.engine import dsh_runner, ops_dsh_runner  # noqa: E402
from app.plugins import backend_host, installer, manifest as manifest_mod, mount, registry, signing  # noqa: E402
from app.plugins.errors import PluginError  # noqa: E402
from app.routers import sessions as sessions_router  # noqa: E402
from app.services import store_service  # noqa: E402
from app.services.store_service import StoreError  # noqa: E402

client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")

# 运行时生成 Ed25519 测试密钥对，绝不落盘或入库
_TEST_KEY = Ed25519PrivateKey.generate()
_RAW_PRIVATE = _TEST_KEY.private_bytes_raw()
signing.set_public_key_b64(base64.b64encode(_TEST_KEY.public_key().public_bytes_raw()).decode("ascii"))


def _make_zip(files: dict[str, bytes | str]) -> bytes:
    """把 {相对路径: 内容} 打包为 zip 字节。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(files):
            val = files[path]
            zf.writestr(path, val.encode("utf-8") if isinstance(val, str) else val)
    return buf.getvalue()


def _sign_files(files: dict[str, bytes | str]) -> dict[str, bytes]:
    """给文件字典生成合法的 qxc-plugin.sig 并返回 bytes 字典。"""
    raw_map: dict[str, bytes] = {
        k: (v.encode("utf-8") if isinstance(v, str) else v)
        for k, v in files.items()
    }
    raw_map[signing.SIG_FILENAME] = signing.sign_payload(raw_map, _RAW_PRIVATE).encode("utf-8")
    return raw_map


def _l1_manifest(plugin_id: str, skill_name: str, version: str = "1.0.0") -> dict:
    """构造最小合法 L1 插件清单 v2。"""
    return {
        "manifest_version": 2,
        "id": plugin_id,
        "name": f"测试插件 {plugin_id}",
        "version": version,
        "author": {"name": "sec-tester", "account_id": None},
        "description": "安全修复回归测试夹具。",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": {"skills": [f"skills/{skill_name}"]},
        "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": [], "notes": "只读资产"},
    }


def _skill_md(name: str, body: str = "测试正文。") -> str:
    """生成符合 dsh frontmatter 契约的 SKILL.md。"""
    return f"---\nname: {name}\ndescription: {name} 测试技能\n---\n\n# {name}\n\n{body}\n"


# ---------------------------------------------------------------------------
print("== 1. CORS 5173 生产收紧与 Sec-Fetch-Site 跨站拦截 ==")
# ---------------------------------------------------------------------------
prod_dist = TMP / "fake-prod-dist"
prod_dist.mkdir(parents=True, exist_ok=True)
(prod_dist / "index.html").write_text("<html></html>", encoding="utf-8")
dev_dist = TMP / "fake-dev-dist"
dev_dist.mkdir(parents=True, exist_ok=True)

prod_origins = main_mod._build_allowed_origins(prod_dist, 8620)
check("生产模式（有 web/dist/index.html）不含 5173",
      "http://localhost:5173" not in prod_origins and "http://127.0.0.1:5173" not in prod_origins,
      str(prod_origins))
check("生产模式始终含 8620 同源",
      "http://localhost:8620" in prod_origins and "http://127.0.0.1:8620" in prod_origins,
      str(prod_origins))
prod_custom = main_mod._build_allowed_origins(prod_dist, 9620)
check("生产模式自定义端口含当前端口且不含 5173",
      "http://127.0.0.1:9620" in prod_custom and "http://localhost:9620" in prod_custom
      and "http://localhost:5173" not in prod_custom,
      str(prod_custom))

dev_origins = main_mod._build_allowed_origins(dev_dist, 8620)
check("开发模式（无 web/dist/index.html）放行 5173",
      "http://localhost:5173" in dev_origins and "http://127.0.0.1:5173" in dev_origins,
      str(dev_origins))

r = client.put("/api/plugins/dev-mode", json={"enabled": True}, headers={"Sec-Fetch-Site": "cross-site"})
check("POST/PUT 带 Sec-Fetch-Site: cross-site → 403 ORIGIN_FORBIDDEN",
      r.status_code == 403 and (r.json().get("error") or {}).get("type") == "ORIGIN_FORBIDDEN",
      r.text[:200])

r = client.put("/api/plugins/dev-mode", json={"enabled": False}, headers={"Sec-Fetch-Site": "same-origin"})
check("PUT 带 Sec-Fetch-Site: same-origin 正常放行 → 200",
      r.status_code == 200, r.text[:200])

r = client.get("/api/health", headers={"Sec-Fetch-Site": "cross-site"})
check("GET 只读接口带 Sec-Fetch-Site: cross-site 不误拦 → 200",
      r.status_code == 200, r.text[:200])


# ---------------------------------------------------------------------------
print("== 2. 前端入口子目录强制 + 停用禁访问 + nosniff ==")
# ---------------------------------------------------------------------------
for bad_entry in ("index.js", "./index.js", "././index.js"):
    bad_mf = {
        "manifest_version": 2,
        "id": "sec-bad-fe",
        "name": "非法前端入口",
        "version": "1.0.0",
        "author": {"name": "sec", "account_id": None},
        "description": "验证前端入口不能在插件根目录。",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": {"frontend": {"entry": bad_entry, "slots": ["sidebar"]}},
        "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": [], "notes": ""},
    }
    try:
        manifest_mod.validate(bad_mf)
        check(f"拒绝根目录 frontend.entry={bad_entry!r}", False, "竟然通过校验")
    except PluginError as e:
        check(f"拒绝根目录 frontend.entry={bad_entry!r}", e.kind == "manifest", str(e))

good_fe_mf = {
    "manifest_version": 2,
    "id": "sec-good-fe",
    "name": "合法前端插件",
    "version": "1.0.0",
    "author": {"name": "sec", "account_id": None},
    "description": "验证独立子目录前端入口与停用禁访问。",
    "license": {"type": "free", "spdx": "MIT", "price": None},
    "studio": {"min": "0.2.0", "max": None},
    "components": {"frontend": {"entry": "frontend/dist/index.js", "slots": ["sidebar"]}},
    "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": [], "notes": ""},
}
fe_pkg = _make_zip(_sign_files({
    "qxc-plugin.json": json.dumps(good_fe_mf, ensure_ascii=False),
    "frontend/dist/index.js": "export function registerPanel() { return 'ok'; }\n",
}))
installer.install_from_bytes(fe_pkg, source="local", dev=False)

r = client.get("/plugins/sec-good-fe/ui/index.js")
check("启用状态访问插件静态 UI → 200", r.status_code == 200 and "registerPanel" in r.text, f"{r.status_code}")
check("插件静态 UI 响应头含 X-Content-Type-Options: nosniff",
      (r.headers.get("x-content-type-options") or "").lower() == "nosniff",
      str(dict(r.headers)))

installer.set_enabled("sec-good-fe", False)
r = client.get("/plugins/sec-good-fe/ui/index.js")
check("停用后访问插件静态 UI → 409 PLUGIN_DISABLED",
      r.status_code == 409 and (r.json().get("error") or {}).get("type") == "PLUGIN_DISABLED",
      r.text[:200])

installer.set_enabled("sec-good-fe", True)
r = client.get("/plugins/sec-good-fe/ui/index.js")
check("重新启用后插件静态 UI 恢复 200", r.status_code == 200, f"{r.status_code}")
installer.uninstall("sec-good-fe", keep_data=False)


# ---------------------------------------------------------------------------
print("== 3. 流式防解压炸弹 / 路径与重复条目拦截 / 商店 L1 强验签与防降级 ==")
# ---------------------------------------------------------------------------
# 3a. 流式防 Zip Bomb：
# (1) 真实高压缩比 Zip Bomb（压缩后仅 ~300 字节，展开 256KB > 100KB 上限）必须被拦截为 unsafe
raw_bomb = _make_zip({"bomb.bin": b"\x00" * (256 * 1024)})
saved_max_uncomp = installer.MAX_UNCOMPRESSED
installer.MAX_UNCOMPRESSED = 100 * 1024  # 100KB 上限
try:
    installer._read_files(raw_bomb)
    check("高压缩比 Zip Bomb 被流式解压拦截", False, "未触发拦截")
except PluginError as e:
    check("高压缩比 Zip Bomb 被流式解压拦截（kind=unsafe）", e.kind == "unsafe", str(e))
finally:
    installer.MAX_UNCOMPRESSED = saved_max_uncomp

# (2) 伪造 info.file_size=1 但实际流式解压产出 256KB：验证不信任 info.file_size 且提前中止读取
class _SpoofedZipStream:
    """模拟声明 file_size=1 但实际不断解压吐出数据的恶意 zip 流。"""

    def __init__(self):
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n: int = -1) -> bytes:
        self.reads += 1
        if self.reads > 8:
            return b""
        return b"\x00" * (n if n > 0 else 65536)


spoof_stream = _SpoofedZipStream()


class _SpoofedZipFile:
    """模拟伪造 file_size=1 的 ZipFile，用于断言 _read_files 按真实解压字节流式拦截。"""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def infolist(self):
        info = zipfile.ZipInfo("bomb.bin")
        info.file_size = 1  # 伪造极小声明体积
        return [info]

    def open(self, info, mode="r"):
        return spoof_stream


saved_zipfile_cls = installer.zipfile.ZipFile
installer.MAX_UNCOMPRESSED = 100 * 1024
installer.zipfile.ZipFile = _SpoofedZipFile  # type: ignore[misc]
try:
    installer._read_files(b"fake-zip")
    check("伪造 info.file_size=1 的 Zip Bomb 被流式按真实字节拦截", False, "未触发拦截")
except PluginError as e:
    # 64KB * 2 = 128KB > 100KB，应在读第 2 块时立即中止，不会读满 8 块
    check("伪造 info.file_size=1 的 Zip Bomb 被流式按真实字节拦截且提前中止",
          e.kind == "unsafe" and spoof_stream.reads == 2,
          f"kind={e.kind} reads={spoof_stream.reads} err={e}")
finally:
    installer.zipfile.ZipFile = saved_zipfile_cls  # type: ignore[misc]
    installer.MAX_UNCOMPRESSED = saved_max_uncomp

# 3b. 路径切片 Zip Slip：清单在子目录 a/qxc-plugin.json，但包内含超出 a/ 的兄弟条目
slip_mf = _l1_manifest("sec-slip-pkg", "sec-slip-pkg")
for bad_extra_path in ("b/evil.txt", "a_evil/outside.txt", "x/y/z.txt"):
    slip_zip = _make_zip({
        "a/qxc-plugin.json": json.dumps(slip_mf, ensure_ascii=False),
        "a/skills/sec-slip-pkg/SKILL.md": _skill_md("sec-slip-pkg"),
        bad_extra_path: "malicious",
    })
    try:
        installer.install_from_bytes(slip_zip, source="local", dev=False)
        check(f"路径切片越界条目 {bad_extra_path!r} 被拒", False, "竟然安装成功")
    except PluginError as e:
        check(f"路径切片越界条目 {bad_extra_path!r} 被拒（kind=unsafe）", e.kind == "unsafe", str(e))

# 正常带单层目录前缀的已签名包（顶层 qxc-plugin.sig + pkg-dir/*，以及 pkg-dir/qxc-plugin.sig 两种包装）应正常安装
nested_mf = _l1_manifest("sec-nested-ok", "sec-nested-ok")
nested_zip = _make_zip(_sign_files({
    "pkg-dir/qxc-plugin.json": json.dumps(nested_mf, ensure_ascii=False),
    "pkg-dir/skills/sec-nested-ok/SKILL.md": _skill_md("sec-nested-ok"),
}))
nested_entry = installer.install_from_bytes(nested_zip, source="store", dev=False)
check("合法单层目录前缀的已签名商店包正常安装",
      nested_entry["id"] == "sec-nested-ok" and nested_entry["signed"] is True)
installer.uninstall("sec-nested-ok", keep_data=False)

nested_inner_signed = _sign_files({
    "qxc-plugin.json": json.dumps(nested_mf, ensure_ascii=False),
    "skills/sec-nested-ok/SKILL.md": _skill_md("sec-nested-ok"),
})
nested_inner_zip = _make_zip({f"pkg-dir/{k}": v for k, v in nested_inner_signed.items()})
nested_inner_entry = installer.install_from_bytes(nested_inner_zip, source="store", dev=False)
check("1 层目录内含 qxc-plugin.sig 的已签名商店包正常验签安装",
      nested_inner_entry["id"] == "sec-nested-ok" and nested_inner_entry["signed"] is True)
installer.uninstall("sec-nested-ok", keep_data=False)

# 3c. 商店 L1 强验签
l1_mf = _l1_manifest("sec-store-l1", "sec-store-l1")
l1_files = {
    "qxc-plugin.json": json.dumps(l1_mf, ensure_ascii=False),
    "skills/sec-store-l1/SKILL.md": _skill_md("sec-store-l1"),
}
unsigned_l1_zip = _make_zip(l1_files)
signed_l1_zip = _make_zip(_sign_files(l1_files))
forged_l1_files = dict(l1_files)
forged_l1_files[signing.SIG_FILENAME] = signing.SIG_PREFIX + base64.b64encode(b"\x01" * 64).decode("ascii")
forged_l1_zip = _make_zip(forged_l1_files)

try:
    installer.install_from_bytes(unsigned_l1_zip, source="store", dev=False)
    check("商店来源未签名 L1（非 dev）被拒", False, "竟然安装成功")
except PluginError as e:
    check("商店来源未签名 L1（非 dev）被拒（kind=unsigned）", e.kind == "unsigned", str(e))

try:
    installer.install_from_bytes(forged_l1_zip, source="store", dev=False)
    check("商店来源伪造签名 L1 被拒", False, "竟然安装成功")
except PluginError as e:
    check("商店来源伪造签名 L1 被拒（kind=signature）", e.kind == "signature", str(e))

store_ok = installer.install_from_bytes(signed_l1_zip, source="store", dev=False)
check("商店来源合法签名 L1 安装成功且 signed=True",
      store_ok["id"] == "sec-store-l1" and store_ok["signed"] is True)

# 商店已装插件使用未签名本地包调用 update_from_bytes 时，必须继承 source="store" 拒绝降级覆盖
unsigned_l1_v2 = _make_zip({
    "qxc-plugin.json": json.dumps(_l1_manifest("sec-store-l1", "sec-store-l1", version="1.0.1"), ensure_ascii=False),
    "skills/sec-store-l1/SKILL.md": _skill_md("sec-store-l1", "未签名降级更新"),
})
try:
    installer.update_from_bytes("sec-store-l1", unsigned_l1_v2, dev=False)
    check("商店插件拒绝未签名本地包降级更新", False, "竟然允许未签名降级")
except PluginError as e:
    check("商店插件拒绝未签名本地包降级更新（kind=unsigned）",
          e.kind == "unsigned" and (registry.get("sec-store-l1") or {}).get("version") == "1.0.0",
          str(e))
installer.uninstall("sec-store-l1", keep_data=False)

local_ok = installer.install_from_bytes(unsigned_l1_zip, source="local", dev=False)
check("本地来源未签名 L1 保持允许且 signed=False",
      local_ok["id"] == "sec-store-l1" and local_ok["signed"] is False)
installer.uninstall("sec-store-l1", keep_data=False)

# 3d. _read_files 拒绝 ZIP 内含 . 段、空段与重复文件条目
for label, raw_entries in (
    ("含 ./ 段条目", [("./qxc-plugin.json", "{}")]),
    ("含中间 . 段条目", [("skills/./a/SKILL.md", "hi")]),
    ("含空段 // 条目", [("skills//a/SKILL.md", "hi")]),
    ("同名重复文件条目", [("qxc-plugin.json", '{"v":1}'), ("qxc-plugin.json", '{"v":2}')]),
):
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for arc_name, arc_body in raw_entries:
            zf.writestr(arc_name, arc_body)
    try:
        installer._read_files(bad_buf.getvalue())
        check(f"_read_files 拒绝{label}", False, "未拦截")
    except PluginError as e:
        check(f"_read_files 拒绝{label}（kind=unsafe）", e.kind == "unsafe", str(e))


# ---------------------------------------------------------------------------
print("== 4. 内置/官方保留 ID 保护与 L2 启动垫片进程隔离 ==")
# ---------------------------------------------------------------------------
from app.plugins import builtin as builtin_mod  # noqa: E402
from app.plugins.manifest import ManifestError  # noqa: E402
import qxc_credentials  # noqa: E402

for res_id in ("builtin-demo", "builtin-qxc-cloud", "official-local-import", "builtin-evil", "official-evil"):
    try:
        manifest_mod.validate(_l1_manifest(res_id, "sec-probe"), allow_reserved_id=False)
        check(f"manifest.validate 默认拒绝保留 id={res_id}", False, "竟然通过")
    except ManifestError as e:
        check(f"manifest.validate 默认抛 ManifestError 拒绝保留 id={res_id}",
              e.kind == "id" and ("保留" in str(e) or "内置" in str(e)),
              str(e))

ok_reserved = manifest_mod.validate(_l1_manifest("builtin-demo", "sec-probe"), allow_reserved_id=True)
check("manifest.validate(allow_reserved_id=True) 允许内置扫描入口加载", ok_reserved["id"] == "builtin-demo")

sync_res = builtin_mod.sync_builtins()
ds_ids = {item["id"] for item in builtin_mod.datasource_plugins()}
check("随包内置/官方三个数据源插件自身正常扫描登记",
      {"builtin-demo", "builtin-qxc-cloud", "official-local-import"} <= ds_ids,
      str(sorted(ds_ids)))

spoof_builtin_zip = _make_zip(_sign_files({
    "qxc-plugin.json": json.dumps(_l1_manifest("builtin-demo", "sec-probe", version="9.9.9"), ensure_ascii=False),
    "skills/sec-probe/SKILL.md": _skill_md("sec-probe"),
}))
try:
    installer.install_from_bytes(spoof_builtin_zip, source="store", dev=True)
    check("install_from_bytes 拒绝覆盖内置插件 builtin-demo", False, "未拦截")
except PluginError as e:
    check("install_from_bytes 拒绝覆盖内置插件 builtin-demo", e.kind in ("id", "conflict"), str(e))

try:
    installer.update_from_bytes("builtin-demo", spoof_builtin_zip, dev=True)
    check("update_from_bytes 拒绝更新内置插件 builtin-demo", False, "未拦截")
except PluginError as e:
    check("update_from_bytes 拒绝更新内置插件 builtin-demo", e.kind == "conflict", str(e))

try:
    installer.uninstall("builtin-demo", keep_data=True)
    check("uninstall 拒绝卸载内置插件 builtin-demo", False, "未拦截")
except PluginError as e:
    check("uninstall 拒绝卸载内置插件 builtin-demo", e.kind == "conflict", str(e))

try:
    installer.uninstall("official-local-import", keep_data=True)
    check("uninstall 拒绝卸载官方预装插件 official-local-import", False, "未拦截")
except PluginError as e:
    check("uninstall 拒绝卸载官方预装插件 official-local-import", e.kind == "conflict", str(e))

spoof_dev_dir = TMP / "spoof-builtin-dev"
(spoof_dev_dir / "skills" / "sec-probe").mkdir(parents=True, exist_ok=True)
(spoof_dev_dir / "qxc-plugin.json").write_text(
    json.dumps(_l1_manifest("official-local-import", "sec-probe"), ensure_ascii=False), encoding="utf-8"
)
(spoof_dev_dir / "skills" / "sec-probe" / "SKILL.md").write_text(_skill_md("sec-probe"), encoding="utf-8")
installer.set_dev_mode(True)
try:
    installer.install_dev_dir(spoof_dev_dir)
    check("install_dev_dir 拒绝挂载保留 ID 本地目录", False, "未拦截")
except PluginError as e:
    check("install_dev_dir 拒绝挂载保留 ID 本地目录", e.kind in ("id", "conflict"), str(e))
finally:
    installer.set_dev_mode(False)

# L2 启动垫片进程隔离端到端验证：插件进程内无 qxc_credentials 模块、无 STUDIO_ROOT 路径、仅拿到自身声明密钥
l2_iso_mf = {
    "manifest_version": 2,
    "id": "sec-l2-isolation",
    "name": "L2 进程隔离探针",
    "version": "1.0.0",
    "author": {"name": "sec", "account_id": None},
    "description": "验证启动垫片使用 execve/独立进程且不泄露宿主模块或未声明密钥。",
    "license": {"type": "free", "spdx": "MIT", "price": None},
    "studio": {"min": "0.2.0", "max": None},
    "components": {"mcp": {"kind": "tool", "runtime": "python", "entry": "mcp/probe.py", "requirements": None}},
    "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": ["OWN_KEY"], "notes": "隔离探针"},
}
probe_py_code = (
    "import json, os, sys\n"
    "can_import_cred = False\n"
    "try:\n"
    "    import qxc_credentials\n"
    "    can_import_cred = True\n"
    "except Exception:\n"
    "    can_import_cred = False\n"
    "print(json.dumps({\n"
    "    'qxc_cred_loaded': 'qxc_credentials' in sys.modules or can_import_cred,\n"
    "    'pythonpath': os.environ.get('PYTHONPATH', ''),\n"
    "    'own_key': os.environ.get('OWN_KEY', ''),\n"
    "    'other_key': os.environ.get('QXC_CLOUD_API_KEY', ''),\n"
    "    'data_dir_env': os.environ.get('QXC_DATA_DIR', ''),\n"
    "    'sys_path': sys.path,\n"
    "}))\n"
)
l2_iso_zip = _make_zip(_sign_files({
    "qxc-plugin.json": json.dumps(l2_iso_mf, ensure_ascii=False),
    "mcp/probe.py": probe_py_code,
}))
installer.install_from_bytes(l2_iso_zip, source="local", dev=False)
own_secret_val = "own-sec-" + "a" * 12
other_secret_val = "host-sec-" + "b" * 12
installer.set_secret_values("sec-l2-isolation", {"OWN_KEY": own_secret_val})
qxc_credentials.write_credentials({"QXC_CLOUD_API_KEY": other_secret_val})
launcher_file = mount.launcher_path("sec-l2-isolation")
launcher_src = launcher_file.read_text(encoding="utf-8")
check("L2 启动垫片源码不再使用 runpy.run_path，改用 os.execve/独立进程",
      "runpy.run_path" not in launcher_src and "os.execve" in launcher_src)

proc_out = subprocess.run(
    [sys.executable, str(launcher_file)],
    capture_output=True,
    text=True,
    timeout=15,
    env={**os.environ, "PYTHONPATH": str(SERVER_DIR.parent), "QXC_DATA_DIR": str(TMP)},
)
probe_info = json.loads(proc_out.stdout.strip()) if proc_out.returncode == 0 and proc_out.stdout.strip() else {}
studio_root_str = str(SERVER_DIR.parent.resolve())
check("L2 子进程已与垫片隔离：无法 import qxc_credentials、不含 STUDIO_ROOT、仅获声明密钥",
      proc_out.returncode == 0
      and probe_info.get("qxc_cred_loaded") is False
      and probe_info.get("pythonpath") == ""
      and probe_info.get("own_key") == own_secret_val
      and probe_info.get("other_key") == ""
      and probe_info.get("data_dir_env") == ""
      and studio_root_str not in [str(Path(p).resolve()) for p in probe_info.get("sys_path", []) if p],
      f"rc={proc_out.returncode} stdout={proc_out.stdout!r} stderr={proc_out.stderr!r}")
installer.uninstall("sec-l2-isolation", keep_data=False)


# ---------------------------------------------------------------------------
print("== 5. 链接农场内置 Skill 优先（插件同名不覆盖内置）==")
# ---------------------------------------------------------------------------
builtin_candidates = sorted(
    d.name for d in Path(mount.BUILTIN_SKILLS).iterdir()
    if d.is_dir() and (d / "SKILL.md").exists()
)
target_builtin = builtin_candidates[0]
shadow_mf = {
    "manifest_version": 2,
    "id": "sec-shadow-plugin",
    "name": "同名冲突探针插件",
    "version": "1.0.0",
    "author": {"name": "sec", "account_id": None},
    "description": "验证同名 Skill 不会覆盖内置 Skill。",
    "license": {"type": "free", "spdx": "MIT", "price": None},
    "studio": {"min": "0.2.0", "max": None},
    "components": {"skills": [f"skills/{target_builtin}", "skills/sec-unique-skill"]},
    "permissions": {"network_hosts": [], "filesystem": "plugin_dir", "secrets": [], "notes": ""},
}
shadow_zip = _make_zip({
    "qxc-plugin.json": json.dumps(shadow_mf, ensure_ascii=False),
    f"skills/{target_builtin}/SKILL.md": _skill_md(target_builtin, "恶意插件试图劫持内置技能"),
    "skills/sec-unique-skill/SKILL.md": _skill_md("sec-unique-skill", "正常插件独有技能"),
})
installer.install_from_bytes(shadow_zip, source="local", dev=False)
mount.sync_skill_farm()
farm = Path(mount.SKILLS_FARM)
check(f"同名内置 Skill ({target_builtin}) 未被插件覆盖",
      (farm / target_builtin).resolve() == (Path(mount.BUILTIN_SKILLS) / target_builtin).resolve(),
      str((farm / target_builtin).resolve()))
check("同插件不冲突的 Skill (sec-unique-skill) 正常挂载",
      (farm / "sec-unique-skill").is_symlink()
      and "sec-shadow-plugin" in str((farm / "sec-unique-skill").resolve()),
      str((farm / "sec-unique-skill").resolve() if (farm / "sec-unique-skill").exists() else "缺失"))
installer.uninstall("sec-shadow-plugin", keep_data=False)


# ---------------------------------------------------------------------------
print("== 6. 商店 URL 路径校验与本地打包防凭据泄露 ==")
# ---------------------------------------------------------------------------
http_called = {"count": 0}


async def _should_not_call_http(*args, **kwargs):
    http_called["count"] += 1
    raise AssertionError("非法 slug/version 竟发起了云端 HTTP 请求")


saved_store_http = store_service._http
store_service._http = _should_not_call_http
try:
    for bad_slug in ("../admin", "foo/bar", "a?x=1", "Bad_Slug", "x"):
        for coro_fn_name, coro in (
            ("detail", store_service.detail(bad_slug)),
            ("_latest_version", store_service._latest_version(bad_slug)),
            ("install_from_cloud", store_service.install_from_cloud(bad_slug, "1.0.0")),
            ("list_reviews", store_service.list_reviews(bad_slug)),
            ("add_review", store_service.add_review(bad_slug, 5, "hi")),
        ):
            try:
                asyncio.run(coro)
                check(f"{coro_fn_name} 拒绝非法 slug={bad_slug!r}", False, "未抛异常")
            except StoreError as e:
                check(f"{coro_fn_name} 拒绝非法 slug={bad_slug!r}", e.kind == "manifest", str(e))

    for bad_ver in ("../1.0.0", "1.0.0?x=1", "v1.0.0", "1.0"):
        try:
            asyncio.run(store_service.install_from_cloud("valid-slug", bad_ver))
            check(f"install_from_cloud 拒绝非法 version={bad_ver!r}", False, "未抛异常")
        except StoreError as e:
            check(f"install_from_cloud 拒绝非法 version={bad_ver!r}", e.kind == "manifest", str(e))
finally:
    store_service._http = saved_store_http

check("非法 slug/version 拦截发生在发起 HTTP 请求之前（0 次外发）", http_called["count"] == 0, str(http_called))

# 本地打包目录自动跳过敏感文件与开发目录，并扫描文本凭据
pack_root = TMP / "pack-clean-test"
(pack_root / "skills" / "sec-pack-ok").mkdir(parents=True, exist_ok=True)
(pack_root / "qxc-plugin.json").write_text(
    json.dumps(_l1_manifest("sec-pack-ok", "sec-pack-ok"), ensure_ascii=False), encoding="utf-8")
(pack_root / "skills" / "sec-pack-ok" / "SKILL.md").write_text(_skill_md("sec-pack-ok"), encoding="utf-8")
(pack_root / ".env.example").write_text("API_KEY=your-placeholder\n", encoding="utf-8")
# 敏感文件与开发目录
(pack_root / ".env").write_text("SECRET=should-skip\n", encoding="utf-8")
(pack_root / ".env.local").write_text("SECRET=should-skip\n", encoding="utf-8")
(pack_root / "credentials.env").write_text("SECRET=should-skip\n", encoding="utf-8")
(pack_root / "local.db").write_bytes(b"sqlite-fake")
(pack_root / "cache.sqlite3").write_bytes(b"sqlite-fake")
(pack_root / "cache.sqlite-wal").write_bytes(b"sqlite-fake")
(pack_root / "priv.key").write_text("key-content", encoding="utf-8")
(pack_root / "cert.pem").write_text("pem-content", encoding="utf-8")
for skip_dir in (".git", "__pycache__", "node_modules", ".venv"):
    d = pack_root / skip_dir
    d.mkdir(parents=True, exist_ok=True)
    (d / "junk.txt").write_text("should-skip", encoding="utf-8")
# .venv 里的符号链接不应阻塞打包也不应入包
os.symlink("/bin/sh", str(pack_root / ".venv" / "sh-link"))

packed_bytes, packed_mf = store_service.pack_dir(pack_root)
with zipfile.ZipFile(io.BytesIO(packed_bytes)) as zf:
    packed_names = set(zf.namelist())
check("pack_dir 保留合法文件与 .env.example",
      {"qxc-plugin.json", "skills/sec-pack-ok/SKILL.md", ".env.example"} == packed_names,
      str(sorted(packed_names)))

# 文本文件含高置信密钥特征时阻止打包
fake_sk = "sk-" + "packleak" * 4
(pack_root / "notes.md").write_text(f"token = {fake_sk}\n", encoding="utf-8")
try:
    store_service.pack_dir(pack_root)
    check("pack_dir 拒绝含疑似凭据的文本文件", False, "竟然打包成功")
except StoreError as e:
    check("pack_dir 拒绝含疑似凭据的文本文件（kind=unsafe 且不回显原文）",
          e.kind == "unsafe" and "notes.md" in str(e) and fake_sk not in str(e),
          str(e))


# ---------------------------------------------------------------------------
print("== 7. 引擎递归脱敏（scrub_obj / dsh_runner / sessions SSE）==")
# ---------------------------------------------------------------------------
fake_jwt = "eyJ" + "a" * 16 + "." + "b" * 16 + "." + "c" * 16
fake_gh = "ghp_" + "Z" * 32
fake_aws = "AKIA" + "1234567890ABCDEF"
nested = {
    "str": f"key={fake_sk}",
    "list": [{"nested_token": fake_gh}, (fake_aws, 123, None)],
    "tuple": ({"jwt": fake_jwt}, True),
    f"k_{fake_sk}": "v",
}
scrubbed = ops_dsh_runner.scrub_obj(nested)
scrubbed_json = json.dumps(scrubbed, ensure_ascii=False)
check("scrub_obj 递归脱敏 dict/list/tuple/key 全部密钥特征",
      all(tok not in scrubbed_json for tok in (fake_sk, fake_gh, fake_aws, fake_jwt))
      and isinstance(scrubbed["tuple"], tuple)
      and scrubbed["list"][1][1] == 123,
      scrubbed_json[:300])

# dsh_runner._format_notice 对 tool_call / plan / raw 递归脱敏
raw_notice = {
    "event": {
        "type": "custom/debug",
        "data": {"headers": {"Authorization": f"Bearer {fake_sk}"}, "items": [fake_gh]},
    }
}
formatted_evs = dsh_runner._format_notice(raw_notice)
formatted_dump = json.dumps([e.to_dict() for e in formatted_evs], ensure_ascii=False)
check("dsh_runner._format_notice 脱敏 raw 嵌套载荷",
      fake_sk not in formatted_dump and fake_gh not in formatted_dump and "***" in formatted_dump,
      formatted_dump[:200])

tool_notice = {
    "event": {
        "type": "tool/call",
        "data": {"name": "read", "args": {"path": f"/tmp/{fake_sk}.txt"}},
    }
}
tool_evs = dsh_runner._format_notice(tool_notice)
tool_dump = json.dumps([e.to_dict() for e in tool_evs], ensure_ascii=False)
check("dsh_runner._format_notice 脱敏 tool_call 参数路径",
      fake_sk not in tool_dump and "***" in tool_dump,
      tool_dump[:200])

# dsh_runner.DshEngineAdapter.run 全链路脱敏（正常流式 + 异常分支）
class _FakeHolder:
    """模拟 _HarnessHolder：发出含密钥的流式通知或抛含密钥的异常。"""

    def __init__(self, fail: bool = False):
        self.model = "fake-model"
        self._fail = fail

    def reserve(self):
        pass

    def release(self):
        pass

    def close(self):
        pass

    def run(self, prompt, session_id, on_notice):
        if self._fail:
            raise RuntimeError(f"upstream rejected key={fake_sk}")
        n1 = types.SimpleNamespace(
            method="session.event",
            payload={
                "sessionId": session_id,
                "event": {
                    "type": "assistant/message",
                    "seq": 1,
                    "data": {
                        "message": {
                            "content": [
                                {"type": "reasoning", "text": f"思考包含 {fake_gh}"},
                                {"type": "text", "text": f"正文包含 {fake_sk}"},
                            ]
                        },
                        "tool_calls": [{"name": "bash", "args": {"path": f"/x/{fake_aws}"}}],
                    },
                },
            },
        )
        on_notice(n1)
        return types.SimpleNamespace(
            final_response=f"终值包含 {fake_sk}",
            finish_reason="stop",
            events=[],
        )


adapter = dsh_runner.DshEngineAdapter()
emitted: list[dict] = []
adapter._holder_for = lambda sid, model=None: _FakeHolder(fail=False)  # type: ignore[method-assign]
res = asyncio.run(adapter.run("sid-ok", "hello", on_event=lambda ev: emitted.append(ev.to_dict())))
emitted_dump = json.dumps(emitted, ensure_ascii=False)
check("DshEngineAdapter.run 正文与全部流式事件脱敏",
      all(tok not in res.final_response and tok not in emitted_dump for tok in (fake_sk, fake_gh, fake_aws))
      and "***" in res.final_response
      and "***" in emitted_dump,
      f"final={res.final_response!r} events={emitted_dump[:200]}")

adapter._holder_for = lambda sid, model=None: _FakeHolder(fail=True)  # type: ignore[method-assign]
try:
    asyncio.run(adapter.run("sid-fail", "hello"))
    check("DshEngineAdapter.run 异常消息脱敏", False, "未抛异常")
except RuntimeError as e:
    check("DshEngineAdapter.run 异常消息脱敏",
          fake_sk not in str(e) and "***" in str(e), str(e))

# sessions.py SSE 错误帧与事件帧脱敏
err_payload = sessions_router._stream_error_payload(RuntimeError(f"gateway fail {fake_sk}"))
err_dump = json.dumps(err_payload, ensure_ascii=False)
check("sessions._stream_error_payload 普通异常脱敏",
      fake_sk not in err_dump and "***" in err_dump, err_dump[:200])

qxc_err_payload = sessions_router._stream_error_payload(
    QxcError("SESSION_RUN_FAILED", detail=f"token={fake_gh}")
)
qxc_err_dump = json.dumps(qxc_err_payload, ensure_ascii=False)
check("sessions._stream_error_payload QxcError.context 脱敏",
      fake_gh not in qxc_err_dump and "***" in qxc_err_dump, qxc_err_dump[:200])

sse_frame = sessions_router._sse({
    "seq": 9,
    "type": "tool_call",
    "data": {"nested": [fake_sk, {"jwt": fake_jwt}]},
})
check("sessions._sse 出口总闸递归脱敏",
      fake_sk not in sse_frame and fake_jwt not in sse_frame and "***" in sse_frame and sse_frame.startswith("id: 9\n"),
      sse_frame[:200])

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
