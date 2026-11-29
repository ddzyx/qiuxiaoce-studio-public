<!--
  数据源与账号权益卡片（DatasourceAccountCard.vue）

  所属模块：web/src/components/settings/DatasourceAccountCard.vue
  主要职责：
  1. 球小策账号绑定与权益状态（useAuthStore）：登录授权、等待轮询、退出本机/其他设备、点数余额与套餐；
  2. 可插拔数据源配置（/api/settings/datasource）：多源启用与排序（主源 + 补充回退）、计费源确认、
     云端数据密钥刷新（/api/creator/refresh），保存后调用 useAppStore().refreshMetrics() 联动顶栏。
-->
<template>
  <div class="da-wrap">
    <!-- 1. 账号与权益 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="points-coin" mount="tinted" size="18" />
        <h3>球小策账号与权益</h3>
        <span class="qxc-pill" :class="auth.linked ? 'emerald' : ''">{{ auth.linked ? '已登录' : '未绑定' }}</span>
      </div>

      <p v-if="auth.status === 'loading'" class="hint">正在读取登录状态…</p>

      <template v-else-if="auth.linked">
        <div class="acct-row">
          <span v-if="safeAvatarUrl" class="acct-avatar">
            <img :src="safeAvatarUrl" alt="" referrerpolicy="no-referrer" />
          </span>
          <QxcIcon v-else name="nav-mine" mount="tinted" size="24" />
          <div class="acct-main">
            <b>{{ auth.profile.display_name || '球小策用户' }}</b>
            <span class="acct-sub">已绑定球小策账号</span>
          </div>
          <div class="acct-ops">
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="doLogoutOthers">退出其他设备</button>
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="doLogout">退出登录</button>
          </div>
        </div>
        <ul class="kv-list">
          <li>
            <span>账号通用积分（站内）</span>
            <code class="tabular">{{ auth.profile.points_balance ?? '暂无' }}</code>
          </li>
          <li>
            <span>会员订阅</span>
            <span>
              <code>{{ subText }}</code>
              <template v-if="auth.profile.subscription_expire_at">
                （{{ fmtDay(auth.profile.subscription_expire_at) }} 到期）
              </template>
            </span>
          </li>
          <li>
            <span>数据服务套餐</span>
            <span>
              <code>{{ tierText }}</code>
              <template v-if="auth.profile.creator_credits != null">
                （数据服务剩余额度 {{ auth.profile.creator_credits }}）
              </template>
            </span>
          </li>
        </ul>
      </template>

      <template v-else-if="auth.status === 'pending'">
        <p class="hint">请在打开的球小策授权页完成登录确认，本页会自动刷新。</p>
        <div class="ops-row">
          <button class="qxc-btn qxc-btn-sm" type="button" @click="auth.loadStatus()">我已完成授权，刷新状态</button>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="auth.login()">重新发起登录</button>
        </div>
      </template>

      <template v-else>
        <p class="card-sub">
          {{ auth.status === 'expired' ? '登录已过期，请重新登录。' : '尚未绑定球小策账号。' }}
          本地导入、演示数据包与复盘功能均免登录可用；绑定账号后可使用云端数据服务与云同步。
        </p>
        <div class="ops-row">
          <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="app.readonly" @click="auth.login()">
            微信登录 / 注册球小策账号
          </button>
          <a class="qxc-btn qxc-btn-ghost qxc-btn-sm" :href="REGISTER_URL" target="_blank" rel="noopener noreferrer">前往控制台领取点数</a>
        </div>
        <ErrorNotice v-if="auth.error" compact :error="auth.errorDetail || auth.error" title="账号操作未完成" />
      </template>
    </section>

    <!-- 2. 可插拔数据源 -->
    <section class="qxc-card sec-card">
      <div class="card-head-row">
        <QxcIcon name="studio-cloud" mount="tinted" size="18" />
        <h3>足球数据源路由</h3>
        <span class="spacer" />
        <button
          class="qxc-btn qxc-btn-ghost qxc-btn-sm"
          type="button"
          :disabled="app.readonly"
          @click="router.push('/data?tab=import')"
        >去导入本地数据</button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="dsBusy" @click="loadDatasource">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新状态</span>
        </button>
      </div>
      <p class="card-sub">
        可同时启用多个数据源：<b>第一个启用的源为主源</b>；选「补充回退」时主源无数据会顺序查询下一个源并标注来源。
        演示包仅含虚构历史示范数据，当前赛季数据需启用云端源或自行导入。
      </p>

      <ul v-if="dsRows.length" class="ds-list">
        <li v-for="(item, idx) in dsRows" :key="item.id" class="ds-row">
          <div class="sw-text">
            <div class="ds-title-line">
              <b>{{ item.name }}</b>
              <span v-if="item.kind" class="qxc-pill">{{ kindLabel(item.kind) }}</span>
              <span v-if="item.metered" class="qxc-pill gold">按点数计费</span>
              <span v-if="item.isPrimary" class="qxc-pill emerald">主源</span>
              <span class="ds-state" :class="item.stateClass">
                <QxcIcon v-if="item.stateClass === 'ok'" name="result-hit" size="13" />
                <QxcIcon v-else-if="item.stateClass === 'bad'" name="studio-alert" size="13" />
                <span>{{ item.stateText }}</span>
              </span>
            </div>
            <span v-if="item.reason" class="ds-reason">{{ item.reason }}</span>
            <span v-else class="ds-tech">
              来源标签 {{ item.source_label || '暂无' }} · ID 前缀 {{ item.prefix || '暂无' }} · 工具 {{ (item.tools || []).length }} 个
            </span>
          </div>
          <div class="ds-ops">
            <button
              v-if="item.enabled"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              title="上移优先级"
              :disabled="idx === 0 || dsBusy || app.readonly"
              @click="moveSource(item.id, -1)"
            >↑</button>
            <button
              v-if="item.enabled"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              title="下移优先级"
              :disabled="idx === enabledCount - 1 || dsBusy || app.readonly"
              @click="moveSource(item.id, 1)"
            >↓</button>
            <button
              class="switch"
              :class="{ on: item.enabled }"
              type="button"
              role="switch"
              :aria-checked="item.enabled"
              :disabled="dsBusy || (!item.available && !item.enabled) || app.readonly"
              @click="toggleSource(item)"
            ><i /></button>
          </div>
        </li>
      </ul>
      <p v-else class="hint">暂无可用数据源插件</p>

      <div class="set-row">
        <span class="row-lbl">主源无数据时：</span>
        <div class="qxc-seg-track">
          <button
            v-for="st in DS_STRATEGIES"
            :key="st.key"
            class="qxc-seg-btn"
            :class="{ 'is-active': ds.strategy === st.key }"
            type="button"
            :disabled="dsBusy || app.readonly"
            @click="setStrategy(st.key)"
          >{{ st.name }}</button>
        </div>
      </div>

      <div class="set-row ds-limit-row">
        <label class="row-lbl" for="ds-metered-limit">单轮云端调用上限：</label>
        <input
          id="ds-metered-limit"
          v-model.number="meteredLimitInput"
          class="qxc-input ds-limit-input tabular"
          type="number"
          :min="dsLimitMin"
          :max="dsLimitMax"
          step="1"
          :disabled="dsBusy || app.readonly"
        />
        <button
          class="qxc-btn qxc-btn-sm"
          type="button"
          :disabled="dsBusy || app.readonly || !limitDirty"
          @click="saveMeteredLimit"
        >保存上限</button>
        <span class="ds-tech">
          次（{{ dsLimitMin }}～{{ dsLimitMax }}，默认 {{ dsLimitDefault }}；达上限后本轮熔断防刷点，保存即时生效）
        </span>
        <span v-if="ds.metered_call_limit_env_forced != null" class="qxc-pill gold">
          环境变量覆盖中：{{ ds.metered_call_limit_env_forced }} 次
        </span>
      </div>

      <div v-if="ds.runtime_policy" class="policy-preview-box">
        <div class="policy-head">
          <span class="policy-title">当前自动生效的 AI 推演取数预设</span>
          <span class="qxc-pill emerald">{{ ds.runtime_policy.title }}</span>
          <span class="qxc-pill" :class="ds.runtime_policy.web_search_enabled ? 'emerald' : 'gold'">
            {{ ds.runtime_policy.web_search_enabled ? '联网已开' : '未开联网' }}
          </span>
        </div>
        <p class="policy-summary">{{ ds.runtime_policy.summary }}</p>
        <p class="policy-tip">切数据源、改回退策略或开关联网后即时自动切换并注入每次对话，无需手工改提示词。</p>
      </div>

      <div v-if="ds.cloud" class="cloud-box">
        <ul class="kv-list">
          <li><span>云端密钥</span><code>{{ ds.cloud.api_key_mask || '未领取（登录后可刷新领取）' }}</code></li>
          <li>
            <span>数据服务剩余额度</span>
            <span>
              <code class="tabular">{{ ds.cloud.credits_remaining ?? '暂无' }}</code>
              <template v-if="ds.cloud.credits_expire_at">（{{ ds.cloud.credits_expire_at }} 到期）</template>
            </span>
          </li>
        </ul>
        <div class="ops-row">
          <button class="qxc-btn qxc-btn-sm" type="button" :disabled="dsBusy || app.readonly" @click="refreshCloudKey">
            <QxcIcon name="studio-sync" size="14" />
            <span>{{ dsBusy ? '领取中…' : '刷新云端密钥' }}</span>
          </button>
          <button
            v-if="ds.cloud.recharge_url"
            class="qxc-btn qxc-btn-ghost qxc-btn-sm"
            type="button"
            :disabled="!!jumpBusy"
            @click="openWebPortal('recharge', ds.cloud.recharge_url)"
          >
            {{ jumpBusy === 'recharge' ? '跳转中…' : '充值点数' }}
          </button>
          <button
            v-if="ds.cloud.portal_url"
            class="qxc-btn qxc-btn-ghost qxc-btn-sm"
            type="button"
            :disabled="!!jumpBusy"
            @click="openWebPortal('portal', ds.cloud.portal_url)"
          >
            {{ jumpBusy === 'portal' ? '跳转中…' : '我的数据服务' }}
          </button>
          <a class="qxc-btn qxc-btn-ghost qxc-btn-sm" :href="SKILL_DOCS_URL" target="_blank" rel="noopener noreferrer">开放平台 Skill 包</a>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="router.push('/data?tab=cache')">
            本地标准库缓存与定时预拉取 →
          </button>
        </div>
      </div>

      <ErrorNotice v-if="dsErrorDetail" compact :error="dsErrorDetail" title="数据源操作未完成" />
      <div v-else-if="dsMsg" class="ok-tip">
        <QxcIcon name="studio-check" size="15" />
        <span>{{ dsMsg }}</span>
      </div>
      <p v-if="ds.note" class="card-sub">{{ ds.note }}</p>
    </section>
  </div>
</template>

<script setup>
/**
 * 账号权益与可插拔数据源配置卡片组件。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import { useAuthStore } from '../../stores/auth'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import { sanitizeAuthRedirectUrl, sanitizeHttpUrl } from '../../utils/safeUrl'

const REGISTER_URL = 'https://www.qiuxiaoce.com/data-account/'
const SKILL_DOCS_URL = 'https://www.qiuxiaoce.com/data-docs/'
const DS_STRATEGIES = [
  { key: 'primary_only', name: '只查主源' },
  { key: 'fallback', name: '补充回退' },
]
const KIND_LABELS = { builtin: '内置', official: '官方', store: '商店', local: '本地', dev: '开发' }

const app = useAppStore()
const auth = useAuthStore()
const router = useRouter()

// ---- 账号 ----
const safeAvatarUrl = computed(() => sanitizeHttpUrl(auth.profile?.avatar_url || auth.account?.avatar))
const subText = computed(() => {
  const s = auth.profile.subscription_status
  return s === 'active' ? '生效中' : s === 'expired' ? '已过期' : '无订阅'
})
const tierText = computed(() => {
  if (auth.profile.creator_credits == null) return '未开通'
  return auth.profile.creator_tier === 'pro' ? 'Pro' : '免费版'
})

async function doLogout() {
  if (window.confirm('退出当前设备登录？')) {
    await auth.logout()
    await app.refreshMetrics?.()
  }
}

async function doLogoutOthers() {
  try {
    const r = await auth.logoutOthers()
    window.alert(`已退出其他设备：${(r?.revoked || []).length} 台`)
    await auth.loadStatus()
  } catch (e) {
    dsErrorDetail.value = e
  }
}

// ---- 数据源 ----
const ds = ref({
  strategy: 'primary_only',
  sources: [],
  enabled: [],
  primary: null,
  options: {},
  cloud: null,
  note: '',
  metered_call_limit: 20,
  metered_call_limit_effective: 20,
  metered_call_limit_default: 20,
  metered_call_limit_min: 1,
  metered_call_limit_max: 200,
  metered_call_limit_env_forced: null,
})
const meteredLimitInput = ref(20)
const dsBusy = ref(false)
const dsMsg = ref('')
const dsErrorDetail = ref(null)
const jumpBusy = ref('')

const dsLimitMin = computed(() => Number(ds.value?.metered_call_limit_min ?? 1))
const dsLimitMax = computed(() => Number(ds.value?.metered_call_limit_max ?? 200))
const dsLimitDefault = computed(() => Number(ds.value?.metered_call_limit_default ?? 20))
const limitDirty = computed(() => Number(meteredLimitInput.value) !== Number(ds.value?.metered_call_limit ?? 20))

/**
 * 跳转官网「充值点数 / 我的数据服务」：已登录时先同步开窗再向后端换取一次性免登 SSO 链接，
 * 避免异步弹窗拦截，并在官网接口不可用或未登录时平滑降级为静态直达地址。
 * 所有跳转地址均经协议白名单校验（仅允许 https:// 或本机回环 http://127.0.0.1 / http://localhost）。
 */
async function openWebPortal(target, fallbackUrl) {
  if (!fallbackUrl || jumpBusy.value) return
  const safeFallback = sanitizeAuthRedirectUrl(fallbackUrl)
  if (!auth.linked) {
    if (!safeFallback) {
      dsErrorDetail.value = {
        msg: '跳转地址协议不受信任，已阻止打开',
        fix: '仅允许打开 https:// 或本机回环 http://127.0.0.1 / http://localhost 链接，请检查数据源配置。',
      }
      return
    }
    window.open(safeFallback, '_blank', 'noopener,noreferrer')
    return
  }
  jumpBusy.value = target
  const win = window.open('', '_blank')
  if (win) win.opener = null
  try {
    const res = await api.post('/api/auth/web-jump', { target })
    const rawUrl = res?.url ? res.url : fallbackUrl
    const safeUrl = sanitizeAuthRedirectUrl(rawUrl)
    if (!safeUrl) {
      if (win && !win.closed) win.close()
      dsErrorDetail.value = {
        msg: '跳转地址协议不受信任，已阻止打开',
        fix: '仅允许打开 https:// 或本机回环 http://127.0.0.1 / http://localhost 链接，请检查服务端返回地址。',
      }
      return
    }
    if (win && !win.closed) {
      win.location.href = safeUrl
    } else {
      window.open(safeUrl, '_blank', 'noopener,noreferrer')
    }
  } catch {
    if (!safeFallback) {
      if (win && !win.closed) win.close()
      dsErrorDetail.value = {
        msg: '跳转地址协议不受信任，已阻止打开',
        fix: '仅允许打开 https:// 或本机回环 http://127.0.0.1 / http://localhost 链接，请检查数据源配置。',
      }
      return
    }
    if (win && !win.closed) {
      win.location.href = safeFallback
    } else {
      window.open(safeFallback, '_blank', 'noopener,noreferrer')
    }
  } finally {
    jumpBusy.value = ''
  }
}

const kindLabel = (kind) => KIND_LABELS[kind] || kind || ''

const dsRows = computed(() => {
  const options = ds.value?.options || {}
  const order = []
  for (const item of ds.value?.sources || []) order.push(item.id)
  for (const id of Object.keys(options)) if (!order.includes(id)) order.push(id)
  const enabledIds = new Set((ds.value?.sources || []).filter((x) => x.enabled).map((x) => x.id))
  const primaryId = (ds.value?.sources || []).find((x) => x.enabled)?.id || null
  return order.map((id) => {
    const opt = options[id] || {}
    const enabled = enabledIds.has(id)
    const available = opt.available !== false
    let stateText = '可用'
    let stateClass = 'ok'
    if (!available) { stateText = '不可用'; stateClass = 'bad' }
    else if (opt.restarts && !opt.ready) { stateText = '运行故障'; stateClass = 'bad' }
    else if (!opt.source_label) { stateText = enabled ? '启用中' : '未启用'; stateClass = 'idle' }
    else { stateText = enabled ? '已就绪' : '未启用'; stateClass = enabled ? 'ok' : 'idle' }
    return {
      id,
      name: opt.name || id,
      kind: opt.kind,
      metered: !!opt.metered,
      enabled,
      available,
      isPrimary: enabled && id === primaryId,
      reason: opt.reason || '',
      source_label: opt.source_label || '',
      prefix: opt.prefix || '',
      tools: opt.tools || [],
      stateText,
      stateClass,
    }
  })
})
const enabledCount = computed(() => dsRows.value.filter((r) => r.enabled).length)

async function loadDatasource() {
  try {
    ds.value = await api.get('/api/settings/datasource')
    meteredLimitInput.value = Number(ds.value?.metered_call_limit ?? 20)
    dsErrorDetail.value = null
  } catch (e) {
    dsErrorDetail.value = e
  }
}

async function saveDatasource(payload, okText) {
  dsBusy.value = true
  dsMsg.value = ''
  dsErrorDetail.value = null
  try {
    ds.value = await api.put('/api/settings/datasource', payload)
    meteredLimitInput.value = Number(ds.value?.metered_call_limit ?? 20)
    dsMsg.value = okText
    await app.refreshMetrics?.()
    window.dispatchEvent(new CustomEvent('qxc:privacy-changed'))
  } catch (e) {
    dsErrorDetail.value = e
    await loadDatasource()
  } finally {
    dsBusy.value = false
  }
}

async function toggleSource(item) {
  if (app.readonly) return
  if (!item.enabled && item.metered) {
    const ok = window.confirm(`「${item.name}」按账号点数计费，单场全景包 50 点/次，基础查询 1~5 点/次。\n确认启用？`)
    if (!ok) return
  }
  const sources = dsRows.value.map((row) => ({
    id: row.id,
    enabled: row.id === item.id ? !row.enabled : row.enabled,
  }))
  await saveDatasource({ sources }, !item.enabled ? `已启用「${item.name}」` : `已停用「${item.name}」`)
}

async function moveSource(id, delta) {
  if (app.readonly) return
  const order = dsRows.value.map((row) => row.id)
  const enabledIdx = order.map((_, i) => (dsRows.value[i].enabled ? i : -1)).filter((i) => i >= 0)
  const pos = enabledIdx.indexOf(order.indexOf(id))
  const target = enabledIdx[pos + delta]
  if (target === undefined) return
  const list = [...order]
  const a = list.indexOf(id)
  ;[list[a], list[target]] = [list[target], list[a]]
  const byId = new Map(dsRows.value.map((row) => [row.id, row]))
  const sources = list.map((key) => ({ id: key, enabled: byId.get(key).enabled }))
  await saveDatasource({ sources }, '已调整数据源优先级')
}

async function setStrategy(key) {
  if (app.readonly || ds.value.strategy === key) return
  const label = DS_STRATEGIES.find((s) => s.key === key)?.name || key
  await saveDatasource({ strategy: key }, `回退策略已改为「${label}」`)
}

async function saveMeteredLimit() {
  if (app.readonly || dsBusy.value) return
  const raw = Number(meteredLimitInput.value)
  if (!Number.isInteger(raw) || raw < dsLimitMin.value || raw > dsLimitMax.value) {
    dsErrorDetail.value = {
      msg: `单轮云端调用上限须为 ${dsLimitMin.value}～${dsLimitMax.value} 的整数`,
      fix: `请填写 ${dsLimitMin.value}～${dsLimitMax.value} 之间的整数（默认 ${dsLimitDefault.value}）后再保存。`,
    }
    return
  }
  await saveDatasource({ metered_call_limit: raw }, `单轮云端调用上限已保存为 ${raw} 次`)
}

async function refreshCloudKey() {
  if (app.readonly) return
  dsBusy.value = true
  dsMsg.value = ''
  dsErrorDetail.value = null
  try {
    await api.post('/api/creator/refresh')
    await loadDatasource()
    await app.refreshMetrics?.()
    dsMsg.value = '已刷新云端数据密钥'
  } catch (e) {
    dsErrorDetail.value = e
  } finally {
    dsBusy.value = false
  }
}

function fmtDay(s) {
  if (!s) return '暂无'
  const d = new Date(String(s).replace(' ', 'T') + (String(s).includes('Z') ? '' : 'Z'))
  return Number.isNaN(d.getTime()) ? String(s).slice(0, 10) : d.toLocaleDateString('zh-CN')
}

onMounted(() => {
  auth.loadStatus().catch(() => null)
  loadDatasource()
  window.addEventListener('qxc:llm-updated', loadDatasource)
})
onUnmounted(() => {
  window.removeEventListener('qxc:llm-updated', loadDatasource)
})
</script>

<style scoped>
.da-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.sec-card {
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.card-sub {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.65;
}
.hint {
  margin: 0;
  font-size: 13px;
  color: var(--ink-3);
}

.acct-row {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}
.acct-avatar {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  overflow: hidden;
  flex-shrink: 0;
  border: 2px solid var(--pitch-100);
}
.acct-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.acct-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-width: 180px;
}
.acct-main b {
  font-size: 15px;
  color: var(--ink-1);
}
.acct-sub {
  font-size: 12px;
  color: var(--ink-3);
}
.acct-ops,
.ops-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}

.ds-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ds-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
}
.sw-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.ds-title-line {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.ds-state {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
}
.ds-state.ok {
  color: var(--pitch-700);
}
.ds-state.idle {
  color: var(--ink-3);
}
.ds-state.bad {
  color: var(--rose-600);
}
.ds-reason {
  font-size: 12px;
  color: var(--rose-600);
}
.ds-tech {
  font-size: 12px;
  color: var(--ink-3);
}
.ds-ops {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.switch {
  width: 40px;
  height: 22px;
  border-radius: 11px;
  border: 1px solid var(--hairline-strong);
  background: var(--hairline-strong);
  position: relative;
  flex-shrink: 0;
  transition: background var(--qxc-motion);
}
.switch i {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  transition: left var(--qxc-motion);
}
.switch.on {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
}
.switch.on i {
  left: 20px;
}

.set-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.row-lbl {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-2);
}
.ds-limit-input {
  width: 84px;
  text-align: center;
}

.policy-preview-box {
  padding: 12px 14px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.policy-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.policy-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink-1);
}
.policy-summary {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--ink-2);
}
.policy-tip {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-3);
}

.cloud-box {
  padding-top: 10px;
  border-top: 1px dashed var(--hairline-strong);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ok-tip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 10px 14px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 13px;
  font-weight: 600;
}
</style>
