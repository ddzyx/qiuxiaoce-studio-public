<!--
  球小策 Studio 统一品牌组合组件（QxcBrandLockup.vue）

  所属模块：web/src/components/common。
  主要职责：统一渲染「Logo 盾标 + 球小策字标 + 精致轻量 Studio 印章」三件套，
           确保顶部导航栏（size="sm"）与推演欢迎页主舞台（size="lg"）比例协调、风格完全一致。
-->
<template>
  <div class="qxc-brand-lockup" :class="[`is-${size}`, { 'compact-mobile': compactMobile }]">
    <img class="bl-icon" src="../../assets/logo-icon.png" alt="球小策" />
    <img class="bl-wordmark" src="../../assets/logo-wordmark.png" alt="球小策" />
    <span class="bl-divider" aria-hidden="true" />
    <span class="bl-studio">Studio</span>
  </div>
</template>

<script setup>
defineProps({
  size: {
    type: String,
    default: 'sm', // sm | lg
  },
  compactMobile: {
    type: Boolean,
    default: false,
  },
})
</script>

<style scoped>
.qxc-brand-lockup {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  user-select: none;
}

.bl-icon {
  object-fit: cover;
  display: block;
  flex-shrink: 0;
}

.bl-wordmark {
  width: auto;
  display: block;
  object-fit: contain;
  flex-shrink: 0;
}

.bl-divider {
  width: 1px;
  background: rgba(4, 36, 26, 0.14);
  flex-shrink: 0;
}

.bl-studio {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #ecfdf5 0%, #fef9e7 100%);
  border: 1px solid rgba(5, 150, 105, 0.22);
  color: var(--pitch-800);
  font-weight: 700;
  letter-spacing: 0.04em;
  line-height: 1;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.7);
  flex-shrink: 0;
}

/* 顶栏紧凑规格 */
.is-sm {
  gap: 8px;
}

.is-sm .bl-icon {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  box-shadow: 0 3px 9px rgba(4, 36, 26, 0.18);
}

.is-sm .bl-wordmark {
  height: 21px;
}

.is-sm .bl-divider {
  height: 13px;
}

.is-sm .bl-studio {
  height: 19px;
  padding: 0 7px;
  border-radius: 6px;
  font-size: 10.5px;
}

/* 欢迎舞台展示规格 */
.is-lg {
  gap: 10px;
}

.is-lg .bl-icon {
  width: 42px;
  height: 42px;
  border-radius: 12px;
  box-shadow: 0 6px 16px rgba(4, 36, 26, 0.18);
}

.is-lg .bl-wordmark {
  height: 29px;
}

.is-lg .bl-divider {
  height: 17px;
}

.is-lg .bl-studio {
  height: 23px;
  padding: 0 9px;
  border-radius: 7px;
  font-size: 12px;
}

@media (max-width: 768px) {
  .is-sm.compact-mobile {
    gap: 6px;
  }

  .is-sm.compact-mobile .bl-icon {
    width: 28px;
    height: 28px;
    border-radius: 8px;
  }

  .is-sm.compact-mobile .bl-wordmark {
    height: 19px;
  }

  .is-sm.compact-mobile .bl-divider {
    height: 11px;
  }

  .is-sm.compact-mobile .bl-studio {
    height: 17px;
    padding: 0 5px;
    font-size: 9.5px;
  }

  .is-lg .bl-icon {
    width: 36px;
    height: 36px;
    border-radius: 10px;
  }

  .is-lg .bl-wordmark {
    height: 24px;
  }

  .is-lg .bl-divider {
    height: 14px;
  }

  .is-lg .bl-studio {
    height: 20px;
    padding: 0 7px;
    font-size: 11px;
  }
}
</style>
