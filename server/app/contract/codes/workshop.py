"""workshop 模块错误码（登记规则见 contract/errors.py 文件头）。

覆盖工坊四类对象（Skill、Agent 角色、内置规则、个人 Prompt）的失败原因：
名称不合规、内容字段不合规、目标不存在、同名已存在、内置资产只读、保留目录。
msg 一律直接用服务层给出的中文原因（{detail}），该措辞本身已面向用户；
ai_note 讲清「为什么这样限制」，fix 给出可执行的替代路径。
"""
from ..spec import e

CODES = {
    "WORKSHOP_NAME_INVALID": e(
        400, "{detail}",
        "资产名（key）同时是磁盘目录名与引擎侧的 skill 名：dsh 只接受 kebab 命名（小写字母、数字、"
        "单个连字符，1-40 位），且 SKILL.md frontmatter 的 name 必须与目录名完全一致。"
        "不满足的资产会被引擎静默跳过——工作台列表里看得见，引擎里永远不生效。",
        "改成 kebab 名称后重发，例如 my-research、football-h2h-focus；"
        "中文名、空格、大写字母与连续连字符都会被拒绝。给用户看的中文标题写在 name 字段里，不要写在 key 里。"),
    "WORKSHOP_FIELD_INVALID": e(
        400, "{detail}",
        "显示名、触发说明这类字段会写进 SKILL.md 的 frontmatter，必须是单行且非空（含换行会把 frontmatter "
        "结构写坏，导致整个 Skill 加载失败）；正文不能为空——正文才是引擎真正加载的指令内容。"
        "体积上限：Skill 64KB、角色档案 32KB。",
        "按 msg 修掉对应字段后重发；长说明写进正文，不要塞进名称或触发说明。"),
    "WORKSHOP_ASSET_EXISTS": e(
        409, "{detail}",
        "资产名就是目录名，同一个扫描根下不能重名；同名目录已存在时新建被拒绝，避免覆盖已有资产。",
        "改名新建，或改用编辑接口：Skill 用 PUT /api/workshop/skills/{key}、"
        "角色用 PUT /api/workshop/agents/{key}。"),
    "WORKSHOP_ASSET_NOT_FOUND": e(
        404, "{detail}",
        "按 key 或 id 没找到目标。Skill 与角色的 key 就是磁盘上的目录名/角色文件名，个人 Prompt 的 id "
        "是入库自增号；内置资产被改名或删除后不会自动恢复，删除的自建资产也不会从备份还原。",
        "先调 GET /api/workshop/skills、GET /api/workshop/agents 或 GET /api/workshop/prompts 取真实 "
        "key/id 再重试；不要凭记忆构造 key。"),
    "WORKSHOP_BUILTIN_READONLY": e(
        409, "{detail}",
        "内置 Skill、内置角色档案与内置快捷指令随版本发布、运行时只读：目录内没有 .qxc-user 标记即视为内置，"
        "工作台一律拒绝改写与删除。直接改 engine-assets 下的文件会在下次升级时被覆盖，也会让 Git 工作树变脏。",
        "新建一个自定义资产承载改动（POST /api/workshop/skills、POST /api/workshop/agents 或 "
        "POST /api/workshop/prompts）：自建资产落在数据根 data/user-assets/；内置资产只能在「工坊」页面查看。"),
    "WORKSHOP_RESERVED_ASSET": e(
        409, "{detail}",
        "user-agents 是自定义 Agent 角色的宿主 Skill 目录（程序生成在数据根 user-assets/skills/user-agents/）："
        "角色档案由「工坊 · Agent 角色」维护在 user-assets/agents/，宿主 SKILL.md 的角色索引也由后端自动重写。"
        "用 Skill 接口改写或删除它会让索引与角色文件脱节，主 Agent 就找不到自定义角色。",
        "自定义角色的增删改走 POST/PUT/DELETE /api/workshop/agents；不要在 Skill 接口里操作 user-agents。"),
    "WORKSHOP_PACKAGE_REJECTED": e(
        422, "{detail}",
        "本地插件打包前的合规自检未通过：可能命中了站点红线禁用词（盘口/赔率/庄家/稳胆/必中/包赚）或包含了疑似密钥、"
        "本机凭据，亦或插件文件存在安全风险。未通过本地自检的压缩包不会落盘也不会上传商店。",
        "按 msg 提示定位并清理对应资产正文里的敏感凭据或违禁措辞后，重新调用 POST /api/workshop/pack-plugin 或 submit-plugin。"),
}
