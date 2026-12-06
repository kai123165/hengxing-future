import {chromium, expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';

const baseUrl=process.env.TRAVEL_TEST_URL||'http://localhost:8138';
const output='D:/qoder/hengxing-preview';
await mkdir(output,{recursive:true});
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
  const errors=[];
  const evolution=await browser.newPage({viewport:{width:1440,height:1100}});
  evolution.on('pageerror',error=>errors.push(error.message));
  await evolution.goto(baseUrl+'/#workspace/evolution',{waitUntil:'domcontentloaded'});
  await evolution.getByRole('heading',{name:'进化实验室',exact:true}).waitFor();
  const metrics=evolution.getByRole('region',{name:'进化证据概览'});
  await expect(metrics.getByText('冻结案例',{exact:true})).toBeVisible();
  await expect(metrics.getByText('3 例',{exact:true})).toBeVisible({timeout:15000});
  await expect(evolution.getByText('自动进化（失败驱动）',{exact:true})).toBeVisible({timeout:15000});
  await evolution.screenshot({path:output+'/evolution-lab.png',fullPage:true});
  await evolution.setViewportSize({width:390,height:844});
  await evolution.screenshot({path:output+'/evolution-lab-mobile.png',fullPage:true});
  assert.equal(await evolution.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1),true);

  const session={
    id:'intent-preview',title:'毕业旅行去云南，想多拍些照片',run_id:null,requirements:null,trip_card:null,
    messages:[
      {id:'u1',role:'user',text:'毕业旅行去云南，想多拍些照片，预算3000',created_at:new Date().toISOString()},
      {id:'a1',role:'assistant',text:'已理解：这次按毕业旅行来安排，目的地先落到昆明；会保留拍照和好逛的内容，预算按 3000 元控制。',created_at:new Date().toISOString()}
    ],
    intent_trace:{
      raw_text:'毕业旅行去云南，想多拍些照片，预算3000',
      intent:'trip_planning',trip_intent:true,planning_action:'start',
      evidence_verbatim:true,
      inferred_preferences:['年轻学生','好看','好玩'],
      applied_preferences:['年轻学生','好看','好玩'],
      preferences_before:[],preferences_after:['年轻学生','好看','好玩'],
      destination:{input:'云南',normalized:'昆明',auto_recommended:true,note:'你提到的是省级目的地，我先按昆明为你安排；可随时改为云南其他城市。'},
      pace:'rich',guard_ok:true,
      understanding:[
        {kind:'explicit',topic:'photo',basis:'想多拍些照片',reading:'想要好看、能出片的照片，不只是走马观花',effect:'每天多排 1–2 个出片景点，优先老城、夜景和网红机位，并留出拍照时段',confidence:'high',applied:true,verified:true,source:'rule'},
        {kind:'inferred',topic:'budget',basis:'毕业旅行',reading:'可能更看重性价比，体力也比较好',effect:'住宿和交通优先性价比，行程可以排得稍紧凑',confidence:'medium',applied:false,verified:true,source:'rule'}
      ],
      pending_inferences:[
        {kind:'inferred',topic:'budget',basis:'毕业旅行',reading:'可能更看重性价比，体力也比较好',effect:'住宿和交通优先性价比，行程可以排得稍紧凑',confidence:'medium',applied:false,verified:true,source:'rule'}
      ]
    }
  };
  const chat=await browser.newPage({viewport:{width:1440,height:1000}});
  chat.on('pageerror',error=>errors.push(error.message));
  await chat.route('**/api/**',async route=>{
    const url=new URL(route.request().url());
    const path=decodeURIComponent(url.pathname);
    let result;
    if(path==='/api/health')result={status:'ok',model_configured:true,voice_input:'deepseek'};
    else if(path==='/api/tools')result=[];
    else if(path==='/api/sessions')result=[{...session,messages:session.messages}];
    else if(path==='/api/sessions/intent-preview')result=session;
    else if(path==='/api/experiences')result={records:[]};
    else throw new Error('Unexpected API '+path);
    return route.fulfill({json:structuredClone(result)});
  });
  await chat.goto(baseUrl+'/#workspace',{waitUntil:'domcontentloaded'});
  await chat.getByText('小序的理解',{exact:true}).waitFor();
  await expect(chat.locator('.intent-trace-where')).toContainText('云南 → 昆明');
  await expect(chat.locator('.intent-trace')).toContainText('每天多排 1–2 个出片景点');
  await expect(chat.locator('.intent-trace')).toContainText('只是推断，不会自动生效');
  const card=chat.locator('.intent-trace');
  await card.scrollIntoViewIfNeeded();
  await card.screenshot({path:output+'/intent-card.png'});
  await chat.screenshot({path:output+'/intent-trace.png'});
  await chat.setViewportSize({width:390,height:844});
  await card.scrollIntoViewIfNeeded();
  await card.screenshot({path:output+'/intent-card-mobile.png'});
  await chat.screenshot({path:output+'/intent-trace-mobile.png'});
  assert.equal(await chat.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1),true);

  assert.deepEqual(errors,[]);
  console.log('PASS: evolution lab and intent trace preview rendered without page errors');
}finally{await browser.close();}
