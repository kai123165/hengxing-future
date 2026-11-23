import {test} from 'node:test';
import assert from 'node:assert/strict';
import {compactQueryNotes} from '../src/queryCopy.js';
test('trim screenshot footnotes while keeping province granularity and results',()=>{
 const text='2026-11-17：晴，3～10℃。\n\n说明：\n\n- 本轮只返回了2026-11-17的省级预报，没有覆盖黑龙江省内各城市、各景点的差异化天气，也没有逐小时数据。\n- 该结果仅为查询时快照，后续可能变化，出行前建议再确认一次。\n- 本轮没有查询火车班次、票价余票或地点开放时间，因此这些项目均为未知，不能据此判断没有车次或没有地点。';
 const actual=compactQueryNotes(text,'查明天黑龙江省的天气');
 assert.equal(actual,'2026-11-17：晴，3～10℃。\n\n本次为省级预报。');
});
test('keep requested-domain failures and forecast date gaps',()=>{
 const text='青岛天气：阴。\n本轮没有查询火车班次，因此这些项目均为未知。\n暂无2026-12-01的天气预报，未覆盖该日。';
 assert.equal(compactQueryNotes(text,'查青岛的车次和天气'),text);
 assert.equal(compactQueryNotes(text,'查询2026-11-17 · 保定 → 青岛，同时查询天气'),text);
});
test('leave normal explanations and report facts alone',()=>{
 const text='说明：\n\n气温下降与冷空气活动有关。\n\n## 建议\n准备一件外套。';
 assert.equal(compactQueryNotes(text,'为什么降温'),text);
 const explanation='该结果仅为查询时快照，后续可能变化，出行前建议再确认一次。';
 assert.equal(compactQueryNotes(explanation,'这个预报可靠吗？'),explanation);
});
