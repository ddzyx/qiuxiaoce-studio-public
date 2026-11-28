"""插件体系核心回归：安装 → 挂载 → 引擎可发现 → 停用 → 更新/回滚 → 卸载 + 全部拒绝用例。

所属：server/tests（球小策 Studio 后端回归套件）。

覆盖点：
1. 四个夹具（L1 资产包 / L2 工具 / L2 数据源 / 带 backend 的 L3）全流程：
   安装 → 挂载（DSH_HOME/skills 软链、插件 Prompt 行、插件规则进 effective_patches、
   数据字典镜像工作区、L2 stdio patch 字段）→ 停用摘除 → 更新 → 失败更新自动回滚 →
   回滚接口 → 卸载（keep_data 两种）；
2. 拒绝用例各返回**不同**错误码：摘要不符、zip-slip、符号链接条目、超 20MB、
   未钉版依赖、包内疑似密钥、付费、未签名 L2（非开发者模式）、id 非法、
   Skill name 与目录名不一致、studio.min 高于当前版本；
3. 密钥只写不读：落 B 类凭据文件、键名带 QXC_PLUGIN_ 前缀、接口不回显值；
4. 设置按插件 settings schema 校验；日志有生命周期记录；开发者模式可开关。

隔离：数据、资产、插件安装根全部落临时目录（tests/_iso.py），不触碰真实 data/ 与 engine-assets/。
签名用运行时生成的 Ed25519 密钥对（不落盘、不入库），公钥经 signing.set_public_key_b64 注入。
运行方式：
    cd server && .venv/bin/python tests/test_plugins_core.py
"""
import io
import json
import re
import shutil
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


TMP = Path(tempfile.mkdtemp(prefix="qxc-plugins-core-"))
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "plugins"

from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

from app.db import db, init_db  # noqa: E402

init_db()

import app.main as main_mod  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.engine import rules_loader  # noqa: E402
from app.plugins import installer, mount, registry, signing  # noqa: E402
from app.plugins import manifest as manifest_mod  # noqa: E402
from app.services import store_service  # noqa: E402

client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")

ENVELOPE_KEYS = {"code", "msg", "data", "ai_note", "request_id"}
PLUGINS_DIR = TMP / "plugins"
FARM = TMP / "dsh_home" / "skills"
MCP_PATCH = TMP / "dsh_home" / "patches" / "qxc-plugins.patch.yml"
CRED_FILE = TMP / "config" / "credentials.env"


# ---------------------------------------------------------------------------
# 夹具打包与签名（运行时生成密钥对，公钥注入到签名模块）
# ---------------------------------------------------------------------------

import base64  # noqa: E402

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

_DEV_KEY = Ed25519PrivateKey.generate()
_RAW_PRIVATE = _DEV_KEY.private_bytes_raw()
signing.set_public_key_b64(base64.b64encode(_DEV_KEY.public_key().public_bytes_raw()).decode())


def fixture_files(name: str) -> dict[str, bytes]:
    """读一个夹具源目录为 {相对路径: 字节}。"""
    root = FIXTURES / name
    out: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[path.relative_to(root).as_posix()] = path.read_bytes()
    return out


def build_package(name: str, *, overrides: dict | None = None, sign: bool = True,
                  extra: dict | None = None) -> bytes:
    """把夹具目录打成 zip；overrides 覆盖/删除（值 None）指定文件，sign 决定是否附签名。

    Args:
        name: 夹具目录名。
        overrides: {相对路径: 新内容(str/bytes) 或 None（删除）}。
        sign: 是否生成 qxc-plugin.sig。
        extra: 额外追加的文件 {相对路径: 内容}。
    """
    files = fixture_files(name)
    for path, content in (overrides or {}).items():
        if content is None:
            files.pop(path, None)
        else:
            files[path] = content.encode("utf-8") if isinstance(content, str) else content
    for path, content in (extra or {}).items():
        files[path] = content.encode("utf-8") if isinstance(content, str) else content
    if sign:
        files[signing.SIG_FILENAME] = signing.sign_payload(files, _RAW_PRIVATE).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(files):
            zf.writestr(path, files[path])
    return buf.getvalue()


def manifest_of(name: str) -> dict:
    """读夹具清单（未校验的原始 JSON）。"""
    return json.loads((FIXTURES / name / "qxc-plugin.json").read_text(encoding="utf-8"))


def manifest_text(name: str, **changes) -> str:
    """在夹具清单上改几个字段，返回 JSON 文本。"""
    data = manifest_of(name)
    data.update(changes)
    return json.dumps(data, ensure_ascii=False)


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


SEEN_CODES: list[str] = []


def upload(path: str, data: bytes):
    """按 multipart 上传一个 zip 到指定安装端点，并记录返回的错误码。"""
    resp = client.post(path, files={"file": ("probe.zip", data, "application/zip")})
    try:
        err = (resp.json().get("error") or {}).get("type")
    except Exception:  # noqa: BLE001
        err = None
    if err:
        SEEN_CODES.append(err)
    return resp


def prompt_sources() -> set[str]:
    """wb_prompts 里出现过的来源标记集合。"""
    with db() as conn:
        return {r["source"] for r in conn.execute("SELECT source FROM wb_prompts")}


def merged_patch_text() -> str:
    """规则派生 patch 的正文（规则是否真的并进 system prompt 的证据）。

    先调一次 effective_patches()：派生 patch 只在引擎取用 patch 列表时重写，
    直接读文件可能读到上一次合并的旧内容（会误判"插件规则还在"）。
    """
    rules_loader.effective_patches()
    path = Path(rules_loader.MERGED_PATCH)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def current_target(plugin_id: str) -> str:
    """插件 current 软链解析出的版本目录名（未安装返回空串）。"""
    link = PLUGINS_DIR / plugin_id / "current"
    return Path(link).resolve().name if link.exists() or link.is_symlink() else ""


LANE = "plugin-qxc-fixture-tool"
DS_LANE = "plugin-qxc-fixture-datasource"

# ---------------------------------------------------------------------------
print("== 1. 开发者模式开关 ==")
# ---------------------------------------------------------------------------
r = client.get("/api/plugins/dev-mode")
ok, body = envelope(r, 200)
check("GET /dev-mode → 200 且默认关闭", ok and body.get("data") == {"enabled": False}, r.text[:200])

r = client.put("/api/plugins/dev-mode", json={"enabled": True})
ok, body = envelope(r, 200)
check("打开开发者模式 → 200 enabled=true", ok and (body.get("data") or {}).get("enabled") is True, r.text[:200])

r = client.put("/api/plugins/dev-mode", json={"enabled": False})
ok, body = envelope(r, 200)
check("关闭开发者模式 → 200 enabled=false", ok and (body.get("data") or {}).get("enabled") is False, r.text[:200])

# ---------------------------------------------------------------------------
print("== 2. 拒绝用例（各错误码不同，且都发生在落盘之前）==")
# ---------------------------------------------------------------------------
r = upload("/api/plugins/install", b"not a zip")
ok, body = envelope(r, 422, "PLUGIN_MANIFEST_INVALID")
check("非 zip 包 → 422 PLUGIN_MANIFEST_INVALID", ok, r.text[:300])

# 注入：摘要不符（云端安装路径会带 expect_sha256）
# 打桩点是 store_service._http（云端唯一出口）：第一次调用返回「详情」（带 latest_version），
# 第二次是下载，返回合法包体但把 x-qxc-sha256 改成全 0，安装器据此判 PLUGIN_HASH_MISMATCH。
_PKG = build_package("asset-pack")


class _FakeCloudResp:
    """伪造云服务响应：下载返回合法包体 + 错误的摘要头。"""

    status_code = 200

    def __init__(self, download: bool):
        self.content = _PKG if download else b""
        self.headers = {"x-qxc-sha256": "0" * 64} if download else {}

    def json(self):
        """详情接口的响应体（安装前要先取最新版本号）。"""
        return {"code": 200, "data": {"id": "qxc-fixture-asset", "latest_version": "1.0.0"}}


async def _fake_http(method, path, **kwargs):  # noqa: ARG001  只按路径区分详情与下载
    """伪造云端出口：详情与下载各返回一次。"""
    return _FakeCloudResp(download="/download/" in str(path))


_saved_http = store_service._http
store_service._http = _fake_http
r = client.post("/api/plugins/store/install/cloud", json={"slug": "qxc-fixture-asset", "version": ""})
store_service._http = _saved_http
if (r.json().get("error") or {}).get("type"):
    SEEN_CODES.append((r.json()["error"])["type"])
ok, body = envelope(r, 422, "PLUGIN_HASH_MISMATCH")
check("云端摘要不符 → 422 PLUGIN_HASH_MISMATCH", ok, r.text[:300])

# zip-slip
slip = build_package("asset-pack", extra={"../escape.txt": "越界内容"})
r = upload("/api/plugins/install", slip)
ok, body = envelope(r, 422, "PLUGIN_PACKAGE_UNSAFE")
check("含 ../ 越界路径 → 422 PLUGIN_PACKAGE_UNSAFE", ok, r.text[:300])

# 符号链接条目
link_buf = io.BytesIO()
with zipfile.ZipFile(link_buf, "w") as zf:
    zf.writestr("qxc-plugin.json", manifest_text("asset-pack"))
    info = zipfile.ZipInfo("skills/evil-link")
    info.external_attr = (0o120000 | 0o755) << 16
    zf.writestr(info, "/etc/passwd")
r = upload("/api/plugins/install", link_buf.getvalue())
ok, body = envelope(r, 422, "PLUGIN_PACKAGE_UNSAFE")
check("含符号链接条目 → 422 PLUGIN_PACKAGE_UNSAFE", ok, r.text[:300])

# 超 20MB（缩小上限，避免真的造大包）
# L1 资产包不带签名也能装（只有 L2/L3 强制签名），这里有意用未签名包
good_l1 = build_package("asset-pack", sign=False)
saved_max = installer.MAX_PAYLOAD
installer.MAX_PAYLOAD = 16
r = upload("/api/plugins/install", good_l1)
installer.MAX_PAYLOAD = saved_max
ok, body = envelope(r, 413, "PLUGIN_PACKAGE_TOO_LARGE")
check("包体超 20MB 上限 → 413 PLUGIN_PACKAGE_TOO_LARGE", ok, r.text[:300])

# 未钉版依赖
unpinned = build_package("mcp-tool", overrides={
    "qxc-plugin.json": manifest_text("mcp-tool").replace(
        '"requirements": null', '"requirements": "mcp/requirements.txt"'),
}, extra={"mcp/requirements.txt": "requests>=2.0\n"})
client.put("/api/plugins/dev-mode", json={"enabled": True})  # 先确保不被签名拦截
r = upload("/api/plugins/install", unpinned)
ok, body = envelope(r, 422, "PLUGIN_DEPENDENCY_UNPINNED")
check("requirements 未钉版 → 422 PLUGIN_DEPENDENCY_UNPINNED", ok, r.text[:300])

# 包内疑似密钥（假密钥运行时拼接，源码里不留字面量）
fake_key = "sk-" + "probe" * 6
leaky = build_package("asset-pack", extra={"rules/leak.md": f"# 配置\n\nkey = {fake_key}\n"})
r = upload("/api/plugins/install", leaky)
ok, body = envelope(r, 422, "PLUGIN_SUSPECTED_SECRET")
check("包内含疑似密钥 → 422 PLUGIN_SUSPECTED_SECRET", ok, r.text[:300])
check("疑似密钥报错只给路径不回显内容",
      "rules/leak.md" in json.dumps(body, ensure_ascii=False) and fake_key not in json.dumps(body, ensure_ascii=False),
      r.text[:200])

# 付费插件
paid = build_package("asset-pack", overrides={
    "qxc-plugin.json": manifest_text("asset-pack", license={"type": "paid", "spdx": "MIT", "price": 9.9}),
})
r = upload("/api/plugins/install", paid)
ok, body = envelope(r, 403, "PLUGIN_LICENSE_PAID")
check("付费插件 → 403 PLUGIN_LICENSE_PAID", ok, r.text[:300])

# id 非法
bad_id = build_package("asset-pack", overrides={"qxc-plugin.json": manifest_text("asset-pack", id="Bad_ID")})
r = upload("/api/plugins/install", bad_id)
ok, body = envelope(r, 422, "PLUGIN_ID_INVALID")
check("插件 id 非法 → 422 PLUGIN_ID_INVALID", ok, r.text[:300])

# Skill name 与目录名不一致
bad_skill = build_package("asset-pack", overrides={
    "skills/qxc-fixture-asset/SKILL.md": (
        "---\nname: other-name\ndescription: 名不副实\n---\n\n# 名不副实\n"),
})
r = upload("/api/plugins/install", bad_skill)
ok, body = envelope(r, 422, "PLUGIN_SKILL_NAME")
check("Skill name ≠ 目录名 → 422 PLUGIN_SKILL_NAME", ok, r.text[:300])

# studio.min 高于当前版本
too_new = build_package("asset-pack", overrides={
    "qxc-plugin.json": manifest_text("asset-pack", studio={"min": "99.0.0", "max": None}),
})
r = upload("/api/plugins/install", too_new)
ok, body = envelope(r, 409, "PLUGIN_STUDIO_VERSION_MISMATCH")
check("studio.min 高于当前版本 → 409 PLUGIN_STUDIO_VERSION_MISMATCH", ok, r.text[:300])
check("十类拒绝原因各对应不同错误码（共 11 次拒绝、10 个不同码）",
      len(set(SEEN_CODES)) == 10, str(sorted(set(SEEN_CODES))))
check("拒绝用例后没有任何插件落盘", registry.all_entries() == {}, str(registry.all_entries())[:200])

# ---------------------------------------------------------------------------
print("== 3. L1 资产包：安装 → 挂载 → 引擎可发现 ==")
# ---------------------------------------------------------------------------
r = upload("/api/plugins/install", good_l1)
ok, body = envelope(r, 201)
l1 = body.get("data") or {}
check("L1 夹具安装 → 201", ok and l1.get("id") == "qxc-fixture-asset", r.text[:300])
check("L1 等级=1 且已启用", l1.get("level") == 1 and l1.get("enabled") is True, str(l1)[:200])
check("L1 来源=local、未签名（L1 允许）", l1.get("source") == "local" and l1.get("signed") is False, str(l1)[:200])

skill_link = FARM / "qxc-fixture-asset"
check("DSH_HOME/skills 出现同名软链", skill_link.is_symlink(), str(skill_link))
check("软链指向插件 current 版本目录",
      skill_link.is_symlink() and "versions/1.0.0" in str(skill_link.resolve()),
      str(skill_link.resolve()) if skill_link.exists() else "缺失")
check("插件 Prompt 已入库（source=plugin:<id>）", "plugin:qxc-fixture-asset" in prompt_sources(),
      str(prompt_sources()))
check("插件规则并入引擎 patch（正文可见「插件夹具规则」）",
      "插件夹具规则" in merged_patch_text(), merged_patch_text()[-200:])
check("规则派生 patch 生效且包含内容", bool(rules_loader.effective_patches()), str(rules_loader.effective_patches()))
check("数据字典镜像到工作区 plugin-dicts/<id>/",
      (TMP / "workspace" / "plugin-dicts" / "qxc-fixture-asset" / "qxc-fixture-fields.md").is_file())
agent_skill = FARM / "qxc-plugin-qxc-fixture-asset-agents" / "SKILL.md"
check("插件角色宿主 Skill 已生成", agent_skill.is_file(), str(agent_skill))
check("宿主 Skill 的 name 等于目录名（引擎硬要求）",
      "name: qxc-plugin-qxc-fixture-asset-agents" in agent_skill.read_text(encoding="utf-8")
      if agent_skill.is_file() else False)
check("角色档案在宿主 Skill 的 roles/ 下",
      (FARM / "qxc-plugin-qxc-fixture-asset-agents" / "roles" / "qxc-fixture-analyst.md").is_file())

# ---------------------------------------------------------------------------
print("== 4. L2 工具插件：签名 + patch 字段 ==")
# ---------------------------------------------------------------------------
# 先关掉开发者模式：未签名的 L2 必须被拒
client.put("/api/plugins/dev-mode", json={"enabled": False})
r = upload("/api/plugins/install", build_package("mcp-tool", sign=False))
ok, body = envelope(r, 403, "PLUGIN_UNSIGNED")
check("未签名 L2（非开发者模式）→ 403 PLUGIN_UNSIGNED", ok, r.text[:300])

r = upload("/api/plugins/install", build_package("mcp-tool"))
ok, body = envelope(r, 201)
l2 = body.get("data") or {}
check("已签名 L2 工具安装 → 201 且等级=2", ok and l2.get("level") == 2 and l2.get("signed") is True,
      r.text[:300])

patch_text = MCP_PATCH.read_text(encoding="utf-8") if MCP_PATCH.exists() else ""
check("生成 qxc-plugins.patch.yml", MCP_PATCH.is_file())
check("patch 含该插件条目 id=plugin-<id>", f'"{LANE}"' in patch_text or LANE in patch_text, patch_text[:200])
check("patch 的 serverName 是 id 转下划线", '"qxc_fixture_tool"' in patch_text, patch_text[:300])
check("patch transport=stdio", '"stdio"' in patch_text)
check("patch failOnStartupError=false", "failOnStartupError: false" in patch_text)
check("patch 的 args 指向启动垫片", "launcher.py" in patch_text)
check("patch 的 cwd 指向插件当前版本目录", "/current" in patch_text)
check("patch 含 QXC_PLUGIN_DIR/DATA_DIR 环境变量",
      "QXC_PLUGIN_DIR" in patch_text and "QXC_PLUGIN_DATA_DIR" in patch_text)

# patch 必须是合法 YAML，且字段落位正确（引擎按这份配置拉起子进程）
import yaml  # noqa: E402

try:
    parsed = yaml.safe_load(patch_text) or []
    entry_cfg = (parsed[0]["insert"][0] if parsed and parsed[0].get("insert") else {})
except Exception as e:  # noqa: BLE001
    entry_cfg = {}
    print(f"    YAML 解析失败：{e}")
cfg = entry_cfg.get("config") or {}
check("patch 是合法 YAML 且条目结构正确",
      entry_cfg.get("id") == LANE and entry_cfg.get("name") == "@deepseek-ai/dsh-mcp-client", str(entry_cfg)[:300])
check("patch 的 command/args/env/cwd 字段齐全",
      bool(cfg.get("command")) and isinstance(cfg.get("args"), list) and bool(cfg.get("cwd"))
      and isinstance(cfg.get("env"), dict) and cfg.get("failOnStartupError") is False, str(cfg)[:300])
check("patch 不含任何密钥值（凭据纪律）",
      "probe" not in patch_text and "API_KEY" not in patch_text, patch_text[:300])
check("插件 MCP patch 进入引擎 patch 列表",
      str(MCP_PATCH) in [str(p) for p in rules_loader.effective_patches()],
      str(rules_loader.effective_patches()))

# ---------------------------------------------------------------------------
print("== 5. L2 数据源插件：不写进引擎 patch ==")
# ---------------------------------------------------------------------------
r = upload("/api/plugins/install", build_package("datasource"))
ok, body = envelope(r, 201)
ds = body.get("data") or {}
check("L2 数据源插件安装 → 201 且等级=2", ok and ds.get("level") == 2, r.text[:300])
check("多插件同时启用时各自 Prompt 都在（不互相覆盖）",
      {"plugin:qxc-fixture-asset", "plugin:qxc-fixture-datasource"} <= prompt_sources(),
      str(prompt_sources()))
patch_text = MCP_PATCH.read_text(encoding="utf-8") if MCP_PATCH.exists() else ""
check("数据源插件不写进 qxc-plugins.patch.yml", DS_LANE not in patch_text, patch_text[:300])

# ---------------------------------------------------------------------------
print("== 6. L3 扩展插件（带 backend，未签名在非开发者模式被拒）==")
# ---------------------------------------------------------------------------
r = upload("/api/plugins/install", build_package("ext-backend", sign=False))
ok, body = envelope(r, 403, "PLUGIN_UNSIGNED")
check("未签名 L3（非开发者模式）→ 403 PLUGIN_UNSIGNED", ok, r.text[:300])

r = upload("/api/plugins/install", build_package("ext-backend"))
ok, body = envelope(r, 201)
l3 = body.get("data") or {}
check("已签名 L3 安装 → 201 且等级=3", ok and l3.get("level") == 3, r.text[:300])

# ---------------------------------------------------------------------------
print("== 7. 秘密与设置（只写不读）==")
# ---------------------------------------------------------------------------
secret_value = "probe-value-" + "x" * 8
r = client.put("/api/plugins/qxc-fixture-tool/secrets", json={"secrets": {"API_KEY": secret_value}})
ok, body = envelope(r, 200)
check("写入密钥 → 200 且回显已配置短名",
      ok and (body.get("data") or {}).get("configured") == ["API_KEY"], r.text[:300])
check("接口响应里不含密钥值", secret_value not in r.text)
cred_text = CRED_FILE.read_text(encoding="utf-8") if CRED_FILE.is_file() else ""
check("密钥落 B 类凭据文件且键名带 QXC_PLUGIN_ 前缀",
      "QXC_PLUGIN_QXC_FIXTURE_TOOL_API_KEY" in cred_text, cred_text[:100].replace(secret_value, "***"))
check("凭据文件里确实是写入的值", secret_value in cred_text)

r = client.get("/api/plugins/qxc-fixture-tool")
ok, body = envelope(r, 200)
detail = body.get("data") or {}
check("详情只报已配置短名，不含值",
      detail.get("secrets_configured") == ["API_KEY"] and secret_value not in r.text, r.text[:300])

r = client.put("/api/plugins/qxc-fixture-tool/secrets", json={"secrets": {"NOT_DECLARED": "x"}})
ok, body = envelope(r, 422, "PLUGIN_SECRET_NOT_DECLARED")
check("未声明的密钥短名 → 422 PLUGIN_SECRET_NOT_DECLARED", ok, r.text[:300])

r = client.put("/api/plugins/qxc-fixture-tool/secrets", json={"secrets": {"API_KEY": ""}})
ok, body = envelope(r, 200)
check("空串删除密钥 → configured 为空", ok and (body.get("data") or {}).get("configured") == [], r.text[:300])
client.put("/api/plugins/qxc-fixture-tool/secrets", json={"secrets": {"API_KEY": secret_value}})

r = client.put("/api/plugins/qxc-fixture-ext/settings", json={"mode": "fast", "extra": 1})
ok, body = envelope(r, 422, "PLUGIN_SETTINGS_INVALID")
check("设置键不在 schema 内 → 422 PLUGIN_SETTINGS_INVALID", ok, r.text[:300])

r = client.put("/api/plugins/qxc-fixture-ext/settings", json={"mode": "fast"})
ok, body = envelope(r, 200)
check("设置按 schema 保存 → 200", ok and (body.get("data") or {}).get("mode") == "fast", r.text[:300])
r = client.get("/api/plugins/qxc-fixture-ext/settings")
ok, body = envelope(r, 200)
check("读回设置一致", ok and body.get("data") == {"mode": "fast"}, r.text[:300])

# ---------------------------------------------------------------------------
print("== 8. 列表 / 详情 / 日志 ==")
# ---------------------------------------------------------------------------
r = client.get("/api/plugins")
ok, body = envelope(r, 200)
items = body.get("data") or []
check("GET /api/plugins → 4 个插件", ok and len(items) == 4, str([i.get("id") for i in items])[:200])
check("列表字段齐全（id/name/version/level/enabled/source/signed/conflicts/permissions）",
      all({"id", "name", "version", "level", "enabled", "source", "signed", "conflicts",
           "permissions"} <= set(i) for i in items), str(items[:1])[:300])

r = client.get("/api/plugins/qxc-fixture-asset")
ok, body = envelope(r, 200)
d = body.get("data") or {}
check("GET 详情含 manifest 与 versions",
      ok and d.get("manifest", {}).get("manifest_version") == 2 and d.get("versions") == ["1.0.0"],
      r.text[:300])

r = client.get("/api/plugins/no-such-plugin")
ok, body = envelope(r, 404, "PLUGIN_NOT_FOUND")
check("未安装的 id → 404 PLUGIN_NOT_FOUND", ok, r.text[:300])

r = client.get("/api/plugins/qxc-fixture-asset/logs?limit=50")
ok, body = envelope(r, 200)
logs = body.get("data") or {}
check("日志返回行且含 install 事件",
      ok and any("install" in line for line in logs.get("lines") or []), str(logs)[:300])

# ---------------------------------------------------------------------------
print("== 9. 停用 / 启用（摘除与恢复挂载）==")
# ---------------------------------------------------------------------------
r = client.put("/api/plugins/qxc-fixture-asset/enabled", json={"enabled": False})
ok, body = envelope(r, 200)
check("停用 L1 → 200 enabled=false", ok and (body.get("data") or {}).get("enabled") is False, r.text[:300])
check("停用后技能软链被摘除", not (FARM / "qxc-fixture-asset").is_symlink())
check("停用后插件 Prompt 被回收", "plugin:qxc-fixture-asset" not in prompt_sources(), str(prompt_sources()))
check("停用后角色宿主 Skill 被删除", not (FARM / "qxc-plugin-qxc-fixture-asset-agents").exists())
check("停用后规则不再进 patch", "插件夹具规则" not in merged_patch_text())

r = client.put("/api/plugins/qxc-fixture-tool/enabled", json={"enabled": False})
ok, body = envelope(r, 200)
check("停用 L2 工具 → 200", ok, r.text[:300])
check("停用后 L2 条目从 patch 移除",
      not (MCP_PATCH.exists() and LANE in MCP_PATCH.read_text(encoding="utf-8")))

r = client.put("/api/plugins/qxc-fixture-asset/enabled", json={"enabled": True})
ok, _ = envelope(r, 200)
r = client.put("/api/plugins/qxc-fixture-tool/enabled", json={"enabled": True})
ok2, _ = envelope(r, 200)
check("重新启用恢复挂载",
      ok and ok2 and (FARM / "qxc-fixture-asset").is_symlink()
      and LANE in MCP_PATCH.read_text(encoding="utf-8"))

r = client.put("/api/plugins/no-such-plugin/enabled", json={"enabled": True})
ok, body = envelope(r, 404, "PLUGIN_NOT_FOUND")
check("启停未安装插件 → 404 PLUGIN_NOT_FOUND", ok, r.text[:300])

# ---------------------------------------------------------------------------
print("== 10. 更新 / 失败自动回滚 / 回滚接口 ==")
# ---------------------------------------------------------------------------
# 故意失败一：包里 Skill name 与目录名不一致（校验阶段失败，版本目录不动）
bad_update = build_package("asset-pack", overrides={
    "qxc-plugin.json": manifest_text("asset-pack", version="1.0.1"),
    "skills/qxc-fixture-asset/SKILL.md": "---\nname: other\ndescription: 名不副实\n---\n\n# x\n",
})
r = upload("/api/plugins/qxc-fixture-asset/update", bad_update)
ok, body = envelope(r, 422, "PLUGIN_SKILL_NAME")
check("更新包校验失败 → 422 PLUGIN_SKILL_NAME", ok, r.text[:300])
check("失败更新后仍是原版本", registry.get("qxc-fixture-asset")["version"] == "1.0.0")
check("失败更新后 current 仍指向原版本", current_target("qxc-fixture-asset") == "1.0.0",
      current_target("qxc-fixture-asset"))

# 故意失败二：切换完成后挂载抛错（模拟磁盘/权限类故障），必须自动回滚
new_pkg = build_package("asset-pack", overrides={
    "qxc-plugin.json": manifest_text("asset-pack", version="1.0.2")})
saved_mount = mount.mount_all
def _boom():
    raise RuntimeError("模拟挂载失败")
mount.mount_all = _boom
r = upload("/api/plugins/qxc-fixture-asset/update", new_pkg)
mount.mount_all = saved_mount
ok, body = envelope(r, 500, "PLUGIN_INSTALL_FAILED")
check("切换后挂载失败 → 500 PLUGIN_INSTALL_FAILED", ok, r.text[:300])
check("挂载失败自动回滚版本号", registry.get("qxc-fixture-asset")["version"] == "1.0.0",
      str(registry.get("qxc-fixture-asset"))[:200])
check("挂载失败自动回滚 current 软链", current_target("qxc-fixture-asset") == "1.0.0",
      current_target("qxc-fixture-asset"))

# 正常更新到 1.0.1
good_update = build_package("asset-pack", overrides={
    "qxc-plugin.json": manifest_text("asset-pack", version="1.0.1")})
r = upload("/api/plugins/qxc-fixture-asset/update", good_update)
ok, body = envelope(r, 200)
check("更新到 1.0.1 → 200", ok and (body.get("data") or {}).get("version") == "1.0.1", r.text[:300])
check("current 指向新版本", current_target("qxc-fixture-asset") == "1.0.1", current_target("qxc-fixture-asset"))
check("软链仍有效（技能可发现）", (FARM / "qxc-fixture-asset").is_symlink())
check("旧版本目录被保留", "1.0.0" in installer.version_dirs("qxc-fixture-asset"),
      str(installer.version_dirs("qxc-fixture-asset")))

r = client.post("/api/plugins/qxc-fixture-asset/rollback")
ok, body = envelope(r, 200)
check("回滚接口 → 200 且版本回到 1.0.0",
      ok and (body.get("data") or {}).get("version") == "1.0.0", r.text[:300])
check("回滚后 current 指向 1.0.0", current_target("qxc-fixture-asset") == "1.0.0",
      current_target("qxc-fixture-asset"))

r = client.post("/api/plugins/qxc-fixture-tool/rollback")
ok, body = envelope(r, 409, "PLUGIN_NO_ROLLBACK")
check("只有一个版本时回滚 → 409 PLUGIN_NO_ROLLBACK", ok, r.text[:300])

r = client.post("/api/plugins/no-such-plugin/rollback")
ok, body = envelope(r, 404, "PLUGIN_NOT_FOUND")
check("回滚未安装插件 → 404 PLUGIN_NOT_FOUND", ok, r.text[:300])

# 版本目录上限：连装三个版本后只留当前 + 2 个旧版本
for ver in ("1.0.2", "1.0.3", "1.0.4"):
    pkg = build_package("asset-pack", overrides={
        "qxc-plugin.json": manifest_text("asset-pack", version=ver)})
    upload("/api/plugins/qxc-fixture-asset/update", pkg)
dirs = installer.version_dirs("qxc-fixture-asset")
check("旧版本目录最多保留 2 个（共 3 个版本目录）", len(dirs) == 3, str(dirs))

# ---------------------------------------------------------------------------
print("== 11. 开发者模式挂载本地目录 ==")
# ---------------------------------------------------------------------------
dev_src = TMP / "dev-src-asset"
shutil.copytree(FIXTURES / "asset-pack", dev_src)
# 同一 id 已从包安装：先卸载再挂本地目录（否则 PLUGIN_ID_CONFLICT，这是有意设计）
r = client.delete("/api/plugins/qxc-fixture-asset?keep_data=true")
ok, _ = envelope(r, 200)
check("卸载已装包以便挂本地目录 → 200", ok)
client.put("/api/plugins/dev-mode", json={"enabled": False})
r = client.post("/api/plugins/dev-link", json={"path": str(dev_src)})
ok, body = envelope(r, 403, "PLUGIN_DEV_MODE_REQUIRED")
check("非开发者模式挂本地目录 → 403 PLUGIN_DEV_MODE_REQUIRED", ok, r.text[:300])

client.put("/api/plugins/dev-mode", json={"enabled": True})
r = client.post("/api/plugins/dev-link", json={"path": str(dev_src)})
ok, body = envelope(r, 201)
dev_entry = body.get("data") or {}
check("开发者模式挂载本地目录 → 201 source=dev",
      ok and dev_entry.get("source") == "dev", r.text[:300])
check("挂载后软链指向本地目录",
      (FARM / "qxc-fixture-asset").is_symlink()
      and Path(FARM / "qxc-fixture-asset").resolve() == dev_src.resolve() / "skills" / "qxc-fixture-asset",
      str(Path(FARM / "qxc-fixture-asset").resolve()))

r = client.delete("/api/plugins/qxc-fixture-asset?keep_data=true")
ok, body = envelope(r, 200)
check("卸载开发者插件 → 200", ok and (body.get("data") or {}).get("removed") is True, r.text[:300])
check("卸载开发者插件不动本地代码目录", dev_src.is_dir() and (dev_src / "qxc-plugin.json").is_file())
check("卸载后软链被摘除", not (FARM / "qxc-fixture-asset").is_symlink())
client.put("/api/plugins/dev-mode", json={"enabled": False})

# ---------------------------------------------------------------------------
print("== 12. 卸载：keep_data 两种 ==")
# ---------------------------------------------------------------------------
ext_root = PLUGINS_DIR / "qxc-fixture-ext"
(ext_root / "data").mkdir(parents=True, exist_ok=True)
(ext_root / "data" / "probe.json").write_text('{"kept": true}', encoding="utf-8")

r = client.delete("/api/plugins/qxc-fixture-ext?keep_data=true")
ok, body = envelope(r, 200)
check("卸载（keep_data=true）→ 200 data_kept=true",
      ok and (body.get("data") or {}).get("data_kept") is True, r.text[:300])
check("插件目录被删、私有数据保留",
      not (ext_root / "versions").exists() and (ext_root / "data" / "probe.json").is_file(),
      str(list(ext_root.iterdir()) if ext_root.exists() else "已删除"))
check("卸载后登记表里没有该插件", registry.get("qxc-fixture-ext") is None)

r = upload("/api/plugins/install", build_package("ext-backend"))
ok, _ = envelope(r, 201)
(ext_root / "data").mkdir(parents=True, exist_ok=True)
(ext_root / "data" / "probe.json").write_text('{"kept": true}', encoding="utf-8")
r = client.delete("/api/plugins/qxc-fixture-ext?keep_data=false")
ok, body = envelope(r, 200)
check("卸载（keep_data=false）→ 200 data_kept=false",
      ok and (body.get("data") or {}).get("data_kept") is False, r.text[:300])
check("keep_data=false 时插件目录整目录删除", not ext_root.exists())

r = client.delete("/api/plugins/qxc-fixture-ext")
ok, body = envelope(r, 404, "PLUGIN_NOT_FOUND")
check("重复卸载 → 404 PLUGIN_NOT_FOUND", ok, r.text[:300])

r = client.delete("/api/plugins/qxc-fixture-tool")
ok, body = envelope(r, 200)
check("卸载 L2 工具 → 200", ok, r.text[:300])
check("卸载后 patch 文件被删除或不再含该插件",
      not MCP_PATCH.exists() or LANE not in MCP_PATCH.read_text(encoding="utf-8"))

r = client.delete("/api/plugins/qxc-fixture-datasource")
ok, body = envelope(r, 200)
check("卸载数据源插件 → 200", ok, r.text[:300])
check("全部卸载后登记表为空", registry.all_entries() == {}, str(registry.all_entries())[:200])
check("全部卸载后农场只剩内置与用户资产",
      all(not p.name.startswith("qxc-fixture") for p in FARM.iterdir() if p.is_dir() or p.is_symlink()),
      str([p.name for p in FARM.iterdir()])[:200])

# ---------------------------------------------------------------------------
print("== 13. 路由层与契约卫生 ==")
# ---------------------------------------------------------------------------
plugins_router = (SERVER_DIR / "app" / "routers" / "plugins.py").read_text(encoding="utf-8")
check("插件路由不出现 HTTPException", "HTTPException" not in plugins_router)
check("已合流商店路由（独立 store.py 已拆除）", not (SERVER_DIR / "app" / "routers" / "store.py").exists())
check("plugins 路由不直接自建安装目录（走安装器）",
      "INSTALLED_DIR" not in plugins_router and "registry.json" not in plugins_router)
store_service_src = (SERVER_DIR / "app" / "services" / "store_service.py").read_text(encoding="utf-8")
check("store_service 已无 v1 安装/挂载代码",
      not any(t in store_service_src for t in ("manifest_version\": 1", "def mount_all", "def sync_skill_farm",
                                               "def _farm_sources", "qxc-user-mcp")), "")

from app.contract.errors import ERRORS  # noqa: E402
from app.contract.notes import NOTES  # noqa: E402

plugin_codes = [k for k in ERRORS if k.startswith("PLUGIN_")]
check("插件错误码登记齐全（≥20 个）", len(plugin_codes) >= 20, str(len(plugin_codes)))
check("插件错误码 fix 不含空话",
      not [k for k in plugin_codes if any(v in ERRORS[k].fix for v in ("稍后再试", "联系客服", "未知错误"))],
      str(plugin_codes))
plugin_notes = {k: v for k, v in NOTES.items() if k.startswith("plugins.")}
check("插件（含商店合流）29 个端点全部有 ≥40 字 ai_note",
      len(plugin_notes) == 29 and all(len(v) >= 40 for v in plugin_notes.values()),
      f"{len(plugin_notes)} 条 {sorted(plugin_notes)}")
check("serverName 转换符合 dsh 约束",
      re.fullmatch(r"[A-Za-z0-9_-]{1,32}", manifest_mod.server_name("acme-xg-tools")) is not None
      and manifest_mod.server_name("a" * 64).__len__() <= 32)

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
