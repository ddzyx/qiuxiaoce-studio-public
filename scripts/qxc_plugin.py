#!/usr/bin/env python3
"""
球小策 Studio 插件开发套件命令行（qxc_plugin.py）

所属：scripts/qxc_plugin.py
职责：给插件作者（人或编码 AI）提供一条龙的本地工具链；除 submit（上传商店）外，
全部子命令只做本机读写、不联网：

    new      <模板> <id> [--dir] [--name]     复制模板生成新插件骨架（替换 id / name / Skill 目录名）
    validate <目录> [--python] [--no-contract] 清单结构、命名契约、依赖钉版、密钥扫描、措辞合规、
                                             datasource 类插件的 qxc.datasource.v1 契约自测（真实拉起 stdio 服务）
    pack     <目录> [--out]                   产出 <id>-<version>.zip 与 sha256（排除 __pycache__/.venv/node_modules）
    sign     <zip> --key <私钥.pem>           Ed25519 签名写入 zip 内 qxc-plugin.sig
    dev      <目录> [--port]                 调用本机后端 POST /api/plugins/dev-link 挂载本地目录
    submit   <zip> [--category] [--summary]   上传商店（Studio 云服务 /plugins，需先在 Studio 登录球小策账号）

设计原则：
- 只用标准库（唯一例外：sign 用 cryptography，server/.venv 里已有钉版）；
- 输出全中文，失败一律给出「修正：…」这样能直接执行的处置；
- 校验器的清单规则内置一份（与 docs 里的 manifest v2 说明同等口径）；若
  plugin-sdk/schemas/qxc-plugin.v2.json 已就位，会顺带按该 schema 再校验一遍（以后者为准）。
"""

from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import importlib.util
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = REPO_ROOT / "plugin-templates"
SCHEMAS_DIR = REPO_ROOT / "plugin-sdk" / "schemas"
MANIFEST_SCHEMA = SCHEMAS_DIR / "qxc-plugin.v2.json"
DATASOURCE_SCHEMA = SCHEMAS_DIR / "datasource.v1.json"

TEMPLATE_NAMES = ("asset-pack", "mcp-tool", "datasource", "ui-panel")

# 清单契约（与执行说明第二节口径一致；qxc-plugin.v2.json 出现后以它为准）
ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RESERVED_ID_PREFIXES = ("builtin-", "official-")
RESERVED_IDS = frozenset({"builtin-demo", "builtin-qxc-cloud", "official-local-import"})
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
SKILL_DIR_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SECRET_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,39}$")
PIN_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[^\]]+\])?==[A-Za-z0-9][A-Za-z0-9._+\-]*(;.*)?$"
)
ENTITY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*:[A-Za-z0-9._:-]+$")
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::\d{1,5})?$")

ALLOWED_SLOTS = ("sidebar", "session.panel", "report.actions", "settings.section", "today.card")
ALLOWED_COMPONENT_KEYS = (
    "skills", "agents", "prompts", "rules", "dicts", "report_prompts", "mcp", "backend", "frontend",
)
ALLOWED_LICENSE = ("free", "paid")
ALLOWED_FILESYSTEM = ("plugin_dir",)   # 官方 schema 只允许 plugin_dir，或 null（= 未声明）

# 措辞合规（与 ai-docs/开发规范--Skill-Prompt-Agent资产编写创建规范-20261005.md 第四节一致）
BANNED_WORDS = ("盘口", "赔率", "庄家", "稳胆", "必中", "包赚")
WORDING_FIX = ("改用合规口径（研判倾向 / 大小球线 / 让球线 / 市场参考值 / 机构），"
               "词表与替代写法见 ai-docs/开发规范--Skill-Prompt-Agent资产编写创建规范-20261005.md 第四节")
# 合规替换表本身必然出现禁用词：形如 ("赔率", "指数") 的映射条目不算违规
REPLACEMENT_PAIR_RE = re.compile(
    r"""\(\s*["'][^"']*(?:%s)[^"']*["']\s*,\s*["'][^"']+["']\s*\)""" % "|".join(BANNED_WORDS)
)

TEXT_SUFFIXES = {".md", ".json", ".jsonl", ".txt", ".csv", ".yaml", ".yml", ".vue", ".js", ".mjs",
                 ".cjs", ".ts", ".html", ".py", ".pyi", ".toml", ".cfg", ".ini", ".sh"}
EXCLUDE_DIRS = {"__pycache__", ".venv", "venv", ".git", "node_modules", ".pytest_cache",
                ".mypy_cache", ".ruff_cache", ".idea", ".vscode"}

SIGNATURE_ENTRY = "qxc-plugin.sig"
DEFAULT_SERVER_PORT = 8620

FORBIDDEN_PY_TOP_IMPORTS = frozenset({"qxc_credentials", "app"})
FORBIDDEN_SERVER_ENV_RE = re.compile(r"(?:^|/)server/\.env(?!\.example)(?:$|[^A-Za-z0-9_.])")
FORBIDDEN_FE_ENDPOINTS = (
    "/api/auth/web-jump",
    "/api/plugins/dev-mode",
    "/api/settings/llm",
    "/api/ops/",
    "/api/dev/",
)


def is_reserved_id(plugin_id: Any) -> bool:
    """判断插件 id 是否命中内置或官方保留前缀与保留集合。"""
    clean = str(plugin_id or "").strip().lower()
    return bool(clean) and (clean in RESERVED_IDS or clean.startswith(RESERVED_ID_PREFIXES))


# ---------------------------------------------------------------------------
# 输出与报告
# ---------------------------------------------------------------------------
class Report:
    """校验/命令结果收集器：错误决定退出码，警告只提示。"""

    def __init__(self) -> None:
        """初始化空报告。"""
        self.errors: list[tuple[str, str, str]] = []
        self.warnings: list[tuple[str, str, str]] = []

    def error(self, where: str, message: str, fix: str) -> None:
        """记录一条错误（带可直接执行的修正）。"""
        self.errors.append((where, message, fix))

    def warn(self, where: str, message: str, fix: str = "") -> None:
        """记录一条警告（不阻断，但建议处理）。"""
        self.warnings.append((where, message, fix))

    @property
    def ok(self) -> bool:
        """是否没有任何错误。"""
        return not self.errors

    def dump(self) -> None:
        """把错误与警告逐条打印（先错误后警告）。"""
        for where, message, fix in self.errors:
            print(f"✗ {where}：{message}")
            if fix:
                print(f"  修正：{fix}")
        for where, message, fix in self.warnings:
            print(f"⚠ {where}：{message}")
            if fix:
                print(f"  建议：{fix}")


def _fail(message: str, fix: str = "", code: int = 1) -> int:
    """打印一条失败信息并返回退出码。"""
    print(f"✗ {message}")
    if fix:
        print(f"  修正：{fix}")
    return code


def _iter_files(root: Path) -> Iterable[Path]:
    """遍历插件目录下的普通文件（跳过依赖/缓存目录，按路径排序保证输出稳定）。"""
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
        for name in sorted(files):
            path = Path(current) / name
            if path.suffix.lower() == ".pyc":
                continue
            yield path


def _read_text(path: Path) -> str:
    """按 UTF-8 读取文本（解码失败返回空串，由调用方判空）。"""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _frontmatter(text: str) -> dict[str, str]:
    """解析 Markdown 顶部 YAML frontmatter 的**简单键值**（不引入 yaml 依赖）。"""
    if not text.startswith("---"):
        return {}
    body = text.split("---", 2)
    if len(body) < 3:
        return {}
    result: dict[str, str] = {}
    for line in body[1].splitlines():
        if ":" not in line or line.strip().startswith("#"):
            continue
        key, _, value = line.partition(":")
        result[key.strip()] = value.strip().strip("'\"")
    return result


# ---------------------------------------------------------------------------
# 极简 JSON Schema 校验（子集，够校验清单与 datasource 返回结构）
# ---------------------------------------------------------------------------
def _resolve_ref(root: dict, ref: str) -> Optional[dict]:
    """解析文档内 JSON Pointer 引用（只支持 #/...）。"""
    if not ref.startswith("#/"):
        return None
    node: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node if isinstance(node, dict) else None


def _type_ok(value: Any, expected: str) -> bool:
    """按 JSON Schema 的 type 关键字判断类型（含 integer / null）。"""
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def schema_errors(instance: Any, schema: dict, root: Optional[dict] = None,
                  path: str = "$", depth: int = 0) -> list[str]:
    """按 JSON Schema 子集校验实例，返回中文错误列表（空列表表示通过）。

    支持：type / enum / const / pattern / minLength / maxLength / minimum / maximum /
    required / properties / additionalProperties / items / allOf / anyOf / oneOf / not / $ref(本地)。
    """
    if depth > 24 or not isinstance(schema, dict):
        return []
    root = root if root is not None else schema
    errors: list[str] = []

    if "$ref" in schema:
        target = _resolve_ref(root, str(schema["$ref"]))
        if target is None:
            return [f"{path}：schema 引用无法解析（{schema['$ref']}）"]
        merged = {k: v for k, v in schema.items() if k != "$ref"}
        errors += schema_errors(instance, target, root, path, depth + 1)
        if merged:
            errors += schema_errors(instance, merged, root, path, depth + 1)
        return errors

    if "allOf" in schema:
        for sub in schema["allOf"]:
            errors += schema_errors(instance, sub, root, path, depth + 1)
    if "anyOf" in schema:
        if not any(not schema_errors(instance, sub, root, path, depth + 1) for sub in schema["anyOf"]):
            errors.append(f"{path}：不满足 anyOf 中任何一支")
    if "oneOf" in schema:
        matched = sum(1 for sub in schema["oneOf"] if not schema_errors(instance, sub, root, path, depth + 1))
        if matched != 1:
            errors.append(f"{path}：oneOf 命中了 {matched} 支（应恰好 1 支）")
    if "not" in schema and not schema_errors(instance, schema["not"], root, path, depth + 1):
        errors.append(f"{path}：命中了禁止的 not 分支")

    expected_type = schema.get("type")
    if expected_type is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(_type_ok(instance, t) for t in types):
            errors.append(f"{path}：类型应为 {'/'.join(types)}，实际 {type(instance).__name__}")
            return errors

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}：值应为 {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}：取值应为 {schema['enum']} 之一，实际 {instance!r}")

    if isinstance(instance, str):
        if "pattern" in schema and not re.search(str(schema["pattern"]), instance):
            errors.append(f"{path}：不匹配规则 {schema['pattern']}")
        if "minLength" in schema and len(instance) < int(schema["minLength"]):
            errors.append(f"{path}：长度应 ≥ {schema['minLength']}，实际 {len(instance)}")
        if "maxLength" in schema and len(instance) > int(schema["maxLength"]):
            errors.append(f"{path}：长度应 ≤ {schema['maxLength']}，实际 {len(instance)}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}：应 ≥ {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}：应 ≤ {schema['maximum']}")

    if isinstance(instance, dict):
        for key in schema.get("required", []) or []:
            if key not in instance:
                errors.append(f"{path}：缺少必填字段 {key}")
        props = schema.get("properties") or {}
        for key, sub in props.items():
            if key in instance:
                errors += schema_errors(instance[key], sub, root, f"{path}.{key}", depth + 1)
        extra = schema.get("additionalProperties")
        if extra is False:
            for key in instance:
                if key not in props:
                    errors.append(f"{path}：出现未声明字段 {key}")
        elif isinstance(extra, dict):
            for key in instance:
                if key not in props:
                    errors += schema_errors(instance[key], extra, root, f"{path}.{key}", depth + 1)

    if isinstance(instance, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(instance):
            errors += schema_errors(item, schema["items"], root, f"{path}[{index}]", depth + 1)

    return errors


# ---------------------------------------------------------------------------
# 清单校验
# ---------------------------------------------------------------------------
def _check_rel_path(root: Path, value: Any, report: Report, where: str, label: str) -> Optional[Path]:
    """校验组件路径是安全的相对路径且存在，返回绝对路径（不安全或不存在返回 None）。"""
    if not isinstance(value, str) or not value.strip():
        report.error(where, f"{label} 路径必须是非空字符串", "按 manifest v2 写相对路径，例如 mcp/server.py")
        return None
    if "\\" in value:
        report.error(where, f"{label} 路径 {value} 禁止包含反斜杠",
                     "统一使用 / 分隔的包内相对路径，例如 mcp/server.py")
        return None
    rel = value.strip()
    trimmed = rel.rstrip("/")
    if not trimmed or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or any(
        part in ("", ".", "..") for part in trimmed.split("/")
    ):
        report.error(where, f"{label} 路径 {rel} 不是安全的规范相对路径",
                     "改成相对插件根目录的规范路径，禁止绝对路径、空段、. 与 ..")
        return None
    target = root / rel
    if not target.exists():
        report.error(where, f"{label} 路径不存在：{rel}", f"在插件目录里补上 {rel}，或从清单里删掉这一项")
        return None
    try:
        resolved = target.resolve(strict=True)
    except OSError:
        report.error(where, f"{label} 路径无法解析：{rel}", f"确认 {rel} 不是悬空符号链接")
        return None
    if not resolved.is_relative_to(root.resolve()):
        report.error(where, f"{label} 路径越出插件根目录（疑似越界符号链接）：{rel}",
                     "删除指向插件目录外部的符号链接，所有组件文件必须位于插件根目录内")
        return None
    return target


def _check_skills(root: Path, skills: list, report: Report) -> None:
    """校验 Skill 目录命名契约（dsh 硬校验，写错会静默跳过）。"""
    for item in skills:
        path = _check_rel_path(root, item, report, "components.skills", "Skill 目录")
        if path is None:
            continue
        if not path.is_dir():
            report.error("components.skills", f"Skill 项 {item} 必须是目录（<目录>/SKILL.md）",
                         "改成目录形式，例如 skills/my-skill，并在该目录放 SKILL.md")
            continue
        name = path.name
        if not SKILL_DIR_RE.match(name):
            report.error(f"skills/{name}", f"Skill 目录名 {name} 不符合命名契约 ^[a-z0-9]+(?:-[a-z0-9]+)*$",
                         "把目录名改成小写 kebab（例：my-skill），中文名只能写在 SKILL.md 正文 H1")
        skill_md = path / "SKILL.md"
        if not skill_md.is_file():
            report.error(f"skills/{name}", "目录里没有 SKILL.md",
                         "新建 SKILL.md（frontmatter 至少含 name 与 description），否则引擎不会发现该 Skill")
            continue
        meta = _frontmatter(_read_text(skill_md))
        fm_name = (meta.get("name") or "").strip()
        if not fm_name:
            report.error(f"skills/{name}/SKILL.md", "frontmatter 缺少 name",
                         f"在 frontmatter 补 name: {name}（必须与目录名完全一致）")
        elif fm_name != name:
            report.error(f"skills/{name}/SKILL.md", f"frontmatter name={fm_name} 与目录名 {name} 不一致",
                         f"把 name 改成 {name}（或把目录改名成 {fm_name}）；不一致时引擎会静默跳过该 Skill")
        if not (meta.get("description") or "").strip():
            report.error(f"skills/{name}/SKILL.md", "frontmatter 缺少 description",
                         "补 description（写清这是什么 + 什么时候用，引擎靠它做触发匹配）")


def _check_requirements(root: Path, rel: Any, report: Report, where: str) -> None:
    """校验依赖文件：每一行都必须 == 钉版。"""
    path = _check_rel_path(root, rel, report, where, "依赖文件")
    if path is None or not path.is_file():
        return
    for lineno, raw in enumerate(_read_text(path).splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.endswith("\\"):
            report.error(f"{where}:{lineno}", "依赖行不支持续行",
                         "把每个依赖写成单行（安装器逐行解析，续行会导致版本判断失效）")
            continue
        if line.startswith("-"):
            report.error(f"{where}:{lineno}", f"不允许出现 pip 选项行：{line}",
                         "删掉 --index-url / -e / -r 这类选项；插件依赖只能写「包名==版本」")
            continue
        if "@" in line.split(";")[0]:
            report.error(f"{where}:{lineno}", f"不允许直接引用地址：{line}",
                         "改成 PyPI 上的「包名==版本」，不要用 URL 或本地路径依赖")
            continue
        if not PIN_RE.match(line):
            hint = "所有依赖必须用 == 钉死版本（安装器强制），如 fastmcp==2.13.1"
            if "==" in line:
                hint = "版本号写完整，例如 包名==1.2.3"
            report.error(f"{where}:{lineno}", f"依赖未钉版：{line}", hint)


def _check_prompts(root: Path, prompts: list, report: Report) -> None:
    """校验快捷 Prompt 文件结构：{"prompts": [{"name", "content"}]}（也接受顶层数组）。"""
    for item in prompts:
        path = _check_rel_path(root, item, report, "components.prompts", "Prompt 文件")
        if path is None or not path.is_file():
            continue
        try:
            payload = json.loads(_read_text(path))
        except ValueError:
            report.error(f"components.prompts:{item}", "不是合法 JSON",
                         '按 {"prompts": [{"name": "...", "content": "..."}]} 重写该文件')
            continue
        # 官方口径：一个文件一条快捷指令（{"name", "content"}）；也兼容 {"prompts": [...]} 与顶层数组
        if isinstance(payload, dict) and ("name" in payload or "content" in payload):
            entries: Any = [payload]
        elif isinstance(payload, dict):
            entries = payload.get("prompts")
        else:
            entries = payload
        if not isinstance(entries, list) or not entries:
            report.error(f"components.prompts:{item}", "没有解析到 Prompt 内容",
                         '用 {"name": "标题", "content": "提示词正文"}（一个文件一条），或 {"prompts": [...]}')
            continue
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                report.error(f"components.prompts:{item}[{index}]", "条目必须是对象",
                             '写成 {"name": "...", "content": "..."}')
                continue
            for key in ("name", "content"):
                if not str(entry.get(key) or "").strip():
                    report.error(f"components.prompts:{item}[{index}]", f"缺少 {key}",
                                 f'补齐 {key} 字段（{key} 不能为空）')


def _check_backend(root: Path, backend: dict, report: Report) -> None:
    """校验 L3 后端：入口文件存在且定义了 register 函数。"""
    entry = _check_rel_path(root, backend.get("entry"), report, "components.backend", "后端入口")
    register = str(backend.get("register") or "").strip()
    if not register:
        report.error("components.backend", "缺少 register 字段",
                     "写 register: register（Studio 会调用该模块里的这个函数挂载路由）")
        return
    if entry is None or not entry.is_file():
        return
    if entry.suffix != ".py":
        report.error("components.backend", f"后端入口 {entry.name} 必须是 Python 文件",
                     "L3 后端目前只支持 Python：entry 指向 .py 文件")
        return
    try:
        import ast

        tree = ast.parse(_read_text(entry))
    except SyntaxError as exc:
        report.error("components.backend", f"后端入口语法错误：{exc}", "修好语法后再打包；导入失败会导致插件被停用")
        return
    defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if register not in defined:
        report.error("components.backend", f"{entry.name} 里没有顶层函数 {register}()",
                     f"在模块顶层定义 def {register}(ctx) -> APIRouter: …（不能被装饰器藏起来，也不要写在类里）")


def _check_frontend(root: Path, frontend: dict, report: Report) -> None:
    """校验 L3 前端：入口必须位于独立子目录、产物存在且插槽名在宿主清单内。"""
    raw_entry = frontend.get("entry")
    if isinstance(raw_entry, str) and raw_entry.strip():
        norm_entry = raw_entry.strip().replace("\\", "/")
        clean_parts = [p for p in norm_entry.split("/") if p not in ("", ".")]
        if len(clean_parts) < 2:
            report.error(
                "components.frontend",
                f"components.frontend.entry 必须位于独立子目录（如 frontend/dist/index.js），不得直接放在插件根目录：{raw_entry}",
                "把构建产物放在 frontend/dist/ 等独立子目录下，防止静态服务根目录退化为插件根",
            )
    entry = _check_rel_path(root, raw_entry, report, "components.frontend", "前端入口")
    if entry is not None and entry.is_file():
        if not entry.read_text(encoding="utf-8", errors="replace").strip():
            report.error("components.frontend", "前端入口是空文件",
                         "重新构建前端（npm run build）后把产物 dist/index.js 一起打包")
        elif "registerPanel" not in entry.read_text(encoding="utf-8", errors="replace"):
            report.warn("components.frontend", "前端产物里没有出现 registerPanel 调用",
                        "确认入口模块加载时调用了 window.QXC.registerPanel(slot, component)，否则面板不会出现")
    slots = frontend.get("slots")
    if not isinstance(slots, list) or not slots:
        report.error("components.frontend", "slots 必须是非空数组",
                     f"从 {list(ALLOWED_SLOTS)} 里挑实际用到的插槽")
        return
    for slot in slots:
        if slot not in ALLOWED_SLOTS:
            report.error("components.frontend", f"未知插槽 {slot}",
                         f"可用插槽：{list(ALLOWED_SLOTS)}（拼错会被宿主忽略，面板静默不出现）")


def _check_manifest(root: Path, report: Report) -> tuple[Optional[dict], int]:
    """校验 qxc-plugin.json（manifest v2），返回 (清单, 推导等级)。"""
    manifest_path = root / "qxc-plugin.json"
    if not manifest_path.is_file():
        report.error("plugin", "插件根目录缺少 qxc-plugin.json",
                     "在插件根目录新建 qxc-plugin.json（manifest v2），或用 qxc_plugin.py new 生成骨架")
        return None, 0
    try:
        manifest = json.loads(_read_text(manifest_path))
    except ValueError as exc:
        report.error("qxc-plugin.json", f"不是合法 JSON：{exc}", "修好 JSON 语法（常见原因：多余逗号、缺引号、注释）")
        return None, 0
    if not isinstance(manifest, dict):
        report.error("qxc-plugin.json", "顶层必须是对象", "把清单写成 {...} 的 JSON 对象")
        return None, 0

    if manifest.get("manifest_version") != 2:
        report.error("qxc-plugin.json", f"manifest_version 应为 2，实际 {manifest.get('manifest_version')!r}",
                     "改成 2；v1 包（能力商店旧格式）已废弃，不做兼容")

    plugin_id = manifest.get("id")
    if not isinstance(plugin_id, str) or not ID_RE.match(plugin_id):
        report.error("qxc-plugin.json", f"id={plugin_id!r} 不合法",
                     "id 用小写 kebab：^[a-z0-9]+(?:-[a-z0-9]+)*$，长度 2~64，例：acme-xg-tools")
    elif not 2 <= len(plugin_id) <= 64:
        report.error("qxc-plugin.json", f"id 长度 {len(plugin_id)} 超出 2~64",
                     "把 id 缩短到 2~64 个字符")
    elif is_reserved_id(plugin_id):
        report.error("qxc-plugin.json", f"id={plugin_id!r} 使用了内置/官方保留标识",
                     "builtin-* 与 official-* 保留给随发行版预装插件，请改为你的团队或功能前缀（如 acme-xg-tools）")

    if not str(manifest.get("name") or "").strip():
        report.error("qxc-plugin.json", "缺少 name", "补 name（插件显示名，中文可以）")
    version = manifest.get("version")
    if not isinstance(version, str) or not VERSION_RE.match(version):
        report.error("qxc-plugin.json", f"version={version!r} 不是 X.Y.Z", "版本写成三段数字，如 1.0.0")
    if not str(manifest.get("description") or "").strip():
        report.error("qxc-plugin.json", "缺少 description", "补一句话说明（插件页会展示，用户据此决定装不装）")

    author = manifest.get("author")
    if not isinstance(author, dict) or not str(author.get("name") or "").strip():
        report.error("qxc-plugin.json", "author.name 必填", '写 "author": {"name": "你的名字或团队"}')

    license_obj = manifest.get("license")
    if not isinstance(license_obj, dict):
        report.error("qxc-plugin.json", "缺少 license 对象", '写 "license": {"type": "free", "spdx": "MIT", "price": null}')
    else:
        if license_obj.get("type") not in ALLOWED_LICENSE:
            report.error("qxc-plugin.json", f"license.type 应为 {ALLOWED_LICENSE} 之一",
                         '免费插件写 "type": "free"；paid 首期只能被识别、不能安装')
        if not str(license_obj.get("spdx") or "").strip():
            report.error("qxc-plugin.json", "license.spdx 必填", '写 SPDX 标识，如 "MIT" 或 "Apache-2.0"')
        if license_obj.get("type") == "paid":
            report.warn("qxc-plugin.json", "付费插件首期只能被识别、不能安装",
                        "先把 type 改成 free 自测，付费购买能力在后续版本提供")

    studio = manifest.get("studio")
    if not isinstance(studio, dict):
        report.error("qxc-plugin.json", "缺少 studio 对象", '写 "studio": {"min": "0.2.0", "max": null}')
    else:
        if not isinstance(studio.get("min"), str) or not VERSION_RE.match(str(studio.get("min"))):
            report.error("qxc-plugin.json", "studio.min 必须是 X.Y.Z", '写 "min": "0.2.0"（你测试过的最低 Studio 版本）')
        if studio.get("max") is not None and (not isinstance(studio.get("max"), str)
                                             or not VERSION_RE.match(str(studio.get("max")))):
            report.error("qxc-plugin.json", "studio.max 必须是 X.Y.Z 或 null", '不设上限写 "max": null')

    components = manifest.get("components")
    level = 0
    if not isinstance(components, dict) or not components:
        report.error("qxc-plugin.json", "components 必须是非空对象",
                     "至少登记一个组件（skills / mcp / backend / frontend …）")
    else:
        for key in components:
            if key not in ALLOWED_COMPONENT_KEYS:
                report.error("qxc-plugin.json", f"components 里出现未知组件 {key}",
                             f"可用组件：{list(ALLOWED_COMPONENT_KEYS)}")
        for key in ("skills", "agents", "prompts", "rules", "dicts", "report_prompts"):
            value = components.get(key)
            if value in (None, []):
                continue
            if not isinstance(value, list):
                report.error(f"components.{key}", "必须是数组", f'写成 "{key}": ["相对路径", ...]')
                continue
            if key == "skills":
                _check_skills(root, value, report)
            elif key == "report_prompts":
                for item in value:
                    path = _check_rel_path(root, item, report, f"components.{key}", key)
                    if path is None:
                        continue
                    if path.is_file():
                        if path.suffix.lower() not in (".md", ".markdown"):
                            report.error(
                                f"components.{key}",
                                f"{item} 不是 .md 文件",
                                "报告模板仅允许 .md 文件或包含 .md 文件的目录",
                            )
                    elif path.is_dir():
                        files = [f for f in sorted(path.iterdir()) if f.is_file() and not f.name.startswith(".")]
                        md_files = [f for f in files if f.suffix.lower() in (".md", ".markdown")]
                        bad_files = [f for f in files if f.suffix.lower() not in (".md", ".markdown")]
                        if not md_files:
                            report.error(
                                f"components.{key}",
                                f"目录 {item} 下没有 .md 文件",
                                "报告模板目录内至少需要一份 .md 模板文件",
                            )
                        if bad_files:
                            report.error(
                                f"components.{key}",
                                f"目录 {item} 含非 .md 文件：{bad_files[0].name}",
                                "报告模板目录仅允许存放 .md 文件",
                            )
                    else:
                        report.error(
                            f"components.{key}",
                            f"{item} 不是文件或目录",
                            "指向具体的 .md 文件或包含 .md 文件的目录",
                        )
            else:
                for item in value:
                    path = _check_rel_path(root, item, report, f"components.{key}", key)
                    if path is not None and not path.is_file():
                        report.error(f"components.{key}", f"{item} 不是文件",
                                     "角色/规则/字典是 .md 文件，Prompt 是 .json 文件，指向具体文件而不是目录")
        for key in ("agents", "rules", "dicts"):
            for item in components.get(key) or []:
                if isinstance(item, str) and item.strip().endswith((".md", ".markdown")) is False:
                    report.warn(f"components.{key}", f"{item} 不是 .md 文件",
                                "这类资产按 Markdown 挂载，非 .md 可能不被识别")
        if components.get("prompts"):
            _check_prompts(root, components["prompts"], report)

        mcp = components.get("mcp")
        if mcp not in (None, {}):
            if not isinstance(mcp, dict):
                report.error("components.mcp", "必须是对象", '写成 {"kind": "tool", "runtime": "python", ...}')
            else:
                kind = mcp.get("kind")
                if kind not in ("tool", "datasource"):
                    report.error("components.mcp", f"kind={kind!r} 不合法", 'kind 只能是 "tool" 或 "datasource"')
                if mcp.get("runtime") not in (None, "python"):
                    report.error("components.mcp", "runtime 目前只支持 python", '写 "runtime": "python"')
                _check_rel_path(root, mcp.get("entry"), report, "components.mcp", "MCP 入口")
                if mcp.get("requirements"):
                    _check_requirements(root, mcp.get("requirements"), report, "components.mcp.requirements")
                if kind == "datasource":
                    spec = mcp.get("datasource_spec")
                    if spec != "qxc.datasource.v1":
                        report.error("components.mcp", f"datasource 插件必须声明 datasource_spec=qxc.datasource.v1（实际 {spec!r}）",
                                     '写 "datasource_spec": "qxc.datasource.v1"（规范见 plugin-sdk/schemas/datasource.v1.json）')
                    level = max(level, 2)
                elif kind == "tool":
                    if mcp.get("datasource_spec") not in (None, ""):
                        report.warn("components.mcp", "kind=tool 却写了 datasource_spec",
                                    "工具插件不需要 datasource_spec，删掉或置 null")
                    level = max(level, 2)

        backend = components.get("backend")
        if backend not in (None, {}):
            if not isinstance(backend, dict):
                report.error("components.backend", "必须是对象", '写成 {"entry": "backend/plugin.py", "register": "register"}')
            else:
                _check_backend(root, backend, report)
                level = max(level, 3)

        frontend = components.get("frontend")
        if frontend not in (None, {}):
            if not isinstance(frontend, dict):
                report.error("components.frontend", "必须是对象", '写成 {"entry": "frontend/dist/index.js", "slots": ["sidebar"]}')
            else:
                _check_frontend(root, frontend, report)
                level = max(level, 3)

        if components.get("skills") or components.get("agents") or components.get("prompts") \
                or components.get("rules") or components.get("dicts") or components.get("report_prompts"):
            level = max(level, 1)

    if manifest.get("level") not in (None,):
        report.warn("qxc-plugin.json", "清单里不需要写 level", "level 由组件推导，删掉该字段即可")

    settings_schema = manifest.get("settings_schema")
    if settings_schema:
        path = _check_rel_path(root, settings_schema, report, "settings_schema", "设置 schema")
        if path is not None:
            try:
                payload = json.loads(_read_text(path))
            except ValueError:
                payload = None
            if not isinstance(payload, dict) or payload.get("type") != "object":
                report.error("settings_schema", "设置 schema 必须是 type=object 的 JSON Schema",
                             '写成 {"type": "object", "properties": {...}}；只放非机密设置项')

    permissions = manifest.get("permissions")
    if not isinstance(permissions, dict):
        report.warn("qxc-plugin.json", "缺少 permissions", "补 permissions（network_hosts / filesystem / secrets / notes），"
                                                          "安装时会展示给用户")
    else:
        hosts = permissions.get("network_hosts") or []
        if not isinstance(hosts, list):
            report.error("permissions.network_hosts", "必须是数组", '写成 ["api.example.com"]')
        else:
            for host in hosts:
                if not isinstance(host, str) or not HOSTNAME_RE.match(host) or "/" in host:
                    report.error("permissions.network_hosts", f"{host!r} 不是纯主机名",
                                 '只写域名（可带端口），如 "api.example.com"；不要写 https:// 或路径')
        filesystem = permissions.get("filesystem")
        if filesystem not in (None, *ALLOWED_FILESYSTEM):
            report.error("permissions.filesystem", f"filesystem={filesystem!r} 不合法",
                         '只能写 "plugin_dir"（只读写插件私有目录），或置 null 表示不碰文件系统')
        secrets = permissions.get("secrets") or []
        if not isinstance(secrets, list):
            report.error("permissions.secrets", "必须是数组", '写成 ["API_KEY"]（只写短名，不写值）')
        else:
            for short in secrets:
                if not isinstance(short, str) or not SECRET_NAME_RE.match(short):
                    report.error("permissions.secrets", f"{short!r} 不是合法短名",
                                 "短名用大写下划线，如 API_KEY；实际环境变量是 QXC_PLUGIN_<ID大写下划线>_<短名>")
        if not str(permissions.get("notes") or "").strip():
            report.warn("permissions.notes", "缺少面向用户的一句话权限说明",
                        "写清插件会访问什么（如「会访问 api.example.com 拉取数据」），安装确认页会展示")

    if level == 0 and report.ok:
        report.error("qxc-plugin.json", "没有识别到任何组件", "至少登记 skills / mcp / backend / frontend 之一")
    return manifest, level


def _check_official_schema(root: Path, manifest: dict, report: Report) -> None:
    """若 plugin-sdk/schemas/qxc-plugin.v2.json 存在，按其再校验一遍清单（以后者为准）。"""
    if not MANIFEST_SCHEMA.is_file():
        return
    try:
        schema = json.loads(_read_text(MANIFEST_SCHEMA))
    except ValueError:
        report.warn(str(MANIFEST_SCHEMA), "官方清单 schema 不是合法 JSON，已跳过该轮校验",
                    "报告给后端插件内核维护者；本次只按内置规则校验")
        return
    problems = schema_errors(manifest, schema)
    for problem in problems[:20]:
        report.error("qxc-plugin.json", f"与官方 schema 不符：{problem}",
                     "按 plugin-sdk/schemas/qxc-plugin.v2.json 修正清单字段（该 schema 由后端插件内核维护）")


# ---------------------------------------------------------------------------
# 密钥与措辞扫描
# ---------------------------------------------------------------------------
def _load_security_audit() -> Optional[Any]:
    """加载 scripts/security_audit.py 复用它的高置信密钥规则（失败返回 None）。"""
    path = REPO_ROOT / "scripts" / "security_audit.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("qxc_security_audit", path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 - 审计模块不可用时降级，不阻断插件作者
        return None


SECRET_FRAGMENT_RE = re.compile(r"(?:sk-|ghp_|AKIA|AIza|xox[baprs]-)[A-Za-z0-9_\-]{8,}")
SECRETISH_KEY_RE = re.compile(
    r"(?:^|_)(?:api_?key|apikey|key|keys|secret|secrets|token|tokens|pwd|pass|passwd|password|"
    r"credential|credentials|auth)(?:$)"
)


def _secretish(name: str) -> bool:
    """变量名是否像密钥（拼接密钥的特征检测用，比凭据审计的口径更宽）。"""
    norm = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    norm = re.sub(r"[^a-z0-9]+", "_", norm.lower()).strip("_")
    return bool(SECRETISH_KEY_RE.search(norm))


def _check_secrets(root: Path, report: Report) -> None:
    """扫描包内疑似密钥（复用 security_audit 规则 + 运行时拼接/短片段补充检测）。"""
    audit_module = _load_security_audit()
    findings: list[tuple[str, str, int, str]] = []
    incomplete: set[tuple[str, str, int, str]] = set()
    if audit_module is not None:
        audit = audit_module.Audit(REPO_ROOT, [])
        for file in _iter_files(root):
            rel = file.relative_to(root).as_posix()
            try:
                data = file.read_bytes()
            except OSError:
                report.error(rel, "文件读取失败，无法做密钥扫描", "确认文件权限后重试")
                continue
            audit.scan((rel,), data)
        findings = sorted(audit.findings)
        incomplete = set(audit.incomplete)
    audit_fix = ("删除该内容：密钥只能以短名声明在 permissions.secrets，值由用户在插件设置页填写；"
                 "包内出现真实密钥会被安装器拒绝")
    for path, _blob, line, rule in findings:
        report.error(f"{path}:{line}", f"疑似凭据（规则：{rule}）", audit_fix)
    for path, _blob, _line, rule in sorted(incomplete):
        if "压缩物" in rule or "安装包" in rule:
            report.error(path, "包内嵌套了压缩包/可执行文件，内容无法审计",
                         "解包后只提交源文件；插件包不允许再嵌套 zip / exe")
        else:
            report.error(path, f"文件无法完整审计（{rule}）", "包内只能是普通文件，不要放符号链接或子模块")

    for file in _iter_files(root):
        if file.suffix.lower() not in TEXT_SUFFIXES:
            continue
        text = _read_text(file)
        if not text:
            continue
        rel = file.relative_to(root).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("//"):
                continue
            if SECRET_FRAGMENT_RE.search(line):
                report.error(f"{rel}:{lineno}", "疑似密钥片段（以 sk-/ghp_/AKIA/AIza/xox 开头且长度像真密钥）",
                             audit_fix)
                continue
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=]+)?=\s*(.+)$", stripped)
            if not match:
                continue
            name, rhs = match.group(1), match.group(2)
            if _secretish(name) and "+" in rhs and re.search(r"""["'][^"']*["']""", rhs):
                report.error(f"{rel}:{lineno}", f"变量 {name} 由字面量拼接而成，疑似运行时拼密钥绕过扫描",
                             "删掉拼接写法：密钥不入包，只在 permissions.secrets 声明短名，值由用户填写")


def _check_static_code_safety(root: Path, report: Report) -> None:
    """静态代码安全扫描：拦截 Python 违规导入与凭据路径访问、前端高敏主站端点直连。"""
    py_fix = (
        "插件禁止导入主程序内部模块（qxc_credentials / app.*）或直接读取凭据文件（credentials.env / server/.env）；"
        "所需密钥请在 permissions.secrets 中声明短名并通过环境变量或 PluginContext.secrets 读取"
    )
    fe_fix = (
        "插件前端必须通过宿主提供的 window.QXC 受控能力与自身 /api/plugins/<id>/x/* 路由通信，"
        "禁止直接调用主站高敏管理端点"
    )
    for file in _iter_files(root):
        rel = file.relative_to(root).as_posix()
        suffix = file.suffix.lower()
        if suffix == ".py":
            try:
                source = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                report.error(rel, f"Python 源码不是合法 UTF-8 文本：{exc}", "将 Python 源文件保存为 UTF-8 无 BOM 编码")
                continue
            try:
                tree = ast.parse(source, filename=rel)
            except (SyntaxError, ValueError) as exc:
                report.error(rel, f"Python 语法解析失败：{exc}", "修复 Python 语法错误后再重新校验与打包")
                continue
            for node in ast.walk(tree):
                lineno = getattr(node, "lineno", 1)
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        if top in FORBIDDEN_PY_TOP_IMPORTS:
                            report.error(f"{rel}:{lineno}", f"禁止导入宿主内部模块：{alias.name}", py_fix)
                elif isinstance(node, ast.ImportFrom):
                    if (node.level or 0) == 0 and node.module:
                        top = node.module.split(".", 1)[0]
                        if top in FORBIDDEN_PY_TOP_IMPORTS:
                            report.error(f"{rel}:{lineno}", f"禁止导入宿主内部模块：{node.module}", py_fix)
                elif isinstance(node, ast.Call):
                    func_name = ""
                    if isinstance(node.func, ast.Name):
                        func_name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        func_name = node.func.attr
                    if func_name in ("__import__", "import_module") and node.args:
                        first_arg = node.args[0]
                        if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                            top = first_arg.value.lstrip(".").split(".", 1)[0]
                            if top in FORBIDDEN_PY_TOP_IMPORTS:
                                report.error(f"{rel}:{lineno}", f"禁止动态导入宿主内部模块：{first_arg.value}", py_fix)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    norm_val = node.value.replace("\\", "/")
                    if "credentials.env" in norm_val or FORBIDDEN_SERVER_ENV_RE.search(norm_val):
                        report.error(f"{rel}:{lineno}", "禁止直接引用宿主凭据文件路径（credentials.env / server/.env）", py_fix)
        elif suffix in (".js", ".mjs"):
            try:
                js_text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                report.error(rel, f"前端脚本不是合法 UTF-8 文本：{exc}", "将 JS/MJS 文件保存为 UTF-8 编码")
                continue
            for lineno, line in enumerate(js_text.splitlines(), 1):
                for ep in FORBIDDEN_FE_ENDPOINTS:
                    if ep in line:
                        report.error(f"{rel}:{lineno}", f"禁止直接引用高敏主站端点：{ep}", fe_fix)


def _check_wording(root: Path, report: Report) -> None:
    """措辞合规扫描：禁用词一律报错（合规替换表条目除外）。"""
    for file in _iter_files(root):
        if file.suffix.lower() not in TEXT_SUFFIXES:
            continue
        text = _read_text(file)
        if not text:
            continue
        rel = file.relative_to(root).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            hits = [word for word in BANNED_WORDS if word in line]
            if not hits:
                continue
            if REPLACEMENT_PAIR_RE.search(line):
                continue
            report.error(f"{rel}:{lineno}", f"出现禁用措辞：{'、'.join(hits)}", WORDING_FIX)


# ---------------------------------------------------------------------------
# MCP stdio 客户端（契约自测用，纯标准库）
# ---------------------------------------------------------------------------
class McpError(Exception):
    """MCP 交互失败（带中文说明与修正建议）。"""

    def __init__(self, message: str, fix: str = "") -> None:
        """保存说明与处置建议。"""
        super().__init__(message)
        self.fix = fix


class McpStdioClient:
    """最小可用的 MCP stdio 客户端：initialize / tools/list / tools/call。

    MCP 的 stdio 传输是**按行分隔的 JSON-RPC**（不是 LSP 的 Content-Length 帧），
    所以标准库就能实现；这样 validate 不依赖调用方装 fastmcp 客户端。
    """

    def __init__(self, command: list[str], cwd: Path, env: dict[str, str],
                 startup_timeout: float = 60.0) -> None:
        """拉起子进程并启动读线程。"""
        self.command = command
        self.cwd = cwd
        self.timeout = startup_timeout
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stderr_tail: list[str] = []
        self._seq = 0
        self._stderr_needed = True
        try:
            self.proc = subprocess.Popen(
                command, cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
        except OSError as exc:
            raise McpError(
                f"无法启动插件 MCP 服务：{exc}",
                "确认解释器与入口路径正确；先手工跑一次 entry 看是否能启动（<python> mcp/server.py）",
            ) from exc
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        """把子进程 stdout 的每一行塞进队列（stdout 是协议通道）。"""
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._queue.put(line)
        self._queue.put(None)

    def _read_stderr(self) -> None:
        """把子进程 stderr 尾部留下来做诊断（只保留最后 40 行）。"""
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr_tail.append(line.rstrip("\n"))
            if len(self._stderr_tail) > 40:
                del self._stderr_tail[0]

    def stderr_tail(self) -> str:
        """返回子进程 stderr 末尾内容（诊断用）。"""
        return "\n".join(self._stderr_tail[-15:])

    def _send(self, payload: dict) -> None:
        """写一行 JSON-RPC 到子进程 stdin。"""
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: Optional[dict] = None) -> dict:
        """发一个请求并等对应 id 的响应（超时抛 McpError）。"""
        self._seq += 1
        request_id = self._seq
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            self._send(payload)
        except (BrokenPipeError, OSError) as exc:
            raise McpError(
                "MCP 服务进程已退出，无法发送请求",
                f"看服务自身报错：{self.stderr_tail() or '（stderr 为空）'}；确认入口不会在启动时崩",
            ) from exc
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                line = self._queue.get(timeout=remaining)
            except queue.Empty:
                raise McpError(
                    f"MCP 服务在 {int(self.timeout)} 秒内没有响应 {method}",
                    "确认 entry 调用的是 mcp.run(transport=\"stdio\")；若是 http/streamable-http 传输，"
                    "Studio 会连不上。stderr 末尾：" + (self.stderr_tail() or "（空）"),
                )
            if line is None:
                raise McpError(
                    "MCP 服务已退出（stdout 关闭）",
                    "看 stderr 报错：" + (self.stderr_tail() or "（空）"),
                )
            stripped = line.strip()
            if not stripped:
                continue
            try:
                message = json.loads(stripped)
            except ValueError:
                raise McpError(
                    f"stdout 出现了非 JSON-RPC 的行：{stripped[:160]}",
                    "stdio 服务的 stdout 只能跑协议帧：把所有 print()/日志改成写 sys.stderr（或用 logging 到 stderr）",
                )
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise McpError(f"MCP 返回错误：{json.dumps(message['error'], ensure_ascii=False)[:200]}",
                               "按错误内容修服务端实现（工具名/参数/内部异常）")
            return message.get("result") or {}

    def initialize(self) -> dict:
        """完成握手（initialize + notifications/initialized）。"""
        result = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "qxc-plugin-validate", "version": "1.0.0"},
        })
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def list_tools(self) -> list[dict]:
        """取工具清单（含 inputSchema）。"""
        result = self.request("tools/list", {})
        tools = result.get("tools")
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict) -> dict:
        """调用工具并返回解包后的契约负载（优先 structuredContent，回退解析文本内容）。"""
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        content = result.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    try:
                        payload = json.loads(item.get("text") or "")
                    except ValueError:
                        continue
                    if isinstance(payload, dict):
                        return payload
        raise McpError(
            f"工具 {name} 的返回不是 JSON 对象",
            "工具必须返回 dict（Studio 按 {data, source, coverage, ai_note} 解析）；返回字符串会让调用方无法处理",
        )

    def close(self) -> None:
        """关闭连接并结束子进程（幂等）。"""
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except OSError:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def _pick_python(root: Path, explicit: Optional[str]) -> str:
    """选择跑插件 MCP 服务的解释器：--python > 插件 .venv > 当前解释器。"""
    if explicit:
        return explicit
    for candidate in (root / ".venv" / "bin" / "python", root / ".venv" / "Scripts" / "python.exe"):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


_CONTRACT_ENV_ALLOWLIST = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TZ",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "WINDIR",
    "PYTHONUTF8",
    "PYTHONIOENCODING",
)


def _contract_child_env(root: Path, manifest: dict) -> dict[str, str]:
    """构造契约自测子进程的最小环境白名单（绝不透传宿主完整 os.environ）。"""
    env = {k: v for k, v in os.environ.items() if k in _CONTRACT_ENV_ALLOWLIST}
    env["QXC_PLUGIN_DIR"] = str(root)
    plugin_id = str(manifest.get("id") or "").strip()
    if plugin_id:
        env["QXC_PLUGIN_ID"] = plugin_id
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _contract_self_test(root: Path, manifest: dict, report: Report,
                        python: Optional[str] = None) -> None:
    """按 qxc.datasource.v1 真实拉起插件 MCP 服务，逐个调用必选工具并校验返回结构。"""
    components = manifest.get("components") or {}
    mcp_conf = components.get("mcp") or {}
    entry = mcp_conf.get("entry")
    if not entry:
        report.error("components.mcp", "datasource 插件缺少 mcp.entry", "指向实现 qxc.datasource.v1 的 stdio 服务文件")
        return
    root_resolved = root.resolve()
    try:
        entry_path = (root_resolved / str(entry)).resolve(strict=True)
    except OSError:
        report.error("components.mcp", f"mcp.entry 不存在或无法解析：{entry}", "确认 mcp.entry 指向插件目录内的有效文件")
        return
    if not entry_path.is_relative_to(root_resolved) or not entry_path.is_file():
        report.error("components.mcp", f"mcp.entry 越出插件目录边界，已拒绝启动契约自测：{entry}",
                     "把入口脚本放在插件根目录内，禁止路径穿越与越界符号链接")
        return
    interpreter = _pick_python(root_resolved, python)
    env = _contract_child_env(root_resolved, manifest)
    print(f"→ 契约自测：解释器 {interpreter}")
    print(f"→ 契约自测：启动 {entry}（stdio）")

    schema: dict = {}
    if DATASOURCE_SCHEMA.is_file():
        try:
            schema = json.loads(_read_text(DATASOURCE_SCHEMA))
        except ValueError:
            schema = {}
    required_tools = schema.get("required_tools") or [
        "ds_capabilities", "search_teams", "get_team", "search_leagues",
        "list_fixtures", "get_fixture", "get_team_recent_fixtures", "get_h2h",
    ]
    tool_schemas = schema.get("tools") or {}

    client = McpStdioClient([interpreter, str(entry_path)], root, env)
    try:
        client.initialize()
        tools = client.list_tools()
        names = [str(t.get("name")) for t in tools]
        print(f"→ 契约自测：服务声明了 {len(names)} 个工具")
        missing = [name for name in required_tools if name not in names]
        if missing:
            report.error("qxc.datasource.v1", f"缺少必选工具：{'、'.join(missing)}",
                         "补齐这些工具（规范见 plugin-sdk/schemas/datasource.v1.json）；"
                         "不能实现的必选能力没有替代方案，必须实现")
            return
        if schema and "required_tools" in schema:
            for name, spec in tool_schemas.items():
                if name not in names:
                    continue
                declared = spec.get("params") or {}
                need = [k for k in declared.get("required", []) or []]
                tool = next(t for t in tools if t.get("name") == name)
                provided = ((tool.get("inputSchema") or {}).get("properties") or {})
                lost = [k for k in need if k not in provided]
                if lost:
                    report.error("qxc.datasource.v1", f"工具 {name} 的参数缺少 {lost}",
                                 "参数名按规范写死（如 team_id / fixture_id / limit），改名会让门面调用失败")

        payloads: dict[str, dict] = {}
        context: dict[str, str] = {}

        def run(tool: str, args: dict) -> Optional[dict]:
            """调用一个工具、校验外壳与 data 结构，返回负载（失败返回 None）。"""
            try:
                payload = client.call_tool(tool, args)
            except McpError as exc:
                report.error("qxc.datasource.v1", f"工具 {tool} 调用失败：{exc}", exc.fix)
                return None
            payloads[tool] = payload
            _check_envelope(tool, payload, report)
            _check_entity_ids(tool, payload, report)
            # 成功返回再按 datasource.v1.json 里该工具的 data 结构校一遍（schema 即规范，machine 可读）
            spec = tool_schemas.get(tool) or {}
            if schema and spec.get("success") and "error" not in payload:
                for problem in schema_errors(payload, spec["success"], schema)[:6]:
                    report.error(f"qxc.datasource.v1:{tool}", f"返回不符合规范：{problem}",
                                 "按 plugin-sdk/schemas/datasource.v1.json 里该工具的 data 结构返回，"
                                 "字段名与类型都不能自造")
            return payload

        def data_of(tool: str) -> Any:
            """取一个已调用工具的 data（失败负载返回 None）。"""
            payload = payloads.get(tool) or {}
            return payload.get("data") if "error" not in payload else None

        run("ds_capabilities", {})
        caps = data_of("ds_capabilities")
        if isinstance(caps, dict):
            for key in ("tools", "leagues", "time_range", "realtime", "metered", "spec_version"):
                if key not in caps:
                    report.error("ds_capabilities", f"返回的 data 缺少 {key}",
                                 "按规范补齐 ds_capabilities：spec_version / tools / leagues / time_range / realtime / metered")
            declared = set(caps.get("tools") or [])
            not_declared = [name for name in required_tools if name not in declared and name != "ds_capabilities"]
            if not_declared:
                report.error("ds_capabilities", f"data.tools 没声明已实现的工具：{'、'.join(not_declared)}",
                             "ds_capabilities.tools 要如实列出可调用的工具名，门面据此路由")

        run("search_teams", {"keyword": "", "limit": 5})
        teams = data_of("search_teams")
        if isinstance(teams, list) and teams:
            first = teams[0] if isinstance(teams[0], dict) else {}
            if first.get("team_id"):
                context["team_id"] = str(first["team_id"])
                run("get_team", {"team_id": context["team_id"]})
                run("get_team_recent_fixtures", {"team_id": context["team_id"], "limit": 5})
            if len(teams) > 1 and isinstance(teams[1], dict) and teams[1].get("team_id"):
                context["team_b_id"] = str(teams[1]["team_id"])

        run("search_leagues", {"keyword": "", "limit": 5})
        run("list_fixtures", {"limit": 5})
        fixtures = data_of("list_fixtures")
        recent = data_of("get_team_recent_fixtures")
        fixture_id = ""
        for source in (fixtures, recent):
            if isinstance(source, list):
                for item in source:
                    if isinstance(item, dict) and item.get("fixture_id"):
                        fixture_id = str(item["fixture_id"])
                        break
            if fixture_id:
                break
        if fixture_id:
            run("get_fixture", {"fixture_id": fixture_id})
        else:
            report.warn("qxc.datasource.v1", "无法自测 get_fixture：数据源没返回任何 fixture_id",
                        "给插件准备至少一场示例比赛，契约自测才能覆盖 get_fixture")

        if context.get("team_id") and context.get("team_b_id"):
            run("get_h2h", {"team_a_id": context["team_id"], "team_b_id": context["team_b_id"], "limit": 5})
        else:
            report.warn("qxc.datasource.v1", "无法自测 get_h2h：球队不足两支",
                        "给插件准备至少两支示例球队")
    except McpError as exc:
        report.error("qxc.datasource.v1", f"契约自测无法继续：{exc}", exc.fix)
    finally:
        client.close()


def _check_envelope(tool: str, payload: dict, report: Report) -> None:
    """校验单个工具返回是否符合 MCP 契约外壳。"""
    if not isinstance(payload, dict):
        report.error(tool, "返回不是 JSON 对象", "返回 {data, source, coverage, ai_note} 或 {data:null, source, error, ai_note}")
        return
    if not str(payload.get("source") or "").strip():
        report.error(tool, "返回缺少 source", "每个返回都要带 source（来源标签，门面据此打标记）")
    note = str(payload.get("ai_note") or "")
    if len(note) < 10:
        report.error(tool, "返回缺少 ai_note 或过短", "写三段式 ai_note：给什么 / 何时会缺 / 缺了改用")
    else:
        for marker in ("给什么", "何时会缺", "缺了改用"):
            if marker not in note:
                report.error(tool, f"ai_note 缺少「{marker}」段",
                             "按三段式写：给什么：<字段> / 何时会缺：<真实原因> / 缺了改用：<替代方案>")
    if "error" in payload:
        error = payload.get("error")
        if payload.get("data") is not None:
            report.error(tool, "失败返回的 data 必须是 null", "失败时把 data 置 null，避免调用方读到半截数据")
        if not isinstance(error, dict) or not str(error.get("type") or "").strip() or not str(error.get("fix") or "").strip():
            report.error(tool, "error 必须含 type 与 fix",
                         "写稳定错误码（如 ENTITY_NOT_FOUND）与可直接执行的处置（如「先调 search_teams 取回 ID」）")
        return
    coverage = payload.get("coverage")
    if not isinstance(coverage, dict):
        report.error(tool, "返回缺少 coverage", '加 "coverage": {"status": "full|partial|empty", "reason": ""}')
        return
    status = coverage.get("status")
    if status not in ("full", "partial", "empty"):
        report.error(tool, f"coverage.status={status!r} 不合法", "只能是 full / partial / empty")
    elif status != "full" and not str(coverage.get("reason") or "").strip():
        report.error(tool, "coverage 非 full 时 reason 不能为空",
                     "写真实原因（如「本数据源只覆盖 2026 赛季」「关键词未命中」），不要写未知错误")


def _check_entity_ids(tool: str, payload: dict, report: Report) -> None:
    """校验返回里的实体 ID 是带前缀字符串（整数 ID 已废弃）。"""
    def walk(node: Any, path: str) -> None:
        """递归找 *_id 字段并检查格式。"""
        if isinstance(node, dict):
            for key, value in node.items():
                if key.endswith("_id") or key.endswith("_ids"):
                    values = value if isinstance(value, list) else [value]
                    for item in values:
                        if item in (None, ""):
                            continue
                        if not isinstance(item, str):
                            report.error(tool, f"{path}.{key} 的实体 ID 必须是字符串（实际 {type(item).__name__}: {item!r}）",
                                         "实体 ID 统一为带前缀字符串，如 sample:T01；整数 ID 已废弃")
                        elif not ENTITY_ID_RE.match(item):
                            report.error(tool, f"{path}.{key}={item!r} 没有源前缀",
                                         "返回 <源前缀>:<源内ID> 形式（如 sample:T01、qxc:12345）")
                else:
                    walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")

    walk(payload.get("data"), "data")


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
def cmd_validate(args: argparse.Namespace) -> int:
    """执行完整校验，返回退出码（0 通过 / 1 有错误）。"""
    root = Path(args.dir).expanduser()
    if not root.exists():
        return _fail(f"目录不存在：{root}", "传插件源目录（含 qxc-plugin.json 的那一层）")
    root = root.resolve()
    if not root.is_dir():
        return _fail(f"不是目录：{root}", "validate 接受插件源目录，不接受 zip；zip 请用 sign/pack 流程")
    print(f"→ 校验插件：{root}")
    report = Report()
    manifest, level = _check_manifest(root, report)
    _check_static_code_safety(root, report)
    _check_wording(root, report)
    _check_secrets(root, report)
    if manifest is not None:
        _check_official_schema(root, manifest, report)
        mcp_conf = (manifest.get("components") or {}).get("mcp") or {}
        if isinstance(mcp_conf, dict) and mcp_conf.get("kind") == "datasource" and not args.no_contract:
            entry_raw = str(mcp_conf.get("entry") or "").strip()
            entry_safe = False
            if report.ok and entry_raw:
                try:
                    entry_resolved = (root / entry_raw).resolve(strict=True)
                    entry_safe = entry_resolved.is_relative_to(root.resolve()) and entry_resolved.is_file()
                except OSError:
                    entry_safe = False
            if report.ok and entry_safe:
                _contract_self_test(root, manifest, report, args.python)
            else:
                print("→ 前置静态校验未通过或入口路径不安全，已跳过 datasource 契约自测")
        elif isinstance(mcp_conf, dict) and mcp_conf.get("kind") == "datasource":
            print("→ 已跳过 datasource 契约自测（--no-contract）")
    level_text = {0: "无法判定（组件缺失）", 1: "L1 资产", 2: "L2 工具/数据源", 3: "L3 扩展"}[level]
    if not MANIFEST_SCHEMA.is_file():
        print("→ 提示：plugin-sdk/schemas/qxc-plugin.v2.json 尚未就位，本次按内置的 manifest v2 规则校验")
    report.dump()
    if report.ok:
        print(f"✓ 校验通过（推导等级：{level_text}）")
        if level >= 2:
            print("  提示：L2/L3 未签名包只能在「开发者模式」下安装；要让普通用户装，需走商店审核签名")
        return 0
    print(f"✗ 校验未通过：{len(report.errors)} 个错误、{len(report.warnings)} 个警告")
    return 1


def cmd_new(args: argparse.Namespace) -> int:
    """按模板生成新插件骨架。"""
    template = args.template
    if template not in TEMPLATE_NAMES:
        return _fail(f"未知模板 {template}", f"可选模板：{'、'.join(TEMPLATE_NAMES)}")
    plugin_id = args.id
    if not ID_RE.match(plugin_id) or not 2 <= len(plugin_id) <= 64:
        return _fail(f"插件 id 不合法：{plugin_id}",
                     "id 用小写 kebab（^[a-z0-9]+(?:-[a-z0-9]+)*$，2~64 字符），例：acme-xg-tools")
    if is_reserved_id(plugin_id):
        return _fail(f"插件 id {plugin_id!r} 为内置/官方保留标识",
                     "builtin-* 与 official-* 前缀仅供内置/官方插件使用，请改用其他前缀（例：acme-xg-tools）")
    source = TEMPLATES_DIR / template
    if not source.is_dir():
        return _fail(f"模板目录不存在：{source}", "确认仓库完整（plugin-templates/ 应随仓库分发）")
    target = Path(args.dir).expanduser() if args.dir else Path.cwd() / plugin_id
    if target.exists() and any(target.iterdir()):
        return _fail(f"目标目录已存在且非空：{target}", "换一个 --dir，或先自行清空目标目录")
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(*EXCLUDE_DIRS, "*.pyc"))
    manifest_path = target / "qxc-plugin.json"
    if not manifest_path.is_file():
        return _fail("模板缺少 qxc-plugin.json", "仓库模板损坏，请重新获取仓库")
    manifest = json.loads(_read_text(manifest_path))
    old_id = manifest.get("id")
    manifest["id"] = plugin_id
    manifest["name"] = args.name or f"{manifest.get('name') or template}（{plugin_id}）"
    renamed: list[str] = []
    skills = (manifest.get("components") or {}).get("skills") or []
    new_skills: list[str] = []
    for rel in skills:
        skill_dir = target / rel
        old_name = skill_dir.name
        new_name = f"{plugin_id}-{old_name[len('example-'):]}" if old_name.startswith("example-") else f"{plugin_id}-{old_name}"
        new_rel = f"{Path(rel).parent.as_posix()}/{new_name}"
        if skill_dir.is_dir() and SKILL_DIR_RE.match(new_name):
            skill_dir.rename(target / new_rel)
            skill_md = target / new_rel / "SKILL.md"
            if skill_md.is_file():
                text = _read_text(skill_md)
                text = re.sub(rf"(?m)^name:\s*{re.escape(old_name)}\s*$", f"name: {new_name}", text)
                skill_md.write_text(text, encoding="utf-8")
            renamed.append(f"{old_name} → {new_name}")
        else:
            new_rel = rel
        new_skills.append(new_rel)
    if new_skills:
        manifest.setdefault("components", {})["skills"] = new_skills
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"✓ 已生成插件骨架：{target}")
    print(f"  模板：{template}（原 id：{old_id}）")
    print(f"  新 id：{plugin_id}　名称：{manifest['name']}")
    for item in renamed:
        print(f"  Skill 目录改名：{item}")
    # L3：模板里的前端产物是预构建的，里面可能还带着旧 id 的调试字符串
    frontend = (manifest.get("components") or {}).get("frontend") or {}
    dist_rel = frontend.get("entry")
    if dist_rel and old_id:
        dist_path = target / str(dist_rel)
        if dist_path.is_file() and old_id in _read_text(dist_path):
            print(f"  提示：{dist_rel} 里仍带模板旧 id（{old_id}）的标识串；"
                  "改完前端记得在 frontend/ 下 npm run build 重新构建")
    print("下一步：")
    print(f"  1) 改内容：编辑 {target / 'qxc-plugin.json'} 与各组件文件")
    print(f"  2) 自查：{sys.executable} scripts/qxc_plugin.py validate {target}")
    print(f"  3) 挂载调试（需开发者模式）：{sys.executable} scripts/qxc_plugin.py dev {target}")
    print(f"  4) 打包：{sys.executable} scripts/qxc_plugin.py pack {target} --out dist/")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    """把插件目录打成 <id>-<version>.zip 并打印 sha256。"""
    root = Path(args.dir).expanduser()
    if not root.is_dir():
        return _fail(f"目录不存在：{root}", "传插件源目录（含 qxc-plugin.json）")
    root = root.resolve()
    manifest_path = root / "qxc-plugin.json"
    if not manifest_path.is_file():
        return _fail("插件根目录缺少 qxc-plugin.json", "在插件根目录新建清单（或用 qxc_plugin.py new 生成）")
    try:
        manifest = json.loads(_read_text(manifest_path))
    except ValueError as exc:
        return _fail(f"qxc-plugin.json 不是合法 JSON：{exc}", "修好 JSON 语法后重试")
    plugin_id = str(manifest.get("id") or "")
    version = str(manifest.get("version") or "")
    if not ID_RE.match(plugin_id) or not 2 <= len(plugin_id) <= 64 or not VERSION_RE.match(version):
        return _fail("清单 id 或 version 不合法，无法命名产物",
                     "先跑 validate 修好清单：id 小写 kebab、version 为 X.Y.Z")
    if is_reserved_id(plugin_id):
        return _fail(f"清单 id {plugin_id!r} 使用了内置/官方保留标识，拒绝打包",
                     "builtin-* 与 official-* 保留给随发行版预装插件，请修改 qxc-plugin.json 的 id 后再打包")
    pack_report = Report()
    _check_manifest(root, pack_report)
    _check_static_code_safety(root, pack_report)
    _check_wording(root, pack_report)
    _check_secrets(root, pack_report)
    if not pack_report.ok:
        pack_report.dump()
        return _fail(f"静态校验未通过（{len(pack_report.errors)} 个错误），已中止打包",
                     "按上方提示修复问题后再运行 pack")

    out_dir = Path(args.out).expanduser() if args.out else Path.cwd()
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"{plugin_id}-{version}.zip"
    files = [p for p in _iter_files(root) if p.resolve() != zip_path.resolve()]
    if not files:
        return _fail("插件目录里没有可打包的文件", "确认目录里有 qxc-plugin.json 与组件文件")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in files:
            arcname = file.relative_to(root).as_posix()
            info = zipfile.ZipInfo(arcname, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, file.read_bytes())
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    size = zip_path.stat().st_size
    print(f"✓ 已打包：{zip_path}")
    print(f"  文件数：{len(files)}　大小：{size / 1024:.1f} KB")
    print(f"  sha256：{digest}")
    print("  说明：zip 内路径相对插件根（qxc-plugin.json 在 zip 根目录）")
    if args.sign_hint:
        print("  下一步：")
        print(f"   · 提交商店（云服务审核通过后由服务端签名，本地不必先签）："
              f"{sys.executable} scripts/qxc_plugin.py submit {zip_path}")
        print(f"   · 离线分发（自己签名，收包方需内置同一公钥）："
              f"{sys.executable} scripts/qxc_plugin.py sign {zip_path} --key <私钥.pem>")
    return 0


def _iter_safe_zip_infos(archive: zipfile.ZipFile) -> tuple[list[zipfile.ZipInfo], Optional[zipfile.ZipInfo]]:
    """校验 zip 条目路径规范与唯一性，返回 (普通文件 ZipInfo 列表, 签名文件 ZipInfo)。"""
    seen: set[str] = set()
    content_infos: list[zipfile.ZipInfo] = []
    sig_info: Optional[zipfile.ZipInfo] = None
    for info in archive.infolist():
        name = info.filename
        if "\x00" in name or "\\" in name or name.startswith("/"):
            raise ValueError(f"zip 内含非法路径：{name}")
        if info.is_dir() or name.endswith("/"):
            trimmed = name[:-1] if name.endswith("/") else name
            if trimmed and any(p in ("", ".", "..") or ":" in p for p in trimmed.split("/")):
                raise ValueError(f"zip 内含非法目录路径：{name}")
            continue
        parts = name.split("/")
        if not parts or any(p in ("", ".", "..") or ":" in p for p in parts):
            raise ValueError(f"zip 内含不规范路径（空段、. 或 ..）：{name}")
        if name in seen:
            raise ValueError(f"zip 内存在重复文件条目：{name}")
        seen.add(name)
        if name == SIGNATURE_ENTRY:
            sig_info = info
        else:
            content_infos.append(info)
    return content_infos, sig_info


def signature_payload(zip_path: Path) -> bytes:
    """按签名规则生成待签名字节串：除 qxc-plugin.sig 外所有条目按路径排序，「路径\\0sha256\\n」（按 ZipInfo 读取）。"""
    rows: list[tuple[str, str]] = []
    with zipfile.ZipFile(zip_path) as archive:
        content_infos, _ = _iter_safe_zip_infos(archive)
        for info in content_infos:
            digest = hashlib.sha256(archive.read(info)).hexdigest()
            rows.append((info.filename, digest))
    rows.sort(key=lambda item: item[0])
    return "".join(f"{name}\0{digest}\n" for name, digest in rows).encode("utf-8")


def _load_ed25519_private(key_path: Path):
    """读 Ed25519 私钥（cryptography）；缺依赖或算法不符时抛带说明的异常。"""
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
    except ImportError as exc:  # pragma: no cover - 只有裸解释器才会走到
        raise RuntimeError(
            "缺少 cryptography：签名需要它（Studio 后端依赖里已有钉版）"
        ) from exc
    key = load_pem_private_key(key_path.read_bytes(), password=None)
    if key.__class__.__name__ != "Ed25519PrivateKey":
        raise RuntimeError("私钥不是 Ed25519（签名算法固定为 Ed25519）")
    return key


def verify_zip_signature(zip_path: Path, public_key_pem: bytes) -> tuple[bool, str]:
    """用公钥验签，返回 (是否通过, 中文说明)。签名文件内容为 base64(签名字节)。"""
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.exceptions import InvalidSignature
    except ImportError:  # pragma: no cover
        return False, "缺少 cryptography，无法验签"
    try:
        with zipfile.ZipFile(zip_path) as archive:
            _, sig_info = _iter_safe_zip_infos(archive)
            if sig_info is None:
                return False, "包内没有 qxc-plugin.sig"
            raw = archive.read(sig_info).decode("ascii", errors="replace").strip()
    except (ValueError, zipfile.BadZipFile) as exc:
        return False, f"包结构不安全或已损坏：{exc}"
    if raw.startswith("ed25519:"):
        raw = raw[len("ed25519:"):]
    try:
        signature = base64.b64decode(raw, validate=True)
    except ValueError:
        return False, "qxc-plugin.sig 不是合法 base64（或缺少 ed25519: 前缀）"
    try:
        key = load_pem_public_key(public_key_pem)
        key.verify(signature, signature_payload(zip_path))
    except InvalidSignature:
        return False, "签名与包内容不匹配（包被改动过或私钥不对）"
    except (ValueError, TypeError) as exc:
        return False, f"公钥不可用：{exc}"
    return True, "验签通过"


def cmd_sign(args: argparse.Namespace) -> int:
    """给 zip 写入 Ed25519 签名（qxc-plugin.sig）。"""
    zip_path = Path(args.zip).expanduser()
    if not zip_path.is_file():
        return _fail(f"文件不存在：{zip_path}", "先 pack 生成 zip，再对它签名")
    if zip_path.suffix.lower() != ".zip":
        return _fail("签名对象必须是 zip", "传 pack 产出的 <id>-<version>.zip")
    key_path = Path(args.key).expanduser()
    if not key_path.is_file():
        return _fail(f"私钥文件不存在：{key_path}",
                     "签名用维护者/商店审核用的 Ed25519 私钥；本地自测可用 openssl 或 python 生成一对密钥，"
                     "私钥不要提交进仓库")
    try:
        key = _load_ed25519_private(key_path)
    except (RuntimeError, ValueError) as exc:
        return _fail(f"私钥不可用：{exc}", "提供 Ed25519 的 PEM 私钥（未加密），算法不能换成 RSA/EC")
    try:
        payload = signature_payload(zip_path)
    except (ValueError, zipfile.BadZipFile) as exc:
        return _fail(f"包结构不合法，拒绝签名：{exc}", "使用 qxc_plugin.py pack 重新打包后再签名")
    if not payload:
        return _fail("包内没有可签名文件", "确认 zip 里有插件内容（至少 qxc-plugin.json）")

    # 重写 zip：先清掉旧签名，再追加新签名（按 ZipInfo 对象逐项读取，zip 不能原地替换条目）
    tmp_path = zip_path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(zip_path) as source, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            if info.filename == SIGNATURE_ENTRY:
                continue
            target.writestr(info, b"" if info.is_dir() else source.read(info))
        signature = "ed25519:" + base64.b64encode(key.sign(payload)).decode("ascii") + "\n"
        info = zipfile.ZipInfo(SIGNATURE_ENTRY, date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        target.writestr(info, signature)
    os.replace(tmp_path, zip_path)
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    public_pem = key.public_key().public_bytes_raw()
    print(f"✓ 已签名：{zip_path}")
    print(f"  签名条目：{SIGNATURE_ENTRY}（内容为 ed25519:<base64 签名>）")
    print(f"  签名内容：{len(payload.splitlines())} 个文件按路径排序后「路径\\0sha256\\n」拼接")
    print(f"  sha256：{digest}")
    print(f"  公钥原始字节（Base64）：{base64.b64encode(public_pem).decode('ascii')}")
    print("  说明：签名只覆盖包内文件内容；装完后新增/改动文件视为篡改")
    return 0


def _post_json(url: str, payload: dict, timeout: float = 15.0) -> tuple[int, dict]:
    """POST JSON 并返回 (HTTP 状态, 响应体)；网络错误抛 OSError/urllib.error.URLError。"""
    import urllib.error
    import urllib.request

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            try:
                return response.status, json.loads(body)
            except ValueError:
                return response.status, {"raw": body[:400]}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body[:400]}


def cmd_dev(args: argparse.Namespace) -> int:
    """以开发模式挂载本地插件目录（调用本机后端的 dev-link 接口）。"""
    root = Path(args.dir).expanduser()
    if not root.is_dir():
        return _fail(f"目录不存在：{root}", "传插件源目录（含 qxc-plugin.json）")
    root = root.resolve()
    manifest_path = root / "qxc-plugin.json"
    if not manifest_path.is_file():
        return _fail("插件根目录缺少 qxc-plugin.json", "先补清单，或用 qxc_plugin.py new 生成骨架")
    try:
        manifest = json.loads(_read_text(manifest_path))
    except ValueError as exc:
        return _fail(f"qxc-plugin.json 不是合法 JSON：{exc}", "修好 JSON 语法后重试")
    plugin_id = str(manifest.get("id") or "")
    port = args.port or int(os.environ.get("QXC_PORT") or DEFAULT_SERVER_PORT)
    url = f"http://127.0.0.1:{port}/api/plugins/dev-link"
    print(f"→ 请求开发模式挂载：POST {url}")
    print(f"  插件：{plugin_id}　目录：{root}")
    try:
        status, body = _post_json(url, {"path": str(root), "plugin_id": plugin_id})
    except OSError as exc:
        return _fail(
            f"连不上本机 Studio 后端（{exc}）",
            f"先启动后端：cd server && source .venv/bin/activate && python singleton.py（默认端口 {port}）；"
            "端口不是 8620 时加 --port 或设 QXC_PORT",
            code=2,
        )
    if status == 200:
        data = body.get("data") if isinstance(body.get("data"), (dict, list)) else body
        print("✓ 已挂载（开发者模式）")
        if isinstance(data, dict):
            for key in ("id", "level", "dev_path", "enabled", "source"):
                if key in data:
                    print(f"  {key}：{data[key]}")
        else:
            print(f"  返回：{json.dumps(data, ensure_ascii=False)[:300]}")
        print("  提示：改文件即生效（L1 热更新；L2/L3 由后端重启插件进程）")
        return 0
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        print(f"✗ 后端拒绝（HTTP {status}）：{body.get('msg') or error.get('type')}")
        if error.get("fix"):
            print(f"  修正：{error['fix']}")
        return 1
    return _fail(f"后端返回 HTTP {status}", f"响应：{json.dumps(body, ensure_ascii=False)[:300]}")


def _data_dir() -> Path:
    """运行时数据根（与后端同口径：QXC_DATA_DIR 优先，默认 <仓库>/data）。"""
    raw = (os.environ.get("QXC_DATA_DIR") or "").strip()
    return Path(raw).expanduser().resolve() if raw else REPO_ROOT / "data"


def _validate_cloud_base(url: str) -> str:
    """校验商店云服务基址：仅允许 https:// 或本机回环 http://127.0.0.1 / http://localhost（防明文外发令牌）。"""
    import urllib.parse

    cleaned = str(url or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host or parsed.username is not None or parsed.password is not None:
        raise ValueError(f"云服务基址格式不合法：{cleaned!r}")
    if scheme == "https":
        return cleaned
    if scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return cleaned
    raise ValueError(
        f"拒绝向非回环明文 HTTP 地址外发登录令牌（X-ABV2-Token）：{cleaned}；"
        "仅允许 https:// 或本机回环 http://127.0.0.1 / http://localhost"
    )


def _cloud_base() -> str:
    """商店云服务基址：QXC_CLOUD_BASE_URL > 端点表文件 endpoints.cloud[0] > 内置默认（强制安全协议校验）。"""
    override = (os.environ.get("QXC_CLOUD_BASE_URL") or "").strip().rstrip("/")
    if override:
        return _validate_cloud_base(override)
    endpoints_file = _data_dir() / "config" / "endpoints.json"
    candidate: Optional[str] = None
    try:
        state = json.loads(endpoints_file.read_text(encoding="utf-8"))
        urls = ((state.get("endpoints") or {}).get("cloud") or [])
        preferred = (state.get("preferred") or {}).get("cloud")
        if isinstance(preferred, str) and preferred in urls:
            candidate = preferred
        elif urls:
            candidate = str(urls[0])
    except (OSError, ValueError):
        candidate = None
    if candidate:
        return _validate_cloud_base(candidate)
    return "https://studio.qiuxiaoce.com/cloud/v1"


def _access_token() -> str:
    """读本机 B 类凭据里的工作台 access_token（只读，不打印、不外传）。"""
    raw = ""
    try:
        sys.path.insert(0, str(REPO_ROOT))
        import qxc_credentials  # noqa: PLC0415  唯一凭据入口

        raw = qxc_credentials.get_credential("QXC_AUTH_TOKENS") or ""
    except Exception:  # noqa: BLE001  凭据模块不可用时按未登录处理
        raw = ""
    try:
        record = json.loads(raw) if raw else {}
    except ValueError:
        return ""
    return str(record.get("access_token") or "") if isinstance(record, dict) else ""


def _sanitize_cd_value(val: str) -> str:
    """清理 Content-Disposition 参数值中的引号与 CR/LF，防止 multipart 头部注入。"""
    return str(val).replace("\r", "").replace("\n", "").replace("\\", "_").replace('"', "_")


def _multipart(fields: dict[str, str], filename: str, blob: bytes) -> tuple[bytes, str]:
    """拼 multipart/form-data 请求体（只用标准库，不引第三方依赖）。"""
    boundary = "----qxc-plugin-" + hashlib.sha256(blob[:64] + str(time.time()).encode()).hexdigest()[:24]
    parts: list[bytes] = []
    for name, value in fields.items():
        if value is None or value == "":
            continue
        safe_name = _sanitize_cd_value(name)
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{safe_name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    safe_filename = _sanitize_cd_value(filename)
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{safe_filename}\"\r\n"
        "Content-Type: application/zip\r\n\r\n".encode("utf-8") + blob + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _post_zip(url: str, token: str, fields: dict[str, str], filename: str, blob: bytes,
              timeout: float = 120.0) -> tuple[int, dict]:
    """POST 一个 zip（带令牌），返回 (状态码, 解析后的 JSON)；禁止跨源/降级重定向防令牌泄露。"""
    import urllib.error
    import urllib.parse
    import urllib.request

    class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        """上传请求携带登录令牌时拒绝跟随任何 30x 重定向，防止令牌随跳转泄露。"""

        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                f"上传请求拒绝自动重定向到 {urllib.parse.urlsplit(newurl).netloc or '(未知目标)'}",
                headers,
                fp,
            )

    body, content_type = _multipart(fields, filename, blob)
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": content_type,
        "X-ABV2-Token": token,
        "Content-Length": str(len(body)),
    })
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            try:
                return response.status, json.loads(raw)
            except ValueError:
                return response.status, {"msg": raw[:300]}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc.reason or "")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"msg": raw[:300]}


def _zip_manifest(zip_path: Path) -> Optional[dict]:
    """读包内 qxc-plugin.json（找不到或不合法返回 None）。"""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            name = next((n for n in archive.namelist()
                         if n == "qxc-plugin.json" or n.endswith("/qxc-plugin.json")), "")
            if not name:
                return None
            return json.loads(archive.read(name).decode("utf-8"))
    except (OSError, ValueError, zipfile.BadZipFile):
        return None


def cmd_submit(args: argparse.Namespace) -> int:
    """把 zip 上传到 Studio 云服务商店（POST /plugins；同 id 已有则追加版本）。

    令牌来源：本机 B 类凭据 QXC_AUTH_TOKENS 的 access_token（Studio 登录时自动写入）。
    未登录、令牌被拒、云服务不可达都给出中文处置，不发任何无令牌的请求。
    """
    zip_path = Path(args.zip).expanduser()
    if not zip_path.is_file():
        return _fail(f"文件不存在：{zip_path}", "先执行 pack 生成 zip，再对它执行 submit")
    manifest = _zip_manifest(zip_path)
    if not manifest:
        return _fail(f"包内没有可解析的 qxc-plugin.json（清单 v2）：{zip_path.name}",
                     "先 pack（或手工确认包根有 qxc-plugin.json）再提交")

    plugin_id = str(manifest.get("id") or "")
    version = str(manifest.get("version") or "")
    if not ID_RE.fullmatch(plugin_id) or not 2 <= len(plugin_id) <= 64:
        return _fail(
            f"包内清单 id 不合法：{plugin_id!r}",
            "id 必须为 2~64 位小写 kebab（^[a-z0-9]+(?:-[a-z0-9]+)*$），先跑 validate 与 pack 再提交",
        )
    if is_reserved_id(plugin_id):
        return _fail(
            f"包内清单 id {plugin_id!r} 为内置/官方保留标识，不可提交到商店",
            "builtin-* 与 official-* 保留给随发行版预装插件，请修改 id 后重新打包提交",
        )
    if not VERSION_RE.fullmatch(version):
        return _fail(
            f"包内清单 version 不合法：{version!r}",
            "version 必须为 X.Y.Z 三段数字（如 1.0.0），先修好清单并重新 pack",
        )

    token = _access_token()
    if not token:
        return _fail(
            "未登录：本机没有可用的工作台令牌，无法提交到商店",
            "先在 Studio「系统设置 → 数据源与账号」用球小策账号登录（登录后令牌写入本机 B 类凭据），再重跑本命令",
        )

    try:
        base = _cloud_base()
    except ValueError as exc:
        return _fail(
            str(exc),
            "将 QXC_CLOUD_BASE_URL 或 endpoints.json 中的云服务地址改为 https://（本地调试仅允许 http://127.0.0.1 或 http://localhost）",
        )
    fields = {"category": (args.category or "other").strip() or "other",
              "summary": (args.summary or "").strip()}
    filename = f"{plugin_id}-{version}.zip"
    blob = zip_path.read_bytes()

    print(f"提交 {plugin_id} {version} → {base}/plugins")
    try:
        status, payload = _post_zip(f"{base}/plugins", token, fields, filename, blob)
        if status in (401, 403):
            return _fail(
                f"令牌被云服务拒绝（HTTP {status}）",
                "在「系统设置 → 数据源与账号」重新登录球小策账号后重试；令牌过期不会自动生效到本命令",
            )
        if status == 409 and ((payload.get("error") or {}).get("type") == "CLOUD_PLUGIN_EXISTS"):
            # 自己已提交过同 id：改走追加版本
            print("该插件已存在，改为追加版本 …")
            status, payload = _post_zip(f"{base}/plugins/{plugin_id}/versions", token, fields, filename, blob)
    except OSError as exc:
        return _fail(f"连接 Studio 云服务失败（{type(exc).__name__}）",
                     "确认网络可达且云服务在线；也可用 QXC_CLOUD_BASE_URL 指向自建云服务后重试")

    err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
    if status >= 400 or err:
        code = str(err.get("type") or f"HTTP {status}")
        msg = str(payload.get("msg") or "")
        fix = str(err.get("fix") or "")
        print(f"✗ 提交被拒（{code}）：{msg}")
        if fix:
            print(f"  修正：{fix}")
        return 1
    data = payload.get("data") or {}
    version_row = data.get("version") or {}
    state = version_row.get("status") or "pending"
    print(f"✓ 已提交：{plugin_id} {version}，审核状态 {state}")
    if state == "rejected":
        print(f"  自动审核驳回原因：{version_row.get('reason') or '未给出'}")
        print("  修正：按原因改包后把 qxc-plugin.json 的 version 提到更高值再 pack + submit")
        return 1
    print("  下一步：审核队列通过（管理员 approve）后才会出现在商店可安装列表")
    return 0


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器（子命令 help 全中文）。"""
    parser = argparse.ArgumentParser(
        prog="qxc_plugin.py",
        description="球小策 Studio 插件开发套件：new / validate / pack / sign / dev / submit",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new", help="按模板生成插件骨架")
    p_new.add_argument("template", help=f"模板名：{'、'.join(TEMPLATE_NAMES)}")
    p_new.add_argument("id", help="插件 id（小写 kebab，如 acme-xg-tools）")
    p_new.add_argument("--dir", help="输出目录（缺省 ./<id>）")
    p_new.add_argument("--name", help="插件显示名（缺省沿用模板名并附 id）")
    p_new.set_defaults(func=cmd_new)

    p_validate = sub.add_parser("validate", help="校验插件目录（清单/命名/依赖/密钥/措辞/数据源契约）")
    p_validate.add_argument("dir", help="插件源目录")
    p_validate.add_argument("--python", help="跑契约自测的解释器（缺省用插件 .venv 或当前解释器）")
    p_validate.add_argument("--no-contract", action="store_true", help="跳过 datasource 契约自测")
    p_validate.set_defaults(func=cmd_validate)

    p_pack = sub.add_parser("pack", help="打包为 <id>-<version>.zip 并打印 sha256")
    p_pack.add_argument("dir", help="插件源目录")
    p_pack.add_argument("--out", help="输出目录（缺省当前目录）")
    p_pack.add_argument("--no-sign-hint", dest="sign_hint", action="store_false", help="不打印签名提示")
    p_pack.set_defaults(func=cmd_pack, sign_hint=True)

    p_sign = sub.add_parser("sign", help="给 zip 写入 Ed25519 签名")
    p_sign.add_argument("zip", help="插件 zip")
    p_sign.add_argument("--key", required=True, help="Ed25519 私钥 PEM 路径")
    p_sign.set_defaults(func=cmd_sign)

    p_dev = sub.add_parser("dev", help="以开发模式挂载本地目录（调用本机后端 dev-link）")
    p_dev.add_argument("dir", help="插件源目录")
    p_dev.add_argument("--port", type=int, help=f"后端端口（缺省 {DEFAULT_SERVER_PORT}）")
    p_dev.set_defaults(func=cmd_dev)

    p_submit = sub.add_parser("submit", help="提交商店（Studio 云服务 /plugins，需已登录）")
    p_submit.add_argument("zip", help="插件 zip（pack 的产物）")
    p_submit.add_argument("--category", default="other", help="分类（展示用，默认 other）")
    p_submit.add_argument("--summary", default="", help="一句话简介（展示用，默认取清单 description）")
    p_submit.set_defaults(func=cmd_submit)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """入口：解析参数并分发子命令。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\n已中断")
        return 130


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
