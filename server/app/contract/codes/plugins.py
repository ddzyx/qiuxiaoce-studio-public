"""plugins 模块错误码（登记规则见 contract/errors.py 文件头）。

插件安装把「谁的问题」拆得比较细：包体形态（不是 zip / 太大 / 路径越界）、清单不合规
（缺字段 / id 非法 / Skill 命名不对 / 版本要求不匹配）、许可（付费）、信任（未签名 /
签名不符 / 本机没公钥）、内容（疑似密钥 / 依赖未钉版）、目标状态（未安装 / 无旧版本 /
已装同 id 的另一种来源）、本机写入与依赖安装失败。

为什么每类都单独一个码：调用方（前端与 AI）据此决定完全不同的动作——改清单重打包、
去开发者模式、修版本、删掉包里的密钥、换源重试、还是重装依赖。混成一个 400 就只能瞎猜。
"""
from ..spec import e

CODES = {
    "PLUGIN_NOT_FOUND": e(
        404, "插件 {plugin_id} 未安装",
        "按 id 查本机插件登记表（data/plugins/registry.json）没有这条记录：从未装过、已卸载，"
        "或 id 拼错。开发者模式挂载的插件也登记在同一张表里。",
        "先调 GET /api/plugins 拿准确 id，再用该 id 重试；不要凭记忆构造 id，也不要去"
        "data/plugins/ 下手工造目录——不写登记表的目录引擎看不到。"),
    "PLUGIN_ID_INVALID": e(
        422, "{detail}",
        "插件 id 同时是安装目录名、密钥前缀和 MCP serverName 的来源，必须是小写 kebab"
        "（2-64 位，单个连字符分隔）；它还要转成 dsh 的 serverName（[A-Za-z0-9_-]{1,32}）。"
        "不合规的 id 会让插件装上但引擎永远发现不了。",
        "把清单 qxc-plugin.json 的 id 改成 kebab 名（如 acme-xg-tools）后重新打包，"
        "并保证目录内 Skill 的 frontmatter name 与目录名一致。"),
    "PLUGIN_MANIFEST_INVALID": e(
        422, "{detail}",
        "清单 qxc-plugin.json（manifest v2）不合规：manifest_version 必须为 2（v1 的 "
        "skill/mcp/agent_pack/prompt_pack 已废弃），必填 id/version/name/description/author/license，"
        "components 里的路径必须是包内相对路径且文件真实存在，mcp 组件必须写 entry、"
        "数据源插件必须声明 datasource_spec=qxc.datasource.v1。",
        "按 msg 修清单后重新打包再装；清单字段与示例见 plugin-sdk/schemas/qxc-plugin.v2.json。"
        "不要试图手工把解出来的目录塞进 data/plugins/ 蒙混过关——挂载与登记都不会认。"),
    "PLUGIN_SKILL_NAME": e(
        422, "{detail}",
        "dsh 只发现 <root>/<name>/SKILL.md，且 frontmatter 的 name 必须等于目录名、满足 kebab 契约。"
        "name 与目录名不一致的 Skill 会被引擎**静默跳过**：界面上看得见，引擎里永远不生效。",
        "把技能目录名与 SKILL.md 的 name 改成同一个 kebab 名后重新打包；"
        "装完用 GET /api/plugins/{id} 看 manifest.components.skills，再到工坊 Skill 列表确认能看到。"),
    "PLUGIN_PACKAGE_UNSAFE": e(
        422, "{detail}",
        "解包防线拒绝四类内容：条目路径含 .. 或绝对路径（zip-slip，会写到安装目录之外）、"
        "条目是符号链接（会指向包外的本机文件）、条目数超过 2000、解压后总量超过 80MB。",
        "在源目录里去掉链接与大文件后重新打包；这条拦截不能通过关掉校验绕过，"
        "也不要手工解压到 data/plugins/ 里伪装成已安装。"),
    "PLUGIN_PACKAGE_TOO_LARGE": e(
        413, "{detail}",
        "插件包上限是压缩后 20MB：模型权重、数据库文件、大量截图不应放进插件包。",
        "裁掉体积大的附件或改为运行时下载（并在 permissions.network_hosts 声明域名）后重新打包。"),
    "PLUGIN_HASH_MISMATCH": e(
        422, "{detail}",
        "云端下发的信封里带 sha256，本地重算的包体摘要与它不符：多半是下载被截断，"
        "或缓存里的包被改写过。装前校验的意义是避免把半截包解到安装目录里。",
        "重新下载一次（或换版本）再装；同一版本连续不符说明云端包体与清单不同步，"
        "需要发布者重新上传该版本，本地无法自行修复。"),
    "PLUGIN_LICENSE_PAID": e(
        403, "付费插件本期不支持安装",
        "清单 license.type=paid：本期只识别付费标记（界面可见、可展示价格），"
        "购买与授权校验在后续版本接入，本机没有任何有效的付费凭证。",
        "改用免费插件，或等付费流程上线后再装；不要通过改清单把 paid 改成 free 再装——"
        "那会绕开后续的授权校验。"),
    "PLUGIN_UNSIGNED": e(
        403, "该插件含可执行组件但未签名，只能在开发者模式下安装",
        "L2（MCP 子进程）与 L3（进程内后端 + 页面内前端）等同于在本机执行代码；"
        "商店签名的存在意义就是保证包来自审核过的发布者且未被改动。当前包内没有 "
        "qxc-plugin.sig，本机又未开启开发者模式。",
        "正规来源请从商店安装已签名版本；自己开发的插件在「插件 · 开发者模式」打开后，"
        "用 POST /api/plugins/dev-link 直接挂本地目录（不要反复往正式目录里塞未签名包）。"),
    "PLUGIN_SIGNATURE_INVALID": e(
        422, "{detail}",
        "签名校验没通过：qxc-plugin.sig 的内容必须是对「除签名文件外全部文件按路径排序后 "
        "路径\\0sha256\\n 拼接」的 Ed25519 签名（格式 ed25519:<base64>）。包里任何文件在签名后被改动、"
        "或签名文件来自别的包，都会走到这里。",
        "用开发套件的 pack 命令重新签名打包；不要手工改包内文件后沿用旧签名。"),
    "PLUGIN_SIGNING_KEY_MISSING": e(
        500, "本机还没有可用的商店签名公钥",
        "客户端内置的 Ed25519 公钥目前是占位值（正式公钥随商店服务上线后内置），"
        "因此任何签名包都无法验证通过。这是客户端版本状态，不是包的问题。",
        "用开发者模式安装本地包（未签名包在开发者模式下允许），或升级到内置了正式公钥的版本；"
        "不要为了让校验通过而放宽校验代码。"),
    "PLUGIN_SUSPECTED_SECRET": e(
        422, "{detail}",
        "包内文本文件命中高置信凭据特征（sk-、GitHub 令牌、AWS Key、私钥头、JWT）。"
        "插件发布包里带真实密钥会把密钥分发给所有安装者，也无法随卸载撤销。",
        "在源目录里删掉该密钥，改为在清单 permissions.secrets 声明短名（如 API_KEY），"
        "由用户在插件设置页填写；报错只指出文件路径，不会回显匹配内容。"),
    "PLUGIN_DEPENDENCY_UNPINNED": e(
        422, "{detail}",
        "L2 插件的 requirements.txt 必须逐行钉死版本（package==1.2.3）：插件的依赖装进它自己的 "
        ".venv，未钉版会让不同时间安装的用户拿到不同版本，故障无法复现。也不接受 -r/-e/目录/"
        "git 直装，那会把安装内容变成不确定的外部状态。",
        "把每行改成 == 钉版（含传递依赖的关键项）后重新打包；"
        "内网或离线环境可通过 QXC_PLUGIN_PIP_INDEX 指定镜像索引。"),
    "PLUGIN_DEPENDENCY_INSTALL_FAILED": e(
        500, "{detail}",
        "依赖安装（python -m venv + pip install -r）失败：常见原因是索引源不可达、"
        "某个钉版在索引里不存在、或本机缺编译工具链。插件文件本身已就位，但 L2 进程起不来。",
        "看 error.context.detail 的 pip 尾部输出：换 QXC_PLUGIN_PIP_INDEX 指向可达镜像，"
        "或让发布者修正钉版后重新打包，然后重试安装。", True),
    "PLUGIN_STUDIO_VERSION_MISMATCH": e(
        409, "{detail}",
        "清单 studio.min / studio.max 声明了兼容的 Studio 版本区间，当前版本不在区间内。"
        "跨版本装插件可能出现接口或资产契约不匹配（旧插件读新引擎、新插件要新接口）。",
        "升级 Studio 到区间内的版本，或让发布者发布兼容当前版本的插件版本；"
        "不要用改 studio.min 的方式强行安装。"),
    "PLUGIN_INSTALL_FAILED": e(
        500, "{detail}",
        "解包与校验都通过后，替换版本目录或写登记表时发生文件系统错误（磁盘满、权限不足、"
        "目录被占用）。安装流程先解到暂存目录、全部通过才切换 current，失败会自动回滚，"
        "已装好的旧版本不会被毁掉。",
        "检查数据目录所在磁盘剩余空间与属主权限后重试；重复失败把 request_id 与 msg 交给维护者。",
        True),
    "PLUGIN_ID_CONFLICT": e(
        409, "{detail}",
        "同一个插件 id 已存在另一份登记，且来源不兼容（例如已从包安装又去挂载本地目录，"
        "或更新包里的 id 与目标插件不一致）。两份内容并存会让挂载与数据目录打架。",
        "先 DELETE /api/plugins/{id} 卸载现有那份（开发者模式挂载的只删登记、不动本地目录），"
        "再装新的；更新请用 POST /api/plugins/{id}/update 并保证包内 id 与路径里的 id 一致。"),
    "PLUGIN_DEV_MODE_REQUIRED": e(
        403, "该操作需要先打开开发者模式",
        "挂载本地目录等于让本机直接执行未签名、未审核的代码（L2 子进程、L3 进程内后端）。"
        "开发者模式是用户显式承担该风险的开关，默认关闭。",
        "在「插件 · 开发者模式」打开开关（PUT /api/plugins/dev-mode），完成开发后关掉；"
        "日常安装商店插件不需要打开它。"),
    "PLUGIN_NO_ROLLBACK": e(
        409, "{detail}",
        "没有可回滚的目标版本：本机只装过一个版本（旧版本目录在更新时只保留 2 个），"
        "或该插件是开发者模式挂载（直接读本地目录，没有版本历史）。",
        "开发者模式挂载的插件直接改本地目录即可生效；已装包要换版本请用 "
        "POST /api/plugins/{id}/update 装目标版本，或先卸载再装。"),
    "PLUGIN_SECRET_NOT_DECLARED": e(
        422, "{detail}",
        "插件密钥只能写清单 permissions.secrets 里声明过的短名（实际键名统一加前缀 "
        "QXC_PLUGIN_<ID大写下划线>_ 后落 B 类凭据文件）。未声明的键一律拒绝："
        "否则插件可以藉用户输入偷存任意凭据。",
        "按 error.context 里列出的已声明短名重发；插件确实需要新密钥时，由发布者在清单里声明后重新装。"),
    "PLUGIN_DISABLED": e(
        409, "插件 {plugin_id} 已停用",
        "插件装了但当前是停用状态：停用即摘除全部挂载（Skill 软链、Prompt、L2 patch、"
        "L3 后端端点），所以它的后端接口一律返回本码，而不是空数据或 500。",
        "到「插件」页把该插件的开关打开（PUT /api/plugins/{plugin_id}/enabled），"
        "接口会在下一次请求恢复；不要在停用状态下反复重试或把它当成插件坏了。"),
    "PLUGIN_BACKEND_FAILED": e(
        500, "插件 {plugin_id} 的后端加载失败",
        "L3 插件的 backend 入口在导入或 register() 阶段抛了异常（语法错误、缺依赖、"
        "清单 components.backend.entry 写错等）。失败被隔离在该插件内，Studio 本体与其他插件不受影响。",
        "读 GET /api/plugins/{plugin_id}/logs 里的 l3.failed 行修代码后重新装或更新该插件；"
        "error.context.detail 里有中文失败原因。不要为了让接口通而改动宿主加载逻辑。"),
    "PLUGIN_SETTINGS_INVALID": e(
        422, "{detail}",
        "插件设置只接受 JSON 对象，且键必须落在插件自带 settings.schema.json 声明的属性里、"
        "类型要对得上。不认识的键写进去不会生效，还会让插件读到脏配置。",
        "按插件 settings_schema 修正键与类型后重发；密钥类配置不要写进设置（那是 "
        "PUT /api/plugins/{id}/secrets 的职责，设置文件是明文的）。"),
    # ---- 商店（原 store 模块并入 /api/plugins/store/*） ----
    "STORE_PACKAGE_INVALID": e(
        422, "{detail}",
        "发布侧打包只接受插件清单 v2：目录里必须有 qxc-plugin.json（manifest_version=2），"
        "旧的 manifest.json（store-manifest v1）已废弃，不做兼容读取；打包后体积上限 20MB。",
        "按 plugin-sdk/schemas/qxc-plugin.v2.json 写好 qxc-plugin.json 后重新打包；"
        "字段核对用 GET /api/plugins/<id> 看已装插件的 manifest 结构，不要手改安装目录里的文件。"),
    "STORE_PACKAGE_UNSAFE": e(
        422, "{detail}",
        "目录里出现符号链接或 Windows junction 时拒绝打包：链接会把目录外的私密文件"
        "（凭据、数据库、私人文档）一起打进发布包，而且打包侧看不出来。",
        "把链接换成真实文件或从包内移除后重新打包；这条拦截不能通过改用其它打包工具绕过。"),
    "STORE_SOURCE_DIR_MISSING": e(
        404, "{detail}",
        "打包与发布需要一个确实存在的本机目录：路径会先展开 ~ 与相对路径再检查，目录不存在就无法读取清单。",
        "核对目录路径后重发 POST /api/plugins/store/pack 或 POST /api/plugins/store/submit；"
        "目录里还必须有一份符合 qxc-plugin.v2 的 qxc-plugin.json。"),
    "STORE_LOGIN_REQUIRED": e(
        401, "该操作需要登录球小策账号",
        "提交审核、我的发布、评分评论都要带工作台授权令牌（X-ABV2-Token），令牌由球小策账号服务下发；"
        "浏览云端商店、下载、本地安装都不需要登录。",
        "先在「系统设置 → 数据源与账号」用球小策账号登录后重试；仍提示未登录时看 GET /api/system/credentials-check "
        "是否报令牌问题（令牌损坏或刷新被拒都要重新登录）。"),
    "STORE_PLUGIN_NOT_FOUND": e(
        404, "{detail}",
        "云端没有这个插件或这个版本：可能是 id 拼错、作者已停止分发，或该版本被清理。"
        "云端按账号隔离「我的发布」，别人的私有提交在这里也表现为不存在。",
        "先用 GET /api/plugins/store/browse 或 GET /api/plugins/store/detail/<id> 确认 id 与可用版本，再调 "
        "POST /api/plugins/store/install；不要凭记忆构造 id 或版本号。"),
    "STORE_NOT_APPROVED": e(
        409, "{detail}",
        "该版本还没通过云端审核（状态 pending / rejected），云服务只允许下载 approved 且已签名的包；"
        "插件从未上架时 latest_version 为空，同样落在这里。",
        "换一个已上架版本，或用 GET /api/plugins/store/mine 看自己提交版本的审核状态；"
        "作者要走完审核（管理员 approve）才会出现在可安装列表里，客户端无法绕过。"),
    "STORE_SUBMIT_CONFLICT": e(
        409, "{detail}",
        "提交与云端现状冲突：插件 id 已被别的账号占用（CLOUD_PLUGIN_TAKEN）、本账号已有该 id 但服务端判定"
        "应走追加版本、新版本号未严格大于已提交过的最大版本（CLOUD_VERSION_NOT_INCREASING），"
        "或当前账号不是该插件作者（CLOUD_NOT_AUTHOR）。",
        "按 error.context.cloud_code 处理：TAKEN → 改清单里的 id 后重新打包；VERSION_NOT_INCREASING → "
        "把 qxc-plugin.json 的 version 提到比历史上都大；NOT_AUTHOR → 用提交者的账号登录。"
        "已 approved 的版本不可覆盖，改内容必须发更高版本。"),
    "STORE_SUBMIT_REJECTED": e(
        422, "{detail}",
        "云端自动审核把这次提交驳回了：清单结构/命名/版本、解包安全（路径穿越、符号链接）、包内密钥扫描、"
        "措辞合规、L2 声明（requirements 钉版、network_hosts）任一硬项失败即整包拒绝，"
        "具体规则代号在 error.context.cloud_code。",
        "按 cloud_code 修包后重新打包提交：清单/结构问题改 qxc-plugin.json，密钥问题删掉包内真实密钥"
        "（用占位符并改走插件 secrets），措辞问题改文案，L2 问题钉版并声明 network_hosts。"
        "不要绕过审核直接调云端接口，也不要为了过审删掉校验。"),
    "STORE_REMOTE_REJECTED": e(
        502, "{detail}",
        "云端返回了 4xx 且不属于上面几类（参数被拒、评分越界、账号无权限等）；"
        "云服务用统一外壳表达失败，服务端只透出业务 msg 与 cloud_code，不复制原始响应正文。",
        "看 error.context.cloud_code 与 msg 判断下一步；参数类问题改请求后重试，权限类问题先确认"
        "「系统设置 → 数据源与账号」登录的是哪个账号。持续失败时先用 GET /api/plugins/store/browse 确认云服务本身可用。",
        True),
}
