<!--
  推演工作区主视图（V5 绿茵精工风格）。
  所属模块：web/src/views/ChatView.vue
  主要职责：整合左侧会话历史栏、空态欢迎舞台（居中瓷白欢迎卡 + 能力矩阵 + 两级快捷胶囊 + 悬浮输入坞）与激活会话的流式对话工作台。
-->
<template>
  <div class="chat">
    <!-- 左：会话历史栏 -->
    <aside class="side">
      <SessionList />
    </aside>

    <!-- 右：推演主工作区 -->
    <section class="conv">
      <template v-if="store.currentId">
        <!-- 移动端专属会话返回栏 -->
        <div class="mobile-conv-bar">
          <button type="button" class="mobile-back-btn" @click="store.currentId = null">
            <QxcIcon name="studio-chevron-left" :size="15" />
            <span>返回</span>
          </button>
          <span class="mobile-conv-title">{{ store.current?.title || '推演会话' }}</span>
        </div>

        <!-- V5 瓷白薄栏：会话标题 + 快捷入口 + 复盘校准卡开关 + 直挂材料 -->
        <header class="conv-bar">
          <div class="conv-tools">
            <div class="conv-title-wrap">
              <template v-if="headerEditing">
                <input
                  ref="headerTitleInput"
                  v-model="headerTitleDraft"
                  class="conv-title-input"
                  maxlength="200"
                  placeholder="输入会话名称…"
                  @keydown.enter.prevent="commitHeaderRename"
                  @keydown.esc.prevent="cancelHeaderRename"
                  @blur="commitHeaderRename"
                />
                <button
                  type="button"
                  class="conv-title-icon-btn"
                  title="保存名称 (Enter)"
                  aria-label="保存会话名称"
                  @mousedown.prevent="commitHeaderRename"
                >
                  <QxcIcon name="studio-check" :size="14" />
                </button>
                <button
                  type="button"
                  class="conv-title-icon-btn"
                  title="取消修改 (Esc)"
                  aria-label="取消修改"
                  @mousedown.prevent="cancelHeaderRename"
                >
                  <QxcIcon name="studio-close" :size="14" />
                </button>
              </template>
              <template v-else>
                <span
                  class="conv-title"
                  :class="{ editable: !app.readonly }"
                  :title="app.readonly ? (store.current?.title || '新推演会话') : `${store.current?.title || '新推演会话'}（双击修改名称）`"
                  @dblclick="app.readonly ? null : startHeaderRename()"
                >{{ store.current?.title || '新推演会话' }}</span>
                <button
                  v-if="!app.readonly"
                  type="button"
                  class="conv-title-edit-btn"
                  title="修改会话名称"
                  aria-label="修改会话名称"
                  @click="startHeaderRename"
                >
                  <QxcIcon name="studio-edit" :size="13" />
                </button>
              </template>
              <span class="qxc-pill" :class="store.currentMode === 'agent' ? 'emerald' : ''">
                {{ store.currentMode === 'agent' ? '深度 Agent' : '直接问答' }}
              </span>
              <span v-if="store.current?.pinned" class="qxc-pill emerald conv-state-pill">
                <QxcIcon name="studio-pin" :size="11" />
                <span>已置顶</span>
              </span>
              <button
                v-if="store.current?.archived || store.current?.status === 'archived'"
                type="button"
                class="qxc-btn qxc-btn-sm conv-unarchive-btn"
                :disabled="app.readonly"
                title="将该会话恢复到常规列表"
                @click="store.toggleArchiveSession(store.current.id)"
              >
                <QxcIcon name="studio-archive" :size="12" />
                <span>已归档 · 点击恢复</span>
              </button>
            </div>

            <div class="conv-actions">
              <div v-if="sessionCreditsVisible" ref="creditsWrapEl" class="session-credits-wrap">
                <button
                  type="button"
                  class="qxc-btn qxc-btn-sm session-credits-btn"
                  :class="{ zero: sessionCreditsUsed === 0 }"
                  :title="sessionCreditsTitle"
                  @click.stop="toggleSessionCreditsPopover"
                >
                  <QxcIcon name="points-coin" :size="14" />
                  <span class="tabular">{{ sessionCreditsBtnLabel }}</span>
                </button>

                <div
                  v-if="sessionCreditsOpen"
                  class="session-credits-popover"
                  role="dialog"
                  aria-label="本会话球小策 API 点数消耗明细"
                  @click.stop
                >
                  <div class="scp-head">
                    <div class="scp-title">
                      <QxcIcon name="points-coin" :size="15" mount="tinted" tone="gold" />
                      <b>本会话 API 点数明细</b>
                    </div>
                    <button type="button" class="scp-close" aria-label="关闭" @click="sessionCreditsOpen = false">
                      <QxcIcon name="studio-close" :size="13" />
                    </button>
                  </div>

                  <div class="scp-kpis">
                    <div class="scp-kpi">
                      <span>实扣点数</span>
                      <b class="gold tabular">{{ sessionCreditsUsed }} 点</b>
                    </div>
                    <div class="scp-kpi">
                      <span>缓存省点</span>
                      <b class="emerald tabular">{{ sessionCreditsSaved }} 点</b>
                    </div>
                    <div class="scp-kpi">
                      <span>调用次数</span>
                      <b class="tabular">{{ sessionCreditsCalls }} 次</b>
                    </div>
                  </div>

                  <div v-if="store.sessionCreditsLoading" class="scp-empty">正在加载明细…</div>
                  <div v-else-if="sessionCreditRecords.length" class="scp-list">
                    <div v-for="rec in sessionCreditRecords" :key="rec.id" class="scp-row">
                      <div class="scp-row-main">
                        <span class="scp-tool">{{ rec.tool_label || rec.tool_name }}</span>
                        <span v-if="rec.target_label || rec.target_id" class="scp-target">
                          {{ rec.target_label || rec.target_id }}
                        </span>
                        <span class="scp-meta tabular">
                          {{ fmtShortTime(rec.created_at) }} · {{ rec.billing_rule_label || rec.billing_rule }}
                        </span>
                      </div>
                      <span
                        class="scp-cost tabular"
                        :class="{ paid: rec.credits_charged > 0, cache: rec.cache_hit }"
                      >
                        {{ rec.credits_charged > 0 ? `-${rec.credits_charged} 点` : (rec.cache_hit ? '缓存 0 点' : '0 点') }}
                      </span>
                    </div>
                  </div>
                  <div v-else class="scp-empty">暂无明细记录</div>

                  <div class="scp-foot">
                    <button
                      type="button"
                      class="qxc-btn qxc-btn-ghost qxc-btn-sm"
                      @click="goAllCreditLogs"
                    >
                      <span>查看全部点数日志 →</span>
                    </button>
                  </div>
                </div>
              </div>

              <button
                type="button"
                class="qxc-btn qxc-btn-sm"
                title="浏览、预览并导出工作区产出文档与情报文件"
                @click="openWorkspaceFilesDrawer({ scope: 'workspace' })"
              >
                <QxcIcon name="studio-folder" :size="14" />
                <span>工作区文件</span>
              </button>

              <ChatExportMenu
                variant="button"
                label="导出会话"
                title="导出当前推演会话为 Markdown、独立 HTML 或打印 PDF"
                :disabled="!store.messages.length || store.running"
                @export="onExportChatSession"
              />

              <button
                type="button"
                class="qxc-btn qxc-btn-sm quick-pick-btn"
                :disabled="store.running || app.readonly"
                title="挑选一场比赛挂载数据包"
                @click="openSessionPicker"
              >
                <QxcIcon name="nav-matches" :size="14" />
                <span>{{ store.packs.length ? `已挂 ${store.packs.length} 场` : '挂载比赛' }}</span>
              </button>

              <label class="mode-switch" :title="calibrationTip">
                <button
                  type="button"
                  class="switch"
                  :class="{ on: store.currentUseCalibration }"
                  role="switch"
                  :aria-checked="store.currentUseCalibration"
                  :disabled="store.calibrationSaving || store.running || app.readonly"
                  @click="toggleCalibration"
                ><i /></button>
                <span>注入复盘校准卡</span>
              </label>
            </div>
          </div>

          <!-- 直挂材料轻量勾选条（调用 PUT /api/sessions/{id}/materials） -->
          <div class="session-materials-bar">
            <span class="smb-label">
              <QxcIcon name="studio-folder" :size="14" />
              <span>直挂材料</span>
              <em class="tabular">{{ store.attachedMaterialIds.length ? `已挂 ${store.attachedMaterialIds.length} 份` : '未挂载' }}</em>
            </span>
            <div class="smb-list">
              <button
                v-for="m in materialCapsules"
                :key="m.id"
                type="button"
                class="mat-pill"
                :class="{ on: isMaterialAttached(m.id) }"
                :disabled="store.materialsSaving || store.running || app.readonly"
                :title="`${m.name}（${m.status === 'confirmed' ? '已确认' : '待确认'}）· 点击${isMaterialAttached(m.id) ? '取消挂载' : '直挂到本会话'}`"
                @click="store.toggleSessionMaterial(m.id)"
              >
                <span class="mat-check">{{ isMaterialAttached(m.id) ? '✓' : '+' }}</span>
                <span class="mat-name">{{ m.name }}</span>
              </button>
              <span v-if="!materialCapsules.length" class="smb-empty">暂无材料</span>
            </div>
            <button
              type="button"
              class="smb-link"
              title="前往材料情报库上传或管理材料"
              @click="router.push('/data?tab=materials')"
            >
              管理材料
            </button>
          </div>
        </header>

        <ErrorNotice
          v-if="store.materialsErrorDetail"
          class="mat-err"
          compact
          brief
          :error="store.materialsErrorDetail"
          title="直挂材料更新失败"
        />

        <div
          v-if="llmWebSearchKnown && !llmWebSearchEnabled && currentEngineModel !== '未配置模型'"
          class="chat-ws-banner"
          role="status"
        >
          <QxcIcon name="studio-alert" :size="14" />
          <span>当前模型未开启「联网搜索」：AI 无法查证临场伤停、首发与最新资讯，建议开启后再出研报</span>
          <button
            type="button"
            class="qxc-btn qxc-btn-sm chat-ws-btn"
            @click="app.openModelSwitcher()"
          >
            开启 / 核对联网参数
          </button>
        </div>

        <!-- 已加载数据包展示条 -->
        <SessionPacksCard />

        <!-- 消息流滚动区 -->
        <div ref="scrollEl" class="scroll">
          <MessageItem v-for="m in store.messages" :key="m.id" :message="m" />

          <!-- 进行中运行：秒表 + 思考过程 + 实时事件 + 流式正文 -->
          <div v-if="store.running || store.streamText" class="qxc-card live">
            <div class="live-head">
              <span class="live-pulse" aria-hidden="true"></span>
              <span>{{ store.streamText ? '正在输出研报' : '正在推演思考' }}</span>
              <span v-if="elapsedSec > 0" class="elapsed tabular">已用时 {{ elapsedSec }}s</span>
            </div>
            <details v-if="store.reasoningText" class="think" open>
              <summary>
                <QxcIcon name="insight-spark" :size="14" />
                <span>思考过程（<span class="tabular">{{ store.reasoningText.length }}</span> 字）</span>
              </summary>
              <pre class="think-body">{{ store.reasoningText }}</pre>
            </details>
            <div v-if="!store.streamText && !store.reasoningText" class="working">
              <span class="spinner" aria-hidden="true"></span>
              <span>模型正在组织数据与推演逻辑…</span>
            </div>
            <EventCard
              v-for="(ev, i) in liveCards"
              :key="ev.seq ?? i"
              :event="ev"
            />
            <MessageItem v-if="store.streamText" :message="streamingMessage" streaming />
          </div>
        </div>

        <div
          v-if="store.messages.length && !store.running"
          class="conv-archive-tip"
          role="note"
        >
          <QxcIcon name="studio-book" :size="13" />
          <span>
            分析完成后，点击消息右下角<b>「存入复盘归档」</b>即可拆解单场/多场预测 JSON 入库（胜平负/比分/进球数/半全场），赛后可 0 点数核验命中率。
          </span>
          <button
            type="button"
            class="cat-link"
            @click="router.push('/review?tab=predictions')"
          >预测复盘看板 →</button>
        </div>

        <ErrorNotice
          v-if="store.errorDetail"
          class="chat-err"
          :error="store.errorDetail"
          title="本轮推演未完成"
        />
        <ChatInput />
      </template>

      <!-- 空态：V5 绿茵精工居中瓷白欢迎舞台 -->
      <div v-else class="welcome">
        <div class="welcome-main">
          <div class="qxc-card hero-stage">
            <div class="hero-brand">
              <span class="qxc-kicker">绿茵精工推演工作台</span>
              <QxcBrandLockup size="lg" />
              <p class="welcome-slogan">数据包 + 你的模型，一分钟出一份赛前研报 · 联网核实 · 判断留痕 · 赛后复盘</p>
            </div>

            <!-- 4 张核心能力卡片（每张带 QxcIcon mount="tinted" 宝石图标） -->
            <div class="feature-shortcuts">
              <button type="button" class="feat-card" @click="router.push('/data')">
                <QxcIcon name="nav-matches" :size="20" mount="tinted" />
                <div class="feat-text">
                  <b>今日焦点赛程</b>
                  <span>热门对决与比分走势</span>
                </div>
              </button>
              <button
                type="button"
                class="feat-card"
                :disabled="app.readonly"
                @click="fillAsk('帮我核实今日各场比赛的官方伤停与停赛名单，标明关键缺席对攻防的影响，并说明数据是什么时候的。', '伤停核验', 'agent')"
              >
                <QxcIcon name="data-injury" :size="20" mount="tinted" />
                <div class="feat-text">
                  <b>伤停核验</b>
                  <span>缺阵名单与攻防评估</span>
                </div>
              </button>
              <button
                type="button"
                class="feat-card"
                :disabled="app.readonly"
                @click="fillAsk('帮我看看今日焦点赛事的市场参考值有没有明显异动，讲讲变化方向和研判倾向。', '市场参考值异动', 'agent')"
              >
                <QxcIcon name="data-market" :size="20" mount="tinted" />
                <div class="feat-text">
                  <b>市场参考值异动</b>
                  <span>变化方向与研判倾向</span>
                </div>
              </button>
              <button type="button" class="feat-card" @click="router.push('/data?tab=materials')">
                <QxcIcon name="studio-folder" :size="20" mount="tinted" />
                <div class="feat-text">
                  <b>材料情报库</b>
                  <span>上传笔记并直挂推演</span>
                </div>
              </button>
            </div>

            <!-- 一键开聊快捷问题胶囊（两级切换） -->
            <div class="prompt-capsules-box">
              <div class="qxc-seg-track capsules-row-1" role="tablist">
                <button
                  v-for="cat in promptCategories"
                  :key="cat.id"
                  type="button"
                  class="qxc-seg-btn"
                  :class="{ 'is-active': activeCatId === cat.id }"
                  @click="selectCategory(cat.id)"
                >
                  <QxcIcon :name="cat.iconName" :size="15" />
                  <span>{{ cat.name }}</span>
                </button>
              </div>

              <div class="capsules-row-2">
                <button
                  v-for="sub in activeSubPrompts"
                  :key="sub.label"
                  type="button"
                  class="sub-capsule"
                  :class="{ 'sub-report': sub.kind === 'report', 'sub-research': sub.kind === 'research' }"
                  :title="subTip(sub)"
                  :disabled="app.readonly"
                  @click="onSubClick(sub)"
                >
                  <span>{{ sub.label }}</span>
                  <em v-if="sub.kind === 'research'" class="sub-badge">深度研究</em>
                  <em v-else-if="sub.kind === 'report' || sub.mode === 'agent'" class="sub-badge report">深度推演</em>
                  <em v-else-if="sub.kind === 'ask' && sub.mode === 'direct'" class="sub-badge direct">快速直答</em>
                  <span class="sub-arrow" aria-hidden="true">{{ sub.kind === 'report' ? '→' : '↘' }}</span>
                </button>
              </div>
            </div>

            <!-- 欢迎页悬浮瓷白输入坞 -->
            <div class="hero-input-card">
              <div v-if="selectedTag" class="input-tag-pill">
                <span>{{ selectedTag }}</span>
                <button type="button" class="tag-del-btn" title="清除标签" @click="selectedTag = ''">
                  <QxcIcon name="studio-close" :size="12" />
                </button>
              </div>

              <textarea
                ref="welcomeTextarea"
                v-model="welcomeInput"
                class="hero-textarea"
                rows="3"
                :placeholder="app.readonly ? app.readonlyHint : '输入你想推演的赛事、球队或直接点击上方指令（按 Enter 发送，Shift+Enter 换行）…'"
                :disabled="app.readonly"
                :title="app.readonly ? app.readonlyHint : ''"
                @keydown="onWelcomeKeydown"
                @paste="onWelcomePaste"
              ></textarea>

              <input
                ref="materialFileInput"
                type="file"
                style="display: none"
                accept=".txt,.csv,.json,.md"
                @change="onMaterialFileSelected"
              />

              <!-- 欢迎页预挂材料胶囊 -->
              <div v-if="materialCapsules.length || store.currentUseCalibration" class="welcome-attach-bar">
                <div class="wab-mats">
                  <span class="wab-lbl">直挂材料：</span>
                  <button
                    v-for="m in materialCapsules.slice(0, 8)"
                    :key="m.id"
                    type="button"
                    class="mat-pill"
                    :class="{ on: isMaterialAttached(m.id) }"
                    :disabled="app.readonly"
                    @click="store.toggleSessionMaterial(m.id)"
                  >
                    <span class="mat-check">{{ isMaterialAttached(m.id) ? '✓' : '+' }}</span>
                    <span class="mat-name">{{ m.name }}</span>
                  </button>
                </div>
              </div>

              <div class="hero-input-bar">
                <div class="bar-left">
                  <div class="qxc-seg-track hero-mode-seg" role="group" aria-label="推演模式">
                    <button
                      type="button"
                      class="qxc-seg-btn mode-seg-btn"
                      :class="{ 'is-active': store.pendingMode !== 'direct' }"
                      :disabled="app.readonly"
                      title="默认推荐：自动调用数据工具、联网核实与多 Agent 深度推演"
                      @click="store.setPendingMode('agent')"
                    >
                      深度 Agent 推演
                    </button>
                    <button
                      type="button"
                      class="qxc-seg-btn mode-seg-btn"
                      :class="{ 'is-active': store.pendingMode === 'direct' }"
                      :disabled="app.readonly"
                      title="直连大模型快速回答与轻文本改写，支持联网参数"
                      @click="store.setPendingMode('direct')"
                    >
                      直接问答
                    </button>
                  </div>
                  <ReportMenu />
                  <SkillAgentMenu />
                  <button
                    type="button"
                    class="qxc-btn qxc-btn-sm tool-pill"
                    title="直接选择本地文件并上传关联到分析"
                    :disabled="uploadingMaterial"
                    @click="triggerUploadMaterial"
                  >
                    <QxcIcon name="studio-plus" :size="14" />
                    <span>{{ uploadingMaterial ? '正在上传…' : '添加材料' }}</span>
                  </button>
                  <button
                    type="button"
                    class="qxc-btn qxc-btn-sm tool-pill"
                    title="前往材料情报库查看或管理已有材料"
                    @click="router.push('/data?tab=materials')"
                  >
                    <QxcIcon name="studio-folder" :size="14" />
                    <span>材料情报库</span>
                  </button>
                  <button
                    type="button"
                    class="qxc-btn qxc-btn-sm tool-pill"
                    :class="{ active: store.currentUseCalibration }"
                    :disabled="app.readonly"
                    title="开启后将自动注入个人复盘校准卡"
                    @click="toggleCalibration"
                  >
                    <QxcIcon v-if="store.currentUseCalibration" name="result-hit" :size="13" />
                    <span>{{ store.currentUseCalibration ? '已启用校准卡' : '注入校准卡' }}</span>
                  </button>
                  <button
                    type="button"
                    class="safe-badge-btn"
                    title="查看隐私保护设置"
                    @click="router.push('/settings?tab=backup')"
                  >
                    <QxcIcon name="access-lock" :size="13" />
                    <span>本地安全保护</span>
                  </button>
                </div>

                <div class="bar-right">
                  <button
                    type="button"
                    class="qxc-btn qxc-btn-sm engine-badge"
                    title="点击快速切换模型或配置私有大模型"
                    @click="app.openModelSwitcher()"
                  >
                    <QxcIcon name="studio-cpu" :size="14" />
                    <span>{{ currentEngineModel }}</span>
                  </button>
                  <button
                    type="button"
                    class="send-circle-btn"
                    :disabled="!welcomeInput.trim() || store.running || app.readonly"
                    :title="app.readonly ? app.readonlyHint : (store.running ? '推演进行中' : '开始推演 (Enter)')"
                    @click="submitWelcome"
                  >
                    <QxcIcon name="studio-arrow-up" :size="18" />
                  </button>
                </div>
              </div>
            </div>

            <div class="welcome-archive-tip">
              <QxcIcon name="studio-book" :size="13" />
              <span>小贴士：每轮分析结束后点击消息底部的<b>「存入复盘归档」</b>，可自动提取单场或多场四维预测入库，在<button type="button" class="wat-link" @click="router.push('/review?tab=predictions')">复盘与账本</button>追踪命中率。</span>
            </div>
          </div>

          <ErrorNotice
            v-if="materialErrorDetail"
            class="welcome-err"
            :error="materialErrorDetail"
            title="材料上传失败"
          />
        </div>

        <footer class="welcome-foot">
          <p>分析内容由 AI 基于公开数据生成，仅供研究参考，不构成任何投注建议</p>
          <p>数据来源于公开渠道，可能存在延迟或误差 · 球小策 Studio</p>
        </footer>
      </div>

      <!-- 选比赛弹窗：菜单需要数据包而会话未挂（或后端 409 要求挂包）时弹出 -->
      <MatchPickerModal v-if="store.picker.open" />
      <!-- 冻结赛前判断确认框：消息操作条的「冻结为赛前判断」触发 -->
      <FreezeJudgmentModal v-if="store.freeze.open" />
    </section>

    <!-- 右：插件插槽 session.panel（没有插件注册时不占位） -->
    <aside v-if="hasSessionPanel" class="plugin-dock" aria-label="插件面板">
      <PluginSlot name="session.panel" />
    </aside>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import MarkdownIt from 'markdown-it'
import PluginSlot from '../plugin-host/PluginSlot.vue'
import { hostState } from '../plugin-host/index'
import QxcBrandLockup from '../components/common/QxcBrandLockup.vue'
import QxcIcon from '../components/common/QxcIcon.vue'
import ChatExportMenu from '../components/common/ChatExportMenu.vue'
import SessionList from '../components/chat/SessionList.vue'
import ErrorNotice from '../components/common/ErrorNotice.vue'
import { api } from '../api/client'
import { handleNormalizedPaste } from '../utils/pasteFormat'
import {
  exportConversationAsHtml,
  exportConversationAsMarkdown,
  openWorkspaceFilesDrawer,
  printConversationHtml,
} from '../utils/workspaceFiles'
import MessageItem from '../components/chat/MessageItem.vue'
import EventCard from '../components/chat/EventCard.vue'
import ChatInput from '../components/chat/ChatInput.vue'
import ReportMenu from '../components/chat/ReportMenu.vue'
import SkillAgentMenu from '../components/chat/SkillAgentMenu.vue'
import SessionPacksCard from '../components/chat/SessionPacksCard.vue'
import MatchPickerModal from '../components/chat/MatchPickerModal.vue'
import FreezeJudgmentModal from '../components/chat/FreezeJudgmentModal.vue'
import { useChatStore } from '../stores/chat'
import { useAppStore } from '../stores/app'

const route = useRoute()
const router = useRouter()
const store = useChatStore()
const app = useAppStore()
const chatExportMd = new MarkdownIt({ html: false, linkify: true, breaks: true })

function renderChatExportMd(src) {
  return chatExportMd.render(String(src || ''))
}

function onExportChatSession(format) {
  const list = store.messages
  if (!list.length) return
  const title = store.current?.title || '推演会话'
  const meta = {
    kicker: '球小策 Studio · 推演会话导出',
    assistantLabel: '球小策 AI 推演',
    categoryLabel: store.currentMode === 'agent' ? '深度 Agent 推演' : '直接问答',
  }
  if (format === 'md') {
    exportConversationAsMarkdown(title, list, meta)
  } else if (format === 'html') {
    exportConversationAsHtml(title, list, renderChatExportMd, meta)
  } else if (format === 'pdf') {
    printConversationHtml(title, list, renderChatExportMd, meta)
  }
}
/** 会话右侧插件停靠区是否显示：有插件注册到 session.panel 才占位 */
const hasSessionPanel = computed(() => (hostState.panels['session.panel'] || []).length > 0)
const scrollEl = ref(null)
const headerEditing = ref(false)
const headerTitleDraft = ref('')
const headerTitleInput = ref(null)
let headerRenameBusy = false

watch(() => store.currentId, () => {
  cancelHeaderRename()
  sessionCreditsOpen.value = false
})

const sessionCreditsOpen = ref(false)
const creditsWrapEl = ref(null)

const sessionCreditsUsed = computed(() =>
  Number(store.sessionCredits?.credits_charged ?? store.current?.credits_used ?? 0),
)
const sessionCreditsSaved = computed(() =>
  Number(store.sessionCredits?.credits_saved ?? 0),
)
const sessionCreditsCalls = computed(() =>
  Number(store.sessionCredits?.total_calls ?? store.current?.cloud_calls ?? 0),
)
const sessionCreditRecords = computed(() =>
  Array.isArray(store.sessionCredits?.records) ? store.sessionCredits.records : [],
)
const sessionCreditsVisible = computed(() =>
  Boolean(store.currentId) && (sessionCreditsCalls.value > 0 || sessionCreditsUsed.value > 0),
)
const sessionCreditsBtnLabel = computed(() => {
  if (sessionCreditsUsed.value > 0) return `本会话消耗 ${sessionCreditsUsed.value} 点`
  return `球小策数据 0 点（${sessionCreditsCalls.value} 次）`
})
const sessionCreditsTitle = computed(() =>
  `本会话请求球小策数据 ${sessionCreditsCalls.value} 次，实扣 ${sessionCreditsUsed.value} 点，缓存省 ${sessionCreditsSaved.value} 点；点击查看逐次明细`,
)

async function toggleSessionCreditsPopover() {
  sessionCreditsOpen.value = !sessionCreditsOpen.value
  if (sessionCreditsOpen.value && store.currentId) {
    await store.loadSessionCredits(store.currentId)
  }
}

function goAllCreditLogs() {
  sessionCreditsOpen.value = false
  router.push('/review?tab=ledger')
}

function fmtShortTime(ts) {
  if (!ts) return ''
  const d = new Date(Number(ts) * 1000)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}

function onCreditsOutsideClick(e) {
  if (!sessionCreditsOpen.value) return
  if (creditsWrapEl.value && creditsWrapEl.value.contains(e.target)) return
  sessionCreditsOpen.value = false
}

function onCreditsKeyDown(e) {
  if (e.key === 'Escape' && sessionCreditsOpen.value) {
    sessionCreditsOpen.value = false
  }
}

async function startHeaderRename() {
  if (!store.current || app.readonly) return
  headerTitleDraft.value = store.current.title || ''
  headerEditing.value = true
  await nextTick()
  const el = Array.isArray(headerTitleInput.value) ? headerTitleInput.value[0] : headerTitleInput.value
  if (el && typeof el.focus === 'function') {
    el.focus()
    el.select()
  }
}

function cancelHeaderRename() {
  headerEditing.value = false
  headerTitleDraft.value = ''
}

async function commitHeaderRename() {
  if (!headerEditing.value || headerRenameBusy) return
  const cur = store.current
  const nextTitle = headerTitleDraft.value.trim()
  cancelHeaderRename()
  if (!cur || !nextTitle || nextTitle === (cur.title || '').trim()) return
  headerRenameBusy = true
  try {
    await store.renameSession(cur.id, nextTitle)
  } finally {
    headerRenameBusy = false
  }
}

/** 在会话顶栏打开选比赛弹窗 */
function openSessionPicker() {
  if (store.running || app.readonly) return
  store.picker = { open: true, template: null, resend: null }
}

/** 复盘校准卡注入开关说明 */
const calibrationTip = computed(() => {
  if (app.readonly) return app.readonlyHint
  if (store.running) return '本轮生成中，完成或停止后再切换校准卡'
  return store.currentUseCalibration
    ? '已开启：本会话每次推演将自动注入生效中的个人复盘校准卡'
    : '开启后：本会话每次推演将自动注入个人复盘校准卡，防止重犯历史偏差'
})

async function toggleCalibration() {
  if (store.calibrationSaving || store.running || app.readonly) return
  await store.setUseCalibration(!store.currentUseCalibration)
}

/** 合并可选材料列表与当前会话已挂材料（避免已挂材料不在列表中时不可见） */
const materialCapsules = computed(() => {
  const byId = new Map()
  for (const m of store.availableMaterials || []) {
    if (m?.id != null) byId.set(Number(m.id), m)
  }
  for (const m of store.sessionMaterials || []) {
    if (m?.id != null && !byId.has(Number(m.id))) byId.set(Number(m.id), m)
  }
  return [...byId.values()]
})

function isMaterialAttached(id) {
  return store.attachedMaterialIds.includes(Number(id))
}

// 欢迎页大输入框与两级提示词
const welcomeInput = ref('')
const selectedTag = ref('')
const welcomeTextarea = ref(null)
const materialFileInput = ref(null)
const uploadingMaterial = ref(false)
/** 欢迎页材料上传失败的完整信息（ApiError），供 ErrorNotice 展示 msg + fix */
const materialErrorDetail = ref(null)
const currentEngineModel = ref('未配置模型')
const llmWebSearchKnown = ref(false)
const llmWebSearchEnabled = ref(true)

// 模型切换弹窗关闭或设置保存后重新读取，保证模型徽标与联网提醒一致
watch(() => app.showModelSwitcher, (open) => { if (!open) loadEngineModel() })

async function loadEngineModel() {
  if (app.globalMetrics?.engineModel) {
    currentEngineModel.value = app.globalMetrics.engineModel
  }
  try {
    const data = await api.get('/api/settings/llm')
    currentEngineModel.value = data?.model_main || currentEngineModel.value || '未配置模型'
    llmWebSearchKnown.value = Boolean(data?.base_url && data?.has_key)
    llmWebSearchEnabled.value = Boolean(data?.web_search_enabled)
  } catch {
    // 展示用：读取失败保持现状
  }
}

function triggerUploadMaterial() {
  materialFileInput.value?.click()
}

async function onMaterialFileSelected(e) {
  const file = e.target.files?.[0]
  if (!file) return
  uploadingMaterial.value = true
  materialErrorDetail.value = null
  try {
    const fd = new FormData()
    fd.append('file', file)
    const mat = await api.upload('/api/materials/upload', fd)
    await store.loadAvailableMaterials()
    if (mat?.id) {
      await store.toggleSessionMaterial(mat.id)
    }
    if (!selectedTag.value) {
      selectedTag.value = '材料分析'
    }
    if (!welcomeInput.value.trim()) {
      welcomeInput.value = `请结合已直挂材料「${mat.name}」提取核心事实并进行数据核验。`
    }
    nextTick(() => {
      welcomeTextarea.value?.focus()
    })
  } catch (err) {
    materialErrorDetail.value = err?.type ? err : { msg: `材料上传失败：${err?.message || '请求未完成'}` }
  } finally {
    uploadingMaterial.value = false
    e.target.value = ''
  }
}

/** 欢迎页两级胶囊：一级=任务类型，二级=具体入口（出报告/快速直答/深度研究） */
const promptCategories = [
  {
    id: 'report',
    iconName: 'studio-file',
    name: '出报告',
    prompts: [
      { kind: 'report', key: 'prematch', label: '赛前分析', desc: '选一场未开赛的比赛，结合数据工具与联网核实出赛前报告' },
      { kind: 'report', key: 'intel', label: '伤停与临场', desc: '聚焦伤停、首发与突发情报的联网临场核实' },
      { kind: 'report', key: 'postmatch', label: '赛后复盘', desc: '用赛后数据复盘，已有赛前报告可逐条对照' },
    ],
  },
  {
    id: 'ask',
    iconName: 'studio-chat',
    name: '快速直答',
    prompts: [
      { kind: 'ask', mode: 'agent', label: '分析〔主队〕对〔客队〕', prompt: '帮我分析〔主队〕对〔客队〕这场比赛：双方近况、历史交锋、临场伤停和关键数据都过一遍，给出研判倾向和依据。' },
      { kind: 'ask', mode: 'agent', label: '〔球队〕有谁伤停', prompt: '〔球队〕现在有哪些人伤停？主力能不能上请联网核实并讲清楚，数据是什么时候的也告诉我。' },
      { kind: 'ask', mode: 'direct', label: '〔主队〕对〔客队〕谁占优', prompt: '〔主队〕对〔客队〕谁占优？三四句话说清就行。' },
      { kind: 'ask', mode: 'direct', label: '〔球队〕最近状态怎么样', prompt: '〔球队〕最近状态怎么样？近 10 场战绩、主客场表现和下一场安排都整理一下。' },
    ],
  },
  {
    id: 'research',
    iconName: 'nav-self-report',
    name: '深度研究',
    prompts: [
      { kind: 'research', label: '清洗整理我的数据', prompt: '帮我把这份数据清洗整理成标准格式：先出数据体检（结构、字段含义、缺失异常），我确认口径后再动手。' },
      { kind: 'research', label: '用我的材料分析比赛', prompt: '用我上传的材料分析这场比赛：先读我的材料，再结合球小策的数据交叉核对，给出研判倾向和依据。' },
      { kind: 'research', label: '联赛盘点', prompt: '帮我盘点〔联赛〕最近的形势：谁状态好、进攻与防守效率怎么排、接下来哪几场值得看，给出研判倾向。' },
      { kind: 'research', label: '复盘我的判断', prompt: '把我最近的判断结算一下，再做一次复盘：命中了什么、偏差在哪里、下次要注意什么。' },
    ],
  },
]

const activeCatId = ref('report')
const activeCategory = computed(() => promptCategories.find(c => c.id === activeCatId.value) || promptCategories[0])
const activeSubPrompts = computed(() => activeCategory.value.prompts || [])

function selectCategory(id) {
  activeCatId.value = id
}

/** 二级胶囊悬停说明 */
function subTip(sub) {
  if (sub.kind === 'report') return `${sub.desc}（点一下：建深度推演会话 → 选比赛 → 挂数据包 → 联网推演）`
  if (sub.kind === 'research') return `${sub.prompt}（点一下：新建深度推演会话并把提示词填进输入框）`
  if (sub.kind === 'ask' && sub.mode === 'direct') return `${sub.prompt}（点一下填进输入框并设为「直接问答」，可手动切回深度推演）`
  return `${sub.prompt}（点一下填进输入框，默认「深度 Agent 推演」联网核实）`
}

/**
 * 二级胶囊统一入口：按 kind 分流到报告流程 / 填入输入框 / 切深度研究。
 * @param {{kind: string, mode?: string, prompt?: string, key?: string, label: string, desc?: string}} sub 胶囊定义
 */
async function onSubClick(sub) {
  if (app.readonly || store.running) return
  if (sub.kind === 'report') {
    await runReport(sub)
    return
  }
  if (sub.kind === 'research') {
    await startResearch(sub)
    return
  }
  fillInputPrompt(sub.prompt, activeCategory.value.name, sub.mode || 'agent')
}

/** 出报告：默认以深度推演会话发起（兼容当前或新建会话），与输入区「报告模板」菜单同源 */
async function runReport(sub) {
  store.setPendingMode('agent')
  await store.loadTemplates()
  const tpl = store.templates.find((t) => t.key === sub.key)
    || { key: sub.key, title: sub.label, needs_pack: true }
  await store.requestTemplate(tpl)
}

/** 深度研究：建会话（agent 模式）并把提示词填入草稿 */
async function startResearch(sub) {
  welcomeInput.value = ''
  selectedTag.value = ''
  await store.createSession({ mode: 'agent' })
  if (!store.currentId) return
  store.setDraft(sub.prompt)
}

function fillAsk(promptText, tagName = '快速推演', targetMode = 'agent') {
  if (app.readonly) return
  fillInputPrompt(promptText, tagName, targetMode)
}

function fillInputPrompt(promptText, categoryName, targetMode = 'agent') {
  selectedTag.value = categoryName || activeCategory.value.name
  store.setPendingMode(targetMode)
  welcomeInput.value = promptText
  nextTick(() => {
    welcomeTextarea.value?.focus()
  })
}

function onWelcomePaste(e) {
  handleNormalizedPaste(e, welcomeInput.value, (v) => { welcomeInput.value = v }, nextTick)
}

function onWelcomeKeydown(e) {
  if (e.isComposing || e.keyCode === 229) return
  if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return
  if (e.key === 'Enter') {
    e.preventDefault()
    submitWelcome()
  }
}

async function submitWelcome() {
  const text = welcomeInput.value.trim()
  if (!text || store.running) return
  const fullContent = selectedTag.value
    ? `【${selectedTag.value}】${text}`
    : text
  const targetMode = store.pendingMode === 'direct' ? 'direct' : 'agent'
  welcomeInput.value = ''
  selectedTag.value = ''
  await store.createSession({ mode: targetMode, keepSelection: true })
  if (store.currentId) {
    await store.send(fullContent)
  }
}

async function applyRouteAssetPreset() {
  const useSkill = typeof route.query.useSkill === 'string' ? route.query.useSkill.trim() : ''
  const useAgent = typeof route.query.useAgent === 'string' ? route.query.useAgent.trim() : ''
  if (!useSkill && !useAgent) return
  await store.loadWorkshopAssets(true)
  if (useSkill) store.setSelectedSkill(useSkill)
  if (useAgent) store.setSelectedAgent(useAgent)
  if (!store.currentId) {
    store.setPendingMode('agent')
    nextTick(() => welcomeTextarea.value?.focus())
  }
  const nextQuery = { ...route.query }
  delete nextQuery.useSkill
  delete nextQuery.useAgent
  router.replace({ query: nextQuery })
}

async function applyRouteSessionSelect() {
  const rawSid = typeof route.query.session === 'string' ? route.query.session.trim() : ''
  if (!rawSid) return
  const sid = Number(rawSid)
  if (!Number.isFinite(sid) || sid <= 0) return
  if (store.currentId !== sid) {
    await store.selectSession(sid)
  }
  const nextQuery = { ...route.query }
  delete nextQuery.session
  router.replace({ query: nextQuery })
}

watch(() => [route.query.useSkill, route.query.useAgent], () => {
  applyRouteAssetPreset()
})

watch(() => route.query.session, () => {
  applyRouteSessionSelect()
})

onMounted(async () => {
  await store.loadSessions()
  await applyRouteSessionSelect()
  store.loadAvailableMaterials()
  store.loadWorkshopAssets()
  applyRouteAssetPreset()
  loadEngineModel()
  window.addEventListener('qxc:llm-updated', loadEngineModel)
  document.addEventListener('pointerdown', onCreditsOutsideClick)
  document.addEventListener('keydown', onCreditsKeyDown)
})

// 秒表：运行期间每秒刷新一次
const tick = ref(Date.now())
let tickTimer = 0
onMounted(() => {
  tickTimer = setInterval(() => (tick.value = Date.now()), 1000)
})
onUnmounted(() => {
  clearInterval(tickTimer)
  window.removeEventListener('qxc:llm-updated', loadEngineModel)
  document.removeEventListener('pointerdown', onCreditsOutsideClick)
  document.removeEventListener('keydown', onCreditsKeyDown)
})
const elapsedSec = computed(() =>
  store.running && store.runStartedAt
    ? Math.max(0, Math.floor((tick.value - store.runStartedAt) / 1000))
    : 0,
)

// 事件卡列表：reasoning 走「思考过程」块
const liveCards = computed(() => store.liveEvents.filter((e) => e.type !== 'reasoning'))

// 流式正文的合成消息
const streamingMessage = computed(() => ({
  id: 'streaming',
  role: 'assistant',
  content: store.streamDisplay,
  events: [],
  created_at: Math.floor((store.runStartedAt || Date.now()) / 1000),
}))

// 消息/实时事件/流式揭示进度变化时滚到底部
watch(
  () => [
    store.messages.length,
    store.liveEvents.length,
    store.currentId,
    store.streamShown,
    store.reasoningText.length,
  ],
  async () => {
    await nextTick()
    if (scrollEl.value) scrollEl.value.scrollTop = scrollEl.value.scrollHeight
  },
)
</script>

<style scoped>
.chat {
  display: flex;
  height: 100%;
}

/* 左侧历史栏：轻通透分割 */
.side {
  width: 256px;
  flex-shrink: 0;
  border-right: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.62);
}

.conv {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.plugin-dock {
  width: 300px;
  flex-shrink: 0;
  overflow-y: auto;
  padding: 14px 12px;
  border-left: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.65);
}

/* 对话顶部瓷白薄栏：杜绝框套框 */
.conv-bar {
  flex-shrink: 0;
  background: rgba(255, 255, 255, 0.88);
  border-bottom: 1px solid var(--hairline);
}

.conv-tools {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 24px 8px;
  flex-wrap: wrap;
}

.conv-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.conv-title {
  font-size: 14px;
  font-weight: 800;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conv-title.editable {
  cursor: text;
}

.conv-title-edit-btn,
.conv-title-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  padding: 0;
  cursor: pointer;
  opacity: 0.55;
  flex-shrink: 0;
  transition: opacity var(--qxc-motion), background-color var(--qxc-motion);
}

.conv-title-edit-btn:hover,
.conv-title-icon-btn:hover {
  opacity: 1;
  background: var(--surface-2);
}

.conv-title-input {
  width: min(320px, 52vw);
  height: 28px;
  padding: 0 9px;
  border-radius: var(--r-sm);
  border: 1px solid var(--pitch-500);
  background: var(--surface);
  color: var(--ink-1);
  font-size: 13.5px;
  font-weight: 700;
  outline: none;
  box-shadow: 0 0 0 3px var(--qxc-green-ring);
}

.conv-state-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.conv-unarchive-btn {
  height: 24px;
  padding: 0 9px;
  border-radius: var(--r-pill);
  font-size: 11.5px;
  background: var(--gold-50, #fffbeb);
  border-color: rgba(217, 119, 6, 0.25);
  color: #b45309;
}

.chat-ws-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 8px 24px 0;
  padding: 8px 12px;
  border-radius: var(--r-lg);
  background: var(--gold-50, #fffbeb);
  border: 1px solid rgba(217, 119, 6, 0.28);
  color: #92400e;
  font-size: 12px;
  line-height: 1.45;
}

.chat-ws-btn {
  margin-left: auto;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  background: #ffffff;
  border-color: rgba(217, 119, 6, 0.34);
  color: #92400e;
  font-size: 11.5px;
  font-weight: 700;
}

.chat-ws-btn:hover {
  background: #fef3c7;
}

.conv-actions {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.quick-pick-btn {
  border-radius: var(--r-pill);
  height: 28px;
  font-size: 12px;
}

.mode-switch {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
  cursor: pointer;
  flex-shrink: 0;
  user-select: none;
}

.mode-switch .switch {
  width: 36px;
  height: 20px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface-2);
  position: relative;
  transition: background var(--qxc-motion), border-color var(--qxc-motion);
  padding: 0;
}

.mode-switch .switch i {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #ffffff;
  box-shadow: 0 1px 3px rgba(11, 22, 35, 0.16);
  transition: left var(--qxc-motion);
}

.mode-switch .switch.on {
  background: var(--pitch-600);
  border-color: var(--pitch-600);
}

.mode-switch .switch.on i {
  left: 18px;
}

.mode-switch .switch:disabled {
  opacity: 0.45;
}

.session-materials-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 24px 9px;
  border-top: 1px solid var(--hairline);
  flex-wrap: wrap;
}

.smb-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-2);
  flex-shrink: 0;
}

.smb-label em {
  font-style: normal;
  font-size: 11px;
  font-weight: 600;
  color: var(--pitch-700);
}

.smb-list {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  flex: 1;
  min-width: 0;
}

.smb-empty {
  font-size: 11.5px;
  color: var(--ink-3);
}

.smb-link {
  flex-shrink: 0;
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-2);
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 10px;
  border-radius: var(--r-pill);
  transition: all var(--qxc-motion);
}

.smb-link:hover {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.mat-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--r-pill);
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-2);
  font-size: 11.5px;
  max-width: 210px;
  transition: all var(--qxc-motion);
}

.mat-pill:hover:not(:disabled) {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
}

.mat-pill.on {
  background: var(--pitch-50);
  border-color: var(--pitch-500);
  color: var(--pitch-800);
  font-weight: 600;
}

.mat-pill:disabled {
  opacity: 0.55;
}

.mat-check {
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
}

.mat-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mat-err {
  margin: 6px 24px 0;
}

/* 消息流滚动区：留白通透 */
.scroll {
  flex: 1;
  overflow-y: auto;
  padding: 24px 24px 12px;
}

.chat-err {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto 10px;
}

/* 实时运行卡 */
.live {
  width: 100%;
  max-width: 1080px;
  margin: 0 auto 20px;
  padding: 14px 18px;
  border-color: rgba(5, 150, 105, 0.24);
}

.live-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 700;
  color: var(--pitch-700);
  margin-bottom: 8px;
}

.elapsed {
  margin-left: auto;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-3);
}

.working {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--ink-2);
  padding: 4px 0;
}

.spinner {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  border: 2px solid rgba(5, 150, 105, 0.2);
  border-top-color: var(--pitch-600);
  animation: qxc-spin 0.8s linear infinite;
}

@keyframes qxc-spin {
  to {
    transform: rotate(360deg);
  }
}

.think {
  border: 1px solid var(--hairline);
  border-radius: var(--r-md);
  background: var(--surface-tint);
  margin: 6px 0 8px;
  font-size: 12.5px;
}

.think summary {
  display: flex;
  align-items: center;
  gap: 7px;
  cursor: pointer;
  padding: 7px 12px;
  color: var(--ink-2);
  font-weight: 600;
  user-select: none;
  list-style: none;
}

.think summary::-webkit-details-marker {
  display: none;
}

.think-body {
  margin: 0;
  padding: 4px 12px 10px;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--ink-2);
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1.65;
  max-height: 260px;
  overflow-y: auto;
}

.live-pulse {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--pitch-500);
  box-shadow: 0 0 0 4px rgba(16, 185, 129, 0.18);
  animation: pulse 1.6s ease-in-out infinite;
}

@keyframes pulse {
  50% {
    opacity: 0.35;
  }
}

/* ==================== V5 空态欢迎舞台 ==================== */
.welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  padding: 0 24px;
  overflow-y: auto;
}

.welcome-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 28px 0 20px;
}

.hero-stage {
  width: min(1080px, 100%);
  padding: 30px 28px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 20px;
  background:
    radial-gradient(ellipse 65% 220px at 50% 0%, rgba(16, 185, 129, 0.065) 0%, rgba(16, 185, 129, 0) 75%),
    var(--surface);
}

.hero-brand {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 8px;
}

.welcome-slogan {
  margin: 4px 0 0;
  color: var(--ink-2);
  font-size: 13.5px;
}

/* 4 张核心能力卡 */
.feature-shortcuts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  width: 100%;
}

.feat-card {
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  border-radius: var(--r-lg);
  padding: 12px 13px;
  display: flex;
  align-items: center;
  gap: 11px;
  text-align: left;
  transition: all var(--qxc-motion);
}

.feat-card:hover:not(:disabled) {
  background: var(--surface);
  border-color: var(--pitch-500);
  transform: translateY(-2px);
  box-shadow: var(--shadow-hover);
}

.feat-card:disabled {
  opacity: 0.5;
}

.feat-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.feat-text b {
  font-size: 13px;
  color: var(--ink-1);
  font-weight: 700;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.feat-text span {
  font-size: 11.5px;
  color: var(--ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 快捷胶囊 */
.prompt-capsules-box {
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.capsules-row-1 {
  justify-content: center;
}

.capsules-row-2 {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: center;
}

.sub-capsule {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 5px 13px;
  border-radius: var(--r-pill);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
  border: 1px solid var(--hairline-strong);
  background: var(--surface);
  color: var(--ink-1);
  transition: all var(--qxc-motion);
}

.sub-capsule:hover:not(:disabled) {
  border-color: var(--pitch-500);
  color: var(--pitch-700);
  background: var(--pitch-50);
  transform: translateY(-1px);
}

.sub-capsule:disabled {
  opacity: 0.5;
}

.sub-arrow {
  font-size: 11px;
  color: var(--ink-3);
  font-weight: 700;
}

.sub-capsule:hover .sub-arrow {
  color: var(--pitch-700);
}

.sub-badge {
  font-style: normal;
  font-size: 10px;
  line-height: 1;
  padding: 3px 7px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-weight: 700;
}

.sub-badge.direct {
  background: var(--surface-tint);
  color: var(--ink-2);
}

.sub-capsule.sub-research {
  border-color: rgba(5, 150, 105, 0.3);
  background: var(--pitch-50);
}

.sub-capsule.sub-research .sub-badge {
  background: var(--pitch-600);
  color: #ffffff;
}

/* 欢迎页悬浮瓷白输入坞 */
.hero-input-card {
  width: 100%;
  background: var(--surface);
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-xl);
  box-shadow: var(--shadow-dock);
  padding: 14px 16px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion);
}

.hero-input-card:focus-within {
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px var(--qxc-green-ring), var(--shadow-dock);
}

.input-tag-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 23px;
  padding: 0 9px;
  border-radius: var(--r-pill);
  background: var(--pitch-50);
  color: var(--pitch-700);
  font-size: 11.5px;
  font-weight: 700;
  width: fit-content;
}

.tag-del-btn {
  display: inline-flex;
  align-items: center;
  border: none;
  background: transparent;
  padding: 0;
}

.hero-textarea {
  width: 100%;
  min-height: 68px;
  max-height: 180px;
  border: none;
  outline: none;
  background: transparent;
  font-family: inherit;
  font-size: 14.5px;
  line-height: 1.65;
  color: var(--ink-1);
  resize: none;
}

.welcome-attach-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px dashed var(--hairline-strong);
}

.wab-mats {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.wab-lbl {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink-3);
}

.hero-input-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-top: 1px solid var(--hairline);
  padding-top: 10px;
  flex-wrap: wrap;
}

.bar-left {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.hero-mode-seg {
  padding: 3px;
}

.mode-seg-btn {
  height: 24px;
  padding: 0 10px;
  font-size: 11.5px;
}

.tool-pill {
  height: 30px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  font-size: 12px;
}

.tool-pill.active {
  background: var(--pitch-50);
  border-color: var(--pitch-500);
  color: var(--pitch-700);
  font-weight: 700;
}

.safe-badge-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: var(--ink-3);
  background: transparent;
  border: none;
  padding: 4px 8px;
  border-radius: var(--r-pill);
  transition: all var(--qxc-motion);
}

.safe-badge-btn:hover {
  color: var(--pitch-700);
  background: var(--pitch-50);
}

.bar-right {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-left: auto;
}

.engine-badge {
  height: 30px;
  padding: 0 11px;
  border-radius: var(--r-pill);
  background: var(--surface-tint);
  font-size: 12px;
}

.send-circle-btn {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: linear-gradient(135deg, var(--pitch-600) 0%, var(--pitch-700) 100%);
  border: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 4px 12px rgba(5, 150, 105, 0.25);
  transition: all var(--qxc-motion);
}

.send-circle-btn:hover:not(:disabled) {
  transform: translateY(-1px) scale(1.04);
  box-shadow: 0 6px 16px rgba(4, 120, 87, 0.32);
}

.send-circle-btn:disabled {
  opacity: 0.42;
}

.welcome-err {
  width: min(880px, 100%);
  margin: 12px auto 0;
}

.welcome-foot {
  flex-shrink: 0;
  padding: 12px 0 16px;
  text-align: center;
}

.welcome-foot p {
  margin: 2px 0;
  font-size: 11.5px;
  color: var(--ink-3);
}

.mobile-conv-bar {
  display: none;
}

.session-credits-wrap {
  position: relative;
}

.session-credits-btn {
  border-radius: var(--r-pill);
  background: var(--gold-50, #fffbeb);
  border-color: rgba(217, 119, 6, 0.28);
  color: var(--gold-700, #b45309);
  font-weight: 700;
}

.session-credits-btn.zero {
  background: var(--pitch-50, #ecfdf5);
  border-color: rgba(5, 150, 105, 0.24);
  color: var(--pitch-700, #047857);
}

.session-credits-popover {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  width: min(390px, 90vw);
  padding: 14px;
  border-radius: var(--r-xl);
  border: 1px solid var(--hairline);
  background: rgba(255, 255, 255, 0.98);
  box-shadow: var(--shadow-modal, 0 18px 40px rgba(15, 23, 42, 0.14));
  backdrop-filter: blur(12px);
  z-index: 90;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.scp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.scp-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
  color: var(--ink-1);
}

.scp-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-3);
  cursor: pointer;
}

.scp-close:hover {
  background: var(--surface-2);
  color: var(--ink-1);
}

.scp-kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.scp-kpi {
  padding: 8px 10px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.scp-kpi span {
  font-size: 11px;
  color: var(--ink-3);
}

.scp-kpi b {
  font-size: 14px;
  font-weight: 800;
  color: var(--ink-1);
}

.scp-kpi b.gold {
  color: var(--gold-600, #d97706);
}

.scp-kpi b.emerald {
  color: var(--pitch-700, #047857);
}

.scp-list {
  max-height: 240px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.scp-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 9px;
  border-radius: var(--r-md);
  border: 1px solid var(--hairline);
  background: var(--surface);
}

.scp-row-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.scp-tool {
  font-size: 12px;
  font-weight: 700;
  color: var(--ink-1);
}

.scp-target {
  font-size: 11.5px;
  color: var(--ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.scp-meta {
  font-size: 10.5px;
  color: var(--ink-3);
}

.scp-cost {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: var(--r-pill);
  font-size: 11px;
  font-weight: 700;
  background: var(--surface-2);
  color: var(--ink-2);
}

.scp-cost.paid {
  background: var(--gold-50, #fffbeb);
  color: var(--gold-700, #b45309);
  border: 1px solid rgba(217, 119, 6, 0.24);
}

.scp-cost.cache {
  background: var(--pitch-50, #ecfdf5);
  color: var(--pitch-700, #047857);
  border: 1px solid rgba(5, 150, 105, 0.22);
}

.scp-empty {
  padding: 16px 0;
  text-align: center;
  font-size: 12px;
  color: var(--ink-3);
}

.scp-foot {
  display: flex;
  justify-content: flex-end;
  padding-top: 4px;
  border-top: 1px solid var(--hairline);
}

@media (max-width: 960px) {
  .feature-shortcuts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 768px) {
  .side,
  .plugin-dock {
    display: none !important;
  }

  .mobile-conv-bar {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 42px;
    padding: 0 12px;
    background: var(--surface);
    border-bottom: 1px solid var(--hairline);
    flex-shrink: 0;
  }

  .mobile-back-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border: none;
    background: transparent;
    color: var(--pitch-700);
    font-size: 13.5px;
    font-weight: 700;
    padding: 4px 6px;
  }

  .mobile-conv-title {
    font-size: 13.5px;
    font-weight: 700;
    color: var(--ink-1);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
  }

  .conv-tools {
    padding: 8px 12px;
  }

  .conv-title {
    display: none;
  }

  .session-materials-bar {
    padding: 6px 12px;
  }

  .scroll {
    padding: 14px 10px 8px;
  }

  .welcome {
    padding: 0 12px 16px;
  }

  .hero-stage {
    padding: 20px 14px 16px;
    gap: 16px;
  }

  .capsules-row-1 {
    flex-wrap: wrap;
    justify-content: center;
    width: auto;
    max-width: 100%;
    border-radius: var(--r-lg);
  }

  .capsules-row-2 {
    flex-wrap: wrap;
    overflow-x: visible;
    justify-content: center;
    width: 100%;
  }

  .safe-badge-btn {
    display: none;
  }
}

.conv-archive-tip {
  max-width: 1080px;
  width: calc(100% - 32px);
  margin: 0 auto 6px;
  padding: 6px 12px;
  border-radius: var(--r-pill);
  background: var(--pitch-50, #ecfdf5);
  border: 1px solid rgba(5, 150, 105, 0.22);
  color: var(--pitch-800, #065f46);
  font-size: 12px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.conv-archive-tip .cat-link,
.welcome-archive-tip .wat-link {
  margin-left: auto;
  border: none;
  background: transparent;
  color: var(--pitch-700, #047857);
  font-weight: 700;
  font-size: 12px;
  cursor: pointer;
  padding: 0 2px;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.welcome-archive-tip {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 12px;
  color: var(--ink-2);
  background: var(--surface-tint);
  border: 1px dashed rgba(5, 150, 105, 0.28);
  border-radius: var(--r-pill);
  padding: 6px 14px;
  flex-wrap: wrap;
}
</style>
