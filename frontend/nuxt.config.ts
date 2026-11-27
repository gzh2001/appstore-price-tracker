export default defineNuxtConfig({
  // 单页应用：产物是静态文件，由 Nginx 托管并把 /api/ 反向代理到后端（需求文档 §11.1）
  ssr: false,
  modules: ['@element-plus/nuxt', '@pinia/nuxt'],
  devtools: { enabled: false },
  css: ['~/assets/css/main.css'],
  app: {
    head: {
      title: 'App Store 内购价格查询与比价',
      htmlAttrs: { lang: 'zh-CN' },
      meta: [
        { name: 'viewport', content: 'width=device-width, initial-scale=1' },
        { name: 'description', content: '比较不同地区公开的 App Store 内购标价，统一折算为指定货币' },
      ],
    },
  },
  nitro: {
    // 本地开发时把 /api 转到本机启动的后端；部署时由 Nginx 做同样的事。
    // 端到端测试用 NUXT_API_PROXY 指到测试用的假接口。
    // 开发代理按挂载方式转发，会去掉 /api 前缀；目标地址带上 /api 把它补回来，
    // 这样开发、测试与线上转发出去的路径一致，都是 /api/v1/...
    devProxy: {
      '/api': { target: `${process.env.NUXT_API_PROXY ?? 'http://127.0.0.1:8000'}/api`, changeOrigin: true },
    },
  },
  typescript: {
    strict: true,
  },
})
