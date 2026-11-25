import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const browser=await chromium.launch({channel:'msedge',headless:true});
try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  const full='# 完整版旅行路书\n\n## 预算明细\n\nG123 08:00 发车，票价 ¥100。';
  const simple='# 简化版旅行路书\n\n## 第 1 天 · 2026-11-25｜老城漫游\n\n**天气：** 白天晴，夜间多云；12～22℃。\n\n**穿衣：** 长袖和薄外套。\n\n- **上午：** 栈桥游览\n- **午餐：** 海鲜面（中山路）\n- **下午：** 老城慢行\n- **晚餐：** 本地鲁菜';
  const record={id:'simple-ui',status:'verified',markdown:full,simple_markdown:simple,validation:{status:'pass'},quality:null};
  const session={id:'simple-session',title:'简化版测试',run_id:null,messages:[{id:'m',role:'assistant',kind:'report',text:'完整版和简化版路书已生成。',plan_id:'simple-ui'}]};
  await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    const value=path==='/api/health'?{model_configured:true}:path==='/api/tools'?[]:path==='/api/sessions'?[session]:path.startsWith('/api/plans/')?record:session;
    return route.fulfill({json:value});
  });
  await page.goto('http://127.0.0.1:5173/#workspace',{waitUntil:'domcontentloaded'});
  await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
  await expect(page.locator('.live-document')).toContainText('预算明细');
  await page.getByRole('button',{name:'简化版',exact:true}).click();
  await expect(page.locator('.simple-document')).toContainText('第 1 天');
  await expect(page.locator('.simple-document')).toContainText('天气：');
  await expect(page.locator('.simple-document')).toContainText('穿衣：');
  await expect(page.locator('.simple-document')).toContainText('午餐：');
  await expect(page.locator('.simple-document')).not.toContainText('G123');
  await expect(page.locator('.simple-document')).not.toContainText('预算明细');
  assert.equal(await page.locator('.report-quality').count(),0);
  const simpleDownload=page.waitForEvent('download');
  await page.getByRole('button',{name:'Markdown',exact:true}).click();
  const simpleFile=await simpleDownload;
  assert.ok(simpleFile.suggestedFilename().endsWith('-简化版.md'));
  assert.equal(await readFile(await simpleFile.path(),'utf8'),simple);
  await page.getByRole('button',{name:'完整版',exact:true}).click();
  await expect(page.locator('.live-document')).toContainText('预算明细');
  const fullDownload=page.waitForEvent('download');
  await page.getByRole('button',{name:'Markdown',exact:true}).click();
  const fullFile=await fullDownload;
  assert.ok(!fullFile.suggestedFilename().includes('简化版'));
  assert.equal(await readFile(await fullFile.path(),'utf8'),full);
  await page.setViewportSize({width:390,height:844});
  await page.getByRole('button',{name:'简化版',exact:true}).click();
  await expect(page.getByRole('button',{name:'简化版',exact:true})).toBeVisible();
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.screenshot({path:'artifacts/simple-report-mobile.png'});
  await page.getByRole('button',{name:'返回工作空间',exact:true}).click();
  record.simple_markdown=null;
  await page.reload({waitUntil:'domcontentloaded'});
  await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
  await expect(page.getByRole('button',{name:'简化版',exact:true})).toBeDisabled();
  assert.deepEqual(errors,[]);
  console.log('PASS: full/simple switching, version-specific Markdown downloads, mobile layout and legacy fallback.');
}finally{
  await browser.close();
}
