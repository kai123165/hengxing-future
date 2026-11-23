import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
const page=await browser.newPage({viewport:{width:1500,height:1000}});const errors=[];
page.on('pageerror',e=>errors.push(e.message));
try{
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 await page.getByRole('button',{name:'新建对话',exact:true}).click();
 await page.getByRole('button',{name:'选择出行安排',exact:true}).click();
 const card=page.getByRole('region',{name:'行程选择卡',exact:true});await card.waitFor();
 await card.getByRole('group',{name:'全程总预算',exact:true}).getByRole('button',{name:'¥8,000',exact:true}).click();
 const started=page.waitForResponse(r=>r.url().endsWith('/runs')&&r.request().method()==='POST');
 await card.getByRole('button',{name:'确认选择，开始规划',exact:true}).click();
 const response=await started;assert.equal(response.status(),200);const initial=await response.json();
 assert.equal(initial.requirements.rooms,2);assert.equal(initial.requirements.people,2);assert.equal(initial.requirements.budget_cents,800000);
 console.log('Started real UI run',initial.id);
 let run;
 for(let i=0;i<360;i++){
  const result=await page.request.get('http://127.0.0.1:8000/api/runs/'+initial.id);run=await result.json();
  if(['completed','waiting_user','failed','cancelled'].includes(run.status))break;
  await page.waitForTimeout(1000);
 }
 assert.ok(['completed','waiting_user'].includes(run.status),JSON.stringify(run.failure||{status:run.status}));
 assert.ok(run.events.some(e=>e.event_type==='tool.finished'&&e.node==='hotel'));
 assert.ok(!run.events.some(e=>e.node==='traffic'&&e.tool==='maps_weather'));
 assert.ok(run.events.some(e=>e.event_type==='validation.completed'));
 if(run.status==='completed'){
  await page.getByRole('dialog',{name:'实时编排指挥中心'}).waitFor({state:'detached',timeout:8000});
  await page.getByRole('button',{name:'阅读详细路书',exact:true}).last().click();
  await page.locator('.live-document').waitFor();
  assert.match(await page.locator('.live-document').innerText(),/预算明细/);
  assert.ok(!/RuntimeError|validation error/.test(await page.locator('.live-document').innerText()));
  const detail=await page.locator('.live-document').innerText();
  assert.ok(detail.length>5000,'report should be a detailed travel guide');
  assert.ok(await page.locator('.live-document table').count()>=8,'report tables');
  assert.equal(await page.locator('.live-document h2').filter({hasText:/^Day /}).count(),3);
  assert.equal(await page.locator('.inline-execution').count(),0);
  const report=run.plans.find(p=>p.markdown);
  const journeys=report.plan.rail_journeys||[];
  assert.ok(journeys.length>0,'real 12306 train evidence should reach the report');
  assert.deepEqual([...new Set(journeys.map(j=>j.direction))].sort(),['outbound','return']);
  for(const j of journeys.filter(j=>j.recommended))for(const segment of j.segments){
   assert.ok(detail.includes(segment.train_code));
   const activity=report.plan.activities.find(a=>a.rail_segment_id===segment.id);
   assert.ok(activity,'train must appear in the daily schedule');
   assert.equal(Date.parse(activity.start),Date.parse(segment.departure));
   assert.equal(Date.parse(activity.end),Date.parse(segment.arrival));
  }
  assert.ok(await page.locator('.callout-warning').count()>0);
  assert.ok(await page.locator('.callout-rail').count()>0);
  assert.ok(await page.locator('.callout-tip').count()>0);
  assert.ok(await page.locator('.rail-table').count()>=2);
  await page.locator('.callout-rail').first().scrollIntoViewIfNeeded();
  await page.screenshot({path:'.qa/detailed-railway-report.png'});
  await page.locator('.live-document h1').scrollIntoViewIfNeeded();
  await page.screenshot({path:'.qa/full-trip-ui-report.png'});
  await page.emulateMedia({media:'print'});await page.screenshot({path:'.qa/detailed-report-print-layout.png'});await page.emulateMedia({media:'screen'});
  console.log('REPORT DETAIL:',detail.length,'characters,',await page.locator('.live-document table').count(),'tables');
  console.log('PASS: real card → all external queries → independent validation/repair → report reader; product state',run.plans[0].status);
 }else{
  await page.getByRole('heading',{name:'需要与你协商',exact:true}).waitFor({timeout:8000});
  console.log('PASS: real card → external queries → independent validation → explicit constraint negotiation.');
 }
 assert.deepEqual(errors,[]);
}finally{await browser.close();}
