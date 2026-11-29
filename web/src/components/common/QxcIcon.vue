<!--
  球小策旗舰 V2 实心宝石面性渐变 SVG 图标组件。
  所属模块：web/src/components/common/QxcIcon.vue
  主要职责：完整封装球小策 V2 48 枚宝石渐变图标 + Studio 专属交互图标，支持 bare / porcelain / tinted 载体底座。
-->
<template>
  <span
    v-if="mount !== 'bare'"
    class="qxc-ico-mount"
    :class="[`mount-${mount}`, `tone-${resolvedTone}`]"
    :style="mountStyle"
    aria-hidden="true"
  >
    <svg
      class="qxc-ico-svg"
      viewBox="0 0 24 24"
      :width="pxSize"
      :height="pxSize"
      xmlns="http://www.w3.org/2000/svg"
      v-html="svgInner"
    />
  </span>
  <svg
    v-else
    class="qxc-ico-svg"
    viewBox="0 0 24 24"
    :width="pxSize"
    :height="pxSize"
    xmlns="http://www.w3.org/2000/svg"
    aria-hidden="true"
    v-html="svgInner"
  />
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  name: { type: String, required: true },
  size: { type: [Number, String], default: 18 },
  mount: { type: String, default: 'bare' }, // bare | porcelain | tinted
  tone: { type: String, default: '' },      // emerald | forest | gold | blue | violet | rose | slate
})

const pxSize = computed(() => {
  const n = typeof props.size === 'string' ? parseInt(props.size, 10) : Number(props.size)
  return Number.isFinite(n) && n > 0 ? n : 18
})

const mountStyle = computed(() => {
  const box = Math.round(pxSize.value * 1.78)
  return {
    width: `${box}px`,
    height: `${box}px`,
    borderRadius: `${Math.max(8, Math.round(box * 0.28))}px`,
  }
})

/** 球小策 V2 宝石 SVG 图标集 + Studio 专属面性渐变交互图标集 */
const ICONS = {
  // === 一、赛事四维与赛果判定（球小策 V2） ===
  'dim-direction': {
    tone: 'gold',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-gold)"/><circle cx="12" cy="12" r="7.4" fill="#fff" fill-opacity="0.18"/><path d="M16.2 7.8l-2.3 6.1-6.1 2.3 2.3-6.1 6.1-2.3z" fill="#fff"/><path d="M16.2 7.8l-2.3 6.1-3.8-3.8 6.1-2.3z" fill="url(#g-rose)"/><circle cx="12" cy="12" r="1.4" fill="#fff"/>',
  },
  'dim-goals': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-emerald)"/><circle cx="9.2" cy="8.5" r="5" fill="#fff" fill-opacity="0.16"/><polygon points="12 7.2 15.8 10 14.3 14.5 9.7 14.5 8.2 10" fill="#fff"/><path d="M12 2.2v5M21.2 8.7l-5.4 1.3M17.8 20l-3.5-5.5M6.2 20l3.5-5.5M2.8 8.7l5.4 1.3" stroke="#fff" stroke-width="1.6" stroke-linecap="round" opacity="0.88"/>',
  },
  'dim-score': {
    tone: 'blue',
    svg: '<rect x="2" y="4.5" width="9.3" height="15" rx="2.8" fill="url(#g-blue)"/><rect x="12.7" y="4.5" width="9.3" height="15" rx="2.8" fill="url(#g-cyan)"/><rect x="2" y="11.5" width="20" height="1.2" fill="#fff" fill-opacity="0.35"/><text x="6.7" y="15.2" text-anchor="middle" fill="#fff" font-size="9.5" font-weight="900" font-family="system-ui,sans-serif">2</text><text x="17.3" y="15.2" text-anchor="middle" fill="#fff" font-size="9.5" font-weight="900" font-family="system-ui,sans-serif">1</text>',
  },
  'dim-htft': {
    tone: 'violet',
    svg: '<rect x="2.5" y="3.5" width="19" height="17" rx="4.5" fill="url(#g-violet)"/><path d="M6.2 15.2l3.8-4.2 3.2 2.6 4.6-5.2" fill="none" stroke="#fff" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/><circle cx="17.8" cy="8.4" r="2.2" fill="url(#g-gold)"/>',
  },
  'result-perfect': {
    tone: 'gold',
    svg: '<path d="M3 17.5L4.8 7.8l4.7 4L12 5l2.5 6.8 4.7-4 1.8 9.7a2 2 0 0 1-2 2.3H5a2 2 0 0 1-2-2.3z" fill="url(#g-gold)"/><circle cx="12" cy="14.2" r="1.6" fill="#fff"/><circle cx="7.4" cy="15.2" r="1.1" fill="#fff" opacity="0.85"/><circle cx="16.6" cy="15.2" r="1.1" fill="#fff" opacity="0.85"/>',
  },
  'result-hit': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-emerald)"/><path d="M7.6 12.2l3 3.1 5.9-6.1" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'result-miss': {
    tone: 'slate',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-soft_slate)"/><path d="M8.8 8.8l6.4 6.4M15.2 8.8l-6.4 6.4" stroke="#64748b" stroke-width="2.4" stroke-linecap="round"/>',
  },
  'insight-spark': {
    tone: 'gold',
    svg: '<path d="M13.6 2L4.2 13.4h6.4L9.8 22l10-11.8h-6.4L13.6 2z" fill="url(#g-gold)"/><path d="M13.6 2L4.2 13.4h6.4L13.6 2z" fill="#fff" fill-opacity="0.28"/>',
  },

  // === 二、主导航与核心入口（球小策 V2） ===
  'nav-matches': {
    tone: 'emerald',
    svg: '<rect x="2.5" y="2.5" width="19" height="19" rx="5.5" fill="url(#g-emerald)"/><circle cx="12" cy="12" r="5.6" fill="#fff" fill-opacity="0.22"/><polygon points="12 8.2 15.2 10.5 14 14.3 10 14.3 8.8 10.5" fill="#fff"/>',
  },
  'nav-stats': {
    tone: 'blue',
    svg: '<rect x="3" y="12.5" width="4.8" height="8.5" rx="1.8" fill="url(#g-soft_blue)"/><rect x="9.6" y="8" width="4.8" height="13" rx="1.8" fill="url(#g-cyan)"/><rect x="16.2" y="3.5" width="4.8" height="17.5" rx="1.8" fill="url(#g-blue)"/>',
  },
  'nav-self-report': {
    tone: 'emerald',
    svg: '<circle cx="10.8" cy="10.8" r="7.5" fill="url(#g-emerald)"/><path d="M16.5 16.5L21 21" stroke="url(#g-forest)" stroke-width="3" stroke-linecap="round"/><path d="M10.8 7.5l1 2.3 2.3 1-2.3 1-1 2.3-1-2.3-2.3-1 2.3-1 1-2.3z" fill="#fff"/>',
  },
  'nav-leagues': {
    tone: 'gold',
    svg: '<path d="M6.5 3.5h11v6.2a5.5 5.5 0 0 1-11 0V3.5z" fill="url(#g-gold)"/><path d="M6.5 5.5H4a1.8 1.8 0 0 0 0 3.6h2.5M17.5 5.5H20a1.8 1.8 0 0 1 0 3.6h-2.5" fill="none" stroke="url(#g-gold)" stroke-width="2"/><rect x="10.6" y="14.5" width="2.8" height="4" fill="url(#g-gold)"/><rect x="7.2" y="18" width="9.6" height="2.6" rx="1.3" fill="url(#g-gold)"/><polygon points="12 6.2 12.9 8.2 15 8.5 13.4 9.9 13.8 12 12 11 10.2 12 10.6 9.9 9 8.5 11.1 8.2" fill="#fff"/>',
  },
  'nav-api': {
    tone: 'gold',
    svg: '<rect x="2.2" y="4" width="19.6" height="16" rx="4.5" fill="url(#g-gold)"/><path d="M8.6 9.2L5.6 12l3 2.8M15.4 9.2l3 2.8-3 2.8M13.1 8.2l-2.2 7.6" fill="none" stroke="#fff" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'nav-qa': {
    tone: 'blue',
    svg: '<path d="M12 3C6.8 3 2.6 6.7 2.6 11.3c0 2.1.9 4 2.4 5.5L3.8 21l4.5-1.5c1.2.4 2.4.6 3.7.6 5.2 0 9.4-3.7 9.4-8.3S17.2 3 12 3z" fill="url(#g-blue)"/><path d="M9.6 9.4a2.5 2.5 0 0 1 4.8.9c0 1.4-2.4 1.9-2.4 3.2" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/><circle cx="12" cy="16.4" r="1.2" fill="#fff"/>',
  },
  'nav-tools': {
    tone: 'violet',
    svg: '<rect x="3" y="3" width="8" height="8" rx="2.6" fill="url(#g-violet)"/><rect x="13" y="3" width="8" height="8" rx="2.6" fill="url(#g-blue)"/><rect x="3" y="13" width="8" height="8" rx="2.6" fill="url(#g-emerald)"/><rect x="13" y="13" width="8" height="8" rx="2.6" fill="url(#g-gold)"/>',
  },
  'nav-mine': {
    tone: 'forest',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-forest)"/><circle cx="12" cy="9.2" r="3.4" fill="#fff"/><path d="M6.4 18.6c1.2-2.6 3.2-4 5.6-4s4.4 1.4 5.6 4" fill="#fff"/>',
  },

  // === 三、数据中心与战术模型（球小策 V2） ===
  'data-team-shield': {
    tone: 'violet',
    svg: '<path d="M12 2.3l8.2 3.3v5.8c0 5.1-3.4 8.7-8.2 10.5-4.8-1.8-8.2-5.4-8.2-10.5V5.6L12 2.3z" fill="url(#g-violet)"/><path d="M12 2.3l8.2 3.3v5.8c0 5.1-3.4 8.7-8.2 10.5V2.3z" fill="#fff" fill-opacity="0.16"/><path d="M8.5 10.5L12 14.5l3.5-4" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'data-xg': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="9.8" fill="url(#g-emerald)"/><circle cx="12" cy="12" r="6.4" fill="#fff"/><circle cx="12" cy="12" r="3.6" fill="url(#g-gold)"/><circle cx="12" cy="12" r="1.4" fill="#fff"/>',
  },
  'data-injury': {
    tone: 'rose',
    svg: '<rect x="2.8" y="2.8" width="18.4" height="18.4" rx="5.2" fill="url(#g-rose)"/><rect x="10.2" y="6.5" width="3.6" height="11" rx="1.2" fill="#fff"/><rect x="6.5" y="10.2" width="11" height="3.6" rx="1.2" fill="#fff"/>',
  },
  'data-h2h': {
    tone: 'blue',
    svg: '<rect x="2.5" y="4.5" width="12.5" height="9" rx="3" fill="url(#g-blue)"/><rect x="9" y="10.5" width="12.5" height="9" rx="3" fill="url(#g-emerald)"/><path d="M6.2 9h4.6M13.2 15h4.6" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
  },
  'data-market': {
    tone: 'blue',
    svg: '<rect x="2.5" y="3.5" width="19" height="17" rx="4.5" fill="url(#g-cyan)"/><path d="M6 16l4-5 3.2 2.8 4.8-6.3" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><circle cx="18" cy="7.5" r="2" fill="url(#g-gold)"/>',
  },
  'data-backtest': {
    tone: 'violet',
    svg: '<circle cx="12" cy="12" r="9.6" fill="url(#g-violet)"/><path d="M12 6.8V12l3.8 2.4" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><circle cx="12" cy="12" r="1.4" fill="url(#g-gold)"/>',
  },

  // === 四、权益、指引与审计（球小策 V2） ===
  'points-coin': {
    tone: 'gold',
    svg: '<circle cx="12" cy="12" r="9.8" fill="url(#g-gold)"/><circle cx="12" cy="12" r="7.2" fill="none" stroke="#fff" stroke-width="1.5" opacity="0.55"/><polygon points="12 7.2 13.5 10.3 16.8 10.8 14.4 13.1 15 16.4 12 14.8 9 16.4 9.6 13.1 7.2 10.8 10.5 10.3" fill="#fff"/>',
  },
  'newbie-guide': {
    tone: 'emerald',
    svg: '<rect x="3.5" y="3" width="17" height="18" rx="3.5" fill="url(#g-emerald)"/><path d="M14.5 3v7.2l-2-1.4-2 1.4V3h4z" fill="url(#g-gold)"/><rect x="7" y="13.5" width="10" height="1.8" rx="0.9" fill="#fff" opacity="0.85"/><rect x="7" y="16.7" width="6.5" height="1.8" rx="0.9" fill="#fff" opacity="0.65"/>',
  },
  'access-lock': {
    tone: 'slate',
    svg: '<path d="M8.2 10.5V7.8a3.8 3.8 0 0 1 7.6 0v2.7" fill="none" stroke="url(#g-slate)" stroke-width="2.5" stroke-linecap="round"/><rect x="4.5" y="10.2" width="15" height="11.3" rx="3.4" fill="url(#g-slate)"/><circle cx="12" cy="15.3" r="1.6" fill="url(#g-gold)"/><rect x="11.2" y="15.8" width="1.6" height="2.8" rx="0.8" fill="url(#g-gold)"/>',
  },
  'access-unlock': {
    tone: 'emerald',
    svg: '<path d="M8.2 10.5V7.6a3.8 3.8 0 0 1 7.2-1.6" fill="none" stroke="url(#g-emerald)" stroke-width="2.5" stroke-linecap="round"/><rect x="4.5" y="10.2" width="15" height="11.3" rx="3.4" fill="url(#g-emerald)"/><circle cx="12" cy="15.3" r="1.6" fill="#fff"/><rect x="11.2" y="15.8" width="1.6" height="2.8" rx="0.8" fill="#fff"/>',
  },
  'social-copy': {
    tone: 'emerald',
    svg: '<rect x="3.5" y="3.5" width="11.5" height="12.5" rx="2.8" fill="url(#g-soft_emerald)"/><rect x="9" y="8" width="11.5" height="12.5" rx="2.8" fill="url(#g-emerald)"/><rect x="12" y="12.5" width="5.5" height="1.8" rx="0.9" fill="#fff"/><rect x="12" y="15.7" width="3.6" height="1.8" rx="0.9" fill="#fff" opacity="0.8"/>',
  },
  'social-open-audit': {
    tone: 'forest',
    svg: '<path d="M12 2.3l8.2 3.3v5.8c0 5.1-3.4 8.7-8.2 10.5-4.8-1.8-8.2-5.4-8.2-10.5V5.6L12 2.3z" fill="url(#g-forest)"/><path d="M8.5 12.2l2.5 2.6 5-5.2" fill="none" stroke="url(#g-gold)" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'status-compliance': {
    tone: 'blue',
    svg: '<path d="M12 2.3l8.2 3.3v5.8c0 5.1-3.4 8.7-8.2 10.5-4.8-1.8-8.2-5.4-8.2-10.5V5.6L12 2.3z" fill="url(#g-blue)"/><rect x="10.9" y="10.4" width="2.2" height="5.8" rx="1.1" fill="#fff"/><circle cx="12" cy="7.6" r="1.3" fill="#fff"/>',
  },
  'ui-refresh': {
    tone: 'gold',
    svg: '<circle cx="12" cy="12" r="9.8" fill="url(#g-gold)"/><path d="M16.5 11a4.7 4.7 0 0 0-8.2-2.6M7.5 13a4.7 4.7 0 0 0 8.2 2.6" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/><polygon points="7.2 6.8 10.6 8.4 7.6 10.2" fill="#fff"/><polygon points="16.8 17.2 13.4 15.6 16.4 13.8" fill="#fff"/>',
  },
  'ui-search': {
    tone: 'emerald',
    svg: '<circle cx="10.8" cy="10.8" r="7.4" fill="url(#g-emerald)"/><circle cx="10.8" cy="10.8" r="4.3" fill="#fff" fill-opacity="0.88"/><path d="M16.4 16.4L21 21" stroke="url(#g-forest)" stroke-width="3" stroke-linecap="round"/>',
  },
  'ui-filter': {
    tone: 'blue',
    svg: '<rect x="2.5" y="3.5" width="19" height="17" rx="4.5" fill="url(#g-blue)"/><line x1="6.5" y1="8.8" x2="17.5" y2="8.8" stroke="#fff" stroke-width="2" stroke-linecap="round"/><circle cx="14.2" cy="8.8" r="1.9" fill="url(#g-gold)"/><line x1="6.5" y1="15.2" x2="17.5" y2="15.2" stroke="#fff" stroke-width="2" stroke-linecap="round"/><circle cx="9.8" cy="15.2" r="1.9" fill="#fff"/>',
  },

  // === 五、Studio 专属精雕面性交互图标 ===
  'studio-chat': {
    tone: 'emerald',
    svg: '<path d="M12 3C6.8 3 2.5 6.6 2.5 11.1c0 2.1.9 4 2.4 5.5L3.6 21l4.6-1.5c1.2.4 2.5.6 3.8.6 5.2 0 9.5-3.6 9.5-8.1S17.2 3 12 3z" fill="url(#g-emerald)"/><circle cx="8.4" cy="11.2" r="1.3" fill="#fff"/><circle cx="12" cy="11.2" r="1.3" fill="#fff"/><circle cx="15.6" cy="11.2" r="1.3" fill="url(#g-gold)"/>',
  },
  'studio-cpu': {
    tone: 'emerald',
    svg: '<rect x="5" y="5" width="14" height="14" rx="3.8" fill="url(#g-emerald)"/><rect x="8.6" y="8.6" width="6.8" height="6.8" rx="1.8" fill="url(#g-gold)"/><path d="M9 2.5v2.5M15 2.5v2.5M9 19v2.5M15 19v2.5M2.5 9h2.5M2.5 15h2.5M19 9h2.5M19 15h2.5" stroke="url(#g-forest)" stroke-width="2" stroke-linecap="round"/>',
  },
  'studio-cloud': {
    tone: 'blue',
    svg: '<path d="M7.2 19h10.2a4.3 4.3 0 0 0 .8-8.5A5.5 5.5 0 0 0 7.4 9a4.7 4.7 0 0 0-.2 10z" fill="url(#g-blue)"/><circle cx="10.2" cy="10.5" r="2.6" fill="#fff" fill-opacity="0.22"/><path d="M9.5 15h5" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
  },
  'studio-settings': {
    tone: 'slate',
    svg: '<circle cx="12" cy="12" r="9" fill="url(#g-slate)"/><circle cx="12" cy="12" r="3.4" fill="url(#g-gold)"/><path d="M12 2.3v2.5M12 19.2v2.5M2.3 12h2.5M19.2 12h2.5M5.1 5.1l1.8 1.8M17.1 17.1l1.8 1.8M18.9 5.1l-1.8 1.8M6.9 17.1l-1.8 1.8" stroke="url(#g-slate)" stroke-width="2.4" stroke-linecap="round"/>',
  },
  'studio-bell': {
    tone: 'gold',
    svg: '<path d="M12 3a6 6 0 0 0-6 6v4.2l-1.8 2.4a.8.8 0 0 0 .6 1.3h14.4a.8.8 0 0 0 .6-1.3L18 13.2V9a6 6 0 0 0-6-6z" fill="url(#g-gold)"/><path d="M9.5 18.5a2.6 2.6 0 0 0 5 0" fill="url(#g-forest)"/>',
  },
  'studio-book': {
    tone: 'emerald',
    svg: '<rect x="3.5" y="3.2" width="17" height="17.6" rx="3.4" fill="url(#g-emerald)"/><rect x="6.5" y="3.2" width="2.2" height="17.6" fill="url(#g-forest)"/><rect x="11.2" y="7.5" width="6.2" height="2" rx="1" fill="#fff"/><rect x="11.2" y="11.4" width="4.6" height="2" rx="1" fill="url(#g-gold)"/>',
  },
  'studio-upload': {
    tone: 'blue',
    svg: '<path d="M7.2 17.5h10a4 4 0 0 0 .6-7.9A5.4 5.4 0 0 0 7.4 8.2a4.5 4.5 0 0 0-.2 9.3z" fill="url(#g-blue)"/><path d="M12 16v-6.5M9.4 11.8L12 9.2l2.6 2.6" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-download': {
    tone: 'emerald',
    svg: '<rect x="3.5" y="15.5" width="17" height="5" rx="2.2" fill="url(#g-forest)"/><path d="M12 3.5v10M8.5 10.2L12 13.7l3.5-3.5" fill="none" stroke="url(#g-emerald)" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-folder': {
    tone: 'gold',
    svg: '<path d="M3 6.2A2.7 2.7 0 0 1 5.7 3.5h4l2 2.2h6.6A2.7 2.7 0 0 1 21 8.4v9.4a2.7 2.7 0 0 1-2.7 2.7H5.7A2.7 2.7 0 0 1 3 17.8V6.2z" fill="url(#g-gold)"/><rect x="6" y="10" width="12" height="1.8" rx="0.9" fill="#fff" fill-opacity="0.55"/>',
  },
  'studio-file': {
    tone: 'blue',
    svg: '<path d="M5 3.5A2.5 2.5 0 0 1 7.5 1h6.8L19 5.7v14.8A2.5 2.5 0 0 1 16.5 23h-9A2.5 2.5 0 0 1 5 20.5v-17z" fill="url(#g-blue)"/><path d="M14 1v4.7h4.7" fill="url(#g-soft_blue)"/><rect x="8.2" y="10" width="7.6" height="1.8" rx="0.9" fill="#fff"/><rect x="8.2" y="13.6" width="5.4" height="1.8" rx="0.9" fill="#fff" opacity="0.8"/>',
  },
  'studio-database': {
    tone: 'violet',
    svg: '<ellipse cx="12" cy="6" rx="8" ry="3.2" fill="url(#g-violet)"/><path d="M4 6v5.5c0 1.8 3.6 3.2 8 3.2s8-1.4 8-3.2V6" fill="url(#g-violet)" opacity="0.88"/><path d="M4 11.8v5.8c0 1.8 3.6 3.2 8 3.2s8-1.4 8-3.2v-5.8" fill="url(#g-blue)" opacity="0.9"/><ellipse cx="12" cy="6" rx="5.2" ry="1.6" fill="#fff" fill-opacity="0.28"/>',
  },
  'studio-shop': {
    tone: 'gold',
    svg: '<path d="M3.5 9.5h17v9.5a2.5 2.5 0 0 1-2.5 2.5H6A2.5 2.5 0 0 1 3.5 19V9.5z" fill="url(#g-soft_emerald)"/><path d="M2.5 5.2A2.2 2.2 0 0 1 4.7 3h14.6a2.2 2.2 0 0 1 2.2 2.2l-.8 4.6H3.3L2.5 5.2z" fill="url(#g-emerald)"/><rect x="9" y="13" width="6" height="8.5" rx="1.5" fill="url(#g-gold)"/>',
  },
  'studio-rocket': {
    tone: 'violet',
    svg: '<path d="M14.8 3.2c3.2-.4 5.6 2 5.2 5.2-.5 3.6-3.2 6.8-6.4 8.6l-3.6 1.4-2.8-2.8 1.4-3.6c1.8-3.2 5-6 8.6-6.4z" fill="url(#g-violet)"/><circle cx="14.2" cy="9.2" r="2" fill="#fff"/><path d="M5.5 16.5l-2 4 4-2" fill="url(#g-gold)"/>',
  },
  'studio-send': {
    tone: 'emerald',
    svg: '<path d="M3.2 11.1L20.6 3.6a.9.9 0 0 1 1.2 1.1l-6.6 16.4a.9.9 0 0 1-1.6.1l-3.2-5.4-5.9-3a.9.9 0 0 1 .1-1.7z" fill="url(#g-emerald)"/><path d="M10.4 15.8l9.8-10.8" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
  },
  'studio-stop': {
    tone: 'rose',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-rose)"/><rect x="8.2" y="8.2" width="7.6" height="7.6" rx="2" fill="#fff"/>',
  },
  'studio-plus': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-emerald)"/><path d="M12 7.5v9M7.5 12h9" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/>',
  },
  'studio-close': {
    tone: 'slate',
    svg: '<circle cx="12" cy="12" r="9.5" fill="url(#g-soft_slate)"/><path d="M9 9l6 6M15 9l-6 6" stroke="#475569" stroke-width="2.2" stroke-linecap="round"/>',
  },
  'studio-trash': {
    tone: 'rose',
    svg: '<rect x="5.5" y="7" width="13" height="14" rx="3" fill="url(#g-rose)"/><rect x="4" y="4.5" width="16" height="2.6" rx="1.3" fill="url(#g-slate)"/><rect x="9" y="2.2" width="6" height="2" rx="1" fill="url(#g-slate)"/><path d="M9.8 11v6M14.2 11v6" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>',
  },
  'studio-pin': {
    tone: 'emerald',
    svg: '<path d="M14.5 3.6l5.9 5.9-1.8 1.8-1.4-.4-3.7 3.7.7 2.5-1.4 1.4-4-4-4.7 4.7-1.2-1.2 4.7-4.7-4-4 1.4-1.4 2.5.7 3.7-3.7-.4-1.4 1.7-1.9z" fill="url(#g-emerald)"/>',
  },
  'studio-archive': {
    tone: 'gold',
    svg: '<rect x="2.8" y="3.5" width="18.4" height="4.4" rx="1.6" fill="url(#g-gold)"/><path d="M4.2 8.8h15.6v9.8a2 2 0 0 1-2 2H6.2a2 2 0 0 1-2-2V8.8z" fill="url(#g-soft_slate)" stroke="url(#g-slate)" stroke-width="1.4"/><path d="M9.5 13h5" stroke="url(#g-forest)" stroke-width="2.1" stroke-linecap="round"/>',
  },
  'studio-more': {
    tone: 'slate',
    svg: '<circle cx="12" cy="5.5" r="1.8" fill="url(#g-slate)"/><circle cx="12" cy="12" r="1.8" fill="url(#g-slate)"/><circle cx="12" cy="18.5" r="1.8" fill="url(#g-slate)"/>',
  },
  'studio-edit': {
    tone: 'blue',
    svg: '<path d="M16.5 3.5l4 4L9.2 18.8l-4.7.9.9-4.7L16.5 3.5z" fill="url(#g-blue)"/><path d="M14.5 5.5l4 4" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
  },
  'studio-check': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-emerald)"/><path d="M7.8 12.2l2.8 2.9 5.6-5.8" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-chevron-left': {
    tone: 'slate',
    svg: '<circle cx="12" cy="12" r="9.5" fill="url(#g-soft_slate)"/><path d="M13.6 8.2L9.8 12l3.8 3.8" fill="none" stroke="#334155" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-chevron-right': {
    tone: 'slate',
    svg: '<circle cx="12" cy="12" r="9.5" fill="url(#g-soft_slate)"/><path d="M10.4 8.2L14.2 12l-3.8 3.8" fill="none" stroke="#334155" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-chevron-down': {
    tone: 'slate',
    svg: '<path d="M6.8 9.2L12 14.4l5.2-5.2" fill="none" stroke="url(#g-slate)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-arrow-up': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-emerald)"/><path d="M12 16.5V8M8.4 11.2L12 7.6l3.6 3.6" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-time': {
    tone: 'gold',
    svg: '<circle cx="12" cy="12" r="9.8" fill="url(#g-gold)"/><path d="M12 7v5.2l3.4 2" fill="none" stroke="#fff" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-target': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-emerald)"/><circle cx="12" cy="12" r="6" fill="#fff"/><circle cx="12" cy="12" r="2.8" fill="url(#g-gold)"/>',
  },
  'studio-list': {
    tone: 'blue',
    svg: '<rect x="3" y="3.5" width="18" height="17" rx="4.2" fill="url(#g-blue)"/><circle cx="7.4" cy="8.5" r="1.3" fill="url(#g-gold)"/><rect x="10.4" y="7.5" width="7" height="2" rx="1" fill="#fff"/><circle cx="7.4" cy="12.5" r="1.3" fill="#fff"/><rect x="10.4" y="11.5" width="7" height="2" rx="1" fill="#fff"/><circle cx="7.4" cy="16.5" r="1.3" fill="#fff"/><rect x="10.4" y="15.5" width="5" height="2" rx="1" fill="#fff" opacity="0.85"/>',
  },
  'studio-share': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="9.8" fill="url(#g-soft_emerald)"/><circle cx="16.5" cy="7.5" r="2.6" fill="url(#g-emerald)"/><circle cx="7" cy="12" r="2.6" fill="url(#g-emerald)"/><circle cx="16.5" cy="16.5" r="2.6" fill="url(#g-emerald)"/><path d="M9.4 10.9l4.8-2.3M9.4 13.1l4.8 2.3" stroke="#047857" stroke-width="1.9" stroke-linecap="round"/>',
  },
  'studio-link': {
    tone: 'blue',
    svg: '<rect x="2.5" y="7.5" width="11.5" height="9" rx="4.5" fill="none" stroke="url(#g-blue)" stroke-width="2.8"/><rect x="10" y="7.5" width="11.5" height="9" rx="4.5" fill="none" stroke="url(#g-emerald)" stroke-width="2.8"/>',
  },
  'studio-sync': {
    tone: 'emerald',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-emerald)"/><path d="M16.5 11a4.7 4.7 0 0 0-8.2-2.6M7.5 13a4.7 4.7 0 0 0 8.2 2.6" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/><polygon points="7.2 6.8 10.6 8.4 7.6 10.2" fill="#fff"/><polygon points="16.8 17.2 13.4 15.6 16.4 13.8" fill="#fff"/>',
  },
  'studio-key': {
    tone: 'gold',
    svg: '<circle cx="8" cy="13.5" r="5" fill="url(#g-gold)"/><circle cx="8" cy="13.5" r="2" fill="#fff"/><path d="M12.2 11l6.8-6.8M16.5 6.7l2.5 2.5M14 9.2l2 2" stroke="url(#g-forest)" stroke-width="2.6" stroke-linecap="round"/>',
  },
  'studio-alert': {
    tone: 'rose',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-rose)"/><rect x="10.9" y="6.8" width="2.2" height="6.8" rx="1.1" fill="#fff"/><circle cx="12" cy="16.4" r="1.35" fill="#fff"/>',
  },
  'studio-info': {
    tone: 'blue',
    svg: '<circle cx="12" cy="12" r="10" fill="url(#g-blue)"/><circle cx="12" cy="7.6" r="1.35" fill="#fff"/><rect x="10.9" y="10.6" width="2.2" height="6.4" rx="1.1" fill="#fff"/>',
  },
  'studio-code': {
    tone: 'forest',
    svg: '<rect x="2.2" y="4" width="19.6" height="16" rx="4.5" fill="url(#g-forest)"/><path d="M8.6 9.2L5.6 12l3 2.8M15.4 9.2l3 2.8-3 2.8M13.1 8.2l-2.2 7.6" fill="none" stroke="url(#g-gold)" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>',
  },
  'studio-palette': {
    tone: 'violet',
    svg: '<path d="M12 2.5c-5.3 0-9.5 4-9.5 9 0 3.7 2.5 5.4 5 5.4 1.2 0 2 .6 2 1.7 0 1.6 1.2 2.9 3.1 2.9 5.2 0 8.9-3.9 8.9-9.5 0-5.4-4.2-9.5-9.5-9.5z" fill="url(#g-violet)"/><circle cx="8" cy="10" r="1.4" fill="#fff"/><circle cx="11.5" cy="7.3" r="1.4" fill="url(#g-gold)"/><circle cx="15.8" cy="9.4" r="1.4" fill="url(#g-emerald)"/>',
  },
}

const resolved = computed(() => ICONS[props.name] || ICONS['insight-spark'])
const svgInner = computed(() => resolved.value.svg)
const resolvedTone = computed(() => props.tone || resolved.value.tone || 'emerald')
</script>

<style scoped>
.qxc-ico-svg {
  display: inline-block;
  flex-shrink: 0;
  vertical-align: middle;
}

.qxc-ico-mount {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: transform 0.18s ease, box-shadow 0.18s ease;
}

.qxc-ico-mount.mount-porcelain {
  background: linear-gradient(180deg, #ffffff 0%, #f5f8f6 100%);
  border: 1px solid rgba(15, 23, 42, 0.06);
  box-shadow: 0 3px 10px rgba(11, 22, 35, 0.06), inset 0 1px 0 #ffffff;
}

.qxc-ico-mount.mount-tinted.tone-emerald { background: #ecfdf5; }
.qxc-ico-mount.mount-tinted.tone-forest { background: #e6f4ef; }
.qxc-ico-mount.mount-tinted.tone-gold { background: #fffbeb; }
.qxc-ico-mount.mount-tinted.tone-blue { background: #eff6ff; }
.qxc-ico-mount.mount-tinted.tone-violet { background: #f5f3ff; }
.qxc-ico-mount.mount-tinted.tone-rose { background: #fff1f2; }
.qxc-ico-mount.mount-tinted.tone-slate { background: #f1f5f9; }
</style>
