<!--
  二次开发一键恢复中心弹窗（DevRecoveryModal.vue）。

  所属模块：web/src/components/dev。
  主要职责：
  1. 提供两大高频一键动作：撤销最近一次改动、回到初始安全基线；
  2. 支持随时创建永久置顶的新里程碑基线，并在时间轴展示全部可用源码快照（含 web/dist 构建产物）；
  3. 回滚前自动保留现场快照（支持二次反悔），恢复后按受影响范围给出「立即刷新页面」或「一键重启后端服务」引导；
  4. 提供 8629 独立应急救援台入口（即使把后端改崩、8620 打不开也能独立救回）。
-->
<template>
  <Teleport to="body">
    <div v-if="dev.recoveryModalOpen" class="qxc-modal-mask" @click.self="closeModal">
      <div class="qxc-modal-card dr-modal" role="dialog" aria-modal="true" aria-label="源码一键恢复中心">
        <header class="dr-head">
          <div class="dr-head-title">
            <QxcIcon name="social-open-audit" :size="22" mount="tinted" tone="emerald" />
            <div>
              <h3>源码一键恢复中心</h3>
              <p>只恢复受控源码与前端构建产物，<strong>绝不触碰或覆盖你的球赛数据、判断记录与 .env 密钥</strong>。</p>
            </div>
          </div>
          <button type="button" class="dr-close" aria-label="关闭" @click="closeModal">
            <QxcIcon name="studio-close" :size="16" />
          </button>
        </header>

        <ErrorNotice v-if="dev.recovery.error" :error="dev.recovery.error" compact />

        <!-- 恢复成功回执卡 -->
        <div v-if="dev.recovery.lastResult" class="dr-result">
          <div class="dr-res-head">
            <QxcIcon name="studio-check" :size="18" />
            <div>
              <b>
                已恢复到快照 {{ dev.recovery.lastResult.snapshot_id }}
                （还原 {{ dev.recovery.lastResult.restored_files }} 个、清理新增 {{ dev.recovery.lastResult.deleted_files }} 个文件）
              </b>
              <p>
                系统在回滚前已自动留存现场快照 <code>{{ dev.recovery.lastResult.pre_rollback_snapshot_id }}</code>，就算点错也可再撤回来。
              </p>
            </div>
          </div>
          <div class="dr-res-acts">
            <button
              v-if="dev.recovery.lastResult.needs_restart"
              type="button"
              class="qxc-btn qxc-btn-primary qxc-btn-sm"
              :disabled="restarting"
              @click="onRestartServer"
            >
              <QxcIcon name="ui-refresh" :size="13" />
              <span>{{ restarting ? '正在重启后端服务…' : '一键重启后端服务并刷新' }}</span>
            </button>
            <button
              v-else-if="dev.recovery.lastResult.needs_refresh"
              type="button"
              class="qxc-btn qxc-btn-primary qxc-btn-sm"
              @click="reloadPage"
            >
              <QxcIcon name="ui-refresh" :size="13" />
              <span>立即刷新页面生效</span>
            </button>
            <button type="button" class="qxc-btn qxc-btn-sm" @click="dev.recovery.lastResult = null">知道了</button>
          </div>
          <p v-if="restartHint" class="dr-restart-hint">{{ restartHint }}</p>
        </div>

        <!-- 两大核心一键恢复卡 -->
        <div class="dr-quick-grid">
          <div class="dr-quick-card">
            <div class="dr-qc-top">
              <span class="qxc-pill gold">最常用</span>
              <span v-if="dev.recovery.latest_turn" class="dr-time">{{ formatTs(dev.recovery.latest_turn.created_at) }}</span>
            </div>
            <h4>撤销最近一次改动</h4>
            <p v-if="dev.recovery.latest_turn">
              {{ dev.recovery.latest_turn.reason || '回到上一轮改代码前的源码状态' }}（{{ dev.recovery.latest_turn.file_count }} 文件）
            </p>
            <p v-else>暂无轮次改动快照（还没有执行过改代码轮次）。</p>
            <button
              type="button"
              class="qxc-btn qxc-btn-primary qxc-btn-sm"
              :disabled="!dev.recovery.latest_turn || dev.recovery.busy"
              @click="confirmRollback(dev.recovery.latest_turn?.id, 'latest', '最近一次改动前')"
            >
              <QxcIcon name="ui-refresh" :size="13" />
              <span>{{ dev.recovery.busy ? '恢复中…' : '立即撤销上次改动' }}</span>
            </button>
          </div>

          <div class="dr-quick-card">
            <div class="dr-qc-top">
              <span class="qxc-pill emerald">永久安全基线</span>
              <span v-if="dev.recovery.baseline" class="dr-time">{{ formatTs(dev.recovery.baseline.created_at) }}</span>
            </div>
            <h4>回到初始 / 安全基线</h4>
            <p v-if="dev.recovery.baseline">
              {{ dev.recovery.baseline.reason }}（{{ dev.recovery.baseline.file_count }} 文件 · 永不自动淘汰）
            </p>
            <p v-else>正在锁定初始源码基线…</p>
            <button
              type="button"
              class="qxc-btn qxc-btn-sm"
              :disabled="!dev.recovery.baseline || dev.recovery.busy"
              @click="confirmRollback(dev.recovery.baseline?.id, 'baseline', '安全基线')"
            >
              <QxcIcon name="studio-pin" :size="13" />
              <span>{{ dev.recovery.busy ? '恢复中…' : '恢复到该基线' }}</span>
            </button>
          </div>
        </div>

        <!-- 手动打里程碑基线 -->
        <div class="dr-baseline-bar">
          <input
            v-model.trim="baselineReason"
            class="qxc-input dr-base-input"
            maxlength="80"
            placeholder="输入里程碑备注（如：已完成联赛看板定制）…"
          />
          <button
            type="button"
            class="qxc-btn qxc-btn-sm"
            :disabled="dev.recovery.busy"
            @click="onCreateBaseline"
          >
            <QxcIcon name="studio-pin" :size="13" />
            <span>把当前代码打成永久基线</span>
          </button>
        </div>

        <!-- 完整快照时间轴 -->
        <div class="dr-list-wrap">
          <div class="dr-list-head">
            <b>全部可用快照时间轴（{{ dev.recovery.snapshots.length }}）</b>
            <button type="button" class="qxc-btn qxc-btn-sm" :disabled="dev.recovery.loading" @click="dev.loadRecoverySnapshots()">
              {{ dev.recovery.loading ? '刷新中…' : '刷新列表' }}
            </button>
          </div>
          <div v-if="!dev.recovery.snapshots.length" class="dr-empty">暂无源码快照记录</div>
          <div v-else class="dr-list">
            <div v-for="s in dev.recovery.snapshots" :key="s.id" class="dr-row">
              <div class="dr-row-main">
                <div class="dr-row-top">
                  <span class="qxc-pill" :class="kindMeta(s).cls">{{ kindMeta(s).label }}</span>
                  <code class="dr-id">{{ s.id }}</code>
                  <span class="dr-time">{{ formatTs(s.created_at) }}</span>
                  <span class="dr-cnt tabular">{{ s.file_count }} 文件</span>
                </div>
                <div class="dr-reason">{{ s.reason || '受控源码快照' }}</div>
              </div>
              <button
                type="button"
                class="qxc-btn qxc-btn-sm"
                :disabled="dev.recovery.busy"
                @click="confirmRollback(s.id, '', s.id)"
              >恢复到此快照</button>
            </div>
          </div>
        </div>

        <!-- 8629 零依赖救援兜底 -->
        <footer class="dr-foot">
          <span>
            💡 万一后续改动导致后端崩溃或本页面打不开，可直接访问独立零依赖应急救援台：
            <a :href="safeRescueUrl" target="_blank" rel="noopener noreferrer">{{ safeRescueUrl }}</a>
            （同一套快照文件，不依赖主服务也能一键回滚并拉起重启）
          </span>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, ref } from 'vue'
import QxcIcon from '../common/QxcIcon.vue'
import ErrorNotice from '../common/ErrorNotice.vue'
import { api } from '../../api/client'
import { useDevStore } from '../../stores/dev'
import { sanitizeHttpUrl } from '../../utils/safeUrl'

const dev = useDevStore()
const safeRescueUrl = computed(() => sanitizeHttpUrl(dev.recovery?.rescue_url) || 'http://127.0.0.1:8629')
const baselineReason = ref('')
const restarting = ref(false)
const restartHint = ref('')

function formatTs(ts) {
  if (!ts) return '-'
  return new Date(ts * 1000).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

function kindMeta(s) {
  if (s.pinned || s.kind === 'baseline') return { label: '基线 · 永不清理', cls: 'emerald' }
  if (s.kind === 'pre_rollback') return { label: '回滚前现场', cls: 'violet' }
  if (s.kind === 'dev_turn') return { label: '二开改前快照', cls: 'blue' }
  if (s.kind === 'auto_fix') return { label: 'AI 管家改前', cls: 'gold' }
  return { label: '手动快照', cls: '' }
}

async function onCreateBaseline() {
  const reason = baselineReason.value || '手动保存二次开发安全基线'
  const snap = await dev.createBaseline(reason)
  if (snap) baselineReason.value = ''
}

async function confirmRollback(snapshotId, target, label) {
  const msg = `确定将源码恢复到「${label}」吗？\n\n系统会先自动备份当前代码现场（防点错可撤回），并且绝不触碰球赛数据、判断记录和 .env 密钥。`
  if (!window.confirm(msg)) return
  restartHint.value = ''
  await dev.rollbackTo({ snapshotId, target })
}

function reloadPage() {
  window.location.reload()
}

async function onRestartServer() {
  restarting.value = true
  restartHint.value = '正在拉起重启服务进程，等待服务就绪后自动刷新…'
  const res = await dev.restartServerAfterRollback()
  if (!res) {
    restarting.value = false
    restartHint.value = '自动拉起重启失败，请在终端重新运行启动脚本或到 8629 应急救援台点击重启。'
    return
  }
  // 轮询 /api/health 等待新服务就绪（统一走 api/client.js 响应解包）
  for (let i = 0; i < 20; i += 1) {
    await new Promise((r) => setTimeout(r, 800))
    try {
      const health = await api.get('/api/health')
      if (health?.ok) {
        window.location.reload()
        return
      }
    } catch {
      // 重启间隙连接会短暂拒绝，继续轮询
    }
  }
  restarting.value = false
  restartHint.value = '已拉起重启流程，请稍后手动刷新页面。'
}

function closeModal() {
  dev.recoveryModalOpen = false
}
</script>

<style scoped>
.dr-modal {
  width: min(860px, 94vw);
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px 22px;
}

.dr-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.dr-head-title {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.dr-head-title h3 {
  margin: 0 0 3px;
  font-size: 16.5px;
  font-weight: 700;
}

.dr-head-title p {
  margin: 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.dr-close {
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 4px;
}

.dr-result {
  padding: 12px 14px;
  border-radius: var(--r-md);
  background: var(--pitch-50);
  border: 1px solid rgba(5, 150, 105, 0.28);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dr-res-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.dr-res-head b {
  font-size: 13px;
  color: var(--pitch-900);
}

.dr-res-head p {
  margin: 3px 0 0;
  font-size: 12px;
  color: var(--ink-2);
}

.dr-res-acts {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dr-restart-hint {
  margin: 0;
  font-size: 12px;
  color: var(--pitch-800);
}

.dr-quick-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.dr-quick-card {
  padding: 14px;
  border-radius: var(--r-md);
  background: var(--surface-tint);
  border: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.dr-qc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dr-quick-card h4 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 700;
}

.dr-quick-card p {
  margin: 0;
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.5;
  flex: 1 1 auto;
}

.dr-baseline-bar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dr-base-input {
  flex: 1 1 auto;
}

.dr-list-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
}

.dr-list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
}

.dr-list {
  overflow-y: auto;
  max-height: 240px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-right: 4px;
}

.dr-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  border-radius: var(--r-md);
  border: 1px solid var(--hairline);
  background: var(--surface);
}

.dr-row-main {
  min-width: 0;
  flex: 1 1 auto;
}

.dr-row-top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dr-id {
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--ink-2);
}

.dr-time,
.dr-cnt {
  font-size: 11.5px;
  color: var(--ink-3);
}

.dr-reason {
  margin-top: 3px;
  font-size: 12.5px;
  color: var(--ink-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dr-empty {
  padding: 20px;
  text-align: center;
  color: var(--ink-3);
  font-size: 12.5px;
}

.dr-foot {
  padding: 10px 12px;
  border-radius: var(--r-md);
  background: var(--gold-50);
  border: 1px solid var(--gold-200);
  font-size: 12px;
  color: var(--gold-700);
  line-height: 1.5;
}

.dr-foot a {
  font-weight: 700;
  color: var(--pitch-700);
}

@media (max-width: 720px) {
  .dr-quick-grid {
    grid-template-columns: 1fr;
  }
}
</style>
