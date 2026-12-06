import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {readFile,mkdir} from 'node:fs/promises';

const record=JSON.parse(await readFile('artifacts/source-presentation/record.json','utf8'));
const session={id:'source-presentation',title:'来源展示验证',run_id:null,messages:[{
 id:'source-message',role:'assistant',kind:'report',text:'路书已生成。',plan_id:record.id
}]};
await mkdir('artifacts/source-presentation',{recursive:true});
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));
 await page.route('**/api/**',route=>{
  const path=new URL(route.request().url()).pathname;
  const result=path==='/api/health'?{model_configured:true}:path==='/api/tools'?[]:
   path==='/api/sessions'?[session]:path.startsWith('/api/plans/')?record:session;
  return route.fulfill({json:result});
 });
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
 const panel=page.locator('details.source-records'),summary=panel.locator('summary');
 await expect(summary).toContainText('查看完整查询记录（111条）');
 assert.equal(await panel.getAttribute('open'),null);
 const source=panel.locator('li').filter({hasText:'来源 1：'});
 await expect(source).toBeHidden();
 await expect(page.getByRole('heading',{name:'仍需核实的项目',exact:true})).toBeVisible();
 await summary.scrollIntoViewIfNeeded();
 await page.screenshot({path:'artifacts/source-presentation/sources-collapsed.png'});
 await summary.focus();await page.keyboard.press('Enter');
 await expect(source).toBeVisible();
 assert.equal(await panel.locator('li').filter({hasText:/^\s*来源 \d+：/}).count(),111);
 await expect(panel).toContainText('记录编号');
 await page.emulateMedia({media:'print'});
 assert.equal(await panel.evaluate(el=>getComputedStyle(el).display),'none');
 await page.emulateMedia({media:'screen'});
 await summary.click();await expect(source).toBeHidden();
 const downloading=page.waitForEvent('download');
 await page.getByRole('button',{name:'Markdown',exact:true}).click();
 const download=await downloading;
 const exported=await readFile(await download.path(),'utf8');
 assert.ok(exported.includes('<details>')&&exported.includes('记录编号'));
 await page.setViewportSize({width:390,height:844});
 await summary.scrollIntoViewIfNeeded();
 assert.ok(await page.locator('article.live-document').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
 await summary.click();await expect(source).toBeVisible();await summary.click();
 await page.screenshot({path:'artifacts/source-presentation/sources-mobile.png'});
 assert.deepEqual(errors,[]);
 console.log('111 saved sources: collapsed by default, keyboard expansion, complete records, visible unknowns, print, export and mobile layout passed.');
}finally{await browser.close();}
