/**
 * 把各种失败整理成同一种错误对象：接口的错误信封、没有信封的响应、网络不通。
 */

import { errorText } from '~/utils/labels'

export interface ApiError {
  /** HTTP 状态；没有拿到响应时是 0。 */
  status: number
  code: string
  message: string
  requestId: string | null
  retryable: boolean
  /** Retry-After 头里的秒数；没有或无法识别时是 null。 */
  retryAfter: number | null
}

interface Failure {
  status?: number
  data?: unknown
  retryAfter?: string | null
}

const GENERIC: Record<number, string> = {
  400: '请求有误',
  401: '没有权限',
  403: '没有权限',
  404: '不存在',
  405: '请求方式不被支持',
  409: '当前状态下不能执行这个操作',
  422: '提交的内容不合法',
  429: '服务繁忙，请稍后重试',
  500: '服务出了点问题，请稍后重试',
  502: '服务暂不可用，请稍后重试',
  503: '服务暂不可用，请稍后重试',
  504: '服务响应超时，请稍后重试',
}

function bodyOf(data: unknown): { code?: unknown; message?: unknown; request_id?: unknown; retryable?: unknown } {
  if (data && typeof data === 'object' && 'error' in data) {
    const error = (data as { error: unknown }).error
    if (error && typeof error === 'object') {
      return error as { code?: unknown; message?: unknown; request_id?: unknown; retryable?: unknown }
    }
  }
  return {}
}

function seconds(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value.trim() === '') {
    return null
  }
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed >= 0 ? Math.ceil(parsed) : null
}

export function toApiError(failure: Failure): ApiError {
  const status = failure.status ?? 0
  if (status === 0) {
    return {
      status: 0,
      code: 'NETWORK_ERROR',
      message: '连不上服务端，请确认服务已经启动后重试',
      requestId: null,
      retryable: true,
      retryAfter: null,
    }
  }
  const body = bodyOf(failure.data)
  const given = typeof body.code === 'string' ? body.code : null
  const code = given ?? `HTTP_${status}`
  const message =
    typeof body.message === 'string' && body.message
      ? body.message
      : given
        ? errorText(given)
        : (GENERIC[status] ?? `请求失败（HTTP ${status}）`)
  return {
    status,
    code,
    message,
    requestId: typeof body.request_id === 'string' ? body.request_id : null,
    retryable: typeof body.retryable === 'boolean' ? body.retryable : status >= 500,
    retryAfter: seconds(failure.retryAfter),
  }
}

function isApiError(value: unknown): value is ApiError {
  if (value === null || typeof value !== 'object') {
    return false
  }
  const candidate = value as Record<string, unknown>
  return (
    typeof candidate.status === 'number' &&
    typeof candidate.code === 'string' &&
    typeof candidate.message === 'string' &&
    'retryAfter' in candidate
  )
}

/**
 * 把抛出来的任何东西变成 ApiError。
 *
 * 接口调用库抛出的错误里带着原始响应（状态、响应体、响应头），信封就从响应体里取；
 * 什么响应都没有的是网络不通。
 */
export function asApiError(error: unknown): ApiError {
  if (isApiError(error)) {
    return error
  }
  const source = (error ?? {}) as Record<string, unknown>
  const response = (source.response ?? {}) as Record<string, unknown>
  const status = firstNumber(source.status, source.statusCode, response.status)
  const data = source.data ?? response._data ?? response.data
  const headers = response.headers as { get?: (name: string) => string | null } | undefined
  return toApiError({
    status: status ?? undefined,
    data,
    retryAfter: headers?.get?.('Retry-After') ?? null,
  })
}

function firstNumber(...values: unknown[]): number | null {
  for (const value of values) {
    if (typeof value === 'number') {
      return value
    }
  }
  return null
}

/** 给用户看的错误说明：原因，加上便于反馈的请求标识。 */
export function describeError(error: ApiError): string {
  return error.requestId ? `${error.message}（请求标识 ${error.requestId}）` : error.message
}

export function isCapacity(error: ApiError): boolean {
  return error.status === 429 && (error.code === 'QUEUE_FULL' || error.code === 'REGION_CAPACITY_EXCEEDED')
}
