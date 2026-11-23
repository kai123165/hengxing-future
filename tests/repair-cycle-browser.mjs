import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1100}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 const cycle={plan_version:2,requirement_version:1,action:'提前接驳，缩短未预约的停留',problems:['到站接驳和进站候车间缺少20分钟缓冲。'],changes:['「取行李」从 15:00—15:30 调整为 14:30—15:00'],remaining:[],resolved:1,introduced:0,remaining_count:0,unknown_count:3,total_cents:131000,budget_cents:340000,status:'unknown',budget_verified:false};
 const run={id:'repair-test',status:'completed',created_at:new Date().toISOString(),events:[{event_id:'one',sequence:1,event_type:'repair.cycle_checked',node:'validator',status:'failed',repair_record:{...cycle,plan_version:1,status:'fail',resolved:0,remaining_count:1,remaining:['接驳缓冲仍不足，继续自动调整。']}},{event_id:'two',sequence:2,event_type:'repair.cycle_checked',node:'validator',status:'success',repair_record:cycle}],requirements:{},plans:[]};
 const session={id:'repair-session',title:'修复记录验证',run_id:run.id,messages:[]};
 await page.route('**/api/**',route=>{const p=new URL(route.request().url()).pathname;return route.fulfill({json:p==='/api/health'?{model_configured:true}:p==='/api/tools'?[]:p==='/api/sessions'?[session]:p.startsWith('/api/runs/')?run:session})});
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 await page.locator('.primary-sidebar nav').getByRole('button',{name:'智能体协同',exact:true}).click();
 const timeline=page.getByRole('region',{name:'方案修复记录',exact:true});await expect(timeline).toBeVisible();
 await expect(timeline).toContainText('2 次复核');await expect(timeline).toContainText('仍有待核实项');await expect(timeline).toContainText('14:30—15:00');
 await expect(timeline.locator('details').last()).toHaveAttribute('open','');
 await timeline.locator('summary').first().click();await expect(timeline).toContainText('继续自动调整');
 await page.screenshot({path:'.qa/repair-cycle-desktop.png',fullPage:true});
 for(const width of [900,390]){await page.setViewportSize({width,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
 await timeline.screenshot({path:'.qa/repair-cycle-mobile.png'});
 await page.reload();await page.locator('.live-mobile-nav').selectOption('agents');await expect(timeline).toBeVisible();
 run.events=[];await page.reload();await page.locator('.live-mobile-nav').selectOption('agents');await expect(timeline).toHaveCount(0);
 assert.deepEqual(errors,[]);console.log('Repair history, actual changes, unknown-price wording, expand/collapse, reload, legacy runs and desktop/mobile layout passed.');
}finally{await browser.close()}
