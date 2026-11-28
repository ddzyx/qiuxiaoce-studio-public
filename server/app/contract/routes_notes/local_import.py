"""local_import 路由模块各端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "summary": (
        "data.tables 是七张标准表各自的行数，data.total_rows 为总行数，data.last_import / data.last_batch 是最近一次导入摘要，"
        "data.custom_field_count 为已登记扩展字段数，data.recipe_count 为已保存清洗配方数，data.entity_prefix 固定为 local。"
        "行数为 0 表示尚未导入对应数据，此时本地数据源查询返回 coverage=empty 属正常空态。"
        "导入前先调 GET /api/local-import/templates 下载干净单表头模板或 3 页参考工作簿。"
    ),
    "list_templates": (
        "data 包含 tables（七张标准表字段清单与 CSV 模板下载地址）、single_header_note（单表头说明）、"
        "wide_reference（3 页参考工作簿下载信息）与 extension_guide（custom_fields 扩展规范与 key 正则）。"
        "七张标准表结构固定不会为空；其中 CSV 模板已取消旧版第 2 行中文说明。"
        "按 data.tables[].download 或 wide_reference.download 下载模板填数后再调 POST /api/local-import/batches 上传。"
    ),
    "template_wide_reference": (
        "返回二进制 XLSX 文件本体（不套统一外壳），含「说明与字段字典」「赛事与扩展宽表」「虚构示例数据」三个工作表。"
        "仅当服务端缺少 openpyxl 依赖时才会返回 400 LOCAL_IMPORT_FORMAT_UNSUPPORTED。"
        "参考第 1 页字段口径、在第 2 页填写赛事与自定义扩展列后直接上传到 POST /api/local-import/batches。"
    ),
    "template_csv": (
        "返回干净单表头 CSV 文件本体（不套统一外壳）：第 1 行为机器可读字段名，传 ?sample=1 时附带 2 行纯虚构示范数据。"
        "当 table 不在七张标准表范围内时返回 400 LOCAL_IMPORT_TABLE_UNKNOWN。"
        "填写数据后无需删行即可直接上传；若需同时导入技术统计与自定义字段，改下 wide_reference.xlsx。"
    ),
    "upload_batch": (
        "data 为上传嗅探与第 0 层探测结果：batch_id、filename、format、encoding、delimiter、sheets、active_sheet、"
        "headers、sample_rows（前 15 行）、matched_recipe（命中的历史配方或 null）、recipe、inference_mode、preview 与 preview_pairs。"
        "文件为空或无数据行返回 400，超 50MB 返回 413；多 Sheet 工作簿可传 ?sheet=表名 指定工作表。"
        "如需进一步按业务意图调整清洗规则，调 POST .../infer-recipe 或 POST .../apply-recipe 后再提交。"
    ),
    "list_batches": (
        "data 是批次报告列表（最新在前）：batch_id / filename / format / table_type / status（draft|committed|reverted）/"
        "inserted / skipped / created_at。空数组表示还没有上传或导入过任何文件。"
        "status=committed 的批次可调 POST .../revert 整批撤销；draft 批次可继续调整配方或直接丢弃。"
    ),
    "get_batch": (
        "data 是批次完整视图（结构同上传返回）：表类型、当前 CleaningRecipe、前 50 行对比预览、隔离坏行数与校验明细。"
        "batch_id 不存在或已过期时返回 404 LOCAL_IMPORT_BATCH_NOT_FOUND。"
        "核对 preview_pairs 与 quarantine_count 无误后调 POST .../commit 写入本地库。"
    ),
    "infer_batch_recipe": (
        "data 返回 {batch_id, recipe, inference_mode('llm'|'heuristic'), preview}；仅向模型发送表头与前 15 行样本。"
        "当未配置模型网关密钥、网络不可达或模型输出不合法时，会自动降级为高覆盖启发式规则（inference_mode=heuristic）而非报错阻塞。"
        "调用方可基于返回的 recipe 微调算子后提交 POST .../apply-recipe 试算，或直接 POST .../commit。"
    ),
    "apply_batch_recipe": (
        "data 返回纯 Python 确定性执行后的对比预览：{recipe, preview_pairs, valid_count, quarantine_count, "
        "quarantine_preview, quarantine_download_url, detected_custom_fields}。"
        "若提交了白名单之外的 op 或非法 custom_field key，返回 400 LOCAL_IMPORT_RECIPE_INVALID / LOCAL_IMPORT_CUSTOM_FIELD_INVALID。"
        "valid_count>0 时可调用 POST .../commit 入库；存在坏行时可先下载 quarantine.csv 核对中文错因。"
    ),
    "download_quarantine_csv": (
        "返回本批次未通过校验的隔离坏行 UTF-8 CSV 文件（不套统一外壳），首两列为 row_no 与中文错因 error_reason。"
        "当本批次全部行都通过校验时返回仅含表头的空 CSV；batch_id 不存在返回 404 LOCAL_IMPORT_BATCH_NOT_FOUND。"
        "用户修正隔离 CSV 中的脏数据后，可将其另存为新文件重新走一次导入流程。"
    ),
    "update_mapping": (
        "data 是传统单表模式改完字段映射后的最新批次视图（含新的 preview、validation 与 quarantine_preview）。"
        "table 传空表示沿用当前表类型；mapping 的目标字段不在该表列清单内时返回 400 LOCAL_IMPORT_MAPPING_INVALID。"
        "必填字段缺映射时 validation.issues 会出现 MAPPING_MISSING，补齐后再调 POST .../commit。"
    ),
    "commit_batch": (
        "data 返回全量导入报告：inserted、updated、skipped、skipped_detail、invalid_rows、quarantine_count、"
        "quarantine_download_url、saved_recipe_id；宽表模式自动拆写 leagues/teams/fixtures/fixture_stats 与 custom_fields。"
        "无有效行返回 400 LOCAL_IMPORT_VALIDATION_FAILED，重复提交返回 409 LOCAL_IMPORT_BATCH_COMMITTED。"
        "导入后即可通过数据源前缀 local: 查询比赛与扩展字段；可选传 save_recipe_name 沉淀配方供下次 0 Token 复用。"
    ),
    "revert_batch": (
        "data 返回撤销结果：{batch_id, table, removed, status='reverted'}，仅删除该批次写入的各表行，不触及其他批次数据。"
        "批次不是 committed 状态返回 409 LOCAL_IMPORT_BATCH_NOT_COMMITTED；batch_id 不存在返回 404。"
        "撤销后数据源查询立即不再返回该批导入记录；如需重新导入请重新上传文件。"
    ),
    "list_recipes": (
        "data 是 wb_import_recipes 中已保存的历史清洗配方数组，每项含 id / name / header_sig / target_mode / recipe。"
        "空数组表示尚未保存过任何清洗配方（不影响自动启发式清洗）。"
        "上传同表头新文件时系统会自动按 header_sig 匹配并复用列表中的最新配方。"
    ),
    "create_recipe": (
        "data 返回新保存的清洗配方记录（含生成的 id、header_sig 与校验后的 recipe JSON）。"
        "配方名称为空、算子不在白名单内或 custom_fields 键名非法时返回 400 LOCAL_IMPORT_RECIPE_INVALID。"
        "保存后同表头结构的文件再次上传将 0 Token 自动套用本配方；无须时可用 DELETE /recipes/{recipe_id} 删除。"
    ),
    "delete_recipe": (
        "data 返回 {id, deleted: true}，从 wb_import_recipes 删除指定清洗配方。"
        "recipe_id 不存在时返回 404 LOCAL_IMPORT_RECIPE_NOT_FOUND。"
        "删除后不影响已经导入本地库的业务数据，仅后续同表头上传不再自动复用该配方。"
    ),
    "list_custom_fields": (
        "data 是 custom_field_defs 中全部已登记自定义字段数组，每项含 key / target_table / label / field_type / unit / ai_note。"
        "空数组表示当前尚未导入或注册任何扩展字段。"
        "可通过 PUT /custom-fields/{key} 补充口径说明 ai_note，推理时会自动注入给模型参考。"
    ),
    "upsert_custom_field": (
        "data 返回更新后的自定义字段元数据（key / target_table / label / field_type / unit / ai_note / updated_at）。"
        "key 不符合 ^[a-z][a-z0-9_]{1,47}$ 或 field_type 不在 number|percent|tag|text 内返回 400 LOCAL_IMPORT_CUSTOM_FIELD_INVALID。"
        "保存后 MCP get_match_pack 的 pack_meta.custom_field_defs 会立即读取最新中文标签与口径说明。"
    ),
    "delete_custom_field": (
        "data 返回 {key, deleted: true}，从 custom_field_defs 移除该字段元数据定义。"
        "key 不存在时返回 404 LOCAL_IMPORT_CUSTOM_FIELD_NOT_FOUND。"
        "删除元数据定义不会清空历史比赛行 JSON 中已写入的键值，仅不再作为已知字典字段在界面与 pack_meta 中声明。"
    ),
}
