/**
 * 十进制金额字符串的比较与排序，不经过浮点数。
 *
 * 接口给出的金额、汇率、百分比都是十进制字符串（如 "0.199"）。页面原样显示它们；需要比较或
 * 排序时按位数对齐后转成整数，所以 0.199 与 0.2 的先后不受浮点误差影响。
 */

interface Parts {
  units: bigint
  scale: number
}

const DECIMAL = /^([+-]?)(\d*)(?:\.(\d*))?$/

function parts(value: string): Parts {
  const match = DECIMAL.exec(value.trim())
  if (!match || (!match[2] && !match[3])) {
    throw new Error(`不是十进制数：${value}`)
  }
  const digits = `${match[2] || ''}${match[3] || ''}` || '0'
  const magnitude = BigInt(digits)
  return { units: match[1] === '-' ? -magnitude : magnitude, scale: (match[3] || '').length }
}

function aligned(value: Parts, scale: number): bigint {
  return value.units * 10n ** BigInt(scale - value.scale)
}

/** 比较两个十进制字符串：小于返回 -1，相等 0，大于 1。 */
export function compareDecimal(a: string, b: string): number {
  const left = parts(a)
  const right = parts(b)
  const scale = Math.max(left.scale, right.scale)
  const x = aligned(left, scale)
  const y = aligned(right, scale)
  return x < y ? -1 : x > y ? 1 : 0
}

/**
 * 给一列带金额的对象排序：有金额的按金额排在前，没有金额的保持原有先后排在后面。
 * 金额相同的也保持原有先后，不因排序而打乱接口给出的次序。
 */
export function sortByDecimal<T>(
  items: readonly T[],
  amount: (item: T) => string | null,
  order: 'asc' | 'desc' = 'asc'
): T[] {
  const sign = order === 'asc' ? 1 : -1
  return items
    .map((item, index) => ({ item, index, value: amount(item) }))
    .sort((a, b) => {
      if (a.value === null || b.value === null) {
        return a.value === b.value ? a.index - b.index : a.value === null ? 1 : -1
      }
      return compareDecimal(a.value, b.value) * sign || a.index - b.index
    })
    .map((entry) => entry.item)
}

/** 画图时才把金额转成数值：只决定柱子的长短，先后次序与文字都不依赖它。 */
export function toNumber(value: string): number {
  return Number(value)
}
