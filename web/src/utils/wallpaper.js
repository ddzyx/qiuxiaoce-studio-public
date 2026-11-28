/**
 * 自定义壁纸应用到工作台背景（V5 绿茵精工主题适配版）。
 *
 * 后端把用户上传的壁纸存在本机并由 /api/settings/wallpaper 提供；
 * 这里把 URL 注入 CSS 变量 `--qxc-wallpaper` 并同步 `document.body.classList`（has-wallpaper）。
 * 无自定义壁纸时移除标记，直接展示干净通透的 V5 日光极光瓷白画布，不加载老旧照片背景。
 *
 * 请求走 api.raw：该端点返回图片本身（按契约不套统一外壳），仅用状态码判断有无壁纸。
 */
import { api } from '../api/client'

const ENDPOINT = '/api/settings/wallpaper'

/**
 * 探测并应用自定义壁纸：200 即注入 CSS 变量并激活壁纸层，其余状态清除变量回到 V5 默认画布。
 * @returns {Promise<void>}
 */
export async function applyWallpaper() {
  const root = document.documentElement
  const body = document.body
  try {
    const resp = await api.raw(`${ENDPOINT}?probe=${Date.now()}`)
    if (resp.ok) {
      root.style.setProperty('--qxc-wallpaper', `url("${ENDPOINT}?t=${Date.now()}")`)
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
