import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
const page=await browser.newPage({viewport:{width:1500,height:1050}});
const errors=[],requests=[];page.on('pageerror',e=>errors.push(e.message));
const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
const session={id:'query-ui',title:'查询车次与天气',messages:[],run_id:null,trip_card:null,query_card:null};
let run=null,serial=0,eventSequence=0;
function newRun(){eventSequence=0;run={id:'query-'+(++serial),session_id:session.id,status:'created',simple:true,created_at:new Date().toISOString(),query:{requests:[{capability:'traffic',question:'车次'},{capability:'weather',question:'天气'}]},events:[]};session.run_id=run.id;return run}
function makeEvent(type,node,status,summary,phase='executing',taskId){return {event_id:run.id+':'+(++eventSequence),sequence:eventSequence,run_id:run.id,event_type:type,node,status,summary,run_status:phase,timestamp:new Date().toISOString(),query_only:true,...(taskId?{task_id:taskId}:{})}}
async function emit(events){for(const e of events){run.events.push(e);run.status=e.run_status}await page.evaluate(events=>{const source=window.testStreams.findLast(s=>!s.closed);if(!source)throw Error('Missing active stream');for(const event of events)source.onmessage?.({data:JSON.stringify(event)})},events)}
try{
 await page.addInitScript(()=>{window.testStreams=[];window.EventSource=class {constructor(url){this.url=url;this.closed=false;window.testStreams.push(this)}close(){this.closed=true}}});
 await page.route('**/api/**',async route=>{
  const req=route.request(),url=new URL(req.url()),path=url.pathname,method=req.method();requests.push(method+' '+url.pathname+url.search);
  let value;
  if(path==='/api/health')value={model_configured:true};
  else if(path==='/api/tools')value=[];
  else if(path==='/api/sessions')value=[session];
  else if(path==='/api/sessions/query-ui')value=session;
  else if(path==='/api/sessions/query-ui/messages'){
   const body=req.postDataJSON();session.messages.push({id:'u'+session.messages.length,role:'user',text:body.text});
   if(body.text.includes('车次')){const id='a'+session.messages.length;session.messages.push({id,role:'assistant',kind:'query_options',text:'确认一下出发地、目的地和乘车日期，就可以开始查询。'});session.query_card={message_id:id,values:{origin:null,destination:'青岛',date:null,people:1,include_weather:body.text.includes('天气')},other_requests:[]}}
   else {newRun();session.messages.push({id:'a'+session.messages.length,role:'assistant',text:'正在安排专项查询，稍后为你汇总结果。'})}
   value=session;
  }else if(path==='/api/sessions/query-ui/queries'){
   const body=req.postDataJSON();assert.equal(body.origin,'保定');assert.equal(body.destination,'青岛');assert.equal(body.include_weather,true);assert.equal(body.people,2);assert.equal(body.date,today);
   session.query_card=null;session.messages.push({id:'confirmed'+serial,role:'user',text:'查询 '+today+' 保定 → 青岛，2人，同时查询天气'});session.messages.push({id:'started'+serial,role:'assistant',text:'正在为你查询并汇总结果。'});value=newRun();
  }else if(path.startsWith('/api/runs/')&&path.includes('/commands/')){const action=path.split('/').at(-1);run.status=action==='pause'?'paused':action==='resume'?'executing':'cancelled';value=run}
  else if(path.startsWith('/api/runs/'))value=run;
  else if(path==='/api/sessions/query-ui/query-card'){session.query_card=null;value=session}
  else throw Error('Unexpected mock request '+method+' '+path);
  return route.fulfill({json:structuredClone(value)});
 });
 await page.goto((process.env.TRAVEL_TEST_URL||'http://127.0.0.1:8000')+'/#workspace',{waitUntil:'networkidle'});
 const initialHistoryCalls=requests.filter(request=>request.startsWith('GET /api/sessions?summary')).length;
 const input=page.getByRole('textbox',{name:'向主智能体输入需求',exact:true});
 await input.fill('查青岛的车次和天气');await page.getByRole('button',{name:'发送需求',exact:true}).click();
 const card=page.getByRole('region',{name:'车次查询卡',exact:true});await expect(card).toBeVisible();
 assert.equal(await card.getByLabel('出发地',{exact:true}).inputValue(),'');
 assert.equal(await card.getByLabel('目的地',{exact:true}).inputValue(),'青岛');
 await card.getByLabel('出发地',{exact:true}).fill('保定');
 await card.getByRole('button',{name:'交换出发地和目的地'}).click();
 assert.equal(await card.getByLabel('出发地',{exact:true}).inputValue(),'青岛');
 await card.getByRole('button',{name:'交换出发地和目的地'}).click();
 await card.getByRole('button',{name:'今天',exact:true}).click();await card.getByLabel('出行人数',{exact:true}).selectOption('2');
 await page.screenshot({path:'.qa/query-card-desktop.png',fullPage:true});
 await card.getByRole('button',{name:'开始查询',exact:true}).click();
 const overlay=page.getByRole('dialog',{name:'实时编排指挥中心',exact:true});await expect(overlay).toBeVisible();
 await expect.poll(()=>page.evaluate(()=>window.testStreams.filter(s=>!s.closed).length)).toBe(1);
 await emit([makeEvent('run.started','router','success','正在识别查询需求','planning'),makeEvent('task.planned','traffic','waiting','准备交通任务','executing','traffic_1'),makeEvent('task.planned','weather','waiting','准备天气任务','executing','weather_2'),makeEvent('task.started','traffic','running','交通查询开始','executing','traffic_1'),makeEvent('task.started','weather','running','天气查询开始','executing','weather_2')]);
 await expect(page.locator('.mission-job.running')).toHaveCount(2);
 assert.equal(await page.locator('.stage-robot').count(),6);
 assert.equal(await page.locator('.stage-robot.working').count(),3);
 const speech=overlay.locator('.robot-speech');
 await expect(speech).toHaveCount(3);
 await expect(overlay.locator('[data-agent-id="traffic"] .robot-speech text')).toHaveText('正在查车次');
 await expect(overlay.locator('[data-agent-id="weather"] .robot-speech text')).toHaveText('正在看天气');
 await expect(overlay.locator('[data-agent-id="hotel"] .robot-speech')).toHaveCount(0);
 const router=overlay.getByRole('button',{name:'查看 Intent Router',exact:true});
 await expect(router).toHaveAttribute('aria-description','完成');
 await router.focus();await page.keyboard.press('Enter');
 await expect(page.getByRole('region',{name:'节点执行详情'})).toContainText('正在识别查询需求');
 await page.getByRole('button',{name:'关闭节点详情'}).click();
 assert.notEqual(await page.locator('.mission-member[data-agent-id="traffic"] .robot-head').evaluate(el=>getComputedStyle(el).animationName),'none');
 assert.equal(await page.locator('.mission-member[data-agent-id="hotel"] .robot-head').evaluate(el=>getComputedStyle(el).animationName),'none');
 assert.equal(await page.locator('.main-dispatch-link').count(),2);
 assert.equal(await page.locator('.mission-member[data-agent-id="traffic"][data-selected="true"]').count(),1);
 assert.equal(await page.locator('.mission-member[data-agent-id="hotel"] .main-dispatch-link').count(),0);
 const size=await page.locator('.mission-member[data-agent-id="traffic"] .stage-robot').evaluate(el=>{const box=el.getBoundingClientRect();return {width:box.width,height:box.height}});
 assert.ok(size.width>90&&size.height>130,'Working robots should be large enough to read');
 await page.screenshot({path:'.qa/orchestration-desktop.png',fullPage:true,animations:'disabled'});
 // A wheel gesture over the horizontally pannable SVG must scroll the page.
 const scrollBody=page.locator('.run-overlay-body');
 await page.setViewportSize({width:1500,height:800});
 await scrollBody.evaluate(el=>{el.scrollTop=0});
 await page.locator('.mission-canvas-scroll').hover({position:{x:400,y:160}});
 await page.mouse.wheel(0,430);
 await expect.poll(()=>scrollBody.evaluate(el=>el.scrollTop)).toBeGreaterThan(80);
 await scrollBody.evaluate(el=>{el.scrollTop=0});
 await page.locator('.mission-job').first().click();await expect(page.getByRole('region',{name:'节点执行详情'})).toBeVisible();await page.getByRole('button',{name:'关闭节点详情'}).click();
 await overlay.getByRole('button',{name:'暂停分派',exact:true}).click();await expect(overlay.getByRole('button',{name:'继续查询',exact:true})).toBeVisible();
 await expect(page.locator('.mission-member[data-agent-id="traffic"] .robot-head')).toHaveCSS('animation-play-state','paused');
 await expect(overlay.locator('[data-agent-id="traffic"] .robot-speech text')).toHaveText('已暂停');
 await overlay.getByRole('button',{name:'继续查询',exact:true}).click();await expect(overlay.getByRole('button',{name:'暂停分派',exact:true})).toBeVisible();
 await expect(page.locator('.mission-member[data-agent-id="traffic"] .robot-head')).toHaveCSS('animation-play-state','running');
 await expect(overlay.locator('[data-agent-id="traffic"] .robot-speech text')).toHaveText('正在查车次');
 const before=requests.length;
 await emit(Array.from({length:60},(_,i)=>makeEvent('tool.finished',i%2?'traffic':'weather','running','已收到第 '+(i+1)+' 条工具信息','executing',i%2?'traffic_1':'weather_2')));
 await expect(page.locator('.mission-activity-line')).toContainText('第 60 条');
 await expect(overlay.locator('[data-agent-id="traffic"] .robot-speech text')).toHaveText('正在整理路线');
 await emit([makeEvent('task.succeeded','traffic','success','交通查询完成','executing','traffic_1'),makeEvent('task.planned','hotel','waiting','准备住宿查询','executing','hotel_3'),makeEvent('task.started','hotel','running','切换到住宿查询','executing','hotel_3')]);
 await expect(page.locator('.mission-member[data-agent-id="traffic"] .main-dispatch-link')).toHaveCount(0);
 await expect(page.locator('.mission-member[data-agent-id="hotel"] .main-dispatch-link')).toHaveCount(1);
 await expect(overlay.locator('[data-agent-id="traffic"] .robot-speech')).toHaveCount(0);
 await expect(overlay.locator('[data-agent-id="hotel"] .robot-speech text')).toHaveText('正在挑住宿');
 await expect(page.locator('.mission-member[data-agent-id="traffic"] .robot-head')).toHaveCSS('animation-name','none');
 assert.notEqual(await page.locator('.mission-member[data-agent-id="hotel"] .robot-head').evaluate(el=>getComputedStyle(el).animationName),'none');
 assert.equal(requests.length,before,'SSE bursts must not refetch session history or reports');
 await overlay.getByRole('button',{name:'返回对话',exact:true}).click();await expect(overlay).not.toBeVisible();
 await emit([makeEvent('tool.finished','traffic','running','继续后台查询','executing','traffic_1')]);
 await expect(overlay).not.toBeVisible();
 await page.getByRole('button',{name:'查看协作过程',exact:true}).click();await expect(overlay).toBeVisible();
 session.messages.push({id:'result',role:'assistant',text:'## 车次与天气查询结果\n\n保定到青岛：本轮未取得可核实班次。\n\n青岛天气：晴，10℃。'});
 await emit([makeEvent('task.succeeded','traffic','success','交通任务结束','synthesizing','traffic_1'),makeEvent('task.succeeded','weather','success','天气任务结束','synthesizing','weather_2'),makeEvent('run.completed','router','success','查询完成','completed')]);
 await expect(page.locator('.run-outcome')).toContainText('查询完成');await expect(overlay).not.toBeVisible({timeout:6000});
 await expect(page.getByRole('heading',{name:'车次与天气查询结果'})).toBeVisible();
 assert.equal(requests.filter(r=>r.startsWith('GET /api/sessions?summary')).length,initialHistoryCalls);
 await input.fill('只查青岛天气');await page.getByRole('button',{name:'发送需求',exact:true}).click();await expect(overlay).toBeVisible();
 await expect.poll(()=>page.evaluate(()=>window.testStreams.filter(s=>!s.closed).length)).toBe(1);
 session.messages.push({id:'failed',role:'assistant',text:'天气查询未完成，请稍后重试。'});
 await emit([makeEvent('run.failed','weather','failed','本次天气查询未完成','failed')]);await expect(overlay).not.toBeVisible({timeout:6000});
 await expect(page.locator('.message-text').filter({hasText:'天气查询未完成，请稍后重试。'})).toBeVisible();
 await page.setViewportSize({width:390,height:844});await input.fill('查青岛的车次和天气');await page.getByRole('button',{name:'发送需求',exact:true}).click();await expect(card).toBeVisible();
 await page.screenshot({path:'.qa/query-card-mobile.png',fullPage:true});
 await card.getByLabel('出发地',{exact:true}).fill('保定');await card.getByRole('button',{name:'今天',exact:true}).click();await card.getByLabel('出行人数',{exact:true}).selectOption('2');await card.getByRole('button',{name:'开始查询',exact:true}).click();await expect(overlay).toBeVisible();
 await expect.poll(()=>page.evaluate(()=>window.testStreams.filter(s=>!s.closed).length)).toBe(1);
 await emit([makeEvent('task.planned','traffic','waiting','准备交通查询','executing','traffic_1'),makeEvent('task.planned','weather','waiting','准备天气查询','executing','weather_2'),makeEvent('task.started','traffic','running','查询车次','executing','traffic_1'),makeEvent('task.started','weather','running','查询天气','executing','weather_2')]);
 await expect(page.locator('.mission-job.running')).toHaveCount(2);
 await page.emulateMedia({reducedMotion:'reduce'});
 await expect(speech.first().locator('.robot-speech-pop')).toHaveCSS('animation-name','none');
 await page.screenshot({path:'.qa/orchestration-mobile.png',fullPage:true,animations:'disabled'});
 const mobileCanvas=page.locator('.mission-canvas-scroll');
 const originalPan=await mobileCanvas.evaluate(el=>el.scrollLeft);
 await mobileCanvas.hover({position:{x:160,y:160}});
 await page.mouse.wheel(120,0);
 await expect.poll(()=>mobileCanvas.evaluate(el=>el.scrollLeft)).toBeGreaterThan(originalPan+20);
 await scrollBody.evaluate(el=>{el.scrollTop=0});
 await mobileCanvas.hover({position:{x:160,y:150}});
 await page.mouse.wheel(0,350);
 await expect.poll(()=>scrollBody.evaluate(el=>el.scrollTop)).toBeGreaterThan(80);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 assert.ok(await page.locator('.run-overlay-body').evaluate(el=>el.scrollWidth<=el.clientWidth));
 await page.keyboard.press('Escape');await expect(overlay).not.toBeVisible();
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,checks:['query card and swap','date shortcuts','automatic orchestration','pause/resume','60 events without history refetch','manual close without reopening','success/failure auto close','weather-only auto open','mobile layout','Escape'],requests:requests.length}));
}catch(error){console.log('Browser errors:',errors);await page.screenshot({path:'.qa/query-flow-failure.png',fullPage:true});throw error}finally{await browser.close()}
