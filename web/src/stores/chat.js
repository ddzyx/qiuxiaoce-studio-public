/**
 * 推演工作区状态机：会话列表/当前会话/消息流/实时事件/运行控制。
 *
 * 运行模型：POST messages 发起 SSE；中断自动经 GET stream?last_seq= 续传（F2 注册表）；
 * 运行中 liveEvents 累积工具卡与委派谱系素材，终帧 text 落为助手消息。
 *
 * 会话竞态纪律：一次流消费绑定 (会话id, 令牌)。令牌在新运行与切换会话时轮换，
 * 旧流的事件回调与收尾逻辑据此作废，杜绝跨会话串写与状态互踩；
 * 切走只中止本地消费，引擎照常跑完落库（F2 断连落库解耦），切回以历史快照为准。
 *
 * 报告直出（2026-10-28 改造）：会话带「已挂数据包」（packs）与运行模式（mode=direct|agent）。
 * 分析菜单点选模板后，若模板需要数据包而会话未挂，先弹「选比赛」由用户挑一场再挂包；
 * 直连通路的 SSE 以 done（channel=direct）收尾，正文仍走 text_delta。
 */
import { defineStore } from 'pinia'
import { postSse, getSse } from '../utils/sse'
import { api, ApiError } from '../api/client'
import { useAppStore } from './app'

const API = '/api/sessions'

/**
 * 「本身就是结果」的过程事件类型：没有正文的一轮也要落成助手消息，
 * 否则候选选择卡片会随实时态清空而消失。
 */
const REPORT_CARD_EVENTS = new Set(['match_candidates', 'pack_loaded', 'web_search'])

/**
 * 是否是本地临时消息 id。
 *
 * 流式落地时服务端还没回包，助手消息先用 `tmp-a-<时间戳>` 占位；历史消息带整数 id。
 * 冻结判断需要真实 message_id（后端据此定位是哪一份报告），所以要先识别并换掉临时 id。
 * @param {any} id 消息 id
 * @returns {boolean}
 */
export function isTempMessageId(id) {
  return typeof id === 'string' && id.startsWith('tmp-')
}

/** 研判方向取值（与 POST /api/review/judgments/freeze 的 direction 口径一致）。 */
export const JUDGMENT_DIRECTIONS = [
  { value: 'home_win', label: '主胜' },
  { value: 'draw', label: '平局' },
  { value: 'away_win', label: '客胜' },
  { value: 'home_unbeaten', label: '主不败' },
  { value: 'away_unbeaten', label: '客不败' },
  { value: 'over', label: '大球' },
  { value: 'under', label: '小球' },
]

/**
 * 归一化一个数据包摘要（挂包回包、列表行、pack_loaded 事件三种来源字段可能不全）。
 * 后端的列表行把缺失字段数放在 `summary.missing_count`，挂包回包与事件则直接给。
 * @param {object} raw 原始数据包摘要
 * @returns {{fixture_id: string, title: string, source: string, missing_count: number|null, built_at: string}|null}
 *   无 fixture_id 时返回 null（无法定位比赛，不展示）
 */
function normalizePack(raw) {
  if (!raw || typeof raw !== 'object') return null
  const summary = raw.summary && typeof raw.summary === 'object' ? raw.summary : {}
  const packObj = raw.pack && typeof raw.pack === 'object' ? raw.pack : {}
  const packMeta = packObj.pack_meta && typeof packObj.pack_meta === 'object' ? packObj.pack_meta : {}
  const fixtureId = String(raw.fixture_id || summary.fixture_id || '').trim()
  if (!fixtureId) return null
  const missing = raw.missing_count ?? summary.missing_count
  const customFields =
    raw.custom_fields || summary.custom_fields || packObj.custom_fields || {}
  const customFieldDefs =
    raw.custom_field_defs || summary.custom_field_defs || packMeta.custom_field_defs || {}
  return {
    fixture_id: fixtureId,
    title: String(raw.title || summary.title || '').trim() || fixtureId,
    source: String(raw.source || summary.source || '').trim(),
    missing_count: missing == null || missing === '' ? null : Number(missing),
    built_at: String(raw.built_at ?? summary.built_at ?? ''),
    custom_fields:
      customFields && typeof customFields === 'object' && !Array.isArray(customFields)
        ? customFields
        : {},
    custom_field_defs:
      customFieldDefs && typeof customFieldDefs === 'object' && !Array.isArray(customFieldDefs)
        ? customFieldDefs
        : {},
  }
}

/** 报告模板按 pack_kind 归类的默认图标与摘要标签 */
const REPORT_KIND_META = {
  prematch: { icon: 'prematch', label: '赛前分析' },
  intel: { icon: 'intel', label: '伤停临场' },
  postmatch: { icon: 'postmatch', label: '赛后复盘' },
  plain: { icon: 'plain', label: '通俗解读' },
}

/**
 * 归一化单条报告模板（兼容预设菜单项、内置/用户自建/插件挂载模板）。
 * @param {object} raw 原始模板对象
 * @param {{isPreset?: boolean}} [opts] 是否属于预设 4 项菜单
 * @returns {object|null} 规范化后的模板对象；无有效 key 返回 null
 */
function normalizeReportTemplate(raw, opts = {}) {
  if (!raw || typeof raw !== 'object') return null
  const key = String(raw.key || '').trim()
  if (!key) return null
  const packKindRaw = String(raw.pack_kind || '').trim().toLowerCase()
  const packKind = REPORT_KIND_META[packKindRaw] ? packKindRaw : 'prematch'
  const rawSource = String(raw.source || '').trim().toLowerCase()
  const pluginId = String(raw.plugin_id || (rawSource.startsWith('plugin:') ? rawSource.slice(7) : '')).trim()
  let source = 'builtin'
  if (rawSource === 'user') source = 'user'
  else if (rawSource === 'plugin' || rawSource.startsWith('plugin:') || pluginId) source = 'plugin'
  else if (rawSource === 'builtin') source = 'builtin'

  const sourceLabel = source === 'user' ? '自建' : source === 'plugin' ? '插件' : '内置'
  const description = String(raw.description || '').trim()
  const needsPack = raw.needs_pack !== undefined ? Boolean(raw.needs_pack) : packKind !== 'plain'
  const editable = raw.editable !== undefined ? Boolean(raw.editable) : source === 'user'
  const readonly = raw.readonly !== undefined ? Boolean(raw.readonly) : !editable

  return {
    ...raw,
    key,
    title: String(raw.title || key).trim() || key,
    description,
    summary: description || `${REPORT_KIND_META[packKind].label}模板`,
    needs_pack: needsPack,
    pack_kind: packKind,
    icon: String(raw.icon || REPORT_KIND_META[packKind].icon),
    source,
    source_label: sourceLabel,
    plugin_id: pluginId,
    is_preset: Boolean(opts.isPreset),
    editable,
    readonly,
  }
}

export const useChatStore = defineStore('chat', {
  state: () => ({
    /** 会话列表（updated_at 倒序，服务端保证） */
    sessions: [],
    /** 当前会话 id（null=未选择） */
    currentId: null,
    /** 当前 messages 数组真正归属的会话 id（切换后、历史未回前仍指向旧会话） */
    messagesSessionId: null,
    /** 当前会话消息 [{id, role, content, events, created_at}] */
    messages: [],
    /** 进行中运行的实时事件 [{seq, type, data}]（终帧后清空转入消息） */
    liveEvents: [],
    /** 是否有进行中运行 */
    running: false,
    /** 最近一次错误（面向用户可读结论，兼容旧用法） */
    error: '',
    /** 最近一次错误的完整信息（ApiError 或流内 error 事件载荷），供 ErrorNotice 展示 msg + fix */
    errorDetail: null,
    /** 会话列表/新建/删除失败的结论（显示在左侧列表中，与对话区的运行错误分开） */
    listError: '',
    /** 会话列表类失败的完整信息（ApiError） */
    listErrorDetail: null,
    /** 输入草稿（全局态：工坊「使用 Prompt」/材料「开始研究」会预填它再跳转聊天） */
    draft: '',
    /** 报告模板清单（GET /api/report/templates；空=未加载/加载失败） */
    templates: [],
    /** 模板加载失败结论（菜单面板内提示） */
    templatesError: '',
    /** 模板加载失败的完整信息（ApiError） */
    templatesErrorDetail: null,
    /** 当前会话已挂数据包 [{fixture_id, title, source, missing_count, built_at, custom_fields, custom_field_defs}] */
    packs: [],
    /** 已挂数据包读取/挂载/移除失败的结论 */
    packsError: '',
    /** 已挂数据包失败的完整信息（ApiError） */
    packsErrorDetail: null,
    /** 全部可用材料列表（GET /api/materials，用于直挂胶囊栏选择） */
    availableMaterials: [],
    /** 当前会话直挂的材料列表（GET /api/sessions/{id}/materials） */
    sessionMaterials: [],
    /** 无会话（欢迎页）时预选的材料 id 列表 */
    pendingMaterialIds: [],
    /** 无会话（欢迎页）时预选的复盘校准卡开关 */
    pendingUseCalibration: false,
    /** 无会话（欢迎页）时预选的推演模式（默认 agent 深度推演） */
    pendingMode: 'agent',
    /** 工坊技能 / 角色清单与默认绑定（供输入框一键选择与启停过滤） */
    skills: [],
    agents: [],
    routing: null,
    assetsLoaded: false,
    /** 输入框手动指定的新一轮 Skill / Agent 角色（优先级高于场景默认绑定） */
    selectedSkillKey: '',
    selectedAgentKey: '',
    /** 直挂材料保存状态与错误 */
    materialsSaving: false,
    materialsError: '',
    materialsErrorDetail: null,
    /** 复盘校准卡开关保存状态 */
    calibrationSaving: false,
    /** 当前会话的球小策 API 点数消耗汇总与明细 */
    sessionCredits: null,
    /** 会话点数明细加载中 */
    sessionCreditsLoading: false,
    /**
     * 选比赛弹窗状态：{open, template, resend}。
     * template 有值=菜单触发的「先选比赛再发模板」；resend 有值=后端 409 REPORT_PACK_REQUIRED
     * 触发的「选完比赛再重发这条消息」。放在 store 里而不是组件内，是因为
     * 欢迎页与对话页各有一份菜单，选中比赛前页面可能已经从不带会话切到会话视图。
     */
    picker: { open: false, template: null, resend: null },
    /**
     * 冻结赛前判断弹窗状态：
     * `{open, busy, sessionId, messageId, template, suggestion, reason, error}`。
     * 放在 store 而不是 MessageItem 内，是因为「读建议」期间消息列表会做一次 id 对齐
     * （临时 id → 落库 id），组件可能因此重挂载，弹窗状态得跟着会话走才不会丢。
     * suggestion 为 null 时弹窗仍打开，允许用户手动填方向后冻结（后端识别不出比赛时的正路）。
     */
    freeze: {
      open: false,
      busy: false,
      sessionId: null,
      messageId: null,
      template: '',
      suggestion: null,
      reason: '',
      error: null,
    },
    /** 会话模式切换在途（防连点） */
    modeSaving: false,
    /** 按会话隔离的待发消息队列：{[sessionId]: [{id, content, created_at}]} */
    queuedBySession: {},
    /** 运行中途插话请求在途（防连点） */
    injecting: false,
    /** 发送/续传中止控制器 */
    _aborter: null,
    /** 已消费的最大事件 seq（续传位点） */
    _lastSeq: 0,
    /** 当前消费中的流所属会话 id（与 currentId 解耦） */
    _streamSessionId: null,
    /** 流令牌：新运行/切换会话时轮换，旧回调据此丢弃 */
    _runToken: 0,
    /** 选中令牌：防历史消息请求竞态（后发先至覆盖） */
    _selectToken: 0,
    /** 在途历史请求（send 需等它落地，防止迟到历史覆盖新消息） */
    _historyPromise: null,
    /** 在途已挂数据包请求（菜单点击需等它落地，避免误判「没挂包」） */
    _packsPromise: null,
    /** 上一条用户消息正文（候选卡片点选后据此重发） */
    _lastUserContent: '',
    /** 上一条用户消息的请求参数（template 等，重发时沿用） */
    _lastRequestOpts: null,
    /** 最近一次 usage 帧（网关上报原始用量，展示口径以 done 为准） */
    _lastUsage: {},
    /** 本轮是否已收到事件/终帧（区分「请求被拒」与「流中断」） */
    _gotEvents: false,
    _gotTerminal: false,
    /** 本轮已消费的事件 seq 集合（重放去重） */
    _consumedSeqs: null,
    /** 本轮开始时间（epoch ms）：界面「工作中 N 秒」秒表用 */
    runStartedAt: 0,
    /** 思考过程全文（按增量累计，收尾时以服务端汇总的 reasoning 为准） */
    reasoningText: '',
    /** 流式正文全文（按块累加；终帧到达后以终帧为准） */
    streamText: '',
    /**
     * text_delta / reasoning_delta 片段之间的连接方式：引擎通路每片是一个「块」（自带段落语义），
     * 直连通路每片是模型输出的半个句子（OpenAI 流式碎片）。用 \n\n 拼碎片会出现
     * 「一句话/思考被劈成两段」的假空行，所以按会话模式决定。
     */
    _deltaGlue: '\n\n',
    /** 已揭示到第几个字符（匀速揭示，避免整段突然弹出） */
    streamShown: 0,
    /** 终帧是否已到（到了以后揭示完就落为正式消息） */
    streamDone: false,
    /** 揭示定时器 */
    _streamTimer: null,
  }),

  getters: {
    /** 当前会话对象 */
    current(state) {
      return state.sessions.find((s) => s.id === state.currentId) || null
    },
    /** 当前会话的待发消息队列 */
    currentQueue(state) {
      return state.currentId ? state.queuedBySession[state.currentId] || [] : []
    },
    /** 当前应显示的流式正文（已揭示部分） */
    streamDisplay(state) {
      return state.streamText.slice(0, state.streamShown)
    },
    /** 当前会话运行模式（agent=深度推演默认，direct=直接问答）；未建会话时读取欢迎页预选模式 */
    currentMode(state) {
      if (!state.currentId) return state.pendingMode === 'direct' ? 'direct' : 'agent'
      const s = state.sessions.find((x) => x.id === state.currentId)
      return s?.mode === 'direct' ? 'direct' : 'agent'
    },
    /** 当前会话是否注入个人复盘校准卡 */
    currentUseCalibration(state) {
      if (!state.currentId) return Boolean(state.pendingUseCalibration)
      const s = state.sessions.find((x) => x.id === state.currentId)
      return Boolean(s?.use_calibration)
    },
    /** 当前已直挂（或待新建会话绑定）的材料 ID 列表 */
    attachedMaterialIds(state) {
      if (!state.currentId) return state.pendingMaterialIds
      return state.sessionMaterials.map((m) => m.id)
    },
    /** 已置顶的活跃会话（按置顶时间倒序） */
    pinnedSessions(state) {
      return state.sessions
        .filter((s) => !s.archived && s.status !== 'archived' && s.pinned)
        .sort((a, b) => (b.pinned_at || 0) - (a.pinned_at || 0) || (b.updated_at || 0) - (a.updated_at || 0))
    },
    /** 已归档会话（按最近活跃倒序） */
    archivedSessions(state) {
      return state.sessions
        .filter((s) => Boolean(s.archived || s.status === 'archived'))
        .sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0))
    },
    /** 活跃且未置顶会话按天分组 [{label, items}]：今天/昨天/具体日期 */
    groupedSessions(state) {
      const day = 86400
      const todayStart = new Date().setHours(0, 0, 0, 0) / 1000
      const groups = new Map()
      for (const s of state.sessions) {
        if (s.archived || s.status === 'archived' || s.pinned) continue
        const label =
          s.updated_at >= todayStart
            ? '今天'
            : s.updated_at >= todayStart - day
              ? '昨天'
              : new Date(s.updated_at * 1000).toLocaleDateString('zh-CN', {
                  month: 'long',
                  day: 'numeric',
                })
        if (!groups.has(label)) groups.set(label, [])
        groups.get(label).push(s)
      }
      return [...groups.entries()].map(([label, items]) => ({ label, items }))
    },
  },

  actions: {
    /** 拉取会话列表；失败时把 ApiError 交给 ErrorNotice 展示（结论 + 处置）。 */
    async loadSessions() {
      try {
        this.sessions = await api.get(API)
        this.listError = ''
        this.listErrorDetail = null
      } catch (e) {
        this._setListError(e, '会话列表加载失败')
      }
    },

    /** 设置欢迎页（未建会话时）的预选推演模式。 */
    setPendingMode(mode) {
      this.pendingMode = mode === 'direct' ? 'direct' : 'agent'
    },

    /** 拉取已启用 Skill、Agent 角色及默认绑定配置。 */
    async loadWorkshopAssets(force = false) {
      if (this.assetsLoaded && !force) return
      try {
        const [skills, agents, routing] = await Promise.all([
          api.get('/api/workshop/skills'),
          api.get('/api/workshop/agents'),
          api.get('/api/workshop/routing'),
        ])
        this.skills = Array.isArray(skills) ? skills : []
        this.agents = Array.isArray(agents) ? agents : []
        this.routing = routing || null
        this.assetsLoaded = true
        // 若当前选中项已被停用或删除，自动清理
        if (this.selectedSkillKey) {
          const hit = this.skills.find((s) => s.key === this.selectedSkillKey && s.enabled !== false)
          if (!hit) this.selectedSkillKey = ''
        }
        if (this.selectedAgentKey) {
          const hit = this.agents.find((a) => a.key === this.selectedAgentKey && a.enabled !== false)
          if (!hit) this.selectedAgentKey = ''
        }
      } catch (e) {
        // 加载失败不阻塞聊天主流程
      }
    },

    setSelectedSkill(key) {
      this.selectedSkillKey = String(key || '').trim()
    },

    setSelectedAgent(key) {
      this.selectedAgentKey = String(key || '').trim()
    },

    clearAssetSelection() {
      this.selectedSkillKey = ''
      this.selectedAgentKey = ''
    },

    /** 新建推演会话并选中（默认 mode=agent 深度推演）。 */
    async createSession(opts = {}) {
      const reqMode = (opts?.mode ?? this.pendingMode ?? 'agent') === 'direct' ? 'direct' : 'agent'
      let session
      try {
        session = await api.post(API, { title: '', mode: reqMode })
        this.listError = ''
        this.listErrorDetail = null
      } catch (e) {
        this._setListError(e, '新建会话失败')
        return
      }
      this.pendingMode = 'agent'
      if (!opts?.keepSelection) {
        this.clearAssetSelection()
      }
      const pendingMats = [...this.pendingMaterialIds]
      const pendingCal = Boolean(this.pendingUseCalibration)
      if (pendingCal) session.use_calibration = true
      this.sessions.unshift(session)
      await this.selectSession(session.id)
      // 若在欢迎页预选了直挂材料或校准卡开关，建会话后自动同步到后端
      if (pendingMats.length) {
        this.pendingMaterialIds = []
        await this.setSessionMaterials(pendingMats)
      }
      if (pendingCal) {
        this.pendingUseCalibration = false
        await this.setUseCalibration(true)
      }
    },

    /** 选中会话：切离旧流（如有），加载历史快照；若目标会话仍在后台运行则自动重挂实时流。 */
    async selectSession(id) {
      // 重复点击「正在运行的当前会话」：不得重载历史——那会清空实时事件卡，
      // 而事件素材已归入即将落地的助手消息（已复现）。直接忽略即可。
      if (this.currentId === id && this._streamSessionId === id && this.running) return
      if (this._streamSessionId !== null && this._streamSessionId !== id) {
        // 切离进行中的会话：先在侧栏保留该会话的后台「推演中」标记，再中止本地消费；
        // 引擎不受影响，跑完照常落库，切回时以 /stream 或历史快照完整恢复。
        this._markSessionRunning(this._streamSessionId, true)
        this._runToken += 1
        this._aborter?.abort()
        this._aborter = null
        this.running = false
        this._lastSeq = 0
        this._streamSessionId = null
      }
      this._resetStream() // 切会话丢弃未揭示完的流式正文
      this.currentId = id
      this.error = ''
      this.errorDetail = null
      this.packs = []
      this.packsError = ''
      this.packsErrorDetail = null
      this.sessionMaterials = []
      this.materialsError = ''
      this.materialsErrorDetail = null
      this.sessionCredits = null
      const selectToken = ++this._selectToken
      // 记录在途历史请求：send 会等它落地后再追加，避免迟到的历史快照覆盖新消息
      const pending = this._loadMessages(id, () => this._selectToken === selectToken)
      this._historyPromise = pending
      // 会话运行态详情、已挂数据包、直挂材料与会话点数明细并行拉取
      const detailPending = this._loadSessionDetail(id, () => this._selectToken === selectToken)
      const packsPending = this._loadPacks(id, () => this._selectToken === selectToken)
      this._packsPromise = packsPending
      const matsPending = this._loadSessionMaterials(id, () => this._selectToken === selectToken)
      const creditsPending = this._loadSessionCredits(id, () => this._selectToken === selectToken)
      try {
        const [, detail] = await Promise.all([pending, detailPending, packsPending, matsPending, creditsPending])
        if (this._selectToken !== selectToken || this.currentId !== id) return
        if (detail?.running) {
          this._attachRunningStream(id, {
            startedAt: detail.run_started_at,
            mode: detail.mode,
            selectToken,
          })
        } else if (detail) {
          this._markSessionRunning(id, false)
        }
      } finally {
        if (this._historyPromise === pending) this._historyPromise = null
        if (this._packsPromise === packsPending) this._packsPromise = null
      }
    },

    /** 局部更新内存中某个会话的后台运行标记。 */
    _markSessionRunning(sessionId, running) {
      const target = this.sessions.find((s) => s.id === sessionId)
      if (target) target.running = Boolean(running)
    },

    /** 拉取单个会话元信息与运行态（失败静默返回 null，不阻塞历史加载）。 */
    async _loadSessionDetail(sessionId, stillValid) {
      try {
        const detail = await api.get(`${API}/${sessionId}`)
        if (!stillValid() || !detail || typeof detail !== 'object') return null
        const idx = this.sessions.findIndex((s) => s.id === sessionId)
        if (idx >= 0) {
          this.sessions.splice(idx, 1, { ...this.sessions[idx], ...detail })
        }
        return detail
      } catch {
        return null
      }
    },

    /** 切回正在后台推演的会话时，从 seq=0 重挂实时事件流并在收尾后正常落库对齐。 */
    _attachRunningStream(sessionId, { startedAt = null, mode = '', selectToken = 0 } = {}) {
      if (this._selectToken !== selectToken || this.currentId !== sessionId) return
      if (this.running && this._streamSessionId === sessionId) return
      const token = ++this._runToken
      this._streamSessionId = sessionId
      this._markSessionRunning(sessionId, true)
      this.error = ''
      this.errorDetail = null
      this.running = true
      this.runStartedAt = startedAt ? Number(startedAt) * 1000 : Date.now()
      this.liveEvents = []
      this._resetStream()
      this._lastSeq = 0
      this._gotEvents = false
      this._gotTerminal = false
      this._consumedSeqs = new Set()
      this._aborter = new AbortController()
      const effMode = mode || this.currentMode
      this._deltaGlue = effMode === 'direct' ? '' : '\n\n'
      let hadError = false

      this._consume(
        () =>
          getSse(
            `${API}/${sessionId}/stream?last_seq=0`,
            (seq, payload) => this._onEvent(seq, payload, token),
            this._aborter.signal,
          ),
        sessionId,
        token,
        { firstIsPost: false },
      )
        .catch((e) => {
          if (this._runToken !== token) return
          if (e?.name !== 'AbortError') {
            hadError = true
            this._setError(e, '重连实时推演流失败')
          }
        })
        .finally(() => {
          if (this._runToken !== token) return
          this.running = false
          this._aborter = null
          this._streamSessionId = null
          this._markSessionRunning(sessionId, false)
          const hasQueued = (this.queuedBySession[sessionId] || []).length > 0
          const canAutoDrain = !hadError && !this.error && hasQueued && this.currentId === sessionId
          if (this.streamText && (!this.streamDone || canAutoDrain)) {
            this.streamDone = true
            if (canAutoDrain) {
              this.streamShown = this.streamText.length
              this._finalizeStream()
            } else {
              this._flushStream()
            }
          } else if (!this.streamText) {
            this.liveEvents = []
            this.reasoningText = ''
          }
          if (canAutoDrain) {
            queueMicrotask(() => this._drainNextQueued(sessionId))
          }
        })
    },

    /** 预填输入草稿（工坊「使用 Prompt」/材料「开始研究」入口共用）。 */
    setDraft(text) {
      this.draft = text || ''
    },

    /** 局部更新会话元信息（重命名 / 置顶 / 归档）；失败时在侧栏提示并保持原状。 */
    async updateSession(id, patch) {
      let updated
      try {
        updated = await api.patch(`${API}/${id}`, patch)
        this.listError = ''
        this.listErrorDetail = null
      } catch (e) {
        this._setListError(e, '更新会话失败')
        return null
      }
      if (updated && typeof updated === 'object') {
        const idx = this.sessions.findIndex((s) => s.id === id)
        if (idx >= 0) {
          this.sessions.splice(idx, 1, { ...this.sessions[idx], ...updated })
        }
      }
      return updated
    },

    /** 修改会话名称（裁剪首尾空白，空串直接忽略）。 */
    async renameSession(id, title) {
      const clean = String(title ?? '').trim()
      if (!clean) return null
      return this.updateSession(id, { title: clean })
    },

    /** 切换会话置顶状态（置顶已归档会话时后端自动恢复为活跃）。 */
    async togglePinSession(id) {
      const target = this.sessions.find((s) => s.id === id)
      if (!target) return null
      return this.updateSession(id, { pinned: !target.pinned })
    },

    /** 切换会话归档状态（归档时后端自动取消置顶）。 */
    async toggleArchiveSession(id) {
      const target = this.sessions.find((s) => s.id === id)
      if (!target) return null
      const nextArchived = !(target.archived || target.status === 'archived')
      return this.updateSession(id, { archived: nextArchived })
    },

    /** 删除会话；删除当前会话时清空选中。服务端失败时不改本地列表。 */
    async deleteSession(id) {
      try {
        await api.del(`${API}/${id}`)
        this.listError = ''
        this.listErrorDetail = null
      } catch (e) {
        this._setListError(e, '删除会话失败')
        return
      }
      this.sessions = this.sessions.filter((s) => s.id !== id)
      delete this.queuedBySession[id]
      // 作废一切与该会话相关的在途异步：否则运行态/流控制器留着，迟到的历史
      // 响应还会把已删会话的消息重新填回界面（已复现）。
      this._selectToken += 1
      if (this._streamSessionId === id) {
        this._runToken += 1
        this._aborter?.abort()
        this._aborter = null
        this._streamSessionId = null
        this.running = false
        this._lastSeq = 0
        this.liveEvents = []
        this._resetStream()
      }
      if (this.currentId === id) {
        this.currentId = null
        this.messages = []
        this.messagesSessionId = null
        this.liveEvents = []
        this.packs = []
        this.sessionMaterials = []
        this.sessionCredits = null
      }
    },

    /**
     * 发送消息并消费事件流；网络中断自动续传（最多 3 次）。
     * @param {string} content 用户输入
     * @param {{template?: string, fixture_id?: string}} [opts]
     *   template=报告模板 key（菜单发起时带）；fixture_id=指定比赛（候选点选/重发时带）
     * @returns {Promise<boolean>} 是否已受理。false=被拒（忙/校验失败/后端异常），
     *   调用方应保留草稿；乐观插入的用户消息在「服务端未落库」时回滚。
     */
    async send(content, opts = {}) {
      const text = (content || '').trim()
      if (this.running || !this.currentId || !text) return false
      // 历史快照还在路上时先等它落地：否则用户提问会被迟到的历史覆盖
      // （已复现：新消息形成两条后被旧快照替换成一条旧消息）
      if (this._historyPromise) {
        try {
          await this._historyPromise
        } catch (e) { /* 历史失败不影响继续提问（下方仍会走发送） */ }
        this._historyPromise = null
      }
      const sessionId = this.currentId
      if (!sessionId) return false
      if (this.messagesSessionId !== sessionId) {
        // 显示中的消息其实属于别的会话（历史未回或加载失败）：清掉，
        // 免得把新消息混进另一个会话的视图里
        this.messages = []
        this.messagesSessionId = sessionId
      }
      const token = ++this._runToken
      this._streamSessionId = sessionId
      this._markSessionRunning(sessionId, true)
      const targetSession = this.sessions.find((s) => s.id === sessionId)
      if (targetSession && (targetSession.archived || targetSession.status === 'archived')) {
        targetSession.archived = false
        targetSession.status = 'active'
      }
      this.error = ''
      this.errorDetail = null
      this.running = true
      this.runStartedAt = Date.now() // 秒表基准
      this.liveEvents = []
      this._resetStream()
      this._lastSeq = 0
      this._gotEvents = false
      this._gotTerminal = false
      this._consumedSeqs = new Set()
      this._aborter = new AbortController()
      // 记下本轮请求参数：候选卡片点选后要「以上一条用户消息重新请求」，模板也要沿用
      this._lastUserContent = text
      const useSkill = opts.skill_key !== undefined ? opts.skill_key : this.selectedSkillKey
      const useAgent = opts.agent_key !== undefined ? opts.agent_key : this.selectedAgentKey
      this._lastRequestOpts = {
        template: opts.template || '',
        fixture_id: opts.fixture_id || '',
        skill_key: useSkill || '',
        agent_key: useAgent || '',
      }
      // 直连模式按碎片刻拼接，引擎模式按块拼接（见 _deltaGlue 说明）
      this._deltaGlue = this.currentMode === 'agent' ? '\n\n' : ''
      const body = { content: text }
      if (opts.template) body.template = opts.template
      if (opts.fixture_id) body.fixture_id = opts.fixture_id
      if (useSkill) body.skill_key = useSkill
      if (useAgent) body.agent_key = useAgent
      if (Array.isArray(opts.material_ids)) {
        body.material_ids = opts.material_ids
      } else if (this.sessionMaterials.length) {
        body.material_ids = this.sessionMaterials.map((m) => m.id)
      }
      body.use_calibration = opts.use_calibration !== undefined
        ? Boolean(opts.use_calibration)
        : this.currentUseCalibration
      const tmpId = `tmp-${Date.now()}`
      // 乐观插入用户消息（服务端落库成功后由流式流程继续；被拒则回滚）
      this.messages.push({
        id: tmpId,
        role: 'user',
        content: text,
        events: [],
        created_at: Math.floor(Date.now() / 1000),
      })
      let accepted = true
      let hadError = false
      try {
        await this._consume(
          () =>
            postSse(
              `${API}/${sessionId}/messages`,
              body,
              (seq, payload) => this._onEvent(seq, payload, token),
              this._aborter.signal,
            ),
          sessionId,
          token,
          { firstIsPost: true },
        )
      } catch (e) {
        // 本轮已被新运行/停止接管：catch 一概静默，不得污染新运行的错误或消息
        if (this._runToken !== token) return false
        accepted = false
        if (e.name !== 'AbortError') {
          hadError = true
          this._setError(e, '发送失败')
          // 服务端未受理（忙 409 / 校验 422 / 后端异常）且没有任何事件到达：
          // 用户消息未落库，回滚乐观消息，避免刷新后「凭空多一条没跑过的提问」
          if (!this._gotEvents) {
            this.messages = this.messages.filter((m) => m.id !== tmpId)
          }
          // 菜单模板需要数据包但会话没挂：后端在建流前就返回 409 REPORT_PACK_REQUIRED。
          // 这里立刻弹出选比赛，选完自动重发这条消息（用户不必重打一遍）。
          if (e.type === 'REPORT_PACK_REQUIRED') {
            this.picker = {
              open: true,
              template: null,
              resend: {
                content: text,
                template: opts.template || '',
                skill_key: useSkill || '',
                agent_key: useAgent || '',
              },
            }
          }
        }
      } finally {
        // 只有当前令牌的运行才能收尾：切换会话/新运行已接管时不得覆盖状态
        if (this._runToken === token) {
          this.running = false
          this._aborter = null
          this._streamSessionId = null
          this._markSessionRunning(sessionId, false)
          const hasQueued = (this.queuedBySession[sessionId] || []).length > 0
          const canAutoDrain = !hadError && !this.error && hasQueued && this.currentId === sessionId
          // 没收到终帧就结束了（异常/被拒）：已到的部分正文收尾显示；若无正文则清空残留实时事件卡
          if (this.streamText && (!this.streamDone || canAutoDrain)) {
            this.streamDone = true
            if (canAutoDrain) {
              this.streamShown = this.streamText.length
              this._finalizeStream()
            } else {
              this._flushStream()
            }
          } else if (!this.streamText) {
            this.liveEvents = []
            this.reasoningText = ''
          }
          if (canAutoDrain) {
            queueMicrotask(() => this._drainNextQueued(sessionId))
          }
        }
      }
      return accepted
    },

    /**
     * 将一条内容排入指定会话的待发队列，待当前轮次正常完成后按序发送。
     * @param {string} content 待发文本
     * @param {number|null} [sessionId] 归属会话 ID
     * @returns {boolean} 是否成功入队
     */
    enqueueMessage(content, sessionId = this.currentId) {
      const text = String(content || '').trim()
      if (!text || !sessionId) return false
      const list = this.queuedBySession[sessionId] ? [...this.queuedBySession[sessionId]] : []
      list.push({
        id: `q-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        content: text,
        created_at: Math.floor(Date.now() / 1000),
      })
      this.queuedBySession[sessionId] = list
      return true
    },

    /** 从待发队列移除指定条目（清理空列表键）。 */
    removeQueuedMessage(qid, sessionId = this.currentId) {
      if (!sessionId || !this.queuedBySession[sessionId]) return
      const next = this.queuedBySession[sessionId].filter((item) => item.id !== qid)
      if (next.length) this.queuedBySession[sessionId] = next
      else delete this.queuedBySession[sessionId]
    },

    /** 将待发条目弹回草稿框继续编辑。 */
    popQueuedToDraft(qid, sessionId = this.currentId) {
      if (!sessionId || !this.queuedBySession[sessionId]) return
      const target = this.queuedBySession[sessionId].find((item) => item.id === qid)
      if (!target) return
      this.removeQueuedMessage(qid, sessionId)
      const cur = (this.draft || '').trim()
      this.draft = cur ? `${cur}\n${target.content}` : target.content
    },

    /**
     * 运行中途插入补充指令：agent 模式走 /inject 原生注入当前回合，
     * 若本轮刚好结束（SESSION_NO_ACTIVE_RUN）则平滑退化为普通 send()；direct 模式转入待发队列。
     * @param {string} content 补充文本
     * @returns {Promise<{ok: boolean, injected?: boolean, queued?: boolean, fallback?: boolean}>}
     */
    async injectMessage(content) {
      const text = String(content || '').trim()
      const sid = this.currentId
      if (!text || !sid || this.injecting) return { ok: false }
      if (!this.running) {
        const ok = await this.send(text)
        return { ok, fallback: true }
      }
      if (this.currentMode === 'direct') {
        this.enqueueMessage(text, sid)
        return { ok: true, queued: true }
      }
      this.injecting = true
      this.error = ''
      this.errorDetail = null
      try {
        const data = await api.post(`${API}/${sid}/inject`, { content: text })
        if (this.currentId === sid && data?.message_id && !this.messages.some((m) => m.id === data.message_id)) {
          this.messages.push({
            id: data.message_id,
            role: 'user',
            content: data.content || text,
            events: [],
            created_at: data.created_at || Math.floor(Date.now() / 1000),
          })
        }
        return { ok: true, injected: true }
      } catch (e) {
        if (e?.type === 'SESSION_NO_ACTIVE_RUN') {
          if (!this.running) {
            const ok = await this.send(text)
            return { ok, fallback: true }
          }
          this.enqueueMessage(text, sid)
          return { ok: true, queued: true }
        }
        if (e?.type === 'SESSION_INJECT_UNSUPPORTED') {
          this.enqueueMessage(text, sid)
          return { ok: true, queued: true }
        }
        this._setError(e, '中途插话失败')
        return { ok: false }
      } finally {
        this.injecting = false
      }
    },

    /** 立即处理队列中某一条：agent 运行中直接插话；direct 运行中先停止本轮再发送；空闲直接发送。 */
    async sendQueuedNow(qid) {
      const sid = this.currentId
      if (!sid) return false
      const list = this.queuedBySession[sid] || []
      const item = list.find((x) => x.id === qid)
      if (!item) return false
      this.removeQueuedMessage(qid, sid)
      if (!this.running) {
        return this.send(item.content)
      }
      if (this.currentMode === 'agent') {
        const res = await this.injectMessage(item.content)
        if (!res?.ok) {
          this.queuedBySession[sid] = [item, ...(this.queuedBySession[sid] || [])]
          return false
        }
        return true
      }
      await this.stop()
      return this.send(item.content)
    },

    /** 本轮正常结束后，从指定会话队列取出第一条自动发出。 */
    _drainNextQueued(sessionId) {
      if (!sessionId || this.currentId !== sessionId || this.running) return
      const list = this.queuedBySession[sessionId]
      if (!Array.isArray(list) || !list.length) return
      const [next, ...rest] = list
      if (rest.length) this.queuedBySession[sessionId] = rest
      else delete this.queuedBySession[sessionId]
      if (next?.content) {
        this.send(next.content)
      }
    },

    /** 启动揭示定时器：匀速把 streamText 揭示出来，积压越多揭示越快。 */
    _ensureStreamTicker() {
      if (this._streamTimer) return
      this._streamTimer = setInterval(() => {
        const pending = this.streamText.length - this.streamShown
        if (pending > 0) {
          // 追赶式：至少 4 字/帧，积压 400 字时约 20 字/帧，保证不长时间落后于真实到达
          this.streamShown = Math.min(
            this.streamText.length,
            this.streamShown + Math.max(4, Math.ceil(pending / 20)),
          )
          return
        }
        if (this.streamDone) this._finalizeStream()
      }, 60)
    },

    /** 揭示完毕：把握到/已显示的正文落为正式助手消息（此后刷新与落库一致）。 */
    _finalizeStream() {
      clearInterval(this._streamTimer)
      this._streamTimer = null
      const text = this.streamText
      const events = [...this.liveEvents]
      // 思考过程随消息保存：历史里才能折叠回看（服务端通常已带 reasoning 事件）
      if (this.reasoningText.trim() && !events.some((e) => e.type === 'reasoning')) {
        events.push({ type: 'reasoning', data: { text: this.reasoningText } })
      }
      const prev = this.messages[this.messages.length - 1]
      const alreadyPersisted = Boolean(
        prev
        && prev.role === 'assistant'
        && !isTempMessageId(prev.id)
        && String(prev.content || '').trim() === text.trim(),
      )
      if (!alreadyPersisted && text.trim()) {
        this.messages.push({
          id: `tmp-a-${Date.now()}`,
          role: 'assistant',
          content: text,
          events,
          created_at: Math.floor(Date.now() / 1000),
        })
        this._refreshSessionList()
      } else if (!alreadyPersisted && events.some((e) => REPORT_CARD_EVENTS.has(e.type))) {
        // 直连通路偶有「只回候选/只挂包不写正文」的一轮（如候选澄清）：这类过程卡
        // 本身就是结果，不能随 liveEvents 一起丢掉，否则用户点完什么也看不到。
        this.messages.push({
          id: `tmp-a-${Date.now()}`,
          role: 'assistant',
          content: '',
          events,
          created_at: Math.floor(Date.now() / 1000),
        })
      } else if (alreadyPersisted) {
        this._refreshSessionList()
      }
      this.streamText = ''
      this.streamShown = 0
      this.streamDone = false
      this.reasoningText = ''
      this.liveEvents = []
      // 落库 id 对齐：流式落地的是临时 id，冻结判断与后续按 id 定位都要真实 message_id。
      // 后台补齐即可（失败静默），用户点按钮前通常已完成，点按时还会再兜一次。
      const owner = this.messagesSessionId
      if (owner != null && this.currentId === owner) {
        this._syncMessageIds(owner)
        this.loadSessionCredits(owner)
        useAppStore().refreshMetrics().catch(() => {})
      }
    },

    /** 立即揭示剩余文本（停止/出错时收尾，避免用户看着半截光标卡住）。 */
    _flushStream() {
      this.streamShown = this.streamText.length
      if (this.streamText) this._ensureStreamTicker()
    },

    /** 放弃流式态（切换会话/删除会话时）。 */
    _resetStream() {
      clearInterval(this._streamTimer)
      this._streamTimer = null
      this.streamText = ''
      this.streamShown = 0
      this.streamDone = false
      this.reasoningText = ''
    },

    /**
     * 消费 SSE 流（含断线续传重试）。重连地址绑定发起时的会话，
     * 不取实时 currentId，避免会话切换后续传打到别的会话。
     * @param {() => Promise<void>} first 首次连接函数
     * @param {number} sessionId 本轮运行归属会话
     * @param {number} token 本轮运行令牌（重连回调绑定它，不取动态值）
     * @param {{firstIsPost?: boolean}} [opts] 首连是否为 POST（409 语义不同）
     */
    async _consume(first, sessionId, token, { firstIsPost = false } = {}) {
      let attempt = 0
      let connect = first
      for (;;) {
        try {
          await connect()
          // 流「正常结束」未必真的跑完：代理提前关流也会正常 EOF。
          // 没见到 text/error 终帧就按断线处理，走续传兜底。
          if (this._gotTerminal) return
          throw new Error('连接提前中断')
        } catch (e) {
          if (e.name === 'AbortError') throw e
          // 本轮已被新运行/停止接管：旧流不再续传、不再报错（send catch 同样静默）
          if (this._runToken !== token) throw e
          // 网络不可达（后端未启动/断网）：重连同样连不上，直接如实报告，
          // 不让用户等三轮重试后才看到一句含糊的「重连失败」
          if (e.type === 'NETWORK_ERROR') throw e
          // 首次 POST 就被拒（409 忙 / 422 校验 / 5xx 异常）：服务端未受理，
          // 不属于断线，任何续传都没有意义——直接抛给 send 报错并保留草稿。
          // 此前仅识别 409，422/500 会被错误地转入续传并被 GET409 误判成功（复验反例）。
          if (firstIsPost && attempt === 0 && e.status) {
            if (e.status === 409) e.message = '该会话正在运行中，请等待完成或先停止'
            throw e
          }
          // 续传 GET 409 = 运行已在断线期间结束：结果已落库，回退历史快照
          if (e.status === 409) {
            const ok = await this._loadMessages(sessionId, () => this._runToken === token)
            if (!ok) {
              // 历史读取失败不能谎称完成：抛错让 send 报错，运行态正常收尾
              throw new ApiError({
                status: 0,
                type: 'HISTORY_UNAVAILABLE',
                msg: '运行已在断线期间结束，但历史消息读取失败，界面暂时看不到本轮结果。',
                fix: `重新点击该会话（GET ${API}/${sessionId}/messages）重新加载历史；结果已落库，不会丢。`,
                retryable: true,
                method: 'GET',
                path: `${API}/${sessionId}/messages`,
              })
            }
            if (this._runToken === token) this._gotTerminal = true
            return
          }
          attempt += 1
          if (attempt > 3) {
            throw new ApiError({
              status: 0,
              type: 'STREAM_INTERRUPTED',
              msg: '推演事件流连续中断且自动续传失败，本轮结果可能未完整回传。',
              fix:
                '确认后端 http://127.0.0.1:8620 仍在运行、页面与后端之间没有代理超时；' +
                '然后重新进入该会话查看已落库消息（引擎通常仍在后端继续运行并落库）。',
              aiNote: 'SSE 流在中途断开后按 last_seq 续传 3 次仍未拿到终帧，常见原因是代理超时或后端进程重启。',
              retryable: true,
              method: 'GET',
              path: `${API}/${sessionId}/stream`,
            })
          }
          // 断线续传：从已消费位点重放
          const lastSeq = this._lastSeq
          const signal = this._aborter?.signal
          connect = () =>
            getSse(
              `${API}/${sessionId}/stream?last_seq=${lastSeq}`,
              (seq, payload) => this._onEvent(seq, payload, token),
              signal,
            )
        }
      }
    },

    /**
     * 拉取历史消息快照（选中会话与 409 回退共用）。
     * @param {number} sessionId 会话 id
     * @param {() => boolean} stillValid 守卫：返回 false 时丢弃响应（已被更新的选中/运行取代）
     * @returns {Promise<boolean>} 是否成功取到历史；失败时不清空已有消息（复验反例3）
     */
    async _loadMessages(sessionId, stillValid) {
      try {
        const data = await api.get(`${API}/${sessionId}/messages`)
        if (!stillValid()) return true // 已被更新的选中/运行取代：不写入（视为成功）
        this.messages = Array.isArray(data) ? data : []
        this.messagesSessionId = sessionId
        this.liveEvents = []
        return true
      } catch (e) {
        // 失败保留现有消息不动——清空会让用户误以为记录丢失
        if (stillValid()) this._setError(e, '会话消息加载失败')
        return false
      }
    },

    // -----------------------------------------------------------------------
    // 报告直出：报告模板 / 已挂数据包 / 会话模式 / 选比赛弹窗
    // -----------------------------------------------------------------------

    /**
     * 读取报告模板清单（GET /api/report/templates）。
     *
     * 后端兼容契约：data.menu 固定为 4 个内置预设项（prematch/intel/postmatch/plain），
     * 用户自建与已启用插件挂载的报告模板都在 data.templates 中。这里保留 menu 4 项顺序，
     * 并把 templates 中未被 menu 覆盖的自建/插件模板去重规范化合并进 this.templates。
     * 只拉一次（force=true 才重拉）；失败保留已有清单并记录错误，
     * 由分析菜单面板内的 ErrorNotice 如实提示，不静默留空。
     * @param {boolean} [force] 是否强制重新拉取
     * @returns {Promise<Array>} 模板列表
     */
    async loadTemplates(force = false) {
      if (!force && this.templates.length) return this.templates
      try {
        const data = await api.get('/api/report/templates')
        if (Array.isArray(data)) {
          const seen = new Set()
          const merged = []
          for (const row of data) {
            const item = normalizeReportTemplate(row)
            if (!item || seen.has(item.key)) continue
            seen.add(item.key)
            merged.push(item)
          }
          this.templates = merged
        } else {
          const menuRows = Array.isArray(data?.menu) ? data.menu : []
          const tplRows = Array.isArray(data?.templates) ? data.templates : []
          const tplByKey = new Map()
          for (const row of tplRows) {
            const key = String(row?.key || '').trim()
            if (key && !tplByKey.has(key)) tplByKey.set(key, row)
          }
          const seen = new Set()
          const merged = []
          // 1. 保留 data.menu 预设 4 项顺序与展示，同时合入 templates 里的来源/插件元信息
          for (const entry of menuRows) {
            const key = String(entry?.key || '').trim()
            if (!key || seen.has(key)) continue
            const detail = tplByKey.get(key)
            const item = normalizeReportTemplate({ ...(detail || {}), ...entry }, { isPreset: true })
            if (!item) continue
            seen.add(key)
            merged.push(item)
          }
          // 2. 合入未被 menu 覆盖的用户自建/插件/扩展模板（按 key 去重）
          for (const row of tplRows) {
            const key = String(row?.key || '').trim()
            if (!key || seen.has(key)) continue
            const item = normalizeReportTemplate(row, { isPreset: false })
            if (!item) continue
            seen.add(key)
            merged.push(item)
          }
          this.templates = merged
        }
        this.templatesError = ''
        this.templatesErrorDetail = null
      } catch (e) {
        this.templatesError = e?.msg || '报告模板加载失败'
        this.templatesErrorDetail = e?.type ? e : null
      }
      return this.templates
    },

    /**
     * 切换会话运行模式（PUT /api/sessions/{id}/mode）。
     *
     * 乐观更新 + 失败回滚：开关是即时反馈控件，等待往返才动会显得点不动；
     * 后端拒绝时必须回滚到旧值并把失败原因交给 ErrorNotice。
     * @param {'direct'|'agent'} mode 目标模式
     * @returns {Promise<boolean>} 是否切换成功
     */
    async setMode(mode) {
      const id = this.currentId
      if (!id || this.modeSaving) return false
      const next = mode === 'direct' ? 'direct' : 'agent'
      const session = this.sessions.find((s) => s.id === id)
      const prev = session?.mode === 'direct' ? 'direct' : 'agent'
      if (prev === next) return true
      this.modeSaving = true
      this.error = ''
      this.errorDetail = null
      if (session) session.mode = next
      try {
        const data = await api.put(`${API}/${id}/mode`, { mode: next })
        const applied = data?.mode === 'agent' || data?.mode === 'direct' ? data.mode : next
        if (session) session.mode = applied
        return true
      } catch (e) {
        if (session) session.mode = prev
        this._setError(e, '切换推演模式失败')
        return false
      } finally {
        this.modeSaving = false
      }
    },

    /**
     * 拉取可用材料库列表（GET /api/materials），供推演台直挂材料胶囊栏勾选。
     * @returns {Promise<Array>} 材料列表
     */
    async loadAvailableMaterials() {
      try {
        const rows = await api.get('/api/materials')
        this.availableMaterials = Array.isArray(rows) ? rows : []
      } catch {
        // 胶囊栏拉取失败不阻断对话主流程
      }
      return this.availableMaterials
    },

    /**
     * 拉取当前会话直挂的材料列表（GET /api/sessions/{id}/materials）。
     * @param {number} sessionId 会话 id
     * @param {() => boolean} stillValid 竞态守卫
     * @returns {Promise<boolean>}
     */
    async _loadSessionMaterials(sessionId, stillValid) {
      try {
        const rows = await api.get(`${API}/${sessionId}/materials`)
        if (!stillValid()) return true
        this.sessionMaterials = Array.isArray(rows) ? rows : []
        this.materialsError = ''
        this.materialsErrorDetail = null
        return true
      } catch (e) {
        if (stillValid()) {
          this.sessionMaterials = []
          this.materialsError = e?.msg || '会话材料读取失败'
          this.materialsErrorDetail = e?.type ? e : null
        }
        return false
      }
    },

    /**
     * 全量覆盖设置当前会话直挂材料（PUT /api/sessions/{id}/materials）。
     * 无选中会话时先存入 pendingMaterialIds，建会话时自动绑定。
     * @param {number[]} materialIds 材料 ID 列表
     * @returns {Promise<boolean>}
     */
    async setSessionMaterials(materialIds) {
      const cleanIds = [...new Set((materialIds || []).map((x) => Number(x)).filter((x) => Number.isFinite(x) && x > 0))]
      if (!this.currentId) {
        this.pendingMaterialIds = cleanIds
        return true
      }
      if (this.materialsSaving) return false
      this.materialsSaving = true
      this.materialsError = ''
      this.materialsErrorDetail = null
      try {
        const rows = await api.put(`${API}/${this.currentId}/materials`, { material_ids: cleanIds })
        this.sessionMaterials = Array.isArray(rows) ? rows : []
        return true
      } catch (e) {
        this.materialsError = e?.msg || '更新会话材料失败'
        this.materialsErrorDetail = e?.type ? e : null
        return false
      } finally {
        this.materialsSaving = false
      }
    },

    /**
     * 切换某份材料在当前会话的直挂状态。
     * @param {number} materialId 材料 ID
     * @returns {Promise<boolean>}
     */
    async toggleSessionMaterial(materialId) {
      const mid = Number(materialId)
      if (!Number.isFinite(mid) || mid <= 0) return false
      const cur = new Set(this.attachedMaterialIds)
      if (cur.has(mid)) cur.delete(mid)
      else cur.add(mid)
      return this.setSessionMaterials([...cur])
    },

    /**
     * 切换是否注入个人复盘校准卡（PUT /api/sessions/{id}/calibration）。
     * 乐观更新 + 失败回滚。
     * @param {boolean} flag 是否启用校准卡注入
     * @returns {Promise<boolean>}
     */
    async setUseCalibration(flag) {
      const next = Boolean(flag)
      if (!this.currentId) {
        this.pendingUseCalibration = next
        return true
      }
      if (this.calibrationSaving) return false
      const id = this.currentId
      const session = this.sessions.find((s) => s.id === id)
      const prev = Boolean(session?.use_calibration)
      if (prev === next) return true
      this.calibrationSaving = true
      this.error = ''
      this.errorDetail = null
      if (session) session.use_calibration = next
      try {
        const data = await api.put(`${API}/${id}/calibration`, { use_calibration: next })
        const applied = data?.use_calibration !== undefined ? Boolean(data.use_calibration) : next
        if (session) session.use_calibration = applied
        return true
      } catch (e) {
        if (session) session.use_calibration = prev
        this._setError(e, '切换复盘校准卡失败')
        return false
      } finally {
        this.calibrationSaving = false
      }
    },

    /**
     * 从材料情报库「一键带去推演」：直挂材料并按需自动建会话。
     * @param {number[]} materialIds 材料 ID 列表
     * @param {string} [draftText] 可选预填研究简报
     * @returns {Promise<void>}
     */
    async attachMaterialsForChat(materialIds, draftText = '') {
      const cleanIds = [...new Set((materialIds || []).map((x) => Number(x)).filter((x) => Number.isFinite(x) && x > 0))]
      if (draftText) this.setDraft(draftText)
      await this.loadAvailableMaterials()
      if (!this.currentId) {
        this.pendingMaterialIds = cleanIds
        await this.createSession({ mode: 'agent' })
      } else {
        const merged = [...new Set([...this.attachedMaterialIds, ...cleanIds])]
        await this.setSessionMaterials(merged)
        if (!this.running && this.currentMode !== 'agent') {
          await this.setMode('agent')
        }
      }
    },

    /**
     * 拉取当前会话已挂数据包（GET /api/sessions/{id}/packs）。
     * 后端实际返回 `data = {session_id, packs:[{fixture_id,title,source,built_at,created_at,pack,summary}], total}`
     * （约定里写的是裸列表，已按后端实现对齐）；缺失字段数在 `summary.missing_count`。
     * @param {number} sessionId 会话 id
     * @param {() => boolean} stillValid 守卫：返回 false 时丢弃响应（已被更新的选中取代）
     * @returns {Promise<boolean>} 是否成功取到
     */
    async _loadPacks(sessionId, stillValid) {
      try {
        const data = await api.get(`${API}/${sessionId}/packs`)
        if (!stillValid()) return true
        const rows = Array.isArray(data) ? data : data?.packs
        this.packs = (Array.isArray(rows) ? rows : []).map(normalizePack).filter(Boolean)
        this.packsError = ''
        this.packsErrorDetail = null
        return true
      } catch (e) {
        if (stillValid()) {
          this.packs = []
          this.packsError = e?.msg || '已加载数据读取失败'
          this.packsErrorDetail = e?.type ? e : null
        }
        return false
      }
    },

    /**
     * 把一个数据包并入「已加载数据」（pack_loaded 事件与挂包回包共用）。
     * 同一场重复挂载时按 fixture_id 去重覆盖，避免卡片出现两条。
     * @param {object} pack 数据包摘要
     * @returns {void}
     */
    _upsertPack(pack) {
      const item = normalizePack(pack)
      if (!item) return
      const idx = this.packs.findIndex((p) => p.fixture_id === item.fixture_id)
      if (idx >= 0) this.packs.splice(idx, 1, { ...this.packs[idx], ...item })
      else this.packs.push(item)
    },

    /**
     * 给当前会话挂载一场比赛的数据包（POST /api/sessions/{id}/packs）。
     * 后端实际返回 `data = {session_id, pack:{...摘要}, packs_total}`（约定里写的是摘要本身）。
     * 返回值而不是直接抛：选比赛弹窗需要在弹窗内展示失败原因，重试成本低。
     * @param {string} fixtureId 带数据源前缀的比赛 ID（demo:1544371）
     * @returns {Promise<{ok: boolean, pack?: object, error?: any}>}
     */
    async attachPack(fixtureId) {
      const id = this.currentId
      if (!id) return { ok: false, error: { msg: '还没有会话，无法挂载数据' } }
      if (!fixtureId) return { ok: false, error: { msg: '没有指定比赛' } }
      try {
        const data = await api.post(`${API}/${id}/packs`, { fixture_id: fixtureId })
        const pack = normalizePack(data?.pack || data)
        if (pack) this._upsertPack(pack)
        this.packsError = ''
        this.packsErrorDetail = null
        this.loadSessionCredits(id)
        useAppStore().refreshMetrics().catch(() => {})
        return { ok: true, pack }
      } catch (e) {
        return { ok: false, error: e }
      }
    },

    /**
     * 移除已挂数据包（DELETE /api/sessions/{id}/packs/{fixture_id}）。
     * 失败不清本地列表——服务端没删掉就仍算挂着，否则界面与实际不一致。
     * @param {string} fixtureId 带前缀的比赛 ID
     * @returns {Promise<boolean>} 是否成功
     */
    async removePack(fixtureId) {
      const id = this.currentId
      if (!id || !fixtureId) return false
      try {
        await api.del(`${API}/${id}/packs/${encodeURIComponent(fixtureId)}`)
        this.packs = this.packs.filter((p) => p.fixture_id !== fixtureId)
        this.packsError = ''
        this.packsErrorDetail = null
        return true
      } catch (e) {
        this.packsError = e?.msg || '移除数据包失败'
        this.packsErrorDetail = e?.type ? e : null
        return false
      }
    },

    /**
     * 分析菜单：点选一个报告模板。
     *
     * 流程：没有会话先自动新建 → 模板需要数据包而会话未挂则弹「选比赛」→
     * 已挂包则直接以该模板发起直连生成。
     * @param {{key: string, title: string, needs_pack?: boolean}} template 模板
     * @returns {Promise<boolean>} 是否已发起（或已弹出选比赛等待用户挑）
     */
    async requestTemplate(template) {
      if (!template?.key || this.running) return false
      if (!this.currentId) {
        await this.createSession()
        if (!this.currentId) return false // 新建失败：左侧列表已提示原因
      }
      // 已挂数据包仍在路上时先等它落地，否则会把「有包」误判成「没包」再弹一次选比赛
      if (this._packsPromise) {
        try {
          await this._packsPromise
        } catch (e) { /* 读取失败已记在 packsErrorDetail，按未挂处理 */ }
        this._packsPromise = null
      }
      if (template.needs_pack && !this.packs.length) {
        this.picker = { open: true, template, resend: null }
        return true
      }
      return this._sendMenuMessage(template)
    },

    /**
     * 以模板发起回复（菜单文案：`（菜单）赛前分析：主队 vs 客队`）。
     * @param {{key: string, title: string}} template 模板
     * @returns {Promise<boolean>} 是否受理
     */
    async _sendMenuMessage(template) {
      const pack = this.packs[0]
      const name = template.title || template.key
      const content = pack?.title ? `（菜单）${name}：${pack.title}` : `（菜单）${name}`
      return this.send(content, { template: template.key })
    },

    /** 关闭选比赛弹窗（用户取消）。 */
    closePicker() {
      this.picker = { open: false, template: null, resend: null }
    },

    /**
     * 选比赛弹窗里选定一场：挂包 → 关弹窗 → 继续原动作。
     * 原动作有两种：菜单触发（发该模板）与 409 补救（重发上一条用户消息，带 fixture_id）。
     * @param {object} fixture 赛程行（含带前缀 fixture_id）
     * @returns {Promise<{ok: boolean, pack?: object, error?: any}>}
     */
    async pickerPicked(fixture) {
      const pending = { ...this.picker }
      const res = await this.attachPack(fixture?.fixture_id)
      if (!res.ok) return res
      this.closePicker()
      if (pending.template) {
        return { ok: await this._sendMenuMessage(pending.template), pack: res.pack }
      }
      if (pending.resend) {
        const ok = await this.send(pending.resend.content, {
          fixture_id: fixture.fixture_id,
          template: pending.resend.template || undefined,
          skill_key: pending.resend.skill_key || undefined,
          agent_key: pending.resend.agent_key || undefined,
        })
        return { ok, pack: res.pack }
      }
      return { ok: true, pack: res.pack }
    },

    /**
     * 解析最近一条用户提问正文（优先内存缓存，刷新后回溯当前消息列表）。
     * @returns {string} 最近一条用户提问
     */
    _resolveLastUserContent() {
      const cached = (this._lastUserContent || '').trim()
      if (cached) return cached
      for (let i = this.messages.length - 1; i >= 0; i -= 1) {
        const m = this.messages[i]
        if (m?.role === 'user' && String(m.content || '').trim()) {
          return String(m.content).trim()
        }
      }
      return ''
    },

    /**
     * 未挂包回答下的一键「选场次 · 拉数据包」入口：选完比赛即挂载数据包并重发上一条问题。
     */
    openPickerForLastQuestion() {
      if (this.running || !this.currentId) return
      const content = this._resolveLastUserContent()
      this.picker = {
        open: true,
        template: null,
        resend: content ? { content, template: this._lastRequestOpts?.template || '' } : null,
      }
    },

    /**
     * 未挂包回答下的一键「切深度 Agent 自动查数」入口：切到深度研究模式并重发上一条问题。
     * @returns {Promise<boolean>} 是否成功发起
     */
    async retryInAgentMode() {
      if (this.running || this.modeSaving || !this.currentId) return false
      const content = this._resolveLastUserContent()
      if (this.currentMode !== 'agent') {
        const ok = await this.setMode('agent')
        if (!ok) return false
      }
      if (!content) return true
      return this.send(content)
    },

    /**
     * 候选选择卡片点选：挂包 → 以上一条用户消息重新请求（带 fixture_id）。
     * @param {{fixture_id: string, title?: string}} candidate 候选比赛
     * @returns {Promise<boolean>} 是否已重新受理
     */
    async pickCandidate(candidate) {
      if (this.running || !candidate?.fixture_id) return false
      const res = await this.attachPack(candidate.fixture_id)
      if (!res.ok) {
        this._setError(res.error, '挂载候选比赛的数据失败')
        return false
      }
      const content = this._resolveLastUserContent()
      if (!content) {
        // 没有上下文可重发：只挂包，让用户自己继续提问
        return true
      }
      return this.send(content, {
        fixture_id: candidate.fixture_id,
        template: this._lastRequestOpts?.template || undefined,
        skill_key: this._lastRequestOpts?.skill_key || undefined,
        agent_key: this._lastRequestOpts?.agent_key || undefined,
      })
    },

    // -----------------------------------------------------------------------
    // 报告 → 冻结判断
    // -----------------------------------------------------------------------

    /**
     * 把本地临时消息 id 对齐成落库 id（流式落地时服务端还没回包 id）。
     *
     * 只改写 `tmp-` 开头的消息 id，整体消息数组不动：内容以本地流式正文为准
     * （终帧 text 与服务端落库同源），所以按「角色 + 正文」匹配即可命中，
     * 正文有细微差异时退回「同角色 + 时间最近」兜底。失败静默——拿不到 id
     * 不影响发送/归档，只是冻结建议要用户手动填方向。
     * @param {number} sessionId 会话 id
     * @returns {Promise<boolean>} 是否已完成对齐（无可对齐项也算成功）
     */
    async _syncMessageIds(sessionId) {
      const locals = this.messages.filter((m) => isTempMessageId(m.id))
      if (!locals.length) return true
      let rows
      try {
        rows = await api.get(`${API}/${sessionId}/messages`)
      } catch (e) {
        return false
      }
      // 期间切了会话：历史已被别的快照替换，不得把 id 写到不相关的消息上
      if (this.messagesSessionId !== sessionId || !Array.isArray(rows)) return false
      const used = new Set(this.messages.filter((m) => !isTempMessageId(m.id)).map((m) => m.id))
      for (const local of locals) {
        const content = String(local.content || '').trim()
        let hit = rows.find(
          (r) => !used.has(r.id) && r.role === local.role && String(r.content || '').trim() === content,
        )
        if (!hit) {
          hit = rows
            .filter((r) => !used.has(r.id) && r.role === local.role)
            .sort(
              (a, b) =>
                Math.abs((a.created_at || 0) - (local.created_at || 0)) -
                Math.abs((b.created_at || 0) - (local.created_at || 0)),
            )[0]
        }
        if (!hit) continue
        used.add(hit.id)
        local.id = hit.id
      }
      return true
    },

    /**
     * 取一条助手消息的落库 id（历史消息直接给；刚流式完成的临时 id 先刷新一次）。
     * @param {object} message 消息对象
     * @returns {Promise<number|null>} 真实 id；拿不到返回 null（调用方按"未知 message_id"继续）
     */
    async ensureMessageId(message) {
      const owner = this.messagesSessionId
      if (owner == null || owner !== this.currentId) return null
      if (message?.id != null && !isTempMessageId(message.id)) return Number(message.id)
      await this._syncMessageIds(owner)
      const id = message?.id
      return id != null && !isTempMessageId(id) ? Number(id) : null
    },

    /**
     * 打开「冻结为赛前判断」弹窗：先取后端建议，再交给弹窗确认。
     *
     * 后端建议（POST /api/sessions/{id}/judgment-suggestion）只是省事：
     * 拿不到（接口不可用 / 未识别出比赛）时弹窗照样打开，用户可手动填方向——
     * 冻结本身以用户的确认内容为准，功能不依赖模型猜得准。
     * @param {object} message 报告所在的助手消息
     * @param {string} [template] 该报告使用的模板 key（method_name 用 report:<template>）
     * @returns {Promise<void>}
     */
    async requestFreezeJudgment(message, template = '') {
      const owner = this.messagesSessionId
      if (owner == null || owner !== this.currentId) {
        // 会话正在切换/加载：此时拿到的是上一会话的消息，落库 id 也会对错对象
        this._setError({ msg: '会话正在切换或加载中，请稍候再冻结判断', fix: '等消息列表加载完成后重试' }, '冻结判断失败')
        return
      }
      this.freeze = {
        open: false,
        busy: true,
        sessionId: owner,
        messageId: null,
        template: template || '',
        suggestion: null,
        reason: '',
        error: null,
      }
      const messageId = await this.ensureMessageId(message)
      // 期间用户切走了：建议请求会打到别的会话上，直接放弃
      if (this.freeze.sessionId !== owner || this.currentId !== owner) {
        this.freeze = { ...this.freeze, busy: false }
        return
      }
      let suggestion = null
      let reason = ''
      let error = null
      let tpl = template || ''
      try {
        const body = messageId == null ? {} : { message_id: messageId }
        const data = await api.post(`${API}/${owner}/judgment-suggestion`, body)
        suggestion = data?.suggestion && typeof data.suggestion === 'object' ? data.suggestion : null
        reason = String(data?.reason || '')
        // 后端会回带该消息 done 事件里的模板 key：比前端事件里的更权威（引擎通路的事件可能没有）
        tpl = String(data?.template || tpl)
      } catch (e) {
        error = e?.type ? e : { msg: e?.message || '读取冻结建议失败', fix: '' }
      }
      this.freeze = {
        open: true,
        busy: false,
        sessionId: owner,
        messageId,
        template: tpl,
        suggestion,
        reason,
        error,
      }
    },

    /**
     * 提冻结（POST /api/review/judgments/freeze）。
     *
     * 冻结后不可覆盖：这里不重试、不吞错，把后端错误原样交给弹窗的 ErrorNotice
     * 展示（已开赛/已完赛由判断库侧拒绝，前端只负责如实转述）。
     * @param {object} payload {fixture_id, direction, line?, confidence?, note?, method_name?, session_id?, message_id?}
     * @returns {Promise<{ok: boolean, data?: object, error?: any}>}
     */
    async submitFreezeJudgment(payload) {
      const body = { ...payload }
      if (body.line == null || body.line === '') delete body.line
      if (!body.note) delete body.note
      if (!body.method_name) delete body.method_name
      try {
        const data = await api.post('/api/review/judgments/freeze', body)
        return { ok: true, data }
      } catch (e) {
        return { ok: false, error: e }
      }
    },

    /** 关闭冻结弹窗（取消 / 成功后收起）。 */
    closeFreeze() {
      this.freeze = {
        open: false,
        busy: false,
        sessionId: null,
        messageId: null,
        template: '',
        suggestion: null,
        reason: '',
        error: null,
      }
    },

    /**
     * 事件入口：按类型更新实时态与消息流。
     * @param {number|null} seq 事件序号
     * @param {{type: string, data: object}} payload 事件载荷
     * @param {number} token 发起流时的令牌；已被更新的运行/会话取代则丢弃
     */
    _onEvent(seq, payload, token) {
      if (token !== this._runToken) return
      // 所有带 seq 的帧（含增量流碎片）必须先做重放去重与位点推进，防止重连后正文重复拼接
      if (seq != null) {
        if (!this._consumedSeqs) this._consumedSeqs = new Set()
        if (this._consumedSeqs.has(seq)) return
        this._consumedSeqs.add(seq)
        this._lastSeq = Math.max(this._lastSeq, seq)
      }
      const firstInTurn = !this._gotEvents
      this._gotEvents = true
      if (firstInTurn && !(this.current?.title || '').trim()) {
        this._refreshSessionList()
      }
      // 思考过程增量：按当前通路胶水直接累积（直连碎片直拼，引擎按块分段）
      if (payload.type === 'reasoning_delta') {
        const part = payload.data?.text || ''
        if (part) this.reasoningText += this.reasoningText ? this._deltaGlue + part : part
        return
      }
      // 用量帧：只记不看（直连通路会单独发 usage 事件，用量已并入 done 展示）
      if (payload.type === 'usage') {
        this._lastUsage = payload.data || {}
        return
      }
      // 流式增量：不进事件快照，只累加正文并交给揭示器
      if (payload.type === 'text_delta') {
        const chunk = payload.data?.text || ''
        if (chunk) {
          this.streamText += this.streamText ? this._deltaGlue + chunk : chunk
          this._ensureStreamTicker()
        }
        return
      }
      const { type, data } = payload
      if (type === 'text') {
        if (this._gotTerminal) return // 终帧已处理（无 seq 场景兜底）
        // 终帧正文是权威值（= 服务端各增量块拼接，与落库一致）：覆盖缓冲后交给揭示器，
        // 揭示完毕才落为正式消息——这样"看到一半就整段跳变"和"重复两条"都不会发生
        this.streamText = data.text || ''
        this.streamShown = Math.min(this.streamShown, this.streamText.length)
        this.streamDone = true
        this._gotTerminal = true
        this._ensureStreamTicker()
      } else if (type === 'error') {
        // 契约：流内 error 事件的 data = {message, ai_note, error:{type, fix, retryable}}
        const detail = data?.error || {}
        this.error = data?.message || '引擎运行错误'
        this.errorDetail = {
          msg: this.error,
          fix: detail.fix || '',
          type: detail.type || 'ENGINE_ERROR',
          retryable: !!detail.retryable,
          aiNote: data?.ai_note || '',
          method: 'POST',
          path: `${API}/${this._streamSessionId ?? this.currentId}/messages`,
        }
        this.liveEvents.push({ seq, type, data })
        this._gotTerminal = true
        // 出错也把已收到的部分正文如实留下，不留半截光标
        this._flushStream()
      } else if (type === 'done' && data?.channel === 'direct') {
        // 直连通路的收尾帧。后端实际顺序是「text（权威正文）→ done」，所以 text 已经
        // 把本轮收尾过；若正文已揭示完毕（streamText 被清空、最后一条是助手消息），
        // 就把用量补挂到那条消息上，避免留下一张没人消费的孤立实时卡。
        this._gotTerminal = true
        const elapsed = this.runStartedAt
          ? Math.round((Date.now() - this.runStartedAt) / 1000)
          : null
        const evt = { seq, type, data: { ...data, elapsed_sec: elapsed } }
        const last = this.messages[this.messages.length - 1]
        if (!this.streamText && last?.role === 'assistant') {
          last.events = [...(last.events || []), evt]
        } else {
          this.streamDone = true
          this.liveEvents.push(evt)
          this._ensureStreamTicker()
        }
      } else if (type === 'user_injected') {
        const msgId = data?.id ?? `tmp-u-inj-${seq ?? Date.now()}`
        const text = String(data?.content || '').trim()
        if (text && !this.messages.some((m) => m.id === msgId)) {
          this.messages.push({
            id: msgId,
            role: 'user',
            content: text,
            events: [],
            created_at: data?.created_at || Math.floor(Date.now() / 1000),
          })
        }
      } else if (type === 'credits_usage') {
        const evt = { seq, type, data }
        const last = this.messages[this.messages.length - 1]
        if (!this.streamText && last?.role === 'assistant') {
          last.events = [...(last.events || []), evt]
        } else {
          this.liveEvents.push(evt)
        }
        if (this.currentId === (this._streamSessionId ?? this.currentId)) {
          this.loadSessionCredits(this.currentId)
          useAppStore().refreshMetrics().catch(() => {})
        }
      } else {
        // tool_call / agent_spawn / agent_message / plan / notification / pack_loaded /
        // reasoning / web_search / match_candidates / 引擎通路 done
        if (type === 'pack_loaded') this._upsertPack(data)
        if (type === 'reasoning' && typeof data?.text === 'string' && data.text.trim()) {
          this.reasoningText = data.text
        }
        this.liveEvents.push({ seq, type, data })
      }
    },

    /** 停止当前运行（中止本地流 + 通知后端销毁引擎实例）。失败如实报告，运行态保留以便重试。 */
    async stop() {
      const tokenAtStop = this._runToken
      this._runToken += 1 // 作废在途回调，防停止后残留事件继续写入
      this._aborter?.abort()
      this._aborter = null
      // 停止后把已输出的部分正文落为消息（流式已展示的内容不该凭空消失）
      if (this.streamText && !this.streamDone) {
        this.streamDone = true
        this._flushStream()
      }
      const sessionId = this._streamSessionId ?? this.currentId
      let ok = true
      let failErr = null
      if (sessionId) {
        try {
          await api.post(`${API}/${sessionId}/stop`)
        } catch (e) {
          ok = false
          failErr = e
        }
      }
      // 回包期间可能已开始新会话的新运行：旧 stop 的成败只在本轮仍是「最后一次
      // stop」时生效，不污染新运行的错误、也不关闭新会话的运行态（复验反例6）
      if (this._runToken !== tokenAtStop + 1) return
      if (!ok) this._setError(failErr, '停止请求失败，引擎可能仍在运行，请重试')
      if (ok || !this._streamSessionId) {
        this.running = false
        this._streamSessionId = null
      }
    },

    /** 静默刷新会话列表（标题/活跃时间可能已变）；失败不打扰用户，下次动作会重试。 */
    async _refreshSessionList() {
      try {
        this.sessions = await api.get(API)
      } catch (e) { /* 静默：列表刷新失败不打扰用户，下次动作会重试 */ }
    },

    /** 内部加载会话点数汇总与明细（带竞态守卫）。 */
    async _loadSessionCredits(sessionId, stillValid) {
      if (!sessionId) return null
      this.sessionCreditsLoading = true
      try {
        const data = await api.get(`${API}/${sessionId}/credits`)
        if (stillValid && !stillValid()) return null
        if (data && typeof data === 'object') {
          this.sessionCredits = data
          const target = this.sessions.find((s) => s.id === sessionId)
          if (target) {
            target.credits_used = Number(data.credits_charged || 0)
            target.cloud_calls = Number(data.total_calls || 0)
            target.cache_hits = Number(data.cache_hits || 0)
          }
          return data
        }
        return null
      } catch {
        return null
      } finally {
        if (!stillValid || stillValid()) {
          this.sessionCreditsLoading = false
        }
      }
    },

    /** 公开刷新指定会话的点数汇总与明细（默认当前会话）。 */
    async loadSessionCredits(sessionId = this.currentId) {
      if (!sessionId) return null
      return this._loadSessionCredits(sessionId, () => this.currentId === sessionId)
    },

    /**
     * 记录一次错误：msg 供旧位置直接显示，errorDetail 交给 ErrorNotice 展示 msg + fix。
     * @param {any} err ApiError 或普通异常
     * @param {string} fallback 无可用结论时的兜底文案
     */
    _setError(err, fallback) {
      this.error = err?.msg || err?.message || fallback
      this.errorDetail = err?.type ? err : { msg: this.error, fix: '' }
    },

    /**
     * 记录一次「会话列表类」错误（列表加载/新建/删除）：显示在左侧列表，不与对话区运行错误混用。
     * @param {any} err ApiError 或普通异常
     * @param {string} fallback 无可用结论时的兜底文案
     */
    _setListError(err, fallback) {
      this.listError = err?.msg || err?.message || fallback
      this.listErrorDetail = err?.type ? err : { msg: this.listError, fix: '' }
    },
  },
})
