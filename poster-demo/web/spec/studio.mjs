import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { createServer as vite } from 'vite'
import { chromium } from 'playwright-core'

// Use the real local read-only catalogue and a disposable Java API stand-in.
// No image generation, account credentials or writes to the actual mall.
test('studio, sample selection, mall tasks and strategy publishing', async t => {
  const requests = [], errors = []
  const task = { id:'a'.repeat(32), scene:'promotion.cover', strategy_version:1, status:'SUCCEEDED', stage:'已完成' }
  const policy = {scene:'promotion.cover', version:1, activeVersion:1, revision:3, prompts:{cover_skill:'原有规则'}}
  const api = createServer(async (req,res) => {
    let body = ''
    for await (const chunk of req) body += chunk
    const input = body ? JSON.parse(body) : null
    requests.push({ path:req.url, headers:req.headers, input })
    if (req.url.endsWith('/cover')) return res.writeHead(204).end()
    if (req.url.endsWith('/scenes/common')) {
      res.writeHead(200, {'Content-Type':'application/json'})
      return res.end(JSON.stringify({code:20000,data:{...policy,scene:'common',prompts:{ip_requirement:'人物清晰露脸',image_cover:'首图'}}}))
    }
    if (req.method === 'PUT') Object.assign(policy, {activeVersion:input.version, revision:4})
    if (req.url.endsWith('/strategies')) Object.assign(policy, {version:2, prompts:input.changes})
    res.writeHead(200, {'Content-Type':'application/json'})
    res.end(JSON.stringify({code:20000, data:req.url.startsWith('/admin/') ? policy : req.method === 'POST' ? task : [task]}))
  })
  await new Promise(resolve => api.listen(0,'127.0.0.1',resolve))
  t.after(() => api.close())
  process.env.POSTER_MALL_URL = 'http://127.0.0.1:' + api.address().port
  const server = await vite({server:{port:5197,strictPort:false},logLevel:'error'})
  await server.listen()
  t.after(() => server.close())
  const url = server.resolvedUrls.local[0]
  const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'msedge'})
  t.after(() => browser.close())
  const page = await browser.newPage()
  page.setDefaultTimeout(18000)
  page.on('pageerror', e => errors.push(e.message))
  page.on('dialog', d => d.accept())
  await page.context().addCookies([{name:'mall', value:'demo-only',url}])
  await page.route(/\/(tasks|projects|ips|dev\/eval\/runs)(\/|\?|$)/, route => {
    if (route.request().method() === 'GET' || route.request().url().includes('/portal/poster/')) return route.continue()
    errors.push(route.request().url())
    return route.abort()
  })
  await page.goto(url+'?shop=market')
  await page.fill('#preference','保留我的草稿')
  await page.click('#evalLink')
  await page.waitForSelector('.examples button')
  assert.equal(await page.locator('.examples button').count(),12)
  await page.locator('.filters button').last().click()
  assert.equal(await page.locator('.examples button').count(),3)
  await page.getByRole('button',{name:'策略管理'}).click()
  await page.waitForSelector('.strategy textarea')
  await page.fill('.strategy textarea','新的规则')
  await page.getByText('保存为新版本').click()
  await page.getByText('设为生效版本').click()
  await page.getByText('已切换生效版本。').waitFor()
  assert.deepEqual(requests.find(r=>r.path.endsWith('/active')).input,{version:2,revision:3})
  await page.getByRole('button',{name:'通用规则'}).click()
  await page.getByLabel('IP 出镜要求',{exact:true}).waitFor()
  assert.equal(await page.inputValue('.strategy textarea'),'人物清晰露脸')
  assert.equal(await page.locator('.strategy select option').count(),2)
  await page.getByText('返回工作台').click()
  assert.equal(await page.inputValue('#preference'),'保留我的草稿')
  assert.equal(await page.locator('#mallEnabled').count(),0)
  await page.click('#mallSubmit')
  await page.getByText(/模拟模式只记录提示词/).waitFor()
  const submitted = requests.find(r=>r.path==='/portal/poster/tasks')
  assert.equal(submitted.input.output,'cover')
  assert.equal(submitted.input.preference,'保留我的草稿')
  assert.ok(submitted.headers['idempotency-key'])
  assert.equal(submitted.headers.cookie,'mall=demo-only')
  assert.equal(submitted.headers['x-poster-token'],undefined)
  await page.keyboard.press('Escape')
  await page.goto(url+'?shop=market&example=SH1')
  await page.waitForSelector('#slots input')
  assert.equal(await page.inputValue('#slots input'),'春节')
  assert.equal(await page.locator('#choices input:checked').count(),4)

  // Intercept every direct job request. The test never calls a model.
  let submissions = 0, polls = 0
  const pending = {id:'b'.repeat(32),kind:'create',status:'RUNNING',stage:'第 1 页 · 生图',completed:8,updated_at:'2026-12-20 11:32:00'}
  await page.route(/\/tasks(\/|\?|$)/, async route => {
    const request = route.request()
    if (request.method() === 'POST') {
      submissions++
      return route.fulfill({status:202,json:pending})
    }
    if (request.url().endsWith(pending.id)) {
      polls++
      return route.fulfill({status:503,json:{detail:'offline'}})
    }
    return route.fulfill({json:[pending]})
  })
  await page.locator('#outputs button').first().click()
  await page.evaluate(() => {
    const generate = document.getElementById('generate')
    generate.click()
    generate.click()
  })
  await page.locator('#working [data-background]').waitFor()
  assert.equal(await page.textContent('#taskStage'),pending.stage)
  assert.equal(await page.isVisible('#generate'),false)
  await page.click('#working [data-background]')
  await page.waitForSelector('#generate')
  await page.fill('#preference','后台生成时可继续填写')
  await page.click('#tabs [data-open="recent"]')
  await page.locator('#taskList button').click()
  await page.waitForFunction(() => document.getElementById('status').textContent.includes('暂时无法读取进度'))
  assert.equal(await page.isVisible('#generate'),true)
  assert.equal(await page.isEditable('#preference'),true)
  assert.equal(submissions,1)
  assert.equal(polls,1)
  // Failed checks keep the draft open. No IP data goes to the live service.
  const profile = {id:'demo',name:'小熊',description:'测试',kind:'人物',revision:1,main_id:'a',verified:true,
    photos:['a','b'].map(id => ({id,note:''}))}
  let update
  await page.route('**/mode',async route => {
    const res = await route.fetch()
    await route.fulfill({json:{...await res.json(),ip_vision:true}})
  })
  await page.route(/\/ips(\/|$)/,route => {
    if (route.request().method()==='PUT') {
      update=route.request().postDataJSON()
      return route.fulfill({status:422,json:{detail:'未保存，请移除或替换未通过的照片。第 2 张：没有宠物'}})
    }
    if (route.request().url().includes('/photos/')) return route.fulfill({status:204})
    return route.fulfill({json:[profile]})
  })
  await page.goto(url+'?shop=market')
  await page.waitForSelector('#ipChoice option[value="demo"]',{state:'attached'})
  await page.selectOption('#ipChoice','demo')
  await page.locator('[data-open="library"]:visible').first().click()
  assert.equal(await page.locator('#photos small').first().textContent(),'第 1 张 · 校验通过')
  await page.fill('#ipIntro','主讲人')
  await page.selectOption('#ipKind','宠物')
  assert.equal(await page.locator('#photos small').last().textContent(),'第 2 张 · 保存前校验')
  await page.click('#ipSave')
  await page.getByText(/未保存.*第 2 张：没有宠物/).waitFor()
  assert.equal(await page.inputValue('#ipIntro'),'主讲人')
  assert.equal(await page.isEnabled('#ipSave'),true)
  assert.equal(update.kind,'宠物')
  assert.deepEqual(update.keep,['a','b'])
  assert.equal('analyze_new' in update,false)
  assert.deepEqual(update.uploads,[])
  assert.deepEqual(errors,[])
})
