<!--
  冻结赛前判断确认弹窗（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/FreezeJudgmentModal.vue
  主要职责：展示后端识别出的研判方向与依据建议，支持逐项调整并冻结落地到判断库，或如实呈现后端拒绝原因。
-->
<template>
  <div class="qxc-modal-mask" @click.self="close">
    <div class="qxc-modal-card freeze-dialog" role="dialog" aria-modal="true" aria-label="冻结为赛前判断">
      <header class="dlg-head">
        <div class="head-left">
          <QxcIcon name="dim-direction" :size="20" mount="tinted" />
          <div class="head-text">
            <h3>冻结为赛前判断</h3>
            <p class="dlg-sub">
              {{ suggestion ? '已按本份报告给出建议，可逐项修改后冻结' : '没能自动识别方向，请手动填写后冻结' }}
            </p>
          </div>
        </div>
        <button type="button" class="dlg-close" aria-label="关闭" @click="close">
          <QxcIcon name="studio-close" :size="16" />
        </button>
      </header>

      <!-- 成功态：冻结后不可覆盖，只提示去哪里查 -->
      <div v-if="frozen" class="done">
        <div class="done-head">
          <QxcIcon name="result-hit" :size="20" />
          <span>已冻结，可在复盘归档查看</span>
        </div>
        <p v-if="frozenSub" class="done-sub tabular">{{ frozenSub }}</p>
        <p class="done-tip">冻结后不可覆盖，如需调整请在那里「修订」产生新版本。</p>
        <footer class="dlg-foot">
          <RouterLink class="qxc-btn qxc-btn-primary" to="/review?tab=judgments" @click="close">去判断台账查看</RouterLink>
          <button type="button" class="qxc-btn qxc-btn-ghost" @click="close">关闭</button>
        </footer>
      </div>

      <template v-else>
        <!-- 比赛：建议里带 fixture_id 就锁死（防止冻结到另一场）；没有则让用户从本会话数据包/ID 里选 -->
        <div class="field">
          <span class="label">比赛</span>
          <div class="control">
            <template v-if="lockedFixture">
              <div class="locked-match">
                <span class="match-name">{{ matchTitle }}</span>
                <em class="match-id mono tabular">{{ form.fixtureId }}</em>
              </div>
            </template>
            <select v-else-if="packOptions.length" v-model="form.fixtureId" class="qxc-select ctrl-full">
              <option v-for="p in packOptions" :key="p.fixture_id" :value="p.fixture_id">
                {{ p.title }} · {{ p.fixture_id }}
              </option>
            </select>
            <input
              v-else
              v-model.trim="form.fixtureId"
              class="qxc-input ctrl-full mono"
              type="text"
              placeholder="比赛 ID（带数据源前缀，如 demo:10001）"
            />
            <p v-if="!lockedFixture && !packOptions.length" class="hint-line">
              本会话还没挂数据包：可以在对话里先挂一场比赛的分析，或按上面的格式填写比赛 ID。
            </p>
          </div>
        </div>

        <!-- 方向：下拉可改；大小球必须给线 -->
        <div class="field">
          <span class="label">方向</span>
          <div class="control">
            <div class="row">
              <select v-model="form.direction" class="qxc-select">
                <option v-for="d in directions" :key="d.value" :value="d.value">{{ d.label }}</option>
              </select>
              <template v-if="needsLine">
                <label class="inline-label">大小球线</label>
                <input
                  v-model.number="form.line"
                  class="qxc-input small-num tabular"
                  type="number"
                  step="0.25"
                  placeholder="如 2.5"
                />
              </template>
            </div>
            <p v-if="needsLine && !lineValid" class="hint-line warn">选了大球/小球，必须填写大小球线（如 2.5）。</p>
          </div>
        </div>

        <!-- 置信度：V5 胶囊分段器 -->
        <div class="field">
          <span class="label">置信度</span>
          <div class="control">
            <div class="qxc-seg-track">
              <button
                v-for="c in confidences"
                :key="c.value"
                type="button"
                class="qxc-seg-btn"
                :class="{ 'is-active': form.confidence === c.value }"
                @click="form.confidence = c.value"
              >{{ c.label }}</button>
            </div>
          </div>
        </div>

        <!-- 依据 -->
        <div class="field">
          <span class="label">依据</span>
          <div class="control">
            <textarea
              v-model="form.note"
              class="qxc-textarea ctrl-full"
              rows="3"
              placeholder="判断依据：关键数据、伤停、市场参考值与本份报告的结论"
            ></textarea>
          </div>
        </div>

        <p v-if="reason" class="reason-line">后端说明：{{ reason }}</p>

        <!-- 硬约束提示 -->
        <p class="rule-line">
          冻结后不可覆盖，只能修订产生新版本；已开赛的比赛不能冻结。
        </p>

        <ErrorNotice
          v-if="store.freeze.error"
          compact
          :error="store.freeze.error"
          title="读取冻结建议失败"
        />
        <ErrorNotice v-if="freezeError" compact :error="freezeError" title="冻结被拒绝" />

        <footer class="dlg-foot">
          <button type="button" class="qxc-btn qxc-btn-primary" :disabled="!canSubmit || saving" @click="submit">
            {{ saving ? '冻结中…' : '确认冻结' }}
          </button>
          <button type="button" class="qxc-btn qxc-btn-ghost" :disabled="saving" @click="close">取消</button>
        </footer>
      </template>
    </div>
  </div>
</template>

<script setup>
/**
 * 冻结赛前判断确认框（web/src/components/chat）。
 *
 * 所属模块：报告 → 判断留痕的确认环节。主要职责：
 * 1. 展示后端建议（POST /api/sessions/{id}/judgment-suggestion 的 suggestion），
 *    并允许逐项修改：方向、大小球线、置信度、依据；
 * 2. 建议为空时允许手动填写（比赛取自当前会话已挂数据包，或手填带前缀的比赛 ID）；
 * 3. 调 POST /api/review/judgments/freeze 落地，带 session_id / message_id / method_name=report:<template>；
 * 4. 后端拒绝（已开赛、已完赛等）用 ErrorNotice 原样转述，不重试、不静默兜底。
 */
import { computed, ref } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import { JUDGMENT_DIRECTIONS, useChatStore } from '../../stores/chat'

const store = useChatStore()

const directions = JUDGMENT_DIRECTIONS
const confidences = [
  { value: 'high', label: '高' },
  { value: 'medium', label: '中' },
  { value: 'low', label: '低' },
]

const suggestion = computed(() => store.freeze.suggestion || null)
const reason = computed(() => store.freeze.reason || '')

/**
 * 建议里的置信度可能是 high/medium/low 或中文高/中/低，统一成接口取值。
 * @param {string} raw 后端建议的 confidence
 * @returns {'high'|'medium'|'low'}
 */
function normConfidence(raw) {
  const s = String(raw || '').trim().toLowerCase()
  if (s === 'high' || s === '高') return 'high'
  if (s === 'low' || s === '低') return 'low'
  return 'medium'
}

/** 建议方向必须是合法取值，否则退回主胜（由用户在弹窗里改）。 */
function normDirection(raw) {
  const s = String(raw || '').trim()
  return directions.some((d) => d.value === s) ? s : 'home_win'
}

/** 当前会话已挂数据包：建议为空时作为比赛候选（避免让用户猜比赛 ID）。 */
const packOptions = computed(() => store.packs.filter((p) => p.fixture_id))

const lockedFixture = computed(() => !!String(suggestion.value?.fixture_id || '').trim())

const matchTitle = computed(() => {
  const s = suggestion.value
  return String(s?.fixture_title || s?.match_title || '').trim() || store.packs[0]?.title || '比赛待确认'
})

const form = ref({
  fixtureId: String(suggestion.value?.fixture_id || store.packs[0]?.fixture_id || '').trim(),
  direction: normDirection(suggestion.value?.direction),
  line: suggestion.value?.line ?? null,
  confidence: normConfidence(suggestion.value?.confidence),
  note: String(suggestion.value?.note || '').trim(),
})

const saving = ref(false)
const frozen = ref(false)
const frozenSub = ref('')
/** 冻结失败的完整信息（ApiError），交给 ErrorNotice 展示 msg + fix */
const freezeError = ref(null)

const needsLine = computed(() => form.value.direction === 'over' || form.value.direction === 'under')
const lineValid = computed(() => {
  const n = Number(form.value.line)
  return Number.isFinite(n) && n > 0
})
const canSubmit = computed(
  () => !!String(form.value.fixtureId || '').trim() && (!needsLine.value || lineValid.value),
)

/**
 * 提交冻结。
 * 大小球以外的方向不带 line；依据为空则不带 note。
 */
async function submit() {
  if (!canSubmit.value || saving.value) return
  saving.value = true
  freezeError.value = null
  const payload = {
    fixture_id: String(form.value.fixtureId || '').trim(),
    direction: form.value.direction,
    confidence: form.value.confidence,
    note: form.value.note.trim(),
    session_id: store.freeze.sessionId,
  }
  if (store.freeze.template) payload.method_name = `report:${store.freeze.template}`
  if (store.freeze.messageId != null) payload.message_id = store.freeze.messageId
  if (needsLine.value) payload.line = Number(form.value.line)
  const res = await store.submitFreezeJudgment(payload)
  saving.value = false
  if (!res.ok) {
    freezeError.value = res.error?.type ? res.error : { msg: res.error?.message || '冻结失败', fix: '' }
    return
  }
  const created = res.data || {}
  const jid = created.id ?? created.judgment?.id ?? created.judgment_id ?? null
  frozen.value = true
  frozenSub.value = [
    jid != null ? `判断 #${jid}` : '',
    `${matchTitle.value} · ${directionLabel(form.value.direction)}`,
  ]
    .filter(Boolean)
    .join(' · ')
}

/** 方向取值 → 中文（成功提示用）。 */
function directionLabel(value) {
  return directions.find((d) => d.value === value)?.label || value
}

/** 关闭弹窗并清空 store 里的冻结状态（下次点开重新取建议）。 */
function close() {
  if (saving.value) return
  store.closeFreeze()
}
</script>

<style scoped>
.freeze-dialog {
  width: min(560px, 100%);
  max-height: 88vh;
  overflow-y: auto;
  padding: 18px 20px 16px;
  gap: 12px;
}

.dlg-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid var(--hairline);
  padding-bottom: 12px;
}

.head-left {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  min-width: 0;
}

.head-text h3 {
  margin: 0 0 3px;
  font-size: 16px;
  font-weight: 800;
  color: var(--ink-1);
}

.dlg-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.5;
}

.dlg-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  padding: 4px;
  border-radius: var(--r-sm);
  opacity: 0.75;
  transition: opacity var(--qxc-motion), background-color var(--qxc-motion);
}
.dlg-close:hover {
  opacity: 1;
  background: var(--surface-2);
}

.field {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}

.label {
  flex: 0 0 48px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-2);
  padding-top: 8px;
}

.control {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.inline-label {
  font-size: 12px;
  color: var(--ink-2);
  font-weight: 600;
}

.locked-match {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding-top: 6px;
  flex-wrap: wrap;
}

.match-name {
  font-size: 14px;
  font-weight: 700;
  color: var(--ink-1);
}

.match-id {
  font-style: normal;
  font-size: 11.5px;
  color: var(--ink-3);
}

.ctrl-full {
  width: 100%;
}

.small-num {
  width: 110px;
}

.hint-line {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-3);
  line-height: 1.55;
}

.hint-line.warn {
  color: var(--rose-600);
}

.reason-line {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.55;
}

.rule-line {
  margin: 2px 0 0;
  padding: 9px 12px;
  border-radius: var(--r-md);
  background: var(--gold-50);
  border: 1px solid rgba(217, 119, 6, 0.25);
  color: var(--gold-700);
  font-size: 12px;
  line-height: 1.55;
}

.dlg-foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  border-top: 1px solid var(--hairline);
  padding-top: 12px;
  margin-top: 2px;
}

.done {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 6px 0 2px;
}

.done-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14.5px;
  font-weight: 800;
  color: var(--pitch-700);
}

.done-sub {
  margin: 0;
  font-size: 13px;
  color: var(--ink-1);
  font-weight: 600;
}

.done-tip {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}
</style>
