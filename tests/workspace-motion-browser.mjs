import {chromium, expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';

const baseUrl = process.env.TRAVEL_TEST_URL || 'http://127.0.0.1:5186';
await mkdir('.qa', {recursive: true});
const browser = await chromium.launch({channel: 'msedge', headless: true});
try {
  const page = await browser.newPage({viewport: {width: 1600, height: 1000}});
  const errors = [];
  const requests = [];
  const session = {
    id: 'motion-preview', title: '青岛三日，沿着海岸慢慢走', run_id: null,
    messages: Array.from({length: 24}, (_, index) => ({
      id: 'message-'+index, role: index % 2 ? 'assistant' : 'user',
      text: index % 2 ? '把海风和老城留给这次旅程。你可以在路书里查看交通、每日安排与待确认事项。' : '想去青岛轻松玩几天，留些时间看看海。',
      created_at: '2026-12-02T08:00:00Z',
    })),
  };
  const reports = Array.from({length: 24}, (_, index) => ({
    id: 'report-session-'+index, title: '旅行路书 '+index, run_id: null,
    messages: [{id: 'report-'+index, role: 'assistant', kind: 'report',
      plan_id: 'plan-'+index, text: '青岛三日的海岸与老城漫游，交通和每日安排已整理。',
      created_at: `2026-12-02T08:${String(index).padStart(2,'0')}:00Z`}],
  }));
  await page.route('**/api/**', async route => {
    const request = route.request();
    requests.push(request.method()+' '+new URL(request.url()).pathname);
    const path = new URL(request.url()).pathname;
    assert.equal(request.method(), 'GET');
    let data;
    if (path === '/api/health') data = {model_configured: true};
    else if (path === '/api/tools') data = [
      {id: 'maps', name: '地图查询', status: 'connected', enabled: true,
        url: 'https://example.invalid/maps', capabilities: ['traffic', 'spots'],
        allowed_tools: ['search'], discovered: [], credential_env: ''},
      {id: 'weather', name: '天气查询', status: 'error', enabled: false,
        url: 'https://example.invalid/weather', capabilities: ['weather'],
        allowed_tools: [], discovered: [], credential_env: ''},
    ];
    else if (path === '/api/sessions') data = [session, ...reports.map((report,index)=>new URL(request.url()).searchParams.has('roadbooks') && index!==0
      ? {...report,messages:report.messages.map(message=>({...message,roadbook:{
        destination:index===23?'洛阳':'青岛',origin:'保定',departure:'2026-12-04',return_date:'2026-12-06',
        transport_mode:'rail',status:index===23?'estimated_draft':'verified',
      }}))} : report)];
    else if (path === '/api/sessions/'+session.id) data = session;
    else if (path === '/api/plans/plan-23') data = {id:'plan-23',markdown:'# 洛阳三日路书',simple_markdown:'# 洛阳简化行程'};
    else if (path === '/api/experiences') data = {records: [], journal: [], archived: []};
    else if (path === '/api/knowledge') data = {records: [], provinces: [], total: 0, custom_count: 0};
    else if (path === '/api/settings') data = {model_configured: true, model_name: '测试模型'};
    else throw new Error('Unexpected endpoint '+path);
    await route.fulfill({json: structuredClone(data)});
  });
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(baseUrl+'/', {waitUntil: 'networkidle'});
  await expect(page.getByRole('heading', {name: /把向往的远方.*变成出发的方向/})).toBeVisible();
  assert.equal(requests.length, 0);
  await page.goto(baseUrl+'/#workspace', {waitUntil: 'networkidle'});
  const nav = page.locator('.primary-sidebar nav');
  const composer = page.getByRole('textbox', {name: '向主智能体输入需求', exact: true});
  await expect(composer).toBeEnabled();
  await composer.fill('沿海走走，想轻松一点');
  await expect(page.getByRole('button', {name: '发送需求', exact: true})).toBeEnabled();
  await expect(page.locator('.message').last()).toHaveCSS('opacity', '1');
  const scroll = page.locator('.chat-scroll');
  await scroll.evaluate(element => { element.scrollTop = 0; });
  await expect(page.locator('.message').first()).toHaveCSS('opacity', '1');
  await page.screenshot({path: '.qa/workspace-motion-conversation.png'});

  await nav.getByRole('button', {name: '我的路书', exact: true}).click();
  const cards = page.locator('.roadbook-card');
  await expect(cards).toHaveCount(24);
  await expect(cards.first().getByRole('heading')).toHaveText('洛阳');
  await expect(cards.first()).toContainText('含待确认项');
  await expect(cards.first()).toContainText('2026.12.04 – 2026.12.06');
  await expect(cards.first()).toContainText('16:23');
  await page.getByLabel('路书排序').selectOption('earliest');
  await expect(cards.first().getByRole('heading')).toHaveText('旅行路书 0');
  await page.getByLabel('路书排序').selectOption('latest');
  const bookSearch = page.getByLabel('搜索路书',{exact:true});
  await bookSearch.fill('没有匹配的城市');
  await expect(page.getByRole('heading',{name:'没有找到路书',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'清除搜索',exact:true}).click();
  await bookSearch.fill('洛阳');
  await expect(cards).toHaveCount(1);
  await cards.first().getByRole('button',{name:'阅读路书：洛阳',exact:true}).click();
  await expect(page.getByRole('heading',{name:'洛阳三日路书',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'简化版',exact:true}).click();
  await expect(page.getByRole('heading',{name:'洛阳简化行程',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'返回工作空间',exact:true}).click();
  await cards.first().getByRole('button',{name:'路线式路书：洛阳',exact:true}).click();
  await expect(page.getByRole('group',{name:'路书版本'}).getByRole('button',{name:'路线式路书',exact:true})).toHaveAttribute('aria-pressed','true');
  await page.getByRole('button',{name:'返回工作空间',exact:true}).click();
  await bookSearch.fill('');
  await cards.last().scrollIntoViewIfNeeded();
  await expect(cards.last()).toHaveCSS('opacity', '1');
  await nav.getByRole('button', {name: '总览', exact: true}).click();
  await expect(page.locator('.dashboard-hero')).toHaveCSS('opacity', '1');
  await page.screenshot({path: '.qa/workspace-motion-overview.png'});

  await nav.getByRole('button', {name: '经验库', exact: true}).click();
  await expect(page.getByRole('region', {name: '经验库', exact:true})).toBeVisible();
  await nav.getByRole('button', {name: 'RAG 知识库', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'RAG 知识库', exact: true})).toBeVisible();
  await nav.getByRole('button', {name: 'MCP', exact: true}).click();
  await expect(page.locator('.library-tag[data-state="connected"]')).toContainText('已连接');
  await expect(page.locator('.library-tag[data-state="error"]')).toContainText('连接异常');
  await page.locator('.live-tool-grid > article').first().getByRole('button', {name: '编辑 / 授权'}).click();
  await expect(page.getByRole('heading', {name: '配置 MCP 服务'})).toBeVisible();
  await page.getByRole('button', {name: '关闭工具表单'}).click();
  await nav.getByRole('button', {name: '设置', exact: true}).click();
  await page.getByRole('switch', {name: /减少动态效果/}).check();
  assert.equal(await page.evaluate(() => document.documentElement.dataset.reduceMotion), 'true');
  await nav.getByRole('button', {name: '智能对话', exact: true}).click();
  await expect(composer).toHaveValue('沿海走走，想轻松一点');
  assert.equal(await page.locator('.workspace-visible').count(), 0);
  await expect(page.locator('.message').first()).toHaveCSS('opacity', '1');

  await page.setViewportSize({width: 390, height: 844});
  await expect(composer).toBeVisible();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.screenshot({path: '.qa/workspace-motion-mobile.png', fullPage: true});
  await page.locator('.live-mobile-nav').selectOption('dashboard');
  await expect(page.locator('.dashboard-hero')).toBeVisible();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.locator('.live-mobile-nav').selectOption('reports');
  await expect(cards.first()).toBeVisible();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.emulateMedia({reducedMotion: 'reduce'});
  assert.deepEqual(errors, []);
  console.log('Passed: homepage, conversations, scroll reveal, page transitions, saved draft, reduced motion, mobile navigation and layout.');
} finally {
  await browser.close();
}
