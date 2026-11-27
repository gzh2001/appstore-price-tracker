import { describe, expect, test } from 'vitest'

import { compareDecimal, sortByDecimal, toNumber } from '~/utils/decimal'

describe('compareDecimal', () => {
  test('按十进制大小比较，不受浮点误差影响', () => {
    expect(compareDecimal('0.199', '0.2')).toBeLessThan(0)
    expect(compareDecimal('0.2', '0.199')).toBeGreaterThan(0)
    expect(compareDecimal('9.999', '30')).toBeLessThan(0)
    expect(compareDecimal('99.99', '100')).toBeLessThan(0)
  })

  test('末尾的零不影响相等', () => {
    expect(compareDecimal('1.99', '1.990')).toBe(0)
    expect(compareDecimal('0.1', '0.10')).toBe(0)
    expect(compareDecimal('30', '30.00')).toBe(0)
  })

  test('负数与零', () => {
    expect(compareDecimal('-1', '0')).toBeLessThan(0)
    expect(compareDecimal('0', '-0.5')).toBeGreaterThan(0)
    expect(compareDecimal('-0.5', '-1')).toBeGreaterThan(0)
  })

  test('不是十进制数时抛错，不悄悄当成零', () => {
    expect(() => compareDecimal('abc', '1')).toThrow()
    expect(() => compareDecimal('', '1')).toThrow()
    expect(() => compareDecimal('1e5', '1')).toThrow()
  })
})

describe('sortByDecimal', () => {
  const amount = (item: { price: string | null }) => item.price

  test('升序时没有金额的排在最后，并保持原有先后', () => {
    const items = [
      { price: '9.999', name: 'tr' },
      { price: null, name: 'cn' },
      { price: '0.199', name: 'us' },
      { price: null, name: 'jp' },
      { price: '0.2', name: 'gb' },
    ]

    expect(sortByDecimal(items, amount).map((item) => item.name)).toEqual(['us', 'gb', 'tr', 'cn', 'jp'])
  })

  test('降序时没有金额的仍然排在最后', () => {
    const items = [{ price: '0.2' }, { price: null }, { price: '0.199' }]

    expect(sortByDecimal(items, amount, 'desc').map((item) => item.price)).toEqual(['0.2', '0.199', null])
  })

  test('金额相同的保持接口给出的先后', () => {
    const items = [{ price: '1', n: 1 }, { price: '1.0', n: 2 }, { price: '1.00', n: 3 }]

    expect(sortByDecimal(items, amount, 'desc').map((item) => item.n)).toEqual([1, 2, 3])
  })

  test('不改动原来的数组', () => {
    const items = [{ price: '2' }, { price: '1' }]

    sortByDecimal(items, amount)

    expect(items.map((item) => item.price)).toEqual(['2', '1'])
  })
})

describe('toNumber', () => {
  test('只在画图时用：把字符串转成数值', () => {
    expect(toNumber('0.199')).toBeCloseTo(0.199)
    expect(toNumber('30')).toBe(30)
  })
})
