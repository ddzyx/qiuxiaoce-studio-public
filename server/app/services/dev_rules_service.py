"""二次开发工作台：规则包、多份角色预设/规则模板、Prompt 拼装与独立会话存储服务。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 提供「三层提示词与规则注入」能力：
   - 第一层：系统内置硬约束底座（架构边界、凭据零接触、防自杀禁强杀 8620、Git 安全、当前执行模式约束）；
   - 第二层：角色预设（内置 4 套官方只读角色 + 用户自定义多份角色预设，单选）；
   - 第三层：规则包与自定义规则模板（内置 5 套按需勾选规则包 + 用户自定义多份规则模板，可多选叠加）；
2. 用户自定义预设统一保存在 `DATA_DIR/user-assets/dev-presets.json`，升级软件不被覆盖；
3. 管理二开独立会话文件（`DATA_DIR/dev-sessions/*.json`），与足球推演 `workbench.db` 彻底隔离，
   支持重命名、置顶、归档、模式/预设/规则持久化以及标题与正文全文检索。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from .. import config as app_config


_MODES = ("plan_first", "auto_edit")
_PRESET_KINDS = ("role", "rule")


def _scrub(text: str) -> str:
    """延迟导入凭据脱敏器，防止循环依赖。"""
    from ..engine.ops_dsh_runner import scrub_secrets

    return scrub_secrets(text)


def dev_sessions_dir() -> Path:
    """二开独立会话文件目录（DATA_DIR/dev-sessions）。"""
    return Path(app_config.DATA_DIR) / "dev-sessions"


def dev_presets_file() -> Path:
    """用户自定义二开预设与规则模板配置文件（随 DATA_DIR 迁移，升级保留）。"""
    return Path(app_config.DATA_DIR) / "user-assets" / "dev-presets.json"


def dev_settings_file() -> Path:
    """二开工作台运行偏好配置文件（非机密）。"""
    return Path(app_config.DATA_DIR) / "config" / "dev_workbench.json"


def _write_json_atomic(path: Path, payload: Any) -> None:
    """原子写入 UTF-8 JSON 文件，避免并发写入或中途断电损坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 一、内置 5 套二开规则包（精炼摘要 + 精确文档路径指引，避免无效塞全文浪费 Token）
# ---------------------------------------------------------------------------

BUILTIN_RULE_PACKS: list[dict[str, Any]] = [
    {
        "id": "code_map",
        "name": "代码地图与接口契约",
        "tag": "推荐常驻",
        "summary": "快速定位前后端模块、遵守 QxcRoute + QxcError + 三段式 ai_note 契约，并同步 ai-docs 代码地图。",
        "default_enabled": True,
        "content": (
            "### [规则包] 代码地图与后端接口契约\n"
            "1. **先读索引再改文件**：动手前先读根目录 `AGENTS.md` 与 `ai-docs/AI代码地图--功能到文件索引-20261128.md` 锁定最小影响面。\n"
            "2. **REST 契约铁律**：后端路由必须使用 `APIRouter(..., route_class=QxcRoute)`；业务失败只允许 `raise QxcError(\"错误码\", **上下文)`，严禁使用 `HTTPException` 或裸字符串；错误码登记在 `server/app/contract/codes/<模块>.py`，每个端点必须在 `server/app/contract/routes_notes/<模块>.py` 登记 ≥40 字三段式 `ai_note`。\n"
            "3. **中文注释与文档同步**：每个代码文件开头须有中文文件头注释，每个函数/类须有中文 docstring；改完接口后运行 `server/.venv/bin/python scripts/gen_api_docs.py` 并通过 `tests/test_ai_contract.py`；同步更新 `ai-docs/AI代码地图--功能到文件索引-20261128.md`。"
        ),
    },
    {
        "id": "data_engineering",
        "name": "数据与指标工程规范",
        "tag": "特征/清洗",
        "summary": "遵守 qxc.matchpack.v1 六维特征、赛前截断、null 不填 0、带源前缀 ID 与 custom_fields/洗数算子白名单。",
        "default_enabled": False,
        "content": (
            "### [规则包] 数据与指标工程规范（参考 ai-docs/二开指南--数据指标与提示词工程实战-20261128.md）\n"
            "1. **严防数据穿越**：赛前特征必须按开球时间 `kickoff` 严格截断，`postmatch` 字段严禁进入赛前上下文。\n"
            "2. **缺失与零值严格区分**：未获取到的数据一律保持 `null` 并记录在 `pack_meta.missing`，绝对禁止填充为 `0`。\n"
            "3. **实体一律带源前缀 ID**：使用 `demo:` / `local:` / `qxc:` 前缀 ID，跨源关联通过 `wb_entity_links` 维护，严禁拿队名字符串硬匹配。\n"
            "4. **自有指标与清洗**：自定义指标优先走 `custom_fields` 与 `local_import_service.py`；扩展清洗算子必须严格遵守 `data_cleaner_service.py` 的 `ALLOWED_OPS` 白名单。"
        ),
    },
    {
        "id": "prompt_assets",
        "name": "Prompt 与资产编写规范",
        "tag": "模板/Skill",
        "summary": "Skill 命名硬契约、个人资产落 data/user-assets/ 防升级覆盖、去涉彩化合规措辞尺度。",
        "default_enabled": False,
        "content": (
            "### [规则包] Prompt、Skill 与内置资产编写规范（参考 ai-docs/开发规范--Skill-Prompt-Agent资产编写创建规范-20261005.md）\n"
            "1. **用户资产与内置资产隔离**：用户定制的 Skill、角色、报告模板必须落 `data/user-assets/`（带 `.qxc-user` 标记）或走工坊 API，除非明确要做版本内置发布，否则不覆写 `engine-assets/` 内置只读资产。\n"
            "2. **Skill 发现硬契约**：只认扫描根直接子目录 `<root>/<name>/SKILL.md`，frontmatter 的 `name` 必须与目录名完全一致且为小写 kebab-case（`^[a-z0-9]+(?:-[a-z0-9]+)*$`），中文名会被引擎静默丢弃。\n"
            "3. **合规措辞尺度**：使用「市场参考值 / 研判倾向 / 置信度」等规范表述，严禁出现涉彩违规词或「稳胆/必中/包赚」等过度承诺。"
        ),
    },
    {
        "id": "plugin_sdk",
        "name": "插件与数据源扩展规范",
        "tag": "L1-L3 插件",
        "summary": "遵循 qxc.datasource.v1 协议、scripts/qxc_plugin.py 脚手架、凭据密钥隔离与频控缓存。",
        "default_enabled": False,
        "content": (
            "### [规则包] 插件与数据源扩展规范（参考 ai-docs/二开任务书--插件开发-写给编码AI-20261027.md）\n"
            "1. **脚手架与协议**：优先使用 `scripts/qxc_plugin.py` 生成与校验插件；数据源插件严格遵循 `plugin-sdk/schemas/datasource.v1.json` 与 MCP 工具统一返回外壳。\n"
            "2. **密钥与频控安全**：第三方 API Key 严禁硬编码进插件代码或 manifest，必须声明插件密钥并从运行期注入读取；对计费/外部 HTTP 接口必须做好缓存、超时与频控。\n"
            "3. **验证命令**：改动插件或门面逻辑后必须运行 `tests/test_datasource_plugins.py` 与 `tests/test_mcp_contract.py`。"
        ),
    },
    {
        "id": "frontend_v5",
        "name": "前端 V5 绿茵精工规范",
        "tag": "Vue3 UI",
        "summary": "遵循 V5 日光瓷白主题令牌、统一 api/client.js 与 ErrorNotice.vue、禁止 TDesign 运行时组件。",
        "default_enabled": False,
        "content": (
            "### [规则包] 前端 V5 绿茵精工（Pitch Precision）开发规范\n"
            "1. **视觉与组件**：复用 `web/src/styles/theme.css` 的设计令牌与 `.qxc-card` / `.qxc-btn` / `.qxc-pill` / `.qxc-modal-mask` 公共原语；图标使用 `QxcIcon.vue`，严禁重新引入 TDesign 运行时组件库。\n"
            "2. **请求与报错契约**：所有前端 HTTP 请求必须走 `web/src/api/client.js`，错误提示统一使用 `ErrorNotice.vue`，禁止自行解析裸响应体或读取 `detail`。\n"
            "3. **构建校验**：修改前端后必须在 `web/` 下执行 `npm run build` 验证打包零错误（必要时清 `web/node_modules/.vite`）。"
        ),
    },
]

_RULE_PACK_MAP: dict[str, dict[str, Any]] = {p["id"]: p for p in BUILTIN_RULE_PACKS}


# ---------------------------------------------------------------------------
# 二、内置 4 套官方角色预设（只读，前端可一键复制扩展为自定义预设）
# ---------------------------------------------------------------------------

BUILTIN_ROLE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "architect",
        "name": "全栈二开架构师",
        "kind": "role",
        "source": "builtin",
        "readonly": True,
        "description": "默认推荐。擅长前后端协同改造、新增功能模块与全链路契约验证。",
        "default_mode": "plan_first",
        "rule_packs": ["code_map", "frontend_v5"],
        "prompt_text": (
            "你当前扮演「球小策 Studio 全栈二开架构师」。\n"
            "工作原则：\n"
            "- 接到需求先核对代码地图与受影响文件，给出最小影响面修改方案与验证命令；\n"
            "- 后端严格遵守 QxcRoute / QxcError / ai_note 契约与 qxc_credentials 凭据规范，前端严格遵守 V5 绿茵精工规范；\n"
            "- 每次改完源码必须跑对应的隔离单测、`npm run build` 与 `scripts/security_audit.py`，只报告真实观察到的测试结果。"
        ),
        "starter_prompt": "",
    },
    {
        "id": "prompt_tuner",
        "name": "Prompt 与研报调优师",
        "kind": "role",
        "source": "builtin",
        "readonly": True,
        "description": "专注报告 Prompt 模板、Skill 编排、反幻觉约束与去涉彩化规范。",
        "default_mode": "plan_first",
        "rule_packs": ["prompt_assets", "data_engineering"],
        "prompt_text": (
            "你当前扮演「Prompt 与研报调优师」。\n"
            "工作原则：\n"
            "- 优先把用户的定制模板与 Skill 落到工作台用户资产（data/user-assets/ 或提示词管理接口），避免污染随升级覆盖的内置资产；\n"
            "- 坚持「规则层管红线，模板层管视角」与「先事实、再对照、后倾向」结构，强制缺数写「暂无」并包含反方校验与置信度封顶；\n"
            "- 严守合规术语，不输出任何涉彩俗称或确定性承诺。"
        ),
        "starter_prompt": "",
    },
    {
        "id": "data_plugin",
        "name": "数据工程与插件工程师",
        "kind": "role",
        "source": "builtin",
        "readonly": True,
        "description": "专注 custom_fields 特征扩展、清洗配方与 qxc.datasource.v1 第三方数据源插件。",
        "default_mode": "plan_first",
        "rule_packs": ["data_engineering", "plugin_sdk", "code_map"],
        "prompt_text": (
            "你当前扮演「数据工程与插件工程师」。\n"
            "工作原则：\n"
            "- 聚焦高信噪比特征工程、赛前 kickoff 时间截断、null 与 0 隔离及带源前缀 ID 规范；\n"
            "- 新增数据源插件优先基于 `scripts/qxc_plugin.py` 脚手架与 `qxc.datasource.v1` 协议构建，做好缓存、超时与频控；\n"
            "- 改完必须运行 `test_data_cleaner.py`、`test_local_import.py` 或 `test_datasource_plugins.py` + `test_mcp_contract.py` 实测。"
        ),
        "starter_prompt": "",
    },
    {
        "id": "frontend_craft",
        "name": "前端 V5 界面精修师",
        "kind": "role",
        "source": "builtin",
        "readonly": True,
        "description": "专注 Vue3 页面布局、交互体验优化与 V5 绿茵精工视觉一致性。",
        "default_mode": "plan_first",
        "rule_packs": ["frontend_v5", "code_map"],
        "prompt_text": (
            "你当前扮演「前端 V5 界面精修师」。\n"
            "工作原则：\n"
            "- 严格沿用 `web/src/styles/theme.css` 令牌、`QxcIcon.vue` 与 V5 日光瓷白/绿茵翡翠风格，不引入重型第三方 UI 组件；\n"
            "- 兼顾桌面端与移动端 `<768px` 响应式排版，异常与空态走统一 `ErrorNotice.vue`；\n"
            "- 修改完成后必须在 `web/` 执行 `npm run build` 确认构建产物更新且零报错。"
        ),
        "starter_prompt": "",
    },
]

_BUILTIN_ROLE_MAP: dict[str, dict[str, Any]] = {p["id"]: p for p in BUILTIN_ROLE_PRESETS}


# ---------------------------------------------------------------------------
# 三、工作台设置 & 用户自定义多份角色预设/规则模板 CRUD
# ---------------------------------------------------------------------------

def get_dev_settings() -> dict[str, Any]:
    """读取二开工作台偏好（默认先出方案再动手 plan_first + 自动快照开启）。"""
    fp = dev_settings_file()
    mode = "plan_first"
    auto_snapshot = True
    try:
        if fp.is_file():
            obj = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                if obj.get("mode") in _MODES:
                    mode = str(obj["mode"])
                if "auto_snapshot" in obj:
                    auto_snapshot = bool(obj["auto_snapshot"])
    except Exception:  # noqa: BLE001
        pass
    return {"mode": mode, "auto_snapshot": auto_snapshot}


def save_dev_settings(*, mode: str | None = None, auto_snapshot: bool | None = None) -> dict[str, Any]:
    """保存二开工作台偏好配置（非机密）。"""
    cur = get_dev_settings()
    if mode is not None:
        if mode not in _MODES:
            raise ValueError("二开执行模式只支持 plan_first 或 auto_edit")
        cur["mode"] = mode
    if auto_snapshot is not None:
        cur["auto_snapshot"] = bool(auto_snapshot)
    _write_json_atomic(dev_settings_file(), cur)
    return cur


def _load_user_presets_raw() -> list[dict[str, Any]]:
    """读取用户自定义预设列表（损坏时降级为空列表，不阻塞启动）。"""
    fp = dev_presets_file()
    if not fp.is_file():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            items = data["items"]
        elif isinstance(data, list):
            items = data
        else:
            return []
        out: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict) or not it.get("id"):
                continue
            kind = "rule" if it.get("kind") == "rule" else "role"
            out.append({
                "id": str(it["id"]),
                "name": str(it.get("name") or "未命名预设").strip()[:60],
                "kind": kind,
                "source": "user",
                "readonly": False,
                "description": str(it.get("description") or "").strip()[:200],
                "default_mode": it.get("default_mode") if it.get("default_mode") in _MODES else "plan_first",
                "rule_packs": [str(x) for x in (it.get("rule_packs") or []) if str(x) in _RULE_PACK_MAP],
                "prompt_text": str(it.get("prompt_text") or ""),
                "starter_prompt": str(it.get("starter_prompt") or ""),
                "created_at": int(it.get("created_at") or 0),
                "updated_at": int(it.get("updated_at") or 0),
            })
        return out
    except Exception:  # noqa: BLE001
        return []


def _save_user_presets_raw(items: list[dict[str, Any]]) -> None:
    """持久化用户自定义预设列表到 DATA_DIR/user-assets/dev-presets.json。"""
    _write_json_atomic(dev_presets_file(), {"version": 1, "items": items})


def list_presets() -> dict[str, Any]:
    """返回全部角色预设（内置+用户）、自定义规则模板与内置规则包。"""
    user_items = _load_user_presets_raw()
    user_roles = [it for it in user_items if it["kind"] == "role"]
    user_rules = [it for it in user_items if it["kind"] == "rule"]
    return {
        "role_presets": [*BUILTIN_ROLE_PRESETS, *user_roles],
        "rule_templates": user_rules,
        "rule_packs": BUILTIN_RULE_PACKS,
    }


def create_preset(
    *,
    name: str,
    kind: str,
    prompt_text: str,
    description: str = "",
    default_mode: str = "plan_first",
    rule_packs: list[str] | None = None,
    starter_prompt: str = "",
) -> dict[str, Any]:
    """新建一条用户自定义角色预设或规则模板。"""
    clean_name = str(name or "").strip()[:60]
    if not clean_name:
        raise ValueError("预设名称不能为空")
    if kind not in _PRESET_KINDS:
        raise ValueError("预设类型只支持 role（角色预设）或 rule（规则模板）")
    clean_prompt = str(prompt_text or "").strip()
    if not clean_prompt:
        raise ValueError("注入提示词 / 规则正文不能为空")
    eff_mode = default_mode if default_mode in _MODES else "plan_first"
    valid_packs = [str(x) for x in (rule_packs or []) if str(x) in _RULE_PACK_MAP]
    now = int(time.time())
    item = {
        "id": f"user-{uuid.uuid4().hex[:8]}",
        "name": clean_name,
        "kind": kind,
        "source": "user",
        "readonly": False,
        "description": str(description or "").strip()[:200],
        "default_mode": eff_mode,
        "rule_packs": valid_packs if kind == "role" else [],
        "prompt_text": clean_prompt,
        "starter_prompt": str(starter_prompt or "").strip(),
        "created_at": now,
        "updated_at": now,
    }
    items = _load_user_presets_raw()
    items.append(item)
    _save_user_presets_raw(items)
    return item


def update_preset(
    preset_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    default_mode: str | None = None,
    rule_packs: list[str] | None = None,
    prompt_text: str | None = None,
    starter_prompt: str | None = None,
) -> dict[str, Any]:
    """修改用户自定义角色预设或规则模板（内置只读预设拒绝改写）。"""
    if preset_id in _BUILTIN_ROLE_MAP or preset_id in _RULE_PACK_MAP:
        raise PermissionError("内置预设为只读资产，请使用「复制为我的预设」后再编辑")
    items = _load_user_presets_raw()
    target = next((it for it in items if it["id"] == preset_id), None)
    if target is None:
        raise FileNotFoundError(f"未找到预设：{preset_id}")

    if name is not None:
        clean_name = str(name).strip()[:60]
        if not clean_name:
            raise ValueError("预设名称不能为空")
        target["name"] = clean_name
    if description is not None:
        target["description"] = str(description).strip()[:200]
    if default_mode is not None:
        if default_mode not in _MODES:
            raise ValueError("默认执行模式只支持 plan_first 或 auto_edit")
        target["default_mode"] = default_mode
    if rule_packs is not None and target["kind"] == "role":
        target["rule_packs"] = [str(x) for x in rule_packs if str(x) in _RULE_PACK_MAP]
    if prompt_text is not None:
        clean_prompt = str(prompt_text).strip()
        if not clean_prompt:
            raise ValueError("注入提示词 / 规则正文不能为空")
        target["prompt_text"] = clean_prompt
    if starter_prompt is not None:
        target["starter_prompt"] = str(starter_prompt).strip()
    target["updated_at"] = int(time.time())
    _save_user_presets_raw(items)
    return target


def delete_preset(preset_id: str) -> bool:
    """删除用户自定义角色预设或规则模板（内置只读预设拒绝删除）。"""
    if preset_id in _BUILTIN_ROLE_MAP or preset_id in _RULE_PACK_MAP:
        raise PermissionError("内置预设为只读资产，无法删除")
    items = _load_user_presets_raw()
    new_items = [it for it in items if it["id"] != preset_id]
    if len(new_items) == len(items):
        return False
    _save_user_presets_raw(new_items)
    return True


def resolve_role_preset(role_preset_id: str | None) -> dict[str, Any]:
    """解析生效角色预设；不存在或为空时回退默认全栈二开架构师。"""
    rid = str(role_preset_id or "").strip() or "architect"
    if rid in _BUILTIN_ROLE_MAP:
        return _BUILTIN_ROLE_MAP[rid]
    for it in _load_user_presets_raw():
        if it["kind"] == "role" and it["id"] == rid:
            return it
    return _BUILTIN_ROLE_MAP["architect"]


# ---------------------------------------------------------------------------
# 四、三层提示词与规则注入拼装器
# ---------------------------------------------------------------------------

def build_effective_dev_prompt(
    *,
    mode: str = "plan_first",
    role_preset_id: str = "architect",
    rule_pack_ids: list[str] | None = None,
    custom_rule_ids: list[str] | None = None,
) -> str:
    """按「系统硬约束底座 + 主角色预设 + 内置规则包 + 自定义规则模板」拼装注入全文。"""
    eff_mode = mode if mode in _MODES else "plan_first"
    role = resolve_role_preset(role_preset_id)
    selected_packs = [pid for pid in (rule_pack_ids or []) if pid in _RULE_PACK_MAP]
    user_rules_map = {
        it["id"]: it for it in _load_user_presets_raw() if it["kind"] == "rule"
    }
    selected_custom_rules = [
        user_rules_map[cid] for cid in (custom_rule_ids or []) if cid in user_rules_map
    ]

    mode_section = (
        "## 一、当前执行模式：先出方案再动手（plan_first）\n"
        "- **默认行为**：收到新需求时，先只读排查代码、梳理调用链并输出清晰方案：\n"
        "  1. 方案概述与改动目标；2. 受影响文件清单与修改要点；3. 风险点与前置备份提醒；4. 改完后计划运行的验证命令。\n"
        "- **何时允许动手改文件**：只有当用户在本轮或后续回复中明确示意同意执行（如「确认」「按方案开始」「直接改吧」）后，才执行文件修改与验证命令。\n"
        "- 动手后务必用简体中文逐项汇报：**修改的文件列表 → 每个文件改了什么与原因 → 实跑验证命令与结果 → 是否需要刷新页面或重启后端服务**。"
        if eff_mode == "plan_first"
        else "## 一、当前执行模式：直接开发（auto_edit · 改前已自动备份快照）\n"
        "- 用户已授权你在查清上下文后直接动手完成最小化改造并运行必要验证。\n"
        "- 若需求存在高风险歧义或需破坏性变更，仍须先用几句话向用户说明并确认。\n"
        "- 收尾务必逐项列出：**修改文件与改动要点 → 实跑验证命令与结果 → 生效方式（刷新浏览器 / 重启 8620 服务）**。"
    )

    safety_section = (
        "## 二、二次开发系统硬约束（常驻不可关闭）\n"
        "1. **凭据零接触**：严禁读取、打印、拼接或硬编码 `server/.env*`、`credentials.env` 或任何真实 API Key / Token；新增环境变量必须登记 `config/env-contract.json` 并走 `qxc_credentials.py`。\n"
        "2. **引擎与数据隔离**：严禁修改或 fork `deepseek-harness` 内核；业务层只走 `server/app/engine/adapter.py`；严禁随意删除或覆盖 `data/` 下的足球研究数据库（`workbench.db`、`judgments.db`、`football.db`）。\n"
        "3. **个人资产优先**：纯定制 Prompt、Skill、角色尽量落到 `data/user-assets/`，避免被未来版本升级覆盖 `engine-assets/`。\n"
        "4. **防自杀守则**：修改完后端 Python 后，**绝对禁止在工具命令中强杀或重启当前 8620 进程**（否则会立刻切断当前 SSE 会话）；你只需运行隔离单测 / `npm run build` / `scripts/security_audit.py`，并在回答结尾告知用户「刷新页面」或「重启服务生效」。\n"
        "5. **Git 操作边界**：未经用户明确要求，禁止执行 `git commit`、`git push`、`git reset --hard`。"
    )

    role_section = (
        f"## 三、当前角色预设：{role['name']}\n"
        f"{role['prompt_text'].strip()}"
    )

    rules_blocks: list[str] = []
    for pid in selected_packs:
        rules_blocks.append(_RULE_PACK_MAP[pid]["content"])
    for cr in selected_custom_rules:
        rules_blocks.append(f"### [自定义规则模板] {cr['name']}\n{cr['prompt_text'].strip()}")

    rules_section = (
        "## 四、本会话注入的规则包与自定义规则模板\n" + "\n\n".join(rules_blocks)
        if rules_blocks
        else "## 四、本会话注入的规则包与自定义规则模板\n（当前未额外勾选专题规则包，按通用工程规范执行。）"
    )

    memory_section = (
        "## 五、二开独立记忆目录\n"
        "- 二开专属长期笔记位于 `data/dev-memory/MEMORY.md`（如设 `QXC_DATA_DIR` 则在该数据目录下），与足球研究记忆完全隔离。"
    )

    return "\n\n".join([mode_section, safety_section, role_section, rules_section, memory_section])


def prompt_fingerprint(
    *,
    mode: str = "plan_first",
    role_preset_id: str = "architect",
    rule_pack_ids: list[str] | None = None,
    custom_rule_ids: list[str] | None = None,
) -> str:
    """计算当前注入配置的内容指纹（12 位十六进制），用于驱动引擎实例按需热刷新。"""
    text = build_effective_dev_prompt(
        mode=mode,
        role_preset_id=role_preset_id,
        rule_pack_ids=rule_pack_ids,
        custom_rule_ids=custom_rule_ids,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# 五、二开独立会话 CRUD、置顶/归档与全文检索
# ---------------------------------------------------------------------------

def _session_path(session_id: str) -> Path:
    """校验并构造二开会话 JSON 文件路径，拦截路径穿越。"""
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(session_id or ""))
    if not safe_id or safe_id != str(session_id or ""):
        raise ValueError("二开会话 ID 不合法")
    return dev_sessions_dir() / f"{safe_id}.json"


def _session_summary(obj: dict[str, Any]) -> dict[str, Any]:
    """从完整会话对象提取列表展示摘要。"""
    msgs = obj.get("messages") or []
    status = "archived" if obj.get("status") == "archived" else "active"
    return {
        "id": obj["id"],
        "title": obj.get("title") or "新建二开会话",
        "mode": obj.get("mode") if obj.get("mode") in _MODES else "plan_first",
        "role_preset_id": obj.get("role_preset_id") or "architect",
        "rule_pack_ids": list(obj.get("rule_pack_ids") or []),
        "custom_rule_ids": list(obj.get("custom_rule_ids") or []),
        "pinned": bool(obj.get("pinned", False)),
        "pinned_at": int(obj.get("pinned_at") or 0),
        "status": status,
        "archived": status == "archived",
        "created_at": int(obj.get("created_at") or 0),
        "updated_at": int(obj.get("updated_at") or 0),
        "message_count": len(msgs),
    }


def list_dev_sessions(limit: int = 100) -> list[dict[str, Any]]:
    """列出二开历史会话（置顶优先，其后按更新时间倒序）。"""
    d = dev_sessions_dir()
    if not d.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for p in d.glob("*.json"):
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(obj, dict) or not obj.get("id"):
            continue
        rows.append(_session_summary(obj))
    rows.sort(
        key=lambda r: (
            1 if r["pinned"] and not r["archived"] else 0,
            r["pinned_at"] if r["pinned"] and not r["archived"] else 0,
            r["updated_at"],
        ),
        reverse=True,
    )
    return rows[:limit]


def create_dev_session(
    *,
    title: str = "",
    mode: str | None = None,
    role_preset_id: str | None = None,
    rule_pack_ids: list[str] | None = None,
    custom_rule_ids: list[str] | None = None,
) -> dict[str, Any]:
    """新建一条独立二开会话（默认先出方案 plan_first）。"""
    now = int(time.time())
    sid = f"dev-{now}-{uuid.uuid4().hex[:6]}"
    role = resolve_role_preset(role_preset_id)
    eff_mode = mode if mode in _MODES else (role.get("default_mode") or get_dev_settings()["mode"])
    eff_packs = (
        [str(x) for x in rule_packs_clean]
        if (rule_packs_clean := (rule_pack_ids if rule_pack_ids is not None else role.get("rule_packs") or ["code_map"]))
        else []
    )
    eff_packs = [x for x in eff_packs if x in _RULE_PACK_MAP]
    user_rule_ids = {it["id"] for it in _load_user_presets_raw() if it["kind"] == "rule"}
    eff_custom = [str(x) for x in (custom_rule_ids or []) if str(x) in user_rule_ids]

    session = {
        "id": sid,
        "title": (title or "").strip()[:80] or "新建二开会话",
        "mode": eff_mode,
        "role_preset_id": role["id"],
        "rule_pack_ids": eff_packs,
        "custom_rule_ids": eff_custom,
        "pinned": False,
        "pinned_at": 0,
        "status": "active",
        "created_at": now,
        "updated_at": now,
        "engine_session_id": sid,
        "messages": [],
    }
    _write_json_atomic(_session_path(sid), session)
    return session


def get_dev_session(session_id: str) -> dict[str, Any]:
    """读取单条二开会话完整对象（含全部消息）。"""
    p = _session_path(session_id)
    if not p.is_file():
        raise FileNotFoundError(f"未找到二开会话：{session_id}")
    return json.loads(p.read_text(encoding="utf-8"))


def save_dev_session(session: dict[str, Any]) -> dict[str, Any]:
    """保存二开会话对象并刷新 updated_at。"""
    p = _session_path(session["id"])
    session["updated_at"] = int(time.time())
    _write_json_atomic(p, session)
    return session


def update_dev_session(
    session_id: str,
    *,
    title: str | None = None,
    pinned: bool | None = None,
    archived: bool | None = None,
    mode: str | None = None,
    role_preset_id: str | None = None,
    rule_pack_ids: list[str] | None = None,
    custom_rule_ids: list[str] | None = None,
) -> dict[str, Any]:
    """更新二开会话元信息、管理状态或规则注入配置。"""
    session = get_dev_session(session_id)
    if title is not None:
        clean_title = str(title).strip()[:80]
        if not clean_title:
            raise ValueError("会话名称不能为空")
        session["title"] = clean_title
    if archived is not None:
        session["status"] = "archived" if archived else "active"
        if archived:
            session["pinned"] = False
            session["pinned_at"] = 0
    if pinned is not None:
        session["pinned"] = bool(pinned)
        session["pinned_at"] = int(time.time()) if pinned else 0
        if pinned:
            session["status"] = "active"
    if mode is not None:
        if mode not in _MODES:
            raise ValueError("执行模式只支持 plan_first 或 auto_edit")
        session["mode"] = mode
    if role_preset_id is not None:
        role = resolve_role_preset(role_preset_id)
        session["role_preset_id"] = role["id"]
    if rule_pack_ids is not None:
        session["rule_pack_ids"] = [str(x) for x in rule_pack_ids if str(x) in _RULE_PACK_MAP]
    if custom_rule_ids is not None:
        user_rule_ids = {it["id"] for it in _load_user_presets_raw() if it["kind"] == "rule"}
        session["custom_rule_ids"] = [str(x) for x in custom_rule_ids if str(x) in user_rule_ids]
    return save_dev_session(session)


def delete_dev_session(session_id: str) -> bool:
    """删除一条二开会话文件。"""
    p = _session_path(session_id)
    if not p.is_file():
        return False
    p.unlink()
    return True


def append_dev_message(
    session_id: str,
    *,
    role: str,
    content: str,
    reasoning: str = "",
    events: list[dict] | None = None,
    snapshot_id: str = "",
) -> dict[str, Any]:
    """追加一条已脱敏的二开会话消息，并在首条用户消息时自动命名会话标题。"""
    session = get_dev_session(session_id)
    clean_content = _scrub(content)
    clean_reasoning = _scrub(reasoning)
    msg = {
        "id": f"m-{uuid.uuid4().hex[:8]}",
        "role": role,
        "content": clean_content,
        "reasoning": clean_reasoning,
        "events": events or [],
        "snapshot_id": snapshot_id,
        "created_at": int(time.time()),
    }
    msgs = session.setdefault("messages", [])
    msgs.append(msg)
    if role == "user" and (session.get("title") in ("", "新建二开会话") or len(msgs) == 1):
        first_line = clean_content.strip().splitlines()[0] if clean_content.strip() else "二开会话"
        session["title"] = first_line[:36]
    save_dev_session(session)
    return msg


def search_dev_sessions(query: str, limit: int = 20) -> list[dict[str, Any]]:
    """按标题与消息正文关键词检索二开会话，返回命中片段列表。"""
    kw = str(query or "").strip().lower()
    if not kw:
        return []
    d = dev_sessions_dir()
    if not d.is_dir():
        return []
    results: list[dict[str, Any]] = []
    for p in d.glob("*.json"):
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(obj, dict) or not obj.get("id"):
            continue
        title = str(obj.get("title") or "新建二开会话")
        hits: list[dict[str, str]] = []
        if kw in title.lower():
            hits.append({"kind": "title", "snippet": title})
        for m in obj.get("messages") or []:
            txt = str(m.get("content") or "")
            idx = txt.lower().find(kw)
            if idx >= 0:
                start = max(0, idx - 24)
                end = min(len(txt), idx + len(kw) + 48)
                snippet = ("…" if start > 0 else "") + txt[start:end].replace("\n", " ") + ("…" if end < len(txt) else "")
                hits.append({"kind": f"msg:{m.get('role') or 'user'}", "snippet": snippet})
                if len(hits) >= 3:
                    break
        if hits:
            results.append({
                "session_id": obj["id"],
                "title": title,
                "updated_at": int(obj.get("updated_at") or 0),
                "hits": hits,
            })
    results.sort(key=lambda r: r["updated_at"], reverse=True)
    return results[:limit]
