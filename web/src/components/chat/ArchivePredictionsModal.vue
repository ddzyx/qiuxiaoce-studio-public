<!--
  存入复盘归档确认弹窗（V5 绿茵精工风格）。
  所属模块：web/src/components/chat/ArchivePredictionsModal.vue
  主要职责：调用后端从当前分析报告（支持单场或多场）自动抽取标准四维预测 JSON，
  供用户预览、勾选与微调后连同报告正文一并入库到「复盘与账本」。
-->
<template>
  <Teleport to="body">
    <div class="qxc-modal-mask" @click.self="close">
      <div class="qxc-modal-card archive-dialog" role="dialog" aria-modal="true" aria-label="存入复盘归档">
        <header class="dlg-head">
          <div class="head-left">
            <QxcIcon name="studio-book" :size="20" mount="tinted" tone="emerald" />
            <div class="head-text">
              <h3>存入复盘归档</h3>
              <p class="dlg-sub">
                自动提取本轮分析涉及的场次与四维预测（胜平负 / 比分 / 进球数 / 半全场），赛后可零点数核验命中率
              </p>
            </div>
          </div>
          <button type="button" class="dlg-close" aria-label="关闭" @click="close">
            <QxcIcon name="studio-close" :size="16" />
          </button>
        </header>

        <!-- 成功态 -->
        <div v-if="doneInfo" class="done-box">
          <div class="done-head">
            <QxcIcon name="result-hit" :size="20" />
            <span>已成功存入复盘归档</span>
          </div>
          <p class="done-sub">
            报告《{{ doneInfo.title }}》已保存，并入库 <b>{{ doneInfo.predCount }}</b> 场结构化预测卡片。
          </p>
          <p class="done-tip">
            赛后进入「复盘与账本」会自动优先核对本地缓存（0 点数），也可单场点击「AI 联网复盘」或「接口拉赛果」。
          </p>
          <footer class="dlg-foot">
            <RouterLink class="qxc-btn qxc-btn-primary" to="/review?tab=predictions" @click="close">
              去复盘看板查看
            </RouterLink>
            <button type="button" class="qxc-btn qxc-btn-ghost" @click="close">留在当前会话</button>
          </footer>
        </div>

        <!-- 编辑确认态 -->
        <template v-else>
          <div class="field-block">
            <label class="field-lbl">归档报告标题</label>
            <input
              v-model.trim="title"
              class="qxc-input ctrl-full"
              type="text"
              maxlength="200"
              placeholder="输入归档标题…"
            />
          </div>

          <div class="extract-head">
            <div class="eh-left">
              <span class="field-lbl">结构化比赛预测清单（支持单次多场）</span>
              <span v-if="!extracting" class="qxc-pill slate">{{ extractorLabel }}</span>
            </div>
            <button
              type="button"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              :disabled="extracting || saving"
              @click="addEmptyMatch"
            >
              <QxcIcon name="studio-plus" :size="13" />
              <span>手动添加场次</span>
            </button>
          </div>

          <div v-if="extracting" class="loading-box">
            <span class="spinner" aria-hidden="true"></span>
            <span>正在从分析正文识别场次与四维预测字段…</span>
          </div>

          <div v-else-if="!cards.length" class="empty-extract">
            <p>本轮回复未识别到具体场次对阵，仍可直接归档完整报告原文，或点击右上角「手动添加场次」记录四维预测。</p>
          </div>

          <div v-else class="cards-list">
            <div
              v-for="(c, idx) in cards"
              :key="idx"
              class="match-card"
              :class="{ unchecked: !c.checked }"
            >
              <div class="mc-top">
                <label class="mc-check">
                  <input v-model="c.checked" type="checkbox" />
                  <span>入库本场 (#{{ idx + 1 }})</span>
                </label>
                <span v-if="c.fixture_id" class="qxc-pill emerald mono">{{ c.fixture_id }}</span>
                <button
                  type="button"
                  class="mc-del"
                  title="移除该场"
                  @click="removeMatch(idx)"
                >移除</button>
              </div>

              <div class="mc-grid-basic">
                <input v-model.trim="c.match_code" class="qxc-input sm" placeholder="编号 如 周日010" />
                <input v-model.trim="c.league" class="qxc-input sm" placeholder="联赛 如 英超" />
                <input v-model.trim="c.home_team" class="qxc-input sm" placeholder="主队名称（必填）" />
                <input v-model.trim="c.away_team" class="qxc-input sm" placeholder="客队名称（必填）" />
                <input v-model.trim="c.kickoff_text" class="qxc-input sm" placeholder="开球时间 如 2026-11-30 00:30" />
                <select v-model="c.confidence" class="qxc-select sm">
                  <option value="">置信度：未标</option>
                  <option value="高">置信度：高</option>
                  <option value="中">置信度：中</option>
                  <option value="低">置信度：低</option>
                </select>
              </div>

              <div class="mc-grid-dims">
                <label class="dim-item">
                  <span>胜平负方向</span>
                  <input v-model.trim="c.spf" class="qxc-input sm" placeholder="胜 / 平 / 负 / 胜平" />
                </label>
                <label class="dim-item">
                  <span>比分参考（逗号分隔）</span>
                  <input v-model.trim="c.scoreText" class="qxc-input sm" placeholder="如 1-1, 2-1" />
                </label>
                <label class="dim-item">
                  <span>总进球数（逗号分隔）</span>
                  <input v-model.trim="c.goalsText" class="qxc-input sm" placeholder="如 2, 3 或 2-3" />
                </label>
                <label class="dim-item">
                  <span>半全场（逗号分隔）</span>
                  <input v-model.trim="c.bqcText" class="qxc-input sm" placeholder="如 平-平, 胜-平" />
                </label>
              </div>

              <input
                v-model.trim="c.summary"
                class="qxc-input sm ctrl-full"
                placeholder="一句话研判摘要（可选）"
              />
            </div>
          </div>

          <ErrorNotice v-if="saveErr" compact :error="saveErrDetail || saveErr" title="归档失败" />

          <footer class="dlg-foot">
            <button type="button" class="qxc-btn qxc-btn-ghost" :disabled="saving" @click="close">取消</button>
            <button
              type="button"
              class="qxc-btn qxc-btn-primary"
              :disabled="saving || extracting || !title.trim() || app.readonly"
              @click="submitArchive"
            >
              <QxcIcon name="studio-check" :size="14" />
              <span>{{ submitLabel }}</span>
            </button>
          </footer>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
/**
 * 存入复盘归档确认弹窗：提取报告中 1..N 场结构化预测并连同报告原文一并入库。
 */
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const props = defineProps({
  sessionId: { type: Number, required: true },
  messageId: { type: Number, default: null },
  defaultTitle: { type: String, required: true },
  contentMd: { type: String, required: true },
  evidence: { type: [Array, Object], default: null },
})

const emit = defineEmits(['close', 'saved'])
const app = useAppStore()

const title = ref(props.defaultTitle || '研究报告')
const extracting = ref(true)
const extractor = ref('')
const cards = ref([])
const saving = ref(false)
const saveErr = ref('')
const saveErrDetail = ref(null)
const doneInfo = ref(null)

const extractorLabel = computed(() => {
  const map = {
    embedded_json: '结构化直读',
    llm: 'AI 智能识别',
    heuristic: '规则识别',
    pack_template: '数据包模板',
    empty: '纯文档',
  }
  return map[extractor.value] || '待确认'
})

const checkedCards = computed(() =>
  cards.value.filter((c) => c.checked && c.home_team.trim() && c.away_team.trim()),
)

const submitLabel = computed(() => {
  if (saving.value) return '正在入库…'
  const n = checkedCards.value.length
  return n > 0 ? `确认归档（含 ${n} 场预测）` : '仅归档报告正文'
})

function toCardRow(raw) {
  const pred = raw.prediction || {}
  return {
    checked: true,
    fixture_id: String(raw.fixture_id || ''),
    match_code: String(raw.match_code || ''),
    league: String(raw.league || ''),
    home_team: String(raw.home_team || ''),
    away_team: String(raw.away_team || ''),
    kickoff_ts: raw.kickoff_ts ?? null,
    kickoff_text: String(raw.kickoff_text || ''),
    spf: String(pred.spf || ''),
    rqspf: String(pred.rqspf || ''),
    handicap: pred.handicap ?? null,
    scoreText: Array.isArray(pred.score) ? pred.score.join(', ') : '',
    goalsText: Array.isArray(pred.goals) ? pred.goals.join(', ') : '',
    bqcText: Array.isArray(pred.bqc) ? pred.bqc.join(', ') : '',
    confidence: String(pred.confidence || ''),
    summary: String(pred.summary || ''),
  }
}

function addEmptyMatch() {
  cards.value.push(toCardRow({}))
}

function removeMatch(idx) {
  cards.value.splice(idx, 1)
}

function splitList(text) {
  const arr = String(text || '')
    .split(/[,，、\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  return arr.length ? arr : null
}

async function runExtract() {
  extracting.value = true
  try {
    const res = await api.post('/api/review/predictions/extract', {
      content_md: props.contentMd,
      session_id: props.sessionId,
      use_llm: true,
    })
    extractor.value = res?.extractor || 'heuristic'
    const list = Array.isArray(res?.matches) ? res.matches : []
    cards.value = list.map(toCardRow)
  } catch {
    extractor.value = 'heuristic'
    cards.value = []
  } finally {
    extracting.value = false
  }
}

async function submitArchive() {
  if (saving.value || !title.value.trim()) return
  saving.value = true
  saveErr.value = ''
  saveErrDetail.value = null
  try {
    const predictions = checkedCards.value.map((c) => ({
      fixture_id: c.fixture_id,
      match_code: c.match_code,
      league: c.league,
      home_team: c.home_team,
      away_team: c.away_team,
      kickoff_ts: c.kickoff_ts,
      kickoff_text: c.kickoff_text,
      spf: c.spf || null,
      rqspf: c.rqspf || null,
      handicap: c.handicap,
      score: splitList(c.scoreText),
      goals: splitList(c.goalsText),
      bqc: splitList(c.bqcText),
      confidence: c.confidence || null,
      summary: c.summary,
    }))
    const res = await api.post('/api/review/reports', {
      session_id: props.sessionId,
      message_id: props.messageId,
      title: title.value.trim(),
      content_md: props.contentMd,
      evidence: props.evidence,
      predictions: predictions.length ? predictions : null,
    })
    const count = Array.isArray(res?.predictions) ? res.predictions.length : predictions.length
    doneInfo.value = { title: title.value.trim(), predCount: count }
    emit('saved', { report: res, predCount: count })
  } catch (e) {
    saveErr.value = `归档失败：${e?.msg || '请求未完成'}`
    saveErrDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

function close() {
  if (saving.value) return
  emit('close')
}

onMounted(() => {
  runExtract()
})
</script>

<style scoped>
.archive-dialog {
  width: min(760px, 100%);
  max-height: 90vh;
  overflow-y: auto;
  padding: 18px 22px 18px;
  display: flex;
  flex-direction: column;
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
  border: 1px solid var(--hairline);
  background: transparent;
  border-radius: var(--r-md);
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  color: var(--ink-2);
}

.field-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-lbl {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-2);
}

.ctrl-full {
  width: 100%;
  box-sizing: border-box;
}

.extract-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.eh-left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.loading-box {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 20px;
  border: 1px dashed var(--hairline-strong);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  color: var(--ink-2);
  font-size: 13px;
}

.spinner {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: 2px solid rgba(5, 150, 105, 0.25);
  border-top-color: var(--pitch-600);
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.empty-extract {
  padding: 14px 16px;
  border-radius: var(--r-md);
  border: 1px dashed var(--hairline-strong);
  background: var(--surface-tint);
  font-size: 12.5px;
  color: var(--ink-2);
}
.empty-extract p { margin: 0; }

.cards-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.match-card {
  border: 1px solid rgba(5, 150, 105, 0.24);
  background: var(--surface-tint);
  border-radius: var(--r-md);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.match-card.unchecked {
  opacity: 0.55;
  border-color: var(--hairline);
}

.mc-top {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mc-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--pitch-800);
  cursor: pointer;
}

.mc-del {
  margin-left: auto;
  border: none;
  background: transparent;
  color: var(--ink-3);
  font-size: 12px;
  cursor: pointer;
}
.mc-del:hover { color: var(--rose-600, #e11d48); }

.mc-grid-basic {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}

.mc-grid-dims {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.dim-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.dim-item span {
  font-size: 11px;
  font-weight: 600;
  color: var(--ink-3);
}

.qxc-input.sm,
.qxc-select.sm {
  height: 32px;
  font-size: 12.5px;
  padding: 0 8px;
}

.done-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 0;
}

.done-head {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 800;
  color: var(--pitch-700);
}

.done-sub {
  margin: 0;
  font-size: 13.5px;
  color: var(--ink-1);
}

.done-tip {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.dlg-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--hairline);
}

@media (max-width: 720px) {
  .mc-grid-basic,
  .mc-grid-dims {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
