import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage(),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{window.streams=[];window.EventSource=class{constructor(){window.streams.push(this)}close(){this.closed=true}}});
 const req={origin:'保定',destination:'北京',departure:'2026-11-20',returning:'2026-11-21',people:2,rooms:1,budget_cents:200000,version:1};
 const session={id:'return-test',title:'返回对话检查',messages:[],run_id:null};
 let run=null,serial=0,delay=false;
 await page.route('**/api/**',async route=>{
  const path=new URL(route.request().url()).pathname;let value;
  if(path==='/api/health')value={model_configured:true};
  else if(path==='/api/tools')value=[];
  else if(path==='/api/sessions')value=[session];
  else if(path.endsWith('/messages')){
   run={id:'r'+(++serial),status:'executing',requirements:req,events:[]};session.run_id=run.id;
   session.messages.push({id:'u'+serial,role:'user',text:route.request().postDataJSON().text});value=session;
  }else if(path.startsWith('/api/runs/'))value=run;
  else{if(delay)await new Promise(r=>setTimeout(r,1300));value=session;}
  await route.fulfill({json:structuredClone(value)});
 });
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 for(const status of ['waiting_user','completed','failed','cancelled']){
  delay=false;
  await page.getByRole('textbox',{name:'向主智能体输入需求',exact:true}).fill('启动本地返回检查 '+status);
  await page.getByRole('button',{name:'发送需求',exact:true}).click();
  const overlay=page.getByRole('dialog',{name:'实时编排指挥中心'});await expect(overlay).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>window.streams.filter(s=>!s.closed).length)).toBe(1);
  run.status=status;
  if(status==='waiting_user')run.question={id:'q',kind:'schedule',groups:[{category:'schedule',title:'时间安排',items:[{reason:'固定车次衔接时间不足，需要调整。'}]}],actions:[{id:'retry',label:'重新安排'}]};
  session.messages.push({id:'a'+serial,role:'assistant',text:'检查已结束：'+status});delay=true;
  await page.evaluate(({id,status})=>window.streams.findLast(s=>!s.closed).onmessage({data:JSON.stringify({run_id:id,sequence:1,node:'planner',status:'success',event_type:status==='waiting_user'?'user_input.required':'run.'+status,run_status:status})}),{id:run.id,status});
  await expect(overlay).not.toBeVisible({timeout:7000});
  await expect(page.getByRole('textbox',{name:'向主智能体输入需求',exact:true})).toBeVisible();
  await expect(page.getByText('检查已结束：'+status,{exact:true})).toBeVisible();
  if(status==='waiting_user')await expect(page.getByRole('region',{name:'冲突处理'})).toBeVisible();
  assert.notEqual(await page.evaluate(()=>document.body.style.overflow),'hidden');
  assert.deepEqual(errors,[]);
 }
 console.log('Delayed conflict hydration, success/failure/cancellation auto-return, visible chat and restored scrolling passed.');
}finally{await browser.close()}
