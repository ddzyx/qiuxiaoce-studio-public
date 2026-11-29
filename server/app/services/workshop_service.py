"""工坊域服务：Skill / Agent 角色资产、用户个人 Prompt CRUD。

资产落点（引擎官方扩展点，不做内核改动）——用户自建资产全部落数据根，内置资产只读：
- 内置 Skill：engine-assets/skills/<key>/SKILL.md（随发行版分发、运行时只读，代码不写）；
- 用户自建 Skill：<数据根>/user-assets/skills/<key>/SKILL.md（含 .qxc-user 标记）；
- 自定义 Agent 角色：<数据根>/user-assets/agents/<key>.md，另由程序生成宿主 Skill
  <数据根>/user-assets/skills/user-agents/SKILL.md（列出可读角色，供引擎发现）。
数据根即 config.DATA_DIR（随 QXC_DATA_DIR 迁移）。DSH_HOME/skills 链接农场逐项软链
内置、用户、商店三来源，引擎扫描行为不变（只认扫描根直接子项），新建推演即生效
（已打开的会话要重开）。

内置/用户资产保护：用户自建目录固定写入 .qxc-user 标记（「这是用户资产」的机器标识），
无标记的目录一律视为内置、拒绝改写/删除。数据目录本身不入库，故不再需要 .gitignore
拦截入库，但仍保留写入（内容 `*`）作为额外防线：万一数据根被放进仓库也不会误提交。
同名冲突：内置优先，用户同名资产不覆盖内置，工坊列表以 conflict=true 标注。
Prompt 存领域库 wb_prompts。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path

from .. import config as cfg
from ..config import ASSETS_DIR, USER_AGENTS_DIR, USER_ASSETS_DIR, USER_SKILLS_DIR, WORKSPACE_DIR
from ..db import db

logger = logging.getLogger("qxc.workshop")

# 内置 Skill 扫描根（只读，随版本发布）
BUILTIN_SKILLS_DIR = ASSETS_DIR / "skills"

# 用户自建标记与「本地私有」gitignore：两者随用户目录一起创建
MARKER_NAME = ".qxc-user"
GITIGNORE_NAME = ".gitignore"
GITIGNORE_BODY = "# 工坊自建资产（本机私有，永不提交）\n*\n"

# 自定义 Agent 的宿主 Skill 目录名（固定，避免用户误改）
USER_AGENTS_SKILL = "user-agents"
ROLES_DIRNAME = "roles"

# key 既是目录名也是引擎侧的 skill 名：必须满足运行时硬校验
# `SKILL_NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/`（runtime 会拒绝不合规的名字且静默跳过该 skill，
# 并把 frontmatter 的 name 当作文件路径去解析 —— 所以 name 必须与目录名一致）。
ENGINE_SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_KEY_LEN = 40
MAX_SKILL_BYTES = 64 * 1024
MAX_ROLE_BYTES = 32 * 1024

# 引擎主 Agent（工作台注入的编排角色，非文件资产）
BUILTIN_AGENTS = [
    {
        "key": "orchestrator",
        "name": "主编排者",
        "source": "内置（工作台注入）",
        "desc": "接收研究目标后自主拆解：判断数据源（球小策库/用户材料）、委派子 Agent、汇总把关交付。",
        "editable": False,
    },
]

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


class WorkshopError(Exception):
    """工坊资产操作错误（面向用户可读；kind 供路由层选错误码，不改判定逻辑）。

    Attributes:
        kind: 失败类别，取值 name / field / missing / exists / builtin / reserved——
            路由据此映射到 WORKSHOP_NAME_INVALID 等稳定错误码，避免所有失败都变 400。
    """

    def __init__(self, message: str, kind: str = "field"):
        super().__init__(message)
        self.kind = kind


def _check_key(key: str, what: str = "名称") -> str:
    """校验 key（目录名/文件名），与引擎的 kebab-case 语法完全一致。

    Raises:
        WorkshopError: 格式不合法。
    """
    key = (key or "").strip()
    if len(key) > MAX_KEY_LEN or not ENGINE_SKILL_NAME_RE.match(key):
        raise WorkshopError(
            f"{what}只能用小写字母、数字与单个连字符（如 my-research，1-{MAX_KEY_LEN} 位）",
            kind="name",
        )
    return key


def _one_line(value: str, what: str, required: bool = True) -> str:
    """校验单行文本字段（frontmatter 值含换行会把格式写坏）。

    Raises:
        WorkshopError: 必填缺失或含换行。
    """
    text = (value or "").strip()
    if required and not text:
        raise WorkshopError(f"{what}不能为空", kind="field")
    if "\n" in text or "\r" in text:
        raise WorkshopError(f"{what}不能包含换行", kind="field")
    return text


def _write_private_marker(directory: Path) -> None:
    """给用户自建目录打上标记 + 本地私有 gitignore（幂等）。"""
    (directory / MARKER_NAME).write_text("qxc-workshop-user-asset\n", encoding="utf-8")
    (directory / GITIGNORE_NAME).write_text(GITIGNORE_BODY, encoding="utf-8")


def _is_user_asset(directory: Path) -> bool:
    """用户自建资产判定（有标记文件才算，内置资产与手写目录一律只读）。"""
    return (directory / MARKER_NAME).exists()


def _require_user_asset(directory: Path, what: str) -> None:
    """要求目标为用户自建资产，否则拒绝改写。

    Raises:
        WorkshopError: 目标不存在或属内置资产。
    """
    if not directory.is_dir():
        raise WorkshopError(f"{what}不存在", kind="missing")
    if not _is_user_asset(directory):
        raise WorkshopError(f"{what}是内置资产，工作台不提供改写；请新建一个自定义资产", kind="builtin")


# ---------------------------------------------------------------------------
# 用户资产根：目录就绪 + 旧布局一次性迁移
# ---------------------------------------------------------------------------

def ensure_user_dirs() -> None:
    """确保用户资产目录存在（幂等，只建目录不写内容）。"""
    USER_SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    USER_AGENTS_DIR.mkdir(parents=True, exist_ok=True)


def migrate_legacy_user_assets() -> dict:
    """把 engine-assets/skills 下的用户自建资产一次性迁到数据根 user-assets/（幂等）。

    迁移对象（旧布局 → 新布局）：
    - 带 .qxc-user 标记的 Skill 目录 → <数据根>/user-assets/skills/<key>/；
    - user-agents/roles/*.md（用户自建角色）→ <数据根>/user-assets/agents/<key>.md；
    - user-agents 宿主目录本身（程序生成的空宿主）→ 直接删除，运行时按新落点重建。
    原位置内容一律删除（开发期不做向后兼容读取）；目标已存在时跳过并告警，
    不覆盖、不合并，重复执行只做检查。

    Returns:
        {"skills": [迁移的 Skill key], "agents": [迁移的角色 key], "host_removed": bool}
        全部为空表示没有旧布局，属于正常状态（新装机 / 已迁移过）。
    """
    moved_skills: list[str] = []
    moved_agents: list[str] = []
    host_removed = False
    legacy_root = BUILTIN_SKILLS_DIR
    if not legacy_root.is_dir():
        ensure_user_dirs()
        return {"skills": moved_skills, "agents": moved_agents, "host_removed": host_removed}

    # 1) 旧宿主目录里的用户角色：roles/<key>.md → user-assets/agents/<key>.md
    legacy_host = legacy_root / USER_AGENTS_SKILL
    if legacy_host.is_dir():
        legacy_roles = legacy_host / ROLES_DIRNAME
        if legacy_roles.is_dir():
            for f in sorted(legacy_roles.glob("*.md")):
                dest = USER_AGENTS_DIR / f.name
                if dest.exists():
                    logger.warning("用户角色迁移跳过（新位置已存在同名角色）：%s", dest)
                    continue
                try:
                    USER_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(f), str(dest))
                except OSError as e:
                    logger.error("用户角色迁移失败：%s → %s（%s）", f, dest, e)
                    continue
                moved_agents.append(f.stem)

    # 2) 旧宿主目录本体：程序生成的宿主 Skill，删掉后按新落点重建。
    #    只动带用户标记的目录——没有标记说明不是工坊创建的，留给人工处理。
    if legacy_host.is_dir() and _is_user_asset(legacy_host):
        try:
            shutil.rmtree(legacy_host)
            host_removed = True
        except OSError as e:
            logger.error("旧宿主目录删除失败（引擎里会缺 user-agents Skill）：%s（%s）", legacy_host, e)

    # 3) 其余带标记的 Skill 目录：整目录搬到用户数据根
    for d in sorted(legacy_root.iterdir()):
        if not d.is_dir() or d.name == USER_AGENTS_SKILL or not _is_user_asset(d):
            continue
        dest = USER_SKILLS_DIR / d.name
        if dest.exists():
            logger.warning("用户 Skill 迁移跳过（新位置已存在同名目录）：%s", dest)
            continue
        try:
            USER_SKILLS_DIR.mkdir(parents=True, exist_ok=True)
            shutil.move(str(d), str(dest))
        except OSError as e:
            logger.error("用户 Skill 迁移失败：%s → %s（%s）", d, dest, e)
            continue
        moved_skills.append(d.name)

    ensure_user_dirs()
    if moved_skills or moved_agents or host_removed:
        # 首次启动的可见反馈：日志框架未配置 handler 时也能在控制台看到结果
        logger.info(
            "用户自建资产已迁移到 %s：Skill %d 个、角色 %d 个（旧 host 目录%s）",
            USER_ASSETS_DIR, len(moved_skills), len(moved_agents),
            "已删除" if host_removed else "不存在",
        )
        print(
            f"[用户资产迁移] 已把 {len(moved_skills)} 个自建 Skill、{len(moved_agents)} 个自建角色"
            f"从 engine-assets/skills 移到 {USER_ASSETS_DIR}"
            f"（Skill：{', '.join(moved_skills) or '无'}；角色：{', '.join(moved_agents) or '无'}）",
            flush=True,
        )
    # 宿主 Skill 按新落点重建（角色索引要指向工作区镜像路径）
    _refresh_user_agents_index()
    return {"skills": moved_skills, "agents": moved_agents, "host_removed": host_removed}


_MIGRATION_DONE = False


def ensure_user_assets_ready() -> None:
    """进程内只做一次：建用户资产目录 + 迁移旧布局（幂等，失败不阻塞调用方）。

    调用点：plugins.mount.mount_all（插件挂载时的链接农场重建）、
    dsh_runner._ensure_asset_links（引擎实例准备）、以及工坊各读写入口。任何一处先触发都会完成迁移，因此首次启动/首次访问
    工坊都不会看到旧布局。
    """
    global _MIGRATION_DONE
    if _MIGRATION_DONE:
        return
    _MIGRATION_DONE = True
    try:
        migrate_legacy_user_assets()
    except Exception:  # noqa: BLE001
        logger.exception("用户资产迁移失败（旧布局资产可能未迁移，工作台会照常运行）")
        ensure_user_dirs()


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 SKILL.md frontmatter，返回 (字段, 正文)。"""
    m = _FM_RE.match(text)
    if not m:
        return {}, text
    fields: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    return fields, text[m.end():]


def _skill_dirs(root: Path, *, skip_user_marked: bool) -> list[Path]:
    """列出某个来源根下的 Skill 目录（必须是含 SKILL.md 的直接子项，引擎只认这一层）。

    Args:
        root: 扫描根（内置 engine-assets/skills 或用户 user-assets/skills）。
        skip_user_marked: True 时跳过带 .qxc-user 标记的目录——内置来源下出现带标记的
            目录说明是迁移残留，属用户资产，不能当内置（否则会被误判只读并与数据根重复）。

    Returns:
        按目录名排序的目录列表；根不存在时返回空列表（新装机的正常状态）。
    """
    if not root.is_dir():
        return []
    out: list[Path] = []
    for d in sorted(root.iterdir()):
        try:
            if not d.is_dir() or not (d / "SKILL.md").exists():
                continue
            if skip_user_marked and _is_user_asset(d):
                continue
        except OSError:
            continue
        out.append(d)
    return out


def _disabled_sets() -> tuple[set[str], set[str]]:
    """容错读取已停用的 Skill 与 Agent 集合（避免循环导入与未初始化库报错）。"""
    try:
        from . import asset_routing_service

        return asset_routing_service.disabled_skills(), asset_routing_service.disabled_agents()
    except Exception:  # noqa: BLE001
        return set(), set()


def _override_helpers():
    """容错引入本地覆写辅助函数（避免循环导入）。"""
    try:
        from . import asset_override_service

        return asset_override_service
    except Exception:  # noqa: BLE001
        return None


def list_skills() -> list[dict]:
    """扫描已装 Skill：内置 engine-assets/skills（本地覆写优先）+ 用户 <数据根>/user-assets/skills。

    每项字段与旧版一致（key/name/description/when_to_use/user/editable/reserved/roles），
    另加 conflict、enabled、toggleable、customized。
    """
    ensure_user_assets_ready()
    off_skills, _ = _disabled_sets()
    ov_svc = _override_helpers()
    builtin = _skill_dirs(BUILTIN_SKILLS_DIR, skip_user_marked=True)
    user = _skill_dirs(USER_SKILLS_DIR, skip_user_marked=False)
    builtin_keys = {d.name for d in builtin}
    user_keys = {d.name for d in user}
    out: list[dict] = []
    for d, is_builtin in [(d, True) for d in builtin] + [(d, False) for d in user]:
        ov_dir = ov_svc.skill_override_dir(d.name) if (is_builtin and ov_svc) else None
        skill_md = (ov_dir / "SKILL.md") if ov_dir else (d / "SKILL.md")
        try:
            fields, raw_body = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
        except OSError:
            continue
        title, _body = _split_title(raw_body)
        user_asset = _is_user_asset(d)
        reserved = d.name == USER_AGENTS_SKILL
        out.append(
            {
                "key": d.name,
                "name": title or fields.get("name", d.name),
                "description": fields.get("description", ""),
                "when_to_use": fields.get("whenToUse", ""),
                "user": user_asset,
                # 宿主 Skill 由「Agent 角色」面板间接维护，不在此处改写/删除
                "editable": user_asset and not reserved,
                "reserved": reserved,
                "enabled": True if reserved else (d.name not in off_skills),
                "toggleable": not reserved,
                "customized": ov_dir is not None,
                "roles": len(list((d / ROLES_DIRNAME).glob("*.md"))) if (d / ROLES_DIRNAME).is_dir() else 0,
                # 同名冲突：内置优先，用户资产不覆盖内置（列表如实标注，不静默丢弃）
                "conflict": (d.name in user_keys) if is_builtin else (d.name in builtin_keys),
            }
        )
    return out


def _plain_inline(text: str) -> str:
    """去掉行内 Markdown 强调标记，供纯文本渲染的列表字段使用。

    角色档案正文里的 `**加粗**` 在工作台是纯文本展示（非 Markdown 渲染），
    不去掉就会把星号原样显示给用户（2026-10-05 GUI 目视发现）。
    """
    return re.sub(r"\*\*|__|`", "", text).strip()


def _role_row(
    skill_name: str,
    f: Path,
    editable: bool,
    off_agents: set[str],
    *,
    customized: bool = False,
) -> dict:
    """把一份角色档案整理成列表行（显示名取首个标题行，摘要取首段正文）。"""
    try:
        text = f.read_text(encoding="utf-8")
    except OSError:
        text = ""
    title = ""
    for line in text.splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip()
            break
    body_lines = [ln for ln in text.splitlines()[1:] if ln.strip()]
    role_key = f"{skill_name}/{f.stem}"
    return {
        "key": role_key,
        "name": title.replace("角色：", "") or f.stem,
        "source": f"Skill：{skill_name}",
        "desc": _plain_inline(body_lines[0])[:120] if body_lines else "",
        "editable": editable,
        "enabled": role_key not in off_agents,
        "toggleable": True,
        "customized": customized,
    }


def list_agents() -> list[dict]:
    """Agent 角色清单：内置主编排者 + 各 Skill 目录下 roles/*.md（内置支持本地覆写）+ 用户自建角色。"""
    ensure_user_assets_ready()
    _, off_agents = _disabled_sets()
    ov_svc = _override_helpers()
    agents = [{**a, "enabled": True, "toggleable": False, "customized": False} for a in BUILTIN_AGENTS]
    for root, skip_user_marked in ((BUILTIN_SKILLS_DIR, True), (USER_SKILLS_DIR, False)):
        for skill_dir in _skill_dirs(root, skip_user_marked=skip_user_marked):
            roles_dir = skill_dir / ROLES_DIRNAME
            if not roles_dir.is_dir():
                continue
            editable = _is_user_asset(skill_dir)
            for f in sorted(roles_dir.glob("*.md")):
                role_key = f"{skill_dir.name}/{f.stem}"
                ov_file = ov_svc.agent_override_file(role_key) if (not editable and ov_svc) else None
                agents.append(
                    _role_row(
                        skill_dir.name,
                        ov_file or f,
                        editable,
                        off_agents,
                        customized=ov_file is not None,
                    )
                )
    if USER_AGENTS_DIR.is_dir():
        for f in sorted(USER_AGENTS_DIR.glob("*.md")):
            agents.append(_role_row(USER_AGENTS_SKILL, f, True, off_agents, customized=False))
    return agents


def read_skill_content(key: str) -> dict | None:
    """只读读取指定 Skill 的展示名与正文（本地覆写优先，供资产路由组装提示词使用）。"""
    key = (key or "").strip()
    if not key or len(key) > MAX_KEY_LEN or not ENGINE_SKILL_NAME_RE.match(key):
        return None
    skill_dir = _resolve_skill_dir(key)
    if skill_dir is None:
        return None
    ov_svc = _override_helpers()
    if ov_svc and not _is_user_asset(skill_dir):
        ov_dir = ov_svc.skill_override_dir(key)
        if ov_dir is not None:
            skill_dir = ov_dir
    try:
        fields, raw_body = _parse_frontmatter((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
    except OSError:
        return None
    title, body = _split_title(raw_body)
    return {
        "key": key,
        "name": title or fields.get("name", key),
        "description": fields.get("description", ""),
        "body": body,
    }


def read_agent_content(key: str) -> dict | None:
    """只读读取指定 Agent 角色（形如 `<skill>/<role>`）的显示名与全文（本地覆写优先）。"""
    key = (key or "").strip()
    if "/" not in key:
        return None
    skill_name, role_name = key.split("/", 1)
    if (
        len(skill_name) > MAX_KEY_LEN
        or len(role_name) > MAX_KEY_LEN
        or not ENGINE_SKILL_NAME_RE.match(skill_name)
        or not ENGINE_SKILL_NAME_RE.match(role_name)
    ):
        return None
    if skill_name == USER_AGENTS_SKILL:
        path = _role_file(role_name)
    else:
        skill_dir = _resolve_skill_dir(skill_name)
        if skill_dir is None:
            return None
        path = skill_dir / ROLES_DIRNAME / f"{role_name}.md"
        ov_svc = _override_helpers()
        if ov_svc and not _is_user_asset(skill_dir):
            ov_file = ov_svc.agent_override_file(key)
            if ov_file is not None:
                path = ov_file
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    lines = text.splitlines()
    title = lines[0].lstrip("#").strip().replace("角色：", "") if lines else role_name
    return {
        "key": key,
        "name": title or role_name,
        "body": text.strip(),
    }


def list_rules() -> list[dict]:
    """内置全局规则清单：文件名 + 首个 H1 标题 + 正文（支持本地覆写）+ 注入状态。"""
    from ..engine.rules_loader import RULES_DIR, injection_status

    out: list[dict] = []
    if not RULES_DIR.is_dir():
        return out
    status = injection_status()
    ov_svc = _override_helpers()
    for f in sorted(RULES_DIR.glob("*.md")):
        ov_file = ov_svc.rule_override_file(f.name) if ov_svc else None
        try:
            text = (ov_file or f).read_text(encoding="utf-8")
        except OSError:
            continue
        title, body = _split_title(text)
        out.append(
            {
                "key": f.stem,
                "name": title or f.stem,
                "body": body,
                "file": f.name,
                "customized": ov_file is not None,
                "injection": status,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Skill 资产 CRUD（内置 engine-assets/skills/<key>/；用户 <数据根>/user-assets/skills/<key>/）
# ---------------------------------------------------------------------------

def _resolve_skill_dir(key: str) -> Path | None:
    """按「内置优先」解析 Skill 目录：内置存在就返回内置（用户同名资产不生效、不可改）。

    Args:
        key: 已校验过的 kebab 名称（同时是目录名与引擎侧 skill 名）。

    Returns:
        含 SKILL.md 的目录；两个来源都没有时返回 None。
    """
    for root, skip_user_marked in ((BUILTIN_SKILLS_DIR, True), (USER_SKILLS_DIR, False)):
        d = root / key
        try:
            if d.is_dir() and (d / "SKILL.md").exists() and not (skip_user_marked and _is_user_asset(d)):
                return d
        except OSError:
            continue
    return None


def _require_editable_skill(key: str) -> Path:
    """解析并要求 Skill 可改写（用户自建）；内置 Skill 一律只读。

    Raises:
        WorkshopError: 不存在（missing）或属内置资产（builtin）。
    """
    target = _resolve_skill_dir(key)
    if target is None:
        raise WorkshopError(f"Skill「{key}」不存在", kind="missing")
    _require_user_asset(target, f"Skill「{key}」")
    return target

def _skill_md(key: str, description: str, when_to_use: str, title: str, body: str) -> str:
    """拼装 SKILL.md 文本（frontmatter 由结构化字段生成，保证格式永远合法）。

    frontmatter 的 name 必须是 key（引擎用它当 skill 名与文件路径解析），
    面向用户的显示名放正文首个 H1 —— 引擎不认中文 skill 名，写进去会被静默跳过。
    """
    lines = ["---", f"name: {key}", f"description: {description}"]
    if when_to_use:
        lines.append(f"whenToUse: {when_to_use}")
    lines.append("---")
    return "\n".join(lines) + f"\n\n# {title}\n\n{body.strip()}\n"


def _split_title(text: str) -> tuple[str, str]:
    """拆出正文首个 H1 作为显示名，返回 (显示名, 去掉该行的正文)。"""
    body = text.lstrip("\n")
    if body.startswith("# "):
        first, _, rest = body.partition("\n")
        return first[2:].strip(), rest.strip()
    return "", body.strip()


def get_skill(key: str) -> dict:
    """Skill 详情（含正文，供编辑器回填）。

    Raises:
        WorkshopError: key 非法或 Skill 不存在。
    """
    key = _check_key(key, "Skill 名称")
    skill_dir = _resolve_skill_dir(key)
    if skill_dir is None:
        raise WorkshopError(f"Skill「{key}」不存在", kind="missing")
    skill_md = skill_dir / "SKILL.md"
    fields, raw_body = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
    title, body = _split_title(raw_body)
    user_asset = _is_user_asset(skill_dir)
    return {
        "key": key,
        "name": title or fields.get("name", key),
        "description": fields.get("description", ""),
        "when_to_use": fields.get("whenToUse", ""),
        "body": body,
        "user": user_asset,
        "editable": user_asset,
    }


def create_skill(key: str, name: str, description: str, when_to_use: str, body: str) -> dict:
    """新建自定义 Skill（写入用户资产根 <数据根>/user-assets/skills/<key>/，引擎经链接农场发现）。

    Raises:
        WorkshopError: key 非法/重名（含与内置同名）/保留名，或字段校验失败。
    """
    ensure_user_assets_ready()
    key = _check_key(key, "Skill 名称")
    if key == USER_AGENTS_SKILL:
        raise WorkshopError(f"「{USER_AGENTS_SKILL}」是工作台保留目录，请换一个名称", kind="reserved")
    if (BUILTIN_SKILLS_DIR / key).is_dir():
        raise WorkshopError(
            f"Skill「{key}」与内置 Skill 同名（内置优先，自建同名不会生效），请换一个名称", kind="exists")
    target = USER_SKILLS_DIR / key
    if target.exists():
        raise WorkshopError(f"Skill「{key}」已存在，请换名称或改为编辑", kind="exists")
    name = _one_line(name, "显示名称")
    description = _one_line(description, "触发说明")
    when_to_use = _one_line(when_to_use, "何时使用", required=False)
    if not (body or "").strip():
        raise WorkshopError("Skill 正文不能为空（正文是引擎加载的指令内容）", kind="field")
    text = _skill_md(key, description, when_to_use, name, body.lstrip("# ").strip() if body.startswith("# ") else body)
    if len(text.encode("utf-8")) > MAX_SKILL_BYTES:
        raise WorkshopError(f"Skill 内容超过 {MAX_SKILL_BYTES // 1024}KB 上限", kind="field")

    target.mkdir(parents=True)
    (target / "SKILL.md").write_text(text, encoding="utf-8")
    _write_private_marker(target)
    return get_skill(key)


def _forbid_reserved(key: str) -> None:
    """宿主 Skill 不允许在 Skill 面板直接改写/删除（其角色由 Agent 面板维护）。

    Raises:
        WorkshopError: key 为保留目录。
    """
    if key == USER_AGENTS_SKILL:
        raise WorkshopError(
            f"「{USER_AGENTS_SKILL}」是自定义角色的宿主目录，请在「Agent 角色」页里增删角色",
            kind="reserved",
        )


def update_skill(key: str, name: str, description: str, when_to_use: str, body: str) -> dict:
    """编辑自定义 Skill（内置 Skill 拒绝改写）。

    Raises:
        WorkshopError: 目标非自建资产或字段校验失败。
    """
    key = _check_key(key, "Skill 名称")
    _forbid_reserved(key)
    target = _require_editable_skill(key)
    name = _one_line(name, "显示名称")
    description = _one_line(description, "触发说明")
    when_to_use = _one_line(when_to_use, "何时使用", required=False)
    if not (body or "").strip():
        raise WorkshopError("Skill 正文不能为空（正文是引擎加载的指令内容）", kind="field")
    text = _skill_md(key, description, when_to_use, name, body.lstrip("# ").strip() if body.startswith("# ") else body)
    if len(text.encode("utf-8")) > MAX_SKILL_BYTES:
        raise WorkshopError(f"Skill 内容超过 {MAX_SKILL_BYTES // 1024}KB 上限", kind="field")
    (target / "SKILL.md").write_text(text, encoding="utf-8")
    return get_skill(key)


def delete_skill(key: str) -> bool:
    """删除自定义 Skill（整个目录；内置与宿主 Skill 拒绝删除）。

    Raises:
        WorkshopError: 目标非自建资产。
    """
    key = _check_key(key, "Skill 名称")
    _forbid_reserved(key)
    target = _require_editable_skill(key)
    shutil.rmtree(target)
    return True


# ---------------------------------------------------------------------------
# 自定义 Agent 角色档案 CRUD
# （<数据根>/user-assets/agents/<key>.md；宿主 Skill 由程序生成在
#   <数据根>/user-assets/skills/user-agents/SKILL.md，主 Agent 用 read 工具读工作区镜像）
# ---------------------------------------------------------------------------

def _user_agents_dir() -> Path:
    """自定义角色宿主 Skill 目录（数据根下，运行时生成，引擎经链接农场发现）。"""
    return USER_SKILLS_DIR / USER_AGENTS_SKILL


def _role_file(key: str) -> Path:
    """自定义角色档案路径（数据根 user-assets/agents/<key>.md）。"""
    return USER_AGENTS_DIR / f"{key}.md"


def _list_user_roles() -> list[tuple[str, str]]:
    """列出 (key, 显示名)：读 data/user-assets/agents/*.md 首行标题。"""
    out: list[tuple[str, str]] = []
    if not USER_AGENTS_DIR.is_dir():
        return out
    for f in sorted(USER_AGENTS_DIR.glob("*.md")):
        title = ""
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                title = line.lstrip("#").strip().replace("角色：", "")
                break
        out.append((f.stem, title or f.stem))
    return out


def _refresh_user_agents_index() -> None:
    """重写宿主 SKILL.md（data/user-assets/skills/user-agents/）：让主 Agent 知道有哪些自制角色。

    宿主 Skill 是程序生成的，不是用户手写资产：它只负责把「有哪些角色档案、对应工作区
    镜像路径」告诉主 Agent，因此每次角色增删改都按当前角色文件重写一遍（幂等）。
    """
    target = _user_agents_dir()
    target.mkdir(parents=True, exist_ok=True)
    if not _is_user_asset(target):
        _write_private_marker(target)
    roles = _list_user_roles()
    if roles:
        # 引擎 read 只解析工作区相对路径，skill 目录不可达；角色档案由 dsh_runner
        # 镜像到工作区 agent-roles/<skill>/ 下，索引必须指镜像路径（与内置角色一致）
        table = "\n".join(f"| {name} | `agent-roles/user-agents/{key}.md` |" for key, name in roles)
        listing = (
            "## 可用自定义角色\n\n"
            "| 角色 | 档案文件 |\n|---|---|\n" + table + "\n\n"
            "需要其中之一时：用 read 工具读取对应档案，把档案全文与具体任务一起写进子 Agent 的 prompt 再用 "
            "`subagent` 委派。委派是异步的：子 Agent 完成后，它的交付会自动送回给你并唤起你继续——"
            "委派后结束本回合等交付即可，不要轮询；拿到交付后把子 Agent 的结论（含其要求的固定格式）转交给用户。"
        )
    else:
        listing = "## 可用自定义角色\n\n（当前没有——用户可在工作台「工坊 · Agent 角色」里创建）"
    body = (
        "本目录由球小策工作台「工坊」面板维护，存放用户自定义的子 Agent 角色分工。\n\n"
        + listing
    )
    (target / "SKILL.md").write_text(
        _skill_md(
            USER_AGENTS_SKILL,
            "用户自定义的子 Agent 角色档案（工作台工坊面板维护）。需要按用户自定义分工研究时读这里。",
            "用户明确要求用某个自定义角色（如「用我的XX角色」），或内置角色都不适合当前研究分工时。",
            "用户自建 Agent 角色档案",
            body,
        ),
        encoding="utf-8",
    )


def _sync_role_mirror(key: str, deleted: bool = False) -> None:
    """把单个自建角色的变更即时同步到工作区镜像（不等待新会话）。

    镜像准备只在新 holder 构造时触发，编辑后已有会话继续读旧镜像；
    这里在增删改后直接同步单个文件，让改动立即对后续 run 可见。
    已打开会话仍需重开（实例级缓存，见工坊页提示）。
    """
    from ..engine.dsh_runner import AGENT_ROLES_DIRNAME

    mirror = WORKSPACE_DIR / AGENT_ROLES_DIRNAME / USER_AGENTS_SKILL / f"{key}.md"
    if deleted:
        mirror.unlink(missing_ok=True)
        return
    src = _role_file(key)
    if src.exists():
        try:
            mirror.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, mirror)
        except OSError:
            pass  # 镜像失败不阻塞工坊操作，下次新会话准备时兜底


def get_agent(key: str) -> dict:
    """自定义 Agent 详情（含角色正文）。

    Raises:
        WorkshopError: key 非法或角色不存在。
    """
    ensure_user_assets_ready()
    key = _check_key(key, "角色名称")
    path = _role_file(key)
    if not path.exists():
        raise WorkshopError(f"自定义角色「{key}」不存在", kind="missing")
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    title = lines[0].lstrip("#").strip().replace("角色：", "") if lines else key
    body = "\n".join(lines[1:]).strip()
    return {"key": key, "name": title or key, "body": body, "editable": True}


def create_agent(key: str, name: str, body: str) -> dict:
    """新建自定义 Agent 角色档案。

    Raises:
        WorkshopError: key 非法/重名，或字段校验失败。
    """
    ensure_user_assets_ready()
    key = _check_key(key, "角色名称")
    path = _role_file(key)
    if path.exists():
        raise WorkshopError(f"自定义角色「{key}」已存在，请改名或改为编辑", kind="exists")
    name = _one_line(name, "角色显示名")
    if not (body or "").strip():
        raise WorkshopError("角色档案正文不能为空（正文是该角色被注入子 Agent 的分工说明）", kind="field")
    if len(body.encode("utf-8")) > MAX_ROLE_BYTES:
        raise WorkshopError(f"角色档案超过 {MAX_ROLE_BYTES // 1024}KB 上限", kind="field")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# 角色：{name}\n\n{body.strip()}\n", encoding="utf-8")
    _refresh_user_agents_index()
    _sync_role_mirror(key)
    return get_agent(key)


def update_agent(key: str, name: str, body: str) -> dict:
    """编辑自定义 Agent 角色档案。

    Raises:
        WorkshopError: 角色不存在或字段校验失败。
    """
    ensure_user_assets_ready()
    key = _check_key(key, "角色名称")
    path = _role_file(key)
    if not path.exists():
        raise WorkshopError(f"自定义角色「{key}」不存在", kind="missing")
    name = _one_line(name, "角色显示名")
    if not (body or "").strip():
        raise WorkshopError("角色档案正文不能为空", kind="field")
    if len(body.encode("utf-8")) > MAX_ROLE_BYTES:
        raise WorkshopError(f"角色档案超过 {MAX_ROLE_BYTES // 1024}KB 上限", kind="field")
    path.write_text(f"# 角色：{name}\n\n{body.strip()}\n", encoding="utf-8")
    _refresh_user_agents_index()
    _sync_role_mirror(key)
    return get_agent(key)


def delete_agent(key: str) -> bool:
    """删除自定义 Agent 角色档案。

    Raises:
        WorkshopError: 角色不存在。
    """
    ensure_user_assets_ready()
    key = _check_key(key, "角色名称")
    path = _role_file(key)
    if not path.exists():
        raise WorkshopError(f"自定义角色「{key}」不存在", kind="missing")
    path.unlink()
    _refresh_user_agents_index()
    _sync_role_mirror(key, deleted=True)
    return True


# ---------------------------------------------------------------------------
# 个人 Prompt CRUD
# ---------------------------------------------------------------------------

def _row_to_prompt(r, ov_map: dict | None = None) -> dict:
    source = r["source"] or "user"
    bkey = r["builtin_key"]
    ov = ov_map.get(str(bkey)) if (ov_map and source == "builtin" and bkey) else None
    return {
        "id": r["id"],
        "name": (ov.get("name") if ov else None) or r["name"],
        "content": (ov.get("content") if ov else None) if ov else r["content"],
        "source": source,
        "builtin_key": bkey,
        "editable": source != "builtin",
        "customized": ov is not None,
        "created_at": r["created_at"],
        "updated_at": (ov.get("updated_at") if ov else None) or r["updated_at"],
    }


def list_prompts() -> list[dict]:
    """Prompt 列表：内置快捷指令在前（按种子序，支持本地覆写），用户自建按更新时间倒序。

    分组键单一表达式：内置 = "0-<key>"，用户恒为 "1"——用户行即使异常携带
    builtin_key 也不会混进内置组。
    """
    ov_svc = _override_helpers()
    ov_map = ov_svc.prompt_overrides_map() if ov_svc else {}
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM wb_prompts"
            " ORDER BY CASE WHEN source = 'builtin' THEN '0-' || builtin_key ELSE '1' END,"
            " updated_at DESC"
        ).fetchall()
    return [_row_to_prompt(r, ov_map) for r in rows]


def create_prompt(name: str, content: str, source: str = "user") -> dict:
    """新建 Prompt；source 供插件导入时打来源标记（plugin:<插件id>），便于停用/卸载回收。"""
    now = int(time.time())
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO wb_prompts (name, content, source, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (name, content, source or "user", now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM wb_prompts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_prompt(row)


def _require_user_prompt(row, what: str) -> None:
    """内置快捷指令只读（与内置 Skill 同一保护口径）。"""
    if row is not None and (row["source"] or "user") == "builtin":
        raise WorkshopError(f"{what}是内置快捷指令，不支持编辑或删除；可以新建一个自己的 Prompt", kind="builtin")


def update_prompt(pid: int, name: str, content: str) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM wb_prompts WHERE id = ?", (pid,)).fetchone()
        _require_user_prompt(row, f"Prompt「{row['name']}」" if row else "Prompt")
        conn.execute(
            "UPDATE wb_prompts SET name = ?, content = ?, updated_at = ? WHERE id = ?",
            (name, content, int(time.time()), pid),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM wb_prompts WHERE id = ?", (pid,)).fetchone()
    return _row_to_prompt(row) if row else None


def delete_prompt(pid: int) -> bool:
    with db() as conn:
        row = conn.execute("SELECT * FROM wb_prompts WHERE id = ?", (pid,)).fetchone()
        _require_user_prompt(row, f"Prompt「{row['name']}」" if row else "Prompt")
        cur = conn.execute("DELETE FROM wb_prompts WHERE id = ?", (pid,))
        conn.commit()
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# 工坊自建资产：打包为 L1 插件包 / 下载 / 提交商店
# ---------------------------------------------------------------------------

_PACK_FILENAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*-\d+\.\d+\.\d+\.zip$")
_BANNED_PACK_WORDS = ("盘口", "赔率", "庄家", "稳胆", "必中", "包赚")
_SKIP_PACK_NAMES = {".qxc-user", ".gitignore", ".DS_Store", "__pycache__"}
_AUDIT_TEXT_MAX_BYTES = 512 * 1024


def _workshop_exports_dir() -> Path:
    """工坊本地打包产物目录（动态读取 cfg.DATA_DIR 以兼容测试隔离）。"""
    return Path(cfg.DATA_DIR) / "exports" / "workshop"


def _dedup_list(items: list | None) -> list:
    """保序去重并忽略空字符串。"""
    out: list = []
    seen: set[str] = set()
    for raw in items or []:
        if raw is None:
            continue
        s = str(raw).strip()
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(raw if isinstance(raw, int) else s)
    return out


def _validate_pack_meta(
    plugin_id: str,
    name: str,
    version: str,
    description: str,
    author_name: str,
    license_spdx: str,
) -> dict[str, str]:
    """校验插件基础元信息并规范化。"""
    from ..plugins import manifest as plugin_manifest

    pid = (plugin_id or "").strip()
    if not pid or not (2 <= len(pid) <= 64) or not plugin_manifest.ID_RE.match(pid):
        raise WorkshopError(
            "插件 ID 必须为 2-64 位小写字母、数字与单个连字符（如 my-football-pack）",
            kind="name",
        )
    cname = (name or "").strip()
    if not cname or len(cname) > 64 or "\n" in cname or "\r" in cname:
        raise WorkshopError("插件名称不能为空、不超过 64 字且不能换行", kind="field")
    ver = (version or "0.1.0").strip() or "0.1.0"
    if not plugin_manifest.VERSION_RE.match(ver):
        raise WorkshopError("插件版本号必须为三段数字 X.Y.Z（如 0.1.0）", kind="field")
    desc = (description or "").strip()
    if not desc or len(desc) > 300 or "\n" in desc or "\r" in desc:
        raise WorkshopError("插件简介不能为空、不超过 300 字且不能换行", kind="field")
    author = (author_name or "").strip() or "本地开发者"
    if len(author) > 64 or "\n" in author or "\r" in author:
        raise WorkshopError("作者名称不能超过 64 字且不能换行", kind="field")
    spdx = (license_spdx or "").strip() or "MIT"
    if len(spdx) > 32 or "\n" in spdx or "\r" in spdx:
        raise WorkshopError("开源协议标识（license_spdx）不合法", kind="field")
    return {
        "id": pid,
        "name": cname,
        "version": ver,
        "description": desc,
        "author_name": author,
        "license_spdx": spdx,
    }


def _copy_skill_tree_clean(src: Path, dst: Path, skill_key: str) -> None:
    """递归复制用户 Skill 目录进打包暂存区，排除本地标记并拦截符号链接。"""
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(src.iterdir()):
        if item.name in _SKIP_PACK_NAMES:
            continue
        if item.is_symlink():
            raise WorkshopError(f"Skill「{skill_key}」内包含符号链接（{item.name}），禁止打包", kind="field")
        target = dst / item.name
        if item.is_dir():
            _copy_skill_tree_clean(item, target, skill_key)
        elif item.is_file():
            shutil.copy2(item, target)


def _stage_user_assets(
    staging: Path,
    meta: dict[str, str],
    *,
    skills: list[str] | None = None,
    agents: list[str] | None = None,
    rules: list[str] | None = None,
    prompts: list[int | str] | None = None,
    report_prompts: list[str] | None = None,
) -> dict:
    """把选定的用户自建资产收集进临时插件目录并写出合规 qxc-plugin.json。"""
    skill_keys = _dedup_list(skills)
    agent_keys = _dedup_list(agents)
    rule_keys = _dedup_list(rules)
    prompt_ids = _dedup_list(prompts)
    report_keys = _dedup_list(report_prompts)
    if not (skill_keys or agent_keys or rule_keys or prompt_ids or report_keys):
        raise WorkshopError(
            "至少选择一项本地资产（Skill / Agent 角色 / 规则 / Prompt / 报告模板）才能打包",
            kind="field",
        )

    user_skills_dir = Path(cfg.USER_SKILLS_DIR)
    user_agents_dir = Path(cfg.USER_AGENTS_DIR)
    user_assets_dir = Path(cfg.USER_ASSETS_DIR)
    builtin_assets_dir = Path(cfg.ASSETS_DIR)
    builtin_skills_dir = builtin_assets_dir / "skills"

    staging.mkdir(parents=True, exist_ok=True)
    components: dict[str, list[str]] = {}

    if skill_keys:
        rel_skills: list[str] = []
        for raw_key in skill_keys:
            key = _check_key(str(raw_key), "Skill 标识")
            if key == USER_AGENTS_SKILL:
                raise WorkshopError("user-agents 是工作台保留宿主目录，不能作为 Skill 打包", kind="reserved")
            src_dir = user_skills_dir / key
            if src_dir.is_dir() and _is_user_asset(src_dir) and (src_dir / "SKILL.md").is_file():
                _copy_skill_tree_clean(src_dir, staging / "skills" / key, key)
                rel_skills.append(f"skills/{key}")
            elif (builtin_skills_dir / key).is_dir():
                raise WorkshopError(f"Skill「{key}」是内置只读资产，不能直接打包发布", kind="builtin")
            else:
                raise WorkshopError(f"用户自建 Skill「{key}」不存在", kind="missing")
        components["skills"] = rel_skills

    if agent_keys:
        rel_agents: list[str] = []
        seen_agent: set[str] = set()
        for raw_key in agent_keys:
            raw = str(raw_key).strip()
            if raw == "orchestrator":
                raise WorkshopError("主编排者（orchestrator）是内置角色，不能打包", kind="builtin")
            short = raw[len(f"{USER_AGENTS_SKILL}/"):] if raw.startswith(f"{USER_AGENTS_SKILL}/") else raw
            if "/" in short or "\\" in short:
                raise WorkshopError(f"角色「{raw}」不是用户自建角色，不能打包", kind="builtin")
            key = _check_key(short, "角色标识")
            if key in seen_agent:
                continue
            seen_agent.add(key)
            src_file = user_agents_dir / f"{key}.md"
            if not src_file.is_file():
                raise WorkshopError(f"自定义角色「{key}」不存在", kind="missing")
            dst = staging / "agents" / f"{key}.md"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst)
            rel_agents.append(f"agents/{key}.md")
        components["agents"] = rel_agents

    if rule_keys:
        rel_rules: list[str] = []
        seen_rule: set[str] = set()
        user_rules_dir = user_assets_dir / "rules"
        builtin_rules_dir = builtin_assets_dir / "rules"
        for raw_key in rule_keys:
            stem = str(raw_key).strip()
            if stem.endswith(".md"):
                stem = stem[:-3]
            key = _check_key(stem, "规则标识")
            if key in seen_rule:
                continue
            seen_rule.add(key)
            src_file = user_rules_dir / f"{key}.md"
            if src_file.is_file():
                dst = staging / "rules" / f"{key}.md"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst)
                rel_rules.append(f"rules/{key}.md")
            elif (builtin_rules_dir / f"{key}.md").is_file():
                raise WorkshopError(f"规则「{key}」是内置只读规则，不能直接打包发布", kind="builtin")
            else:
                raise WorkshopError(f"本地自建规则「{key}」不存在", kind="missing")
        components["rules"] = rel_rules

    if prompt_ids:
        rel_prompts: list[str] = []
        seen_pid: set[int] = set()
        with db() as conn:
            for raw_pid in prompt_ids:
                try:
                    pid = int(raw_pid)
                except (TypeError, ValueError) as e:
                    raise WorkshopError(f"Prompt ID 无效：{raw_pid}", kind="field") from e
                if pid in seen_pid:
                    continue
                seen_pid.add(pid)
                row = conn.execute("SELECT * FROM wb_prompts WHERE id = ?", (pid,)).fetchone()
                if row is None:
                    raise WorkshopError(f"Prompt（id {pid}）不存在", kind="missing")
                if (row["source"] or "user") == "builtin":
                    raise WorkshopError(f"Prompt「{row['name']}」是内置快捷指令，不能打包", kind="builtin")
                content = str(row["content"] or "")
                if not content.strip():
                    raise WorkshopError(f"Prompt「{row['name']}」正文为空，不能打包进插件", kind="field")
                dst = staging / "prompts" / f"prompt-{pid}.json"
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(
                    json.dumps({"name": row["name"], "content": content}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                rel_prompts.append(f"prompts/prompt-{pid}.json")
        components["prompts"] = rel_prompts

    if report_keys:
        rel_reports: list[str] = []
        seen_report: set[str] = set()
        user_reports_dir = user_assets_dir / "report-prompts"
        builtin_reports_dir = builtin_assets_dir / "report-prompts"
        for raw_key in report_keys:
            stem = str(raw_key).strip()
            if stem.endswith(".md"):
                stem = stem[:-3]
            if not stem or len(stem) > 64 or not ENGINE_SKILL_NAME_RE.match(stem):
                raise WorkshopError(
                    "报告模板 key 必须为 1-64 位小写字母、数字与单个连字符",
                    kind="name",
                )
            if stem in seen_report:
                continue
            seen_report.add(stem)
            src_file = user_reports_dir / f"{stem}.md"
            if src_file.is_file():
                dst = staging / "report-prompts" / f"{stem}.md"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst)
                rel_reports.append(f"report-prompts/{stem}.md")
            elif (builtin_reports_dir / f"{stem}.md").is_file():
                raise WorkshopError(f"报告模板「{stem}」是内置只读模板，不能直接打包发布", kind="builtin")
            else:
                raise WorkshopError(f"用户自建报告模板「{stem}」不存在", kind="missing")
        components["report_prompts"] = rel_reports

    manifest = {
        "manifest_version": 2,
        "id": meta["id"],
        "name": meta["name"],
        "version": meta["version"],
        "author": {"name": meta["author_name"], "account_id": None},
        "description": meta["description"],
        "license": {"type": "free", "spdx": meta["license_spdx"], "price": None},
        "studio": {"min": "0.2.0", "max": None},
        "components": components,
        "permissions": {
            "network_hosts": [],
            "filesystem": None,
            "secrets": [],
            "notes": "工坊自建 L1 纯文本资产包：不联网、不执行任何代码。",
        },
    }
    (staging / "qxc-plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def _audit_staged_package(staging: Path, manifest: dict, zip_bytes: bytes) -> dict:
    """本地合规自检：扫描打包产物里的疑似凭据、本机机密值与站点红线禁用词。"""
    from ..plugins import manifest as plugin_manifest
    from . import credential_guard

    secrets = [s for s in credential_guard._secret_values() if len(s) >= 8]
    texts: list[str] = [json.dumps(manifest, ensure_ascii=False)]
    for path in sorted(staging.rglob("*")):
        if not path.is_file() or path.stat().st_size > _AUDIT_TEXT_MAX_BYTES:
            continue
        try:
            texts.append(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
    combined = "\n".join(texts)

    if any(pat.search(combined) for pat in credential_guard._PATTERNS):
        raise WorkshopError(
            "待打包内容命中高置信密钥特征，打包已阻止；请移除敏感内容后再试",
            kind="rejected",
        )
    for raw in secrets:
        if raw in combined or json.dumps(raw)[1:-1] in combined:
            raise WorkshopError(
                "待打包内容包含本机凭据，打包已阻止；请移除敏感信息后再试",
                kind="rejected",
            )
    for word in _BANNED_PACK_WORDS:
        if word in combined:
            raise WorkshopError(
                f"待打包内容命中站点红线禁用词（{word}），请修改后再打包",
                kind="rejected",
            )

    return {
        "passed": True,
        "level": plugin_manifest.level(manifest),
        "warnings": [],
        "checks": [
            {"rule": "manifest", "passed": True, "detail": "qxc-plugin.json v2 清单与组件文件校验通过"},
            {"rule": "secrets", "passed": True, "detail": "高置信密钥与本机凭据零命中"},
            {"rule": "wording", "passed": True, "detail": "站点合规措辞检查零命中"},
            {"rule": "size", "passed": True, "detail": f"压缩包体积 {len(zip_bytes)} 字节（未超 20MB 上限）"},
        ],
    }


def pack_plugin(
    *,
    plugin_id: str,
    name: str,
    version: str = "0.1.0",
    description: str,
    author_name: str = "",
    license_spdx: str = "MIT",
    skills: list[str] | None = None,
    agents: list[str] | None = None,
    rules: list[str] | None = None,
    prompts: list[int | str] | None = None,
    report_prompts: list[str] | None = None,
) -> dict:
    """将选定本地自建资产组装为合规 L1 插件包，完成合规审计并落盘到数据根 exports/workshop。

    Args:
        plugin_id/name/version/description/author_name/license_spdx: 插件元信息。
        skills/agents/rules/prompts/report_prompts: 选定的本地自建资产标识清单。
    Returns:
        {filename, download_url, size_bytes, manifest, audit}（不含本机路径与凭据）。
    Raises:
        WorkshopError: 命名不合规、未选资产、内置只读、资产缺失或合规自检不通过。
        StoreError: store_service.pack_dir 清单/安全/体积校验失败。
    """
    from . import store_service

    meta = _validate_pack_meta(plugin_id, name, version, description, author_name, license_spdx)
    with tempfile.TemporaryDirectory(prefix="qxc_workshop_pack_") as tmp:
        staging = Path(tmp) / meta["id"]
        _stage_user_assets(
            staging,
            meta,
            skills=skills,
            agents=agents,
            rules=rules,
            prompts=prompts,
            report_prompts=report_prompts,
        )
        try:
            zip_bytes, manifest = store_service.pack_dir(staging)
        except store_service.StoreError as exc:
            if exc.kind == "unsafe" and ("凭据" in str(exc) or "密钥" in str(exc)):
                raise WorkshopError(str(exc), kind="rejected") from exc
            raise
        audit = _audit_staged_package(staging, manifest, zip_bytes)

    filename = f"{manifest['id']}-{manifest['version']}.zip"
    if not _PACK_FILENAME_RE.match(filename):
        raise WorkshopError(f"生成的打包文件名不合规：{filename}", kind="name")

    exports = _workshop_exports_dir()
    exports.mkdir(parents=True, exist_ok=True)
    target = exports / filename
    tmp_out = exports / f".{filename}.{int(time.time() * 1000)}.tmp"
    tmp_out.write_bytes(zip_bytes)
    tmp_out.replace(target)

    return {
        "filename": filename,
        "download_url": f"/api/workshop/pack-plugin/download/{filename}",
        "size_bytes": len(zip_bytes),
        "manifest": manifest,
        "audit": audit,
    }


def packed_plugin_file(filename: str) -> Path:
    """按安全文件名解析 exports/workshop 下的已打包 zip 文件路径（防路径穿越）。"""
    fname = (filename or "").strip()
    if not _PACK_FILENAME_RE.match(fname):
        raise WorkshopError(f"打包文件名不合法：{fname}", kind="name")
    exports = _workshop_exports_dir().resolve()
    target = (exports / fname).resolve()
    if target.parent != exports:
        raise WorkshopError(f"打包文件名不合法：{fname}", kind="name")
    if not target.is_file():
        raise WorkshopError(f"打包文件不存在或未生成：{fname}", kind="missing")
    return target


async def submit_plugin(
    *,
    plugin_id: str,
    name: str,
    version: str = "0.1.0",
    description: str,
    author_name: str = "",
    license_spdx: str = "MIT",
    category: str = "other",
    summary: str = "",
    skills: list[str] | None = None,
    agents: list[str] | None = None,
    rules: list[str] | None = None,
    prompts: list[int | str] | None = None,
    report_prompts: list[str] | None = None,
) -> dict:
    """将选定本地自建资产打包、本地合规审计并提交到 Studio 云商店审核。

    Args:
        plugin_id..license_spdx: 同 pack_plugin。
        category: 云商店展示分类（默认 other）。
        summary: 商店简介（留空回退为 description）。
    Returns:
        云端受理结果字典，附带本次生成的 manifest。
    Raises:
        WorkshopError: 本地资产/元信息/合规自检不通过。
        StoreError: 未登录、云端驳回/冲突或云服务不可达。
    """
    from . import store_service

    meta = _validate_pack_meta(plugin_id, name, version, description, author_name, license_spdx)
    cat = (category or "other").strip() or "other"
    if len(cat) > 32 or "\n" in cat or "\r" in cat:
        raise WorkshopError("插件分类不合法（最多 32 字且不能换行）", kind="field")
    sum_text = (summary or meta["description"]).strip()
    if len(sum_text) > 300 or "\n" in sum_text or "\r" in sum_text:
        raise WorkshopError("商店简介不能超过 300 字且不能换行", kind="field")

    with tempfile.TemporaryDirectory(prefix="qxc_workshop_submit_") as tmp:
        staging = Path(tmp) / meta["id"]
        _stage_user_assets(
            staging,
            meta,
            skills=skills,
            agents=agents,
            rules=rules,
            prompts=prompts,
            report_prompts=report_prompts,
        )
        try:
            zip_bytes, manifest = store_service.pack_dir(staging)
        except store_service.StoreError as exc:
            if exc.kind == "unsafe" and ("凭据" in str(exc) or "密钥" in str(exc)):
                raise WorkshopError(str(exc), kind="rejected") from exc
            raise
        _audit_staged_package(staging, manifest, zip_bytes)
        res = await store_service.submit(str(staging), category=cat, summary=sum_text)

    if isinstance(res, dict):
        return {**res, "manifest": manifest}
    return {"result": res, "manifest": manifest}
