import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 const record={id:'quality-ui',status:'estimated_draft',markdown:'# 合成路书核对测试\n\n固定交通与每日安排来自同一版本。',validation:{status:'unknown'},quality:{computation:{benefits:{overlaps_before:2,overlaps_after:0,known_savings_cents:5000,quantity_corrections:[{id:'hotel',before:1,after:4}]}},facts:{plan_version:2,facts:[{id:'req:people'},{id:'req:rooms'}]},repair:{resolved:1,changes:[{field:'summary',action:'reconcile_facts'},{field:'activities',action:'repack_windows'}]}}};
 const s={id:'quality-session',title:'路书核对测试',run_id:null,messages:[{id:'m',role:'assistant',kind:'report',text:'路书已生成。含估算或未知项，请复核后出行。比预算高 ¥100.00。',plan_id:'quality-ui'}]};
 await page.route('**/api/**',route=>{const p=new URL(route.request().url()).pathname;const v=p==='/api/health'?{model_configured:true}:p==='/api/tools'?[]:p==='/api/sessions'?[s]:p.startsWith('/api/plans/')?record:s;return route.fulfill({json:v})});
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});await expect(page.locator('.messages-container')).not.toContainText('请复核后出行');await expect(page.locator('.messages-container')).toContainText('比预算高 ¥100.00');await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
 await expect(page.locator('.reader-header')).toContainText('旅行路书');await expect(page.locator('.reader-header')).not.toContainText('待核实');const details=page.locator('.report-quality');await expect(details).toBeVisible();assert.equal(await details.getAttribute('open'),null);
 await details.locator('summary').click();await expect(details).toContainText('方案 v2');await expect(details).toContainText('行程摘要');await expect(details).toContainText('活动安排');
 await expect(details).toContainText('活动重叠 2 → 0 处');await expect(details).toContainText('已列费用节省 ¥50.00');await expect(details).toContainText('更正 1 项计费数量');
 const event=page.waitForEvent('download');await page.getByRole('button',{name:'Markdown',exact:true}).click();assert.ok((await event).suggestedFilename().endsWith('.md'));
 await page.emulateMedia({media:'print'});assert.equal(await details.evaluate(el=>getComputedStyle(el).display),'none');await page.emulateMedia({media:'screen'});
 await page.screenshot({path:'.qa/report-quality-ui.png'});
 await page.getByRole('button',{name:'返回工作空间',exact:true}).click();record.quality=null;await expect(page.locator('.messages-container')).not.toContainText('请复核后出行');await expect(page.locator('.messages-container')).toContainText('比预算高 ¥100.00');await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();assert.equal(await page.locator('.report-quality').count(),0);
 assert.deepEqual(errors,[]);console.log('New report quality records, unchanged Markdown export, print exclusion and legacy report compatibility passed.');
}finally{await browser.close()}
