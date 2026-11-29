<!--
  首次登录前引导与协议确认弹窗（LoginConsentModal.vue）

  所属模块：web/src/components/common。
  主要职责：
  1. 第 1 步（notice）：告知用户登录并非必须，本地运行与本地数据无需登录，仅云端数据源/云同步需要；
  2. 第 2 步（agreement）：展示球小策账号注册/登录使用协议与隐私声明并要求勾选确认，确认后才触发登录。
  仅在用户首次点击登录且尚未确认时弹出一次，确认后由 auth store 持久化，后续登录不再重复打扰。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="qxc-modal-mask lg-mask" @click.self="emit('cancel')">
      <div
        class="qxc-modal-card lg-dialog"
        role="dialog"
        aria-modal="true"
        :aria-label="step === 'notice' ? '本地运行无需登录提示' : '账号注册与使用隐私协议'"
      >
        <header class="lg-head">
          <div class="lg-head-main">
            <div class="lg-badges">
              <span class="qxc-pill" :class="step === 'notice' ? 'emerald' : 'forest'">
                <QxcIcon :name="step === 'notice' ? 'access-lock' : 'social-open-audit'" size="13" />
                <span>{{ step === 'notice' ? '纯本地优先 · 可选登录' : '账号注册 · 使用与隐私协议' }}</span>
              </span>
              <span class="lg-step-tag">第 {{ step === 'notice' ? '1' : '2' }} 步 / 共 2 步</span>
            </div>
            <h3>{{ step === 'notice' ? '登录球小策账号并非必须' : '确认注册与使用隐私协议' }}</h3>
            <p class="lg-sub">
              {{
                step === 'notice'
                  ? '工作台默认在你的本机独立运行，使用本地数据、演示数据包与常规推演复盘不需要登录。'
                  : '同意下方使用与隐私协议后将打开微信扫码登录/注册页；本引导仅首次出现一次。'
              }}
            </p>
          </div>
          <button type="button" class="lg-close" aria-label="关闭" @click="emit('cancel')">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </header>

        <!-- 第 1 步：登录非必须说明 -->
        <template v-if="step === 'notice'">
          <div class="lg-body">
            <div class="lg-cards">
              <div class="lg-item">
                <QxcIcon name="access-lock" size="18" mount="tinted" tone="emerald" />
                <div>
                  <b>本地运行与本地数据无需登录</b>
                  <p>导入本地表格/资料、使用内置虚构演示包、连接你自己配置的大模型进行推演和复盘，全部免登录可用。</p>
                </div>
              </div>
              <div class="lg-item">
                <QxcIcon name="status-compliance" size="18" mount="tinted" tone="blue" />
                <div>
                  <b>数据与密钥默认只留本机</b>
                  <p>不登录时工作台零账号绑定；研究会话、判断台账、附件与大模型 API Key 仅保存在你的电脑本地。</p>
                </div>
              </div>
              <div class="lg-item">
                <QxcIcon name="studio-cloud" size="18" mount="tinted" tone="gold" />
                <div>
                  <b>何时才需要登录账号</b>
                  <p>仅当你希望接入球小策官方云端数据源（按账号点数计费）或启用跨设备云端备份同步时，才需要登录。</p>
                </div>
              </div>
            </div>
            <p class="lg-once-tip">提示：本说明仅在首次点击登录时显示一次，确认协议后后续登录将直接跳转。</p>
          </div>

          <footer class="lg-foot">
            <button type="button" class="qxc-btn qxc-btn-ghost" @click="emit('cancel')">暂不登录，本地使用</button>
            <button type="button" class="qxc-btn qxc-btn-primary" @click="step = 'agreement'">
              <span>继续登录</span>
              <QxcIcon name="studio-chevron-right" size="14" />
            </button>
          </footer>
        </template>

        <!-- 第 2 步：注册 / 使用与隐私协议确认 -->
        <template v-else>
          <div class="lg-scroll">
            <section class="lg-sec">
              <h4>一、账号注册与授权范围说明</h4>
              <ol>
                <li>
                  <b>扫码登录与新账号注册</b>：点击确认前往后将打开球小策官网微信扫码页；若该微信尚未关联账号，可在扫码页面按提示确认协议后创建新账号。
                </li>
                <li>
                  <b>最小权限授权</b>：本机工作台仅申请读取账号基础资料（昵称、头像）、点数余额与数据服务订阅状态（只读），不会获取你的微信好友或隐私信息；你可随时在「系统设置 → 数据源与账号」退出登录。
                </li>
              </ol>
            </section>

            <section class="lg-sec">
              <h4>二、使用协议与合规边界</h4>
              <ol>
                <li>
                  <b>研究参考定位</b>：官方云端赛事数据及 AI 分析输出仅供足球研究与复盘参考，<b>不构成任何体育博彩、投注、投资或理财建议</b>，亦不对比赛结果作准确率承诺。
                </li>
                <li>
                  <b>合规使用要求</b>：请遵守所在国家与地区法律法规，不得将球小策账号、开放平台接口或工作台成果用于非法赌博、恶意采集或侵权用途。
                </li>
              </ol>
            </section>

            <section class="lg-sec">
              <h4>三、隐私声明与本机密钥隔离</h4>
              <ol>
                <li>
                  <b>密钥永不上云</b>：登录球小策账号后，你在工作台配置的大模型 API Key 与第三方服务令牌仍仅存放在本机受保护的凭据文件中，<b>绝不会上传至球小策服务器</b>。
                </li>
                <li>
                  <b>按需通信与可控退出</b>：云同步开关默认关闭；仅在你主动查询云端数据源或开启云同步时向官网发起通信，你可随时关闭云端开关或导出本地备份。
                </li>
              </ol>
            </section>

            <div class="lg-links">
              <span>协议全文：</span>
              <a :href="USER_AGREEMENT_URL" target="_blank" rel="noopener noreferrer">《球小策用户协议》</a>
              <a :href="PRIVACY_POLICY_URL" target="_blank" rel="noopener noreferrer">《球小策隐私政策》</a>
              <button type="button" class="lg-link-btn" @click="emit('open-workbench-legal')">《工作台使用协议与隐私声明》</button>
            </div>
          </div>

          <footer class="lg-foot lg-foot-agree">
            <label class="lg-agree">
              <input v-model="agreed" type="checkbox" />
              <span>我已阅读并同意《用户协议》《隐私政策》及上述账号注册、使用与隐私说明</span>
            </label>
            <div class="lg-actions">
              <button type="button" class="qxc-btn qxc-btn-ghost" @click="step = 'notice'">返回上一步</button>
              <button type="button" class="qxc-btn qxc-btn-ghost" @click="emit('cancel')">取消</button>
              <button
                type="button"
                class="qxc-btn qxc-btn-primary lg-submit"
                :disabled="!agreed || submitting"
                @click="onConfirm"
              >
                <QxcIcon name="studio-check" size="15" />
                <span>{{ submitting ? '正在发起登录…' : '确认并前往登录' }}</span>
              </button>
            </div>
          </footer>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
/**
 * 首次点击登录前的双步引导弹窗组件（非必须登录提醒 → 使用与隐私协议确认）。
 */
import { ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'

const USER_AGREEMENT_URL = 'https://www.qiuxiaoce.com/user-agreement/'
const PRIVACY_POLICY_URL = 'https://www.qiuxiaoce.com/privacy-policy/'

const props = defineProps({
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['cancel', 'confirm', 'open-workbench-legal'])

const step = ref('notice')
const agreed = ref(false)
const submitting = ref(false)

watch(() => props.open, (v) => {
  if (v) {
    step.value = 'notice'
    agreed.value = false
    submitting.value = false
  }
})

/** 确认同意协议并通知外层发起微信扫码登录。 */
async function onConfirm() {
  if (!agreed.value || submitting.value) return
  submitting.value = true
  try {
    await emit('confirm')
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.lg-mask {
  z-index: 1400;
  padding: 16px;
}
.lg-dialog {
  width: min(680px, 100%);
  max-height: min(88vh, 780px);
  padding: 0;
}
.lg-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 22px 14px;
  border-bottom: 1px solid var(--hairline);
  background: linear-gradient(135deg, #ffffff 0%, #f1faf5 100%);
}
.lg-badges {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.lg-step-tag {
  font-size: 12px;
  color: var(--ink-3);
  font-weight: 600;
}
.lg-head h3 {
  margin: 8px 0 4px;
  font-size: 19px;
  color: var(--ink-1);
}
.lg-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.55;
}
.lg-close {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: 1px solid var(--hairline);
  background: #fff;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.lg-body {
  padding: 18px 22px 14px;
  background: #fff;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.lg-cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.lg-item {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 14px;
  border-radius: 12px;
  background: #fafcfb;
  border: 1px solid var(--hairline);
}
.lg-item b {
  display: block;
  font-size: 13.5px;
  color: var(--ink-1);
  margin-bottom: 2px;
}
.lg-item p {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.6;
}
.lg-once-tip {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}
.lg-scroll {
  flex: 1;
  min-height: 180px;
  overflow-y: auto;
  padding: 16px 22px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: #fff;
}
.lg-sec h4 {
  margin: 0 0 8px;
  font-size: 14px;
  color: var(--pitch-800, #065f46);
  border-left: 3px solid var(--pitch-600, #059669);
  padding-left: 8px;
}
.lg-sec ol {
  margin: 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.8px;
  line-height: 1.7;
  color: var(--ink-2);
}
.lg-links {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8faf9;
  border: 1px solid var(--hairline);
  font-size: 12.5px;
  color: var(--ink-2);
}
.lg-links a,
.lg-link-btn {
  color: var(--pitch-700, #15803d);
  font-weight: 600;
  text-decoration: none;
  background: none;
  border: 0;
  padding: 0;
  font: inherit;
  cursor: pointer;
}
.lg-links a:hover,
.lg-link-btn:hover {
  text-decoration: underline;
}
.lg-foot {
  padding: 14px 22px;
  border-top: 1px solid var(--hairline);
  background: #fafcfb;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  flex-wrap: wrap;
}
.lg-foot-agree {
  justify-content: space-between;
}
.lg-agree {
  display: inline-flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 12.8px;
  color: var(--ink-1);
  font-weight: 600;
  cursor: pointer;
  flex: 1;
  min-width: 260px;
}
.lg-agree input {
  margin-top: 3px;
  width: 16px;
  height: 16px;
  accent-color: var(--pitch-600, #059669);
  cursor: pointer;
}
.lg-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.lg-submit {
  min-width: 148px;
  justify-content: center;
}
</style>
