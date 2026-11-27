/**
 * 读取端到端测试与组件测试共用的固定响应（由 backend/scripts/export_frontend_fixtures.py 导出）。
 */

import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const FIXTURES = resolve(process.cwd(), 'tests/e2e/fixtures')

export function fixture<T>(name: string): T {
  return JSON.parse(readFileSync(resolve(FIXTURES, `${name}.json`), 'utf8')) as T
}

export function fixtureText(name: string): string {
  return readFileSync(resolve(FIXTURES, `${name}.txt`), 'utf8')
}

/** 全部固定响应的名字（不带扩展名）。 */
export function fixtureNames(): string[] {
  return readdirSync(FIXTURES)
    .filter((name) => name.endsWith('.json'))
    .map((name) => name.slice(0, -'.json'.length))
}
