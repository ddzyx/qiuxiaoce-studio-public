<!--
  首次使用合意协议与隐私声明弹窗（LegalConsentModal.vue · V5 绿茵精工版）

  所属模块：web/src/components/common。
  职责：
  将《用户使用协议》《数据隐私声明》《MIT 开源许可说明》《合规与使用限制》合为一体：
  1. mode="consent"：首次启动仅弹出一次，勾选确认并点击「同意并进入工作台」后持久化，不再反复打扰；
  2. mode="readonly"：在「系统设置 → 关于与版本更新」或顶栏隐私状态明细中随时回看全文。
-->
<template>
  <Teleport to="body">
    <div v-if="open" class="qxc-modal-mask lc-mask" @click.self="onMaskClick">
      <div class="qxc-modal-card lc-dialog" role="dialog" aria-modal="true" aria-label="球小策 Studio 使用协议与隐私声明">
        <header class="lc-head">
          <div class="lc-head-main">
            <div class="lc-badges">
              <span class="qxc-pill forest">
                <QxcIcon name="social-open-audit" size="13" />
                <span>使用协议与隐私声明</span>
              </span>
              <span class="lc-ver">版本 {{ currentVersion }} · 开源许可（MIT）</span>
            </div>
            <h3>欢迎使用球小策 Studio</h3>
            <p class="lc-sub">
              本地优先的足球数据研究工作台。请在开始使用前了解软件开源许可、数据保存方式与合规边界（仅首次确认一次）。
            </p>
          </div>
          <button v-if="mode === 'readonly'" type="button" class="lc-close" aria-label="关闭" @click="emit('close')">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </header>

        <!-- 顶部核心承诺三要点 -->
        <div class="lc-highlights">
          <div class="hl-item">
            <QxcIcon name="access-lock" size="16" mount="tinted" tone="emerald" />
            <div>
              <b>默认纯本地运行</b>
              <span>会话、判断库、账本与密钥仅存你自己的电脑</span>
            </div>
          </div>
          <div class="hl-item">
            <QxcIcon name="status-compliance" size="16" mount="tinted" tone="blue" />
            <div>
              <b>零遥测 · 密钥不上云</b>
              <span>默认全关遥测与云同步，密钥永不回传</span>
            </div>
          </div>
          <div class="hl-item">
            <QxcIcon name="social-open-audit" size="16" mount="tinted" tone="gold" />
            <div>
              <b>仅限研究 · 合规边界</b>
              <span>不提供投注建议、不作准确率承诺</span>
            </div>
          </div>
        </div>

        <!-- 整合协议正文（四章正规条款） -->
        <div class="lc-scroll">
          <section class="lc-sec">
            <h4>一、软件性质与合规使用限制（用户协议）</h4>
            <ol>
              <li>
                <b>产品定位</b>：球小策 Studio 是一款运行于用户本地设备的数据整理、比赛复盘与人工智能辅助分析工作台。软件本身不作为公共互联网服务端运营，用户对本机部署的运行环境及接入的外部模型/数据负独立责任。
              </li>
              <li>
                <b>非投注与非承诺声明</b>：工作台基于历史公开数据或用户自行导入的表格生成研究参考报告。<b>所有分析与结果仅供参考，不构成任何体育博彩、投注、投资或理财建议，亦不对未来比赛结果作任何准确率或收益承诺。</b>
              </li>
              <li>
                <b>合法合规限制</b>：用户须严格遵守所在国家与地区的法律法规，严禁将本软件（及其内置插件或代码修改版本）用于非法赌博经营、违规引流、虚假宣传、恶意爬虫攻击或侵犯第三方合法权益的活动。
              </li>
              <li>
                <b>禁止误导标注</b>：在公开分发、二次开发或对外展示成果时，应如实标注结果由人工智能辅助生成且基于何种数据源，不得隐去风险提示或冒充官方机构背书。
              </li>
            </ol>
          </section>

          <section class="lc-sec">
            <h4>二、数据隐私与本地/云端流向声明</h4>
            <ol>
              <li>
                <b>本地优先与零默认外发</b>：在默认「纯本地运行」状态下，你的研究会话、研报文档、赛前判断、用量账本、本地导入数据与附件材料仅写入本机数据目录（<code>data/</code>），系统内置遥测、云同步与样本训练同意开关默认全部处于<b>关闭</b>状态。
              </li>
              <li>
                <b>访问密钥安全边界</b>：你填写的大模型 API Key 与第三方服务令牌仅通过专用凭据模块保存在本机受保护的凭据文件中（如 <code>server/.env</code> 或数据目录 <code>credentials.env</code>），<b>绝不会上传至球小策服务器，也不会随 <code>.qxcbackup</code> 离线备份包外发</b>。
              </li>
              <li>
                <b>外部连接按需触发说明</b>：本软件仅在你主动配置或开启以下功能时对外发起网络通信：
                ① 调用你自行配置的大模型网关进行推理；
                ② 主动登录球小策账号并启用官方云端数据源或云同步；
                ③ 联网刷新官网模型列表、校验 Ed25519 签名版本清单或检测开源引擎版本。界面顶栏会实时明确显示当前处于「纯本地运行」「本地保存 · 云端取数」或「已开启云端同步」。
              </li>
              <li>
                <b>随时撤回与导出</b>：你可以随时在「系统设置 → 备份与隐私」关闭任意云端开关、导出全量离线备份，或直接删除本机数据目录。
              </li>
            </ol>
          </section>

          <section class="lc-sec">
            <h4>三、开源许可协议与免责声明（MIT License）</h4>
            <ol>
              <li>
                <b>开源授权范围</b>：球小策 Studio 开源代码部分依据 <b>MIT License（Copyright &copy; 2026 Qiuxiaoce）</b> 发布——你可以自由使用、复制、修改、合并、发布或分发本软件源码，但须在软件副本及重要衍生部分保留原版权声明与许可条款。
              </li>
              <li>
                <b>无担保与免责</b>：本软件及内置演示数据（100% 虚构示例数据）均按<b>「现状（AS IS）」</b>提供，不对适销性、特定用途适用性及连续无故障运行作任何明示或默示担保。因使用或无法使用本软件导致的直接或间接损失，著作权人与贡献者不承担赔偿责任。
              </li>
              <li>
                <b>第三方服务与开源组件</b>：软件集成的推理引擎（<code>deepseek-harness</code>）、基础框架（Vue / FastAPI）及用户自选安装的三方插件与大模型服务，分别受其各自许可协议与服务条款约束；第三方模型/接口产生的费用与服务稳定性由用户与对应服务商自行结算与负责。
              </li>
            </ol>
          </section>

          <section class="lc-sec">
            <h4>四、本机自修能力与用户责任提醒</h4>
            <ol>
              <li>
                <b>AI 管家本地运维</b>：内置「AI 管家」具备读写本机项目源码、检查日志及通过沙箱门禁升级引擎的能力，默认每次自动修改前会先建立源码恢复快照（并有独立应急救援台作为保活兜底），但涉及重要二次开发前仍建议通过「导出 .qxcbackup 备份」或代码版本管理做好冗余备份。
              </li>
              <li>
                <b>严禁泄露个人凭据</b>：分享工作台截图、错误日志或代码仓库时，请注意保护好个人密钥、内部地址与隐私数据。
              </li>
            </ol>
          </section>
        </div>

        <footer class="lc-foot">
          <template v-if="mode === 'consent'">
            <label class="lc-agree">
              <input v-model="checked" type="checkbox" />
              <span>我已阅读并理解上述《用户使用协议》《数据隐私声明》《MIT 开源许可》与使用限制</span>
            </label>
            <div class="lc-actions">
              <span v-if="errText" class="lc-err">{{ errText }}</span>
              <button
                type="button"
                class="qxc-btn qxc-btn-primary lc-submit"
                :disabled="!checked || saving"
                @click="onAccept"
              >
                <QxcIcon name="studio-check" size="15" />
                <span>{{ saving ? '正在保存确认…' : '同意并进入工作台' }}</span>
              </button>
            </div>
          </template>
          <template v-else>
            <span class="lc-accepted-note">
              {{ acceptedAtText ? `已于 ${acceptedAtText} 确认同意（版本 ${currentVersion}）` : '协议文本只读预览' }}
            </span>
            <button type="button" class="qxc-btn qxc-btn-primary" @click="emit('close')">我知道了</button>
          </template>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import QxcIcon from './QxcIcon.vue'
import { api } from '../../api/client'

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: 'consent' }, // consent | readonly
  currentVersion: { type: String, default: '2026.11' },
  acceptedAt: { type: Number, default: 0 },
})

const emit = defineEmits(['accepted', 'close'])

const checked = ref(false)
const saving = ref(false)
const errText = ref('')

watch(() => props.open, (v) => {
  if (v) {
    checked.value = false
    errText.value = ''
  }
})

const acceptedAtText = computed(() => {
  if (!props.acceptedAt) return ''
  return new Date(props.acceptedAt * 1000).toLocaleString('zh-CN', { hour12: false })
})

function onMaskClick() {
  if (props.mode === 'readonly') emit('close')
}

async function onAccept() {
  if (!checked.value || saving.value) return
  saving.value = true
  errText.value = ''
  try {
    const res = await api.post('/api/system/legal-consent', { version: props.currentVersion })
    try {
      localStorage.setItem('qxc_legal_consent_ver', props.currentVersion)
    } catch {
      // 忽略禁用本地存储场景
    }
    emit('accepted', res)
  } catch (err) {
    errText.value = err?.msg || '保存确认失败，请确认本机服务运行正常'
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.lc-mask {
  z-index: 1500;
  padding: 16px;
}
.lc-dialog {
  width: min(760px, 100%);
  max-height: min(88vh, 840px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 0;
}
.lc-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 22px 14px;
  border-bottom: 1px solid var(--hairline);
  background: linear-gradient(135deg, #ffffff 0%, #f1faf5 100%);
}
.lc-badges { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.lc-ver { font-size: 12px; color: var(--ink-3); font-weight: 600; }
.lc-head h3 { margin: 8px 0 4px; font-size: 19px; color: var(--ink-1); }
.lc-sub { margin: 0; font-size: 12.5px; color: var(--ink-2); line-height: 1.55; }
.lc-close {
  width: 30px; height: 30px;
  border-radius: 50%;
  border: 1px solid var(--hairline);
  background: #fff;
  cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}
.lc-highlights {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
  padding: 12px 22px;
  border-bottom: 1px solid var(--hairline);
  background: #fafcfb;
}
@media (max-width: 680px) {
  .lc-highlights { grid-template-columns: 1fr; padding: 10px 16px; }
}
.hl-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 10px;
  background: #fff;
  border: 1px solid var(--hairline);
}
.hl-item b { display: block; font-size: 12.5px; color: var(--ink-1); }
.hl-item span { display: block; font-size: 11.5px; color: var(--ink-3); line-height: 1.4; }
.lc-scroll {
  flex: 1;
  min-height: 180px;
  overflow-y: auto;
  padding: 16px 22px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: #fff;
}
.lc-sec h4 {
  margin: 0 0 8px;
  font-size: 14px;
  color: var(--pitch-800, #065f46);
  border-left: 3px solid var(--pitch-600, #059669);
  padding-left: 8px;
}
.lc-sec ol {
  margin: 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.8px;
  line-height: 1.7;
  color: var(--ink-2);
}
.lc-sec code {
  background: #f1f5f9;
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 11.8px;
}
.lc-foot {
  padding: 14px 22px;
  border-top: 1px solid var(--hairline);
  background: #fafcfb;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.lc-agree {
  display: inline-flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 12.8px;
  color: var(--ink-1);
  font-weight: 600;
  cursor: pointer;
  flex: 1;
  min-width: 240px;
}
.lc-agree input { margin-top: 3px; width: 16px; height: 16px; accent-color: var(--pitch-600, #059669); cursor: pointer; }
.lc-actions { display: flex; align-items: center; gap: 10px; }
.lc-err { font-size: 12px; color: var(--rose-600, #e11d48); }
.lc-submit { min-width: 158px; justify-content: center; }
.lc-accepted-note { font-size: 12px; color: var(--ink-3); }
</style>
