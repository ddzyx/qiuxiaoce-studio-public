"""内置资产本地覆写层（不改 engine-assets/ 原件，全部修改落入数据根 user-assets/overrides/）。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 为内置 Skill、内置 Agent 角色、内置规则、内置报告模板与内置快捷 Prompt 提供统一的「查看详情 / 本地保存覆写 / 一键恢复默认」能力；
2. 保持 `engine-assets/` 运行时只读，绝不污染开源仓库文件或破坏现有内置只读契约端点；
3. 覆写变更后自动触发技能链接农场、工作区角色镜像、规则派生 patch 缓存清理，保证立即生效。
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .. import config as cfg
from . import report_prompts_service, settings_service, workshop_service
from .workshop_service import WorkshopError

KEY_PROMPT_OVERRIDES = "prompt_builtin_overrides"
_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.md$")
_MAX_SKILL_BODY = 65536
_MAX_AGENT_BODY = 32768
_MAX_RULE_BODY = 32768


def overrides_root() -> Path:
    """本地覆写根目录（<数据根>/user-assets/overrides）。"""
    return Path(cfg.USER_ASSETS_DIR) / "overrides"


def _skills_override_root() -> Path:
    return overrides_root() / "skills"


def _agents_override_root() -> Path:
    return overrides_root() / "agents"


def _rules_override_root() -> Path:
    return overrides_root() / "rules"


def _report_override_root() -> Path:
    return overrides_root() / "report-prompts"


def _safe_load_prompt_overrides() -> dict[str, dict[str, Any]]:
    """容错读取内置快捷 Prompt 本地覆写映射。"""
    try:
        raw = settings_service.get_workbench_settings().get(KEY_PROMPT_OVERRIDES)
    except Exception:  # noqa: BLE001
        return {}
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {
                str(k): v
                for k, v in parsed.items()
                if isinstance(k, str) and isinstance(v, dict)
            }
    except (json.JSONDecodeError, TypeError):
        pass
    return {}


def prompt_overrides_map() -> dict[str, dict[str, Any]]:
    """返回内置快捷 Prompt 覆写字典（按 builtin_key 索引）。"""
    return _safe_load_prompt_overrides()


def skill_override_dir(key: str) -> Path | None:
    """若存在针对指定内置 Skill 的本地覆写目录，返回该目录路径，否则返回 None。"""
    k = (key or "").strip()
    if not k or "/" in k or "\\" in k or ".." in k:
        return None
    d = _skills_override_root() / k
    try:
        if d.is_dir() and (d / "SKILL.md").is_file():
            return d
    except OSError:
        return None
    return None


def agent_override_file(role_key: str) -> Path | None:
    """若存在针对指定内置 Agent 角色（`<skill>/<role>`）的本地覆写文件，返回路径。"""
    rk = (role_key or "").strip()
    if "/" not in rk:
        return None
    s_name, r_name = rk.split("/", 1)
    if not s_name or not r_name or ".." in s_name or ".." in r_name:
        return None
    f = _agents_override_root() / s_name / f"{r_name}.md"
    try:
        return f if f.is_file() else None
    except OSError:
        return None


def rule_override_file(filename: str) -> Path | None:
    """若存在针对指定内置规则文件名的本地覆写文件，返回路径。"""
    fn = (filename or "").strip()
    if not fn or not _FILENAME_RE.match(fn) or ".." in fn:
        return None
    f = _rules_override_root() / fn
    try:
        return f if f.is_file() else None
    except OSError:
        return None


def report_template_override_file(key: str) -> Path | None:
    """若存在针对指定内置报告模板 key 的本地覆写文件，返回路径。"""
    k = (key or "").strip()
    if not k or "/" in k or "\\" in k or ".." in k:
        return None
    f = _report_override_root() / f"{k}.md"
    try:
        return f if f.is_file() else None
    except OSError:
        return None


def _sync_skill_and_agent_mounts() -> None:
    """同步技能链接农场与工作区角色镜像。"""
    try:
        from ..plugins import mount as plugins_mount

        plugins_mount.sync_skill_farm()
    except Exception:  # noqa: BLE001
        pass
    try:
        from ..engine import dsh_runner

        dsh_runner._ensure_asset_links()
    except Exception:  # noqa: BLE001
        pass


def _invalidate_rules_cache() -> None:
    """清理 rules_loader 指纹缓存，确保下次新建推演立即重算派生 patch。"""
    try:
        from ..engine import rules_loader

        rules_loader._CACHE["key"] = None
    except Exception:  # noqa: BLE001
        pass


def _resolve_rule_file(key_or_file: str) -> Path:
    """将规则 key（如 01-expression 或 01-expression.md）解析为内置规则原件路径。"""
    from ..engine.rules_loader import RULES_DIR

    raw = (key_or_file or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        raise WorkshopError("规则标识格式不合法", kind="name")
    filename = raw if raw.endswith(".md") else f"{raw}.md"
    if not _FILENAME_RE.match(filename):
        raise WorkshopError("规则文件名格式不合法", kind="name")
    src = RULES_DIR / filename
    if not src.is_file():
        raise WorkshopError(f"内置规则「{raw}」不存在", kind="missing")
    return src


def _resolve_prompt_row(key: str) -> dict[str, Any]:
    """按 builtin_key 或数字 id 查找内置快捷 Prompt 原始库记录。"""
    from ..db import db

    k = (key or "").strip()
    if not k:
        raise WorkshopError("Prompt 标识不能为空", kind="field")
    with db() as conn:
        if k.isdigit():
            row = conn.execute("SELECT * FROM wb_prompts WHERE id = ?", (int(k),)).fetchone()
        else:
            row = conn.execute("SELECT * FROM wb_prompts WHERE builtin_key = ?", (k,)).fetchone()
    if row is None:
        raise WorkshopError(f"快捷 Prompt「{k}」不存在", kind="missing")
    return dict(row)


def get_asset_detail(kind: str, key: str) -> dict[str, Any]:
    """统一读取任意内置或自建资产的完整编辑详情（含是否已本地覆写标记）。"""
    kind_norm = (kind or "").strip().lower()
    key_norm = (key or "").strip()

    if kind_norm == "skill":
        checked = workshop_service._check_key(key_norm, "Skill 名称")
        if checked == workshop_service.USER_AGENTS_SKILL:
            raise WorkshopError(f"「{checked}」是系统保留宿主目录，不能直接编辑", kind="reserved")
        ov_dir = skill_override_dir(checked)
        builtin_dir = workshop_service.BUILTIN_SKILLS_DIR / checked
        is_builtin = builtin_dir.is_dir() and (builtin_dir / "SKILL.md").is_file() and not workshop_service._is_user_asset(builtin_dir)
        if not is_builtin:
            detail = workshop_service.get_skill(checked)
            return {**detail, "kind": "skill", "is_builtin": False, "customized": False}
        src_file = (ov_dir / "SKILL.md") if ov_dir else (builtin_dir / "SKILL.md")
        fields, raw_body = workshop_service._parse_frontmatter(src_file.read_text(encoding="utf-8"))
        title, body = workshop_service._split_title(raw_body)
        return {
            "kind": "skill",
            "key": checked,
            "name": title or fields.get("name", checked),
            "description": fields.get("description", ""),
            "when_to_use": fields.get("whenToUse", ""),
            "body": body,
            "is_builtin": True,
            "customized": ov_dir is not None,
        }

    if kind_norm == "agent":
        if key_norm == "orchestrator":
            raise WorkshopError("内置主编排者不支持编辑", kind="reserved")
        if "/" not in key_norm:
            raise WorkshopError("角色标识格式应为 <skill>/<role>", kind="name")
        s_name, r_name = key_norm.split("/", 1)
        s_name = workshop_service._check_key(s_name, "Skill 名称")
        r_name = workshop_service._check_key(r_name, "角色名称")
        full_key = f"{s_name}/{r_name}"
        if s_name == workshop_service.USER_AGENTS_SKILL:
            detail = workshop_service.get_agent(r_name)
            return {
                "kind": "agent",
                "key": full_key,
                "name": detail["name"],
                "body": detail["body"],
                "is_builtin": False,
                "customized": False,
            }
        builtin_file = workshop_service.BUILTIN_SKILLS_DIR / s_name / workshop_service.ROLES_DIRNAME / f"{r_name}.md"
        if not builtin_file.is_file():
            # 回退查用户自建 Skill 下的角色文件
            user_file = workshop_service.USER_SKILLS_DIR / s_name / workshop_service.ROLES_DIRNAME / f"{r_name}.md"
            if not user_file.is_file():
                raise WorkshopError(f"Agent 角色「{full_key}」不存在", kind="missing")
            text = user_file.read_text(encoding="utf-8")
            lines = text.splitlines()
            title = lines[0].lstrip("#").strip().replace("角色：", "") if lines else r_name
            return {
                "kind": "agent",
                "key": full_key,
                "name": title or r_name,
                "body": "\n".join(lines[1:]).strip(),
                "is_builtin": False,
                "customized": False,
            }
        ov_file = agent_override_file(full_key)
        text = (ov_file or builtin_file).read_text(encoding="utf-8")
        lines = text.splitlines()
        title = lines[0].lstrip("#").strip().replace("角色：", "") if lines else r_name
        return {
            "kind": "agent",
            "key": full_key,
            "name": title or r_name,
            "body": "\n".join(lines[1:]).strip(),
            "is_builtin": True,
            "customized": ov_file is not None,
        }

    if kind_norm == "rule":
        orig = _resolve_rule_file(key_norm)
        ov_file = rule_override_file(orig.name)
        text = (ov_file or orig).read_text(encoding="utf-8")
        title, body = workshop_service._split_title(text)
        return {
            "kind": "rule",
            "key": orig.stem,
            "file": orig.name,
            "name": title or orig.stem,
            "body": body,
            "is_builtin": True,
            "customized": ov_file is not None,
        }

    if kind_norm == "report_template":
        checked = report_prompts_service.validate_key(key_norm)
        tpl = report_prompts_service.get_template(checked)
        if tpl is None:
            raise WorkshopError(f"报告模板「{checked}」不存在", kind="missing")
        is_builtin = report_prompts_service.is_builtin(checked)
        ov_file = report_template_override_file(checked)
        return {
            "kind": "report_template",
            "key": checked,
            "title": tpl.get("title") or checked,
            "description": tpl.get("description") or "",
            "needs_pack": bool(tpl.get("needs_pack")),
            "pack_kind": tpl.get("pack_kind") or "prematch",
            "body": tpl.get("body") or "",
            "is_builtin": is_builtin,
            "customized": bool(is_builtin and ov_file is not None),
        }

    if kind_norm == "prompt":
        row = _resolve_prompt_row(key_norm)
        bkey = row.get("builtin_key")
        is_builtin = row.get("source") == "builtin" and bool(bkey)
        ov_map = _safe_load_prompt_overrides()
        ov = ov_map.get(str(bkey)) if is_builtin else None
        return {
            "kind": "prompt",
            "id": row["id"],
            "key": str(bkey or row["id"]),
            "builtin_key": bkey,
            "name": (ov.get("name") if ov else row["name"]) or "",
            "content": (ov.get("content") if ov else row["content"]) or "",
            "is_builtin": is_builtin,
            "customized": ov is not None,
        }

    raise WorkshopError("不支持的资产类型（仅支持 skill / agent / rule / report_template / prompt）", kind="field")


def save_override(kind: str, key: str, payload: dict[str, Any]) -> dict[str, Any]:
    """保存对内置资产的本地覆写（或兼容更新用户自建资产）。"""
    kind_norm = (kind or "").strip().lower()
    key_norm = (key or "").strip()

    if kind_norm == "skill":
        checked = workshop_service._check_key(key_norm, "Skill 名称")
        if checked == workshop_service.USER_AGENTS_SKILL:
            raise WorkshopError(f"「{checked}」是系统保留宿主目录，不能编辑", kind="reserved")
        name = workshop_service._one_line(str(payload.get("name") or ""), "显示名称")
        desc = workshop_service._one_line(str(payload.get("description") or ""), "触发说明")
        when = workshop_service._one_line(str(payload.get("when_to_use") or ""), "何时使用", required=False)
        body = str(payload.get("body") or "").strip()
        if not body or len(body) > _MAX_SKILL_BODY:
            raise WorkshopError("Skill 正文不能为空且不得超过 64KB", kind="field")

        builtin_dir = workshop_service.BUILTIN_SKILLS_DIR / checked
        is_builtin = builtin_dir.is_dir() and (builtin_dir / "SKILL.md").is_file() and not workshop_service._is_user_asset(builtin_dir)
        if not is_builtin:
            workshop_service.update_skill(checked, name, desc, when, body)
            return get_asset_detail("skill", checked)

        dst_dir = _skills_override_root() / checked
        dst_dir.mkdir(parents=True, exist_ok=True)
        # 若内置 Skill 带 roles/ 子目录，保留并同步角色文件以便链接农场单点挂载完整可用
        roles_src = builtin_dir / workshop_service.ROLES_DIRNAME
        roles_dst = dst_dir / workshop_service.ROLES_DIRNAME
        if roles_src.is_dir():
            roles_dst.mkdir(parents=True, exist_ok=True)
            for f in roles_src.glob("*.md"):
                target = roles_dst / f.name
                if not target.exists():
                    shutil.copy2(f, target)
        (dst_dir / "SKILL.md").write_text(
            workshop_service._skill_md(checked, desc, when, name, body),
            encoding="utf-8",
        )
        _sync_skill_and_agent_mounts()
        return get_asset_detail("skill", checked)

    if kind_norm == "agent":
        if key_norm == "orchestrator":
            raise WorkshopError("内置主编排者不支持编辑", kind="reserved")
        if "/" not in key_norm:
            raise WorkshopError("角色标识格式应为 <skill>/<role>", kind="name")
        s_name, r_name = key_norm.split("/", 1)
        s_name = workshop_service._check_key(s_name, "Skill 名称")
        r_name = workshop_service._check_key(r_name, "角色名称")
        full_key = f"{s_name}/{r_name}"
        name = workshop_service._one_line(str(payload.get("name") or ""), "角色显示名")
        body = str(payload.get("body") or "").strip()
        if not body or len(body) > _MAX_AGENT_BODY:
            raise WorkshopError("角色档案不能为空且不得超过 32KB", kind="field")

        if s_name == workshop_service.USER_AGENTS_SKILL:
            workshop_service.update_agent(r_name, name, body)
            return get_asset_detail("agent", full_key)

        builtin_file = workshop_service.BUILTIN_SKILLS_DIR / s_name / workshop_service.ROLES_DIRNAME / f"{r_name}.md"
        if not builtin_file.is_file():
            user_file = workshop_service.USER_SKILLS_DIR / s_name / workshop_service.ROLES_DIRNAME / f"{r_name}.md"
            if not user_file.is_file():
                raise WorkshopError(f"Agent 角色「{full_key}」不存在", kind="missing")
            user_file.write_text(f"# 角色：{name}\n\n{body}\n", encoding="utf-8")
            _sync_skill_and_agent_mounts()
            return get_asset_detail("agent", full_key)

        dst = _agents_override_root() / s_name / f"{r_name}.md"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(f"# 角色：{name}\n\n{body}\n", encoding="utf-8")
        _sync_skill_and_agent_mounts()
        return get_asset_detail("agent", full_key)

    if kind_norm == "rule":
        orig = _resolve_rule_file(key_norm)
        name = workshop_service._one_line(str(payload.get("name") or ""), "规则标题")
        body = str(payload.get("body") or "").strip()
        if not body or len(body) > _MAX_RULE_BODY:
            raise WorkshopError("规则正文不能为空且不得超过 32KB", kind="field")
        dst = _rules_override_root() / orig.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(f"# {name}\n\n{body}\n", encoding="utf-8")
        _invalidate_rules_cache()
        return get_asset_detail("rule", orig.stem)

    if kind_norm == "report_template":
        checked = report_prompts_service.validate_key(key_norm)
        title = workshop_service._one_line(str(payload.get("title") or payload.get("name") or checked), "模板名称")
        desc = workshop_service._one_line(str(payload.get("description") or ""), "适用场景简述", required=False)
        needs_pack = bool(payload.get("needs_pack", True))
        pack_kind = str(payload.get("pack_kind") or "prematch").strip().lower()
        if pack_kind not in report_prompts_service.PACK_KINDS:
            raise WorkshopError(f"pack_kind 只能是 {' / '.join(report_prompts_service.PACK_KINDS)}", kind="field")
        try:
            body = report_prompts_service.validate_body(str(payload.get("body") or ""))
        except report_prompts_service.ReportTemplateError as exc:
            raise WorkshopError(str(exc), kind="field") from exc

        if not report_prompts_service.is_builtin(checked):
            try:
                report_prompts_service.save_user_template(
                    checked, body, title=title, description=desc, needs_pack=needs_pack, pack_kind=pack_kind
                )
            except report_prompts_service.ReportTemplateError as exc:
                raise WorkshopError(str(exc), kind="field") from exc
            return get_asset_detail("report_template", checked)

        safe_title = " ".join(str(title).replace("\r", " ").replace("\n", " ").split()) or checked
        safe_desc = " ".join(str(desc).replace("\r", " ").replace("\n", " ").split())
        dst = _report_override_root() / f"{checked}.md"
        dst.parent.mkdir(parents=True, exist_ok=True)
        head = [
            "---",
            f"name: {checked}",
            f"title: {safe_title}",
            f"description: {safe_desc}",
            f"needs_pack: {'true' if needs_pack else 'false'}",
            f"pack_kind: {pack_kind}",
            "---",
            "",
        ]
        dst.write_text("\n".join(head) + body + "\n", encoding="utf-8")
        return get_asset_detail("report_template", checked)

    if kind_norm == "prompt":
        row = _resolve_prompt_row(key_norm)
        name = workshop_service._one_line(str(payload.get("name") or ""), "快捷指令名称")
        content = str(payload.get("content") or payload.get("body") or "").strip()
        if not content:
            raise WorkshopError("Prompt 正文不能为空", kind="field")
        if row.get("source") != "builtin" or not row.get("builtin_key"):
            workshop_service.update_prompt(int(row["id"]), name, content)
            return get_asset_detail("prompt", str(row["id"]))
        bkey = str(row["builtin_key"])
        ov_map = _safe_load_prompt_overrides()
        ov_map[bkey] = {"name": name, "content": content, "updated_at": int(time.time())}
        settings_service.set_internal_settings(
            {KEY_PROMPT_OVERRIDES: json.dumps(ov_map, ensure_ascii=False)}
        )
        return get_asset_detail("prompt", bkey)

    raise WorkshopError("不支持的资产类型", kind="field")


def reset_override(kind: str, key: str) -> dict[str, Any]:
    """删除本地覆写，一键恢复内置默认值。"""
    kind_norm = (kind or "").strip().lower()
    key_norm = (key or "").strip()

    if kind_norm == "skill":
        checked = workshop_service._check_key(key_norm, "Skill 名称")
        ov_dir = _skills_override_root() / checked
        if ov_dir.is_dir():
            shutil.rmtree(ov_dir, ignore_errors=True)
        _sync_skill_and_agent_mounts()
        return get_asset_detail("skill", checked)

    if kind_norm == "agent":
        if "/" not in key_norm:
            raise WorkshopError("角色标识格式应为 <skill>/<role>", kind="name")
        s_name, r_name = key_norm.split("/", 1)
        s_name = workshop_service._check_key(s_name, "Skill 名称")
        r_name = workshop_service._check_key(r_name, "角色名称")
        full_key = f"{s_name}/{r_name}"
        ov_file = _agents_override_root() / s_name / f"{r_name}.md"
        if ov_file.is_file():
            ov_file.unlink()
        _sync_skill_and_agent_mounts()
        return get_asset_detail("agent", full_key)

    if kind_norm == "rule":
        orig = _resolve_rule_file(key_norm)
        ov_file = _rules_override_root() / orig.name
        if ov_file.is_file():
            ov_file.unlink()
        _invalidate_rules_cache()
        return get_asset_detail("rule", orig.stem)

    if kind_norm == "report_template":
        checked = report_prompts_service.validate_key(key_norm)
        ov_file = _report_override_root() / f"{checked}.md"
        if ov_file.is_file():
            ov_file.unlink()
        return get_asset_detail("report_template", checked)

    if kind_norm == "prompt":
        row = _resolve_prompt_row(key_norm)
        bkey = str(row.get("builtin_key") or "")
        if not bkey:
            raise WorkshopError("仅内置快捷 Prompt 支持恢复默认", kind="field")
        ov_map = _safe_load_prompt_overrides()
        if bkey in ov_map:
            ov_map.pop(bkey, None)
            settings_service.set_internal_settings(
                {KEY_PROMPT_OVERRIDES: json.dumps(ov_map, ensure_ascii=False)}
            )
        return get_asset_detail("prompt", bkey)

    raise WorkshopError("不支持的资产类型", kind="field")
