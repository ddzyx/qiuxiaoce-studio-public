<!--
  远端签名运营公告条与一次性弹窗组件（RemoteNoticeBar.vue · V5 绿茵精工版）。

  所属模块：web/src/components/common。
  主要职责：
  1. 挂载时拉取 GET /api/system/remote-config（只展示客户端 Ed25519 验签通过且生效时间窗内的公告）；
  2. display 含 `banner` 的公告渲染在顶栏下方（支持 info / warning / critical 语义配色，非紧急公告可按 id 关闭）；
  3. display 含 `modal` 的公告在首次法律协议已确认（legalAccepted=true）后按 id 仅自动弹出一次；
  4. 通过 @loaded 事件把完整远端配置与同步后的通知清单透传给 AppLayout（同步至消息铃铛）。
-->
<template>
  <div v-if="bannerNotices.length" class="remote-banners" role="region" aria-label="官方通知公告">
    <div
      v-for="n in bannerNotices"
      :key="n.id"
      class="remote-banner"
      :class="`type-${n.type || 'info'}`"
      role="status"
    >
      <QxcIcon
        :name="n.type === 'critical' ? 'studio-alert' : 'studio-info'"
        size="14"
        mount="tinted"
        :tone="n.type === 'critical' ? 'rose' : (n.type === 'warning' ? 'gold' : 'emerald')"
      />
      <span class="rb-tag">{{ typeLabel(n.type) }}</span>
      <b class="rb-title">{{ n.title }}</b>
      <span class="rb-detail">{{ n.content }}</span>
      <button type="button" class="rb-act" @click="openDetail(n)">查看详情</button>
      <button
        v-if="n.type !== 'critical'"
        type="button"
        class="rb-close"
        aria-label="本次忽略"
        @click="dismissBanner(n.id)"
      >
        <QxcIcon name="studio-close" size="14" />
      </button>
    </div>
  </div>

  <!-- 重要启动弹窗 / 公告详情弹窗 -->
  <div v-if="activeModal" class="qxc-modal-mask" role="dialog" aria-modal="true" :aria-label="activeModal.title">
    <div class="qxc-modal-card rn-modal">
      <div class="rn-m-head">
        <span class="qxc-pill" :class="pillTone(activeModal.type)">{{ typeLabel(activeModal.type) }}</span>
        <h3>{{ activeModal.title }}</h3>
        <button type="button" class="rn-m-x" aria-label="关闭弹窗" @click="closeModal">
          <QxcIcon name="studio-close" size="15" />
        </button>
      </div>
      <div class="rn-m-body">{{ activeModal.content }}</div>
      <div class="rn-m-foot">
        <span class="rn-m-meta">由球小策运营端 Ed25519 签名签发</span>
        <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="closeModal">我知道了</button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'
import { api } from '../../api/client'

const props = defineProps({
  legalAccepted: { type: Boolean, default: false },
})

const emit = defineEmits(['loaded'])

const DISMISSED_BANNERS_KEY = 'qxc-remote-banners-dismissed'
const SEEN_MODALS_KEY = 'qxc-remote-modals-seen'
const FEATURE_LABELS = {
  cloud_data: '云端数据源',
  cloud_sync: '云端同步',
  store: '能力商店',
}

const config = ref({ notices: [], features: {} })
const dismissedIds = ref(readIdSet(DISMISSED_BANNERS_KEY))
const seenModalIds = ref(readIdSet(SEEN_MODALS_KEY))
const manualModal = ref(null)

function readIdSet(storageKey) {
  try {
    const raw = JSON.parse(localStorage.getItem(storageKey) || '[]')
    return Array.isArray(raw) ? raw.map(String) : []
  } catch {
    return []
  }
}

function saveIdSet(storageKey, ids) {
  try {
    localStorage.setItem(storageKey, JSON.stringify(ids.slice(-80)))
  } catch {
    // 忽略受限存储
  }
}

const featureNotices = computed(() => {
  const feats = config.value?.features
  if (!feats || typeof feats !== 'object') return []
  const out = []
  for (const [key, label] of Object.entries(FEATURE_LABELS)) {
    const row = feats[key]
    if (!row || typeof row !== 'object' || row.enabled !== false) continue
    const msg = String(row.message || '').trim() || `${label}正在维护中，纯本地推演与本地导入功能不受影响。`
    out.push({
      id: `feature-${key}`,
      type: 'warning',
      title: `${label}维护中`,
      content: msg,
      display: ['banner'],
    })
  }
  return out
})

const bannerNotices = computed(() => {
  const list = Array.isArray(config.value?.notices) ? config.value.notices : []
  return [...featureNotices.value, ...list].filter((n) => {
    const displays = Array.isArray(n.display) ? n.display : ['bell']
    if (!displays.includes('banner')) return false
    if (n.type === 'critical') return true
    return !dismissedIds.value.includes(String(n.id))
  })
})

const autoModalNotice = computed(() => {
  if (!props.legalAccepted) return null
  const list = Array.isArray(config.value?.notices) ? config.value.notices : []
  return list.find((n) => {
    const displays = Array.isArray(n.display) ? n.display : []
    return displays.includes('modal') && !seenModalIds.value.includes(String(n.id))
  }) || null
})

const activeModal = computed(() => manualModal.value || autoModalNotice.value)

function typeLabel(t) {
  return { critical: '紧急公告', warning: '重要提醒', info: '官方通知' }[t] || '官方通知'
}

function pillTone(t) {
  if (t === 'critical') return 'rose'
  if (t === 'warning') return 'gold'
  return 'emerald'
}

function dismissBanner(id) {
  const key = String(id || '')
  if (!key || dismissedIds.value.includes(key)) return
  const next = [...dismissedIds.value, key]
  dismissedIds.value = next
  saveIdSet(DISMISSED_BANNERS_KEY, next)
}

function openDetail(notice) {
  manualModal.value = notice
}

function closeModal() {
  const target = activeModal.value
  if (target?.id) {
    const key = String(target.id)
    if (!seenModalIds.value.includes(key)) {
      const next = [...seenModalIds.value, key]
      seenModalIds.value = next
      saveIdSet(SEEN_MODALS_KEY, next)
    }
  }
  manualModal.value = null
}

async function refresh() {
  try {
    const data = await api.get('/api/system/remote-config')
    if (data && typeof data === 'object') {
      config.value = data
      emit('loaded', data)
    }
  } catch {
    // 远端配置接口读取失败不阻塞主界面
  }
}

function onRemoteUpdated() {
  refresh()
}

function onOpenRemoteModal(e) {
  if (e?.detail) {
    manualModal.value = e.detail
  }
}

watch(() => props.legalAccepted, () => {
  // legalAccepted 由 false 变为 true 时自动计算 autoModalNotice 即可
})

onMounted(() => {
  refresh()
  window.addEventListener('qxc:remote-config-updated', onRemoteUpdated)
  window.addEventListener('qxc:open-remote-notice-modal', onOpenRemoteModal)
})

onUnmounted(() => {
  window.removeEventListener('qxc:remote-config-updated', onRemoteUpdated)
  window.removeEventListener('qxc:open-remote-notice-modal', onOpenRemoteModal)
})
</script>

<style scoped>
.remote-banners {
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  z-index: 14;
}

.remote-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 18px;
  font-size: 12.5px;
  border-bottom: 1px solid var(--hairline);
  border-left: 3.5px solid var(--pitch-600);
  background: linear-gradient(90deg, rgba(236, 253, 245, 0.9) 0%, var(--surface) 48%);
  color: var(--ink-1);
}

.remote-banner.type-warning {
  border-left-color: var(--gold-600);
  background: linear-gradient(90deg, var(--gold-50) 0%, var(--surface) 50%);
}

.remote-banner.type-critical {
  border-left-color: var(--rose-600);
  background: linear-gradient(90deg, var(--rose-50) 0%, var(--surface) 50%);
}

.rb-tag {
  flex-shrink: 0;
  padding: 2px 9px;
  border-radius: var(--r-pill);
  font-size: 11px;
  font-weight: 700;
  background: var(--pitch-100);
  color: var(--pitch-700);
}

.remote-banner.type-warning .rb-tag {
  background: var(--gold-100);
  color: var(--gold-700);
}

.remote-banner.type-critical .rb-tag {
  background: var(--rose-100);
  color: var(--rose-600);
}

.rb-title {
  flex-shrink: 0;
  font-weight: 700;
}

.rb-detail {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-2);
}

.rb-act {
  flex-shrink: 0;
  height: 26px;
  padding: 0 11px;
  font-size: 11.5px;
  font-weight: 700;
  border-radius: var(--r-pill);
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--surface);
  color: var(--pitch-700);
  cursor: pointer;
}

.rb-act:hover {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
}

.rb-close {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: none;
  border-radius: var(--r-pill);
  background: transparent;
  color: var(--ink-3);
  cursor: pointer;
}

.rn-modal {
  max-width: 520px;
  width: 92vw;
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.rn-m-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.rn-m-head h3 {
  flex: 1;
  margin: 0;
  font-size: 16px;
  color: var(--ink-1);
}

.rn-m-x {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  border: 1px solid var(--hairline);
  background: #fff;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.rn-m-body {
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-2);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 50vh;
  overflow: auto;
  padding: 12px 14px;
  background: var(--surface-tint);
  border-radius: var(--r-md);
  border: 1px solid var(--hairline);
}

.rn-m-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.rn-m-meta {
  font-size: 11.5px;
  color: var(--ink-3);
}

@media (max-width: 768px) {
  .remote-banner {
    padding: 7px 12px;
    font-size: 12px;
  }
  .rb-detail {
    display: none;
  }
}
</style>
