import {chromium, expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';

const baseUrl = process.env.TRAVEL_TEST_URL || 'http://127.0.0.1:8000';
const output = 'artifacts/implementation-1-7';
await mkdir(output, {recursive: true});
const browser = await chromium.launch({channel: 'msedge', headless: true});
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 1050}});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const date = new Date();
  date.setUTCDate(date.getUTCDate() + 3);
  const departure = date.toISOString().slice(0, 10);
  date.setUTCDate(date.getUTCDate() + 2);
  const returning = date.toISOString().slice(0, 10);
  const requirements = {origin: '保定', destination: '青岛', transport_mode: 'rail', departure, returning,
    people: 2, rooms: 1, budget_cents: 300000, budget_policy: 'reference', preferences: [], hard_constraints: [], version: 1};
  const session = {id: 'experience-ui', title: '经验与需求验收', run_id: null, requirements,
    intent_trace: {trip_intent: true, intent: 'trip_planning', planning_action: 'start',
      raw_text: '去青岛轻松玩，不要夜游', destination: {input: '青岛', normalized: '青岛'}, pace: 'relaxed',
      understanding: [{kind: 'explicit', topic: 'pace', basis: '轻松玩', reading: '想放松一点，不想太赶',
        effect: '每天少排景点、留出休息时间，少折返', confidence: 'high', applied: true, verified: true, source: 'rule'}],
      requirements: [{kind: 'preference', text: '不安排夜游', quote: '不要夜游'}]},
    requirements_draft: requirements, trip_card: {message_id: 'confirm'}, messages: [
      {id: 'report', role: 'assistant', text: '测试路书已生成。', kind: 'report', plan_id: 'sample'},
      {id: 'confirm', role: 'assistant', text: '请确认出行要求。', kind: 'confirm'}]};
  const correction = {activity_id: 'museum', from_location: '测试酒店', to_location: '测试博物馆',
    original_mode: 'walking', original_minutes: 80, selected_mode: 'transit', selected_minutes: 12,
    route_check: 'pass', semantic_check: 'warn', observation_evidence_id: 'route-observation'};
  const lesson = {id: 'schedule:rail:simulated:v1', revision: 1, version: 1, status: 'candidate', data_scope: 'simulated',
    title: '先倒排固定交通和预约边界', text: '先倒排最晚离开时间，再安排可调整活动。', validation: null,
    source_cases: [
      {id: 'case-a', run_id: 'run-fixture-a', created_at: new Date().toISOString(), repair_rounds: 0,
        origin: 'route_preflight', strategies: ['重排接驳'], preflight_corrections: [correction]},
      {id: 'case-b', run_id: 'run-fixture-b', created_at: new Date().toISOString(), repair_rounds: 2, strategies: ['调整活动顺序']} ]};
  let saved;
  const changed = {activity_id: 'walk', before: {title: '海边散步', start: `${returning}T09:15:00+08:00`, end: `${returning}T10:00:00+08:00`, location: '海边'},
    after: {title: '海边散步', start: `${returning}T08:00:00+08:00`, end: `${returning}T08:50:00+08:00`, location: '海边'}};
  const record = {id: 'sample', markdown: '# 测试路书\n\n行程安排。',
    validation: {status: 'unknown', semantic_review: {status: 'unknown'}},
    quality: {facts: {plan_version: 2, facts: []}, repair: {}, acceptance: [
      {id: 'budget', text: '全程预算 3000 元', level: 'hard', status: 'pass', findings: []},
      {id: 'walk', text: '步行不超过20分钟', level: 'hard', status: 'unknown', findings: []}],
      change_impact: {preserved_ids: ['day-one'], changed: [changed]},
      experience_hits: [{id: lesson.id, title: lesson.title, version: 1, match_reason: '本轮错误类型匹配'}]}};

  let experienceRequests = 0;
  let failExperienceRefresh = false;
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (path === '/api/experiences') {
      experienceRequests++;
      if (failExperienceRefresh) return route.fulfill({status: 409, json: {detail: '经验版本已更新'}});
    }
    let data;
    if (path === '/api/health') data = {model_configured: true};
    else if (path === '/api/tools') data = [];
    else if (path === '/api/sessions') data = [session];
    else if (path === '/api/sessions/'+session.id) data = session;
    else if (path.endsWith('/requirements')) {
      saved = request.postDataJSON().values;
      session.requirements = {...saved, version: 2};
      session.requirements_draft = session.requirements;
      session.trip_card = null;
      data = session;
    } else if (path === '/api/knowledge') data = {records: [], total: 0, provinces: [], custom_count: 0};
    else if (path === '/api/experiences') data = {records: [lesson], journal: [{
      id: 'journal-1', run_id: 'journal-1', outcome: 'resolved', attempts: [],
      rounds: [{plan_version: 1, action: '重排接驳', issues: [{code: 'TIME_OVERLAP', detail: '原方案活动重叠'}], changes: [], resolved: []}],
    }, {id: 'journal-preflight', run_id: 'journal-preflight', outcome: 'preflight_recorded', attempts: [], rounds: [],
      preflight_checks: [{verified: true, correction}, {verified: false, from_location: '另一站', to_location: '其他景点'}]}]};
    else if (path.endsWith('/validate')) {
      assert.equal(request.postDataJSON().expected_revision, lesson.revision);
      lesson.status = 'active';
      lesson.revision++;
      lesson.validation = {passed: true, distinct_cases: 2};
      data = {experience: lesson, validation: lesson.validation};
    } else if (path.endsWith('/disable')) {
      assert.equal(request.postDataJSON().expected_revision, lesson.revision);
      lesson.status = 'disabled';
      lesson.revision++;
      data = lesson;
    } else if (path === '/api/plans/sample') data = record;
    else throw new Error('Unexpected API '+path);
    return route.fulfill({json: structuredClone(data)});
  });
  await page.goto(baseUrl+'/#workspace', {waitUntil: 'domcontentloaded'});
  await expect(page.locator('.intent-trace-requirements')).toContainText('不安排夜游');
  await expect(page.locator('.intent-trace')).toContainText('每天少排景点、留出休息时间');
  await page.getByLabel('预算要求', {exact: true}).selectOption('strict');
  await page.getByLabel('必须遵守的要求', {exact: true}).pressSequentially('必去天坛；步行不超过20分钟');
  await page.getByRole('button', {name: '保存选择，稍后规划', exact: true}).click();
  await expect(page.locator('.trip-choice-card')).toHaveCount(0);
  assert.equal(saved.budget_policy, 'strict');
  assert.deepEqual(saved.hard_constraints, ['必去天坛', '步行不超过20分钟']);

  await page.getByRole('button', {name: '阅读详细路书', exact: true}).click();
  await page.locator('.report-quality > summary').click();
  await expect(page.getByRole('region', {name: '用户要求验收'})).toContainText('步行不超过20分钟');
  await page.getByText('查看具体变化', {exact: true}).click();
  await expect(page.getByRole('region', {name: '条件变化后的方案对比'})).toContainText('08:50');
  await page.screenshot({path: output+'/quality-desktop.png', fullPage: true});
  await page.getByRole('button', {name: '返回工作空间', exact: true}).click();

  const nav = page.locator('.primary-sidebar nav');
  await nav.getByRole('button', {name: 'RAG 知识库', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'RAG 知识库', exact: true})).toBeVisible();
  await expect(page.locator('.kb-filters')).toContainText('0 条资料');
  const library = page.getByRole('region', {name: '经验库', exact: true});
  await expect(library).toHaveCount(0);
  assert.equal(experienceRequests, 0);
  await nav.getByRole('button', {name: '经验库', exact: true}).click();
  await expect(page.getByRole('heading', {name: '经验库', exact: true})).toBeVisible();
  await expect(library).toContainText('待验证');
  const statusFilter = library.getByLabel('筛选经验状态');
  await statusFilter.selectOption('active');
  await expect(library.getByRole('heading', {name: lesson.title})).toHaveCount(0);
  await statusFilter.selectOption('');
  await library.getByRole('button', {name: '验证并启用', exact: true}).click();
  await expect(library).toContainText('已启用');
  await library.getByRole('button', {name: '停用此经验', exact: true}).click();
  await expect(library).toContainText('已停用');
  await library.getByRole('button', {name: '重新验证并启用', exact: true}).click();
  await expect(library).toContainText('已启用');
  await library.getByText('来源与验证记录（2 个案例）', {exact: true}).click();
  await expect(library).toContainText('重排接驳');
  await expect(library).toContainText('首版内完成');
  await expect(library).toContainText('原接驳：步行 80 分钟；实际采用：公共交通 12 分钟');
  await expect(library).toContainText('整单语义复核有提醒');
  const journal = page.getByRole('region', {name: '排错记录'});
  await journal.getByText('原问题已解决', {exact: false}).click();
  await expect(journal).toContainText('原方案活动重叠');
  await journal.getByText('前置路线候选与采用情况', {exact: false}).click();
  await expect(journal).toContainText('原接驳：步行 80 分钟');
  await expect(journal).toContainText('未确认采用并通过复核');
  await expect(library.getByRole('link', {name: '下载本地文档'})).toHaveAttribute('href', '/api/experiences/document');
  await page.screenshot({path: output+'/experience-desktop.png', fullPage: true});
  await page.setViewportSize({width: 390, height: 844});
  await expect(library).toBeVisible();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({path: output+'/experience-mobile.png', fullPage: true});

  failExperienceRefresh = true;
  await library.getByRole('button', {name: '刷新经验', exact: true}).click();
  await expect(library.getByRole('alert')).toHaveText('经验版本已更新');
  failExperienceRefresh = false;
  await library.getByRole('button', {name: '刷新经验', exact: true}).click();
  await expect(library.getByRole('alert')).toHaveCount(0);
  await expect(library).toContainText('已启用');
  assert.deepEqual(errors, []);
  console.log('Passed: requirement editing, strict budget, acceptance and impact, experience lifecycle, mobile layout, API errors.');
} finally {
  await browser.close();
}
