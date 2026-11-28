import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 客户端版本号（package.json version）：远程管理「版本与更新分发」对比用
const APP_VERSION = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf-8')).version

// 本机后端（L3 插件的前端产物与插件接口都由后端提供，开发期需要一并反代）
const BACKEND = 'http://127.0.0.1:8620'

/** 插件 import map 指向的 Vue 出口在产物里的固定文件名 */
const VUE_HOST_FILE = 'assets/vue-host.js'

/**
 * 开发期：把 `/assets/vue-host.js` 转到 `/src/vue-host.js`。
 *
 * 为什么需要：import map 在生产指向上面的固定产物文件；开发期没有这个文件，
 * 用 302 转给源文件后由 vite 自己把 `export * from 'vue'` 重写成
 * `/node_modules/.vite/deps/vue.js?v=<hash>`——与主应用用的是同一个 URL，
 * 因此开发期插件拿到的也是同一份 Vue 实例。
 */
function qxcVueHostDev() {
  return {
    name: 'qxc-vue-host-dev',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const path = String(req.url || '').split('?')[0]
        if (path === `/${VUE_HOST_FILE}`) {
          res.statusCode = 302
          res.setHeader('Location', '/src/vue-host.js')
          res.end()
          return
        }
        next()
      })
    },
  }
}

/**
 * 部署基址（子路径部署支持）：默认 '/' 即部署在域名根目录；公网只读演示实例部署在
 * `/demo/` 下，构建时用环境变量 `QXC_WEB_BASE=/demo/` 指定。
 *
 * 为什么用环境变量而不是写死：同一份源码既要能部署在根路径（本地/桌面/自托管），
 * 也要能部署在子路径（studio.qiuxiaoce.com/demo/）。构建期定死最省事，运行时无需再猜。
 */
const WEB_BASE = (process.env.QXC_WEB_BASE || '/').trim() || '/'
const BASE_PATH = WEB_BASE.endsWith('/') ? WEB_BASE : `${WEB_BASE}/`
/** 去掉结尾斜杠的前缀（根路径部署为空串，子路径部署为 '/demo'） */
const BASE_PREFIX = BASE_PATH.replace(/\/+$/, '')

/**
 * 开发期反代：/api 与 /plugins 转到 FastAPI 业务后端（entry.py/singleton.py，8620）。
 * 子路径部署时页面请求的是 '/demo/api/...'，这里同样按「去掉前缀」转发，
 * 与线上 nginx 的 `location /demo/ { proxy_pass http://127.0.0.1:8620/; }` 保持一致。
 */
const devProxy = {
  '/api': {
    target: BACKEND,
    changeOrigin: true,
  },
  // L3 插件前端产物：/plugins/<id>/ui/index.js（不走这条代理的话开发期加载不了插件面板）
  '/plugins': {
    target: BACKEND,
    changeOrigin: true,
  },
}
if (BASE_PREFIX) {
  devProxy[`${BASE_PREFIX}/api`] = {
    target: BACKEND,
    changeOrigin: true,
    rewrite: (path) => path.slice(BASE_PREFIX.length),
  }
  devProxy[`${BASE_PREFIX}/plugins`] = {
    target: BACKEND,
    changeOrigin: true,
    rewrite: (path) => path.slice(BASE_PREFIX.length),
  }
}

// 球小策 AI 工作台前端构建配置
// 开发期 /api 与 /plugins 反代到 FastAPI 业务后端（entry.py/singleton.py，8620）
export default defineConfig({
  base: BASE_PATH,
  plugins: [vue(), qxcVueHostDev()],
  define: {
    __APP_VERSION__: JSON.stringify(APP_VERSION),
  },
  build: {
    rollupOptions: {
      // 必须保留入口导出契约：vite 的应用构建默认把入口签名当可裁剪，
      // 会把 vue-host 的导出改名/摇掉（插件 import { ref } from 'vue' 会直接报错）。
      preserveEntrySignatures: 'strict',
      // 双入口：主应用（index.html）+ 给插件 import map 用的 Vue 出口
      input: {
        main: fileURLToPath(new URL('./index.html', import.meta.url)),
        'vue-host': fileURLToPath(new URL('./src/vue-host.js', import.meta.url)),
      },
      output: {
        // Vue 出口必须是固定文件名（import map 里写死它），其余仍走指纹命名
        entryFileNames: (chunk) =>
          chunk.name === 'vue-host' ? VUE_HOST_FILE : 'assets/[name]-[hash].js',
        // 必须关闭「压缩内部导出名」：打开时 vue-host 这个入口的导出名会被压成 a/b/c…，
        // 插件里的 `import { ref } from 'vue'` 就会报「不提供名为 ref 的导出」。
        minifyInternalExports: false,
      },
    },
  },
  server: {
    port: 5173,
    proxy: devProxy,
  },
})
