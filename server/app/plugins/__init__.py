"""球小策 Studio 插件体系（L1 资产 / L2 MCP / L3 扩展）。

所属：server/app/plugins。
职责划分（对外只用本包，不直接碰内部模块的私有函数）：
- manifest.py  清单 qxc-plugin.json（v2）解析、校验、等级推导、密钥键名映射；
- registry.py  安装登记表 data/plugins/registry.json 的读写（进程内锁 + 原子替换）；
- signing.py   包签名口径与 Ed25519 校验（公钥内置，私钥只在云服务）；
- installer.py 安装 / 更新 / 回滚 / 启停 / 卸载 / 开发者模式挂载本地目录；
- mount.py     挂到引擎：L1 链接农场与 Prompt/规则/字典，L2 生成 stdio patch。

约定：
- 安装根经 config.PLUGINS_DIR 推导，随 QXC_DATA_DIR 迁移，永不入库；
- 拒绝原因用 PluginError.kind 表达，路由层映射成 contract/codes/plugins.py 的稳定错误码。
"""
from .errors import PluginError

__all__ = ["PluginError"]
