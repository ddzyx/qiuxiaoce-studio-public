"""materials 模块错误码（登记规则见 contract/errors.py 文件头）。"""
from ..spec import e

CODES = {
    "MATERIALS_TOO_LARGE": e(
        413, "材料超过大小限制：{size_mb}MB（上限 {max_mb}MB）",
        "材料按原始字节整份落盘并注入引擎工作区，超过上限直接拒绝、不做截断——"
        "截断的材料会让引擎读到半份文档却不知道缺了什么。",
        "压缩或拆分材料到 {max_mb}MB 以内后重新上传；只需片段时可改用 POST /api/materials/paste 粘贴正文。"),
    "MATERIALS_TYPE_UNSUPPORTED": e(
        415, "不支持的材料文件类型：{ext}，仅支持 {allowed}",
        "「数据与情报 → 材料情报库」只解析这四类纯文本格式：txt / csv / json / md；"
        "Excel、PDF、Word 等二进制格式既无法按行解析也无法核对实体，故直接拒绝而不是存进来再报错。",
        "把文件另存为 {allowed} 之一后重新上传，或复制正文用 POST /api/materials/paste 粘贴。"),
    "MATERIALS_ENCODING_INVALID": e(
        415, "材料不是 UTF-8 文本：{detail}",
        "后端与引擎统一按 UTF-8 读取材料；用 GBK/GB18030 等编码保存的中文文本若直接收下，"
        "会被读成乱码再原样喂给引擎，所以这里提前拒收而不是静默替换字符。",
        "用文本编辑器把文件另存为 UTF-8 后重新上传；Excel 导出的 CSV 请选「CSV UTF-8」。"),
    "MATERIALS_PURPOSE_EMPTY": e(
        400, "确认材料时用途说明不能为空",
        "确认动作要把「这份材料用来做什么」写进引擎可读的材料说明文件，用途为空等于让引擎自行猜材料口径。",
        "在请求体 purpose 里写清用途（如「本场两队近期状态分析」）后重新确认。"),
    "MATERIALS_ALREADY_CONFIRMED": e(
        409, "材料已确认过，不能再次确认",
        "材料状态已是 confirmed、正文副本已注入引擎工作区；重复确认会覆盖已确认的用途与实体口径。",
        "需要改用途或实体就先 DELETE /api/materials/{id} 删除，再重新上传并确认。"),
}
