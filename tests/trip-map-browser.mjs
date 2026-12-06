import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';

const screenshots=process.env.TRAVEL_TEST_SCREENSHOTS_DIR||'artifacts';
await mkdir(screenshots,{recursive:true});

const browser=await chromium.launch({channel:'msedge',headless:true});
const errors=[];
try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error')errors.push(message.text())});
  const mapData={
    version:1,title:'保定 → 青岛',destination:'青岛',departure:'2026-11-25',returning:'2026-11-27',partial:false,
    disclaimer:'按活动坐标显示相对位置；虚线仅表示当天行程顺序，不是实际道路或导航路线。',
    days:[
      {index:1,date:'2026-11-25',theme:'老城与海岸线',weather:{available:true,summary:'白天小雨，夜间多云；10～20℃。',clothing:'毛衣或抓绒、厚外套和长裤；带折叠伞或雨衣。',level:'caution',warning:'预计小雨，外出注意防护，可准备室内备选。'},stops:[
        {id:'d1-a',name:'栈桥',kind_label:'户外活动',time:'09:30',travel_mode:'walking',transfer_minutes:20,point:[120.36,36.06],note:'海边风大，注意保暖。'},
        {id:'d1-b',name:'天主教堂',kind_label:'行程安排',time:'11:00—12:00（参考，含短途接驳）',travel_mode:'walking',transfer_minutes:15,point:[120.35,36.07],note:'栈桥 → 天主教堂 · 步行，预计 15 分钟'},
        {id:'d1-c',name:'中山路',kind_label:'午餐',time:'12:20',travel_mode:'walking',transfer_minutes:10,point:[120.34,36.08],note:''},
        {id:'d1-d',name:'信号山公园',kind_label:'户外活动',time:'14:00',travel_mode:'driving',transfer_minutes:25,point:[120.33,36.09],note:''},
        {id:'d1-e',name:'台东夜市',kind_label:'晚餐',time:'18:00',travel_mode:'transit',transfer_minutes:30,point:null,note:''}
      ]},
      {index:2,date:'2026-11-26',theme:'海滨与城市夜景',weather:{available:true,summary:'白天晴，夜间多云；14～24℃。',clothing:'长袖和薄外套，便于随时增减；准备防晒用品。',level:'normal',warning:''},stops:[
        {id:'d2-a',name:'八大关',kind_label:'户外活动',time:'09:00',travel_mode:'driving',transfer_minutes:30,point:[120.38,36.05],note:''},
        {id:'d2-b',name:'五四广场',kind_label:'户外活动',time:'15:00',travel_mode:'transit',transfer_minutes:35,point:[120.31,36.11],note:''}
      ]},
      {index:3,date:'2026-11-27',theme:'城市文化与返程',weather:{available:false,summary:'天气待确认，出发前请再次查看最新预报。',clothing:'建议分层穿衣，备一件薄外套和雨具。',level:'normal',warning:''},stops:[
        {id:'d3-a',name:'青岛啤酒博物馆',kind_label:'室内活动',time:'09:30',travel_mode:'driving',transfer_minutes:25,point:[120.4,36.08],note:''},
        {id:'d3-b',name:'青岛站',kind_label:'交通 / 接驳',time:'14:30',travel_mode:'driving',transfer_minutes:40,point:[120.42,36.07],note:''}
      ]}
    ]
  };
  const record={id:'trip-map-ui',status:'verified',markdown:'# 完整版旅行路书\n\n## 预算明细\n\nG123 08:00 发车，票价 ¥100。',simple_markdown:'# 简化版旅行路书\n\n## 第 1 天\n\n**天气：** 小雨\n\n**穿衣：** 厚外套',map_data:mapData,validation:{status:'pass'},quality:null};
  const session={id:'trip-map-session',title:'行程地图测试',run_id:null,messages:[{id:'m',role:'assistant',kind:'report',text:'完整版、简化版和行程地图已生成。',plan_id:'trip-map-ui'}]};
  await page.route('**/api/**',route=>{
    const path=new URL(route.request().url()).pathname;
    const value=path==='/api/health'?{model_configured:true}:path==='/api/tools'?[]:path==='/api/sessions'?[session]:path.startsWith('/api/plans/')?record:session;
    return route.fulfill({json:value});
  });
  await page.goto((process.env.TRAVEL_TEST_URL||'http://127.0.0.1:5173')+'/#workspace',{waitUntil:'domcontentloaded',timeout:60000});
  await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
  await expect(page.locator('.live-document')).toContainText('预算明细');
  await page.getByRole('button',{name:'行程地图',exact:true}).click();
  await expect(page.locator('.trip-map')).toBeVisible();
  await expect(page.locator('.trip-map')).toContainText('老城与海岸线');
  await expect(page.locator('.trip-map')).toContainText('10～20℃');
  await expect(page.locator('.trip-map')).toContainText('毛衣或抓绒');
  assert.equal(await page.locator('.trip-map-pin').count(),4);
  await page.locator('.trip-map').screenshot({path:join(screenshots,'trip-map-desktop.png')});
  await expect(page.getByText('查看 1 个待定位安排',{exact:true})).toBeVisible();
  assert.equal(await page.getByRole('button',{name:'Markdown',exact:true}).count(),0);
  assert.equal(await page.getByRole('button',{name:'打印 / 保存 PDF',exact:true}).count(),0);
  await page.getByRole('button',{name:'02，天主教堂',exact:true}).click();
  await expect(page.locator('.trip-map-place-card')).toContainText('天主教堂');
  await expect(page.locator('.trip-map-place-card')).toContainText('11:00—12:00（参考，含短途接驳）');
  await expect(page.locator('.trip-map-place-card')).toContainText('栈桥 → 天主教堂');
  const nav=page.getByRole('link',{name:'打开导航',exact:true});
  const href=await nav.getAttribute('href');
  assert.ok(href.startsWith('https://uri.amap.com/navigation?'));
  assert.ok(href.includes('to=120.35,36.07'));
  assert.ok(href.includes(encodeURIComponent('天主教堂')));
  assert.equal(await nav.getAttribute('target'),'_blank');
  await page.getByRole('button',{name:'第 2 天',exact:true}).click();
  await expect(page.locator('.trip-map')).toContainText('海滨与城市夜景');
  await expect(page.locator('.trip-map')).toContainText('14～24℃');
  await expect(page.locator('.trip-map-timeline')).toContainText('八大关');
  assert.equal(await page.locator('.trip-map-pin').count(),2);
  await page.getByRole('button',{name:'第 3 天',exact:true}).click();
  await expect(page.locator('.trip-map')).toContainText('天气待确认');
  await page.getByRole('button',{name:'完整版',exact:true}).click();
  await expect(page.locator('.live-document')).toContainText('预算明细');
  await page.getByRole('button',{name:'简化版',exact:true}).click();
  await expect(page.locator('.simple-document')).toContainText('简化版旅行路书');
  await page.setViewportSize({width:390,height:844});
  await page.getByRole('button',{name:'行程地图',exact:true}).click();
  await expect(page.getByRole('button',{name:'行程地图',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'第 1 天',exact:true})).toBeVisible();
  await expect(page.locator('.trip-map-canvas')).toBeVisible();
  const canvasBox=await page.locator('.trip-map-canvas').boundingBox();
  assert.ok(canvasBox&&canvasBox.height>200);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.locator('.trip-map-panel').screenshot({path:join(screenshots,'trip-map-mobile.png')});
  await page.getByRole('button',{name:'返回工作空间',exact:true}).click();
  record.map_data=null;
  await page.reload({waitUntil:'domcontentloaded'});
  await page.getByRole('button',{name:'阅读详细路书',exact:true}).click();
  await expect(page.getByRole('button',{name:'行程地图',exact:true})).toBeDisabled();
  assert.deepEqual(errors,[]);
  console.log('PASS: trip map entry, day switching, marker selection, navigation links, missing coordinates, mobile layout and legacy fallback.');
}catch(error){
  console.error('Browser page errors:',errors);
  throw error;
}finally{
  await browser.close();
}
