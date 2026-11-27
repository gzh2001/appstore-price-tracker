import { defineVitestConfig } from '@nuxt/test-utils/config'

export default defineVitestConfig({
  test: {
    // 在 Nuxt 环境里跑：自动引入、别名与插件都和真实应用一致
    environment: 'nuxt',
    include: ['tests/{unit,composables,stores,components,pages}/**/*.test.ts', 'tests/e2e/*.test.ts'],
    setupFiles: ['tests/setup.ts'],
    restoreMocks: true,
    // 每个测试文件都要先搭好一个 Nuxt 应用，机器忙的时候会超过默认的 10 秒
    hookTimeout: 60_000,
    testTimeout: 20_000,
  },
})
