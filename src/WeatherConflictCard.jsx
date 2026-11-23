import React from 'react';
import {CloudLightning} from 'lucide-react';
export default function WeatherConflictCard({question,pending,onAdjust,onDecline}){
 const details=[...new Set((question.diagnostic?.issues||[]).filter(i=>i.status==='fail'&&i.code.startsWith('WEATHER_')).map(i=>i.detail.replace(/^[^（]*（([^）]*)）：/,'$1：')))].slice(0,5);
 return <section className="live-confirm weather-conflict" aria-label="天气风险处理"><h3><CloudLightning size={20}/>天气不适合原定安排</h3><p>{question.text}</p>{details.length>0&&<ul>{details.map(detail=><li key={detail}>{detail}</li>)}</ul>}<div className="live-welcome-actions"><button className="primary" disabled={pending} onClick={onAdjust}>调整日期或行程</button><button className="secondary" disabled={pending} onClick={onDecline}>暂不生成路书</button></div></section>
}
