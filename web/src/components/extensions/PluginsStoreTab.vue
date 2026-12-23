<!--
  已装插件与商店浏览标签页（PluginsStoreTab.vue）

  所属模块：web/src/components/extensions/PluginsStoreTab.vue
  主要职责：
  1. 已装插件：启停开关、版本更新/回滚、设置表单（settings_schema）、密钥只写、权限摘要、日志查看、卸载、本地 zip 安装与开发者模式；
  2. 插件商店（统一走 /api/plugins/store/*）：浏览/搜索商店插件、查看详情与评分、一键从商店安装、查看商店源与我的发布。
-->
<template>
  <div class="ps-wrap">
    <!-- 二级切换与头部操作 -->
    <div class="sub-bar">
      <div class="qxc-seg-track" role="tablist" aria-label="插件视图切换">
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'installed' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'installed'"
          @click="switchSubTab('installed')"
        >
          <QxcIcon name="nav-tools" size="14" />
          <span>已装插件 ({{ plugins.length }})</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'store' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'store'"
          @click="switchSubTab('store')"
        >
          <QxcIcon name="studio-shop" size="14" />
          <span>插件商店</span>
        </button>
      </div>
      <div class="sub-ops">
        <label
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          :class="{ disabled: busy || app.readonly }"
          :title="app.readonly ? app.readonlyHint : '导入本地打包的插件 .zip'"
        >
          <QxcIcon name="studio-upload" size="14" />
          <span>安装本地 zip</span>
          <input type="file" accept=".zip" hidden :disabled="busy || app.readonly" @change="installLocal" />
        </label>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy" @click="refreshAll">
          <QxcIcon name="ui-refresh" size="14" />
          <span>{{ busy ? '处理中…' : '刷新' }}</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="reloadFrontend">
          <QxcIcon name="studio-sync" size="14" />
          <span>重新加载前端</span>
        </button>
      </div>
    </div>

    <ErrorNotice v-if="errorDetail" :error="errorDetail" title="插件操作未完成" />
    <div v-else-if="okMsg" class="ok-tip">
      <QxcIcon name="studio-check" size="15" />
      <span>{{ okMsg }}</span>
    </div>

    <!-- 未签名安装风险提示 -->
    <div v-if="riskHint" class="risk" role="alert">
      <div class="risk-head">
        <QxcIcon name="studio-alert" size="16" />
        <b class="risk-title">未签名代码风险提示</b>
      </div>
      <p class="risk-body">{{ riskHint }}</p>
      <p class="risk-body">
        未签名 L2/L3 插件包没有经过签名校验，安装后会以本机用户权限读写文件或访问网络。请仅对你信任的自研包开启开发者模式。
      </p>
      <div class="risk-ops">
        <button class="qxc-btn qxc-btn-sm" type="button" :disabled="busy || app.readonly" @click="toggleDevMode">
          {{ devMode ? '关闭开发者模式' : '打开开发者模式后重试' }}
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="riskHint = ''">我知道了</button>
      </div>
    </div>

    <!-- ============ 已装插件 ============ -->
    <template v-if="subTab === 'installed'">
      <!-- 开发者模式卡片 -->
      <section class="qxc-card dev-card">
        <div class="card-head-row">
          <QxcIcon name="studio-code" mount="tinted" size="18" />
          <h3>开发者模式</h3>
          <span class="qxc-pill" :class="devMode ? 'rose' : ''">
            {{ devMode ? '已开启（可执行未签名代码）' : '已关闭' }}
          </span>
          <span class="spacer" />
          <button
            class="qxc-btn qxc-btn-sm"
            type="button"
            :disabled="busy || app.readonly"
            @click="toggleDevMode"
          >{{ devMode ? '关闭开发者模式' : '打开开发者模式' }}</button>
        </div>
        <p class="card-sub">
          开启后允许安装未签名 L2/L3 插件包，或直接挂载本地插件源码目录（含 <code>qxc-plugin.json</code>）。
          注意：L3 界面扩展与主工作台同源运行、拥有完整工作台接口权限，请仅对受信任插件启用。
        </p>
        <div class="dev-row">
          <input
            v-model.trim="devPath"
            class="qxc-input"
            placeholder="本地插件目录绝对路径（目录内需有 qxc-plugin.json）"
            :disabled="busy || !devMode || app.readonly"
          />
          <button
            class="qxc-btn"
            type="button"
            :disabled="busy || !devMode || !devPath || app.readonly"
            @click="linkDevDir"
          >
            <QxcIcon name="studio-link" size="14" />
            <span>挂载本地目录</span>
          </button>
        </div>
      </section>

      <!-- 插件详情展开卡片 -->
      <section v-if="detail" class="qxc-card detail-card">
        <div class="card-head-row">
          <QxcIcon name="nav-tools" mount="tinted" size="18" />
          <h3>{{ detail.name }} <span class="h-ver">v{{ detail.version }}</span></h3>
          <span class="qxc-pill emerald">{{ detail.level_name }}</span>
          <span class="qxc-pill" :class="sourcePillClass(detail.source)">{{ sourceLabel(detail.source) }}</span>
          <span class="spacer" />
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="closeDetail">
            <QxcIcon name="studio-close" size="14" />
            <span>收起详情</span>
          </button>
        </div>
        <div class="detail-tabs-wrap">
          <nav class="qxc-seg-track" role="tablist" aria-label="插件详情页签">
            <button
              v-for="t in DETAIL_TABS"
              :key="t.key"
              class="qxc-seg-btn"
              :class="{ 'is-active': detailTab === t.key }"
              type="button"
              role="tab"
              :aria-selected="detailTab === t.key"
              @click="selectDetailTab(t.key)"
            >{{ t.name }}</button>
          </nav>
        </div>

        <!-- 设置 -->
        <div v-if="detailTab === 'settings'" class="detail-body">
          <p v-if="!settingsFields.length" class="hint">该插件暂无可配置的非机密设置项。</p>
          <template v-else>
            <label v-for="f in settingsFields" :key="f.key" class="field">
              <span class="f-label">{{ f.title }}<code class="f-key">{{ f.key }}</code></span>
              <select v-if="f.enum.length" v-model="settingsForm[f.key]" class="qxc-select">
                <option v-for="opt in f.enum" :key="String(opt)" :value="opt">{{ opt }}</option>
              </select>
              <input v-else-if="f.type === 'boolean'" v-model="settingsForm[f.key]" type="checkbox" class="check" />
              <input
                v-else-if="f.type === 'number' || f.type === 'integer'"
                v-model.number="settingsForm[f.key]"
                type="number"
                class="qxc-input"
              />
              <input v-else v-model="settingsForm[f.key]" type="text" class="qxc-input" />
              <span v-if="f.description" class="f-desc">{{ f.description }}</span>
            </label>
            <div class="detail-ops">
              <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="busy || app.readonly" @click="saveSettings">
                保存设置
              </button>
              <span class="hint">非机密配置；密钥请在「密钥」页填写。</span>
            </div>
          </template>
        </div>

        <!-- 密钥 -->
        <div v-else-if="detailTab === 'secrets'" class="detail-body">
          <p v-if="!secretNames.length" class="hint">该插件未声明任何密钥（permissions.secrets 为空）。</p>
          <template v-else>
            <p class="card-sub">
              密钥只写不读，加密或隔离存入本机凭据文件（B 类）；留空不改，点「清除已配置密钥」可清空。
            </p>
            <label v-for="name in secretNames" :key="name" class="field">
              <span class="f-label">
                {{ name }}
                <span v-if="(detail.secrets_configured || []).includes(name)" class="qxc-pill emerald">已配置</span>
                <span v-else class="qxc-pill">未配置</span>
              </span>
              <input
                v-model="secretsForm[name]"
                type="password"
                class="qxc-input"
                autocomplete="new-password"
                :placeholder="(detail.secrets_configured || []).includes(name) ? '已配置（留空不改，填写则覆盖）' : '粘贴密钥值'"
              />
            </label>
            <div class="detail-ops">
              <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="busy || app.readonly" @click="saveSecrets">
                保存密钥
              </button>
              <button
                v-if="(detail.secrets_configured || []).length"
                class="qxc-btn qxc-btn-danger qxc-btn-sm"
                type="button"
                :disabled="busy || app.readonly"
                @click="clearSecrets"
              >清除已配置密钥</button>
            </div>
          </template>
        </div>

        <!-- 权限 -->
        <div v-else-if="detailTab === 'perms'" class="detail-body">
          <ul class="kv-list">
            <li><span>等级</span><span>{{ detail.level_name }}（L{{ detail.level }}）</span></li>
            <li><span>网络域名</span><span>{{ (detail.permissions?.network_hosts || []).join('、') || '不访问网络' }}</span></li>
            <li><span>文件访问</span><span>{{ detail.permissions?.filesystem === 'plugin_dir' ? '仅插件目录' : '无' }}</span></li>
            <li><span>声明密钥</span><span>{{ (detail.permissions?.secrets || []).join('、') || '无' }}</span></li>
            <li><span>组件摘要</span><span>{{ componentsText(detail.permissions?.components) }}</span></li>
            <li><span>来源 / 签名</span><span>{{ sourceLabel(detail.source) }} · {{ detail.signed ? '已签名' : '未签名' }}</span></li>
            <li><span>前端入口</span><code>{{ detail.frontend_entry || '暂无' }}</code></li>
            <li><span>插槽</span><span>{{ (detail.slots || []).map(slotLabel).join('、') || '无' }}</span></li>
            <li><span>后端状态</span><span>{{ backendText(detail) }}</span></li>
          </ul>
          <p v-if="Number(detail.level) === 3 || detail.frontend_entry" class="card-sub">
            安全边界提示：L3 界面扩展与主工作台同源运行、拥有完整工作台接口权限，请仅对受信任插件启用。
          </p>
          <p v-if="detail.permissions?.notes" class="card-sub">插件自述：{{ detail.permissions.notes }}</p>
        </div>

        <!-- 日志 -->
        <div v-else class="detail-body">
          <div class="detail-ops">
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy" @click="loadLogs">
              <QxcIcon name="ui-refresh" size="13" />
              <span>刷新日志</span>
            </button>
            <span class="hint">日志文件：<code>{{ detail.log_file || '暂无' }}</code></span>
          </div>
          <pre v-if="logs.length" class="log">{{ logs.join('\n') }}</pre>
          <p v-else class="hint">暂无日志记录</p>
        </div>
      </section>

      <!-- 已装列表 -->
      <section v-if="plugins.length" class="grid">
        <article v-for="p in plugins" :key="p.id" class="qxc-card plugin-card">
          <div class="card-head-row">
            <h3>{{ p.name }}</h3>
            <span class="qxc-pill" :class="sourcePillClass(p.source)">{{ sourceLabel(p.source) }}</span>
            <span class="qxc-pill emerald">{{ p.level_name }}</span>
            <span v-if="p.signed" class="qxc-pill blue">已签名</span>
            <span v-else class="qxc-pill gold">未签名</span>
            <span v-if="p.update_available" class="qxc-pill gold">可更新 {{ p.latest_version }}</span>
            <span class="spacer" />
            <label class="switch" :title="p.enabled ? '停用插件' : '启用插件'">
              <input
                type="checkbox"
                :checked="p.enabled"
                :disabled="busy || app.readonly"
                @change="toggleEnabled(p, $event)"
              />
              <span class="switch-track" aria-hidden="true"></span>
              <span class="switch-text">{{ p.enabled ? '已启用' : '已停用' }}</span>
            </label>
          </div>
          <p class="c-desc">{{ p.description || '暂无描述' }}</p>
          <p class="c-meta">
            <code>{{ p.id }}</code> · v{{ p.version }} · 安装于 {{ fmtTime(p.installed_at) }}
            <template v-if="p.dev_path"> · 本地目录 <code>{{ p.dev_path }}</code></template>
          </p>
          <p v-if="p.backend_status && p.backend_status !== 'ok'" class="backend-hint failed">
            后端：{{ backendText(p) }}
          </p>
          <p v-if="hostState.errors[p.id]" class="backend-hint failed">
            前端：{{ hostState.errors[p.id].msg }}
          </p>
          <p v-if="(p.conflicts || []).length" class="backend-hint warn">
            重名 Skill 冲突：{{ p.conflicts.join('、') }}
          </p>
          <div class="c-ops">
            <button class="qxc-btn qxc-btn-sm" type="button" @click="openDetail(p)">详情</button>
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy" @click="openDetail(p, 'logs')">日志</button>
            <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" :disabled="busy || app.readonly" @click="updateFromZip(p)">
              <QxcIcon name="studio-upload" size="13" />
              <span>更新…</span>
            </button>
            <button
              v-if="p.can_rollback"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="busy || app.readonly"
              @click="rollbackPlugin(p)"
            >
              <QxcIcon name="studio-sync" size="13" />
              <span>回滚</span>
            </button>
            <button class="qxc-btn qxc-btn-danger qxc-btn-sm" type="button" :disabled="busy || app.readonly" @click="uninstall(p)">
              <QxcIcon name="studio-trash" size="13" />
              <span>卸载</span>
            </button>
          </div>
        </article>
      </section>
      <div v-else class="qxc-card empty-state">
        <QxcIcon name="nav-tools" mount="tinted" size="28" />
        <span class="es-title">暂无已安装插件</span>
        <span class="es-desc">点击右上角「安装本地 zip」导入插件包，或切到「插件商店」浏览上架扩展。</span>
      </div>
    </template>

    <!-- ============ 插件商店（/api/plugins/store/*） ============ -->
    <template v-else>
      <div class="qxc-card store-bar">
        <input
          v-model.trim="storeQuery"
          class="qxc-input store-q"
          placeholder="搜索插件名称或描述关键词"
          @keydown.enter="loadStore(1)"
        />
        <select v-model="storeType" class="qxc-select" @change="loadStore(1)">
          <option value="">全部分类</option>
          <option value="prompts">提示词与模板</option>
          <option value="analysis">分析方法</option>
          <option value="tools">效率工具</option>
          <option value="data">数据扩展</option>
          <option value="other">其他</option>
        </select>
        <button class="qxc-btn qxc-btn-primary qxc-btn-sm" type="button" :disabled="storeBusy" @click="loadStore(1)">
          <QxcIcon name="ui-search" size="14" />
          <span>{{ storeBusy ? '加载中…' : '搜索商店' }}</span>
        </button>
        <span v-if="storeSourceBase" class="store-src">源：<code>{{ storeSourceBase }}</code></span>
      </div>

      <ErrorNotice v-if="storeError" :error="storeError" title="插件商店未能访问" />

      <section v-if="storeItems.length" class="grid">
        <article v-for="item in storeItems" :key="item.slug" class="qxc-card plugin-card">
          <div class="card-head-row">
            <QxcIcon name="studio-shop" mount="tinted" size="16" />
            <h3>{{ item.name || item.slug }}</h3>
            <span v-if="item.level != null" class="qxc-pill emerald">L{{ item.level }}</span>
            <span v-if="item.type || item.category" class="qxc-pill blue">{{ categoryLabel(item.type || item.category) }}</span>
            <span class="spacer" />
            <span class="qxc-pill">最新 {{ item.latest_version || '暂无' }}</span>
          </div>
          <p class="c-desc">{{ item.description || '暂无说明' }}</p>
          <p class="c-meta">
            <code>{{ item.slug }}</code> · 作者 {{ item.author || '暂无' }} · 下载 {{ item.downloads ?? '暂无' }}
          </p>
          <div class="c-ops">
            <button class="qxc-btn qxc-btn-sm" type="button" :disabled="storeBusy" @click="openStoreDetail(item.slug)">
              详情与评价
            </button>
            <button
              class="qxc-btn qxc-btn-primary qxc-btn-sm"
              type="button"
              :disabled="storeBusy || app.readonly"
              @click="installFromStore(item.slug, item.latest_version)"
            >
              <QxcIcon name="studio-download" size="13" />
              <span>安装</span>
            </button>
          </div>
        </article>
      </section>
      <div v-else-if="!storeError" class="qxc-card empty-state">
        <QxcIcon name="studio-shop" mount="tinted" size="28" />
        <span class="es-title">暂无商店插件数据</span>
        <span class="es-desc">
          若当前离线或商店尚无匹配插件，可通过右上角「安装本地 zip」导入插件包，或稍后点击重试。
        </span>
        <button class="qxc-btn qxc-btn-sm es-act" type="button" :disabled="storeBusy" @click="loadStore(1)">
          <QxcIcon name="ui-refresh" size="13" />
          <span>重新加载商店</span>
        </button>
      </div>
    </template>

    <!-- 商店插件详情与评分弹窗 -->
    <div v-if="storeDetail" class="qxc-modal-mask" @click.self="storeDetail = null">
      <div class="qxc-modal-card modal-lg">
        <div class="modal-head">
          <div class="modal-title-row">
            <QxcIcon name="studio-shop" mount="tinted" size="18" />
            <h3>{{ storeDetail.name || storeDetail.slug }}</h3>
            <span class="qxc-pill emerald">v{{ storeDetail.latest_version || '暂无' }}</span>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="storeDetail = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="modal-body">
          <p class="c-desc">{{ storeDetail.description || '暂无详细说明' }}</p>
          <p class="c-meta">
            标识 <code>{{ storeDetail.slug }}</code> · 作者 {{ storeDetail.author || '暂无' }}
          </p>

          <div v-if="(storeDetail.versions || []).length" class="ver-box">
            <b>可用版本</b>
            <ul class="kv-list">
              <li v-for="v in storeDetail.versions" :key="v.version">
                <span>v{{ v.version }}</span>
                <button
                  class="qxc-btn qxc-btn-sm"
                  type="button"
                  :disabled="storeBusy || app.readonly"
                  @click="installFromStore(storeDetail.slug, v.version)"
                >安装此版</button>
              </li>
            </ul>
          </div>

          <div class="reviews-box">
            <b>评分与评论</b>
            <p v-if="!storeReviews.length" class="hint">暂无评论</p>
            <ul v-else class="rev-list">
              <li v-for="(rv, i) in storeReviews" :key="i">
                <span class="qxc-pill gold">{{ rv.rating }} ★</span>
                <span v-if="rv.nickname" class="qxc-pill">{{ rv.nickname }}</span>
                <span>{{ rv.content || rv.comment || '无文字评价' }}</span>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 已装插件与插件商店（/api/plugins/* 与 /api/plugins/store/*）子组件。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import { hostState, reloadPlugins, SLOT_LABELS } from '../../plugin-host/index'

const DETAIL_TABS = [
  { key: 'settings', name: '设置' },
  { key: 'secrets', name: '密钥' },
  { key: 'perms', name: '权限' },
  { key: 'logs', name: '日志' },
]
const SOURCE_LABELS = { builtin: '内置', official: '官方', store: '商店', local: '本地', dev: '开发' }
const CATEGORY_LABELS = { prompts: '提示词与模板', analysis: '分析方法', tools: '效率工具', data: '数据扩展', other: '其他' }
const categoryLabel = (cat) => CATEGORY_LABELS[cat] || cat || ''

const app = useAppStore()
const subTab = ref('installed')
const plugins = ref([])
const devMode = ref(false)
const devPath = ref('')
const busy = ref(false)
const okMsg = ref('')
const errorDetail = ref(null)
const riskHint = ref('')

const detail = ref(null)
const detailTab = ref('settings')
const settingsForm = reactive({})
const secretsForm = reactive({})
const logs = ref([])

// 商店状态（统一调用 /api/plugins/store/*）
const storeQuery = ref('')
const storeType = ref('')
const storeItems = ref([])
const storeBusy = ref(false)
const storeError = ref(null)
const storeSourceBase = ref('')
const storeDetail = ref(null)
const storeReviews = ref([])

async function run(fn, successMsg = '') {
  busy.value = true
  okMsg.value = ''
  errorDetail.value = null
  try {
    const result = await fn()
    if (successMsg) okMsg.value = successMsg
    return result
  } catch (e) {
    errorDetail.value = e
    return null
  } finally {
    busy.value = false
  }
}

function fmtTime(ts) {
  if (!ts) return '暂无'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}
function sourceLabel(source) {
  return SOURCE_LABELS[source] || source || '未知'
}
function sourcePillClass(source) {
  if (source === 'builtin' || source === 'official') return 'emerald'
  if (source === 'store') return 'blue'
  if (source === 'dev' || source === 'local') return 'gold'
  return ''
}
function slotLabel(slot) {
  return SLOT_LABELS[slot] || slot
}
function backendText(p) {
  if (!p.backend_status) return '无后端组件'
  if (p.backend_status === 'ok') return `正常（已注册 ${p.backend_routes || 0} 个端点）`
  if (p.backend_status === 'disabled') return '已停用'
  return `加载失败：${p.backend_error || '请查看插件日志'}`
}
function componentsText(components) {
  const NAMES = {
    skills: 'Skill', agents: 'Agent 角色', prompts: 'Prompt', rules: '规则',
    dicts: '数据字典', report_prompts: '报告模板', mcp: 'MCP 服务', backend: '后端', frontend: '前端',
  }
  const parts = Object.entries(components || {}).map(([key, count]) => `${NAMES[key] || key} ${count}`)
  return parts.join('、') || '无'
}

async function loadPlugins() {
  const list = await api.get('/api/plugins')
  plugins.value = Array.isArray(list) ? list : []
}
async function loadDevMode() {
  const data = await api.get('/api/plugins/dev-mode')
  devMode.value = !!data?.enabled
}
async function refreshAll() {
  await run(async () => {
    await Promise.all([loadPlugins(), loadDevMode()])
  })
}

function switchSubTab(key) {
  subTab.value = key
  errorDetail.value = null
  okMsg.value = ''
  if (key === 'store') {
    loadStoreSource()
    if (!storeItems.value.length) loadStore(1)
  }
}

/**
 * 切换插件开发者模式；开启前显式告知未签名代码执行与 L3 同源接口权限边界。
 */
async function toggleDevMode() {
  if (app.readonly) return
  const next = !devMode.value
  if (next) {
    const confirmed = window.confirm(
      '确定开启「插件开发者模式」吗？\n\n' +
        '1. 开启后将允许安装和运行未经签名的本地 L2/L3 插件包；\n' +
        '2. L3 界面扩展与主工作台同源运行，拥有完整工作台接口权限；\n' +
        '3. 请仅对受信任插件启用开发者模式。',
    )
    if (!confirmed) return
  }
  await run(async () => {
    const data = await api.put('/api/plugins/dev-mode', { enabled: next })
    devMode.value = !!data?.enabled
  }, next ? '已打开开发者模式' : '已关闭开发者模式')
  if (devMode.value) riskHint.value = ''
}

async function linkDevDir() {
  if (app.readonly) return
  const confirmed = window.confirm(
    `确定挂载本地开发插件目录「${devPath.value}」吗？\n\n` +
      '若目录内包含 L3 界面扩展，该扩展将与主工作台同源运行并拥有完整工作台接口权限，请仅挂载受信任的插件目录。',
  )
  if (!confirmed) return
  await run(async () => {
    await api.post('/api/plugins/dev-link', { path: devPath.value })
    await loadPlugins()
    await reloadPlugins()
  }, `已挂载本地目录：${devPath.value}`)
}

/**
 * 切换已安装插件的启用状态；启用 L3 界面扩展前需用户显式确认同源权限说明。
 * @param {object} p 插件列表项
 * @param {Event} [ev] 原生复选框事件（取消确认时同步复位勾选视觉态）
 */
async function toggleEnabled(p, ev) {
  if (app.readonly) {
    if (ev?.target) ev.target.checked = !!p.enabled
    return
  }
  const nextEnabled = !p.enabled
  if (nextEnabled && (Number(p.level) === 3 || Boolean(p.frontend_entry))) {
    const confirmed = window.confirm(
      `确定启用 L3 界面扩展插件「${p.name || p.id}」吗？\n\n` +
        '安全提示：L3 界面扩展与主工作台同源运行，拥有完整工作台接口权限，请仅对受信任插件启用。',
    )
    if (!confirmed) {
      if (ev?.target) ev.target.checked = !!p.enabled
      return
    }
  }
  await run(async () => {
    await api.put(`/api/plugins/${encodeURIComponent(p.id)}/enabled`, { enabled: nextEnabled })
    await loadPlugins()
    await reloadPlugins()
    if (detail.value?.id === p.id) await openDetail(p, detailTab.value)
  }, `${p.name} 已${p.enabled ? '停用' : '启用'}`)
  if (ev?.target) {
    const latest = plugins.value.find((item) => item.id === p.id)
    ev.target.checked = latest ? !!latest.enabled : !!p.enabled
  }
}

async function openDetail(p, which = 'settings') {
  const data = await run(() => api.get(`/api/plugins/${encodeURIComponent(p.id)}`))
  if (!data) return
  detail.value = data
  detailTab.value = which
  logs.value = []
  for (const key of Object.keys(settingsForm)) delete settingsForm[key]
  for (const key of Object.keys(secretsForm)) delete secretsForm[key]
  for (const [key, prop] of Object.entries(data.settings_schema?.properties || {})) {
    settingsForm[key] = data.settings?.[key] ?? prop?.default ?? (prop?.type === 'boolean' ? false : '')
  }
  if (which === 'logs') await loadLogs()
}

function selectDetailTab(key) {
  detailTab.value = key
  if (key === 'logs') loadLogs()
}
function closeDetail() {
  detail.value = null
  logs.value = []
}

const settingsFields = computed(() => {
  const props = detail.value?.settings_schema?.properties || {}
  return Object.entries(props).map(([key, prop]) => ({
    key,
    title: prop?.title || key,
    description: prop?.description || '',
    type: String(prop?.type || 'string'),
    enum: Array.isArray(prop?.enum) ? prop.enum : [],
  }))
})
const secretNames = computed(() => detail.value?.permissions?.secrets || [])

async function saveSettings() {
  if (!detail.value || app.readonly) return
  await run(async () => {
    await api.put(`/api/plugins/${encodeURIComponent(detail.value.id)}/settings`, { ...settingsForm })
    await loadPlugins()
  }, '插件设置已保存')
}

async function saveSecrets() {
  if (!detail.value || app.readonly) return
  const payload = {}
  for (const [name, value] of Object.entries(secretsForm)) {
    if (String(value || '').trim()) payload[name] = String(value)
  }
  if (!Object.keys(payload).length) {
    errorDetail.value = { type: 'PLUGIN_SECRET_EMPTY', msg: '未填写任何密钥值，未提交。', fix: '输入密钥值后再保存。' }
    return
  }
  await run(async () => {
    await api.put(`/api/plugins/${encodeURIComponent(detail.value.id)}/secrets`, { secrets: payload })
    for (const key of Object.keys(secretsForm)) delete secretsForm[key]
    await openDetail(detail.value, 'secrets')
  }, '密钥已写入本机凭据文件（界面不回显）')
}

async function clearSecrets() {
  if (!detail.value || app.readonly) return
  const configured = detail.value.secrets_configured || []
  if (!configured.length || !window.confirm(`清除 ${detail.value.name} 已配置的 ${configured.length} 个密钥？`)) return
  const payload = Object.fromEntries(configured.map((n) => [n, '']))
  await run(async () => {
    await api.put(`/api/plugins/${encodeURIComponent(detail.value.id)}/secrets`, { secrets: payload })
    await openDetail(detail.value, 'secrets')
  }, '已清除插件密钥')
}

async function loadLogs() {
  if (!detail.value) return
  const data = await run(() => api.get(`/api/plugins/${encodeURIComponent(detail.value.id)}/logs`, { query: { limit: 200 } }))
  logs.value = (data?.lines || []).slice().reverse()
}

async function installLocal(ev) {
  const file = ev.target.files?.[0]
  ev.target.value = ''
  if (!file || app.readonly) return
  if (devMode.value && !window.confirm(
    `当前已开启开发者模式，确定安装本地插件包「${file.name}」吗？\n\n` +
      '若包含本地扩展组件，插件将拥有与本软件相同的本机运行权限，请仅安装来自可信来源的包。',
  )) return
  riskHint.value = ''
  const data = await run(async () => {
    const form = new FormData()
    form.append('file', file)
    return api.upload('/api/plugins/install', form)
  })
  if (data) {
    okMsg.value = `已安装 ${data.name} v${data.version}（${data.level_name}）`
    await loadPlugins()
    await reloadPlugins()
    return
  }
  if (errorDetail.value?.type === 'PLUGIN_UNSIGNED') {
    riskHint.value = `「${file.name}」包含可执行组件（L2/L3）但未签名，普通模式下拒绝安装。`
  } else if (errorDetail.value?.type === 'PLUGIN_SUSPECTED_SECRET') {
    riskHint.value = `「${file.name}」包内含有疑似真实凭据的文件，已拒绝安装。`
  }
}

function updateFromZip(p) {
  if (app.readonly) return
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = '.zip'
  input.onchange = async () => {
    const file = input.files?.[0]
    if (!file) return
    const data = await run(async () => {
      const form = new FormData()
      form.append('file', file)
      return api.upload(`/api/plugins/${encodeURIComponent(p.id)}/update`, form)
    })
    if (data) {
      okMsg.value = `${p.name} 已更新到 v${data.version}`
      await loadPlugins()
      await reloadPlugins()
    }
  }
  input.click()
}

async function rollbackPlugin(p) {
  if (app.readonly || !window.confirm(`将「${p.name}」回滚到上一版本？`)) return
  await run(async () => {
    const res = await api.post(`/api/plugins/${encodeURIComponent(p.id)}/rollback`)
    await loadPlugins()
    await reloadPlugins()
    okMsg.value = `${p.name} 已回滚至 v${res?.version || ''}`
  })
}

async function uninstall(p) {
  if (app.readonly) return
  const keepData = !window.confirm(
    `卸载「${p.name}」？\n\n点「确定」= 卸载并保留私有数据\n点「取消」= 卸载并删除私有数据`,
  )
  await run(async () => {
    await api.del(`/api/plugins/${encodeURIComponent(p.id)}`, { query: { keep_data: keepData } })
    if (detail.value?.id === p.id) closeDetail()
    await loadPlugins()
    await reloadPlugins()
  }, `已卸载 ${p.name}（${keepData ? '已保留数据' : '已删除数据'}）`)
}

async function reloadFrontend() {
  await reloadPlugins()
  okMsg.value = `插件前端已重新加载（${hostState.loaded.length} 个）`
}

// ---- 插件商店（/api/plugins/store/*） ----
async function loadStoreSource() {
  try {
    const res = await api.get('/api/plugins/store/source')
    storeSourceBase.value = res?.base || ''
  } catch {
    storeSourceBase.value = ''
  }
}

async function loadStore(page = 1) {
  storeError.value = null
  storeBusy.value = true
  try {
    const data = await api.get('/api/plugins/store/browse', {
      query: { q: storeQuery.value, type: storeType.value, page },
    })
    storeItems.value = Array.isArray(data?.items) ? data.items : (Array.isArray(data) ? data : [])
  } catch (e) {
    storeItems.value = []
    storeError.value = e
  } finally {
    storeBusy.value = false
  }
}

async function openStoreDetail(slug) {
  storeBusy.value = true
  storeError.value = null
  try {
    const [d, r] = await Promise.all([
      api.get(`/api/plugins/store/detail/${encodeURIComponent(slug)}`),
      api.get(`/api/plugins/store/reviews/${encodeURIComponent(slug)}`).catch(() => ({ reviews: [] })),
    ])
    storeDetail.value = d
    storeReviews.value = Array.isArray(r?.reviews) ? r.reviews : (Array.isArray(r) ? r : [])
  } catch (e) {
    storeError.value = e
  } finally {
    storeBusy.value = false
  }
}

async function installFromStore(slug, version = '') {
  if (app.readonly) return
  const candidate = storeDetail.value?.slug === slug
    ? storeDetail.value
    : storeItems.value.find((it) => it.slug === slug)
  if (Number(candidate?.level) === 3) {
    const confirmed = window.confirm(
      `确定安装并启用 L3 界面扩展插件「${candidate?.name || slug}」吗？\n\n` +
        '安全提示：L3 界面扩展与主工作台同源运行，拥有完整工作台接口权限，请仅对受信任插件启用。',
    )
    if (!confirmed) return
  }
  storeBusy.value = true
  storeError.value = null
  okMsg.value = ''
  try {
    const res = await api.post('/api/plugins/store/install', { slug, version: version || '' })
    storeDetail.value = null
    okMsg.value = `已从商店安装 ${res?.name || slug} v${res?.version || version || ''}`
    await loadPlugins()
    await reloadPlugins()
  } catch (e) {
    storeError.value = e
  } finally {
    storeBusy.value = false
  }
}

onMounted(() => {
  refreshAll()
})
</script>

<style scoped>
.ps-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.sub-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.sub-ops {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
.sub-ops .qxc-btn.disabled {
  opacity: 0.5;
  pointer-events: none;
}

.ok-tip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 10px 14px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 13px;
  font-weight: 600;
}

.dev-card {
  padding: 18px 20px;
}
.card-sub {
  margin: 0 0 10px;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.65;
}
.dev-row {
  display: flex;
  gap: 10px;
  margin-top: 8px;
  flex-wrap: wrap;
}
.dev-row .qxc-input {
  flex: 1;
  min-width: 240px;
}

.risk {
  padding: 14px 16px;
  border: 1px solid rgba(225, 29, 72, 0.25);
  border-left: 4px solid var(--rose-600);
  border-radius: var(--r-lg);
  background: var(--rose-50);
}
.risk-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.risk-title {
  font-size: 14px;
  color: var(--rose-600);
}
.risk-body {
  margin: 0 0 6px;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.6;
}
.risk-ops {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(350px, 1fr));
  gap: 14px;
}
.plugin-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: box-shadow var(--qxc-motion);
}
.plugin-card:hover {
  box-shadow: var(--shadow-hover);
}
.plugin-card .card-head-row {
  margin-bottom: 2px;
  flex-wrap: wrap;
}
.plugin-card h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 800;
}
.c-desc {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.6;
}
.c-meta {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
  word-break: break-all;
}
.c-ops {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px dashed var(--hairline);
}
.backend-hint {
  margin: 0;
  font-size: 12px;
}
.backend-hint.failed {
  color: var(--rose-600);
}
.backend-hint.warn {
  color: var(--gold-600);
}

.switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  font-size: 12px;
  color: var(--ink-2);
}
.switch input {
  position: absolute;
  opacity: 0;
  width: 0;
  height: 0;
}
.switch-track {
  position: relative;
  width: 34px;
  height: 18px;
  border-radius: 999px;
  background: var(--hairline-strong);
  transition: background var(--qxc-motion);
}
.switch-track::after {
  content: '';
  position: absolute;
  top: 2px;
  left: 2px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #ffffff;
  transition: transform var(--qxc-motion);
}
.switch input:checked + .switch-track {
  background: var(--pitch-600);
}
.switch input:checked + .switch-track::after {
  transform: translateX(16px);
}

.detail-card {
  padding: 20px;
}
.h-ver {
  font-size: 12.5px;
  color: var(--ink-3);
  font-weight: 500;
}
.detail-tabs-wrap {
  margin: 6px 0 14px;
}
.detail-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.f-label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink-2);
}
.f-key {
  font-size: 11px;
  color: var(--ink-3);
  font-weight: 400;
}
.f-desc {
  font-size: 11.5px;
  color: var(--ink-3);
}
.check {
  width: 16px;
  height: 16px;
}
.detail-ops {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.log {
  max-height: 280px;
  overflow: auto;
  margin: 0;
  padding: 12px 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
}
.hint {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-3);
}

.store-bar {
  padding: 14px 18px;
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}
.store-q {
  flex: 1;
  min-width: 200px;
}
.store-src {
  margin-left: auto;
  font-size: 12px;
  color: var(--ink-3);
}

.modal-lg { max-width: 660px; }
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px;
  border-bottom: 1px solid var(--hairline);
}
.modal-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex-wrap: wrap;
}
.modal-head h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 800;
  color: var(--ink-1);
}
.modal-body {
  padding: 18px 20px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.ver-box,
.reviews-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
}
.rev-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rev-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--ink-2);
}

@media (max-width: 720px) {
  .grid {
    grid-template-columns: 1fr;
  }
}
</style>
