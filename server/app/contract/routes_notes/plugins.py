"""plugins 路由模块各端点的成功说明（键=端点函数名；三段式：给什么 / 何时会空或缺及原因 / 下一步）。"""

NOTES = {
    "list_plugins": (
        "返回 data：已装插件数组，每项含 id、name、version、level（1/2/3）、level_name、enabled、"
        "source（builtin/official/store/local/dev）、signed、installed_at、conflicts（与内置或其他插件"
        "重名的 Skill 名数组）、permissions（network_hosts / filesystem / secrets 短名 / notes / components 计数）、"
        "secrets_configured（已配置的密钥短名，只有名字没有值）。从未装过插件时是空数组——新装机的正常状态，"
        "不是故障；要装插件用 POST /api/plugins/install 或 POST /api/plugins/dev-link。"
    ),
    "plugin_detail": (
        "返回 data：单个插件详情，在列表字段之外还有 manifest（规范化后的清单原文）、versions（已保留的版本目录，"
        "按时间倒序）、settings（非机密设置）、settings_schema、secrets_configured、log_file、content_dir。"
        "id 未安装返回 PLUGIN_NOT_FOUND（不是 500）；versions 为空表示该插件只有一个版本或是开发者模式挂载。"
        "改动插件请用对应接口（enabled / update / rollback / settings / secrets），不要直接改 content_dir 里的文件。"
    ),
    "install_plugin": (
        "返回 data：安装后的插件登记项（含 id/version/level/enabled/source/sha256/signed/permissions）。"
        "上传的是打包工具产出的 zip（顶层 qxc-plugin.json，压缩后 ≤20MB、解压 ≤80MB / 2000 条目）；"
        "安装前依次校验体积、摘要、清单 v2、付费标记、Ed25519 签名、包内疑似密钥、zip-slip 与链接条目，"
        "L2 还会装钉版依赖。未签名的 L2/L3 包在非开发者模式返回 PLUGIN_UNSIGNED。"
        "装完 L1 资产与角色新建会话即生效；L2 工具插件写进引擎 patch，需引擎重载（接口会自动回收引擎实例）。"
    ),
    "dev_link": (
        "返回 data：登记项（source=dev、dev_path=本地目录）。开发者模式下把本地目录挂成插件：不复制、不签名、"
        "改文件即生效，用于 plugin-sdk 的 dev 流程。未打开开发者模式返回 PLUGIN_DEV_MODE_REQUIRED；"
        "目录内缺 qxc-plugin.json 返回 PLUGIN_MANIFEST_INVALID；同 id 已从包安装时返回 PLUGIN_ID_CONFLICT"
        "（先卸载再挂）。它指向的是你自己的代码目录，卸载只删登记、不动该目录。"
    ),
    "set_plugin_enabled": (
        "返回 data：{id, enabled}。只切挂载开关、不删文件：停用即摘掉 Skill 软链、回收插件 Prompt、"
        "移出 L2 patch；启用即按当前版本重建挂载。接口会自动回收引擎实例，新建会话读到新状态。"
        "id 未安装返回 PLUGIN_NOT_FOUND。要删文件请用 DELETE /api/plugins/{id}。"
    ),
    "update_plugin": (
        "返回 data：更新后的登记项（version 为新版本）。上传同 id 的新版本包，包内 id 必须与路径里的 id 一致"
        "（否则 PLUGIN_ID_CONFLICT）；新版本先解到暂存目录并全部校验通过才切 current，任何一步失败自动回滚到"
        "原版本（旧版本目录保留在 versions/ 下，可用 rollback 切回）。校验失败的错误码与首次安装相同。"
    ),
    "rollback_plugin": (
        "返回 data：回滚后的登记项（version 为切回的目标版本）。切回 versions/ 下最近一个非当前版本，"
        "并重建挂载。只装过一个版本或开发者模式挂载返回 PLUGIN_NO_ROLLBACK；id 未安装返回 PLUGIN_NOT_FOUND。"
        "回滚不删新版本目录，需要时可用 update 再装回去。"
    ),
    "uninstall_plugin": (
        "返回 data：{id, removed:true, data_kept}。同时摘挂载（Skill 软链、插件 Prompt、L2 patch 条目）、"
        "删版本目录与 .venv、删登记；query 参数 keep_data=true（默认）保留 data/plugins/<id>/data 插件私有数据，"
        "false 一并删除。开发者模式挂载的插件只删登记与运行文件，不动本地代码目录。"
        "id 未安装返回 PLUGIN_NOT_FOUND（重复卸载同样是这个码）。"
    ),
    "get_plugin_settings": (
        "返回 data：插件非机密设置对象（data/plugins/<id>/settings.json 的内容），文件不存在返回空对象——"
        "这是插件从未保存过设置的正常状态。设置里不该出现密钥（密钥走 PUT /api/plugins/{id}/secrets）。"
        "id 未安装返回 PLUGIN_NOT_FOUND；要改设置用 PUT 同路径。"
    ),
    "put_plugin_settings": (
        "返回 data：保存后的设置对象（整体覆盖，不做局部合并）。键必须落在插件 settings.schema.json 声明的"
        "属性内且类型匹配，否则 PLUGIN_SETTINGS_INVALID。这里是明文存储的普通配置，"
        "密钥、令牌、密码一律不要写进来（那是 secrets 接口的事）。"
    ),
    "put_plugin_secrets": (
        "返回 data：{id, configured:[短名...]}——只回显「哪些密钥已配置」，**绝不返回值**；"
        "传空串表示删除该键。请求体 {secrets: {短名: 值}}，短名必须已在清单 permissions.secrets 声明"
        "（否则 PLUGIN_SECRET_NOT_DECLARED），实际写入 B 类凭据文件的键名是 QXC_PLUGIN_<ID>_<短名>。"
        "写入后 L2 子进程下次启动即读到新值；要确认有没有配上，读 configured 字段即可。"
    ),
    "plugin_logs": (
        "返回 data：{id, log_file, lines（最近 N 行）, truncated}——插件生命周期与依赖安装的日志尾。"
        "lines 为空表示该插件还没有写过日志（install/enable/disable/update 等事件都会落一行），不是故障。"
        "query 参数 limit 默认 200、上限 1000；排查 L2 起不来时先看这里，再看引擎日志。"
    ),
    "get_dev_mode": (
        "返回 data：{enabled}——开发者模式开关状态（存 wb_settings，非机密）。默认关闭。"
        "开启后允许 ① 安装未签名的 L2/L3 包 ② 用 dev-link 挂载本地目录；它与正式安装互不影响，"
        "关闭后已装的插件保持不变。"
    ),
    "put_dev_mode": (
        "返回 data：{enabled}（开关后的状态）。打开后界面上必须给出明确风险提示：未签名 L2/L3 等同在本机"
        "执行任意代码（可读写文件、访问网络）。关掉它不会卸载已装插件，只是不再允许新的未签名来源。"
        "请求体 {enabled: true/false}。"
    ),
    "store_installed": (
        "返回 data：已装插件数组，与 GET /api/plugins 同源同结构（id、name、version、level、enabled、"
        "source、signed、conflicts、permissions、secrets_configured）。"
        "从未装过插件时返回空数组——新装机的正常状态，不是故障；云端安装走 POST /api/plugins/store/install。"
    ),
    "store_browse": (
        "返回 data：云端商店返回的分页结构（含 items 数组与总条数），每项是已上架的插件。浏览无需登录，未登录也能看全量清单。"
        "离线或云端不可达时返回 UPSTREAM_UNAVAILABLE（service=Studio 云服务），不是空列表——不要把 502 当成「商店里没有插件」。"
        "分页 page 从 1 开始，q 为关键词。"
    ),
    "store_detail": (
        "返回 data：单个云端插件详情（含版本列表与清单摘要）。slug 是云端包 id（kebab）。包不存在或已下架时返回 "
        "STORE_PLUGIN_NOT_FOUND / STORE_REMOTE_REJECTED，不代表本机的安装状态。"
        "选定版本后用 POST /api/plugins/store/install 安装；本机是否已装看 GET /api/plugins。"
    ),
    "store_install": (
        "返回 data：从云端商店下载并安装后的插件摘要（id/version/level/enabled/source=store/signed/permissions）。"
        "安装前依次校验 sha256（PLUGIN_HASH_MISMATCH）、清单 v2、付费标记（PLUGIN_LICENSE_PAID）、Ed25519 签名与包内疑似密钥，"
        "安装后会自动回收空闲引擎实例，新建会话即生效。"
    ),
    "store_install_cloud": (
        "与 POST /api/plugins/store/install 同义，返回从云端商店下载并安装后的插件摘要。"
        "安装前走摘要、签名与解包安全校验，接口已自动回收空闲引擎实例。"
    ),
    "store_install_local": (
        "返回 data：本地 zip 导入安装后的插件摘要（source=local）。校验与 /api/plugins/install 同一套："
        "清单不合规 PLUGIN_MANIFEST_INVALID、体积超限 PLUGIN_PACKAGE_TOO_LARGE、路径穿越或含链接 PLUGIN_PACKAGE_UNSAFE。"
    ),
    "store_uninstall": (
        "返回 data：{id, removed:true, data_kept}。同时摘挂载并删版本目录，本路径固定保留插件私有数据"
        "（要连数据一起删用 DELETE /api/plugins/<id>?keep_data=false）。id 未安装返回 PLUGIN_NOT_FOUND。"
    ),
    "store_set_enabled": (
        "返回 data：{id, enabled}。只切挂载开关、不删文件，并自动回收空闲引擎实例。"
        "请求体必须是 {id, enabled}；id 未安装返回 PLUGIN_NOT_FOUND。"
    ),
    "store_pack": (
        "返回 data：{file, filename, size, sha256, manifest}，zip 写到 exports/store/<id>-<version>.zip。"
        "目录内必须有 qxc-plugin.json（manifest v2）且不含符号链接/junction，打包只读不写安装状态。"
    ),
    "store_submit": (
        "返回 data：云端提交结果（提交后进入审核）。需要登录：未登录返回 STORE_LOGIN_REQUIRED（先在「系统设置 → 数据源与账号」登录）；"
        "提交前会先走与 pack 相同的本地校验，缺 qxc-plugin.json 或含链接会在本地被拒。"
    ),
    "store_mine": (
        "返回 data：我提交过的包数组（含各版本审核状态）。需要登录，未登录返回 STORE_LOGIN_REQUIRED；"
        "返回空数组表示该账号还没有提交记录（不是故障）。改完再提交请先升 version。"
    ),
    "store_my": (
        "与 GET /api/plugins/store/mine 同义，返回当前登录账号提交过的插件包及各版本审核状态。"
        "未登录返回 STORE_LOGIN_REQUIRED；空数组表示尚未提交过。"
    ),
    "store_list_reviews": (
        "返回 data：某包的评分与评论汇总（平均分、条数、评论列表）。匿名可读、无需登录；"
        "slug 不存在或评论接口不可达时分别返回 STORE_PLUGIN_NOT_FOUND / UPSTREAM_UNAVAILABLE。"
    ),
    "store_add_review": (
        "返回 data：更新后的评分汇总。需要登录，未登录返回 STORE_LOGIN_REQUIRED；rating 一般 1~5，comment 可为空，"
        "同一账号对同一包重复提交会覆盖旧评价。不要写入本机路径、凭据或他人隐私信息。"
    ),
    "store_source": (
        "返回 data：{base}——当前商店云服务基址（默认取端点表 cloud，可用环境变量 QXC_STORE_BASE_URL 覆盖为自建云服务）。"
        "纯本地配置读取、不联网；可访问性以 GET /api/plugins/store/browse 为准。"
    ),
}
