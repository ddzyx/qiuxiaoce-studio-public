"""Skill 与 Agent 角色启停开关、场景默认绑定与对话路由组装服务。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 管理用户对内置/自建 Skill 与 Agent 角色的启停开关（持久化到 `wb_settings`，
   保留项 `user-agents` 与 `orchestrator` 不可关闭），变更后同步技能链接农场与角色镜像；
2. 管理 6 个核心业务场景的默认 Skill / 专家角色绑定（`prematch` / `intel` /
   `postmatch` / `plain` / `market` / `default_chat`），支持保存与恢复推荐默认；
3. 按「手动指定 > 场景默认绑定 > 自动匹配」优先级解析本轮生效的 Skill/角色，
   并为深度推演（`agent`）与直接问答（`direct`）双通道组装可执行指令块。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from . import settings_service, workshop_service
from .workshop_service import WorkshopError

logger = logging.getLogger(__name__)

KEY_DISABLED_SKILLS = "asset_disabled_skills"
KEY_DISABLED_AGENTS = "asset_disabled_agents"
KEY_SCENE_BINDINGS = "asset_scene_bindings"

RESERVED_SKILL_KEY = workshop_service.USER_AGENTS_SKILL
RESERVED_AGENT_KEY = "orchestrator"

SKILL_PROMPT_MAX_CHARS = 6000
AGENT_PROMPT_MAX_CHARS = 4000

SCENE_SPECS: tuple[dict[str, str], ...] = (
    {
        "id": "prematch",
        "title": "赛前分析",
        "description": "选择「赛前分析」报告模板或触发赛前深度研判时默认使用",
        "default_skill": "football-match-research",
        "default_agent": "football-multi-agent-research/analyst",
    },
    {
        "id": "intel",
        "title": "伤停与临场情报",
        "description": "选择「伤停与临场」模板或核查伤停、首发与裁判尺度时默认使用",
        "default_skill": "football-injury-watch",
        "default_agent": "football-agent-roles/intel-verifier",
    },
    {
        "id": "postmatch",
        "title": "赛后复盘与校准",
        "description": "选择「赛后复盘」模板或复盘赛果与历史判断时默认使用",
        "default_skill": "football-review-coach",
        "default_agent": "football-multi-agent-research/reviewer",
    },
    {
        "id": "plain",
        "title": "通俗解读与创作",
        "description": "选择「通俗解读」模板或改写口播稿与解读长文时默认使用",
        "default_skill": "football-content-writer",
        "default_agent": "football-agent-roles/lead-writer",
    },
    {
        "id": "market",
        "title": "市场异动观察",
        "description": "排查指数变化、大众与专业分歧及离散度风险时默认使用",
        "default_skill": "football-market-shift",
        "default_agent": "football-agent-roles/market-observer",
    },
    {
        "id": "daily_board",
        "title": "今日赛事看板与精选",
        "description": "梳理当日/焦点赛程看板、筛选重点场次时默认使用",
        "default_skill": "football-daily-board",
        "default_agent": "football-agent-roles/data-officer",
    },
    {
        "id": "data_prep",
        "title": "数据清洗与多源对齐",
        "description": "上传外部表格做清洗体检、实体挂接或对齐数据包时默认使用",
        "default_skill": "football-data-cleaning",
        "default_agent": "football-multi-agent-research/data-collector",
    },
    {
        "id": "default_chat",
        "title": "常规深度推演（自由提问）",
        "description": "未选模板且未在输入框手动指定技能/角色时的全功能兜底默认组合",
        "default_skill": "football-match-research",
        "default_agent": "football-agent-roles/lead-writer",
    },
)
SCENE_MAP: dict[str, dict[str, str]] = {s["id"]: s for s in SCENE_SPECS}


def _safe_load_settings() -> dict[str, str]:
    """容错读取 wb_settings（在测试尚未初始化库或只读上下文时安全回退空字典）。"""
    try:
        return settings_service.get_workbench_settings()
    except Exception:  # noqa: BLE001
        return {}


def _load_json_setting(key: str, default: Any) -> Any:
    """读取并解析 wb_settings 里的 JSON 配置项，异常时返回 default 副本。"""
    raw = _safe_load_settings().get(key)
    if not raw:
        return json.loads(json.dumps(default))
    try:
        parsed = json.loads(raw)
        if type(parsed) is type(default):
            return parsed
    except (json.JSONDecodeError, TypeError):
        pass
    return json.loads(json.dumps(default))


def disabled_skills() -> set[str]:
    """返回当前已停用的 Skill key 集合（保留项 user-agents 永不列入）。"""
    items = _load_json_setting(KEY_DISABLED_SKILLS, [])
    return {
        str(x).strip()
        for x in items
        if isinstance(x, str) and x.strip() and x.strip() != RESERVED_SKILL_KEY
    }


def disabled_agents() -> set[str]:
    """返回当前已停用的 Agent 角色 key 集合（保留项 orchestrator 永不列入）。"""
    items = _load_json_setting(KEY_DISABLED_AGENTS, [])
    return {
        str(x).strip()
        for x in items
        if isinstance(x, str) and x.strip() and x.strip() != RESERVED_AGENT_KEY
    }


def default_bindings() -> dict[str, dict[str, str]]:
    """生成 6 个核心业务场景的推荐默认绑定映射。"""
    return {
        spec["id"]: {
            "skill_key": spec["default_skill"],
            "agent_key": spec["default_agent"],
        }
        for spec in SCENE_SPECS
    }


def _merged_bindings() -> dict[str, dict[str, str]]:
    """读取已保存的场景绑定并与默认表合并（确保 6 个场景结构完整）。"""
    saved = _load_json_setting(KEY_SCENE_BINDINGS, {})
    merged = default_bindings()
    for sid in SCENE_MAP:
        entry = saved.get(sid)
        if isinstance(entry, dict):
            merged[sid] = {
                "skill_key": str(entry.get("skill_key") or "").strip(),
                "agent_key": str(entry.get("agent_key") or "").strip(),
            }
    return merged


def _sync_engine_mounts() -> None:
    """启停变更后同步技能链接农场与工作区角色镜像（单点失败仅记日志，不阻塞接口）。"""
    try:
        from ..plugins import mount as plugins_mount

        plugins_mount.sync_skill_farm()
    except Exception:  # noqa: BLE001
        logger.warning("同步技能链接农场失败（将在下次引擎准备时兜底重建）", exc_info=True)
    try:
        from ..engine import dsh_runner

        dsh_runner._ensure_asset_links()
    except Exception:  # noqa: BLE001
        logger.warning("同步工作区角色镜像失败（将在下次引擎准备时兜底重建）", exc_info=True)


def get_routing_state() -> dict[str, Any]:
    """返回工坊开关与场景默认绑定完整状态。"""
    off_skills = sorted(disabled_skills())
    off_agents = sorted(disabled_agents())
    bindings = _merged_bindings()
    scenes: list[dict[str, Any]] = []
    for spec in SCENE_SPECS:
        sid = spec["id"]
        cur = bindings[sid]
        scenes.append(
            {
                "id": sid,
                "title": spec["title"],
                "description": spec["description"],
                "skill_key": cur["skill_key"],
                "agent_key": cur["agent_key"],
                "default_skill": spec["default_skill"],
                "default_agent": spec["default_agent"],
                "skill_disabled": bool(cur["skill_key"] and cur["skill_key"] in off_skills),
                "agent_disabled": bool(cur["agent_key"] and cur["agent_key"] in off_agents),
            }
        )
    return {
        "disabled_skills": off_skills,
        "disabled_agents": off_agents,
        "bindings": bindings,
        "scenes": scenes,
    }


def set_asset_enabled(kind: str, key: str, enabled: bool) -> dict[str, Any]:
    """切换单个 Skill 或 Agent 角色的启用/停用状态并同步引擎挂载。

    Args:
        kind: 资产类型，仅支持 ``skill`` 或 ``agent``。
        key: Skill 目录名或 Agent 角色 key。
        enabled: True 为启用，False 为停用。

    Raises:
        WorkshopError: 类型非法、触发保留项保护或资产不存在。
    """
    kind_norm = (kind or "").strip().lower()
    key_norm = (key or "").strip()
    if kind_norm not in ("skill", "agent"):
        raise WorkshopError("资产类型只支持 skill 或 agent", kind="field")
    if not key_norm:
        raise WorkshopError("资产 key 不能为空", kind="field")

    if kind_norm == "skill":
        if key_norm == RESERVED_SKILL_KEY and not enabled:
            raise WorkshopError(f"「{RESERVED_SKILL_KEY}」是工作台保留宿主目录，不能停用", kind="reserved")
        known = {s["key"] for s in workshop_service.list_skills()}
        if key_norm not in known:
            raise WorkshopError(f"Skill「{key_norm}」不存在", kind="missing")
        cur = disabled_skills()
        if enabled:
            cur.discard(key_norm)
        else:
            cur.add(key_norm)
        settings_service.set_internal_settings(
            {KEY_DISABLED_SKILLS: json.dumps(sorted(cur), ensure_ascii=False)}
        )
    else:
        if key_norm == RESERVED_AGENT_KEY and not enabled:
            raise WorkshopError("内置主编排者是引擎核心角色，不能停用", kind="reserved")
        known = {a["key"] for a in workshop_service.list_agents()}
        if key_norm not in known:
            raise WorkshopError(f"Agent 角色「{key_norm}」不存在", kind="missing")
        cur = disabled_agents()
        if enabled:
            cur.discard(key_norm)
        else:
            cur.add(key_norm)
        settings_service.set_internal_settings(
            {KEY_DISABLED_AGENTS: json.dumps(sorted(cur), ensure_ascii=False)}
        )

    _sync_engine_mounts()
    state = get_routing_state()
    state["changed"] = {"kind": kind_norm, "key": key_norm, "enabled": bool(enabled)}
    return state


def save_scene_bindings(bindings: dict[str, Any] | None, *, reset: bool = False) -> dict[str, Any]:
    """保存或重置 6 个核心业务场景的默认 Skill / Agent 角色绑定。

    Args:
        bindings: 形如 ``{scene_id: {"skill_key": "...", "agent_key": "..."}}`` 的映射。
        reset: 为 True 或 bindings 为空字典时恢复推荐默认绑定。

    Raises:
        WorkshopError: 包含未知场景 ID、引用了不存在或已停用的资产。
    """
    if reset or bindings is None or bindings == {}:
        payload = default_bindings()
        settings_service.set_internal_settings(
            {KEY_SCENE_BINDINGS: json.dumps(payload, ensure_ascii=False)}
        )
        return get_routing_state()

    if not isinstance(bindings, dict):
        raise WorkshopError("bindings 必须是场景 ID 到绑定配置的字典", kind="field")

    unknown = [sid for sid in bindings if sid not in SCENE_MAP]
    if unknown:
        raise WorkshopError(f"存在未知业务场景：{', '.join(unknown)}", kind="field")

    skills_map = {s["key"]: s for s in workshop_service.list_skills()}
    agents_map = {a["key"]: a for a in workshop_service.list_agents()}
    off_skills = disabled_skills()
    off_agents = disabled_agents()

    merged = _merged_bindings()
    for sid, entry in bindings.items():
        if not isinstance(entry, dict):
            raise WorkshopError(f"场景「{sid}」的绑定配置必须是对象", kind="field")
        s_key = str(entry.get("skill_key") or "").strip()
        a_key = str(entry.get("agent_key") or "").strip()
        if s_key:
            if s_key == RESERVED_SKILL_KEY:
                raise WorkshopError(f"「{RESERVED_SKILL_KEY}」为保留宿主目录，不能直接绑定到场景", kind="reserved")
            if s_key not in skills_map:
                raise WorkshopError(f"场景「{sid}」引用的 Skill「{s_key}」不存在", kind="field")
            if s_key in off_skills:
                raise WorkshopError(f"Skill「{s_key}」当前已停用，请先启用后再绑定", kind="field")
        if a_key:
            if a_key == RESERVED_AGENT_KEY:
                raise WorkshopError("「orchestrator」为主编排者本身，无需显式绑定", kind="reserved")
            if a_key not in agents_map:
                raise WorkshopError(f"场景「{sid}」引用的角色「{a_key}」不存在", kind="field")
            if a_key in off_agents:
                raise WorkshopError(f"Agent 角色「{a_key}」当前已停用，请先启用后再绑定", kind="field")
        merged[sid] = {"skill_key": s_key, "agent_key": a_key}

    settings_service.set_internal_settings(
        {KEY_SCENE_BINDINGS: json.dumps(merged, ensure_ascii=False)}
    )
    return get_routing_state()


def resolve_effective_selection(
    skill_key: str | None,
    agent_key: str | None,
    *,
    template_key: str | None = None,
    pack_kind: str | None = None,
) -> dict[str, Any]:
    """按「手动指定 > 场景默认绑定 > 自动匹配」解析本轮生效的 Skill 与 Agent 角色。

    已停用或已删除的资产会自动被过滤掉，不阻塞正常推演。
    """
    skills_map = {s["key"]: s for s in workshop_service.list_skills()}
    agents_map = {a["key"]: a for a in workshop_service.list_agents()}
    off_skills = disabled_skills()
    off_agents = disabled_agents()

    def _valid_skill(k: str | None) -> str:
        val = str(k or "").strip()
        if not val or val == RESERVED_SKILL_KEY or val in off_skills or val not in skills_map:
            return ""
        return val

    def _valid_agent(k: str | None) -> str:
        val = str(k or "").strip()
        if not val or val == RESERVED_AGENT_KEY or val in off_agents or val not in agents_map:
            return ""
        return val

    manual_skill = _valid_skill(skill_key)
    manual_agent = _valid_agent(agent_key)
    if manual_skill or manual_agent:
        return {
            "skill_key": manual_skill,
            "agent_key": manual_agent,
            "source": "manual",
            "scene_id": None,
        }

    # 无手动指定时按模板/包类型匹配场景绑定；均未命中时走 default_chat
    bindings = _merged_bindings()
    candidate_scene: str | None = None
    for probe in (pack_kind, template_key):
        p = str(probe or "").strip().lower()
        if p in SCENE_MAP:
            candidate_scene = p
            break
    if candidate_scene is None:
        candidate_scene = "default_chat"

    scene_cfg = bindings.get(candidate_scene) or {}
    scene_skill = _valid_skill(scene_cfg.get("skill_key"))
    scene_agent = _valid_agent(scene_cfg.get("agent_key"))
    if scene_skill or scene_agent:
        return {
            "skill_key": scene_skill,
            "agent_key": scene_agent,
            "source": "scene",
            "scene_id": candidate_scene,
        }
    return {
        "skill_key": "",
        "agent_key": "",
        "source": "none",
        "scene_id": candidate_scene,
    }


def _clip(text: str, limit: int) -> str:
    """按字符上限安全截断指令正文。"""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n…（正文过长已按上限截断，完整内容见对应资产文件）"


def build_selection_prompt(
    skill_key: str,
    agent_key: str,
    *,
    mode: str = "agent",
    source: str = "manual",
    scene_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """为命中的 Skill / Agent 角色组装双模可执行的提示词片段与展示元信息。

    Args:
        skill_key: 生效的 Skill key（可为空串）。
        agent_key: 生效的 Agent 角色 key（可为空串）。
        mode: ``agent``（深度推演）或 ``direct``（直接问答）。
        source: 命中来源（``manual`` / ``scene`` / ``none``）。
        scene_id: 若来自场景默认绑定，对应的场景 ID。

    Returns:
        (prompt_block, meta)。无有效命中时返回 ``("", {})``。
    """
    sections: list[str] = []
    meta: dict[str, Any] = {
        "source": source,
        "scene_id": scene_id,
        "scene_title": SCENE_MAP[scene_id]["title"] if scene_id in SCENE_MAP else "",
    }
    labels: list[str] = []

    if skill_key:
        skill_data = workshop_service.read_skill_content(skill_key)
        if skill_data:
            s_name = skill_data["name"] or skill_key
            meta["skill_key"] = skill_key
            meta["skill_name"] = s_name
            labels.append(f"技能「{s_name}」")
            body = _clip(skill_data["body"], SKILL_PROMPT_MAX_CHARS)
            if mode == "direct":
                sections.append(
                    f"## 指定技能方法论：{s_name}（`{skill_key}`）\n"
                    "当前处于「直接问答」通道，不调用本地 MCP 子进程工具；请严格遵循下列技能的分析步骤、"
                    "指标口径、风险熔断纪律与输出格式，结合已挂数据包、用户材料与可用联网能力作答：\n\n"
                    f"{body}"
                )
            else:
                sections.append(
                    f"## 本轮优先执行 Skill：{s_name}（`{skill_key}`）\n"
                    "请在本轮深度推演中优先按照下列技能的完整工具链、口径陷阱与输出规范执行：\n\n"
                    f"{body}"
                )

    if agent_key:
        agent_data = workshop_service.read_agent_content(agent_key)
        if agent_data:
            a_name = agent_data["name"] or agent_key
            meta["agent_key"] = agent_key
            meta["agent_name"] = a_name
            labels.append(f"专家角色「{a_name}」")
            body = _clip(agent_data["body"], AGENT_PROMPT_MAX_CHARS)
            mirror_path = f"agent-roles/{agent_key}.md"
            if mode == "direct":
                sections.append(
                    f"## 指定专家视角：{a_name}（`{agent_key}`）\n"
                    "请以该专家角色的职责边界、审视维度与产出结构为核心视角完成本轮分析：\n\n"
                    f"{body}"
                )
            else:
                sections.append(
                    f"## 本轮指定专家角色：{a_name}（`{agent_key}`）\n"
                    f"工作区镜像路径：`{mirror_path}`。如任务适合分工委派，请按该角色档案委派子 Agent 执行；"
                    "如直接由主 Agent 完成，也必须严格遵守该角色的方法论与职责边界（若工作区读不到文件，直接沿用下方档案原文）：\n\n"
                    f"{body}"
                )

    if not sections:
        return "", {}

    origin_tag = "用户手动指定" if source == "manual" else f"场景默认绑定（{meta['scene_title'] or scene_id}）"
    header = (
        f"# 本轮资产路由指令（来源：{origin_tag}）\n"
        + "\n\n---\n\n".join(sections)
    )
    meta["summary"] = f"{origin_tag}：{' + '.join(labels)}"
    return header, meta
