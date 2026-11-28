<!--
  会话已加载数据包展示条（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/SessionPacksCard.vue
  主要职责：展示本会话已挂载的比赛数据包摘要、缺失字段提示、L1 扩展自定义字段徽标以及移除操作。
-->
<template>
  <div v-if="store.packs.length || store.packsErrorDetail" class="packs">
    <div v-if="store.packs.length" class="packs-row">
      <span class="packs-label">
        <QxcIcon name="studio-database" :size="15" />
        <span>已加载数据</span>
        <em class="tabular">{{ store.packs.length }} 场</em>
      </span>
      <span v-for="p in store.packs" :key="p.fixture_id" class="pack-chip">
        <b :title="p.fixture_id">{{ p.title }}</b>
        <em class="qxc-pill emerald src">{{ sourceLabel(p.source) }}</em>
        <em class="miss tabular" :class="{ warn: p.missing_count > 0 }">{{ missingText(p.missing_count) }}</em>
        <em v-if="customEntries(p).length" class="qxc-pill blue cf-count tabular" title="含 L1 扩展自定义字段">
          扩展 {{ customEntries(p).length }} 项
        </em>
        <button
          class="pack-x"
          :disabled="store.running || app.readonly"
          :title="store.running ? '本轮生成中，完成后再移除' : (app.readonly ? app.readonlyHint : '从本会话移除这场比赛的数据包')"
          :aria-label="`移除数据包 ${p.title}`"
          @click="remove(p)"
        >
          <QxcIcon name="studio-close" :size="13" />
        </button>
      </span>
    </div>

    <!-- 展示数据包携带的 L1 custom_fields 徽标与值 -->
    <div v-if="allCustomBadges.length" class="cf-row">
      <span class="cf-title">自定义扩展指标</span>
      <span
        v-for="item in allCustomBadges"
        :key="`${item.fixtureId}:${item.key}`"
        class="cf-badge"
        :title="item.aiNote ? `${item.fixtureTitle} · ${item.aiNote}` : item.fixtureTitle"
      >
        <span class="cf-k">{{ item.label }}</span>
        <b class="cf-v tabular">{{ item.valueText }}</b>
      </span>
    </div>

    <p v-if="store.packsError && !store.packsErrorDetail" class="packs-err">{{ store.packsError }}</p>
    <ErrorNotice
      v-if="store.packsErrorDetail"
      compact
      brief
      :error="store.packsErrorDetail"
      title="数据包操作未完成"
    />
  </div>
</template>

<script setup>
/**
 * 已加载数据卡片（web/src/components/chat）。
 *
 * 所属模块：会话顶部。主要职责：
 * 1. 展示本会话已挂的数据包（比赛、来源、缺失字段数）并提供移除；
 * 2. 展示数据包携带的 L1 custom_fields 徽标与释义（结合 custom_field_defs）。
 */
import { computed } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import { useChatStore } from '../../stores/chat'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import { missingText, sourceLabel } from '../../utils/reportUi'

const store = useChatStore()
const app = useAppStore()

/**
 * 提取单个数据包的 L1 custom_fields 展示项。
 * @param {object} pack 数据包摘要
 * @returns {Array<{key: string, label: string, valueText: string, aiNote: string}>}
 */
function customEntries(pack) {
  const fields = pack?.custom_fields
  if (!fields || typeof fields !== 'object') return []
  const defs = pack?.custom_field_defs && typeof pack.custom_field_defs === 'object'
    ? pack.custom_field_defs
    : {}
  const list = []
  for (const [k, rawVal] of Object.entries(fields)) {
    if (rawVal === null || rawVal === undefined || rawVal === '') continue
    const def = defs[k] || {}
    const label = String(def.label || k)
    const unit = String(def.unit || '').trim()
    let valStr = typeof rawVal === 'object' ? JSON.stringify(rawVal) : String(rawVal)
    if (def.field_type === 'percent' && !valStr.endsWith('%') && !unit) {
      valStr = `${valStr}%`
    }
    const valueText = unit ? `${valStr} ${unit}` : valStr
    list.push({
      key: k,
      label,
      valueText,
      aiNote: String(def.ai_note || ''),
    })
  }
  return list
}

const allCustomBadges = computed(() => {
  const out = []
  for (const p of store.packs) {
    for (const item of customEntries(p)) {
      out.push({
        ...item,
        fixtureId: p.fixture_id,
        fixtureTitle: p.title,
      })
    }
  }
  return out
})

/** 从当前会话移除指定数据包 */
async function remove(pack) {
  if (store.running || app.readonly) return
  await store.removePack(pack.fixture_id)
}
</script>

<style scoped>
.packs {
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 24px;
  border-bottom: 1px solid var(--hairline);
  background: rgba(236, 253, 245, 0.55);
}

.packs-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.packs-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
  color: var(--pitch-800);
}

.packs-label em {
  font-style: normal;
  font-size: 11px;
  font-weight: 600;
  color: var(--pitch-700);
  background: var(--pitch-100);
  padding: 1px 7px;
  border-radius: var(--r-pill);
}

.pack-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 5px 3px 10px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-pill);
  background: var(--surface);
  box-shadow: 0 1px 3px rgba(11, 22, 35, 0.04);
  font-size: 12px;
  max-width: 100%;
}

.pack-chip b {
  font-weight: 700;
  color: var(--ink-1);
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pack-chip .src,
.pack-chip .cf-count {
  height: 19px;
  padding: 0 7px;
  font-size: 10.5px;
  font-style: normal;
}

.pack-chip .miss {
  font-style: normal;
  font-size: 11px;
  color: var(--ink-3);
}

.pack-chip .miss.warn {
  color: var(--gold-600);
  font-weight: 600;
}

.pack-x {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  padding: 2px;
  border-radius: var(--r-pill);
  opacity: 0.65;
  transition: opacity var(--qxc-motion), background-color var(--qxc-motion);
}

.pack-x:hover:not(:disabled) {
  opacity: 1;
  background: var(--rose-50);
}

.pack-x:disabled {
  opacity: 0.35;
}

.cf-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.cf-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-2);
}

.cf-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 9px;
  border-radius: var(--r-pill);
  border: 1px solid rgba(37, 99, 235, 0.16);
  background: var(--surface);
  font-size: 11px;
}

.cf-k {
  color: var(--ink-2);
}

.cf-v {
  color: var(--blue-600);
  font-weight: 700;
}

.packs-err {
  margin: 0;
  font-size: 11.5px;
  color: var(--rose-600);
}

@media (max-width: 768px) {
  .packs {
    padding: 7px 12px;
  }
}
</style>
