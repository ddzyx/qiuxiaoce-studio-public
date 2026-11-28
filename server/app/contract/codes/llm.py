"""直连模型（OpenAI 兼容网关）相关错误码。

覆盖 `server/app/engine/direct_llm.py` 把用户配置的模型网关调用失败转成的稳定错误码：
网关鉴权被拒、模型名/路径不存在、其它网关错误（含 5xx 与限流/额度）、以及
「连续一段时间没有任何增量输出」的卡死判定。引擎侧（dsh）的失败仍由 sessions 模块的
SESSION_RUN_FAILED 承担，两者不要混用。

文案纪律：错误原文（多为英文）只截断进 error.context.detail，msg/ai_note/fix 一律中文，
并按「网关地址 / 密钥 / 模型名 / 额度」四类可执行动作写清处置。
"""
from ..spec import e

CODES = {
    "LLM_GATEWAY_AUTH": e(
        502, "模型网关拒绝了访问密钥（HTTP {status}）",
        "直连模型请求被网关拒绝鉴权：网关地址能连通，但当前密钥无效、已过期，或这把密钥没有该网关"
        "（{base_url}）的调用权限。直连报告与意图识别都走这条通路，所以此时任何分析都无法生成。",
        "到「系统设置 → 模型网关」重新填写有效密钥并保存（保存即生效，无需重启），再用 "
        "POST /api/settings/llm/test 复查连通性；不要用同一把失效密钥反复重试。"),
    "LLM_GATEWAY_MODEL_MISSING": e(
        502, "模型网关找不到这个模型或路径（HTTP 404）",
        "请求 {base_url}/chat/completions 返回 404：要么模型名「{model}」在该网关上不存在，"
        "要么网关地址少了或多写了路径（例如漏掉 /v1）。",
        "先用 POST /api/settings/llm/test 取网关返回的模型清单，把「默认模型」改成清单里的名字；"
        "再确认网关地址形如 https://网关域名/v1（不要带 /chat/completions）。"),
    "LLM_GATEWAY_ERROR": e(
        502, "模型网关调用失败（HTTP {status}）",
        "直连模型请求在网关侧失败：常见原因是额度用尽（402/429）、网关内部错误（5xx）或请求体被网关拒绝。"
        "本次请求没有拿到任何可用输出。",
        "按 error.context.detail 里的网关原文判断：额度问题去网关控制台充值或换密钥；"
        "网关 5xx 稍后重试一次即止；反复失败请检查「附加参数」（extra_body）是否与该网关注入参数格式匹配。",
        True),
    "LLM_NO_OUTPUT_TIMEOUT": e(
        504, "模型长时间没有任何输出（超过 {seconds} 秒）",
        "流式请求已经建立，但连续 {seconds} 秒没有收到任何增量（正文或思考）。这不是「模型想得慢」的正常情况，"
        "通常是网关把连接挂住、上游排队，或该模型不支持流式而一直憋到最后才返回。",
        "先停止本轮（POST /api/sessions/{session_id}/stop）再重发；反复出现就把网关换成支持流式的模型，"
        "或调大 QXC_DIRECT_IDLE_TIMEOUT_SECONDS（无输出超时秒数）。"),
}
