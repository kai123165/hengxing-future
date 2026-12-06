import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1050}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 const fields=['id','name','role','capabilities','prompt','model_name','tool_ids','enabled','capacity','priority','memory_scope','memory_turns'];
 const spec=(id,name,capabilities)=>({id,name,role:id==='planner'?'planner':'specialist',capabilities,prompt:'',model_name:'',tool_ids:[],enabled:true,capacity:1,priority:0,memory_scope:'task',memory_turns:3,version:1,updated_at:'2030-01-01'});
 const state={agents:[spec('planner','小序',[]),spec('weather','天气查询官',['weather']),
  {...spec('validator','明鉴',[]),role:'validator'},{...spec('semantic_reviewer','知微',[]),role:'semantic_reviewer'}],workflows:[{id:'travel-default',name:'默认旅行查询',description:'并行查询',version:1,root:{id:'q',kind:'parallel',children:[{id:'w',kind:'task',capability:'weather'}]}}],settings:{version:1,workflow_id:'travel-default',global_concurrency:3,run_concurrency:3,max_attempts:2,repair_rounds:3},runtime:{active:0,waiting:0,per_agent:{}}};
 const versions={};for(const a of state.agents)versions['agent/'+a.id]=[structuredClone(a)];for(const w of state.workflows)versions['workflow/'+w.id]=[structuredClone(w)];
 const session={id:'platform-test',title:'平台交互测试',messages:[],run_id:null};
 await page.route('**/api/**',route=>{const request=route.request(),url=new URL(request.url()),p=url.pathname;let v;
  if(p==='/api/health')v={model_configured:true};else if(p==='/api/tools')v=[];else if(p==='/api/sessions')v=[session];
  else if(p==='/api/platform')v=state;
  else if(p.startsWith('/api/platform/versions/'))v=versions[p.split('/versions/')[1]]||[];
  else if(p.startsWith('/api/platform/restore/')){const key=p.split('/restore/')[1],body=request.postDataJSON(),[kind,id]=key.split('/');const list=kind==='agent'?state.agents:state.workflows,current=list.find(x=>x.id===id),old=versions[key].find(x=>x.version===body.version);v={...structuredClone(old),version:current.version+1};list.splice(list.indexOf(current),1,v);versions[key].push(structuredClone(v));}
  else if(p==='/api/platform/settings'){v={...request.postDataJSON(),version:state.settings.version+1};state.settings=v;}
  else if(p.endsWith('/preview'))v={workflow_version:1,tasks:[{task_id:'seq__weather',capability:'weather',dependencies:[],priority:0},{task_id:'seq__hotel',capability:'hotel',dependencies:['seq__weather'],priority:0}]};
  else if(p.startsWith('/api/platform/agents')||p.startsWith('/api/platform/workflows')){const kind=p.includes('/agents')?'agent':'workflow',list=kind==='agent'?state.agents:state.workflows,body=request.postDataJSON(),old=list.find(x=>x.id===body.id);v={...body,version:(old?.version||0)+1,updated_at:'2030-01-01'};if(old)list.splice(list.indexOf(old),1,v);else list.push(v);const key=kind+'/'+body.id;(versions[key]??=[]).push(structuredClone(v));}
  else v=session;
  return route.fulfill({json:structuredClone(v)});
 });
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});await page.locator('.primary-sidebar nav').getByRole('button',{name:'智能体成员',exact:true}).click();
 await expect(page.getByRole('heading',{name:'智能体成员与编排'})).toBeVisible();
 const reviewers=page.getByRole('region',{name:'内置校验与复核'});
 await expect(reviewers.getByRole('heading',{name:'明鉴 · 独立校验'})).toBeVisible();
 await expect(reviewers.getByRole('heading',{name:'知微 · 语义复核'})).toBeVisible();
 await expect(page.locator('.platform-member')).toHaveCount(state.agents.length-2);
 await reviewers.getByRole('button',{name:'编辑明鉴'}).click();
 const validatorForm=page.getByRole('dialog',{name:'Agent配置',exact:true});
 await expect(validatorForm.getByLabel('模型名称')).toHaveCount(0);
 await expect(validatorForm.getByText(/程序规则核对/)).toBeVisible();
 await validatorForm.getByRole('button',{name:'关闭配置'}).click();
 await reviewers.getByRole('button',{name:'编辑知微'}).click();
 const reviewerForm=page.getByRole('dialog',{name:'Agent配置',exact:true});
 await expect(reviewerForm.getByText('承接能力',{exact:true})).toHaveCount(0);
 await reviewerForm.getByLabel('模型名称').fill('reviewer-test');
 await reviewerForm.getByRole('button',{name:'保存并发布',exact:true}).click();
 await expect(reviewerForm).toHaveCount(0);
 await expect(reviewers.getByText('v2',{exact:true})).toBeVisible();
 await reviewers.getByRole('button',{name:'查看协同',exact:true}).click();
 await expect(page.getByRole('region',{name:'实时任务协同'})).toBeVisible();
 await page.locator('.primary-sidebar nav').getByRole('button',{name:'智能体成员',exact:true}).click();
 await page.getByRole('button',{name:'注册 Agent',exact:true}).click();
 let dialog=page.getByRole('dialog',{name:'Agent配置',exact:true});await dialog.getByLabel('唯一 ID',{exact:true}).fill('traffic-backup');await dialog.getByLabel('名称',{exact:true}).fill('交通备选官');await dialog.getByLabel('角色提示词',{exact:true}).fill('第一版查询指导');await dialog.getByRole('button',{name:'保存并发布',exact:true}).click();
 let card=page.locator('.platform-card').filter({has:page.getByRole('heading',{name:'交通备选官',exact:true})});await expect(card).toContainText('v1');
 await card.getByRole('button',{name:'编辑',exact:true}).click();dialog=page.getByRole('dialog',{name:'Agent配置',exact:true});await dialog.getByLabel('角色提示词',{exact:true}).fill('第二版查询指导');await dialog.getByRole('button',{name:'保存并发布',exact:true}).click();await expect(card).toContainText('v2');
 await card.getByRole('button',{name:'版本',exact:true}).click();dialog=page.getByRole('dialog',{name:'配置版本历史',exact:true});const revision=dialog.locator('details').filter({hasText:'v1'});await revision.locator('summary').click();await revision.getByRole('button',{name:'恢复此版本为新版本',exact:true}).click();await expect(card).toContainText('v3');await expect(card).toContainText('第一版查询指导');
 await card.getByRole('button',{name:'停用',exact:true}).click();await expect(card).toContainText('已停用');await card.getByRole('button',{name:'启用',exact:true}).click();await expect(card).toContainText('已启用');
 await page.getByRole('button',{name:'工作流',exact:true}).click();await page.getByRole('button',{name:'新增工作流',exact:true}).click();dialog=page.getByRole('dialog',{name:'工作流配置',exact:true});await dialog.getByLabel('唯一 ID',{exact:true}).fill('custom-flow');await dialog.getByLabel('名称',{exact:true}).fill('先天气后住宿');await dialog.getByLabel('工作流定义 JSON',{exact:true}).fill(JSON.stringify({id:'seq',kind:'sequence',children:[{id:'w',capability:'weather'},{id:'h',capability:'hotel'}]}));await dialog.getByRole('button',{name:'保存并发布',exact:true}).click();
 card=page.locator('.platform-card').filter({has:page.getByRole('heading',{name:'先天气后住宿',exact:true})});await card.getByRole('button',{name:'预览',exact:true}).click();dialog=page.getByRole('dialog',{name:'工作流预览',exact:true});await expect(dialog).toContainText('seq__weather');await expect(dialog).toContainText('seq__hotel');await dialog.getByRole('button',{name:'关闭预览',exact:true}).click();await card.getByRole('button',{name:'设为默认',exact:true}).click();await expect(card).toContainText('当前默认流程');
 await page.getByRole('button',{name:'调度设置',exact:true}).click();await page.getByLabel('跨会话查询并发上限',{exact:true}).fill('2');await page.getByRole('button',{name:'保存调度设置',exact:true}).click();assert.equal(state.settings.global_concurrency,2);await page.screenshot({path:'.qa/platform-runtime.png',fullPage:true});
 await page.getByRole('button',{name:'成员与版本',exact:true}).click();await page.screenshot({path:'.qa/platform-agents.png',fullPage:true});
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.getByRole('button',{name:'工作流',exact:true}).click();assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.getByRole('button',{name:'调度设置',exact:true}).click();assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));assert.deepEqual(errors,[]);
 console.log('Agent registration/edit/version restore/enable, workflow preview/activation, runtime settings and mobile layout passed.');
}finally{await browser.close()}
