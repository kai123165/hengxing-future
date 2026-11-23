import {chromium,expect} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({channel:'msedge',headless:true});
const page=await browser.newPage({viewport:{width:1440,height:1000}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
const textbox=page.getByRole('textbox',{name:'向主智能体输入需求',exact:true});
async function send(text){
 await textbox.fill(text);const pending=page.waitForResponse(r=>r.url().endsWith('/messages')&&r.request().method()==='POST',{timeout:180000});
 await textbox.press('Enter');const response=await pending;assert.equal(response.status(),200,await response.text());
 const s=await response.json();await expect(textbox).toBeEnabled({timeout:180000});return s;
}
try{
 await page.goto('http://127.0.0.1:8000/#workspace',{waitUntil:'networkidle'});
 await page.getByRole('button',{name:'新建对话',exact:true}).click();await expect(textbox).toBeEnabled();
 let s=await send('我的昵称是小帆，先记住这件事。');
 s=await send('我刚才说昵称叫什么？');assert.match(s.messages.at(-1).text,/小帆/);
 s=await send('我想去青岛玩，预算3456元，2人1间房，出发和返程日期未定。');assert.equal(s.requirements_draft.budget_cents,345600);
 const id=s.id,before=s.messages.length,known=structuredClone(s.requirements_draft);
 await page.getByRole('button',{name:'短期记忆',exact:true}).click();
 const dialog=page.getByRole('dialog',{name:'短期记忆管理',exact:true});await expect(dialog).toBeVisible();
 await expect(dialog.getByText('3 / 20 轮',{exact:true})).toBeVisible();
 assert.match(await dialog.innerText(),/3,456/);
 await page.screenshot({path:'.qa/short-memory-panel.png'});
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:'.qa/short-memory-mobile.png'});await page.setViewportSize({width:1440,height:1000});
 await dialog.getByRole('button',{name:'清空聊天上下文',exact:true}).click();
 await expect(dialog.getByText('已清空聊天上下文。',{exact:true})).toBeVisible();await expect(dialog.getByText('0 / 20 轮',{exact:true})).toBeVisible();
 const saved=await(await page.request.get('http://127.0.0.1:8000/api/sessions/'+id)).json();
 assert.equal(saved.messages.length,before);assert.deepEqual(saved.requirements_draft,known);
 await dialog.getByRole('button',{name:'返回对话',exact:true}).click();
 await expect(page.getByRole('region',{name:'行程选择卡',exact:true})).toHaveCount(0);
 s=await send('我的昵称是什么？如果你现在不知道就直说。');assert.ok(!s.messages.at(-1).text.includes('小帆'));
 s=await send('我已经记录的旅行预算是多少？');assert.match(s.messages.at(-1).text,/3456/);assert.equal(s.requirements_draft.budget_cents,345600);
 const info=await(await page.request.get('http://127.0.0.1:8000/api/sessions/'+id+'/memory')).json();assert.equal(info.included_turns,2);assert.equal(info.reset,true);
 await page.reload();await expect(textbox).toBeEnabled();await page.getByRole('button',{name:'短期记忆',exact:true}).click();
 await expect(dialog.getByText('2 / 20 轮',{exact:true})).toBeVisible();await dialog.getByRole('button',{name:'返回对话',exact:true}).click();
 await page.getByRole('button',{name:'新建对话',exact:true}).click();await expect(textbox).toBeEnabled();
 s=await send('我之前记录的旅行预算是多少？');assert.ok(!s.messages.at(-1).text.includes('3456'));assert.equal(s.trip_card,null);
 assert.deepEqual(errors,[]);
 console.log('PASS: real short-term nickname recall, memory usage panel desktop/mobile, clear boundary without deleting logs or trip conditions, old chat excluded after reset, pinned budget recall, reload persistence, session isolation.');
}finally{await browser.close();}
