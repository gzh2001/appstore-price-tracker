import { beforeEach } from 'vitest'

beforeEach(() => {
  // 每个用例从干净的本地存储开始
  localStorage.clear()
})

// 测试用的路由器只知道挂载时的那一个地址，页面里指向别的地址的链接会各报一次警告；
// 这些地址在真实应用里都有，端到端测试会走到。只过滤这一种警告，别的不动。
const warn = console.warn
console.warn = (...args: unknown[]) => {
  if (typeof args[0] === 'string' && args[0].includes('[Vue Router warn]: No match found')) {
    return
  }
  warn(...args)
}
