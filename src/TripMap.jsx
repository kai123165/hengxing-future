import React,{useId,useMemo,useState} from 'react';
import {AlertTriangle,CarFront,Clock,CloudSun,Footprints,Info,MapPin,Navigation,Shirt,TrainFront} from 'lucide-react';

const WIDTH=640,HEIGHT=520,PADDING=68,TOP_PADDING=112;
const travelIcons={walking:Footprints,driving:CarFront,transit:TrainFront};

function navigationUrl(stop){
  const [lon,lat]=stop.point;
  const mode=stop.travel_mode==='walking'?'walk':stop.travel_mode==='transit'?'bus':'car';
  return `https://uri.amap.com/navigation?to=${lon},${lat}&name=${encodeURIComponent(stop.destination_name||stop.name)}&mode=${mode}&coordinate=gaode&src=hengxing_future&callnative=0`;
}

function layoutMap(stops){
  const groups=[];
  for(const stop of stops){
    const existing=groups.find(group=>group.point[0]===stop.point[0]&&group.point[1]===stop.point[1]);
    if(existing)existing.stops.push(stop);
    else groups.push({point:stop.point,stops:[stop],number:stops.indexOf(stop)+1});
  }
  if(!groups.length)return [];
  const midLat=groups.reduce((sum,group)=>sum+group.point[1],0)/groups.length*Math.PI/180;
  const projected=groups.map(group=>({...group,rawX:group.point[0]*Math.cos(midLat),rawY:-group.point[1]}));
  const minX=Math.min(...projected.map(point=>point.rawX)),maxX=Math.max(...projected.map(point=>point.rawX));
  const minY=Math.min(...projected.map(point=>point.rawY)),maxY=Math.max(...projected.map(point=>point.rawY));
  const spanX=maxX-minX||1,spanY=maxY-minY||1;
  const scale=Math.min((WIDTH-PADDING*2)/spanX,(HEIGHT-TOP_PADDING-PADDING)/spanY);
  const offsetX=(WIDTH-spanX*scale)/2-minX*scale,offsetY=TOP_PADDING+(HEIGHT-TOP_PADDING-PADDING-spanY*scale)/2-minY*scale;
  const placed=[];
  return projected.map(point=>{
    const baseX=point.rawX*scale+offsetX,baseY=point.rawY*scale+offsetY;
    let x=baseX,y=baseY,attempt=0;
    while(placed.some(other=>Math.hypot(other.x-x,other.y-y)<38)&&attempt<18){
      const angle=attempt*Math.PI/3,radius=32+Math.floor(attempt/6)*24;
      x=Math.max(28,Math.min(WIDTH-28,baseX+Math.cos(angle)*radius));
      y=Math.max(TOP_PADDING,Math.min(HEIGHT-28,baseY+Math.sin(angle)*radius));
      attempt++;
    }
    const marker={...point,baseX,baseY,x,y,leader:Math.hypot(x-baseX,y-baseY)>1};
    placed.push(marker);
    return marker;
  });
}

function dateLabel(value){
  return new Intl.DateTimeFormat('zh-CN',{month:'long',day:'numeric',weekday:'short',timeZone:'Asia/Shanghai'}).format(new Date(`${value}T00:00:00+08:00`));
}

export default function TripMap({data}){
  const patternId=useId().replace(/:/g,'');
  const days=Array.isArray(data?.days)?data.days:[];
  const [dayIndex,setDayIndex]=useState(0);
  const [selectedId,setSelectedId]=useState(null);
  const day=days[dayIndex]||days[0];
  const stops=Array.isArray(day?.stops)?day.stops:[];
  const travelLabels={walking:'步行',driving:data?.transport_mode==='driving'?'自驾':'驾车',transit:'公共交通'};
  const located=useMemo(()=>stops.filter(stop=>Array.isArray(stop.point)&&stop.point.length===2&&stop.point.every(Number.isFinite)),[stops]);
  const unlocated=stops.filter(stop=>!located.includes(stop));
  const markers=useMemo(()=>layoutMap(located),[located]);
  const selected=stops.find(stop=>stop.id===selectedId)||located[0]||stops[0]||null;
  const route=markers.map((marker,index)=>`${index?'L':'M'} ${marker.baseX} ${marker.baseY}`).join(' ');
  const selectedMarker=markers.find(marker=>marker.stops.some(stop=>stop.id===selected?.id));
  const SelectedTravelIcon=selected?travelIcons[selected.travel_mode]||MapPin:MapPin;

  function chooseDay(index){setDayIndex(index);setSelectedId(null)}

  if(!day)return <section className="trip-map trip-map-empty"><MapPin size={30}/><h2>暂无可展示的行程地图</h2><p>这份路书没有可用的每日安排。</p></section>;

  return <section className="trip-map" aria-label="行程地图">
    <header className="trip-map-heading">
      <div><span className="trip-map-kicker">TRIP MAP · 轻量行程地图</span><h2>{data.title} · 行程地图</h2><p>{data.departure} — {data.returning} · 按天查看地点与路线</p></div>
      <div className="trip-map-day-tabs" role="group" aria-label="选择地图日期">
        {days.map((item,index)=><button key={item.date} type="button" aria-pressed={index===dayIndex} onClick={()=>chooseDay(index)}>第 {item.index} 天</button>)}
      </div>
    </header>
    {data.partial&&<div className="trip-map-notice"><Info size={16}/>部分安排待落实，地图只展示本次已保存的活动。</div>}
    <div className="trip-map-layout">
      <aside className="trip-map-sidebar">
        <div className="trip-map-day-heading"><div><span>DAY {day.index}</span><h3>{day.theme}</h3></div><small>{dateLabel(day.date)}</small></div>
        <div className="trip-map-weather">
          <div className="trip-map-weather-title"><CloudSun size={20}/><b>{day.weather?.summary||'天气待确认'}</b></div>
          <p><Shirt size={15}/>{day.weather?.clothing||'建议分层穿衣，备一件薄外套和雨具。'}</p>
          {day.weather?.warning&&<div className={'trip-map-weather-warning '+(day.weather.level==='high'?'high':'')}><AlertTriangle size={15}/>{day.weather.warning}</div>}
        </div>
        {day.driving&&<div className="trip-map-driving-summary" aria-label="当天自驾里程与时间">
          <div><CarFront size={18}/><b>当天自驾</b></div>
          <p>约 {Math.floor(day.driving.minutes/60)} 小时 {day.driving.minutes%60} 分钟</p>
          <small>{day.driving.distance_meters?`已知里程约 ${(day.driving.distance_meters/1000).toFixed(1)} 公里`:'暂无已核实里程'}{!day.driving.distance_complete?' · 市内里程待核实':''}{!day.driving.time_complete?' · 部分接驳待核实':''}</small>
        </div>}
        <div className="trip-map-list-label"><span>当天安排</span><small>{located.length} 个已定位 · {unlocated.length} 个待定位</small></div>
        <div className="trip-map-timeline">
          {stops.map((stop,index)=>{
            const TravelIcon=travelIcons[stop.travel_mode]||MapPin;
            return <button type="button" key={stop.id} className={selected?.id===stop.id?'active':''} aria-pressed={selected?.id===stop.id} onClick={()=>setSelectedId(stop.id)}>
              <span className="trip-map-stop-number">{String(index+1).padStart(2,'0')}</span>
              <span className="trip-map-stop-body"><b>{stop.name}</b><small>{stop.kind_label}{stop.transfer_minutes!=null?` · ${travelLabels[stop.travel_mode]||'交通'} ${stop.transfer_minutes} 分钟`:''}</small></span>
              <span className="trip-map-stop-time">{stop.time}</span>
              {!stop.point?<MapPin className="trip-map-unlocated-icon" size={13} aria-label="待定位"/>:<TravelIcon className="trip-map-travel-icon" size={13} aria-hidden="true"/>}
            </button>;
          })}
          {!stops.length&&<p className="trip-map-no-stops">这一天还没有具体活动。</p>}
        </div>
        {unlocated.length>0&&<details className="trip-map-unlocated"><summary>查看 {unlocated.length} 个待定位安排</summary><ul>{unlocated.map(stop=><li key={stop.id}><span>{stop.time} · {stop.name}</span><small>{stop.kind_label}</small></li>)}</ul></details>}
        <p className="trip-map-source">天气来自本次已查询的目的地预报，出发前请再次更新。</p>
      </aside>
      <div className="trip-map-panel">
        <div className="trip-map-legend"><span><i className="trip-map-legend-line"/>当天行程顺序</span><span><i className="trip-map-legend-dot"/>已定位地点</span></div>
        <svg className="trip-map-canvas" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={`第 ${day.index} 天行程相对位置示意图`}>
          <defs><pattern id={patternId} width="32" height="32" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1.2" fill="#d7e1d3"/></pattern></defs>
          <rect width={WIDTH} height={HEIGHT} rx="18" fill="#f1f5ed"/>
          <rect width={WIDTH} height={HEIGHT} rx="18" fill={`url(#${patternId})`}/>
          <g className="trip-map-compass" transform="translate(594 52)" aria-hidden="true"><path d="M0 17V-7M0-7l-5 9M0-7l5 9" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/><text x="0" y="33" textAnchor="middle">N</text></g>
          {markers.length>1&&<path d={route} className="trip-map-route"/>}
          {markers.map(marker=><g key={marker.stops[0].id}>
            {marker.leader&&<line x1={marker.baseX} y1={marker.baseY} x2={marker.x} y2={marker.y} className="trip-map-leader"/>}
            <g className={`trip-map-pin${selectedMarker===marker?' active':''}`} transform={`translate(${marker.x} ${marker.y})`} role="button" tabIndex={0} aria-label={`${String(marker.number).padStart(2,'0')}，${marker.stops[0].name}`} aria-pressed={selectedMarker===marker} onClick={()=>setSelectedId(marker.stops[0].id)} onKeyDown={event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();setSelectedId(marker.stops[0].id)}}}>
              <circle className="trip-map-pin-halo" r="23"/><circle className="trip-map-pin-circle" r="15"/><text className="trip-map-pin-text" x="0" y="0">{String(marker.number).padStart(2,'0')}</text>
            </g>
          </g>)}
          {!markers.length&&<g className="trip-map-empty-state"><MapPin x={WIDTH/2-18} y={HEIGHT/2-48} width={36} height={36}/><text x={WIDTH/2} y={HEIGHT/2+18} textAnchor="middle">这一天暂时没有已定位的地点</text><text className="trip-map-empty-sub" x={WIDTH/2} y={HEIGHT/2+42} textAnchor="middle">可在左侧查看待定位安排</text></g>}
        </svg>
        <div className="trip-map-scale">相对位置示意 · 非真实比例</div>
        {selected&&<div className="trip-map-place-card">
          <div className="trip-map-place-top"><div><span className="trip-map-place-kind">{String(stops.indexOf(selected)+1).padStart(2,'0')} · {selected.kind_label}</span><h4>{selected.name}</h4><p><Clock size={13}/>{selected.time}<SelectedTravelIcon size={13}/>{travelLabels[selected.travel_mode]||'交通'}</p></div>{selected.point&&<a className="trip-map-nav" href={navigationUrl(selected)} target="_blank" rel="noreferrer"><Navigation size={15}/>打开导航</a>}</div>
          {selected.note&&<p className="trip-map-place-note">{selected.note}</p>}
        </div>}
      </div>
    </div>
    <footer className="trip-map-disclaimer"><Info size={14}/>{data.disclaimer||'虚线表示行程顺序，不是实际道路路线。'} 导航会打开高德地图。</footer>
  </section>;
}
