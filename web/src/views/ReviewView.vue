<!--
  复盘与账本工作区（ReviewView.vue）
  所属模块：web/src/views
  主要职责：同步 URL query ?tab=judgments|calibration|ledger，聚合冻结修订结算台账、零 Token 多维回测与个人校准卡、Token 与点数账本。
-->
<template>
  <div class="review-scroll">
    <div class="qxc-page-shell">
      <header class="qxc-page-head">
        <div class="rv-head-left">
          <div class="rv-title-row">
            <QxcIcon name="data-backtest" :size="22" mount="porcelain" />
            <div>
              <span class="qxc-kicker">复盘与校准中心</span>
              <h2 class="qxc-page-title">复盘与账本</h2>
            </div>
          </div>
          <p class="qxc-page-sub">
            赛前冻结与修订台账 · 零 Token 多维自动回测与校准 · 模型 Token 与点数账本
          </p>
        </div>

        <nav class="qxc-seg-track" role="tablist" aria-label="复盘分区">
          <button
            v-for="t in TABS"
            :key="t.key"
            class="qxc-seg-btn"
            :class="{ 'is-active': activeTab === t.key }"
            type="button"
            role="tab"
            :aria-selected="activeTab === t.key"
            @click="switchTab(t.key)"
          >
            <QxcIcon :name="t.icon" :size="14" />
            <span>{{ t.label }}</span>
          </button>
        </nav>
      </header>

      <PredictionReviewPanel v-if="activeTab === 'predictions'" />
      <JudgmentsLedger v-else-if="activeTab === 'judgments'" />
      <BacktestCalibrationPanel v-else-if="activeTab === 'calibration'" />
      <UsageLedgerPanel v-else />
    </div>
  </div>
</template>

<script setup>
/**
 * 复盘与账本工作区主视图，负责同步 URL query `?tab=predictions|judgments|calibration|ledger`。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import QxcIcon from '../components/common/QxcIcon.vue'
import PredictionReviewPanel from '../components/review/PredictionReviewPanel.vue'
import JudgmentsLedger from '../components/review/JudgmentsLedger.vue'
import BacktestCalibrationPanel from '../components/review/BacktestCalibrationPanel.vue'
import UsageLedgerPanel from '../components/review/UsageLedgerPanel.vue'

const TABS = [
  { key: 'predictions', label: '预测复盘', icon: 'result-hit' },
  { key: 'judgments', label: '判断台账', icon: 'studio-target' },
  { key: 'calibration', label: '自动回测与校准', icon: 'data-backtest' },
  { key: 'ledger', label: 'Token 与点数账本', icon: 'points-coin' },
]
const VALID_TABS = new Set(TABS.map((t) => t.key))

const route = useRoute()
const router = useRouter()

const activeTab = computed(() => {
  const q = typeof route.query.tab === 'string' ? route.query.tab : ''
  return VALID_TABS.has(q) ? q : 'predictions'
})

function switchTab(key) {
  if (key === activeTab.value && route.query.tab === key) return
  router.replace({ query: { ...route.query, tab: key } })
}
</script>

<style scoped>
.review-scroll {
  height: 100%;
  overflow-y: auto;
  box-sizing: border-box;
}

.rv-head-left {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.rv-title-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
</style>
