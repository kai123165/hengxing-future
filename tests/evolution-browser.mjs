import {chromium, expect} from '@playwright/test';
import assert from 'node:assert/strict';

const baseUrl = process.env.TRAVEL_TEST_URL || 'http://127.0.0.1:8138';
const browser = await chromium.launch({channel: 'msedge', headless: true});
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 1050}});
  const errors = [];
  const legacyRequests = [];
  const session = {id: 'history-session', title: '历史记录检查', messages: [], run_id: null};
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.startsWith('/api/evolution')) legacyRequests.push(path);
    if (path === '/api/health') return route.fulfill({json: {model_configured: true}});
    if (path === '/api/experiences') return route.fulfill({json: {
      records: [], journal: [],
      archived: [{id: 'candidate', version: 2, title: '先倒排固定交通',
        hypothesis: '按交通边界安排活动，减少重复修复。',
        observations: ['候选在固定预约场景仍有冲突']}],
    }});
    if (path === '/api/tools') return route.fulfill({json: []});
    if (path === '/api/sessions') return route.fulfill({json: [session]});
    if (path === '/api/sessions/history-session') return route.fulfill({json: session});
    return route.fulfill({status: 404, json: {}});
  });

  await page.goto(baseUrl+'/#workspace/evolution', {waitUntil: 'domcontentloaded'});
  const archive = page.getByRole('region', {name: '历史策略排错记录'});
  await archive.getByText('先倒排固定交通 · v2', {exact: true}).click();
  await expect(archive.getByText('候选在固定预约场景仍有冲突')).toBeVisible();
  await expect(page.getByRole('button', {name: '打开策略进化'})).toHaveCount(0);
  assert.deepEqual(legacyRequests, []);
  assert.deepEqual(errors, []);
  console.log('Passed: old route opens repair experience and retains read-only candidate history.');
} finally {
  await browser.close();
}

