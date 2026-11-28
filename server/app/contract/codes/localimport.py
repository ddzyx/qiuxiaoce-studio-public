"""localimport 模块错误码（本地数据导入与智能清洗：CSV / XLSX / JSON / SQLite）。

登记规则见 contract/errors.py 文件头。错误码覆盖「文件本身不可用」「批次状态不对」
「映射/校验/清洗配方不合法」「自定义字段不合法」四类——处置各不相同，不能混成一个 500。
"""
from ..spec import e

CODES = {
    "LOCAL_IMPORT_FILE_TOO_LARGE": e(
        413, "文件超过 50MB 上限",
        "本地导入单文件上限 50MB（防止一次导入把内存与磁盘打满）：{detail}。",
        "按表类型拆成多个文件分批导入，或用 SQLite 形式导入；拆分后每个文件单独走一次导入流程。"),
    "LOCAL_IMPORT_FORMAT_UNSUPPORTED": e(
        400, "文件格式不支持或内容不可解析",
        "本地导入只接受 CSV / XLSX / JSON / SQLite；带宏的工作簿（.xlsm 等）与含 VBA 的 xlsx 出于安全拒绝。"
        "解析失败的原文原因：{detail}",
        "另存为 .xlsx 或导出 CSV（UTF-8）后重试；先下载模板再按模板表头填数据，成功率最高。"),
    "LOCAL_IMPORT_TABLE_UNKNOWN": e(
        400, "未知的标准表类型",
        "标准表只有 leagues / teams / fixtures / fixture_stats / injuries / squads / odds：{table}。",
        "从 GET /api/local-import/templates 的 data.tables[].table 里选一个表类型后重新提交。"),
    "LOCAL_IMPORT_MAPPING_INVALID": e(
        400, "字段映射不合法",
        "字段映射必须是 {目标字段: 源列名}，且目标字段必须在该表的列清单里：{detail}。",
        "对照 GET /api/local-import/templates 里该表的 columns 修正映射；缺列的字段可以留空，"
        "但表里标记为必填的字段必须有对应列。"),
    "LOCAL_IMPORT_VALIDATION_FAILED": e(
        400, "没有任何一行通过校验",
        "本次文件的所有数据行都没通过校验（必填缺失、日期格式、数字格式或主键重复）：{detail}。",
        "下载 GET /api/local-import/batches/{batch_id}/quarantine.csv 查看逐行中文错因，"
        "或在清洗向导调整 CleaningRecipe 后重新应用，确认有可导入行后再提交。"),
    "LOCAL_IMPORT_BATCH_NOT_FOUND": e(
        404, "导入批次不存在",
        "按 batch_id 找不到这次导入（{batch_id}）：可能已被清理，或服务重启前上传的文件已过期。",
        "重新上传文件走一遍清洗与导入流程；已导入成功的数据在 GET /api/local-import/batches 里查。"),
    "LOCAL_IMPORT_BATCH_COMMITTED": e(
        409, "该批次已导入或已撤销",
        "一个批次只能导入一次（{detail}），避免重复写入造成数据翻倍。",
        "要改数据就重新上传一份并导入；要撤销已导入的数据用 POST "
        "/api/local-import/batches/{batch_id}/revert。"),
    "LOCAL_IMPORT_BATCH_NOT_COMMITTED": e(
        409, "该批次还没有导入，无法撤销",
        "撤销只对「已导入」的批次有效（当前状态：{detail}）。",
        "先确认批次在 GET /api/local-import/batches 里的 status 是 committed；草稿批次直接丢弃即可。"),
    "LOCAL_IMPORT_RECIPE_INVALID": e(
        400, "清洗配方不合法或包含未授权算子",
        "CleaningRecipe 只允许使用白名单算子（map_alias / split_matchup / split_score / "
        "normalize_datetime / parse_float / parse_percent / normalize_enum / declare_custom_field），"
        "严禁执行动态代码：{detail}。",
        "对照白名单算子修正 recipe.actions，或调用 POST /api/local-import/batches/{batch_id}/infer-recipe 重新推断配方。"),
    "LOCAL_IMPORT_RECIPE_NOT_FOUND": e(
        404, "清洗配方不存在",
        "按 recipe_id 找不到对应的历史清洗配方（{recipe_id}），可能已被删除。",
        "调用 GET /api/local-import/recipes 查询现有配方 ID 后再操作。"),
    "LOCAL_IMPORT_CUSTOM_FIELD_INVALID": e(
        400, "自定义字段定义不合法",
        "自定义字段键名须匹配 ^[a-z][a-z0-9_]{{1,47}}$，类型仅支持 number / percent / tag / text：{detail}。",
        "按规范修正自定义字段 key、field_type 与 target_table 后重新保存。"),
    "LOCAL_IMPORT_CUSTOM_FIELD_NOT_FOUND": e(
        404, "自定义字段不存在",
        "本地导入库 custom_field_defs 里没有键名为 {key} 的自定义字段定义。",
        "调用 GET /api/local-import/custom-fields 确认已登记的字段 key，或用 PUT 创建该字段。"),
}
