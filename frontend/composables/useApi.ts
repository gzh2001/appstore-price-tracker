/**
 * 接口调用：都在 `/api/v1` 之下，出错时整理成同一种错误对象（见 utils/api.ts）。
 *
 * 不自动重试：提交任务遇到 429 时重试会再占一次容量，什么时候重试由页面按 Retry-After 决定。
 */

import type { InjectionKey } from 'vue'

import { $fetch, type $Fetch } from 'ofetch'

import { asApiError } from '~/utils/api'

export const API_BASE = '/api/v1'

export type QueryValue = string | number | boolean | null | undefined | readonly string[]
export type Query = Record<string, QueryValue>

/** 去掉空值，数组用逗号连接：`regions: ['gb', 'us']` → `regions=gb,us`。 */
export function toParams(query: Query | undefined): Record<string, string> {
  const params: Record<string, string> = {}
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === null || value === undefined || value === '') {
      continue
    }
    params[key] = Array.isArray(value) ? value.join(',') : String(value)
  }
  return params
}

/** 请求体：会被序列化成 JSON 的对象。 */
export type JsonBody = object

export interface Api {
  get<T>(url: string, query?: Query): Promise<T>
  post<T>(url: string, body?: JsonBody): Promise<T>
  put<T>(url: string, body?: JsonBody): Promise<T>
  /** 下载用的同源地址（导出）：浏览器直接请求，响应头让它存成文件。 */
  download(path: string, query?: Query): string
}

export function useApi(fetcher: $Fetch = $fetch): Api {
  const client = fetcher.create({ baseURL: API_BASE, retry: false })

  async function run<T>(send: () => Promise<T>): Promise<T> {
    try {
      return await send()
    } catch (error) {
      throw asApiError(error)
    }
  }

  return {
    get: <T>(url: string, query?: Query) =>
      run(() => client<T>(url, { query: toParams(query) })),
    post: <T>(url: string, body?: JsonBody) =>
      run(() => client<T>(url, { method: 'POST', body: body as Record<string, unknown> | undefined })),
    put: <T>(url: string, body?: JsonBody) =>
      run(() => client<T>(url, { method: 'PUT', body: body as Record<string, unknown> | undefined })),
    download: (path, query) => {
      const search = new URLSearchParams(toParams(query)).toString()
      return `${API_BASE}${path}${search ? `?${search}` : ''}`
    },
  }
}

/**
 * 组件用这个拿接口：有人（测试）注入了就用人家的，没有就自己建一个。
 */
export const ApiKey: InjectionKey<Api> = Symbol('api')

export function useApiClient(): Api {
  return inject(ApiKey, null) ?? useApi()
}
