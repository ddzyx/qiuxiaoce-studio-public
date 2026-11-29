"""workshop 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "list_skills": (
        "返回 data：已装 Skill 数组，每项含 key（目录名，同时是引擎侧 skill 名）、name（正文首个 H1 或 frontmatter 的 name）、"
        "description、when_to_use、user（是否本机自建）、editable（只有自建且非保留目录才为 true）、reserved（是否 user-agents 宿主目录）、"
        "roles（该 Skill 下的角色档案数）、conflict（是否与另一个来源同名）。数组 = 内置 engine-assets/skills 在前、"
        "用户自建 <数据根>/user-assets/skills 在后；同名时内置优先，用户那一项标 conflict=true 且不会被引擎加载，"
        "需要改名另建才能生效。列表为空说明两个来源都没有 SKILL.md，是新装机或资产目录缺失的正常状态，不是故障。"
        "要改写或删除只能针对 editable=true 的项：内置项请用 POST /api/workshop/skills 新建自建副本，"
        "禁止直接编辑 engine-assets/skills 下的文件（随版本发布，会被覆盖）。"
    ),
    "list_agents": (
        "返回 data：Agent 角色数组，每项含 key（内置编排者为 orchestrator，其余形如 <skill>/<role>）、name、source、desc、editable。"
        "首项恒为工作台注入的主编排者（不是文件资产）；其余来自内置 Skill 目录下的 roles/*.md "
        "与用户自建角色（<数据根>/user-assets/agents/*.md，key 形如 user-agents/<role>）。"
        "某个 Skill 没有 roles 目录或目录为空时，该 Skill 的角色不会出现在列表里——角色档案没写就不会凭空产生。"
        "自定义角色的增删改走 POST/PUT/DELETE /api/workshop/agents；内置角色只读，需要改分工时新建一个自建角色再在推演里指名使用。"
    ),
    "list_rules": (
        "返回 data：内置全局规则数组，每项含 key、name、body、file 与 injection（该规则是否真被拼进引擎 patch 的状态）。"
        "规则由 rules_loader 在引擎启动时并入 personaPrefix，工作台只读展示、不提供编辑。"
        "数组为空表示本机没有 engine-assets/rules/*.md；injection.injected=false 时按 injection.reason 排查，"
        "不要据此对外宣称「规则已生效」。"
    ),
    "get_skill": (
        "返回 data：单个 Skill 详情，含 key、name、description、when_to_use、body（正文，编辑器回填用）、user、editable。"
        "key 必须满足引擎的 kebab 命名（小写字母、数字与单个连字符），不合规返回 WORKSHOP_NAME_INVALID，不存在返回 "
        "WORKSHOP_ASSET_NOT_FOUND。内置 Skill 可以读（editable=false）：要改内容请新建自建 Skill，不要直接写 engine-assets 下的文件。"
    ),
    "create_skill": (
        "返回 data：新建的 Skill 详情（与 GET /api/workshop/skills/{key} 同结构）。key 必须显式给出（不填会被命名校验拒绝），"
        "它同时是目录名与引擎侧 skill 名，frontmatter 的 name 会被写成该 key——这是引擎硬约束，name 与目录名不一致会被静默跳过。"
        "写入用户资产根 <数据根>/user-assets/skills/<key>/（随 QXC_DATA_DIR 迁移，不入库、不随安装包分发）并打 .qxc-user 标记；"
        "engine-assets/ 是只读内置目录，本端点不往里写。与内置同名会被拒绝（内置优先），换名重建；新建推演即加载，已打开的会话需重开。"
    ),
    "update_skill": (
        "返回 data：更新后的 Skill 详情。只允许改自建资产（目录内有 .qxc-user 标记）：内置 Skill 返回 WORKSHOP_BUILTIN_READONLY，"
        "user-agents 宿主目录返回 WORKSHOP_RESERVED_ASSET（它由「工坊 · Agent 角色」页维护）。key 不改名——要换名字就新建后删除旧的；"
        "正文上限 64KB，超限或字段被写坏会返回 WORKSHOP_FIELD_INVALID。"
    ),
    "delete_skill": (
        "删除整个 Skill 目录（含 .qxc-user 标记与 roles/ 下的角色档案），成功后 data=null；本端点声明 204，契约层统一改回 200 + data=null，"
        "不要把空 body 当失败。只允许删自建资产：内置 Skill 返回 WORKSHOP_BUILTIN_READONLY，user-agents 返回 WORKSHOP_RESERVED_ASSET。"
        "删除不可撤销：删前先 GET /api/workshop/skills/{key} 备份 body，或把内容另存为一个新 Skill。"
    ),
    "get_agent": (
        "返回 data：自定义 Agent 角色详情，含 key（角色文件名）、name（首行标题去掉「角色：」前缀）、body、editable。"
        "本端点只读用户资产根下的 <数据根>/user-assets/agents/<key>.md（自定义角色）；内置角色档案（如 football-agent-roles/*）用 "
        "GET /api/workshop/agents 拿清单，不能通过本端点读取。角色不存在返回 WORKSHOP_ASSET_NOT_FOUND。"
    ),
    "create_agent": (
        "返回 data：新建角色详情。写入 <数据根>/user-assets/agents/<key>.md，同时重写宿主 Skill "
        "<数据根>/user-assets/skills/user-agents/SKILL.md 的角色索引"
        "（让主 Agent 知道有哪些自定义角色），并把该角色同步到工作区 agent-roles/user-agents/ 镜像。"
        "key 必须 kebab，正文上限 32KB。新建推演即生效，已打开的会话需重开才会用上新角色。"
    ),
    "update_agent": (
        "返回 data：更新后的角色详情。只覆盖 <数据根>/user-assets/agents/<key>.md 的标题与正文，并即时刷新宿主索引与工作区镜像，"
        "让后续 run 读到新分工。角色不存在返回 WORKSHOP_ASSET_NOT_FOUND；名称为空、正文为空或超 32KB 返回 "
        "WORKSHOP_FIELD_INVALID。内置角色（football-agent-roles/*）不在本端点可改范围。"
    ),
    "delete_agent": (
        "删除自定义角色档案并重写宿主索引、清掉工作区镜像，成功后 data=null（204 在契约层改为 200 + data=null）。"
        "只作用于 <数据根>/user-assets/agents/<key>.md：内置角色档案不在此范围，key 不合规或不存在分别返回 "
        "WORKSHOP_NAME_INVALID / WORKSHOP_ASSET_NOT_FOUND。删除不可撤销。"
    ),
    "list_prompts": (
        "返回 data：Prompt 数组，含 id、name、content、source（builtin 为内置快捷指令，user 为自建，store:<slug> 为商店 "
        "prompt_pack 导入）、builtin_key、editable、created_at、updated_at。排序为内置在前（按种子序）、自建按更新时间倒序。"
        "source=builtin 的条目只读；列表为空说明库里还没有任何 Prompt（可 POST 新建），不是故障。"
    ),
    "create_prompt": (
        "返回 data：新建的 Prompt（含自增 id）。name 必填且不超过 100 字，content 允许为空字符串。"
        "source 由服务端决定：本端点建的是 user 自建项，只有商店 prompt_pack 导入的才带 store:<slug> 标记（卸载时按标记回收）。"
        "要改内容请用 PUT /api/workshop/prompts/{id}，不要直接改库。"
    ),
    "update_prompt": (
        "返回 data：更新后的 Prompt。按 id 定位：不存在返回 WORKSHOP_ASSET_NOT_FOUND；source=builtin 的内置快捷指令返回 "
        "WORKSHOP_BUILTIN_READONLY（内置项随版本发布，改不了也不会被覆盖）。想保留内置原文又做本地定制，请新建一条自建 Prompt。"
    ),
    "delete_prompt": (
        "按 id 删除 Prompt，成功后 data=null（204 在契约层改为 200 + data=null）。不存在返回 WORKSHOP_ASSET_NOT_FOUND，"
        "内置快捷指令（source=builtin）返回 WORKSHOP_BUILTIN_READONLY。商店导入的 Prompt（source=store:<slug>）可以删，"
        "但重新启用那个 prompt_pack 时会按安装目录重新导入，删了不等于永久屏蔽。"
    ),
    "pack_plugin": (
        "把用户选定的本地自建资产（skills/agents/rules/prompts/report_prompts 至少选 1 项）按 qxc-plugin.json v2 规范"
        "本地合规审计并打包为 .zip，落盘至 <数据根>/exports/workshop/<id>-<version>.zip，"
        "返回 data：{filename, download_url, size_bytes, manifest, audit}（不返回本机绝对路径与任何凭据）。"
        "未选任何资产、命名不合规或选到内置只读资产返回 WORKSHOP_*（400/404/409）；命中站点禁用词或疑似密钥返回 "
        "WORKSHOP_PACKAGE_REJECTED（422）；目录超限或软链风险返回 STORE_PACKAGE_*（422）。"
        "成功后可通过 data.download_url 下载压缩包自用，或改用 POST /api/workshop/submit-plugin 直接投稿到云商店。"
    ),
    "download_packed_plugin": (
        "下载由 POST /api/workshop/pack-plugin 本地生成并落盘的插件压缩包（原始 application/zip 二进制流，不套 JSON 外壳）。"
        "只允许安全文件名（<id>-<version>.zip）且严格限制在 <数据根>/exports/workshop 目录内，"
        "文件名非法返回 WORKSHOP_NAME_INVALID（400），文件不存在返回 WORKSHOP_ASSET_NOT_FOUND（404）。"
        "前端应直接使用 <a download> 或 window.open 触发下载，不要按 JSON 解析成功响应体。"
    ),
    "get_routing": (
        "返回 data：{disabled_skills, disabled_agents, bindings, scenes}，其中 scenes 列出 6 个内置业务场景"
        "（prematch / intel / postmatch / plain / market / default_chat）的当前绑定、推荐默认与资产是否被停用标记。"
        "该接口只读返回持久化在 wb_settings 中的用户路由配置，任何时候都不会为空。"
        "前端「工坊 · 默认绑定」与输入框「技能 / 角色」选择器均以此为准；若需改动开关或绑定，"
        "分别调用 PUT /api/workshop/routing/toggle 与 PUT /api/workshop/routing/bindings。"
    ),
    "toggle_asset": (
        "返回 data：更新后的完整路由状态（与 GET /api/workshop/routing 同结构，外加 changed 摘要）。"
        "允许对内置或自建 Skill / Agent 角色独立切换启用/停用，并即时同步技能链接农场与工作区角色镜像。"
        "保留目录 user-agents 与内置主编排者 orchestrator 不允许停用（返回 WORKSHOP_RESERVED_ASSET）；"
        "不存在的资产返回 WORKSHOP_ASSET_NOT_FOUND。"
    ),
    "update_routing_bindings": (
        "返回 data：更新后的完整路由状态。支持同时修改多个场景的默认 Skill / 专家角色，"
        "或传 reset=true 恢复推荐默认绑定。引用不存在或当前处于停用状态的资产会被拒绝（WORKSHOP_FIELD_INVALID）。"
        "生效顺序为：聊天输入框手动指定 > 匹配场景默认绑定 > AI 自动语义路由。"
    ),
    "get_asset_override_detail": (
        "返回 data：按 kind（skill / agent / rule / report_template / prompt）与 key 读取完整资产编辑详情，"
        "含正文与 is_builtin、customized（是否已被本机覆写）标记。若资产不存在返回 WORKSHOP_ASSET_NOT_FOUND，"
        "系统保留宿主（user-agents / orchestrator）返回 WORKSHOP_RESERVED_ASSET。前端点卡片「编辑」按钮时先调此接口回填弹窗。"
    ),
    "save_asset_override": (
        "返回 data：保存后的最新资产详情（customized=true）。对内置资产的修改一律落盘至数据根 user-assets/overrides/ "
        "或 wb_settings，绝不修改 engine-assets/ 源码，同时即时同步技能链接农场、角色工作区镜像与规则派生 patch 缓存。"
        "字段不合法或触发保留保护时返回 WORKSHOP_FIELD_INVALID / WORKSHOP_RESERVED_ASSET。"
    ),
    "reset_asset_override": (
        "返回 data：删除指定内置资产的本地覆写并还原为随版内置默认内容后的完整详情（customized=false），"
        "同步恢复技能链接农场、工作区镜像与规则 patch 缓存。非内置或不存在项分别返回 WORKSHOP_FIELD_INVALID / WORKSHOP_ASSET_NOT_FOUND。"
    ),
    "submit_plugin": (
        "将选定的本地自建资产在临时目录组装为合规插件包、完成本地合规审计后，调用商店服务提交到云商店审核（支持新插件首次提交"
        "与同 id 自动追加版本）。成功返回云端受理结果（含 plugin/version/status 等审核字段）与本次生成的 manifest。"
        "未登录球小策账号返回 STORE_LOGIN_REQUIRED（401），云端自动审核驳回或冲突分别返回 STORE_SUBMIT_REJECTED（422）"
        "与 STORE_SUBMIT_CONFLICT（409），云服务不可达返回 UPSTREAM_UNAVAILABLE（502）。"
        "本地测试可先调 pack-plugin 验证清单与合规自检，确认无误再调本接口提交审核。"
    ),
}
