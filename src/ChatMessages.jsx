import React,{memo} from 'react';
import {BookOpen,Compass,Route} from 'lucide-react';
import ChatMarkdown from './ChatMarkdown';
import './route-book.css';
import {compactQueryNotes} from './queryCopy';
const messageClock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
function messageTime(value){
 if(typeof value!=='string'||!value.trim())return null;
 const date=new Date(value);
 return Number.isNaN(date.getTime())?null:{iso:date.toISOString(),text:messageClock.format(date)};
}

function reportMessage(text){
 return text
  .replaceAll('含估算或未知项，请复核后出行。','')
  .replaceAll('独立校验通过。','')
  .replaceAll('，实际费用请在预订前核对。','。');
}
export default memo(function ChatMessages({messages,busy,onOpenReport,onEditRequirements}){
 let question='';
 return messages?.map(m=>{if(m.role==='user')question=m.text;const text=m.kind==='report'?reportMessage(m.text):compactQueryNotes(m.text,question),time=messageTime(m.created_at);return <div key={m.id} className={'message '+m.role}><div className="message-avatar">{m.role==='user'?'我':<Compass size={19}/>}</div><div className="message-body"><div className="message-name">{m.role==='user'?'你':'小序'}{time&&<time className="message-time" dateTime={time.iso} title={`${time.text}（北京时间）`} aria-label={`发送于 ${time.text} 北京时间`}>{time.text}</time>}</div><div className="message-text">{m.role==='assistant'?<ChatMarkdown>{text}</ChatMarkdown>:m.text}</div>{m.kind==='report'&&<div className="report-entry-actions"><button className="primary" onClick={()=>onOpenReport(m.plan_id,"route")}><Route size={16}/>路线式路书</button><button className="secondary" onClick={()=>onOpenReport(m.plan_id)}><BookOpen size={16}/>阅读详细路书</button></div>}{m.kind==='confirm'&&<button className="secondary" disabled={busy} onClick={onEditRequirements}>查看 / 编辑需求</button>}</div></div>})
});
