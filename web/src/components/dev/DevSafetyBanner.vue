<!--
  二次开发工作台顶部安心提示条（DevSafetyBanner.vue）。

  所属模块：web/src/components/dev。
  主要职责：
  1. 以醒目但不遮挡的柔翡翠护盾提示条告知用户：初始基线已锁定、改前自动快照、不触碰球赛数据与密钥，
     放心大胆进行二次开发，改坏了随时可一键恢复；
  2. 提供「一键恢复」「打个安全基线」「8629 应急救援台」快捷入口，支持折叠记忆但恢复按钮常驻。
-->
<template>
  <section class="safety-banner" :class="{ compact: collapsed }" aria-label="二次开发安全保障提示">
    <div class="sb-left">
      <div class="sb-ico">
        <QxcIcon name="social-open-audit" :size="collapsed ? 16 : 20" mount="tinted" tone="emerald" />
      </div>
      <div class="sb-copy">
        <div class="sb-title-row">
          <span class="qxc-pill emerald">安全防线已开启</span>
          <strong class="sb-title">放心大胆二次开发，你的数据和账号绝对安全，改坏了随时一键还原</strong>
        </div>
        <p v-if="!collapsed" class="sb-desc">
          系统已自动锁定初始源码基线，每次改代码前自动留存快照（<strong>绝不触碰球赛数据、判断记录与账号密钥</strong>）。
          哪怕把页面或后端改崩，点右侧「一键恢复」即可退回正常状态，或前往独立应急救援台救回。
          <span v-if="dev.status.baseline" class="sb-base-tag">
            初始基线：{{ dev.status.baseline.id }}（{{ dev.status.baseline.file_count }} 文件）
          </span>
        </p>
      </div>
    </div>

    <div class="sb-actions">
      <button
        type="button"
        class="qxc-btn qxc-btn-primary qxc-btn-sm sb-restore-btn"
        title="打开源码恢复中心：撤销上次改动、回退初始基线或任意历史快照"
        @click="dev.openRecoveryModal()"
      >
        <QxcIcon name="ui-refresh" :size="14" />
        <span>一键恢复</span>
      </button>
      <button
        v-if="!collapsed"
        type="button"
        class="qxc-btn qxc-btn-sm"
        :disabled="dev.recovery.busy"
        title="把当前正常代码保存为新的永久安全基线"
        @click="onQuickBaseline"
      >
        <QxcIcon name="studio-pin" :size="13" />
        <span>{{ baselineSaved ? '已打基线 ✓' : '打个安全基线' }}</span>
      </button>
      <a
        v-if="!collapsed"
        class="qxc-btn qxc-btn-sm sb-rescue-link"
        :href="safeRescueUrl"
        target="_blank"
        rel="noopener noreferrer"
        title="若主页面打不开或后端崩溃，可直接打开 8629 零依赖独立应急救援台恢复"
      >
        <QxcIcon name="studio-info" :size="13" />
        <span>应急救援台</span>
      </a>
      <button
        type="button"
        class="sb-fold-btn"
        :title="collapsed ? '展开安全保障说明' : '收起为精简提示条'"
        @click="toggleFold"
      >
        {{ collapsed ? '展开' : '收起' }}
      </button>
    </div>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useDevStore } from '../../stores/dev'
import { sanitizeHttpUrl } from '../../utils/safeUrl'

const dev = useDevStore()
const safeRescueUrl = computed(() => sanitizeHttpUrl(dev.status?.rescue_url) || 'http://127.0.0.1:8629')
const STORAGE_KEY = 'qxc_dev_safety_banner_collapsed'
const collapsed = ref(localStorage.getItem(STORAGE_KEY) === '1')
const baselineSaved = ref(false)
let timer = null

function toggleFold() {
  collapsed.value = !collapsed.value
  localStorage.setItem(STORAGE_KEY, collapsed.value ? '1' : '0')
}

async function onQuickBaseline() {
  const snap = await dev.createBaseline('手动标记当前二开安全基线')
  if (snap) {
    baselineSaved.value = true
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      baselineSaved.value = false
    }, 2400)
  }
}
</script>

<style scoped>
.safety-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  padding: 12px 18px;
  width: min(1080px, calc(100% - 40px));
  margin: 12px auto 0;
  border-radius: var(--r-xl);
  background: linear-gradient(135deg, rgba(236, 253, 245, 0.94) 0%, rgba(255, 255, 255, 0.96) 55%, rgba(239, 246, 255, 0.9) 100%);
  border: 1px solid rgba(5, 150, 105, 0.24);
  box-shadow: 0 4px 16px rgba(5, 150, 105, 0.08);
  flex-shrink: 0;
}

.safety-banner.compact {
  padding: 8px 16px;
}

.sb-left {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  min-width: 0;
  flex: 1 1 420px;
}

.safety-banner.compact .sb-left {
  align-items: center;
}

.sb-ico {
  flex-shrink: 0;
  margin-top: 1px;
}

.sb-copy {
  min-width: 0;
}

.sb-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sb-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--pitch-900);
  line-height: 1.45;
}

.sb-desc {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.55;
}

.sb-base-tag {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 8px;
  border-radius: var(--r-pill);
  background: rgba(5, 150, 105, 0.1);
  color: var(--pitch-800);
  font-size: 11.5px;
  font-family: var(--font-mono);
}

.sb-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}

.sb-rescue-link {
  text-decoration: none;
}

.sb-fold-btn {
  border: none;
  background: transparent;
  color: var(--ink-3);
  font-size: 12px;
  cursor: pointer;
  padding: 4px 6px;
  border-radius: var(--r-sm);
}

.sb-fold-btn:hover {
  background: rgba(15, 23, 42, 0.06);
  color: var(--ink-1);
}

@media (max-width: 768px) {
  .safety-banner {
    width: calc(100% - 20px);
    margin: 10px auto 0;
    padding: 10px 12px;
  }
}
</style>
