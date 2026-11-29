/**
 * 二次开发工作台 Pinia 状态机（web/src/stores/dev.js）。
 *
 * 所属模块：web/src/stores。
 * 主要职责：
 * 1. 管理二开工作台总览状态、默认执行模式（plan_first / auto_edit）、
 *    多份官方与用户自定义角色预设/规则模板；
 * 2. 管理独立二开会话（新建/重命名/置顶/归档/删除/全文检索）与双视图切换（chat / guide）；
 * 3. 复用独立 SSE + last_seq 断线/切会话续传模型：切走会话或切看指南时后台照常执行，
 *    切回自动续接实时流，支持运行中途插话（inject）与按会话待发队列；
 * 4. 管理一键恢复快照清单、打安全基线、执行回滚与后端重启探测。
 */
import { defineStore } from 'pinia'
import { api } from '../api/client'
import { getSse, postSse } from '../utils/sse'

const API = '/api/dev'

export const useDevStore = defineStore('dev', {
  state: () => ({
    /** 工作台总览状态 */
    status: {
      mode: 'plan_first',
      auto_snapshot: true,
      engine_configured: false,
      engine_model: '',
      git_branch: '',
      rescue_url: 'http://127.0.0.1:8629',
      baseline: null,
      snapshot_count: 0,
      running_session_ids: [],
    },
    statusLoaded: false,

    /** 视图模式：默认直接进入开发会话（chat），可一键切到二开指南（guide） */
    viewMode: 'chat',

    /** 多预设与规则注入选项 */
    presets: {
      role_presets: [],
      rule_templates: [],
      rule_packs: [],
    },
    presetsLoaded: false,

    /** 空态欢迎舞台（未新建会话前）预选的规则与模式 */
    pendingMode: 'plan_first',
    pendingRolePresetId: 'architect',
    pendingRulePackIds: ['code_map', 'frontend_v5'],
    pendingCustomRuleIds: [],

    /** 会话列表与当前选中会话 */
    sessions: [],
    currentId: '',
    currentSession: null,
    messages: [],
    draft: '',
    listError: null,
    error: null,

    /** 实时流状态 */
    running: false,
    injecting: false,
    streamReasoning: '',
    streamText: '',
    streamEvents: [],
    streamSnapshotId: '',
    runStartedAt: 0,
    queuedBySession: {},

    /** 内部流令牌与重连控制器 */
    _aborter: null,
    _lastSeq: 0,
    _streamSessionId: '',
    _runToken: 0,
    _selectToken: 0,
    _consumedSeqs: null,
    _gotEvents: false,
    _gotTerminal: false,

    /** 弹窗状态 */
    presetsModalOpen: false,
    presetsModalTab: 'roles', // roles | rules | preview
    recoveryModalOpen: false,

    /** 一键恢复快照数据 */
    recovery: {
      baseline: null,
      latest_turn: null,
      snapshots: [],
      rescue_url: 'http://127.0.0.1:8629',
      loading: false,
      busy: false,
      lastResult: null,
      error: null,
    },
  }),

  getters: {
    current(state) {
      return state.sessions.find((s) => s.id === state.currentId) || state.currentSession || null
    },
    currentMode(state) {
      if (!state.currentId) return state.pendingMode === 'auto_edit' ? 'auto_edit' : 'plan_first'
      return this.current?.mode === 'auto_edit' ? 'auto_edit' : 'plan_first'
    },
    currentRolePresetId(state) {
      if (!state.currentId) return state.pendingRolePresetId || 'architect'
      return this.current?.role_preset_id || 'architect'
    },
    currentRulePackIds(state) {
      if (!state.currentId) return state.pendingRulePackIds
      return Array.isArray(this.current?.rule_pack_ids) ? this.current.rule_pack_ids : []
    },
    currentCustomRuleIds(state) {
      if (!state.currentId) return state.pendingCustomRuleIds
      return Array.isArray(this.current?.custom_rule_ids) ? this.current.custom_rule_ids : []
    },
    currentQueue(state) {
      return state.currentId ? state.queuedBySession[state.currentId] || [] : []
    },
    pinnedSessions(state) {
      return state.sessions
        .filter((s) => !s.archived && s.status !== 'archived' && s.pinned)
        .sort((a, b) => (b.pinned_at || 0) - (a.pinned_at || 0) || (b.updated_at || 0) - (a.updated_at || 0))
    },
    archivedSessions(state) {
      return state.sessions
        .filter((s) => Boolean(s.archived || s.status === 'archived'))
        .sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0))
    },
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
    async bootstrap() {
      await Promise.all([
        this.refreshStatus(),
        this.loadPresets(),
        this.loadSessions(),
      ])
    },

    async refreshStatus() {
      try {
        const data = await api.get(`${API}/status`)
        if (data && typeof data === 'object') {
          this.status = data
          this.statusLoaded = true
        }
      } catch {
        this.statusLoaded = false
      }
    },

    async loadPresets() {
      try {
        const data = await api.get(`${API}/presets`)
        if (data && typeof data === 'object') {
          this.presets = {
            role_presets: Array.isArray(data.role_presets) ? data.role_presets : [],
            rule_templates: Array.isArray(data.rule_templates) ? data.rule_templates : [],
            rule_packs: Array.isArray(data.rule_packs) ? data.rule_packs : [],
          }
          this.presetsLoaded = true
        }
      } catch {
        this.presetsLoaded = false
      }
    },

    async loadSessions() {
      try {
        const list = await api.get(`${API}/sessions`)
        this.sessions = Array.isArray(list) ? list : []
        this.listError = null
        if (this.currentId && !this.sessions.some((s) => s.id === this.currentId)) {
          this.currentId = ''
          this.currentSession = null
          this.messages = []
        }
      } catch (e) {
        this.listError = e
      }
    },

    setViewMode(mode) {
      this.viewMode = mode === 'guide' ? 'guide' : 'chat'
    },

    openPresetsModal(tab = 'roles') {
      this.presetsModalTab = tab || 'roles'
      this.presetsModalOpen = true
      this.loadPresets()
    },

    async openRecoveryModal() {
      this.recoveryModalOpen = true
      this.recovery.lastResult = null
      this.recovery.error = null
      await this.loadRecoverySnapshots()
    },

    async loadRecoverySnapshots() {
      this.recovery.loading = true
      this.recovery.error = null
      try {
        const data = await api.get(`${API}/recovery/snapshots`)
        this.recovery.baseline = data.baseline || null
        this.recovery.latest_turn = data.latest_turn || null
        this.recovery.snapshots = Array.isArray(data.snapshots) ? data.snapshots : []
        this.recovery.rescue_url = data.rescue_url || 'http://127.0.0.1:8629'
      } catch (e) {
        this.recovery.error = e
      } finally {
        this.recovery.loading = false
      }
    },

    async createBaseline(reason = '手动保存二次开发安全基线') {
      this.recovery.busy = true
      this.recovery.error = null
      try {
        const snap = await api.post(`${API}/recovery/baseline`, { reason })
        await Promise.all([this.loadRecoverySnapshots(), this.refreshStatus()])
        return snap
      } catch (e) {
        this.recovery.error = e
        return null
      } finally {
        this.recovery.busy = false
      }
    },

    async rollbackTo({ snapshotId = '', target = '' } = {}) {
      this.recovery.busy = true
      this.recovery.error = null
      this.recovery.lastResult = null
      try {
        const res = await api.post(`${API}/recovery/rollback`, {
          snapshot_id: snapshotId || null,
          target: target || null,
        })
        this.recovery.lastResult = res
        await Promise.all([this.loadRecoverySnapshots(), this.refreshStatus()])
        return res
      } catch (e) {
        this.recovery.error = e
        return null
      } finally {
        this.recovery.busy = false
      }
    },

    async restartServerAfterRollback() {
      this.recovery.busy = true
      this.recovery.error = null
      try {
        return await api.post(`${API}/recovery/restart-server`, {})
      } catch (e) {
        this.recovery.error = e
        return null
      } finally {
        this.recovery.busy = false
      }
    },

    applyRolePresetSelection(roleId) {
      const role = this.presets.role_presets.find((r) => r.id === roleId)
      if (!role) return
      if (!this.currentId) {
        this.pendingRolePresetId = role.id
        this.pendingMode = role.default_mode === 'auto_edit' ? 'auto_edit' : 'plan_first'
        if (Array.isArray(role.rule_packs) && role.rule_packs.length) {
          this.pendingRulePackIds = [...role.rule_packs]
        }
        return
      }
      const nextPacks = Array.isArray(role.rule_packs) && role.rule_packs.length
        ? [...role.rule_packs]
        : this.currentRulePackIds
      this.patchSession(this.currentId, {
        role_preset_id: role.id,
        mode: role.default_mode || this.currentMode,
        rule_pack_ids: nextPacks,
      })
    },

    toggleRulePack(packId) {
      const list = [...this.currentRulePackIds]
      const idx = list.indexOf(packId)
      if (idx >= 0) list.splice(idx, 1)
      else list.push(packId)
      if (!this.currentId) {
        this.pendingRulePackIds = list
        return
      }
      this.patchSession(this.currentId, { rule_pack_ids: list })
    },

    toggleCustomRule(ruleId) {
      const list = [...this.currentCustomRuleIds]
      const idx = list.indexOf(ruleId)
      if (idx >= 0) list.splice(idx, 1)
      else list.push(ruleId)
      if (!this.currentId) {
        this.pendingCustomRuleIds = list
        return
      }
      this.patchSession(this.currentId, { custom_rule_ids: list })
    },

    setMode(mode) {
      const next = mode === 'auto_edit' ? 'auto_edit' : 'plan_first'
      if (!this.currentId) {
        this.pendingMode = next
        return Promise.resolve()
      }
      return this.patchSession(this.currentId, { mode: next })
    },

    async createPreset(payload) {
      const created = await api.post(`${API}/presets`, payload)
      await this.loadPresets()
      return created
    },

    async updatePreset(presetId, payload) {
      const updated = await api.put(`${API}/presets/${presetId}`, payload)
      await this.loadPresets()
      return updated
    },

    async deletePreset(presetId) {
      await api.del(`${API}/presets/${presetId}`)
      this.pendingCustomRuleIds = this.pendingCustomRuleIds.filter((x) => x !== presetId)
      if (this.pendingRolePresetId === presetId) {
        this.pendingRolePresetId = 'architect'
      }
      await this.loadPresets()
    },

    async previewPrompt(override = null) {
      const body = override || {
        mode: this.currentMode,
        role_preset_id: this.currentRolePresetId,
        rule_pack_ids: this.currentRulePackIds,
        custom_rule_ids: this.currentCustomRuleIds,
      }
      return api.post(`${API}/prompt-preview`, body)
    },

    _detatchStreamConsumer() {
      this._runToken += 1
      if (this._aborter) {
        try {
          this._aborter.abort()
        } catch {
          // 忽略中止异常
        }
        this._aborter = null
      }
      this.running = false
      this.streamReasoning = ''
      this.streamText = ''
      this.streamEvents = []
      this.streamSnapshotId = ''
      this._streamSessionId = ''
      this._lastSeq = 0
      this._consumedSeqs = null
    },

    async createSession(opts = {}) {
      const data = await api.post(`${API}/sessions`, {
        title: opts.title || '',
        mode: opts.mode || this.pendingMode || 'plan_first',
        role_preset_id: opts.role_preset_id || this.pendingRolePresetId || 'architect',
        rule_pack_ids: opts.rule_pack_ids ?? this.pendingRulePackIds,
        custom_rule_ids: opts.custom_rule_ids ?? this.pendingCustomRuleIds,
      })
      await this.loadSessions()
      await this.selectSession(data.id)
      this.viewMode = 'chat'
      return data
    },

    startBlankNewSession() {
      this._detatchStreamConsumer()
      this.currentId = ''
      this.currentSession = null
      this.messages = []
      this.error = null
      this.viewMode = 'chat'
    },

    async selectSession(sessionId) {
      if (!sessionId) return
      const token = ++this._selectToken
      this._detatchStreamConsumer()
      this.currentId = sessionId
      this.error = null
      this.viewMode = 'chat'
      try {
        const data = await api.get(`${API}/sessions/${sessionId}`)
        if (token !== this._selectToken || this.currentId !== sessionId) return
        this.currentSession = data
        this.messages = Array.isArray(data.messages) ? data.messages : []
        const idx = this.sessions.findIndex((s) => s.id === sessionId)
        if (idx >= 0) {
          this.sessions[idx] = { ...this.sessions[idx], ...data, messages: undefined }
        }
        if (data.running) {
          this._resumeStream(sessionId)
        }
      } catch (e) {
        if (token === this._selectToken) this.error = e
      }
    },

    async patchSession(sessionId, payload) {
      try {
        const data = await api.patch(`${API}/sessions/${sessionId}`, payload)
        if (this.currentId === sessionId) {
          this.currentSession = data
        }
        const idx = this.sessions.findIndex((s) => s.id === sessionId)
        if (idx >= 0) {
          this.sessions[idx] = { ...this.sessions[idx], ...data, messages: undefined }
        } else {
          await this.loadSessions()
        }
        return data
      } catch (e) {
        this.error = e
        return null
      }
    },

    async renameSession(sessionId, title) {
      return this.patchSession(sessionId, { title })
    },

    async togglePinSession(sessionId) {
      const target = this.sessions.find((s) => s.id === sessionId)
      if (!target) return null
      const res = await this.patchSession(sessionId, { pinned: !target.pinned })
      await this.loadSessions()
      return res
    },

    async toggleArchiveSession(sessionId) {
      const target = this.sessions.find((s) => s.id === sessionId)
      if (!target) return null
      const next = !(target.archived || target.status === 'archived')
      const res = await this.patchSession(sessionId, { archived: next })
      await this.loadSessions()
      return res
    },

    async removeSession(sessionId) {
      if (!sessionId) return false
      if (this._streamSessionId === sessionId) {
        this._detatchStreamConsumer()
      }
      try {
        await api.del(`${API}/sessions/${sessionId}`)
        delete this.queuedBySession[sessionId]
        if (this.currentId === sessionId) {
          this.currentId = ''
          this.currentSession = null
          this.messages = []
        }
        await this.loadSessions()
        return true
      } catch (e) {
        this.error = e
        return false
      }
    },

    _handleStreamFrame(token, sessionId, seq, payload) {
      if (token !== this._runToken || this.currentId !== sessionId) return
      if (seq != null) {
        if (this._consumedSeqs?.has(seq)) return
        this._consumedSeqs?.add(seq)
        this._lastSeq = Math.max(this._lastSeq, seq)
      }
      this._gotEvents = true
      const evType = payload?.type || payload?.event_type || ''
      const data = payload?.data || payload || {}

      if (evType === 'reasoning_delta') {
        const part = String(data.text || '')
        if (part) {
          this.streamReasoning = this.streamReasoning ? `${this.streamReasoning}\n\n${part}` : part
        }
      } else if (evType === 'text_delta') {
        const part = String(data.text || '')
        if (part) {
          this.streamText = this.streamText ? `${this.streamText}\n\n${part}` : part
        }
      } else if (evType === 'tool_call') {
        this.streamEvents.push({ type: 'tool_call', data })
      } else if (evType === 'notification') {
        if (data.snapshot_id) {
          this.streamSnapshotId = data.snapshot_id
        }
        this.streamEvents.push({ type: 'notification', data })
      } else if (evType === 'user_injected') {
        if (data.id && !this.messages.some((m) => m.id === data.id)) {
          this.messages.push({
            id: data.id,
            role: 'user',
            content: data.content || '',
            reasoning: '',
            events: [],
            snapshot_id: '',
            created_at: data.created_at || Math.floor(Date.now() / 1000),
          })
        }
      } else if (evType === 'done') {
        this._gotTerminal = true
        if (data.snapshot_id) this.streamSnapshotId = data.snapshot_id
      } else if (evType === 'text') {
        this._gotTerminal = true
      } else if (evType === 'error') {
        this._gotTerminal = true
        this.error = data.error
          ? { msg: data.message, ai_note: data.ai_note, ...data.error }
          : (data.message || '二开助手执行失败')
      }
    },

    /**
     * 发送二次开发指令（若尚无激活会话则在 try/catch 内部自动创建会话）；
     * 返回布尔值表示请求是否已成功提交，失败时记录 error 供视图层恢复用户草稿。
     * @param {string} content 用户输入文本
     * @returns {Promise<boolean>}
     */
    async sendMessage(content) {
      const text = String(content || '').trim()
      if (!text) return false
      if (this.running) {
        return (await this.injectMessage(text)).ok
      }
      this.error = null
      let sid = this.currentId
      let token = 0
      let localUserId = ''

      try {
        if (!sid) {
          const created = await this.createSession({ title: text.slice(0, 32) })
          sid = created?.id || this.currentId
          if (!sid) return false
        }

        localUserId = `local-u-${Date.now()}`
        this.messages.push({
          id: localUserId,
          role: 'user',
          content: text,
          reasoning: '',
          events: [],
          snapshot_id: '',
          created_at: Math.floor(Date.now() / 1000),
        })

        token = ++this._runToken
        const ctrl = new AbortController()
        this._aborter = ctrl
        this._streamSessionId = sid
        this._lastSeq = 0
        this._consumedSeqs = new Set()
        this._gotEvents = false
        this._gotTerminal = false
        this.running = true
        this.runStartedAt = Date.now()
        this.streamReasoning = ''
        this.streamText = ''
        this.streamEvents = []
        this.streamSnapshotId = ''

        await postSse(
          `${API}/sessions/${sid}/messages`,
          { content: text, mode: this.currentMode },
          (seq, payload) => this._handleStreamFrame(token, sid, seq, payload),
          ctrl.signal,
        )
        if (token === this._runToken && this.currentId === sid && !this._gotTerminal) {
          await this._resumeStreamLoop(token, sid)
        }
        return true
      } catch (e) {
        if (e?.name === 'AbortError') return true
        if (token && (token !== this._runToken || this.currentId !== sid)) return false
        if (token && this._gotEvents && !this._gotTerminal) {
          await this._resumeStreamLoop(token, sid)
          return true
        }
        this.error = e
        if (localUserId) {
          this.messages = this.messages.filter((m) => m.id !== localUserId)
        }
        return false
      } finally {
        if (token && token === this._runToken) {
          this.running = false
          this._aborter = null
          if (this.currentId === sid) {
            await this._reloadCurrentHistory(sid)
            await this.loadSessions()
            await this.refreshStatus()
            this._drainNextQueued(sid)
          }
        }
      }
    },

    async _resumeStream(sessionId) {
      const token = ++this._runToken
      const ctrl = new AbortController()
      this._aborter = ctrl
      this._streamSessionId = sessionId
      this._lastSeq = 0
      this._consumedSeqs = new Set()
      this._gotEvents = false
      this._gotTerminal = false
      this.running = true
      this.runStartedAt = Date.now()
      this.streamReasoning = ''
      this.streamText = ''
      this.streamEvents = []
      this.streamSnapshotId = ''

      try {
        await this._resumeStreamLoop(token, sessionId)
      } finally {
        if (token === this._runToken) {
          this.running = false
          this._aborter = null
          if (this.currentId === sessionId) {
            await this._reloadCurrentHistory(sessionId)
            await this.loadSessions()
            await this.refreshStatus()
            this._drainNextQueued(sessionId)
          }
        }
      }
    },

    async _resumeStreamLoop(token, sessionId) {
      for (let attempt = 0; attempt < 3; attempt++) {
        if (token !== this._runToken || this.currentId !== sessionId || this._gotTerminal) return
        try {
          await getSse(
            `${API}/sessions/${sessionId}/stream?last_seq=${this._lastSeq}`,
            (seq, payload) => this._handleStreamFrame(token, sessionId, seq, payload),
            this._aborter?.signal,
          )
          if (this._gotTerminal) return
        } catch (e) {
          if (e?.name === 'AbortError') return
          if (e?.type === 'DEV_NO_ACTIVE_RUN') return
        }
        await new Promise((r) => setTimeout(r, 400))
      }
    },

    async _reloadCurrentHistory(sessionId) {
      try {
        const data = await api.get(`${API}/sessions/${sessionId}`)
        if (this.currentId !== sessionId) return
        this.currentSession = data
        this.messages = Array.isArray(data.messages) ? data.messages : []
        this.streamReasoning = ''
        this.streamText = ''
        this.streamEvents = []
        this.streamSnapshotId = ''
      } catch {
        // 保留当前已收到的展示内容
      }
    },

    async injectMessage(content) {
      const text = String(content || '').trim()
      const sid = this.currentId
      if (!text || !sid || this.injecting) return { ok: false }
      if (!this.running) {
        const ok = await this.sendMessage(text)
        return { ok, fallback: true }
      }
      this.injecting = true
      this.error = null
      try {
        const data = await api.post(`${API}/sessions/${sid}/inject`, { content: text })
        if (this.currentId === sid && data?.message_id && !this.messages.some((m) => m.id === data.message_id)) {
          this.messages.push({
            id: data.message_id,
            role: 'user',
            content: data.content || text,
            reasoning: '',
            events: [],
            snapshot_id: '',
            created_at: data.created_at || Math.floor(Date.now() / 1000),
          })
        }
        return { ok: true, injected: true }
      } catch (e) {
        if (e?.type === 'DEV_NO_ACTIVE_RUN') {
          this.enqueueMessage(text, sid)
          return { ok: true, queued: true }
        }
        this.error = e
        return { ok: false }
      } finally {
        this.injecting = false
      }
    },

    enqueueMessage(content, sessionId = null) {
      const sid = sessionId || this.currentId
      const text = String(content || '').trim()
      if (!sid || !text) return
      const cur = this.queuedBySession[sid] || []
      this.queuedBySession[sid] = [
        ...cur,
        { id: `dq-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, content: text },
      ]
    },

    removeQueuedMessage(qid, sessionId = null) {
      const sid = sessionId || this.currentId
      if (!sid || !this.queuedBySession[sid]) return
      const rest = this.queuedBySession[sid].filter((x) => x.id !== qid)
      if (rest.length) this.queuedBySession[sid] = rest
      else delete this.queuedBySession[sid]
    },

    popQueuedToDraft(qid) {
      const sid = this.currentId
      if (!sid) return
      const item = (this.queuedBySession[sid] || []).find((x) => x.id === qid)
      if (!item) return
      this.removeQueuedMessage(qid, sid)
      this.draft = this.draft.trim() ? `${this.draft.trim()}\n${item.content}` : item.content
    },

    async sendQueuedNow(qid) {
      const sid = this.currentId
      if (!sid) return false
      const item = (this.queuedBySession[sid] || []).find((x) => x.id === qid)
      if (!item) return false
      this.removeQueuedMessage(qid, sid)
      if (this.running) {
        return (await this.injectMessage(item.content)).ok
      }
      return this.sendMessage(item.content)
    },

    _drainNextQueued(sessionId) {
      if (!sessionId || this.currentId !== sessionId || this.running) return
      const list = this.queuedBySession[sessionId]
      if (!Array.isArray(list) || !list.length) return
      const [next, ...rest] = list
      if (rest.length) this.queuedBySession[sessionId] = rest
      else delete this.queuedBySession[sessionId]
      if (next?.content) {
        this.sendMessage(next.content)
      }
    },

    async stopSending() {
      const sid = this.currentId || this._streamSessionId
      this._detatchStreamConsumer()
      if (sid) {
        try {
          await api.post(`${API}/sessions/${sid}/stop`, {})
        } catch {
          // 忽略中止异常
        }
        await this._reloadCurrentHistory(sid)
        await this.loadSessions()
      }
    },

    /** 从二开指南或空态快捷卡直接新建会话并发送指令（捕获创建或发送异常避免吞草稿） */
    async startTaskFromGuide({ title = '', prompt = '', rolePresetId = '', rulePackIds = null, mode = '' } = {}) {
      const cleanPrompt = String(prompt || '').trim()
      if (!cleanPrompt) return false
      this.error = null
      try {
        const created = await this.createSession({
          title: (title || cleanPrompt).slice(0, 32),
          mode: mode || this.pendingMode || 'plan_first',
          role_preset_id: rolePresetId || this.pendingRolePresetId || 'architect',
          rule_pack_ids: rulePackIds ?? this.pendingRulePackIds,
          custom_rule_ids: this.pendingCustomRuleIds,
        })
        if (!created?.id) {
          if (!this.draft.trim()) this.draft = cleanPrompt
          return false
        }
        const ok = await this.sendMessage(cleanPrompt)
        if (!ok && this.error && !this.draft.trim()) {
          this.draft = cleanPrompt
        }
        return ok
      } catch (e) {
        this.error = e
        if (!this.draft.trim()) this.draft = cleanPrompt
        return false
      }
    },
  },
})
