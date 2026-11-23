// Compact repetitive query footnotes in older messages without changing saved facts.
export function compactQueryNotes(text,question=''){
 if(typeof text!=='string')return text;
 if(/为什么|解释|什么意思|准确|可靠|时效|快照/.test(question))return text;
 let changed=false;
 const weatherOnly=/天气|气温|预报/.test(question)&&!/车次|铁路|火车|车票|余票|票价|→|路线|景点|营业|开放时间/.test(question);
 const lines=text.split('\n').map(line=>{
  const content=line.replace(/^\s*[-*+]\s+/,'').replace(/\*\*/g,'').trim();
  if(/^(该结果|以上|本次结果|本轮结果).*(查询时快照|查询快照).*(变化|复核|复查|确认)/.test(content)||/^预报会变化，出行前请复查[。.]?$/.test(content)){
   changed=true;return '';
  }
  if(/^本轮只返回了.*省级预报/.test(content)){
   changed=true;return '本次为省级预报。';
  }
  if(weatherOnly&&/^本轮没有查询.*(火车班次|票价余票|地点开放时间).*未知/.test(content)){
   changed=true;return '';
  }
  return line;
 });
 if(!changed)return text;
 // Remove an empty “说明” heading left by deleted footnotes; keep other sections.
 for(let i=0;i<lines.length;i++){
  if(!/^\s*(?:#{1,6}\s*)?(?:\*\*)?说明[：:]?(?:\*\*)?\s*$/.test(lines[i]))continue;
  let next=i+1;while(next<lines.length&&!lines[next].trim())next++;
  if(next===lines.length||/^\s*#{1,6}\s/.test(lines[next])||lines[next]==='本次为省级预报。')lines[i]='';
 }
 return lines.join('\n').replace(/\n{3,}/g,'\n\n').trim();
}
