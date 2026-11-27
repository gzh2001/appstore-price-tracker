import { expect, expectNoPageOverflow, openSelect, test } from './helpers'

const APP = '6475594930'

test('AC-22：输入应用 → 查询进度 → 比价 → 导出，页面不横向溢出', async ({ page, scenario }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '全球 App Store 内购价格查询' })).toBeVisible()
  await expect(page.getByText('已选 6 个地区')).toBeVisible() // 默认选中常用地区

  const input = page.getByLabel('App Store 链接或 App ID')
  await input.fill(`https://apps.apple.com/jp/app/id${APP}`)
  await expect(page.getByText('原链接地区（日本）')).toBeVisible()
  await page.getByText('常用地区（6）').click()
  await page.getByRole('button', { name: '开始查询' }).click()

  // 进度页
  await expect(page).toHaveURL(/\/tasks\/task_e2e_1$/)
  await expect(page.getByText('3 / 6 个地区已完成')).toBeVisible()
  await expect(page.getByText('正在抓取地区价格')).toBeVisible()
  await expect(page.getByRole('row', { name: /韩国/ })).toContainText('网络错误') // 失败的地区带原因
  const submitted = (await scenario.requests()).find((request) => request.path === '/api/v1/tasks')
  expect(submitted?.body).toMatchObject({
    app: `https://apps.apple.com/jp/app/id${APP}`,
    region_mode: 'selected',
    regions: ['cn', 'hk', 'us', 'jp', 'tr', 'in'],
    target_currency: 'CNY',
  })
  await expectNoPageOverflow(page)

  // AC-17：刷新不丢任务
  await page.reload()
  await expect(page.getByText('3 / 6 个地区已完成')).toBeVisible()
  await expect(page).toHaveURL(/\/tasks\/task_e2e_1$/)

  // 任务结束后出现“查看已有结果”
  await scenario.finish()
  await expect(page.getByRole('link', { name: '查看已有结果' })).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('任务已完成，部分地区没有拿到结果')).toBeVisible()
  await page.getByRole('link', { name: '查看已有结果' }).click()

  // 比价页
  await expect(page).toHaveURL(/\/results/)
  await expect(page.getByRole('heading', { name: 'Juno: New Origins' })).toBeVisible()
  await expect(page.getByText('有效比价 2 / 请求 6')).toBeVisible()
  await expect(page.getByText('最低折算价格')).toBeVisible()
  await expect(page.getByText('0.199', { exact: false }).first()).toBeVisible()
  await expect(page.getByText('地区价格分布')).toBeVisible()
  await expect(page.getByText('价格明细')).toBeVisible()
  await expect(page.getByText('— 应用未上架/不可用').first()).toBeVisible() // AC-35：不可用地区的展示
  await expect(page.getByText('缺汇率').first()).toBeVisible()
  await expectNoPageOverflow(page)

  // 导出 CSV：范围说明 → 下载
  await page.getByRole('button', { name: '导出' }).click()
  await page.getByRole('menuitem', { name: '导出 CSV' }).click()
  await expect(page.getByText('将导出商品「Remove Ads」的地区价格（CSV）')).toBeVisible()
  // 先开始等下载再点确定：文件很小，后等的话事件可能已经过去了
  const downloaded = page.waitForEvent('download')
  await page.getByRole('button', { name: '确定' }).click()
  const download = await downloaded
  expect(download.suggestedFilename()).toBe(`app-${APP}-task_e2e_1.csv`)
  const stream = await download.createReadStream()
  const chunks: Buffer[] = []
  for await (const chunk of stream as AsyncIterable<Buffer>) {
    chunks.push(chunk)
  }
  const csv = Buffer.concat(chunks).toString('utf8')
  expect(csv.split(/\r?\n/)[0]).toMatch(/^app_id,product_id,product_name,country_code,/)
  expect(csv).toContain('Remove Ads')
})

test('输入不合法时就地提示；队列已满时保留输入并倒计时', async ({ page, scenario }) => {
  await page.goto('/')
  const input = page.getByLabel('App Store 链接或 App ID')

  await input.fill('hello world')
  await page.getByRole('button', { name: '开始查询' }).click()
  await expect(page.getByText('请输入合法的 App Store URL 或数字 App ID')).toBeVisible()
  expect((await scenario.requests()).filter((request) => request.path === '/api/v1/tasks')).toHaveLength(0)

  await scenario.capacity(true)
  await input.fill(APP)
  await page.getByRole('button', { name: '开始查询' }).click()
  await expect(page.getByText('当前查询任务较多，请稍后重试')).toBeVisible()
  await expect(input).toHaveValue(APP)
  const button = page.getByRole('button', { name: /秒后可重试/ })
  await expect(button).toBeVisible()
  await expect(button).toBeDisabled()
  await expectNoPageOverflow(page)

  await expect(page.getByRole('button', { name: '开始查询' })).toBeEnabled({ timeout: 15_000 }) // 倒计时结束
  await scenario.capacity(false)
})

test('地区选择器：搜索、分组、全选与清空', async ({ page }) => {
  await page.goto('/')
  await page.getByText('自定义地区（0）').click()
  const count = page.locator('.selector__count') // 已选数量的实时提示
  await expect(count).toHaveText('已选 0 个地区')

  const control = await openSelect(page, '选择地区')
  await page.getByRole('option', { name: /澳大利亚/ }).waitFor()
  await expect(page.locator('.el-select-dropdown .el-select-group__title')).toHaveText(['亚太地区', '美洲', '欧洲']) // 按地区组分组

  await control.fill('日本')
  await expect(page.getByRole('option', { name: /日本/ })).toBeVisible()
  await expect(page.getByRole('option', { name: /澳大利亚/ })).toHaveCount(0)
  await page.getByRole('option', { name: /日本/ }).click()
  await expect(count).toHaveText('已选 1 个地区')
  // 点一下页面别处收起下拉：它盖着下面的“全选”“清空”
  await page.getByRole('heading', { name: '全球 App Store 内购价格查询' }).click()
  await expect(control).toHaveAttribute('aria-expanded', 'false')

  await page.getByRole('button', { name: '全选' }).click()
  await expect(count).toHaveText('已选 20 个地区')
  await page.getByRole('button', { name: '清空' }).click()
  await expect(count).toHaveText('已选 0 个地区')

  await page.getByText('全部已启用地区（20）').click()
  await expect(page.getByText('地区较多，查询可能耗时较长')).toBeVisible()
})

test('NFR-09：只用键盘完成查询', async ({ page }) => {
  await page.goto('/')
  // 等页面挂载完成再按键，否则第一次 Tab 落在还没渲染出来的页面上
  await expect(page.getByRole('link', { name: '跳到主要内容' })).toBeAttached()

  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: '跳到主要内容' })).toBeFocused()
  await page.keyboard.press('Enter')
  const input = page.getByLabel('App Store 链接或 App ID')
  for (let tries = 0; tries < 15 && !(await input.evaluate((element) => element === document.activeElement)); tries++) {
    await page.keyboard.press('Tab')
  }
  await expect(input).toBeFocused()
  await page.keyboard.type(APP)
  await page.keyboard.press('Enter') // 回车提交

  await expect(page).toHaveURL(/\/tasks\/task_e2e_\d+$/)
  await expect(page.getByText('3 / 6 个地区已完成')).toBeVisible()
})

test('任务列表与最近查询能回到任务', async ({ page, scenario }) => {
  const id = await scenario.createTask({ phase: 'unavailable' })
  await page.goto(`/tasks/${id}/results`) // 打开过一次，才会出现在最近查询里
  await expect(page.getByText('所选地区均未发现可用应用（已确认不可用）')).toBeVisible()

  await page.goto('/')
  const recent = page.getByRole('region', { name: '最近查询' })
  await expect(recent.getByText('Juno: New Origins')).toBeVisible()
  await expect(recent.getByText('成功')).toBeVisible()
  await recent.getByRole('link', { name: '查看' }).click()
  await expect(page).toHaveURL(new RegExp(`/tasks/${id}$`)) // 进入的是任务的进度页
  await page.getByRole('link', { name: '查看地区结果' }).click() // 没有可比的结果时也从这里进入结果页
  await expect(page.getByText('所选地区均未发现可用应用（已确认不可用）')).toBeVisible()

  await page.goto('/tasks')
  await expect(page.getByRole('heading', { name: '查询任务' })).toBeVisible()
  await expect(page.getByText('6475594930').first()).toBeVisible()
  await page.getByRole('link', { name: '查看' }).first().click()
  await expect(page).toHaveURL(/\/tasks\/[^/]+(\/results)?$/)
})
