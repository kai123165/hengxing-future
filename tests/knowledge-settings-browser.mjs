import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1050}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));await page.addInitScript(()=>{window.EventSource=class{close(){}}});
 let records=[{id:'山东省:青岛',province:'山东省',city:'青岛',intro:'红瓦绿树，海港与老城。',aliases:['青岛'],custom:false}],run=null;
 const session={id:'settings-ui',title:'设置页面验证',messages:[],run_id:null};
 await page.route('**/api/**',route=>{
  const r=route.request(),u=new URL(r.url()),p=u.pathname;let v;
  if(p==='/api/health')v={model_configured:true};else if(p==='/api/tools')v=[];
  else if(p==='/api/settings')v={model_configured:true,model_name:'test-model',provider_host:'example.invalid',weather_alerts_configured:false};
  else if(p==='/api/experiences')v={records:[]};
  else if(p==='/api/knowledge')v={total:records.length,provinces:[...new Set(records.map(x=>x.province))],custom_count:records.filter(x=>x.custom).length,records};
  else if(p==='/api/knowledge/retrieve')v={records:records.filter(x=>x.aliases.some(a=>u.searchParams.get('q').includes(a)))};
  else if(p.startsWith('/api/knowledge/records')){
   if(r.method()==='DELETE')records=records.filter(x=>x.id!==decodeURIComponent(p.split('/').at(-1)));
   else{const b=r.postDataJSON(),id=b.province+':'+b.city;records=records.filter(x=>x.id!==id);records.push({...b,id,custom:true})}v={ok:true};
  }else if(p==='/api/sessions')v=[session];
  else if(p.endsWith('/messages')){run={id:'settings-run',status:'executing',simple:true,events:[],created_at:new Date().toISOString()};session.run_id=run.id;session.messages.push({id:'u',role:'user',text:r.postDataJSON().text});v=session}
  else if(p.startsWith('/api/runs/'))v=run;else v=session;
  return route.fulfill({json:structuredClone(v)});
 });
 await page.goto((process.env.TRAVEL_TEST_URL||'http://127.0.0.1:8000')+'/#workspace',{waitUntil:'networkidle'});
 const nav=page.locator('.primary-sidebar nav');
 await nav.getByRole('button',{name:'RAG 知识库',exact:true}).click();await expect(page.getByRole('heading',{name:'RAG 知识库',exact:true})).toBeVisible();
 await page.getByRole('button',{name:'新增城市资料',exact:true}).click();let dialog=page.getByRole('dialog',{name:'新增城市资料',exact:true});
 for(const [label,value] of [['省级地区','河北省'],['城市名称','测试城'],['城市介绍','测试城的故事。'],['别名','测试别名']])await dialog.getByLabel(label,{exact:true}).fill(value);
 await dialog.getByRole('button',{name:'保存资料',exact:true}).click();await expect(dialog).not.toBeVisible();
 await page.getByLabel('搜索知识库',{exact:true}).fill('测试城');const card=page.locator('.kb-card').filter({has:page.getByRole('heading',{name:'测试城',exact:true})});await expect(card).toBeVisible();
 await card.getByRole('button',{name:'编辑',exact:true}).click();dialog=page.getByRole('dialog',{name:'编辑城市资料',exact:true});await dialog.getByLabel('城市介绍',{exact:true}).fill('更新后的测试城市故事。');await dialog.getByRole('button',{name:'保存资料',exact:true}).click();await expect(card).toContainText('更新后的测试城市故事。');
 await page.getByLabel('测试检索目的地',{exact:true}).fill('测试别名');await page.getByRole('button',{name:'测试检索',exact:true}).click();await expect(page.locator('.kb-hits')).toContainText('更新后的测试城市故事。');
 await card.getByRole('button',{name:'删除资料：测试城',exact:true}).click();await page.getByRole('button',{name:'确认删除',exact:true}).click();await expect(card).not.toBeVisible();await page.getByLabel('搜索知识库',{exact:true}).fill('');
 await page.screenshot({path:'.qa/knowledge-management.png',fullPage:true});await nav.getByRole('button',{name:'设置',exact:true}).click();await expect(page.getByText('test-model',{exact:true})).toBeVisible();
 await page.getByRole('switch',{name:/自动打开编排动画/}).uncheck();await page.getByRole('switch',{name:/减少动态效果/}).check();await page.reload({waitUntil:'networkidle'});await nav.getByRole('button',{name:'设置',exact:true}).click();
 await expect(page.getByRole('switch',{name:/自动打开编排动画/})).not.toBeChecked();await expect(page.getByRole('switch',{name:/减少动态效果/})).toBeChecked();assert.equal(await page.locator('html').getAttribute('data-reduce-motion'),'true');await page.screenshot({path:'.qa/settings-page.png',fullPage:true});
 await nav.getByRole('button',{name:'智能对话',exact:true}).click();await page.getByRole('textbox',{name:'向主智能体输入需求',exact:true}).fill('查天气');await page.getByRole('button',{name:'发送需求',exact:true}).click();await expect(page.getByRole('button',{name:'查看协作过程',exact:true})).toBeVisible();assert.equal(await page.getByRole('dialog',{name:'实时编排指挥中心'}).count(),0);
 await page.getByRole('button',{name:'查看协作过程',exact:true}).click();await expect(page.getByRole('dialog',{name:'实时编排指挥中心'})).toBeVisible();await page.getByRole('button',{name:'关闭编排动画',exact:true}).click();
 await page.setViewportSize({width:390,height:844});for(const id of ['knowledge','settings']){await page.getByLabel('页面导航',{exact:true}).selectOption(id);await expect(page.getByRole('heading',{name:id==='knowledge'?'RAG 知识库':'设置',exact:true})).toBeVisible();assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))}
 assert.deepEqual(errors,[]);console.log('Knowledge CRUD/retrieval, settings persistence, optional orchestration and mobile navigation passed.');
}finally{await browser.close()}
