import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';

const base='http://127.0.0.1:8000';
async function read(path,body){
 const response=await fetch(base+'/api'+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
 assert.equal(response.status,200,path);return response.json();
}
assert.equal((await read('/health')).status,'ok');
const state=await read('/platform');
assert.ok(state.agents.some(a=>a.id==='planner'&&a.enabled));
assert.ok(state.workflows.some(w=>w.id===state.settings.workflow_id));
const discovery=await read('/agents?capability=weather&enabled_only=true');
assert.ok(discovery.every(a=>a.enabled&&a.capabilities.includes('weather')));
const preview=await read('/platform/workflows/'+state.settings.workflow_id+'/preview',{
 origin:'保定',destination:'青岛',departure:'2030-01-01',returning:'2030-01-03',people:2,rooms:1,budget_cents:200000,preferences:[],hard_constraints:[],version:1,
});
assert.ok(preview.tasks.length>0);
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1050}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 // This check reads existing state only. Prevent unexpected background writes.
 await page.route('**/api/**',route=>['GET','HEAD'].includes(route.request().method())?route.continue():route.abort());
 await page.goto(base+'#workspace',{waitUntil:'networkidle'});
 await page.locator('.primary-sidebar nav').getByRole('button',{name:'智能体成员',exact:true}).click();
 await expect(page.getByRole('heading',{name:'智能体成员与编排'})).toBeVisible();
 await expect(page.locator('.platform-card')).toHaveCount(state.agents.length);
 await page.screenshot({path:'.qa/platform-live-agents.png',fullPage:true});
 await page.getByRole('button',{name:'工作流',exact:true}).click();
 await expect(page.locator('.platform-card')).toHaveCount(state.workflows.length);
 await page.screenshot({path:'.qa/platform-live-flows.png',fullPage:true});
 await page.getByRole('button',{name:'调度设置',exact:true}).click();
 await expect(page.getByLabel('跨会话查询并发上限',{exact:true})).toHaveValue(String(state.settings.global_concurrency));
 await page.setViewportSize({width:390,height:844});
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.screenshot({path:'.qa/platform-live-mobile.png',fullPage:true});
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,registered_agents:state.agents.length,workflows:state.workflows.length,preview_tasks:preview.tasks.length,mutations:false,model_calls:false}));
}finally{await browser.close()}
