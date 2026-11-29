#!/usr/bin/env python3
"""
球小策 Studio 插件开发套件回归（tests-plugin-sdk/test_plugin_sdk.py）

所属：tests-plugin-sdk/（独立于 server/tests，避免与后端测试互相干扰）
职责：用真实命令行验证 plugin-sdk / plugin-templates / scripts/qxc_plugin.py 这条链路：
1. 四个模板 validate 全部通过（含 datasource 的 qxc.datasource.v1 契约自测）；
2. pack 产物结构正确（清单在 zip 根、排除 __pycache__/.venv/node_modules、sha256 与文件一致）；
3. sign 写入 qxc-plugin.sig 后可用公钥验签，篡改包体后验签失败；
4. ui-panel 的前端构建产物 frontend/dist/index.js 存在且是引用外部 vue 的 ES Module；
5. new 生成的新插件 id/name/Skill 目录名都正确，且能通过 validate；
6. 四类坏包必须 validate 失败，且输出里带「修正：」这类可执行处置。

运行方式（必须用后端虚拟环境里的解释器，它才有 cryptography/fastmcp）：

    server/.venv/bin/python tests-plugin-sdk/test_plugin_sdk.py

不依赖 pytest；每个用例独立在临时目录里跑，不污染仓库。
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "qxc_plugin.py"
TEMPLATES = REPO_ROOT / "plugin-templates"
TEMPLATE_NAMES = ("asset-pack", "mcp-tool", "datasource", "ui-panel")

FAILURES: list[str] = []
SKIPPED: list[str] = []


def load_cli():
    """把 scripts/qxc_plugin.py 当模块导入（复用 pack/sign/verify 的实现做断言）。"""
    spec = importlib.util.spec_from_file_location("qxc_plugin_cli", SCRIPT)
    assert spec and spec.loader, "无法加载 scripts/qxc_plugin.py"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_cli(*args: str, expect: int | None = None) -> tuple[int, str]:
    """跑一次 CLI，返回 (退出码, 合并输出)；expect 给定时顺带断言退出码。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=str(REPO_ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", timeout=600,
    )
    output = result.stdout or ""
    if expect is not None:
        assert result.returncode == expect, (
            f"命令 {' '.join(args)} 退出码 {result.returncode}，期望 {expect}\n输出：\n{output}")
    return result.returncode, output


def case(func):
    """用例装饰器：收集到 ALL_CASES，异常计入失败。"""
    ALL_CASES.append(func)
    return func


ALL_CASES: list = []


# ---------------------------------------------------------------------------
# 1. 四个模板校验
# ---------------------------------------------------------------------------
@case
def test_templates_validate() -> None:
    """四个模板必须全部校验通过。"""
    for name in TEMPLATE_NAMES:
        code, output = run_cli("validate", str(TEMPLATES / name))
        assert code == 0, f"模板 {name} 校验未通过：\n{output}"
        assert "校验通过" in output, f"模板 {name} 输出里没有通过标记：\n{output}"


@case
def test_datasource_contract_self_test() -> None:
    """datasource 模板的契约自测必须真实拉起 stdio 服务并覆盖 8 个必选工具。"""
    if not (TEMPLATES / "datasource").is_dir():
        raise AssertionError("缺少 datasource 模板")
    code, output = run_cli("validate", str(TEMPLATES / "datasource"))
    assert code == 0, f"datasource 模板校验未通过：\n{output}"
    assert "契约自测" in output, f"没有触发契约自测：\n{output}"
    assert "8 个工具" in output, f"契约自测没有列出 8 个工具：\n{output}"


# ---------------------------------------------------------------------------
# 2. pack 产物
# ---------------------------------------------------------------------------
@case
def test_pack_structure() -> None:
    """pack 产物：命名 <id>-<version>.zip、清单在根、无缓存目录、sha256 一致。"""
    with tempfile.TemporaryDirectory() as tmp:
        code, output = run_cli("pack", str(TEMPLATES / "ui-panel"), "--out", tmp)
        assert code == 0, f"pack 失败：\n{output}"
        zip_path = Path(tmp) / "ui-panel-sample-0.1.0.zip"
        assert zip_path.is_file(), f"没有产出预期文件名：{list(Path(tmp).iterdir())}"
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        assert digest in output, "输出里的 sha256 与实际文件不一致"
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            assert "qxc-plugin.json" in names, f"清单不在 zip 根目录：{names}"
            payload = json.loads(archive.read("qxc-plugin.json"))
            assert payload["id"] == "ui-panel-sample", "清单 id 与产物命名不一致"
            assert "frontend/dist/index.js" in names, "前端产物没被打进 zip"
            assert "backend/plugin.py" in names, "后端入口没被打进 zip"
            for name in names:
                assert "__pycache__" not in name, f"zip 里混入了 __pycache__：{name}"
                assert "node_modules" not in name, f"zip 里混入了 node_modules：{name}"
                assert ".venv" not in name, f"zip 里混入了 .venv：{name}"
                assert not name.endswith(".pyc"), f"zip 里混入了 .pyc：{name}"


# ---------------------------------------------------------------------------
# 3. sign / 验签 / 篡改
# ---------------------------------------------------------------------------
@case
def test_sign_and_verify() -> None:
    """签名后可用公钥验签；改动包内内容后验签必须失败。"""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError as exc:  # pragma: no cover - 用错解释器时给出明确指引
        raise AssertionError(
            "缺少 cryptography：请用 server/.venv/bin/python 运行本测试（后端依赖里已有钉版）") from exc

    cli = load_cli()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        code, output = run_cli("pack", str(TEMPLATES / "asset-pack"), "--out", tmp)
        assert code == 0, f"pack 失败：\n{output}"
        zip_path = tmp_dir / "asset-pack-sample-0.1.0.zip"

        key = Ed25519PrivateKey.generate()
        private_pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        public_pem = key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        key_path = tmp_dir / "ed25519.pem"
        key_path.write_bytes(private_pem)

        code, output = run_cli("sign", str(zip_path), "--key", str(key_path))
        assert code == 0, f"sign 失败：\n{output}"
        with zipfile.ZipFile(zip_path) as archive:
            assert "qxc-plugin.sig" in archive.namelist(), "签名文件没有写进 zip"
            raw = archive.read("qxc-plugin.sig").decode("ascii").strip()
            assert raw.startswith("ed25519:"), f"签名格式应为 ed25519:<base64>，实际 {raw[:20]!r}"
            base64.b64decode(raw[len("ed25519:"):], validate=True)

        ok, message = cli.verify_zip_signature(zip_path, public_pem)
        assert ok, f"验签未通过：{message}"
        payload = cli.signature_payload(zip_path).decode("utf-8")
        assert payload.count("\n") >= 5, "待签名内容过短，疑似没有按「路径\\0sha256\\n」拼接"
        assert "\0" in payload and payload.split("\0")[1].split("\n")[0].strip(), "签名内容缺 sha256"
        assert "qxc-plugin.sig" not in payload, "签名内容不能把自己算进去"

        # 篡改：改一个文件的内容后重新写回（保留旧签名）
        tampered = tmp_dir / "tampered.zip"
        with zipfile.ZipFile(zip_path) as source, zipfile.ZipFile(tampered, "w") as target:
            for info in source.infolist():
                data = source.read(info.filename)
                if info.filename == "qxc-plugin.json":
                    manifest = json.loads(data)
                    manifest["description"] = manifest["description"] + "（已被改动）"
                    data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
                target.writestr(info, data)
        bad_ok, bad_message = cli.verify_zip_signature(tampered, public_pem)
        assert not bad_ok, "篡改后验签竟然通过，签名规则有问题"
        assert "不匹配" in bad_message or "改动" in bad_message, f"篡改提示不明确：{bad_message}"


# ---------------------------------------------------------------------------
# 4. ui-panel 预构建产物
# ---------------------------------------------------------------------------
@case
def test_ui_panel_prebuilt_dist() -> None:
    """ui-panel 的前端产物必须已提交且是 external vue 的 ES Module。"""
    dist = TEMPLATES / "ui-panel" / "frontend" / "dist" / "index.js"
    assert dist.is_file(), "缺少 frontend/dist/index.js（模板要求预构建产物随包提交）"
    text = dist.read_text(encoding="utf-8")
    assert len(text) > 500, "前端产物过小，疑似占位文件"
    assert "registerPanel" in text, "产物里没有 registerPanel 调用，面板不会注册到插槽"
    assert 'from "vue"' in text or "from 'vue'" in text, "产物没有从外部 vue 引入（external: ['vue'] 被改坏了）"
    manifest = json.loads((TEMPLATES / "ui-panel" / "qxc-plugin.json").read_text(encoding="utf-8"))
    assert manifest["components"]["frontend"]["entry"] == "frontend/dist/index.js", "清单 entry 与产物路径不一致"
    assert set(manifest["components"]["frontend"]["slots"]) <= {
        "sidebar", "session.panel", "report.actions", "settings.section", "today.card",
    }, "清单里出现了宿主不认识的插槽"


# ---------------------------------------------------------------------------
# 5. new 生成骨架
# ---------------------------------------------------------------------------
@case
def test_new_scaffold() -> None:
    """new 复制模板后替换 id/name，并让 Skill 目录名与 frontmatter name 保持一致。"""
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "plugin"
        code, output = run_cli("new", "asset-pack", "acme-pre-match", "--dir", str(target))
        assert code == 0, f"new 失败：\n{output}"
        manifest = json.loads((target / "qxc-plugin.json").read_text(encoding="utf-8"))
        assert manifest["id"] == "acme-pre-match", f"id 没被替换：{manifest['id']}"
        assert "acme-pre-match" in manifest["name"], f"name 没被替换：{manifest['name']}"
        skills = manifest["components"]["skills"]
        assert skills, "生成后清单里没有 Skill"
        for rel in skills:
            skill_dir = target / rel
            assert skill_dir.is_dir(), f"Skill 目录不存在：{rel}"
            name = skill_dir.name
            text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
            assert f"name: {name}" in text, f"{rel} 的 frontmatter name 与目录名不一致"
        code, output = run_cli("validate", str(target))
        assert code == 0, f"new 生成的插件校验未通过：\n{output}"


# ---------------------------------------------------------------------------
# 6. 坏包必须被拦（且给出 fix）
# ---------------------------------------------------------------------------
def _copy_template(name: str, dest: Path) -> Path:
    """复制模板到临时目录（跳过缓存/依赖目录）。"""
    target = dest / name
    shutil.copytree(TEMPLATES / name, target,
                    ignore=shutil.ignore_patterns("__pycache__", ".venv", "node_modules", ".git"))
    return target


def _assert_rejected(name: str, plugin_dir: Path, expect_keywords: tuple[str, ...]) -> None:
    """断言某个坏包校验失败，且输出含关键提示与「修正：」。"""
    code, output = run_cli("validate", str(plugin_dir), "--no-contract")
    assert code != 0, f"{name} 竟然校验通过（应被拦）\n输出：\n{output}"
    assert "修正：" in output, f"{name} 的失败信息里没有给出修正建议：\n{output}"
    for keyword in expect_keywords:
        assert keyword in output, f"{name} 的失败信息里缺少「{keyword}」：\n{output}"


@case
def test_reject_unpinned_requirements() -> None:
    """依赖未钉版必须被拒（fastmcp>=2 这类写法）。"""
    with tempfile.TemporaryDirectory() as tmp:
        plugin = _copy_template("mcp-tool", Path(tmp))
        (plugin / "mcp" / "requirements.txt").write_text("fastmcp>=2.13.1\n", encoding="utf-8")
        _assert_rejected("未钉版依赖", plugin, ("未钉版", "=="))


@case
def test_reject_runtime_concatenated_key() -> None:
    """运行时拼接出来的假密钥必须被识别（防绕过字面量扫描）。"""
    with tempfile.TemporaryDirectory() as tmp:
        plugin = _copy_template("mcp-tool", Path(tmp))
        server = plugin / "mcp" / "server.py"
        text = server.read_text(encoding="utf-8")
        text = text.replace(
            '# --- 清单与密钥',
            '# 故意制造的坏样例：把假密钥拆成片段，运行时再拼起来\nCLIENT_API_KEY = "sk-" + "demo1234567890abcd"\n\n'
            '# --- 清单与密钥',
            1,
        )
        server.write_text(text, encoding="utf-8")
        _assert_rejected("运行时拼接密钥", plugin, ("拼接",))


@case
def test_reject_skill_name_mismatch() -> None:
    """SKILL.md 的 name 与目录名不一致必须被拒（引擎会静默跳过）。"""
    with tempfile.TemporaryDirectory() as tmp:
        plugin = _copy_template("asset-pack", Path(tmp))
        skill_md = next((plugin / "skills").glob("*/SKILL.md"))
        text = skill_md.read_text(encoding="utf-8")
        text = text.replace(f"name: {skill_md.parent.name}", "name: wrong-skill-name", 1)
        skill_md.write_text(text, encoding="utf-8")
        _assert_rejected("Skill 名不符", plugin, ("不一致", "静默跳过"))


@case
def test_reject_banned_wording() -> None:
    """禁用措辞必须被拒（涉彩俗称）。"""
    with tempfile.TemporaryDirectory() as tmp:
        plugin = _copy_template("asset-pack", Path(tmp))
        rule = plugin / "rules" / "wording.md"
        word = "稳" + "胆"  # 测试源码里也拆开写，避免本文件自身被措辞扫描命中
        rule.write_text(rule.read_text(encoding="utf-8") + f"\n- 本插件会直接给出{word}推荐。\n", encoding="utf-8")
        _assert_rejected("违规措辞", plugin, ("禁用措辞", "修正"))


@case
def test_reject_missing_manifest() -> None:
    """缺少清单必须被拒。"""
    with tempfile.TemporaryDirectory() as tmp:
        plugin = _copy_template("asset-pack", Path(tmp))
        (plugin / "qxc-plugin.json").unlink()
        _assert_rejected("缺少清单", plugin, ("qxc-plugin.json",))


# ---------------------------------------------------------------------------
# 6. SDK 自身（schema 与 python 助手包）
# ---------------------------------------------------------------------------
@case
def test_sdk_schemas_and_package() -> None:
    """schema 与 python 助手包必须可用：数据源规范 8 必选/8 可选，助手函数产出契约结构。"""
    datasource_schema = json.loads((REPO_ROOT / "plugin-sdk" / "schemas" / "datasource.v1.json").read_text(encoding="utf-8"))
    assert datasource_schema["spec_version"] == "qxc.datasource.v1", "数据源规范版本号不对"
    assert len(datasource_schema["required_tools"]) == 8, "必选工具应为 8 个"
    assert len(datasource_schema["optional_tools"]) == 8, "可选工具应为 8 个"
    for name in datasource_schema["required_tools"]:
        assert name in datasource_schema["tools"], f"规范里缺少必选工具定义：{name}"
        assert "params" in datasource_schema["tools"][name], f"工具 {name} 缺参数定义"
        assert "success" in datasource_schema["tools"][name], f"工具 {name} 缺返回定义"
    for name in datasource_schema["optional_tools"]:
        assert name in datasource_schema["tools"], f"规范里缺少可选工具定义：{name}"
        assert "params" in datasource_schema["tools"][name], f"可选工具 {name} 缺参数定义"
    manifest_schema = REPO_ROOT / "plugin-sdk" / "schemas" / "qxc-plugin.v2.json"
    assert manifest_schema.is_file(), "缺少清单 schema plugin-sdk/schemas/qxc-plugin.v2.json"
    json.loads(manifest_schema.read_text(encoding="utf-8"))

    host_types = (REPO_ROOT / "plugin-sdk" / "frontend" / "qxc-host.d.ts").read_text(encoding="utf-8")
    for token in ("registerPanel", "registerRoute", "api", "notify", "theme",
                  "sidebar", "session.panel", "report.actions", "settings.section", "today.card"):
        assert token in host_types, f"前端类型声明缺少 {token}"

    sys.path.insert(0, str(REPO_ROOT / "plugin-sdk" / "python"))
    from qxc_plugin_sdk import mcp_fail, mcp_ok  # noqa: PLC0415 - 延迟导入，避免影响其它用例

    ok_payload = mcp_ok([{"team_id": "sample:S01"}], source="sample",
                        what="列表 data[].team_id", missing="无命中时为空数组", alternative="换关键词重试")
    assert set(ok_payload) == {"data", "source", "coverage", "ai_note"}, "成功外壳字段不对"
    assert ok_payload["coverage"] == {"status": "full", "reason": ""}, "coverage 结构不对"
    assert "给什么" in ok_payload["ai_note"] and "缺了改用" in ok_payload["ai_note"], "ai_note 不是三段式"
    bad_payload = mcp_fail("ENTITY_NOT_FOUND", "先调 search_teams 取回 ID 再重试", source="sample",
                           what="详情", missing="id 不存在", alternative="用检索")
    assert bad_payload["data"] is None, "失败外壳的 data 必须为 null"
    assert bad_payload["error"]["type"] == "ENTITY_NOT_FOUND" and bad_payload["error"]["fix"], "失败外壳缺 type/fix"


# ---------------------------------------------------------------------------
# 运行器
# ---------------------------------------------------------------------------
def main() -> int:
    """顺序执行全部用例，打印中文结果并返回退出码。"""
    print(f"→ 运行插件开发套件回归：{len(ALL_CASES)} 个用例")
    print(f"  解释器：{sys.executable}")
    passed = 0
    for func in ALL_CASES:
        name = func.__name__
        try:
            func()
        except AssertionError as exc:
            FAILURES.append(f"{name}: {exc}")
            print(f"✗ {name}")
            print(f"  {str(exc).splitlines()[0]}")
        except Exception as exc:  # noqa: BLE001 - 用例里任何异常都算失败
            FAILURES.append(f"{name}: {type(exc).__name__}: {exc}")
            print(f"✗ {name}（异常 {type(exc).__name__}）")
            print(f"  {exc}")
        else:
            passed += 1
            print(f"✓ {name}")
    print(f"\n结果：{passed} 通过、{len(FAILURES)} 失败、{len(SKIPPED)} 跳过")
    for item in FAILURES:
        print(f"  失败用例：{item.splitlines()[0]}")
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
