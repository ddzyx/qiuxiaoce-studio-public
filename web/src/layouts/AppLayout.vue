<!--
  球小策 Studio 主框架布局（AppLayout.vue · V5 绿茵精工版）

  所属模块：web/src/layouts。
  职责：
  1. 渲染 V5 毛玻璃顶栏（双件套品牌标识、核心指标磨砂胶囊带、任务状态、「交给 AI」、离线指南、事件提醒与账号入口）；
  2. 渲染左侧可折叠、支持拖拽自定义排序与恢复默认的导航栏（核心工作区 + 二次开发指南 + 插件侧栏插槽）与移动端底部磨砂 TabBar；
  3. 管理全局健康自检提示条、模型切换器、新手接入引导与离线指南抽屉。
-->
<template>
  <div class="layout">
    <!-- 顶栏：品牌 + 全局指标带 + 任务状态 + 交给 AI + 离线指南 + 事件提醒 + 账号入口 -->
    <header class="topbar">
      <RouterLink
        to="/chat"
        class="brand"
        title="返回首页"
        aria-label="球小策 Studio 返回首页"
        @click="goHome"
      >
        <QxcBrandLockup size="sm" compact-mobile />
      </RouterLink>

      <!-- 全局顶部核心指标与状态带 -->
      <nav class="topbar-center" aria-label="全局核心指标">
        <div class="topbar-track">
          <button
            type="button"
            class="topbar-pill accent"
            title="研判命中统计：点击进入复盘校准"
            @click="router.push('/review?tab=calibration')"
          >
            <QxcIcon name="dim-direction" size="14" class="pill-ico" />
            <span class="pill-label">准确率</span>
            <b class="tabular">{{ globalMetrics.accuracy ?? '暂无' }}</b>
          </button>

          <button
            type="button"
            class="topbar-pill"
            :class="{ warn: (globalMetrics.pendingCount || 0) > 0 }"
            title="赛前冻结判断待结算数量：点击查看"
            @click="router.push('/review?tab=judgments')"
          >
            <QxcIcon name="studio-time" size="14" class="pill-ico" />
            <span class="pill-label">待结算</span>
            <b class="tabular">{{ globalMetrics.pendingCount ?? 0 }} 场</b>
          </button>

          <button
            type="button"
            class="topbar-pill"
            title="足球数据源模式：点击进入设置"
            @click="router.push('/settings?tab=datasource')"
          >
            <QxcIcon name="studio-cloud" size="14" class="pill-ico" />
            <span class="dot-live" :class="{ offline: globalMetrics.isCloud === false }" />
            <span class="pill-label">数据源</span>
            <b>{{ globalMetrics.providerLabel || '暂无' }}</b>
          </button>

          <button
            type="button"
            class="topbar-pill"
            :class="{ warn: (globalMetrics.todayCreditsUsed || 0) > 0 }"
            :title="globalMetrics.todayCreditsUsed > 0
              ? `开放平台剩余点数与今日消耗（今日实扣 ${globalMetrics.todayCreditsUsed} 点，缓存省 ${globalMetrics.todayCreditsSaved} 点）：点击查看点数日志`
              : '开放平台账户可用点数与今日消耗日志：点击查看明细'"
            @click="router.push('/review?tab=ledger')"
          >
            <QxcIcon name="points-coin" size="14" class="pill-ico" />
            <span class="pill-label">点数</span>
            <b class="tabular">{{ globalMetrics.creditsText ?? '暂无' }}</b>
            <em v-if="globalMetrics.todayCreditsUsed > 0" class="pill-today tabular">今日 -{{ globalMetrics.todayCreditsUsed }}</em>
          </button>

          <button
            type="button"
            class="topbar-pill"
            title="核心推演引擎：点击直接快速切换或配置大模型"
            @click="onEnginePillClick"
          >
            <QxcIcon name="studio-cpu" size="14" class="pill-ico" />
            <span class="pill-label">引擎</span>
            <b>{{ globalMetrics.engineModel || '未配置' }}</b>
          </button>
        </div>
      </nav>

      <div class="task-status" :class="{ idle: !app.activeTask }">
        <span v-if="app.activeTask" class="task-pulse" aria-hidden="true"></span>
        <span>{{ app.activeTask || '空闲' }}</span>
      </div>

      <!-- 右侧操作区 -->
      <div class="topbar-actions">
        <!-- 数据隐私实时状态胶囊（点击查看透明数据去向） -->
        <div class="privacy-wrap">
          <button
            class="privacy-pill-btn"
            :class="`tone-${privacyStatus.tone || 'emerald'}`"
            type="button"
            :title="`数据隐私状态：${privacyStatus.label}（点击查看流向明细）`"
            :aria-label="`数据隐私状态：${privacyStatus.label}`"
            @click="onPrivacyPillClick"
          >
            <QxcIcon :name="privacyToneIcon" size="14" />
            <span class="privacy-pill-text">{{ privacyStatus.label }}</span>
          </button>
          <div v-if="showPrivacyPopover" class="privacy-popover" role="dialog" aria-label="数据隐私与流向明细">
            <div class="pp-head">
              <b>数据隐私与流向状态</b>
              <span class="qxc-pill" :class="privacyPillToneClass">{{ privacyStatus.label }}</span>
            </div>
            <p class="pp-summary">{{ privacyStatus.summary }}</p>
            <ul class="pp-list">
              <li v-for="it in privacyStatus.items" :key="it.key" class="pp-row">
                <span class="pp-dot" :class="{ cloud: it.is_cloud }" />
                <div class="pp-info">
                  <b>{{ it.title }}</b>
                  <span>{{ it.destination }}</span>
                </div>
              </li>
              <li v-if="privacyStatus.remote_sync" class="pp-row">
                <span class="pp-dot" />
                <div class="pp-info">
                  <b>{{ privacyStatus.remote_sync.title }}</b>
                  <span>{{ privacyStatus.remote_sync.destination }}</span>
                </div>
              </li>
            </ul>
            <div class="pp-foot">
              <button type="button" class="qxc-btn qxc-btn-sm" @click="openPrivacySettings">管理隐私与云同步</button>
              <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="openLegalReadonly">查看协议与隐私声明</button>
            </div>
          </div>
        </div>

        <!-- AI 管家全局抽屉入口 -->
        <button
          class="ai-helper-btn"
          type="button"
          title="打开内置 AI 管家（对话自修 / 高优先级知识库 / 保活与升级 / 外部 AI 兜底）"
          @click="ops.openDrawer('chat')"
        >
          <QxcIcon name="insight-spark" size="15" />
          <span class="ai-helper-btn-text">AI 管家</span>
        </button>

        <!-- 独立应急救援台外链入口 -->
        <a
          class="docs-btn rescue-btn"
          :href="rescueUrl"
          target="_blank"
          rel="noopener noreferrer"
          title="打开独立零依赖应急救援控制台（主程序崩溃时仍可快照回滚或应急 AI 修复）"
        >
          <QxcIcon name="social-open-audit" size="15" />
          <span class="docs-btn-text">应急救援</span>
        </a>

        <!-- 离线指南抽屉入口 -->
        <button
          class="docs-btn"
          type="button"
          title="查看离线使用指南与接入文档"
          @click="openOfflineDocs('')"
        >
          <QxcIcon name="studio-book" size="15" />
          <span class="docs-btn-text">离线指南</span>
        </button>

        <!-- 事件提醒（自动结算出新结果 / 云同步失败）：未读才显红点 -->
        <div class="notice-wrap">
          <button
            class="notice-btn"
            type="button"
            :class="{ unread: totalUnread > 0 }"
            :title="totalUnread ? `${totalUnread} 条未读提醒` : '暂无未读提醒'"
            :aria-label="`事件提醒，未读 ${totalUnread} 条`"
            @click="showNotices = !showNotices"
          >
            <QxcIcon name="studio-bell" size="16" />
            <span v-if="totalUnread > 0" class="notice-badge">{{ totalUnread }}</span>
          </button>
          <div v-if="showNotices" class="notice-panel" role="dialog" aria-label="事件提醒列表">
            <div class="np-head">
              <span>提醒与公告</span>
              <button v-if="totalUnread > 0" type="button" class="np-read" @click="markAllSeen">全部已读</button>
            </div>
            <p v-if="!bellRemoteNotices.length && !notices.items.length" class="np-empty">暂无新提醒</p>
            <button
              v-for="rn in bellRemoteNotices"
              :key="`rn-${rn.id}`"
              type="button"
              class="np-item np-remote"
              @click="openRemoteNotice(rn)"
            >
              <div class="np-top">
                <span class="np-remote-tag">{{ rn.type === 'critical' ? '紧急公告' : '官方公告' }}</span>
                <b>{{ rn.title }}</b>
              </div>
              <span class="np-detail">{{ rn.content }}</span>
            </button>
            <button v-for="n in notices.items" :key="n.kind" type="button" class="np-item" @click="openNotice(n)">
              <b>{{ n.title }}</b>
              <span class="np-detail">{{ n.detail }}</span>
              <span class="np-time">{{ fmtTime(n.at) }}</span>
            </button>
          </div>
        </div>

        <!-- 账号入口 -->
        <button
          v-if="!auth.linked"
          class="login-btn"
          type="button"
          :title="auth.status === 'pending' ? '等待授权中，可点击重新发起' : '使用球小策账号登录（可选，用于云端数据源与同步）'"
          @click="auth.login()"
        >
          <QxcIcon name="nav-mine" size="15" />
          <span>{{ auth.status === 'pending' ? '重新登录' : '登录' }}</span>
        </button>
        <div v-else class="login-btn linked" :title="`点击退出：${auth.profile.display_name}`" @click="onLogout">
          <span v-if="safeAvatarUrl && !avatarLoadFailed" class="avatar">
            <img :src="safeAvatarUrl" alt="" referrerpolicy="no-referrer" @error="avatarLoadFailed = true" />
          </span>
          <span v-else-if="avatarInitial" class="avatar avatar-initial" aria-hidden="true">{{ avatarInitial }}</span>
          <QxcIcon v-else name="nav-mine" size="15" />
          <span class="login-name">{{ auth.profile.display_name || '已登录' }}</span>
        </div>
      </div>
    </header>

    <!-- 版本更新横幅（离线不显示） -->
    <UpdateBanner />

    <!-- 远端 Ed25519 签名公告条与重要启动弹窗 -->
    <RemoteNoticeBar :legal-accepted="legalState.accepted" @loaded="onRemoteConfigLoaded" />

    <!-- 自检提示条：领域库/模型网关/数据服务/云同步出问题时显式提示并可一键跳转 -->
    <div v-if="banner" class="health-banner" :class="banner.level" role="status">
      <QxcIcon
        :name="banner.level === 'error' ? 'studio-alert' : 'studio-info'"
        size="14"
        mount="tinted"
        :tone="banner.level === 'error' ? 'rose' : 'gold'"
      />
      <span class="hb-tag">{{ banner.level === 'error' ? '需要处理' : '注意' }}</span>
      <b class="hb-title">{{ banner.title }}</b>
      <span class="hb-detail">{{ banner.detail }}</span>
      <div class="hb-ops">
        <button v-if="banner.action" type="button" class="hb-act" @click="goAction(banner.action, banner.key)">去处理</button>
        <button type="button" class="hb-act" @click="diagnoseBanner">AI 管家诊断</button>
        <a class="hb-act hb-rescue" :href="rescueUrl" target="_blank" rel="noopener noreferrer">应急救援台</a>
        <button type="button" class="hb-recheck" :disabled="checking" @click="recheck">
          {{ checking ? '检查中…' : '重新检查' }}
        </button>
        <button type="button" class="hb-copy" title="复制自检问题的完整信息（含 msg/fix/当前路由），可直接粘贴给 AI 排查" @click="copyBannerReport">
          {{ bannerCopied ? '已复制 ✓' : '复制给 AI' }}
        </button>
        <button type="button" class="hb-close" aria-label="本次忽略" @click="dismissed = banner.key">忽略</button>
      </div>
    </div>

    <div class="body">
      <!-- 左侧导航：核心工作区 + 二次开发指南（支持拖拽排序，展开=图标+文字，收起=图标） -->
      <aside class="sidebar" :class="{ open: sidebarOpen }">
        <nav class="menu" aria-label="主导航">
          <RouterLink
            v-for="item in menuItems"
            :key="item.to"
            :to="item.to"
            draggable="true"
            class="menu-item"
            :class="{
              'is-dragging': draggingKey === item.to,
              'drop-before': dropTargetKey === item.to && dropPosition === 'before',
              'drop-after': dropTargetKey === item.to && dropPosition === 'after',
            }"
            active-class="active"
            :title="sidebarOpen ? `${item.label}（可拖拽排序）` : item.label"
            :aria-label="item.label"
            @dragstart="onMenuDragStart($event, item.to)"
            @dragover.prevent="onMenuDragOver($event, item.to)"
            @drop.prevent="onMenuDrop($event, item.to)"
            @dragend="onMenuDragEnd"
            @click.capture="onMenuItemClick"
          >
            <QxcIcon :name="item.icon" size="16" mount="tinted" class="menu-ico" />
            <span class="menu-label">{{ item.label }}</span>
            <span class="menu-drag-handle" aria-hidden="true">
              <svg viewBox="0 0 12 12" width="12" height="12" fill="currentColor">
                <circle cx="4" cy="2.5" r="1" />
                <circle cx="8" cy="2.5" r="1" />
                <circle cx="4" cy="6" r="1" />
                <circle cx="8" cy="6" r="1" />
                <circle cx="4" cy="9.5" r="1" />
                <circle cx="8" cy="9.5" r="1" />
              </svg>
            </span>
            <span v-if="!sidebarOpen" class="menu-tip" role="tooltip">{{ item.label }}</span>
          </RouterLink>
        </nav>

        <!-- 插件插槽 sidebar：插件面板的侧栏入口 -->
        <nav v-if="pluginSidebarEntries.length" class="menu plugin-menu" aria-label="插件面板">
          <RouterLink
            v-for="item in pluginSidebarEntries"
            :key="`${item.pluginId}:${item.title}`"
            :to="`/p/${item.pluginId}/`"
            class="menu-item"
            active-class="active"
            :title="item.title"
            :aria-label="item.title"
          >
            <QxcIcon name="nav-tools" size="16" mount="tinted" class="menu-ico" />
            <span class="menu-label">{{ item.title }}</span>
            <span v-if="!sidebarOpen" class="menu-tip" role="tooltip">{{ item.title }}</span>
          </RouterLink>
        </nav>

        <button
          v-if="sidebarOpen && isCustomMenuOrder"
          type="button"
          class="sidebar-reset-order"
          title="将左侧导航恢复为默认顺序"
          @click="resetMenuOrder"
        >
          <QxcIcon name="ui-refresh" size="13" />
          <span>恢复默认排序</span>
        </button>

        <button
          type="button"
          class="sidebar-fold"
          :aria-label="sidebarOpen ? '收起导航' : '展开导航'"
          :title="sidebarOpen ? '点击收起侧栏' : '点击展开侧栏'"
          @click="toggleSidebar"
        >
          <template v-if="sidebarOpen">
            <QxcIcon name="studio-chevron-left" size="16" />
            <span class="fold-text">收起导航</span>
          </template>
          <template v-else>
            <QxcIcon name="studio-chevron-right" size="16" />
          </template>
        </button>
      </aside>

      <!-- 主区：多视图 -->
      <main class="main">
        <RouterView />
      </main>
    </div>

    <!-- 移动端专属底部 TabBar 导航 -->
    <nav class="mobile-tabbar" aria-label="移动端导航">
      <RouterLink
        v-for="item in mobileNavItems"
        :key="item.to"
        :to="item.to"
        class="tab-item"
        active-class="active"
      >
        <QxcIcon :name="item.icon" size="18" class="tab-ico" />
        <span class="tab-text">{{ item.label }}</span>
      </RouterLink>
    </nav>

    <!-- 离线使用指南抽屉 -->
    <OfflineDocsDrawer :open="docsOpen" :initial-slug="docsInitialSlug" @close="docsOpen = false" />

    <!-- 工作区与项目文件预览导出抽屉 -->
    <WorkspaceFileDrawer />

    <!-- 全局快捷模型切换与自定义配置弹窗 -->
    <ModelSwitcherModal @model-changed="onModelChanged" />

    <!-- 纯小白 3 步大模型配置引导弹窗 -->
    <LlmOnboardingModal
      :open="onboardingOpen"
      @close="onboardingOpen = false"
      @configured="onOnboardingConfigured"
      @open-ai-helper="openAiHelper('llm', { closeOnboarding: true })"
    />

    <!-- 首次合意协议弹窗（使用协议 + 隐私声明 + MIT 开源许可 + 合规限制，只弹一次，支持设置页只读回看） -->
    <LegalConsentModal
      :open="legalOpen"
      :mode="legalMode"
      :current-version="legalState.current_version || '2026.11'"
      :accepted-at="legalState.accepted_at || 0"
      @accepted="onLegalAccepted"
      @close="legalOpen = false"
    />

    <!-- 首次点击登录前引导（非必须登录提醒 + 使用隐私协议确认，只弹一次） -->
    <LoginConsentModal
      :open="auth.loginGuideOpen"
      @cancel="auth.cancelLoginGuide()"
      @confirm="auth.confirmLoginGuide()"
      @open-workbench-legal="openLegalReadonly"
    />

    <!-- 内置 AI 管家全局抽屉 -->
    <AiButlerDrawer />

    <!-- 「交给 AI」4 场景任务书弹窗（兼容入口） -->
    <AiHelperModal
      :open="aiHelperOpen"
      :initial-tab="aiHelperTab"
      @close="aiHelperOpen = false"
    />

    <!-- 插件通知 -->
    <HostToastStack />
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import QxcBrandLockup from '../components/common/QxcBrandLockup.vue'
import QxcIcon from '../components/common/QxcIcon.vue'
import { useAppStore } from '../stores/app'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'
import { useOpsStore } from '../stores/ops'
import { useDevStore } from '../stores/dev'
import { applyWallpaper } from '../utils/wallpaper'
import { sanitizeHttpUrl } from '../utils/safeUrl'
import { api } from '../api/client'
import { copyErrorReport, setAiContext } from '../utils/errorReport'
import ModelSwitcherModal from '../components/common/ModelSwitcherModal.vue'
import LlmOnboardingModal from '../components/common/LlmOnboardingModal.vue'
import LegalConsentModal from '../components/common/LegalConsentModal.vue'
import LoginConsentModal from '../components/common/LoginConsentModal.vue'
import AiButlerDrawer from '../components/common/AiButlerDrawer.vue'
import AiHelperModal from '../components/common/AiHelperModal.vue'
import UpdateBanner from '../components/common/UpdateBanner.vue'
import RemoteNoticeBar from '../components/common/RemoteNoticeBar.vue'
import OfflineDocsDrawer from '../components/OfflineDocsDrawer.vue'
import WorkspaceFileDrawer from '../components/common/WorkspaceFileDrawer.vue'
import HostToastStack from '../plugin-host/HostToastStack.vue'
import { hostState } from '../plugin-host/index'

const app = useAppStore()
const auth = useAuthStore()
const chat = useChatStore()
const ops = useOpsStore()
const dev = useDevStore()
const router = useRouter()
const rescueUrl = computed(() => sanitizeHttpUrl(ops.status?.rescue_url) || 'http://127.0.0.1:8629')
const avatarLoadFailed = ref(false)
/** 经 http/https 白名单校验的账号头像地址；非法协议回退空串走默认首字母头像 */
const safeAvatarUrl = computed(() => sanitizeHttpUrl(auth.profile?.avatar_url || auth.account?.avatar))
const avatarInitial = computed(() => {
  const name = String(auth.profile?.display_name || auth.account?.nickname || '').trim()
  return name ? Array.from(name)[0].toUpperCase() : '我'
})
watch(safeAvatarUrl, () => {
  avatarLoadFailed.value = false
})

const { globalMetrics } = storeToRefs(app)
const docsOpen = ref(false)
const docsInitialSlug = ref('')

function openOfflineDocs(slug = '') {
  docsInitialSlug.value = String(slug || '')
  docsOpen.value = true
}

function onOpenOfflineDocsEvent(e) {
  openOfflineDocs(String(e?.detail?.slug || ''))
}
const onboardingOpen = ref(false)
const legalOpen = ref(false)
const legalMode = ref('consent')
const legalState = ref({ accepted: true, current_version: '2026.11', accepted_at: 0 })
const pendingOnboardingAfterConsent = ref(false)
const showPrivacyPopover = ref(false)
const privacyStatus = ref({
  mode: 'pure_local',
  label: '纯本地运行',
  tone: 'emerald',
  summary: '所有研究会话、判断库、备份与密钥仅保存在你自己的电脑内。',
  items: [],
})
const aiHelperOpen = ref(false)
const aiHelperTab = ref('troubleshoot')
const onboardingAutoChecked = ref(false)

const privacyToneIcon = computed(() => {
  if (privacyStatus.value.tone === 'amber') return 'studio-cloud'
  if (privacyStatus.value.tone === 'blue') return 'studio-sync'
  return 'access-lock'
})

const privacyPillToneClass = computed(() => {
  if (privacyStatus.value.tone === 'amber') return 'gold'
  if (privacyStatus.value.tone === 'blue') return 'blue'
  return 'emerald'
})

function onPrivacyPillClick() {
  showNotices.value = false
  showPrivacyPopover.value = !showPrivacyPopover.value
  if (showPrivacyPopover.value) loadPrivacyStatus()
}

function openPrivacySettings() {
  showPrivacyPopover.value = false
  router.push('/settings?tab=backup')
}

function openLegalReadonly() {
  showPrivacyPopover.value = false
  legalMode.value = 'readonly'
  legalOpen.value = true
}

async function loadPrivacyStatus() {
  try {
    const data = await api.get('/api/system/privacy-status')
    if (data && typeof data === 'object' && data.label) {
      privacyStatus.value = data
    }
  } catch {
    // 静默回退
  }
}

async function checkLegalConsent() {
  try {
    const data = await api.get('/api/system/legal-consent')
    if (data && typeof data === 'object') {
      legalState.value = data
      if (!data.accepted) {
        legalMode.value = 'consent'
        legalOpen.value = true
      } else {
        try {
          localStorage.setItem('qxc_legal_consent_ver', data.current_version || '2026.11')
        } catch {
          // 忽略禁用本地存储
        }
      }
    }
  } catch {
    // 若检查失败，仅在本地从未确认过时再兜底不阻塞主界面
  }
}

function onLegalAccepted(res) {
  if (res && typeof res === 'object') {
    legalState.value = res
  } else {
    legalState.value = { ...legalState.value, accepted: true }
  }
  legalOpen.value = false
  if (pendingOnboardingAfterConsent.value) {
    pendingOnboardingAfterConsent.value = false
    onboardingOpen.value = true
  }
}

function openAiHelper(tab = 'troubleshoot', { closeOnboarding = false } = {}) {
  if (closeOnboarding) onboardingOpen.value = false
  app.closeModelSwitcher()
  ops.openDrawer('external', { externalTab: tab || 'troubleshoot' })
}

function goHome() {
  ops.closeDrawer()
  docsOpen.value = false
  if (!chat.running) {
    chat.currentId = null
  }
}

function onEnginePillClick() {
  if (!globalMetrics.value.engineModel) {
    onboardingOpen.value = true
    return
  }
  app.openModelSwitcher()
}

async function onOnboardingConfigured() {
  onboardingOpen.value = false
  await recheck()
}

function onOpenAiHelperEvent(e) {
  const tab = e?.detail?.tab || 'llm'
  openAiHelper(tab, { closeOnboarding: true })
}

function onOpenOnboardingEvent() {
  app.closeModelSwitcher()
  aiHelperOpen.value = false
  onboardingOpen.value = true
}

// 左侧菜单展开状态：默认展开
const SIDEBAR_STORAGE_KEY = 'qxc-sidebar-open'
const sidebarOpen = ref(localStorage.getItem(SIDEBAR_STORAGE_KEY) === '0' ? false : true)

function toggleSidebar() {
  sidebarOpen.value = !sidebarOpen.value
  localStorage.setItem(SIDEBAR_STORAGE_KEY, sidebarOpen.value ? '1' : '0')
}

async function onModelChanged(newModelId) {
  if (newModelId) {
    app.globalMetrics.engineModel = newModelId
  }
  await Promise.all([
    app.refreshMetrics(),
    ops.refreshStatus(),
    dev.refreshStatus(),
  ])
  await loadChecks('quick')
}

/** 自检与提醒：quick 本地先出结果，deep（探活数据服务）延后跑 */
const checks = ref(null)
const notices = ref({ items: [], unread: 0 })
const dismissed = ref('')
const showNotices = ref(false)
const checking = ref(false)
const checksRequestId = ref('')
let timer = null
let deepTimer = null

const banner = computed(() => {
  const issue = (checks.value?.issues || [])[0]
  if (!issue || issue.key === dismissed.value) return null
  return issue
})

const ACTION_PATH = { settings: '/settings?tab=doctor', data: '/data', review: '/review?tab=judgments' }
const CHECK_ITEM_ROUTES = {
  engine_config: '/settings?tab=llm',
  datasources: '/settings?tab=datasource',
  sync: '/settings?tab=backup',
  settle: '/review?tab=judgments',
  mcp: '/data',
}

function goAction(action, checkId = '') {
  if (checkId === 'engine_config' && !globalMetrics.value.engineModel) {
    onboardingOpen.value = true
    return
  }
  router.push(CHECK_ITEM_ROUTES[checkId] || ACTION_PATH[action] || '/settings?tab=doctor')
}

const bannerCopied = ref(false)

function bannerAsError() {
  if (!banner.value) return null
  const fix = banner.value.fix
    || (banner.value.action === 'settings'
      ? '点「去处理」进入「系统设置 · 自检诊断」，按提示补齐凭据/模型接入后点「重新检查」。'
      : banner.value.action
        ? '点「去处理」进入对应页面修正后点「重新检查」。'
        : '按提示修正后点「重新检查」；本机自检接口：GET /api/system/checks?depth=deep。')
  return {
    msg: `${banner.value.title}：${banner.value.detail || '（后端未给出详情）'}`,
    fix,
    type: `SELF_CHECK_${String(banner.value.key || 'unknown').toUpperCase()}`,
    retryable: true,
    requestId: checksRequestId.value,
    raw: { check: banner.value },
    method: 'GET',
    path: '/api/system/checks',
  }
}

async function copyBannerReport() {
  const ok = await copyErrorReport(bannerAsError(), {
    route: window.location.pathname + window.location.search,
  })
  bannerCopied.value = ok
  if (ok) setTimeout(() => (bannerCopied.value = false), 2500)
}

function diagnoseBanner() {
  const err = bannerAsError()
  if (err) {
    ops.diagnoseError(err, { route: window.location.pathname + window.location.search })
  }
}

function fmtTime(ts) {
  if (!ts) return ''
  return new Date(ts * 1000).toLocaleString('zh-CN', {
    hour12: false,
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

async function loadChecks(depth = 'quick') {
  checking.value = true
  try {
    const env = await api.request('GET', '/api/system/checks', { query: { depth } })
    checks.value = env.data
    checksRequestId.value = env.request_id || ''
    if (!onboardingAutoChecked.value) {
      onboardingAutoChecked.value = true
      const hasEngineErr = (env.data?.issues || []).some(
        (i) => i.key === 'engine_config' && i.level === 'error',
      )
      let skipped = false
      try {
        skipped = sessionStorage.getItem('qxc_llm_onboarding_skipped') === '1'
      } catch {
        skipped = false
      }
      if (hasEngineErr && !skipped) {
        if (legalOpen.value || !legalState.value.accepted) {
          pendingOnboardingAfterConsent.value = true
        } else {
          onboardingOpen.value = true
        }
      }
    }
  } catch {
    // 自检自身失败不弹错
  } finally {
    checking.value = false
  }
}

async function loadAiContext() {
  try {
    const data = await api.get('/api/system/ai-context')
    if (data) setAiContext(data)
  } catch {
    // AI 上下文拉取失败静默，不影响主流程
  }
}

async function loadNotices() {
  try {
    const data = await api.get('/api/system/notices')
    notices.value = {
      items: Array.isArray(data?.items) ? data.items : [],
      unread: Number(data?.unread || 0),
    }
  } catch {
    // 提醒拉取失败静默
  }
}

async function markedSeen(kind) {
  try {
    const data = await api.post(`/api/system/notices/${kind}/seen`)
    notices.value = {
      items: Array.isArray(data?.items) ? data.items : [],
      unread: Number(data?.unread || 0),
    }
  } catch {
    // 标记失败静默
  }
}

async function openNotice(item) {
  showNotices.value = false
  goAction(item.action)
  await markedSeen(item.kind)
}

const REMOTE_BELL_SEEN_KEY = 'qxc-remote-bell-seen'
const remoteNotices = ref([])
const remoteBellSeenIds = ref((() => {
  try {
    const raw = JSON.parse(localStorage.getItem(REMOTE_BELL_SEEN_KEY) || '[]')
    return Array.isArray(raw) ? raw.map(String) : []
  } catch {
    return []
  }
})())

const bellRemoteNotices = computed(() =>
  remoteNotices.value.filter((n) => !Array.isArray(n.display) || n.display.includes('bell'))
)

function onRemoteConfigLoaded(cfg) {
  remoteNotices.value = Array.isArray(cfg?.notices) ? cfg.notices : []
}

function markRemoteBellSeen(ids) {
  const next = Array.from(new Set([...remoteBellSeenIds.value, ...ids.map(String)])).slice(-100)
  remoteBellSeenIds.value = next
  try {
    localStorage.setItem(REMOTE_BELL_SEEN_KEY, JSON.stringify(next))
  } catch {
    // 忽略受限存储
  }
}

function openRemoteNotice(rn) {
  showNotices.value = false
  if (rn?.id) markRemoteBellSeen([rn.id])
  window.dispatchEvent(new CustomEvent('qxc:open-remote-notice-modal', { detail: rn }))
}

async function markAllSeen() {
  markRemoteBellSeen(bellRemoteNotices.value.map((n) => n.id).filter(Boolean))
  await Promise.all(notices.value.items.map((n) => markedSeen(n.kind)))
  await loadNotices()
}

async function recheck() {
  await loadChecks('deep')
  await loadNotices()
  await app.refreshMetrics()
}

/** 未读数量（本地提醒 + 未读官方签名公告） */
const totalUnread = computed(() => {
  const localUnread = Number(notices.value?.unread || 0)
  const remoteUnread = bellRemoteNotices.value.filter(
    (n) => !remoteBellSeenIds.value.includes(String(n.id))
  ).length
  return localUnread + remoteUnread
})

function onDocClick(e) {
  const target = e.target
  if (!target || typeof target.closest !== 'function') return
  if (showPrivacyPopover.value && !target.closest('.privacy-wrap')) {
    showPrivacyPopover.value = false
  }
  if (showNotices.value && !target.closest('.notice-wrap')) {
    showNotices.value = false
  }
}

onMounted(async () => {
  applyWallpaper()
  auth.loadStatus()
  app.refreshMetrics()
  ops.refreshStatus()
  loadPrivacyStatus()
  await checkLegalConsent()
  loadChecks('quick')
  loadNotices()
  loadAiContext()
  document.addEventListener('click', onDocClick)
  window.addEventListener('qxc:open-ai-helper', onOpenAiHelperEvent)
  window.addEventListener('qxc:open-llm-onboarding', onOpenOnboardingEvent)
  window.addEventListener('qxc:open-legal-modal', openLegalReadonly)
  window.addEventListener('qxc:open-offline-docs', onOpenOfflineDocsEvent)
  window.addEventListener('qxc:privacy-changed', loadPrivacyStatus)
  deepTimer = setTimeout(() => loadChecks('deep'), 3000)
  timer = setInterval(() => {
    loadChecks('deep')
    loadNotices()
    loadPrivacyStatus()
    app.refreshMetrics()
  }, 300000)
})

onUnmounted(() => {
  auth.dispose()
  document.removeEventListener('click', onDocClick)
  window.removeEventListener('qxc:open-ai-helper', onOpenAiHelperEvent)
  window.removeEventListener('qxc:open-llm-onboarding', onOpenOnboardingEvent)
  window.removeEventListener('qxc:open-legal-modal', openLegalReadonly)
  window.removeEventListener('qxc:open-offline-docs', onOpenOfflineDocsEvent)
  window.removeEventListener('qxc:privacy-changed', loadPrivacyStatus)
  clearInterval(timer)
  clearTimeout(deepTimer)
})

/** 顶栏任务态：由推演运行态驱动 */
const taskLabel = computed(() => {
  if (!chat.running) return ''
  const ev = chat.liveEvents[chat.liveEvents.length - 1]
  const name = ev?.data?.name
  const LABELS = { subagent: '委派子 Agent', send_message: '子 Agent 通信' }
  if (name && LABELS[name]) return `${LABELS[name]}运行中…`
  if (ev?.type === 'agent_spawn') return '子 Agent 协推演中…'
  if (ev?.type === 'plan') return '拆解任务中…'
  if (ev?.type === 'tool_call') return `调用工具 ${name || ''}…`.replace(' …', '…')
  return '深度推演中…'
})
watch(taskLabel, (v) => { app.activeTask = v }, { immediate: true })

async function onLogout() {
  if (window.confirm(`退出登录「${auth.profile.display_name || ''}」？`)) {
    await auth.logout()
    await app.refreshMetrics()
  }
}

// 主导航默认顺序（V2 宝石图标）
const DEFAULT_MENU_ITEMS = [
  { to: '/chat', label: '推演工作区', icon: 'studio-chat' },
  { to: '/data', label: '数据与情报', icon: 'nav-stats' },
  { to: '/review', label: '复盘与账本', icon: 'data-backtest' },
  { to: '/extensions', label: '工坊与插件', icon: 'nav-tools' },
  { to: '/ops', label: 'AI 管家', icon: 'insight-spark' },
  { to: '/settings', label: '系统设置', icon: 'studio-settings' },
  { to: '/dev-guide', label: '二次开发', icon: 'studio-code' },
]

const MENU_ORDER_STORAGE_KEY = 'qxc-sidebar-menu-order'
const DEFAULT_MENU_ORDER = DEFAULT_MENU_ITEMS.map((item) => item.to)
const MENU_ITEM_MAP = new Map(DEFAULT_MENU_ITEMS.map((item) => [item.to, item]))

/** 从 localStorage 读取并合并兼容新增导航项的自定义顺序 */
function loadMenuOrder() {
  try {
    const raw = localStorage.getItem(MENU_ORDER_STORAGE_KEY)
    if (!raw) return [...DEFAULT_MENU_ORDER]
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return [...DEFAULT_MENU_ORDER]
    const seen = new Set()
    const valid = []
    for (const key of parsed) {
      if (typeof key === 'string' && MENU_ITEM_MAP.has(key) && !seen.has(key)) {
        seen.add(key)
        valid.push(key)
      }
    }
    for (const key of DEFAULT_MENU_ORDER) {
      if (!seen.has(key)) valid.push(key)
    }
    return valid
  } catch {
    return [...DEFAULT_MENU_ORDER]
  }
}

/** 将最新侧栏顺序持久化到 localStorage */
function saveMenuOrder(order) {
  try {
    localStorage.setItem(MENU_ORDER_STORAGE_KEY, JSON.stringify(order))
  } catch {
    // 忽略受限存储
  }
}

const menuOrder = ref(loadMenuOrder())
const menuItems = computed(() => menuOrder.value.map((key) => MENU_ITEM_MAP.get(key)).filter(Boolean))
const isCustomMenuOrder = computed(() =>
  menuOrder.value.some((key, idx) => key !== DEFAULT_MENU_ORDER[idx])
)

const draggingKey = ref('')
const dropTargetKey = ref('')
const dropPosition = ref('before')
let justDragged = false
let justDraggedTimer = null

/** 标记拖拽开始：记录被拖菜单路径并写入 DataTransfer */
function onMenuDragStart(e, key) {
  draggingKey.value = key
  dropTargetKey.value = ''
  if (e?.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', key)
  }
}

/** 拖拽悬停某一项时按中线判定插入到目标前/后方 */
function onMenuDragOver(e, key) {
  const sourceKey = draggingKey.value
  if (!sourceKey || sourceKey === key) {
    dropTargetKey.value = ''
    return
  }
  if (e?.dataTransfer) {
    e.dataTransfer.dropEffect = 'move'
  }
  const rect = e?.currentTarget?.getBoundingClientRect?.()
  if (rect) {
    dropPosition.value = e.clientY < rect.top + rect.height / 2 ? 'before' : 'after'
  }
  dropTargetKey.value = key
}

/** 放下后重排数组并持久化，同时短暂拦截点击防止误跳转 */
function onMenuDrop(e, targetKey) {
  const sourceKey = draggingKey.value || e?.dataTransfer?.getData('text/plain') || ''
  const pos = dropPosition.value === 'after' ? 'after' : 'before'
  onMenuDragEnd()
  if (!sourceKey || !targetKey || sourceKey === targetKey || !MENU_ITEM_MAP.has(sourceKey)) {
    return
  }
  const next = menuOrder.value.filter((k) => k !== sourceKey)
  const targetIdx = next.indexOf(targetKey)
  if (targetIdx === -1) return
  const insertIdx = pos === 'after' ? targetIdx + 1 : targetIdx
  next.splice(insertIdx, 0, sourceKey)
  menuOrder.value = next
  saveMenuOrder(next)
  justDragged = true
  if (justDraggedTimer) clearTimeout(justDraggedTimer)
  justDraggedTimer = setTimeout(() => {
    justDragged = false
  }, 100)
}

/** 清理拖拽状态 */
function onMenuDragEnd() {
  draggingKey.value = ''
  dropTargetKey.value = ''
  dropPosition.value = 'before'
}

/** 拖拽刚松手瞬间拦截误触跳转，正常点击不受影响 */
function onMenuItemClick(e) {
  if (!justDragged) return
  e.preventDefault()
  e.stopPropagation()
}

/** 一键恢复左侧菜单默认排序并清除本地覆盖配置 */
function resetMenuOrder() {
  menuOrder.value = [...DEFAULT_MENU_ORDER]
  try {
    localStorage.removeItem(MENU_ORDER_STORAGE_KEY)
  } catch {
    // 忽略受限存储
  }
}

/** 插件注册到 sidebar 插槽的面板入口 */
const pluginSidebarEntries = computed(() => hostState.panels.sidebar || [])

// 移动端主要功能导航
const mobileNavItems = [
  { to: '/chat', label: '推演', icon: 'studio-chat' },
  { to: '/data', label: '数据', icon: 'nav-stats' },
  { to: '/review', label: '复盘', icon: 'data-backtest' },
  { to: '/extensions', label: '扩展', icon: 'nav-tools' },
  { to: '/ops', label: '管家', icon: 'insight-spark' },
  { to: '/settings', label: '设置', icon: 'studio-settings' },
]
</script>

<style scoped>
.layout {
  display: flex;
  flex-direction: column;
  height: 100%;
}

/* ===== V5 绿茵精工顶栏 ===== */
.topbar {
  display: flex;
  align-items: center;
  gap: 12px;
  height: 64px;
  padding: 0 18px;
  border-bottom: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.84);
  backdrop-filter: blur(20px) saturate(170%);
  -webkit-backdrop-filter: blur(20px) saturate(170%);
  flex-shrink: 0;
  position: relative;
  z-index: 25;
}

.brand {
  display: flex;
  align-items: center;
  flex-shrink: 0;
  text-decoration: none;
  cursor: pointer;
  border-radius: var(--r-md);
  transition: opacity var(--qxc-motion);
}

.brand:hover {
  opacity: 0.85;
}

/* 顶栏中心磨砂轨道 + 5 枚核心指标胶囊 */
.topbar-center {
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 0;
  margin: 0 4px;
  overflow-x: auto;
  scrollbar-width: none;
}

.topbar-center::-webkit-scrollbar {
  display: none;
}

.topbar-track {
  display: inline-flex;
  align-items: center;
  margin: 0 auto;
  gap: 5px;
  padding: 4px;
  border-radius: var(--r-pill);
  background: rgba(11, 22, 35, 0.045);
  border: 1px solid rgba(11, 22, 35, 0.05);
  white-space: nowrap;
}

.topbar-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 29px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  border: 1px solid transparent;
  background: rgba(255, 255, 255, 0.88);
  font-size: 12px;
  color: var(--ink-2);
  cursor: pointer;
  white-space: nowrap;
  box-shadow: 0 1px 2px rgba(11, 22, 35, 0.04);
  transition: all var(--qxc-motion);
}

.topbar-pill:hover {
  background: var(--surface);
  border-color: rgba(5, 150, 105, 0.28);
  color: var(--ink-1);
  box-shadow: 0 2px 8px rgba(11, 22, 35, 0.08);
}

.topbar-pill b {
  color: var(--ink-1);
  font-weight: 700;
}

.topbar-pill.accent {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.18);
  color: var(--pitch-700);
}

.topbar-pill.accent b {
  color: var(--pitch-700);
}

.topbar-pill.warn {
  background: var(--gold-50);
  border-color: rgba(217, 119, 6, 0.22);
  color: var(--gold-700);
}

.topbar-pill.warn b {
  color: var(--gold-700);
}

.pill-today {
  font-style: normal;
  font-size: 10.5px;
  font-weight: 700;
  color: var(--gold-700);
  background: rgba(217, 119, 6, 0.14);
  padding: 1px 6px;
  border-radius: var(--r-pill);
}

.dot-live {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--pitch-500);
  box-shadow: 0 0 0 2px rgba(16, 185, 129, 0.18);
  display: inline-block;
  flex-shrink: 0;
}

.dot-live.offline {
  background: var(--ink-3);
  box-shadow: none;
}

.task-status {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 28px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.16);
  font-size: 12px;
  font-weight: 600;
  color: var(--pitch-700);
  max-width: 18%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex-shrink: 0;
}

.task-status.idle {
  background: transparent;
  border-color: transparent;
  color: var(--ink-3);
  font-weight: 500;
  padding: 0 4px;
}

.task-pulse {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--pitch-500);
  box-shadow: 0 0 8px var(--qxc-green-ring);
  animation: pulse 1.6s ease-in-out infinite;
  flex-shrink: 0;
}

@keyframes pulse {
  50% { opacity: 0.35; }
}

.topbar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

/* 数据隐私实时状态胶囊与流向明细 */
.privacy-wrap {
  position: relative;
}

.privacy-pill-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 34px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--pitch-50, #ecfdf5);
  color: var(--pitch-700, #047857);
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
  cursor: pointer;
  transition: all var(--qxc-motion);
}
.privacy-pill-btn.tone-blue {
  background: #eff6ff;
  border-color: rgba(37, 99, 235, 0.25);
  color: #1d4ed8;
}
.privacy-pill-btn.tone-amber {
  background: #fffbeb;
  border-color: rgba(217, 119, 6, 0.3);
  color: #b45309;
}
.privacy-pill-btn:hover {
  filter: brightness(0.97);
}
.privacy-popover {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  width: 348px;
  padding: 14px;
  border-radius: var(--r-xl);
  border: 1px solid var(--hairline);
  background: var(--surface);
  box-shadow: var(--shadow-modal);
  z-index: 70;
}
.pp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}
.pp-head b { font-size: 13.5px; color: var(--ink-1); }
.pp-summary {
  margin: 0 0 10px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--ink-2);
}
.pp-list {
  list-style: none;
  margin: 0 0 12px;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pp-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 7px 9px;
  border-radius: 9px;
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
}
.pp-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-top: 5px;
  background: #059669;
  flex-shrink: 0;
}
.pp-dot.cloud { background: #d97706; }
.pp-info b { display: block; font-size: 12px; color: var(--ink-1); }
.pp-info span { display: block; font-size: 11.5px; color: var(--ink-2); line-height: 1.4; }
.pp-foot {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  flex-wrap: wrap;
}

/* 「交给 AI」高辨识深绿茵香槟金胶囊 */
.ai-helper-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 13px;
  border: 1px solid rgba(253, 230, 138, 0.28);
  border-radius: var(--r-pill);
  background: linear-gradient(135deg, var(--pitch-950) 0%, var(--pitch-800) 100%);
  color: var(--gold-200);
  font-size: 12.5px;
  font-weight: 700;
  white-space: nowrap;
  box-shadow: 0 4px 12px rgba(4, 36, 26, 0.2);
  transition: all var(--qxc-motion);
}

.ai-helper-btn:hover {
  transform: translateY(-1px);
  color: #fef3c7;
  box-shadow: 0 6px 16px rgba(4, 36, 26, 0.28);
}

/* 「离线指南」瓷白精工胶囊 */
.docs-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-pill);
  background: var(--surface);
  color: var(--ink-1);
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  box-shadow: 0 1px 2px rgba(11, 22, 35, 0.04);
  transition: all var(--qxc-motion);
}

.docs-btn:hover {
  color: var(--pitch-700);
  border-color: rgba(5, 150, 105, 0.38);
  background: var(--pitch-50);
}

.rescue-btn {
  text-decoration: none;
}

.hb-rescue {
  text-decoration: none;
  display: inline-flex;
  align-items: center;
}

/* 账号胶囊 */
.login-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 13px;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-pill);
  background: var(--surface);
  color: var(--ink-1);
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  box-shadow: 0 1px 2px rgba(11, 22, 35, 0.04);
  transition: all var(--qxc-motion);
}

button.login-btn:hover:not(:disabled) {
  color: var(--pitch-700);
  border-color: rgba(5, 150, 105, 0.38);
  background: var(--pitch-50);
}

.login-btn.linked {
  cursor: pointer;
  color: var(--ink-1);
  background: var(--surface-tint);
}

.login-btn.linked:hover {
  border-color: var(--hairline-strong);
  background: var(--surface);
}

.login-btn .avatar {
  display: inline-flex;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  overflow: hidden;
  border: 1px solid var(--hairline);
}

.login-btn .avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.login-btn .avatar.avatar-initial {
  align-items: center;
  justify-content: center;
  background: var(--pitch-100);
  color: var(--pitch-800);
  font-size: 11px;
  font-weight: 800;
  line-height: 1;
}

/* ===== 事件提醒铃与瓷白下拉浮层 ===== */
.notice-wrap {
  position: relative;
}

.notice-btn {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-pill);
  background: var(--surface);
  color: var(--ink-2);
  cursor: pointer;
  box-shadow: 0 1px 2px rgba(11, 22, 35, 0.04);
  transition: all var(--qxc-motion);
}

.notice-btn:hover {
  border-color: rgba(5, 150, 105, 0.38);
  background: var(--pitch-50);
}

.notice-badge {
  position: absolute;
  top: -4px;
  right: -4px;
  min-width: 17px;
  height: 17px;
  padding: 0 4px;
  border-radius: var(--r-pill);
  background: var(--rose-600);
  color: #ffffff;
  font-size: 10px;
  font-weight: 800;
  line-height: 17px;
  text-align: center;
  box-shadow: 0 2px 8px rgba(225, 29, 72, 0.38);
}

.notice-panel {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  width: 332px;
  max-height: 360px;
  overflow-y: auto;
  padding: 12px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-xl);
  background: var(--surface);
  box-shadow: var(--shadow-modal);
  z-index: 60;
}

.np-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 2px 4px 10px;
  border-bottom: 1px solid var(--hairline);
  margin-bottom: 8px;
  font-size: 12.5px;
  font-weight: 800;
  color: var(--ink-1);
}

.np-read {
  border: none;
  background: transparent;
  color: var(--pitch-700);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.np-read:hover {
  text-decoration: underline;
}

.np-empty {
  padding: 22px 4px;
  text-align: center;
  font-size: 12.5px;
  color: var(--ink-3);
}

.np-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  width: 100%;
  padding: 10px 11px;
  margin-bottom: 6px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  color: var(--ink-1);
  text-align: left;
  cursor: pointer;
  transition: all var(--qxc-motion);
}

.np-item:last-child {
  margin-bottom: 0;
}

.np-item:hover {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.25);
}
.np-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.np-remote-tag {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: var(--r-pill);
  background: var(--pitch-100);
  color: var(--pitch-700);
}

.np-item b {
  font-size: 12.5px;
  font-weight: 700;
}

.np-detail {
  font-size: 11.5px;
  color: var(--ink-2);
  line-height: 1.5;
}

.np-time {
  font-size: 10.5px;
  color: var(--ink-3);
}

/* ===== 自检提示条 ===== */
.health-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
  padding: 8px 18px;
  font-size: 12.5px;
  border-bottom: 1px solid var(--hairline);
  background: var(--surface);
  z-index: 15;
}

.health-banner.warn {
  border-left: 3.5px solid var(--gold-500);
  background: linear-gradient(90deg, var(--gold-50) 0%, var(--surface) 45%);
}

.health-banner.error {
  border-left: 3.5px solid var(--rose-600);
  background: linear-gradient(90deg, var(--rose-50) 0%, var(--surface) 45%);
}

.hb-tag {
  flex-shrink: 0;
  padding: 2px 9px;
  border-radius: var(--r-pill);
  font-size: 11px;
  font-weight: 700;
}

.health-banner.warn .hb-tag {
  background: var(--gold-100);
  color: var(--gold-700);
}

.health-banner.error .hb-tag {
  background: var(--rose-100);
  color: var(--rose-600);
}

.hb-title {
  flex-shrink: 0;
  font-weight: 700;
  color: var(--ink-1);
}

.hb-detail {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-2);
}

.hb-ops {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.hb-act,
.hb-recheck,
.hb-close,
.hb-copy {
  flex-shrink: 0;
  height: 26px;
  padding: 0 11px;
  font-size: 11.5px;
  font-weight: 600;
  border-radius: var(--r-pill);
  cursor: pointer;
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-2);
  transition: all var(--qxc-motion);
}

.hb-act {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
  font-weight: 700;
}

.hb-act:hover {
  background: var(--pitch-700);
}

.hb-copy {
  border-color: rgba(5, 150, 105, 0.28);
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.hb-copy:hover {
  background: var(--pitch-600);
  color: #ffffff;
}

.hb-recheck:hover:not(:disabled) {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
}

.hb-close {
  border-color: transparent;
  background: transparent;
  color: var(--ink-3);
}

.hb-close:hover {
  background: rgba(11, 22, 35, 0.05);
  color: var(--ink-1);
}

.hb-recheck:disabled {
  opacity: 0.55;
  cursor: default;
}

/* ===== 主体与左侧通透瓷白导航栏 ===== */
.body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.sidebar {
  width: 72px;
  flex-shrink: 0;
  border-right: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.78);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  display: flex;
  flex-direction: column;
  z-index: 15;
  transition: width var(--qxc-motion-slow);
  overflow: hidden;
}

.sidebar.open {
  width: 220px;
}

.menu {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 14px 10px;
  flex: 1;
  overflow-y: auto;
}

.plugin-menu {
  flex: 0 0 auto;
  padding-top: 10px;
  border-top: 1px solid var(--hairline);
  margin-top: 4px;
  overflow: visible;
}

.menu-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 11px;
  height: 44px;
  padding: 0 11px;
  border-radius: var(--r-lg);
  color: var(--ink-2);
  white-space: nowrap;
  text-decoration: none;
  transition: background var(--qxc-motion), color var(--qxc-motion);
}

.menu-item:hover {
  background: rgba(11, 22, 35, 0.045);
  color: var(--ink-1);
  text-decoration: none;
}

.menu-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 13.5px;
  font-weight: 600;
  opacity: 0;
  transition: opacity var(--qxc-motion);
  pointer-events: none;
}

.menu-drag-handle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 16px;
  height: 16px;
  color: var(--ink-3);
  opacity: 0;
  cursor: grab;
  transition: opacity var(--qxc-motion), color var(--qxc-motion);
}

.sidebar.open .menu-item:hover .menu-drag-handle,
.sidebar.open .menu-item.is-dragging .menu-drag-handle {
  opacity: 0.68;
}

.sidebar:not(.open) .menu-drag-handle {
  display: none;
}

.menu-item.is-dragging {
  opacity: 0.42;
  background: var(--surface-tint);
  border: 1px dashed var(--pitch-500);
}

.menu-item.drop-before::after,
.menu-item.drop-after::after {
  content: '';
  position: absolute;
  left: 8px;
  right: 8px;
  height: 2.5px;
  border-radius: var(--r-pill);
  background: var(--pitch-500);
  box-shadow: 0 0 8px rgba(16, 185, 129, 0.45);
  pointer-events: none;
  z-index: 4;
}

.menu-item.drop-before::after {
  top: -3px;
}

.menu-item.drop-after::after {
  bottom: -3px;
}

.sidebar.open .menu-label {
  opacity: 1;
  pointer-events: auto;
}

.menu-item.active {
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-weight: 700;
  box-shadow: inset 0 0 0 1px rgba(5, 150, 105, 0.14);
}

.menu-item.active .menu-label {
  font-weight: 700;
}

.menu-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 10px;
  bottom: 10px;
  width: 3.5px;
  border-radius: 0 3px 3px 0;
  background: linear-gradient(180deg, var(--pitch-500), var(--pitch-700));
}

.sidebar-reset-order {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 30px;
  margin: 0 10px 4px;
  border: 1px dashed var(--hairline-strong);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  color: var(--ink-2);
  font-size: 12px;
  font-weight: 600;
  transition: all var(--qxc-motion);
}

.sidebar-reset-order:hover {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
  color: var(--pitch-700);
}

.sidebar-fold {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 36px;
  margin: 8px 10px 12px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface);
  color: var(--ink-2);
  box-shadow: 0 1px 2px rgba(11, 22, 35, 0.03);
  transition: all var(--qxc-motion);
}

.sidebar-fold:hover {
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  color: var(--ink-1);
}

.fold-text {
  font-size: 12.5px;
  font-weight: 600;
  margin-left: 7px;
  color: var(--ink-2);
}

.sidebar:not(.open) .sidebar-fold {
  margin: 8px 14px 12px;
}

.menu-tip {
  position: absolute;
  left: calc(100% + 14px);
  top: 50%;
  transform: translateY(-50%) translateX(-4px);
  padding: 6px 11px;
  border-radius: var(--r-md);
  background: var(--surface);
  border: 1px solid var(--hairline);
  box-shadow: var(--shadow-card);
  color: var(--ink-1);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  opacity: 0;
  pointer-events: none;
  transition: opacity var(--qxc-motion), transform var(--qxc-motion);
  z-index: 50;
}

.sidebar:not(.open) .menu-label {
  display: none;
}

.menu-item:hover .menu-tip {
  opacity: 1;
  transform: translateY(-50%) translateX(0);
}

.main {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

/* ===== 中屏响应：优雅隐藏次要标签保持不折行不裁切（覆盖 1440 / 1280 常见桌面宽度） ===== */
@media (max-width: 1460px) {
  .topbar-pill .pill-label {
    display: none;
  }
  .topbar-pill {
    padding: 0 9px;
  }
  .topbar-actions {
    gap: 6px;
  }
}

@media (max-width: 1360px) {
  .topbar {
    padding: 0 12px;
    gap: 8px;
  }
  .brand-sub {
    display: none;
  }
  .task-status.idle {
    display: none;
  }
  .topbar-track {
    padding: 3px;
    gap: 4px;
  }
  .topbar-pill {
    height: 27px;
    padding: 0 7px;
    font-size: 11.5px;
    gap: 4px;
  }
  .topbar-pill b {
    max-width: 108px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .docs-btn,
  .ai-helper-btn,
  .privacy-pill-btn {
    padding: 0 8px;
    font-size: 12px;
  }
}

/* ==================== 移动端响应式 ==================== */
.mobile-tabbar {
  display: none;
}

@media (max-width: 768px) {
  .sidebar {
    display: none !important;
  }
  .topbar {
    padding: 0 8px;
    gap: 5px;
    height: 54px;
  }
  .brand {
    margin-right: auto;
    min-width: 0;
  }
  .topbar-actions {
    gap: 4px;
    min-width: 0;
  }
  .topbar-center {
    display: none;
  }
  .topbar-track {
    padding: 3px;
    gap: 4px;
  }
  .topbar-pill {
    height: 26px;
    padding: 0 8px;
    font-size: 11.5px;
  }
  .task-status {
    display: none;
  }
  .docs-btn-text,
  .ai-helper-btn-text,
  .privacy-pill-text {
    display: none;
  }
  .docs-btn,
  .ai-helper-btn,
  .privacy-pill-btn {
    padding: 0 6px;
    height: 28px;
  }
  .notice-btn {
    width: 28px;
    height: 28px;
  }
  .login-btn {
    height: 28px;
    padding: 0 7px;
    font-size: 11.5px;
  }
  .login-btn.linked {
    width: 28px;
    height: 28px;
    padding: 0;
    justify-content: center;
  }
  .login-btn.linked .login-name {
    display: none;
  }
  .privacy-popover {
    position: fixed;
    top: 56px;
    left: 10px;
    right: 10px;
    width: auto;
  }
  .health-banner {
    flex-wrap: wrap;
    padding: 8px 12px;
    gap: 6px 8px;
  }
  .hb-detail {
    flex: 1 1 100%;
  }
  .hb-ops {
    flex-wrap: wrap;
    width: 100%;
  }
  .main {
    padding-bottom: calc(58px + env(safe-area-inset-bottom, 0px));
  }

  .mobile-tabbar {
    display: flex;
    position: fixed;
    bottom: 0;
    left: 0;
    right: 0;
    height: calc(56px + env(safe-area-inset-bottom, 0px));
    background: rgba(255, 255, 255, 0.88);
    backdrop-filter: blur(20px) saturate(170%);
    -webkit-backdrop-filter: blur(20px) saturate(170%);
    border-top: 1px solid var(--hairline);
    box-shadow: 0 -4px 18px rgba(11, 22, 35, 0.06);
    z-index: 1000;
    align-items: center;
    justify-content: space-around;
    padding-bottom: env(safe-area-inset-bottom, 0px);
  }
  .tab-item {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    flex: 1;
    height: 100%;
    color: var(--ink-2);
    text-decoration: none;
    transition: all var(--qxc-motion);
  }
  .tab-item .tab-ico {
    transition: transform var(--qxc-motion);
  }
  .tab-item .tab-text {
    font-size: 11px;
    font-weight: 600;
  }
  .tab-item.active {
    color: var(--pitch-700);
  }
  .tab-item.active .tab-ico {
    transform: scale(1.1);
  }
  .tab-item.active .tab-text {
    font-weight: 800;
  }
}
</style>
