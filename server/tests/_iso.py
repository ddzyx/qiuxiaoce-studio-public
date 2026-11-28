"""测试隔离助手：把全部运行态路径重定向到临时目录。

背景（2026-10-05 全面审计确认）：多个套件只重定向了领域库，遗漏两处
**可写**的真实路径——

1. ``settings_service.PRIVACY_FILE`` 指向真实隐私状态文件（现 data/config/privacy.json），
   套件里拨动同步开关即改动用户隐私配置（且退出时把开关留在改后的值）；
2. ``engine-assets/skills``：内置资产套件会在 ``user-agents`` 下创建/删除探针角色
   并刷新宿主索引——真实资产目录被改写，已有同名角色还可能被误删。
   （2026-10-27 起用户自建资产已迁到数据根 ``data/user-assets/``，仍须同样隔离。）

因此测试统一经本模块隔离，禁止直接依赖「只改了领域库」的旧写法。

用法（**必须在 import app.\* 之前调用**）：:

    from _iso import isolate, isolate_assets
    isolate(tmp)          # 数据/隐私/记忆/授权/材料
    isolate_assets(tmp)   # 再复制一份 engine-assets 并重定向资产路径
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SERVER_DIR = TESTS_DIR.parent
STUDIO_ROOT = SERVER_DIR.parent


def isolate(tmp: Path) -> None:
    """数据/隐私/记忆/授权/材料路径全部落到 tmp（幂等）。"""
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    # 唯一受支持的隔离入口：必须在 app.config 首次导入前设置，DATA_DIR 才会正确推导
    os.environ["QXC_DATA_DIR"] = str(tmp)

    import app.config as cfg

    cfg.DATA_DIR = tmp
    cfg.WORKSPACE_DIR = tmp / "workspace"
    cfg.DOMAIN_DB_PATH = tmp / "workbench.db"
    cfg.PID_FILE = tmp / "server.pid"
    # 用户自建资产根（工坊 Skill / 自定义角色）：必须随数据目录隔离，
    # 否则套件会把探针 Skill / 角色写进真实 data/user-assets/。
    cfg.USER_ASSETS_DIR = tmp / "user-assets"
    cfg.USER_SKILLS_DIR = tmp / "user-assets" / "skills"
    cfg.USER_AGENTS_DIR = tmp / "user-assets" / "agents"

    import app.db as dbm

    new_db = tmp / "workbench.db"
    dbm.DOMAIN_DB_PATH = new_db
    # connect()/db() 的默认参数在定义时绑定了真实路径，须重绑 __defaults__；
    # db() 由 @contextmanager 包装，真实默认参挂在 __wrapped__ 上。
    if dbm.connect.__defaults__:
        dbm.connect.__defaults__ = (new_db,)
    wrapped = getattr(dbm.db, "__wrapped__", None)
    if wrapped is not None and wrapped.__defaults__:
        wrapped.__defaults__ = (new_db,)
    if dbm.db.__defaults__:
        dbm.db.__defaults__ = (new_db,)

    from app.services import settings_service as ss

    ss.PRIVACY_FILE = tmp / "config" / "privacy.json"
    # LLM 接入配置（llm.json）与数据源配置必须一起隔离：
    # 它们是在 settings_service 导入时按 config.DATA_DIR 定格的，若只在 config 上改 DATA_DIR，
    # 套件里 save_llm_config 会把 base_url 写进**真实** data/config/llm.json。
    ss.LLM_CONFIG_FILE = tmp / "config" / "llm.json"
    ss.DATASOURCE_FILE = tmp / "config" / "datasource.json"
    ss.DATASOURCE_HEALTH_FILE = tmp / "config" / "datasource-health.json"
    ss.MEMORY_DIR = tmp / "workspace" / "memory"
    ss.MEMORY_INDEX = ss.MEMORY_DIR / "MEMORY.md"

    from app.services import material_service as ms

    ms.MATERIALS_DIR = tmp / "materials"
    ms.WORKSPACE_MATERIALS_DIR = tmp / "workspace" / "materials"

    from app.services import sync_service as sync

    sync.WORKSPACE_MATERIALS = tmp / "workspace" / "materials"

    import app.auth.tokens as tk

    tk.AUTH_DIR = tmp / "auth"
    tk.TOKENS_FILE = tk.AUTH_DIR / "tokens.json"

    # 插件体系：安装根、登记表、引擎挂载点（链接农场与 L2 patch）全部落临时目录，
    # 否则套件会往真实 data/plugins 里装夹具、改写真实 dsh_home/patches。
    from app.plugins import mount as pm

    from app.plugins import registry as preg

    preg.PLUGINS_DIR = tmp / "plugins"
    preg.REGISTRY_FILE = tmp / "plugins" / "registry.json"
    pm.SKILLS_FARM = tmp / "dsh_home" / "skills"
    pm.PLUGIN_MCP_PATCH = tmp / "dsh_home" / "patches" / "qxc-plugins.patch.yml"
    # 开发者模式开关落 wb_settings（领域库已随 isolate 隔离），无需额外重定向。


def isolate_assets(tmp: Path) -> None:
    """复制一份 engine-assets 到 tmp 并重定向资产路径（避免改写真实内置资产）。

    复制时跳过体积大的演示数据包 db（只读、且各套件按需另行指定），
    以及 __pycache__。先设 QXC_ASSETS_DIR 供随后导入的模块使用，
    再逐个重绑已导入模块的常量（两者缺一不可）。
    """
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    assets = tmp / "engine-assets"
    src = STUDIO_ROOT / "engine-assets"
    if not assets.exists() and src.is_dir():
        shutil.copytree(
            src,
            assets,
            ignore=shutil.ignore_patterns("data-pack", "__pycache__", "*.pyc"),
        )
    (assets / "data-pack").mkdir(parents=True, exist_ok=True)
    # 演示数据包按需软链真实只读文件：测试读它不会写，省去 5MB 拷贝
    demo_src = src / "data-pack" / "football_demo.db"
    demo_dst = assets / "data-pack" / "football_demo.db"
    if demo_src.exists() and not demo_dst.exists():
        try:
            os.symlink(demo_src, demo_dst)
        except OSError:
            shutil.copy2(demo_src, demo_dst)
    os.environ["QXC_ASSETS_DIR"] = str(assets)

    import app.config as cfg

    cfg.ASSETS_DIR = assets

    from app.services import settings_service as ss

    ss.PRIVACY_FILE = assets / "privacy" / "settings.json"
    ss.DEMO_DB_FILE = demo_dst

    from app.services import workshop_service as ws

    # 内置 Skill 扫描根（只读来源）
    ws.BUILTIN_SKILLS_DIR = assets / "skills"
    # 用户自建资产：落临时数据目录，绝不碰真实 data/user-assets/
    ws.USER_SKILLS_DIR = tmp / "user-assets" / "skills"
    ws.USER_AGENTS_DIR = tmp / "user-assets" / "agents"
    ws.USER_ASSETS_DIR = tmp / "user-assets"
    # 迁移只做一次（进程内标记）：不同套件/多次隔离都要重新检查一次旧布局
    ws._MIGRATION_DONE = False

    from app.plugins import mount as pm

    # 内置 Skill 源（插件挂载的链接农场同样以它为最高优先级来源）
    pm.BUILTIN_SKILLS = assets / "skills"

    from app.engine import dsh_runner as runner

    runner.ENGINE_ASSETS = assets
    runner.USER_AGENTS_DIR = tmp / "user-assets" / "agents"

    from app.engine import rules_loader as rl

    rl.RULES_DIR = assets / "rules"
    rl.BASE_PATCH = assets / "patches" / "qiuxiaoce.patch.yml"
