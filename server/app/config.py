"""球小策 AI 工作台后端全局配置。

约定：
- 全部路径基于工程根推导，禁止硬编码绝对路径。
- 数据（SQLite 领域库、dsh_home、workspace）统一落在 data/（可经 QXC_DATA_DIR 迁移），已被 gitignore。
"""
import os
import sys
from pathlib import Path

# 工程根推导（冻结感知，2026-10-06 打包地基）：
# - 开发布局 <root>/server/app/config.py -> parents[2] = 仓库根；
# - 冻结布局 PyInstaller 把 server/ 目录层折叠为 <appdir>/_internal/app/config.pyc，
#   parents[2] 会指到应用根（engine-assets/mcp 全部找错位置，实测踩坑），
#   根实为 parents[1] = _internal —— 资产与数据文件都镜像在这一层。
if getattr(sys, "frozen", False):
    STUDIO_ROOT = Path(__file__).resolve().parents[1]
else:
    STUDIO_ROOT = Path(__file__).resolve().parents[2]
# 凭据公共模块同时供业务后端与 MCP 使用。
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

# studio/server/app/config.py -> parents[1] = studio/server
SERVER_DIR = STUDIO_ROOT / "server"
# 数据根目录可覆盖（唯一受支持的隔离入口）：QXC_DATA_DIR 指向临时目录后，
# 领域库/工作区/dsh_home/PID 全部随之迁移——测试与多环境必须用它隔离，
# 避免直跑脚本把探针数据写进用户真实 data/。默认为 studio/data/。
_DATA_OVERRIDE = (os.environ.get("QXC_DATA_DIR") or "").strip()
DATA_DIR = Path(_DATA_OVERRIDE).expanduser() if _DATA_OVERRIDE else STUDIO_ROOT / "data"
WORKSPACE_DIR = DATA_DIR / "workspace"
DSH_HOME_DIR = DATA_DIR / "dsh_home"

# 用户自建资产根目录（工坊创建的 Skill 与自定义 Agent 角色）。
# 与 engine-assets/ 严格分离：engine-assets/ 随发行版分发、运行时只读，
# 任何代码不得往它写文件；用户资产落数据根，随 QXC_DATA_DIR 迁移，
# 永不入库、不随安装包分发（消除升级覆盖、打包误带、只读安装写失败三个坑）。
# 布局：skills/<key>/SKILL.md（含 .qxc-user 标记）、agents/<key>.md（自定义角色）、
#      skills/user-agents/SKILL.md（程序生成的角色宿主 Skill，供引擎发现）。
USER_ASSETS_DIR = DATA_DIR / "user-assets"
USER_SKILLS_DIR = USER_ASSETS_DIR / "skills"
USER_AGENTS_DIR = USER_ASSETS_DIR / "agents"

# 插件安装根（L1 资产 / L2 MCP / L3 扩展全部落这里，随 QXC_DATA_DIR 迁移，永不入库）。
# 布局：registry.json、<id>/versions/<ver>/、<id>/current（软链）、<id>/.venv（L2 依赖）、
#       <id>/data（插件私有数据）、<id>/settings.json（非机密设置）、<id>/logs。
PLUGINS_DIR = DATA_DIR / "plugins"
# L2 插件装依赖时的索引源：企业内网镜像或离线 wheel 目录（file:///...）都填这里，
# 留空用 pip 默认源。非机密，可随时改。
PLUGIN_PIP_INDEX = (os.environ.get("QXC_PLUGIN_PIP_INDEX") or "").strip()

# 内置资产根目录（Skill/规则/patches/数据字典/隐私默认值）。可经 QXC_ASSETS_DIR 覆盖：
# 测试必须把它指向临时副本，否则套件会创建/删除真实内置角色与 Skill；
# 自托管部署也可借此把资产树放到别处。默认 studio/engine-assets。
_ASSETS_OVERRIDE = (os.environ.get("QXC_ASSETS_DIR") or "").strip()
ASSETS_DIR = (
    Path(_ASSETS_OVERRIDE).expanduser() if _ASSETS_OVERRIDE else STUDIO_ROOT / "engine-assets"
)

# 本地凭据文件（gitignore 覆盖，永不入库；LLM 网关/数据源凭据的唯一落点）
ENV_FILE = SERVER_DIR / ".env"

# 领域库（业务层自有数据；判断库/账本库复用 engine-assets 既有 SQLite，不在此列）
DOMAIN_DB_PATH = DATA_DIR / "workbench.db"

# 统一本地标准足球库与缓存更新策略配置（qxc 云端落库缓存与 local 本地导入镜像共用）
FOOTBALL_DB_PATH = DATA_DIR / "football.db"
CACHE_POLICY_FILE = DATA_DIR / "config" / "cache_policy.json"

# 隐私四开关（D10）：运行态用户状态，落数据目录——冻结打包后安装目录只读，
# 历史上放 engine-assets/privacy/ 会写坏安装包（2026-10-06 打包地基修正）。
# 文件缺失时全部读者按默认全关回退，故无需随包分发默认文件。
PRIVACY_FILE = DATA_DIR / "config" / "privacy.json"

# 服务监听（默认回环 8620）。QXC_HOST/QXC_PORT 供冻结打包与服务器自托管覆盖——
# 开发期 singleton.py 与 entry.py 都从这里取值，桌面壳与服务器部署不改代码只改环境。
HOST = (os.environ.get("QXC_HOST") or "127.0.0.1").strip() or "127.0.0.1"
try:
    PORT = int((os.environ.get("QXC_PORT") or "8620").strip() or "8620")
except ValueError:
    PORT = 8620

# 前端构建产物（单端口静态托管）：FastAPI 同端口服务页面与 API。
# 开发期 web/dist 通常不存在（走 Vite 5173 代理），挂载自动跳过；
# 冻结打包与服务器部署时 dist 随包/随仓库就位，STUDIO_ROOT 推导在两种布局下一致。
WEB_DIST_DIR = STUDIO_ROOT / "web" / "dist"

# 账号授权服务器与客户端注册（默认球小策官网；本地联调桩用 QXC_AUTH_BASE_URL 指向 mock）。
# 用 or 兜底：.env 里写 `QXC_AUTH_BASE_URL=`（空串）时 os.environ.get 的默认值不生效。
# 授权路由与云同步共用同一份口径，避免两处各写一遍漂移。
AUTH_ISSUER = os.environ.get("QXC_AUTH_BASE_URL") or "https://www.qiuxiaoce.com"
AUTH_CLIENT_ID = os.environ.get("QXC_AUTH_CLIENT_ID") or "qiuxiaoce-workbench"

# PID 文件（singleton.py 单实例启动器使用）
PID_FILE = DATA_DIR / "server.pid"

# ---------------------------------------------------------------------------
# 版本探测与断联自愈（方案第八章）：发布清单来源、端点表、更新状态缓存
# ---------------------------------------------------------------------------
# 更新状态缓存与端点表都落数据目录（非机密、可随时删除，缺失时按默认值回退）。
UPDATE_STATE_FILE = DATA_DIR / "config" / "update-state.json"
REMOTE_CONFIG_FILE = DATA_DIR / "config" / "remote-config.json"
REMOTE_KB_DIR = DATA_DIR / "remote-kb"
ENDPOINTS_FILE = DATA_DIR / "config" / "endpoints.json"
# Studio 云服务默认地址：清单下发 endpoints.cloud 后由端点表接管，这里只是最后兜底。
CLOUD_API_BASE_DEFAULT = "https://studio.qiuxiaoce.com/cloud/v1"

# 仓库公开地址（离线指南与关于页展示用；GitHub 主仓 + Gitee 国内镜像）
REPO_URL = "https://github.com/ddzyx/qiuxiaoce-studio-public.git"
REPO_MIRROR_URL = "https://gitee.com/ddzyx/qiuxiaoce-studio-public.git"
