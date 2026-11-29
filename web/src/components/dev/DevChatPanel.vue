<!--
  二次开发对话主工作台（DevChatPanel.vue）。

  所属模块：web/src/components/dev。
  主要职责：
  1. 空态欢迎舞台：模型就绪引导、主角色预设选择、规则包与自定义规则模板胶囊勾选、6 张场景快捷启动卡；
  2. 会话顶栏：可编辑标题、执行模式分段切换（先出方案 / 直接开发）、角色预设下拉、Git 分支显示、
     规则注入胶囊条、注入预览与一键恢复入口；
  3. 消息流：Markdown 渲染（.qxc-prose）、思考过程折叠、工具调用轨迹、单轮改前快照快捷回滚按钮；
  4. 输入坞：运行中支持中途插话（inject）、排入下一轮与一键停止。
-->
<template>
  <div class="dev-chat">
    <!-- 激活会话态 -->
    <template v-if="dev.currentId">
      <header class="conv-bar">
        <div class="conv-tools">
          <div class="conv-title-wrap">
            <template v-if="titleEditing">
              <input
                ref="titleInputEl"
                v-model="titleDraft"
                class="conv-title-input"
                maxlength="80"
                placeholder="输入会话名称…"
                @keydown.enter.prevent="commitTitle"
                @keydown.esc.prevent="cancelTitle"
                @blur="commitTitle"
              />
            </template>
            <template v-else>
              <span
                class="conv-title"
                title="双击修改会话名称"
                @dblclick="startTitleEdit"
              >{{ dev.current?.title || '新建二开会话' }}</span>
              <button type="button" class="icon-btn" title="修改名称" @click="startTitleEdit">
                <QxcIcon name="studio-edit" :size="13" />
              </button>
            </template>
            <span v-if="dev.status.git_branch" class="qxc-pill blue" title="当前所在 Git 分支">
              分支：{{ dev.status.git_branch }}
            </span>
          </div>

          <div class="conv-actions">
            <div class="qxc-seg-track mode-seg" role="group" aria-label="执行模式">
              <button
                type="button"
                class="qxc-seg-btn"
                :class="{ 'is-active': dev.currentMode === 'plan_first' }"
                :disabled="dev.running"
                title="默认推荐：先查代码并给出修改方案与影响面，确认后再改代码"
                @click="dev.setMode('plan_first')"
              >先出方案再动手</button>
              <button
                type="button"
                class="qxc-seg-btn"
                :class="{ 'is-active': dev.currentMode === 'auto_edit' }"
                :disabled="dev.running"
                title="授权助手在自动快照保护下直接修改源码并运行验证"
                @click="dev.setMode('auto_edit')"
              >直接开发</button>
            </div>

            <select
              class="role-select"
              :value="dev.currentRolePresetId"
              :disabled="dev.running"
              aria-label="选择角色预设"
              @change="dev.applyRolePresetSelection($event.target.value)"
            >
              <option v-for="r in dev.presets.role_presets" :key="r.id" :value="r.id">
                角色：{{ r.name }}
              </option>
            </select>

            <button
              type="button"
              class="qxc-btn qxc-btn-sm"
              @click="dev.openPresetsModal('rules')"
            >
              <QxcIcon name="studio-palette" :size="13" />
              <span>管理预设/规则</span>
            </button>

            <button
              type="button"
              class="qxc-btn qxc-btn-sm"
              @click="dev.openPresetsModal('preview')"
            >
              <QxcIcon name="studio-list" :size="13" />
              <span>预览注入</span>
            </button>

            <ChatExportMenu
              variant="button"
              label="导出会话"
              title="导出当前二次开发会话为 Markdown、独立 HTML 或打印 PDF"
              :disabled="!dev.messages.length || dev.running"
              @export="onExportDevSession"
            />
          </div>
        </div>

        <!-- 规则包 + 自定义规则模板快速勾选条 -->
        <div class="rules-bar">
          <span class="rb-label">
            <QxcIcon name="studio-code" :size="13" />
            <span>本会话注入规则</span>
          </span>
          <div class="rb-list">
            <button
              v-for="pk in dev.presets.rule_packs"
              :key="pk.id"
              type="button"
              class="rule-pill"
              :class="{ on: dev.currentRulePackIds.includes(pk.id) }"
              :disabled="dev.running"
              :title="pk.summary"
              @click="dev.toggleRulePack(pk.id)"
            >
              <span>{{ dev.currentRulePackIds.includes(pk.id) ? '✓' : '+' }}</span>
              <span>{{ pk.name }}</span>
            </button>
            <button
              v-for="rt in dev.presets.rule_templates"
              :key="rt.id"
              type="button"
              class="rule-pill custom"
              :class="{ on: dev.currentCustomRuleIds.includes(rt.id) }"
              :disabled="dev.running"
              :title="rt.description || '我的自定义规则模板'"
              @click="dev.toggleCustomRule(rt.id)"
            >
              <span>{{ dev.currentCustomRuleIds.includes(rt.id) ? '✓' : '+' }}</span>
              <span>{{ rt.name }}</span>
            </button>
            <button
              type="button"
              class="rb-add-link"
              @click="dev.openPresetsModal('rules')"
            >+ 自定义规则</button>
          </div>
        </div>
      </header>

      <!-- 未配大模型提醒 -->
      <div v-if="!dev.status.engine_configured" class="unconfigured-strip">
        <QxcIcon name="studio-alert" :size="16" mount="tinted" tone="rose" />
        <span>尚未配置有效大模型密钥，请先完成配置；或切到左侧「二开指南与文档」复制指令给外部桌面 AI。</span>
        <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="app.openModelSwitcher()">
          去配模型
        </button>
      </div>

      <!-- 消息列表 -->
      <div ref="msgListEl" class="msg-list">
        <div v-if="!dev.messages.length && !dev.running" class="chat-empty-inline">
          <p>
            当前会话已就绪（<b>{{ dev.currentMode === 'auto_edit' ? '直接开发' : '先出方案再动手' }}</b>
            · 角色：<b>{{ currentRoleName }}</b>）。在下方描述你想改造的功能或直接点选下方常用起点：
          </p>
          <div class="inline-chips">
            <button
              v-for="sc in SCENARIO_CARDS.slice(0, 4)"
              :key="sc.key"
              type="button"
              class="inline-chip"
              @click="fillOrRunCard(sc)"
            >{{ sc.title }}</button>
          </div>
        </div>

        <article
          v-for="m in dev.messages"
          :key="m.id"
          class="msg-row"
          :class="m.role"
        >
          <div class="msg-bubble" :class="m.role">
            <div class="msg-head">
              <span class="msg-author">{{ m.role === 'user' ? '我' : '二开助手' }}</span>
              <span v-if="m.created_at" class="msg-time">{{ formatTime(m.created_at) }}</span>
              <button
                v-if="m.snapshot_id"
                type="button"
                class="snap-chip"
                title="点击一键恢复到本次改代码前的源码快照"
                @click="rollbackFromMessage(m.snapshot_id)"
              >
                改前快照 {{ m.snapshot_id }} · 点此恢复
              </button>
              <div v-if="m.role === 'assistant'" class="msg-head-acts">
                <button
                  type="button"
                  class="lite-act"
                  :title="copiedMsgId === m.id ? '已复制到剪贴板' : '复制回复正文'"
                  @click="copyDevMessage(m)"
                >
                  <QxcIcon :name="copiedMsgId === m.id ? 'result-hit' : 'social-copy'" :size="13" />
                  <span>{{ copiedMsgId === m.id ? '已复制' : '复制' }}</span>
                </button>
                <ChatExportMenu
                  variant="lite"
                  label="导出"
                  title="导出本条回复为 Markdown、HTML 或打印 PDF"
                  @export="(fmt) => onExportDevMessage(m, fmt)"
                />
              </div>
            </div>

            <details v-if="m.reasoning" class="msg-reason">
              <summary>思考过程</summary>
              <pre>{{ m.reasoning }}</pre>
            </details>

            <div v-if="m.events?.length" class="msg-events">
              <template v-for="(ev, idx) in m.events" :key="idx">
                <button
                  v-if="clickableDevPath(ev.data?.path)"
                  type="button"
                  class="ev-tag ev-tag-btn"
                  :title="`点击预览文件：${clickableDevPath(ev.data?.path)}`"
                  @click="openWorkspaceFile(clickableDevPath(ev.data?.path), { scope: 'repo' })"
                >
                  {{ ev.data?.name || ev.type }} · {{ ev.data.path }}
                </button>
                <span v-else class="ev-tag">
                  {{ ev.data?.name || ev.type }}{{ ev.data?.path ? ` · ${ev.data.path}` : '' }}
                </span>
              </template>
            </div>

            <div v-if="m.role === 'assistant'" class="qxc-prose msg-md" v-html="renderMd(m.content)" @click="onDevProseClick" />
            <div v-else class="msg-user-text">{{ m.content }}</div>

            <!-- 本轮产出与关联文件卡片条 -->
            <div v-if="m.role === 'assistant' && devMessageFiles(m).length" class="produced-files">
              <div class="pf-head">
                <QxcIcon name="studio-folder" :size="13" />
                <span>本轮产出与关联文件（{{ devMessageFiles(m).length }}）</span>
              </div>
              <div class="pf-list">
                <div v-for="f in devMessageFiles(m)" :key="f.path" class="pf-card">
                  <button
                    type="button"
                    class="pf-main"
                    :title="`点击在线查看与多格式导出：${f.path}`"
                    @click="openWorkspaceFile(f.path, { scope: 'repo' })"
                  >
                    <QxcIcon name="studio-file" :size="15" />
                    <div class="pf-info">
                      <span class="pf-name">{{ f.name }}</span>
                      <span class="pf-path mono">{{ f.path }}</span>
                    </div>
                    <span class="pf-tag">{{ f.actionLabel }}</span>
                  </button>
                  <a
                    class="pf-dl"
                    :href="buildDownloadUrl(f.path, 'repo', false)"
                    :download="f.name"
                    title="直接下载原文件"
                    aria-label="下载原文件"
                  >
                    <QxcIcon name="studio-download" :size="14" />
                  </a>
                </div>
              </div>
            </div>
          </div>
        </article>

        <!-- 实时流式块 -->
        <article v-if="dev.running" class="msg-row assistant">
          <div class="msg-bubble assistant streaming">
            <div class="msg-head">
              <span class="msg-author">二开助手正在处理…</span>
              <span v-if="dev.streamSnapshotId" class="snap-chip">
                已留存快照 {{ dev.streamSnapshotId }}
              </span>
            </div>
            <details v-if="dev.streamReasoning" class="msg-reason" open>
              <summary>实时思考过程</summary>
              <pre>{{ dev.streamReasoning }}</pre>
            </details>
            <div v-if="dev.streamEvents.length" class="msg-events">
              <template v-for="(ev, idx) in dev.streamEvents" :key="idx">
                <button
                  v-if="clickableDevPath(ev.data?.path)"
                  type="button"
                  class="ev-tag ev-tag-btn"
                  :title="`点击预览文件：${clickableDevPath(ev.data?.path)}`"
                  @click="openWorkspaceFile(clickableDevPath(ev.data?.path), { scope: 'repo' })"
                >
                  {{ ev.data?.name || ev.data?.text || ev.type }} · {{ ev.data.path }}
                </button>
                <span v-else class="ev-tag">
                  {{ ev.data?.name || ev.data?.text || ev.type }}{{ ev.data?.path ? ` · ${ev.data.path}` : '' }}
                </span>
              </template>
            </div>
            <div
              v-if="dev.streamText"
              class="qxc-prose msg-md"
              v-html="renderMd(dev.streamText)"
              @click="onDevProseClick"
            />
            <div v-else class="msg-wait">正在读取代码地图与相关源码文件…</div>
          </div>
        </article>

        <ErrorNotice v-if="dev.error" :error="dev.error" compact />
      </div>
    </template>

    <!-- 空态欢迎舞台（仿推演区居中欢迎卡 + 预设与规则配置 + 场景快捷卡） -->
    <div v-else class="welcome-scroll">
      <div class="qxc-card welcome-card">
        <div class="wc-hero">
          <QxcIcon name="studio-code" :size="26" mount="porcelain" />
          <div>
            <span class="qxc-kicker">二次开发工作台 · 独立引擎与记忆</span>
            <h3>告诉我你想改造或扩展球小策 Studio 的哪部分功能</h3>
            <p>
              已自动接入项目代码地图、AI 可读接口契约与安全红线；不挂载足球数据工具，不消耗赛程查询点数。
            </p>
          </div>
        </div>

        <!-- 预设与规则即时配置区 -->
        <div class="wc-config-box">
          <div class="wc-row">
            <span class="wc-lbl">执行方式</span>
            <div class="qxc-seg-track">
              <button
                type="button"
                class="qxc-seg-btn"
                :class="{ 'is-active': dev.currentMode === 'plan_first' }"
                @click="dev.setMode('plan_first')"
              >先出方案再动手（推荐）</button>
              <button
                type="button"
                class="qxc-seg-btn"
                :class="{ 'is-active': dev.currentMode === 'auto_edit' }"
                @click="dev.setMode('auto_edit')"
              >直接开发（改前自动快照）</button>
            </div>
          </div>

          <div class="wc-row">
            <span class="wc-lbl">角色预设</span>
            <div class="wc-role-pills">
              <button
                v-for="r in dev.presets.role_presets"
                :key="r.id"
                type="button"
                class="role-pill"
                :class="{ active: dev.currentRolePresetId === r.id }"
                :title="r.description"
                @click="dev.applyRolePresetSelection(r.id)"
              >
                <span>{{ r.name }}</span>
                <em v-if="r.source === 'user'">自建</em>
              </button>
              <button type="button" class="qxc-btn qxc-btn-sm" @click="dev.openPresetsModal('roles')">
                + 自定义角色/规则
              </button>
            </div>
          </div>

          <div class="wc-row">
            <span class="wc-lbl">注入规则</span>
            <div class="rb-list">
              <button
                v-for="pk in dev.presets.rule_packs"
                :key="pk.id"
                type="button"
                class="rule-pill"
                :class="{ on: dev.currentRulePackIds.includes(pk.id) }"
                :title="pk.summary"
                @click="dev.toggleRulePack(pk.id)"
              >
                <span>{{ dev.currentRulePackIds.includes(pk.id) ? '✓' : '+' }}</span>
                <span>{{ pk.name }}</span>
              </button>
              <button
                v-for="rt in dev.presets.rule_templates"
                :key="rt.id"
                type="button"
                class="rule-pill custom"
                :class="{ on: dev.currentCustomRuleIds.includes(rt.id) }"
                :title="rt.description || '自定义规则模板'"
                @click="dev.toggleCustomRule(rt.id)"
              >
                <span>{{ dev.currentCustomRuleIds.includes(rt.id) ? '✓' : '+' }}</span>
                <span>{{ rt.name }}</span>
              </button>
              <button type="button" class="rb-add-link" @click="dev.openPresetsModal('preview')">
                预览完整注入 Prompt →
              </button>
            </div>
          </div>
        </div>

        <!-- 6 张高频场景卡 -->
        <div class="sc-grid">
          <button
            v-for="sc in SCENARIO_CARDS"
            :key="sc.key"
            type="button"
            class="sc-card"
            @click="launchScenario(sc)"
          >
            <div class="sc-top">
              <QxcIcon :name="sc.icon" :size="16" mount="tinted" :tone="sc.tone" />
              <span class="qxc-pill" :class="sc.tone">{{ sc.tag }}</span>
            </div>
            <b>{{ sc.title }}</b>
            <span>{{ sc.desc }}</span>
          </button>
        </div>
      </div>
    </div>

    <!-- 底部悬浮输入坞（空态与激活会话共用） -->
    <div class="dock-wrap">
      <ErrorNotice v-if="!dev.currentId && dev.error" :error="dev.error" compact class="welcome-err" />
      <div v-if="dev.currentQueue.length" class="queue-strip">
        <span>待发队列（{{ dev.currentQueue.length }} 条 · 本轮完成后自动发送）</span>
        <div class="queue-items">
          <div v-for="(q, idx) in dev.currentQueue" :key="q.id" class="q-row">
            <span>#{{ idx + 1 }} {{ q.content }}</span>
            <div class="q-acts">
              <button type="button" @click="dev.sendQueuedNow(q.id)">立即插话</button>
              <button type="button" @click="dev.popQueuedToDraft(q.id)">编辑</button>
              <button type="button" @click="dev.removeQueuedMessage(q.id)">×</button>
            </div>
          </div>
        </div>
      </div>

      <div class="input-dock">
        <textarea
          v-model="dev.draft"
          class="dock-textarea"
          rows="3"
          :placeholder="inputPlaceholder"
          @keydown.enter.exact.prevent="onSend"
        />
        <div class="dock-foot">
          <span class="dock-tip">
            {{ dev.running
              ? '运行中：Enter 立即中途插话，或点「排下一轮」'
              : `当前：${dev.currentMode === 'auto_edit' ? '直接开发（改前自动快照）' : '先出方案再动手'} · ${currentRoleName}` }}
          </span>
          <div class="dock-btns">
            <button
              type="button"
              class="qxc-btn qxc-btn-sm engine-badge"
              :disabled="dev.running"
              title="点击快速切换模型或配置私有大模型"
              @click="app.openModelSwitcher()"
            >
              <QxcIcon name="studio-cpu" :size="14" />
              <span>{{ currentEngineModel }}</span>
            </button>
            <template v-if="dev.running">
              <button type="button" class="qxc-btn qxc-btn-danger act-btn stop" @click="dev.stopSending()">
                <QxcIcon name="studio-stop" :size="15" />
                <span>停止</span>
              </button>
              <button
                type="button"
                class="qxc-btn act-btn queue-btn"
                :disabled="!dev.draft.trim()"
                @click="enqueueCurrent"
              >排下一轮</button>
              <button
                type="button"
                class="qxc-btn qxc-btn-primary act-btn send"
                :disabled="!dev.draft.trim() || dev.injecting"
                @click="onSend"
              >
                <QxcIcon name="studio-send" :size="15" />
                <span>{{ dev.injecting ? '插入中…' : '中途插话' }}</span>
              </button>
            </template>
            <button
              v-else
              type="button"
              class="qxc-btn qxc-btn-primary act-btn send"
              :disabled="!dev.draft.trim()"
              @click="onSend"
            >
              <QxcIcon name="studio-send" :size="15" />
              <span>发送</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import ChatExportMenu from '../common/ChatExportMenu.vue'
import { useAppStore } from '../../stores/app'
import { useDevStore } from '../../stores/dev'
import {
  PROSE_PURIFY_CONFIG,
  RICH_CHIP_PURIFY_CONFIG,
  buildDownloadUrl,
  exportConversationAsHtml,
  exportConversationAsMarkdown,
  exportMarkdownAsHtml,
  exportTextAsMarkdown,
  extractMessageFiles,
  handleRichContentClick,
  linkifyWorkspacePathsInHtml,
  normalizeFileRef,
  openWorkspaceFile,
  printConversationHtml,
  printDocumentHtml,
} from '../../utils/workspaceFiles'

const app = useAppStore()
const dev = useDevStore()

const md = new MarkdownIt({ html: false, linkify: true, breaks: true })
const copiedMsgId = ref(null)

function renderMd(src) {
  const rawHtml = DOMPurify.sanitize(md.render(String(src || '')), PROSE_PURIFY_CONFIG)
  return DOMPurify.sanitize(linkifyWorkspacePathsInHtml(rawHtml, 'repo'), RICH_CHIP_PURIFY_CONFIG)
}

function renderDevExportMd(src) {
  return DOMPurify.sanitize(md.render(String(src || '')), PROSE_PURIFY_CONFIG)
}

function devMessageFiles(m) {
  return extractMessageFiles(m, 'repo')
}

async function copyDevMessage(m) {
  const txt = String(m?.content || '')
  if (!txt) return
  try {
    await navigator.clipboard.writeText(txt)
    copiedMsgId.value = m.id
    setTimeout(() => {
      if (copiedMsgId.value === m.id) copiedMsgId.value = null
    }, 1800)
  } catch {
    // 忽略剪贴板权限限制
  }
}

function onExportDevMessage(m, format) {
  const raw = String(m?.content || '')
  if (!raw.trim()) return
  const h1 = raw.match(/^#{1,3}\s+(.+)$/m)?.[1]
  const title = h1 || `${dev.current?.title || '二次开发会话'}-二开回复`
  const meta = {
    kicker: '球小策 Studio · 二次开发回复导出',
    categoryLabel: `角色：${currentRoleName.value}`,
    updatedAtText: m?.created_at ? new Date(Number(m.created_at) * 1000).toLocaleString('zh-CN', { hour12: false }) : undefined,
  }
  if (format === 'md') {
    exportTextAsMarkdown(title, raw, meta)
  } else if (format === 'html') {
    exportMarkdownAsHtml(title, renderDevExportMd(raw), meta)
  } else if (format === 'pdf') {
    printDocumentHtml(title, renderDevExportMd(raw), meta)
  }
}

function onExportDevSession(format) {
  const list = dev.messages
  if (!list.length) return
  const title = dev.current?.title || '二次开发会话'
  const meta = {
    kicker: '球小策 Studio · 二次开发会话导出',
    assistantLabel: '二开助手',
    categoryLabel: `角色：${currentRoleName.value}`,
  }
  if (format === 'md') {
    exportConversationAsMarkdown(title, list, meta)
  } else if (format === 'html') {
    exportConversationAsHtml(title, list, renderDevExportMd, meta)
  } else if (format === 'pdf') {
    printConversationHtml(title, list, renderDevExportMd, meta)
  }
}

function clickableDevPath(path) {
  return normalizeFileRef(path || '', 'repo')
}

function onDevProseClick(e) {
  handleRichContentClick(e, { scope: 'repo' })
}

const msgListEl = ref(null)
const titleEditing = ref(false)
const titleDraft = ref('')
const titleInputEl = ref(null)

const currentRoleName = computed(() => {
  const r = dev.presets.role_presets.find((x) => x.id === dev.currentRolePresetId)
  return r?.name || '全栈二开架构师'
})

const currentEngineModel = computed(
  () => app.globalMetrics?.engineModel || dev.status.engine_model || '配置模型',
)

watch(
  () => app.showModelSwitcher,
  (open) => {
    if (!open) dev.refreshStatus()
  },
)

const inputPlaceholder = computed(() => {
  if (dev.running) {
    return '二开助手执行中：可直接输入补充要求（Enter 中途插话，Shift+Enter 换行）…'
  }
  return '描述你想新增、修改或定制的功能（如：在数据视图增加自定义字段趋势列）… Enter 发送，Shift+Enter 换行'
})

const SCENARIO_CARDS = [
  {
    key: 'prompt',
    tag: '零冲突',
    tone: 'emerald',
    icon: 'studio-file',
    rolePresetId: 'prompt_tuner',
    rulePackIds: ['prompt_assets', 'data_engineering'],
    title: '定制报告 Prompt / Skill',
    desc: '按关注联赛与指标结构生成高信噪比模板或个人 Skill，不覆盖内置资产。',
    prompt: '我想定制一套新的赛前分析 Prompt 模板（只保存为用户模板，不修改内置资产）。请先问我关注的联赛、核心指标偏好和输出结构要求，并结合 engine-assets/report-prompts/prematch.md 给我出一套方案。',
  },
  {
    key: 'fields',
    tag: '数据工程',
    tone: 'blue',
    icon: 'nav-stats',
    rolePresetId: 'data_plugin',
    rulePackIds: ['data_engineering', 'code_map'],
    title: '接入自有指标与清洗配方',
    desc: '设计 custom_fields 口径与 CSV/Excel 智能清洗入库方案。',
    prompt: '我想把自己的表格特征指标接入 Studio 标准数据包（custom_fields）。请先检查 server/app/services/data_cleaner_service.py 和 local_import_service.py，给出 CSV 列规范与对接方案。',
  },
  {
    key: 'plugin',
    tag: '插件扩展',
    tone: 'violet',
    icon: 'nav-tools',
    rolePresetId: 'data_plugin',
    rulePackIds: ['plugin_sdk', 'data_engineering', 'code_map'],
    title: '开发第三方数据源插件',
    desc: '用 scripts/qxc_plugin.py 脚手架接入自有 API 或本地数据库。',
    prompt: '请先查阅 ai-docs/二开任务书--插件开发-写给编码AI-20261027.md 和 scripts/qxc_plugin.py，帮我规划一个符合 qxc.datasource.v1 规范的第三方数据源插件骨架方案。',
  },
  {
    key: 'frontend',
    tag: '界面改造',
    tone: 'emerald',
    icon: 'studio-palette',
    rolePresetId: 'frontend_craft',
    rulePackIds: ['frontend_v5', 'code_map'],
    title: '改造前端页面或组件',
    desc: '在 V5 绿茵精工主题下新增看板、按钮或调整交互排版。',
    prompt: '我想改造球小策 Studio 的前端界面。请先列出 web/src/views/ 和 web/src/components/ 的核心结构，等我说明具体页面和样式需求后给出最小影响面修改方案。',
  },
  {
    key: 'backend',
    tag: '后端接口',
    tone: 'gold',
    icon: 'studio-code',
    rolePresetId: 'architect',
    rulePackIds: ['code_map', 'data_engineering'],
    title: '新增后端接口或扩展回测',
    desc: '严格遵守 QxcRoute + QxcError + ai_note 契约开发后端接口。',
    prompt: '我想新增或扩展后端功能/接口。请先说明遵循 QxcRoute + QxcError + ai_note 契约的落点位置，然后问我具体的业务输入、处理逻辑与返回字段需求。',
  },
  {
    key: 'free',
    tag: '自由二开',
    tone: 'blue',
    icon: 'insight-spark',
    rolePresetId: 'architect',
    rulePackIds: ['code_map'],
    title: '空白二开会话（自由提问）',
    desc: '直接创建会话，自由探讨代码结构、二开思路或直接动手实现。',
    prompt: '',
  },
]

watch(
  () => [dev.messages.length, dev.streamText, dev.streamReasoning, dev.running],
  async () => {
    await nextTick()
    if (msgListEl.value) {
      msgListEl.value.scrollTop = msgListEl.value.scrollHeight
    }
  },
)

function formatTime(ts) {
  if (!ts) return ''
  return new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

async function startTitleEdit() {
  titleEditing.value = true
  titleDraft.value = dev.current?.title || ''
  await nextTick()
  titleInputEl.value?.focus?.()
  titleInputEl.value?.select?.()
}

function cancelTitle() {
  titleEditing.value = false
}

async function commitTitle() {
  if (!titleEditing.value) return
  const next = titleDraft.value.trim()
  titleEditing.value = false
  if (next && dev.currentId && next !== dev.current?.title) {
    await dev.renameSession(dev.currentId, next)
  }
}

async function launchScenario(sc) {
  if (!sc.prompt) {
    try {
      await dev.createSession({
        title: '自由二次开发',
        role_preset_id: sc.rolePresetId,
        rule_pack_ids: sc.rulePackIds,
        mode: dev.currentMode,
      })
    } catch (e) {
      dev.error = e
    }
    return
  }
  await dev.startTaskFromGuide({
    title: sc.title,
    prompt: sc.prompt,
    rolePresetId: sc.rolePresetId,
    rulePackIds: sc.rulePackIds,
    mode: dev.currentMode,
  })
}

async function fillOrRunCard(sc) {
  if (!sc.prompt) return
  const ok = await dev.sendMessage(sc.prompt)
  if (!ok && dev.error && !dev.draft.trim()) {
    dev.draft = sc.prompt
  }
}

async function onSend() {
  const text = dev.draft.trim()
  if (!text) return
  dev.draft = ''
  if (dev.running) {
    const res = await dev.injectMessage(text)
    if (!res?.ok && !dev.draft.trim()) dev.draft = text
    return
  }
  const ok = await dev.sendMessage(text)
  if (!ok && dev.error && !dev.draft.trim()) {
    dev.draft = text
  }
}

function enqueueCurrent() {
  const text = dev.draft.trim()
  if (!text || !dev.currentId) return
  dev.draft = ''
  dev.enqueueMessage(text)
}

async function rollbackFromMessage(snapshotId) {
  await dev.openRecoveryModal()
  if (window.confirm(`是否立即恢复到本轮修改前的源码快照 ${snapshotId}？\n（恢复前系统会再自动保存一次当前现场）`)) {
    await dev.rollbackTo({ snapshotId })
  }
}
</script>

<style scoped>
.dev-chat {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.conv-bar {
  padding: 10px 20px 8px;
  background: rgba(255, 255, 255, 0.88);
  border-bottom: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex-shrink: 0;
  margin-top: 10px;
}

.conv-tools {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.conv-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.conv-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--ink-1);
  cursor: pointer;
}

.conv-title-input {
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--pitch-500);
  border-radius: var(--r-sm);
  font-size: 14px;
  font-weight: 600;
}

.icon-btn {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 3px;
  opacity: 0.65;
}

.icon-btn:hover {
  opacity: 1;
}

.conv-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.role-select {
  height: 30px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-1);
}

.rules-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding-top: 6px;
  border-top: 1px solid var(--hairline);
}

.rb-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
  flex-shrink: 0;
}

.rb-list {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.rule-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  font-size: 12px;
  color: var(--ink-2);
  cursor: pointer;
  transition: all 0.14s ease;
}

.rule-pill:hover:not(:disabled) {
  border-color: var(--pitch-500);
}

.rule-pill.on {
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.35);
  color: var(--pitch-800);
  font-weight: 600;
}

.rule-pill.custom.on {
  background: var(--violet-50);
  border-color: rgba(124, 58, 237, 0.32);
  color: var(--violet-600);
}

.rb-add-link {
  border: none;
  background: transparent;
  color: var(--pitch-700);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  padding: 2px 6px;
}

.unconfigured-strip {
  width: min(1080px, calc(100% - 40px));
  margin: 10px auto 0;
  padding: 9px 14px;
  border-radius: var(--r-md);
  background: var(--rose-50);
  border: 1px solid var(--rose-100);
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
  color: var(--ink-1);
}

.msg-list {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px 10px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.chat-empty-inline,
.msg-row {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto;
}

.chat-empty-inline {
  padding: 16px;
  border-radius: var(--r-lg);
  background: rgba(255, 255, 255, 0.85);
  border: 1px dashed var(--hairline-strong);
  font-size: 13px;
  color: var(--ink-2);
}

.chat-empty-inline p {
  margin: 0 0 10px;
}

.inline-chips {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.inline-chip {
  padding: 6px 12px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  font-size: 12px;
  cursor: pointer;
}

.inline-chip:hover {
  border-color: var(--pitch-500);
  background: var(--pitch-50);
}

.msg-row {
  display: flex;
}

.msg-row.user {
  justify-content: flex-end;
}

.msg-bubble {
  max-width: min(860px, 92%);
  padding: 12px 15px;
  border-radius: var(--r-lg);
  border: 1px solid var(--hairline);
  background: var(--surface);
  box-shadow: var(--qxc-shadow-sm);
}

.msg-bubble.user {
  background: linear-gradient(135deg, #ecfdf5 0%, #f4fbf8 100%);
  border-color: rgba(5, 150, 105, 0.22);
}

.msg-bubble.streaming {
  border-color: rgba(5, 150, 105, 0.36);
}

.msg-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--ink-3);
}

.msg-author {
  font-weight: 700;
  color: var(--ink-1);
}

.snap-chip {
  padding: 2px 9px;
  border-radius: var(--r-pill);
  border: 1px solid rgba(5, 150, 105, 0.3);
  background: var(--pitch-50);
  color: var(--pitch-800);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.snap-chip:hover {
  background: var(--pitch-100);
}

.msg-head-acts {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.lite-act {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline);
  background: var(--surface-tint);
  color: var(--ink-2);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all var(--qxc-motion);
}

.lite-act:hover:not(:disabled) {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.produced-files {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: var(--r-md);
  border: 1px solid rgba(5, 150, 105, 0.2);
  background: var(--surface-tint);
}

.pf-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 700;
  color: var(--pitch-800);
  margin-bottom: 8px;
}

.pf-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.pf-card {
  display: inline-flex;
  align-items: stretch;
  max-width: 100%;
  border-radius: var(--r-md);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  overflow: hidden;
  transition: all var(--qxc-motion);
}

.pf-card:hover {
  border-color: var(--pitch-500);
  box-shadow: 0 3px 10px rgba(5, 150, 105, 0.1);
}

.pf-main {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border: none;
  background: transparent;
  text-align: left;
  min-width: 0;
  cursor: pointer;
}

.pf-info {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.pf-name {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}

.pf-path {
  font-size: 11px;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}

.pf-tag {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  color: var(--pitch-700);
}

.pf-dl {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  border-left: 1px solid var(--hairline);
  color: var(--ink-2);
  background: transparent;
  transition: background var(--qxc-motion);
}

.pf-dl:hover {
  background: var(--pitch-50);
  color: var(--pitch-700);
}

.msg-reason {
  margin-bottom: 8px;
  padding: 7px 10px;
  border-radius: var(--r-sm);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  font-size: 12px;
}

.msg-reason summary {
  cursor: pointer;
  font-weight: 600;
  color: var(--ink-2);
}

.msg-reason pre {
  margin: 6px 0 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--ink-2);
}

.msg-events {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.ev-tag {
  padding: 2px 8px;
  border-radius: var(--r-pill);
  background: var(--blue-50);
  border: 1px solid rgba(37, 99, 235, 0.16);
  color: var(--blue-600);
  font-size: 11px;
  font-family: var(--font-mono);
}
.ev-tag-btn {
  cursor: pointer;
  transition: all var(--qxc-motion);
}
.ev-tag-btn:hover {
  border-color: var(--pitch-600);
  background: var(--pitch-50);
  color: var(--pitch-800);
}

.msg-user-text {
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13.5px;
  line-height: 1.6;
}

.msg-wait {
  font-size: 13px;
  color: var(--ink-2);
}

/* 空态欢迎舞台 */
.welcome-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px;
  display: flex;
  justify-content: center;
  align-items: flex-start;
}

.welcome-card {
  width: min(1080px, 100%);
  padding: 22px 24px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.wc-hero {
  display: flex;
  align-items: flex-start;
  gap: 14px;
}

.wc-hero h3 {
  margin: 3px 0 4px;
  font-size: 18px;
  font-weight: 800;
}

.wc-hero p {
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
}

.wc-config-box {
  padding: 12px 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.wc-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  flex-wrap: wrap;
}

.wc-lbl {
  width: 64px;
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
  padding-top: 4px;
}

.wc-role-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  flex: 1 1 auto;
}

.role-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 12px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}

.role-pill.active {
  border-color: var(--pitch-600);
  background: var(--pitch-50);
  color: var(--pitch-800);
}

.role-pill em {
  font-style: normal;
  font-size: 10px;
  padding: 0 5px;
  border-radius: var(--r-pill);
  background: var(--violet-50);
  color: var(--violet-600);
}

.sc-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.sc-card {
  padding: 12px 13px;
  border-radius: var(--r-md);
  border: 1px solid var(--hairline);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: transform 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease;
}

.sc-card:hover {
  transform: translateY(-1px);
  border-color: rgba(5, 150, 105, 0.35);
  box-shadow: var(--shadow-card);
}

.sc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sc-card b {
  font-size: 13.5px;
  color: var(--ink-1);
}

.sc-card span:last-child {
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.45;
}

/* 底部输入坞 */
.dock-wrap {
  padding: 8px 20px 16px;
  flex-shrink: 0;
}

.queue-strip {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto 8px;
  padding: 8px 12px;
  border-radius: var(--r-lg);
  background: var(--gold-50);
  border: 1px solid var(--gold-200);
  font-size: 12px;
  color: var(--gold-700);
}

.queue-items {
  margin-top: 4px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.q-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.q-acts {
  display: flex;
  gap: 6px;
}

.q-acts button {
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  border-radius: var(--r-sm);
  padding: 2px 7px;
  font-size: 11px;
  cursor: pointer;
}

.input-dock {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto;
  border-radius: var(--r-xl);
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-dock);
  padding: 12px 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion);
}

.input-dock:focus-within {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring), var(--shadow-dock);
}

.dock-textarea {
  width: 100%;
  border: none;
  background: transparent;
  resize: none;
  outline: none;
  padding: 2px 4px 6px;
  font-size: 14px;
  line-height: 1.65;
  min-height: 62px;
  max-height: 180px;
  color: var(--ink-1);
  font-family: var(--font-sans);
}

.dock-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--hairline);
  flex-wrap: wrap;
}

.dock-tip {
  font-size: 11.5px;
  color: var(--ink-3);
}

.dock-btns {
  display: flex;
  align-items: center;
  gap: 8px;
}

.engine-badge {
  height: 30px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  font-weight: 600;
  color: var(--ink-1);
}

.act-btn {
  height: 34px;
  padding: 0 16px;
  border-radius: var(--r-pill);
  font-size: 13px;
}

.act-btn.stop {
  background: var(--rose-50);
  border-color: rgba(225, 29, 72, 0.3);
  color: var(--rose-600);
  font-weight: 700;
}

.queue-btn {
  background: var(--surface-tint);
  border-color: var(--hairline-strong);
  color: var(--ink-1);
  font-weight: 600;
}

@media (max-width: 960px) {
  .sc-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 680px) {
  .sc-grid {
    grid-template-columns: 1fr;
  }
  .dock-wrap {
    padding: 4px 10px 10px;
  }
}
</style>
