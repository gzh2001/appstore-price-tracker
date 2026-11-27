/**
 * 测试用的接口替身：按路径返回固定数据或错误，并记下每一次调用。
 *
 * 形状和 ofetch 的客户端一致（可调用、有 create），所以 useApi 可以原样跑起来，
 * 整理错误信封、读取 Retry-After 这些逻辑在组件测试里也是真实的。
 */

import type { $Fetch, FetchOptions } from 'ofetch'

export interface Call {
  method: string
  /** 去掉 /api/v1 前缀与查询串之后的路径。 */
  path: string
  query: Record<string, string>
  body: unknown
}

/** 路径里以冒号开头的段是参数，例如 `/tasks/:taskId`。 */
export type Handler = (call: Call, params: Record<string, string>) => unknown

/** 一个失败响应：调用方会把它当成接口返回的非 2xx 响应。 */
export class Reply {
  constructor(
    readonly status: number,
    readonly data: unknown,
    readonly headers: Record<string, string> = {}
  ) {}
}

interface Route {
  method: string
  pattern: RegExp
  keys: string[]
  handler: Handler
}

function compile(path: string): { pattern: RegExp; keys: string[] } {
  const keys: string[] = []
  const source = path
    .split('/')
    .map((segment) => {
      if (segment.startsWith(':')) {
        keys.push(segment.slice(1))
        return '([^/]+)'
      }
      return segment.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    })
    .join('/')
  return { pattern: new RegExp(`^${source}$`), keys }
}

export class FakeApi {
  private readonly routes: Route[] = []
  readonly calls: Call[] = []

  constructor(routes: Record<string, Handler>) {
    for (const [key, handler] of Object.entries(routes)) {
      const [method, path] = key.split(' ', 2) as [string, string]
      const { pattern, keys } = compile(path)
      this.routes.push({ method: method.toUpperCase(), pattern, keys, handler })
    }
  }

  /** 用法与 Fetch 一致：`api<T>('/tasks', { query })`；`create()` 返回自己。 */
  readonly fetch: $Fetch = Object.assign((async (url: string, options: FetchOptions = {}) => {
    const method = (options.method ?? 'GET').toUpperCase()
    const base = String(options.baseURL ?? '')
    const target = url.startsWith(base) ? url.slice(base.length) : url
    const [path, search] = target.split('?') as [string, string | undefined]
    const query: Record<string, string> = {}
    // 与 FetchOptions.query 一致的写法：对象形式的查询参数，数组用逗号连接
    const given = options.query as Record<string, unknown> | undefined
    for (const [key, value] of Object.entries(given ?? {})) {
      if (value !== null && value !== undefined) {
        query[key] = Array.isArray(value) ? value.join(',') : String(value)
      }
    }
    for (const [key, value] of new URLSearchParams(search ?? '')) {
      query[key] = value
    }
    const call: Call = { method, path, query, body: options.body }
    this.calls.push(call)
    for (const route of this.routes) {
      const match = route.pattern.exec(path)
      if (!match || route.method !== method) {
        continue
      }
      const params: Record<string, string> = {}
      route.keys.forEach((key, index) => {
        params[key] = decodeURIComponent(match[index + 1])
      })
      const reply = await route.handler(call, params)
      if (reply instanceof Reply) {
        throw failure(reply)
      }
      return reply
    }
    throw failure(
      new Reply(404, {
        error: {
          code: 'NOT_FOUND',
          message: `测试替身没有这个路由：${method} ${path}`,
          request_id: 'req_fake',
          retryable: false,
        },
      })
    )
  }) as unknown as $Fetch, {
    create: (): $Fetch => this.fetch,
  })

  /** 最后一次调用，方便断言“保存时带上了哪些分组”这类事情。 */
  last(method: string, path?: string): Call | undefined {
    const found = this.calls.filter(
      (call) => call.method === method && (path === undefined || call.path === path)
    )
    return found[found.length - 1]
  }
}

function failure(reply: Reply): unknown {
  const headers = new Map(Object.entries(reply.headers).map(([key, value]) => [key.toLowerCase(), value]))
  const get = (name: string): string | null => headers.get(name.toLowerCase()) ?? null
  return { response: { status: reply.status, _data: reply.data, headers: { get } }, data: reply.data }
}

export function installFakeApi(routes: Record<string, Handler>): FakeApi {
  return new FakeApi(routes)
}

/** 带错误信封的失败响应。 */
export function envelope(
  status: number,
  code: string,
  message: string,
  headers: Record<string, string> = {}
): Reply {
  return new Reply(
    status,
    { error: { code, message, request_id: 'req_fake', retryable: status >= 500 } },
    headers
  )
}
