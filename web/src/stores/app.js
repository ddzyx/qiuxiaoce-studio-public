/**
 * 全局应用状态：运行模式、全局顶栏指标（GET /api/system/metrics）、侧栏折叠、模型切换弹窗、当前任务态。
 *
 * 公开状态与方法：
 * readonly, loadMode(), globalMetrics, refreshMetrics(),
 * modelSwitcherOpen, openModelSwitcher(), closeModelSwitcher()。
 * 同时保留 showModelSwitcher getter 以兼容 ModelSwitcherModal.vue。
 */
import { defineStore } from 'pinia'
import { api, setRuntimeMode } from '../api/client'

export const useAppStore = defineStore('app', {
  state: () => ({
    /** 左侧栏是否折叠 */
    sidebarFolded: false,
    /** 当前进行中任务描述（顶栏状态区展示，空串=空闲） */
    activeTask: '',
    /** 是否打开模型快速切换/自定义配置弹窗 */
    modelSwitcherOpen: false,
    /** 运行模式：normal（完整功能） */
    mode: 'normal',
    /** 是否只读模式（true 时写操作入口禁用） */
    readonly: false,
    /** 下载地址（仅当后端模式返回时保留） */
    downloadUrl: '',
    /** 源码仓库地址 */
    repoUrl: '',
    /** 是否已成功读到运行模式 */
    modeLoaded: false,
    /**
     * 顶栏全局指标（2026-10-07 零假数字原则：初值一律未知，不写固定样例）。
     */
    globalMetrics: {
      accuracy: null,
      pendingCount: 0,
      providerLabel: '',
      isCloud: null,
      creditsText: null,
      todayCreditsUsed: 0,
      todayCreditsSaved: 0,
      todayCloudCalls: 0,
      engineModel: '',
      nearestDate: '',
      primarySourceId: '',
      metered: false,
    },
    /** 最近一次指标拉取状态 */
    metricsLoaded: false,
  }),
  getters: {
    /** 兼容 ModelSwitcherModal.vue 的属性名 */
    showModelSwitcher: (state) => state.modelSwitcherOpen,
    /** 只读写操作禁用提示 */
    readonlyHint: (state) =>
      state.readonly
        ? '当前为只读模式：不可执行修改操作'
        : '',
  },
  actions: {
    /** 切换侧栏折叠态 */
    toggleSidebar() {
      this.sidebarFolded = !this.sidebarFolded
    },
    /** 打开全局模型切换与配置弹窗 */
    openModelSwitcher() {
      this.modelSwitcherOpen = true
    },
    /** 关闭全局模型切换与配置弹窗 */
    closeModelSwitcher() {
      this.modelSwitcherOpen = false
    },
    /**
     * 读取运行模式并同步到 api/client.js；失败保持 normal 可写模式，不阻塞启动。
     * @returns {Promise<void>}
     */
    async loadMode() {
      try {
        const data = await api.get('/api/system/mode')
        this.mode = String(data?.mode || 'normal')
        this.readonly = !!data?.readonly
        this.downloadUrl = String(data?.download_url || '')
        this.repoUrl = String(data?.repo_url || '')
        this.modeLoaded = true
      } catch {
        this.mode = 'normal'
        this.readonly = false
        this.modeLoaded = false
      }
      setRuntimeMode({
        mode: this.mode,
        readonly: this.readonly,
        downloadUrl: this.downloadUrl,
        repoUrl: this.repoUrl,
      })
    },
    /**
     * 刷新顶栏全局指标（GET /api/system/metrics）。
     * 零假数字原则：接口异常或字段缺失时保留 null/'暂无'，不编造样例数值。
     * @returns {Promise<object|null>}
     */
    async refreshMetrics() {
      try {
        const d = await api.get('/api/system/metrics')
        if (!d || typeof d !== 'object') return null

        // 准确率：后端可能给格式化串 '68.5%'、小数 0.685 或百分数 68.5，或 null
        let accuracy = null
        if (typeof d.accuracy === 'string' && d.accuracy.trim()) {
          accuracy = d.accuracy.trim()
        } else if (typeof d.accuracy === 'number' && Number.isFinite(d.accuracy)) {
          const pct = d.accuracy <= 1 && d.accuracy > 0 ? d.accuracy * 100 : d.accuracy
          accuracy = `${pct.toFixed(1)}%`
        } else if (typeof d.accuracy_rate === 'number' && Number.isFinite(d.accuracy_rate)) {
          const pct = d.accuracy_rate <= 1 && d.accuracy_rate > 0 ? d.accuracy_rate * 100 : d.accuracy_rate
          accuracy = `${pct.toFixed(1)}%`
        } else if (typeof d.hit_rate === 'number' && Number.isFinite(d.hit_rate)) {
          const pct = d.hit_rate <= 1 && d.hit_rate > 0 ? d.hit_rate * 100 : d.hit_rate
          accuracy = `${pct.toFixed(1)}%`
        }

        const isCloud =
          d.is_cloud != null
            ? Boolean(d.is_cloud)
            : d.isCloud != null
              ? Boolean(d.isCloud)
              : d.metered != null
                ? Boolean(d.metered)
                : null

        const credRaw = d.credits_remaining ?? d.credits
        let creditsText = null
        if (typeof d.credits_text === 'string' && d.credits_text.trim()) {
          creditsText = d.credits_text.trim()
        } else if (isCloud && credRaw != null && Number.isFinite(Number(credRaw))) {
          creditsText = `${Number(credRaw).toLocaleString()} 点`
        }

        this.globalMetrics = {
          accuracy,
          pendingCount: Number(d.pending_count ?? d.pendingCount ?? 0) || 0,
          providerLabel: String(
            d.provider_label ?? d.providerLabel ?? d.datasource_label ?? d.datasource ?? '',
          ).trim(),
          isCloud,
          creditsText,
          todayCreditsUsed: Number(d.today_credits_used ?? 0) || 0,
          todayCreditsSaved: Number(d.today_credits_saved ?? 0) || 0,
          todayCloudCalls: Number(d.today_cloud_calls ?? 0) || 0,
          engineModel: String(
            d.engine_model ?? d.engineModel ?? d.default_model ?? d.model_main ?? '',
          ).trim(),
          nearestDate: String(d.nearest_date ?? d.nearestDate ?? '').trim(),
          primarySourceId: String(d.provider_id ?? d.primary_source ?? d.primarySource ?? '').trim(),
          metered: Boolean(d.metered ?? isCloud),
        }
        this.metricsLoaded = true
        return this.globalMetrics
      } catch {
        // 读取失败保持当前未知态，不使用假数据兜底
        return null
      }
    },
  },
})
