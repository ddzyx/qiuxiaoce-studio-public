<!--
  材料情报库（MaterialsLibrary.vue）
  所属模块：web/src/components/data
  主要职责：上传/粘贴材料 → 预览与实体核验 → 确认注入工作区 → 一键直挂带去推演（PUT /api/sessions/{id}/materials）。
-->
<template>
  <div class="materials-lib">
    <!-- 两个入口：上传 / 粘贴 -->
    <div class="entries">
      <label
        class="qxc-card entry"
        :class="{ drag: dragging }"
        @dragover.prevent="dragging = true"
        @dragleave="dragging = false"
        @drop.prevent="onDrop"
      >
        <QxcIcon name="studio-upload" :size="24" mount="tinted" tone="blue" />
        <div class="entry-txt">
          <b>上传材料文件</b>
          <span class="entry-desc">TXT / CSV / JSON / MD，≤10MB，可拖入</span>
        </div>
        <span class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill">
          <QxcIcon name="studio-upload" :size="13" />
          <span>选择文件</span>
        </span>
        <input type="file" hidden accept=".txt,.csv,.json,.md" :disabled="app.readonly" @change="onPick" />
      </label>

      <button type="button" class="qxc-card entry entry-btn" :disabled="app.readonly" @click="pasteOpen = !pasteOpen">
        <QxcIcon name="studio-edit" :size="24" mount="tinted" tone="emerald" />
        <div class="entry-txt">
          <b>粘贴情报文本</b>
          <span class="entry-desc">直接粘贴伤停笔记、新闻或数据片段</span>
        </div>
        <span class="qxc-btn qxc-btn-sm qxc-btn-pill">
          {{ pasteOpen ? '收起' : '打开输入' }}
        </span>
      </button>
    </div>

    <!-- 粘贴面板 -->
    <div v-if="pasteOpen" class="qxc-card paste-panel">
      <input v-model="pasteName" class="qxc-input" placeholder="给材料起个名（如：周六赛前伤停情报）" />
      <textarea v-model="pasteText" class="qxc-textarea paste-text" rows="6" placeholder="粘贴内容…"></textarea>
      <div class="paste-actions">
        <button
          type="button"
          class="qxc-btn qxc-btn-primary"
          :disabled="!pasteName.trim() || !pasteText.trim() || saving || app.readonly"
          @click="doPaste"
        >
          <QxcIcon name="studio-check" :size="14" />
          <span>{{ saving ? '保存中…' : '保存为材料' }}</span>
        </button>
        <button type="button" class="qxc-btn qxc-btn-ghost" @click="pasteOpen = false">取消</button>
      </div>
    </div>

    <div v-if="error" class="err-block">
      <ErrorNotice :error="errorDetail || error" title="材料操作未完成" />
      <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" @click="load">
        <QxcIcon name="ui-refresh" :size="13" />
        <span>重试</span>
      </button>
    </div>

    <!-- 批量带去推演工具栏 -->
    <div v-if="list.length" class="qxc-card batch-bar">
      <QxcIcon name="studio-folder" :size="18" mount="tinted" tone="gold" />
      <span class="batch-info">
        共 <b class="tabular">{{ list.length }}</b> 份材料
        <template v-if="checkedIds.length"> · 已勾选 <b class="tabular">{{ checkedIds.length }}</b> 份</template>
      </span>
      <span class="spacer" />
      <button
        v-if="checkedIds.length"
        type="button"
        class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill"
        :disabled="app.readonly || goingChat"
        @click="sendToChat(checkedIds)"
      >
        <QxcIcon name="nav-matches" :size="13" />
        <span>{{ goingChat ? '正在打开推演…' : `一键带去推演（${checkedIds.length} 份）` }}</span>
      </button>
      <button type="button" class="qxc-btn qxc-btn-ghost qxc-btn-sm" @click="load">
        <QxcIcon name="ui-refresh" :size="13" />
        <span>刷新</span>
      </button>
    </div>

    <!-- 材料列表 -->
    <ul class="list">
      <li v-for="m in list" :key="m.id" class="qxc-card item">
        <div class="item-main" @click="toggle(m)">
          <input
            type="checkbox"
            class="m-chk"
            :checked="checkedIds.includes(m.id)"
            aria-label="勾选带去推演"
            @click.stop="toggleChecked(m.id)"
          />
          <QxcIcon
            :name="m.kind === 'file' ? 'studio-file' : 'studio-edit'"
            :size="17"
            mount="tinted"
            :tone="m.kind === 'file' ? 'blue' : 'emerald'"
          />
          <span class="m-name">{{ m.name }}</span>
          <span class="qxc-pill" :class="m.kind === 'file' ? 'blue' : 'emerald'">
            {{ m.kind === 'file' ? '文件' : '粘贴' }}
          </span>
          <span class="m-meta tabular">{{ fmtSize(m.size) }}</span>
          <span class="qxc-pill" :class="m.status === 'confirmed' ? 'emerald' : 'gold'">
            {{ m.status === 'confirmed' ? '已确认' : '待确认' }}
          </span>
          <button
            type="button"
            class="qxc-btn qxc-btn-primary qxc-btn-sm qxc-btn-pill"
            :disabled="app.readonly || goingChat"
            title="把此材料直挂到推演会话并跳转推演台"
            @click.stop="sendToChat([m.id], m)"
          >
            <QxcIcon name="nav-matches" :size="13" />
            <span>一键带去推演</span>
          </button>
          <button
            type="button"
            class="qxc-btn qxc-btn-ghost qxc-btn-sm"
            :disabled="app.readonly"
            title="删除材料"
            aria-label="删除材料"
            @click.stop="doDelete(m)"
          >
            <QxcIcon name="studio-trash" :size="14" />
          </button>
        </div>

        <!-- 展开：预览 + 实体校验 + 确认 -->
        <div v-if="openId === m.id" class="detail">
          <p v-if="previewLoading" class="hint">解析中…</p>
          <template v-else-if="preview">
            <div class="p-meta tabular">
              {{ preview.line_count }} 行 · {{ fmtSize(preview.size) }}
              <span v-if="preview.truncated">（仅预览前 {{ preview.preview_lines.length }} 行）</span>
            </div>

            <div v-if="preview.csv" class="csv-wrap">
              <table class="qxc-table csv-table">
                <thead><tr><th v-for="c in preview.csv.columns" :key="c">{{ c }}</th></tr></thead>
                <tbody>
                  <tr v-for="(row, i) in preview.csv.sample_rows" :key="i">
                    <td v-for="(cell, j) in row" :key="j">{{ cell }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <pre v-else class="p-text">{{ preview.preview_lines.join('\n') }}</pre>

            <!-- 实体候选 -->
            <div v-if="preview.entity_candidates?.length" class="entities">
              <p class="e-title">
                检测到疑似实体（{{ preview.entities_verified ? '已经球队库验证' : '仅本地文本提取，未经验证' }}）：
                <button
                  v-if="!preview.entities_verified"
                  type="button"
                  class="qxc-btn qxc-btn-sm"
                  :disabled="verifying || app.readonly"
                  @click="verifyEntities(m)"
                >{{ verifying ? '验证中…' : '经球队库验证候选' }}</button>
              </p>
              <div class="e-chips">
                <button
                  v-for="c in preview.entity_candidates"
                  :key="c.query"
                  type="button"
                  class="e-chip"
                  :class="{ on: selectedEntities.has(c.query) }"
                  @click="toggleEntity(c)"
                >
                  {{ c.query }}
                  <em v-if="entityLinks[c.query]">→ {{ entityLinks[c.query].name_zh || entityLinks[c.query].name }}</em>
                </button>
              </div>
              <div v-if="linkingFor" class="e-link">
                <span>为「{{ linkingFor }}」关联球队：</span>
                <input v-model="linkKw" class="qxc-input small" placeholder="搜索球队" @input="onLinkInput" />
                <ul v-if="linkOpts.length" class="opts">
                  <li v-for="t in linkOpts" :key="t.team_id" @click="pickLink(t)">
                    {{ t.name_zh || t.name }} <em>{{ t.name }}</em>
                  </li>
                </ul>
              </div>
            </div>

            <!-- 确认表单 -->
            <div v-if="m.status === 'draft'" class="confirm">
              <input v-model="purpose" class="qxc-input" placeholder="用途说明（必填，如：周六主客队赛前情报）" />
              <button
                type="button"
                class="qxc-btn qxc-btn-primary"
                :disabled="!purpose.trim() || confirming || app.readonly"
                @click="doConfirm(m)"
              >
                <QxcIcon name="studio-check" :size="14" />
                <span>{{ confirming ? '确认中…' : '确认用途并注入工作区' }}</span>
              </button>
            </div>
            <div v-else class="confirmed-info">
              <p>用途：{{ m.purpose }}</p>
              <p v-if="m.entities?.length">实体：{{ m.entities.map(e => e.name).join('、') }}</p>
              <p class="ws-path">已注入工作区：{{ m.workspace_path }}</p>
            </div>
          </template>

          <div class="item-actions">
            <button
              type="button"
              class="qxc-btn qxc-btn-danger qxc-btn-sm"
              :disabled="app.readonly"
              @click="doDelete(m)"
            >
              <QxcIcon name="studio-trash" :size="13" />
              <span>删除材料</span>
            </button>
          </div>
        </div>
      </li>
    </ul>

    <div v-if="loaded && !list.length" class="qxc-card empty-state">
      <QxcIcon name="studio-folder" :size="28" mount="tinted" tone="gold" />
      <span class="es-title">还没有材料</span>
      <span class="es-desc">从上方上传本地笔记或粘贴情报文本，即可一键直挂到推演台分析。</span>
    </div>
  </div>
</template>

<script setup>
/**
 * 材料情报库（MaterialsLibrary.vue）：
 * 所属模块：web/src/components/data
 * 主要职责：上传/粘贴材料 → 预览与实体核验 → 确认注入工作区 → 一键直挂带去推演（PUT /api/sessions/{id}/materials）。
 */
import { onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAppStore } from '../../stores/app'
import { useChatStore } from '../../stores/chat'
import { api } from '../../api/client'
import ErrorNotice from '../common/ErrorNotice.vue'
import QxcIcon from '../common/QxcIcon.vue'

const router = useRouter()
const app = useAppStore()
const chat = useChatStore()

const API = '/api/materials'
const list = ref([])
const loaded = ref(false)
const error = ref('')
const errorDetail = ref(null)
const dragging = ref(false)
const saving = ref(false)
const confirming = ref(false)
const goingChat = ref(false)
const checkedIds = ref([])

// 粘贴
const pasteOpen = ref(false)
const pasteName = ref('')
const pasteText = ref('')

// 预览/确认
const openId = ref(null)
const preview = ref(null)
const previewLoading = ref(false)
const verifying = ref(false)
const purpose = ref('')
const selectedEntities = ref(new Set())
const entityLinks = ref({})
const linkingFor = ref('')
const linkKw = ref('')
const linkOpts = ref([])
let linkTimer = 0

async function load() {
  try {
    const rows = await api.get(API)
    list.value = Array.isArray(rows) ? rows : []
    loaded.value = true
    error.value = ''
    errorDetail.value = null
    chat.availableMaterials = list.value
  } catch (e) {
    list.value = []
    loaded.value = false
    error.value = e?.msg || '材料列表加载失败'
    errorDetail.value = e?.type ? e : null
  }
}

function toggleChecked(id) {
  const idx = checkedIds.value.indexOf(id)
  if (idx >= 0) checkedIds.value.splice(idx, 1)
  else checkedIds.value.push(id)
}

async function sendToChat(ids, singleMat = null) {
  if (!ids.length || goingChat.value || app.readonly) return
  goingChat.value = true
  try {
    const names = singleMat
      ? [singleMat.name]
      : list.value.filter((m) => ids.includes(m.id)).map((m) => m.name)
    const draft = singleMat?.purpose
      ? `请结合我直挂的材料「${singleMat.name}」（用途：${singleMat.purpose}）开展分析并核实数据；缺失项请明示「暂无」。`
      : `请结合我直挂的 ${ids.length} 份材料（${names.join('、')}）提取核心情报并结合数据包开展推演。`
    await chat.attachMaterialsForChat(ids, draft)
    await router.push('/chat')
  } finally {
    goingChat.value = false
  }
}

async function upload(file) {
  error.value = ''
  errorDetail.value = null
  saving.value = true
  try {
    const fd = new FormData()
    fd.append('file', file)
    await api.upload(`${API}/upload`, fd)
    await load()
  } catch (e) {
    error.value = e?.msg || '材料上传失败'
    errorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

function onPick(e) {
  const f = e.target.files?.[0]
  if (f) upload(f)
  e.target.value = ''
}

function onDrop(e) {
  dragging.value = false
  const f = e.dataTransfer?.files?.[0]
  if (f) upload(f)
}

async function doPaste() {
  saving.value = true
  error.value = ''
  errorDetail.value = null
  try {
    await api.post(`${API}/paste`, { name: pasteName.value.trim(), text: pasteText.value })
    pasteOpen.value = false
    pasteName.value = ''
    pasteText.value = ''
    await load()
  } catch (e) {
    error.value = e?.msg || '材料保存失败'
    errorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function toggle(m) {
  if (openId.value === m.id) {
    openId.value = null
    return
  }
  const openToken = m.id
  openId.value = m.id
  preview.value = null
  previewLoading.value = true
  purpose.value = m.purpose || ''
  selectedEntities.value = new Set((m.entities || []).map((e) => e.name))
  entityLinks.value = Object.fromEntries(
    (m.entities || []).filter((e) => e.team_id).map((e) => [e.name, { team_id: e.team_id, name_zh: e.team_name }]),
  )
  linkingFor.value = ''
  try {
    const body = await api.get(`${API}/${m.id}/preview`)
    if (openId.value !== openToken) return
    preview.value = body
    error.value = ''
    errorDetail.value = null
    if (preview.value?.entity_candidates) {
      const links = { ...entityLinks.value }
      for (const c of preview.value.entity_candidates) {
        if (selectedEntities.value.has(c.query)) continue
        if (c.suggestion) links[c.query] = c.suggestion
      }
      entityLinks.value = links
    }
  } catch (e) {
    if (openId.value !== openToken) return
    preview.value = null
    error.value = e?.msg || '预览加载失败'
    errorDetail.value = e?.type ? e : null
  } finally {
    if (openId.value === openToken) previewLoading.value = false
  }
}

function toggleEntity(c) {
  const name = c.query
  const s = new Set(selectedEntities.value)
  if (s.has(name)) s.delete(name)
  else s.add(name)
  selectedEntities.value = s
  if (s.has(name)) {
    linkingFor.value = name
    linkKw.value = name
    onLinkInput()
  } else if (linkingFor.value === name) {
    linkingFor.value = ''
    linkOpts.value = []
  }
}

async function verifyEntities(m) {
  const openToken = m.id
  verifying.value = true
  error.value = ''
  errorDetail.value = null
  try {
    const body = await api.post(`${API}/${m.id}/verify-entities`)
    if (openId.value !== openToken) return
    if (preview.value && preview.value.id === m.id) {
      preview.value = { ...preview.value, entity_candidates: body.entity_candidates || [], entities_verified: true }
      const links = { ...entityLinks.value }
      for (const c of body.entity_candidates || []) {
        if (selectedEntities.value.has(c.query)) continue
        if (c.suggestion) links[c.query] = c.suggestion
      }
      entityLinks.value = links
    }
  } catch (e) {
    if (openId.value !== openToken) return
    error.value = e?.msg || '实体候选验证失败'
    errorDetail.value = e?.type ? e : null
  } finally {
    verifying.value = false
  }
}

function onLinkInput() {
  clearTimeout(linkTimer)
  if (!linkKw.value.trim()) {
    linkOpts.value = []
    return
  }
  const forEntity = linkingFor.value
  const kw = linkKw.value
  linkTimer = setTimeout(async () => {
    let hits = []
    try {
      const rows = await api.get('/api/data/teams/search', { query: { keyword: kw } })
      hits = Array.isArray(rows) ? rows : []
    } catch {
      hits = []
    }
    if (linkingFor.value !== forEntity || linkKw.value !== kw) return
    linkOpts.value = hits
  }, 300)
}

function pickLink(t) {
  if (!linkingFor.value) return
  entityLinks.value = { ...entityLinks.value, [linkingFor.value]: t }
  linkingFor.value = ''
  linkOpts.value = []
}

async function doConfirm(m) {
  confirming.value = true
  error.value = ''
  errorDetail.value = null
  try {
    const entities = [...selectedEntities.value].map((name) => {
      const link = entityLinks.value[name]
      return link ? { name, team_id: link.team_id, team_name: link.name_zh || link.name } : { name }
    })
    await api.post(`${API}/${m.id}/confirm`, { purpose: purpose.value.trim(), entities })
    await load()
    openId.value = null
  } catch (e) {
    error.value = e?.msg || '材料确认失败'
    errorDetail.value = e?.type ? e : null
  } finally {
    confirming.value = false
  }
}

async function doDelete(m) {
  if (!window.confirm(`删除材料「${m.name}」？已注入工作区的副本一并删除。`)) return
  error.value = ''
  errorDetail.value = null
  try {
    await api.del(`${API}/${m.id}`)
    checkedIds.value = checkedIds.value.filter((x) => x !== m.id)
  } catch (e) {
    error.value = e?.msg || '删除失败'
    errorDetail.value = e?.type ? e : null
    return
  }
  if (openId.value === m.id) openId.value = null
  await load()
}

const fmtSize = (n) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)}MB` : `${Math.max(1, Math.round((n || 0) / 1024))}KB`)

onMounted(load)
onUnmounted(() => clearTimeout(linkTimer))
</script>

<style scoped>
.materials-lib {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.entries {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.entry {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px 18px;
  cursor: pointer;
  color: var(--ink-1);
  text-align: left;
  transition: all var(--qxc-motion);
}

.entry:hover,
.entry.drag {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
  box-shadow: var(--shadow-hover);
}

.entry-txt {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-width: 0;
}

.entry-txt b {
  font-size: 14px;
  font-weight: 800;
}

.entry-desc {
  font-size: 12px;
  color: var(--ink-3);
}

.paste-panel {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.paste-text {
  height: auto;
  resize: vertical;
}

.paste-actions {
  display: flex;
  gap: 8px;
}

.err-block {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.batch-bar {
  padding: 11px 16px;
  display: flex;
  align-items: center;
  gap: 10px;
}

.batch-info {
  font-size: 13px;
  color: var(--ink-2);
}

.batch-bar .spacer {
  flex: 1;
}

.list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.item {
  overflow: hidden;
}

.item-main {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  cursor: pointer;
  flex-wrap: wrap;
  transition: background-color var(--qxc-motion);
}

.item-main:hover {
  background: var(--surface-tint);
}

.m-chk {
  cursor: pointer;
}

.m-name {
  font-weight: 700;
  color: var(--ink-1);
  flex: 1;
  min-width: 140px;
}

.m-meta {
  font-size: 12px;
  color: var(--ink-3);
}

.detail {
  border-top: 1px solid var(--hairline);
  padding: 14px 16px;
  background: var(--surface-tint);
}

.p-meta {
  font-size: 12px;
  color: var(--ink-2);
  margin-bottom: 10px;
}

.p-text {
  background: var(--surface);
  border-radius: var(--r-md);
  padding: 12px 14px;
  max-height: 240px;
  overflow: auto;
  font-size: 12.5px;
  white-space: pre-wrap;
  margin: 0 0 12px;
}

.csv-wrap {
  overflow-x: auto;
  border-radius: var(--r-md);
  background: var(--surface);
  margin-bottom: 12px;
}

.entities {
  margin-bottom: 12px;
}

.e-title {
  font-size: 12.5px;
  color: var(--ink-2);
  margin: 0 0 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.e-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.e-chip {
  padding: 5px 12px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-2);
  font-size: 12.5px;
  font-weight: 600;
}

.e-chip.on {
  background: var(--pitch-50);
  border-color: var(--pitch-500);
  color: var(--pitch-700);
}

.e-chip em {
  font-style: normal;
  font-size: 11.5px;
  margin-left: 4px;
}

.e-link {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.small {
  height: 30px;
  min-width: 180px;
  font-size: 12.5px;
}

.opts {
  width: 100%;
  margin: 4px 0 0;
  padding: 6px;
  list-style: none;
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-card);
}

.opts li {
  padding: 7px 10px;
  border-radius: var(--r-sm);
  cursor: pointer;
  font-size: 12.5px;
}

.opts li:hover {
  background: var(--pitch-50);
}

.confirm {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.confirm .qxc-input {
  flex: 1;
  min-width: 220px;
}

.confirmed-info {
  font-size: 13px;
  color: var(--ink-2);
}

.confirmed-info p {
  margin: 4px 0;
}

.ws-path {
  font-size: 12px;
  color: var(--ink-3);
  word-break: break-all;
}

.item-actions {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
}

.hint {
  text-align: center;
  color: var(--ink-3);
  padding: 20px 0;
}

@media (max-width: 768px) {
  .entries {
    grid-template-columns: 1fr;
  }
}
</style>
