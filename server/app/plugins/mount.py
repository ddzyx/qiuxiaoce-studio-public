"""插件挂载：把已启用的插件接到引擎上（L1 资产 / L2 MCP 进程）。

所属：server/app/plugins。

L1（纯文本资产）：
- skills → 重写 `DSH_HOME/skills` 链接农场（内置 → 插件 → 用户三来源，逐项软链，
  引擎只发现扫描根的直接子项，2026-10-05 spike 已实测）；
- agents → 程序生成的宿主 Skill `qxc-plugin-<id>-agents/SKILL.md` + `roles/*.md`，
  角色档案由引擎侧镜像到工作区，主 Agent 按索引 read 后委派；
- prompts → 入库 wb_prompts（source=`plugin:<id>`，停用/卸载按来源回收）；
- rules → 由 rules_loader 追加进引擎 patch（本模块只提供文件清单）；
- dicts → 镜像到工作区 `plugin-dicts/<id>/`（引擎 read 只解析工作区相对路径）。

L2（MCP 子进程）：
- 只有 `mcp.kind=tool` 写进 `dsh_home/patches/qxc-plugins.patch.yml`（一条
  `@deepseek-ai/dsh-mcp-client`、transport=stdio、failOnStartupError=false）；
- `mcp.kind=datasource` 不注册给引擎——它由 football-data 门面以子进程方式调用（M4）；
- L3（backend/frontend）不产生引擎侧挂载：后端由 backend_host.sync_all() 建/摘子应用，
  前端产物由 `/plugins/<id>/ui/` 静态服务，二者都在本函数末尾统一跟随生命周期重建；
- **密钥不进 patch**：patch 里只有目录类非机密变量，清单声明的密钥由生成的启动垫片
  在子进程启动时从 B 类凭据文件读取后注入（AGENTS.md 第 3 节：凭据不得写入 YAML）。

所有函数幂等：调用方（安装/启停/卸载/引擎启动）只管调用 mount_all()。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from ..config import ASSETS_DIR, DATA_DIR, STUDIO_ROOT, USER_SKILLS_DIR, WORKSPACE_DIR
from . import manifest as manifest_mod
from . import registry
from .errors import PluginError

# 引擎侧挂载点（随 QXC_DATA_DIR 迁移；测试经 _iso 重定向）
SKILLS_FARM = DATA_DIR / "dsh_home" / "skills"
PLUGIN_MCP_PATCH = DATA_DIR / "dsh_home" / "patches" / "qxc-plugins.patch.yml"
# 内置 Skill 源（engine-assets 运行时只读，任何代码不得往里写）
BUILTIN_SKILLS = ASSETS_DIR / "skills"

# 程序生成的宿主 Skill 命名（带前缀便于识别与清理）
AGENT_SKILL_SUFFIX = "-agents"
AGENT_SKILL_PREFIX = "qxc-plugin-"
GENERATED_MARKER = ".qxc-plugin-generated"
# 插件字典镜像目录（工作区内，引擎可读）
DICT_MIRROR_DIRNAME = "plugin-dicts"

# 启动垫片（L2 子进程）落点与文件名
LAUNCHER_NAME = "launcher.py"


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def _is_dir_link(p: Path) -> bool:
    """是否目录链接（符号链接或 Windows junction）。junction 在 is_symlink 下为 False。"""
    if p.is_symlink():
        return True
    if os.name == "nt":
        try:
            return p.is_junction()
        except OSError:
            return False
    return False


def _remove_dir_link(link: Path) -> None:
    """摘除目录链接：符号链接用 unlink；junction 须按目录删除（unlink 对其报错）。"""
    try:
        link.unlink()
    except OSError:
        if os.name == "nt" and link.is_junction():
            os.rmdir(link)
        else:
            raise


def _link_dir(link: Path, target: str) -> None:
    """建目录链接：优先符号链接，Windows 无特权时降级 junction（对引擎完全透明）。"""
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(target, str(link))


def entry_dir(entry: dict) -> Path | None:
    """插件的当前内容目录：内置/官方源 → 受信任随包目录；开发者模式 → 本地目录；已装 → `<root>/current`。

    Returns:
        目录路径；目录不存在或越界返回 None。
    """
    if (entry.get("source") or "") in ("builtin", "official") and entry.get("builtin_dir"):
        from . import builtin as builtin_mod

        cand = Path(str(entry["builtin_dir"]))
        try:
            trusted_root = builtin_mod.plugins_root().resolve()
            if cand.resolve().is_relative_to(trusted_root) and cand.is_dir():
                return cand
        except OSError:
            return None
        return None
    if (entry.get("source") or "") == "dev" and entry.get("dev_path"):
        path = Path(str(entry["dev_path"]))
    else:
        path = registry.plugin_root(str(entry.get("id") or "")) / "current"
    return path if path.is_dir() else None


def enabled_entries() -> dict[str, dict]:
    """已启用插件的登记项 {id: entry}。"""
    return {pid: e for pid, e in registry.all_entries().items() if e.get("enabled")}


def _components(entry: dict) -> dict:
    """登记项里的规范化组件声明（缺失按空字典）。"""
    return (entry.get("manifest") or {}).get("components") or {}


# ---------------------------------------------------------------------------
# L1：Skill / 角色 / Prompt / 规则 / 字典
# ---------------------------------------------------------------------------

def _disabled_skill_keys() -> set[str]:
    """容错读取用户停用的 Skill 集合，避免无数据库上下文时阻塞挂载。"""
    try:
        from ..services import asset_routing_service

        return asset_routing_service.disabled_skills()
    except Exception:  # noqa: BLE001
        return set()


def _skill_override_dir(key: str) -> Path | None:
    """容错读取内置 Skill 的本地覆写目录。"""
    try:
        from ..services import asset_override_service

        return asset_override_service.skill_override_dir(key)
    except Exception:  # noqa: BLE001
        return None


def _safe_component_path(root: Path, rel: str) -> Path | None:
    """解析插件组件路径并确保不通过符号链接逃逸插件根目录。"""
    try:
        root_resolved = root.resolve()
        resolved = (root / manifest_mod.component_dir(rel)).resolve()
        resolved.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    return resolved


def _farm_sources() -> dict[str, str]:
    """组装「引擎侧名字 → 源目录」：内置（本地覆写优先） → 插件 → 用户（自动剔除已停用 Skill）。

    同名优先级遵循内置优先原则：内置最高，插件与用户自建只在空缺时补位，
    均不得覆盖同名内置 Skill（重名冲突由 skill_conflicts() 标注）。
    """
    disabled = _disabled_skill_keys()
    desired: dict[str, str] = {}
    if Path(BUILTIN_SKILLS).is_dir():
        from ..services import workshop_service

        for d in sorted(Path(BUILTIN_SKILLS).iterdir()):
            if d.name in disabled:
                continue
            if d.is_dir() and (d / "SKILL.md").exists() and not workshop_service._is_user_asset(d):
                ov = _skill_override_dir(d.name)
                desired[d.name] = str(ov) if ov is not None else str(d)
    for pid, entry in sorted(enabled_entries().items()):
        root = entry_dir(entry)
        if root is None:
            continue
        for rel in _components(entry).get("skills") or []:
            src = _safe_component_path(root, rel)
            if src is None or src.name in desired or src.name in disabled:
                continue
            if src.is_dir() and (src / "SKILL.md").exists():
                desired[src.name] = str(src)
    if Path(USER_SKILLS_DIR).is_dir():
        for d in sorted(Path(USER_SKILLS_DIR).iterdir()):
            if d.name in desired or d.name in disabled:
                continue
            if d.is_dir() and (d / "SKILL.md").exists():
                desired[d.name] = str(d)
    return desired


def sync_skill_farm(extra_roots: list[str] | None = None) -> int:
    """重建 DSH_HOME/skills 链接农场（内置 → 插件 → 用户），返回变更条数。

    Args:
        extra_roots: 额外的可清理根（例如刚卸载的开发者模式本地目录）：
            只影响「清理指向这些根的旧链接」，不影响挂载来源优先级。
    """
    from ..services import workshop_service

    workshop_service.ensure_user_assets_ready()
    farm = Path(SKILLS_FARM)
    farm.mkdir(parents=True, exist_ok=True)
    desired = _farm_sources()
    changed = 0
    for name, target in desired.items():
        link = farm / name
        try:
            if _is_dir_link(link):
                same = False
                try:
                    same = os.path.realpath(link) == os.path.realpath(target)
                except OSError:
                    same = False
                if same:
                    continue
                _remove_dir_link(link)
            elif link.exists():
                continue  # 非链接的真实目录（用户手工放置或程序生成的宿主 Skill）：不动
            _link_dir(link, target)
            changed += 1
        except OSError:
            continue
    # 清理：只摘「指向内置/插件/用户资产根但现在不该在」的链接，避免误删用户手工目录
    allowed_roots = [str(Path(BUILTIN_SKILLS).resolve()), str(Path(USER_SKILLS_DIR).resolve())]
    try:
        from ..services import asset_override_service

        allowed_roots.append(str(asset_override_service.overrides_root().resolve()))
    except Exception:  # noqa: BLE001
        pass
    allowed_roots += [str(Path(r).resolve()) for r in (extra_roots or []) if r]
    for pid in registry.all_entries():
        allowed_roots.append(str(registry.plugin_root(pid).resolve()))
    for link in farm.iterdir():
        if not _is_dir_link(link) or link.name in desired:
            continue
        try:
            target = os.path.realpath(link)
        except OSError:
            continue
        if any(target.startswith(r) for r in allowed_roots):
            try:
                _remove_dir_link(link)
                changed += 1
            except OSError:
                continue
    return changed


def _agent_skill_name(plugin_id: str) -> str:
    """插件角色宿主 Skill 的目录名（kebab，等于 frontmatter name）。"""
    return f"{AGENT_SKILL_PREFIX}{plugin_id}{AGENT_SKILL_SUFFIX}"


def sync_agent_skills() -> int:
    """为声明了 agents 的已启用插件生成/更新宿主 Skill；停用的插件目录整体删除。

    角色档案放在宿主 Skill 的 `roles/` 下：引擎会把它镜像到工作区
    `agent-roles/<skill>/`，主 Agent 用 read 读镜像后写进子 Agent 的 prompt。

    Returns:
        写过的宿主 Skill 目录数。
    """
    farm = Path(SKILLS_FARM)
    farm.mkdir(parents=True, exist_ok=True)
    wanted: dict[str, tuple[str, dict]] = {}
    for pid, entry in sorted(enabled_entries().items()):
        if _components(entry).get("agents"):
            wanted[_agent_skill_name(pid)] = (pid, entry)

    written = 0
    for name, (pid, entry) in wanted.items():
        root = entry_dir(entry)
        if root is None:
            continue
        target = farm / name
        if _is_dir_link(target):
            # 同名链接（极少见：别处挂进来的同名 Skill）：不覆盖，避免互相踩
            continue
        target.mkdir(parents=True, exist_ok=True)
        marker = target / GENERATED_MARKER
        if not marker.exists():
            marker.write_text(f"plugin:{pid}\n", encoding="utf-8")
        roles_dir = target / "roles"
        if roles_dir.is_dir():
            shutil.rmtree(roles_dir)
        roles_dir.mkdir(parents=True, exist_ok=True)
        rows: list[tuple[str, str]] = []
        for rel in _components(entry).get("agents") or []:
            src = _safe_component_path(root, rel)
            if src is None or not src.is_file():
                continue
            text = src.read_text(encoding="utf-8", errors="replace")
            title = ""
            for line in text.splitlines():
                if line.startswith("#"):
                    title = line.lstrip("#").strip().replace("角色：", "")
                    break
            dst = roles_dir / (src.stem + ".md")
            dst.write_text(text, encoding="utf-8")
            rows.append((dst.stem, title or dst.stem))
        table = "\n".join(f"| {title} | `agent-roles/{name}/{key}.md` |" for key, title in rows) or "| （无） | — |"
        body = (
            f"插件 `{pid}` 提供的子 Agent 角色档案（由 Studio 插件体系自动生成）。\n\n"
            "## 可用插件角色\n\n| 角色 | 档案文件 |\n|---|---|\n" + table + "\n\n"
            "需要其中之一时：用 read 工具读取对应档案，把角色要求写进子 Agent 的 prompt 再委派。"
        )
        (target / "SKILL.md").write_text(
            "---\n"
            f"name: {name}\n"
            f"description: 插件 {pid} 提供的子 Agent 角色索引（自动生成，勿手改）。\n"
            "---\n\n# 插件角色\n\n" + body + "\n",
            encoding="utf-8",
        )
        written += 1

    # 清理：不再需要的、由本程序生成的宿主 Skill 目录
    for d in sorted(farm.iterdir()):
        if d.name in wanted or not d.is_dir() or _is_dir_link(d):
            continue
        if d.name.startswith(AGENT_SKILL_PREFIX) and d.name.endswith(AGENT_SKILL_SUFFIX) \
                and (d / GENERATED_MARKER).exists():
            shutil.rmtree(d, ignore_errors=True)
    return written


def _prompt_source(plugin_id: str) -> str:
    """插件 Prompt 在 wb_prompts.source 里的来源标记。"""
    return f"plugin:{plugin_id}"


def _delete_prompts(keep: set[str] | None = None) -> int:
    """回收插件导入的 Prompt 行。

    Args:
        keep: 仍然启用的来源集合（`plugin:<id>`）；None 表示清掉全部插件行。
    Returns:
        删除的行数（领域库不可用时返回 0，不让挂载整体失败）。
    """
    from ..db import db

    try:
        with db() as conn:
            rows = conn.execute(
                "SELECT id, source FROM wb_prompts WHERE source LIKE ?", ("plugin:%",)
            ).fetchall()
            doomed = [r[0] for r in rows if keep is None or r[1] not in keep]
            for row_id in doomed:
                conn.execute("DELETE FROM wb_prompts WHERE id = ?", (row_id,))
            conn.commit()
            return len(doomed)
    except Exception:  # noqa: BLE001
        return 0


def _delete_prompts_of_source(tag: str) -> int:
    """删除某个来源（单个插件）的全部 Prompt 行——重装/更新时的幂等前提。"""
    from ..db import db

    try:
        with db() as conn:
            cur = conn.execute("DELETE FROM wb_prompts WHERE source = ?", (tag,))
            conn.commit()
            return cur.rowcount or 0
    except Exception:  # noqa: BLE001
        return 0


def sync_prompts() -> int:
    """把已启用插件的 prompts 导入「我的 Prompt」（幂等：先删本插件旧行再导入）。"""
    from ..services import workshop_service

    keep: set[str] = set()
    imported = 0
    for pid, entry in sorted(enabled_entries().items()):
        prompts = _components(entry).get("prompts") or []
        if not prompts:
            continue
        root = entry_dir(entry)
        if root is None:
            continue
        tag = _prompt_source(pid)
        keep.add(tag)
        # 先清本插件旧行（只清自己这份来源），避免重装/更新后条目翻倍；
        # 不能在这里「清掉其它插件」——那会把上一轮刚导入的行删掉（多插件同时启用时丢条目）。
        _delete_prompts_of_source(tag)
        for rel in prompts:
            src = _safe_component_path(root, rel)
            if src is None or not src.is_file():
                continue
            try:
                item = json.loads(src.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            name = str(item.get("name") or src.stem)
            content = str(item.get("content") or "")
            if not content.strip():
                continue
            workshop_service.create_prompt(name, content, source=tag)
            imported += 1
    _delete_prompts(keep=keep)  # 全部插件导入完成后，一次性回收停用/卸载插件的行
    return imported


def sync_dicts() -> int:
    """把已启用插件的 dicts 镜像到工作区 `plugin-dicts/<id>/`（源更新按 mtime 覆盖）。"""
    mirror_root = Path(WORKSPACE_DIR) / DICT_MIRROR_DIRNAME
    wanted: dict[str, Path] = {}
    for pid, entry in sorted(enabled_entries().items()):
        dicts = _components(entry).get("dicts") or []
        root = entry_dir(entry)
        if not dicts or root is None:
            continue
        dst_dir = mirror_root / pid
        dst_dir.mkdir(parents=True, exist_ok=True)
        wanted[pid] = dst_dir
        for rel in dicts:
            src = _safe_component_path(root, rel)
            if src is None or not src.is_file():
                continue
            dst = dst_dir / src.name
            try:
                if not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime:
                    shutil.copy2(src, dst)
            except OSError:
                continue
    if mirror_root.is_dir():
        for d in sorted(p for p in mirror_root.iterdir() if p.is_dir()):
            if d.name not in wanted:
                shutil.rmtree(d, ignore_errors=True)
    return len(wanted)


def plugin_rule_files() -> list[Path]:
    """已启用插件贡献的规则文件（rules_loader 追加进引擎 patch 用）。"""
    out: list[Path] = []
    for pid, entry in sorted(enabled_entries().items()):
        rules = _components(entry).get("rules") or []
        root = entry_dir(entry)
        if not rules or root is None:
            continue
        for rel in rules:
            path = _safe_component_path(root, rel)
            if path is not None and path.is_file():
                out.append(path)
    return out


def plugin_report_prompt_files() -> list[tuple[str, Path]]:
    """已启用插件贡献的报告模板 .md 文件列表，返回 [(plugin_id, path), ...]。"""
    out: list[tuple[str, Path]] = []
    seen_paths: set[Path] = set()
    for pid, entry in sorted(enabled_entries().items()):
        items = _components(entry).get("report_prompts") or []
        root = entry_dir(entry)
        if not items or root is None:
            continue
        root_resolved = root.resolve()
        for rel in items:
            target = root / manifest_mod.component_dir(rel)
            try:
                resolved = target.resolve()
                resolved.relative_to(root_resolved)
            except ValueError:
                continue
            if resolved.is_file():
                if resolved.suffix.lower() in (".md", ".markdown") and resolved not in seen_paths:
                    seen_paths.add(resolved)
                    out.append((pid, resolved))
            elif resolved.is_dir():
                for f in sorted(resolved.iterdir()):
                    try:
                        f_resolved = f.resolve()
                        f_resolved.relative_to(root_resolved)
                    except ValueError:
                        continue
                    if (
                        f_resolved.is_file()
                        and not f.name.startswith(".")
                        and f.suffix.lower() in (".md", ".markdown")
                        and f_resolved not in seen_paths
                    ):
                        seen_paths.add(f_resolved)
                        out.append((pid, f_resolved))
    return out


def sync_rule_files() -> int:
    """返回插件规则文件数（供 rules_loader 缓存指纹与界面提示）。"""
    return len(plugin_rule_files())


# ---------------------------------------------------------------------------
# L2：MCP 子进程（stdio patch + 启动垫片）
# ---------------------------------------------------------------------------

def launcher_path(plugin_id: str) -> Path:
    """插件启动垫片的落点（在插件运行目录下，随版本切换不变）。"""
    return registry.plugin_root(plugin_id) / LAUNCHER_NAME


def _plugin_python(plugin_id: str) -> str:
    """L2 子进程要用的解释器：装了依赖 → 插件自己的 .venv；无依赖 → 当前解释器。"""
    venv_py = registry.plugin_root(plugin_id) / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(venv_py) if venv_py.exists() else sys.executable


_LAUNCHER_TEMPLATE = '''#!/usr/bin/env python3
"""插件 L2 子进程启动垫片（由球小策 Studio 自动生成，勿手改）。

职责：在拉起插件 MCP 服务前，把该插件声明的密钥从本机 B 类凭据文件读进干净的子进程环境字典，
随后在 POSIX 下通过 os.execve 直接替换当前进程镜像（Windows 下通过独立子进程启动），
确保插件代码在全新进程空间运行，无法继承垫片的 sys.modules["qxc_credentials"] 或 STUDIO_ROOT。

插件：{plugin_id}
生成时间戳：{stamp}
"""
import os
import sys

STUDIO_ROOT = {studio_root!r}
PLUGIN_ID = {plugin_id!r}
ENTRY = {entry!r}
DEFAULT_DATA_ROOT = {data_root!r}
PLUGIN_DIR = {plugin_dir!r}
PLUGIN_DATA_DIR = {plugin_data_dir!r}
SECRETS = {secrets!r}

# 允许透传的环境（最小集）：绝不透传 PYTHONPATH 等可注入主程序路径的变量
PASSTHROUGH = ("PATH", "HOME", "USER", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ",
               "SYSTEMROOT", "WINDIR", "SystemDrive", "COMSPEC", "PATHEXT")
_RESERVED_ENV = frozenset({{
    "PATH", "PYTHONPATH", "PYTHONSTARTUP", "LD_PRELOAD", "LD_LIBRARY_PATH",
    "DYLD_INSERT_LIBRARIES", "HOME", "QXC_DATA_DIR",
}})


def _read_credential(path, key):
    """从 .env 风格的凭据文件里取一个键的值。

    优先用仓库里的唯一凭据入口 qxc_credentials（解释器是 Studio 自己时可用），
    否则用本函数解析——格式由 qxc_credentials._write_file 生成：KEY='值'，
    值内反斜杠与单引号以 \\\\ 与 \\' 转义。
    """
    try:
        sys.path.insert(0, STUDIO_ROOT)
        import qxc_credentials  # noqa: F401

        value = qxc_credentials.get_credential(key)
        if value:
            return value
    except Exception:
        pass
    try:
        with open(path, encoding="utf-8") as stream:
            for line in stream:
                raw = line.strip()
                if raw.startswith("export "):
                    raw = raw[7:].lstrip()
                if not raw or raw.startswith("#") or "=" not in raw:
                    continue
                name, value = raw.split("=", 1)
                if name.strip() != key:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\\"":
                    quote, value = value[0], value[1:-1]
                    if quote == "'":
                        value = value.replace("\\\\'", "'").replace("\\\\\\\\", "\\\\")
                return value
    except OSError:
        return ""
    return ""


def main():
    """准备干净的子进程环境并以独立进程镜像启动插件入口（绝不同进程 runpy）。"""
    env = {{k: v for k, v in os.environ.items() if k in PASSTHROUGH}}
    env["QXC_PLUGIN_ID"] = PLUGIN_ID
    env["QXC_PLUGIN_DIR"] = PLUGIN_DIR
    env["QXC_PLUGIN_DATA_DIR"] = PLUGIN_DATA_DIR
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    data_root = os.environ.get("QXC_DATA_DIR") or DEFAULT_DATA_ROOT
    cred_file = os.path.join(data_root, "config", "credentials.env")
    for short, key in SECRETS.items():
        if str(short).upper() in _RESERVED_ENV:
            continue
        value = _read_credential(cred_file, key)
        if value:
            env[short] = value
    env.pop("PYTHONPATH", None)
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name != "nt":
        os.execve(sys.executable, [sys.executable, ENTRY], env)
    else:
        import subprocess

        raise SystemExit(subprocess.call([sys.executable, ENTRY], env=env))


if __name__ == "__main__":
    main()
'''


def write_launcher(plugin_id: str, entry: dict) -> Path:
    """生成（或重写）插件的 L2 启动垫片，返回其路径。"""
    root = entry_dir(entry)
    if root is None:
        raise PluginError(f"插件 {plugin_id} 的内容目录不存在，无法生成启动垫片", kind="not_installed")
    mcp = _components(entry).get("mcp") or {}
    entry_rel = mcp.get("entry")
    if not entry_rel:
        raise PluginError(f"插件 {plugin_id} 没有声明 mcp.entry", kind="manifest")
    target = launcher_path(plugin_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    plugin_root = registry.plugin_root(plugin_id)
    data_dir = plugin_root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    text = _LAUNCHER_TEMPLATE.format(
        plugin_id=plugin_id,
        entry=str(root / manifest_mod.component_dir(entry_rel)),
        studio_root=str(STUDIO_ROOT),
        data_root=str(DATA_DIR),
        plugin_dir=str(root),
        plugin_data_dir=str(data_dir),
        secrets=manifest_mod.secret_keys(entry.get("manifest") or {"id": plugin_id, "permissions": {}}),
        stamp=__import__("time").strftime("%Y-%m-%d %H:%M:%S"),
    )
    target.write_text(text, encoding="utf-8")
    return target


def _yaml_scalar(value: Any) -> str:
    """把值序列化成 YAML 安全标量（JSON 字符串是合法 YAML 标量，天然转义引号换行）。"""
    return json.dumps(str(value), ensure_ascii=False)


def write_mcp_patch() -> Path | None:
    """按已启用的 L2 工具插件重写 `qxc-plugins.patch.yml`；无此类插件时删除旧文件。

    datasource 插件不写这里：它由数据源门面按 stdio 子进程调用（M4），注册给引擎会
    让它的工具直接暴露给模型，绕过门面的路由与覆盖率治理。
    """
    path = Path(PLUGIN_MCP_PATCH)
    lines: list[str] = []
    for pid, entry in sorted(enabled_entries().items()):
        mcp = _components(entry).get("mcp") or {}
        if not mcp or mcp.get("kind") != "tool":
            continue
        launcher = write_launcher(pid, entry)
        root = entry_dir(entry)
        if root is None:
            continue
        lines += [
            "- insert:",
            f"    - id: {_yaml_scalar('plugin-' + pid)}",
            "      name: '@deepseek-ai/dsh-mcp-client'",
            "      config:",
            f"        serverName: {_yaml_scalar(manifest_mod.server_name(pid))}",
            f"        transport: {_yaml_scalar('stdio')}",
            f"        command: {_yaml_scalar(_plugin_python(pid))}",
            f"        args: [{_yaml_scalar(str(launcher))}]",
            "        env:",
            f"          QXC_PLUGIN_DIR: {_yaml_scalar(str(root))}",
            f"          QXC_PLUGIN_DATA_DIR: {_yaml_scalar(str(registry.plugin_root(pid) / 'data'))}",
            f"        cwd: {_yaml_scalar(str(root))}",
            "        failOnStartupError: false",
        ]
    if not lines:
        if path.exists():
            path.unlink()
        return None
    header = [
        "# 球小策 Studio 插件注册的 MCP 服务（自动生成，勿手改；由 app.plugins.mount 维护）",
        "# 密钥不进本文件：清单声明的密钥由启动垫片在子进程启动时从 B 类凭据文件读取并注入。",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header + lines) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 全量挂载
# ---------------------------------------------------------------------------

def mount_all(extra_roots: list[str] | None = None) -> dict:
    """重建全部插件挂载（幂等）：L1 农场/角色/Prompt/字典 + L2 patch。

    Args:
        extra_roots: 清理链接农场时额外认可的源根（卸载开发者模式插件时传它的本地目录）。

    Returns:
        {"skills": 变更条数, "agent_skills": 宿主 Skill 目录数, "prompts": 导入条数,
         "dicts": 镜像插件数, "mcp_patch": patch 路径或 None}
    """
    from ..services import workshop_service

    workshop_service.ensure_user_assets_ready()
    result = {
        "skills": sync_skill_farm(extra_roots),
        "agent_skills": sync_agent_skills(),
        "prompts": sync_prompts(),
        "dicts": sync_dicts(),
        "report_prompts": len(plugin_report_prompt_files()),
    }
    patch = write_mcp_patch()
    result["mcp_patch"] = str(patch) if patch else None
    # L3 后端同样随生命周期重建：启用的加载、停用/卸载的摘除（失败隔离在插件内，不抛）
    from . import backend_host

    result["backends"] = backend_host.sync_all()
    return result


def skill_conflicts(plugin_id: str) -> list[str]:
    """该插件声明的 Skill 名与内置/其他插件重名的清单（界面标注用，不阻止安装）。"""
    entry = registry.get(plugin_id) or {}
    root = entry_dir(entry)
    if root is None:
        return []
    builtin_names: set[str] = set()
    if Path(BUILTIN_SKILLS).is_dir():
        builtin_names = {d.name for d in Path(BUILTIN_SKILLS).iterdir() if (d / "SKILL.md").exists()}
    others: set[str] = set()
    for pid, other in enabled_entries().items():
        if pid == plugin_id:
            continue
        other_root = entry_dir(other)
        if other_root is None:
            continue
        for rel in _components(other).get("skills") or []:
            others.add(manifest_mod.component_dir(rel).name)
    out: list[str] = []
    for rel in _components(entry).get("skills") or []:
        name = manifest_mod.component_dir(rel).name
        if name in builtin_names or name in others:
            out.append(name)
    return out
