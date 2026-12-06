import {chromium, expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';

const output = process.env.TRAVEL_TEST_SCREENSHOTS_DIR || 'artifacts';
await mkdir(output, {recursive: true});
const browser = await chromium.launch({channel: 'msedge', headless: true});
const errors = [];
try {
  const page = await browser.newPage({viewport: {width: 1560, height: 1000}});
  if (process.env.TRAVEL_TEST_NO_WEBGL) await page.addInitScript(() => {
    const getContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(type, ...args) {
      return type.includes('webgl') ? null : getContext.call(this, type, ...args);
    };
  });
  page.on('pageerror', error => errors.push(error.stack));
  const stop = (id, name, point, kind = 'outdoor') => ({id, name, point, kind, time: '09:30—11:00', travel_mode: 'walking', transfer_minutes: 15, note: '沿途慢慢走，留些时间看看风景。'});
  const map = {destination: '厦门', days: [
    {index: 1, date: '2026-12-05', theme: '鼓浪屿 · 海岛漫步', stops: [
      stop('a', '日光岩', [118.0672,24.4448]), stop('missing', '海边小店', null),
      stop('b', '菽庄花园', [118.0712,24.4415]), stop('c', '皓月园', [118.077,24.4467]),
      stop('meal', '午餐', [118.07,24.44], 'lunch'),
    ]},
    {index: 2, date: '2026-12-06', theme: '环岛路 · 山海之间', stops: [
      stop('d', '厦门大学', [118.105,24.4375]), stop('e', '曾厝垵', [118.1374,24.4265]),
    ]},
    {index: 3, date: '2026-12-07', theme: '城市漫游 · 慢慢返程', stops: [
      stop('f', '待确认的展览', null, 'indoor'), stop('train', '厦门站', [118.11,24.46], 'transit'),
    ]},
  ]};
  const record = {id: 'route-ui', markdown: '# 完整版旅行路书\n\n## 预算明细\n\n原有详细内容', simple_markdown: '# 简化版旅行路书\n\n每日要点', map_data: map};
  const session = {id: 'route-session', title: '厦门三日旅行', run_id: null, messages: [{id: 'm', role: 'assistant', kind: 'report', text: '完整版、简化版和行程地图已生成。', plan_id: record.id}]};
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const json = path === '/api/health' ? {model_configured: true} : path === '/api/tools' ? [] : path === '/api/sessions' ? [session] : path.startsWith('/api/plans/') ? record : session;
    return route.fulfill({json});
  });
  if (!process.env.TRAVEL_TEST_LIVE_TILES) {
    await page.route('https://tiles.openfreemap.org/**', route => route.abort());
    await page.route('https://basemaps.cartocdn.com/**', route => route.abort());
  }
  await page.goto((process.env.TRAVEL_TEST_URL || 'http://127.0.0.1:5173') + '/#workspace', {waitUntil: 'domcontentloaded'});
  const routeEntry = page.locator('.report-entry-actions').getByRole('button', {name: '路线式路书', exact: true});
  const detailEntry = page.getByRole('button', {name: '阅读详细路书', exact: true});
  const routeBox = await routeEntry.boundingBox(), detailBox = await detailEntry.boundingBox();
  assert.ok(routeBox.x < detailBox.x, 'route entry is left of detailed roadbook');
  await routeEntry.click();
  await expect(page.locator('.route-book')).toBeVisible();
  await expect(page.locator('.route-book-marker')).toHaveCount(7);
  await expect(page.locator('.route-book-count')).toHaveText('3天 · 9项安排');
  await expect(page.locator('.route-book-order-line')).toHaveCount(3);
  const mapBox = await page.locator('.route-book-map-panel').boundingBox();
  const listBox = await page.locator('.route-book-itinerary').boundingBox();
  assert.ok(mapBox.height > 500 && mapBox.x < listBox.x && mapBox.width > listBox.width);
  if (process.env.TRAVEL_TEST_NO_WEBGL) await expect(page.locator('.route-book-map')).toHaveAttribute('data-basemap', 'raster');
  else assert.ok(await page.locator('.route-book-vector-layer').evaluate(node => node.clientHeight > 500 && node.clientWidth > 500));
  assert.ok(await page.locator('.route-book-direction').count() > 0);
  assert.deepEqual(await page.locator('.route-book-order-line').evaluateAll(nodes => nodes.map(n => n.getAttribute('stroke'))), ['#0788f5','#0788f5','#17a254']);
  await page.locator('.route-book-stop-button').filter({hasText: '菽庄花园'}).click();
  await expect(page.locator('.route-book-marker.is-selected')).toHaveAttribute('title', '第1天 第3项 菽庄花园');
  const navigation = new URL(await page.getByRole('link', {name: '打开导航', exact: true}).getAttribute('href'));
  assert.equal(navigation.searchParams.get('to'), '118.0712,24.4415');
  await page.locator('.route-book-marker[title="第2天 第2项 曾厝垵"]').click();
  await expect(page.locator('.route-book-stop-button.active')).toContainText('曾厝垵');
  await page.getByRole('button', {name: '第2天', exact: true}).click();
  await expect(page.locator('.route-book-marker')).toHaveCount(2);
  await expect(page.locator('.route-book-order-line')).toHaveAttribute('stroke', '#17a254');
  await page.getByRole('button', {name: '第3天', exact: true}).click();
  await expect(page.locator('.route-book-marker')).toHaveCount(1);
  await expect(page.locator('.route-book-stop-button')).toHaveCount(2);
  await page.locator('.route-book-stop-button').filter({hasText: '待确认的展览'}).click();
  await expect(page.getByRole('link', {name: '打开导航', exact: true})).toHaveCount(0);
  await page.getByRole('button', {name: '全部行程', exact: true}).click();
  await expect(page.locator('.route-book-marker')).toHaveCount(7);
  await page.getByRole('button', {name: '查看全程', exact: true}).click();
  await page.locator('.leaflet-control-zoom-in').click();
  if (process.env.TRAVEL_TEST_LIVE_TILES) {
    await expect(page.locator('.route-book-map')).toHaveAttribute('data-basemap-ready', 'true', {timeout: 30000});
  } else {
    await expect(page.locator('.route-book-map-warning')).toBeVisible();
  }
  await page.locator('.live-reader').screenshot({path: join(output, 'route-book-desktop.png')});
  await page.getByRole('button', {name: '完整版', exact: true}).click();
  await expect(page.locator('.live-document')).toContainText('原有详细内容');
  await expect(page.getByRole('button', {name: 'Markdown', exact: true})).toBeVisible();
  await page.getByRole('button', {name: '简化版', exact: true}).click();
  await expect(page.locator('.live-document')).toContainText('每日要点');
  await page.getByRole('button', {name: '行程地图', exact: true}).click();
  await expect(page.locator('.trip-map')).toBeVisible();
  await page.getByRole('group', {name: '路书版本'}).getByRole('button', {name: '路线式路书', exact: true}).click();
  await page.emulateMedia({reducedMotion: 'reduce'});
  await expect(page.locator('.route-book-marker')).toHaveCount(7);
  assert.equal(await page.locator('.route-book-order-line').first().evaluate(n => getComputedStyle(n).animationName), 'none');
  await page.setViewportSize({width: 390, height: 844});
  await expect(page.locator('.route-book-map')).toBeVisible();
  const mobileMap = await page.locator('.route-book-map-panel').boundingBox();
  const mobileList = await page.locator('.route-book-itinerary').boundingBox();
  assert.ok(mobileMap.height >= 300 && mobileList.y >= mobileMap.y + mobileMap.height - 2);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.ok(await page.locator('.live-reader').evaluate(n => n.scrollWidth <= n.clientWidth));
  await page.locator('.live-reader').screenshot({path: join(output, 'route-book-mobile.png')});
  await page.getByRole('button', {name: '返回工作空间', exact: true}).click();
  record.map_data = null;
  await routeEntry.click();
  await expect(page.locator('.route-book')).toContainText('这份旧路书暂无路线数据');
  assert.deepEqual(errors, []);
  console.log('PASS: route entry, map/list linkage, day colors and filters, missing coordinates, tile failure, mobile, reduced motion, and all existing roadbook views.');
} catch (error) {
  console.error('Route book page errors:', errors);
  throw error;
} finally {
  await browser.close();
}
