"""报告模板（提示词资产）的读写：内置只读 + 插件扩展只读 + 用户自建可改。

所属：球小策 Studio 后端（app/services）。职责：
- 解析 `engine-assets/report-prompts/<key>.md`（内置，随发行版分发、运行时只读）、
  已启用 L1 插件声明的 `components.report_prompts`（插件扩展，运行时只读）与
  `<数据根>/user-assets/report-prompts/<key>.md`（用户自建，随 QXC_DATA_DIR 迁移、永不入库）；
- 提供给 `/api/report/templates` 的清单（含正文）与预设菜单定义；
- 生成本轮直连调用的 system 提示词正文。

文件格式：YAML 风格的最小 frontmatter（只认 name/title/description/needs_pack/pack_kind
五个键，值都不带引号）+ 正文。刻意不引入 yaml 依赖：模板是给人写的短文档，
解析失败时要能静默跳过单个文件而**不**影响其它模板（其中一个格式坏了不能让整页打不开）。

口径：
- 内置 4 份 = prematch（赛前）/ intel（伤停与临场）/ postmatch（赛后复盘）/ plain（通俗解读）；
- `needs_pack: true` 表示没挂数据包就不能用该模板出报告（后端直接拒，不让模型凭空编数据）；
- `pack_kind` 决定模板期望的数据包视角（prematch / postmatch / intel / plain）。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .. import config as cfg
from .session_service import coerce_epoch

# 内置/用户目建模板目录（不在导入时定格：测试与部署会改 config.ASSETS_DIR）
BUILTIN_DIRNAME = "report-prompts"
USER_DIRNAME = "report-prompts"

# 预设菜单（前端输入框旁的四个按钮）：key 与内置模板一一对应，
# 与 builtin_prompts.BUILTIN_PROMPTS（历史快捷指令 chips）是两条并存的路——
# 快捷指令是"一句话提问模板"，菜单是"一键出报告"的固定产出，互不替代。
MENU: tuple[dict, ...] = (
    {"key": "prematch", "title": "赛前分析", "needs_pack": True, "pack_kind": "prematch",
     "description": "选一场未开赛的比赛，出赛前研究报告"},
    {"key": "intel", "title": "伤停与临场", "needs_pack": True, "pack_kind": "intel",
     "description": "聚焦伤停、首发与突发情报的临场核实"},
    {"key": "postmatch", "title": "赛后复盘", "needs_pack": True, "pack_kind": "postmatch",
     "description": "用赛后数据复盘，已有赛前报告时逐条对照"},
    {"key": "plain", "title": "通俗解读", "needs_pack": False, "pack_kind": "plain",
     "description": "把会话里已有的报告改写成通俗解读或 60 秒口播稿"},
)
DEFAULT_TEMPLATE = "prematch"
# 允许的 pack_kind（用户自建模板校验用）
PACK_KINDS = ("prematch", "intel", "postmatch", "plain")
# 模板 key 规则：小写字母数字与连字符（与文件名字面量一致，便于定位到具体文件）
KEY_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MIN_BODY = 20
MAX_BODY = 20000


class ReportTemplateError(ValueError):
    """模板不合法（内容/取值/命名），文案面向用户可读，由路由层映射成错误码。"""


def builtin_dir() -> Path:
    """内置模板目录（engine-assets/report-prompts）。"""
    return Path(cfg.ASSETS_DIR) / BUILTIN_DIRNAME


def user_dir() -> Path:
    """用户自建模板目录（<数据根>/user-assets/report-prompts）。"""
    return Path(cfg.USER_ASSETS_DIR) / USER_DIRNAME


def _split_frontmatter(text: str) -> tuple[dict, str]:
    """拆出 frontmatter 与正文。

    Args:
        text: 模板文件全文。

    Returns:
        (meta, body)。没有 frontmatter 时 meta 为空 dict、body 是全文。
        只支持形如 `key: value` 的单行键值，且值原样（去掉两端空白）返回。
    """
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    meta: dict = {}
    end = None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end = i
            break
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip().lower()] = value.strip()
    if end is None:
        return {}, text.strip()
    return meta, "\n".join(lines[end + 1:]).strip()


def _truthy(value: object, default: bool = False) -> bool:
    """把 frontmatter 里的 true/false/1/0/yes/no 转成布尔（其它取值按默认）。"""
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    if text in ("true", "1", "yes", "y", "是"):
        return True
    if text in ("false", "0", "no", "n", "否"):
        return False
    return default


def _builtin_override_file(key: str) -> Path | None:
    """容错查找内置报告模板的本地覆写文件（user-assets/overrides/report-prompts/<key>.md）。"""
    try:
        from . import asset_override_service

        return asset_override_service.report_template_override_file(key)
    except Exception:  # noqa: BLE001
        return None


def _read_template(path: Path, source: str, plugin_id: str | None = None,
                   *, customized: bool = False) -> dict | None:
    """读一个模板文件并规范化；文件读不了或格式不完整时返回 None（单份坏掉不拖垮列表）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    meta, body = _split_frontmatter(text)
    if not body:
        return None
    key = (meta.get("name") or path.stem).strip() or path.stem
    pack_kind = (meta.get("pack_kind") or "").strip().lower() or "prematch"
    if pack_kind not in PACK_KINDS:
        pack_kind = "prematch"
    return {
        "key": key,
        "title": (meta.get("title") or key).strip(),
        "description": (meta.get("description") or "").strip(),
        "needs_pack": _truthy(meta.get("needs_pack"), pack_kind in ("prematch", "intel", "postmatch")),
        "pack_kind": pack_kind,
        "source": source,
        "plugin_id": plugin_id,
        "readonly": source != "user",
        "editable": source == "user",
        "customized": customized,
        "body": body,
    }


def _plugin_template_files() -> list[tuple[str, Path]]:
    """收集已启用插件挂载的报告模板文件，异常隔离防止单个插件拖垮内置模板。"""
    try:
        from ..plugins import mount as plugin_mount

        return plugin_mount.plugin_report_prompt_files()
    except Exception:
        return []


def list_templates() -> dict:
    """全部模板（按 用户 > 内置 > 插件 优先级去重合并）+ 预设 4 项菜单定义。

    Returns:
        {"templates": [{key,title,description,needs_pack,pack_kind,source,plugin_id,readonly,editable,body}],
         "menu": [{key,title,needs_pack,pack_kind,description}],
         "default": 默认模板 key,
         "builtin_dir": 内置目录, "user_dir": 用户目录}
    """
    candidates: list[dict] = []
    # 优先级 1：用户自建模板
    if user_dir().is_dir():
        for path in sorted(user_dir().glob("*.md")):
            item = _read_template(path, "user")
            if item is not None:
                candidates.append(item)
    # 优先级 2：内置模板（支持本地覆写）
    if builtin_dir().is_dir():
        for path in sorted(builtin_dir().glob("*.md")):
            ov = _builtin_override_file(path.stem)
            item = _read_template(ov or path, "builtin", customized=ov is not None)
            if item is not None:
                candidates.append(item)
    # 优先级 3：已启用插件模板
    for pid, path in _plugin_template_files():
        item = _read_template(path, "plugin", plugin_id=pid)
        if item is not None:
            candidates.append(item)

    templates: list[dict] = []
    seen: set[str] = set()
    for item in candidates:
        if item["key"] in seen:
            continue
        seen.add(item["key"])
        templates.append(item)
    menu = []
    for entry in MENU:
        meta = next((t for t in templates if t["key"] == entry["key"]), None)
        menu.append({
            "key": entry["key"],
            "title": entry["title"],
            "needs_pack": bool(meta["needs_pack"]) if meta else entry["needs_pack"],
            "pack_kind": entry["pack_kind"],
            "description": entry["description"],
        })
    return {
        "templates": templates,
        "menu": menu,
        "default": DEFAULT_TEMPLATE,
        "builtin_dir": str(builtin_dir()),
        "user_dir": str(user_dir()),
    }


def _find_in_dir(root: Path, key: str, source: str) -> dict | None:
    """按文件名或 frontmatter name 在目录下查找模板（内置模板支持本地覆写）。"""
    if not root.is_dir():
        return None
    direct = root / f"{key}.md"
    if direct.is_file():
        ov = _builtin_override_file(key) if source == "builtin" else None
        return _read_template(ov or direct, source, customized=ov is not None)
    for path in sorted(root.glob("*.md")):
        ov = _builtin_override_file(path.stem) if source == "builtin" else None
        item = _read_template(ov or path, source, customized=ov is not None)
        if item is not None and item["key"] == key:
            return item
    return None


def get_template(key: str) -> dict | None:
    """按 key 取模板（优先级：用户 > 内置 > 插件，也支持 plugin:<plugin_id>:<key>），不存在返回 None。"""
    key = (key or "").strip()
    if not key:
        return None
    if key.startswith("plugin:"):
        parts = key.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            want_pid, want_key = parts[1], parts[2]
            for pid, path in _plugin_template_files():
                if pid != want_pid:
                    continue
                item = _read_template(path, "plugin", plugin_id=pid)
                if item is not None and (item["key"] == want_key or path.stem == want_key):
                    return item
        return None
    for root, source in ((user_dir(), "user"), (builtin_dir(), "builtin")):
        hit = _find_in_dir(root, key, source)
        if hit is not None:
            return hit
    for pid, path in _plugin_template_files():
        item = _read_template(path, "plugin", plugin_id=pid)
        if item is not None and (item["key"] == key or path.stem == key):
            return item
    return None


def is_builtin(key: str) -> bool:
    """该 key 是否撞上内置模板（内置只读，用户不能覆盖）。"""
    return (builtin_dir() / f"{(key or '').strip()}.md").is_file()


def validate_key(key: str) -> str:
    """校验模板 key（小写字母数字与连字符，1-64 位）。

    Raises:
        ReportTemplateError: 命名不合规。
    """
    key = (key or "").strip()
    if not key or len(key) > 64 or not KEY_RE.match(key):
        raise ReportTemplateError(
            "模板 key 只能是 1-64 位小写字母、数字与连字符（如 my-prematch）")
    return key


def validate_body(body: str) -> str:
    """校验模板正文长度（20-20000 字）。

    Raises:
        ReportTemplateError: 长度不合规。
    """
    body = (body or "").strip()
    if len(body) < MIN_BODY:
        raise ReportTemplateError(f"模板正文至少 {MIN_BODY} 字（当前 {len(body)} 字）")
    if len(body) > MAX_BODY:
        raise ReportTemplateError(f"模板正文最多 {MAX_BODY} 字（当前 {len(body)} 字）")
    return body


def save_user_template(key: str, body: str, *, title: str = "", description: str = "",
                       needs_pack: bool = True, pack_kind: str = "prematch") -> dict:
    """新建或覆盖一份用户自建模板（写数据根，永不入库）。

    Args:
        key: 模板 key（不可与内置同名）。
        body: 正文（不含 frontmatter，由本函数负责写入）。
        title / description / needs_pack / pack_kind: 展示与行为元信息。

    Raises:
        ReportTemplateError: key 非法、撞内置模板、正文不合规、pack_kind 非法。
    """
    key = validate_key(key)
    if is_builtin(key):
        raise ReportTemplateError(f"内置模板 {key} 只读，请换一个 key 新建")
    body = validate_body(body)
    kind = (pack_kind or "prematch").strip().lower()
    if kind not in PACK_KINDS:
        raise ReportTemplateError(f"pack_kind 只能是 {' / '.join(PACK_KINDS)}")
    root = user_dir()
    root.mkdir(parents=True, exist_ok=True)
    safe_title = " ".join(str(title or key).replace("\r", " ").replace("\n", " ").split()) or key
    safe_desc = " ".join(str(description or "").replace("\r", " ").replace("\n", " ").split())
    head = [
        "---",
        f"name: {key}",
        f"title: {safe_title}",
        f"description: {safe_desc}",
        f"needs_pack: {'true' if needs_pack else 'false'}",
        f"pack_kind: {kind}",
        "---",
        "",
    ]
    tmp = root / f".{key}.md.tmp"
    tmp.write_text("\n".join(head) + body + "\n", encoding="utf-8")
    target = root / f"{key}.md"
    tmp.replace(target)
    item = _read_template(target, "user")
    return item or {"key": key, "title": title or key, "body": body, "source": "user"}


def delete_user_template(key: str) -> bool:
    """删除一份用户自建模板，返回是否存在（内置模板由调用方先行拒绝）。

    Raises:
        ReportTemplateError: key 非法（含路径分隔符等越界写法）。
    """
    key = validate_key(key)
    path = user_dir() / f"{key}.md"
    if not path.is_file():
        return False
    path.unlink()
    return True


def template_prompt(key: str | None) -> dict:
    """取本轮要用的模板（含正文），缺失时回退默认模板。

    Args:
        key: 模板 key；None/空表示用默认（prematch）。

    Returns:
        {"key","title","needs_pack","pack_kind","body","source"}；连默认模板都读不到时
        body 为一句兜底说明（宁可让模型看到"没拿到模板"，也不要静默用空提示词生成）。

    Raises:
        ReportTemplateError: 明确指定了 key 但该模板不存在或读不出来。
    """
    want = (key or "").strip() or DEFAULT_TEMPLATE
    item = get_template(want)
    if item is None:
        if (key or "").strip():
            raise ReportTemplateError(f"报告模板不存在：{want}")
        return {
            "key": DEFAULT_TEMPLATE, "title": "赛前分析", "needs_pack": True,
            "pack_kind": "prematch", "source": "missing",
            "body": f"（内置报告模板缺失：{builtin_dir() / (DEFAULT_TEMPLATE + '.md')} 读取不到。"
                    "请只用会话中已挂数据包的字段作答，缺失项写「暂无」，不要编造数据。）",
        }
    return item


def menu() -> list[dict]:
    """预设菜单定义（前端输入框旁菜单用；含 needs_pack 供前端判断是否先弹选比赛）。"""
    return [dict(entry) for entry in MENU]


def _extract_custom_fields(pack: dict) -> dict:
    """从标准数据包提取 custom_fields（兼容顶层与 fixture 子对象）。"""
    cf = pack.get("custom_fields")
    if isinstance(cf, dict):
        return dict(cf)
    fixture = pack.get("fixture")
    if isinstance(fixture, dict) and isinstance(fixture.get("custom_fields"), dict):
        return dict(fixture["custom_fields"])
    return {}


def pack_meta_summary(pack: dict | None) -> dict:
    """从标准数据包提取展示用摘要（会话卡片与事件载荷共用）。

    数据包字段以主项目为准且是**扁平结构**：title / home_name / away_name / kickoff，
    外加 Studio 补的 pack_meta（spec / source / fixture_id / missing / is_full_pack /
    custom_field_defs）。

    Args:
        pack: qxc.matchpack.v1 数据包（可为 None）。

    Returns:
        {"fixture_id","title","source","missing_count","built_at","is_full_pack",
         "home_name","away_name","kickoff","custom_fields","custom_field_defs"}；
        字段缺失时给空串/0/{}，不抛异常（前端按空值显示「暂无」）。
    """
    pack = pack or {}
    meta = pack.get("pack_meta") or {}
    home = str(pack.get("home_name") or "")
    away = str(pack.get("away_name") or "")
    title = str(pack.get("title") or (f"{home} vs {away}" if home or away else ""))
    custom_field_defs = meta.get("custom_field_defs")
    if not isinstance(custom_field_defs, dict):
        custom_field_defs = {}
    return {
        "fixture_id": str(meta.get("fixture_id") or pack.get("fixture_id") or ""),
        "title": title,
        "source": str(meta.get("source") or ""),
        "missing_count": len(meta.get("missing") or []),
        "built_at": coerce_epoch(meta.get("built_at"), 0),
        "is_full_pack": bool(meta.get("is_full_pack")),
        "home_name": home,
        "away_name": away,
        "kickoff": str(pack.get("kickoff") or ""),
        "custom_fields": _extract_custom_fields(pack),
        "custom_field_defs": custom_field_defs,
    }


def dumps_pack(pack: dict) -> str:
    """数据包转紧凑 JSON 文本（拼进 system 提示词用；中文不转义，便于模型读中文队名）。"""
    return json.dumps(pack, ensure_ascii=False, separators=(",", ":"))


# 冻结判断时留存的「关键字段摘要」白名单：只要这些标量，不要把整包（20~40KB）写进判断库。
SNAPSHOT_SCALARS = (
    "title", "fixture_id", "league_id", "league_name", "season_year", "kickoff",
    "round", "venue_name", "home_team_id", "away_team_id", "home_name", "away_name",
)
# 赛季统计摘要保留的子字段（每队 8 个数字，够复核冻结时的强弱判断）
SNAPSHOT_STAT_KEYS = ("matches", "wins", "draws", "losses", "gf", "ga", "avg_gf", "avg_ga")
# 交锋摘要保留的子字段
SNAPSHOT_H2H_KEYS = ("games_played", "home_wins", "draws", "away_wins", "avg_goals_total")
# pack_meta 里值得留存的键（missing 只留前 20 项，避免快照被缺失清单撑大）
SNAPSHOT_META_KEYS = ("spec", "source", "source_plugin", "fixture_id", "built_at",
                      "is_full_pack", "notes")


def pack_snapshot_summary(pack: dict | None) -> dict:
    """从标准数据包提取「冻结判断要留存的快照」（pack_meta + 关键字段摘要）。

    为什么不存整包：data_snapshot 是赛前事实的复核凭据，写进判断库（sqlite 单表）后会被
    列表接口反复读出；整包 20~40KB 既撑大库也让复盘页面变慢。这里只留能够复现"当时看到
    什么强弱/交锋/赛程"的那几个数字，取不到的字段一律不写（不写 0、不写空串）。

    Args:
        pack: qxc.matchpack.v1 数据包（可为 None）。

    Returns:
        {"pack_meta": {...}, "fields": {...}, "season_stats": {...}, "h2h": {...},
         "custom_fields": {...}}；取不到的块整体省略。
    """
    pack = pack or {}
    meta = pack.get("pack_meta") or {}
    snapshot: dict = {}
    meta_out = {key: meta.get(key) for key in SNAPSHOT_META_KEYS if meta.get(key) is not None}
    missing = meta.get("missing")
    if isinstance(missing, list):
        meta_out["missing"] = [str(x) for x in missing[:20]]
        meta_out["missing_count"] = len(missing)
    if isinstance(meta.get("custom_field_defs"), dict) and meta["custom_field_defs"]:
        meta_out["custom_field_defs"] = meta["custom_field_defs"]
    if meta_out:
        snapshot["pack_meta"] = meta_out
    fields = {key: pack[key] for key in SNAPSHOT_SCALARS if pack.get(key) is not None}
    if fields:
        snapshot["fields"] = fields
    custom_fields = _extract_custom_fields(pack)
    if custom_fields:
        snapshot["custom_fields"] = custom_fields
    stats: dict = {}
    for side, label in (("home_stats", "home"), ("away_stats", "away")):
        block = pack.get(side)
        if not isinstance(block, dict):
            continue
        picked = {key: block[key] for key in SNAPSHOT_STAT_KEYS if block.get(key) is not None}
        if picked:
            stats[label] = picked
    if stats:
        snapshot["season_stats"] = stats
    h2h = pack.get("h2h_ext") or pack.get("h2h")
    if isinstance(h2h, dict):
        picked = {key: h2h[key] for key in SNAPSHOT_H2H_KEYS if h2h.get(key) is not None}
        if picked:
            snapshot["h2h"] = picked
    return snapshot


def now_text() -> str:
    """当前北京时间文本（提示词里的「当前时间」，避免模型用训练截止时间当今天）。"""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime())
