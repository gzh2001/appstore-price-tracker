import { defineConfig } from '@playwright/test'

/**
 * 端到端测试：起开发服务器和一个假的接口，浏览器走真实的页面与网络。
 * 三个项目对应需求文档 NFR-09 的三种宽度：桌面、平板、手机。
 */
const WEB_PORT = 4173
const API_PORT = 4174

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: /.*\.spec\.ts$/,
  // 假接口带着状态（任务处于哪个阶段），用例一个一个跑
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'tablet', use: { viewport: { width: 768, height: 1024 } } },
    { name: 'mobile', use: { viewport: { width: 375, height: 812 } } },
  ],
  webServer: [
    {
      command: 'node tests/e2e/fake-api-server.mjs',
      url: `http://127.0.0.1:${API_PORT}/__control/state`,
      reuseExistingServer: true,
    },
    {
      // 只听 IPv4 的回环地址：默认的 localhost 在这台机器上只解析到 ::1，与接口的地址对不上
      command: 'node node_modules/nuxt/bin/nuxt.mjs dev --host 127.0.0.1 --port 4173',
      url: `http://127.0.0.1:${WEB_PORT}/`,
      env: { NUXT_API_PROXY: `http://127.0.0.1:${API_PORT}` },
      reuseExistingServer: true,
      timeout: 180_000,
    },
  ],
})
