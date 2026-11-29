/**
 * 账号授权状态机：登录发起（window.open 授权页）/ 状态轮询 / 退出。
 *
 * 令牌只存在于后端（data/auth/tokens.json），前端只拿脱敏登录态与权益资料。
 * 登录期间 1s 轮询 /api/auth/status，linked/pending 超时（5 分钟）即止。
 */
import { defineStore } from 'pinia'
import { api } from '../api/client'
import { sanitizeAuthRedirectUrl } from '../utils/safeUrl'

const API = '/api/auth'
const POLL_INTERVAL = 1000
const LOGIN_TIMEOUT = 5 * 60 * 1000
const LOGIN_NOTICE_KEY = 'qxc_login_notice_accepted'

function readLoginNoticeAccepted() {
  try {
    return localStorage.getItem(LOGIN_NOTICE_KEY) === '1'
  } catch {
    return false
  }
}

function writeLoginNoticeAccepted() {
  try {
    localStorage.setItem(LOGIN_NOTICE_KEY, '1')
  } catch {
    // 忽略禁用本地存储场景
  }
}

export const useAuthStore = defineStore('auth', {
  state: () => ({
    /** unlinked / pending / linked / expired / loading */
    status: 'loading',
    /** linked 时的权益资料（后端脱敏返回） */
    profile: {},
    /** 面向用户的错误提示（结论文本，可直接显示） */
    error: '',
    /** 最近一次错误的完整信息（ApiError），供 ErrorNotice 展示 msg + fix */
    errorDetail: null,
    /** 首次点击登录前的「非必须登录 + 协议确认」引导弹窗开关 */
    loginGuideOpen: false,
    /** 是否已确认过首次登录引导与使用隐私协议（仅首登出现一次） */
    loginNoticeAccepted: readLoginNoticeAccepted(),
    _pollTimer: null,
    _pollDeadline: 0,
    /** 轮询世代：停止/重启轮询时轮换，迟到的响应据此丢弃 */
    _pollGen: 0,
    /** 单次状态请求序号：防止并发响应乱序覆盖 */
    _statusSeq: 0,
  }),

  getters: {
    linked: (s) => s.status === 'linked',
  },

  actions: {
    /** 拉取登录态（登录等待期由轮询调用，其余按需）。 */
    async loadStatus() {
      const seq = ++this._statusSeq
      let d
      try {
        d = await api.get(`${API}/status`)
      } catch (e) {
        // 网络抖动不应把已登录态误判为未登录：仅在首次加载时兜底为 unlinked，
        // 已有确定态时保留原状并给出提示，等下一次轮询自愈。
        if (this.status === 'loading') this.status = 'unlinked'
        return { linked: this.status === 'linked' }
      }
      if (seq !== this._statusSeq) return d // 已有更新的响应，丢弃本次
      this.profile = d.linked ? d : {}
      this.status = d.linked ? 'linked' : d.status || 'unlinked'
      return d
    },

    /** 发起登录：首次点击先弹出「非必须登录 + 协议确认」引导，确认过则直接授权。 */
    async login() {
      if (!this.loginNoticeAccepted) {
        this.loginGuideOpen = true
        return
      }
      await this._performLogin()
    },

    /** 关闭首次登录引导（不记录已确认，下次点登录仍提示）。 */
    cancelLoginGuide() {
      this.loginGuideOpen = false
    },

    /** 完成首次登录引导与协议确认：持久化标记后立即发起登录，后续不再重复提醒。 */
    async confirmLoginGuide() {
      writeLoginNoticeAccepted()
      this.loginNoticeAccepted = true
      this.loginGuideOpen = false
      await this._performLogin()
    },

    /** 实际发起登录：走本机 loopback 回调 + 轮询。 */
    async _performLogin() {
      this.error = ''
      this.errorDetail = null
      try {
        const { authorize_url } = await api.post(`${API}/login`)
        const safeUrl = sanitizeAuthRedirectUrl(authorize_url)
        if (!safeUrl) {
          this.error = '授权地址协议不受信任，已阻止打开'
          this.errorDetail = {
            msg: '授权地址协议不受信任，已阻止打开',
            fix: '仅允许打开 https:// 或本机回环 http://127.0.0.1 / http://localhost 授权地址，请检查服务端配置。',
          }
          return
        }
        // 授权窗口需要保留 opener：主站扫码回跳与本机成功页据此通知并自动关闭。
        // 后端已生成同源隔离的授权地址，且回调页不读取 opener DOM；不要用 noopener 切断这条闭环。
        window.open(safeUrl, '_blank')
      } catch (e) {
        this.error = e?.msg || '登录发起失败，请检查后端服务'
        this.errorDetail = e?.type ? e : null
        return
      }
      this.status = 'pending'
      this._pollDeadline = Date.now() + LOGIN_TIMEOUT
      this._startPolling()
    },

    _startPolling() {
      this._stopPolling()
      const gen = this._pollGen
      // 串行轮询（递归 setTimeout 而非 setInterval）：单次请求慢于 1s 时不会叠加并发，
      // 避免多次 loadStatus 同时在途导致状态乱序与请求堆积。
      const tick = async () => {
        if (gen !== this._pollGen) return
        const d = await this.loadStatus()
        if (gen !== this._pollGen) return
        if (d.linked) {
          this._stopPolling()
          return
        }
        if (Date.now() > this._pollDeadline) {
          this._stopPolling()
          this.error = '授权等待超时，请重试'
          return
        }
        if (d.status === 'unlinked') {
          // 用户拒绝授权：停止轮询，保留提示
          this._stopPolling()
          return
        }
        this._pollTimer = setTimeout(tick, POLL_INTERVAL)
      }
      this._pollTimer = setTimeout(tick, POLL_INTERVAL)
    },

    _stopPolling() {
      this._pollGen += 1
      if (this._pollTimer) {
        clearTimeout(this._pollTimer)
        this._pollTimer = null
      }
    },

    /** 组件卸载时释放轮询定时器（防定时器泄漏与卸载后写状态）。 */
    dispose() {
      this._stopPolling()
    },

    /** 退出本机。递增单次请求序号：在途 /status 的迟到响应据此作废，
     *  不再把刚刚退出的账号重新写回 linked（后端亦按世代丢弃迟到写回）。 */
    async logout() {
      this._stopPolling()
      this._statusSeq += 1
      let ok = true
      let failErr = null
      try {
        await api.post(`${API}/logout`)
      } catch (e) {
        ok = false
        failErr = e
      }
      // 后端没清掉就谎报已退出，会让下一次状态读取又把账号显示回来（已复现）。
      // 这里如实告知，仍清理本地显示态，由用户决定是否重试。
      this.error = ok ? '' : (failErr?.msg || '退出登录请求失败，账号可能仍处于登录状态，请重试')
      this.errorDetail = ok ? null : (failErr?.type ? failErr : null)
      this.profile = {}
      this.status = 'unlinked'
    },

    /** 退出其他设备：返回 {revoked: [...]}；失败抛 ApiError。 */
    async logoutOthers() {
      return api.post(`${API}/logout-others`)
    },
  },
})
