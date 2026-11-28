"""材料情报库 API：上传/粘贴/预览/确认/列表/删除。

所属：球小策 Studio 后端（app/routers）。
职责：把 material_service 的材料生命周期操作暴露为统一外壳接口；超限、类型、
编码、状态冲突等失败按原因映射成契约错误码，不统一压成 400。
"""
import re
from pathlib import Path

from fastapi import APIRouter, UploadFile
from pydantic import BaseModel, Field

from ..contract import QxcError, QxcRoute, ok
from ..services.material_service import (
    ALLOWED_EXTS,
    MAX_SIZE,
    MaterialError,
    confirm_material,
    delete_material,
    get_material,
    list_materials,
    preview_material_async,
    save_material,
    verify_material_entities,
)

router = APIRouter(prefix="/api/materials", tags=["materials"], route_class=QxcRoute)

MAX_MB = MAX_SIZE // 1024 // 1024


def _clip(text: object, limit: int = 200) -> str:
    """把服务层原始错误压成一行并截断。"""
    return " ".join(str(text).split())[:limit]


def _allowed_text() -> str:
    """允许的扩展名可读文案（如 .csv/.json/.md/.txt）。"""
    return "/".join(sorted(ALLOWED_EXTS))


def _not_found() -> QxcError:
    """材料不存在的统一错误（服务层用布尔/异常两种方式表达同一种情况）。"""
    return QxcError(
        "NOT_FOUND", resource="材料",
        ai_note="该 ID 的材料不存在（可能已被删除）。材料 ID 由上传/粘贴接口返回，不能凭记忆构造。",
        fix="先调用 GET /api/materials 取 data[].id（可用 status=draft|confirmed 过滤），用列表里的 ID 重试。")


def _material_error(e: MaterialError) -> QxcError:
    """把材料域 MaterialError 映射到具体错误码（按服务层中文说明判别原因）。"""
    text = str(e)
    if "不存在" in text:
        return _not_found()
    if "用途说明不能为空" in text:
        return QxcError("MATERIALS_PURPOSE_EMPTY")
    if "已确认" in text:
        return QxcError("MATERIALS_ALREADY_CONFIRMED")
    if "超过大小限制" in text:
        size = re.search(r"(\d+(?:\.\d+)?)\s*MB", text)
        return QxcError("MATERIALS_TOO_LARGE", size_mb=size.group(1) if size else "超限", max_mb=MAX_MB)
    if "不支持的文件类型" in text:
        return QxcError("MATERIALS_TYPE_UNSUPPORTED",
                        ext=_clip(text.split("不支持的文件类型", 1)[-1].strip(" ：:").split("，")[0]),
                        allowed=_allowed_text())
    return QxcError("BAD_REQUEST", detail=_clip(text))


def _check_upload(name: str, content: bytes) -> str:
    """上传前校验扩展名/大小/编码，返回小写扩展名。

    与 material_service 用同一份常量（ALLOWED_EXTS / MAX_SIZE），只是把原因分细：
    超大小、类型不支持、非 UTF-8 文本各有独立错误码与处置；服务层自身的校验保留作最后一道。
    非 UTF-8 文本必须提前拒收——服务层按 errors="replace" 解码，GBK 材料会被读成乱码
    再原样喂给引擎，用户看到的却是「材料已上传」。
    """
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise QxcError("MATERIALS_TYPE_UNSUPPORTED", ext=ext or "(无扩展名)", allowed=_allowed_text())
    if len(content) > MAX_SIZE:
        raise QxcError("MATERIALS_TOO_LARGE", size_mb=round(len(content) / 1024 / 1024, 2), max_mb=MAX_MB)
    try:
        content.decode("utf-8")
    except UnicodeDecodeError as e:
        raise QxcError("MATERIALS_ENCODING_INVALID", detail=f"第 {e.start} 字节起无法按 UTF-8 解码") from e
    return ext


class PasteBody(BaseModel):
    """粘贴文本请求。"""

    name: str = Field(..., min_length=1, max_length=120)
    text: str = Field(..., min_length=1)


class ConfirmBody(BaseModel):
    """确认用途请求（实体由用户确认，服务端不自动关联）。"""

    purpose: str = Field(..., min_length=1, max_length=500)
    entities: list[dict] = []


@router.get("")
def api_list(status: str | None = None):
    """材料列表（最新在前；status 可筛 draft/confirmed）。"""
    return list_materials(status)


@router.post("/upload", status_code=201)
async def api_upload(file: UploadFile):
    """上传文件材料（TXT/CSV/JSON/MD，UTF-8，≤10MB）。"""
    name = file.filename or "未命名"
    content = await file.read()
    ext = _check_upload(name, content)
    try:
        return save_material(name, content, "file", file.content_type or "application/octet-stream")
    except MaterialError as e:
        raise _material_error(e) from e


@router.post("/paste", status_code=201)
def api_paste(body: PasteBody):
    """粘贴文本材料（正文已是 Unicode，不需要编码校验）。"""
    try:
        return save_material(body.name, body.text.encode("utf-8"), "paste")
    except MaterialError as e:
        raise _material_error(e) from e


@router.get("/{mid}")
def api_get(mid: int):
    """单个材料详情。"""
    material = get_material(mid)
    if not material:
        raise _not_found()
    return material


@router.get("/{mid}/preview")
async def api_preview(mid: int):
    """解析预览（行数/CSV 列头/JSON 结构/本地提取的实体候选，不发起外部查询）。"""
    try:
        return await preview_material_async(mid)
    except MaterialError as e:
        raise _material_error(e) from e


@router.post("/{mid}/verify-entities")
async def api_verify_entities(mid: int):
    """显式验证实体候选（经球队库核实；云端源下为计费请求，由用户点击触发）。"""
    try:
        return await verify_material_entities(mid)
    except MaterialError as e:
        raise _material_error(e) from e


@router.post("/{mid}/confirm")
def api_confirm(mid: int, body: ConfirmBody):
    """确认用途+实体口径：转 confirmed 并注入 dsh 工作区。"""
    try:
        return confirm_material(mid, body.purpose, body.entities)
    except MaterialError as e:
        raise _material_error(e) from e


@router.delete("/{mid}")
def api_delete(mid: int):
    """删除材料（含落盘文件与工作区副本，并重建材料索引）。"""
    if not delete_material(mid):
        raise _not_found()
    return ok({"id": mid, "deleted": True}, msg=f"材料 {mid} 已删除（含工作区副本）")
