/**
 * 自定义壁纸应用到工作台背景（V5 绿茵精工主题适配版）。
 *
 * 后端通过 GET /api/settings/wallpaper/meta 返回 {exists, url}（恒定 HTTP 200），
 * 仅在 exists=true 时将壁纸 URL 注入 CSS 变量 `--qxc-wallpaper` 并同步 `document.body.classList`（has-wallpaper）。
 * 无自定义壁纸时移除标记，直接展示干净通透的 V5 日光极光瓷白画布，避免触发 404 探测噪声。
 */
import { api, apiUrl } from '../api/client'

const META_ENDPOINT = '/api/settings/wallpaper/meta'

/**
 * 探测并应用自定义壁纸：meta.exists=true 即注入 CSS 变量并激活壁纸层，其余状态清除变量回到 V5 默认画布。
 * @returns {Promise<void>}
 */
export async function applyWallpaper() {
  const root = document.documentElement
  const body = document.body
  try {
    const meta = await api.get(META_ENDPOINT)
    if (meta?.exists && meta?.url) {
      const resolved = apiUrl(`${meta.url}?t=${Date.now()}`)
      root.style.setProperty('--qxc-wallpaper', `url("${resolved}")`)
      body.classList.add('has-wallpaper')
    } else {
      root.style.removeProperty('--qxc-wallpaper')
      body.classList.remove('has-wallpaper')
    }
  } catch {
    root.style.removeProperty('--qxc-wallpaper')
    body.classList.remove('has-wallpaper')
  }
}
