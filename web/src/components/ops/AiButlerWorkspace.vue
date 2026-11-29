<!--
  内置 AI 管家核心工作区组件（AiButlerWorkspace.vue · V5 绿茵精工版）

  所属模块：web/src/components/ops。
  职责：
  同时驱动独立整页（/ops「AI 管家」工作区，宽屏双栏会话+编辑）与顶栏全局快捷抽屉：
  1. 对话修复：直连独立运维 dsh（可读写项目源码、读日志、改功能、跑验证），支持改前自动快照回滚、
     默认「自动修复」模式与可切换「先给方案」模式；
  2. 知识库：浏览最高优先级内置官方知识库（只读）与新建/编辑/删除本机补充知识库；
  3. 保活与引擎：展示独立零依赖应急救援台入口、源码快照一键回滚、dsh 引擎官方新版检测与沙箱防破坏性升级；
  4. 外部 AI 兜底：保留未配密钥或环境损坏时的纯离线任务书复制能力。
-->
<template>
  <div class="ops-ws" :class="[`layout-${layout}`]">
    <!-- 顶部标题与模式条 -->
    <header class="ws-head">
      <div class="ws-title-row">
        <span class="qxc-pill forest">
          <QxcIcon name="insight-spark" size="13" />
          <span>内置运维助手</span>
        </span>
        <h2>AI 管家</h2>
        <button
          type="button"
          class="ws-model-pill"
          :class="{ warn: !ops.status.engine_configured }"
          title="点击切换模型或配置大模型网关"
          @click="openModelSwitcher"
        >
          {{ ops.status.engine_configured ? currentEngineModel : '未配置密钥 · 去配置' }}
        </button>
      </div>

      <div class="ws-head-ops">
        <ChatExportMenu
          v-if="currentTab === 'chat'"
          variant="button"
          label="导出会话"
          title="导出当前运维会话为 Markdown、独立 HTML 或打印 PDF"
          :disabled="!ops.currentMessages.length || ops.sending"
          @export="onExportOpsSession"
        />
        <div class="mode-switch" title="默认直接自动修复（改前自动快照）；可切换为先给方案确认后再改">
          <button
            type="button"
            class="ms-btn"
            :class="{ active: ops.status.mode === 'auto_fix' }"
            @click="switchMode('auto_fix')"
          >自动修复</button>
          <button
            type="button"
            class="ms-btn"
            :class="{ active: ops.status.mode === 'confirm' }"
            @click="switchMode('confirm')"
          >先给方案</button>
        </div>
        <button
          v-if="layout === 'drawer'"
          type="button"
          class="qxc-btn qxc-btn-sm"
          title="在左侧「AI 管家」整页中打开"
          @click="emit('open-full-page')"
        >整页打开</button>
        <button
          v-if="layout === 'drawer'"
          type="button"
          class="ws-close"
          aria-label="关闭"
          @click="emit('close')"
        >
          <QxcIcon name="studio-close" size="16" />
        </button>
      </div>
    </header>

    <!-- 四标签导航 -->
    <nav class="ws-tabs" aria-label="AI 管家功能">
      <button
        v-for="t in TABS"
        :key="t.id"
        type="button"
        class="ws-tab"
        :class="{ active: currentTab === t.id }"
        @click="selectTab(t.id)"
      >
        <QxcIcon :name="t.icon" size="14" />
        <span>{{ t.label }}</span>
      </button>
    </nav>

    <!-- 1. 对话修复 -->
    <div v-if="currentTab === 'chat'" class="ws-panel ws-chat" :class="{ 'is-page': layout === 'page' }">
      <!-- 整页模式左侧运维会话栏 -->
      <aside v-if="layout === 'page'" class="page-sessions">
        <div class="ps-head">
          <button type="button" class="qxc-btn qxc-btn-primary new-ops-btn" @click="onNewChat">
            <QxcIcon name="studio-plus" :size="15" />
            <span>新建运维对话</span>
          </button>
          <div class="ps-search-box">
            <QxcIcon name="ui-search" :size="14" class="ps-search-ico" />
            <input v-model.trim="sessionQuery" class="ps-search-input" placeholder="搜索运维会话…" />
          </div>
        </div>
        <div class="ps-list">
          <div v-if="!filteredSessions.length" class="ps-empty">
            {{ sessionQuery ? `没有匹配「${sessionQuery}」的会话` : '暂无历史运维会话' }}
          </div>
          <div
            v-for="s in filteredSessions"
            :key="s.id"
            class="ps-item"
            :class="{ active: ops.currentSessionId === s.id }"
            @click="ops.selectSession(s.id)"
          >
            <div class="ps-main">
              <b class="ps-title">{{ s.title }}</b>
              <span class="ps-meta">{{ s.message_count }} 条 · {{ s.mode === 'confirm' ? '先给方案' : '自动修复' }}</span>
            </div>
            <button
              type="button"
              class="ps-del"
              title="删除该会话"
              @click.stop="removeOneSession(s.id)"
            >
              <QxcIcon name="studio-trash" size="13" />
            </button>
          </div>
        </div>
      </aside>

      <!-- 对话主区 -->
      <div class="chat-main">
        <div v-if="layout === 'drawer'" class="chat-bar">
          <select v-model="selectedSid" class="chat-select" aria-label="切换运维对话" @change="onSelectSession">
            <option value="" disabled>选择或新建排障对话…</option>
            <option v-for="s in ops.sessions" :key="s.id" :value="s.id">
              {{ s.title }}（{{ s.message_count }}条）
            </option>
          </select>
          <button type="button" class="qxc-btn qxc-btn-sm" @click="onNewChat">
            <QxcIcon name="studio-plus" size="13" />
            <span>新对话</span>
          </button>
          <button
            v-if="ops.currentSessionId"
            type="button"
            class="qxc-btn qxc-btn-sm"
            title="删除当前排障对话"
            @click="onDeleteChat"
          >
            <QxcIcon name="studio-trash" size="13" />
          </button>
        </div>

        <!-- 移动端/窄屏下的会话条（page 模式在 <=900px 时显示紧凑切换） -->
        <div v-else class="chat-bar page-mobile-bar">
          <select v-model="selectedSid" class="chat-select" aria-label="切换运维对话" @change="onSelectSession">
            <option value="" disabled>选择或新建排障对话…</option>
            <option v-for="s in ops.sessions" :key="s.id" :value="s.id">
              {{ s.title }}（{{ s.message_count }}条）
            </option>
          </select>
          <button type="button" class="qxc-btn qxc-btn-sm" @click="onNewChat">
            <QxcIcon name="studio-plus" size="13" />
            <span>新对话</span>
          </button>
        </div>

        <!-- 未配大模型引导条 -->
        <div v-if="!ops.status.engine_configured" class="unconfigured-card">
          <QxcIcon name="studio-alert" size="18" mount="tinted" tone="rose" />
          <div class="uc-body">
            <b>尚未配置有效的大模型接入密钥</b>
            <p>只要配好大模型密钥，AI 管家就能在本机直接读代码、看日志并自动修好故障；没配好前可先用外部 AI 协助。</p>
            <div class="uc-ops">
              <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="openLlmSetup">立即配置大模型</button>
              <button type="button" class="qxc-btn qxc-btn-sm" @click="selectTab('external')">切换外部 AI 兜底</button>
            </div>
          </div>
        </div>

        <!-- 消息列表 -->
        <div ref="msgBox" class="msg-list">
          <div v-if="!ops.currentMessages.length && !ops.sending" class="chat-empty">
            <QxcIcon name="studio-chat" size="26" mount="porcelain" />
            <h4>随时告诉我遇到了什么问题或想改哪里</h4>
            <p>每次运行都会优先检索高优先级内置知识库，并在改代码前自动备份快照，支持随时回滚。</p>
            <div class="quick-prompts">
              <button
                v-for="qp in QUICK_PROMPTS"
                :key="qp"
                type="button"
                class="qp-chip"
                @click="sendQuick(qp)"
              >{{ qp }}</button>
            </div>
          </div>

          <article
            v-for="m in ops.currentMessages"
            :key="m.id"
            class="msg-item"
            :class="m.role"
          >
            <div class="msg-meta">
              <div class="msg-meta-left">
                <span>{{ m.role === 'user' ? '我' : 'AI 管家' }}</span>
                <button
                  v-if="m.snapshot_id"
                  type="button"
                  class="snap-badge"
                  title="回滚到本次修改前的代码快照"
                  @click="rollbackSnap(m.snapshot_id)"
                >改前快照：{{ m.snapshot_id }} · 点此回滚</button>
              </div>
              <div v-if="m.role === 'assistant'" class="msg-meta-acts">
                <button
                  type="button"
                  class="lite-act"
                  :title="copiedMsgId === m.id ? '已复制到剪贴板' : '复制回复正文'"
                  @click="copyOpsMessage(m)"
                >
                  <QxcIcon :name="copiedMsgId === m.id ? 'result-hit' : 'social-copy'" :size="13" />
                  <span>{{ copiedMsgId === m.id ? '已复制' : '复制' }}</span>
                </button>
                <ChatExportMenu
                  variant="lite"
                  label="导出"
                  title="导出本条回复为 Markdown、HTML 或打印 PDF"
                  @export="(fmt) => onExportOpsMessage(m, fmt)"
                />
              </div>
            </div>

            <details v-if="m.reasoning" class="msg-reason">
              <summary>思考过程</summary>
              <pre>{{ m.reasoning }}</pre>
            </details>

            <div v-if="m.events?.length" class="msg-tools">
              <template v-for="(ev, idx) in m.events" :key="idx">
                <button
                  v-if="clickableOpsPath(ev.data?.path)"
                  type="button"
                  class="tool-tag tool-tag-btn"
                  :title="`点击预览文件：${clickableOpsPath(ev.data?.path)}`"
                  @click="openWorkspaceFile(clickableOpsPath(ev.data?.path), { scope: 'repo' })"
                >
                  {{ ev.data?.name || '工具' }} · {{ ev.data.path }}
                </button>
                <span v-else class="tool-tag">
                  {{ ev.data?.name || '工具' }}{{ ev.data?.path ? ` · ${ev.data.path}` : '' }}
                </span>
              </template>
            </div>

            <div class="msg-content" v-html="renderOpsContent(m.content)" @click="onOpsMsgClick"></div>

            <!-- 本轮产出与关联文件卡片条 -->
            <div v-if="m.role === 'assistant' && opsMessageFiles(m).length" class="produced-files">
              <div class="pf-head">
                <QxcIcon name="studio-folder" :size="13" />
                <span>本轮产出与关联文件（{{ opsMessageFiles(m).length }}）</span>
              </div>
              <div class="pf-list">
                <div v-for="f in opsMessageFiles(m)" :key="f.path" class="pf-card">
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
          </article>

          <!-- 实时流式块 -->
          <article v-if="ops.sending" class="msg-item assistant streaming">
            <div class="msg-meta">
              <span>AI 管家正在处理…</span>
              <span v-if="ops.streamState.snapshotId" class="snap-badge">已备份快照 {{ ops.streamState.snapshotId }}</span>
            </div>
            <details v-if="ops.streamState.reasoning" class="msg-reason" open>
              <summary>实时思考中</summary>
              <pre>{{ ops.streamState.reasoning }}</pre>
            </details>
            <div v-if="ops.streamState.tools.length" class="msg-tools">
              <template v-for="(t, i) in ops.streamState.tools" :key="i">
                <button
                  v-if="clickableOpsPath(t.path)"
                  type="button"
                  class="tool-tag tool-tag-btn"
                  :title="`点击预览文件：${clickableOpsPath(t.path)}`"
                  @click="openWorkspaceFile(clickableOpsPath(t.path), { scope: 'repo' })"
                >
                  {{ t.name }} · {{ t.path }}
                </button>
                <span v-else class="tool-tag">
                  {{ t.name }}{{ t.path ? ` · ${t.path}` : '' }}
                </span>
              </template>
            </div>
            <div class="msg-content" v-html="renderOpsContent(ops.streamState.text || '正在先检索知识库并分析本机状态…')" @click="onOpsMsgClick"></div>
          </article>

          <ErrorNotice v-if="ops.lastError" :error="ops.lastError" compact :hide-butler="true" />
        </div>

        <!-- 底部输入区（V5 悬浮输入坞） -->
        <div class="ops-dock-wrap">
          <div class="chat-input-box">
            <textarea
              v-model="draft"
              rows="3"
              placeholder="描述遇到的问题、粘贴报错、或告诉 AI 管家想修改的页面/功能（回车发送，Shift+回车换行）…"
              @keydown.enter.exact.prevent="onSend"
            />
            <div class="ci-actions">
              <span class="ci-tip">{{ ops.status.mode === 'auto_fix' ? '自动修复模式（改前自动快照）' : '先给方案模式（仅只读诊断）' }}</span>
              <div class="ci-btns">
                <button
                  type="button"
                  class="qxc-btn qxc-btn-sm engine-badge"
                  :disabled="ops.sending"
                  title="点击快速切换模型或配置私有大模型"
                  @click="openModelSwitcher"
                >
                  <QxcIcon name="studio-cpu" :size="14" />
                  <span>{{ currentEngineModel }}</span>
                </button>
                <button v-if="ops.sending" type="button" class="qxc-btn qxc-btn-sm warn-btn act-btn" @click="ops.stopSending()">
                  <QxcIcon name="studio-stop" size="14" />
                  <span>停止</span>
                </button>
                <button v-else type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm act-btn" :disabled="!draft.trim()" @click="onSend">
                  <QxcIcon name="studio-send" size="14" />
                  <span>发送</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 2. 高优先级知识库 -->
    <div v-else-if="currentTab === 'kb'" class="ws-panel ws-kb">
      <div class="kb-toolbar">
        <input v-model="kbQuery" type="search" class="kb-search" placeholder="搜索知识库关键词（如 400、模型、回滚、导入）…" @input="loadKb" />
        <button type="button" class="qxc-btn qxc-btn-sm" :disabled="kbSyncing" @click="syncRemoteKb">
          <QxcIcon name="ui-refresh" size="13" />
          <span>{{ kbSyncing ? '同步中…' : '同步云端知识库' }}</span>
        </button>
        <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="startNewUserKb">
          <QxcIcon name="studio-plus" size="13" />
          <span>新增本机条目</span>
        </button>
      </div>
      <div class="kb-sync-bar">
        <span class="kb-tip">
          优先级：<b>本机补充</b> &gt; <b>云端签名热更</b>（{{ kbDocs.remote_meta?.kb_version ? `v${kbDocs.remote_meta.kb_version}` : '暂无云端包' }} · {{ kbDocs.remote.length }} 篇） &gt; <b>随包内置</b>（{{ kbDocs.official.length }} 篇）。
        </span>
        <label class="kb-auto-toggle" title="关闭后后台不再自动拉取云端公告与知识库">
          <input type="checkbox" :checked="remoteAutoSync" @change="toggleRemoteAutoSync($event.target.checked)" />
          <span>自动同步云端</span>
        </label>
      </div>
      <p v-if="kbSyncMsg" class="kb-sync-msg">{{ kbSyncMsg }}</p>

      <div class="kb-split">
        <div class="kb-list">
          <div class="kb-group-title">1. 本机补充知识库（可编辑 · 最高优先）</div>
          <p v-if="!kbDocs.user.length" class="kb-group-empty">暂无本机补充条目，可点上方「新建条目」添加。</p>
          <button
            v-for="doc in kbDocs.user"
            :key="`u-${doc.name}`"
            type="button"
            class="kb-item"
            :class="{ active: activeKb?.scope === 'user' && activeKb?.name === doc.name }"
            @click="openKbDoc('user', doc.name)"
          >
            <b>{{ doc.title }}</b>
            <span>{{ doc.name }}</span>
          </button>

          <div class="kb-group-title">2. 云端热更官方知识库（Ed25519 验签 · 只读）</div>
          <p v-if="!kbDocs.remote.length" class="kb-group-empty">暂无云端热更条目，已由内置知识库兜底；点右上角「同步云端知识库」获取最新方案。</p>
          <button
            v-for="doc in kbDocs.remote"
            :key="`r-${doc.name}`"
            type="button"
            class="kb-item"
            :class="{ active: activeKb?.scope === 'remote' && activeKb?.name === doc.name }"
            @click="openKbDoc('remote', doc.name)"
          >
            <b>{{ doc.title }}</b>
            <span>{{ doc.name }}</span>
          </button>

          <div class="kb-group-title">3. 随包内置知识库（只读兜底）</div>
          <button
            v-for="doc in kbDocs.official"
            :key="`o-${doc.name}`"
            type="button"
            class="kb-item"
            :class="{ active: activeKb?.scope === 'official' && activeKb?.name === doc.name }"
            @click="openKbDoc('official', doc.name)"
          >
            <b>{{ doc.title }}</b>
            <span>{{ doc.name }}</span>
          </button>
        </div>

        <div class="kb-editor">
          <template v-if="kbEditingNew || activeKb">
            <div class="ke-head">
              <input
                v-if="kbEditingNew"
                v-model="kbEditName"
                type="text"
                class="ke-name-input"
                placeholder="输入文件名，如 01-我的常见排障.md"
              />
              <b v-else>{{ activeKb.title }}（{{ activeKb.readonly ? '只读' : '可编辑' }}）</b>
              <div class="ke-ops">
                <button v-if="!kbEditingNew && activeKb && !activeKb.readonly" type="button" class="qxc-btn qxc-btn-sm warn-btn" @click="removeUserKb">删除</button>
                <button v-if="kbEditingNew || (activeKb && !activeKb.readonly)" type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="saveUserKb">保存条目</button>
              </div>
            </div>
            <textarea
              v-model="kbEditContent"
              class="ke-textarea"
              :readonly="!kbEditingNew && activeKb?.readonly"
              placeholder="编写 Markdown 格式的问题症状与标准解法…"
            />
          </template>
          <div v-else class="ke-empty">点击左侧知识库条目查看内容，或点击右上角「新增本机条目」记录你自己的专属排查经验。</div>
        </div>
      </div>
    </div>

    <!-- 3. 保活与引擎 -->
    <div v-else-if="currentTab === 'keepalive'" class="ws-panel ws-keepalive">
      <section class="ka-card">
        <div class="ka-head">
          <div>
            <h4>独立保活应急救援台</h4>
            <p>独立于主业务与前端构建运行，哪怕主程序被改崩打不开，只要大模型密钥有效仍能随时救活。</p>
          </div>
          <a :href="safeRescueUrl" target="_blank" rel="noopener noreferrer" class="qxc-btn qxc-btn-primary qxc-btn-sm">打开救援台</a>
        </div>
        <div class="ka-meta">固定访问地址：{{ safeRescueUrl }}（由启动器自动托管）</div>
      </section>

      <section class="ka-card">
        <div class="ka-head">
          <div>
            <h4>引擎版本与防破坏性更新门禁</h4>
            <p>{{ dshState.policy || '平时钉死稳定版；新版本先在隔离沙箱通过兼容门禁才允许升级，不通过自动拦截。' }}</p>
          </div>
          <button type="button" class="qxc-btn qxc-btn-sm" :disabled="dshBusy" @click="checkDshLatest">
            <QxcIcon name="ui-refresh" size="13" />
            <span>检测新版</span>
          </button>
        </div>
        <div class="dsh-stats">
          <span>当前已装：<b>{{ dshState.installed_sdk || '未知' }}</b></span>
          <span>钉死稳定版：<b>{{ dshState.pinned_sdk || '未知' }}</b></span>
          <span>官方最新：<b>{{ dshState.latest_version || (dshState.pypi_offline ? '离线未取' : '点击检测') }}</b></span>
        </div>
        <div class="ka-ops">
          <button type="button" class="qxc-btn qxc-btn-sm" :disabled="dshBusy" @click="runDshUpgrade(true)">沙箱预检兼容</button>
          <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" :disabled="dshBusy" @click="runDshUpgrade(false)">安全升级新版</button>
          <button type="button" class="qxc-btn qxc-btn-sm warn-btn" :disabled="dshBusy" @click="runDshRollback">恢复钉死稳定版</button>
        </div>
        <p v-if="dshMsg" class="dsh-msg" :class="{ blocked: dshBlocked }">{{ dshMsg }}</p>
      </section>

      <section class="ka-card">
        <div class="ka-head">
          <div>
            <h4>源码恢复快照（{{ snapshots.length }} 份）</h4>
            <p>仅覆盖受控源码，永远不触碰本地密钥文件与用户业务数据库。</p>
          </div>
          <button type="button" class="qxc-btn qxc-btn-sm" @click="createManualSnap">立即打快照</button>
        </div>
        <div class="snap-table">
          <div v-if="!snapshots.length" class="ka-meta">暂无快照记录</div>
          <div v-for="s in snapshots" :key="s.id" class="snap-row">
            <div>
              <b>{{ s.id }}</b>
              <span class="snap-desc">{{ fmtTs(s.created_at) }} · {{ s.reason }}（{{ s.file_count }} 文件）</span>
            </div>
            <button type="button" class="qxc-btn qxc-btn-sm" @click="rollbackSnap(s.id)">回滚到此</button>
          </div>
        </div>
      </section>
    </div>

    <!-- 4. 外部 AI 兜底 -->
    <div v-else class="ws-panel ws-external">
      <div class="ext-tip">当本机尚未配置大模型密钥、或运行环境本身已无法启动时，可直接复制下方自包含任务书交给外部 AI 处理。</div>
      <AiHelperInline :initial-tab="ops.externalTab" />
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import AiHelperInline from '../common/AiHelperInline.vue'
import ChatExportMenu from '../common/ChatExportMenu.vue'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import { useOpsStore } from '../../stores/ops'
import { sanitizeHttpUrl } from '../../utils/safeUrl'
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

const props = defineProps({
  layout: { type: String, default: 'page' }, // page | drawer
  tab: { type: String, default: '' },
})

const emit = defineEmits(['close', 'open-full-page', 'tab-change'])

const app = useAppStore()
const ops = useOpsStore()
const currentEngineModel = computed(
  () => app.globalMetrics?.engineModel || ops.status.engine_model || '配置模型',
)
const safeRescueUrl = computed(() => sanitizeHttpUrl(ops.status?.rescue_url) || 'http://127.0.0.1:8629')

function openModelSwitcher() {
  app.openModelSwitcher()
}

function clickableOpsPath(path) {
  return normalizeFileRef(path || '', 'repo')
}

function renderOpsContent(raw) {
  const escaped = String(raw || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
  return DOMPurify.sanitize(linkifyWorkspacePathsInHtml(escaped, 'repo'), RICH_CHIP_PURIFY_CONFIG)
}

function onOpsMsgClick(e) {
  handleRichContentClick(e, { scope: 'repo' })
}

const opsExportMd = new MarkdownIt({ html: false, linkify: true, breaks: true })
const copiedMsgId = ref(null)

const currentOpsSessionTitle = computed(() => (
  ops.sessions.find((s) => s.id === ops.currentSessionId)?.title || 'AI 管家排障会话'
))

function renderOpsExportMd(src) {
  return DOMPurify.sanitize(opsExportMd.render(String(src || '')), PROSE_PURIFY_CONFIG)
}

function opsMessageFiles(m) {
  return extractMessageFiles(m, 'repo')
}

async function copyOpsMessage(m) {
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

function onExportOpsMessage(m, format) {
  const raw = String(m?.content || '')
  if (!raw.trim()) return
  const h1 = raw.match(/^#{1,3}\s+(.+)$/m)?.[1]
  const title = h1 || `${currentOpsSessionTitle.value}-AI管家回复`
  const meta = {
    kicker: '球小策 Studio · AI 管家回复导出',
    categoryLabel: 'AI 管家诊断与修复',
    updatedAtText: m?.created_at ? new Date(Number(m.created_at) * 1000).toLocaleString('zh-CN', { hour12: false }) : undefined,
  }
  if (format === 'md') {
    exportTextAsMarkdown(title, raw, meta)
  } else if (format === 'html') {
    exportMarkdownAsHtml(title, renderOpsExportMd(raw), meta)
  } else if (format === 'pdf') {
    printDocumentHtml(title, renderOpsExportMd(raw), meta)
  }
}

function onExportOpsSession(format) {
  const list = ops.currentMessages
  if (!list.length) return
  const title = currentOpsSessionTitle.value
  const meta = {
    kicker: '球小策 Studio · AI 管家会话导出',
    assistantLabel: 'AI 管家',
    categoryLabel: 'AI 管家排障记录',
  }
  if (format === 'md') {
    exportConversationAsMarkdown(title, list, meta)
  } else if (format === 'html') {
    exportConversationAsHtml(title, list, renderOpsExportMd, meta)
  } else if (format === 'pdf') {
    printConversationHtml(title, list, renderOpsExportMd, meta)
  }
}

watch(
  () => app.showModelSwitcher,
  (open) => {
    if (!open) ops.refreshStatus()
  },
)

const TABS = [
  { id: 'chat', label: '对话修复', icon: 'studio-chat' },
  { id: 'kb', label: '知识库', icon: 'studio-book' },
  { id: 'keepalive', label: '保活与引擎', icon: 'social-open-audit' },
  { id: 'external', label: '外部 AI 兜底', icon: 'social-copy' },
]

const QUICK_PROMPTS = [
  '做一次全面健康自检，看看当前还有哪些隐患',
  '模型调用报 400 / 超时，按知识库帮我排查下原因',
  '帮我看看最近的后端日志有没有报错',
]

const currentTab = computed(() => {
  if (props.layout === 'page' && props.tab && TABS.some((t) => t.id === props.tab)) {
    return props.tab
  }
  return ops.activeTab || 'chat'
})

const selectedSid = ref('')
const sessionQuery = ref('')
const draft = ref('')
const msgBox = ref(null)

const filteredSessions = computed(() => {
  const kw = sessionQuery.value.trim().toLowerCase()
  if (!kw) return ops.sessions
  return ops.sessions.filter((s) => (s.title || '').toLowerCase().includes(kw))
})

const kbQuery = ref('')
const kbDocs = ref({ official: [], remote: [], user: [], remote_meta: {} })
const activeKb = ref(null)
const kbEditingNew = ref(false)
const kbEditName = ref('')
const kbEditContent = ref('')
const kbSyncing = ref(false)
const kbSyncMsg = ref('')
const remoteAutoSync = ref(true)

const snapshots = ref([])
const dshState = ref({})
const dshBusy = ref(false)
const dshMsg = ref('')
const dshBlocked = ref(false)

watch(() => ops.currentSessionId, (v) => { selectedSid.value = v || '' }, { immediate: true })
watch(currentTab, (tab) => {
  if (tab === 'kb') loadKb()
  if (tab === 'keepalive') loadKeepalive()
}, { immediate: true })
watch(() => [ops.currentMessages.length, ops.streamState.text, ops.streamState.reasoning], async () => {
  await nextTick()
  if (msgBox.value) msgBox.value.scrollTop = msgBox.value.scrollHeight
})

function selectTab(tabId) {
  ops.activeTab = tabId
  emit('tab-change', tabId)
  if (tabId === 'kb') loadKb()
  if (tabId === 'keepalive') loadKeepalive()
}

async function switchMode(mode) {
  await ops.setMode(mode)
}

async function onSelectSession() {
  if (selectedSid.value) await ops.selectSession(selectedSid.value)
}

async function onNewChat() {
  await ops.createNewSession('新建排障对话')
}

async function onDeleteChat() {
  if (!ops.currentSessionId) return
  if (window.confirm('确定删除当前排障对话记录吗？（不会改动代码）')) {
    await ops.removeSession(ops.currentSessionId)
  }
}

async function removeOneSession(sid) {
  if (window.confirm('确定删除这条排障对话记录吗？（不会改动代码）')) {
    await ops.removeSession(sid)
  }
}

async function onSend() {
  const txt = draft.value.trim()
  if (!txt || ops.sending) return
  draft.value = ''
  const ok = await ops.sendMessage(txt)
  if (!ok && ops.lastError && !draft.value.trim()) {
    draft.value = txt
  }
}

function sendQuick(text) {
  draft.value = text
  onSend()
}

function openLlmSetup() {
  if (props.layout === 'drawer') emit('close')
  window.dispatchEvent(new CustomEvent('qxc:open-llm-onboarding'))
}

async function loadKb() {
  try {
    const [data, rc] = await Promise.all([
      api.get('/api/ops/kb', kbQuery.value ? { query: { q: kbQuery.value } } : undefined),
      api.get('/api/system/remote-config').catch(() => null),
    ])
    kbDocs.value = {
      official: data?.official || [],
      remote: data?.remote || [],
      user: data?.user || [],
      remote_meta: data?.remote_meta || {},
    }
    if (rc && typeof rc.auto_sync_enabled === 'boolean') {
      remoteAutoSync.value = rc.auto_sync_enabled
    }
    if (!activeKb.value && !kbEditingNew.value) {
      const first = kbDocs.value.user[0] || kbDocs.value.remote[0] || kbDocs.value.official[0]
      if (first) await openKbDoc(first.scope, first.name)
    }
  } catch {
    kbDocs.value = { official: [], remote: [], user: [], remote_meta: {} }
  }
}

async function syncRemoteKb() {
  kbSyncing.value = true
  kbSyncMsg.value = ''
  try {
    const res = await api.post('/api/ops/kb/sync', {})
    const sync = res?.sync || {}
    if (sync.ok) {
      kbSyncMsg.value = `云端知识库已更新至 v${sync.meta?.kb_version || 0}（共 ${sync.meta?.file_count || 0} 篇，Ed25519 验签通过）。`
    } else {
      kbSyncMsg.value = `未能从云端更新（保留本地现有版本）：${sync.error || '离线'}`
    }
    await loadKb()
    await ops.refreshStatus()
  } catch (err) {
    kbSyncMsg.value = err?.msg || '同步云端知识库失败'
  } finally {
    kbSyncing.value = false
  }
}

async function toggleRemoteAutoSync(checked) {
  remoteAutoSync.value = !!checked
  try {
    await api.put('/api/system/remote-config/settings', { auto_sync_enabled: !!checked })
    window.dispatchEvent(new CustomEvent('qxc:privacy-changed'))
  } catch {
    await loadKb()
  }
}

async function openKbDoc(scope, name) {
  kbEditingNew.value = false
  try {
    const data = await api.get(`/api/ops/kb/${scope}/${encodeURIComponent(name)}`)
    activeKb.value = data
    kbEditName.value = data.name
    kbEditContent.value = data.content || ''
  } catch (err) {
    kbSyncMsg.value = err?.msg || '读取知识库条目失败'
  }
}

function startNewUserKb() {
  kbEditingNew.value = true
  activeKb.value = null
  kbEditName.value = ''
  kbEditContent.value = '# 新排障经验标题\n\n## 常见现象\n- \n\n## 标准处置步骤\n1. \n'
}

async function saveUserKb() {
  const name = kbEditingNew.value ? kbEditName.value.trim() : activeKb.value?.name
  if (!name || !kbEditContent.value.trim()) return
  try {
    const saved = await api.post('/api/ops/kb/user', { name, content: kbEditContent.value })
    kbEditingNew.value = false
    await loadKb()
    await openKbDoc('user', saved.name)
  } catch (err) {
    kbSyncMsg.value = err?.msg || '保存知识库条目失败'
  }
}

async function removeUserKb() {
  if (!activeKb.value || activeKb.value.readonly) return
  if (!window.confirm(`确认删除本机知识库条目「${activeKb.value.name}」？`)) return
  try {
    await api.del(`/api/ops/kb/user/${encodeURIComponent(activeKb.value.name)}`)
    activeKb.value = null
    kbEditContent.value = ''
    await loadKb()
  } catch (err) {
    kbSyncMsg.value = err?.msg || '删除知识库条目失败'
  }
}

async function loadKeepalive() {
  const [snaps, dsh] = await Promise.all([
    api.get('/api/ops/snapshots').catch(() => []),
    api.get('/api/ops/dsh-version').catch(() => ({})),
  ])
  snapshots.value = Array.isArray(snaps) ? snaps : []
  dshState.value = dsh || {}
}

async function createManualSnap() {
  try {
    await api.post('/api/ops/snapshots', { reason: '用户手动备份快照' })
    await loadKeepalive()
  } catch (err) {
    ops.lastError = err
  }
}

async function rollbackSnap(snapshotId) {
  if (!window.confirm(`确认将受控源码回滚到快照 ${snapshotId} 吗？`)) return
  try {
    const res = await api.post(`/api/ops/snapshots/${encodeURIComponent(snapshotId)}/rollback`, {})
    window.alert(`已恢复 ${res.restored_files} 个文件、清理 ${res.deleted_files} 个新增文件。`)
    await loadKeepalive()
  } catch (err) {
    ops.lastError = err
  }
}

async function checkDshLatest() {
  dshBusy.value = true
  dshMsg.value = ''
  try {
    dshState.value = await api.get('/api/ops/dsh-version', { query: { check_pypi: true, force: true } })
  } catch (err) {
    dshBlocked.value = true
    dshMsg.value = err?.msg || '检测引擎新版失败'
  } finally {
    dshBusy.value = false
  }
}

async function runDshUpgrade(dryRun) {
  dshBusy.value = true
  dshMsg.value = dryRun ? '正在独立沙箱运行兼容门禁检查…' : '正在先过沙箱门禁再安全升级…'
  dshBlocked.value = false
  try {
    const res = await api.post('/api/ops/dsh-upgrade', { dry_run: dryRun })
    dshBlocked.value = !!res.blocked
    const gateErrs = (res.gate?.errors || []).join('；')
    dshMsg.value = gateErrs ? `${res.message}（详情：${gateErrs}）` : (res.message || '执行完成')
    await loadKeepalive()
  } catch (err) {
    dshBlocked.value = true
    dshMsg.value = err?.msg || '检测或升级失败'
  } finally {
    dshBusy.value = false
  }
}

async function runDshRollback() {
  if (!window.confirm('确认把 dsh 恢复为 requirements.txt 钉死的稳定版本？')) return
  dshBusy.value = true
  dshBlocked.value = false
  try {
    const res = await api.post('/api/ops/dsh-rollback', {})
    dshMsg.value = res.message || '已恢复钉死稳定版本'
    await loadKeepalive()
  } catch (err) {
    dshBlocked.value = true
    dshMsg.value = err?.msg || '恢复稳定版本失败'
  } finally {
    dshBusy.value = false
  }
}

function fmtTs(ts) {
  if (!ts) return '-'
  return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false })
}

onMounted(() => {
  ops.refreshStatus()
  ops.loadSessions()
})
</script>

<style scoped>
.ops-ws {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: transparent;
}
.ops-ws.layout-drawer {
  background: linear-gradient(180deg, #ffffff 0%, #f7faf8 100%);
}
.ws-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 20px;
  border-bottom: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.88);
  flex-wrap: wrap;
}
.ws-title-row { display: flex; align-items: center; gap: 9px; }
.ws-title-row h2 { margin: 0; font-size: 16px; color: var(--ink-1); }
.ws-model-pill {
  font-size: 11.5px;
  padding: 2px 9px;
  border-radius: var(--r-pill);
  background: var(--pitch-50, #ecfdf5);
  color: var(--pitch-700, #047857);
  border: 1px solid rgba(5, 150, 105, 0.22);
  font-weight: 600;
  cursor: pointer;
}
.ws-model-pill:hover { filter: brightness(0.97); }
.ws-model-pill.warn { background: #fff1f2; color: #be123c; border-color: rgba(225, 29, 72, 0.22); }
.ci-btns { display: flex; align-items: center; gap: 8px; }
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
.ws-head-ops { display: flex; align-items: center; gap: 8px; }
.mode-switch {
  display: inline-flex;
  background: rgba(11, 22, 35, 0.05);
  border-radius: var(--r-pill);
  padding: 2px;
}
.ms-btn {
  border: 0;
  background: transparent;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
  border-radius: var(--r-pill);
  cursor: pointer;
}
.ms-btn.active { background: #ffffff; color: var(--pitch-700, #047857); box-shadow: 0 1px 3px rgba(11, 22, 35, 0.1); }
.ws-close {
  width: 30px; height: 30px;
  border-radius: 50%;
  border: 1px solid var(--hairline);
  background: #fff;
  cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center;
}
.ws-tabs {
  display: flex;
  gap: 6px;
  padding: 10px 18px;
  border-bottom: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.88);
  overflow-x: auto;
  flex-shrink: 0;
}
.ws-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 13px;
  border-radius: var(--r-pill);
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-2);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.ws-tab.active {
  background: var(--pitch-50, #ecfdf5);
  border-color: rgba(5, 150, 105, 0.25);
  color: var(--pitch-700, #047857);
}
.ws-panel {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 14px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ws-chat { overflow: hidden; padding: 0; }
.ws-chat.is-page { display: grid; grid-template-columns: 256px 1fr; gap: 0; }
.page-sessions {
  border-right: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.62);
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.ps-head {
  padding: 14px 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  border-bottom: 1px solid var(--hairline);
}
.new-ops-btn { width: 100%; justify-content: center; height: 38px; }
.ps-search-box {
  position: relative;
  display: flex;
  align-items: center;
}
.ps-search-ico {
  position: absolute;
  left: 10px;
  pointer-events: none;
}
.ps-search-input {
  width: 100%;
  height: 34px;
  padding: 0 12px 0 32px;
  border: 1px solid var(--hairline);
  border-radius: var(--r-pill);
  background: var(--surface);
  font-size: 12.5px;
  color: var(--ink-1);
  outline: none;
}
.ps-search-input:focus {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}
.ps-list { flex: 1; overflow: auto; padding: 8px; display: flex; flex-direction: column; gap: 4px; }
.ps-empty { padding: 20px 8px; text-align: center; font-size: 12.5px; color: var(--ink-3); }
.ps-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 10px;
  border-radius: var(--r-md);
  border: 1px solid transparent;
  cursor: pointer;
  background: transparent;
}
.ps-item:hover { background: rgba(255, 255, 255, 0.9); border-color: var(--hairline); }
.ps-item.active { background: #ecfdf5; border-color: rgba(5, 150, 105, 0.26); }
.ps-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.ps-title { font-size: 13px; color: var(--ink-1); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ps-meta { font-size: 11px; color: var(--ink-3); }
.ps-del {
  border: 0;
  background: transparent;
  cursor: pointer;
  padding: 4px;
  opacity: 0.65;
  border-radius: 6px;
}
.ps-del:hover { opacity: 1; background: #fff1f2; }
.chat-main {
  flex: 1;
  min-width: 0;
  min-height: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}
.layout-drawer .chat-bar,
.layout-drawer .unconfigured-card {
  margin: 10px 14px 0;
}
.layout-page .chat-bar,
.layout-page .unconfigured-card {
  width: min(1080px, calc(100% - 40px));
  margin: 12px auto 0;
}
.page-mobile-bar { display: none; }
@media (max-width: 900px) {
  .ws-chat.is-page { grid-template-columns: 1fr; }
  .page-sessions { display: none; }
  .page-mobile-bar { display: flex; }
}
.chat-bar { display: flex; gap: 8px; align-items: center; }
.chat-select {
  flex: 1;
  height: 32px;
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
  padding: 0 10px;
  font-size: 12.5px;
  background: #fff;
}
.unconfigured-card {
  display: flex;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--r-lg);
  background: #fff1f2;
  border: 1px solid rgba(225, 29, 72, 0.2);
}
.uc-body p { margin: 4px 0 8px; font-size: 12.5px; color: var(--ink-2); }
.uc-ops { display: flex; gap: 8px; flex-wrap: wrap; }
.msg-list {
  flex: 1;
  min-height: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px 20px 10px;
}
.layout-page .msg-item,
.layout-page .chat-empty {
  width: 100%;
  max-width: 1080px;
  margin-left: auto;
  margin-right: auto;
}
.layout-drawer .msg-list {
  padding: 12px 14px 8px;
}
.chat-empty { margin: auto; text-align: center; padding: 28px 18px; color: var(--ink-2); }
.chat-empty h4 { margin: 10px 0 6px; color: var(--ink-1); }
.chat-empty p { margin: 0 0 14px; font-size: 12.5px; }
.quick-prompts { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; }
.qp-chip {
  border: 1px solid rgba(5, 150, 105, 0.24);
  background: #fff;
  color: var(--pitch-700, #047857);
  border-radius: var(--r-pill);
  padding: 6px 12px;
  font-size: 12px;
  cursor: pointer;
}
.msg-item {
  border-radius: var(--r-lg);
  padding: 10px 13px;
  font-size: 13px;
  line-height: 1.65;
  border: 1px solid var(--hairline);
  background: #ffffff;
}
.msg-item.user { background: #ecfdf5; border-color: rgba(5, 150, 105, 0.2); align-self: flex-end; max-width: 90%; }
.msg-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11.5px;
  color: var(--ink-3);
  margin-bottom: 4px;
}
.msg-meta-left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.msg-meta-acts {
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
.snap-badge {
  border: 1px solid rgba(5, 150, 105, 0.24);
  background: #f0fdf4;
  color: #047857;
  border-radius: var(--r-pill);
  padding: 1px 8px;
  font-size: 11px;
  cursor: pointer;
}
.msg-reason { margin-bottom: 6px; font-size: 12px; color: var(--ink-2); }
.msg-reason pre { margin: 4px 0 0; padding: 8px; background: #f8fafc; border-radius: 8px; white-space: pre-wrap; max-height: 160px; overflow: auto; }
.msg-tools { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 6px; }
.tool-tag {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #334155;
  font-family: var(--font-mono);
}
.tool-tag-btn {
  border: 1px solid rgba(5, 150, 105, 0.25);
  background: var(--pitch-50);
  color: var(--pitch-800);
  cursor: pointer;
  transition: all var(--qxc-motion);
}
.tool-tag-btn:hover {
  border-color: var(--pitch-600);
  background: #d1fae5;
}
.msg-content { white-space: pre-wrap; word-break: break-word; }
.ops-dock-wrap {
  flex-shrink: 0;
  padding: 8px 20px 16px;
}
.layout-drawer .ops-dock-wrap {
  padding: 6px 14px 12px;
}
.chat-input-box {
  width: 100%;
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-xl);
  box-shadow: var(--shadow-dock);
  padding: 12px 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion);
}
.layout-page .chat-input-box {
  max-width: 1080px;
  margin: 0 auto;
}
.chat-input-box:focus-within {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring), var(--shadow-dock);
}
.chat-input-box textarea {
  width: 100%;
  border: 0;
  outline: none;
  resize: none;
  background: transparent;
  color: var(--ink-1);
  padding: 2px 4px 6px;
  font: inherit;
  font-size: 14px;
  line-height: 1.65;
  min-height: 62px;
  max-height: 180px;
}
.ci-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--hairline);
  flex-wrap: wrap;
}
.ci-tip { font-size: 11.5px; color: var(--ink-3); }
.kb-toolbar { display: flex; gap: 8px; flex-wrap: wrap; }
.kb-search { flex: 1; min-width: 180px; height: 32px; border: 1px solid var(--line); border-radius: var(--r-md); padding: 0 10px; font-size: 13px; }
.kb-sync-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.kb-tip { margin: 0; font-size: 12px; color: var(--ink-2); }
.kb-auto-toggle { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-2); cursor: pointer; white-space: nowrap; }
.kb-sync-msg { margin: 0; font-size: 12px; padding: 6px 10px; border-radius: 8px; background: #ecfdf5; color: #047857; }
.kb-group-empty { margin: 2px 6px 6px; font-size: 11px; color: var(--ink-3); line-height: 1.5; }
.kb-split { display: grid; grid-template-columns: 240px 1fr; gap: 12px; flex: 1; min-height: 380px; }
@media (max-width: 680px) {
  .ws-tabs {
    flex-wrap: wrap;
    padding: 8px 12px;
    overflow-x: visible;
  }
  .ws-tab {
    padding: 0 10px;
    font-size: 12px;
    height: 30px;
  }
  .kb-split { grid-template-columns: 1fr; grid-template-rows: auto 1fr; min-height: 0; }
  .kb-list { min-height: 140px; max-height: 220px; }
}
.kb-list { border: 1px solid var(--hairline); border-radius: var(--r-md); background: #fff; padding: 8px; overflow: auto; display: flex; flex-direction: column; gap: 4px; }
.kb-group-title { font-size: 11.5px; font-weight: 700; color: var(--ink-3); margin: 6px 4px 2px; }
.kb-item {
  text-align: left;
  border: 1px solid transparent;
  background: transparent;
  border-radius: 8px;
  padding: 7px 9px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
}
.kb-item b { font-size: 12.5px; color: var(--ink-1); }
.kb-item span { font-size: 11px; color: var(--ink-3); }
.kb-item.active { background: #ecfdf5; border-color: rgba(5, 150, 105, 0.25); }
.kb-editor { border: 1px solid var(--hairline); border-radius: var(--r-md); background: #fff; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
.ke-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.ke-name-input { flex: 1; height: 30px; border: 1px solid var(--line); border-radius: 8px; padding: 0 8px; font-size: 12.5px; }
.ke-ops { display: flex; gap: 6px; }
.ke-textarea { flex: 1; min-height: 300px; border: 1px solid var(--hairline); border-radius: 8px; padding: 10px; font-family: var(--font-mono); font-size: 12.5px; line-height: 1.6; resize: vertical; }
.ke-empty { margin: auto; text-align: center; color: var(--ink-3); font-size: 13px; padding: 20px; }
.ka-card { background: #fff; border: 1px solid var(--hairline); border-radius: var(--r-lg); padding: 14px; display: flex; flex-direction: column; gap: 8px; }
.ka-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.ka-head h4 { margin: 0 0 3px; font-size: 14px; }
.ka-head p { margin: 0; font-size: 12px; color: var(--ink-2); }
.ka-meta { font-size: 12px; color: var(--ink-3); }
.dsh-stats { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12.5px; color: var(--ink-2); }
.ka-ops { display: flex; gap: 8px; flex-wrap: wrap; }
.dsh-msg { margin: 0; font-size: 12.5px; padding: 8px 10px; border-radius: 8px; background: #ecfdf5; color: #047857; }
.dsh-msg.blocked { background: #fff1f2; color: #be123c; }
.snap-table { display: flex; flex-direction: column; gap: 6px; max-height: 240px; overflow: auto; }
.snap-row { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 7px 10px; border-radius: 8px; border: 1px solid var(--hairline); font-size: 12px; }
.snap-desc { display: block; color: var(--ink-3); font-size: 11px; }
.ext-tip { font-size: 12.5px; color: var(--ink-2); background: #f8fafc; padding: 8px 12px; border-radius: 8px; border: 1px solid var(--hairline); }
.warn-btn { background: #fff7ed !important; border-color: #fed7aa !important; color: #c2410c !important; }
</style>
