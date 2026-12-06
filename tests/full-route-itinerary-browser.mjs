import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';

const browser=await chromium.launch({channel:'msedge',headless:true});
try {
  const page=await browser.newPage({viewport:{width:1560,height:1000}});
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  const stop=(id,name,title,kind,point,extra={})=>({id,name,title,display_title:title,kind,point,time:'12:14—12:59',...extra});
  const hotel=[112.433144,34.685864],cave=[112.482,34.55],station=[112.466,34.6],oldtown=[112.49,34.68];
  const data={destination:'洛阳',view_kind:'full_itinerary',days:[
    {index:1,date:'2026-12-04',theme:'抵达洛阳，游览龙门',travel_context:[{id:'rail','kind':'rail',title:'G3931 · 保定东 → 洛阳龙门',time:'08:44—11:52'}],stops:[
      stop('arrival','洛阳龙门站','洛阳龙门站出站','transit',station,{place_kind:'station',event_kind:'arrival',time:'11:52 到达'}),
      stop('lunch','四海宾馆','酒店附近午餐','lunch',hotel,{place_kind:'hotel',location_scope:'area',related_actions:[{id:'bag',title:'寄存行李',time:'12:59—13:10'}]}),
      stop('visit','龙门石窟','龙门石窟游览','outdoor',cave),
      stop('dinner','龙门石窟','景区附近晚餐','dinner',cave,{location_scope:'area'}),
      stop('return','四海宾馆','返回四海宾馆休息','lodging',hotel,{time:'19:56—20:26'}),
    ]},
    {index:2,date:'2026-12-05',theme:'古城漫步',stops:[
      stop('start','四海宾馆','从酒店出发','lodging',hotel,{event_kind:'day_start'}),
      stop('oldtown','洛邑古城','洛邑古城游览','outdoor',oldtown),
      stop('back','四海宾馆','返回四海宾馆休息','lodging',hotel),
    ]},
  ]};
  const record={id:'full-itinerary',map_data:data,route_map_data:data,markdown:'# 原有完整路书\n\n行程正文',simple_markdown:'# 原有简化路书'};
  const session={id:'full-route-session',title:'洛阳全程路线',run_id:null,messages:[{id:'m',role:'assistant',kind:'report',text:'洛阳路书已生成。',plan_id:record.id}]};
  await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    const json=path.endsWith('/route-map/resolve')?{map_data:data,total:8,located:8}:path==='/api/health'?{model_configured:true}:path==='/api/tools'?[]:path==='/api/sessions'?[session]:path.startsWith('/api/plans/')?record:session;
    return route.fulfill({json});
  });
  await page.route('https://tiles.openfreemap.org/**',route=>route.abort());
  await page.goto((process.env.TRAVEL_TEST_URL||'http://127.0.0.1:5186')+'/#workspace');
  await page.locator('.report-entry-actions').getByRole('button',{name:'路线式路书',exact:true}).click();
  await expect(page.locator('.route-book-count')).toHaveText('2天 · 8项安排');
  await expect(page.locator('.route-book-marker')).toHaveCount(4);
  await expect(page.locator('.route-book-order-line')).toHaveCount(5);
  await expect(page.locator('.route-book-travel-context')).toContainText('G3931');
  await expect(page.locator('.route-book-related-action')).toContainText('寄存行李');
  await expect(page.locator('.route-book-stop-button')).toHaveCount(5);
  await page.getByRole('button',{name:'第1天',exact:true}).click();
  await expect(page.locator('.route-book-marker')).toHaveCount(3);
  await expect(page.locator('.route-book-order-line')).toHaveCount(3);
  const hotelMarker=page.locator('.route-book-marker').filter({hasText:'四海宾馆'});
  await expect(hotelMarker.locator('b')).toHaveText('2/5');
  await hotelMarker.click();
  await expect(page.locator('.route-book-stop-button.active')).toContainText('酒店附近午餐');
  await hotelMarker.click();
  await expect(page.locator('.route-book-stop-button.active')).toContainText('返回四海宾馆休息');
  await expect(hotelMarker.locator('b')).toHaveText('5');
  await expect(page.locator('.route-book-marker.is-selected')).toHaveCount(1);
  await page.locator('.route-book-stop-button').filter({hasText:'景区附近晚餐'}).click();
  await expect(page.locator('.route-book-marker.is-selected')).toContainText('龙门石窟');
  await expect(page.locator('.route-book-marker.is-selected b')).toHaveText('4');
  await expect(page.locator('.route-book-marker')).toHaveCount(3);
  await page.getByRole('button',{name:'第2天',exact:true}).click();
  await expect(page.locator('.route-book-marker')).toHaveCount(2);
  await expect(page.locator('.route-book-order-line')).toHaveCount(2);
  await expect(page.locator('.route-book-itinerary')).toContainText('从酒店出发');
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.locator('.live-reader').evaluate(node=>node.scrollWidth<=node.clientWidth));
  await page.getByRole('button',{name:'完整版',exact:true}).click();
  await expect(page.locator('.live-document')).toContainText('原有完整路书');
  await page.getByRole('button',{name:'简化版',exact:true}).click();
  await expect(page.locator('.live-document')).toContainText('原有简化路书');
  assert.deepEqual(errors,[]);
  console.log('PASS: complete station/hotel/meal/sight/return sequence, grouped repeat visits, map/list cycling, day origins and preserved report views.');
} finally {await browser.close();}
