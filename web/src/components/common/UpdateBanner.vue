<!--
  版本更新横幅（球小策 Studio V5 绿茵精工顶部提示条）。

  所属模块：web/src/components/common。
  职责：
  1. 挂载时读取 GET /api/update/status，发现有新版本就显示一条顶部横幅；
  2. `must_update=true`（当前版本低于清单里的 min_supported）时**常驻不可关闭**；
     普通新版本允许本会话内关闭（按 latest 版本号记在 localStorage，出新版本会重新提示）；
  3. 离线（offline=true，所有清单源都不可达）时**什么都不显示**——断网不是故障，不打扰用户，
     详细说明放在「系统设置 → 系统自检」卡片里。

  请求一律走 api/client.js；读取失败静默（更新提示属于附加信息，不得反过来遮挡主流程）。
-->
<template>
  <div v-if="visible" class="update-banner" :class="{ must }" role="status">
    <QxcIcon
      :name="must ? 'studio-alert' : 'studio-rocket'"
      size="14"
      mount="tinted"
      :tone="must ? 'rose' : 'violet'"
    />
    <span class="ub-tag">{{ must ? '必须更新' : '有新版本' }}</span>
    <b class="ub-title">{{ must ? `当前版本过旧（${data.current_version}）` : `发现新版本 ${data.latest}` }}</b>
    <span class="ub-detail">
      <template v-if="must">
        已低于最低支持版本 {{ data.min_supported }}，请升级到 {{ data.latest }}（支持脚本拉取或 AI 安全合并）。本地功能仍可继续使用。
      </template>
      <template v-else>当前 {{ data.current_version }}，建议拉取或升级到 {{ data.latest }}。</template>
    </span>
    <div class="ub-ops">
      <button class="ub-act ub-act-primary" type="button" title="复制含二开保护与合并规则的升级指令给桌面 AI" @click="copyAiUpgrade">
        {{ copiedAi ? '已复制 ✓' : '复制升级指令给 AI' }}
      </button>
      <button class="ub-act" type="button" @click="openUpgradeDoc">升级指南</button>
      <a v-if="downloadUrl" class="ub-act" :href="downloadUrl" target="_blank" rel="noopener noreferrer">去下载</a>
      <button v-else class="ub-act" type="button" @click="goDetail">查看详情</button>
    </div>
    <button v-if="!must" class="ub-close" type="button" aria-label="本次忽略" @click="dismiss">
      <QxcIcon name="studio-close" size="14" />
    </button>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import QxcIcon from './QxcIcon.vue'
import { api } from '../../api/client'
import { sanitizeHttpUrl } from '../../utils/safeUrl'
import { copyUpgradePrompt } from '../../utils/upgradePrompt'

/** 关闭记录（按 latest 版本号），新版本出现时重新提示 */
const DISMISS_KEY = 'qxc-update-banner-dismissed'

const router = useRouter()
const data = ref({})
const dismissed = ref(localStorage.getItem(DISMISS_KEY) || '')
const copiedAi = ref(false)

/** 是否必须更新（低于最低支持版本） */
const must = computed(() => !!data.value.must_update)

/**
 * 是否显示横幅：有新版本、不是离线降级、且（必须更新 或 本版本未被忽略）。
 * 离线一律不显示：断网时提示「有新版本」既无用也会让人误以为服务出问题。
 */
const visible = computed(() => {
  const d = data.value
  if (!d || d.offline || !d.has_update || !d.latest) return false
  return must.value || dismissed.value !== d.latest
})

/** 首选下载地址（清单 releases[].downloads[0]，经 http/https 白名单校验）；无合法地址时退回「系统设置 · 系统自检」看详情 */
const downloadUrl = computed(() => sanitizeHttpUrl((data.value.downloads || [])[0]))

function goDetail() {
  router.push('/settings?tab=doctor')
}

function openUpgradeDoc() {
  window.dispatchEvent(new CustomEvent('qxc:open-offline-docs', { detail: { slug: 'upgrading' } }))
}

async function copyAiUpgrade() {
  const ok = await copyUpgradePrompt({
    currentVersion: data.value.current_version,
    latestVersion: data.value.latest,
    mustUpdate: must.value,
  })
  if (ok) {
    copiedAi.value = true
    setTimeout(() => { copiedAi.value = false }, 2400)
  }
}

function dismiss() {
  dismissed.value = data.value.latest || ''
  localStorage.setItem(DISMISS_KEY, dismissed.value)
}

onMounted(async () => {
  try {
    data.value = await api.get('/api/update/status')
  } catch {
    /* 更新状态读取失败不打扰用户：后端离线/未启动时主流程已有自己的提示 */
  }
})
</script>

<style scoped>
.update-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
  padding: 8px 18px;
  font-size: 12.5px;
  border-bottom: 1px solid var(--hairline);
  border-left: 3.5px solid var(--violet-600);
  background: linear-gradient(90deg, var(--violet-50) 0%, var(--surface) 45%);
  color: var(--ink-1);
  z-index: 15;
}
.update-banner.must {
  border-left-color: var(--rose-600);
  background: linear-gradient(90deg, var(--rose-50) 0%, var(--surface) 50%);
}
.ub-tag {
  flex-shrink: 0;
  padding: 2px 9px;
  border-radius: var(--r-pill);
  font-size: 11px;
  font-weight: 700;
  background: var(--violet-100);
  color: var(--violet-600);
}
.update-banner.must .ub-tag {
  background: var(--rose-100);
  color: var(--rose-600);
}
.ub-title {
  flex-shrink: 0;
  font-weight: 700;
  color: var(--ink-1);
}
.ub-detail {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-2);
}
.ub-ops {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  flex-wrap: wrap;
}
.ub-act {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  height: 26px;
  padding: 0 12px;
  font-size: 11.5px;
  font-weight: 700;
  border-radius: var(--r-pill);
  cursor: pointer;
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--surface);
  color: var(--pitch-700);
  text-decoration: none;
  transition: all var(--qxc-motion);
}
.ub-act-primary {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
}
.ub-act-primary:hover {
  opacity: 0.92;
}
.ub-act:hover {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
  color: #ffffff;
  text-decoration: none;
}
.ub-close {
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
  transition: background var(--qxc-motion);
}
.ub-close:hover {
  background: rgba(11, 22, 35, 0.06);
}

@media (max-width: 768px) {
  .update-banner {
    padding: 7px 12px;
    font-size: 12px;
    flex-wrap: wrap;
  }
  .ub-detail {
    display: none;
  }
}
</style>
