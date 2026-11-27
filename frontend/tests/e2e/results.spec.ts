import { expect, expectNoPageOverflow, isNarrowViewport, openSelect, test } from './helpers'

/** formatAmount 用窄不断行空格连接金额与货币代码。 */
const NARROW = '\u202f'

test('地区矩阵：每列独立标出最低价，可切换本地价格，页面不横向溢出', async ({ page, scenario }) => {
  const finished = await scenario.createTask()
  await page.goto(`/tasks/${finished}/results`)
  await expect(page.getByRole('heading', { name: 'Juno: New Origins' })).toBeVisible()

  await page.getByRole('tab', { name: '地区矩阵' }).click()
  await expect(page.getByRole('heading', { name: '地区 × 商品价格矩阵' })).toBeVisible()
  const table = page.locator('.el-table').filter({ hasText: 'Career Bundle' })
  await expect(table).toBeVisible()
  // 四个商品各有一格“最低”，都在美区那一行
  await expect(table.getByText('最低')).toHaveCount(4)
  await expect(table.getByText('— 缺汇率')).toHaveCount(4) // 英国缺汇率，四个商品都是
  await expect(table.getByText('— 商品未展示')).toHaveCount(1) // 日本没有 Remove Ads
  await expect(table.getByText('应用未上架/不可用')).toHaveCount(1) // 整行提示
  await expectNoPageOverflow(page)

  await page.getByText('本地价格', { exact: true }).click()
  await expect(table.getByText('$4.99')).toBeVisible() // 原始价格文本
  await expect(table.getByText('最低')).toHaveCount(4) // 最低价标记仍按折算价

  // 点击单元格看详情
  await table.getByText('$4.99').click()
  await expect(page.getByText(/美国 US · Career Bundle；本地价格 \$4\.99（USD）/)).toBeVisible()
})

test('AC-24：把未匹配的商品并入已有商品，比价结果随之更新', async ({ page, scenario }) => {
  const id = await scenario.createTask()
  await page.goto(`/tasks/${id}/results`)
  await expect(page.getByRole('heading', { name: 'Juno: New Origins' })).toBeVisible()

  await page.getByRole('tab', { name: '未匹配商品（1）' }).click()
  const unmatched = page.locator('#unmatched')
  const row = unmatched.getByRole('row').filter({ hasText: '広告削除' })
  await expect(row).toContainText('没有其他地区的同名条目')
  const groupButton = unmatched.getByRole('button', { name: '归组' })
  await expect(groupButton).toBeDisabled()

  await row.locator('.el-checkbox').click() // 原生复选框是看不见的，点它外层的标签
  await expect(groupButton).toHaveText('把选中的 1 项归组')
  await groupButton.click()

  const dialog = page.getByRole('dialog', { name: '手动分组' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText(/日本 JP：広告削除/)).toBeVisible()
  const save = dialog.getByRole('button', { name: '保存并重新归并' })
  await expect(save).toBeDisabled() // 还没说并入哪个商品
  await dialog.getByText('并入已有商品').click()
  await openSelect(page, '目标商品')
  await page.getByRole('option', { name: 'Remove Ads' }).click()
  await expect(save).toBeEnabled()
  await save.click()

  await expect(page.getByText('已按新的人工分组重新归并')).toBeVisible()
  await expect(unmatched.getByText('没有未匹配的商品。')).toBeVisible()
  const groups = unmatched.locator('.unmatched__groups')
  await expect(groups).toContainText('Remove Ads')
  await expect(groups).toContainText('日本 JP「広告削除」')

  // 比价结果随之更新：日本的那一条并进了 Remove Ads，按人工确认的归并参与比较
  await page.getByRole('tab', { name: '单商品比价' }).click()
  const prices = page.getByRole('region', { name: '价格明细' })
  const japan = prices.getByRole('row').filter({ hasText: '日本' })
  await expect(japan).toContainText('広告削除')
  if (isNarrowViewport(page)) {
    await japan.locator('.el-table__expand-icon').click() // 手机上“匹配状态”在展开行里
    await expect(prices.getByText('人工确认')).toBeVisible()
  } else {
    await expect(japan).toContainText('人工确认')
  }

  const saved = (await scenario.requests()).find((request) => request.method === 'PUT')
  expect(saved?.path).toBe('/api/v1/apps/6475594930/mappings')
  expect(saved?.body).toMatchObject({ groups: [{ members: [{ region: 'jp', name: '広告削除' }], target: 'name:remove ads' }] })
  expect((await scenario.requests()).some((request) => request.path === `/api/v1/tasks/${id}/recompare`)).toBe(true)
})

test('AC-35：基准地区不可用时说明原因，不换成别的地区；不可用地区有判定原因', async ({ page, scenario }) => {
  const id = await scenario.createTask()
  await page.goto(`/tasks/${id}/results`)
  await expect(page.getByRole('heading', { name: 'Juno: New Origins' })).toBeVisible()
  await expect(page.getByText('未选择基准地区')).toBeVisible()

  await openSelect(page, '基准地区')
  await page.getByRole('option', { name: /中国大陆/ }).click()
  await expect(page.getByText('基准地区不可用，无法计算差价')).toBeVisible()
  const baselineCard = page.getByText('相较基准地区').locator('..')
  await expect(baselineCard).not.toContainText('便宜')
  await expectNoPageOverflow(page)

  // 明细表里不可用地区：金额为空；展开后有检查时间、原始链接与判定原因
  const row = page.locator('.prices-table .el-table__row').filter({ hasText: '中国大陆' })
  await expect(row).toContainText('— 应用未上架/不可用')
  await row.locator('.el-table__expand-icon').click()
  await expect(page.getByText('同一应用在本任务的其他地区返回 200')).toBeVisible()
  await expect(page.getByText('https://apps.apple.com/cn/app/id6475594930?l=en').first()).toBeVisible()
})

test('切换目标货币：建立换算版本，不重新抓取', async ({ page, scenario }) => {
  const id = await scenario.createTask()
  await page.goto(`/tasks/${id}/results`)
  await expect(page.getByRole('heading', { name: 'Juno: New Origins' })).toBeVisible()
  await expect(page.getByText(`0.199${NARROW}CNY`).first()).toBeVisible() // 目标货币 CNY 时美区的最低价

  const before = (await scenario.requests()).length
  await openSelect(page, '目标货币')
  await page.getByRole('option', { name: 'USD' }).click()

  await expect(page.getByText('已按 USD 换算')).toBeVisible()
  const overview = page.getByRole('region', { name: '价格概览' })
  await expect(overview.getByText(`1.99${NARROW}USD`)).toBeVisible() // 美区的最低价按新货币折算
  await expect(overview.getByText(`30${NARROW}USD`)).toBeVisible() // 日本 300 日元折算后的最高价
  await expect(page.getByText(`0.199${NARROW}CNY`)).toHaveCount(0)

  const sent = (await scenario.requests()).slice(before)
  expect(sent.some((request) => request.method === 'POST' && request.path === `/api/v1/tasks/${id}/conversions`)).toBe(true)
  expect(sent.some((request) => request.method === 'POST' && request.path === '/api/v1/tasks')).toBe(false) // 没有新建任务
})

test('AC-32：所选地区全部不可用时保留地区清单，隐藏图表与最低价卡片', async ({ page, scenario }) => {
  const id = await scenario.createTask({ phase: 'unavailable', regions: ['cn'] })
  await page.goto(`/tasks/${id}/results`)

  await expect(page.getByText('所选地区均未发现可用应用（已确认不可用）')).toBeVisible()
  await expect(page.getByText('中国大陆')).toBeVisible()
  await expect(page.getByText('应用未上架/不可用').first()).toBeVisible()
  await expect(page.getByText('最低折算价格')).toHaveCount(0)
  await expect(page.getByText('地区价格分布')).toHaveCount(0)
  await expect(page.getByRole('link', { name: '重新选择地区' })).toBeVisible()
  await expect(page.getByRole('button', { name: '重新检查不可用地区' })).toBeVisible()
  await expectNoPageOverflow(page)
})

test('明细表：筛选、搜索、排序与分页', async ({ page, scenario }) => {
  const id = await scenario.createTask()
  await page.goto(`/tasks/${id}/results`)
  const prices = page.getByRole('region', { name: '价格明细' })
  await expect(prices).toBeVisible()
  const rows = prices.locator('.el-table__row')

  await openSelect(page, '按数据状态筛选')
  await page.getByRole('option', { name: '仅有效价格' }).click()
  await expect(rows).toHaveCount(2)
  await expect(rows.first()).toContainText('美国')

  await prices.getByRole('textbox', { name: '搜索地区' }).fill('英国')
  await expect(rows).toHaveCount(0)
  await expect(prices.getByText('没有符合条件的地区。')).toBeVisible()

  await prices.getByRole('textbox', { name: '搜索地区' }).fill('')
  await openSelect(page, '按数据状态筛选')
  await page.getByRole('option', { name: '全部地区' }).click()
  await prices.getByText('价格降序').click()
  await expect(rows.nth(1)).toContainText('美国') // 有效价格降序，其余仍在末尾
  await expect(rows).toHaveCount(6) // 不可比的地区没有被删掉
  await expectNoPageOverflow(page)

  if (isNarrowViewport(page)) {
    // 手机上不渲染次要列，不给它们留出一片空白；同样的内容在展开行里
    await expect(prices.getByRole('columnheader', { name: '较最低价' })).toHaveCount(0)
    await rows.first().locator('.el-table__expand-icon').click()
    await expect(prices.getByText('本地金额')).toBeVisible()
  }
})

test('刷新价格：同一应用、地区与目标货币新建一个任务', async ({ page, scenario }) => {
  const id = await scenario.createTask()
  await page.goto(`/tasks/${id}/results`)
  await expect(page.getByRole('heading', { name: 'Juno: New Origins' })).toBeVisible()

  await page.getByRole('button', { name: '刷新价格' }).click()
  await page.getByRole('button', { name: '确定' }).click()

  await expect(page).toHaveURL(/\/tasks\/task_e2e_2$/)
  await expect(page.getByText('正在抓取地区价格')).toBeVisible()
  const created = (await scenario.requests()).filter((request) => request.path === '/api/v1/tasks').at(-1)
  expect(created?.body).toMatchObject({ app: '6475594930', force_refresh: true, target_currency: 'CNY', regions: ['cn', 'gb', 'jp', 'kr', 'tr', 'us'] })
})

test('手机端导航折叠成菜单', async ({ page }) => {
  await page.goto('/')
  const toggle = page.getByRole('button', { name: '菜单' })
  if (!isNarrowViewport(page)) {
    await expect(page.getByRole('navigation', { name: '主导航' })).toBeVisible()
    await expect(toggle).toHaveCount(0)
    return
  }
  await expect(page.getByRole('link', { name: '查询任务' })).toBeHidden()
  await toggle.click()
  await expect(page.getByRole('link', { name: '查询任务' })).toBeVisible()
  await page.getByRole('link', { name: '查询任务' }).click()
  await expect(page).toHaveURL(/\/tasks$/)
})
