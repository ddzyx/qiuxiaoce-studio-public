<!--
  Skill、Agent 角色与内置规则管理标签页（SkillsAgentsTab.vue）

  所属模块：web/src/components/extensions/SkillsAgentsTab.vue
  主要职责：
  1. 已装 Skill（/api/workshop/skills）：内置与保留项只读，自建 Skill 可新建/编辑/删除；
  2. Agent 角色（/api/workshop/agents）：展示内置编排者与角色，自建角色可新建/编辑/删除；
  3. 内置规则（/api/workshop/rules）：展示引擎注入状态与只读行为规则全文。
-->
<template>
  <div class="sa-wrap">
    <div class="sub-bar">
      <div class="qxc-seg-track" role="tablist" aria-label="工坊资产分类">
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'skills' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'skills'"
          @click="subTab = 'skills'"
        >
          <QxcIcon name="nav-tools" size="14" />
          <span>Skill 技能 ({{ skills.length }})</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'agents' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'agents'"
          @click="subTab = 'agents'"
        >
          <QxcIcon name="studio-cpu" size="14" />
          <span>Agent 角色 ({{ agents.length }})</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'rules' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'rules'"
          @click="switchSub('rules')"
        >
          <QxcIcon name="studio-book" size="14" />
          <span>内置规则 ({{ rules.length }})</span>
        </button>
        <button
          class="qxc-seg-btn"
          :class="{ 'is-active': subTab === 'bindings' }"
          type="button"
          role="tab"
          :aria-selected="subTab === 'bindings'"
          @click="switchSub('bindings')"
        >
          <QxcIcon name="studio-check" size="14" />
          <span>默认绑定 ({{ scenes.length }})</span>
        </button>
      </div>
      <div class="sub-ops">
        <button
          v-if="subTab === 'skills'"
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          type="button"
          :disabled="app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="openSkill(null)"
        >
          <QxcIcon name="studio-plus" size="14" />
          <span>新建 Skill</span>
        </button>
        <button
          v-else-if="subTab === 'agents'"
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          type="button"
          :disabled="app.readonly"
          :title="app.readonly ? app.readonlyHint : ''"
          @click="openAgent(null)"
        >
          <QxcIcon name="studio-plus" size="14" />
          <span>新建角色</span>
        </button>
        <button
          v-else-if="subTab === 'bindings'"
          class="qxc-btn qxc-btn-ghost qxc-btn-sm"
          type="button"
          :disabled="app.readonly || bindingSaving"
          @click="resetBindings"
        >
          <span>恢复推荐默认</span>
        </button>
        <button
          v-if="subTab === 'bindings'"
          class="qxc-btn qxc-btn-primary qxc-btn-sm"
          type="button"
          :disabled="app.readonly || bindingSaving"
          @click="saveBindings"
        >
          <span>{{ bindingSaving ? '保存中…' : '保存默认绑定' }}</span>
        </button>
        <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="loadAll">
          <QxcIcon name="ui-refresh" size="14" />
          <span>刷新</span>
        </button>
      </div>
    </div>

    <ErrorNotice v-if="loadError" :error="loadErrorDetail || loadError" title="工坊资产加载失败" />

    <!-- ============ Skills ============ -->
    <section v-if="subTab === 'skills'" class="sec-body">
      <p class="tip">
        引擎扫描内置与用户数据目录（<code>user-assets/skills</code>）；新建推演时加载。支持独立启用/停用，也可用「去推演使用」在输入框一键指定。
      </p>
      <div v-if="skills.length" class="grid">
        <article
          v-for="s in skills"
          :key="s.key"
          class="qxc-card asset-card"
          :class="{ 'is-disabled': s.enabled === false }"
        >
          <div class="c-head">
            <QxcIcon name="nav-tools" mount="tinted" size="16" />
            <h3>{{ s.name }}</h3>
            <span class="qxc-pill" :class="s.reserved ? '' : s.user ? 'gold' : 'emerald'">
              {{ s.reserved ? '保留' : s.user ? '用户自建' : '内置' }}
            </span>
            <span v-if="s.customized" class="qxc-pill gold">已自定义</span>
            <span v-if="s.enabled === false" class="qxc-pill off-pill">已停用</span>
            <label
              v-if="s.toggleable !== false"
              class="switch-wrap"
              :title="s.enabled !== false ? '点击停用此 Skill（停用后不再挂给引擎与输入框选择器）' : '点击启用此 Skill'"
            >
              <input
                type="checkbox"
                :checked="s.enabled !== false"
                :disabled="app.readonly || togglingKey === `skill:${s.key}`"
                @change="toggleAsset('skill', s.key, $event.target.checked)"
              />
              <span class="switch-slider" />
            </label>
          </div>
          <code class="c-key">{{ s.key }}</code>
          <p class="desc">{{ s.description || '暂无描述' }}</p>
          <p v-if="s.when_to_use" class="when"><b>何时用：</b>{{ s.when_to_use }}</p>
          <p v-if="s.roles" class="when">含角色档案 {{ s.roles }} 个</p>
          <div class="c-ops">
            <button
              v-if="!s.reserved"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="app.readonly"
              title="编辑 Skill 显示名、触发说明与提示词正文"
              @click="openSkill(s)"
            >
              <QxcIcon name="studio-edit" size="13" />
              <span>编辑</span>
            </button>
            <button
              v-if="!s.reserved"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="app.readonly || s.enabled === false"
              :title="s.enabled === false ? '停用中，启用后可使用' : '带入推演输入框直接使用此 Skill'"
              @click="useInChat('skill', s.key)"
            >
              <QxcIcon name="insight-spark" size="13" />
              <span>去推演使用</span>
            </button>
            <button
              v-if="s.editable"
              class="qxc-btn qxc-btn-danger qxc-btn-sm"
              type="button"
              :disabled="app.readonly"
              @click="removeSkill(s)"
            >
              <QxcIcon name="studio-trash" size="13" />
              <span>删除</span>
            </button>
          </div>
        </article>
      </div>
      <div v-else-if="!loadError" class="qxc-card empty-state">
        <QxcIcon name="nav-tools" mount="tinted" size="28" />
        <span class="es-title">暂无 Skill 技能</span>
        <span class="es-desc">点击右上角「新建 Skill」创建你的第一个技能。</span>
      </div>
    </section>

    <!-- ============ Agents ============ -->
    <section v-else-if="subTab === 'agents'" class="sec-body">
      <p class="tip">
        主编排者与内置角色为只读；停用后的角色会自动从工作区镜像摘除，未停用项可在输入框或「默认绑定」中一键指定。
      </p>
      <div v-if="agents.length" class="grid">
        <article
          v-for="a in agents"
          :key="a.key"
          class="qxc-card asset-card"
          :class="{ 'is-disabled': a.enabled === false }"
        >
          <div class="c-head">
            <QxcIcon name="studio-cpu" mount="tinted" size="16" />
            <h3>{{ a.name }}</h3>
            <span class="qxc-pill" :class="a.editable ? 'gold' : (a.source === '插件' ? 'blue' : 'emerald')">
              {{ a.editable ? '用户自建' : (a.source || '内置') }}
            </span>
            <span v-if="a.customized" class="qxc-pill gold">已自定义</span>
            <span v-if="a.enabled === false" class="qxc-pill off-pill">已停用</span>
            <label
              v-if="a.toggleable !== false"
              class="switch-wrap"
              :title="a.enabled !== false ? '点击停用此角色' : '点击启用此角色'"
            >
              <input
                type="checkbox"
                :checked="a.enabled !== false"
                :disabled="app.readonly || togglingKey === `agent:${a.key}`"
                @change="toggleAsset('agent', a.key, $event.target.checked)"
              />
              <span class="switch-slider" />
            </label>
          </div>
          <code class="c-key">{{ a.key }}</code>
          <p class="desc">{{ a.desc || '暂无简介' }}</p>
          <div class="c-ops">
            <button
              v-if="a.key !== 'orchestrator'"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="app.readonly"
              title="编辑专家角色名称与档案正文"
              @click="openAgent(a)"
            >
              <QxcIcon name="studio-edit" size="13" />
              <span>编辑</span>
            </button>
            <button
              v-if="a.key !== 'orchestrator'"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="app.readonly || a.enabled === false"
              :title="a.enabled === false ? '停用中，启用后可使用' : '带入推演输入框指定此专家角色'"
              @click="useInChat('agent', a.key)"
            >
              <QxcIcon name="insight-spark" size="13" />
              <span>去推演使用</span>
            </button>
            <button
              v-if="a.editable"
              class="qxc-btn qxc-btn-danger qxc-btn-sm"
              type="button"
              :disabled="app.readonly"
              @click="removeAgent(a)"
            >
              <QxcIcon name="studio-trash" size="13" />
              <span>删除</span>
            </button>
          </div>
        </article>
      </div>
      <div v-else-if="!loadError" class="qxc-card empty-state">
        <QxcIcon name="studio-cpu" mount="tinted" size="28" />
        <span class="es-title">暂无 Agent 角色</span>
        <span class="es-desc">点击右上角「新建角色」定义新的分析协作角色。</span>
      </div>
    </section>

    <!-- ============ Rules ============ -->
    <section v-else-if="subTab === 'rules'" class="sec-body">
      <p class="tip">
        内置规则在新建推演时自动注入 AI 系统约束（表达规范、数据纪律、隐私边界），支持本地编辑自定义并随时恢复默认。
      </p>
      <div v-if="rules.length" class="rules-state" :class="{ ok: rulesInjection.injected }">
        <QxcIcon :name="rulesInjection.injected ? 'studio-check' : 'studio-alert'" size="16" />
        <span>
          {{ rulesInjection.injected
            ? '规则状态：已合并进引擎配置，新建推演会话使用'
            : `规则状态：未生效 —— ${rulesInjection.reason}` }}
        </span>
      </div>
      <div v-if="rules.length" class="rule-list">
        <article v-for="r in rules" :key="r.key" class="qxc-card rule-card">
          <div class="c-head">
            <QxcIcon name="studio-book" mount="tinted" size="16" />
            <h3>{{ r.name }}</h3>
            <span class="qxc-pill emerald">内置</span>
            <span v-if="r.customized" class="qxc-pill gold">已自定义</span>
            <code class="c-key">{{ r.file }}</code>
            <button
              class="qxc-btn qxc-btn-ghost qxc-btn-sm rule-edit-btn"
              type="button"
              :disabled="app.readonly"
              @click="openRule(r)"
            >
              <QxcIcon name="studio-edit" size="13" />
              <span>编辑</span>
            </button>
          </div>
          <pre class="r-body">{{ r.body }}</pre>
        </article>
      </div>
      <div v-else-if="!loadError" class="qxc-card empty-state">
        <QxcIcon name="studio-book" mount="tinted" size="28" />
        <span class="es-title">暂无内置规则</span>
        <span class="es-desc">未扫描到内置规则文件。</span>
      </div>
    </section>

    <!-- ============ 默认绑定 ============ -->
    <section v-else class="sec-body">
      <div class="rules-state ok">
        <QxcIcon name="studio-check" size="16" />
        <span>8 个核心功能场景已全部预设推荐默认组合，可按需微调或一键恢复推荐默认；优先级：输入框手动指定 &gt; 场景默认绑定 &gt; 自动匹配。</span>
      </div>
      <div v-if="bindingNotice" class="rules-state ok">
        <QxcIcon name="studio-check" size="16" />
        <span>{{ bindingNotice }}</span>
      </div>
      <ErrorNotice v-if="bindingError" compact :error="bindingErrorDetail || bindingError" title="保存默认绑定失败" />
      <div class="grid">
        <article v-for="sc in scenes" :key="sc.id" class="qxc-card asset-card">
          <div class="c-head">
            <QxcIcon name="studio-check" mount="tinted" size="16" />
            <h3>{{ sc.title }}</h3>
            <code class="c-key">{{ sc.id }}</code>
          </div>
          <p class="desc">{{ sc.description }}</p>
          <label class="field">
            <span class="lbl">默认 Skill 技能</span>
            <select
              v-model="draftBindings[sc.id].skill_key"
              class="qxc-select"
              :disabled="app.readonly || bindingSaving"
            >
              <option value="">（自动匹配，不固定）</option>
              <option v-for="s in enabledSkillsForBind" :key="s.key" :value="s.key">
                {{ s.name }} ({{ s.key }})
              </option>
            </select>
            <span v-if="sc.skill_disabled && draftBindings[sc.id].skill_key === sc.skill_key" class="bind-warn">
              当前绑定项「{{ sc.skill_key }}」已被停用，运行期将自动跳过
            </span>
          </label>
          <label class="field">
            <span class="lbl">默认专家角色</span>
            <select
              v-model="draftBindings[sc.id].agent_key"
              class="qxc-select"
              :disabled="app.readonly || bindingSaving"
            >
              <option value="">（按宿主 Skill 或自动安排）</option>
              <option v-for="a in enabledAgentsForBind" :key="a.key" :value="a.key">
                {{ a.name }} ({{ a.key }})
              </option>
            </select>
            <span v-if="sc.agent_disabled && draftBindings[sc.id].agent_key === sc.agent_key" class="bind-warn">
              当前绑定角色「{{ sc.agent_key }}」已被停用，运行期将自动跳过
            </span>
          </label>
        </article>
      </div>
    </section>

    <!-- 高颜值 Skill 编辑弹窗 -->
    <div v-if="skillForm" class="qxc-modal-mask" @click.self="skillForm = null">
      <div class="qxc-modal-card modal-editor">
        <div class="editor-head">
          <div class="modal-title-row">
            <QxcIcon name="nav-tools" mount="tinted" size="20" />
            <div class="editor-title-meta">
              <h3>{{ skillForm.editing ? (skillForm.name || skillForm.key) : '新建自定义 Skill' }}</h3>
              <div class="editor-badges">
                <code v-if="skillForm.key" class="c-key">{{ skillForm.key }}</code>
                <span v-if="skillForm.is_builtin" class="qxc-pill emerald">内置技能</span>
                <span v-else-if="skillForm.editing" class="qxc-pill gold">用户自建</span>
                <span v-if="skillForm.customized" class="qxc-pill gold">已自定义</span>
              </div>
            </div>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="skillForm = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="editor-body">
          <div v-if="skillForm.is_builtin" class="override-banner">
            <QxcIcon name="studio-check" size="14" />
            <span>正在编辑本地自定义版本，系统内置原件保持只读不受影响，可随时一键恢复默认。</span>
          </div>
          <div class="editor-grid">
            <label class="field">
              <span class="lbl">Skill 标识（小写字母数字连字符）</span>
              <input v-model.trim="skillForm.key" class="qxc-input" :disabled="skillForm.editing" placeholder="my-research" />
            </label>
            <label class="field">
              <span class="lbl">显示名称</span>
              <input v-model.trim="skillForm.name" class="qxc-input" placeholder="我的研究法" />
            </label>
          </div>
          <div class="editor-grid">
            <label class="field">
              <span class="lbl">触发说明（引擎据此判断何时加载）</span>
              <input v-model.trim="skillForm.description" class="qxc-input" placeholder="用于按固定流程做赛前研究" />
            </label>
            <label class="field">
              <span class="lbl">何时使用（可选）</span>
              <input v-model.trim="skillForm.when_to_use" class="qxc-input" placeholder="用户要求我的研究法时" />
            </label>
          </div>
          <label class="field">
            <div class="lbl-row">
              <span class="lbl">提示词正文（Markdown 指令内容）</span>
              <span class="editor-stats tabular">{{ (skillForm.body || '').length }} 字 · {{ (skillForm.body || '').split('\n').length }} 行</span>
            </div>
            <textarea v-model="skillForm.body" class="qxc-textarea editor-codearea" rows="13" placeholder="第一步：…"></textarea>
          </label>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="操作未完成" />
        </div>
        <div class="editor-foot">
          <div class="foot-left">
            <button
              v-if="skillForm.is_builtin && skillForm.customized"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="saving"
              @click="resetSkillOverride"
            >
              恢复内置默认
            </button>
          </div>
          <div class="foot-right">
            <button class="qxc-btn qxc-btn-ghost" type="button" @click="skillForm = null">取消</button>
            <button class="qxc-btn qxc-btn-primary" type="button" :disabled="saving" @click="saveSkill">
              {{ saving ? '保存中…' : '保存并生效' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 高颜值 Agent 角色编辑弹窗 -->
    <div v-if="agentForm" class="qxc-modal-mask" @click.self="agentForm = null">
      <div class="qxc-modal-card modal-editor">
        <div class="editor-head">
          <div class="modal-title-row">
            <QxcIcon name="studio-cpu" mount="tinted" size="20" />
            <div class="editor-title-meta">
              <h3>{{ agentForm.editing ? (agentForm.name || agentForm.key) : '新建自定义 Agent 角色' }}</h3>
              <div class="editor-badges">
                <code v-if="agentForm.key" class="c-key">{{ agentForm.key }}</code>
                <span v-if="agentForm.is_builtin" class="qxc-pill emerald">内置角色</span>
                <span v-else-if="agentForm.editing" class="qxc-pill gold">用户自建</span>
                <span v-if="agentForm.customized" class="qxc-pill gold">已自定义</span>
              </div>
            </div>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="agentForm = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="editor-body">
          <div v-if="agentForm.is_builtin" class="override-banner">
            <QxcIcon name="studio-check" size="14" />
            <span>正在编辑本地自定义角色档案，系统内置原件保持只读，修改后自动同步工作区镜像。</span>
          </div>
          <div class="editor-grid">
            <label class="field">
              <span class="lbl">角色标识（小写字母数字连字符）</span>
              <input v-model.trim="agentForm.key" class="qxc-input" :disabled="agentForm.editing" placeholder="risk-auditor" />
            </label>
            <label class="field">
              <span class="lbl">角色显示名</span>
              <input v-model.trim="agentForm.name" class="qxc-input" placeholder="风险审计员" />
            </label>
          </div>
          <label class="field">
            <div class="lbl-row">
              <span class="lbl">角色档案正文（注入子 Agent 的分工、方法论与输出模板）</span>
              <span class="editor-stats tabular">{{ (agentForm.body || '').length }} 字 · {{ (agentForm.body || '').split('\n').length }} 行</span>
            </div>
            <textarea
              v-model="agentForm.body"
              class="qxc-textarea editor-codearea"
              rows="14"
              placeholder="你负责对研判结论找反例，输出风险清单。"
            ></textarea>
          </label>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="操作未完成" />
        </div>
        <div class="editor-foot">
          <div class="foot-left">
            <button
              v-if="agentForm.is_builtin && agentForm.customized"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="saving"
              @click="resetAgentOverride"
            >
              恢复内置默认
            </button>
          </div>
          <div class="foot-right">
            <button class="qxc-btn qxc-btn-ghost" type="button" @click="agentForm = null">取消</button>
            <button class="qxc-btn qxc-btn-primary" type="button" :disabled="saving" @click="saveAgent">
              {{ saving ? '保存中…' : '保存并生效' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 高颜值内置规则编辑弹窗 -->
    <div v-if="ruleForm" class="qxc-modal-mask" @click.self="ruleForm = null">
      <div class="qxc-modal-card modal-editor">
        <div class="editor-head">
          <div class="modal-title-row">
            <QxcIcon name="studio-book" mount="tinted" size="20" />
            <div class="editor-title-meta">
              <h3>{{ ruleForm.name || ruleForm.key }}</h3>
              <div class="editor-badges">
                <code class="c-key">{{ ruleForm.file }}</code>
                <span class="qxc-pill emerald">内置规则</span>
                <span v-if="ruleForm.customized" class="qxc-pill gold">已自定义</span>
              </div>
            </div>
          </div>
          <button class="qxc-btn qxc-btn-ghost qxc-btn-sm" type="button" @click="ruleForm = null">
            <QxcIcon name="studio-close" size="16" />
          </button>
        </div>
        <div class="editor-body">
          <div class="override-banner">
            <QxcIcon name="studio-check" size="14" />
            <span>全局规则在双模对话与引擎启动时自动注入，本地自定义不会改写随版原件，可随时恢复默认。</span>
          </div>
          <label class="field">
            <span class="lbl">规则标题</span>
            <input v-model.trim="ruleForm.name" class="qxc-input" placeholder="表达口径与合规边界" />
          </label>
          <label class="field">
            <div class="lbl-row">
              <span class="lbl">规则正文（Markdown 条款）</span>
              <span class="editor-stats tabular">{{ (ruleForm.body || '').length }} 字 · {{ (ruleForm.body || '').split('\n').length }} 行</span>
            </div>
            <textarea v-model="ruleForm.body" class="qxc-textarea editor-codearea" rows="14"></textarea>
          </label>
          <ErrorNotice v-if="formError" compact :error="formErrorDetail || formError" title="操作未完成" />
        </div>
        <div class="editor-foot">
          <div class="foot-left">
            <button
              v-if="ruleForm.customized"
              class="qxc-btn qxc-btn-ghost qxc-btn-sm"
              type="button"
              :disabled="saving"
              @click="resetRuleOverride"
            >
              恢复内置默认
            </button>
          </div>
          <div class="foot-right">
            <button class="qxc-btn qxc-btn-ghost" type="button" @click="ruleForm = null">取消</button>
            <button class="qxc-btn qxc-btn-primary" type="button" :disabled="saving" @click="saveRule">
              {{ saving ? '保存中…' : '保存并生效' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * Skill、Agent 角色与内置规则管理子组件。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../../api/client'
import { useAppStore } from '../../stores/app'
import { useChatStore } from '../../stores/chat'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const chatStore = useChatStore()

const VALID_SUBS = new Set(['skills', 'agents', 'rules', 'bindings'])
const subTab = ref(VALID_SUBS.has(route.query.sub) ? String(route.query.sub) : 'skills')
const skills = ref([])
const agents = ref([])
const rules = ref([])
const scenes = ref([])
const draftBindings = reactive({})
const togglingKey = ref('')
const bindingSaving = ref(false)
const bindingNotice = ref('')
const bindingError = ref('')
const bindingErrorDetail = ref(null)

const rulesInjection = computed(() => rules.value[0]?.injection || { injected: false, reason: '暂无注入状态' })
const enabledSkillsForBind = computed(() =>
  skills.value.filter((s) => s.enabled !== false && !s.reserved),
)
const enabledAgentsForBind = computed(() =>
  agents.value.filter((a) => a.enabled !== false && a.key !== 'orchestrator'),
)

watch(() => route.query.sub, (val) => {
  if (typeof val === 'string' && VALID_SUBS.has(val)) subTab.value = val
})

function switchSub(key) {
  subTab.value = key
  if (route.query.sub !== key) {
    router.replace({ query: { ...route.query, sub: key } })
  }
}

const loadError = ref('')
const loadErrorDetail = ref(null)
const formError = ref('')
const formErrorDetail = ref(null)
const saving = ref(false)
const skillForm = ref(null)
const agentForm = ref(null)
const ruleForm = ref(null)

async function loadAll() {
  loadError.value = ''
  loadErrorDetail.value = null
  try {
    const [skillRows, agentRows, ruleRows, routingData] = await Promise.all([
      api.get('/api/workshop/skills'),
      api.get('/api/workshop/agents'),
      api.get('/api/workshop/rules'),
      api.get('/api/workshop/routing'),
    ])
    skills.value = Array.isArray(skillRows) ? skillRows : []
    agents.value = Array.isArray(agentRows) ? agentRows : []
    rules.value = Array.isArray(ruleRows) ? ruleRows : []
    applyRoutingData(routingData)
  } catch (e) {
    loadError.value = e?.msg || '工坊资产加载失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

function applyRoutingData(data) {
  const list = Array.isArray(data?.scenes) ? data.scenes : []
  scenes.value = list
  for (const sc of list) {
    draftBindings[sc.id] = {
      skill_key: sc.skill_key || '',
      agent_key: sc.agent_key || '',
    }
  }
}

async function toggleAsset(kind, key, enabled) {
  if (app.readonly) return
  togglingKey.value = `${kind}:${key}`
  loadError.value = ''
  loadErrorDetail.value = null
  try {
    const res = await api.put('/api/workshop/routing/toggle', { kind, key, enabled })
    applyRoutingData(res)
    if (kind === 'skill') {
      skills.value = skills.value.map((s) => (s.key === key ? { ...s, enabled } : s))
    } else {
      agents.value = agents.value.map((a) => (a.key === key ? { ...a, enabled } : a))
    }
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    loadError.value = e?.msg || '切换启用状态失败'
    loadErrorDetail.value = e?.type ? e : null
  } finally {
    togglingKey.value = ''
  }
}

async function saveBindings() {
  if (app.readonly || bindingSaving.value) return
  bindingSaving.value = true
  bindingNotice.value = ''
  bindingError.value = ''
  bindingErrorDetail.value = null
  try {
    const payload = {}
    for (const sc of scenes.value) {
      payload[sc.id] = {
        skill_key: draftBindings[sc.id]?.skill_key || '',
        agent_key: draftBindings[sc.id]?.agent_key || '',
      }
    }
    const res = await api.put('/api/workshop/routing/bindings', { bindings: payload, reset: false })
    applyRoutingData(res)
    bindingNotice.value = '默认绑定已保存，后续对话与报告生成立即按此规则生效。'
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    bindingError.value = e?.msg || '保存默认绑定失败'
    bindingErrorDetail.value = e?.type ? e : null
  } finally {
    bindingSaving.value = false
  }
}

async function resetBindings() {
  if (app.readonly || bindingSaving.value) return
  bindingSaving.value = true
  bindingNotice.value = ''
  bindingError.value = ''
  bindingErrorDetail.value = null
  try {
    const res = await api.put('/api/workshop/routing/bindings', { bindings: {}, reset: true })
    applyRoutingData(res)
    bindingNotice.value = '已恢复推荐默认绑定。'
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    bindingError.value = e?.msg || '恢复推荐默认失败'
    bindingErrorDetail.value = e?.type ? e : null
  } finally {
    bindingSaving.value = false
  }
}

function useInChat(kind, key) {
  if (kind === 'skill') {
    router.push({ path: '/chat', query: { useSkill: key } })
  } else {
    router.push({ path: '/chat', query: { useAgent: key } })
  }
}

// ---- Skill ----
function openSkill(skill) {
  formError.value = ''
  formErrorDetail.value = null
  skillForm.value = skill
    ? {
        editing: true,
        is_builtin: !skill.editable,
        customized: Boolean(skill.customized),
        key: skill.key,
        name: skill.name,
        description: skill.description,
        when_to_use: skill.when_to_use,
        body: '',
      }
    : {
        editing: false,
        is_builtin: false,
        customized: false,
        key: '',
        name: '',
        description: '',
        when_to_use: '',
        body: '',
      }
  if (skill) {
    api.get(`/api/workshop/overrides/detail?kind=skill&key=${encodeURIComponent(skill.key)}`)
      .then((full) => {
        if (skillForm.value?.key === skill.key) {
          skillForm.value.name = full.name || skill.name
          skillForm.value.description = full.description || skill.description
          skillForm.value.when_to_use = full.when_to_use || ''
          skillForm.value.body = full.body || ''
          skillForm.value.is_builtin = Boolean(full.is_builtin)
          skillForm.value.customized = Boolean(full.customized)
        }
      })
      .catch((e) => {
        formError.value = `正文读取失败：${e?.msg || '请求失败'}`
        formErrorDetail.value = e?.type ? e : null
      })
  }
}

async function saveSkill() {
  const f = skillForm.value
  if (!f || !f.key || !f.name || !f.description || !f.body.trim()) {
    formError.value = '标识、显示名称、触发说明、正文都不能为空'
    return
  }
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  const body = { key: f.key, name: f.name, description: f.description, when_to_use: f.when_to_use, body: f.body }
  try {
    if (f.editing) {
      await api.put('/api/workshop/overrides', { kind: 'skill', ...body })
    } else {
      await api.post('/api/workshop/skills', body)
    }
    skillForm.value = null
    await loadAll()
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    formError.value = e?.msg || '保存 Skill 失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function resetSkillOverride() {
  const f = skillForm.value
  if (!f || !f.is_builtin || saving.value) return
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    const full = await api.del(`/api/workshop/overrides?kind=skill&key=${encodeURIComponent(f.key)}`)
    f.name = full.name || f.name
    f.description = full.description || f.description
    f.when_to_use = full.when_to_use || ''
    f.body = full.body || ''
    f.customized = false
    await loadAll()
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    formError.value = e?.msg || '恢复默认失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function removeSkill(skill) {
  if (app.readonly || !window.confirm(`删除自定义 Skill「${skill.name}」？文件将从数据目录移除。`)) return
  try {
    await api.del(`/api/workshop/skills/${encodeURIComponent(skill.key)}`)
    await loadAll()
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    loadError.value = e?.msg || '删除 Skill 失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

// ---- Agent ----
function openAgent(agent) {
  formError.value = ''
  formErrorDetail.value = null
  if (agent) {
    agentForm.value = {
      editing: true,
      is_builtin: !agent.editable,
      customized: Boolean(agent.customized),
      key: agent.key,
      name: agent.name,
      body: '',
    }
    api.get(`/api/workshop/overrides/detail?kind=agent&key=${encodeURIComponent(agent.key)}`)
      .then((full) => {
        if (agentForm.value?.key === agent.key) {
          agentForm.value.name = full.name || agent.name
          agentForm.value.body = full.body || ''
          agentForm.value.is_builtin = Boolean(full.is_builtin)
          agentForm.value.customized = Boolean(full.customized)
        }
      })
      .catch((e) => {
        formError.value = `角色档案读取失败：${e?.msg || '请求失败'}`
        formErrorDetail.value = e?.type ? e : null
      })
  } else {
    agentForm.value = { editing: false, is_builtin: false, customized: false, key: '', name: '', body: '' }
  }
}

async function saveAgent() {
  const f = agentForm.value
  if (!f || !f.key || !f.name || !f.body.trim()) {
    formError.value = '标识、显示名、角色档案都不能为空'
    return
  }
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    if (f.editing) {
      await api.put('/api/workshop/overrides', { kind: 'agent', key: f.key, name: f.name, body: f.body })
    } else {
      await api.post('/api/workshop/agents', { key: f.key, name: f.name, body: f.body })
    }
    agentForm.value = null
    await loadAll()
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    formError.value = e?.msg || '保存 Agent 角色失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function resetAgentOverride() {
  const f = agentForm.value
  if (!f || !f.is_builtin || saving.value) return
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    const full = await api.del(`/api/workshop/overrides?kind=agent&key=${encodeURIComponent(f.key)}`)
    f.name = full.name || f.name
    f.body = full.body || ''
    f.customized = false
    await loadAll()
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    formError.value = e?.msg || '恢复默认失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function removeAgent(agent) {
  const key = String(agent.key || '').split('/').pop()
  if (app.readonly || !window.confirm(`删除自定义角色「${agent.name}」？`)) return
  try {
    await api.del(`/api/workshop/agents/${encodeURIComponent(key)}`)
    await loadAll()
    chatStore.loadWorkshopAssets(true)
  } catch (e) {
    loadError.value = e?.msg || '删除角色失败'
    loadErrorDetail.value = e?.type ? e : null
  }
}

// ---- Rule ----
function openRule(rule) {
  formError.value = ''
  formErrorDetail.value = null
  ruleForm.value = {
    key: rule.key,
    file: rule.file,
    name: rule.name,
    body: rule.body || '',
    customized: Boolean(rule.customized),
  }
  api.get(`/api/workshop/overrides/detail?kind=rule&key=${encodeURIComponent(rule.key)}`)
    .then((full) => {
      if (ruleForm.value?.key === rule.key) {
        ruleForm.value.name = full.name || rule.name
        ruleForm.value.body = full.body || ''
        ruleForm.value.customized = Boolean(full.customized)
      }
    })
    .catch((e) => {
      formError.value = `规则读取失败：${e?.msg || '请求失败'}`
      formErrorDetail.value = e?.type ? e : null
    })
}

async function saveRule() {
  const f = ruleForm.value
  if (!f || !f.name || !f.body.trim()) {
    formError.value = '规则标题和正文不能为空'
    return
  }
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    await api.put('/api/workshop/overrides', { kind: 'rule', key: f.key, name: f.name, body: f.body })
    ruleForm.value = null
    await loadAll()
  } catch (e) {
    formError.value = e?.msg || '保存规则失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

async function resetRuleOverride() {
  const f = ruleForm.value
  if (!f || saving.value) return
  saving.value = true
  formError.value = ''
  formErrorDetail.value = null
  try {
    const full = await api.del(`/api/workshop/overrides?kind=rule&key=${encodeURIComponent(f.key)}`)
    f.name = full.name || f.name
    f.body = full.body || ''
    f.customized = false
    await loadAll()
  } catch (e) {
    formError.value = e?.msg || '恢复默认失败'
    formErrorDetail.value = e?.type ? e : null
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  loadAll()
})
</script>

<style scoped>
.sa-wrap {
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
  align-items: center;
}
.tip {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.65;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 14px;
}
.asset-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: box-shadow var(--qxc-motion);
}
.asset-card:hover {
  box-shadow: var(--shadow-hover);
}
.c-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.c-head h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 800;
  color: var(--ink-1);
}
.c-key {
  font-size: 11.5px;
  color: var(--ink-3);
}
.desc {
  margin: 2px 0 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.6;
}
.when {
  margin: 0;
  font-size: 12px;
  color: var(--ink-3);
}
.c-ops {
  display: flex;
  gap: 8px;
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px dashed var(--hairline);
}

.rules-state {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  margin: 0 0 14px;
  padding: 10px 14px;
  border-radius: var(--r-md);
  color: var(--gold-700);
  background: var(--gold-50);
  border: 1px solid rgba(217, 119, 6, 0.22);
}
.rules-state.ok {
  color: var(--pitch-700);
  background: var(--pitch-50);
  border-color: rgba(5, 150, 105, 0.2);
}
.rule-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.rule-card {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.r-body {
  margin: 0;
  padding: 12px 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  font-size: 12.5px;
  color: var(--ink-2);
  line-height: 1.7;
  white-space: pre-wrap;
  font-family: inherit;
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
.modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 14px 20px;
  background: var(--surface-tint);
  border-top: 1px solid var(--hairline);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.lbl {
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-2);
}

.asset-card.is-disabled {
  opacity: 0.62;
  background: var(--surface-tint);
}
.off-pill {
  background: rgba(148, 163, 184, 0.16);
  color: var(--ink-3);
}
.switch-wrap {
  margin-left: auto;
  position: relative;
  display: inline-flex;
  align-items: center;
  width: 36px;
  height: 20px;
  cursor: pointer;
  flex-shrink: 0;
}
.switch-wrap input {
  opacity: 0;
  width: 0;
  height: 0;
}
.switch-slider {
  position: absolute;
  inset: 0;
  border-radius: 999px;
  background: var(--hairline-strong);
  transition: background var(--qxc-motion);
}
.switch-slider::before {
  content: '';
  position: absolute;
  left: 2px;
  top: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.18);
  transition: transform var(--qxc-motion);
}
.switch-wrap input:checked + .switch-slider {
  background: var(--pitch-500);
}
.switch-wrap input:checked + .switch-slider::before {
  transform: translateX(16px);
}
.switch-wrap input:disabled + .switch-slider {
  opacity: 0.5;
  cursor: not-allowed;
}
.bind-warn {
  font-size: 11.5px;
  color: var(--gold-700);
}

.modal-editor {
  max-width: 780px;
  width: calc(100vw - 32px);
  max-height: calc(100vh - 40px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border-radius: var(--r-xl);
  box-shadow: 0 24px 64px rgba(15, 23, 42, 0.22);
}
.editor-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 22px;
  background: linear-gradient(135deg, rgba(16, 185, 129, 0.1) 0%, rgba(217, 119, 6, 0.06) 100%);
  border-bottom: 1px solid var(--hairline);
}
.editor-title-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.editor-title-meta h3 {
  margin: 0;
  font-size: 16.5px;
  font-weight: 800;
  color: var(--ink-1);
}
.editor-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.editor-body {
  padding: 18px 22px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
  flex: 1;
}
.override-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.22);
  color: var(--pitch-700);
  font-size: 12.5px;
  font-weight: 600;
}
.editor-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.lbl-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.editor-stats {
  font-size: 11.5px;
  color: var(--ink-3);
}
.editor-codearea {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Noto Sans Mono CJK SC", monospace;
  font-size: 13px;
  line-height: 1.7;
  padding: 12px 14px;
  background: var(--surface-tint);
  border: 1px solid var(--hairline-strong);
  border-radius: var(--r-md);
  min-height: 280px;
  resize: vertical;
  transition: border-color var(--qxc-motion), box-shadow var(--qxc-motion);
}
.editor-codearea:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--pitch-500);
  box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.14);
}
.editor-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 22px;
  background: var(--surface-tint);
  border-top: 1px solid var(--hairline);
}
.foot-left,
.foot-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.rule-edit-btn {
  margin-left: auto;
}

@media (max-width: 720px) {
  .grid {
    grid-template-columns: 1fr;
  }
  .editor-grid {
    grid-template-columns: 1fr;
  }
}
</style>
