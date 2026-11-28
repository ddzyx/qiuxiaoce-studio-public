"""直连会话编排：一轮「报告直出」的完整流程（意图识别 → 挂包 → 组装提示词 → 流式生成 → 落账）。

所属：球小策 Studio 后端（app/services）。定位：
- `sessions` 路由在会话 mode=direct 时调用本模块，把它产出的事件**原样**交给 run_registry
  广播（与引擎事件同一套 SSE 机制，断线重连与 stop 都复用现有实现）；
- 本模块不碰 HTTP、不碰 registry：只做业务编排，事件形态与 `engine/events.py` 一致
  （{type, data} 字典），另加 pack_loaded / match_candidates / web_search 三个直连专有事件。

一轮的判定顺序（与执行说明第四节一致）：
1. 请求带 `fixture_id` → 先构建并挂载数据包（失败即报 REPORT_PACK_UNAVAILABLE，不编数据）；
2. 请求带 `template`（菜单点击）但会话没有数据包且该模板 needs_pack → REPORT_PACK_REQUIRED
   （前端据此弹「选比赛」）；plain 这类不需要数据包的模板可以直接生成；
3. 自由输入（含已挂包会话的追问）→ 先决定本轮要不要做「新比赛」识别：
   - 会话没挂包：直接做一次直连短调用识别意图；
   - 会话已挂包：先用**本地廉价规则**判断这句追问是否可能在提另一场对阵（消息里出现
     「X 对/vs/和 Y」这类连接两队的片段，且这一对不是已挂包的那一对）。不命中就完全不做
     模型调用——追问占绝大多数轮次，不能每轮多花一次调用；命中才做那一次识别；
   - 识别出的对阵与已挂包比赛是同一对 → 按追问回答，不重复挂包；
   - 唯一命中的新比赛 → **追加挂包**（会话可挂多场，发 `pack_loaded`），本轮提示词带多场数据包；
   - 多候选 → `match_candidates` 事件后结束本轮；未命中 → 普通对话，并在回答开头如实说明；
4. 多场数据包同时进提示词时逐场标注（标题 + fixture_id），超过 3 场只带最近挂的 3 场完整包，
   其余只列摘要，并在 system 里说明（防止上下文被历史包顶爆）。

另有两个只读/派生能力（不改变上面的一轮流程）：
- `extract_judgment_suggestion()`：从会话里的某份报告提取一条「可冻结」的研判建议（一次短调用，不联网、不写库）；
- `freeze_origin()`：冻结判断时派生来源（`method_name=report:<template>` 与数据包摘要快照）。

用量：每次直连调用（含意图识别与建议提取）都写进用量账本，`channel=direct` 与引擎侧区分。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from .. import config as cfg
from ..contract import QxcError
from ..engine import direct_llm
from . import context_assembler, mcp_client, report_prompts_service, session_service

logger = logging.getLogger(__name__)

# 历史消息预算：报告很长，全量塞回会顶爆上下文；保留最近若干条 + 首轮报告
HISTORY_MAX_MESSAGES = 12
HISTORY_MAX_CHARS = 24000
HISTORY_PER_MESSAGE_CHARS = 8000
# 数据包 JSON 进提示词的上限（正常一场 20~40KB；异常大时截断并说明，避免请求体被网关拒）
PACK_JSON_MAX_CHARS = 120000
# 同时携带完整 JSON 的数据包场次上限：超过时只带最近挂的若干场，其余只列摘要
PACK_INLINE_MAX = 3
# 已完赛状态（用于「用户问复盘/结果」时自动切到 postmatch 模板）
FINISHED_STATUSES = {"ft", "aet", "pen", "finished", "match finished", "ended", "完场", "已完赛"}
REVIEW_HINTS = ("复盘", "赛后", "结果", "比分", "回顾", "打得怎么样", "发挥", "表现如何")

# 意图识别的系统指令（只输出 JSON；解析失败一律当 chat，不让识别失败挡住对话）
INTENT_SYSTEM = (
    "你是足球研究工作台的意图识别器。只输出一个 JSON 对象，不要解释、不要 Markdown 代码块、不要多余文字。\n"
    '输出格式：{"intent":"analyze"|"chat","home":"主队名"|null,"away":"客队名"|null,'
    '"date":"YYYY-MM-DD"|null,"template":"prematch"|"intel"|"postmatch"|"plain"|null}\n'
    "判定规则：\n"
    "1. 用户明确要分析、预测、复盘某一场具体比赛（出现两支球队的对阵关系）→ intent=analyze，"
    "home 为主队、away 为客队；原文没写主客时按「前者主队、后者客队」填。\n"
    "2. 只是闲聊、问概念、问软件用法、问某队近况但没有指定具体对阵 → intent=chat，球队字段填 null。\n"
    "3. date 只在用户明确给出比赛日期时填写，否则填 null，禁止猜测。\n"
    "4. template：赛前分析→prematch；伤停/首发/临场情报→intel；赛后复盘→postmatch；"
    "把已有报告改写成通俗解读或口播稿→plain；判断不了填 null。\n"
    "禁止编造球队名与日期。"
)

# 追问/闲聊的系统指令（没有报告模板时的对话口径）
CHAT_SYSTEM = (
    "# 对话模式\n"
    "本会话已挂比赛数据包时，你就是这次研究的助手：回答必须基于上方数据包与会话历史，"
    "引用具体字段与数字；数据包没有的写「暂无」，不要用训练记忆补全比分、伤停或指数。\n"
    "本会话没有数据包时，按普通足球研究对话回答；涉及具体比赛数据而手里没有时，"
    "如实说明「库里没有这场的数据」，并告诉用户可以用输入框旁的菜单选一场比赛出报告。\n"
    "篇幅随问题走：一句话能答完的就一句话，不要强行凑成报告。"
)

# 意图识别命中不了比赛时，回答开头必须带的那句如实说明
NOT_FOUND_NOTE = "本次没能在数据源里检索到这场比赛的记录，下面按常规交流回答（不含该场数据）。"

# 「追问里是否可能在提另一场比赛」的本地廉价规则：只认「X 连接词 Y」这种对阵写法。
# 之所以先做这层字面判断再决定要不要调用模型：追问占绝大多数轮次，每轮多打一次模型
# 既慢又费钱；而真正提到新比赛时几乎都会写成「A 对 B / A vs B / A 和 B」。
# 单侧球队名、纯数据问题（「近 5 场主场怎么样」）不会被这条规则命中。
PAIR_RE = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fa5·．.\-]{2,12}?)\s*(?:vs\.?|v\.s\.?|对阵|迎战|交手|对|和|与|打)\s*"
    r"([A-Za-z0-9\u4e00-\u9fa5·．.\-]{2,12})",
    re.IGNORECASE,
)

# 研判建议提取：报告正文截断上限、单次调用输出上限、依据字数上限（与提示词要求一致）
JUDGMENT_REPORT_MAX_CHARS = 12000
JUDGMENT_MAX_TOKENS = 400
NOTE_MAX_CHARS = 80

# 研判建议提取：只允许这七个方向（与判断库 VALID_DIRECTIONS 一致，去掉需要人工结算的 custom）
JUDGMENT_DIRECTIONS = ("home_win", "draw", "away_win", "home_unbeaten", "away_unbeaten", "over", "under")
# 方向的中文说法（模型可能直接写中文，这里双向归一；也用于给前端的可读标签）
DIRECTION_LABELS = {
    "home_win": "主胜", "draw": "平", "away_win": "客胜",
    "home_unbeaten": "主不败", "away_unbeaten": "客不败",
    "over": "大球", "under": "小球",
}
# 置信度归一（判断库存自由文本，这里统一成「高/中/低」三档，方便前端与统计）
CONFIDENCE_ALIASES = {
    "高": "高", "high": "高", "h": "高", "强": "高",
    "中": "中", "medium": "中", "mid": "中", "m": "中", "中等": "中",
    "低": "低", "low": "低", "l": "低", "弱": "低",
}
# 研判建议的 system 指令（只输出 JSON；不联网、不带会话历史，只看这一份报告）
JUDGMENT_SUGGESTION_SYSTEM = (
    "# 研判建议提取器\n"
    "任务：从已经写好的比赛分析报告里，提取**一条**可以直接冻结成赛前判断的结论。只从报告正文取信息，"
    "不要联网、不要补充报告里没有的数据、不要改写结论方向。\n\n"
    "本会话已挂载的比赛（fixture_id 只能从下表逐字复制）：\n{packs}\n\n"
    "只输出一个 JSON 对象，不要解释、不要 Markdown 代码块、不要多余文字：\n"
    '{{"fixture_id":"上表里的某个 fixture_id","direction":"home_win|draw|away_win|home_unbeaten|'
    'away_unbeaten|over|under","line":2.5,"confidence":"高|中|低","note":"一句话依据，不超过 80 字"}}\n\n'
    "判定规则：\n"
    "1. fixture_id 必须逐字取自上面清单，禁止拼造或改写；报告只讨论了一场就取那一场。\n"
    "2. direction 只能取七个值之一：主胜=home_win、平=draw、客胜=away_win、主不败=home_unbeaten、"
    "客不败=away_unbeaten、大球=over、小球=under。\n"
    "3. direction 为 over/under 时必须给 line（数字，如 2.5）；其它方向 line 填 null。\n"
    "4. confidence 只能是「高」「中」「低」之一。\n"
    "5. note 只引用报告里已有的数据或理由，一句话、不超过 80 字。\n"
    "6. 报告没有明确倾向（例如写「研判倾向：暂无」或结论含糊）时，直接输出 "
    '{{"suggestion":null,"reason":"报告没有给出明确研判倾向"}}，不要为了凑格式硬给方向。\n'
    "禁止编造场次、比分与数据。"
)


@dataclass
class PrepResult:
    """一轮直连生成的准备结果（路由层在开流之前拿到，用于把错误当 HTTP 错误返回）。

    Attributes:
        session_id: 会话 id。
        packs: 当前会话已挂的数据包（含本次新挂的）。
        template: 本轮要用的模板（None = 走对话口径）。
        pack_loaded: 本次新挂包时要先发的事件载荷（{fixture_id,title,source,missing_count}）。
        content: 用户本轮输入。
        model: 会话级模型覆盖。
    """

    session_id: int
    content: str
    packs: list[dict] = field(default_factory=list)
    template: dict | None = None
    pack_loaded: dict | None = None
    model: str | None = None
    use_calibration: bool | None = None


# ---------------------------------------------------------------------------
# 准备阶段（异步；错误直接抛 QxcError，让路由返回统一失败外壳而不是 SSE error 帧）
# ---------------------------------------------------------------------------

async def prepare(session_id: int, content: str, *, template: str | None = None,
                  fixture_id: str | None = None, model: str | None = None,
                  use_calibration: bool | None = None) -> PrepResult:
    """校验并准备一轮直连生成：挂包、取模板、判断是否需要先选比赛。

    Args:
        session_id: 会话 id（调用方已确认存在且 mode=direct）。
        content: 用户输入。
        template: 菜单模板 key（None 表示自由输入）。
        fixture_id: 要挂载的比赛（带源前缀，如 demo:1208366）。
        model: 会话级模型覆盖。
        use_calibration: 本轮是否注入个人复盘校准卡（None 时读取会话表设置）。

    Returns:
        PrepResult。

    Raises:
        QxcError: REPORT_PACK_UNAVAILABLE / REPORT_PACK_REQUIRED / REPORT_TEMPLATE_UNKNOWN。
    """
    svc = session_service.SessionService
    packs = svc.list_packs(session_id)
    loaded_event: dict | None = None
    if fixture_id:
        pack = await build_pack(fixture_id, session_id=session_id)
        summary = report_prompts_service.pack_meta_summary(pack)
        svc.save_pack(
            session_id, fixture_id, pack,
            title=summary.get("title") or fixture_id,
            source=summary.get("source") or source_from_fixture(fixture_id),
            built_at=as_int(summary.get("built_at")),
        )
        packs = svc.list_packs(session_id)
        loaded_event = {
            "fixture_id": fixture_id,
            "title": summary.get("title") or fixture_id,
            "source": summary.get("source") or source_from_fixture(fixture_id),
            "missing_count": int(summary.get("missing_count") or 0),
        }
    chosen: dict | None = None
    if template:
        try:
            chosen = report_prompts_service.template_prompt(template)
        except report_prompts_service.ReportTemplateError as e:
            raise QxcError("REPORT_TEMPLATE_UNKNOWN", template=str(template).strip()) from e
        if chosen["needs_pack"] and not packs:
            raise QxcError("REPORT_PACK_REQUIRED", template=chosen["key"], session_id=session_id)
    return PrepResult(
        session_id=session_id,
        content=content,
        packs=packs,
        template=chosen,
        pack_loaded=loaded_event,
        model=model,
        use_calibration=use_calibration,
    )


async def build_pack(fixture_id: str, *, session_id: int | None = None) -> dict:
    """调数据门面构建标准数据包（qxc.matchpack.v1）。

    Args:
        fixture_id: 带源前缀的比赛 ID（demo:1208366）。
        session_id: 会话 id（只进错误上下文）。

    Returns:
        数据包 dict（含 pack_meta）。

    Raises:
        QxcError: REPORT_PACK_UNAVAILABLE（数据服务不可达、工具报错或返回空）。
    """
    try:
        raw = await mcp_client.call_tool("build_match_pack", {"fixture_id": fixture_id})
        data = mcp_client.unwrap(raw)
    except RuntimeError as e:
        raise QxcError("REPORT_PACK_UNAVAILABLE", detail=_clip(str(e)),
                       **({"session_id": session_id} if session_id else {})) from e
    if not isinstance(data, dict) or not data:
        raise QxcError("REPORT_PACK_UNAVAILABLE",
                       detail="数据门面返回的数据包为空（data 为 null 或非对象）",
                       **({"session_id": session_id} if session_id else {}))
    return data


# ---------------------------------------------------------------------------
# 事件流（异步生成器；每个元素都是可直接进 SSE 的 {type, data} 字典）
# ---------------------------------------------------------------------------

async def stream_turn(prep: PrepResult, *, stop_event: threading.Event | None = None) -> AsyncIterator[dict]:
    """跑完一轮直连生成并产出事件流。

    Args:
        prep: prepare() 的结果。
        stop_event: 取消信号（stop 接口置位 → 尽量少收内容后收尾为 stopped=True）。

    Yields:
        {"type": ..., "data": {...}}：
        pack_loaded / match_candidates / web_search / notification / reasoning_delta /
        text_delta / usage / text / done。
        异常以 QxcError 抛出，由路由转成 SSE error 帧（与引擎通路同一口径）。
    """
    if prep.pack_loaded:
        yield {"type": "pack_loaded", "data": prep.pack_loaded}

    try:
        config = direct_llm.resolve_config(prep.model)
    except QxcError:
        raise

    packs = list(prep.packs)
    template = prep.template
    note = ""

    if template is None and not prep.pack_loaded:
        # 自由输入：决定本轮要不要做「新比赛」识别（已挂包会话先过本地廉价规则，省掉绝大多数模型调用）
        followup = bool(packs)
        if not followup or mentions_possible_new_match(prep.content, packs):
            outcome = await _resolve_new_match(prep, config, packs, followup=followup)
            for event in outcome.events:
                yield event
            if outcome.finish_turn:
                return
            packs, template, note = outcome.packs, outcome.template, outcome.note

    if template is None:
        template = _chat_template(note)

    messages = _build_messages(prep, template, packs)
    web_enabled = bool(config.web_search_enabled)
    yield {"type": "web_search", "data": {"enabled": web_enabled}}

    client = direct_llm.DirectLLM(config, session_id=prep.session_id)
    parts: list[str] = []
    stopped = False
    try:
        async for event in client.stream(messages, stop_event=stop_event):
            if event["type"] == "text_delta":
                parts.append(str(event["data"].get("text") or ""))
            yield event
    except direct_llm.StreamCancelled:
        stopped = True
    text = "".join(parts)
    if stopped and not text:
        text = "（已停止本轮生成，未产出正文。）"
    _record_usage(prep.session_id, config.model, client.usage, step=2, finish_reason=client.finish_reason)
    yield {"type": "text", "data": {"text": text}}
    yield {"type": "done", "data": {
        "channel": "direct",
        "template": template.get("key"),
        "usage": client.usage or {},
        "finish_reason": client.finish_reason or ("stopped" if stopped else "stop"),
        "stopped": stopped,
    }}


# ---------------------------------------------------------------------------
# 意图识别与比赛定位
# ---------------------------------------------------------------------------

@dataclass
class MatchOutcome:
    """一次「新比赛识别」的产物：要补发的事件 + 本轮后续要用的状态。

    Attributes:
        events: 需要在正文生成之前补发给前端的事件（notification / pack_loaded / match_candidates …）。
        packs: 处理完之后的会话数据包清单（命中新比赛时含刚追加的那场）。
        template: 命中比赛后选定的模板（None 表示仍按追问/对话口径回答）。
        note: 未命中/失败时要写进对话提示词的如实说明。
        finish_turn: True 表示本轮到此结束（多候选，等用户选比赛）。
    """

    events: list[dict] = field(default_factory=list)
    packs: list[dict] = field(default_factory=list)
    template: dict | None = None
    note: str = ""
    finish_turn: bool = False


async def _resolve_new_match(prep: PrepResult, config: direct_llm.DirectConfig,
                             packs: list[dict], *, followup: bool) -> MatchOutcome:
    """识别本轮是否在说一场具体比赛，并据此挂包 / 出候选 / 如实说明。

    Args:
        prep: 本轮准备结果（用到 content 与 session_id）。
        config: 生效配置（意图识别与后续生成同一个网关与模型）。
        packs: 当前已挂数据包。
        followup: True 表示这是「已挂包会话的追问」，此时识别结果与已挂比赛是同一对就不重复挂包。

    Returns:
        MatchOutcome（事件与后续状态）。

    Raises:
        QxcError: 挂包时的 REPORT_PACK_UNAVAILABLE（数据服务不可用，不能编数据糊过去）。
    """
    outcome = MatchOutcome(packs=list(packs))
    try:
        intent = await _classify_intent(prep.content, prep.session_id, config)
    except QxcError as e:
        # 意图识别失败不阻断对话：记一条提示，按普通对话回答（真正生成时若网关仍坏会再报错）
        outcome.events.append({
            "type": "notification",
            "data": {"text": f"意图识别未完成（{e.render('msg')}），本轮按普通对话处理。"},
        })
        return outcome
    if intent.get("intent") != "analyze":
        return outcome
    if followup and _pair_is_packed(intent.get("home"), intent.get("away"), packs):
        # 识别出来的就是会话里已经挂过的那一对：按追问回答，不重复挂包
        return outcome

    found, reason, candidates = await _locate_fixtures(intent)
    if len(found) == 1:
        row = found[0]
        fixture = str(row.get("fixture_id") or "")
        if any(str(item.get("fixture_id") or "") == fixture for item in packs):
            # 这一场已经在会话里：不重复挂包，但仍按用户的意思出报告
            outcome.template = _pick_template(intent, row, prep.content)
            return outcome
        pack = await build_pack(fixture, session_id=prep.session_id)
        summary = report_prompts_service.pack_meta_summary(pack)
        session_service.SessionService.save_pack(
            prep.session_id, fixture, pack,
            title=summary.get("title") or fixture,
            source=summary.get("source") or source_from_fixture(fixture),
            built_at=as_int(summary.get("built_at")),
        )
        outcome.packs = session_service.SessionService.list_packs(prep.session_id)
        outcome.events.append({"type": "pack_loaded", "data": {
            "fixture_id": fixture,
            "title": summary.get("title") or fixture,
            "source": summary.get("source") or source_from_fixture(fixture),
            "missing_count": int(summary.get("missing_count") or 0),
        }})
        outcome.template = _pick_template(intent, row, prep.content)
        return outcome

    if len(candidates) > 1:
        outcome.events.append({"type": "match_candidates", "data": {"candidates": candidates}})
        text = (f"数据源里找到 {len(candidates)} 场符合「{intent.get('home') or ''}"
                f"{' 对 ' if intent.get('home') and intent.get('away') else ''}"
                f"{intent.get('away') or ''}」的比赛，请先选一场，我再按选中的那场出报告。")
        outcome.events.append({"type": "text", "data": {"text": text}})
        outcome.events.append({"type": "done", "data": {
            "channel": "direct", "template": None, "usage": {},
            "finish_reason": "match_candidates", "stopped": False,
        }})
        outcome.finish_turn = True
        return outcome

    outcome.note = (NOT_FOUND_NOTE if not reason else
                    f"本次没能在数据源里检索到这场比赛（{reason}），"
                    "下面按常规交流回答（不含该场数据）。")
    outcome.events.append({"type": "notification", "data": {"text": outcome.note}})
    return outcome


def mentions_possible_new_match(content: str, packs: list[dict]) -> bool:
    """本地廉价判断：这句追问是否可能在提「另一场比赛」（命中才值得花一次模型调用）。

    判据：消息里出现「X 对/vs/和 Y」这类连接两队的片段，且这一对**不是**已挂包的那一对。

    Args:
        content: 用户本轮输入。
        packs: 会话已挂数据包。

    Returns:
        是否可能出现新的对阵。

    口径说明：这里刻意用「整对是否相同」而不是「任一队名是否重合」——同一支球队换对手
    （「布莱顿对阿森纳」）在挂了「布莱顿 vs 纽卡斯尔」的会话里是常见的新需求，单边重合
    并不等于同一场，按单边拦截会让这类追问永远挂不上第二场。
    """
    for left, right in _pair_fragments(content):
        if not _pair_is_packed(left, right, packs):
            return True
    return False


def _pair_fragments(content: str) -> list[tuple[str, str]]:
    """从文本里抠出「X 连接词 Y」的对阵片段（最多 3 组）。

    刻意不做"看起来像不像队名"的额外猜测：这条规则只决定**要不要花一次短调用**去识别，
    由识别结果说话；提前过滤会把「曼城对利物浦那几场你怎么看」这类正常提问也滤掉，
    导致该自动挂包的时候挂不上（漏挂的代价比多花一次短调用大得多）。
    """
    text = (content or "")[:500]
    out: list[tuple[str, str]] = []
    for match in PAIR_RE.finditer(text):
        out.append((match.group(1).strip(), match.group(2).strip()))
        if len(out) >= 3:
            break
    return out


def _name_hit(one: str | None, other: str | None) -> bool:
    """两个球队名是否指同一支球队（互相包含即算，容忍「布莱顿」/「布莱顿联」这类写法差异）。"""
    left = "".join(str(one or "").split()).lower()
    right = "".join(str(other or "").split()).lower()
    if not left or not right:
        return False
    return left in right or right in left


def _pair_is_packed(home: str | None, away: str | None, packs: list[dict]) -> bool:
    """这一对球队是否就是会话里已挂的某一场（主客方向写反也算）。"""
    if not home or not away:
        return False
    for item in packs:
        pack = item.get("pack") or {}
        packed_home = pack.get("home_name")
        packed_away = pack.get("away_name")
        if not packed_home or not packed_away:
            continue
        if ((_name_hit(home, packed_home) and _name_hit(away, packed_away))
                or (_name_hit(home, packed_away) and _name_hit(away, packed_home))):
            return True
    return False


async def _classify_intent(content: str, session_id: int, config: direct_llm.DirectConfig) -> dict:
    """一次直连短调用做意图识别，返回规范化后的意图字典。

    Args:
        content: 用户输入。
        session_id: 会话 id（用量记账用）。
        config: 生效配置（同一个网关与模型）。

    Returns:
        {"intent": "analyze"|"chat", "home": str|None, "away": str|None,
         "date": str|None, "template": str|None}；JSON 解析失败或字段不合法时按 chat。

    Raises:
        QxcError: 网关类错误（调用方决定降级还是上抛）。
    """
    client = direct_llm.DirectLLM(config, session_id=session_id)
    messages = [
        {"role": "system", "content": INTENT_SYSTEM},
        {"role": "user", "content": content[:2000]},
    ]
    text = await client.complete(messages, max_tokens=direct_llm.SHORT_MAX_TOKENS, web_search=False)
    _record_usage(session_id, config.model, client.usage, step=1, finish_reason=client.finish_reason)
    data = _parse_json_object(text)
    if not isinstance(data, dict):
        return {"intent": "chat"}
    intent = str(data.get("intent") or "").strip().lower()
    if intent not in ("analyze", "chat"):
        intent = "chat"
    date = str(data.get("date") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        date = ""
    tpl = str(data.get("template") or "").strip().lower()
    if tpl not in ("prematch", "intel", "postmatch", "plain"):
        tpl = ""
    return {
        "intent": intent,
        "home": str(data.get("home") or "").strip() or None,
        "away": str(data.get("away") or "").strip() or None,
        "date": date or None,
        "template": tpl or None,
    }


def _parse_json_object(text: str) -> dict | None:
    """从模型输出里抠出第一个 JSON 对象（容忍 ```json 代码块与前后废话）。"""
    raw = (text or "").strip()
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(raw[start:end + 1])
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        return None


async def _locate_fixtures(intent: dict) -> tuple[list[dict], str, list[dict]]:
    """按意图里的球队（与可选日期）在数据源里定位比赛。

    Args:
        intent: _classify_intent 的结果。

    Returns:
        (命中的比赛行, 未命中的原因说明, 候选清单)
        - 唯一命中时命中行只有 1 条；
        - 多候选时命中行与候选清单都非空；
        - 其它情况命中行与候选都为空，原因说明写明为什么（球队没搜到/那天没比赛/数据服务不可用）。
    """
    home = intent.get("home") or ""
    away = intent.get("away") or ""
    if not home or not away:
        return [], "意图里没有同时给出两支球队", []
    try:
        home_ids = await _search_team_ids(home)
        away_ids = await _search_team_ids(away)
    except RuntimeError as e:
        return [], f"球队检索失败（{_clip(str(e), 120)}）", []
    if not home_ids or not away_ids:
        missing = home if not home_ids else away
        return [], f"数据源里没有检索到球队「{missing}」", []

    rows: list[dict] = []
    date = intent.get("date")
    if date:
        # 赛程按北京时间日期归档，而用户常按比赛当地日期说（欧洲晚场在北京已是次日凌晨）：
        # 先查当天，查不到再查前后各一天
        from datetime import date as _date, timedelta

        day = _date.fromisoformat(date)
        for offset in (0, 1, -1):
            try:
                data = await _call_data("list_fixtures",
                                        {"date": (day + timedelta(days=offset)).isoformat(), "limit": 200})
            except RuntimeError as e:
                return [], f"赛程查询失败（{_clip(str(e), 120)}）", []
            rows = [row for row in (data or []) if isinstance(row, dict) and _pair_match(row, home_ids, away_ids)]
            if rows:
                return rows[:1] if len(rows) == 1 else rows, "", _candidates(rows)
    # 近况法：主队最近完赛里找与客队的对阵（用户往往不记得比赛日期）
    try:
        recent = await _call_data("get_team_recent_fixtures",
                                  {"team_id": home_ids[0], "limit": 30})
    except RuntimeError as e:
        return [], f"近期比赛查询失败（{_clip(str(e), 120)}）", []
    rows = [row for row in (recent or []) if isinstance(row, dict) and _pair_match(row, home_ids, away_ids)]
    if not rows:
        return [], f"数据源里没有「{home} 对 {away}」的比赛记录", []
    return rows[:1] if len(rows) == 1 else rows, "", _candidates(rows)


def _candidates(rows: list[dict]) -> list[dict]:
    """把命中行转成前端候选卡片数据（最多 10 条，按日期倒序）。"""
    def sort_key(row: dict) -> str:
        return str(row.get("date") or row.get("kickoff") or "")

    ordered = sorted(rows, key=sort_key, reverse=True)[:10]
    out = []
    for row in ordered:
        home = str(row.get("home_name") or row.get("home_zh") or "")
        away = str(row.get("away_name") or row.get("away_zh") or "")
        out.append({
            "fixture_id": str(row.get("fixture_id") or ""),
            "title": f"{home} vs {away}".strip(),
            "date": str(row.get("date") or "")[:10],
            "league": str(row.get("league_zh") or row.get("league_name") or ""),
            "home_name": home,
            "away_name": away,
            "status": str(row.get("status_short") or row.get("status") or ""),
        })
    return out


async def _search_team_ids(name: str) -> list[str]:
    """按球队名检索带前缀的 team_id 列表（取前 10 条）。"""
    data = await _call_data("search_teams", {"keyword": name, "limit": 10})
    rows = data if isinstance(data, list) else []
    return [str(row.get("team_id")) for row in rows
            if isinstance(row, dict) and row.get("team_id")]


async def _call_data(tool: str, args: dict) -> object:
    """调用数据门面工具并解包 data；工具侧错误统一抛 RuntimeError（中文）。"""
    raw = await mcp_client.call_tool(tool, args)
    return mcp_client.unwrap(raw)


def _pair_match(row: dict, home_ids: list[str], away_ids: list[str]) -> bool:
    """该场是否就是这两队的交锋（主客方向写反也算命中）。"""
    home = str(row.get("home_team_id") or "")
    away = str(row.get("away_team_id") or "")
    return ((home in home_ids and away in away_ids)
            or (home in away_ids and away in home_ids))


def _is_finished(row: dict) -> bool:
    """该场是否已完赛（用于判断要不要自动切到 postmatch 模板）。"""
    status = str(row.get("status_short") or row.get("status") or "").strip().lower()
    return status in FINISHED_STATUSES


def _pick_template(intent: dict, row: dict, content: str) -> dict:
    """唯一命中比赛时选模板：意图给的优先，缺省 prematch；已完赛且用户问复盘/结果时用 postmatch。"""
    key = intent.get("template") or ""
    if not key:
        wants_review = any(hint in content for hint in REVIEW_HINTS)
        key = "postmatch" if (_is_finished(row) and wants_review) else "prematch"
    try:
        return report_prompts_service.template_prompt(key)
    except report_prompts_service.ReportTemplateError:
        return report_prompts_service.template_prompt(report_prompts_service.DEFAULT_TEMPLATE)


def _chat_template(note: str = "") -> dict:
    """没有报告模板时的对话口径（不带任何模板正文，只用 CHAT_SYSTEM + 规则）。"""
    body = CHAT_SYSTEM
    if note:
        body += f"\n\n本轮特别注意：{note}请在本轮回答的第一句如实说明这一点，再正常回答。"
    return {
        "key": "chat",
        "title": "对话",
        "needs_pack": False,
        "pack_kind": "plain",
        "source": "builtin",
        "body": body,
    }


# ---------------------------------------------------------------------------
# 报告 → 研判建议提取 / 冻结来源派生（只读或只派生，不写判断库）
# ---------------------------------------------------------------------------

async def extract_judgment_suggestion(session_id: int, message_id: int | None = None) -> dict:
    """从会话里的一份报告提取「可冻结」的研判建议（一次短调用，不联网、不写库）。

    为什么用一次独立短调用而不是解析正文正则：模型写报告时「研判倾向」那段措辞千变万化，
    正则抠「主胜/大 2.5 球」会把「不看好主胜」解读成主胜。让模型只做一件事——按固定 JSON
    回填方向/线/置信度/依据——再由后端逐字段校验，责任边界更清楚。

    Args:
        session_id: 会话 id（调用方已确认存在且会话没被删）。
        message_id: 目标助手消息 id；None 表示取会话最后一条助手消息。

    Returns:
        {"session_id", "message_id", "template", "fixture_id"(可为空), "suggestion", "reason"}
        - suggestion 为 None 时 reason 说明为什么提取不到（报告无倾向 / 模型输出不可解析 /
          fixture_id 不在会话已挂包里 / 置信度或方向不合法），前端据此提示而不是弹冻结框。

    Raises:
        QxcError: JUDGMENT_SUGGESTION_UNAVAILABLE（没挂包、没有可用报告、该消息不是助手报告）、
            NOT_FOUND（指定的 message_id 不在该会话）、LLM_*（网关类错误，可按 retryable 重试）。
    """
    packs = session_service.SessionService.list_packs(session_id)
    if not packs:
        raise QxcError("JUDGMENT_SUGGESTION_UNAVAILABLE", session_id=session_id,
                       detail="会话还没有挂载任何比赛数据包，研判建议无法关联到场次")
    report = _report_message(session_id, message_id)
    report_text = (report.content or "").strip()
    session = session_service.SessionService.get(session_id)
    config = direct_llm.resolve_config(getattr(session, "model_main", None))
    catalog = "\n".join(
        f"- fixture_id={item.get('fixture_id')}"
        f"｜{summary.get('title') or item.get('title') or '（无标题）'}"
        f"｜主队 {summary.get('home_name') or '暂无'}｜客队 {summary.get('away_name') or '暂无'}"
        f"｜开球 {summary.get('kickoff') or '暂无'}"
        for item in packs
        for summary in [report_prompts_service.pack_meta_summary(item.get("pack"))]
    )
    client = direct_llm.DirectLLM(config, session_id=session_id)
    text = await client.complete(
        [
            {"role": "system", "content": JUDGMENT_SUGGESTION_SYSTEM.format(packs=catalog)},
            {"role": "user", "content": "报告正文如下：\n\n" + report_text[:JUDGMENT_REPORT_MAX_CHARS]},
        ],
        max_tokens=JUDGMENT_MAX_TOKENS, web_search=False,
    )
    _record_usage(session_id, config.model, client.usage, step=3, finish_reason=client.finish_reason)
    suggestion, reason = _normalize_suggestion(_parse_json_object(text), packs)
    return {
        "session_id": session_id,
        "message_id": report.id,
        "template": _done_template(getattr(report, "events", None)),
        "fixture_id": (suggestion or {}).get("fixture_id") or "",
        "suggestion": suggestion,
        "reason": reason,
    }


def _report_message(session_id: int, message_id: int | None):
    """取本轮要提取的助手消息（None 取最后一条助手消息）。

    Raises:
        QxcError: NOT_FOUND（指定消息不在该会话）、JUDGMENT_SUGGESTION_UNAVAILABLE（不是助手正文）。
    """
    messages = session_service.SessionService.list_messages(session_id)
    if message_id is not None:
        target = next((m for m in messages if getattr(m, "id", None) == message_id), None)
        if target is None:
            raise QxcError("NOT_FOUND", resource=f"会话 {session_id} 的消息 {message_id}")
        if getattr(target, "role", "") != "assistant" or not (target.content or "").strip():
            raise QxcError("JUDGMENT_SUGGESTION_UNAVAILABLE", session_id=session_id,
                           detail=f"消息 {message_id} 不是带正文的助手报告")
        return target
    for msg in reversed(messages):
        if getattr(msg, "role", "") == "assistant" and (msg.content or "").strip():
            return msg
    raise QxcError("JUDGMENT_SUGGESTION_UNAVAILABLE", session_id=session_id,
                   detail="会话里还没有助手报告可以提取（先出一份报告，或用 message_id 指定某条消息）")


def _normalize_suggestion(data: dict | None, packs: list[dict]) -> tuple[dict | None, str]:
    """校验模型返回的研判建议，返回（可冻结的建议 | None, 无法采纳的原因）。

    校验口径与判断库一致：fixture_id 必须在会话已挂包里（跨场/拼造的 ID 一律不收）、
    方向只能是七个允许值之一、大小球必须带 line、置信度只能是高/中/低。
    任何一项不过就退回 None + 中文原因，绝不"猜一个差不多的"给前端去冻结。
    """
    if not isinstance(data, dict):
        return None, "模型返回的内容不是可解析的 JSON 对象（无法提取结构化研判）"
    if "suggestion" in data and data.get("suggestion") is None:
        return None, str(data.get("reason") or "").strip() or "报告没有给出明确的研判倾向"
    raw_direction = str(data.get("direction") or "").strip()
    if not raw_direction:
        return None, (str(data.get("reason") or "").strip()
                      or "模型没有给出方向（direction），无法生成可冻结的建议")

    packed = {str(item.get("fixture_id") or ""): item for item in packs}
    fixture_id = str(data.get("fixture_id") or "").strip()
    if fixture_id not in packed:
        return None, (f"模型给出的 fixture_id={fixture_id or '（空）'} 不在本会话已挂数据包里，"
                      f"可选：{'、'.join(packed) or '暂无'}")

    direction = _normalize_direction(raw_direction)
    if not direction:
        return None, (f"研判方向「{raw_direction}」不在允许范围内"
                      "（主胜/平/客胜/主不败/客不败/大 X 球/小 X 球）")

    line: float | None = None
    if direction in ("over", "under"):
        try:
            line = float(data.get("line"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None, "大小球方向必须给出 line（大小球分界值，如 2.5），模型没给或不是数字"
        if line <= 0:
            return None, f"大小球分界值不合法：{line}（应为正数，如 2.5）"

    confidence = CONFIDENCE_ALIASES.get(str(data.get("confidence") or "").strip().lower())
    if not confidence:
        return None, f"置信度「{data.get('confidence') or '（空）'}」不是 高/中/低 之一"

    summary = report_prompts_service.pack_meta_summary(packed[fixture_id].get("pack"))
    return {
        "fixture_id": fixture_id,
        "fixture_title": summary.get("title") or packed[fixture_id].get("title") or fixture_id,
        "home_name": summary.get("home_name") or "",
        "away_name": summary.get("away_name") or "",
        "kickoff": summary.get("kickoff") or "",
        "direction": direction,
        "direction_label": _direction_label(direction, line),
        "line": line,
        "confidence": confidence,
        "note": " ".join(str(data.get("note") or "").split())[:NOTE_MAX_CHARS],
    }, ""


def _normalize_direction(raw: str) -> str | None:
    """把模型给的方向归一成判断库的七个取值（接受中文标签与 over/under 前缀写法）。"""
    text = "".join(str(raw or "").split()).lower()
    if text in JUDGMENT_DIRECTIONS:
        return text
    for key, label in DIRECTION_LABELS.items():
        if text == label or text.startswith(label) or text.endswith(label):
            return key
    if text.startswith("over"):
        return "over"
    if text.startswith("under"):
        return "under"
    return None


def _direction_label(direction: str, line: float | None) -> str:
    """方向的中文可读标签（大小球带分界值，如「大 2.5 球」）。"""
    if direction in ("over", "under"):
        word = "大" if direction == "over" else "小"
        return f"{word}球" if line is None else f"{word} {('%g' % line)} 球"
    return DIRECTION_LABELS.get(direction, direction)


def freeze_origin(session_id: int | None, fixture_id: str, message_id: int | None = None) -> dict:
    """派生冻结判断的来源信息（method_name 与数据包摘要快照）。

    Args:
        session_id: 来源会话 id（None 表示不是从会话里冻的，直接返回空 dict）。
        fixture_id: 要冻结的比赛（带源前缀，必须与挂载时写法一致）。
        message_id: 来源报告消息 id（None 取会话最后一条带 done 事件的助手消息）。

    Returns:
        {"method_name": "report:<template>", "data_snapshot": {...}}；
        派生不出来的字段不出现——调用方据此保留空值（判断库会把缺快照的记录标成探索分析，
        这比塞一份编造的"快照"诚实）。
    """
    if not session_id:
        return {}
    out: dict = {}
    template = _message_template(session_id, message_id)
    if template and template != "chat":
        out["method_name"] = f"report:{template}"
    try:
        packs = session_service.SessionService.list_packs(session_id)
    except Exception:  # noqa: BLE001  来源派生失败不该让冻结整体失败，记日志后按无来源处理
        logger.warning("冻结来源派生：读取会话 %s 的数据包失败，按无快照处理", session_id)
        packs = []
    item = next((p for p in packs if str(p.get("fixture_id") or "") == str(fixture_id)), None)
    if item and isinstance(item.get("pack"), dict):
        out["data_snapshot"] = report_prompts_service.pack_snapshot_summary(item["pack"])
    return out


def _message_template(session_id: int, message_id: int | None) -> str | None:
    """取助手消息 done 事件里的模板 key（找不到就 None，冻结流程不因它失败）。"""
    try:
        messages = session_service.SessionService.list_messages(session_id)
    except Exception:  # noqa: BLE001
        logger.warning("冻结来源派生：读取会话 %s 的消息失败", session_id)
        return None
    if message_id is not None:
        target = next((m for m in messages if getattr(m, "id", None) == message_id), None)
        return _done_template(getattr(target, "events", None)) if target else None
    for msg in reversed(messages):
        if getattr(msg, "role", "") != "assistant":
            continue
        key = _done_template(getattr(msg, "events", None))
        if key:
            return key
    return None


def _done_template(events: list[dict] | None) -> str | None:
    """从消息事件快照里取 done 事件的 template（没有则 None）。"""
    for event in events or []:
        if isinstance(event, dict) and event.get("type") == "done":
            key = str((event.get("data") or {}).get("template") or "").strip()
            if key:
                return key
    return None


# ---------------------------------------------------------------------------
# 消息组装（见执行说明第四节）
# ---------------------------------------------------------------------------

def _build_messages(prep: PrepResult, template: dict, packs: list[dict]) -> list[dict]:
    """委托统一上下文组装器组装本轮直连调用的 messages。

    结构（顺序固定）：
    1. system：模板正文 + 全局表达规则 + 当前时间（北京时间）；
    2. system：本会话已挂数据包 JSON（含 custom_fields 口径解释；无包时省略）；
    3. system：本会话绑定参考材料正文（wb_session_materials；无材料时省略）；
    4. system：可选个人复盘校准卡（use_calibration=True 且有生效卡时注入）；
    5. 会话历史（user/assistant 正文，不含过程事件，超预算按"丢旧留新 + 保首轮报告"裁剪）；
    6. user：本轮输入。
    """
    return context_assembler.assemble_direct_messages(
        session_id=prep.session_id,
        content=prep.content,
        template=template,
        packs=packs,
        history_messages=_history_messages(prep.session_id),
        use_calibration=prep.use_calibration,
    )


def _packs_block(packs: list[dict]) -> str:
    """把已挂数据包拼成一段 system 内容（委托 context_assembler 统一实现）。"""
    return context_assembler.format_packs_block(packs)


def _history_messages(session_id: int) -> list[dict]:
    """取会话历史并按预算裁剪（不含事件、不含本轮刚写入的那条 user 消息）。

    裁剪规则：
    - 只保留 user/assistant 的纯文本，跳过空内容；
    - 从最新往前取，累计超过 HISTORY_MAX_CHARS 就停（宁可丢最旧的，也不让最新结论被截掉）；
    - 首轮助手报告（会话里第一条 assistant）若不在保留范围内，单独补一条（追问常引用它）；
    - 单条超过 HISTORY_PER_MESSAGE_CHARS 时截断并加省略标记。

    Args:
        session_id: 会话 id。

    Returns:
        [{role, content}]。
    """
    rows = session_service.SessionService.list_messages(session_id)
    items: list[tuple[str, str]] = []
    for msg in rows:
        role = getattr(msg, "role", "")
        text = (getattr(msg, "content", "") or "").strip()
        if role not in ("user", "assistant") or not text:
            continue
        items.append((role, text))
    # 本轮 user 消息已在开流前落库：去掉最后一条 user，避免与本轮 prompt 重复
    if items and items[-1][0] == "user":
        items = items[:-1]
    if not items:
        return []
    first_report = next((it for it in items if it[0] == "assistant"), None)
    picked: list[tuple[str, str]] = []
    used = 0
    for role, text in reversed(items[-(HISTORY_MAX_MESSAGES * 2):]):
        chunk = text if len(text) <= HISTORY_PER_MESSAGE_CHARS else (
            text[:HISTORY_PER_MESSAGE_CHARS] + "\n…（历史消息过长已截断）")
        if used + len(chunk) > HISTORY_MAX_CHARS and picked:
            break
        picked.append((role, chunk))
        used += len(chunk)
        if len(picked) >= HISTORY_MAX_MESSAGES:
            break
    picked.reverse()
    if first_report and first_report not in picked:
        text = first_report[1]
        if len(text) > HISTORY_PER_MESSAGE_CHARS:
            text = text[:HISTORY_PER_MESSAGE_CHARS] + "\n…（历史消息过长已截断）"
        picked.insert(0, ("assistant", text))
    return [{"role": role, "content": text} for role, text in picked]


# ---------------------------------------------------------------------------
# 用量账本（与引擎侧同一本账，channel=direct 区分来源）
# ---------------------------------------------------------------------------

def ledger_db_path() -> Path:
    """用量账本库路径：与 mcp-football/ledger 同口径（QXC_DATA_DIR 覆盖时随之迁移）。"""
    data_root = str(getattr(cfg, "DATA_DIR", "") or "").strip()
    if data_root:
        return Path(data_root) / "ledger" / "usage_ledger.db"
    return Path(cfg.STUDIO_ROOT) / "ledger" / "usage_ledger.db"


def _ensure_ledger(conn: sqlite3.Connection) -> None:
    """按 ledger/schema.sql 建表（幂等），并给老库补 channel 列。"""
    schema = Path(cfg.STUDIO_ROOT) / "ledger" / "schema.sql"
    if schema.is_file():
        conn.executescript(schema.read_text(encoding="utf-8"))
    cols = {row[1] for row in conn.execute("PRAGMA table_info(usage_ledger)")}
    if "channel" not in cols:
        conn.execute("ALTER TABLE usage_ledger ADD COLUMN channel TEXT NOT NULL DEFAULT 'engine'")


def _record_usage(session_id: int, model: str, usage: dict, *, step: int,
                  finish_reason: str | None = None) -> None:
    """把一次直连调用的 usage 写进账本（失败只记日志，绝不影响本轮回答）。

    口径与引擎侧一致：usage 以供应商上报为准；价格未核实的 cost 记 NULL + no_price；
    `channel='direct'` 标明这行来自直连通路（引擎侧由 ledger/sync.py 采集，channel='engine'）。

    Args:
        session_id: 会话 id（账本 session_id 用该会话的引擎会话键，便于按会话聚合）。
        model: 模型名。
        usage: 网关返回的 usage（prompt_tokens/completion_tokens/total_tokens…）。
        step: 轮内步数（1=意图识别，2=报告生成）。
        finish_reason: 结束原因（只用于日志）。
    """
    if not usage:
        return
    try:
        path = ledger_db_path()
        # 账本目录可能还不存在（首次直连调用、或用户从没跑过 ledger/sync.py）
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                         "(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at INTEGER NOT NULL)")
            _ensure_ledger(conn)
        except sqlite3.OperationalError:
            # 账本表结构不兼容（极老版本）：不在这里改结构，记日志退出
            logger.warning("用量账本表结构不可用，跳过本次直连用量记账")
            conn.close()
            return
        input_tokens = as_int(usage.get("prompt_tokens"))
        output_tokens = as_int(usage.get("completion_tokens"))
        details = usage.get("prompt_tokens_details") or {}
        cache_read = as_int(details.get("cached_tokens") if isinstance(details, dict) else 0)
        total = as_int(usage.get("total_tokens")) or (input_tokens + output_tokens)
        sid = session_service.SessionService.dsh_session_id(session_id) or f"wb-{session_id}"
        max_seq = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM usage_ledger WHERE session_id = ?", (sid,)
        ).fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO usage_ledger"
            " (session_id, seq, event_time, turn, step, provider, model, request_id,"
            "  input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,"
            "  total_tokens, cost_cny, price_status, price_version, channel)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, int(max_seq) + 1, int(time.time() * 1000), None, step, "qxc-direct", model,
             None, input_tokens, output_tokens, cache_read, 0, total, None, "no_price", None,
             "direct"),
        )
        conn.commit()
        conn.close()
        logger.info("直连用量已记账：session=%s model=%s step=%s in=%s out=%s finish=%s",
                    sid, model, step, input_tokens, output_tokens, finish_reason)
    except Exception:  # noqa: BLE001
        logger.exception("直连用量记账失败（不影响本轮回答）")


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def source_from_fixture(fixture_id: str) -> str:
    """从带前缀的 fixture_id 推断数据源标签（demo:1208366 → demo）。"""
    return str(fixture_id).split(":", 1)[0] if ":" in str(fixture_id) else ""


def as_int(value: object) -> int:
    """安全转 int（None/非法值返回 0）。"""
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _clip(text: object, limit: int = 200) -> str:
    """压成一行并截断（进 error.context，不塞长堆栈）。"""
    return " ".join(str(text or "").split())[:limit]
