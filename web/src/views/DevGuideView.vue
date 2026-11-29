<!--
  二次开发工作台主视图（DevGuideView.vue）。

  所属模块：web/src/views/DevGuideView.vue
  主要职责：
  1. 复刻推演工作区双栏布局：左侧「二开会话列表（置顶/分组/归档/搜索）+ 二开指南入口」，
     右侧顶部常驻「安心二次开发提示条 + 一键恢复」，主体默认进入「开发会话」；
  2. 完整保留 MIT 开源二开指南 6 大分区（二开路线 / 数据与指标 / Prompt 工程 / 诊断与迭代 / 避坑清单 / AI 二开指令），
     支持指南任务卡与模板骨架一键在本机二开会话发起执行；
  3. 挂载多份自定义角色预设与规则模板弹窗（DevPresetsModal）及一键恢复中心弹窗（DevRecoveryModal）。
-->
<template>
  <div class="dev-workbench">
    <!-- 左：二开会话栏（桌面常驻；移动端在未选会话且处于会话视图时显示） -->
    <aside class="dev-side" :class="{ 'mobile-hide': mobileShowMain }">
      <DevSessionList />
    </aside>

    <!-- 右：主工作区（顶部安心提示条 + 会话工作台 / 二开指南双视图） -->
    <section class="dev-main" :class="{ 'mobile-hide': !mobileShowMain }">
      <!-- 移动端返回会话列表条 -->
      <div class="mobile-dev-bar">
        <button type="button" class="mobile-back-btn" @click="mobileBackToList">
          <QxcIcon name="studio-chevron-left" :size="15" />
          <span>会话列表</span>
        </button>
        <span class="mobile-dev-title">
          {{ dev.viewMode === 'guide' ? '二开指南与文档' : (dev.current?.title || '二次开发工作台') }}
        </span>
        <button type="button" class="qxc-btn qxc-btn-sm" @click="dev.setViewMode(dev.viewMode === 'guide' ? 'chat' : 'guide')">
          {{ dev.viewMode === 'guide' ? '回会话' : '看指南' }}
        </button>
      </div>

      <DevSafetyBanner />

      <!-- 视图 A（默认）：二次开发会话工作台 -->
      <DevChatPanel v-if="dev.viewMode === 'chat'" />

      <!-- 视图 B：二开指南与方法论（完整保留 6 Tab，支持一键发起本机二开会话） -->
      <div v-else class="dev-scroll">
        <div class="qxc-page-shell">
          <header class="qxc-page-head">
            <div class="head-brand">
              <QxcIcon name="studio-code" mount="porcelain" size="24" />
              <div class="head-meta">
                <span class="qxc-kicker">MIT 开源 · 欢迎二次开发</span>
                <h2 class="qxc-page-title">二次开发指南</h2>
                <p class="qxc-page-sub">
                  长期数据工程与 Prompt 实战沉淀 · 零冲突定制路线 · 指标与模板迭代方法论 · 一键交给本机或桌面 AI 二开
                </p>
              </div>
            </div>
            <div class="head-right-ops">
              <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="dev.setViewMode('chat')">
                <QxcIcon name="studio-chat" size="14" />
                <span>回到开发会话</span>
              </button>
              <nav class="qxc-seg-track dev-seg" role="tablist" aria-label="二次开发指南分区">
                <button
                  v-for="t in TABS"
                  :key="t.key"
                  class="qxc-seg-btn"
                  :class="{ 'is-active': activeTab === t.key }"
                  type="button"
                  role="tab"
                  :aria-selected="activeTab === t.key"
                  @click="switchTab(t.key)"
                >
                  <QxcIcon :name="t.icon" size="14" />
                  <span>{{ t.label }}</span>
                </button>
              </nav>
            </div>
          </header>

      <!-- 快捷直达条：直接跳进工作台配置页或打开完整离线 Markdown 手册 -->
      <div class="qxc-card quick-bar">
        <div class="quick-bar-meta">
          <span class="qxc-pill emerald">MIT 开源许可</span>
          <span class="quick-bar-tip">90% 定制无需改动核心源码，建议优先从模板 Prompt、自定义字段与插件入手</span>
        </div>
        <div class="quick-bar-actions">
          <button type="button" class="qxc-btn qxc-btn-primary qxc-btn-sm" @click="router.push('/extensions?tab=prompts')">
            <QxcIcon name="studio-file" size="14" />
            <span>改报告模板</span>
          </button>
          <button type="button" class="qxc-btn qxc-btn-sm" @click="router.push('/data?tab=fields')">
            <QxcIcon name="nav-stats" size="14" />
            <span>配自定义字段</span>
          </button>
          <button type="button" class="qxc-btn qxc-btn-sm" @click="router.push('/review?tab=calibration')">
            <QxcIcon name="data-backtest" size="14" />
            <span>看回测校准</span>
          </button>
          <button
            type="button"
            class="qxc-btn qxc-btn-sm"
            @click="openDoc('二开指南--数据指标与提示词工程实战-20261128')"
          >
            <QxcIcon name="studio-book" size="14" />
            <span>完整 Markdown 手册</span>
          </button>
          <button
            type="button"
            class="qxc-btn qxc-btn-sm"
            @click="openDoc('AI代码地图--功能到文件索引-20261128')"
          >
            <QxcIcon name="studio-list" size="14" />
            <span>AI 代码地图</span>
          </button>
          <button type="button" class="qxc-btn qxc-btn-sm" @click="openDoc('upgrading')">
            <QxcIcon name="ui-refresh" size="14" />
            <span>升级合并规范</span>
          </button>
        </div>
      </div>

      <!-- 1. 二开路线 -->
      <section v-if="activeTab === 'overview'" class="dev-section">
        <div class="qxc-card hero-card">
          <div class="hero-copy">
            <span class="qxc-kicker">开放边界与架构哲学</span>
            <h3 class="card-h3">面向个人与团队的零冲突定制路线</h3>
            <p class="muted-p">
              球小策 Studio 基于 MIT 协议完全开放，允许自由修改界面、数据结构、研报模板与接入外部 AI 引擎。
              结合球小策生态一年多高频版本迭代的经验，强烈推荐按<strong>「配置层 → 插件层 → 独立分支源码层」</strong>的顺序推进定制，确保未来拉取上游新版时平滑合并、不丢配置。
            </p>
          </div>
          <div class="hero-badges">
            <div class="stat-box">
              <span class="stat-k">推荐首站</span>
              <strong class="stat-v">模板 + 字段</strong>
              <span class="stat-s">零 Git 冲突</span>
            </div>
            <div class="stat-box">
              <span class="stat-k">核心契约</span>
              <strong class="stat-v">qxc.matchpack.v1</strong>
              <span class="stat-s">标准数据包规范</span>
            </div>
            <div class="stat-box">
              <span class="stat-k">协同方式</span>
              <strong class="stat-v">面向 AI 开发</strong>
              <span class="stat-s">完整代码地图导航</span>
            </div>
          </div>
        </div>

        <div class="layer-grid">
          <article
            v-for="layer in LAYERS"
            :key="layer.title"
            class="qxc-card dev-hover-card layer-card"
            :class="`tone-top-${layer.tone}`"
          >
            <div class="layer-head">
              <QxcIcon :name="layer.icon" mount="tinted" :tone="layer.tone" size="20" />
              <div class="layer-head-text">
                <span class="qxc-pill" :class="layer.pillClass">{{ layer.badge }}</span>
                <h4>{{ layer.title }}</h4>
              </div>
            </div>
            <p class="layer-desc">{{ layer.desc }}</p>
            <div class="layer-meta-box">
              <div class="meta-kv">
                <span>落点位置</span>
                <code>{{ layer.location }}</code>
              </div>
              <div class="meta-kv">
                <span>升级影响</span>
                <strong>{{ layer.upgradeNote }}</strong>
              </div>
            </div>
            <ul class="clean-list">
              <li v-for="item in layer.examples" :key="item">{{ item }}</li>
            </ul>
          </article>
        </div>

        <div class="qxc-card">
          <div class="card-head-row">
            <div>
              <h3 class="card-h3">仓库目录与可改边界速览</h3>
              <p class="muted-p">动手前先分清「随版本升级覆盖的源码资产」与「永久保留在本地的个人运行数据」。</p>
            </div>
            <button type="button" class="qxc-btn qxc-btn-sm" @click="switchTab('ai-tasks')">
              去复制 AI 二开指令 →
            </button>
          </div>
          <div class="table-wrap">
            <table class="qxc-table">
              <thead>
                <tr>
                  <th>目录 / 位置</th>
                  <th>定位与职责</th>
                  <th>定制方式建议</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in REPO_DIRS" :key="row.path">
                  <td><code class="inline-code">{{ row.path }}</code></td>
                  <td>{{ row.role }}</td>
                  <td>{{ row.advice }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- 2. 数据与指标工程 -->
      <section v-else-if="activeTab === 'data'" class="dev-section">
        <div class="qxc-card info-banner">
          <QxcIcon name="data-xg" mount="tinted" tone="emerald" size="22" />
          <div>
            <h3 class="card-h3">核心工程认知：信噪比决定研究质量上限</h3>
            <p class="muted-p">
              一年多迭代踩过的最大误区，是把几十页无差别流水账全塞进 Prompt——过载的低相关字段会稀释大模型注意力，反而掩盖关键转折信号。
              标准数据包 <code class="inline-code">qxc.matchpack.v1</code>（定义于 <code class="inline-code">mcp-football/matchpack.py</code>）按以下 <strong>6 类高信息密度维度</strong>组织特征。
            </p>
          </div>
        </div>

        <div class="dim-grid">
          <article v-for="dim in DATA_DIMENSIONS" :key="dim.title" class="qxc-card dev-hover-card dim-card">
            <div class="dim-top">
              <QxcIcon :name="dim.icon" mount="tinted" :tone="dim.tone" size="18" />
              <h4>{{ dim.title }}</h4>
            </div>
            <div class="field-tags">
              <code v-for="f in dim.fields" :key="f">{{ f }}</code>
            </div>
            <p class="dim-why"><strong>关注重点：</strong>{{ dim.focus }}</p>
            <p class="dim-pit"><strong>常见误区：</strong>{{ dim.trap }}</p>
          </article>
        </div>

        <div class="two-col-grid">
          <div class="qxc-card">
            <h3 class="card-h3">数据治理三条硬铁律</h3>
            <ul class="rule-list">
              <li>
                <strong>1. 赛前时间截断，严防数据穿越</strong>
                <span>所有赛前特征严格按开球时间 <code class="inline-code">kickoff</code> 截断筛选；<code class="inline-code">postmatch</code> 字段（完场比分、赛后统计）绝不能混入赛前推演上下文，否则回测结果失真。</span>
              </li>
              <li>
                <strong>2. 缺失保持 <code class="inline-code">null</code>，严禁填 <code class="inline-code">0</code></strong>
                <span>缺数必须写入 <code class="inline-code">pack_meta.missing</code> 并展示「暂无」。场均 <code class="inline-code">0</code> 失球代表防线稳固，而 <code class="inline-code">null</code> 代表数据源未覆盖，两者绝不能混为一谈。</span>
              </li>
              <li>
                <strong>3. 实体一律使用带源前缀 ID</strong>
                <span>跨数据源球队简写差异极大，所有关联必须使用 <code class="inline-code">demo:</code> / <code class="inline-code">local:</code> / <code class="inline-code">qxc:</code> 前缀 ID（通过 <code class="inline-code">wb_entity_links</code> 人工对齐），不能拿队名字符串硬匹配。</span>
              </li>
            </ul>
          </div>

          <div class="qxc-card">
            <div class="card-head-row">
              <h3 class="card-h3">接入自有特色指标（<code class="inline-code">custom_fields</code>）</h3>
              <button type="button" class="qxc-btn qxc-btn-sm" @click="router.push('/data?tab=fields')">
                去字段管理
              </button>
            </div>
            <p class="muted-p">
              若你有自己的量化特征（如定位球期望威胁、体能衰减系数、高温高湿影响分），无需修改表结构，3 步即可直通 Prompt：
            </p>
            <ol class="step-ol">
              <li><strong>定义口径：</strong>在「数据与情报 → 自定义字段」登记字段键名、中文标签 <code class="inline-code">label</code>、单位与计算口径；</li>
              <li><strong>智能清洗导入：</strong>在「数据导入」上传 CSV/XLSX，借助 0 Token 配方嗅探将特征值合并到对应带前缀 <code class="inline-code">fixture_id</code>（自动孤立坏行）；</li>
              <li><strong>模板直引与回测：</strong>在 Prompt 中声明优先解读 <code class="inline-code">custom_fields</code>，并在「复盘与账本」按该字段区间做 0 Token 切片回测验证有效性。</li>
            </ol>
          </div>
        </div>
      </section>

      <!-- 3. Prompt 工程 -->
      <section v-else-if="activeTab === 'prompt'" class="dev-section">
        <div class="qxc-card info-banner">
          <QxcIcon name="studio-file" mount="tinted" tone="blue" size="22" />
          <div>
            <h3 class="card-h3">职责分离：规则层管红线，模板层管视角</h3>
            <p class="muted-p">
              不要把几百字免责/缺数约束写进每一套报告 Prompt。全局术语与数据纪律已由 <code class="inline-code">engine-assets/rules/</code> 经后端统一注入；
              报告模板只需专注于<strong>输入引用顺序、证据交叉核验逻辑、反方校验条款与输出版式</strong>。
            </p>
          </div>
        </div>

        <div class="prompt-grid">
          <article v-for="p in PROMPT_PRINCIPLES" :key="p.title" class="qxc-card dev-hover-card mini-card">
            <div class="mini-head">
              <span class="num-badge">{{ p.no }}</span>
              <h4>{{ p.title }}</h4>
            </div>
            <p>{{ p.detail }}</p>
          </article>
        </div>

        <div class="qxc-card snippet-card">
          <div class="card-head-row">
            <div>
              <h3 class="card-h3">推荐模板骨架片段（可直接复制或在「工坊与插件 → 模板与 Prompt」微调）</h3>
              <p class="muted-p">该骨架内置了证据来源隔离、反方视角校验、缺失降级封顶与机器可读结构化结论输出。</p>
            </div>
            <div class="ai-task-btns">
              <button
                type="button"
                class="qxc-btn qxc-btn-primary qxc-btn-sm"
                @click="runPromptSkeletonInDev()"
              >
                <QxcIcon name="studio-send" size="14" />
                <span>在本机二开会话定制</span>
              </button>
              <button
                type="button"
                class="qxc-btn qxc-btn-sm"
                @click="copyText('snippet', PROMPT_SKELETON)"
              >
                <QxcIcon :name="copiedKey === 'snippet' ? 'studio-check' : 'social-copy'" size="14" />
                <span>{{ copiedKey === 'snippet' ? '已复制骨架 ✓' : '一键复制模板骨架' }}</span>
              </button>
            </div>
          </div>
          <pre class="code-box">{{ PROMPT_SKELETON }}</pre>
        </div>

        <div class="qxc-card">
          <h3 class="card-h3">两条生成通路的工程选型对照</h3>
          <div class="table-wrap">
            <table class="qxc-table">
              <thead>
                <tr>
                  <th>模式</th>
                  <th>工作原理</th>
                  <th>适用二次开发场景</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><span class="qxc-pill emerald">直出模式 direct</span></td>
                  <td>后端提前组装数据包、绑定材料、规则与复盘校准卡，单轮流式直出</td>
                  <td>自定义高结构化报告模板、低延迟出稿、需要稳定字段口径与节省 Token 时首选</td>
                </tr>
                <tr>
                  <td><span class="qxc-pill blue">深度研究模式 agent</span></td>
                  <td>推理引擎自主调用 MCP 取数工具、联网检索临场情报并多步交叉验证</td>
                  <td>数据包缺口较大、需要临场突发伤停核实、或编排复杂多维度研究 Skill 时选用</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- 4. 输出诊断与迭代闭环 -->
      <section v-else-if="activeTab === 'optimize'" class="dev-section">
        <div class="qxc-card">
          <div class="card-head-row">
            <div>
              <h3 class="card-h3">研报产出质量诊断矩阵（先找工程根因，再动手改模板）</h3>
              <p class="muted-p">当生成结果稳定度不符合预期时，对照症状排查数据缺口、上下文噪声或 Prompt 约束缺失。</p>
            </div>
            <button type="button" class="qxc-btn qxc-btn-sm" @click="router.push('/review?tab=calibration')">
              打开回测校准 →
            </button>
          </div>
          <div class="table-wrap">
            <table class="qxc-table">
              <thead>
                <tr>
                  <th>常见输出问题</th>
                  <th>背后工程根因</th>
                  <th>可执行技术修复动作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in DIAG_MATRIX" :key="row.symptom">
                  <td><strong>{{ row.symptom }}</strong></td>
                  <td>{{ row.cause }}</td>
                  <td>{{ row.action }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="qxc-card">
          <h3 class="card-h3">五步系统化迭代闭环（零主观猜测）</h3>
          <div class="loop-grid">
            <div v-for="step in LOOP_STEPS" :key="step.no" class="loop-item">
              <div class="loop-no">{{ step.no }}</div>
              <h4>{{ step.title }}</h4>
              <p>{{ step.desc }}</p>
            </div>
          </div>
          <div class="warn-strip">
            <QxcIcon name="studio-info" size="16" tone="gold" />
            <span>
              <strong>防过拟合经验提示：</strong>每次迭代只改 1 个变量（例如只调整某项核心特征的引用顺序或新增 1 条降级约束），积累足够样本量再对比回测切片结果；切勿因少数几场偶然波动频繁大幅改写模板。
            </span>
          </div>
        </div>
      </section>

      <!-- 5. 实战避坑清单 -->
      <section v-else-if="activeTab === 'pitfalls'" class="dev-section">
        <div class="pitfall-grid">
          <article
            v-for="pit in PITFALLS"
            :key="pit.title"
            class="qxc-card dev-hover-card pit-card"
            :class="`tone-top-${pit.pillClass}`"
          >
            <div class="pit-head">
              <span class="qxc-pill" :class="pit.pillClass">{{ pit.level }}</span>
              <h4>{{ pit.title }}</h4>
            </div>
            <p class="pit-detail">{{ pit.detail }}</p>
            <div class="pit-fix">
              <span class="pit-fix-label">防线与校验</span>
              <code>{{ pit.check }}</code>
            </div>
          </article>
        </div>
      </section>

      <!-- 6. 一键 AI 二开指令 -->
      <section v-else class="dev-section">
        <div class="qxc-card info-banner">
          <QxcIcon name="insight-spark" mount="tinted" tone="gold" size="22" />
          <div>
            <h3 class="card-h3">复制即用：让外部桌面 AI 帮你安全完成二次开发</h3>
            <p class="muted-p">
              适用于 <strong>WorkBuddy / 豆包工作台（桌面版）/ 千问工作台 / Qoder / Codex / Trae / Cursor / Claude Code</strong>。
              点击下方任意任务卡复制完整指令并粘贴到你的 AI 编程工具中，指令已内置「先读架构地图、严禁硬编码密钥、合规措辞与跑完必检验证」约束。
            </p>
          </div>
        </div>

        <div class="ai-cards-grid">
          <article
            v-for="task in AI_TASKS"
            :key="task.key"
            class="qxc-card dev-hover-card ai-task-card"
            :class="`tone-top-${task.pillClass}`"
          >
            <div class="ai-task-top">
              <span class="qxc-pill" :class="task.pillClass">{{ task.tag }}</span>
              <div class="ai-task-btns">
                <button
                  type="button"
                  class="qxc-btn qxc-btn-primary qxc-btn-sm"
                  @click="runGuideTaskInDev(task)"
                >
                  <QxcIcon name="studio-send" size="14" />
                  <span>在本机二开会话执行</span>
                </button>
                <button
                  type="button"
                  class="qxc-btn qxc-btn-sm"
                  @click="copyText(task.key, task.prompt)"
                >
                  <QxcIcon :name="copiedKey === task.key ? 'studio-check' : 'social-copy'" size="14" />
                  <span>{{ copiedKey === task.key ? '已复制 ✓' : '复制指令' }}</span>
                </button>
              </div>
            </div>
            <h4 class="ai-task-title">{{ task.title }}</h4>
            <p class="muted-p">{{ task.desc }}</p>
            <pre class="code-box compact">{{ task.prompt }}</pre>
          </article>
        </div>
      </section>
    </div>
  </div>
    </section>

    <!-- 多份角色预设/规则模板弹窗 + 一键恢复中心弹窗 -->
    <DevPresetsModal />
    <DevRecoveryModal />
  </div>
</template>

<script setup>
/**
 * 二次开发工作台主视图：双栏会话工作台 + 安心提示条一键恢复 + 原有 6 Tab 二开指南联动。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import QxcIcon from '../components/common/QxcIcon.vue'
import DevSessionList from '../components/dev/DevSessionList.vue'
import DevSafetyBanner from '../components/dev/DevSafetyBanner.vue'
import DevChatPanel from '../components/dev/DevChatPanel.vue'
import DevPresetsModal from '../components/dev/DevPresetsModal.vue'
import DevRecoveryModal from '../components/dev/DevRecoveryModal.vue'
import { useDevStore } from '../stores/dev'

const route = useRoute()
const router = useRouter()
const dev = useDevStore()

const mobileShowMain = computed(() => Boolean(dev.currentId || dev.viewMode === 'guide'))

function mobileBackToList() {
  dev.setViewMode('chat')
  dev.startBlankNewSession()
}

onMounted(async () => {
  await dev.bootstrap()
  const qView = typeof route.query.view === 'string' ? route.query.view : ''
  const qTab = typeof route.query.tab === 'string' ? route.query.tab : ''
  if (qView === 'guide' || VALID_TABS.has(qTab)) {
    dev.setViewMode('guide')
  } else {
    dev.setViewMode('chat')
  }
})

const TABS = [
  { key: 'overview', label: '二开路线', icon: 'studio-rocket' },
  { key: 'data', label: '数据与指标', icon: 'nav-stats' },
  { key: 'prompt', label: 'Prompt 工程', icon: 'studio-file' },
  { key: 'optimize', label: '诊断与迭代', icon: 'data-backtest' },
  { key: 'pitfalls', label: '避坑清单', icon: 'studio-alert' },
  { key: 'ai-tasks', label: 'AI 二开指令', icon: 'insight-spark' },
]
const VALID_TABS = new Set(TABS.map((t) => t.key))

const activeTab = computed(() => {
  const q = typeof route.query.tab === 'string' ? route.query.tab : ''
  return VALID_TABS.has(q) ? q : 'overview'
})

/** 切换顶部二级分页并同步路由查询参数 */
function switchTab(key) {
  if (key === activeTab.value && route.query.tab === key) return
  router.replace({ query: { ...route.query, tab: key } })
}

/** 唤醒全局离线指南抽屉并直接定位到指定文档 */
function openDoc(slug) {
  window.dispatchEvent(new CustomEvent('qxc:open-offline-docs', { detail: { slug } }))
}

/** 从二开指南 AI 任务卡一键发起本机二开会话 */
async function runGuideTaskInDev(task) {
  const roleMap = {
    ai_prompt: { rolePresetId: 'prompt_tuner', rulePackIds: ['prompt_assets', 'data_engineering'] },
    ai_fields: { rolePresetId: 'data_plugin', rulePackIds: ['data_engineering', 'code_map'] },
    ai_plugin: { rolePresetId: 'data_plugin', rulePackIds: ['plugin_sdk', 'data_engineering', 'code_map'] },
    ai_feature: { rolePresetId: 'architect', rulePackIds: ['code_map', 'frontend_v5'] },
  }
  const cfg = roleMap[task.key] || { rolePresetId: 'architect', rulePackIds: ['code_map'] }
  await dev.startTaskFromGuide({
    title: task.title,
    prompt: task.prompt,
    rolePresetId: cfg.rolePresetId,
    rulePackIds: cfg.rulePackIds,
  })
}

/** 从模板骨架卡片一键发起定制会话 */
async function runPromptSkeletonInDev() {
  await dev.startTaskFromGuide({
    title: '基于骨架定制报告 Prompt',
    rolePresetId: 'prompt_tuner',
    rulePackIds: ['prompt_assets', 'data_engineering'],
    prompt: `请基于下面推荐的报告模板骨架，结合我关注的联赛与研究偏好，帮我定制一份高信噪比报告 Prompt（输出供我在工坊保存为用户自建模板，不要修改内置资产）。先向我确认关注场景：\n\n\`\`\`markdown\n${PROMPT_SKELETON}\n\`\`\``,
  })
}

const copiedKey = ref('')
let copyTimer = null

/** 复制文本到剪贴板并触发 2.5 秒状态反馈（兼容非 HTTPS 环境降级拷贝） */
async function copyText(key, text) {
  let ok = false
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      ok = true
    }
  } catch {
    ok = false
  }
  if (!ok) {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.left = '-9999px'
      document.body.appendChild(ta)
      ta.select()
      ok = document.execCommand('copy')
      document.body.removeChild(ta)
    } catch {
      ok = false
    }
  }
  if (ok) {
    copiedKey.value = key
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copiedKey.value = ''
    }, 2500)
  }
}

const LAYERS = [
  {
    badge: '首选 · 零源码改动',
    pillClass: 'emerald',
    icon: 'studio-file',
    tone: 'emerald',
    title: 'L0 零代码配置与资产层',
    desc: '在工作台图形界面直接新建定制报告 Prompt、私人 Skill、Agent 角色、自定义数据字段与智能清洗配方。',
    location: 'data/user-assets/ · data/workbench.db',
    upgradeNote: '上游发版零冲突，跟随 .qxcbackup 完整迁移',
    examples: [
      '按特定联赛或让步/大小球专题拆出独立 Prompt 模板',
      '通过「自定义字段」+「智能数据导入」接入独有指标',
      '用「复盘校准卡」把历史回测结论自动注回新会话',
    ],
  },
  {
    badge: '推荐 · 隔离扩展',
    pillClass: 'blue',
    icon: 'nav-tools',
    tone: 'blue',
    title: 'L1–L3 插件与数据源扩展层',
    desc: '按 qxc.datasource.v1 协议或插件 SDK 封装自有数据源、后端 REST 路由或前端独立面板，不改宿主代码。',
    location: 'plugins/ · plugin-sdk/',
    upgradeNote: '与核心源码解耦，通过插件校验器独立打包',
    examples: [
      '接入自有 MySQL/API/本地爬虫数据为数据源插件',
      '封装整套专题模板包与 Skill 打包分享（L1）',
      '为工作台挂载独立数据看板或工具栏插槽（L3）',
    ],
  },
  {
    badge: '进阶 · 架构全开放',
    pillClass: 'gold',
    icon: 'studio-code',
    tone: 'gold',
    title: 'Git 独立分支源码深改层',
    desc: '自由改造前端 Vue3 视图、FastAPI 接口、数据包组装规则（mcp-football）与结算回测算法。',
    location: 'custom/* 分支（web/ · server/ · mcp-football/）',
    upgradeNote: '改造前备份并建分支，按 UPGRADING.md rebase/merge 上游',
    examples: [
      '调整回测维度切片或自定义指标衍生计算规则',
      '定制企业内部展示界面或接入自研模型调度链路',
      '配合 AI 代码地图快速新增页面或领域接口',
    ],
  },
]

const REPO_DIRS = [
  { path: 'web/src/', role: 'Vue3 前端源码（V5 绿茵精工主题与各工作区视图）', advice: '可建分支深改，改完需重新执行 npm run build' },
  { path: 'server/app/', role: 'FastAPI 后端（路由/服务/契约/引擎适配器）', advice: '新增路由务必挂 QxcRoute 契约并同步 gen_api_docs.py' },
  { path: 'mcp-football/', role: 'football-data 门面服务与标准数据包组装器', advice: '修改字段或装配逻辑后跑 test_mcp_contract.py 校验' },
  { path: 'engine-assets/', role: '随包内置规则、默认报告模板、公开 Skill 与演示库', advice: '升级会被覆盖；个人修改请放到 data/user-assets/ 或界面自建' },
  { path: 'data/user-assets/', role: '运行期个人自建 Prompt、Skill、角色与扩展知识库', advice: '升级绝对保留，建议优先把个性化规则放这里' },
  { path: 'ai-docs/', role: '面向开发者与外部编码 AI 的公开任务书与代码地图', advice: '改完结构或接口必须同步更新对应说明与索引' },
]

const DATA_DIMENSIONS = [
  {
    icon: 'data-xg',
    tone: 'emerald',
    title: '1. 攻防质量与期望值（xG / xGA）',
    fields: ['home_xg_per_game', 'away_xga_per_game', 'home_xg_matches_played', 'season_fallback_warning'],
    focus: '比单纯胜负平更能反映攻防真实水准与把握机会稳定性。',
    trap: '脱离 matches_played 样本量直接引用均数；赛季前 3 轮小样本方差极大，必须配合样本警告降权。',
  },
  {
    icon: 'nav-stats',
    tone: 'blue',
    title: '2. 主客场严格拆分与加权近期走势',
    fields: ['home_stats', 'away_stats', 'home_stats_detailed', 'home_form_weighted'],
    focus: '只用主队主场表对比客队客场表，重点提取禁区内射门 shots_inside_box_pg 与射正率。',
    trap: '把总榜数据与主客场分榜混用，或被虚假控球率误导，忽略真正进入威胁区域的射门占比。',
  },
  {
    icon: 'studio-time',
    tone: 'gold',
    title: '3. 赛程密度与体能恢复窗口',
    fields: ['rest_analysis', 'home_future', 'away_future'],
    focus: '对比两队距上一场休息小时差，以及开球后 3~7 天是否紧接洲际杯赛/关键战（预判轮换动机）。',
    trap: '只看过去已踢赛程、漏看未来赛程，容易误判一周双赛强队的战略留力意图。',
  },
  {
    icon: 'data-injury',
    tone: 'rose',
    title: '4. 关键位伤停与临场阵容落地',
    fields: ['home_injuries', 'home_injury_priority_checks', 'home_lineup', 'injury_status_meta'],
    focus: '区分「长期边缘替补缺阵」与「核心中轴/主射手新增伤停」，重点看赛前 1 小时阵容是否确认。',
    trap: '仅按伤停列表人数多寡下结论，或把未联网核实的传闻当成已确认首发缺失。',
  },
  {
    icon: 'data-h2h',
    tone: 'blue',
    title: '5. 历史交锋时效性与教练体系',
    fields: ['h2h_lastn_list_norm', 'h2h_lastn_ctx', 'coach_analysis'],
    focus: '核查近 2~3 年同一主帅/相近班底下的风格克制关系与近期碰面变化。',
    trap: '直接引用 5 年以上甚至跨年代的纯历史胜负统计，忽视阵型与主教练更迭。',
  },
  {
    icon: 'data-market',
    tone: 'violet',
    title: '6. 市场参考值结构与变动方向',
    fields: ['odds_analysis', 'market_insights', 'ou_insights', 'odds_opening_list'],
    focus: '将市场参考值视为多源先验共识信号：观察初始→即时变动方向、机构离散度与基本面是否背离。',
    trap: '只看单一时刻瞬时数值，或当基本面与市场变动显著背离时未进一步核查突发消息。',
  },
]

const PROMPT_PRINCIPLES = [
  { no: '01', title: '锁定唯一事实边界', detail: '开篇限定仅依据标准数据包 qxc.matchpack.v1、已绑定用户材料与本次联网核实；未出现的数据强制输出「暂无」。' },
  { no: '02', title: '先列事实，后给倾向', detail: '强制输出顺序：关键数字摘录（带出处与样本数）→ 攻防对位分析 → 市场交叉校验 → 研判倾向，杜绝先射箭再画靶。' },
  { no: '03', title: '强制内置反方视角', detail: '每份模板必须留出「反向依据与失效条件」段落，迫使模型主动寻找可能推翻自身判断的漏洞。' },
  { no: '04', title: '显式置信度封顶规则', detail: '在 Prompt 明确边界：当 pack_meta.missing 缺口较大或主力伤停未核实时，置信度不得给到「高」；证据不足直写「暂无」。' },
  { no: '05', title: '按场景拆分专用模板', detail: '建议将联赛特性差异大的场景拆为独立子模板，精简聚焦字段，比试图用一套大而全 Prompt 覆盖所有赛事更稳定。' },
  { no: '06', title: '善用直出与深度分工', detail: '高确定性批量出稿用直出（direct）稳定版式并省 Token；信息残缺的焦点场次开深度研究（agent）+ 联网核实。' },
]

const PROMPT_SKELETON = `## 数据源与纪律
1. 仅使用本场标准数据包（qxc.matchpack.v1）、用户自定义字段 custom_fields 与已绑定材料；缺项或值为 null 一律写「暂无」。
2. 严禁引用 postmatch 字段（赛后比分/统计）；所有均数指标必须标注样本场次（*_matches_played）。

## 分析步骤
1. 【核心指标摘录】按主客场拆分列出近期 xG/xGA、禁区内射门、休息小时差（rest_analysis）与自定义字段。
2. 【临场与市场校验】核对关键位伤停（injury_priority_checks）、未来赛程负荷（*_future）与市场参考值变动方向/离散度是否背离基本面。
3. 【反方视角与失效条件】必须给出至少 2 条可能推翻当前主推结论的反面事实或临场风险。

## 研判倾向（可冻结）
- 若核心攻防/阵容缺项超过 40%，置信度最高限制为「中」；依据严重不足时结论必须写「暂无（依据不足）」。
- 输出规范结尾行：研判倾向：<方向>｜置信度：<高/中/低>｜依据：<80字内指标摘要>`

const DIAG_MATRIX = [
  {
    symptom: '通篇泛泛而谈、像资讯通稿',
    cause: '上下文杂项字段过多稀释注意力，或模板未要求指标带数值和样本量',
    action: '精简模板关注字段列表，明确每条核心判断必须带出具体字段名与数值对比',
  },
  {
    symptom: '编造不存在的转会或旧赛季战绩',
    cause: '未关闭脑补习惯，或核心字段缺失但未严格要求输出「暂无」',
    action: '在模板写明检查 pack_meta.missing；对关键场次启用联网核实或手动附加参考材料',
  },
  {
    symptom: '模型盲目乐观、频繁输出「高」置信度',
    cause: '模板缺少不确定性降级封顶规则，且未回注历史复盘误差反馈',
    action: '加入置信度封顶条款（缺阵容/高离散度降级），并在推演页开启「注入复盘校准卡」',
  },
  {
    symptom: '特定联赛或杯赛长期存在系统偏差',
    cause: '不同联赛攻防节奏、战意机制差异显著，单一通用模板难兼顾',
    action: '到「复盘与账本 → 回测校准」按联赛与方法切片排查，针对性复制定制一套专用模板',
  },
]

const LOOP_STEPS = [
  { no: 'STEP 1', title: '赛前冻结留痕', desc: '报告末尾形成明确倾向后一键冻结，写入不可篡改的本地判断台账（judgments.db）。' },
  { no: 'STEP 2', title: '90 分钟自动结算', desc: '完场后系统按官方 90 分钟比分自动判定方向与大小球维度结算状态。' },
  { no: 'STEP 3', title: '0 Token 四维回测', desc: '纯 Python 按联赛、分析方法、置信度与自定义字段区间切片，零消耗定位偏差点。' },
  { no: 'STEP 4', title: '校准卡回注会话', desc: '将系统提炼的高频偏差规律一键注入后续研究上下文，提前预警相似误区。' },
  { no: 'STEP 5', title: '单变量迭代验证', desc: '每次只微调 1 组字段权重或 1 条 Prompt 约束，待足够样本积累后再对比结果，防过拟合。' },
]

const PITFALLS = [
  {
    level: '高危 · 数据错配',
    pillClass: 'rose',
    title: '实体 ID 禁止只存队名字符串',
    detail: '不同数据源的译名、缩写与青年队命名差异极大。所有导入、关联与判断入库必须使用带源前缀 ID（demo: / local: / qxc:），跨源通过 wb_entity_links 对齐。',
    check: 'server/.venv/bin/python tests/test_matchpack.py',
  },
  {
    level: '红线 · 开源安全',
    pillClass: 'rose',
    title: '严禁把真实凭据、.env 或 *.db 提交进 Git',
    detail: '本地密钥只能落在 server/.env 或数据根 credentials.env，通过根目录 qxc_credentials.py 读取。每次 commit 前务必做暂存区审计，禁止 git add -A。',
    check: 'server/.venv/bin/python scripts/security_audit.py --staged',
  },
  {
    level: '成本 · 频控熔断',
    pillClass: 'gold',
    title: '二次编写数据源插件必须做缓存与频控',
    detail: '避免在循环任务或异常重试中高频重复调用外部计费数据接口；特征统计、清洗与回测尽量复用本地 0 Token Python 计算通路。',
    check: 'tests/test_datasource_plugins.py & tests/test_backup_and_scheduler.py',
  },
  {
    level: '架构 · 升级保留',
    pillClass: 'gold',
    title: '不改引擎内核、不把个人资产放进 engine-assets/',
    detail: '业务层只依赖 server/app/engine/adapter.py；个人定制 Skill/角色/规则放到 data/user-assets/ 或独立 Git 分支，否则上游升级会被直接覆盖。',
    check: 'UPGRADING.md + tests/test_builtin_assets.py',
  },
  {
    level: '契约 · AI 协作',
    pillClass: 'blue',
    title: '新增后端路由必须登记契约与 ai_note',
    detail: '所有 REST 路由使用 APIRouter(..., route_class=QxcRoute)，报错走 QxcError 注册表并给出可执行 fix，改完自动重生成速查文档。',
    check: 'scripts/gen_api_docs.py && tests/test_ai_contract.py',
  },
  {
    level: '维护 · 可回退',
    pillClass: 'emerald',
    title: '深改前先导 .qxcbackup 快照并拉分支',
    detail: '开始源码改造前先从系统设置导出离线备份，并在本地创建独立特性分支；合入新版时按 UPGRADING.md 的安全合并命令执行，绝不强行重置工作区。',
    check: '设置页 → 备份与同步 / git checkout -b custom/my-feature',
  },
]

const AI_TASKS = [
  {
    key: 'ai_prompt',
    tag: '最常用 · 零冲突',
    pillClass: 'emerald',
    title: '1. 定制专属赛前/专题报告 Prompt 模板',
    desc: '让编码 AI 根据你关注的联赛或数据维度，帮你生成符合规范的高信噪比 Prompt，直接导入工作台使用。',
    prompt: `请先读取当前仓库根目录 AGENTS.md、ai-docs/AI代码地图--功能到文件索引-20261128.md、engine-assets/report-prompts/prematch.md 以及 engine-assets/rules/01-expression.md。
任务目标：帮我设计一套定制报告 Prompt（面向用户自建模板，不要覆盖系统内置只读资产，输出供我在「工坊与插件 → 模板与 Prompt」新建使用）。
定制要求：
1. 重点聚焦 qxc.matchpack.v1 中的主客场拆分期望攻防（xG/xGA + 样本量 *_matches_played）、近场加权趋势、赛程休息差（rest_analysis + *_future）、关键伤停优先级与市场参考值背离检查；
2. 强制要求「先事实、再对照、后分析」，包含「反方视角/失效条件」与置信度封顶条款（缺失率高或阵容待核实最高只给「中」，依据不足写「暂无」）；
3. 严格遵守 01-expression.md 合规术语（禁止任何涉彩俗称与过度承诺），结尾保留机器可读「研判倾向（可冻结）」格式与免责行。`,
  },
  {
    key: 'ai_fields',
    tag: '数据工程 · 特征扩展',
    pillClass: 'blue',
    title: '2. 接入自有特色指标与自定义清洗配方',
    desc: '把你本地整理好的 Excel/CSV 特征表，通过自定义字段与 0 Token 清洗配方稳定接入标准数据包。',
    prompt: `请先读取 AGENTS.md、ai-docs/使用任务书--自带数据导入与数据源选择-写给编码AI-20261027.md 和 ai-docs/参考--标准数据包字段说明-写给编码AI-20261028.md。
检查 server/app/services/data_cleaner_service.py 与 local_import_service.py 的机制后，指导或协助我完成以下定制：
1. 列出我需要准备的 CSV 列名规范（必须包含带源前缀或可映射的标准开球时间与主客队标识，禁止拿队名硬关联）；
2. 设计对应 custom_field_defs 注册信息（含键名、中文标签、单位与计算口径说明），确保缺失值保持 null 而非 0；
3. 如需扩展数据清洗算子，请严格遵循 ALLOWED_OPS 白名单，改完运行：
   cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_data_cleaner.py tests/test_local_import.py`,
  },
  {
    key: 'ai_plugin',
    tag: '数据源 · 隔离扩展',
    pillClass: 'violet',
    title: '3. 编写第三方数据源插件（qxc.datasource.v1）',
    desc: '将你自己的私有接口、本地历史库或爬虫清洗库接入 Studio 门面工具，不修改主程序源码。',
    prompt: `请先读取 AGENTS.md、ai-docs/二开任务书--插件开发-写给编码AI-20261027.md 和 mcp-football/matchpack.py。
任务目标：使用 scripts/qxc_plugin.py 为我脚手架创建一个符合 qxc.datasource.v1 规范的第三方数据源插件。
硬性约束：
1. 严格区分赛前特征与 postmatch（严防赛后数据穿越），缺失字段保留 null 不得填充 0；
2. 密钥/API Token 禁止硬编码在代码或 JSON 中，必须声明通过插件密钥或本机凭据文件注入；
3. 对外部请求做好合理超时、缓存与频率限制；
4. 完成后运行 mcp 契约与插件测试验证覆盖度与返回外壳：
   cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_datasource_plugins.py tests/test_mcp_contract.py`,
  },
  {
    key: 'ai_feature',
    tag: '源码深改 · 全栈协同',
    pillClass: 'gold',
    title: '4. 基于代码地图新增前端页面或后端功能',
    desc: '直接修改 Vue3 前端或 FastAPI 后端源码，并确保满足 AI 可读接口契约、凭据安全审计与升级分支规范。',
    prompt: `请先完整阅读根目录 AGENTS.md、CONTRIBUTING.md、UPGRADING.md 以及 ai-docs/AI代码地图--功能到文件索引-20261128.md。
在我确认需求细节前，请先：
1. 检查当前 git status 与分支，建议先切出独立二开分支并提醒我导出 .qxcbackup 备份；
2. 基于代码地图给出最小影响面修改方案（如需新增后端路由，必须使用 QxcRoute、在 contract/errors|codes 注册错误码与三段式 ai_note，并跑 scripts/gen_api_docs.py）；
3. 修改完成后同步更新 ai-docs/AI代码地图 与文件中文头注释，执行：
   cd web && npm run build
   cd ../server && .venv/bin/python tests/test_ai_contract.py && .venv/bin/python ../scripts/security_audit.py
4. 注意：不要把测试数据库 *.db 或 .env 加入 git 暂存区，不要自动执行 git commit/push 除非我明确确认。`,
  },
]
</script>

<style scoped>
.dev-workbench {
  display: flex;
  height: 100%;
  min-height: 0;
}

.dev-side {
  width: 256px;
  flex-shrink: 0;
  min-height: 0;
  background: rgba(255, 255, 255, 0.56);
}

.dev-main {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.mobile-dev-bar {
  display: none;
}

.head-right-ops {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.ai-task-btns {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dev-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
}

.head-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.head-meta {
  min-width: 0;
}

.dev-seg {
  flex-wrap: wrap;
}

/* 快捷动作条 */
.quick-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 18px;
  padding: 16px 20px;
}

.quick-bar-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.quick-bar-tip {
  font-size: 13px;
  color: var(--ink-2);
}

.quick-bar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 主区域卡片统一舒适内边距，避免标签/文字/代码块贴边 */
.dev-section {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.dev-section .qxc-card {
  padding: 22px 24px;
}

.dev-hover-card {
  transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease;
}

.dev-hover-card:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-hover);
  border-color: var(--hairline-strong);
}

/* 语义顶边点缀条 */
.tone-top-emerald { border-top: 3px solid rgba(5, 150, 105, 0.55); }
.tone-top-blue { border-top: 3px solid rgba(37, 99, 235, 0.52); }
.tone-top-gold { border-top: 3px solid rgba(217, 119, 6, 0.55); }
.tone-top-rose { border-top: 3px solid rgba(225, 29, 72, 0.58); }
.tone-top-violet { border-top: 3px solid rgba(124, 58, 237, 0.52); }

/* Hero 概览卡 */
.hero-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  flex-wrap: wrap;
  background: linear-gradient(135deg, #ffffff 0%, #f4fbf8 100%);
}

.hero-copy {
  flex: 1 1 380px;
  min-width: 0;
}

.hero-badges {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  flex: 0 1 460px;
}

.stat-box {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  padding: 14px 16px;
  border-radius: var(--r-lg);
  background: var(--surface);
  border: 1px solid var(--hairline);
}

.stat-k {
  font-size: 11.5px;
  color: var(--ink-3);
}

.stat-v {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--ink-1);
  word-break: keep-all;
}

.stat-s {
  font-size: 11.5px;
  color: var(--pitch-700);
}

.card-h3 {
  margin: 0 0 6px;
  font-size: 16px;
  font-weight: 700;
  color: var(--ink-1);
}

.card-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.card-head-row .card-h3 {
  margin-bottom: 4px;
}

.muted-p {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-2);
}

/* 多列网格 */
.layer-grid,
.dim-grid,
.prompt-grid,
.pitfall-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 16px;
}

/* AI 二开指令 2x2 对称大卡片 */
.ai-cards-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
}

.two-col-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
  gap: 16px;
}

.layer-card,
.dim-card,
.pit-card,
.ai-task-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* 二开分层卡片头 */
.layer-head {
  display: flex;
  align-items: center;
  gap: 12px;
}

.layer-head-text {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  min-width: 0;
}

.layer-head-text h4,
.dim-top h4,
.mini-head h4,
.pit-head h4,
.ai-task-title {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
  line-height: 1.4;
  color: var(--ink-1);
}

.dim-top {
  display: flex;
  align-items: center;
  gap: 10px;
}

.layer-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-2);
}

.layer-meta-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
}

.meta-kv {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--ink-2);
}

.meta-kv span {
  color: var(--ink-3);
  flex-shrink: 0;
}

.inline-code,
.meta-kv code,
.field-tags code,
.pit-fix code {
  font-family: var(--font-mono);
  font-size: 12px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--surface-2);
  color: var(--pitch-800);
  overflow-wrap: break-word;
}

.clean-list,
.step-ol {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-2);
}

.clean-list li::marker {
  color: var(--pitch-600);
}

.rule-list {
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.rule-list li {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 12px 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-2);
}

.rule-list strong {
  color: var(--ink-1);
}

/* 顶部说明条 */
.info-banner {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 18px 22px;
  background: linear-gradient(135deg, #ffffff 0%, #f5fbf8 100%);
}

.field-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.dim-why,
.dim-pit,
.pit-detail {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-2);
}

.dim-pit strong {
  color: var(--rose-600);
}

.mini-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mini-card p {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ink-2);
}

.mini-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.num-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 9px;
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.16);
  color: var(--pitch-700);
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 700;
  flex-shrink: 0;
}

/* 避坑清单卡片头部纵向排布，彻底避免胶囊与标题互挤 */
.pit-head {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
}

.pit-fix {
  margin-top: auto;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
}

.pit-fix-label {
  font-size: 11.5px;
  font-weight: 700;
  color: var(--ink-3);
}

.pit-fix code {
  display: block;
  width: 100%;
  padding: 6px 8px;
  background: var(--surface);
  border: 1px solid var(--hairline);
  white-space: pre-wrap;
  overflow-wrap: break-word;
  word-break: normal;
}

/* AI 二开指令卡片布局 */
.ai-task-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.code-box {
  margin: 0;
  padding: 14px 16px;
  border-radius: var(--r-md);
  background: #0f172a;
  color: #e2e8f0;
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.68;
  white-space: pre-wrap;
  overflow-wrap: break-word;
  word-break: normal;
  overflow-x: auto;
  border: 1px solid rgba(15, 23, 42, 0.16);
}

.code-box.compact {
  margin-top: auto;
  height: 224px;
  overflow-y: auto;
}

.code-box.compact::-webkit-scrollbar-thumb {
  background: rgba(148, 163, 184, 0.35);
}

/* 表格规范 */
.table-wrap {
  width: 100%;
  overflow-x: auto;
  border-radius: var(--r-lg);
  border: 1px solid var(--hairline);
  background: var(--surface);
}

.qxc-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.qxc-table th {
  padding: 11px 14px;
  text-align: left;
  font-weight: 700;
  font-size: 12.5px;
  color: var(--ink-2);
  background: var(--surface-tint);
  border-bottom: 1px solid var(--hairline);
  white-space: nowrap;
}

.qxc-table td {
  padding: 12px 14px;
  border-bottom: 1px solid var(--hairline);
  color: var(--ink-2);
  line-height: 1.6;
  vertical-align: top;
}

.qxc-table tbody tr:last-child td {
  border-bottom: none;
}

.qxc-table tbody tr:hover td {
  background: var(--surface-tint);
}

/* 五步闭环 */
.loop-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-top: 14px;
}

.loop-item {
  padding: 14px 16px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  border-top: 3px solid var(--pitch-500);
}

.loop-no {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
  color: var(--pitch-700);
}

.loop-item h4 {
  margin: 5px 0 6px;
  font-size: 14px;
  color: var(--ink-1);
}

.loop-item p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--ink-2);
}

.warn-strip {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-top: 16px;
  padding: 13px 16px;
  border-radius: var(--r-md);
  background: var(--gold-50);
  border: 1px solid var(--gold-200);
  font-size: 13px;
  line-height: 1.65;
  color: var(--gold-700);
}

@media (max-width: 1120px) {
  .loop-grid {
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  }
}

@media (max-width: 960px) {
  .ai-cards-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 768px) {
  .dev-side,
  .dev-main {
    width: 100%;
  }

  .mobile-hide {
    display: none;
  }

  .mobile-dev-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 8px 12px;
    border-bottom: 1px solid var(--hairline);
    background: rgba(255, 255, 255, 0.9);
  }

  .mobile-back-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border: none;
    background: transparent;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }

  .mobile-dev-title {
    font-size: 13.5px;
    font-weight: 700;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .dev-section .qxc-card {
    padding: 16px;
  }

  .quick-bar {
    padding: 14px 16px;
  }

  .hero-badges {
    grid-template-columns: 1fr;
    flex: 1 1 100%;
  }

  .layer-grid,
  .dim-grid,
  .prompt-grid,
  .pitfall-grid,
  .two-col-grid {
    grid-template-columns: 1fr;
  }

  .info-banner {
    flex-direction: column;
    align-items: flex-start;
    padding: 16px;
  }
}
</style>
