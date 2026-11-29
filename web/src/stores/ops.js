/**
 * AI 管家全局状态管理（web/src/stores/ops.js）。
 *
 * 所属模块：web/src/stores。
 * 主要职责：
 * 1. 管理「AI 管家」全局抽屉的打开/关闭、当前标签页（chat / kb / keepalive / external）、
 *    外部 AI 兜底的初始场景标签；
 * 2. 维护 AI 管家总览状态、模式切换（默认 auto_fix 直接自动修复，可切 confirm）、
 *    独立运维会话历史与当前 SSE 流式排障状态；
 * 3. 承接 ErrorNotice / 自检横幅传来的结构化错误：若大模型已配置则直接新建或复用会话
 *    自动带入完整报错上下文发起诊断；若未配置或后端不可达则自动切到「外部 AI 兜底」。
 */
import { defineStore } from 'pinia'
import { api } from '../api/client'
import { postSse } from '../utils/sse'
import { buildErrorReport } from '../utils/errorReport'

export const useOpsStore = defineStore('ops', {
  state: () => ({
    drawerOpen: false,
    activeTab: 'chat', // chat | kb | keepalive | external
    externalTab: 'troubleshoot',
    status: {
      mode: 'auto_fix',
      auto_snapshot: true,
      engine_configured: false,
      engine_model: '',
      rescue_url: 'http://127.0.0.1:8629',
      kb: { official_count: 0, remote_count: 0, user_count: 0, remote_meta: {} },
      snapshot_count: 0,
      latest_snapshot: null,
      dsh: {},
    },
    statusLoaded: false,
    sessions: [],
    currentSessionId: '',
    currentMessages: [],
    sending: false,
    streamState: {
      reasoning: '',
      text: '',
      tools: [],
      snapshotId: '',
    },
    lastError: null,
    _abortCtrl: null,
  }),

  actions: {
    openDrawer(tab = 'chat', { externalTab = 'troubleshoot' } = {}) {
      this.activeTab = tab || 'chat'
      if (externalTab) this.externalTab = externalTab
      this.drawerOpen = true
      this.refreshStatus()
      this.loadSessions()
    },

    closeDrawer() {
      this.drawerOpen = false
    },

    async refreshStatus() {
      try {
        const data = await api.get('/api/ops/status')
        if (data && typeof data === 'object') {
          this.status = data
          this.statusLoaded = true
        }
      } catch {
        this.statusLoaded = false
      }
    },

    async setMode(mode) {
      try {
        const data = await api.put('/api/ops/settings', { mode })
        if (data?.mode) this.status.mode = data.mode
        return data
      } catch (err) {
        this.lastError = err
        return null
      }
    },

    async loadSessions() {
      try {
        const list = await api.get('/api/ops/sessions')
        this.sessions = Array.isArray(list) ? list : []
        if (this.currentSessionId && this.sessions.some((s) => s.id === this.currentSessionId)) {
          return
        }
        if (this.sessions.length > 0) {
          await this.selectSession(this.sessions[0].id)
        }
      } catch {
        this.sessions = []
      }
    },

    async selectSession(sessionId) {
      if (!sessionId) return null
      try {
        const data = await api.get(`/api/ops/sessions/${sessionId}`)
        this.currentSessionId = data.id
        this.currentMessages = Array.isArray(data.messages) ? data.messages : []
        return data
      } catch (err) {
        this.lastError = err
        return null
      }
    },

    async createNewSession(title = '') {
      try {
        const data = await api.post('/api/ops/sessions', {
          title,
          mode: this.status.mode || 'auto_fix',
        })
        this.currentSessionId = data.id
        this.currentMessages = []
        await this.loadSessions()
        return data
      } catch (err) {
        this.lastError = err
        return null
      }
    },

    async removeSession(sessionId) {
      if (!sessionId) return false
      try {
        await api.del(`/api/ops/sessions/${sessionId}`)
        if (this.currentSessionId === sessionId) {
          this.currentSessionId = ''
          this.currentMessages = []
        }
        await this.loadSessions()
        return true
      } catch (err) {
        this.lastError = err
        return false
      }
    },

    /**
     * 发送运维消息（若无激活会话则在 try/catch 内自动创建会话）；
     * 返回布尔值表示请求是否已成功提交，失败时记录 lastError 供视图层恢复用户草稿。
     * @param {string} content 用户输入文本
     * @returns {Promise<boolean>}
     */
    async sendMessage(content) {
      const text = String(content || '').trim()
      if (!text || this.sending) return false
      this.lastError = null
      this.sending = true
      this.streamState = { reasoning: '', text: '', tools: [], snapshotId: '' }
      const ctrl = new AbortController()
      this._abortCtrl = ctrl
      let sid = this.currentSessionId
      let localUserId = ''

      try {
        if (!sid) {
          const created = await this.createNewSession(text.slice(0, 28))
          sid = created?.id || ''
          if (!sid) {
            return false
          }
        }

        localUserId = `local-u-${Date.now()}`
        this.currentMessages.push({
          id: localUserId,
          role: 'user',
          content: text,
          reasoning: '',
          events: [],
          snapshot_id: '',
          created_at: Math.floor(Date.now() / 1000),
        })

        await postSse(
          `/api/ops/sessions/${sid}/messages`,
          { content: text, mode: this.status.mode || 'auto_fix' },
          (_seq, payload) => {
            const evType = payload?.event_type || ''
            if (evType === 'reasoning_delta') {
              this.streamState.reasoning += String(payload.text || '')
            } else if (evType === 'text_delta') {
              this.streamState.text += String(payload.text || '')
            } else if (evType === 'tool_call') {
              this.streamState.tools.push({
                name: payload.name || 'tool',
                path: payload.path || '',
              })
            } else if (evType === 'notification') {
              if (payload.snapshot_id) {
                this.streamState.snapshotId = payload.snapshot_id
              }
            } else if (evType === 'error') {
              this.lastError = payload.error
                ? { msg: payload.message, ai_note: payload.ai_note, ...payload.error }
                : (payload.message || 'AI 管家执行失败')
            } else if (evType === 'done') {
              if (payload.snapshot_id) this.streamState.snapshotId = payload.snapshot_id
            }
          },
          ctrl.signal,
        )
        await this.selectSession(sid)
        await this.refreshStatus()
        await this.loadSessions()
        return true
      } catch (err) {
        if (err?.name === 'AbortError') {
          return true
        }
        this.lastError = err
        if (localUserId) {
          this.currentMessages = this.currentMessages.filter((m) => m.id !== localUserId)
        }
        return false
      } finally {
        this.sending = false
        this._abortCtrl = null
      }
    },

    async stopSending() {
      if (this._abortCtrl) {
        this._abortCtrl.abort()
      }
      if (this.currentSessionId) {
        try {
          await api.post(`/api/ops/sessions/${this.currentSessionId}/stop`, {})
        } catch {
          // 忽略中止异常
        }
      }
      this.sending = false
    },

    /**
     * 从任意报错条一键交给 AI 管家诊断。
     * 未配置大模型或后端不可达时，自动切到「外部 AI 兜底」标签页避免死循环。
     */
    async diagnoseError(errorObj, extra = {}) {
      try {
        await this.refreshStatus()
        if (!this.status.engine_configured) {
          this.openDrawer('external', { externalTab: 'troubleshoot' })
          return
        }
        this.openDrawer('chat')
        const reportText = buildErrorReport(errorObj, extra)
        const prompt = [
          '我在使用球小策 Studio 时遇到以下报错，请先检索内置知识库再结合源码和日志帮我定位并修复：',
          '',
          reportText,
        ].join('\n')
        const created = await this.createNewSession(`诊断：${String(errorObj?.type || errorObj?.msg || '页面报错').slice(0, 24)}`)
        if (!created?.id) return
        await this.sendMessage(prompt)
      } catch (err) {
        this.lastError = err
      }
    },
  },
})
