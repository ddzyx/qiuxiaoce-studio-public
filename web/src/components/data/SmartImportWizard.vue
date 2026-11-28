<!--
  3 层智能清洗导入向导（SmartImportWizard.vue）
  所属模块：web/src/components/data
  主要职责：覆盖「单头 CSV / wide_reference.xlsx 下载 → 0 Token 嗅探与配方匹配 → AI 看前 15 行推断白名单算子 → 5 行清洗对比预览 → 隔离坏行下载 → 全量导入与整批撤销」。
-->
<template>
  <div class="smart-import">
    <!-- 顶部 V5 5 步向导进度指示器 -->
    <div class="qxc-card stepper-card" aria-label="智能导入步骤">
      <div
        v-for="s in WIZARD_STEPS"
        :key="s.num"
        class="step-node"
        :class="{ active: currentStep === s.num, done: currentStep > s.num }"
      >
        <span class="step-badge tabular">
          <QxcIcon v-if="currentStep > s.num" name="studio-check" :size="14" />
          <template v-else>{{ s.num }}</template>
        </span>
        <div class="step-txt">
          <b>{{ s.title }}</b>
          <span>{{ s.desc }}</span>
        </div>
      </div>
    </div>

    <!-- 本地导入库概览卡 -->
    <section class="qxc-card sec">
      <div class="card-head-row">
        <QxcIcon name="studio-database" :size="18" mount="tinted" tone="violet" />
        <h3>本地导入库概览</h3>
        <span class="spacer" />
        <span class="qxc-pill emerald tabular">自定义字段 {{ summary.custom_field_count ?? 0 }}</span>
        <span class="qxc-pill blue tabular">已存配方 {{ summary.recipe_count ?? 0 }}</span>
        <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" :disabled="loadingSummary" @click="loadAll">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>{{ loadingSummary ? '读取中…' : '刷新' }}</span>
        </button>
      </div>
      <ErrorNotice v-if="summaryErrDetail" compact :error="summaryErrDetail" title="概览读取失败" />
      <div v-else class="table-grid">
        <div
          v-for="(info, key) in summary.tables || {}"
          :key="key"
          class="table-chip"
          :class="{ on: info.rows > 0 }"
        >
          <b>{{ info.label }}</b>
          <span class="tabular">{{ info.rows }} 行</span>
        </div>
      </div>
      <p class="hint-line">
        数据落在本机 <code>{{ summary.db_path || '（尚未创建）' }}</code>；
        启用「本地导入」数据源后实体 ID 前缀为 <code>local:</code>。
      </p>
    </section>

    <!-- 第 1 步：干净单表头模板 & 宽表参考工作簿 -->
    <section class="qxc-card sec">
      <div class="card-head-row">
        <QxcIcon name="studio-download" :size="18" mount="tinted" tone="emerald" />
        <h3>第 1 步 · 下载模板（干净单表头，无需删行）</h3>
        <span class="spacer" />
        <a
          v-if="templatesInfo.wide_reference?.download"
          class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill"
          :href="apiUrl(templatesInfo.wide_reference.download)"
          download="wide_reference.xlsx"
        >
          <QxcIcon name="studio-download" :size="13" />
          <span>下载 wide_reference.xlsx（3 页参考宽表）</span>
        </a>
      </div>
      <p class="sub-hint">
        {{ templatesInfo.single_header_note || '所有 CSV 模板仅第 1 行为机器可读表头，填数后可直接上传。' }}
      </p>
      <div class="tpl-grid">
        <div v-for="tpl in templatesInfo.tables || []" :key="tpl.table" class="tpl-item">
          <div class="tpl-head">
            <b>{{ tpl.label }}</b>
            <code>{{ tpl.table }}.csv</code>
          </div>
          <p class="tpl-meta">
            必填：{{ requiredFields(tpl) || '无' }} · 主键：{{ (tpl.primary_key || []).join(' + ') }}
          </p>
          <div class="tpl-ops">
            <a class="qxc-btn qxc-btn-sm" :href="apiUrl(tpl.download)" :download="`${tpl.table}.csv`">单头 CSV</a>
            <a
              v-if="tpl.sample_download"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              :href="apiUrl(tpl.sample_download)"
              :download="`${tpl.table}_sample.csv`"
            >含虚构示例 CSV</a>
          </div>
        </div>
      </div>
    </section>

    <!-- 第 2-5 步：智能清洗导入向导 -->
    <section class="qxc-card sec">
      <div class="card-head-row">
        <QxcIcon name="studio-upload" :size="18" mount="tinted" tone="blue" />
        <h3>第 2 步 · 上传文件（0 Token 自动嗅探编码 / Sheet / 历史配方）</h3>
      </div>

      <label
        class="dropzone"
        :class="{ drag: dragging, disabled: app.readonly || uploading }"
        @dragover.prevent="dragging = true"
        @dragleave="dragging = false"
        @drop.prevent="onDropFile"
      >
        <input
          ref="fileInput"
          type="file"
          hidden
          accept=".csv,.xlsx,.json,.sqlite,.db"
          :disabled="app.readonly || uploading"
          @change="onFileChange"
        />
        <QxcIcon name="studio-upload" :size="26" mount="tinted" tone="blue" />
        <div class="dz-text">
          <b>{{ uploading ? '正在嗅探文件结构与编码…' : '点击选择或将文件拖拽至此处上传' }}</b>
          <span>支持 CSV / XLSX / JSON / SQLite（≤50MB）；宽表与任意业务扩展列均可直接上传</span>
        </div>
        <span class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill dz-btn">选择文件</span>
      </label>

      <ErrorNotice v-if="uploadErrDetail" compact :error="uploadErrDetail" title="文件解析失败" />

      <template v-if="batch">
        <!-- 文件与嗅探元信息 -->
        <div class="batch-meta-bar">
          <QxcIcon name="studio-file" :size="16" mount="tinted" tone="blue" />
          <b>{{ batch.filename }}</b>
          <span class="qxc-pill slate">{{ formatOf(batch.format) }}</span>
          <span class="qxc-pill slate">{{ batch.encoding || 'utf-8' }}</span>
          <span class="qxc-pill slate tabular">共 {{ batch.total_rows }} 行</span>
          <span class="qxc-pill emerald">推理方式：{{ modeLabel(inferenceMode) }}</span>
          <span v-if="batch.matched_recipe" class="qxc-pill blue">
            ✓ 0 Token 命中配方「{{ batch.matched_recipe.name }}」
          </span>
          <div v-if="(batch.sheets || []).length > 1" class="sheet-pick">
            <span>工作表：</span>
            <select
              :value="batch.active_sheet"
              class="qxc-select sheet-select"
              :disabled="uploading || batchBusy"
              @change="onSheetChange($event.target.value)"
            >
              <option v-for="s in batch.sheets" :key="s" :value="s">{{ s }}</option>
            </select>
          </div>
        </div>

        <!-- 第 3 步：AI 看样本推配方 + 白名单算子编辑 -->
        <div class="wizard-block">
          <div class="block-head">
            <h4>第 3 步 · AI 看样本推配方 &amp; 白名单清洗算子</h4>
            <span class="hint-inline">仅发送表头与前 15 行给模型（无密钥时自动用本地启发式规则）</span>
          </div>

          <div class="infer-row">
            <input
              v-model="inferHint"
              class="qxc-input infer-input"
              :disabled="batchBusy || app.readonly"
              placeholder="可选：补充口径提示（如「战意分列按自定义数值字段保留」「日期为北京时间」）"
            />
            <label class="chk-inline">
              <input v-model="preferLlm" type="checkbox" :disabled="batchBusy" />
              <span>优先调用大模型推断</span>
            </label>
            <button
              type="button"
              class="qxc-btn qxc-btn-primary qxc-btn-sm"
              :disabled="batchBusy || app.readonly"
              @click="runInferRecipe"
            >
              <QxcIcon name="insight-spark" :size="13" />
              <span>{{ inferBusy ? '推断中…' : 'AI 看样本推配方' }}</span>
            </button>
          </div>
          <ErrorNotice v-if="recipeErrDetail" compact :error="recipeErrDetail" title="清洗配方处理失败" />

          <!-- 算子编辑列表 -->
          <div class="recipe-editor">
            <div class="re-head">
              <span>白名单算子（{{ recipe.actions.length }} 条）</span>
              <div class="re-ops">
                <button
                  type="button"
                  class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                  :disabled="batchBusy || app.readonly || !(batch.headers || []).length"
                  @click="addAction"
                >
                  <QxcIcon name="studio-plus" :size="13" />
                  <span>添加算子</span>
                </button>
                <button
                  type="button"
                  class="qxc-btn qxc-btn-sm"
                  :disabled="batchBusy || app.readonly"
                  @click="runApplyRecipe"
                >
                  {{ applyBusy ? '试算中…' : '试算配方并刷新 5 行预览' }}
                </button>
              </div>
            </div>

            <div v-if="!recipe.actions.length" class="hint-line">
              暂无清洗算子，可点击「AI 看样本推配方」或「添加算子」。
            </div>
            <div v-else class="actions-list">
              <div v-for="(act, idx) in recipe.actions" :key="idx" class="act-row">
                <select v-model="act.col" class="qxc-select act-col" :disabled="batchBusy">
                  <option value="">选择原始列</option>
                  <option v-for="h in batch.headers || []" :key="h" :value="h">{{ h }}</option>
                </select>
                <select v-model="act.op" class="qxc-select act-op" :disabled="batchBusy" @change="onOpChange(act)">
                  <option value="map_alias">map_alias（映射标准字段）</option>
                  <option value="split_matchup">split_matchup（拆主客队）</option>
                  <option value="split_score">split_score（拆比分状态）</option>
                  <option value="normalize_datetime">normalize_datetime（日期归一）</option>
                  <option value="parse_float">parse_float（数值清洗）</option>
                  <option value="parse_percent">parse_percent（百分号清洗）</option>
                  <option value="normalize_enum">normalize_enum（状态枚举归一）</option>
                  <option value="declare_custom_field">declare_custom_field（自定义字段）</option>
                </select>

                <template v-if="act.op === 'declare_custom_field'">
                  <input v-model.trim="act.key" class="qxc-input act-sm" placeholder="key (英文下划线)" :disabled="batchBusy" />
                  <input v-model.trim="act.label" class="qxc-input act-sm" placeholder="中文名称" :disabled="batchBusy" />
                  <select v-model="act.field_type" class="qxc-select act-xs" :disabled="batchBusy">
                    <option value="number">number</option>
                    <option value="percent">percent</option>
                    <option value="tag">tag</option>
                    <option value="text">text</option>
                  </select>
                  <input v-model.trim="act.unit" class="qxc-input act-xs" placeholder="单位" :disabled="batchBusy" />
                  <input v-model.trim="act.ai_note" class="qxc-input act-note" placeholder="AI 口径说明" :disabled="batchBusy" />
                </template>
                <template v-else-if="act.op === 'map_alias' || act.op === 'parse_float' || act.op === 'parse_percent' || act.op === 'normalize_enum'">
                  <input
                    v-model.trim="act.target"
                    class="qxc-input act-target"
                    placeholder="目标字段，如 fixtures.home_team"
                    :disabled="batchBusy"
                  />
                </template>
                <template v-else>
                  <span class="act-auto-desc">{{ opSummary(act.op) }}</span>
                </template>

                <button
                  type="button"
                  class="qxc-btn qxc-btn-danger qxc-btn-sm"
                  :disabled="batchBusy"
                  aria-label="删除算子"
                  @click="removeAction(idx)"
                >
                  <QxcIcon name="studio-trash" :size="13" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- 第 4 步：5 行清洗对比预览 + 坏行隔离 -->
        <div class="wizard-block">
          <div class="block-head">
            <h4>第 4 步 · 5 行清洗对比预览（原始 vs 清洗后）</h4>
            <div class="stat-tags">
              <span class="qxc-pill emerald tabular">可入库 {{ validCount }} 行</span>
              <span class="qxc-pill tabular" :class="quarantineCount > 0 ? 'rose' : 'slate'">
                隔离坏行 {{ quarantineCount }} 行
              </span>
              <a
                v-if="quarantineCount > 0"
                class="qxc-btn qxc-btn-danger qxc-btn-sm"
                :href="apiUrl(quarantineUrl)"
                :download="`${batch.batch_id}_quarantine.csv`"
              >
                <QxcIcon name="studio-download" :size="13" />
                <span>下载 quarantine.csv（含中文错因）</span>
              </a>
            </div>
          </div>

          <div v-if="detectedCustomFields.length" class="cf-detected">
            <span class="hint-inline">本次将自动登记自定义字段：</span>
            <span v-for="cf in detectedCustomFields" :key="cf.key" class="qxc-pill blue">
              {{ cf.label || cf.key }}（<code>{{ cf.key }}</code> · {{ cf.field_type }}）
            </span>
          </div>

          <div v-if="comparePairs.length" class="preview-scroll">
            <table class="qxc-table compare-table">
              <thead>
                <tr>
                  <th>行号</th>
                  <th>原始数据（节选）</th>
                  <th>清洗后标准字段</th>
                  <th>自定义扩展字段（custom_fields）</th>
                  <th>校验状态</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="pair in comparePairs" :key="pair.row_no" :class="{ badrow: (pair.errors || []).length }">
                  <td class="num">#{{ pair.row_no }}</td>
                  <td class="cell-json"><code>{{ formatCellObj(pair.raw) }}</code></td>
                  <td class="cell-json"><code>{{ formatCellObj(pair.cleaned) }}</code></td>
                  <td class="cell-json"><code>{{ formatCellObj(pair.custom_fields) }}</code></td>
                  <td>
                    <span v-if="!(pair.errors || []).length" class="qxc-pill emerald">通过</span>
                    <span v-else class="qxc-pill rose">{{ pair.errors.join('；') }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="hint-line">暂无对比预览行，请点击「试算配方并刷新 5 行预览」。</p>

          <!-- 隔离坏行预览 -->
          <div v-if="quarantineCount > 0 && quarantinePreview.length" class="quarantine-box">
            <b>隔离坏行预览（前 {{ quarantinePreview.length }} 条，完整列表请下载 quarantine.csv）</b>
            <ul>
              <li v-for="(q, i) in quarantinePreview" :key="i">
                第 {{ q.row_no }} 行：{{ q.reason }}
              </li>
            </ul>
          </div>
        </div>

        <!-- 第 5 步：确认导入 & 整批撤销 -->
        <div class="wizard-block">
          <h4>第 5 步 · 确认全量导入</h4>
          <div class="commit-row">
            <input
              v-model.trim="saveRecipeName"
              class="qxc-input recipe-name-input"
              :disabled="batchBusy || app.readonly"
              placeholder="可选：顺便保存配方名称（同表头下次 0 Token 复用）"
            />
            <button
              type="button"
              class="qxc-btn qxc-btn-primary"
              :disabled="batchBusy || app.readonly || validCount === 0"
              @click="commitBatch"
            >
              <QxcIcon name="studio-check" :size="15" />
              <span>{{ commitBusy ? '写入中…' : `确认导入 ${validCount} 行` }}</span>
            </button>
          </div>
          <ErrorNotice v-if="commitErrDetail" compact :error="commitErrDetail" title="导入失败" />

          <div v-if="report" class="report-box">
            <b>导入完成报告</b>
            <p>
              成功写入 <code>{{ report.inserted }}</code> 行 ·
              跳过/隔离 <code>{{ report.skipped }}</code> 行
              <template v-if="report.saved_recipe_id">· 已保存配方 #{{ report.saved_recipe_id }}</template>
            </p>
            <div class="report-ops">
              <button
                type="button"
                class="qxc-btn qxc-btn-danger qxc-btn-sm"
                :disabled="batchBusy || app.readonly"
                @click="revertById(report.batch_id)"
              >整批撤销</button>
              <a
                v-if="report.quarantine_count > 0 && report.quarantine_download_url"
                class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                :href="apiUrl(report.quarantine_download_url)"
                :download="`${report.batch_id}_quarantine.csv`"
              >下载隔离行 CSV</a>
            </div>
          </div>
        </div>
      </template>
    </section>

    <!-- 历史导入批次 -->
    <section class="qxc-card sec">
      <div class="card-head-row">
        <QxcIcon name="studio-time" :size="18" mount="tinted" tone="gold" />
        <h3>历史导入批次与整批撤销</h3>
        <span class="spacer" />
        <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" :disabled="loadingBatches" @click="loadBatches">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>刷新</span>
        </button>
      </div>
      <p v-if="!batches.length" class="hint-line">暂无导入记录</p>
      <div v-else class="table-wrap">
        <table class="qxc-table">
          <thead>
            <tr>
              <th>文件</th>
              <th>目标表</th>
              <th>状态</th>
              <th>写入 / 跳过</th>
              <th>时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in batches" :key="b.batch_id">
              <td class="ellipsis">{{ b.filename }}</td>
              <td>{{ b.table_label || b.table_type || '—' }}</td>
              <td>
                <span class="qxc-pill" :class="b.status === 'committed' ? 'emerald' : (b.status === 'reverted' ? 'rose' : 'gold')">
                  {{ statusText(b.status) }}
                </span>
              </td>
              <td class="num">{{ b.inserted }} / {{ b.skipped }}</td>
              <td class="num">{{ timeText(b.created_at) }}</td>
              <td class="ops-cell">
                <a
                  v-if="b.skipped > 0"
                  class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                  :href="apiUrl(`/api/local-import/batches/${b.batch_id}/quarantine.csv`)"
                  :download="`${b.batch_id}_quarantine.csv`"
                >隔离行</a>
                <button
                  v-if="b.status === 'committed'"
                  type="button"
                  class="qxc-btn qxc-btn-danger qxc-btn-sm"
                  :disabled="batchBusy || app.readonly"
                  @click="revertById(b.batch_id)"
                >撤销批次</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 已保存清洗配方 -->
    <section class="qxc-card sec">
      <div class="card-head-row">
        <QxcIcon name="studio-list" :size="18" mount="tinted" tone="blue" />
        <h3>已保存清洗配方（{{ recipes.length }}）</h3>
        <span class="spacer" />
        <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" @click="loadRecipes">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>刷新</span>
        </button>
      </div>
      <p v-if="!recipes.length" class="hint-line">暂无已保存配方；提交导入时填写配方名称即可自动沉淀。</p>
      <div v-else class="table-wrap">
        <table class="qxc-table">
          <thead>
            <tr>
              <th>配方名称</th>
              <th>目标模式</th>
              <th>算子数</th>
              <th>更新时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in recipes" :key="r.id">
              <td><b>{{ r.name }}</b></td>
              <td><code>{{ r.target_mode || 'wide' }}</code></td>
              <td class="num">{{ (r.recipe?.actions || []).length }}</td>
              <td class="num">{{ timeText(r.updated_at) }}</td>
              <td>
                <button
                  type="button"
                  class="qxc-btn qxc-btn-danger qxc-btn-sm"
                  :disabled="app.readonly"
                  @click="deleteRecipe(r)"
                >
                  <QxcIcon name="studio-trash" :size="13" />
                  <span>删除</span>
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<script setup>
/**
 * 3 层智能清洗导入向导（SmartImportWizard.vue）。
 * 所属模块：web/src/components/data
 * 主要职责：单头 CSV / wide_reference.xlsx 下载 → 0 Token 嗅探与配方匹配 → AI 看前 15 行推断白名单算子 → 5 行清洗对比预览 → 隔离行下载 → 全量导入与整批撤销。
 */
import { computed, onMounted, ref } from 'vue'
import { api, apiUrl } from '../../api/client'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const app = useAppStore()
const API = '/api/local-import'
const FORMATS = { csv: 'CSV', xlsx: 'XLSX', json: 'JSON', sqlite: 'SQLite' }

const WIZARD_STEPS = [
  { num: 1, title: '下载标准模板', desc: '单表头 CSV 或参考宽表' },
  { num: 2, title: '上传与 0 Token 嗅探', desc: '自动识别编码与历史配方' },
  { num: 3, title: 'AI 推算清洗算子', desc: '仅看前 15 行安全推配方' },
  { num: 4, title: '5 行对比预览与隔离', desc: '检验标准字段与坏行原因' },
  { num: 5, title: '确认入库与配方沉淀', desc: '全量入库并支持整批撤销' },
]

const summary = ref({ tables: {} })
const loadingSummary = ref(false)
const summaryErrDetail = ref(null)

const templatesInfo = ref({ tables: [], wide_reference: null })
const batches = ref([])
const loadingBatches = ref(false)
const recipes = ref([])

const fileInput = ref(null)
const lastSelectedFile = ref(null)
const uploading = ref(false)
const dragging = ref(false)
const uploadErrDetail = ref(null)

const batch = ref(null)
const recipe = ref({ target_mode: 'wide', target_table: 'fixtures', actions: [] })
const inferenceMode = ref('standard')
const inferHint = ref('')
const preferLlm = ref(true)
const inferBusy = ref(false)
const applyBusy = ref(false)
const commitBusy = ref(false)
const recipeErrDetail = ref(null)
const commitErrDetail = ref(null)

const previewState = ref({
  preview_pairs: [],
  valid_count: 0,
  quarantine_count: 0,
  quarantine_preview: [],
  detected_custom_fields: [],
  quarantine_download_url: '',
})

const saveRecipeName = ref('')
const report = ref(null)

const batchBusy = computed(() => uploading.value || inferBusy.value || applyBusy.value || commitBusy.value)
const comparePairs = computed(() => (previewState.value.preview_pairs || []).slice(0, 5))
const validCount = computed(() => Number(previewState.value.valid_count ?? batch.value?.valid_count ?? 0))
const quarantineCount = computed(() => Number(previewState.value.quarantine_count ?? batch.value?.quarantine_count ?? 0))
const quarantinePreview = computed(() => previewState.value.quarantine_preview || [])
const detectedCustomFields = computed(() => previewState.value.detected_custom_fields || [])
const quarantineUrl = computed(
  () =>
    previewState.value.quarantine_download_url ||
    batch.value?.quarantine_download_url ||
    (batch.value ? `${API}/batches/${batch.value.batch_id}/quarantine.csv` : ''),
)

const currentStep = computed(() => {
  if (report.value) return 5
  if (!batch.value) return 2
  if (comparePairs.value.length > 0) return 4
  return 3
})

const requiredFields = (tpl) => (tpl.columns || []).filter((c) => c.required).map((c) => c.field).join('、')
const formatOf = (fmt) => FORMATS[fmt] || String(fmt || '').toUpperCase()
const statusText = (s) => ({ draft: '草稿', committed: '已导入', reverted: '已撤销' }[s] || s || '—')
const modeLabel = (m) =>
  ({
    recipe_cache: '0 Token 历史配方命中',
    llm: 'AI 样本推断',
    heuristic: '本地启发式推断',
    manual: '手工编辑试算',
    standard: '标准单表直接映射',
  }[m] || m || '—')

const timeText = (ts) => {
  if (!ts) return '—'
  const d = new Date(Number(ts) * 1000)
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function opSummary(op) {
  return {
    split_matchup: '自动拆分为 home_team + away_team',
    split_score: '自动拆分为 home_goals + away_goals + status',
    normalize_datetime: '自动归一为 ISO date + kickoff_ts',
  }[op] || ''
}

function formatCellObj(obj) {
  if (!obj || typeof obj !== 'object') return '—'
  const entries = Object.entries(obj).filter(([, v]) => v !== null && v !== undefined && v !== '')
  if (!entries.length) return '（空）'
  return entries
    .slice(0, 6)
    .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`)
    .join(' | ')
}

function syncFromBatch(b) {
  batch.value = b
  const r = b?.recipe && typeof b.recipe === 'object' ? b.recipe : { target_mode: 'wide', target_table: 'fixtures', actions: [] }
  recipe.value = {
    target_mode: r.target_mode || 'wide',
    target_table: r.target_table || 'fixtures',
    actions: Array.isArray(r.actions) ? r.actions.map((a) => ({ ...a })) : [],
  }
  inferenceMode.value = b?.inference_mode || 'standard'
  previewState.value = {
    preview_pairs: b?.preview_pairs || [],
    valid_count: b?.valid_count ?? 0,
    quarantine_count: b?.quarantine_count ?? 0,
    quarantine_preview: b?.quarantine_preview || [],
    detected_custom_fields: b?.detected_custom_fields || [],
    quarantine_download_url: b?.quarantine_download_url || '',
  }
}

async function loadSummary() {
  loadingSummary.value = true
  summaryErrDetail.value = null
  try {
    summary.value = await api.get(`${API}/summary`)
  } catch (e) {
    summaryErrDetail.value = e?.type ? e : { msg: e?.msg || '概览读取失败', fix: '' }
  } finally {
    loadingSummary.value = false
  }
}

async function loadTemplates() {
  try {
    const data = await api.get(`${API}/templates`)
    if (Array.isArray(data)) {
      templatesInfo.value = { tables: data, wide_reference: null }
    } else {
      templatesInfo.value = data || { tables: [] }
    }
  } catch {
    templatesInfo.value = { tables: [] }
  }
}

async function loadBatches() {
  loadingBatches.value = true
  try {
    const rows = await api.get(`${API}/batches`, { query: { limit: 30 } })
    batches.value = Array.isArray(rows) ? rows : []
  } catch {
    batches.value = []
  } finally {
    loadingBatches.value = false
  }
}

async function loadRecipes() {
  try {
    const rows = await api.get(`${API}/recipes`)
    recipes.value = Array.isArray(rows) ? rows : []
  } catch {
    recipes.value = []
  }
}

async function loadAll() {
  await Promise.all([loadSummary(), loadTemplates(), loadBatches(), loadRecipes()])
}

async function uploadFile(file, sheet = '') {
  uploading.value = true
  uploadErrDetail.value = null
  recipeErrDetail.value = null
  commitErrDetail.value = null
  report.value = null
  try {
    const fd = new FormData()
    fd.append('file', file)
    const data = await api.upload(`${API}/batches`, fd, sheet ? { query: { sheet } } : undefined)
    syncFromBatch(data)
    await loadBatches()
  } catch (e) {
    batch.value = null
    uploadErrDetail.value = e?.type ? e : { msg: e?.msg || '文件解析失败', fix: '' }
  } finally {
    uploading.value = false
  }
}

async function onFileChange(e) {
  const file = e.target.files?.[0]
  if (!file) return
  lastSelectedFile.value = file
  await uploadFile(file)
}

async function onDropFile(e) {
  dragging.value = false
  if (app.readonly || uploading.value) return
  const file = e.dataTransfer?.files?.[0]
  if (!file) return
  lastSelectedFile.value = file
  await uploadFile(file)
}

async function onSheetChange(sheetName) {
  if (!lastSelectedFile.value || !sheetName) return
  await uploadFile(lastSelectedFile.value, sheetName)
}

async function runInferRecipe() {
  if (!batch.value || batchBusy.value) return
  inferBusy.value = true
  recipeErrDetail.value = null
  try {
    const res = await api.post(`${API}/batches/${batch.value.batch_id}/infer-recipe`, {
      hint: inferHint.value.trim(),
      prefer_llm: preferLlm.value,
    })
    if (res?.recipe) {
      recipe.value = {
        target_mode: res.recipe.target_mode || 'wide',
        target_table: res.recipe.target_table || 'fixtures',
        actions: Array.isArray(res.recipe.actions) ? res.recipe.actions.map((a) => ({ ...a })) : [],
      }
    }
    inferenceMode.value = res?.inference_mode || 'heuristic'
    if (res?.preview) {
      previewState.value = {
        ...previewState.value,
        ...res.preview,
        quarantine_download_url:
          res.preview.quarantine_download_url ||
          batch.value?.quarantine_download_url ||
          `${API}/batches/${batch.value.batch_id}/quarantine.csv`,
      }
    }
  } catch (e) {
    recipeErrDetail.value = e?.type ? e : { msg: e?.msg || '配方推断失败', fix: '' }
  } finally {
    inferBusy.value = false
  }
}

function onOpChange(act) {
  if (act.op === 'declare_custom_field') {
    if (!act.key) act.key = 'custom_metric'
    if (!act.label) act.label = act.col || '自定义指标'
    if (!act.field_type) act.field_type = 'text'
    if (!act.unit) act.unit = ''
    if (!act.ai_note) act.ai_note = ''
  } else if (act.op === 'map_alias' && !act.target) {
    act.target = 'fixtures.round'
  }
}

function addAction() {
  const firstCol = (batch.value?.headers || [])[0] || ''
  recipe.value.actions.push({
    col: firstCol,
    op: 'declare_custom_field',
    key: `field_${recipe.value.actions.length + 1}`,
    label: firstCol || '扩展字段',
    field_type: 'text',
    unit: '',
    ai_note: '',
  })
}

function removeAction(idx) {
  recipe.value.actions.splice(idx, 1)
}

async function runApplyRecipe() {
  if (!batch.value || batchBusy.value) return
  applyBusy.value = true
  recipeErrDetail.value = null
  try {
    const res = await api.post(`${API}/batches/${batch.value.batch_id}/apply-recipe`, {
      recipe: recipe.value,
    })
    if (res?.recipe) {
      recipe.value = {
        target_mode: res.recipe.target_mode || 'wide',
        target_table: res.recipe.target_table || 'fixtures',
        actions: Array.isArray(res.recipe.actions) ? res.recipe.actions.map((a) => ({ ...a })) : [],
      }
    }
    inferenceMode.value = 'manual'
    previewState.value = {
      preview_pairs: res?.preview_pairs || [],
      valid_count: res?.valid_count ?? 0,
      quarantine_count: res?.quarantine_count ?? 0,
      quarantine_preview: res?.quarantine_preview || [],
      detected_custom_fields: res?.detected_custom_fields || [],
      quarantine_download_url: res?.quarantine_download_url || '',
    }
  } catch (e) {
    recipeErrDetail.value = e?.type ? e : { msg: e?.msg || '配方试算失败', fix: '' }
  } finally {
    applyBusy.value = false
  }
}

async function commitBatch() {
  if (!batch.value || batchBusy.value) return
  commitBusy.value = true
  commitErrDetail.value = null
  try {
    const body = saveRecipeName.value.trim() ? { save_recipe_name: saveRecipeName.value.trim() } : {}
    report.value = await api.post(`${API}/batches/${batch.value.batch_id}/commit`, body)
    saveRecipeName.value = ''
    await Promise.all([loadSummary(), loadBatches(), loadRecipes()])
  } catch (e) {
    commitErrDetail.value = e?.type ? e : { msg: e?.msg || '导入失败', fix: '' }
  } finally {
    commitBusy.value = false
  }
}

async function revertById(batchId) {
  if (!window.confirm('整批撤销只会删除这一批写入的数据行，其他批次不受影响。确认撤销？')) return
  commitErrDetail.value = null
  try {
    await api.post(`${API}/batches/${batchId}/revert`, {})
    if (report.value?.batch_id === batchId) report.value = null
    if (batch.value?.batch_id === batchId) {
      batch.value = null
      if (fileInput.value) fileInput.value.value = ''
    }
    await Promise.all([loadSummary(), loadBatches()])
  } catch (e) {
    commitErrDetail.value = e?.type ? e : { msg: e?.msg || '撤销失败', fix: '' }
  }
}

async function deleteRecipe(r) {
  if (!window.confirm(`删除已保存配方「${r.name}」？`)) return
  try {
    await api.del(`${API}/recipes/${r.id}`)
    await loadRecipes()
  } catch (e) {
    recipeErrDetail.value = e?.type ? e : { msg: e?.msg || '删除配方失败', fix: '' }
  }
}

onMounted(loadAll)
</script>

<style scoped>
.smart-import {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.stepper-card {
  padding: 12px 16px;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 10px;
}

.step-node {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 8px;
  border-radius: var(--r-md);
  transition: background-color var(--qxc-motion);
}

.step-node.active {
  background: var(--pitch-50);
}

.step-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: var(--r-pill);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 12px;
  font-weight: 800;
  flex-shrink: 0;
}

.step-node.active .step-badge {
  background: var(--pitch-600);
  color: #ffffff;
}

.step-node.done .step-badge {
  background: var(--pitch-100);
  color: var(--pitch-700);
}

.step-txt {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.step-txt b {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-1);
}

.step-txt span {
  font-size: 11px;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sec {
  padding: 16px 18px;
}

.sub-hint,
.hint-line {
  margin: 8px 0 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.hint-inline {
  font-size: 12px;
  color: var(--ink-3);
}

.hint-line code,
.cf-detected code {
  background: var(--surface-2);
  padding: 1px 6px;
  border-radius: 5px;
  color: var(--pitch-900);
}

.qxc-pill.slate {
  background: var(--surface-2);
  color: var(--ink-2);
  border-color: var(--hairline);
}

.table-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.table-chip {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  font-size: 12px;
  color: var(--ink-2);
}

.table-chip.on {
  background: var(--pitch-50);
  color: var(--pitch-800);
}

.table-chip b {
  color: var(--ink-1);
  font-size: 13px;
}

.tpl-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: 10px;
  margin-top: 12px;
}

.tpl-item {
  border-radius: var(--r-lg);
  padding: 12px 14px;
  background: var(--surface-tint);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.tpl-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.tpl-head code {
  font-size: 11px;
  color: var(--ink-3);
}

.tpl-meta {
  margin: 0;
  font-size: 11.5px;
  color: var(--ink-2);
}

.tpl-ops {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.dropzone {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 18px 20px;
  border-radius: var(--r-lg);
  background: var(--surface-tint);
  border: 1.5px dashed rgba(37, 99, 235, 0.28);
  cursor: pointer;
  transition: all var(--qxc-motion);
  flex-wrap: wrap;
}

.dropzone:hover:not(.disabled),
.dropzone.drag {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
}

.dropzone.disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.dz-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-width: 220px;
}

.dz-text b {
  font-size: 14px;
  color: var(--ink-1);
}

.dz-text span {
  font-size: 12px;
  color: var(--ink-2);
}

.dz-btn {
  margin-left: auto;
}

.batch-meta-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 14px;
  padding: 10px 14px;
  border-radius: var(--r-lg);
  background: var(--pitch-50);
}

.sheet-pick {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.sheet-select {
  height: 30px;
  font-size: 12px;
}

.wizard-block {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--hairline);
}

.wizard-block h4 {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 800;
  color: var(--ink-1);
}

.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.block-head h4 {
  margin: 0;
}

.infer-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.infer-input {
  flex: 1;
  min-width: 240px;
}

.chk-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--ink-2);
}

.recipe-editor {
  margin-top: 12px;
  border-radius: var(--r-lg);
  padding: 12px 14px;
  background: var(--surface-tint);
}

.re-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  font-size: 13px;
  font-weight: 700;
  color: var(--ink-1);
}

.re-ops {
  display: flex;
  gap: 8px;
}

.actions-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.act-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.act-col { width: 140px; height: 32px; font-size: 12px; }
.act-op { width: 210px; height: 32px; font-size: 12px; }
.act-sm { width: 120px; height: 32px; font-size: 12px; }
.act-xs { width: 90px; height: 32px; font-size: 12px; }
.act-target { flex: 1; min-width: 170px; height: 32px; font-size: 12px; }
.act-note { flex: 1; min-width: 160px; height: 32px; font-size: 12px; }

.act-auto-desc {
  flex: 1;
  font-size: 12px;
  color: var(--ink-2);
}

.stat-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cf-detected {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.preview-scroll {
  overflow-x: auto;
  border-radius: var(--r-lg);
  background: var(--surface);
}

.compare-table .cell-json {
  max-width: 240px;
  white-space: normal;
  word-break: break-word;
  font-size: 11.5px;
}

.compare-table tr.badrow {
  background: var(--rose-50);
}

.quarantine-box {
  margin-top: 10px;
  padding: 10px 14px;
  border-radius: var(--r-lg);
  background: var(--rose-50);
  font-size: 12px;
  color: var(--rose-600);
}

.quarantine-box ul {
  margin: 6px 0 0;
  padding-left: 18px;
}

.commit-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.recipe-name-input {
  flex: 1;
  min-width: 240px;
}

.report-box {
  margin-top: 12px;
  padding: 12px 16px;
  border-radius: var(--r-lg);
  background: var(--pitch-50);
  font-size: 13px;
  color: var(--pitch-900);
}

.report-box p {
  margin: 4px 0 10px;
}

.report-ops {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.table-wrap {
  overflow-x: auto;
}

.ellipsis {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ops-cell {
  display: flex;
  gap: 6px;
  white-space: nowrap;
}
</style>
