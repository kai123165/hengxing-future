import {chromium, expect} from '@playwright/test';
import assert from 'node:assert/strict';

const browser=await chromium.launch({channel:'msedge',headless:true});
try {
  const page=await browser.newPage({viewport:{width:1440,height:960}});
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  const sight=(id,name,point)=>({id,name,point,kind:'outdoor',time:'09:00—10:00'});
  const initial={destination:'苏州',days:[
    {index:1,date:'2026-12-03',stops:[]},
    {index:2,date:'2026-12-04',stops:[sight('a','拙政园',null),sight('b','平江路',[120.634556,31.313969]),sight('c','狮子林',null),sight('d','七里山塘景区',null)]},
    {index:3,date:'2026-12-05',stops:[sight('e','观前街',[120.625637,31.310624]),sight('f','怡园',null)]},
  ]};
  const resolved=structuredClone(initial);
  resolved.days[1].stops[0].point=[120.629,31.325];
  resolved.days[1].stops[2].point=[120.63,31.321];
  resolved.days[1].stops[3].point=[120.606,31.323];
  resolved.days[2].stops[1].point=[120.622,31.306];
  const record={id:'route-resolution',markdown:'# 原有详细内容',map_data:initial};
  const session={id:'route-resolution-session',title:'苏州路线补全',run_id:null,messages:[{id:'m',role:'assistant',kind:'report',text:'路书已生成。',plan_id:record.id}]};
  let finishResolve;
  let calls=0;
  let fail=false;
  await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path.endsWith('/route-map/resolve')) {
      calls++;
      if(fail)return route.fulfill({status:503,body:'地图服务暂时不可用'});
      finishResolve=()=>route.fulfill({json:{map_data:resolved,total:6,located:6,unresolved:[]}});
      return;
    }
    return route.fulfill({json:path==='/api/health'?{model_configured:true}:path==='/api/tools'?[]:path==='/api/sessions'?[session]:path.startsWith('/api/plans/')?record:session});
  });
  await page.route('https://tiles.openfreemap.org/**',route=>route.abort());
  await page.goto((process.env.TRAVEL_TEST_URL||'http://127.0.0.1:5186')+'/#workspace');
  const entry=page.locator('.report-entry-actions').getByRole('button',{name:'路线式路书',exact:true});
  await entry.click();
  await expect(page.locator('.route-book-location-status')).toContainText('正在补全行程地点');
  await expect(page.locator('.route-book-marker')).toHaveCount(2);
  await expect(page.locator('.route-book-order-line')).toHaveCount(0);
  await expect.poll(()=>typeof finishResolve).toBe('function');
  await finishResolve();
  await expect(page.locator('.route-book-marker')).toHaveCount(6);
  await expect(page.locator('.route-book-order-line')).toHaveCount(4);
  await expect(page.locator('.route-book-location-status')).toHaveCount(0);
  assert.equal(calls,1);
  assert.deepEqual(await page.locator('.route-book-order-line').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('stroke'))),['#17a254','#17a254','#17a254','#e59a20']);
  await page.getByRole('button',{name:'第2天',exact:true}).click();
  await expect(page.locator('.route-book-marker')).toHaveCount(4);
  await expect(page.locator('.route-book-order-line')).toHaveCount(3);
  await page.getByRole('button',{name:'第3天',exact:true}).click();
  await expect(page.locator('.route-book-marker')).toHaveCount(2);
  await expect(page.locator('.route-book-order-line')).toHaveCount(1);
  await page.getByRole('button',{name:'第1天',exact:true}).click();
  await expect(page.locator('.route-book-notice').last()).toContainText('当天暂无目的地');
  await page.getByRole('button',{name:'返回工作空间',exact:true}).click();
  fail=true;
  await entry.click();
  await expect(page.locator('.route-book-location-status')).toContainText('已定位 2/6');
  await expect(page.locator('.route-book-marker')).toHaveCount(2);
  fail=false;finishResolve=null;
  await page.getByRole('button',{name:'重新定位',exact:true}).click();
  await expect.poll(()=>typeof finishResolve).toBe('function');
  await finishResolve();
  await expect(page.locator('.route-book-order-line')).toHaveCount(4);
  assert.deepEqual(errors,[]);
  console.log('PASS: missing coordinates automatically resolve into six markers and four day-colored segments; loading, retry, and transit-only days.');
} finally { await browser.close(); }
