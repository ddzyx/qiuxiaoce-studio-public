<!--
  自定义字段口径维护面板（CustomFieldDefsPanel.vue）
  所属模块：web/src/components/data
  主要职责：对接 GET/PUT/DELETE /api/local-import/custom-fields*，维护 L1 custom_fields 字段定义与 AI 口径说明。
-->
<template>
  <div class="cf-panel">
    <!-- 说明 + 新建/编辑表单 -->
    <section class="qxc-card form-card">
      <div class="card-head-row">
        <QxcIcon name="studio-list" :size="18" mount="tinted" tone="blue" />
        <h3>{{ editingKey ? `编辑字段：${editingKey}` : '新增自定义字段口径' }}</h3>
        <span class="spacer" />
        <button v-if="editingKey" type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" @click="resetForm">
          取消编辑
        </button>
      </div>
      <p class="sub-hint">
        自定义字段会在生成赛前数据包时，自动连同此处维护的「口径说明」一并注入模型上下文。
      </p>

      <div class="form-grid">
        <label class="field">
          <span>字段键名 *</span>
          <input
            v-model.trim="form.key"
            class="qxc-input"
            :disabled="!!editingKey || saving || app.readonly"
            placeholder="例如：motivation_home（小写字母开头，含数字下划线）"
          />
        </label>

        <label class="field">
          <span>中文显示名 *</span>
          <input
            v-model.trim="form.label"
            class="qxc-input"
            :disabled="saving || app.readonly"
            placeholder="例如：主队战意分"
          />
        </label>

        <label class="field">
          <span>数据类型</span>
          <select v-model="form.field_type" class="qxc-select" :disabled="saving || app.readonly">
            <option value="number">数值</option>
            <option value="percent">百分比</option>
            <option value="tag">标签</option>
            <option value="text">文本</option>
          </select>
        </label>

        <label class="field">
          <span>归属表</span>
          <select v-model="form.target_table" class="qxc-select" :disabled="saving || app.readonly">
            <option value="fixtures">赛事</option>
            <option value="teams">球队</option>
            <option value="leagues">联赛</option>
            <option value="fixture_stats">单场统计</option>
          </select>
        </label>

        <label class="field">
          <span>单位（可选）</span>
          <input
            v-model.trim="form.unit"
            class="qxc-input"
            :disabled="saving || app.readonly"
            placeholder="例如：分 / % / 次"
          />
        </label>

        <label class="field field-wide">
          <span>AI 口径说明（告诉模型该字段含义与研判用法）</span>
          <input
            v-model.trim="form.ai_note"
            class="qxc-input"
            :disabled="saving || app.readonly"
            placeholder="例如：0-100 主观战意评分，>=80 表示强战意争冠/保级"
          />
        </label>
      </div>

      <p v-if="formErr" class="err-inline">{{ formErr }}</p>
      <ErrorNotice v-if="saveErrDetail" compact :error="saveErrDetail" title="字段保存失败" />

      <div class="form-actions">
        <button
          type="button"
          class="qxc-btn qxc-btn-primary"
          :disabled="saving || app.readonly"
          @click="saveField"
        >
          <QxcIcon name="studio-check" :size="15" />
          <span>{{ saving ? '保存中…' : (editingKey ? '保存修改' : '添加字段定义') }}</span>
        </button>
      </div>
    </section>

    <!-- 已定义字段列表 -->
    <section class="qxc-card list-card">
      <div class="card-head-row">
        <QxcIcon name="data-xg" :size="18" mount="tinted" tone="emerald" />
        <h3>已登记的自定义字段（{{ fields.length }}）</h3>
        <span class="spacer" />
        <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" :disabled="loading" @click="loadFields">
          <QxcIcon name="ui-refresh" :size="13" />
          <span>{{ loading ? '读取中…' : '刷新' }}</span>
        </button>
      </div>

      <ErrorNotice v-if="loadErrDetail" compact :error="loadErrDetail" title="自定义字段加载失败" />

      <div v-else-if="!fields.length" class="empty-state">
        <QxcIcon name="studio-list" :size="26" mount="tinted" tone="blue" />
        <span class="es-title">暂无自定义字段</span>
        <span class="es-desc">可在上方新增，或在「智能清洗导入」时把宽表中的扩展列自动声明入库。</span>
      </div>

      <div v-else class="table-wrap">
        <table class="qxc-table">
          <thead>
            <tr>
              <th>字段 Key</th>
              <th>中文名称</th>
              <th>类型</th>
              <th>单位</th>
              <th>归属表</th>
              <th>AI 口径说明</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in fields" :key="f.key">
              <td><code>{{ f.key }}</code></td>
              <td><b>{{ f.label }}</b></td>
              <td><span class="qxc-pill blue">{{ f.field_type }}</span></td>
              <td>{{ f.unit || '—' }}</td>
              <td><code>{{ f.target_table || 'fixtures' }}</code></td>
              <td class="note-cell">{{ f.ai_note || '暂无' }}</td>
              <td class="ops-cell">
                <button
                  type="button"
                  class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                  :disabled="app.readonly"
                  @click="startEdit(f)"
                >
                  <QxcIcon name="studio-edit" :size="13" />
                  <span>编辑</span>
                </button>
                <button
                  type="button"
                  class="qxc-btn qxc-btn-danger qxc-btn-sm"
                  :disabled="app.readonly || deletingKey === f.key"
                  @click="deleteField(f)"
                >
                  <QxcIcon name="studio-trash" :size="13" />
                  <span>{{ deletingKey === f.key ? '删除中…' : '删除' }}</span>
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
 * 自定义字段口径维护面板（CustomFieldDefsPanel.vue）。
 * 所属模块：web/src/components/data
 * 主要职责：对接 GET/PUT/DELETE /api/local-import/custom-fields*，维护 L1 custom_fields 定义。
 */
import { onMounted, ref } from 'vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const app = useAppStore()
const KEY_RE = /^[a-z][a-z0-9_]{1,47}$/

const fields = ref([])
const loading = ref(false)
const loadErrDetail = ref(null)

const editingKey = ref('')
const form = ref({
  key: '',
  label: '',
  field_type: 'number',
  target_table: 'fixtures',
  unit: '',
  ai_note: '',
})
const formErr = ref('')
const saving = ref(false)
const saveErrDetail = ref(null)
const deletingKey = ref('')

function resetForm() {
  editingKey.value = ''
  form.value = {
    key: '',
    label: '',
    field_type: 'number',
    target_table: 'fixtures',
    unit: '',
    ai_note: '',
  }
  formErr.value = ''
  saveErrDetail.value = null
}

function startEdit(f) {
  editingKey.value = f.key
  form.value = {
    key: f.key,
    label: f.label || '',
    field_type: f.field_type || 'text',
    target_table: f.target_table || 'fixtures',
    unit: f.unit || '',
    ai_note: f.ai_note || '',
  }
  formErr.value = ''
  saveErrDetail.value = null
}

async function loadFields() {
  loading.value = true
  loadErrDetail.value = null
  try {
    const rows = await api.get('/api/local-import/custom-fields')
    fields.value = Array.isArray(rows) ? rows : []
  } catch (e) {
    loadErrDetail.value = e?.type ? e : { msg: e?.msg || '自定义字段读取失败', fix: '' }
  } finally {
    loading.value = false
  }
}

async function saveField() {
  formErr.value = ''
  saveErrDetail.value = null
  const key = (editingKey.value || form.value.key || '').trim()
  if (!KEY_RE.test(key)) {
    formErr.value = '字段 Key 须以小写字母开头，仅含小写字母/数字/下划线，长度 2~48 位。'
    return
  }
  if (!form.value.label.trim()) {
    formErr.value = '请填写中文显示名（label）。'
    return
  }
  saving.value = true
  try {
    await api.put(`/api/local-import/custom-fields/${encodeURIComponent(key)}`, {
      label: form.value.label.trim(),
      field_type: form.value.field_type,
      target_table: form.value.target_table,
      unit: form.value.unit.trim(),
      ai_note: form.value.ai_note.trim(),
    })
    resetForm()
    await loadFields()
  } catch (e) {
    saveErrDetail.value = e?.type ? e : { msg: e?.msg || '保存失败', fix: '' }
  } finally {
    saving.value = false
  }
}

async function deleteField(f) {
  if (!window.confirm(`删除自定义字段「${f.label} (${f.key})」？已入库比赛里的旧值不会被清空，但不再附带口径说明。`)) return
  deletingKey.value = f.key
  try {
    await api.del(`/api/local-import/custom-fields/${encodeURIComponent(f.key)}`)
    if (editingKey.value === f.key) resetForm()
    await loadFields()
  } catch (e) {
    loadErrDetail.value = e?.type ? e : { msg: e?.msg || '删除失败', fix: '' }
  } finally {
    deletingKey.value = ''
  }
}

onMounted(loadFields)
</script>

<style scoped>
.cf-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.form-card,
.list-card {
  padding: 16px 18px;
}

.sub-hint {
  margin: 0 0 14px;
  font-size: 12.5px;
  color: var(--ink-2);
}

.sub-hint code {
  background: var(--surface-2);
  padding: 1px 6px;
  border-radius: 5px;
  color: var(--pitch-900);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px 14px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.field span {
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
}

.field-wide {
  grid-column: 1 / -1;
}

.err-inline {
  margin: 8px 0 0;
  font-size: 12.5px;
  color: var(--rose-600);
}

.form-actions {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}

.table-wrap {
  overflow-x: auto;
}

.note-cell {
  max-width: 280px;
  color: var(--ink-2);
  font-size: 12.5px;
}

.ops-cell {
  display: flex;
  gap: 6px;
  white-space: nowrap;
}
</style>
