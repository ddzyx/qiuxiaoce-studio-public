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

import logging
import re
from pathlib import Path

from ..config import ASSETS_DIR, DATA_DIR

logger = logging.getLogger(__name__)

RULES_DIR = ASSETS_DIR / "rules"
BASE_PATCH = ASSETS_DIR / "patches" / "qiuxiaoce.patch.yml"
# patches 落点经 config.DATA_DIR 推导，QXC_DATA_DIR 覆盖时随之迁移
MERGED_PATCH = DATA_DIR / "dsh_home" / "patches" / "qxc-rules-merged.patch.yml"
# 插件注册的 MCP 服务（app.plugins.mount 生成；存在时追加进 patch 列表）
PLUGIN_MCP_PATCH = DATA_DIR / "dsh_home" / "patches" / "qxc-plugins.patch.yml"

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


def load_rules_text() -> str:
    """读取全部规则文件（内置规则在前，插件规则在后，各自按文件名排序拼接）。"""
    parts: list[str] = []
    if RULES_DIR.is_dir():
        for f in sorted(RULES_DIR.glob("*.md")):
            text = _read_rule_file(f)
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


def _with_plugin_mcp(patches: tuple[str, ...]) -> tuple[str, ...]:
    """叠加「插件注册的 MCP」patch（存在才追加；永不抛异常）。"""
    try:
        if PLUGIN_MCP_PATCH.exists() and PLUGIN_MCP_PATCH.stat().st_size > 0:
            return tuple(patches) + (str(PLUGIN_MCP_PATCH),)
    except Exception:  # noqa: BLE001
        pass
    return tuple(patches)


def effective_patches() -> tuple[str, ...]:
    """返回注入 harness 的 patch 路径：有规则 → 派生 patch；否则默认。永不抛异常。"""
    try:
        base_mtime = BASE_PATCH.stat().st_mtime if BASE_PATCH.exists() else 0.0
        rule_files = sorted(RULES_DIR.glob("*.md")) if RULES_DIR.is_dir() else []
        rules_mtime = tuple((f.name, f.stat().st_mtime) for f in rule_files)
        # 插件规则与插件 MCP patch 也在指纹里：插件启停/更新后必须重新合并
        plugin_mtime = tuple((str(f), f.stat().st_mtime) for f in plugin_rule_sources() if f.exists())
        mcp_mtime = PLUGIN_MCP_PATCH.stat().st_mtime if PLUGIN_MCP_PATCH.exists() else 0.0
        key = (base_mtime, rules_mtime, plugin_mtime, mcp_mtime)
        if _CACHE["key"] == key and _CACHE["patches"] and Path(_CACHE["patches"][0]).exists():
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


def injection_status() -> dict:
    """规则实际注入状态（纯读，不生成文件），供 GUI 如实展示。

    判据：派生 patch 存在且不旧于基础 patch 与全部规则文件——
    覆盖「从未生成」「规则改过还没重新合并」两种未生效情形。
    """
    rule_files = sorted(RULES_DIR.glob("*.md")) if RULES_DIR.is_dir() else []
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
