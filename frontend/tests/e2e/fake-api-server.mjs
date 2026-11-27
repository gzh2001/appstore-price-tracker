/**
 * 端到端测试用的假接口：按固定响应（tests/e2e/fixtures，由后端的真实接口导出）回答 /api/v1 下的请求。
 *
 * 它记得自己发出去的任务处于哪个阶段，所以页面能真的经历“运行中 → 结束”；
 * 控制接口（/__control）让测试安排场景，并读回页面实际发出的请求。
 *
 * 只监听本机；不访问任何外部地址。
 */

import { createServer } from 'node:http'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const fixtures = resolve(here, 'fixtures')

const load = (name) => JSON.parse(readFileSync(resolve(fixtures, `${name}.json`), 'utf8'))
const text = (name) => readFileSync(resolve(fixtures, `${name}.txt`), 'utf8')

const PORT = Number(process.env.FAKE_API_PORT ?? 4174)

/** 'running'：一直运行，直到测试调用 /__control/finish；'unavailable'：所选地区全部不可用。 */
const state = {
  seq: 0,
  tasks: new Map(),
  nextPhase: 'running',
  capacityOnly: false,
  /** 保存过人工分组之后，读取接口给出的也是保存后的分组。 */
  mappings: 'mappings',
  requests: [],
}

function reset() {
  state.seq = 0
  state.tasks.clear()
  state.nextPhase = 'running'
  state.capacityOnly = false
  state.mappings = 'mappings'
  state.requests = []
}

function send(res, status, body, headers = {}) {
  const data = JSON.stringify(body)
  res.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(data),
    'x-request-id': 'req_e2e',
    ...headers,
  })
  res.end(data)
}

const fail = (res, name, headers = {}) => {
  const saved = load(name)
  send(res, saved.status, { error: saved.error }, headers)
}

function withId(view, id) {
  return { ...view, task_id: id }
}

/** 一个任务当前该给出的比价数据。 */
function versionOf(task) {
  if (task.converted) {
    return {
      products: 'products-after-conversion',
      comparison: 'comparison-after-conversion',
      matrix: 'matrix',
      unmatched: 'unmatched',
    }
  }
  if (task.grouped) {
    return { products: 'products-after', comparison: 'comparison-after', matrix: 'matrix-after', unmatched: 'unmatched-after' }
  }
  return { products: 'products', comparison: 'comparison', matrix: 'matrix', unmatched: 'unmatched' }
}

async function handle(req, res) {
  const url = new URL(req.url, `http://127.0.0.1:${PORT}`)
  const path = url.pathname
  const chunks = []
  for await (const chunk of req) {
    chunks.push(chunk)
  }
  const raw = Buffer.concat(chunks).toString('utf8')
  const body = raw ? JSON.parse(raw) : null

  // ---- 控制接口 ----
  if (path === '/__control/reset') {
    reset()
    return send(res, 200, { ok: true })
  }
  if (path === '/__control/state') {
    return send(res, 200, { tasks: [...state.tasks.values()], requests: state.requests })
  }
  if (path === '/__control' && req.method === 'POST') {
    if (typeof body.capacity === 'boolean') {
      state.capacityOnly = body.capacity
    }
    if (body.nextPhase) {
      state.nextPhase = body.nextPhase
    }
    return send(res, 200, { ok: true })
  }
  if (path === '/__control/finish') {
    for (const task of state.tasks.values()) {
      if (task.phase === 'running') {
        task.phase = 'finished'
      }
    }
    return send(res, 200, { ok: true })
  }

  // ---- /api/v1 ----
  if (!path.startsWith('/api/v1/')) {
    return send(res, 404, { error: { code: 'NOT_FOUND', message: `假接口没有这个路径：${path}`, request_id: 'req_e2e', retryable: false } })
  }
  state.requests.push({ method: req.method, path, query: Object.fromEntries(url.searchParams), body })

  const route = (pattern) => path.match(pattern)
  let match
  if (req.method === 'POST' && path === '/api/v1/tasks') {
    if (state.capacityOnly) {
      return fail(res, 'error-queue-full', { 'Retry-After': '5' })
    }
    state.seq += 1
    const id = `task_e2e_${state.seq}`
    const digits = String(body.app ?? '').match(/\d+/g)
    state.tasks.set(id, {
      id,
      phase: state.nextPhase,
      app_id: digits ? digits.join('') : body.app,
      requested: body.region_mode === 'all' ? 'all' : body.regions,
      target_currency: body.target_currency,
    })
    return send(res, 202, { ...load('task-created'), task_id: id, app_id: digits ? digits.join('') : body.app, target_currency: body.target_currency })
  }
  if (req.method === 'GET' && path === '/api/v1/tasks') {
    return send(res, 200, load('task-list'))
  }
  if (req.method === 'GET' && path === '/api/v1/storefronts') {
    return send(res, 200, load('storefronts'))
  }
  if (req.method === 'GET' && path === '/api/v1/currencies') {
    return send(res, 200, load('currencies'))
  }
  if (req.method === 'GET' && path === '/api/v1/exchange-rates') {
    return send(res, 200, { ...load('exchange-rates'), base: url.searchParams.get('base') ?? 'CNY' })
  }
  if ((match = route(/^\/api\/v1\/apps\/([^/]+)\/mappings$/))) {
    if (req.method === 'PUT') {
      state.mappings = 'mappings-after'
      for (const task of state.tasks.values()) {
        if (task.app_id === match[1]) {
          task.grouped = true
        }
      }
    }
    return send(res, 200, load(state.mappings))
  }
  if ((match = route(/^\/api\/v1\/apps\/([^/]+)$/)) && req.method === 'GET') {
    return send(res, 200, load('app'))
  }
  if ((match = route(/^\/api\/v1\/tasks\/([^/]+)(?:\/(.*))?$/))) {
    const task = state.tasks.get(match[1])
    if (!task) {
      return fail(res, 'error-task-not-found')
    }
    const action = match[2] ?? ''
    const detail =
      task.phase === 'running' ? load('task-running') : task.phase === 'unavailable' ? load('task-unavailable') : load('task-finished')
    if (action === '' && req.method === 'GET') {
      return send(res, 200, withId(task.phase === 'running' ? { ...detail, result_available: false } : detail, task.id))
    }
    if (action === 'regions' && req.method === 'GET') {
      const name = task.phase === 'running' ? 'regions-running' : task.phase === 'unavailable' ? 'regions-unavailable' : 'regions-final'
      return send(res, 200, withId(load(name), task.id))
    }
    if (req.method === 'POST') {
      const fixtureByAction = { cancel: null, retry: 'retry', recheck: 'recheck', conversions: 'conversion', recompare: 'recompare' }
      if (!(action in fixtureByAction)) {
        return fail(res, 'error-task-not-found')
      }
      if (action === 'cancel') {
        task.phase = 'finished'
        return send(res, 200, withId({ ...detail, status: 'CANCELLED', result_available: false }, task.id))
      }
      if (action === 'conversions') {
        task.converted = true
      }
      if (action === 'recompare') {
        task.grouped = true
        state.mappings = 'mappings-after'
      }
      return send(res, action === 'retry' || action === 'recheck' ? 202 : 201, withId(load(fixtureByAction[action]), `${task.id}_${action}`))
    }
    // 比价结果：任务没结束或没有可比的结果时，接口说“还没有”
    if (task.phase !== 'finished' || req.method !== 'GET') {
      if (action === 'export') {
        const csv = url.searchParams.get('format') === 'csv'
        const payload = csv ? text('export-unavailable') : JSON.stringify(load('export'))
        res.writeHead(200, {
          'content-type': csv ? 'text/csv; charset=utf-8' : 'application/json; charset=utf-8',
          'content-disposition': `attachment; filename="app-${task.app_id}-${task.id}.${csv ? 'csv' : 'json'}"`,
        })
        return res.end(payload)
      }
      return fail(res, 'error-task-not-found')
    }
    const names = versionOf(task)
    if (action === 'products') {
      return send(res, 200, withId(load(names.products), task.id))
    }
    if (action === 'comparison') {
      const chosen =
        url.searchParams.get('baseline_region') === 'cn' ? 'comparison-baseline-cn' : names.comparison
      return send(res, 200, withId(load(chosen), task.id))
    }
    if (action === 'matrix') {
      return send(res, 200, withId(load(names.matrix), task.id))
    }
    if (action === 'unmatched') {
      return send(res, 200, withId(load(names.unmatched), task.id))
    }
    if (action === 'export') {
      const csv = url.searchParams.get('format') === 'csv'
      const payload = csv ? text('export') : JSON.stringify(load('export'))
      res.writeHead(200, {
        'content-type': csv ? 'text/csv; charset=utf-8' : 'application/json; charset=utf-8',
        'content-disposition': `attachment; filename="app-${task.app_id}-${task.id}.${csv ? 'csv' : 'json'}"`,
      })
      return res.end(payload)
    }
  }
  return fail(res, 'error-task-not-found')
}

createServer((req, res) => {
  handle(req, res).catch((error) => {
    send(res, 500, { error: { code: 'INTERNAL_ERROR', message: String(error), request_id: 'req_e2e', retryable: true } })
  })
}).listen(PORT, '127.0.0.1', () => {
  console.log(`假接口已启动：http://127.0.0.1:${PORT}`)
})
