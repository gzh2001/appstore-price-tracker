import { describe, expect, test } from 'vitest'

import PriceMatrix from '~/components/PriceMatrix.vue'
import type { MatrixCell, MatrixRow, MatrixView, StorefrontList } from '~/types/api'
import { fixture } from '../helpers/fixtures'
import { installFakeApi } from '../helpers/fakeApi'
import { mountWithApi, settle } from '../helpers/mount'

const matrix = fixture<MatrixView>('matrix')
const storefronts = fixture<StorefrontList>('storefronts').items

type State = {
  rows: MatrixRow[]
  cell: (row: MatrixRow, columnId: string) => MatrixCell
  priceOf: (cell: MatrixCell) => string | null
  pick: (row: MatrixRow, column: { property?: string }) => void
  mode: 'converted' | 'local'
  search: string
  chosen: string[]
}

function clone(view: MatrixView): MatrixView {
  return JSON.parse(JSON.stringify(view)) as MatrixView
}

async function mountMatrix(view: MatrixView = matrix) {
  const wrapper = await mountWithApi(PriceMatrix, installFakeApi({}), { props: { matrix: view, storefronts } })
  const state = wrapper.vm as unknown as State
  const row = (code: string) => view.rows.find((item) => item.country_code === code)!
  return { wrapper, state, row }
}

/** 每一列里标了“最低”的行（按地区代码），按列的先后排列。 */
function lowestByColumn(wrapper: Awaited<ReturnType<typeof mountMatrix>>['wrapper']): string[][] {
  const header = wrapper.findAll('.el-table__header th').map((cell) => cell.text())
  const result: string[][] = header.map(() => [])
  for (const row of wrapper.findAll('.el-table__body tr.el-table__row')) {
    const code = row.find('td').text().trim().toUpperCase().slice(-2)
    row.findAll('td').forEach((cell, index) => {
      if (cell.find('.matrix__lowest').exists()) {
        result[index].push(code)
      }
    })
  }
  return result
}

describe('PriceMatrix', () => {
  test('行是地区，列是标准商品', async () => {
    const { state } = await mountMatrix()

    expect(state.rows.map((row) => row.country_code)).toEqual(['cn', 'gb', 'jp', 'kr', 'tr', 'us'])
    expect(state.rows[0].cells).toHaveLength(4)
  })

  test('每一列各自标出自己的最低价', async () => {
    const moved = clone(matrix)
    const career = moved.columns[0].id
    moved.rows.find((row) => row.country_code === 'tr')!.cells[0].is_lowest = true
    moved.rows.find((row) => row.country_code === 'us')!.cells[0].is_lowest = false
    const { wrapper } = await mountMatrix(moved)

    expect(lowestByColumn(wrapper)).toEqual([
      [],
      ['TR'],
      ['US'],
      ['US'],
      ['US'],
    ])
  })

  test('单元格显示折算价，没有价格的写明状态', async () => {
    const { wrapper, state, row } = await mountMatrix()
    const career = matrix.columns[0].id

    expect(state.priceOf(state.cell(row('us'), career))).toBe('0.499\u202fCNY')
    const text = wrapper.text()
    expect(text).toContain('— 应用不可用') // 中国大陆
    expect(text).toContain('— 缺汇率') // 英国
    expect(text).toContain('— 商品未展示') // 日本没有 Remove Ads
    expect(text).toContain('— 查询异常') // 韩国抓取失败
    expect(wrapper.find('.matrix__unavailable').text()).toBe('应用未上架/不可用')
  })

  test('切换成本地价格后显示原始价格文本，最低价标记不变', async () => {
    const { wrapper, state, row } = await mountMatrix()
    const career = matrix.columns[0].id
    const before = lowestByColumn(wrapper)

    state.mode = 'local'
    await settle()

    expect(state.priceOf(state.cell(row('us'), career))).toBe('$4.99')
    expect(wrapper.text()).toContain('$4.99')
    expect(lowestByColumn(wrapper)).toEqual(before)
  })

  test('筛选地区与选择商品列', async () => {
    const { state } = await mountMatrix()

    state.search = '日本'
    await settle()
    expect(state.rows.map((row) => row.country_code)).toEqual(['jp'])

    state.search = ''
    state.chosen = [matrix.columns[0].id]
    await settle()
    expect(state.rows).toHaveLength(6)
  })

  test('点击单元格给出详情', async () => {
    const { wrapper, state, row } = await mountMatrix()
    const career = matrix.columns[0].id

    state.pick(row('us'), { property: career })
    await settle()

    const text = wrapper.find('.matrix__detail').text()
    expect(text).toContain('美国 US · Career Bundle')
    expect(text).toContain('本地价格 $4.99（USD）')
    expect(text).toContain('折算价格 0.499\u202fCNY')
    expect(text).toContain('状态 正常（这一列的最低价）')
  })

  test('提示不做跨商品的排名或相加', async () => {
    const { wrapper } = await mountMatrix()

    expect(wrapper.text()).toContain('不同商品的价格不互相排名，也不相加')
  })
})
