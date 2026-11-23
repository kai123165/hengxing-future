import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
const page=await browser.newPage({viewport:{width:1440,height:1000}});const errors=[];
page.on('pageerror',e=>errors.push(e.message));
const card=page.getByRole('region',{name:'行程选择卡',exact:true});
const textbox=page.getByRole('textbox',{name:'向主智能体输入需求',exact:true});
async function send(text){
 await textbox.fill(text);
 const pending=page.waitForResponse(r=>r.url().endsWith('/messages')&&r.request().method()==='POST',{timeout:180000});
 await textbox.press('Enter');const response=await pending;assert.equal(response.status(),200,await response.text());
 const session=await response.json();await expect(textbox).toBeEnabled({timeout:180000});
 console.log(text.slice(0,24),'→',session.last_route?.intent,session.messages.at(-1).kind);
 return session;
}
async function noCard(){await expect(card).toHaveCount(0)}
try{
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 await page.getByRole('button',{name:'新建对话',exact:true}).click();await expect(textbox).toBeEnabled();
 let s=await send('你好，我叫阿川。今天先随便聊聊。');await noCard();
 s=await send('帮我算一下37乘24，再用一句话解释什么是质数。');assert.match(s.messages.at(-1).text,/888/);await noCard();
 const originalId=s.id;
 await page.request.post('http://127.0.0.1:8000/api/sessions',{data:{}});
 await page.reload();await expect(textbox).toBeEnabled();
 s=await send('我刚才说自己叫什么名字？');assert.equal(s.id,originalId);assert.match(s.messages.at(-1).text,/阿川/);await noCard();
 s=await send('我想去青岛玩，预算3456元，两个人一间房，出发和返程日期还没定。');
 await expect(card).toBeVisible();assert.equal(s.requirements_draft.budget_cents,345600);assert.equal(s.requirements_draft.people,2);assert.equal(s.requirements_draft.rooms,1);
 const saved=structuredClone(s.requirements_draft),version=s.requirement_version;
 s=await send('刚才我说的旅程的预算是多少来着？');assert.match(s.messages.at(-1).text,/3456/);await noCard();assert.deepEqual(s.requirements_draft,saved);assert.equal(s.requirement_version,version);
 s=await send('刚才我说的。');assert.match(s.messages.at(-1).text,/3456/);await noCard();
 s=await send('青岛属于哪个省？');assert.match(s.messages.at(-1).text,/山东/);await noCard();
 s=await send('asdfjkl123？？');await noCard();assert.deepEqual(s.requirements_draft,saved);
 s=await send('把“我喜欢安静的地方”翻译成英文。');assert.match(s.messages.at(-1).text,/quiet|peaceful/i);await noCard();
 await page.screenshot({path:'.qa/conversation-normal-chat.png'});
 s=await send('继续刚才的旅行规划，预算还是3456元。');await expect(card).toBeVisible();
 assert.equal(s.requirements_draft.budget_cents,345600);assert.equal(s.requirements_draft.rooms,1);
 await page.getByRole('button',{name:'关闭行程选择卡',exact:true}).click();await noCard();
 await page.reload();await expect(textbox).toBeEnabled();await noCard();
 s=await send('我之前说的是几个人、几间房？');assert.match(s.messages.at(-1).text,/2/);assert.match(s.messages.at(-1).text,/1/);await noCard();
 await page.screenshot({path:'.qa/conversation-memory-recall.png'});
 s=await send('不规划了，我们聊点别的。');await noCard();
 assert.deepEqual(errors,[]);
 console.log('PASS: real DeepSeek general chat, calculation, translation, original-history memory after refresh, explicit travel-only card, budget/people/rooms recall without mutation, unknown text, topic switches, resume and persistent dismiss.');
}finally{await browser.close();}
