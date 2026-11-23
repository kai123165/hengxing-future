import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {weatherBranchTemplate} from '../src/workflowTemplates.js';

const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1080}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 const summary={rounds:1,initial_failures:2,final_failures:1,resolved:1,introduced:0,downgraded:0,final_unknowns:3,elapsed_seconds:2.15,tool_calls:2,model_calls:1};
 const cycle={plan_version:2,action:'调整接驳与住宿',problems:['到站前参观、超预算'],changes:['参观移到到站后'],remaining:['预算仍超150元'],resolved:1,introduced:0,remaining_count:1,unknown_count:3,total_cents:315000,budget_cents:300000,status:'fail',budget_verified:false,before_count:2,outcome:'improved',resolved_issues:[{code:'TIME_OVERLAP',detail:'到站前参观'}],persisting_issues:[{code:'BUDGET_EXCEEDED',detail:'预算仍超150元'}],observations:{elapsed_seconds:2.15,tool_calls:2,model_calls:1,token_usage:{total_tokens:123},token_usage_complete:true}};
 const first={...cycle,plan_version:1,outcome:'baseline',resolved:0,before_count:0,remaining_count:2,observations:{elapsed_seconds:1,tool_calls:0,model_calls:1},resolved_issues:[],persisting_issues:[]};
 const decision={event_type:'workflow.branch_decided',condition_id:'天气判断',source_task_id:'weather',result_path:'weather.high_risk',operator:'eq',expected:true,observed:null,branch:'unknown',reason:'预报未覆盖全程',source_evidence_id:'weather-evidence'};
 const run={id:'benefit-run',status:'completed',created_at:new Date().toISOString(),quality_metrics:{repair_summary:summary},events:[decision,...[first,cycle].map((repair_record,i)=>({event_id:'cycle'+i,event_type:'repair.cycle_checked',node:'validator',status:'success',repair_record}))],requirements:{},plans:[]};
 const session={id:'benefit-session',title:'结果分支与修复收益',run_id:run.id,messages:[{id:'m',role:'assistant',kind:'report',text:'测试路书',plan_id:'benefit-plan'}]};
 const record={id:'benefit-plan',status:'estimated_draft',markdown:'# 路书验证\n\n测试数据用于检查交互。',validation:{status:'unknown'},quality:{facts:{plan_version:2,facts:[]},branches:[decision],repair:{resolved:1,history:[first,cycle],summary}}};
 const platform={agents:[],workflows:[],settings:{version:1,workflow_id:'old',global_concurrency:3,run_concurrency:3,max_attempts:2,repair_rounds:3},runtime:{active:0,waiting:0,per_agent:{}}};
 await page.route('**/api/**',route=>{
  const request=route.request(),p=new URL(request.url()).pathname;let value;
  if(p==='/api/health')value={model_configured:true};else if(p==='/api/tools')value=[];else if(p==='/api/sessions')value=[session];
  else if(p==='/api/platform')value=platform;
  else if(p==='/api/platform/workflows'){value={...request.postDataJSON(),version:1};platform.workflows.push(value)}
  else if(p.endsWith('/preview'))value={workflow_version:1,runtime_conditions:true,tasks:[{task_id:'indoor',capability:'spots',dependencies:['weather'],priority:0,guards:[{source_task_id:'weather',path:'weather.high_risk',branch:'true'}]},{task_id:'uncertain',capability:'spots',dependencies:['weather'],priority:0,guards:[{source_task_id:'weather',path:'weather.high_risk',branch:'unknown'}]}]};
  else if(p==='/api/platform/settings'){value={...request.postDataJSON(),version:2};platform.settings=value}
  else if(p.startsWith('/api/runs/'))value=run;else if(p.startsWith('/api/plans/'))value=record;else value=session;
  return route.fulfill({json:structuredClone(value)});
 });
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 await page.locator('.primary-sidebar nav').getByRole('button',{name:'智能体协同',exact:true}).click();
 const timeline=page.getByRole('region',{name:'方案修复记录'});await expect(timeline).toContainText('硬冲突 2 → 1');await expect(timeline).toContainText('供应商用量完整');await expect(timeline).toContainText('预算仍超150元');
 const branches=page.getByRole('region',{name:'执行结果分支'});await branches.locator('summary').click();await expect(branches).toContainText('实际结果：未知');await expect(branches).toContainText('weather-evidence');
 await timeline.screenshot({path:'.qa/result-benefits-desktop.png'});
 await page.locator('.primary-sidebar nav').getByRole('button',{name:'智能体成员',exact:true}).click();await page.getByRole('button',{name:'工作流',exact:true}).click();await page.getByRole('button',{name:'新增工作流',exact:true}).click();
 let dialog=page.getByRole('dialog',{name:'工作流配置',exact:true});await dialog.getByRole('button',{name:'按天气结果分支',exact:true}).click();
 assert.deepEqual(JSON.parse(await dialog.getByLabel('工作流定义 JSON',{exact:true}).inputValue()),weatherBranchTemplate());
 await dialog.getByLabel('唯一 ID',{exact:true}).fill('weather-branch');await dialog.getByLabel('名称',{exact:true}).fill('天气分支');await dialog.getByRole('button',{name:'保存并发布',exact:true}).click();
 const card=page.locator('.platform-card').filter({has:page.getByRole('heading',{name:'天气分支',exact:true})});await card.getByRole('button',{name:'预览',exact:true}).click();
 dialog=page.getByRole('dialog',{name:'工作流预览',exact:true});await expect(dialog).toContainText('实际运行仅执行命中的分支');await expect(dialog).toContainText('执行条件');await expect(dialog).toContainText('未知');await dialog.getByRole('button',{name:'关闭预览',exact:true}).click();
 await card.getByRole('button',{name:'设为默认',exact:true}).click();assert.equal(platform.settings.workflow_id,'weather-branch');
 await page.locator('.primary-sidebar nav').getByRole('button',{name:'智能对话',exact:true}).click();await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
 const quality=page.locator('.report-quality');await quality.locator(':scope > summary').click();await expect(quality).toContainText('2 次复核');await expect(quality).toContainText('首版与当前方案对比');await expect(quality).toContainText('结果未知');
 for(const width of [900,390]){await page.setViewportSize({width,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
 await page.screenshot({path:'.qa/result-benefits-mobile.png',fullPage:true});
 await page.reload();assert.equal(await page.locator('.report-quality').count(),0);assert.deepEqual(errors,[]);
 console.log('Result template publish/preview/activation, branch evidence, repair comparisons/costs, report history and desktop/mobile layouts passed.');
}finally{await browser.close()}
