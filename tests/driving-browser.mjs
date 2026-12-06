import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';

const browser=await chromium.launch({channel:'msedge',headless:true});
const errors=[],saved=[];
const screenshots=process.env.TRAVEL_TEST_SCREENSHOTS_DIR||'artifacts';
await mkdir(screenshots,{recursive:true});
try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error')errors.push(message.text())});
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const departure=new Date(today+'T00:00:00Z');departure.setUTCDate(departure.getUTCDate()+1);
  const returning=new Date(departure);returning.setUTCDate(returning.getUTCDate()+1);
  const day=departure.toISOString().slice(0,10),returnDay=returning.toISOString().slice(0,10);
  const draft={origin:'保定',destination:'青岛',transport_mode:'rail',departure:day,returning:returnDay,
    people:2,rooms:1,budget_cents:500000,preferences:[],hard_constraints:[]};
  const session={id:'driving-ui',title:'自驾行程测试',run_id:null,requirements:null,requirements_draft:draft,
    destination_resolution:{input_name:'青岛',name:'栈桥',city:'青岛市'},
    trip_card:{message_id:'options'},messages:[{id:'options',role:'assistant',kind:'trip_options',text:'请选择出行安排。'}]};
  const mapData={version:1,title:'保定 → 青岛',destination:'青岛',transport_mode:'driving',departure:day,returning:returnDay,partial:false,
    disclaimer:'按活动坐标显示相对位置；虚线仅表示当天行程顺序，不是实际道路或导航路线。',
    days:[
      {index:1,date:day,theme:'海岸与老城',weather:{available:true,summary:'白天晴，夜间多云；10～20℃。',clothing:'毛衣或抓绒、厚外套和长裤。',level:'normal',warning:''},
        driving:{distance_meters:660000,minutes:135,distance_complete:false,time_complete:false},stops:[
          {id:'drive-out',name:'保定 → 青岛',destination_name:'青岛',kind:'transit',kind_label:'交通 / 接驳',time:'08:00',travel_mode:'driving',point:[120.38,36.16],note:'地图约 660.0 公里，驾驶约 120 分钟；不含休息和临时停留。'},
          {id:'coast',name:'栈桥',kind:'activity',kind_label:'户外活动',time:'13:00',travel_mode:'driving',transfer_minutes:25,point:[120.36,36.06],note:'海边风大，注意保暖。'}
        ]},
      {index:2,date:returnDay,theme:'市中心与返程',weather:{available:false,summary:'天气待确认，出发前请再次查看最新预报。',clothing:'建议分层穿衣，备一件薄外套和雨具。',level:'normal',warning:''},
        driving:{distance_meters:630000,minutes:105,distance_complete:false,time_complete:false},stops:[
          {id:'park',name:'五四广场',kind:'activity',kind_label:'户外活动',time:'13:30',travel_mode:'driving',transfer_minutes:20,point:[120.38,36.06],note:''},
          {id:'drive-back',name:'青岛 → 保定',destination_name:'保定',kind:'transit',kind_label:'交通 / 接驳',time:'19:15',travel_mode:'driving',point:[116.30,39.90],note:'地图约 630.0 公里，驾驶约 90 分钟；不含休息和临时停留。'}
        ]}
    ]};
  const record={id:'driving-report',status:'verified',markdown:'# 保定 → 青岛 · 2天2人旅行路书\n\n## 往返自驾\n\n### 去程驾驶路线\n\n保定 → 青岛：约 660.0 公里，驾驶约 2 小时，过路费 ¥65.00。\n\n检查车辆、轮胎、油量与证件。',
    simple_markdown:'# 保定 → 青岛 · 2天简化版路书\n\n## 第 1 天\n\n**天气：** 晴\n\n- **下午：** 海岸慢行（栈桥）\n- **晚餐：** 在老城就近用餐',map_data:mapData,validation:{status:'pass'},quality:null};
  await page.route('**/api/**',async route=>{
    const request=route.request(),path=new URL(request.url()).pathname,method=request.method();
    let value;
    if(path==='/api/health')value={model_configured:true};
    else if(path==='/api/tools')value=[];
    else if(path==='/api/sessions')value=method==='GET'?[session]:session;
    else if(path==='/api/sessions/driving-ui')value=session;
    else if(path==='/api/sessions/driving-ui/requirements'&&method==='POST'){
      const body=request.postDataJSON();saved.push(body.values);
      session.requirements={...body.values,version:1,confirmed:false};session.requirements_draft=null;session.trip_card=null;
      session.messages=[{id:'report-message',role:'assistant',kind:'report',text:'完整版、简化版和行程地图已生成。',plan_id:record.id}];
      value=session;
    }else if(path.startsWith('/api/plans/'))value=record;
    else if(path.startsWith('/api/runs/'))value={id:'no-run',status:'completed',events:[]};
    else value=session;
    return route.fulfill({json:structuredClone(value)});
  });
  await page.goto('http://127.0.0.1:5173/#workspace',{waitUntil:'domcontentloaded',timeout:60000});
  const card=page.getByRole('region',{name:'行程选择卡',exact:true});
  await expect(card).toBeVisible();
  const destination=card.getByRole('textbox',{name:'目的地',exact:true});
  await expect(card.locator('.trip-choice-route')).toHaveText('保定 → 青岛 · 栈桥');
  await destination.fill('济南');
  await expect(card.locator('.trip-choice-route')).toHaveText('保定 → 济南');
  await destination.fill('青岛');
  await expect(card.locator('.trip-choice-route')).toHaveText('保定 → 青岛 · 栈桥');
  const modes=card.getByRole('group',{name:'交通方式',exact:true});
  const rail=modes.getByRole('button',{name:/^公共交通/}),driving=modes.getByRole('button',{name:/^自驾/});
  await expect(rail).toHaveAttribute('aria-pressed','true');
  await driving.click();
  await expect(driving).toHaveAttribute('aria-pressed','true');
  await expect(rail).toHaveAttribute('aria-pressed','false');
  await expect(card.locator('.trip-choice-budget-note')).toContainText('往返自驾');
  await expect(card.locator('.trip-choice-budget-note')).toContainText('无需购买车票，酒店和景点预约仍需另行确认');
  await card.screenshot({path:join(screenshots,'driving-choice-desktop.png')});
  await card.getByRole('button',{name:'保存选择，稍后规划',exact:true}).click();
  await expect(page.getByRole('button',{name:'阅读详细路书',exact:true})).toBeVisible();
  assert.equal(saved.length,1);assert.equal(saved[0].transport_mode,'driving');
  await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
  await expect(page.locator('.live-document')).toContainText('去程驾驶路线');
  await expect(page.locator('.live-document')).toContainText('过路费 ¥65.00');
  await expect(page.locator('.live-document')).not.toContainText('G123');
  await page.getByRole('button',{name:'简化版',exact:true}).click();
  await expect(page.locator('.simple-document')).toContainText('海岸慢行');
  await expect(page.locator('.simple-document')).not.toContainText('过路费');
  await page.getByRole('button',{name:'行程地图',exact:true}).click();
  const map=page.locator('.trip-map');await expect(map).toBeVisible();
  const summary=map.getByLabel('当天自驾里程与时间');
  await expect(summary).toContainText('2 小时 15 分钟');
  await expect(summary).toContainText('已知里程约 660.0 公里');
  await expect(summary).toContainText('市内里程待核实');
  await map.locator('.trip-map-timeline button').first().click();
  await expect(map.locator('.trip-map-place-card')).toContainText('保定 → 青岛');
  const nav=map.getByRole('link',{name:'打开导航',exact:true});
  const href=await nav.getAttribute('href');
  assert.ok(href.includes('to=120.38,36.16'));assert.ok(href.includes('mode=car'));
  assert.ok(href.includes(encodeURIComponent('青岛')));assert.ok(!href.includes(encodeURIComponent('保定 → 青岛')));
  await map.screenshot({path:join(screenshots,'driving-map-desktop.png')});
  await page.getByRole('button',{name:'第 2 天',exact:true}).click();
  await expect(summary).toContainText('已知里程约 630.0 公里');
  await expect(map.locator('.trip-map-pin').first()).toHaveAttribute('aria-label','01，五四广场');
  await expect(map.locator('.trip-map-pin').last()).toHaveAttribute('aria-label','02，青岛 → 保定');
  await page.setViewportSize({width:390,height:844});
  await expect(map.getByRole('button',{name:'第 2 天',exact:true})).toBeVisible();
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await expect(map.locator('.trip-map-pin')).toHaveCount(2);
  await map.locator('.trip-map-canvas').scrollIntoViewIfNeeded();
  const canvasBox=await map.locator('.trip-map-canvas').boundingBox();
  const legendBox=await map.locator('.trip-map-legend').boundingBox();
  for(const marker of await map.locator('.trip-map-pin').all()){
    const box=await marker.boundingBox();
    assert.ok(box.x>=canvasBox.x&&box.y>=canvasBox.y&&box.x+box.width<=canvasBox.x+canvasBox.width&&box.y+box.height<=canvasBox.y+canvasBox.height,'mobile markers must be visible within the map canvas');
    assert.ok(box.x+box.width<=legendBox.x||box.x>=legendBox.x+legendBox.width||box.y+box.height<=legendBox.y||box.y>=legendBox.y+legendBox.height,'mobile markers must not be covered by the legend');
  }
  await map.locator('.trip-map-panel').screenshot({path:join(screenshots,'driving-map-mobile.png')});
  assert.deepEqual(errors,[]);
  console.log('PASS: self-drive selection, budget helper, saved transport mode, ticket-free full/simple reports, daily driving summary, navigation destination and mobile layout.');
}catch(error){
  console.error('Browser page errors:',errors);throw error;
}finally{
  await browser.close();
}
