<!--
  全局 V2 宝石面性渐变 SVG <defs> 定义池。
  所属模块：web/src/components/common/QxcSvgDefs.vue
  主要职责：在 App.vue 根部仅挂载一次 14 组 135° 定向宝石渐变，供全站 QxcIcon 共享引用，
           避免在多个组件内重复定义同名 gradient id 造成浏览器渐变失效。
-->
<template>
  <svg class="qxc-svg-defs" width="0" height="0" aria-hidden="true">
    <defs>
      <linearGradient id="g-emerald" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#34D399" />
        <stop offset="100%" stop-color="#047857" />
      </linearGradient>
      <linearGradient id="g-forest" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#0B5D45" />
        <stop offset="100%" stop-color="#04241A" />
      </linearGradient>
      <linearGradient id="g-gold" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#FCD34D" />
        <stop offset="100%" stop-color="#D97706" />
      </linearGradient>
      <linearGradient id="g-blue" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#60A5FA" />
        <stop offset="100%" stop-color="#1D4ED8" />
      </linearGradient>
      <linearGradient id="g-cyan" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#22D3EE" />
        <stop offset="100%" stop-color="#0284C7" />
      </linearGradient>
      <linearGradient id="g-violet" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#A78BFA" />
        <stop offset="100%" stop-color="#6D28D9" />
      </linearGradient>
      <linearGradient id="g-rose" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#FB7185" />
        <stop offset="100%" stop-color="#E11D48" />
      </linearGradient>
      <linearGradient id="g-slate" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#64748B" />
        <stop offset="100%" stop-color="#1E293B" />
      </linearGradient>
      <linearGradient id="g-soft_emerald" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#D1FAE5" />
        <stop offset="100%" stop-color="#A7F3D0" />
      </linearGradient>
      <linearGradient id="g-soft_gold" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#FEF3C7" />
        <stop offset="100%" stop-color="#FDE68A" />
      </linearGradient>
      <linearGradient id="g-soft_blue" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#DBEAFE" />
        <stop offset="100%" stop-color="#BFDBFE" />
      </linearGradient>
      <linearGradient id="g-soft_violet" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#EDE9FE" />
        <stop offset="100%" stop-color="#DDD6FE" />
      </linearGradient>
      <linearGradient id="g-soft_rose" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#FFE4E6" />
        <stop offset="100%" stop-color="#FECDD3" />
      </linearGradient>
      <linearGradient id="g-soft_slate" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#E2E8F0" />
        <stop offset="100%" stop-color="#CBD5E1" />
      </linearGradient>
    </defs>
  </svg>
</template>
