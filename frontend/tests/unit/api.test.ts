import { describe, expect, test } from 'vitest'

import { asApiError, describeError, isCapacity, toApiError } from '~/utils/api'

const ENVELOPE = {
  error: { code: 'QUEUE_FULL', message: '等待中的任务已有 1 个，队列已满', request_id: 'req_q', retryable: true },
}

describe('toApiError', () => {
  test('从错误信封整理出来', () => {
    expect(
      toApiError({
        status: 404,
        data: { error: { code: 'TASK_NOT_FOUND', message: '任务不存在', request_id: 'req_abc', retryable: false } },
      })
    ).toEqual({
      status: 404,
      code: 'TASK_NOT_FOUND',
      message: '任务不存在',
      requestId: 'req_abc',
      retryable: false,
      retryAfter: null,
    })
  })

  test('容量不足带 Retry-After', () => {
    const error = toApiError({ status: 429, retryAfter: '5', data: ENVELOPE })

    expect(error.retryAfter).toBe(5)
    expect(isCapacity(error)).toBe(true)
    expect(isCapacity({ ...error, status: 409 })).toBe(false)
    expect(isCapacity({ ...error, code: 'OTHER' })).toBe(false)
  })

  test('Retry-After 认不出时是 null，不是 0', () => {
    expect(toApiError({ status: 429, retryAfter: 'Wed, 21 Oct 2026 07:28:00 GMT' }).retryAfter).toBeNull()
    expect(toApiError({ status: 503, data: {} }).retryAfter).toBeNull()
    expect(toApiError({ status: 429, retryAfter: '2.4' }).retryAfter).toBe(3)
  })

  test('没有响应就是网络不通', () => {
    const error = toApiError({})

    expect(error.status).toBe(0)
    expect(error.code).toBe('NETWORK_ERROR')
    expect(error.retryable).toBe(true)
    expect(error.message).toContain('连不上服务端')
  })

  test('响应里没有信封时按状态码说人话', () => {
    const error = toApiError({ status: 500, data: 'Internal Server Error' })

    expect(error.code).toBe('HTTP_500')
    expect(error.message).toBe('服务出了点问题，请稍后重试')
    expect(error.retryable).toBe(true)
    expect(toApiError({ status: 418 }).message).toBe('请求失败（HTTP 418）')
  })

  test('信封里只有错误码时按错误码兜底', () => {
    const error = toApiError({ status: 404, data: { error: { code: 'TASK_NOT_FOUND' } } })

    expect(error.message).toBe('任务不存在')
    expect(error.requestId).toBeNull()
    expect(error.retryable).toBe(false)
  })
})

describe('asApiError', () => {
  test('接口调用库抛出的错误：从原始响应里取信封与 Retry-After', () => {
    const failure = {
      response: {
        status: 429,
        _data: ENVELOPE,
        headers: { get: (name: string) => (name === 'Retry-After' ? '5' : null) },
      },
      data: ENVELOPE,
    }

    expect(asApiError(failure)).toEqual({
      status: 429,
      code: 'QUEUE_FULL',
      message: '等待中的任务已有 1 个，队列已满',
      requestId: 'req_q',
      retryable: true,
      retryAfter: 5,
    })
  })

  test('什么响应都没有的是网络不通', () => {
    const error = asApiError(new TypeError('fetch failed'))

    expect(error.status).toBe(0)
    expect(error.code).toBe('NETWORK_ERROR')
    expect(error.message).toContain('服务已经启动')
  })

  test('抛出来的不是对象也不会崩', () => {
    expect(asApiError(undefined).code).toBe('NETWORK_ERROR')
    expect(asApiError('boom').code).toBe('NETWORK_ERROR')
  })

  test('已经是错误对象的原样返回', () => {
    const error = asApiError({ response: { status: 404, _data: { error: { code: 'TASK_NOT_FOUND', message: 'x', request_id: 'r', retryable: false } } } })

    expect(asApiError(error)).toBe(error)
  })
})

describe('describeError', () => {
  test('说明里带上请求标识，便于对照服务端日志', () => {
    const base = toApiError({ status: 500 })

    expect(describeError({ ...base, requestId: 'req_9' })).toBe('服务出了点问题，请稍后重试（请求标识 req_9）')
    expect(describeError(base)).toBe('服务出了点问题，请稍后重试')
  })
})
