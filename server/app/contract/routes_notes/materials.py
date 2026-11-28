"""materials 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "api_list": (
        "data 是材料列表（最新在前），每项含 id、name、kind（file/paste）、mime、size、path、status"
        "（draft/confirmed）、purpose、entities、workspace_path、created_at 与 updated_at。"
        "status 参数可按 draft 或 confirmed 过滤；传了不存在的状态值会返回空列表而不是报错。"
        "status=draft 表示已上传未确认（引擎读不到），confirmed 才有工作区副本与材料说明。"
    ),
    "api_upload": (
        "data 是新材料的完整记录（结构同列表项），status 为 draft，msg 与 HTTP 201 表示已创建。"
        "只接受 txt/csv/json/md、UTF-8 编码、≤10MB：超大小返回 MATERIALS_TOO_LARGE(413)、"
        "类型不支持返回 MATERIALS_TYPE_UNSUPPORTED(415)、非 UTF-8 返回 MATERIALS_ENCODING_INVALID(415)。"
        "上传成功只是草稿，要让引擎可读必须再调用 POST /api/materials/{id}/confirm 确认用途。"
    ),
    "api_paste": (
        "data 是新材料的完整记录（status=draft，未给扩展名时按 .txt 落盘），HTTP 201 表示已创建。"
        "粘贴正文按 UTF-8 编码保存，不受上传的类型/编码限制，但仍受 10MB 大小限制。"
        "正文只是草稿：要进引擎工作区仍需 POST /api/materials/{id}/confirm 确认用途与实体口径。"
    ),
    "api_get": (
        "data 是单个材料详情：id、name、kind、mime、size、status、purpose、entities、"
        "path、workspace_path、created_at、updated_at。entities 是用户确认过的实体映射（可能为空数组），"
        "未确认关联的实体不会被服务端自动补上。ID 不存在返回 NOT_FOUND，"
        "请用 GET /api/materials 拿到的 id，不要自己拼。"
    ),
    "api_preview": (
        "data 是纯本地解析结果：line_count、preview_lines（前 30 行）、truncated，"
        "csv 材料附 columns/sample_rows/row_count，json 材料附 type/keys/item_count。"
        "entity_candidates 只是本地正则提取的候选（entities_verified=false），未经验证，"
        "不能当已确认实体使用；JSON 解析失败时 data.json.error 给出原因。"
        "需要经球队库核实请显式调用 POST /api/materials/{id}/verify-entities。"
    ),
    "api_verify_entities": (
        "data 含 id、entity_candidates（每个命中项带 query 与 suggestion=建议球队）、entities_verified=true。"
        "候选为空有两种可能：材料里确实没有可匹配的球队名，或数据服务（8601）不可达——"
        "后者可用 GET /api/system/checks?depth=deep 核实 mcp 项。"
        "云端数据源下这是计费请求，只应由用户点击触发，不要批量反复调用；"
        "验证结果仅作建议，最终仍由用户确认后经 confirm 提交。"
    ),
    "api_confirm": (
        "data 是确认后的材料记录（status=confirmed，含 purpose、entities 与 workspace_path）。"
        "确认会把正文副本与「材料说明」写入引擎工作区并重建材料索引，之后引擎才读得到这份材料。"
        "用途为空返回 MATERIALS_PURPOSE_EMPTY，已确认过的材料返回 MATERIALS_ALREADY_CONFIRMED(409)。"
        "实体一律按 ID 关联，名称只用于展示；未关联的实体按纯文本处理。"
    ),
    "api_delete": (
        "data 为 {id, deleted:true}，表示材料及其落盘文件、工作区副本、材料说明都已删除并重建索引。"
        "ID 不存在返回 NOT_FOUND（不会当成「已删除」放过）。删除不可恢复，"
        "删除后引擎索引里不再出现这份材料，需重新上传并确认。"
    ),
}
