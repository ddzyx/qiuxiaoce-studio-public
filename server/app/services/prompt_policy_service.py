"""运行时取数与执行策略预设服务（按数据源配置与联网开关自动匹配并注入会话 Prompt）。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 读取当前工作台已启用/已就绪的数据源（云端实数 / 本地导入或第三方插件 / 演示包 / 多源回退）
   与大模型联网开关（`web_search_enabled`）；
2. 自动匹配 8 套取数策略预设之一，生成面向界面展示的 `summary` 与直接注入双模 Prompt 的
   `prompt_block`；
3. 在提示词层明确「结果导向 · 自主取数 · 少反问」准则，指导模型直接先取数、再核实、
   直接输出分析结论，Token 消耗不是瓶颈。
"""
from __future__ import annotations

from typing import Any


CLOUD_SOURCE_ID = "builtin-qxc-cloud"
DEMO_SOURCE_ID = "builtin-demo"
LOCAL_SOURCE_ID = "official-local-import"


def _classify_sources(datasource_cfg: dict[str, Any]) -> tuple[list[dict[str, str]], dict[str, str], str]:
    """整理已启用数据源清单及主源类型。"""
    sources = datasource_cfg.get("sources") or []
    options = datasource_cfg.get("options") or {}
    enabled_items: list[dict[str, str]] = []
    ready_items: list[dict[str, str]] = []
    for item in sources:
        if not isinstance(item, dict) or not item.get("enabled"):
            continue
        pid = str(item.get("id") or "").strip()
        if not pid:
            continue
        meta = options.get(pid) if isinstance(options, dict) else {}
        if not isinstance(meta, dict):
            meta = {}
        name = str(meta.get("name") or pid).strip()
        is_ready = bool(meta.get("ready", True))
        if pid == CLOUD_SOURCE_ID:
            kind = "cloud"
        elif pid == DEMO_SOURCE_ID:
            kind = "demo"
        else:
            kind = "local"
        info = {
            "id": pid,
            "name": name,
            "kind": kind,
            "ready": "1" if is_ready else "0",
            "reason": str(meta.get("reason") or "").strip(),
        }
        enabled_items.append(info)
        if is_ready:
            ready_items.append(info)
    strategy = str(datasource_cfg.get("strategy") or "primary_only").strip().lower()
    if strategy not in ("primary_only", "fallback"):
        strategy = "primary_only"
    primary = ready_items[0] if ready_items else (enabled_items[0] if enabled_items else {})
    return enabled_items, primary, strategy


def _pick_preset_meta(ready_items: list[dict[str, str]], strategy: str, web_enabled: bool) -> dict[str, str]:
    """根据已就绪数据源组合、路由策略与联网开关选定 8 套预设元信息。"""
    if not ready_items:
        if web_enabled:
            return {
                "id": "llm_web_only",
                "title": "纯联网大模型模式",
                "badge": "无数据源 · 联网补全",
                "summary": "当前无就绪赛事数据源，已开启联网：遇到具体比赛或近况直接触发联网检索并交付分析结论，不向用户反问或卡死报错。",
            }
        return {
            "id": "llm_pure",
            "title": "离线常识与直挂材料模式",
            "badge": "无数据源 · 未开联网",
            "summary": "当前既无就绪赛事数据源也未开联网：优先依据用户直挂材料与会话上下文输出分析，缺数据时坦诚标「暂无」并给低置信度结论。",
        }

    ready_kinds = [x["kind"] for x in ready_items]
    primary_kind = ready_items[0]["kind"]

    # 多源回退：>=2 个就绪源且策略为 fallback
    if len(ready_items) >= 2 and strategy == "fallback":
        return {
            "id": "multi_fallback",
            "title": "多源接力 + 联网核实模式" if web_enabled else "多源接力模式（未开联网）",
            "badge": "多源回退 · 自动接力",
            "summary": (
                "已启用多数据源且开启「补充回退」：优先调主源工具取数，缺失时自动顺延查备用源并注明来源；"
                + ("同时用联网工具核实临场伤停与突发新闻。" if web_enabled else "未开启联网，不虚构临场新闻。")
            ),
        }

    # 演示沙箱：就绪源里只有演示源（或主源是演示源且未配置 fallback）
    if primary_kind == "demo" and all(k == "demo" for k in ready_kinds):
        return {
            "id": "demo_sandbox",
            "title": "演示沙箱 + 联网兜底模式" if web_enabled else "演示沙箱模式",
            "badge": "演示包 · 示例沙箱",
            "summary": (
                "当前主源为内置虚构演示包（2025/26 示例数据）：问演示球队直接用 MCP 拉演示包分析；"
                + ("问真实联赛球队时自动转用联网搜索完成分析，不反问或硬报错。" if web_enabled else "问真实球队如查不到实时数据，直接给出公开常识框架并标低置信度。")
            ),
        }

    if primary_kind == "cloud":
        if web_enabled:
            return {
                "id": "cloud_plus_web",
                "title": "云端实数 + 联网双核模式",
                "badge": "推荐 · 双核实数",
                "summary": "球小策云端实时数据源 + 联网核实双引擎已就绪：自动调用 MCP 接口拉取当前赛季赛程/伤停/指数完整数据包，并联网补全临场情报后直接交付研报。",
            }
        return {
            "id": "cloud_only",
            "title": "云端实数模式（未开联网）",
            "badge": "云端实数 · 离线资讯",
            "summary": "球小策云端实时数据源已就绪，但未开启联网：优先调用 MCP 拉取云端标准数据包完整分析，仅缺临场新闻部分标注「未联网核实」。",
        }

    # primary_kind == "local"（官方本地导入或第三方本地插件，含 primary=demo 但还有其他源未回退）
    if web_enabled:
        return {
            "id": "local_plus_web",
            "title": "本地数据 + 联网补全模式",
            "badge": "本地为主 · 联网补全",
            "summary": "优先查询本机导入/自定义插件数据与自定义扩展字段；若本机缺少某些场次或字段，自动触发联网核实补全，直接输出完整分析结果。",
        }
    return {
        "id": "local_only",
        "title": "纯本地数据模式",
        "badge": "本地自算 · 离线",
        "summary": "仅基于本机导入/插件数据及用户直挂材料进行分析；本机未导入的场次坦诚标「暂无」并给出基本逻辑参考，不虚构未查到的数据。",
    }


def _build_execution_plan(
    preset_id: str,
    enabled_items: list[dict[str, str]],
    ready_items: list[dict[str, str]],
    strategy: str,
    web_enabled: bool,
) -> str:
    """生成可直接拼入系统 Prompt 的「运行策略 + 少反问取数规范」。"""
    enabled_desc = "、".join(
        f"{x['name']}({'已就绪' if x['ready'] == '1' else '不可用:' + (x['reason'] or '未配置')})"
        for x in enabled_items
    ) or "（无）"
    primary_desc = ready_items[0]["name"] if ready_items else "（无就绪数据源）"
    strat_desc = "主源无数据时顺延下一启用源（fallback）" if strategy == "fallback" else "仅使用当前主源（primary_only）"
    web_desc = "已开启（可调用联网搜索核实临场伤停、首发预测与最新资讯）" if web_enabled else "已关闭（禁止伪造联网检索结果，缺项写暂无）"

    strategy_map = {
        "cloud_plus_web": (
            "1. **优先调取球小策云端 MCP 数据工具**：先用 `mcp__football__search_teams` 取两队带前缀 ID，"
            "查近期待开/当日赛程（按北京时间扫描今明后三日 `list_fixtures`，再按需用 `get_team_recent_fixtures`）"
            "定位 `fixture_id`，随后一次性调 `build_match_pack(fixture_id)` 拉取标准全景包；\n"
            "2. **联网核实纪律（协同交叉核验）**：拿到数据包后，用联网工具核实赛前 72 小时内的临场伤停、预计首发、主帅发布会与突发变故，"
            "主客变动等高影响情报须至少 2 个独立权威信源交叉确认，并在文中注明信源与时间（不贴 `[1]` 角标或裸链列表）；\n"
            "3. **缺项软降级与替代推演**：云端查不到或局部缺字段（如缺 xG）时，坦诚标注「暂无」并下调置信度，"
            "同时无缝降级使用已有射门、射正、控球、近况进失球与联网公开资讯完成分析，绝不卡死或反问用户。"
        ),
        "cloud_only": (
            "1. **优先调取球小策云端 MCP 数据工具**：按 `search_teams` → 按北京时间扫描近 3 日 `list_fixtures` / `get_team_recent_fixtures` → `build_match_pack` 拉取云端完整数据包；\n"
            "2. **联网核实纪律（当前已关闭）**：严禁虚构临场突发新闻；对易受时效影响的伤停阵容明确标注「未开启联网核实」及数据包构建时间，"
            "遇缺失指标标「暂无」并自动转用射门、控球、进失球等数据包基础指标做替代分析。"
        ),
        "local_plus_web": (
            "1. **优先查本机/自定义数据源**：先经 `mcp__football__search_teams` + 近 3 日 `list_fixtures` + `build_match_pack` 读取本地数据及 `custom_fields` 扩展列；\n"
            "2. **联网核实纪律（协同补全与交叉验证）**：若本机未导入该场次、或缺少近期战绩/临场伤停/市场参考值，立即自动触发联网核实补全（仅采信 7 天内权威信源并过滤垃圾推介站），"
            "分开标注「本地导入数据」与「联网检索核实」，直接交付完整研报，不要求用户先手动补录。"
        ),
        "local_only": (
            "1. **优先查本机/自定义数据源**：先经 MCP 读取本机导入数据与 `custom_fields`，同时结合会话绑定材料分析；\n"
            "2. **联网核实纪律（当前已关闭）**：本机未涵盖的比赛或字段坦诚标「暂无」并降低置信度，严禁编造数字或反推 xG；"
            "缺项部分立即转用本地已有赛程战绩、进失球与自定义扩展字段完成结构化替代分析。"
        ),
        "multi_fallback": (
            "1. **多源接力取数**：已启用多源且配置为回退模式，按主源 → 备用源顺序经 MCP 自动拉取数据包，在产出中分别注明字段来源；\n"
            "2. **联网核实纪律**："
            + ("同时配合联网工具补全 72 小时内临场伤停、主帅表态与突发变故，重大变动须双源交叉确认。"
               if web_enabled else "当前未开联网，仅依据多源库内数据与直挂材料输出分析，缺项标「暂无」并转替代指标推演。")
        ),
        "demo_sandbox": (
            "1. **演示沙箱与真实赛事分流**：先查 `mcp__football__search_teams` 确认是否命中内置虚构演示球队；"
            + ("若问真实联赛（如英超/西甲/欧冠），演示包查不到属正常——直接切换联网搜索与专业框架完成核实分析并直出结论，无需报错拒绝或反问用户切源。"
               if web_enabled else
               "若问真实联赛，因当前仅演示源且未开联网，请在开头一句话说明实时数据「暂无」，然后基于公开常规画像给出结构化低置信度替代分析。")
            + "\n2. **联网核实纪律**："
            + ("已开启联网，真实比赛直接联网查证，遵循净网白名单与 7 天时效熔断规则。" if web_enabled else "未开启联网，禁止虚构实时检索结果。")
        ),
        "llm_web_only": (
            "1. **纯联网大模型分析**：本机尚未启用任何可用赛程数据库，请直接利用可用联网工具检索目标比赛的近期战绩、历史交锋、伤停名单与市场参考动态；\n"
            "2. **联网核实纪律**：遵循净网白名单与双源核验原则，每条实时事实注明来源机构与日期；查不到具体指标时坦诚标「暂无」并转用已查明的基本面事实做替代推演，不因缺本地库反问用户去配置。"
        ),
        "llm_pure": (
            "1. **离线常识与直挂材料**：当前无可用数据源且未开联网，请深度梳理会话内直挂材料与对话历史（引用须标「用户材料：<名称>」）；\n"
            "2. **联网核实纪律（当前已关闭）**：如缺近期数据坦诚标「暂无」，结合球队战术风格与长期定位给出结构化定性替代分析与低置信度说明，禁止编造比分、伤停或指数数字。"
        ),
    }
    mode_steps = strategy_map.get(preset_id, strategy_map["cloud_plus_web"])
    return (
        f"## 当前环境与取数策略预设（{preset_id}）\n"
        f"- 启用数据源清单：{enabled_desc}\n"
        f"- 当前主源：{primary_desc}｜路由策略：{strat_desc}\n"
        f"- 联网搜索状态：{web_desc}\n\n"
        f"### 执行路由（本轮必须按此策略自主完成）\n{mode_steps}\n\n"
        "### 净网核实与防污染纪律（联网检索必守）\n"
        "- **屏蔽垃圾推介站**：直接丢弃标题/URL 含 `predict`/`prediction`/`tip`/`bet`/`forebet`/`windrawwin`/`olbg`/`sostips`/`vitibet`/`pick`/`sportsmole`/`90min` 或套话推介的页面。\n"
        "- **7 天时效熔断**：早于开球时间 7 天以上的伤停/赛前新闻视为过期并丢弃，警惕历年同名交锋旧闻误用；优先采信 72 小时内官网/BBC/Sky/The Athletic/Transfermarkt/FotMob/SofaScore。\n"
        "- **双源交叉与零编造**：颠覆比赛走势的突发伤停、复出或换帅须至少 2 个独立信源交叉核实；严禁凭射门数反推编造 xG；正文不输出 `[1]`/`[2]` 外网角标、裸链清单与涉彩机构品牌名。\n\n"
        "### 结果导向 · 自主取数 · 少反问原则\n"
        "- **直接交付可用分析**：用户的核心诉求是可执行的研究结论，不要为省 Token 而省略工具调用或只给空泛提示；缺数时标「暂无」并立即执行软降级替代分析。\n"
        "- **禁止无谓反问**：只要用户提到了具体球队/对阵/联赛/今日焦点，**直接先查接口、拉数据包、再结合联网或模型能力完整回答**；"
        "禁止反问「你要看哪一天」「需不需要我查数据」「请先点击按钮挂包」。\n"
        "- **查未开赛必扫近 3 日赛程**：当用户未给 `YYYY-MM-DD` 日期（例如只写「周六005」「今晚」「明日焦点」）时，"
        "务必先按北京时间扫描今、明、后三天的 `list_fixtures`，不要只调只含已完赛记录的 `get_team_recent_fixtures`。\n"
        "- **仅两类情况需要确认**：（1）存在多场同状态待选比赛无法判断目标场次；（2）即将执行冻结判断或正式清洗入库等不可逆写操作。"
    )


def resolve_runtime_policy(
    *,
    datasource_cfg: dict[str, Any] | None = None,
    web_search_enabled: bool | None = None,
) -> dict[str, Any]:
    """解析当前系统生效的「AI 取数与执行策略预设」。

    Args:
        datasource_cfg: 可选已构造好的 `get_datasource()` 字典（传入时避免内部二次回调）。
        web_search_enabled: 可选联网状态覆盖（测试或无配置文件时使用）。

    Returns:
        含 `id`/`title`/`badge`/`summary`/`primary_source`/`enabled_sources`/`ready_sources`/
        `strategy`/`web_search_enabled`/`prompt_block` 的完整策略字典。
    """
    from . import settings_service

    ds_cfg = datasource_cfg if isinstance(datasource_cfg, dict) else settings_service.get_datasource()
    if web_search_enabled is None:
        ws_enabled = bool(settings_service.get_llm_config().get("web_search_enabled", True))
    else:
        ws_enabled = bool(web_search_enabled)

    enabled_items, _primary, strategy = _classify_sources(ds_cfg)
    ready_items = [x for x in enabled_items if x["ready"] == "1"]
    meta = _pick_preset_meta(ready_items, strategy, ws_enabled)
    prompt_block = _build_execution_plan(meta["id"], enabled_items, ready_items, strategy, ws_enabled)

    return {
        "id": meta["id"],
        "title": meta["title"],
        "badge": meta["badge"],
        "summary": meta["summary"],
        "primary_source": ready_items[0]["id"] if ready_items else (enabled_items[0]["id"] if enabled_items else None),
        "enabled_sources": [x["id"] for x in enabled_items],
        "ready_sources": [x["id"] for x in ready_items],
        "strategy": strategy,
        "web_search_enabled": ws_enabled,
        "prompt_block": prompt_block,
    }


def public_policy_summary(policy: dict[str, Any]) -> dict[str, Any]:
    """裁剪掉超长 `prompt_block`，返回给前端或状态接口使用的轻量策略摘要。"""
    return {
        "id": policy.get("id"),
        "title": policy.get("title"),
        "badge": policy.get("badge"),
        "summary": policy.get("summary"),
        "primary_source": policy.get("primary_source"),
        "enabled_sources": list(policy.get("enabled_sources") or []),
        "ready_sources": list(policy.get("ready_sources") or []),
        "strategy": policy.get("strategy"),
        "web_search_enabled": bool(policy.get("web_search_enabled")),
    }
