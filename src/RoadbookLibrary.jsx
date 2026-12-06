import React, {useEffect, useState} from 'react';
import {ArrowRight, BookOpen, CalendarDays, Compass, Map, MapPin, Plus, Search} from 'lucide-react';
import {api} from './services/api';
import {photoPath, previewDestinations} from './previewDestinations';
import {WorkspacePanelHeading} from './WorkspacePanel';
import './roadbook-library.css';

const archiveDate = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const draftLabels = {partial_draft: '接驳待核实', estimated_draft: '含待确认项'};
const isoDate = /^\d{4}-\d{2}-\d{2}$/;

function describeRoadbook(message, facts) {
  const text = message.text || '';
  const cityNote = text.match(/(?:^|\n)#+\s*城市小记\s*[·・：:]\s*([^\n#]+)/)?.[1]?.trim();
  const city = facts?.city || facts?.destination || cityNote;
  const destination = facts?.destination || city;
  const title = destination || message.sessionTitle || '旅行路书';
  const photo = previewDestinations.find(item=>[city,destination].some(name=>name?.replace(/市$/, '')===item.city));
  const departure = isoDate.test(facts?.departure) ? facts.departure : null;
  const returnDate = isoDate.test(facts?.return_date) ? facts.return_date : null;
  const days = departure && returnDate && returnDate >= departure
    ? Math.round((Date.parse(returnDate) - Date.parse(departure)) / 86400000) + 1 : null;
  const timestamp = Date.parse(message.created_at);
  return {
    message, title, photo, origin: facts?.origin, departure, returnDate, days,
    timestamp: Number.isFinite(timestamp) ? timestamp : null,
    fallback: !destination ? text.split(/\n\s*#+\s/)[0].replace(/[\r\n]+/g, ' ').trim() : '',
    status: draftLabels[facts?.status],
    transport: facts?.transport_mode==='driving'?'自驾':facts?.transport_mode==='rail'?'铁路':null,
    searchable: [title, city, facts?.origin, message.sessionTitle].filter(Boolean).join(' ').toLowerCase(),
  };
}

function RoadbookCard({card, pending, onOpen}) {
  const {message, title, photo, origin, departure, returnDate, days, timestamp, status, transport, fallback} = card;
  return <article className="roadbook-card">
    <div className="roadbook-cover" data-photo={Boolean(photo)}>
      {photo
        ? <img src={photoPath(photo)} alt="" style={{objectPosition: photo.position}} loading="lazy" decoding="async"/>
        : <Compass className="roadbook-cover-compass" size={104} strokeWidth={1} aria-hidden="true"/>}
      <div className="roadbook-cover-copy">
        <h2>{title}</h2>
        {(days||transport)&&<p>{[days&&`${days} 日行程`,transport].filter(Boolean).join(' · ')}</p>}
      </div>
      {status&&<span className="roadbook-status">{status}</span>}
    </div>
    <div className="roadbook-card-content">
      <div className="roadbook-trip-info">
        {origin&&<span><MapPin size={15} aria-hidden="true"/>{origin}出发</span>}
        {departure&&<span><CalendarDays size={15} aria-hidden="true"/>{departure.replaceAll('-', '.')}{returnDate!==departure&&returnDate?` – ${returnDate.replaceAll('-', '.')}`:''}</span>}
      </div>
      {fallback&&<p className="roadbook-excerpt">{fallback}</p>}
      {timestamp!==null&&<p className="roadbook-generated">生成于 <time dateTime={message.created_at}>{archiveDate.format(timestamp)}</time></p>}
    </div>
    <footer>
      <button className="roadbook-open" disabled={pending} aria-label={`阅读路书：${title}`} onClick={()=>onOpen(message.plan_id)}>阅读路书<ArrowRight size={16}/></button>
      <button className="roadbook-route" disabled={pending} aria-label={`路线式路书：${title}`} onClick={()=>onOpen(message.plan_id,'route')}><Map size={16}/>路线式路书</button>
    </footer>
  </article>;
}

export default function RoadbookLibrary({reports, pending, onOpen, onPlan}) {
  const [details, setDetails] = useState({});
  const [query, setQuery] = useState('');
  const [order, setOrder] = useState('latest');
  const planKey = reports.map(report=>report.plan_id).filter(Boolean).join(',');

  useEffect(()=>{
    if(!planKey)return;
    let current=true;
    api('/sessions?summary=true&roadbooks=true').then(sessions=>{
      if(!current)return;
      const summaries = sessions.flatMap(session=>session.messages)
        .filter(message=>message.roadbook).map(message=>[message.plan_id,message.roadbook]);
      setDetails(Object.fromEntries(summaries));
    }).catch(()=>{});
    return ()=>{current=false;};
  },[planKey]);

  const search = query.trim().toLowerCase();
  const entries = reports.filter(report=>report.plan_id).map(report=>describeRoadbook(report, details[report.plan_id]));
  const visible = entries.filter(entry=>entry.searchable.includes(search));
  visible.sort((a,b)=>{
    if(a.timestamp===null)return b.timestamp===null?0:1;
    if(b.timestamp===null)return -1;
    return order==='earliest'?a.timestamp-b.timestamp:b.timestamp-a.timestamp;
  });

  return <div className="feature-page workspace-collection roadbook-library">
    <WorkspacePanelHeading title="我的路书" icon={BookOpen} tone="sage"
      actions={<button className="primary" onClick={onPlan}><Plus size={17}/>规划新行程</button>}>
      按目的地或出发地查找，直接打开完整路书或每日路线。
    </WorkspacePanelHeading>
    {!!entries.length&&<div className="roadbook-toolbar">
      <label className="roadbook-search"><Search size={18} aria-hidden="true"/>
        <input aria-label="搜索路书" value={query} onChange={event=>setQuery(event.target.value)} placeholder="搜索目的地、出发地或对话名称"/>
      </label>
      <span className="roadbook-result-count" role="status">{visible.length} 份路书</span>
      <select className="live-input" aria-label="路书排序" value={order} onChange={event=>setOrder(event.target.value)}>
        <option value="latest">最近生成</option>
        <option value="earliest">最早生成</option>
      </select>
    </div>}
    {visible.length>0?<div className="roadbook-grid">{visible.map(card=><RoadbookCard key={card.message.id} card={card} pending={pending} onOpen={onOpen}/>)}</div>
      : <section className="roadbook-empty">
        <span className="workspace-panel-icon"><BookOpen size={23} aria-hidden="true"/></span>
        <h2>{entries.length?'没有找到路书':'还没有路书'}</h2>
        <p>{entries.length?'试试其他目的地或出发地。':'完成一次旅行规划后，路书会保存在这里。'}</p>
        {entries.length>0&&<button className="secondary" onClick={()=>setQuery('')}>清除搜索</button>}
      </section>}
    {visible.some(card=>card.photo)&&<a className="roadbook-photo-credit" href="/images/destinations/credits.json" target="_blank" rel="noreferrer">封面摄影来源</a>}
  </div>;
}
