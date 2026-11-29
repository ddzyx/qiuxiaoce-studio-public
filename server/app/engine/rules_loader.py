"""全局规则注入：engine-assets/rules/*.md → 引擎 system prompt（官方扩展点，不改内核）。

机制：dsh 的 system prompt 来自 profile patch（qiuxiaoce.patch.yml 覆盖
@deepseek-ai/dsh-system-prompt 的 personaPrefix）。本模块把规则正文拼接进
personaPrefix，生成「派生 patch」落到 data/dsh_home/patches/（运行时数据，
gitignore），随 DeepSeekHarness(patches=...) 注入——基础 patch 资产保持
原样，规则目录为空或合并失败时回退默认 patch（不阻塞引擎启动）。

规则来源两部分，都进同一个 personaPrefix：
1. 内置规则 engine-assets/rules/*.md（随版本发布，只读）；
2. 已启用插件贡献的规则（app.plugins.mount.plugin_rule_files，落数据目录）。
另外把插件注册的 MCP 服务 patch（qxc-plugins.patch.yml，由插件挂载层生成）追加进
patch 列表：插件启停/更新后该文件会重写，缓存按它的 mtime 失效。

合并用文本级替换（不依赖 yaml 库）：只把 system-prompt 条目里那一行
`personaPrefix: <单行文本>` 改写成 YAML 字面量块（|），其余字节原样保留。
块内换行保留，`{{model}}` 等模板占位符不受影响。
"""

import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from .. import config as app_config
from ..config import ASSETS_DIR, DATA_DIR

logger = logging.getLogger(__name__)

RULES_DIR = ASSETS_DIR / "rules"
BASE_PATCH = ASSETS_DIR / "patches" / "qiuxiaoce.patch.yml"
# patches 落点经 config.DATA_DIR 推导，QXC_DATA_DIR 覆盖时随之迁移
MERGED_PATCH = DATA_DIR / "dsh_home" / "patches" / "qxc-rules-merged.patch.yml"
# 插件注册的 MCP 服务（app.plugins.mount 生成；存在时追加进 patch 列表）
PLUGIN_MCP_PATCH = DATA_DIR / "dsh_home" / "patches" / "qxc-plugins.patch.yml"
# 非 DeepSeek 官方网关或关闭联网核实时，禁用 dsh 内置 web_search（避免拿非 DeepSeek 密钥打 DeepSeek 端点报 401）
WEB_TOOL_PATCH = DATA_DIR / "dsh_home" / "patches" / "qxc-web-tool.patch.yml"

# 无规则/合并失败时的回退：与 dsh_runner 的默认一致（MCP 挂载 + persona + 多供应商）
DEFAULT_PATCHES = (str(BASE_PATCH),)

_PERSONA_PREFIX_RE = re.compile(r"^(?P<indent>\s*)personaPrefix:(?P<value>.*)$", re.M)

# 缓存：规则/基础 patch 未变化时跳过重复生成（mtime 指纹）
_CACHE: dict = {"key": None, "patches": None}


def plugin_rule_sources() -> list[Path]:
    """已启用插件贡献的规则文件；插件层不可用时返回空列表（不阻塞引擎启动）。"""
    try:
        from ..plugins import mount

        return list(mount.plugin_rule_files())
    except Exception:  # noqa: BLE001
        logger.exception("插件规则读取失败，本次只注入内置规则")
        return []


def _read_rule_file(path: Path) -> str:
    """读一个规则文件（失败只记日志，不让整轮规则注入失败）。"""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        logger.warning("规则文件读取失败，已跳过: %s", path)
        return ""


def _effective_rule_path(builtin_path: Path) -> Path:
    """若存在该内置规则的本地覆写文件则返回覆写路径，否则返回内置原件路径。"""
    try:
        from ..services import asset_override_service

        ov = asset_override_service.rule_override_file(builtin_path.name)
        if ov is not None:
            return ov
    except Exception:  # noqa: BLE001
        pass
    return builtin_path


def load_rules_text() -> str:
    """读取全部规则文件（内置规则优先套用本地覆写，插件规则在后，各自按文件名排序拼接）。"""
    parts: list[str] = []
    if RULES_DIR.is_dir():
        for f in sorted(RULES_DIR.glob("*.md")):
            text = _read_rule_file(_effective_rule_path(f))
            if text:
                parts.append(text)
    for f in plugin_rule_sources():
        text = _read_rule_file(f)
        if text:
            parts.append(text)
    return "\n\n".join(parts)


def _build_merged_text(base_text: str, rules_text: str) -> str | None:
    """把规则文本并入 personaPrefix，返回合并后的 patch 全文；找不到注入点返回 None。"""
    m = _PERSONA_PREFIX_RE.search(base_text)
    if not m:
        return None
    indent = m.group("indent")
    original = m.group("value").strip()
    combined = f"{original}\n\n{rules_text.strip()}"
    # YAML 字面量块：内容行缩进 = 键缩进 + 2；空行保持为空
    block = "\n".join(f"{indent}  {ln}" if ln else "" for ln in combined.splitlines())
    replacement = f"{indent}personaPrefix: |\n{block}"
    return base_text[: m.start()] + replacement + base_text[m.end():]


_WEB_TOOL_DISABLE_PATCH_YAML = (
    "# 非 DeepSeek 官方网关或关闭联网开关时，关闭 dsh 内置 web_search（保留 web_fetch），改由跨模型 MCP web_search 承担\n"
    "- id: tool-web\n"
    "  name: '@deepseek-ai/dsh-tool-web'\n"
    "  config:\n"
    "    search: false\n"
    "    fetch: true\n"
)


def _read_llm_file_dict() -> dict:
    """读取当前数据根的 llm.json（只读非机密网关配置，失败返回空 dict）。"""
    try:
        cfg_file = Path(app_config.DATA_DIR) / "config" / "llm.json"
        if cfg_file.is_file():
            obj = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj
    except Exception:  # noqa: BLE001
        pass
    return {}


def should_enable_dsh_builtin_web_search() -> bool:
    """是否允许启用 dsh 原生 DeepSeek 联网搜索插件。

    dsh 内置 @deepseek-ai/dsh-web-search-deepseek 固定使用 DEEPSEEK_API_KEY 请求
    https://api.deepseek.com/anthropic/v1/messages。仅当「联网核实开启」且生效网关确实为
    DeepSeek 官方（provider=deepseek-official 且主机名为 api.deepseek.com/*.deepseek.com）时保留，
    其他模型网关（如 Kimi Coding、智谱、通义、OpenCode、自定义网关）一律关闭以免报 HTTP 401。
    """
    file_cfg = _read_llm_file_dict()
    if not bool(file_cfg.get("web_search_enabled", True)):
        return False

    base_url = str(file_cfg.get("base_url") or os.environ.get("QXC_LLM_BASE_URL") or "").strip()
    host = (urlsplit(base_url).hostname or "").lower() if base_url else ""
    explicit_provider = str(file_cfg.get("provider") or "").strip()
    if explicit_provider:
        provider = explicit_provider
    elif host and host != "opencode.ai" and not host.endswith(".opencode.ai"):
        provider = "deepseek-official"
    else:
        provider = (os.environ.get("QXC_LLM_PROVIDER") or "deepseek-official").strip()

    if provider != "deepseek-official":
        return False
    return host == "api.deepseek.com" or host.endswith(".deepseek.com")


def web_tool_override_patch(patches_dir: Path | None = None) -> str | None:
    """按当前网关配置按需生成/返回关闭 dsh 原生 web_search 的 patch 路径。"""
    if should_enable_dsh_builtin_web_search():
        return None
    target_dir = patches_dir if patches_dir is not None else WEB_TOOL_PATCH.parent
    target = target_dir / WEB_TOOL_PATCH.name
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_text(encoding="utf-8") != _WEB_TOOL_DISABLE_PATCH_YAML:
            target.write_text(_WEB_TOOL_DISABLE_PATCH_YAML, encoding="utf-8")
        return str(target)
    except Exception:  # noqa: BLE001
        logger.exception("生成 dsh tool-web 覆写补丁失败")
        return None


def _with_plugin_mcp(patches: tuple[str, ...]) -> tuple[str, ...]:
    """叠加「插件注册的 MCP」与「非 DeepSeek 禁用原生 web_search」patch（存在才追加；永不抛异常）。"""
    out = list(patches)
    try:
        if PLUGIN_MCP_PATCH.exists() and PLUGIN_MCP_PATCH.stat().st_size > 0:
            out.append(str(PLUGIN_MCP_PATCH))
    except Exception:  # noqa: BLE001
        pass
    web_patch = web_tool_override_patch(MERGED_PATCH.parent)
    if web_patch:
        out.append(web_patch)
    return tuple(out)


def effective_patches() -> tuple[str, ...]:
    """返回注入 harness 的 patch 路径：有规则 → 派生 patch；否则默认。永不抛异常。"""
    try:
        base_mtime = BASE_PATCH.stat().st_mtime if BASE_PATCH.exists() else 0.0
        rule_files = [_effective_rule_path(f) for f in sorted(RULES_DIR.glob("*.md"))] if RULES_DIR.is_dir() else []
        rules_mtime = tuple((f.name, str(f), f.stat().st_mtime) for f in rule_files)
        # 插件规则与插件 MCP patch 也在指纹里：插件启停/更新后必须重新合并
        plugin_mtime = tuple((str(f), f.stat().st_mtime) for f in plugin_rule_sources() if f.exists())
        mcp_mtime = PLUGIN_MCP_PATCH.stat().st_mtime if PLUGIN_MCP_PATCH.exists() else 0.0
        builtin_search = should_enable_dsh_builtin_web_search()
        key = (base_mtime, rules_mtime, plugin_mtime, mcp_mtime, builtin_search)
        if _CACHE["key"] == key and _CACHE["patches"] and all(Path(p).exists() for p in _CACHE["patches"]):
            return _CACHE["patches"]

        rules = load_rules_text()
        if not rules.strip() or not BASE_PATCH.exists():
            patches = _with_plugin_mcp(DEFAULT_PATCHES)
            _CACHE["key"], _CACHE["patches"] = key, patches
            return patches
        merged = _build_merged_text(BASE_PATCH.read_text(encoding="utf-8"), rules)
        if merged is None:
            logger.warning("patch 中未找到 personaPrefix 注入点，规则未生效（回退默认 patch）")
            patches = _with_plugin_mcp(DEFAULT_PATCHES)
            _CACHE["key"], _CACHE["patches"] = key, patches
            return patches
        MERGED_PATCH.parent.mkdir(parents=True, exist_ok=True)
        MERGED_PATCH.write_text(merged, encoding="utf-8")
        patches = _with_plugin_mcp((str(MERGED_PATCH),))
        _CACHE["key"], _CACHE["patches"] = key, patches
        return patches
    except Exception:  # noqa: BLE001
        logger.exception("规则 patch 生成失败，回退默认 patch")
        return DEFAULT_PATCHES


def effective_patches_for_session(wb_session_id: int | None) -> tuple[str, ...]:
    """为指定工作台会话生成带 ?qxc_session_id=&qxc_caller=session_agent 的专属 MCP patch。"""
    base_patches = effective_patches()
    if wb_session_id is None or int(wb_session_id) <= 0:
        return base_patches
    sid = int(wb_session_id)
    try:
        main_path = Path(base_patches[0])
        raw = main_path.read_text(encoding="utf-8")
        target = "url: http://127.0.0.1:8601/mcp"
        if target not in raw:
            return base_patches
        session_url = f"url: http://127.0.0.1:8601/mcp?qxc_session_id={sid}&qxc_caller=session_agent"
        patched = raw.replace(target, session_url, 1)
        out_path = DATA_DIR / "dsh_home" / "patches" / f"qxc-session-{sid}.patch.yml"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not out_path.is_file() or out_path.read_text(encoding="utf-8") != patched:
            out_path.write_text(patched, encoding="utf-8")
        return (str(out_path), *base_patches[1:])
    except Exception:  # noqa: BLE001
        logger.warning("生成会话 %s 专属 MCP patch 失败，回退公共 patch", sid)
        return base_patches


def injection_status() -> dict:
    """规则实际注入状态（纯读，不生成文件），供 GUI 如实展示。

    判据：派生 patch 存在且不旧于基础 patch 与全部规则文件——
    覆盖「从未生成」「规则改过还没重新合并」两种未生效情形。
    """
    rule_files = [_effective_rule_path(f) for f in sorted(RULES_DIR.glob("*.md"))] if RULES_DIR.is_dir() else []
    plugin_files = [f for f in plugin_rule_sources() if f.exists()]
    if not rule_files and not plugin_files:
        return {"injected": False, "reason": "规则目录为空且没有插件规则，引擎使用基础配置"}
    if not MERGED_PATCH.exists():
        return {"injected": False, "reason": "规则尚未合并，将在下次新建推演时生效"}
    newest_src = max(
        [BASE_PATCH.stat().st_mtime if BASE_PATCH.exists() else 0.0]
        + [f.stat().st_mtime for f in rule_files + plugin_files]
    )
    if MERGED_PATCH.stat().st_mtime < newest_src:
        return {"injected": False, "reason": "规则已更新，将在下次新建推演时重新合并生效"}
    return {
        "injected": True,
        "reason": "已合并进引擎 system prompt（新建推演会话生效）",
        "rule_count": len(rule_files) + len(plugin_files),
    }
