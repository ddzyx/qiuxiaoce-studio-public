"""本地数据导入 API：3 层智能清洗 → 预览与坏行隔离 → 宽表拆写与自定义字段 → 配方与撤销。

所属：server/app/routers（Studio 内置后端；数据落的库由官方数据源插件
`official-local-import` 以只读方式提供查询）。

契约：所有 JSON 端点由 QxcRoute 套统一外壳；文件下载（模板 CSV / 参考 XLSX / 坏行隔离 CSV）
返回 Response 子类，按契约不套外壳。失败一律 raise QxcError（错误码见 contract/codes/localimport.py）。
"""
from __future__ import annotations

import urllib.parse

from fastapi import APIRouter, Body, File, Query, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel

from ..contract import QxcError, QxcRoute, ok
from ..services import data_cleaner_service as cleaner
from ..services import local_import_service as svc

router = APIRouter(prefix="/api/local-import", tags=["local_import"], route_class=QxcRoute)


class MappingBody(BaseModel):
    """改表类型或字段映射（传统单表模式）。"""

    table: str | None = None
    mapping: dict | None = None


class InferRecipeBody(BaseModel):
    """请求推断 CleaningRecipe（仅向模型发送表头与前 15 行）。"""

    hint: str = ""
    prefer_llm: bool = True


class ApplyRecipeBody(BaseModel):
    """提交并执行白名单 CleaningRecipe。"""

    recipe: dict


class CommitBody(BaseModel):
    """确认提交导入（可选保存本次配方到 wb_import_recipes）。"""

    save_recipe_name: str | None = None


class RecipeCreateBody(BaseModel):
    """保存一条清洗配方。"""

    name: str
    header_sig: str | None = None
    recipe: dict


class CustomFieldBody(BaseModel):
    """创建或更新自定义字段定义（custom_field_defs）。"""

    label: str
    field_type: str = "text"
    unit: str = ""
    ai_note: str = ""
    target_table: str = "fixtures"


@router.get("/summary")
def summary():
    """本地导入数据概览：每张标准表行数、总数、自定义字段数与已保存配方数。"""
    return svc.summary()


@router.get("/templates")
def list_templates():
    """标准模板描述清单：干净单表头说明、3 页宽表参考工作簿与扩展字段指南。"""
    return svc.templates()


@router.get("/templates/wide_reference.xlsx")
def template_wide_reference():
    """下载 3-Sheet 宽表参考工作簿（说明与字段字典 / 赛事与扩展宽表 / 虚构示例数据；不套外壳）。"""
    filename, content = svc.template_wide_reference_xlsx()
    quoted = urllib.parse.quote(filename)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.get("/templates/{table}.csv")
def template_csv(table: str, sample: bool = Query(False, description="是否附加 2 行纯虚构示范数据")):
    """下载标准表的干净单表头 CSV 模板（仅第 1 行为机器可读字段名；不套统一外壳）。"""
    filename, content = svc.template_csv(table, sample=sample)
    quoted = urllib.parse.quote(filename)
    return PlainTextResponse(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.post("/batches", status_code=201)
def upload_batch(
    file: UploadFile = File(..., description="CSV / XLSX / JSON / SQLite，≤50MB"),
    sheet: str | None = Query(None, description="XLSX 指定工作表名（省略则自动探测）"),
):
    """上传文件并 0 Token 探测编码/分隔符/Sheet 与匹配历史配方，返回预览与清洗配方。"""
    content = file.file.read(svc.MAX_FILE_BYTES + 1)
    if len(content) > svc.MAX_FILE_BYTES:
        raise QxcError(
            "LOCAL_IMPORT_FILE_TOO_LARGE",
            detail=f"读取到 {len(content) // 1024 // 1024}MB，超过 50MB 上限",
        )
    return ok(
        svc.upload(file.filename or "upload.csv", content, sheet=sheet),
        msg="文件已解析并完成第 0 层嗅探，请核对清洗配方与预览后确认导入",
    )


@router.get("/batches")
def list_batches(limit: int = Query(50, ge=1, le=200)):
    """批次报告列表（最新在前）：状态、成功数、跳过数。"""
    return svc.list_batches(limit)


@router.get("/batches/{batch_id}")
def get_batch(batch_id: str):
    """批次视图：表类型、清洗配方、前 50 行对比预览与校验隔离结果。"""
    return svc.batch_view(batch_id)


@router.post("/batches/{batch_id}/infer-recipe")
async def infer_batch_recipe(
    batch_id: str,
    body: InferRecipeBody | None = Body(default=None),
):
    """第 1 层配方推断：仅看表头与前 15 行（无模型密钥时优雅降级启发式规则）。"""
    req = body or InferRecipeBody()
    result = await svc.infer_batch_recipe(batch_id, hint=req.hint, prefer_llm=req.prefer_llm)
    return ok(result, msg=f"已按 {result['inference_mode']} 模式推断清洗配方并生成预览")


@router.post("/batches/{batch_id}/apply-recipe")
def apply_batch_recipe(batch_id: str, body: ApplyRecipeBody):
    """第 2 层试算：纯 Python 确定性执行白名单 CleaningRecipe，返回对比预览与坏行隔离数。"""
    result = svc.apply_batch_recipe(batch_id, body.recipe)
    return ok(
        result,
        msg=f"配方试算完成：可导入 {result['valid_count']} 行，隔离 {result['quarantine_count']} 行",
    )


@router.get("/batches/{batch_id}/quarantine.csv")
def download_quarantine_csv(batch_id: str):
    """下载本批次未通过校验的隔离坏行 CSV（含 row_no 与中文 error_reason；不套外壳）。"""
    filename, content = svc.quarantine_csv(batch_id)
    quoted = urllib.parse.quote(filename)
    return PlainTextResponse(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.put("/batches/{batch_id}/mapping")
def update_mapping(batch_id: str, body: MappingBody):
    """手改标准表类型或字段映射，并立即重新校验（传统单表兼容入口）。"""
    return ok(svc.set_mapping(batch_id, body.table, body.mapping), msg="映射已更新并重新校验")


@router.post("/batches/{batch_id}/commit")
def commit_batch(batch_id: str, body: CommitBody | None = Body(default=None)):
    """确认全量导入（宽表自动拆写 4 表 + custom_fields，坏行隔离不入主库，可选保存配方）。"""
    save_name = body.save_recipe_name if body else None
    result = svc.commit(batch_id, save_recipe_name=save_name)
    return ok(
        result,
        msg=f"已导入 {result['inserted']} 行，跳过/隔离 {result['skipped']} 行",
    )


@router.post("/batches/{batch_id}/revert")
def revert_batch(batch_id: str):
    """整批撤销：删除该批次写入的全部表记录（不影响其他批次）。"""
    result = svc.revert(batch_id)
    return ok(result, msg=f"已撤销批次 {batch_id}，删除 {result['removed']} 行")


@router.get("/recipes")
def list_recipes():
    """列出已保存的清洗配方（wb_import_recipes，按更新时间倒序）。"""
    return cleaner.list_recipes()


@router.post("/recipes", status_code=201)
def create_recipe(body: RecipeCreateBody):
    """校验并保存一条清洗配方到 wb_import_recipes，供同表头后续导入 0 Token 复用。"""
    created = cleaner.save_recipe(
        body.name,
        body.recipe,
        header_sig=body.header_sig or "",
    )
    return ok(created, msg=f"已保存清洗配方「{created['name']}」")


@router.delete("/recipes/{recipe_id}")
def delete_recipe(recipe_id: int):
    """删除指定 ID 的清洗配方。"""
    return cleaner.delete_recipe(recipe_id)


@router.get("/custom-fields")
def list_custom_fields():
    """列出本地导入库中全部已登记的自定义字段定义（custom_field_defs）。"""
    return svc.list_custom_fields()


@router.put("/custom-fields/{key}")
def upsert_custom_field(key: str, body: CustomFieldBody):
    """创建或更新指定 key 的自定义字段元数据（label / field_type / unit / ai_note）。"""
    updated = svc.upsert_custom_field(
        key,
        label=body.label,
        field_type=body.field_type,
        unit=body.unit,
        ai_note=body.ai_note,
        target_table=body.target_table,
    )
    return ok(updated, msg=f"自定义字段 {key} 已保存")


@router.delete("/custom-fields/{key}")
def delete_custom_field(key: str):
    """删除指定 key 的自定义字段定义。"""
    return svc.delete_custom_field(key)
