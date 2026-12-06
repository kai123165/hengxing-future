import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[],submitted=[];
 page.on('pageerror',e=>errors.push(e.message));
 const requirements={origin:'保定',destination:'北京',departure:'2026-11-20',returning:'2026-11-21',people:2,rooms:1,budget_cents:345600,version:1};
 const reasons={schedule:'11-20 09:00—11:00「乘车接驳」与11-20 10:30—12:00「故宫参观」重叠了 30 分钟。',budget:'当前方案已列费用合计 ¥4480.00（含估算），本次总预算 ¥3456.00，超出 ¥1024.00。',calculation:'独立客房数量应为 1；这是方案的费用数量错误，应重新核算。'};
 const groups=categories=>categories.map(category=>({category,title:{schedule:'时间安排',budget:'预算不足',calculation:'费用计算'}[category],items:[{reason:reasons[category]}],suggestion:'按实际问题重新核对安排。'}));
 let run,session;
 function setup(categories){run={id:'conflict-'+categories.join('-'),status:'waiting_user',simple:false,requirements,events:[],question:{id:'q-'+categories.join('-'),kind:categories.length===1?categories[0]:'mixed',text:'仍需处理具体安排。',groups:groups(categories),can_adjust_budget:categories.includes('budget')&&!categories.includes('calculation'),budget_cents:345600,planned_total_cents:448000,actions:[{id:'retry',label:categories[0]==='schedule'?'按原日期重排时间':'保留预算，压缩方案'},{id:'edit_requirements',label:'调整日期或行程'},{id:'decline',label:'暂不生成路书'}]}};session={id:'conflict-ui',title:'保定到北京',messages:[{id:'m',role:'assistant',kind:'negotiation',text:reasons[categories[0]]}],requirements,trip_card:null,run_id:run.id}}
 setup(['schedule']);
 await page.route('**/api/**',route=>{const path=new URL(route.request().url()).pathname;let value;
  if(path==='/api/health')value={model_configured:true};else if(path==='/api/tools')value=[];else if(path==='/api/sessions')value=[session];
  else if(path.endsWith('/responses')){const body=route.request().postDataJSON();submitted.push(body);run={...run,id:'retried',status:'completed',question:null};session.run_id='retried';value=run}
  else if(path.startsWith('/api/runs/'))value=run;else value=session;
  return route.fulfill({json:structuredClone(value)});
 });
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 let card=page.getByRole('region',{name:'冲突处理'});await expect(card).toBeVisible();await expect(card).toContainText('重叠了 30 分钟');
 assert.equal(await page.getByLabel('新的总预算（元）',{exact:true}).count(),0);
 await card.getByRole('button',{name:'按原日期重排时间'}).click();
 assert.equal(submitted.at(-1).action,'retry');assert.equal(submitted.at(-1).budget_cents,null);
 await expect(page.getByRole('dialog',{name:'实时编排指挥中心'})).not.toBeVisible({timeout:6000});
 setup(['budget']);await page.reload({waitUntil:'networkidle'});card=page.getByRole('region',{name:'冲突处理'});await expect(card).toBeVisible();
 const budget=page.getByLabel('新的总预算（元）',{exact:true});assert.equal(await budget.inputValue(),'');
 const confirm=card.getByRole('button',{name:'确认预算并重新核验'});await expect(confirm).toBeDisabled();
 await budget.fill('2000');await expect(confirm).toBeDisabled();await budget.fill('4600');await expect(confirm).toBeEnabled();
 await confirm.click();assert.equal(submitted.at(-1).action,'adjust_budget');assert.equal(submitted.at(-1).budget_cents,460000);
 await expect(page.getByRole('dialog',{name:'实时编排指挥中心'})).not.toBeVisible({timeout:6000});
 setup(['schedule','budget']);await page.reload({waitUntil:'networkidle'});card=page.getByRole('region',{name:'冲突处理'});await expect(card).toContainText('时间安排');await expect(card).toContainText('预算不足');
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:'.qa/conflicts-mobile.png',fullPage:true});
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 setup(['calculation','budget']);await page.reload({waitUntil:'networkidle'});card=page.getByRole('region',{name:'冲突处理'});await expect(card).toContainText('数量错误');
 assert.equal(await page.getByLabel('新的总预算（元）',{exact:true}).count(),0);
 setup(['schedule']);run.question.requires_user=false;await page.reload({waitUntil:'networkidle'});
 card=page.getByRole('region',{name:'冲突处理'});await expect(card).toBeVisible();
 await expect(card.getByRole('button',{name:'按原日期重排时间'})).toBeVisible();
 assert.deepEqual(errors,[]);
 console.log('Category-specific conflict reasons/actions, blank budget field, lower-budget rejection, mixed conflicts and mobile layout passed.');
}finally{await browser.close()}
