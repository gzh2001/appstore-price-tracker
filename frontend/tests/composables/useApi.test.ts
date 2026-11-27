import { describe, expect, test } from 'vitest'

import { API_BASE, toParams, useApi } from '~/composables/useApi'
import { envelope, installFakeApi } from '../helpers/fakeApi'

describe('toParams', () => {
  test('去掉空值，数组用逗号连接', () => {
    expect(
      toParams({ page: 1, regions: ['gb', 'us'], nothing: null, gone: undefined, empty: '', flag: false })
    ).toEqual({ page: '1', regions: 'gb,us', flag: 'false' })
  })
})

describe('useApi', () => {
  test('GET 带上查询参数并原样返回数据', async () => {
    const fake = installFakeApi({
      'GET /tasks': (call) => ({ path: call.path, query: call.query }),
    })
    const api = useApi(fake.fetch)

    await expect(api.get<{ path: string; query: Record<string, string> }>('/tasks', { page: 2, status: 'FAILED' })).resolves.toEqual({
      path: '/tasks',
      query: { page: '2', status: 'FAILED' },
    })
  })

  test('POST 与 PUT 带上请求体', async () => {
    const fake = installFakeApi({
      'POST /tasks': (call) => ({ method: call.method, body: call.body }),
      'PUT /apps/:id/mappings': (call, params) => ({ method: call.method, id: params.id, body: call.body }),
    })
    const api = useApi(fake.fetch)

    await expect(api.post('/tasks', { app: '1' })).resolves.toEqual({ method: 'POST', body: { app: '1' } })
    await expect(api.put('/apps/123/mappings', { groups: [] })).resolves.toEqual({ method: 'PUT', id: '123', body: { groups: [] } })
  })

  test('失败时抛出整理过的错误对象，Retry-After 取自响应头', async () => {
    const fake = installFakeApi({
      'POST /tasks': () => envelope(429, 'QUEUE_FULL', '队列已满', { 'Retry-After': '7' }),
    })
    const api = useApi(fake.fetch)

    await expect(api.post('/tasks', {})).rejects.toMatchObject({
      status: 429,
      code: 'QUEUE_FULL',
      message: '队列已满',
      retryAfter: 7,
      requestId: 'req_fake',
    })
  })

  test('下载地址是同源的，查询参数与 GET 的写法一致', () => {
    const api = useApi(installFakeApi({}).fetch)

    expect(api.download('/tasks/t1/export', { format: 'csv', product_id: 'p1', regions: ['us', 'gb'], skip: null })).toBe(
      `${API_BASE}/tasks/t1/export?format=csv&product_id=p1&regions=us%2Cgb`
    )
    expect(api.download('/tasks/t1/export')).toBe(`${API_BASE}/tasks/t1/export`)
  })
})
