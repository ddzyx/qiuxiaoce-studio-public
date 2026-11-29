"""L1 report_prompts 插件挂载、云同步恢复白名单、工坊打包与提交回归测试。

所属：server/tests（球小策 Studio 后端回归套件）。
隔离：数据根、资产目录与插件目录全部经 tests/_iso.py 隔离到临时目录，不触碰真实 data/ 与 engine-assets/。

运行方式：
    server/.venv/bin/python server/tests/test_workshop_pack_and_report_plugins.py
"""
from __future__ import annotations

import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(TESTS_DIR))

TMP_DIR = Path(tempfile.mkdtemp(prefix="qxc_test_wp_rp_"))

from _iso import isolate  # noqa: E402

isolate(TMP_DIR)

from fastapi.testclient import TestClient  # noqa: E402
from app import config as cfg  # noqa: E402
from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.plugins import installer as plugin_installer, manifest as plugin_manifest, mount as plugin_mount  # noqa: E402
from app.plugins.errors import PluginError  # noqa: E402
from app.services import report_prompts_service, store_service, sync_service  # noqa: E402
from app.services.store_service import StoreError  # noqa: E402
from app.services.sync_service import SyncError  # noqa: E402

init_db()
client = TestClient(app, base_url="http://127.0.0.1")

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    """记录单条断言结果。"""
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name}" + (f" -> {detail}" if detail else ""))


def _make_zip_bytes(files: dict[str, str | bytes]) -> bytes:
    """在内存中构建 zip 压缩包。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(rel, data)
    return buf.getvalue()


def _base_manifest(pid: str, components: dict, *, version: str = "0.1.0") -> dict:
    """构造合规 qxc-plugin.json v2 清单字典。"""
    return {
        "manifest_version": 2,
        "id": pid,
        "name": f"测试插件 {pid}",
        "version": version,
        "author": {"name": "测试作者", "account_id": None},
        "description": "自动化回归测试 L1 插件包",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": components,
        "permissions": {
            "network_hosts": [],
            "filesystem": None,
            "secrets": [],
            "notes": "纯文本 L1 测试插件",
        },
    }


def _template_md(key: str, title: str, *, needs_pack: bool = True, pack_kind: str = "prematch", body: str = "") -> str:
    """生成带合规 frontmatter 的报告模板 Markdown。"""
    body_text = body or f"# {title}\n请严格基于已挂载比赛数据包分析 {key} 对应维度，缺失字段写「暂无」，不得编造。"
    return (
        "---\n"
        f"name: {key}\n"
        f"title: {title}\n"
        f"description: {title} 说明\n"
        f"needs_pack: {'true' if needs_pack else 'false'}\n"
        f"pack_kind: {pack_kind}\n"
        "---\n"
        f"{body_text}\n"
    )


def test_l1_report_prompts_mount_and_priority() -> None:
    """测试 1：L1 report_prompts 清单解析、安装/挂载、模板优先级（用户 > 内置 > 插件）与 menu 红线。"""
    print("\n=== 1. L1 report_prompts 解析、挂载与合并优先级 ===")

    # 1a. 清单校验：接受 .md 与目录；拒绝越界与非 .md 文件后缀
    m_file = _base_manifest("rp-file", {"report_prompts": ["report-prompts/a.md"]})
    check("manifest accepts .md file", plugin_manifest.level(plugin_manifest.validate(m_file)) == 1)

    m_dir = _base_manifest("rp-dir", {"report_prompts": ["report-prompts"]})
    check("manifest accepts directory entry", plugin_manifest.level(plugin_manifest.validate(m_dir)) == 1)

    try:
        plugin_manifest.validate(_base_manifest("rp-bad-ext", {"report_prompts": ["report-prompts/a.txt"]}))
        check("manifest rejects non-md report_prompts", False, "未抛出 PluginError")
    except PluginError as e:
        check("manifest rejects non-md report_prompts", "只允许目录或 .md 文件" in str(e), str(e))

    try:
        plugin_manifest.validate(_base_manifest("rp-trav", {"report_prompts": ["../outside.md"]}))
        check("manifest rejects path traversal", False, "未抛出 PluginError")
    except PluginError:
        check("manifest rejects path traversal", True)

    # 1b. 安装拦截：目录中含非 .md 文件或空目录必须拒绝
    bad_dir_zip = _make_zip_bytes({
        "qxc-plugin.json": json.dumps(m_dir, ensure_ascii=False),
        "report-prompts/note.txt": "not markdown",
    })
    try:
        plugin_installer.install_from_bytes(bad_dir_zip, source="local")
        check("installer rejects non-md inside report_prompts dir", False, "未拒绝")
    except PluginError as e:
        check("installer rejects non-md inside report_prompts dir", "缺少 .md" in str(e) or "只允许 .md" in str(e), str(e))

    # 1c. 安装并挂载两个插件：一个声明文件列表（含试图覆盖内置 prematch + 自定义 plugin-tactical），一个声明目录型
    p1_manifest = _base_manifest(
        "rp-plugin-one",
        {"report_prompts": ["report-prompts/prematch.md", "report-prompts/plugin-tactical.md"]},
    )
    p1_zip = _make_zip_bytes({
        "qxc-plugin.json": json.dumps(p1_manifest, ensure_ascii=False),
        "report-prompts/prematch.md": _template_md(
            "prematch", "插件覆盖赛前", body="# 插件版赛前\n这是一段长度足够的插件赛前模板内容，用于验证内置优先于插件。"
        ),
        "report-prompts/plugin-tactical.md": _template_md(
            "plugin-tactical", "插件战术版", body="# 插件战术\n这是一段长度足够的插件战术模板正文，仅用于验证挂载。"
        ),
    })
    p2_manifest = _base_manifest("rp-plugin-two", {"report_prompts": ["custom-prompts"]})
    p2_zip = _make_zip_bytes({
        "qxc-plugin.json": json.dumps(p2_manifest, ensure_ascii=False),
        "custom-prompts/dir-postmatch.md": _template_md(
            "dir-postmatch", "目录赛后模板", pack_kind="postmatch",
            body="# 目录赛后\n这是一段长度足够的目录扫描插件赛后复盘模板正文内容。"
        ),
    })

    plugin_installer.install_from_bytes(p1_zip, source="local")
    plugin_installer.install_from_bytes(p2_zip, source="local")
    mounted = plugin_mount.mount_all()
    check("mount_all returns report_prompts count >= 3", mounted.get("report_prompts", 0) >= 3, str(mounted))

    # 1d. 接口返回：data.menu 严格保持 4 项；插件模板字段正确；内置 > 插件
    res = client.get("/api/report/templates")
    check("GET /api/report/templates HTTP 200", res.status_code == 200, res.text)
    data = res.json()["data"]
    menu_keys = [m["key"] for m in data["menu"]]
    check("data.menu strictly stays 4 builtin items", menu_keys == ["prematch", "intel", "postmatch", "plain"], str(menu_keys))

    by_key = {t["key"]: t for t in data["templates"]}
    check(
        "builtin prematch beats plugin prematch",
        by_key["prematch"]["source"] == "builtin"
        and by_key["prematch"]["plugin_id"] is None
        and by_key["prematch"]["readonly"] is True
        and by_key["prematch"]["editable"] is False,
        str(by_key.get("prematch")),
    )
    check(
        "plugin-tactical mounted readonly",
        by_key.get("plugin-tactical", {}).get("source") == "plugin"
        and by_key["plugin-tactical"]["plugin_id"] == "rp-plugin-one"
        and by_key["plugin-tactical"]["readonly"] is True
        and by_key["plugin-tactical"]["editable"] is False,
        str(by_key.get("plugin-tactical")),
    )
    check(
        "dir-postmatch mounted from directory mode",
        by_key.get("dir-postmatch", {}).get("source") == "plugin"
        and by_key["dir-postmatch"]["plugin_id"] == "rp-plugin-two",
        str(by_key.get("dir-postmatch")),
    )

    # 精确读取被内置覆盖的插件模板
    exact_res = client.get("/api/report/templates/plugin:rp-plugin-one:prematch")
    check(
        "GET plugin:<id>:<key> accesses overridden plugin template",
        exact_res.status_code == 200
        and exact_res.json()["data"]["source"] == "plugin"
        and exact_res.json()["data"]["title"] == "插件覆盖赛前",
        exact_res.text,
    )

    # 1e. 用户优先级 > 插件（且即使用户目录放入同名 prematch.md，用户 > 内置 也生效）
    save_res = client.put(
        "/api/report/templates/plugin-tactical",
        json={
            "title": "用户覆盖战术版",
            "description": "用户自建覆盖插件",
            "needs_pack": True,
            "pack_kind": "prematch",
            "body": "# 用户覆盖版\n这是用户自建的战术模板正文内容，应当覆盖同名插件模板并可继续编辑。",
        },
    )
    check("PUT /api/report/templates/plugin-tactical succeeds", save_res.status_code == 200, save_res.text)
    after_list = client.get("/api/report/templates").json()["data"]
    check(
        "menu still stays 4 items after plugin & user templates",
        [m["key"] for m in after_list["menu"]] == ["prematch", "intel", "postmatch", "plain"],
    )
    after_by_key = {t["key"]: t for t in after_list["templates"]}
    check(
        "user overrides plugin in list_templates",
        after_by_key["plugin-tactical"]["source"] == "user"
        and after_by_key["plugin-tactical"]["plugin_id"] is None
        and after_by_key["plugin-tactical"]["readonly"] is False
        and after_by_key["plugin-tactical"]["editable"] is True,
        str(after_by_key["plugin-tactical"]),
    )
    got_tactical = report_prompts_service.get_template("plugin-tactical")
    check("user overrides plugin in get_template", got_tactical is not None and got_tactical["source"] == "user")

    # 单独验证用户目录存在同名内置模板文件时 用户 > 内置 优先级
    user_prematch = Path(cfg.USER_ASSETS_DIR) / "report-prompts" / "prematch.md"
    user_prematch.parent.mkdir(parents=True, exist_ok=True)
    user_prematch.write_text(
        _template_md("prematch", "用户置顶赛前", body="# 用户置顶\n这是一段用于验证用户优先级高于内置的正文内容。"),
        encoding="utf-8",
    )
    got_prematch = report_prompts_service.get_template("prematch")
    check(
        "user overrides builtin in get_template when file exists",
        got_prematch is not None and got_prematch["source"] == "user" and got_prematch["title"] == "用户置顶赛前",
    )
    listed_prematch = next(t for t in report_prompts_service.list_templates()["templates"] if t["key"] == "prematch")
    check("user overrides builtin in list_templates when file exists", listed_prematch["source"] == "user")
    user_prematch.unlink()

    # 1f. 停用插件后，插件专属模板摘除
    plugin_installer.set_enabled("rp-plugin-two", False)
    disabled_keys = {t["key"] for t in client.get("/api/report/templates").json()["data"]["templates"]}
    check("disabled plugin templates removed from list", "dir-postmatch" not in disabled_keys)


def test_sync_whitelist_report_prompts() -> None:
    """测试 2：sync_service._asset_rel_ok 放行 report-prompts/*.md 并拒绝穿越路径。"""
    print("\n=== 2. 云同步 v2 用户资产白名单 ===")

    check("allow skills relative path", sync_service._asset_rel_ok("skills/my-skill/SKILL.md"))
    check("allow agents relative path", sync_service._asset_rel_ok("agents/my-agent.md"))
    check("allow report-prompts relative path", sync_service._asset_rel_ok("report-prompts/my-prematch.md"))
    check("reject report-prompts traversal", not sync_service._asset_rel_ok("report-prompts/../secret.md"))
    check("reject prefix traversal", not sync_service._asset_rel_ok("../report-prompts/a.md"))
    check("reject backslash path", not sync_service._asset_rel_ok("report-prompts\\a.md"))
    check("reject root-only report-prompts", not sync_service._asset_rel_ok("report-prompts"))
    check("reject unknown dir rules/a.md", not sync_service._asset_rel_ok("rules/a.md"))

    normed = sync_service._norm_user_assets([
        {"path": "report-prompts/sample.md", "text": _template_md("sample", "样本")},
    ])
    check("_norm_user_assets keeps report-prompts/*.md", len(normed) == 1 and normed[0]["path"] == "report-prompts/sample.md")

    try:
        sync_service._norm_user_assets([{"path": "report-prompts/../../escape.md", "text": "x"}])
        check("_norm_user_assets rejects traversal", False, "未抛 SyncError")
    except SyncError as e:
        check("_norm_user_assets rejects traversal", "report-prompts/" in str(e), str(e))


def test_workshop_pack_download_submit() -> None:
    """测试 3：POST /pack-plugin、GET /pack-plugin/download、POST /submit-plugin 全流程与报错。"""
    print("\n=== 3. 工坊打包、下载与投稿商店 ===")

    # 准备 5 类用户自建资产
    res_skill = client.post("/api/workshop/skills", json={
        "key": "pack-demo-skill",
        "name": "打包测试技能",
        "description": "用于测试工坊插件打包能力",
        "when_to_use": "用户要求演示打包流程时使用",
        "body": "# 打包测试技能\n严格遵循研究准则，缺失数据写「暂无」。",
    })
    check("create user skill for pack", res_skill.status_code == 201, res_skill.text)

    res_agent = client.post("/api/workshop/agents", json={
        "key": "pack-demo-agent",
        "name": "打包测试角色",
        "body": "负责复核赛事事实一致性，禁止推测未提供字段。",
    })
    check("create user agent for pack", res_agent.status_code == 201, res_agent.text)

    rules_dir = Path(cfg.USER_ASSETS_DIR) / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / "pack-demo-rule.md").write_text("# 本地合规规则\n所有输出注明数据来源与统计区间。\n", encoding="utf-8")

    res_prompt = client.post("/api/workshop/prompts", json={
        "name": "打包测试指令",
        "content": "请总结本场主客队近五轮控球与射正对比，缺失写暂无。",
    })
    check("create user prompt for pack", res_prompt.status_code == 201, res_prompt.text)
    prompt_id = res_prompt.json()["data"]["id"]

    res_rp = client.put("/api/report/templates/pack-demo-template", json={
        "title": "打包测试报告模板",
        "description": "工坊打包报告模板测试",
        "needs_pack": True,
        "pack_kind": "prematch",
        "body": "# 打包报告模板\n只使用数据包字段做赛前分析，任何缺失项必须写「暂无」。",
    })
    check("create user report_prompt for pack", res_rp.status_code == 200, res_rp.text)

    # 3a. 打包全部 5 类资产（agents 刻意传 user-agents/<key> 前缀验证兼容）
    pack_req = {
        "id": "my-workshop-bundle",
        "name": "我的研究资产包",
        "version": "1.2.0",
        "description": "整合自建技能、角色、规则、快捷指令与报告模板",
        "author_name": "研究员甲",
        "license_spdx": "MIT",
        "skills": ["pack-demo-skill"],
        "agents": ["user-agents/pack-demo-agent"],
        "rules": ["pack-demo-rule"],
        "prompts": [prompt_id],
        "report_prompts": ["pack-demo-template"],
    }
    pack_res = client.post("/api/workshop/pack-plugin", json=pack_req)
    check("POST /api/workshop/pack-plugin HTTP 200", pack_res.status_code == 200, pack_res.text)
    pdata = pack_res.json()["data"]
    check(
        "pack response fields complete",
        pdata.get("filename") == "my-workshop-bundle-1.2.0.zip"
        and pdata.get("download_url") == "/api/workshop/pack-plugin/download/my-workshop-bundle-1.2.0.zip"
        and pdata.get("size_bytes", 0) > 0
        and pdata.get("audit", {}).get("passed") is True,
        str(pdata),
    )
    check("pack response leaks no local path", str(cfg.DATA_DIR) not in json.dumps(pdata, ensure_ascii=False))

    exports_zip = Path(cfg.DATA_DIR) / "exports" / "workshop" / "my-workshop-bundle-1.2.0.zip"
    check("packed zip written under isolated DATA_DIR/exports/workshop", exports_zip.is_file())

    with zipfile.ZipFile(exports_zip, "r") as zf:
        names = set(zf.namelist())
        check(
            "zip contains all 5 component files without .qxc-user",
            {
                "qxc-plugin.json",
                "skills/pack-demo-skill/SKILL.md",
                "agents/pack-demo-agent.md",
                "rules/pack-demo-rule.md",
                f"prompts/prompt-{prompt_id}.json",
                "report-prompts/pack-demo-template.md",
            }.issubset(names)
            and not any(".qxc-user" in n or ".gitignore" in n for n in names),
            str(names),
        )

    # 3b. 下载打包 zip（原始二进制流，无 JSON 外壳）
    dl_res = client.get(pdata["download_url"])
    check(
        "GET /pack-plugin/download returns raw zip stream",
        dl_res.status_code == 200
        and dl_res.headers.get("content-type", "").startswith("application/zip")
        and dl_res.content == exports_zip.read_bytes(),
        f"status={dl_res.status_code}, ct={dl_res.headers.get('content-type')}",
    )
    check(
        "GET /pack-plugin/download invalid filename rejected",
        client.get("/api/workshop/pack-plugin/download/not-valid-file.txt").status_code == 400,
    )
    check(
        "GET /pack-plugin/download missing zip -> 404",
        client.get("/api/workshop/pack-plugin/download/missing-pack-0.1.0.zip").status_code == 404,
    )

    # 3c. 错误情况：空资产列表、内置资产、违禁词、疑似密钥
    empty_res = client.post("/api/workshop/pack-plugin", json={
        "id": "empty-bundle", "name": "空包", "version": "0.1.0", "description": "无资产",
    })
    check(
        "pack empty selection rejected 400",
        empty_res.status_code == 400 and empty_res.json()["error"]["type"] == "WORKSHOP_FIELD_INVALID",
        empty_res.text,
    )

    builtin_res = client.post("/api/workshop/pack-plugin", json={
        "id": "builtin-leak", "name": "内置泄漏", "version": "0.1.0", "description": "尝试打包内置",
        "report_prompts": ["prematch"],
    })
    check(
        "pack builtin asset rejected 409",
        builtin_res.status_code == 409 and builtin_res.json()["error"]["type"] == "WORKSHOP_BUILTIN_READONLY",
        builtin_res.text,
    )

    client.put("/api/report/templates/banned-template", json={
        "title": "违规模板", "description": "含禁用词", "needs_pack": True, "pack_kind": "prematch",
        "body": "# 违规测试\n这是一段用于验证打包审核拦截稳胆禁用词的测试正文内容。",
    })
    banned_res = client.post("/api/workshop/pack-plugin", json={
        "id": "banned-bundle", "name": "违规包", "version": "0.1.0", "description": "测试禁词",
        "report_prompts": ["banned-template"],
    })
    check(
        "pack banned wording rejected 422",
        banned_res.status_code == 422 and banned_res.json()["error"]["type"] == "WORKSHOP_PACKAGE_REJECTED",
        banned_res.text,
    )

    fake_secret = "sk-" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
    client.put("/api/report/templates/secret-template", json={
        "title": "密钥模板", "description": "含测试密钥", "needs_pack": True, "pack_kind": "prematch",
        "body": f"# 密钥测试\n这是一段意外粘贴了测试密钥 {fake_secret} 的正文内容。",
    })
    secret_res = client.post("/api/workshop/pack-plugin", json={
        "id": "secret-bundle", "name": "密钥包", "version": "0.1.0", "description": "测试密钥拦截",
        "report_prompts": ["secret-template"],
    })
    check(
        "pack secret pattern rejected 422",
        secret_res.status_code == 422 and secret_res.json()["error"]["type"] == "WORKSHOP_PACKAGE_REJECTED",
        secret_res.text,
    )

    # 3d. POST /api/workshop/submit-plugin（mock store_service.submit 验证参数与返回值）
    captured: dict = {}

    async def _fake_submit(dir_path: str, category: str = "other", summary: str = "") -> dict:
        p = Path(dir_path)
        captured["exists_during_call"] = (p / "qxc-plugin.json").is_file()
        captured["manifest"] = json.loads((p / "qxc-plugin.json").read_text(encoding="utf-8"))
        captured["category"] = category
        captured["summary"] = summary
        return {"plugin": {"id": "my-workshop-bundle", "status": "pending"}, "version": {"version": "1.2.0"}}

    with patch.object(store_service, "submit", side_effect=_fake_submit):
        sub_res = client.post("/api/workshop/submit-plugin", json={
            **pack_req,
            "category": "prompts",
            "summary": "商店摘要说明",
        })
    check("POST /api/workshop/submit-plugin HTTP 200", sub_res.status_code == 200, sub_res.text)
    check(
        "submit-plugin forwards category, summary and valid staging dir",
        captured.get("exists_during_call") is True
        and captured.get("category") == "prompts"
        and captured.get("summary") == "商店摘要说明"
        and sub_res.json()["data"].get("manifest", {}).get("id") == "my-workshop-bundle",
        str(captured),
    )

    with patch.object(store_service, "submit", new=AsyncMock(side_effect=StoreError("请先登录球小策账号", kind="login"))):
        login_res = client.post("/api/workshop/submit-plugin", json=pack_req)
    check(
        "submit-plugin maps StoreError login -> 401 STORE_LOGIN_REQUIRED",
        login_res.status_code == 401 and login_res.json()["error"]["type"] == "STORE_LOGIN_REQUIRED",
        login_res.text,
    )


def test_cloud_review_and_cli_for_asset_pack() -> None:
    """测试 4：scripts/qxc_plugin.py 与 cloud/app/review_pipeline.py 对含 report_prompts 插件的校验与打包。"""
    print("\n=== 4. qxc_plugin.py 与 cloud review_pipeline 对 report_prompts 的校验 ===")
    with tempfile.TemporaryDirectory(prefix="qxc_rp_cli_") as tmp:
        tmp_dir = Path(tmp)
        out_dir = tmp_dir / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_zip = out_dir / "asset-pack-sample-0.1.0.zip"

        # 4a. 使用 scripts/qxc_plugin.py 校验并打包 plugin-templates/asset-pack
        val_proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "qxc_plugin.py"), "validate", str(ROOT / "plugin-templates" / "asset-pack")],
            capture_output=True, text=True, check=False,
        )
        check("qxc_plugin validate asset-pack exits 0", val_proc.returncode == 0, val_proc.stdout + val_proc.stderr)

        pack_proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "qxc_plugin.py"), "pack", str(ROOT / "plugin-templates" / "asset-pack"), "--out", str(out_dir)],
            capture_output=True, text=True, check=False,
        )
        check("qxc_plugin pack asset-pack exits 0 and writes zip", pack_proc.returncode == 0 and out_zip.is_file(), pack_proc.stdout + pack_proc.stderr)

        # 4b. 使用子进程运行 cloud/app/review_pipeline.review_package（公开仓不含 cloud/，缺失时显式跳过）
        if not (ROOT / "cloud" / "app" / "review_pipeline.py").is_file():
            print("  [SKIP] cloud/ 目录不在公开仓中，跳过 cloud review_pipeline 子进程校验")
            return

        script = """
import json, sys, zipfile, io
from pathlib import Path
from app.review_pipeline import review_package

zip_bytes = Path(sys.argv[1]).read_bytes()
outcome = review_package(zip_bytes)

def mkzip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for k, v in files.items():
            zf.writestr(k, v)
    return buf.getvalue()

dir_ok = review_package(mkzip({
    "qxc-plugin.json": json.dumps({
        "manifest_version": 2, "id": "rp-dir-cloud", "name": "目录云审测试", "version": "0.1.0",
        "author": {"name": "tester"}, "description": "目录型报告模板云审测试",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": {"report_prompts": ["rp-dir"]},
        "permissions": {"network_hosts": [], "filesystem": None, "secrets": []}
    }, ensure_ascii=False),
    "rp-dir/good.md": "---\\nname: good\\ntitle: 好模板\\n---\\n# 内容\\n请仅根据数据包分析，缺失写暂无。\\n",
}))

bad_ext = review_package(mkzip({
    "qxc-plugin.json": json.dumps({
        "manifest_version": 2, "id": "rp-bad-cloud", "name": "非法后缀测试", "version": "0.1.0",
        "author": {"name": "tester"}, "description": "非法后缀测试",
        "license": {"type": "free", "spdx": "MIT", "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": {"report_prompts": ["rp-dir/bad.txt"]},
        "permissions": {"network_hosts": [], "filesystem": None, "secrets": []}
    }, ensure_ascii=False),
    "rp-dir/bad.txt": "plain text not md",
}))

print(json.dumps({
    "sample": outcome.to_dict(),
    "dir_ok": dir_ok.to_dict(),
    "bad_ext": bad_ext.to_dict(),
}, ensure_ascii=False))
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "cloud")
        env["QXC_CLOUD_DATA_DIR"] = str(tmp_dir / "cloud-data")
        env["QXC_CLOUD_SIGNING_KEY_FILE"] = str(tmp_dir / "signing.pem")
        env["QXC_CLOUD_ADMIN_ACCOUNT_IDS"] = "1001"
        env["QXC_CLOUD_ADMIN_SECRET"] = secrets.token_hex(24)
        env["QXC_CLOUD_ENV_FILE"] = str(tmp_dir / "absent.env")
        env["QXC_CLOUD_AUTH_ISSUER"] = "https://issuer.invalid"
        env["QXC_CLOUD_PUBLIC_BASE"] = "https://studio.invalid"
        env["QXC_DATA_DIR"] = str(tmp_dir / "client-data")
        cloud_proc = subprocess.run(
            [sys.executable, "-c", script, str(out_zip)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, check=False,
        )
        check("cloud review_pipeline subprocess exits 0", cloud_proc.returncode == 0, cloud_proc.stderr)
        if cloud_proc.returncode == 0:
            res = json.loads(cloud_proc.stdout)
            check("cloud review passes asset-pack as L1", res["sample"]["passed"] is True and res["sample"]["level"] == 1, str(res["sample"]))
            check("cloud review passes directory-mode report_prompts", res["dir_ok"]["passed"] is True and res["dir_ok"]["level"] == 1, str(res["dir_ok"]))
            check(
                "cloud review rejects non-.md report_prompts",
                res["bad_ext"]["passed"] is False
                and "只允许 .md" in json.dumps(res["bad_ext"], ensure_ascii=False),
                str(res["bad_ext"]),
            )


if __name__ == "__main__":
    try:
        test_l1_report_prompts_mount_and_priority()
        test_sync_whitelist_report_prompts()
        test_workshop_pack_download_submit()
        test_cloud_review_and_cli_for_asset_pack()
    finally:
        shutil.rmtree(TMP_DIR, ignore_errors=True)
    print(f"\n总计：{passed} 通过，{failed} 失败")
    sys.exit(0 if failed == 0 else 1)
