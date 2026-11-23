import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 const day=new Date();day.setUTCDate(day.getUTCDate()+1);
 const departure=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(day);day.setUTCDate(day.getUTCDate()+2);
 const returning=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(day);
 const req={origin:'保定',destination:'青岛',departure,returning,people:2,rooms:1,budget_cents:400000,preferences:[],version:1};
 const question={id:'weather-question',kind:'weather',text:'异常天气仍与出行安排冲突，本次暂不生成路书。请确认改期、调整目的地或暂不出行。',diagnostic:{issues:[{code:'WEATHER_ACTIVITY_CONFLICT',status:'fail',detail:'activity-1（海岸散步）：暴雨。取消或替换该活动。'}]}};
 const session={id:'weather-ui',title:'天气风险检查',messages:[{id:'question-message',role:'assistant',kind:'negotiation',text:question.text}],requirements:req,query_card:null,trip_card:null,run_id:'weather-run'};
 const run={id:'weather-run',simple:false,status:'waiting_user',requirements:req,question,events:[]};
 await page.route('**/api/**',route=>{const path=new URL(route.request().url()).pathname;const value=path==='/api/sessions'?[session]:path==='/api/health'?{model_configured:true}:path==='/api/tools'?[]:path.startsWith('/api/runs/')?run:session;return route.fulfill({json:value})});
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 const card=page.getByRole('region',{name:'天气风险处理'});
 await expect(card).toBeVisible();await expect(card).toContainText('暴雨');
 assert.equal(await page.getByRole('button',{name:'同意新预算并重新规划'}).count(),0);
 await card.getByRole('button',{name:'调整日期或行程'}).click();
 await expect(page.getByRole('region',{name:'行程选择卡'})).toBeVisible();await expect(card).not.toBeVisible();
 assert.deepEqual(errors,[]);
 console.log('Weather conflict card and date/itinerary adjustment flow passed; budget bypass is absent.');
}finally{await browser.close()}
