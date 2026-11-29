"""sessions 模块错误码（登记规则见 contract/errors.py 文件头）。

覆盖会话运行相关的确定性失败：同会话重复发送（409）、重连时无进行中运行（409）、
会话落库不完整导致引擎无法续跑（500）、流式运行中途异常（502）。
"""
from ..spec import e

CODES = {
    "SESSION_RUNNING": e(
        409, "该会话正在运行中",
        "同一会话不允许并发两轮运行：会话 {session_id} 已有一轮引擎运行为进行中（会话互斥，"
        "否则两轮结果会互相覆盖消息落库）。",
        "等当前运行结束（SSE 收到 done 事件）或调用 POST /api/sessions/{session_id}/stop 停止后再发；"
        "也可以用 GET /api/sessions/{session_id}/stream?last_seq=0 接回正在进行的流。",
        True),
    "SESSION_NO_ACTIVE_RUN": e(
        409, "会话无进行中运行",
        "重连端点只在进行中运行期间可用：会话 {session_id} 当前没有运行（已结束或从未开始），"
        "事件缓冲随运行结束即时摘除，没有可重放的内容。",
        "改用 GET /api/sessions/{session_id}/messages 取历史消息与事件快照（assistant 正文与工具事件都在快照里）；"
        "要重新提问请 POST /api/sessions/{session_id}/messages。"),
    "SESSION_ENGINE_LINK_MISSING": e(
        500, "会话引擎关联缺失",
        "会话 {session_id} 的库记录存在，但 wb_sessions.dsh_session_id 为空，引擎无法在这条会话上继续运行"
        "（落库不完整，多见于早期版本遗留或写库被中断）。",
        "新建会话重新提问（POST /api/sessions）；旧会话历史仍可用 GET /api/sessions/{session_id}/messages "
        "阅读与检索，不要在原会话上重发。"),
    "SESSION_RUN_FAILED": e(
        502, "引擎运行失败",
        "本轮引擎运行在流式过程中异常结束：{detail}。常见原因是模型网关返回错误、密钥失效、"
        "上下文体量超限或引擎子进程被回收。",
        "按 detail 判断：网关或密钥问题去「系统设置 → 模型网关」重新保存后重发；上下文过长请开新会话；"
        "同一内容连续失败两次不要继续重试，把 request_id 与这段错误交给维护者。",
        True),
    "SESSION_MATERIAL_NOT_FOUND": e(
        404, "待绑定的材料不存在：{material_id}",
        "试图绑定到会话的材料 ID（{material_id}）在 wb_materials 中不存在或已被删除。",
        "先调用 GET /api/materials 取可用的材料 ID 列表，去掉已删除的 ID 后重试。"),
    "SESSION_INJECT_UNSUPPORTED": e(
        409, "当前模式不支持运行中途插话",
        "会话 {session_id} 当前为直接问答（direct）模式，单次模型流式生成期间不支持中途注入新指令；"
        "只有深度推演（agent）模式支持中途插话。",
        "请先把补充内容排入前端待发队列等待本轮结束后自动发送，或先调用 "
        "POST /api/sessions/{session_id}/stop 停止本轮后再发新消息。"),
}
