/**
 * 一键生成并复制「安全升级与二开代码合并」指令给桌面 AI 助手。
 *
 * 所属模块：web/src/utils/upgradePrompt.js
 * 主要职责：
 * 1. buildUpgradePrompt()：组装包含当前版本、目标版本、UPGRADING.md 与 AI 管家升级知识库路径的
 *    自包含中文提示词，同时覆盖标准升级与用户做过源码二次开发时的分支保护与安全合并规范；
 * 2. copyUpgradePrompt()：封装剪贴板写入（优先 Clipboard API，受限环境回退 textarea 复制）。
 */

/**
 * 构建自包含升级与安全合并提示词。
 * @param {object} [opts]
 * @param {string} [opts.currentVersion] 当前版本
 * @param {string} [opts.latestVersion] 目标最新版本（可选）
 * @param {boolean} [opts.mustUpdate] 是否必须更新
 * @returns {string} 可直接发送给桌面 AI 的指令文本
 */
export function buildUpgradePrompt({ currentVersion = '', latestVersion = '', mustUpdate = false } = {}) {
  const cur = String(currentVersion || '').trim() || '当前本地版本'
  const lat = String(latestVersion || '').trim() || '上游最新版本'
  const urgency = mustUpdate ? '（当前版本已低于最低支持版本，请优先完成升级）' : ''
  return [
    `请帮我把当前目录的「球小策 Studio」安全升级到 ${lat}（本机当前版本：${cur}）${urgency}，严格按以下规则执行：`,
    '1. 先阅读根目录 UPGRADING.md 与 engine-assets/support-kb/05-版本升级与二开代码合并.md；',
    '2. 严禁运行 git reset --hard 等丢弃我本地改动的命令，严禁修改或覆盖 data/、server/.env* 与 *.db；',
    '3. 若是 Git 克隆目录且工作区干净，直接运行 ./update.sh（Windows 运行 update.bat）；若是解压 ZIP 部署则提示我或按 UPGRADING.md 保留数据目录覆盖更新；',
    '4. 如果检测到我基于源码做过二次开发（本地有改动或历史分叉），请先为当前代码创建 backup-before-upgrade-* 保护分支，再执行 git fetch 与 git merge --no-ff 安全合并上游代码：凭据/安全底座以官方新版为准，把我的定制逻辑平滑迁入新结构；',
    '5. 合并后按需同步 server/requirements.txt 依赖、执行 cd web && npm run build、跑通 security_audit.py 与核心校验，重启服务并核对 http://127.0.0.1:8620/api/health 返回最新版本号。',
  ].join('\n')
}

/**
 * 复制升级指令到系统剪贴板。
 * @param {object} [opts] 透传给 buildUpgradePrompt
 * @returns {Promise<boolean>} 是否复制成功
 */
export async function copyUpgradePrompt(opts = {}) {
  const text = buildUpgradePrompt(opts)
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 非 HTTPS / 权限受限时走下方 textarea 兜底
  }
  try {
    const el = document.createElement('textarea')
    el.value = text
    el.setAttribute('readonly', '')
    el.style.position = 'fixed'
    el.style.left = '-9999px'
    document.body.appendChild(el)
    el.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(el)
    return !!ok
  } catch {
    return false
  }
}
