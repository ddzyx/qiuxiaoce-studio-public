"""dsh 引擎适配器实现：DeepSeekHarness 子进程池。

设计要点：
- 实例池：按 (session_id 归属的 harness key) 复用子进程，同会话多轮延续上下文；
- 同步 SDK 调用统一用 asyncio.to_thread 包装，线程锁防同实例并发；
- 子进程异常即丢弃实例，下次调用自动重建（自愈）；
- stop 首版实现为销毁该会话的 harness 实例（杀子进程即中止），
  待 SDK 提供原生取消机制后优化。
"""

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from ..config import ASSETS_DIR, DATA_DIR, USER_AGENTS_DIR
from .adapter import EngineAdapter, EngineResult, EventCallback
from .events import EngineEvent
from .rules_loader import DEFAULT_PATCHES, effective_patches, effective_patches_for_session

logger = logging.getLogger(__name__)

# 引擎数据目录（dsh home 与工作区），运行时生成，gitignore。
# 经 config.DATA_DIR 推导：QXC_DATA_DIR 覆盖时随之迁移，测试不会污染真实 data/。
DSH_HOME = DATA_DIR / "dsh_home"
WORKSPACE_ROOT = DATA_DIR / "workspace"
ENGINE_ASSETS = ASSETS_DIR
# 角色档案在工作区内的镜像目录名（read 工具只能读到工作区内的文件）
AGENT_ROLES_DIRNAME = "agent-roles"
# 官方扩展点 patch 路径统一收口在 rules_loader：
# DEFAULT_PATCHES = 基础 patch（persona + MCP 挂载 + 多供应商），
# effective_patches() = 拼入全局规则后的派生 patch（无规则/失败时回退基础）。


def _telemetry_env() -> dict[str, str]:
    """遥测治理（隐私 D10 平移）：仅在 data/config/privacy.json 显式开启时放行。

    默认返回 DSH_TELEMETRY_DISABLED=1，随 harness 子进程环境注入。
    反向坑（2026-10-05 深查）：SDK 用 os.environ.copy() 后 update(本 dict)，
    返回空 dict 清不掉父进程里已有的禁用变量——用户改回「开启」后仍被禁用。
    故开启时显式 pop 掉父环境残留键，确保开关双向都真实生效。
    """
    import json

    from ..config import PRIVACY_FILE

    enabled = False
    try:
        enabled = bool(json.loads(PRIVACY_FILE.read_text(encoding="utf-8")).get("telemetry_enabled", False))
    except Exception:  # noqa: BLE001
        pass
    if enabled:
        os.environ.pop("DSH_TELEMETRY_DISABLED", None)
        return {}
    return {"DSH_TELEMETRY_DISABLED": "1"}


def _engine_env() -> dict[str, str]:
    """引擎子进程的追加环境：遥测开关 + 契约里声明注入给引擎的密钥。

    机密不再载入后端进程环境（见 qxc_credentials.load_into_environ），而 provider 配置
    以 apiKeyEnv 引用环境变量名（如 CPA_API_KEY），因此按契约 inject=engine 现读现注入。
    """
    from qxc_credentials import injected_env

    return {**injected_env("engine"), **_telemetry_env()}


def _ensure_asset_links():
    """准备引擎资产挂载（幂等）。

    - skills：DSH_HOME/skills 是「链接农场」（真实目录 + 逐项软链），逐项指向内置
      engine-assets/skills、用户 data/user-assets/skills、已启用插件三来源（dsh
      skill-filesystem 扫描 DSH_HOME 根的直接子项，E2 已验证；只读加载，不经沙箱写入）；
    - memory：实体放工作区 cwd/memory（football-memory skill 约定 + 沙箱按 realpath
      校验，软链出界会被判只读——E5 实测踩坑）。engine-assets/memory 仅作首次种子，
      目标为空时复制；之后记忆读写全在工作区（运行时数据，gitignore）。
    """
    import shutil

    DSH_HOME.mkdir(parents=True, exist_ok=True)
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)

    # 用户自建资产若还停在旧布局（engine-assets/skills 下带 .qxc-user 标记的目录、
    # 或 user-agents 下的自制角色），先一次性迁到数据根 user-assets/ 再挂载：
    # 迁移前挂载会把用户技能漏掉（引擎只读农场，engine-assets 里的用户资产算内置）。
    try:
        from ..services import workshop_service

        workshop_service.ensure_user_assets_ready()
    except Exception:  # noqa: BLE001
        logger.exception("用户资产就绪检查失败（自建 Skill 可能未挂载）")

    # 技能挂载：由「整目录软链」改为「链接农场」（真实目录 + 逐项软链）——
    # 内置技能软链到 engine-assets，用户自建技能软链到 data/user-assets/skills，
    # 插件提供的技能软链到 data/plugins/<id>/current（L2 的 patch 也在同一次挂载里重写）。
    # dsh 发现「扫描根的直接子项」；逐项软链的发现行为已 spike 实测通过。
    skills_root = DSH_HOME / "skills"
    if skills_root.is_symlink():
        # 旧版是整目录软链；先摘掉再改真实目录，否则会往 engine-assets 源目录里写软链
        try:
            skills_root.unlink()
        except OSError:
            logger.warning("移除旧 skills 软链失败: %s", skills_root)
    try:
        skills_root.mkdir(parents=True, exist_ok=True)
        from ..plugins import mount as plugins_mount

        plugins_mount.mount_all()
    except Exception:  # noqa: BLE001
        logger.exception("技能链接农场构建失败（已启用插件的技能可能未挂载）")

    memory_dir = WORKSPACE_ROOT / "memory"
    seed_dir = ENGINE_ASSETS / "memory"
    memory_dir.mkdir(parents=True, exist_ok=True)
    if seed_dir.exists():
        for f in seed_dir.glob("*.md"):
            dst = memory_dir / f.name
            if not dst.exists():
                shutil.copy2(f, dst)
            elif f.name == "MEMORY.md" and dst.read_text(encoding="utf-8").strip() == "# MEMORY":
                # 老安装的首版种子只有一行标题（无实质内容），模板升级时安全替换；
                # 用户已写入任何内容的索引不碰
                shutil.copy2(f, dst)

    # 数据字典镜像：清洗/对齐 Skill 要在工作区内读到口径文件（引擎沙箱按 cwd
    # 校验，engine-assets 里的原件读不到）。源更新后按 mtime 重新镜像（幂等）。
    model_src = ENGINE_ASSETS / "data-model"
    if model_src.is_dir():
        model_dst = WORKSPACE_ROOT / "data-model"
        model_dst.mkdir(parents=True, exist_ok=True)
        for src in model_src.glob("*.md"):
            dst = model_dst / src.name
            if not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime:
                shutil.copy2(src, dst)

    # 角色档案镜像：主 Agent 用 read 工具取子 Agent 角色档案，而 read 的相对路径
    # 只解析到工作区（2026-10-05 探针实测：engine-assets 下的 skill 目录不可达，
    # 存量 multi-agent 技能因此读不到角色）。这里把各 Skill 的 roles/*.md 镜像到
    # agent-roles/<skill>/，源更新按 mtime 覆盖（幂等）。
    # 删除对账（2026-10-05 深查）：源角色删除后镜像必须同步删除，否则"删除"只是
    # 从面板消失、工作区旧正文仍可被引擎读到——删除不等于撤回。
    # 扫描根用「技能农场」（DSH_HOME/skills）而非 engine-assets/skills：
    # 农场同时含内置软链与能力商店安装项，商店 Agent 包的角色档案才可达
    # （旧实现只扫内置目录，商店角色包技能可见但角色档案读不到，已复现）。
    try:
        from ..services import asset_override_service, asset_routing_service

        disabled_agent_keys = asset_routing_service.disabled_agents()
        get_agent_override = asset_override_service.agent_override_file
    except Exception:  # noqa: BLE001
        disabled_agent_keys = set()
        get_agent_override = lambda _k: None  # noqa: E731

    def _mirror_needs_sync(src_file, dst_file) -> bool:
        """幂等判断镜像是否需要更新（内容未变时保持 mtime 不变，重置覆写后内容变了也能精准还原）。"""
        if not dst_file.exists():
            return True
        if src_file.stat().st_mtime > dst_file.stat().st_mtime:
            return True
        try:
            return src_file.read_bytes() != dst_file.read_bytes()
        except OSError:
            return True

    roles_dst_root = WORKSPACE_ROOT / AGENT_ROLES_DIRNAME
    live_dirs: set[str] = set()
    if skills_root.is_dir():
        for skill_dir in sorted(skills_root.iterdir()):
            roles_src = skill_dir / "roles"
            if not roles_src.is_dir():
                continue
            enabled_pairs: list[tuple[Path, str]] = []
            for orig_src in sorted(roles_src.glob("*.md")):
                role_key = f"{skill_dir.name}/{orig_src.stem}"
                if role_key in disabled_agent_keys:
                    continue
                actual_src = get_agent_override(role_key) or orig_src
                enabled_pairs.append((actual_src, orig_src.name))
            if not enabled_pairs:
                continue
            live_dirs.add(skill_dir.name)
            dst_dir = roles_dst_root / skill_dir.name
            dst_dir.mkdir(parents=True, exist_ok=True)
            live_files = {fname for _, fname in enabled_pairs}
            for actual_src, fname in enabled_pairs:
                dst = dst_dir / fname
                if _mirror_needs_sync(actual_src, dst):
                    shutil.copy2(actual_src, dst)
            # 源已删或已停用的镜像文件一并清除（含附带的 .qxc-user 等管理文件不动，只清 .md）
            for stale in sorted(dst_dir.glob("*.md")):
                if stale.name not in live_files:
                    try:
                        stale.unlink()
                    except OSError:
                        logger.warning("清理已删除或停用角色的镜像失败: %s", stale)
    # 用户自建角色（<数据根>/user-assets/agents/*.md）：与内置角色同一套镜像规则。
    # 它们不在技能农场里（农场只放 Skill 目录），故单独按数据根镜像到
    # agent-roles/user-agents/ —— 宿主 Skill 索引写的就是这个工作区路径。
    from ..services.workshop_service import USER_AGENTS_SKILL

    if USER_AGENTS_DIR.is_dir():
        role_files = [
            src
            for src in sorted(USER_AGENTS_DIR.glob("*.md"))
            if f"{USER_AGENTS_SKILL}/{src.stem}" not in disabled_agent_keys
        ]
        if role_files:
            live_dirs.add(USER_AGENTS_SKILL)
            dst_dir = roles_dst_root / USER_AGENTS_SKILL
            dst_dir.mkdir(parents=True, exist_ok=True)
            live_roles = {src.name for src in role_files}
            for src in role_files:
                dst = dst_dir / src.name
                if not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime:
                    shutil.copy2(src, dst)
            for stale in sorted(dst_dir.glob("*.md")):
                if stale.name not in live_roles:
                    try:
                        stale.unlink()
                    except OSError:
                        logger.warning("清理已删除或停用的自建角色镜像失败: %s", stale)

    # 整个 roles/ 目录都没了的 Skill（或自建角色已全部删除），其镜像目录一并清除
    if roles_dst_root.is_dir():
        for dst_dir in sorted(p for p in roles_dst_root.iterdir() if p.is_dir()):
            if dst_dir.name not in live_dirs:
                try:
                    shutil.rmtree(dst_dir)
                except OSError:
                    logger.warning("清理已删除 Skill 的角色镜像失败: %s", dst_dir)


# 引擎实例上限（每会话一个子进程）：超出后按 LRU 回收空闲实例，
# busy（在途运行）的实例绝不回收，避免杀掉正在跑的任务。
MAX_INSTANCES = 6

# 回合总超时余量。SDK 的 request_timeout_seconds 只约束单次 RPC 应答；
# 回合内等待 idle 的通知队列没有超时，模型或工具卡住会让会话无限挂起
# （2026-10-05 深查 + SDK 队列反例实证）。业务层再加一层回合总超时，
# 超时即销毁子进程——杀进程同时解除 SDK 的阻塞等待，使本轮真正结束。
ROUND_TIMEOUT_GRACE = 120.0
# 一轮（含主 Agent 等子 Agent 交付、审阅回执循环）的总时长上限。多 Agent 深度研究通常 10~20 分钟；
# 单次模型请求超时（request_timeout）只管一次调用，不能当整轮上限。可用 QXC_ROUND_TIMEOUT_SECONDS 调整。
DEFAULT_ROUND_TIMEOUT = 2400.0


def _round_timeout(request_timeout: float) -> float:
    """整轮总超时：环境变量优先，缺省 40 分钟；至少比单次请求超时多出宽限。"""
    raw = (os.environ.get("QXC_ROUND_TIMEOUT_SECONDS") or "").strip()
    try:
        value = float(raw) if raw else DEFAULT_ROUND_TIMEOUT
    except ValueError:
        value = DEFAULT_ROUND_TIMEOUT
    return max(value, request_timeout + ROUND_TIMEOUT_GRACE)


def _swallow_task_exc(task: asyncio.Task) -> None:
    """消费后台线程任务的异常，避免 'exception was never retrieved' 告警。"""
    if task.cancelled():
        return
    try:
        task.exception()
    except Exception:  # noqa: BLE001
        pass


class EngineConfigError(Exception):
    """引擎配置错误（如 LLM 凭据缺失），message 面向用户可读。"""


class EngineSessionConflict(RuntimeError):
    """原引擎会话 id 不可续（实例被 LRU 回收/引擎重启过）。

    上层据此做「上下文补偿」：换新的引擎会话 id 并注入前情摘要后重试。
    """


DEFAULT_LLM_BASE_URL = ""
DEFAULT_LLM_MODEL = ""
DEFAULT_LLM_PROVIDER = "deepseek-official"
OPENAI_COMPAT_PROVIDER = "qxc-openai"
_CREDENTIAL_HEADER_NAMES = frozenset({"authorization", "x-api-key", "api-key", "proxy-authorization"})


def _is_deepseek_official_host(base_url: str) -> bool:
    """判断网关地址主机名是否属于 DeepSeek 官方域名。"""
    raw = (base_url or "").strip()
    if not raw:
        return False
    try:
        host = (urlsplit(raw).hostname or "").lower()
    except ValueError:
        return False
    return host == "api.deepseek.com" or host.endswith(".deepseek.com")


def normalize_deepseek_dsh_base_url(base_url: str) -> str:
    """将 DeepSeek 官方 OpenAI 路径归一化为 dsh 0.2.1+ 所需的 Anthropic Messages 根路径。

    Args:
        base_url: 用户或预设配置的网关地址（如 https://api.deepseek.com/v1）。

    Returns:
        对于 DeepSeek 官方域名且路径为空或 /v1 时返回 {scheme}://{netloc}/anthropic；
        其余路径（如已显式配置 /anthropic 或 /anthropic/v1）及非官方域名原样返回。
    """
    raw = (base_url or "").strip().rstrip("/")
    if not raw:
        return "https://api.deepseek.com/anthropic"
    if not _is_deepseek_official_host(raw):
        return raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    path = (parts.path or "").rstrip("/")
    if path in ("", "/v1") and parts.scheme and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}/anthropic"
    return raw


def _write_openai_compat_provider_patch(
    patches_dir: Path,
    *,
    base_url: str,
    model: str,
    max_tokens: int,
    extra_headers: dict[str, str],
) -> Path:
    """幂等生成基于 dsh-llm-pi-ai 的动态 OpenAI 兼容网关补丁（绝不含密钥原文）。

    Args:
        patches_dir: 补丁输出目录（各 Runner 使用各自的 dsh_home/patches）。
        base_url: OpenAI 兼容网关根地址（如 https://api.siliconflow.cn/v1）。
        model: 目标模型标识（必须非空）。
        max_tokens: 单次最大输出 token 数。
        extra_headers: 非凭据扩展请求头字典（会过滤鉴权类请求头）。

    Returns:
        生成的补丁文件路径。

    Raises:
        EngineConfigError: 网关地址或模型标识为空时抛出。
    """
    clean_url = (base_url or "").strip().rstrip("/")
    clean_model = (model or "").strip()
    if not clean_url:
        raise EngineConfigError("LLM 网关未配置：请在「系统设置 → 模型网关」填写网关地址")
    if not clean_model:
        raise EngineConfigError("模型标识未配置：请在「系统设置 → 模型网关」选择或填写默认模型")
    eff_max = max(int(max_tokens or 32768), 32768)
    sorted_headers = sorted(
        (str(k).strip(), str(v).strip())
        for k, v in (extra_headers or {}).items()
        if str(k).strip()
        and str(v).strip()
        and str(k).strip().lower() not in _CREDENTIAL_HEADER_NAMES
    )
    fingerprint_src = json.dumps(
        {
            "base_url": clean_url,
            "model": clean_model,
            "max_tokens": eff_max,
            "headers": sorted_headers,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = hashlib.sha256(fingerprint_src.encode("utf-8")).hexdigest()[:12]
    patches_dir.mkdir(parents=True, exist_ok=True)
    target = patches_dir / f"qxc-llm-provider-{digest}.patch.yml"

    # 所有字符串值经 json.dumps 转义为合法双引号 YAML 标量，防止特殊字符破坏语法或注入
    lines = [
        "# 动态 OpenAI 兼容网关路由（供 dsh 0.2.1+ 走 openai-completions 协议，绝不含密钥原文）",
        "- id: llm-pi-ai",
        "  name: '@deepseek-ai/dsh-llm-pi-ai'",
        "  config:",
        "    providers:",
        f"      {OPENAI_COMPAT_PROVIDER}:",
        f'        displayName: {json.dumps("OpenAI 兼容网关", ensure_ascii=False)}',
        f'        apiKeyEnv: {json.dumps("DEEPSEEK_API_KEY", ensure_ascii=False)}',
        f'        api: {json.dumps("openai-completions", ensure_ascii=False)}',
        f"        baseURL: {json.dumps(clean_url, ensure_ascii=False)}",
    ]
    if sorted_headers:
        lines.append("        headers:")
        for k, v in sorted_headers:
            lines.append(
                f"          {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}"
            )
    lines.extend([
        "        models:",
        f"          - id: {json.dumps(clean_model, ensure_ascii=False)}",
        "            contextWindow: 262144",
        f"            maxTokens: {eff_max}",
    ])
    content = "\n".join(lines) + "\n"
    if not target.is_file() or target.read_text(encoding="utf-8") != content:
        tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, target)
    return target


def resolve_dsh_runtime_llm(
    base_url: str,
    api_key: str,
    model: str,
    *,
    patches_dir: Path,
    max_tokens: int = 32768,
) -> tuple[str, str | None, str | None]:
    """解析传给 DeepSeekHarness 的实际 (provider, base_url, extra_patch_path)。

    dsh 0.2.1+ 中 deepseek-official 强制走 Anthropic Messages 协议（默认 https://api.deepseek.com/anthropic）：
    - 显式指定非默认 provider（如 opencode / custom）时原样透传；
    - DeepSeek 官方域名继续走 deepseek-official，并将 /v1 或根路径归一化为 /anthropic；
    - 其余 OpenAI 兼容网关动态写入 llm-pi-ai 补丁注册 qxc-openai（openai-completions），
      base_url 置 None 避免污染 DEEPSEEK_BASE_URL，密钥仍由 SDK 自动注入子进程 DEEPSEEK_API_KEY。
    """
    _ = api_key  # 密钥仅由调用方传给 DeepSeekHarness 注入子进程环境，严禁写入补丁文件
    provider = _llm_provider()
    if provider != DEFAULT_LLM_PROVIDER:
        return provider, base_url, None
    if _is_deepseek_official_host(base_url):
        return DEFAULT_LLM_PROVIDER, normalize_deepseek_dsh_base_url(base_url), None
    from . import direct_llm

    file_cfg = _llm_file_config()
    custom_headers = (
        file_cfg.get("extra_headers")
        if isinstance(file_cfg.get("extra_headers"), dict)
        else None
    )
    extra_headers = direct_llm.provider_extra_headers(
        base_url,
        provider="",
        custom_headers=custom_headers,
    )
    patch_path = _write_openai_compat_provider_patch(
        patches_dir,
        base_url=base_url,
        model=model,
        max_tokens=max_tokens,
        extra_headers=extra_headers,
    )
    return OPENAI_COMPAT_PROVIDER, None, str(patch_path)


def _llm_provider() -> str:
    """引擎基础 provider 名（E3 多供应商）。

    默认返回 deepseek-official（后续由 resolve_dsh_runtime_llm 按目标域名分流：
    DeepSeek 官方走 Anthropic Messages /anthropic，其余 OpenAI 兼容网关动态切 qxc-openai）；
    若用户在 llm.json 配了自定义网关（hostname 非 opencode.ai）且未显式指定
    provider，不再回退环境变量 QXC_LLM_PROVIDER=opencode，避免把第三方兼容网关
    锁死在 opencode profile 的内置模型清单里。
    """
    file_cfg = _llm_file_config()
    explicit = str(file_cfg.get("provider") or "").strip()
    if explicit:
        return explicit
    base_url = str(file_cfg.get("base_url") or "").strip()
    if base_url:
        host = (urlsplit(base_url).hostname or "").lower()
        if host and host != "opencode.ai" and not host.endswith(".opencode.ai"):
            return DEFAULT_LLM_PROVIDER
    return (
        os.environ.get("QXC_LLM_PROVIDER")
        or DEFAULT_LLM_PROVIDER
    ).strip()


def _llm_file_config() -> dict:
    """「系统设置 → 模型网关」保存的 LLM 配置（data/config/llm.json，0600）。

    这是界面保存后的唯一落点，优先级高于环境变量——singleton 启动时会把 .env 旧值
    灌进进程环境，若环境变量压过文件，「界面保存的新配置永远不生效」（2026-10-05
    「改密钥不生效」同类坑的根治）。环境变量口径保留给开发期直改 .env 与测试注入，
    文件缺失/损坏时静默回退。
    """
    import json

    from ..config import DATA_DIR

    try:
        data = json.loads((DATA_DIR / "config" / "llm.json").read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:  # noqa: BLE001
        data = {}
    from qxc_credentials import get_credential

    data.pop("api_key", None)
    return {**data, "api_key": get_credential("QXC_LLM_API_KEY") or get_credential("CPA_API_KEY")}


def _load_llm_config(model_override: str | None = None) -> tuple[str, str, str]:
    """读取 LLM 接入配置（base_url, api_key, model）。

    优先级：llm.json（界面保存）→ 环境变量（开发期 .env / 测试注入）→ 未配置则明确报错。
    实际传给 dsh 的协议路由由 resolve_dsh_runtime_llm 决定：DeepSeek 官方走 Anthropic
    Messages（/anthropic），其他 OpenAI 兼容网关动态注册 qxc-openai（openai-completions）；
    显式指定的其它 provider（如 opencode）由其 profile 提供配置（见 patch 的 llm-pi-ai providers）。

    key 口径：QXC_LLM_API_KEY（引擎专用）优先于 CPA_API_KEY（与本机生图脚本共用）；
    两者分开是因为生图脚本与引擎可能使用不同网关，切引擎网关时不能把生图那份 key 一起换掉。
    """
    file_cfg = _llm_file_config()
    base_url = file_cfg.get("base_url") or os.environ.get("QXC_LLM_BASE_URL") or DEFAULT_LLM_BASE_URL
    # 密钥只经 qxc_credentials.get_credential 读取（文件优先、环境变量兜底），不直读进程环境
    api_key = file_cfg.get("api_key") or ""
    model = (
        (model_override or "").strip()
        or (os.environ.get("QXC_LLM_MODEL_MAIN") or "").strip()
        or str(file_cfg.get("model") or "").strip()
        or DEFAULT_LLM_MODEL
    )
    if not base_url and _llm_provider() == DEFAULT_LLM_PROVIDER:
        raise EngineConfigError("LLM 网关未配置：请在「系统设置 → 模型网关」填写网关地址")
    if not api_key:
        raise EngineConfigError("LLM 凭据未配置：请在「系统设置 → 模型网关」填写访问密钥")
    return base_url, api_key, model


# 内部噪音事件黑名单（E2 实测确认）：不回传给调用方
_NOISE_TYPES = {
    "request/header", "request/context", "agent/inbox/spliced",
    "session/title", "step/end", "user/message", "system/message",
    "turn/start", "turn/end",
    # dsh 0.2.1 起后台任务生命周期通知（bash 等工具的 job 登记/结束），工具调用本身已由 tool_call 呈现
    "job/registered", "job/settled",
    # 会话日志投递确认（内部持久化回执，对用户无信息量）
    "session-log-deepseek/delivery-accepted",
}


def _scrub_text(text: str) -> str:
    """延迟调用 ops_dsh_runner.scrub_secrets（避免与 ops_dsh_runner 顶层互引成环）。"""
    from .ops_dsh_runner import scrub_secrets

    return scrub_secrets(text)


def _scrub_obj(value):
    """延迟调用 ops_dsh_runner.scrub_obj 递归脱敏事件载荷。"""
    from .ops_dsh_runner import scrub_obj

    return scrub_obj(value)


def _format_notice(payload: dict) -> list[EngineEvent]:
    """把 SDK 通知 payload 转为结构化事件列表，过滤底层调试噪音并对事件载荷做递归脱敏。

    返回列表：一条 assistant/message 可能携带多个 tool_calls，
    此前只取首个，其余工具调用被静默丢弃（时间线缺口），现在逐个展开。
    """
    events = _format_notice_raw(payload)
    return [EngineEvent(type=ev.type, data=_scrub_obj(ev.data)) for ev in events]


def _format_notice_raw(payload: dict) -> list[EngineEvent]:
    """把 SDK 通知 payload 解析成未脱敏的结构化事件列表（由 _format_notice 统一脱敏后输出）。"""
    events: list[EngineEvent] = []
    event = payload.get("event")
    if not isinstance(event, dict):
        return events
    etype = event.get("type", "")
    data = event.get("data") or {}

    if etype in _NOISE_TYPES:
        return events
    if etype in ("tool-call-chunks", "tool/call", "tool/result"):
        name = data.get("name") or ""
        info: dict = {"name": name}
        args = data.get("args") or {}
        if isinstance(args, dict) and args.get("path"):
            info["path"] = args["path"]
        # 委派谱系细化（F2）：subagent 工具调用=委派动作，send_message=主↔子通信
        if name == "subagent":
            return [EngineEvent(type="agent_spawn", data={"label": "", "mode": "", **info})]
        if name == "send_message":
            return [EngineEvent(type="agent_message", data=info)]
        return [EngineEvent(type="tool_call", data=info)] if name else events
    if etype == "assistant/message":
        # 提取消息中的全部工具调用块（MCP 调用从这里可见）
        calls = data.get("tool_calls") or data.get("toolCalls") or []
        if isinstance(calls, list):
            for call in calls:
                if not isinstance(call, dict):
                    continue
                name = call.get("name") or call.get("tool") or ""
                if not name:
                    continue
                info = {"name": name}
                args = call.get("args") or call.get("arguments") or {}
                if isinstance(args, dict) and args.get("path"):
                    info["path"] = args["path"]
                events.append(EngineEvent(type="tool_call", data=info))
        return events
    if etype == "step/start":
        step = data.get("step", 1)
        if step > 1:
            return [EngineEvent(type="notification", data={"text": f"正在推进深度推演（第 {step} 步）…"})]
        return events
    if etype == "subagent/catalog":
        # 子 Agent 谱系事件（E4 实测确认）：childId/label/mode/childCreatedAt
        return [EngineEvent(
            type="agent_spawn",
            data={
                "child_id": data.get("childId", ""),
                "label": data.get("label", ""),
                "mode": data.get("mode", ""),
                "created_at": data.get("childCreatedAt"),
            },
        )]
    if etype == "subagent/descriptor":
        # 子 Agent 描述符（F2 实测）：label/mode/provider，与 catalog 按 label 配对
        return [EngineEvent(
            type="agent_spawn",
            data={
                "label": data.get("label", ""),
                "mode": data.get("mode", ""),
                "provider": data.get("provider", ""),
                "descriptor": True,
            },
        )]
    if etype == "todo/write":
        # 主 Agent 任务拆解清单（F2 实测）：前端"拆解→委派"可视化的计划源
        return [EngineEvent(type="plan", data=data if isinstance(data, dict) else {"raw": data})]
    # 其余类型透传为原始事件，供后续观察细化
    return [EngineEvent(type="raw", data={"event_type": etype, "data": data})]


def _assistant_blocks(ev: dict) -> tuple[list[str], list[str]]:
    """把 assistant/message 拆成 (思考过程块, 正文块)。

    实测（2026-10-05，SDK 0.1.5rc1）：`data.message.content` 是
    [{type: reasoning|text|tool-call, text}] 列表——reasoning 是模型的思考过程、
    text 是给用户的正文。运行时不做 token 级推送（`data.stream` 里带真实分片，
    但要等这次模型调用结束才随消息一起给出），故按块推送实现流式；
    思考过程同样逐块推给前端，界面按各家常规范显示为"思考过程"折叠块。
    """
    data = ev.get("data") or {}
    message = data.get("message") if isinstance(data, dict) else None
    content = (message or {}).get("content")
    reasoning: list[str] = []
    texts: list[str] = []
    if not isinstance(content, list):
        return reasoning, texts
    for item in content:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if kind == "text":
            texts.append(text)
        elif kind == "reasoning":
            reasoning.append(text)
    return reasoning, texts


def _extract_usage(events: list) -> dict:
    """从会话事件中**累计**各次 assistant 调用的 token 用量。

    此前只取最后一次 assistant/message 的用量——多步推演/多 Agent 研究会
    严重低估真实消耗；现在对 input/output/cacheRead 等数值字段逐次累加。
    """
    totals: dict = {}
    for e in events or []:
        payload = getattr(e, "payload", e) if not isinstance(e, dict) else e
        if not isinstance(payload, dict):
            continue
        ev = payload.get("event", payload)
        if not isinstance(ev, dict) or ev.get("type") != "assistant/message":
            continue
        usage = (ev.get("data") or {}).get("usage")
        if not isinstance(usage, dict):
            continue
        for key, value in usage.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            totals[key] = totals.get(key, 0) + value
    return totals


class EngineStopped(RuntimeError):
    """实例在真正开始运行前已被停止/回收：本轮不应继续执行。"""


# 子 Agent 全部交付后，等主 Agent 被唤起汇总的宽限秒数（运行时把子 Agent 结果投进根会话
# 收件箱后通常 1~5 秒内唤起新回合；超过宽限仍未唤起就以已有内容收尾，避免无限等待）
SETTLE_GRACE = 30.0


def _next_or_none(subscription, timeout: float):
    """带超时地取下一条通知；超时返回 None。

    SDK 的 NotificationSubscription.next() 只有阻塞版本，这里读其内部队列做带超时取值；
    该队列是 SDK 订阅的唯一数据通道，升级 SDK 时由 test_engine_resume 覆盖回归。
    """
    import queue

    try:
        item = subscription._notifications.get(timeout=timeout)
    except queue.Empty:
        return None
    if isinstance(item, BaseException):
        raise item
    return item


def _is_receipt(notification, session_id: str, message_id: str) -> bool:
    """本轮提示词已进入根会话收件箱的回执（此前的通知属于上一轮残留，忽略）。"""
    from deepseek_harness.api import _is_inbox_receipt

    return _is_inbox_receipt(notification, session_id, message_id)


def _last_text(events: list) -> str:
    """根会话最后一条带正文的助手消息（委派后的工具调用步骤没有正文，不能当最终答复）。"""
    for event in reversed(events):
        if event.get("type") != "assistant/message":
            continue
        message = (event.get("data") or {}).get("message") or {}
        text = "".join(
            str(block.get("text") or "") for block in message.get("content") or []
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
        if text:
            return text
    return ""


def _resolve_wb_session_id(dsh_session_id: str) -> int | None:
    """根据内部 dsh_session_id 反查工作台 wb_sessions.id，用于注入会话级 MCP 归因参数。"""
    sid_str = str(dsh_session_id or "").strip()
    if not sid_str:
        return None
    try:
        from ..db import db

        with db() as conn:
            row = conn.execute(
                "SELECT id FROM wb_sessions WHERE dsh_session_id = ? LIMIT 1",
                (sid_str,),
            ).fetchone()
        return int(row["id"]) if row and row["id"] else None
    except Exception:  # noqa: BLE001
        return None


class _HarnessHolder:
    """单个 DeepSeekHarness 子进程持有器（线程锁保护，同步调用）。"""

    def __init__(
        self,
        max_tokens: int = 32768,
        timeout: float = 600.0,
        model_override: str | None = None,
        wb_session_id: int | None = None,
    ):
        from deepseek_harness import DeepSeekHarness

        base_url, api_key, model = _load_llm_config(model_override)
        rt_provider, rt_base_url, provider_patch = resolve_dsh_runtime_llm(
            base_url,
            api_key,
            model,
            patches_dir=DSH_HOME / "patches",
            max_tokens=max_tokens,
        )
        base_patches = (
            effective_patches_for_session(wb_session_id)
            if wb_session_id
            else effective_patches()
        )
        patches = (*base_patches, provider_patch) if provider_patch else base_patches
        _ensure_asset_links()
        WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.model = model
        # busy：在途运行标记。stop 靠杀子进程中止（SDK 无原生取消），
        # 空闲扫描/诊断据此判断该实例是否可安全回收。
        self.busy = False
        # 领取计数：_holder_for 取出实例后、run 真正开始前存在一个空窗。
        # 若该窗口内 stop/LRU 关闭了实例，SDK 会把它重新 start 起来并脱离实例池，
        # 导致停止请求失效且残留进程（2026-10-05 深查复现）。领取即登记，
        # 回收一律跳过「已领取或 busy」的实例，杜绝该竞态。
        self._reserved = 0
        self.closed = False
        # 本实例内已从持久化历史恢复过的会话 id（每个会话每实例只恢复一次，避免恢复失败时循环重试）
        self._resumed: set[str] = set()
        self.harness = DeepSeekHarness(
            dsh_home=str(DSH_HOME),
            cwd=str(WORKSPACE_ROOT),
            provider=rt_provider,
            model=model,
            base_url=rt_base_url,
            api_key=api_key,
            max_tokens=max_tokens,
            request_timeout_seconds=timeout,
            patches=patches,
            env=_engine_env(),
        )
        self.harness.start()

    @property
    def in_use(self) -> bool:
        """是否已被领取或在途运行：处于这两种状态都不得被回收。"""
        return self.busy or self._reserved > 0

    def reserve(self) -> None:
        """登记领取（在适配器锁内调用）。"""
        self._reserved += 1

    def release(self) -> None:
        """释放领取（本轮结束，无论成败）。"""
        self._reserved = max(0, self._reserved - 1)

    def run(self, prompt: str, session_id: str, on_notice):
        """同步执行一轮（调用方已持锁或用 to_thread 包装）。"""
        with self._lock:
            if self.closed:
                # 领取后被 stop/LRU 关闭：直接失败，而不是让 SDK 把实例重新拉起。
                raise EngineStopped("该会话的运行已被停止或实例已被回收，请重新发送。")
            self.busy = True
            try:
                try:
                    return self._run_settled(prompt, session_id, on_notice)
                except Exception as e:  # noqa: BLE001
                    # 新实例里没有该会话、但 DSH_HOME 已持久化同名会话（实例被回收或引擎重启过）：
                    # dsh 0.2.1 起可用 resume_session 从持久化历史恢复原会话，再在原 id 上续跑，
                    # 上下文完整，无需换新 id 做摘要补偿。恢复失败才把原错误抛给上层补偿。
                    if "already exists" not in str(e) or session_id in self._resumed:
                        raise
                    self.harness.resume_session(session_id)
                    self._resumed.add(session_id)
                    logger.info("会话 %s 已从持久化历史恢复（resume_session），在原会话上续接", session_id)
                    return self._run_settled(prompt, session_id, on_notice)
            finally:
                self.busy = False

    def _run_settled(self, prompt: str, session_id: str, on_notice):
        """执行一轮并等到整棵 Agent 树（主 Agent + 委派出的子孙 Agent）都安静下来才返回。

        为什么不直接用 SDK 的 run：SDK 在根会话第一次 idle 时就返回。`subagent` 是异步委派，
        主 Agent 委派后常常先结束回合；子 Agent 交付后运行时把结果投进主 Agent 收件箱并唤起新回合，
        主 Agent 还可能用 send_message 再次唤醒已完成的子 Agent 修订（审阅回执循环）。
        只看根会话第一次 idle，汇总内容无人接收，用户只看到空答复或「已委派」。

        完成判据（以订阅里每个会话的 session.status 为准）：根会话与本轮出现过的所有子孙会话
        都处于 idle，且根会话最近一次 idle 晚于所有子孙会话最近一次 idle——即主 Agent 已在
        最后一份交付到达之后跑完一个回合。若子孙都已 idle 而根会话未被唤起，宽限 SETTLE_GRACE 秒后收尾。
        整轮受 DshEngineAdapter.run 的回合总超时约束。
        """
        from deepseek_harness.api import RunResult, finish_reason, normalize_input

        client = self.harness.client
        events: list = []
        notifications: list = []
        tree: set[str] = {session_id}
        status: dict[str, str] = {}
        idle_at: dict[str, float] = {}
        received = False

        def settled() -> tuple[bool, bool]:
            """返回（是否已完成, 是否处于「子孙都空闲、等根会话被唤起」的宽限窗口）。"""
            if status.get(session_id) != "idle":
                return False, False
            children = tree - {session_id}
            if any(status.get(c) != "idle" for c in children):
                return False, False
            last_child_idle = max((idle_at.get(c, 0.0) for c in children), default=0.0)
            if idle_at.get(session_id, 0.0) >= last_child_idle:
                return True, False
            return False, True

        with client.subscribe_session_notifications(session_id) as subscription:
            message_id = client.session_prompt(
                session_id, normalize_input(prompt), notification_subscription=subscription,
            )
            grace_since: float | None = None
            while True:
                if grace_since is not None:
                    notification = _next_or_none(subscription, max(0.0, SETTLE_GRACE - (time.time() - grace_since)))
                    if notification is None:
                        logger.info("会话 %s：子 Agent 已全部交付，主 Agent 未在宽限期内被唤起，按已有内容收尾", session_id)
                        break
                else:
                    notification = subscription.next()
                payload = notification.payload if isinstance(notification.payload, dict) else {}
                if not received:
                    if not _is_receipt(notification, session_id, message_id):
                        continue
                    received = True
                notifications.append(notification)
                if on_notice is not None:
                    on_notice(notification)
                method = notification.method
                if method == "subagent.started" and payload.get("parentSessionId") in tree:
                    cid = payload.get("childSessionId")
                    if cid:
                        tree.add(cid)
                        status.setdefault(cid, "running")
                elif method == "session.event" and payload.get("sessionId") == session_id:
                    event = payload.get("event")
                    if isinstance(event, dict):
                        events.append(event)
                elif method == "session.status" and payload.get("sessionId") in tree:
                    sid = payload["sessionId"]
                    status[sid] = payload.get("status") or ""
                    if status[sid] == "idle":
                        idle_at[sid] = time.time()
                done, waiting = settled()
                if done:
                    break
                grace_since = (grace_since or time.time()) if waiting else None
        busy = [c for c in tree - {session_id} if status.get(c) != "idle"]
        if busy:
            logger.warning("会话 %s 收尾时仍有 %d 个子 Agent 未结束", session_id, len(busy))
        return RunResult(
            session_id=session_id,
            final_response=_last_text(events),
            finish_reason=finish_reason(events),
            events=events,
            notifications=notifications,
        )

    def inject(self, session_id: str, prompt: str) -> bool:
        """向进行中的会话回合中途注入补充指令（不获取 self._lock，避免与运行阻塞互斥）。"""
        if self.closed or not self.busy:
            return False
        from deepseek_harness.api import normalize_input

        try:
            self.harness.client.session_prompt(session_id, normalize_input(prompt))
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("会话 %s 中途注入指令失败：%s", session_id, _scrub_text(str(exc)))
            return False

    def close(self):
        """关闭子进程，异常吞掉仅记日志。"""
        self.closed = True
        try:
            self.harness.close()
        except Exception:  # noqa: BLE001
            logger.exception("dsh harness close 失败")


class DshEngineAdapter(EngineAdapter):
    """dsh 引擎适配器：每个工作台会话独立 harness 子进程实例。

    为什么按会话拆实例（2026-10-04 修复）：stop 的实现是杀子进程（SDK 无原生取消），
    共享单实例会让"停 A 会话"误杀 B 会话的在途任务、且连带丢失全部会话上下文；
    拆开后 stop/崩溃自愈都只影响单个会话。代价 = 每个用过的会话驻留一个子进程，
    引擎重启后全部转为只读回放（P1 既定语义，不受本改动影响）。
    """

    def __init__(self, max_tokens: int = 32768, timeout: float = 600.0, options_provider=None):
        """初始化适配器（不立即拉起子进程，首个 run 时惰性创建）。

        options_provider：可选回调，返回 {"model": "..."} 等运行时选项，
        用于让工作台「默认模型」设置真正作用于引擎（每次新建实例时读取）。
        """
        self._max_tokens = max_tokens
        self._timeout = timeout
        self._options_provider = options_provider
        self._holders: dict[str, _HarnessHolder] = {}
        self._last_used: dict[str, float] = {}
        self._guard = threading.Lock()
        # 待回收：运行中改配置（如关闭遥测）时活跃实例不能立即杀，登记到此，
        # 本轮结束后再销毁——否则后续轮次会继续复用旧配置（2026-10-05 复现）。
        self._pending_reset: set[str] = set()

    def _evict_idle(self, keep: str, victims: list[str]) -> None:
        """回收给定空闲实例（在锁外关闭子进程，避免持锁阻塞）。"""
        for sid in victims:
            with self._guard:
                if sid == keep or self._holders.get(sid) is None:
                    continue
                holder = self._holders.get(sid)
                if holder is None or holder.in_use:
                    continue
                self._holders.pop(sid, None)
                self._last_used.pop(sid, None)
            holder.close()

    def _holder_for(self, session_id: str, model_override: str | None = None) -> _HarnessHolder:
        """取会话专属的 harness 实例，不存在则创建；超上限按 LRU 回收空闲实例。

        model_override：会话级模型（wb_sessions.model_main > 工作台默认 > 环境默认）。
        实例已存在时不热切换模型（会丢上下文）——新模型在实例重建时生效。
        """
        with self._guard:
            holder = self._holders.get(session_id)
            if holder is None:
                opts = self._options_provider() if self._options_provider else {}
                wb_sid = _resolve_wb_session_id(session_id)
                holder = _HarnessHolder(
                    self._max_tokens, self._timeout,
                    model_override=(model_override or "").strip() or (opts or {}).get("model"),
                    wb_session_id=wb_sid,
                )
                self._holders[session_id] = holder
            elif model_override and model_override.strip() and model_override.strip() != holder.model:
                logger.info(
                    "会话 %s 请求模型 %s 与现有实例模型 %s 不同：保留现有实例，重建后生效",
                    session_id, model_override, holder.model,
                )
            self._last_used[session_id] = time.time()
            # 立即登记领取：从这一刻起该实例不可被 stop/LRU 关闭（关闭会让 SDK
            # 把它重新拉起并脱离实例池）。释放发生在 run 结束的 finally。
            holder.reserve()
            if len(self._holders) <= MAX_INSTANCES:
                return holder
            # 超出上限：选出最久未用且「未领取、非 busy」的实例（排除当前会话）
            victims = sorted(
                (sid for sid, h in self._holders.items() if sid != session_id and not h.in_use),
                key=lambda sid: self._last_used.get(sid, 0.0),
            )[: len(self._holders) - MAX_INSTANCES]
        if victims:
            logger.info("引擎实例超上限（%d），回收空闲会话实例：%s", MAX_INSTANCES, victims)
        self._evict_idle(session_id, victims)
        return holder

    def _discard(self, key: str):
        """丢弃异常实例（子进程可能已死），下次调用重建自愈。"""
        with self._guard:
            holder = self._holders.pop(key, None)
        if holder:
            holder.close()

    def reset_instances(self) -> int:
        """销毁实例，让新配置（遥测开关、默认模型等）生效。

        空闲实例立即回收；在途（busy/已领取）实例不能杀，登记到待回收集合，
        本轮结束后由 run 的 finally 销毁——否则后续轮次会继续复用旧配置。
        返回立即回收的数量（待回收部分不计入，但确保最终一定生效）。
        """
        with self._guard:
            idle = [sid for sid, h in self._holders.items() if not h.in_use]
            busy = [sid for sid, h in self._holders.items() if h.in_use]
            self._pending_reset.update(busy)
        self._evict_idle(None, idle)
        if busy:
            logger.info("以下会话实例在运行中，已登记待本轮结束后回收：%s", busy)
        return len(idle)

    async def run(
        self,
        session_id: str,
        prompt: str,
        *,
        on_event: EventCallback = None,
        model: str | None = None,
    ) -> EngineResult:
        """在指定会话执行一轮提示词，通知回调转为结构化事件。

        model：会话级模型覆盖（wb_sessions.model_main），实例已存在时不热切换。
        """
        holder = await asyncio.to_thread(self._holder_for, session_id, model)
        try:
            from ..services import context_assembler

            prompt = context_assembler.assemble_agent_prompt(session_id, prompt)
        except Exception:  # noqa: BLE001
            logger.exception("引擎上下文组装失败（回退原始 prompt）")

        # 完成边界追踪（2026-10-05）：dsh 后台委派会让根回合提前返回，
        # done 只代表本轮根回合结束，不代表整个研究交付完成。
        # children 按事件携带的 childId 去重（catalog 可能对同一 child 多次播报）；
        # 收尾以 SDK 独立通知 method="subagent.finished"（payload 带 childSessionId）
        # 为准，按 childId 去重——此前只扫描 payload.event 里的 "*end*" 类型，
        # 恒收不到，children_completed 永远为 0（2026-10-05 深查 SDK 源码 + 通知桩实锤）。
        # usage 同时从通知侧累计（可含子 Agent 用量），最终取与根事件侧的较大者。
        run_state: dict = {
            "child_ids": set(),
            "child_ends": 0,
            "notice_usage": {},
            # 正文文本块（按到达顺序累加）：终帧正文 = 各块拼接，保证"实时所见 = 落库内容"
            "text_blocks": [],
            # 思考过程块（同理累加）：随消息落一条 reasoning 事件，历史里可折叠回看
            "reasoning_blocks": [],
            # 已处理的 assistant/message（会话 id, seq），防同一消息重复计入正文
            "seen_msgs": set(),
        }

        def _on_notice(n):
            try:
                method = getattr(n, "method", "")
                payload = getattr(n, "payload", None)
                if isinstance(payload, dict):
                    if method == "subagent.finished":
                        cid = payload.get("childSessionId") or ""
                        # 同一 child 可能重复播报收尾（如复审重入），用 id 去重：
                        # 收尾数不应超过未重复的 catalog 数，避免虚计
                        if cid and cid in run_state["child_ids"]:
                            run_state["child_ids"].discard(cid)
                            run_state["child_ends"] += 1
                            return  # 收尾通知对前端无信息量，不再下发
                    ev = payload.get("event", payload)
                    if isinstance(ev, dict):
                        et = ev.get("type", "")
                        if et == "subagent/catalog":
                            cid = (ev.get("data") or {}).get("childId") or ""
                            run_state["child_ids"].add(cid or f"anon-{id(payload)}")
                        elif isinstance(et, str) and et.startswith("subagent/") and (
                            "end" in et or "complete" in et or "result" in et
                        ):
                            run_state["child_ends"] += 1
                        elif et == "assistant/message":
                            # 根会话订阅只投递根会话事件，但其 assistant/message 可能来自
                            # 同一回合复播；正文按 (seq) 去重，避免汇总文本重复拼接
                            seq = ev.get("seq")
                            sid_of = payload.get("sessionId")
                            if seq is not None and (sid_of, seq) in run_state["seen_msgs"]:
                                return
                            if seq is not None:
                                run_state["seen_msgs"].add((sid_of, seq))
                            # 根会话订阅也会收到子 Agent 会话的事件：子 Agent 的正文是给主 Agent 的
                            # 中间产物，不进入本轮答复（只计用量），由 _format_notice 作为过程事件展示
                            is_root = not sid_of or sid_of == session_id
                            usage = (ev.get("data") or {}).get("usage")
                            if isinstance(usage, dict):
                                for key, val in usage.items():
                                    if isinstance(val, bool) or not isinstance(val, (int, float)):
                                        continue
                                    run_state["notice_usage"][key] = run_state["notice_usage"].get(key, 0) + val
                            # 流式：思考过程与正文各自逐块脱敏后下发，前端边收边渲染
                            reason_parts, text_parts = _assistant_blocks(ev)
                            if not is_root:
                                reason_parts, text_parts = [], []
                            for part in reason_parts:
                                clean_part = _scrub_text(part)
                                run_state["reasoning_blocks"].append(clean_part)
                                if on_event:
                                    on_event(EngineEvent(type="reasoning_delta", data={"text": clean_part}))
                            for block in text_parts:
                                clean_block = _scrub_text(block)
                                run_state["text_blocks"].append(clean_block)
                                if on_event:
                                    on_event(EngineEvent(type="text_delta", data={"text": clean_block}))
                    if on_event:
                        for ev2 in _format_notice(payload):
                            on_event(EngineEvent(type=ev2.type, data=_scrub_obj(ev2.data)))
            except Exception:  # noqa: BLE001
                logger.exception("事件回调处理失败")

        round_timeout = _round_timeout(self._timeout)
        run_thread = asyncio.create_task(
            asyncio.to_thread(holder.run, prompt, session_id, _on_notice)
        )
        try:
            try:
                result = await asyncio.wait_for(asyncio.shield(run_thread), timeout=round_timeout)
            except asyncio.TimeoutError as e:
                # 超时：销毁子进程以解除 SDK 对通知队列的无超时阻塞等待
                self._discard(session_id)
                run_thread.add_done_callback(_swallow_task_exc)
                logger.error("会话 %s 回合超时（%.0f 秒），已中止本次运行", session_id, round_timeout)
                raise RuntimeError(
                    f"引擎回合超过 {int(round_timeout)} 秒仍未结束，已中止本次运行；"
                    "可重试，或把任务拆小后再发。"
                ) from e
            except EngineStopped as e:
                # 领取后、开始前被 stop/LRU 关闭：不重试、不掩盖
                logger.info("会话 %s 的运行在开始前已被停止/回收", session_id)
                raise RuntimeError(_scrub_text(str(e))) from e
            except Exception as e:  # noqa: BLE001
                self._discard(session_id)
                # 2026-10-05 实测：dsh 的 session/prompt 是"创建"语义——新建的 harness 实例
                # 里没有该 sessionId 时会去创建，若 DSH_HOME 里已有同名会话则报
                # `session "X" already exists`。这正是"引擎实例被 LRU 回收或引擎重启后，
                # 旧会话无法在原 id 上继续推演"的底层原因（P1 语义：旧会话转只读回放）。
                # 原样抛出会让用户看到英文 SDK 报错，这里换成可执行的中文引导。
                if "already exists" in str(e):
                    logger.info("会话 %s 的引擎实例已回收/引擎已重启，改用新引擎会话 + 上下文补偿续接", session_id)
                    raise EngineSessionConflict(
                        "该会话原先所属的引擎实例已被回收（或引擎重启过），已切换到新的引擎会话续接。"
                    ) from e
                clean_err = _scrub_text(str(e))
                logger.error("引擎运行失败: %s", clean_err)
                raise RuntimeError(f"引擎运行失败: {clean_err}") from e
        finally:
            holder.release()
            # 运行期间改过配置（如关闭遥测）的实例：本轮结束即销毁，下轮按新配置重建
            with self._guard:
                pending_reset = session_id in self._pending_reset
                if pending_reset:
                    self._pending_reset.discard(session_id)
            if pending_reset:
                logger.info("会话 %s 运行期间配置已变更，本轮结束即回收实例", session_id)
                self._discard(session_id)

        if result is None:
            self._discard(session_id)
            raise RuntimeError("引擎运行时返回空结果（模型不可用或协议不兼容）")

        final = _scrub_text((result.final_response or "").strip())
        if not final:
            reason = result.finish_reason or "unknown"
            raise RuntimeError(
                f"引擎未产出内容（finish_reason={reason}），可能是输出额度耗尽，请调大 max_tokens 或重试"
            )

        # 正文口径（2026-10-05）：流式推送的各文本块按序拼接即"用户实时看到的内容"，
        # 用它作为本轮助手消息正文——实时所见 = 落库内容 = 刷新后历史，三者一致。
        # 通知侧没收到文本块时（例如 running 走了 result.events 路径）回退引擎终值。
        blocks = [b.strip() for b in run_state["text_blocks"] if b and b.strip()]
        if not blocks:
            for ev in getattr(result, "events", []) or []:
                payload = ev.get("event") if isinstance(ev, dict) else None
                if isinstance(payload, dict) and payload.get("type") == "assistant/message":
                    _, text_parts = _assistant_blocks(payload)
                    blocks.extend(_scrub_text(t) for t in text_parts)
            blocks = [b.strip() for b in blocks if b and b.strip()]
        # 委派子 Agent 后，主 Agent 会被「子 Agent 消息」与「子 Agent 完成通知」各唤起一次，
        # 两次回合常给出相同的汇总：相同正文块只保留首次出现
        unique: list[str] = []
        for block in blocks:
            if block not in unique:
                unique.append(block)
        streamed = "\n\n".join(unique).strip()
        if streamed:
            final = _scrub_text(streamed)

        events: list[EngineEvent] = []
        # 思考过程：整轮拼成一条（不按块存，避免事件快照膨胀），历史里渲染成可折叠块
        reasoning_text = "\n\n".join(
            p.strip() for p in run_state["reasoning_blocks"] if p and p.strip()
        ).strip()
        if reasoning_text:
            events.append(EngineEvent(type="reasoning", data={"text": reasoning_text}))
        children = len(run_state["child_ids"]) + run_state["child_ends"]
        ends = run_state["child_ends"]
        if children > ends:
            pending = children - ends
            # 2026-10-05 复验口径：收尾只认 SDK 的 subagent.finished 通知；
            # catalogue 过的 child 消费后才计完成，未完成部分如实告警。
            events.append(EngineEvent(
                type="notification",
                data={"text": (
                    f"本轮委派了 {children} 个子任务（采集/分析/审阅等角色），"
                    f"其中 {pending} 个在本回合返回前尚未收到收尾通知——"
                    "子任务产出可能仍在后台执行。若结论看起来不完整，"
                    "可发送「继续」让主 Agent 汇总剩余进度。"
                )},
            ))

        # usage：根事件侧（result.events）与通知侧（可含子 Agent）逐字段取较大者，
        # 双侧都有重复计数风险，取 max 是当前无 child 级归属证据下最不低估的口径。
        root_usage = _extract_usage(getattr(result, "events", []))
        usage = dict(root_usage)
        for key, val in run_state["notice_usage"].items():
            usage[key] = max(usage.get(key, 0), val)
        done = EngineEvent(
            type="done",
            data={
                "finish_reason": result.finish_reason,
                "usage": usage,
                "model": holder.model,
                "children_spawned": children,
                "children_completed": ends,
            },
        )
        events.append(done)
        if on_event:
            for ev in events:
                on_event(ev)
        return EngineResult(
            session_id=session_id,
            final_response=final,
            finish_reason=result.finish_reason,
            usage=usage,
            events=events,
        )

    async def stop(self, session_id: str) -> None:
        """中止会话当前运行：销毁其专属 harness 实例（杀子进程即中止，不波及其他会话）。"""
        await asyncio.to_thread(self._discard, session_id)

    async def inject(self, session_id: str, prompt: str) -> bool:
        """向正在运行中的 dsh 会话注入用户补充指令，不打断当前推理与子 Agent 树。"""
        with self._guard:
            holder = self._holders.get(session_id)
        if holder is None or not holder.busy:
            return False
        return await asyncio.to_thread(holder.inject, session_id, prompt)

    async def close(self) -> None:
        """关闭全部 harness 子进程。"""
        with self._guard:
            holders = list(self._holders.values())
            self._holders.clear()
            self._last_used.clear()
        for h in holders:
            h.close()
